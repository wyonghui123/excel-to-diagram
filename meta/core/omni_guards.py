# -*- coding: utf-8 -*-
"""全渠道（O1）守卫实现 — 导入即注册到 guard_registry.GUARDS。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.2 / §2.3 / §2.4.1
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from meta.core.coercion import as_float, as_int
from meta.core.guard_registry import GuardContext, GuardResult, register
from meta.core.omni_rules_dsl import (
    validate_action, validate_condition, RULE_TYPES, CHANNELS,
)

_FALSE_LITERALS = frozenset({'0', 'false', 'no', 'n', 'off', ''})


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _is_true(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() not in _FALSE_LITERALS


def _query_row(ctx: GuardContext, sql: str, params: Sequence[Any]):
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 精简夹具缺表 fail-open
        return None
    return rows[0] if rows else {}


def _validate_profile(ctx: GuardContext, data: Mapping) -> GuardResult:
    location_id = _to_int(data.get('location_id'))
    org_id = _to_int(data.get('org_id'))
    if location_id and org_id:
        row = _query_row(
            ctx,
            'SELECT id, org_id, status FROM locations WHERE id = ?',
            [location_id],
        )
        if row:
            loc_org = _to_int(row.get('org_id'))
            if loc_org and loc_org != org_id:
                return GuardResult.fail(
                    '档案组织与 location.org_id 不一致（G-LFP-1）', 'org_id',
                    rule='OMNI_ORG_SCOPE_MISMATCH')
            if str(row.get('status') or '') != 'active' and \
                    str(data.get('status') or 'active') == 'active':
                return GuardResult.fail(
                    'location 非 active，不可启用履约档案（G-LFP-1）', 'location_id',
                    rule='OMNI_LOCATION_INACTIVE')

    ownership = str(data.get('ownership_type') or 'direct')
    share_policy = str(data.get('share_policy') or 'excluded')
    if share_policy == 'shared' and ownership in (
            'franchise', 'consignment', 'agency'):
        return GuardResult.fail(
            '加盟/寄售/代理门店不可声明 share_policy=shared（G-LFP-2）',
            'share_policy', rule='OMNI_SHARE_OWNERSHIP_FORBIDDEN')

    bopis = _is_true(data.get('is_bopis_enabled'))
    curbside = _is_true(data.get('is_curbside_enabled'))
    instant = _is_true(data.get('is_instant_delivery_enabled'))
    ship_from_store = _is_true(data.get('is_ship_from_store_enabled'))
    if curbside and not bopis:
        return GuardResult.fail(
            'curbside_enabled=true 需 bopis_enabled=true（G-LFP-3）',
            'is_curbside_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')
    if instant and not ship_from_store:
        return GuardResult.fail(
            'instant_delivery_enabled=true 需 ship_from_store_enabled=true（G-LFP-3）',
            'is_instant_delivery_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')

    handling = _to_int(data.get('handling_time_minutes'))
    if handling < 0:
        return GuardResult.fail(
            'handling_time_minutes 不可为负（G-LFP-4）',
            'handling_time_minutes', rule='OMNI_CAPACITY_NEGATIVE')
    capacity = data.get('daily_capacity_qty')
    max_open = data.get('max_open_orders')
    if capacity is not None and _to_int(capacity) < 0:
        return GuardResult.fail(
            'daily_capacity_qty 不可为负（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    if max_open is not None and _to_int(max_open) < 0:
        return GuardResult.fail(
            'max_open_orders 不可为负（G-LFP-4）',
            'max_open_orders', rule='OMNI_CAPACITY_NEGATIVE')
    if capacity is not None and max_open is not None and \
            _to_int(capacity) == 0 and _to_int(max_open) == 0:
        return GuardResult.fail(
            'daily_capacity_qty 与 max_open_orders 不可同时为 0（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    return GuardResult.pass_()


@register('omni_profile_location_org_matches')
def omni_profile_location_org_matches(ctx: GuardContext) -> GuardResult:
    """G-LFP-1：档案 org_id 必须与 location.org_id 一致；启用时 location 必须 active。"""
    return _validate_profile(ctx, ctx.effective_data)


@register('omni_profile_share_policy_ownership')
def omni_profile_share_policy_ownership(ctx: GuardContext) -> GuardResult:
    """G-LFP-2：加盟/寄售/代理不可 shared。"""
    data = ctx.effective_data
    ownership = str(data.get('ownership_type') or 'direct')
    share_policy = str(data.get('share_policy') or 'excluded')
    if share_policy == 'shared' and ownership in (
            'franchise', 'consignment', 'agency'):
        return GuardResult.fail(
            '加盟/寄售/代理门店不可声明 share_policy=shared（G-LFP-2）',
            'share_policy', rule='OMNI_SHARE_OWNERSHIP_FORBIDDEN')
    return GuardResult.pass_()


@register('omni_profile_capability_dependency')
def omni_profile_capability_dependency(ctx: GuardContext) -> GuardResult:
    """G-LFP-3：能力依赖（curbside ⇒ bopis；instant ⇒ ship_from_store）。"""
    data = ctx.effective_data
    if _is_true(data.get('is_curbside_enabled')) and \
            not _is_true(data.get('is_bopis_enabled')):
        return GuardResult.fail(
            'curbside_enabled=true 需 bopis_enabled=true（G-LFP-3）',
            'is_curbside_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')
    if _is_true(data.get('is_instant_delivery_enabled')) and \
            not _is_true(data.get('is_ship_from_store_enabled')):
        return GuardResult.fail(
            'instant_delivery_enabled=true 需 ship_from_store_enabled=true（G-LFP-3）',
            'is_instant_delivery_enabled', rule='OMNI_CAPABILITY_DEPENDENCY')
    return GuardResult.pass_()


@register('omni_profile_capacity_nonnegative')
def omni_profile_capacity_nonnegative(ctx: GuardContext) -> GuardResult:
    """G-LFP-4：产能/时长/在办上限非负；capacity 与 max_open 不可同时为 0。"""
    data = ctx.effective_data
    if _to_int(data.get('handling_time_minutes')) < 0:
        return GuardResult.fail(
            'handling_time_minutes 不可为负（G-LFP-4）',
            'handling_time_minutes', rule='OMNI_CAPACITY_NEGATIVE')
    capacity = data.get('daily_capacity_qty')
    max_open = data.get('max_open_orders')
    if capacity is not None and _to_int(capacity) < 0:
        return GuardResult.fail(
            'daily_capacity_qty 不可为负（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    if max_open is not None and _to_int(max_open) < 0:
        return GuardResult.fail(
            'max_open_orders 不可为负（G-LFP-4）',
            'max_open_orders', rule='OMNI_CAPACITY_NEGATIVE')
    if capacity is not None and max_open is not None and \
            _to_int(capacity) == 0 and _to_int(max_open) == 0:
        return GuardResult.fail(
            'daily_capacity_qty 与 max_open_orders 不可同时为 0（G-LFP-4）',
            'daily_capacity_qty', rule='OMNI_CAPACITY_NEGATIVE')
    return GuardResult.pass_()


_POLICY_PARAM_FIELDS = (
    'display_lock_qty', 'display_lock_ratio', 'safety_buffer_qty',
    'safety_buffer_ratio', 'safety_buffer_days', 'sellable_ratio',
    'sync_buffer_qty', 'off_shelf_threshold_qty', 'soft_lock_ttl_minutes',
    'is_offline_priority',
)
_RATIO_FIELDS = ('display_lock_ratio', 'safety_buffer_ratio', 'sellable_ratio')


def _validate_inventory_policy(data: Mapping) -> GuardResult:
    if _to_int(data.get('item_id')) and _to_int(data.get('category_id')):
        return GuardResult.fail(
            'item_id 与 category_id 不可同时填写（G-IP-1）', 'category_id',
            rule='OMNI_POLICY_SCOPE_CONFLICT')
    if _to_int(data.get('location_id')) and _to_int(data.get('location_group_id')):
        return GuardResult.fail(
            'location_id 与 location_group_id 不可同时填写（G-IP-1）',
            'location_group_id', rule='OMNI_POLICY_SCOPE_CONFLICT')
    if str(data.get('channel') or 'all') not in CHANNELS:
        return GuardResult.fail(
            'channel 不合法（G-IP-3）', 'channel', rule='OMNI_POLICY_CHANNEL_INVALID')
    if str(data.get('channel') or 'all') == 'b2b' and (
            _to_int(data.get('location_id')) or _to_int(data.get('location_group_id'))):
        return GuardResult.fail(
            'channel=b2b 不允许配置门店/地点组维度（G-IP-3）', 'location_id',
            rule='OMNI_POLICY_CHANNEL_LOCATION')
    has_param = any(data.get(name) is not None for name in _POLICY_PARAM_FIELDS)
    if not has_param:
        return GuardResult.fail(
            '库存策略至少需要一个有效数值参数（G-IP-2）', 'display_lock_qty',
            rule='OMNI_POLICY_PARAMS_EMPTY')
    for name in _RATIO_FIELDS:
        raw = data.get(name)
        if raw is None:
            continue
        value = as_float(raw, default=-1.0)
        if value < 0 or value > 1:
            return GuardResult.fail(
                '{0} 必须在 [0,1]（G-IP-2）'.format(name), name,
                rule='OMNI_POLICY_RATIO_RANGE')
    for name in ('display_lock_qty', 'safety_buffer_qty', 'safety_buffer_days',
                 'sync_buffer_qty', 'off_shelf_threshold_qty'):
        raw = data.get(name)
        if raw is not None and as_float(raw, default=-1.0) < 0:
            return GuardResult.fail(
                '{0} 不可为负（G-IP-2）'.format(name), name,
                rule='OMNI_POLICY_NEGATIVE')
    ttl = data.get('soft_lock_ttl_minutes')
    if ttl is not None and not (1 <= _to_int(ttl) <= 1440):
        return GuardResult.fail(
            'soft_lock_ttl_minutes 必须在 1–1440（G-IP-2）', 'soft_lock_ttl_minutes',
            rule='OMNI_POLICY_TTL_RANGE')
    return GuardResult.pass_()


@register('omni_inventory_policy_scope_exclusive')
def omni_inventory_policy_scope_exclusive(ctx: GuardContext) -> GuardResult:
    """G-IP-1：item/category 互斥；location/location_group 互斥。"""
    data = ctx.effective_data
    if _to_int(data.get('item_id')) and _to_int(data.get('category_id')):
        return GuardResult.fail(
            'item_id 与 category_id 不可同时填写（G-IP-1）', 'category_id',
            rule='OMNI_POLICY_SCOPE_CONFLICT')
    if _to_int(data.get('location_id')) and _to_int(data.get('location_group_id')):
        return GuardResult.fail(
            'location_id 与 location_group_id 不可同时填写（G-IP-1）',
            'location_group_id', rule='OMNI_POLICY_SCOPE_CONFLICT')
    return GuardResult.pass_()


@register('omni_inventory_policy_params_present')
def omni_inventory_policy_params_present(ctx: GuardContext) -> GuardResult:
    """G-IP-2：至少一个参数；比例 ∈ [0,1]；TTL ∈ [1,1440]。"""
    return _validate_inventory_policy(ctx.effective_data)


@register('omni_inventory_policy_channel_location')
def omni_inventory_policy_channel_location(ctx: GuardContext) -> GuardResult:
    """G-IP-3：b2b 不允许门店/地点组维度。"""
    data = ctx.effective_data
    if str(data.get('channel') or 'all') == 'b2b' and (
            _to_int(data.get('location_id')) or _to_int(data.get('location_group_id'))):
        return GuardResult.fail(
            'channel=b2b 不允许配置门店/地点组维度（G-IP-3）', 'location_id',
            rule='OMNI_POLICY_CHANNEL_LOCATION')
    return GuardResult.pass_()


@register('omni_rule_condition_fields_allowed')
def omni_rule_condition_fields_allowed(ctx: GuardContext) -> GuardResult:
    """G-OPR-1：condition 字段/操作符必须在 rule_type 白名单内。"""
    data = ctx.effective_data
    rule_type = str(data.get('rule_type') or '')
    if rule_type not in RULE_TYPES:
        return GuardResult.fail(
            'rule_type 不合法', 'rule_type', rule='RULE_TYPE_INVALID')
    errors = validate_condition(rule_type, data.get('condition'))
    if errors:
        return GuardResult.fail(
            'condition 非法：{0}'.format(','.join(errors[:5])), 'condition',
            rule=errors[0])
    return GuardResult.pass_()


@register('omni_rule_action_type_allowed')
def omni_rule_action_type_allowed(ctx: GuardContext) -> GuardResult:
    """G-OPR-2：action.type 必须在 rule_type 动作白名单内。"""
    data = ctx.effective_data
    rule_type = str(data.get('rule_type') or '')
    errors = validate_action(rule_type, data.get('action'))
    if errors:
        return GuardResult.fail(
            'action 非法：{0}'.format(','.join(errors[:5])), 'action',
            rule=errors[0])
    return GuardResult.pass_()


@register('omni_rule_key_immutable_version')
def omni_rule_key_immutable_version(ctx: GuardContext) -> GuardResult:
    """G-OPR-3：rule_key 不可修改；version 必须递增。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    if old:
        if old.get('rule_key') and data.get('rule_key') and \
                str(old.get('rule_key')) != str(data.get('rule_key')):
            return GuardResult.fail(
                'rule_key 不可修改（G-OPR-3）', 'rule_key',
                rule='OMNI_RULE_KEY_IMMUTABLE')
        old_version = _to_int(old.get('version')) or 1
        new_version = _to_int(data.get('version'))
        if new_version and new_version <= old_version:
            return GuardResult.fail(
                '修改规则必须 version+1（G-OPR-3）', 'version',
                rule='OMNI_RULE_VERSION_STALE')
    return GuardResult.pass_()
