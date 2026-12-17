# -*- coding: utf-8 -*-
"""HCM B3 统一目标服务（goal）。

依据: docs/specs/spec-hcm-performance-b3-2026-12-15.md §5.1 / §15.1–15.3 / §17.1
- `goals.status` 唯一写入口 = `_transition_goal()`（apply_state CAS + 事件 + 审计）。
- `goals.is_locked` 唯一写入口 = `performance_admin_service._lock_goals_for_items`（本模块不写）。
- `progress_pct`（0–100，超界 422）/ `current_value` 只经 `update_progress()`。
- 定义字段锁定后禁改（409 PERF_GOAL_LOCKED）；CANCELLED 一律不可写。
- 多态 owner_id 由 `resolve_owner_label()` 按 owner_type 解析展示。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.performance_score import PerformanceError

GOAL_TABLE = 'goals'
GOAL_OBJECT = 'goal'

GOAL_TYPES = ('STRATEGIC', 'OPERATIONAL', 'PERFORMANCE', 'DEVELOPMENT')
OWNER_TYPES = ('ORG', 'POSITION', 'EMPLOYEE')
VISIBILITIES = ('PRIVATE', 'ORG_TREE', 'COMPANY')
SOURCE_TYPES = ('SELF', 'MANAGER', 'ORG', 'CASCADE')
DIRECTIONS = ('INCREASE', 'DECREASE')

#: 锁定后仍可改的字段（其余定义字段锁定后 409）
LOCK_EXEMPT_FIELDS = {'progress_pct', 'current_value', 'status'}
#: 任何入口都不能写的字段
IMMUTABLE_FIELDS = {'id', 'goal_no', 'is_locked', 'created_at', 'updated_at',
                    'created_by', 'updated_by', 'tenant_id'}
DEFINITION_FIELDS = {
    'title', 'description', 'goal_type', 'owner_type', 'owner_id', 'org_id',
    'parent_goal_id', 'period_start', 'period_end', 'metric_name', 'target_value',
    'unit', 'progress_direction', 'weight', 'visibility', 'source_type',
    'source_goal_id',
}

#: 状态 → 目标状态对应的动作（update_progress 显式 status 时转交 _transition_goal）
_STATUS_ACTIONS = {
    ('DRAFT', 'ACTIVE'): 'publish',
    ('AT_RISK', 'ACTIVE'): 'clear_at_risk',
    ('ACHIEVED', 'ACTIVE'): 'reopen',
    ('ACTIVE', 'AT_RISK'): 'flag_at_risk',
    ('ACTIVE', 'ACHIEVED'): 'achieve',
    ('AT_RISK', 'ACHIEVED'): 'achieve',
}


def _now() -> str:
    from meta.core.coercion import now_str
    return now_str()


def _tenant_scoped_rows(ds, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    return list(tenant_scoped_query(ds, sql, tuple(params or ())))


def _tenant_scoped_one(ds, sql: str, params: Iterable[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_rows(ds, sql, params)
    return rows[0] if rows else None


def _emit(ds, record_id: int, event_type: str, changes: Dict[str, Any]) -> None:
    try:
        from meta.core.change_event_emitter import ChangeEventEmitter
        ChangeEventEmitter(ds, GOAL_OBJECT).emit(int(record_id), event_type, changes)
    except Exception:  # noqa: BLE001 - 事件失败不影响业务事务
        pass


def _actor_employee_id(actor: Optional[Dict[str, Any]]) -> Optional[int]:
    if not actor:
        return None
    raw = actor.get('employee_id')
    return int(raw) if raw not in (None, '') else None


def _actor_perms(actor: Optional[Dict[str, Any]]) -> Set[str]:
    if not actor:
        return set()
    return {str(p) for p in (actor.get('permissions') or ())}


def load_goal(ds, goal_id: Any) -> Optional[Dict[str, Any]]:
    return _tenant_scoped_one(ds, 'SELECT * FROM goals WHERE id = ?', (int(goal_id),))


def _must_goal(ds, goal_id: Any) -> Dict[str, Any]:
    row = load_goal(ds, goal_id)
    if not row:
        raise PerformanceError('PERF_GOAL_NOT_FOUND', '目标不存在', 404)
    return row


# ---------------------------------------------------------------------------
# 归属对象解析（多态 owner_id，M5）
# ---------------------------------------------------------------------------
def resolve_owner_label(ds, owner_type: str, owner_id: Any) -> str:
    if owner_id in (None, ''):
        return ''
    oid = int(owner_id)
    if owner_type == 'ORG':
        row = _tenant_scoped_one(ds, 'SELECT name FROM orgs WHERE id = ?', (oid,))
        return (row or {}).get('name') or ('组织#%s' % oid)
    if owner_type == 'POSITION':
        row = _tenant_scoped_one(ds, 'SELECT name FROM positions WHERE id = ?', (oid,))
        return (row or {}).get('name') or ('岗位#%s' % oid)
    if owner_type == 'EMPLOYEE':
        row = _tenant_scoped_one(ds, 'SELECT name FROM employees WHERE id = ?', (oid,))
        return (row or {}).get('name') or ('员工#%s' % oid)
    return ''


def _assert_owner_exists(ds, owner_type: str, owner_id: Any) -> Optional[Dict[str, Any]]:
    if owner_type not in OWNER_TYPES:
        raise PerformanceError('PERF_GOAL_OWNER_INVALID',
                               'owner_type 非法: %s' % owner_type, 422)
    if owner_id in (None, ''):
        raise PerformanceError('PERF_GOAL_OWNER_INVALID', 'owner_id 必填', 422)
    oid = int(owner_id)
    if owner_type == 'ORG':
        row = _tenant_scoped_one(ds, 'SELECT * FROM orgs WHERE id = ?', (oid,))
    elif owner_type == 'POSITION':
        row = _tenant_scoped_one(ds, 'SELECT * FROM positions WHERE id = ?', (oid,))
    else:
        row = _tenant_scoped_one(ds, 'SELECT * FROM employees WHERE id = ?', (oid,))
    if not row:
        raise PerformanceError('PERF_GOAL_OWNER_INVALID',
                               '归属对象不存在: %s#%s' % (owner_type, oid), 422)
    return row


def _parse_date(value: Any) -> str:
    if value in (None, ''):
        raise PerformanceError('PERF_GOAL_PERIOD_INVALID', '周期日期必填', 422)
    return str(value)[:10]


def _validate_period(start: Any, end: Any) -> None:
    s = _parse_date(start)
    e = _parse_date(end)
    if s > e:
        raise PerformanceError('PERF_GOAL_PERIOD_INVALID',
                               'period_start 不能晚于 period_end', 422)


def _validate_weight(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise PerformanceError('PERF_GOAL_WEIGHT_INVALID', '权重数值非法', 422)
    if num <= 0:
        raise PerformanceError('PERF_GOAL_WEIGHT_INVALID', '权重必须 > 0', 422)
    return num


def _validate_progress(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise PerformanceError('PERF_PROGRESS_OUT_OF_RANGE', '进度数值非法', 422)
    if num < 0 or num > 100:
        raise PerformanceError('PERF_PROGRESS_OUT_OF_RANGE',
                               'progress_pct 必须在 0–100 之间', 422)
    return num


# ---------------------------------------------------------------------------
# 成环校验（§15.1）
# ---------------------------------------------------------------------------
def assert_no_cycle(ds, goal_id: Optional[int], new_parent_id: Optional[int]) -> None:
    if new_parent_id in (None, ''):
        return
    parent_id = int(new_parent_id)
    if goal_id is not None and parent_id == int(goal_id):
        raise PerformanceError('PERF_GOAL_CYCLE_DETECTED', '目标不能以自己为父目标', 422)
    if goal_id is not None and not load_goal(ds, goal_id):
        raise PerformanceError('PERF_GOAL_NOT_FOUND', '目标不存在', 404)
    cur: Optional[int] = parent_id
    seen: Set[int] = set()
    while cur is not None:
        if goal_id is not None and cur == int(goal_id):
            raise PerformanceError('PERF_GOAL_CYCLE_DETECTED', '目标父子关系成环', 422)
        if cur in seen:
            raise PerformanceError('PERF_GOAL_CYCLE_DETECTED', '目标父子关系成环', 422)
        seen.add(cur)
        row = load_goal(ds, cur)
        if not row:
            raise PerformanceError('PERF_GOAL_PARENT_NOT_FOUND',
                                   '父目标不存在: %s' % cur, 422)
        cur = row.get('parent_goal_id')


# ---------------------------------------------------------------------------
# 可见性 / 可写判定（§15.2）
# ---------------------------------------------------------------------------
def manager_chain_ids(ds, employee_id: Optional[int]) -> Set[int]:
    """返回 employee 的经理链（直接 + 间接上级）员工 ID 集合。"""
    chain: Set[int] = set()
    if employee_id in (None, ''):
        return chain
    cur = _tenant_scoped_one(ds, 'SELECT manager_employee_id FROM employees WHERE id = ?',
               (int(employee_id),))
    guard = 0
    while cur and cur.get('manager_employee_id') not in (None, '') and guard < 50:
        mid = int(cur['manager_employee_id'])
        if mid in chain:
            break
        chain.add(mid)
        cur = _tenant_scoped_one(ds, 'SELECT manager_employee_id FROM employees WHERE id = ?',
                   (mid,))
        guard += 1
    return chain


def _hr_covers(goal: Dict[str, Any], actor: Dict[str, Any]) -> bool:
    if not (actor.get('is_hr') or 'goal:manage_org' in _actor_perms(actor)):
        return False
    org_ids = actor.get('hr_org_ids') or actor.get('org_ids')
    if org_ids is None:
        return bool(actor.get('is_hr') or 'goal:manage_org' in _actor_perms(actor))
    goal_org = goal.get('org_id')
    if goal_org in (None, ''):
        return True
    return int(goal_org) in {int(o) for o in org_ids}


def can_read_goal(ds, actor: Optional[Dict[str, Any]], goal: Dict[str, Any]) -> bool:
    if not actor or not goal:
        return False
    perms = _actor_perms(actor)
    emp_id = _actor_employee_id(actor)
    # 1. HR / manage_org（范围内）
    if _hr_covers(goal, actor):
        return True
    # 2. owner 本人
    if (goal.get('owner_type') == 'EMPLOYEE' and emp_id is not None
            and str(goal.get('owner_id')) == str(emp_id)):
        return True
    # 3. owner 的经理链
    if goal.get('owner_type') == 'EMPLOYEE' and emp_id is not None:
        if emp_id in manager_chain_ids(ds, goal.get('owner_id')):
            return True
    # 4. COMPANY
    if goal.get('visibility') == 'COMPANY':
        return True
    # 5. ORG_TREE：操作者管理组织 / 可见组织范围覆盖 goal.org_id
    if goal.get('visibility') == 'ORG_TREE':
        org_ids = actor.get('org_ids')
        if org_ids is not None and goal.get('org_id') is not None:
            if int(goal['org_id']) in {int(o) for o in org_ids}:
                return True
        if 'goal:manage_org' in perms:
            return True
    # 6. 其他
    return False


def can_write_goal(ds, actor: Optional[Dict[str, Any]], goal: Dict[str, Any]) -> bool:
    if not goal:
        return False
    if str(goal.get('status') or '') == 'CANCELLED':
        return False
    if actor is None:
        return True
    perms = _actor_perms(actor)
    emp_id = _actor_employee_id(actor)
    manage_org = 'goal:manage_org' in perms
    is_hr = bool(actor.get('is_hr')) or _hr_covers(goal, actor)
    owner_type = goal.get('owner_type')
    if owner_type in ('ORG', 'POSITION'):
        return bool(manage_org or is_hr)
    # EMPLOYEE
    if emp_id is not None:
        if str(goal.get('owner_id')) == str(emp_id):
            return True
        if emp_id in manager_chain_ids(ds, goal.get('owner_id')):
            return True
    return bool(manage_org or is_hr)


def serialize_goal_for(ds, actor: Optional[Dict[str, Any]],
                       goal: Dict[str, Any]) -> Dict[str, Any]:
    """目标读取唯一裁剪出口（D12）。不可读 → 403。"""
    if not can_read_goal(ds, actor, goal):
        raise PerformanceError('PERF_GOAL_FORBIDDEN', '无权读取该目标', 403)
    data = dict(goal)
    owner_type = data.get('owner_type')
    data['owner_label'] = resolve_owner_label(ds, owner_type, data.get('owner_id'))
    return data


def get_goal_for(ds, actor: Optional[Dict[str, Any]], goal_id: Any) -> Dict[str, Any]:
    goal = _must_goal(ds, goal_id)
    return serialize_goal_for(ds, actor, goal)


def list_goals_for(ds, actor: Optional[Dict[str, Any]], filters: Optional[Dict[str, Any]] = None
                   ) -> List[Dict[str, Any]]:
    where: List[str] = []
    params: List[Any] = []
    spec = filters or {}
    if spec.get('owner_type'):
        where.append('owner_type = ?')
        params.append(spec['owner_type'])
    if spec.get('owner_id') not in (None, ''):
        where.append('owner_id = ?')
        params.append(int(spec['owner_id']))
    if spec.get('status'):
        where.append('status = ?')
        params.append(spec['status'])
    if spec.get('goal_type'):
        where.append('goal_type = ?')
        params.append(spec['goal_type'])
    if spec.get('org_id') not in (None, ''):
        where.append('org_id = ?')
        params.append(int(spec['org_id']))
    if spec.get('period_start'):
        where.append('period_start >= ?')
        params.append(str(spec['period_start'])[:10])
    if spec.get('period_end'):
        where.append('period_end <= ?')
        params.append(str(spec['period_end'])[:10])
    sql = 'SELECT * FROM goals'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY period_start ASC, id ASC'
    result: List[Dict[str, Any]] = []
    for row in _tenant_scoped_rows(ds, sql, params):
        if not can_read_goal(ds, actor, row):
            continue
        result.append(serialize_goal_for(ds, actor, row))
    return result


# ---------------------------------------------------------------------------
# 状态写入口（唯一）
# ---------------------------------------------------------------------------
def _transition_goal(ds, actor: Optional[Dict[str, Any]], goal: Dict[str, Any],
                     action: str, *, extra_fields: Optional[Dict[str, Any]] = None,
                     reason: Optional[str] = None) -> Dict[str, Any]:
    """goal.status 唯一写入口（apply_state CAS + 事件 + 审计）。"""
    from meta.core.state_action import apply_state
    from meta.core.transition_service import TransitionConflict

    current = str(goal.get('status') or '')
    if current == 'CANCELLED':
        raise PerformanceError('PERF_GOAL_CANCELLED', '目标已取消，不可再变更状态', 409)
    if not can_write_goal(ds, actor, goal) and actor is not None:
        raise PerformanceError('PERF_GOAL_FORBIDDEN', '无权变更该目标', 403)
    try:
        plan = apply_state(ds, GOAL_OBJECT, GOAL_TABLE, action, int(goal['id']),
                           extra_fields=dict(extra_fields or {}),
                           record=dict(goal), reason_code=reason)
    except TransitionConflict as exc:
        if exc.code == 'E_TRANSITION_NOT_ALLOWED':
            raise PerformanceError('PERF_GOAL_INVALID_STATE',
                                   '目标当前状态 %s 不允许 %s' % (current, action), 409)
        raise PerformanceError('PERF_GOAL_INVALID_STATE', str(exc), 409)
    updated = load_goal(ds, goal['id'])
    _emit(ds, int(goal['id']), 'goal_%s' % action,
          {'status': (current, (updated or {}).get('status'))})
    return updated or goal


# ---------------------------------------------------------------------------
# 创建 / 更新
# ---------------------------------------------------------------------------
def _allocate_goal_no(ds) -> str:
    from meta.services.performance_admin_service import allocate_business_no
    return allocate_business_no(ds, 'GOAL')


def create_goal(ds, data: Dict[str, Any], actor: Optional[Dict[str, Any]] = None
                ) -> Dict[str, Any]:
    payload = dict(data or {})
    title = str(payload.get('title') or '').strip()
    if not title:
        raise PerformanceError('PERF_GOAL_TITLE_REQUIRED', '目标标题必填', 422)
    owner_type = str(payload.get('owner_type') or '')
    owner = _assert_owner_exists(ds, owner_type, payload.get('owner_id'))
    if actor is not None:
        perms = _actor_perms(actor)
        emp_id = _actor_employee_id(actor)
        if owner_type in ('ORG', 'POSITION'):
            if not (actor.get('is_hr') or 'goal:manage_org' in perms):
                raise PerformanceError('PERF_GOAL_FORBIDDEN',
                                       '仅 HR 或 goal:manage_org 可创建组织/岗位目标', 403)
        elif emp_id is not None and str(payload.get('owner_id')) != str(emp_id):
            if not (actor.get('is_hr') or 'goal:manage_org' in perms
                    or emp_id in manager_chain_ids(ds, payload.get('owner_id'))):
                raise PerformanceError('PERF_GOAL_FORBIDDEN', '无权为他人创建目标', 403)
    goal_type = str(payload.get('goal_type') or '')
    if goal_type not in GOAL_TYPES:
        raise PerformanceError('PERF_GOAL_TYPE_INVALID', 'goal_type 非法', 422)
    visibility = str(payload.get('visibility') or 'PRIVATE')
    if visibility not in VISIBILITIES:
        raise PerformanceError('PERF_GOAL_VISIBILITY_INVALID', 'visibility 非法', 422)
    source_type = str(payload.get('source_type') or 'SELF')
    if source_type not in SOURCE_TYPES:
        raise PerformanceError('PERF_GOAL_SOURCE_INVALID', 'source_type 非法', 422)
    direction = str(payload.get('progress_direction') or 'INCREASE')
    if direction not in DIRECTIONS:
        raise PerformanceError('PERF_GOAL_DIRECTION_INVALID',
                               'progress_direction 非法', 422)
    _validate_period(payload.get('period_start'), payload.get('period_end'))
    weight = _validate_weight(payload.get('weight'))
    progress = _validate_progress(payload.get('progress_pct', 0) or 0)
    parent_id = payload.get('parent_goal_id')
    if parent_id in ('',):
        parent_id = None
    assert_no_cycle(ds, None, parent_id)
    if source_type == 'CASCADE':
        if payload.get('source_goal_id') in (None, ''):
            raise PerformanceError('PERF_GOAL_SOURCE_REQUIRED',
                                   '级联目标必须提供 source_goal_id', 422)
        src = load_goal(ds, payload['source_goal_id'])
        if not src:
            raise PerformanceError('PERF_GOAL_SOURCE_NOT_FOUND', '来源目标不存在', 422)

    org_id = payload.get('org_id')
    if owner_type == 'ORG':
        org_id = int(owner['id'])
    elif org_id in (None, '') and owner_type == 'EMPLOYEE':
        org_id = owner.get('org_id')

    goal_no = _allocate_goal_no(ds)
    now = _now()
    with ds.transaction():
        new_id = ds.insert(GOAL_TABLE, {
            'goal_no': goal_no,
            'title': title,
            'description': payload.get('description'),
            'goal_type': goal_type,
            'owner_type': owner_type,
            'owner_id': int(payload['owner_id']),
            'org_id': int(org_id) if org_id not in (None, '') else None,
            'parent_goal_id': int(parent_id) if parent_id not in (None, '') else None,
            'period_start': _parse_date(payload.get('period_start')),
            'period_end': _parse_date(payload.get('period_end')),
            'metric_name': payload.get('metric_name'),
            'target_value': payload.get('target_value'),
            'current_value': payload.get('current_value'),
            'unit': payload.get('unit'),
            'progress_direction': direction,
            'progress_pct': progress,
            'weight': weight,
            'status': 'DRAFT',
            'visibility': visibility,
            'source_type': source_type,
            'source_goal_id': (int(payload['source_goal_id'])
                               if payload.get('source_goal_id') not in (None, '')
                               else None),
            'is_locked': 0,
            'created_at': now,
            'updated_at': now,
        })
    _emit(ds, int(new_id), 'goal_created', {'goal_no': goal_no})
    return load_goal(ds, new_id) or {'id': new_id, 'goal_no': goal_no}


def update_goal(ds, goal_id: Any, data: Dict[str, Any],
                actor: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    goal = _must_goal(ds, goal_id)
    if not can_write_goal(ds, actor, goal):
        raise PerformanceError('PERF_GOAL_FORBIDDEN', '无权修改该目标', 403)
    payload = {k: v for k, v in dict(data or {}).items() if k not in IMMUTABLE_FIELDS}
    if 'status' in payload:
        raise PerformanceError('PERF_GOAL_STATUS_READONLY',
                               'status 只经状态动作写（publish/cancel/...）', 422)
    if goal.get('is_locked') and payload:
        locked_keys = set(payload) & DEFINITION_FIELDS
        if locked_keys:
            raise PerformanceError('PERF_GOAL_LOCKED',
                                   '目标已锁定，定义字段不可修改: %s'
                                   % ','.join(sorted(locked_keys)), 409)
    changes: Dict[str, Any] = {}
    if 'title' in payload:
        title = str(payload.get('title') or '').strip()
        if not title:
            raise PerformanceError('PERF_GOAL_TITLE_REQUIRED', '目标标题必填', 422)
        changes['title'] = title
    if 'goal_type' in payload:
        if payload['goal_type'] not in GOAL_TYPES:
            raise PerformanceError('PERF_GOAL_TYPE_INVALID', 'goal_type 非法', 422)
        changes['goal_type'] = payload['goal_type']
    if 'visibility' in payload:
        if payload['visibility'] not in VISIBILITIES:
            raise PerformanceError('PERF_GOAL_VISIBILITY_INVALID', 'visibility 非法', 422)
        changes['visibility'] = payload['visibility']
    if 'progress_direction' in payload:
        if payload['progress_direction'] not in DIRECTIONS:
            raise PerformanceError('PERF_GOAL_DIRECTION_INVALID',
                                   'progress_direction 非法', 422)
        changes['progress_direction'] = payload['progress_direction']
    if 'period_start' in payload or 'period_end' in payload:
        _validate_period(payload.get('period_start', goal.get('period_start')),
                         payload.get('period_end', goal.get('period_end')))
        changes['period_start'] = _parse_date(
            payload.get('period_start', goal.get('period_start')))
        changes['period_end'] = _parse_date(
            payload.get('period_end', goal.get('period_end')))
    if 'weight' in payload:
        changes['weight'] = _validate_weight(payload.get('weight'))
    if 'parent_goal_id' in payload:
        new_parent = payload.get('parent_goal_id')
        assert_no_cycle(ds, int(goal['id']), new_parent)
        changes['parent_goal_id'] = int(new_parent) if new_parent not in (None, '') else None
    if ('owner_type' in payload or 'owner_id' in payload):
        owner_type = payload.get('owner_type', goal.get('owner_type'))
        owner_id = payload.get('owner_id', goal.get('owner_id'))
        owner = _assert_owner_exists(ds, owner_type, owner_id)
        changes['owner_type'] = owner_type
        changes['owner_id'] = int(owner_id)
        if owner_type == 'ORG':
            changes['org_id'] = int(owner['id'])
        elif owner_type == 'EMPLOYEE' and 'org_id' not in payload:
            changes['org_id'] = owner.get('org_id')
    for field in ('description', 'metric_name', 'target_value', 'unit',
                  'current_value', 'org_id', 'source_type', 'source_goal_id'):
        if field in payload:
            value = payload.get(field)
            if field in ('org_id', 'source_goal_id'):
                value = int(value) if value not in (None, '') else None
            changes[field] = value
    if not changes:
        return goal
    changes['updated_at'] = _now()
    with ds.transaction():
        ds.update(GOAL_TABLE, int(goal['id']), changes)
    _emit(ds, int(goal['id']), 'goal_updated', {'fields': sorted(k for k in changes
                                                                  if k != 'updated_at')})
    return load_goal(ds, goal['id']) or goal


def _action_for_status(current: str, target: str) -> str:
    if target == 'CANCELLED':
        return 'cancel'
    action = _STATUS_ACTIONS.get((current, target))
    if not action:
        raise PerformanceError('PERF_GOAL_INVALID_STATE',
                               '目标状态 %s → %s 不被允许' % (current, target), 409)
    return action


def update_progress(ds, goal_id: Any, *, progress_pct: Any = None,
                    current_value: Any = None, status: Optional[str] = None,
                    actor: Optional[Dict[str, Any]] = None,
                    reason: Optional[str] = None) -> Dict[str, Any]:
    """进度/实际值更新（0–100，超界 422）；显式 status 转交 `_transition_goal`。"""
    goal = _must_goal(ds, goal_id)
    if not can_write_goal(ds, actor, goal):
        raise PerformanceError('PERF_GOAL_FORBIDDEN', '无权更新该目标进度', 403)
    changes: Dict[str, Any] = {}
    if progress_pct is not None:
        changes['progress_pct'] = _validate_progress(progress_pct)
    if current_value is not None:
        try:
            changes['current_value'] = float(current_value)
        except (TypeError, ValueError):
            raise PerformanceError('PERF_CURRENT_VALUE_INVALID',
                                   'current_value 数值非法', 422)
    if changes:
        changes['updated_at'] = _now()
        with ds.transaction():
            ds.update(GOAL_TABLE, int(goal['id']), changes)
        _emit(ds, int(goal['id']), 'goal_progress_updated',
              {k: v for k, v in changes.items() if k != 'updated_at'})
    if status is not None and str(status) != str(goal.get('status')):
        action = _action_for_status(str(goal.get('status')), str(status))
        goal = _transition_goal(ds, actor, load_goal(ds, int(goal['id'])) or goal,
                                action, reason=reason)
    return load_goal(ds, int(goal['id'])) or goal


def publish_goal(ds, goal_id: Any, actor: Optional[Dict[str, Any]] = None
                 ) -> Dict[str, Any]:
    goal = _must_goal(ds, goal_id)
    return _transition_goal(ds, actor, goal, 'publish')


def cancel_goal(ds, goal_id: Any, actor: Optional[Dict[str, Any]] = None,
                reason: Optional[str] = None) -> Dict[str, Any]:
    goal = _must_goal(ds, goal_id)
    return _transition_goal(ds, actor, goal, 'cancel', reason=reason)


def cascade_goal(ds, source_goal_id: Any, targets: Iterable[Dict[str, Any]],
                 actor: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """级联复制目标（D04）：复制定义到目标 owner，不联动更新；幂等跳过已存在。"""
    source = load_goal(ds, source_goal_id)
    if not source:
        raise PerformanceError('PERF_GOAL_NOT_FOUND', '来源目标不存在', 404)
    results: List[Dict[str, Any]] = []
    for raw in targets or ():
        target = dict(raw or {})
        owner_type = str(target.get('owner_type') or source['owner_type'])
        owner_id = target.get('owner_id')
        if owner_id in (None, ''):
            raise PerformanceError('PERF_GOAL_OWNER_INVALID', '级联目标缺少 owner_id', 422)
        existing = _tenant_scoped_one(
            ds,
            'SELECT * FROM goals WHERE source_goal_id = ? AND source_type = ? '
            'AND owner_type = ? AND owner_id = ? AND status != ?',
            (int(source['id']), 'CASCADE', owner_type, int(owner_id), 'CANCELLED'))
        if existing:
            results.append(existing)
            continue
        same_scope = (owner_type == source.get('owner_type')
                      and str(target.get('period_start') or source['period_start'])[:10]
                      == str(source['period_start'])[:10])
        payload = {
            'title': target.get('title') or source['title'],
            'description': target.get('description', source.get('description')),
            'goal_type': target.get('goal_type') or source['goal_type'],
            'owner_type': owner_type,
            'owner_id': owner_id,
            'org_id': target.get('org_id', source.get('org_id')),
            'parent_goal_id': source['id'] if same_scope else target.get('parent_goal_id'),
            'period_start': target.get('period_start') or source['period_start'],
            'period_end': target.get('period_end') or source['period_end'],
            'metric_name': source.get('metric_name'),
            'target_value': source.get('target_value'),
            'unit': source.get('unit'),
            'progress_direction': source.get('progress_direction') or 'INCREASE',
            'weight': source.get('weight'),
            'visibility': target.get('visibility') or source.get('visibility') or 'PRIVATE',
            'source_type': 'CASCADE',
            'source_goal_id': int(source['id']),
        }
        results.append(create_goal(ds, payload, actor))
    return results
