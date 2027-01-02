# ALLOW_SQLITE_SYNTAX: 批223 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
# ALLOW_RAW_SQL: M1 POS 会员校验测试需在内存库自建零售/会员最小夹具并直查 SQL 验证审计与归属副作用
# -*- coding: utf-8 -*-
"""M1 POS 交易 member_ref 校验与自动 bind 测试（MP-T15 / §3.10）。"""
from __future__ import annotations


import pytest

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.migrations import v593__omni_member_metadata as v593  # noqa: E402
from meta.migrations import v595__omni_member_attribution as v595  # noqa: E402
from meta.migrations.v568__retail_transactions import (  # noqa: E402
    INDEX_SQLS, TABLE_SQLS,
)
from meta.services.member_account_service import MemberAccountService  # noqa: E402
from meta.services.member_attribution_service import (  # noqa: E402
    MemberAttributionService,
)
from meta.services.member_resolve_service import MemberResolveService  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.retail_transaction_service import (  # noqa: E402
    RetailTransactionService,
)
from meta.tests.service.retail.test_retail_transaction_service import (  # noqa: E402
    FIXTURE_DDL, ITEM_A, REGISTER_ID, SHIFT_ID, STORE_ID, UOM_ID, _payload,
    _today,
)
from meta.tests.shared.db_schema import create_audit_logs  # noqa: E402
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import new_compat_conn  # noqa: E402

MEMBER_EXT_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'person',
    source VARCHAR(50),
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS person_profiles (
    id INTEGER PRIMARY KEY,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(50),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(30),
    created_by VARCHAR(50),
    updated_by VARCHAR(50)
);
CREATE TABLE IF NOT EXISTS control_parameter_defs (
    id INTEGER PRIMARY KEY,
    code TEXT, name TEXT, domain TEXT, value_type TEXT,
    default_value TEXT, description TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS control_parameter_values (
    id INTEGER PRIMARY KEY,
    control_parameter_id INTEGER, org_id INTEGER,
    specificity_rank INTEGER DEFAULT 100, value TEXT,
    status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
);
"""


@pytest.fixture
def env():
    conn = new_compat_conn('omni_member_ref.db')
    conn.execute(
        'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
        'org_id INTEGER, warehouse_role TEXT, status TEXT, tenant_id INTEGER)')
    for ddl in FIXTURE_DDL:
        conn.execute(ddl)
    conn.executescript(MEMBER_EXT_DDL)
    create_audit_logs(conn)
    for sql in TABLE_SQLS:
        conn.execute(sql)
    # v568 迁移后新增列（与 test_retail_offline_transaction 夹具一致）
    conn.execute('ALTER TABLE retail_transactions ADD COLUMN '
                 'is_offline INTEGER NOT NULL DEFAULT 0')
    conn.execute('ALTER TABLE retail_transaction_discounts ADD COLUMN '
                 'affects_total INTEGER NOT NULL DEFAULT 1')
    for sql in INDEX_SQLS:
        conn.execute(sql)
    v593.migrate_conn(conn)
    v595.migrate_conn(conn)
    ds = MemDataSource(conn)
    ds.insert('locations', {'id': STORE_ID, 'code': 'S010', 'name': '门店10',
                            'org_id': 1, 'warehouse_role': 'store',
                            'status': 'active', 'tenant_id': 1})
    ds.insert('store_profiles', {'id': 100, 'location_id': STORE_ID,
                                 'status': 'active', 'day_cutoff_time': '00:00',
                                 'tenant_id': 1})
    ds.insert('store_cash_registers', {'id': REGISTER_ID, 'store_id': STORE_ID,
                                       'device_id': 'POS-03', 'status': 'active',
                                       'tenant_id': 1})
    ds.insert('store_shifts', {'id': SHIFT_ID, 'store_id': STORE_ID,
                               'register_id': REGISTER_ID, 'status': 'open',
                               'business_date': _today(), 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_A, 'code': 'I-A', 'name': '商品A',
                        'base_uom': UOM_ID, 'is_weighted': 0, 'tenant_id': 1})
    ds.insert('item_listings', {'item_id': ITEM_A, 'location_id': STORE_ID,
                                'status': 'listed', 'tenant_id': 1})
    ds.insert('promotion_rules', {'id': 77, 'promotion_id': 9,
                                  'version': 3, 'tenant_id': 1})
    ds.insert('control_parameter_defs', {
        'id': 1, 'code': 'retail.member_ref_strict', 'name': '严格会员校验',
        'domain': 'retail', 'value_type': 'bool', 'default_value': 'false',
        'status': 'active', 'tenant_id': 1})
    yield conn, ds
    conn.close()


def _member(ds, phone, name='POS会员'):
    return MemberAccountService(ds).register(
        {'phone': phone, 'name': name}, actor='tester')


def _strict(ds, enabled):
    ds.execute(
        "UPDATE control_parameter_defs SET default_value=? "
        "WHERE code='retail.member_ref_strict'", ['true' if enabled else 'false'])


def test_active_member_ref_marks_receipt_and_auto_binds(env):
    conn, ds = env
    member = _member(ds, '13800138501')
    receipt = RetailTransactionService(ds).submit(
        _payload(member_ref=member['member_no']), actor='1001')
    assert receipt['member_ref_valid'] is True
    assert receipt['member_usable'] is True
    assert receipt['member_normalized_to'] is None
    txn_id = receipt['transaction_id']

    attr = MemberAttributionService(ds)
    current = attr.current_attribution(member['id'])
    assert current['shop_id'] == STORE_ID
    assert current['channel'] == 'pos'
    assert current['action'] == 'bind'
    assert current['source_doc_type'] == 'pos_transaction'
    assert current['source_doc_id'] == str(txn_id)
    assert current['biz_key'] == 'attr:bind:pos:%s' % txn_id
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='omni.member.member_ref_invalid'"
    ).fetchone()[0] == 0


def test_frozen_member_ref_not_usable_and_not_bound(env):
    _conn, ds = env
    member = _member(ds, '13800138502')
    MemberAccountService(ds).change_status(
        member['id'], 'frozen', reason='风控', actor='tester')
    receipt = RetailTransactionService(ds).submit(
        _payload(member_ref=member['member_no']), actor='1001')
    assert receipt['member_ref_valid'] is True
    assert receipt['member_usable'] is False
    assert receipt['status'] == 'posted'
    assert MemberAttributionService(ds).current_attribution(member['id']) is None


def test_merged_member_ref_normalizes_and_binds_survivor(env):
    _conn, ds = env
    source = _member(ds, '13800138503', name='来源')
    target = _member(ds, '13800138504', name='保留')
    MemberAccountService(ds).merge_accounts(
        source['id'], target['id'], '重复注册', actor='tester')
    receipt = RetailTransactionService(ds).submit(
        _payload(member_ref=source['member_no']), actor='1001')
    assert receipt['member_ref_valid'] is True
    assert receipt['member_usable'] is True
    assert receipt['member_normalized_to'] == target['member_no']
    current = MemberAttributionService(ds).current_attribution(target['id'])
    assert current['shop_id'] == STORE_ID
    assert MemberAttributionService(ds).current_attribution(source['id']) is None


def test_unknown_and_closed_member_ref_warn_without_rejecting(env):
    conn, ds = env
    service = RetailTransactionService(ds)
    missing = service.submit(_payload(member_ref='M-NOT-EXIST'), actor='1001')
    assert missing['member_ref_valid'] is False
    assert missing['member_usable'] is False
    assert missing['status'] == 'posted'
    assert any(item['code'] == 'MEMBER_REF_NOT_FOUND'
               for item in missing['warnings'])

    closed_member = _member(ds, '13800138505')
    MemberAccountService(ds).change_status(
        closed_member['id'], 'closed', reason='注销', actor='tester')
    closed = service.submit(_payload(
        member_ref=closed_member['member_no'], local_seq=1288,
        receipt_no='S010-POS03-00001288'), actor='1001')
    assert closed['member_ref_valid'] is False
    assert any(item['code'] == 'MEMBER_REF_NOT_ACTIVE'
               for item in closed['warnings'])
    assert closed['status'] == 'posted'
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs "
        "WHERE action='omni.member.member_ref_invalid'"
    ).fetchone()[0] >= 2


def test_strict_mode_rejects_member_ref_before_persisting(env):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='严格模式预检前无交易 id 写审计空 object_id；PG audit_logs.object_id INTEGER NOT NULL 无法落库')
    conn, ds = env
    _strict(ds, True)
    service = RetailTransactionService(ds)
    with pytest.raises(RetailError) as exc:
        service.submit(_payload(member_ref='M-NOT-EXIST'), actor='1001')
    assert exc.value.code == 'MEMBER_REF_NOT_FOUND'
    assert conn.execute(
        'SELECT COUNT(*) FROM retail_transactions').fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs "
        "WHERE action='omni.member.member_ref_invalid'").fetchone()[0] == 1

    member = _member(ds, '13800138506')
    receipt = service.submit(
        _payload(member_ref=member['member_no']), actor='1001')
    assert receipt['member_ref_valid'] is True
    assert receipt['status'] == 'posted'


def test_resolve_exception_is_isolated_and_audited(env, monkeypatch):
    conn, ds = env
    member = _member(ds, '13800138507')

    def _boom(*_args, **_kwargs):
        raise RuntimeError('resolve down')

    monkeypatch.setattr(MemberResolveService, 'resolve', _boom)
    receipt = RetailTransactionService(ds).submit(
        _payload(member_ref=member['member_no']), actor='1001')
    assert receipt['status'] == 'posted'
    assert receipt['member_ref_valid'] is False
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs "
        "WHERE action='omni.member.member_ref_check_failed'").fetchone()[0] == 1
