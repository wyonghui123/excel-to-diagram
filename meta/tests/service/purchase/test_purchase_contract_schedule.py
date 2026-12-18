# -*- coding: utf-8 -*-
"""采购合同期次计划 G-PC-10（Wave B / 阶段 11）验收。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §3

覆盖:
  · 量 / 比例二选一；数量型行 allow 比例、价值型行只允许比例
  · 计划量合计 ≤ 合同量、比例合计 ≤ 100（更新时排除自身）
  · 行 cancelled/closed 不可排期；日期区间与行有效期
  · 手工置 invoiced 必须有 invoice_id；里程碑类型合法性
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

from meta.services.purchase_contract_guard_service import (
    PurchaseContractGuardError,
    PurchaseContractGuardService,
)
from meta.tests.inventory_test_doubles import MemDS

_LINE_DDL = """
CREATE TABLE purchase_contract_lines (
  id INTEGER PRIMARY KEY, contract_id INTEGER, line_no TEXT,
  line_type_id INTEGER, status TEXT, contract_qty REAL,
  contract_amount REAL, min_release_qty REAL, uom_id INTEGER,
  item_id INTEGER, unit_price REAL, rate_table_id INTEGER, price_source TEXT,
  tax_code_id INTEGER, tax_rate_percent REAL, line_from TEXT, line_to TEXT,
  measure TEXT, service_start_date TEXT, service_end_date TEXT,
  service_acceptance_required INTEGER, billing_method TEXT, description TEXT
)
"""

_SCHEDULE_DDL = """
CREATE TABLE purchase_contract_schedules (
  id INTEGER PRIMARY KEY AUTOINCREMENT, contract_line_id INTEGER NOT NULL,
  period_from TEXT NOT NULL, period_to TEXT, planned_qty REAL,
  ratio_percent REAL, milestone_type TEXT,
  status TEXT NOT NULL DEFAULT 'planned', invoice_id INTEGER,
  created_at TEXT, updated_at TEXT
)
"""


def _build(line_status='open', measure='quantity', contract_qty=100.0,
           line_from='2026-01-01', line_to='2026-12-31', schedules=()):
    conn = _p2_mem_conn()
    conn.execute(_LINE_DDL)
    conn.execute(_SCHEDULE_DDL)
    conn.execute(
        'INSERT INTO purchase_contract_lines (id, contract_id, line_no, status, '
        'contract_qty, uom_id, item_id, unit_price, measure, line_from, line_to) '
        'VALUES (11, 1, ?, ?, ?, 1, 101, 10, ?, ?, ?)',
        ['10', line_status, contract_qty, measure, line_from, line_to])
    for index, row in enumerate(schedules, start=1):
        conn.execute(
            'INSERT INTO purchase_contract_schedules (id, contract_line_id, '
            'period_from, period_to, planned_qty, ratio_percent, status) '
            'VALUES (?, 11, ?, ?, ?, ?, ?)', [index] + list(row))
    return MemDS(conn)


def _guard(ds):
    return PurchaseContractGuardService(ds, platform_ds=ds)


def _payload(**overrides):
    data = {'contract_line_id': 11, 'period_from': '2026-03-01',
            'period_to': '2026-03-31', 'planned_qty': 10,
            'milestone_type': 'milestone'}
    data.update(overrides)
    return data


def test_quantity_line_accepts_planned_qty():
    assert _guard(_build()).validate_schedule_write(
        _payload(), is_create=True) is None


def test_quantity_line_accepts_ratio():
    assert _guard(_build()).validate_schedule_write(
        _payload(planned_qty=None, ratio_percent=40), is_create=True) is None


def test_planned_qty_and_ratio_are_exclusive():
    guard = _guard(_build())
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_schedule_write(
            _payload(planned_qty=None, ratio_percent=None), is_create=True)
    assert ei.value.rule == 'G-PC-10'

    with pytest.raises(PurchaseContractGuardError):
        guard.validate_schedule_write(
            _payload(planned_qty=10, ratio_percent=40), is_create=True)


def test_planned_qty_total_cannot_exceed_contract_qty():
    ds = _build(schedules=[('2026-01-01', '2026-01-31', 95, None, 'planned')])
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_schedule_write(_payload(planned_qty=10), is_create=True)
    assert ei.value.field_name == 'planned_qty'


def test_ratio_total_cannot_exceed_100():
    ds = _build(schedules=[('2026-01-01', '2026-01-31', None, 60, 'planned')])
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_schedule_write(
            _payload(planned_qty=None, ratio_percent=50), is_create=True)
    assert ei.value.field_name == 'ratio_percent'


def test_value_line_only_accepts_ratio():
    guard = _guard(_build(measure='value'))
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_schedule_write(_payload(), is_create=True)
    assert ei.value.field_name == 'planned_qty'
    guard.validate_schedule_write(
        _payload(planned_qty=None, ratio_percent=30), is_create=True)


def test_cancelled_or_closed_line_cannot_be_scheduled():
    for status in ('cancelled', 'closed'):
        with pytest.raises(PurchaseContractGuardError) as ei:
            _guard(_build(line_status=status)).validate_schedule_write(
                _payload(), is_create=True)
        assert ei.value.field_name == 'contract_line_id'


def test_period_date_order_and_line_validity():
    guard = _guard(_build())
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_schedule_write(
            _payload(period_from='2026-03-31', period_to='2026-03-01'),
            is_create=True)
    assert ei.value.field_name == 'period_to'

    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_schedule_write(
            _payload(period_from='2025-12-01', period_to='2025-12-31'),
            is_create=True)
    assert ei.value.field_name == 'period_from'

    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_schedule_write(
            _payload(period_from='2027-01-01', period_to='2027-01-31'),
            is_create=True)
    assert ei.value.field_name == 'period_to'


def test_invoiced_requires_invoice_id():
    guard = _guard(_build())
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_schedule_write(
            _payload(status='invoiced'), is_create=True)
    assert ei.value.field_name == 'status'
    guard.validate_schedule_write(
        _payload(status='invoiced', invoice_id=88), is_create=True)


def test_update_excludes_self_from_totals():
    ds = _build(schedules=[('2026-01-01', '2026-01-31', 90, None, 'planned')])
    assert _guard(ds).validate_schedule_write(
        _payload(id=1, planned_qty=95), old_data={'id': 1},
        is_create=False) is None


def test_invalid_milestone_type_rejected():
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(_build()).validate_schedule_write(
            _payload(milestone_type='deposit'), is_create=True)
    assert ei.value.field_name == 'milestone_type'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
