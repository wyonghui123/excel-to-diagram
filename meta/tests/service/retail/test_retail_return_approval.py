# ALLOW_RAW_SQL: 复用 R5 内存夹具，验证审批任务闭环（D-R103）
# -*- coding: utf-8 -*-
"""零售 §12.7.16 T3（D-R103）：退货审批任务闭环。"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.migrations import v576__retail_return_inventory_align as v576  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.retail_return_service import RetailReturnService  # noqa: E402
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


def _build_env():
    conn = _tds.new_compat_conn()
    for ddl in r5_fixture.FIXTURE_DDL:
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
    ds.insert('items', {
        'id': r5_fixture.ITEM_B, 'code': 'I-B', 'name': '不可退商品B',
        'base_uom': r5_fixture.UOM_ID, 'is_weighted': 0,
        'is_returnable': 0, 'tenant_id': 1})
    r5_fixture._seed_transaction(ds)
    return conn, ds


@pytest.fixture
def env():
    conn, ds = _build_env()
    yield ds
    conn.close()


def _make_window_approval_required(env):
    env.update('store_profiles', 100, {'return_window_days': 30})
    env.update('retail_transactions', r5_fixture.TXN_ID,
               {'business_date': r5_fixture._today(31)})


def _raises(code, func):
    with pytest.raises(RetailError) as caught:
        func()
    assert caught.value.code == code
    return caught.value


def test_create_return_creates_approval_task_same_tx(env):
    """D-R103：规则需审建单同事务建 tasks 审批任务并回写 approval_request_id。"""
    _make_window_approval_required(env)
    service = RetailReturnService(env)
    result = service.create_return(r5_fixture._payload(local_seq=6201))
    assert result['status'] == 'pending_approval'
    assert result['approval_required'] is True
    task_id = result['approval_task_id']
    assert task_id
    assert result['return']['approval_request_id'] == task_id
    tasks = env.query(
        "SELECT * FROM tasks WHERE type = 'approval' "
        "AND doc_ref_type = 'retail_return' AND doc_ref_id = ?",
        [str(result['return_id'])])
    assert len(tasks) == 1
    assert tasks[0]['id'] == task_id
    assert tasks[0]['status'] == 'waiting_approval'
    assert tasks[0]['origin_key'] == (
        'retail_return:%s:approval' % result['return_id'])

    submitted = service.submit_approval(result['return_id'], {})
    assert submitted['task_id'] == task_id
    assert submitted['return']['status'] == 'pending_approval'


def test_approve_and_reject_close_approval_task(env):
    _make_window_approval_required(env)
    service = RetailReturnService(env)
    first = service.create_return(r5_fixture._payload(local_seq=6202))
    task_id = first['approval_task_id']
    approved = service.approve(first['return_id'], {}, actor='mgr')
    assert approved['return']['status'] == 'approved'
    assert env.query('SELECT status FROM tasks WHERE id = ?',
                     [task_id])[0]['status'] == 'done'
    replay = service.approve(first['return_id'], {}, actor='mgr')
    assert replay['already_approved'] is True
    assert env.query('SELECT status FROM tasks WHERE id = ?',
                     [task_id])[0]['status'] == 'done'

    second = service.create_return(r5_fixture._payload(
        local_seq=6203, lines=[{
            'original_line_id': r5_fixture.LINE_B,
            'item_id': r5_fixture.ITEM_B, 'uom_id': r5_fixture.UOM_ID,
            'quantity': 1, 'reason_code': 'quality',
            'inventory_disposition': 'restock'}]))
    second_task = second['approval_task_id']
    rejected = service.reject(second['return_id'],
                              {'reason': '证据不足'}, actor='mgr')
    assert rejected['return']['status'] == 'rejected'
    assert env.query('SELECT status FROM tasks WHERE id = ?',
                     [second_task])[0]['status'] == 'cancelled'
    replay_reject = service.reject(second['return_id'], {'reason': '再次'})
    assert replay_reject['duplicate'] is True
    assert env.query('SELECT status FROM tasks WHERE id = ?',
                     [second_task])[0]['status'] == 'cancelled'
    _raises('RETAIL_RETURN_STATE_INVALID',
            lambda: service.post_return(second['return_id'], {}))


def test_create_return_approval_task_failure_rolls_back(env, monkeypatch):
    """D-R103：建审批任务失败 ⇒ 整个建单事务回滚，不留退货单/行。"""
    _make_window_approval_required(env)
    from meta.services.approval_task_service import ApprovalTaskService

    def _boom(self, *args, **kwargs):
        raise RuntimeError('task boom')

    monkeypatch.setattr(ApprovalTaskService, 'create_task', _boom)
    _raises('RETAIL_RETURN_APPROVAL_TASK_FAILED',
            lambda: RetailReturnService(env).create_return(
                r5_fixture._payload(local_seq=6204)))
    assert env.query(
        'SELECT COUNT(*) AS n FROM retail_returns')[0]['n'] == 0
    assert env.query(
        'SELECT COUNT(*) AS n FROM retail_return_lines')[0]['n'] == 0


def test_auto_approved_return_creates_no_approval_task(env):
    service = RetailReturnService(env)
    result = service.create_return(r5_fixture._payload(local_seq=6205))
    assert result['status'] == 'approved'
    assert result['approval_task_id'] is None
    assert env.query(
        'SELECT COUNT(*) AS n FROM tasks')[0]['n'] == 0
