# ALLOW_RAW_SQL: 用例在内存库自建 R6 两表与最小班次 / 钱箱 / 支付夹具
# -*- coding: utf-8 -*-
"""零售 R6：日结守卫（meta/core/retail_guards.py）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.3 / §12.7.11 E
口径：守卫只拦「绕过服务层的通用 CRUD 写」，用例直接调守卫函数，不经过 HTTP。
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
from meta.migrations import v570__retail_day_close as v570  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
SHIFT_ID = 500
BUSINESS_DATE = '2026-12-14'
DAY_CLOSE_ID = 301

BASE_DDL = (
    """
    CREATE TABLE store_shifts (
        id INTEGER PRIMARY KEY, store_id INTEGER, business_date TEXT,
        status TEXT DEFAULT 'closed', tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE cash_drawer_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER,
        opening_float REAL DEFAULT 0, closing_count REAL,
        status TEXT DEFAULT 'closed', tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_shift_declarations (
        id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER, type TEXT,
        tender_type TEXT, amount REAL, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE retail_transactions (
        id INTEGER PRIMARY KEY, store_id INTEGER, business_date TEXT,
        status TEXT DEFAULT 'posted', posting_state TEXT DEFAULT 'posted',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE retail_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER,
        direction TEXT DEFAULT 'in', tender_type TEXT, amount REAL,
        status TEXT DEFAULT 'registered', tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE tasks (
        id TEXT PRIMARY KEY, status TEXT, origin_key TEXT, created_at TEXT,
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE control_parameter_defs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, default_value TEXT,
        status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE control_parameter_values (
        id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER,
        org_id INTEGER, specificity_rank INTEGER DEFAULT 100, value TEXT,
        status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
    )
    """,
)


def _build_env(shift_status='closed', drawer=True, card_declared=True,
               posting_state='posted', cash_diff=0.0):
    conn = _p2_mem_conn()
    for ddl in BASE_DDL:
        conn.execute(ddl)
    for statement in v570.TABLE_SQLS:
        conn.execute(statement)
    ds = MemDataSource(conn)

    ds.insert('store_shifts', {'id': SHIFT_ID, 'store_id': STORE_ID,
                               'business_date': BUSINESS_DATE,
                               'status': shift_status, 'tenant_id': 1})
    if drawer:
        ds.insert('cash_drawer_sessions', {
            'shift_id': SHIFT_ID, 'opening_float': 100.0,
            'closing_count': 1100.0 + cash_diff, 'status': 'closed',
            'tenant_id': 1})
    if card_declared:
        ds.insert('store_shift_declarations', {
            'shift_id': SHIFT_ID, 'type': 'tender_declaration',
            'tender_type': 'card', 'amount': 300.0, 'tenant_id': 1})
    ds.insert('retail_transactions', {
        'id': 1, 'store_id': STORE_ID, 'business_date': BUSINESS_DATE,
        'status': 'posted', 'posting_state': posting_state, 'tenant_id': 1})
    ds.insert('retail_payments', {'transaction_id': 1, 'direction': 'in',
                                  'tender_type': 'cash', 'amount': 1000.0,
                                  'status': 'registered', 'tenant_id': 1})
    ds.insert('retail_payments', {'transaction_id': 1, 'direction': 'in',
                                  'tender_type': 'card', 'amount': 300.0,
                                  'status': 'registered', 'tenant_id': 1})
    ds.insert('store_day_closes', {
        'id': DAY_CLOSE_ID, 'store_id': STORE_ID,
        'business_date': BUSINESS_DATE, 'status': 'diff_pending',
        'transaction_count': 1, 'sales_net_amount': 1300.0,
        'refund_amount': 0, 'discount_amount': 0, 'tenant_id': 1})
    ds.insert('control_parameter_defs', {
        'code': 'retail.cash_variance_threshold', 'default_value': '20',
        'status': 'active', 'tenant_id': 1})
    return {'conn': conn, 'ds': ds}


@pytest.fixture
def env():
    context = _build_env()
    yield context
    context['conn'].close()


def _ctx(env, old_data=None, data=None, row_id=DAY_CLOSE_ID):
    return GuardContext(
        object_id='store_day_close', action='crud_update',
        params=dict(data or {}),
        old_data=dict(old_data or {}), data_source=env['ds'], row_id=row_id)


def _close_ctx(env):
    old = env['ds'].find_by_id('store_day_closes', DAY_CLOSE_ID)
    return _ctx(env, old_data=old, data=dict(old, status='closed'))


def _add_line(env, cash_diff):
    env['ds'].insert('store_day_close_lines', {
        'store_day_close_id': DAY_CLOSE_ID, 'line_no': 1,
        'tender_type': 'cash', 'expected_amount': 1000.0,
        'declared_amount': 1000.0 + cash_diff,
        'diff_amount': cash_diff,
        'diff_type': 'none' if abs(cash_diff) < 0.005 else 'shortage',
        'tenant_id': 1})


def test_day_close_guards_are_registered():
    assert {'retail_day_close_reconcile', 'retail_day_close'} <= set(GUARDS)


def test_reconcile_guard_blocks_closed_snapshot(env):
    old = env['ds'].find_by_id('store_day_closes', DAY_CLOSE_ID)
    result = GUARDS['retail_day_close_reconcile'](
        _ctx(env, old_data=dict(old, status='closed'),
             data=dict(old, status='counting')))
    assert result.ok is False
    assert result.rule == 'RETAIL_DAY_CLOSE_LOCKED'


def test_reconcile_guard_passes_open_snapshot(env):
    old = env['ds'].find_by_id('store_day_closes', DAY_CLOSE_ID)
    result = GUARDS['retail_day_close_reconcile'](
        _ctx(env, old_data=old, data=dict(old, status='balanced')))
    assert result.ok is True


def test_close_guard_blocks_open_shift(env):
    env['ds'].update('store_shifts', SHIFT_ID, {'status': 'blind_closed'})
    result = GUARDS['retail_day_close'](_close_ctx(env))
    assert result.ok is False
    assert result.rule == 'RETAIL_DAY_CLOSE_SHIFT_OPEN'


def test_close_guard_blocks_missing_drawer(env):
    env['ds'].execute('DELETE FROM cash_drawer_sessions')
    result = GUARDS['retail_day_close'](_close_ctx(env))
    assert result.ok is False
    assert result.rule == 'RETAIL_DAY_CLOSE_DRAWER_MISSING'


def test_close_guard_blocks_missing_declaration(env):
    env['ds'].execute(
        "DELETE FROM store_shift_declarations WHERE tender_type = 'card'")
    result = GUARDS['retail_day_close'](_close_ctx(env))
    assert result.ok is False
    assert result.rule == 'RETAIL_DAY_CLOSE_DECLARATION_MISSING'


def test_close_guard_blocks_in_transit(env):
    env['ds'].update('retail_transactions', 1, {'posting_state': 'failed'})
    result = GUARDS['retail_day_close'](_close_ctx(env))
    assert result.ok is False
    assert result.rule == 'RETAIL_DAY_CLOSE_TXN_IN_TRANSIT'


def test_close_guard_passes_balanced(env):
    _add_line(env, 0.0)
    result = GUARDS['retail_day_close'](_close_ctx(env))
    assert result.ok is True


def test_close_guard_blocks_unapproved_variance(env):
    _add_line(env, -40.0)
    result = GUARDS['retail_day_close'](_close_ctx(env))
    assert result.ok is False
    assert result.rule == 'RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
