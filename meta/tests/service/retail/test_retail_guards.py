# ALLOW_RAW_SQL: 用例在内存库自建 R1 表（v560 DDL）与最小 locations 种子
# -*- coding: utf-8 -*-
"""零售 R1.5：声明式守卫（meta/core/retail_guards.py）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.3（动作/守卫矩阵）
      D-R32（actions / guards / 权限三件套同时登记）

口径：守卫只拦「绕过服务层的通用 CRUD 写」，用例直接调守卫函数，
不经过 HTTP；业务路径的行为由 test_retail_store_services.py 覆盖。
"""

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.core.guard_registry import GUARDS, GuardContext  # noqa: E402
from meta.migrations.v560__retail_store_tables import (  # noqa: E402
    INDEX_SQLS, TABLE_ORDER, TABLE_SQLS,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
OTHER_STORE_ID = 13
REGISTER_ID = 1
FOREIGN_REGISTER_ID = 2
EMPLOYEE_ID = 7
BUSINESS_DATE = '2026-12-14'

LOCATIONS_DDL = """
CREATE TABLE IF NOT EXISTS locations (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    location_type TEXT,
    warehouse_role TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER
)
"""

RETAIL_GUARD_NAMES = {
    'retail_shift_open', 'retail_shift_close', 'retail_declaration_add',
    'retail_drawer_open', 'retail_drawer_close', 'retail_receipt_note_post',
    'retail_promotion_publish', 'retail_clearance_apply',
}

RECEIPTS_DDL = """
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    receipt_no TEXT,
    status TEXT,
    deliver_to_location_id INTEGER,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    tenant_id INTEGER
)
"""

RECEIPT_LINES_DDL = """
CREATE TABLE IF NOT EXISTS receipt_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER,
    item_id INTEGER,
    tenant_id INTEGER
)
"""

ITEM_LISTINGS_DDL = """
CREATE TABLE IF NOT EXISTS item_listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER,
    location_id INTEGER,
    status TEXT,
    tenant_id INTEGER
)
"""


def _build_env():
    conn = _p2_mem_conn()
    conn.execute(LOCATIONS_DDL)
    conn.execute(RECEIPTS_DDL)
    conn.execute(RECEIPT_LINES_DDL)
    conn.execute(ITEM_LISTINGS_DDL)
    for table in TABLE_ORDER:
        conn.execute(TABLE_SQLS[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    ds = MemDataSource(conn)
    for loc_id in (STORE_ID, OTHER_STORE_ID):
        ds.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': 'store',
            'status': 'active', 'tenant_id': 1})
    ds.insert('store_profiles', {
        'id': 100, 'location_id': STORE_ID, 'franchise_type': 'direct',
        'price_control_mode': 'central', 'day_cutoff_time': '06:00',
        'status': 'active', 'tenant_id': 1})
    ds.insert('store_cash_registers', {
        'id': REGISTER_ID, 'store_id': STORE_ID, 'code': 'R01',
        'status': 'active', 'tenant_id': 1})
    ds.insert('store_cash_registers', {
        'id': FOREIGN_REGISTER_ID, 'store_id': OTHER_STORE_ID, 'code': 'R02',
        'status': 'active', 'tenant_id': 1})
    ds.insert('store_shifts', {
        'id': 500, 'store_id': STORE_ID, 'register_id': REGISTER_ID,
        'business_date': BUSINESS_DATE, 'shift_no': '001',
        'opened_by_employee_id': EMPLOYEE_ID,
        'opened_at': '2026-12-14 08:00:00', 'status': 'open', 'tenant_id': 1})
    ds.insert('receipts', {
        'id': 900, 'receipt_no': 'RC-900', 'status': 'posted',
        'deliver_to_location_id': STORE_ID,
        'source_doc_type': 'transfer_order', 'source_doc_id': 88,
        'tenant_id': 1})
    ds.insert('receipts', {
        'id': 901, 'receipt_no': 'RC-901', 'status': 'draft',
        'deliver_to_location_id': STORE_ID, 'tenant_id': 1})
    ds.insert('receipt_lines', {
        'receipt_id': 900, 'item_id': 100, 'tenant_id': 1})
    ds.insert('item_listings', {
        'item_id': 100, 'location_id': STORE_ID, 'status': 'listed',
        'tenant_id': 1})
    return {'conn': conn, 'ds': ds}


@pytest.fixture
def env():
    context = _build_env()
    yield context
    context['conn'].close()


def _ctx(env, action='crud_create', params=None, old_data=None, row_id=None):
    return GuardContext(
        object_id='store_shift', action=action, params=dict(params or {}),
        old_data=dict(old_data or {}), data_source=env['ds'], row_id=row_id)


def _run(name, ctx):
    return GUARDS[name](ctx)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------

def test_retail_guards_are_registered():
    """5 个 R1 守卫 + 1 个 R2 守卫 + 2 个 R3 守卫在 GUARDS 注册（YAML 加载期可解析）。"""
    assert RETAIL_GUARD_NAMES <= set(GUARDS)


# ---------------------------------------------------------------------------
# retail_shift_open
# ---------------------------------------------------------------------------

def test_shift_open_guard_passes_valid_payload(env):
    result = _run('retail_shift_open', _ctx(env, params={
        'store_id': STORE_ID, 'register_id': REGISTER_ID,
        'status': 'open'}))
    assert result.ok


def test_shift_open_guard_requires_profile(env):
    """无 profile 的门店不能通过通用 CRUD 建班次。"""
    result = _run('retail_shift_open', _ctx(env, params={
        'store_id': OTHER_STORE_ID, 'register_id': FOREIGN_REGISTER_ID}))
    assert not result.ok
    assert result.rule == 'RETAIL_SHIFT_INVALID'


def test_shift_open_guard_rejects_foreign_register(env):
    result = _run('retail_shift_open', _ctx(env, params={
        'store_id': STORE_ID, 'register_id': FOREIGN_REGISTER_ID}))
    assert not result.ok
    assert result.field_name == 'register_id'


def test_shift_open_guard_only_creates_open_status(env):
    result = _run('retail_shift_open', _ctx(env, params={
        'store_id': STORE_ID, 'register_id': REGISTER_ID, 'status': 'closed'}))
    assert not result.ok
    assert result.field_name == 'status'


def test_shift_open_guard_force_requires_reason(env):
    result = _run('retail_shift_open', _ctx(env, params={
        'store_id': STORE_ID, 'register_id': REGISTER_ID, 'force': True}))
    assert not result.ok
    assert result.field_name == 'force_reason'


# ---------------------------------------------------------------------------
# retail_shift_close
# ---------------------------------------------------------------------------

def test_shift_close_guard_forbids_terminal_regression(env):
    result = _run('retail_shift_close', _ctx(
        env, action='crud_update', old_data={'status': 'closed'},
        params={'status': 'open'}, row_id=500))
    assert not result.ok
    assert result.rule == 'RETAIL_SHIFT_CLOSE_BLOCKED'


def test_shift_close_guard_requires_cash_declaration(env):
    """blind_closed → closed 缺现金盘点声明即拒。"""
    result = _run('retail_shift_close', _ctx(
        env, action='crud_update', old_data={'status': 'blind_closed'},
        params={'status': 'closed'}, row_id=500))
    assert not result.ok
    assert result.rule == 'RETAIL_SHIFT_CLOSE_BLOCKED'

    env['ds'].insert('store_shift_declarations', {
        'id': 900, 'shift_id': 500, 'type': 'tender_declaration',
        'tender_type': 'cash', 'amount': 980,
        'declared_by_employee_id': EMPLOYEE_ID,
        'declared_at': '2026-12-14 21:00:00', 'tenant_id': 1})
    assert _run('retail_shift_close', _ctx(
        env, action='crud_update', old_data={'status': 'blind_closed'},
        params={'status': 'closed'}, row_id=500)).ok


def test_shift_close_guard_blocks_pending_posting(env):
    env['conn'].execute(
        'CREATE TABLE IF NOT EXISTS retail_transactions ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER, '
        "status TEXT, posting_state TEXT, occurred_at TEXT, tenant_id INTEGER)")
    env['conn'].execute(
        'INSERT INTO retail_transactions (shift_id, status, posting_state, '
        "occurred_at, tenant_id) VALUES (500, 'posted', 'pending', "
        "'2026-12-14 09:00:00', 1)")
    blocked = _run('retail_shift_close', _ctx(
        env, action='crud_update', old_data={'status': 'open'},
        params={'status': 'blind_closed'}, row_id=500))
    assert not blocked.ok

    forced = _run('retail_shift_close', _ctx(
        env, action='crud_update', old_data={'status': 'open'},
        params={'status': 'blind_closed', 'force': True,
                'force_reason': '离线待补传'}, row_id=500))
    assert forced.ok


# ---------------------------------------------------------------------------
# retail_declaration_add
# ---------------------------------------------------------------------------

def test_declaration_guard_start_amount_once(env):
    params = {'shift_id': 500, 'type': 'start_amount', 'amount': 500,
              'declared_at': '2026-12-14 08:05:00',
              'declared_by_employee_id': EMPLOYEE_ID}
    assert _run('retail_declaration_add', _ctx(env, params=params)).ok
    env['ds'].insert('store_shift_declarations', {
        'id': 901, 'shift_id': 500, 'type': 'start_amount',
        'tender_type': 'cash', 'amount': 500,
        'declared_by_employee_id': EMPLOYEE_ID,
        'declared_at': '2026-12-14 08:05:00', 'tenant_id': 1})
    result = _run('retail_declaration_add', _ctx(env, params=params))
    assert not result.ok
    assert result.rule == 'RETAIL_DECLARATION_INVALID'


def test_declaration_guard_post_blind_requires_note(env):
    env['ds'].update('store_shifts', 500, {'status': 'blind_closed'})
    result = _run('retail_declaration_add', _ctx(env, params={
        'shift_id': 500, 'type': 'tender_declaration',
        'tender_type': 'cash', 'amount': 980,
        'declared_by_employee_id': EMPLOYEE_ID}))
    assert not result.ok
    assert result.field_name == 'note'

    ok = _run('retail_declaration_add', _ctx(env, params={
        'shift_id': 500, 'type': 'tender_declaration',
        'tender_type': 'cash', 'amount': 980, 'note': '盲关后补录',
        'declared_by_employee_id': EMPLOYEE_ID}))
    assert ok.ok


# ---------------------------------------------------------------------------
# retail_drawer_open / retail_drawer_close
# ---------------------------------------------------------------------------

def test_drawer_open_guard_rejects_opening_float(env):
    result = _run('retail_drawer_open', _ctx(env, params={
        'shift_id': 500, 'opening_float': 999}))
    assert not result.ok
    assert result.field_name == 'opening_float'


def test_drawer_open_guard_requires_open_shift(env):
    env['ds'].update('store_shifts', 500, {'status': 'blind_closed'})
    result = _run('retail_drawer_open', _ctx(env, params={'shift_id': 500}))
    assert not result.ok
    assert result.field_name == 'shift_id'

    assert _run('retail_drawer_open', _ctx(env, params={
        'shift_id': 500, 'is_forced_open': True,
        'force_reason': '盲关后清点尾款'})).ok


def test_drawer_close_guard_requires_count(env):
    result = _run('retail_drawer_close', _ctx(
        env, action='crud_update', old_data={'status': 'open'},
        params={'status': 'closed'}, row_id=600))
    assert not result.ok
    assert result.field_name == 'closing_count'

    negative = _run('retail_drawer_close', _ctx(
        env, action='crud_update', old_data={'status': 'open'},
        params={'status': 'closed', 'closing_count': -1}, row_id=600))
    assert not negative.ok

    assert _run('retail_drawer_close', _ctx(
        env, action='crud_update', old_data={'status': 'open'},
        params={'status': 'closed', 'closing_count': 180},
        row_id=600)).ok

# ---------------------------------------------------------------------------
# retail_receipt_note_post（R2）
# ---------------------------------------------------------------------------

def _receipt_note_ctx(env, params, old_data=None, row_id=None):
    return _ctx(env, params=params, old_data=old_data, row_id=row_id)


def test_receipt_note_guard_passes_valid_draft(env):
    result = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 900, 'store_id': STORE_ID, 'status': 'draft'}))
    assert result.ok


def test_receipt_note_guard_rejects_unposted_receipt(env):
    result = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 901, 'store_id': STORE_ID, 'status': 'draft'}))
    assert not result.ok
    assert result.rule == 'RETAIL_RECEIPT_NOTE_INVALID'


def test_receipt_note_guard_rejects_store_mismatch(env):
    result = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 900, 'store_id': OTHER_STORE_ID, 'status': 'draft'}))
    assert not result.ok
    assert result.field_name == 'store_id'


def test_receipt_note_guard_blocks_confirmed_with_variance(env):
    result = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 900, 'store_id': STORE_ID, 'status': 'confirmed',
        'variance_qty': -1}))
    assert not result.ok
    assert result.field_name == 'status'


def test_receipt_note_guard_requires_task_for_disputed(env):
    result = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 900, 'store_id': STORE_ID, 'status': 'disputed',
        'variance_qty': -1}))
    assert not result.ok
    assert result.field_name == 'dispute_task_id'

    ok = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 900, 'store_id': STORE_ID, 'status': 'disputed',
        'variance_qty': -1, 'dispute_task_id': 'task-1'}))
    assert ok.ok


def test_receipt_note_guard_blocks_edit_after_confirmed(env):
    result = _run('retail_receipt_note_post', _receipt_note_ctx(
        env, {'variance_amount': 0}, old_data={
            'status': 'confirmed', 'receipt_id': 900, 'store_id': STORE_ID},
        row_id=950))
    assert not result.ok
    assert result.field_name == 'status'


def test_receipt_note_guard_requires_listed_items(env):
    env['ds'].insert('receipt_lines', {
        'receipt_id': 900, 'item_id': 200, 'tenant_id': 1})
    result = _run('retail_receipt_note_post', _receipt_note_ctx(env, {
        'receipt_id': 900, 'store_id': STORE_ID, 'status': 'draft'}))
    assert not result.ok
    assert 'listing_required' in result.message


# ---------------------------------------------------------------------------
# R3：retail_promotion_publish / retail_clearance_apply
# ---------------------------------------------------------------------------

@pytest.fixture
def r3_env():
    from meta.migrations.v566__retail_pricing_promotion import TABLE_SQLS as R3
    from meta.migrations import v674__promotion_rule_binding as _v674

    conn = _p2_mem_conn()
    for ddl in R3:
        conn.execute(ddl)
    _v674.migrate_conn(conn)
    ds = MemDataSource(conn)
    try:
        yield {'conn': conn, 'ds': ds}
    finally:
        conn.close()


def _promotion_row(ds, status='approved', code='P1'):
    return ds.insert('promotions', {
        'code': code, 'name': code, 'channel': 'all', 'status': status,
        'valid_from': '2026-12-14 00:00', 'valid_to': '2026-12-15 00:00',
        'tenant_id': 1,
    })


def _promotion_rule(ds, promotion_id, priority=100):
    rule_id = ds.insert('promotion_rules', {
        'type': 'percent_off',
        'concurrency_mode': 'exclusive', 'priority': priority,
        'benefit': '{"percent": 0.2}', 'version': 1, 'tenant_id': 1,
    })
    ds.insert('promotion_rule_bindings', {
        'promotion_id': promotion_id, 'promotion_rule_id': rule_id,
        'priority': priority, 'status': 'active', 'tenant_id': 1,
    })
    return rule_id


def _promotion_scope(ds, promotion_id, scope_ref='9'):
    return ds.insert('promotion_scopes', {
        'promotion_id': promotion_id, 'scope_type': 'item',
        'scope_ref': scope_ref, 'item_id': int(scope_ref), 'tenant_id': 1,
    })


def _promotion_ctx(r3_env, params, old_data=None):
    return GuardContext(
        object_id='promotion', action='crud_update', params=dict(params),
        old_data=dict(old_data or {}), data_source=r3_env['ds'],
        row_id=(old_data or {}).get('id'))


def test_promotion_publish_guard_passes_approved_with_scope(r3_env):
    promotion_id = _promotion_row(r3_env['ds'])
    _promotion_rule(r3_env['ds'], promotion_id)
    _promotion_scope(r3_env['ds'], promotion_id)
    result = _run('retail_promotion_publish', _promotion_ctx(
        r3_env,
        {'id': promotion_id, 'status': 'active',
         'valid_from': '2026-12-14 00:00', 'valid_to': '2026-12-15 00:00'},
        {'id': promotion_id, 'status': 'approved'}))
    assert result.ok


def test_promotion_publish_guard_requires_approved_origin(r3_env):
    promotion_id = _promotion_row(r3_env['ds'], status='draft')
    _promotion_scope(r3_env['ds'], promotion_id)
    result = _run('retail_promotion_publish', _promotion_ctx(
        r3_env,
        {'id': promotion_id, 'status': 'active',
         'valid_from': '2026-12-14 00:00', 'valid_to': '2026-12-15 00:00'},
        {'id': promotion_id, 'status': 'draft'}))
    assert not result.ok
    assert result.field_name == 'status'


def test_promotion_publish_guard_requires_window(r3_env):
    promotion_id = _promotion_row(r3_env['ds'])
    _promotion_scope(r3_env['ds'], promotion_id)
    missing = _run('retail_promotion_publish', _promotion_ctx(
        r3_env, {'id': promotion_id, 'status': 'active'},
        {'id': promotion_id, 'status': 'approved', 'valid_from': '',
         'valid_to': ''}))
    assert not missing.ok
    inverted = _run('retail_promotion_publish', _promotion_ctx(
        r3_env,
        {'id': promotion_id, 'status': 'active',
         'valid_from': '2026-12-15 00:00', 'valid_to': '2026-12-14 00:00'},
        {'id': promotion_id, 'status': 'approved'}))
    assert not inverted.ok
    assert inverted.field_name == 'valid_to'


def test_promotion_publish_guard_requires_scope(r3_env):
    promotion_id = _promotion_row(r3_env['ds'])
    result = _run('retail_promotion_publish', _promotion_ctx(
        r3_env,
        {'id': promotion_id, 'status': 'active',
         'valid_from': '2026-12-14 00:00', 'valid_to': '2026-12-15 00:00'},
        {'id': promotion_id, 'status': 'approved'}))
    assert not result.ok
    assert result.field_name == 'promotion_id'


def test_promotion_publish_guard_blocks_priority_conflict(r3_env):
    active_id = _promotion_row(r3_env['ds'], status='active', code='A1')
    _promotion_rule(r3_env['ds'], active_id, priority=50)
    _promotion_scope(r3_env['ds'], active_id)
    pending_id = _promotion_row(r3_env['ds'], code='A2')
    _promotion_rule(r3_env['ds'], pending_id, priority=50)
    _promotion_scope(r3_env['ds'], pending_id)
    result = _run('retail_promotion_publish', _promotion_ctx(
        r3_env,
        {'id': pending_id, 'status': 'active',
         'valid_from': '2026-12-14 00:00', 'valid_to': '2026-12-15 00:00'},
        {'id': pending_id, 'status': 'approved'}))
    assert not result.ok
    assert result.field_name == 'priority'


def _clearance_rows(ds, status='approved', qty_before=3.0, qty_cleared=2.0,
                    qty_damaged=1.0, tiers='[{"after_minutes":0,'
                                           '"discount_pct":0.3}]',
                    disposal_mode='discard'):
    clearance_id = ds.insert('store_stock_clearances', {
        'store_id': 7, 'business_date': '2026-12-14', 'cutoff_time': '22:00',
        'status': status, 'tenant_id': 1,
    })
    ds.insert('store_stock_clearance_lines', {
        'store_stock_clearance_id': clearance_id, 'line_no': 1, 'item_id': 9,
        'qty_before': qty_before, 'qty_cleared': qty_cleared,
        'qty_damaged': qty_damaged, 'disposal_mode': disposal_mode or None,
        'discount_tiers': tiers, 'tenant_id': 1,
    })
    return clearance_id


def _clearance_ctx(r3_env, clearance_id, old_status='approved'):
    return GuardContext(
        object_id='store_stock_clearance', action='crud_update',
        params={'id': clearance_id, 'status': 'executed'},
        old_data={'id': clearance_id, 'status': old_status},
        data_source=r3_env['ds'], row_id=clearance_id)


def test_clearance_apply_guard_passes_balanced_lines(r3_env):
    clearance_id = _clearance_rows(r3_env['ds'])
    assert _run('retail_clearance_apply',
                _clearance_ctx(r3_env, clearance_id)).ok


def test_clearance_apply_guard_requires_approved(r3_env):
    clearance_id = _clearance_rows(r3_env['ds'], status='draft')
    result = _run('retail_clearance_apply',
                  _clearance_ctx(r3_env, clearance_id, old_status='draft'))
    assert not result.ok
    assert result.field_name == 'status'


def test_clearance_apply_guard_blocks_qty_mismatch(r3_env):
    clearance_id = _clearance_rows(r3_env['ds'], qty_before=3.0,
                                   qty_cleared=2.0, qty_damaged=0.5)
    result = _run('retail_clearance_apply',
                  _clearance_ctx(r3_env, clearance_id))
    assert not result.ok
    assert result.field_name == 'qty_before'


def test_clearance_apply_guard_requires_tiers(r3_env):
    clearance_id = _clearance_rows(r3_env['ds'], tiers='')
    result = _run('retail_clearance_apply',
                  _clearance_ctx(r3_env, clearance_id))
    assert not result.ok
    assert result.field_name == 'discount_tiers'


def test_clearance_apply_guard_requires_disposal_mode(r3_env):
    clearance_id = _clearance_rows(r3_env['ds'], disposal_mode='')
    result = _run('retail_clearance_apply',
                  _clearance_ctx(r3_env, clearance_id))
    assert not result.ok
    assert result.field_name == 'disposal_mode'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
