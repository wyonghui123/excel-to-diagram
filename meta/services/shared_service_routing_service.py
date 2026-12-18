# -*- coding: utf-8 -*-
"""SSC 路由服务：目录项 → 队列（默认队列 / 决策表 / 兜底队列）与队列内候选人排序。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.4 / §8.5
口径:
  · 路由优先级：显式 queue_id > 决策表（可选）> 目录项默认队列 > 承接组织可用队列；
  · 超容量或 candidates 为空（技能/推式策略）时尝试同组织兜底队列，仍无则报错；
  · 队列内候选人排序可重复：可用性（工作日历缺失降级为容量+技能）→ 技能匹配 →
    在办量升序 → 执行人标识升序；
  · 不写任务数据（tasks 由 task_service 落库）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.domain_repo import (
    fetch_all,
    fetch_one,
    parse_json,
    table_exists,
)

from meta.services.shared_service_catalog_service import (
    get_catalog_item,
    get_catalog_item_by_code,
    get_queue,
    list_queues,
)
from meta.services.shared_service_common import (
    TASK_TERMINAL_STATUSES,
    fail,
    parse_json_value,
    parse_skills,
)

PRIORITY_MAP = {
    'low': 'P3', 'medium': 'P2', 'high': 'P1', 'urgent': 'P0',
    'P0': 'P0', 'P1': 'P1', 'P2': 'P2', 'P3': 'P3', 'P4': 'P4',
}
PUSH_POLICIES = ('skill_based', 'capacity_skill', 'ai_routed')


# ── 队列负载与候选人 ─────────────────────────────────────────────────────────
def queue_open_count(ds, queue_id: Any) -> int:
    if not table_exists(ds, 'tasks'):
        return 0
    placeholders = ', '.join('?' for _ in TASK_TERMINAL_STATUSES)
    row = fetch_one(
        ds,
        'SELECT COUNT(*) AS cnt FROM tasks WHERE queue_id = ? '
        'AND status NOT IN (%s)' % placeholders,
        (int(queue_id),) + TASK_TERMINAL_STATUSES, 'tasks')
    return int((row or {}).get('cnt') or 0)


def _assignee_open_count(ds, queue_id: Any, assignee: str) -> int:
    if not table_exists(ds, 'tasks'):
        return 0
    placeholders = ', '.join('?' for _ in TASK_TERMINAL_STATUSES)
    row = fetch_one(
        ds,
        'SELECT COUNT(*) AS cnt FROM tasks WHERE queue_id = ? '
        'AND executor_assignee = ? AND status NOT IN (%s)' % placeholders,
        (int(queue_id), str(assignee)) + TASK_TERMINAL_STATUSES, 'tasks')
    return int((row or {}).get('cnt') or 0)


def derive_queue_candidates(ds, queue: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从承接组织在职员工派生候选池（技能表缺失时技能为空，降级容量+技能）。"""
    if not table_exists(ds, 'employees'):
        return []
    clauses = ["status = 'active'"]
    params: List[Any] = []
    if queue.get('provider_org_id') not in (None, ''):
        clauses.append('org_id = ?')
        params.append(int(queue['provider_org_id']))
    rows = fetch_all(
        ds,
        'SELECT id, employee_no, name, user_id, org_id FROM employees '
        'WHERE ' + ' AND '.join(clauses) + ' ORDER BY id ASC',
        tuple(params), 'employees')
    return [{
        'assignee': str(row.get('employee_no') or row.get('id')),
        'name': row.get('name'),
        'skills': [],
        'available': True,
    } for row in rows]


def _normalize_candidate(item: Dict[str, Any], queue_id: Any) -> Dict[str, Any]:
    assignee = str(item.get('assignee') or item.get('id') or '').strip()
    if not assignee:
        fail('ssc_validation_error', '候选人缺少 assignee')
    open_count = item.get('open_count')
    if open_count is None:
        open_count = _assignee_open_count(
            item.get('_ds'), queue_id, assignee) if item.get('_ds') else 0
    return {
        'assignee': assignee,
        'name': item.get('name') or assignee,
        'skills': parse_skills(item.get('skills')),
        'available': bool(item.get('available', True)),
        'open_count': int(open_count or 0),
    }


def rank_candidates(ds, queue: Dict[str, Any],
                    candidates: Optional[List[Dict[str, Any]]] = None,
                    required_skills: Optional[List[str]] = None) -> Dict[str, Any]:
    """按队列策略排序候选执行人，并返回容量判定。"""
    queue_id = int(queue['id'])
    policy = str(queue.get('assign_policy') or 'claim')
    req = [str(item).upper() for item in (
        required_skills if required_skills is not None
        else parse_skills(queue.get('required_skills'))) if str(item).strip()]
    capacity = queue.get('capacity')
    max_open = queue.get('max_open_per_assignee')
    current_load = queue_open_count(ds, queue_id)
    over_capacity = bool(capacity is not None and int(capacity) >= 0
                         and current_load >= int(capacity))
    pool = candidates if candidates is not None else derive_queue_candidates(ds, queue)
    scored: List[Dict[str, Any]] = []
    for raw in pool or []:
        item = _normalize_candidate(dict(raw, _ds=ds), queue_id)
        cand_skills = {str(skill).upper() for skill in item['skills']}
        matched = [skill for skill in req if skill in cand_skills]
        skill_match = len(matched) == len(req)
        within_cap = (max_open is None or int(max_open) < 0
                      or item['open_count'] < int(max_open))
        score = {
            'assignee': item['assignee'],
            'name': item['name'],
            'skills': item['skills'],
            'matched_skills': matched,
            'skill_match': skill_match,
            'available': item['available'],
            'open_count': item['open_count'],
            'within_cap': within_cap,
            'match_count': len(matched),
        }
        scored.append(score)
    matched_pool = [row for row in scored if row['skill_match']]
    if req and matched_pool:
        scored = matched_pool
    elif req and not matched_pool:
        scored = []
    # 排序：在容量内 > 可用 > 技能匹配数降序 > 在办量升序 > assignee 升序
    scored.sort(key=lambda row: (
        0 if row['within_cap'] else 1,
        0 if row['available'] else 1,
        -int(row['match_count']),
        int(row['open_count']),
        str(row['assignee']),
    ))
    fallback_reason = None
    if over_capacity:
        fallback_reason = 'queue_over_capacity'
    elif policy in PUSH_POLICIES and not scored:
        fallback_reason = 'no_candidate'
    return {
        'queue_id': queue_id,
        'policy': policy,
        'open_count': current_load,
        'capacity': capacity,
        'over_capacity': over_capacity,
        'candidates': scored,
        'fallback_reason': fallback_reason,
    }


def _pick_fallback_queue(ds, *, exclude_id: int,
                         provider_org_id: Optional[int],
                         required_skills: List[str]) -> Optional[Dict[str, Any]]:
    candidates = list_queues(ds, provider_org_id=provider_org_id, active_only=True)
    best = None
    for queue in candidates:
        if int(queue['id']) == int(exclude_id):
            continue
        ranked = rank_candidates(ds, queue, candidates=None,
                                 required_skills=required_skills or None)
        if ranked['over_capacity']:
            continue
        if str(queue.get('assign_policy')) in PUSH_POLICIES and not ranked['candidates']:
            continue
        load = ranked['open_count']
        if best is None or load < best[0]:
            best = (load, queue)
    return best[1] if best else None


# ── 决策表适配（可选） ───────────────────────────────────────────────────────
def _evaluate_decision_table(ds, table_code: str,
                             facts: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not table_code:
        return None
    try:
        from meta.services.decision_table_service import DecisionTableService
        result = DecisionTableService(ds).evaluate(table_code, facts)
    except Exception:  # noqa: BLE001 - 决策表缺失/失败按未命中处理
        return None
    if not isinstance(result, dict):
        return None
    for key in ('outputs', 'final', 'decision', 'output'):
        value = result.get(key)
        if isinstance(value, dict):
            return value
    if any(key in result for key in ('queue_id', 'queue_code', 'priority',
                                     'sla_policy')):
        return result
    return None


def _resolve_queue_from_decision(ds, output: Dict[str, Any],
                                 provider_org_id: Optional[int]) -> Optional[Dict[str, Any]]:
    queue = None
    if output.get('queue_id') not in (None, ''):
        try:
            queue = get_queue(ds, output['queue_id'])
        except Exception:  # noqa: BLE001
            queue = None
    elif output.get('queue_code'):
        from meta.services.shared_service_catalog_service import get_queue_by_code
        queue = get_queue_by_code(ds, str(output['queue_code']))
    if queue and int(queue.get('active') or 0):
        return queue
    return None


# ── 路由入口 ────────────────────────────────────────────────────────────────
def route(ds, *, catalog_item: Any = None, catalog_item_id: Any = None,
          catalog_item_code: Optional[str] = None,
          queue_id: Any = None,
          requester_org_id: Optional[int] = None,
          provider_org_id: Optional[int] = None,
          priority: Optional[str] = None,
          amount: Any = None,
          risk_tags: Optional[List[str]] = None,
          route_decision_table: Optional[str] = None,
          explicit_candidates: Optional[List[Dict[str, Any]]] = None,
          required_skills: Optional[List[str]] = None) -> Dict[str, Any]:
    """解析目录项并路由到队列，返回队列、优先级、SLA 策略与候选人快照。"""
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
            fail('ssc_catalog_required', '路由必须提供目录项或目录项编码')
    queue: Optional[Dict[str, Any]] = None
    route_source = 'default_queue'
    fallback_reason = None
    if queue_id not in (None, ''):
        queue = get_queue(ds, queue_id, allow_inactive=False)
        route_source = 'explicit'
    elif route_decision_table:
        facts = {
            'catalog_item_id': item.get('id'),
            'catalog_item_code': item.get('code'),
            'request_mode': item.get('request_mode'),
            'request_kind': item.get('request_kind'),
            'requester_org_id': requester_org_id,
            'provider_org_id': provider_org_id,
            'amount': amount,
            'risk_tags': risk_tags or [],
            'priority': priority,
        }
        decision = _evaluate_decision_table(ds, route_decision_table, facts)
        if decision:
            queue = _resolve_queue_from_decision(ds, decision, provider_org_id)
            if queue:
                route_source = 'decision_table'
    if queue is None and item.get('default_queue_id') not in (None, ''):
        try:
            candidate_queue = get_queue(ds, item['default_queue_id'],
                                        allow_inactive=False)
        except Exception:  # noqa: BLE001 - 默认队列停用/缺失则回退可用队列
            candidate_queue = None
        if candidate_queue:
            queue = candidate_queue
            route_source = 'default_queue'
    if queue is None:
        queues = list_queues(ds, provider_org_id=provider_org_id,
                             active_only=True)
        if not queues and provider_org_id is not None:
            queues = list_queues(ds, active_only=True)
        if not queues:
            fail('ssc_no_available_queue', '没有可用的派工队列', 409)
        queues.sort(key=lambda row: (queue_open_count(ds, row['id']),
                                     int(row['id'])))
        queue = queues[0]
        route_source = 'provider_pool'
    if provider_org_id is None:
        provider_org_id = queue.get('provider_org_id')
    # 队列容量/候选人判定 + fallback 队列
    req_skills = required_skills
    ranked = rank_candidates(ds, queue, candidates=explicit_candidates,
                             required_skills=req_skills)
    if ranked['fallback_reason']:
        fallback = _pick_fallback_queue(
            ds, exclude_id=int(queue['id']),
            provider_org_id=queue.get('provider_org_id'),
            required_skills=parse_skills(queue.get('required_skills')))
        if fallback:
            fallback_reason = ranked['fallback_reason']
            queue = fallback
            route_source = 'fallback'
            provider_org_id = queue.get('provider_org_id')
            ranked = rank_candidates(ds, queue, candidates=explicit_candidates,
                                     required_skills=req_skills)
        elif ranked['fallback_reason'] == 'no_candidate':
            fail('ssc_no_candidate', '队列无可用候选人且无兜底队列', 409)
        else:
            fail('ssc_queue_over_capacity', '队列超容量且无兜底队列', 409)
    priority_value = PRIORITY_MAP.get(str(priority or '').strip(),
                                      None)
    if not priority_value:
        priority_value = PRIORITY_MAP.get(
            str(item.get('default_priority') or 'medium'), 'P2')
    if priority not in (None, '') and str(priority).upper() in ('P0', 'P1', 'P2', 'P3', 'P4'):
        priority_value = str(priority).upper()
    sla_policy = parse_json_value(item.get('sla_policy'), None)
    return {
        'queue': queue,
        'queue_id': queue['id'],
        'provider_org_id': provider_org_id,
        'requester_org_id': requester_org_id,
        'priority': priority_value,
        'sla_policy': sla_policy,
        'candidates': ranked['candidates'],
        'over_capacity': ranked['over_capacity'],
        'fallback_reason': fallback_reason,
        'route_source': route_source,
        'catalog_item': item,
        'catalog_item_id': item.get('id'),
    }


__all__ = [
    'derive_queue_candidates', 'queue_open_count', 'rank_candidates', 'route',
]
