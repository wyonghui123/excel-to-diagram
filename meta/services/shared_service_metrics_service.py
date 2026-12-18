# -*- coding: utf-8 -*-
"""SSC 指标实时聚合服务（Phase 0；对同一事实重算结果一致，无计数器表）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.10
指标口径:
  · backlog_count：status 非终态任务数；
  · pending_age：未结任务 age 分布（创建至现在 / 完成者创建至完成）；
  · sla_attainment：已结算里程碑 Met / 已结算总数，按 agreement_level 分层；
  · overdue_rate：Breached 或活跃且 due_at 已过 / 全部里程碑；
  · processing_duration：已完成任务 started_at（缺失取 created_at）→ finished_at；
  · touchless_rate：close 事件中 manual_intervention 非空样本里无人工干预占比；
  · rework_rate：完成任务的返工周期占比（inputs.cycle_no > 1）；
  · reject_reason_distribution：close 事件 outcome_reason_code 分布；
  · ai_adoption_rate：有 AI 建议任务中采纳建议占比；
  · 质量抽检/整改指标在 Phase 2 有 quality_inspection/rectification 任务后自动计算，
    当前无样本时返回 None。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.domain_repo import fetch_all, parse_json, table_exists

from meta.services.shared_service_common import (
    EVENT_TABLE,
    MILESTONE_TABLE,
    TASK_TABLE,
    TASK_TERMINAL_STATUSES,
    parse_json_value,
)

TERMINAL_PLACEHOLDERS = ', '.join('?' for _ in TASK_TERMINAL_STATUSES)
ACTIVE_MILESTONE_STATES = ('Pending', 'Running', 'Paused', 'Warned')


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip().replace('T', ' ')
    if len(text) >= 19:
        text = text[:19]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _rate(numerator: float, denominator: float) -> Optional[float]:
    if not denominator:
        return None
    return round(float(numerator) / float(denominator), 4)


def _percentile(values: Iterable[float], pct: float) -> Optional[float]:
    data = sorted(float(item) for item in values)
    if not data:
        return None
    if len(data) == 1:
        return round(data[0], 2)
    rank = (len(data) - 1) * pct
    lower = int(rank)
    upper = min(lower + 1, len(data) - 1)
    weight = rank - lower
    value = data[lower] * (1 - weight) + data[upper] * weight
    return round(value, 2)


def _minutes_between(start: Any, end: Any) -> Optional[float]:
    start_dt = _parse_dt(start)
    end_dt = _parse_dt(end)
    if not start_dt or not end_dt:
        return None
    return max(0.0, (end_dt - start_dt).total_seconds() / 60.0)


def _in_window(row: Dict[str, Any], start: Optional[datetime],
               end: Optional[datetime]) -> bool:
    if not start and not end:
        return True
    created = _parse_dt(row.get('created_at'))
    if not created:
        return True
    if start and created < start:
        return False
    if end and created > end:
        return False
    return True


def metrics(ds, *, provider_org_id: Optional[int] = None,
            client_org_id: Optional[int] = None,
            catalog_item_id: Optional[int] = None,
            queue_id: Optional[int] = None,
            request_kind: Optional[str] = None,
            start: Any = None,
            end: Any = None,
            now: Any = None) -> Dict[str, Any]:
    """实时计算共享服务中心核心指标（可按承接组织/请求方组织/目录项/队列过滤）。"""
    if not table_exists(ds, TASK_TABLE):
        return {
            'backlog_count': 0, 'backlog_by_status': {}, 'sla_attainment': {'total': 0, 'met': 0, 'rate': None, 'by_level': {}},
            'overdue_rate': None, 'processing_duration': {'count': 0, 'avg_minutes': None, 'p50_minutes': None, 'p90_minutes': None},
            'touchless_rate': None, 'rework_rate': None, 'reject_reason_distribution': {},
            'escalation_count': 0, 'escalation_rate': 0.0, 'ai_adoption_rate': None,
            'qa_sampling_rate': None, 'qa_pass_rate': None, 'rectification_close_rate': None,
            'rectification_avg_hours': None,
            'pending_age': {'p50_minutes': None, 'p90_minutes': None, 'buckets': {}},
        }
    now_dt = _parse_dt(now) or datetime.now()
    start_dt = _parse_dt(start)
    end_dt = _parse_dt(end)
    sql = "SELECT * FROM %s WHERE app_id = 'ssc'" % TASK_TABLE
    params: List[Any] = []
    if queue_id not in (None, ''):
        sql += ' AND queue_id = ?'
        params.append(int(queue_id))
    rows = fetch_all(ds, sql + ' ORDER BY created_at ASC', tuple(params), TASK_TABLE)
    queue_map: Dict[int, Dict[str, Any]] = {}
    if table_exists(ds, 'assignment_groups'):
        for row in fetch_all(ds, 'SELECT * FROM assignment_groups', (), 'assignment_groups'):
            queue_map[int(row['id'])] = row
    catalog_kind: Dict[int, str] = {}
    if table_exists(ds, 'service_catalog_items'):
        for row in fetch_all(ds, 'SELECT id, request_kind FROM service_catalog_items', (), 'service_catalog_items'):
            catalog_kind[int(row['id'])] = str(row.get('request_kind') or 'service')
    tasks: List[Dict[str, Any]] = []
    for row in rows:
        if not _in_window(row, start_dt, end_dt):
            continue
        meta = parse_json(row.get('meta'), {}) or {}
        inputs = parse_json(row.get('inputs'), {}) or {}
        task_queue = queue_map.get(int(row['queue_id'])) if row.get('queue_id') is not None else None
        resolved_provider = meta.get('provider_org_id') or (
            task_queue.get('provider_org_id') if task_queue else None)
        resolved_client = meta.get('requester_org_id') or inputs.get('requester_org_id')
        item_id = meta.get('catalog_item_id')
        if item_id is not None:
            try:
                item_id = int(item_id)
            except (TypeError, ValueError):
                item_id = None
        if provider_org_id not in (None, '') and int(resolved_provider or 0) != int(provider_org_id):
            continue
        if client_org_id not in (None, '') and int(resolved_client or 0) != int(client_org_id):
            continue
        if catalog_item_id not in (None, '') and item_id != int(catalog_item_id):
            continue
        if request_kind and item_id is not None:
            if catalog_kind.get(item_id) != request_kind:
                continue
        row = dict(row)
        row['_meta'] = meta
        row['_inputs'] = inputs
        row['_outputs'] = parse_json(row.get('outputs'), {}) or {}
        tasks.append(row)
    task_ids = [str(row['id']) for row in tasks]
    task_id_set = set(task_ids)
    milestones: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    if task_ids and table_exists(ds, MILESTONE_TABLE):
        placeholders = ', '.join('?' for _ in task_ids)
        milestones = fetch_all(
            ds,
            "SELECT * FROM %s WHERE subject_type = 'task' AND subject_id IN (%s)"
            % (MILESTONE_TABLE, placeholders),
            tuple(task_ids), MILESTONE_TABLE)
    if task_ids and table_exists(ds, EVENT_TABLE):
        placeholders = ', '.join('?' for _ in task_ids)
        events = fetch_all(
            ds,
            "SELECT * FROM %s WHERE subject_type = 'task' AND subject_id IN (%s)"
            % (EVENT_TABLE, placeholders),
            tuple(task_ids), EVENT_TABLE)
    # backlog & age
    backlog = [row for row in tasks if row['status'] not in TASK_TERMINAL_STATUSES]
    backlog_by_status: Dict[str, int] = {}
    for row in backlog:
        backlog_by_status[row['status']] = backlog_by_status.get(row['status'], 0) + 1
    active_ages: List[float] = []
    for row in backlog:
        age = _minutes_between(row.get('created_at'), now_dt)
        if age is not None:
            active_ages.append(age)
    buckets = {'lt_1h': 0, '1h_24h': 0, '1d_7d': 0, 'gt_7d': 0}
    for age in active_ages:
        if age < 60:
            buckets['lt_1h'] += 1
        elif age < 24 * 60:
            buckets['1h_24h'] += 1
        elif age < 7 * 24 * 60:
            buckets['1d_7d'] += 1
        else:
            buckets['gt_7d'] += 1
    # sla attainment & overdue
    settled = [m for m in milestones if str(m.get('state')) in ('Met', 'Breached')]
    met_count = sum(1 for m in settled if str(m.get('state')) == 'Met')
    by_level: Dict[str, Dict[str, Any]] = {}
    for level in ('SLA', 'OLA', 'UC'):
        level_rows = [m for m in milestones if str(m.get('agreement_level') or 'SLA') == level]
        level_settled = [m for m in settled if str(m.get('agreement_level') or 'SLA') == level]
        level_met = sum(1 for m in level_settled if str(m.get('state')) == 'Met')
        if level_rows:
            by_level[level] = {
                'total': len(level_rows),
                'settled': len(level_settled),
                'met': level_met,
                'rate': _rate(level_met, len(level_settled)) if level_settled else None,
            }
    overdue_count = 0
    for milestone in milestones:
        state = str(milestone.get('state') or '')
        if state == 'Breached':
            overdue_count += 1
            continue
        if state in ACTIVE_MILESTONE_STATES:
            due = _parse_dt(milestone.get('due_at'))
            if due and now_dt > due:
                overdue_count += 1
    # processing duration
    durations: List[float] = []
    for row in tasks:
        if row['status'] not in TASK_TERMINAL_STATUSES:
            continue
        start_value = row.get('started_at') or row.get('created_at')
        duration = _minutes_between(start_value, row.get('finished_at'))
        if duration is not None:
            durations.append(duration)
    # touchless & reject reasons & escalation
    escalations = [e for e in events if str(e.get('event_type')) == 'escalate']
    close_events = [e for e in events if str(e.get('event_type')) == 'close']
    ml_sample = [e for e in close_events if e.get('manual_intervention') is not None]
    touchless = sum(1 for e in ml_sample if int(e.get('manual_intervention') or 0) == 0)
    reason_dist: Dict[str, int] = {}
    for event in close_events:
        code = event.get('outcome_reason_code') or 'unspecified'
        reason_dist[str(code)] = reason_dist.get(str(code), 0) + 1
    # rework
    completed = [row for row in tasks if row['status'] in TASK_TERMINAL_STATUSES]
    completed_sources = [row for row in completed
                         if str(row.get('task_kind')) not in (
                             'quality_inspection', 'rectification')]
    rework = 0
    for row in completed_sources:
        inputs = row.get('_inputs') or {}
        try:
            cycle = int(inputs.get('cycle_no') or 1)
        except (TypeError, ValueError):
            cycle = 1
        if cycle > 1:
            rework += 1
    # ai adoption
    ai_tasks = 0
    ai_adopted = 0
    for row in tasks:
        inputs = row.get('_inputs') or {}
        suggestion = inputs.get('ai_suggestion')
        if not suggestion:
            continue
        ai_tasks += 1
        adopted = inputs.get('ai_adoption')
        if adopted is None and isinstance(suggestion, dict):
            adopted = suggestion.get('adopted')
        outputs = row.get('_outputs') or {}
        if adopted is None:
            adopted = outputs.get('ai_adoption')
        if adopted:
            ai_adopted += 1
    # quality (Phase 2B: tasks.outputs.inspection_result + tasks/service_event)
    qa_tasks = [row for row in tasks if str(row.get('task_kind')) == 'quality_inspection']
    qa_results = []
    for row in qa_tasks:
        outputs = row.get('_outputs') or {}
        inspection = outputs.get('inspection_result')
        if isinstance(inspection, dict) and inspection.get('result'):
            qa_results.append(str(inspection.get('result')).lower())
        elif outputs.get('qa_result'):
            qa_results.append(str(outputs.get('qa_result')).lower())
    inspected_sources = {
        (str(row.get('doc_ref_type') or ''), str(row.get('doc_ref_id')))
        for row in qa_tasks if row.get('doc_ref_id') not in (None, '')}
    source_denominator = len({
        (str(row.get('doc_ref_type') or ''), str(row.get('doc_ref_id')))
        for row in completed_sources if row.get('doc_ref_id') not in (None, '')})
    if not source_denominator:
        source_denominator = len(completed)
    rect_tasks = [row for row in tasks if str(row.get('task_kind')) == 'rectification']
    rect_done_tasks = [row for row in rect_tasks
                       if row['status'] in TASK_TERMINAL_STATUSES]
    rect_hours: List[float] = []
    for row in rect_done_tasks:
        created = _parse_dt(row.get('created_at'))
        finished = _parse_dt(row.get('finished_at') or row.get('updated_at'))
        if created and finished:
            rect_hours.append(max(0.0, (finished - created).total_seconds() / 3600.0))
    return {
        'backlog_count': len(backlog),
        'backlog_by_status': backlog_by_status,
        'pending_age': {
            'p50_minutes': _percentile(active_ages, 0.5),
            'p90_minutes': _percentile(active_ages, 0.9),
            'buckets': buckets,
        },
        'sla_attainment': {
            'total': len(settled),
            'met': met_count,
            'rate': _rate(met_count, len(settled)),
            'by_level': by_level,
            'milestone_total': len(milestones),
        },
        'overdue_rate': _rate(overdue_count, len(milestones)),
        'processing_duration': {
            'count': len(durations),
            'avg_minutes': round(sum(durations) / len(durations), 2) if durations else None,
            'p50_minutes': _percentile(durations, 0.5),
            'p90_minutes': _percentile(durations, 0.9),
        },
        'touchless_rate': _rate(touchless, len(ml_sample)),
        'rework_rate': _rate(rework, len(completed_sources) or len(completed)),
        'reject_reason_distribution': reason_dist,
        'escalation_count': len(escalations),
        'escalation_rate': _rate(len(escalations), len(tasks)) or 0.0,
        'ai_adoption_rate': _rate(ai_adopted, ai_tasks),
        'qa_sampling_rate': _rate(len(inspected_sources),
                                  source_denominator) if len(qa_tasks) else None,
        'qa_pass_rate': _rate(
            sum(1 for result in qa_results if result == 'pass'),
            len(qa_results)),
        'rectification_close_rate': _rate(len(rect_done_tasks), len(rect_tasks)),
        'rectification_avg_hours': (
            round(sum(rect_hours) / len(rect_hours), 2) if rect_hours else None),
        'filters': {
            'provider_org_id': provider_org_id,
            'client_org_id': client_org_id,
            'catalog_item_id': catalog_item_id,
            'queue_id': queue_id,
            'request_kind': request_kind,
            'start': start,
            'end': end,
        },
    }


__all__ = ['metrics']
