# -*- coding: utf-8 -*-
"""SSC 通用任务服务：开单 / 认领 / 开工 / 转派 / 推送 / 关单 / 队列工作台。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.4 / §8.5
口径:
  · 复用 `tasks` 既有 11 态与迁移动作（TransitionService 校验，不新增任务状态机）；
  · `origin_key` 幂等：同一源单周期重复开单返回既有任务；
  · 创建即写 SLA 里程碑（subject_type='task'）与 service_event(open)，open/close 均经
    shared_service_sla_service；
  · 关单只更新任务与里程碑，不改域单据状态（域状态由域 Service 迁移）；
  · 队列工作台默认按「SLA 风险（最早活跃 due_at）→ 优先级 → 创建时间」排序。
"""
from __future__ import annotations

import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from meta.core.coercion import now_str
from meta.core.domain_repo import (
    audit,
    dumps_json,
    fetch_all,
    fetch_one,
    insert_row,
    parse_json,
    table_exists,
    update_row,
)
from meta.core.transition_service import TransitionConflict, TransitionService

from meta.services import shared_service_sla_service as sla
from meta.services.shared_service_catalog_service import (
    get_catalog_item,
    get_catalog_item_by_code,
    get_queue,
)
from meta.services.shared_service_common import (
    EVENT_TABLE,
    MILESTONE_TABLE,
    TASK_ACTIVE_STATUSES,
    TASK_TABLE,
    TASK_TERMINAL_STATUSES,
    SharedServiceError,
    fail,
    parse_json_value,
    parse_skills,
)
from meta.services.shared_service_routing_service import rank_candidates, route

TERMINAL_PLACEHOLDERS = ', '.join('?' for _ in TASK_TERMINAL_STATUSES)

#: 当前状态 → (迁移动作, 下一状态)
DONE_TRANSITIONS: Dict[str, Tuple[str, str]] = {
    'ready': ('task_ready_to_done', 'done'),
    'claimed': ('task_claimed_to_done', 'done'),
    'in_progress': ('task_in_progress_to_done', 'done'),
    'waiting_approval': ('task_waiting_approval_to_done', 'done'),
}

PRIORITY_RANK_SQL = """
CASE UPPER(COALESCE(priority, 'P2'))
  WHEN 'P0' THEN 0 WHEN 'URGENT' THEN 0
  WHEN 'P1' THEN 1 WHEN 'HIGH' THEN 1
  WHEN 'P2' THEN 2 WHEN 'MEDIUM' THEN 2
  WHEN 'P3' THEN 3 WHEN 'LOW' THEN 3
  WHEN 'P4' THEN 4
  ELSE 5
END
"""


# ── 读取与基础设施 ───────────────────────────────────────────────────────────
def _ensure_ssc_tables(ds) -> None:
    for table in (TASK_TABLE, MILESTONE_TABLE, EVENT_TABLE):
        if not table_exists(ds, table):
            fail('ssc_schema_missing', '缺少 %s 表（请先执行 v614 迁移）' % table, 500)


def _transition_task(ds, task_id: str, action: str, from_status: str,
                     actor: Any = None, extra_sets: Optional[Dict[str, Any]] = None,
                     reason: str = '') -> Dict[str, Any]:
    service = TransitionService(ds, 'task', TASK_TABLE)
    sets = dict(extra_sets or {})
    sets.setdefault('updated_at', now_str())
    try:
        result = service.apply(action, task_id, from_state=from_status,
                               extra_sets=sets, reason_code=reason or None)
    except TransitionConflict as exc:
        fail('ssc_invalid_task_transition', str(exc), 409)
    to_status = result.get('to_state') if isinstance(result, dict) else None
    _record_task_event_safe(
        ds, task_id, from_status=from_status, to_status=to_status,
        actor=actor, reason=reason or action)
    return result


def _record_task_event_safe(ds, task_id: str, *, from_status: str = '',
                            to_status: str = '', actor: Any = None,
                            reason: str = '', event_type: str = 'status_changed',
                            payload: Any = None) -> None:
    if not table_exists(ds, 'task_events'):
        return
    try:
        from meta.core.task_event_schema import record_task_event
        record_task_event(
            ds, task_id=str(task_id), event_type=event_type,
            from_status=from_status or '', to_status=to_status or '',
            actor=str(actor) if actor not in (None, '') else 'ssc',
            actor_kind='human', reason=reason or '', payload=payload,
            doc_ref='', line_refs=None, occurred_at=now_str())
    except Exception:  # noqa: BLE001 - 事件账非关键路径
        pass


def get_task(ds, task_id: Any) -> Dict[str, Any]:
    _ensure_ssc_tables(ds)
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TASK_TABLE,
                    (str(task_id),), TASK_TABLE)
    if not row:
        fail('ssc_task_not_found', '任务不存在: %s' % task_id, 404)
    return row


def find_active_task_for_source(ds, source_type: str, source_id: Any,
                                task_kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if not table_exists(ds, TASK_TABLE):
        return None
    sql = ('SELECT * FROM %s WHERE doc_ref_type = ? AND doc_ref_id = ? '
           'AND origin_key LIKE ? AND status NOT IN (%s)'
           % (TASK_TABLE, TERMINAL_PLACEHOLDERS))
    params: List[Any] = [str(source_type), str(source_id), 'ssc:%']
    params.extend(TASK_TERMINAL_STATUSES)
    if task_kind:
        sql += ' AND task_kind = ?'
        params.append(task_kind)
    sql += ' ORDER BY created_at DESC LIMIT 1'
    return fetch_one(ds, sql, tuple(params), TASK_TABLE)


def find_latest_task_for_source(ds, source_type: str, source_id: Any,
                                task_kind: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if not table_exists(ds, TASK_TABLE):
        return None
    sql = ('SELECT * FROM %s WHERE doc_ref_type = ? AND doc_ref_id = ? '
           'AND origin_key LIKE ?' % TASK_TABLE)
    params: List[Any] = [str(source_type), str(source_id), 'ssc:%']
    if task_kind:
        sql += ' AND task_kind = ?'
        params.append(task_kind)
    sql += ' ORDER BY created_at DESC LIMIT 1'
    return fetch_one(ds, sql, tuple(params), TASK_TABLE)


def count_source_tasks(ds, source_type: str, source_id: Any,
                       task_kind: Optional[str] = None) -> int:
    if not table_exists(ds, TASK_TABLE):
        return 0
    sql = ('SELECT COUNT(*) AS cnt FROM %s WHERE doc_ref_type = ? '
           'AND doc_ref_id = ? AND origin_key LIKE ?' % TASK_TABLE)
    params: List[Any] = [str(source_type), str(source_id), 'ssc:%']
    if task_kind:
        sql += ' AND task_kind = ?'
        params.append(task_kind)
    row = fetch_one(ds, sql, tuple(params), TASK_TABLE)
    return int((row or {}).get('cnt') or 0)


def get_task_milestones(ds, task_id: Any) -> List[Dict[str, Any]]:
    if not table_exists(ds, MILESTONE_TABLE):
        return []
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE subject_type = ? AND subject_id = ? '
        'ORDER BY id ASC' % MILESTONE_TABLE,
        ('task', str(task_id)), MILESTONE_TABLE)


# ── 开单 ────────────────────────────────────────────────────────────────────
def open_work(ds, *, source_type: str, source_id: Any,
              catalog_item: Any = None, catalog_item_id: Any = None,
              catalog_item_code: Optional[str] = None,
              requester_org_id: Optional[int] = None,
              provider_org_id: Optional[int] = None,
              title: Optional[str] = None,
              cycle_no: int = 1,
              task_kind: str = 'service_review',
              priority: Optional[str] = None,
              amount: Any = None,
              risk_tags: Optional[List[str]] = None,
              inputs: Optional[Dict[str, Any]] = None,
              queue_id: Any = None,
              sla_policy: Any = None,
              explicit_candidates: Optional[List[Dict[str, Any]]] = None,
              route_decision_table: Optional[str] = None,
              actor: Any = None,
              origin_key: Optional[str] = None) -> Dict[str, Any]:
    """为源单开共享服务任务（幂等；创建任务 + SLA 里程碑 + open 事件）。"""
    _ensure_ssc_tables(ds)
    if not source_type or source_id in (None, ''):
        fail('ssc_source_required', '开单必须提供 source_type / source_id')
    cycle = max(1, int(cycle_no or 1))
    key = origin_key or 'ssc:%s:%s:%s:%s' % (source_type, source_id, cycle, task_kind)
    existing = fetch_one(ds, 'SELECT * FROM %s WHERE origin_key = ?' % TASK_TABLE,
                         (key,), TASK_TABLE)
    if existing:
        return {
            'task': existing,
            'task_id': existing['id'],
            'milestones': get_task_milestones(ds, existing['id']),
            'created': False,
            'cycle_no': cycle,
        }
    item = catalog_item
    if not isinstance(item, dict):
        if catalog_item_id not in (None, ''):
            item = get_catalog_item(ds, catalog_item_id)
        elif catalog_item_code:
            item = get_catalog_item_by_code(ds, catalog_item_code)
            if not item:
                fail('ssc_catalog_item_not_found',
                     '目录项不存在: %s' % catalog_item_code, 404)
        else:
            fail('ssc_catalog_required', '开单必须提供目录项')
    routed = route(
        ds, catalog_item=item, queue_id=queue_id,
        requester_org_id=requester_org_id, provider_org_id=provider_org_id,
        priority=priority, amount=amount, risk_tags=risk_tags,
        route_decision_table=route_decision_table,
        explicit_candidates=explicit_candidates)
    queue = routed['queue']
    resolved_sla = sla_policy if sla_policy not in (None, {}, '') else routed.get('sla_policy')
    now = now_str()
    task_id = uuid.uuid4().hex
    task_title = title or '%s %s#%s' % (
        item.get('name') or item.get('code') or '服务请求', source_type, source_id)
    task_inputs = dict(inputs or {})
    task_inputs.setdefault('cycle_no', cycle)
    task_inputs.setdefault('source_type', source_type)
    task_inputs.setdefault('source_id', source_id)
    task_inputs.setdefault('requester_org_id', requester_org_id)
    task_inputs.setdefault('provider_org_id', routed.get('provider_org_id'))
    task_meta = {
        'route_source': routed.get('route_source'),
        'fallback_reason': routed.get('fallback_reason'),
        'catalog_item_id': item.get('id'),
        'catalog_item_code': item.get('code'),
        'requester_org_id': requester_org_id,
        'provider_org_id': routed.get('provider_org_id'),
        'amount': amount,
        'risk_tags': risk_tags or [],
        'cycle_no': cycle,
        'source_type': source_type,
        'source_id': source_id,
    }
    row = {
        'id': task_id,
        'title': str(task_title)[:200],
        'type': 'review',
        'status': 'pending',
        'priority': routed['priority'],
        'app_id': 'ssc',
        'executor_type': 'human',
        'executor_candidates': dumps_json(routed.get('candidates') or []),
        'assign_policy': queue.get('assign_policy') or 'claim',
        'claim_timeout_seconds': int(queue.get('claim_timeout_seconds') or 300),
        'queue_id': queue['id'],
        'task_kind': task_kind,
        'origin_key': key,
        'doc_ref': str(source_id),
        'doc_ref_type': str(source_type),
        'doc_ref_id': str(source_id),
        'inputs': dumps_json(task_inputs),
        'attempt': 1,
        'created_by': str(actor) if actor not in (None, '') else 'ssc',
        'created_at': now,
        'updated_at': now,
        'meta': dumps_json(task_meta),
    }
    insert_row(ds, TASK_TABLE, row)
    _transition_task(ds, task_id, 'task_pending_to_ready', 'pending',
                     actor=actor, reason='ssc_open')
    task = get_task(ds, task_id)
    milestones = sla.open_milestones(
        ds, task_id=task_id, sla_policy=resolved_sla, started_at=now,
        task_meta={'project_id': task_inputs.get('project_id')}, actor=actor)
    sla.write_event(
        ds, subject_type='task', subject_id=str(task_id),
        event_type='open', occurred_at=now, actor=actor,
        payload={
            'source_type': source_type,
            'source_id': source_id,
            'catalog_item_code': item.get('code'),
            'queue_id': queue['id'],
            'queue_code': queue.get('code'),
            'cycle_no': cycle,
            'origin_key': key,
        },
        idempotency_key='ssc:open:%s' % key)
    audit(ds, 'task', task_id, 'create', after=task, actor=actor)
    return {
        'task': task,
        'task_id': task_id,
        'milestones': milestones,
        'created': True,
        'cycle_no': cycle,
        'route': {
            'queue_id': queue['id'],
            'queue_code': queue.get('code'),
            'provider_org_id': routed.get('provider_org_id'),
            'route_source': routed.get('route_source'),
            'fallback_reason': routed.get('fallback_reason'),
            'candidates': routed.get('candidates') or [],
            'priority': routed['priority'],
        },
    }


# ── 拉式/推式派工 ────────────────────────────────────────────────────────────
def claim_task(ds, task_id: Any, assignee: Any, actor: Any = None,
               allowed_queue_ids: Optional[Iterable[Any]] = None,
               auto_start: bool = False) -> Dict[str, Any]:
    task = get_task(ds, task_id)
    if allowed_queue_ids is not None:
        allowed = {int(item) for item in allowed_queue_ids}
        if task.get('queue_id') is None or int(task['queue_id']) not in allowed:
            fail('ssc_queue_forbidden', '无权认领该队列任务', 403)
    if task['status'] != 'ready':
        fail('ssc_task_not_claimable',
             '任务当前状态不可认领: %s' % task['status'], 409)
    current_assignee = str(task.get('executor_assignee') or '').strip()
    claimant = str(assignee or actor or '').strip()
    if not claimant:
        fail('ssc_validation_error', '认领必须提供 assignee')
    if current_assignee and current_assignee != claimant:
        fail('ssc_task_assigned_to_other',
             '任务已指派给 %s，不能由 %s 认领' % (current_assignee, claimant), 409)
    _transition_task(
        ds, str(task_id), 'task_ready_to_claimed', 'ready', actor=actor,
        extra_sets={'executor_assignee': claimant}, reason='ssc_claim')
    sla.write_event(
        ds, subject_type='task', subject_id=str(task_id),
        event_type='accept', actor=actor, payload={'assignee': claimant},
        idempotency_key='ssc:accept:%s:%s' % (task_id, claimant))
    if auto_start:
        return start_task(ds, task_id, actor=actor or claimant)
    return get_task(ds, task_id)


def start_task(ds, task_id: Any, actor: Any = None) -> Dict[str, Any]:
    task = get_task(ds, task_id)
    if task['status'] != 'claimed':
        fail('ssc_task_not_startable',
             '任务当前状态不可开工: %s' % task['status'], 409)
    now = now_str()
    _transition_task(
        ds, str(task_id), 'task_claimed_to_in_progress', 'claimed',
        actor=actor, extra_sets={'started_at': now}, reason='ssc_start')
    sla.write_event(
        ds, subject_type='task', subject_id=str(task_id),
        event_type='start', occurred_at=now, actor=actor,
        payload={'assignee': task.get('executor_assignee')},
        idempotency_key='ssc:start:%s' % task_id)
    return get_task(ds, task_id)


def release_task(ds, task_id: Any, actor: Any = None,
                 reason: str = '') -> Dict[str, Any]:
    task = get_task(ds, task_id)
    if task['status'] != 'claimed':
        fail('ssc_task_not_releasable',
             '只有已认领任务可释放: %s' % task['status'], 409)
    _transition_task(
        ds, str(task_id), 'task_claimed_to_ready', 'claimed',
        actor=actor, extra_sets={'executor_assignee': None},
        reason=reason or 'ssc_release')
    _record_task_event_safe(
        ds, str(task_id), from_status='claimed', to_status='ready',
        actor=actor, reason=reason or 'release', event_type='release')
    return get_task(ds, task_id)


def transfer_task(ds, task_id: Any, new_assignee: Any, actor: Any = None,
                  reason: str = '') -> Dict[str, Any]:
    task = get_task(ds, task_id)
    if task['status'] in TASK_TERMINAL_STATUSES:
        fail('ssc_task_not_transferable', '已结束任务不可转派', 409)
    if not str(new_assignee or '').strip():
        fail('ssc_validation_error', '转派必须提供目标执行人')
    if task['status'] == 'pending':
        _transition_task(ds, str(task_id), 'task_pending_to_ready', 'pending',
                         actor=actor, reason='ssc_transfer_ready')
    ds.execute(
        'UPDATE tasks SET executor_assignee = ?, updated_at = ? WHERE id = ?',
        (str(new_assignee), now_str(), str(task_id)))
    _record_task_event_safe(
        ds, str(task_id), from_status=str(task.get('status') or ''),
        to_status=str(task.get('status') or ''), actor=actor,
        reason=reason or 'transfer', payload={'new_assignee': str(new_assignee)})
    after = get_task(ds, task_id)
    audit(ds, 'task', str(task_id), 'transfer', before=task, after=after,
          actor=actor)
    return after


def escalate_task(ds, task_id: Any, actor: Any = None,
                  reason: str = '') -> Dict[str, Any]:
    task = get_task(ds, task_id)
    if task['status'] in TASK_TERMINAL_STATUSES:
        fail('ssc_task_not_escalatable', '已结束任务不可升级', 409)
    now = now_str()
    sla.write_event(
        ds, subject_type='task', subject_id=str(task_id),
        event_type='escalate', occurred_at=now, actor=actor,
        payload={'reason': reason or 'manual_escalate',
                 'priority_before': task.get('priority')},
        idempotency_key='ssc:escalate:task:%s:%s' % (task_id, now))
    ds.execute('UPDATE tasks SET priority = ?, updated_at = ? WHERE id = ?',
               ('P0', now, str(task_id)))
    after = get_task(ds, task_id)
    audit(ds, 'task', str(task_id), 'escalate', before=task, after=after,
          actor=actor)
    return after


def dispatch_queue(ds, queue_id: Any, task_id: Any = None, actor: Any = None,
                   explicit_candidates: Optional[List[Dict[str, Any]]] = None,
                   auto_claim: bool = False, auto_start: bool = False) -> Dict[str, Any]:
    """推式派工：从队列候选人排序取首位写入 executor_assignee；可显式自动认领。"""
    queue = get_queue(ds, queue_id, allow_inactive=False)
    if task_id in (None, ''):
        ready_tasks = list_queue_tasks(ds, queue['id'], statuses=('ready',))
        if not ready_tasks:
            return {'dispatched': False, 'reason': 'no_ready_task',
                    'queue_id': queue['id']}
        task_id = ready_tasks[0]['id']
    task = get_task(ds, task_id)
    if task.get('queue_id') is None or int(task['queue_id']) != int(queue['id']):
        fail('ssc_task_queue_mismatch', '任务不属于该队列', 409)
    if task['status'] not in ('ready', 'pending'):
        fail('ssc_task_not_dispatchable',
             '任务当前状态不可推送: %s' % task['status'], 409)
    ranked = rank_candidates(ds, queue, candidates=explicit_candidates)
    if ranked['over_capacity'] or not ranked['candidates']:
        return {
            'dispatched': False,
            'reason': ranked['fallback_reason'] or 'no_candidate',
            'queue_id': queue['id'],
            'task_id': str(task_id),
        }
    best = ranked['candidates'][0]
    ds.execute(
        'UPDATE tasks SET executor_assignee = ?, executor_candidates = ?, '
        'assign_policy = ?, updated_at = ? WHERE id = ?',
        (best['assignee'], dumps_json(ranked['candidates']),
         queue.get('assign_policy') or 'claim', now_str(), str(task_id)))
    _record_task_event_safe(
        ds, str(task_id), from_status=str(task.get('status') or ''),
        to_status=str(task.get('status') or ''), actor=actor,
        reason='ssc_dispatch', payload={'assignee': best['assignee']})
    result: Dict[str, Any] = {
        'dispatched': True,
        'queue_id': queue['id'],
        'task_id': str(task_id),
        'candidate': best,
        'candidates': ranked['candidates'],
        'auto_claimed': False,
    }
    if task['status'] == 'pending':
        _transition_task(ds, str(task_id), 'task_pending_to_ready', 'pending',
                         actor=actor, reason='ssc_dispatch')
    if auto_claim:
        claimed = claim_task(ds, task_id, best['assignee'], actor=actor,
                             auto_start=auto_start)
        result['auto_claimed'] = True
        result['auto_started'] = bool(auto_start)
        result['task'] = claimed
        audit(ds, 'task', str(task_id), 'auto_claim',
              after=claimed, actor=actor)
    else:
        result['task'] = get_task(ds, task_id)
    return result


# ── 关单 ────────────────────────────────────────────────────────────────────
def close_work(ds, *, source_type: str, source_id: Any,
               outcome: Optional[str] = None,
               task_id: Any = None,
               task_kind: Optional[str] = 'service_review',
               outcome_reason_code: Optional[str] = None,
               manual_intervention: Optional[bool] = True,
               actor: Any = None,
               occurred_at: Any = None,
               payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """关闭源单对应当前活跃任务：11 态迁移到 done + 结算里程碑 + resolve/close 事件。"""
    _ensure_ssc_tables(ds)
    task: Optional[Dict[str, Any]] = None
    if task_id not in (None, ''):
        task = get_task(ds, task_id)
        if (task.get('doc_ref_type') != str(source_type)
                or str(task.get('doc_ref_id')) != str(source_id)):
            fail('ssc_task_source_mismatch', '任务与源单不匹配', 409)
    else:
        task = find_active_task_for_source(ds, source_type, source_id,
                                           task_kind=task_kind)
    if not task or task['status'] in TASK_TERMINAL_STATUSES:
        latest = task or find_latest_task_for_source(
            ds, source_type, source_id, task_kind=task_kind)
        return {
            'closed': False,
            'already_closed': bool(latest and latest['status'] in TASK_TERMINAL_STATUSES),
            'task': latest,
            'task_id': latest['id'] if latest else None,
            'outcome': outcome,
        }
    task_pk = str(task['id'])
    now = now_str()
    status = task['status']
    touchless = None if manual_intervention is None else (not manual_intervention)
    output_data = dict(payload or {})
    output_data.update({
        'outcome': outcome,
        'outcome_reason_code': outcome_reason_code,
        'manual_intervention': manual_intervention,
        'touchless': touchless,
        'closed_at': now,
    })
    extra = {'finished_at': now, 'outputs': dumps_json(output_data)}
    if status == 'pending':
        _transition_task(ds, task_pk, 'task_pending_to_ready', 'pending',
                         actor=actor, reason='ssc_close')
        status = 'ready'
    if status == 'blocked':
        _transition_task(ds, task_pk, 'task_blocked_to_in_progress', 'blocked',
                         actor=actor, reason='ssc_close')
        status = 'in_progress'
    if status in DONE_TRANSITIONS:
        action, _to = DONE_TRANSITIONS[status]
        _transition_task(ds, task_pk, action, status, actor=actor,
                         extra_sets=extra, reason='ssc_close')
    else:
        fail('ssc_task_not_closable', '任务当前状态不可关闭: %s' % status, 409)
    settled = sla.settle_milestones(
        ds, subject_type='task', subject_id=task_pk,
        occurred_at=occurred_at or now)
    sla.write_event(
        ds, subject_type='task', subject_id=task_pk,
        event_type='resolve', occurred_at=occurred_at or now, actor=actor,
        payload=output_data,
        idempotency_key='ssc:resolve:%s' % task_pk)
    sla.write_event(
        ds, subject_type='task', subject_id=task_pk,
        event_type='close', occurred_at=occurred_at or now, actor=actor,
        payload=output_data,
        idempotency_key='ssc:close:%s' % task_pk,
        outcome_reason_code=outcome_reason_code,
        manual_intervention=manual_intervention,
        touchless=touchless)
    after = get_task(ds, task_pk)
    audit(ds, 'task', task_pk, 'close', before=task, after=after, actor=actor)
    return {
        'closed': True,
        'already_closed': False,
        'task': after,
        'task_id': task_pk,
        'milestones': settled,
        'outcome': outcome,
        'outcome_reason_code': outcome_reason_code,
        'touchless': touchless,
    }


# ── 工作台 / 批量 ───────────────────────────────────────────────────────────
def list_queue_tasks(ds, queue_id: Any, *,
                     statuses: Optional[Iterable[str]] = None,
                     include_terminal: bool = False,
                     limit: Optional[int] = None) -> List[Dict[str, Any]]:
    if not table_exists(ds, TASK_TABLE):
        return []
    clauses = ['t.queue_id = ?']
    params: List[Any] = [int(queue_id)]
    if statuses:
        status_list = [str(item) for item in statuses]
        clauses.append('t.status IN (%s)' % ', '.join('?' for _ in status_list))
        params.extend(status_list)
    elif not include_terminal:
        clauses.append('t.status NOT IN (%s)' % TERMINAL_PLACEHOLDERS)
        params.extend(TASK_TERMINAL_STATUSES)
    sql = (
        'SELECT t.*, ('
        '  SELECT MIN(m.due_at) FROM %s m '
        "  WHERE m.subject_type = 'task' AND m.subject_id = t.id "
        "  AND m.state IN ('Pending', 'Running', 'Paused', 'Warned')"
        ') AS active_due_at '
        'FROM %s t WHERE %s '
        'ORDER BY CASE WHEN active_due_at IS NULL THEN 1 ELSE 0 END, '
        'active_due_at ASC, %s ASC, t.created_at ASC, t.id ASC'
        % (MILESTONE_TABLE, TASK_TABLE, ' AND '.join(clauses), PRIORITY_RANK_SQL))
    if limit is not None:
        sql += ' LIMIT %d' % int(limit)
    return fetch_all(ds, sql, tuple(params), TASK_TABLE)


def list_my_tasks(ds, assignee: Any, *,
                  statuses: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    if not table_exists(ds, TASK_TABLE):
        return []
    clauses = ['executor_assignee = ?']
    params: List[Any] = [str(assignee)]
    if statuses:
        status_list = [str(item) for item in statuses]
        clauses.append('status IN (%s)' % ', '.join('?' for _ in status_list))
        params.extend(status_list)
    else:
        clauses.append('status NOT IN (%s)' % TERMINAL_PLACEHOLDERS)
        params.extend(TASK_TERMINAL_STATUSES)
    sql = ('SELECT * FROM %s WHERE %s ORDER BY %s ASC, created_at ASC'
           % (TASK_TABLE, ' AND '.join(clauses), PRIORITY_RANK_SQL))
    return fetch_all(ds, sql, tuple(params), TASK_TABLE)


def batch_process(ds, task_ids: Iterable[Any],
                  handler: Callable[[Any, str], Any], *,
                  actor: Any = None,
                  allowed_queue_ids: Optional[Iterable[Any]] = None) -> Dict[str, Any]:
    """批量处理：仅允许同一队列内任务，单条失败不影响其余（返回逐条结果）。"""
    ids = [str(item) for item in task_ids]
    if not ids:
        return {'processed': [], 'failed': [], 'queue_id': None}
    tasks = [get_task(ds, task_id) for task_id in ids]
    queues = {task.get('queue_id') for task in tasks}
    if len(queues) > 1:
        fail('ssc_batch_cross_queue', '批量处理仅支持同一队列任务', 409)
    queue_id = next(iter(queues))
    if allowed_queue_ids is not None:
        allowed = {int(item) for item in allowed_queue_ids}
        if queue_id is None or int(queue_id) not in allowed:
            fail('ssc_queue_forbidden', '无权处理该队列任务', 403)
    processed: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for task_id in ids:
        try:
            result = handler(ds, task_id)
            processed.append({'task_id': task_id, 'result': result})
        except SharedServiceError as exc:
            failed.append({'task_id': task_id, 'code': exc.code,
                           'message': str(exc)})
    return {'processed': processed, 'failed': failed, 'queue_id': queue_id}


__all__ = [
    'batch_process', 'claim_task', 'close_work', 'count_source_tasks',
    'dispatch_queue', 'escalate_task', 'find_active_task_for_source',
    'find_latest_task_for_source', 'get_task', 'get_task_milestones',
    'list_my_tasks', 'list_queue_tasks', 'open_work', 'release_task',
    'start_task', 'transfer_task',
]
