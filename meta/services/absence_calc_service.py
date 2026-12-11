# -*- coding: utf-8 -*-
"""HCM 假勤账户体系核心服务（M4，S4 — absence_calc）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.4 / §4.4 / K3 / K10
      事件驱动 append-only 账本；余额读时 SUM 派生，不建可写余额表

口径:
  · absence_ledger 是账户事实，唯一写入方式 = 追加事件行。
  · 事件类型: GRANT(+应计) / USE(-请假) / EXPIRE(-过期) / ADJUST(±调整)
              / REVERSE(-冲销前一笔) / ENCASH(-折现)
  · 余额读时 = SELECT SUM(signed_quantity) FROM absence_ledger
              WHERE plan_id=? AND employee_id=? AND event_type NOT IN ('REVERSE')
              UNION 再减去 REVERSE 数量（最简实现：正负号直接 SUM）
  · 审批通过 absence_request APPROVED → 写 absence_ledger.USE
  · 余额不足时拒绝 USE 事件（返回 INSUFFICIENT_BALANCE）
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.event_names import (
    ABSENCE_BALANCE_GRANTED,
    ABSENCE_REQUEST_APPROVED,
    ABSENCE_REQUEST_CANCELLED,
)
from meta.core.event_outbox import emit_platform_event


# ---------------------------------------------------------------------------
# 事件常量（与 enum absence_event_type 保持一致）
# ---------------------------------------------------------------------------

EVENT_GRANT = 'GRANT'
EVENT_USE = 'USE'
EVENT_EXPIRE = 'EXPIRE'
EVENT_ADJUST = 'ADJUST'
EVENT_REVERSE = 'REVERSE'
EVENT_ENCASH = 'ENCASH'

#: 正数/负数事件量纲（quantity 直接落；读时乘 sign）
_EVENT_SIGN = {
    EVENT_GRANT: 1,
    EVENT_USE: -1,
    EVENT_EXPIRE: -1,
    EVENT_ADJUST: None,   # quantity 已带符号
    EVENT_REVERSE: -1,    # 对冲前一笔
    EVENT_ENCASH: -1,
}


# ---------------------------------------------------------------------------
# 余额读时派生（K3 / K10：不建可写余额表）
# ---------------------------------------------------------------------------

def read_balance(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    plan_id: int,
    event_type: Optional[str] = None,
) -> float:
    """读时计算某员工某账户的当前余额。

    Args:
        event_type: 若非空，只统计特定事件（调试用）。

    Returns:
        余额（单位 = 计划单位；DAY 或 HOUR，由调用方按 absence_plan.unit 解释）。
    """
    sql = (
        'SELECT COALESCE(SUM('
        'CASE event_type '
        f"WHEN '{EVENT_GRANT}' THEN quantity * 1 "
        f"WHEN '{EVENT_USE}' THEN quantity * -1 "
        f"WHEN '{EVENT_EXPIRE}' THEN quantity * -1 "
        f"WHEN '{EVENT_REVERSE}' THEN quantity * -1 "
        f"WHEN '{EVENT_ENCASH}' THEN quantity * -1 "
        'ELSE quantity END'
        '), 0) FROM absence_ledgers '
        'WHERE tenant_id=? AND employee_id=? AND plan_id=?'
    )
    params: list = [tenant_id, employee_id, plan_id]
    if event_type:
        sql += ' AND event_type=?'
        params.append(event_type)
    cur = conn.execute(sql, params)
    row = cur.fetchone()
    return float(row[0]) if row else 0.0


# ---------------------------------------------------------------------------
# 事件追加
# ---------------------------------------------------------------------------

def append_event(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    plan_id: int,
    event_type: str,
    quantity: float,
    source_type: str = 'MANUAL',
    source_id: Optional[int] = None,
    remark: Optional[str] = None,
    effective_date: Optional[str] = None,
    expire_date: Optional[str] = None,
    unit: Optional[str] = None,
    run_date: Optional[str] = None,
) -> Dict[str, Any]:
    """向 absence_ledger 追加一条事件行（列名对齐 absence_ledger.yaml）。

    Returns:
        {'ledger_id': n, 'balance_after': float}

    Raises:
        ValueError: event_type 未知 / 余额不足（R-LEV-5 允许负余额至 negative_limit）
            / 余额超上限（plan.ceiling）。
    """
    if event_type not in _EVENT_SIGN:
        raise ValueError(f'unknown event_type: {event_type}')

    plan_row = conn.execute(
        'SELECT p.ceiling, p.negative_limit, t.unit FROM absence_plans p '
        'JOIN absence_types t ON t.id=p.absence_type_id '
        'AND t.tenant_id=p.tenant_id '
        'WHERE p.tenant_id=? AND p.id=? LIMIT 1',
        (tenant_id, plan_id),
    ).fetchone()
    if not plan_row:
        raise ValueError(f'absence_plan {plan_id} not found')
    ceiling, negative_limit, plan_unit = plan_row
    resolved_unit = str(unit or plan_unit or 'DAY').upper()

    sign = _EVENT_SIGN[event_type]
    direction = sign if sign is not None else (1 if float(quantity) >= 0 else -1)
    if direction < 0:
        # R-LEV-5：负余额只允许在 negative_limit 以内
        balance = read_balance(conn, tenant_id, employee_id, plan_id)
        floor = -float(negative_limit or 0)
        if balance - abs(float(quantity)) < floor - 1e-9:
            raise ValueError(
                f'INSUFFICIENT_BALANCE: plan={plan_id} '
                f'employee={employee_id} balance={balance} '
                f'negative_limit={floor} quantity={quantity}')
    elif direction > 0 and ceiling is not None:
        balance = read_balance(conn, tenant_id, employee_id, plan_id)
        if balance + abs(float(quantity)) > float(ceiling) + 1e-9:
            raise ValueError(
                f'BALANCE_CEILING_EXCEEDED: plan={plan_id} '
                f'employee={employee_id} balance={balance} '
                f'ceiling={float(ceiling)} quantity={quantity}')

    if not (effective_date or run_date):
        effective_date = datetime.now().date().isoformat()

    cur = conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, expire_date, source_type, source_id, remark) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, employee_id, plan_id, event_type, quantity, resolved_unit,
         effective_date or run_date, expire_date, source_type,
         int(source_id or 0), remark),
    )
    ledger_id = cur.lastrowid
    balance_after = read_balance(conn, tenant_id, employee_id, plan_id)
    return {'ledger_id': ledger_id, 'balance_after': balance_after}


# ---------------------------------------------------------------------------
# 审批回调：absence_request APPROVED → ledger.USE
# ---------------------------------------------------------------------------

def on_request_approved(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """审批通过回调：从 absence_request + absence_request_day 汇总
    quantity → 查 absence_plan → 写 ledger.USE。

    Returns:
        {'ledger_id': n, 'balance_after': float, 'total_quantity': float}
    """
    # 查 request 基本信息 → absence_type → absence_plan
    request = conn.execute(
        'SELECT r.employee_id, r.absence_type_id, r.unit '
        'FROM absence_requests r '
        'WHERE r.tenant_id=? AND r.id=? LIMIT 1',
        (tenant_id, request_id),
    ).fetchone()
    if not request:
        raise ValueError(f'absence_request {request_id} not found')
    employee_id, absence_type_id, request_unit = request

    # 单位以 absence_type.unit 为准；申请单位不一致即拒（S10 / S25）
    type_row = conn.execute(
        'SELECT unit FROM absence_types WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, absence_type_id),
    ).fetchone()
    if not type_row:
        raise ValueError(f'absence_type {absence_type_id} not found')
    type_unit = str(type_row[0] or '').upper()
    if str(request_unit or '').upper() != type_unit:
        raise ValueError(
            f'ABSENCE_UNIT_MISMATCH: request unit={request_unit} '
            f'type unit={type_unit}')

    # 类型必须有可用的用户计划（无计划即拒）
    plan = conn.execute(
        'SELECT p.id FROM absence_plans p '
        'WHERE p.tenant_id=? AND p.absence_type_id=? LIMIT 1',
        (tenant_id, absence_type_id),
    ).fetchone()
    if not plan:
        raise ValueError(
            f'ABSENCE_PLAN_MISSING: no absence_plan for absence_type_id={absence_type_id}')
    plan_id = plan[0]

    # 明细为真源：同事务按 Σ absence_request_days.quantity 回填 total_quantity（S22 / AC29）
    total_quantity = conn.execute(
        'SELECT COALESCE(SUM(quantity), 0) FROM absence_request_days '
        'WHERE tenant_id=? AND request_id=?',
        (tenant_id, request_id),
    ).fetchone()[0]
    total_quantity = float(total_quantity or 0)
    conn.execute(
        'UPDATE absence_requests SET total_quantity=? '
        'WHERE tenant_id=? AND id=?',
        (total_quantity, tenant_id, request_id),
    )

    result = append_event(
        conn=conn,
        tenant_id=tenant_id,
        employee_id=employee_id,
        plan_id=plan_id,
        event_type=EVENT_USE,
        quantity=total_quantity,
        source_type='REQUEST',
        source_id=request_id,
        remark=f'absence_request#{request_id} APPROVED',
        effective_date=datetime.now().date().isoformat(),
    )
    result['total_quantity'] = total_quantity
    # §11 事件：请假审批通过（余额扣减触发点）——同事务写 outbox
    emit_platform_event(
        conn, ABSENCE_REQUEST_APPROVED, 'absence_request', request_id,
        {'request_id': request_id, 'employee_id': employee_id,
         'plan_id': plan_id, 'total_quantity': total_quantity,
         'ledger_id': result['ledger_id']},
    )
    return result


# ---------------------------------------------------------------------------
# 取消回调：absence_request CANCELLED → ledger.REVERSE（回补已扣余额）
# ---------------------------------------------------------------------------

def on_request_cancelled(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """取消回调（§4.5-5）：对冲该申请已写入的 ledger.USE。

    口径：
      · REVERSE 的读时效果 = ``quantity * -1``（对冲前一笔扣减）；
      · 取消已通过的请假 = 撤销此前扣减，故 quantity 取负，读时回补余额；
      · 无 USE 行（审批中即取消）直接返回 ``reversed=False``，不写台账。

    Returns:
        {'ledger_id', 'balance_after', 'reversed'}
    """
    use_row = conn.execute(
        'SELECT employee_id, plan_id, quantity FROM absence_ledgers '
        "WHERE tenant_id=? AND source_type='REQUEST' AND source_id=? "
        "AND event_type=? ORDER BY id LIMIT 1",
        (tenant_id, request_id, EVENT_USE),
    ).fetchone()
    if not use_row:
        return {'ledger_id': None, 'balance_after': None, 'reversed': False}

    employee_id, plan_id, quantity = use_row
    result = append_event(
        conn=conn,
        tenant_id=tenant_id,
        employee_id=employee_id,
        plan_id=plan_id,
        event_type=EVENT_REVERSE,
        quantity=-float(quantity),
        source_type='REQUEST',
        source_id=request_id,
        remark=f'absence_request#{request_id} CANCELLED',
        effective_date=datetime.now().date().isoformat(),
    )
    result['reversed'] = True
    # §11 事件：请假取消（余额回补触发点）——同事务写 outbox
    emit_platform_event(
        conn, ABSENCE_REQUEST_CANCELLED, 'absence_request', request_id,
        {'request_id': request_id, 'employee_id': employee_id,
         'plan_id': plan_id, 'quantity': float(quantity),
         'ledger_id': result['ledger_id']},
    )
    return result


# ---------------------------------------------------------------------------
# 应计（年/月任务调用）
# ---------------------------------------------------------------------------

def grant_accrual(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    plan_id: int,
    quantity: float,
    run_date: Optional[str] = None,
    effective_date: Optional[str] = None,
    expire_date: Optional[str] = None,
    remark: Optional[str] = None,
    unit: Optional[str] = None,
) -> Dict[str, Any]:
    """执行应计任务：写入 absence_ledger.GRANT（幂等由调用方按周期判断）。"""
    result = append_event(
        conn=conn,
        tenant_id=tenant_id,
        employee_id=employee_id,
        plan_id=plan_id,
        event_type=EVENT_GRANT,
        quantity=float(quantity),
        source_type='ACCRUAL_JOB',
        remark=remark,
        effective_date=effective_date or run_date,
        expire_date=expire_date,
        unit=unit,
    )
    # §11 事件：假勤余额发放
    emit_platform_event(
        conn, ABSENCE_BALANCE_GRANTED, 'absence_ledger', result['ledger_id'],
        {'ledger_id': result['ledger_id'], 'employee_id': employee_id,
         'plan_id': plan_id, 'quantity': float(quantity),
         'source_type': 'ACCRUAL_JOB'},
    )
    return result