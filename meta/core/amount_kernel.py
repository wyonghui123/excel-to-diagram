# -*- coding: utf-8 -*-
"""金额内核（AmountKernel）—— 行金额与抬头汇总的唯一算术实现。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md
      CAP-01 / §12.1 / §12.3

SSOT 边界：
  · 纯计算：不读 DB、不写 trace、不抛服务层错误；入参非法 → `AmountError`。
  · 舍入唯一实现 = `meta.core.rounding`（精度 = currencies.decimal_places，
    方向 = 字典 rounding_mode / tax_code.rounding），本模块不新增舍入算法。
  · `AmountError` 继承 `ValueError`，**不**继承
    `core.exceptions.ValidationFailedError` —— 后者携带 code/status_code，
    属服务 / API 层语义，core 纯函数不得反向依赖。
  · 返回键固定：line_amount / discount_amount / net_amount / tax_amount /
    gross_amount（全部 Decimal）。调用方不得改名（需要别名时在适配层补）。

口径（与存量逐位一致，由 golden 锁定）：
  不含税（exclusive，默认）：
      line     = R(qty × price × sign)
      discount = R(line × discount_pct / 100)
      net      = R(line − discount + net_adjustment)
      tax      = R_tax(net × tax_rate / 100)
      gross    = net + tax
  含税（inclusive，价税合计倒算，沿用 CI / SO 路径 B）：
      line     = R(qty × price × sign)
      base     = line − discount（历史含税路径不叠加 net_adjustment）
      net      = R(base / (1 + tax_rate / 100))
      tax      = R(base − net)
      gross    = base
"""
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.core.bo_error import BoDomainError
from meta.core.guard_support import as_decimal_or_raise
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    MAX_AMOUNT_DECIMALS,
    is_valid_rounding_mode,
    normalize_decimals,
    resolve_rounding_mode,
    round_amount,
)

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')

#: 含税口径入参别名（统一走倒算分支）
_INCLUSIVE_ALIASES = frozenset({'inclusive', 'included', 'include', 'tax_inclusive'})


class AmountError(BoDomainError, ValueError):
    """金额入参非法或口径不可成立。"""

    def __init__(self, message: str, *, rule: str = 'AMOUNT_INVALID',
                 details: Optional[Dict[str, Any]] = None,
                 code: Optional[str] = None,
                 field_name: Optional[str] = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _decimal(value: Any, field: str = '') -> Decimal:
    """入参转 Decimal；None / '' 视为 0（存量容错口径），非法字符串报错。"""
    if value is None or value == '':
        return _ZERO
    return as_decimal_or_raise(
        value, error_cls=AmountError, message='无法解析为数值: %r' % (value,),
        rule='AMOUNT_NOT_NUMERIC', details={'field': field})


def _checked_decimals(value: Any) -> int:
    """精度入参校验：必须是 0~MAX_AMOUNT_DECIMALS 的整数。"""
    if value in (None, ''):
        return DEFAULT_AMOUNT_DECIMALS
    decimals = as_decimal_or_raise(
        value, error_cls=AmountError, message='精度入参非法: %r' % (value,),
        rule='AMOUNT_DECIMALS_INVALID', details={'decimals': value})
    if not decimals.is_finite():
        raise AmountError(
            '精度入参非法: %r' % (value,),
            rule='AMOUNT_DECIMALS_INVALID', details={'decimals': value})
    number = int(decimals)
    if number < 0 or number > MAX_AMOUNT_DECIMALS:
        raise AmountError(
            '精度越界（0~%d）: %r' % (MAX_AMOUNT_DECIMALS, value),
            rule='AMOUNT_DECIMALS_INVALID', details={'decimals': value})
    return normalize_decimals(number)


def _checked_rounding(value: Any, field: str = 'rounding') -> str:
    """舍入方向校验：复用 rounding.is_valid_rounding_mode 的取值域。"""
    if not is_valid_rounding_mode(value):
        raise AmountError(
            '舍入方式非法: %r（允许 none/round/ceil/floor）' % (value,),
            rule='AMOUNT_ROUNDING_INVALID', details={'field': field, 'value': value})
    return str(value).strip().lower()


def compute_line(qty: Any, price: Any, *, discount_pct: Any = 0,
                 tax_rate: Any = 0, tax_mode: Any = 'exclusive',
                 decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                 rounding: Any = 'round', tax_rounding: Any = None,
                 sign: Any = 1, net_adjustment: Any = 0) -> Dict[str, Decimal]:
    """行金额计算。

    Args:
        qty: 数量（正数，符号由 `sign` 统一控制）
        price: 单价
        discount_pct: 行折扣百分比（0~100；存量调用恒为 0）
        tax_rate: 税率百分比（13 表示 13%）；None 表示不计税
        tax_mode: 'exclusive'（默认，价外税）| 'inclusive'（价内税倒算）
        decimals: 精度（币种 decimal_places）
        rounding: 通用舍入方向（none/round/ceil/floor）
        tax_rounding: 税额舍入方向（税码 tax_code.rounding）；缺省跟随 rounding
        sign: 金额符号（1 / -1；退货、红字用 -1）
        net_adjustment: 抬头折扣 / 附加费分摊到本行的绝对额

    Returns:
        {'line_amount', 'discount_amount', 'net_amount', 'tax_amount',
         'gross_amount'} —— 全部 Decimal。
    """
    decimals_value = _checked_decimals(decimals)
    rounding_value = _checked_rounding(rounding)
    if tax_rounding in (None, ''):
        tax_mode_value = rounding_value
    else:
        tax_mode_value = _checked_rounding(tax_rounding, field='tax_rounding')

    line_amount = round_amount(
        _decimal(qty, 'qty') * _decimal(price, 'price') * _decimal(sign, 'sign'),
        decimals_value, rounding_value)
    discount_amount = round_amount(
        line_amount * _decimal(discount_pct, 'discount_pct') / _HUNDRED,
        decimals_value, rounding_value)
    base = line_amount - discount_amount

    inclusive = str(tax_mode or '').strip().lower() in _INCLUSIVE_ALIASES
    if inclusive:
        if tax_rate is None:
            raise AmountError(
                '含税倒算必须提供税率', rule='AMOUNT_TAX_RATE_REQUIRED',
                details={'tax_mode': tax_mode})
        divisor = Decimal('1') + _decimal(tax_rate, 'tax_rate') / _HUNDRED
        if divisor == 0:
            raise AmountError(
                '含税倒算税率非法（1 + rate/100 = 0）',
                rule='AMOUNT_TAX_RATE_INVALID', details={'tax_rate': tax_rate})
        net_amount = round_amount(base / divisor, decimals_value, rounding_value)
        return {
            'line_amount': line_amount,
            'discount_amount': discount_amount,
            'net_amount': net_amount,
            'tax_amount': round_amount(base - net_amount, decimals_value,
                                       rounding_value),
            'gross_amount': base,
        }

    net_amount = round_amount(
        base + _decimal(net_adjustment, 'net_adjustment'),
        decimals_value, rounding_value)
    tax_amount = _ZERO
    if tax_rate is not None:
        tax_amount = round_amount(
            net_amount * _decimal(tax_rate, 'tax_rate') / _HUNDRED,
            decimals_value, tax_mode_value)
    return {
        'line_amount': line_amount,
        'discount_amount': discount_amount,
        'net_amount': net_amount,
        'tax_amount': tax_amount,
        'gross_amount': net_amount + tax_amount,
    }


def rollup(lines: Iterable[Dict[str, Any]], *,
           decimals: Any = DEFAULT_AMOUNT_DECIMALS,
           rounding: Any = 'round') -> Dict[str, Any]:
    """抬头汇总：Σ 行三项（空行跳过、缺值按 0）。

    Returns:
        {'net_amount', 'tax_amount', 'gross_amount', 'line_count'}
    """
    decimals_value = _checked_decimals(decimals)
    rounding_value = _checked_rounding(rounding)
    net = tax = gross = _ZERO
    count = 0
    for item in lines or []:
        if not isinstance(item, dict):
            raise AmountError(
                '汇总行必须是 dict: %r' % (type(item).__name__,),
                rule='AMOUNT_ROLLUP_INVALID')
        net += _decimal(item.get('net_amount'), 'net_amount')
        tax += _decimal(item.get('tax_amount'), 'tax_amount')
        gross += _decimal(item.get('gross_amount'), 'gross_amount')
        count += 1
    return {
        'net_amount': round_amount(net, decimals_value, rounding_value),
        'tax_amount': round_amount(tax, decimals_value, rounding_value),
        'gross_amount': round_amount(gross, decimals_value, rounding_value),
        'line_count': count,
    }


def allocate(total: Any, weights: Sequence[Any], *,
             decimals: Any = DEFAULT_AMOUNT_DECIMALS,
             rounding: Any = 'none') -> List[Decimal]:
    """按权重把 total 精确划分为 N 份（最大余数法，Σ 分配值 == 总额）。

    分摊 / 拆分的唯一算法实现（原 `allocation_service.plan` 下沉到内核）：
    权重内部先放大成整数，逐行取整除商，余数按「余数降序 + 序号升序」
    补足，保证尾差确定且可复现；负总额（红字 / 冲销）同样守恒。

    Args:
        total: 待分配总额（支持 str / int / float / Decimal）。
        weights: 每行权重（必须 > 0；支持小数）。
        decimals: 分配精度（0~MAX_AMOUNT_DECIMALS）。
        rounding: 总额截断方向（none / round / ceil / floor）。

    Returns:
        与 weights 等长的 Decimal 列表。

    Raises:
        AmountError: 权重为空 / 非正 / 非数值、精度或舍入方式非法。
    """
    scale = _checked_decimals(decimals)
    rounding_value = _checked_rounding(rounding)
    weight_values = list(weights or [])
    if not weight_values:
        raise AmountError('权重不能为空', rule='AMOUNT_WEIGHT_EMPTY')
    weight_decimals = [_decimal(item, 'weight') for item in weight_values]
    for item in weight_decimals:
        if item <= _ZERO:
            raise AmountError('权重必须为正数, 收到: %s' % item,
                              rule='AMOUNT_WEIGHT_INVALID')
    weight_scale = max(-item.as_tuple().exponent for item in weight_decimals)
    weight_ints = [int(item * (Decimal(10) ** weight_scale))
                   for item in weight_decimals]
    weight_sum = sum(weight_ints)

    factor = Decimal(10) ** scale
    mode = resolve_rounding_mode(rounding_value)
    scaled_total = int((_decimal(total, 'total') * factor).to_integral_value(mode))

    bases, remainders = [], []
    for item in weight_ints:
        product = scaled_total * item
        bases.append(product // weight_sum)
        remainders.append(product % weight_sum)

    # 余数降序 + 序号升序 ⇒ 尾差分配确定（同权重时靠前的行先补）
    order = sorted(range(len(weight_ints)),
                   key=lambda index: (-remainders[index], index))
    for step in range(scaled_total - sum(bases)):
        bases[order[step]] += 1
    quantum = Decimal(10) ** -scale
    return [(Decimal(item) / factor).quantize(quantum) for item in bases]