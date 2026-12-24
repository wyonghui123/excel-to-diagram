# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务共享常量

[DESCRIPTION] 从 customer_invoice_service.py 抽出的表名 / 状态 / 来源 / 规则 ID / 精度容差常量。
叶子模块：不依赖任何服务，供门面与各 Mixin 共同 import，避免循环导入。
"""
from decimal import Decimal

from meta.generated.doc_flow_rules import (
    RULE_ID_BILLING_SCHEDULE_TO_CUSTOMER_INVOICE,
    RULE_ID_CUSTOMER_INVOICE_TO_CREDIT_MEMO,
    RULE_ID_RETURN_SHIPMENT_LINE_TO_CREDIT_MEMO,
    RULE_ID_SERVICE_CONFIRMATION_TO_INVOICE_LINE,
    RULE_ID_SHIPMENT_TO_CUSTOMER_INVOICE,
)


HEADER_TABLE = 'customer_invoices'
LINE_TABLE = 'customer_invoice_lines'
SCHEDULE_TABLE = 'customer_invoice_schedules'

SHIPMENT_TABLE = 'shipments'
SHIPMENT_LINE_TABLE = 'shipment_lines'
ORDER_TABLE = 'sales_orders'
ORDER_LINE_TABLE = 'sales_order_lines'
ORDER_SCHEDULE_TABLE = 'sales_order_schedules'
#: [OMS T13] 开票计划新表（id 与旧 billing 期次一一对应）
BILLING_PLAN_TABLE = 'sales_order_billing_plans'
PAYMENT_TERM_TABLE = 'payment_terms'
PAYMENT_TERM_LINE_TABLE = 'payment_term_lines'
TYPE_TABLE = 'type_definitions'
ALLOCATION_TABLE = 'payment_allocations'
SCOPE_BO = 'customer_invoice'

STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_POSTED = 'posted'
STATUS_CANCELLED = 'cancelled'
STATUS_REVERSED = 'reversed'

STATUSES = (STATUS_DRAFT, STATUS_SUBMITTED, STATUS_POSTED,
            STATUS_CANCELLED, STATUS_REVERSED)

#: 单据类别（与 Fusion transaction class 对齐；头级派生列，生成后不可改）
DOCUMENT_CATEGORY_INVOICE = 'invoice'
DOCUMENT_CATEGORY_CREDIT_MEMO = 'credit_memo'
DOCUMENT_CATEGORY_DEBIT_MEMO = 'debit_memo'
DOCUMENT_CATEGORY_CANCELLATION = 'cancellation'

DOCUMENT_CATEGORIES = (
    DOCUMENT_CATEGORY_INVOICE, DOCUMENT_CATEGORY_CREDIT_MEMO,
    DOCUMENT_CATEGORY_DEBIT_MEMO, DOCUMENT_CATEGORY_CANCELLATION,
)

SOURCE_SHIPMENT = 'shipment'
SOURCE_ORDER = 'sales_order'
SOURCE_MANUAL = 'manual'
SOURCE_PLAN = 'billing_schedule'
SOURCE_SERVICE = 'service_confirmation'
#: Wave C：退货发货单来源（贷项行的 source_doc_type）
SOURCE_RETURN_SHIPMENT = 'return_shipment'
#: 客户寄售消耗行来源（批次 B；spec §8 / §19.4）
SOURCE_CONSIGNMENT_CONSUMPTION = 'consignment_consumption'
#: 调拨行禁止作为发票行来源（R4：补货 / 回收只走库存事实）
SOURCE_TRANSFER_ORDER_LINE = 'transfer_order_line'

#: P2-c：服务工单终算 → 客户发票行（source_doc_id = 工单 id，兼作重复开票守卫）
SOURCE_TYPES = (SOURCE_SHIPMENT, SOURCE_ORDER, SOURCE_MANUAL,
                SOURCE_CONSIGNMENT_CONSUMPTION, SOURCE_SERVICE)

#: 发货单允许开票的状态
SHIPMENT_BILLABLE_STATUSES = ('shipped', 'delivered')

#: 客户寄售消耗单允许开票的状态（批次 B）
CONSIGNMENT_TABLE = 'customer_consignment_consumptions'
CONSIGNMENT_LINE_TABLE = 'customer_consignment_consumption_lines'
CONSIGNMENT_BILLABLE_STATUSES = ('confirmed',)

#: 行）——Wave A 只允许数量/金额
BILLING_BASES = ('quantity', 'percent', 'amount')
#: Wave B：计划开票行口径
BILLING_BASIS_PERCENT = 'percent'

#: 红字发票单据类型 code
RED_INVOICE_TYPE_CODE = 'SCR'
DEFAULT_INVOICE_TYPE_CODE = 'SINV'
DEFAULT_LINE_TYPE_CODE = 'INV_ITEM'

#: 行类型类别（type_definitions.line_category）
LINE_CATEGORY_MATERIAL = 'material'
LINE_CATEGORY_SERVICE = 'service'
LINE_CATEGORY_DISCOUNT = 'discount'

DOC_FLOW_RULE_ID = RULE_ID_SHIPMENT_TO_CUSTOMER_INVOICE

#: Wave B：开票计划期次 → 发票行的正向事实边规则（v241 播种）
PLAN_DOC_FLOW_RULE_ID = RULE_ID_BILLING_SCHEDULE_TO_CUSTOMER_INVOICE

#: TBD-11 A：已兑现服务期次 → 发票行的正向事实边规则（v248 播种）
SERVICE_DOC_FLOW_RULE_ID = RULE_ID_SERVICE_CONFIRMATION_TO_INVOICE_LINE

#: 批次 B：客户寄售消耗行 → 发票行的正向事实边规则（v328 播种）
CONSIGNMENT_DOC_FLOW_RULE_ID = \
    'consignment_consumption_line_to_customer_invoice_line'

#: Wave B：计划期次开票口径
SCHEDULE_BILLING_KIND = 'billing'
SCHEDULE_BILLABLE_STATUSES = ('planned', 'confirmed')
#: TBD-11 A：服务期次只有「已兑现」才可确认开票
SCHEDULE_SERVICE_KIND = 'service'
SERVICE_CONFIRMABLE_STATUSES = ('completed',)
ORDER_BILLABLE_STATUSES = ('confirmed', 'closed')

#: Wave B：计划行生成后不可变更的身份字段（换绑期次会写错累计）
PLAN_LINE_LOCKED_FIELDS = (
    'schedule_id', 'billing_basis', 'billing_base_amount',
    'source_doc_type', 'source_line_id',
)

#: 贷项 / 红字行引用原发票行的反向事实边规则（B7）
CREDIT_DOC_FLOW_RULE_ID = RULE_ID_CUSTOMER_INVOICE_TO_CREDIT_MEMO

#: 贷项行身份字段：生成即锁定，更新不得改键（on-account 行要求全空，R-INV-21）
CREDIT_LINE_LOCKED_FIELDS = (
    'original_invoice_line_id', 'source_doc_type', 'source_line_id',
    'shipment_line_id', 'schedule_id', 'order_line_id',
)

#: Wave C：退货发货行 → 贷项行（v242 播种）
RETURN_DOC_FLOW_RULE_ID = RULE_ID_RETURN_SHIPMENT_LINE_TO_CREDIT_MEMO

#: 金额相等判断容差（单位：元，4 位小数）。仅用于金额比较，
#: 不得用于比例比较；比例比较请使用 PERCENT_TAIL_TOLERANCE。
EPSILON = Decimal('0.0001')

#: 金额舍入精度回退值（币种缺失/查询失败时）。唯一真源仍是
#: currencies.decimal_places，经 meta.core.rounding.round_amount 消费。
DEFAULT_DECIMALS = 2

#: 金额中间计算保留位数：仅用于过渡精度（避免二次舍入偏 1 个最小单位），
#: 不是业务精度；落库边界仍按币种精度舍入一次（spec FR-003 规则 3）。
TRANSIT_AMOUNT_PLACES = 10

#: 比例容差（单位：%，2 位小数）：比例合计判断与按比例开票吸收尾差
#: （计算金额与期次剩余金额之差）共用。仅用于比例，不得用于金额比较；
#: 金额比较请使用 EPSILON。
PERCENT_TAIL_TOLERANCE = Decimal('0.01')

#: 可编辑状态
EDITABLE_STATUSES = (STATUS_DRAFT,)
LINE_EDITABLE_STATUSES = (STATUS_DRAFT,)

#: 可写入 customer_invoices 的头字段白名单（过滤调用方携带的 lines / 临时键）
HEADER_FIELDS = (
    'invoice_no', 'document_type_id', 'document_category', 'direction',
    'invoice_date', 'posting_date', 'status',
    'customer_account_id', 'bill_to_account_id', 'payer_account_id',
    'bill_to_address_text', 'tax_registration_no', 'currency_id',
    'exchange_rate', 'exchange_rate_type', 'exchange_rate_date',
    'payment_term_id', 'incoterm_code', 'net_amount', 'tax_amount',
    'gross_amount', 'org_id', 'sales_org_id', 'project_id',
    'billing_pricing_mode', 'pricing_date', 'rounding_diff',
    'header_discount_amount', 'header_surcharge_amount',
    'reversal_of_invoice_id', 'reversal_reason', 'remark',
    'created_at', 'updated_at',
)

# ---------------------------------------------------------------- 行来源策略
# [S8 Wave D FR-8] 取值与 customer_invoice.yaml `line_source_policy` 一致
LINE_SOURCE_SHIPMENT = 'shipment_line'
LINE_SOURCE_INVOICE = 'invoice_line'
LINE_SOURCE_RETURN = 'return_line'
LINE_SOURCE_ORDER = 'order_line'
LINE_SOURCE_ORDER_READONLY = 'order_line_readonly'
LINE_SOURCE_PLAN = 'plan'
LINE_SOURCE_MANUAL = 'manual'
#: TBD-11 A：服务确认行（期次 schedule_kind = service）
LINE_SOURCE_SERVICE = 'service_confirmation'
#: 批次 B：客户寄售消耗行（customer_invoice.yaml line_source_policy 同值）
LINE_SOURCE_CONSIGNMENT = 'consignment_consumption_line'

# ---------------------------------------------------------------- 血缘诊断
#: doc_flow 边表（与 doc_flow_schema 同名）
DOC_FLOW_EDGE_TABLE = 'doc_flow_edges'
#: 发票行的 doc_flow 目标 BO（attach 模式 target_id = 行 ID）
LINEAGE_TARGET_BO = 'customer_invoice_line'

