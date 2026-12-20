# -*- coding: utf-8 -*-
"""SSC Phase 2A 第二个域 Adapter 测试：费控付款（付款队列）接入通用内核。

覆盖:
  · expense_payment shared_service profile 声明校验（YAML/目录项/权限一致）；
  · 付款生成 pending 自动开单（目录项 EXPENSE_PAYMENT + 通用队列 + task_kind=service_review）；
  · 导出不关单；回执 paid / 失败 failed / 取消 cancelled 回调关单并映射原因码；
  · 复用 SSC 内核表与状态机，无付款私有队列/SLA/工作项表。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import expense_payment_service as pay_svc
from meta.services import expense_policy_service as pol
from meta.services import expense_service as svc
from meta.services import shared_service_catalog_service as catalog_svc
from meta.services import shared_service_task_service as task_svc
from meta.services.shared_service_adapter import validate_shared_service_profile
from meta.tests.shared.expense_test_env import (
    category,
    seed_employee,
    set_manager,
)
from meta.tests.shared.ssc_test_env import build_env, create_default_queue

ACTOR_EMP = {'user_id': 1, 'employee_id': 21}
ACTOR_MGR = {'user_id': 2, 'employee_id': 22}
ACTOR_AUDIT = {'user_id': 3, 'employee_id': 23}
PAYMENT_SLA = {
    'SLA': {
        'first_response_minutes': 120,
        'first_response_warn_minutes': 15,
        'resolution_minutes': 1440,
        'resolution_warn_minutes': 120,
    },
}


@pytest.fixture()
def env(tmp_path):
    adapter, db_path = build_env(
        tmp_path, with_expense=True, migrate_payment=True)
    queue = create_default_queue(adapter, code='Q_EXPENSE_PAYMENT',
                                 provider_org_id=9)
    item = catalog_svc.get_catalog_item_by_code(adapter, 'EXPENSE_PAYMENT')
    assert item, '缺少种子目录项 EXPENSE_PAYMENT'
    catalog_svc.update_catalog_item(adapter, item['id'], {
        'default_queue_id': queue['id'],
        'sla_policy': PAYMENT_SLA,
    })
    adapter.commit()
    seed_employee(adapter, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(adapter, employee_id=23, name='审计员', user_id=3, party_id=103)
    set_manager(adapter, 21, 22)
    adapter.queue = queue
    adapter.catalog_item = catalog_svc.get_catalog_item(adapter, item['id'])
    yield adapter
    adapter.disconnect()


def _audit_required_policy(ds):
    policy = pol.create_policy(ds, {
        'code': 'P_PAY_AUDIT', 'name': '付款需审计政策', 'scope_type': 'global',
        'effective_from': '2026-01-01', 'effective_to': '2030-12-31',
        'is_audit_required': True,
    }, actor=ACTOR_EMP)
    ds.commit()
    pol.activate_policy(ds, policy['id'], actor=ACTOR_EMP)
    ds.commit()
    return policy


def _approved_claim(ds, title='付款队列测试'):
    per_diem = category(ds, 'PER_DIEM')
    claim = svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': title,
    }, lines=[{
        'expense_category_id': per_diem['id'], 'expense_date': '2026-12-10',
        'description': '差旅补贴', 'original_amount': 300,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)
    ds.commit()
    svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    svc.approve_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    svc.audit_actions(ds, claim['id'], 'approve', actor=ACTOR_AUDIT)
    ds.commit()
    return svc.get_claim(ds, claim['id'])


def _payment_task(ds, payment_id):
    return task_svc.find_latest_task_for_source(
        ds, 'expense_payment', payment_id, task_kind='service_review')


def _payment_for_claim(ds, claim):
    payments = pay_svc.list_payments(ds, claim_id=claim['id'])
    assert payments, '审批通过后未生成付款指令'
    return payments[0]


def test_payment_profile_open_export_and_paid_close(env):
    ds = env
    assert validate_shared_service_profile('expense_payment', ds) == []
    _audit_required_policy(ds)
    claim = _approved_claim(ds)
    assert claim['status'] in ('approved', 'ready_for_payment')
    payment = _payment_for_claim(ds, claim)
    assert payment['status'] == 'pending'

    # facet 回写与开单
    refreshed = pay_svc.get_payment(ds, payment['id'])
    assert int(refreshed['provider_org_id']) == 9
    assert int(refreshed['catalog_item_id']) == int(env.catalog_item['id'])
    task = _payment_task(ds, payment['id'])
    assert task is not None
    assert task['task_kind'] == 'service_review'
    assert task['status'] == 'ready'
    assert task['app_id'] == 'ssc'
    assert int(task['queue_id']) == int(env.queue['id'])
    inputs = task_svc.parse_json(task['inputs'], {})
    assert inputs['payment_no'] == payment['payment_no']
    assert int(inputs['claim_id']) == int(claim['id'])
    assert inputs['status_at_open'] == 'pending'
    milestones = task_svc.get_task_milestones(ds, task['id'])
    assert len(milestones) >= 1

    # 导出 pending→exported 不关单
    exported = pay_svc.export_payments(
        ds, payment_ids=[payment['id']], batch_no='BATCH-TEST-1',
        actor=ACTOR_AUDIT)
    ds.commit()
    assert exported['count'] == 1
    still_active = task_svc.get_task(ds, task['id'])
    assert still_active['status'] not in task_svc.TASK_TERMINAL_STATUSES

    # 回执 paid 关单 + 原因码
    paid = pay_svc.record_payment_receipt(
        ds, payment['id'], payment_reference='BANK-REF-1',
        status='paid', actor=ACTOR_AUDIT)
    ds.commit()
    assert paid['status'] == 'paid'
    closed_task = task_svc.get_task(ds, task['id'])
    assert closed_task['status'] == 'done'
    close_events = ds.execute(
        "SELECT outcome_reason_code, event_type FROM service_events "
        "WHERE subject_type='task' AND subject_id=? AND event_type='close'",
        (str(task['id']),)).fetchall()
    assert len(close_events) == 1
    assert close_events[0][0] == 'paid'
    assert pay_svc.get_payment(ds, payment['id'])['status'] == 'paid'


def test_payment_cancel_and_fail_close_tasks(env):
    ds = env
    _audit_required_policy(ds)
    # 取消：pending → cancelled
    claim1 = _approved_claim(ds, title='取消付款测试')
    payment1 = _payment_for_claim(ds, claim1)
    task1 = _payment_task(ds, payment1['id'])
    assert task1 is not None
    cancelled = pay_svc.cancel_payment(
        ds, payment1['id'], reason='重复付款', actor=ACTOR_AUDIT)
    ds.commit()
    assert cancelled['status'] == 'cancelled'
    assert task_svc.get_task(ds, task1['id'])['status'] == 'done'
    ev1 = ds.execute(
        "SELECT outcome_reason_code FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='close'", (str(task1['id']),)).fetchone()
    assert ev1[0] == 'cancelled'

    # 失败：pending → failed
    claim2 = _approved_claim(ds, title='失败付款测试')
    payment2 = _payment_for_claim(ds, claim2)
    task2 = _payment_task(ds, payment2['id'])
    assert task2 is not None
    failed = pay_svc.record_payment_receipt(
        ds, payment2['id'], status='failed', failure_reason='账户异常',
        actor=ACTOR_AUDIT)
    ds.commit()
    assert failed['status'] == 'failed'
    assert task_svc.get_task(ds, task2['id'])['status'] == 'done'
    ev2 = ds.execute(
        "SELECT outcome_reason_code FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='close'", (str(task2['id']),)).fetchone()
    assert ev2[0] == 'failed'


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
