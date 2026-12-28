# -*- coding: utf-8 -*-
"""零售 D11 · R3 促销求值器（纯函数，SSOT #11 / D-R37）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（A / C）

口径:
  · **纯函数**：输入上下文（门店 / 商品 / 数量 / 时刻 / 活动与规则声明），
    输出 :class:`PriceQuote`；不查库、不写库、不依赖框架（D-R37）。
  · **唯一生效价**：基础价由 ``pricing_determination`` 给出，本模块只在其上
    叠加促销；终端 / POS 不得自算折扣。
  · **一期只启用 exclusive**：同一行按 ``(priority asc, version desc,
    discount desc, id asc)`` 裁决唯一命中；``best_price`` 仅预留字段，走同一
    裁决（不累加、不组合），避免「配置一改就多算一次折扣」。
  · 适用范围以 ``scope_ref`` 为唯一真源（D-R38）：有 scope 行则必须命中声明
    维度（缺键不命中）；无 scope 行按「全门店」处理（§4.4.6，发布守卫仍要求
    显式声明 scope）。
  · 规则参数是声明式 JSON（``condition`` / ``benefit``），禁止脚本注入。
  · **金额口径（WP5 / FR-018~FR-020）**：全部金额 / 价格 / 折扣用 Decimal，
    舍入统一走 ``meta.core.rounding.round_amount``（精度 + 模式显式，默认 2 /
    half_up），行净额计算由 :func:`compute_line_net` 共享（零售报价与促销同一
    口径）；负净额政策显式（默认夹零并置 ``negative_net_clamped``，或显式保留
    负值），trace 记录规则 ID、命中条件、折扣值、舍入模式与精度。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.amount_types import to_api_number, to_trace_string
from meta.core.coercion import as_decimal, as_json
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    canonical_mode,
    normalize_decimals,
    round_amount,
)

PRICE_SOURCE_PROMOTION = 'promotion'
PRICE_SOURCE_BASE = 'base'

#: 负净额显式政策（WP5/FR-018）：夹零并记 trace / 保留负值交由调用方拒绝
NEGATIVE_NET_CLAMP = 'clamp_zero'
NEGATIVE_NET_ALLOW = 'allow_negative'
NEGATIVE_NET_POLICIES = frozenset({NEGATIVE_NET_CLAMP, NEGATIVE_NET_ALLOW})

#: 可参与求值的活动状态：approved 已审批（时间窗内即生效）、active 已发布
EFFECTIVE_STATUSES = frozenset({'approved', 'active'})

#: 一期裁决顺序：优先级小者优先，同优先级版本新者优先，再比优惠金额大者
DEFAULT_PRIORITY = 100

#: 支持的范围维度（与 promotion_scope_type 枚举一致）
SCOPE_STORE = 'store'
SCOPE_ITEM = 'item'
SCOPE_ITEM_GROUP = 'item_group'
SCOPE_STORE_GROUP = 'store_group'
SCOPE_STORE_TYPE = 'store_type'
SCOPE_CATEGORY = 'category'
SCOPE_MEMBER_TIER = 'member_tier'

SUPPORTED_SCOPE_TYPES = frozenset({
    SCOPE_STORE, SCOPE_ITEM, SCOPE_ITEM_GROUP, SCOPE_STORE_GROUP,
    SCOPE_STORE_TYPE, SCOPE_CATEGORY, SCOPE_MEMBER_TIER,
})

RULE_AMOUNT_OFF = 'amount_off'
RULE_PERCENT_OFF = 'percent_off'
RULE_BUY_X_GET_Y = 'buy_x_get_y'
RULE_NTH_DISCOUNT = 'nth_discount'
RULE_BUNDLE_PRICE = 'bundle_price'
RULE_TIME_WINDOW = 'time_window_discount'
RULE_MEMBER_PRICE = 'member_price'

SUPPORTED_RULE_TYPES = frozenset({
    RULE_AMOUNT_OFF, RULE_PERCENT_OFF, RULE_BUY_X_GET_Y, RULE_NTH_DISCOUNT,
    RULE_BUNDLE_PRICE, RULE_TIME_WINDOW, RULE_MEMBER_PRICE,
})

_ZERO = Decimal('0')
_ONE = Decimal('1')
_HUNDRED = Decimal('100')


@dataclass(frozen=True)
class PriceQuote:
    """行级价格快照（R4 落 ``retail_transaction_lines`` 的同一契约）。

    金额字段为 Decimal（内部口径）；``to_dict`` 在 API / 落库边界经
    ``to_api_number`` 转回 JSON 数值，保持既有键名与数值类型兼容。
    """

    unit_price: Decimal
    price_source: str
    discount_amount: Decimal = _ZERO
    promotion_hits: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    decimals: int = DEFAULT_AMOUNT_DECIMALS
    rounding: str = 'half_up'
    negative_net_policy: str = NEGATIVE_NET_CLAMP
    negative_net_clamped: bool = False
    trace: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'unit_price': to_api_number(self.unit_price),
            'unit_price_trace': to_trace_string(self.unit_price),
            'price_source': self.price_source,
            'discount_amount': to_api_number(self.discount_amount),
            'discount_amount_trace': to_trace_string(self.discount_amount),
            'promotion_hits': [dict(hit) for hit in self.promotion_hits],
            'decimals': self.decimals,
            'rounding': self.rounding,
            'negative_net_policy': self.negative_net_policy,
            'negative_net_clamped': self.negative_net_clamped,
            'trace': [dict(entry) for entry in self.trace],
        }


def _dec(value: Any, default: Optional[Decimal] = _ZERO) -> Decimal:
    """宽容转 Decimal；非法/非有限回落 ``default``。"""
    dec = as_decimal(value, None)
    if dec is None or not dec.is_finite():
        return default
    return dec


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    return str(value or '').strip()


def _time_part(moment: Any) -> str:
    """``YYYY-MM-DD HH:MM[:SS]`` → ``HH:MM``；空值返回空串。"""
    text = _text(moment).replace('T', ' ')
    if ' ' not in text:
        return ''
    return text.split(' ', 1)[1][:5]


def _id_sort_key(value: Any) -> Tuple[int, Any]:
    """规则 id 确定性 tie-break（数值优先，其次字符串）。"""
    if isinstance(value, bool) or value is None:
        return (1, _text(value))
    if isinstance(value, int):
        return (0, value)
    text = _text(value)
    if text.isdigit():
        return (0, int(text))
    return (1, text)


def _resolve_amount_context(decimals: Any, rounding: Any,
                            negative_net_policy: Any) -> Tuple[int, str, str]:
    """归一金额上下文：精度 / 舍入模式 / 负净额政策（显式校验）。"""
    decimals_value = normalize_decimals(decimals, DEFAULT_AMOUNT_DECIMALS)
    rounding_value = (canonical_mode(rounding, strict=False, default='half_up')
                      or 'half_up')
    policy = _text(negative_net_policy) or NEGATIVE_NET_CLAMP
    if policy not in NEGATIVE_NET_POLICIES:
        raise ValueError('未知负净额政策: %r（允许 %s）'
                         % (policy, '/'.join(sorted(NEGATIVE_NET_POLICIES))))
    return decimals_value, rounding_value, policy


def compute_line_net(unit_price: Any, qty: Any = 1,
                     discount_amount: Any = 0, *,
                     decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                     rounding: Any = 'half_up',
                     negative_net_policy: Any = NEGATIVE_NET_CLAMP,
                     ) -> Tuple[Decimal, bool]:
    """行净额共享计算（零售报价 / 促销 / 与金额内核同一舍入口径）。

    口径：``gross = R(unit_price × qty)``，``discount = R(discount_amount)``，
    ``net = gross − discount``。负净额按显式政策处理：

      · ``clamp_zero``（默认）：夹到 0，返回 ``clamped=True``（调用方须留痕）；
      · ``allow_negative``：保留负值，返回 ``clamped=False``。

    Returns:
        ``(net_amount Decimal, negative_clamped bool)``
    """
    decimals_value, rounding_value, policy = _resolve_amount_context(
        decimals, rounding, negative_net_policy)
    unit = _dec(unit_price)
    quantity = _dec(qty, _ONE)
    gross = round_amount(unit * quantity, decimals_value, rounding_value)
    discount = round_amount(_dec(discount_amount), decimals_value,
                            rounding_value)
    net = gross - discount
    if net < _ZERO:
        if policy == NEGATIVE_NET_CLAMP:
            return _ZERO.quantize(Decimal(1).scaleb(-decimals_value)), True
        return net, False
    return net, False


def is_promotion_effective(promotion: Dict[str, Any], at: Any) -> bool:
    """活动在 ``at`` 时刻是否生效：状态 + 时间窗 ``[valid_from, valid_to)``。

    审批通过 ≠ 生效：``approved`` 仍须落在时间窗内（§4.4.6）。
    """
    status = _text(promotion.get('status'))
    if status not in EFFECTIVE_STATUSES:
        return False
    moment = _text(at).replace('T', ' ')
    valid_from = _text(promotion.get('valid_from')).replace('T', ' ')
    valid_to = _text(promotion.get('valid_to')).replace('T', ' ')
    if valid_from and moment < valid_from:
        return False
    if valid_to and moment >= valid_to:
        return False
    return True


def scope_matches(scopes: Optional[Sequence[Dict[str, Any]]],
                  store_id: Any = None, item_id: Any = None,
                  item_group_ids: Optional[Iterable[Any]] = None,
                  member_tier: Any = None,
                  store_group_id: Any = None,
                  store_type: Any = None,
                  category_code: Any = None) -> bool:
    """适用范围判定：无 scope 行 = 全门店；有行则须命中声明维度，缺键不命中。

    判定规则（D-R38「范围是收窄不是放宽」）：
      · 同一维度多行 = 或（任一命中即可）；
      · 不同维度之间 = 且（声明了门店 + 商品就必须同时命中）；
      · 声明了某维度但上下文缺该键 = 不命中（例如会员等级促销对散客不生效）。
    """
    rows = [row for row in (scopes or ()) if isinstance(row, dict)]
    if not rows:
        return True

    groups = {_text(value) for value in (item_group_ids or ()) if _text(value)}
    values = {
        SCOPE_STORE: _text(store_id),
        SCOPE_ITEM: _text(item_id),
        SCOPE_STORE_GROUP: _text(store_group_id),
        SCOPE_STORE_TYPE: _text(store_type),
        SCOPE_CATEGORY: _text(category_code),
        SCOPE_MEMBER_TIER: _text(member_tier),
    }
    refs_by_type: Dict[str, set] = {}
    for row in rows:
        scope_type = _text(row.get('scope_type'))
        if scope_type not in SUPPORTED_SCOPE_TYPES:
            continue
        scope_ref = _text(row.get('scope_ref'))
        if scope_ref:
            refs_by_type.setdefault(scope_type, set()).add(scope_ref)

    if not refs_by_type:
        return False
    for scope_type, refs in refs_by_type.items():
        if scope_type == SCOPE_ITEM_GROUP:
            if not (groups & refs):
                return False
            continue
        wanted = values.get(scope_type)
        if not wanted or wanted not in refs:
            return False
    return True


def condition_matches(condition: Any, qty: Any, line_amount: Any,
                      at: Any = None) -> bool:
    """门槛判定：``min_amount`` / ``min_qty`` / ``time_window``（缺键即满足）。"""
    data = condition if isinstance(condition, (dict, list)) else as_json(
        condition, {})
    if not isinstance(data, dict) or not data:
        return True
    qty_dec = _dec(qty)
    amount_dec = _dec(line_amount)
    if 'min_amount' in data and amount_dec < _dec(data.get('min_amount')):
        return False
    if 'min_qty' in data and qty_dec < _dec(data.get('min_qty')):
        return False
    window = data.get('time_window')
    if isinstance(window, dict) and (window.get('from') or window.get('to')):
        now = _time_part(at)
        start = _text(window.get('from'))
        end = _text(window.get('to'))
        if start and now < start:
            return False
        if end and now >= end:
            return False
    return True


def rule_discount(rule: Dict[str, Any], unit_price: Any,
                  qty: Any, *,
                  decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                  rounding: Any = 'half_up') -> Decimal:
    """按规则类型计算行级优惠金额（Decimal，非负、不超过行金额、按上下文舍入）。"""
    decimals_value = normalize_decimals(decimals, DEFAULT_AMOUNT_DECIMALS)
    rounding_value = (canonical_mode(rounding, strict=False, default='half_up')
                      or 'half_up')
    zero = round_amount(_ZERO, decimals_value, rounding_value)
    rule_type = _text(rule.get('type'))
    if rule_type not in SUPPORTED_RULE_TYPES:
        return zero
    raw_benefit = rule.get('benefit')
    benefit = raw_benefit if isinstance(raw_benefit, (dict, list)) else as_json(
        raw_benefit, {})
    if not isinstance(benefit, dict):
        return zero

    unit = _dec(unit_price)
    quantity = _dec(qty)
    line_amount = unit * quantity
    if line_amount <= _ZERO:
        return zero

    discount = _ZERO
    if rule_type == RULE_AMOUNT_OFF:
        discount = _dec(benefit.get('amount'))
    elif rule_type in (RULE_PERCENT_OFF, RULE_TIME_WINDOW):
        percent = _dec(benefit.get('percent', benefit.get('discount_pct')))
        # 档位契约用 0–1 小数；大于 1 视为百分数（如 20 = 20%）
        if percent > _ONE:
            percent = percent / _HUNDRED
        discount = line_amount * max(_ZERO, min(percent, _ONE))
    elif rule_type == RULE_MEMBER_PRICE:
        member_price = _dec(benefit.get('unit_price', benefit.get('amount')))
        discount = max(_ZERO, (unit - member_price) * quantity)
    elif rule_type == RULE_BUNDLE_PRICE:
        bundle_qty = _dec(benefit.get('bundle_qty'), _ONE) or _ONE
        bundle_amount = _dec(benefit.get('bundle_amount'))
        set_price = bundle_amount / bundle_qty
        discount = max(_ZERO, (unit - set_price) * quantity)
    elif rule_type == RULE_NTH_DISCOUNT:
        nth = int(_dec(benefit.get('nth', benefit.get('n')), _ZERO))
        percent = _dec(benefit.get('percent'))
        if percent > _ONE:
            percent = percent / _HUNDRED
        if nth > 0:
            discount = (Decimal(int(quantity) // nth) * unit
                        * max(_ZERO, min(percent, _ONE)))
    elif rule_type == RULE_BUY_X_GET_Y:
        buy_qty = int(_dec(benefit.get('buy_qty', benefit.get('x')), _ZERO))
        gift_qty = int(_dec(benefit.get('gift_qty', benefit.get('y')), _ZERO))
        group = buy_qty + gift_qty
        if buy_qty > 0 and gift_qty > 0 and group > 0:
            discount = (Decimal(int(quantity) // group * gift_qty) * unit)

    clamped = max(_ZERO, min(discount, line_amount))
    return round_amount(clamped, decimals_value, rounding_value)


def _rank(rule: Dict[str, Any],
          discount: Decimal) -> Tuple[int, int, Decimal, Tuple[int, Any]]:
    return (
        int(_num(rule.get('priority'), DEFAULT_PRIORITY)),
        -int(_num(rule.get('version'), 1)),
        -discount,
        _id_sort_key(rule.get('id')),
    )


def evaluate(ctx: Dict[str, Any]) -> PriceQuote:
    """对一行求价：基础价 + 促销命中（exclusive 唯一裁决）。

    期望 ``ctx`` 键：
      ``base_price``    基础单价（pricing_determination 的结果，必填）
      ``qty``           行数量（默认 1）
      ``at``            求值时刻 ``YYYY-MM-DD HH:MM[:SS]``
      ``store_id`` / ``item_id`` / ``item_group_ids`` / ``member_tier``
      ``promotions``    活动列表，每项含 ``rules`` 与 ``scopes`` 子列表
      ``decimals``      金额精度（缺省 2）
      ``rounding``      舍入模式（缺省 half_up）
      ``negative_net_policy`` 负净额政策（缺省 clamp_zero）
    """
    decimals_value, rounding_value, policy = _resolve_amount_context(
        ctx.get('decimals'), ctx.get('rounding'),
        ctx.get('negative_net_policy'))
    unit_price = _dec(ctx.get('base_price'))
    qty = _dec(ctx.get('qty'), _ONE)
    if not qty:
        qty = _ONE
    at = ctx.get('at')
    line_amount = unit_price * qty
    if line_amount <= _ZERO:
        return PriceQuote(
            unit_price=round_amount(unit_price, decimals_value, rounding_value),
            price_source=PRICE_SOURCE_BASE,
            decimals=decimals_value,
            rounding=rounding_value,
            negative_net_policy=policy,
        )

    candidates: List[Tuple[Tuple[int, int, Decimal, Tuple[int, Any]],
                           Dict[str, Any], Dict[str, Any], Decimal,
                           Any]] = []
    for promotion in ctx.get('promotions') or ():
        if not isinstance(promotion, dict):
            continue
        if not is_promotion_effective(promotion, at):
            continue
        if not scope_matches(
                promotion.get('scopes'), store_id=ctx.get('store_id'),
                item_id=ctx.get('item_id'),
                item_group_ids=ctx.get('item_group_ids'),
                member_tier=ctx.get('member_tier'),
                store_group_id=ctx.get('store_group_id'),
                store_type=ctx.get('store_type'),
                category_code=ctx.get('category_code')):
            continue
        for rule in promotion.get('rules') or ():
            if not isinstance(rule, dict):
                continue
            condition = rule.get('condition')
            if not condition_matches(condition, qty, line_amount, at):
                continue
            discount = rule_discount(
                rule, unit_price, qty,
                decimals=decimals_value, rounding=rounding_value)
            if discount <= _ZERO:
                continue
            candidates.append((
                _rank(rule, discount), promotion, rule, discount, condition))

    if not candidates:
        return PriceQuote(
            unit_price=round_amount(unit_price, decimals_value, rounding_value),
            price_source=PRICE_SOURCE_BASE,
            decimals=decimals_value,
            rounding=rounding_value,
            negative_net_policy=policy,
        )

    candidates.sort(key=lambda item: item[0])
    _, promotion, winner_rule, discount, _condition = candidates[0]

    trace: List[Dict[str, Any]] = []
    for index, (_rank_key, cand_promo, cand_rule, cand_discount,
                cand_condition) in enumerate(candidates):
        trace.append({
            'promotion_id': cand_promo.get('id'),
            'promotion_code': cand_promo.get('code'),
            'rule_id': cand_rule.get('id'),
            'rule_version': int(_num(cand_rule.get('version'), 1)),
            'rule_type': cand_rule.get('type'),
            'condition_matched': True,
            'condition': cand_condition,
            'discount_amount': to_trace_string(cand_discount),
            'decimals': decimals_value,
            'rounding': rounding_value,
            'selected': index == 0,
        })

    hit = {
        'promotion_id': promotion.get('id'),
        'promotion_code': promotion.get('code'),
        'rule_id': winner_rule.get('id'),
        'rule_version': int(_num(winner_rule.get('version'), 1)),
        'rule_type': winner_rule.get('type'),
        'priority': int(_num(winner_rule.get('priority'), DEFAULT_PRIORITY)),
        'concurrency_mode': _text(
            winner_rule.get('concurrency_mode')) or 'exclusive',
        'discount_amount': to_api_number(discount),
        'discount_amount_trace': to_trace_string(discount),
        'condition_matched': True,
        'decimals': decimals_value,
        'rounding': rounding_value,
        'selected': True,
    }
    net, clamped = compute_line_net(
        unit_price, qty, discount,
        decimals=decimals_value, rounding=rounding_value,
        negative_net_policy=policy)
    if qty:
        quote_unit = round_amount(net / qty, decimals_value, rounding_value)
    else:
        quote_unit = round_amount(unit_price, decimals_value, rounding_value)
    return PriceQuote(
        unit_price=quote_unit,
        price_source=PRICE_SOURCE_PROMOTION,
        discount_amount=round_amount(discount, decimals_value, rounding_value),
        promotion_hits=(hit,),
        decimals=decimals_value,
        rounding=rounding_value,
        negative_net_policy=policy,
        negative_net_clamped=clamped,
        trace=tuple(trace),
    )


__all__ = (
    'PriceQuote', 'evaluate', 'compute_line_net', 'is_promotion_effective',
    'scope_matches', 'condition_matches', 'rule_discount',
    'EFFECTIVE_STATUSES', 'PRICE_SOURCE_BASE', 'PRICE_SOURCE_PROMOTION',
    'NEGATIVE_NET_CLAMP', 'NEGATIVE_NET_ALLOW', 'NEGATIVE_NET_POLICIES',
)
