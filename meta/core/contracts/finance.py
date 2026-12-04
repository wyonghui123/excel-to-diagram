# -*- coding: utf-8 -*-
"""财务金额契约（X3 ↔ D01/D02/D08 的唯一通道）。

背景（T8）：金额重算 / 金额回溯属共享能力 X3，但算术实现分属业务域
（SO/PO 金额内核 D01/D02、VI 金额内核 D08、CI 定稿 D08）。X3 若直接
import 这些模块，域轴会出现 X3→业务域的反向静态依赖。

本契约用运行时解析（importlib）提供实现，调用方（X3）只依赖 L0 契约：
  · 域模块迁移/改名只需改这里；
  · 静态守卫（test_layering_contract）可保证 X3 不再新增域 import。

注意：只暴露「实例工厂 + 错误判定」，不复制任何金额公式。
"""
from importlib import import_module

SALES_ORDER_AMOUNT = 'meta.services.sales_order_amount_service'
VENDOR_INVOICE_AMOUNT = 'meta.services.vendor_invoice_amount_service'
PURCHASE_ORDER_GUARD = 'meta.services.purchase_order_guard_service'
CUSTOMER_INVOICE = 'meta.services.customer_invoice_service'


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


def is_sales_order_amount_error(exc) -> bool:
    """金额不可计算错误判定（SO/PO/VI 内核共用同一异常类型）。"""
    error_cls = getattr(import_module(SALES_ORDER_AMOUNT), 'SalesOrderAmountError')
    return isinstance(exc, error_cls)