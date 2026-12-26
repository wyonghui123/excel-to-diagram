# -*- coding: utf-8 -*-
"""HCM B3 绩效管理配置与评审生成（performance_admin_service）。

依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §14.1–14.3 / §17.1 / §17.3
- 模板 / 分区 / 周期 创建与状态动作（apply_state CAS）；
- 模板启用校验（D08/D10/D34 §14.3）；
- `generate_reviews` 批量生成评审 + 快照 + items + 锁定目标（I1 幂等）；
- `add_item` / `remove_item`（D29 早期窗口）；
- `_lock_goals_for_items` 是 `goals.is_locked` 唯一写者；
- `allocate_business_no` 是 GOAL/PR/CAL 取号唯一入口（number_sequences）。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.performance_score import PerformanceError

logger = logging.getLogger(__name__)

TEMPLATE_TABLE = 'performance_templates'
SECTION_TABLE = 'performance_template_sections'
CYCLE_TABLE = 'performance_cycles'
REVIEW_TABLE = 'performance_reviews'
ITEM_TABLE = 'performance_review_items'
RATING_TABLE = 'performance_review_ratings'

TEMPLATE_TYPES = ('ANNUAL', 'SEMI_ANNUAL', 'QUARTERLY', 'PROBATION', 'PROJECT', 'CUSTOM')
CALC_METHODS = ('WEIGHTED_AVERAGE', 'MANUAL')
SECTION_TYPES = ('GOAL', 'COMPETENCY', 'SUMMARY')
ITEM_TYPES = ('GOAL', 'COMPETENCY')
ITEM_EDITABLE_STATUSES = ('DRAFT', 'SELF_EVAL', 'MANAGER_EVAL')


def _now() -> str:
    from meta.core.coercion import now_str
    return now_str()


def _today() -> str:
    return date.today().strftime('%Y-%m-%d')


def _tenant_scoped_rows(ds, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    return list(tenant_scoped_query(ds, sql, tuple(params or ())))


def _tenant_scoped_one(ds, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_rows(ds, sql, params)
    return rows[0] if rows else None


def _emit(ds, object_type: str, record_id: int, event_type: str,
          changes: Dict[str, Any]) -> None:
    try:
        from meta.core.change_event_emitter import ChangeEventEmitter
        ChangeEventEmitter(ds, object_type).emit(int(record_id), event_type, changes)
    except Exception:  # noqa: BLE001
        pass


def _allocate_or_fallback(ds, key: str, table: str, field: str) -> str:
    from meta.services.document_number_service import DocumentNumberService
    from meta.core.number_sequence_engine import (
        NumberSequenceEngine, NumberSequenceError)
    svc = DocumentNumberService(ds)
    config = svc.load_sequence_config(key)
    if config:
        try:
            return NumberSequenceEngine(ds).allocate(
                dict(config), {}, {'created_at': _now()})
        except NumberSequenceError as exc:
            raise PerformanceError('PERF_NUMBER_ALLOCATE_FAILED', str(exc), 500)
    # 序列缺失时的最后回落（仅本地尾部递增，不承诺跨环境一致）
    prefix = key + '-'
    row = _tenant_scoped_one(ds,
               'SELECT {0} AS no FROM {1} WHERE {0} LIKE ? ORDER BY {0} DESC LIMIT 1'
               .format(field, table), (prefix + '%',))
    seq = 1
    if row and row.get('no'):
        tail = str(row['no']).rsplit('-', 1)[-1]
        if tail.isdigit():
            seq = int(tail) + 1
    return '%s%05d' % (prefix, seq)


def allocate_business_no(ds, key: str) -> str:
    """编号唯一取号入口（GOAL / PR / CAL）。必须在业务事务外调用。"""
    key = str(key or '').upper()
    mapping = {
        'GOAL': ('goals', 'goal_no'),
        'PR': ('performance_reviews', 'review_no'),
        'CAL': ('calibration_sessions', 'session_no'),
    }
    if key not in mapping:
        raise PerformanceError('PERF_SEQUENCE_UNKNOWN', '未知编号序列: %s' % key, 422)
    table, field = mapping[key]
    return _allocate_or_fallback(ds, key, table, field)


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def _must_template(ds, template_id: Any) -> Dict[str, Any]:
    row = _tenant_scoped_one(ds, 'SELECT * FROM performance_templates WHERE id = ?',
               (int(template_id),))
    if not row:
        raise PerformanceError('PERF_TEMPLATE_NOT_FOUND', '评估模板不存在', 404)
    return row


def _apply_template_defaults(payload: Dict[str, Any]) -> Dict[str, Any]:
    """[DTBO-17 T5 batch4 2026-12-26] 服务入口补挂 apply_defaults（DEFAULT 规则）。

    template_type / calc_method 默认值由 `performance_template.yaml` 的
    `default_performance_template_type` / `default_performance_template_calc_method`
    规则声明，替代原 2 处 `payload.setdefault(...)`；解析失败时回退原默认值
    （行为等价）。
    """
    try:
        from meta.core.models import registry
        from meta.core.rule_executor import RuleEngine
        meta_obj = registry.get('performance_template')
        if meta_obj is None:
            raise RuntimeError('registry 未加载 performance_template')
        data, _logs = RuleEngine().apply_defaults(meta_obj, payload)
        return data
    except Exception as exc:  # noqa: BLE001 - 默认值解析失败不阻断建单
        logger.warning('[performance] apply_defaults 失败（回退默认值）: %s', exc)
        payload.setdefault('template_type', 'ANNUAL')
        payload.setdefault('calc_method', 'WEIGHTED_AVERAGE')
        return payload


def _validate_template_payload(ds, payload: Dict[str, Any]) -> None:
    if str(payload.get('template_type') or '') not in TEMPLATE_TYPES:
        raise PerformanceError('PERF_TEMPLATE_TYPE_INVALID', 'template_type 非法', 422)
    if str(payload.get('calc_method') or '') not in CALC_METHODS:
        raise PerformanceError('PERF_CALC_METHOD_INVALID', 'calc_method 非法', 422)
    scale_id = payload.get('scale_id')
    if scale_id in (None, ''):
        raise PerformanceError('PERF_SCALE_REQUIRED', '模板必须绑定评分量表', 422)
    scale = _tenant_scoped_one(ds, 'SELECT * FROM rating_scales WHERE id = ?', (int(scale_id),))
    if not scale:
        raise PerformanceError('PERF_SCALE_NOT_FOUND', '评分量表不存在', 422)


def create_template(ds, data: Dict[str, Any],
                    actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = dict(data or {})
    code = str(payload.get('code') or '').strip()
    name = str(payload.get('name') or '').strip()
    if not code:
        raise PerformanceError('PERF_TEMPLATE_CODE_REQUIRED', '模板编码必填', 422)
    if not name:
        raise PerformanceError('PERF_TEMPLATE_NAME_REQUIRED', '模板名称必填', 422)
    if _tenant_scoped_one(ds, 'SELECT id FROM performance_templates WHERE code = ?', (code,)):
        raise PerformanceError('PERF_TEMPLATE_CODE_DUPLICATE', '模板编码已存在', 409)
    payload = _apply_template_defaults(payload)
    _validate_template_payload(ds, payload)
    now = _now()
    with ds.transaction():
        new_id = ds.insert(TEMPLATE_TABLE, {
            'code': code,
            'name': name,
            'description': payload.get('description'),
            'template_type': payload['template_type'],
            'scale_id': int(payload['scale_id']),
            'calc_method': payload['calc_method'],
            'is_self_eval_enabled': int(payload.get('is_self_eval_enabled', 1)),
            'is_participant_enabled': int(payload.get('is_participant_enabled', 0)),
            'is_approval_required': int(payload.get('is_approval_required', 0)),
            'is_employee_ack_required': int(payload.get('is_employee_ack_required', 1)),
            'status': 'DRAFT',
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, 'performance_template', int(new_id), 'template_created', {'code': code})
    return _must_template(ds, new_id)


def update_template(ds, template_id: Any, data: Dict[str, Any],
                    actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    tpl = _must_template(ds, template_id)
    if tpl.get('status') != 'DRAFT':
        raise PerformanceError('PERF_TEMPLATE_IMMUTABLE',
                               '仅草稿模板可编辑（启用/归档后不可改）', 409)
    payload = dict(data or {})
    merged = {
        'template_type': payload.get('template_type', tpl.get('template_type')),
        'calc_method': payload.get('calc_method', tpl.get('calc_method')),
        'scale_id': payload.get('scale_id', tpl.get('scale_id')),
    }
    _validate_template_payload(ds, merged)
    changes: Dict[str, Any] = {}
    for field in ('name', 'description', 'template_type', 'scale_id', 'calc_method'):
        if field in payload:
            changes[field] = payload[field]
            if field == 'scale_id' and changes[field] not in (None, ''):
                changes[field] = int(changes[field])
    for field in ('is_self_eval_enabled', 'is_participant_enabled',
                  'is_approval_required', 'is_employee_ack_required'):
        if field in payload:
            changes[field] = int(bool(payload[field]))
    if 'code' in payload and payload['code'] != tpl.get('code'):
        code = str(payload['code'] or '').strip()
        if _tenant_scoped_one(ds, 'SELECT id FROM performance_templates WHERE code = ? AND id != ?',
                (code, int(tpl['id']))):
            raise PerformanceError('PERF_TEMPLATE_CODE_DUPLICATE', '模板编码已存在', 409)
        changes['code'] = code
    if not changes:
        return tpl
    changes['updated_at'] = _now()
    with ds.transaction():
        ds.update(TEMPLATE_TABLE, int(tpl['id']), changes)
    return _must_template(ds, tpl['id'])


def _apply_state(ds, object_type: str, table: str, record: Dict[str, Any],
                 action: str, *, code_prefix: str,
                 extra_fields: Optional[Dict[str, Any]] = None,
                 reason_code: Optional[str] = None) -> Dict[str, Any]:
    from meta.core.state_action import apply_state
    from meta.core.transition_service import TransitionConflict
    try:
        apply_state(ds, object_type, table, action, int(record['id']),
                    extra_fields=dict(extra_fields or {}),
                    record=dict(record), reason_code=reason_code)
    except TransitionConflict as exc:
        if exc.code == 'E_TRANSITION_NOT_ALLOWED':
            raise PerformanceError('%s_INVALID_STATE' % code_prefix,
                                   '当前状态 %s 不允许 %s'
                                   % (record.get('status'), action), 409)
        raise PerformanceError('%s_INVALID_STATE' % code_prefix, str(exc), 409)
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % table, (int(record['id']),)) or record


def _validate_template_activation(ds, template: Dict[str, Any]) -> List[Dict[str, Any]]:
    scale_id = template.get('scale_id')
    rows = _tenant_scoped_rows(ds, 'SELECT * FROM rating_scale_levels WHERE scale_id = ? '
                     'ORDER BY sort_order ASC, id ASC', (int(scale_id),))
    if not rows:
        raise PerformanceError('PERF_SCALE_LEVEL_MISSING', '模板量表无可用档位', 422)
    sections = _tenant_scoped_rows(ds, 'SELECT * FROM performance_template_sections '
                         'WHERE template_id = ? ORDER BY sort_order ASC, id ASC',
                     (int(template['id']),))
    types = [str(s.get('section_type')) for s in sections]
    if len(types) != len(set(types)):
        raise PerformanceError('PERF_TEMPLATE_SECTION_DUPLICATE',
                               '同模板的分区类型必须唯一', 422)
    if types.count('SUMMARY') != 1:
        raise PerformanceError('PERF_TEMPLATE_SUMMARY_REQUIRED',
                               '模板必须且只能有 1 个 SUMMARY 分区', 422)
    weighted = [s for s in sections if s.get('section_type') != 'SUMMARY']
    if not weighted:
        raise PerformanceError('PERF_TEMPLATE_SECTION_REQUIRED',
                               '至少需要 1 个非 SUMMARY 分区', 422)
    total = 0.0
    for sec in weighted:
        weight = sec.get('weight')
        if weight in (None, ''):
            raise PerformanceError('PERF_SECTION_WEIGHT_REQUIRED',
                                   '非 SUMMARY 分区必须填写权重', 422)
        if float(weight) <= 0:
            raise PerformanceError('PERF_SECTION_WEIGHT_INVALID',
                                   '分区权重必须 > 0', 422)
        total += float(weight)
    if abs(total - 100.0) > 0.01:
        raise PerformanceError('PERF_TEMPLATE_WEIGHT_SUM_INVALID',
                               '非 SUMMARY 分区权重合计必须为 100（当前 %.2f）' % total, 422)
    for sec in sections:
        if sec.get('section_type') == 'SUMMARY':
            weight = sec.get('weight')
            if weight not in (None, '', 0) and float(weight) != 0:
                raise PerformanceError('PERF_SUMMARY_WEIGHT_INVALID',
                                       'SUMMARY 分区权重必须为空或 0', 422)
    return sections


def activate_template(ds, template_id: Any,
                      actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    tpl = _must_template(ds, template_id)
    if tpl.get('status') != 'DRAFT':
        raise PerformanceError('PERF_TEMPLATE_INVALID_STATE',
                               '仅草稿模板可启用', 409)
    _validate_template_activation(ds, tpl)
    updated = _apply_state(ds, 'performance_template', TEMPLATE_TABLE, tpl,
                           'activate', code_prefix='PERF_TEMPLATE')
    _emit(ds, 'performance_template', int(tpl['id']), 'template_activated', {})
    return updated


# ---------------------------------------------------------------------------
# 模板分区
# ---------------------------------------------------------------------------
def create_section(ds, template_id: Any, data: Dict[str, Any],
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    tpl = _must_template(ds, template_id)
    if tpl.get('status') != 'DRAFT':
        raise PerformanceError('PERF_TEMPLATE_IMMUTABLE', '仅草稿模板可维护分区', 409)
    payload = dict(data or {})
    section_type = str(payload.get('section_type') or '')
    if section_type not in SECTION_TYPES:
        raise PerformanceError('PERF_SECTION_TYPE_INVALID', 'section_type 非法', 422)
    if _tenant_scoped_one(ds, 'SELECT id FROM performance_template_sections '
                'WHERE template_id = ? AND section_type = ?',
            (int(tpl['id']), section_type)):
        raise PerformanceError('PERF_TEMPLATE_SECTION_DUPLICATE',
                               '同模板已存在该分区类型', 409)
    weight = payload.get('weight')
    if section_type == 'SUMMARY':
        if weight not in (None, '') and float(weight) != 0:
            raise PerformanceError('PERF_SUMMARY_WEIGHT_INVALID',
                                   'SUMMARY 分区权重必须为空或 0', 422)
        weight = None
    elif weight in (None, ''):
        raise PerformanceError('PERF_SECTION_WEIGHT_REQUIRED',
                               '非 SUMMARY 分区必须填写权重', 422)
    elif float(weight) <= 0:
        raise PerformanceError('PERF_SECTION_WEIGHT_INVALID', '分区权重必须 > 0', 422)
    now = _now()
    with ds.transaction():
        new_id = ds.insert(SECTION_TABLE, {
            'template_id': int(tpl['id']),
            'section_type': section_type,
            'name': payload.get('name') or {
                'GOAL': '目标', 'COMPETENCY': '能力', 'SUMMARY': '总体评语'}[section_type],
            'weight': float(weight) if weight not in (None, '') else None,
            'sort_order': int(payload.get('sort_order', 10) or 0),
            'is_required': int(payload.get('is_required', 1)),
            'is_visible_to_employee': int(payload.get('is_visible_to_employee', 1)),
            'description': payload.get('description'),
            'created_at': now,
            'updated_at': now,
        })
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % SECTION_TABLE, (int(new_id),)) \
        or {'id': new_id}


def update_section(ds, section_id: Any, data: Dict[str, Any],
                   actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    section = _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % SECTION_TABLE,
                   (int(section_id),))
    if not section:
        raise PerformanceError('PERF_SECTION_NOT_FOUND', '模板分区不存在', 404)
    tpl = _must_template(ds, section['template_id'])
    if tpl.get('status') != 'DRAFT':
        raise PerformanceError('PERF_TEMPLATE_IMMUTABLE', '仅草稿模板可维护分区', 409)
    payload = dict(data or {})
    changes: Dict[str, Any] = {}
    if 'weight' in payload:
        weight = payload.get('weight')
        if section.get('section_type') == 'SUMMARY':
            if weight not in (None, '') and float(weight) != 0:
                raise PerformanceError('PERF_SUMMARY_WEIGHT_INVALID',
                                       'SUMMARY 分区权重必须为空或 0', 422)
            changes['weight'] = None
        else:
            if weight in (None, '') or float(weight) <= 0:
                raise PerformanceError('PERF_SECTION_WEIGHT_INVALID',
                                       '分区权重必须 > 0', 422)
            changes['weight'] = float(weight)
    for field in ('name', 'description'):
        if field in payload:
            changes[field] = payload[field]
    for field in ('sort_order', 'is_required', 'is_visible_to_employee'):
        if field in payload:
            changes[field] = int(payload[field])
    if not changes:
        return section
    changes['updated_at'] = _now()
    with ds.transaction():
        ds.update(SECTION_TABLE, int(section['id']), changes)
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % SECTION_TABLE,
                (int(section['id']),)) or section


def delete_section(ds, section_id: Any,
                   actor: Optional[Dict[str, Any]] = None) -> bool:
    section = _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % SECTION_TABLE,
                   (int(section_id),))
    if not section:
        raise PerformanceError('PERF_SECTION_NOT_FOUND', '模板分区不存在', 404)
    tpl = _must_template(ds, section['template_id'])
    if tpl.get('status') != 'DRAFT':
        raise PerformanceError('PERF_TEMPLATE_IMMUTABLE', '仅草稿模板可维护分区', 409)
    with ds.transaction():
        ds.delete(SECTION_TABLE, int(section['id']))
    return True


# ---------------------------------------------------------------------------
# 周期
# ---------------------------------------------------------------------------
def _must_cycle(ds, cycle_id: Any) -> Dict[str, Any]:
    row = _tenant_scoped_one(ds, 'SELECT * FROM performance_cycles WHERE id = ?', (int(cycle_id),))
    if not row:
        raise PerformanceError('PERF_CYCLE_NOT_FOUND', '评估周期不存在', 404)
    return row


def create_cycle(ds, data: Dict[str, Any],
                 actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = dict(data or {})
    code = str(payload.get('code') or '').strip()
    name = str(payload.get('name') or '').strip()
    if not code or not name:
        raise PerformanceError('PERF_CYCLE_INVALID', '周期编码与名称必填', 422)
    if _tenant_scoped_one(ds, 'SELECT id FROM performance_cycles WHERE code = ?', (code,)):
        raise PerformanceError('PERF_CYCLE_CODE_DUPLICATE', '周期编码已存在', 409)
    cycle_type = str(payload.get('cycle_type') or 'ANNUAL')
    if cycle_type not in TEMPLATE_TYPES:
        raise PerformanceError('PERF_CYCLE_TYPE_INVALID', 'cycle_type 非法', 422)
    template_id = payload.get('template_id')
    if template_id in (None, ''):
        raise PerformanceError('PERF_TEMPLATE_REQUIRED', '周期必须绑定模板', 422)
    _must_template(ds, template_id)
    start = payload.get('period_start')
    end = payload.get('period_end')
    if str(start or '')[:10] > str(end or '')[:10] or not start or not end:
        raise PerformanceError('PERF_CYCLE_PERIOD_INVALID', '周期日期范围非法', 422)
    now = _now()
    with ds.transaction():
        new_id = ds.insert(CYCLE_TABLE, {
            'code': code,
            'name': name,
            'cycle_type': cycle_type,
            'template_id': int(template_id),
            'period_start': str(start)[:10],
            'period_end': str(end)[:10],
            'org_id': (int(payload['org_id'])
                       if payload.get('org_id') not in (None, '') else None),
            'status': 'DRAFT',
            'description': payload.get('description'),
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, 'performance_cycle', int(new_id), 'cycle_created', {'code': code})
    return _must_cycle(ds, new_id)


def start_cycle(ds, cycle_id: Any,
                actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cycle = _must_cycle(ds, cycle_id)
    if cycle.get('status') != 'DRAFT':
        raise PerformanceError('PERF_CYCLE_INVALID_STATE', '仅草稿周期可启动', 409)
    tpl = _must_template(ds, cycle.get('template_id'))
    if tpl.get('status') != 'ACTIVE':
        raise PerformanceError('PERF_TEMPLATE_NOT_ACTIVE', '周期绑定模板未启用', 409)
    now = _now()
    updated = _apply_state(ds, 'performance_cycle', CYCLE_TABLE, cycle, 'start',
                           code_prefix='PERF_CYCLE',
                           extra_fields={'started_at': now})
    _emit(ds, 'performance_cycle', int(cycle['id']), 'cycle_started', {})
    return updated


def close_cycle(ds, cycle_id: Any,
                actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cycle = _must_cycle(ds, cycle_id)
    if cycle.get('status') != 'ACTIVE':
        raise PerformanceError('PERF_CYCLE_INVALID_STATE', '仅进行中周期可关闭', 409)
    now = _now()
    updated = _apply_state(ds, 'performance_cycle', CYCLE_TABLE, cycle, 'close',
                           code_prefix='PERF_CYCLE',
                           extra_fields={'closed_at': now})
    _emit(ds, 'performance_cycle', int(cycle['id']), 'cycle_closed', {})
    return updated


def cancel_cycle(ds, cycle_id: Any,
                 actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cycle = _must_cycle(ds, cycle_id)
    updated = _apply_state(ds, 'performance_cycle', CYCLE_TABLE, cycle, 'cancel',
                           code_prefix='PERF_CYCLE')
    _emit(ds, 'performance_cycle', int(cycle['id']), 'cycle_cancelled', {})
    return updated


# ---------------------------------------------------------------------------
# 评审生成 / 目标拉取 / 锁定
# ---------------------------------------------------------------------------
def _org_subtree_ids(ds, root_id: Optional[int]) -> Optional[Set[int]]:
    if root_id in (None, ''):
        return None
    ids: Set[int] = {int(root_id)}
    queue = [int(root_id)]
    guard = 0
    while queue and guard < 200:
        guard += 1
        parent = queue.pop(0)
        for row in _tenant_scoped_rows(ds, 'SELECT id FROM orgs WHERE parent_id = ?', (parent,)):
            cid = int(row['id'])
            if cid not in ids:
                ids.add(cid)
                queue.append(cid)
    return ids


def _employee_org_chain_ids(ds, org_id: Optional[int]) -> Set[int]:
    ids: Set[int] = set()
    if org_id in (None, ''):
        return ids
    cur: Optional[int] = int(org_id)
    guard = 0
    while cur is not None and guard < 50:
        guard += 1
        if cur in ids:
            break
        ids.add(cur)
        row = _tenant_scoped_one(ds, 'SELECT parent_id FROM orgs WHERE id = ?', (cur,))
        cur = int(row['parent_id']) if row and row.get('parent_id') not in (None, '') else None
    return ids


def _pull_goal_items(ds, employee: Dict[str, Any], section: Dict[str, Any],
                     cycle: Dict[str, Any]) -> List[Dict[str, Any]]:
    cycle_start = str(cycle.get('period_start') or '')[:10]
    cycle_end = str(cycle.get('period_end') or '')[:10]
    emp_id = int(employee['id'])
    position_id = employee.get('position_id')
    org_chain = _employee_org_chain_ids(ds, employee.get('org_id'))
    rows = _tenant_scoped_rows(
        ds, 'SELECT * FROM goals WHERE status = ? '
            'AND period_start <= ? AND period_end >= ? '
            'ORDER BY period_start ASC, id ASC',
        ('ACTIVE', cycle_end, cycle_start))
    matched: List[Dict[str, Any]] = []
    for goal in rows:
        owner_type = goal.get('owner_type')
        owner_id = goal.get('owner_id')
        if owner_type == 'EMPLOYEE' and str(owner_id) == str(emp_id):
            matched.append(goal)
        elif (owner_type == 'POSITION' and position_id not in (None, '')
              and str(owner_id) == str(position_id)):
            matched.append(goal)
        elif (owner_type == 'ORG' and owner_id not in (None, '')
              and int(owner_id) in org_chain):
            matched.append(goal)
    return matched


def _pull_competency_items(ds, employee: Dict[str, Any],
                           section: Dict[str, Any]) -> List[Dict[str, Any]]:
    scope_pairs: List[Tuple[str, Any]] = []
    if employee.get('position_id') not in (None, ''):
        scope_pairs.append(('position', int(employee['position_id'])))
    if employee.get('org_id') not in (None, ''):
        scope_pairs.append(('org', int(employee['org_id'])))
    if not scope_pairs:
        return []
    today = _today()
    seen: Set[int] = set()
    result: List[Dict[str, Any]] = []
    # [Skills T11] 只读差距提示：按持有人当前有效持有计算（不写任何技能表）
    gap_by_skill: Dict[int, Dict[str, Any]] = {}
    holder_party_id = _resolve_employee_holder_party(ds, employee)
    if holder_party_id is not None:
        try:
            from meta.services import skill_service
            gap_result = skill_service.compute_skill_gaps(
                ds, holder_party_id,
                [{'scope_type': scope_type, 'scope_id': scope_id}
                 for scope_type, scope_id in scope_pairs],
                as_of=today)
            gap_by_skill = {
                int(item['skill_id']): item
                for item in gap_result.get('items') or []
            }
        except Exception:  # noqa: BLE001 - 技能表缺失/未迁移时降级为原口径
            gap_by_skill = {}
    for scope_type, scope_id in scope_pairs:
        try:
            rows = _tenant_scoped_rows(
                ds,
                'SELECT DISTINCT sr.skill_id AS skill_id, s.name AS name, '
                's.description AS description FROM skill_requirements sr '
                'LEFT JOIN skills s ON s.id = sr.skill_id '
                'WHERE sr.scope_type = ? AND sr.scope_id = ? '
                'AND (sr.effective_start_date IS NULL OR sr.effective_start_date <= ?) '
                'AND (sr.effective_end_date IS NULL OR sr.effective_end_date >= ?) '
                'ORDER BY sr.skill_id ASC',
                (scope_type, scope_id, today, today))
        except Exception:  # noqa: BLE001 - 能力要求表缺失时跳过自动带入
            rows = []
        for row in rows:
            skill_id = row.get('skill_id')
            if skill_id in (None, '') or int(skill_id) in seen:
                continue
            seen.add(int(skill_id))
            gap = gap_by_skill.get(int(skill_id)) or {}
            description = row.get('description')
            hint_parts: List[str] = []
            required_level = gap.get('required_level')
            actual_level = gap.get('actual_level')
            if required_level is not None:
                hint_parts.append('要求 %s 级' % required_level)
            if gap:
                if actual_level is not None:
                    hint_parts.append('当前 %s 级' % actual_level)
                else:
                    hint_parts.append('暂无有效持有')
                if gap.get('gap'):
                    hint_parts.append('差距 %s 级' % gap['gap'])
            if hint_parts:
                hint = '（%s）' % '；'.join(hint_parts)
                description = ('%s%s' % (description, hint)) if description else hint
            result.append({
                'item_type': 'COMPETENCY',
                'ref_id': int(skill_id),
                'title_snapshot': row.get('name') or ('技能#%s' % skill_id),
                'description_snapshot': description,
                'target_snapshot': required_level,
                'actual_snapshot': actual_level,
                'unit_snapshot': '级' if (required_level is not None
                                         or actual_level is not None) else None,
                'weight': 1.0,
            })
    return result


def _resolve_employee_holder_party(ds, employee: Dict[str, Any]) -> Optional[int]:
    """员工 → person_profile.party_id（缺失/异常返回 None，不阻断绩效）。"""
    try:
        profile_id = employee.get('person_profile_id')
        if profile_id in (None, ''):
            return None
        profile = _tenant_scoped_one(
            ds, 'SELECT party_id FROM person_profiles WHERE id = ?', (int(profile_id),))
        if profile and profile.get('party_id') not in (None, ''):
            return int(profile['party_id'])
    except Exception:  # noqa: BLE001
        return None
    return None


def _lock_goals_for_items(ds, review_id: Any) -> List[int]:
    """`goals.is_locked` 唯一写者：把评审 GOAL 项引用的目标置 1（幂等）。"""
    items = _tenant_scoped_rows(ds, 'SELECT DISTINCT ref_id FROM performance_review_items '
                      "WHERE review_id = ? AND item_type = 'GOAL'", (int(review_id),))
    locked: List[int] = []
    now = _now()
    for item in items:
        goal_id = int(item['ref_id'])
        goal = _tenant_scoped_one(ds, 'SELECT id, is_locked FROM goals WHERE id = ?', (goal_id,))
        if not goal:
            continue
        if int(goal.get('is_locked') or 0) != 1:
            ds.update('goals', goal_id, {'is_locked': 1, 'updated_at': now})
        locked.append(goal_id)
    return locked


def build_review_items(ds, review_id: Any) -> List[Dict[str, Any]]:
    """按模板分区生成评审项（GOAL 拉取目标 / COMPETENCY 能力要求；幂等跳过已有）。"""
    review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                  (int(review_id),))
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    cycle = _must_cycle(ds, review['cycle_id'])
    sections = _tenant_scoped_rows(ds, 'SELECT * FROM performance_template_sections '
                         'WHERE template_id = ? ORDER BY sort_order ASC, id ASC',
                     (int(review['template_id']),))
    employee = _tenant_scoped_one(ds, 'SELECT * FROM employees WHERE id = ?',
                    (int(review['employee_id']),)) or {'id': review['employee_id']}
    created: List[int] = []
    now = _now()
    for section in sections:
        section_type = section.get('section_type')
        if section_type == 'SUMMARY':
            continue
        existing_refs = {int(r['ref_id']) for r in _tenant_scoped_rows(
            ds, 'SELECT ref_id FROM performance_review_items '
                'WHERE review_id = ? AND section_id = ? AND item_type = ?',
            (int(review['id']), int(section['id']), section_type))}
        if section_type == 'GOAL':
            candidates = []
            for goal in _pull_goal_items(ds, employee, section, cycle):
                candidates.append({
                    'item_type': 'GOAL',
                    'ref_id': int(goal['id']),
                    'title_snapshot': goal.get('title') or ('目标#%s' % goal['id']),
                    'description_snapshot': goal.get('description'),
                    'target_snapshot': goal.get('target_value'),
                    'actual_snapshot': goal.get('current_value'),
                    'unit_snapshot': goal.get('unit'),
                    'weight': float(goal.get('weight') or 1.0),
                })
        elif section_type == 'COMPETENCY':
            candidates = _pull_competency_items(ds, employee, section)
        else:
            continue
        sort_order = 0
        for item in candidates:
            if int(item['ref_id']) in existing_refs:
                continue
            sort_order += 1
            new_id = ds.insert(ITEM_TABLE, {
                'review_id': int(review['id']),
                'section_id': int(section['id']),
                'item_type': item['item_type'],
                'ref_id': int(item['ref_id']),
                'title_snapshot': item['title_snapshot'],
                'description_snapshot': item.get('description_snapshot'),
                'target_snapshot': item.get('target_snapshot'),
                'actual_snapshot': item.get('actual_snapshot'),
                'unit_snapshot': item.get('unit_snapshot'),
                'weight': float(item.get('weight') or 1.0),
                'sort_order': sort_order,
                'created_at': now,
                'updated_at': now,
            })
            created.append(int(new_id))
    _lock_goals_for_items(ds, int(review['id']))
    return _tenant_scoped_rows(ds, 'SELECT * FROM performance_review_items WHERE review_id = ? '
                     'ORDER BY sort_order ASC, id ASC', (int(review['id']),))


def _target_employees(ds, cycle: Dict[str, Any],
                      employee_ids: Optional[Iterable[Any]] = None
                      ) -> List[Dict[str, Any]]:
    if employee_ids is not None:
        ids = [int(e) for e in employee_ids]
        if not ids:
            return []
        placeholders = ', '.join('?' for _ in ids)
        return _tenant_scoped_rows(ds, 'SELECT * FROM employees WHERE id IN (%s) ORDER BY id'
                     % placeholders, ids)
    org_scope = _org_subtree_ids(ds, cycle.get('org_id'))
    rows = _tenant_scoped_rows(ds, "SELECT * FROM employees WHERE status = 'active' ORDER BY id")
    if org_scope is None:
        return rows
    return [row for row in rows
            if row.get('org_id') is not None and int(row['org_id']) in org_scope]


def generate_reviews(ds, cycle_id: Any, *, employee_ids: Optional[Iterable[Any]] = None,
                     actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """批量生成评审（I1 幂等：已存在非 CANCELLED 评审则跳过），并启动流程。"""
    cycle = _must_cycle(ds, cycle_id)
    if cycle.get('status') != 'ACTIVE':
        raise PerformanceError('PERF_CYCLE_NOT_ACTIVE', '仅进行中周期可生成评审', 409)
    template = _must_template(ds, cycle.get('template_id'))
    targets = _target_employees(ds, cycle, employee_ids)
    created: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for employee in targets:
        emp_id = int(employee['id'])
        existing = _tenant_scoped_one(
            ds, "SELECT id FROM performance_reviews WHERE cycle_id = ? "
                "AND employee_id = ? AND status != 'CANCELLED'",
            (int(cycle['id']), emp_id))
        if existing:
            skipped.append({'employee_id': emp_id, 'review_id': existing['id'],
                            'reason': 'exists'})
            continue
        review_no = allocate_business_no(ds, 'PR')
        now = _now()
        assignment_id = None
        try:
            row = _tenant_scoped_one(ds, "SELECT id FROM assignments WHERE employee_id = ? "
                           "AND status = 'active' ORDER BY id ASC LIMIT 1", (emp_id,))
            if row:
                assignment_id = int(row['id'])
        except Exception:  # noqa: BLE001 - assignments 表缺失时沿用空快照
            assignment_id = None
        with ds.transaction():
            review_id = ds.insert(REVIEW_TABLE, {
                'review_no': review_no,
                'cycle_id': int(cycle['id']),
                'template_id': int(template['id']),
                'employee_id': emp_id,
                'assignment_id': assignment_id,
                'org_id': employee.get('org_id'),
                'position_id': employee.get('position_id'),
                'manager_employee_id': employee.get('manager_employee_id'),
                'status': 'DRAFT',
                'created_at': now,
                'updated_at': now,
            })
            build_review_items(ds, int(review_id))
        created.append({'employee_id': emp_id, 'review_id': int(review_id),
                        'review_no': review_no})
    _emit(ds, 'performance_cycle', int(cycle['id']), 'reviews_generated',
          {'created': len(created), 'skipped': len(skipped)})
    return {'cycle_id': int(cycle['id']), 'created': created, 'skipped': skipped}


# ---------------------------------------------------------------------------
# 评审项增删（D29 早期窗口）
# ---------------------------------------------------------------------------
def _assert_item_window(ds, review: Dict[str, Any]) -> None:
    if str(review.get('status')) not in ITEM_EDITABLE_STATUSES:
        raise PerformanceError('PERF_ITEM_FROZEN',
                               '评审项在当前状态 %s 下已冻结' % review.get('status'), 409)
    manager_rating = _tenant_scoped_one(
        ds, 'SELECT id FROM performance_review_ratings WHERE review_id = ? '
            "AND rater_role = 'MANAGER' LIMIT 1", (int(review['id']),))
    if manager_rating:
        raise PerformanceError('PERF_ITEM_FROZEN', '已存在经理评分，评审项不可增删', 409)


def add_item(ds, review_id: Any, data: Dict[str, Any],
             actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                  (int(review_id),))
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    _assert_item_window(ds, review)
    payload = dict(data or {})
    item_type = str(payload.get('item_type') or '')
    if item_type not in ITEM_TYPES:
        raise PerformanceError('PERF_ITEM_TYPE_INVALID', 'item_type 非法', 422)
    section_id = payload.get('section_id')
    section = _tenant_scoped_one(ds, 'SELECT * FROM performance_template_sections WHERE id = ?',
                   (int(section_id),)) if section_id not in (None, '') else None
    if not section:
        raise PerformanceError('PERF_SECTION_NOT_FOUND', '模板分区不存在', 422)
    if str(section.get('template_id')) != str(review.get('template_id')):
        raise PerformanceError('PERF_SECTION_TEMPLATE_MISMATCH',
                               '分区不属于该评审模板', 422)
    if str(section.get('section_type')) != item_type:
        raise PerformanceError('PERF_ITEM_SECTION_MISMATCH',
                               '评审项类型与分区类型不一致', 422)
    ref_id = payload.get('ref_id')
    if ref_id in (None, ''):
        raise PerformanceError('PERF_ITEM_REF_REQUIRED', 'ref_id 必填', 422)
    ref_id = int(ref_id)
    if _tenant_scoped_one(ds, 'SELECT id FROM performance_review_items WHERE review_id = ? '
                'AND section_id = ? AND item_type = ? AND ref_id = ?',
            (int(review['id']), int(section['id']), item_type, ref_id)):
        raise PerformanceError('PERF_ITEM_DUPLICATE', '评审项已存在', 409)
    weight = payload.get('weight', 1.0)
    try:
        weight = float(weight if weight not in (None, '') else 1.0)
    except (TypeError, ValueError):
        raise PerformanceError('PERF_ITEM_WEIGHT_INVALID', '评审项权重非法', 422)
    if weight <= 0:
        raise PerformanceError('PERF_ITEM_WEIGHT_INVALID', '评审项权重必须 > 0', 422)
    snapshot: Dict[str, Any] = {
        'title_snapshot': payload.get('title_snapshot'),
        'description_snapshot': payload.get('description_snapshot'),
        'target_snapshot': payload.get('target_snapshot'),
        'actual_snapshot': payload.get('actual_snapshot'),
        'unit_snapshot': payload.get('unit_snapshot'),
    }
    if item_type == 'GOAL':
        goal = _tenant_scoped_one(ds, 'SELECT * FROM goals WHERE id = ?', (ref_id,))
        if not goal or str(goal.get('status')) == 'CANCELLED':
            raise PerformanceError('PERF_GOAL_NOT_FOUND', '关联目标不存在或已取消', 422)
        snapshot.setdefault('title_snapshot', goal.get('title'))
        snapshot['title_snapshot'] = snapshot['title_snapshot'] or goal.get('title') \
            or ('目标#%s' % ref_id)
        snapshot['description_snapshot'] = snapshot['description_snapshot'] \
            if snapshot['description_snapshot'] is not None else goal.get('description')
        snapshot['target_snapshot'] = snapshot['target_snapshot'] \
            if snapshot['target_snapshot'] is not None else goal.get('target_value')
        snapshot['actual_snapshot'] = snapshot['actual_snapshot'] \
            if snapshot['actual_snapshot'] is not None else goal.get('current_value')
        snapshot['unit_snapshot'] = snapshot['unit_snapshot'] \
            if snapshot['unit_snapshot'] is not None else goal.get('unit')
    elif not snapshot.get('title_snapshot'):
        skill = _tenant_scoped_one(ds, 'SELECT * FROM skills WHERE id = ?', (ref_id,))
        if skill:
            snapshot['title_snapshot'] = skill.get('name')
            snapshot['description_snapshot'] = (snapshot['description_snapshot']
                                                if snapshot['description_snapshot']
                                                is not None else skill.get('description'))
        else:
            raise PerformanceError('PERF_SKILL_NOT_FOUND', '关联技能不存在', 422)
    now = _now()
    with ds.transaction():
        new_id = ds.insert(ITEM_TABLE, {
            'review_id': int(review['id']),
            'section_id': int(section['id']),
            'item_type': item_type,
            'ref_id': ref_id,
            'title_snapshot': snapshot['title_snapshot'],
            'description_snapshot': snapshot['description_snapshot'],
            'target_snapshot': snapshot['target_snapshot'],
            'actual_snapshot': snapshot['actual_snapshot'],
            'unit_snapshot': snapshot['unit_snapshot'],
            'weight': weight,
            'sort_order': int(payload.get('sort_order', 0) or 0),
            'created_at': now,
            'updated_at': now,
        })
        if item_type == 'GOAL':
            _lock_goals_for_items(ds, int(review['id']))
    _emit(ds, 'performance_review', int(review['id']), 'review_item_added',
          {'item_id': int(new_id), 'item_type': item_type, 'ref_id': ref_id})
    return _tenant_scoped_one(ds, 'SELECT * FROM %s WHERE id = ?' % ITEM_TABLE, (int(new_id),)) \
        or {'id': new_id}


def remove_item(ds, review_id: Any, item_id: Any,
                actor: Optional[Dict[str, Any]] = None) -> bool:
    review = _tenant_scoped_one(ds, 'SELECT * FROM performance_reviews WHERE id = ?',
                  (int(review_id),))
    if not review:
        raise PerformanceError('PERF_REVIEW_NOT_FOUND', '评审不存在', 404)
    _assert_item_window(ds, review)
    item = _tenant_scoped_one(ds, 'SELECT * FROM performance_review_items WHERE id = ? '
                    'AND review_id = ?', (int(item_id), int(review['id'])))
    if not item:
        raise PerformanceError('PERF_ITEM_NOT_FOUND', '评审项不存在', 404)
    with ds.transaction():
        for rating in _tenant_scoped_rows(ds, 'SELECT id FROM performance_review_ratings '
                                'WHERE item_id = ?', (int(item['id']),)):
            ds.delete(RATING_TABLE, int(rating['id']))
        ds.delete(ITEM_TABLE, int(item['id']))
    _emit(ds, 'performance_review', int(review['id']), 'review_item_removed',
          {'item_id': int(item['id'])})
    return True
