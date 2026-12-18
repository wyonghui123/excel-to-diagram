# 头部产品规则模型研究（聚焦模型构件、语义与组合）

> 日期：2026-12-18｜类型：竞品 / 产品设计研究（规则模型视角）
> 关联：`research-rule-config-head-products-2026-12-16.md`（规则生命周期与执行治理）、`spec-rule-model-2026-11-10.md`、`spec-rule-model-scope-2026-12-03.md`、`research-platform-modeling-head-products-2026-11-21.md`
> 研究范围：与 12-16 的"配置生命周期 / 发布治理"研究互补，本文只看**规则模型本身**：事实/本体模型、条件表达、规则集与命中语义、决策输出与动作、复用与组合、解释与模拟、AI 辅助建模。
> 方法：先以当前代码与声明盘点我方规则模型基线，再对照 DMN/Camunda、Pega、IBM ODM、Salesforce BRE、SAP BRF+、Oracle Intelligent Advisor、Workday、Palantir Foundry 等产品的官方文档与公开资料，最后给出我方可落地的模型演进建议。证据等级：官方文档=P0，权威二手=P1，无法交叉证实的标注「未证实」。

---

## 0. 结论摘要

1. **头部产品的规则模型不是"条件配置"，而是五层结构：事实/本体 → 表达 → 决策逻辑 → 决策服务/组合 → 动作与解释。** DMN 的 DRD+BKM、ODM 的 BOM+ruleflow+decision service、Pega 的 decision rules+strategy、Salesforce BRE 的 expression set+decision table+matrix、BRF+ 的 expression+ruleset+function+package，都是同一骨架的不同实现。
2. **模型语义显式化是成熟度的分水岭。** 头部产品把命中策略（unique/any/first/priority/collect）、规则顺序、冲突处理、决策输出契约写进模型，而不是藏在 SQL `ORDER BY` 或服务代码里；`unique` 还能在建模期直接拒绝重叠规则。我方已显式化 `hit_policy=first/all/unique`、固定 `order_by`、`combine_mode=any/all`，这是正确起点；下一步应补"语义重叠检查下界"和决策聚合能力，而非只增加规则类型。
3. **"决策输出"与"副作用动作"分离，是我方已经领先一般配置化产品的点，应保持。** 头部产品普遍区分 decision result 与 process/flow 的后续动作；我方已有 6 类 `RuleDecision`、7 个封闭处置动作词、统一 dispatcher 和 hold 幂等语义。不要再把规则直接写成任意副作用脚本，而应继续扩大"类型化决策结果 + 封闭动作矩阵"。
4. **事实/本体层（BOM/Ontology）决定规则模型上限。** ODM 用 BOM、Palantir 用 Ontology、Oracle IA 用实体/关系和时序推理、Pega 用 Clipboard/Property；我方 BO schema（字段、关联、状态机、单据流、度量/锚点）天然是事实模型底座，但条件表达式、度量、安全原子（`exists` / `edge_consumed`）尚未收口为统一"事实/谓词层"，存在条件方言分裂风险。
5. **复用与组合是下一阶段最大结构缺口。** 头部产品有"命名决策 / 决策服务 / 规则包 / 函数 / 决策表"可被多处调用并独立版本化；我方规则主要内嵌在对象 YAML 中，虽有 `rule_key`、规则 ID/别名、规则目录和配置发布，但仍是"按对象平铺执行"（flat `RuleEngine.execute_rules`），`rule_chain` 是零生产调用的实验实现。正确方向不是造通用推理机，而是增加"命名决策 + 轻量决策编排"叠在现有平铺引擎上。
6. **决策表与表达式集是头部产品共同的"业务可读中间层"。** Salesforce BRE 提供 expression set / decision matrix / decision table；BRF+ 提供 decision table/tree/formula；DMN 用 FEEL+decision table；Oracle IA 用 Word/Excel 自然语言规则。我方有结构化条件和配置规则（`config_rule` 面向结构约束），但通用业务规则还缺"决策表/表达式集 → 编译到现有 RuleDecision"的建模层。
7. **解释与模拟应视为模型契约，而不是附加接口。** BRF+ tracing、ODM debug/trace、DMN 测试、Oracle IA 访谈推演、Salesforce 测试部署都是模型一等能力；我方已有 `RuleExplainer`（4 场景统一 8 字段信封）、`/simulate`、`rule_dry_run`（5 类载体不落库），但"已接入场景/载体不完全"（部分场景仍 `not_instrumented`，解释仅覆盖 default/permission/state_transition/approval），需要把"每个决策可解释、可试算、可回放"作为模型验收条件。
8. **AI 时代的差异化不是让 AI 替代规则引擎，而是"规则模型作为确定性执行与护栏层"。** 头部方向是自然语言/知识捕获 → 可测试的决策模型 → 审批发布（Oracle IA 的自然语言政策模型、Pega 2026 对业务专家参与决策的强调）；我方 YAML+元数据门禁+解释/模拟正好是 AI 生成规则的校验与护栏层，建议做"AI 提议 → validate/simulate/explain → 人审批 → 发布"，禁止 AI 直接改 active 规则。
9. **差异化定位建议：不做 DMN/ODM 的全功能复刻，走"本体优先 + 动作闭环 + 声明式治理"的企业规则模型。** 三个护城河：① BO 本体（单据/状态/流/取号/主数据）与事实层同源；② 类型化决策 + 封闭处置矩阵 + hold/approval/state guard 的业务闭环；③ 元数据即代码（YAML）+ fail-closed 校验 + 可解释/试算/审计，适合作为 AI 与低代码的统一规则底座。

---

## 1. "规则模型"的评价框架

把"规则模型"拆成 6 个层次，后文按此对比：

| 层 | 关注点 | 典型问题 |
|---|---|---|
| L0 事实/本体 | 规则作用对象、字段类型、关系、派生属性/度量、外部事实 | 规则里的 `order.amount` 从哪来？跨对象如何查？时序/生效期如何表达？ |
| L1 条件表达 | 条件语法、逻辑组合、空值/集合/比较、函数与聚合 | 是决策表、表达式、自然语言，还是嵌套条件树？OR/括号支持到哪？ |
| L2 规则集/决策逻辑 | 多条规则如何组织、命中策略、排序、冲突与重叠 | first/any/priority/unique/collect？冲突在建模期还是运行期发现？ |
| L3 决策组合/复用 | 命名决策、决策服务、依赖图/决策流、跨流程复用 | 同一个"信用评分/审批阈值"如何被多个单据复用？决策如何依赖子决策？ |
| L4 输出与动作 | 决策结果类型、动作/副作用、事务与幂等 | 输出是 bool、typed decision 还是任意脚本？阻断/挂起/路由如何统一？ |
| L5 解释与测试 | explain/trace、模拟/试算、测试覆盖、回放 | 为什么命中/为什么没命中？改一条规则会影响哪些场景？ |

头部产品在 L0–L5 各有偏重，但共同趋势是：**L2 语义显式化、L3 命名复用、L4 决策与动作分离、L5 可解释可模拟**。

---

## 2. 我方规则模型基线（2026-12-18）

> 说明：当前工作区有并发 WIP（schema 约 580+，2026-12-16 研究记录为 540；`meta/schemas/.rule_ids_snapshot.json` 登记 1,503 项 ID）。以下以代码/声明事实为准，不把并发未提交 schema 计入结论。

### 2.1 已有模型能力

| 层 | 当前能力 | 证据（代码/声明） |
|---|---|---|
| L0 事实/本体 | BO schema 提供字段、关联、状态机、单据流、取号、审批、动作；派生度量/锚点/数量限制；安全原子 `exists(object_id, {...})`、`edge_consumed(source_bo, key_field, value, pool)` 走元数据白名单与租户隔离 | `meta/schemas/*.yaml`；`meta/core/rule_atoms.py`；`rule_declaration_validator.py`（`METRIC_DEFINITION_INVALID` / `RULE_ANCHOR_INVALID` / `RULE_QUANTITY_LIMIT_INVALID`） |
| L1 条件表达 | 结构化条件（审批策略为单向 AND，多条件列表）；通用 `ConditionEvaluator` 支持比较/逻辑/`in`/`self.`/`parent.` 安全表达式；`condition_converter` 兼容旧 `field op value`（含 IN/LIKE/IS NULL，不支持 OR/嵌套括号）；公式函数白名单（`exists`/`edge_consumed` 等）；`rule_predicate` 统一比较与 explain（fixed `field/op/expected/actual/passed`） | `rule_predicate.py`、`condition_evaluator.py`、`condition_converter.py`、`rule_atoms.py`、`document_approval_service.py`（R2：不做 OR 分组） |
| L2 规则集/命中 | `MetaRule` 治理字段：`rule_key/version/effective_from/effective_to/priority/disposition/hit_policy/order_by/dry_run`；命中策略封闭词表 `first/all/unique`；`order_by` 唯一真源 `[priority DESC, effective_from DESC, id DESC]`；`unique` 加载期检查重叠；多 key 度量聚合 `combine_mode=any/all`（全部求值不短路） | `rule_hit_policy.py`、`rule_declaration_validator.py`（`RULE_HIT_POLICY_INVALID/UNSUPPORTED`、`RULE_OVERLAP`、`RULE_COMBINE_MODE_INVALID`）、`rule_combine_mode.py`、`spec-rule-model-2026-11-10.md` |
| L3 复用/组合 | 稳定 `rule_key` + 规则 ID slug/`previous_ids` 别名/retired 快照；规则目录聚合多载体（bo_yaml/validation、control_parameter、line_type、doc_flow、approval；state_machine/numbering 暂标 `not_instrumented`）；规则配置 draft→validated→publish→rollback + `audit_logs`；`RuleProvider` 统一读取入口（当前透传 YAML，预留在线上配置） | `rule_ids.py`、`rule_catalog_service.py`、`rule_config_publish_service.py`、`rule_provider.py` |
| L4 输出/动作 | 类型化决策：`ValidationDecision`、`ApprovalRequirement`、`AssignmentDecision`、`DefaultDecision`、`StateGuardDecision`、`IntegrationRouteDecision`；7 处置动作封闭词表 `block/warn_ack/hold/route/notify/default/lock`；`rule_type × action` 矩阵；`RuleDispatcher` 单一分派入口；`RuleHoldService` active 唯一索引幂等 | `rule_decisions.py`、`rule_action_matrix.py`、`rule_dispatcher.py`、`rule_hold_service.py` |
| L5 解释/测试 | `RuleExplainer` 统一 8 字段信封（default/permission/state_transition/approval）；`rule_dry_run` 纯快照试算，不落库/不写序列/不投事件（状态迁移、字段校验、删除判定、取号预览、审批谓词、字段策略）；`rule_simulate_service` 缓存 30s，control_parameter/line_type/integration_route 完整候选集；`RuleTraceService` 按 record_id 推导其余场景 | `rule_explainer.py`、`rule_dry_run.py`、`rule_simulate_service.py`、`rule_catalog_service.py` |

### 2.2 当前模型缺口（从建模角度，不重复生命周期治理）

1. **条件方言不统一**：审批仅 AND，`condition_evaluator` 支持 OR/not/parent，`condition_converter` 支持另一套运算符且不支持 OR/括号；新规则类型容易再复制一套比较逻辑。需要统一条件 AST（至少统一到 `rule_predicate` 语义 + 明确是否支持 OR/分组）。
2. **决策资产不可独立复用**：规则主要是对象 YAML 的 `rules` 数组，跨对象/跨流程复用靠复制；没有"命名决策/决策服务"或决策依赖；`rule_chain` 被明确标注为实验实现、零生产调用，且与 flat 引擎有已记录分叉。
3. **缺通用决策表建模层**：`config_rule` 只服务 `item_structure` 配置约束（require/bind/exclude/negate/default/condition），不是跨 BO 的通用业务规则决策表；业务人员无法用矩阵/回溯/表达式集建模审批阈值、费率、分档规则。
4. **重叠检查仅文本相等下界**：`unique` 只识别条件文本归一相等，不识别 `>100` vs `>=100`，也不区分生效期；必须明确"lint 下界 + 人工评审/测试覆盖"边界，或做可判定的区间/枚举覆盖静态检查。
5. **解释/模拟覆盖不均**：`RuleExplainer` 仅 4 个场景；`rule_catalog_service` 对 `state_machine/numbering` 标注 `not_instrumented`；`rule_simulate_service` 仅 3 类完整，其余需 `record_id/data` 走 trace；没有从规则声明自动生成模型覆盖/测试用例。
6. **场景命中语义命名碰撞**：`rule_hit_policy` 的 `first/all/unique` 与 `rule_scenarios` 的跟踪/选择策略词表存在历史同名不同义，已在 spec 标注但模型层未彻底收口（trace_policy vs selection_hit_policy）。
7. **无时序推理与决策版本模型**：规则有 `effective_from/effective_to`，但目标是单时点记录；不像 Oracle IA 支持 temporal logic / 跨实体推理，也没有决策模型版本与生效期快照（历史单据只能用当前规则解释，除非审批快照类特例）。

---

## 3. 头部产品深读（规则模型视角）

### 3.1 Camunda 8 / DMN 1.7 / FEEL

- **模型定位**：开放标准决策模型，把决策从流程（BPMN）中剥离，强调决策可独立定义、测试、部署、复用。[cite:1][cite:4]
- **核心构件**：
  - Decision Requirements Graph（DRG）/ DRD：决策、输入数据、决策之间的依赖关系，支持多级决策组合（一个决策输出作为另一个决策输入）。[cite:1][cite:4]
  - Decision Table：输入列/输出列/规则行，**Hit Policy** 显式声明：Unique、Any、First、Priority、Collect（可配 SUM/MIN/MAX/COUNT 等聚合）。[cite:1][cite:2]
  - FEEL 表达式、BKM（业务知识模型）、Decision Service 作为可复用决策组件。
- **对我方启示**：
  - 头部把"决策"作为一等实体、DRD 支持依赖组合，而不是把规则埋在对象声明里；但 DRD 的完整实现成本高，我方不必复刻，可先做"决策服务命名 + 依赖元数据"。
  - Hit Policy 可解释且可由验证器检查；我方 `unique` 建模期阻断方向一致，但只检查文本相等，需要补语义重叠下界。
  - 可借鉴"决策表是投影/编译目标"：同一份规则模型既可编辑 decision table 也可导出 FEEL/DMN，而不是再造第二执行引擎。

### 3.2 Pega Platform Decision Management

- **模型定位**：业务专家可参与的企业级决策与智能编排平台；规则、策略、预测/自适应模型、Next-Best-Action 统一在决策资产中。[cite:8][cite:9]
- **核心构件**：
  - Decision rules（决策规则）、Decision tables（表）、Decision trees（树）；同一逻辑可在不同场景按需要选 table/tree，但二者支持场景不完全等价（部分配置如矩阵式审批只支持 decision table）。[cite:8][cite:9]
  - Strategies / 决策策略做组合与优先级；预测/自适应模型作为决策组件；2026 年公开资料强调业务专家参与决策生命周期与安全上线（AI 时代决策治理）。[cite:10]
- **对我方启示**：
  - "规则 → 决策表/树 → 策略组合 → 决策服务"是完整产品化路径；我方已有类型化决策与动作矩阵，缺"表/树/策略"的可视建模层。
  - 决策表与决策树不是二选一：业务按"矩阵枚举"与"嵌套判断"分场景选择，但底层都应落到同一决策输出契约。
  - 策略组合与优先级对我方"多规则命中/多 key 聚合"有参考价值：组合层应声明冲突策略，不能依赖遍历顺序。

### 3.3 IBM Operational Decision Manager（ODM）

- **模型定位**：专业规则引擎/决策自动化平台，强调业务规则与决策服务在企业流程中的独立部署与治理。
- **核心构件**：
  - BOM（Business Object Model）：把领域对象映射成规则语言可操作的词汇，规则不直接面向数据库字段。[cite:2][cite:3]
  - Decision Table：条件列/动作列，支持大规则集表格化；Ruleflow：用规则任务和逻辑连线编排验证/资格/评分等规则阶段；Decision Service 对外暴露决策入口。[cite:2][cite:3]
  - 执行追踪/调试（Decision Server 调试、trace），Decision Center 管理规则版本/部署。
- **对我方启示**：
  - BOM 与我方 BO schema 的定位高度相似：本体是规则的词汇层，不是附属文档；我方应把"字段/度量/原子"正式定义为规则事实模型，避免规则绕过 BO 元数据直接写 SQL。
  - Ruleflow 是"决策步骤编排"而非通用推理链；我方若要补组合，应该做这种显式、可观察的决策流，而不是复活隐式规则链 `rule_chain`。

### 3.4 Salesforce Business Rules Engine（BRE）

- **模型定位**：把规则做成 Salesforce 平台元数据对象（Metadata API 可部署），并在低代码流程中调用。
- **核心构件**：
  - Expression Sets、Decision Matrices、Decision Tables（查表/DM 两类 lookup tables），用于复杂查找、计算与规则输出；决策表按行匹配并可配置 first-match / all-match 模式（后者见二手资料，标 `[MAJORITY]`/待复核）。[cite:5][cite:7]
  - 作为 Flow 的 Action 集成；Metadata API 暴露 `DecisionTable` 类型，支持声明式部署和版本管理。[cite:6]
- **对我方启示**：
  - 元数据化规则资产（XML/YAML/Metadata）与流程调用分离，是 Salesforce 能规模化治理的核心；我方 YAML 路线同向，应坚持"规则声明是可 diff/可校验/可发布元数据"。
  - 表达式集/决策矩阵/决策表三种抽象分别对应"计算表达式 / 二维 lookup / 规则矩阵"，可映射为我方 `derived metric` / `config_rule` / 通用 decision table 三种能力，不宜混为一个万能结构。
  - 决策表命中模式必须是模型属性而不是服务隐藏逻辑。

### 3.5 SAP BRF+（Business Rule Framework plus）

- **模型定位**：SAP 应用内嵌的规则框架，以可重用函数和包的形式承载规则并随传输请求交付。
- **核心构件**：
  - 分层表达式体系：Decision Table、Decision Tree、Formula、Function Call、Table Operation 等表达式类型；Ruleset 是一组规则集合；Function 作为对外可调用决策单元；Package 组织并传输。[cite:11][cite:12]
  - 支持模拟、trace、代码生成/ABAP 集成（公开教程资料多，具体版本能力需复核）。
- **对我方启示**：
  - BRF+ 的"小表达式原语组合"比 ODM 更接近我方可控范围：先定义最小原语集（条件树、决策表、公式/计算、函数调用），再组合成函数/决策服务；不需要一次性覆盖所有表达式类型。
  - Package/函数边界与我方规则目录/发布目标有对应关系；模型层应支持"同一决策被多单据/流程引用"。

### 3.6 Oracle Intelligent Advisor（原 Oracle Policy Automation）

- **模型定位**：面向政策/资格/福利/合规等领域的**自然语言规则建模**与交互式访谈。
- **核心构件**：
  - 在 Word/Excel 中用自然语言编写规则；Policy Modeling 支持复杂规则，包括跨实体关系推理与时序逻辑（temporal logic）。[cite:13][cite:14]
  - 数据模型基于实体（Entity）、关系与属性，规则函数支持实体实例推理（如 `InferInstance` 等）；模型自动生成问答访谈，解释结论依据。[cite:13]
- **对我方启示**：
  - 自然语言/Excel 规则适用于政策复杂但业务专家不写代码的场景；代价是需要强实体/关系语义和确定性推理配套。
  - 我方规则模型短期不必做通用推理机，但可借鉴"实体-关系-时序"的表达：把单据日期、生效期、跨对象关系作为一等事实；同时为 AI 生成规则提供"自然语言 → 结构化规则"的中间层。
  - 解释（为何符合/不符合政策）是模型输出的一部分，而不是调试工具。

### 3.7 Workday（条件规则 / 计算字段 / 审批条件）

- **模型定位**：企业 HCM/财务套件内嵌的声明式规则配置，强调可复用与按生效日期配置。
- **核心构件**：
  - 审批条件（Approval Criteria）：配置审批规则运行的条件类型与条件组合（如字段变更、IF 条件）。[cite:16]
  - 计算字段（Calculated Field）与资格条件（Eligibility，如 Pay Component Eligibility 的多条件行）作为业务事实/派生值来源。[cite:15][cite:17]
  - 条件规则/计算字段可在多个 BPF、审批、报表中复用（公开资料分散；通用架构结论 `[MAJORITY]`，具体对象命名随版本变化）。
- **对我方启示**：
  - "条件规则 + 计算字段 + 生效期"是 HR/财务域的高频模型；我方 `derived metric`、`effective_from`、审批策略条件已有对应，但跨对象复用与生效日期快照还不完整。
  - 审批条件不应成为孤立语法：同一条件语义应能用于校验、字段可见性、路由、审批，即统一条件 AST 的直接动机。

### 3.8 Palantir Foundry（Ontology + Action Rules）

- **模型定位**：以 Ontology（对象/链接/动作）为事实与操作中心，规则用于约束动作提交、校验与派生/动作逻辑。
- **核心构件**：
  - Action Types 的 Submission Criteria：由条件（conditions）与操作符（operators）组合/嵌套，只有全部满足才允许提交；与权限独立，每个 action type 有独立提交条件。[cite:18]
  - Ontology Rules / 派生属性用于修改或约束 Ontology 元素（官方文档有规则章节；公开细节有限，标 `[SINGLE-SOURCE]`）。[cite:19]
- **对我方启示**：
  - "动作提交前置条件"与我方 BO 校验/审批/状态守卫高度同构；Palantir 把规则直接绑在 ontology 动作边界上，保证写路径统一。
  - 我方优势是规则不止于 action guard，还覆盖状态机、单据流、取号、审批、路由；但需要统一"动作边界校验入口"，避免服务层绕过。
  - 跨对象关系查询（Ontology link traversal）应成为事实层能力，而不是每条规则自定义 SQL。

### 3.9 其他平台（简述）

- **ServiceNow**：Condition Builder / Decision Builder、Flow Designer、Business Rules 等把条件与决策嵌入平台流程；强在 IT 服务流程与表单条件，规则模型与平台记录/流程耦合。
- **Odoo**：Python `@api.constrains`、domain 过滤、Automation Rules；代码即规则，灵活但缺少模型化治理、独立版本与业务人员可读性；反证了我方声明式 + fail-closed 的价值。
- **用友 / 金蝶（参考 12-16 研究）**：用友四类扩展与统一元数据、金蝶 KDDM 元数据/流程可配置开关，代表国内 ERP 的"元数据驱动 + 分层扩展"路线；规则模型的差异主要在扩展覆盖边界（哪些可改、哪些锁定）而非表达式新奇。

---

## 4. 横向对比矩阵

图例：✔ 较强 / ◐ 部分或需产品模块 / ○ 弱或非核心。基于公开文档与产品定位，非许可证级功能清单；Workday/ServiceNow 等细节随版本，标注为定位级判断。

### 4.1 建模构件

| 维度 | 我方（Meta 规则模型） | Camunda/DMN | Pega | IBM ODM | Salesforce BRE | SAP BRF+ | Oracle IA | Palantir Foundry | Workday |
|---|---|---|---|---|---|---|---|---|---|
| 事实/本体模型 | ✔ BO schema + 字段/关联/状态/流 | ◐ 输入数据/BKM | ✔ Clipboard/Property | ✔ BOM | ◐ Salesforce objects/custom metadata | ◐ Data objects/Context | ✔ 实体/关系/时序 | ✔ Ontology objects/links | ◐ 业务对象+计算字段 |
| 条件表达式 | ◐ 多种方言并存 | ✔ FEEL | ✔ 规则/表达式 | ✔ 规则语言/表达式 | ✔ 公式/表达式集 | ✔ 公式/表达式 | ✔ 自然语言+函数 | ◐ submission criteria/算子 | ✔ 条件组合/行级条件 |
| 决策表/矩阵 | ○ 仅 config_rule 专用 | ✔ Decision Table | ✔ Decision Table | ✔ Decision Table | ✔ Decision Table/Matrix | ✔ Decision Table | ◐ 规则表/Excel | ◐ 结构化动作条件 | ◐ 条件行/资格表 |
| 决策树 | ○ | ◐ FEEL/表外实现 | ✔ Decision Tree | ◐ 规则流/表 | ○ | ✔ Decision Tree | ◐ 规则分组 | ○ | ○ |
| 决策流/编排 | ◐ 审批/路由流程；rule_chain 实验 | ✔ DRD/BPMN | ✔ Strategy | ✔ Ruleflow | ◐ Flow 调用 | ◐ Ruleset/Function 调用 | ◐ 访谈流程 | ◐ Action 流程 | ◐ BPF |
| 命中策略/冲突 | ◐ first/all/unique，文本重叠 | ✔ U/A/F/P/C/R | ◐ 策略/优先级 | ◐ 表优先级/ruleflow | ◐ first/all（二手） | ◐ 规则集顺序/优先级 | ◐ 规则分组/推理 | ◐ 条件全部满足 | ◐ 条件组合/首命中 |
| 类型化决策输出 | ✔ 6 类 Decision | ✔ 输出类型/FEEL | ✔ 决策结果 | ✔ 决策服务返回 | ✔ 字段输出/JSON | ✔ 结果/上下文 | ✔ 属性结论 | ◐ 动作/参数结果 | ◐ 计算字段/审批结果 |
| 动作/副作用分离 | ✔ 7 处置动作封闭矩阵 | ◐ 流程后续 | ◐ 活动/流程 | ◐ ruleflow 后动作 | ◐ Flow 后续 | ◐ 函数/Action | ◐ 建议/流程 | ✔ Submission→Action | ◐ BPF 后续 |

### 4.2 复用、解释与演进

| 维度 | 我方 | Camunda/DMN | Pega | IBM ODM | Salesforce BRE | SAP BRF+ | Oracle IA | Palantir | Workday |
|---|---|---|---|---|---|---|---|---|---|
| 命名决策/决策服务 | ○ 规则 key/目录但按对象平铺 | ✔ Decision/Service | ✔ Decision/Strategy | ✔ Decision Service | ✔ BRE 组件 | ✔ Function/Package | ✔ Policy Model | ◐ Action 前置条件 | ◐ 可复用条件/计算字段 |
| 跨规则复用 | ◐ 同载体遍历；跨对象需复制 | ✔ DRD | ✔ | ✔ | ✔ | ✔ | ✔ | ◐ | ✔ |
| 规则级版本/生效期 | ◐ rule_key/version/effective_from；资产复用弱 | ◐ 部署版本+生效期 | ✔ | ✔ | ✔ Metadata API | ✔ Transport | ✔ 模型版本 | ◐ 动作版本 | ✔ 生效日期配置 |
| 建模期冲突检查 | ◐ 仅文本相等 unique | ✔ Unique/A 可查 | ◐ | ✔ 静态分析 | ◐ | ◐ | ◐ | ○ | ○ |
| Explain/追溯 | ◐ 4 场景 8 字段；覆盖不全 | ✔ 决策审计/测试 | ✔ 决策分析 | ✔ Debug/Trace | ◐ 调试/测试 | ✔ Trace/Simulate | ✔ 推演解释 | ◐ 审计 | ◐ 调试 |
| Dry-run/模拟 | ✔ 5 载体快照试算 + 3 场景完整候选 | ✔ 测试/模拟 | ✔ | ✔ 仿真 | ◐ 预览/测试 | ✔ 模拟 | ✔ 访谈试算 | ◐ 预览 | ◐ 预览 |
| 业务可读建模 UX | ○ 主要是 YAML/配置中心 | ◐ Modeler+表 | ✔ 业务友好 | ◐ 业务规则中心 | ✔ 低代码 | ✔ 表达式编辑器 | ✔ Word/Excel 自然语言 | ◐ 操作条件 UI | ✔ 配置向导 |
| AI/自然语言建模 | ○ 未接入 | ◐ FEEL/模型生成辅助 | ✔ AI decisioning（2026） | ◐ 规则辅助 | ◐ 平台 AI/Flow | ◐ 需复核 | ✔ 自然语言规则 | ◐ 平台侧 | ◐ 平台侧 |

### 4.3 定位图（2×2）

- 横轴：**决策模型深度**（是否具备表/图/优先级/组合等显式决策建模）
- 纵轴：**本体与动作闭环**（事实本体与业务动作/流程/状态闭环）

| 象限 | 特征 | 代表 |
|---|---|---|
| 高本体+高决策深度 | 企业级决策与动作闭环 | Pega、IBM ODM、BRF+（在 SAP 域内） |
| 高本体+中决策深度 | 本体/动作强，决策表与决策组合相对轻 | Palantir Foundry、我方当前（可补决策表层） |
| 中本体+高决策深度 | 决策建模标准强，事实模型由外部/流程提供 | Camunda/DMN |
| 中本体+中决策深度 | 平台内嵌、规则与业务对象/流程同层 | Salesforce BRE、Workday、ServiceNow、Oracle IA（自然语言方向） |

**定位结论**：我方当前处在"高本体/动作闭环 + 中低决策建模深度"象限，向上补决策表/命名决策/组合的性价比，高于去追 DMN/ODM 的全表达式体系。差异化应是"BO 本体 + 单据生命周期/处置闭环 + 声明式治理"，而非单纯做规则引擎。

---

## 5. 从规则模型角度的 8 条结构性洞察

1. **建模能力不是看规则类型数量，而是看 L0–L5 是否闭环。** 我方类型覆盖已很广（校验/状态/审批/路由/默认/锁定/取号/删除/单据流）；接下来的边际收益在"事实层统一、决策表、复用组合、覆盖完整的解释"。
2. **语义必须声明在模型上，不能藏在服务里。** `hit_policy`/`order_by`/`combine_mode`/`unique` 是正确方向；下一步要把"审批取首条"、场景 trace 策略、字段策略等所有隐式命中语义显式化，消除同名不同义。
3. **条件表达式应统一 AST，而不是让各载体各自实现。** 目前审批 AND、`condition_evaluator` OR/logic、`condition_converter` 旧语法、公式函数白名单并存；应统一为一份可校验的条件 AST，运行时和解释器共用，避免新规则类型复制比较/空值/类型转换逻辑。
4. **事实/谓词层是本体与规则之间的桥。** `derived metric`、`rule_predicate`、`exists`/`edge_consumed` 已具备雏形；应正式定义"事实（字段/度量/安全原子）→ 谓词"契约，禁止规则内裸 SQL，保持租户/权限/类型语义。
5. **决策输出与动作分离是我方护城河，不能回退。** 头部产品普遍把 decision 与 process action 分开；我方 6 类 Decision + 7 处置动作 + dispatcher + hold 幂等已形成业务闭环；继续扩展应加新 Decision 类型/动作时走注册表，不要允许规则直接执行脚本。
6. **复用要"轻量命名决策 + 显式依赖"，不要走隐式规则链。** `rule_chain` 是实验代码且有分叉，禁止直接扶正；可借鉴 ODM Ruleflow/DMN DRD 的显式结构，做以 `rule_key` 为粒度的命名决策和简单依赖，先服务审批/校验/路由复用，不做全量推理。
7. **决策表是业务可读性的关键缺口。** Salesforce/BRF+/DMN/Pega 全部把决策表作为业务专家入口；我方可以把决策表作为"编辑/展示投影 + 编译产物"，最终落到现有 `RuleDecision`/dispatcher，不引入第二套执行语义。
8. **AI 是模型消费者，不是模型本身。** 头部趋势是自然语言捕获/AI 提议 + 确定性执行/解释/审批；我方应提供 schema 驱动字段选择、规则/决策表生成候选、validate/simulate/explain 报告，AI 永远不能绕过门禁直接发布 active 规则。

---

## 6. 建议路线图（规则模型视角）

> 与 12-16 研究的三期路线兼容：12-16 侧重生命周期/执行治理；本节聚焦模型层，不重复其发布/传输/旁路治理项。

### P0：模型契约与语义收口
1. **定义《规则模型契约》文档 + 加载期校验**：把 L0–L5 写成唯一契约：事实（字段/度量/安全原子）、条件 AST、RuleSet（hit_policy/order_by/combine_mode）、Decision 类型、Disposition、Explain 信封；所有载体（YAML rules、approval、doc_flow、control_parameter、line_type、config_rule、integration_route）必须映射到同一契约。
2. **统一条件 AST 与解释**：合并 `rule_predicate` / `condition_evaluator` / `condition_converter` 的条件求值与 explain；明确支持 AND/OR/括号/IN/LIKE/空值/类型转换的边界；审批多条件是否放开 OR 分组需要单独 spec 决策，而不是各服务自行支持。
3. **命中语义显式化与收口**：把 `rule_scenarios` 的 trace/selection 策略与 `rule_hit_policy` 命名/值域拆清（`trace_policy` vs `selection_hit_policy`）；补 `RULE_HIT_POLICY_UNSUPPORTED` 的加载期校验（非选择型规则禁止声明 first/unique）；`unique` 重叠检查增加语义下界（数值区间/枚举/生效期重叠提示）并明确"lint 不替代人工评审"。
4. **补齐解释/模拟覆盖面**：每个 `rule_catalog_service` 载体至少声明 instrumented 级别与 explain 入口；`state_machine`/`numbering` 不再长期 `not_instrumented`；`RuleExplainer` 覆盖所有 Decision 类型；模拟结果固定返回"候选集 + 命中 + 解释 + 未命中原因"。

### P1：决策表与复用组合
5. **通用决策表模型（编译到现有引擎）**：定义业务决策表 schema/元数据（输入条件列、输出 Decision/Disposition、命中策略、生效期、owner、rule_key），支持二维矩阵与分档；运行时编译/物化为现有 `MetaRule`/`RuleDecision`/dispatcher，禁止第二套求值实现；规则中心增加决策表视图与行列编辑/试算。
6. **命名决策/决策服务（轻量）**：允许把一组规则/决策表注册为 `decision_key`（可基于 rule_key 前缀），在审批、校验、状态守卫、路由中被引用；依赖只允许显式声明（DAG，禁止环），执行仍由 flat 引擎按决策顺序串行完成；提供依赖查询/影响面基础 API。
7. **事实/谓词目录**：从 BO schema 自动生成可用字段/度量/安全原子目录供条件构建器与规则校验使用；规则只能引用目录内事实，复杂跨对象查询通过受控原子（如 `exists`/`edge_consumed`）扩展，扩展需白名单+测试。
8. **模型测试与覆盖**：从规则声明/决策表行生成测试基线（边界值/命中/未命中/重叠），纳入 `test.py`/门禁；规则中心展示未覆盖规则/分支与冲突提示；若保留 `rule_chain` 实验实现，继续禁止生产调用，直到完成语义对齐清单。

### P2：时序、AI 与标准互操作
9. **生效期/时序模型**：明确规则决策按单时点还是期间生效；对历史单据的解释采用快照/生效期版本（优先复用审批快照模式），而非仅依赖当前规则重放；如需跨期/时序推理，先做领域 spec 再扩表达式。
10. **AI 辅助建模管线**：自然语言/样例 → 生成规则/决策表候选 diff（基于 BO schema 与规则目录）→ 自动 validate/simulate/explain → 人工审批 → draft→publish；AI 输出只进 draft，不可直接 active；将规则模型作为 AI agent 的 guardrail/工具边界。
11. **标准互操作（按需）**：如客户要求 DMN/FEEL 兼容，可先做"决策表/输入输出列 → DMN XML"导入导出映射验证，不承诺全 DMN 语义；保持 YAML/元数据为 SSOT。

### 不建议做（避免过度工程）
- 不做通用前向/后向推理机、不完整实现 DMN DRD/FEEL 全集、不复刻 BRF+ 全表达式目录；这些超出当前企业单据/流程规则主干，维护成本高。
- 不把实验性 `rule_chain` 直接扶正为新执行内核；继续以 flat `RuleEngine.execute_rules` 为语义基准，避免双轨分叉。
- 不让规则直接写 SQL/任意脚本/任意副作用；所有动作经 Decision + Disposition + dispatcher/端口。
- 不让 AI 直接修改 active 规则或绕过门禁发布。

---

## 7. 对我方核心场景的直接落点

| 场景 | 现有模型 | 规则模型视角的下一步 |
|---|---|---|
| 校验（validation） | 结构化条件 + `ValidationDecision` + block/warn_ack | 统一条件 AST；把验证规则纳入决策表/测试生成；补齐 explain 覆盖所有校验载体 |
| 审批（approval） | 策略条件（AND）+ priority/effective_from + `ApprovalRequirement`；提交快照 | 明确 hit_policy/order_by；放开 OR 需决策；用命名决策复用审批阈值；补审批策略重叠静态提示 |
| 状态守卫（state_transition） | states/transitions + `StateGuardDecision` | 状态迁移条件复用统一谓词/度量；explain 覆盖终态/孤儿检查；与字段策略统一字段事实来源 |
| 默认/计算（default/derived） | `DefaultDecision`、derived metric、formula atoms | 决策表/表达式集作为业务可读投影；度量目录 schema 驱动；计算依赖可视化 |
| 路由/集成（rule/integration_route） | `IntegrationRouteDecision` + simulate 完整候选 | 决策表管理路由矩阵；模拟展示候选/命中/未命中原因；与事件契约校验联动 |
| 配置规则（config_rule） | item_structure 专用规则 + 求解器 | 保持专用域模型，不强行并入通用决策表；共享条件 AST/explain 契约即可 |

---

## 8. 证据局限与待复核

1. 外部产品功能随版本/许可证/模块变化，本文按公开资料截至 2026-12-18 的产品定位总结；Workday 条件规则对象命名、ServiceNow Decision Builder 细节、Salesforce BRE all-match 细节属二手或版本敏感，需采购/试用前复核。
2. Oracle IA 的"自然语言规则"适用于特定政策建模场景，不能直接等同于通用业务规则引擎；借鉴的是建模范式与解释模型。
3. 我方基线统计受并发 WIP 影响（schema 约 580+），规则模型能力结论以核心代码与已提交声明为准；12-16 研究中的 540 schema 资产统计未在本篇重复计入。
4. 本篇为产品设计研究，不构成采购/合规建议；若进入平台选型或引入 DMN/ODM 兼容，请另做许可证、性能与迁移成本评估。

---

## 参考来源

### 外部来源
- [cite:1] Camunda DMN Tutorial（DRD、Decision Table、hit policy）: https://www.camunda.com/dmn/
- [cite:2] IBM Operational Decision Manager 文档（decision table / ruleflow / decision service，PDF）: https://www.ibm.com/docs/en/SSQP76_9.0.0/pdf/odm-9.0.0-documentation.pdf
- [cite:3] IBM Operational Decision Manager 8.5 Decision Center 教程（decision table 条件列/动作列）: https://www.ibm.com/docs/SSQP76_8.5.0/com.ibm.wodm.dcenter.bu.rules/pdf/wodm_dcenter_bu_rules_gs_ibmbook.pdf
- [cite:4] OMG Decision Model and Notation (DMN) 1.7 Beta 1（DRG/DRD 规范）: https://www.omg.org/spec/DMN/1.7/Beta1/PDF
- [cite:5] Salesforce Business Rules Engine（expression sets / decision matrices / decision tables）: https://developer.salesforce.com/docs/atlas.en-us.262.0.industries_reference.meta/industries_reference/business_rules_engine.htm
- [cite:6] Salesforce Metadata API DecisionTable: https://developer.salesforce.com/docs/atlas.en-us.264.0.api_meta.meta/api_meta/meta_decisiontable.htm
- [cite:7] Salesforce Decision Table first-match / all-match 说明（第三方，二手）: https://salesforcedictionary.com/terms/decision-table
- [cite:8] Pega Academy: Using Decision tables and Decision trees: https://academy.pega.com/challenge/using-decision-tables-and-decision-trees/v3
- [cite:9] Pega Academy: Decision tree or Decision table: https://academy.pega.com/topic/decision-tree-or-decision-table/v5
- [cite:10] PegaWorld 2026: AI Decisioning in an Agentic World（业务专家参与决策治理）: https://www.pega.com/it/insights/resources/pegaworld-2026-ai-decisioning-agentic-world-what-it-really-takes-ai-act
- [cite:11] SAP BRF+ 概述（第三方，二手）: https://mdpgroup.com/en/blog/what-is-sap-brf/
- [cite:12] SAP Insider BRFplus ruleset/function/expression（二手）: https://sapinsider.org/how-to-set-up-and-implement-user-defaults-in-sap-access-control-10-0/
- [cite:13] Oracle Intelligent Advisor Policy Modeling 规则函数（实体/关系/InferInstance）: http://docs.oracle.com/en/cloud/saas/intelligent-advisor/using-policy-modeling/Content/Guides/Use_Intelligent_Advisor/Use_Policy_Modeling/Work_with_rules/Function_references/FunctionReference.en-US.html
- [cite:14] Oracle Intelligent Advisor Policy Modeling 入门（Word/Excel 自然语言规则、时序/跨实体）: http://docs.oracle.com/en/cloud/saas/intelligent-advisor/using-policy-modeling/Content/Guides/Get_started_with_Policy_Modeling.htm
- [cite:15] Workday: Concept: Pay Component Eligibility: https://doc.workday.com/admin-guide/en-us/payroll/earnings-deductions-and-other-calculations/concepts-earnings-and-deductions/concept--pay-component-eligibility.html
- [cite:16] Workday: Create Approval Criteria: https://doc.workday.com/admin-guide/en-us/vndly-documentation/workflow-approvals/create-approval-criteria.html?toc=6.2
- [cite:17] Workday Peakon: Concept: Worker Eligibility（calculations/custom criteria）: https://doc.workday.com/peakon/en-us/workday-peakon-employee-voice/integrations/workday-integration/concept--worker-eligibility.html
- [cite:18] Palantir Foundry Action Types: Submission criteria: https://palantirfoundation.org/docs/foundry/action-types/submission-criteria
- [cite:19] Palantir Foundry Action Types: Rules（日文官方文档）: https://www.palantir.com/docs/jp/foundry/action-types/rules

### 内部关联文档与代码基线
- `docs/specs/research-rule-config-head-products-2026-12-16.md`
- `docs/specs/spec-rule-model-2026-11-10.md`
- `docs/specs/spec-rule-model-scope-2026-12-03.md`
- `meta/core/rule_predicate.py`、`rule_hit_policy.py`、`rule_decisions.py`、`rule_action_matrix.py`、`rule_dispatcher.py`、`rule_explainer.py`、`rule_dry_run.py`、`rule_atoms.py`、`rule_chain.py`、`rule_ids.py`
- `meta/services/rule_catalog_service.py`、`rule_config_publish_service.py`、`rule_simulate_service.py`、`rule_hold_service.py`、`document_approval_service.py`
