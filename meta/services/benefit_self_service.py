# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 参保自助需批量读取计划资格 profile / 条件行 / 开放窗口 / 本人参保，
#   全部按 tenant_id + employee_id 收敛，避免逐计划 N+1；写入仍只走福利服务。
"""HCM 福利参保自助服务（B5-T10）：员工侧「我的福利」数据与动作。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md §C7 / §C8
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T10

职责:
  · list_available_plans：本人可参保计划（批量资格，不 N+1）+ 开放窗口 + 计划选项
  · list_my_enrollments：本人参保（含计划名 / 选项名，单次 JOIN）
  · enroll：以 ``source='SELF'`` 走 benefit_enrollment_service.create_draft
  · submit / cancel / waive：只允许操作本人参保
  · 家属：读取本人 dependents；挂接 / 解除仍走参保服务校验资格

约定:
  · 员工身份一律来自 SelfContext（employee_id / employment_id / party_id）。
  · 任职取在职记录（status='active'），再入职取最近起聘；无在职记录直接报错。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.tenant_context import current_tenant_id
from meta.services import benefit_eligibility_service as eligibility_service
from meta.services import benefit_enrollment_service as enrollment_service
from meta.services import benefit_plan_service as plan_service

CODE_NO_EMPLOYMENT = 'BENEFIT_EMPLOYMENT_MISSING'
CODE_NOT_FOUND = enrollment_service.CODE_NOT_FOUND
CODE_INVALID = enrollment_service.CODE_INVALID

_OPEN_END = '9999-12-31'
#: 视为「在途 / 已生效」的参保状态（用于判断该计划是否已参保）
_ENROLLED_STATUSES = ('SUBMITTED', 'APPROVED', 'ACTIVE')


def _tenant() -> int:
    return current_tenant_id()


def _day(value: Any = None) -> date:
    if value in (None, ''):
        return date.today()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _employment_id(conn, tenant_id: int, ctx: Any) -> Any:
    """在职任职 id（再入职取最近起聘）；无在职记录 → BENEFIT_EMPLOYMENT_MISSING。

    SelfContext.employment_id 在平台上可能与 employees.id 同值，故先按归属校验，
    校验不通过再按 employee_id / party_id 查在职任职，避免把员工 id 当任职 id 落库。
    """
    if ctx.employment_id not in (None, ''):
        hit = _rows(
            conn,
            'SELECT id FROM employment WHERE tenant_id = ? AND id = ? '
            'AND (employee_id = ? OR (employee_id IS NULL AND person_id = ?))',
            (tenant_id, ctx.employment_id, ctx.employee_id, ctx.party_id))
        if hit:
            return hit[0]['id']
    rows = _rows(
        conn,
        "SELECT id FROM employment WHERE tenant_id = ? AND status = 'active' "
        'AND (employee_id = ? OR (employee_id IS NULL AND person_id = ?)) '
        "ORDER BY COALESCE(service_start_date, '') DESC, id DESC",
        (tenant_id, ctx.employee_id, ctx.party_id))
    if not rows:
        raise ValueError('%s: 员工 %s 无在职任职记录，无法参保'
                         % (CODE_NO_EMPLOYMENT, ctx.employee_id))
    return rows[0]['id']


def _assert_owner(conn, tenant_id: int, employee_id: Any,
                  enrollment_id: Any) -> Dict[str, Any]:
    """本人参保校验：非本人一律按不存在处理，不暴露他人数据。"""
    rows = _rows(
        conn,
        'SELECT * FROM benefit_enrollments WHERE tenant_id = ? AND id = ? '
        'AND employee_id = ?',
        (tenant_id, enrollment_id, employee_id))
    if not rows:
        raise ValueError('%s: 参保记录 %s 不存在'
                         % (CODE_NOT_FOUND, enrollment_id))
    return rows[0]


# ----------------------------------------------------------------------
# 批量资格（S8：上下文 / 档案 / 条件行各一次查询）
# ----------------------------------------------------------------------
def _batch_eligibility(conn, tenant_id: int, ctx: Any, day: date,
                       group: Mapping[str, Any],
                       plans: Sequence[Mapping[str, Any]]) -> Dict[Any, Dict[str, Any]]:
    context = eligibility_service.build_context(
        conn, tenant_id, ctx.employee_id, ctx.employment_id, day)

    group_profile = None
    group_rows = _rows(
        conn,
        'SELECT * FROM benefit_eligibility_profiles WHERE tenant_id = ? '
        'AND benefit_group_id = ? AND benefit_plan_id IS NULL '
        "AND status = 'active' AND effective_from <= ? "
        "AND COALESCE(NULLIF(effective_to, ''), '%s') >= ? ORDER BY id"
        % _OPEN_END,
        (tenant_id, group['id'], day.isoformat(), day.isoformat()))
    if len(group_rows) > 1:
        raise ValueError('%s: 福利组 %s 命中 %d 个生效资格档案'
                         % (plan_service.CODE_PROFILE_AMBIGUOUS, group['id'],
                            len(group_rows)))
    if group_rows:
        group_profile = group_rows[0]

    plan_ids = [plan['id'] for plan in plans]
    plan_profiles: Dict[Any, Dict[str, Any]] = {}
    if plan_ids:
        rows = _rows(
            conn,
            'SELECT * FROM benefit_eligibility_profiles WHERE tenant_id = ? '
            'AND benefit_plan_id IN (%s) AND status = \'active\' '
            "AND effective_from <= ? AND COALESCE(NULLIF(effective_to, ''), '%s') >= ? "
            'ORDER BY id' % (','.join('?' for _ in plan_ids), _OPEN_END),
            [tenant_id] + plan_ids + [day.isoformat(), day.isoformat()])
        for row in rows:
            plan_profiles.setdefault(row['benefit_plan_id'], []).append(row)
        for plan_id, items in list(plan_profiles.items()):
            if len(items) > 1:
                raise ValueError('%s: 计划 %s 命中 %d 个生效资格档案'
                                 % (plan_service.CODE_PROFILE_AMBIGUOUS, plan_id,
                                    len(items)))
            plan_profiles[plan_id] = items[0]

    profile_ids = [row['id'] for row in plan_profiles.values()]
    if group_profile:
        profile_ids.append(group_profile['id'])
    criteria_map: Dict[Any, List[Dict[str, Any]]] = {}
    if profile_ids:
        rows = _rows(
            conn,
            'SELECT * FROM benefit_eligibility_criteria WHERE tenant_id = ? '
            'AND profile_id IN (%s) ORDER BY sort_order, id'
            % ','.join('?' for _ in profile_ids),
            [tenant_id] + profile_ids)
        for row in rows:
            criteria_map.setdefault(row['profile_id'], []).append(row)

    results: Dict[Any, Dict[str, Any]] = {}
    for plan in plans:
        profile = plan_profiles.get(plan['id']) or group_profile
        if profile is None:
            results[plan['id']] = {'eligible': True, 'scope': None,
                                   'profile_id': None, 'reasons': []}
            continue
        evaluated = eligibility_service.evaluate_profile(
            profile, criteria_map.get(profile['id'], []), context)
        results[plan['id']] = {
            'eligible': bool(evaluated.get('eligible')),
            'scope': 'PLAN' if plan_profiles.get(plan['id']) else 'GROUP',
            'profile_id': profile['id'],
            'reasons': evaluated.get('unmatched') or [],
        }
    return results


def _open_windows(conn, tenant_id: int, group_id: Any,
                  day: date) -> List[Dict[str, Any]]:
    """组在 day 开放的参保窗口（组为空视为全组通用）。"""
    return _rows(
        conn,
        "SELECT * FROM benefit_enrollment_windows WHERE tenant_id = ? "
        "AND status = 'OPEN' AND benefit_group_id IN (?, 0) "
        "AND starts_at <= ? AND COALESCE(NULLIF(ends_at, ''), '%s') >= ? "
        'ORDER BY starts_at DESC, id DESC' % _OPEN_END,
        (tenant_id, group_id, day.isoformat(), day.isoformat()))


def list_available_plans(conn, ctx: Any, as_of: Any = None) -> Dict[str, Any]:
    """本人可参保计划：资格批量求值 + 窗口 + 选项 + 已参保标记。"""
    tenant_id = _tenant()
    day = _day(as_of)
    employment_id = _employment_id(conn, tenant_id, ctx)
    try:
        group = plan_service.resolve_group(conn, tenant_id, ctx.employee_id,
                                           employment_id, day)
    except ValueError as exc:
        # 员工尚未纳入任何福利组属正常状态（非参数错误）：返回空清单，
        # 前端按 el-empty 呈现。任职合法性已由 _employment_id 保证，
        # 故此处的 GROUP_NOT_FOUND 只会是「无生效福利组」。
        if str(exc).startswith(plan_service.CODE_GROUP_NOT_FOUND):
            return {'as_of': day.isoformat(), 'benefit_group': None,
                    'window': None, 'plans': [],
                    'notice': plan_service.CODE_GROUP_NOT_FOUND}
        raise
    plans = plan_service.list_group_plans(conn, tenant_id, group['id'], day)
    eligibility = _batch_eligibility(conn, tenant_id, ctx, day, group, plans)
    windows = _open_windows(conn, tenant_id, group['id'], day)

    enrolled = _rows(
        conn,
        'SELECT plan_id, status FROM benefit_enrollments WHERE tenant_id = ? '
        'AND employee_id = ? AND status IN (%s)'
        % ','.join('?' for _ in _ENROLLED_STATUSES),
        [tenant_id, ctx.employee_id] + list(_ENROLLED_STATUSES))
    enrolled_map = {row['plan_id']: row['status'] for row in enrolled}

    window = windows[0] if windows else None
    items: List[Dict[str, Any]] = []
    for plan in plans:
        result = eligibility.get(plan['id']) or {'eligible': False}
        items.append({
            'plan_id': plan['id'],
            'plan_code': plan.get('code'),
            'plan_name': plan.get('name'),
            'contribution_item_code': plan.get('contribution_item_code'),
            'is_plan_not_in_program': plan.get('is_plan_not_in_program'),
            'options': [
                {
                    'id': opt.get('option_id'),
                    'code': opt.get('option_code'),
                    'name': opt.get('option_name'),
                    'coverage_target': opt.get('coverage_target'),
                    'is_default': opt.get('is_default'),
                }
                for opt in (plan.get('options') or [])
            ],
            'eligible': bool(result.get('eligible')),
            'eligibility_scope': result.get('scope'),
            'eligibility_reasons': result.get('reasons') or [],
            'enrolled_status': enrolled_map.get(plan['id']),
        })
    return {
        'as_of': day.isoformat(),
        'benefit_group': {
            'id': group['id'], 'code': group.get('code'),
            'name': group.get('name'),
            'waiting_period_value': group.get('waiting_period_value'),
            'waiting_period_unit': group.get('waiting_period_unit'),
        },
        'window': window,
        'plans': items,
    }


def list_my_enrollments(conn, ctx: Any) -> List[Dict[str, Any]]:
    """本人参保（计划 / 选项 / 窗口名一次 JOIN，避免逐行回查）。"""
    tenant_id = _tenant()
    return _rows(
        conn,
        'SELECT e.*, p.code AS plan_code, p.name AS plan_name, '
        'o.code AS option_code, o.name AS option_name '
        'FROM benefit_enrollments e '
        'LEFT JOIN benefit_plans p ON p.id = e.plan_id AND p.tenant_id = e.tenant_id '
        'LEFT JOIN benefit_options o ON o.id = e.option_id AND o.tenant_id = e.tenant_id '
        'WHERE e.tenant_id = ? AND e.employee_id = ? '
        'ORDER BY e.effective_from DESC, e.id DESC',
        (tenant_id, ctx.employee_id))


def enroll(conn, ctx: Any, payload: Mapping[str, Any]) -> Dict[str, Any]:
    """本人参保：补全身份与来源后走 create_draft（组解析 / 资格 / 窗口 / 重叠）。"""
    tenant_id = _tenant()
    data = dict(payload or {})
    data['employee_id'] = ctx.employee_id
    data['employment_id'] = _employment_id(conn, tenant_id, ctx)
    data.setdefault('source', 'SELF_SERVICE')
    return enrollment_service.create_draft(conn, tenant_id, data)


def submit(conn, ctx: Any, enrollment_id: Any) -> Dict[str, Any]:
    tenant_id = _tenant()
    _assert_owner(conn, tenant_id, ctx.employee_id, enrollment_id)
    return enrollment_service.submit(conn, tenant_id, enrollment_id)


def cancel(conn, ctx: Any, enrollment_id: Any,
           reason: Any = None) -> Dict[str, Any]:
    tenant_id = _tenant()
    _assert_owner(conn, tenant_id, ctx.employee_id, enrollment_id)
    return enrollment_service.cancel(conn, tenant_id, enrollment_id, reason)


def waive(conn, ctx: Any, enrollment_id: Any,
          reason: Any = None) -> Dict[str, Any]:
    tenant_id = _tenant()
    _assert_owner(conn, tenant_id, ctx.employee_id, enrollment_id)
    return enrollment_service.waive(conn, tenant_id, enrollment_id, reason)


# ----------------------------------------------------------------------
# 家属
# ----------------------------------------------------------------------
def list_dependents(conn, ctx: Any) -> List[Dict[str, Any]]:
    """本人家属（归属员工 person_id）。"""
    if ctx.party_id in (None, ''):
        return []
    return _rows(
        conn,
        'SELECT id, full_name, relationship_code, birth_date, gender_code, '
        'is_benefit_eligible, effective_start_date, effective_end_date '
        'FROM dependents WHERE tenant_id = ? AND person_id = ? '
        'ORDER BY effective_start_date DESC, id DESC',
        (_tenant(), ctx.party_id))


def _assert_dependent_owner(conn, tenant_id: int, ctx: Any,
                            dependent_id: Any) -> None:
    rows = _rows(
        conn,
        'SELECT id FROM dependents WHERE tenant_id = ? AND id = ? AND person_id = ?',
        (tenant_id, dependent_id, ctx.party_id))
    if not rows:
        raise ValueError('%s: 家属 %s 不属于当前员工'
                         % (CODE_INVALID, dependent_id))


def add_dependent(conn, ctx: Any, enrollment_id: Any,
                  dependent_id: Any) -> Dict[str, Any]:
    tenant_id = _tenant()
    _assert_owner(conn, tenant_id, ctx.employee_id, enrollment_id)
    _assert_dependent_owner(conn, tenant_id, ctx, dependent_id)
    return enrollment_service.add_dependent(conn, tenant_id, enrollment_id,
                                            dependent_id)


def remove_dependent(conn, ctx: Any, enrollment_id: Any,
                     dependent_id: Any) -> Dict[str, Any]:
    tenant_id = _tenant()
    _assert_owner(conn, tenant_id, ctx.employee_id, enrollment_id)
    _assert_dependent_owner(conn, tenant_id, ctx, dependent_id)
    return enrollment_service.remove_dependent(conn, tenant_id, enrollment_id,
                                               dependent_id)


__all__ = [
    'CODE_NO_EMPLOYMENT',
    'add_dependent', 'cancel', 'enroll', 'list_available_plans',
    'list_dependents', 'list_my_enrollments', 'remove_dependent', 'submit',
    'waive',
]