# -*- coding: utf-8 -*-
"""HCM 薪资周期服务（B1-T4，考勤薪资域）。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.4（薪资周期）/ §3（payroll_period_service）

职责:
  · ensure_period：按 (tenant_id, period_code) 幂等取或建
  · lock_period：前置校验周期内考勤汇总已关账，再置 LOCKED + closed_at
  · mark_exported：导出回调，置 EXPORTED + exported_at
  · close_period：归档，置 CLOSED
  · assert_period_editable：LOCKED 及之后禁止新增 / 重建该周期薪资批次

约定:
  · 状态目标只来自 payroll_period.yaml transitions，写回统一走 state_action.apply_state，
    禁止裸写 status。
  · 时间戳不变量：OPEN ⇒ 两戳皆空；LOCKED / CLOSED ⇒ closed_at 非空；
    EXPORTED ⇒ exported_at 非空。
  · 所有 SQL 带 tenant_id 条件（租户隔离守卫）。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional

from meta.core.coercion import now_str
from meta.services.payroll_item_service import (
    PAY_FREQUENCY_FALLBACK,
    declared_default,
)

_ENTITY = 'payroll_period'
_TABLE = 'payroll_periods'
_ATTENDANCE_TABLE = 'attendance_period_summaries'

STATUS_OPEN = 'OPEN'
STATUS_LOCKED = 'LOCKED'
STATUS_EXPORTED = 'EXPORTED'
STATUS_CLOSED = 'CLOSED'

#: LOCKED / EXPORTED / CLOSED 均为不可编辑（禁止新增 / 重建批次）
_LOCKED_STATUSES = (STATUS_LOCKED, STATUS_EXPORTED, STATUS_CLOSED)

CODE_NOT_FOUND = 'PAYROLL_PERIOD_NOT_FOUND'
CODE_RANGE_INVALID = 'PAYROLL_PERIOD_RANGE_INVALID'
CODE_LOCKED = 'PAYROLL_PERIOD_LOCKED'
CODE_ATTENDANCE_OPEN = 'PAYROLL_PERIOD_ATTENDANCE_OPEN'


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


def _now_text() -> str:
    return now_str()


def _rows(conn, sql: str, params: Any) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def get_period(conn, tenant_id: int, period_id: Any) -> Optional[Dict[str, Any]]:
    rows = _rows(conn, 'SELECT * FROM %s WHERE id = ? AND tenant_id = ?' % _TABLE,
                 (period_id, tenant_id))
    return rows[0] if rows else None


def _require_period(conn, tenant_id: int, period_id: Any) -> Dict[str, Any]:
    row = get_period(conn, tenant_id, period_id)
    if row is None:
        raise ValueError('%s: 薪资周期 %s 不存在' % (CODE_NOT_FOUND, period_id))
    return row


def _apply(conn, period_id: Any, action: str,
           extra_fields: Mapping[str, Any]) -> None:
    """状态写回统一入口（目标状态只来自 YAML transitions）。"""
    from meta.core.state_action import apply_state
    apply_state(conn, _ENTITY, _TABLE, action, period_id,
                extra_fields=dict(extra_fields), audit=False)


# ----------------------------------------------------------------------
# 幂等建周期
# ----------------------------------------------------------------------
def ensure_period(conn, tenant_id: int, period_code: str, *,
                  period_start: Any, period_end: Any,
                  pay_frequency: Optional[str] = None,
                  pay_date: Any = None,
                  org_id: Any = None) -> Dict[str, Any]:
    """按 (tenant_id, period_code) 取或建；已存在直接返回原行（不覆盖）。

    `pay_frequency` 缺省读 payroll_period.yaml 字段声明默认值（决策 §6 P2），
    不写死字面量；仅元数据不可用时回退 PAY_FREQUENCY_FALLBACK。
    """
    code = str(period_code or '').strip()
    if not code:
        raise ValueError('%s: period_code 不能为空' % CODE_RANGE_INVALID)
    start = _as_iso(period_start)
    end = _as_iso(period_end)
    if not start or not end:
        raise ValueError('%s: period_start / period_end 必填' % CODE_RANGE_INVALID)
    if start > end:
        raise ValueError('%s: period_start(%s) 晚于 period_end(%s)'
                         % (CODE_RANGE_INVALID, start, end))

    rows = _rows(conn, 'SELECT * FROM %s WHERE tenant_id = ? AND period_code = ?'
                 % _TABLE, (tenant_id, code))
    if rows:
        return rows[0]

    cursor = conn.execute(
        'INSERT INTO %s (period_code, pay_frequency, period_start, period_end, '
        'pay_date, org_id, status, tenant_id, created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, '%s', ?, datetime('now'), datetime('now'))"
        % (_TABLE, STATUS_OPEN),
        (code, str(pay_frequency or declared_default(
            _ENTITY, 'pay_frequency', PAY_FREQUENCY_FALLBACK)).upper(), start, end,
         _as_iso(pay_date), org_id, tenant_id))
    return _require_period(conn, tenant_id, cursor.lastrowid)


# ----------------------------------------------------------------------
# 状态迁移
# ----------------------------------------------------------------------
def _open_attendance(conn, tenant_id: int, period: Mapping[str, Any]) -> List[int]:
    """周期区间内仍未关账（status = OPEN）的考勤汇总。"""
    rows = _rows(
        conn,
        'SELECT id FROM %s WHERE tenant_id = ? AND status %s '
        'AND period_start <= ? AND period_end >= ?'
        % (_ATTENDANCE_TABLE, "= 'OPEN'"),
        (tenant_id, _as_iso(period.get('period_end')),
         _as_iso(period.get('period_start'))))
    return [row['id'] for row in rows]


def lock_period(conn, tenant_id: int, period_id: Any) -> Dict[str, Any]:
    """锁定周期：考勤未关账 → PAYROLL_PERIOD_ATTENDANCE_OPEN；已锁定幂等返回。"""
    row = _require_period(conn, tenant_id, period_id)
    status = str(row.get('status') or '').upper()
    if status == STATUS_LOCKED:
        return {'id': row['id'], 'status': status,
                'closed_at': row.get('closed_at'), 'changed': False}

    pending = _open_attendance(conn, tenant_id, row)
    if pending:
        raise ValueError('%s: 周期 %s 内仍有 %d 条考勤汇总未关账（%s）'
                         % (CODE_ATTENDANCE_OPEN, row.get('period_code'),
                            len(pending), ','.join(str(i) for i in pending[:10])))

    closed_at = _now_text()
    _apply(conn, row['id'], 'lock', {'closed_at': closed_at})
    return {'id': row['id'], 'status': STATUS_LOCKED,
            'closed_at': closed_at, 'changed': True}


def mark_exported(conn, tenant_id: int, period_id: Any,
                  exported_at: Optional[str] = None) -> Dict[str, Any]:
    """导出回调：LOCKED → EXPORTED（已导出幂等返回）。

    `exported_at` 由导出批次传入（决策 D7：批次 / 汇总 / 周期共用同一时间戳，
    周期侧不另取时间）；缺省时才按当前时间生成。
    """
    row = _require_period(conn, tenant_id, period_id)
    status = str(row.get('status') or '').upper()
    if status == STATUS_EXPORTED:
        return {'id': row['id'], 'status': status,
                'exported_at': row.get('exported_at'), 'changed': False}

    stamp = exported_at or _now_text()
    _apply(conn, row['id'], 'export', {'exported_at': stamp})
    return {'id': row['id'], 'status': STATUS_EXPORTED,
            'exported_at': stamp, 'changed': True}


def close_period(conn, tenant_id: int, period_id: Any) -> Dict[str, Any]:
    """归档：EXPORTED → CLOSED（已归档幂等返回）。"""
    row = _require_period(conn, tenant_id, period_id)
    status = str(row.get('status') or '').upper()
    if status == STATUS_CLOSED:
        return {'id': row['id'], 'status': status, 'changed': False}

    _apply(conn, row['id'], 'close', {})
    return {'id': row['id'], 'status': STATUS_CLOSED, 'changed': True}


# ----------------------------------------------------------------------
# 批次可编辑门禁（供薪资批次新增 / 重建前调用）
# ----------------------------------------------------------------------
def assert_period_editable(conn, tenant_id: int,
                           period_start: Any, period_end: Any) -> None:
    """区间与已锁定 / 已导出 / 已归档周期重叠时拒绝（PAYROLL_PERIOD_LOCKED）。"""
    start = _as_iso(period_start)
    end = _as_iso(period_end)
    rows = _rows(
        conn,
        'SELECT period_code, status FROM %s WHERE tenant_id = ? '
        "AND status IN ('%s') AND period_start <= ? AND period_end >= ?"
        % (_TABLE, "', '".join(_LOCKED_STATUSES)),
        (tenant_id, end, start))
    if rows:
        raise ValueError('%s: 区间 %s ~ %s 已被周期 %s(%s) 锁定'
                         % (CODE_LOCKED, start, end,
                            rows[0]['period_code'], rows[0]['status']))


__all__ = [
    'CODE_ATTENDANCE_OPEN', 'CODE_LOCKED', 'CODE_NOT_FOUND',
    'CODE_RANGE_INVALID', 'STATUS_CLOSED', 'STATUS_EXPORTED',
    'STATUS_LOCKED', 'STATUS_OPEN',
    'assert_period_editable', 'close_period', 'ensure_period',
    'get_period', 'lock_period', 'mark_exported',
]