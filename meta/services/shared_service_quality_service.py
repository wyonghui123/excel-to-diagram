# -*- coding: utf-8 -*-
"""SSC 通用质量抽检与整改服务（Phase 2B，§8.9）。

口径:
  · service_quality_plan 是通用配置；抽检/整改复用 tasks（review/quality_inspection/
    rectification）与 service_event(qa_result/rectified)，不建质检汇总表；
  · 抽样：random / risk_stratified / 确定性兜底 llm_risk（AI 排序 TODO，不直接判结论），
    抽样条件与种子快照写入任务 inputs，幂等键 qa:{plan_id}:{source_type}:{source_id}:{cycle_no}；
  · 质检结果只追加/纠正留痕（outputs.inspection_result + inspection_history）；
  · 不合格生成整改任务（due_at = now + rectification_hours），通过 Adapter 钩子写域
    finding/审计；SSC 不改域单据状态；
  · 整改完成写 service_event(rectified) 并关闭整改任务，按需生成新周期复检任务。
"""
from __future__ import annotations

import json
import logging
import math
import random
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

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

from meta.services import shared_service_sla_service as sla
from meta.services import shared_service_task_service as task_svc
from meta.services.shared_service_catalog_service import (
    get_catalog_item,
    get_queue,
    list_queues,
)
from meta.services.shared_service_common import (
    TASK_TERMINAL_STATUSES,
    VALID_REQUEST_MODES,  # noqa: F401 - 统一枚举来源
    fail,
    parse_json_value,
)

PLAN_TABLE = 'service_quality_plans'
VALID_SAMPLE_METHODS = ('random', 'risk_stratified', 'llm_risk')
VALID_INSPECTION_MODES = ('manual', 'auto', 'hybrid')
logger = logging.getLogger(__name__)
AUTO_INSPECTORS = ('auto', 'rule', 'system')
VALID_RESULTS = ('pass', 'fail')
TERMINAL_PLACEHOLDERS = ', '.join('?' for _ in TASK_TERMINAL_STATUSES)


# ── 时间/校验小工具 ──────────────────────────────────────────────────────────
def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace('T', ' ')
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip().replace('T', ' ')
    try:
        return datetime.strptime(text[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        try:
            return datetime.strptime(text[:10], '%Y-%m-%d')
        except ValueError:
            return None


def _fmt_dt(value: datetime) -> str:
    return value.strftime('%Y-%m-%d %H:%M:%S')


def _num_or_none(value: Any, key: str) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        fail('ssc_validation_error', '%s 必须为数字' % key)


def _int_or_none(value: Any, key: str) -> Optional[int]:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        fail('ssc_validation_error', '%s 必须为整数' % key)


def _bool_int(value: Any, default: bool = True) -> int:
    if value in (None, ''):
        return 1 if default else 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if int(value) != 0 else 0
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'y'):
        return 1
    if text in ('0', 'false', 'no', 'off', 'n'):
        return 0
    return 1 if default else 0


def _ensure_table(ds) -> None:
    if not table_exists(ds, PLAN_TABLE):
        fail('ssc_schema_missing', '缺少 service_quality_plans 表（请先执行 v615 迁移）', 500)


def _validate_plan(data: Dict[str, Any], *, creating: bool) -> None:
    if creating:
        for key in ('code', 'name', 'catalog_item_id', 'provider_org_id',
                    'effective_from', 'effective_to'):
            if data.get(key) in (None, ''):
                fail('ssc_validation_error', '质检计划 %s 必填' % key)
    for key, allowed in (('sample_method', VALID_SAMPLE_METHODS),
                         ('inspection_mode', VALID_INSPECTION_MODES)):
        if data.get(key) is not None and data.get(key) not in allowed:
            fail('ssc_validation_error', '%s 非法: %s' % (key, data.get(key)))
    ratio = _num_or_none(data.get('sample_ratio'), 'sample_ratio')
    if ratio is not None and (ratio <= 0 or ratio > 1):
        fail('ssc_validation_error', 'sample_ratio 必须在 (0, 1] 区间')
    size = _int_or_none(data.get('sample_size'), 'sample_size')
    if size is not None and size < 1:
        fail('ssc_validation_error', 'sample_size 必须 >= 1')
    if (data.get('sample_ratio') in (None, '')
            and data.get('sample_size') in (None, '')):
        fail('ssc_validation_error', 'sample_ratio 与 sample_size 至少填一个')
    hours = _int_or_none(data.get('rectification_hours'), 'rectification_hours')
    if hours is not None and hours < 1:
        fail('ssc_validation_error', 'rectification_hours 必须 >= 1')
    start = _parse_date(data.get('effective_from'))
    end = _parse_date(data.get('effective_to'))
    if data.get('effective_from') not in (None, '') and not start:
        fail('ssc_validation_error', 'effective_from 日期格式非法')
    if data.get('effective_to') not in (None, '') and not end:
        fail('ssc_validation_error', 'effective_to 日期格式非法')
    if start and end and end < start:
        fail('ssc_validation_error', 'effective_to 不可早于 effective_from')


def _normalize_plan_payload(data: Dict[str, Any], *, creating: bool) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if creating:
        payload['sample_method'] = data.get('sample_method') or 'random'
        payload['inspection_mode'] = data.get('inspection_mode') or 'manual'
        payload['rectification_hours'] = _int_or_none(
            data.get('rectification_hours'), 'rectification_hours') or 24
        payload['active'] = _bool_int(data.get('active'), default=True)
    for key, value in (data or {}).items():
        if key in ('code', 'name'):
            payload[key] = str(value).strip() if value is not None else None
        elif key in ('catalog_item_id', 'provider_org_id', 'sample_size',
                     'rectification_hours'):
            payload[key] = _int_or_none(value, key)
        elif key == 'sample_ratio':
            payload[key] = _num_or_none(value, key)
        elif key == 'checklist':
            if value in (None, ''):
                payload[key] = None
            elif isinstance(value, str):
                try:
                    json.loads(value)
                except ValueError:
                    fail('ssc_validation_error', 'checklist 必须为合法 JSON')
                payload[key] = value
            else:
                payload[key] = dumps_json(value)
        elif key == 'active':
            payload[key] = _bool_int(value, default=True)
        elif key in ('sample_method', 'inspection_mode', 'effective_from',
                     'effective_to', 'description'):
            payload[key] = value
    return payload


# ── 质检计划 CRUD ───────────────────────────────────────────────────────────
def _apply_plan_defaults(payload: Dict[str, Any]) -> Dict[str, Any]:
    """[DTBO-17 T5 batch2 2026-12-26] 服务入口补挂 apply_defaults（DEFAULT 规则）。

    sample_method / inspection_mode 默认值由 `service_quality_plan.yaml` 的
    `default_quality_plan_sample_method` / `default_quality_plan_inspection_mode`
    规则声明，替代原 2 处 `merged.setdefault(...)`；解析失败不阻断
    （`_normalize_plan_payload` 仍保留 `or` 兜底，行为等价）。
    """
    try:
        from meta.core.models import registry
        from meta.core.rule_executor import RuleEngine
        meta_obj = registry.get('service_quality_plan')
        if meta_obj is None:
            return payload
        data, _logs = RuleEngine().apply_defaults(meta_obj, payload)
        return data
    except Exception as exc:  # noqa: BLE001 - 默认值解析失败不阻断建单
        logger.warning('[ssc_quality] apply_defaults 失败（不阻断）: %s', exc)
        return payload


def create_plan(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    _ensure_table(ds)
    merged = _apply_plan_defaults(dict(data or {}))
    _validate_plan(merged, creating=True)
    if fetch_one(ds, 'SELECT id FROM %s WHERE code = ?' % PLAN_TABLE,
                 (merged['code'],), PLAN_TABLE):
        fail('ssc_duplicate_code', '质检计划编码已存在: %s' % merged['code'], 409)
    payload = _normalize_plan_payload(merged, creating=True)
    plan_id = insert_row(ds, PLAN_TABLE, payload)
    row = get_plan(ds, plan_id)
    audit(ds, 'service_quality_plan', plan_id, 'create', after=row, actor=actor)
    return row


def update_plan(ds, plan_id: Any, data: Dict[str, Any],
                actor: Any = None) -> Dict[str, Any]:
    _ensure_table(ds)
    before = get_plan(ds, plan_id)
    candidate = dict(before)
    candidate.update(data or {})
    _validate_plan(candidate, creating=False)
    payload = _normalize_plan_payload(data or {}, creating=False)
    if payload:
        update_row(ds, PLAN_TABLE, int(before['id']), payload)
    after = get_plan(ds, plan_id)
    audit(ds, 'service_quality_plan', int(before['id']), 'update',
          before=before, after=after, actor=actor)
    return after


def get_plan(ds, plan_id: Any) -> Dict[str, Any]:
    _ensure_table(ds)
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % PLAN_TABLE,
                    (int(plan_id),), PLAN_TABLE)
    if not row:
        fail('ssc_quality_plan_not_found', '质检计划不存在: %s' % plan_id, 404)
    return row


def list_plans(ds, *, active_only: bool = False) -> List[Dict[str, Any]]:
    if not table_exists(ds, PLAN_TABLE):
        return []
    sql = 'SELECT * FROM %s' % PLAN_TABLE
    if active_only:
        sql += ' WHERE active = 1'
    sql += ' ORDER BY id ASC'
    return fetch_all(ds, sql, (), PLAN_TABLE)


def set_plan_active(ds, plan_id: Any, active: bool, actor: Any = None) -> Dict[str, Any]:
    return update_plan(ds, plan_id, {'active': bool(active)}, actor=actor)


def _ensure_plan_effective(plan: Dict[str, Any], today: date) -> None:
    if not int(plan.get('active') or 0):
        fail('ssc_quality_plan_inactive', '质检计划未启用: %s' % plan.get('code'), 409)
    start = _parse_date(plan.get('effective_from'))
    end = _parse_date(plan.get('effective_to'))
    if not start or not end:
        fail('ssc_validation_error', '质检计划生效期非法')
    if today < start or today > end:
        fail('ssc_quality_plan_out_of_effective_window',
             '质检计划不在生效期内（%s ~ %s）' % (start, end), 409)


# ── 抽样 ────────────────────────────────────────────────────────────────────
def _sample_size(plan: Dict[str, Any], total: int,
                 override: Optional[int] = None) -> int:
    if override is not None:
        size = int(override)
    elif plan.get('sample_size') not in (None, ''):
        size = int(plan['sample_size'])
    else:
        ratio = float(plan.get('sample_ratio') or 0)
        size = max(1, int(math.ceil(total * ratio))) if total else 0
    if total <= 0:
        return 0
    return max(1, min(total, size))


def _risk_score(candidate: Dict[str, Any]) -> float:
    amount = candidate.get('amount')
    try:
        amount = float(amount or 0)
    except (TypeError, ValueError):
        amount = 0.0
    risk_tags = candidate.get('risk_tags') or []
    return amount + len(risk_tags) * 1000.0


def _select_candidates(plan: Dict[str, Any], candidates: List[Dict[str, Any]],
                       *, seed: int = 42, sample_size: Optional[int] = None
                       ) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    method = str(plan.get('sample_method') or 'random')
    total = len(candidates)
    size = _sample_size(plan, total, sample_size)
    snapshot: Dict[str, Any] = {
        'sample_method': method,
        'seed': int(seed),
        'sample_size': size,
        'sample_ratio': plan.get('sample_ratio'),
        'candidates_total': total,
    }
    if not candidates or size <= 0:
        return [], snapshot
    if method == 'random':
        pool = sorted(candidates, key=lambda item: str(item.get('source_id')))
        random.Random(int(seed)).shuffle(pool)
        selected = pool[:size]
        snapshot['condition'] = {'order': 'sorted_by_source_id_then_shuffle'}
        return selected, snapshot
    # risk_stratified / llm_risk：风险得分排序（llm_risk 的 LLM 排序暂缓，确定性兜底）
    ranked = sorted(candidates, key=lambda item: (
        -_risk_score(item), str(item.get('source_type')), str(item.get('source_id'))))
    selected = ranked[:size]
    snapshot['condition'] = {'order': 'risk_score_desc_then_source_id'}
    if method == 'llm_risk':
        snapshot['llm_risk_fallback'] = 'deterministic_risk_score'
    snapshot['top_scores'] = [
        {'source_id': item.get('source_id'), 'score': _risk_score(item)}
        for item in ranked[:min(len(ranked), max(size, 5))]
    ]
    return selected, snapshot


def _derive_candidates(ds, plan: Dict[str, Any], catalog: Dict[str, Any],
                       source_type: Optional[str] = None) -> List[Dict[str, Any]]:
    if not table_exists(ds, 'tasks'):
        return []
    item_id = int(plan['catalog_item_id'])
    resolved_type = source_type or catalog.get('source_object_type') or (
        'service_request' if catalog.get('request_mode') == 'service_request'
        else 'expense_claim')
    rows = fetch_all(
        ds,
        "SELECT * FROM tasks WHERE status = 'done' AND doc_ref_type = ? "
        "AND origin_key LIKE 'ssc:%' AND task_kind NOT IN "
        "('quality_inspection', 'rectification') ORDER BY created_at ASC",
        (resolved_type,), 'tasks')
    latest: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        meta = parse_json(row.get('meta'), {}) or {}
        if meta.get('catalog_item_id') is not None:
            try:
                if int(meta['catalog_item_id']) != item_id:
                    continue
            except (TypeError, ValueError):
                continue
        elif catalog.get('default_queue_id') is not None:
            # 无目录快照旧任务：按任务队列归属兜底
            pass
        latest[str(row.get('doc_ref_id') or row.get('id'))] = row
    candidates: List[Dict[str, Any]] = []
    for source_id, row in latest.items():
        meta = parse_json(row.get('meta'), {}) or {}
        inputs = parse_json(row.get('inputs'), {}) or {}
        candidates.append({
            'source_type': resolved_type,
            'source_id': source_id,
            'source_task_id': row.get('id'),
            'created_at': row.get('created_at'),
            'amount': meta.get('amount') if meta.get('amount') is not None else inputs.get('amount'),
            'risk_tags': meta.get('risk_tags') or inputs.get('risk_tags') or [],
            'requester_org_id': meta.get('requester_org_id') or inputs.get('requester_org_id'),
            'provider_org_id': meta.get('provider_org_id') or inputs.get('provider_org_id'),
        })
    candidates.sort(key=lambda item: str(item['source_id']))
    return candidates


def _queue_for_plan(ds, plan: Dict[str, Any], catalog: Dict[str, Any]) -> Dict[str, Any]:
    queues = list_queues(ds, provider_org_id=int(plan['provider_org_id']),
                         active_only=True)
    if not queues:
        fail('ssc_no_available_queue',
             '质检计划承接组织无可用队列: %s' % plan.get('provider_org_id'), 409)
    default_id = catalog.get('default_queue_id')
    if default_id is not None:
        for queue in queues:
            if int(queue['id']) == int(default_id):
                return queue
    return queues[0]


def trigger_sampling(ds, plan_id: Optional[Any] = None, *,
                     actor: Any = None,
                     today: Any = None,
                     seed: int = 42,
                     sample_size: Optional[int] = None,
                     cycle_no: int = 1,
                     source_type: Optional[str] = None,
                     source_ids: Optional[List[Any]] = None,
                     explicit_candidates: Optional[List[Dict[str, Any]]] = None
                     ) -> Dict[str, Any]:
    """按计划触发抽检：生成幂等的 quality_inspection 任务（task_kind=quality_inspection）。"""
    _ensure_table(ds)
    plan = get_plan(ds, plan_id)
    today_date = _parse_date(today) or date.today()
    _ensure_plan_effective(plan, today_date)
    catalog = get_catalog_item(ds, plan['catalog_item_id'])
    queue = _queue_for_plan(ds, plan, catalog)
    resolved_type = source_type or catalog.get('source_object_type') or (
        'service_request' if catalog.get('request_mode') == 'service_request'
        else 'expense_claim')
    if explicit_candidates is not None:
        candidates = [dict(item) for item in explicit_candidates]
    else:
        candidates = _derive_candidates(ds, plan, catalog, resolved_type)
    if source_ids:
        wanted = {str(item) for item in source_ids}
        candidates = [item for item in candidates
                      if str(item.get('source_id')) in wanted]
    selected, snapshot = _select_candidates(
        plan, candidates, seed=seed, sample_size=sample_size)
    cycle = max(1, int(cycle_no or 1))
    checklist = parse_json_value(plan.get('checklist'), []) or []
    results: List[Dict[str, Any]] = []
    for candidate in selected:
        src_type = str(candidate.get('source_type') or resolved_type)
        src_id = str(candidate.get('source_id'))
        origin = 'qa:%s:%s:%s:%s' % (plan['id'], src_type, src_id, cycle)
        existing = fetch_one(ds, 'SELECT * FROM tasks WHERE origin_key = ?',
                             (origin,), 'tasks')
        if existing:
            results.append({
                'task': existing, 'task_id': existing['id'], 'created': False,
                'origin_key': origin, 'source_type': src_type,
                'source_id': src_id, 'cycle_no': cycle,
            })
            continue
        task_result = task_svc.open_work(
            ds,
            source_type=src_type,
            source_id=src_id,
            catalog_item=catalog,
            queue_id=queue['id'],
            requester_org_id=candidate.get('requester_org_id'),
            provider_org_id=int(plan['provider_org_id']),
            title='质检抽检 %s#%s（计划 %s）' % (src_type, src_id, plan.get('code')),
            cycle_no=1,
            task_kind='quality_inspection',
            priority='high' if str(plan.get('sample_method')) != 'random' else None,
            amount=candidate.get('amount'),
            risk_tags=candidate.get('risk_tags') or [],
            inputs={
                'qa_plan_id': plan['id'],
                'qa_cycle_no': cycle,
                'qa_sample_method': plan.get('sample_method'),
                'qa_sample_seed': int(seed),
                'qa_sampling_snapshot': snapshot,
                'inspection_mode': plan.get('inspection_mode') or 'manual',
                'checklist': checklist,
                'source_task_id': candidate.get('source_task_id'),
                'source_type': src_type,
                'source_id': src_id,
                'rectification_hours': plan.get('rectification_hours') or 24,
            },
            origin_key=origin,
            actor=actor,
        )
        results.append({
            'task': task_result['task'],
            'task_id': task_result['task_id'],
            'created': task_result['created'],
            'origin_key': origin,
            'source_type': src_type,
            'source_id': src_id,
            'cycle_no': cycle,
            'milestones': task_result.get('milestones') or [],
        })
    return {
        'plan_id': plan['id'],
        'plan_code': plan.get('code'),
        'sample_method': plan.get('sample_method'),
        'inspection_mode': plan.get('inspection_mode'),
        'seed': int(seed),
        'cycle_no': cycle,
        'candidates_total': len(candidates),
        'selected_count': len(selected),
        'snapshot': snapshot,
        'tasks': results,
        'created_count': sum(1 for item in results if item['created']),
    }


# ── 质检结果与整改 ───────────────────────────────────────────────────────────
def _normalize_result_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        fail('ssc_validation_error', '质检结果必须为对象')
    result = payload.get('result')
    if result not in VALID_RESULTS:
        fail('ssc_validation_error', "质检结果 result 必须为 'pass' 或 'fail'")
    normalized: Dict[str, Any] = {
        'result': result,
        'score': _num_or_none(payload.get('score'), 'score'),
        'failed_points': list(payload.get('failed_points') or []),
        'evidence_refs': list(payload.get('evidence_refs') or []),
        'inspector_type': str(payload.get('inspector_type') or 'human'),
        'recorded_at': now_str(),
    }
    if payload.get('model_version'):
        normalized['model_version'] = str(payload.get('model_version'))
    if payload.get('reason'):
        normalized['reason'] = str(payload.get('reason'))
    return normalized


def record_inspection_result(ds, task_id: Any, result_payload: Dict[str, Any],
                             actor: Any = None) -> Dict[str, Any]:
    task = task_svc.get_task(ds, task_id)
    if task.get('task_kind') != 'quality_inspection':
        fail('ssc_invalid_task_kind', '任务不是质检任务: %s' % task.get('task_kind'), 409)
    normalized = _normalize_result_payload(result_payload)
    outputs = parse_json(task.get('outputs'), {}) or {}
    history = list(outputs.get('inspection_history') or [])
    history.append(dict(normalized, actor=str(actor) if actor is not None else None))
    outputs['inspection_result'] = normalized
    outputs['inspection_history'] = history
    now = now_str()
    ds.execute('UPDATE tasks SET outputs = ?, updated_at = ? WHERE id = ?',
               (dumps_json(outputs), now, str(task_id)))
    manual = normalized['inspector_type'] not in AUTO_INSPECTORS
    sla.write_event(
        ds, subject_type='task', subject_id=str(task_id),
        event_type='qa_result', actor=actor,
        payload={'inspection_result': normalized,
                 'history_index': len(history) - 1},
        idempotency_key='qa:result:%s:%s' % (task_id, len(history) - 1),
        outcome_reason_code='qa_pass' if normalized['result'] == 'pass' else 'qa_fail',
        manual_intervention=manual, touchless=not manual)
    after = task_svc.get_task(ds, task_id)
    audit(ds, 'task', str(task_id), 'qa_result', before=task, after=after, actor=actor)
    return {'task_id': str(task_id), 'inspection_result': normalized,
            'outputs': outputs, 'task': after}


def _create_rectification_task(ds, plan: Dict[str, Any], catalog: Dict[str, Any],
                               inspection_task: Dict[str, Any],
                               result_payload: Dict[str, Any],
                               actor: Any = None) -> Dict[str, Any]:
    origin = 'rect:%s:%s' % (plan['id'], inspection_task['id'])
    existing = fetch_one(ds, 'SELECT * FROM tasks WHERE origin_key = ?',
                         (origin,), 'tasks')
    if existing:
        return {'task': existing, 'task_id': existing['id'], 'created': False,
                'origin_key': origin}
    queue = _queue_for_plan(ds, plan, catalog)
    hours = int(plan.get('rectification_hours') or 24)
    inputs = parse_json(inspection_task.get('inputs'), {}) or {}
    result = task_svc.open_work(
        ds,
        source_type=str(inspection_task.get('doc_ref_type')),
        source_id=inspection_task.get('doc_ref_id'),
        catalog_item=catalog,
        queue_id=queue['id'],
        requester_org_id=inputs.get('requester_org_id'),
        provider_org_id=int(plan['provider_org_id']),
        title='质检整改 %s#%s（计划 %s）' % (
            inspection_task.get('doc_ref_type'),
            inspection_task.get('doc_ref_id'), plan.get('code')),
        cycle_no=1,
        task_kind='rectification',
        priority='high',
        inputs={
            'qa_plan_id': plan['id'],
            'inspection_task_id': inspection_task['id'],
            'rectification_of': inspection_task['id'],
            'failed_points': result_payload.get('failed_points') or [],
            'inspection_result': result_payload,
            'rectification_hours': hours,
            'source_type': inspection_task.get('doc_ref_type'),
            'source_id': inspection_task.get('doc_ref_id'),
            'requester_org_id': inputs.get('requester_org_id'),
        },
        origin_key=origin,
        actor=actor,
    )
    due_at = _fmt_dt(datetime.now() + timedelta(hours=hours))
    ds.execute('UPDATE tasks SET due_at = ?, updated_at = ? WHERE id = ?',
               (due_at, now_str(), str(result['task_id'])))
    hook_result = None
    try:
        from meta.services.shared_service_adapter import get_adapter
        adapter = get_adapter(str(inspection_task.get('doc_ref_type') or ''))
        if adapter is not None:
            hook_result = adapter.on_quality_issue(
                ds, inspection_task.get('doc_ref_id'),
                plan_id=plan['id'],
                inspection_task_id=inspection_task['id'],
                rectification_task_id=result['task_id'],
                result_payload=result_payload,
                actor=actor)
    except Exception:  # noqa: BLE001 - 域钩子可选，不阻断质量任务生成
        hook_result = {'recorded': False, 'reason': 'adapter_hook_failed'}
    task_row = task_svc.get_task(ds, result['task_id'])
    return {'task': task_row, 'task_id': result['task_id'],
            'created': result['created'], 'origin_key': origin,
            'due_at': due_at, 'hook': hook_result}


def complete_inspection(ds, task_id: Any, result_payload: Dict[str, Any],
                        actor: Any = None, auto_rectify: bool = True) -> Dict[str, Any]:
    """完成质检：记录结果 → 关闭质检任务 → 不合格自动生成整改任务。"""
    task = task_svc.get_task(ds, task_id)
    if task.get('task_kind') != 'quality_inspection':
        fail('ssc_invalid_task_kind', '任务不是质检任务: %s' % task.get('task_kind'), 409)
    if task['status'] in TASK_TERMINAL_STATUSES:
        outputs = parse_json(task.get('outputs'), {}) or {}
        inputs = parse_json(task.get('inputs'), {}) or {}
        rect = None
        plan_id = inputs.get('qa_plan_id')
        if plan_id is not None:
            rect_task = fetch_one(
                ds, 'SELECT * FROM tasks WHERE origin_key = ?',
                ('rect:%s:%s' % (plan_id, task_id),), 'tasks')
            if rect_task:
                rect = {'task': rect_task, 'task_id': rect_task['id'],
                        'created': False}
        return {'closed': False, 'already_completed': True, 'task': task,
                'inspection_result': outputs.get('inspection_result'),
                'rectification': rect}
    recorded = record_inspection_result(ds, task_id, result_payload, actor=actor)
    normalized = recorded['inspection_result']
    manual = normalized['inspector_type'] not in AUTO_INSPECTORS
    result = normalized['result']
    closed = task_svc.close_work(
        ds, source_type=str(task.get('doc_ref_type')),
        source_id=task.get('doc_ref_id'), task_id=task_id,
        task_kind='quality_inspection', outcome='qa_' + result,
        outcome_reason_code='qa_pass' if result == 'pass' else 'qa_fail',
        manual_intervention=manual, actor=actor,
        payload={'inspection_result': normalized,
                 'inspection_history': recorded['outputs'].get('inspection_history')})
    rectification = None
    if result == 'fail' and auto_rectify:
        inputs = parse_json(task.get('inputs'), {}) or {}
        plan_id = inputs.get('qa_plan_id')
        if plan_id is not None:
            plan = get_plan(ds, plan_id)
            catalog = get_catalog_item(ds, plan['catalog_item_id'])
            rectification = _create_rectification_task(
                ds, plan, catalog, task_svc.get_task(ds, task_id),
                normalized, actor=actor)
    return {
        'closed': closed.get('closed', False),
        'already_completed': False,
        'task': closed.get('task'),
        'inspection_result': normalized,
        'rectification': rectification,
    }


def complete_rectification(ds, task_id: Any, *,
                           resolution: str = 'rectified',
                           actor: Any = None,
                           recheck: bool = False,
                           seed: int = 42,
                           manual_intervention: bool = True) -> Dict[str, Any]:
    """关闭整改任务：写 rectified 事件 + 域 Adapter 回调 + 可选新周期复检。"""
    task = task_svc.get_task(ds, task_id)
    if task.get('task_kind') != 'rectification':
        fail('ssc_invalid_task_kind', '任务不是整改任务: %s' % task.get('task_kind'), 409)
    if task['status'] in TASK_TERMINAL_STATUSES:
        return {'closed': False, 'already_completed': True, 'task': task,
                'recheck': None}
    inputs = parse_json(task.get('inputs'), {}) or {}
    closed = task_svc.close_work(
        ds, source_type=str(task.get('doc_ref_type')),
        source_id=task.get('doc_ref_id'), task_id=task_id,
        task_kind='rectification', outcome='rectified',
        outcome_reason_code=resolution or 'rectified',
        manual_intervention=manual_intervention, actor=actor,
        payload={'resolution': resolution,
                 'inspection_task_id': inputs.get('inspection_task_id')})
    sla.write_event(
        ds, subject_type='task', subject_id=str(task_id),
        event_type='rectified', actor=actor,
        payload={'resolution': resolution,
                 'plan_id': inputs.get('qa_plan_id'),
                 'inspection_task_id': inputs.get('inspection_task_id')},
        idempotency_key='ssc:rectified:%s' % task_id,
        outcome_reason_code=resolution or 'rectified',
        manual_intervention=manual_intervention,
        touchless=not manual_intervention)
    hook_result = None
    try:
        from meta.services.shared_service_adapter import get_adapter
        adapter = get_adapter(str(task.get('doc_ref_type') or ''))
        if adapter is not None:
            hook_result = adapter.on_rectification_closed(
                ds, task.get('doc_ref_id'),
                plan_id=inputs.get('qa_plan_id'),
                inspection_task_id=inputs.get('inspection_task_id'),
                rectification_task_id=str(task_id),
                resolution=resolution, actor=actor)
    except Exception:  # noqa: BLE001
        hook_result = {'recorded': False, 'reason': 'adapter_hook_failed'}
    recheck_result = None
    plan_id = inputs.get('qa_plan_id')
    if recheck and plan_id is not None:
        existing = fetch_one(
            ds, 'SELECT COUNT(*) AS cnt FROM tasks WHERE task_kind = ? '
            'AND doc_ref_type = ? AND doc_ref_id = ? AND origin_key LIKE ?',
            ('quality_inspection', str(task.get('doc_ref_type')),
             str(task.get('doc_ref_id')), 'qa:%s:%%' % plan_id), 'tasks')
        next_cycle = int((existing or {}).get('cnt') or 0) + 1
        recheck_result = trigger_sampling(
            ds, plan_id, actor=actor, seed=seed, cycle_no=next_cycle,
            source_type=str(task.get('doc_ref_type')),
            source_ids=[task.get('doc_ref_id')])
    return {
        'closed': closed.get('closed', False),
        'already_completed': False,
        'task': closed.get('task'),
        'resolution': resolution,
        'hook': hook_result,
        'recheck': recheck_result,
    }


__all__ = [
    'complete_inspection', 'complete_rectification', 'create_plan', 'get_plan',
    'list_plans', 'record_inspection_result', 'set_plan_active',
    'trigger_sampling', 'update_plan',
]
