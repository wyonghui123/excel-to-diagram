# -*- coding: utf-8 -*-
"""HCM 考勤：加班认定与冲销服务（S4 — overtime）。

口径:
  · overtime_requests 审批通过后，由本服务认定并写入 overtime_records。
  · approved_minutes / rate 为派生只读字段，由本服务计算后写入。
  · K4 二选一：comp_type=COMP_TIME 时额外写 comp_time_ledgers.EARN；
               comp_type=PAY 不写台账。
  · 冲销只置记录 REVERSED，COMP_TIME 记录追加 REVERSE 台账抵扣余额。
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit。
  · 所有原生 SQL 均带 tenant_id。
"""
from __future__ import annotations

import json as _json
import sqlite3
from datetime import date
from typing import Any, Dict, Optional

from meta.core.event_names import COMP_TIME_EARNED, OVERTIME_RECORD_CONFIRMED
from meta.core.event_outbox import emit_platform_event
from meta.services.attendance_comp_time_service import (
    EVENT_EARN,
    EVENT_REVERSE,
    SOURCE_OVERTIME,
    append_comp_event,
)
from meta.services.attendance_daily_result_calculator import resolve_employee_calendar


# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

OT_TYPE_RATE = {
    'WEEKDAY': 1.5,
    'REST_DAY': 2.0,
    'HOLIDAY': 3.0,
}

# 派生日类型（§12.8 S18 / S23）→ overtime_type 枚举键
DAY_TYPE_TO_OT_TYPE = {
    'workday': 'WEEKDAY',
    'makeup_workday': 'WEEKDAY',
    'holiday': 'REST_DAY',
    'statutory_holiday': 'HOLIDAY',
}

RECORD_CONFIRMED = 'CONFIRMED'
RECORD_REVERSED = 'REVERSED'

COMP_TYPE_PAY = 'PAY'
COMP_TYPE_COMP_TIME = 'COMP_TIME'


def _today() -> str:
    return date.today().isoformat()


def compute_rate(ot_type: str) -> float:
    """按加班类型返回折算系数。"""
    if ot_type not in OT_TYPE_RATE:
        raise ValueError('INVALID_OT_TYPE')
    return float(OT_TYPE_RATE[ot_type])


def _assert_period_open(conn: sqlite3.Connection, tenant_id: int,
                        employee_id: int, work_date: str) -> None:
    """关账写保护：周期已 CLOSED/EXPORTED 时拒绝加班认定。"""
    row = conn.execute(
        'SELECT 1 FROM attendance_period_summaries '
        'WHERE tenant_id=? AND employee_id=? '
        '  AND period_start<=? AND period_end>=? '
        "  AND status IN ('CLOSED', 'EXPORTED') LIMIT 1",
        (tenant_id, employee_id, work_date, work_date),
    ).fetchone()
    if row:
        raise ValueError('PAYROLL_PERIOD_CLOSED: period already closed for work date')


def _load_ot_rates(conn: sqlite3.Connection, tenant_id: int, group_id: int) -> Dict[str, float]:
    """读取考勤组工时制度的 ot_rates JSON；非法/缺失按空处理（回落默认倍率）。"""
    row = conn.execute(
        'SELECT wts.ot_rates FROM attendance_work_time_systems wts '
        'JOIN attendance_groups g ON g.work_time_system_id=wts.id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if not row or not row[0]:
        return {}
    try:
        data = _json.loads(row[0])
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result: Dict[str, float] = {}
    for key, value in data.items():
        try:
            result[str(key)] = float(value)
        except (TypeError, ValueError):
            continue
    return result


def _effective_rate(conn: sqlite3.Connection, tenant_id: int, group_id: int,
                    ot_type: str, calendar_ot_rate: Optional[float]) -> float:
    """倍率优先级：calendar_day.ot_rate 非空 > ot_rates[映射键] > 默认。"""
    if calendar_ot_rate is not None:
        return float(calendar_ot_rate)
    configured = _load_ot_rates(conn, tenant_id, group_id)
    if ot_type in configured and configured[ot_type] > 0:
        return configured[ot_type]
    return compute_rate(ot_type)


# ---------------------------------------------------------------------------
# 加班认定
# ---------------------------------------------------------------------------

def confirm_overtime(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approved_minutes: Optional[int] = None,
    source: str = 'REQUEST',
) -> Dict[str, Any]:
    """审批通过后的加班认定。

    Returns:
        {'record_id': n, 'rate': float, 'comp_time_ledger_id': n|None}

    Raises:
        ValueError: 请求不存在 / 未审批 / 分钟非法 / 重复认定 / 类型非法。
    """
    request = conn.execute(
        'SELECT employee_id, work_date, planned_minutes, ot_type, '
        '       comp_type, org_id, status '
        'FROM overtime_requests '
        'WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, request_id),
    ).fetchone()
    if not request:
        raise ValueError('OVERTIME_REQUEST_NOT_FOUND')

    (employee_id, work_date, planned_minutes, _request_ot_type,
     comp_type, org_id, status) = request
    if status != 'APPROVED':
        raise ValueError('OVERTIME_REQUEST_NOT_APPROVED')

    minutes = approved_minutes if approved_minutes is not None else planned_minutes
    if (minutes is None or planned_minutes is None
            or minutes <= 0 or minutes > planned_minutes):
        raise ValueError('INVALID_APPROVED_MINUTES')

    work_date_str = str(work_date)[:10]
    _assert_period_open(conn, tenant_id, employee_id, work_date_str)

    existing = conn.execute(
        'SELECT 1 FROM overtime_records '
        "WHERE tenant_id=? AND request_id=? AND status='CONFIRMED' LIMIT 1",
        (tenant_id, request_id),
    ).fetchone()
    if existing:
        raise ValueError('OVERTIME_ALREADY_CONFIRMED')

    # AC27：忽略申请入参 ot_type，按员工当日日历派生日类型映射
    calendar = resolve_employee_calendar(
        conn, tenant_id, employee_id, work_date_str)
    ot_type = DAY_TYPE_TO_OT_TYPE.get(calendar['day_type'])
    if ot_type is None:
        raise ValueError(f'INVALID_DAY_TYPE: {calendar["day_type"]!r}')
    rate = _effective_rate(
        conn, tenant_id, calendar['group_id'], ot_type, calendar['ot_rate'])

    cur = conn.execute(
        'INSERT INTO overtime_records '
        '(tenant_id, employee_id, work_date, request_id, approved_minutes, '
        ' ot_type, rate, comp_type, source, org_id, status, '
        ' created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
        (tenant_id, employee_id, work_date, request_id, int(minutes),
         ot_type, rate, comp_type, source, org_id, RECORD_CONFIRMED),
    )
    record_id = cur.lastrowid

    ledger_id = None
    if comp_type == COMP_TYPE_COMP_TIME:
        result = append_comp_event(
            conn=conn,
            tenant_id=tenant_id,
            employee_id=employee_id,
            event_type=EVENT_EARN,
            minutes=int(minutes),
            effective_date=work_date,
            source_type=SOURCE_OVERTIME,
            source_id=record_id,
            org_id=org_id,
        )
        ledger_id = result['ledger_id']

    # §11 事件：加班认定确认；COMP_TIME 额外发布调休额度入账
    emit_platform_event(
        conn, OVERTIME_RECORD_CONFIRMED, 'overtime_record', record_id,
        {'record_id': record_id, 'request_id': request_id,
         'employee_id': employee_id, 'approved_minutes': int(minutes),
         'ot_type': ot_type, 'rate': rate, 'comp_type': comp_type},
    )
    if ledger_id is not None:
        emit_platform_event(
            conn, COMP_TIME_EARNED, 'comp_time_ledger', ledger_id,
            {'ledger_id': ledger_id, 'record_id': record_id,
             'employee_id': employee_id, 'minutes': int(minutes),
             'source_type': SOURCE_OVERTIME},
        )

    return {
        'record_id': record_id,
        'rate': rate,
        'comp_time_ledger_id': ledger_id,
    }


# ---------------------------------------------------------------------------
# 加班冲销
# ---------------------------------------------------------------------------

def reverse_overtime(
    conn: sqlite3.Connection,
    tenant_id: int,
    record_id: int,
    remark: Optional[str] = None,
) -> Dict[str, Any]:
    """冲销一条已确认的加班记录。

    Returns:
        {'record_id': n, 'status': 'REVERSED', 'comp_time_ledger_id': n|None}

    Raises:
        ValueError: 记录不存在 / 已冲销。
    """
    record = conn.execute(
        'SELECT employee_id, approved_minutes, comp_type, status '
        'FROM overtime_records '
        'WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, record_id),
    ).fetchone()
    if not record:
        raise ValueError('OVERTIME_RECORD_NOT_FOUND')

    employee_id, approved_minutes, comp_type, status = record
    if status == RECORD_REVERSED:
        raise ValueError('OVERTIME_ALREADY_REVERSED')

    conn.execute(
        'UPDATE overtime_records SET status=?, updated_at=datetime(\'now\') '
        'WHERE tenant_id=? AND id=?',
        (RECORD_REVERSED, tenant_id, record_id),
    )

    ledger_id = None
    if comp_type == COMP_TYPE_COMP_TIME:
        result = append_comp_event(
            conn=conn,
            tenant_id=tenant_id,
            employee_id=employee_id,
            event_type=EVENT_REVERSE,
            minutes=int(approved_minutes),
            effective_date=_today(),
            source_type=SOURCE_OVERTIME,
            source_id=record_id,
            remark=remark,
        )
        ledger_id = result['ledger_id']

    return {
        'record_id': record_id,
        'status': RECORD_REVERSED,
        'comp_time_ledger_id': ledger_id,
    }


# ---------------------------------------------------------------------------
# 已认定加班时长统计
# ---------------------------------------------------------------------------

def read_approved_ot_minutes(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    date_from: str,
    date_to: str,
    ot_type: Optional[str] = None,
) -> int:
    """统计区间内已确认（CONFIRMED）的认定加班分钟数。"""
    sql = (
        'SELECT COALESCE(SUM(approved_minutes), 0) FROM overtime_records '
        "WHERE tenant_id=? AND employee_id=? AND status='CONFIRMED' "
        'AND work_date BETWEEN ? AND ?'
    )
    params: list = [tenant_id, employee_id, date_from, date_to]
    if ot_type:
        sql += ' AND ot_type=?'
        params.append(ot_type)
    row = conn.execute(sql, params).fetchone()
    return int(row[0]) if row and row[0] is not None else 0