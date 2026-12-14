# -*- coding: utf-8 -*-
"""孤儿事务探测器场景：SQLite 真实状态与应用层标志不一致时自动恢复。

业务场景：

  S1 拿不到写连接 → 跳过本轮（不能误判）
  S2 SQLite 在事务中但应用层说不在 → 判定 orphan：强制 ROLLBACK + 重置标志
  S3 ROLLBACK 也失败 → 兜底关闭连接（最后手段）
  S4 应用层标志污染（SQLite 不在事务，Python 说在）→ 只重置标志，不回滚
  S5 探测本身失败 → 记录 probe_error，不影响下一轮
  S6 状态一致 → clean
  S7 配置关闭 / 重复 start / stop 的线程生命周期

该模块此前覆盖率为 0%：只在 server.py 启动 daemon 线程时触达。
"""
import types

import pytest

import meta.core.orphan_tx_detector as detector_mod
from meta.core.orphan_tx_detector import OrphanTxDetector
from meta.core.sqlite_tx_state import TxState

pytestmark = pytest.mark.unit


class _Conn:
    def __init__(self, rollback_error=None):
        self.statements = []
        self.closed = False
        self._rollback_error = rollback_error

    def execute(self, sql):
        self.statements.append(sql)
        if self._rollback_error and sql == 'ROLLBACK':
            raise self._rollback_error

    def close(self):
        self.closed = True


class _WriteQueue:
    def __init__(self, conn, in_tx=False):
        self._write_conn = conn
        self._in_transaction = in_tx

    @property
    def in_transaction(self):
        return self._in_transaction


class _DS:
    """对齐真实适配器：in_transaction 是只读属性，状态存在 _in_transaction。

    真实 SqlAdapter 的 in_transaction 会优先读 write_queue 的标志，
    探测器重置的也是 _in_transaction，所以假对象必须同构。
    """

    def __init__(self, conn=None, queue=None, in_tx=False):
        if conn is not None:
            self._connection = conn
        if queue is not None:
            self._write_queue = queue
        self._in_transaction = in_tx

    @property
    def in_transaction(self):
        if getattr(self, '_write_queue', None):
            return self._write_queue.in_transaction
        return self._in_transaction


@pytest.fixture(autouse=True)
def _stub_runtime_config(monkeypatch):
    """单元测试里没有 server 初始化，运行期配置需要打桩。"""
    monkeypatch.setattr(detector_mod, 'get_runtime_config', lambda: types.SimpleNamespace(
        use_orphan_detector=True,
        orphan_check_interval_sec=30.0,
        deployment_state='test',
    ))


def _detector(ds, interval=30.0):
    detector = OrphanTxDetector(ds)
    detector._config = types.SimpleNamespace(
        use_orphan_detector=True,
        orphan_check_interval_sec=interval,
        deployment_state='test',
    )
    return detector


# ──────────────────── S1 拿不到连接 ────────────────────

def test_no_write_connection_skips_check():
    detector = _detector(_DS())

    detector._check_once()

    assert detector.get_stats()['last_check_result'] == 'no_write_conn'
    assert detector.get_stats()['check_count'] == 1


def test_write_connection_is_preferred_from_write_queue():
    queue_conn = _Conn()
    fallback_conn = _Conn()
    detector = _detector(_DS(conn=fallback_conn, queue=_WriteQueue(queue_conn)))

    assert detector._get_write_conn() is queue_conn


def test_write_connection_falls_back_to_connection():
    fallback_conn = _Conn()
    detector = _detector(_DS(conn=fallback_conn))

    assert detector._get_write_conn() is fallback_conn


# ──────────────────── S2 orphan 恢复 ────────────────────

def test_orphan_is_rolled_back_and_flags_reset(monkeypatch):
    conn = _Conn()
    queue = _WriteQueue(conn)
    ds = _DS(queue=queue, in_tx=False)
    monkeypatch.setattr(detector_mod, 'get_tx_state', lambda c: TxState.WRITE)

    detector = _detector(ds)
    detector._check_once()

    assert conn.statements == ['ROLLBACK']
    assert queue._in_transaction is False  # 应用层标志一并重置
    assert detector.get_stats()['recovery_count'] == 1
    assert detector.get_stats()['last_check_result'] == 'recovered'


# ──────────────────── S3 回滚失败兜底 ────────────────────

def test_rollback_failure_closes_connection(monkeypatch):
    conn = _Conn(rollback_error=RuntimeError('cannot rollback - no transaction is active'))
    ds = _DS(conn=conn, in_tx=False)
    monkeypatch.setattr(detector_mod, 'get_tx_state', lambda c: TxState.WRITE)

    detector = _detector(ds)
    detector._check_once()

    assert conn.statements == ['ROLLBACK']
    assert conn.closed is True
    assert detector.get_stats()['last_check_result'] == 'recovered'


# ──────────────────── S4 应用层标志污染 ────────────────────

def test_app_state_pollution_only_resets_flags(monkeypatch):
    conn = _Conn()
    queue = _WriteQueue(conn, in_tx=True)
    ds = _DS(queue=queue)
    monkeypatch.setattr(detector_mod, 'get_tx_state', lambda c: TxState.NONE)

    detector = _detector(ds)
    detector._check_once()

    assert conn.statements == []          # 没有脏事务，不该回滚
    assert ds.in_transaction is False
    assert queue._in_transaction is False
    assert detector.get_stats()['recovery_count'] == 0
    assert detector.get_stats()['last_check_result'] == 'app_state_pollution_reset'


# ──────────────────── S5 探测失败 ────────────────────

def test_probe_error_is_recorded_without_crash(monkeypatch):
    def _boom(_conn):
        raise RuntimeError('database is locked')

    monkeypatch.setattr(detector_mod, 'get_tx_state', _boom)
    detector = _detector(_DS(conn=_Conn(), in_tx=False))

    detector._check_once()

    assert detector.get_stats()['last_check_result'] == 'probe_error: database is locked'
    assert detector.get_stats()['recovery_count'] == 0


# ──────────────────── S6 状态一致 ────────────────────

def test_clean_state_does_nothing(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(detector_mod, 'get_tx_state', lambda c: TxState.NONE)
    detector = _detector(_DS(conn=conn, in_tx=False))

    detector._check_once()

    assert conn.statements == []
    assert detector.get_stats()['last_check_result'] == 'clean'


def test_in_transaction_both_sides_is_clean(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(detector_mod, 'get_tx_state', lambda c: TxState.WRITE)
    detector = _detector(_DS(conn=conn, in_tx=True))

    detector._check_once()

    assert conn.statements == []
    assert detector.get_stats()['last_check_result'] == 'clean'


# ──────────────────── S7 线程生命周期 ────────────────────

def test_start_is_noop_when_disabled_by_config():
    detector = _detector(_DS())
    detector._config.use_orphan_detector = False

    detector.start()

    assert detector._thread is None


def test_start_twice_keeps_single_thread_and_stop_joins(monkeypatch):
    detector = _detector(_DS(), interval=0.01)
    monkeypatch.setattr(detector, '_check_once', lambda: None)

    detector.start()
    first_thread = detector._thread
    detector.start()  # 重复启动不应新建线程
    assert detector._thread is first_thread

    detector.stop()
    assert not first_thread.is_alive()


def test_run_loop_swallows_iteration_errors(monkeypatch):
    detector = _detector(_DS(), interval=0.01)
    calls = []

    def _boom():
        calls.append(1)
        detector._stop = True  # 一轮失败后立即退出循环，避免依赖固定 sleep
        raise RuntimeError('iteration failed')

    monkeypatch.setattr(detector, '_check_once', _boom)

    detector._run()  # 同步跑一轮，不抛异常即通过

    assert calls == [1]


def test_get_stats_exposes_config_and_state():
    detector = _detector(_DS(), interval=45.0)

    stats = detector.get_stats()

    assert stats['interval_sec'] == 45.0
    assert stats['deployment_state'] == 'test'
    assert stats['check_count'] == 0
    assert stats['last_check_result'] == 'init'
