# ALLOW_RAW_SQL: 用例在内存库自建 R1 表（v560 DDL）与最小 locations 种子
# -*- coding: utf-8 -*-
"""零售 R1.5：声明式守卫（meta/core/retail_guards.py）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.3（动作/守卫矩阵）
      D-R32（actions / guards / 权限三件套同时登记）

口径：守卫只拦「绕过服务层的通用 CRUD 写」，用例直接调守卫函数，
不经过 HTTP；业务路径的行为由 test_retail_store_services.py 覆盖。
"""

import sqlite3

import pytest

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
    'retail_drawer_open', 'retail_drawer_close',
}


def _build_env():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.execute(LOCATIONS_DDL)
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
    """5 个 R1 守卫在 GUARDS 注册（YAML 加载期可解析）。"""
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
