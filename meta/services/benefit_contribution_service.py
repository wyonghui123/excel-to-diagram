# -*- coding: utf-8 -*-
"""HCM 福利缴费服务（B5-T7）：周期生成 → 薪资镜像 → 冲销。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md §3.5 / §C12 / §C13
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T7

职责:
  · generate_for_period：周期门禁（仅 OPEN）→ 取当期 ACTIVE 参保 → 读参保快照金额
    → 落 benefit_contributions（PENDING）→ 镜像薪资输入行 → POSTED
  · void：交易事实状态 PENDING/POSTED → VOID + 同事务删除已镜像的薪资输入行
  · list_by_period：按薪酬周期列出缴费（带员工 / 计划）

约定:
  · 金额只读参保快照（T7.3），本服务不重算、不做补差 / 拖欠（T7.7）。
  · 薪资行唯一写入口 = attendance_payroll_export_service.add_payroll_line（C8 / L6）。
  · 幂等键 = ux_benefit_contribution_enrollment_period；重跑计 skipped 不重镜像。
  · 交易事实无独立状态机：post / void 经 MetaRepository 白名单字段写回。

# ALLOW_RAW_SQL: 读查询与冲销删除明细行均带 tenant_id；状态写走 MetaRepository。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.meta_repository import MetaRepository
from meta.services import attendance_payroll_export_service as payroll_export
from meta.services import payroll_item_service as item_service

_ENTITY = 'benefit_contribution'
_TABLE = 'benefit_contributions'
_PERIOD_TABLE = 'payroll_periods'
_ENROLLMENT_TABLE = 'benefit_enrollments'
_PLAN_TABLE = 'benefit_plans'
_LINE_TABLE = 'attendance_payroll_input_lines'

STATUS_PENDING = 'PENDING'
STATUS_POSTED = 'POSTED'
STATUS_VOID = 'VOID'

#: 雇主方强制工资项（员工方取 plan.contribution_item_code）
ITEM_ER_COST = 'BENEFIT_ER_COST'
#: T7.4 原文 unit='EACH'；平台 payroll_line_unit 枚举无 EACH，改用金额口径 AMOUNT
MIRROR_UNIT = 'AMOUNT'
SOURCE_BENEFIT = payroll_export.SOURCE_BENEFIT

CODE_PERIOD_NOT_FOUND = 'BENEFIT_PERIOD_NOT_FOUND'
CODE_PERIOD_NOT_OPEN = 'BENEFIT_PERIOD_NOT_OPEN'
CODE_NOT_FOUND = 'BENEFIT_CONTRIBUTION_NOT_FOUND'
CODE_DUPLICATE = 'BENEFIT_CONTRIBUTION_DUPLICATE'
CODE_STATE_INVALID = 'BENEFIT_CONTRIBUTION_STATE_INVALID'
CODE_ENROLLMENT_NOT_ACTIVE = 'BENEFIT_ENROLLMENT_NOT_ACTIVE'
CODE_ITEM_UNMAPPED = 'BENEFIT_ITEM_UNMAPPED'


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _repo(conn, tenant_id: int) -> MetaRepository:
    return MetaRepository(conn, _ENTITY, tenant_id=tenant_id)


def _amount(value: Any) -> float:
    return round(float(value or 0), 2)


def _require_period(conn, tenant_id: int,
                    payroll_period_id: Any) -> Dict[str, Any]:
    """周期必须存在且为 OPEN（LOCKED / EXPORTED / CLOSED 一律拒绝）。"""
    rows = _rows(conn,
                 'SELECT * FROM %s WHERE tenant_id = ? AND id = ?' % _PERIOD_TABLE,
                 (tenant_id, payroll_period_id))
    if not rows:
        raise ValueError('%s: 薪资周期 %s 不存在'
                         % (CODE_PERIOD_NOT_FOUND, payroll_period_id))
    row = rows[0]
    status = str(row.get('status') or '').upper()
    if status != 'OPEN':
        raise ValueError('%s: 薪资周期 %s 状态为 %s，仅 OPEN 可生成福利缴费'
                         % (CODE_PERIOD_NOT_OPEN, payroll_period_id, status or '-'))
    return row


def _active_enrollments(conn, tenant_id: int, period_start: str,
                        period_end: str) -> List[Dict[str, Any]]:
    """当期 ACTIVE 且覆盖周期首日的参保（附计划缴费项编码）。"""
    sql = (
        'SELECT e.id, e.employee_id, e.plan_id, e.option_id, e.currency_id, '
        '       e.employee_contribution, e.employer_contribution, '
        '       p.contribution_item_code '
        'FROM %s e '
        'JOIN %s p ON p.id = e.plan_id AND p.tenant_id = e.tenant_id '
        'LEFT JOIN %s ds ON ds.id = e.deduction_start_period_id '
        '  AND ds.tenant_id = e.tenant_id '
        'LEFT JOIN %s de ON de.id = e.deduction_end_period_id '
        '  AND de.tenant_id = e.tenant_id '
        "WHERE e.tenant_id = ? AND e.status = 'ACTIVE' "
        '  AND e.effective_from <= ? '
        "  AND COALESCE(NULLIF(e.effective_to, ''), '9999-12-31') >= ? "
        '  AND (ds.period_start IS NULL OR ds.period_start <= ?) '
        '  AND (de.period_end IS NULL OR de.period_end >= ?) '
        'ORDER BY e.id'
        % (_ENROLLMENT_TABLE, _PLAN_TABLE, _PERIOD_TABLE, _PERIOD_TABLE)
    )
    return _rows(conn, sql,
                 (tenant_id, period_end, period_start, period_end, period_start))


def _mirror_lines(conn, tenant_id: int, batch_id: int,
                  enrollment: Mapping[str, Any], contribution_id: int,
                  warnings: List[Dict[str, Any]]) -> List[int]:
    """把员工 / 雇主两方金额写成薪资输入行，返回写入行 id（按写入顺序）。"""
    employee_id = enrollment['employee_id']
    employee_item = enrollment.get('contribution_item_code') or ''
    sides = ((employee_item, _amount(enrollment.get('employee_contribution'))),
             (ITEM_ER_COST, _amount(enrollment.get('employer_contribution'))))
    rules = item_service.load_item_rules(conn, tenant_id)

    line_ids: List[int] = []
    for item_code, amount in sides:
        if amount <= 0:
            # 零额缴费方不产行（同员工同工资项在批内唯一，零额行既无意义也会撞唯一）
            continue
        if item_code not in rules['source_codes']:
            warnings.append({
                'code': CODE_ITEM_UNMAPPED,
                'item_code': item_code,
                'employee_id': employee_id,
                'contribution_id': contribution_id,
            })
            continue
        try:
            line = payroll_export.add_payroll_line(
                conn, tenant_id, batch_id, employee_id, item_code,
                quantity=1, unit=MIRROR_UNIT, amount=amount,
                source_type=SOURCE_BENEFIT, source_id=contribution_id)
        except ValueError as exc:
            if str(exc).startswith('DUPLICATE_PAYROLL_LINE'):
                raise ValueError(
                    '%s: 员工 %s 在批次 %s 已有工资项 %s 明细行'
                    % (CODE_DUPLICATE, employee_id, batch_id, item_code))
            raise
        line_ids.append(int(line['line_id']))
    return line_ids


#: 交易事实状态迁移（仅追加记录，更正靠 VOID 反向记录；角色非单据状态机）
_ACTION_TRANSITIONS = {
    'post': (('PENDING',), 'POSTED'),
    'void': (('PENDING', 'POSTED'), 'VOID'),
}


def _apply_action(conn, tenant_id: int, row: Mapping[str, Any], action: str,
                  extra_fields: Optional[Mapping[str, Any]] = None) -> None:
    """状态写回统一入口；非法迁移映射为 BENEFIT_CONTRIBUTION_STATE_INVALID。"""
    rule = _ACTION_TRANSITIONS.get(action)
    if rule is None:
        raise ValueError('%s: 缴费 %s 未知动作 %s'
                         % (CODE_STATE_INVALID, row.get('id'), action))
    from_states, to_state = rule
    if str(row.get('status') or '') not in from_states:
        raise ValueError('%s: 缴费 %s 当前状态 %s 无法执行 %s'
                         % (CODE_STATE_INVALID, row['id'], row.get('status'), action))
    fields = {key: value for key, value in dict(extra_fields or {}).items()
              if value is not None}
    fields['status'] = to_state
    updated = _repo(conn, tenant_id).update_allowed(row['id'], fields, audit=False)
    if not updated:
        raise ValueError('%s: 缴费 %s 当前状态 %s 无法执行 %s'
                         % (CODE_STATE_INVALID, row['id'], row.get('status'), action))


# ----------------------------------------------------------------------
# 生成
# ----------------------------------------------------------------------
def generate_for_period(conn, tenant_id: int, payroll_period_id: Any,
                        batch_id: Optional[int] = None) -> Dict[str, Any]:
    """按薪酬周期生成福利缴费并镜像到薪资输入批次。

    Args:
        batch_id: 薪资输入批次；为 None 时只落 PENDING 缴费行，不镜像（不置 POSTED）。

    Returns:
        {'created': n, 'skipped': n, 'warnings': [...]}

    Raises:
        ValueError: BENEFIT_PERIOD_NOT_FOUND / BENEFIT_PERIOD_NOT_OPEN
                    / BENEFIT_CONTRIBUTION_DUPLICATE
    """
    period = _require_period(conn, tenant_id, payroll_period_id)
    period_start = str(period['period_start'])[:10]
    period_end = str(period['period_end'])[:10]

    existing = {row['enrollment_id'] for row in _rows(
        conn,
        'SELECT enrollment_id FROM %s WHERE tenant_id = ? AND payroll_period_id = ?'
        % _TABLE,
        (tenant_id, payroll_period_id))}

    repo = _repo(conn, tenant_id)
    created = 0
    skipped = 0
    warnings: List[Dict[str, Any]] = []

    for enrollment in _active_enrollments(conn, tenant_id, period_start, period_end):
        if enrollment['id'] in existing:
            skipped += 1
            continue

        now = repo.now()
        data = {
            'enrollment_id': enrollment['id'],
            'payroll_period_id': payroll_period_id,
            'employee_amount': _amount(enrollment.get('employee_contribution')),
            'employer_amount': _amount(enrollment.get('employer_contribution')),
            'currency_id': enrollment.get('currency_id'),
            'payroll_batch_id': batch_id,
            'generated_at': now,
            'created_at': now,
            'updated_at': now,
        }
        try:
            contribution_id = repo.insert(data, audit=False)
        except sqlite3.IntegrityError as exc:
            if 'UNIQUE' in str(exc).upper():
                raise ValueError(
                    '%s: 参保 %s 在周期 %s 已生成缴费'
                    % (CODE_DUPLICATE, enrollment['id'], payroll_period_id))
            raise ValueError('%s: 缴费写入失败（%s）'
                             % (CODE_STATE_INVALID, exc))
        created += 1

        if batch_id is None:
            continue
        line_ids = _mirror_lines(conn, tenant_id, batch_id, enrollment,
                                 contribution_id, warnings)
        if not line_ids:
            continue
        repo.update_allowed(contribution_id,
                            {'input_line_id': line_ids[0],
                             'updated_at': repo.now()},
                            audit=False)
        _apply_action(conn, tenant_id,
                      {'id': contribution_id, 'status': STATUS_PENDING},
                      'post', {'updated_at': repo.now()})

    return {'created': created, 'skipped': skipped, 'warnings': warnings}


# ----------------------------------------------------------------------
# 冲销
# ----------------------------------------------------------------------
def void(conn, tenant_id: int, contribution_id: Any, reason: Any) -> Dict[str, Any]:
    """冲销缴费：PENDING / POSTED → VOID，并删除已镜像的薪资输入行。"""
    text = str(reason or '').strip()
    if not text:
        raise ValueError('%s: 冲销缴费 %s 必须给出原因'
                         % (CODE_STATE_INVALID, contribution_id))

    rows = _rows(conn, 'SELECT * FROM %s WHERE tenant_id = ? AND id = ?' % _TABLE,
                 (tenant_id, contribution_id))
    if not rows:
        raise ValueError('%s: 缴费 %s 不存在' % (CODE_NOT_FOUND, contribution_id))
    row = rows[0]

    repo = _repo(conn, tenant_id)
    _apply_action(conn, tenant_id, row, 'void',
                  {'void_reason': text, 'updated_at': repo.now()})
    conn.execute(
        'DELETE FROM %s WHERE tenant_id = ? AND source_type = ? AND source_id = ?'
        % _LINE_TABLE,
        (tenant_id, SOURCE_BENEFIT, contribution_id))
    repo.update_allowed(contribution_id, {'input_line_id': None}, audit=False)
    return _require(conn, tenant_id, contribution_id)


def _require(conn, tenant_id: int, contribution_id: Any) -> Dict[str, Any]:
    rows = _rows(conn, 'SELECT * FROM %s WHERE tenant_id = ? AND id = ?' % _TABLE,
                 (tenant_id, contribution_id))
    if not rows:
        raise ValueError('%s: 缴费 %s 不存在' % (CODE_NOT_FOUND, contribution_id))
    return rows[0]


# ----------------------------------------------------------------------
# 查询
# ----------------------------------------------------------------------
def list_by_period(conn, tenant_id: int,
                   payroll_period_id: Any) -> List[Dict[str, Any]]:
    """按薪酬周期列缴费（带员工 / 计划，按 id 升序）。"""
    sql = (
        'SELECT c.*, e.employee_id, e.plan_id, e.option_id '
        'FROM %s c '
        'JOIN %s e ON e.id = c.enrollment_id AND e.tenant_id = c.tenant_id '
        'WHERE c.tenant_id = ? AND c.payroll_period_id = ? '
        'ORDER BY c.id'
        % (_TABLE, _ENROLLMENT_TABLE)
    )
    return _rows(conn, sql, (tenant_id, payroll_period_id))