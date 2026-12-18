# -*- coding: utf-8 -*-
"""P5 服务进度口径（G-11）与 C14 服务额度测试。

覆盖:
  · 计划行按订单行 `service_progress_basis`（qty / amount / percent）分流校验
  · 金额口径 Σ promised_amount ≤ 订单行金额；百分比口径 Σ ≤ 100
  · 订单行已有计划行时禁止切换口径（PO_PROGRESS_BASIS_LOCKED）
  · 收货 C14：金额口径验收行必填 accepted_amount，
    累计已过账验收金额 + 本单 ≤ service_value_limit
  · 旧库缺列 fail-open 按 qty 口径
"""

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

from meta.services.purchase_order_guard_service import (
    PurchaseOrderGuardError,
    PurchaseOrderGuardService,
)
from meta.services.receipt.posting_mixin import ReceiptPostingMixin

_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, status TEXT, document_type_id INTEGER,
    order_date TEXT, currency_id INTEGER, purchase_org_id INTEGER,
    purchase_legal_entity_id INTEGER, supplier_party_id INTEGER,
    exchange_rate REAL, exchange_rate_type TEXT, exchange_rate_date TEXT,
    approval_status TEXT, project_id INTEGER
);
CREATE TABLE purchase_order_lines (
    id INTEGER PRIMARY KEY, order_id INTEGER, line_type_id INTEGER,
    item_id INTEGER, uom_id INTEGER, qty REAL, unit_price REAL,
    net_amount REAL, tax_code_id INTEGER, tax_rate_percent REAL,
    tax_recoverable INTEGER DEFAULT 1, parent_line_id INTEGER,
    pricing_mode TEXT, service_progress_basis TEXT NOT NULL DEFAULT 'qty',
    service_value_limit REAL, header_discount_amount REAL,
    header_surcharge_amount REAL, status TEXT DEFAULT 'open'
);
CREATE TABLE purchase_order_schedules (
    id INTEGER PRIMARY KEY, order_id INTEGER, line_id INTEGER,
    schedule_no INTEGER, schedule_kind TEXT, promised_date TEXT,
    promised_qty REAL, promised_amount REAL, promised_percent REAL, status TEXT
);
CREATE TABLE demand_allocations (
    id INTEGER PRIMARY KEY, demand_bo TEXT, demand_id INTEGER,
    demand_line_id INTEGER, target_bo TEXT, target_id INTEGER,
    target_line_id INTEGER, target_schedule_id INTEGER, qty REAL,
    status TEXT, reversed_at TEXT, project_id INTEGER,
    project_task_id INTEGER, charge_basis TEXT
);
CREATE TABLE receipts (
    id INTEGER PRIMARY KEY, status TEXT, reversal_of_receipt_id INTEGER
);
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY, receipt_id INTEGER, schedule_id INTEGER,
    qty_received REAL, qty_rejected REAL, accepted_amount REAL
);
INSERT INTO purchase_orders (id, status) VALUES (1, 'confirmed');
INSERT INTO purchase_order_lines
    (id, order_id, qty, unit_price, net_amount, service_progress_basis)
VALUES (1, 1, 10, 10, 100, 'qty');
"""

_SCHEMA_LEGACY = _SCHEMA.replace(
    ", service_progress_basis TEXT NOT NULL DEFAULT 'qty'", '').replace(
    ", service_progress_basis)\nVALUES (1, 1, 10, 10, 100, 'qty')",
    ')\nVALUES (1, 1, 10, 10, 100)')
#: 连 service_value_limit 也缺失的旧库（C14 应 fail-open 跳过）
_SCHEMA_NO_LIMIT = _SCHEMA.replace('service_value_limit REAL, ', '')


class _MemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))


def _conn(schema=_SCHEMA):
    connection = _p2_mem_conn()
    connection.executescript(schema)
    return connection


def _guard(conn):
    return PurchaseOrderGuardService(_MemDS(conn))


def _set_basis(conn, basis):
    conn.execute('UPDATE purchase_order_lines SET service_progress_basis = ? '
                 'WHERE id = 1', [basis])


def _schedule(conn, schedule_id, **values):
    fields = {'order_id': 1, 'line_id': 1, 'schedule_no': schedule_id,
              'promised_date': '2026-12-01', 'status': 'planned'}
    fields.update(values)
    columns = ', '.join(fields)
    marks = ', '.join(['?'] * len(fields))
    conn.execute(
        'INSERT INTO purchase_order_schedules (id, {0}) VALUES (?, {1})'.format(
            columns, marks),
        [schedule_id] + list(fields.values()))


def _expect_rule(call, rule):
    with pytest.raises(PurchaseOrderGuardError) as caught:
        call()
    assert caught.value.rule == rule


_BASE = {
    'order_id': 1, 'line_id': 1, 'promised_date': '2026-12-01',
    'schedule_no': 1,
}


# ---------------------------------------------------------------- 计划行口径
def test_amount_basis_requires_promised_amount():
    conn = _conn()
    _set_basis(conn, 'amount')
    data = dict(_BASE, promised_qty=5)
    _expect_rule(
        lambda: _guard(conn).validate_schedule_write(data),
        'PO_SCHEDULE_AMOUNT_POSITIVE')


def test_amount_basis_cap():
    conn = _conn()
    _set_basis(conn, 'amount')
    _schedule(conn, 1, promised_amount=60)
    data = dict(_BASE, schedule_no=2)
    data['promised_amount'] = 50
    _expect_rule(
        lambda: _guard(conn).validate_schedule_write(data),
        'PO_SCHEDULE_AMOUNT_EXCEEDED')


def test_amount_basis_within_cap():
    conn = _conn()
    _set_basis(conn, 'amount')
    _schedule(conn, 1, promised_amount=60)
    data = dict(_BASE, schedule_no=2)
    data['promised_amount'] = 40
    _guard(conn).validate_schedule_write(data)  # 60 + 40 = 100，不抛


def test_percent_basis_range_and_cap():
    conn = _conn()
    _set_basis(conn, 'percent')
    data = dict(_BASE)
    data['promised_percent'] = 0
    _expect_rule(
        lambda: _guard(conn).validate_schedule_write(data),
        'PO_SCHEDULE_PERCENT_RANGE')

    _schedule(conn, 1, promised_percent=40)
    data = dict(_BASE, schedule_no=2)
    data['promised_percent'] = 70
    _expect_rule(
        lambda: _guard(conn).validate_schedule_write(data),
        'PO_SCHEDULE_PERCENT_EXCEEDED')


def test_percent_basis_within_cap():
    conn = _conn()
    _set_basis(conn, 'percent')
    _schedule(conn, 1, promised_percent=40)
    data = dict(_BASE, schedule_no=2)
    data['promised_percent'] = 60
    _guard(conn).validate_schedule_write(data)  # 40 + 60 = 100


def test_qty_basis_cap():
    conn = _conn()
    _schedule(conn, 1, promised_qty=6)
    data = dict(_BASE, schedule_no=2)
    data['promised_qty'] = 5
    _expect_rule(
        lambda: _guard(conn).validate_schedule_write(data),
        'PO_SCHEDULE_QTY_EXCEEDED')


def test_legacy_schema_falls_back_to_qty():
    conn = _conn(_SCHEMA_LEGACY)
    data = dict(_BASE)
    data['promised_qty'] = 5
    _guard(conn).validate_schedule_write(data)  # 旧库无口径列 → 按 qty，正常


# ---------------------------------------------------------------- 口径切换锁
def test_invalid_progress_basis():
    conn = _conn()
    _expect_rule(
        lambda: _guard(conn)._validate_progress_basis(
            {'service_progress_basis': 'unit'}, {}, True),
        'PO_PROGRESS_BASIS_INVALID')


def test_progress_basis_locked_when_schedule_exists():
    conn = _conn()
    _schedule(conn, 1, promised_qty=5)
    old = {'id': 1, 'service_progress_basis': 'qty'}
    _expect_rule(
        lambda: _guard(conn)._validate_progress_basis(
            {'service_progress_basis': 'amount'}, old, False),
        'PO_PROGRESS_BASIS_LOCKED')


def test_progress_basis_switch_allowed_without_schedule():
    conn = _conn()
    old = {'id': 1, 'service_progress_basis': 'qty'}
    # 无计划行 → 允许切换
    _guard(conn)._validate_progress_basis(
        {'service_progress_basis': 'amount'}, old, False)


# ---------------------------------------------------------------- C14 服务额度
class _PostingSvc(ReceiptPostingMixin):
    def __init__(self, conn):
        self.ds = _MemDS(conn)


def _service_item(line_id=1, schedule_id=1, **line):
    return {
        'order_line': {'id': line_id},
        'schedule': {'id': schedule_id, 'line_id': line_id,
                     'schedule_kind': 'service'},
        'line': dict({'schedule_id': schedule_id, 'qty_received': 0,
                      'qty_rejected': 0}, **line),
        'net': 0,
    }


def _seed_posted_amount(conn, amount, status='posted'):
    conn.execute('INSERT INTO receipts (id, status) VALUES (1, ?)', [status])
    conn.execute(
        'INSERT INTO receipt_lines (id, receipt_id, schedule_id, accepted_amount) '
        'VALUES (1, 1, 1, ?)', [amount])


def test_c14_amount_basis_requires_accepted_amount():
    conn = _conn()
    _set_basis(conn, 'amount')
    conn.execute('UPDATE purchase_order_lines SET service_value_limit = 100 '
                 'WHERE id = 1')
    _schedule(conn, 1, schedule_kind='service')
    item = _service_item()
    with pytest.raises(Exception) as caught:
        _PostingSvc(conn)._assert_service_value_limit([item])
    assert caught.value.rule == 'RC_ACCEPTED_AMOUNT_REQUIRED'


def test_c14_amount_basis_accumulated_over_limit():
    conn = _conn()
    _set_basis(conn, 'amount')
    conn.execute('UPDATE purchase_order_lines SET service_value_limit = 100 '
                 'WHERE id = 1')
    _schedule(conn, 1, schedule_kind='service')
    _seed_posted_amount(conn, 60)
    item = _service_item(accepted_amount=50)
    with pytest.raises(Exception) as caught:
        _PostingSvc(conn)._assert_service_value_limit([item])
    assert caught.value.rule == 'RC_SERVICE_VALUE_LIMIT'


def test_c14_amount_basis_within_limit():
    conn = _conn()
    _set_basis(conn, 'amount')
    conn.execute('UPDATE purchase_order_lines SET service_value_limit = 100 '
                 'WHERE id = 1')
    _schedule(conn, 1, schedule_kind='service')
    _seed_posted_amount(conn, 60)
    item = _service_item(accepted_amount=40)
    _PostingSvc(conn)._assert_service_value_limit([item])  # 60 + 40 = 100


def test_c14_qty_basis_ignores_accepted_amount():
    conn = _conn()
    conn.execute('UPDATE purchase_order_lines SET service_value_limit = 100 '
                 'WHERE id = 1')
    _schedule(conn, 1, schedule_kind='service')
    # 数量口径：本次净收 11 × 单价 10 = 110 > 100
    item = _service_item(qty_received=11)
    item['net'] = 11
    with pytest.raises(Exception) as caught:
        _PostingSvc(conn)._assert_service_value_limit([item])
    assert caught.value.rule == 'RC_SERVICE_VALUE_LIMIT'


def test_c14_non_service_schedule_skipped():
    conn = _conn()
    _schedule(conn, 1, schedule_kind='delivery')
    item = _service_item()
    _PostingSvc(conn)._assert_service_value_limit([item])  # 非服务行不校验


def test_c14_legacy_schema_enforces_qty_basis():
    conn = _conn(_SCHEMA_LEGACY)
    conn.execute('UPDATE purchase_order_lines SET service_value_limit = 100 '
                 'WHERE id = 1')
    _schedule(conn, 1, schedule_kind='service')
    # 旧库无口径列 → 按 qty：本次净收 11 × 单价 10 = 110 > 100
    item = _service_item(qty_received=11)
    item['net'] = 11
    with pytest.raises(Exception) as caught:
        _PostingSvc(conn)._assert_service_value_limit([item])
    assert caught.value.rule == 'RC_SERVICE_VALUE_LIMIT'


def test_c14_legacy_schema_without_limit_fail_open():
    conn = _conn(_SCHEMA_NO_LIMIT)
    _schedule(conn, 1, schedule_kind='service')
    item = _service_item(qty_received=99)
    item['net'] = 99
    # 额度列缺失 → fail-open 不阻断历史数据收货
    _PostingSvc(conn)._assert_service_value_limit([item])

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
