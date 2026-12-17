# -*- coding: utf-8 -*-
"""B2C 电商 P0 守卫实现（G-CS-1..4 / 只读保护）。导入即注册到 guard_registry.GUARDS。"""
from __future__ import annotations

from typing import Any, Mapping

from meta.core.coercion import as_int
from meta.core.guard_registry import GuardContext, GuardResult, register

PLATFORM_CODES = frozenset({
    'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs',
    'kuaishou', 'dewu',
})
INTERNAL_EVENTS = frozenset({
    'confirm', 'cancel', 'close', 'ship', 'complete', 'ignore',
})
MIRROR_READONLY_FIELDS = (
    'sales_order_id', 'shop_id', 'external_order_no', 'raw_order_id',
    'external_status', 'external_status_updated_at', 'buyer_id',
    'buyer_nickname', 'buyer_message', 'promised_ship_at', 'is_pre_sale',
    'pre_sale_ship_at', 'ship_deadline_at', 'platform_discount_amount',
    'platform_commission_amount', 'platform_fee_summary', 'invoice_info',
    'address_cipher_ref', 'receiver_name_mask', 'receiver_phone_mask',
    'receiver_address_mask',
)


def validate_status_mapping(value: Any) -> bool:
    if value in (None, ''):
        return True
    if not isinstance(value, Mapping):
        return False
    for external_status, config in value.items():
        if str(external_status).startswith('_'):
            continue
        if not isinstance(config, Mapping):
            return False
        event = str(config.get('internal_event') or '')
        if event and event not in INTERNAL_EVENTS:
            return False
    return True


@register('channel_shop_code_is_platform')
def channel_shop_code_is_platform(ctx: GuardContext) -> GuardResult:
    code = str(ctx.effective_data.get('channel_code') or '')
    if code not in PLATFORM_CODES:
        return GuardResult.fail(
            'channel_code 仅允许平台码子集（G-CS-4）', 'channel_code',
            rule='CHANNEL_CODE_NOT_PLATFORM')
    return GuardResult.pass_()


@register('channel_shop_status_mapping_valid')
def channel_shop_status_mapping_valid(ctx: GuardContext) -> GuardResult:
    value = ctx.effective_data.get('status_mapping')
    if not validate_status_mapping(value):
        return GuardResult.fail(
            'status_mapping 非法或 internal_event 不在白名单（G-CS-2）',
            'status_mapping', rule='CHANNEL_STATUS_MAPPING_INVALID')
    return GuardResult.pass_()


@register('channel_shop_active_requires_connection')
def channel_shop_active_requires_connection(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if str(data.get('status') or 'draft') != 'active':
        return GuardResult.pass_()
    if not as_int(data.get('connection_id')):
        return GuardResult.fail(
            'active 店铺必须配置 connection_id（G-CS-1）', 'connection_id',
            rule='CHANNEL_ACTIVE_REQUIRES_CONNECTION')
    if not as_int(data.get('default_location_id')):
        return GuardResult.fail(
            'active 店铺必须配置 default_location_id（G-CS-1）',
            'default_location_id',
            rule='CHANNEL_ACTIVE_REQUIRES_CONNECTION')
    return GuardResult.pass_()


@register('channel_shop_code_immutable')
def channel_shop_code_immutable(ctx: GuardContext) -> GuardResult:
    old = ctx.old_data or {}
    data = ctx.effective_data
    if old.get('channel_code') and data.get('channel_code') and \
            str(old.get('channel_code')) != str(data.get('channel_code')):
        return GuardResult.fail(
            'channel_code 变更禁止（G-CS-3，需新建店铺）', 'channel_code',
            rule='CHANNEL_CODE_IMMUTABLE')
    if old.get('external_shop_id') and data.get('external_shop_id') and \
            str(old.get('external_shop_id')) != str(data.get('external_shop_id')):
        return GuardResult.fail(
            'external_shop_id 不可复用（G-CS-3）', 'external_shop_id',
            rule='CHANNEL_SHOP_ID_IMMUTABLE')
    return GuardResult.pass_()


@register('channel_event_payload_required')
def channel_event_payload_required(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if data.get('payload') in (None, '') or not data.get('payload_hash'):
        return GuardResult.fail(
            '入站事件必须包含 payload 与 payload_hash', 'payload',
            rule='CHANNEL_EVENT_PAYLOAD_REQUIRED')
    return GuardResult.pass_()


@register('channel_raw_payload_required')
def channel_raw_payload_required(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if data.get('raw_payload') in (None, '') or \
            not data.get('raw_payload_hash') or \
            as_int(data.get('raw_payload_version'), 0) < 1:
        return GuardResult.fail(
            '原始单必须包含 raw_payload / hash / version>=1', 'raw_payload',
            rule='CHANNEL_RAW_PAYLOAD_REQUIRED')
    return GuardResult.pass_()


@register('channel_order_ext_mirror_fields_readonly')
def channel_order_ext_mirror_fields_readonly(ctx: GuardContext) -> GuardResult:
    old = ctx.old_data or {}
    data = ctx.effective_data
    if not old:
        return GuardResult.pass_()
    for field in MIRROR_READONLY_FIELDS:
        if field in data and str(old.get(field)) != str(data.get(field)):
            return GuardResult.fail(
                '渠道订单扩展镜像字段只读（仅 seller_flag/remark 可改）',
                field, rule='CHANNEL_ORDER_EXT_READONLY')
    return GuardResult.pass_()


@register('delivery_restriction_scope_required')
def delivery_restriction_scope_required(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if not str(data.get('region_code') or '').strip() and \
            not as_int(data.get('carrier_id')):
        return GuardResult.fail(
            'region_code 与 carrier_id 至少填一项（G-DR-1）', 'region_code',
            rule='DELIVERY_RESTRICTION_SCOPE_REQUIRED')
    return GuardResult.pass_()


@register('delivery_restriction_carrier_required')
def delivery_restriction_carrier_required(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if str(data.get('restriction_type') or '') == 'carrier_unavailable' and \
            not as_int(data.get('carrier_id')):
        return GuardResult.fail(
            'carrier_unavailable 必须指定 carrier_id（G-DR-1）', 'carrier_id',
            rule='DELIVERY_RESTRICTION_CARRIER_REQUIRED')
    return GuardResult.pass_()


@register('channel_listing_sku_required')
def channel_listing_sku_required(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if not as_int(data.get('shop_id')) or not as_int(data.get('item_id')) or \
            not str(data.get('external_sku_id') or '').strip():
        return GuardResult.fail(
            'channel_listing 需要 shop_id + item_id + external_sku_id',
            'external_sku_id', rule='CHANNEL_LISTING_SKU_REQUIRED')
    return GuardResult.pass_()


CHANNEL_AFTER_SALE_READONLY_FIELDS = (
    'shop_id', 'external_after_sale_no', 'sales_order_id', 'external_order_no',
    'after_sale_type', 'status', 'external_status', 'reason_code',
    'reason_text', 'applied_amount', 'actual_refund_amount', 'items_mapping',
    'platform_deadline_at', 'internal_return_order_id',
    'internal_exchange_order_id', 'refund_request_ref', 'return_tracking_no',
    'return_shipped_at', 'return_received_at', 'platform_evidence_refs',
    'raw_payload_ref', 'last_synced_at',
)


@register('channel_after_sale_mirror_fields_readonly')
def channel_after_sale_mirror_fields_readonly(ctx: GuardContext) -> GuardResult:
    old = ctx.old_data or {}
    data = ctx.effective_data
    if not old:
        return GuardResult.pass_()
    for field in CHANNEL_AFTER_SALE_READONLY_FIELDS:
        if field in data and str(old.get(field)) != str(data.get(field)):
            return GuardResult.fail(
                '平台售后镜像/内部引用字段只读（G-CA-3）',
                field, rule='CHANNEL_AFTER_SALE_READONLY')
    return GuardResult.pass_()


@register('channel_after_sale_amount_required')
def channel_after_sale_amount_required(ctx: GuardContext) -> GuardResult:
    data = ctx.effective_data
    if not as_int(data.get('shop_id')) or \
            not str(data.get('external_after_sale_no') or '').strip() or \
            not str(data.get('external_order_no') or '').strip() or \
            not str(data.get('after_sale_type') or '').strip():
        return GuardResult.fail(
            'channel_after_sale 需要 shop_id/external_after_sale_no/'
            'external_order_no/after_sale_type', 'external_after_sale_no',
            rule='CHANNEL_AFTER_SALE_FIELDS_REQUIRED')
    for field in ('applied_amount', 'actual_refund_amount'):
        value = data.get(field)
        if value is not None and float(value) < 0:
            return GuardResult.fail(
                '售后金额不能为负数（G-CA-2）', field,
                rule='CHANNEL_AFTER_SALE_AMOUNT_NEGATIVE')
    return GuardResult.pass_()
