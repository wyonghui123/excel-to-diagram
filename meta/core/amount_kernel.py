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
  含税（inclusive，v1 兼容 / v2 目标，切换开关 AMOUNT_INCLUSIVE_TAX_FIRST）：
      line     = R(qty × price × sign)
      discount = R(line × discount_pct / 100)
      v1（兼容）:
        base = line − discount（不叠加 net_adjustment）
        net  = R(base / (1 + tax_rate / 100))
        tax  = R(base − net)
        gross = base
      v2（目标）:
        gross_base = R(line − discount + net_adjustment)
        tax        = R_tax(gross_base × tax_rate / (100 + tax_rate))
        net        = gross_base − tax
        gross      = gross_base
  双跑（AMOUNT_DUAL_RUN）：仅记录 v1/v2 结构化差异，不改变返回值。
"""
import json
import logging
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence

from meta.core.amount_types import resolve_amount_flags
from meta.core.bo_error import BoDomainError
from meta.core.guard_support import as_decimal_or_raise
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    MAX_AMOUNT_DECIMALS,
    ROUNDING_MODE_ORDER,
    is_valid_rounding_mode,
    normalize_decimals,
    resolve_rounding_mode,
    round_amount,
)

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')
_FORMULA_VERSIONS = ('v1', 'v2')
_AMOUNT_KEYS = ('line_amount', 'discount_amount', 'net_amount',
                'tax_amount', 'gross_amount')

logger = logging.getLogger(__name__)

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
    """入参转 Decimal；None / '' 视为 0（存量容错口径），非法/非有限值报错。"""
    if value is None or value == '':
        return _ZERO
    dec = as_decimal_or_raise(
        value, error_cls=AmountError, message='无法解析为数值: %r' % (value,),
        rule='AMOUNT_NOT_NUMERIC', details={'field': field})
    if not dec.is_finite():
        raise AmountError(
            '数值必须为有限数: %r' % (value,),
            rule='AMOUNT_NOT_NUMERIC', details={'field': field})
    return dec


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
            '舍入方式非法: %r（允许 %s 或旧别名 round/none/down）'
            % (value, '/'.join(ROUNDING_MODE_ORDER)),
            rule='AMOUNT_ROUNDING_INVALID', details={'field': field, 'value': value})
    return str(value).strip().lower()


def _checked_discount_pct(value: Any) -> Decimal:
    """折扣百分比校验：0~100 有限数值；空值按 0（存量容错口径）。"""
    if value is None or value == '':
        return _ZERO
    dec = as_decimal_or_raise(
        value, error_cls=AmountError,
        message='折扣百分比非法: %r' % (value,),
        rule='AMOUNT_DISCOUNT_INVALID',
        details={'field': 'discount_pct', 'value': repr(value)})
    if not dec.is_finite() or dec < _ZERO or dec > _HUNDRED:
        raise AmountError(
            '折扣百分比必须在 0~100 之间: %r' % (value,),
            rule='AMOUNT_DISCOUNT_INVALID',
            details={'field': 'discount_pct', 'value': repr(value)})
    return dec


def _checked_formula_version(value: Any) -> str:
    """含税公式版本显式校验：只接受 v1 / v2。"""
    text = str(value).strip().lower() if isinstance(value, str) else ''
    if text in _FORMULA_VERSIONS:
        return text
    raise AmountError(
        '含税公式版本非法: %r（允许 v1/v2）' % (value,),
        rule='AMOUNT_FORMULA_VERSION_INVALID',
        details={'field': 'formula_version', 'value': repr(value)})


def _inclusive_amounts(line_amount: Decimal, discount_amount: Decimal,
                       tax_rate_dec: Decimal, net_adjustment_dec: Decimal,
                       decimals_value: int, rounding_value: str,
                       tax_mode_value: str, version: str):
    """含税倒算：v1（兼容）与 v2（目标）的唯一分支实现。"""
    base = line_amount - discount_amount
    divisor = Decimal('1') + tax_rate_dec / _HUNDRED
    if divisor <= _ZERO:
        raise AmountError(
            '含税倒算税率非法（1 + rate/100 <= 0）',
            rule='AMOUNT_TAX_RATE_INVALID',
            details={'tax_rate': format(tax_rate_dec, 'f')})
    if version == 'v2':
        gross_base = round_amount(
            base + net_adjustment_dec, decimals_value, rounding_value)
        tax_amount = round_amount(
            gross_base * tax_rate_dec / (_HUNDRED + tax_rate_dec),
            decimals_value, tax_mode_value)
        net_amount = gross_base - tax_amount
        return net_amount, tax_amount, gross_base
    net_amount = round_amount(base / divisor, decimals_value, rounding_value)
    tax_amount = round_amount(base - net_amount, decimals_value, rounding_value)
    return net_amount, tax_amount, base


def _trace_number(value: Any) -> str:
    try:
        return format(_decimal(value), 'f')
    except Exception:  # noqa: BLE001 - 摘要仅用于诊断，非法入参保留原文
        return repr(value)


def _build_dual_run_report(qty: Any, price: Any, *,
                           discount_pct: Any, tax_rate: Any, tax_mode: Any,
                           decimals: Any, rounding: Any, tax_rounding: Any,
                           sign: Any, net_adjustment: Any,
                           trace_id: Optional[str]):
    """构造 v1/v2 结构化差异报告（金额键、输入摘要、差异、trace id）。"""
    kwargs = dict(
        discount_pct=discount_pct, tax_rate=tax_rate, tax_mode=tax_mode,
        decimals=decimals, rounding=rounding, tax_rounding=tax_rounding,
        sign=sign, net_adjustment=net_adjustment)
    v1 = compute_line(qty, price, formula_version='v1', **kwargs)
    v2 = compute_line(qty, price, formula_version='v2', **kwargs)
    v1_text = {key: format(v1[key], 'f') for key in _AMOUNT_KEYS}
    v2_text = {key: format(v2[key], 'f') for key in _AMOUNT_KEYS}
    diff: Dict[str, Any] = {}
    for key in _AMOUNT_KEYS:
        if v1[key] == v2[key]:
            continue
        diff[key] = {
            'v1': v1_text[key],
            'v2': v2_text[key],
            'delta': format(v2[key] - v1[key], 'f'),
        }
    flags = resolve_amount_flags()
    return {
        'trace_id': trace_id,
        'active_formula_version': 'v2' if flags.inclusive_tax_first else 'v1',
        'inputs': {
            'qty': _trace_number(qty),
            'price': _trace_number(price),
            'discount_pct': _trace_number(discount_pct),
            'tax_rate': None if tax_rate is None else _trace_number(tax_rate),
            'tax_mode': tax_mode,
            'decimals': decimals,
            'rounding': rounding,
            'tax_rounding': tax_rounding,
            'sign': _trace_number(sign),
            'net_adjustment': _trace_number(net_adjustment),
        },
        'v1': v1_text,
        'v2': v2_text,
        'diff': diff,
        'changed_keys': sorted(diff),
        'has_diff': bool(diff),
    }


def compute_line_dual_run(qty: Any, price: Any, *, discount_pct: Any = 0,
                          tax_rate: Any = 0, tax_mode: Any = 'exclusive',
                          decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                          rounding: Any = 'half_up', tax_rounding: Any = None,
                          sign: Any = 1, net_adjustment: Any = 0,
                          trace_id: Optional[str] = None) -> Dict[str, Any]:
    """计算并返回 v1/v2 双跑差异报告（不改变调用方返回值）。

    可供测试夹具 / 迁移诊断 / 双跑落 trace 使用；生产路径开启
    `AMOUNT_DUAL_RUN` 时由 `compute_line` 自动输出同结构日志。
    """
    return _build_dual_run_report(
        qty, price, discount_pct=discount_pct, tax_rate=tax_rate,
        tax_mode=tax_mode, decimals=decimals, rounding=rounding,
        tax_rounding=tax_rounding, sign=sign,
        net_adjustment=net_adjustment, trace_id=trace_id)


def compute_line(qty: Any, price: Any, *, discount_pct: Any = 0,
                 tax_rate: Any = 0, tax_mode: Any = 'exclusive',
                 decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                 rounding: Any = 'half_up', tax_rounding: Any = None,
                 sign: Any = 1, net_adjustment: Any = 0,
                 formula_version: Any = None,
                 trace_id: Optional[str] = None) -> Dict[str, Decimal]:
    """行金额计算。

    Args:
        qty: 数量（正数，符号由 `sign` 统一控制）
        price: 单价
        discount_pct: 行折扣百分比（0~100；非法抛 AmountError）
        tax_rate: 税率百分比（13 表示 13%）；None 表示不计税
        tax_mode: 'exclusive'（默认，价外税）| 'inclusive'（价内税倒算）
        decimals: 精度（币种 decimal_places）
        rounding: 通用舍入方向（规范 6 模式或旧别名 round/none/down）
        tax_rounding: 税额舍入方向（税码 tax_code.rounding）；缺省跟随 rounding
        sign: 金额符号（1 / -1；退货、红字用 -1）
        net_adjustment: 抬头折扣 / 附加费分摊到本行的 absolute signed 额
        formula_version: 含税公式版本 'v1'/'v2'；None 时由
            AMOUNT_INCLUSIVE_TAX_FIRST 开关决定（关闭 = v1 兼容）
        trace_id: 双跑差异报告关联的 trace id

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
    discount_pct_dec = _checked_discount_pct(discount_pct)
    net_adjustment_dec = _decimal(net_adjustment, 'net_adjustment')

    line_amount = round_amount(
        _decimal(qty, 'qty') * _decimal(price, 'price') * _decimal(sign, 'sign'),
        decimals_value, rounding_value)
    discount_amount = round_amount(
        line_amount * discount_pct_dec / _HUNDRED,
        decimals_value, rounding_value)
    base = line_amount - discount_amount

    inclusive = str(tax_mode or '').strip().lower() in _INCLUSIVE_ALIASES
    if inclusive:
        if tax_rate is None:
            raise AmountError(
                '含税倒算必须提供税率', rule='AMOUNT_TAX_RATE_REQUIRED',
                details={'tax_mode': tax_mode})
        tax_rate_dec = _decimal(tax_rate, 'tax_rate')
        dual_run_enabled = False
        if formula_version is None:
            flags = resolve_amount_flags()
            version = 'v2' if flags.inclusive_tax_first else 'v1'
            dual_run_enabled = bool(flags.dual_run)
        else:
            version = _checked_formula_version(formula_version)
        net_amount, tax_amount, gross_amount = _inclusive_amounts(
            line_amount, discount_amount, tax_rate_dec, net_adjustment_dec,
            decimals_value, rounding_value, tax_mode_value, version)
        values = {
            'line_amount': line_amount,
            'discount_amount': discount_amount,
            'net_amount': net_amount,
            'tax_amount': tax_amount,
            'gross_amount': gross_amount,
        }
        if dual_run_enabled:
            report = _build_dual_run_report(
                qty, price, discount_pct=discount_pct, tax_rate=tax_rate,
                tax_mode=tax_mode, decimals=decimals, rounding=rounding,
                tax_rounding=tax_rounding, sign=sign,
                net_adjustment=net_adjustment, trace_id=trace_id)
            logger.warning('[amount_dual_run] %s',
                           json.dumps(report, ensure_ascii=False,
                                      sort_keys=True))
        return values

    net_amount = round_amount(
        base + net_adjustment_dec, decimals_value, rounding_value)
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
           rounding: Any = 'half_up') -> Dict[str, Any]:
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
             rounding: Any = 'half_up') -> List[Decimal]:
    """按权重把 total 精确划分为 N 份（ADR-11 统一分摊算法，Σ == 总额）。

    分摊 / 拆分的唯一算法实现（原 `allocation_service.plan` 下沉到内核）：
    权重为非负 Decimal 序列（允许 0 权重，权重和必须 > 0）；`total` 先按
    `decimals`/`rounding` 规整为 `T_q`，再计算精确份额 `T_q × w_i / Σw`，
    以 sign-aware 向零截断求初始分配，余数按「份额小数部分绝对值降序 +
    原始索引升序」逐最小单位补足：正总额补正单位、负总额补负单位，
    保证尾差确定、可复现且 Σ 分配值 == `T_q`。零权重行结果恒为 0。

    Args:
        total: 待分配总额（支持 str / int / float / Decimal；正 / 负 / 0）。
        weights: 每行非负权重（允许 0；支持小数；权重和须 > 0）。
        decimals: 分配精度（0~MAX_AMOUNT_DECIMALS）。
        rounding: 总额规整方向（规范模式或旧别名 round/none/down）。

    Returns:
        与 weights 等长的 Decimal 列表。

    Raises:
        AmountError: 权重为空 / 存在负权重或非数值 / 权重和为 0 / 存在
            NaN/Infinity、精度或舍入方式非法。
    """
    scale = _checked_decimals(decimals)
    rounding_value = _checked_rounding(rounding)
    weight_values = list(weights or [])
    if not weight_values:
        raise AmountError('权重不能为空', rule='AMOUNT_WEIGHT_EMPTY')
    weight_decimals = [_decimal(item, 'weight') for item in weight_values]
    for item in weight_decimals:
        if item < _ZERO:
            raise AmountError('权重不能为负数, 收到: %s' % item,
                              rule='AMOUNT_WEIGHT_INVALID')
    weight_scale = max(-item.as_tuple().exponent for item in weight_decimals)
    weight_ints = [int(item * (Decimal(10) ** weight_scale))
                   for item in weight_decimals]
    weight_sum = sum(weight_ints)
    if weight_sum <= 0:
        raise AmountError(
            '权重和必须大于 0（不接受全零权重）',
            rule='AMOUNT_ALLOCATION_WEIGHT_ZERO',
            details={'weights': [format(item, 'f') for item in weight_decimals]})

    factor = Decimal(10) ** scale
    mode = resolve_rounding_mode(rounding_value)
    scaled_total = int((_decimal(total, 'total') * factor)
                       .to_integral_value(mode))
    quantum = Decimal(10) ** -scale
    if scaled_total == 0:
        return [_ZERO.quantize(quantum) for _ in weight_values]

    positive = scaled_total > _ZERO
    abs_total = abs(scaled_total)
    bases: List[int] = []
    remainders: List[int] = []
    for item in weight_ints:
        quotient, remainder = divmod(abs_total * item, weight_sum)
        bases.append(quotient if positive else -quotient)
        remainders.append(remainder)

    # sign-aware 向零截断后，余数以最小单位逐份分配：份额小数部分绝对值
    # 降序，相同则原始索引升序；正总额补 +1，负总额补 -1。
    remaining_units = scaled_total - sum(bases)
    step = 1 if positive else -1
    count = abs(remaining_units)
    order = sorted(range(len(weight_ints)),
                   key=lambda index: (-remainders[index], index))
    for index in range(count):
        bases[order[index % len(order)]] += step
    return [(Decimal(item) / factor).quantize(quantum) for item in bases]