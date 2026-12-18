# Spec：规则模型演进（模型契约 · 条件 AST · 决策表 · 命名决策）

> 版本：v1.0（M1–M6 已落码 2026-12-18）｜ 日期：2026-12-18
> 关联：[头部产品规则模型研究](./research-rule-model-head-products-2026-12-18.md)、[规则模型 Spec](./spec-rule-model-2026-11-10.md)、[规则模型适用范围](./spec-rule-model-scope-2026-12-03.md)、[规则配置头部产品研究](./research-rule-config-head-products-2026-12-16.md)
> 原则：复用现有 flat `RuleEngine`、`rule_predicate`、`rule_hit_policy`、`RuleDecision`、`RuleDispatcher`、`RuleExplainer`；不新增第二套求值引擎；不扶正实验性 `rule_chain`。

---

## 0. 实现契约摘要（执行期只读本节）

| 里程碑 | 交付 | 关键契约 | 验收 |
|---|---|---|---|
| M1（P0） | 模型契约 + 条件 AST 归一 | 不新建平行词表模块：`rule_predicate`（统一 atom/group/not 归一/求值/explain/运算符白名单）为条件唯一 owner；`rule_decisions` 补 `DECISION_TYPES` 注册；契约测试 + 文档作为跨模块校验；可选 facade 仅 re-export 且禁止被 owner 反向 import | 条件求值/explain 对 approval、structured rules/决策表行同源；未知运算符/字段加载期报错；legacy 字符串表达式保留既有 `ExpressionEvaluator` 适配边界 |
| M2（P0） | 命中语义与重叠检查 | `rule_hit_policy` 保持 `first/all/unique`，`order_by` 唯一真源；新增 `rule_overlap_check.py`（精确重叠 ERROR 保持，语义疑似重叠 WARNING） | >100 vs >=100、区间/枚举/生效期重叠可检出；`rule_scenarios` 的 `trace_policy`/`selection_hit_policy` 无残留旧字段 |
| M3（P0） | 解释/模拟覆盖收口 | 所有 `rule_scenarios.SCENARIOS` / `rule_catalog_service` 载体声明解释与模拟能力；覆盖所有 `RuleDecision` 类型 | 场景枚举测试断言每个场景/载体有 handler 或显式 `unsupported(reason)`；无静默 `not_instrumented` 伪数据 |
| M4（P1） | 通用决策表模型 | 新增 BO schema `decision_table` + `decision_table_entry`；`decision_table_compiler` 编译为现有 `RuleDecision`/dispatcher；不新增执行引擎 | MVP 支持 validation/default/integration_route；行条件复用规范 AST（canonical JSON，审计可 diff、禁 SQL 过滤）；行序固定 `seq ASC, id ASC`；无新 `order_by` 词表；first/all/unique 命中；试算/解释给出候选行、命中行、输出 |
| M5（P1） | 命名决策与显式依赖 | 新增 BO schema `decision_definition` + 子表 `decision_dependency`（不用 `depends_on` JSON）；`decision_definition` 用显式 `source_kind/source_table_code/source_object_id/source_rule_type/source_rule_key_prefix` 列替代多态字符串；显式 DAG、环检测、`decisions.<key>.<field>` 事实路径 | 依赖按拓扑序执行；缺依赖/环/未知 key 加载期失败；可反查依赖关系；发布失效缓存；禁止隐式链 |
| M6（P1） | 事实/谓词目录与模型审计 | 事实目录从 BO schema 派生；`meta/tools/rule_model_audit.py` 输出重叠/覆盖/测试向量报告 | 条件构建器/校验只能引用目录内事实；审计报告可作为门禁/验收证据；不自动改 active 规则 |
| P2（Future） | 生效期快照 / AI 辅助建模 / DMN 互操作 | 另立 spec；AI 只能写 draft 并经 validate/simulate/explain/人工审批 | 不在本 spec 实施范围 |

**不做**：通用前向/后向推理机；完整 DMN/FEEL 支持；BRF+ 全表达式目录；把 `rule_chain` 接入生产；规则内裸 SQL/任意脚本；AI 直接修改或发布 active 规则。

---

## 1. 背景与目标

### 1.1 背景

截至 2026-12-18，规则模型已具备：统一谓词比较与 explain、6 类 typed decision、7 个封闭处置动作、`hit_policy`（first/all/unique）与固定 `order_by`、`combine_mode`（any/all）、规则 ID/别名/规则目录、配置 draft→publish→rollback、规则中心视图、试算与多载体 dry-run。与 12-16 的规则配置研究相比，当前瓶颈已从"生命周期治理"转向**模型层**：

- 条件方言并存：`rule_predicate.evaluate` 已支持 `and/or/not` 组合与 14 类运算符，但审批策略只走单层 AND（R2），`condition_converter` 仍是旧字符串语法且不支持 OR/括号，`condition_evaluator` 另有一套求值实现。
- 规则按对象 YAML 平铺，缺少可被多单据复用的命名决策/决策服务；`rule_chain` 被明确标注为实验实现且零生产调用。
- `config_rule` 仅服务 `item_structure` 求解，缺跨 BO 的通用决策表建模层。
- `unique` 重叠检查只做条件文本归一相等，检出能力不足。
- `RuleExplainer` 只覆盖 4 个场景，`rule_simulate_service` 只有 3 个场景完整，其余依赖 record trace 或 `not_instrumented`。

### 1.2 目标

1. **模型契约显式化**：把事实、条件、规则集、决策输出、处置动作、解释信封固定成一份可校验契约，所有载体向它对齐。
2. **业务可读建模**：增加决策表作为业务专家入口，但只作为声明/编辑投影，编译到现有执行与动作链路。
3. **可复用决策**：增加轻量命名决策与显式依赖，解决审批/校验/路由阈值跨对象复制；不引入通用推理机。
4. **可解释可验证**：每个决策都有统一 explain/试算语义，模型冲突/覆盖/测试有工具报告和门禁。

### 1.3 非目标（Out of Scope）

- 不实现完整 DMN 1.7/FEEL、ODM DRL/agenda、BRF+ 全表达式类型目录。
- 不实现通用前向/后向推理、自适应/预测模型、自然语言访谈（Oracle IA 类）。
- 不扶正或扩展实验性 `rule_chain`；不新增第三方规则引擎依赖。
- 不在本 spec 实施生效期历史快照、AI 自动建模、DMN 导入导出（P2 另立 spec）。

---

## 2. 需求类型概览

| 类型 | 适用 | 说明 |
|---|---|---|
| Business | 是 | 规则模型需支撑跨单据复用、决策表业务建模与可验证治理 |
| Functional | 是 | FR-001 ~ FR-007（M1–M6） |
| Nonfunctional | 是 | 确定性、加载/发布期 fail-closed、只读 explain、向后兼容、性能 |
| External Interface | 是 | 规则中心/试算/解释 API 响应扩展、决策表/命名决策配置 API |
| Transition | 是 | 存量 YAML/DB 载体不改语义，legacy 条件适配后逐步归一 |

---

## 3. 功能需求

### FR-001 规则模型统一契约（M1）

- **描述**：采用**所有权不转移、无平行常量模块**的契约方式：每类语义由其现有 owner 模块唯一持有，新增跨模块契约测试/文档做闭合校验；不新建集中复制全部词表的 `rule_model_contract.py`。
  - 条件 AST/运算符/比较/explain 叶子：owner=`meta/core/rule_predicate.py`（新增 `normalize_condition`/`validate_condition`/`OPERATORS` 等派生视图，均从本模块现有 `OPERATOR_ALIASES`/`_match_atom` 派生，不复制词表）；
  - 命中策略/排序：owner=`meta/core/rule_hit_policy.py`（`HIT_POLICIES`/`SELECTION_POLICIES`/`ORDER_BY`）；
  - 动作词表/矩阵：owner=`meta/core/rule_action_matrix.py`；
  - 决策类型/输出契约：owner=`meta/core/rule_decisions.py`（新增 `DECISION_TYPES` 类型→dataclass/必填字段映射，供校验器/决策表 adapter 引用）；
  - 场景/载体/解释 handler：owner=`meta/core/rule_scenarios.py`；
  - 解释统一信封：owner=`meta/core/rule_explainer.py`；8 字段以该模块构造器为准；
  - 事实引用语法：字段/度量来自 BO schema registry，安全原子来自 `rule_atoms.py` 白名单，`decisions.<key>.<field>`（M5）由 `decision_runtime` 注册并校验。
  - 如后续确需 facade 聚合导出，只允许 `from <owner> import ...` 原对象 re-export，且 owner 模块不得 import facade（避免循环依赖和双真源）；不强制新建该文件。
- **验收标准**：
  - 契约闭合测试：运算符集合由 `rule_predicate` 派生且与 `_match_atom` 支持集合一致；`rule_action_matrix` 词表与 `RuleDecision` 可构造性一致；`rule_scenarios` 注册表闭合测试保持；`rule_decisions.DECISION_TYPES` 与已定义 Decision 类双向一致。
  - 任何服务/工具/测试不得复制运算符、动作词、Decision 类型、场景清单或 explain 字段名；用 AST/import 检查守卫。
  - 规则模型契约文档化并作为新规则/决策表评审依据。
- **优先级**：Must

### FR-002 条件 AST 统一与加载期校验（M1）

- **描述**：以 `rule_predicate` 现有 `evaluate(record, node)` 语法为规范 AST，统一结构化条件的归一、求值、explain 与加载期校验：
  - 规范节点：
    - 原子 `{field: <field_id>, op: <canonical>, value: <scalar|list|null>}`（兼容 `field_id/operator/value_number/value_text/value_json` 输入并归一化为规范键）；
    - 组合 `{logic: "and"|"or"|"not", children: [<node>...]}`（兼容 `conditions` 别名与列表=AND 简写）。
  - 运算符白名单（与 `rule_predicate` 现有支持一致）：`eq/ne/gt/ge/lt/le/in/not_in/between/is_null/is_not_null/like/contains`（规范名以 `rule_predicate.OPERATORS` 为准；`gte`/`lte` 作为别名归一为 `ge`/`le`），含现有别名归一（`=`/`==`/`!=`/`<>`/`>`/`>=`/`<`/`<=`/`not in` 等）。
  - 审批策略维持 R2 单层 AND，不放开 OR 分组；决策表行可用 OR 行或组合节点表达（由决策表字段/适配器约束）。
  - `condition_converter` 仅保留为历史字符串→结构化条件的迁移适配器，不再作为运行期独立求值路径；`condition_evaluator` 的**规则模型结构化载体**统一委托 `rule_predicate`；权限/UI 可用性等非规则模型调用点不强行改语义，先登记调用点清单，按语法差异用例逐步收敛。
  - `MetaRule.condition`（`RuleEngine`/`ExpressionEvaluator`）和 `RuleCondition` 的结构化字段是两种方言：`rule_predicate` 只作为结构化条件规范；自由字符串表达式保留现有 `ExpressionEvaluator` 适配器，不强行改写成 AST；决策表行新增时强制走规范 AST。规范 AST 归一入口放在 `rule_predicate.py` 内，避免新建模块反向依赖求值器。
- **验收标准**：
  - 同一条件以 approval 行格式、`MetaRule` 结构化条件、决策表行格式输入，经 `normalize_condition()` 后 `evaluate()` 得到相同 `passed` 与相同顺序的 `explain[]`（每项固定 `field/op/expected/actual/passed`）。
  - 加载期校验：未知 operator、未知组合 logic、空 children 的非法组合、引用不存在字段/度量/原子（新规则）返回稳定 error code（如 `RULE_OPERATOR_INVALID` / `RULE_CONDITION_INVALID`），不得运行期静默按不命中处理；存量扫描发现的合法历史写法登记适配规则或迁移清单。
  - 测试覆盖：14 类运算符、类型对齐/空值、`and/or/not`、嵌套、`between`/`in`/`like` 边界、explain 完整性（全部子节点求值不短路）。
- **优先级**：Must

### FR-003 命中语义与重叠检查增强（M2）

- **描述**：
  - 保持 `rule_hit_policy` 的封闭词表 `first/all/unique` 与 `ORDER_BY=[priority DESC, effective_from DESC, id DESC]`；不新增 `priority/collect` 命中策略（P2 再评估）。
  - 保留现有 `validate_hit_policies`：非选择型规则非法声明返回 `RULE_HIT_POLICY_UNSUPPORTED`；`unique` 文本相等重叠返回 `RULE_OVERLAP`（ERROR 行为不变）。
  - 新增纯逻辑模块 `meta/core/rule_overlap_check.py`：
    - 对 `hit_policy=unique` 的规则对做字段约束可满足性分析：支持单字段 `eq/ne/in/not_in/gt/ge/lt/le/between/is_null/is_not_null` 的数值区间与枚举集合；组合节点保守处理（无法判定则标 `unknown`）；
    - 结论分级：`exact`（文本归一相等，沿用 ERROR）、`suspect`（语义可能重叠，WARNING，如 `> 100` vs `>= 100`、区间相交、同值枚举、生效期相交）、`disjoint`（可证明不重叠）、`unknown`（表达力不足，提示人工评审）；
    - 生效期区间（`effective_from/effective_to`）参与判定，区间不交则不报重叠。
  - `rule_scenarios.SCENARIOS` 已拆分为 `trace_policy` / `selection_hit_policy`，本里程碑只做全仓残留清理与守卫测试，不再重命名。
- **验收标准**：
  - `rule_overlap_check` 单测覆盖：`>100` vs `>=100` → suspect；`>100` vs `<=100` → disjoint；`in [a,b]` vs `eq a` → suspect；不同生效期 → disjoint；带 OR 组合 → unknown/保守；
  - 规则列表/试算/审计工具可读取 suspect 报告（WARNING 不阻断启动，不改变存量规则语义）；
  - 场景注册表契约测试断言：所有 `selection_hit_policy` 值在 `first/all` 内、所有 `trace_policy` 值在 `first/best/all` 内；代码与规则中心不再读取旧 `hit_policy` 场景字段。
- **优先级**：Must

### FR-004 解释与模拟覆盖收口（M3）

- **描述**：
  - 以 `rule_scenarios.SOURCES` / `rule_catalog_service` 载体清单为基线，逐一登记解释/模拟能力：
    - `explain_supported: bool` 或显式 `explain_status: supported | unsupported(reason)`；
    - `simulate_supported: bool` 或显式原因；
  - `RuleExplainer` 覆盖所有 `RuleDecision` 类型（validation/approval/assignment/default/state_guard/integration_route）与核心场景；对 `state_machine`/`numbering`/`reverse_contract` 等当前未接入项，给出真实原因或接入 trace，禁止伪造结果；
  - `rule_simulate_service` 返回统一结构：`{scenario, candidates, selected, decisions, explain, unmatched_reason, source_version, cached_at}`；全量候选集场景（control_parameter/line_type/integration_route）保持，其余走 trace 时显式声明所需上下文（record_id/data），缺上下文返回结构化 `missing_context`，不静默空结果；
  - explain 只读、不落库、不改数据、不产生副作用（沿用现有约束）。
- **验收标准**：
  - 枚举测试遍历 `SCENARIOS` 与 `rule_catalog_service` 全部来源，每个场景/来源必须满足：有 handler 且 instrumented，或显式 `unsupported(reason)`；不允许未登记；
  - 每个 `RuleDecision` 类型至少有 1 个 explain 用例与统一信封字段断言；
  - 模拟 API/服务对每个支持场景返回 `candidates`、`selected`、`explain`、`unmatched_reason`；缓存失效在 publish/rollback 后生效。
- **优先级**：Must

### FR-005 通用决策表模型（M4，P1）

- **描述**：
  - 新增配置型 BO schema（按 `config_rule`/`config_rule_term` 元数据规范声明，不只是自由 JSON）：
    - `meta/schemas/decision_table.yaml`（表 `decision_tables`）：`code`（唯一 slug）、`name`、`object_id`（作用对象，必填）、`decision_type`（封闭值域由 `rule_decisions.DECISION_TYPES` 派生，MVP：`validation | default | integration_route`）、`hit_policy`（词表引用 `rule_hit_policy.SELECTION_POLICIES`）、`status`/`version`/`effective_from/effective_to`（字段语义与既有配置发布对象对齐）、`description`；`aspects: [audit_aspect]`、`semantics.category: business_config`、显式 `deletion_policy`（含 id）；
    - `decision_table_entry.yaml`（表 `decision_table_entries`，`parent_object: decision_table`，`deletion_policy: cascade`，同 `config_rule_term` 的 hierarchy/audit 规范）：`table_id`、`seq`、`condition_json`（规范 AST，`type: json`）、`output_json`（`type: json`，按 decision_type 校验的 typed output）、`enabled`、`effective_from/effective_to`。
    - 不在表头新增 `order_by` 字段/词表：行序固定 `seq ASC, id ASC`（确定性排序在编译器常量中声明一次，与 `rule_hit_policy.ORDER_BY` 分离并写测试）。
  - 行条件必须走 FR-002 的规范 AST；字段/度量/原子必须通过事实目录校验（M6）；`condition_json`/`output_json` 仅作为动态列 AST/output 的**规范序列化载体**（不是新 DSL）：JSON 必须通过 AST/Decision 契约校验、按 `sort_keys` 稳定序列化供审计 diff 与试算比较，禁止在 SQL 中直接按 JSON 内容过滤；编译器提供只读字段引用索引（供影响面/反查）并随发布失效。
  - 新 schema 不声明 `numbering`/`states`（无取号/状态机需求；status 词表以配置发布契约为准）；迁移不手写 DDL（遵循 schema 生成器/迁移规范），并同步 `uid_type_codes`/规则中心来源注册/`rule_center_view` 过滤值。
  - 新增 `meta/core/decision_table_compiler.py`：
    - 将 active 表编译为内存行集，按固定行序 `seq ASC, id ASC` 与 `hit_policy` 选择；
    - 求值复用 `rule_predicate.evaluate`，选择复用 `rule_hit_policy.select`；
    - 输出按 `decision_type` 构造现有 typed decision：
      - `validation` → `ValidationDecision`（`severity`、`disposition` 仅允许 `block/warn_ack`，`message`、`code`、`explain`）；
      - `default` → `DefaultDecision`（`fields` 目标字段→值）；
      - `integration_route` → `IntegrationRouteDecision`（目标/通道等按现有构造字段）；
    - 处置动作仍由 `RuleDispatcher` 统一分派；编译器与运行时禁止直接执行副作用。
  - 决策表配置变更复用 `rule_config_publish_service` 的 `draft → validated → publish → rollback` 模式与 `audit_logs`（`object_type` 复用或新增 target，必须保持单一发布实现，禁止复制一套发布状态机）。
  - 规则中心新增 `decision_table` 只读/试算适配器：列表、详情、行预览、试算（输入 record/context → 候选行/命中行/输出/explain）。
- **验收标准**：
  - 三类 decision_type 各至少 1 个端到端用例：表配置→发布→触发→typed decision→dispatcher 动作/调用方结果；
  - `hit_policy=first/all/unique` 语义测试；`unique` 复用 `rule_overlap_check` 对表行报疑似重叠（WARNING/发布提示，按配置严格模式可阻断）；
  - `condition_json`/`output_json` 非法、字段未知、disposition 非允许动作 → 加载/发布期失败，错误含 `table_code` + `entry_seq`；
  - publish/rollback 后缓存失效，试算结果与真实执行一致；`rule_dry_run` 仍零 DB 写。
- **优先级**：Should（M4 完成后进入 M5）

### FR-006 命名决策与轻量显式依赖（M5，P1）

- **描述**：
  - 新增配置型 BO schema（按 `config_rule_term` 的规范化方式，不使用多态字符串和 JSON 数组依赖）：
    - `meta/schemas/decision_definition.yaml`（表 `decision_definitions`）：`key`（全局唯一 slug，如 `approval.expense_threshold`）、`name`、`source_kind`（封闭值域 `decision_table | rule_set`）、`source_table_code`、`source_object_id`、`source_rule_type`、`source_rule_key_prefix`（按 `source_kind` 校验恰好一组必填；禁止 `decision_table:xxx` 这种字符串解析）；`status`/`version`/`effective_from/to`/`owner`/`description`；`aspects: [audit_aspect]`、`semantics.category: business_config`、`deletion_policy`（含 id，禁止删除仍被依赖的定义）；
    - `meta/schemas/decision_dependency.yaml`（表 `decision_dependencies`，`parent_object: decision_definition`）：`decision_id`、`depends_on_key`、`seq`（按 key 引用 + 发布/加载期校验存在性；可建索引反查"谁依赖我"；禁止 JSON 数组 `depends_on`）。
  - 新增 `meta/core/decision_runtime.py`：
    - 解析 `decision_key` → 加载来源（`decision_table` 列组合复用 M4 runtime；`rule_set` 列组合复用 `RuleProvider`+`RuleEngine`）；
    - 对 `decision_dependency` 做显式 DAG 拓扑排序：缺 key、重复 key、成环、依赖跨租户/停用 → 加载/发布期失败（`DECISION_DEP_CYCLE` / `DECISION_DEP_UNKNOWN` 等稳定错误码）；依赖关系可通过索引反查影响面；
    - 依赖结果通过规范事实路径 `decisions.<decision_key>.<field>` 注入 `rule_predicate` 字段解析（只允许已声明输出字段，禁止任意属性访问）；求值顺序确定，同一请求内依赖结果只算一次（请求级缓存），不跨请求缓存可变数据；
    - 不引入隐式规则链；`rule_chain.ImplicitRuleChainExecutor` 保持实验、零生产调用。
  - 接入点（MVP）：`document_approval_service` 的阈值/免审批条件、校验调用方、决策表行条件可引用命名决策输出；由调用方显式传入 `decision_key`，不改变现有 YAML 规则默认行为。
  - 发布/审计：与 M4 共用 `rule_config_publish_service` 状态机；发布后失效决策运行时缓存。
- **验收标准**：
  - 拓扑序、环检测、缺依赖、停用依赖、字段未声明路径访问各至少 1 条负向测试；
  - 两个对象复用同一 `decision_key` 得到一致结果且只求值一次；修改/发布后新请求结果变化、旧请求无污染；
  - 任何 `rule_chain` 生产调用守卫测试仍为 0（静态检查/既有测试保持）。
- **优先级**：Should

### FR-007 事实/谓词目录与模型审计（M6，P1）

- **描述**：
  - 事实目录：从 `meta.core.models.registry` + 已加载 schema 派生对象可引用事实清单：字段（含类型/枚举/只读/状态）、度量（metrics）、安全原子（`exists`/`edge_consumed`）、`rule_key`、命名决策输出路径；通过服务/工具 API 暴露给条件构建器、决策表与校验器。
  - 新条件/决策表校验必须拒绝目录外字段/度量/原子（错误含对象/规则/决策表标识）；存量规则以扫描报告登记兼容清单，不突然阻断。
  - 新增 `meta/tools/rule_model_audit.py`：输出 JSON/Markdown 报告：
    1. `unique` 疑似重叠（复用 `rule_overlap_check`）；
    2. `rule_scenarios` / `rule_catalog_service` 解释/模拟覆盖缺口；
    3. 各载体规则数/已声明治理字段统计；
    4. 决策表行测试向量（每行边界值输入与预期命中/输出），供测试/发布评审使用。
  - 工具不自动写回规则或测试；只生成报告与建议。
- **验收标准**：
  - 事实目录与 `MetaRule`/schema 实际字段一致（契约测试：抽查/全量字段集合对比）；
  - 审计工具在测试样本上检出预置重叠、未接入场景、决策表测试向量；输出 JSON 可被 CI/门禁消费；
  - 不新增对存量 YAML 的硬阻断（新增规则/决策表才强制目录校验）。
- **优先级**：Should

---

## 4. 非功能需求

### NFR-001 求值确定性
- 规则顺序、决策表行顺序、依赖拓扑序、explain 叶子顺序必须稳定；`and/or/not` 组合仍全量求值生成完整 explain，不短路。
- 同一日志/参数下规则模型求值纯函数化（除显式 trace/audit 写入外无副作用；explain/simulate 只读）。

### NFR-002 配置期失败优于运行期失败
- 非法条件/运算符/命中策略/决策表输出/依赖环/目录外事实在加载或发布期失败，返回稳定错误码与定位信息；运行期不得静默跳过或按不命中吞错（保留历史字符串表达式适配器边界）。

### NFR-003 向后兼容
- 现有 YAML 字段、API 响应字段、`RuleDecision` 构造、`RuleDispatcher` 动作词表保持兼容；只做新增字段/适配器/工具。
- 历史迁移不可修改；新表/种子走新迁移（取实现时最大迁移号+1），支持 `verify/rollback` 与幂等。

### NFR-004 性能
- 决策表/命名决策编译结果按发布版本或 mtime 缓存；发布/回滚立即失效；单表大行数给出阈值告警（建议 >500 行提示拆表/索引），不因缓存引入跨请求脏数据。
- 重叠检查仅针对 `hit_policy=unique` 的规则/表行成对分析（必要时限制单对象规则数上限并告警），不阻塞正常加载。

### NFR-005 可观测与审计
- 错误响应/日志含 `rule_key` 或 `table_code/entry_seq/decision_key`；发布/回滚写 `audit_logs`；试算不落库、不改 active 配置。

---

## 5. 外部接口需求

### IF-001 规则中心与试算/解释接口
- 保持既有 explain 信封固定字段；新增统一字段只做向后兼容扩展（`candidates/selected/explain/unmatched_reason/source_version`）。
- 新增决策表/命名决策只读列表/详情/试算端点，遵循现有规则中心鉴权与租户过滤；写操作仅走配置发布流程（draft/publish/rollback），不提供直接改 active 的 API。
- `decision_table`/`decision_definition` 配置可经由既有规则配置中心或新页面入口管理；后端 API 幂等、错误码稳定。

### IF-002 决策运行时接口
- 调用方通过统一入口按 `decision_key`/`object_id + rule_type` 求值，返回 typed decision + explain；不得直接访问决策表/决策定义底层表拼接 SQL。
- 决策表/命名决策的试算入口接受 `record`/`context` 快照（不查库或显式只读），与真实执行共用编译器/求值器。

---

## 6. 过渡需求

- **TR-001 条件方言迁移**：`condition_converter`/`condition_evaluator` 存量调用点清单化；先增加委托适配器与日志指标，再按调用点迁移到 `rule_predicate`，不删除旧 API；`condition_evaluator` 差异用例先补测试再切换。
- **TR-002 场景字段残留清理**：`rule_scenarios` 已拆 `trace_policy`/`selection_hit_policy`；全仓扫描旧 `hit_policy` 场景读取/文档引用并清理，保留 API 兼容别名若有。
- **TR-003 规则发布扩展**：M4/M5 接入 `rule_config_publish_service` 时保留现有 `RULE_TARGETS` 和审计字段格式，新增 target 先补契约测试，避免影响 `control_parameter/line_type/integration_route/approval` 现有发布行为。

---

## 7. 约束与假设

### 7.1 技术约束
- 唯一执行内核：`RuleEngine` + `rule_predicate` + `rule_hit_policy`；决策表/命名决策只做编译与编排，不新建求值循环。
- 数据源/租户隔离必须走现有 `DataSource` / `tenant_scope` 机制；规则内不得裸 SQL。
- 新 schema 遵循 `meta/schemas` 声明规范与生成器（`semantics.category`/`audit`/`deletion_policy` id/`parent_object`/hierarchy）；JSON 列仅存储**规范序列化**的 AST/output（稳定 key 顺序、经契约校验），禁止作为查询过滤条件；结构化引用/依赖用关系列或子表而非 JSON。
- schema 引用校验在加载期完成，不能依赖运行期数据库反射。

### 7.2 业务约束
- 审批策略维持现有 AND 语义；决策表若要表达 OR，使用多行或组合 AST（审批策略的 OR 需另立 spec）。
- `rule_key`/`decision_key` 一经发布不得复用；重命名走别名/`previous_ids` 规则。

### 7.3 假设
- 规则中心/配置发布服务具备现有的 draft/active 状态与 audit 机制，可扩展新 target。
- 决策表 MVP 的 validation/default/integration_route 覆盖首批业务场景；approval/state_guard/assignment 适配由后续增量 spec 追加。

---

## 8. 优先级与里程碑

| 里程碑 | 优先级 | 依赖 | 核心产出 | 主要验收 |
|---|---|---|---|---|
| M1 模型契约 + 条件 AST | P0/Must | 无 | owner 模块归一/校验（不新建平行词表）+ 契约测试 | 运算符/组合/字段校验、explain parity、SSOT 闭合测试 |
| M2 命中语义 + 重叠检查 | P0/Must | M1 | `rule_overlap_check.py`、场景字段守卫 | 语义重叠/生效期/unknown 分级测试 |
| M3 解释/模拟覆盖 | P0/Must | M1 | 场景/载体能力矩阵、统一 simulate/explain 输出 | 枚举测试无遗漏；各 Decision 类型 explain |
| M4 决策表 | P1/Should | M1、M3 | 2 个 schema + 编译器 + 发布/试算适配 | 三类 decision_type 端到端；发布/回滚/缓存；schema 门禁通过 |
| M5 命名决策 | P1/Should | M4、M1 | `decision_definition` + `decision_dependency` + DAG 运行时 | 复用/环/缺依赖/字段路径/缓存失效/反查测试 |
| M6 事实目录 + 审计 | P1/Should | M1、M4 | 事实目录 API + `rule_model_audit.py` | 目录一致性、审计报告样本、测试向量 |
| P2 | Future | M1–M6 | 生效期快照 / AI 建模 / DMN 映射 | 另立 spec |

---

## 9. 详细设计（RFC）

### 9.1 现状分析与改造点

| 现状 | 问题 | 改造 |
|---|---|---|
| `rule_predicate.evaluate` 支持 atom/list/`{logic:and\|or\|not, children}` | 但 approval 列表只 AND；`condition_converter`/`condition_evaluator` 另算；`MetaRule.condition` 为自由字符串 | M1 以 `rule_predicate` 为规范 AST，新增 `normalize_condition`/`validate_condition`；structured 载体统一；legacy expr 保留适配 |
| `MetaRule` 治理字段已齐；`rule_hit_policy` 已封闭词表；`validate_hit_policies` 有 UNSUPPORTED/OVERLAP | unique 只做文本归一相等；无法识别区间/枚举/生效期 | M2 新增纯逻辑 `rule_overlap_check`；ERROR 行为不变，新增 suspect WARNING 报告 |
| `rule_scenarios` 已拆 `trace_policy`/`selection_hit_policy`，注册表有闭合校验 | 部分场景/`rule_catalog_service` 来源仍未接解释/模拟；前端/文档可能残留旧字段 | M3 逐场景/载体登记能力并补 handler/unsupported(reason)；残留清理测试 |
| 规则 YAML 内嵌 + 规则目录/发布；`rule_chain` 实验实现零生产调用 | 决策资产不可独立复用；决策表缺失 | M4 决策表 BO 模型 + 编译到现有引擎；M5 `decision_definition` + 显式 DAG；不碰 `rule_chain` 生产路径 |
| `RuleExplainer` 4 场景、`rule_simulate_service` 3 场景完整、`rule_dry_run` 5 载体 | 覆盖不均；缺少模型覆盖/冲突/测试向量工具 | M3 统一输出/能力矩阵；M6 `rule_model_audit.py` |

### 9.2 目标架构

```
声明层
  BO YAML rules / approval / doc_flow / control_parameter / line_type /
  integration_route / contract_clause + decision_table + decision_definition
        │  normalize / validate (rule_predicate / owner registries + rule_declaration_validator)
        ▼
统一规则模型（DSL + 元数据）
  事实(字段/度量/原子/decisions.*) → 条件 AST → RuleSet(hit_policy/order_by/combine_mode)
  → Decision 类型 → Disposition(7) / 输出 payload
        │  compile
        ▼
执行层（唯一内核，无第二套引擎）
  rule_predicate.evaluate → rule_hit_policy.select → RuleEngine / decision_table_compiler
  → RuleDecision → RuleDispatcher（7 动作）/ 调用方 typed result
        │
        ├── RuleExplainer（8 字段信封，只读）
        ├── RuleSimulateService（候选/命中/解释）
        └── RuleCatalogService / RuleCenter / audit_logs / rule_model_audit
```

### 9.3 条件 AST 规范

**规范形状（统一后）**：

```yaml
# 原子
{field: "amount", op: "ge", value: 1000}
# 组合（and/or/not；not 对 children 做 AND 后取反，保持现有 rule_predicate 语义）
{logic: "and", children: [
  {field: "amount", op: "ge", value: 1000},
  {logic: "or", children: [
    {field: "document_type", op: "eq", value: "expense_claim"},
    {field: "org_id", op: "in", value: [1, 2, 3]}
  ]}
]}
```

**兼容输入与归一规则**：
- 键别名：`field_id → field`、`operator → op`、`conditions → children`、列表输入 → `{logic: and, children: [...]}`；`value_number/value_json/value_text` 归一化为 `value`。归一只发生在新载体/校验/编译边界；`rule_predicate` 运行期继续兼容旧键并保持 `value_number > value_json > value_text > value` 的解析优先级，旧路径的 `explain.expected` 仍为解析后的目标值，不改变既有输出。
- 运算符：统一 lower-case；别名映射走 `rule_predicate.normalize_operator`；加载期校验 `op ∈ rule_predicate.OPERATORS`（由该模块 `OPERATOR_ALIASES` 与 `_match_atom` 支持集合派生，不另建词表）。
- 动态字段解析：`record.get(field)` 改为 `resolve_fact(record, field, context)`，默认同现有；`decisions.<key>.<field>` 仅在 M5 允许且必须来自已声明依赖。
- `explain[]`：仍为叶子原子列表，固定 5 键，顺序按 AST 深度优先、全量求值；非法节点在加载期被拒，不在运行期产生部分 explain。

### 9.4 决策表模型设计（M4）

#### 9.4.1 元模型
- `decision_table`（头）：`code`（slug）、`name`、`object_id`、`decision_type`、`hit_policy`、`status`、`version`、`effective_from/effective_to`、`description`；不设 `order_by` 字段。
- `decision_table_entry`（行）：`table_id`、`seq`、`condition_json`、`output_json`、`enabled`、`effective_from/effective_to`。
- 约束：
  - `object_id` 必填且必须是已存在 BO；字段/度量/原子经事实目录校验；
  - `condition_json` 必须通过 `normalize_condition`/`validate_condition`；
  - `output_json` 按 `decision_type` 校验：
    - validation：`severity ∈ error|warning|info`、`disposition ∈ block|warn_ack|route?`（按 `rule_action_matrix` 中 validation 允许集合）、`message`、可选 `code`；构造 `ValidationDecision`；
    - default：`fields: {<field_id>: <value>}`（字段必须属于 object_id 的可写默认字段）；构造 `DefaultDecision`；
    - integration_route：按 `IntegrationRouteDecision` 既有字段构造；字段集合引用既有 dataclass/校验，不复制。
  - `hit_policy=first` 按固定行序 `seq ASC, id ASC` 取首条命中；`all` 返回全部命中（由调用方聚合）；`unique` 复用 `rule_overlap_check` 建模期检查，运行期不返回多条（重叠时按发布门禁处理的策略执行）。
  - 行级 `effective_from/effective_to` 与头级叠加（行生效必须同时在头生效窗口内）。
- 发布/缓存：
  - `rule_config_publish_service` 增加 `decision_table` 发布目标（或抽象通用发布接口由其实现），发布前执行结构与重叠校验，写 `audit_logs`，保留历史版本；
  - 运行时 `decision_table_compiler` 读取 active 版本（可按 mtime/版本号缓存），publish/rollback 调用 `invalidate_decision_table_cache(code)`；
  - 试算使用同一编译器，接受显式 record/context，不写库。

#### 9.4.2 兼容与边界
- 不把 `config_rule` 并入决策表：`config_rule` 是 `item_structure` 的配置求解约束（require/bind/exclude/negate/default/condition），继续保持专用域模型，仅共享条件 AST/explain 契约。
- 不新建 `decision_table_runtime` 求值循环；编译器输出行并委托 `rule_predicate.evaluate` + `rule_hit_policy.select`。
- 决策表 MVP 不直接产生审批步骤：审批阈值表优先输出 `validation/default/integration_route` 或由 M5 命名决策被审批调用方消费；`approval`/`state_guard`/`assignment` 适配另立增量 spec（TBD-2）。

### 9.5 命名决策与依赖运行时（M5）

- `decision_definition` 来源解析（显式列组合，不做多态字符串解析）：
  - `source_kind=decision_table` 时必填 `source_table_code`，其余 source_* 为空 → 走 M4 编译器；
  - `source_kind=rule_set` 时必填 `source_object_id` + `source_rule_type` 或 `source_rule_key_prefix`（二选一或按优先级明确约束），其余 source_* 为空 → 走 `RuleProvider` + `RuleEngine` 选择逻辑；
  - 校验器按 `source_kind` 强制恰一组有效列，并在加载/发布期校验引用存在；
- 依赖解析：
  - 读取子表 `decision_dependency`（`decision_id` + `depends_on_key` + `seq`）构建 DAG；重复/未知/环在加载或发布期失败（`DECISION_DEP_UNKNOWN`、`DECISION_DEP_CYCLE`、`DECISION_DEP_DISABLED`）；
  - 求值按拓扑序稳定执行：入度为 0 的节点按 `decision_definition.key` 升序排序，单个节点的依赖输入按 `decision_dependency.seq` 注入；结果存入请求级 `DecisionContext.results[key]`；依赖反查可直接按 `depends_on_key` 索引查询；
  - 条件字段路径 `decisions.<key>.<field>` 只能引用依赖闭包中已声明的输出字段；非法路径加载期/运行期结构化失败。
- 复用边界：M5 只做"显式命名 + 显式依赖"，不做规则间数据流推断、不做循环传播、不替换 `RuleEngine`；`rule_chain` 仍禁止新增生产调用方（保持 B1 清单约束）。
- 调用点：审批、校验、路由调用方先使用 `DecisionService.evaluate(key, record, context)`，由调用方把结果传入原有 decision/dispatcher；不改变现有 API 默认路径。

### 9.6 解释、模拟与审计（M3/M6）

- `RuleExplainer` 统一信封字段以现有 `rule_explainer.py` 为准；新增场景/Decision 类型不得自造响应字段，必须走同一构造函数。
- `rule_simulate_service` 输出标准化；不支持场景返回 `{status: "unsupported", reason: "...", candidates: []}` 而非空对象/伪造结果；缺上下文返回 `{status: "missing_context", required: [...], scenario: ...}`。
- `rule_model_audit.py` 输出建议 JSON：
  - `overlaps`: `{rule_key/table_code, pair, level, reason}`；
  - `capability_matrix`: 场景/载体 × `{instrumented, explain, simulate, reason}`；
  - `decision_table_vectors`: 每行边界输入/预期输出；
  - `counts`: 规则数/治理字段缺失/未映射载体。
- 审计工具仅作为证据/门禁输入，不自动改 YAML/DB/测试。

### 9.7 单一事实（SSOT）与元数据模型驱动审视

#### 9.7.1 审视结论（本 spec 自查并已修正）

以 SSOT（每个事实只有一个 owner，其他位置只能引用/派生）与元数据模型驱动（schema 是唯一结构声明、生成器/校验器/目录从元数据派生，禁止旁路）重新审视本 spec，发现并修正 6 个问题：

1. **不新建平行词表模块（已改 FR-001）**：原方案 `rule_model_contract.py` 集中持有运算符/动作/Decision 等常量，会与 `rule_predicate`/`rule_action_matrix`/`rule_decisions` 形成双真源，且被 `rule_predicate` 引用时产生循环依赖风险。改为：owner 模块继续唯一持有语义，`rule_predicate` 内新增归一/校验；契约由跨模块一致性测试 + 文档承担；facade 只能是原对象 re-export 且禁止 owner 反向 import。
2. **`MetaRule.condition` 与结构化 AST 不是同一种方言（已改 FR-002/§9.3）**：`rule_executor` 走 `ExpressionEvaluator` 执行 YAML `condition` 字符串；`rule_predicate` 实际服务 approval/notification/integration_route/contract_clause 等结构化载体。不能宣称"全部条件统一到一个 AST"；本 spec 只统一**规则模型结构化载体**与新增决策表行，保留 legacy 表达式适配边界，避免语义回归。
3. **决策表动态 AST 用 JSON 存储，但必须有元数据护栏（已改 FR-005/§7.1/§9.4）**：`config_rule_term` 曾明确反对用 JSON 列（因为固定结构可按目标反查/冲突追踪/删除检查）。决策表列是用户自定义动态结构，无法静态建模列，因此允许 `condition_json`/`output_json` 作为**规范 AST/typed output 的序列化载体**；但必须：经 `rule_predicate`/`rule_decisions` 契约校验、`sort_keys` 稳定序列化供审计 diff、编译期生成字段引用索引供反查、禁止 JSON 内 SQL 过滤、禁止作为未校验自由 KV。schema 层面仍必须声明 `semantics.category`/`deletion_policy(id)`/`audit_aspect`/`parent_object`/hierarchy，不绕过声明门禁。
4. **`decision_definition` 去多态字符串与 JSON 依赖（已改 FR-006/§9.5）**：`source_ref="decision_table:xxx"` 需要手工解析、不可索引/不可做存在性校验；`depends_on` JSON 数组无法反查/级联保护。改为显式 `source_kind + source_table_code/source_object_id/...` 列组合 + 子表 `decision_dependency`（键引用 + 索引 + 删除保护）。
5. **移除决策表自造 `order_by` 词表（已改 FR-005/§9.4）**：决策表行序固定 `seq ASC, id ASC` 并由编译器常量声明一次；不新增与 `rule_hit_policy.ORDER_BY` 并行的可配置排序语义，避免双口径。若未来需要按 priority/effective 排序，另立 spec 并复用 `rule_hit_policy`。
6. **状态/版本/动作/决策输出不重复定义（已改 FR-001/FR-005）**：`status/version` 语义对齐既有配置发布对象与 `rule_config_publish_service`；`decision_type` 从 `rule_decisions.DECISION_TYPES` 派生，`hit_policy` 引用 `rule_hit_policy`，disposition 校验引用 `rule_action_matrix`；规则中心来源/场景从 `rule_scenarios`/`rule_catalog_service` 派生；前端/view 过滤值不在 YAML 中硬编码第二份清单。

#### 9.7.2 SSOT 归属矩阵

| 关注点 | 唯一真源（owner） | 其他位置允许做什么 | 禁止 |
|---|---|---|---|
| 运算符/比较/空值/类型转换/叶子 explain | `meta/core/rule_predicate.py`（`OPERATOR_ALIASES`、`_match_atom`、`evaluate`） | 调用 `normalize_condition`/`evaluate`/`explain`；派生运算符集合 | 各载体自造比较逻辑或复制运算符列表 |
| 命中策略/排序 | `meta/core/rule_hit_policy.py`（`HIT_POLICIES`、`ORDER_BY`、`select`） | 引用常量/函数；决策表仅复用选择语义 | 服务里自写 ORDER BY/首条逻辑/新命中词表 |
| 动作词表/矩阵 | `meta/core/rule_action_matrix.py` | 校验/分派引用；schema/view 过滤值由脚本生成 | 决策表/校验器硬编码 disposition 集合 |
| 决策类型/输出契约 | `meta/core/rule_decisions.py`（新增 `DECISION_TYPES` 注册） | 编译器/adapter 构造既有 dataclass；校验输出列 | 新建平行 Decision 类或随意 `dict` 输出 |
| 场景/载体/解释 handler | `meta/core/rule_scenarios.py` | 注册新场景/能力标记；规则中心只读派生 | 规则中心/前端/测试自建场景清单 |
| 解释信封字段 | `meta/core/rule_explainer.py` | 所有场景必须经同一构造器输出 | 场景自造字段/直接返回裸 dict |
| 事实/谓词目录 | `meta.core.models.registry` + `rule_atoms.py` 白名单 | 从 schema 派生目录 API；校验器引用 | 静态复制字段/度量/原子清单到规则中心或测试 |
| 决策表/命名决策结构 | 新 BO schemas + 编译器/运行时 | 服务通过统一 API/编译结果消费 | 第二套求值引擎；绕过 schema 生成 DDL；直接 SQL 拼 JSON |
| 配置发布/审计 | `meta/services/rule_config_publish_service.py` | 新 target 注册复用同一状态机与 `audit_logs` | 复制 draft/publish/rollback 逻辑或私有状态表 |

#### 9.7.3 元数据模型驱动约束（对 M4/M5/M6 强制）

- **声明先行**：新 schema 先改 `meta/schemas`，经 schema generator 生成表结构/迁移；不手写建表 DDL；生成物（`meta/uid_type_codes.yaml`、capability matrix 等）随 schema 同步，提交前通过既有 schema lint/declaration gate/生成物检查。
- **字段语义完整**：新对象显式声明 `semantics.category: business_config`（与 `config_rule_term` 一致，由 taxonomy 校验确认）、`audit_aspect`、`deletion_policy`（含 id：子表 cascade、定义 restrict/保护）、`parent_object`/`hierarchy`（明细表）；不声明与场景无关的 `numbering`/`states`，避免虚假能力矩阵 met。
- **状态/版本词表复用**：`status`/`version`/`effective_*` 与既有 `rule_config_publish_service` 的 draft/active/inactive 和审计字段格式一致；新 schema 不新造状态枚举；发布服务是状态机唯一实现。
- **引用完整性**：`decision_definition` 的 source 列组合、`decision_dependency` 的 `depends_on_key`、`decision_table.object_id` 均在加载/发布期校验（对象/表/规则存在、同租户、状态可用）；不依赖运行期 DB 反射。
- **规则中心/目录自动派生**：`rule_scenarios` 注册 `decision_table`/`decision_definition` 来源与 handler；`rule_catalog_service` 从实际表/规则派生列表，不复制静态清单；`rule_center_view.yaml` 的过滤枚举注释/值由代码注册表派生，前端不独立维护一套。
- **事实目录只读派生**：`rule_fact_catalog` 从 models registry 读取字段/度量/安全原子，不落库存第二份字段表；schema 变更后目录自动更新，测试断言与 registry 一致。
- **JSON 最小化与规范序列化**：仅 `condition_json`/`output_json` 使用 JSON 类型；必须 canonical dump（key 排序、禁浮点 NaN、稳定数组顺序）；审计/试算都读 canonical 形式；JSON 字段禁止作为 SQL `WHERE`/JOIN 条件；字段引用通过编译期索引/目录反查。
- **迁移可重建**：schema/seed 改动必须支持 fresh DB 重建与旧库升级等价；新增表/种子迁移编号取当时最大号+1（禁止改历史迁移），并跑 `migrate → 重复 migrate → verify → rollback`。

#### 9.7.4 对现有实现的直接影响清单（实现期核对）

1. `rule_declaration_validator` 的 `validate_hit_policies`/`validate_rule_lifecycle` 继续作为唯一加载期入口，新增契约校验只调用 owner 函数，不复制判定。
2. `rule_dry_run`/`rule_explainer`/`rule_simulate_service` 必须调用同一 `rule_predicate`/`rule_hit_policy`/decision compiler；不得在模拟接口另写一套简化求值。
3. `rule_config_publish_service.RULE_TARGETS` 扩展 `decision_table`/`decision_definition` 时按其现有 `validate/save/publish/rollback/audit` 接口实现；若现有结构只支持单表 target，先抽象内部 hook，禁止复制服务。
4. `rule_catalog_service` 的 `sources` 与 `rule_center_view.yaml` 的 `filters` 以代码注册表 + 数据库 schema 为源；前端展示文案可配置，但值域不得硬编码。
5. 新增 schema 完成后验证 `schema_lint`、`declaration_gate`、能力矩阵 `gen_capability_matrix --check --strict` 与相关架构测试均绿；新表 uid prefix/type code 同步登记。

### 9.8 变更文件地图（实现期按里程碑落）

| 里程碑 | 新增/修改 |
|---|---|
| M1 | 不新建平行词表模块；修改 `meta/core/rule_predicate.py`（`normalize_condition`/`validate_condition`/派生 `OPERATORS`、字段解析钩子、兼容 `value` 键）；`meta/core/rule_decisions.py`（`DECISION_TYPES` 注册）；`meta/core/rule_declaration_validator.py`（新错误码 + 调用 owner 校验）；新增测试 `meta/tests/test_rule_model_contract.py` / `test_rule_condition_ast.py` |
| M2 | 新增 `meta/core/rule_overlap_check.py`；接入 `rule_declaration_validator.validate_hit_policies`/审计工具；新增 `meta/tests/test_rule_overlap_check.py`、`test_rule_scenario_policy_fields.py` |
| M3 | 修改 `meta/core/rule_explainer.py`、`meta/services/rule_simulate_service.py`、`meta/services/rule_catalog_service.py`、必要场景 handler；新增 `meta/tests/test_rule_explain_simulation_coverage.py` |
| M4 | 新增 `meta/schemas/decision_table.yaml`、`decision_table_entry.yaml`（按 config_rule/config_rule_term 元数据规范：semantics/audit/deletion_policy/hierarchy）；`meta/core/decision_table_compiler.py`；`meta/services/decision_table_service.py`；扩展 `rule_config_publish_service` 发布 target 与 `rule_catalog_service` adapter；迁移 `vNNN__decision_table.py`（取实现时最大号+1）；测试 `meta/tests/service/rule/test_decision_table_*.py` |
| M5 | 新增 `meta/schemas/decision_definition.yaml`、`decision_dependency.yaml`；`meta/core/decision_runtime.py`；迁移 `vNNN+1__decision_definition.py`；扩展审批/校验调用适配；测试 `test_decision_runtime_*.py` |
| M6 | 事实目录模块/服务（建议 `meta/core/rule_fact_catalog.py` + `meta/services/rule_fact_catalog_service.py`）；新增 `meta/tools/rule_model_audit.py`；测试 `test_rule_fact_catalog.py`、`test_rule_model_audit.py` |

### 9.9 实施顺序、风险与回滚

1. M1 → M2 → M3（P0 串行，M1 是依赖）；每步通过 `python d:/filework/test.py --file <相关测试>` + 既有规则/规则中心/审批回归，再进入下一步。
2. M4 先建 schema/迁移/编译与纯逻辑单测，再接发布与规则中心；M5 依赖 M4 编译接口；M6 可与 M4 并行准备目录服务，但审计工具在 M4/M5 完成后收口。
3. 风险：
   - M1 归一化若误改存量条件语义 → 保留 legacy 原路径与双跑对比测试，先只对新规则/结构化载体启用强校验；
   - M2 warning 噪声 → 分级报告、默认不阻断；严格模式由配置/发布显式选择；
   - M4 JSON 列查询不可索引 → 运行时按表加载到内存，单片行数告警；不在 JSON 列上做 SQL 过滤；
   - M4/M5 发布缓存一致性 → 以版本号/发布事件驱动失效，测试覆盖 publish/rollback/并发读；
   - M5 依赖循环/跨租户 → 加载期闭包校验 + 租户隔离测试。
4. 回滚：本 spec 的新增 schema/表通过迁移 rollback；规则契约/编译器不改变既有 YAML 路径，M1 兼容适配器可按载体逐个关闭；决策表/命名决策停用为 `status=inactive` 即可回退，不删除历史版本。

---

## 10. TBD 与待评审决议

| ID | 问题 | 建议默认 | 状态 |
|---|---|---|---|
| TBD-1 | 审批策略是否开放 OR 分组条件 | 维持 R2 单层 AND；OR 由决策表多行或未来独立 spec 处理 | 已按默认实施（待评审确认） |
| TBD-2 | 决策表 MVP 是否包含 approval/state_guard/assignment 适配 | MVP 仅 validation/default/integration_route；其余增量 spec | 已按默认实施（待评审确认） |
| TBD-3 | 决策表/命名决策的配置载体 | BO schema + 复用 `rule_config_publish_service`；不做纯 YAML 运行时 | 已按默认实施（待评审确认） |
| TBD-4 | `unique` 语义重叠是否默认阻断发布 | 默认 WARNING + 报告；严格模式可选阻断 | 已按默认实施（待评审确认） |
| TBD-5 | 是否需要 `priority`/`collect` 命中策略 | P2 前不新增；先以 `first/all/unique` + 决策表行序覆盖 | 已按默认实施（待评审确认） |
| TBD-6 | P2 生效期快照/AI 建模/DMN 互操作是否立独立 spec | 是，另立 spec；本 spec 不实施 | 待排期 |

---

## 11. 验收清单（总）

- [x] M1：SSOT 闭合（owner 模块无平行词表、契约闭合测试通过）；approval/structured rules/decision table 条件同源求值与 explain；非法运算符/字段加载期失败。
- [x] M2：精确重叠 ERROR 保持；语义/生效期/枚举重叠可检出并分级；场景字段残留清零。
- [x] M3：全场景/载体解释与模拟能力矩阵无未登记项；全部 Decision 类型 explain 契约测试通过。
- [x] M4：决策表 schema/编译器/发布/试算/回滚/缓存端到端通过；三类 decision_type 各有测试；无第二执行引擎。
- [x] M5：命名决策可复用、显式 DAG 环/缺依赖失败、`decisions.<key>.<field>` 解析受控、`rule_chain` 生产调用仍为 0。
- [x] M6：事实目录与 schema 一致；`rule_model_audit.py` 报告包含重叠/覆盖/测试向量；不自动改规则。
- [x] 所有迁移通过临时库 `migrate → 重复 migrate → verify → rollback`；文档/索引同步更新。

---

## 12. 现有能力适配清单与实施细化

> 目标：明确"哪些现有能力需要接到新规则能力（规范 AST / 重叠检查 / 覆盖收口 / 决策表 / 命名决策 / 事实目录）"，以及新载体接入必须同步的注册点，避免出现"有表无目录、有规则无解释、有发布无缓存失效"的半接线状态。

### 12.1 适配分类（先定边界）

| 分类 | 范围 | 本 spec 动作 | 原因 |
|---|---|---|---|
| **A. 必须适配（核心规则链路）** | `rule_predicate`、`rule_declaration_validator`、`rule_hit_policy`、`rule_action_matrix`、`rule_decisions`、`rule_scenarios`、`rule_keys`、`rule_targets`、`rule_catalog_service`、`rule_trace_service`、`rule_simulate_service`、`rule_explainer`、`rule_dry_run`、`rule_config_publish_service`、`rule_center_api`、`rule_center_view.yaml`、审批/集成/通知/合同条款/任务指派等已使用 `rule_predicate` 的 evaluator、规则中心前端 | 按 M1–M6 接入/补契约/补适配器 | 它们是规则模型的声明、发现、求值、解释、发布、展示主链路 |
| **B. 只共享契约，不并入决策表** | `config_rule` / `item_structure_rule_engine` / `config_rule_guard_service`（结构配置求解）、`permission_rule_*` / `condition_permission_service`（数据权限）、`condition_evaluator` 的非规则模型调用点（action/UI 可用性等） | 仅在语法/运算符/explain 适配上对齐，**不**把求解器/权限模型改造成决策表；不改其默认业务语义 | 领域语义不同：配置求解是约束传播、权限是安全策略；强并会破坏 SSOT 与安全边界 |
| **C. 暂不纳入 / 保持独立** | `omni_rules_dsl` / `omni_rule_engine` / `omni_policy_service` / `omni_order_rule_service`（电商策略 DSL，`channel_rule_service` 已是弃用壳）、`domain_rules.py`（跨通道硬编码不变量）、`container_rules.py`（装箱不变量）、`index_rule_engine.py`（索引推导）、`asset_rule_codes.py`/`asset_rule_params.py`（规则常量码）、`rule_chain.py`（实验实现）、`numbering`/`reverse_contract`（只读目录来源） | 不改引擎、不强制接决策表；如需规则中心统一展示，后续以只读 adapter 登记并单独评审 | 避免把"规则模型"膨胀成万能模型；`rule_chain` 明确零生产调用 |

### 12.2 新载体/新源接入必须同步的注册点（缺一不可）

新增 `decision_table` / `decision_definition` 不只是加 schema，必须同时打通下列链路；实施时按此 checklist 建子任务与守卫测试：

| # | 注册点 | 文件/位置 | 需要做什么 | 守卫/测试 |
|---|---|---|---|---|
| 1 | Schema 与迁移 | `meta/schemas/decision_table.yaml`、`decision_table_entry.yaml`、`decision_definition.yaml`、`decision_dependency.yaml`；迁移 `vNNN`（max+1） | 按元数据规范声明字段/semantics/audit/deletion_policy/hierarchy；经 schema generator 生成表，不手写 DDL；同步 `meta/generated/generated_schema.sql`（由生成器/预提交维护） | `schema_lint`、`declaration_gate`、迁移三件套 |
| 2 | 能力/分层基线 | `meta/config/bo_capability_baseline.yaml`、`meta/generated/bo_capability_matrix.yaml`、`meta/tests/layering_baseline.json` | 新 schema 映射到平台域（P01 `^rule_` 同域，建议显式 `^decision_table$`/`^decision_definition$` 等避免抢匹配）；新 service 登记 P01 层与 module patterns；运行 `gen_capability_matrix` + `layering_domain_guard` | `gen_capability_matrix --check --strict`、`test_layering_contract.py`、`test_bo_semantics_derivation.py`（若硬编码计数则同步） |
| 3 | 场景/载体注册 | `meta/core/rule_scenarios.py` | `SOURCE_ORDER` 增加 `decision_table`/`decision_definition`；新增 instrumented `ScenarioSpec`（含 `stage`/`handler`/`factor_keys`，`global_projection=False`）；`SOURCE_CARRIERS`/`READ_ONLY_SOURCES` 不为新源伪造覆盖 | `validate_registry()` 闭合测试；`test_rule_scenario_policy_fields.py` |
| 4 | 规则键 | `meta/core/rule_keys.py` | 新增 `decision_table_key(code)`、`decision_definition_key(key)`（格式仅此处定义）；`split_key` 自动识别新来源；更新 `RULE_TYPES` 映射（优先复用现有 `RuleType`，不复制来源枚举） | 新 key 生成/解析/未知前缀测试 |
| 5 | 动作/发布目标 | `meta/core/rule_targets.py`、`meta/services/rule_config_publish_service.py` | `RULE_TARGETS` 增 `decision_table`（含子表 entries 聚合描述）与 `decision_definition`（含子表 dependencies）；扩展发布服务的聚合读写/校验/发布/回滚 hook，保持**单一** draft→publish→rollback 状态机；补审计 object_id 规则 | 发布/回滚/历史/幂等/子表事务测试；既有 target 回归不变 |
| 6 | 规则目录 | `meta/services/rule_catalog_service.py` | `_ADAPTERS` 增加 `decision_table`/`decision_definition` 描述器（从表数据/编译器元数据生成，不静态复制）；补 `list_health`/`_available_actions` 链接（由 `rule_targets.links_for` 派生）；`_validate_view_config` 的 sources 双向等值自动要求视图同步 | 目录 source 覆盖/详情/筛选/健康测试 |
| 7 | 规则中心视图元数据 | `meta/schemas/rule_center_view.yaml` | `sources` 增新来源 label；按需增页签/列/筛选/试算动作；`not_instrumented` 来源不得进表格页签；筛选值域由代码注册表派生 | `test_rule_catalog_view*` / `_validate_view_config` 测试 |
| 8 | Trace/解释/模拟 | `meta/core/rule_trace_service.py`、`rule_explainer.py`、`meta/services/rule_simulate_service.py` | `_IMPLEMENTED_HANDLERS` 与 `_run_declared_handler` 增 `decision_table`/`decision_definition`；`RuleExplainer` 支持新 scenario（可传 `table_code`/`decision_key`，统一 8 字段信封）；`rule_simulate_service` 增分支：候选行/命中行/输出/explain，`baseline/draft` 对比，publish/rollback 失效缓存 | 枚举覆盖测试；试算/解释与真实执行一致性测试 |
| 9 | Dry-run | `meta/core/rule_dry_run.py` | 决策表 validation/default 使用显式快照纯逻辑求值（零 DB 写）；命名决策缺依赖快照时返回 `missing_context`，不查库伪造 | 零 DB 写断言；缺失上下文结构化返回 |
| 10 | 校验入口 | `meta/core/rule_declaration_validator.py` + `rule_overlap_check.py` | 新 schema 引用校验/`decision_type` 输出校验/依赖环/`unique` 疑似重叠；接入既有加载/发布门禁（错误码稳定） | 正/负向校验测试；错误含 table_code/entry_seq/decision_key |
| 11 | API 与前端 | `meta/api/rule_center_api.py`、`src/views/RuleCenterPage.vue`、`src/services/domain/X1/ruleCenterService.js`、`src/views/RuleCenter/*` | 只读列表/详情复用 `/api/v2/rules` + 新 source；试算扩展 `/api/v2/rules/simulate` 透传 `table_code`/`decision_key`；写操作复用 `/rules/config/draft|publish|rollback` 的 target；前端从 view-config/事实目录取列/算子/字段，不另建清单；新解决策表矩阵编辑/试算 UI | API 契约测试 + 前端 `ruleCenterService`/条件构建器单测（如有） |

**新源注册联动提醒**：`rule_scenarios.SOURCES` 变化会自动影响 `rule_keys.RULE_SOURCES`、`rule_catalog_service._validate_view_config`（要求 `rule_center_view.yaml` 的 `sources` 双向等值）、规则中心筛选选项；`RuleCatalogService` 漏 adapter 会显示 `not_instrumented` 占位并可能被视图校验拒绝。因此 3→4→6→7→8 必须同一次改动闭环。

### 12.3 现有组件逐项适配清单

| 组件（文件） | 当前状态 | 需要适配点 | 里程碑 |
|---|---|---|---|
| `meta/core/rule_predicate.py` | 已有 atom/组合/14 类算子与 explain；approval/notification/integration/contract_clause/task_assignee 都在用 | 增 `normalize_condition`/`validate_condition`/派生 `OPERATORS`；`condition_target` 兼容规范 `value` 键且不破旧优先级；`resolve_fact` 支持 `decisions.<key>.<field>`（M5）；拒绝未知算子/组合在加载期 | M1/M5 |
| `meta/core/rule_executor.py` (`RuleEngine`) | `MetaRule.condition` 走 `ExpressionEvaluator` 自由字符串；`hit_policy=first` 有运行期消费 | **不改**字符串表达式语义；保留 legacy adapter；结构化规则/决策表默认经 `rule_predicate` 模板；核对 `hit_policy` 运行期语义与 `rule_hit_policy` 文档一致（补契约测试，不新引擎） | M1 |
| `meta/services/condition_evaluator.py` / `meta/core/condition_converter.py` | 多调用点（权限/动作/旧数据），与 `rule_predicate` 语法不同 | 列调用点清单；仅规则模型结构化载体委托 `rule_predicate`；非规则调用点保留适配/差异测试；`condition_converter` 标为迁移适配器 | M1/TR-001 |
| `meta/core/rule_decisions.py` / `rule_action_matrix.py` / `rule_hit_policy.py` | typed decisions、封闭动作、命中策略/排序已存在 | `rule_decisions` 补 `DECISION_TYPES` 注册（类型→dataclass/必填字段）；决策表 adapter 引用 `rule_action_matrix` 允许动作；不扩命中词表 | M1/M4 |
| `meta/core/rule_declaration_validator.py` | 已有动作/hit_policy/生命周期/combine/keys/anchor/quantity/metric 等校验 | 增 `RULE_OPERATOR_INVALID`/`RULE_CONDITION_INVALID`/新结构化规则字段/度量/原子校验；接入新 schema 引用校验、决策表输出/重叠校验；不复制 owner 逻辑 | M1/M2/M4/M5 |
| `meta/core/rule_scenarios.py` / `rule_trace_service.py` | 10 个场景已注册；`_IMPLEMENTED_HANDLERS` 导入期闭合；trace handler 分派覆盖 default/state_transition/approval/control_parameter/line_type/sourcing/notification/integration/contract_clause/doc_flow 等 | 新源/场景注册；`TRACE_SCENARIO_HANDLERS` 与新 handler 同步；`SOURCE_ORDER` 增新源；确保每个 instrumented 场景 stage+handler 完备 | M3/M4/M5 |
| `meta/services/rule_catalog_service.py` | 10 个 adapter 已覆盖现有源；`numbering`/`reverse_contract` 只读；`state_machine` 经 `bo_yaml` 载体 | 补 `decision_table`/`decision_definition` adapter；来源状态从 `rule_scenarios` 与 adapter 派生；`list_health` 标记能力矩阵 | M3/M4/M5 |
| `meta/services/rule_simulate_service.py` | control_parameter/line_type/integration_route 完整；其余走 trace；缓存 30s；`invalidate_simulate_cache` | 统一输出信封（保留旧字段）；新场景分支；对未接入场景返回结构化 `unsupported(reason)`/`missing_context`；publish/rollback 触发缓存失效；试算不写库 | M3/M4/M5 |
| `meta/core/rule_explainer.py` | `SCENARIOS=('default','permission','state_transition','approval')`，统一信封 | 扩展支持所有 `RuleDecision` 类型及新 scenario（`decision_table`/`decision_definition`，可带上下文键），仍由同一 constructor 输出 | M3/M4/M5 |
| `meta/core/rule_dry_run.py` | 5 载体纯快照 dry-run（状态/字段校验/删除/取号/审批/字段策略） | 增决策表 validation/default 快照试算；命名决策在无依赖快照时返回 `missing_context`；保持零 DB 写 | M3/M4/M5 |
| `meta/services/rule_config_publish_service.py` + `meta/core/rule_targets.py` | `RULE_TARGETS` 3 个 target（control_parameter_value/line_type_assignment/contract_clause_rule），单表 draft/active 发布；前后端链接从 `rule_targets` 派生 | 两新 target；聚合子表（entries/dependencies）校验/保存/发布/回滚/历史；扩展 `_normalize`/`validate`/`_find_draft`/`_load`/`_active_rows`/`_rule_key`/`_history_object_id`；publish/rollback 调用新缓存失效；不复制发布状态机 | M4/M5 |
| `meta/api/rule_center_api.py` | `/rules` 列表/详情、`/rules/simulate`、`/rules/config/draft|publish|rollback|history`、`/bo/<type>/rules/explain`、trace API | 列表/详情自动支持新 source（catalog）；`/rules/simulate` 支持参数透传 `table_code`/`decision_key`（场景新分支）；写走 config target；错误码/鉴权/租户沿用；不新建平行菜单权限 | M4/M5 |
| `meta/schemas/rule_center_view.yaml` + 前端 `RuleCenterPage.vue` / `ruleCenterService.js` / `RuleCenter/*` | 已有规则中心页签/条件构建器；前端 `approvalPolicyConditions.js` 有 `OP_ALIASES`、`conditionRule/operators.ts` 按字段类型维护算子下拉 | view-config 增新源/页签/列；前端消费 view-config 与后端 `allowed_operators`/事实目录；新增决策表矩阵编辑与试算展示；决策表/命名决策详情编辑复用 config API；收敛前端重复算子表（目标：后端为唯一真源，前端只保留 UI 符号映射，M6 完成） | M4/M5/M6 |
| `meta/services/document_approval_service.py` | `evaluate_conditions` 单层 AND；策略按 priority/effective_from 排序；`rule_dry_run` 复用同谓词 | 支持审批策略条件引用 `decisions.<key>.<field>`：`resolve` 前由 `DecisionRuntime` 解析依赖并把结果注入 record；快照记录命中决策结果；explain/dry-run 传入相同上下文；不改变现有审批规则默认行为 | M5/M3 |
| `approval_policy_admin_service.py` | 已复用 `rule_predicate.OPERATOR_ALIASES/normalize_operator` | 校验/写库沿用统一算子白名单；条件行保持 `{field_id, operator, value}` 表达但校验器走规范化后的算子集合；不加 OR 语义（TBD-1） | M1 |
| `notification_rule_evaluator.py` / `integration_route_evaluator.py` / `contract_clause_rule_engine.py` / `task_assignee_resolver.py` | 已直接调用 `rule_predicate.evaluate`（部分做 node 转换） | 核对节点转换不丢失 `and/or/not/not_in/between/contains`；接入 `normalize_condition` 校验与统一 explain；决策表/命名决策可被这些调用方按需消费（先校验后接入，不强制改默认路径） | M1/M3/M4/M5 |
| `doc_flow_rule_store` / `control_parameter` / `line_type` / `sourcing` | 已有目录/场景/部分发布/试算 | 不新写目标（doc_flow 仍只读）；统一模拟输出/explain 字段与能力矩阵；保留既有 resolver 引擎，仅在其条件解析入口委托规范 AST（如适用） | M3 |
| `state_rule_meta` / `transition_engine` / `numbering_engine` | 状态/取号属规则场景或 dry-run 预览 | 解释/模拟能力矩阵登记（有 handler 或明确 `unsupported(reason)`）；不伪造 trace；状态守卫 eligible/explain 统一输出 | M3 |
| `config_rule` / `config_rule_term` / `item_structure_rule_engine` / `config_rule_guard_service` | 独立结构配置求解器（require/bind/exclude/negate/default/condition），固定结构，已有自身校验 R8/R9/R16 | **只共享**条件 AST 概念/explain 约定；不并入决策表、不改成 `rule_predicate` 求值；若新增 explain/dry-run 仅经专用 adapter | 边界（不在 M1–M6 主干） |
| 权限/电商/领域不变量等（`permission_rule_*`、`condition_permission_service`、`omni_rules_dsl`/`omni_rule_engine`、`domain_rules`、`container_rules`、`index_rule_engine`、`asset_rule_*`） | 各自模型/领域引擎 | **不纳入本 spec 改造**；如需统一展示，另立 adapter 评审；不得把它们的条件语法/词表复制进新规则契约 | 边界 |

### 12.4 分里程碑实施顺序（细化到可派工）

#### M1（P0）模型契约 + 条件 AST
1. `rule_predicate.py`：加 `normalize_condition`（键/列表/别名归一、保留旧值优先级）、`validate_condition`（未知 op/logic/空组/非法节点）、派生 `OPERATORS`（从现有别名/匹配函数派生）；为 `evaluate` 增加 `resolve_fact` 钩子（默认 `record.get`，M5 扩 `decisions.*`）。
2. `rule_decisions.py`：加 `DECISION_TYPES` 注册（6 类 Decision→dataclass/必填字段/允许的 explain 上下文）；不新建 Decision 类。
3. `rule_declaration_validator.py`：新错误码并只调用 owner 校验函数；对存量 schema 做扫描，存量不合规项形成兼容清单/迁移，不静默降级；`meta/tests/test_rule_model_contract.py` 做 SSOT 闭合断言（含 `rule_predicate`/`rule_hit_policy`/`rule_action_matrix`/`rule_decisions`/`rule_scenarios`）。
4. 评估 `condition_evaluator`/`condition_converter` 调用点：仅规则模型结构化载体接 `rule_predicate`，非规则调用点保留并补差异测试；`MetaRule.condition` 字符串继续走 `ExpressionEvaluator`。
5. 测试：`test_rule_condition_ast.py`（14 算子、and/or/not、嵌套、空值/类型、explain 顺序/全量求值）、既有 `test_rule_predicate.py` 回归。

#### M2（P0）命中语义 + 重叠检查
1. 实现 `meta/core/rule_overlap_check.py` 纯函数：单字段区间/枚举/空值约束可满足性；`exact/suspect/disjoint/unknown` 分级；生效期区间交叠判定；组合节点保守 unknown。
2. 接入 `rule_declaration_validator.validate_hit_policies`（exact 保持 ERROR）与审计/规则中心报告（suspect WARNING，不阻断存量）；测试边界：`>100` vs `>=100`、区间/枚举、生效期不相交、OR/不支持表达式 unknown。
3. 场景字段守卫测试：校验 `rule_scenarios` `trace_policy`/`selection_hit_policy` 值域及旧字段清理；回写 research/文档若仍有旧术语。

#### M3（P0）解释/模拟覆盖
1. 建立 `rule_scenarios.SCENARIOS` × `rule_catalog_service` 来源能力矩阵（`instrumented/explain/simulate/reason`）；对每个未覆盖项补 handler 或显式 `unsupported(reason)`，不得返回假数据。
2. 扩展 `RuleExplainer` 覆盖全部 `RuleDecision` 类型/场景，统一信封构造器；`rule_simulate_service` 统一输出 `{scenario,candidates,selected,decisions,explain,unmatched_reason,source_version}` 并保留旧 key 兼容。
3. 适配调用方：`document_approval_service`/`rule_dry_run`（条件 explain 与模拟一致）、`integration_route_evaluator`（候选完整）、`notification_rule_evaluator`、`contract_clause_rule_engine`、`task_assignee_resolver`；`state_machine`/`numbering`/`reverse_contract` 给真实 handler 或显式只读说明。
4. 测试：枚举覆盖测试、每类 Decision 的 explain 契约测试、模拟缺上下文返回结构化错误、缓存失效测试。

#### M4（P1）决策表
1. Schema/迁移：`decision_table.yaml`、`decision_table_entry.yaml`（按 §9.4/§9.7 元数据规范）；迁移取当时 max+1；生成表/生成物；更新能力矩阵、layering baseline/domain patterns；跑 schema lint/declaration gate。
2. 内核：`meta/core/decision_table_compiler.py`（规范 AST 校验、canonical JSON 稳定序列化、行序 `seq ASC, id ASC`、`rule_predicate.evaluate` + `rule_hit_policy.select`、typed decision 适配 validation/default/integration_route）；`meta/services/decision_table_service.py`（CRUD facade、只读列表、试算、字段引用索引）；缓存按发布版本失效。
3. 发布/目标：`rule_targets` + `rule_config_publish_service` 聚合发布 decision_table（含 entries）、校验/审计/回滚；`invalidate_*` 接入；`rule_catalog_service` adapter、`rule_scenarios` 新源/场景、`rule_keys` 新 key、`rule_center_view.yaml`、trace/simulate/explain/dry-run 分支。
4. API/前端：复用 `/rules` 与 `/rules/config/*`、扩展 `/rules/simulate` 参数；`RuleCenterPage`/`ruleCenterService` 支持决策表列表/行编辑/试算展示；条件编辑复用后端算子/字段目录（M6 收口前端重复算子表）。
5. 测试：三类 decision_type 端到端（配置→发布→触发→typed decision→dispatcher/调用方）、`first/all/unique` 语义、非法 AST/output/字段/动作加载失败、发布/回滚、缓存失效、迁移三件套、试算=真实执行一致性。
6. 实施注意：`rule_center_view.yaml` 的 `sources` 必须与 `rule_scenarios.SOURCES` 双向等值；新源不放进 `not_instrumented`；`RULE_TYPES`/目录 descriptor 的 `rule_type` 在现有 `RuleType` 内映射，不新建枚举。

#### M5（P1）命名决策
1. Schema/迁移：`decision_definition.yaml` + `decision_dependency.yaml`（按 §9.5/§9.7：显式 `source_kind` 列组合 + 子表依赖，删除保护）；迁移 max+1。
2. 运行时：`meta/core/decision_runtime.py`（来源解析、DAG 拓扑/环/缺依赖校验、请求级结果缓存、`decisions.<key>.<field>` 事实解析、发布失效）；`rule_predicate.resolve_fact` 接入路径解析，禁止未声明字段；`rule_chain` 保持零生产调用。
3. 发布/目录/视图：`rule_targets`/`rule_config_publish_service` 聚合 target；`rule_scenarios`/`rule_keys`/`rule_catalog_service`/`rule_center_view`/trace/simulate/explain/dry-run 注册。
4. 调用点适配：`document_approval_service` 在 `resolve` 前解析策略引用的决策并注入条件上下文/快照；校验/路由调用方按需显式接入；`rule_dry_run` 要求显式决策快照，缺失返回 `missing_context`。
5. 测试：拓扑序、环/未知 key/停用依赖/非法输出字段路径负向用例；跨对象复用一致性；发布/回滚缓存失效；`rule_chain` 静态守卫；`rule_center_view` 注册闭合测试。

#### M6（P1）事实目录 + 审计
1. `meta/core/rule_fact_catalog.py`（从 registry/schema 派生字段/度量/安全原子/命名决策输出；只读，不落库）+ `meta/services/rule_fact_catalog_service.py`（给条件构建器/校验/试算用）。
2. 校验器对新增结构化规则/决策表强制目录内引用；存量形成兼容清单，不突然阻断。
3. `meta/tools/rule_model_audit.py`：输出 `overlaps`、`capability_matrix`、`decision_table_vectors`、`counts` JSON；为发布评审/CI 提供输入，不自动改配置。
4. 前端：`ConditionRuleBuilder`/`ApprovalPolicyPanel`/`approvalPolicyConditions.js`/`conditionRule/operators.ts` 改为消费后端事实目录/`allowed_operators`/view-config；UI 仅保留符号展示映射，不再维护第二份业务算子/字段清单；补前端单测。
5. 测试：目录与 schema registry 全量一致性；审计样本用例（预置重叠/缺口/决策表向量）；新增规则目录校验正反向。

### 12.5 总体验收补充（适配完整性）

- [ ] `rule_scenarios.SOURCES`、`rule_keys.RULE_SOURCES`、`rule_center_view.yaml.sources`、`rule_catalog_service._ADAPTERS` 四者对新源一致（有专门闭合测试）。
- [ ] `rule_targets` + `rule_config_publish_service` 新 target 的 draft/publish/rollback/history 全链路测试，且 publish/rollback 同时失效 simulate/decision runtime 缓存。
- [ ] `rule_trace_service._IMPLEMENTED_HANDLERS` 包含新场景 handler；trace/explain/simulate 对同一决策返回同源候选/命中/解释（避免两套求值）。
- [ ] `RuleExplainer` 统一信封覆盖 6 类 `RuleDecision`；`rule_model_audit` 的能力矩阵无未登记来源。
- [ ] 新增 schema 通过 `schema_lint`/`declaration_gate`/`gen_capability_matrix --check --strict`/`test_layering_contract.py`/layering guard；迁移通过临时库三件套；`test_bo_semantics_derivation.py` 若受影响同步更新。
- [ ] 审批/校验/路由对命名决策的接入不改变未引用 `decisions.*` 的既有行为；`rule_dry_run` 仍零 DB 写。
