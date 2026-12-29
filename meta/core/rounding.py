# -*- coding: utf-8 -*-
"""舍入方式（rounding）—— 平台级单一映射源

依据:
  D 项（SO 域扩展 · 舍入字段统一）
  docs/superpowers/specs/2026-10-27-sales-order-business-type-and-rounding-spec.md
    FR-003 / FR-004 / FR-009 / FR-010 / NFR-001
  docs/specs/spec-pricing-amount-layer-2026-12-28.md ADR-02 / §4.2.2

【为什么要这个模块】
  平台内 5 处业务对象各自带一个舍入字段（allocation_rule.rounding /
  allocation_result.rounding / rate_type.rounding / pricing_period.rounding /
  tax_code.rounding），本模块提供**唯一**的「取值域 → 具体算法」映射，
  避免每处各写一份 if/elif 导致口径漂移。

【精度 vs 方向】
  - 精度（保留几位小数）：唯一真源 = `currency.decimal_places`，查询在服务层，
    本模块 `normalize_decimals` 只做规整；金额舍入统一走 `round_amount(value, decimals)`。
  - 方向（怎么舍）：唯一真源 = 平台字典 `rounding_mode`（8 值：4 旧兼容 + 4 规范新增），
    本模块是它的代码侧映射。

【取值域】
  规范模式: half_up / half_even / toward_zero / away_from_zero / ceil / floor
  旧别名:   round -> half_up、none -> half_up（弃用）、down -> floor（返利旧配置）
  ROUNDING_MODES 是平台字典 `rounding_mode` 的代码侧**静态镜像**，由
  `meta/tests/test_rounding_unification.py` 断言两者一致（防止字典改了代码没改）。
"""
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_CEILING,
    ROUND_DOWN,
    ROUND_FLOOR,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
)

from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise

#: 金额默认小位数（币种未配置 / 查询失败时的回落值）
DEFAULT_AMOUNT_DECIMALS = 2
#: 金额小位数上限（防御异常配置；与 currencies.decimal_places 的合理域一致）
MAX_AMOUNT_DECIMALS = 8

#: 规范舍入模式（新配置/新路径使用）
CANONICAL_ROUNDING_MODES = (
    'half_up', 'half_even', 'toward_zero', 'away_from_zero', 'ceil', 'floor',
)

#: 旧别名 -> 规范模式（兼容期；新配置禁止使用）
LEGACY_ROUNDING_ALIASES = {
    'round': 'half_up',
    'none': 'half_up',
    'down': 'floor',
}

#: 平台字典 rounding_mode 的 8 值顺序镜像（旧 4 值在前，保持历史 sort_order）
ROUNDING_MODE_ORDER = (
    'none', 'round', 'ceil', 'floor',
    'half_up', 'half_even', 'toward_zero', 'away_from_zero',
)

#: 舍入方式取值域（与平台字典 rounding_mode 一致）
ROUNDING_MODES = frozenset(ROUNDING_MODE_ORDER)

#: 取值 → decimal rounding 常量（规范模式 + 旧别名）。
#: none / round 均映射为 ROUND_HALF_UP —— 这是历史行为（allocation_service.plan()
#: 中 `none` 与 `round` 等价），本模块保持不变以确保零回归。
ROUNDING_TO_DECIMAL = {
    'half_up': ROUND_HALF_UP,
    'half_even': ROUND_HALF_EVEN,
    'toward_zero': ROUND_DOWN,
    'away_from_zero': ROUND_UP,
    'ceil': ROUND_CEILING,
    'floor': ROUND_FLOOR,
    # 兼容别名
    'none': ROUND_HALF_UP,
    'round': ROUND_HALF_UP,
    'down': ROUND_FLOOR,
}


def _normalize_key(value) -> str:
    """归一为小写去空白字符串；None 视为空串。"""
    if value is None:
        return ''
    return str(value).strip().lower()


def _raise_rounding_invalid(value) -> None:
    """抛 AmountError（懒导入避免与 amount_kernel 循环依赖）。"""
    from meta.core.amount_kernel import AmountError
    raise AmountError(
        '舍入方式非法: %r（允许规范模式 %s 或旧别名 round/none/down）'
        % (value, '/'.join(CANONICAL_ROUNDING_MODES)),
        rule='AMOUNT_ROUNDING_INVALID',
        details={'value': value})


def canonical_mode(value, *, strict=False, default=None) -> str:
    """把配置值解析为规范模式（half_up/half_even/toward_zero/away_from_zero/ceil/floor）。

    Args:
        value: 配置值（规范模式或旧别名）
        strict: True 时未知值/旧别名直接抛 `AmountError(AMOUNT_ROUNDING_INVALID)`；
                False 时旧别名映射为规范模式，未知值回落 `default`
        default: strict=False 下的回落目标（规范模式或旧别名；非法/None 时返回 None）

    Returns:
        规范模式字符串；无法解析且无有效 default 时返回 None。
    """
    key = _normalize_key(value)
    if key in CANONICAL_ROUNDING_MODES:
        return key
    if key in LEGACY_ROUNDING_ALIASES:
        if strict:
            _raise_rounding_invalid(value)
        return LEGACY_ROUNDING_ALIASES[key]
    if strict:
        _raise_rounding_invalid(value)
    if default is None:
        return None
    default_key = _normalize_key(default)
    if default_key in CANONICAL_ROUNDING_MODES:
        return default_key
    if default_key in LEGACY_ROUNDING_ALIASES:
        return LEGACY_ROUNDING_ALIASES[default_key]
    return None


def is_valid_rounding_mode(value, *, allow_legacy=True) -> bool:
    """取值是否在合法域内。

    Args:
        value: 待校验值
        allow_legacy: True 时旧别名（round/none/down）也视为合法；
                      False 时仅规范 6 模式合法（新定价/新单据路径）。
    """
    key = _normalize_key(value)
    if key in CANONICAL_ROUNDING_MODES:
        return True
    if key in LEGACY_ROUNDING_ALIASES:
        return bool(allow_legacy)
    return False


def resolve_rounding_mode(value, *, strict=False, default=None):
    """把配置里的舍入方式解析为 decimal rounding 常量。

    Args:
        value: 配置值（规范模式 / 旧别名）；None / '' 视为未配置
        strict: True 时未知值/旧别名直接抛 `AmountError`；
                False 时旧别名映射规范模式，非法值回落 `default`（默认 half_up）
        default: strict=False 下的回落目标

    Returns:
        decimal 的 rounding 常量（ROUND_HALF_UP / ROUND_HALF_EVEN /
        ROUND_DOWN / ROUND_UP / ROUND_CEILING / ROUND_FLOOR）
    """
    if strict:
        mode = canonical_mode(value, strict=True)
        return ROUNDING_TO_DECIMAL[mode]
    mode = canonical_mode(value, strict=False, default=default)
    if mode is None:
        mode = 'half_up'
    return ROUNDING_TO_DECIMAL[mode]


def round_by_mode(value, decimals: int, mode) -> Decimal:
    """按指定舍入方向把数值舍入到 `decimals` 位。

    严格解析：非 Decimal 输入经 `guard_support.as_decimal_or_raise`
    （`AmountError`，rule `AMOUNT_NOT_NUMERIC`）；非有限数、非法模式、
    非法精度均抛 `AmountError`，不再吞 0 或静默回落。

    Args:
        value: 待舍入的数值（Decimal / int / str / float）
        decimals: 保留位数（精度来源 = currency.decimal_places）
        mode: 舍入方式（规范模式或旧别名）

    Returns:
        舍入后的 Decimal
    """
    from meta.core.amount_kernel import AmountError
    if isinstance(value, Decimal):
        dec = value
    else:
        dec = as_decimal_or_raise(
            value, default=REQUIRE_VALUE, error_cls=AmountError,
            message='无法解析为数值: %r' % (value,),
            rule='AMOUNT_NOT_NUMERIC',
            details={'value': repr(value), 'source_type': type(value).__name__})
    if not dec.is_finite():
        raise AmountError(
            '无法解析为有限数值: %r' % (value,),
            rule='AMOUNT_NOT_NUMERIC',
            details={'value': repr(value), 'source_type': type(value).__name__})
    canonical = canonical_mode(mode, strict=False, default=None)
    if canonical is None:
        _raise_rounding_invalid(mode)
    scale = normalize_decimals(decimals)
    q = Decimal(1).scaleb(-scale)
    return dec.quantize(q, rounding=ROUNDING_TO_DECIMAL[canonical])


def quantize_scale(scale, *, default=DEFAULT_AMOUNT_DECIMALS,
                   max_scale=MAX_AMOUNT_DECIMALS) -> int:
    """把精度原始值规整为 `0..max_scale` 的整数。

    空值 / 非数字回落 `default`；越界 clamp 到边界。
    """
    if scale in (None, ''):
        return int(default)
    try:
        value = int(Decimal(str(scale)))
    except (InvalidOperation, TypeError, ValueError):
        return int(default)
    if value < 0:
        return 0
    if value > max_scale:
        return max_scale
    return value


def normalize_decimals(value, default=DEFAULT_AMOUNT_DECIMALS) -> int:
    """把 `currencies.decimal_places` 的原始值规整为 0~8 的整数。

    非法值（None / '' / 非数字 / 越界）回落 `default`，不抛错 —— 与
    `resolve_rounding_mode` 的容错口径一致（调用方负责记 WARNING）。
    """
    return quantize_scale(value, default=default, max_scale=MAX_AMOUNT_DECIMALS)


def round_amount(value, decimals=DEFAULT_AMOUNT_DECIMALS,
                 mode='half_up', *, legacy=False) -> Decimal:
    """金额舍入统一入口。

    精度（位数）唯一真源 = `currencies.decimal_places`（由调用方查库后传入，
    本函数不访问数据库）；方向唯一真源 = 平台字典 `rounding_mode`。

    Args:
        value: 待舍入数值
        decimals: 精度（经 `normalize_decimals` 规整）
        mode: 舍入方向（规范模式 / 旧别名）
        legacy: True 时保留旧兼容行为（数值解析失败按 0、模式非法静默回落
                half_up）；默认 False 走严格 `round_by_mode`。
    """
    scale = normalize_decimals(decimals)
    if legacy:
        if isinstance(value, Decimal):
            dec = value
        else:
            try:
                dec = Decimal(str(value))
            except (InvalidOperation, ValueError):
                dec = Decimal('0')
        q = Decimal(1).scaleb(-scale)
        return dec.quantize(q, rounding=resolve_rounding_mode(mode))
    return round_by_mode(value, scale, mode)
