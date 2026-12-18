# ALLOW_RAW_SQL: 用例在内存库自建退货两表与最小交易 / 支付 / 参数夹具
# -*- coding: utf-8 -*-
"""零售 R5：退货守卫（meta/core/retail_guards.py）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.3 / §12.7.13 E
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
from meta.core.retail_guards import (  # noqa: E402
    RETAIL_RETURN_INVALID, RETAIL_RETURN_POST_INVALID,
    RETAIL_RETURN_REVERSE_INVALID,
)
from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
OTHER_STORE_ID = 11
RETURN_ID = 601
TXN_ID = 500

BASE_DDL = (
    'CREATE TABLE retail_transactions (id INTEGER PRIMARY KEY, store_id INTEGER, '
    "receipt_no TEXT, business_date TEXT, status TEXT DEFAULT 'posted', "
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, default_value TEXT, status TEXT DEFAULT \'active\', '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'control_parameter_id INTEGER, org_id INTEGER, specificity_rank INTEGER '
    "DEFAULT 100, value TEXT, status TEXT DEFAULT 'active', "
    'tenant_id INTEGER DEFAULT 1)',
)


@pytest.fixture
def env():
    conn = _p2_mem_conn()
    for ddl in BASE_DDL:
        conn.execute(ddl)
    for statement in v575.TABLE_SQLS:
        conn.execute(statement)
    conn.execute(v575.PAYMENTS_V575_SQL)
    ds = MemDataSource(conn)
    ds.insert('retail_transactions', {
        'id': TXN_ID, 'store_id': STORE_ID, 'receipt_no': 'S010-500',
        'business_date': '2026-12-15', 'status': 'posted', 'tenant_id': 1})
    ds.insert('retail_returns', {
        'id': RETURN_ID, 'store_id': STORE_ID, 'original_store_id': STORE_ID,
        'register_id': 3, 'shift_id': 8801, 'business_date': '2026-12-15',
        'return_no': 'RT-601', 'device_id': 'POS-03', 'local_seq': 601,
        'original_transaction_id': TXN_ID, 'return_type': 'customer',
        'status': 'approved', 'refund_tender_mode': 'same_as_original',
        'refund_total': 10, 'is_offline': 0,
        'occurred_at': '2026-12-15 10:00:00',
        'submitted_at': '2026-12-15 10:00:00',
        'operated_by_employee_id': 771, 'tenant_id': 1})
    ds.insert('retail_return_lines', {
        'retail_return_id': RETURN_ID, 'line_no': 1, 'original_line_id': 1,
        'item_id': 10021, 'uom_id': 3, 'quantity': 1, 'unit_price': None,
        'line_refund_amount': 10, 'tax_amount': 1, 'reason_code': 'quality',
        'inventory_disposition': 'restock', 'tenant_id': 1})
    ds.insert('retail_payments', {
        'transaction_id': None, 'line_no': 1, 'direction': 'out',
        'tender_type': 'cash', 'amount': 10, 'status': 'registered',
        'retail_return_id': RETURN_ID, 'tenant_id': 1})
    yield {'conn': conn, 'ds': ds}
    conn.close()


def _ctx(env, action, data=None, old_data=None, row_id=RETURN_ID):
    return GuardContext(
        object_id='retail_return', action=action,
        data_source=env['ds'], params=data or {}, old_data=old_data or {},
        row_id=row_id)


def test_guards_registered():
    assert {'retail_return_create', 'retail_return_post',
            'retail_return_reverse'} <= set(GUARDS)


def test_create_blocks_missing_store_and_posted_status(env):
    guard = GUARDS['retail_return_create']
    result = guard(_ctx(env, 'crud_create', data={'status': 'draft'}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_INVALID

    result = guard(_ctx(env, 'crud_create', data={
        'store_id': STORE_ID, 'status': 'posted'}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_INVALID


def test_create_blocks_unapproved_direct_status(env):
    guard = GUARDS['retail_return_create']
    # 无原单 ⇒ 需审批集合，不得直通 approved
    result = guard(_ctx(env, 'crud_create', data={
        'store_id': STORE_ID, 'status': 'approved',
        'refund_tender_mode': 'same_as_original'}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_INVALID
    # 草稿可直写
    result = guard(_ctx(env, 'crud_create', data={
        'store_id': STORE_ID, 'status': 'draft'}))
    assert result.ok is True


def test_create_cross_store_requires_switch(env):
    guard = GUARDS['retail_return_create']
    data = {'store_id': OTHER_STORE_ID, 'status': 'draft',
            'original_transaction_id': TXN_ID}
    result = guard(_ctx(env, 'crud_create', data=data))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_INVALID
    env['ds'].insert('control_parameter_defs', {
        'code': 'retail.return.cross_store', 'default_value': 'true',
        'status': 'active', 'tenant_id': 1})
    result = guard(_ctx(env, 'crud_create', data=data))
    assert result.ok is True


def test_create_blocks_original_transaction_not_posted(env):
    guard = GUARDS['retail_return_create']
    env['ds'].update('retail_transactions', TXN_ID, {'status': 'voided'})
    result = guard(_ctx(env, 'crud_create', data={
        'store_id': STORE_ID, 'status': 'draft',
        'original_transaction_id': TXN_ID}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_INVALID


def test_post_requires_approved_and_three_way_tie(env):
    guard = GUARDS['retail_return_post']
    approved = {'id': RETURN_ID, 'status': 'approved'}
    result = guard(_ctx(env, 'crud_update', data={
        'status': 'posted', 'refund_total': 10}, old_data=approved))
    assert result.ok is True

    # 支付行合计 ≠ 头
    result = guard(_ctx(env, 'crud_update', data={
        'status': 'posted', 'refund_total': 12}, old_data=approved))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_POST_INVALID

    # 非 approved 不可过账
    result = guard(_ctx(env, 'crud_update', data={
        'status': 'posted', 'refund_total': 10},
        old_data={'id': RETURN_ID, 'status': 'pending_approval'}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_POST_INVALID


def test_reverse_requires_posted_and_unique(env):
    guard = GUARDS['retail_return_reverse']
    data = {'status': 'reversed'}
    result = guard(_ctx(env, 'crud_update', data=data,
                        old_data={'id': RETURN_ID, 'status': 'approved'}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_REVERSE_INVALID

    result = guard(_ctx(env, 'crud_update', data=data,
                        old_data={'id': RETURN_ID, 'status': 'posted'}))
    assert result.ok is True

    # 已存在两张冲正单 ⇒ 违反冲正唯一
    env['ds'].insert('retail_returns', {
        'id': 602, 'store_id': STORE_ID, 'original_store_id': STORE_ID,
        'register_id': 3, 'shift_id': 8801, 'business_date': '2026-12-15',
        'return_no': 'RT-602', 'device_id': 'POS-03', 'local_seq': 602,
        'original_transaction_id': TXN_ID, 'return_type': 'customer',
        'status': 'posted', 'refund_tender_mode': 'same_as_original',
        'refund_total': -10, 'is_offline': 0,
        'occurred_at': '2026-12-15 11:00:00',
        'submitted_at': '2026-12-15 11:00:00',
        'operated_by_employee_id': 771, 'reversal_of_return_id': RETURN_ID,
        'tenant_id': 1})
    env['ds'].insert('retail_returns', {
        'id': 603, 'store_id': STORE_ID, 'original_store_id': STORE_ID,
        'register_id': 3, 'shift_id': 8801, 'business_date': '2026-12-15',
        'return_no': 'RT-603', 'device_id': 'POS-03', 'local_seq': 603,
        'original_transaction_id': TXN_ID, 'return_type': 'customer',
        'status': 'posted', 'refund_tender_mode': 'same_as_original',
        'refund_total': -10, 'is_offline': 0,
        'occurred_at': '2026-12-15 11:05:00',
        'submitted_at': '2026-12-15 11:05:00',
        'operated_by_employee_id': 771, 'reversal_of_return_id': RETURN_ID,
        'tenant_id': 1})
    result = guard(_ctx(env, 'crud_update', data=data,
                        old_data={'id': RETURN_ID, 'status': 'posted'}))
    assert result.ok is False
    assert result.rule == RETAIL_RETURN_REVERSE_INVALID

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
