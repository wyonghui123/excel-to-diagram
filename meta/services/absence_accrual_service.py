# -*- coding: utf-8 -*-
"""HCM 假勤应计 / 结转 / 到期作业。

依据 docs/specs/spec-hcm-attendance-leave-2026-12-10.md：
  · §2.5 absence_accrual_rule：frequency / amount / basis / tenure_bands /
    proration / max_per_year；
  · R-LEV-3：入职、离职当年按服务天数折算（proration）；
  · H12 工龄口径：tenure_source=SENIORITY 按入职日期、WORK_YEARS 按参加工作日期
    （work_start_date 为空则回退入职日期）；
  · H13 取整口径：rounding=NONE / HALF_DAY / FULL_DAY，按步长向下取整（不超发）；
  · R-LEV-4：结转不超过 `carryover_limit`，到期由作业追加 `EXPIRE`；
  · R-LEV-5：负余额仅在 `negative_limit > 0` 时放行（由 absence_calc_service 门禁）。

实现口径:
  · 余额仍为读时派生（K3/K10），本模块只追加 ledger 事件，不建可写余额表；
  · 幂等：应计以 `remark='accrual:<rule>:<plan>:<period_start>'` 标记，同周期重复执行跳过；
    结转以 `remark='carryover:<year>'` 标记，到期以 `remark='expire:<date>'` 标记；
  · 结转是「上年余额 → 先整笔 EXPIRE、再按上限 GRANT 结转额」，
    避免读时 SUM 把上年余额与结转额重复计入；
  · basis=SERVICE_DAYS / ATTENDANCE 需要排班或出勤真源，当前仅登记为 skipped，
    不臆造口径（避免静默错账）。
"""

import json
import math
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.period_calendar import (
    PeriodError,
    month_end as _month_end,
    period_bounds,
)
from meta.services.absence_eligibility_service import (
    evaluate_profile as _evaluate_profile,
    load_employee_facts as _load_employee_facts,
    load_profile as _load_eligibility_profile,
)
from meta.services.absence_calc_service import (
    EVENT_ADJUST,
    EVENT_ENCASH,
    EVENT_EXPIRE,
    EVENT_GRANT,
    EVENT_REVERSE,
    EVENT_USE,
    append_event,
    grant_accrual,
    open_batches,
    read_balance,
)

ACCRUAL_SOURCE = 'ACCRUAL_JOB'

#: remark 前缀（S36）：全部实现只允许在这 4 个前缀内比较，出现第 5 个即破坏单一事实
REMARK_ACCRUAL = 'accrual:'
REMARK_CARRYOVER = 'carryover:'
REMARK_CARRYOVER_EXPIRE = 'carryover-expire:'
REMARK_EXPIRE = 'expire:'
REMARK_PREFIXES = (REMARK_ACCRUAL, REMARK_CARRYOVER,
                   REMARK_CARRYOVER_EXPIRE, REMARK_EXPIRE)

FREQ_MONTHLY = 'MONTHLY'
FREQ_SEMI_MONTHLY = 'SEMI_MONTHLY'
FREQ_BIWEEKLY = 'BIWEEKLY'
FREQ_PAYROLL_PERIOD = 'PAYROLL_PERIOD'
FREQ_YEARLY = 'YEARLY'

BASIS_FIXED = 'FIXED'
BASIS_TENURE_BAND = 'TENURE_BAND'
BASIS_SERVICE_DAYS = 'SERVICE_DAYS'
BASIS_ATTENDANCE = 'ATTENDANCE'

PRORATION_NONE = 'NONE'
PRORATION_BY_SERVICE_DAYS = 'BY_SERVICE_DAYS'
PRORATION_BY_CALENDAR_DAYS = 'BY_CALENDAR_DAYS'

#: 工龄起算口径（H12）：SENIORITY=司龄(hire_date)、WORK_YEARS=工龄(work_start_date，空则回退)
TENURE_SENIORITY = 'SENIORITY'
TENURE_WORK_YEARS = 'WORK_YEARS'

#: 取整口径（H13）：按步长向下取整，不足一步归零（不超发）
ROUNDING_NONE = 'NONE'
ROUNDING_HALF_DAY = 'HALF_DAY'
ROUNDING_FULL_DAY = 'FULL_DAY'
_ROUNDING_STEPS = {
    ROUNDING_NONE: 0.0,
    ROUNDING_HALF_DAY: 0.5,
    ROUNDING_FULL_DAY: 1.0,
}

_EPSILON = 1e-9


# ---------------------------------------------------------------------------
# 日期与口径辅助
# ---------------------------------------------------------------------------

def _marker(prefix: str, *parts) -> str:
    """受控 remark 构造（S36）：前缀不在白名单直接失败，杜绝第 5 个前缀。"""
    if prefix not in REMARK_PREFIXES:
        raise ValueError('REMARK_PREFIX_NOT_ALLOWED: {0}'.format(prefix))
    return prefix + ':'.join(str(part) for part in parts)


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _period_bounds(frequency: str, as_of: date):
    """按频率给出本次应计覆盖的周期 [start, end]（口径见 meta.core.period_calendar）。"""
    try:
        return period_bounds(frequency or FREQ_MONTHLY, as_of)
    except PeriodError as error:
        raise ValueError('INVALID_ACCRUAL_FREQUENCY: {0}'.format(frequency)) from error


def _tenure_years(hire_date: date, as_of: date) -> int:
    years = as_of.year - hire_date.year
    if (as_of.month, as_of.day) < (hire_date.month, hire_date.day):
        years -= 1
    return max(0, years)


def _tenure_anchor(employee: Dict[str, Any], tenure_source: str) -> date:
    """工龄起算日：WORK_YEARS 取参加工作日期，缺省回退入职日期（不臆造数据）。"""
    if str(tenure_source or TENURE_SENIORITY).upper() == TENURE_WORK_YEARS:
        return employee.get('work_start_date') or employee['hire_date']
    return employee['hire_date']


def _apply_rounding(amount: float, rounding: str) -> float:
    """按步长向下取整；步长为 0 表示不取整（保留 4 位小数口径）。"""
    step = _ROUNDING_STEPS.get(str(rounding or ROUNDING_NONE).upper())
    if step is None:
        raise ValueError('INVALID_ROUNDING: {0}'.format(rounding))
    if step <= _EPSILON:
        return round(amount, 4)
    return round(math.floor((amount + _EPSILON) / step) * step, 4)


def _band_amount(raw_bands, tenure_years: int, fallback: float) -> float:
    if not raw_bands:
        return fallback
    try:
        bands = json.loads(raw_bands) if isinstance(raw_bands, str) else raw_bands
    except (TypeError, ValueError):
        return fallback
    if not isinstance(bands, list):
        return fallback
    matched = None
    for band in bands:
        if not isinstance(band, dict):
            continue
        try:
            min_years = int(band.get('min_years') or 0)
            amount = float(band.get('amount') or 0)
        except (TypeError, ValueError):
            continue
        if tenure_years >= min_years and (matched is None or min_years >= matched[0]):
            matched = (min_years, amount)
    return matched[1] if matched else fallback


def _employed_days(start: date, end: date, hire: date,
                   termination: Optional[date]) -> int:
    if end < start:
        return 0
    actual_start = max(start, hire)
    actual_end = min(end, termination) if termination else end
    if actual_end < actual_start:
        return 0
    return (actual_end - actual_start).days + 1


def _proration_ratio(proration, period_start: date, period_end: date,
                     hire: date, termination: Optional[date]) -> float:
    mode = str(proration or PRORATION_NONE).upper()
    if mode == PRORATION_NONE:
        return 1.0
    if mode == PRORATION_BY_SERVICE_DAYS:
        total = (period_end - period_start).days + 1
        return _employed_days(period_start, period_end, hire, termination) / total
    if mode == PRORATION_BY_CALENDAR_DAYS:
        year_start = date(period_start.year, 1, 1)
        year_end = date(period_start.year, 12, 31)
        total = (year_end - year_start).days + 1
        return _employed_days(year_start, year_end, hire, termination) / total
    raise ValueError('INVALID_PRORATION: {0}'.format(proration))


def _balance_as_of(conn, tenant_id: int, employee_id: int, plan_id: int,
                   day: date) -> float:
    row = conn.execute(
        'SELECT COALESCE(SUM(CASE event_type '
        "WHEN 'GRANT' THEN quantity WHEN 'USE' THEN -quantity "
        "WHEN 'EXPIRE' THEN -quantity WHEN 'REVERSE' THEN -quantity "
        "WHEN 'ENCASH' THEN -quantity ELSE quantity END), 0) "
        'FROM absence_ledgers WHERE tenant_id=? AND employee_id=? AND plan_id=? '
        'AND effective_date <= ?',
        (tenant_id, employee_id, plan_id, day.isoformat()),
    ).fetchone()
    return float(row[0]) if row else 0.0


def _granted_in_year(conn, tenant_id: int, employee_id: int, plan_id: int,
                     year: int) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM absence_ledgers "
        "WHERE tenant_id=? AND employee_id=? AND plan_id=? "
        "AND source_type=? AND event_type IN (?, ?) "
        "AND effective_date >= ? AND effective_date <= ? "
        "AND (remark IS NULL OR remark NOT LIKE 'carryover:%')",
        (tenant_id, employee_id, plan_id, ACCRUAL_SOURCE, EVENT_GRANT,
         EVENT_ADJUST, '{0}-01-01'.format(year), '{0}-12-31'.format(year)),
    ).fetchone()
    return float(row[0]) if row else 0.0


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------

def _load_rules(conn, tenant_id: int, as_of: date,
                rule_ids: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    sql = (
        'SELECT id, frequency, amount, basis, tenure_bands, proration, max_per_year, '
        'tenure_source, rounding '
        'FROM absence_accrual_rules WHERE tenant_id=? '
        'AND (effective_from IS NULL OR effective_from <= ?) '
        'AND (effective_to IS NULL OR effective_to = \'\' OR effective_to >= ?)'
    )
    params: List[Any] = [tenant_id, as_of.isoformat(), as_of.isoformat()]
    if rule_ids:
        sql += ' AND id IN ({0})'.format(','.join('?' * len(rule_ids)))
        params.extend(int(rule_id) for rule_id in rule_ids)
    rows = conn.execute(sql, params).fetchall()
    return [
        {'id': row[0], 'frequency': row[1], 'amount': float(row[2] or 0),
         'basis': row[3], 'tenure_bands': row[4], 'proration': row[5],
         'max_per_year': float(row[6]) if row[6] is not None else None,
         'tenure_source': row[7] or TENURE_SENIORITY,
         'rounding': row[8] or ROUNDING_NONE}
        for row in rows
    ]


def _load_plans(conn, tenant_id: int, as_of: date,
                plan_ids: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    sql = (
        'SELECT p.id, p.absence_type_id, p.accrual_rule_id, p.ceiling, '
        'p.carryover_limit, p.carryover_expire_month, p.negative_limit, '
        'p.eligibility_scope, t.unit, p.eligibility_profile_id '
        'FROM absence_plans p '
        'JOIN absence_types t ON t.id=p.absence_type_id '
        'AND t.tenant_id=p.tenant_id '
        'WHERE p.tenant_id=? '
        'AND (p.effective_from IS NULL OR p.effective_from <= ?) '
        'AND (p.effective_to IS NULL OR p.effective_to = \'\' OR p.effective_to >= ?)'
    )
    params: List[Any] = [tenant_id, as_of.isoformat(), as_of.isoformat()]
    if plan_ids:
        sql += ' AND p.id IN ({0})'.format(','.join('?' * len(plan_ids)))
        params.extend(int(plan_id) for plan_id in plan_ids)
    rows = conn.execute(sql, params).fetchall()
    return [
        {'id': row[0], 'absence_type_id': row[1], 'accrual_rule_id': row[2],
         'ceiling': float(row[3]) if row[3] is not None else None,
         'carryover_limit': float(row[4]) if row[4] is not None else None,
         'carryover_expire_month': row[5],
         'negative_limit': float(row[6] or 0),
         'eligibility_scope': row[7], 'unit': row[8],
         'eligibility_profile_id': row[9] if len(row) > 9 else None}
        for row in rows
    ]


def _load_employees(conn, tenant_id: int,
                    employee_ids: Optional[List[int]] = None) -> List[Dict[str, Any]]:
    sql = (
        'SELECT id, hire_date, termination_date, org_id, work_start_date '
        'FROM employees WHERE tenant_id=?'
    )
    params: List[Any] = [tenant_id]
    if employee_ids:
        sql += ' AND id IN ({0})'.format(','.join('?' * len(employee_ids)))
        params.extend(int(employee_id) for employee_id in employee_ids)
    rows = conn.execute(sql, params).fetchall()
    result = []
    for row in rows:
        if not row[1]:
            continue
        result.append({
            'id': row[0],
            'hire_date': _as_date(row[1]),
            'termination_date': _as_date(row[2]) if row[2] else None,
            'org_id': row[3],
            'work_start_date': _as_date(row[4]) if row[4] else None,
        })
    return result


def _parse_scope(raw_scope) -> Dict[str, Any]:
    if not raw_scope:
        return {}
    try:
        scope = json.loads(raw_scope) if isinstance(raw_scope, str) else raw_scope
    except (TypeError, ValueError):
        return {}
    return scope if isinstance(scope, dict) else {}


def _in_scope(scope: Dict[str, Any], employee: Dict[str, Any],
              as_of: date) -> bool:
    if not scope:
        return True
    org_ids = scope.get('org_ids')
    if org_ids and employee.get('org_id') not in org_ids:
        return False
    min_service_days = scope.get('min_service_days')
    if min_service_days:
        service_days = (as_of - employee['hire_date']).days
        if service_days < int(min_service_days):
            return False
    return True


# ---------------------------------------------------------------------------
# 1) 应计
# ---------------------------------------------------------------------------

def run_accrual(conn, tenant_id: int, as_of_date=None,
                rule_ids: Optional[List[int]] = None,
                employee_ids: Optional[List[int]] = None,
                plan_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """按 absence_accrual_rule 计算并发放本期额度（幂等，不提交事务）。"""
    as_of = _as_date(as_of_date or date.today())
    rules = _load_rules(conn, tenant_id, as_of, rule_ids)
    plans = _load_plans(conn, tenant_id, as_of, plan_ids)
    employees = _load_employees(conn, tenant_id, employee_ids)

    granted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    #: spec L255 只枚举了 SERVICE_DAYS / ATTENDANCE，未定义计算口径 ⇒ 显式回报
    unsupported: List[Dict[str, Any]] = []

    for rule in rules:
        rule_plans = [p for p in plans if p['accrual_rule_id'] == rule['id']]
        if not rule_plans:
            continue
        period_start, period_end = _period_bounds(rule['frequency'], as_of)
        basis = str(rule['basis'] or BASIS_FIXED).upper()
        if basis in (BASIS_SERVICE_DAYS, BASIS_ATTENDANCE):
            unsupported.append({'rule_id': rule['id'], 'basis': basis})
            skipped.append({'rule_id': rule['id'], 'reason': 'UNSUPPORTED_BASIS',
                            'basis': basis})
            continue

        for plan in rule_plans:
            scope = _parse_scope(plan['eligibility_scope'])
            profile_id = plan.get('eligibility_profile_id')
            profile = None
            profile_missing = False
            if profile_id:
                try:
                    profile = _load_eligibility_profile(
                        conn, tenant_id, int(profile_id))
                except ValueError:
                    profile_missing = True
            for employee in employees:
                if profile_id:
                    if profile_missing:
                        skipped.append({
                            'rule_id': rule['id'], 'plan_id': plan['id'],
                            'employee_id': employee['id'], 'reason': 'OUT_OF_SCOPE',
                            'eligibility_reasons': ['PROFILE_NOT_FOUND']})
                        continue
                    facts = _load_employee_facts(
                        conn, tenant_id, employee['id'], as_of)
                    evaluation = _evaluate_profile(profile, facts, as_of)
                    if not evaluation['eligible']:
                        skipped.append({
                            'rule_id': rule['id'], 'plan_id': plan['id'],
                            'employee_id': employee['id'], 'reason': 'OUT_OF_SCOPE',
                            'eligibility_reasons': evaluation['reasons']})
                        continue
                elif not _in_scope(scope, employee, as_of):
                    skipped.append({'rule_id': rule['id'], 'plan_id': plan['id'],
                                    'employee_id': employee['id'],
                                    'reason': 'OUT_OF_SCOPE'})
                    continue
                hired = employee['hire_date']
                terminated = employee['termination_date']
                if hired > period_end or (terminated and terminated < period_start):
                    skipped.append({'rule_id': rule['id'], 'plan_id': plan['id'],
                                    'employee_id': employee['id'],
                                    'reason': 'NOT_EMPLOYED_IN_PERIOD'})
                    continue

                if basis == BASIS_TENURE_BAND:
                    tenure = _tenure_years(
                        _tenure_anchor(employee, rule['tenure_source']), as_of)
                    base = _band_amount(rule['tenure_bands'], tenure, rule['amount'])
                else:
                    base = rule['amount']

                ratio = _proration_ratio(rule['proration'], period_start,
                                         period_end, hired, terminated)
                # 取整在折算后、封顶裁剪前：封顶仍是硬上限（min 不会被取整抬高）
                amount = _apply_rounding(round(base * ratio, 4), rule['rounding'])
                if amount <= _EPSILON:
                    skipped.append({'rule_id': rule['id'], 'plan_id': plan['id'],
                                    'employee_id': employee['id'],
                                    'reason': 'ZERO_AMOUNT'})
                    continue

                if rule['max_per_year'] is not None:
                    already = _granted_in_year(conn, tenant_id, employee['id'],
                                               plan['id'], period_start.year)
                    headroom = max(0.0, rule['max_per_year'] - already)
                    amount = round(min(amount, headroom), 4)
                    if amount <= _EPSILON:
                        skipped.append({'rule_id': rule['id'], 'plan_id': plan['id'],
                                        'employee_id': employee['id'],
                                        'reason': 'YEARLY_CAP_REACHED'})
                        continue

                if plan['ceiling'] is not None:
                    balance = read_balance(conn, tenant_id, employee['id'],
                                           plan['id'])
                    headroom = max(0.0, plan['ceiling'] - balance)
                    amount = round(min(amount, headroom), 4)
                    if amount <= _EPSILON:
                        skipped.append({'rule_id': rule['id'], 'plan_id': plan['id'],
                                        'employee_id': employee['id'],
                                        'reason': 'BALANCE_CEILING_REACHED'})
                        continue

                marker = _marker(REMARK_ACCRUAL, rule['id'], plan['id'],
                                 period_start.isoformat())
                existed = conn.execute(
                    'SELECT 1 FROM absence_ledgers WHERE tenant_id=? '
                    'AND employee_id=? AND plan_id=? AND source_type=? '
                    'AND event_type=? AND remark=? LIMIT 1',
                    (tenant_id, employee['id'], plan['id'], ACCRUAL_SOURCE,
                     EVENT_GRANT, marker),
                ).fetchone()
                if existed:
                    skipped.append({'rule_id': rule['id'], 'plan_id': plan['id'],
                                    'employee_id': employee['id'],
                                    'reason': 'ALREADY_GRANTED'})
                    continue

                # 本期发放不设硬到期：余额由「年度结转 + carryover_expire_month」
                # 统一处理（否则同笔额度会被结转与到期作业重复扣减）。
                result = grant_accrual(
                    conn, tenant_id, employee['id'], plan['id'], amount,
                    effective_date=period_start.isoformat(),
                    expire_date=None,
                    remark=marker,
                    unit=plan['unit'],
                )
                granted.append({
                    'rule_id': rule['id'], 'plan_id': plan['id'],
                    'employee_id': employee['id'], 'quantity': amount,
                    'period_start': period_start.isoformat(),
                    'period_end': period_end.isoformat(),
                    'ledger_id': result['ledger_id'],
                })

    return {
        'as_of': as_of.isoformat(),
        'rule_count': len(rules),
        'plan_count': len(plans),
        'granted_count': len(granted),
        'skipped_count': len(skipped),
        'granted': granted,
        'skipped': skipped,
        'unsupported': unsupported,
    }


# ---------------------------------------------------------------------------
# 2) 结转（上一年 → 本年，超过 carryover_limit 的部分到期）
# ---------------------------------------------------------------------------

def apply_carryover(conn, tenant_id: int, year: Optional[int] = None,
                    plan_ids: Optional[List[int]] = None,
                    employee_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """年度结转：上年余额整笔 EXPIRE → 按 carryover_limit 重新 GRANT（幂等）。"""
    target_year = int(year or date.today().year)
    year_start = date(target_year, 1, 1)
    prev_end = year_start - timedelta(days=1)
    plans = [
        p for p in _load_plans(conn, tenant_id, year_start, plan_ids)
        if p['carryover_limit'] is not None or p['carryover_expire_month']
    ]
    carried: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for plan in plans:
        sql = (
            "SELECT DISTINCT employee_id FROM absence_ledgers "
            "WHERE tenant_id=? AND plan_id=?"
        )
        params: List[Any] = [tenant_id, plan['id']]
        if employee_ids:
            sql += ' AND employee_id IN ({0})'.format(','.join('?' * len(employee_ids)))
            params.extend(int(employee_id) for employee_id in employee_ids)
        employees = [row[0] for row in conn.execute(sql, params).fetchall()]

        for employee_id in employees:
            marker = _marker(REMARK_CARRYOVER, plan['id'], employee_id,
                             target_year)
            expire_marker = _marker(REMARK_CARRYOVER_EXPIRE, plan['id'],
                                    employee_id, target_year)
            # 幂等：授予行或到期行任一存在即视为已结转（否则重跑会再扣一次上年余额）。
            # H11 起按批到期，批号落在 batch_id 列，remark 不再拼接批号后缀。
            existed = conn.execute(
                'SELECT 1 FROM absence_ledgers WHERE tenant_id=? '
                'AND employee_id=? AND plan_id=? AND source_type=? '
                'AND event_type IN (?, ?) '
                'AND (remark=? OR remark=?) LIMIT 1',
                (tenant_id, employee_id, plan['id'], ACCRUAL_SOURCE,
                 EVENT_GRANT, EVENT_EXPIRE, marker, expire_marker),
            ).fetchone()
            if existed:
                skipped.append({'plan_id': plan['id'], 'employee_id': employee_id,
                                'reason': 'ALREADY_CARRIED'})
                continue

            prev_balance = _balance_as_of(conn, tenant_id, employee_id,
                                          plan['id'], prev_end)
            if prev_balance <= _EPSILON:
                skipped.append({'plan_id': plan['id'], 'employee_id': employee_id,
                                'reason': 'NO_POSITIVE_BALANCE'})
                continue

            # 先按批到期（H11）：上年各批剩余逐批 EXPIRE，批次到期日互不干扰；
            # 无批号的池化余额（历史手工调整）仍整笔 EXPIRE 记 batch_id=0。
            expired_total = 0.0
            for batch_id, remaining in open_batches(
                    conn, tenant_id, employee_id, plan['id'], prev_end):
                append_event(
                    conn, tenant_id, employee_id, plan['id'], EVENT_EXPIRE,
                    remaining, source_type=ACCRUAL_SOURCE,
                    remark=expire_marker,
                    effective_date=year_start.isoformat(),
                    unit=plan['unit'],
                    batch_id=batch_id,
                )
                expired_total = round(expired_total + remaining, 4)
            pooled = round(prev_balance - expired_total, 4)
            if pooled > _EPSILON:
                append_event(
                    conn, tenant_id, employee_id, plan['id'], EVENT_EXPIRE,
                    pooled, source_type=ACCRUAL_SOURCE,
                    remark=expire_marker,
                    effective_date=year_start.isoformat(),
                    unit=plan['unit'],
                )
            limit = plan['carryover_limit']
            quantity = prev_balance if limit is None else min(prev_balance, limit)
            quantity = round(quantity, 4)
            if quantity <= _EPSILON:
                skipped.append({'plan_id': plan['id'], 'employee_id': employee_id,
                                'reason': 'CARRYOVER_LIMIT_ZERO'})
                continue

            expire_date = None
            if plan['carryover_expire_month']:
                expire_date = _month_end(date(
                    target_year, int(plan['carryover_expire_month']), 1)).isoformat()
            result = grant_accrual(
                conn, tenant_id, employee_id, plan['id'], quantity,
                effective_date=year_start.isoformat(),
                expire_date=expire_date,
                remark=marker,
                unit=plan['unit'],
            )
            carried.append({'plan_id': plan['id'], 'employee_id': employee_id,
                            'quantity': quantity, 'ledger_id': result['ledger_id']})

    return {
        'year': target_year,
        'carried_count': len(carried),
        'skipped_count': len(skipped),
        'carried': carried,
        'skipped': skipped,
    }


# ---------------------------------------------------------------------------
# 3) 到期（expire_date <= as_of 的授予量追加 EXPIRE）
# ---------------------------------------------------------------------------

def expire_ledger(conn, tenant_id: int, as_of_date=None,
                  plan_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    """到期作业：对已过 expire_date 的**批次剩余**逐批追加 EXPIRE（幂等）。

    口径（H11）：批次 = GRANT 行（batch_id = 自身 id）；批次剩余 = 授予量 − 该批已核销
    （USE/EXPIRE/ENCASH/REVERSE）。到期只核销该批自己的剩余，不跨批挪用。
    """
    as_of = _as_date(as_of_date or date.today())
    sql = (
        'SELECT g.id, g.employee_id, g.plan_id, g.unit, '
        'g.quantity - COALESCE(('
        '  SELECT SUM(l.quantity) FROM absence_ledgers l WHERE l.batch_id=g.id '
        "  AND l.event_type IN ('USE','EXPIRE','ENCASH','REVERSE')), 0) AS remaining "
        "FROM absence_ledgers g WHERE g.tenant_id=? AND g.event_type='GRANT' "
        'AND g.source_type=? AND g.expire_date IS NOT NULL AND g.expire_date <= ? '
        'AND g.batch_id=g.id {plan_filter} ORDER BY g.expire_date, g.id'
    )
    params: List[Any] = [tenant_id, ACCRUAL_SOURCE, as_of.isoformat()]
    if plan_ids:
        sql = sql.format(plan_filter='AND g.plan_id IN ({0})'.format(
            ','.join('?' * len(plan_ids))))
        params.extend(int(plan_id) for plan_id in plan_ids)
    else:
        sql = sql.format(plan_filter='')

    expired = []
    for batch_id, employee_id, plan_id, unit, remaining in conn.execute(
            sql, params).fetchall():
        remaining = round(float(remaining or 0), 4)
        if remaining <= _EPSILON:
            continue
        balance = read_balance(conn, tenant_id, employee_id, plan_id)
        quantity = round(min(remaining, max(0.0, balance)), 4)
        if quantity <= _EPSILON:
            continue
        result = append_event(
            conn, tenant_id, employee_id, plan_id, EVENT_EXPIRE, quantity,
            source_type=ACCRUAL_SOURCE,
            remark=_marker(REMARK_EXPIRE, plan_id, employee_id,
                           as_of.isoformat()),
            effective_date=as_of.isoformat(),
            unit=unit,
            batch_id=batch_id,
        )
        expired.append({'employee_id': employee_id, 'plan_id': plan_id,
                        'batch_id': batch_id, 'quantity': quantity,
                        'ledger_id': result['ledger_id']})

    return {'as_of': as_of.isoformat(), 'expired_count': len(expired),
            'expired': expired}


# 供测试与调用方按需引用（避免私有常量散落）
__all__ = [
    'run_accrual', 'apply_carryover', 'expire_ledger',
    'ACCRUAL_SOURCE', 'FREQ_MONTHLY', 'FREQ_SEMI_MONTHLY', 'FREQ_BIWEEKLY',
    'FREQ_PAYROLL_PERIOD', 'FREQ_YEARLY',
]