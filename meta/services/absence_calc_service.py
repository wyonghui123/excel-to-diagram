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
  · 批号（H11）：GRANT 行 batch_id = 自身 id（授予即批号）；USE/EXPIRE/ENCASH/REVERSE
    记录核销批次；FEFO 顺序 = 到期日近的先扣、无到期日最后，跨批拆多行。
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

#: 批号（H11）：0 = 池化/无批号；>0 = 该行核销的批次（= GRANT 行 id）
BATCH_POOLED = 0
_CONSUME_EVENTS_SQL = "('USE','EXPIRE','ENCASH','REVERSE')"
_EPS = 1e-9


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
    batch_id: Optional[int] = None,
) -> Dict[str, Any]:
    """向 absence_ledger 追加一条事件行（列名对齐 absence_ledger.yaml）。

    Args:
        batch_id: 核销批次（H11）。GRANT 忽略入参——授予行即批号，batch_id = 自身 id；
            其余事件 0 = 池化。

    Returns:
        {'ledger_id': n, 'balance_after': float, 'batch_id': n}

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
    # 净变动量（H11）：REVERSE 的 quantity 取负表示回补，读时乘 -1 增加余额，
    # 因此门禁必须按「净变动」判断，不能按 quantity 绝对值一律当扣减。
    delta = sign * float(quantity) if sign is not None else float(quantity)
    if delta < -_EPS:
        # R-LEV-5：负余额只允许在 negative_limit 以内
        balance = read_balance(conn, tenant_id, employee_id, plan_id)
        floor = -float(negative_limit or 0)
        if balance + delta < floor - 1e-9:
            raise ValueError(
                f'INSUFFICIENT_BALANCE: plan={plan_id} '
                f'employee={employee_id} balance={balance} '
                f'negative_limit={floor} quantity={quantity}')
    elif delta > _EPS and ceiling is not None:
        balance = read_balance(conn, tenant_id, employee_id, plan_id)
        if balance + delta > float(ceiling) + 1e-9:
            raise ValueError(
                f'BALANCE_CEILING_EXCEEDED: plan={plan_id} '
                f'employee={employee_id} balance={balance} '
                f'ceiling={float(ceiling)} quantity={quantity}')

    if not (effective_date or run_date):
        effective_date = datetime.now().date().isoformat()

    if event_type == EVENT_GRANT:
        # 授予行即批号：显式取下一个 id（= 自增 id）同时作 batch_id，
        # 避免同日多批授予（年度应计 + 结转）在幂等键上互撞。
        resolved_batch_id = int(conn.execute(
            'SELECT COALESCE(MAX(id), 0) + 1 FROM absence_ledgers').fetchone()[0])
        cur = conn.execute(
            'INSERT INTO absence_ledgers '
            '(id, tenant_id, employee_id, plan_id, event_type, quantity, unit, '
            ' effective_date, expire_date, source_type, source_id, batch_id, remark) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (resolved_batch_id, tenant_id, employee_id, plan_id, event_type,
             quantity, resolved_unit, effective_date or run_date, expire_date,
             source_type, int(source_id or 0), resolved_batch_id, remark),
        )
    else:
        resolved_batch_id = int(batch_id or BATCH_POOLED)
        cur = conn.execute(
            'INSERT INTO absence_ledgers '
            '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
            ' effective_date, expire_date, source_type, source_id, batch_id, remark) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (tenant_id, employee_id, plan_id, event_type, quantity, resolved_unit,
             effective_date or run_date, expire_date, source_type,
             int(source_id or 0), resolved_batch_id, remark),
        )
    ledger_id = cur.lastrowid
    balance_after = read_balance(conn, tenant_id, employee_id, plan_id)
    return {'ledger_id': ledger_id, 'balance_after': balance_after,
            'batch_id': resolved_batch_id}


def open_batches(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    plan_id: int,
    as_of: str,
):
    """FEFO 顺序的可用批次：到期日近的先核销，无到期日排最后（H11）。

    Returns:
        [(batch_id, remaining_quantity)]，remaining 已扣除该批的 USE/EXPIRE/ENCASH/REVERSE。
    """
    sql = (
        'SELECT g.id, g.quantity - COALESCE(('
        '  SELECT SUM(l.quantity) FROM absence_ledgers l WHERE l.batch_id=g.id '
        '  AND l.event_type IN {0}), 0) AS remaining '
        'FROM absence_ledgers g WHERE g.tenant_id=? AND g.employee_id=? AND g.plan_id=? '
        "AND g.event_type='GRANT' AND g.batch_id=g.id "
        'AND (g.effective_date IS NULL OR g.effective_date <= ?) '
        'ORDER BY g.expire_date IS NULL, g.expire_date, g.effective_date, g.id'
    ).format(_CONSUME_EVENTS_SQL)
    rows = conn.execute(
        sql, (tenant_id, employee_id, plan_id, str(as_of)[:10])).fetchall()
    return [(int(row[0]), float(row[1] or 0)) for row in rows
            if float(row[1] or 0) > _EPS]


def consume_balance(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    plan_id: int,
    quantity: float,
    source_type: str = 'REQUEST',
    source_id: Optional[int] = None,
    remark: Optional[str] = None,
    effective_date: Optional[str] = None,
    unit: Optional[str] = None,
) -> Dict[str, Any]:
    """按 FEFO 核销余额并写 USE（H11）：跨批时拆多行，每行记一个 batch_id。

    跨批不足的部分记 ``batch_id=0``（池化），负余额门禁仍由 append_event 逐笔校验。
    """
    quantity = round(float(quantity), 4)
    if quantity <= _EPS:
        raise ValueError(f'INVALID_USAGE_QUANTITY: {quantity}')
    as_of = str(effective_date or datetime.now().date().isoformat())[:10]

    chunks = []
    left = quantity
    for batch_id, remaining in open_batches(
            conn, tenant_id, employee_id, plan_id, as_of):
        if left <= _EPS:
            break
        take = round(min(remaining, left), 4)
        if take <= _EPS:
            continue
        chunks.append((batch_id, take))
        left = round(left - take, 4)
    if left > _EPS:
        chunks.append((BATCH_POOLED, left))

    ledger_ids = []
    balance_after = None
    for batch_id, qty in chunks:
        result = append_event(
            conn, tenant_id, employee_id, plan_id, EVENT_USE, qty,
            source_type=source_type, source_id=source_id, remark=remark,
            effective_date=effective_date, unit=unit, batch_id=batch_id)
        ledger_ids.append(result['ledger_id'])
        balance_after = result['balance_after']
    return {'ledger_id': ledger_ids[0], 'ledger_ids': ledger_ids,
            'balance_after': balance_after, 'total_quantity': quantity,
            'chunks': chunks}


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

    # 幂等（H11）：同一申请已写过 USE（含按批拆分多行）即不再重复扣减
    existing = conn.execute(
        'SELECT id FROM absence_ledgers WHERE tenant_id=? '
        "AND source_type='REQUEST' AND source_id=? AND event_type=? ORDER BY id",
        (tenant_id, request_id, EVENT_USE),
    ).fetchall()
    if existing:
        return {'ledger_id': existing[0][0],
                'ledger_ids': [row[0] for row in existing],
                'balance_after': read_balance(conn, tenant_id, employee_id, plan_id),
                'total_quantity': total_quantity,
                'already_applied': True}

    result = consume_balance(
        conn=conn,
        tenant_id=tenant_id,
        employee_id=employee_id,
        plan_id=plan_id,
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
         'ledger_id': result['ledger_id'],
         'ledger_ids': result['ledger_ids']},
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
      · 按批回补（H11）：只回补该申请真正扣过的批次（LIFO），跨批申请逐批冲销；
      · 无 USE 行（审批中即取消／已全部冲销）直接返回 ``reversed=False``，不写台账。

    Returns:
        {'ledger_id', 'ledger_ids', 'balance_after', 'reversed', 'quantity'}
    """
    use_rows = conn.execute(
        'SELECT batch_id, COALESCE(SUM(quantity), 0) AS used, MAX(id) AS last_id '
        'FROM absence_ledgers WHERE tenant_id=? '
        "AND source_type='REQUEST' AND source_id=? AND event_type=? "
        'GROUP BY batch_id ORDER BY last_id DESC',
        (tenant_id, request_id, EVENT_USE),
    ).fetchall()
    if not use_rows:
        return {'ledger_id': None, 'balance_after': None, 'reversed': False}

    employee_row = conn.execute(
        'SELECT employee_id, plan_id FROM absence_ledgers WHERE tenant_id=? '
        "AND source_type='REQUEST' AND source_id=? AND event_type=? "
        'ORDER BY id LIMIT 1',
        (tenant_id, request_id, EVENT_USE),
    ).fetchone()
    employee_id, plan_id = employee_row

    restored = {int(row[0]): float(row[1] or 0) for row in conn.execute(
        'SELECT batch_id, COALESCE(SUM(-quantity), 0) FROM absence_ledgers '
        "WHERE tenant_id=? AND source_type='REQUEST' AND source_id=? "
        "AND event_type='REVERSE' GROUP BY batch_id",
        (tenant_id, request_id),
    ).fetchall()}

    ledger_ids = []
    reversed_total = 0.0
    for batch_id, used, _last_id in use_rows:
        delta = round(float(used or 0) - restored.get(int(batch_id), 0.0), 4)
        if delta <= _EPS:
            continue
        result = append_event(
            conn=conn,
            tenant_id=tenant_id,
            employee_id=employee_id,
            plan_id=plan_id,
            event_type=EVENT_REVERSE,
            quantity=-delta,
            source_type='REQUEST',
            source_id=request_id,
            remark=f'absence_request#{request_id} CANCELLED',
            effective_date=datetime.now().date().isoformat(),
            batch_id=int(batch_id),
        )
        ledger_ids.append(result['ledger_id'])
        reversed_total = round(reversed_total + delta, 4)

    if not ledger_ids:
        return {'ledger_id': None,
                'balance_after': read_balance(conn, tenant_id, employee_id, plan_id),
                'reversed': False}
    # §11 事件：请假取消（余额回补触发点）——同事务写 outbox
    emit_platform_event(
        conn, ABSENCE_REQUEST_CANCELLED, 'absence_request', request_id,
        {'request_id': request_id, 'employee_id': employee_id,
         'plan_id': plan_id, 'quantity': reversed_total,
         'ledger_id': ledger_ids[0], 'ledger_ids': ledger_ids},
    )
    return {'ledger_id': ledger_ids[0], 'ledger_ids': ledger_ids,
            'balance_after': read_balance(conn, tenant_id, employee_id, plan_id),
            'reversed': True, 'quantity': reversed_total}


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