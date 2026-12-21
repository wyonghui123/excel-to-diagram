from enum import Enum
from typing import Optional


class FieldType(Enum):
    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    DATETIME = "datetime"
    TEXT = "text"
    JSON = "json"


class ObjectType(Enum):
    ENTITY = "entity"
    VIEW = "view"
    VIRTUAL = "virtual"


class FieldStorage(Enum):
    STORED = "stored"
    VIRTUAL = "virtual"


class FieldSource(Enum):
    OWN = "own"
    MAPPED = "mapped"
    COMPUTED = "computed"
    DERIVED = "derived"
    AGGREGATED = "aggregated"


class RelationType(Enum):
    PARENT_CHILD = "parent_child"
    REFERENCE = "reference"
    MANY_TO_MANY = "many_to_many"
    COMPOSITION = "composition"


class ActionType(Enum):
    CRUD = "crud"
    BATCH = "batch"
    BUSINESS = "business"
    CUSTOM = "custom"


class InstanceScope(Enum):
    """[Spec 21 PM 反馈 2026-09-12] 动作的语义作用域

    与 ActionType（业务分类）正交：
      - ActionType 决定矩阵列头分块（CRUD / 批量 / 业务）
      - InstanceScope 决定列头副标签（[对象级] vs [实例级]）

    取值：
      - OBJECT:  对象级动作（对该资源类型生效，无需指定具体实例）
                  例: 创建前无实例、列表入口、搜索、管理
      - INSTANCE: 实例级动作（对资源类型的具体实例生效，需配合数据范围限定实例集合）
                  例: 读/更新/删除/审批/分配/授权/撤销 等
    """
    OBJECT = "object"
    INSTANCE = "instance"


class ValidationSeverity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class QueryOperator(Enum):
    EQ = "eq"
    NE = "ne"
    GT = "gt"
    GE = "ge"
    LT = "lt"
    LE = "le"
    LIKE = "like"
    ILIKE = "ilike"
    IN = "in"
    NOT_IN = "not_in"
    IS_NULL = "is_null"
    IS_NOT_NULL = "is_not_null"
    BETWEEN = "between"


class AggregateType(Enum):
    COUNT = "count"
    SUM = "sum"
    AVG = "avg"
    MAX = "max"
    MIN = "min"


class RuleType(Enum):
    VALIDATION = "validation"
    CONSTRAINT = "constraint"
    COMPUTATION = "computation"
    STATE_TRANSITION = "state_transition"
    PERMISSION = "permission"
    TRIGGER = "trigger"
    DERIVATION = "derivation"
    # [规则模型 T-05 2026-10-03] 属性确定（默认值）规则：新建/保存时按因子自动确定字段值
    # 语义与 COMPUTATION 的差异：COMPUTATION = 无条件/表达式覆盖；DEFAULT = 条件命中 + 首个命中 + FILL_IF_EMPTY/OVERRIDE
    DEFAULT = "default"
    # [R3a 2026-11-21] 锚点策略：同一行只允许命中声明的锚点字段组合
    # （spec-rule-model-business-consolidation §4.3）。只做单对象字段判定。
    ANCHOR_POLICY = "anchor_policy"
    # [R3c 2026-11-21] 数量上限：本次数量 + 已占用量 <= 上限 + 容差
    # （spec-rule-model-business-consolidation §4.3）。
    QUANTITY_LIMIT = "quantity_limit"


class RuleScope(Enum):
    FIELD = "field"
    CROSS_FIELD = "cross_field"
    OBJECT = "object"
    CROSS_OBJECT = "cross_object"
    GLOBAL = "global"


class RuleTrigger(Enum):
    BEFORE_CREATE = "before_create"
    AFTER_CREATE = "after_create"
    BEFORE_UPDATE = "before_update"
    AFTER_UPDATE = "after_update"
    BEFORE_DELETE = "before_delete"
    AFTER_DELETE = "after_delete"
    BEFORE_SAVE = "before_save"
    AFTER_SAVE = "after_save"
    ON_QUERY = "on_query"
    ON_CHANGE = "on_change"
    MANUAL = "manual"
    SCHEDULED = "scheduled"


class DataCategory(Enum):
    TEXT = "text"
    CODE = "code"
    DATE = "date"
    TIMESTAMP = "timestamp"
    NUMBER = "number"
    AMOUNT = "amount"
    QUANTITY = "quantity"
    BOOLEAN = "boolean"
    EMAIL = "email"
    URL = "url"


class AnnotationCategory(Enum):
    IMPORTANT = "important"
    WARNING = "warning"
    INFO = "info"
    TIP = "tip"


class AttachmentCategory(Enum):
    """附件分类"""
    CONTRACT = "contract"
    INVOICE_IMAGE = "invoice_image"
    DELIVERY_NOTE = "delivery_note"
    DRAWING = "drawing"
    INSPECTION = "inspection"
    APPROVAL = "approval"
    CUSTOMER_ACCEPTANCE = "customer_acceptance"
    OTHER = "other"


class ArchObjectType(Enum):
    """架构对象类型 — 用于 annotation.target_type 等字段的 value_help

    包含架构数据管理页面 MultiObjectManagementPage 涉及的所有可标注对象类型，
    也涵盖产品/版本层以便 annotation 跨层级引用。
    """
    PRODUCT = "product"
    VERSION = "version"
    DOMAIN = "domain"
    SUB_DOMAIN = "sub_domain"
    SERVICE_MODULE = "service_module"
    BUSINESS_OBJECT = "business_object"
    RELATIONSHIP = "relationship"
    ANNOTATION = "annotation"


class DimensionKey(Enum):
    DEFAULT = "default"
    LANGUAGE = "language"
    REGION = "region"
    COUNTRY = "country"
    CURRENCY = "currency"
    STATUS = "status"
    PRIORITY = "priority"
    CATEGORY = "category"
    TYPE = "type"
    PHASE = "phase"
    CHANNEL = "channel"
    DEPARTMENT = "department"


class BusinessRelationType(Enum):
    GENERATES = "GENERATES"
    UPDATES = "UPDATES"
    TRIGGERS = "TRIGGERS"
    REFERENCES = "REFERENCES"


class RelationCategory(Enum):
    DATA_FLOW = "data_flow"
    PROCESS_FLOW = "process_flow"
    DEPENDENCY = "dependency"


class Direction(Enum):
    PUSH = "PUSH"
    PULL = "PULL"
    BIDIRECTIONAL = "BIDIRECTIONAL"


class HierarchyScopeType(Enum):
    """关系范围类型 (computed_by=hierarchy_scope 的 4 个 scope)

    数据单一事实源: hierarchies.yaml 的 hierarchy_scopes 段
    同步到 enum_values 表后, 前端 /api/v1/enum-values?enum_type_id=hierarchy_scope_type
    可直接拉取 4 个 options, 用于 relationship.category_type 的 filter 下拉.
    """
    CROSS_DOMAIN = "cross_domain"
    SAME_DOMAIN_CROSS_SUBDOMAIN = "same_domain_cross_subdomain"
    SAME_SUBDOMAIN_CROSS_MODULE = "same_subdomain_cross_module"
    SAME_MODULE = "same_module"


class BusinessObjectCategory(Enum):
    TRANSACTIONAL = "transactional"
    MASTER_DATA = "master_data"
    ANALYTICAL = "analytical"
    CONFIGURATION = "configuration"


class BoSubCategory(Enum):
    DOCUMENT = "document"
    PROCESS_INSTANCE = "process_instance"
    EVENT_LOG = "event_log"
    TEMPORARY = "temporary"
    PARTY = "party"
    PRODUCT = "product"
    ORGANIZATION = "organization"
    ASSET = "asset"
    FACT_TABLE = "fact_table"
    DIMENSION_TABLE = "dimension_table"
    AGGREGATE = "aggregate"
    KPI_DASHBOARD = "kpi_dashboard"
    ENUMERATION = "enumeration"
    PARAMETER = "parameter"
    LOOKUP = "lookup"
    CUSTOMIZING = "customizing"


class ObjectSemanticsCategory(Enum):
    """对象级 semantics.category 受控枚举（Spec §12.4 R24）。

    取值来自 meta/schemas 下 150 个 YAML 的实际声明（2026-11-12 取证），不重命名
    —— 改名会波及全部声明文件，并丢失 system_entity / meta_object / relationship /
    test / security_entity 的语义。同义分裂由 SEMANTICS_CATEGORY_ALIASES 在读取层
    归一，YAML 零改动（R25）。
    """
    CORE_ENTITY = "core_entity"
    SYSTEM_ENTITY = "system_entity"
    BUSINESS_DOCUMENT = "business_document"
    BUSINESS_DOCUMENT_LINE = "business_document_line"
    BUSINESS_OBJECT = "business_object"
    BUSINESS_CONFIG = "business_config"
    MASTER_DATA = "master_data"
    SECURITY_ENTITY = "security_entity"
    META_OBJECT = "meta_object"
    RELATIONSHIP = "relationship"
    AUXILIARY = "auxiliary"
    TEST = "test"
    TRANSACTIONAL = "transactional"
    CONFIGURATION = "configuration"
    # [T2 2026-11-19] 统一交付写锚（is_view: true，仅做字段映射与 CRUD 转发）
    SHIPMENT_ANCHOR = "shipment_anchor"
    RECEIPT_ANCHOR = "receipt_anchor"
    INTERNAL_ANCHOR = "internal_anchor"


#: R25 别名归一：读取层完成，不改任何 YAML。判定顺序必须先于成员校验，
#: 保证归一后的取值不会残留 transactional / configuration。
SEMANTICS_CATEGORY_ALIASES = {
    "transactional": ObjectSemanticsCategory.BUSINESS_DOCUMENT,
    # [EM-P0-2 2026-12-18] 事实表/只读投影（bo_capabilities transaction 组）
    "fact": ObjectSemanticsCategory.BUSINESS_DOCUMENT,
    "configuration": ObjectSemanticsCategory.BUSINESS_CONFIG,
    # [T1/T2 商品主数据] 物料组属性模板是「物料组 × 属性」的关联实体，
    # 与 relationship 同义；按 R25 在读取层归一，YAML 零改动。
    "link_entity": ObjectSemanticsCategory.RELATIONSHIP,
}

#: 显式 bo_category 的 YAML 取值 → 枚举（R26 第一优先级 override）。
BO_CATEGORY_VALUE_MAP = {c.value: c for c in BusinessObjectCategory}

#: R26 archetype → bo_category 的单一模板映射（第二优先级）。
#: 只用于派生与序列化，不参与运行期判定。
ARCHETYPE_TO_BO_CATEGORY = {
    ObjectSemanticsCategory.BUSINESS_DOCUMENT: BusinessObjectCategory.TRANSACTIONAL,
    ObjectSemanticsCategory.BUSINESS_DOCUMENT_LINE: BusinessObjectCategory.TRANSACTIONAL,
    ObjectSemanticsCategory.TRANSACTIONAL: BusinessObjectCategory.TRANSACTIONAL,
    ObjectSemanticsCategory.BUSINESS_CONFIG: BusinessObjectCategory.CONFIGURATION,
    ObjectSemanticsCategory.CONFIGURATION: BusinessObjectCategory.CONFIGURATION,
    ObjectSemanticsCategory.META_OBJECT: BusinessObjectCategory.CONFIGURATION,
    ObjectSemanticsCategory.SYSTEM_ENTITY: BusinessObjectCategory.CONFIGURATION,
    ObjectSemanticsCategory.CORE_ENTITY: BusinessObjectCategory.MASTER_DATA,
    ObjectSemanticsCategory.MASTER_DATA: BusinessObjectCategory.MASTER_DATA,
    ObjectSemanticsCategory.BUSINESS_OBJECT: BusinessObjectCategory.MASTER_DATA,
    ObjectSemanticsCategory.RELATIONSHIP: BusinessObjectCategory.MASTER_DATA,
    ObjectSemanticsCategory.SECURITY_ENTITY: BusinessObjectCategory.MASTER_DATA,
    ObjectSemanticsCategory.AUXILIARY: BusinessObjectCategory.MASTER_DATA,
    ObjectSemanticsCategory.TEST: BusinessObjectCategory.MASTER_DATA,
    # [T2 2026-11-19] 交付写锚归属业务单据（只是视图面字段映射）
    ObjectSemanticsCategory.SHIPMENT_ANCHOR: BusinessObjectCategory.TRANSACTIONAL,
    ObjectSemanticsCategory.RECEIPT_ANCHOR: BusinessObjectCategory.TRANSACTIONAL,
    ObjectSemanticsCategory.INTERNAL_ANCHOR: BusinessObjectCategory.TRANSACTIONAL,
}


class EnumBindingStrength(Enum):
    STRICT = "strict"
    LOOSE = "loose"
    FILTER_ONLY = "filter_only"
    DISPLAY_ONLY = "display_only"


# ---------------------------------------------------------------------------
# [返利域 2026-12-02] Rebate Domain 枚举（Spec v0.7 / 执行方案 W0 RB-01）
# YAML 只引用枚举名与成员值，不写裸字符串；已有通用枚举（draft/active 等）不复造。
# ---------------------------------------------------------------------------


class RebateDirection(Enum):
    """返利方向：决定伙伴类型与事实行来源。"""
    CUSTOMER = "customer"
    SUPPLIER = "supplier"


class SettlementBasis(Enum):
    """结算业务量口径（取事实行日期）。"""
    INVOICE_DATE = "invoice_date"
    ACTUAL_SHIP_DATE = "actual_ship_date"
    ORDER_DATE = "order_date"
    REQUESTED_SHIP_DATE = "requested_ship_date"


class AccrualBasis(Enum):
    """应计业务量口径（销售侧收货口径 = receipt_date）。"""
    INVOICE_DATE = "invoice_date"
    RECEIPT_DATE = "receipt_date"
    ACTUAL_SHIP_DATE = "actual_ship_date"
    ORDER_DATE = "order_date"


class AccrualFrequency(Enum):
    """应计频率：与结算节奏解耦（TBD-11）。"""
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class TierMode(Enum):
    """阶梯算法：整档命中或分段累进（唯一真源 = 合同 tier_mode）。"""
    WHOLE_BAND = "whole_band"
    PROGRESSIVE = "progressive"


class AchievementMode(Enum):
    """达成方式：全期追溯重置或增量累加。"""
    RETROSPECTIVE = "retrospective"
    INCREMENTAL = "incremental"


class PartialMode(Enum):
    """部分结算模式：累计式或单独式。"""
    CUMULATIVE = "cumulative"
    SEPARATE = "separate"


class SettlementMethod(Enum):
    """结算兑现方式：首期仅贷项（TBD-13）。"""
    CREDIT_NOTE = "credit_note"


class RoundingMode(Enum):
    """取整模式（复用 meta/core/rounding.py 语义）。"""
    HALF_UP = "half_up"
    HALF_EVEN = "half_even"
    DOWN = "down"


class RebateContractStatus(Enum):
    """返利合同状态。"""
    DRAFT = "draft"
    APPROVED = "approved"
    RELEASED = "released"
    LOCKED = "locked"
    CLOSED = "closed"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class RebateCalendarSettlementType(Enum):
    """结算日历行的结算类型。"""
    DELTA_ACCRUAL = "delta_accrual"
    PARTIAL = "partial"
    FINAL = "final"
    DELTA = "delta"


class RebateCalendarStatus(Enum):
    """结算日历行状态。"""
    OPEN = "open"
    SETTLED = "settled"
    SKIPPED = "skipped"
    ERROR = "error"


class RebateAccrualType(Enum):
    """应计台账行类型：周期 / 差额 / 手工 / 期初。"""
    PERIODIC = "periodic"
    DELTA = "delta"
    MANUAL = "manual"
    INITIAL = "initial"


class RebateAccrualStatus(Enum):
    """应计台账状态；posted 仅表示计入余额台账，不代表总账过账。"""
    PENDING = "pending"
    POSTED = "posted"
    REVERSED = "reversed"
    CANCELLED = "cancelled"


class RebateSettlementType(Enum):
    """返利结算单类型：部分 / 最终 / 差额。"""
    PARTIAL = "partial"
    FINAL = "final"
    DELTA = "delta"


class RebateSettlementStatus(Enum):
    """返利结算单状态。"""
    DRAFT = "draft"
    CALCULATED = "calculated"
    APPROVED = "approved"
    POSTED = "posted"
    CLOSED = "closed"
    REVERSED = "reversed"
    CANCELLED = "cancelled"


class RebateRunStatus(Enum):
    """结算运行状态。"""
    CREATED = "created"
    POSTED = "posted"
    FAILED = "failed"


class AssociationKind(Enum):
    """关联语义类型（Spec R-MM-01 §3.2，五枚举，缺省 association）。

    声明位有两层，共同构成单一事实：
    - 聚合根级：`relationship.yaml` 的 `semantics.kind`（关系资源的自身类型）
    - 逐条级：对象 `associations[].kind`（该条关联的语义，`$associations?kind=` 过滤依据）

    只影响渲染与继承强度；不进 DDL、不新增表、不新增端点、不改
    `relationships` 表结构（R-MM-01 R4）。
    """
    ASSOCIATION = "association"      # 一般关联（默认）
    HIERARCHY = "hierarchy"          # 树形上下级
    REFERENCE = "reference"          # 引用/查阅（目标只读）
    MASTER_DETAIL = "master_detail"  # 主从强依赖
    DERIVED = "derived"              # 派生（视图/计算，只读）


def normalize_association_kind(raw) -> Optional[AssociationKind]:
    """把声明值归一为 AssociationKind；空串或未知取值返回 None（由调用方决定默认/告警）。"""
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    try:
        return AssociationKind(text)
    except ValueError:
        return None


class DimensionReferenceType(Enum):
    FOREIGN_KEY = "foreign_key"
    DENORMALIZED = "denormalized"
    VIRTUAL_LOOKUP = "virtual_lookup"


class DataPermissionDimensionType(Enum):
    OWNER_SCOPE = "owner_scope"
    CONTEXT_SCOPE = "context_scope"
    FIELD_FILTER = "field_filter"
    ORGANIZATIONAL_SCOPE = "organizational_scope"


class DerivationType(Enum):
    AGGREGATION = "aggregation"
    TRANSFORMATION = "transformation"
    FILTERING = "filtering"
    ENRICHMENT = "enrichment"
    MATERIALIZATION = "materialization"


class DerivationStrategy(Enum):
    IMMEDIATE = "immediate"
    SCHEDULED = "scheduled"
    ON_DEMAND = "on_demand"
    EVENT_DRIVEN = "event_driven"


class IndexType(Enum):
    BTREE = "btree"
    UNIQUE = "unique"
    COMPOSITE = "composite"
    PARTIAL = "partial"
    FTS = "fts"


class IndexPriority(Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class IndexSource(Enum):
    SCHEMA = "schema"
    RULE_ENGINE = "rule_engine"
    QUERY_ANALYSIS = "query_analysis"
    MANUAL = "manual"
