# -*- coding: utf-8 -*-
"""HCM 员工薪资关系服务（B1-T1，考勤薪资域）。

依据:
  docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.1（薪资关系）/ §3（payroll_profile_service）

职责:
  · 按日解析员工在指定日期生效的薪资关系版本（resolve_profile）
  · 金额口径校验 + 最低工资比对（validate_profile，纯函数，不触库）
  · 建版本前的区间重叠拦截与落库（create_profile）
  · 关闭版本（close_profile：写 effective_to + inactive，主数据两态无状态机）

约定:
  · 生效期按闭区间 [effective_from, effective_to] 比较（规格 §3 口径 `effective_to >= on_date`），
    effective_to 为空 = 无终止。
  · 同员工同任职区间重叠即 `PAYROLL_PROFILE_AMBIGUOUS`（建版本与按日解析共用该错误码）。
  · 最低工资只产出告警码 `PAYROLL_PROFILE_BELOW_MIN_WAGE`，不阻断落库。
  · 月标准工时 = 工时制度 standard_daily_minutes × 月计薪天数参数 ÷ 60；
    月计薪天数只从控制参数 payroll_month_work_days 读，禁止代码写死 21.75 / 174。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Mapping, Optional

from meta.services.payroll_item_service import (
    PAY_FREQUENCY_FALLBACK,
    declared_default,
)

_ACTIVE = 'active'
_INACTIVE = 'inactive'
_FREQUENCY_HOURLY = 'HOURLY'
_ENTITY = 'employee_payroll_profile'
_TABLE = 'employee_payroll_profiles'

#: 月计薪天数（decimal，迁移 v536 播种 21.75）
PARAM_MONTH_WORK_DAYS = 'payroll_month_work_days'
#: 平台级最低小时工资（小时口径，优先级低于城市月最低工资）
PARAM_MIN_HOURLY_WAGE = 'attendance_piece_min_hourly_wage'

CODE_AMBIGUOUS = 'PAYROLL_PROFILE_AMBIGUOUS'
CODE_NOT_FOUND = 'PAYROLL_PROFILE_NOT_FOUND'
CODE_RATE_REQUIRED = 'PAYROLL_PROFILE_RATE_REQUIRED'
CODE_AMOUNT_REQUIRED = 'PAYROLL_PROFILE_AMOUNT_REQUIRED'
CODE_AMOUNT_CONFLICT = 'PAYROLL_PROFILE_AMOUNT_CONFLICT'
WARNING_BELOW_MIN_WAGE = 'PAYROLL_PROFILE_BELOW_MIN_WAGE'

#: effective_to 为空时的上界（闭区间比较用）
_OPEN_END = '9999-12-31'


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


def _number(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _rows(conn, sql: str, params: Any) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _read_number_param(code: str) -> Optional[float]:
    """读平台控制参数（缺表 / 未定义 / 异常 → None，不打断业务）。"""
    try:
        from meta.core.parameter_reader import read_parameter
        return _number(read_parameter(None, code))
    except Exception:  # noqa: BLE001 - 参数不可用不得阻断薪资关系落库
        return None


# ----------------------------------------------------------------------
# 站点参数装配（城市最低工资 / 工时制度 / 平台参数）
# ----------------------------------------------------------------------
def load_site_settings(conn, tenant_id: int, *, city_id: Any = None,
                       work_time_system_id: Any = None) -> Dict[str, Any]:
    """装配 validate_profile 所需的 site_settings。

    Args:
        city_id: 员工参保城市（social_insurance_cities.id），取其月最低工资。
        work_time_system_id: 工时制度（attendance_work_time_systems.id），取其标准日工时（分钟）。
    缺项键直接省略，validate_profile 会跳过对应换算。
    """
    settings: Dict[str, Any] = {}
    if city_id:
        row = _rows(conn, 'SELECT min_wage_amount FROM social_insurance_cities '
                         'WHERE id = ? AND tenant_id = ?', (city_id, tenant_id))
        if row:
            settings['min_wage_amount'] = row[0]['min_wage_amount']
    if work_time_system_id:
        row = _rows(conn, 'SELECT standard_daily_minutes FROM attendance_work_time_systems '
                         'WHERE id = ? AND tenant_id = ?',
                    (work_time_system_id, tenant_id))
        if row:
            settings['standard_daily_minutes'] = row[0]['standard_daily_minutes']
    month_work_days = _read_number_param(PARAM_MONTH_WORK_DAYS)
    if month_work_days is not None:
        settings['month_work_days'] = month_work_days
    min_hourly_wage = _read_number_param(PARAM_MIN_HOURLY_WAGE)
    if min_hourly_wage is not None:
        settings['min_hourly_wage'] = min_hourly_wage
    return settings


def _month_standard_hours(settings: Mapping[str, Any]) -> Optional[float]:
    daily_minutes = _number(settings.get('standard_daily_minutes'))
    month_work_days = _number(settings.get('month_work_days'))
    if not daily_minutes or not month_work_days:
        return None
    return daily_minutes * month_work_days / 60.0


def _min_wage_hourly(settings: Mapping[str, Any],
                     standard_hours: Optional[float]) -> Optional[float]:
    """阈值优先级：城市月最低工资（换算小时）> 平台最低小时工资 > 无阈值。"""
    month_amount = _number(settings.get('min_wage_amount'))
    if month_amount is not None and standard_hours:
        return round(month_amount / standard_hours, 6)
    return _number(settings.get('min_hourly_wage'))


# ----------------------------------------------------------------------
# 校验 / 解析 / 建版本 / 关闭
# ----------------------------------------------------------------------
def validate_profile(profile: Mapping[str, Any],
                     site_settings: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """校验金额口径并比对最低工资（纯函数）。

    Returns:
        {'warning_codes': [...], 'min_hourly_wage': float|None,
         'effective_hourly_rate': float|None}

    Raises:
        ValueError: 金额口径不满足，错误串以错误码开头（rate_required /
                    amount_required / amount_conflict）。
    """
    frequency = str(profile.get('pay_frequency') or '').upper()
    hourly_rate = _number(profile.get('hourly_rate'))
    base_amount = _number(profile.get('base_amount'))

    if frequency == _FREQUENCY_HOURLY:
        if hourly_rate is None:
            raise ValueError('%s: pay_frequency=HOURLY 必须填 hourly_rate'
                             % CODE_RATE_REQUIRED)
        if base_amount is not None:
            raise ValueError('%s: pay_frequency=HOURLY 不得填 base_amount'
                             % CODE_AMOUNT_CONFLICT)
    elif base_amount is None:
        raise ValueError('%s: pay_frequency=%s 必须填 base_amount'
                         % (CODE_AMOUNT_REQUIRED, frequency or '<空>'))

    settings = dict(site_settings or {})
    standard_hours = _month_standard_hours(settings)
    threshold = _min_wage_hourly(settings, standard_hours)

    effective_rate: Optional[float]
    if frequency == _FREQUENCY_HOURLY:
        effective_rate = hourly_rate
    elif base_amount is not None and standard_hours:
        effective_rate = base_amount / standard_hours
    else:
        effective_rate = None

    warning_codes: List[str] = []
    if (threshold is not None and effective_rate is not None
            and effective_rate < threshold):
        warning_codes.append(WARNING_BELOW_MIN_WAGE)

    return {
        'warning_codes': warning_codes,
        'min_hourly_wage': threshold,
        'effective_hourly_rate': (round(effective_rate, 6)
                                  if effective_rate is not None else None),
    }


def _overlap_rows(conn, tenant_id: int,
                  profile: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """同员工同任职区间内与待建版本重叠的 ACTIVE 记录。"""
    effective_from = _as_iso(profile.get('effective_from'))
    effective_to = _as_iso(profile.get('effective_to')) or _OPEN_END
    employment_id = profile.get('employment_id')
    if employment_id in (None, ''):
        scope_sql = 'employment_id IS NULL'
        params: List[Any] = [tenant_id, profile.get('employee_id'),
                             effective_to, effective_from]
    else:
        scope_sql = 'employment_id = ?'
        params = [tenant_id, profile.get('employee_id'), employment_id,
                  effective_to, effective_from]
    return _rows(
        conn,
        'SELECT id FROM %s WHERE tenant_id = ? AND employee_id = ? '
        "AND status = '%s' AND %s "
        'AND effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)'
        % (_TABLE, _ACTIVE, scope_sql),
        params)


def resolve_profile(conn, tenant_id: int, employee_id: Any, on_date: Any,
                    employment_id: Any = None) -> Optional[Dict[str, Any]]:
    """按日解析生效版本；多于一条时抛 PAYROLL_PROFILE_AMBIGUOUS。

    同员工可能同时存在任职级与员工级版本，按「更具体优先」取值：
    给定 employment_id 时先取该任职的记录，否则先取 employee 级（employment_id 为空）记录；
    同一优先级内仍多于一条即视为数据歧义。
    """
    day = _as_iso(on_date)
    rows = _rows(
        conn,
        'SELECT * FROM %s WHERE tenant_id = ? AND employee_id = ? '
        "AND status = '%s' AND effective_from <= ? "
        'AND (effective_to IS NULL OR effective_to >= ?)'
        % (_TABLE, _ACTIVE),
        (tenant_id, employee_id, day, day))
    if not rows:
        return None

    if employment_id not in (None, ''):
        preferred = [row for row in rows
                     if row.get('employment_id') == employment_id]
        if not preferred:
            preferred = [row for row in rows
                         if row.get('employment_id') in (None, '')]
    else:
        preferred = [row for row in rows if row.get('employment_id') in (None, '')]
    if not preferred:
        preferred = rows
    if len(preferred) > 1:
        raise ValueError('%s: 员工 %s 在 %s 命中 %d 条生效薪资关系'
                         % (CODE_AMBIGUOUS, employee_id, day, len(preferred)))
    return preferred[0]


def create_profile(conn, tenant_id: int, profile: Mapping[str, Any],
                   site_settings: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """建薪资关系版本：先校验金额口径，再拦截区间重叠，最后落库。

    Returns:
        {'id': int, 'warning_codes': [...], 'min_hourly_wage': float|None,
         'effective_hourly_rate': float|None}
    """
    result = validate_profile(profile, site_settings)

    overlaps = _overlap_rows(conn, tenant_id, profile)
    if overlaps:
        raise ValueError('%s: 员工 %s 的生效区间与版本 %s 重叠'
                         % (CODE_AMBIGUOUS, profile.get('employee_id'),
                            ','.join(str(row['id']) for row in overlaps)))

    cursor = conn.execute(
        'INSERT INTO %s (employee_id, employment_id, pay_frequency, currency_id, '
        'base_amount, hourly_rate, social_insurance_city_id, bank_account_id, '
        'effective_from, effective_to, status, change_reason, tenant_id, '
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "datetime('now'), datetime('now'))" % _TABLE,
        (profile.get('employee_id'), profile.get('employment_id'),
         str(profile.get('pay_frequency') or declared_default(
             _ENTITY, 'pay_frequency', PAY_FREQUENCY_FALLBACK)).upper(),
         profile.get('currency_id'), profile.get('base_amount'),
         profile.get('hourly_rate'), profile.get('social_insurance_city_id'),
         profile.get('bank_account_id'), _as_iso(profile.get('effective_from')),
         _as_iso(profile.get('effective_to')),
         str(profile.get('status') or _ACTIVE).lower(),
         profile.get('change_reason'), tenant_id))
    result['id'] = cursor.lastrowid
    return result


def close_profile(conn, tenant_id: int, profile_id: Any,
                  close_date: Any = None) -> Dict[str, Any]:
    """关闭薪资关系：写 effective_to + inactive（主数据两态，无独立状态机）。

    已关闭的记录直接返回 changed=False（幂等），不改写历史。
    """
    rows = _rows(conn, 'SELECT id, status, effective_to FROM %s WHERE id = ? '
                       'AND tenant_id = ?' % _TABLE, (profile_id, tenant_id))
    if not rows:
        raise ValueError('%s: 薪资关系 %s 不存在' % (CODE_NOT_FOUND, profile_id))
    row = rows[0]
    if str(row.get('status') or '').lower() != _ACTIVE:
        return {'id': row['id'], 'status': row['status'],
                'effective_to': row.get('effective_to'), 'changed': False}

    effective_to = _as_iso(close_date) or date.today().isoformat()

    # 主数据无独立状态机：关闭 = 写 effective_to + inactive，走平台仓储白名单写入
    from meta.core.meta_repository import MetaRepository

    updated = MetaRepository(conn, _ENTITY, tenant_id=tenant_id).update_allowed(
        profile_id, {'status': _INACTIVE, 'effective_to': effective_to}, audit=False)
    if not updated:
        raise ValueError('%s: 薪资关系 %s 关闭失败' % (CODE_NOT_FOUND, profile_id))
    return {'id': row['id'], 'status': _INACTIVE,
            'effective_to': effective_to, 'changed': True}


__all__ = [
    'CODE_AMBIGUOUS', 'CODE_NOT_FOUND', 'CODE_AMOUNT_CONFLICT',
    'CODE_AMOUNT_REQUIRED', 'CODE_RATE_REQUIRED', 'WARNING_BELOW_MIN_WAGE',
    'PARAM_MIN_HOURLY_WAGE', 'PARAM_MONTH_WORK_DAYS',
    'create_profile', 'close_profile', 'load_site_settings',
    'resolve_profile', 'validate_profile',
]