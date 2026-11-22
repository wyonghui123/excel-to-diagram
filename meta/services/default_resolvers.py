# -*- coding: utf-8 -*-
"""[DP-03 2026-11-22] 领域默认值来源注册。

声明（YAML `defaults:`）只描述「字段 ← 来源 ← 触发器」；
来源算法保留在这里，复用既有服务，不在 YAML 里写表达式。

导入本模块即完成注册；`meta/api/bo_api.py` 在模块顶部导入以触发。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Mapping

from meta.core.defaults_resolver import register_resolver

logger = logging.getLogger(__name__)

#: 商务默认值字段 → 单据类型控制参数键（解析链最后一段兜底）
CONTROL_DEFAULT_KEYS = {
    'payment_term_id': 'default_payment_term',
    'incoterm_code': 'default_incoterm',
}


def _control_defaults(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """单据类型控制参数兜底；解析失败返回空字典（不阻断保存）。"""
    try:
        from meta.services.control_parameter_service import (
            get_control_parameter_resolver,
        )
        return get_control_parameter_resolver().resolve_many(
            list(CONTROL_DEFAULT_KEYS.values()),
            {
                'org_id': payload.get('sales_org_id'),
                'document_type_id': payload.get('document_type_id'),
            },
            domain='sales')
    except Exception as exc:  # noqa: BLE001 - 主数据异常降级为不补默认
        logger.warning('[defaults] 控制参数兜底失败（不阻断保存）: %s', exc)
        return {}


@register_resolver('customer_sales_org')
def resolve_customer_sales_org(payload: Mapping[str, Any], data_source: Any) -> Dict[str, Any]:
    """客户 + 销售组织默认值；仍为空的字段用单据类型控制参数兜底。"""
    from meta.services.customer_sales_org_service import (
        ORDER_DEFAULT_FIELDS, CustomerSalesOrgService,
    )
    values = CustomerSalesOrgService(data_source).resolve(
        payload.get('customer_account_id'), payload.get('sales_org_id'),
        fields=ORDER_DEFAULT_FIELDS) or {}
    values = dict(values)
    wanted = [f for f in ORDER_DEFAULT_FIELDS if values.get(f) in (None, '')]
    if wanted:
        fallback = _control_defaults(payload)
        for field in wanted:
            value = fallback.get(CONTROL_DEFAULT_KEYS.get(field))
            if value not in (None, ''):
                values[field] = value
    return values


@register_resolver('party_address')
def resolve_party_address(payload: Mapping[str, Any], data_source: Any) -> Dict[str, Any]:
    """按客户 / 送达方 / 收票方带出收货与收票地址。"""
    from meta.services.party_address_service import ADDRESS_FIELDS, PartyAddressService
    resolved = PartyAddressService(data_source).resolve(dict(payload)) or {}
    return {field: resolved.get(field) for field in ADDRESS_FIELDS
            if resolved.get(field) not in (None, '')}


@register_resolver('salesperson')
def resolve_salesperson(payload: Mapping[str, Any], data_source: Any) -> Dict[str, Any]:
    """按客户 / 销售组织 / 基准日带出主销售员。"""
    from meta.services.salesperson_service import SalespersonService
    value = SalespersonService(data_source).resolve(
        payload.get('customer_account_id'), payload.get('sales_org_id'),
        payload.get('price_date'))
    return {'salesperson_id': value} if value not in (None, '') else {}


@register_resolver('vendor_payment_term')
def resolve_vendor_payment_term(payload: Mapping[str, Any],
                                data_source: Any) -> Dict[str, Any]:
    """PO 锚点 → 供应商档案默认付款条件。"""
    from meta.services.vendor_payment_term_service import VendorPaymentTermService
    value = VendorPaymentTermService(data_source).resolve(
        payload.get('supplier_account_id'), payload.get('lines') or [])
    return {'payment_term_id': value} if value not in (None, '') else {}


@register_resolver('exchange_rate_date')
def resolve_exchange_rate_date(payload: Mapping[str, Any],
                               data_source: Any) -> Dict[str, Any]:
    """存在折算（rate != 1）时汇率日期默认取订单日期。"""
    rate = payload.get('exchange_rate')
    if rate in (None, ''):
        return {}
    try:
        if float(rate) == 1:
            return {}
    except (TypeError, ValueError):
        return {}
    order_date = payload.get('order_date')
    return {'exchange_rate_date': order_date} if order_date else {}


@register_resolver('shipment_from_order')
def resolve_shipment_from_order(payload: Mapping[str, Any],
                                data_source: Any) -> Dict[str, Any]:
    """[DP-10] 交货单抬头默认值：销售订单头 + 计划行。

    收货方/收货地址取源单快照；发货库位取首行计划库位；计划发运日取
    各行最早承诺日。源单/源单行由 ShipmentService 经 `extra_context` 传入。
    """
    order = payload.get('_source_order') or {}
    lines = payload.get('_source_lines') or []
    values: Dict[str, Any] = {}
    for field in ('ship_to_party_id', 'ship_to_address_text'):
        if order.get(field) not in (None, ''):
            values[field] = order[field]

    schedules = [(item or {}).get('schedule') or {} for item in lines
                 if isinstance(item, Mapping)]
    if schedules:
        location = schedules[0].get('plant_location_id')
        if location not in (None, ''):
            values['ship_from_location_id'] = location
        dates = [item.get('promised_date') for item in schedules
                 if item.get('promised_date') not in (None, '')]
        if dates:
            values['planned_ship_date'] = min(dates)
    return values


@register_resolver('receipt_from_order')
def resolve_receipt_from_order(payload: Mapping[str, Any],
                               data_source: Any) -> Dict[str, Any]:
    """[DP-10] 收货单抬头默认值：采购订单头字段快照。

    库存组织的推导（需查组织职能）仍留在 ReceiptService，不放进声明层。
    """
    order = payload.get('_source_order') or {}
    fields = ('org_id', 'purchase_org_id', 'supplier_party_id',
              'project_id', 'deliver_to_location_id')
    return {field: order[field] for field in fields
            if order.get(field) not in (None, '')}
