# -*- coding: utf-8 -*-
"""期间日历 —— 按频率推导期间区间 / 期间编码，以及过账窗口上下界。

事实源约定：
  · 期间是**闭区间** [start, end]（末日含当天），与 `period_code` 一一对应；
  · 频率先归一（大小写 / 别名），未知频率抛 `PeriodError`；
  · 纯日期计算：不读 DB、不抛服务层错误，调用方负责转成自己的域错误；
  · 过账窗口与「月初往前推 N 月」同属一个内核，避免各单据各写一套口径。

计算的不是「会计期间主数据」（那是会计日历表），而是任意频率的日历切分。
"""

from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Any, Optional, Tuple

#: 规范频率：day / week / semi_monthly / biweekly / month / quarter / half_year / year
_FREQUENCY_ALIASES = {
    'day': 'day', 'daily': 'day',
    'week': 'week', 'weekly': 'week',
    'semi_monthly': 'semi_monthly', 'semimonthly': 'semi_monthly',
    'semi-monthly': 'semi_monthly',
    'biweekly': 'biweekly', 'bi_weekly': 'biweekly', 'bi-weekly': 'biweekly',
    'month': 'month', 'monthly': 'month', 'payroll_period': 'month',
    'quarter': 'quarter', 'quarterly': 'quarter',
    'half_year': 'half_year', 'halfyear': 'half_year', 'half-year': 'half_year',
    'semiannual': 'half_year', 'semi_annual': 'half_year',
    'year': 'year', 'yearly': 'year', 'annual': 'year', 'annually': 'year',
}


class PeriodError(ValueError):
    """期间入参非法（频率不支持 / 日期或期间编码无法解析）。"""

    def __init__(self, message: str, *, rule: str = 'PERIOD_INVALID'):
        super().__init__(message)
        self.rule = rule


def resolve_frequency(frequency: Any, default: str = 'month') -> str:
    """把 UI / 配置里的频率关键词归一成规范频率。"""
    key = str(frequency or default).strip().lower().replace(' ', '_')
    canonical = _FREQUENCY_ALIASES.get(key)
    if not canonical:
        raise PeriodError('不支持的期间频率: {0}'.format(frequency),
                          rule='PERIOD_FREQUENCY_UNSUPPORTED')
    return canonical


def as_date(value: Any) -> date:
    """str / datetime / date → date（字符串只取前 10 位日期部分）。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as error:
        raise PeriodError('无法解析为日期: {0!r}'.format(value),
                          rule='PERIOD_DATE_INVALID') from error


def month_end(day: date) -> date:
    """当月最后一天。"""
    return day.replace(day=monthrange(day.year, day.month)[1])


def add_months(day: Any, months: Any) -> date:
    """加/减自然月；目标月无对应日时夹取到月末（1/31 + 1 月 = 2/28 或 2/29）。"""
    current = as_date(day)
    total = current.year * 12 + (current.month - 1) + int(months or 0)
    year, month_index = divmod(total, 12)
    month = month_index + 1
    return date(year, month, min(current.day, monthrange(year, month)[1]))


def period_bounds(frequency: Any, as_of: Any) -> Tuple[date, date]:
    """as_of 所属期间（闭区间）。返回 (start, end)。

    semi_monthly = 1~15 / 16~月末；biweekly = 自当年 1 月 1 日起每 14 天为一期，
    末期截到 12 月 31 日（跨年不并期，便于按自然年出报表）。
    """
    freq = resolve_frequency(frequency)
    day = as_date(as_of)
    if freq == 'day':
        return day, day
    if freq == 'week':
        start = day - timedelta(days=day.isoweekday() - 1)
        return start, start + timedelta(days=6)
    if freq == 'month':
        return day.replace(day=1), month_end(day)
    if freq == 'semi_monthly':
        if day.day <= 15:
            return day.replace(day=1), day.replace(day=15)
        return day.replace(day=16), month_end(day)
    if freq == 'biweekly':
        year_start = date(day.year, 1, 1)
        block = (day - year_start).days // 14
        start = year_start + timedelta(days=block * 14)
        return start, min(start + timedelta(days=13), date(day.year, 12, 31))
    if freq == 'quarter':
        month = (day.month - 1) // 3 * 3 + 1
        start = date(day.year, month, 1)
        if month == 10:
            end = date(day.year + 1, 1, 1) - timedelta(days=1)
        else:
            end = date(day.year, month + 3, 1) - timedelta(days=1)
        return start, end
    if freq == 'half_year':
        start = date(day.year, 1 if day.month <= 6 else 7, 1)
        return start, month_end(date(day.year, 6 if day.month <= 6 else 12, 1))
    return date(day.year, 1, 1), date(day.year, 12, 31)


def period_code(frequency: Any, as_of: Any) -> str:
    """期间编码：day→YYYY-MM-DD / week→YYYY-Www / month→YYYY-MM /
    quarter→YYYY-Qn / half_year→YYYY-Hn / year→YYYY。

    semi_monthly / biweekly 没有自然编码，统一用期间起始日（YYYY-MM-DD）。
    """
    freq = resolve_frequency(frequency)
    day = as_date(as_of)
    start, _end = period_bounds(freq, day)
    if freq == 'day':
        return day.isoformat()
    if freq == 'week':
        iso = day.isocalendar()
        return '{0}-W{1:02d}'.format(iso[0], iso[1])
    if freq == 'month':
        return '{0:04d}-{1:02d}'.format(day.year, day.month)
    if freq == 'quarter':
        return '{0}-Q{1}'.format(day.year, (day.month - 1) // 3 + 1)
    if freq == 'half_year':
        return '{0}-H{1}'.format(day.year, 1 if day.month <= 6 else 2)
    if freq == 'year':
        return str(day.year)
    return start.isoformat()


def bounds_from_period_code(frequency: Any, code: Any) -> Tuple[date, date]:
    """期间编码 → 期间区间（闭区间），编码格式与 `period_code` 一致。"""
    freq = resolve_frequency(frequency)
    try:
        text = str(code or '').strip()
        if freq in ('day', 'semi_monthly', 'biweekly'):
            return period_bounds(freq, text)
        if freq == 'week':
            year, week = text.split('-W')
            start = date.fromisocalendar(int(year), int(week), 1)
            return start, start + timedelta(days=6)
        if freq == 'month':
            year, month = text.split('-')
            return period_bounds(freq, date(int(year), int(month), 1))
        if freq == 'quarter':
            year, quarter = text.split('-Q')
            return period_bounds(freq, date(int(year), (int(quarter) - 1) * 3 + 1, 1))
        if freq == 'half_year':
            year, half = text.split('-H')
            return period_bounds(freq, date(int(year), 1 if int(half) == 1 else 7, 1))
        return period_bounds(freq, date(int(text), 1, 1))
    except PeriodError:
        raise
    except (TypeError, ValueError) as error:
        raise PeriodError('期间编码非法: {0!r}'.format(code),
                          rule='PERIOD_CODE_INVALID') from error


def month_start_back(months: Any, today: Optional[Any] = None) -> date:
    """当前月月初往前推 months 个月的月初（过账窗口下界口径）。"""
    day = as_date(today) if today not in (None, '') else date.today()
    total = day.year * 12 + (day.month - 1) - max(int(months or 0), 0)
    return date(total // 12, total % 12 + 1, 1)


def posting_window(months_back: Any, forward_days: Any,
                   today: Optional[Any] = None) -> Tuple[str, str]:
    """过账窗口 (下界, 上界) 的 ISO 字符串 = (向前推月数月初, 今天 + 允许提前天数)。"""
    day = as_date(today) if today not in (None, '') else date.today()
    lower = month_start_back(months_back, day)
    upper = day + timedelta(days=max(int(forward_days or 0), 0))
    return lower.isoformat(), upper.isoformat()