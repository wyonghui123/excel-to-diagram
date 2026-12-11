# -*- coding: utf-8 -*-
"""审批提交 / 撤回处理器注册表（领域侧真源）。

`meta.core.approval_flow` 只保留编排与委托，具体单据 → 处理器的映射放在业务平台层，
避免通用层被具体单据字面量污染；core 在调用时延迟导入本模块（避免循环依赖）。
"""

from typing import Any, Callable, Dict

from meta.core.approval_flow import (
    make_status_withdraw_handler,
    submit_via_bo,
    withdraw_transfer_order,
)
from meta.core.approval_status import STATUS_SUBMITTED

WITHDRAW_HANDLERS: Dict[str, Callable[..., Dict[str, Any]]] = {
    'purchase_order': make_status_withdraw_handler(
        'purchase_order', table_fallback='purchase_orders'),
    'customer_invoice': make_status_withdraw_handler(
        'customer_invoice', table_fallback='customer_invoices',
        has_approval_status=False),
    'vendor_invoice': make_status_withdraw_handler(
        'vendor_invoice', table_fallback='vendor_invoices',
        has_approval_status=False),
    'sales_order': make_status_withdraw_handler(
        'sales_order', table_fallback='sales_orders'),
    'sales_quotation': make_status_withdraw_handler(
        'sales_quotation', table_fallback='sales_quotations'),
    'transfer_order': withdraw_transfer_order,
}

SUBMIT_HANDLERS: Dict[str, Callable[..., Dict[str, Any]]] = {
    # 采购订单 / 销售订单无独立 submit 动作，提交即状态推进
    'purchase_order': submit_via_bo(
        'purchase_order', 'crud_update', {'status': STATUS_SUBMITTED}),
    'sales_order': submit_via_bo(
        'sales_order', 'crud_update', {'status': STATUS_SUBMITTED}),
    'customer_invoice': submit_via_bo('customer_invoice', 'submit'),
    'vendor_invoice': submit_via_bo('vendor_invoice', 'submit'),
    'sales_quotation': submit_via_bo('sales_quotation', 'submit'),
    'transfer_order': submit_via_bo('transfer_order', 'submit'),
    # HCM 假勤：submit 动作由 action_runtime 声明 → attendance_approval_service
    'absence_request': submit_via_bo('absence_request', 'submit'),
    'overtime_request': submit_via_bo('overtime_request', 'submit'),
}