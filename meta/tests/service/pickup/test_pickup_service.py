# -*- coding: utf-8 -*-
"""提货服务测试（T10 / T23：取号 / 核销 / 幂等 / 代提双因子）

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md §6.7

覆盖:
  · 提货单与履约单 1:1；pickup_code 走统一取号（本文件替换门面以隔离序列引擎）
  · 部分提货 60+40 → qty_fulfilled 派生为 100；首提时间只读不回写
  · 同一 request_id 重放幂等不重复累计；已核销后再提交按重复核销拒绝
  · 代提双因子（姓名 + 手机后四位）缺失 / 不匹配被拒
  · 超量核销与非法状态被拒
"""

import os
from contextlib import contextmanager
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.document_number_service import DocumentNumberService
from meta.services.pickup_service import PickupError, PickupService

_SCHEMA = """
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_no TEXT,
    order_id INTEGER,
    fulfillment_type TEXT,
    execution_channel TEXT,
    status TEXT,
    fulfillment_derived_at TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER,
    order_line_id INTEGER,
    superseded_by_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    location_id INTEGER,
    qty_requested REAL,
    qty_fulfilled REAL,
    qty_cancelled REAL,
    status TEXT,
    picked_up_at TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE fulfillment_pickups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER,
    pickup_code TEXT,
    pickup_mode TEXT,
    pickup_location_id INTEGER,
    authorized_pickup_name TEXT,
    authorized_pickup_phone TEXT,
    ready_at TEXT,
    pickup_expires_at TEXT,
    picked_up_at TEXT,
    pickup_operator_id TEXT,
    status TEXT,
    created_at TEXT,
    updated_at TEXT,
    created_by TEXT,
    updated_by TEXT
);
CREATE TABLE fulfillment_pickup_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_pickup_id INTEGER,
    fulfillment_line_id INTEGER,
    seq INTEGER,
    qty_picked REAL,
    picked_at TEXT,
    operator_id TEXT,
    idempotency_key TEXT,
    created_at TEXT,
    created_by TEXT
);
CREATE TABLE change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type TEXT,
    object_id INTEGER,
    event_type TEXT,
    changed_fields TEXT,
    old_values TEXT,
    new_values TEXT,
    payload TEXT,
    channels TEXT,
    status TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at TEXT,
    delivered_at TEXT,
    audit_log_id INTEGER,
    retention_until TEXT
);
"""


class _MemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])

    def insert(self, table, data):
        columns = list(data.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        return self.conn.execute(sql, [data[c] for c in columns]).lastrowid

    def update(self, table, id_value, data):
        columns = list(data.keys())
        sql = 'UPDATE %s SET %s WHERE id = ?' % (
            table, ', '.join('%s = ?' % column for column in columns))
        self.conn.execute(sql, [data[c] for c in columns] + [id_value])
        return True

    @contextmanager
    def transaction(self):
        try:
            yield
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise


def _db():
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    conn.execute(
        "INSERT INTO fulfillment_orders (id, fulfillment_no, order_id, status) "
        "VALUES (100, 'FO-202612-0001', 10, 'in_progress')")
    conn.execute(
        "INSERT INTO fulfillment_order_lines "
        "(id, fulfillment_order_id, order_line_id, qty_requested, qty_fulfilled, "
        " qty_cancelled, status) VALUES (900, 100, 501, 100, 0, 0, 'packed')")
    return conn


@pytest.fixture(autouse=True)
def _stub_numbering(monkeypatch):
    monkeypatch.setattr(
        DocumentNumberService, 'allocate_for',
        lambda self, object_type, payload, required=False: 'PKU-20261209-000001')


def _svc(conn):
    return PickupService(_MemDS(conn))


def _pickup(conn):
    return _MemDS(conn).query('SELECT * FROM fulfillment_pickups')[0]


def _line(conn):
    return _MemDS(conn).query('SELECT * FROM fulfillment_order_lines WHERE id = 900')[0]


def _ready(conn, **kwargs):
    svc = _svc(conn)
    pickup = svc.ensure_pickup(100, ready_at='2026-12-09 10:00:00', **kwargs)
    return svc.mark_ready(pickup['id'])


def test_ensure_pickup_is_one_to_one_and_uses_numbering():
    conn = _db()
    svc = _svc(conn)

    first = svc.ensure_pickup(100, pickup_mode='curbside', ready_at='2026-12-09')
    second = svc.ensure_pickup(100)

    assert first['id'] == second['id']
    assert first['pickup_code'] == 'PKU-20261209-000001'
    assert first['pickup_location_id'] is None
    assert first['status'] == 'pending'


def test_full_pickup_fulfills_line_and_completes_order():
    conn = _db()
    _ready(conn)

    result = _svc(conn).confirm_pickup(
        100, request_id='req-1',
        lines=[{'fulfillment_line_id': 900, 'qty_picked': 100}],
        pickup_code='PKU-20261209-000001', operator_id='u1')

    assert _line(conn)['qty_fulfilled'] == 100
    assert _line(conn)['status'] == 'fulfilled'
    assert _line(conn)['picked_up_at']
    assert _pickup(conn)['status'] == 'completed'
    assert _pickup(conn)['picked_up_at'] == result['picked_up_at']
    assert result['order_status'] == 'completed'


def test_partial_pickups_accumulate_to_100():
    conn = _db()
    _ready(conn)
    svc = _svc(conn)

    first = svc.confirm_pickup(
        100, request_id='req-60',
        lines=[{'fulfillment_line_id': 900, 'qty_picked': 60}])
    assert _line(conn)['qty_fulfilled'] == 60
    assert _line(conn)['status'] == 'partially_fulfilled'
    assert _pickup(conn)['status'] == 'ready'
    order = _MemDS(conn).query(
        'SELECT status, fulfillment_derived_at FROM fulfillment_orders '
        'WHERE id = 100')[0]
    assert order['status'] == 'in_progress'
    assert order['fulfillment_derived_at']
    first_picked_at = _pickup(conn)['picked_up_at']
    assert first_picked_at

    svc.confirm_pickup(
        100, request_id='req-40',
        lines=[{'fulfillment_line_id': 900, 'qty_picked': 40}])

    assert _line(conn)['qty_fulfilled'] == 100
    assert _line(conn)['status'] == 'fulfilled'
    assert _pickup(conn)['status'] == 'completed'
    # 首提时间只读投影，不被第二次核销覆盖
    assert _pickup(conn)['picked_up_at'] == first_picked_at
    assert first['idempotent'] is False


def test_replay_same_request_id_is_idempotent():
    conn = _db()
    _ready(conn)
    svc = _svc(conn)
    payload = dict(request_id='req-1',
                   lines=[{'fulfillment_line_id': 900, 'qty_picked': 60}])

    first = svc.confirm_pickup(100, **payload)
    second = svc.confirm_pickup(100, **payload)

    assert first['idempotent'] is False
    assert second['idempotent'] is True
    assert second['pickup_lines']
    assert _line(conn)['qty_fulfilled'] == 60
    rows = _MemDS(conn).query('SELECT * FROM fulfillment_pickup_lines')
    assert len(rows) == 1


def test_confirm_after_completed_is_rejected():
    conn = _db()
    _ready(conn)
    svc = _svc(conn)
    svc.confirm_pickup(
        100, request_id='req-1',
        lines=[{'fulfillment_line_id': 900, 'qty_picked': 100}])

    with pytest.raises(PickupError) as exc:
        svc.confirm_pickup(
            100, request_id='req-2',
            lines=[{'fulfillment_line_id': 900, 'qty_picked': 1}])
    assert exc.value.rule == 'PICKUP_ALREADY_CONFIRMED'


def test_authorized_pickup_requires_two_factors():
    conn = _db()
    _ready(conn, authorized_pickup_name='张三', authorized_pickup_phone='13800001234')
    svc = _svc(conn)
    lines = [{'fulfillment_line_id': 900, 'qty_picked': 100}]

    with pytest.raises(PickupError) as exc:
        svc.confirm_pickup(100, request_id='req-1', lines=lines)
    assert exc.value.rule == 'PICKUP_AUTH_FACTOR_REQUIRED'

    with pytest.raises(PickupError) as exc:
        svc.confirm_pickup(100, request_id='req-1', lines=lines,
                           verify_name='张三', verify_phone_tail='9999')
    assert exc.value.rule == 'PICKUP_AUTH_FACTOR_MISMATCH'

    result = svc.confirm_pickup(100, request_id='req-1', lines=lines,
                                verify_name='张三', verify_phone_tail='1234')
    assert result['pickup_status'] == 'completed'


def test_pickup_code_mismatch_and_over_quantity_are_rejected():
    conn = _db()
    _ready(conn)
    svc = _svc(conn)
    lines = [{'fulfillment_line_id': 900, 'qty_picked': 10}]

    with pytest.raises(PickupError) as exc:
        svc.confirm_pickup(100, request_id='req-1', lines=lines,
                           pickup_code='PKU-WRONG')
    assert exc.value.rule == 'PICKUP_CODE_MISMATCH'

    with pytest.raises(PickupError) as exc:
        svc.confirm_pickup(
            100, request_id='req-2',
            pickup_code='PKU-20261209-000001',
            lines=[{'fulfillment_line_id': 900, 'qty_picked': 101}])
    assert exc.value.rule == 'PICKUP_QTY_EXCEEDED'


def test_expire_requires_open_status():
    conn = _db()
    pickup = _svc(conn).ensure_pickup(100, ready_at='2026-12-09')

    expired = _svc(conn).expire(pickup['id'])

    assert expired['status'] == 'expired'
    with pytest.raises(PickupError) as exc:
        _svc(conn).mark_ready(pickup['id'])
    assert exc.value.rule == 'PICKUP_STATE_INVALID'


# ------------------------------------------------- 物化 apply 模式切换（v495）


def test_shadow_mode_still_compares_after_legacy_write(monkeypatch):
    """默认（不设环境变量）保持影子行为：旧写路径 + 调用 shadow_compare。"""
    import meta.services.pickup_service as pickup_module

    conn = _db()
    _ready(conn)
    monkeypatch.delenv('FULFILLMENT_QTY_MATERIALIZER_MODE', raising=False)
    seen = []

    def spy(ds, line_ids, reason=''):
        seen.append(list(line_ids))
        return []

    monkeypatch.setattr(pickup_module, 'shadow_compare', spy)

    _svc(conn).confirm_pickup(
        100, request_id='req-shadow',
        lines=[{'fulfillment_line_id': 900, 'qty_picked': 100}])

    assert _line(conn)['qty_fulfilled'] == 100
    assert seen == [[900]]


def test_apply_mode_uses_materializer_and_skips_shadow_compare(monkeypatch):
    """apply 模式：qty_fulfilled = pickup 流水 SUM，且不再调用 shadow_compare。"""
    import meta.services.pickup_service as pickup_module

    conn = _db()
    _ready(conn)
    conn.execute(
        "UPDATE fulfillment_orders SET fulfillment_type = 'pickup', "
        "execution_channel = 'pickup' WHERE id = 100")
    monkeypatch.setenv('FULFILLMENT_QTY_MATERIALIZER_MODE', 'apply')

    def boom(ds, line_ids, reason=''):
        raise AssertionError('apply 模式不应调用 shadow_compare')

    monkeypatch.setattr(pickup_module, 'shadow_compare', boom)

    calls = []
    real_recompute = pickup_module.recompute_line

    def spy(ds, line_id, reason='', write=False):
        calls.append({'line_id': line_id, 'reason': reason, 'write': write})
        return real_recompute(ds, line_id, reason=reason, write=write)

    monkeypatch.setattr(pickup_module, 'recompute_line', spy)

    _svc(conn).confirm_pickup(
        100, request_id='req-apply',
        lines=[{'fulfillment_line_id': 900, 'qty_picked': 100}])

    picked_sum = _MemDS(conn).query(
        'SELECT SUM(qty_picked) AS total FROM fulfillment_pickup_lines '
        'WHERE fulfillment_line_id = 900')[0]['total']
    assert _line(conn)['qty_fulfilled'] == picked_sum == 100
    assert calls == [{'line_id': 900, 'reason': 'pickup_confirm', 'write': True}]

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
