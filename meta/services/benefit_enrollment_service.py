# -*- coding: utf-8 -*-
"""HCM 福利参保服务（B5-T6）：参保状态机 + 计算快照冻结。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md §C7 / §C8
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T6

职责:
  · create_draft：组解析（S9）→ 计划资格（S8）→ 窗口校验 → 区间重叠 → 落 DRAFT
  · 状态迁移：submit / approve / reject / activate / terminate / cancel / waive
    一律走 meta.core.state_action.apply_state（目标状态只来自 YAML transitions）
  · activate：调 benefit_rate_service.calculate，冻结金额与 calc_snapshot_json
  · 家属：只存 dependent_id FK，资格由 evaluate_dependent_eligibility 把关
  · list_by_employee：按员工列出（可给定 as_of 过滤生效区间）

约定:
  · 主数据写只走 MetaRepository；读用带 tenant_id 的 SELECT。
  · 状态不改写裸 SQL；DRAFT 由建表默认值落库，服务不显式写 status。
  · waive 为终态，不产生缴费；AUTO_ENROLL 只体现在 source（不新增状态）。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.meta_repository import MetaRepository
from meta.core.transition_service import TransitionConflict
from meta.services import benefit_eligibility_service as eligibility_service
from meta.services import benefit_plan_service as plan_service
from meta.services import benefit_rate_service as rate_service

_ENTITY = 'benefit_enrollment'
_TABLE = 'benefit_enrollments'
_DEP_ENTITY = 'benefit_enrollment_dependent'
_DEP_TABLE = 'benefit_enrollment_dependents'
_WINDOW_TABLE = 'benefit_enrollment_windows'

#: 开放区间（无 effective_to）用于重叠判定的上界
_OPEN_END = '9999-12-31'
#: 不参与重叠判定的终态
_CLOSED_STATUSES = ('CANCELLED', 'ENDED')
#: 「一人一组」校验计入的在途 / 生效状态
_OPEN_GROUP_STATUSES = ('SUBMITTED', 'APPROVED', 'ACTIVE')

STATUS_DRAFT = 'DRAFT'

CODE_NOT_FOUND = 'BENEFIT_ENROLLMENT_NOT_FOUND'
CODE_STATE_INVALID = 'BENEFIT_ENROLLMENT_STATE_INVALID'
CODE_OVERLAP = 'BENEFIT_ENROLLMENT_OVERLAP'
CODE_DUPLICATE = 'BENEFIT_ENROLLMENT_DUPLICATE'
CODE_WINDOW_CLOSED = 'BENEFIT_WINDOW_CLOSED'
CODE_DEPENDENT_NOT_ELIGIBLE = 'BENEFIT_DEPENDENT_NOT_ELIGIBLE'
CODE_ELIGIBILITY_FAILED = 'BENEFIT_ELIGIBILITY_FAILED'
CODE_INVALID = 'BENEFIT_STATE_INVALID'


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _as_iso(value: Any) -> Optional[str]:
    """date / datetime / 字符串 → 'YYYY-MM-DD'；空值返回 None。"""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if len(text) >= 10 else text


def _rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _repo(conn, tenant_id: int, object_id: str) -> MetaRepository:
    return MetaRepository(conn, object_id, tenant_id=tenant_id)


def _require(conn, tenant_id: int, enrollment_id: Any) -> Dict[str, Any]:
    row = _repo(conn, tenant_id, _ENTITY).fetch(enrollment_id)
    if row is None:
        raise ValueError('%s: 参保记录 %s 不存在'
                         % (CODE_NOT_FOUND, enrollment_id))
    return row


def _require_payload(payload: Mapping[str, Any],
                     required: Sequence[str]) -> Dict[str, Any]:
    data = {key: value for key, value in dict(payload or {}).items()
            if value is not None}
    missing = [name for name in required if data.get(name) in (None, '')]
    if missing:
        raise ValueError('%s: 参保草稿缺少必填字段 %s'
                         % (CODE_INVALID, ','.join(missing)))
    return data


def _overlaps(a_from: str, a_to: Optional[str],
              b_from: str, b_to: Optional[str]) -> bool:
    """闭区间相交判定；空 to 视为无限延伸。"""
    return a_from <= (b_to or _OPEN_END) and b_from <= (a_to or _OPEN_END)


# ----------------------------------------------------------------------
# 前置校验
# ----------------------------------------------------------------------
def _assert_no_overlap(conn, tenant_id: int, employee_id: Any, plan_id: Any,
                       option_id: Any, effective_from: str,
                       effective_to: Optional[str],
                       group_id: Any) -> None:
    """同一 员工+计划+选项 的区间重叠与「一人一组」一致性校验。"""
    rows = _rows(
        conn,
        'SELECT id, plan_id, option_id, benefit_group_id, effective_from, '
        'effective_to, status FROM %s WHERE tenant_id = ? AND employee_id = ? '
        'AND plan_id = ? AND COALESCE(option_id, 0) = ?' % _TABLE,
        (tenant_id, employee_id, plan_id, option_id or 0))
    for row in rows:
        if str(row.get('status') or '').upper() in _CLOSED_STATUSES:
            continue
        if _overlaps(effective_from, effective_to,
                     _as_iso(row.get('effective_from')) or '',
                     _as_iso(row.get('effective_to'))):
            raise ValueError(
                '%s: 员工 %s 在计划 %s / 选项 %s 的区间 %s~%s 与参保 %s 重叠'
                % (CODE_OVERLAP, employee_id, plan_id, option_id,
                   effective_from, effective_to or _OPEN_END, row.get('id')))

    # 一人一组：在途 / 生效参保必须落在解析出的同一福利组
    placeholders = ','.join('?' for _ in _OPEN_GROUP_STATUSES)
    groups = _rows(
        conn,
        'SELECT DISTINCT benefit_group_id FROM %s WHERE tenant_id = ? '
        'AND employee_id = ? AND status IN (%s)'
        % (_TABLE, placeholders),
        [tenant_id, employee_id] + list(_OPEN_GROUP_STATUSES))
    foreign = [row['benefit_group_id'] for row in groups
               if str(row.get('benefit_group_id')) != str(group_id)]
    if foreign:
        raise ValueError(
            '%s: 员工 %s 已在福利组 %s 参保，与本次解析的组 %s 不一致（一人一组）'
            % (CODE_OVERLAP, employee_id,
               ','.join(str(item) for item in foreign), group_id))


def _assert_window(conn, tenant_id: int, window_id: Any, group_id: Any,
                   day: str, employee_id: Any) -> None:
    """窗口校验：存在、OPEN、日期在区间内、适用组匹配、allow_changes 允许。"""
    rows = _rows(
        conn,
        'SELECT * FROM %s WHERE id = ? AND tenant_id = ?' % _WINDOW_TABLE,
        (window_id, tenant_id))
    if not rows:
        raise ValueError('%s: 参保窗口 %s 不存在' % (CODE_WINDOW_CLOSED, window_id))
    window = rows[0]
    if str(window.get('status') or '').upper() != 'OPEN':
        raise ValueError('%s: 参保窗口 %s 当前状态 %s 非 OPEN'
                         % (CODE_WINDOW_CLOSED, window_id, window.get('status')))

    starts_at = _as_iso(window.get('starts_at'))
    ends_at = _as_iso(window.get('ends_at'))
    if (starts_at and day < starts_at) or (ends_at and day > ends_at):
        raise ValueError('%s: 生效日期 %s 不在窗口 %s 的 %s~%s 内'
                         % (CODE_WINDOW_CLOSED, day, window_id,
                            starts_at, ends_at))

    window_group = window.get('benefit_group_id')
    if window_group not in (None, '') and str(window_group) != str(group_id):
        raise ValueError('%s: 参保窗口 %s 仅适用于福利组 %s'
                         % (CODE_WINDOW_CLOSED, window_id, window_group))

    if not window.get('allow_changes'):
        placeholders = ','.join('?' for _ in _OPEN_GROUP_STATUSES)
        existed = _rows(
            conn,
            'SELECT id FROM %s WHERE tenant_id = ? AND employee_id = ? '
            'AND status IN (%s)' % (_TABLE, placeholders),
            [tenant_id, employee_id] + list(_OPEN_GROUP_STATUSES))
        if existed:
            raise ValueError('%s: 参保窗口 %s 不允许变更已生效参保'
                             % (CODE_WINDOW_CLOSED, window_id))


# ----------------------------------------------------------------------
# 建草稿
# ----------------------------------------------------------------------
def create_draft(conn, tenant_id: int,
                 payload: Mapping[str, Any]) -> Dict[str, Any]:
    """建参保草稿：组解析 → 计划资格 → 窗口 → 区间重叠 → 冻结薪资口径。"""
    data = _require_payload(payload, ('employee_id', 'employment_id',
                                      'plan_id', 'effective_from'))
    employee_id = data['employee_id']
    employment_id = data['employment_id']
    plan_id = data['plan_id']
    option_id = data.get('option_id')
    effective_from = _as_iso(data['effective_from'])
    effective_to = _as_iso(data.get('effective_to'))
    data['effective_from'] = effective_from
    if effective_to:
        data['effective_to'] = effective_to
    if effective_to and effective_to < effective_from:
        raise ValueError('%s: effective_to(%s) 早于 effective_from(%s)'
                         % (CODE_INVALID, effective_to, effective_from))
    if len(effective_from) < 10:
        raise ValueError('%s: effective_from 需为完整日期' % CODE_INVALID)

    group = plan_service.resolve_group(conn, tenant_id, employee_id,
                                       employment_id, effective_from)
    eligibility = eligibility_service.evaluate_plan_eligibility(
        conn, tenant_id, employee_id, employment_id, plan_id, option_id,
        effective_from)
    if not eligibility.get('eligible'):
        raise ValueError('%s: 员工 %s 不满足计划 %s 的资格条件（%s）'
                         % (CODE_ELIGIBILITY_FAILED, employee_id, plan_id,
                            eligibility.get('reason') or
                            ','.join(str(item) for item
                                     in eligibility.get('unmatched') or ())))

    if data.get('window_id') not in (None, ''):
        _assert_window(conn, tenant_id, data['window_id'], group['id'],
                       effective_from, employee_id)

    _assert_no_overlap(conn, tenant_id, employee_id, plan_id, option_id,
                       effective_from, effective_to, group['id'])

    profile = plan_service.resolve_payroll_profile(conn, tenant_id,
                                                   employment_id,
                                                   effective_from)
    data['benefit_group_id'] = group['id']
    data['payroll_profile_id'] = profile['id']

    repo = _repo(conn, tenant_id, _ENTITY)
    now = repo.now()
    data.setdefault('created_at', now)
    data['updated_at'] = now
    try:
        new_id = repo.insert(data, audit=False)
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if 'UNIQUE' in message.upper():
            raise ValueError(
                '%s: 员工 %s 在计划 %s / 选项 %s 的版本 %s 已存在'
                % (CODE_DUPLICATE, employee_id, plan_id, option_id,
                   effective_from))
        raise ValueError('%s: 参保草稿写入失败（%s）' % (CODE_INVALID, message))
    return repo.fetch(new_id)


# ----------------------------------------------------------------------
# 状态迁移
# ----------------------------------------------------------------------
def _apply_action(conn, tenant_id: int, row: Mapping[str, Any], action: str,
                  extra_fields: Optional[Mapping[str, Any]] = None) -> None:
    """状态写回统一入口；非法迁移映射为 BENEFIT_ENROLLMENT_STATE_INVALID。"""
    from meta.core.state_action import apply_state

    fields = {key: value for key, value in dict(extra_fields or {}).items()
              if value is not None}
    try:
        apply_state(conn, _ENTITY, _TABLE, action, row['id'],
                    extra_fields=fields, audit=False)
    except TransitionConflict as exc:
        raise ValueError('%s: 参保 %s 无法执行 %s（%s）'
                         % (CODE_STATE_INVALID, row['id'], action, exc))


def _transition(conn, tenant_id: int, enrollment_id: Any, action: str,
                extra_fields: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    row = _require(conn, tenant_id, enrollment_id)
    _apply_action(conn, tenant_id, row, action, extra_fields)
    return _require(conn, tenant_id, enrollment_id)


def submit(conn, tenant_id: int, enrollment_id: Any) -> Dict[str, Any]:
    """DRAFT → SUBMITTED。"""
    return _transition(conn, tenant_id, enrollment_id, 'submit')


def approve(conn, tenant_id: int, enrollment_id: Any) -> Dict[str, Any]:
    """SUBMITTED → APPROVED。"""
    return _transition(conn, tenant_id, enrollment_id, 'approve')


def reject(conn, tenant_id: int, enrollment_id: Any,
           reason: Any = None) -> Dict[str, Any]:
    """SUBMITTED → REJECTED，原因落 change_reason。"""
    return _transition(conn, tenant_id, enrollment_id, 'reject',
                       {'change_reason': reason})


def activate(conn, tenant_id: int, enrollment_id: Any) -> Dict[str, Any]:
    """APPROVED → ACTIVE；按费率 / 保额算一次并冻结计算快照。"""
    row = _require(conn, tenant_id, enrollment_id)
    if str(row.get('status') or '').upper() != 'APPROVED':
        raise ValueError('%s: 参保 %s 当前状态 %s 不可激活'
                         % (CODE_STATE_INVALID, enrollment_id, row.get('status')))

    result = rate_service.calculate(
        conn, tenant_id, row['plan_id'], row.get('option_id'),
        row['employee_id'], row['employment_id'], row['effective_from'])
    fields = {
        'coverage_amount': float(result['coverage_amount']),
        'employee_contribution': float(result['employee_amount']),
        'employer_contribution': float(result['employer_amount']),
        'currency_id': result['currency_id'],
        'calc_snapshot_json': json.dumps(result['snapshot'],
                                         ensure_ascii=False, default=str),
    }
    if result.get('payroll_profile_id') not in (None, ''):
        fields['payroll_profile_id'] = result['payroll_profile_id']

    _apply_action(conn, tenant_id, row, 'activate', fields)
    return _require(conn, tenant_id, enrollment_id)


def terminate(conn, tenant_id: int, enrollment_id: Any, effective_to: Any,
              reason: Any = None) -> Dict[str, Any]:
    """ACTIVE → ENDED；写失效日期与终止原因。"""
    day = _as_iso(effective_to)
    if day is None:
        raise ValueError('%s: 终止需给出 effective_to' % CODE_INVALID)
    return _transition(conn, tenant_id, enrollment_id, 'terminate',
                       {'effective_to': day, 'change_reason': reason})


def cancel(conn, tenant_id: int, enrollment_id: Any,
           reason: Any = None) -> Dict[str, Any]:
    """DRAFT / SUBMITTED → CANCELLED。"""
    return _transition(conn, tenant_id, enrollment_id, 'cancel',
                       {'change_reason': reason})


def waive(conn, tenant_id: int, enrollment_id: Any,
          reason: Any = None) -> Dict[str, Any]:
    """DRAFT / SUBMITTED → WAIVED（终态，不产生缴费）。"""
    return _transition(conn, tenant_id, enrollment_id, 'waive',
                       {'change_reason': reason})


# ----------------------------------------------------------------------
# 家属
# ----------------------------------------------------------------------
def add_dependent(conn, tenant_id: int, enrollment_id: Any,
                  dependent_id: Any) -> Dict[str, Any]:
    """挂家属：资格通过后只落 dependent_id FK，不复制 PII。"""
    row = _require(conn, tenant_id, enrollment_id)
    eligibility_service.evaluate_dependent_eligibility(
        conn, tenant_id, dependent_id, row['plan_id'], row['effective_from'])

    repo = _repo(conn, tenant_id, _DEP_ENTITY)
    now = repo.now()
    data = {
        'enrollment_id': enrollment_id,
        'dependent_id': dependent_id,
        'coverage_from': row['effective_from'],
        'status': 'active',
        'created_at': now,
        'updated_at': now,
    }
    try:
        new_id = repo.insert(data, audit=False)
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if 'UNIQUE' in message.upper():
            raise ValueError('%s: 参保 %s 已挂家属 %s'
                             % (CODE_DUPLICATE, enrollment_id, dependent_id))
        raise ValueError('%s: 家属写入失败（%s）' % (CODE_INVALID, message))
    return repo.fetch(new_id)


def remove_dependent(conn, tenant_id: int, enrollment_id: Any,
                     dependent_id: Any, coverage_to: Any = None) -> Dict[str, Any]:
    """解绑家属：置 INACTIVE 并写 coverage_to（默认当天）。"""
    _require(conn, tenant_id, enrollment_id)
    repo = _repo(conn, tenant_id, _DEP_ENTITY)
    rows = repo.query('enrollment_id = ? AND dependent_id = ? AND status = ?',
                      (enrollment_id, dependent_id, 'active'), order_by='id')
    if not rows:
        raise ValueError('%s: 参保 %s 未挂生效中的家属 %s'
                         % (CODE_NOT_FOUND, enrollment_id, dependent_id))
    day = _as_iso(coverage_to) or date.today().isoformat()
    repo.update_allowed(rows[0]['id'],
                        {'status': 'inactive', 'coverage_to': day,
                         'updated_at': repo.now()},
                        audit=False)
    return repo.fetch(rows[0]['id'])


# ----------------------------------------------------------------------
# 查询
# ----------------------------------------------------------------------
def list_by_employee(conn, tenant_id: int, employee_id: Any,
                     as_of: Any = None) -> List[Dict[str, Any]]:
    """按员工列参保；给定 as_of 时只返回区间覆盖该日的行。"""
    sql = ('SELECT * FROM %s WHERE tenant_id = ? AND employee_id = ?' % _TABLE)
    params: List[Any] = [tenant_id, employee_id]
    if as_of not in (None, ''):
        day = _as_iso(as_of)
        sql += (" AND effective_from <= ? AND COALESCE(NULLIF(effective_to, ''), '%s') >= ?"
                % _OPEN_END)
        params.extend([day, day])
    sql += ' ORDER BY effective_from DESC, id DESC'
    return _rows(conn, sql, params)


__all__ = [
    'CODE_DEPENDENT_NOT_ELIGIBLE', 'CODE_DUPLICATE', 'CODE_ELIGIBILITY_FAILED',
    'CODE_INVALID', 'CODE_NOT_FOUND', 'CODE_OVERLAP', 'CODE_STATE_INVALID',
    'CODE_WINDOW_CLOSED', 'STATUS_DRAFT', 'activate', 'add_dependent',
    'approve', 'cancel', 'create_draft', 'list_by_employee', 'reject',
    'remove_dependent', 'submit', 'terminate', 'waive',
]