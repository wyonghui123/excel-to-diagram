# -*- coding: utf-8 -*-
"""HCM 考勤：加班调休台账服务（S4 — comp_time）。

口径:
  · comp_time_ledgers 是调休账户事实，唯一写入方式 = 追加事件行（append-only）。
  · 事件类型: EARN(+获得) / USE(-使用) / EXPIRE(-过期) / REVERSE(-冲销)
              / ADJUST(±调整，minutes 自带符号)
  · 余额读时派生 = SUM(按事件加权的 minutes)，不建可写余额表。
  · USE 事件需按 effective_date 校验当时余额，不足则拒绝。
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit。
  · 所有原生 SQL 均带 tenant_id。
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Dict, Optional
from meta.core.coercion import today_str as _today, today_str


# ---------------------------------------------------------------------------
# 事件 / 来源常量
# ---------------------------------------------------------------------------

EVENT_EARN = 'EARN'
EVENT_USE = 'USE'
EVENT_EXPIRE = 'EXPIRE'
EVENT_ADJUST = 'ADJUST'
EVENT_REVERSE = 'REVERSE'

SOURCE_OVERTIME = 'OVERTIME'
SOURCE_REQUEST = 'REQUEST'
SOURCE_JOB = 'JOB'
SOURCE_MANUAL = 'MANUAL'

#: 事件量纲：分钟数直接落库；ADJUST 为 None 表示 minutes 已带符号
_EVENT_SIGN = {
    EVENT_EARN: 1,
    EVENT_USE: -1,
    EVENT_EXPIRE: -1,
    EVENT_ADJUST: None,
    EVENT_REVERSE: -1,
}


# ---------------------------------------------------------------------------
# 余额读时派生
# ---------------------------------------------------------------------------

def read_comp_balance(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    as_of: Optional[str] = None,
) -> int:
    """读时计算某员工调休余额（分钟）。

    Args:
        as_of: 非空时只统计 effective_date <= as_of 且
               (expire_date IS NULL OR expire_date >= as_of) 的事件。
    """
    sql = (
        'SELECT COALESCE(SUM('
        'CASE event_type '
        f"WHEN '{EVENT_EARN}' THEN minutes "
        f"WHEN '{EVENT_USE}' THEN -minutes "
        f"WHEN '{EVENT_EXPIRE}' THEN -minutes "
        f"WHEN '{EVENT_REVERSE}' THEN -minutes "
        f"WHEN '{EVENT_ADJUST}' THEN minutes "
        'ELSE 0 END'
        '), 0) FROM comp_time_ledgers '
        'WHERE tenant_id=? AND employee_id=?'
    )
    params: list = [tenant_id, employee_id]
    if as_of:
        sql += (
            ' AND effective_date <= ?'
            ' AND (expire_date IS NULL OR expire_date >= ?)'
        )
        params.extend([as_of, as_of])
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


# ---------------------------------------------------------------------------
# 事件追加（append-only）
# ---------------------------------------------------------------------------

def append_comp_event(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    event_type: str,
    minutes: int,
    effective_date: Optional[str] = None,
    expire_date: Optional[str] = None,
    source_type: str = SOURCE_MANUAL,
    source_id: Optional[int] = None,
    remark: Optional[str] = None,
    org_id: Optional[int] = None,
) -> Dict[str, Any]:
    """向 comp_time_ledgers 追加一条事件行。

    Returns:
        {'ledger_id': n, 'balance_after': int}

    Raises:
        ValueError: event_type 非法 / minutes 非法 / USE 余额不足。
    """
    if event_type not in _EVENT_SIGN:
        raise ValueError('INVALID_COMP_EVENT_TYPE')

    if event_type == EVENT_ADJUST:
        # 调整事件允许带符号非零
        if minutes is None or int(minutes) == 0:
            raise ValueError('INVALID_COMP_MINUTES')
    else:
        # 其余事件 minutes 必须为正
        if minutes is None or int(minutes) <= 0:
            raise ValueError('INVALID_COMP_MINUTES')

    effective_date = effective_date or today_str()

    if event_type == EVENT_USE:
        balance = read_comp_balance(
            conn, tenant_id, employee_id, as_of=effective_date)
        if balance < int(minutes):
            raise ValueError('INSUFFICIENT_COMP_TIME')

    cur = conn.execute(
        'INSERT INTO comp_time_ledgers '
        '(tenant_id, employee_id, event_type, minutes, effective_date, '
        ' expire_date, source_type, source_id, remark, org_id, '
        ' created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
        (tenant_id, employee_id, event_type, int(minutes), effective_date,
         expire_date, source_type, source_id, remark, org_id),
    )
    ledger_id = cur.lastrowid
    balance_after = read_comp_balance(
        conn, tenant_id, employee_id, as_of=effective_date)
    return {'ledger_id': ledger_id, 'balance_after': balance_after}


def use_comp_time(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    minutes: int,
    effective_date: Optional[str],
    source_type: str = SOURCE_REQUEST,
    source_id: Optional[int] = None,
    remark: Optional[str] = None,
) -> Dict[str, Any]:
    """调休使用入口：等价于追加 USE 事件。"""
    return append_comp_event(
        conn=conn,
        tenant_id=tenant_id,
        employee_id=employee_id,
        event_type=EVENT_USE,
        minutes=minutes,
        effective_date=effective_date,
        source_type=source_type,
        source_id=source_id,
        remark=remark,
    )