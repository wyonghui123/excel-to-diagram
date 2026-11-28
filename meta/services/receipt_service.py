# -*- coding: utf-8 -*-
"""收货单服务 —— 草稿创建、过账、取消、整单红冲。

依据: docs/specs/spec-receipt-object-model-2026-11-01.md
      §3 / §4 对象模型 · §5.3 不变量 R-RC-0~18 · §6 过账 6 步 · §6.1 分配拆分
      · §7 整单红冲

口径:
  · 唯一写入口：计划行 `received_qty`（净收）/ `rejected_qty`（拒收）只由本服务
    过账与红冲回写；PO `fulfillment_status` **只调用**
    `PurchaseOrderFulfillmentService.recompute_order` 派生（INV-1），本服务禁止直写。
  · `received_qty` = 净收（≈ Oracle ACCEPTED），`rejected_qty` 独立累加，两者不混算
    （R-RC-18）。
  · 超收用「条件 UPDATE 原子累加」判定，`rowcount = 0` 即拒绝（R-RC-5 禁止先查后写）；
    容差来自控制参数 `receipt_over_tolerance_percent`（百分数，0 = 不允许超收）。
  · 需求分配：标准单按「PO 分配剩余量占比」拆分（§6.1）；红字单按原单分配逐行取负
    （§7）。PO 分配与收货分配分段计数，不相加（§6.2）。
  · 整单红冲 = 新建红字单（`document_category='return'`）并自动过账，红字行数量
    保持正数、净量贡献为负；原单全部冲销后置 `reversed`（§7）。
  · 取号必须在事务之外（R-RC-8 / 编号引擎硬约束）。事务边界由调用方控制：
    BO Action 用 `framework.transaction()` 包住 `post` / `cancel`，本服务不自行提交。
  · 来源分两支：`purchase_order`（计划行 / 分配 / PO 履约）与 `transfer_order`
    （调拨行发运余量 / TO 收货回写）；TO 来源不写 `purchase_order_schedules`、
    不调 PO 履约服务。

覆写 `_load_*` / `_insert_*` 即可注入测试数据。
"""

import logging
from typing import Optional

from meta.core.line_items import LineItems

from meta.services.receipt.constants import (
    _LINE_COLUMNS,
    FUNCTION_INVENTORY,
    SOURCE_PURCHASE_ORDER,
    SOURCE_TRANSFER_ORDER,
    SOURCE_WORK_ORDER,
    SOURCE_UNORDERED,
    SOURCE_SUPPORTED,
    REVERSE_MODE_PARAM,
    REVERSE_MODE_SHIPMENT,
    REVERSE_MODE_RECEIPT,
    UNORDERED_PARAM,
    UNORDERED_TXN_TYPE,
    UNORDERED_REASONS,
    DOC_CATEGORY_STANDARD,
    DOC_CATEGORY_RETURN,
    DOC_CATEGORY_RED,
    DOC_CATEGORIES,
    DELIVERY_KIND_BY_CATEGORY,
    INVENTORY_DIRECTION_BY_CONTRACT,
    INBOUND_EDGE_RULE,
    STATUS_DRAFT,
    STATUS_POSTED,
    STATUS_REVERSED,
    STATUS_CANCELLED,
    SCHEDULE_KIND_DELIVERY,
    SCHEDULE_KIND_SERVICE,
    SCHEDULE_KIND_ALLOWED,
    SCHEDULE_PENDING_STATUSES,
    SCHEDULE_STATUS_COMPLETED,
    COMPLETION_SOURCE_RECEIPT,
    COMPLETION_SOURCE_SHORT_CLOSE,
    REJECTION_DISPOSITIONS,
    TOLERANCE_PARAM,
    INSPECTION_MODE_PARAM,
    UNDELETABLE_STATUSES,
    _Q4,
)

from meta.services.receipt.common import (
    _table_name,
    _header_table,
    _line_table,
    _write_header_table,
    _write_line_table,
    _schedule_table,
    _order_table,
    _order_line_table,
    _allocation_table,
    _type_table,
    _location_table,
    _party_relation_table,
    _param_table,
    _param_value_table,
    _org_table,
    _org_function_table,
    ReceiptError,
    _now,
    _blank,
    _truthy,
    _dec,
    _q4,
)

from meta.services.receipt.access_mixin import ReceiptAccessMixin
from meta.services.receipt.prepare_mixin import ReceiptPrepareMixin
from meta.services.receipt.header_meta_mixin import ReceiptHeaderMetaMixin
from meta.services.receipt.reverse_prepare_mixin import ReceiptReversePrepareMixin
from meta.services.receipt.creation_mixin import ReceiptCreationMixin
from meta.services.receipt.posting_mixin import ReceiptPostingMixin
from meta.services.receipt.inventory_posting_mixin import ReceiptInventoryPostingMixin
from meta.services.receipt.cancel_reverse_mixin import ReceiptCancelReverseMixin
from meta.services.receipt.quality_mixin import ReceiptQualityMixin
from meta.services.receipt.serial_mixin import ReceiptSerialMixin
from meta.services.receipt.line_mixin import ReceiptLineMixin
from meta.services.receipt.inventory_guard_mixin import ReceiptInventoryGuardMixin
from meta.services.receipt.allocation_mixin import ReceiptAllocationMixin
from meta.services.receipt.lookup_mixin import ReceiptLookupMixin

__all__ = [
    '_LINE_COLUMNS',
    'FUNCTION_INVENTORY',
    'SOURCE_PURCHASE_ORDER',
    'SOURCE_TRANSFER_ORDER',
    'SOURCE_WORK_ORDER',
    'SOURCE_UNORDERED',
    'SOURCE_SUPPORTED',
    'REVERSE_MODE_PARAM',
    'REVERSE_MODE_SHIPMENT',
    'REVERSE_MODE_RECEIPT',
    'UNORDERED_PARAM',
    'UNORDERED_TXN_TYPE',
    'UNORDERED_REASONS',
    'DOC_CATEGORY_STANDARD',
    'DOC_CATEGORY_RETURN',
    'DOC_CATEGORY_RED',
    'DOC_CATEGORIES',
    'DELIVERY_KIND_BY_CATEGORY',
    'INVENTORY_DIRECTION_BY_CONTRACT',
    'INBOUND_EDGE_RULE',
    'STATUS_DRAFT',
    'STATUS_POSTED',
    'STATUS_REVERSED',
    'STATUS_CANCELLED',
    'SCHEDULE_KIND_DELIVERY',
    'SCHEDULE_KIND_SERVICE',
    'SCHEDULE_KIND_ALLOWED',
    'SCHEDULE_PENDING_STATUSES',
    'SCHEDULE_STATUS_COMPLETED',
    'COMPLETION_SOURCE_RECEIPT',
    'COMPLETION_SOURCE_SHORT_CLOSE',
    'REJECTION_DISPOSITIONS',
    'TOLERANCE_PARAM',
    'INSPECTION_MODE_PARAM',
    'UNDELETABLE_STATUSES',
    '_Q4',
    '_table_name',
    '_header_table',
    '_line_table',
    '_write_header_table',
    '_write_line_table',
    '_schedule_table',
    '_order_table',
    '_order_line_table',
    '_allocation_table',
    '_type_table',
    '_location_table',
    '_party_relation_table',
    '_param_table',
    '_param_value_table',
    '_org_table',
    '_org_function_table',
    'ReceiptError',
    '_now',
    '_blank',
    '_truthy',
    '_dec',
    '_q4',
    'ReceiptService',
]

logger = logging.getLogger(__name__)


class ReceiptService(
        ReceiptAccessMixin, ReceiptPrepareMixin, ReceiptHeaderMetaMixin,
        ReceiptReversePrepareMixin, ReceiptCreationMixin, ReceiptPostingMixin,
        ReceiptInventoryPostingMixin, ReceiptCancelReverseMixin,
        ReceiptQualityMixin, ReceiptSerialMixin, ReceiptLineMixin,
        ReceiptInventoryGuardMixin, ReceiptAllocationMixin, ReceiptLookupMixin):
    """收货单创建、过账、取消与整单红冲。"""

    def __init__(self, data_source=None, platform_data_source=None):
        self._ds = data_source
        # 平台库（doc_flow_rule）；单库部署时与 self.ds 相同
        self._platform_ds = platform_data_source
        self._line_items: Optional[LineItems] = None
