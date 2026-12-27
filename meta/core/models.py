from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Set, ClassVar
import re
import threading

_M_LIST = list

# [T1] 权限后缀同义归一：list/query/view 复用 read
# （list/query 与 permission_gate.ACTION_PERMISSION_SUFFIX 同口径）
_PERMISSION_SUFFIX_ALIASES = {'list': 'read', 'query': 'read', 'view': 'read'}

from meta.core.action_constants import (
    CRUD_CREATE, CRUD_UPDATE, CRUD_DELETE,
    ASSOCIATE, DISSOCIATE,
)
from meta.core.models_enums import (
    FieldType, ObjectType, FieldStorage, FieldSource,
    RelationType, ActionType, InstanceScope, ValidationSeverity, QueryOperator, AggregateType,
    RuleType, RuleScope, RuleTrigger, DataCategory, AnnotationCategory, AttachmentCategory, ArchObjectType,
    DimensionKey, BusinessRelationType, RelationCategory, Direction,
    HierarchyScopeType,
    BusinessObjectCategory, BoSubCategory, EnumBindingStrength, DimensionReferenceType,
    DataPermissionDimensionType, DerivationType, DerivationStrategy,
    IndexType, IndexPriority, IndexSource,
)
from meta.core.models_annotations import (
    EnumReference, DimensionReference, FieldDependency, IndexHint,
    SemanticAnnotation, RenderHints, UIAnnotation, PermissionAnnotation, I18nKey,
)
from meta.core.models_value_help import (
    ValueHelpConfig, ValueHelpParameterBinding, ValueHelpOutMapping,
    CascadeSelectConfig, ValueHelpSource, ValueHelpBehavior,
    ValueHelpDisplayColumn, ValueHelpPresentation,
)
from meta.core.models_ui_config import (
    UIListViewColumn, UIListViewConfig, UIListViewsConfig,
    UIBoardViewConfig, UICalendarViewConfig, UIDetailFacet, UIDetailTab,
    UIDetailViewConfig, UIFormColumn, UIFormSection, UIFormViewConfig,
    UITabConfig,
    UIFilterDefinition, UIFilterViewConfig, ChangeEventConfig,
    WebhookConfig, ChangeNotificationConfig, UIViewConfig,
    UIReportConfig, UIReportFilterConfig, UIReportKpiConfig,
    UIReportChartConfig, UIReportTableConfig, UIReportDrilldownConfig,
)
# [规则模型 M7-2 2026-11-12] 排序口径与规则集排序共用同一常量，避免两处漂移。
from meta.core.rule_hit_policy import ORDER_BY


@dataclass
class ActionParameter:
    """操作参数定义"""
    id: str
    name: str
    type: str = "string"
    required: bool = True
    description: str = ""
    default: Any = None
    enum_values: List[str] = field(default_factory=list)
    i18n_key: str = ""


@dataclass
class ViewSource:
    """视图数据源"""
    object: str = ""                     # 对象ID
    alias: str = ""                      # 别名


@dataclass
class ViewJoin:
    """视图关联配置"""
    type: str = "left"                   # left / right / inner / full
    source: str = ""                     # 源别名
    target: str = ""                     # 目标别名
    condition: str = ""                  # 关联条件


@dataclass
class ViewAggregate:
    """视图聚合配置"""
    field: str = ""                      # 字段
    function: str = ""                   # SUM / COUNT / AVG / MAX / MIN
    alias: str = ""                      # 别名


@dataclass
class ViewFilter:
    """视图过滤配置"""
    field: str = ""
    operator: str = "eq"
    value: Any = None


@dataclass
class ViewConfig:
    """视图配置（统一聚合和关联能力）"""
    sources: List[ViewSource] = field(default_factory=list)
    joins: List[ViewJoin] = field(default_factory=list)
    group_by: List[str] = field(default_factory=list)
    aggregates: List[ViewAggregate] = field(default_factory=list)
    having: str = ""
    filters: List[ViewFilter] = field(default_factory=list)
    order_by: List[str] = field(default_factory=list)
    sql_definition: str = ""
    cache_enabled: bool = False
    cache_ttl: int = 3600


@dataclass
class VirtualConfig:
    """虚拟对象配置"""
    usage: str = "general"               # general / dto / form / calculation
    source_type: str = "memory"          # memory / api / frontend
    lifecycle: str = "transient"         # transient / session / request
    serializable: bool = True
    api_config: Optional[Dict] = None


@dataclass
class MetricReference:
    """指标引用"""
    object_id: str = ""                  # 对象ID
    field_id: str = ""                   # 字段ID
    function_id: str = ""                # 函数ID（二选一）
    filter: str = ""                     # 过滤条件


@dataclass
class MetaFunction:
    """
    计算函数（借鉴 Palantir Function）
    
    特点：
    - 无副作用，纯计算
    - 可以跨对象引用
    - 结果可被规则引用
    - 不持久化，按需计算
    """
    id: str
    name: str
    expression: str                       # 计算表达式
    return_type: FieldType = FieldType.FLOAT
    parameters: List[Dict] = field(default_factory=list)  # 参数列表
    references: List[str] = field(default_factory=list)   # 引用的对象.字段
    description: str = ""
    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)


@dataclass
class MetaRule:
    """
    规则基类
    
    所有规则的基础定义，支持：
    - 多种规则类型（校验、约束、计算、状态转换等）
    - 多种作用域（字段级、跨字段、对象级等）
    - 多种触发时机（创建前、更新后等）
    """
    id: str
    name: str
    rule_type: RuleType = RuleType.VALIDATION
    scope: RuleScope = RuleScope.FIELD
    triggers: List[RuleTrigger] = field(default_factory=list)
    condition: str = ""              # 触发条件表达式
    action: str = ""                 # 执行动作/规则表达式
    # [规则模型 M1 2026-11-10] 处置动作：命中后做什么，取值受
    # rule_action_matrix 的 rule_type × action 矩阵约束。
    # 与 action（表达式）语义不同，不得互换。
    disposition: str = ""
    # [规则模型 M5 2026-11-10] 命中策略：first / all / unique（空值按 first）。
    # unique 仅参与加载期静态重叠检查，不进入运行期（FR-006）。
    # [R5 2026-11-21] 运行期消费：RuleEngine 单对象规则循环里显式声明
    # ``first`` 时，该规则失败后不再求值后续规则；未声明（默认 all）= 现状。
    hit_policy: str = ""
    # [R5 2026-11-21] 试运行声明：true = 照常求值但永不阻断，命中的违规信息
    # 进 RuleExecutionReport.data['dry_run_violations']。原样保留 YAML 值
    # （非布尔值由 rule_declaration_validator 在加载期报 RULE_DRY_RUN_INVALID，
    # 运行期按「严格等于 True」判定，不做 bool() 猜测转换）。
    dry_run: Any = False
    # [规则模型 M6b 2026-11-10] 判定聚合方式：any / all（空值按 all）。
    # 当前由 constraint 规则的多 key 判定使用；合法性由
    # rule_declaration_validator.validate_combine_modes 在加载期校验。
    combine_mode: str = ""
    # [规则模型 M5 2026-11-10] 治理字段（时效档，FR-007）：可声明、可展示，
    # 存量规则未声明时留空，不做臆造默认值。
    version: str = ""
    effective_from: str = ""
    # [规则模型 M7-2 2026-11-12] 治理字段补全（FR-006 / FR-007）：
    # order_by 仅作治理口径声明（规则中心展示「该规则集的排序口径」），
    # 不改变运行期排序（approval 走全局 order_by_sql()，DEFAULT 域走
    # (priority, id) 升序）。
    order_by: List[str] = field(default_factory=lambda: list(ORDER_BY))
    effective_to: str = ""
    # 只读派生：bo_yaml_key(bo_id, id)，由 yaml_loader.parse_rule 注入。
    rule_key: str = ""
    priority: int = 100              # 优先级，数字越小越先执行
    enabled: bool = True             # 是否启用
    message: str = ""                # 错误/提示信息
    error_code: str = ""             # 错误代码
    description: str = ""            # 规则描述
    target_fields: List[str] = field(default_factory=list)  # 目标字段
    depends_on: List[str] = field(default_factory=list)     # 依赖的其他规则
    # [notification M8-1 2026-11-16] 逻辑归属标签（如 notification / validation）；
    # 由 BO YAML 的 source_tags 解析，仅用于场景筛选，不冒充载体（carrier）。
    source_tags: List[str] = field(default_factory=list)
    
    # 新增：指标引用
    metric_refs: List[MetricReference] = field(default_factory=list)
    
    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)
    custom: Dict[str, Any] = field(default_factory=dict)    # 自定义扩展


@dataclass
class MetaValidation(MetaRule):
    """
    校验规则
    
    用于数据校验，继承自 MetaRule。
    默认 rule_type = VALIDATION
    """
    rule_type: RuleType = field(default=RuleType.VALIDATION)
    severity: ValidationSeverity = ValidationSeverity.ERROR
    validation_mode: str = "strict"  # strict / warning / info
    
    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_SAVE]


@dataclass
class MetaConstraint(MetaRule):
    """
    约束规则
    
    用于数据完整性约束，如唯一性、引用完整性等。
    """
    rule_type: RuleType = field(default=RuleType.CONSTRAINT)
    constraint_type: str = "check"   # unique / foreign_key / check / exclusion
    deferrable: bool = False         # 是否可延迟
    # [规则模型 M6b 2026-11-10] 多 key 判定声明（容差规则等）：
    # 每项 {parameter, metric, severity?, disposition?}，parameter 引用
    # control_parameter_defs.code，metric 引用 BO metrics 段的度量 code。
    # 空列表 = 该约束不使用多键判定（兼容既有 unique / foreign_key）。
    keys: List[Dict[str, Any]] = field(default_factory=list)
    # [规则模型 M6b] disposition=hold 时必须声明的释放动作。
    release_action: str = ""

    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_SAVE]


@dataclass
class MetaComputation(MetaRule):
    """
    计算规则
    
    用于字段值的自动计算，如折扣计算、总价计算等。
    """
    rule_type: RuleType = field(default=RuleType.COMPUTATION)
    formula: str = ""                # 计算公式
    source_fields: List[str] = field(default_factory=list)  # 源字段
    target_field: str = ""           # 目标字段
    compute_on_change: bool = True   # 源字段变更时重新计算
    
    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_SAVE, RuleTrigger.ON_CHANGE]


@dataclass
class MetaDefaultRule(MetaRule):
    """
    属性确定规则（默认值规则）

    [规则模型 T-06 2026-10-03] 新建/保存业务对象时，按录入因子（订单类型/行类型/
    客户/物料等）自动确定其它属性的取值。

    与 MetaComputation 的语义差异：
    - COMPUTATION：全局排序 + **全部执行**（后写覆盖先写），无「首个命中」
    - DEFAULT    ：分组（按 target_field）+ **首个命中即停**（first-match wins），
                   同 priority 以 rule.id 字典序 tie-break

    与 MetaField.default 的差异：
    - MetaField.default：静态默认值，无条件
    - MetaDefaultRule  ：条件化默认值，可跨对象取数

    五要素映射（对标 Oracle EBS Defaulting Rules / Fusion Pretransformation）：
    - 触发 When   → triggers（默认 BEFORE_SAVE）
    - 因子 Factor → condition 中引用的字段
    - 条件 If     → condition（SafeExpressionEvaluator 语法，空即无条件命中）
    - 动作 Then   → target_fields（继承）+ source_type/source_value
    - 次序·覆盖   → priority（数字小先）+ apply_mode
    """
    rule_type: RuleType = field(default=RuleType.DEFAULT)

    # 取值来源（对标 EBS Source 四类；pseudo 为 DTBO-17 D2 增补）
    source_type: str = "constant"    # constant / field / cross_object / expression / pseudo
    source_value: str = ""           # 常量字面量 / 同对象字段id / 跨对象表达式 / 表达式 / $伪变量

    # 覆盖语义（C3）：目标字段为空才填 vs 无条件覆盖
    apply_mode: str = "fill_if_empty"   # fill_if_empty / override

    # 来源开关（对标 EBS System vs User Changes）
    apply_on: str = "both"              # user_input / system / both

    # 再判定语义（C10）：因子变更重判且解析不出新值时
    recompute: str = "keep"             # keep（保留旧值，对标 EBS 默认）/ clear（清空）

    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_SAVE]

    @property
    def target_field(self) -> str:
        """目标字段（取 target_fields 首个，便于与 COMPUTATION 的 target_field 对齐）"""
        return self.target_fields[0] if self.target_fields else ""


@dataclass
class MetaAnchorPolicy(MetaRule):
    """锚点策略规则（spec-rule-model-business-consolidation §4.3 / R3a）。

    声明「同一行允许命中哪一类锚点字段」，承载发票/退货/ISO 三处同构的
    锚点互斥判定。只做单对象字段判定，不做跨单据聚合（那是 ``doc_flow`` 职责）。

    - ``required_field``   应用时必须非空的锚点字段；
    - ``forbidden_fields`` 应用时不得非空的锚点字段；
    - ``required_when``    适用范围表达式（空 = 始终适用）；引用头字段时写
      ``header.<field>``，头数据由调用方放入 ``context.data['header']``；
    - ``resolution``       single（必须锚定 required_field）/ any_of（候选锚点任选其一）；
    - ``max_anchors``      同时非空的锚点字段上限（默认 1）。
    """
    rule_type: RuleType = field(default=RuleType.ANCHOR_POLICY)
    severity: ValidationSeverity = ValidationSeverity.ERROR
    header_context: str = ""
    required_field: str = ""
    required_when: str = ""
    forbidden_fields: List[str] = field(default_factory=list)
    resolution: str = "single"
    max_anchors: int = 1

    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_SAVE]

    @property
    def anchor_fields(self) -> List[str]:
        """参与互斥计数的锚点字段（required_field + forbidden_fields，去重保序）。"""
        names: List[str] = []
        for name in [self.required_field] + list(self.forbidden_fields or []):
            text = str(name or "").strip()
            if text and text not in names:
                names.append(text)
        return names


@dataclass
class MetaQuantityLimit(MetaRule):
    """数量上限规则（spec-rule-model-business-consolidation §4.3 / R3c）。

    声明「本次数量 + 已占用量不得超过上限（含容差）」，承载收货/退货/计划承诺量
    等重复的数量判定。已占用量走单据流边聚合（``rule_atoms.edge_consumed``），
    不在此重写 SQL。

    - ``quantity_field``     本次增量数量字段（YAML ``measure.increment``）；
    - ``cap_field``          上限字段（YAML ``measure.cap``）；
    - ``limit``              字面量上限（与 ``limit_parameter`` / ``cap_field`` 三选一）；
    - ``limit_parameter``    上限参数（``control_parameter_defs.code``）；
    - ``source_bo``/``pool`` 已占用量的来源对象与消耗池（可选，声明即须成对）；
    - ``key_field``          在 ``source_bo`` 上定位行的字段（默认 id）；
    - ``tolerance_parameter``容差参数，缺省沿用收货容差键。
    """
    rule_type: RuleType = field(default=RuleType.QUANTITY_LIMIT)
    severity: ValidationSeverity = ValidationSeverity.ERROR
    quantity_field: str = ""
    cap_field: str = ""
    limit: Any = None
    limit_parameter: str = ""
    source_bo: str = ""
    pool: str = ""
    key_field: str = "id"
    tolerance_parameter: str = ""

    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_SAVE]


@dataclass
class StateTransitionSideEffect:
    """状态转换副作用"""
    type: str = ""
    target: str = ""
    value: Any = None
    handler: str = ""


@dataclass
class StateTransitionUIHints:
    """状态转换 UI 提示"""
    hidden: bool = False
    label: str = ""
    icon: str = ""
    confirm_message: str = ""
    highlight: bool = False
    #: 迁移前需要用户补录的字段（如红冲原因）；每项为
    #: {field, label, type, required, placeholder}
    input_fields: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class MetaStateTransition(MetaRule):
    """
    状态转换规则

    用于定义状态机的状态转换规则。
    """
    rule_type: RuleType = field(default=RuleType.STATE_TRANSITION)
    # [S7 收敛 2026-10-29] 核心模型不得内置业务域字面量。state_field 必须由
    # YAML / 调用方显式声明；空值在构造期即报错，避免"默认 status"这条隐式真相。
    state_field: str = ""
    from_states: List[str] = field(default_factory=list)
    to_state: str = ""
    # [Spec 22 FR-002 2026-09-13] 引用 _standard_actions.yaml 的 action_id（权限码）
    # 非空 = 该 transition 与对应 action 共享 label/icon，并通过
    #       ActionPermissionInterceptor 校验当前用户是否持有该 action_ref 权限
    # 空字符串 = 自定义 transition，向后兼容旧 yaml
    action_ref: str = ""
    allowed_roles: List[str] = field(default_factory=list)
    validation_expression: str = ""
    validation_message: str = ""
    side_effects: List[StateTransitionSideEffect] = field(default_factory=list)
    ui_hints: Optional[StateTransitionUIHints] = None
    # 转换前置条件（引擎按名字分派，业务判据由 YAML 声明）。
    # 当前唯一取值：reference_restrict —— 走 deletion_policy.restrict_on 的引用检查。
    preconditions: List[str] = field(default_factory=list)
    # [R1 2026-11-21] 迁移守卫名（有序；空 = 无守卫）。YAML 只声明「这条边
    # 跑哪些守卫、按什么顺序」，实现与存在性校验在消费方（如任务状态机）。
    guards: List[str] = field(default_factory=list)
    
    def __post_init__(self):
        if not self.state_field:
            raise ValueError(
                f"MetaStateTransition '{self.id}' 缺少 state_field："
                "状态字段必须显式声明（核心模型不再默认 'status'）"
            )
        if not self.triggers:
            self.triggers = [RuleTrigger.BEFORE_UPDATE]


@dataclass
class MetaTrigger(MetaRule):
    """
    触发规则
    
    用于定义事件驱动的规则，如发送通知、调用外部服务等。
    """
    rule_type: RuleType = field(default=RuleType.TRIGGER)
    event_type: str = ""             # 事件类型
    handler: str = ""                # 处理器（函数名或服务名）
    async_exec: bool = True          # 是否异步执行
    retry_count: int = 3             # 重试次数
    retry_delay: int = 1000          # 重试延迟（毫秒）
    # [notification M8-1 2026-11-16] 通知路由规则字段（spec-rule-model §13.4）：
    # 仅 source_tags 含 notification 的 trigger 规则使用，其余规则保持默认值。
    event_name: str = ""             # 订阅的已登记事件名（event_names.ALL_EVENTS）
    channels: List[str] = field(default_factory=list)          # 投递渠道（多渠道并行）
    recipients: List[Dict[str, Any]] = field(default_factory=list)  # [{kind, ref}]
    notification_template: str = ""  # YAML key: template
    dedupe: str = ""                 # per_event / per_recipient（空按 per_recipient）
    augment_subscribers: bool = False  # TBD-15：默认不叠加自订阅者
    
    def __post_init__(self):
        if not self.triggers:
            self.triggers = [RuleTrigger.AFTER_SAVE]


@dataclass
class DerivationAggregate:
    """聚合定义"""
    target_field: str                 # 目标字段名
    function: str                     # 聚合函数: SUM, COUNT, AVG, MAX, MIN
    source_field: str = ""            # 源字段（COUNT可为空）
    condition: str = ""               # 聚合条件


@dataclass
class DerivationMapping:
    """字段映射定义"""
    source_field: str                 # 源字段
    target_field: str                 # 目标字段
    transform: str = ""               # 转换表达式（可选）
    default: Any = None               # 默认值


@dataclass
class MetaDerivation(MetaRule):
    """
    派生规则
    
    用于跨对象的数据派生，支持聚合、转换、过滤等多种派生类型。
    
    设计原则：
    - 规则只声明"派生逻辑"，不定义字段结构
    - 字段定义（类型、是否持久化等）在 MetaObject.fields 中
    - 规则中的 source_fields/target_field 只是引用字段ID
    
    与计算规则的区别：
    - 计算规则：对象内字段到字段的同步计算
    - 派生规则：跨对象的数据派生，可能涉及聚合、延迟执行等
    
    示例：
    1. 聚合派生：订单列表 -> 销售统计（按日期聚合）
    2. 转换派生：源系统数据 -> 目标系统格式
    3. 过滤派生：全量数据 -> 特定条件子集
    """
    rule_type: RuleType = field(default=RuleType.DERIVATION)
    
    derivation_type: DerivationType = DerivationType.AGGREGATION
    strategy: DerivationStrategy = DerivationStrategy.IMMEDIATE
    
    source_object: str = ""           # 源对象ID（引用 MetaObject.id）
    target_object: str = ""           # 目标对象ID（引用 MetaObject.id，可以是自己）
    
    source_fields: List[str] = field(default_factory=list)  # 源字段ID列表（引用源对象的字段）
    
    field_mappings: List[DerivationMapping] = field(default_factory=list)  # 字段映射
    aggregates: List[DerivationAggregate] = field(default_factory=list)    # 聚合定义
    
    group_by: List[str] = field(default_factory=list)    # 分组字段
    having: str = ""                                      # 分组过滤条件
    filter: str = ""                                      # 过滤条件
    order_by: List[str] = field(default_factory=list)    # 排序字段
    
    schedule_cron: str = ""           # 定时表达式（strategy=scheduled时使用）
    batch_size: int = 1000            # 批处理大小
    incremental: bool = True          # 是否增量派生
    
    def get_target_fields(self) -> List[str]:
        """获取目标字段列表（从 aggregates 或 field_mappings 中提取）"""
        fields = []
        for agg in self.aggregates:
            if agg.target_field and agg.target_field not in fields:
                fields.append(agg.target_field)
        for mapping in self.field_mappings:
            if mapping.target_field and mapping.target_field not in fields:
                fields.append(mapping.target_field)
        return fields
    
    def __post_init__(self):
        if not self.triggers:
            if self.strategy == DerivationStrategy.IMMEDIATE:
                self.triggers = [RuleTrigger.AFTER_SAVE]
            elif self.strategy == DerivationStrategy.SCHEDULED:
                self.triggers = [RuleTrigger.SCHEDULED]
            else:
                self.triggers = [RuleTrigger.MANUAL]


@dataclass
class MetaField:
    """元数据字段"""
    id: str
    name: str
    field_type: FieldType
    db_column: str
    # [date 语义 2026-10-23] YAML 顶层声明的原始类型串（如 date / datetime / number）。
    # 为什么要单独留一份: FIELD_TYPE_MAP 把 date 与 datetime 归一为同一个 FieldType.DATETIME
    # （存储层确实只需一种），但 ui-config 需要把「纯日期」与「日期时间」区分开，
    # 否则前端一律按 datetime 渲染 —— 纯日期字段会显示 00:00/08:00，录入也弹日期时间选择器。
    declared_type: str = ""
    required: bool = False
    unique: bool = False
    default: Any = None
    description: str = ""
    
    storage: FieldStorage = FieldStorage.STORED
    source: FieldSource = FieldSource.OWN

    derive_from_object: str = ""
    derive_from_field: str = ""
    derive_rule: str = ""

    compute_expr: str = ""

    computed: bool = False
    computation: Dict[str, Any] = field(default_factory=dict)

    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)
    validations: List[MetaValidation] = field(default_factory=list)
    is_hierarchy_path: bool = False
    hierarchy_separator: str = "/"

    ui: UIAnnotation = field(default_factory=UIAnnotation)
    permission: PermissionAnnotation = field(default_factory=PermissionAnnotation)
    
    enum_type: str = ""
    enum_filter: Dict[str, Any] = field(default_factory=dict)
    enum_default_value: str = ""
    enum_values: List[Dict[str, Any]] = field(default_factory=list)
    included_from: str = ""
    constraints: List[Dict[str, Any]] = field(default_factory=list)
    value_help: Optional[ValueHelpConfig] = None
    # [TBD-12 2026-10-06] 字段长度上限（YAML 顶层 max_length 声明此前被静默丢弃 —— parse_field 未映射）
    # 消费端 metadata_driven_validator._check_max_length 早已实现（含 i18n），本字段补齐数据链。
    max_length: Optional[int] = None
    # [TBD-12 2026-10-06] 字段格式正则（YAML 顶层 pattern 声明此前被静默丢弃）
    # 消费端 _check_pattern 读 semantics.pattern 优先、本字段兜底（两派写法都支持）。
    pattern: str = ""
    # [MD-IDR 2026-12-22] 身份/角色快照字段声明（只读展示投影的来源说明）：
    # {object, field, via, sync}；由 relation lint 消费，禁止角色对象复制身份字段却无声明。
    snapshot_source: Dict[str, Any] = field(default_factory=dict)
    # [OMC-M0 2026-12-22] 字段生命周期与派生契约（元数据规范 §12）：
    # deprecated 字段由 UI/API 只读或拒绝写入；projection_source 描述运行期派生投影；
    # semantic_role 标记引用语义（SSOT-P1 语义引用目录）。
    deprecated: bool = False
    deprecated_since: str = ""
    deprecated_message: str = ""
    projection_source: Dict[str, Any] = field(default_factory=dict)
    semantic_role: str = ""
    # [REL-C 2026-12-23] 字段级引用豁免理由 + 治理元数据（替代代码内硬编码豁免表）
    relation_exempt_reason: str = ""
    relation_exempt_owner: str = ""
    relation_exempt_expiry: str = ""
    # [ITEM-LOC 2026-12-23] 多态引用 profile 引用名（string 或 {profile, when}）；
    # 约束形状只在 meta/config/location_domain.yaml 定义，字段只引用不复制。
    reference_profile: Any = None
    # [ITEM-LOC 2026-12-23] 字段合法条件 {field, value|values|exists}
    allowed_when: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PolicyRule:
    """策略规则"""
    when_expr: str = None
    value: Any = None
    default: bool = False


@dataclass
class EditablePolicy:
    """可编辑策略"""
    determination: List[PolicyRule] = field(default_factory=list)
    default: bool = True


@dataclass
class VisiblePolicy:
    """可见性策略"""
    determination: List[PolicyRule] = field(default_factory=list)
    default: bool = True


@dataclass
class RequiredPolicy:
    """必填性策略"""
    determination: List[PolicyRule] = field(default_factory=list)
    default: bool = False


@dataclass
class FieldPolicy:
    """字段策略声明"""
    editable: EditablePolicy = None
    visible: VisiblePolicy = None
    required: RequiredPolicy = None


@dataclass
class MetaStateDefinition:
    """对象级状态定义（S1 状态目录）

    对标 SAP 状态参数文件（BS02/TJ30）的「状态目录」部分：
    只声明状态本身与分类；状态迁移仍由 MetaStateTransition 表达。
    """
    code: str = ""                       # 状态值（state_field 的实际取值）
    label: str = ""                      # 展示名
    # initial / normal / terminal / system；system = 系统置位、业务不可手工设置
    category: str = "normal"
    is_system_locked: bool = False
    seq: int = 0                         # 展示排序
    # [C5 2026-11-21] 状态作用域守卫声明（当前记录处于该状态时执行）。
    guards: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class MetaStateFieldPolicy:
    """状态 × 字段矩阵（S1）

    对标 SAP 状态参数文件对字段选择（field selection）的控制：
    某状态下强制只读 / 必填 / 隐藏的字段集合。
    求值优先级：系统字段 > 本矩阵（命中短路）> 字段级 determination > ui 默认。
    """
    readonly: List[str] = field(default_factory=list)
    required: List[str] = field(default_factory=list)
    hidden: List[str] = field(default_factory=list)


@dataclass
class MetaMilestone:
    """[T3 2026-11-19] 交付里程碑声明（delivery.yaml milestones: 段）。

    单一事实：里程碑全集与顺序只在此声明，lifecycle 不复制常量表。
    """
    id: str = ""
    stage: str = ""
    label: str = ""
    reached_at_field: str = ""
    evidence: List[str] = field(default_factory=list)


@dataclass
class MetaTransition:
    """[T3 2026-11-19] 里程碑迁移声明（delivery.yaml transitions: 段）。"""
    from_state: str = ""
    to_state: str = ""
    action: str = ""


@dataclass
class MetaDocumentProfile:
    """[S7.1 2026-11-06] 事实单据六件套声明（G13）。

    把原先散落在 states / state_field_policies / line_type_assignment /
    reversal_profiles / service 层不变量里的「六份事实」收敛为对象级一次声明。
    默认 None（未声明）= 存量对象行为完全不变。
    """
    number_field: str = ""                # 业务编号（如 order_no）
    business_date_field: str = ""         # 业务时点（如 order_date）
    state_field: str = ""                 # 状态字段（如 status）
    posting_state: str = ""               # 到达此状态即「已过账」
    document_type_field: str = ""         # 单据类型字段（指向 type_definition）
    line_object: str = ""                 # 行子对象（如 purchase_order_line）
    line_parent_field: str = ""           # 行对象指向抬头的 FK（如 order_id）
    line_sequence_field: str = ""         # 行号字段（如 line_no）
    reversal_profile: str = ""            # 冲销策略 id（复用 reversal_profiles）
    snapshot_fields: List[str] = field(default_factory=list)  # 过账时点冻结字段
    # [S6 2026-11-21] 版本字段（映射业务表 version；入站 If-Match 与陈旧检测）
    version_field: str = "version"
    # [P1 2026-11-06] 取号绑定（type_table / scope_bo / fallback_sequence_code）
    numbering: Dict[str, Any] = field(default_factory=dict)
    # [P6-B4 2026-12-12] 行序号步长（`line_sequence: {step: 10}`，缺省 1）；
    # 由 meta.core.line_sequence /LineItems 消费
    line_sequence: Dict[str, Any] = field(default_factory=dict)
    # [EX-01 2026-12-18] 唯一可编辑态声明（替代服务内 EDITABLE_STATUSES 元组）
    editable_states: List[str] = field(default_factory=list)


@dataclass
class EnhancedMetaField(MetaField):
    """增强版元数据字段（继承现有MetaField并扩展）
    
    向后兼容：所有新增字段都有默认值
    """
    
    # ── 替代原有的简单字段 ──
    enum_reference: Optional[EnumReference] = None   # 结构化枚举引用
    dimension_reference: Optional[DimensionReference] = None  # 维度引用
    value_help: Optional[ValueHelpConfig] = None      # 统一 Value Help 配置（单一事实源）
    
    # ── 新增：字段间依赖 ──
    dependencies: List[FieldDependency] = field(default_factory=list)
    
    # ── 新增：字段分组 ──
    field_group: str = ""                             # 所属字段组
    group_position: int = 100                         # 组内位置
    
    # ── 新增：跨系统映射 ──
    external_mappings: Dict[str, Dict[str, str]] = field(default_factory=dict)
    
    def __post_init__(self):
        """初始化时自动转换旧字段到新格式"""
        if getattr(self, 'enum_type', None) and not self.enum_reference:
            if self.enum_type:
                self.enum_reference = EnumReference(
                    enum_type_id=self.enum_type,
                    binding_strength=EnumBindingStrength.STRICT
                )
        
        if self.enum_filter and self.enum_reference:
            if not self.enum_reference.value_filter:
                self.enum_reference.value_filter = self.enum_filter

        if not self.value_help:
            self.value_help = migrate_to_unified_value_help(self)


@dataclass
class HierarchyPathInfo:
    """层级路径信息"""
    path_field: str = "hierarchy_path"
    depth_field: str = "hierarchy_depth"
    separator: str = "/"
    include_self: bool = True


@dataclass
class MetaRelation:
    """元数据关联关系"""
    id: str
    name: str
    relation_type: RelationType
    target_object: str
    source_field: str = ""
    target_field: str = "id"
    cardinality: str = "1:N"  # 1:1, 1:N, N:1, N:M
    description: str = ""
    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)
    cascade_delete: bool = False
    ownership: bool = False
    # Phase 13: 关联对象的组合显示格式，如 "{code} - {name}"
    display_format: Optional[str] = None
    # [MD-IDR 2026-12-22] 关系契约元数据（身份/角色 SSOT v1.1）：
    # enforcement: database(默认，生成 FK) | application(应用层 guard/巡检，不生成 FK)
    enforcement: str = "database"
    role_constraint: Optional[Dict[str, Any]] = None
    target_constraint: Optional[Dict[str, Any]] = None
    # [ORG-ALIGN-P0-1 2026-12-23] 多态关系判别器 {field: 源字段, value: 判别值}
    discriminator: Optional[Dict[str, Any]] = None
    merge_policy: str = ""
    merge_exempt_reason: str = ""
    # [REL-C 2026-12-23] 删除行为规范值（set_null/restrict/cascade）
    on_delete: str = ""
    on_delete_message: str = ""
    # [MTD 2026-12-23] 关系引用性质（evidence_snapshot = 来源单据证据快照）
    reference_kind: str = ""


@dataclass
class DeletabilityConfig:
    condition: str = ""
    message: str = ""


@dataclass
class AddabilityConfig:
    condition: str = ""
    message: str = ""


@dataclass
class ActionPrecondition:
    condition: str = ""
    message: str = ""


@dataclass
class ActionEffect:
    type: str = ""
    target: str = "self"
    fields: Dict[str, Any] = field(default_factory=dict)
    handler: str = ""


@dataclass
class ActionBehavior:
    precondition: Optional[ActionPrecondition] = None
    effects: List[ActionEffect] = field(default_factory=list)


@dataclass
class DataPermissionDimension:
    field: str
    type: DataPermissionDimensionType = DataPermissionDimensionType.FIELD_FILTER
    description: str = ""
    allowed_filters: List[str] = field(default_factory=list)


@dataclass
class MetaAction:
    """元数据操作"""

    id: str
    name: str
    action_type: ActionType
    method: str
    path: str
    description: str = ""
    # [Spec 21 PM 反馈 2026-09-12] 动作的语义作用域（与 action_type 正交）
    #   object   → 列头标 [对象级]
    #   instance → 列头标 [实例级]
    # 缺省值：向后兼容旧代码/旧 yaml 未声明 instance_scope 的 action → 兜底为 instance
    #   （历史推断：CRUD 操作的语义大多是对实例生效，仅 create/list/import/search/manage 是对象级）
    instance_scope: InstanceScope = InstanceScope.INSTANCE
    input_schema: Dict[str, Any] = field(default_factory=dict)
    output_schema: Dict[str, Any] = field(default_factory=dict)
    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)
    parameters: List[ActionParameter] = field(default_factory=list)
    behavior: Optional[ActionBehavior] = None
    # [R-MM-02 Spec §4.2 2026-11-12] 动作元模型 6 组可选声明。
    # 全部缺省为空 => 旧 yaml 行为不变（A-02-1 零回归）；YAML 只是声明，执行体仍在 Python。
    object_types: List[str] = field(default_factory=list)
    params: List[Dict[str, Any]] = field(default_factory=list)
    preconditions: Dict[str, Any] = field(default_factory=dict)
    effects: List[Dict[str, Any]] = field(default_factory=list)
    emits: List[str] = field(default_factory=list)
    audit: Optional[Dict[str, Any]] = None
    
    def get_permission_suffix(self) -> str:
        from meta.core.standard_action_loader import StandardActionLoader
        return StandardActionLoader.get_suffix_map().get(self.id, self.id)
    
    def get_permission_code(self, object_id: str) -> str:
        """[T1] 权限码统一为单段 ``{object_id}:{action}``。

        动作 id 可能冗余携带对象前缀（``ensure_crud_actions`` 自动补全产出
        ``{bo}_create``，手写动作如 ``receipt_post``），这里统一剥掉，
        避免出现 ``sales_order:sales_order_create`` 这类双段码。
        ``list`` / ``query`` 与 ``read`` 同义（见 permission_gate）。
        """
        suffix = self.get_permission_suffix()
        prefix = f"{object_id}_"
        if suffix.startswith(prefix):
            suffix = suffix[len(prefix):]
        return f"{object_id}:{_PERMISSION_SUFFIX_ALIASES.get(suffix, suffix)}"
    
    def to_tool_schema(self) -> Dict[str, Any]:
        """转换为 LLM Tool Schema（OpenAI Function Calling 格式）"""
        properties = {}
        required = []
        
        for param in self.parameters:
            prop = {
                "type": param.type,
                "description": param.description or param.name
            }
            if param.enum_values:
                prop["enum"] = param.enum_values
            properties[param.id] = prop
            if param.required:
                required.append(param.id)
        
        return {
            "name": self.id,
            "description": f"{self.name}: {self.description}" if self.description else self.name,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required
            }
        }


@dataclass
class MetaQueryFilter:
    """查询过滤条件"""
    field: str
    operator: QueryOperator = QueryOperator.EQ
    value: Any = None
    param: str = ""  # 参数名，用于动态传值
    description: str = ""


@dataclass
class MetaQuerySort:
    """查询排序"""
    field: str
    direction: str = "asc"  # asc / desc


@dataclass
class MetaQuery:
    """元数据查询定义"""
    id: str
    name: str
    filters: List[MetaQueryFilter] = field(default_factory=list)
    sorts: List[MetaQuerySort] = field(default_factory=list)
    limit: int = 0
    offset: int = 0
    fields: List[str] = field(default_factory=list)  # 返回字段，空为全部
    group_by: List[str] = field(default_factory=list)
    aggregates: Dict[str, str] = field(default_factory=dict)  # {alias: "count(id)"}
    description: str = ""
    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)

@dataclass
class MetaIndex:
    """索引定义（增强版）
    
    设计参考：
    - SAP S/4HANA: CDS @AbapCatalog.index 注解体系
    - Salesforce: MT_Indexes 虚拟索引表
    - Palantir: Ontology indexed/searchable 属性
    - DataHub: Elasticsearch 索引配置
    
    索引来源优先级：
    1. schema: YAML 中显式定义的索引（最高优先级）
    2. rule_engine: 规则引擎从语义标注自动推导
    3. query_analysis: 查询模式分析推荐
    4. manual: 手动创建
    """
    fields: List[str]
    name: str = ""
    unique: bool = False
    description: str = ""
    index_type: IndexType = IndexType.BTREE
    priority: IndexPriority = IndexPriority.MEDIUM
    source: IndexSource = IndexSource.SCHEMA
    condition: str = ""
    auto_create: bool = True
    db_columns: List[str] = field(default_factory=list)


@dataclass
class BoCategoryConfig:
    """BO分类的行为配置模板"""
    category: BusinessObjectCategory
    sub_category: Optional[BoSubCategory] = None
    
    # 默认行为特征
    default_lifecycle: str = "active"           # active/versioned/archived
    default_audit_level: str = "standard"       # none/light/standard/detailed
    default_soft_delete: bool = False
    default_versioning: bool = False
    default_state_machine: bool = False
    default_import_export: bool = True
    
    # 数据特征
    change_frequency: str = "medium"            # low/medium/high/realtime
    consistency_requirement: str = "eventual"  # eventual/strong
    sharing_scope: str = "local"                # local/domain/global
    
    # 分析特征
    is_analytical_source: bool = False         # 是否可作为分析数据源
    supports_aggregation: bool = False          # 是否支持聚合
    time_dimension_required: bool = False       # 是否必须包含时间维度
    
    # UI特征
    default_list_page_size: int = 20
    supports_batch_operation: bool = True
    supports_hierarchy_display: bool = False


# 预置的分类行为模板
BO_CATEGORY_TEMPLATES: Dict[BusinessObjectCategory, BoCategoryConfig] = {
    BusinessObjectCategory.TRANSACTIONAL: BoCategoryConfig(
        category=BusinessObjectCategory.TRANSACTIONAL,
        default_lifecycle="active",
        default_audit_level="detailed",
        default_soft_delete=True,
        default_versioning=False,
        default_state_machine=True,
        default_import_export=True,
        change_frequency="high",
        consistency_requirement="strong",
        sharing_scope="local",
        is_analytical_source=True,
        supports_aggregation=True,
        time_dimension_required=True,
        default_list_page_size=20,
        supports_batch_operation=True,
        supports_hierarchy_display=False,
    ),
    
    BusinessObjectCategory.MASTER_DATA: BoCategoryConfig(
        category=BusinessObjectCategory.MASTER_DATA,
        default_lifecycle="versioned",
        default_audit_level="standard",
        default_soft_delete=False,
        default_versioning=True,
        default_state_machine=False,
        default_import_export=True,
        change_frequency="low",
        consistency_requirement="strong",
        sharing_scope="global",
        is_analytical_source=True,
        supports_aggregation=True,
        time_dimension_required=False,
        default_list_page_size=50,
        supports_batch_operation=True,
        supports_hierarchy_display=True,
    ),
    
    BusinessObjectCategory.ANALYTICAL: BoCategoryConfig(
        category=BusinessObjectCategory.ANALYTICAL,
        default_lifecycle="active",
        default_audit_level="none",
        default_soft_delete=False,
        default_versioning=False,
        default_state_machine=False,
        default_import_export=False,
        change_frequency="realtime",
        consistency_requirement="eventual",
        sharing_scope="global",
        is_analytical_source=False,
        supports_aggregation=False,
        time_dimension_required=True,
        default_list_page_size=100,
        supports_batch_operation=False,
        supports_hierarchy_display=False,
    ),
    
    BusinessObjectCategory.CONFIGURATION: BoCategoryConfig(
        category=BusinessObjectCategory.CONFIGURATION,
        default_lifecycle="versioned",
        default_audit_level="light",
        default_soft_delete=False,
        default_versioning=True,
        default_state_machine=False,
        default_import_export=True,
        change_frequency="low",
        consistency_requirement="strong",
        sharing_scope="global",
        is_analytical_source=False,
        supports_aggregation=False,
        time_dimension_required=False,
        default_list_page_size=100,
        supports_batch_operation=True,
        supports_hierarchy_display=True,
    ),
}


@dataclass
class ImportExportConfig:
    """导入导出配置（借鉴 SAP @ObjectModel 注解）
    
    定义对象级别的导入导出行为
    """
    import_enabled: bool = True           # 是否允许导入
    export_enabled: bool = True           # 是否允许导出
    cascade_export: bool = True           # 是否支持级联导出（包含子对象）
    cascade_import: bool = True           # 是否支持级联导入
    conflict_strategy: str = "upsert"     # 冲突处理策略：upsert | skip | replace
    conflict_key: str = ""                # 冲突判断字段，空则使用business_key字段
    description_for_agent: str = ""       # Agent可理解的描述（为未来AI Agent准备）


@dataclass
class MetaAlternativeKey:
    """替代键声明（身份语义 SSOT 的第一优先级来源）。

    单一解析规则见 meta/core/business_key_resolver.py；本类只承载声明，
    不自行决定唯一性/反查行为（由解析器统一裁决）。
    """
    id: str                                       # 键标识（对象内唯一）
    fields: List[str] = field(default_factory=list)  # 字段 id，按声明顺序
    unique: bool = True                           # False = 仅反查，不建唯一索引
    lookup: bool = False                          # 是否开放按键反查（默认关闭，显式声明才暴露）
    primary: bool = False                         # 主身份键；每对象最多 1 个
    # [tenant-bo M2/residue] partial unique 声明式谓词：{field, is_null} 或 {field, equals}（禁裸 SQL）
    predicate: Optional[Dict[str, Any]] = None


@dataclass
class MetaFieldSet:
    """命名的非渲染字段子集（导出 / 导入模板 / 打印候选共用清单）。

    与 ui_view_config 的分工：本类只承载「导出/打印/集成」的字段子集，
    不决定列表列、表单分区等渲染布局。v1 只做缩窄，不做权限放大。
    """
    id: str                                       # 对象内唯一，不可改名
    name: str = ""
    fields: List[str] = field(default_factory=list)  # 本对象非 virtual 字段 id
    deprecated: bool = False                      # 废弃标记（v1 只透出，不拦截使用）


@dataclass
class AuditActionConfig:
    """单个动作的审计配置"""
    enabled: bool = True
    fields: str = "all"                    # all | changed_only | business_only
    exclude: List[str] = field(default_factory=list)
    log_message: str = ""


@dataclass
class AuditHistoryConfig:
    """[FIX BUG-V048 2026-07-06 dev agent] 审计历史 tab 的配置
    用于详情页"操作日志" tab 显示控制 (如排除特定子对象类型日志)
    """
    excluded_child_object_types: List[str] = field(default_factory=list)


@dataclass
class AuditConfig:
    """审计日志配置"""
    enabled: bool = True

    #: [P4-5b 2026-11-23] 审计独立保留期（月）。None = 未声明，继承
    #: `audit_constants.retention_days(category)`（按审计 category 的单一策略）；
    #: 显式声明时才覆盖，避免 18 个月默认与 category 策略并存形成第二真源。
    retention_months: Optional[int] = None

    create: AuditActionConfig = field(default_factory=lambda: AuditActionConfig(enabled=True, fields="all"))
    update: AuditActionConfig = field(default_factory=lambda: AuditActionConfig(enabled=True, fields="changed_only", exclude=["id", "created_at", "updated_at"]))
    delete: AuditActionConfig = field(default_factory=lambda: AuditActionConfig(enabled=True, fields="business_only", exclude=["id", "created_at", "updated_at"]))

    associate: AuditActionConfig = field(default_factory=lambda: AuditActionConfig(enabled=True))
    dissociate: AuditActionConfig = field(default_factory=lambda: AuditActionConfig(enabled=True))

    actions: Dict[str, AuditActionConfig] = field(default_factory=dict)

    # [FIX BUG-V048 2026-07-06 dev agent] 详情页"操作日志" tab 配置
    # 之前 V046 在 yaml 配 audit.history.excluded_child_object_types 但 AuditConfig 没这个字段, 完全被忽略
    history: AuditHistoryConfig = field(default_factory=AuditHistoryConfig)
    
    def get_action_config(self, action: str) -> AuditActionConfig:
        """获取动作的审计配置"""
        if action in self.actions:
            return self.actions[action]

        # [FIX 2026-06-12] 批量关联操作复用 associate/dissociate 的审计配置
        # 否则 batch_unassign/batch_assign 返回 enabled=False, 不写审计日志
        action_map = {
            CRUD_CREATE: self.create,
            CRUD_UPDATE: self.update,
            CRUD_DELETE: self.delete,
            ASSOCIATE: self.associate,
            DISSOCIATE: self.dissociate,
            'batch_assign': self.associate,
            'batch_unassign': self.dissociate,
            'assign': self.associate,
            'unassign': self.dissociate,
        }

        return action_map.get(action, AuditActionConfig(enabled=False))


@dataclass
class RevisionFieldPolicy:
    """revision_policy.fields[] 单行：字段级三开关（白名单制，见 spec D4）"""
    field: str = ""
    editable: bool = False
    diff: bool = False
    audit: bool = True  # 仅对"已列出的字段"生效；未列出字段不受影响


@dataclass
class RevisionLineTypePolicy:
    """revision_policy.lines.by_type[]：按行类型分档的字段清单（M4）"""
    when: str = ""
    editable: List[str] = field(default_factory=list)
    via_change_request: List[str] = field(default_factory=list)


@dataclass
class RevisionLineDefaultPolicy:
    """revision_policy.lines.default：未命中 by_type 时的字段清单（M4）"""
    editable: List[str] = field(default_factory=list)
    via_change_request: List[str] = field(default_factory=list)


@dataclass
class MetaRevisionLines:
    """行级策略（M4）：子对象 + 归属字段 + 分档字段清单"""
    child_object: str = ""
    parent_field: str = ""
    line_type_field: str = ""
    default: RevisionLineDefaultPolicy = field(default_factory=RevisionLineDefaultPolicy)
    by_type: List[RevisionLineTypePolicy] = field(default_factory=list)

    def policy_for(self, record: Dict[str, Any]):
        """按 line_type_field 匹配 by_type（首个命中），否则回落 default"""
        if self.by_type:
            from meta.core.condition_evaluator import ConditionEvaluator
            evaluator = ConditionEvaluator()
            for rule in self.by_type:
                if rule.when and evaluator.evaluate(rule.when, dict(record or {})):
                    return rule
        return self.default

    def editable_for(self, record) -> List[str]:
        return list(self.policy_for(record).editable)

    def via_change_request_for(self, record) -> List[str]:
        return list(self.policy_for(record).via_change_request)

    def allowed_for(self, record) -> Set[str]:
        policy = self.policy_for(record)
        return set(policy.editable or ()) | set(policy.via_change_request or ())

    def all_fields(self) -> Set[str]:
        result = set(self.default.editable or ()) | set(self.default.via_change_request or ())
        for rule in self.by_type:
            result |= set(rule.editable or ())
            result |= set(rule.via_change_request or ())
        return result


@dataclass
class MetaRevisionPolicy:
    """对象级 revision 策略（M1 只解析，不启用版本能力）"""
    enabled: bool = False
    scope: str = "header"
    revision_field: str = "revision_no"
    generate_on: List[str] = field(default_factory=lambda: ["content_update"])
    require_reason: bool = False
    reason_required_fields: List[str] = field(default_factory=list)
    editable_in_states: List[str] = field(default_factory=list)
    editable_when: str = ""
    fields: List[RevisionFieldPolicy] = field(default_factory=list)
    lines: Optional['MetaRevisionLines'] = None

    def reason_fields_hit(self, changed_fields) -> List[str]:
        """返回本次变更命中的原因码必填字段（去重保序）"""
        if not self.enabled or not self.reason_required_fields:
            return []
        changed = set(changed_fields or [])
        return [f for f in self.reason_required_fields if f in changed]

    def audit_excluded_fields(self) -> Set[str]:
        """返回 audit:false 的字段集合（仅已列出的字段）"""
        return {f.field for f in self.fields if f.field and not f.audit}


@dataclass
class ValidationGuardDef:
    """[DTBO-09 M5 2026-12-25] 业务不变量守卫登记条目。

    只登记身份 / 元数据（handler 指向既有 guard/interceptor 可调用对象），
    不改变执行方式；执行仍由 handler 实际代码完成。
    """
    id: str = ""
    type: str = "guard_rule"
    handler: str = ""
    trigger: List[str] = field(default_factory=list)
    severity: str = "error"
    message: str = ""
    previous_ids: List[str] = field(default_factory=list)


@dataclass
class MetaObject:
    """元数据对象"""
    id: str
    name: str
    table_name: str
    description: str = ""
    
    object_type: ObjectType = ObjectType.ENTITY
    
    view_config: Optional[ViewConfig] = None
    
    virtual_config: Optional[VirtualConfig] = None
    
    base_objects: List[str] = field(default_factory=list)
    includes: List[str] = field(default_factory=list)
    aspects: List[str] = field(default_factory=list)
    
    functions: List[MetaFunction] = field(default_factory=list)
    
    persistent: bool = True
    is_view: bool = False
    view_definition: str = ""
    # [F1 write_anchor 2026-10-11] 视图面写转发目标（写锚 BO id）：
    # 空 = 纯只读视图（写请求 READ_ONLY_VIEW 拒）；非空 = 写经本面转发到锚执行
    write_anchor: str = ""
    
    soft_delete: bool = False
    soft_delete_field: str = "is_deleted"
    soft_delete_value: Any = True
    soft_delete_undelete_value: Any = False
    
    fields: List[MetaField] = field(default_factory=list)
    relations: List[MetaRelation] = field(default_factory=list)
    indexes: List[MetaIndex] = field(default_factory=list)
    actions: List[MetaAction] = field(default_factory=list)
    rules: List[MetaRule] = field(default_factory=list)
    queries: List[MetaQuery] = field(default_factory=list)
    parent_object: str = ""
    semantics: SemanticAnnotation = field(default_factory=SemanticAnnotation)
    
    # 导入导出配置
    import_export: ImportExportConfig = field(default_factory=ImportExportConfig)

    # 替代键声明（与 canonical semantics.business_key 并列进入身份组；
    # import_export.conflict_key 仅导入策略，不参与身份/唯一索引）
    alternative_keys: List[MetaAlternativeKey] = field(default_factory=list)

    # [FieldSet 2026-11-20] 命名的非渲染字段子集（导出/导入模板/打印候选）
    field_sets: List[MetaFieldSet] = field(default_factory=list)
    
    # 审计日志配置
    audit: AuditConfig = field(default_factory=AuditConfig)

    @property
    def audit_retention_months(self) -> Optional[int]:
        """[P4-5b] 审计独立保留期（月）；None = 未声明（继承 category 策略）。

        单一事实源是 `audit.retention_months`；本属性只做类型兜底，
        不再提供 18 个月默认值（默认值由 audit_constants.retention_days 决定）。
        """
        value = getattr(self.audit, "retention_months", None)
        if value in (None, ''):
            return None
        try:
            months = int(value)
        except (TypeError, ValueError):
            return None
        return months if months > 0 else None
    
    # 分析模型配置
    analytical_model: Dict[str, Any] = field(default_factory=dict)

    # [Rule Model M6a-3 2026-11-10] 派生度量声明（metrics: 段），元素为
    # rule_metrics.MetricDefinition；加载期灌入 DEFAULT_METRIC_REGISTRY。
    # 与分析模型（fact/measures/aggregates 报表语义）互不混用。
    metrics: List[Any] = field(default_factory=list)
    
    # KeyTemplate 编码规则配置
    key_template: Dict[str, Any] = field(default_factory=dict)

    # [DP-02 2026-11-22] 默认值推导声明（meta/core/defaults_resolver.py 消费）
    defaults: List[Dict[str, Any]] = field(default_factory=list)

    # [DP-04 2026-11-22] 计算字段声明（meta/core/computed_fields.py 消费）
    computed: List[Dict[str, Any]] = field(default_factory=list)

    # [DP-05 2026-11-22] 字段校验声明（meta/core/record_validations.py 消费）
    validations: List[Dict[str, Any]] = field(default_factory=list)

    # [MDM 2026-11-22] 字段主控与合成顺序声明（meta/core/master_data.py 消费）
    # 每项：{field, source, compose[], on_conflict}；compose 强制显式，无默认值。
    mastered_by: List[Dict[str, Any]] = field(default_factory=list)

    # [EM-P0-1 2026-12-18] 主数据治理画像（只读治理元数据，不改写 bo_category /
    # is_master_data() 能力语义；范围/词表见 meta/config/masterdata_scope.yaml）。
    master_data_profile: Dict[str, Any] = field(default_factory=dict)
    # [MTD 2026-12-23] 系统对象声明（derived_view / system_reference），
    # 只读性由 masterdata_target_contract 统一派生（不落 readonly 键）。
    system_object: Dict[str, Any] = field(default_factory=dict)
    # [ITEM-LOC 2026-12-23] 有界上下文标记（如 platform_product_line），
    # 用于元数据推导边界，不维护平行对象白名单。
    bounded_context: str = ""

    # [OMC-M0 2026-12-22] 对象级生命周期声明（元数据规范 §12 M3）：
    # {status: active|dual_read|legacy_readonly|frozen|retired, replacement, removal_gate, owner}
    lifecycle: Dict[str, Any] = field(default_factory=dict)
    # [OMC-M0 2026-12-22] 对象级废弃标记（等价 lifecycle.status=legacy_readonly 简写）
    deprecated: bool = False
    # [SSOT-G1 2026-12-22] 通用元数据键：退场登记 / parity 检查 / 写手归属
    legacy_registry: List[Dict[str, Any]] = field(default_factory=list)
    parity_registry: List[Dict[str, Any]] = field(default_factory=list)
    write_owners: List[Dict[str, Any]] = field(default_factory=list)

    # [B1-0c 2026-12-23] 有效期端点语义声明（half_open | as_of_latest）；
    # 解析器（tax_rate_resolver / currency_convert）据此断言，不再各写一套。
    temporal_semantics: str = ''

    ui_view_config: UIViewConfig = field(default_factory=UIViewConfig)
    ui_view_configs: Dict[str, UIViewConfig] = field(default_factory=dict)
    authorization: Optional[Dict] = None

    deletability: Optional[DeletabilityConfig] = None
    addability: Optional[AddabilityConfig] = None

    # [跨实例协作 S2 2026-11-21] 是否允许作为可交换对象跨实例引用（默认否）
    # 依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md §3.2
    exchangeable: bool = False

    # Phase 13: 对象级显示名称字段（如 "name"），关联选择器/删除确认/面包屑等场景使用
    display_name_field: Optional[str] = None

    # ── 新增：BO分类字段 ──
    bo_category: BusinessObjectCategory = BusinessObjectCategory.MASTER_DATA  # 默认为主数据
    bo_sub_category: Optional[BoSubCategory] = None
    category_config: Optional[BoCategoryConfig] = None  # 运行时自动填充

    # ── 新增：关联定义 ──
    associations: Optional[Any] = None  # Dict[str, AssociationDefinition] or List

    # ── 新增：删除策略 ──
    deletion_policy: Optional[Any] = None

    # ── 新增：层级配置 ──
    hierarchy: Optional[Dict[str, Any]] = None

    # ── 新增：上下文配置 ──
    context: Optional[Dict[str, Any]] = None

    # [Reversal Platform D1 2026-11-06] 逆向写面声明（规格 §7）；
    # 空 = 未声明逆向能力（编排器拒绝，D8）
    doc_effect: Dict[str, Any] = field(default_factory=dict)

    # [DTBO-06 2026-12-24] 单据流消耗池声明（doc_flow.pools）；空 = 未声明该对象池。
    doc_flow: Dict[str, Any] = field(default_factory=dict)

    # [Spec 24 T1 2026-11-06] 业务对象组织边界声明（owning org）；
    # 空 = 未声明（V6 一致性测试拦截，不阻塞启动）
    org_scope: Dict[str, Any] = field(default_factory=dict)

    # [Rule Convergence M1 2026-11-07] 单据编号声明（no_field / date_field /
    # type_table / scope_bo / fallback_sequence_code）；空 = 未声明取号规则
    numbering: Dict[str, Any] = field(default_factory=dict)

    # [Rule Convergence M2 2026-11-07] 审批对象注册声明（table / amount_fields）；
    # 空 = 该对象不参与审批注册（新增对象只改 YAML）
    approval: Dict[str, Any] = field(default_factory=dict)

    # [HCM P1 T13 2026-12-12] 打印模板挂载声明：
    # `print_templates.enabled=true` 让非单据类 BO（如 person_document）也可作为
    # `print_templates` 的模板目标；`extra_variables` 声明只读展示命名空间（如 cert.*），
    # 由 print_template_service.derive_variables 并入变量白名单。
    print_templates: Dict[str, Any] = field(default_factory=dict)

    # [S8 Wave D FR-8 2026-11-10] 行来源策略：document_role → 允许的行来源种类；
    # 空 = 不校验（向后兼容）；内核按角色 fail-closed 读取
    line_source_policy: Dict[str, List[str]] = field(default_factory=dict)

    # [M1-04 2026-11-16] 附件目标声明式白名单（D-PC-10）：
    # 由 BO YAML `attachment.enabled: true` 开启；未声明 = 不开放新挂接，
    # 过渡期由 ATTACHMENT_TARGET_STRICT=0 兼容存量目标（见 attachment_service）。
    attachment_enabled: bool = False
    attachment_max_size_mb: Optional[int] = None
    attachment_allowed_mime: List[str] = field(default_factory=list)

    # ── 新增：级联选择配置 ──
    cascade_select: Optional[List[Dict[str, Any]]] = None

    # ── 新增：数据权限维度声明 ──
    data_permission_dimensions: List[DataPermissionDimension] = field(default_factory=list)

    # ── 新增：变更策略（M1 只解析，不启用版本） ──
    revision_policy: Optional[MetaRevisionPolicy] = None

    # [G7 2026-11-02] 平台机制对象开关：True = 对象仍注册进 registry / 进 DDL，
    # 但不生成通用 CRUD API、不生成 agent 工具、不自动补 CRUD actions。
    # 用于 tasks / task_events 等必须由专属服务与状态机写入口的对象。
    skip_generic_api: bool = False

    # [P3 2026-11-10] 通用 BO API 档位（替代「全开/全关」二值）：
    #   full      = 通用读写（默认，向后兼容）
    #   read_only = 通用列表/详情可读，写操作一律 404（执行账本等只读对象）
    #   disabled  = 通用 API 全部 404（等价 skip_generic_api=True）
    # 由 `generic_api_mode_of()` 归一，skip_generic_api 优先。
    generic_api_mode: str = 'full'

    # [租户 P1 2026-11-17] 租户归属声明：tenant / platform / exempt。
    # 空 = 由 `schema_generator.resolve_tenancy()` 按 tenancy.py 分类 + semantics.category 推断。
    tenancy: str = ''
    # [EM-P0-2 2026-12-18] tenancy: exempt 的声明理由（只读元数据，L9 校验用）
    tenancy_reason: str = ''

    # [G7 2026-11-02] YAML 显式声明「需要状态机」：优先于分类模板的
    # default_state_machine；供通用更新路径做 status 迁移守卫。
    state_machine_required: bool = False

    # [S1 2026-11-06] 状态目录 + 状态×字段矩阵（对标 SAP 状态参数文件）。
    # 默认空 = 完全向后兼容；未声明 state_field_policies 的对象行为不变。
    states: List[MetaStateDefinition] = field(default_factory=list)
    state_field_policies: Dict[str, MetaStateFieldPolicy] = field(default_factory=dict)
    # [C5 2026-11-21] 对象级守卫声明（declarative_guard_interceptor 读取）：
    # [{'name': ..., 'actions': [...], 'when': ..., 'params': {...}}]；默认空 = 行为不变。
    guards: List[Dict[str, Any]] = field(default_factory=list)
    # [DTBO-09 M5 2026-12-25] 业务不变量守卫登记（只登记身份/元数据，执行不变）。
    validation_guards: List[ValidationGuardDef] = field(default_factory=list)
    # [C9 2026-11-21] 对象级按钮声明：{action_id: {label/icon/type/permission/
    #   action/endpoint/method/visible_when}}；ui_detail_derivation 消费。
    ui_actions: Dict[str, Any] = field(default_factory=dict)

    # [T3 2026-11-19] 交付里程碑链 + 迁移表（delivery_state_machine 消费）
    milestones: List[MetaMilestone] = field(default_factory=list)
    transitions: List[MetaTransition] = field(default_factory=list)

    # [S7.1 2026-11-06] 事实单据六件套声明；None = 未声明（存量对象零影响）。
    document_profile: Optional['MetaDocumentProfile'] = None
    # [S7.2 2026-11-06] 对象级字段策略（含角色 when_expr）；由 FieldPolicyEngine 装载。
    field_policies: Dict[str, Any] = field(default_factory=dict)
    # [R2b 2026-11-21] `field_policies` 列表形态（统一语法 + when 维度）解析后的条目，
    # 由 yaml_loader 校验并挂载；FieldPolicyEngine 经归一器复用，不另写判定。
    inline_field_policies: List[Any] = field(default_factory=list)
    # [CAP-32 2026-12-01] `field_freezes` 状态×字段冻结声明（变更感知），
    # 与 `field_policies`（可编辑性，存在感知）分开：不进入 FieldPolicyEngine。
    field_freezes: List[Any] = field(default_factory=list)

    # [P4-3 R3-4] 加载期声明快照：declaration_loader 的 registry 优先读取来源。
    # 不参与比较与打印，避免影响既有 dataclass 相等性 / 日志。
    raw_declaration: Dict[str, Any] = field(
        default_factory=dict, repr=False, compare=False)

    # [EM-P0-1 2026-12-18] 来源 YAML 文件名（只读派生，用于登记清单 file_name）
    source_file: str = field(default="", repr=False, compare=False)

    def __post_init__(self):
        """初始化时自动应用分类模板"""
        # 自动填充 category_config
        if self.category_config is None:
            self.category_config = BO_CATEGORY_TEMPLATES.get(
                self.bo_category,
                BO_CATEGORY_TEMPLATES[BusinessObjectCategory.MASTER_DATA]
            )
        
        # 根据分类自动设置默认值（如果未显式指定）
        config = self.category_config
        if config:
            # 可以在这里根据模板设置其他默认值
            pass

    def get_persistent_fields(self) -> List[MetaField]:
        """获取需要持久化的字段（storage = STORED）"""
        return [f for f in self.fields if f.storage == FieldStorage.STORED]
    
    def has_version_field(self) -> bool:
        """检查是否包含 version 字段（用于乐观锁）"""
        return any(f.db_column == 'version' for f in self.fields)

    def get_virtual_fields(self) -> List[MetaField]:
        """获取虚拟字段（不持久化）

        包括：
        1. storage = VIRTUAL
        2. storage = DERIVED
        3. computed = True
        """
        return [f for f in self.fields if f.storage != FieldStorage.STORED or f.computed]

    def get_computed_fields(self) -> List[MetaField]:
        """获取计算字段"""
        return [f for f in self.fields if f.computed]
    
    def get_field(self, field_id: str) -> Optional[MetaField]:
        """获取字段"""
        for f in self.fields:
            if f.id == field_id:
                return f
        return None
    
    def get_relation(self, relation_id: str) -> Optional[MetaRelation]:
        """获取关联关系"""
        for r in self.relations:
            if r.id == relation_id:
                return r
        return None
    
    def get_action(self, action_id: str) -> Optional[MetaAction]:
        """获取操作"""
        for a in self.actions:
            if a.id == action_id:
                return a
        return None
    
    def get_action_by_suffix(self, suffix: str) -> Optional[MetaAction]:
        """通过权限后缀反查 action"""
        for a in self.actions:
            if a.get_permission_suffix() == suffix:
                return a
        return None
    
    def get_permission_label(self, suffix: str) -> str:
        """获取权限显示标签（从 actions 的 name 字段推导）"""
        action = self.get_action_by_suffix(suffix)
        if action and action.name:
            return action.name
        return f"{self.name}{suffix}"
    
    def get_query(self, query_id: str) -> Optional[MetaQuery]:
        """获取查询定义"""
        for q in self.queries:
            if q.id == query_id:
                return q
        return None
    
    def get_rule(self, rule_id: str) -> Optional[MetaRule]:
        """获取规则"""
        for r in self.rules:
            if r.id == rule_id:
                return r
        return None
    
    def get_rules_by_type(self, rule_type: RuleType) -> List[MetaRule]:
        """按类型获取规则

        [S5 收敛 2026-10-29] 判据统一为 rule_type，实现委托 RuleProvider
        （唯一读取门面）。本地 import 规避 models <-> rule_provider 循环依赖。
        """
        from meta.core.rule_provider import get_rule_provider
        return get_rule_provider().get_rules_by_type(self, rule_type)
    
    def get_rules_by_trigger(self, trigger: RuleTrigger) -> List[MetaRule]:
        """按触发时机获取规则（仅已启用）

        [S5 收敛 2026-10-29] 委托 RuleProvider，语义不变。
        """
        from meta.core.rule_provider import get_rule_provider
        return get_rule_provider().get_rules_by_trigger(self, trigger)
    
    def get_constraints(self) -> List[MetaConstraint]:
        """获取所有约束规则"""
        return self.get_rules_by_type(RuleType.CONSTRAINT)
    
    def get_computations(self) -> List[MetaComputation]:
        """获取所有计算规则"""
        return self.get_rules_by_type(RuleType.COMPUTATION)

    def get_defaults(self) -> List['MetaDefaultRule']:
        """获取所有属性确定规则（默认值规则）

        [规则模型 T-06 2026-10-03]
        [S5 收敛 2026-10-29] 判据改为 rule_type，与 RuleProvider 同源。
        """
        return self.get_rules_by_type(RuleType.DEFAULT)
    
    def get_state_transitions(self) -> List[MetaStateTransition]:
        """获取所有状态转换规则"""
        return self.get_rules_by_type(RuleType.STATE_TRANSITION)
    
    def get_triggers(self) -> List[MetaTrigger]:
        """获取所有触发规则"""
        return self.get_rules_by_type(RuleType.TRIGGER)
    
    def get_derivations(self) -> List['MetaDerivation']:
        """获取所有派生规则"""
        return self.get_rules_by_type(RuleType.DERIVATION)
    
    def get_function(self, function_id: str) -> Optional[MetaFunction]:
        """获取函数"""
        for f in self.functions:
            if f.id == function_id:
                return f
        return None
    
    def get_functions(self) -> List[MetaFunction]:
        """获取所有函数"""
        return self.functions
    
    def get_business_key_field(self) -> Optional[MetaField]:
        """获取业务标识字段（deprecated: 仅返回第一个，请用 get_business_key_fields）"""
        fields = self.get_business_key_fields()
        return fields[0] if fields else None

    def get_business_key_fields(self) -> list:
        """[FR-011] 获取所有业务键字段（支持组合键）

        [W6 2026-12-24] 单一事实：字段集合取自 canonical 顶层声明（无 canonical 时
        legacy 字段级标记兜底），按声明顺序返回非 virtual 字段。
        替代 get_business_key_field()（只返回单个字段，不支持组合键）。
        """
        from meta.core.identity_contract import business_key_field_ids

        ids = business_key_field_ids(self)
        if not ids:
            return []
        field_map = {f.id: f for f in self.fields}
        result = []
        for field_id in ids:
            field = field_map.get(field_id)
            if field is None:
                continue
            if field.storage.value == 'virtual' or getattr(field.semantics, 'virtual', False):
                continue
            result.append(field)
        return result

    def is_business_key_field(self, field) -> bool:
        """字段是否为业务键（单一 accessor：legacy 标记 或 canonical/legacy 业务键集合）。"""
        if not isinstance(field, MetaField):
            field = self.get_field(field)
        if field is None:
            return False
        if getattr(field.semantics, 'business_key', False):
            return True
        from meta.core.identity_contract import business_key_field_ids

        return field.id in set(business_key_field_ids(self))
    
    def get_display_name_field(self) -> Optional[MetaField]:
        """获取显示名称字段"""
        for f in self.fields:
            if f.semantics.display_name:
                return f
        return None
    
    def get_hierarchy_path_field(self) -> Optional[MetaField]:
        """获取层级路径字段"""
        for f in self.fields:
            if f.is_hierarchy_path:
                return f
        return None
    
    def get_hierarchy_fields(self) -> List[MetaField]:
        """获取所有层级相关字段"""
        return [f for f in self.fields if f.is_hierarchy_path]
    
    def get_hierarchy_ancestors(self) -> List[str]:
        """获取所有祖先对象ID列表（从根到父）"""
        ancestors = []
        current_parent = self.parent_object
        while current_parent:
            ancestors.append(current_parent)
            parent_obj = registry.get(current_parent)
            current_parent = parent_obj.parent_object if parent_obj else None
        return ancestors
    
    def get_hierarchy_depth(self) -> int:
        """获取当前对象在层级中的深度"""
        return len(self.get_hierarchy_ancestors())
    
    def get_hierarchy_path_template(self, separator: str = "/") -> str:
        """
        获取层级路径模板（从根到当前）
        例如: product/version/domain/subdomain/...
        """
        ancestors = self.get_hierarchy_ancestors()
        ancestors.reverse()
        path_parts = ancestors + [self.id]
        return separator.join(path_parts)
    
    # ── 聚合根（aggregate_root）派生访问器 [2026-11-12] ─────────────────
    # 单据聚合的可追溯起点 = 沿 parent_object 上溯到最顶层单据头。
    # 不落 schema 字段：parent_object 同时承载「单据聚合 / 主数据从属 /
    # 架构层级」三种语义，semantics.category 也不能单独判定（无父的
    # business_document_line 确实存在），只能按链动态推导。
    # 命名避开 root_object：permission_dimension_api / audit_operation_api
    # 已分别占用「架构根」「审计级联根」语义。

    @staticmethod
    def _is_document_object(obj: 'MetaObject') -> bool:
        return getattr(obj.semantics, 'category', '') in (
            'business_document', 'business_document_line')

    # 系统/主数据/架构/关系类子对象即使 parent_object 指向单据头，也不属于单据聚合
    _NON_BUSINESS_CATEGORIES = (
        'system_entity', 'core_entity', 'architecture', 'system', 'relationship')

    def get_aggregate_root(self) -> Optional['MetaObject']:
        """返回聚合根（最顶层单据头）；不属于单据聚合时返回 None。"""
        if getattr(self.semantics, 'category', '') in self._NON_BUSINESS_CATEGORIES:
            return None  # 系统事件 / 主数据从属 / 架构层级：不参与单据聚合
        cursor = self
        visited = {cursor.id}
        while True:
            parent_id = (cursor.parent_object or '').strip()
            if not parent_id:
                # 无父：单据头自身即根；无父的行级对象明确不参与聚合
                if getattr(cursor.semantics, 'category', '') == 'business_document':
                    return cursor
                return None
            if parent_id in visited:
                return None  # 环保护
            parent = registry.get(parent_id)
            if parent is None:
                return None
            visited.add(parent_id)
            if not self._is_document_object(parent):
                return None  # 跨入主数据 / 架构链：不是单据聚合
            if (getattr(parent.semantics, 'category', '') == 'business_document'
                    and not (parent.parent_object or '').strip()):
                return parent
            cursor = parent

    def get_aggregate_children(self) -> List['MetaObject']:
        """返回以本对象为单据头的全部子对象（按 id 稳定排序）。"""
        if getattr(self.semantics, 'category', '') != 'business_document':
            return []
        children = [obj for obj in registry.all()
                    if (obj.parent_object or '').strip() == self.id
                    and getattr(obj.semantics, 'category', '')
                    not in self._NON_BUSINESS_CATEGORIES]
        return sorted(children, key=lambda obj: obj.id)

    def get_aggregate_parent_field(self) -> str:
        """返回指向聚合父对象的字段名；hierarchy.parent_field 优先，回落 {parent}_id。"""
        if isinstance(self.hierarchy, dict):
            field_name = (self.hierarchy.get('parent_field') or '').strip()
            if field_name:
                return field_name
        parent_id = (self.parent_object or '').strip()
        return '{0}_id'.format(parent_id) if parent_id else ''

    def get_category_behavior(self, property_name: str) -> Any:
        """获取分类决定的默认行为"""
        if self.category_config:
            return getattr(self.category_config, property_name, None)
        return None
    
    def is_transactional(self) -> bool:
        """判断是否为事务型BO"""
        return self.bo_category == BusinessObjectCategory.TRANSACTIONAL
    
    def is_master_data(self) -> bool:
        """判断是否为主数据型BO"""
        return self.bo_category == BusinessObjectCategory.MASTER_DATA

    def is_masterdata_governed(self) -> bool:
        """是否登记了主数据治理画像（与能力语义 ``is_master_data`` 正交）。"""
        return bool(self.master_data_profile)
    
    def is_analytical(self) -> bool:
        """判断是否为分析型BO"""
        return self.bo_category == BusinessObjectCategory.ANALYTICAL
    
    def is_configuration(self) -> bool:
        """判断是否为配置/枚举型BO"""
        return self.bo_category == BusinessObjectCategory.CONFIGURATION
    
    def requires_state_machine(self) -> bool:
        """是否需要状态机（YAML 显式声明优先于分类模板默认值）"""
        if self.state_machine_required:
            return True
        if self.category_config:
            return self.category_config.default_state_machine
        return False

    def get_recommended_index_strategy(self) -> List[str]:
        """根据BO类型推荐索引策略"""
        indexes = []
        if self.is_transactional():
            # 事务型：状态+时间复合索引
            indexes.append(f"idx_{self.table_name}_status_time")
        elif self.is_master_data():
            # 主数据型：编码唯一索引
            indexes.append(f"uidx_{self.table_name}_code")
        return indexes


def migrate_to_unified_value_help(field: EnhancedMetaField) -> Optional[ValueHelpConfig]:
    """将旧模型（enum_reference / dimension_reference / UIAnnotation.value_help）迁移到统一 ValueHelpConfig"""
    source = None
    behavior = ValueHelpBehavior()
    presentation = ValueHelpPresentation()

    if field.enum_reference:
        er = field.enum_reference
        source = ValueHelpSource(
            type="enum",
            enum_type_id=er.enum_type_id,
            filter_by_dimension=er.filter_by_dimension or {},
            value_filter=er.value_filter or {},
            sort_by=er.sort_by,
            i18n_join_fields=er.i18n_join_fields or [],
            default_value_code=er.default_value_code,
        )
        behavior.binding_strength = er.binding_strength.value if hasattr(er.binding_strength, 'value') else str(er.binding_strength)
        behavior.validation = behavior.binding_strength == "strict"
        presentation.result_type = "dropdown"
        presentation.display_format = er.display_format or ""
        presentation.color_mapping = getattr(er, 'color_mapping', {}) or {}

    elif field.dimension_reference:
        dr = field.dimension_reference
        sh = dr.search_help or {}
        source = ValueHelpSource(
            type="bo",
            target_bo=dr.target_bo,
            value_field="id",
            display_field=dr.display_field,
            code_field=dr.code_field,
            apply_target_permissions=dr.apply_target_permissions,
        )
        behavior.min_search_length = sh.get("min_length", 0)
        behavior.validation = True
        behavior.binding_strength = "strict"
        for ab in sh.get("additional_bindings", []):
            behavior.parameter_bindings.append(ValueHelpParameterBinding(
                local_field=ab.get("source_field", ""),
                target_field=ab.get("target_field", ""),
            ))
        presentation.result_type = "dialog"
        if dr.code_field and dr.display_field:
            presentation.display_format = f"{{{dr.code_field}}} - {{{dr.display_field}}}"

    if field.ui and field.ui.value_help:
        old_vh = field.ui.value_help
        if not source and old_vh.is_unified():
            return old_vh
        if old_vh.validation:
            behavior.validation = old_vh.validation
        if old_vh.enabled_condition:
            behavior.enabled_condition = old_vh.enabled_condition
        if old_vh.label:
            presentation.display_format = old_vh.label

    if field.ui and field.ui.widget:
        widget_map = {
            "select": "dropdown",
            "lookup": "dialog",
            "select_with_search": "dropdown",
            "association_selector": "dialog",
        }
        if not presentation.result_type or presentation.result_type == "dropdown":
            presentation.result_type = widget_map.get(field.ui.widget, "dropdown")

    if source:
        return ValueHelpConfig(source=source, behavior=behavior, presentation=presentation)

    return None


GENERIC_API_MODES = ('full', 'read_only', 'disabled')
_READ_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})


def generic_api_mode_of(obj) -> str:
    """归一对象声明的通用 API 档位；skip_generic_api 优先（向后兼容）。"""
    if obj is None:
        return 'disabled'
    if getattr(obj, 'skip_generic_api', False):
        return 'disabled'
    mode = getattr(obj, 'generic_api_mode', 'full') or 'full'
    return mode if mode in GENERIC_API_MODES else 'full'


def generic_api_allows(mode: str, method: str) -> bool:
    """给定档位与 HTTP 方法，判断通用 API 是否放行。"""
    if mode == 'disabled':
        return False
    if mode == 'read_only':
        return (method or '').upper() in _READ_METHODS
    return True


class MetaRegistry:
    """元数据注册表 - 集中管理所有元数据"""

    _instance = None
    _lock = threading.Lock()
    __force_reload__ = False  # 设置为 True 可强制重新加载

    def __new__(cls):
        # 强制重新加载（开发模式）
        if cls.__force_reload__:
            cls._instance = None
            cls.__force_reload__ = False  # 重置标志
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    instance = super().__new__(cls)
                    instance._objects = {}
                    instance._initialized = False
                    instance._schema_dir = ''
                    instance._version = ''
                    instance._instance_lock = threading.Lock()
                    instance._rule_chain_cache = {}
                    instance._ui_config_cache = {}
                    cls._instance = instance
        return cls._instance

    def register(self, meta_object: MetaObject) -> None:
        """注册元数据对象"""
        with self._instance_lock:
            self._objects[meta_object.id] = meta_object
            self._rule_chain_cache.pop(meta_object.id, None)
            self._ui_config_cache.pop(meta_object.id, None)

    def unregister(self, object_id: str) -> None:
        """移除元数据对象

        与 register() 对称：摘除对象的同时清掉两类缓存，避免摘除后仍命中原对象的
        规则链 / UI 配置。当前唯一调用方是视图依赖守卫（依赖表缺失的视图不注册）。
        """
        with self._instance_lock:
            self._objects.pop(object_id, None)
            self._rule_chain_cache.pop(object_id, None)
            self._ui_config_cache.pop(object_id, None)

    def get(self, object_id: str) -> Optional[MetaObject]:
        """获取元数据对象

        支持别名解析：注册 id 未命中时，按对象的 aliases 反向查找
        （示例：中文别名「用户组」可解析到 org）。

        注意：英文 ``user_group`` **不是** org 的别名——v072 虽把 user_groups
        RENAME 为 orgs，但 org.yaml 只保留了中文 alias「用户组」，
        英文名被移除以避免与 v089 DROP 后的 legacy user_group 表混淆。
        故 ``registry.get('user_group')`` 返回 None，调用方须改用 'org'。
        """
        obj = self._objects.get(object_id)
        if obj is not None:
            return obj
        for existing in self._objects.values():
            aliases = getattr(getattr(existing, 'semantics', None), 'aliases', None)
            if aliases and object_id in aliases:
                return existing
        return None

    def list_objects(self) -> List[str]:
        """列出所有元数据对象ID"""
        return list(self._objects.keys())

    def list_types(self) -> List[str]:
        """列出所有元数据对象ID（别名）"""
        return list(self._objects.keys())

    def get_all(self) -> Dict[str, MetaObject]:
        """获取所有元数据对象"""
        return self._objects

    def all(self) -> List[MetaObject]:
        """获取所有元数据对象列表"""
        return list(self._objects.values())

    def get_version(self) -> str:
        """获取元数据版本号"""
        return self._version

    def reload(self, schema_dir: str = None) -> int:
        """重新加载所有 YAML 元模型（开发模式用）"""
        from meta.core.yaml_loader import register_from_directory
        from datetime import datetime
        
        target_dir = schema_dir or self._schema_dir
        if not target_dir:
            return 0
        
        new_objects = {}
        count = register_from_directory(target_dir, target=new_objects)
        
        with self._instance_lock:
            self._objects = new_objects
            self._initialized = True
            self._version = datetime.now().strftime("%Y%m%d%H%M%S")
            self._rule_chain_cache = {}
            self._ui_config_cache = {}

        # [D14-08] transition 引擎对仓库 SCHEMA_DIR 的目录签名/解析结果做了缓存，
        # reload 后必须清空，否则同进程修改 YAML 仍返回旧声明。
        from meta.core.transition_engine import clear_transition_cache
        clear_transition_cache()

        # 热重载只用单个目录重建 _objects，apps/<app>/schemas 的 BO 会被丢弃；
        # 重放已加载应用的 schema，避免 /api/v2/bo/<app_bo> 报 Unknown object type。
        # legacy 模式（未加载任何应用）为空操作，零行为变化。
        try:
            from meta.core.app_registry import reapply_app_schemas
            reapply_app_schemas()
        except Exception:
            pass

        return count

    def get_rule_chain(self, object_id: str):
        """获取缓存的规则链执行器"""
        return self._rule_chain_cache.get(object_id)

    def set_rule_chain(self, object_id: str, executor) -> None:
        """缓存规则链执行器"""
        self._rule_chain_cache[object_id] = executor

    def invalidate_rule_chain_cache(self) -> None:
        """使所有规则链缓存失效"""
        with self._instance_lock:
            self._rule_chain_cache = {}

    def get_ui_config(self, object_id: str) -> Optional[dict]:
        """获取缓存的 UI 配置"""
        return self._ui_config_cache.get(object_id)

    def set_ui_config(self, object_id: str, config: dict) -> None:
        """缓存 UI 配置"""
        self._ui_config_cache[object_id] = config

    def invalidate_ui_config_cache(self) -> None:
        """使所有 UI 配置缓存失效"""
        with self._instance_lock:
            self._ui_config_cache = {}

    def invalidate_caches(self) -> None:
        """使所有缓存失效"""
        with self._instance_lock:
            self._rule_chain_cache = {}
            self._ui_config_cache = {}
    
    def discover_by_semantic(self, key: str, value: Any) -> List[MetaObject]:
        """按语义发现元数据对象"""
        results = []
        for obj in self._objects.values():
            if hasattr(obj.semantics, key):
                if getattr(obj.semantics, key) == value:
                    results.append(obj)
            elif key in obj.semantics.custom:
                if obj.semantics.custom[key] == value:
                    results.append(obj)
        return results
    
    def get_relation_path(self, source: str, target: str) -> List[MetaRelation]:
        """获取两个对象之间的关联路径"""
        path = []
        visited = set()
        
        def dfs(current: str, destination: str, current_path: List[MetaRelation]) -> bool:
            if current == destination:
                return True
            if current in visited:
                return False
            visited.add(current)
            
            obj = self.get(current)
            if not obj:
                return False
            
            for rel in obj.relations:
                current_path.append(rel)
                if dfs(rel.target_object, destination, current_path):
                    return True
                current_path.pop()
            
            return False
        
        dfs(source, target, path)
        return path
    
    def get_hierarchy(self, object_id: str) -> List[str]:
        """获取对象的层级路径（从根到当前对象）"""
        hierarchy = []
        current = self.get(object_id)
        
        while current:
            hierarchy.insert(0, current.id)
            if current.parent_object:
                current = self.get(current.parent_object)
            else:
                break
        
        return hierarchy
    
    def get_objects_by_type(self, object_type: ObjectType) -> List[MetaObject]:
        """按类型获取对象"""
        return [obj for obj in self._objects.values() if obj.object_type == object_type]
    
    def get_functions(self, object_id: str) -> List[MetaFunction]:
        """获取对象的函数列表"""
        obj = self.get(object_id)
        if obj:
            return obj.functions
        return []


# 全局注册表实例
registry = MetaRegistry()


def resolve_write_anchor(meta_object) -> Optional["MetaObject"]:
    """[F1 write_anchor 2026-10-11] 解析视图面的写锚（面=入口、锚=执行）。

    视图面声明 write_anchor 时，写操作以锚对象身份执行（对齐 SQL 可更新视图语义）：
    校验 / 规则 / 编码（key_template）/ 审计 / 权限全按锚。
    无锚（真只读视图）或无该键时返回 None。
    """
    anchor_id = getattr(meta_object, 'write_anchor', '') or ''
    if not anchor_id:
        return None
    return registry.get(anchor_id)
