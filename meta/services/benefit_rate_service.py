# -*- coding: utf-8 -*-
"""HCM 福利费率 / 保额计算服务（B5-T5，福利域）。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md §C5 / §C6 / §3.3
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md（T5 = 金额 + 保额 + 取整）

职责:
  · round_amount：取整单点（NONE / HALF_UP / FLOOR / CEIL，禁用内置 round）
  · compute_coverage：保额口径（FLAT / MULTIPLE_OF_SALARY / MANUAL）+ min/max 夹取
  · compute_amount：金额口径（FLAT / PERCENT_OF_SALARY / COMPOSITE / MANUAL）
    + 雇主份额拆分（先取整总额再拆分，保证 EE + ER == 总额）
  · calculate：费率 / 保额区间取唯一行 + 组薪资口径 + 薪资档案基数 → 计算快照

约定:
  · ``percent_rate`` 是小数口径（0.015000 = 1.5%）；``employer_share_percent`` 是百分数（0–100）。
  · 本服务只读不写；不做部分期折算（A12），不落任何金额行（快照冻结由 T6 参保服务负责）。
  · ``pay_basis``：BASE_SALARY 用薪资档案基数；FIXED_AMOUNT 基数不参与比例计算；
    CUSTOM 在 P0 不支持（R2）。
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import (Decimal,
                     ROUND_CEILING as _DEC_CEILING,
                     ROUND_FLOOR as _DEC_FLOOR,
                     ROUND_HALF_UP as _DEC_HALF_UP)
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.guard_support import as_decimal_or_raise
from meta.services import benefit_plan_service as plan_service

CODE_RATE_NOT_FOUND = 'BENEFIT_RATE_NOT_FOUND'
CODE_RATE_AMBIGUOUS = 'BENEFIT_RATE_AMBIGUOUS'
CODE_COVERAGE_NOT_FOUND = 'BENEFIT_COVERAGE_RULE_NOT_FOUND'
CODE_COVERAGE_AMBIGUOUS = 'BENEFIT_COVERAGE_RULE_AMBIGUOUS'
CODE_RATE_MANUAL_REQUIRED = 'BENEFIT_RATE_MANUAL_AMOUNT_REQUIRED'
CODE_ROUNDING_INVALID = 'BENEFIT_ROUNDING_INVALID'
CODE_INVALID = 'BENEFIT_STATE_INVALID'

CALC_FLAT = 'FLAT'
CALC_PERCENT = 'PERCENT_OF_SALARY'
CALC_COMPOSITE = 'COMPOSITE'
CALC_MANUAL = 'MANUAL'
CALC_METHODS = (CALC_FLAT, CALC_PERCENT, CALC_COMPOSITE, CALC_MANUAL)

COVERAGE_FLAT = 'FLAT'
COVERAGE_MULTIPLE = 'MULTIPLE_OF_SALARY'
COVERAGE_MANUAL = 'MANUAL'

PAY_BASIS_BASE_SALARY = 'BASE_SALARY'
PAY_BASIS_FIXED = 'FIXED_AMOUNT'
PAY_BASIS_CUSTOM = 'CUSTOM'

ROUND_NONE = 'NONE'
ROUND_HALF_UP = 'HALF_UP'
ROUND_FLOOR = 'FLOOR'
ROUND_CEIL = 'CEIL'
ROUNDING_MODES = (ROUND_NONE, ROUND_HALF_UP, ROUND_FLOOR, ROUND_CEIL)

_ROUNDING_MAP = {
    ROUND_HALF_UP: _DEC_HALF_UP,
    ROUND_FLOOR: _DEC_FLOOR,
    ROUND_CEIL: _DEC_CEILING,
}

DEFAULT_UNIT = Decimal('0.01')
_OPEN_END = '9999-12-31'
ACTIVE = 'active'


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _decimal(value: Any, label: str = '数值') -> Optional[Decimal]:
    """数值归一；空值返回 None，非法值抛 BENEFIT_STATE_INVALID。"""
    if value in (None, ''):
        return None
    return as_decimal_or_raise(
        value,
        message='%s: %s 不是合法数值（%s）' % (CODE_INVALID, label, value))


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()


def _rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


# ----------------------------------------------------------------------
# 取整单点
# ----------------------------------------------------------------------
def round_amount(value: Any, mode: Any = ROUND_HALF_UP,
                 unit: Any = DEFAULT_UNIT) -> Decimal:
    """按 rounding_mode + rounding_unit 取整；全平台福利金额只经此函数。"""
    amount = _decimal(value, '金额')
    if amount is None:
        raise ValueError('%s: 取整金额为空' % CODE_ROUNDING_INVALID)
    mode = str(mode or ROUND_HALF_UP).upper()
    if mode not in ROUNDING_MODES:
        raise ValueError('%s: 未知取整模式 %s' % (CODE_ROUNDING_INVALID, mode))
    unit_value = _decimal(unit, '取整单位') if unit not in (None, '') else DEFAULT_UNIT
    if unit_value is None or unit_value <= 0:
        raise ValueError('%s: 取整单位必须为正数（%s）' % (CODE_ROUNDING_INVALID, unit))

    if mode == ROUND_NONE:
        return amount
    # 单位按「倍数」理解（0.01 / 1 / 5 元），先换算到单位计数再取整
    steps = (amount / unit_value).quantize(Decimal('1'), rounding=_ROUNDING_MAP[mode])
    return steps * unit_value


def _clamp(amount: Decimal, minimum: Any, maximum: Any) -> Decimal:
    lower = _decimal(minimum)
    upper = _decimal(maximum)
    if lower is not None and amount < lower:
        amount = lower
    if upper is not None and amount > upper:
        amount = upper
    return amount


# ----------------------------------------------------------------------
# 保额
# ----------------------------------------------------------------------
def compute_coverage(coverage_rule: Mapping[str, Any], base_amount: Any,
                     pay_basis: Any = PAY_BASIS_BASE_SALARY, *,
                     manual_amount: Any = None) -> Decimal:
    """按 coverage_basis 算保额，min/max 夹取后取整（C6）。"""
    rule = coverage_rule or {}
    basis = str(rule.get('coverage_basis') or COVERAGE_FLAT).upper()
    base = _decimal(base_amount, '薪资基数')

    if basis == COVERAGE_FLAT:
        amount = _decimal(rule.get('flat_amount'), '保额固定值')
    elif basis == COVERAGE_MULTIPLE:
        multiple = _decimal(rule.get('salary_multiple'), '保额倍数')
        if base is None or multiple is None:
            raise ValueError('%s: MULTIPLE_OF_SALARY 需要薪资基数与 salary_multiple'
                             % CODE_INVALID)
        amount = base * multiple
    elif basis == COVERAGE_MANUAL:
        amount = _decimal(manual_amount, '手工保额')
    else:
        raise ValueError('%s: 未知 coverage_basis %s' % (CODE_INVALID, basis))

    if amount is None:
        raise ValueError('%s: 保额缺少计算结果（%s）' % (CODE_INVALID, basis))

    amount = _clamp(amount, rule.get('min_amount'), rule.get('max_amount'))
    return round_amount(amount, rule.get('rounding_mode'), rule.get('rounding_unit'))


# ----------------------------------------------------------------------
# 金额 + 雇主份额拆分
# ----------------------------------------------------------------------
def _rate_total(rate: Mapping[str, Any], base: Optional[Decimal], *,
                manual_amount: Any = None) -> Decimal:
    method = str(rate.get('calc_method') or CALC_FLAT).upper()
    if method == CALC_FLAT:
        total = _decimal(rate.get('flat_amount'), '费率固定额')
    elif method == CALC_PERCENT:
        percent = _decimal(rate.get('percent_rate'), '费率百分比')
        if base is None or percent is None:
            raise ValueError('%s: PERCENT_OF_SALARY 需要薪资基数与 percent_rate'
                             % CODE_INVALID)
        total = base * percent
    elif method == CALC_COMPOSITE:
        flat = _decimal(rate.get('flat_amount'), '费率固定额')
        percent = _decimal(rate.get('percent_rate'), '费率百分比')
        if flat is None and percent is None:
            raise ValueError('%s: COMPOSITE 需要 flat_amount 或 percent_rate' % CODE_INVALID)
        total = Decimal('0')
        if flat is not None:
            total += flat
        if percent is not None:
            if base is None:
                raise ValueError('%s: COMPOSITE 的 percent_rate 需要薪资基数' % CODE_INVALID)
            total += base * percent
    elif method == CALC_MANUAL:
        total = _decimal(manual_amount, '手工金额')
        if total is None:
            raise ValueError('%s: MANUAL 费率必须由调用方传金额' % CODE_RATE_MANUAL_REQUIRED)
    else:
        raise ValueError('%s: 未知 calc_method %s' % (CODE_INVALID, method))
    if total is None:
        raise ValueError('%s: 金额缺少计算结果（%s）' % (CODE_INVALID, method))
    return total


def compute_amount(rate: Mapping[str, Any], coverage: Any, base_amount: Any,
                   pay_basis: Any = PAY_BASIS_BASE_SALARY, *,
                   manual_amount: Any = None) -> Dict[str, Any]:
    """算总额并按雇主份额拆分：先夹取 / 取整总额，再拆 ER，EE = 总额 − ER。"""
    rule = rate or {}
    method = str(rule.get('calc_method') or CALC_FLAT).upper()
    basis = str(pay_basis or PAY_BASIS_BASE_SALARY).upper()
    base = _decimal(base_amount, '薪资基数')

    if basis == PAY_BASIS_CUSTOM:
        raise ValueError('%s: pay_basis=CUSTOM 在 P0 不支持（R2）' % CODE_INVALID)
    if basis == PAY_BASIS_FIXED and method in (CALC_PERCENT,):
        raise ValueError('%s: pay_basis=FIXED_AMOUNT 不能配 PERCENT_OF_SALARY'
                         % CODE_INVALID)

    total = _rate_total(rule, base, manual_amount=manual_amount)
    total = _clamp(total, rule.get('min_amount'), rule.get('max_amount'))
    total = round_amount(total, rule.get('rounding_mode'), rule.get('rounding_unit'))

    share = _decimal(rule.get('employer_share_percent')) or Decimal('0')
    if share < 0 or share > 100:
        raise ValueError('%s: employer_share_percent 必须在 0–100（%s）'
                         % (CODE_INVALID, share))
    employer = round_amount(total * share / Decimal('100'),
                            rule.get('rounding_mode'), rule.get('rounding_unit'))
    employee = total - employer

    return {
        'calc_method': method,
        'pay_basis': basis,
        'base_amount': base,
        'coverage_amount': _decimal(coverage, '保额'),
        'total_amount': total,
        'employee_amount': employee,
        'employer_amount': employer,
        'employer_share_percent': share,
        'rounding_mode': str(rule.get('rounding_mode') or ROUND_HALF_UP).upper(),
        'rounding_unit': _decimal(rule.get('rounding_unit')) or DEFAULT_UNIT,
        'currency_id': rule.get('currency_id'),
    }


# ----------------------------------------------------------------------
# IO：区间取唯一行
# ----------------------------------------------------------------------
def _effective_rows(conn, tenant_id: int, table: str, day: date,
                    plan_id: Any, option_id: Any) -> List[Dict[str, Any]]:
    return _rows(
        conn,
        'SELECT * FROM %s WHERE tenant_id = ? AND plan_id = ? '
        'AND (option_id = ? OR option_id IS NULL) AND status = ? '
        'AND effective_from <= ? '
        "AND COALESCE(NULLIF(effective_to, ''), '%s') >= ? ORDER BY id"
        % (table, _OPEN_END),
        (tenant_id, plan_id, option_id, ACTIVE, day.isoformat(), day.isoformat()))


def _pick_row(rows: Sequence[Mapping[str, Any]], option_id: Any, *,
              not_found_code: str, ambiguous_code: str, label: str) -> Mapping[str, Any]:
    """选项级行优先；无选项级行时回退计划级行；同类多行即歧义。"""
    specific = [row for row in rows if row.get('option_id') == option_id] \
        if option_id not in (None, '') else []
    candidates = specific or list(rows)
    if not candidates:
        raise ValueError('%s: %s 无覆盖该日期的生效配置' % (not_found_code, label))
    if len(candidates) > 1:
        raise ValueError('%s: %s 命中 %d 条生效配置（%s）'
                         % (ambiguous_code, label, len(candidates),
                            ','.join(str(row['id']) for row in candidates)))
    return candidates[0]


def _resolve_base_amount(conn, tenant_id: int, employment_id: Any, day: date,
                         pay_basis: str, requires_base: bool) -> Dict[str, Any]:
    """解析薪资档案；仅当计算口径需要基数时，缺失档案才报错。"""
    try:
        profile = plan_service.resolve_payroll_profile(conn, tenant_id,
                                                      employment_id, day)
    except ValueError as exc:
        if plan_service.CODE_PROFILE_MISSING in str(exc) and not requires_base:
            return {'base_amount': None, 'currency_id': None, 'payroll_profile_id': None}
        raise

    base = _decimal(profile.get('base_amount'), '薪资基数')
    if pay_basis == PAY_BASIS_BASE_SALARY and requires_base and base is None:
        raise ValueError('%s: 薪资档案 %s 未配置 base_amount'
                         % (CODE_INVALID, profile.get('id')))
    if pay_basis == PAY_BASIS_CUSTOM:
        raise ValueError('%s: pay_basis=%s 在 P0 不支持（R2）' % (CODE_INVALID, pay_basis))
    return {
        'base_amount': base,
        'currency_id': profile.get('currency_id'),
        'payroll_profile_id': profile.get('id'),
    }


def calculate(conn, tenant_id: int, plan_id: Any, option_id: Any,
              employee_id: Any, employment_id: Any, as_of: Any, *,
              manual_amount: Any = None,
              manual_coverage: Any = None) -> Dict[str, Any]:
    """按组薪资口径 + 费率 / 保额区间算一次金额，返回可冻结快照。"""
    day = _as_date(as_of) or date.today()
    group = plan_service.resolve_group(conn, tenant_id, employee_id,
                                       employment_id, day)
    pay_basis = str(group.get('pay_basis') or PAY_BASIS_BASE_SALARY).upper()

    rate = _pick_row(_effective_rows(conn, tenant_id, 'benefit_rates', day,
                                     plan_id, option_id),
                     option_id,
                     not_found_code=CODE_RATE_NOT_FOUND,
                     ambiguous_code=CODE_RATE_AMBIGUOUS,
                     label='计划 %s / 选项 %s 的费率' % (plan_id, option_id))
    coverage_rule = _pick_row(
        _effective_rows(conn, tenant_id, 'benefit_coverage_rules', day,
                        plan_id, option_id),
        option_id,
        not_found_code=CODE_COVERAGE_NOT_FOUND,
        ambiguous_code=CODE_COVERAGE_AMBIGUOUS,
        label='计划 %s / 选项 %s 的保额规则' % (plan_id, option_id))

    method = str(rate.get('calc_method') or CALC_FLAT).upper()
    coverage_basis = str(coverage_rule.get('coverage_basis') or COVERAGE_FLAT).upper()
    requires_base = (
        coverage_basis == COVERAGE_MULTIPLE
        or method == CALC_PERCENT
        or (method == CALC_COMPOSITE and rate.get('percent_rate') is not None)
    )
    resolved = _resolve_base_amount(conn, tenant_id, employment_id, day,
                                   pay_basis, requires_base)
    base = resolved['base_amount']
    coverage = compute_coverage(coverage_rule, base, pay_basis,
                               manual_amount=manual_coverage)
    amounts = compute_amount(rate, coverage, base, pay_basis,
                            manual_amount=manual_amount)

    return {
        'plan_id': plan_id,
        'option_id': option_id,
        'employee_id': employee_id,
        'employment_id': employment_id,
        'group_id': group['id'],
        'as_of': day.isoformat(),
        'pay_basis': pay_basis,
        'base_amount': amounts['base_amount'],
        'rate_id': rate.get('id'),
        'coverage_rule_id': coverage_rule.get('id'),
        'coverage_amount': amounts['coverage_amount'],
        'calc_method': amounts['calc_method'],
        'total_amount': amounts['total_amount'],
        'employee_amount': amounts['employee_amount'],
        'employer_amount': amounts['employer_amount'],
        'employer_share_percent': amounts['employer_share_percent'],
        'rounding_mode': amounts['rounding_mode'],
        'rounding_unit': amounts['rounding_unit'],
        'currency_id': resolved['currency_id'],
        'payroll_profile_id': resolved['payroll_profile_id'],
        'snapshot': {
            'pay_basis': pay_basis,
            'base_amount': str(amounts['base_amount'] or 0),
            'rate_method': amounts['calc_method'],
            'rate_value': {
                'flat_amount': rate.get('flat_amount'),
                'percent_rate': rate.get('percent_rate'),
                'employer_share_percent': amounts['employer_share_percent'],
            },
            'coverage_basis': coverage_rule.get('coverage_basis'),
            'coverage_multiple': coverage_rule.get('salary_multiple'),
            'coverage_amount': str(amounts['coverage_amount'] or 0),
            'rounding': {
                'mode': amounts['rounding_mode'],
                'unit': str(amounts['rounding_unit']),
            },
            'amounts': {
                'total': str(amounts['total_amount']),
                'employee': str(amounts['employee_amount']),
                'employer': str(amounts['employer_amount']),
            },
        },
    }


__all__ = [
    'CALC_COMPOSITE', 'CALC_FLAT', 'CALC_MANUAL', 'CALC_PERCENT',
    'CODE_COVERAGE_AMBIGUOUS', 'CODE_COVERAGE_NOT_FOUND', 'CODE_INVALID',
    'CODE_RATE_AMBIGUOUS', 'CODE_RATE_MANUAL_REQUIRED', 'CODE_RATE_NOT_FOUND',
    'CODE_ROUNDING_INVALID', 'ROUND_CEIL', 'ROUND_FLOOR', 'ROUND_HALF_UP',
    'ROUND_NONE', 'calculate', 'compute_amount', 'compute_coverage',
    'round_amount',
]