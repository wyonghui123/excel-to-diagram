# 头部产品模型架构对比分析（复核细化版）

> **初版**: 2026-05-22（对比 SAP BOPF / Salesforce / Dynamics 365 的核心模型要素）
> **复核**: 2026-11-19（按当前代码实现逐项复核，剔除已落地项，细化剩余差距的模型契约与验收口径）
> **二次复核**: 2026-11-20（重审 2026-06→11 五个月实现：纠正 2 处错误结论，逐项给出「做 / 不做 / 降级」价值判定，见 §11、§12）
> **状态**: 复核结论已落文档；本文只做差距定义与设计，不含实施代码
> **配套**: 租户模型 `docs/specs/spec-tenant-model-2026-11-17/`（新增的配置对象需按 `meta/core/tenancy.py` 分类）

---

## 目录

1. [复核方法与结论摘要](#1-复核方法与结论摘要)
2. [复核证据索引](#2-复核证据索引)
3. [核心模型要素对比矩阵（复核版）](#3-核心模型要素对比矩阵复核版)
4. [剩余真实差距与重排](#4-剩余真实差距与重排)
5. [详细设计：P1 差距](#5-详细设计p1-差距)
6. [详细设计：P2 差距](#6-详细设计p2-差距)
7. [P3 差距：明确暂缓](#7-p3-差距明确暂缓)
8. [实施顺序与验收口径](#8-实施顺序与验收口径)
9. [结论](#9-结论)
10. [设计审视：单一事实 / 能力复用 / BO 元数据驱动](#10-设计审视单一事实-能力复用-bo-元数据驱动)
11. [最新实现复核（2026-11-20）](#11-最新实现复核2026-11-20)
12. [价值判定（做 / 不做 / 降级）](#12-价值判定做--不做--降级)
13. [采用范围与单一事实审查](#13-采用范围与单一事实审查2026-11-20)

---

## 1. 复核方法与结论摘要

**方法**：
1. 以初版 16 项差距为清单，在 `meta/` 中检索模型定义（`meta/schemas/*.yaml`）、运行时（`meta/core/`）、服务与 API（`meta/services/`、`meta/api/`）三层证据；
2. 只认「代码可执行 + 有测试或可验证入口」为实现；仅有规划文档的记为「无」；
3. 官方文档仅用于校准语义边界（RecordType 与流程、BPF 阶段模型、DuplicateRule 触发条件）。

**三条最重要的纠正**：

| 初版结论 | 复核结论 | 依据 |
|---|---|---|
| Workflow/Flow ❌ 缺失 | **已落地**：版本化定义 + 节点/边执行引擎 + manual/schedule/event/api 触发 + 人工任务 + 审批策略 | `meta/core/workflow_engine.py`、`workflow_store.py`、`workflow_trigger.py`、`meta/api/approval_policy_api.py` |
| Roll-up Summary ⚠️ 仅 count_children | **基本覆盖**：声明式 SUM/AVG/MAX/MIN 按父外键聚合，另有 count_relations/count_children | `meta/services/query/computed_subqueries.py:170-258` |
| Alternative Keys ⚠️ 仅显示 | **部分覆盖**：组合 business_key 已建模并做唯一性校验，`id → 格式化业务键` 有服务；缺「多组替代键 + 按键反查的单条 lookup API」 | `meta/core/action_executor.py:696-774`、`meta/services/business_key_service.py:41-127` |

**二次复核（2026-11-20）对上一段的纠正**（证据见 §11）：

- **Lookup Filter 已具备**：`ValueHelpBehavior.parameter_bindings`（同表单字段 → 值帮助查询参数）、`CascadeSelectConfig`、`enabled_condition`、`write_scope_policy` 均在运行期消费，且 30+ 字段已在真实 schema 使用。上一版「无声明式联动」作废，本项移出差距清单。
- **RecordType 部分存在**：形态是 `type_definitions`（`scope_bo` + `level` + `code`），已在至少 8 个单据/行对象使用；缺的只是「按类型的字段可见性 / 校验 / 布局分叉」。
- **BPF 阶段层部分存在**：`milestones` / `transitions` 顶层键 + `MetaStateFieldPolicy`（按状态 required / readonly / hidden）；缺的是阶段看板与停留时长投影。
- **StatusReason 仍无，但已被决策为不做**：`spec-state-semantics-2026-11-17.md` 明确用「单状态 + `hold_reason` / `close_reason` 属性」表达原因。
- **真正仍为真空**：FieldSet（字段集）、多组替代键与按键反查、Duplicate / MatchingRule、Access Teams / Queue / External Object / Attribute Mapping / Determination 依赖顺序 / SLA 策略引擎。

---

## 2. 复核证据索引

| 能力 | 结论 | 关键证据 |
|---|---|---|
| Workflow 引擎 | 有 | `meta/schemas/workflow.yaml`（workflow_key + version 版本化、edges、trigger_kind、sla）、`meta/core/workflow_engine.py`、`meta/core/workflow_store.py:274`（publish_workflow） |
| 审批 | 有 | `meta/api/approval_policy_api.py`（策略列表/试算/编辑）、`approval_policy_admin_service` |
| 业务键唯一性 | 有 | `meta/core/action_executor.py:696-774`（单键/组合键唯一校验）；`meta/core/models.py:1471-1489`（`get_business_key_fields`） |
| 业务键展示 | 有（单向） | `meta/services/business_key_service.py:41-127`（仅 `id → 格式化键`，缓存） |
| 汇总字段 | 有 | `meta/services/query/computed_subqueries.py:170-258`（sum/avg/max/min + 父外键分组） |
| 状态机 | 有（无原因） | `meta/core/models.py:338-356`（`MetaStateTransition`：state_field/from_states/to_state/validation_expression/allowed_roles，无 reason 字段） |
| 值帮助过滤 | **有**（11-20 更正） | `ValueHelpBehavior.parameter_bindings` / `cascade_select` / `enabled_condition`（`models_value_help.py:8-101`）；静态部分见 `meta/core/value_help_providers.py:157-171`。详见 §11.1 #1 |
| UI 字段分组 | 部分 | `meta/core/ui_config/config_builder.py`、`variant_merge.py`（页面布局/变体合并；无命名 FieldSet 供 API 复用） |
| RecordType | **部分有**（11-20 更正） | 类型轴由 `type_definitions`（`scope_bo`+`level`+`code`）承载：`meta/migrations/v110__type_definitions.py`、只读视图 `meta/schemas/document_type.yaml`/`line_type.yaml`。缺按类型裁剪字段/校验。详见 §11.1 #2 |
| Duplicate/MatchingRule | 无 | `meta/` 无对应模型/服务（检索命中的仅是测试名或权限匹配） |
| BPF 阶段层 | **部分有**（11-20 更正） | `MetaMilestone`/`MetaTransition` + `milestones`/`transitions` 顶层键（`models.py:601-618`、`yaml_loader.py:3341`）+ `MetaStateFieldPolicy`；缺阶段看板。详见 §11.1 #5 |
| Access Teams / Queue / External Object / Attribute Mapping / 依赖顺序 | 无 | 均无模型与执行器实现 |

---

## 3. 核心模型要素对比矩阵（复核版）

### 3.1 SAP BOPF

| 模型要素 | 我们是否有 | 对应实现 / 说明 |
|---|---|---|
| Node / Association | ✅ | MetaObject + composition + MetaRelation |
| Action | ✅ | MetaAction |
| Determination | ✅ | MetaDerivation（无显式依赖顺序，见 P3） |
| Validation | ✅ | MetaValidation + ActionExecutor 校验链 |
| Value Sets | ✅ | enum_types / enum_values |
| Query | ✅ | MetaQuery + QueryService |
| Alternative Keys | ⚠️ 部分 | 组合 business_key 唯一校验 + 展示格式化；无多组替代键、无专用反查 API |
| Status Schema | ✅ | MetaStateTransition |
| Trigger | ✅ | MetaTrigger + workflow trigger_kind |
| Attribute Mapping | ❌ | P3 |
| Dependency（Determination 顺序） | ❌ | P3 |

### 3.2 Salesforce

| 模型要素 | 我们是否有 | 对应实现 / 说明 |
|---|---|---|
| CustomObject / CustomField | ✅ | MetaObject / MetaField |
| ValidationRule | ✅ | MetaValidation |
| RecordType | ⚠️ 部分 | 类型轴 = `type_definitions`（scope_bo+level+code），缺按类型裁剪字段/校验；判定不做通用层（§12） |
| PageLayout | ✅ | UIViewConfig（含变体合并） |
| Workflow/Flow | ✅ | 流程引擎 + 审批策略（初版结论作废） |
| PermissionSet / SharingRules | ✅ | 权限集 + data_permission_dimensions |
| BusinessProcess | ⚠️ 部分 | 状态机 + 里程碑链 + 状态×字段矩阵；缺阶段看板（§12） |
| FieldSet | ❌ | 无命名字段集（§5.3，判定做） |
| DuplicateRule / MatchingRule | ❌ | P3 |
| Trigger | ✅ | MetaTrigger |
| Formula Field | ✅ | MetaComputation + Formula |
| Roll-up Summary | ✅ | computed_subqueries（SUM/AVG/MAX/MIN） |
| Lookup Filter | ✅ | 已具备：`parameter_bindings` / `cascade_select` / `enabled_condition`（11-20 更正，§11.1 #1） |
| External Object | ❌ | P3 |

### 3.3 Dynamics 365

| 模型要素 | 我们是否有 | 对应实现 / 说明 |
|---|---|---|
| Entity / Attribute / Relationship | ✅ | MetaObject / MetaField / MetaRelation |
| OptionSet | ✅ | enum_values |
| Status / StatusReason | ⚠️ 部分 | 有状态；原因按既定决策用属性 + 枚举表达，不建原因码层（§12） |
| Business Process Flow | ⚠️ 部分 | `milestones`/`transitions` + `MetaStateFieldPolicy`；缺阶段看板（§11.1 #5） |
| Connections（多态） | ✅ | polymorphic association |
| Rollup / Calculated Fields | ✅ | computed_subqueries / MetaComputation |
| Access Teams / Queue / SLA | ❌ / ❌ / ⚠️ | 仅 workflow 级 `sla` JSON 配置，无 SLA 策略与违约升级引擎（P3） |

---

## 4. 剩余真实差距与重排

> **2026-11-20 收口**：本节为 11-19 排期，最终结论以 §12 为准。只有 §5.3（FieldSet）与 §5.4（Alternative Keys）保留为实施依据；§5.1 / §5.2 / §6.1 / §6.2 转为「备选记录」，不进入排期。

| 优先级 | 差距 | 为什么是它 | 复杂度 |
|---|---|---|---|
| **P1（已降级，见 §12）** | RecordType | 企业应用刚需：同一对象多业务形态，字段/校验/布局/流程按类型分叉；当前只能复制对象 | 中 |
| **P1** | StatusReason | 状态机有 `to_state` 无原因，审计与统计缺维度；复用枚举即可 | 低 |
| **P1** | FieldSet | 前端分组已有、后端无契约：API 字段选择、导入导出模板、打印模板都各自维护字段清单 | 低 |
| **P1** | Alternative Keys 收尾 | 组合键已校验但不能「按键反查单条」；多组替代键（code / 外部单号）无处声明 | 低 |
| **P2** | Lookup Filter | 值帮助只能静态过滤；「客户只显示当前区域启用记录」需前后端各写死 | 中 |
| **P2** | BPF 阶段层 | 流程引擎缺阶段，无法做阶段看板/阶段必填字段/阶段停留时长 | 中 |
| **P3** | Duplicate/MatchingRule | 数据质量能力，依赖 RecordType 稳定后再做（匹配键与类型强相关） | 中高 |
| **P3** | Access Teams / Queue / External Object / Attribute Mapping / Determination 依赖 / SLA 引擎 | 平台型能力，当前业务无强需求 | 高 |

> 初版「Workflow/Flow」「Roll-up Summary 增强」两项从差距清单移除，不再排期。

---

## 5. 详细设计：P1 差距

> **2026-11-20 状态**：§5.1 RecordType、§5.2 StatusReason 已判定**不做**（§12），本节保留为备选记录；**只有 §5.3 FieldSet、§5.4 Alternative Keys 是实施依据。**

### 5.1 RecordType（记录类型）

**语义边界**（对齐 Salesforce）：RecordType 是「同一对象的业务形态」，决定：默认类型、可用字段集、页面布局、适用校验、可选流程；记录上存一个 `record_type_id`，类型切换受校验约束。

**模型**：对象 YAML 顶层新增 `record_types`（与 `ui_view_config` 同级，`yaml_loader` 放行该键）：

```yaml
# meta/schemas/party.yaml 片段
record_types:
  - id: corporate            # 稳定标识，落库值
    name: 企业客户
    is_default: false
    field_set: corporate_fields        # 引用 field_sets（§5.3）
    page_layout: corporate_layout      # 引用 ui_view_config 变体
    validations: [require_tax_id]      # 引用已有 MetaValidation id，按类型启用
    workflow_key: corporate_onboarding # 默认流程建议；是否执行仍由 workflow 触发条件裁决
  - id: individual
    name: 个人客户
    is_default: true
    field_set: individual_fields
```

**存储**：
- 对象表新增 `record_type_id VARCHAR(64) NOT NULL DEFAULT 'default'`；未声明 `record_types` 的对象不加列（零影响）。
- 声明了 `record_types` 的对象，唯一键升级为 `(tenant_id, record_type_id, <原唯一列>)`，避免「同一 code 在不同类型下冲突」；未声明的对象保持原唯一键。
- 列的生成由 `meta/schemas/schema_generator.py` 依据 `record_types` 存在性输出，`sync_schema --check` 纳入快照。

**运行时**：
- 新增 `meta/core/record_type_resolver.py`：`resolve(meta_object, record_type_id) -> RecordType`（缺省取 `is_default`；未知类型报 `record_type_invalid`）。
- 字段可见性：`MetaField` 增加可选 `record_types: [corporate]` 过滤（空 = 全类型可用）；查询/详情接口按当前类型裁剪返回字段。
- 校验：`ActionExecutor` 在 `_validate_*` 链前按当前类型筛选启用的 validation 与必填字段（仅对该类型 field_set 内的字段强制 required）。
- 布局：`ui_config` 构建时优先取 `page_layout` 变体（复用 `variant_merge.py`）。
- **可见性唯一裁决链**（禁止各入口自行裁剪）：租户 → 数据权限 → 记录类型过滤（`MetaField.record_types`）→ 字段集（field_set）→ 页面布局排版；API、导入导出、打印候选都走同一解析结果。

**API**：
- `GET /api/v1/objects/<bo>/record-types`：类型清单（供前端切换）。
- 创建/更新：payload 可带 `record_type_id`；缺省用默认类型。类型切换校验：目标类型必填字段必须已满足，否则 `record_type_switch_blocked` 并返回缺失字段清单。
- 列表：`?record_type=corporate` 过滤；`?record_type=all` 不做过滤。

**租户与迁移**：
- 新表/新列均属租户域（`tenancy: tenant`）；`record_type_id` 随对象表租户隔离。
- 存量回填为默认类型 id（`'default'`）；快照重生成后跑 `test_tenant_classification.py` 与迁移测试。

**验收**：
1. 未声明 `record_types` 的对象：快照无新列、唯一键不变（零回归）。
2. 声明对象：两种类型可各自持有同一 code；同类型重复 code 被拒绝（`IntegrityError` → 409）。
3. 默认类型创建不带类型的记录；未知类型返回 `record_type_invalid`。
4. 类型切换缺必填字段时拒绝，且不写库。
5. 列表过滤与字段裁剪按类型生效。

### 5.2 StatusReason（状态原因）

**语义**：状态转换目标可要求原因码（D365 `statuscode`），用于「已拒绝 → 资质不符/价格过高」这类细分；原因参与审计与统计，不参与状态机主逻辑。

**模型**：`MetaStateTransition` 扩展（不改 `from_states`/`to_state` 语义）：

```yaml
state_transitions:
  - id: reject
    state_field: status
    from_states: [pending_approval]
    to_state: rejected
    reason_enum: reject_reason      # 引用 enum_types.code
    reason_required: true
```

- `reason_enum` 引用现有 `enum_types`，不新建枚举机制。
- 写入路径：`ActionExecutor` 执行 transition 时校验 `reason_code` 属于该枚举且必填；落 `audit_logs` 明细（沿用现有审计载荷扩展 `reason_code`）。
- 每条记录可选新增 `status_reason` 列（仅声明了 `reason_enum` 的对象生成），便于列表筛选。
- `status_reason` 是**审计事件的投影列**：唯一写入点是 transition 执行器（与状态同一事务），查询以列为准、追溯以 `audit_logs` 为准；禁止业务代码直写，避免列与审计两份事实不一致。

**API/UI**：transition 动作返回 `available_reasons`（枚举项）；执行动作接受 `reason_code`。前端在转换确认弹窗渲染原因下拉。

**验收**：必填缺失 → `state_reason_required`；非法原因 → `state_reason_invalid`；合法原因写入记录与审计；未声明 `reason_enum` 的旧 transition 行为不变。

### 5.3 FieldSet（字段集）— 二次研究细化（2026-11-20）

**二次研究推翻的 3 个前提**：

| 原假设 | 代码事实 | 影响 |
|---|---|---|
| 列表 API 有字段选择契约 | `bo_api.py:1294 query_bo` 直接返回整行；`parse_query_spec` 只解析分页/排序/过滤，**没有 `fields` 参数** | v1 不做 `?fields=` / `?field_set=` 投影 |
| 导出列是「各入口维护的清单」 | `import_export_service.py:2020-2033` 是全量字段 → `_should_export_field` 过滤 | 导出是 FieldSet 的第一价值点（缩窄），不是替换 |
| 打印变量有独立清单 | `print_template_service.py:105-123 derive_variables → _field_map(obj)` 也是全量字段 | 打印候选是第二价值点 |

**v1 范围（四件事，全部只读/缩窄）**：
1. 声明：对象 YAML 顶层 `field_sets`；
2. 查询：`GET /api/v1/objects/<bo>/field-sets`（供导出/打印弹窗选清单）；
3. 导出/导入模板：`options.field_set` 缩窄列；
4. 打印变量候选：`derive_variables(bo_code, field_set=None)` 缩窄候选。

**模型**：

```yaml
# meta/schemas/sales_order.yaml 片段
field_sets:
  - id: export_min
    name: 最小导出字段
    fields: [code, name, order_date]
  - id: print_header
    name: 打印抬头
    fields: [code, name, customer_id, order_date]
```

约束：
- `fields` 必须指向本对象**非 virtual** 字段（virtual 字段不参与导出/打印渲染）。
- `id` 对象内唯一、**不可改名**；废弃用 `deprecated: true`，不做「改名即新清单」。
- 未声明 `field_sets` 的对象：零行为变化。

**改动点（精确到文件）**：

| 层 | 位置 | 改动 |
|---|---|---|
| 模型 | `meta/core/models.py:1161`（`MetaObject`，`milestones` 附近） | 新增 `field_sets: List[MetaFieldSet]`，另建 `@dataclass MetaFieldSet{id, name, fields, deprecated}` |
| 解析 | `meta/core/yaml_loader.py:3406`（`parse_meta_object`） | 解析 `field_sets` 段并组装 |
| 白名单 | `meta/core/yaml_loader.py:3326-3345` | 放行 `field_sets` 顶层键（否则整段被静默丢弃） |
| 校验 | `meta/tools/lint_metamodel.py` | 字段引用存在性 + 非 virtual + id 唯一 |
| API | `meta/api/bo_api.py`（与 `/<object_type>/stage_metrics` 同级） | 新增 `GET /<object_type>/field-sets`：返回 `[{id,name,fields,deprecated}]`；未声明返回 `[]`（不是 404） |
| 导出 | `meta/services/import_export_service.py:2020-2033` | 在 `all_fields` 之后、`should_export_field` 之前插入 field_set 过滤：`all_fields = [f for f in all_fields if f.id in allowed]` |
| 打印 | `meta/services/print_template_service.py:105-123` | `derive_variables(bo_code, field_set=None)`：`_field_map` 之后按 field_set 收窄候选 |
| 导入模板 | 同导出入口（`options.field_set`） | 模板列清单与导出一致 |

**错误码**：

| 场景 | code | HTTP |
|---|---|---|
| `options.field_set` 在该对象不存在 | `field_set_unknown` | 400 |
| 加载期发现 field_set 引用不存在 / virtual 字段 | 拒绝启动（lint 输出错误清单） | — |
| 对象未声明任何 field_set 且传了 `field_set` | `field_set_unknown` | 400 |

**明确不做**：
- 不做列表/详情 API 字段投影（`?fields=`）：会牵入字段读权限、虚拟字段、关联展开三条链路，收益不抵成本。
- 不做 field_set 编辑 UI：先复用 YAML。
- 不改变打印渲染：仍是发布期 `variables_json` 快照，field_set 只影响「候选」。
- 不把 `ui_view_config` 分组迁到 field_set：UI 分组继续由 ui_config 负责。

**验收（对应测试点）**：
1. 未声明对象：导出列清单与打印候选与改造前逐列一致（快照对比）。
2. `options.field_set=export_min` → 导出列 = 声明字段 ∩ `_should_export_field` 可导出字段。
3. field_set 含越权字段 → 导出文件不含该列（`_should_export_field` 仍是最终关卡）。
4. `derive_variables(bo, 'print_header')` = 声明字段；不传时与现状一致。
5. `GET /objects/<bo>/field-sets`：声明对象返回清单，未声明返回 `[]`。

**回滚**：无表/列变更；删除顶层键即可（白名单保留无副作用）。

**风险**：

| 风险 | 缓解 |
|---|---|
| `field_sets` 与 `ui_view_config` 分组形成两个字段概念 | 文档明确分工：field_set = 非渲染清单（导出/打印候选/集成）；ui_config = 渲染分组 |
| 打印快照与 field_set 漂移 | v1 不比对；发布时把 `field_set_id` 与字段签名写入模板变量快照旁，后续可做漂移检查 |
| 导出被误当权限控制 | field_set 只缩窄、不放大；权限仍由 `_should_export_field` 与字段读权限裁决 |

### 5.4 Alternative Keys 收尾 — 二次研究细化（2026-11-20）

**二次研究结论**：
- 现状只有字段级 `business_key: bool`（`models_annotations.py:95`）；组合唯一校验在 `action_executor.py:696-774`；`business_key_service.py:41-127` 只做 `id → 展示键`（带缓存）。
- **无** `alternative_keys` 顶层键、**无**按键反查 API、**无**按键唯一索引声明（`MetaIndex` 是另一套，不承载替代键语义）。
- 结论：这是「补声明 + 扩一处校验 + 加一个端点 + 生成索引」，**不新增表**。

**模型**：

```yaml
# meta/schemas/vendor_account.yaml 片段
alternative_keys:
  - id: code
    fields: [code]
    unique: true
    lookup: true
    primary: true          # 等价于原 business_key，一个对象至多一个
  - id: external_no
    fields: [external_system, external_no]
    unique: true
    lookup: true
```

约束：
- `primary: true` 与字段级 `business_key: true` 是同一事实的两种写法；二者同时声明且不一致 → 加载期报错，禁止两份真源。
- `fields` 必须存在、非 virtual，且属于本对象。
- `unique: true` 才生成唯一索引，命名 `ux_<table>_<id>`；`lookup: true` 才暴露反查（默认 false，避免无意暴露）。
- 未声明 `alternative_keys` 的对象：沿用现有 `business_key` 校验，行为零变化。

**唯一性校验（扩展既有入口，不新增第二套实现）**：
- `_validate_business_key_uniqueness`（`action_executor.py:696-774`）改为：取 `meta_obj.alternative_keys`，为空则回退为原 `business_key` 字段集合；对每个 `unique: true` 的组执行一次 `SELECT 1 ... WHERE <组合列等值> AND id <> ?`。
- 组合键任一列为空 → 该组跳过（与现有组合键唯一语义一致）。
- 冲突返回 409，载荷 `{"code":"alternative_key_duplicate","key":"external_no","fields":[...],"values":[...]}`。

**反查端点**：

`GET /api/v1/<object_type>/lookup?<field>=<value>`

| 项 | 规则 |
|---|---|
| 路由注册位置 | 在 `/<object_type>` 与 `/<object_type>/<int:obj_id>` **之前**注册，避免 `lookup` 被当作 id |
| 参数校验 | 字段必须属于某个 `lookup: true` 的 alternative key；否则 `alternative_key_unknown` 400 |
| 无匹配 | 404 `not_found` |
| 多条命中 | 409 `lookup_ambiguous`（仅 `unique: false` 时可能出现） |
| 单条命中 | 200，返回单条（字段裁剪走现有读权限链） |
| 租户 | 必须带租户谓词（复用 `meta/core/tenant_sql_guard.py`），跨租户同 code 互不可见 |
| 权限 | 无该对象读权限 → 403 |

**索引与快照**：
- `meta/schemas/schema_generator.py` 依据 `alternative_keys[].unique` 生成唯一索引，纳入 `sync_schema --check` 快照与漂移检测。
- 存量数据可能已有重复，建索引前必须预检：`SELECT <cols>, COUNT(*) ... GROUP BY <cols> HAVING COUNT(*) > 1 LIMIT 20`；有冲突则迁移中止并列出冲突键值，**不自动删改数据**。

**明确不做**：
- 不做批量按键查询（v1 只做单条反查）。
- 不做「按键更新 / 按键删除」独立语义，仍走普通 update/delete。
- 不改现有 `business_key` 的 YAML 写法（保留兼容，仅新增 `alternative_keys`）。
- 不做跨对象联合按键（如「客户 + 单号」需跨 BO 唯一）——超出 v1。

**验收**：
1. 未声明对象：唯一校验、错误码、`BusinessKeyService` 输出与改造前一致。
2. 单键反查：命中 200 / 未命中 404。
3. 组合键反查：需给全所有列；缺列 → 400 `alternative_key_unknown`。
4. 重复写入 → 409 `alternative_key_duplicate`，载荷含 key 名与冲突值。
5. 跨租户同 code 反查互不可见。
6. `sync_schema --check` 能检出索引漂移；重复数据存在时迁移中止并列出前 20 组冲突。

**回滚**：
- 删除 YAML 段 + 回退唯一索引（`DROP INDEX`），端点保留但返回 404 `alternative_key_unknown`；校验自动回退到 `business_key`。

**风险**：

| 风险 | 缓解 |
|---|---|
| 唯一索引建在有历史重复的表上失败 | 迁移前预检 + 中止报告；不自动清洗数据 |
| `/lookup` 被 `/<int:obj_id>` 路由吞掉 | 固定段路由先注册 + 用例覆盖 `lookup` 字面量 |
| 组合键校验放大保存耗时 | 只对 `unique: true` 组校验；每对象声明数量上限（建议 ≤5） |
| 与 `business_key` 并存出现双份定义 | 加载期一致性校验（primary 与字段级 business_key 必须指向同一字段） |

---

## 6. 详细设计：P2 差距

> **2026-11-20 状态**：§6.1 Lookup Filter 已具备（移出）；§6.2 BPF 阶段层降级为「只做可视化」。本节保留为备选记录，不进入排期。

### 6.1 Lookup Filter（关联字段动态过滤）

**现状**：`value_help_providers.py` 已有静态 `value_filter` 与 `filter_by_dimension`；缺「依赖当前表单字段」的联动条件。

**模型**：对象 YAML 字段级声明：

```yaml
fields:
  - id: customer_id
    type: reference
    reference_object: customers
    lookup_filter:
      condition: "status = 'active' AND region_id = $doc.region_id"
```

**运行时**：
- 值帮助查询时把 `$doc.*` 用当前记录值替换后合并进过滤条件（复用 Formula 表达式求值与权限过滤链，不新增 DSL）。
- 后端在写入时按同一条件复核引用目标（防绕过前端）；不满足 → `lookup_filter_violated`。
- 条件中引用的字段必须在同对象可读字段内，模板校验期拦截。
- **过滤唯一管线**（禁止另写一套）：租户谓词 → 数据权限 → lookup_filter → 静态 value_filter；候选查询与写入复核必须调用同一函数，避免前后端两套口径。

**验收**：联动条件在前端候选与后端复核两侧一致；父字段为空时按「不过滤该子条件」或「返回空」需在 YAML 显式声明（默认返回空，避免越权候选）。

### 6.2 Business Process Flow（阶段层）

**现状**：流程引擎已有节点/边/任务模板，但没有「阶段」这个面向用户的投影。

**设计（不新造引擎）**：在 workflow 定义上增加阶段声明，阶段是节点的分组投影：

```yaml
# workflow.yaml 扩展（仅定义层，执行仍走 nodes/edges）
stages:
  - id: qualify
    name: 资格确认
    order: 1
    entry_condition: "status == 'new'"
    exit_condition: "is_qualified == true"
    required_fields: qualify_required          # 引用 field_set，不重复列字段
    nodes: [t_qualify_call, t_qualify_review]  # 归属节点
```

**运行时**：
- 阶段推进由节点完成状态派生（`workflow_run` 的任务完成度 → 当前阶段），不新增状态机。
- 阶段停留时长从 `workflow_run`/task 的时间戳聚合（已有 created_at/updated_at）。
- API：`GET /api/v1/workflows/<key>/runs/<id>/stages` 返回阶段列表 + 当前阶段 + 停留时长。
- 阶段必填字段在推进任务完成时校验：字段清单取 `field_set`，校验执行走 validation 引擎，不在 BPF 内另写必填判断。

**验收**：阶段按 `order` 推进；`required_fields` 未填时不能完成阶段末节点；阶段时长统计与任务时间戳一致；无 `stages` 的旧 workflow 完全不受影响。

---

## 7. P3 差距：明确暂缓

以下能力不做设计细化，只保留结论，避免进入实施排期：

| 能力 | 暂缓理由 | 前置条件 |
|---|---|---|
| Duplicate / MatchingRule | 匹配键强依赖 RecordType 与字段标准化策略；先稳定类型模型 | RecordType + FieldSet 落地 |
| Access Teams | 现有权限集 + 数据权限维度已覆盖主流共享场景 | 出现「按记录动态授权」真实需求 |
| Queue | 任务/工单分配可用 workflow 任务模板 + 角色过滤替代 | 出现大规模工单池需求 |
| External Object | 外部数据源集成有独立集成模块，不属于元模型核心 | 集成模块抽象稳定 |
| Attribute Mapping | 当前元模型无「代理结构 ↔ 内部模型」双层结构 | 引入外部标准模型（如 OData/EDI）时 |
| Determination 依赖顺序 | 现有 derivation 未出现顺序冲突 | 出现同一字段多 derivation 竞态的真实案例 |
| SLA 引擎 | workflow 级 `sla` JSON 已能标注目标时长；缺违约升级/提醒链 | 出现 SLA 违约赔付等强约束需求 |

---

## 8. 实施顺序与验收口径

**建议顺序（按依赖，不按时间估算）**：

1. **FieldSet + StatusReason**（低复杂度、无新表、可先解锁导出/打印/审计收益）
2. **Alternative Keys 收尾**（唯一索引 + lookup API，依赖租户谓词）
3. **RecordType**（依赖 FieldSet 作为字段子集契约，并需要迁移与快照重生成）
4. **Lookup Filter**（依赖字段级声明与 Formula 复用）
5. **BPF 阶段层**（依赖 workflow 定义扩展与任务时间戳）

**统一验收要求**：
- 模型改动必须同步 `meta/schemas/*.yaml` 与 `generated_schema.sql` 快照，`python -m meta.tools.sync_schema --check --against snapshot` 通过。
- 新增对象级顶层键必须登记进 `yaml_loader` 白名单，并通过 `lint_metamodel` 的引用完整性校验（见 §10.4）。
- 新增表/列必须通过 `test_tenant_classification.py`（分类齐全）与租户迁移测试（幂等、回填、EXEMPT 不变）。
- 新增 raw SQL 必须带租户谓词，`test_tenant_raw_sql_guard.py` 基线只减不增。
- 每项功能至少覆盖：单元（resolver/校验）、契约（API 三态）、回归（未声明该能力的对象零影响）。
- 测试唯一入口 `python d:\filework\test.py --file <绝对路径>`（禁 pytest）。

---

## 9. 结论

### 完备度重评（2026-11-20 二次复核）

| 维度 | 初版 | 11-19 复核 | 11-20 终评 | 说明 |
|---|---|---|---|---|
| 数据模型 | 90% | 90% | **92%** | `type_definitions` 已提供类型轴（header/line），只缺按类型裁剪字段 |
| 规则引擎 | 85% | 95% | **95%** | 流程引擎、审批策略、规则模型 M1-M8 已落地 |
| 状态管理 | 80% | 82% | **86%** | 状态机 + 状态目录 + 状态×字段矩阵已具备；原因码按决策用属性表达 |
| 业务流程 | 30% | 65% | **75%** | 有流程执行 + 里程碑链 + 状态字段策略；缺阶段看板 |
| 数据质量 | 20% | 20% | **20%** | 无重复/匹配规则（判定不做） |
| 多态支持 | 70% | 75% | **80%** | 多态关联 + 类型轴 + Case 内核 |

### 关键判断（2026-11-20 修正）

1. **平台不缺流程、不缺类型、不缺联动过滤**。真正剩下的只有两项低成本收尾：**FieldSet**（字段清单契约）与**多组替代键 + 反查**。
2. **RecordType 不应新建通用顶层键**：单据侧的类型轴已由 `type_definitions` 承载，主数据分流用独立 BO 是既成事实；真有「按类型裁剪」诉求时扩展 `type_definitions`，不另起 `record_types`。
3. **StatusReason 不做**：已有既定决策（单状态 + 原因属性 + 枚举），再造双状态层会造成两套事实。
4. **BPF 阶段层降级为可选可视化**：阶段必需的「按状态必填/只读/隐藏」已由 `MetaStateFieldPolicy` 提供，delivery 已有 `milestones`/`transitions`。
5. DuplicateRule / Access Teams / Queue / External Object / Attribute Mapping / Determination 顺序 / SLA 策略引擎**均不做**，等真实需求。

---

## 10. 设计审视：单一事实 / 能力复用 / BO 元数据驱动

### 10.1 总体判定

| 视角 | 判定 | 说明 |
|---|---|---|
| 单一事实（SSOT） | **方向成立，初稿有 6 处第二真源** | 字段清单、流程选择、状态原因、业务键、过滤条件、阶段必填；已在 §5/§6 内联修订，规则见 §10.2 |
| 能力复用 | **9 个既有引擎可复用，0 个新引擎** | 真正风险不是「缺能力」，而是实现时重复造「校验器 / 表达式 / 字段清单」 |
| BO 元数据驱动 | **模型位置正确，治理缺口在加载期** | `record_types` / `field_sets` 与对象同生命周期，放对象 YAML 顶层键正确；缺引用完整性校验与 ID 稳定性约束（§10.4） |

结论先行：这套 P1/P2 设计**不需要新增运行时引擎**，只需要把「对象元数据的派生视图」建模清楚，并强制所有入口消费同一个解析结果。凡是新增独立表、独立校验循环、独立表达式求值的方案，都视为偏离本 spec。

### 10.2 单一事实裁决（R1-R8）

| # | 事实 | 唯一真源 | 只读投影 / 别名 | 禁止 |
|---|---|---|---|---|
| R1 | 命名字段子集 | 对象 YAML `field_sets` | UI 分组、导出模板列、打印候选均引用 field_set id | 各入口维护自己的字段清单 |
| R2 | 字段可见性 | 单一裁决链：租户 → 数据权限 → 记录类型 → 字段集 → 布局 | API / 导入导出 / 打印消费解析结果 | 任一入口单独裁剪字段 |
| R3 | 流程适用性 | workflow 触发条件 | `record_type.workflow_key` 仅作默认建议 | 记录类型绑定即强制执行 |
| R4 | 状态原因 | `audit_logs` 事件 | `status_reason` 列（执行器同事务写入的投影） | 业务代码直写列、绕过审计 |
| R5 | 业务键 / 替代键 | `alternative_keys` | `business_key` 映射为 `primary: true` 的语法糖 | 第二套唯一性校验实现 |
| R6 | 关联过滤 | `lookup_filter` + 单一过滤管线 | 值帮助候选、写入复核共用同一函数 | 前后端各写一份条件 |
| R7 | 阶段必填字段 | `field_set` + validation 引擎 | BPF 只声明引用 | BPF 内自写必填判断 |
| R8 | 配置引用有效性 | YAML 加载期校验 | — | 运行时静默降级 / 缺配置即忽略 |

### 10.3 能力复用矩阵

| 需求 | 复用组件 | 禁止新造 |
|---|---|---|
| 业务键唯一性校验 | `action_executor._validate_business_key_uniqueness`（扩展为按组遍历） | 新 SQL 唯一性查询 |
| 条件 / 表达式求值 | 现有 Formula / 规则表达式引擎 | 新表达式解析器（lookup_filter、BPF stage 条件共用） |
| 原因码字典 | `enum_types` / `enum_values` | 新枚举表 |
| 状态流转 | `MetaStateTransition` + ActionExecutor | 新状态机 |
| 字段裁剪与越权防护 | 数据权限链 + 字段读权限 | 在业务服务里 if 判断字段 |
| 布局变体 | `ui_config` + `variant_merge.py` | 记录类型自带一套布局渲染 |
| 流程执行 | `workflow_store` / `workflow_engine` / `workflow_trigger` | 阶段层另起执行器 |
| 租户边界 | `tenant_sql_guard` / 租户上下文（见租户 spec T2/T3） | 手写 tenant_id 谓词 |
| 模型落地 | `schema_generator` + `sync_schema` 快照 + `lint_metamodel` | 手改 `generated_schema.sql` |
| 审计 | `audit_service`（扩展 reason_code 字段） | 另建原因流水表 |

### 10.4 BO 元数据驱动：缺口与要求

1. **顶层键白名单**：新增 `record_types` / `field_sets` / `alternative_keys`（对象级）与 `lookup_filter`（字段级）必须在 `meta/core/yaml_loader.py` 的放行键集合（约 L3326）中登记，否则整段配置被静默丢弃。
2. **加载期引用完整性**（`meta/tools/lint_metamodel.py` 扩展，失败即拒绝启动）：
   - `record_types[].field_set / page_layout / validations / workflow_key` 必须存在；
   - `field_sets[].fields`、`alternative_keys[].fields` 必须指向本对象非 virtual 字段；
   - `lookup_filter.condition` 引用的 `$doc.*` 字段必须存在且可读；
   - 同一对象内 `record_types[].id`、`field_sets[].id` 不得重复，且必须有且仅有一个 `is_default`。
3. **ID 稳定性**：`record_type.id` / `field_set.id` 落库或跨文件引用，**不可改名**；废弃用 `deprecated: true` + 数据迁移，不允许「改名即新类型」。
4. **解析入口唯一**：对象加载后由元数据注册表提供 `record_type_resolver` / `field_set_resolver`；API、导出、打印只调用 resolver，不各自回读 YAML，也不出现字段名硬编码分支。
5. **版本与租户**：P1 的这类配置随对象 YAML 发布，快照纳入版本库，不做租户级覆盖；未来若需租户差异，新增 tenant-scoped 配置表，YAML 作为平台默认层（0），合并语义复用属性定义的「平台层 + 租户层、租户优先」，而不是复制一份 YAML。
6. **快照与漂移**：`record_type_id` 列、替代键唯一索引由 `schema_generator` 生成并纳入 `sync_schema --check`；打印模板的 `variables_signature` 需扩展到 field_set，字段集变更可被漂移检查发现。

### 10.5 本次审视对前文的修订

- §5.1：`workflow_key` 改为「默认建议」，新增可见性唯一裁决链。
- §5.2：`status_reason` 明确为审计投影列。
- §5.3：`field_sets` 明确为命名字段子集唯一真源，其余入口只引用。
- §5.4：`business_key` 降级为主替代键语法糖，唯一校验单入口。
- §6.1：新增过滤唯一管线（租户 → 权限 → lookup_filter → 静态过滤）。
- §6.2：阶段必填改为引用 field_set，校验走 validation。
- §8：新增顶层键白名单 + `lint_metamodel` 引用完整性为验收前置。

### 10.6 剩余风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 记录类型引入复合唯一键 | 存量表需重建唯一索引 | 先在 1-2 个对象试点，复用租户迁移的 12 步重建逻辑 |
| 打印快照与 field_set 漂移 | 发布后字段集变更不生效 | 扩展 `variables_signature` 比对 field_set，发布期提示 |
| `variant_merge` 与记录类型布局优先级 | 两处都可能改字段可见性 | 明确 page_layout 只排版、不裁剪；裁剪只走 R2 裁决链 |
| 阶段 API 与现有 workflow API 重叠 | 两套 run 查询口径 | 阶段接口只做投影读，写操作仍走 workflow API |

---

## 11. 最新实现复核（2026-11-20）

**背景**：初版与 11-19 复核都基于「检索 meta/ 是否出现某个键名」的浅层判断，容易把「换名实现的同一能力」判成缺失。本节按 2026-06→11 的真实提交与代码重新取证，结论分四态：**有 / 部分有（换名） / 无 / 无但已决策不做**。

**这五个月实际建了什么**（`git log --since=2026-06-01` 抽样）：规则模型 M1-M8、消息/通知平台、审批策略、打印平台、统一交付 T2-T14、平台 Case 内核（v316）、租户收口 T3/T7、统一异步作业、集成模块、迁移平台。**没有任何一条提交在建设 RecordType / FieldSet / DuplicateRule**。

### 11.1 逐项取证

| # | 能力 | 11-19 结论 | 11-20 复核 | 关键证据 |
|---|---|---|---|---|
| 1 | Lookup Filter（关联联动过滤） | ⚠️ 部分（只有静态过滤） | ✅ **有（结论作废）** | `meta/core/models_value_help.py:8-11` `ValueHelpParameterBinding{local_field,target_field,constant}`；`:22-32` `CascadeSelectConfig{parent_field,child_field,cascade_source}`；`:88-101` `enabled_condition / exclude_self`；`:82-84` `write_scope_policy / scope_group / scope_inherit_from`；运行期消费 `meta/core/yaml_loader.py:663`、`meta/core/ui_config/value_help_formatter.py:52-59`；真实使用 `meta/schemas/address.yaml:149/194/241/288`、`items.yaml:470`、`vendor_account.yaml:229`、`tax_code.yaml:139`、`service_module.yaml:215/241/506/556`、`business_object.yaml:299/325/351` 等 30+ 处 |
| 2 | RecordType | ❌ 无 | ⚠️ **部分有（换名 `type_definitions`）** | `meta/migrations/v110__type_definitions.py`（唯一索引 `(scope_bo, level, code)`，`level ∈ {header, line}`）；`v174/v177/v264/v273/v280/v288/v294/v296/v298/v302/v304` 持续为 sales_quotation / purchase_order / vendor_invoice / receipt / delivery / sales_contract / purchase_contract / project 增类型；只读视图 `meta/schemas/document_type.yaml:16-30`、`line_type.yaml:14-203`（`FROM type_definitions`）；`line_type_assignment.yaml` 做类型→默认行类型；`meta/core/interceptors/type_definition_guard_interceptor.py` 做删除守卫；`document_type.yaml:284` `milestone_flow` 做类型→里程碑链。**缺**：按类型的字段可见性 / 校验启用 / 布局分叉 |
| 3 | StatusReason | ❌ 无 | ❌ 无，但 **已决策不做** | `meta/core/models.py:338-362` `MetaStateTransition` 仍只有 `state_field/from_states/to_state/action_ref/allowed_roles/validation_expression/preconditions`，无 reason；`docs/specs/spec-state-semantics-2026-11-17.md` D-SU-12「本期不做 on_hold；未来用单状态 + `hold_reason`」、TBD-2「不新增状态，用 `close_scope`/`close_reason`」、TBD-3「单一 on_hold + `hold_reason` 枚举」 |
| 4 | FieldSet | ❌ 无 | ❌ **仍无** | `meta/` 全目录 `field_sets` 零命中；`meta/tools/sync_schema.py:167-171` 的 `field_set` 只是局部变量名（`set(fields)`），与本能力无关 |
| 5 | BPF 阶段层 | ❌ 无 | ⚠️ **部分有** | `meta/core/models.py:601-618` `MetaMilestone{id,stage,label,reached_at_field,evidence}` / `MetaTransition{from_state,to_state,action}`；顶层键白名单 `meta/core/yaml_loader.py:3341` 放行 `milestones`/`transitions`；`MetaObject.milestones/transitions`（`models.py:1321-1322`）；`MetaStateFieldPolicy`（`:588-597`）已提供按状态的 `readonly/required/hidden`。**缺**：阶段看板、停留时长投影 |
| 6 | Alternative Keys | ⚠️ 部分 | ⚠️ **仍部分，缺口不变** | `meta/core/models_annotations.py:95` 只有字段级 `business_key: bool`；组合唯一校验 `meta/core/action_executor.py:696-774`；`meta/services/business_key_service.py:41-127` 只做 `id → 展示键`。无 `alternative_keys` 顶层键、无按键反查 API |
| 7 | Duplicate / MatchingRule | ❌ 无 | ❌ **仍无** | `meta/` 无匹配模型/服务；`meta/schemas/generated_schema.sql` 无对应表（仅 `rate_records` 的无关索引名命中） |
| 8 | Access Teams / Queue / External Object / Attribute Mapping / Determination 顺序 / SLA 引擎 | ❌ 无 | ❌ **仍无** | 无模型与执行器。**但** `meta/migrations/v316__platform_case_kernel.py` + `meta/services/case_service.py` 已提供工单类内核（类型/动作/生命周期），可替代 Queue 的核心场景 |
| 9 | 汇总 / 业务键 / 审批 / 工作流 | — | ✅ 与 11-19 一致 | 见 §2 证据索引，本轮抽样复验无回退 |

### 11.2 为什么上一版会误判

| 误判 | 根因 | 纠正方式 |
|---|---|---|
| Lookup Filter「无」 | 只按 `lookup_filter` 这个键名检索，未查 `parameter_bindings` / `cascade_select` 这套既有语法 | 检索时必须按「语义」而非「对标产品命名」 |
| RecordType「无」 | 只检索 `record_type*`，未意识到 `type_definitions` 就是本平台的类型轴 | 以 `scope_bo + level + code` 为特征检索 |
| BPF「无」 | 只在 `workflow.yaml` 找 `stage`，未看对象级 `milestones` 与 `MetaStateFieldPolicy` | 阶段能力有两个来源：里程碑链（对象级）与状态字段矩阵 |

---

## 12. 价值判定（做 / 不做 / 降级）

判定口径：**有真实业务对象在使用 + 现有替代方案成本高于新增成本** 才做；否则不做。

### 12.1 结论表

| 项 | 判定 | 理由（业务视角） | 复用 / 替代 | 若做的范围 |
|---|---|---|---|---|
| **FieldSet** | ✅ **做（P2）** | 导出列、打印变量、API `fields` 三处各自维护字段清单，字段改名时漏改导致导出缺列；这是**已发生**的维护成本，不是假设 | 复用 `ui_config` 分组语义与 `fields` 参数解析，不新建引擎 | 仅 §5.3：顶层 `field_sets` + `?field_set=` + 导出/打印候选引用 |
| **Alternative Keys 收尾** | ✅ **做（P2）** | 外部单号 / 条码反查是真实集成场景（现有 `business_key_service` 只能 id→展示键）；一次反查要业务方自己写查询 | 复用 `_validate_business_key_uniqueness` 扩展为按组遍历 + 租户谓词 | 仅 §5.4：`alternative_keys` 顶层键 + `GET /<bo>/lookup` 三态 |
| RecordType 通用层 | ❌ **不做** | 单据类型已由 `type_definitions` 覆盖（至少 8 个对象在用）；主数据分流已用独立 BO（`customer_account` / `vendor_account`），迁移成本远高于收益 | 真需要「按类型裁剪字段」时，给 `type_definitions` 加 `field_policy`，不新建 `record_types` 顶层键 | — |
| StatusReason | ❌ **不做** | 已有既定决策：原因用属性 + `enum_types` 表达；审计 `reason_code`（`action_executor.py` 全链路）已覆盖「为什么改」 | `hold_reason` / `close_reason` 属性 + 枚举 | — |
| Lookup Filter | ✅ **移出清单** | 已具备且已在 30+ 字段使用 | `parameter_bindings` / `cascade_select` / `enabled_condition` | — |
| BPF 通用阶段层 | ⚠️ **降级：只做可视化，不做模型** | 阶段必需的「按状态必填/只读/隐藏」已由 `MetaStateFieldPolicy` 提供；delivery 已有里程碑链。缺的只是看板 | `milestones` + `transitions` + `state_field_policies` | 仅在明确要看板时，加只读投影 API |
| Duplicate / MatchingRule | ❌ **不做** | 无真实数据质量诉求；匹配键强依赖类型与字段标准化，早期做易返工 | 唯一索引 + 业务校验规则 | — |
| Access Teams | ❌ **不做** | 权限集 + 数据权限维度已覆盖 | 现有权限模型 | — |
| Queue | ❌ **不做** | 工单池需求由 Case 内核承接 | `case_service` + Case 动作/生命周期 | — |
| External Object | ❌ **不做** | 外部数据源走独立集成模块 | `meta/services/integration_*` | — |
| Attribute Mapping | ❌ **不做** | 当前无「代理结构 ↔ 内部模型」双层结构 | 集成模块映射 | — |
| Determination 依赖顺序 | ❌ **不做** | 未出现同字段多 derivation 竞态 | `MetaDefaultRule` 的 `priority` + 分组 first-match | — |
| SLA 策略引擎 | ❌ **不做** | workflow 级 `sla` JSON 已能标注目标时长 | 现有 `sla` 配置 + 通知规则 | — |

### 12.2 最终排期

| 顺序 | 项 | 依据章节 | 验收要点 |
|---|---|---|---|
| 1 | FieldSet | §5.3 | 三处入口（API / 导出 / 打印候选）字段清单同源；越权字段被裁剪；未声明对象零影响 |
| 2 | Alternative Keys 收尾 | §5.4 | 单键/组合键反查三态；跨租户隔离；重复写入按组拒绝 |

两项均**不新增表、不新增运行时引擎**，只增加顶层键与解析入口；`yaml_loader` 白名单登记 + `lint_metamodel` 引用校验按 §10.4 执行。

### 12.3 二次研究对范围的修正（2026-11-20）

| 项 | 二次研究前的口径 | 修正后口径 | 原因 |
|---|---|---|---|
| FieldSet | 含「API 字段选择契约」（`?field_set=`） | **去掉 API 投影**，只做声明 + 元数据查询 + 导出/导入列 + 打印候选 | 列表 API 无 `fields` 参数，新增投影要牵入字段读权限/虚拟字段/关联展开三条链路，收益不抵成本 |
| Alternative Keys | 「补顶层键 + lookup API」 | 增加**唯一索引生成 + 存量重复预检 + 路由顺序约束** | 组合键要真正防重必须落到 DB 唯一索引；存量数据可能已重复 |
| BPF 阶段层 | 「只做可视化」 | 进一步确认：停留时长端点已存在（`bo_api.py:2186` `/stage_metrics` → `manage_api`），看板可直接消费 | 无需新增后端能力 |

**二次研究后的两项工作量判断**（不估算时间，只标相对量级）：

- FieldSet：**低于**原估（去掉投影，只剩 4 个消费点，全部为缩窄逻辑）。
- Alternative Keys：**略高于**原估（新增索引生成与重复预检，但仍无表结构变更）。

**共同前置**：两项都必须先登记 `yaml_loader` 顶层键白名单，并接入 `lint_metamodel`；否则配置会被静默丢弃或引用错误无法在启动期暴露。

### 12.4 与既有 spec 的关系

- 本文件的 FieldSet / Alternative Keys 若实施，属**平台元数据契约增强**，与 `spec-platform-metadata-completeness-2026-11-17.md`（完备性校验）互补：后者保证「声明不漂移」，前者新增「可被复用的字段子集声明」。
- 不再另立 `record_types` / `status_reasons` 类 spec；相关诉求并入 `type_definitions` 扩展讨论。

---

## 13. 采用范围与单一事实审查（2026-11-20）

### 13.1 盘点口径

- `meta/schemas/*.yaml` 中 **80 个 BO 声明了 `business_key`**、**80 个 BO 配了 `import_export`**——说明「能导出」是通用能力，不等于「需要字段集」。
- 全库 **只有 1 个外部标识字段**：`items.yaml:755 barcode`（`nullable: true`, `searchable: true`）。**`external_no` / `external_system` 字段 0 命中**。
- 打印模板以 `bo_code + type_code` 接入（`print_template.yaml:29-34`），实际模板集中在单据类对象。

结论：两项能力都必须**按 BO 显式声明**，禁止全局默认；把「80 个都能用」当成「80 个都需要」是本次审查否掉的第一个误判。

### 13.2 FieldSet 采用清单

| 层级 | BO | 理由 | 建议声明 |
|---|---|---|---|
| **A（先做）** | sales_order / sales_quotation / sales_contract | 字段多、导出与打印都高频，列清单最容易漂移 | `export_full` / `export_min` / `print_header` / `print_line` |
| **A** | purchase_order / purchase_contract / requisition | 同上，采购侧对外单据 | 同上（按对象实际字段裁剪） |
| **A** | delivery / purchase_receipt_delivery / customer_invoice | 物流与开票单据，导出给客户/供应商 | `export_min` / `print_header` |
| **A** | fulfillment_order | 履约单，导出与对账 | `export_min` |
| **B（同批可选）** | items / customer_account / vendor_account / party | 主数据批量导入导出，字段多且常改 | `import_min` / `export_min` |
| **B** | project / batches / serial_number | 项目与批次/序列号台账，导出用于外部核对 | `export_min` |
| **C（暂不）** | inventory_count / inventory_adjustment / internal_transfer_delivery / rate_table / calc_result | 当前导出为全量即可，无对外列契约 | — |
| **不采用** | enum_type / permission_set / menu / domain / number_sequence / key_schema 等系统配置类 | 导出不是业务动作；声明只会增加维护面 | — |

判定规则（新增 BO 时用）：
1. 该 BO 有**打印模板**，或
2. 该 BO 的导出文件**交给外部**（客户/供应商/财务/物流），或
3. 该 BO 有**≥3 个不同用途**的字段集合需求（列表、导出、打印、集成）
满足任意一条才声明 `field_sets`；否则不声明。

### 13.3 Alternative Keys 采用清单

| 层级 | BO | 键 | 依据 | 说明 |
|---|---|---|---|---|
| **A（先做）** | items | `barcode`（单键，`unique: true`, `lookup: true`） | `items.yaml:755` 已存在字段 | 扫码/外部系统按条码取物料；条码可空，唯一性仅对非空值生效 |
| **A** | items / party | `code`（单键，`unique: true`, `lookup: true`, `primary: true`） | 均为 `code` 业务键 | 价值不在「新增键」，而在**DB 唯一索引 + 按键反查**；`business_key` 标记转为别名 |
| **A** | sales_quotation / sales_contract / purchase_order / purchase_contract / requisition / delivery / customer_invoice | 各单据的实际单号字段：`quote_no` / `contract_no` / `order_no` / `contract_no` / `requisition_no` / `delivery_no` / `invoice_no`（均 `unique: true`, `lookup: true`） | 单据号本身就是 `business_key`，键名不是 `code` | 外部系统/客服按单号直达单据；`sales_order` 因并发改动本批未声明 |
| **不做** | customer_account / vendor_account | — | 两对象**没有 `code` 字段**（身份是 `relation_id`，与 `party_relation` 1:1） | 原文误记为「均为 code 业务键」，已按字段清单核实 |
| **B（待字段确认）** | batches / serial_number | 批次号 / 序列号（单键） | 需确认实际字段名与唯一性 | 确认后再声明，不预置 |
| **不做** | 其余 BO | — | 无外部标识、无按键直达场景 | 维持现状 |

**外部单号类替代键暂不采用**：`external_no` / `external_system` 在全库 0 命中，说明「外部系统单号」目前只是设想；等集成模块真正落字段后再按同一语法声明，不需要改模型。

**条码特别注意**：`barcode` 可空，唯一索引必须允许 NULL 重复（部分索引/过滤索引），否则同一物料无条码时会互相冲突。

### 13.4 单一事实审查：2 处误判、3 处成立、1 处新发现

**先纠正本文件上一轮的两处误判**（避免把不存在的问题写进实施项）：

| 误判 | 实际事实 | 证据 |
|---|---|---|
| 「业务键有两个属性源」 | 只有 1 个来源：`field.semantics.business_key`。`MetaField` 没有 `business_key` 属性；`models_annotations.py:95` 属于 `SemanticAnnotation` | `action_executor.py:698-704`、`yaml_loader.py:460-463`、`models.py:1471-1489` |
| 「唯一性校验没有租户谓词」 | 租户谓词由适配层统一注入：`sql_adapters._tenant_rewrite_sql → rewrite_sql(mode)`，业务 SQL 不重复写 | `sql_adapters.py:213-238`、`tenancy.py:266-276`（Pool 模式共用主库） |

**成立的 3 处 + 新发现 1 处**：

| # | 双真源 | 现状证据 | 风险 | 规范 |
|---|---|---|---|---|
| S1 | 身份/唯一语义有 **3 处声明**：`semantics.business_key`、`import_export.conflict_key`、待新增 `alternative_keys` | `conflict_key` 在 30+ schema 声明（`user.yaml:510`、`version.yaml:79` 的 `"product_id,name"`、`enum_value.yaml:28`），但**引擎不读**：`version.yaml:476-477` 注释、`meta/migrations/fix_version_unique_index.py:11-12` 用手工迁移兜底 | 声明了联合唯一却不生效；`version` 已因此出现实际缺陷 | 三处归一到同一解析器；`conflict_key` 降级为「导入冲突覆盖项」，未声明时回退 primary 替代键；加载期校验其字段存在 |
| S2 | 唯一性只有应用层 `SELECT`，**无 DB 唯一索引**；租户谓词在 SQL 重写层，索引不会被重写 | `action_executor.py:732-757` 只拼 `version_id` 条件；`fix_version_unique_index.py` 说明索引需手工补 | 并发写入可绕过应用层校验；索引若不显式带 `tenant_id`，跨租户会撞键 | DB 唯一索引为最终事实；Pool 模式下索引列必须为 `(tenant_id, <键列>)`；应用层只负责报错文案 |
| S3 | 字段清单四处来源 | `ui_view_config` 列/分区、导出 `_should_export_field`（`import_export_service.py:2020-2033`）、打印 `_field_map`（`print_template_service.py:105-123`）、导入模板 | 新增 `field_sets` 会变成第五处；列改名时四处不同步 | `field_sets` 只承载**非渲染**清单；渲染列仍归 `ui_view_config`；声明了 field_set 的 BO，导出/打印候选/导入模板必须引用它 |
| S4 | 打印变量：快照 vs 实时 | `variables_json` 发布期冻结（`print_template_service.py`） | 渲染时改用实时 field_set，已发布模板会「悄悄变样」 | **渲染以快照为准**；field_set 只影响「候选」与发布期生成 |
| S5 | 反查路径 vs 常规读取 | 新增 `/lookup` 若直接写 SQL，会成为第二条读取链 | 绕过字段读权限、数据权限、租户谓词 | `/lookup` 复用同一读权限链与租户重写；返回体走与详情接口相同的字段裁剪函数 |

### 13.5 规范条目（R9-R13）

| # | 事实 | 唯一真源 | 禁止 |
|---|---|---|---|
| R9 | 身份语义（业务键 / 替代键 / 导入冲突键） | `alternative_keys`（含 `primary`）+ 单一解析器；`conflict_key` 仅作导入覆盖项 | 三处各自维护、各写一套唯一校验 |
| R10 | 唯一性裁决 | DB 唯一索引，列集合 `(tenant_id, <键列>)` | 只靠应用层 `SELECT` 判重就当唯一；索引不带 `tenant_id` |
| R11 | 非渲染字段清单 | `field_sets` | 导出/打印/导入各自再写一份字段数组 |
| R12 | 渲染列与分组 | `ui_view_config` | 用 `field_sets` 承载列表列/表单分区 |
| R13 | 按键反查读取 | 复用详情读取链（权限 + 租户重写 + 字段裁剪） | 为 `/lookup` 单独写 SQL 与裁剪逻辑 |

### 13.6 落地顺序（按单一事实风险排序）

1. **先归一身份语义（S1）+ 补索引（S2）**：
   - 建立单一解析器，统一读取 `alternative_keys` / `semantics.business_key` / `conflict_key`，并规定优先级（`alternative_keys` → `business_key` → `conflict_key`）；
   - 为已声明 `conflict_key` 的 30+ 对象补齐唯一索引 `(tenant_id, <键列>)`，建索引前先跑重复预检；
   - 这一步本身就能修掉「`conflict_key` 声明了却不生效」的存量缺陷。
2. **做 Alternative Keys A 组**：items.barcode + 9 个编码/单号反查（`items.code`、`party.code` 与 7 个单据号；`customer_account` / `vendor_account` 无 `code` 字段、`sales_order` 并发改动，本批不声明）；每加一个 BO 同时生成索引并预检。
3. **做 FieldSet A 组**：8 个单据类，先 `export_min` 与 `print_header`，验证「导出列 = 声明 ∩ 可导出」。
4. **B 组按需求增量声明**；C 组与系统配置类不声明。

---

## 附：外部依据

- Salesforce DuplicateRule（重复规则 = 匹配规则 + 动作，匹配字段变更才触发）：[Object Reference](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_duplicaterule.htm)、[Metadata API](https://developer.salesforce.com/docs/atlas.en-us.api_meta.meta/api_meta/meta_duplicaterule.htm)
- Dynamics 365 业务流程：定义存于 workflow 实体、阶段存于 processstage，阶段含步骤与推进条件：[Work with business process flows using code](https://learn.microsoft.com/dynamics365/customerengagement/on-premises/developer/model-business-process-flows)、[Customize business process flows](https://learn.microsoft.com/dynamics365/sales/customize-business-process-flows)
- SAP BOPF：Alternative Key / Determination 语义参考项目内初版分析（`/BOBF/IF_FRW_DETERMINATION` 官方接口文档）
