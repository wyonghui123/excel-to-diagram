# -*- coding: utf-8 -*-
"""P3 服务双链路验收测试（spec-oms-generic-fulfillment-execution §15.5 / §16.6）。

覆盖:
  C9  累计验收量不得超过承诺量（accept 拒绝超验）
  C10 验收事实唯一真源 = service_events（幂等键去重，不重复累计）
  C11 completed 当且仅当 accepted_qty >= promised_qty（守卫拦截）
  C15 accepted_* 物化只读 + 已验收后 promised_qty 不得下调
  C14 采购服务累计验收金额不得超过订单行 service_value_limit
  C16 未满足验收门禁禁止开票（plan_line_completed / accepted_qty）
  §15.5 无法完成：close(unable) 取消计划行并同步取消工单

测试策略：内存 SQLite 真 SQL（事件汇总依赖 JSON1，必须真库）。
"""

import json
import os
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

from meta.services.customer_invoice.common import CustomerInvoiceError
from meta.services.customer_invoice.lookup_mixin import InvoiceLookupMixin
from meta.services.receipt.common import ReceiptError
from meta.tests.receipt_test_doubles import MemDS, seeded_db
from meta.services.sales_order_guard_service import (
    SalesOrderGuardError,
    SalesOrderGuardService,
)
from meta.services.service_acceptance_service import (
    ERR_CLOSE_OUTCOME,
    ERR_QTY_OVERFLOW,
    ERR_SCHEDULE_KIND,
    ERR_SCHEDULE_STATUS,
    ServiceAcceptanceError,
    ServiceAcceptanceService,
    accepted_qty_total,
    requires_customer_signoff,
)

ACCEPTANCE_SCHEMA = """
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY, order_id INTEGER, line_id INTEGER,
    schedule_kind TEXT, promised_qty REAL, promised_date TEXT, status TEXT,
    accepted_qty REAL, accepted_at TEXT, accepted_by INTEGER,
    acceptance_evidence_ref TEXT, service_visit_no INTEGER
);
CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, order_id INTEGER, qty REAL);
CREATE TABLE work_orders (id INTEGER PRIMARY KEY, schedule_id INTEGER,
    status TEXT, updated_at TEXT);
CREATE TABLE service_events (
    id TEXT PRIMARY KEY, work_order_id INTEGER, event_type TEXT,
    occurred_at TEXT, actor TEXT, payload TEXT, note TEXT,
    dedupe_key TEXT UNIQUE, created_at TEXT
);
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY, order_id INTEGER, status TEXT,
    execution_channel TEXT, fulfillment_type TEXT, source_object_type TEXT,
    source_profile_key TEXT
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY, fulfillment_order_id INTEGER, order_line_id INTEGER,
    status TEXT, qty_requested REAL, qty_cancelled REAL, qty_allocated REAL,
    qty_shipped REAL, qty_fulfilled REAL, location_id INTEGER,
    allocated_at TEXT, shipped_at TEXT, delivered_at TEXT, picked_up_at TEXT,
    cancelled_at TEXT, rejected_at TEXT, reject_reason TEXT,
    status_reason TEXT, updated_at TEXT, superseded_by_line_id INTEGER,
    change_version INTEGER
);
CREATE TABLE fulfillment_source_profiles (
    id INTEGER PRIMARY KEY, profile_key TEXT, source_object_type TEXT,
    allowed_channels TEXT, enabled INTEGER, acceptance_source TEXT
);
"""


def _conn(schema=ACCEPTANCE_SCHEMA):
    conn = _p2_mem_conn()
    conn.executescript(schema)
    return conn


def _add_world(conn, promised=10.0, status='planned', accepted=0.0):
    """一条订单行 + 一条服务计划行 + 一张工单。"""
    conn.execute('INSERT INTO sales_order_lines (id, order_id, qty) '
                 'VALUES (500, 1, ?)', [promised])
    conn.execute(
        'INSERT INTO sales_order_schedules (id, order_id, line_id, schedule_kind, '
        'promised_qty, promised_date, status, accepted_qty, service_visit_no) '
        'VALUES (700, 1, 500, ?, ?, ?, ?, ?, 1)',
        ['service', promised, '2026-12-20', status, accepted])
    conn.execute('INSERT INTO work_orders (id, schedule_id, status) '
                 "VALUES (900, 700, 'in_progress')")


def _schedule_row(conn, schedule_id=700):
    cur = conn.execute('SELECT * FROM sales_order_schedules WHERE id = ?',
                       [schedule_id])
    cols = [c[0] for c in cur.description]
    return dict(zip(cols, cur.fetchone()))


# ---------------------------------------------------------------- 验收写入
def test_accept_partial_then_final_completes_schedule():
    conn = _conn()
    _add_world(conn)
    svc = ServiceAcceptanceService(MemDS(conn))

    first = svc.accept(700, qty=4, actor=1, evidence_ref='EV-1')
    assert first['duplicate'] is False
    assert first['accepted_qty'] == pytest.approx(4.0)
    row = _schedule_row(conn)
    assert row['accepted_qty'] == pytest.approx(4.0)
    assert row['status'] == 'confirmed'
    assert row['accepted_by'] == 1
    assert row['acceptance_evidence_ref'] == 'EV-1'

    second = svc.accept(700, qty=6, actor=1)
    assert second['accepted_qty'] == pytest.approx(10.0)
    assert _schedule_row(conn)['status'] == 'completed'
    assert accepted_qty_total(MemDS(conn), 700) == pytest.approx(10.0)


def test_accept_is_idempotent_by_seq():
    conn = _conn()
    _add_world(conn)
    svc = ServiceAcceptanceService(MemDS(conn))

    first = svc.accept(700, qty=3, accept_seq=1)
    again = svc.accept(700, qty=3, accept_seq=1)
    assert again['duplicate'] is True
    assert again['event_id'] == first['event_id']
    count = conn.execute(
        "SELECT COUNT(*) FROM service_events WHERE event_type = 'accept'"
    ).fetchone()[0]
    assert count == 1
    assert _schedule_row(conn)['accepted_qty'] == pytest.approx(3.0)


def test_accept_rejects_overflow():
    conn = _conn()
    _add_world(conn, promised=10.0)
    svc = ServiceAcceptanceService(MemDS(conn))

    with pytest.raises(ServiceAcceptanceError) as exc:
        svc.accept(700, qty=11)
    assert exc.value.code == ERR_QTY_OVERFLOW
    assert _schedule_row(conn)['accepted_qty'] in (None, 0.0)


def test_accept_respects_cancelled_fulfillment_remaining():
    """C9：上限取 qty_requested − qty_cancelled（10 − 4 = 6）。"""
    conn = _conn()
    _add_world(conn, promised=10.0)
    conn.execute(
        "INSERT INTO fulfillment_orders (id, order_id, status, execution_channel) "
        "VALUES (300, 1, 'open', 'acceptance')")
    conn.execute(
        'INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, '
        "order_line_id, status, qty_requested, qty_cancelled, qty_fulfilled) "
        "VALUES (301, 300, 500, 'pending', 10, 4, 0)")
    svc = ServiceAcceptanceService(MemDS(conn))

    with pytest.raises(ServiceAcceptanceError) as exc:
        svc.accept(700, qty=7)
    assert exc.value.code == ERR_QTY_OVERFLOW
    assert exc.value.detail.get('remaining') == pytest.approx(6.0)


def test_accept_requires_service_kind():
    conn = _conn()
    _add_world(conn)
    conn.execute("UPDATE sales_order_schedules SET schedule_kind = 'delivery' "
                 'WHERE id = 700')
    svc = ServiceAcceptanceService(MemDS(conn))

    with pytest.raises(ServiceAcceptanceError) as exc:
        svc.accept(700, qty=1)
    assert exc.value.code == ERR_SCHEDULE_KIND


def test_rejected_outcome_does_not_accumulate():
    conn = _conn()
    _add_world(conn)
    svc = ServiceAcceptanceService(MemDS(conn))

    result = svc.accept(700, outcome='rejected')
    assert result['accepted_qty'] == pytest.approx(0.0)
    assert _schedule_row(conn)['accepted_qty'] == pytest.approx(0.0)
    assert accepted_qty_total(MemDS(conn), 700) == pytest.approx(0.0)


def test_accept_advances_acceptance_fulfillment_line():
    conn = _conn()
    _add_world(conn, promised=5.0)
    conn.execute(
        "INSERT INTO fulfillment_orders (id, order_id, status, execution_channel) "
        "VALUES (300, 1, 'open', 'acceptance')")
    conn.execute(
        'INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, '
        "order_line_id, status, qty_requested, qty_cancelled, qty_fulfilled) "
        "VALUES (301, 300, 500, 'pending', 5, 0, 0)")
    svc = ServiceAcceptanceService(MemDS(conn))

    svc.accept(700, qty=2)
    line = conn.execute('SELECT status, qty_fulfilled FROM fulfillment_order_lines '
                        'WHERE id = 301').fetchone()
    assert line[0] == 'partially_fulfilled'
    assert line[1] == pytest.approx(2.0)

    svc.accept(700, qty=3)
    line = conn.execute('SELECT status, qty_fulfilled FROM fulfillment_order_lines '
                        'WHERE id = 301').fetchone()
    assert line[0] == 'fulfilled'
    assert line[1] == pytest.approx(5.0)


def test_requires_customer_signoff_reads_profile():
    conn = _conn()
    _add_world(conn)
    conn.execute(
        "INSERT INTO fulfillment_orders (id, order_id, execution_channel, "
        "source_object_type, source_profile_key) "
        "VALUES (300, 1, 'acceptance', 'service_order', 'svc-sign')")
    conn.execute(
        'INSERT INTO fulfillment_order_lines (id, fulfillment_order_id, '
        "order_line_id, status) VALUES (301, 300, 500, 'pending')")
    conn.execute(
        'INSERT INTO fulfillment_source_profiles (id, profile_key, enabled, '
        "acceptance_source) VALUES (1, 'svc-sign', 1, 'customer_signoff')")
    ds = MemDS(conn)

    assert requires_customer_signoff(ds, 700) is True
    conn.execute("UPDATE fulfillment_source_profiles SET acceptance_source = 'none'")
    assert requires_customer_signoff(ds, 700) is False


def test_close_unable_cancels_schedule_and_work_order():
    """§15.5：无法完成 ⇒ 计划行 cancelled + 工单同步取消（R-ST-8）。"""
    conn = _conn()
    _add_world(conn)
    svc = ServiceAcceptanceService(MemDS(conn))

    result = svc.close(700, outcome='unable', reason='客户现场无法作业')

    assert result['duplicate'] is False
    assert result['outcome'] == 'unable'
    assert result['schedule_status'] == 'cancelled'
    assert _schedule_row(conn)['status'] == 'cancelled'
    wo_status = conn.execute(
        'SELECT status FROM work_orders WHERE id = 900').fetchone()[0]
    assert wo_status == 'Cancelled'
    payload = json.loads(conn.execute(
        "SELECT payload FROM service_events WHERE event_type = 'close'"
    ).fetchone()[0])
    assert payload['kind'] == 'customer_acceptance'
    assert payload['outcome'] == 'unable'
    assert payload['schedule_id'] == 700


def test_close_is_idempotent():
    conn = _conn()
    _add_world(conn)
    svc = ServiceAcceptanceService(MemDS(conn))

    first = svc.close(700, close_seq=1)
    again = svc.close(700, close_seq=1)

    assert again['duplicate'] is True
    assert again['event_id'] == first['event_id']
    count = conn.execute(
        "SELECT COUNT(*) FROM service_events WHERE event_type = 'close'"
    ).fetchone()[0]
    assert count == 1


def test_close_rejects_completed_schedule():
    conn = _conn()
    _add_world(conn, status='completed', accepted=10.0)
    svc = ServiceAcceptanceService(MemDS(conn))

    with pytest.raises(ServiceAcceptanceError) as exc:
        svc.close(700)
    assert exc.value.code == ERR_SCHEDULE_STATUS


def test_close_rejects_unknown_outcome():
    conn = _conn()
    _add_world(conn)
    svc = ServiceAcceptanceService(MemDS(conn))

    with pytest.raises(ServiceAcceptanceError) as exc:
        svc.close(700, outcome='maybe')
    assert exc.value.code == ERR_CLOSE_OUTCOME


# ---------------------------------------------------------- 计划行守卫 C15
def _guard_ds():
    conn = _p2_mem_conn()
    conn.execute('CREATE TABLE sales_orders (id INTEGER PRIMARY KEY, status TEXT)')
    conn.execute('CREATE TABLE sales_order_lines (id INTEGER PRIMARY KEY, '
                 'order_id INTEGER, qty REAL)')
    return MemDS(conn)


def _guard():
    return SalesOrderGuardService(_guard_ds())


def _service_row(**extra):
    row = {'id': 700, 'order_id': 1, 'line_id': 500, 'schedule_kind': 'service',
           'service_visit_no': 1, 'promised_qty': 10.0, 'status': 'confirmed',
           'promised_date': '2026-12-20', 'accepted_qty': 0}
    row.update(extra)
    return row


def test_guard_rejects_manual_accepted_qty_write():
    with pytest.raises(SalesOrderGuardError) as exc:
        _guard().validate_schedule_write(
            _service_row(accepted_qty=5), _service_row(accepted_qty=0),
            is_create=False)
    assert exc.value.rule == 'SERVICE_ACCEPTANCE_READONLY'


def test_guard_rejects_promised_below_accepted():
    with pytest.raises(SalesOrderGuardError) as exc:
        _guard().validate_schedule_write(
            _service_row(promised_qty=3, accepted_qty=5),
            _service_row(promised_qty=10, accepted_qty=5), is_create=False)
    assert exc.value.rule == 'SERVICE_PROMISED_BELOW_ACCEPTED'


def test_guard_rejects_completed_without_full_acceptance():
    with pytest.raises(SalesOrderGuardError) as exc:
        _guard().validate_schedule_write(
            _service_row(status='completed', accepted_qty=4),
            _service_row(status='confirmed', accepted_qty=4), is_create=False)
    assert exc.value.rule == 'SERVICE_ACCEPT_NOT_COMPLETED'


def test_guard_allows_completed_when_fully_accepted():
    _guard().validate_schedule_write(
        _service_row(status='completed', accepted_qty=10),
        _service_row(status='confirmed', accepted_qty=10), is_create=False)


# -------------------------------------------------- 采购服务额度校验 C14
def _service_receipt_db():
    conn = seeded_db()
    conn.execute('ALTER TABLE purchase_order_lines ADD COLUMN unit_price REAL')
    conn.execute('ALTER TABLE purchase_order_lines '
                 'ADD COLUMN service_value_limit REAL')
    conn.execute('UPDATE purchase_order_lines SET unit_price = 100, '
                 'service_value_limit = 250 WHERE id = 100')
    conn.execute("UPDATE purchase_order_schedules SET schedule_kind = 'service' "
                 'WHERE id = 1')
    return conn


def _create_receipt(conn, qty):
    from meta.services.receipt_service import ReceiptService
    svc = ReceiptService(MemDS(conn))
    return svc.create_receipt(
        {'document_type_id': 1, 'receipt_date': '2026-12-01',
         'source_doc_id': 1},
        [{'schedule_id': 1, 'qty_received': qty}])


def test_receipt_rejects_over_service_value_limit():
    conn = _service_receipt_db()
    from meta.services.receipt_service import ReceiptService
    svc = ReceiptService(MemDS(conn))

    first = _create_receipt(conn, 2)
    svc.post(first['id'])
    second = _create_receipt(conn, 1)
    with pytest.raises(ReceiptError) as exc:
        svc.post(second['id'])
    assert exc.value.rule == 'RC_SERVICE_VALUE_LIMIT'


def test_receipt_without_limit_is_not_blocked():
    conn = seeded_db()
    from meta.services.receipt_service import ReceiptService
    svc = ReceiptService(MemDS(conn))
    receipt = _create_receipt(conn, 100)
    assert svc.post(receipt['id'])['status'] == 'posted'


# -------------------------------------------------- 开票验收门禁 C16
def _gate_ds(rows):
    conn = _conn("""
    CREATE TABLE sales_order_schedules (
        id INTEGER PRIMARY KEY, line_id INTEGER, schedule_kind TEXT,
        status TEXT, accepted_qty REAL
    );
    """)
    for row in rows:
        conn.execute(
            'INSERT INTO sales_order_schedules (id, line_id, schedule_kind, '
            'status, accepted_qty) VALUES (?, ?, ?, ?, ?)', row)
    return MemDS(conn)


def _gate(rows, **schedule):
    lookup = InvoiceLookupMixin()
    lookup.ds = _gate_ds(rows)
    payload = {'schedule_id': 1, 'line_id': 500}
    payload.update(schedule)
    return lookup._assert_acceptance_gate(payload)


def test_gate_none_allows_invoice():
    _gate([])


def test_gate_plan_line_completed_blocks_pending_service_line():
    rows = [(1, 500, 'service', 'confirmed', 0)]
    with pytest.raises(CustomerInvoiceError) as exc:
        _gate(rows, acceptance_gate='plan_line_completed')
    assert exc.value.rule == 'INVOICE_ACCEPTANCE_GATE_BLOCKED'


def test_gate_plan_line_completed_without_service_line_fails_closed():
    with pytest.raises(CustomerInvoiceError):
        _gate([], acceptance_gate='plan_line_completed')


def test_gate_accepted_qty_requires_enough_acceptance():
    rows = [(1, 500, 'service', 'confirmed', 4)]
    with pytest.raises(CustomerInvoiceError):
        _gate(rows, acceptance_gate='accepted_qty', billing_qty=10)

    rows = [(1, 500, 'service', 'completed', 10)]
    _gate(rows, acceptance_gate='accepted_qty', billing_qty=10)


def test_gate_accepted_qty_requires_billing_qty_snapshot():
    rows = [(1, 500, 'service', 'completed', 10)]
    with pytest.raises(CustomerInvoiceError):
        _gate(rows, acceptance_gate='accepted_qty')

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
