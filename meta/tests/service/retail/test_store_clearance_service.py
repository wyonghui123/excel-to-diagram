# -*- coding: utf-8 -*-
"""零售 R3 日清执行：数量勾稽 / 档位门禁 / 促销实例 / 报损调整单。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.9 / D-R40 / D-R41
"""

import json
import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.migrations import v566__retail_pricing_promotion as v566  # noqa: E402
from meta.migrations import v684__promotion_rule_binding as v684  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.store_clearance_service import (  # noqa: E402
    StoreClearanceService,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 7
BUSINESS_DATE = '2026-12-14'
CUTOFF = '22:00'

SUPPORT_DDL = (
    'CREATE TABLE locations (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, org_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, '
    'name TEXT, base_uom TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE inventory_adjustments (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'adjustment_no TEXT, adjustment_type TEXT, status TEXT, org_id INTEGER, '
    'location_id INTEGER, reason_code TEXT, reason_text TEXT, '
    'posting_date TEXT, created_at TEXT, updated_at TEXT, created_by TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT)',
    'CREATE TABLE inventory_adjustment_lines ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, adjustment_id INTEGER, '
    'line_no INTEGER, item_id INTEGER, location_id INTEGER, uom_id INTEGER, '
    'qty REAL, batch_id INTEGER, from_stock_status TEXT, remark TEXT, '
    'created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT)',
    'CREATE TABLE number_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, pattern TEXT, start_value INTEGER, status TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
)


@pytest.fixture
def ds():
    conn = _p2_mem_conn()
    for ddl in v566.TABLE_SQLS:
        conn.execute(ddl)
    v684.migrate_conn(conn)
    for ddl in SUPPORT_DDL:
        conn.execute(ddl)
    data_source = MemDataSource(conn)
    data_source.insert('locations', {'id': STORE_ID, 'code': 'S7',
                                     'name': '门店7', 'org_id': 1})
    data_source.insert('items', {'id': 9, 'code': 'I9', 'name': '面包',
                                 'base_uom': 1})
    try:
        yield data_source
    finally:
        conn.close()


def _clearance(ds, status='approved'):
    return ds.insert('store_stock_clearances', {
        'store_id': STORE_ID, 'business_date': BUSINESS_DATE,
        'cutoff_time': CUTOFF, 'status': status, 'tenant_id': 1,
    })


def _line(ds, clearance_id, line_no=1, item_id=9, qty_before=3.0,
          qty_cleared=2.0, qty_damaged=1.0, tiers=None, disposal_mode='discard'):
    if tiers is None:
        tiers = [{'after_minutes': 0, 'discount_pct': 0.3},
                 {'after_minutes': 60, 'discount_pct': 0.5}]
    return ds.insert('store_stock_clearance_lines', {
        'store_stock_clearance_id': clearance_id, 'line_no': line_no,
        'item_id': item_id, 'qty_before': qty_before,
        'qty_cleared': qty_cleared, 'qty_damaged': qty_damaged,
        'disposal_mode': disposal_mode or None,
        'discount_tiers': json.dumps(tiers, ensure_ascii=False),
        'tenant_id': 1,
    })


def test_apply_requires_approved_status(ds):
    clearance_id = _clearance(ds, status='draft')
    _line(ds, clearance_id)
    with pytest.raises(RetailError) as error:
        StoreClearanceService(ds).apply(clearance_id)
    assert error.value.code == 'CLEARANCE_NOT_APPROVED'


def test_apply_rejects_qty_mismatch(ds):
    clearance_id = _clearance(ds)
    _line(ds, clearance_id, qty_before=3.0, qty_cleared=2.0, qty_damaged=0.0)
    with pytest.raises(RetailError) as error:
        StoreClearanceService(ds).apply(clearance_id)
    assert error.value.code == 'CLEARANCE_QTY_MISMATCH'


def test_apply_rejects_missing_tiers(ds):
    clearance_id = _clearance(ds)
    _line(ds, clearance_id, tiers=[])
    with pytest.raises(RetailError) as error:
        StoreClearanceService(ds).apply(clearance_id)
    assert error.value.code == 'CLEARANCE_TIER_REQUIRED'


def test_apply_rejects_missing_disposal_mode_on_damage(ds):
    clearance_id = _clearance(ds)
    _line(ds, clearance_id, disposal_mode='')
    with pytest.raises(RetailError) as error:
        StoreClearanceService(ds).apply(clearance_id)
    assert error.value.code == 'CLEARANCE_DISPOSAL_REQUIRED'


def test_apply_requires_lines(ds):
    clearance_id = _clearance(ds)
    with pytest.raises(RetailError) as error:
        StoreClearanceService(ds).apply(clearance_id)
    assert error.value.code == 'CLEARANCE_LINES_REQUIRED'


def test_apply_generates_promotion_and_adjustment(ds):
    clearance_id = _clearance(ds)
    _line(ds, clearance_id, line_no=1)

    result = StoreClearanceService(ds).apply(
        clearance_id, {'reason': '临期下架'}, actor='qa')
    assert result['clearance']['status'] == 'executed'

    promotions = ds.query('SELECT * FROM promotions')
    assert len(promotions) == 1
    promotion = promotions[0]
    assert promotion['code'] == 'CLEAR-7-2026-12-14-1'
    assert promotion['channel'] == 'pos'
    assert promotion['status'] == 'active'
    assert str(promotion['valid_from'])[:16] == '2026-12-14 22:00'
    assert str(promotion['valid_to'])[:16] == '2026-12-15 22:00'

    rules = ds.query(
        'SELECT r.* FROM promotion_rule_bindings b '
        'JOIN promotion_rules r ON r.id = b.promotion_rule_id '
        'WHERE b.promotion_id = ? ORDER BY b.priority',
        [promotion['id']])
    assert len(rules) == 2
    assert [json.loads(rule['benefit'])['percent'] for rule in rules] == [0.3, 0.5]
    assert json.loads(rules[0]['condition'])['time_window'] == {
        'from': '22:00', 'to': '23:00'}
    assert json.loads(rules[1]['condition'])['time_window'] == {
        'from': '23:00', 'to': '22:00'}

    scopes = ds.query(
        'SELECT * FROM promotion_scopes WHERE promotion_id = ? '
        'ORDER BY scope_type', [promotion['id']])
    assert {(row['scope_type'], row['scope_ref']) for row in scopes} == {
        ('item', '9'), ('store', '7')}
    assert scopes[0]['item_id'] == 9
    assert scopes[1]['store_id'] == STORE_ID

    adjustments = ds.query('SELECT * FROM inventory_adjustments')
    assert len(adjustments) == 1
    header = adjustments[0]
    assert header['adjustment_type'] == 'scrap'
    assert header['status'] == 'draft'
    assert header['reason_code'] == 'store_clearance'
    assert header['location_id'] == STORE_ID
    assert header['adjustment_no'].startswith('ADJ-')
    lines = ds.query('SELECT * FROM inventory_adjustment_lines')
    assert len(lines) == 1
    assert lines[0]['qty'] == pytest.approx(3.0)
    assert lines[0]['remark'].startswith('日清行 1')


def test_apply_is_single_shot(ds):
    clearance_id = _clearance(ds)
    _line(ds, clearance_id)
    service = StoreClearanceService(ds)
    service.apply(clearance_id)
    with pytest.raises(RetailError) as error:
        service.apply(clearance_id)
    assert error.value.code == 'CLEARANCE_ALREADY_EXECUTED'
    assert len(ds.query('SELECT * FROM promotions')) == 1


def test_apply_skips_adjustment_without_org(ds):
    ds.update('locations', STORE_ID, {'org_id': None})
    clearance_id = _clearance(ds)
    _line(ds, clearance_id)
    result = StoreClearanceService(ds).apply(clearance_id)
    assert result['adjustment_id'] is None
    assert result['clearance']['status'] == 'executed'


def test_apply_ignores_zero_qty_lines_for_adjustment(ds):
    clearance_id = _clearance(ds)
    _line(ds, clearance_id, line_no=1, qty_before=0.0, qty_cleared=0.0,
          qty_damaged=0.0, tiers=[], disposal_mode='')
    result = StoreClearanceService(ds).apply(clearance_id)
    assert result['promotions'][0]['code'] == 'CLEAR-7-2026-12-14-1'
    assert ds.query('SELECT * FROM inventory_adjustments') == []

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
