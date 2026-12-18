# -*- coding: utf-8 -*-
"""[DP-03 2026-11-22] 领域默认值来源注册。

声明（YAML `defaults:`）只描述「字段 ← 来源 ← 触发器」；
来源算法保留在这里，复用既有服务，不在 YAML 里写表达式。

导入本模块即完成注册；`meta/api/bo_api.py` 在模块顶部导入以触发。
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Mapping

from meta.core.defaults_resolver import apply_defaults, register_resolver

logger = logging.getLogger(__name__)

#: `items.item_type` → 行类型 code（报价行类型推导，静态映射不建确定表）
ITEM_TYPE_LINE_CODES = {
    'goods': 'SQL_STD',
    'service': 'SQL_SVC',
}

#: 商务默认值字段 → 单据类型控制参数键（解析链最后一段兜底）
CONTROL_DEFAULT_KEYS = {
    'payment_term_id': 'default_payment_term',
    'incoterm_code': 'default_incoterm',
}


def _control_defaults(payload: Mapping[str, Any],
                      data_source: Any = None) -> Dict[str, Any]:
    """单据类型控制参数兜底；解析失败返回空字典（不阻断保存）。

    维度含 `line_type_id`：行级控制参数按行类型细化，缺该维度会漏命中。
    """
    try:
        from meta.services.control_parameter_service import (
            ControlParameterResolver,
            get_control_parameter_resolver,
        )
        resolver = get_control_parameter_resolver()
        if (data_source is not None
                and isinstance(resolver, ControlParameterResolver)):
            resolver = ControlParameterResolver(data_source)
        dims = {
            'org_id': payload.get('sales_org_id'),
            'document_type_id': payload.get('document_type_id'),
        }
        if payload.get('line_type_id') not in (None, ''):
            dims['line_type_id'] = payload.get('line_type_id')
        return resolver.resolve_many(
            list(CONTROL_DEFAULT_KEYS.values()), dims, domain='sales')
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
        fallback = _control_defaults(payload, data_source)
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


# ---------------------------------------------------------------------------
# [CAP-11] 类型 / 来源单据驱动的默认值（守卫声明层共用）
# ---------------------------------------------------------------------------

def _one_row(data_source: Any, sql: str, params: list):
    """执行单行查询；数据源异常或空结果返回 None。"""
    try:
        rows = data_source.query(sql, params) or []
    except Exception:  # noqa: BLE001 - 默认值解析失败不阻断保存
        return None
    return rows[0] if rows else None


def _as_date(value: Any):
    """date / datetime / 'YYYY-MM-DD...' → date；无法解析返回 None。"""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip()[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _copy(source: Mapping[str, Any], fields) -> Dict[str, Any]:
    """按字段白名单从来源记录取值，跳过空值（空值判定交给 only_if_empty）。"""
    return {field: source[field] for field in fields
            if source.get(field) not in (None, '')}


def apply_grouped_defaults(object_type: str, data: Mapping[str, Any],
                           data_source: Any, group: str,
                           extra_context: Mapping[str, Any] = None,
                           ) -> Dict[str, Any]:
    """按 YAML `defaults` 指定 group 应用默认值；返回完整结果，不改入参。"""
    from meta.services.state_rule_meta import get_meta_object
    payload = dict(data or {})
    try:
        meta_obj = get_meta_object(object_type)
    except Exception as exc:  # noqa: BLE001 - 元数据异常降级为不补默认
        logger.warning('[defaults] 取元数据失败 %s: %s', object_type, exc)
        return payload
    if meta_obj is None:
        return payload
    return apply_defaults(meta_obj, payload, mode='create',
                          data_source=data_source,
                          extra_context=extra_context or {}, group=group)


def diff_defaults(original: Mapping[str, Any],
                  resolved: Mapping[str, Any]) -> Dict[str, Any]:
    """只返回本次新增 / 变更的字段（供守卫按增量合并到写入参数）。"""
    base = dict(original or {})
    return {key: value for key, value in (resolved or {}).items()
            if base.get(key) != value}


@register_resolver('quotation_header')
def resolve_quotation_header(payload: Mapping[str, Any],
                             data_source: Any) -> Dict[str, Any]:
    """报价单抬头：报价日 / 有效期 / 定价日（沿用控制参数有效期天数）。"""
    today = _as_date(payload.get('_today')) or date.today()
    try:
        days = int(payload.get('_validity_days'))
    except (TypeError, ValueError):
        days = 30
    if days <= 0:
        days = 30
    quote_date = _as_date(payload.get('quote_date')) or today
    quote_text = quote_date.strftime('%Y-%m-%d')
    return {
        'quote_date': quote_text,
        'valid_to': (quote_date + timedelta(days=days)).strftime('%Y-%m-%d'),
        'price_date': quote_text,
    }


@register_resolver('quotation_line_type')
def resolve_quotation_line_type(payload: Mapping[str, Any],
                                data_source: Any) -> Dict[str, Any]:
    """报价行类型：显式 → 物料类型映射（SQL_STD/SQL_SVC）→ 抬头 default_type_id。"""
    if payload.get('line_type_id') not in (None, ''):
        return {'line_type_id': payload.get('line_type_id')}

    quote = payload.get('_quote') or {}
    item_id = payload.get('item_id')
    if item_id not in (None, ''):
        item = _one_row(data_source, 'SELECT item_type FROM items WHERE id = ?',
                        [item_id])
        code = ITEM_TYPE_LINE_CODES.get((item or {}).get('item_type'))
        if code:
            row = _one_row(
                data_source,
                'SELECT id FROM type_definitions '
                'WHERE scope_bo = ? AND level = ? AND code = ?',
                ['sales_quotation', 'line', code])
            if row and row.get('id') is not None:
                return {'line_type_id': row['id']}

    document_type_id = quote.get('document_type_id')
    if document_type_id not in (None, ''):
        header_type = _one_row(
            data_source,
            'SELECT level, default_type_id FROM type_definitions WHERE id = ?',
            [document_type_id])
        if (header_type or {}).get('level') == 'header':
            value = header_type.get('default_type_id')
            if value not in (None, ''):
                return {'line_type_id': value}
    return {}


@register_resolver('quotation_line_text_qty')
def resolve_quotation_line_text_qty(payload: Mapping[str, Any],
                                    data_source: Any) -> Dict[str, Any]:
    """文本行不计量：qty 缺省补 1（不参与金额）。"""
    line_type_id = payload.get('line_type_id')
    if line_type_id in (None, ''):
        return {}
    row = _one_row(data_source,
                   'SELECT line_category FROM type_definitions WHERE id = ?',
                   [line_type_id])
    return {'qty': 1} if (row or {}).get('line_category') == 'text' else {}


@register_resolver('sales_contract_header')
def resolve_sales_contract_header(payload: Mapping[str, Any],
                                  data_source: Any) -> Dict[str, Any]:
    """销售合同 → 销售订单抬头：付款条件。"""
    return _copy(payload.get('_contract') or {}, ('payment_term_id',))


@register_resolver('sales_contract_line')
def resolve_sales_contract_line(payload: Mapping[str, Any],
                                data_source: Any) -> Dict[str, Any]:
    """销售合同行 → 销售订单行：价格 / 税 / 计量快照。"""
    return _copy(payload.get('_contract_line') or {},
                 ('unit_price', 'tax_code_id', 'tax_rate_percent', 'uom_id'))


@register_resolver('purchase_contract_header')
def resolve_purchase_contract_header(payload: Mapping[str, Any],
                                     data_source: Any) -> Dict[str, Any]:
    """采购合同 → 采购订单抬头：商务条款快照。"""
    return _copy(payload.get('_contract') or {},
                 ('payment_term_id', 'incoterm_code', 'currency_id',
                  'supplier_party_id', 'purchase_org_id',
                  'purchase_legal_entity_id', 'org_id'))


@register_resolver('purchase_contract_line')
def resolve_purchase_contract_line(payload: Mapping[str, Any],
                                   data_source: Any) -> Dict[str, Any]:
    """采购合同行 → 采购订单行：单位 / 税 / 服务字段 + 价格阶梯。"""
    line = payload.get('_contract_line') or {}
    values = _copy(line, ('uom_id', 'unit_price', 'tax_code_id',
                          'tax_rate_percent', 'service_acceptance_required',
                          'service_start_date', 'service_end_date'))
    tier_price = payload.get('_tier_price')
    if tier_price is not None and payload.get('unit_price') in (None, ''):
        values['unit_price'] = tier_price
        values['price_source'] = 'rate_table'
    return values


@register_resolver('item_line_defaults')
def resolve_item_line_defaults(payload: Mapping[str, Any],
                               data_source: Any) -> Dict[str, Any]:
    """销售订单行：按物料属性补默认单位；服务物料补服务字段。"""
    item = payload.get('_item') or {}
    values: Dict[str, Any] = {}
    uom = item.get('sales_uom') or item.get('base_uom')
    if uom not in (None, ''):
        values['uom_id'] = uom
    if item.get('item_type') == 'service':
        for field, key in (('billing_method', 'billing_method_default'),
                           ('required_resource_type', 'required_resource_type'),
                           ('service_duration', 'standard_duration'),
                           ('duration_type', 'duration_type')):
            if item.get(key) not in (None, ''):
                values[field] = item[key]
    return values


@register_resolver('return_line_ref')
def resolve_return_line_ref(payload: Mapping[str, Any],
                            data_source: Any) -> Dict[str, Any]:
    """销售退货行：按原行补 item / 描述 / 单位 / 税码快照。"""
    ref = payload.get('_reference_line') or {}
    fields = ('item_id', 'customer_item_code', 'description', 'uom_id',
              'tax_code_id')
    return _copy(ref, fields)
