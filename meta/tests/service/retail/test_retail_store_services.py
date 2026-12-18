# ALLOW_RAW_SQL: 用例在内存库自建 locations / retail_transactions 最小表与种子（不触碰共享库）
# -*- coding: utf-8 -*-
"""零售 R1 服务层：门店属性 / 班次四态 / 钱箱会话。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md
  §4.4.1 store_profile / §4.4.2 store_shift 状态机 / §4.4.3 声明
  §4.4.16 cash_drawer_session / §12.3 服务落点 / §12.5 测试层

硬验收（R1）：四态流转 + 同台互斥 + 盲关释放收银台 + 关账需现金盘点。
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

from meta.migrations.v560__retail_store_tables import (  # noqa: E402
    INDEX_SQLS, TABLE_ORDER, TABLE_SQLS,
)
from meta.services.cash_drawer_service import CashDrawerService  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.store_profile_service import StoreProfileService  # noqa: E402
from meta.services.store_shift_service import (  # noqa: E402
    StoreShiftService,
    resolve_business_date,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
NON_STORE_ID = 11
INACTIVE_STORE_ID = 12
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

TXN_DDL = """
CREATE TABLE IF NOT EXISTS retail_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id INTEGER,
    status TEXT,
    posting_state TEXT,
    occurred_at TEXT,
    tenant_id INTEGER
)
"""


def _build_env():
    conn = _p2_mem_conn()
    conn.execute(LOCATIONS_DDL)
    for table in TABLE_ORDER:
        conn.execute(TABLE_SQLS[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    ds = MemDataSource(conn)
    for loc_id, role, status in (
            (STORE_ID, 'store', 'active'),
            (NON_STORE_ID, 'storage', 'active'),
            (INACTIVE_STORE_ID, 'store', 'inactive'),
            (OTHER_STORE_ID, 'store', 'active')):
        ds.insert('locations', {
            'id': loc_id, 'code': 'L%s' % loc_id, 'name': '地点%s' % loc_id,
            'location_type': 'warehouse', 'warehouse_role': role,
            'status': status, 'tenant_id': 1})
    ds.insert('store_cash_registers', {
        'id': REGISTER_ID, 'store_id': STORE_ID, 'code': 'R01',
        'status': 'active', 'tenant_id': 1})
    ds.insert('store_cash_registers', {
        'id': FOREIGN_REGISTER_ID, 'store_id': OTHER_STORE_ID, 'code': 'R02',
        'status': 'active', 'tenant_id': 1})
    profiles = StoreProfileService(ds)
    profiles.create_profile({'location_id': STORE_ID,
                             'day_cutoff_time': '06:00'})
    return {
        'conn': conn,
        'ds': ds,
        'profiles': profiles,
        'shifts': StoreShiftService(ds),
        'drawers': CashDrawerService(ds),
    }


@pytest.fixture
def env():
    context = _build_env()
    yield context
    context['conn'].close()


def _open_shift(env, **overrides):
    payload = {
        'store_id': STORE_ID,
        'register_id': REGISTER_ID,
        'opened_by_employee_id': EMPLOYEE_ID,
        'business_date': BUSINESS_DATE,
    }
    payload.update(overrides)
    return env['shifts'].open_shift(payload)


def _error_code(exc_info):
    return exc_info.value.code


def _ensure_txn_table(env):
    env['conn'].execute(TXN_DDL)


def _add_txn(env, shift_id, status='posted', posting_state='posted'):
    _ensure_txn_table(env)
    env['conn'].execute(
        'INSERT INTO retail_transactions (shift_id, status, posting_state, '
        'occurred_at, tenant_id) VALUES (?, ?, ?, ?, 1)',
        [shift_id, status, posting_state, '2026-12-14 09:00:00'])


# ---------------------------------------------------------------------------
# 营业日换算（D-R17）
# ---------------------------------------------------------------------------

def test_resolve_business_date_respects_cutoff():
    """早于切点归前一营业日；等于切点归当日。"""
    assert resolve_business_date('2026-12-14 03:00:00', '06:00') == '2026-12-13'
    assert resolve_business_date('2026-12-14 06:00:00', '06:00') == '2026-12-14'
    assert resolve_business_date('2026-12-14 23:30:00', '00:00') == '2026-12-14'


# ---------------------------------------------------------------------------
# store_profile（§4.4.1）
# ---------------------------------------------------------------------------

def test_profile_requires_store_role(env):
    """非 warehouse_role='store' 的地点不能建 profile。"""
    with pytest.raises(RetailError) as err:
        env['profiles'].create_profile({'location_id': NON_STORE_ID})
    assert _error_code(err) == 'STORE_LOCATION_NOT_STORE'


def test_profile_rejects_inactive_store(env):
    """停用门店不能建 profile。"""
    with pytest.raises(RetailError) as err:
        env['profiles'].create_profile({'location_id': INACTIVE_STORE_ID})
    assert _error_code(err) == 'STORE_LOCATION_INACTIVE'


def test_profile_is_one_per_store(env):
    """一店一条：同一门店第二次创建报重复。"""
    with pytest.raises(RetailError) as err:
        env['profiles'].create_profile({'location_id': STORE_ID})
    assert _error_code(err) == 'STORE_PROFILE_DUPLICATE'


def test_profile_store_range_requires_bounds(env):
    """store_range 必须至少给一个区间边界（D-R11）。"""
    with pytest.raises(RetailError) as err:
        env['profiles'].create_profile({
            'location_id': OTHER_STORE_ID,
            'price_control_mode': 'store_range'})
    assert _error_code(err) == 'STORE_RANGE_BOUNDS_REQUIRED'


def test_profile_location_is_immutable(env):
    """location_id 创建后不可改。"""
    profile = env['profiles'].find_by_location(STORE_ID)
    with pytest.raises(RetailError) as err:
        env['profiles'].update_profile(profile['id'],
                                       {'location_id': OTHER_STORE_ID})
    assert _error_code(err) == 'STORE_PROFILE_LOCATION_IMMUTABLE'


# ---------------------------------------------------------------------------
# 开班前置（§4.4.2）
# ---------------------------------------------------------------------------

def test_open_shift_requires_profile(env):
    """无 profile 的门店不能开班。"""
    with pytest.raises(RetailError) as err:
        _open_shift(env, store_id=OTHER_STORE_ID,
                    register_id=FOREIGN_REGISTER_ID)
    assert _error_code(err) == 'STORE_PROFILE_MISSING'


def test_open_shift_rejects_foreign_register(env):
    """收银台必须属于该门店。"""
    with pytest.raises(RetailError) as err:
        _open_shift(env, register_id=FOREIGN_REGISTER_ID)
    assert _error_code(err) == 'SHIFT_REGISTER_STORE_MISMATCH'


def test_open_shift_freezes_business_date(env):
    """开班冻结 business_date，生成首个班次号。"""
    shift = _open_shift(env)
    assert shift['status'] == 'open'
    assert str(shift['business_date'])[:10] == BUSINESS_DATE
    assert shift['shift_no'] == '001'


def test_open_shift_is_mutually_exclusive_per_register(env):
    """同一收银台同时刻只能有一个 open|suspended 班次。"""
    first = _open_shift(env)
    with pytest.raises(RetailError) as err:
        _open_shift(env, shift_no='002')
    assert _error_code(err) == 'SHIFT_REGISTER_OCCUPIED'
    assert err.value.details['shift_id'] == first['id']


def test_calendar_closed_day_requires_force(env):
    """营业日历 closed 拒绝开班；force 必须带原因。"""
    env['ds'].insert('store_calendars', {
        'store_id': STORE_ID, 'business_date': BUSINESS_DATE,
        'status': 'closed', 'tenant_id': 1})
    with pytest.raises(RetailError) as err:
        _open_shift(env)
    assert _error_code(err) == 'SHIFT_DAY_CLOSED'
    with pytest.raises(RetailError) as err:
        _open_shift(env, force=True)
    assert _error_code(err) == 'SHIFT_FORCE_REASON_REQUIRED'
    shift = _open_shift(env, force=True, force_reason='节假日补班')
    assert shift['status'] == 'open'


# ---------------------------------------------------------------------------
# 四态流转（§4.4.2）
# ---------------------------------------------------------------------------

def test_suspend_and_resume_flow(env):
    """open → suspended → open；open 不能再次 resume。"""
    shift = _open_shift(env)
    suspended = env['shifts'].suspend_shift(shift['id'])
    assert suspended['status'] == 'suspended'
    resumed = env['shifts'].resume_shift(shift['id'])
    assert resumed['status'] == 'open'
    with pytest.raises(RetailError) as err:
        env['shifts'].resume_shift(shift['id'])
    assert _error_code(err) == 'SHIFT_STATE_INVALID'


def test_blind_close_blocks_pending_posting(env):
    """存在待过账交易时不能盲关，除非显式强制。"""
    shift = _open_shift(env)
    _add_txn(env, shift['id'], status='posted', posting_state='pending')
    with pytest.raises(RetailError) as err:
        env['shifts'].blind_close_shift(shift['id'])
    assert _error_code(err) == 'SHIFT_PENDING_POSTING'
    with pytest.raises(RetailError) as err:
        env['shifts'].blind_close_shift(shift['id'], {'force': True})
    assert _error_code(err) == 'SHIFT_FORCE_REASON_REQUIRED'
    closed = env['shifts'].blind_close_shift(
        shift['id'], {'force': True, 'force_reason': '离线待补传'})
    assert closed['status'] == 'blind_closed'
    assert closed['blind_closed_at']


def test_blind_close_releases_register(env):
    """盲关即释放收银台：同台可开新班；blind_closed 不可回 open。"""
    first = _open_shift(env)
    env['shifts'].blind_close_shift(first['id'])
    second = _open_shift(env, shift_no='')
    assert second['id'] != first['id']
    assert second['shift_no'] == '002'
    with pytest.raises(RetailError) as err:
        env['shifts'].resume_shift(first['id'])
    assert _error_code(err) == 'SHIFT_STATE_INVALID'


# ---------------------------------------------------------------------------
# 声明与关账（§4.4.3 / §12.3）
# ---------------------------------------------------------------------------

def test_declaration_rules_and_close(env):
    """起始金额一次；盲关后补录需原因；现金声明缺失不可关账。"""
    shift = _open_shift(env)
    env['shifts'].add_declaration(shift['id'], {
        'type': 'start_amount', 'amount': 500,
        'declared_by_employee_id': EMPLOYEE_ID})
    with pytest.raises(RetailError) as err:
        env['shifts'].add_declaration(shift['id'], {
            'type': 'start_amount', 'amount': 600,
            'declared_by_employee_id': EMPLOYEE_ID})
    assert _error_code(err) == 'SHIFT_START_AMOUNT_EXISTS'

    env['shifts'].blind_close_shift(shift['id'])
    with pytest.raises(RetailError) as err:
        env['shifts'].close_shift(shift['id'])
    assert _error_code(err) == 'SHIFT_CASH_COUNT_MISSING'

    with pytest.raises(RetailError) as err:
        env['shifts'].add_declaration(shift['id'], {
            'type': 'tender_declaration', 'tender_type': 'cash', 'amount': 980,
            'declared_by_employee_id': EMPLOYEE_ID})
    assert _error_code(err) == 'SHIFT_POST_BLIND_REASON_REQUIRED'

    declaration = env['shifts'].add_declaration(shift['id'], {
        'type': 'tender_declaration', 'tender_type': 'cash', 'amount': 980,
        'declared_by_employee_id': EMPLOYEE_ID, 'note': '盲关后补录'})
    assert declaration['is_post_blind'] == 1

    closed = env['shifts'].close_shift(shift['id'])
    assert closed['status'] == 'closed'
    assert closed['closed_at']
    with pytest.raises(RetailError) as err:
        env['shifts'].add_declaration(shift['id'], {
            'type': 'tender_declaration', 'tender_type': 'card', 'amount': 1,
            'declared_by_employee_id': EMPLOYEE_ID})
    assert _error_code(err) == 'SHIFT_STATE_INVALID'


def test_void_requires_no_posted_transactions(env):
    """无 posted 交易可作废；有 posted 交易拒绝。"""
    shift = _open_shift(env)
    with pytest.raises(RetailError) as err:
        env['shifts'].void_shift(shift['id'])
    assert _error_code(err) == 'SHIFT_VOID_REASON_REQUIRED'
    voided = env['shifts'].void_shift(shift['id'], {'reason': '误开班'})
    assert voided['status'] == 'voided'

    second = _open_shift(env)
    _add_txn(env, second['id'])
    with pytest.raises(RetailError) as err:
        env['shifts'].void_shift(second['id'], {'reason': '收银台故障'})
    assert _error_code(err) == 'SHIFT_HAS_POSTED_TXN'


# ---------------------------------------------------------------------------
# 钱箱会话（§4.4.16）
# ---------------------------------------------------------------------------

def test_drawer_opening_float_is_derived(env):
    """opening_float 只能由 start_amount 派生，拒绝外部录入。"""
    shift = _open_shift(env)
    env['shifts'].add_declaration(shift['id'], {
        'type': 'start_amount', 'amount': 300,
        'declared_by_employee_id': EMPLOYEE_ID})
    with pytest.raises(RetailError) as err:
        env['drawers'].open_session({'shift_id': shift['id'],
                                     'opening_float': 999})
    assert _error_code(err) == 'DRAWER_OPENING_FLOAT_READONLY'

    session = env['drawers'].open_session({'shift_id': shift['id']})
    assert session['opening_float'] == 300.0
    assert session['status'] == 'open'
    with pytest.raises(RetailError) as err:
        env['drawers'].open_session({'shift_id': shift['id']})
    assert _error_code(err) == 'DRAWER_SESSION_OPEN_EXISTS'


def test_drawer_forced_open_requires_reason(env):
    """非 open 班次需强制开箱，且必须填原因。"""
    shift = _open_shift(env)
    env['shifts'].blind_close_shift(shift['id'])
    with pytest.raises(RetailError) as err:
        env['drawers'].open_session({'shift_id': shift['id']})
    assert _error_code(err) == 'DRAWER_SHIFT_NOT_OPEN'
    with pytest.raises(RetailError) as err:
        env['drawers'].open_session({'shift_id': shift['id'],
                                     'is_forced_open': True})
    assert _error_code(err) == 'DRAWER_FORCE_REASON_REQUIRED'
    session = env['drawers'].open_session({
        'shift_id': shift['id'], 'is_forced_open': True,
        'force_reason': '盲关后清点尾款'})
    assert session['is_forced_open'] == 1


def test_drawer_close_requires_count(env):
    """关箱必须填实点；expected_cash 取备用金（R1 无支付表）。"""
    shift = _open_shift(env)
    env['shifts'].add_declaration(shift['id'], {
        'type': 'start_amount', 'amount': 200,
        'declared_by_employee_id': EMPLOYEE_ID})
    session = env['drawers'].open_session({'shift_id': shift['id']})
    with pytest.raises(RetailError) as err:
        env['drawers'].close_session(session['id'], {})
    assert _error_code(err) == 'DRAWER_CLOSING_COUNT_REQUIRED'

    closed = env['drawers'].close_session(session['id'],
                                          {'closing_count': 180})
    assert closed['status'] == 'closed'
    assert closed['closing_count'] == 180.0
    assert closed['expected_cash'] == 200.0
    with pytest.raises(RetailError) as err:
        env['drawers'].close_session(session['id'], {'closing_count': 180})
    assert _error_code(err) == 'DRAWER_SESSION_CLOSED'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
