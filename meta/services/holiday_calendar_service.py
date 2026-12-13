# -*- coding: utf-8 -*-
"""[S1] HCM 考勤配置域：节假日日历与加班倍率派生。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md K7 / §2.1 / §11 S2 / §12 H1

单一事实（本模块为唯一实现）:
  · 不新建平行日历对象：周模式取 ``calendars.day_mask_*``，
    法定节假日 / 企业休息日 / 调休上班日取 ``calendar_days.day_type``。
  · 派生日类型 4 值：``workday`` / ``holiday`` / ``statutory_holiday`` / ``makeup_workday``。
      例外日 statutory_holiday → statutory_holiday（3.0 倍率）
      例外日 holiday          → holiday（企业休息日）
      例外日 workday          → makeup_workday（调休上班，按工作日计）
      无例外日 → 周掩码命中 workday，否则 holiday（周休）
  · 倍率优先级：``calendar_days.ot_rate`` 非空 > 工时制度 ``ot_rates[ot_type]`` > 内置默认。
  · 全读路径（无 INSERT/UPDATE/DELETE）；原生 SQL 均带 tenant_id；
    缺日历 / 日历非 ACTIVE / 例外日类型未知一律 fail-closed。
"""
from __future__ import annotations

import json as _json
import logging
import sqlite3
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DAY_TYPE_WORKDAY = 'workday'
DAY_TYPE_HOLIDAY = 'holiday'
DAY_TYPE_STATUTORY_HOLIDAY = 'statutory_holiday'
DAY_TYPE_MAKEUP_WORKDAY = 'makeup_workday'

#: 计薪口径上的「工作日」= 普通工作日 + 调休上班日
WORKDAY_DAY_TYPES = frozenset({DAY_TYPE_WORKDAY, DAY_TYPE_MAKEUP_WORKDAY})

#: 日历例外日 → 派生日类型（未登记的 day_type 一律 fail-closed）
EXCEPTION_DAY_TYPE_MAP = {
    DAY_TYPE_STATUTORY_HOLIDAY: DAY_TYPE_STATUTORY_HOLIDAY,
    DAY_TYPE_HOLIDAY: DAY_TYPE_HOLIDAY,
    DAY_TYPE_WORKDAY: DAY_TYPE_MAKEUP_WORKDAY,
}

#: 加班类型 → 默认倍率（工时制度 ot_rates 未配置时的兜底，§11 S2）
OT_TYPE_RATE = {
    'WEEKDAY': 1.5,
    'REST_DAY': 2.0,
    'HOLIDAY': 3.0,
}

#: 派生日类型 → 加班类型枚举键（§12.8 S18）
DAY_TYPE_TO_OT_TYPE = {
    DAY_TYPE_WORKDAY: 'WEEKDAY',
    DAY_TYPE_MAKEUP_WORKDAY: 'WEEKDAY',
    DAY_TYPE_HOLIDAY: 'REST_DAY',
    DAY_TYPE_STATUTORY_HOLIDAY: 'HOLIDAY',
}

#: calendars 周掩码列，按 weekday() 0=周一..6=周日 排列
_WEEKDAY_MASK_COLUMNS = (
    'day_mask_mon', 'day_mask_tue', 'day_mask_wed',
    'day_mask_thu', 'day_mask_fri', 'day_mask_sat', 'day_mask_sun',
)
_CALENDAR_ACTIVE = 'active'
_GROUP_CALENDAR_MISSING = 'CALENDAR_MISSING: attendance group has no active calendar'


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------

def _date_text(value: Any) -> str:
    """统一为 YYYY-MM-DD（容忍 datetime 文本与空格分隔）。"""
    text = str(value or '').strip().replace('T', ' ')
    return text[:10]


def _as_date(value: Any) -> date:
    return date.fromisoformat(_date_text(value))


def _calendar_from_row(row: Tuple[Any, ...]) -> Dict[str, Any]:
    return {
        'id': int(row[0]),
        'masks': tuple(bool(row[i]) for i in range(1, 8)),
        'status': str(row[8] or ''),
    }


_CALENDAR_SELECT = (
    'SELECT c.id, c.day_mask_mon, c.day_mask_tue, c.day_mask_wed, '
    '       c.day_mask_thu, c.day_mask_fri, c.day_mask_sat, c.day_mask_sun, '
    '       c.status '
)


def _load_calendar(conn: sqlite3.Connection, tenant_id: int,
                   calendar_id: int) -> Dict[str, Any]:
    row = conn.execute(
        _CALENDAR_SELECT + 'FROM calendars c WHERE c.tenant_id=? AND c.id=? LIMIT 1',
        (tenant_id, calendar_id),
    ).fetchone()
    if not row:
        raise ValueError('CALENDAR_MISSING: calendar %s not found' % calendar_id)
    calendar = _calendar_from_row(row)
    if calendar['status'].strip().lower() != _CALENDAR_ACTIVE:
        raise ValueError('CALENDAR_MISSING: calendar %s is not active' % calendar_id)
    return calendar


def _load_group_calendar(conn: sqlite3.Connection, tenant_id: int,
                         group_id: int) -> Dict[str, Any]:
    """考勤组绑定的日历（写入口径与日结一致：组缺日历即 fail-closed）。"""
    row = conn.execute(
        _CALENDAR_SELECT + 'FROM attendance_groups g JOIN calendars c ON c.id=g.calendar_id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if not row or _calendar_from_row(row)['status'].strip().lower() != _CALENDAR_ACTIVE:
        raise ValueError(_GROUP_CALENDAR_MISSING)
    return _calendar_from_row(row)


def _load_exception(conn: sqlite3.Connection, tenant_id: int, calendar_id: int,
                    work_date: Any) -> Optional[Tuple[str, Optional[float]]]:
    row = conn.execute(
        'SELECT cd.day_type, cd.ot_rate FROM calendar_days cd '
        'WHERE cd.tenant_id=? AND cd.calendar_id=? AND date(cd.date)=? LIMIT 1',
        (tenant_id, calendar_id, _date_text(work_date)),
    ).fetchone()
    if not row:
        return None
    raw_type = str(row[0] or '').strip().lower()
    if raw_type not in EXCEPTION_DAY_TYPE_MAP:
        raise ValueError('CALENDAR_MISSING: unknown calendar day_type %r' % raw_type)
    ot_rate = float(row[1]) if row[1] is not None else None
    return EXCEPTION_DAY_TYPE_MAP[raw_type], ot_rate


def _derive_day(calendar: Dict[str, Any], work_date: Any,
                exception: Optional[Tuple[str, Optional[float]]]) -> Dict[str, Any]:
    if exception is not None:
        day_type, ot_rate = exception
        return {
            'calendar_id': calendar['id'],
            'work_date': _date_text(work_date),
            'day_type': day_type,
            'is_workday': day_type in WORKDAY_DAY_TYPES,
            'ot_rate': ot_rate,
            'source': 'EXCEPTION',
        }
    day = _as_date(work_date)
    is_workday = bool(calendar['masks'][day.weekday()])
    day_type = DAY_TYPE_WORKDAY if is_workday else DAY_TYPE_HOLIDAY
    return {
        'calendar_id': calendar['id'],
        'work_date': day.isoformat(),
        'day_type': day_type,
        'is_workday': is_workday,
        'ot_rate': None,
        'source': 'WEEK_MASK',
    }


# ---------------------------------------------------------------------------
# 日类型派生
# ---------------------------------------------------------------------------

def resolve_calendar_day(conn: sqlite3.Connection, tenant_id: int,
                         calendar_id: int, work_date: Any) -> Dict[str, Any]:
    """按日历解析单日派生日类型。

    Returns:
        {'calendar_id', 'work_date', 'day_type', 'is_workday', 'ot_rate', 'source'}

    Raises:
        ValueError: CALENDAR_MISSING（日历缺失 / 非 ACTIVE / 例外日类型未知）。
    """
    calendar = _load_calendar(conn, tenant_id, calendar_id)
    exception = _load_exception(conn, tenant_id, calendar_id, work_date)
    return _derive_day(calendar, work_date, exception)


def resolve_group_day(conn: sqlite3.Connection, tenant_id: int,
                      group_id: int, work_date: Any) -> Dict[str, Any]:
    """按考勤组绑定的日历解析单日派生日类型（下游日结 / 加班唯一入口）。"""
    calendar = _load_group_calendar(conn, tenant_id, group_id)
    exception = _load_exception(conn, tenant_id, calendar['id'], work_date)
    result = _derive_day(calendar, work_date, exception)
    result['group_id'] = group_id
    return result


def resolve_group_calendar_id(conn: sqlite3.Connection, tenant_id: int,
                              group_id: int) -> int:
    """返回考勤组绑定的日历 id（缺失 / 非 ACTIVE → CALENDAR_MISSING）。"""
    return int(_load_group_calendar(conn, tenant_id, group_id)['id'])


def resolve_group_day_type(conn: sqlite3.Connection, tenant_id: int,
                           group_id: int, work_date: Any
                           ) -> Tuple[str, Optional[float]]:
    """兼容既有日结调用：返回 ``(day_type, calendar_day.ot_rate|None)``。"""
    result = resolve_group_day(conn, tenant_id, group_id, work_date)
    return result['day_type'], result['ot_rate']


def resolve_range(conn: sqlite3.Connection, tenant_id: int, calendar_id: int,
                  start_date: Any, end_date: Any) -> List[Dict[str, Any]]:
    """批量解析日期区间（一次读日历 + 一次读例外日，避免逐日查库）。"""
    calendar = _load_calendar(conn, tenant_id, calendar_id)
    start = _as_date(start_date)
    end = _as_date(end_date)
    if end < start:
        raise ValueError('INVALID_DATE_RANGE: end date before start date')

    rows = conn.execute(
        'SELECT date(cd.date), cd.day_type, cd.ot_rate FROM calendar_days cd '
        'WHERE cd.tenant_id=? AND cd.calendar_id=? '
        '  AND date(cd.date)>=? AND date(cd.date)<=?',
        (tenant_id, calendar_id, start.isoformat(), end.isoformat()),
    ).fetchall()
    exceptions: Dict[str, Tuple[str, Optional[float]]] = {}
    for raw_date, raw_type, raw_rate in rows:
        kind = str(raw_type or '').strip().lower()
        if kind not in EXCEPTION_DAY_TYPE_MAP:
            raise ValueError('CALENDAR_MISSING: unknown calendar day_type %r' % kind)
        exceptions[_date_text(raw_date)] = (
            EXCEPTION_DAY_TYPE_MAP[kind],
            float(raw_rate) if raw_rate is not None else None,
        )

    result: List[Dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        key = cursor.isoformat()
        result.append(_derive_day(calendar, key, exceptions.get(key)))
        cursor += timedelta(days=1)
    return result


def list_workdays(conn: sqlite3.Connection, tenant_id: int, calendar_id: int,
                  start_date: Any, end_date: Any) -> List[str]:
    """区间内计薪工作日（普通工作日 + 调休上班日）日期列表。"""
    return [item['work_date'] for item in
            resolve_range(conn, tenant_id, calendar_id, start_date, end_date)
            if item['is_workday']]


def count_workdays(conn: sqlite3.Connection, tenant_id: int, calendar_id: int,
                   start_date: Any, end_date: Any) -> int:
    return len(list_workdays(conn, tenant_id, calendar_id, start_date, end_date))


# ---------------------------------------------------------------------------
# 倍率派生
# ---------------------------------------------------------------------------

def _loads_dict(value: Any, field: str = 'ot_rates',
                system_id: Any = None) -> Dict[str, Any]:
    """解析工时制度 JSON 字段；非法值回落空字典，但记录 OT_RATES_INVALID 告警。

    写入口已由 ``meta.core.json_contract.validate_object_json``（H4）拦截非法值，
    此处兜的是存量脏数据：回落行为不变（仍走内置默认），只是不再静默失败。
    """
    if not value:
        return {}
    try:
        data = _json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError) as exc:
        logger.warning(
            'OT_RATES_INVALID: system_id=%s 字段 %s 非法 JSON，已回落内置默认: %s',
            system_id, field, exc)
        return {}
    if not isinstance(data, dict):
        logger.warning(
            'OT_RATES_INVALID: system_id=%s 字段 %s 不是 JSON 对象，已回落内置默认',
            system_id, field)
        return {}
    return data


def load_ot_rates(conn: sqlite3.Connection, tenant_id: int,
                  group_id: int) -> Dict[str, float]:
    """考勤组工时制度配置的倍率；非法/缺失按空处理（回落内置默认）。"""
    row = conn.execute(
        'SELECT wts.id, wts.ot_rates FROM attendance_work_time_systems wts '
        'JOIN attendance_groups g ON g.work_time_system_id = wts.id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if not row:
        return {}
    system_id, raw = row[0], row[1]
    result: Dict[str, float] = {}
    for key, value in _loads_dict(raw, 'ot_rates', system_id).items():
        try:
            rate = float(value)
        except (TypeError, ValueError):
            logger.warning(
                'OT_RATES_INVALID: system_id=%s 字段 ot_rates 的 %s 不是数字，已跳过',
                system_id, key)
            continue
        if rate <= 0:
            logger.warning(
                'OT_RATES_INVALID: system_id=%s 字段 ot_rates 的 %s 必须大于 0，已跳过',
                system_id, key)
            continue
        result[str(key)] = rate
    return result


def compute_default_rate(ot_type: str) -> float:
    """内置默认倍率；未知加班类型 fail-closed。"""
    if ot_type not in OT_TYPE_RATE:
        raise ValueError('INVALID_OT_TYPE')
    return float(OT_TYPE_RATE[ot_type])


def resolve_effective_rate(conn: sqlite3.Connection, tenant_id: int, group_id: int,
                           ot_type: str,
                           calendar_ot_rate: Optional[float] = None) -> float:
    """倍率优先级：calendar_day.ot_rate 非空 > ot_rates[ot_type] > 内置默认。"""
    if calendar_ot_rate is not None:
        return float(calendar_ot_rate)
    configured = load_ot_rates(conn, tenant_id, group_id)
    if ot_type in configured and configured[ot_type] > 0:
        return configured[ot_type]
    return compute_default_rate(ot_type)


def resolve_group_rate(conn: sqlite3.Connection, tenant_id: int, group_id: int,
                       work_date: Any, ot_type: Optional[str] = None) -> float:
    """按考勤组 + 日期一次性解析倍率（未传 ot_type 时由派生日类型映射）。"""
    day = resolve_group_day(conn, tenant_id, group_id, work_date)
    key = ot_type or DAY_TYPE_TO_OT_TYPE[day['day_type']]
    return resolve_effective_rate(conn, tenant_id, group_id, key, day['ot_rate'])