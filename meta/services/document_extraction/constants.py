# -*- coding: utf-8 -*-
"""文档抽取常量（唯一真源）。

T0-1 冻结：字段键 / 状态 / 处置 / 通道 / 错误码 / 票种白名单 / 置信度权重。
业务模块禁止内联这些字符串；与 YAML 枚举（ui.options）保持一致。
"""

# ------------------------------------------------------------------ 文档类型
DOC_TYPE_VENDOR_INVOICE = 'vendor_invoice'
DOC_TYPES = (DOC_TYPE_VENDOR_INVOICE,)

# 草稿目标类型（draft_target_type 列取值）；与 doc_type 同名但不绑定单一票种
DOC_TARGET_VENDOR_INVOICE = 'vendor_invoice'

# 允许自动入队抽取的附件分类白名单（profile.attachment_categories 必须 ⊆ 本集合）
EXTRACTION_ATTACHMENT_CATEGORIES = ('invoice_image',)

# ------------------------------------------------------------------ 解析通道
CHANNEL_XML = 'xml'
CHANNEL_OFD = 'ofd'
CHANNEL_PDF_TEXT = 'pdf_text'
CHANNEL_OCR = 'ocr'
CHANNELS = (CHANNEL_XML, CHANNEL_OFD, CHANNEL_PDF_TEXT, CHANNEL_OCR)

# ------------------------------------------------------------------ 任务状态
STATUS_QUEUED = 'queued'
STATUS_RUNNING = 'running'
STATUS_SUCCEEDED = 'succeeded'
STATUS_FAILED = 'failed'
STATUS_CANCELLED = 'cancelled'
STATUS_SKIPPED = 'skipped'
STATUSES = (
    STATUS_QUEUED, STATUS_RUNNING, STATUS_SUCCEEDED,
    STATUS_FAILED, STATUS_CANCELLED, STATUS_SKIPPED,
)
# 与 uq_extraction_dedup 的 WHERE status IN (...) 严格一致
ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING, STATUS_SUCCEEDED)
FINAL_STATUSES = (STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELLED, STATUS_SKIPPED)

# ------------------------------------------------------------------ 业务处置
DISPOSITION_PENDING = 'pending'
DISPOSITION_AP_DRAFT = 'ap_draft'
DISPOSITION_EXPENSE = 'expense'
DISPOSITION_EXCLUDED = 'excluded'
DISPOSITION_UNSUPPORTED = 'unsupported'
DISPOSITIONS = (
    DISPOSITION_PENDING, DISPOSITION_AP_DRAFT, DISPOSITION_EXPENSE,
    DISPOSITION_EXCLUDED, DISPOSITION_UNSUPPORTED,
)

# 处置原因（唯一写入口 pool.evaluate_disposition）；空表示无特殊原因
DISPOSITION_REASON_OVERSEAS = 'overseas_jurisdiction'
DISPOSITION_REASON_NOT_OUR_ORG = 'not_our_org'
DISPOSITION_REASON_UNSUPPORTED = 'unsupported_subtype'
DISPOSITION_REASONS = (
    DISPOSITION_REASON_OVERSEAS, DISPOSITION_REASON_NOT_OUR_ORG,
    DISPOSITION_REASON_UNSUPPORTED,
)

# ------------------------------------------------------------------ 查验
VERIFY_UNVERIFIED = 'unverified'
VERIFY_VERIFIED = 'verified'
VERIFY_MISMATCH = 'mismatch'
VERIFY_VOIDED = 'voided'
VERIFY_ERROR = 'error'
VERIFY_STATUSES = (
    VERIFY_UNVERIFIED, VERIFY_VERIFIED, VERIFY_MISMATCH,
    VERIFY_VOIDED, VERIFY_ERROR,
)

VERIFY_CHANNEL_MANUAL = 'manual'
VERIFY_CHANNEL_IMPORT = 'import'
VERIFY_CHANNEL_API = 'api'
VERIFY_CHANNELS = (VERIFY_CHANNEL_MANUAL, VERIFY_CHANNEL_IMPORT, VERIFY_CHANNEL_API)

# ------------------------------------------------------------------ 抵扣
DEDUCTION_NONE = 'none'
DEDUCTION_PRE_SELECTED = 'pre_selected'
DEDUCTION_SELECTED = 'selected'
DEDUCTION_NOT_DEDUCTIBLE = 'not_deductible'
DEDUCTION_STATUSES = (
    DEDUCTION_NONE, DEDUCTION_PRE_SELECTED,
    DEDUCTION_SELECTED, DEDUCTION_NOT_DEDUCTIBLE,
)

# ------------------------------------------------------------------ 字段值类型
VALUE_TYPE_STRING = 'string'
VALUE_TYPE_NUMBER = 'number'
VALUE_TYPE_DATE = 'date'
VALUE_TYPE_CODE = 'code'
VALUE_TYPES = (VALUE_TYPE_STRING, VALUE_TYPE_NUMBER, VALUE_TYPE_DATE, VALUE_TYPE_CODE)

# ------------------------------------------------------------------ 票种白名单（P1）
DOC_SUBTYPE_DIGITAL_SPECIAL = 'digital_special'   # 数电专票
DOC_SUBTYPE_DIGITAL_GENERAL = 'digital_general'   # 数电普票
DOC_SUBTYPE_PAPER_SPECIAL = 'paper_special'       # 纸质专票
DOC_SUBTYPE_PAPER_GENERAL = 'paper_general'       # 纸质普票
DOC_SUBTYPE_MOTOR_VEHICLE = 'motor_vehicle'       # 机动车销售统一发票
DOC_SUBTYPE_TOLL = 'toll'                         # 通行费发票
DOC_SUBTYPES = (
    DOC_SUBTYPE_DIGITAL_SPECIAL, DOC_SUBTYPE_DIGITAL_GENERAL,
    DOC_SUBTYPE_PAPER_SPECIAL, DOC_SUBTYPE_PAPER_GENERAL,
    DOC_SUBTYPE_MOTOR_VEHICLE, DOC_SUBTYPE_TOLL,
)
# P1 白名单 = 全部；白名单外 → disposition=unsupported，不建草稿
SUPPORTED_DOC_SUBTYPES = DOC_SUBTYPES

# ------------------------------------------------------------------ 辖区 / 标准
JURISDICTION_CN = 'CN'
SUPPORTED_JURISDICTIONS = (JURISDICTION_CN,)

DOCUMENT_STANDARD_CN_DIGITAL = 'CN_DIGITAL'
DOCUMENT_STANDARD_CN_PAPER = 'CN_PAPER'
SUPPORTED_DOCUMENT_STANDARDS = (
    DOCUMENT_STANDARD_CN_DIGITAL, DOCUMENT_STANDARD_CN_PAPER,
)

# ------------------------------------------------------------------ 错误码
ERROR_TIMEOUT = 'extraction_timeout'
ERROR_ENGINE_CRASH = 'extraction_engine_crash'
ERROR_BAD_XML = 'extraction_bad_xml'
ERROR_UNREADABLE = 'extraction_unreadable'
ERROR_NO_TEXT = 'extraction_no_text'
ERROR_PAGE_LIMIT = 'extraction_page_limit'
ERROR_PDF_PAGE_LIMIT = 'extraction_pdf_page_limit'
ERROR_RED_INVOICE_MANUAL_FLOW = 'red_invoice_manual_flow'
# API / 建草稿门禁错误码（plan §5.2）
ERROR_NOT_READY = 'extraction_not_ready'
ERROR_VERIFICATION_REQUIRED = 'verification_required'
ERROR_VERIFICATION_FAILED = 'verification_failed'
ERROR_VERIFICATION_FIELDS_MISSING = 'verification_fields_missing'
ERROR_JURISDICTION_UNSUPPORTED = 'jurisdiction_unsupported'
ERROR_BUYER_UNRESOLVED = 'buyer_unresolved'
ERROR_SUPPLIER_UNRESOLVED = 'supplier_unresolved'
ERROR_TAX_NO_INVALID = 'tax_no_invalid'
ERROR_AMBIGUOUS_VALUE = 'ambiguous_value'
ERROR_AMOUNT_MISMATCH = 'amount_mismatch'
ERROR_DUPLICATE_INVOICE = 'duplicate_invoice'
ERROR_DRAFT_ALREADY_CREATED = 'draft_already_created'
ERROR_CODES = (
    ERROR_TIMEOUT, ERROR_ENGINE_CRASH, ERROR_BAD_XML, ERROR_UNREADABLE,
    ERROR_NO_TEXT, ERROR_PAGE_LIMIT, ERROR_PDF_PAGE_LIMIT,
    ERROR_RED_INVOICE_MANUAL_FLOW,
    ERROR_NOT_READY, ERROR_VERIFICATION_REQUIRED, ERROR_VERIFICATION_FAILED,
    ERROR_VERIFICATION_FIELDS_MISSING, ERROR_JURISDICTION_UNSUPPORTED,
    ERROR_BUYER_UNRESOLVED, ERROR_SUPPLIER_UNRESOLVED, ERROR_TAX_NO_INVALID,
    ERROR_AMBIGUOUS_VALUE, ERROR_AMOUNT_MISMATCH, ERROR_DUPLICATE_INVOICE,
    ERROR_DRAFT_ALREADY_CREATED,
)
# 可重试（≤3 次）；文件本身问题不重试
RETRYABLE_ERROR_CODES = (ERROR_TIMEOUT, ERROR_ENGINE_CRASH)
MAX_ATTEMPTS = 3

# ------------------------------------------------------------------ 字段键
HEADER_FIELD_KEYS = (
    'supplier_invoice_no',
    'invoice_code',
    'check_code',
    'invoice_date',
    'invoice_type',
    'supplier_name',
    'supplier_tax_no',
    'buyer_name',
    'buyer_tax_no',
    'currency',
    'net_amount',
    'tax_amount',
    'gross_amount',
    'drawer',
    'invoice_subtype',
    'original_invoice_no',
    'red_confirmation_no',
    'remarks',
)
LINE_FIELD_KEYS = (
    'item_name',
    'item_tax_no',
    'qty',
    'uom',
    'unit_price',
    'tax_rate',
    'line_net_amount',
    'line_tax_amount',
    'line_gross_amount',
)
FIELD_KEYS = HEADER_FIELD_KEYS + LINE_FIELD_KEYS

# ------------------------------------------------------------------ 置信度
CONFIDENCE_BY_CHANNEL = {
    CHANNEL_XML: 1.0,
    CHANNEL_OFD: 0.95,
    CHANNEL_PDF_TEXT: 0.95,
    CHANNEL_OCR: 0.8,
}
# 头字段加权均值（缺失按 0 计），只在 finalize 计算一次
CONFIDENCE_WEIGHTS = {
    'supplier_invoice_no': 0.25,
    'supplier_tax_no': 0.25,
    'gross_amount': 0.25,
    'invoice_date': 0.15,
    'currency': 0.10,
}
# 规则/反算推断：来源分 × 系数，且必须标 inferred=true
INFERRED_CONFIDENCE_FACTOR = 0.5
CONFIDENCE_HIGH = 0.90        # ≥ 绿色
CONFIDENCE_REVIEW = 0.70      # 0.70–0.89 黄色；< 红色

# ------------------------------------------------------------------ 单据类别/类型映射
DOCUMENT_CATEGORY_INVOICE = 'invoice'
DOCUMENT_CATEGORY_CREDIT_MEMO = 'credit_memo'
# 推断类别 → type_definitions.code（P1 只两条；P2 改配置表）
DOCUMENT_CATEGORY_TO_TYPE_CODE = {
    DOCUMENT_CATEGORY_INVOICE: 'VENDOR_INVOICE',
    DOCUMENT_CATEGORY_CREDIT_MEMO: 'VENDOR_CREDIT_MEMO',
}
# 类型码 → 方向（贷项为 -1）；类别/方向由类型行派生，抽取表不重复存
TYPE_CODE_DIRECTION = {
    'VENDOR_INVOICE': 1,
    'VENDOR_CREDIT_MEMO': -1,
}
# 类型推断可信阈值；低于此值回退 invoice 并标待确认
TYPE_INFERENCE_MIN_CONFIDENCE = 0.8