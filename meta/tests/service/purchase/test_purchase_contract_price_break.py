# -*- coding: utf-8 -*-
"""采购合同价格阶梯（Wave B / 阶段 9）验收。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §1

覆盖:
  · `tier_unit_price` 档位边界 / 累计口径 / 非 active 与无命中
  · 合同行取价动作 `price_line(qty)` 命中档价、无阶梯回落到既有链路
  · `line_defaults` 档价带出、手工价不覆盖
  · C-PC-18：价值型行拒绝挂阶梯 / 档位不连续或重叠 / 表非 active / 币种不一致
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
from meta.services.purchase_pricing_service import tier_unit_price
from meta.tests.inventory_test_doubles import MemDS

_CONTRACT_DDL = """
CREATE TABLE purchase_contracts (
  id INTEGER PRIMARY KEY, contract_no TEXT, contract_title TEXT, status TEXT,
  supplier_party_id INTEGER, purchase_org_id INTEGER,
  purchase_legal_entity_id INTEGER, org_id INTEGER, currency_id INTEGER,
  contract_date TEXT, effective_from TEXT, effective_to TEXT,
  payment_term_id INTEGER, incoterm_code TEXT, document_type_id INTEGER,
  net_amount REAL, gross_amount REAL, approval_status TEXT,
  approved_by INTEGER, approved_at TEXT, terminated_reason TEXT,
  reopen_reason TEXT, over_release_mode TEXT, amount_limit REAL,
  min_release_amount REAL, is_frozen INTEGER
)
"""

_LINE_DDL = """
CREATE TABLE purchase_contract_lines (
  id INTEGER PRIMARY KEY, contract_id INTEGER, line_no TEXT,
  line_type_id INTEGER, status TEXT, contract_qty REAL,
  contract_amount REAL, min_release_qty REAL, uom_id INTEGER,
  item_id INTEGER, unit_price REAL, rate_table_id INTEGER,
  price_source TEXT,
  tax_code_id INTEGER, tax_rate_percent REAL, line_from TEXT, line_to TEXT,
  measure TEXT, service_start_date TEXT, service_end_date TEXT,
  service_acceptance_required INTEGER, billing_method TEXT, description TEXT
)
"""

_PARAM_DDL = (
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT, '
    'name TEXT, domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT, '
    'description TEXT, status TEXT, created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY, '
    'control_parameter_id INTEGER, org_id INTEGER, document_type_id INTEGER, '
    'line_type_id INTEGER, item_group_id INTEGER, specificity_rank INTEGER, '
    'value TEXT, status TEXT, description TEXT, created_at TEXT)',
)


def _build(table_status='active', currency='CNY',
           bands=((0, 100, 10), (100, None, 9)), price_break='false'):
    conn = _p2_mem_conn()
    conn.execute(_CONTRACT_DDL)
    conn.execute(_LINE_DDL)
    conn.execute('CREATE TABLE rate_tables (id INTEGER PRIMARY KEY, code TEXT, '
                 'name TEXT, status TEXT, currency TEXT)')
    conn.execute('CREATE TABLE rate_records (id INTEGER PRIMARY KEY, '
                 'rate_table_id INTEGER, rate REAL, rate_qty REAL, '
                 'qty_from REAL, qty_to REAL, status TEXT, priority INTEGER)')
    conn.execute('CREATE TABLE currencies (id INTEGER PRIMARY KEY, code TEXT)')
    for ddl in _PARAM_DDL:
        conn.execute(ddl)

    conn.execute("INSERT INTO currencies (id, code) VALUES (1, 'CNY')")
    conn.execute("INSERT INTO currencies (id, code) VALUES (2, 'USD')")
    conn.execute(
        'INSERT INTO purchase_contracts (id, contract_no, status, '
        'supplier_party_id, purchase_org_id, purchase_legal_entity_id, org_id, '
        'currency_id, contract_date, effective_from, effective_to, '
        'over_release_mode, min_release_amount, is_frozen) '
        "VALUES (1, 'PC-001', 'draft', 100, 1, 5, 1, 1, '2026-06-01', "
        "'2026-01-01', '2026-12-31', 'block', 0, 0)")
    conn.execute(
        'INSERT INTO purchase_contract_lines (id, contract_id, line_no, '
        'line_type_id, status, contract_qty, contract_amount, min_release_qty, '
        'uom_id, item_id, unit_price, rate_table_id, tax_code_id, '
        'tax_rate_percent, line_from, line_to, measure, '
        'service_acceptance_required) '
        "VALUES (11, 1, '10', 1, 'open', 1000, 0, 0, 3, 1, 12.5, 1, 7, 13, "
        "'2026-01-01', '2026-12-31', 'quantity', 1)")

    conn.execute(
        'INSERT INTO rate_tables (id, code, name, status, currency) '
        'VALUES (1, ?, ?, ?, ?)',
        ['RT-001', '年度阶梯价', table_status, currency])
    for index, (lower, upper, rate) in enumerate(bands, start=1):
        conn.execute(
            'INSERT INTO rate_records (id, rate_table_id, rate, rate_qty, '
            'qty_from, qty_to, status, priority) '
            "VALUES (?, 1, ?, 1, ?, ?, 'active', 100)",
            [index, rate, lower, upper])

    conn.execute(
        'INSERT INTO control_parameter_defs (id, code, name, domain, value_type, '
        'target_bo, default_value, status) '
        "VALUES (1, 'price_break_cumulative', '价格阶梯累计口径', 'procurement', "
        "'boolean', 'purchase_order', 'false', 'active')")
    if price_break is not None:
        conn.execute(
            'INSERT INTO control_parameter_values (id, control_parameter_id, '
            'specificity_rank, value, status) '
            "VALUES (1, 1, 100, ?, 'active')", [price_break])
    return conn, MemDS(conn)


def _guard(ds):
    return PurchaseContractGuardService(ds, platform_ds=ds)


# ---------------- tier_unit_price ----------------

def test_tier_unit_price_band_boundaries():
    _conn, ds = _build()
    assert tier_unit_price(ds, 1, 50) == pytest.approx(10.0)
    assert tier_unit_price(ds, 1, 99.999) == pytest.approx(10.0)
    assert tier_unit_price(ds, 1, 100) == pytest.approx(9.0)
    assert tier_unit_price(ds, 1, 150) == pytest.approx(9.0)


def test_tier_unit_price_inactive_or_missing_returns_none():
    _conn, inactive = _build(table_status='inactive')
    assert tier_unit_price(inactive, 1, 50) is None

    _conn, ds = _build()
    assert tier_unit_price(ds, 999, 50) is None
    assert tier_unit_price(ds, None, 50) is None
    assert tier_unit_price(ds, 1, 0) is None


def test_tier_unit_price_cumulative_uses_cumulative_qty():
    _conn, ds = _build(price_break='true')
    # 本次 20 落在首档，但累计 120 已进入第二档
    assert tier_unit_price(ds, 1, 20) == pytest.approx(10.0)
    assert tier_unit_price(ds, 1, 20, cumulative_qty=120) == pytest.approx(9.0)


# ---------------- 合同行取价动作 ----------------

def test_price_line_action_uses_tier_by_qty(monkeypatch):
    _conn, ds = _build()
    from meta.services import purchase_contract_price_action as act
    monkeypatch.setattr(act, '_get_ds', lambda: ds)

    result = act.purchase_contract_price_line_handler({'line_id': 11, 'qty': 150})

    assert result['success'] is True
    assert result['data']['price_source'] == 'rate_table'
    row = ds.query('SELECT unit_price, price_source FROM purchase_contract_lines '
                   'WHERE id = 11')[0]
    assert float(row['unit_price']) == pytest.approx(9.0)
    assert row['price_source'] == 'rate_table'


def test_price_line_action_without_rate_table_uses_chain(monkeypatch):
    _conn, ds = _build()
    ds.execute('UPDATE purchase_contract_lines SET rate_table_id = NULL WHERE id = 11')
    from meta.services import purchase_contract_price_action as act
    from meta.services.purchase_pricing_service import PurchasePricingService
    monkeypatch.setattr(act, '_get_ds', lambda: ds)
    monkeypatch.setattr(PurchasePricingService, '_resolve',
                        lambda self, *a, **k: {'unit_price': 8.8,
                                               'price_source': 'agreement',
                                               'rate_table_id': None})

    result = act.purchase_contract_price_line_handler({'line_id': 11})

    assert result['success'] is True
    assert result['data']['price_source'] == 'agreement'
    row = ds.query('SELECT unit_price FROM purchase_contract_lines WHERE id = 11')[0]
    assert float(row['unit_price']) == pytest.approx(8.8)


# ---------------- line_defaults ----------------

def test_line_defaults_fills_tier_price():
    _conn, ds = _build()
    defaults = _guard(ds).line_defaults({'contract_line_id': 11, 'qty': 150})
    assert defaults['unit_price'] == pytest.approx(9.0)
    assert defaults['price_source'] == 'rate_table'


def test_line_defaults_keeps_manual_price():
    _conn, ds = _build()
    defaults = _guard(ds).line_defaults(
        {'contract_line_id': 11, 'qty': 150, 'unit_price': 7.5})
    assert 'unit_price' not in defaults
    assert defaults.get('price_source') == 'manual'


# ---------------- C-PC-18 ----------------

def _line_payload(**overrides):
    payload = {
        'contract_id': 1, 'line_no': '10', 'line_type_id': 1,
        'item_id': 1, 'uom_id': 3, 'measure': 'quantity',
        'contract_qty': 10, 'rate_table_id': 1,
    }
    payload.update(overrides)
    return payload


def test_cpc18_rejects_value_measure_with_rate_table():
    _conn, ds = _build()
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_line_write(
            _line_payload(measure='value', contract_amount=100, unit_price=10))
    assert ei.value.rule == 'C-PC-18'
    assert ei.value.field_name == 'rate_table_id'


@pytest.mark.parametrize('bands', [
    ((0, 100, 10), (90, 200, 9)),      # 重叠
    ((0, 100, 10), (110, 200, 9)),     # 缺档
    ((0, 100, 10), (100, 100, 9)),     # 上限不大于下限
    ((0, 100, 10), (100, 200, -1)),    # 费率负
])
def test_cpc18_rejects_invalid_bands(bands):
    _conn, ds = _build(bands=bands)
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_line_write(_line_payload())
    assert ei.value.rule == 'C-PC-18'


def test_cpc18_rejects_inactive_table_and_currency_mismatch():
    _conn, ds = _build(table_status='inactive')
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_line_write(_line_payload())
    assert ei.value.rule == 'C-PC-18'

    _conn, ds = _build(currency='USD')
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_line_write(_line_payload())
    assert ei.value.rule == 'C-PC-18'

    _conn, ds = _build()
    _guard(ds).validate_contract_line_write(_line_payload())  # 合法不抛错

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
