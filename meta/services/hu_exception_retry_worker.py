# -*- coding: utf-8 -*-
"""异常队列有界重试 worker（P2-2，NFR-007）。

状态机: pending -> retrying -> resolved | gave_up
  · 只消费已注册 HANDLERS 的 error_code；未注册不消耗重试次数（保持 pending 供人工处置）；
  · 重试上限 MAX_ATTEMPTS，达上限后 give_up 置死信态 'gave_up'；
  · AUDIT_WRITE_FAILED 由 audit_retry_worker 消费，此处不注册，避免双消费。
"""
import logging
import os
import threading
from typing import Any, Callable, Dict, Optional

from meta.services.hu_exception_service import HuExceptionService

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3

#: error_code -> handler(row)；写操作一律经 _HANDLERS_LOCK
HANDLERS: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
_HANDLERS_LOCK = threading.Lock()

#: 由 audit_retry_worker 消费，禁止在此重复注册
RESERVED_ERROR_CODES = frozenset({'AUDIT_WRITE_FAILED'})


def register_handler(error_code: str, handler: Callable[[Dict[str, Any]], Any]) -> None:
    """注册某 error_code 的重试处理器（加锁）。"""
    if error_code in RESERVED_ERROR_CODES:
        raise ValueError('{0} 由 audit_retry_worker 消费，不得重复注册'.format(error_code))
    with _HANDLERS_LOCK:
        HANDLERS[error_code] = handler


def get_handlers() -> Dict[str, Callable[[Dict[str, Any]], Any]]:
    """返回注册表快照（只读用途）。"""
    with _HANDLERS_LOCK:
        return dict(HANDLERS)


class HuExceptionRetryWorker:
    """后台 daemon thread: 扫 hu_exceptions 未决行，按注册的 handler 有界重试。"""

    def __init__(self, data_source, interval_sec: int = 60, batch_size: int = 100):
        self._ds = data_source
        self._interval = interval_sec
        self._batch_size = batch_size
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._stats = {
            'scanned': 0,
            'resolved': 0,
            'failed': 0,
            'gave_up': 0,
            'skipped': 0,
        }
        self._stats_lock = threading.Lock()

    def start(self):
        if self._running:
            logger.warning('HuExceptionRetryWorker already running')
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name='hu-exception-retry-worker')
        self._thread.start()
        logger.info('HuExceptionRetryWorker started: interval=%ds batch_size=%d',
                    self._interval, self._batch_size)

    def stop(self):
        self._running = False
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info('HuExceptionRetryWorker stopped')

    def get_stats(self) -> dict:
        with self._stats_lock:
            return dict(self._stats)

    def _worker(self):
        while self._running:
            try:
                self._scan_and_retry()
            except Exception as e:  # noqa: BLE001 - 后台线程不允许被单次异常终止
                logger.error('HuExceptionRetryWorker scan error: %s', str(e))
            if self._stop_event.wait(self._interval):
                break

    def _scan_and_retry(self):
        if not self._ds:
            return
        rows = self._ds.query(
            'SELECT * FROM hu_exceptions WHERE status IN (?, ?) '
            'AND retry_count < ? ORDER BY id ASC LIMIT ?',
            ['pending', 'retrying', MAX_ATTEMPTS, self._batch_size])
        if not rows:
            return

        with self._stats_lock:
            self._stats['scanned'] += len(rows)

        handlers = get_handlers()
        for row in rows:
            handler = handlers.get(row['error_code'])
            if handler is None:
                # 未注册 → 不消耗重试次数，留 pending 供人工处置
                with self._stats_lock:
                    self._stats['skipped'] += 1
                continue
            result = HuExceptionService(self._ds).retry(row['id'], handler)
            if result.get('ok'):
                with self._stats_lock:
                    self._stats['resolved'] += 1
            elif int(row.get('retry_count') or 0) + 1 >= MAX_ATTEMPTS:
                HuExceptionService(self._ds).give_up(row['id'], result.get('error'))
                with self._stats_lock:
                    self._stats['gave_up'] += 1
            else:
                with self._stats_lock:
                    self._stats['failed'] += 1


# 全局单例
_hu_exception_retry_worker: Optional[HuExceptionRetryWorker] = None


def get_hu_exception_retry_worker() -> Optional[HuExceptionRetryWorker]:
    return _hu_exception_retry_worker


def init_hu_exception_retry_worker(data_source,
                                   interval_sec: Optional[int] = None
                                   ) -> Optional[HuExceptionRetryWorker]:
    """初始化并启动全局 worker；HU_EXCEPTION_RETRY_ENABLED=0 时跳过。"""
    if os.environ.get('HU_EXCEPTION_RETRY_ENABLED', '1') != '1':
        logger.info('HuExceptionRetryWorker disabled by HU_EXCEPTION_RETRY_ENABLED')
        return None
    global _hu_exception_retry_worker
    if _hu_exception_retry_worker is None:
        if interval_sec is None:
            interval_sec = int(os.environ.get('HU_EXCEPTION_RETRY_INTERVAL_SEC', '60'))
        _hu_exception_retry_worker = HuExceptionRetryWorker(
            data_source, interval_sec=interval_sec)
        _hu_exception_retry_worker.start()
    return _hu_exception_retry_worker


def stop_hu_exception_retry_worker():
    global _hu_exception_retry_worker
    if _hu_exception_retry_worker:
        _hu_exception_retry_worker.stop()
        _hu_exception_retry_worker = None