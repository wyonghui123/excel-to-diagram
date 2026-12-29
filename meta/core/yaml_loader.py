# -*- coding: utf-8 -*-
"""
YAML 元模型加载器

从 YAML 配置文件加载元模型定义，支持：
- 解析 YAML 文件为 MetaObject
- 类型枚举自动映射
- 批量加载目录下所有 YAML 文件
"""

import os
import re
import sys
import pickle
import hashlib
import logging
import difflib
from meta.core import yaml_compat as yaml
from typing import List, Dict, Any, Optional
from pathlib import Path
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


def _verbose() -> bool:
    """是否输出 YAML 加载过程信息（逐文件 Loaded / Skipped）。

    [2026-10-29] 测试入口（TEST_ENTRY=1）默认静默：每次 pytest 进程都要全量
    加载约 150 个 yaml，逐文件 print 会产出约 150 行 / 12KB 终端噪音；一旦用例
    失败，pytest 还会把捕获的 stdout 整段回显，进一步放大。需要排查时设
    META_YAML_VERBOSE=1 打开。
    """
    if os.environ.get('META_YAML_VERBOSE'):
        return True
    return os.environ.get('TEST_ENTRY') != '1'


def _info(msg: str) -> None:
    """加载过程信息输出（受 _verbose 控制）；错误类输出仍走 print，不受影响。"""
    if _verbose():
        print(msg)


@dataclass
class RestrictRule:
    """强依赖检查规则

    condition 语义：与 `<foreign_key> = ?` 用 AND 拼接的 WHERE 附加片段，
    空 = 任何引用行都算命中。它只是声明层常量，引擎不解释其中的业务值。
    """
    table: str
    foreign_key: str
    message: str
    condition: Optional[str] = None

@dataclass
class CascadeRule:
    """级联删除规则"""
    table: str
    where_clause: Optional[str] = None

@dataclass
class SoftDeleteRule:
    """软删除规则（已弃用，保留兼容性）"""
    enabled: bool = False
    soft_delete_field: str = "deleted_at"
    deleted_by_field: str = "deleted_by"

@dataclass
class DeletionPolicy:
    """删除策略配置"""
    restrict_on: List[RestrictRule] = field(default_factory=list)
    cascade_delete: List[str] = field(default_factory=list)
    soft_delete: Optional[SoftDeleteRule] = None
    post_delete: List[Dict[str, Any]] = field(default_factory=list)

@dataclass
class AssociationActionDef:
    """关联操作定义"""
    name: str
    label: str
    handler: str = ""
    readonly: bool = False
    params: List[str] = field(default_factory=list)

@dataclass
class AssociationDefinition:
    """关联关系定义
    
    新增字段说明：
    - cardinality: 基数（many_to_one/one_to_many/many_to_many）
    - hierarchy: 是否参与层级计算
    - foreign_key_field: 外键字段（显式指定）
    - cascade_delete: 是否级联删除
    - polymorphic_type_field: 多态关联的类型字段
    - polymorphic_id_field: 多态关联的ID字段
    - async_delete: 异步删除（默认 false，同步删除）
    """
    name: str
    type: str
    through: Optional[str] = None
    source_key: str = ""
    target_entity: str = ""
    target_key: str = ""
    actions: Dict[str, AssociationActionDef] = field(default_factory=dict)
    
    cardinality: str = "many_to_many"
    hierarchy: bool = False
    foreign_key_field: Optional[str] = None
    cascade_delete: bool = False

    polymorphic_type_field: Optional[str] = None
    polymorphic_id_field: Optional[str] = None
    async_delete: bool = False
    max_cardinality: Optional[int] = None
    allow_reassign: bool = False
    readonly: bool = False  # [FIX 2026-06-09] 详情页/列表页用：true 时隐藏移除/解绑按钮
    # [R-MM-01] 逐条关联语义类型（Spec §3.2）；空串 = association（零行为变化）
    kind: str = ""


# [规则模型 M7-2 2026-11-12] 治理字段注入所需常量/键生成器（均无回向导入，
# 不构成循环依赖）。
from meta.core import rule_type_registry
from meta.core.rule_hit_policy import ORDER_BY
from meta.core.rule_keys import bo_yaml_key

from meta.core.models import (
    MetaObject,
    MetaField,
    MetaRelation,
    MetaIndex,
    MetaAction,
    MetaValidation,
    MetaConstraint,
    MetaComputation,
    MetaDefaultRule,
    MetaAnchorPolicy,
    MetaQuantityLimit,
    MetaStateTransition,
    MetaStateDefinition,
    MetaStateFieldPolicy,
    ValidationGuardDef,
    MetaMilestone,
    MetaTransition,
    MetaDocumentProfile,
    MetaTrigger,
    MetaRule,
    MetaQuery,
    MetaQueryFilter,
    MetaQuerySort,
    MetaFunction,
    SemanticAnnotation,
    ImportExportConfig,
    MetaAlternativeKey,
    MetaFieldSet,
    FieldType,
    RelationType,
    ActionType,
    ValidationSeverity,
    QueryOperator,
    RuleType,
    RuleScope,
    RuleTrigger,
    ObjectType,
    FieldStorage,
    FieldSource,
    ViewConfig,
    ViewSource,
    ViewJoin,
    ViewAggregate,
    ViewFilter,
    VirtualConfig,
    MetricReference,
    registry,
    UIAnnotation,
    PermissionAnnotation,
    I18nKey,
    UIListViewColumn,
    UIListViewConfig,
    UIListViewsConfig,
    UIBoardViewConfig,
    UICalendarViewConfig,
    UIDetailFacet,
    UIDetailViewConfig,
    UIFormColumn,
    UIFormSection,
    UIFormViewConfig,
    UITabConfig,
    UIFilterDefinition,
    UIFilterViewConfig,
    UIViewConfig,
    UIReportConfig,
    UIReportFilterConfig,
    UIReportKpiConfig,
    UIReportChartConfig,
    UIReportTableConfig,
    UIReportDrilldownConfig,
    ActionParameter,
    DeletabilityConfig,
    AddabilityConfig,
    ActionPrecondition,
    ActionEffect,
    ActionBehavior,
    ChangeEventConfig,
    WebhookConfig,
    ChangeNotificationConfig,
    IndexType,
    IndexPriority,
    IndexSource,
    IndexHint,
    CascadeSelectConfig,
    RevisionFieldPolicy,
    MetaRevisionPolicy,
    MetaRevisionLines,
    RevisionLineDefaultPolicy,
    RevisionLineTypePolicy,
)
from meta.core.models_enums import (
    BusinessObjectCategory,
    BoSubCategory,
    ObjectSemanticsCategory,
    SEMANTICS_CATEGORY_ALIASES,
    ARCHETYPE_TO_BO_CATEGORY,
    BO_CATEGORY_VALUE_MAP,
    normalize_association_kind,
)
# [C1 2026-11-21] 声明面完整性闸门（未知键白名单 / 基线 / enforce 开关）。
# 白名单唯一写点在 declaration_schema，本模块只消费，避免两处维护。
from meta.core.declaration_schema import (
    DeclarationError,
    emit_issues,
    enforcement_mode,
    normalize_alternative_predicate,
    validate_declaration,
)
from meta.core.declaration_schema import KNOWN_KEYS as _DECLARATION_KNOWN_KEYS
from meta.core.declaration_refs import (
    validate_cross,
    validate_guard_references,
    validate_local as validate_local_references,
)
# [identity-contract W1 2026-12-24] canonical 身份声明形状 fail-closed（与 MDL-06 同源 validator）
from meta.core.identity_contract import (
    IdentityDeclarationError,
    validate_canonical_declaration,
)


def _derive_object_category(data: Dict[str, Any], source_file: str = "") -> tuple:
    """按 Spec §12.4 R24-R26 派生对象级 bo_category，并归一名义 category。

    优先级（R26）：显式 bo_category（override）
                 > ARCHETYPE_TO_BO_CATEGORY（template）
                 > 默认 MASTER_DATA（absent，由 MetaObject 默认值兜底）

    返回 (bo_category, bo_sub_category, normalized_archetype)；
    normalized_archetype 为 None 表示未声明或不在受控枚举内（不臆造）。
    """
    obj_id = data.get("id", "") or "<unknown>"
    where = source_file or "<memory>"

    _sem = data.get("semantics")
    raw_category = ""
    if isinstance(_sem, dict):
        raw_category = str(_sem.get("category") or "").strip()

    archetype: Optional[ObjectSemanticsCategory] = None
    if raw_category:
        if raw_category in SEMANTICS_CATEGORY_ALIASES:
            # R25：别名先于成员校验归一（读取层），YAML 零改动
            archetype = SEMANTICS_CATEGORY_ALIASES[raw_category]
        else:
            try:
                archetype = ObjectSemanticsCategory(raw_category)
            except ValueError:
                logger.warning(
                    "[R24] %s (%s) semantics.category=%r 不在受控枚举内，"
                    "按未分类处理（bo_category 回落默认值）",
                    obj_id, where, raw_category,
                )

    bo_category: Optional[BusinessObjectCategory] = None
    raw_bo = data.get("bo_category")
    if raw_bo:
        if isinstance(raw_bo, BusinessObjectCategory):
            bo_category = raw_bo
        else:
            bo_category = BO_CATEGORY_VALUE_MAP.get(str(raw_bo).strip())
            if bo_category is None:
                logger.warning(
                    "[R26] %s (%s) bo_category=%r 不是合法取值，"
                    "忽略该声明并回落 archetype 映射",
                    obj_id, where, raw_bo,
                )
    if bo_category is None and archetype is not None:
        bo_category = ARCHETYPE_TO_BO_CATEGORY.get(archetype)

    bo_sub_category: Optional[BoSubCategory] = None
    raw_sub = data.get("bo_sub_category")
    if raw_sub:
        if isinstance(raw_sub, BoSubCategory):
            bo_sub_category = raw_sub
        else:
            try:
                bo_sub_category = BoSubCategory(str(raw_sub).strip())
            except ValueError:
                logger.warning(
                    "[R24] %s (%s) bo_sub_category=%r 不是合法取值，已忽略",
                    obj_id, where, raw_sub,
                )

    return bo_category, bo_sub_category, archetype


FIELD_TYPE_MAP = {
    "string": FieldType.STRING,
    "integer": FieldType.INTEGER,
    "int": FieldType.INTEGER,
    "float": FieldType.FLOAT,
    # 【补 2026-10-06】`number` 是 yaml 侧既有的合法别名（金额 / 数量 / 单据数
    # 三类都用它声明），但此前**未登记进映射** → `parse_field` 静默回落
    # `FieldType.STRING` → 建表落 `VARCHAR(200)`。实测危害：VARCHAR 列上
    # `used_amount + 100.5` 存回的是**文本** `'100.5'`（`typeof` = text），
    # 且字符串比较 `'9' > '10'` 为真 —— 涉及金额上限 / 权重 / 费率 / 金额的
    # 一切 SQL 算术与比较都不可靠。影响面：15 张表 49 处，含
    # `rate_records.rate` / `calc_results.amount` / `calc_details.*` 等核心列
    # （既有测试因 `_to_num` 归一而未暴露）。归入 FLOAT 而非 INTEGER——
    # 金额与数量本就允许小数。
    "number": FieldType.FLOAT,
    # 【补 2026-10-07】与 `number` 同源的漏登记（实测 `parse_field` 逐个取证）：
    # 三者都是 yaml 侧既有写法，此前静默回落 STRING ——
    #   timestamp ×9（created_at / updated_at 被建成 VARCHAR）
    #   decimal   ×3（ai_async_task.cost / task_execution.cost 等**金额存成文本**）
    #   date      ×3（含 rate_record.valid_from / valid_to —— 定价查表的有效期列）
    # 归法同 `number`：date / timestamp → DATETIME，decimal → FLOAT。
    "timestamp": FieldType.DATETIME,
    "date": FieldType.DATETIME,
    "decimal": FieldType.FLOAT,
    "boolean": FieldType.BOOLEAN,
    "bool": FieldType.BOOLEAN,
    "datetime": FieldType.DATETIME,
    "text": FieldType.TEXT,
    "json": FieldType.JSON,
}


class UnknownFieldTypeError(ValueError):
    """yaml 字段 `type:` 取值不在 `FIELD_TYPE_MAP` 中（2026-10-07 起不再静默回落 STRING）。

    【为什么抛错而非回落】`number` / `timestamp` / `date` / `decimal` 四处漏登记的
    历史代价是：金额列被建成 VARCHAR、字符串比较 `'9' > '10'` 为真、日期按文本比较。
    静默回落把这些缺陷全藏成"能跑"。`load_yaml_file` 对本异常**不吞**
    （同 `DeprecatedSchemaSectionError`）——否则一个拼错的类型只会让对象静默消失。
    """


RELATION_TYPE_MAP = {
    "parent_child": RelationType.PARENT_CHILD,
    "reference": RelationType.REFERENCE,
    "many_to_many": RelationType.MANY_TO_MANY,
    "composition": RelationType.COMPOSITION,
}

ACTION_TYPE_MAP = {
    "crud": ActionType.CRUD,
    "batch": ActionType.BATCH,
    "business": ActionType.BUSINESS,
    "custom": ActionType.CUSTOM,
}

SEVERITY_MAP = {
    "error": ValidationSeverity.ERROR,
    "warning": ValidationSeverity.WARNING,
    "info": ValidationSeverity.INFO,
}

OPERATOR_MAP = {
    "eq": QueryOperator.EQ,
    "=": QueryOperator.EQ,
    "ne": QueryOperator.NE,
    "!=": QueryOperator.NE,
    "gt": QueryOperator.GT,
    ">": QueryOperator.GT,
    "ge": QueryOperator.GE,
    ">=": QueryOperator.GE,
    "lt": QueryOperator.LT,
    "<": QueryOperator.LT,
    "le": QueryOperator.LE,
    "<=": QueryOperator.LE,
    "like": QueryOperator.LIKE,
    "ilike": QueryOperator.ILIKE,
    "in": QueryOperator.IN,
    "not_in": QueryOperator.NOT_IN,
    "is_null": QueryOperator.IS_NULL,
    "is_not_null": QueryOperator.IS_NOT_NULL,
    "between": QueryOperator.BETWEEN,
}

# [R6a 2026-11-20] 类型映射唯一真源在 rule_type_registry（不再手写第二份）。
# permission / derivation 同样登记于此，保持未知 type 的显式报错语义不变。
RULE_TYPE_MAP = dict(rule_type_registry.RULE_TYPE_MAP)

RULE_SCOPE_MAP = {
    "field": RuleScope.FIELD,
    "cross_field": RuleScope.CROSS_FIELD,
    "object": RuleScope.OBJECT,
    "cross_object": RuleScope.CROSS_OBJECT,
    "global": RuleScope.GLOBAL,
}

RULE_TRIGGER_MAP = {
    "before_create": RuleTrigger.BEFORE_CREATE,
    "after_create": RuleTrigger.AFTER_CREATE,
    "before_update": RuleTrigger.BEFORE_UPDATE,
    "after_update": RuleTrigger.AFTER_UPDATE,
    "before_delete": RuleTrigger.BEFORE_DELETE,
    "after_delete": RuleTrigger.AFTER_DELETE,
    "before_save": RuleTrigger.BEFORE_SAVE,
    "after_save": RuleTrigger.AFTER_SAVE,
    "on_query": RuleTrigger.ON_QUERY,
    "on_change": RuleTrigger.ON_CHANGE,
    "manual": RuleTrigger.MANUAL,
    "scheduled": RuleTrigger.SCHEDULED,
}

OBJECT_TYPE_MAP = {
    "entity": ObjectType.ENTITY,
    "view": ObjectType.VIEW,
    "virtual": ObjectType.VIRTUAL,
}

FIELD_STORAGE_MAP = {
    "stored": FieldStorage.STORED,
    "virtual": FieldStorage.VIRTUAL,
}

FIELD_SOURCE_MAP = {
    "own": FieldSource.OWN,
    "mapped": FieldSource.MAPPED,
    "computed": FieldSource.COMPUTED,
    "derived": FieldSource.DERIVED,
    "aggregated": FieldSource.AGGREGATED,
}


def parse_index_hint(data: Optional[Dict[str, Any]]) -> Optional[IndexHint]:
    """解析字段级索引提示（借鉴 SAP CDS @AbapCatalog.index + Salesforce IsIndexed）"""
    if not data:
        return None
    
    return IndexHint(
        indexed=data.get("indexed", False),
        unique=data.get("unique", False),
        priority=data.get("priority", "medium"),
        auto_create=data.get("auto_create", True),
        include_in_composite=data.get("include_in_composite", False),
        search_weight=data.get("search_weight", 0),
    )


def parse_semantics(data: Dict[str, Any]) -> SemanticAnnotation:
    """解析语义标注"""
    if not data:
        return SemanticAnnotation()

    # [R-MM-01 R1] kind 五枚举受控校验：空 = 未声明；未知取值告警后置空（按未声明处理）
    kind = str(data.get("kind") or "").strip()
    if kind:
        normalized_kind = normalize_association_kind(kind)
        if normalized_kind is None:
            logger.warning(
                "[R24] semantics.kind=%r 不在受控枚举内"
                "（association/hierarchy/reference/master_detail/derived），按未声明处理",
                kind,
            )
            kind = ""
        else:
            kind = normalized_kind.value
    
    return SemanticAnnotation(
        meaning=data.get("meaning", ""),
        business_key=data.get("business_key", False),
        # [MDM 2026-11-22] CDE 标记必须透传，否则 mastered_by 的 lint 会成为死声明
        cde=bool(data.get("cde", False)),
        display_name=data.get("display_name", False),
        pattern=data.get("pattern", ""),
        examples=data.get("examples", []),
        aliases=data.get("aliases", []),
        category=data.get("category", ""),
        kind=kind,
        hierarchy_level=data.get("hierarchy_level", 0),
        custom=data.get("custom", {}),
        # [P3 2026-10-29] 敏感度分级 + 字段级权限位（缺省空串 = 未标注 / 不受限）
        # 此前这两类键只在 YAML 里"写了"，parse_semantics 未透传 ⇒
        # import_export_service 的 getattr(field.semantics, 'sensitivity', None)
        # 恒为 None（死标记）。此处补齐透传，标记才真正生效。
        sensitivity=data.get("sensitivity", ""),
        # [PII 2026-12-07] pii 声明必须透传，否则 pii_field_guard 读不到加密契约
        pii=data.get("pii", {}) or {},
        read_permission=data.get("read_permission", ""),
        write_permission=data.get("write_permission", ""),
        data_category=data.get("data_category", ""),
        import_visible=data.get("import_visible", True),
        export_visible=data.get("export_visible", True),
        import_order=data.get("import_order", 100),
        virtual=data.get("virtual", False),
        immutable=data.get("immutable", False),
        parent_key=data.get("parent_key", False),
        parent_key_display=data.get("parent_key_display", False),
        mandatory=data.get("mandatory", False),
        readonly_always=data.get("readonly_always", False),
        # [NEW v1.2.3 2026-06-17] Excel 模板专用标记
        parent_key_template_editable=data.get("parent_key_template_editable", ""),
        # [NEW 2026-06-14 BMRD] 父对象 FK 编码显示字段 (如 relationship.source_bo_code)
        # NOTE: parent_key_display 已在 L302 加载, 此处不再重复
        context_field=data.get("context_field", False),
        search_help_for=data.get("search_help_for", None),
        resolve_from_field=data.get("resolve_from_field", ""),
        resolve_to_object=data.get("resolve_to_object", ""),
        resolve_to_field=data.get("resolve_to_field", ""),
        auto_fill=data.get("auto_fill", {}),
        analytics=data.get("analytics", {}),
        index_hint=parse_index_hint(data.get("index_hint", None)),
        redundancy=data.get("redundancy", {}),
        computed_by=data.get("computed_by", ""),
        sort_transform=data.get("sort_transform", {}),
        filter_transform=data.get("filter_transform", {}),
        scope_rules_ref=data.get("scope_rules_ref", ""),
        enum_type_ref=data.get("enum_type_ref", ""),
        enum_join_fields=data.get("enum_join_fields", []),
        # 过滤字段定义（元模型驱动过滤系统）
        filterable=data.get("filterable", False),
        filter_type=data.get("filter_type", "text"),
        filter_label=data.get("filter_label", None),
        filter_placeholder=data.get("filter_placeholder", None),
        filter_default=data.get("filter_default", None),
        filter_scope=data.get("filter_scope", "both"),
        filter_options=data.get("filter_options", []),
        filter_mandatory=data.get("filter_mandatory", False),
        filter_operator=data.get("filter_operator", "eq"),
        identity_binding=data.get("identity_binding", "") or "",
        identity_binding_reason=data.get("identity_binding_reason", "") or "",
    )


def parse_import_export_config(data: Dict[str, Any]) -> ImportExportConfig:
    """解析导入导出配置"""
    if not data:
        return ImportExportConfig()
    
    return ImportExportConfig(
        import_enabled=data.get("import_enabled", True),
        export_enabled=data.get("export_enabled", True),
        cascade_export=data.get("cascade_export", True),
        cascade_import=data.get("cascade_import", True),
        conflict_strategy=data.get("conflict_strategy", "upsert"),
        conflict_key=data.get("conflict_key", ""),
        description_for_agent=data.get("description_for_agent", ""),
    )


def parse_master_data_profile(raw: Any, obj_id: str = "",
                              source_file: str = "") -> Dict[str, Any]:
    """解析 ``master_data_profile`` 块（EM-P0-1 / B1-0）。

    缺省 ``{}``；非映射 / 未知键 / 缺必填键 / 词表外取值在加载期直接报错。
    键白名单唯一真源 = ``declaration_schema.KNOWN_KEYS['master_data_profile']``。
    """
    if raw is None:
        return {}
    from meta.core.declaration_schema import (
        ERROR,
        KNOWN_KEYS,
        validate_master_data_profile_merge,
    )
    where = "{0} ({1})".format(obj_id or '?', source_file or '?')
    if not isinstance(raw, dict):
        raise ValueError(
            "[master_data_profile] {0}: 必须是映射".format(where))
    unknown = set(raw) - set(KNOWN_KEYS['master_data_profile'])
    if unknown:
        raise ValueError(
            "[master_data_profile] {0}: 未知键 {1}".format(
                where, sorted(unknown)))
    for key in ('kind', 'domain', 'owner', 'sharing'):
        if key not in raw:
            raise ValueError(
                "[master_data_profile] {0}: 缺少必填键 {1}".format(where, key))
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                "[master_data_profile] {0}: {1} 必须是非空字符串".format(where, key))
    from meta.core.masterdata_registry import load_scope_config
    scope = load_scope_config()
    for key, allowed_key in (('kind', 'kinds'), ('domain', 'domains'),
                             ('sharing', 'sharings')):
        if raw[key] not in scope[allowed_key]:
            raise ValueError(
                "[master_data_profile] {0}: {1}={2!r} 不在允许集合内".format(
                    where, key, raw[key]))
    if 'change_fields' in raw:
        fields = raw.get('change_fields')
        if (not isinstance(fields, list) or not fields
                or any(not isinstance(item, str) or not item.strip()
                       for item in fields)):
            raise ValueError(
                "[master_data_profile] {0}: change_fields 必须是非空字符串列表".format(
                    where))
        if len(set(fields)) != len(fields):
            raise ValueError(
                "[master_data_profile] {0}: change_fields 存在重复项".format(where))
    # [B1-0b 2026-12-23] merge 块加载期硬校验（与 validate_declaration 同源）
    merge_issues = [item for item in validate_master_data_profile_merge(raw, source_file)
                    if item.level == ERROR]
    if merge_issues:
        raise ValueError(
            "[master_data_profile] {0}: merge 声明非法: {1}".format(
                where, '; '.join(item.message for item in merge_issues)))
    return dict(raw)


#: [MTD 2026-12-23] 系统对象声明键/角色（与 declaration_schema.KNOWN_KEYS 同口径）
_SYSTEM_OBJECT_KEYS = frozenset({
    "role", "derived_from", "constraint", "owner", "write_owner", "reason",
})
_SYSTEM_OBJECT_ROLES = frozenset({"derived_view", "system_reference"})
_SYSTEM_OBJECT_CONSTRAINT_KEYS = frozenset({"field", "value", "values"})
#: [MTD 2026-12-23] 字段只读快照失效策略（D-MTD-08）
_SNAPSHOT_SOURCE_KEYS = frozenset({
    "object", "field", "via", "sync", "invalidation", "ttl_seconds",
})
_SNAPSHOT_INVALIDATION_VALUES = frozenset({"read_through", "on_write", "ttl"})


def parse_system_object(raw: Any, obj_id: str = "",
                        source_file: str = "") -> Dict[str, Any]:
    """解析 ``system_object`` 块（D-MTD-02）。

    只做形态/枚举校验；derived_from 指向、视图一致性与三分类互斥由
    metadata_model_lint（L-M9/L-M10）与 masterdata_target_contract 统一校验。
    """
    if raw is None:
        return {}
    where = "{0} ({1})".format(obj_id or '?', source_file or '?')
    if not isinstance(raw, dict):
        raise ValueError("[system_object] {0}: 必须是映射".format(where))
    unknown = set(raw) - _SYSTEM_OBJECT_KEYS
    if unknown:
        raise ValueError(
            "[system_object] {0}: 未知键 {1}".format(where, sorted(unknown)))
    role = raw.get('role')
    if role not in _SYSTEM_OBJECT_ROLES:
        raise ValueError(
            "[system_object] {0}: role 非法 {1!r}（允许 derived_view/system_reference）".format(
                where, role))
    for key in ('owner', 'reason'):
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                "[system_object] {0}: {1} 必须是非空字符串".format(where, key))
    if len(str(raw.get('reason')).strip()) < 8:
        raise ValueError(
            "[system_object] {0}: reason 必须为可读理由（去空白≥8 字符）".format(where))
    derived_from = raw.get('derived_from')
    if role == 'derived_view' and (
            not isinstance(derived_from, str) or not derived_from.strip()):
        raise ValueError(
            "[system_object] {0}: role=derived_view 必须声明 derived_from".format(where))
    if derived_from is not None and (
            not isinstance(derived_from, str) or not derived_from.strip()):
        raise ValueError(
            "[system_object] {0}: derived_from 必须是非空字符串".format(where))
    write_owner = raw.get('write_owner')
    if write_owner is not None and (
            not isinstance(write_owner, str) or not write_owner.strip()):
        raise ValueError(
            "[system_object] {0}: write_owner 必须是非空字符串".format(where))
    constraint = raw.get('constraint')
    if constraint is not None:
        if not isinstance(constraint, dict):
            raise ValueError(
                "[system_object] {0}: constraint 必须是映射 {{field, value|values}}".format(
                    where))
        unknown_c = set(constraint) - _SYSTEM_OBJECT_CONSTRAINT_KEYS
        if unknown_c:
            raise ValueError(
                "[system_object] {0}: constraint 未知键 {1}".format(
                    where, sorted(unknown_c)))
        field_name = constraint.get('field')
        if not isinstance(field_name, str) or not field_name.strip():
            raise ValueError(
                "[system_object] {0}: constraint.field 必须是非空字符串".format(where))
        if 'value' not in constraint and 'values' not in constraint:
            raise ValueError(
                "[system_object] {0}: constraint 必须声明 value 或 values".format(where))
    return dict(raw)


def parse_snapshot_source(raw: Any) -> Dict[str, Any]:
    """解析字段级 ``snapshot_source``（含 invalidation / ttl_seconds）。"""
    if raw in (None, ""):
        return {}
    if not isinstance(raw, dict):
        raise ValueError("[snapshot_source] 必须是映射")
    unknown = set(raw) - _SNAPSHOT_SOURCE_KEYS
    if unknown:
        raise ValueError(
            "[snapshot_source] 未知键 {0}".format(sorted(unknown)))
    invalidation = raw.get('invalidation')
    if invalidation is not None and invalidation not in _SNAPSHOT_INVALIDATION_VALUES:
        raise ValueError(
            "[snapshot_source] invalidation 非法: {0!r}（允许 read_through/on_write/ttl）".format(
                invalidation))
    ttl_seconds = raw.get('ttl_seconds')
    if ttl_seconds is not None and (
            not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool)
            or ttl_seconds <= 0):
        raise ValueError(
            "[snapshot_source] ttl_seconds 必须是正整数（实际 {0!r}）".format(ttl_seconds))
    if invalidation == 'ttl' and ttl_seconds is None:
        raise ValueError(
            "[snapshot_source] invalidation=ttl 必须声明 ttl_seconds")
    return dict(raw)

def parse_temporal_semantics(raw: Any, obj_id: str = "",
                             source_file: str = "") -> str:
    """[B1-0c 2026-12-23] 解析顶层 ``temporal_semantics``（half_open | as_of_latest）。

    缺省返回 ``''``（未声明）；词表外取值在加载期直接报错。
    """
    if raw in (None, ''):
        return ''
    from meta.core.declaration_schema import TEMPORAL_SEMANTICS_VALUES
    if not isinstance(raw, str) or raw not in TEMPORAL_SEMANTICS_VALUES:
        raise ValueError(
            "[temporal_semantics] {0} ({1}): 取值必须是 {2}（实际 {3!r}）".format(
                obj_id or '?', source_file or '?',
                '/'.join(sorted(TEMPORAL_SEMANTICS_VALUES)), raw))
    return raw



def parse_alternative_keys(raw: Any, fields: List[MetaField],
                           obj_id: str = "",
                           source_file: str = "") -> List[MetaAlternativeKey]:
    """解析 ``alternative_keys:`` 段（身份语义 SSOT）。

    声明错误在加载期直接失败（与 metrics 段同口径），避免「写了不生效」：
      · 段必须是列表，项必须是映射；
      · id 必填且对象内唯一；
      · fields 必须是非空字段 id 列表，且字段存在、非 virtual；
      · 每对象最多 1 个 primary，且 primary 必须 unique。
    """
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ValueError(
            "[keys] {0}: alternative_keys 必须是列表（{1}）".format(
                obj_id, source_file or "?"))
    field_map = {f.id: f for f in fields}
    seen_ids = set()
    primary_count = 0
    result: List[MetaAlternativeKey] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(
                "[keys] {0}: alternative_keys[{1}] 必须是映射".format(
                    obj_id, index))
        key_id = str(item.get("id") or "").strip()
        if not key_id:
            raise ValueError(
                "[keys] {0}: alternative_keys[{1}] 缺少 id".format(obj_id, index))
        if key_id in seen_ids:
            raise ValueError(
                "[keys] {0}: alternative_keys id 重复: {1}".format(obj_id, key_id))
        seen_ids.add(key_id)

        raw_fields = item.get("fields")
        if not isinstance(raw_fields, list) or not raw_fields:
            raise ValueError(
                "[keys] {0}.{1}: fields 必须是非空列表".format(obj_id, key_id))
        key_fields: List[str] = []
        for raw_field in raw_fields:
            if not isinstance(raw_field, str) or not raw_field.strip():
                raise ValueError(
                    "[keys] {0}.{1}: fields 含非法项 {2!r}".format(
                        obj_id, key_id, raw_field))
            field_id = raw_field.strip()
            field = field_map.get(field_id)
            if field is None:
                raise ValueError(
                    "[keys] {0}.{1}: 字段 {2!r} 不存在".format(
                        obj_id, key_id, field_id))
            if (getattr(field.storage, "value", "") == "virtual"
                    or bool(getattr(field.semantics, "virtual", False))):
                raise ValueError(
                    "[keys] {0}.{1}: 字段 {2!r} 是 virtual，不能作为替代键".format(
                        obj_id, key_id, field_id))
            key_fields.append(field_id)

        unique = bool(item.get("unique", True))
        primary = bool(item.get("primary", False))
        if primary:
            primary_count += 1
            if primary_count > 1:
                raise ValueError(
                    "[keys] {0}: primary 替代键最多 1 个".format(obj_id))
            if not unique:
                raise ValueError(
                    "[keys] {0}.{1}: primary 必须 unique".format(obj_id, key_id))

        predicate, predicate_error = normalize_alternative_predicate(
            item.get("predicate"))
        if predicate_error:
            raise ValueError(
                "[keys] {0}.{1}: {2}".format(obj_id, key_id, predicate_error))
        if predicate is not None:
            pred_field = field_map.get(predicate['field'])
            if pred_field is None:
                raise ValueError(
                    "[keys] {0}.{1}: predicate.field {2!r} 不存在".format(
                        obj_id, key_id, predicate['field']))
            if (getattr(pred_field.storage, "value", "") == "virtual"
                    or bool(getattr(pred_field.semantics, "virtual", False))):
                raise ValueError(
                    "[keys] {0}.{1}: predicate.field {2!r} 是 virtual".format(
                        obj_id, key_id, predicate['field']))

        result.append(MetaAlternativeKey(
            id=key_id,
            fields=key_fields,
            unique=unique,
            lookup=bool(item.get("lookup", False)),
            primary=primary,
            predicate=predicate,
        ))

    # primary 与字段级 business_key 是同一事实的两种写法，必须一致（禁止双真源）
    primary_keys = [key for key in result if key.primary]
    if primary_keys:
        business_fields = {
            field.id for field in fields
            if getattr(getattr(field, "semantics", None), "business_key", False)
            and getattr(getattr(field, "storage", None), "value", "") != "virtual"
            and not getattr(getattr(field, "semantics", None), "virtual", False)
        }
        if business_fields:
            primary_fields = set(primary_keys[0].fields)
            if primary_fields != business_fields:
                raise ValueError(
                    "[keys] {0}.{1}: primary 与 business_key 不一致"
                    "（primary={2}, business_key={3}）".format(
                        obj_id, primary_keys[0].id,
                        sorted(primary_fields), sorted(business_fields)))
    return result


def parse_field_sets(raw: Any, obj_id: str = "",
                     source_file: str = "") -> List[MetaFieldSet]:
    """解析 ``field_sets:`` 段（命名的非渲染字段子集）。

    加载期只做结构校验（引用存在性 / virtual 交由 lint_metamodel --field-sets）：
      · 段必须是列表，项必须是映射；
      · id 必填且对象内唯一；
      · fields 必须是非空字符串列表，同一集合内不重复。
    """
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ValueError(
            "[field-set] {0}: field_sets 必须是列表（{1}）".format(
                obj_id, source_file or "?"))
    seen_ids = set()
    result: List[MetaFieldSet] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(
                "[field-set] {0}: field_sets[{1}] 必须是映射".format(obj_id, index))
        set_id = str(item.get("id") or "").strip()
        if not set_id:
            raise ValueError(
                "[field-set] {0}: field_sets[{1}] 缺少 id".format(obj_id, index))
        if set_id in seen_ids:
            raise ValueError(
                "[field-set] {0}: field_sets id 重复: {1}".format(obj_id, set_id))
        seen_ids.add(set_id)

        raw_fields = item.get("fields")
        if not isinstance(raw_fields, list) or not raw_fields:
            raise ValueError(
                "[field-set] {0}.{1}: fields 必须是非空列表".format(obj_id, set_id))
        fields: List[str] = []
        for raw_field in raw_fields:
            if not isinstance(raw_field, str) or not raw_field.strip():
                raise ValueError(
                    "[field-set] {0}.{1}: fields 含非法项 {2!r}".format(
                        obj_id, set_id, raw_field))
            field_id = raw_field.strip()
            if field_id in fields:
                raise ValueError(
                    "[field-set] {0}.{1}: 字段 {2!r} 重复".format(
                        obj_id, set_id, field_id))
            fields.append(field_id)

        result.append(MetaFieldSet(
            id=set_id,
            name=str(item.get("name") or ""),
            fields=fields,
            deprecated=bool(item.get("deprecated", False)),
        ))
    return result


def parse_audit_action_config(data: Dict[str, Any]) -> "AuditActionConfig":
    """解析单个动作的审计配置"""
    from meta.core.models import AuditActionConfig
    return AuditActionConfig(
        enabled=data.get("enabled", True),
        fields=data.get("fields", "all"),
        exclude=data.get("exclude", []),
        log_message=data.get("log_message", ""),
    )


def _parse_retention_months(value: Any) -> Optional[int]:
    """[P4-5b] `audit.retention_months`：缺省 None（继承审计 category 的保留期）。

    只有显式声明为正整数才返回该值；非法/非正数告警并视为未声明，
    避免「写错一个数就静默沿用旧默认」，也避免与 category 策略形成第二真源。
    """
    if value is None or value == "":
        return None
    try:
        months = int(value)
    except (TypeError, ValueError):
        logger.warning("[yaml] audit.retention_months 非法: %r，按未声明处理", value)
        return None
    if months <= 0:
        logger.warning("[yaml] audit.retention_months 必须为正: %r，按未声明处理", value)
        return None
    return months


def parse_audit_config(data: Dict[str, Any]) -> "AuditConfig":
    """解析审计日志配置"""
    from meta.core.models import AuditConfig, AuditActionConfig, AuditHistoryConfig
    if not data:
        return AuditConfig()

    config = AuditConfig(
        enabled=data.get("enabled", True),
        retention_months=_parse_retention_months(data.get("retention_months")),
    )

    if "create" in data:
        config.create = parse_audit_action_config(data["create"])
    if "update" in data:
        config.update = parse_audit_action_config(data["update"])
    if "delete" in data:
        config.delete = parse_audit_action_config(data["delete"])
    if "associate" in data:
        config.associate = parse_audit_action_config(data["associate"])
    # [P4-5b] dissociate 已有模型字段但此前未解析（129 个对象声明却恒为默认值）
    if "dissociate" in data:
        config.dissociate = parse_audit_action_config(data["dissociate"])

    if "actions" in data:
        for action_name, action_data in data["actions"].items():
            config.actions[action_name] = parse_audit_action_config(action_data)

    # [FIX BUG-V048 2026-07-06 dev agent] 解析 audit.history (V046 yaml 配置的入口)
    # 例: audit: { history: { excluded_child_object_types: [sub_domain, ...] } }
    if "history" in data and isinstance(data["history"], dict):
        config.history = AuditHistoryConfig(
            excluded_child_object_types=list(data["history"].get("excluded_child_object_types", []) or [])
        )

    return config


def parse_render_hints(data: Dict[str, Any]) -> Optional["RenderHints"]:
    """解析渲染提示"""
    if not data or "render_hints" not in data:
        return None
    rh = data["render_hints"]
    from meta.core.models import RenderHints
    return RenderHints(
        searchable=rh.get("searchable", True),
        sortable=rh.get("sortable", True),
        prominent=rh.get("prominent", False),
        display_mode=rh.get("display_mode", "auto"),
        hidden_if_empty=rh.get("hidden_if_empty", False),
        show_in_summary=rh.get("show_in_summary", True),
        show_in_detail=rh.get("show_in_detail", True),
        show_in_list=rh.get("show_in_list", True),
        column_width=rh.get("column_width", 0),
        min_width=rh.get("min_width", 0),
        max_width=rh.get("max_width", 0),
        text_align=rh.get("text_align", "left"),
        format_pattern=rh.get("format_pattern", ""),
        placeholder=rh.get("placeholder", ""),
        help_text=rh.get("help_text", ""),
    )


def parse_value_help(data: Dict[str, Any]) -> Optional["ValueHelpConfig"]:
    """解析值帮助配置（支持统一三层架构和旧版兼容）"""
    if not data or "value_help" not in data:
        return None
    vh = data["value_help"]
    from meta.core.models import (
        ValueHelpConfig, ValueHelpSource, ValueHelpBehavior, ValueHelpPresentation,
        ValueHelpParameterBinding, ValueHelpOutMapping, ValueHelpDisplayColumn,
    )

    if any(k in vh for k in ("source", "behavior", "presentation")):
        source = None
        if "source" in vh:
            sd = vh["source"]
            source = ValueHelpSource(
                type=sd.get("type", "enum"),
                enum_type_id=sd.get("enum_type_id", ""),
                filter_by_dimension=sd.get("filter_by_dimension", {}),
                value_filter=sd.get("value_filter", {}),
                depends_on=sd.get("depends_on", {}) or {},
                sort_by=sd.get("sort_by", ""),
                i18n_join_fields=sd.get("i18n_join_fields", []),
                default_value_code=sd.get("default_value_code", ""),
                target_bo=sd.get("target_bo", ""),
                value_field=sd.get("value_field", "id"),
                display_field=sd.get("display_field", "name"),
                code_field=sd.get("code_field", "code"),
                display_target_bo=sd.get("display_target_bo", ""),
                detail_target_bo=sd.get("detail_target_bo", ""),
                detail_target_id_field=sd.get("detail_target_id_field", ""),
                hierarchy=sd.get("hierarchy", {}),
                apply_target_permissions=sd.get("apply_target_permissions", True),
                endpoint=sd.get("endpoint", ""),
                params=sd.get("params", {}),
                write_scope_policy=sd.get("write_scope_policy", "none"),
                scope_group=sd.get("scope_group"),
                scope_inherit_from=sd.get("scope_inherit_from"),
            )

        behavior = None
        if "behavior" in vh:
            bd = vh["behavior"]
            param_bindings = []
            for pb in bd.get("parameter_bindings", []):
                param_bindings.append(ValueHelpParameterBinding(
                    local_field=pb.get("local_field", ""),
                    target_field=pb.get("target_field", ""),
                    required=pb.get("required", False),
                    constant=pb.get("constant", ""),
                ))
            out_mappings = []
            for om in bd.get("out_mappings", []):
                out_mappings.append(ValueHelpOutMapping(
                    value_help_field=om.get("value_help_field", ""),
                    local_field=om.get("local_field", ""),
                ))

            cascade_selects = []
            for cs in bd.get("cascade_select", []):
                cascade_selects.append(CascadeSelectConfig(
                    parent_field=cs.get("parent_field", ""),
                    child_field=cs.get("child_field", ""),
                    cascade_source=cs.get("cascade_source", ""),
                    cascade_field=cs.get("cascade_field", ""),
                    required=cs.get("required", False),
                ))

            for cs in bd.get("cascade_select", []):
                param_bindings.append(ValueHelpParameterBinding(
                    local_field=cs.get("child_field", ""),
                    target_field=cs.get("cascade_field", ""),
                    required=cs.get("required", False),
                ))

            behavior = ValueHelpBehavior(
                binding_strength=bd.get("binding_strength", "strict"),
                validation=bd.get("validation", True),
                search_fields=bd.get("search_fields", []),
                min_search_length=bd.get("min_search_length", 0),
                debounce_ms=bd.get("debounce_ms", 300),
                multiple=bd.get("multiple", None),
                parameter_bindings=param_bindings,
                out_mappings=out_mappings,
                cascade_select=cascade_selects,
                enabled_condition=bd.get("enabled_condition", ""),
                exclude_self=bd.get("exclude_self", False),
            )

        presentation = None
        if "presentation" in vh:
            pd = vh["presentation"]
            display_cols = []
            for dc in pd.get("display_columns", []):
                display_cols.append(ValueHelpDisplayColumn(
                    field=dc.get("field", ""),
                    label=dc.get("label", ""),
                    width=dc.get("width", 0),
                    sortable=dc.get("sortable", True),
                ))
            presentation = ValueHelpPresentation(
                result_type=pd.get("result_type", "dropdown"),
                display_mode=pd.get("display_mode", "flat"),
                display_columns=display_cols,
                sort_by=pd.get("sort_by", []),
                page_size=pd.get("page_size", 50),
                display_format=pd.get("display_format", ""),
                color_mapping=pd.get("color_mapping", {}),
            )

        return ValueHelpConfig(
            source=source,
            behavior=behavior,
            presentation=presentation,
        )

    return ValueHelpConfig(
        validation=vh.get("validation", False),
        validation_message=vh.get("validation_message", ""),
        distinct=vh.get("distinct", True),
        label=vh.get("label", ""),
        enabled_condition=vh.get("enabled_condition", ""),
    )


_COL_SPAN_RANGE = (1, 4)


def _parse_col_span(value: Any) -> Optional[int]:
    """解析字段跨列（1..4）。

    [UI 元数据聚合 2026-11-13] 校验放在反序列化处：非法值（非整数 / 越界）
    降级为 None 并 warning，不抛异常阻断整库加载。
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        span = int(value)
    except (TypeError, ValueError):
        logger.warning("[YAML Loader] col_span 非整数，已忽略: %r", value)
        return None
    if not (_COL_SPAN_RANGE[0] <= span <= _COL_SPAN_RANGE[1]):
        logger.warning("[YAML Loader] col_span 越界(1..4)，已忽略: %r", value)
        return None
    return span


def _parse_col_span_map(raw: Any) -> Dict[str, int]:
    """解析分区级字段跨列表：逐个字段复用 _parse_col_span 过滤非法值。"""
    if not isinstance(raw, dict):
        return {}
    result: Dict[str, int] = {}
    for field_id, value in raw.items():
        span = _parse_col_span(value)
        if span is not None:
            result[str(field_id)] = span
    return result


def _parse_section_tabs(tabs_data: Any, known_keys) -> List[UITabConfig]:
    """解析分区分组 tab（section_keys 引用分区 key）。

    引用不存在的 section key 的 tab 丢弃 + warning，其余保留；
    非分组形态（无 section_keys 的 tab，如内容取数 tab）不在此处处理。
    """
    known = {k for k in known_keys if k}
    result: List[UITabConfig] = []
    for item in tabs_data or []:
        if not isinstance(item, dict):
            continue
        raw_keys = item.get("section_keys")
        if not isinstance(raw_keys, list):
            continue
        keys = [str(k) for k in raw_keys if k]
        missing = [k for k in keys if k not in known]
        if missing:
            logger.warning(
                "[YAML Loader] tab %s 引用不存在的 section key: %s，已丢弃",
                item.get("key") or item.get("id"), missing,
            )
            continue
        result.append(UITabConfig(
            key=str(item.get("key") or item.get("id") or ""),
            label=str(item.get("label") or ""),
            section_keys=keys,
        ))
    return result


def parse_ui_annotation(data: Dict[str, Any]) -> UIAnnotation:
    """解析 UI 注解"""
    if not data:
        return UIAnnotation()

    visible_when_raw = data.get("visible_when")
    visible_when = (
        visible_when_raw
        if isinstance(visible_when_raw, str) and visible_when_raw.strip()
        else None
    )

    return UIAnnotation(
        lineItem=data.get("lineItem"),
        fieldGroup=data.get("fieldGroup"),
        fieldGroupPosition=data.get("fieldGroupPosition", 100),
        widget=data.get("widget", "input"),
        visible=data.get("visible", True),
        editable=data.get("editable", True),
        readonly=data.get("readonly", False),
        hidden_in_detail=data.get("hidden_in_detail", False),
        hidden_in_form=data.get("hidden_in_form", False),
        hidden_in_list=data.get("hidden_in_list", False),
        width=data.get("width", "auto"),
        placeholder=data.get("placeholder", ""),
        i18n_key=data.get("i18n_key", ""),
        relation=data.get("relation", ""),
        display_field=data.get("display_field", ""),
        depends_on=data.get("depends_on", ""),
        cascade_group=data.get("cascade_group", ""),
        cascade_level=data.get("cascade_level", 0),
        options=data.get("options", []),
        render_hints=parse_render_hints(data),
        value_help=parse_value_help(data),
        visible_when=visible_when,
        col_span=_parse_col_span(data.get("col_span")),
        # [M0] 字段级条件只读 + 角色过滤（仅接受 dict；非法降级为 None，不抛错）
        readonly_when=(
            data.get("readonly_when") if isinstance(data.get("readonly_when"), dict) else None
        ),
        roles=[str(r) for r in (data.get("roles") or []) if isinstance(r, str) and r],
        # [13.10 B1] 条件必填：同 readonly_when 口径，只接受 dict
        required_when=(
            data.get("required_when") if isinstance(data.get("required_when"), dict) else None
        ),
    )


def parse_permission_annotation(data: Dict[str, Any]) -> PermissionAnnotation:
    """解析权限注解"""
    if not data:
        return PermissionAnnotation()

    return PermissionAnnotation(
        readable=data.get("readable", True),
        writable=data.get("writable", True),
        roles=data.get("roles", []),
    )


def parse_policy_rule(data: Dict[str, Any]) -> 'PolicyRule':
    """解析策略规则"""
    from meta.core.models import PolicyRule
    return PolicyRule(
        when_expr=data.get("when"),
        value=data.get("value"),
        default=data.get("default", False),
    )


def parse_editable_policy(data: Dict[str, Any]) -> 'EditablePolicy':
    """解析可编辑策略"""
    from meta.core.models import EditablePolicy, PolicyRule
    determination_data = data.get("determination", [])
    determination = [parse_policy_rule(d) for d in determination_data]
    return EditablePolicy(
        determination=determination,
        default=data.get("default", True),
    )


def parse_visible_policy(data: Dict[str, Any]) -> 'VisiblePolicy':
    """解析可见性策略"""
    from meta.core.models import VisiblePolicy, PolicyRule
    determination_data = data.get("determination", [])
    determination = [parse_policy_rule(d) for d in determination_data]
    return VisiblePolicy(
        determination=determination,
        default=data.get("default", True),
    )


def parse_required_policy(data: Dict[str, Any]) -> 'RequiredPolicy':
    """解析必填性策略"""
    from meta.core.models import RequiredPolicy, PolicyRule
    determination_data = data.get("determination", [])
    determination = [parse_policy_rule(d) for d in determination_data]
    return RequiredPolicy(
        determination=determination,
        default=data.get("default", False),
    )


def parse_field_policy(data: Dict[str, Any]) -> 'FieldPolicy':
    """解析字段策略"""
    from meta.core.models import FieldPolicy
    editable_policy = None
    visible_policy = None
    required_policy = None
    
    if "editable" in data:
        editable_policy = parse_editable_policy(data["editable"])
    
    if "visible" in data:
        visible_policy = parse_visible_policy(data["visible"])
    
    if "required" in data:
        required_policy = parse_required_policy(data["required"])
    
    return FieldPolicy(
        editable=editable_policy,
        visible=visible_policy,
        required=required_policy,
    )


def parse_i18n_key(data: Dict[str, Any]) -> I18nKey:
    """解析多语言 Key"""
    if not data:
        return I18nKey(key="", default_text="")
    
    if isinstance(data, str):
        return I18nKey(key=data, default_text="")
    
    return I18nKey(
        key=data.get("key", ""),
        default_text=data.get("default_text", ""),
    )


def _convert_filter_options_value(options: List[Any]) -> List[Dict[str, Any]]:
    """转换过滤器选项中的布尔值为整数
    
    YAML 解析器可能将 1/0 转换为布尔值，这会导致过滤匹配失败。
    因为数据库中存储的是整数（1/0），而不是布尔值（True/False）。
    """
    result = []
    for opt in options:
        if isinstance(opt, dict):
            value = opt.get("value", "")
            if value is True:
                value = 1
            elif value is False:
                value = 0
            result.append({
                "value": value,
                "label": opt.get("label", ""),
                "color": opt.get("color", ""),
            })
        else:
            result.append({"value": str(opt), "label": str(opt)})
    return result


def parse_ui_list_view_column(data: Dict[str, Any]) -> UIListViewColumn:
    """解析列表视图列配置"""
    # 解析 filter_options，确保布尔值被正确转换
    raw_filter_options = data.get("filter_options", [])
    filter_options = _convert_filter_options_value(raw_filter_options) if raw_filter_options else []
    # [FIX 2026-06-10] 解析 enum_values (跟 filter_options 格式相同: [{value, label, color}])
    raw_enum_values = data.get("enum_values", [])
    enum_values = _convert_filter_options_value(raw_enum_values) if raw_enum_values else []
    # [FIX 2026-06-13] 列级 value_help: 兼容 value_help (YAML 风格) 和 value_help_config (API 风格)
    col_value_help = data.get("value_help") or data.get("value_help_config") or {}

    return UIListViewColumn(
        key=data.get("key") or data.get("field", ""),
        title=data.get("title") or data.get("label") or data.get("field", ""),  # title fallback to field
        width=data.get("width", "auto"),
        position=data.get("position", 100),
        importance=data.get("importance", "medium"),
        sortable=data.get("sortable", True),
        filterable=data.get("filterable", True),  # 单一事实原则：默认所有字段都可过滤
        filter_type=data.get("filter_type", ""),  # 过滤器类型
        filter_options=filter_options,  # 过滤器选项
        filter_placeholder=data.get("filter_placeholder", ""),  # 过滤器占位符
        i18n_key=data.get("i18n_key", ""),
        field_type=data.get("field_type", "") or data.get("type", ""),  # field_type fallback to type
        format=data.get("format", ""),  # 格式化类型
        enum_type=data.get("enum_type", ""),  # [FIX 2026-06-10] 枚举类型
        # [HCM P1 T14] 关联列展示值来源（外部键 → 名称字段）
        display_field=data.get("display_field", ""),
        enum_values=enum_values,  # [FIX 2026-06-10] 枚举值
        options=data.get("options", []),
        computed=data.get("computed", False),
        computation=data.get("computation", {}),
        editable=data.get("editable", True),  # 是否可编辑，默认True
        default_visible=data.get("defaultVisible", data.get("default_visible", True)),  # 默认可见性
        # [FIX v1.0.9 2026-06-10] 隐藏配置 (让 list 列也能遵守 hidden_in_form)
        hidden_in_form=data.get("hidden_in_form", False),
        hidden_in_detail=data.get("hidden_in_detail", False),
        hidden_in_list=data.get("hidden_in_list", False),
        # [FIX 2026-06-10] 列头过滤时使用的 API 参数名 (默认与 key 相同)
        api_param_key=data.get("api_param_key", ""),
        # [FIX 2026-06-13] FK 列配置: 是否纳入顶部 keyword search
        searchable=data.get("searchable", True),
        # [FIX 2026-06-13] FK 列的 value_help 配置 (YAML 写 value_help, 内部存 value_help_config)
        value_help=col_value_help,
        # [M0 2026-11-16] 条件可见性 / 角色过滤：结构非法由 lint 硬失败，
        #   加载期只做类型降级（不新增抛错路径，避免配错导致对象整体加载失败）。
        visible_when=data.get("visible_when") if isinstance(data.get("visible_when"), dict) else {},
        roles=[str(r) for r in (data.get("roles") or []) if isinstance(r, str) and r],
        # [13.10 B2 2026-12-13] 条件告警样式：加载期只做类型降级，语义校验在 ui-meta 下发时完成
        criticality=data.get("criticality") if isinstance(data.get("criticality"), dict) else {},
        renderer=str(data.get("renderer") or ""),
        renderer_options=data.get("renderer_options") if isinstance(data.get("renderer_options"), dict) else {},
    )


# ---------------------------------------------------------------------------
# [S8 2026-11-16] 声明式数据源 / 指标 / 动作副作用校验
#   见 docs/specs/plan-integration-p1p2-2026-11-16.md §6.8 S8-1。
#   只在 `list.data_source` 已声明时启用严格校验（纯加性：其余对象行为不变），
#   任何非法声明都在加载期抛 ValueError，不静默降级。
# ---------------------------------------------------------------------------
_LIST_API_PREFIX = '/api/'
_LIST_HTTP_METHODS = ('get', 'post', 'put', 'delete')
_LIST_ACTION_POSITIONS = ('row', 'toolbar')
_LIST_ACTION_DIALOGS = ('form', 'none')
_DOT_PATH_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$')
_PLACEHOLDER_RE = re.compile(r'\{([^{}]*)\}')


def _require_api_url(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.startswith(_LIST_API_PREFIX):
        raise ValueError(f'{where}: url 必须以 {_LIST_API_PREFIX} 开头，实际为 {value!r}')
    return value


def _validate_placeholders(template: str, where: str) -> None:
    """占位符只允许 `{row.<点路径>}` 与 `{id}`（其余一律拒绝）。"""
    for raw in _PLACEHOLDER_RE.findall(template):
        token = raw.strip()
        if token == 'id':
            continue
        if token.startswith('row.') and _DOT_PATH_RE.match(token[4:]):
            continue
        raise ValueError(
            f'{where}: 不允许的占位符 {{{raw}}}（只支持 {{row.<field>}} / {{id}}）')


def _parse_list_data_source(data: Any, where: str) -> Dict[str, Any]:
    if not data:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f'{where}: 必须是对象')
    url = _require_api_url(data.get('url'), where)
    _validate_placeholders(url, where)
    method = str(data.get('method') or 'get').lower()
    if method not in _LIST_HTTP_METHODS:
        raise ValueError(f'{where}.method: 只支持 {_LIST_HTTP_METHODS}，实际为 {method!r}')

    items_path = str(data.get('items_path') or '')
    total_path = str(data.get('total_path') or '')
    for name, path in (('items_path', items_path), ('total_path', total_path)):
        if path and not _DOT_PATH_RE.match(path):
            raise ValueError(f'{where}.{name}: 必须是点路径，实际为 {path!r}')

    params_map = data.get('params_map') or {}
    if not isinstance(params_map, dict):
        raise ValueError(f'{where}.params_map: 必须是对象（API 参数名 → 前端参数名）')
    for key, value in params_map.items():
        if not isinstance(key, str) or not isinstance(value, str) or not key or not value:
            raise ValueError(f'{where}.params_map: 键与值都必须是非空字符串，实际为 {key!r}: {value!r}')

    # [OM-UI 2026-12-19] 视图上下文参数映射白名单（as_of/include_history），透传给前端
    params_from_context_raw = data.get('params_from_context') or {}
    if not isinstance(params_from_context_raw, dict):
        raise ValueError(f'{where}.params_from_context: 必须是对象')
    params_from_context: Dict[str, str] = {}
    for key, value in params_from_context_raw.items():
        if (not isinstance(key, str) or not key
                or not isinstance(value, str) or value not in ('as_of', 'include_history')):
            raise ValueError(
                f'{where}.params_from_context: 键必须非空且值仅支持 as_of/include_history，'
                f'实际为 {key!r}: {value!r}')
        params_from_context[key] = value

    result = {
        'url': url,
        'method': method,
        'items_path': items_path,
        'total_path': total_path,
        'params_map': dict(params_map),
    }
    # [OM-UI-P3] 固定查询参数（只读 facade 需要默认 purpose/hierarchy_id 等时声明）
    fixed_query = data.get('query') or {}
    if not isinstance(fixed_query, dict):
        raise ValueError(f'{where}.query: 必须是对象')
    if fixed_query:
        result['query'] = {str(k): v for k, v in fixed_query.items()}
    if params_from_context:
        result['params_from_context'] = params_from_context
    return result


def _parse_list_stats(data: Any, where: str) -> Dict[str, Any]:
    if not data:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f'{where}: 必须是对象')
    url = _require_api_url(data.get('url'), where)
    _validate_placeholders(url, where)
    method = str(data.get('method') or 'get').lower()
    if method not in _LIST_HTTP_METHODS:
        raise ValueError(f'{where}.method: 只支持 {_LIST_HTTP_METHODS}，实际为 {method!r}')
    items_from = str(data.get('items_from') or '')
    if items_from and not _DOT_PATH_RE.match(items_from):
        raise ValueError(f'{where}.items_from: 必须是点路径，实际为 {items_from!r}')
    # [N1a 2026-12-14] 指标项声明化：key/label 必填，placement 只允许 card / hint
    metrics_raw = data.get('metrics') or []
    if not isinstance(metrics_raw, list):
        raise ValueError(f'{where}.metrics: 必须是数组')
    if len(metrics_raw) > 12:
        raise ValueError(f'{where}.metrics: 最多 12 项，实际为 {len(metrics_raw)}')
    metrics: List[Dict[str, str]] = []
    for index, item in enumerate(metrics_raw):
        if not isinstance(item, dict):
            raise ValueError(f'{where}.metrics[{index}]: 必须是对象')
        key = str(item.get('key') or '').strip()
        label = str(item.get('label') or '').strip()
        if not key or not label:
            raise ValueError(f'{where}.metrics[{index}]: key / label 都必须是非空字符串')
        placement = str(item.get('placement') or 'card').strip()
        if placement not in ('card', 'hint'):
            raise ValueError(
                f'{where}.metrics[{index}].placement: 只支持 card / hint，实际为 {placement!r}')
        metric = {'key': key, 'label': label, 'placement': placement}
        suffix = str(item.get('suffix') or '')
        if suffix:
            metric['suffix'] = suffix
        title = str(item.get('title') or '')
        if title:
            metric['title'] = title
        metrics.append(metric)
    result = {'url': url, 'method': method, 'items_from': items_from}
    if metrics:
        result['metrics'] = metrics
    return result


def _parse_resource_list_actions(raw: Any, where: str) -> List[Dict[str, Any]]:
    """资源页动作声明：在既有 actions 之上补 http/confirm/dialog/refresh 等副作用。"""
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError(f'{where}: 必须是数组')

    actions: List[Dict[str, Any]] = []
    for index, item in enumerate(raw):
        if isinstance(item, str):
            actions.append(item)
            continue
        if not isinstance(item, dict):
            raise ValueError(f'{where}[{index}]: 必须是对象或字符串')
        action = dict(item)
        if not (action.get('id') or action.get('label')):
            raise ValueError(f'{where}[{index}]: 缺少 id / label')

        position = str(action.get('position') or 'toolbar')
        if position not in _LIST_ACTION_POSITIONS:
            raise ValueError(
                f'{where}[{index}].position: 只支持 {_LIST_ACTION_POSITIONS}，实际为 {position!r}')
        action['position'] = position

        dialog = str(action.get('dialog') or 'none')
        if dialog not in _LIST_ACTION_DIALOGS:
            raise ValueError(
                f'{where}[{index}].dialog: 只支持 {_LIST_ACTION_DIALOGS}，实际为 {dialog!r}')
        action['dialog'] = dialog

        http = action.get('http')
        if http is not None:
            if not isinstance(http, dict):
                raise ValueError(f'{where}[{index}].http: 必须是对象')
            method = str(http.get('method') or 'post').lower()
            if method not in _LIST_HTTP_METHODS:
                raise ValueError(
                    f'{where}[{index}].http.method: 只支持 {_LIST_HTTP_METHODS}，实际为 {method!r}')
            url = _require_api_url(http.get('url'), f'{where}[{index}].http')
            _validate_placeholders(url, f'{where}[{index}].http')
            action['http'] = {'method': method, 'url': url}

        if 'refresh' in action:
            action['refresh'] = bool(action['refresh'])

        enabled_when = action.get('enabled_when')
        if enabled_when is not None:
            # 结构化条件（非表达式语言）：{field: status, in: [failed, skipped]}
            # 行值不在 in 列表内时动作置灰（用于「仅失败可重试」这类守卫）。
            if not isinstance(enabled_when, dict):
                raise ValueError(f'{where}[{index}].enabled_when: 必须是对象')
            field = enabled_when.get('field')
            values = enabled_when.get('in')
            if not isinstance(field, str) or not field:
                raise ValueError(f'{where}[{index}].enabled_when.field: 必须是非空字符串')
            if not isinstance(values, list) or not values:
                raise ValueError(f'{where}[{index}].enabled_when.in: 必须是非空数组')

        actions.append(action)
    return actions


LIST_VIEW_MODES = ('table', 'board', 'calendar')
CALENDAR_VIEW_MODES = ('month', 'week')


def _str_list(value: Any) -> List[str]:
    """字符串数组的类型降级：非数组 ⇒ 空；丢弃非字符串/空串项。"""
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value
            if isinstance(item, str) and item.strip()]


def _parse_optional_positive_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _parse_list_views(data: Any, where: str) -> Optional[UIListViewsConfig]:
    """解析 ``list.views``（看板/日历呈现层声明）。

    加载期只做类型降级（非法声明告警后忽略，不抛错），语义校验由 ui-config
    lint（V1–V7）承担 —— 与 ``visible_when`` / ``criticality`` 的降级口径一致：
    配错视图不得导致对象整体加载失败。
    """
    if data is None:
        return None
    if not isinstance(data, dict):
        logger.warning('[yaml_loader] %s 必须是对象，已忽略 views 声明', where)
        return None

    raw_enabled = data.get('enabled')
    enabled = _str_list(raw_enabled)
    unknown = [item for item in enabled if item not in LIST_VIEW_MODES]
    if unknown:
        logger.warning('[yaml_loader] %s.enabled 含未知视图 %s，已忽略', where, unknown)
        enabled = [item for item in enabled if item in LIST_VIEW_MODES]
    if not enabled:
        enabled = ['table']

    default = data.get('default')
    default = default.strip() if isinstance(default, str) else ''
    if not default or default not in enabled:
        if default:
            logger.warning(
                '[yaml_loader] %s.default=%r 不在 enabled 中，回退 %s',
                where, default, 'table' if 'table' in enabled else enabled[0])
        default = 'table' if 'table' in enabled else enabled[0]

    board = None
    raw_board = data.get('board')
    if isinstance(raw_board, dict):
        board = UIBoardViewConfig(
            group_field=str(raw_board.get('group_field') or '').strip(),
            column_order=_str_list(raw_board.get('column_order')),
            card_fields=_str_list(raw_board.get('card_fields')),
            move_action=str(raw_board.get('move_action') or '').strip(),
            move_field=str(raw_board.get('move_field') or '').strip(),
            collapsed_columns=_str_list(raw_board.get('collapsed_columns')),
            page_size=_parse_optional_positive_int(raw_board.get('page_size')),
        )
    elif raw_board is not None:
        logger.warning('[yaml_loader] %s.board 必须是对象，已忽略', where)

    calendar = None
    raw_calendar = data.get('calendar')
    if isinstance(raw_calendar, dict):
        raw_default_view = str(raw_calendar.get('default_view') or 'month').strip().lower()
        calendar = UICalendarViewConfig(
            date_field=str(raw_calendar.get('date_field') or '').strip(),
            end_field=str(raw_calendar.get('end_field') or '').strip(),
            title_field=str(raw_calendar.get('title_field') or '').strip(),
            default_view=raw_default_view if raw_default_view in CALENDAR_VIEW_MODES else 'month',
            filter_fields=_str_list(raw_calendar.get('filter_fields')),
            page_size=_parse_optional_positive_int(raw_calendar.get('page_size')),
        )
    elif raw_calendar is not None:
        logger.warning('[yaml_loader] %s.calendar 必须是对象，已忽略', where)

    return UIListViewsConfig(
        default=default,
        enabled=enabled,
        board=board,
        calendar=calendar,
    )


def parse_ui_list_view_config(data: Dict[str, Any], fields: List[Dict[str, Any]] = None) -> UIListViewConfig:
    """解析列表视图配置

    Args:
        data: 列表视图配置数据
        fields: 字段定义列表，用于在title为空时获取中文名称
    """
    if not data:
        return UIListViewConfig()

    # 构建 fields_dict，方便通过 field_id 查找
    fields_dict = {}
    if fields:
        for f in fields:
            fid = f.get("id") or f.get("name")
            if fid:
                fields_dict[fid] = f

    columns = []
    for c in data.get("columns", []):
        col = parse_ui_list_view_column(c)
        # 如果 title 为空，尝试从 fields 获取中文名称
        if not col.title or col.title == col.key:
            field_id = col.key
            if field_id and field_id in fields_dict:
                field_name = fields_dict[field_id].get("name", "")
                if field_name:
                    col.title = field_name
        columns.append(col)
    
    # [S8] 资源页声明：只有 data_source 存在时才启用严格校验与结构化动作，
    #   其余对象完全沿用旧行为（actions 原样透传）。
    data_source = _parse_list_data_source(
        data.get("data_source"), 'ui_view_config.list.data_source')
    if data_source:
        stats = _parse_list_stats(data.get("stats"), 'ui_view_config.list.stats')
        actions = _parse_resource_list_actions(
            data.get("actions", []), 'ui_view_config.list.actions')
    else:
        stats = {}
        actions = data.get("actions", [])

    return UIListViewConfig(
        columns=columns,
        defaultSort=data.get("defaultSort", {}),
        searchFields=data.get("searchFields", []),
        filters=data.get("filters", []),
        pageSize=data.get("pageSize", 20),
        selectable=data.get("selectable", True),
        actions=actions,
        batch_actions=data.get("batch_actions", []),
        title=data.get("title", ""),
        description=data.get("description", ""),
        inlineEdit=data.get("inlineEdit", {}),
        detail_mode=data.get("detail_mode", "drawer"),
        detail_path=data.get("detail_path", ""),
        data_source=data_source,
        stats=stats,
        # [K10e 2026-11-20] 行标记与预设队列（原样透传，前端/列表读模型消费）
        markers=data.get("markers", {}) or {},
        queues=data.get("queues", []) or [],
        # [B2 §5.3 ②③ 2026-12-14] 视图模式（未声明 ⇒ None，payload 不含 views）
        views=_parse_list_views(data.get("views"), 'ui_view_config.list.views'),
    )


def parse_ui_detail_facet(data: Dict[str, Any]) -> UIDetailFacet:
    """解析详情分区配置"""
    # [入口 2026-10-20] dict 形态的 action 原样保留（含 id/label/variant/permission），
    #   供前端做入口显隐与权限判定；字符串形态维持 str() 不变。
    #   此前 dict 被压平成 id/name 字符串，permission 丢失 —— party_archive 的
    #   「新建往来关系」入口依赖它（全库仅此一处用 dict 形态，改动向后兼容）。
    actions = []
    for a in data.get("actions", []):
        if isinstance(a, dict):
            actions.append(a)
        else:
            actions.append(str(a))
    
    return UIDetailFacet(
        title=data.get("title", ""),
        type=data.get("type", "fieldGroup"),
        qualifier=data.get("qualifier", ""),
        fields=data.get("fields", []),
        i18n_key=data.get("i18n_key", ""),
        id=data.get("id", ""),
        label=data.get("label", ""),
        association=data.get("association", ""),
        widget=data.get("widget", ""),
        readonly=data.get("readonly", False),
        pageSize=data.get("pageSize", 20),
        display=data.get("display", "inline"),
        actions=actions,
        customFetcher=data.get("customFetcher", ""),
        # [B 2026-10-23] 1:1 明细面与条件显示：见 UIDetailFacet 同名字段注释。
        cardinality=data.get("cardinality", "many"),
        visibleWhen=data.get("visibleWhen") or {},
        # [UI 元数据聚合 2026-11-13] 分区 key / 栅格列数 / 字段跨列（声明态）
        key=data.get("key") or None,
        columns=data.get("columns") if isinstance(data.get("columns"), int) else 2,
        col_span_map=_parse_col_span_map(data.get("col_span_map")),
        # [13.9 2026-12-13] 分区级字段中文名（覆盖用），见 UIDetailFacet 同名字段注释
        field_labels={
            str(k): str(v) for k, v in (data.get("field_labels") or {}).items()
        },
        # [CAP-27 2026-11-30] 分区级配置透传（activity_timeline 的 sources 等）
        props=data.get("props") or {},
    )


def parse_ui_detail_tab(data: Dict[str, Any]) -> 'UIDetailTab':
    """解析详情页 Tab 配置"""
    from meta.core.models import UIDetailTab
    
    # [入口 2026-10-22] 与 parse_ui_detail_facet 对齐：dict 形态的 action 原样保留
    #   （含 key/label/variant/permission），字符串形态维持 str() 不变。
    #   此前 dict 被压平成 id/name 字符串 ⇒ org 的「往来关系」新建入口在前端拿不到
    #   label/permission，按钮不出现（全库仅此一处 tab 用 dict 形态）。
    actions = []
    for a in data.get("actions", []):
        if isinstance(a, dict):
            actions.append(a)
        else:
            actions.append(str(a))

    # [OM-UI-P0 2026-12-19] 通用 remote_table 分区声明字段（query/params_from_context/
    #   row_key/columns/empty_text）：原样收进 props（既有透传字段，旧对象无新增 key），
    #   前端 detailSections 由 props 兜底读取；不新增 dataclass 字段避免旧 ui-config 快照漂移。
    props = dict(data.get("props") or {})
    for extra_key in (
        "query", "params_from_context", "row_key", "columns", "empty_text", "trace_spec",
        # [OM-UI-P2] remote_tree 分区声明字段（服务端树只读展示）
        "method", "node_id_field", "label_field", "code_field", "parent_field",
        "search_param", "root_param", "search_placeholder",
    ):
        if extra_key in data and extra_key not in props:
            props[extra_key] = data.get(extra_key)

    return UIDetailTab(
        id=data.get("id", ""),
        label=data.get("label", ""),
        type=data.get("type", "fields"),
        fields=data.get("fields", []),
        association=data.get("association", ""),
        widget=data.get("widget", ""),
        actions=actions,
        endpoint=data.get("endpoint", ""),
        icon=data.get("icon", ""),
        props=props,
        customFetcher=data.get("customFetcher", ""),
        readonly=data.get("readonly", False),
        pageSize=data.get("pageSize", 20),
        display=data.get("display", "inline"),
        # [K10a 2026-11-20] 通用读模型配置（任务范围 / 关联关系）
        tasks_config=data.get("tasks_config", {}) or {},
        relation_config=data.get("relation_config", {}) or {},
        # [K10c 2026-11-20] 分区排序权重
        order=data.get("order"),
    )


def parse_ui_detail_view_config(data: Dict[str, Any]) -> UIDetailViewConfig:
    """解析详情视图配置"""
    if not data:
        return UIDetailViewConfig()
    
    facets = [parse_ui_detail_facet(f) for f in data.get("facets", [])]
    tabs_data = data.get("tabs", [])
    # [UI 元数据聚合 2026-11-13] 含 section_keys 的 tab 是「分区分组 tab」，
    #   与既有内容 tab（UIDetailTab）语义不同：前者进 section_tabs，后者照旧解析，
    #   避免旧 detail-view 端点收到无 id 的空 tab。
    facet_keys = [f.key or f.id for f in facets]
    section_tabs = _parse_section_tabs(tabs_data, facet_keys)
    tabs = [
        parse_ui_detail_tab(t)
        for t in tabs_data
        if not (isinstance(t, dict) and isinstance(t.get("section_keys"), list))
    ]
    
    logger.debug(f"[YAML Loader] parse_ui_detail_view_config: tabs_data={tabs_data}")
    logger.debug(f"[YAML Loader] parse_ui_detail_view_config: tabs={tabs}")
    
    return UIDetailViewConfig(
        facets=facets,
        tabs=tabs,
        section_tabs=section_tabs,
        title=data.get("title", ""),
        description=data.get("description", ""),
        layout=data.get("layout", "tabs"),
        showChangeHistory=data.get("showChangeHistory", True),
        showRelations=data.get("showRelations", True),
        rule_trace=data.get("rule_trace", {}) or {},
        # [金额回溯 2026-11-13] detail.amount_trace：金额分解分区声明（原样透传）。
        amount_trace=data.get("amount_trace", {}) or {},
        # [9.13.4.1 2026-11-16] detail.approval_progress：单据侧只读审批投影声明
        #   （原样透传；dataclass 缺字段时会被静默丢弃）。
        approval_progress=data.get("approval_progress", {}) or {},
        # [K10e 2026-11-20] detail.related_cases：来源对象反向相关案例声明。
        related_cases=data.get("related_cases", {}) or {},
        # [设备在保 P2-16 2026-12-20] detail.warranty_hint：在保只读提示声明。
        warranty_hint=data.get("warranty_hint", {}) or {},
        # [2026-11-12] detail.actions：业务动作 / 声明式动作的原样声明。
        #   前端按 permission / visible_when 门控，含 action 的项派发 BO Action。
        actions=data.get("actions", []) or [],
    )


def parse_ui_form_section(data: Dict[str, Any]) -> UIFormSection:
    """解析表单分区配置"""
    columns = []
    columns_raw = data.get("columns", [])
    
    # 支持 columns: 2 这种简写形式（表示2列布局）
    if isinstance(columns_raw, int):
        columns = [UIFormColumn(title="", fields=[]) for _ in range(columns_raw)]
    elif isinstance(columns_raw, list):
        for col_data in columns_raw:
            if isinstance(col_data, dict):
                columns.append(UIFormColumn(
                    title=col_data.get("title", ""),
                    fields=col_data.get("fields", []),
                ))
    
    return UIFormSection(
        title=data.get("title", ""),
        fields=data.get("fields", []),
        i18n_key=data.get("i18n_key", ""),
        layout=data.get("layout", "vertical"),
        columns=columns,
        # [UI 元数据聚合 2026-11-13] 分区 key（tab 引用目标）与字段跨列声明
        key=data.get("key") or None,
        col_span_map=_parse_col_span_map(data.get("col_span_map")),
    )


def parse_ui_form_view_config(data: Dict[str, Any]) -> UIFormViewConfig:
    """解析表单视图配置"""
    if not data:
        return UIFormViewConfig()
    
    sections = [parse_ui_form_section(s) for s in data.get("sections", [])]
    # [UI 元数据聚合 2026-11-13] form.tabs：分区分组 tab，引用 sections.key；
    #   引用不存在的 key 的 tab 丢弃 + warning（见 _parse_section_tabs）。
    tabs = _parse_section_tabs(data.get("tabs"), [s.key for s in sections])
    
    return UIFormViewConfig(
        sections=sections,
        layout=data.get("layout", "vertical"),
        tabs=tabs,
    )


def parse_ui_filter_definition(data: Dict[str, Any]) -> UIFilterDefinition:
    """解析筛选器定义"""
    options = []
    for opt in data.get("options", []):
        if isinstance(opt, dict):
            value = opt.get("value", "")
            # YAML 解析器可能将 1/0 转换为布尔值，这里确保布尔值被正确转换回整数
            # 这对于布尔字段的过滤选项特别重要，因为数据库中存储的是整数
            if value is True:
                value = 1
            elif value is False:
                value = 0
            options.append({
                "value": value,
                "label": opt.get("label", ""),
            })
        else:
            options.append({"value": str(opt), "label": str(opt)})
    
    return UIFilterDefinition(
        key=data.get("key", ""),
        title=data.get("title", ""),
        type=data.get("type", ""),
        position=data.get("position", 0),
        default=data.get("default"),
        source=data.get("source", ""),
        display_field=data.get("display_field", ""),
        options=options,
        required=data.get("required", False),
        tree_structure=data.get("tree_structure", ""),
        tree_levels=data.get("tree_levels", []),
        leaf_value_field=data.get("leaf_value_field", "id"),
        show_count=data.get("show_count", True),
        filter_by=data.get("filter_by", ""),
        # [FIX 2026-06-10] 支持 source: enum_value + enum_type 模式
        enum_type=data.get("enum_type", ""),
        # [13.10 B4 2026-12-13] 动态筛选项来源只接受 dict，非法形态交给下发层校验丢弃
        options_source=(data.get("options_source") if isinstance(data.get("options_source"), dict) else None),
    )


def parse_ui_filter_view_config(data: Dict[str, Any]) -> UIFilterViewConfig:
    """解析筛选器视图配置"""
    if not data:
        return UIFilterViewConfig()
    
    filters = []
    for filter_data in data.get("filters", []):
        filters.append(parse_ui_filter_definition(filter_data))
    
    return UIFilterViewConfig(filters=filters)


def parse_change_event_config(data: Dict[str, Any]) -> ChangeEventConfig:
    """解析变更事件配置"""
    return ChangeEventConfig(
        type=data.get("type", ""),
        channels=data.get("channels", []),
        track_fields=data.get("track_fields", []),
        payload=data.get("payload", []),
    )


def parse_webhook_config(data: Dict[str, Any]) -> WebhookConfig:
    """解析 Webhook 配置"""
    return WebhookConfig(
        url=data.get("url", ""),
        secret=data.get("secret", ""),
        retry_count=data.get("retry_count", 3),
    )


def parse_change_notification_config(data: Dict[str, Any]) -> ChangeNotificationConfig:
    """解析变更通知配置"""
    if not data:
        return ChangeNotificationConfig()
    
    events = [parse_change_event_config(e) for e in data.get("events", [])]
    
    webhook_config = None
    if data.get("webhook_config"):
        webhook_config = parse_webhook_config(data.get("webhook_config"))
    
    return ChangeNotificationConfig(
        enabled=data.get("enabled", False),
        events=events,
        webhook_config=webhook_config,
    )


def parse_ui_report_config(data: Dict[str, Any]) -> Optional[UIReportConfig]:
    """解析报表页配置（ui_view_config.report）。

    未知键忽略；缺省值由 dataclass 提供。未声明 report 时返回 None，
    以便调用方区分“无报表页”和“声明了空报表页”。
    """
    if not data:
        return None
    if not isinstance(data, dict):
        return None

    filters = [
        UIReportFilterConfig(
            key=item.get("key") or item.get("field") or "",
            label=item.get("label", ""),
            type=item.get("type", "text") or "text",
            required=bool(item.get("required")),
            default=item.get("default"),
            options=item.get("options") or [],
            target_type=item.get("target_type", ""),
        )
        for item in (data.get("filters") or [])
        if isinstance(item, dict) and (item.get("key") or item.get("field"))
    ]

    kpis = [
        UIReportKpiConfig(
            label=item.get("label", ""),
            field=item.get("field", ""),
            format=item.get("format", "number") or "number",
        )
        for item in (data.get("kpis") or [])
        if isinstance(item, dict) and item.get("field")
    ]

    chart = None
    if data.get("chart"):
        chart_data = data.get("chart") or {}
        chart = UIReportChartConfig(
            type=chart_data.get("type", "bar") or "bar",
            title=chart_data.get("title", ""),
            data_field=chart_data.get("data_field", "summary") or "summary",
            category_field=chart_data.get("category_field", "bucket") or "bucket",
            value_field=chart_data.get("value_field", "qty") or "qty",
        )

    table_data = data.get("table") or {}
    table = UIReportTableConfig(
        data_field=table_data.get("data_field", "rows") or "rows",
        page_size=int(table_data.get("page_size") or 20),
        row_key=table_data.get("row_key") or [],
        columns=table_data.get("columns") or [],
    )

    drilldown = None
    if data.get("drilldown"):
        drill_data = data.get("drilldown") or {}
        drilldown = UIReportDrilldownConfig(
            endpoint=drill_data.get("endpoint", ""),
            title=drill_data.get("title", ""),
            only_when_group_by=drill_data.get("only_when_group_by", ""),
            param_map=drill_data.get("param_map") or {},
        )

    return UIReportConfig(
        title=data.get("title", ""),
        description=data.get("description", ""),
        endpoint=data.get("endpoint", ""),
        method=(data.get("method", "GET") or "GET").upper(),
        filters=filters,
        kpis=kpis,
        chart=chart,
        table=table,
        drilldown=drilldown,
    )


def parse_ui_view_config(data: Dict[str, Any], fields: List[Dict[str, Any]] = None) -> UIViewConfig:
    """解析 UI 视图配置

    Args:
        data: UI视图配置数据
        fields: 字段定义列表，用于在title为空时获取中文名称
    """
    if not data:
        return UIViewConfig()

    list_config = parse_ui_list_view_config(data.get("list", {}), fields)
    detail_config = parse_ui_detail_view_config(data.get("detail", {}))
    form_config = parse_ui_form_view_config(data.get("form", {}))
    filter_config = parse_ui_filter_view_config(data.get("filter", {}))

    change_notification_config = None
    if data.get("change_notification"):
        change_notification_config = parse_change_notification_config(data.get("change_notification"))

    # [M0 2026-11-16] 文法版本 + 变体 patch：变体在此只做类型收口（非 dict 丢弃），
    #   结构合法性由 lint --ui-config 硬失败；运行期合并失败会降级回基础视图。
    try:
        version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    raw_variants = data.get("variants")
    variants: Dict[str, Any] = {}
    if isinstance(raw_variants, dict):
        variants = {str(k): v for k, v in raw_variants.items() if isinstance(v, dict)}
    elif raw_variants is not None:
        logger.warning("[YAML Loader] ui_view_config.variants 必须是对象，已忽略: %r", type(raw_variants))

    # [N3a 2026-12-14] 变体角色索引：只保留 variants 中真实存在的变体名；
    #   roles 必须是非空字符串数组（归一为小写），priority 必须是整数；
    #   非法项丢弃并告警（与 variants 的「配错降级」策略一致，不阻塞加载）。
    raw_access = data.get("variant_access")
    variant_access: Dict[str, Any] = {}
    if isinstance(raw_access, dict):
        for name, cfg in raw_access.items():
            if str(name) not in variants:
                logger.warning(
                    "[YAML Loader] variant_access 引用了未声明的变体 %s，已忽略", name)
                continue
            if not isinstance(cfg, dict):
                logger.warning("[YAML Loader] variant_access.%s 必须是对象，已忽略", name)
                continue
            roles = cfg.get("roles")
            if roles is not None and (
                not isinstance(roles, list)
                or any(not isinstance(r, str) or not r.strip() for r in roles)
            ):
                logger.warning(
                    "[YAML Loader] variant_access.%s.roles 必须是字符串数组，已忽略该变体", name)
                continue
            priority = cfg.get("priority", 0)
            if not isinstance(priority, int) or isinstance(priority, bool):
                logger.warning(
                    "[YAML Loader] variant_access.%s.priority 必须是整数，已忽略该变体", name)
                continue
            variant_access[str(name)] = {
                "roles": [r.strip().lower() for r in (roles or [])],
                "priority": priority,
            }
    elif raw_access is not None:
        logger.warning(
            "[YAML Loader] ui_view_config.variant_access 必须是对象，已忽略: %r", type(raw_access))

    return UIViewConfig(
        version=version,
        variants=variants,
        variant_access=variant_access,
        list=list_config,
        detail=detail_config,
        form=form_config,
        filter=filter_config,
        change_notification=change_notification_config,
        child_sections=data.get("child_sections", []),
        # [HUB 2026-10-24] 页面聚合形态（object_types/tabs/scope/filters），原样透传。
        hub=data.get("hub", {}) or {},
        # [P9 2026-11-06] 报表页配置；未声明时为 None。
        report=parse_ui_report_config(data.get("report")),
        # [C8 加固 2026-11-21] 菜单资格开关（此前该键被静默丢弃）。
        skip_auto_menu=bool(data.get("skip_auto_menu", False)),
        # [M2 2026-11-30] 通用分析看板声明（原样透传；非 dict 丢弃，
        #   取值与交叉引用由 declaration_schema 校验）。
        analytics_board=(data.get("analytics_board")
                         if isinstance(data.get("analytics_board"), dict) else {}),
        # [B6-T9 2026-12-15] 预设视图菜单声明（MenuAutoGenerator 消费）。
        menu=(data.get("menu")
              if isinstance(data.get("menu"), dict) else {}),
    )


def parse_deletability(data: Dict[str, Any]) -> Optional[DeletabilityConfig]:
    if not data:
        return None
    if "deletability" in data:
        d = data["deletability"]
        return DeletabilityConfig(
            condition=d.get("condition", ""),
            message=d.get("message", ""),
        )
    return None


def parse_addability(data: Dict[str, Any]) -> Optional[AddabilityConfig]:
    if not data:
        return None
    if "addability" in data:
        a = data["addability"]
        return AddabilityConfig(
            condition=a.get("condition", ""),
            message=a.get("message", ""),
        )
    return None


def parse_line_source_policy(object_id: str,
                             raw: Any) -> Dict[str, List[str]]:
    """[S8 Wave D FR-8] 解析行来源策略：document_role → 允许来源种类列表。

    空 = 未声明（内核不校验）；结构非法直接拒绝加载，避免静默失效。
    """
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(
            "[FR-8] {0}: line_source_policy 必须是映射".format(object_id))
    policy: Dict[str, List[str]] = {}
    for role, kinds in raw.items():
        if not isinstance(kinds, (list, tuple)):
            raise ValueError(
                "[FR-8] {0}: line_source_policy[{1!r}] 必须是列表".format(
                    object_id, role))
        policy[str(role)] = [str(item) for item in kinds if str(item)]
    return policy


def _attachment_decl(data: Dict[str, Any]) -> Dict[str, Any]:
    """[M1-04] 解析 BO YAML 顶层 `attachment:` 声明。

    `attachment: {enabled: true, max_size_mb: 20, allowed_mime: [pdf, png]}`
    缺省 / 非映射 = 未声明（不开放新挂接）。
    """
    raw = data.get("attachment")
    return raw if isinstance(raw, dict) else {}


def parse_deletion_policy(data: Dict[str, Any]) -> Optional[DeletionPolicy]:
    """解析删除策略配置"""
    if not data or "deletion_policy" not in data:
        return None
    
    dp = data["deletion_policy"]
    
    restrict_rules = []
    restrict_on_raw = dp.get("restrict_on")
    if restrict_on_raw is None:
        restrict_on_raw = []
    for r in restrict_on_raw:
        if isinstance(r, dict):
            restrict_rules.append(RestrictRule(
                table=r.get("table", ""),
                foreign_key=r.get("foreign_key", ""),
                message=r.get("message", ""),
                condition=r.get("condition"),
            ))
    
    cascade_tables = dp.get("cascade_delete") or []

    soft_del = None
    if dp.get("soft_delete"):
        sd = dp["soft_delete"]
        soft_del = SoftDeleteRule(
            enabled=sd.get("enabled", False),
            soft_delete_field=sd.get("field", "deleted_at"),
            deleted_by_field=sd.get("deleted_by_field", "deleted_by"),
        )
    
    return DeletionPolicy(
        restrict_on=restrict_rules,
        cascade_delete=cascade_tables,
        soft_delete=soft_del,
        post_delete=dp.get("post_delete", []),
    )


# 派生字段：由系统计算得到，禁止参与 revision 的 editable/diff（spec D5 / FR-011）
_REVISION_DERIVED_FIELDS = frozenset({'fulfillment_status', 'fulfillment_derived_at'})


def _validate_derived_state_field(rules, obj_id: str,
                                  source_file: str = "") -> None:
    """[M3 FR-011 2026-10-29] 派生字段不得作为状态机的 state_field。

    与 parse_revision_policy 的派生字段校验同一口径，扩展到 state_transition：
    派生字段只能由系统回写，一旦被当成状态列，状态推进会绕过派生单一入口。
    """
    suffix = "（文件: {0}）".format(source_file) if source_file else ""
    for rule in rules or []:
        state_field = getattr(rule, 'state_field', '') or ''
        if state_field and state_field in _REVISION_DERIVED_FIELDS:
            raise ValueError(
                f"对象 '{obj_id}' 的 rules 中 state_transition "
                f"'{getattr(rule, 'id', '')}' 的 state_field '{state_field}' "
                f"是派生字段，不能作为状态字段{suffix}"
            )


def _parse_revision_field_lists(raw, obj_id: str, label: str,
                                suffix: str) -> "tuple[list, list]":
    """解析 editable / via_change_request 两个字段清单（M4 加载期校验 3/4）"""
    editable = list((raw or {}).get("editable") or [])
    via = list((raw or {}).get("via_change_request") or [])
    for field_id in editable + via:
        if field_id in _REVISION_DERIVED_FIELDS:
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.lines.{label} 中 '{field_id}' "
                f"是派生字段，不能声明 editable/via_change_request{suffix}"
            )
    overlap = set(editable) & set(via)
    if overlap:
        raise ValueError(
            f"对象 '{obj_id}' 的 revision_policy.lines.{label} 中字段 "
            f"{sorted(overlap)} 同时出现在 editable 与 via_change_request{suffix}"
        )
    return editable, via


def parse_revision_lines(rp: Dict[str, Any], obj_id: str, enabled: bool,
                         source_file: str = "") -> Optional[MetaRevisionLines]:
    """解析 revision_policy.lines（M4）

    加载期校验（spec §3）：
      1. 父对象未 enabled 时出现 lines ⇒ 报错
      2/3. child_object / parent_field / line_type_field 必填（子对象字段归属由
           validate_line_policies 做跨对象校验）
      3/4. 字段清单不得含派生字段、同一档内两清单不得交叉
    """
    raw = (rp or {}).get("lines")
    if not raw:
        return None
    suffix = "（文件: {0}）".format(source_file) if source_file else ""

    if not enabled:
        raise ValueError(
            f"对象 '{obj_id}' 声明了 revision_policy.lines，但 revision_policy.enabled "
            f"不为 true（行受控要求头级策略同时启用）{suffix}"
        )

    child_object = (raw.get("child_object") or "").strip()
    parent_field = (raw.get("parent_field") or "").strip()
    line_type_field = (raw.get("line_type_field") or "").strip()
    for name, value in (("child_object", child_object),
                        ("parent_field", parent_field),
                        ("line_type_field", line_type_field)):
        if not value:
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.lines 缺少 {name}{suffix}"
            )

    default_editable, default_via = _parse_revision_field_lists(
        raw.get("default") or {}, obj_id, "default", suffix)

    by_type: List[RevisionLineTypePolicy] = []
    seen_when = set()
    for item in raw.get("by_type") or []:
        when = (item.get("when") or "").strip()
        if not when:
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.lines.by_type 存在空的 when{suffix}"
            )
        if when in seen_when:
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.lines.by_type 中 when 重复: {when}{suffix}"
            )
        seen_when.add(when)
        editable, via = _parse_revision_field_lists(
            item, obj_id, "by_type[when={0}]".format(when), suffix)
        by_type.append(RevisionLineTypePolicy(
            when=when, editable=editable, via_change_request=via))

    return MetaRevisionLines(
        child_object=child_object,
        parent_field=parent_field,
        line_type_field=line_type_field,
        default=RevisionLineDefaultPolicy(
            editable=default_editable, via_change_request=default_via),
        by_type=by_type,
    )


def validate_line_policies(objects) -> None:
    """跨对象校验 revision_policy.lines（M4 加载期校验 1/2/3）

    Args:
        objects: MetaObject 列表或 id → MetaObject 字典

    校验：
      1. child_object 存在，且子对象声明了 parent_field 列
      2. parent_field 同时存在于父对象字段表
      3. 所有清单字段存在于子对象
    """
    if isinstance(objects, dict):
        by_id = dict(objects)
    else:
        by_id = {getattr(o, 'id', ''): o for o in (objects or [])}

    for parent in by_id.values():
        policy = getattr(parent, 'revision_policy', None)
        lines = getattr(policy, 'lines', None) if policy else None
        if lines is None:
            continue
        parent_id = getattr(parent, 'id', '')
        suffix = "（父对象: {0}）".format(parent_id)
        child = by_id.get(lines.child_object)
        if child is None:
            raise ValueError(
                f"对象 '{parent_id}' 的 revision_policy.lines.child_object "
                f"'{lines.child_object}' 不存在{suffix}"
            )
        child_fields = {getattr(f, 'id', '') for f in (child.fields or [])}
        if lines.parent_field not in child_fields:
            raise ValueError(
                f"对象 '{parent_id}' 的 revision_policy.lines.parent_field "
                f"'{lines.parent_field}' 不是子对象 '{lines.child_object}' 的字段{suffix}"
            )
        parent_fields = {getattr(f, 'id', '') for f in (parent.fields or [])}
        if 'id' not in parent_fields:
            raise ValueError(
                f"对象 '{parent_id}' 的 revision_policy.lines 需要父对象声明主键字段 "
                f"'id'（parent_field '{lines.parent_field}' 指向父单据主键）{suffix}"
            )
        missing = sorted(lines.all_fields() - child_fields)
        if missing:
            raise ValueError(
                f"对象 '{parent_id}' 的 revision_policy.lines 引用了子对象 "
                f"'{lines.child_object}' 未声明的字段 {missing}{suffix}"
            )


def parse_revision_policy(data: Dict[str, Any], fields: List[str],
                          source_file: str = "") -> Optional[MetaRevisionPolicy]:
    """解析变更策略配置（M1 只解析，不启用版本能力）

    Args:
        data: 对象 YAML 的原始 dict
        fields: 该对象已声明的字段 id 列表，用于校验引用合法性
        source_file: 来源 YAML 文件路径（FR-011 加载期校验报错需含文件名）
    """
    if not data or not data.get("revision_policy"):
        return None

    rp = data["revision_policy"]
    obj_id = data.get("id", "")
    suffix = "（文件: {0}）".format(source_file) if source_file else ""

    field_policies: List[RevisionFieldPolicy] = []
    for raw in rp.get("fields") or []:
        if isinstance(raw, str):
            field_id, editable, diff, audit = raw, False, False, True
        else:
            field_id = raw.get("field", "")
            editable = bool(raw.get("editable", False))
            diff = bool(raw.get("diff", False))
            audit = bool(raw.get("audit", True))

        if field_id not in fields:
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.fields 引用了未声明字段 '{field_id}'{suffix}"
            )
        if field_id in _REVISION_DERIVED_FIELDS and (editable or diff):
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.fields 中 '{field_id}' 是派生字段，"
                f"不能声明 editable/diff{suffix}"
            )

        field_policies.append(RevisionFieldPolicy(
            field=field_id,
            editable=editable,
            diff=diff,
            audit=audit,
        ))

    scope = rp.get("scope", "header")
    enabled = bool(rp.get("enabled", False))
    if enabled and scope != "header":
        raise ValueError(
            f"对象 '{obj_id}' 的 revision_policy.scope='{scope}' 不受支持（当前仅支持 header）{suffix}"
        )

    reason_required_fields = list(rp.get("reason_required_fields") or [])
    for f in reason_required_fields:
        if f not in fields:
            raise ValueError(
                f"对象 '{obj_id}' 的 revision_policy.reason_required_fields 引用了未声明字段 '{f}'{suffix}"
            )

    return MetaRevisionPolicy(
        enabled=enabled,
        scope=scope,
        revision_field=rp.get("revision_field", "revision_no"),
        generate_on=list(rp.get("generate_on") or ["content_update"]),
        require_reason=bool(rp.get("require_reason", False)),
        reason_required_fields=reason_required_fields,
        editable_in_states=list(rp.get("editable_in_states") or []),
        editable_when=rp.get("editable_when", ""),
        fields=field_policies,
        lines=parse_revision_lines(rp, obj_id, enabled, source_file=source_file),
    )


def parse_association(data: Dict[str, Any]) -> AssociationDefinition:
    """解析关联关系定义
    
    新增字段：
    - cardinality: 基数（many_to_one/one_to_many/many_to_many）
    - hierarchy: 是否参与层级计算
    - foreign_key_field: 外键字段（显式指定）
    - cascade_delete: 是否级联删除
    """
    actions_dict = {}
    for action_name, action_data in data.get("actions", {}).items():
        if isinstance(action_data, dict):
            actions_dict[action_name] = AssociationActionDef(
                name=action_data.get("name", action_name),
                label=action_data.get("label", ""),
                handler=action_data.get("handler", ""),
                readonly=action_data.get("readonly", False),
                params=action_data.get("params", []),
            )
    
    # [R-MM-01 R1] 逐条 kind 受控校验：空 = association；未知取值告警后按 association 处理
    kind = ""
    raw_kind = data.get("kind")
    if raw_kind:
        normalized_kind = normalize_association_kind(raw_kind)
        if normalized_kind is None:
            logger.warning(
                "[R24] association %r kind=%r 不在受控枚举内"
                "（association/hierarchy/reference/master_detail/derived），按 association 处理",
                data.get("name", ""), raw_kind,
            )
        else:
            kind = normalized_kind.value

    return AssociationDefinition(
        name=data.get("name", ""),
        type=data.get("type", "association"),
        kind=kind,
        through=data.get("through"),
        source_key=data.get("source_key", ""),
        target_entity=data.get("target_entity") or data.get("target_type", ""),
        target_key=data.get("target_key") or data.get("foreign_key_target", ""),
        actions=actions_dict,
        cardinality=data.get("cardinality", "many_to_many"),
        hierarchy=data.get("hierarchy", False),
        # [FIX] YAML 中既可能用 foreign_key_field (驼峰)，也可能用 foreign_key_source (下划线)
        foreign_key_field=(
            data.get("foreign_key_field")
            or data.get("foreign_key_source")
        ),
        cascade_delete=data.get("cascade_delete", False),
        polymorphic_type_field=data.get("polymorphic_type_field"),
        polymorphic_id_field=data.get("polymorphic_id_field"),
        async_delete=data.get("async_delete", False),
        max_cardinality=data.get("max_cardinality"),
        allow_reassign=data.get("allow_reassign", False),
        readonly=data.get("readonly", False),
    )


def parse_hierarchy(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """解析层级配置"""
    hierarchy = data.get('hierarchy')
    if hierarchy is None:
        return None
    if isinstance(hierarchy, dict):
        return hierarchy
    return None


def parse_context(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """解析上下文配置"""
    context = data.get('context')
    if context is None:
        return None
    if isinstance(context, dict):
        return context
    return None


def parse_cascade_select(data: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
    """解析级联选择配置"""
    cascade = data.get('cascade_select')
    if cascade is None:
        return None
    if isinstance(cascade, list):
        return cascade
    return None


def parse_key_template(data: Dict[str, Any]) -> Dict[str, Any]:
    """解析 key_template 配置，支持 sequence 子配置块

    [FIX KEY-TEMPLATE-STR 2026-10-11] 兼容字符串简写形态

    背景: calendar.yaml 写成 `key_template: "CAL-{SEQ:6}"` (字符串简写),
          而 party.yaml / address.yaml 等用的是完整嵌套 dict。
          下游 (KeyTemplateInterceptor、key_template_api 的config/preview/list-objects、
          metadata_driven_validator) 一律按 dict 访问 `.get('enabled')`,
          字符串没有 .get => POST /api/v2/bo/calendar 报
          "'str' object has no attribute 'get'" 400, 作业日历对象完全无法创建,
          连带 calendar_days 与 locations.calendar_id 都无法落数。

    处理: 在此归一化 —— 字符串视为 pattern, 补出 enabled/auto_suggest 默认值,
          并从 pattern 的 {SEQ:n} 反推 padding。归一化后所有下游的 dict 假设都成立。
    """
    kt = data.get("key_template")
    if not kt:
        return {}

    if isinstance(kt, str):
        pattern = kt.strip()
        match = re.search(r'\{SEQ:(\d+)\}', pattern)
        return {
            'enabled': True,
            'user_editable': 'auto_or_manual',
            'auto_suggest': True,
            'pattern': pattern,
            'separator': '-',
            'segments': [{
                'type': 'sequence',
                'name': f'{data.get("id", "seq")}_seq',
                'padding': int(match.group(1)) if match else 6,
                'start': 1,
                'auto_detect': True,
            }],
            'sequence': {
                'start': 1,
                'step': 1,
                'padding': int(match.group(1)) if match else 6,
                'reset_strategy': '',
                'reset_scope': [],
            },
            'preview': re.sub(r'\{SEQ:(\d+)\}',
                              lambda m: '0' * int(m.group(1)), pattern),
        }

    if not isinstance(kt, dict):
        return {}

    seq_data = kt.get("sequence")
    if seq_data and isinstance(seq_data, dict):
        sequence = {}
        sequence["start"] = seq_data.get("start", 1)
        sequence["step"] = seq_data.get("step", 1)
        sequence["padding"] = seq_data.get("padding", 0)
        reset_val = seq_data.get("reset_strategy", seq_data.get("reset", ""))
        sequence["reset_strategy"] = reset_val
        scope_val = seq_data.get("reset_scope", seq_data.get("scope_fields", []))
        if isinstance(scope_val, str):
            scope_val = [scope_val]
        sequence["reset_scope"] = scope_val
        kt["sequence"] = sequence

    return kt


def parse_associations(data: Dict[str, Any]) -> Dict[str, AssociationDefinition]:
    """解析所有关联关系，支持dict和list两种格式"""
    result = {}
    raw = data.get("associations", {})
    if isinstance(raw, list):
        for assoc_data in raw:
            if isinstance(assoc_data, dict):
                assoc_name = assoc_data.get("name", "")
                if assoc_name:
                    result[assoc_name] = parse_association(assoc_data)
    elif isinstance(raw, dict):
        for assoc_name, assoc_data in raw.items():
            if isinstance(assoc_data, dict):
                result[assoc_name] = parse_association(assoc_data)
    return result


def derive_parent_object(associations: Dict[str, AssociationDefinition]) -> Optional[str]:
    """从 Association 配置推导 parent_object
    
    规则：
    1. 查找 cardinality='many_to_one' 且 type='composition' 的 Association
    2. 其 target_entity 即为 parent_object
    
    Args:
        associations: 解析后的 Association 字典
        
    Returns:
        parent_object 名称，如果不存在则返回 None
    """
    for assoc in associations.values():
        if (assoc.cardinality == 'many_to_one' and 
            assoc.type == 'composition'):
            return assoc.target_entity
    return None


def derive_foreign_key_field(associations: Dict[str, AssociationDefinition]) -> Optional[str]:
    """从 Association 配置推导 foreign_key_field
    
    规则：
    1. 查找 cardinality='many_to_one' 且 type='composition' 的 Association
    2. 优先使用显式配置的 foreign_key_field
    3. 否则自动推导：target_entity + "_id"
    
    Args:
        associations: 解析后的 Association 字典
        
    Returns:
        foreign_key_field 名称，如果不存在则返回 None
    """
    for assoc in associations.values():
        if (assoc.cardinality == 'many_to_one' and 
            assoc.type == 'composition'):
            if assoc.foreign_key_field:
                return assoc.foreign_key_field
            if assoc.target_entity:
                return f"{assoc.target_entity}_id"
    return None


def derive_hierarchy_fields(associations: Dict[str, AssociationDefinition]) -> Dict[str, Optional[str]]:
    """从 Association 配置推导 path_field 和 depth_field
    
    规则：
    1. 存在 cardinality='one_to_many' 且 hierarchy=True 的 Association 时
    2. 自动生成 path_field='hierarchy_path' 和 depth_field='hierarchy_depth'
    
    Args:
        associations: 解析后的 Association 字典
        
    Returns:
        包含 path_field 和 depth_field 的字典
    """
    has_hierarchy = any(
        assoc.cardinality == 'one_to_many' and assoc.hierarchy
        for assoc in associations.values()
    )
    
    return {
        'path_field': 'hierarchy_path' if has_hierarchy else None,
        'depth_field': 'hierarchy_depth' if has_hierarchy else None
    }


def parse_behavior(data: Dict[str, Any]) -> Optional[ActionBehavior]:
    if not data or "behavior" not in data:
        return None
    b = data["behavior"]
    precondition = None
    if "precondition" in b:
        p = b["precondition"]
        precondition = ActionPrecondition(
            condition=p.get("condition", ""),
            message=p.get("message", ""),
        )
    effects = []
    for e in b.get("effects", []):
        effects.append(ActionEffect(
            type=e.get("type", ""),
            target=e.get("target", "self"),
            fields=e.get("fields", {}),
            handler=e.get("handler", ""),
        ))
    return ActionBehavior(precondition=precondition, effects=effects)


def parse_action_parameter(data: Dict[str, Any]) -> ActionParameter:
    """解析操作参数"""
    return ActionParameter(
        id=data.get("id", ""),
        name=data.get("name", ""),
        type=data.get("type", "string"),
        required=data.get("required", True),
        description=data.get("description", ""),
        default=data.get("default"),
        enum_values=data.get("enum_values", []),
        i18n_key=data.get("i18n_key", ""),
    )


def _resolve_field_type(type_str: str, field_id: Any = None) -> "FieldType":
    """解析 yaml 字段 `type:`；未知取值抛 `UnknownFieldTypeError`。

    `varchar(n)` / `char(n)`（raw DDL 写法）按 `string` 处理——部分 legacy 方言
    用它声明列宽，长度应另由 `max_length` 承载。
    """
    if type_str in FIELD_TYPE_MAP:
        return FIELD_TYPE_MAP[type_str]
    if type_str.endswith(")") and type_str.startswith(("varchar(", "char(")):
        inner = type_str[type_str.index("(") + 1:-1].strip()
        if inner.isdigit():
            return FieldType.STRING
    raise UnknownFieldTypeError(
        "字段 {0!r} 的 type={1!r} 不在 FIELD_TYPE_MAP 中；合法取值: {2}"
        "（varchar(n)/char(n) 亦按 string 处理）".format(
            field_id, type_str, ", ".join(sorted(FIELD_TYPE_MAP))))


def parse_field(data: Dict[str, Any], included_from: str = "") -> MetaField:
    # [S2 2026-11-06] type_spec 合并：字段显式值 > spec 值。
    # 例：fields: [{id: code, type_spec: code_32}] ⇒ 继承 string/max_length/pattern。
    _spec_id = data.get("type_spec")
    if _spec_id:
        _spec = _TYPE_SPECS.get(str(_spec_id))
        if _spec is None:
            raise ValueError(
                f"[S2] field {data.get('id', '?')}: unknown type_spec {_spec_id!r}; "
                f"known={sorted(_TYPE_SPECS)}")
        data = {**_spec, **data}

    field_type_str = str(data.get("type", "string")).lower()
    field_type = _resolve_field_type(field_type_str, data.get("id"))

    storage_str = data.get("storage", "stored").lower()
    storage = FIELD_STORAGE_MAP.get(storage_str, FieldStorage.STORED)

    source_str = data.get("source", "own").lower()
    source = FIELD_SOURCE_MAP.get(source_str, FieldSource.OWN)

    ui_annotation = parse_ui_annotation(data.get("ui", {}))
    permission_annotation = parse_permission_annotation(data.get("permission", {}))
    
    semantics_data = data.get("semantics", {})
    if data.get("redundancy"):
        semantics_data = dict(semantics_data)
        semantics_data["redundancy"] = data.get("redundancy")

    field_value_help = parse_value_help(data)
    if not field_value_help:
        field_value_help = _infer_value_help_from_field(data, ui_annotation)
    # [ITEM-LOC P1 2026-12-23] location 引用候选过滤由 reference_profile 派生（单一事实，
    # 不在 value_help 重复写 filter；非条件 profile 覆盖旧 filter 字符串）。
    if (field_value_help is not None and data.get("reference_profile")
            and getattr(field_value_help, "source", None) is not None
            and getattr(field_value_help.source, "target_bo", "") == "location"):
        from meta.core import reference_contract as _rc
        derived = _rc.value_filter_for_ref(data.get("reference_profile"))
        if derived:
            field_value_help.source.value_filter = derived

    is_computed = data.get("computed", False)
    if not is_computed and isinstance(semantics_data, dict):
        is_computed = semantics_data.get("computed", False)
    # [FIX] 字段只要声明了 computation.type（如 count_relations），就视为计算字段，
    # 这样 _try_build_computed_filter / _build_computed_count_sort_clause 才能用子查询处理。
    if not is_computed:
        computation_decl = data.get("computation") or {}
        if isinstance(computation_decl, dict) and computation_decl.get("type"):
            is_computed = True

    if isinstance(semantics_data, dict) and semantics_data.get("virtual", False):
        storage = FieldStorage.VIRTUAL

    # [TBD-12 2026-10-06] 顶层 pattern / max_length 双读兼容
    # 背景: 消费端 metadata_driven_validator._check_pattern / _check_max_length 早已实现,
    #   但 MetaField 此前无 pattern 属性、parse_field 也未映射顶层 pattern / max_length
    #   ⇒ YAML 里写的 pattern / max_length 被静默丢弃(无报错无告警)。
    # 影响: pattern —— org/items/address/location/item_group/party/region/enum_value 等 9 处顶层
    #   声明从未生效(如 party.yaml:64), 业务键格式校验形同虚设;
    #   max_length —— 14 个 schema / 40+ 处, 既不校验长度也不生成列宽。
    # 策略: 顶层优先, 缺省回退 semantics(两派写法都支持, 零 YAML 迁移)。
    # 注: key_template 的 pattern(PATY-{SEQ:8}) 走编码模板引擎, 不经过 _check_pattern, 不受影响。
    _pattern = data.get("pattern")
    if not _pattern and isinstance(semantics_data, dict):
        _pattern = semantics_data.get("pattern")
    _max_length = data.get("max_length")
    if _max_length is None and isinstance(semantics_data, dict):
        _max_length = semantics_data.get("max_length")
    if _max_length is not None:
        try:
            _max_length = int(_max_length)
        except (TypeError, ValueError):
            logger.warning(
                f"[TBD-12] field {data.get('id', '?')}: invalid max_length "
                f"{_max_length!r}, ignored")
            _max_length = None

    return MetaField(
        id=data.get("id", ""),
        name=data.get("name", ""),
        field_type=field_type,
        db_column=data.get("db_column", data.get("id", "")),
        declared_type=field_type_str,
        required=data.get("required", False),
        unique=data.get("unique", False),
        default=data.get("default"),
        description=data.get("description", ""),
        storage=storage,
        source=source,
        derive_from_object=data.get("derive_from_object", ""),
        derive_from_field=data.get("derive_from_field", ""),
        derive_rule=data.get("derive_rule", ""),
        compute_expr=data.get("compute_expr", ""),
        computed=is_computed,
        computation=data.get("computation", {}),
        semantics=parse_semantics(semantics_data),
        validations=[],
        is_hierarchy_path=data.get("is_hierarchy_path", False),
        hierarchy_separator=data.get("hierarchy_separator", "/"),
        ui=ui_annotation,
        permission=permission_annotation,
        enum_values=data.get("enum_values", []),
        included_from=included_from,
        constraints=data.get("constraints", []),
        value_help=field_value_help,
        max_length=_max_length,
        pattern=_pattern or "",
        snapshot_source=parse_snapshot_source(data.get("snapshot_source")),
        # [OMC-M0 2026-12-22] 字段生命周期与派生契约（不再静默丢弃）
        deprecated=bool(data.get("deprecated", False)),
        deprecated_since=str(data.get("deprecated_since") or ""),
        deprecated_message=str(data.get("deprecated_message") or ""),
        projection_source=(data.get("projection_source")
                           if isinstance(data.get("projection_source"), dict)
                           else {}),
        semantic_role=str(data.get("semantic_role") or ""),
        relation_exempt_reason=str(data.get("relation_exempt_reason") or ""),
        relation_exempt_owner=str(data.get("relation_exempt_owner") or ""),
        relation_exempt_expiry=str(data.get("relation_exempt_expiry") or ""),
        reference_profile=data.get("reference_profile"),
        allowed_when=(data.get("allowed_when")
                      if isinstance(data.get("allowed_when"), dict) else {}),
    )


def parse_relation(data: Dict[str, Any]) -> MetaRelation:
    """解析关联关系"""
    from meta.core.relation_contract import (
        normalize_cardinality,
        normalize_on_delete,
    )

    rel_type_str = data.get("type", "reference").lower()
    rel_type = RELATION_TYPE_MAP.get(rel_type_str, RelationType.REFERENCE)
    raw_cardinality = data.get("cardinality", "1:N")
    cardinality = normalize_cardinality(raw_cardinality)
    if not isinstance(cardinality, str):
        # 保留原始类型交由 relation_contract 门禁报告，不再静默修正为默认值
        cardinality = raw_cardinality

    return MetaRelation(
        id=data.get("id", ""),
        name=data.get("name", ""),
        relation_type=rel_type,
        target_object=data.get("target", data.get("target_object", "")),
        source_field=data.get("source_field", ""),
        target_field=data.get("target_field", "id"),
        cardinality=cardinality,
        description=data.get("description", ""),
        semantics=parse_semantics(data.get("semantics", {})),
        cascade_delete=data.get("cascade_delete", False),
        ownership=data.get("ownership", False),
        display_format=data.get("display_format"),
        enforcement=str(data.get("enforcement") or "").strip() or (
            "application" if data.get("role_constraint") or data.get("target_constraint")
            else "database"),
        role_constraint=data.get("role_constraint"),
        target_constraint=data.get("target_constraint"),
        discriminator=data.get("discriminator"),
        merge_policy=str(data.get("merge_policy") or ""),
        merge_exempt_reason=str(data.get("merge_exempt_reason") or ""),
        on_delete=str(normalize_on_delete(data.get("on_delete")) or ""),
        on_delete_message=str(data.get("on_delete_message") or ""),
        reference_kind=str(data.get("reference_kind") or ""),
    )


def parse_action(data: Dict[str, Any]) -> MetaAction:
    """解析操作定义"""
    action_type_str = data.get("type", "crud").lower()
    action_type = ACTION_TYPE_MAP.get(action_type_str, ActionType.CRUD)
    
    parameters = [parse_action_parameter(p) for p in data.get("parameters", [])]
    
    return MetaAction(
        id=data.get("id", ""),
        name=data.get("name", ""),
        action_type=action_type,
        method=data.get("method", "GET"),
        path=data.get("path", ""),
        description=data.get("description", ""),
        input_schema=data.get("input_schema", {}),
        output_schema=data.get("output_schema", {}),
        semantics=parse_semantics(data.get("semantics", {})),
        parameters=parameters,
        behavior=parse_behavior(data),
    )


def parse_validation(data: Dict[str, Any]) -> MetaValidation:
    """解析校验规则"""
    severity_str = data.get("severity", "error").lower()
    severity = SEVERITY_MAP.get(severity_str, ValidationSeverity.ERROR)
    
    scope_str = data.get("scope", "field").lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.FIELD)
    
    triggers = _parse_triggers(data.get("triggers", []))
    
    return MetaValidation(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=triggers,
        condition=data.get("condition", ""),
        action=data.get("action", data.get("rule", "")),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        message=data.get("message", ""),
        error_code=data.get("error_code", ""),
        description=data.get("description", ""),
        target_fields=data.get("target_fields", []),
        severity=severity,
        validation_mode=data.get("validation_mode", "strict"),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def parse_constraint(data: Dict[str, Any]) -> MetaConstraint:
    """解析约束规则"""
    scope_str = data.get("scope", "object").lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.OBJECT)
    
    triggers = _parse_triggers(data.get("triggers", []))
    
    return MetaConstraint(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=triggers,
        condition=data.get("condition", ""),
        action=data.get("action", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        message=data.get("message", ""),
        description=data.get("description", ""),
        constraint_type=data.get("constraint_type", "check"),
        deferrable=data.get("deferrable", False),
        # [规则模型 M6b 2026-11-10] 多 key 判定 + hold 释放动作
        combine_mode=str(data.get("combine_mode") or "").lower(),
        keys=list(data.get("keys") or []),
        release_action=str(data.get("release_action") or ""),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def parse_computation(data: Dict[str, Any]) -> MetaComputation:
    """解析计算规则"""
    scope_str = data.get("scope", "field").lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.FIELD)
    
    triggers = _parse_triggers(data.get("triggers", []))
    
    return MetaComputation(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=triggers,
        condition=data.get("condition", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        description=data.get("description", ""),
        formula=data.get("formula", data.get("action", "")),
        source_fields=data.get("source_fields", []),
        target_field=data.get("target_field", ""),
        compute_on_change=data.get("compute_on_change", True),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def parse_state_transition_side_effect(data: Dict[str, Any]) -> "StateTransitionSideEffect":
    """解析状态转换副作用"""
    from meta.core.models import StateTransitionSideEffect
    return StateTransitionSideEffect(
        type=data.get("type", ""),
        target=data.get("target", ""),
        value=data.get("value"),
        handler=data.get("handler", ""),
    )


def parse_state_transition_ui_hints(data: Dict[str, Any]) -> Optional["StateTransitionUIHints"]:
    """解析状态转换 UI 提示"""
    if not data or "ui_hints" not in data:
        return None
    uh = data["ui_hints"]
    from meta.core.models import StateTransitionUIHints
    return StateTransitionUIHints(
        hidden=uh.get("hidden", False),
        label=uh.get("label", ""),
        icon=uh.get("icon", ""),
        confirm_message=uh.get("confirm_message", ""),
        highlight=uh.get("highlight", False),
        input_fields=uh.get("input_fields", []) or [],
    )


def parse_state_transition_guards(data: Dict[str, Any]) -> List[str]:
    """解析 ``state_transition`` 的 ``guards``（守卫名有序列表；缺省 = 无守卫）。

    [R1 2026-11-21] spec §5.7 第 2 步：YAML 只声明「这条边跑哪些守卫、按什么
    顺序」，守卫实现留在代码。此处只校验字段形态（字符串数组 / 非空 / 不重复）；
    守卫名是否真的实现由消费方（如 ``task_state_machine``）在构建期 fail-closed，
    本模块不 import 服务层，避免循环依赖。
    """
    raw = data.get("guards")
    if raw is None:
        return []
    rule_id = str(data.get("id", "") or "?")
    if not isinstance(raw, list):
        raise ValueError(
            "[S1] rule %s: guards 必须是字符串数组（有序；空数组 = 无守卫）"
            % rule_id)
    names: List[str] = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(
                "[S1] rule %s: guards[%d]=%r 必须是非空字符串"
                % (rule_id, index, item))
        name = item.strip()
        if name in names:
            raise ValueError(
                "[S1] rule %s: guards 重复声明 %r" % (rule_id, name))
        names.append(name)
    return names


def parse_state_transition(data: Dict[str, Any]) -> MetaStateTransition:
    """解析状态转换规则"""
    scope_str = data.get("scope", "object").lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.OBJECT)

    triggers = _parse_triggers(data.get("triggers", []))

    side_effects = []
    for se in data.get("side_effects", []):
        side_effects.append(parse_state_transition_side_effect(se))

    return MetaStateTransition(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=triggers,
        condition=data.get("condition", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        description=data.get("description", ""),
        # [S7 收敛 2026-10-29] 去掉 "status" 兜底：缺失交由 MetaStateTransition
        # 的 __post_init__ 显式报错，不再有第二处隐式真相。
        state_field=data.get("state_field", ""),
        from_states=data.get("from_states", []),
        to_state=data.get("to_state", ""),
        # [Spec 22 FR-002 2026-09-13] 引用通用 action 池的 action_id（权限码）
        action_ref=data.get("action_ref", ""),
        allowed_roles=data.get("allowed_roles", []),
        validation_expression=data.get("validation_expression", ""),
        validation_message=data.get("validation_message", ""),
        side_effects=side_effects,
        ui_hints=parse_state_transition_ui_hints(data),
        preconditions=data.get("preconditions", []),
        guards=parse_state_transition_guards(data),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def parse_trigger_rule(data: Dict[str, Any]) -> MetaTrigger:
    """解析触发规则"""
    scope_str = data.get("scope", "object").lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.OBJECT)
    
    triggers = _parse_triggers(data.get("triggers", []))
    
    return MetaTrigger(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=triggers,
        condition=data.get("condition", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        description=data.get("description", ""),
        event_type=data.get("event_type", ""),
        handler=data.get("handler", ""),
        async_exec=data.get("async_exec", True),
        retry_count=data.get("retry_count", 3),
        retry_delay=data.get("retry_delay", 1000),
        # [notification M8-1 2026-11-16] 通知路由规则字段（spec-rule-model §13.4）。
        event_name=str(data.get("event_name") or ""),
        channels=[str(item) for item in (data.get("channels") or [])],
        recipients=[
            dict(item) for item in (data.get("recipients") or [])
            if isinstance(item, dict)
        ],
        notification_template=str(data.get("template") or ""),
        dedupe=str(data.get("dedupe") or "").lower(),
        augment_subscribers=bool(data.get("augment_subscribers", False)),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def _parse_triggers(trigger_list: List[str]) -> List[RuleTrigger]:
    """解析触发时机列表"""
    triggers = []
    for t in trigger_list:
        t_lower = t.lower()
        if t_lower in RULE_TRIGGER_MAP:
            triggers.append(RULE_TRIGGER_MAP[t_lower])
    return triggers


def parse_rule(data: Dict[str, Any], bo_id: str = "") -> MetaRule:
    """
    解析规则（自动识别类型）

    [规则模型 M7-2 2026-11-12] bo_id 用于生成只读派生 ``rule_key``；
    单文件/无对象上下文（如装配单条规则）时留空，不臆造键。
    
    根据规则类型自动选择对应的解析函数
    """
    rule_type_str = data.get("type", data.get("rule_type", "validation")).lower()
    # [SSOT 2026-10-29] 未知 type 不再静默降级成 VALIDATION（拼错时会被
    # parse_validation 吞掉字段、按校验执行）。保留原文供追溯 + 显式告警。
    # [规则模型 M7-1 2026-11-12] 升级为加载期错误：未知 rule_type 报
    # RULE_TYPE_UNKNOWN；只有测试态开关 RULE_LOAD_ALLOW_UNKNOWN=1 才降级告警
    # （存量测试用临时 YAML 需要这一逃生口）。
    unknown_type = rule_type_str not in RULE_TYPE_MAP
    if unknown_type and not _allow_unknown_rule_type():
        from meta.core.rule_declaration_validator import (
            DeclarationError, RuleDeclarationError)
        raise RuleDeclarationError([DeclarationError(
            'RULE_TYPE_UNKNOWN', str(data.get("id", "") or ''),
            '未知 rule_type %r（请修正 YAML 或在 RULE_TYPE_MAP 登记）'
            % rule_type_str)])
    if unknown_type:
        logger.warning(
            "parse_rule: 未知规则类型 '%s'（rule id=%s, name=%s），按 RULE_LOAD_ALLOW_UNKNOWN=1 "
            "降级为 validation 解析",
            rule_type_str, data.get("id", ""), data.get("name", ""),
        )
    rule_type = RULE_TYPE_MAP.get(rule_type_str, RuleType.VALIDATION)

    # [R6a 2026-11-20] 分派由注册表驱动：spec.parser 指向本模块的专用解析函数；
    # 无专用解析器的类型（permission / derivation）落基类 MetaRule，语义与
    # 原 if/elif 链完全一致。
    spec = rule_type_registry.get_rule_type_spec(rule_type)
    parse_func = globals().get(spec.parser) if spec and spec.parser else None
    if parse_func is not None:
        rule = parse_func(data)
    else:
        # [SSOT 2026-10-29] 已登记但无专用解析器的类型（当前仅 PERMISSION）：
        # 只能落基类 MetaRule，且 RuleEngine 侧无执行器 —— 必须告警，不能静默。
        logger.warning(
            "parse_rule: 规则类型 '%s' 无专用解析器与执行器（rule id=%s），"
            "执行时将被判为 RULE_TYPE_NOT_IMPLEMENTED",
            rule_type_str, data.get("id", ""),
        )
        rule = MetaRule(
            id=data.get("id", ""),
            name=data.get("name", ""),
            rule_type=rule_type,
            scope=RULE_SCOPE_MAP.get(data.get("scope", "field").lower(), RuleScope.FIELD),
            triggers=_parse_triggers(data.get("triggers", [])),
            condition=data.get("condition", ""),
            action=data.get("action", ""),
            priority=data.get("priority", 100),
            enabled=data.get("enabled", True),
            message=data.get("message", ""),
            description=data.get("description", ""),
            semantics=parse_semantics(data.get("semantics", {})),
        )
    # [G1 修复 2026-10-03] 显式依赖统一在此注入，避免逐个 parse_* 重复。
    rule.depends_on = list(data.get("depends_on", []) or [])
    # [notification M8-1 2026-11-16] 逻辑归属标签（spec-rule-model §13.4）：
    # 仅用于场景筛选（如 notification / validation），不改载体。
    rule.source_tags = [
        str(item) for item in (data.get("source_tags") or []) if str(item).strip()
    ]
    # [规则模型 M1 2026-11-10] 处置动作统一注入（组合合法性由
    # rule_declaration_validator.validate_rule_actions 在加载期校验）。
    rule.disposition = str(data.get("disposition") or "").lower()
    # [R3a 2026-11-21] §4.3 词表用 warn 表示「仅告警」，既有处置词表里对应
    # WARN_ACK（不新增处置动作），在此归一以免加载期矩阵误报。
    if rule.rule_type in (RuleType.ANCHOR_POLICY, RuleType.QUANTITY_LIMIT) \
            and rule.disposition == "warn":
        rule.disposition = "warn_ack"
    # [规则模型 M5 2026-11-10] 命中策略显式声明（合法性由
    # rule_declaration_validator.validate_hit_policies 在加载期校验）。
    rule.hit_policy = str(data.get("hit_policy") or "").lower()
    # [R5 2026-11-21] 试运行声明（spec §4.5）：原样保留，不在此处 bool() 猜测
    # 转换——非布尔值由 rule_declaration_validator.validate_rule_lifecycle
    # 在加载期报 RULE_DRY_RUN_INVALID，运行期按「严格等于 True」判定。
    rule.dry_run = data.get("dry_run", False)
    # [规则模型 M6b 2026-11-10] 判定聚合方式（any / all，默认 all）；
    # 合法性由 rule_declaration_validator.validate_combine_modes 在加载期校验。
    rule.combine_mode = str(data.get("combine_mode") or "").lower()
    # [规则模型 M5 2026-11-10] 治理字段（FR-007），规则中心 validation 页签展示
    rule.version = str(data.get("version") or "")
    rule.effective_from = str(data.get("effective_from") or "")
    # [规则模型 M7-2 2026-11-12] 治理字段：order_by 仅为治理声明（规则中心展示
    # 该规则集的排序口径），不改变运行期排序；effective_to / rule_key 未声明留空，
    # 不臆造默认值（rule_key 由 bo_id + rule.id 派生）。
    rule.order_by = [str(item) for item in (data.get("order_by") or ORDER_BY)]
    rule.effective_to = str(data.get("effective_to") or "")
    rule.rule_key = bo_yaml_key(bo_id, rule.id) if bo_id else ""
    if unknown_type:
        # [SSOT 2026-10-29] 保留 YAML 原文，便于日志/排障追溯（rule_type 已降级为 VALIDATION）
        rule.custom["raw_rule_type"] = rule_type_str
    return rule


def parse_default_rule(data: Dict[str, Any]) -> MetaDefaultRule:
    """解析属性确定（默认值）规则

    [规则模型 T-06 2026-10-03]
    """
    scope_str = data.get("scope", "field").lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.FIELD)

    triggers = _parse_triggers(data.get("triggers", []))

    target_fields = data.get("target_fields", [])
    if not target_fields and data.get("target_field"):
        target_fields = [data["target_field"]]

    return MetaDefaultRule(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=triggers,
        condition=data.get("condition", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        description=data.get("description", ""),
        target_fields=target_fields,
        source_type=data.get("source_type", "constant"),
        source_value=data.get("source_value", data.get("action", "")),
        apply_mode=data.get("apply_mode", "fill_if_empty"),
        apply_on=data.get("apply_on", "both"),
        recompute=data.get("recompute", "keep"),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def parse_anchor_policy_rule(data: Dict[str, Any]) -> MetaAnchorPolicy:
    """解析锚点策略规则（spec §4.3 / R3a）。

    未登记的声明字段不静默丢弃：原样保留在 ``rule.custom``，供执行器与排障读取。
    """
    scope_str = str(data.get("scope", "object")).lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.OBJECT)

    # max_anchors 只接受整数；非法声明留给 rule_declaration_validator 报错，
    # 此处不做猜测性修正（执行器对非整数按默认 1 处理）。
    max_anchors = data.get("max_anchors", 1)
    if isinstance(max_anchors, str) and max_anchors.strip().isdigit():
        max_anchors = int(max_anchors.strip())

    consumed = set(rule_type_registry.COMMON_RULE_FIELDS) | {
        "severity", "error_code", "header_context", "required_field",
        "required_when", "forbidden_fields", "resolution", "max_anchors",
    }

    return MetaAnchorPolicy(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=_parse_triggers(data.get("triggers", [])),
        condition=data.get("condition", ""),
        action=data.get("action", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        message=data.get("message", ""),
        description=data.get("description", ""),
        error_code=data.get("error_code", ""),
        severity=SEVERITY_MAP.get(
            str(data.get("severity", "error")).lower(), ValidationSeverity.ERROR),
        header_context=str(data.get("header_context") or ""),
        required_field=str(data.get("required_field") or ""),
        required_when=str(data.get("required_when") or ""),
        forbidden_fields=[
            str(item) for item in (data.get("forbidden_fields") or [])
            if str(item).strip()
        ],
        resolution=str(data.get("resolution") or "single").strip().lower(),
        max_anchors=max_anchors,
        semantics=parse_semantics(data.get("semantics", {})),
        custom={str(key): value for key, value in data.items()
                if key not in consumed},
    )


def parse_quantity_limit_rule(data: Dict[str, Any]) -> MetaQuantityLimit:
    """解析数量上限规则（spec §4.3 / R3c）。

    兼容 §4.3 的嵌套写法（``edge.source_bo/pool``、``measure.increment/cap``）
    与扁平写法（``source_bo`` / ``pool`` / ``increment`` / ``cap``）。
    未登记的声明字段不静默丢弃：原样保留在 ``rule.custom``。
    """
    scope_str = str(data.get("scope", "line")).lower()
    scope = RULE_SCOPE_MAP.get(scope_str, RuleScope.CROSS_FIELD)

    edge = data.get("edge") if isinstance(data.get("edge"), dict) else {}
    measure = data.get("measure") if isinstance(data.get("measure"), dict) else {}

    def _pick(*keys: str) -> str:
        for key in keys:
            if key not in data:
                continue
            value = data.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
        return ""

    consumed = set(rule_type_registry.COMMON_RULE_FIELDS) | {
        "severity", "error_code", "quantity_field", "increment",
        "cap", "cap_field", "limit", "limit_parameter",
        "edge", "measure", "source_bo", "pool", "key_field",
        "tolerance_parameter",
    }

    return MetaQuantityLimit(
        id=data.get("id", ""),
        name=data.get("name", ""),
        scope=scope,
        triggers=_parse_triggers(data.get("triggers", [])),
        condition=data.get("condition", ""),
        action=data.get("action", ""),
        priority=data.get("priority", 100),
        enabled=data.get("enabled", True),
        message=data.get("message", ""),
        description=data.get("description", ""),
        error_code=data.get("error_code", ""),
        severity=SEVERITY_MAP.get(
            str(data.get("severity", "error")).lower(), ValidationSeverity.ERROR),
        quantity_field=_pick("quantity_field", "increment") or str(
            measure.get("increment") or "").strip(),
        cap_field=_pick("cap_field", "cap") or str(
            measure.get("cap") or "").strip(),
        limit=data.get("limit"),
        limit_parameter=str(data.get("limit_parameter") or "").strip(),
        source_bo=str(edge.get("source_bo") or _pick("source_bo")),
        pool=str(edge.get("pool") or _pick("pool")),
        key_field=str(edge.get("key_field") or _pick("key_field") or "id"),
        tolerance_parameter=str(data.get("tolerance_parameter") or "").strip(),
        semantics=parse_semantics(data.get("semantics", {})),
        custom={str(key): value for key, value in data.items()
                if key not in consumed},
    )


def parse_query_filter(data: Dict[str, Any]) -> MetaQueryFilter:
    """解析查询过滤条件"""
    operator_str = data.get("operator", "eq").lower()
    operator = OPERATOR_MAP.get(operator_str, QueryOperator.EQ)
    
    return MetaQueryFilter(
        field=data.get("field", ""),
        operator=operator,
        value=data.get("value"),
        param=data.get("param", ""),
        description=data.get("description", ""),
    )


def parse_query_sort(data: Dict[str, Any]) -> MetaQuerySort:
    """解析查询排序"""
    return MetaQuerySort(
        field=data.get("field", ""),
        direction=data.get("direction", "asc"),
    )


def parse_query(data: Dict[str, Any]) -> MetaQuery:
    """解析查询定义"""
    filters = [parse_query_filter(f) for f in data.get("filters", [])]
    sorts = [parse_query_sort(s) for s in data.get("sorts", data.get("order_by", []))]
    
    return MetaQuery(
        id=data.get("id", ""),
        name=data.get("name", ""),
        filters=filters,
        sorts=sorts,
        limit=data.get("limit", 0),
        offset=data.get("offset", 0),
        fields=data.get("fields", []),
        group_by=data.get("group_by", []),
        aggregates=data.get("aggregates", {}),
        description=data.get("description", ""),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def parse_index(data: Dict[str, Any]) -> MetaIndex:
    """解析索引定义（增强版）
    
    支持的索引类型（借鉴 SAP CDS @AbapCatalog.index）：
    - btree: 默认B-Tree索引
    - unique: 唯一索引
    - composite: 复合索引
    - partial: 部分索引（带WHERE条件）
    - fts: 全文索引
    """
    index_type_str = data.get("type", "btree").lower()
    index_type_map = {
        "btree": IndexType.BTREE,
        "unique": IndexType.UNIQUE,
        "composite": IndexType.COMPOSITE,
        "partial": IndexType.PARTIAL,
        "fts": IndexType.FTS,
    }
    index_type = index_type_map.get(index_type_str, IndexType.BTREE)
    
    priority_str = data.get("priority", "medium").lower()
    priority_map = {
        "high": IndexPriority.HIGH,
        "medium": IndexPriority.MEDIUM,
        "low": IndexPriority.LOW,
    }
    priority = priority_map.get(priority_str, IndexPriority.MEDIUM)
    
    source_str = data.get("source", "schema").lower()
    source_map = {
        "schema": IndexSource.SCHEMA,
        "rule_engine": IndexSource.RULE_ENGINE,
        "query_analysis": IndexSource.QUERY_ANALYSIS,
        "manual": IndexSource.MANUAL,
    }
    source = source_map.get(source_str, IndexSource.SCHEMA)
    
    if index_type == IndexType.UNIQUE:
        unique = True
    else:
        unique = data.get("unique", False)
    
    return MetaIndex(
        fields=data.get("fields", []),
        name=data.get("name", ""),
        unique=unique,
        description=data.get("description", ""),
        index_type=index_type,
        priority=priority,
        source=source,
        condition=data.get("condition", ""),
        auto_create=data.get("auto_create", True),
        db_columns=data.get("db_columns", []),
    )


def parse_view_source(data: Dict[str, Any]) -> ViewSource:
    """解析视图数据源"""
    return ViewSource(
        object=data.get("object", ""),
        alias=data.get("alias", ""),
    )


def parse_view_join(data: Dict[str, Any]) -> ViewJoin:
    """解析视图关联"""
    return ViewJoin(
        type=data.get("type", "left"),
        source=data.get("source", ""),
        target=data.get("target", ""),
        condition=data.get("condition", ""),
    )


def parse_view_aggregate(data: Dict[str, Any]) -> ViewAggregate:
    """解析视图聚合"""
    return ViewAggregate(
        field=data.get("field", ""),
        function=data.get("function", ""),
        alias=data.get("alias", ""),
    )


def parse_view_filter(data: Dict[str, Any]) -> ViewFilter:
    """解析视图过滤"""
    return ViewFilter(
        field=data.get("field", ""),
        operator=data.get("operator", "eq"),
        value=data.get("value"),
    )


def parse_view_config(data: Dict[str, Any]) -> ViewConfig:
    """解析视图配置"""
    sources = [parse_view_source(s) for s in data.get("sources", [])]
    joins = [parse_view_join(j) for j in data.get("joins", [])]
    aggregates = [parse_view_aggregate(a) for a in data.get("aggregates", [])]
    filters = [parse_view_filter(f) for f in data.get("filters", [])]
    
    return ViewConfig(
        sources=sources,
        joins=joins,
        group_by=data.get("group_by", []),
        aggregates=aggregates,
        having=data.get("having", ""),
        filters=filters,
        order_by=data.get("order_by", []),
        sql_definition=data.get("sql_definition", ""),
        cache_enabled=data.get("cache_enabled", False),
        cache_ttl=data.get("cache_ttl", 3600),
    )


def parse_virtual_config(data: Dict[str, Any]) -> VirtualConfig:
    """解析虚拟对象配置"""
    return VirtualConfig(
        usage=data.get("usage", "general"),
        source_type=data.get("source_type", "memory"),
        lifecycle=data.get("lifecycle", "transient"),
        serializable=data.get("serializable", True),
        api_config=data.get("api_config"),
    )


def parse_metric_ref(data: Dict[str, Any]) -> MetricReference:
    """解析指标引用"""
    return MetricReference(
        object_id=data.get("object_id", ""),
        field_id=data.get("field_id", ""),
        function_id=data.get("function_id", ""),
        filter=data.get("filter", ""),
    )


def parse_function(data: Dict[str, Any]) -> MetaFunction:
    """解析计算函数"""
    return_type_str = data.get("return_type", "float").lower()
    return_type = FIELD_TYPE_MAP.get(return_type_str, FieldType.FLOAT)
    
    return MetaFunction(
        id=data.get("id", ""),
        name=data.get("name", ""),
        expression=data.get("expression", ""),
        return_type=return_type,
        parameters=data.get("parameters", []),
        references=data.get("references", []),
        description=data.get("description", ""),
        semantics=parse_semantics(data.get("semantics", {})),
    )


def _resolve_authorization(object_id: str, auth_config: Dict) -> Optional[Dict]:
    if not auth_config:
        return None

    resolved = {}

    if auth_config.get("check", False):
        resolved["check"] = True
        resolved["permissions"] = dict(auth_config.get("permissions", {}))
        if "scope" in auth_config:
            resolved["scope"] = auth_config["scope"]
        for action in ("create", "read", "update", "delete"):
            if action not in resolved["permissions"] or not resolved["permissions"][action]:
                resolved["permissions"][action] = "{0}:{1}".format(object_id, action)

    if "scope" in auth_config and "scope" not in resolved:
        resolved["scope"] = auth_config["scope"]

    if "auto_owner" in auth_config:
        resolved["auto_owner"] = auth_config["auto_owner"]

    if "auto_permission" in auth_config:
        resolved["auto_permission"] = auth_config["auto_permission"]

    if "inherit_to_children" in auth_config:
        resolved["inherit_to_children"] = auth_config["inherit_to_children"]

    return resolved if resolved else None


def parse_shared_properties(schema_dir: str = None) -> Dict[str, List[Dict[str, Any]]]:
    if schema_dir is None:
        schema_dir = str(Path(__file__).parent.parent / "schemas")
    sp_path = os.path.join(schema_dir, "shared_properties.yaml")
    if not os.path.exists(sp_path):
        return {}
    try:
        with open(sp_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        if not data or not isinstance(data, dict):
            return {}
        return data
    except Exception as e:
        print("[YAML Loader] Error loading shared_properties.yaml: {0}".format(str(e)))
        return {}


def parse_aspects_yaml(schema_dir: str) -> Dict[str, Dict]:
    aspects_path = os.path.join(schema_dir, "aspects.yaml")
    result: Dict[str, Dict] = {}

    if os.path.exists(aspects_path):
        try:
            with open(aspects_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f)
            if data and isinstance(data, dict):
                for aspect_name, aspect_def in data.items():
                    if isinstance(aspect_def, dict):
                        # [B12 修复 2026-10-05] 移除死键 "validations"——_resolve_aspects
                        # 只消费 fields / rules，从不读取该键。
                        result[aspect_name] = {
                            "fields": aspect_def.get("fields", []),
                            "rules": aspect_def.get("rules", []),
                        }
                    elif isinstance(aspect_def, list):
                        result[aspect_name] = {
                            "fields": aspect_def,
                            "rules": [],
                        }
        except Exception as e:
            print("[YAML Loader] Error loading aspects.yaml: {0}".format(str(e)))

    sp_path = os.path.join(schema_dir, "shared_properties.yaml")
    if os.path.exists(sp_path):
        try:
            with open(sp_path, "r", encoding="utf-8") as f:
                sp_data = yaml.safe_load(f)
            if sp_data and isinstance(sp_data, dict):
                for group_name, group_fields in sp_data.items():
                    if group_name not in result:
                        if isinstance(group_fields, list):
                            result[group_name] = {
                                "fields": group_fields,
                                "rules": [],
                            }
        except Exception as e:
            print("[YAML Loader] Error loading shared_properties.yaml for aspects: {0}".format(str(e)))

    return result


def _substitute_object_placeholders(value: Any, object_id: str) -> Any:
    """递归替换切面字段中的 `$object_id` 占位符。

    切面定义是静态复用的，但部分字段（如单据类型的 `value_help.scope_bo`）
    必须指向「引用该切面的对象」；加载时把占位符替换为对象 id。
    """
    if isinstance(value, str):
        return object_id if value == "$object_id" else value
    if isinstance(value, dict):
        return {k: _substitute_object_placeholders(v, object_id) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute_object_placeholders(v, object_id) for v in value]
    return value


def _resolve_aspects(
    data: Dict[str, Any],
    aspects_defs: Dict[str, Dict],
    shared_props: Dict[str, List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    aspect_names = data.get("aspects", [])
    includes = data.get("includes", [])
    if not aspect_names and includes:
        aspect_names = includes
    if not aspect_names:
        return data

    local_field_ids = set()
    for f in data.get("fields", []):
        local_field_ids.add(f.get("id", ""))

    object_id = str(data.get("id") or "")
    merged_fields = []
    merged_rules = []
    seen_field_ids: Dict[str, str] = {}

    for aspect_name in aspect_names:
        aspect_def = aspects_defs.get(aspect_name)
        if aspect_def is None:
            if shared_props:
                group_fields = shared_props.get(aspect_name, [])
                for sf in group_fields:
                    sf_copy = dict(sf)
                    sf_copy["included_from"] = aspect_name
                    merged_fields.append(sf_copy)
            continue

        aspect_fields = aspect_def.get("fields", [])
        for sf in aspect_fields:
            sf_copy = dict(sf)
            if object_id:
                sf_copy = _substitute_object_placeholders(sf_copy, object_id)
            sf_id = sf_copy.get("id", "")
            if sf_id in seen_field_ids:
                print("[YAML Loader] Warning: field '{0}' from aspect '{1}' overrides aspect '{2}'".format(
                    sf_id, aspect_name, seen_field_ids[sf_id]))
            sf_copy["included_from"] = aspect_name
            seen_field_ids[sf_id] = aspect_name
            merged_fields.append(sf_copy)

        for rule_data in aspect_def.get("rules", []):
            rule_copy = dict(rule_data)
            original_id = rule_copy.get("id", "")
            if original_id:
                rule_copy["id"] = "{0}__{1}".format(aspect_name, original_id)
            merged_rules.append(rule_copy)

    existing_fields = data.get("fields", [])
    final_fields = []
    for mf in merged_fields:
        mf_id = mf.get("id", "")
        if mf_id not in local_field_ids:
            final_fields.append(mf)
        else:
            for lf in existing_fields:
                if lf.get("id", "") == mf_id:
                    lf["included_from"] = mf.get("included_from", "")
                    break
    final_fields.extend(existing_fields)

    data = dict(data)
    data["fields"] = final_fields
    data["aspects"] = aspect_names
    data["includes"] = includes

    if merged_rules:
        existing_rules = list(data.get("rules", []))
        existing_rules.extend(merged_rules)
        data["rules"] = existing_rules

    return data


def _resolve_includes_compat(data: Dict[str, Any], shared_props: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    return _resolve_aspects(data, aspects_defs={}, shared_props=shared_props)


_resolve_includes = _resolve_includes_compat


# [S2 2026-11-06] 类型规格别名注册表（_type_specs.yaml）。
# 同一「type + max_length + pattern」组合只需定义一次，字段用 type_spec 引用。
_TYPE_SPECS: Dict[str, Dict[str, Any]] = {}


def load_type_specs(dir_path: str) -> Dict[str, Dict[str, Any]]:
    """加载 <schema_dir>/_type_specs.yaml；文件不存在则清空注册表。

    规格键与 parse_field 读取的 YAML 键一致（type / max_length / pattern 等）；
    合并规则：字段显式值 > spec 值 > 内置默认值。
    """
    global _TYPE_SPECS
    path = Path(dir_path) / "_type_specs.yaml"
    if not path.exists():
        _TYPE_SPECS = {}
        return _TYPE_SPECS
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    specs = data.get("type_specs") or {}
    if not isinstance(specs, dict):
        raise ValueError(
            "[S2] _type_specs.yaml: type_specs 必须是映射，实际为 {0}".format(
                type(specs).__name__))
    _TYPE_SPECS = {
        str(k): dict(v) for k, v in specs.items() if isinstance(v, dict)
    }
    _info("[YAML Loader] Loaded {0} type_specs: {1}".format(
        len(_TYPE_SPECS), ", ".join(sorted(_TYPE_SPECS))))
    return _TYPE_SPECS


#: 切面字段索引缓存：{schema_dir: (aspects/shared mtime 戳, {aspect: {field_id, ...}})}
_ASPECT_FIELD_INDEX_CACHE: Dict[str, Any] = {}


def _resolve_schema_dir(source_file: str = "") -> str:
    """定位 schema 目录：优先 source_file 所在目录（含 aspects.yaml 时），否则回退标准目录。

    `parse_meta_object` 在测试中常以相对文件名（如 "purchase_order.yaml"）调用，
    此时 dirname 不可靠，统一回退 `meta/schemas`。
    """
    if source_file:
        candidate = os.path.dirname(os.path.abspath(source_file))
        if (os.path.exists(os.path.join(candidate, "aspects.yaml"))
                or os.path.exists(os.path.join(candidate, "shared_properties.yaml"))):
            return candidate
    return str(Path(__file__).parent.parent / "schemas")


def _aspect_field_ids_by_name(schema_dir: str) -> Dict[str, set]:
    """返回 {切面名: 注入字段 id 集合}，按 aspects.yaml/shared_properties.yaml mtime 缓存。"""
    stamp = tuple(
        os.path.getmtime(os.path.join(schema_dir, name))
        if os.path.exists(os.path.join(schema_dir, name)) else 0.0
        for name in ("aspects.yaml", "shared_properties.yaml")
    )
    cached = _ASPECT_FIELD_INDEX_CACHE.get(schema_dir)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    index: Dict[str, set] = {}
    for aspect_name, aspect_def in parse_aspects_yaml(schema_dir).items():
        ids = set()
        for item in aspect_def.get("fields") or []:
            if isinstance(item, dict):
                for key in ("id", "db_column"):
                    if item.get(key):
                        ids.add(str(item[key]))
        index[str(aspect_name)] = ids
    _ASPECT_FIELD_INDEX_CACHE[schema_dir] = (stamp, index)
    return index


def _parse_guard_items(raw: Any, object_id: str, source_file: str = "",
                       where: str = "guards") -> List[Dict[str, Any]]:
    """[C5 2026-11-21] 解析守卫声明：字符串名简写或 ``{name, when, params, on}``。

    只做形态校验；守卫名是否存在由 ``declaration_refs.validate_guard_references``
    在加载期 fail-closed 校验（未实现 → 加载失败）。
    """
    if raw is None:
        return []
    suffix = " ({0})".format(source_file) if source_file else ""
    if not isinstance(raw, list):
        raise ValueError("[S3] {0}: {1} 必须是数组{2}".format(
            object_id, where, suffix))
    from meta.core.guard_registry import validate_when

    items: List[Dict[str, Any]] = []
    seen = {}
    for index, item in enumerate(raw):
        if isinstance(item, str):
            name = item.strip()
            declaration: Dict[str, Any] = {'name': name}
        elif isinstance(item, dict):
            name = str(item.get('name') or '').strip()
            declaration = {'name': name}
            when = item.get('when')
            if when is not None:
                if not isinstance(when, str) or not when.strip():
                    raise ValueError(
                        "[S3] {0}: {1}[{2}].when 必须是非空字符串{3}".format(
                            object_id, where, index, suffix))
                try:
                    validate_when(when)
                except ValueError as exc:
                    raise ValueError(
                        "[S3] {0}: {1}[{2}].when 非法：{3}{4}".format(
                            object_id, where, index, exc, suffix))
                declaration['when'] = when.strip()
            params = item.get('params')
            if params is not None:
                if not isinstance(params, dict):
                    raise ValueError(
                        "[S3] {0}: {1}[{2}].params 必须是映射{3}".format(
                            object_id, where, index, suffix))
                declaration['params'] = dict(params)
            actions = item.get('actions')
            if actions is not None:
                if not isinstance(actions, list) or not actions:
                    raise ValueError(
                        "[S3] {0}: {1}[{2}].actions 必须是非空动作数组{3}".format(
                            object_id, where, index, suffix))
                declaration['actions'] = [str(value) for value in actions]
            fields = item.get('fields')
            if fields is not None:
                if not isinstance(fields, list) or not fields:
                    raise ValueError(
                        "[S3] {0}: {1}[{2}].fields 必须是非空字段数组{3}".format(
                            object_id, where, index, suffix))
                declaration['fields'] = [str(value) for value in fields]
        else:
            raise ValueError(
                "[S3] {0}: {1}[{2}] 必须是守卫名字符串或映射{3}".format(
                    object_id, where, index, suffix))
        if not name:
            raise ValueError(
                "[S3] {0}: {1}[{2}] 缺少 name{3}".format(
                    object_id, where, index, suffix))
        params = declaration.get('params') or {}
        signature = (
            declaration.get('when'),
            tuple(declaration.get('actions') or ()),
            tuple(declaration.get('fields') or ()),
            tuple(sorted((str(key), repr(value))
                         for key, value in params.items())),
        )
        if name in seen and signature in seen[name]:
            raise ValueError(
                "[S3] {0}: {1} 重复声明守卫 {2!r}{3}".format(
                    object_id, where, name, suffix))
        seen.setdefault(name, set()).add(signature)
        items.append(declaration)
    return items


def _validate_raw_states(raw: Any, object_id: str, source_file: str = "") -> None:
    """[DTBO-12] states 声明形态校验（委派 state_machine_contract.validate）。"""
    where = " ({0})".format(source_file) if source_file else ""
    if raw is None:
        return
    from meta.core.state_machine_contract import validate as validate_state_decl

    issues = validate_state_decl(object_id, {"states": raw}, strict=True)
    for issue in issues:
        if issue.reason != "invalid_states_shape":
            continue
        raise ValueError("[S1] {0}: {1}{2}".format(object_id, issue.message, where))
    for index, item in enumerate(raw or []):
        if isinstance(item, dict):
            _parse_guard_items(item.get("guards"), object_id, source_file,
                               "state {0!r} 的 guards".format(item.get("code")))


def _validate_state_declarations(obj: MetaObject, source_file: str = "",
                                 raw_doc: Optional[Dict[str, Any]] = None) -> None:
    """[S1] 状态目录/矩阵的 fail-fast 校验（状态机声明委派 state_machine_contract）。

    规则：① 状态目录/迁移声明结构与成员统一由内核 validate 校验（含 transitions）；
          ② 矩阵 key 必须出现在 obj.states 或任一 state_transition 的 from/to；
          ③ 矩阵中的字段 id 必须存在于 obj.fields（含本对象 `aspects:` 注入字段）。
    违规直接抛错（启动失败），不静默忽略。
    """
    where = " ({0})".format(source_file) if source_file else ""
    from meta.core.state_machine_contract import STRUCTURAL_REASONS, validate as validate_state_decl

    raw = raw_doc if raw_doc is not None else {"states": [
        {"code": state.code, "label": state.label, "category": state.category,
         "seq": state.seq} for state in obj.states]}
    for issue in validate_state_decl(obj.id, raw, strict=False):
        if issue.severity != "error" or issue.reason not in STRUCTURAL_REASONS:
            continue
        raise ValueError("[S1] {0}: {1}{2}".format(obj.id, issue.message, where))

    declared = {state.code for state in obj.states}
    transition_states: set = set()
    for rule in obj.rules:
        if getattr(rule, "rule_type", None) != RuleType.STATE_TRANSITION:
            continue
        from_states = [s for s in (getattr(rule, "from_states", []) or [])
                       if s not in ("", "*")]
        to_state = getattr(rule, "to_state", "")
        transition_states.update(from_states)
        if to_state:
            transition_states.add(to_state)

    if not obj.state_field_policies:
        return
    allowed = declared | transition_states
    field_ids = {f.id for f in obj.fields}
    # ⑤ 的合法字段集合 = 自有 fields ∪ 本对象 `aspects:` 注入字段。
    # 与 parse_document_profile 的既有口径一致（切面字段在原始 YAML 解析阶段尚未合并）；
    # 经 load_yaml_directory 装载时切面已 merge，此处并集是幂等的。
    if obj.aspects:
        aspect_index = _aspect_field_ids_by_name(_resolve_schema_dir(source_file))
        for aspect_name in obj.aspects:
            field_ids |= aspect_index.get(str(aspect_name), set())
    for state, policy in obj.state_field_policies.items():
        if state not in allowed:
            raise ValueError(
                "[S1] {0}: state_field_policies 引用了未声明的状态 {1!r}{2}；"
                "已声明 states={3} / transitions={4}".format(
                    obj.id, state, where,
                    sorted(declared), sorted(transition_states)))
        for kind in ("readonly", "required", "hidden"):
            for fid in getattr(policy, kind, []) or []:
                if fid not in field_ids:
                    raise ValueError(
                        "[S1] {0}: state {1!r} 的 {2} 引用了不存在的字段 {3!r}{4}".format(
                            obj.id, state, kind, fid, where))


def parse_document_profile(
    obj: MetaObject,
    data: Dict[str, Any],
    source_file: str = "",
) -> Optional[MetaDocumentProfile]:
    """[S7.1 2026-11-06] 解析对象顶层 `document:` 段（事实单据六件套，G13）。

    只做对象内自洽校验（字段存在 / posting_state 在状态目录内 / 冲销 id 可解析）；
    跨对象引用（line_object 及其字段）在 `validate_document_profiles()` 中统一校验，
    因为子对象可能在抬头对象之后才加载。
    """
    raw = data.get("document")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(
            "[S7] {0}: document 必须是映射{1}".format(
                obj.id, " ({0})".format(source_file) if source_file else ""))

    where = " ({0})".format(source_file) if source_file else ""
    field_ids = {f.id for f in obj.fields}
    # document_type_field 常由 aspect（document_type_aspect）提供；parse_meta_object
    # 直接解析原始 YAML 时切面尚未合并，故此处只校验自有字段，跨对象校验时再验类型字段。
    _IN_OBJECT_FIELDS = ("number_field", "business_date_field", "state_field",
                         "version_field")
    for key in _IN_OBJECT_FIELDS:
        value = str(raw.get(key) or "")
        if value and value not in field_ids:
            raise ValueError(
                "[S7] {0}: document.{1}={2!r} 不存在于 fields{3}".format(
                    obj.id, key, value, where))

    posting_state = str(raw.get("posting_state") or "")
    if posting_state:
        declared = {s.code for s in obj.states}
        if not declared:
            raise ValueError(
                "[S7] {0}: document.posting_state={1!r} 但对象未声明 states{2}".format(
                    obj.id, posting_state, where))
        if posting_state not in declared:
            raise ValueError(
                "[S7] {0}: document.posting_state={1!r} 不在 states 中；"
                "已声明 states={2}{3}".format(
                    obj.id, posting_state, sorted(declared), where))

    reversal_profile = str(raw.get("reversal_profile") or "")
    if reversal_profile:
        # [C7 加固 2026-11-21] 档位必须在「平台 REVERSAL_PROFILES ∪ 本文件顶层
        # reversal_profiles」内；否则加载期即失败（拼错的档位此前要跑到运行期
        # 冲销才 KeyError）。enforce 之外（默认 warn）只告警，保留降级回滚通道。
        from meta.core import reversal_contract
        profiles = dict(reversal_contract.get_all_profiles())
        custom = data.get("reversal_profiles")
        if isinstance(custom, dict):
            profiles.update(custom)
        if reversal_profile not in profiles:
            candidates = difflib.get_close_matches(
                reversal_profile, sorted(profiles), n=3)
            message = (
                "[S7] {0}: document.reversal_profile={1!r} 不是已注册的冲销档位{2}；"
                "可用档位={3}{4}".format(
                    obj.id, reversal_profile, where, sorted(profiles),
                    "；是否想写 {0}？".format(candidates) if candidates else ""))
            if enforcement_mode() == 'enforce':
                raise ValueError(message)
            logger.warning("[C7] %s", message)

    snapshot_fields = [str(f) for f in (raw.get("snapshot_fields") or [])]
    editable_states = [str(s) for s in (raw.get("editable_states") or [])]
    if editable_states:
        state_codes = {
            str(item.get("code")) for item in (data.get("states") or [])
            if isinstance(item, dict) and item.get("code")
        }
        unknown_editable = [s for s in editable_states if s not in state_codes]
        if unknown_editable:
            raise ValueError(
                "[EX-01] {0}: document.editable_states 含未声明状态 {1}{2}".format(
                    obj.id, unknown_editable, where))
    numbering = raw.get("numbering") or {}
    if not isinstance(numbering, dict):
        raise ValueError(
            "[S7] {0}: document.numbering 必须是映射{1}".format(obj.id, where))

    # [P6-B4 2026-12-12] 行序号步长：只认 `step`（正整数）；拼错的键不会被消费，
    # 必须在加载期报错，否则「声明了 10 却按 1 递增」只能靠撞号才发现。
    line_sequence = raw.get("line_sequence") or {}
    if not isinstance(line_sequence, dict):
        raise ValueError(
            "[S7] {0}: document.line_sequence 必须是映射{1}".format(obj.id, where))
    unknown = sorted(set(str(key) for key in line_sequence) - {"step"})
    if unknown:
        raise ValueError(
            "[S7] {0}: document.line_sequence 含未知键 {1}{2}；只支持 step".format(
                obj.id, unknown, where))
    step = line_sequence.get("step")
    if step is None or step == "":
        step = 1
    else:
        try:
            step = int(step)
        except (TypeError, ValueError):
            raise ValueError(
                "[S7] {0}: document.line_sequence.step={1!r} 不是整数{2}".format(
                    obj.id, step, where))
        if step < 1:
            raise ValueError(
                "[S7] {0}: document.line_sequence.step 必须为正整数（实际 {1}）{2}".format(
                    obj.id, step, where))

    return MetaDocumentProfile(
        number_field=str(raw.get("number_field") or ""),
        business_date_field=str(raw.get("business_date_field") or ""),
        state_field=str(raw.get("state_field") or ""),
        posting_state=posting_state,
        document_type_field=str(raw.get("document_type_field") or ""),
        line_object=str(raw.get("line_object") or ""),
        line_parent_field=str(raw.get("line_parent_field") or ""),
        line_sequence_field=str(raw.get("line_sequence_field") or ""),
        reversal_profile=reversal_profile,
        snapshot_fields=snapshot_fields,
        version_field=str(raw.get("version_field") or "version"),
        numbering=dict(numbering),
        line_sequence={"step": step},
        editable_states=[str(s) for s in (raw.get("editable_states") or [])],
    )


def validate_document_profiles(objects: List[MetaObject]) -> None:
    """[S7.1] 跨对象校验：line_object 必须存在，且其 parent/sequence 字段必须存在。"""
    by_id = {obj.id: obj for obj in objects}
    for obj in objects:
        profile = getattr(obj, "document_profile", None)
        if profile is None:
            continue
        # 切面合并后校验 document_type_field / snapshot_fields（可能由 aspect 提供）
        own_fields = {f.id for f in obj.fields}
        if profile.document_type_field and profile.document_type_field not in own_fields:
            raise ValueError(
                "[S7] {0}: document.document_type_field={1!r} 不存在于 fields".format(
                    obj.id, profile.document_type_field))
        for name in profile.snapshot_fields:
            if name not in own_fields:
                raise ValueError(
                    "[S7] {0}: document.snapshot_fields 含未知字段 {1!r}".format(
                        obj.id, name))
        if not profile.line_object:
            continue
        child = by_id.get(profile.line_object)
        if child is None:
            raise ValueError(
                "[S7] {0}: document.line_object={1!r} 不是已加载的对象".format(
                    obj.id, profile.line_object))
        child_fields = {f.id for f in child.fields}
        for key in ("line_parent_field", "line_sequence_field"):
            value = getattr(profile, key)
            if value and value not in child_fields:
                raise ValueError(
                    "[S7] {0}: document.{1}={2!r} 不存在于 {3}.fields".format(
                        obj.id, key, value, profile.line_object))


# [P1-2 2026-11-06] 对象定义 YAML 的顶层键白名单。
#
# [C1 2026-11-21] 白名单已迁到 declaration_schema.KNOWN_KEYS['bo']（唯一写点）；
# 此处保留同名别名，既有脚本 / 测试的 import 不受影响。
#
# 注意：只对「含顶层 id: 的对象定义」生效。schemas/ 目录里另有配置字典
# （hierarchies.yaml / dimension_object_mapping.yaml / shared_properties.yaml 等），
# 其顶层就是业务键，不做本校验（判据同 load_yaml_directory 的对象定义判据）。
_KNOWN_OBJECT_KEYS = _DECLARATION_KNOWN_KEYS['bo']


def find_unknown_keys(data: Dict[str, Any]) -> List[str]:
    """返回对象定义 YAML 中未被解析器消费的顶层键（拼写错误的信号）。

    非对象定义（无顶层 `id:`）返回空列表 —— 配置字典的顶层就是业务键。
    """
    if not isinstance(data, dict) or "id" not in data:
        return []
    return sorted(str(key) for key in data if str(key) not in _KNOWN_OBJECT_KEYS)


def _parse_metric_definitions(object_type: str, raw: Any) -> List[Any]:
    """解析 ``metrics:`` 段为 ``MetricDefinition`` 列表（M6a-3）。

    结构与 ``rule_metrics.MetricDefinition`` 同口径，非法声明在加载期即报错：
      · 段必须是列表，每项是映射；
      · code / formula 必填，同一对象内 code 唯一；
      · object_type 缺省取所在 BO 的 id，显式 ``'*'`` 表示跨对象共享定义。

    注意：这是 L0 派生度量（单行公式、单据内求值、不落库），
    与 ``analytical_model`` 的 fact / measures / aggregates 报表语义无关。
    """
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError(
            "[M6a-3] {0}: metrics 必须是列表".format(object_type))

    from meta.core.rule_metrics import MetricDefinition

    definitions: List[Any] = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(
                "[M6a-3] {0}: metrics 每项必须是映射".format(object_type))
        code = str(item.get("code") or "").strip()
        if code in seen:
            raise ValueError(
                "[M6a-3] {0}: 度量 {1} 重复定义".format(object_type, code))
        seen.add(code)
        definitions.append(MetricDefinition(
            code=code,
            formula=item.get("formula"),
            inputs=tuple(item.get("inputs") or ()),
            unit=item.get("unit", ""),
            precision=item.get("precision", 2),
            object_type=str(item.get("object_type") or object_type),
        ))
    return definitions


def parse_validation_guards(raw: Any, object_id: str = "",
                            source_file: str = "") -> List[ValidationGuardDef]:
    """[DTBO-09 M5 2026-12-25] 解析顶层 validation_guards（只登记身份/元数据，不改执行）。"""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ValueError(
            "[DTBO-09] {0}: validation_guards 必须是列表（{1}）".format(
                object_id, source_file or "?"))
    from meta.core import state_machine_contract as _smc
    guards: List[ValidationGuardDef] = []
    for index, item in enumerate(raw):
        where = "[DTBO-09] {0}: validation_guards[{1}]".format(object_id, index)
        if not isinstance(item, dict):
            raise ValueError(where + " 必须是映射")
        trigger_issues = _smc.validate_trigger_list(
            item.get("trigger"), object_id=object_id,
            path="validation_guards[{0}]".format(index))
        if trigger_issues:
            raise ValueError("%s %s" % (
                where, "；".join(issue.message for issue in trigger_issues)))
        previous_ids = item.get("previous_ids")
        guards.append(ValidationGuardDef(
            id=str(item.get("id") or "").strip(),
            type=str(item.get("type") or "guard_rule").strip(),
            handler=str(item.get("handler") or "").strip(),
            trigger=[str(value).strip() for value in (item.get("trigger") or [])],
            severity=str(item.get("severity") or "error").strip(),
            message=str(item.get("message") or "").strip(),
            previous_ids=([str(value) for value in previous_ids]
                          if isinstance(previous_ids, list) else []),
        ))
    return guards


def parse_meta_object(data: Dict[str, Any], source_file: str = "") -> MetaObject:
    fields = [parse_field(f, included_from=f.get("included_from", "")) for f in data.get("fields", [])]
    relations = [parse_relation(r) for r in data.get("relations", [])]
    actions = [parse_action(a) for a in data.get("actions", [])]
    queries = [parse_query(q) for q in data.get("queries", [])]
    rules = [
        parse_rule(r, bo_id=str(data.get("id", "") or ""))
        for r in data.get("rules", [])
    ]
    # [M3 FR-011 2026-10-29] 派生字段禁止作为 state_transition.state_field
    _validate_derived_state_field(rules, data.get("id", ""), source_file)
    indexes = [parse_index(i) for i in data.get("indexes", [])]
    functions = [parse_function(f) for f in data.get("functions", [])]
    
    object_type_str = data.get("object_type", "entity").lower()
    object_type = OBJECT_TYPE_MAP.get(object_type_str, ObjectType.ENTITY)
    
    view_config = None
    if data.get("view_config"):
        view_config = parse_view_config(data.get("view_config"))
    
    virtual_config = None
    if data.get("virtual_config"):
        virtual_config = parse_virtual_config(data.get("virtual_config"))
    
    ui_view_config = parse_ui_view_config(data.get("ui_view_config", {}), data.get("fields"))

    ui_view_configs = {}
    for name, config in data.get("ui_view_configs", {}).items():
        ui_view_configs[name] = parse_ui_view_config(config, data.get("fields"))

    authorization = _resolve_authorization(
        data.get("id", ""),
        data.get("authorization", None),
    )

    aspects = data.get("aspects", [])
    includes = data.get("includes", [])
    if not aspects and includes:
        aspects = includes

    # [Spec §12.4 R26 2026-11-12] 对象 archetype 派生：显式 bo_category > 映射 > 默认
    _bo_category, _bo_sub_category, _archetype = _derive_object_category(data, source_file)

    obj = MetaObject(
        id=data.get("id", ""),
        name=data.get("name", ""),
        table_name=data.get("table_name", ""),
        description=data.get("description", ""),
        object_type=object_type,
        view_config=view_config,
        virtual_config=virtual_config,
        base_objects=data.get("base_objects", []),
        includes=includes,
        aspects=aspects,
        functions=functions,
        persistent=data.get("persistent", True),
        is_view=data.get("is_view", False),
        view_definition=data.get("view_definition", ""),
        write_anchor=data.get("write_anchor", ""),
        soft_delete=data.get("soft_delete", False),
        soft_delete_field=data.get("soft_delete_field", "is_deleted"),
        soft_delete_value=data.get("soft_delete_value", True),
        soft_delete_undelete_value=data.get("soft_delete_undelete_value", False),
        fields=fields,
        relations=relations,
        indexes=indexes,
        actions=actions,
        rules=rules,
        queries=queries,
        parent_object=data.get("parent_object", data.get("parent", "")),
        semantics=parse_semantics(data.get("semantics", {})),
        import_export=parse_import_export_config(data.get("import_export", {})),
        alternative_keys=parse_alternative_keys(
            data.get("alternative_keys"), fields,
            data.get("id", ""), source_file),
        field_sets=parse_field_sets(
            data.get("field_sets"), data.get("id", ""), source_file),
        audit=parse_audit_config(data.get("audit", {})),
        analytical_model=data.get("analytical_model", {}),
        # [Rule Model M6a-3 2026-11-10] 派生度量声明（metrics: 段）
        metrics=_parse_metric_definitions(data.get("id", ""), data.get("metrics")),
        key_template=parse_key_template(data),
        # [DP-02 2026-11-22] 默认值推导声明（defaults_resolver 消费）
        defaults=[dict(item) for item in (data.get("defaults") or [])
                  if isinstance(item, dict)],
        # [DP-04 2026-11-22] 计算字段声明（computed_fields 消费）
        computed=[dict(item) for item in (data.get("computed") or [])
                  if isinstance(item, dict)],
        # [DP-05 2026-11-22] 字段校验声明（record_validations 消费）
        validations=[dict(item) for item in (data.get("validations") or [])
                     if isinstance(item, dict)],
        # [MDM 2026-11-22] 字段主控与合成顺序声明（master_data 消费）
        mastered_by=[dict(item) for item in (data.get("mastered_by") or [])
                     if isinstance(item, dict)],
        # [EM-P0-1 2026-12-18] 主数据治理画像（只读治理元数据）
        master_data_profile=parse_master_data_profile(
            data.get("master_data_profile"), str(data.get("id", "") or ""),
            source_file),
        system_object=parse_system_object(
            data.get("system_object"), str(data.get("id", "") or ""),
            source_file),
        bounded_context=str(data.get("bounded_context") or ""),
        # [B1-0c 2026-12-23] 有效期端点语义声明（half_open | as_of_latest）
        temporal_semantics=parse_temporal_semantics(
            data.get("temporal_semantics"), str(data.get("id", "") or ""),
            source_file),
        ui_view_config=ui_view_config,
        ui_view_configs=ui_view_configs,
        # [C9 2026-11-21] 按钮声明（ui_detail_derivation 消费，派生 detail.actions）
        ui_actions=data.get("ui_actions") or {},
        authorization=authorization,
        deletability=parse_deletability(data),
        addability=parse_addability(data),
        # [跨实例协作 S2 2026-11-21] 可交换对象声明；校验见 tools/validate_exchangeable.py
        exchangeable=bool(data.get("exchangeable", False)),
        display_name_field=data.get("display_name_field"),
        skip_generic_api=data.get("skip_generic_api", False),
        # [P3 2026-11-10] 通用 API 档位；skip_generic_api=True 时归一为 disabled
        generic_api_mode=(
            "disabled" if data.get("skip_generic_api", False)
            else (data.get("generic_api_mode") or "full")
        ),
        # [租户 P1 2026-11-17] 显式租户归属；空 = 生成器按 tenancy.py 分类推断
        tenancy=(data.get("tenancy") or ""),
        tenancy_reason=(data.get("tenancy_reason") or ""),
        state_machine_required=data.get("requires_state_machine", False),
        # [Reversal Platform D1 2026-11-06] 逆向写面声明（规格 §7）
        doc_effect=data.get("doc_effect") or {},
        # [C2 2026-11-21 / TP-08] 单据流消耗池声明（doc_flow.pools）
        doc_flow=(data.get("doc_flow")
                  if isinstance(data.get("doc_flow"), dict) else {}),
        # [Spec 24 T1 2026-11-06] 业务对象组织边界声明
        org_scope=data.get("org_scope") or {},
        # [Rule Convergence M1 2026-11-07] 单据编号声明
        numbering=data.get("numbering") or {},
        # [HCM P1 T13 2026-12-12] 打印模板挂载声明（print_capability / print_template_service 消费）
        print_templates=(data.get("print_templates")
                         if isinstance(data.get("print_templates"), dict) else {}),
        # [Rule Convergence M2 2026-11-07] 审批对象注册声明
        approval=data.get("approval") or {},
        # [S8 Wave D FR-8 2026-11-10] 行来源策略（document_role → 允许来源种类）
        line_source_policy=parse_line_source_policy(
            data.get("id") or "", data.get("line_source_policy")),
        # [M1-04 2026-11-16] 附件目标声明式白名单（D-PC-10）：
        # attachment: {enabled: true, max_size_mb: 20, allowed_mime: [...]}
        attachment_enabled=bool(_attachment_decl(data).get("enabled", False)),
        attachment_max_size_mb=_attachment_decl(data).get("max_size_mb"),
        attachment_allowed_mime=list(
            _attachment_decl(data).get("allowed_mime") or []),
    )
    # [Spec §12.4 R26 2026-11-12] 派生值只用于展示 / 序列化 / 生成物，
    # 不参与运行期判定：category_config 仍取构造期默认模板，
    # 避免把状态机等守卫隐式打开（requires_state_machine 只认显式声明）。
    if _bo_category is not None:
        obj.bo_category = _bo_category
    if _bo_sub_category is not None:
        obj.bo_sub_category = _bo_sub_category
    if _archetype is not None and getattr(obj.semantics, "category", "") != _archetype.value:
        # [Spec §12.4 R25 2026-11-12] 读取层归一（别名 → 规范值），YAML 零改动；
        # 保持 str 类型，避免破坏下游序列化。
        obj.semantics.category = _archetype.value
    obj._deletion_policy = parse_deletion_policy(data)
    obj.associations = parse_associations(data)
    obj.deletion_policy = parse_deletion_policy(data)
    obj.revision_policy = parse_revision_policy(data, [f.id for f in fields], source_file=source_file)
    obj.hierarchy = parse_hierarchy(data)
    obj.context = parse_context(data)
    obj.cascade_select = parse_cascade_select(data)

    # [S1 2026-11-06] 状态目录 + 状态×字段矩阵；默认空 = 行为不变。
    # [C6 2026-11-21] 先校验原始形态，避免缺 code 的项被过滤后静默丢失。
    _validate_raw_states(data.get("states"), obj.id, source_file)
    obj.states = [
        MetaStateDefinition(
            code=str(item.get("code", "")),
            label=item.get("label", ""),
            category=item.get("category", "normal"),
            is_system_locked=bool(item.get("is_system_locked", False)),
            seq=int(item.get("seq", 0) or 0),
            guards=_parse_guard_items(item.get("guards"), obj.id, source_file,
                                      "state {0!r} 的 guards".format(
                                          item.get("code"))),
        )
        for item in (data.get("states") or [])
        if isinstance(item, dict) and item.get("code")
    ]
    obj.state_field_policies = {}
    for state, policy in (data.get("state_field_policies") or {}).items():
        if not isinstance(policy, dict):
            raise ValueError(
                "[S1] {0}: state_field_policies[{1!r}] 必须是映射".format(
                    obj.id, state))
        obj.state_field_policies[str(state)] = MetaStateFieldPolicy(
            readonly=list(policy.get("readonly") or []),
            required=list(policy.get("required") or []),
            hidden=list(policy.get("hidden") or []),
        )
    # [C5 2026-11-21] 对象级守卫声明（declarative_guard_interceptor 读取）。
    obj.guards = _parse_guard_items(data.get("guards"), obj.id, source_file)
    # [DTBO-09 M5 2026-12-25] 业务不变量守卫登记（只登记身份/元数据，执行不变）
    obj.validation_guards = parse_validation_guards(
        data.get("validation_guards"), obj.id, source_file)
    # [OMC-M0 2026-12-22] 对象级生命周期声明（legacy 对象只读/冻结/退场）
    _raw_lifecycle = data.get("lifecycle")
    obj.lifecycle = dict(_raw_lifecycle) if isinstance(_raw_lifecycle, dict) else {}
    obj.deprecated = bool(data.get("deprecated", False))
    if obj.deprecated and not obj.lifecycle.get("status"):
        obj.lifecycle["status"] = "legacy_readonly"
    # [SSOT-G1 2026-12-22] 通用元数据键：退场登记 / parity / 写手归属
    obj.legacy_registry = [
        dict(item) for item in (data.get("legacy_registry") or [])
        if isinstance(item, dict)
    ]
    obj.parity_registry = [
        dict(item) for item in (data.get("parity_registry") or [])
        if isinstance(item, dict)
    ]
    obj.write_owners = [
        dict(item) for item in (data.get("write_owners") or [])
        if isinstance(item, dict)
    ]
    # [T3 2026-11-19] 交付里程碑链 + 迁移表（delivery.yaml；lifecycle 消费）
    obj.milestones = [
        MetaMilestone(
            id=str(item.get("id", "")),
            stage=str(item.get("stage") or ""),
            label=str(item.get("label") or ""),
            reached_at_field=str(item.get("reached_at_field") or ""),
            evidence=list(item.get("evidence") or []),
        )
        for item in (data.get("milestones") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    obj.transitions = [
        MetaTransition(
            from_state=str(item.get("from", "")),
            to_state=str(item.get("to", "")),
            action=str(item.get("action") or ""),
        )
        for item in (data.get("transitions") or [])
        if isinstance(item, dict) and item.get("from") and item.get("to")
    ]
    _validate_state_declarations(obj, source_file, data)
    # [S7.1/S7.2 2026-11-06] 事实单据六件套 + 对象级字段策略声明。
    obj.document_profile = parse_document_profile(obj, data, source_file)
    # [R2b 2026-11-21] `field_policies` 支持两种形态（同一键按结构自动区分）：
    #   · 映射形态 = 旧语法（字段 → editable/visible/required[{when,value}]）；
    #   · 列表形态 = 统一语法（`fields` + `when{state,role}` + `effect`）。
    raw_field_policies = data.get("field_policies")
    if isinstance(raw_field_policies, list):
        from meta.core.field_policy_model import parse_inline_field_policies

        policy_field_ids = {f.id for f in obj.fields}
        if obj.aspects:
            aspect_index = _aspect_field_ids_by_name(_resolve_schema_dir(source_file))
            for aspect_name in obj.aspects:
                policy_field_ids |= aspect_index.get(str(aspect_name), set())
        legacy_fields: Dict[str, str] = {}
        for state, policy in obj.state_field_policies.items():
            for kind in ("hidden", "readonly", "required"):
                for field_id in getattr(policy, kind, []) or []:
                    legacy_fields.setdefault(
                        str(field_id), "state_field_policies.{0}.{1}".format(state, kind))
        obj.inline_field_policies = parse_inline_field_policies(
            raw_field_policies, obj.id, policy_field_ids, source_file,
            legacy_fields=legacy_fields)
        obj.field_policies = {}
    else:
        obj.field_policies = raw_field_policies or {}

    # [CAP-32 2026-12-01] `field_freezes`：状态×字段冻结声明（变更感知）。
    # 与 `field_policies`（可编辑性 / 存在感知）语义不同，单独挂载，不进入引擎。
    raw_field_freezes = data.get("field_freezes")
    if raw_field_freezes is not None:
        from meta.core.field_policy_model import parse_inline_field_policies

        freeze_field_ids = {f.id for f in obj.fields}
        if obj.aspects:
            aspect_index = _aspect_field_ids_by_name(_resolve_schema_dir(source_file))
            for aspect_name in obj.aspects:
                freeze_field_ids |= aspect_index.get(str(aspect_name), set())
        obj.field_freezes = parse_inline_field_policies(
            raw_field_freezes, obj.id, freeze_field_ids, source_file)

    # [R2b 2026-11-21] 旧 `state_field_policies` 的弃用告警：开关控制，默认关闭
    # （FIELD_POLICY_LEGACY_WARN，见 meta/core/feature_flags.py），避免逐对象刷屏。
    if obj.state_field_policies:
        from meta.core.feature_flags import is_enabled
        if is_enabled("FIELD_POLICY_LEGACY_WARN"):
            logger.warning(
                "[R2] %s: state_field_policies 已弃用，请迁移为 field_policies 列表语法"
                "（fields + when{state} + effect）%s",
                obj.id, " (文件: {0})".format(source_file) if source_file else "")

    # [R2 2026-11-20] 两套字段策略声明归一后的冲突校验：
    # 同一 fields + when 同时 hidden 与 required → 加载期报错（隐藏字段不可能必填）。
    from meta.core.field_policy_model import (
        normalize_field_policies,
        validate_normalized_policies,
    )
    validate_normalized_policies(
        normalize_field_policies(obj), obj.id, source_file)
    
    associations = obj.associations
    if associations:
        derived_parent = derive_parent_object(associations)
        if not obj.parent_object and derived_parent:
            obj.parent_object = derived_parent
        
        derived_fk = derive_foreign_key_field(associations)
        if derived_fk:
            if obj.hierarchy is None:
                obj.hierarchy = {}
            if not obj.hierarchy.get('foreign_key_field'):
                obj.hierarchy['foreign_key_field'] = derived_fk
        
        derived_hierarchy_fields = derive_hierarchy_fields(associations)
        if derived_hierarchy_fields['path_field']:
            if obj.hierarchy is None:
                obj.hierarchy = {}
            if not obj.hierarchy.get('path_field'):
                obj.hierarchy['path_field'] = derived_hierarchy_fields['path_field']
            if not obj.hierarchy.get('depth_field'):
                obj.hierarchy['depth_field'] = derived_hierarchy_fields['depth_field']

    # [P4-3 R3-4] 保存加载期声明快照，供 declaration_loader 的 registry 优先读取。
    obj.raw_declaration = data
    obj.source_file = source_file
    return obj


_yaml_cache = {}
_shared_mtimes = {}
_dir_registry_cache = {}
_dir_registry_ids = {}
#: 目录缓存反序列化结果的进程内副本：{(dir_path, decl_hash): [MetaObject]}
_dir_objects_memo: Dict[tuple, List['MetaObject']] = {}

#: 加载期规则声明校验错误缓存（M7-1）：file_path -> List[DeclarationError]。
#: 供 CI / 测试直接读取「哪些文件有声明问题」，业务运行期不消费。
_declaration_errors: Dict[str, List[Any]] = {}


def get_declaration_errors() -> Dict[str, List[Any]]:
    """返回加载期声明校验错误的副本（file_path -> errors）。

    [规则模型 M7-4 2026-11-12] 规则中心 health 页签只读消费；
    返回副本避免调用方修改内部缓存。
    """
    return {path: list(errors) for path, errors in _declaration_errors.items()}


def _allow_unknown_rule_type() -> bool:
    """未知 rule_type 是否允许降级为 validation（仅测试态开关）。"""
    return os.environ.get('RULE_LOAD_ALLOW_UNKNOWN', '0').strip() == '1'


def _declaration_strict() -> bool:
    """加载期声明校验是否严格模式（RULE_DECLARATION_STRICT=1 时抛错）。"""
    return os.environ.get('RULE_DECLARATION_STRICT', '0').strip() == '1'


def _validate_object_declarations(obj: MetaObject, source_file: str) -> None:
    """对单个已解析对象做加载期规则声明校验（M7-1 / FR-012）。

    strict（``RULE_DECLARATION_STRICT=1``）抛 :class:`RuleDeclarationError`；
    默认告警并缓存到 :data:`_declaration_errors`。
    """
    from meta.core.rule_declaration_validator import (
        RuleDeclarationError, validate_all)

    errors = validate_all(objects=[obj], doc_flow_rules=None)
    # registry 在目录全量加载后才注册，单文件阶段表名未知；
    # 跨对象审批表校验留给全量校验 / 测试，避免假告警。
    errors = [item for item in errors if item.code != 'APPROVAL_TABLE_UNKNOWN']
    if not errors:
        _declaration_errors.pop(source_file, None)
        return
    _declaration_errors[source_file] = list(errors)
    if _declaration_strict():
        raise RuleDeclarationError(errors)
    logger.warning(
        "[M7-1] %s: 规则声明校验发现 %d 处问题"
        "（RULE_DECLARATION_STRICT=1 可升级为错误）\n%s",
        source_file, len(errors),
        '\n'.join(str(item) for item in errors))


def _get_file_cache_key(file_path: str) -> Optional[str]:
    """获取文件缓存键（基于 file_path + mtime），如果文件不存在返回 None

    [FIX v3.18 2026-06-10] 修复 cache key 撞车 bug：
    原实现只返回 mtime，但 mtime 只到秒/毫秒精度。如果两个文件同时被修改
    (例如 git checkout, 批量导入)，mtime 完全相同，cache 会返回错对象，
    导致 `sub_domain.yaml` 加载为 `business_object` 等诡异 bug。
    现改为 (str(file_path) + mtime) 作为 key。
    """
    try:
        p = Path(file_path)
        if not p.exists():
            return None
        # 必须包含 path 才能避免撞 key
        return f"{p.resolve()}|{p.stat().st_mtime}"
    except Exception:
        return None


def _check_and_invalidate_shared_cache(shared_path: Path, aspects_path: Path):
    """检查 shared_properties/aspects 是否变更，若是则使全缓存失效"""
    for path in (shared_path, aspects_path):
        try:
            if path.exists():
                mtime = str(path.stat().st_mtime)
                if path.name in _shared_mtimes and _shared_mtimes[path.name] != mtime:
                    _yaml_cache.clear()
                    break
                _shared_mtimes[path.name] = mtime
        except Exception:
            pass


def _invalidate_yaml_cache():
    """使所有 YAML 缓存失效"""
    _yaml_cache.clear()
    _shared_mtimes.clear()


class DeprecatedSchemaSectionError(ValueError):
    """历史异常类型：顶层 validations: 段已于 2026-11-22 重新启用，保留仅为兼容引用。"""


def load_yaml_file(file_path: str, shared_props: Dict[str, List[Dict[str, Any]]] = None, aspects_defs: Dict[str, Dict] = None) -> Optional[MetaObject]:
    # 惰性导入：except 分支需要按名捕获，且避免模块导入期的循环依赖。
    from meta.core.rule_declaration_validator import RuleDeclarationError

    cache_key = _get_file_cache_key(file_path)
    if cache_key and cache_key in _yaml_cache:
        return _yaml_cache[cache_key]

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)

        if not data:
            return None

        # [DP-05/DP-06b 2026-11-22] 顶层 validations: 段重新启用（简单校验 DSL，
        # 由 record_validations.validate_record 消费，覆盖 bo_api / 批量 / 深插入）。
        # 与旧规则引擎的分工：表达式类复杂校验仍用 rules:（type: validation）。

        # [C1 2026-11-21] 声明面完整性闸门：顶层键 + document/states/seeds/
        # doc_effect/doc_flow/ui_view_config 的未知键一次列全。
        # 存量问题命中基线 → WARN；基线外新增在 METADATA_CONTRACT=enforce 时抛错。
        emit_issues(validate_declaration(data, source=file_path), source=file_path)
        emit_issues(validate_local_references(data, source=file_path), source=file_path)
        # [C5 2026-11-21] 守卫名 fail-closed：声明了未实现的守卫 → 加载期直接失败，
        # 不降级为 WARN（守卫缺失等于写保护整体消失）。
        guard_issues = validate_guard_references(data, source=file_path)
        if guard_issues:
            raise DeclarationError(guard_issues)

        if aspects_defs:
            data = _resolve_aspects(data, aspects_defs, shared_props=shared_props)
        elif shared_props:
            data = _resolve_includes(data, shared_props)

        # [identity-contract W1 2026-12-24] canonical 身份声明形状 fail-closed：
        # 布尔/标量/缺字段/virtual/tenant_id 一律阻断加载（含 includes/aspects 展开后）。
        identity_issues = validate_canonical_declaration(data, source=file_path)
        if identity_issues:
            raise IdentityDeclarationError(identity_issues)

        obj = parse_meta_object(data, source_file=file_path)

        obj = ensure_crud_actions(obj)

        # [规则模型 M7-1 2026-11-12] 加载期规则声明校验（FR-012）：
        # 默认告警 + 缓存；RULE_DECLARATION_STRICT=1 抛 RuleDeclarationError。
        _validate_object_declarations(obj, source_file=file_path)

        if cache_key:
            _yaml_cache[cache_key] = obj
        return obj
    except (DeprecatedSchemaSectionError, UnknownFieldTypeError,
            RuleDeclarationError, DeclarationError):
        raise
    except Exception as e:
        print("[YAML Loader] Error loading {0}: {1}".format(file_path, str(e)))
        return None


CRUD_ACTION_TEMPLATES = {
    "_create": {
        "name": "创建",
        "type": "crud",
        "method": "POST",
        "path": "/api/v1/{object_id}s",
        "description": "创建新记录"
    },
    "_read": {
        "name": "查询",
        "type": "crud",
        "method": "GET",
        "path": "/api/v1/{object_id}s/{{id}}",
        "description": "查询单个记录"
    },
    "_update": {
        "name": "更新",
        "type": "crud",
        "method": "PUT",
        "path": "/api/v1/{object_id}s/{{id}}",
        "description": "更新记录"
    },
    "_delete": {
        "name": "删除",
        "type": "crud",
        "method": "DELETE",
        "path": "/api/v1/{object_id}s/{{id}}",
        "description": "删除记录"
    },
    "_list": {
        "name": "列表查询",
        "type": "crud",
        "method": "GET",
        "path": "/api/v1/{object_id}s",
        "description": "查询记录列表"
    }
}


def ensure_crud_actions(obj: 'MetaObject') -> 'MetaObject':
    """
    确保元数据对象包含完整的CRUD基础actions
    
    如果对象缺少某些CRUD action，自动补充。
    这保证了每个持久化对象都有完整的CRUD能力。
    如果对象已经明确定义了某些actions（通过检查 import_export.auto_crud 配置），则不自动添加。
    """
    if not obj.persistent:
        return obj

    # [G7 2026-11-02] 平台机制对象：不自动补通用 CRUD actions（写入口归专属服务）。
    if getattr(obj, 'skip_generic_api', False):
        return obj

    # [P3 2026-11-10] 只读对象只补读动作，避免菜单/权限生成出写入口。
    read_only_api = getattr(obj, 'generic_api_mode', 'full') == 'read_only'
    
    # 检查是否禁用自动添加 CRUD actions
    if hasattr(obj, 'import_export') and obj.import_export:
        if hasattr(obj.import_export, 'auto_crud') and obj.import_export.auto_crud is False:
            _info(f"[YAML Loader] Auto-crud disabled for object '{obj.id}', skipping automatic action addition")
            return obj
    
    existing_ids = {action.id for action in obj.actions}
    
    crud_suffixes = ['_create', '_read', '_update', '_delete', '_list']
    bo_crud_ids = {f'{obj.id}{s}' for s in crud_suffixes}
    legacy_crud_ids = {'crud_create', 'crud_read', 'crud_update', 'crud_delete', 'crud_list'}
    
    has_any_crud = any(cid in existing_ids for cid in bo_crud_ids)
    has_legacy_crud = any(cid in existing_ids for cid in legacy_crud_ids)
    
    if has_any_crud:
        _info(f"[YAML Loader] Object '{obj.id}' already has {obj.id}_* CRUD actions defined, skipping automatic addition")
        return obj
    
    if has_legacy_crud:
        _info(f"[YAML Loader] Object '{obj.id}' uses legacy crud_* naming, keeping existing actions")
        return obj
    
    missing_actions = []
    
    for suffix, action_template in CRUD_ACTION_TEMPLATES.items():
        if read_only_api and suffix not in ('_read', '_list'):
            continue
        action_id = f'{obj.id}{suffix}'
        if action_id not in existing_ids:
            path = action_template["path"].format(object_id=obj.id)
            action_data = {
                "id": action_id,
                "name": f"{obj.name}{action_template['name']}",
                "type": action_template["type"],
                "method": action_template["method"],
                "path": path,
                "description": f"{obj.name}的{action_template['description']}"
            }
            new_action = parse_action(action_data)
            missing_actions.append(new_action)
            logger.debug(f"[YAML Loader] Auto-added missing action '{action_id}' for object '{obj.id}'")
    
    if missing_actions:
        obj.actions = obj.actions + missing_actions
    
    return obj


# [TEST-EFF P1-4] 目录级解析缓存
# load_yaml_directory 每个进程约 1s（实测 203 个对象 1.05s），pickle 命中路径
# 约 0.16s（含内容哈希 0.02s + 磁盘读 0.00s + loads 0.14s）。缓存键 =
# 目录下所有 *.yaml 内容哈希 + Python 版本 + 本文件/models.py mtime：
#   - YAML 内容变化（含新增/删除文件）→ 重建
#   - 解析逻辑（本文件）或数据模型（models.py）变化 → 重建
#   - 缓存损坏 / 跨解释器不兼容 → 异常降级为重建，不影响启动
# 缓存写 <dir>/.cache/（.gitignore 已忽略 .cache/），临时文件 + os.replace
# 原子替换，避免并发进程读到半成品。持久化结构变化时 _DIR_CACHE_VERSION +1。
# v2 (2026-11-13): UIDetailViewConfig 新增 rule_trace / amount_trace，
#   v1 pickle 反序列化出的旧实例缺这两个属性 ⇒ asdict 抛 AttributeError。
# v3 (2026-11-20): MetaObject 新增 field_sets（FieldSet v1）；旧进程写入的
#   v2 pickle 反序列化实例缺该属性 ⇒ 访问时 AttributeError。
# v4 (2026-12-20): UIDetailViewConfig 新增 warranty_hint（P2-16）；
#   v3 pickle 反序列化实例缺该属性。
# v5 (2026-12-24): 派生 value_help 依赖 reference_contract/location_domain 与
#   config/location_domain.yaml；这些依赖变更（如 value_help_base_filter）须使缓存失效。
_DIR_CACHE_VERSION = 6


def _dir_dependency_stamp() -> str:
    """解析逻辑 + 数据模型 + 派生配置的变更戳，用于缓存失效。"""
    def _mtime(path: Path) -> str:
        try:
            return str(path.stat().st_mtime)
        except Exception:
            return 'unknown'

    meta_dir = Path(__file__).parent.parent
    return "py{0}.{1}|loader={2}|models={3}|ui_models={4}|ref_contract={5}|loc_domain={6}|loc_cfg={7}".format(
        sys.version_info[0], sys.version_info[1],
        _mtime(Path(__file__)),
        _mtime(Path(__file__).parent / 'models.py'),
        _mtime(Path(__file__).parent / 'models_ui_config.py'),
        _mtime(Path(__file__).parent / 'reference_contract.py'),
        _mtime(Path(__file__).parent / 'location_domain.py'),
        _mtime(meta_dir / 'config' / 'location_domain.yaml'))


def _dir_declaration_hash(dir_path: Path) -> str:
    """目录声明的 sha256：覆盖全部 *.yaml 内容 + 依赖变更戳。"""
    hasher = hashlib.sha256()
    hasher.update(("v{0}|".format(_DIR_CACHE_VERSION)
                   + _dir_dependency_stamp()).encode('utf-8'))
    for yaml_file in sorted(dir_path.glob("*.yaml"), key=lambda p: p.name):
        hasher.update(b"\0" + yaml_file.name.encode('utf-8') + b"\0")
        hasher.update(yaml_file.read_bytes())
    return hasher.hexdigest()


def _dir_cache_path(dir_path: Path) -> Path:
    return dir_path / ".cache" / "objects_v{0}.pkl".format(_DIR_CACHE_VERSION)


def _read_dir_cache(dir_path: Path, decl_hash: str) -> Optional[List[MetaObject]]:
    # [TEST-EFF 2026-12-11] 进程内复用：pickle 约 11MB / 450 对象，反序列化实测
    # 0.45-0.55s；而测试的每个用例都会 registry.reload() 一次（声明哈希不变）。
    # 同目录同声明哈希时复用上次反序列化结果（list 浅拷贝，注册表替换容器时
    # 不影响本缓存）。yaml 内容/解析逻辑变化 -> 哈希变 -> 重新读盘。
    memo_key = (str(dir_path), decl_hash)
    memo_hit = _dir_objects_memo.get(memo_key)
    if memo_hit is not None:
        return list(memo_hit)
    try:
        with _dir_cache_path(dir_path).open('rb') as f:
            payload = pickle.load(f)
        if (isinstance(payload, dict)
                and payload.get('version') == _DIR_CACHE_VERSION
                and payload.get('declaration_hash') == decl_hash
                and isinstance(payload.get('objects'), list)):
            _dir_objects_memo[memo_key] = payload['objects']
            return list(payload['objects'])
    except Exception:
        return None
    return None


def _write_dir_cache(dir_path: Path, decl_hash: str,
                     objects: List[MetaObject]) -> None:
    try:
        cache_path = _dir_cache_path(dir_path)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.with_name(
            cache_path.name + ".{0}.tmp".format(os.getpid()))
        with tmp_path.open('wb') as f:
            pickle.dump({'version': _DIR_CACHE_VERSION,
                         'declaration_hash': decl_hash,
                         'objects': objects}, f,
                        protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(str(tmp_path), str(cache_path))
    except Exception as exc:
        _info("[YAML Loader] Directory cache write skipped: {0}".format(exc))


def load_yaml_directory(dir_path: str) -> List[MetaObject]:
    objects = []
    dir_path = Path(dir_path)
    
    if not dir_path.exists():
        print("[YAML Loader] Directory not found: {0}".format(dir_path))
        return objects
    
    shared_path = dir_path / "shared_properties.yaml"
    aspects_path = dir_path / "aspects.yaml"

    # [TEST-EFF P1-4] 目录级缓存命中：跳过 200+ 文件解析
    decl_hash = None
    try:
        decl_hash = _dir_declaration_hash(dir_path)
    except Exception:
        decl_hash = None
    if decl_hash:
        cached = _read_dir_cache(dir_path, decl_hash)
        if cached is not None:
            # 保持与全量解析一致的全局副作用（共享文件失效检查 + _TYPE_SPECS）
            _check_and_invalidate_shared_cache(shared_path, aspects_path)
            load_type_specs(str(dir_path))
            # [C2 2026-11-21 / TP-08] 缓存命中也要刷新 doc_flow 池声明
            from meta.core.doc_flow_registry import refresh as _refresh_doc_flow
            _refresh_doc_flow(cached)
            _info("[YAML Loader] Loaded {0} objects from directory cache".format(
                len(cached)))
            return cached

    _check_and_invalidate_shared_cache(shared_path, aspects_path)
    
    shared_props = parse_shared_properties(str(dir_path))
    aspects_defs = parse_aspects_yaml(str(dir_path))
    load_type_specs(str(dir_path))
    
    # [2026-10-07] 仅注册"对象定义"文件。schemas/ 目录混放三类 yaml：
    #   ① 对象定义（顶层有 id:）—— 注册为 MetaObject
    #   ② 配置字典 / 共享属性（顶层无 id:，内容以业务键为顶层）—— 由各自的消费方
    #      单独读取（materialization_registry / permission_dimension_api 等），不是对象
    #   ③ `_` 前缀的内部文件（模板 / 共享片段）—— 约定为"非对象定义"
    # ②③ 若也走 parse_meta_object，会拿到 id='' 的对象；而 register() 以 id 为键，
    # 多个这类文件互相覆盖，最终在 registry 里留下一个匿名幽灵对象（table_name /
    # fields / name 皆空）。多数遍历点自然跳过，但 get_hierarchy_depth() 返回 0，
    # hierarchy_utils.resolve_object_id_by_depth(0) 存在把幽灵对象当层级对象返回的隐患。
    # 早期靠硬编码文件名黑名单规避，漏进来的会静默注册（role_effective_intents.yaml
    # 无 id；_template.yaml 有 id 但按约定是模板），故改为按语义判据而非文件名清单。
    for yaml_file in dir_path.glob("*.yaml"):
        if yaml_file.name.startswith("_"):
            _info("[YAML Loader] Skipped ('_' prefix, not an object definition): {0}".format(yaml_file.name))
            continue
        obj = load_yaml_file(str(yaml_file), shared_props=shared_props, aspects_defs=aspects_defs if aspects_defs else None)
        if obj is None:
            continue
        if not obj.id:
            _info("[YAML Loader] Skipped (no top-level 'id', not an object definition): {0}".format(yaml_file.name))
            continue
        objects.append(obj)
        _info("[YAML Loader] Loaded: {0} from {1}".format(obj.id, yaml_file.name))

    # [M4] 行级策略的跨对象校验（child_object / parent_field / 清单字段）
    validate_line_policies(objects)
    # [S7.1] 单据六件套的跨对象校验（line_object / line_parent_field / line_sequence_field）
    validate_document_profiles(objects)
    # [C1 2026-11-21] 声明引用完整性：规则表达式里的对象字面量必须已加载。
    emit_issues(validate_cross(objects))

    # [C2 2026-11-21 / TP-08] 汇总 BO doc_flow.pools 声明 → 运行期池注册表。
    # 增量刷新（只覆盖本次目录声明的对象），平台 schemas 与 apps 分目录加载
    # 时互不抹除。
    from meta.core.doc_flow_registry import refresh as _refresh_doc_flow
    _refresh_doc_flow(objects)

    if decl_hash:
        _write_dir_cache(dir_path, decl_hash, objects)
        _dir_objects_memo[(str(dir_path), decl_hash)] = objects

    return objects


def register_from_yaml(file_path: str, shared_props: Dict[str, List[Dict[str, Any]]] = None) -> bool:
    obj = load_yaml_file(file_path, shared_props=shared_props)
    if obj:
        registry.register(obj)
        return True
    return False


def register_metric_definitions(objects: List[MetaObject]) -> int:
    """把对象 ``metrics:`` 声明灌入 ``DEFAULT_METRIC_REGISTRY``（M6a-3）。

    按 object_type 整体替换，因此目录重复加载 / reload 幂等；
    返回本次灌入的度量条数。
    """
    groups: Dict[str, List[Any]] = {}
    for obj in objects:
        for definition in (getattr(obj, "metrics", None) or []):
            groups.setdefault(definition.object_type, []).append(definition)
    if not groups:
        return 0

    from meta.core.rule_metrics import DEFAULT_METRIC_REGISTRY

    for object_type, definitions in groups.items():
        DEFAULT_METRIC_REGISTRY.replace_scope(object_type, definitions)
    return sum(len(items) for items in groups.values())


def register_from_directory(dir_path: str, target: Dict = None) -> int:
    """
    从目录加载并注册所有 YAML 元模型
    
    Args:
        dir_path: 目录路径
        target: 目标字典，如果提供则写入到该字典而非全局注册表
        
    Returns:
        注册成功的数量
        
    Note:
        使用目录级别缓存避免重复加载。对于全局注册（target=None），
        同一目录只会在首次调用时实际加载，后续调用直接返回缓存结果。
        对于传入 target 的情况，不使用缓存（允许独立加载到不同字典）。
    """
    from meta.core.models import MetaRegistry
    canonical_dir = str(Path(dir_path).resolve())
    
    # 检查是否强制重新加载
    if target is None and canonical_dir in _dir_registry_cache and not MetaRegistry.__force_reload__:
        cached_ids = _dir_registry_ids.get(canonical_dir)
        # 缓存只在注册表仍保有本目录对象时可信: registry.reload() 会用单个目录
        # 重建 _objects, 其他目录(如 apps/)的对象被丢弃, 此时必须重新注册。
        if registry._objects and cached_ids and cached_ids.issubset(registry._objects.keys()):
            cached_count = _dir_registry_cache[canonical_dir]
            _info("[YAML Loader] Using cached registration for directory: {0} ({1} objects)".format(
                canonical_dir, cached_count))
            return cached_count
    
    count = 0
    objects = load_yaml_directory(dir_path)
    
    if target is not None:
        for obj in objects:
            target[obj.id] = obj
            count += 1
    else:
        for obj in objects:
            registry.register(obj)
            count += 1
        _dir_registry_cache[canonical_dir] = count
        _dir_registry_ids[canonical_dir] = {obj.id for obj in objects}

    # [Rule Model M6a-3 2026-11-10] metrics: 段 → DEFAULT_METRIC_REGISTRY
    register_metric_definitions(objects)

    return count


def get_meta_object(object_id: str) -> Optional['MetaObject']:
    """获取元数据对象
    
    便捷函数，用于测试和快速访问元数据
    """
    return registry.get(object_id)


def get_yaml_schema_dir() -> str:
    current_dir = Path(__file__).parent.parent
    return str(current_dir / "schemas")


# [FIX 2026-07-22] 层级值帮助 picker: 读 hierarchies.yaml 的 biz_hierarchy
_BIZ_HIERARCHY_CACHE = None


def get_biz_hierarchy() -> Optional[Dict[str, Any]]:
    """读 hierarchies.yaml 的 biz_hierarchy 定义

    Returns: {"id": "biz_hierarchy", "levels": [{object, foreign_key_field, ...}, ...], ...}
    """
    global _BIZ_HIERARCHY_CACHE
    if _BIZ_HIERARCHY_CACHE is not None:
        return _BIZ_HIERARCHY_CACHE

    schema_dir = get_yaml_schema_dir()
    hierarchies_path = Path(schema_dir) / "hierarchies.yaml"
    if not hierarchies_path.exists():
        return None

    try:
        with open(hierarchies_path, 'r', encoding='utf-8') as f:
            doc = yaml.safe_load(f) or {}
        for h in doc.get('hierarchies', []) or []:
            if h.get('id') == 'biz_hierarchy':
                _BIZ_HIERARCHY_CACHE = h
                return h
    except Exception:
        return None

    return None


def _infer_value_help_from_field(data: Dict[str, Any], ui_annotation) -> Optional["ValueHelpConfig"]:
    if not ui_annotation:
        return None
    widget = getattr(ui_annotation, 'widget', '') or ''
    relation = getattr(ui_annotation, 'relation', '') or ''
    if widget not in ('select', 'lookup', 'select_with_search', 'association_selector'):
        return None
    from meta.core.models import (
        ValueHelpConfig, ValueHelpSource, ValueHelpBehavior, ValueHelpPresentation,
    )
    field_type = (data.get('type') or '').lower()
    is_fk_field = field_type in ('integer', 'int', 'long') and relation
    if relation and is_fk_field:
        return ValueHelpConfig(
            source=ValueHelpSource(type="bo", target_bo=relation, apply_target_permissions=True),
            behavior=ValueHelpBehavior(binding_strength="strict", validation=True),
            presentation=ValueHelpPresentation(result_type="dropdown"),
        )
    if relation and widget in ('select', 'select_with_search'):
        return ValueHelpConfig(
            source=ValueHelpSource(type="enum", enum_type_id=relation),
            behavior=ValueHelpBehavior(binding_strength="strict", validation=True),
            presentation=ValueHelpPresentation(result_type="dropdown"),
        )
    if relation and widget in ('lookup', 'association_selector'):
        return ValueHelpConfig(
            source=ValueHelpSource(type="bo", target_bo=relation, apply_target_permissions=True),
            behavior=ValueHelpBehavior(binding_strength="strict", validation=True),
            presentation=ValueHelpPresentation(result_type="dialog"),
        )

    enum_type_id = (data.get('ui', {}) or {}).get('enum_type', '')
    options_source = (data.get('ui', {}) or {}).get('options_source', '')
    if enum_type_id and options_source == 'enum':
        return ValueHelpConfig(
            source=ValueHelpSource(type="enum", enum_type_id=enum_type_id, sort_by="sort_order"),
            behavior=ValueHelpBehavior(binding_strength="strict", validation=True),
            presentation=ValueHelpPresentation(result_type="dropdown"),
        )
    if enum_type_id and widget in ('select', 'select_with_search'):
        return ValueHelpConfig(
            source=ValueHelpSource(type="enum", enum_type_id=enum_type_id, sort_by="sort_order"),
            behavior=ValueHelpBehavior(binding_strength="strict", validation=True),
            presentation=ValueHelpPresentation(result_type="dropdown"),
        )

    return None


if __name__ == "__main__":
    schema_dir = get_yaml_schema_dir()
    print("=== YAML 元模型加载 ===")
    print("Schema 目录: {0}".format(schema_dir))
    print()
    
    count = register_from_directory(schema_dir)
    print("\n已注册 {0} 个元模型".format(count))
    
    print("\n=== 元模型列表 ===")
    for obj_id in registry.list_objects():
        obj = registry.get(obj_id)
        print("  - {0}: {1} (层级: {2})".format(
            obj_id, obj.name, obj.semantics.hierarchy_level
        ))

load_meta_object = get_meta_object
load_user_yaml = lambda: get_meta_object('user')
load_role_yaml = lambda: get_meta_object('role')
