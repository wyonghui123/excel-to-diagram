# -*- coding: utf-8 -*-
"""运费单 BO Action（spec §6:288-292 / §7 D3）。

声明于 `meta/schemas/freight_order.yaml` 的 `action_runtime:` 块，共 5 个：

  · `freight_order.create_from_delivery` —— 发运估算 → draft 计费行（计费来源）
  · `freight_order.rate`                 —— draft → rated（冻结行金额与费率快照）
  · `freight_order.match_invoice`        —— 按 match_key 行级反查并写回引用
  · `freight_order.invoice`              —— rated → invoiced（要求全部行已匹配）
  · `freight_order.close`                —— invoiced → closed（要求全部行已匹配）

全部转服务层执行：禁止走通用状态迁移直改 status，否则金额冻结与被绕过。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import (
    failure as _fail,
    inject_user_context,
    success as _ok,
)
from meta.core.guard_support import is_empty as _blank
from meta.services.freight_order_service import (
    FreightOrderError,
    FreightOrderService,
)

logger = logging.getLogger(__name__)


def _freight_order_id(params: Dict[str, Any]) -> Any:
    return (params.get('freight_order_id') or params.get('id')
            or params.get('freight_no'))


def _set_user_context() -> None:
    return inject_user_context()


def _run(service_call, success_message):
    try:
        result = service_call()
    except FreightOrderError as error:
        return _fail(error.message, error.rule or 'FREIGHT_FAILED')
    return _ok(result, success_message(result))


def create_from_delivery_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：发运事实生成运费单（同一交付单可多次，按趟次拆分）。"""
    _set_user_context()
    params = params or {}
    delivery_id = params.get('delivery_id')
    if _blank(delivery_id):
        return _fail('缺少 delivery_id', 'INVALID_ARGUMENT')
    payload = {key: value for key, value in params.items()
               if key not in ('delivery_id',)}
    service = FreightOrderService()
    return _run(
        lambda: service.create_from_delivery(delivery_id, payload),
        lambda result: '运费单 %s 已生成（来源发运 %s）'
                       % (result.get('freight_no'), result.get('delivery_no')))


def rate_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：计费冻结（行金额之和 → 表头合计）。"""
    _set_user_context()
    params = params or {}
    freight_order_id = _freight_order_id(params)
    if _blank(freight_order_id):
        return _fail('缺少 freight_order_id', 'INVALID_ARGUMENT')
    service = FreightOrderService()
    return _run(
        lambda: service.rate(freight_order_id),
        lambda result: '运费单已计费，合计 %s'
                       % result.get('total_amount'))


def match_invoice_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：发票行 → 计费行反查（只写引用，不回写金额）。"""
    _set_user_context()
    params = params or {}
    if _blank(params.get('match_key')) or _blank(params.get('invoice_line_id')):
        return _fail('缺少 match_key 或 invoice_line_id', 'INVALID_ARGUMENT')
    service = FreightOrderService()
    return _run(
        lambda: service.match_invoice_line(params.get('match_key'),
                                           params.get('invoice_line_id')),
        lambda result: '计费行 %s 已匹配发票行' % result.get('line_id'))


def invoice_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：开票（要求全部计费行已匹配发票）。"""
    _set_user_context()
    params = params or {}
    freight_order_id = _freight_order_id(params)
    if _blank(freight_order_id):
        return _fail('缺少 freight_order_id', 'INVALID_ARGUMENT')
    service = FreightOrderService()
    return _run(
        lambda: service.invoice(freight_order_id),
        lambda result: '运费单已开票')


def close_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：关闭（要求全部计费行已匹配发票）。"""
    _set_user_context()
    params = params or {}
    freight_order_id = _freight_order_id(params)
    if _blank(freight_order_id):
        return _fail('缺少 freight_order_id', 'INVALID_ARGUMENT')
    service = FreightOrderService()
    return _run(
        lambda: service.close(freight_order_id),
        lambda result: '运费单已关闭')