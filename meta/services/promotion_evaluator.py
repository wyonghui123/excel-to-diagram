# -*- coding: utf-8 -*-
"""零售 D11 · R3 促销求值器（纯函数，SSOT #11 / D-R37）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（A / C）

口径:
  · **纯函数**：输入上下文（门店 / 商品 / 数量 / 时刻 / 活动与规则声明），
    输出 :class:`PriceQuote`；不查库、不写库、不依赖框架（D-R37）。
  · **唯一生效价**：基础价由 ``pricing_determination`` 给出，本模块只在其上
    叠加促销；终端 / POS 不得自算折扣。
  · **一期只启用 exclusive**：同一行按 ``(priority asc, version desc,
    discount desc)`` 裁决唯一命中；``best_price`` 仅预留字段，走同一裁决
    （不累加、不组合），避免「配置一改就多算一次折扣」。
  · 适用范围以 ``scope_ref`` 为唯一真源（D-R38）：有 scope 行则必须命中声明
    维度（缺键不命中）；无 scope 行按「全门店」处理（§4.4.6，发布守卫仍要求
    显式声明 scope）。
  · 规则参数是声明式 JSON（``condition`` / ``benefit``），禁止脚本注入。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PRICE_SOURCE_PROMOTION = 'promotion'
PRICE_SOURCE_BASE = 'base'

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


@dataclass(frozen=True)
class PriceQuote:
    """行级价格快照（R4 落 ``retail_transaction_lines`` 的同一契约）。"""

    unit_price: float
    price_source: str
    discount_amount: float = 0.0
    promotion_hits: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'unit_price': self.unit_price,
            'price_source': self.price_source,
            'discount_amount': self.discount_amount,
            'promotion_hits': [dict(hit) for hit in self.promotion_hits],
        }


def _loads(value: Any, default: Any) -> Any:
    """json 列可能是已解析对象或文本；非法一律回落默认值。"""
    if value is None or value == '':
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return default
    return loaded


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


def condition_matches(condition: Any, qty: float, line_amount: float,
                      at: Any = None) -> bool:
    """门槛判定：``min_amount`` / ``min_qty`` / ``time_window``（缺键即满足）。"""
    data = _loads(condition, {})
    if not isinstance(data, dict) or not data:
        return True
    if 'min_amount' in data and line_amount < _num(data.get('min_amount')):
        return False
    if 'min_qty' in data and qty < _num(data.get('min_qty')):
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


def rule_discount(rule: Dict[str, Any], unit_price: float,
                  qty: float) -> float:
    """按规则类型计算行级优惠金额（非负，且不超过行金额）。"""
    rule_type = _text(rule.get('type'))
    if rule_type not in SUPPORTED_RULE_TYPES:
        return 0.0
    benefit = _loads(rule.get('benefit'), {})
    if not isinstance(benefit, dict):
        return 0.0

    line_amount = unit_price * qty
    if line_amount <= 0:
        return 0.0

    discount = 0.0
    if rule_type == RULE_AMOUNT_OFF:
        discount = _num(benefit.get('amount'))
    elif rule_type in (RULE_PERCENT_OFF, RULE_TIME_WINDOW):
        percent = _num(benefit.get('percent', benefit.get('discount_pct')))
        # 档位契约用 0–1 小数；大于 1 视为百分数（如 20 = 20%）
        if percent > 1:
            percent = percent / 100.0
        discount = line_amount * max(0.0, min(percent, 1.0))
    elif rule_type == RULE_MEMBER_PRICE:
        member_price = _num(benefit.get('unit_price', benefit.get('amount')))
        discount = max(0.0, (unit_price - member_price) * qty)
    elif rule_type == RULE_BUNDLE_PRICE:
        bundle_qty = _num(benefit.get('bundle_qty'), 1.0) or 1.0
        bundle_amount = _num(benefit.get('bundle_amount'))
        set_price = bundle_amount / bundle_qty
        discount = max(0.0, (unit_price - set_price) * qty)
    elif rule_type == RULE_NTH_DISCOUNT:
        nth = int(_num(benefit.get('nth', benefit.get('n')), 0))
        percent = _num(benefit.get('percent'))
        if percent > 1:
            percent = percent / 100.0
        if nth > 0:
            discount = (int(qty) // nth) * unit_price * max(0.0, min(percent, 1.0))
    elif rule_type == RULE_BUY_X_GET_Y:
        buy_qty = int(_num(benefit.get('buy_qty', benefit.get('x')), 0))
        gift_qty = int(_num(benefit.get('gift_qty', benefit.get('y')), 0))
        group = buy_qty + gift_qty
        if buy_qty > 0 and gift_qty > 0 and group > 0:
            discount = (int(qty) // group) * gift_qty * unit_price

    return max(0.0, min(discount, line_amount))


def _rank(rule: Dict[str, Any], discount: float) -> Tuple[int, int, float]:
    return (
        int(_num(rule.get('priority'), DEFAULT_PRIORITY)),
        -int(_num(rule.get('version'), 1)),
        -discount,
    )


def evaluate(ctx: Dict[str, Any]) -> PriceQuote:
    """对一行求价：基础价 + 促销命中（exclusive 唯一裁决）。

    期望 ``ctx`` 键：
      ``base_price``    基础单价（pricing_determination 的结果，必填）
      ``qty``           行数量（默认 1）
      ``at``            求值时刻 ``YYYY-MM-DD HH:MM[:SS]``
      ``store_id`` / ``item_id`` / ``item_group_ids`` / ``member_tier``
      ``promotions``    活动列表，每项含 ``rules`` 与 ``scopes`` 子列表
    """
    unit_price = _num(ctx.get('base_price'))
    qty = _num(ctx.get('qty'), 1.0) or 1.0
    at = ctx.get('at')
    line_amount = unit_price * qty
    if line_amount <= 0:
        return PriceQuote(unit_price=unit_price, price_source=PRICE_SOURCE_BASE)

    winners: List[Tuple[Tuple[int, int, float], Dict[str, Any],
                        Dict[str, Any], float]] = []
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
            if not condition_matches(rule.get('condition'), qty, line_amount, at):
                continue
            discount = rule_discount(rule, unit_price, qty)
            if discount <= 0:
                continue
            winners.append((_rank(rule, discount), promotion, rule, discount))

    if not winners:
        return PriceQuote(unit_price=round(unit_price, 2),
                          price_source=PRICE_SOURCE_BASE)

    winners.sort(key=lambda item: item[0])
    _, promotion, winner_rule, discount = winners[0]
    hit = {
        'promotion_id': promotion.get('id'),
        'promotion_code': promotion.get('code'),
        'rule_id': winner_rule.get('id'),
        'rule_version': int(_num(winner_rule.get('version'), 1)),
        'rule_type': winner_rule.get('type'),
        'priority': int(_num(winner_rule.get('priority'), DEFAULT_PRIORITY)),
        'concurrency_mode': _text(
            winner_rule.get('concurrency_mode')) or 'exclusive',
        'discount_amount': round(discount, 2),
    }
    net = max(0.0, line_amount - discount)
    return PriceQuote(
        unit_price=round(net / qty, 2),
        price_source=PRICE_SOURCE_PROMOTION,
        discount_amount=round(discount, 2),
        promotion_hits=(hit,),
    )


__all__ = (
    'PriceQuote', 'evaluate', 'is_promotion_effective', 'scope_matches',
    'condition_matches', 'rule_discount', 'EFFECTIVE_STATUSES',
    'PRICE_SOURCE_BASE', 'PRICE_SOURCE_PROMOTION',
)
