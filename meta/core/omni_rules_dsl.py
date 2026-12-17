# -*- coding: utf-8 -*-
"""全渠道规则 DSL 单一真源（O1）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.4.3 / §4.6

职责:
  - condition / action 白名单与校验（G-OPR-1 / G-OPR-2，错误码 RULE_FIELD_NOT_ALLOWED 等）
  - 声明式 condition 求值（禁止脚本；深度 <=4；叶子总数 <=50；null fail-closed）

服务层（omni_policy_service）与守卫（omni_guards）都只引用本模块，避免两处白名单。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

MAX_DEPTH = 4
MAX_LEAVES = 50

RULE_TYPES = (
    'review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch',
    'settlement', 'member_earn', 'validate',
)

CHANNELS = ('all', 'b2b', 'retail', 'ecommerce')

ALLOWED_OPS = frozenset({
    'eq', 'ne', 'in', 'not_in', 'gt', 'gte', 'lt', 'lte', 'between',
    'contains', 'prefix',
})

CONDITION_FIELDS: Dict[str, frozenset] = {
    'review': frozenset({
        'channel', 'shop_id', 'order_source', 'order_amount', 'paid_amount',
        'payment_status', 'buyer_note', 'is_presale', 'risk_flag', 'item_id',
        'category_id', 'location_id', 'quantity', 'days_since_order',
        'external_status', 'receiver_province_code', 'receiver_city_code',
        'is_stop_ship_region', 'line_qty', 'item_tag', 'has_buyer_message',
        'seller_flag', 'promised_ship_hours', 'is_pre_sale', 'risk_level',
        'buyer_history_orders', 'warehouse_id',
    }),
    'route': frozenset({
        'channel', 'shop_id', 'item_id', 'category_id', 'order_amount',
        'line_qty', 'need_by_hours', 'distance_km', 'location_id',
        'location_group_id', 'ownership_type', 'is_instant', 'has_gift',
        'has_cold_chain', 'pickup_mode', 'receiver_region_code', 'carrier_id',
        'service_code', 'is_stop_ship_region', 'blocked_carrier_ids',
        'receiver_province_code', 'receiver_city_code', 'warehouse_id',
        'item_tag', 'carrier_service_pref', 'external_status',
        'payment_status', 'is_pre_sale', 'seller_flag',
    }),
    'split_merge': frozenset({
        'channel', 'shop_id', 'location_id', 'warehouse_id', 'item_id',
        'category_id', 'quantity', 'stock_status', 'order_amount', 'is_presale',
        'order_source', 'external_status', 'has_multiple_warehouse_stock',
        'is_pre_sale', 'buyer_id_hash', 'receiver_province_code',
        'receiver_city_code', 'is_stop_ship_region', 'payment_status',
        'seller_flag', 'item_tag', 'has_buyer_message', 'promised_ship_hours',
        'risk_level',
    }),
    'gift': frozenset({
        'channel', 'shop_id', 'item_id', 'category_id', 'quantity',
        'order_amount', 'paid_amount', 'order_source', 'external_status',
        'is_presale', 'is_pre_sale', 'payment_status', 'line_qty',
        'item_tag', 'seller_flag',
    }),
    'after_sale': frozenset({
        'channel', 'shop_id', 'order_source', 'days_since_delivered',
        'days_since_order', 'category_id', 'item_id', 'item_tag', 'is_opened',
        'is_quality_issue', 'order_fulfillment_type', 'member_tier_rank',
        'store_location_id', 'after_sale_type', 'platform_arbitration_status',
        'external_order_no', 'refund_amount', 'is_logistics_intercepted',
        'shop_id', 'payment_status', 'buyer_tier', 'return_rate',
        'return_count_90d', 'warranty_status', 'disposition_suggested',
        'sales_channel', 'customer_tier', 'contract_id',
    }),
    'redispatch': frozenset({
        'channel', 'shop_id', 'location_id', 'item_id', 'category_id',
        'delay_minutes', 'carrier_id', 'strategy', 'stock_status', 'quantity',
        'distance_km', 'short_pick_reason', 'promised_ship_hours',
        'ship_deadline_at', 'platform_channel', 'external_status',
    }),
    'settlement': frozenset({
        'channel', 'shop_id', 'location_id', 'item_id', 'category_id',
        'order_source', 'amount', 'order_amount', 'paid_amount', 'quantity',
        'is_offline',
    }),
    'member_earn': frozenset({
        'channel', 'shop_id', 'order_source', 'member_tier_rank', 'category_id',
        'item_tag', 'paid_amount', 'is_offline',
    }),
    'validate': frozenset({
        'channel', 'shop_id', 'order_source', 'customer_tier',
        'customer_status', 'credit_status', 'credit_available', 'credit_hold',
        'payment_terms', 'po_required', 'po_present', 'contract_price_status',
        'qty_rule_violation', 'order_amount', 'line_qty', 'payment_status',
        'risk_level', 'item_tag',
    }),
}

B2B_FIELDS = frozenset({
    'customer_account_id', 'customer_tier_rank', 'customer_tier_code',
    'credit_status', 'credit_limit', 'credit_limit_exceeded',
    'overdue_amount', 'payment_terms_code', 'payment_terms_days',
    'is_contract_price', 'contract_id', 'sales_org_id', 'salesperson_id',
    'sales_channel_type', 'is_new_customer', 'is_key_account',
    'order_priority', 'min_order_amount', 'authorized_approval_status',
    'delivery_window_hours', 'delivery_date', 'pallet_qty', 'volume_cbm',
    'weight_kg', 'shipping_method', 'incoterm', 'warehouse_zone',
})
for _b2b_rule_type in ('review', 'route', 'split_merge', 'gift', 'after_sale',
                       'redispatch', 'settlement', 'validate'):
    CONDITION_FIELDS[_b2b_rule_type] = (
        CONDITION_FIELDS[_b2b_rule_type] | B2B_FIELDS)

ACTION_WHITELIST: Dict[str, frozenset] = {
    'review': frozenset({'hold_order', 'auto_confirm', 'reject_order', 'flag_risk'}),
    'route': frozenset({
        'select_store', 'select_warehouse', 'split_by_location', 'ban_location',
        'select_carrier',
    }),
    'split_merge': frozenset({'split_order', 'merge_orders', 'hold_for_combine'}),
    'gift': frozenset({'add_gift_line', 'require_combined_ship'}),
    'after_sale': frozenset({
        'allow_return', 'deny_return', 'route_return_location', 'refund_mode',
        'require_inspection', 'allow_exchange', 'require_platform_sync',
        'apply_return_fee', 'chargeback_deduction', 'early_refund_on_first_scan',
        'assign_disposition', 'allow_cancel', 'apply_cancel_fee',
    }),
    'redispatch': frozenset({
        'reroute_order', 're_allocate', 'substitute_item', 'reassign_carrier',
        'cancel_and_refund',
    }),
    'settlement': frozenset({
        'attribute_performance', 'split_commission', 'internal_settle',
    }),
    'member_earn': frozenset({'earn_points', 'earn_growth', 'tier_upgrade'}),
    'validate': frozenset({
        'allow_order', 'hold_for_validation', 'reject_order', 'require_approval',
    }),
}

_GROUP_KEYS = ('all', 'any', 'not')
_LEAF_KEYS = frozenset({'field', 'op', 'value'})


def _iter_leaves(node: Any, depth: int, counter: List[int],
                 errors: List[str], path: str) -> None:
    if depth > MAX_DEPTH:
        errors.append('RULE_DEPTH_EXCEEDED')
        return
    if not isinstance(node, Mapping):
        errors.append('RULE_NODE_INVALID')
        return
    groups = [key for key in _GROUP_KEYS if key in node]
    if groups:
        extra = set(node.keys()) - set(_GROUP_KEYS)
        if extra:
            errors.append('RULE_NODE_INVALID')
            return
        for key in groups:
            value = node.get(key)
            if key == 'not':
                _iter_leaves(value, depth + 1, counter, errors, path + '.not')
                continue
            if not isinstance(value, list):
                errors.append('RULE_NODE_INVALID')
                return
            for index, child in enumerate(value):
                _iter_leaves(child, depth + 1, counter, errors,
                             '{0}.{1}[{2}]'.format(path, key, index))
        return
    if set(node.keys()) - _LEAF_KEYS:
        errors.append('RULE_NODE_INVALID')
        return
    if not str(node.get('field') or '').strip() or 'op' not in node:
        errors.append('RULE_NODE_INVALID')
        return
    counter[0] += 1
    if counter[0] > MAX_LEAVES:
        errors.append('RULE_LEAF_LIMIT_EXCEEDED')


def validate_condition(rule_type: str, condition: Any) -> List[str]:
    """校验 condition DSL；返回错误码列表（空列表 = 合法）。"""
    if condition is None:
        return ['RULE_CONDITION_REQUIRED']
    if not isinstance(condition, Mapping):
        return ['RULE_NODE_INVALID']
    if not condition:
        return []  # {} = 恒真兜底
    allowed = CONDITION_FIELDS.get(str(rule_type or ''))
    if allowed is None:
        return ['RULE_TYPE_INVALID']
    errors: List[str] = []
    leaves: List[Mapping] = []

    def _walk(node: Any, depth: int) -> None:
        if depth > MAX_DEPTH:
            errors.append('RULE_DEPTH_EXCEEDED')
            return
        if not isinstance(node, Mapping):
            errors.append('RULE_NODE_INVALID')
            return
        groups = [key for key in _GROUP_KEYS if key in node]
        if groups:
            if set(node.keys()) - set(_GROUP_KEYS):
                errors.append('RULE_NODE_INVALID')
                return
            for key in groups:
                value = node.get(key)
                if key == 'not':
                    _walk(value, depth + 1)
                elif not isinstance(value, list):
                    errors.append('RULE_NODE_INVALID')
                else:
                    for child in value:
                        _walk(child, depth + 1)
            return
        if set(node.keys()) - _LEAF_KEYS:
            errors.append('RULE_NODE_INVALID')
            return
        leaves.append(node)
        if len(leaves) > MAX_LEAVES:
            errors.append('RULE_LEAF_LIMIT_EXCEEDED')

    _walk(condition, 1)
    for leaf in leaves:
        field_name = str(leaf.get('field') or '').strip()
        op = str(leaf.get('op') or '').strip()
        if field_name not in allowed:
            errors.append('RULE_FIELD_NOT_ALLOWED:{0}'.format(field_name))
        if op not in ALLOWED_OPS:
            errors.append('RULE_OP_NOT_ALLOWED:{0}'.format(op))
        value = leaf.get('value')
        if op == 'between':
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                errors.append('RULE_VALUE_INVALID:{0}'.format(field_name))
        if op in ('in', 'not_in'):
            if not isinstance(value, (list, tuple)):
                errors.append('RULE_VALUE_INVALID:{0}'.format(field_name))
    return errors


def validate_action(rule_type: str, action: Any,
                    _allow_batch: bool = True) -> List[str]:
    """校验 action DSL（§4.6）；返回错误码列表。"""
    allowed = ACTION_WHITELIST.get(str(rule_type or ''))
    if allowed is None:
        return ['RULE_TYPE_INVALID']
    if not isinstance(action, Mapping):
        return ['RULE_ACTION_INVALID']
    action_type = str(action.get('type') or '').strip()
    if not action_type:
        return ['RULE_ACTION_INVALID']
    params = action.get('params')
    if params is not None and not isinstance(params, Mapping):
        return ['RULE_ACTION_INVALID']
    if action_type == 'batch':
        if not _allow_batch or rule_type != 'after_sale':
            return ['RULE_ACTION_NOT_ALLOWED:batch']
        nested = (params or {}).get('actions')
        if not isinstance(nested, list) or not nested:
            return ['RULE_ACTION_INVALID']
        errors: List[str] = []
        for item in nested:
            errors.extend(validate_action(rule_type, item, _allow_batch=False))
        return errors
    if allowed is not None and action_type not in allowed:
        return ['RULE_ACTION_NOT_ALLOWED:{0}'.format(action_type)]
    return []


def _leaf_value(node: Mapping, context: Mapping) -> Any:
    field_name = str(node.get('field') or '')
    return context.get(field_name)


def _compare(value: Any, op: str, expected: Any) -> bool:
    if value is None:
        if op == 'eq':
            return expected is None
        if op == 'ne':
            return expected is not None
        if op == 'not_in':
            if isinstance(expected, (list, tuple, set)):
                return None not in expected
            return True
        return False
    if op == 'eq':
        return value == expected
    if op == 'ne':
        return value != expected
    if op == 'in':
        return isinstance(expected, (list, tuple, set)) and value in expected
    if op == 'not_in':
        return not (isinstance(expected, (list, tuple, set)) and value in expected)
    try:
        if op == 'gt':
            return value > expected
        if op == 'gte':
            return value >= expected
        if op == 'lt':
            return value < expected
        if op == 'lte':
            return value <= expected
        if op == 'between':
            if not isinstance(expected, (list, tuple)) or len(expected) != 2:
                return False
            return expected[0] <= value <= expected[1]
    except TypeError:
        return False
    if op == 'contains':
        if isinstance(value, str):
            return str(expected) in value
        if isinstance(value, (list, tuple, set)):
            return expected in value
        return False
    if op == 'prefix':
        return isinstance(value, str) and value.startswith(str(expected))
    return False


def evaluate_condition(condition: Mapping, context: Mapping) -> bool:
    """声明式求值；空 {} = 恒真；缺失字段按 null + fail-closed。"""
    if not condition:
        return True
    if not isinstance(condition, Mapping):
        return False

    def _eval_node(node: Any, depth: int = 1) -> bool:
        if depth > MAX_DEPTH or not isinstance(node, Mapping):
            return False
        group_keys = [key for key in ('all', 'any', 'not') if key in node]
        if group_keys:
            for key in group_keys:
                if key == 'all':
                    items = node.get('all')
                    if not isinstance(items, list) or \
                            not all(_eval_node(item, depth + 1) for item in items):
                        return False
                elif key == 'any':
                    items = node.get('any')
                    if not isinstance(items, list) or \
                            not any(_eval_node(item, depth + 1) for item in items):
                        return False
                else:
                    if _eval_node(node.get('not'), depth + 1):
                        return False
            return True
        value = _leaf_value(node, context)
        return _compare(value, str(node.get('op') or ''), node.get('value'))

    return _eval_node(condition, 1)
