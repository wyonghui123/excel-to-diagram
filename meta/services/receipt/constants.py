# -*- coding: utf-8 -*-
"""[MODULE] 收货单服务共享常量

[DESCRIPTION] 从 receipt_service.py 抽出的表名/状态/来源/单据类别/精度常量。
叶子模块：不依赖任何服务，供门面与各 Mixin 共同 import，避免循环导入。
"""
from decimal import Decimal

from meta.core.receipt_tolerance import TOLERANCE_PARAM as _RECEIPT_TOLERANCE_PARAM
# [跨层收敛 P4 2026-12-03] 状态字面量下沉 L0，供 L0 拦截器复用。
from meta.core.document_status import STATUS_POSTED


#: 收货行读取列集（行号 / 来源 / 数量 / 拒收 / 追溯）
_LINE_COLUMNS = (
    'id, receipt_id, line_no, schedule_id, source_line_id, order_id, '
    'order_line_id, item_id, uom_id, qty_received, qty_rejected, '
    'rejection_reason_code, rejection_disposition, lot_no, serial_no, '
    'putaway_location_id, status, reversal_of_line_id')

# [P5 2026-12-12] 职能码真源下沉：只引用 core.org_function，不再自留字面量
from meta.core.org_function import INVENTORY as FUNCTION_INVENTORY
from meta.generated.doc_flow_rules import RULE_ID_RECEIPT_LINE_TO_INVENTORY_TXN

SOURCE_PURCHASE_ORDER = 'purchase_order'

SOURCE_TRANSFER_ORDER = 'transfer_order'

SOURCE_WORK_ORDER = 'work_order'

SOURCE_UNORDERED = 'unordered'

SOURCE_SUPPORTED = (SOURCE_PURCHASE_ORDER, SOURCE_TRANSFER_ORDER)

#: 逆向契约开关（R-RV-0）：shipment = 发运确认即入库（现状）；receipt = 收货单入库
REVERSE_MODE_PARAM = 'sales_return_receipt_mode'

REVERSE_MODE_SHIPMENT = 'shipment'

REVERSE_MODE_RECEIPT = 'receipt'

#: 无单收货：组织参数与物料开关双开才允许（对标 Oracle）
UNORDERED_PARAM = 'allow_unordered_receipt'

UNORDERED_TXN_TYPE = 'RCV_UNORDERED'

UNORDERED_REASONS = ('found_stock', 'supplier_gift', 'sample',
                     'consignment_return', 'repair_return', 'correction',
                     'other')

DOC_CATEGORY_STANDARD = 'standard'

DOC_CATEGORY_RETURN = 'return'

DOC_CATEGORY_RED = 'red'

DOC_CATEGORIES = (DOC_CATEGORY_STANDARD, DOC_CATEGORY_RETURN, DOC_CATEGORY_RED)

#: 收货单据类别 → 统一交付 (doc_type, direction, title_transfer_point)
#: 单一映射：入库写入口与逆向契约装配共用，禁止两处各写一遍
DELIVERY_KIND_BY_CATEGORY = {
    DOC_CATEGORY_RETURN: ('purchase_return', 'outbound', 'departure'),
}

#: 契约 direction → 库存方向 token
INVENTORY_DIRECTION_BY_CONTRACT = {
    'inbound': 'in', 'outbound': 'out', 'reverse': 'in',
}

#: 入库移动类型与边规则（红冲时方向由库存原语自动翻转）
INBOUND_EDGE_RULE = RULE_ID_RECEIPT_LINE_TO_INVENTORY_TXN

STATUS_DRAFT = 'draft'

STATUS_REVERSED = 'reversed'

STATUS_CANCELLED = 'cancelled'

#: 计划行类型（值域真源：meta/schemas/purchase_order_schedule.yaml enum_values）
SCHEDULE_KIND_DELIVERY = 'delivery'

SCHEDULE_KIND_SERVICE = 'service'

SCHEDULE_KIND_ALLOWED = (SCHEDULE_KIND_DELIVERY, SCHEDULE_KIND_SERVICE)

SCHEDULE_PENDING_STATUSES = ('planned', 'confirmed')

SCHEDULE_STATUS_COMPLETED = 'completed'

COMPLETION_SOURCE_RECEIPT = 'receipt'

COMPLETION_SOURCE_SHORT_CLOSE = 'short_close'

REJECTION_DISPOSITIONS = ('return_to_supplier', 'concession', 'scrap', 'rework')

TOLERANCE_PARAM = _RECEIPT_TOLERANCE_PARAM  # 唯一真源: meta/core/receipt_tolerance.py

#: [QUALITY 2026-11-22] 检验触发策略（§17.11.5）：inherit / force_on / force_off
INSPECTION_MODE_PARAM = 'quality.inspection.mode'

#: 已过账后不可删除的抬头状态（R-RC-13）
UNDELETABLE_STATUSES = (STATUS_POSTED, STATUS_REVERSED)

_Q4 = Decimal('0.0001')
