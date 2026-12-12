# -*- coding: utf-8 -*-
"""销售发票服务 —— S8 Wave A：发货开票 + 手工开票 + 过账 + 红冲。

依据:
  docs/specs/s8-customer-invoice-wave-a/spec.md §5
  docs/specs/spec-sales-order-billing-object-model-2026-11-07.md §4-§11 / §30 / §31

口径:
  · 行来源：shipment（发货行）/ sales_order（订单行）/ manual / billing_schedule
    （开票计划期次）/ service_confirmation（已兑现服务期次）；手工新增行仍按
    行来源策略（customer_invoice.yaml `line_source_policy`）校验。
  · 订单行 billing_relevance 必须是 delivery（发货/订单量路径）或 plan
    （期次路径）；不匹配返回 INVOICE_SOURCE_MISMATCH /
    INVOICE_RELEVANCE_NOT_PLAN。
  · 金额由服务层计算并落快照：净额 / 税额 / 价税合计统一按**币种精度**
    （currencies.decimal_places）在落库边界舍入一次；税方向取
    tax_codes.rounding（缺省 half-up），中间金额保留全精度（禁固定 4 位）。
  · 过账是唯一副作用入口：生成期次（尾差归最后一期，Σ=gross）、
    条件回写 billed_qty/billed_amount、写 doc_flow 边、派生 billing_status。
  · 红冲生成红字发票（负数量/负金额、无期次），回滚 billed、取消原期次。
  · 事务边界由调用方控制（与 shipment_service 同构）；服务自带 _atomic 包裹，
    嵌套调用时数据源 transaction() 透传。

覆写 `_load_*` / `_write_*` 即可注入测试数据。
"""


import logging
from typing import Any, Dict

from meta.core.data_access import atomic as _atomic
from meta.services.customer_invoice.constants import (
    HEADER_TABLE,
    LINE_TABLE,
    SCHEDULE_TABLE,
    SHIPMENT_TABLE,
    SHIPMENT_LINE_TABLE,
    ORDER_TABLE,
    ORDER_LINE_TABLE,
    ORDER_SCHEDULE_TABLE,
    PAYMENT_TERM_TABLE,
    PAYMENT_TERM_LINE_TABLE,
    TYPE_TABLE,
    ALLOCATION_TABLE,
    SCOPE_BO,
    STATUS_DRAFT,
    STATUS_SUBMITTED,
    STATUS_POSTED,
    STATUS_CANCELLED,
    STATUS_REVERSED,
    STATUSES,
    DOCUMENT_CATEGORY_INVOICE,
    DOCUMENT_CATEGORY_CREDIT_MEMO,
    DOCUMENT_CATEGORY_DEBIT_MEMO,
    DOCUMENT_CATEGORY_CANCELLATION,
    DOCUMENT_CATEGORIES,
    SOURCE_SHIPMENT,
    SOURCE_ORDER,
    SOURCE_MANUAL,
    SOURCE_PLAN,
    SOURCE_SERVICE,
    SOURCE_RETURN_SHIPMENT,
    SOURCE_CONSIGNMENT_CONSUMPTION,
    SOURCE_TRANSFER_ORDER_LINE,
    SOURCE_TYPES,
    SHIPMENT_BILLABLE_STATUSES,
    CONSIGNMENT_TABLE,
    CONSIGNMENT_LINE_TABLE,
    CONSIGNMENT_BILLABLE_STATUSES,
    BILLING_BASES,
    BILLING_BASIS_PERCENT,
    RED_INVOICE_TYPE_CODE,
    DEFAULT_INVOICE_TYPE_CODE,
    DEFAULT_LINE_TYPE_CODE,
    LINE_CATEGORY_MATERIAL,
    LINE_CATEGORY_SERVICE,
    LINE_CATEGORY_DISCOUNT,
    DOC_FLOW_RULE_ID,
    PLAN_DOC_FLOW_RULE_ID,
    SERVICE_DOC_FLOW_RULE_ID,
    CONSIGNMENT_DOC_FLOW_RULE_ID,
    SCHEDULE_BILLING_KIND,
    SCHEDULE_BILLABLE_STATUSES,
    SCHEDULE_SERVICE_KIND,
    SERVICE_CONFIRMABLE_STATUSES,
    ORDER_BILLABLE_STATUSES,
    PERCENT_TAIL_TOLERANCE,
    PLAN_LINE_LOCKED_FIELDS,
    CREDIT_DOC_FLOW_RULE_ID,
    CREDIT_LINE_LOCKED_FIELDS,
    RETURN_DOC_FLOW_RULE_ID,
    EPSILON,
    DEFAULT_DECIMALS,
    TRANSIT_AMOUNT_PLACES,
    EDITABLE_STATUSES,
    LINE_EDITABLE_STATUSES,
    HEADER_FIELDS,
    LINE_SOURCE_SHIPMENT,
    LINE_SOURCE_INVOICE,
    LINE_SOURCE_RETURN,
    LINE_SOURCE_ORDER,
    LINE_SOURCE_ORDER_READONLY,
    LINE_SOURCE_PLAN,
    LINE_SOURCE_MANUAL,
    LINE_SOURCE_SERVICE,
    LINE_SOURCE_CONSIGNMENT,
    DOC_FLOW_EDGE_TABLE,
    LINEAGE_TARGET_BO
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _now,
    _today,
    _to_decimal,
    _round,
    _round_float,
    _blank,
    _date_text,
    _line_source_kind,
    _check_line_source_policy,
    expected_lineage_edges,
    lineage_violations,
)

from meta.services.customer_invoice.consumption_mixin import ConsumptionSourceMixin
from meta.services.customer_invoice.creation_mixin import InvoiceCreationMixin
from meta.services.customer_invoice.schedule_mixin import ScheduleSourceMixin
from meta.services.customer_invoice.input_mixin import InvoiceInputMixin
from meta.services.customer_invoice.guard_mixin import InvoiceGuardMixin
from meta.services.customer_invoice.lifecycle_mixin import InvoiceLifecycleMixin
from meta.services.customer_invoice.billing_mixin import InvoiceBillingMixin
from meta.services.customer_invoice.line_build_mixin import InvoiceLineBuildMixin
from meta.services.customer_invoice.amount_mixin import InvoiceAmountMixin
from meta.services.customer_invoice.persistence_mixin import InvoicePersistenceMixin
from meta.services.customer_invoice.lookup_mixin import InvoiceLookupMixin
from meta.services.customer_invoice.credit_mixin import InvoiceCreditMixin

# 门面对外契约：历史上的 `from meta.services.customer_invoice_service import X`
# 必须继续可用（常量 / 错误类型 / 模块级 helper 由叶子模块再导出）。
__all__ = [
    'HEADER_TABLE',
    'LINE_TABLE',
    'SCHEDULE_TABLE',
    'SHIPMENT_TABLE',
    'SHIPMENT_LINE_TABLE',
    'ORDER_TABLE',
    'ORDER_LINE_TABLE',
    'ORDER_SCHEDULE_TABLE',
    'PAYMENT_TERM_TABLE',
    'PAYMENT_TERM_LINE_TABLE',
    'TYPE_TABLE',
    'ALLOCATION_TABLE',
    'SCOPE_BO',
    'STATUS_DRAFT',
    'STATUS_SUBMITTED',
    'STATUS_POSTED',
    'STATUS_CANCELLED',
    'STATUS_REVERSED',
    'STATUSES',
    'DOCUMENT_CATEGORY_INVOICE',
    'DOCUMENT_CATEGORY_CREDIT_MEMO',
    'DOCUMENT_CATEGORY_DEBIT_MEMO',
    'DOCUMENT_CATEGORY_CANCELLATION',
    'DOCUMENT_CATEGORIES',
    'SOURCE_SHIPMENT',
    'SOURCE_ORDER',
    'SOURCE_MANUAL',
    'SOURCE_PLAN',
    'SOURCE_SERVICE',
    'SOURCE_RETURN_SHIPMENT',
    'SOURCE_CONSIGNMENT_CONSUMPTION',
    'SOURCE_TRANSFER_ORDER_LINE',
    'SOURCE_TYPES',
    'SHIPMENT_BILLABLE_STATUSES',
    'CONSIGNMENT_TABLE',
    'CONSIGNMENT_LINE_TABLE',
    'CONSIGNMENT_BILLABLE_STATUSES',
    'BILLING_BASES',
    'BILLING_BASIS_PERCENT',
    'RED_INVOICE_TYPE_CODE',
    'DEFAULT_INVOICE_TYPE_CODE',
    'DEFAULT_LINE_TYPE_CODE',
    'LINE_CATEGORY_MATERIAL',
    'LINE_CATEGORY_SERVICE',
    'LINE_CATEGORY_DISCOUNT',
    'DOC_FLOW_RULE_ID',
    'PLAN_DOC_FLOW_RULE_ID',
    'SERVICE_DOC_FLOW_RULE_ID',
    'CONSIGNMENT_DOC_FLOW_RULE_ID',
    'SCHEDULE_BILLING_KIND',
    'SCHEDULE_BILLABLE_STATUSES',
    'SCHEDULE_SERVICE_KIND',
    'SERVICE_CONFIRMABLE_STATUSES',
    'ORDER_BILLABLE_STATUSES',
    'PERCENT_TAIL_TOLERANCE',
    'PLAN_LINE_LOCKED_FIELDS',
    'CREDIT_DOC_FLOW_RULE_ID',
    'CREDIT_LINE_LOCKED_FIELDS',
    'RETURN_DOC_FLOW_RULE_ID',
    'EPSILON',
    'DEFAULT_DECIMALS',
    'TRANSIT_AMOUNT_PLACES',
    'EDITABLE_STATUSES',
    'LINE_EDITABLE_STATUSES',
    'HEADER_FIELDS',
    'LINE_SOURCE_SHIPMENT',
    'LINE_SOURCE_INVOICE',
    'LINE_SOURCE_RETURN',
    'LINE_SOURCE_ORDER',
    'LINE_SOURCE_ORDER_READONLY',
    'LINE_SOURCE_PLAN',
    'LINE_SOURCE_MANUAL',
    'LINE_SOURCE_SERVICE',
    'LINE_SOURCE_CONSIGNMENT',
    'DOC_FLOW_EDGE_TABLE',
    'LINEAGE_TARGET_BO',
    'CustomerInvoiceError',
    '_now',
    '_today',
    '_to_decimal',
    '_round',
    '_round_float',
    '_blank',
    '_date_text',
    '_line_source_kind',
    '_check_line_source_policy',
    'expected_lineage_edges',
    'lineage_violations',
    '_atomic',
    'CustomerInvoiceService',
]

logger = logging.getLogger(__name__)


class CustomerInvoiceService(
        ConsumptionSourceMixin, InvoiceCreationMixin, ScheduleSourceMixin,
        InvoiceInputMixin, InvoiceGuardMixin, InvoiceLifecycleMixin,
        InvoiceBillingMixin, InvoiceLineBuildMixin, InvoiceAmountMixin,
        InvoicePersistenceMixin, InvoiceLookupMixin, InvoiceCreditMixin):
    """销售发票创建、过账、期次生成与红冲。"""

    def __init__(self, data_source, platform_data_source=None):
        self.ds = data_source
        # 平台库（doc_flow_rule）数据源；单库部署时与 self.ds 相同
        self.platform_ds = platform_data_source
        #: 单据类型身份元数据缓存：document_type_id → meta（实例级，避免逐行查询）
        self._document_meta_cache: Dict[str, Dict[str, Any]] = {}


