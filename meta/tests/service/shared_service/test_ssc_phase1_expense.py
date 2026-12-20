# -*- coding: utf-8 -*-
"""SSC Phase 1 费控 Adapter 契约测试（单据即请求）。

覆盖:
  · 报销单审批通过进入 audit_pending → 自动开单（EXPENSE_AUDIT 目录项 + 通用队列 +
    task_kind=service_review + SLA/OLA 里程碑 + open 事件），写回 facet 快照；
  · 审计动作（通过/退回/驳回）回调关单，resolve/close 事件含 outcome_reason_code；
  · 退回重提进入新周期（cycle_no+1、新 origin_key 新任务），旧任务已关单；
  · 域动作双权限校验、关联源单投影白名单与无权隐藏；
  · 可选异常 Case 升级钩子写 escalate 事件；
  · 指标按 provider_org / catalog_item 过滤正确。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import expense_policy_service as pol
from meta.services import expense_service as svc
from meta.services import shared_service_metrics_service as metrics_svc
from meta.services import shared_service_permission_service as perm_svc
from meta.services import shared_service_task_service as task_svc
from meta.services.expense_common import ExpenseError
from meta.services.expense_shared_service_adapter import ExpenseClaimSharedServiceAdapter
from meta.services.shared_service_adapter import get_adapter
from meta.services.shared_service_common import SharedServiceError
from meta.tests.shared.expense_test_env import (
    category,
    seed_employee,
    set_manager,
)
from meta.tests.shared.ssc_test_env import (
    bind_expense_audit_catalog,
    build_env,
    create_default_queue,
)

ACTOR_EMP = {'user_id': 1, 'employee_id': 21}
ACTOR_MGR = {'user_id': 2, 'employee_id': 22}
ACTOR_AUDIT = {'user_id': 3, 'employee_id': 23}


@pytest.fixture()
def env(tmp_path):
    adapter, db_path = build_env(tmp_path, with_expense=True)
    queue = create_default_queue(adapter, code='Q_EXPENSE_AUDIT',
                                 provider_org_id=9)
    item = bind_expense_audit_catalog(adapter, queue['id'])
    seed_employee(adapter, employee_id=22, name='经理', user_id=2, party_id=102)
    seed_employee(adapter, employee_id=23, name='审计员', user_id=3, party_id=103)
    set_manager(adapter, 21, 22)
    adapter.queue = queue
    adapter.catalog_item = item
    yield adapter
    adapter.disconnect()


def _audit_required_policy(ds):
    policy = pol.create_policy(ds, {
        'code': 'P_AUDIT', 'name': '需审计政策', 'scope_type': 'global',
        'effective_from': '2026-01-01', 'effective_to': '2030-12-31',
        'is_audit_required': True,
    }, actor=ACTOR_EMP)
    ds.commit()
    pol.activate_policy(ds, policy['id'], actor=ACTOR_EMP)
    ds.commit()
    return policy


def _create_claim(ds):
    per_diem = category(ds, 'PER_DIEM')
    claim = svc.create_claim(ds, {
        'requester_employee_id': 21, 'org_id': 9, 'currency_id': 1,
        'title': 'SSC 费控集成测试',
    }, lines=[{
        'expense_category_id': per_diem['id'], 'expense_date': '2026-12-10',
        'description': '差旅补贴', 'original_amount': 300,
        'funding_source': 'employee_personal',
    }], actor=ACTOR_EMP)
    ds.commit()
    return claim


def _open_audit_task(ds, claim):
    submitted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert submitted['status'] == 'pending_approval'
    approved = svc.approve_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    assert approved['status'] == 'audit_pending'
    tasks = ds.execute(
        "SELECT * FROM tasks WHERE doc_ref_type='expense_claim' AND doc_ref_id=? "
        "AND status NOT IN ('done','failed','cancelled','skipped','dead') "
        "ORDER BY created_at DESC", (str(claim['id']),)).fetchall()
    assert tasks, 'audit_pending 未自动开共享服务任务'
    columns = [c[0] for c in ds.execute('SELECT * FROM tasks LIMIT 0').description]
    rows = [dict(zip(columns, tuple(row))) for row in tasks]
    return approved, rows[0]


def test_audit_pending_opens_task_and_audit_action_closes(env):
    ds = env
    _audit_required_policy(ds)
    claim = _create_claim(ds)
    approved, task = _open_audit_task(ds, claim)
    task_id = task['id']
    assert task['task_kind'] == 'service_review'
    assert task['status'] == 'ready'
    assert int(task['queue_id']) == int(env.queue['id'])
    assert task['app_id'] == 'ssc'
    assert 'cycle_no' in (task.get('inputs') or '')
    # facet 快照写回报销单
    refreshed = svc.get_claim(ds, claim['id'])
    assert int(refreshed['provider_org_id']) == 9
    assert int(refreshed['catalog_item_id']) == int(env.catalog_item['id'])
    # 里程碑（SLA 2 条 + OLA 1 条）与 open 事件
    milestones = task_svc.get_task_milestones(ds, task_id)
    assert len(milestones) == 3
    assert {m['agreement_level'] for m in milestones} == {'SLA', 'OLA'}
    event = ds.execute(
        "SELECT event_type FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='open'", (str(task_id),)).fetchall()
    assert len(event) == 1
    # 域动作校验 + 双权限
    adapter = get_adapter('expense_claim')
    assert isinstance(adapter, ExpenseClaimSharedServiceAdapter)
    assert adapter.validate_action(ds, claim['id'], task_id, 'approve') is True
    with pytest.raises(SharedServiceError) as exc:
        adapter.validate_action(ds, claim['id'], task_id, 'not_an_action')
    assert exc.value.code == 'ssc_action_not_allowed'
    with pytest.raises(ExpenseError):
        svc.approve_claim(ds, claim['id'], actor=ACTOR_EMP)
    # 认领开工后执行审计通过 → 自动关单
    task_svc.claim_task(ds, task_id, 'E0003',
                        allowed_queue_ids=[env.queue['id']])
    task_svc.start_task(ds, task_id)
    ds.commit()
    done_claim = svc.audit_actions(ds, claim['id'], 'approve', actor=ACTOR_AUDIT)
    ds.commit()
    assert done_claim['status'] == 'ready_for_payment'
    closed_task = task_svc.get_task(ds, task_id)
    assert closed_task['status'] == 'done'
    milestones_after = {m['id']: m for m in task_svc.get_task_milestones(ds, task_id)}
    assert all(m['state'] in ('Met', 'Breached') for m in milestones_after.values())
    close_event = ds.execute(
        "SELECT outcome_reason_code, manual_intervention, touchless "
        "FROM service_events WHERE subject_type='task' AND subject_id=? "
        "AND event_type='close'", (str(task_id),)).fetchone()
    assert close_event[0] == 'approved'
    assert int(close_event[1]) == 1 and int(close_event[2]) == 0
    # 关联源单投影：无读权限隐藏，有读权限只返回白名单字段
    hidden = perm_svc.related_source_projection(
        ds, source_type='expense_claim', source_id=claim['id'],
        white_list=['claim_no', 'status'],
        granted_permissions=['shared_service_task:read'])
    assert hidden['visible'] is False
    visible = perm_svc.related_source_projection(
        ds, source_type='expense_claim', source_id=claim['id'],
        white_list=['claim_no', 'status'],
        granted_permissions=['expense_claim:read'])
    assert visible['visible'] is True
    assert set(visible['fields'].keys()) == {'claim_no', 'status'}
    # 域动作双权限服务
    assert perm_svc.assert_domain_action(
        'expense_claim', 'approve',
        granted_permissions=['expense_claim:audit']) is None
    with pytest.raises(SharedServiceError) as exc:
        perm_svc.assert_domain_action(
            'expense_claim', 'approve',
            granted_permissions=['shared_service_task:claim'])
    assert exc.value.code == 'ssc_domain_permission_denied'
    # 指标
    snapshot = metrics_svc.metrics(
        ds, provider_org_id=9, catalog_item_id=env.catalog_item['id'])
    assert snapshot['backlog_count'] == 0
    assert snapshot['processing_duration']['count'] == 1
    assert snapshot['reject_reason_distribution'].get('approved') == 1
    assert snapshot['sla_attainment']['by_level']['SLA']['met'] == 2
    assert snapshot['sla_attainment']['by_level']['OLA']['met'] == 1


def test_return_resubmit_cycle2_and_exception_escalate(env):
    ds = env
    _audit_required_policy(ds)
    claim = _create_claim(ds)
    _approved, task1 = _open_audit_task(ds, claim)
    task1_id = task1['id']
    returned = svc.audit_actions(ds, claim['id'], 'return', reason='补充说明',
                                 actor=ACTOR_AUDIT)
    ds.commit()
    assert returned['status'] == 'returned'
    closed1 = task_svc.get_task(ds, task1_id)
    assert closed1['status'] == 'done'
    reason1 = ds.execute(
        "SELECT outcome_reason_code FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='close'", (str(task1_id),)).fetchone()[0]
    assert reason1 == 'returned'
    # 退回后可编辑并重提 → 审批通过再次 audit_pending → 新周期开单
    svc.update_claim(ds, claim['id'], {'business_purpose': '补充出差事由'},
                     actor=ACTOR_EMP)
    ds.commit()
    asserted = svc.submit_claim(ds, claim['id'], actor=ACTOR_EMP)
    ds.commit()
    assert asserted['status'] == 'pending_approval'
    approved2 = svc.approve_claim(ds, claim['id'], actor=ACTOR_MGR)
    ds.commit()
    assert approved2['status'] == 'audit_pending'
    task2 = task_svc.find_active_task_for_source(
        ds, 'expense_claim', claim['id'], task_kind='service_review')
    assert task2 and task2['id'] != task1_id
    assert task2['origin_key'] == 'ssc:expense_claim:%s:2:service_review' % claim['id']
    assert '"cycle_no": 2' in (task2.get('inputs') or '')
    # 可选异常 Case 升级钩子：记录 escalate 事件
    adapter = get_adapter('expense_claim')
    escalated = adapter.on_exception_escalate(
        ds, claim['id'], request_id=55,
        payload={'finding_type': 'missing_receipt'}, actor=ACTOR_AUDIT)
    assert escalated['recorded'] is True and escalated['task_id'] == task2['id']
    ds.commit()
    esc_count = ds.execute(
        "SELECT COUNT(*) FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='escalate'", (str(task2['id']),)).fetchone()[0]
    assert esc_count == 1
    # 审计驳回 → 关单
    rejected = svc.audit_actions(ds, claim['id'], 'reject', reason='不合规',
                                 actor=ACTOR_AUDIT)
    ds.commit()
    assert rejected['status'] == 'rejected'
    assert task_svc.get_task(ds, task2['id'])['status'] == 'done'
    reason2 = ds.execute(
        "SELECT outcome_reason_code FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='close'", (str(task2['id']),)).fetchone()[0]
    assert reason2 == 'rejected'
    # 指标按 catalog 维度：2 个完成任务，原因分布 returned/rejected，均人工介入
    snapshot = metrics_svc.metrics(
        ds, provider_org_id=9, catalog_item_id=env.catalog_item['id'])
    assert snapshot['backlog_count'] == 0
    assert snapshot['processing_duration']['count'] == 2
    assert snapshot['reject_reason_distribution'] == {
        'returned': 1, 'rejected': 1}
    assert snapshot['touchless_rate'] == 0.0
    assert snapshot['escalation_count'] == 1
    assert snapshot['rework_rate'] == round(1 / 2, 4)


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
