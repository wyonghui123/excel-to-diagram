# -*- coding: utf-8 -*-
"""通用共享服务中心 Phase 0 契约测试。

覆盖:
  · 迁移：assignment_groups / 扩展列 / tasks queue_id + service_review /
    sla_milestone & service_event 泛化主体 + 旧工单位回填 / 种子枚举权限目录项；
  · 目录与队列配置：业务单据模式绑定校验、启停、权限分轨（provider 队列范围）；
  · 路由：默认队列 / 容量与技能候选人排序 / 超容量与无候选 fallback 队列；
  · 任务：开单幂等、11 态迁移（认领/开工/释放/转派）、SLA 暂停恢复/结算/逾期、
    open/close 事件、队列工作台 SLA 风险排序、批量同队列约束；
  · 指标：backlog / SLA 达成 / 逾期 / 处理时长 / 无人工干预 / 返工 / 原因分布；
  · 契约校验：expense_claim shared_service profile 与 YAML/DB 一致。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import datetime, timedelta

import pytest

pytestmark = pytest.mark.unit

from meta.services import shared_service_catalog_service as catalog_svc
from meta.services import shared_service_metrics_service as metrics_svc
from meta.services import shared_service_permission_service as perm_svc
from meta.services import shared_service_routing_service as routing_svc
from meta.services import shared_service_sla_service as sla_svc
from meta.services import shared_service_task_service as task_svc
from meta.services.shared_service_adapter import validate_shared_service_profile
from meta.services.shared_service_common import SharedServiceError
from meta.tests.shared.ssc_test_env import build_env, create_default_queue

SLA_POLICY = {
    'SLA': {
        'first_response_minutes': 60,
        'first_response_warn_minutes': 10,
        'resolution_minutes': 120,
        'resolution_warn_minutes': 20,
    },
    'OLA': {'resolution_minutes': 90},
}


@pytest.fixture()
def env(tmp_path):
    adapter, db_path = build_env(tmp_path)
    yield adapter
    adapter.disconnect()


def _parse_dt(text):
    return datetime.strptime(str(text)[:19], '%Y-%m-%d %H:%M:%S')


def _create_document_catalog(ds, queue_id, *, code='DOC_SERVICE', sla_policy=None):
    item = catalog_svc.create_catalog_item(ds, {
        'code': code, 'name': '单据审核服务',
        'request_mode': 'business_document', 'request_kind': 'service',
        'source_object_type': 'expense_claim',
        'default_queue_id': queue_id,
        'sla_policy': sla_policy or SLA_POLICY,
        'description': '测试目录项',
    })
    ds.commit()
    return item


# ── 迁移与种子 ──────────────────────────────────────────────────────────────
def test_migration_schema_backfill_and_seeds(env, tmp_path):
    # 新表 + 索引
    row = env.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='assignment_groups'"
    ).fetchone()
    assert row is not None
    # 旧目录项回填默认值
    legacy = env.execute(
        "SELECT request_mode, request_kind FROM service_catalog_items WHERE code='LEGACY_CAT'"
    ).fetchone()
    assert legacy[0] == 'service_request' and legacy[1] == 'service'
    # service_requests 扩展列
    req_cols = [r[1] for r in env.execute('PRAGMA table_info(service_requests)').fetchall()]
    assert 'related_source_type' in req_cols and 'related_source_id' in req_cols
    # tasks 重建保留旧数据 + queue_id + service_review
    tasks_sql = env.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks'"
    ).fetchone()[0]
    assert 'queue_id' in tasks_sql and "'service_review'" in tasks_sql
    legacy_task = env.execute(
        "SELECT id, task_kind, queue_id FROM tasks WHERE id='legacy-task-1'"
    ).fetchone()
    assert legacy_task == ('legacy-task-1', 'APPROVAL', None)
    env.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, task_kind) "
        "VALUES ('t-sr', '审核', 'review', 'pending', 'human', 'service_review')")
    env.commit()
    # SLA / 事件泛化 + 旧工单主体回填
    milestone = env.execute(
        "SELECT subject_type, subject_id, agreement_level FROM sla_milestones "
        "WHERE work_order_id = 1").fetchone()
    assert milestone == ('work_order', '1', 'SLA')
    event = env.execute(
        "SELECT subject_type, subject_id, idempotency_key FROM service_events "
        "WHERE work_order_id = 1").fetchone()
    assert event[0] == 'work_order' and event[1] == '1'
    # 种子：枚举 / 权限 / 默认目录项
    enum_codes = {r[0] for r in env.execute(
        "SELECT id FROM enum_types WHERE id IN "
        "('service_catalog_request_mode','service_catalog_request_kind',"
        "'sla_agreement_level','assignment_assign_policy')").fetchall()}
    assert len(enum_codes) == 4
    task_kind_vals = {r[0] for r in env.execute(
        "SELECT code FROM enum_values WHERE enum_type_id='task_kind'").fetchall()}
    assert 'service_review' in task_kind_vals
    perms = {r[0] for r in env.execute(
        "SELECT code FROM permissions WHERE code LIKE 'shared_service_%'").fetchall()}
    assert {'shared_service_catalog:read', 'shared_service_queue:manage',
            'shared_service_task:claim'} <= perms
    seeded = catalog_svc.get_catalog_item_by_code(env, 'EXPENSE_AUDIT')
    assert seeded and seeded['request_mode'] == 'business_document'
    assert seeded['sla_policy']
    # 迁移幂等
    from meta.migrations import v614__shared_service_center_phase0 as v614
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_SQLITE:
        assert v614.migrate(env.db_path if hasattr(env, 'db_path') else str(
            tmp_path / 'ssc_env.db')) is True
    else:
        assert v614.migrate_conn(env) is True


# ── 目录 / 队列配置与校验 ───────────────────────────────────────────────────
def test_catalog_and_queue_config_validation(env):
    queue = create_default_queue(env, code='Q_EXP', assign_policy='capacity_skill',
                                 capacity=2, required_skills=['AP', 'TAX'])
    assert queue['code'] == 'Q_EXP' and queue['required_skills']
    with pytest.raises(SharedServiceError) as exc:
        create_default_queue(env, code='Q_EXP')
    assert exc.value.code == 'ssc_duplicate_code'

    # business_document 必须绑定 source_object_type/default_queue_id/sla_policy
    with pytest.raises(SharedServiceError) as exc:
        catalog_svc.create_catalog_item(env, {
            'code': 'BAD_DOC', 'name': '缺绑定', 'request_mode': 'business_document',
            'source_object_type': 'expense_claim',
        })
    assert exc.value.code == 'ssc_validation_error'

    doc_item = catalog_svc.create_catalog_item(env, {
        'code': 'DOC_ITEM', 'name': '单据目录项',
        'request_mode': 'business_document', 'request_kind': 'service',
        'source_object_type': 'expense_claim', 'default_queue_id': queue['id'],
        'sla_policy': SLA_POLICY,
    })
    assert doc_item['status'] == 'draft'
    active = catalog_svc.activate_catalog_item(env, doc_item['id'])
    assert active['status'] == 'active'
    inactive = catalog_svc.deactivate_catalog_item(env, doc_item['id'])
    assert inactive['status'] == 'inactive'

    inquiry = catalog_svc.create_catalog_item(env, {
        'code': 'INQ_ITEM', 'name': '问询目录项',
        'request_mode': 'service_request', 'request_kind': 'inquiry',
        'related_snapshot_fields': ['claim_no', 'status'],
    })
    assert inquiry['request_kind'] == 'inquiry'
    listed = catalog_svc.list_catalog_items(env, request_mode='service_request',
                                            request_kind='inquiry')
    assert [row['code'] for row in listed] == ['INQ_ITEM']
    # 绑定费控目录项后 profile 契约校验通过
    seeded = catalog_svc.get_catalog_item_by_code(env, 'EXPENSE_AUDIT')
    catalog_svc.update_catalog_item(env, seeded['id'], {'default_queue_id': queue['id']})
    assert validate_shared_service_profile('expense_claim', env) == []


def test_permission_dual_track_and_queue_scope(env):
    q9 = create_default_queue(env, code='Q_ORG9', provider_org_id=9)
    q8 = create_default_queue(env, code='Q_ORG8', provider_org_id=8)
    with pytest.raises(SharedServiceError) as exc:
        perm_svc.provider_queue_ids(env, granted_permissions=[],
                                    provider_org_ids=[9])
    assert exc.value.code == 'ssc_permission_denied'
    visible = perm_svc.provider_queue_ids(
        env, granted_permissions=['shared_service_task:read'],
        provider_org_ids=[9])
    assert visible == [q9['id']]
    assert q8['id'] not in visible
    # 无组织范围不放开全租户
    assert perm_svc.provider_queue_ids(
        env, granted_permissions=['shared_service_task:read'],
        provider_org_ids=None) == []
    # 显式管理员才放开
    assert sorted(perm_svc.provider_queue_ids(env, is_admin=True)) == sorted(
        [q9['id'], q8['id']])
    # 通用权限不替代域动作权限
    item = _create_document_catalog(env, q9['id'], code='DOC_PERM')
    opened = task_svc.open_work(
        env, source_type='service_request', source_id=1, catalog_item=item,
        requester_org_id=9, title='权限测试')
    task = opened['task']
    with pytest.raises(SharedServiceError) as exc:
        perm_svc.assert_can_act_on_task(
            env, task, granted_permissions=['shared_service_task:claim'],
            provider_org_ids=[9], required_generic='shared_service_task:claim',
            domain_permission='expense_claim:audit')
    assert exc.value.code == 'ssc_domain_permission_denied'
    assert perm_svc.assert_can_act_on_task(
        env, task, granted_permissions=['shared_service_task:claim',
                                        'expense_claim:audit'],
        provider_org_ids=[9], required_generic='shared_service_task:claim',
        domain_permission='expense_claim:audit') is True
    with pytest.raises(SharedServiceError) as exc:
        perm_svc.assert_can_act_on_task(
            env, task, granted_permissions=['shared_service_task:claim'],
            provider_org_ids=[8], required_generic='shared_service_task:claim')
    assert exc.value.code == 'ssc_out_of_scope'
    # requester 侧按 org 维度可见
    assert perm_svc.task_visibility(
        env, task, requester_org_ids=[9],
        granted_permissions=['shared_service_task:read']) is True
    assert perm_svc.task_visibility(
        env, task, requester_org_ids=[8],
        granted_permissions=['shared_service_task:read']) is False
    # 自审：有通用权限但无权看源单 → 不暴露源单投影
    hidden = perm_svc.related_source_projection(
        env, source_type='expense_claim', source_id=777,
        granted_permissions=['shared_service_task:read'])
    assert hidden['visible'] is False
    assert hidden['hidden_reason'] == 'no_source_read_permission'


# ── 路由与候选人 ────────────────────────────────────────────────────────────
def test_routing_rank_capacity_and_fallback(env):
    primary = create_default_queue(
        env, code='Q_PRIMARY', assign_policy='capacity_skill', capacity=1,
        max_open_per_assignee=1, required_skills=['AP'])
    fallback = create_default_queue(
        env, code='Q_FALLBACK', assign_policy='claim')
    item = _create_document_catalog(env, primary['id'], code='DOC_ROUTE')
    candidates = [
        {'assignee': 'E2', 'skills': ['AP'], 'available': True},
        {'assignee': 'E1', 'skills': ['AP'], 'available': True},
        {'assignee': 'E3', 'skills': ['AR'], 'available': True},
    ]
    routed = routing_svc.route(
        env, catalog_item=item, requester_org_id=9,
        explicit_candidates=candidates)
    assert routed['queue_id'] == primary['id']
    assert routed['route_source'] == 'default_queue'
    ranked_ids = [row['assignee'] for row in routed['candidates']]
    assert ranked_ids[:2] == ['E1', 'E2']  # 同分按 assignee 升序，技能不匹配 E3 被过滤
    assert all(row['skill_match'] for row in routed['candidates'])
    # 占满容量：第一单成功，第二单降级 fallback 队列
    first = task_svc.open_work(
        env, source_type='expense_claim', source_id=801, catalog_item=item,
        provider_org_id=9, explicit_candidates=candidates)
    assert first['task']['queue_id'] == primary['id']
    second = task_svc.open_work(
        env, source_type='expense_claim', source_id=802, catalog_item=item,
        provider_org_id=9, explicit_candidates=candidates)
    assert second['task']['queue_id'] == fallback['id']
    assert second['route']['fallback_reason'] == 'queue_over_capacity'

    # 无候选（技能不匹配）按 fallback 队列
    skill_q = create_default_queue(
        env, code='Q_SKILL', assign_policy='skill_based', required_skills=['TAX'])
    item2 = _create_document_catalog(env, skill_q['id'], code='DOC_ROUTE2')
    no_skill = task_svc.open_work(
        env, source_type='expense_claim', source_id=803, catalog_item=item2,
        provider_org_id=9, explicit_candidates=[{'assignee': 'E9', 'skills': ['AR']}])
    assert no_skill['task']['queue_id'] == fallback['id']
    assert no_skill['route']['fallback_reason'] == 'no_candidate'
    # 路径来源
    explicit = routing_svc.route(env, catalog_item=item2, queue_id=fallback['id'],
                                 requester_org_id=9)
    assert explicit['route_source'] == 'explicit'
    decision = routing_svc.route(
        env, catalog_item=item2, requester_org_id=9,
        route_decision_table='SSC_ROUTE_TEST_TABLE')
    assert decision['queue_id'] in (skill_q['id'], fallback['id'])


# ── 任务全生命周期 + SLA ─────────────────────────────────────────────────────
def test_task_lifecycle_sla_pause_overdue_and_metrics(env):
    queue = create_default_queue(env, code='Q_LIFE', provider_org_id=9)
    item = _create_document_catalog(env, queue['id'], code='DOC_LIFE')
    opened = task_svc.open_work(
        env, source_type='expense_claim', source_id=901, catalog_item=item,
        requester_org_id=9, title='生命周期测试', cycle_no=1, amount=1234.5,
        inputs={'claim_no': 'EXP-901'})
    assert opened['created'] is True
    task = opened['task']
    assert task['status'] == 'ready' and task['type'] == 'review'
    assert task['task_kind'] == 'service_review'
    assert task['queue_id'] == queue['id'] and task['app_id'] == 'ssc'
    task_id = task['id']
    # 开单幂等（同源单周期返回既有任务）
    again = task_svc.open_work(
        env, source_type='expense_claim', source_id=901, catalog_item=item,
        requester_org_id=9, cycle_no=1)
    assert again['created'] is False and again['task_id'] == task_id
    # SLA/OLA 里程碑（subject_type='task'）
    milestones = task_svc.get_task_milestones(env, task_id)
    pairs = {(m['agreement_level'], m['milestone_type']): m for m in milestones}
    assert ('SLA', 'first_response') in pairs
    assert ('SLA', 'resolution') in pairs
    assert ('OLA', 'resolution') in pairs
    assert all(m['subject_type'] == 'task' and m['state'] == 'Running'
               for m in milestones)
    # open 事件幂等
    open_event = env.execute(
        "SELECT * FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='open'", (str(task_id),)).fetchone()
    assert open_event is not None
    # 认领 / 开工 / 错单拒绝
    with pytest.raises(SharedServiceError) as exc:
        task_svc.claim_task(env, task_id, 'E1', allowed_queue_ids=[])
    assert exc.value.code == 'ssc_queue_forbidden'
    claimed = task_svc.claim_task(env, task_id, 'E1',
                                  allowed_queue_ids=[queue['id']])
    assert claimed['status'] == 'claimed' and claimed['executor_assignee'] == 'E1'
    with pytest.raises(SharedServiceError) as exc:
        task_svc.claim_task(env, task_id, 'E2')
    assert exc.value.code == 'ssc_task_not_claimable'
    started = task_svc.start_task(env, task_id)
    assert started['status'] == 'in_progress'

    # SLA 暂停 30 分钟并顺延 due_at
    base = _parse_dt(milestones[0]['started_at'])
    sla_svc.pause_milestones(
        env, subject_type='task', subject_id=task_id,
        occurred_at=base + timedelta(minutes=10))
    paused_rows = [m for m in task_svc.get_task_milestones(env, task_id)]
    assert all(m['state'] == 'Paused' for m in paused_rows)
    sla_svc.resume_milestones(
        env, subject_type='task', subject_id=task_id,
        occurred_at=base + timedelta(minutes=40))
    resumed_rows = {m['id']: m for m in task_svc.get_task_milestones(env, task_id)}
    for old in milestones:
        row = resumed_rows[old['id']]
        assert row['state'] == 'Running'
        assert int(row['paused_total_minutes']) == 30
        expected_due = _parse_dt(old['due_at']) + timedelta(minutes=30)
        assert _parse_dt(row['due_at']) == expected_due

    # 关单：first_response 在 +100min 已逾期（due 顺延后 +90），resolution/OLA 未逾期
    closed = task_svc.close_work(
        env, source_type='expense_claim', source_id=901, outcome='approved',
        outcome_reason_code='approved', manual_intervention=False,
        occurred_at=base + timedelta(minutes=100), actor='auditor')
    assert closed['closed'] is True
    done_task = closed['task']
    assert done_task['status'] == 'done' and done_task['finished_at']
    by_key = {(m['agreement_level'], m['milestone_type']): m
              for m in closed['milestones']}
    assert by_key[('SLA', 'first_response')]['state'] == 'Breached'
    assert by_key[('SLA', 'resolution')]['state'] == 'Met'
    assert by_key[('OLA', 'resolution')]['state'] == 'Met'
    close_event = env.execute(
        "SELECT outcome_reason_code, manual_intervention, touchless, idempotency_key "
        "FROM service_events WHERE subject_type='task' AND subject_id=? "
        "AND event_type='close'", (str(task_id),)).fetchone()
    assert close_event[0] == 'approved'
    assert int(close_event[1]) == 0 and int(close_event[2]) == 1
    assert close_event[3] == 'ssc:close:%s' % task_id
    repeat = task_svc.close_work(
        env, source_type='expense_claim', source_id=901, outcome='approved')
    assert repeat['closed'] is False and repeat['already_closed'] is True

    # 指标即时聚合（同一事实）
    snapshot = metrics_svc.metrics(env, provider_org_id=9,
                                   catalog_item_id=item['id'])
    assert snapshot['backlog_count'] == 0
    assert snapshot['sla_attainment']['by_level']['SLA']['met'] == 1
    assert snapshot['sla_attainment']['by_level']['OLA']['met'] == 1
    assert snapshot['overdue_rate'] is not None and snapshot['overdue_rate'] > 0
    assert snapshot['processing_duration']['count'] == 1
    assert snapshot['touchless_rate'] == 1.0
    assert snapshot['reject_reason_distribution'].get('approved') == 1
    assert snapshot['sla_attainment']['total'] == 3
    assert snapshot['sla_attainment']['met'] == 2
    assert snapshot['sla_attainment']['rate'] == round(2 / 3, 4)
    assert snapshot['sla_attainment']['by_level']['SLA']['total'] == 2
    assert snapshot['sla_attainment']['by_level']['SLA']['met'] == 1
    assert snapshot['rework_rate'] == 0.0
    snapshot2 = metrics_svc.metrics(env, provider_org_id=9,
                                    catalog_item_id=item['id'])
    assert snapshot2['sla_attainment'] == snapshot['sla_attainment']
    assert snapshot2['overdue_rate'] == snapshot['overdue_rate']

    # 第二周期：返工 + 逾期扫描升级 + 提优先级（不改任务状态）
    cycle2 = task_svc.open_work(
        env, source_type='expense_claim', source_id=901, catalog_item=item,
        requester_org_id=9, cycle_no=2, amount=1000)
    task2_id = cycle2['task_id']
    assert task2_id != task_id and cycle2['task']['status'] == 'ready'
    overdue = sla_svc.scan_overdue(env, now=base + timedelta(minutes=300),
                                   subject_type='task')
    assert overdue and all(row['subject_type'] == 'task' for row in overdue)
    escalations = env.execute(
        "SELECT COUNT(*) FROM service_events WHERE subject_type='task' "
        "AND subject_id=? AND event_type='escalate'", (str(task2_id),)).fetchone()[0]
    assert escalations >= 1
    assert task_svc.get_task(env, task2_id)['status'] == 'ready'
    # 手动升级：只提优先级
    escalated = task_svc.escalate_task(env, task2_id, reason='加急')
    assert escalated['priority'] == 'P0'
    assert escalated['status'] == 'ready'
    # 返工率 & 积压
    metrics2 = metrics_svc.metrics(env, provider_org_id=9, catalog_item_id=item['id'])
    assert metrics2['backlog_count'] == 1
    assert metrics2['rework_rate'] == 0.0  # 仅完成口径：第二周期未结不计
    task_svc.close_work(
        env, source_type='expense_claim', source_id=901, task_id=task2_id,
        outcome='reworked', outcome_reason_code='rework',
        manual_intervention=False, occurred_at=base + timedelta(minutes=400))
    metrics3 = metrics_svc.metrics(env, provider_org_id=9, catalog_item_id=item['id'])
    assert metrics3['backlog_count'] == 0
    assert metrics3['rework_rate'] == round(1 / 2, 4)
    assert metrics3['touchless_rate'] == 1.0


# ── 工作台排序 / 批量 / 转派释放 ─────────────────────────────────────────────
def test_workbench_sort_dispatch_release_transfer_batch(env):
    queue = create_default_queue(
        env, code='Q_BENCH', assign_policy='capacity_skill', capacity=5,
        max_open_per_assignee=2, required_skills=['AP'])
    item = _create_document_catalog(env, queue['id'], code='DOC_BENCH')
    pool = [{'assignee': 'E1', 'skills': ['AP'], 'available': True}]
    fast = task_svc.open_work(
        env, source_type='expense_claim', source_id=701, catalog_item=item,
        requester_org_id=9, priority='low',
        explicit_candidates=pool,
        sla_policy={'SLA': {'resolution_minutes': 30}})
    slow = task_svc.open_work(
        env, source_type='expense_claim', source_id=702, catalog_item=item,
        requester_org_id=9, priority='urgent',
        explicit_candidates=pool,
        sla_policy={'SLA': {'resolution_minutes': 240}})
    ordered = task_svc.list_queue_tasks(env, queue['id'])
    assert [row['id'] for row in ordered] == [
        fast['task']['id'], slow['task']['id']]
    # 推送派工：按技能+在办排序取首位，写入 assignee（不自动认领）
    dispatched = task_svc.dispatch_queue(
        env, queue['id'], fast['task']['id'],
        explicit_candidates=[
            {'assignee': 'E3', 'skills': ['AP'], 'available': True, 'open_count': 2},
            {'assignee': 'E2', 'skills': ['AP'], 'available': True, 'open_count': 0},
            {'assignee': 'E1', 'skills': ['AR'], 'available': True, 'open_count': 0},
        ])
    assert dispatched['dispatched'] is True
    assert dispatched['candidate']['assignee'] == 'E2'
    assert dispatched['task']['status'] == 'ready'
    assert dispatched['task']['executor_assignee'] == 'E2'
    # 被指派任务只能由被指派人认领
    with pytest.raises(SharedServiceError) as exc:
        task_svc.claim_task(env, fast['task']['id'], 'E3')
    assert exc.value.code == 'ssc_task_assigned_to_other'
    # 自动认领（显式配置）+ 释放 + 转派
    auto = task_svc.dispatch_queue(
        env, queue['id'], slow['task']['id'], auto_claim=True,
        explicit_candidates=[{'assignee': 'E5', 'skills': ['AP'],
                              'available': True, 'open_count': 0}])
    assert auto['auto_claimed'] is True
    assert auto['task']['status'] == 'claimed'
    released = task_svc.release_task(env, slow['task']['id'], reason='请假')
    assert released['status'] == 'ready' and released['executor_assignee'] is None
    transferred = task_svc.transfer_task(env, slow['task']['id'], 'E6', reason='换人')
    assert transferred['executor_assignee'] == 'E6'
    # 批量处理：同队列成功，跨队列拒绝
    def _tag(ds, task_id):
        return task_svc.get_task(ds, task_id)['status']
    batch = task_svc.batch_process(
        env, [fast['task']['id'], slow['task']['id']], _tag,
        allowed_queue_ids=[queue['id']])
    assert len(batch['processed']) == 2 and not batch['failed']
    other_queue = create_default_queue(env, code='Q_OTHER')
    other_item = _create_document_catalog(env, other_queue['id'], code='DOC_OTHER')
    other = task_svc.open_work(
        env, source_type='expense_claim', source_id=703, catalog_item=other_item,
        requester_org_id=9, explicit_candidates=pool)
    with pytest.raises(SharedServiceError) as exc:
        task_svc.batch_process(
            env, [fast['task']['id'], other['task']['id']], _tag)
    assert exc.value.code == 'ssc_batch_cross_queue'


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
