# -*- coding: utf-8 -*-
"""文档抽取后台 worker（M2）。

职责（plan §5.3）：
    - 周期轮询队列，claim 一条 queued → 起子进程解析 → 回写 succeeded/failed；
    - 子进程硬超时（默认 120s）：terminate → 5s → kill；
    - 只接受 stdout JSON（上限 8MB），stderr 仅入日志、不入库；
    - 启动时回收 running 超时（进程崩溃 / 被 kill）的孤儿行。

开关：
    EXTRACTION_WORKER_ENABLED=0 时 is_worker_enabled() 返回 False；
    测试态由 meta/tests/shared/env_flags.py 统一注入 0。
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from meta.core.tenant_context import system_scope, tenant_scope
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import pool, queue

logger = logging.getLogger(__name__)

WORKER_ENABLED_ENV = 'EXTRACTION_WORKER_ENABLED'
POLL_INTERVAL_ENV = 'EXTRACTION_POLL_INTERVAL'
TIMEOUT_SEC_ENV = 'EXTRACTION_TIMEOUT_SEC'
OCR_ENABLED_ENV = 'EXTRACTION_OCR_ENABLED'

DEFAULT_POLL_INTERVAL = 2.0
DEFAULT_TIMEOUT_SEC = 120
MAX_STDOUT_BYTES = 8 * 1024 * 1024
MAX_STDERR_LOG = 2000
KILL_GRACE_SEC = 5

_DISABLED_VALUES = ('0', 'off', 'false', 'no', 'disabled')


def is_worker_enabled(env_value: Optional[str] = None) -> bool:
    """是否启动 worker（默认开；测试/显式关闭返回 False）。"""
    value = env_value
    if value is None:
        value = os.environ.get(WORKER_ENABLED_ENV, '1')
    return str(value).strip().lower() not in _DISABLED_VALUES


def is_ocr_enabled(env_value: Optional[str] = None) -> bool:
    """OCR 通道开关（默认开）；关闭后扫描件走 no_text → failed。"""
    value = env_value
    if value is None:
        value = os.environ.get(OCR_ENABLED_ENV, '1')
    return str(value).strip().lower() not in _DISABLED_VALUES


def _env_float(name: str, default: float) -> float:
    try:
        raw = os.environ.get(name)
        return float(raw) if raw not in (None, '') else default
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        raw = os.environ.get(name)
        return int(raw) if raw not in (None, '') else default
    except (TypeError, ValueError):
        return default


def _project_root() -> str:
    # .../meta/services/document_extraction/worker.py → 项目根
    return str(Path(__file__).resolve().parents[3])


def _storage_path(storage_key: Optional[str]) -> Optional[str]:
    if not storage_key:
        return None
    try:
        from meta.services.attachment_storage import get_storage

        # local_path 可能返回 WindowsPath；子进程 payload 走 json.dumps，必须转 str
        return str(get_storage().local_path(storage_key))
    except Exception:
        logger.warning('[extraction_worker] 无法定位附件文件: %s', storage_key,
                       exc_info=True)
        return None


def run_child(path: str, file_name: str = '',
              ocr_enabled: Optional[bool] = None,
              timeout: int = DEFAULT_TIMEOUT_SEC) -> Dict[str, Any]:
    """起子进程解析；返回 ``{ok, result}`` 或 ``{ok: False, error_code, ...}``。"""
    root = _project_root()
    env = dict(os.environ)
    env['PYTHONPATH'] = root + (os.pathsep + env['PYTHONPATH']
                                if env.get('PYTHONPATH') else '')
    payload = json.dumps({
        'path': path,
        'file_name': file_name or '',
        'ocr_enabled': ocr_enabled,
    }, ensure_ascii=False, default=str).encode('utf-8')

    try:
        proc = subprocess.Popen(
            [sys.executable, '-m', 'meta.services.document_extraction.child'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=root,
            env=env,
        )
    except Exception as exc:  # noqa: BLE001 - 起进程失败按崩溃处理
        logger.warning('[extraction_worker] 子进程启动失败: %s', exc)
        return {'ok': False, 'error_code': C.ERROR_ENGINE_CRASH,
                'error_message': repr(exc)}

    try:
        out, err = proc.communicate(input=payload, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            out, err = proc.communicate(timeout=KILL_GRACE_SEC)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        logger.warning('[extraction_worker] 子进程超时 %ss: %s', timeout, path)
        return {'ok': False, 'error_code': C.ERROR_TIMEOUT,
                'error_message': '解析超时（%ss）' % timeout}

    if err:
        logger.warning('[extraction_worker] child stderr: %s',
                       err.decode('utf-8', 'replace')[:MAX_STDERR_LOG])

    if len(out) > MAX_STDOUT_BYTES:
        return {'ok': False, 'error_code': C.ERROR_ENGINE_CRASH,
                'error_message': 'stdout 超过 %d 字节上限' % MAX_STDOUT_BYTES}

    try:
        result = json.loads(out.decode('utf-8') or '{}')
    except ValueError:
        logger.warning('[extraction_worker] child stdout 非 JSON: rc=%s head=%r',
                       proc.returncode, out[:300])
        return {'ok': False, 'error_code': C.ERROR_ENGINE_CRASH,
                'error_message': '子进程 stdout 不是合法 JSON'}
    if not isinstance(result, dict):
        return {'ok': False, 'error_code': C.ERROR_ENGINE_CRASH,
                'error_message': '子进程 stdout 结构非法'}
    return result


class ExtractionWorker:
    """单线程轮询抽取队列；一个进程只应有一个实例。"""

    def __init__(self, data_source,
                 poll_interval: Optional[float] = None,
                 timeout_sec: Optional[int] = None,
                 ocr_enabled: Optional[bool] = None,
                 runner: Optional[Callable[..., Dict[str, Any]]] = None):
        self.ds = data_source
        self.poll_interval = (float(poll_interval) if poll_interval is not None
                              else _env_float(POLL_INTERVAL_ENV,
                                              DEFAULT_POLL_INTERVAL))
        self.timeout_sec = (int(timeout_sec) if timeout_sec is not None
                            else _env_int(TIMEOUT_SEC_ENV,
                                          DEFAULT_TIMEOUT_SEC))
        self.ocr_enabled = (ocr_enabled if ocr_enabled is not None
                            else is_ocr_enabled())
        self.runner = runner or run_child

        self._wake = threading.Event()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------ lifecycle
    @property
    def is_running(self) -> bool:
        return self._running and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._running = True
        self._wake.clear()
        self._thread = threading.Thread(
            target=self._loop, name='extraction-worker', daemon=True)
        self._thread.start()
        logger.info('[extraction_worker] started: poll=%.1fs timeout=%ss',
                    self.poll_interval, self.timeout_sec)

    def stop(self, timeout: float = 5.0) -> None:
        self._running = False
        self._wake.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
        logger.info('[extraction_worker] stopped')

    def notify(self) -> None:
        self._wake.set()

    # ----------------------------------------------------------- processing
    def run_once(self) -> Dict[str, Any]:
        """回收孤儿行 + 认领并处理一条任务（无任务返回 claimed=0）。"""
        # 跨租户领取必须显式声明系统作用域，否则 enforce 模式下会被注入单租户谓词
        with system_scope('extraction_worker'):
            queue.requeue_stale(self.ds)
            row = queue.claim_next(self.ds)
        if row is None:
            return {'claimed': 0, 'succeeded': 0, 'failed': 0}
        ok = self.process(row)
        return {'claimed': 1, 'succeeded': 1 if ok else 0,
                'failed': 0 if ok else 1}

    def process(self, row: Dict[str, Any]) -> bool:
        """处理一条已认领的行；异常一律落 failed（不抛出）。"""
        started = time.monotonic()
        attachment_id = int(row.get('attachment_id') or 0)
        tenant_id = row.get('tenant_id')
        try:
            with tenant_scope(tenant_id):
                attachment = self.ds.find_by_id('attachments', attachment_id)
                if not attachment:
                    queue.finish_failure(
                        self.ds, row, C.ERROR_UNREADABLE, '附件不存在',
                        duration_ms=self._elapsed(started))
                    return False
                path = _storage_path(attachment.get('storage_key'))
                if not path or not os.path.exists(path):
                    queue.finish_failure(
                        self.ds, row, C.ERROR_UNREADABLE, '附件文件不可读',
                        duration_ms=self._elapsed(started))
                    return False
                file_name = (attachment.get('original_file_name')
                             or attachment.get('display_name') or '')
                result = self.runner(path, file_name, self.ocr_enabled,
                                     self.timeout_sec)
                if result.get('ok'):
                    queue.finish_success(
                        self.ds, row, result.get('result') or {},
                        duration_ms=self._elapsed(started))
                    try:
                        pool.finalize(self.ds, row['id'],
                                      tenant_id=tenant_id)
                    except Exception as exc:  # noqa: BLE001 - 处置失败不影响抽取
                        logger.warning(
                            '[extraction_worker] 处置评估失败: id=%s err=%s',
                            row.get('id'), exc, exc_info=True)
                    return True
                queue.finish_failure(
                    self.ds, row,
                    result.get('error_code') or C.ERROR_ENGINE_CRASH,
                    result.get('error_message') or '',
                    duration_ms=self._elapsed(started))
                return False
        except Exception as exc:  # noqa: BLE001 - worker 必须自愈
            logger.warning('[extraction_worker] 处理失败: id=%s err=%s',
                           row.get('id'), exc, exc_info=True)
            try:
                queue.finish_failure(
                    self.ds, row, C.ERROR_ENGINE_CRASH, repr(exc),
                    duration_ms=self._elapsed(started))
            except Exception:  # noqa: BLE001 - 落库失败只能记日志
                logger.exception('[extraction_worker] 失败回写异常: id=%s',
                                 row.get('id'))
            return False

    # ---------------------------------------------------------------- inner
    @staticmethod
    def _elapsed(started: float) -> int:
        return int((time.monotonic() - started) * 1000)

    def _loop(self) -> None:
        while self._running:
            try:
                self.run_once()
                interval = self.poll_interval
            except Exception as exc:  # noqa: BLE001 - 后台线程不能退出
                logger.warning('[extraction_worker] 轮询异常: %s', exc)
                interval = self.poll_interval
            self._wake.wait(interval)
            self._wake.clear()


# ------------------------------------------------------------ process singleton
_ACTIVE_WORKER: Optional[ExtractionWorker] = None
_WORKER_LOCK = threading.Lock()


def start_extraction_worker(data_source, **kwargs) -> Optional[ExtractionWorker]:
    """启动进程级 worker；已启动则复用。开关关闭时返回 None。"""
    global _ACTIVE_WORKER
    if not is_worker_enabled():
        return None
    with _WORKER_LOCK:
        if _ACTIVE_WORKER is not None and _ACTIVE_WORKER.is_running:
            return _ACTIVE_WORKER
        worker = ExtractionWorker(data_source, **kwargs)
        worker.start()
        _ACTIVE_WORKER = worker
        return worker


def stop_extraction_worker() -> None:
    """停止进程级 worker（幂等）。"""
    global _ACTIVE_WORKER
    with _WORKER_LOCK:
        worker = _ACTIVE_WORKER
        _ACTIVE_WORKER = None
    if worker is not None:
        worker.stop()


def get_active_extraction_worker() -> Optional[ExtractionWorker]:
    """返回当前进程内活跃 worker（诊断 / 测试用）。"""
    return _ACTIVE_WORKER