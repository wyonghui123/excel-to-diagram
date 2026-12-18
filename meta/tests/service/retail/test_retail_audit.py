# ALLOW_RAW_SQL: 复用 R5 内存夹具 + 审计表 DDL，断言 audit_logs 四要素
# -*- coding: utf-8 -*-
"""零售 §12.7.16 T2（D-R101 / A2）：敏感动作审计四要素与失败隔离。"""

import json
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.migrations import v576__retail_return_inventory_align as v576  # noqa: E402
from meta.services import retail_audit  # noqa: E402
from meta.services.retail_audit import log_retail_event  # noqa: E402
from meta.services.retail_return_service import RetailReturnService  # noqa: E402
from meta.services.retail_transaction_service import (  # noqa: E402
    RetailTransactionService,
)
from meta.tests.service.retail import (  # noqa: E402
    test_retail_return_service as r5_fixture,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

AUDIT_LOG_DDL = (
    'CREATE TABLE audit_logs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    "object_type TEXT, object_id TEXT, action TEXT, "
    "field_name TEXT, old_value TEXT, new_value TEXT, extra_data TEXT, "
    "user_id TEXT, user_name TEXT, ip_address TEXT, user_agent TEXT, "
    "created_at TEXT, trace_id TEXT, transaction_id TEXT, status TEXT, "
    "status_entered_at TEXT, retry_count INTEGER, error_message TEXT, "
    "agent_id TEXT, agent_session_id TEXT, tool_call_id TEXT, "
    "agent_reasoning TEXT, parent_object_type TEXT, parent_object_id INTEGER, "
    "log_category TEXT, log_level TEXT, action_kind TEXT, outcome TEXT, "
    "parent_action_id INTEGER, retention_until TEXT, "
    "change_set_id TEXT, reason_code TEXT, cascade_root_id TEXT, "
    "cascade_root_action TEXT, prev_hash TEXT, row_hash TEXT, "
    "created_at_epoch INTEGER)"
)


def _build_env():
    conn = _tds.new_compat_conn()
    for ddl in r5_fixture.FIXTURE_DDL + (AUDIT_LOG_DDL,):
        conn.execute(ddl)
    for sql in v575.INDEX_SQLS:
        conn.execute(sql)
    conn.execute('CREATE VIEW v_retail_returnable_lines AS\n%s'
                 % v576.VIEW_RETURNABLE_SQL)
    conn.execute('CREATE VIEW v_retail_return_payment_summary AS\n%s'
                 % v575.VIEW_PAYMENT_SUMMARY_SQL)
    ds = MemDataSource(conn)
    ds.insert('locations', {
        'id': r5_fixture.STORE_ID, 'code': 'S010', 'name': '门店10',
        'org_id': 1, 'warehouse_role': 'store', 'status': 'active',
        'tenant_id': 1})
    ds.insert('store_profiles', {
        'id': 100, 'location_id': r5_fixture.STORE_ID, 'status': 'active',
        'day_cutoff_time': '00:00', 'return_window_days': 0,
        'price_adjust_window_days': 0, 'tenant_id': 1})
    ds.insert('store_cash_registers', {
        'id': r5_fixture.REGISTER_ID, 'store_id': r5_fixture.STORE_ID,
        'device_id': 'POS-03', 'status': 'active', 'tenant_id': 1})
    ds.insert('store_shifts', {
        'id': r5_fixture.SHIFT_ID, 'store_id': r5_fixture.STORE_ID,
        'register_id': r5_fixture.REGISTER_ID, 'status': 'open',
        'business_date': r5_fixture._today(), 'tenant_id': 1})
    ds.insert('items', {
        'id': r5_fixture.ITEM_A, 'code': 'I-A', 'name': '商品A',
        'base_uom': r5_fixture.UOM_ID, 'is_weighted': 0,
        'is_returnable': 1, 'tenant_id': 1})
    r5_fixture._seed_transaction(ds)
    return conn, ds


@pytest.fixture
def audited_env():
    conn, ds = _build_env()
    yield ds
    conn.close()


def _rows(ds, object_type, action):
    rows = ds.query(
        'SELECT * FROM audit_logs WHERE object_type = ? AND action = ? '
        'ORDER BY id ASC', [object_type, action])
    return rows


def _extra(row):
    return json.loads(row.get('extra_data') or '{}')


def test_log_retail_event_writes_fixed_extra_keys(audited_env):
    ok = log_retail_event(
        audited_env, object_type='retail_return', object_id=1,
        action='probe', actor='emp-7', device_id='POS-03',
        register_id=r5_fixture.REGISTER_ID, store_id=r5_fixture.STORE_ID,
        before={'status': 'draft'}, after={'status': 'approved'},
        reason_code='manual_override', approval_ref='task-abc',
        trace_id='tr-probe', extra={'note': 'x'})
    assert ok is True
    rows = _rows(audited_env, 'retail_return', 'probe')
    assert len(rows) == 1
    row = rows[0]
    assert row['object_id'] == '1'
    assert str(row['user_id']) == 'emp-7'
    extra = _extra(row)
    assert extra['device_id'] == 'POS-03'
    assert extra['register_id'] == r5_fixture.REGISTER_ID
    assert extra['store_id'] == r5_fixture.STORE_ID
    assert extra['before'] == {'status': 'draft'}
    assert extra['after'] == {'status': 'approved'}
    assert extra['reason_code'] == 'manual_override'
    assert extra['approval_ref'] == 'task-abc'
    assert extra['trace_id'] == 'tr-probe'
    assert extra['note'] == 'x'


def test_return_lifecycle_writes_audit_four_elements(audited_env):
    service = RetailReturnService(audited_env)
    created = service.create_return(r5_fixture._payload(local_seq=7101))
    return_id = created['return_id']
    service.post_return(return_id, {}, actor='emp-1')
    reversed_doc = service.reverse_return(return_id, {'reason': '误操作'},
                                          actor='emp-1')

    creates = _rows(audited_env, 'retail_return', 'create')
    assert len(creates) == 1
    create_extra = _extra(creates[0])
    assert creates[0]['object_id'] == str(return_id)
    assert str(creates[0]['user_id']) == 'None' or creates[0]['user_id'] in (
        None, 'None', '')
    assert create_extra['device_id'] == 'POS-03'
    assert create_extra['register_id'] == r5_fixture.REGISTER_ID
    assert create_extra['store_id'] == r5_fixture.STORE_ID
    assert create_extra['after']['status'] == 'approved'

    posts = _rows(audited_env, 'retail_return', 'post')
    assert len(posts) >= 1
    post_extra = _extra(posts[0])
    assert str(posts[0]['user_id']) == 'emp-1'
    assert post_extra['device_id'] == 'POS-03'
    assert post_extra['register_id'] == r5_fixture.REGISTER_ID
    assert post_extra['store_id'] == r5_fixture.STORE_ID
    assert post_extra['before'] == {'status': 'approved'}
    assert post_extra['after']['status'] == 'posted'

    reverses = _rows(audited_env, 'retail_return', 'reverse')
    assert len(reverses) == 1
    reverse_extra = _extra(reverses[0])
    assert reverses[0]['object_id'] == str(reversed_doc['return_id'])
    assert str(reverses[0]['user_id']) == 'emp-1'
    assert reverse_extra['reason_code'] == 'reverse'
    assert reverse_extra['original_return_id'] == return_id


def test_audit_failure_does_not_break_business(audited_env, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError('audit down')

    monkeypatch.setattr(retail_audit, 'write_business_audit', _boom)
    service = RetailReturnService(audited_env)
    created = service.create_return(r5_fixture._payload(local_seq=7102))
    posted = service.post_return(created['return_id'], {})
    assert posted['status'] == 'posted'
    assert audited_env.query(
        'SELECT COUNT(*) AS n FROM audit_logs')[0]['n'] == 0


def test_manual_price_discount_and_void_write_audit(audited_env):
    service = RetailTransactionService(audited_env)
    transaction = {
        'id': r5_fixture.TXN_ID, 'device_id': 'POS-03',
        'register_id': r5_fixture.REGISTER_ID,
        'store_id': r5_fixture.STORE_ID, 'status': 'posted',
        'posting_state': 'posted', 'receipt_no': 'S010-500',
        'net_amount': 9, 'paid_amount': 9,
        'business_date': r5_fixture._today(), 'discount_amount': 1,
    }
    lines = [{
        'line_no': 1, 'item_id': r5_fixture.ITEM_A, 'unit_price': 9,
        'price_source': 'manual', 'manual_price_reason': 'price_match',
        'approved_by_employee_id': r5_fixture.EMPLOYEE_ID}]
    discounts = [{
        'line_no': 1, 'source': 'manual', 'amount': 1,
        'approved_by_employee_id': r5_fixture.EMPLOYEE_ID}]
    service._log_submit_audit(transaction, 'emp-2', lines, discounts)

    creates = _rows(audited_env, 'retail_transaction', 'create')
    assert len(creates) == 1
    create_extra = _extra(creates[0])
    assert creates[0]['object_id'] == str(r5_fixture.TXN_ID)
    assert create_extra['device_id'] == 'POS-03'
    assert create_extra['register_id'] == r5_fixture.REGISTER_ID
    assert create_extra['store_id'] == r5_fixture.STORE_ID

    prices = _rows(audited_env, 'retail_transaction', 'manual_price')
    assert len(prices) == 1
    price_extra = _extra(prices[0])
    assert price_extra['reason_code'] == 'price_match'
    assert price_extra['approval_ref'] == str(r5_fixture.EMPLOYEE_ID)
    assert price_extra['after']['lines'][0]['unit_price'] == 9

    discounts_rows = _rows(audited_env, 'retail_transaction',
                           'manual_discount')
    assert len(discounts_rows) == 1
    discount_extra = _extra(discounts_rows[0])
    assert discount_extra['approval_ref'] == str(r5_fixture.EMPLOYEE_ID)
    assert discount_extra['after']['discounts'][0]['amount'] == 1
