# -*- coding: utf-8 -*-
"""财务交易契约（X3 / D03 / D08 ↔ D01/D02/D03/D08 的唯一通道）。

背景（T8）：金额重算 / 金额回溯属共享能力 X3，但算术实现分属业务域
（SO/PO 金额内核 D01/D02、VI 金额内核 D08、CI 定稿 D08）。X3 若直接
import 这些模块，域轴会出现 X3→业务域的反向静态依赖。

背景（T11）：库存与履约域 D03 的逆向原语 / 内部 ISO 编排需要转调
D08 的客户发票、供应商发票匹配、GR/IR 暂估；改为经本契约运行时解析，
消除 D03→D08 静态 import（D03 写 D08 仅保留 inventory_posting 端口）。

背景（T19）：D08 客户发票的 AR 数量基准 / 所有权转移时点需要 D03 的
跨法人内部购销纯策略（internal_trade_policy，同被 D03 ISO 服务共用）；
改为经本契约运行时解析，消除 D08→D03 静态 import。

本契约用运行时解析（importlib）提供实现，调用方只依赖 L0 契约：
  · 域模块迁移/改名只需改这里；
  · 静态守卫（test_layering_contract）可保证调用方不再新增域 import。

注意：只暴露「实例工厂 + 错误判定 + 纯策略转发」，不复制任何金额公式。
"""
from importlib import import_module

SALES_ORDER_AMOUNT = 'meta.services.sales_order_amount_service'
VENDOR_INVOICE_AMOUNT = 'meta.services.vendor_invoice_amount_service'
PURCHASE_ORDER_GUARD = 'meta.services.purchase_order_guard_service'
CUSTOMER_INVOICE = 'meta.services.customer_invoice_service'
VENDOR_INVOICE_MATCH = 'meta.services.vendor_invoice_match_service'
GRIR_ACCRUAL = 'meta.services.grir_accrual_service'
INTERNAL_TRADE_POLICY = 'meta.services.internal_trade_policy'


def _service(module_name: str, class_name: str, data_source):
    return getattr(import_module(module_name), class_name)(data_source)


def sales_order_amount_service(data_source):
    """销售订单金额内核（D01 实现，只读预览 / 重算）。"""
    return _service(SALES_ORDER_AMOUNT, 'SalesOrderAmountService', data_source)


def vendor_invoice_amount_service(data_source):
    """供应商发票金额内核（D08 实现）。"""
    return _service(VENDOR_INVOICE_AMOUNT, 'VendorInvoiceAmountService', data_source)


def purchase_order_amount_service(data_source):
    """采购订单金额内核（D02 实现，回溯预览用）。"""
    return _service(PURCHASE_ORDER_GUARD, '_PurchaseOrderAmountService', data_source)


def purchase_order_guard_service(data_source):
    """采购订单金额守卫（D02 实现，重算用）。"""
    return _service(PURCHASE_ORDER_GUARD, 'PurchaseOrderGuardService', data_source)


def customer_invoice_service(data_source):
    """客户发票服务（D08 实现，草稿重算 / 行定稿预览）。"""
    return _service(CUSTOMER_INVOICE, 'CustomerInvoiceService', data_source)


def vendor_invoice_match_service(data_source):
    """供应商发票匹配服务（D08 实现，内部 ISO 重算 / 红字边回写）。"""
    return _service(VENDOR_INVOICE_MATCH, 'VendorInvoiceMatchService', data_source)


def grir_accrual_service(data_source):
    """GR/IR 暂估服务（D08 实现，期间冲销批次）。"""
    return _service(GRIR_ACCRUAL, 'GrirAccrualService', data_source)


def customer_invoice_error_types():
    """客户发票异常类型元组（供 except 子句使用）。"""
    return (getattr(import_module(CUSTOMER_INVOICE), 'CustomerInvoiceError'),)


def is_sales_order_amount_error(exc) -> bool:
    """金额不可计算错误判定（SO/PO/VI 内核共用同一异常类型）。"""
    error_cls = getattr(import_module(SALES_ORDER_AMOUNT), 'SalesOrderAmountError')
    return isinstance(exc, error_cls)


def ar_quantity_basis(title_transfer_point=None):
    """AR 开票数量基准（D03 内部购销纯策略，T19 契约化供 D08 使用）。"""
    module = import_module(INTERNAL_TRADE_POLICY)
    return module.ar_quantity_basis(title_transfer_point)


def resolve_title_transfer_point_from_param(
        data_source, *, org_id=None, document_type_id=None,
        line_type_id=None, item_group_id=None):
    """从系统参数解析所有权转移时点（D03 实现，T19 契约化供 D08 使用）。"""
    module = import_module(INTERNAL_TRADE_POLICY)
    return module.resolve_title_transfer_point_from_param(
        data_source, org_id=org_id, document_type_id=document_type_id,
        line_type_id=line_type_id, item_group_id=item_group_id)