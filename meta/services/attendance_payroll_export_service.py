# -*- coding: utf-8 -*-
"""[S5] HCM 薪资输入批次生成与导出服务。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md（薪资输入 / 导出）

口径:
  · 每次生成批次 = 同 (period_start, period_end, group_id) 的 MAX(version)+1。
  · 明细行由 `build_payroll_lines` 从日结果 / 加班 / 请假事实聚合生成（幂等重建）。
  · 计算型项 (MINUTE/HOUR/DAY) 禁止携带 amount；固定金额项必须携带 amount。
  · 导出为单条 UPDATE 原子写 status/exported_at/exported_by，并同步周期汇总状态。
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit（事务由调用方控制）。
  · 所有原生 SQL 均带 tenant_id 谓词。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

# 薪资项编码
ITEM_WORK_MINUTES = 'ATT_WORK_MINUTES'
ITEM_OT_WEEKDAY = 'ATT_OT_WEEKDAY'
ITEM_OT_REST_DAY = 'ATT_OT_REST_DAY'
ITEM_OT_HOLIDAY = 'ATT_OT_HOLIDAY'
ITEM_NIGHT_SHIFT_ALLOWANCE = 'ATT_NIGHT_SHIFT_ALLOWANCE'
ITEM_SHIFT_ALLOWANCE = 'ATT_SHIFT_ALLOWANCE'
ITEM_FULL_ATTENDANCE = 'ATT_FULL_ATTENDANCE'
ITEM_LEAVE_PAID_DAYS = 'LEAVE_PAID_DAYS'
ITEM_LEAVE_UNPAID_DAYS = 'LEAVE_UNPAID_DAYS'
ITEM_LATE_DEDUCTION = 'LATE_DEDUCTION'

ITEM_CODES = frozenset((
    ITEM_WORK_MINUTES,
    ITEM_OT_WEEKDAY,
    ITEM_OT_REST_DAY,
    ITEM_OT_HOLIDAY,
    ITEM_NIGHT_SHIFT_ALLOWANCE,
    ITEM_SHIFT_ALLOWANCE,
    ITEM_FULL_ATTENDANCE,
    ITEM_LEAVE_PAID_DAYS,
    ITEM_LEAVE_UNPAID_DAYS,
    ITEM_LATE_DEDUCTION,
))

UNITS = frozenset(('MINUTE', 'HOUR', 'DAY', 'AMOUNT'))

#: 需由外部（薪酬规则）给定金额的项；其余为计算型项，禁止携带 amount
FIXED_AMOUNT_ITEMS = frozenset((
    ITEM_NIGHT_SHIFT_ALLOWANCE,
    ITEM_SHIFT_ALLOWANCE,
    ITEM_FULL_ATTENDANCE,
    ITEM_LATE_DEDUCTION,
))

# 批次状态
BATCH_DRAFT = 'DRAFT'
BATCH_READY = 'READY'
BATCH_EXPORTED = 'EXPORTED'

_SUMMARY_STATUS_CLOSED = 'CLOSED'
_SUMMARY_STATUS_EXPORTED = 'EXPORTED'

_OT_TYPE_ITEM = {
    'WEEKDAY': ITEM_OT_WEEKDAY,
    'REST_DAY': ITEM_OT_REST_DAY,
    'HOLIDAY': ITEM_OT_HOLIDAY,
}


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _in_clause(values: Sequence[int]) -> str:
    return ', '.join('?' for _ in values)


def _load_batch(conn: sqlite3.Connection, tenant_id: int,
                batch_id: int) -> Optional[Dict[str, Any]]:
    cur = conn.execute(
        'SELECT * FROM attendance_payroll_inputs WHERE tenant_id = ? AND id = ? LIMIT 1',
        (tenant_id, batch_id),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def generate_payroll_batch(conn: sqlite3.Connection, tenant_id: int,
                           period_start: str, period_end: str,
                           group_id: Optional[int] = None,
                           org_id: Optional[int] = None) -> Dict[str, Any]:
    """创建新的 DRAFT 薪资输入批次，版本号按同周期同组自增。"""
    row = conn.execute(
        'SELECT COALESCE(MAX(version), 0) FROM attendance_payroll_inputs '
        'WHERE tenant_id = ? AND period_start = ? AND period_end = ? '
        '  AND group_id IS ?',
        (tenant_id, period_start, period_end, group_id),
    ).fetchone()
    version = int(row[0] or 0) + 1

    now = _now()
    cur = conn.execute(
        'INSERT INTO attendance_payroll_inputs '
        '(tenant_id, period_start, period_end, group_id, version, org_id, '
        ' status, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, period_start, period_end, group_id, version, org_id,
         BATCH_DRAFT, now, now),
    )
    return {'batch_id': cur.lastrowid, 'version': version}


def add_payroll_line(conn: sqlite3.Connection, tenant_id: int, batch_id: int,
                     employee_id: int, item_code: str, quantity: float,
                     unit: str, amount: Optional[float] = None,
                     source_type: Optional[str] = None,
                     source_id: Optional[int] = None) -> Dict[str, Any]:
    """写入一条薪资输入明细行。

    Raises:
        ValueError: INVALID_ITEM_CODE / INVALID_UNIT / PAYROLL_AMOUNT_FORBIDDEN
                    / PAYROLL_AMOUNT_REQUIRED / DUPLICATE_PAYROLL_LINE
    """
    if item_code not in ITEM_CODES:
        raise ValueError('INVALID_ITEM_CODE')
    if unit not in UNITS:
        raise ValueError('INVALID_UNIT')

    if item_code in FIXED_AMOUNT_ITEMS:
        if amount is None:
            raise ValueError('PAYROLL_AMOUNT_REQUIRED')
    elif amount is not None:
        raise ValueError('PAYROLL_AMOUNT_FORBIDDEN')

    exists = conn.execute(
        'SELECT id FROM attendance_payroll_input_lines '
        'WHERE tenant_id = ? AND batch_id = ? AND employee_id = ? '
        '  AND item_code = ? LIMIT 1',
        (tenant_id, batch_id, employee_id, item_code),
    ).fetchone()
    if exists:
        raise ValueError('DUPLICATE_PAYROLL_LINE')

    now = _now()
    cur = conn.execute(
        'INSERT INTO attendance_payroll_input_lines '
        '(tenant_id, batch_id, employee_id, item_code, quantity, unit, amount, '
        ' source_type, source_id, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, batch_id, employee_id, item_code, quantity, unit, amount,
         source_type, source_id, now, now),
    )
    return {
        'line_id': cur.lastrowid,
        'batch_id': batch_id,
        'employee_id': employee_id,
        'item_code': item_code,
        'quantity': quantity,
        'unit': unit,
        'amount': amount,
    }


def _employee_scope(conn: sqlite3.Connection, tenant_id: int, period_start: str,
                    period_end: str, group_id: Optional[int]) -> List[int]:
    if group_id is not None:
        rows = conn.execute(
            'SELECT DISTINCT gm.employee_id FROM attendance_group_members gm '
            'WHERE gm.tenant_id = ? AND gm.group_id = ? '
            '  AND (gm.effective_from IS NULL OR date(gm.effective_from) <= ?) '
            '  AND (gm.effective_to IS NULL OR date(gm.effective_to) >= ?)',
            (tenant_id, group_id, period_end, period_end),
        ).fetchall()
    else:
        rows = conn.execute(
            'SELECT employee_id FROM attendance_daily_results '
            'WHERE tenant_id = ? AND work_date BETWEEN ? AND ? '
            'UNION '
            'SELECT employee_id FROM overtime_records '
            "WHERE tenant_id = ? AND status = 'CONFIRMED' AND work_date BETWEEN ? AND ? "
            'UNION '
            'SELECT employee_id FROM absence_requests '
            "WHERE tenant_id = ? AND status = 'APPROVED' "
            '  AND date(start_at) BETWEEN ? AND ?',
            (tenant_id, period_start, period_end,
             tenant_id, period_start, period_end,
             tenant_id, period_start, period_end),
        ).fetchall()
    return sorted({int(r[0]) for r in rows if r[0] is not None})


def build_payroll_lines(conn: sqlite3.Connection, tenant_id: int,
                        batch_id: int) -> Dict[str, Any]:
    """幂等重建批次明细：先删后建。

    Raises:
        ValueError: BATCH_NOT_FOUND / BATCH_EXPORTED_READONLY
    """
    batch = _load_batch(conn, tenant_id, batch_id)
    if batch is None:
        raise ValueError('BATCH_NOT_FOUND')
    if batch['status'] == BATCH_EXPORTED:
        raise ValueError('BATCH_EXPORTED_READONLY')

    period_start = batch['period_start']
    period_end = batch['period_end']
    group_id = batch['group_id']

    # 幂等：先清空该批次全部明细行
    conn.execute(
        'DELETE FROM attendance_payroll_input_lines '
        'WHERE tenant_id = ? AND batch_id = ?',
        (tenant_id, batch_id),
    )

    employees = _employee_scope(conn, tenant_id, period_start, period_end, group_id)
    if not employees:
        return {'batch_id': batch_id, 'line_count': 0}

    marks = _in_clause(employees)
    line_count = 0

    # 1) 工作分钟
    work_rows = conn.execute(
        'SELECT employee_id, COALESCE(SUM(worked_minutes), 0) '
        'FROM attendance_daily_results '
        f'WHERE tenant_id = ? AND work_date BETWEEN ? AND ? '
        f'  AND employee_id IN ({marks}) '
        'GROUP BY employee_id',
        (tenant_id, period_start, period_end) + tuple(employees),
    ).fetchall()
    for employee_id, total in work_rows:
        minutes = float(total or 0)
        if minutes > 0:
            add_payroll_line(conn, tenant_id, batch_id, int(employee_id),
                             ITEM_WORK_MINUTES, minutes, 'MINUTE',
                             source_type='PERIOD_SUMMARY', source_id=batch_id)
            line_count += 1

    # 2) 三类加班
    ot_rows = conn.execute(
        'SELECT employee_id, ot_type, COALESCE(SUM(approved_minutes), 0) '
        'FROM overtime_records '
        "WHERE tenant_id = ? AND status = 'CONFIRMED' "
        f'  AND work_date BETWEEN ? AND ? AND employee_id IN ({marks}) '
        'GROUP BY employee_id, ot_type',
        (tenant_id, period_start, period_end) + tuple(employees),
    ).fetchall()
    for employee_id, ot_type, total in ot_rows:
        item_code = _OT_TYPE_ITEM.get(str(ot_type))
        minutes = float(total or 0)
        if item_code and minutes > 0:
            add_payroll_line(conn, tenant_id, batch_id, int(employee_id),
                             item_code, minutes, 'MINUTE',
                             source_type='OVERTIME', source_id=None)
            line_count += 1

    # 3) 请假天数（带薪 / 无薪），HOUR 按 8 小时/天换算
    leave_rows = conn.execute(
        'SELECT r.employee_id, t.is_paid, r.unit, COALESCE(SUM(r.total_quantity), 0) '
        'FROM absence_requests r '
        'JOIN absence_types t ON t.id = r.absence_type_id '
        '  AND t.tenant_id = r.tenant_id '
        "WHERE r.tenant_id = ? AND r.status = 'APPROVED' "
        f'  AND date(r.start_at) BETWEEN ? AND ? AND r.employee_id IN ({marks}) '
        'GROUP BY r.employee_id, t.is_paid, r.unit',
        (tenant_id, period_start, period_end) + tuple(employees),
    ).fetchall()
    leave_days: Dict[tuple, float] = {}
    for employee_id, is_paid, unit, total in leave_rows:
        quantity = float(total or 0)
        if str(unit).upper() == 'HOUR':
            days = quantity / 8.0
        else:
            days = quantity
        key = (int(employee_id), 1 if int(is_paid or 0) == 1 else 0)
        leave_days[key] = leave_days.get(key, 0.0) + days

    for (employee_id, paid), days in sorted(leave_days.items()):
        days = round(days, 4)
        if days > 0:
            item_code = ITEM_LEAVE_PAID_DAYS if paid else ITEM_LEAVE_UNPAID_DAYS
            add_payroll_line(conn, tenant_id, batch_id, employee_id,
                             item_code, days, 'DAY',
                             source_type='ABSENCE', source_id=None)
            line_count += 1

    return {'batch_id': batch_id, 'line_count': line_count}


def export_payroll_batch(conn: sqlite3.Connection, tenant_id: int, batch_id: int,
                         exported_by: Optional[int] = None) -> Dict[str, Any]:
    """原子导出批次，并同步同周期已关账汇总为 EXPORTED。

    Raises:
        ValueError: BATCH_NOT_FOUND / BATCH_ALREADY_EXPORTED
    """
    batch = _load_batch(conn, tenant_id, batch_id)
    if batch is None:
        raise ValueError('BATCH_NOT_FOUND')
    if batch['status'] == BATCH_EXPORTED:
        raise ValueError('BATCH_ALREADY_EXPORTED')

    now = _now()
    # S20：status/exported_at/exported_by 同一语句原子写入
    conn.execute(
        'UPDATE attendance_payroll_inputs SET '
        'status = ?, exported_at = ?, exported_by = ?, updated_at = ? '
        'WHERE tenant_id = ? AND id = ?',
        (BATCH_EXPORTED, now, exported_by, now, tenant_id, batch_id),
    )
    conn.execute(
        'UPDATE attendance_period_summaries SET status = ?, updated_at = ? '
        'WHERE tenant_id = ? AND period_start = ? AND period_end = ? '
        '  AND status = ?',
        (_SUMMARY_STATUS_EXPORTED, now, tenant_id,
         batch['period_start'], batch['period_end'], _SUMMARY_STATUS_CLOSED),
    )
    return {'batch_id': batch_id, 'exported_at': now}