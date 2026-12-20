# Spec：规则模型演进（模型契约 · 条件 AST · 决策表 · 命名决策）

> 版本：v1.1（M1–M6 已落码 2026-12-18；M9-0/M9a/M9d 已落码；2026-12-19 状态同步与相邻对象 SSOT 复核）｜ 日期：2026-12-19
> 关联：[头部产品规则模型研究](./research-rule-model-head-products-2026-12-18.md)、[规则模型 Spec](./spec-rule-model-2026-11-10.md)、[规则模型适用范围](./spec-rule-model-scope-2026-12-03.md)、[规则配置头部产品研究](./research-rule-config-head-products-2026-12-16.md)
> 原则：复用现有 flat `RuleEngine`、`rule_predicate`、`rule_hit_policy`、`RuleDecision`、`RuleDispatcher`、`RuleExplainer`；不新增第二套求值引擎；不扶正实验性 `rule_chain`。

---

## 0. 实现契约摘要（执行期只读本节）

| 里程碑 | 交付 | 关键契约 | 验收 |
|---|---|---|---|
| M1（P0） | 模型契约 + 条件 AST 归一 | 不新建平行词表模块：`rule_predicate`（统一 atom/group/not 归一/求值/explain/运算符白名单）为条件唯一 owner；`rule_decisions` 补 `DECISION_TYPES` 注册；契约测试 + 文档作为跨模块校验；可选 facade 仅 re-export 且禁止被 owner 反向 import | 条件求值/explain 对 approval、structured rules/决策表行同源；未知运算符/字段加载期报错；legacy 字符串表达式保留既有 `ExpressionEvaluator` 适配边界 |
| M2（P0） | 命中语义与重叠检查 | `rule_hit_policy` 保持 `first/all/unique`，`order_by` 唯一真源；新增 `rule_overlap_check.py`（精确重叠 ERROR 保持，语义重叠分级；TBD-4 评审后 exact/suspect 默认阻断见 §13.4） | >100 vs >=100、区间/枚举/生效期重叠可检出；`rule_scenarios` 的 `trace_policy`/`selection_hit_policy` 无残留旧字段 |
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
- 不在本 spec 实施生效期历史快照、AI 自动建模、DMN 导入导出（P2 另立 spec）；TBD-3 仅做平台自身规则模型 bundle 导出/导入（§13.3），不等同于 DMN 互操作。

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
  - 审批策略默认维持 R2 单层 AND；TBD-1 评审采纳**受控一层 OR-of-AND 分组**（`condition_mode=all|any_group`，`any_group` 为组内 AND、组间 OR；不开放任意嵌套/NOT，见 §13.1），未显式启用 `any_group` 的策略行为不变；决策表行可用 OR 行或组合节点表达（由决策表字段/适配器约束）。
  - `condition_converter` 仅保留为历史字符串→结构化条件的迁移适配器，不再作为运行期独立求值路径；`condition_evaluator` 的**规则模型结构化载体**统一委托 `rule_predicate`；权限/UI 可用性等非规则模型调用点不强行改语义，先登记调用点清单，按语法差异用例逐步收敛。
  - `MetaRule.condition`（`RuleEngine`/`ExpressionEvaluator`）和 `RuleCondition` 的结构化字段是两种方言：`rule_predicate` 只作为结构化条件规范；自由字符串表达式保留现有 `ExpressionEvaluator` 适配器，不强行改写成 AST；决策表行新增时强制走规范 AST。规范 AST 归一入口放在 `rule_predicate.py` 内，避免新建模块反向依赖求值器。
- **验收标准**：
  - 同一条件以 approval 行格式、`MetaRule` 结构化条件、决策表行格式输入，经 `normalize_condition()` 后 `evaluate()` 得到相同 `passed` 与相同顺序的 `explain[]`（每项固定 `field/op/expected/actual/passed`）。
  - 加载期校验：未知 operator、未知组合 logic、空 children 的非法组合、引用不存在字段/度量/原子（新规则）返回稳定 error code（如 `RULE_OPERATOR_INVALID` / `RULE_CONDITION_INVALID`），不得运行期静默按不命中处理；存量扫描发现的合法历史写法登记适配规则或迁移清单。
  - 测试覆盖：14 类运算符、类型对齐/空值、`and/or/not`、嵌套、`between`/`in`/`like` 边界、explain 完整性（全部子节点求值不短路）。
- **优先级**：Must

### FR-003 命中语义与重叠检查增强（M2）

- **描述**：
  - 保持 `rule_hit_policy` 的封闭词表 `first/all/unique` 与 `ORDER_BY=[priority DESC, effective_from DESC, id DESC]`；TBD-5 评审确认**不新增 `priority` 命中策略**（`priority` 仅作为固定排序字段），`collect` 延后并设触发门禁（§13.5）。
  - 保留现有 `validate_hit_policies`：非选择型规则非法声明返回 `RULE_HIT_POLICY_UNSUPPORTED`；`unique` 文本相等重叠返回 `RULE_OVERLAP`（ERROR 行为不变）；TBD-4 评审后将可证明的 `suspect` 重叠也纳入发布阻断（`RULE_OVERLAP_CONFLICT`，§13.4；M2 基线实现为 WARNING）。
  - 新增纯逻辑模块 `meta/core/rule_overlap_check.py`：
    - 对 `hit_policy=unique` 的规则对做字段约束可满足性分析：支持单字段 `eq/ne/in/not_in/gt/ge/lt/le/between/is_null/is_not_null` 的数值区间与枚举集合；组合节点保守处理（无法判定则标 `unknown`）；
    - 结论分级：`exact`（文本归一相等，沿用 ERROR）、`suspect`（可证明存在同时满足两条规则的输入，如 `> 100` vs `>= 100`、区间相交、同值枚举、生效期相交）、`disjoint`（可证明不重叠）、`unknown`（表达力不足，提示人工评审）；
    - 生效期区间（`effective_from/effective_to`）参与判定，区间不交则不报重叠。
    - **评审后默认门禁（TBD-4，§13.4）**：`hit_policy=unique` 时 `exact` 与 `suspect` 默认阻断发布，`unknown` 保留 WARNING；`strict` 模式再将 `unknown` 升级为阻断；历史例外只能经带有效期/原因的 allowlist 豁免并留痕。
  - `rule_scenarios.SCENARIOS` 已拆分为 `trace_policy` / `selection_hit_policy`，本里程碑只做全仓残留清理与守卫测试，不再重命名。
- **验收标准**：
  - `rule_overlap_check` 单测覆盖：`>100` vs `>=100` → suspect；`>100` vs `<=100` → disjoint；`in [a,b]` vs `eq a` → suspect；不同生效期 → disjoint；带 OR 组合 → unknown/保守；
  - 规则列表/试算/审计工具可读取分级报告；按 TBD-4 评审结论，`unique` 的 `exact/suspect` 默认阻断发布，`unknown` 保留 WARNING；历史豁免需 allowlist 留痕（§13.4）；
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
    - `meta/schemas/decision_table.yaml`（表 `decision_tables`）：`code`（唯一 slug）、`name`、`object_id`（作用对象，必填）、`decision_type`（封闭值域由 `rule_decisions.DECISION_TYPES` 派生，MVP：`validation | default | integration_route`；TBD-2 评审确认决策表载体保持这三类，统一规则模型的其他 Decision 类型由专用载体承载，不在此扩展，见 §13.2）、`hit_policy`（词表引用 `rule_hit_policy.SELECTION_POLICIES`）、`status`/`version`/`effective_from/effective_to`（字段语义与既有配置发布对象对齐）、`description`、`previous_ids`；`aspects: [audit_aspect]`、`semantics.category: business_config`、显式 `deletion_policy`（含 id）；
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
  - `hit_policy=first/all/unique` 语义测试；`unique` 复用 `rule_overlap_check` 对表行分级校验：`exact/suspect` 默认阻断发布，`unknown` WARNING（`strict` 阻断），历史例外走 allowlist（§13.4）；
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
- 审批策略默认 `condition_mode=all` 维持现有 AND 语义；TBD-1 评审允许显式 `condition_mode=any_group` 的一层 OR-of-AND 分组（组内 AND、组间 OR，不支持任意嵌套/NOT，见 §13.1）；决策表表达 OR 使用多行或组合 AST。
- `rule_key`/`decision_key` 一经发布不得复用；重命名走别名/`previous_ids` 规则。

### 7.3 假设
- 规则中心/配置发布服务具备现有的 draft/active 状态与 audit 机制，可扩展新 target。
- 决策表 MVP 的 validation/default/integration_route 覆盖首批业务场景；TBD-2 评审确认不在本 spec 扩展 approval/state_guard/assignment，其他类型继续由统一规则模型下的专用载体承载（§13.2）；如未来有表格建模需求，按“同一 typed decision + dispatcher 适配器”另立增量 spec。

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
| M8 单一事实与元数据整改 | P1/P2 | M1–M6 | 算子元数据/字段能力矩阵唯一源；决策表子词表 owner 化；发布字段 schema 派生；元数据守卫测试 | 见 §14；M7b/M7c 前置依赖 M8a/M8b/M8c |
| M7 TBD 评审增量 | P0/P1 | M1–M6、M8（M7b 依赖 M8b/M8c；M7c 依赖 M8c/枚举 owner） | TBD-4 unique 阻断 + allowlist；TBD-3 bundle 导出/导入；TBD-1 审批一层 OR 分组 | 见 §13.6；TBD-2/5 不新增实现 |
| M9 Customizing 平台化（上下文/字段/包/参数基座） | P1 | M1–M8（M9c 依赖 M7b/M8c；bundle v2 兼容 v1） | M9a 定制上下文与决策变体解析；M9b 自定义字段事实接入；M9c Rule Package / ALM 分层与严格生产门禁；M9d 参数型 customizing 复用 control_parameter 两表 | 见 §15.1–§15.3、§15.7、§15.10；bundle v1 回归保持通过 |
| M10 Customizing 扩展与运维（受控扩展/表单行为/管理体验） | P2 | M9（M10a 可在 M8 后独立；M10b 需契约评审） | M10a 受控扩展注册表；M10b field policy 输出契约（gated）；M10c 规则运营 UX（测试场景/影响分析/Excel/差异） | 见 §15.4–§15.6；不引入任意脚本/第二执行引擎 |
| P2 | Future | M1–M6 | 生效期快照 / AI 建模 / DMN 映射 / `collect` 聚合 | 另立 spec |

---

## 9. 详细设计（RFC）

### 9.1 现状分析与改造点

| 现状 | 问题 | 改造 |
|---|---|---|
| `rule_predicate.evaluate` 支持 atom/list/`{logic:and\|or\|not, children}` | 但 approval 列表只 AND；`condition_converter`/`condition_evaluator` 另算；`MetaRule.condition` 为自由字符串 | M1 以 `rule_predicate` 为规范 AST，新增 `normalize_condition`/`validate_condition`；structured 载体统一；legacy expr 保留适配 |
| `MetaRule` 治理字段已齐；`rule_hit_policy` 已封闭词表；`validate_hit_policies` 有 UNSUPPORTED/OVERLAP | unique 只做文本归一相等；无法识别区间/枚举/生效期 | M2 新增纯逻辑 `rule_overlap_check`（M2 基线 suspect 为 WARNING）；TBD-4 评审后按 §13.4 将 exact/suspect 默认阻断发布、unknown 保留 WARNING |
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

| ID | 问题 | 评审结论（2026-12-18） | 状态 |
|---|---|---|---|
| TBD-1 | 审批策略是否开放 OR 分组条件 | 默认 R2 单层 AND 不变；**受控开放一层 OR-of-AND 分组**（`condition_mode=all\|any_group`，组内 AND、组间 OR；不支持任意嵌套/NOT），历史策略不改变；详见 §13.1 | 评审通过，增量实现 M7c（P1） |
| TBD-2 | 决策表 MVP 是否包含 approval/state_guard/assignment 适配 | 统一规则模型已覆盖 6 类 typed decision；决策表仅作为其中一种载体，保持 MVP 三类 `validation/default/integration_route`，**不扩展**；不新增平行模型；详见 §13.2 | 评审通过，定稿不扩展 |
| TBD-3 | 决策表/命名决策的配置载体 | 运行期真源保持 DB BO schema + `rule_config_publish_service`，不做纯 YAML 运行期；**增补确定性 bundle 导出/校验/导入（只写 draft）与 CI 门禁**；详见 §13.3 | 评审通过，运行期已实施；bundle 增量 M7b（P1） |
| TBD-4 | `unique` 语义重叠是否默认阻断发布 | 调整为**分级默认门禁**：`exact` 与可证明 `suspect` 默认阻断发布，`unknown` 保留 WARNING；`strict` 升级 unknown；历史例外走带有效期 allowlist；详见 §13.4 | 评审通过，变更默认（P0，M7a） |
| TBD-5 | 是否需要 `priority`/`collect` 命中策略 | **不新增 `priority` 命中策略**（`priority` 仅为 `ORDER_BY` 排序字段）；`collect` 延后，满足 §13.5 触发条件后另立增量；`first/all/unique` 与决策表行序保持 | 评审通过，不新增实现 |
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
- [x] TBD-1（M7c）：审批策略 `condition_mode=all\|any_group` 落地；默认 `all` 行为不变，`any_group` 一层 DNF（组内 AND、组间 OR）通过配置/运行期/explain/试算/快照/测试。
- [x] TBD-3（M7b）：规则模型 bundle 导出/校验/导入（只写 draft）+ CI 命令 + round-trip hash 测试；不提供纯 YAML 运行期。
- [x] TBD-4（M7a）：`hit_policy=unique` 的 `exact/suspect` 默认阻断发布、`unknown` WARNING、`strict` 升级、allowlist 过期/留痕与存量迁移报告通过。
- [x] TBD-5：命中策略词表仍为 `first/all/unique`，不存在 `priority` 别名；`collect` 未达 §13.5 触发条件前不实现（守卫测试已补）。
- [x] M8a：算子展示/别名与字段类型 × 算子能力矩阵唯一 owner（§14.1）；后端 catalog 与前端渲染/归一契约测试通过，legacy SQL 矩阵不再作为规则模型能力真源。
- [x] M8b：决策表输出类型/严重级子词表回归 `rule_decisions` owner，编译器/目录/前端 `decision_meta` 无重复字面量（§14.2）。
- [x] M8c：`decision_table`/`decision_definition` 发布字段由 schema 元数据派生，`RULE_TARGETS.value_fields`/发布归一/bundle 无手工双写并有契约测试（§14.3）。
- [x] M8d：元数据一致性守卫纳入 `rule_model_audit` 与测试（§14.4）；TBD 增量落地前先满足对应 owner 元数据要求。
- [x] M9a（P1，已落码 2026-12-18/19：提交 `9f0b4b91`/`a1e96672`/`3c4972fa`/`e5092514`）：定制上下文与决策变体解析（§15.1、§15.12.5）；变体 schema/发布/运行期解析/explain/试算/API/前端/审计闭环，context 不得跨租户；审批策略与变体共用 `matches_scope`/`specificity_key` 的 parity 测试通过。
- [x] M9b（P1，2026-12-19 已落码 M9b-0/1/2 + M9b-3 收口）：自定义字段事实接入（§15.2）；`rule_custom_field` schema/迁移 v619、字段元数据经统一 provider/事实目录、生命周期/别名/引用保护、bundle v2 `required_custom_fields` 自动派生与漂移拒绝、缓存失效；补充管理 API `/api/v2/rules/custom-fields...`（CRUD/rename/status/references）与 Rule Center「自定义字段」页签 UI（`CustomFieldsPanel.vue`、`rule_center_view.yaml` `custom_fields` tab、`customFields.spec.js` 3 passed）及 `previous_ids` 运行期读路径别名解析；验证：`test_rule_m9b_custom_fields.py` 8 passed、`test_rule_custom_field_api.py` 2 passed、`test_rule_m9b_alias_runtime.py` 3 passed、`test_rule_center_view_contract.py` 40 passed、ESLint 通过、schema_lint 通过、`rule_model_audit --strict` 通过。
- [ ] M9c（P1，Deferred — ADR-0002；**M9c-0 补完 2026-12-19，M9c-1/M9c-2 仍不排期**）：Rule Package / ALM 分层（§15.3、§15.7）；ADR Q1–Q7 已定稿；owner 纯函数（`build_package_code`/`validate_package_code`、base publisher 白名单、partner namespace、依赖环检测、严格模式开关）已落码，契约测试 `test_rule_m9c0_package_owner.py`；M9c-1/M9c-2 继续受触发门禁约束，相邻对象不纳入。
- [x] M9d（P1，已落码 2026-12-18/19：提交 `861c26fb`/`96aa5034`/`4365ba79`）：参数型 Customizing 复用控制参数两表（§15.10、§15.12.3）；不新增 `xxcustomizings` 宽表，完成 context→参数维度适配、全写路径守卫收敛、解释/试算接线、value_type/标签元数据收口（§15.11 M9d-3）、存量直读 SQL 收敛与语义对齐（§15.12 M9d-4）及 SSOT 契约测试。
- [x] M10a（P2，2026-12-19 已落码）：受控扩展注册表（§15.4）；`rule_extensions.py` 契约化 fact/metric/action 扩展、租户白名单、异常/超时隔离、禁用回退、审计事件与 explain trace；`rule_dispatcher.dispatch` 已接 action_handler，`/api/v2/rules/health` 暴露 `extensions.health_summary()`；不提供任意脚本/第二词表/第二动作矩阵；验证：`test_rule_m10a_extensions.py` 8 passed、`test_rule_dispatcher.py`、`rule_model_audit --strict` 通过。
- [ ] M10b（P2，gated；**M10b-0 契约已落码 2026-12-19**）：field policy 输出契约（§15.5）；M10b-0 完成存量 FieldPolicy 能力盘点、优先级/权限/fail-open 纯契约（`rule_field_policy_contract.py` + `test_rule_m10b0_field_policy_contract.py`），未注册 typed decision、未新增 API/UI；M10b-1+ 仍需明确 UI 行为需求并通过 action/typed-decision 契约评审后放行，不改变 TBD-2 决策表三类范围。
- [x] M10c（P2，2026-12-19 已落码）：规则运营管理体验（§15.6）；**服务层+API+UI 已落码**：`rule_ops_service.py`（测试场景保存/试算、CSV 导出与仅写 draft 导入、where-used、draft/active 与 bundle diff、租户/角色与审计）+ `rule_center_api.py` `/api/v2/rules/ops/...` 路由（复用 `rule_center:read/write` 权限）+ `RuleOpsPanel.vue` 决策编辑抽屉运营入口（场景/CSV/差异/影响）；CSV 列由 `decision_table_entry` schema 派生并接入 `rule_model_audit` 守卫；导入按 §15.6 复用 owner `save_draft` 只写 draft（DataAdapter data 轨仅用于 BO 业务数据记录，不承接决策表配置草稿，避免第二导入器/绕过发布校验）；where-used 已补审批策略条件引用扫描；验证：`test_rule_m10c_rule_ops.py` 5 passed、`test_rule_ops_api.py` 2 passed、`ruleOps.spec.js` + `decisionConfig.spec.js` 11 passed、ESLint 通过、`rule_model_audit --strict` 通过。
- [x] M9-0d（P1，2026-12-19 已落码）：元数据守卫补强（§15.14）；`rule_model_audit --strict` 覆盖 `PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS`、`decision_meta.customization` ↔ owner+schema、前端生产代码轴/维度硬编码扫描；负向测试必须失败。
- [x] M9a-3b（P1，2026-12-19 已落码）：前端变体轴元数据闭环（§15.14 F1）；`DecisionConfigEditor.vue`/`decisionConfig.js` 移除 `scope_*` 硬编码，按 `meta.customization.axes` 动态初始化/渲染/提交，补动态轴与静态扫描契约测试。
- [x] M9a-3c（P2，2026-12-19 已落码）：决策配置编辑器元数据补全（§15.14 F2）；`decision_meta` 派生 entry/dependency 字段标签与变体候选列，前端替换硬编码标签/列清单。
- [x] M9/M10 SSOT 守卫（2026-12-19 收口）：`BUNDLE_SPECS`/`AXIS_SPECS`/`CustomFieldSpec`/`PACKAGE_MANIFEST_FIELDS`/错误码 owner 契约、schema/view/前端硬编码/运营 CSV 列派生一致性检查与负向测试已接入 `rule_model_audit --strict`（§15.0.1、§15.8、§15.9、§15.11、§15.13）；M9a/M9b/M9d/M10a/M10c 增量已覆盖；M9c 因 ADR-0002 Deferred 不实施包/ALM 运行时守卫（owner 词表守卫已就绪），M10b 仍 gated；每个新 schema 仍须通过 §15.11.4 元数据门禁与 §15.13 迁移门禁（版本唯一、`migration_equivalence --check`、`pg_readiness_report`、>585 迁移 `migrate_pg`）；不得出现 `manifest_json` 依赖、第二套字段/轴/枚举或服务直读 schema YAML。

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
| `approval_policy_admin_service.py` | 已复用 `rule_predicate.OPERATOR_ALIASES/normalize_operator` | 校验/写库沿用统一算子白名单；条件行保持 `{field_id, operator, value}` 表达但校验器走规范化后的算子集合；默认 `condition_mode=all` 保持单层 AND；TBD-1 评审增量支持 `any_group` 一层 OR-of-AND 分组（§13.1） | M1/M7c |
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
2. 接入 `rule_declaration_validator.validate_hit_policies`（exact 保持 ERROR）与审计/规则中心报告；M2 基线 suspect WARNING，TBD-4 评审后按 §13.4 将 `unique` 的 `exact/suspect` 默认阻断发布、`unknown` 保留 WARNING；测试边界：`>100` vs `>=100`、区间/枚举、生效期不相交、OR/不支持表达式 unknown、allowlist 过期/留痕。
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

- [x] `rule_scenarios.SOURCES`、`rule_keys.RULE_SOURCES`、`rule_center_view.yaml.sources`、`rule_catalog_service._ADAPTERS` 四者对新源一致（有专门闭合测试）。
- [x] `rule_targets` + `rule_config_publish_service` 新 target 的 draft/publish/rollback/history 全链路测试，且 publish/rollback 同时失效 simulate/decision runtime 缓存。
- [x] `rule_trace_service._IMPLEMENTED_HANDLERS` 包含新场景 handler；trace/explain/simulate 对同一决策返回同源候选/命中/解释（避免两套求值）。
- [x] `RuleExplainer` 统一信封覆盖 6 类 `RuleDecision`；`rule_model_audit` 的能力矩阵无未登记来源。
- [x] 新增 schema 通过 `schema_lint`/`declaration_gate`/`gen_capability_matrix --check --strict`/`test_layering_contract.py`/layering guard；迁移通过临时库三件套；`test_bo_semantics_derivation.py` 若受影响同步更新。
- [x] 审批/校验/路由对命名决策的接入不改变未引用 `decisions.*` 的既有行为；`rule_dry_run` 仍零 DB 写。

---

## 13. TBD 评审结论与增量规格（2026-12-18 评审采纳）

> 评审依据：`research-rule-model-head-products-2026-12-18.md` 头部产品研究 + 当前 M1–M6 实现盘点。
> 本节是 §10 的细化与后续增量契约：
> - **TBD-1**：受控一层 OR-of-AND 分组（增量 M7c）；
> - **TBD-2**：确认统一规则模型，决策表保持三类输出、不扩展（无代码增量）；
> - **TBD-3**：运行期保持 DB + 发布服务，增补 bundle 导出/校验/导入（增量 M7b）；
> - **TBD-4**：`unique` 可证明重叠默认阻断发布（默认策略变更 M7a）；
> - **TBD-5**：不新增 `priority` 命中策略，`collect` 设触发门禁（无代码增量）。
> M1–M6 已验收行为保持不变，除 TBD-4 明确变更默认门禁、且以存量报告 + allowlist 过渡。

### 13.0 TBD-2：统一规则模型答复（先定边界）

**问题：我们是用统一的规则模型吗？**

是。M1–M6 后，规则模型统一在以下五层契约上，所有载体共用 owner，不按载体各造一套求值语义：

| 层 | 统一契约 / owner | 说明 |
|---|---|---|
| 事实 | BO schema / registry / `rule_fact_catalog` / `rule_atoms` / `decisions.<key>.<field>` | 字段、度量、安全原子、命名决策输出统一解析 |
| 条件 | `rule_predicate`（规范 AST + 归一/校验/求值/explain） | `and/or/not` 与 14 类算子；legacy 字符串表达式保留适配边界 |
| 规则集 | `rule_hit_policy`（`first/all/unique` + 固定 `ORDER_BY`）/ `rule_combine_mode` | 命中策略/顺序显式化，禁止服务内自写排序/首条 |
| 输出 | `rule_decisions.DECISION_TYPES`（6 类 typed decision） | validation/approval/assignment/default/state_guard/integration_route |
| 动作与解释 | `rule_action_matrix` + `RuleDispatcher`；`RuleExplainer`/trace/simulate/dry-run | 决策与副作用分离；统一 explain 信封 |

**统一规则模型 ≠ 所有载体都产出所有 Decision 类型**：

- `decision_table` 是一种**配置型建模载体**，其 `decision_type` 是该载体的输出白名单；MVP 仅允许 `validation/default/integration_route`，其余类型继续由各自专用载体承载：
  - `approval`：`approval_policies` + `DocumentApprovalResolver`（策略优先级、版本、步骤链、快照语义）；
  - `state_guard`：状态机守卫 / `transition_engine`；
  - `assignment`：任务指派 resolver。
- 这些专用载体已复用同一事实/条件 AST/typed decision/explain 契约；命名决策（`decision_definition`）可引用 `decision_table` 或 `rule_set`，并可作为 `decisions.*` 事实被审批策略消费。
- 因此，**TBD-2 评审结论：保持决策表 MVP 三类，不扩展 `approval/state_guard/assignment`，不新建平行 Decision 类或第二执行循环。**

未来若出现明确业务需求（需要表格化维护 `state_guard/assignment`），必须另立增量 spec，并满足：

1. 在 `rule_decisions.DECISION_TYPES` 既有 typed decision 上补齐该类型输出契约与校验（不新造 Decision 类）；
2. 通过既有 consumer/dispatcher 接入，禁止决策表直接写副作用；
3. `approval` 进入决策表必须额外论证步骤链、优先级、版本/快照保持同源，默认不做；
4. 同步补 `explain/trace/simulate/dry-run`、能力矩阵、负向校验与端到端测试。

**验收守卫**：契约测试断言 `decision_table` 允许类型恒等于 `('validation','default','integration_route')`，`rule_decisions.DECISION_TYPES` 仍为 6 类且双向闭合；非法 decision_type 发布/加载期拒绝；不新增源码中硬编码的第四类。

### 13.1 TBD-1：审批策略受控一层 OR 分组（M7c，P1）

**目标**：在保持审批策略历史默认行为不变的前提下，支持常见业务表达式 `(A AND B) OR (C AND D)` 的一层 DNF（OR-of-AND），不引入任意嵌套表达式。

**非目标**：

- 不开放任意深度嵌套括号、组内 OR、任意 `NOT` 组合；
- 不将审批策略改为通用表达式树/决策表；跨策略选择仍由既有 `priority DESC, effective_from DESC, id DESC` + 生效期决定；
- 不改变审批步骤/金额分段/快照语义。

**数据模型**：

- `approval_policies` 新增列 `condition_mode`：`VARCHAR(16) NOT NULL DEFAULT 'all'`，封闭值 `all | any_group`；同步 `approval_policy` schema、SQLite/PG 生成基线及新迁移（migrate/verify/rollback 三件套）。
- 现有 `approval_policy_conditions.group_no`、`logic` 继续使用：
  - `logic` 仍只允许 `and`（每行 `logic != 'and'` 仍拒绝，错误码 `APPROVAL_CONDITION_LOGIC_INVALID`）；
  - `group_no` 为正整数，默认 `1`；非法值报 `APPROVAL_CONDITION_GROUP_INVALID`；
  - `condition_mode` 非法值报 `APPROVAL_CONDITION_MODE_INVALID`。

**语义**：

| condition_mode | 行序 | 求值语义 | 兼容性 |
|---|---|---|---|
| `all`（默认） | `group_no ASC, id ASC` | 所有条件行 AND（与现状逐字节等价；`group_no` 仅作历史排序） | 历史策略 / 旧客户端不传时保持 `all` |
| `any_group` | 先按 `group_no` 分组；组内 `id ASC` | 组内 AND；多个 `group_no` 组间 OR；空条件列表=通过；单组等价于 AND | 需显式设置 `condition_mode=any_group` 才启用 |

- 实现统一走 `rule_predicate.evaluate`：`any_group` 时构造 `{logic: 'or', children: [{logic: 'and', children: [group rows...]}, ...]}` 规范 AST，不新增求值器；
- 组内叶子 explain 仍固定 `field/op/expected/actual/passed`；组信息通过快照/信封附加 `condition_groups: [{group_no, condition_ids}]` 表达，不改变既有叶子字段结构；
- `condition_mode=any_group` 且无任何条件行：视为条件通过（与现有一致）；空组（仅含非法/空字段行）在配置期拒绝。

**配置/运行期/界面适配**：

- `approval_policy_admin_service`：创建/更新/查询/校验接受 `condition_mode`（缺省 `all`）与 `group_no`；保存条件行继续整体替换；接口返回 `condition_mode` 与分组信息；旧载荷不传 `condition_mode` 时保持 `all`；
- `document_approval_service`：`resolve` 加载策略 `condition_mode`，`_conditions_hold` 按上表构造 AST 并调用 `rule_predicate.evaluate`；快照新增 `condition_mode`、`condition_groups`，保留既有 `conditions`/`conditions_explain` 字段与顺序；
- `rule_dry_run.dry_run_approval`、`rule_simulate_service`、`RuleExplainer` 使用同一条件构造/求值入口，传同一快照上下文；缺失 `condition_mode` 的旧 DB 行按 `all` 处理；
- 前端审批策略面板提供 `condition_mode` 选择（默认 AND；选择 any_group 后按组展示，组间显示 OR），条件行分组编辑；不维护第二份条件语义；
- 审计记录保存前后 `condition_mode`、条件行分组与完整元数据。

**错误码与测试**：

- 错误码：`APPROVAL_CONDITION_MODE_INVALID`、`APPROVAL_CONDITION_LOGIC_INVALID`、`APPROVAL_CONDITION_GROUP_INVALID`；
- 单测覆盖：
  - 旧策略 `condition_mode=all` 结果/explain 与改造前完全一致（含多 group_no 历史行）；
  - `any_group` 单组等价 AND；两组 OR；组内多行 AND；空条件通过；不同组顺序稳定；
  - 配置校验拒绝未知 mode、行 `logic=or/not`、非整数/非正 `group_no`；
  - 快照字段完整性、explain 叶子字段与顺序、dry-run/simulate/真实 resolve 同源；
  - 迁移添加列默认 `all`，历史行不加显式值仍走 `all`。

**回滚/上线**：

- 迁移回滚可移除 `condition_mode` 列（回滚前先停用/迁移 any_group 策略）；功能未启用时无行为变化；
- 上线顺序：schema 迁移 → 配置/运行期支持 → 前端可选开放；默认策略仍为 `all`，仅显式配置 `any_group` 才生效。

### 13.3 TBD-3：规则模型 bundle 导出/校验/导入（M7b，P1）

**评审结论**：运行期唯一真源仍是 DB BO schema（`decision_tables`/`decision_table_entries`/`decision_definitions`/`decision_dependencies`）+ `rule_config_publish_service`（draft→publish→rollback→audit）；**不做纯 YAML 运行期，不引入双状态机**。为满足元数据即代码、Git diff、CI 评审和跨环境交付，增补确定性 bundle 能力。

**bundle 结构（`bundle_version: 1`）**：

- 字段集合、列名与顺序必须复用 §14.3 的 schema/`RULE_TARGETS` 派生元数据（头字段来自 `business_value_fields()`），bundle 模块不得手抄第二套头字段/子表字段清单；
- 文件为 UTF-8 JSON（`kind: "rule_model_bundle"`），canonical 序列化：key 排序、稳定缩进、无时间戳/技术字段，便于 diff 与 hash 比对；
- 顶层字段固定：
  - `bundle_version`（整数，当前 1）
  - `kind`（`rule_model_bundle`）
  - `tables`：按 `code` 升序的决策表数组，每项包含：
    - 业务头字段：`code/name/object_id/decision_type/hit_policy/version/effective_from/effective_to/description/previous_ids`；
    - `entries`：按 `seq ASC`（同 seq 按稳定 JSON）排列，字段 `seq/condition/output/is_enabled/effective_from/effective_to`；`condition` 为归一规范 AST，`output` 为 typed output；
  - `definitions`：按 `key` 升序的命名决策数组，字段：
    - `key/name/source_kind/source_table_code/source_object_id/source_rule_type/source_rule_key_prefix/owner/version/effective_from/effective_to/description/previous_ids`；
    - `dependencies`：按 `seq ASC` 排列，字段 `seq/depends_on_key`。
- **不导出**：`id`、`status`、`tenant_id`、`created_at/created_by/updated_at/updated_by` 等技术/状态/租户字段；`status` 由导入流程固定为 `draft`，发布由统一发布服务产生。
- 导出默认取各 key 的 `active` 版本；同名 key 存在 active/draft 多版本时只导出 active（无 active 时导出 draft 并在报告标注 `source_status=draft`）；`previous_ids` 按规范化 JSON 数组输出。

**模块与接口**：

- 纯逻辑模块 `meta/core/rule_model_bundle.py`：
  - `canonical_serialize(bundle) -> str`
  - `bundle_hash(bundle) -> sha256 hex`
  - `export_bundle(data_source, *, tables=None, definitions=None) -> dict`
  - `validate_bundle(bundle, *, data_source=None, overlap_mode='standard') -> report`（只读，零 DB 写）
  - `import_bundle(publish_service, bundle, *, user_id=None, user_name=None) -> report`（**只写 draft**）
- CLI `meta/tools/rule_model_bundle.py`：
  - `export --out bundle.json [--table code ...] [--definition key ...]`
  - `validate --bundle bundle.json [--ds ...] [--overlap-mode standard|strict]`：退出码 0/1，输出结构化 JSON findings；
  - `import --bundle bundle.json --user <name>`：默认只做校验并输出计划；必须显式 `--write-draft` 才写入 draft。
- API/前端（可选读/写复用现有规则配置接口）：只读导出接口可挂在规则中心配置路径下；写操作复用 `rule_config_publish_service.save_draft`，不新增状态机或直写 active 接口；UI 可提供“导出 bundle”和“导入草稿”入口。

**校验规则（校验阶段零写入，全部通过后才导入）**：

1. 结构校验：`kind/bundle_version` 正确；无未知顶层/条目字段；重复的 `table.code` 或 `definition.key` 直接报错；
2. 键与别名：`code/key` 符合 slug 规则；`previous_ids` 复用 `rule_keys.normalize_previous_ids`，不得包含当前键、不得重复、不得与已发布别名冲突；已发布键的 `previous_ids` 只允许追加旧别名，不允许删除/改写已有别名；
3. 决策表：调用 `decision_table_compiler.validate_table(..., overlap_mode=effective_mode)`，覆盖 AST、typed output、字段目录、`hit_policy`、`unique` 重叠分级（§13.4）；
4. 命名决策：复用发布服务 `_validate_decision_definition` 的校验规则（显式 `source_*` 列组合、来源存在/启用、`dependencies` 存在/非停用、DAG 无环、跨 bundle 与本地 DB 合并后的依赖图校验）；来源/依赖可指向 bundle 内对象或本地已有 active/draft 对象；
5. 错误按路径聚合（如 `tables[1].entries[2]`、`definitions[0].dependencies[1]`），含稳定错误码与 message；有任何 error 不写入任何 draft。

**导入语义**：

- 统一调用 `RuleConfigPublishService.save_draft` 写 `draft`，**绝不允许直接写 `active`**；
- 匹配键为 `table.code` / `definition.key`：
  - 当前 active/draft 归一化配置与 bundle 完全一致（不含技术字段/状态差异）→ 报告 `unchanged`，不新建草稿；
  - 有差异 → 生成/更新 `draft`，报告 `draft_id` 与 `action=create|update`；
  - 缺失于 bundle 的现有配置**不删除、不停用**（避免误删环境差异）；停用/删除仍走既有显式操作；
- 导入结果返回逐项报告（`unchanged/created/updated/error`）与 `bundle_hash`；写 draft 的审计 `extra_data` 记录 `rule_model_bundle_hash` 与导入者；发布仍走原有 `publish` 审计；
- 幂等性：同一 bundle 连续导入第二次结果为全 `unchanged`；任何校验失败时不写入任何 draft。

**验收测试**：

- 导出 → 校验 → 导入 → 再导出：canonical JSON 与 `bundle_hash` 一致；
- 输入对象/字段/空白 JSON 顺序变化不影响 canonical 输出与 hash；
- 导出不含 `id/status/tenant_id/created_*/updated_*`；输入含非法 AST/typed output/未知对象/悬空依赖/环/重复键/别名冲突/非法 previous_ids 时 `validate` 失败且零写入；
- `import --write-draft` 只产生 draft，不改变 active；`unchanged` 幂等；缺失条目不删除现有配置；
- CI 命令在坏 bundle 上非零退出；发布/回滚流程与既有 target 回归不变；
- 代码守卫：不存在绕过发布服务直接写 `decision_tables/decision_definitions` active 的路径。

### 13.4 TBD-4：`unique` 重叠分级默认阻断（M7a，P0，默认策略变更）

**评审结论**：采纳头部产品 `Unique` 语义的 fail-closed 方向。`unique` 的 `exact` 与**可证明重叠**的 `suspect` 默认阻断发布；仅表达力不足的 `unknown` 保留 WARNING；`strict` 模式可把 `unknown` 升级为阻断；任何豁免必须可审计且带有效期。

**分级与错误码（决策表与 BO YAML 规则集统一口径）**：

| overlap 级别 | 判定含义 | `hit_policy=unique` 默认（standard） | `strict` 模式 | 错误/提示码 |
|---|---|---|---|---|
| `exact` | 条件归一后完全相等 | ERROR 阻断 | ERROR | `RULE_OVERLAP`（既有，不豁免） |
| `suspect` | 已证明存在同时满足两条规则的输入（区间/枚举/生效期可满足） | **ERROR 阻断** | ERROR | `RULE_OVERLAP_CONFLICT`（新增稳定码） |
| `unknown` | 表达力不足（OR/NOT/like/contains 等保守） | WARNING + 进入报告 | ERROR 阻断 | `RULE_OVERLAP_UNKNOWN`（既有 warning 码，strict 下升 error） |
| `disjoint` | 可证明不重叠 | 无发现 | 无发现 | — |

- 决策表 `validate_table` 与发布校验：错误消息统一带 `[table_code=... entry_seq=a,b]` 和稳定码前缀；`exact`/`suspect` 写入 `errors`；`unknown` 写入 `warnings`（strict 时写入 `errors`）；
- BO YAML 规则集：
  - `validate_hit_policies` 对 `unique` 的 `exact` 保留 `RULE_OVERLAP` ERROR，对 `suspect` 输出 `RULE_OVERLAP_CONFLICT` ERROR；非 `unique` 命中策略不触发该门禁；
  - `validate_hit_policy_warnings` 只输出 `RULE_OVERLAP_UNKNOWN`（以及被豁免项的 `RULE_OVERLAP_WAIVED` 提示），不再把可证明 `suspect` 降级为 warn；
  - 发布门禁/CI/规则审计阻断 error；YAML 加载期沿用既有 `RULE_DECLARATION_STRICT` 机制（默认收集报告不阻塞进程启动，strict 抛错），但规则中心 health 与 `rule_model_audit` 必须把 error 明确标记为阻断级；
- 运行期语义不变：`rule_hit_policy.select('unique', ...)` 仍拒绝运行期取数；决策表 `hit_policy=unique` 命中多行仍报 `DECISION_TABLE_OVERLAP`。

**统一模式开关**：

- 新增统一环境变量 `RULE_OVERLAP_MODE=standard|strict`（默认 `standard`）：
  - `standard`：上表默认（exact/suspect 阻断，unknown 警告）；
  - `strict`：exact/suspect/unknown 全部阻断；
  - 不提供 `off`；若配置非法值按 `standard` 并报配置错误日志，不静默关闭；
- 兼容别名：显式 `RULE_DECISION_TABLE_STRICT=1` 对决策表等价 `strict`；`RULE_DECLARATION_STRICT=1` 对 BO 声明校验等价 `strict`；未设置时以 `RULE_OVERLAP_MODE` 为准；
- 后续可将其提升为租户/对象级配置（复用现有配置读取方式），但不改变默认 `standard` 的阻断语义。

**历史例外 allowlist（仅过渡，不静默豁免）**：

- 文件 `meta/config/rule_overlap_allowlist.json`（或经既有配置表加载），结构：
  - 顶层 `pairs` 映射稳定 pair key → `{reason, owner, expires_on}`；
  - pair key 格式：BO 规则 `bo_yaml:<object_id>.<rule_id>|<object_id>.<rule_id>`（两键字典序排序）；决策表 `decision_table:<code>:seq:<seq_a>|seq:<seq_b>`（按 seq 字典序）；避免使用易变 row id；
- 仅允许豁免 `suspect` / `unknown`，**`exact` 永不豁免**；
- allowlist 条目必须含非空 `reason/owner/expires_on`；过期后冲突重新变为 ERROR，并额外输出 `RULE_OVERLAP_WAIVER_EXPIRED`；
- 命中有效豁免时报告 WARNING `RULE_OVERLAP_WAIVED`（message 含原级别与 reason/expires_on），并进入发布审计/规则审计，不允许从报告中消失。

**存量迁移与发布流程**：

1. 先用 `rule_model_audit` / `list_health` 全量扫描现有 `hit_policy=unique` 的 BO 规则与决策表，列出 exact/suspect/unknown；
2. `exact` 必须直接修复或删除重叠规则（不允许加白）；`suspect` 逐项人工评审，确认是历史合法例外才登记 allowlist（默认有效期建议 ≤90 天），否则修复；
3. 切默认 `standard` 门禁；新发布/CI 默认阻断 exact+suspect；存量加载报表展示但可按既有声明校验策略平滑过渡；
4. 到期前由审计报告提示清理 allowlist；不提供永久静默白名单。

**验收测试**：

- `rule_overlap_check` 级别回归保持：`>100` vs `>=100` → suspect；`>100` vs `<=100` → disjoint；枚举/生效期测试保持；
- 决策表 `hit_policy=unique`：exact/suspect 默认 `validate_table` 返回 errors（含 `RULE_OVERLAP`/`RULE_OVERLAP_CONFLICT` 与 seq）；unknown 默认 warnings，`strict`/`RULE_OVERLAP_MODE=strict`/`RULE_DECISION_TABLE_STRICT=1` 升 errors；发布服务默认阻断；
- BO 规则集 `unique`：exact/suspect 发布门禁阻断；unknown 报告 warning；strict 阻断；其他 hit_policy 不受影响；
- allowlist：有效豁免变为 `RULE_OVERLAP_WAIVED` 并留痕；过期产生 `RULE_OVERLAP_WAIVER_EXPIRED` 阻断；`exact` 即使写 allowlist 也阻断；非法/缺字段条目不得静默忽略；
- 运行期 unique 多命中仍报 `DECISION_TABLE_OVERLAP`；`rule_hit_policy.select` 仍拒绝 unique 取数；
- 迁移/审计测试：存量报告可枚举 pair、level、建议动作；发布/回滚/历史行为不变。

### 13.5 TBD-5：不新增 `priority` 命中策略；`collect` 触发门禁（无代码增量）

**评审结论**：

- **不新增 `priority` 命中策略**。现有 `ORDER_BY = ('priority DESC', 'effective_from DESC', 'id DESC')` 已表达优先级排序；`first` 即“按固定顺序取首条”。`priority` 是排序字段，不是 `HIT_POLICIES` 枚举值，避免排序语义与命中策略双口径。
- 决策表行序继续固定 `seq ASC, id ASC`；不新增 `order_by` 字段，不把 `priority` 列为决策表命中策略。`HIT_POLICIES` 保持 `('first', 'all', 'unique')`，`validate_hit_policy('priority')` 必须返回非法理由；
- **`collect` 暂不实现**；`all` 已覆盖“返回全部命中”，聚合由调用方或命名决策消费。只有同时满足以下触发条件，才另立增量 spec：
  1. 业务场景确实需要单次决策调用对多条命中做确定性聚合（`sum/min/max/count/list` 之一）；
  2. 不能通过 `hit_policy=all` + 调用方/命名决策组合清晰表达；
  3. 有明确的 typed output 同质契约与聚合字段；
  4. 能给出 explain、试算、回滚与审计的确定性语义。

**未来 `collect` 的最小设计约束（仅在触发后启用，不在本 spec 实施）**：

- owner 仍是 `rule_hit_policy`；新增 `collect` 必须同步 `HIT_POLICIES`、`SELECTION_POLICIES`、`validate_hit_policy`、运行期 `select` 与所有引用词表的 schema/API/view-config；
- 聚合操作显式声明（不得隐藏默认聚合），如决策表新增 `collect_agg ∈ {list,sum,min,max,count}` 与对应输出字段/值域校验；非 `collect` 策略填写该字段必须报错；
- 仅允许同质输出聚合；`sum/min/max` 仅数值字段，`count` 返回整数，`list` 保留稳定行序；不支持的组合在编译/发布期失败；
- explain 必须列出全部命中行及聚合过程；试算/审计/回滚与规则中心筛选值域同步；
- 缺失/非法聚合配置、空命中、混合类型、非 `collect` 传聚合字段均要有负向测试。

**当前验收守卫**：

- 契约测试断言 `HIT_POLICIES == ('first', 'all', 'unique')`，`priority` 与 `collect` 均被 `validate_hit_policy` 拒绝；`ORDER_BY` 仍为固定三元组；决策表 schema/编译器拒绝 `hit_policy=priority/collect`；规则中心 `decision_meta.hit_policies` 与该词表同源。

### 13.6 实施顺序与验收汇总（M7）

| 增量 | 对应 TBD | 优先级 | 依赖 | 主要产出 | 关键验收 |
|---|---|---|---|---|---|
| M7a unique 默认阻断 | TBD-4 | P0 | M1/M2/M6 | `rule_overlap_check`/validator 分级；`RULE_OVERLAP_MODE`；allowlist 与存量报告；决策表/BO 发布门禁 | exact+suspect 默认阻断；unknown WARNING/strict 阻断；allowlist 过期/留痕；迁移报告 |
| M7b bundle 导出/导入/CI | TBD-3 | P1 | M4/M5/M6 | `rule_model_bundle.py` + CLI；canonical JSON/hash；validate/import(draft only) | round-trip hash；坏 bundle 零写入；只写 draft；幂等；不删缺失配置 |
| M7c 审批一层 OR 分组 | TBD-1 | P1（按业务需求） | M1/M3/M5 | `condition_mode=all\|any_group` + 迁移；审批配置/运行期/快照/explain/试算/前端 | 默认 all 不变；any_group DNF 正确；错误码/快照/试算同源 |
| TBD-2 统一模型定稿 | TBD-2 | — | M1–M6 | 无代码增量；契约守卫与文档澄清 | 决策表仍三类；6 类 Decision 双向闭合；无平行模型 |
| TBD-5 priority/collect 门禁 | TBD-5 | — | M1/M2/M4 | 无代码增量；契约守卫与触发清单 | 词表不变；priority/collect 被拒；collect 触发条件记录 |

**M7 总体验收**：

- 上表各增量按 §11 对应未勾选项逐项验收；TBD-4 涉及默认门禁变更，需在合并前产出存量扫描报告与 allowlist 迁移说明；
- 所有新增/变更 schema、环境开关、错误码、API/CLI 参数同步文档与测试；不得绕开 `rule_config_publish_service` 的状态机；
- TBD-2/TBD-5 保持“不新增实现”，仅新增守卫测试防止后续回归引入 `priority/collect` 或第四类决策表输出。

---

## 14. 单一事实与元数据模型驱动整改（M8）

> 实施状态：M8a–M8d、M7a/M7b/M7c 及 TBD-5 守卫已实现并通过契约/回归测试（2026-12-18）。
> 来源：2026-12-18 单一事实/元数据模型驱动审视结论。
> 目标：在 M7 增量实施前（或并行于 M7a）收敛算子、字段类型矩阵、决策表子词表、发布字段列表的重复定义，把“owner 唯一 + 元数据派生 + 契约守卫”固化为实现约束。
> 原则：**模型/语义词表归 owner 模块；schema 是字段/列元数据真源；UI 渲染、校验、发布、bundle、审计均消费同一元数据，不手抄第二份。**

### 14.0 单一事实与元数据职责矩阵

| 元数据/契约 | 唯一 owner | 必须由 owner 派生/消费的方 | 当前问题（整改项） |
|---|---|---|---|
| 规范算子、别名、展示 symbol/label | `meta/core/rule_predicate.py`（或由新增 `rule_operator_catalog.py` 统一持有并由 `rule_predicate` re-export） | `rule_fact_catalog`、`condition_parser` SQL 适配、`condition_permission_service`、规则中心前端、审计/测试 | 前后端各维护一套符号/标签/别名；标签已漂移；前端未消费 `operator_catalog`（§14.1） |
| 字段类型 → 允许算子能力矩阵 | 同上（规则模型算子元数据 owner） | `rule_fact_catalog`、`condition_permission_service`、字段元数据/前端下拉、`condition_parser` 兼容校验 | 矩阵仍写在 legacy `condition_parser` 且用 SQL 符号；`NOT LIKE` 等无法归一被静默过滤；无匹配 fallback 全量算子（§14.1） |
| 决策表允许 `decision_type` / validation 输出 `severity` | `meta/core/rule_decisions.py` | `decision_table_compiler`、`rule_catalog_service.decision_meta`、规则中心 schema/view、测试 | 编译器硬编码 `MVP_DECISION_TYPES` 字面量和独立 severity 三元组，未在 owner 声明子集/排除原因（§14.2） |
| 决策表/命名决策可写业务字段与列元数据 | `meta/schemas/decision_table.yaml` / `decision_definition.yaml` + 生成的 schema 基线 | `rule_targets.value_fields`、`rule_config_publish_service` 归一/写库、TBD-3 bundle 导出/导入、schema introspector | `RULE_TARGETS.value_fields`、`_normalize_decision` 与 schema 手工双写；新增字段需多处同改且无契约测试（§14.3） |
| 动作/命中策略/场景/来源/键前缀等（已收敛项） | `rule_decisions` / `rule_hit_policy` / `rule_scenarios` / `rule_keys` | 编译、发布、试算、审计、视图 | 已有 owner 与契约测试；M8d 扩展一致性审计守卫（§14.4） |

**硬约束（M8 起所有后续增量必须遵守）**：

1. 新增枚举/词表只能在其 owner 模块定义一次，禁止在服务/工具/前端/测试中复制字面量；允许派生集合，但必须显式从 owner 取值或过滤并在 owner 记录子集理由。
2. 新增业务字段只改 schema YAML + 迁移（如需要）并重新生成 SQL；发布目标、归一器、bundle、测试通过元数据派生，不得手改多份列表。
3. 前端展示/选项默认消费后端元数据（`/rules/fact-catalog` `operator_catalog`、`decision_meta`），本地仅允许无业务语义的渲染 fallback，且契约测试保证 fallback 不形成第二真源。
4. 每次新增 owner 元数据同步补契约测试，并让 `rule_model_audit` 能发现漂移（§14.4）。

### 14.1 M8a（P1）：算子元数据与字段类型能力矩阵唯一源

#### 14.1.1 统一 owner 数据结构

在 `meta/core/rule_predicate.py` 内（或抽成无业务依赖的 `meta/core/rule_operator_catalog.py` 并由 `rule_predicate` re-export；现有 `from meta.core.rule_predicate import OPERATORS` / `OPERATOR_ALIASES` 保持兼容）定义一份算子元数据：

- `OPERATOR_SPECS`（每算子一条，冻结/不可变结构）：`code`、`symbol`、`label`、`abstract_label`（UI 长标签可选）、`aliases`、`field_types` 或独立 `FIELD_TYPE_OPERATORS`（见下）、`sql_op`（legacy SQL 适配映射，仅适配层使用）；
- 由 `OPERATOR_SPECS` 派生且成为唯一输出的兼容常量：
  - `OPERATORS`（规范 code 顺序集合，保持现有 13 个顺序与成员不变：`eq/ne/gt/ge/lt/le/in/not_in/between/is_null/is_not_null/like/contains`）；
  - `OPERATOR_ALIASES`（由 specs 派生，必须覆盖当前全部别名，含 `=`/`==`/`!=`/`<>`/`gte`/`lte`/`not in` 等）；
  - `OPERATOR_SYMBOLS`、`OPERATOR_LABELS`（展示元数据唯一源；当前 `rule_fact_catalog` 的字典移出/转 re-export）；
  - `operator_catalog()`（面向 API 的 `[{code,symbol,label,aliases}]`，由 specs 生成）；
- 字段类型能力矩阵同处 owner 定义（规范 code，不再使用 SQL 符号）：

| 字段类型组 | 兼容矩阵（迁移基线，规范 code） | 说明 |
|---|---|---|
| `number`（integer/int/number/decimal/float） | `eq/ne/gt/ge/lt/le/in/not_in` | 由 legacy `= != > >= < <= IN NOT IN` 归一而来 |
| `date`（date/datetime/timestamp） | `eq/ne/gt/ge/lt/le` | 一致 |
| `boolean`（boolean/bool） | `eq/ne` | 一致 |
| `text` | `like` | legacy `NOT LIKE` 不在 `rule_predicate.OPERATORS`；不进入规则模型能力；如后续要支持 `not_like` 必须先入 `OPERATORS` 并补求值/explain |
| `string`/未知类型 | `eq/ne/like/in/not_in` | 未知类型明确回退 `string`；**禁止**“匹配为空则返回全量 `OPERATORS`” |
| 系统字段 / 决策输出动态事实 / 度量 | `OPERATORS` 全量 | 保持现有 `rule_fact_catalog` 行为；类型约束由具体字段元数据覆盖 |

- 提供 owner API：`operators_for_field_type(field_type) -> Tuple[str, ...]`、`is_operator_allowed(field_type, op) -> bool`（先 `normalize_operator` 归一，再校验，兼容旧别名）；`operator_catalog()` 中 `aliases` 包含符号与别名，避免前端再维护一份。
- `OPERATOR_ALIASES` 是否支持 `between/is_null/...` 的符号表达保持现状；新增别名必须在 spec 中使用 owner 的 `aliases` 定义并补归一测试。

#### 14.1.2 `condition_parser` 降级为 SQL/表达式适配层

- [condition_parser.py](file:///d:/filework/excel-to-diagram/meta/core/condition_parser.py) 不再拥有 `OPERATORS_BY_FIELD_TYPE` 业务矩阵：
  - `allowed_operators_for(field_type)` 改为委托 owner `operators_for_field_type`，返回**规范 code**（不再返回 `=`/`LIKE`/`NOT IN` 等 SQL 符号）；
  - `validate_operator(field_type, op)` 委托 owner `is_operator_allowed`，先归一化别名；`IS NULL/IS NOT NULL` 按 owner 字段矩阵/兼容规则明确处理，不再靠隐式 `_NULL_OPS` 复制；
  - 保留 SQL 构造所需的 `sql_operator_for(code)` 或等价映射（由 `OPERATOR_SPECS.sql_op` 派生）；`SUPPORTED_OPS` 仅作为 SQL/旧表达式求值适配集合，不再被下游当作规则模型算子真源。
- `rule_fact_catalog`：
  - 删除本地 `OPERATOR_SYMBOLS/OPERATOR_LABELS` 及自行拼装逻辑；`operators_payload()`/`operator_catalog()` 直接从 owner 导出；
  - `_allowed_for_type` 直接调用 owner `operators_for_field_type`，不做静默过滤，不 fallback 全量；`allowed_operators` 仍为排序后的 `OPERATORS`，字段/输出事实按字段类型或动态全量下发；
  - `/rules/fact-catalog` 响应结构保持 `allowed_operators` + `operators_payload`（含 `atoms`、`operator_catalog`）兼容；新增 `operator_catalog` 必须被前端消费（§14.1.3）。
- `condition_permission_service`：
  - 字段元数据接口改为下发 owner 规范 code（与 fact catalog 同源）；如外部调用方仍需要 SQL 符号，可在响应附带兼容字段或前端用 `operator_catalog.symbol` 渲染，**不得后端再返回第二套符号词表**；
  - 相关权限/校验测试改为断言规范 code 集合与 owner 一致。
- 迁移注意：任何存量数据/外部 payload 使用 SQL 符号的写路径必须经过 `normalize_operator`/`is_operator_allowed` 归一，不能因去除 `condition_parser` 矩阵而拒绝合法旧别名；`NOT LIKE` 存量数据保留读兼容（按既有 parser 语义），但新 UI 不再提供该算子，是否升级为 `not_like` 走独立增量。

#### 14.1.3 前端算子展示/归一消费元数据

- 规则中心加载 `/rules/fact-catalog`（或现有字段元数据/规则中心初始化接口）时把 `operators_payload.operator_catalog` 注入共享状态/组合式函数（如 `useOperatorCatalog`），前端：
  - 删除本地 `OPERATOR_SYMBOLS`、`OPERATOR_LABELS` 业务字典；
  - `OP_ALIASES`、`normalizeOp`、`getOperatorOptions`、`operatorLabel` 都从注入的 catalog 派生；catalog 未加载时仅允许：
    - 选项列表为空/加载态，不用本地猜测算子；
    - `normalizeOp` 仅做大小写/空白和 catalog 已给别名（如 `==`→`eq` 若 owner 定义）归一，未知值原样返回；
  - `approvalPolicyConditions.js` 不再直接依赖本地算子常量；由审批策略页/规则中心传入 catalog 或调用共享 store；离线单测注入后端 `operator_catalog()` 同构 fixture。
- 契约测试：
  - Python 契约测试断言 `operator_catalog()` 字段完整、`aliases` 与 `OPERATOR_ALIASES` 双向一致、所有返回 code 均在 `OPERATORS`；
  - 前端 Vitest 使用后端 catalog fixture 断言 symbol/label/options/aliases 与后端输出一致，且代码中不存在第二份 `OPERATOR_LABELS`/`OPERATOR_SYMBOLS`；
  - E2E/组件测试断言字段/审批条件下拉的 label 与 backend catalog 一致，`gte/lte` 等别名归一正确。

### 14.2 M8b（P2）：决策表子词表 owner 化

**owner 新增**（`meta/core/rule_decisions.py`）：

- `DECISION_TABLE_DECISION_TYPES: Tuple[str, ...] = ('validation', 'default', 'integration_route')`：决策表载体允许输出子集，显式归属 `rule_decisions`；被 `DECISION_TYPES` 包含由模块导入时断言；
- `DECISION_TABLE_OUTPUT_SEVERITIES: Tuple[str, ...] = ('error', 'warning', 'info')`：决策表 validation 输出允许严重级子集；显式记录 `tech_debt` 排除原因（表输出面向运行时阻断/提示，`tech_debt` 属规则治理审计分级，不进入决策表输出），并在 `rule_decisions` 用断言保证是其 `VALID_SEVERITIES` 真子集；
- 可选 `DECISION_TABLE_CAPABILITIES` 汇总供 `decision_meta` 直接序列化（`decision_types`、`output_severities`、`source_kinds` 引用 `decision_runtime.VALID_SOURCE_KINDS` 等），不在目录服务再拼字面量。

**消费方改造**：

- `decision_table_compiler`：`MVP_DECISION_TYPES` 引用 `DECISION_TABLE_DECISION_TYPES`（保留旧名作为 re-export 兼容测试/代码），`VALIDATION_OUTPUT_SEVERITIES` 引用 owner 常量；删除本地字面量元组；
- `rule_catalog_service`：`decision_meta` 下发 `decision_types`、`output_severities`（新增字段，前端/配置校验读取；`hit_policies` 继续从 `rule_hit_policy.HIT_POLICIES`、`source_kinds` 从 `decision_runtime`、`row_order` 从 compiler/owner）；
- `rule_center_view.yaml`/前端 `DecisionConfigEditor.vue`/`decisionConfig.js`：校验提示/下拉直接读 `decision_meta.output_severities`，不手写 `['error','warning','info']`；schema `decision_table.yaml` 描述字段的枚举与 owner 对齐（避免文档与实际不同步）；
- `rule_model_audit`：新增检查 `MVP_DECISION_TYPES`/severity 与 owner 一致、`decision_meta` 与 owner 一致、决策表 schema描述枚举与 owner 文案一致（或不再硬编码具体词表到 schema description，引用元数据名）。

**验收测试**：

- `test_rule_decisions`（或现有契约文件）断言子集合法性、`DECISION_TABLE_DECISION_TYPES ⊂ DECISION_TYPES`、`DECISION_TABLE_OUTPUT_SEVERITIES ⊂ VALID_SEVERITIES`；
- `test_rule_center_view_contract` 断言 `decision_meta.decision_types == list(DECISION_TABLE_DECISION_TYPES)`、`output_severities` 一致、前后端无重复字面量（静态 grep/architecture test）；
- `test_decision_table` 覆盖非法 decision_type/severity 仍拒绝且报错文案来自 owner；编译/发布/试算回归通过。

### 14.3 M8c（P2）：发布字段与 schema 元数据同源

**目标**：决策表/命名决策的可写业务字段、列顺序、发布归一、bundle 导出/导入全部由 schema 元数据派生，消除 `rule_targets.py`、`_normalize_decision`、未来 bundle 的手工双写。

**实现方案**：

1. **元数据读取 helper**（`meta/core/schema_metadata.py` 或现有 schema loader 的公共函数）：
   - 复用 `rule_ids.load_schema_docs()`/schema 目录加载 YAML，返回 `fields`（id、db_column、type、required、nullable、默认/派生标记等），按 schema 声明顺序；
   - 提供 `business_value_fields(schema_name, *, natural_key, managed_fields=('id','status'))`，默认排除 `id/status/natural_key`（decision_table 为 `code`，decision_definition 为 `key`），其余字段即 `value_fields`；如某 target 需额外排除/派生，必须在 target 元数据中显式声明理由，不得用隐式 list 复制；
   - schema 中补机器可读标记（如 field `publish.derived: false` 或 `ui/operations` 元数据）仅当默认排除规则不足；不把发布逻辑写进 YAML 表达式。
2. **`rule_targets.RULE_TARGETS` 去手工字段列表**：
   - `decision_table`、`decision_definition` 的 target 配置改为 `schema: 'decision_table' | 'decision_definition'` + `natural_key`，`value_fields` 在导入/build 时由 `business_value_fields()` 派生并缓存（保留 `RULE_TARGETS[target]['value_fields']` 读取接口兼容现有调用方，测试确认值与 schema 派生一致，顺序为 schema 字段顺序）；
   - `key_fields`、`source`、表名等仍由 target 元数据持有；其他 legacy target 可先在 M8c 保持显式，但纳入同一契约测试（value_fields 必须是其对应 schema 业务字段的子集/相等，差异需在 target 中明示 `exclude_fields` + 理由），后续逐 target 收敛。
3. **发布服务归一/写库去重**：
   - `_write_draft_header` 已按 `spec['value_fields']` 循环；确保其列顺序与派生字段一致，不再出现漏列/多列；
   - `_normalize_decision` 改为：
     - 先按 `spec['value_fields']` 取可写头字段，应用字段级 canonicalizer 注册表（如 `previous_ids -> previous_ids_to_json`，保留 `name/description` trimming、`version/effective_*` 归一规则，按字段类型/json列声明而非手写 return 字典）；
     - 再追加子项归一：decision_table `entries`（复用编译器输出归一）、decision_definition `dependencies`（JSON 归一/去重校验）；禁止在目标函数里重复抄写头字段名列表；
   - 发布校验（`_validate_decision_table`/`_validate_decision_definition`）读取同一 target/schema 元数据做必填、字段类型/枚举检查，错误码和文案稳定；字段级校验规则（对象存在、来源列组合、DAG）保留在 owner/校验函数。
4. **M7b bundle 复用**：
   - `rule_model_bundle.export_bundle`/`validate_bundle`/`import_bundle` 的头字段集合与排序直接使用 `RULE_TARGETS[target]['value_fields']`（及 schema 子表明细），不得在 bundle 模块定义第二组字段白名单；bundle diff/hash 测试随 M8c 一起建立；
   - `previous_ids` 等 JSON 字段用同一 canonicalizer，保证发布后的 DB 值与导出 bundle 的 canonical 形式可比较。
5. **变更流程固化**：
   - 新增/修改 schema 业务字段时：改 YAML → 重新生成 SQLite/PG 基线 + 迁移（如需要）→ 发布/归一/校验/测试/前端通过元数据自动跟随；除字段级语义函数外无需改 `rule_targets` 列表；
   - 在 spec/PR 模板中要求说明字段 owner 与受影响消费方（`rule_targets` 派生、bundle、UI `view config`/表单）。

**验收测试**：

- `test_rule_targets_schema_contract.py`：对 `decision_table`/`decision_definition` 断言 `RULE_TARGETS[target]['value_fields'] == tuple(business_value_fields(...))`；断言字段顺序与 schema 一致；任意新增 schema 字段测试 fixture 模拟时必须自动出现在 value_fields，不允许手工漏配；
- 发布服务测试：使用动态字段顺序/新增字段 fixture，`_write_draft_header` INSERT/UPDATE 列集合与参数一致，`_normalize_decision` 输出包含所有 value_fields（包括 `previous_ids`），不丢字段；旧请求缺省字段仍按既有默认/None 处理；
- 迁移/schema 生成回归：`generated_schema.sql`/PG 与 YAML 单源一致；
- bundle（M7b 完成后）assert 导出字段集合等于派生 value_fields，round-trip 不引入额外技术字段。

### 14.4 M8d（P2）：元数据一致性守卫与审计扩展

**测试守卫（CI 必跑）**：

- `meta/tests/service/rule/test_operator_single_source.py`：
  - `OPERATORS/OPERATOR_ALIASES/OPERATOR_SYMBOLS/OPERATOR_LABELS/operator_catalog()` 全部由 `OPERATOR_SPECS` 派生一致；
  - `operators_for_field_type(t)` 对全部字段类型返回规范 code、非空、⊆ `OPERATORS`，且未知类型明确回退 `string` 而非全量；
  - `condition_parser.allowed_operators_for`、`validate_operator`、`condition_permission_service` 字段元数据与 owner 同源；
  - 静态/结构守卫：`rule_fact_catalog`/`condition_parser`/服务中不出现手写算子 symbol/label 字典或 `OPERATORS_BY_FIELD_TYPE` 业务矩列表。
- 前端 `src/composables/conditionRule/__tests__/operators.spec.js`：注入后端同构 catalog fixture，断言 options/labels/aliases/normalizeOp；断言 `operators.ts` 无第二份业务标签表（或仅渲染 fallback 且代码审查/静态测试确认）。
- `test_rule_center_view_contract.py` 增强：`decision_meta` 全字段来自 owner（types/hit_policies/validation_dispositions/row_order/source_kinds/output_severities），`rule_center_view.yaml` 中相关枚举/标签引用一致。
- `test_rule_targets_schema_contract.py`（§14.3）。

**`rule_model_audit.py` 扩展**（finding 类别 `metadata_consistency`）：

- 检查算子 catalog/能力矩阵/别名与 `rule_predicate` owner 一致；
- 检查决策表 `decision_type`/severity 与 `rule_decisions` owner 一致，`decision_meta` 与 owner 一致；
- 检查 `RULE_TARGETS.value_fields` 与 schema 元数据派生一致（声明差异必须在允许列表且有原因）；
- 检查 TBD/M7 新增枚举（`condition_mode`、`RULE_OVERLAP_MODE`/错误码、allowlist schema、bundle 版本）是否只在 owner 定义并被消费方引用（M7 增量落地时必须挂入此检查）；
- `--strict` 时任何 metadata_consistency ERROR 使审计/CI 失败；非 strict 时输出 finding 但不静默通过退出码（CI 用 strict）。

### 14.5 实施任务拆解与顺序

| 任务 ID | 内容 | 优先级 | 依赖 | 验收产物 |
|---|---|---|---|---|
| M8a-1 | 新建/扩展算子元数据 owner（`OPERATOR_SPECS`、派生常量、字段类型能力矩阵、`operator_catalog`），补 owner 单测 | P1 | 无 | owner 单测全绿；现有算子成员/别名不变 |
| M8a-2 | `condition_parser`/`condition_permission_service`/`rule_fact_catalog` 改为消费 owner；去除 SQL 矩阵真源与静默 fallback；兼容旧别名测试 | P1 | M8a-1 | 字段元数据/fact catalog 算子集合一致；`NOT LIKE` 兼容边界测试 |
| M8a-3 | 前端 `operators.ts`/`approvalPolicyConditions.js` 改为 catalog 驱动，删除业务标签/符号双写；更新 Vitest/E2E | P1 | M8a-1/M8a-2 | 前端测试与后端 catalog fixture 一致 |
| M8b | `rule_decisions` 增加决策表类型/严重级子集 owner；compiler/catalog/view/frontend/audit 消费；契约测试 | P2 | 无（可与 M8a 并行） | 无重复字面量；`decision_meta` 新字段测试 |
| M8c | schema 元数据 helper + `RULE_TARGETS` 派生 + `_normalize_decision` 字段级 canonicalizer + 契约测试；为 M7b bundle 提供字段来源 | P2 | M8b（可并行 M8a） | `test_rule_targets_schema_contract.py`；发布字段不丢 |
| M8d | `rule_model_audit` metadata_consistency + CI 守卫测试 + 文档/schema 流程约束 | P2 | M8a/M8b/M8c 接口稳定后持续 | audit strict 通过；漂移负向测试失败 |
| M7a（TBD-4） | unique 重叠默认阻断 + allowlist + 统一模式（§13.4） | P0 | M1/M2/M6（可与 M8a/M8b 并行；overlap 模式常量归 `rule_hit_policy`/owner 并接入 M8d） | §13.4 验收 |
| M7b（TBD-3） | bundle 导出/校验/导入（§13.3） | P1 | **M8c**（字段派生）、M4/M5/M6 | §13.3 验收 + 字段集合与 M8c 一致 |
| M7c（TBD-1） | 审批一层 OR-of-AND 分组（§13.1） | P1 | M1/M3/M5、M8c（字段/枚举归 schema+owner） | §13.1 验收；`condition_mode` 仅 owner/schema 定义 |

**实施顺序建议**：

1. 先做 **M8a-1 → M8a-2 → M8a-3**（算子是跨层最高风险漂移，且改动边界清晰）；
2. 并行做 **M8b**（小改动，清掉决策表硬编码）与 **M8c**（发布字段派生，为 bundle 铺路）；
3. **M7a** 可与 M8b/M8c 并行启动（独立 P0 门禁）；但新增 `RULE_OVERLAP_MODE`/错误码/allowlist 结构先按 §14.0 归属 `rule_hit_policy`/新 owner，并纳入 M8d 审计；
4. **M7b** 必须在 **M8c** 后启动，bundle 字段直接引用派生元数据；**M7c** 在 M8c 后启动，`condition_mode` 入 schema 并只由 owner/元数据暴露给前端/服务；
5. **M8d** 随每个增量补守卫，最后统一 `--strict` 审计与 CI。

**M8 风险与控制**：

- 风险 1：把 `condition_parser` 返回从 SQL 符号改为规范 code 影响既有调用方/前端展示。控制：先全局检索 `allowed_operators_for`/`validate_operator` 调用点，更新契约测试；保留 `normalize_operator` 入参兼容；外部 API 若需符号，由前端 catalog `symbol` 渲染，不做后端双词表。
- 风险 2：schema 派生字段顺序变化影响 SQL 列序或测试断言。控制：以 schema 字段顺序为准一次性调整 `_write_draft_header`/归一/测试；SQL INSERT 使用显式列名，不依赖列序；迁移不改 DB 列序。
- 风险 3：新 TBD 增量再次引入手工字段/枚举。控制：M8d `metadata_consistency` 检查覆盖新增字段；PR 验收要求列明 owner 与消费方；架构测试扫描字面量词表。

**M8 总体验收**：§11 的 M8a–M8d 勾选全部完成；`rule_model_audit --strict` 无 `metadata_consistency` 错误；新增/修改测试覆盖跨层漂移负向场景；spec/schema/view config/前端/发布/bundle 文档同步更新。

---

## 15. Customizing 平台化增量规格（M9/M10；M9-0/M9a/M9b/M9d/M10a/M10c 已落码，M9c-1/2 与 M10b-1+ 待门禁/放行）

> 状态（2026-12-19 同步）：**M9-0/0a/0b/0c、M9a-1..4、M9d-1..4 已落码**（提交 `d3513445`、`9f0b4b91`、`a1e96672`、`3c4972fa`、`e5092514`、`861c26fb`、`96aa5034`、`4365ba79`）；**M9b-0/1/2 已落码（2026-12-19）**；**M9c 按 [ADR-0002](../adr/ADR-0002-rule-package-alm-boundary.md) 判定 Deferred**（触发门禁见 [M9c 研究 §5](./research-m9c-rule-package-alm-value-2026-12-19.md)）；**M10a、M10c 已落码（2026-12-19）、M10b 仍 gated**。
> 状态（2026-12-20 同步）：**M9c-0 补完、M10b-0 契约已落码**；M9c-1/M9c-2 仍 Deferred（ADR-0002 D6 触发门禁）；M10b-1+ 仍 gated；**§15.15 已按 ADR-0003 细化并经 `spec-layered-config-delivery-ai-coding-2026-12-19.md` §14 落码（CD-1..CD-6、AI-L0..AI-L11 含 AI-L4r/AI-L6r/AI-L8/AI-L9r 均已完成 2026-12-20；细则与状态以该 spec §14 为准）**。
> 研究输入：SAP S/4HANA Cloud 三层扩展（Key User / Developer / Side-by-Side）、Microsoft Dataverse Business Rules + Solution Layers/ALM、ServiceNow Workflow Studio Decision Tables、Oracle Fusion Application Composer/Page Composer + Sandbox/角色配置、NetSuite SuiteBuilder/SuiteFlow/SuiteScript/SuiteBundler、Pega Circumstancing/Rule Resolution。
> 定位：**我们以统一规则模型承载“规则型 customizing”**；不是通用低代码平台，不做任意脚本执行、完整页面布局设计器、UI 个性化或全模块 ERP customizing。

### 15.0 能力边界、目标与硬约束

| Customizing 能力层 | 当前能力 | M9/M10 目标 | 里程碑 |
|---|---|---|---|
| 规则/决策定制 | 已有统一条件 AST、typed decision、决策表、命名决策、审批 OR 分组、发布/审计 | 增加上下文事实与变体解析；保持 typed decision/动作矩阵封闭契约 | M9a |
| 参数型 customizing（如 `org / itemgroup / controlparam1 / controlparam2` 矩阵） | 已有 `control_parameter_defs` + `control_parameter_values` 两表、解析器与写入守卫 | 定稿为平台 customizing 基座：补齐 context→dims 适配、全写路径守卫与解释/试算接线；不新增宽表 | M9d |
| 自定义字段/对象进入规则 | 事实目录读取 registry 字段/系统字段/度量/决策输出/原子；缺少自定义字段 contract | 自定义字段元数据经统一 provider 进入事实目录、求值与发布校验 | M9b |
| 包化与环境治理 | bundle v1 导出/校验/导入 draft；单一发布服务 | bundle v2 + package manifest + namespace + 原子发布/回滚 + 严格生产门禁 | M9c |
| 受控代码扩展 | typed decision/action 封闭；无插件契约 | 受控 `RuleExtension` 注册表（fact/metric/action），禁止任意脚本 | M10a |
| 规则驱动表单行为 | 暂无 field policy 输出 | 仅在契约评审通过后新增 `field_policy` typed decision 与只读投影 API | M10b（gated） |
| 业务管理员运营体验 | 规则中心已有决策配置/试算/解释基础 | 决策表测试场景、Excel 导入导出、where-used 影响分析、draft/active diff | M10c |

**硬约束（延续 §9.7 + §14.0）**：

1. 新词表/错误码/枚举只能在其 owner 模块定义一次；新增 owner 必须同步纳入 `rule_model_audit`/`metadata_consistency` 与契约测试。
2. 新增业务对象先 schema、后生成物/迁移；发布字段由 schema 派生，bundle v2 字段集合复用 `RULE_TARGETS.value_fields`，禁止手抄。
3. 不新建第二执行引擎、第二发布状态机、第二 bundle 序列化器；变体/扩展/包均复用 `rule_predicate`、`rule_decisions`、`decision_table_compiler`、`rule_config_publish_service`、`rule_explainer`、`rule_simulate_service`。
4. 所有运行期解析必须确定性、可解释、可审计；失败闭合（fail-closed）优先于静默降级。
5. 租户隔离不可由请求/规则上下文覆盖；context 只能提供租户内作用域轴。
6. bundle v1 行为与测试保持兼容；v2 为增量能力，不支持能力时显式报错，不静默忽略未知字段。
7. **错误码 owner 唯一**：每个新错误码常量必须定义在其所属 owner 模块并在 owner 常量表/契约测试中登记；服务/工具/前端禁止复制字符串字面量。
8. **禁止用自由 JSON 承载可查询的结构化元数据**：除既有 `condition_json`/`output_json` 外，包/依赖/作用域/字段元数据必须使用显式列或子表（如 `rule_package_dependency`）；JSON 仅用于 bundle 传输文档和非查询型 manifest 副本（且必须从 owner 字段派生）。
9. **UI 展示元数据派生**：`decision_meta`、事实目录、规则中心 view config 的字段标签/枚举/选项必须从 owner 常量或 schema 派生并有契约测试；前端仅消费，不手写第二份标签/枚举。
10. **元数据模型驱动（M9/M10/M9d 强制）**：schema YAML 是表/列/类型/索引/标签元数据真源，Python owner 是语义词表（如 target_type/layer/status/value_type）真源；服务/审计/API 读取 schema 只能经 `meta/core/schema_metadata.py`，禁止各自 `yaml.safe_load`；owner 拥有的动态值域不得在 schema 写第二份 `enum_values`；每个新 schema 必须通过 `declaration_gate`、`schema_lint`、`sync_schema --diff`（无漂移）、`gen_capability_matrix --check --strict` 与迁移 `migrate→重复 migrate→verify→rollback` 后方可合入（§15.11）。

#### 15.0.1 新增 owner 与单一事实矩阵（M9/M10 强制）

| 事实/契约 | 唯一 owner | 必须派生/消费的方 | 禁止 |
|---|---|---|---|
| 定制上下文轴、作用域列、上下文事实、特异性顺序、变体 target 类型、相关错误码 | `meta/core/rule_customization.py`（`AXIS_SPECS`/`CONTEXT_FACTS`/`VARIANT_TARGET_TYPES`/`SPECIFICITY_ORDER`/错误码常量） | `decision_variant` schema 列/校验、`rule_fact_catalog` context 事实、`decision_runtime` 解析、`decision_meta`、view config、explain/simulate、审计 | 在 schema/fact catalog/resolver/前端各写一份轴列表或特异性顺序 |
| 参数型 customizing 维度 / key / 判重指纹 | `meta/core/rule_keys.py`（`CONTROL_PARAMETER_DIM_FIELDS` 源 `rule_scenarios.factor_keys`；新增 `control_parameter_scope_key`/`control_parameter_combo_key` 复用 `_natural`/`control_parameter_value_key`）；`rule_customization` 仅持有 `PARAMETER_DIM_SPECS`/`control_parameter_dims(context)` 上下文映射（不写维度顺序/归一化）；`rule_config_semantic_guard` 持有语义码与唯一性规则 | resolver、发布审计键、写守卫、试算/explain、`rule_catalog_service`/`decision_meta`、`rule_model_audit` | 新建 `xxcustomizings` 宽表；在 adapter/服务/guard/前端各写一份维度列表、NULL 归一化或组合判重 SQL；自造第二套错误码 |
| 事实来源白名单与 provider 注册 | `meta/core/rule_fact_catalog.py`（`FACT_SOURCE_SPECS` + `register_fact_provider`） | `rule_custom_fields` provider、扩展 `fact_provider`、解释/目录/审计 | 服务中散落 source 字符串/第二套白名单 |
| 自定义字段元数据契约（字段集合/类型/生命周期/错误码） | `meta/core/rule_custom_fields.py`（`CustomFieldSpec`/`CUSTOM_FIELD_STATUSES`/错误码常量） | 可选 `rule_custom_field` schema、事实目录、发布引用校验、bundle `required_custom_fields`、扩展 provider | provider/schema/bundle 各自手写字段列表；bundle 手写由人维护的依赖清单 |
| 包 manifest 字段/层/状态/依赖约束/码格式/错误码 | `meta/core/rule_package.py`（`PACKAGE_LAYERS`/`PACKAGE_STATUSES`/`PACKAGE_CODE_PATTERN`/`PACKAGE_MANIFEST_FIELDS`/版本约束解析器/错误码常量） | `rule_package`/`rule_package_dependency` schema、bundle v2 package 校验、package service、CLI、审计、health | bundle/schema/CLI 各自定义 layer/status/manifest 字段；在规则表上重复存 package_id 所有权 |
| 包安装记录/组件所有权/依赖边 | schema `rule_package` + `rule_package_component` + `rule_package_dependency`（发布编排由 `rule_package_service`） | 发布服务所有权检查、回滚/停用、where-used、审计 | 在规则表复制 ownership 列；用 `manifest_json` 自由 KV 存依赖 |
| bundle 版本/顶层字段/嵌套字段/错误码 | `meta/core/rule_model_bundle.py`（`BUNDLE_SPECS` + canonical 序列化 + 错误码常量） | bundle 导出/校验/导入、CLI、`rule_package_service`、测试 | v1/v2 各写一份顶层字段列表；手工拼接 hash 输入 |
| 受控扩展种类/清单/契约/错误码 | `meta/core/rule_extensions.py`（`EXTENSION_KINDS`/契约校验/错误码常量） | fact catalog、`rule_metrics`、dispatcher、审计 | DB/bundle 存可执行代码；扩展自造动作/算子词表 |
| field policy 输出契约（gated） | `meta/core/rule_decisions.py`（若启动则新增 typed decision 契约） + 独立只读投影服务 | UI metadata API、explain/权限过滤 | 与 `rule_decisions` 并行定义第二套输出枚举；决策表绕过 TBD-2 子集 |
| 元数据一致性守卫 | `meta/tools/rule_model_audit.py`（`metadata_consistency` 扩展） | CI/测试 | 新增 owner/枚举不接审计 |

### 15.1 M9a（P1）：定制上下文与决策变体解析（Pega Circumstancing 对齐）

#### 15.1.1 上下文 owner 与事实

新增无业务依赖 owner 模块 `meta/core/rule_customization.py`（命名可按实现调整，但必须唯一持有以下词表/算法）：

- **轴元数据（唯一真源）**：owner 维护 `AXIS_SPECS`（每轴冻结结构：`axis`、`scope_column`、`context_fact`、`data_type`、`specificity_rank`、`label_key`、`max_length`）；初始化为：

```python
AXIS_SPECS = (
    AxisSpec(axis='org_id', scope_column='scope_org_id',
             context_fact='context.org_id', data_type='string',
             specificity_rank=3, max_length=64, label_key='org_id'),
    AxisSpec(axis='document_type', scope_column='scope_document_type',
             context_fact='context.document_type', data_type='string',
             specificity_rank=2, max_length=64, label_key='document_type'),
    AxisSpec(axis='role_code', scope_column='scope_role_code',
             context_fact='context.role_code', data_type='string',
             specificity_rank=1, max_length=64, label_key='role_code'),
)
```

- 派生 API（消费方必须调用，不复制列表）：
  - `CUSTOMIZATION_AXES`（由 `AXIS_SPECS` 派生 tuple）；
  - `SPECIFICITY_ORDER`（按 `specificity_rank DESC` 派生）；
  - `scope_column_for(axis)`、`axis_for_scope_column(column)`、`context_fact_specs()`（含 `effective_at` 事实：`context.effective_at`，data_type=datetime，非作用域轴）；
  - `VARIANT_TARGET_TYPES = ('decision_table', 'decision_definition')`；
  - 错误码常量：`RULE_CUSTOMIZATION_CONTEXT_INVALID`、`RULE_VARIANT_*`（见 §15.1.2）。
- `CustomizationContext`（frozen dataclass）字段由 `CUSTOMIZATION_AXES` 派生或与契约测试一致：`tenant_id`、各轴值（初始为 `org_id/document_type/role_code`，均为 `Optional[str]`）、`effective_at: datetime`；`tenant_id` 由会话/鉴权注入，禁止从规则请求体覆盖；`effective_at` 缺省取求值当前时间，试算/审计可显式传入时间以复现历史解析。为承载 §15.10 参数型 customizing，额外携带参数上下文维度 `item_group_id`、`line_type_id`（`Optional[str]`，缺省 `None`；不属于 `AXIS_SPECS` 变体作用域轴，只经 `PARAMETER_DIM_SPECS` 映射到 control_parameter 维度）。
- `CustomizationContext.from_context(context)`：从请求上下文/单据上下文构造；缺失轴/维度为 `None`；非法类型抛 `RULE_CUSTOMIZATION_CONTEXT_INVALID`。
- **上下文事实（M9a-1，低风险先行）**：`rule_fact_catalog` 增加 source=`context` 的事实。事实清单必须由 `context_fact_specs()` 生成（禁止在 fact catalog 手写第二份字段列表），字段包括：
  - `context.org_id`、`context.document_type`、`context.role_code`（类型/nullable 由 `AXIS_SPECS` 派生）；
  - `context.effective_at`（date/datetime，nullable）；
  - `field_id` 以 `context.` 前缀为保留命名空间，业务字段/自定义字段不得使用该前缀；
  - `resolve_fact(record, field_id, context)` 对 `context.*` 只读 `context['customization']`（或等价注入对象），不回写 record、不落库；缺失返回 `None`；
  - 算子由 `rule_predicate.operators_for_field_type` 派生；explain/snapshot 输出脱敏后的 context 快照。
- **审批策略兼容与单一解析算法**：既有审批策略 `org`/对象/生效期/优先级语义保持不变；M9a-1 完成后审批条件可直接引用 context 事实。审批策略与 `decision_variant` 的作用域匹配/特异性计算必须共用 `rule_customization` 提供的 `matches_scope(scope, context)`/`specificity_key(scope)` 纯函数（审批策略以适配器把现有列映射到同一匹配规则；无法映射的 legacy 行为集中在一个适配器并有 parity 回归测试），不得出现第二套特异性算法。若行为差异无法兼容，必须在实现中显式列为 legacy 例外并在审计中标注，而不是静默双跑。

#### 15.1.2 决策变体 schema 与发布

新增 schema `meta/schemas/decision_variant.yaml`（表 `decision_variants`，`tenancy: tenant`，`semantics.category: business_config`，`audit_aspect`、删除策略与索引按现有 schema 门禁声明）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 技术主键 |
| `code` | string(64) | 是 | 变体路由唯一 slug（发布自然键），沿用 `previous_ids` 重命名别名规则 |
| `name` | string(120) | 是 | 名称 |
| `target_type` | string(32) | 是 | owner 常量 `VARIANT_TARGET_TYPES = ('decision_table', 'decision_definition')` |
| `base_key` | string(64) | 是 | 被特化的决策表 `code` 或命名决策 `key` |
| `variant_key` | string(64) | 是 | 命中的目标决策表 `code` 或命名决策 `key`，不得等于 `base_key` |
| `scope_org_id` | string(64) | 否 | 由 `AXIS_SPECS` 派生列；空 = 通配；匹配 `context.org_id` |
| `scope_document_type` | string(64) | 否 | 由 `AXIS_SPECS` 派生列；空 = 通配；匹配 `context.document_type` |
| `scope_role_code` | string(64) | 否 | 由 `AXIS_SPECS` 派生列；空 = 通配；匹配 `context.role_code` |
| `priority` | integer | 是 | 默认 0；同 specificity 时越大越优先 |
| `effective_from` / `effective_to` | datetime | 否 | `[from, to)` 生效窗口；空 = 开放边界 |
| 发布公共字段 | — | — | `status`/`version`/`previous_ids`/审计公共字段沿用 `decision_table` 同构约定，状态机复用发布服务 |

- **SSOT 约束**：`scope_*` 列集合/长度/类型、`target_type` 枚举、具体性排序、上下文事实 id 必须由 `rule_customization` owner 的 `AXIS_SPECS`/`VARIANT_TARGET_TYPES`/`SPECIFICITY_ORDER` 派生并由契约测试校验与 schema 一致；schema 的字段标签为 view config/前端展示源（或由 view 生成器读取），禁止 resolver/frontend/view 各写一份轴列表。建议索引：`(tenant_id, target_type, base_key, status)`、`(tenant_id, code)` 唯一；`code` 沿用 rule_key 重命名别名规则。
- `rule_targets` 新增 target `decision_variant`（`value_fields` 由 schema 派生，复用 M8c）；发布/草稿/回滚/历史/缓存失效复用 `rule_config_publish_service`，不复制状态机。
- `decision_table_service`/`decision_runtime` 查找最终 key 前调用变体解析；`rule_catalog_service` 列表/健康检查与 `rule_model_audit` 覆盖变体引用/冲突/歧义。
- 变体发布校验：
  - `target_type`、`base_key`、`variant_key` 格式合法；
  - base/variant 目标存在于对应表且状态为 `active` 或 `draft`（active 发布要求目标为 active）；不得自引用；
  - `effective_from < effective_to`（若两者均有值）；scope 至少指定一个轴（全通配变体无意义，报 `RULE_VARIANT_SCOPE_INVALID`；若业务需全通配请直接用 base 替换）；
  - 同租户同 `(target_type, base_key)` 下精确同作用域（非空轴完全相同）+ 生效窗口重叠 + 同 `priority` 的 active 变体视为冲突，报 `RULE_VARIANT_SCOPE_CONFLICT`（发布阻断 + 审计发现）；
  - 错误码：`RULE_VARIANT_TYPE_INVALID`、`RULE_VARIANT_TARGET_UNAVAILABLE`、`RULE_VARIANT_SCOPE_INVALID`、`RULE_VARIANT_SCOPE_CONFLICT`、`RULE_VARIANT_AMBIGUOUS`、`RULE_VARIANT_DEP_UNKNOWN`。

#### 15.1.3 解析语义、缓存与集成

`resolve_variant(target_type, base_key, context, *, data_source=None) -> VariantResolution`：

1. 租户过滤 + `status='active'` + `target_type`/`base_key` 匹配；
2. 生效窗口：`effective_from <= context.effective_at < effective_to`（空边界开放）；
3. 作用域匹配：使用 `rule_customization.matches_scope(scope, context)` 统一匹配（`scope_*` 为 `None` 即通配，非空必须等于 context 对应轴）；
4. 特异性向量（逐维比较，越具体越优先）：
   - 顺序由 owner `SPECIFICITY_ORDER` 派生（初始：`org_id > document_type > role_code`），**不得由调用方传排序策略**；
   - 服务端实现与 `specificity_key(scope)` 共用，审批策略适配器也复用该函数；
5. 同特异性：`priority DESC` → `effective_from DESC`（空视为最小）→ `id DESC` 稳定决胜；
6. 若无候选 → 返回 base key（`matched_variant_id=None`）；
7. 选中变体指向的目标不可用（停用/删除/类型不匹配）→ fail-closed 抛 `RULE_VARIANT_TARGET_UNAVAILABLE`，不静默回退 base；
8. 若同特异性且 priority/effective_from 也相同命中多个 → 稳定 `id DESC` 并在 explain 标 `ambiguous=true`，同时审计产出 `RULE_VARIANT_AMBIGUOUS`（发布冲突校验应提前阻断正常配置）。

`VariantResolution` 字段：`target_type`、`base_key`、`resolved_key`、`matched_variant_id`、`matched_variant_code`、`specificity`（如 `['org','document_type']`）、`priority`、`candidates`（带过滤原因/胜出标记）、`context`（脱敏快照）、`ambiguous`。

- **缓存**：按 `(tenant, target_type, base_key, normalized_axes)` 缓存解析结果；发布/回滚/停用变体或目标表/定义时调用 `invalidate_customization_cache()`（与 `invalidate_decision_table_cache` 一并触发）；禁用缓存模式下测试验证仅靠 DB 一致。
- **集成点**：
  - `DecisionService.evaluate/evaluate_many` 与命名决策运行期解析先解析变体，再走既有表/定义执行；
  - `rule_simulate_service`/`rule_dry_run` 支持传入 `customization_context`（或 query/body 中 context 字段）；缺上下文按当前请求上下文，试算允许显式指定时间；
  - `rule_explainer` 统一信封增加可选 `customization` 字段（context、resolved_key、matched_variant、specificity、candidates）；不改变既有字段；
  - `trace`/审计记录变体命中与候选；
  - `rule_model_audit` 检查：变体目标存在、作用域冲突、歧义、base 未被引用/停用风险。

#### 15.1.4 API/UI 与验收

- API/目录：`/rules/fact-catalog` 下发 context 事实；变体 CRUD/发布走现有发布 API 模式（或新增 `/rules/decision-variants` 列表/草稿接口，响应复用 `options`/view config 元数据）。
- 规则中心：
  - `rule_center_view.yaml` 增加 `decision_variant` 的字段/标签/字典；字段集合/标签由 schema 生成或契约测试校验，`target_type` 等枚举由 `rule_customization.VARIANT_TARGET_TYPES` 经 `decision_meta`/view 元数据下发，不手写中文枚举；
  - `decision_meta` 增加 `customization` 元数据（由 `AXIS_SPECS`/`SPECIFICITY_ORDER`/`VARIANT_TARGET_TYPES` 派生）供前端渲染上下文输入与作用域文案；后端另外补充结构化 `fact-catalog` context 事实；
  - 决策配置页新增“定制变体”页签/列表（编辑作用域/优先级/生效期/目标）与“上下文试算”输入（轴由 `decision_meta.customization.axes` 动态渲染），展示命中变体与候选解释；
  - 文案/枚举来自后端元数据，沿用 M8 约束。
- 验收测试：
  - 变体匹配矩阵：多维作用域优先级、通配、生效边界、priority/effective/ID 决胜、无候选回退 base、目标不可用 fail-closed、同分冲突；
  - 多租户隔离/context 伪造拒绝测试；
  - 发布/回滚/缓存失效/历史/审计测试；bundle v2 变体 round-trip/validate/import draft 测试；
  - explain/simulate/dry-run 上下文快照与变体解释契约测试；审批策略原有回归不受影响；
  - 前端单测/组件测试覆盖变体列表与上下文试算。

### 15.2 M9b（P1）：自定义字段/事实接入规则模型

#### 15.2.1 Provider 契约与事实目录

- 规则事实目录新增可注册 provider 机制（owner 在 `rule_fact_catalog.py` 或独立 `rule_fact_providers.py`，由 `rule_fact_catalog` re-export）：
  - `FACT_SOURCE_SPECS`（owner 常量）声明来源 id/类型/是否可扩展/生成器：built-in 包含 `object_field`、`object_field_alias`、`system`、`derived_metric`、`decision`、`context`、`custom_field`；消费者（catalog、审计、前端）必须从 owner 派生来源集合；扩展 `fact_provider` 注册的 source 也必须在 `FACT_SOURCE_SPECS` 白名单/命名空间规则内登记，不得私造字符串来源；
  - `register_fact_provider(source, provider)` 仅接受 `FACT_SOURCE_SPECS` 中 `extensible=True` 的来源；provider 必须无副作用、只读。
- 自定义字段元数据 owner `meta/core/rule_custom_fields.py`（`CustomFieldSpec` dataclass/字段契约 + `CUSTOM_FIELD_STATUSES=('draft','active','inactive')` + 错误码常量）：
  - 元数据字段由 owner dataclass/schema 契约统一声明：`object_id`、`field_id`、`label`、`description`、`data_type`、`nullable`、`status`、`previous_ids`、`storage_column`、`permission_scope`；provider 实现、可选 `rule_custom_field` schema、bundle `required_custom_fields` 校验字段均为该契约的派生/子集并有相等/子集契约测试，禁止三处各写字段列表；
  - 运行时值解析：按对象/租户提供 `{field_id: value}`（可由 record loader 将自定义字段值注入 record，也可由 provider 解析；但 `rule_predicate.resolve_fact` 不新增第二套取值语义）；
  - **字段命名/生命周期**：`field_id` 必须以 `cf_` 或注册的客户命名空间前缀开头，符合 slug，长度 ≤64；对象内唯一；**active 后不可变**；重命名走 `previous_ids` 别名，旧 `field_id` 不得复用（错误码 `RULE_CUSTOM_FIELD_ID_REUSED`/`RULE_CUSTOM_FIELD_ALIAS_REUSED`）；不得占用 `context.`/`decisions.` 前缀。
- 若平台已有自定义字段元数据存储，直接实现 adapter；若当前仓库无对应元数据载体，则 M9b-0 新增 BO schema（暂定 `rule_custom_field`，字段从 `CustomFieldSpec` 派生 + 审计/状态/迁移），不在规则模块硬编码字段清单。
- 事实目录集成：
  - `object_facts` 聚合 provider 输出；自定义字段 fact `source='custom_field'`，`allowed_operators` 必须由 `rule_predicate.operators_for_field_type(data_type)` 派生；
  - `data_type` 必须属于 owner `FIELD_TYPE_OPERATORS` 的类型组（`string/number/date/boolean/...`）；未知/不支持类型 → `RULE_CUSTOM_FIELD_TYPE_INVALID`，禁止静默全量 fallback；
  - 字段标签/描述进入 explain；`previous_ids` 解析兼容旧字段名（读路径按别名映射到当前 field_id，写/新配置仅允许当前 field_id）；
  - 字段变更/注册/停用触发事实目录缓存失效（若有）。

#### 15.2.2 发布校验、引用保护与 bundle

- 规则引用扫描：决策表/命名决策/审批策略/BO 规则集等加载/发布时校验引用字段存在且状态可用；未知自定义字段报 `RULE_FACT_UNKNOWN`（错误信息带 object_id/field_id）。
- 自定义字段生命周期门禁：
  - 被 active/已发布规则引用的字段：
    - 不允许删除（`RULE_CUSTOM_FIELD_IN_USE`）；
    - 不允许破坏性类型变更（如 string → number；兼容扩宽需在 owner 定义矩阵；默认禁止 `RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN`）；
    - 停用（`inactive`）后：新规则不可选择/发布引用它；历史快照/重放仍可按该字段读取；试算显式允许历史字段并给出 warning；
  - 引用关系由统一事实引用索引/审计扫描产生，不靠各消费方自行 grep。
- bundle v2（§15.7）：
  - 导出时由 `rule_fact_catalog` 扫描待导出规则实际引用的事实自动生成 `required_custom_fields`（只含元数据引用，不含字段定义与数据值；字段集合从 `CustomFieldSpec` 子集派生，排序固定；**不人工维护、不手工编辑**）；
  - 目标环境 validate/import 时校验字段存在、类型兼容、状态 active；缺失报 `RULE_CUSTOM_FIELD_MISSING`，类型不兼容报 `RULE_CUSTOM_FIELD_INCOMPATIBLE`；
  - 若 bundle 中显式 `required_custom_fields` 与规则实际引用不一致，校验报 `RULE_MODEL_BUNDLE_INVALID`（防手工漂移）；
  - **bundle 不自动创建/修改自定义字段定义**（字段定义走平台自定义字段管理/各自的 schema/发布流程）。
- 验收测试：
  - provider 注册/目录聚合/类型算子 owner 一致性；别名重命名解析；
  - 发布期未知字段/类型不兼容/引用中删除阻断；停用后新发布拒绝、历史快照可读；
  - bundle v2 required_custom_fields 导出/校验/导入 draft 用例；
  - explain/dry-run 自定义字段标签与脱敏/权限范围测试。
- **M9b-3 收口（2026-12-19）**：管理 API 已落 `/api/v2/rules/custom-fields`（GET/POST）、`/custom-fields/<object_id>/<field_id>`（GET/PUT/DELETE）、`/rename`、`/status`、`/references`；Rule Center 新增「自定义字段」页签 `CustomFieldsPanel.vue`（列表/筛选/新增/启停/重命名/删除/引用查询，写操作受 `canWriteConfig` 控制）；`rule_fact_catalog.custom_field_facts` 对 `previous_ids` 保留 alias fact（`alias_of`/`deprecated`）供历史规则编译，`DecisionTableService.evaluate/simulate` 读路径做别名双向补齐；`RuleCustomFieldService.scan_references` 增加审批策略条件引用，delete 保护与 where-used 同步覆盖。

### 15.3 M9c（P1）：Rule Package / ALM 分层与严格生产门禁

> **状态：Deferred（ADR-0002，2026-12-19）；2026-12-20 瘦身复审：触发后默认按下列“触发后实施基线”执行，本节 §15.3.1–§15.3.3 为历史完整方案（仅外部发布者/多租户模板分发升级时采用）**；未触发门禁前不排期 M9c-1/M9c-2。
> **范围 SSOT**：`PACKAGE_COMPONENT_TARGETS` 初始仅 `decision_table`/`decision_definition`/`decision_variant`；**不包含**枚举、主数据、`type_definitions`（单据类型/行类型字典）、`line_type_assignment`、`doc_flow_rule`/Copy Control 等相邻对象（边界与分层见 ADR-0002 D5、ADR-0003、研究 §6.6–§6.9 与 §7；`doc_flow_rule` 归 §15.15 的 `doc_conversion` 配置组件，不进入 `rule_package`）。

**触发后实施基线（2026-12-20 头部产品对标瘦身复审，ADR-0002 D6 引用）**：

1. **默认轻量基线**：规则包继续作为通用 Customizing Package 的 `rule_model` component（复用 `customizing_package` manifest/依赖环检测/plan/apply 与 `package_deployments`/`extension_package_installations` 账本/回滚），不另建第二套 package store/账本；
2. **原子发布**：多规则集 activate/rollback 优先在 `RuleConfigPublishService` 新增事务编排入口，复用现有 validate/compile/publish 步骤；不先做全局 `publish_in_tx` 重构（strangler）；
3. **开关与界面**：`RULE_PACKAGE_STRICT` 等以现有 feature flag/control_parameter 表达，不建独立运行开关/健康子系统；CLI/API/UI 复用规则中心与包交付页签；
4. **升级条件**：仅当需要独立外部发布者/多租户模板分发身份（命名空间、所有权、独立生命周期、可回滚安装）时，才落薄三表 `rule_package*`（header/component/dependency，不复制 CP manifest 字段）；即使升级也避免全局发布重构与独立 UI；
5. **派生列表**：M10c `packages` 分组优先从 CP 账本/组件结果派生；`rule_sets` 引用索引按小项单独实施。

#### 15.3.1 Package 模型与 schema

新增无业务依赖 owner `meta/core/rule_package.py`（唯一持有 `PACKAGE_LAYERS = ('base', 'partner', 'tenant')`、`PACKAGE_STATUSES = ('staged', 'installed', 'disabled', 'rolled_back')`、`PACKAGE_MANIFEST_FIELDS`、`PACKAGE_CODE_PATTERN`、版本约束解析器、包错误码常量）；schema/CLI/bundle/包服务全部消费该 owner，不重复定义。

新增 BO schema（字段从 owner/schema 派生，必须走 schema 生成/迁移/审计）：

- `rule_package`：包版本安装记录
  - `id`、`code`（安装自然键，格式由 `PACKAGE_CODE_PATTERN` 校验；不含规则 key 的 slug 约束假设，owner 统一生成/校验）、`package_id`、`publisher`、`version`、`layer`（`PACKAGE_LAYERS`）、`display_name`、`description`、`bundle_hash`、`status`（`PACKAGE_STATUSES`，包生命周期，区别于规则发布状态；状态转换唯一由 package service 执行）、`installed_by`/`installed_at`/`activated_at`、审计公共字段；
  - 唯一性：同租户 `(publisher, package_id, version)` 唯一；重复同 hash 安装幂等（`unchanged`）；
  - **删除 `manifest_json` 自由 JSON**：原方案违反 §9.7 JSON 最小化；结构化依赖改存子表 `rule_package_dependency`。
- `rule_package_component`：包组件与所有权映射（**所有权唯一真源**）
  - `id`、`package_row_id`（FK → `rule_package.id`，`deletion_policy restrict/cascade` 按 schema 声明）、`target`（owner 常量 `PACKAGE_COMPONENT_TARGETS`，初始 `decision_table`/`decision_definition`/`decision_variant`）、`target_key`、`target_row_id`（本包激活时对应的规则行 id）、`component_version`、`component_hash`；
  - 用于升级/回滚定位“上一版本 active 行”、where-used 影响面与发布所有权校验；组件记录不可被普通规则编辑改写；
  - 不在各规则表新增 `package_id` 列，避免与组件表双写所有权。
- `rule_package_dependency`：包依赖边（替代 manifest_json）
  - `id`、`package_row_id`（FK → `rule_package.id`）、`depends_publisher`、`depends_package_id`、`version_constraint`（由 owner 解析器校验语法，支持精确版本与 `>=x.y.z`）、`created_at`；
  - 唯一索引 `(tenant_id, package_row_id, depends_publisher, depends_package_id)`；删除策略 restrict；索引支持反向 where-used/依赖图查询；
  - bundle 中的 `package.requires` 校验后落入该子表，包激活/回滚/依赖检查只读该表；禁止使用 JSON 自由字段查询依赖。
- 依赖与版本：
  - `manifest.requires` 条目字段集合由 `PACKAGE_MANIFEST_FIELDS`/schema 派生（`publisher`、`package_id`、`version_constraint`）；最小支持精确版本与 `>=x.y.z`（不引入复杂 SAT 求解器）；
  - 缺依赖/版本不满足：`RULE_PACKAGE_DEP_UNKNOWN` / `RULE_PACKAGE_DEP_VERSION_MISMATCH`；依赖停用：`RULE_PACKAGE_DEP_DISABLED`；环：`RULE_PACKAGE_DEP_CYCLE`；全部在 `rule_package.py` 定义。
- 命名空间/所有权：
  - `partner` 包的所有规则/变体 key 必须以 `<publisher>_<package_id>_` 前缀开头，否则 `RULE_PACKAGE_NAMESPACE_INVALID`；
  - `base` 包仅平台 publisher 可安装/激活（白名单在 owner 元数据）；
  - 同一 target/key 已被其他 package 拥有时，新包不得覆盖（应改用变体/新 key），报 `RULE_PACKAGE_KEY_CONFLICT`；`tenant` 包允许租户自有 key，但不得篡改 base/其他 publisher 所有权；
  - 所有权查询只读 `rule_package_component`（+ 规则发布记录辅助审计），禁止各规则表各自维护 owner 字段。

#### 15.3.2 安装、原子发布、回滚、停用

新增 `meta/services/rule_package_service.py`（编排层，不复制规则发布状态机）：

- `stage_bundle(bundle, *, user, data_source) -> package_row`：
  - 复用 §15.7 `validate_bundle`（含 package/variants/custom fields/namespace/deps，manifest 字段只来自 `rule_package` owner 契约）；
  - 将所有组件写为 draft（复用 `rule_config_publish_service.save_draft` / 共享内部 hook）；写入 `rule_package`（`status='staged'`）、`rule_package_component`、`rule_package_dependency`；**不改变 active**；
  - 同 hash 已 installed/unchanged 返回 `unchanged`（幂等）；不同 package 版本同 target/key 的所有权冲突在 stage 或 activate 预检明确报 `RULE_PACKAGE_KEY_CONFLICT`（两者都校验，避免脏 staged）。
- `activate_package(package_row_id/code, *, user, force=False) -> result`：
  - 预检：所有组件 draft 有效（编译/重叠/依赖/变体/自定义字段/类型）；依赖从 `rule_package_dependency` 查询且包已 installed；所有权冲突检查；任何错误返回结构化 `errors`，不写 active；
  - 单事务内按组件发布：从 `rule_config_publish_service.publish` 抽取共享事务内部 hook `_publish_component_in_tx`（这是对现有服务的唯一重构，禁止复制一套 publish 逻辑），发布成功记录 component `target_row_id`；任一失败整包回滚事务（DB 事务保证无部分 active）；
  - 成功后 package `status='installed'`、写 `installed`/`activated` 审计（含 package_id/publisher/version/layer/bundle_hash/组件列表）；成功替换既有同 key active 时记录被 supersede 的旧行到审计/rollback 元数据（供回滚/对比）。
- `rollback_package(package_row_id, *, user)`：
  - 校验当前 active 仍为本包激活的 `target_row_id`（若被其他直接发布改过 → `RULE_PACKAGE_ROLLBACK_CONFLICT`，要求先处理冲突或改用新版本）；
  - 单事务恢复各组件到安装前 active 行（若存在）或置 inactive（新建场景），更新 package `status='rolled_back'`，审计写 before/after；不删除历史。
- `disable_package(package_row_id, *, user)`：
  - 仅允许 `partner`/`tenant` 包；`base` 包禁止 disable（`RULE_PACKAGE_BASE_LOCKED`）；
  - 被其他 active 包依赖或 active 规则/变体引用时阻断（`RULE_PACKAGE_IN_USE`）；停用时事务内停用组件对应 active 行（或按策略仅禁后续解析，需在实现前评审；默认停用组件并保留历史）。
- **严格生产门禁**：新增 owner 配置/环境开关 `RULE_PACKAGE_STRICT`（取值 `0/1`，类似 `RULE_OVERLAP_MODE`，后续可接租户配置）：
  - 开启时：禁止直接调用 `rule_config_publish_service.save_draft/publish/rollback` 修改 package 拥有的 key（`RULE_PACKAGE_READONLY`）；禁止发布非 package 来源的新 key/版本（`RULE_PACKAGE_REQUIRED`）；
  - 只允许 `rule_package_service` 在内部事务/授权令牌下写入；内部 hook 校验 `internal_package_token`，外部 API 无法伪造；
  - 默认关闭以保持现有环境/测试兼容；生产部署配置开启并在审计/health 中暴露当前模式。
- 包生命周期审计事件：`PACKAGE_STAGE`、`PACKAGE_INSTALL`、`PACKAGE_ACTIVATE`、`PACKAGE_ROLLBACK`、`PACKAGE_DISABLE`，写 `audit_logs`（或统一审计服务既有表），禁止只写日志文件。

#### 15.3.3 CLI/API 与验收

- CLI（扩展现有 `meta/tools/rule_model_bundle.py`）：
  - `export --bundle-version 2 [--package-id --publisher --version --layer]`；
  - `validate --file bundle.json`；
  - `install --file bundle.json [--mode draft|publish]`（默认 draft；publish 等于 stage+activate）；
  - `publish-package --package <row_id/code>`、`rollback-package --package <row_id/code>`、`disable-package --package <row_id/code>`、`list-packages`；
- API（可选但建议同步）：规则中心“定制包”页签/接口，展示 package 列表/版本/hash/组件/激活状态、安装/回滚按钮；权限仅管理员，生产严格模式下仅允许通过包发布。
- 验收测试：
  - bundle v1 回归全部通过；bundle v2 package manifest/namespace/deps/variants/custom fields 校验；`rule_package_dependency` schema/迁移往返/依赖图/反向 where-used 测试；
  - schema/CLI/bundle 的 layer/status/manifest 字段集合与 `rule_package.py` owner 契约相等测试；bundle 不出现 `manifest_json` 依赖；
  - stage 不写 active；activate 原子成功与注入失败无部分 active；重复同 hash 安装幂等；
  - 升级后 rollback 恢复上一 active；被外部直接修改后 rollback 冲突拒绝；
  - 严格模式阻断直接 save/publish/rollback，内部 package token 放行；base disable 拒绝；
  - 依赖版本/环/所有权冲突/命名空间错误码测试；审计字段与 health 模式展示测试。

### 15.4 M10a（P2）：受控扩展注册表（禁止任意脚本）

> 状态（2026-12-19）：**已落码**，owner [meta/core/rule_extensions.py](../meta/core/rule_extensions.py)；说明：仅代码/配置白名单 manifest + callable，不含 DB/bundle 可执行字符串。`rule_dispatcher.dispatch` 已接线：context 提供 `decision_type` + `tenant_id` 时优先解析受控 `action_handler` 扩展并记录 `trace/explain`；禁用/无匹配回退内置处理器；未提供租户上下文时行为与原先一致（校验 `test_rule_m10a_extensions.py::test_action_handler_wired_into_rule_dispatcher`）。启动装载入口 `bootstrap_extensions(specs, registry=None, fail_fast=False)` 已提供并返回 `health_summary()`；不接任意脚本/动态路径。

- 新增 owner `meta/core/rule_extensions.py`：
  - `EXTENSION_KINDS = ('fact_provider', 'metric', 'action_handler')`；
  - 扩展清单（代码/配置白名单，**不存 DB/bundle 中的可执行代码字符串**）：`extension_id`、`kind`、`version`、`owner`、`capabilities`、`tenant_scope`、`enabled`；启动时校验契约与重复 id，失败即 fail-fast 或禁用并记录健康错误。
  - 契约：
    - `fact_provider`：提供元数据 + 纯函数解析器；由 `rule_fact_catalog`/`resolve_fact` 统一接入；必须确定性、无副作用、标注字段类型（受 owner 算子矩阵约束）；
    - `metric`：扩展 `rule_metrics` 注册表；声明 value_type/label/description/formula 契约；引用事实必须存在；
    - `action_handler`：为既有 typed decision/action 注册执行器；必须声明支持的 `decision_type` + `action`，返回统一执行结果（含 trace/explain 摘要）；只能由现有 dispatcher 调用，不能修改规则定义或绕过状态机；同一契约冲突时显式配置优先级并审计。
  - 错误码：`RULE_EXTENSION_UNKNOWN`、`RULE_EXTENSION_KIND_INVALID`、`RULE_EXTENSION_CONTRACT_INVALID`、`RULE_EXTENSION_DISABLED`、`RULE_EXTENSION_TENANT_DENIED`、`RULE_EXTENSION_ERROR`；
  - 失败隔离：扩展异常/超时捕获并转为 `RULE_EXTENSION_ERROR`，不产生部分业务写入；`explain`/`trace`/审计记录 `extension_id/version/kind`；M8d 审查扩展元数据不形成第二词表/第二动作矩阵。
  - 验收：契约测试、租户白名单、异常隔离、禁用回退既有 handler、审计留痕；不提供任意表达式/脚本评估器。

### 15.5 M10b（P2，gated）：Field Policy 输出契约

**启动门禁**：仅当出现明确的前端字段行为定制需求，并完成 `rule_decisions`/`rule_action_matrix` 契约评审后启动；**不得改变 TBD-2 的决策表 MVP 三类范围**（决策表不得直接输出 `field_policy`，除非另立 TBD-2 修订）。

若通过评审，最小设计：

- `rule_decisions` 新增 typed decision `FieldPolicyDecision`（非副作用、只读 UI 投影，加入 owner 的 `DECISION_TYPES` 与动作矩阵中只读投影分类；决策表不允许类型断言由 owner 保证）：
  - 输出字段：`field_id`（必须为对象合法字段/自定义字段）、`visibility`（`visible`/`hidden`）、`required`（`bool` 可空表示不覆盖）、`read_only`（`bool` 可空）、`default_value`（仅标量且通过字段类型校验，可空）、`reason`（短文本）；
  - 不携带任意 JSON/HTML/CSS/脚本；未知字段/未授权字段拒绝 `RULE_FIELD_POLICY_FIELD_INVALID`；
- 只读投影 API：`POST /api/rules/field-policy:evaluate`（名称可调），输入 `object_id`、`document_id`/`record`、`field_ids`、`customization_context`；返回每个字段的默认 UI 元数据 + 规则覆盖 + `explain`（含命中的规则/决策/变体）；
  - 仅返回调用方有权限查看的字段；字段权限过滤先于返回；缓存按 `(tenant, object, doc_type, context, field_set)` 并在规则发布/自定义字段变更时失效；
  - 失败策略：推荐 fail-open 到现有表单元数据 + 记录 telemetry/审计（不因规则异常隐藏字段），但权限/安全相关字段默认值不得 fail-open 绕过权限；契约测试覆盖。
- 验收：输出契约/权限/缓存/失败隔离/explain 测试；前端 metadata 消费契约测试（先 API 契约再 UI）。

**M10b-0 契约记录（2026-12-19 已落码；纯契约，不注册 typed decision、不新增 API/UI）**：

- **存量单一真源盘点**：`FieldPolicyEngine`（`FieldPolicy`/`NormalizedFieldPolicySet` + `/api/v2/meta/{object_type}/field-policies`）仍是字段可编辑/可见/必填唯一判定源；其既有硬守卫顺序为 `readonly_always > immutable > computed > ui.editable(false) > 策略 > mutability > 字段定义兜底`；`declarative_field_policy.py` 只读取对象 YAML `state_field_immutability` guard 参数，不是第二引擎；`field_policy_validation.py`/`field_policy_interceptor.py` 已承接字段策略校验/拦截，M10b-1 必须复用而非平行实现。
- **覆盖优先级（只收紧、不放宽）**：`permission → system_field → readonly_always → immutable → computed → ui.editable(false) → rule_field_policy → mutability → field_definition`；规则只能隐藏字段、置只读、新增必填、在可编辑且可见时提供标量默认值；不得放宽硬守卫、不可见字段或权限过滤结果。
- **失败策略**：规则求值异常/超时 fail-open 到现有引擎结果（仍需权限过滤），记录 telemetry/审计；规则输出非法（未知输出字段/非法类型）报 `RULE_FIELD_POLICY_OUTPUT_INVALID`，未知/未授权字段报 `RULE_FIELD_POLICY_FIELD_INVALID`。
- **owner 边界**：`meta/core/rule_field_policy_contract.py` 仅提供输出白名单/校验/收紧合并/权限过滤纯函数；`field_policy` 未注册进 `DECISION_TYPES`/`DECISION_TABLE_DECISION_TYPES`/`RULE_ACTION_MATRIX`，TBD-2 三类边界不变；M10b-1 再评审 typed decision 与只读投影 API。
- **契约测试**：`test_rule_m10b0_field_policy_contract.py` 覆盖输出白名单/类型/只收紧/权限前置过滤/未注册边界/优先级记录。

### 15.6 M10c（P2）：规则运营管理体验

全部复用既有 owner/执行器，不新增求值逻辑：

1. **决策表测试场景**：API/UI 输入样例 record/context + 表 code → 复用 `decision_table_compiler`/`rule_simulate_service`/`rule_explainer` 返回命中行、输出、解释；会话内可保存测试用例（仅测试数据，不影响发布规则）。
2. **Excel/CSV 导入导出决策表行**：
   - 导出/导入列由 schema + condition/output 结构元数据派生；导入先解析为规范 AST/typed output 并执行与原编辑器同一校验；
   - 错误按行号/列路径返回；导入**只写 draft**（复用 `save_draft`/bundle import），禁止直接 active；支持幂等 hash/diff 预览；
   - 不执行 CSV 内公式/脚本，不绕过发布门禁。
3. **Where-used 影响分析**：
   - 新增查询服务/API：给定 `target_type/target_key`（决策表/命名决策/变体/自定义字段/规则 key），返回引用它的决策表行、命名决策、审批策略、规则集、变体与 package；
   - 数据来自现有编译期字段引用索引/决策依赖表/发布元数据；无索引的能力先补索引，不靠运行期全表 grep；
   - UI 在删除/停用/克隆前展示影响面和阻断原因。
4. **Draft/Active/包差异**：
   - 复用 `rule_config_publish_service` 归一器 + canonical JSON 生成字段/行级 diff（含 bundle hash 对比），展示新增/删除/修改与重叠/风险提示；
   - 不手写第二套规范化。
5. 审计与权限：导入、测试场景保存、查询影响分析按租户/角色授权；所有写操作走审计事件。

> **边界说明（2026-12-19）**：决策表行 CSV 属于规则配置草稿，导入必须走 owner `RuleConfigPublishService.save_draft`（只写 draft 且复用发布校验）；DataAdapter data 轨的 `ImportStagingService`/`ImportExportService` 面向 BO 业务对象记录，不承接决策表配置草稿，避免出现第二导入器或绕过发布门禁。

### 15.7 Bundle v2 共享契约与兼容（M9a/M9b/M9c 共同前置）

- **唯一 owner（`meta/core/rule_model_bundle.py`）**：以 `BUNDLE_SPECS` 描述每个 bundle 版本允许的顶层/嵌套字段来源、是否为数组/对象、字段从哪个 schema/owner 派生、是否可选；`export_bundle`/`validate_bundle`/`import_bundle`/CLI/测试均从 `BUNDLE_SPECS` 与 `RULE_TARGETS` 派生，禁止在函数内写第二份字段白名单。
- **版本矩阵（由 `BUNDLE_SPECS` 生成）**：
  - `bundle_version: 1`：保持现有字段与行为（`kind/bundle_version/tables/definitions`），已有测试全部保持通过；
  - `bundle_version: 2`：在 v1 基础上允许并仅允许：
    - `variants`（可选数组，M9a，元素字段=`RULE_TARGETS['decision_variant']['value_fields']` 派生集合）；
    - `required_custom_fields`（可选数组，M9b，元素字段由 `CustomFieldSpec` 契约选择输出子集：`object_id/field_id/data_type`；由导出扫描实际引用自动生成，禁止手工漂移）；
    - `package`（可选对象，M9c，字段集合由 `rule_package.PACKAGE_MANIFEST_FIELDS` 派生；无时间戳等非确定性字段进入 hash）；
  - 不支持版本报 `RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION`；未知顶层/嵌套字段报 `RULE_MODEL_BUNDLE_INVALID`；v1 出现 v2 字段按未知字段拒绝（允许集合从 `BUNDLE_SPECS` 读取）。
- **确定性**：`tables` 按 `code` 排序、`definitions` 按 `key` 排序、`variants` 按 `code` 排序、`required_custom_fields` 按 `(object_id, field_id)` 排序；canonical JSON（sort_keys、无 NaN、统一空白）计算 bundle hash；导出/校验/导入使用同一 `canonical_serialize` 函数；package 对象字段顺序/规范化由 owner 统一。
- **字段来源与派生约束**：
  - 所有业务字段集合与顺序由 `RULE_TARGETS[target]['value_fields']`（schema 派生，M8c）提供，禁止在 v2 代码中手写第二份字段白名单；新增 target 自动进入 bundle 导出/校验循环（明确排除 list 必须在 owner 声明）；
  - `required_custom_fields` 由事实引用扫描结果 + `CustomFieldSpec` 派生，导出/校验/测试均验证“bundle 声明 == 扫描派生”，不允许调用方手工拼；
  - package manifest 字段由 `rule_package.py` 派生，bundle 校验不复制其字段名/枚举/版本约束解析。
- **校验与导入**：
  - `validate_bundle` 复用各 owner 校验：表/定义走编译器与发布校验，变体走 §15.1，custom fields 通过 provider 检查（§15.2），package 走 §15.3；零写入；
  - `import_bundle`/stage 只写 draft；错误码稳定且归 owner（`rule_model_bundle.py`：`RULE_MODEL_BUNDLE_INVALID`/`UNSUPPORTED_VERSION`/`KEY_INVALID`；`rule_package.py`：`PACKAGE_*`；`rule_customization.py`：`VARIANT_*`；`rule_custom_fields.py`：`CUSTOM_FIELD_*`），不得在服务里散落字符串；
  - 现有 bundle 审计字段（`rule_model_bundle_hash`/`importer`）保留；v2 增加 package 元数据（从 package row/owner 读取）；
  - CLI 输出/退出码：校验错误非零；dry-run 默认不写库。

### 15.8 任务拆解、依赖、实施顺序与风险控制

> **实施状态（2026-12-19 同步）**：M9-0/0a/0b/0c、M9a-1..4、M9d-1..4 **已完成**；**2026-12-19 元数据驱动复审新增 M9-0d/M9a-3b/M9a-3c 已完成**；**M9b-0/1/2 已落码（自定义字段 schema/迁移 v619、事实目录/provider、引用保护与 bundle v2 required_custom_fields）**；**M10a 已落码（受控扩展注册表，2026-12-19）**；**M10c 已落码（2026-12-19：`rule_ops_service.py` + `/api/v2/rules/ops/...` + `RuleOpsPanel.vue`）**；**M9c-0 补完已落码（2026-12-19：owner 纯函数 + ADR Q1–Q7 定稿）**，M9c-1/M9c-2 仍 **Deferred（ADR-0002，见 §15.3 状态与触发门禁）**；**M10b-0 契约已落码（2026-12-19：字段策略输出纯契约/边界测试）**，M10b-1+ **仍 gated**；`M9/M10 守卫` 已随 M9a/M9b/M9d/M10a/M10c 收口（含 owner 错误码/CSV 列/前端硬编码负向测试）；M9c/M10b 运行期守卫待对应 gate 放行后实施。

| 任务 ID | 内容 | 优先级 | 依赖 | 验收产物 |
|---|---|---|---|---|
| M9-0 | bundle v2 共享契约 owner：`BUNDLE_SPECS`（版本/顶层/嵌套字段来源）、canonical 序列化复用、v1/v2 兼容矩阵与契约测试；`rule_package.py` 等 owner 骨架与错误码登记 | P1 | M7b、M8c/M8d | `BUNDLE_SPECS`/字段派生/错误码 owner 契约测试；v1 回归 |
| M9-0a | `meta/core/schema_metadata.py` 只读元数据 helper 扩展（字段 map/标签/类型/枚举/默认值统一读取）与 M9 schema 元数据声明模板/派生契约（§15.11.2–§15.11.4） | P1 | M8c/M8d | helper 单测；RULE_TARGETS/decision_meta/view 均由 schema_metadata 派生；禁止服务直读 YAML 扫描 |
| M9-0b | 元数据门禁执行入口：`declaration_gate` + `schema_lint` + `sync_schema --diff` + `gen_capability_matrix --check --strict` + 迁移 roundtrip；接入 `rule_model_audit` metadata_consistency 与负向漂移测试 | P1 | M9-0a | 门禁脚本/CI 接入；漂移负向测试失败；strict 审计通过 |
| M9-0c | 迁移基础复用与前置修复（§15.13）：v603–v608 补 `migrate_pg(data_source)` 或明确 PG 升级口径；新增迁移版本号唯一性门禁（v608 双文件只登记基线、不改已应用文件）；固化迁移模板/roundtrip 测试；明确 `meta.tools.migration` schema/config/data 轨复用与 `migration_equivalence`/`pg_readiness_report` 门禁 | P1 | M9-0b | 迁移契约/重复版本负向测试；PG 兼容检查通过；`migration_equivalence --check` 通过；模板/命令文档化 |
| M9a-1 | `rule_customization.py` context owner（`AXIS_SPECS`/facts/`matches_scope`/`specificity_key`）、上下文事实、`resolve_fact`/explain context 注入、审批策略共享 helper parity 单测 | P1 | M3/M6/M8a、M9-0 | context 事实目录/求值/脱敏 explain 测试；轴/事实/顺序无第二份 |
| M9a-2 | `decision_variant` schema/迁移/target/发布/回滚/审计/缓存失效；bundle v2 variants 基础；schema 列由 `AXIS_SPECS` 派生契约 | P1 | M9a-1、M8c、M9-0 | schema 门禁/迁移往返/发布回滚/变体校验测试；schema-owner 相等测试 |
| M9a-3 | 变体解析接入 `DecisionService`/`decision_runtime`/`decision_table_service`/simulate/dry-run/explainer/audit；规则中心变体 UI/上下文试算（`decision_meta.customization` 派生） | P1 | M9a-2 | 解析矩阵/冲突/fail-closed/explain/前端测试；无手写轴枚举 |
| M9a-4 | 审批策略存量对齐：`DocumentApprovalResolver` 的作用域/优先级/生效期排序共享 `rule_customization.matches_scope`/`specificity_key`；审批条件接入已登记 `context.*` 事实；`sourcing_mode_policies` 仅登记为后续候选不迁移 | P1 | M9a-1 | 审批排序 parity（priority/effective_from/id）测试；审批条件 context 事实白名单/求值；无第二套排序 helper |
| M9b-0 | `rule_custom_fields.py` 契约（`CustomFieldSpec`/status/错误码）与 adapter/provider 契约；若无现有存储则 `rule_custom_field` schema+迁移（字段从契约派生） | P1 | M8a/M8c、M9-0 | provider/schema 契约测试；schema 门禁/迁移往返 |
| M9b-1 | 事实目录聚合（`FACT_SOURCE_SPECS`）、别名/生命周期、类型与算子 owner 校验、引用扫描与发布阻断 | P1 | M9b-0 | 目录/类型/引用保护/停用历史读取测试；source 白名单 owner 化 |
| M9b-2 | bundle v2 `required_custom_fields` 自动派生/一致性校验；字段变更缓存失效；explain/dry-run 集成 | P1 | M9b-1、M9a-2、M9-0 | bundle 依赖测试/手工漂移拒绝测试、缓存失效/回归测试 |
| M9c-0 | Rule Package/ALM 与既有 Config 轨边界定稿（§15.13.2）：复用/扩展 `app_deployments`/`app_installer`/`ArtifactStore`/plan_hash 还是独立 `rule_package*`；禁止双包/双回滚/双审计机制；形成 ADR 与契约测试 | P1 | M9-0、§15.3、§15.13 | 边界 ADR；无第二套包/回滚/审计；复用点契约测试 |
| M9c-1 | `rule_package`/`rule_package_component`/`rule_package_dependency` schema+迁移（无 manifest_json）；bundle v2 package manifest/namespace/依赖校验；CLI export/validate/stage | P1 | M7b、M8c、M9a-2、M9b-2、M9-0、M9c-0、§15.7、§15.13 | 包 schema 门禁/迁移往返（含 `migrate_pg`）；依赖表/所有权/字段派生契约测试；CLI 测试 |
| M9c-2 | 共享 publish hook 抽取 + 事务内原子 activate/rollback/disable + 严格模式 + 审计 + API/UI（可选） | P1 | M9c-1 | 原子失败无部分 active/回滚/严格门禁/审计测试；所有权只读组件表 |
| M9d-1 | `rule_keys` 参数维度 scope/combo key 纯函数（复用 `_natural`）+ `rule_customization` 适配 `PARAMETER_DIM_SPECS`/`control_parameter_dims(context)`（dim 顺序由 `rule_keys` 派生）；context 试算/`decision_meta` 接线 | P1 | M9a-1、现有 `control_parameter_service`、M9-0 | key 归一化单测；维度适配相等契约测试；context→dims parity；`resolve/explain/candidates` 回归；无第二维度列表 |
| M9d-2 | 控制参数写入守卫全路径收敛：以 `rule_config_semantic_guard` 为唯一唯一性语义 owner（同 scope 仅一条 active；同 rank `duplicate_priority` / 不同 rank `dimension_conflict`），`sales_config_guard_service` legacy 映射；CRUD/发布/bundle 导入/Excel-CSV 导入统一校验；错误码 owner 与审计；确认不新增 customizing 宽表 | P1 | M9d-1、M9-0 | 双守卫 parity；全写路径重复/类型/引用/跨租户失败测试；fail-open/fail-closed 注入；schema 审计无新宽表；无第二判重口径 |
| M9d-3 | 控制参数元数据/类型语义收口：`CONTROL_PARAMETER_VALUE_TYPES`/布尔字面量/类型解析与校验单点 owner（resolver/guard/simulate 复用），与 `control_parameter_def.yaml` `value_type` 枚举契约一致；`decision_meta.customization.parameter_dims` 标签/类型从 `schema_metadata` 派生；无新 schema | P1 | M9d-1、M9d-2、M9-0a | schema-codec 契约测试；resolver/guard 类型行为 parity；前端/元数据标签无硬编码；无第二 value_type 解析器 |
| M9d-4 | 存量 customizing 直读与语义收敛（§15.12.3）：`quality_inspection_service`/`store_day_close_service`/`retail_return_service`/`retail_guards`/`receipt.line_mixin` 直查 SQL 收敛到 `parameter_reader`/resolver；`invoice_pricing_adapter` 的 rank 方向/打分语义先审计再对齐；`parameter_reader` 4 维列表引用 `rule_keys`；审计禁止直查新代码 | P1 | M9d-1（可并行 M9d-2/3） | 6 处改造单测与回归；`billing_pricing_mode` 新旧语义对照报告/切换门禁；直查 SQL 扫描白名单（仅 rule_catalog_service 只读列举） |
| M10a | 受控扩展注册表 fact/metric/action 契约、租户白名单、失败隔离、审计；注册来源必须落 `FACT_SOURCE_SPECS` | P2 | M8a、M8d（可并行 M9） | 契约/异常隔离/禁用回退测试；无任意脚本/无第二来源词表 |
| M10b | field policy typed decision 输出契约、只读投影 API、权限/缓存/fail-open 策略；契约不产生第二套 decision 类型词表 | P2（gated） | M9a/M10a/action 矩阵评审；不改变 TBD-2 | 契约评审记录 + 输出/权限/缓存测试（未过 gate 不写实现） |
| M10c | 决策表测试场景、Excel/CSV 导入导出、where-used 影响分析、draft/active/包 diff；列/字段全部由 schema/owner 派生 | P2 | M9a/M9c | API/UI 测试；仅写 draft/复用编译器/解释器/审计证据；无第二套规范化 |
| M9-0d | 元数据守卫补强（§15.14）：`rule_model_audit` 增加 `PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS`、`decision_meta.customization` 的 axes/fields/parameter_dims ↔ owner+schema 契约、前端生产代码轴/维度硬编码扫描；负向测试与 finding 码纳入审计 | P1 | M9-0b、M9a-3、M9d-3 | 审计 strict 通过；篡改 owner/schema/参数维度的负向测试失败；前端硬编码扫描无违例 |
| M9a-3b | 前端变体轴元数据闭环（§15.14 F1）：`DecisionConfigEditor.vue` 与 `decisionConfig.js` 移除 `scope_*` 硬编码，按 `meta.customization.axes` 动态初始化/渲染/提交；更新 `decisionConfig.spec.js` 并加动态轴/静态扫描契约测试 | P1 | M9a-3 | 新增/修改轴时界面与 payload 自动跟随；前端单测通过；生产前端无硬编码轴/scope 字段 |
| M9a-3c | 决策配置编辑器元数据补全（§15.14 F2）：`decision_meta` 增加 entry/dependency 字段标签（`schema_metadata` 派生）与变体候选列（owner 常量派生）；前端替换硬编码 `condition_json`/`output_json`/候选列并补契约测试 | P2 | M9a-3b | 编辑器标签/候选列均来自 metadata；schema/owner 变更联动测试通过；前端无第二份标签/列清单 |
| M9/M10 守卫 | 扩展 M8d `metadata_consistency`：新 owner 枚举/错误码/schema/view/bundle/CLI 字段一致性、错误码 owner 扫描、SSOT 负向测试 | P1（随增量） | 各 owner 稳定后持续 | `rule_model_audit --strict` 覆盖 M9/M10；漂移负向测试失败 |

**实施顺序建议**：

1. **M9-0 → M9-0a → M9-0b → M9-0c 先行**：先固定 bundle v2/owner/错误码/字段派生契约、schema 元数据 helper/门禁与迁移基础修复（PG/版本唯一性/模板），防止 M9a/b/c 各自手写字段、直接读 YAML 或产生不可迁移的 schema；
2. **M9a-1 先行**（只加 context 事实与 explain 快照，低风险且可被审批/规则立即使用）；
3. **M9a-1 → M9a-2 → M9a-3 / M9a-4**：变体 schema/发布/解析/试算/审计/前端闭环；审批策略作用域/排序共享与 context 事实对齐可并行落地；
4. **M9b-0 → M9b-1 → M9b-2**：让自定义字段可靠进入规则与 bundle；
5. **M9c-0 → M9c-1 → M9c-2**：先定稿与既有 Config 轨/app_deployments 的边界（禁止双包/双回滚），再做包 schema/发布 hook/原子回滚与严格生产门禁；
6. **M9d-1 →（M9d-2 / M9d-3 / M9d-4）**：在 M9a-1 context owner 确定后即可并行启动；先适配 context→参数维度与解释/试算，再收敛全写路径守卫（不新增 customizing 宽表）、统一 value_type/标签元数据（契约对照 schema `enum_values`）、收口 §15.12.3 存量直读 SQL 与语义冲突（`billing_pricing_mode` 必须先生成新旧语义审计/门禁再切换）；与 M9c 无强依赖，但 `M9d-2` 若新增错误码需落在 M9-0 owner 契约；
7. **M10a → M10c** 可作为 P2 并行/后续；**M10b 仅在 gate 通过后排期**；每个里程碑落地时同步补 M9/M10 守卫。

**风险与控制**：

- 风险 1：上下文轴/特异性规则不清晰导致同一请求结果不稳定。控制：owner 固定轴与排序（§15.1.3）；所有解析返回 `candidates`；发布期冲突阻断 + 运行期 `ambiguous` 告警 + 审计；测试覆盖边界/同分。
- 风险 2：跨租户/字段权限泄露。控制：context 的 tenant 只取会话，禁止请求体覆盖；字段 provider 输出按租户/权限过滤；变体/自定义字段/field-policy API 全量多租户负向测试。
- 风险 3：自定义字段类型漂移破坏存量规则。控制：`field_id` active 后不可变、类型变更白名单/禁止、引用扫描阻断删除、停用只保历史读取；bundle 校验字段缺失/不兼容。
- 风险 4：包激活部分成功导致线上状态不一致。控制：抽取共享事务 hook，所有组件在单 DB 事务内发布；失败注入测试证明无部分 active；rollback 校验当前 active 未被外部改动。
- 风险 5：bundle v2 与 package/variant 引入第二套字段/序列化/状态机。控制：字段只用 `RULE_TARGETS` 派生集合，hash/序列化只用单 canonical 函数，状态转换只在发布服务/package service；M8d 审计新增 owner 与契约测试；v1 回归必须零变化。
- 风险 6：严格生产模式误伤现有流程/紧急修复。控制：默认关闭；开启前提供 preflight/health 展示；保留受审计的 break-glass 路径（需权限与审计，不能绕过留痕）或明确只允许 package 内部 token。
- 风险 7：新增 owner 词表与 schema/view/CLI/bundle 漂移。控制：`BUNDLE_SPECS`/`AXIS_SPECS`/`CustomFieldSpec`/`PACKAGE_MANIFEST_FIELDS` 等由 owner 生成或契约测试；`rule_model_audit` 对新增 owner/错误码/字段集合逐项校验，负向测试必须失败；禁止自由 `manifest_json`/所有权双列。

**M9/M10 总体验收**：§11 的 M9a–M9d、M10a–M10c 对应项勾选；bundle v1 全部既有测试回归通过；新增 schema 通过 `declaration_gate` / `schema_lint` / `sync_schema --diff` / `drift_check --strict` 无漂移 / `gen_capability_matrix --check --strict` / 生成物与迁移 roundtrip（含 `migrate`/`verify`/`rollback`/`prerequisites`/`migrate_pg`）检查（§15.11.4、§15.13）；`migration_equivalence --check` 通过、PG 兼容/`pg_readiness_report` 通过、迁移版本号唯一（v608 重名只登记基线不改已应用文件，新迁移从 v617 起唯一递增）；`rule_model_audit --strict` 无新增 owner/元数据漂移；SSOT 契约测试（轴/事实/目标类型/schema 字段/包字段/自定义字段/bundle v2 字段/错误码 owner/参数维度适配/value_type 契约）全部通过；变体、包、自定义字段、扩展、运营 UX、参数型 customizing 均有多租户与失败路径测试；无 `xxcustomizings` 等平行宽表 schema；§15.12 存量直读清单清零（白名单仅 `rule_catalog_service` 只读列举）且 `billing_pricing_mode` 语义切换有审计门禁；审批策略排序 parity 通过；M9c 边界 ADR 确认无第二套包/回滚/审计机制。

### 15.9 单一事实（SSOT）审视结论与已修正项（2026-12-18 复核）

按 §9.7/§14.0 约束复核 §15 草案，发现并修正以下问题：

| # | 原问题 | 违反的 SSOT/元数据约束 | 已修正（写入本 spec） | 守卫测试/审计 |
|---|---|---|---|---|
| 1 | `rule_package` 使用 `manifest_json` 承载依赖 | 违反 §9.7 JSON 最小化；依赖不可索引/反查/约束校验 | §15.3.1 删除 `manifest_json`，新增 `rule_package_dependency` 子表与 owner 解析/索引；§15.0 硬约束 8 | 依赖图/where-used/迁移往返；schema 无自由 JSON 依赖字段 |
| 2 | context 轴列表、scope 列、context facts、特异性顺序分散在 §15.1.1/15.1.2/15.1.3/UI 多处 | 多份轴真源易漂移 | owner `rule_customization.AXIS_SPECS`/`SPECIFICITY_ORDER` 派生 API；§15.0.1 矩阵；schema/fact catalog/resolver/decision_meta/view 契约 | 轴/scope 列/context fact/decision_meta/前端选项一致性测试 |
| 3 | approval policy 既有 scope/priority 与变体解析可能形成两套特异性算法 | 同一语义双算法 | §15.1.1 统一复用 `matches_scope`/`specificity_key`，legacy 仅集中适配并 parity 测试 | approval policy 回归 + parity + 禁止第二套排序字面量扫描 |
| 4 | bundle v2 顶层/嵌套字段可能在 export/validate/import/CLI 重复手写 | 字段白名单多份 | §15.7 `BUNDLE_SPECS` + `RULE_TARGETS`/`CustomFieldSpec`/`PACKAGE_MANIFEST_FIELDS` 派生；验收/审计覆盖 | v1/v2 字段相等契约测试；v1 零回归；未知字段负向测试 |
| 5 | `required_custom_fields` 若人工维护会与规则引用漂移 | bundle 重复声明事实 | §15.2.2/§15.7 规定导出自动扫描引用生成、校验声明与实际一致，否则 `RULE_MODEL_BUNDLE_INVALID` | 自动派生相等测试、手工篡改负向测试 |
| 6 | `CustomFieldSpec` 元数据字段可能在 provider/schema/bundle 各写一份 | 字段元数据多份 | §15.2.1 以 `rule_custom_fields.CustomFieldSpec` 为 owner，schema/bundle 派生/子集契约；`FACT_SOURCE_SPECS` owner 化来源 | 字段集合子集/相等测试；source 白名单审计 |
| 7 | 包所有权/依赖字段可能在规则表、bundle、CLI 重复 | 所有权/字段多源 | §15.3.1 所有权只在 `rule_package_component`；`rule_package.py` 唯一持有 manifest 字段/层/状态/版本约束；rule 表不加 package_id | 表无所有权列检查；schema/CLI/bundle 与 owner 字段相等测试 |
| 8 | 错误码散落在各段文本/服务字符串 | 错误码无 owner | §15.0 硬约束 7 + §15.0.1 各 owner 错误码表；验收/审计增加 owner 扫描 | 所有新错误码常量存在于 owner 且消费方无字面量复制 |
| 9 | view config 字段标签/枚举可能被手写第二份 | UI 元数据双真源 | §15.0 硬约束 9 + §15.1.4：`decision_meta.customization` 与 schema/view 契约；字段标签以 schema 为源 | view/schema/owner 契约测试；前端禁止硬编码枚举字面量 |
| 10 | M9/M10 新 owner 未明确接入 M8d 审计 | 新增词表未受守卫 | §15.0.1 末行 + §15.8 任务 `M9/M10 守卫` + 总体验收 | `metadata_consistency` 新增检查项与负向测试；`--strict` 通过 |
| 11 | `xxcustomizing(org,itemgroup,controlparam1,controlparam2)` 若按每结构一张宽表落库，会与既有 `control_parameter` 两表形成两套 customizing 解析/守卫/发布实现 | 同一配置模型双实现 + 每加参数即改 schema/迁移 | §15.10 定稿选项 A：复用 `control_parameter_defs` + `control_parameter_values`；M9d 仅补 context→dims 适配、全写路径守卫收敛、解释/试算接线；明确禁止新增 `xxcustomizings` 平行宽表 | 无新宽表 schema 审计；`PARAMETER_DIM_SPECS` 与 `CONTROL_PARAMETER_DIM_FIELDS` 相等契约测试；resolve/guard/explain parity 测试 |
| 12 | spec 状态与代码现实漂移：§15/§15.12 写“未实现/待排期”，但 M9-0/M9a/M9d 已提交落码；M9c 已由 ADR-0002 判 Deferred | 同一状态事实多处且过时，误导后续排期/评审 | 统一状态源写入 §15 头部、§15.3、§15.8、§11：M9-0/M9a/M9d 已完成；M9b 未立项；M9c Deferred（ADR-0002+触发门禁）；M10 pending/gated | 文档与提交记录/§11 勾选一致；后续增量只在此状态块与 §11 更新，不在各段重复叙述状态 |
| 13 | 相邻对象缺少 spec 级边界：`type_definitions`（单据/行类型统一载体，`document_type`/`line_type` 为只读切片视图）、枚举、主数据、`doc_type copy control` 未登记，后续可能被误并入 M9c `rule_package` | 同一对象多份定义/包边界漂移 | §15.3 范围 SSOT 明确不含相邻对象；§15.12.1 补登记 `type_definitions`、`doc_flow_rule`/`doc_flow_edges`、枚举/主数据边界；`type_definitions` 现无 `tenant_id`（`PLATFORM_TABLES`）但业务应租户级的改造与交付路径记入 TODO L20（ADR-0002 D5、研究 §6.6–§6.9） | 相邻对象只能按 ADR-0002 分层交付；禁止将枚举/主数据/类型字典写入 `rule_package_component`；TODO L20 有唯一登记 |
| 14 | “下游拉上游/转单规则”事实缺失且易被等同于 copy control：`doc_flow_rule` 在平台库无 `tenant_id`（规则全局）、`doc_flow_edges` 有 `tenant_id`；同时存在大量业务专属 `create_from_*`/转换服务（硬编码映射 + `attach_edge`） | 转单规则/复制控制/边事实的 owner 与租户维度不清 | §15.12.1 登记 `doc_flow_rule`/`doc_flow_edges` 与专属服务并存现状；明确 `doc_type copy control` 为未来租户级 Rule/Config Package 目标（当前无独立 schema；`billing_pricing_mode` 为现有相近控制参数）；收敛与租户维度评估记入 TODO L20 | `doc_flow_rule` 不误入 `rule_package` 组件目标；跨租户规则/边测试；转单收敛按 CAP-10 分阶段，不在 M9c 顺手扩范围 |
| 15 | `document_type_id`/`line_type_id` 在 control_parameter、`line_type_assignments`、decision_variant context 中多处引用，但未声明其 ID 来自 `type_definitions`（视图只读切片） | 引用对象真源不清，可能被误建成独立表/重复字典 | §15.10/§15.12.1 注明：`document_type`/`line_type` 是 `type_definitions` 的只读切片（业务键 `(scope_bo, level, code)`），任何配置只引用其 id，不新建平行类型表；租户级改造（TODO L20）若落地，引用方/缓存/测试随同一迁移更新 | schema 引用的类型 ID 校验；禁止新增 `document_types`/`line_types` 可写表；类型字典租户化时 `line_type_assignment`/resolver/context 测试联动 |
| 16 | 元数据模型驱动复审发现：前端变体表单仍硬编码 3 个 `scope_*` 字段与 payload；decision_meta 的 entry/dependency 标签与候选列硬编码；审计未覆盖 decision_meta 且未校验 `PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS` | 前端/schema/owner 双真源；审计门禁不完整 | 新增 §15.14 细化实现与任务 `M9a-3b`/`M9a-3c`/`M9-0d`：前端按 `meta.customization.axes` 动态化、decision_meta 补标签/候选列、审计增加 owner/schema 契约与前端硬编码扫描 | 动态轴契约测试、前端静态扫描、审计负向测试（篡改 owner/schema 必须失败）；详见 §15.14 |

**复核结论**：§15 当前已满足 SSOT 约束；上述修正主要是把 owner → schema → service → bundle → view → audit 的派生链路写死为契约，作为后续实现/评审的门禁。若实现中发现新维度（如新增上下文轴），必须同时更新 owner、schema 派生/迁移、bundle 字段来源、UI 元数据与审计测试，单点改动不完整不得合入。**2026-12-19 增量复核补充**：状态真源、相邻对象分层边界与 `doc_flow`/`type_definitions` 事实已补入 §15.3/§15.8/§15.12；M9c 不扩包范围，租户级类型字典/转单规则改造统一登记 TODO L20，避免在多个 spec 段落重复定义。

### 15.10 参数型 Customizing 表基座（选项 A：复用 `control_parameter` 两表，定稿 2026-12-18）

> 适用：`xxcustomizing(org, itemgroup, controlparam1, controlparam2)` 这类「按组织/物料组等维度组合给出参数值」的 customizing 表。
> 结论：**采用选项 A** —— 不新建 `xxcustomizings` 宽表，复用现有 `control_parameter_defs`（参数名字典）+ `control_parameter_values`（维度组合取值）；M9d 只补齐契约适配、全写路径守卫与解释/试算接线。

#### 15.10.1 定位与边界

| 配置形态 | 承载 | 说明 |
|---|---|---|
| 行为开关 / 业务默认值 / 按维度分化的稀疏参数值 | `control_parameter_defs` + `control_parameter_values`（本节 M9d） | 参数名 = defs 行；维度组合取值 = values 行 |
| 规则条件 / 决策输出整表、整定义替换 | M9a `decision_variant` | 不塞进 `control_parameter` |
| 结构选择（如行类型确定） | `line_type_assignments` 等专用确定表 | 不塞进 `control_parameter` |
| 自定义字段进入规则事实 | M9b `rule_fact_provider` / `CustomFieldSpec` | 不塞进 `control_parameter` |

- 进入门槛沿用 `control_parameter_def.yaml` 头注释（参数按 ≥2 维度分化或确定会分化；是行为开关/业务默认值而非结构选择；sales 域首期参数 ≤12 个，超出应建专用对象）。
- **明确不做**：为每个 customizing 结构创建 `xx_*` 宽表（如 `xxcustomizings`）；把 `controlparam1`/`controlparam2` 变成列而不是 defs 行；用 YAML 承载租户运行期 customizing 值（YAML 只做 schema/模板/导出/CI 声明，运行期真源仍在 DB 并经发布服务管理）。

#### 15.10.2 逻辑结构 → 物理表映射

| 逻辑 `xxcustomizing` 列 | 物理落点 | 约束 / 说明 |
|---|---|---|
| `org` | `control_parameter_values.org_id` → `orgs.id` | 空 = 全部组织通配；写入守卫校验组织存在 |
| `itemgroup` | `control_parameter_values.item_group_id` → `item_groups.id` | 空 = 通配；写入守卫校验物料组存在 |
| `controlparam1` / `controlparam2` | `control_parameter_defs` 两行（`code='controlparam1'`/`'controlparam2'`）+ `control_parameter_values.control_parameter_id` | 参数定义唯一 `UNIQUE(tenant_id, code)`；值类型由 `value_type` 决定 |
| 单元格值 | `control_parameter_values.value`（TEXT） | 按 `defs.value_type` 解释（bool/enum/int/decimal/number/string/ref）；写入时守卫校验类型，解析失败记 ERROR 并回落默认值 |
| 附加维度 | `control_parameter_values.document_type_id` / `line_type_id` | 既有 4 维能力；空 = 通配 |
| 优先级 / 具体度 | `control_parameter_values.specificity_rank`（默认 100，数小优先） | 同参数同维度组合只允许一条 active；同 rank 报歧义 |
| 状态 / 版本 | `control_parameter_values.status`（active/inactive，draft 仅发布流）+ 发布历史 | 运行期只解析 active；草稿/发布/回滚复用 `rule_config_publish_service` |
| 租户 | `tenant_id`（schema `tenancy: tenant` 自动生成） | 会话/鉴权注入，请求体不可覆盖；模板租户行仅作 fallback，不跨租户泄露 |

- 逻辑一行 `(org, itemgroup, controlparam1, controlparam2)` **不是物理一行**：`controlparam1`、`controlparam2` 各对应一条 `control_parameter_values` 行（各自的 `control_parameter_id` 指向对应定义）。新增第三个参数只需新增 defs 行 + values 行，不改 schema/迁移。
- 映射示例：

  ```text
  control_parameter_defs:
    code=controlparam1, value_type=bool,   default_value=true
    code=controlparam2, value_type=string, default_value=standard

  control_parameter_values:
    controlparam1 | org_id=10 | item_group_id=20 | specificity_rank=10 | value=false
    controlparam2 | org_id=10 | item_group_id=20 | specificity_rank=10 | value=express

  resolve_many(['controlparam1', 'controlparam2'], {'org_id': 10, 'item_group_id': 20})
    -> {'controlparam1': False, 'controlparam2': 'express'}
  ```

- 若业务上需要「矩阵视图」，由 M10c 运营体验做只读投影/导入导出，不落物理宽表。

#### 15.10.3 Schema 与写入守卫（复用 + 补强）

- 复用既有 schema `meta/schemas/control_parameter_def.yaml`、`control_parameter_value.yaml`；本轮不新增 customizing schema/表。如确需补索引或字段说明，只改这两个 YAML 并经生成器产出 SQLite/PG 基线与迁移，禁止平行 DDL。
- 既有 owner / 守卫：
  - 读取/解析 owner：`meta/core/control_parameter_service.py`（`ControlParameterResolver`：一次装载 active 定义与取值、内存匹配、`resolve_many/explain/candidates`）；
  - 写入语义守卫：`meta/services/sales_config_guard_service.py`（D1–D4：enum/ref/target_bo 一致性、已有取值后 code/value_type 等不可改；V1/V2：值类型校验、NULL 归一化后维度组合 + rank 判重）与 `meta/services/rule_config_semantic_guard.py`（active 引用存在/启用、`dimension_conflict` / `duplicate_priority`）；
  - 发布/草稿/回滚/缓存失效：`rule_config_publish_service`（target `control_parameter_value`）与 `rule_targets`。
- M9d 补强要求：
  1. **维度与判重口径单点（owner 修正）**：维度集合与 NULL 归一化沿用 `meta/core/rule_keys.py`（`CONTROL_PARAMETER_DIM_FIELDS` 派生自 `rule_scenarios.factor_keys`；`_natural` 统一把 `None`/空串归一为 `*`；发布审计键复用 `control_parameter_value_key`）。M9d 在该模块新增 `control_parameter_scope_key(row)`（仅归一化维度拼接）与 `control_parameter_combo_key(tenant_id, control_parameter_id, row)`（scope + `specificity_rank`，rank 默认 100）；写入 guard、发布/导入校验、试算 `candidates` 与审计统一调用，不得再写第二份 `COALESCE` SQL、排序字符串或 `None/0/*` 归一化。
  2. **唯一性语义定稿（消除现有双守卫冲突）**：同租户 + 同 `control_parameter_id` + 同 `control_parameter_scope_key` 只允许一条 `active` 取值。同 scope 且同 `specificity_rank` 报 `duplicate_priority`；同 scope 但不同 rank 仍报 `dimension_conflict`（避免被更低 rank 永久遮蔽的死配置）。现状 `sales_config_guard_service._count_value_dup` 仅比较同 rank、`rule_config_semantic_guard` 比较同 scope，二者不一致；M9d 统一到上述更严语义并补 parity 回归。
  3. **错误码与失败口径**：机器可读语义码沿用 `meta/services/rule_config_semantic_guard.py` 的 `SEMANTIC_*`（`dimension_conflict`/`duplicate_priority`/`ref_missing`/`ref_inactive` 等）；`sales_config_guard_service.SalesConfigGuardError` 仅作为 legacy 适配器映射到同语义码/字段，不新增第二套错误码字面量；确需新码必须在语义守卫 owner 常量表登记并同步 §15.0.1。交互 CRUD 写路径查询失败沿用现有 fail-open + WARNING；发布 / bundle 导入 / package 校验必须 fail-closed 阻断并记录审计，不得混用。
  4. **全写路径覆盖**：现有守卫只覆盖 bo_api 拦截器链，`manage_api` 与 Excel/CSV 导入绕过；M9d 要求所有写路径（BO CRUD / manage API / 发布服务 / bundle 导入 / 导入导出）落库或发布前统一走同一校验；绕过路径不得产生同参数同维度重复 active 行；bundle/package 导入只写 draft，但 draft→active 发布前仍须执行同一校验。
  5. **租户约束**：所有查询带 `tenant_id`；租户 1 模板行仅作为 fallback 候选，非租户 1 禁止写入/修改租户 1 行；引用校验（`control_parameter_id`/`org_id`/`item_group_id` 等）必须在租户内完成。
  6. **无新表审计**：`rule_model_audit` / schema lint 检查不得出现 `xxcustomizing*` 替代表；若未来确需新增参数维度，必须扩展 `control_parameter_values` YAML + 生成迁移 + 更新 `factor_keys`/adapter/契约测试，禁止旁路新表。

#### 15.10.4 解析语义与规则模型接线

- 解析算法不变（禁止复制/重写）：
  1. `rule_customization.control_parameter_dims(context)` 把 `CustomizationContext` 转成 dims dict，key 必须与 `rule_keys.CONTROL_PARAMETER_DIM_FIELDS`（源 `rule_scenarios.factor_keys`）一致：`org_id` / `document_type_id` / `line_type_id` / `item_group_id`；缺失维度省略或为 `None`。`PARAMETER_DIM_SPECS` 仅声明上下文属性映射（`org_id→org_id`、`document_type→document_type_id`、`line_type_id→line_type_id`、`item_group_id→item_group_id`），其 dim 集合/顺序必须从 `rule_keys.CONTROL_PARAMETER_DIM_FIELDS` 派生并由契约测试断言相等；`document_type`/`document_type_id` 等异名映射只在该适配器出现，禁止服务/前端二次映射。
  2. 行匹配：某行所有非空维度必须等于调用方 dims；行要求某维度但调用方未提供 → 不命中；候选按 `specificity_rank` 升序 → `id` 升序 → 租户优先（本租户行先于租户 1 模板行），首个命中胜出；全不命中回落 `control_parameter_def.default_value`。
  3. 类型解释按 `value_type`（bool 支持现有 true/1/yes/y/是 等口径）；解释失败记 ERROR 并回落默认值（沿用现有行为）。
  4. **特异性口径说明**：参数型 customizing 继续用显式数值 `specificity_rank`（现有契约，不改）；`decision_variant` 使用轴特异性 `SPECIFICITY_ORDER`；二者是不同配置对象的既定语义，不得互相替换或在同一对象上混用两套排序。
- 与统一规则模型接线：
  - `context.*` 事实由 `rule_customization.context_fact_specs()` 生成；参数维度若需作为规则条件，只能通过 owner 登记的事实暴露（如 `context.item_group_id`），禁止在服务里散写 `context.xxx` 字符串或绕过事实目录。
  - `rule_simulate_service`：`control_parameter` 场景继续输出既有 `candidates/selected/explain/default` 统一信封；传入 `customization_context` 时经 `control_parameter_dims` 转成 dims（场景因子轴仍取 `rule_keys.DIMENSION_FIELDS`，不新增因子列表），输出中增加脱敏 context 快照与命中/回落原因，不改变既有字段含义，不写库、无副作用。`rule_explainer` 若该场景仍登记 `explain_supported=False`，保持显式 `unsupported(reason)`（M3 口径），不伪造 explain 结果，仅扩展 simulate/候选展示。
  - `rule_catalog_service`：以 `control_parameter_defs` 为参数定义源、`control_parameter_values` 为维度取值源；`decision_meta.customization` 统一携带 `axes`（变体作用域轴）与 `parameter_dims`（参数上下文维度，由 `rule_customization.PARAMETER_DIM_SPECS` 派生），前端只消费该聚合元数据，不自行拼接两组来源；字段标签/枚举沿用 schema/view 派生，不手写第二套。
  - `rule_model_audit`：检查参数定义/取值引用、同维度重复/歧义、停用值引用、跨租户/非法维度键；使用纯 `control_parameter_combo_key` 只读判决，不调用带副作用写路径；输出 M9d 专项报告，不自动改 active 数据。
  - **不新增** `param.*` 事实或第二套取值语义；业务单据读取参数仍通过 `ControlParameterResolver` 并在落库时快照，避免配置变化影响历史单据。
  - **bundle/package 边界**：`bundle v2` 不新增 customizing 顶层字段；参数定义/取值的导出导入继续复用既有 `control_parameter` target 与发布服务；若未来需要包化，必须通过 `rule_package_component`/`RULE_TARGETS` 登记，不在 §15.10 私增格式。

#### 15.10.5 API/UI 与验收

- UI：
  - 复用现有「控制参数」列表/详情/子表维护（`control_parameter_def` → `control_parameter_value`）；`xxcustomizing` 结构表现为两条定义 + 维度取值列表，不再开发独立宽表页面；
  - 规则中心控制参数场景试算页支持上下文维度输入（维度由 `decision_meta.customization` 与 `PARAMETER_DIM_SPECS` 派生）并展示候选/命中/默认回落；矩阵视图、Excel 批导归入 M10c 运营体验，不在 M9d 新建物理表。
- 验收测试：
  - 映射与解析：构造 `controlparam1`/`controlparam2` 两定义 + `(org_id=10, item_group_id=20)` 两取值 → `resolve_many` 返回按类型解释后的正确值；覆盖通配、`specificity_rank` 决胜、租户优先、回退 `default_value`、类型解析失败回落；
  - context 适配 parity：`control_parameter_dims(CustomizationContext(...))` 与直接传 dims 的解析/explain 结果一致；缺失维度行为一致；
  - 写入守卫全路径：BO CRUD / manage API / 发布 / bundle 导入 / 导入导出 对同参数同维度同 rank 全拒绝；NULL 归一化生效；类型/引用/跨租户校验通过；
  - 多租户隔离与 tenant 不可覆盖；无新宽表 schema 审计；SSOT 契约测试（`PARAMETER_DIM_SPECS` 维度集合 = `CONTROL_PARAMETER_DIM_FIELDS`，无第二判重/排序/维度列表）；
  - 回归：现有 `control_parameter` 相关测试、`rule_center_view` 契约、simulate/explain 全部通过。
- 任务拆解见 §15.8 的 `M9d-1`（适配与解释/试算接线）与 `M9d-2`（全写路径守卫收敛）。

#### 15.10.6 单一事实（SSOT）审视结论与已修正项（2026-12-18 复核）

按 §9.7/§14.0/§15.0 约束复核 §15.10 初稿及对现有代码，发现并修正：

| # | 审视发现 | 违反的 SSOT/元数据约束 | 已修正（写入本 spec） | 守卫测试/审计 |
|---|---|---|---|---|
| 1 | 初稿把 `normalize_control_dims`/`dimension_combo_key` 放到 `rule_customization`，但 `rule_keys` 已有 `CONTROL_PARAMETER_DIM_FIELDS`、`_natural`、`control_parameter_value_key` | 维度/NULL 归一双份、键格式不一致 | `rule_keys` 为维度/scope key/combo key 唯一 owner；`rule_customization` 仅保留 context→dims 适配；§15.0.1 矩阵同步 | `control_parameter_scope_key` 与 `control_parameter_value_key` 归一化单测；扫描禁止第二处 `COALESCE`/`_natural` 复制 |
| 2 | `PARAMETER_DIM_SPECS` 若再手写 dim 顺序，可与 `CONTROL_PARAMETER_DIM_FIELDS` 漂移 | 维度列表双 owner | §15.10.4 规定 dim 集合/顺序从 `rule_keys` 派生；`PARAMETER_DIM_SPECS` 只做 context attr 异名映射，契约测试断言相等 | adapter-owner 相等契约测试；改动任一维度负向测试失败 |
| 3 | 现有两份写守卫唯一性语义冲突：`sales_config_guard_service` 仅比同 `specificity_rank`，`rule_config_semantic_guard` 比同 scope 任意 rank | 同一语义双判重算法 | §15.10.3 定稿同租户同参数同 scope 仅允许一条 active：同 rank 报 `duplicate_priority`、不同 rank 报 `dimension_conflict`；sales guard 委托/映射到 semantic owner | 双守卫 parity 测试；同 dims 不同 rank 负向测试 |
| 4 | 错误码分散（`SEMANTIC_*` vs `SalesConfigGuardError.rule`） | 错误码多 owner | §15.10.3 机器码以 `rule_config_semantic_guard.SEMANTIC_*` 为 owner，sales guard 作为 legacy 适配器映射；新码须登记 §15.0.1 | 错误码 owner 扫描；legacy→semantic 映射测试 |
| 5 | 查询失败口径不一致（交互 fail-open vs 发布需 fail-closed） | 失败策略不一致 | §15.10.3 区分交互写路径 fail-open + WARNING 与发布/导入/包校验 fail-closed | 查询异常注入测试（CRUD 放行有告警 / publish 阻断） |
| 6 | UI 初稿写「`decision_meta.customization` 与 `PARAMETER_DIM_SPECS` 派生」两处拼接 | UI 元数据双来源 | §15.10.4 规定 `decision_meta.customization` 聚合输出 `axes` + `parameter_dims`（均由 owner 派生），前端只消费该元数据；`document_type→document_type_id` 仅 adapter 映射 | decision_meta/schema/owner 契约测试；前端硬编码枚举负向检查 |
| 7 | `bundle v2`/package 未声明 customizing 边界，可能被私增顶层字段 | 第二套传输格式 | §15.10.4 明确 bundle v2 不新增 customizing 顶层字段，继续复用既有 `control_parameter` target/发布服务；包化走 `rule_package_component`/`RULE_TARGETS` | bundle v2 字段集合相等测试；未知字段负向测试 |
| 8 | 初稿把参数维度事实举例为 `context.item_group_id`，但 §15.1.1 context facts 未包含 | 事实目录与文档漂移 | §15.10.4 明确如需作为事实必须走 `context_fact_specs()` 登记；M9d 默认不新增 `param.*`/context 事实，除非 owner 表更新并补契约测试 | fact catalog 闭合测试；context 事实白名单测试 |
| 9 | `rule_model_audit` 若调用带 fail-open 的写守卫会产生不确定结论 | 审计只读/确定性 | §15.10.4 规定审计仅用纯 `control_parameter_combo_key` 与只读查询，不调用写路径 | audit 只读测试（写路径未被触发） |

**复核结论**：§15.10 已按 SSOT 修正为「`rule_keys` 持有维度/key、`rule_customization` 只做 context 适配、`rule_config_semantic_guard` 持有语义码与唯一性规则、`control_parameter_service` 持有解析、`sales_config_guard_service` 仅 legacy 适配、`schema` 只描述物理列」；任何消费方不得复制维度列表/归一化/排序/错误码。

#### 15.10.7 实现方案细化（文件 · 函数 · 顺序 · 测试 · 兼容）

> 原则：M9d 不新增 schema/表、不改 `ControlParameterResolver` 既有匹配与排序语义；先补 owner 纯函数与适配，再收敛守卫与接线。与 §15.8 任务 `M9d-1`/`M9d-2` 对齐。

**文件与改动点**：

| 文件 | 改动 | 约束 / 备注 |
|---|---|---|
| `meta/core/rule_keys.py` | 新增 `control_parameter_scope_key(row)`（复用 `CONTROL_PARAMETER_DIM_FIELDS` + `_natural`）与 `control_parameter_combo_key(tenant_id, control_parameter_id, row)`（含 `specificity_rank` 默认 100）；保留并复用 `control_parameter_value_key` 作为发布审计键 | 纯函数、无 DB/session；本模块是唯一 owner |
| `meta/core/rule_customization.py` | 定义 `PARAMETER_DIM_SPECS`（context attr 映射，dim 顺序由 `rule_keys` 派生/校验）、`control_parameter_dims(context)`；不实现第二套匹配/排序 | 无业务依赖；异常用 `RULE_CUSTOMIZATION_CONTEXT_INVALID` |
| `meta/core/control_parameter_service.py` | 保持匹配/排序算法不变；`candidates`/`explain` 行可选附带 `scope_key`（由 `rule_keys` 计算）以便试算/审计一致；支持从 `customization_context` 经适配器得到 dims | 不写库；缓存/租户逻辑不改 |
| `meta/services/rule_config_semantic_guard.py` | 唯一性校验委托 `control_parameter_scope_key`/`combo_key` 纯函数（不再手写 `COALESCE` 判重口径）；保留 `SEMANTIC_*` 常量；提供 fail-closed 校验入口供发布/导入复用 | 语义码/唯一性规则 owner |
| `meta/services/sales_config_guard_service.py` | `validate_parameter_value_write` 的重复/类型/引用校验委托同一 canonical helper；保留 `SalesConfigGuardError` 字段与消息兼容，仅做 legacy 错误映射；`_count_value_dup` 如保留必须内部走同一 key（标注 deprecated 适配） | 避免破坏既有 BO 拦截器链与测试注入点 |
| `meta/services/rule_config_publish_service.py` | `control_parameter_value` draft→active 前调用 fail-closed 唯一性/引用校验；审计使用既有 `control_parameter_value_key`/`combo_key` | 不新增 target、不复制状态机 |
| `meta/services/rule_simulate_service.py` | `control_parameter` 模拟支持 `customization_context` → 经 `control_parameter_dims` 得 dims；输出脱敏 context 快照；因子轴仍取 `rule_keys.DIMENSION_FIELDS` | 不写库、无副作用 |
| `meta/services/rule_catalog_service.py` | `decision_meta.customization` 聚合 `axes`（§15.1 `AXIS_SPECS`）与 `parameter_dims`（§15.10 适配器）；字段标签/字典仍以 schema/view 为源 | UI 元数据单点派生 |
| `meta/tools/rule_model_audit.py` | 新增 M9d 只读检查：同 scope 多条 active、非法维度键、失效引用、`xxcustomizing*` 表存在、owner/维度/key 契约一致性；输出专项报告 | 只读、纯函数判决，不调用 fail-open 写守卫 |
| `meta/schemas/control_parameter_def.yaml` / `control_parameter_value.yaml` | 逻辑无变更；如需补索引/说明仅改 YAML 并走生成器与迁移；禁止新增宽表 | schema 门禁/生成物检查 |
| `docs/specs/spec-rule-model-evolution-2026-12-18.md` | 本 spec（§15.10） | 文档同步 |

**拆分实施顺序**：

1. **M9d-1a（owner 纯函数）**：`rule_keys` 增加 `scope_key`/`combo_key` + 单测（`None`/空串/`*` 归一、rank 默认、租户/参数组合）；扫描现有重复实现建立收敛清单。
2. **M9d-1b（context 适配）**：`rule_customization` 增加 `PARAMETER_DIM_SPECS`/`control_parameter_dims(context)`；契约测试断言与 `CONTROL_PARAMETER_DIM_FIELDS` 集合/顺序一致；`document_type→document_type_id` 映射单测。
3. **M9d-1c（读取/试算接线）**：`control_parameter_service`/`rule_simulate_service`/`rule_catalog_service`（`decision_meta.customization`）接入；确认 `explain_supported=False` 场景保持显式 `unsupported(reason)`；补 simulate/context 快照/回归测试。
4. **M9d-2a（守卫语义收口）**：`rule_config_semantic_guard` 作为唯一唯一性语义 owner；`sales_config_guard_service` 委托并保留 legacy 映射；补双守卫 parity、同 dims 不同 rank、fail-open/fail-closed 注入测试。
5. **M9d-2b（全写路径）**：BO CRUD / manage API / publish / bundle 导入 / Excel-CSV 导入统一调用；发布前 fail-closed；导入只写 draft；验证绕过路径不再产生重复 active。
6. **M9d-2c（审计/守卫/文档）**：`rule_model_audit` M9d 检查、SSOT 负向测试（改 owner/维度列表必须失败）、`metadata_consistency` 接入 `--strict`；无新表/无新错误码漂移确认。

**测试清单（最低要求）**：

- 纯函数：`control_parameter_scope_key` 对 `None`/`''`/`'*'` 输出一致；`control_parameter_combo_key` 含 tenant/param/rank；`control_parameter_value_key` 结果与旧发布审计键完全一致（不破坏已有审计）。
- 适配：`control_parameter_dims(CustomizationContext(...))` 与直接传 dims 的 `resolve_many`/`explain` 结果、缺失维度行为一致；`PARAMETER_DIM_SPECS` 与 `CONTROL_PARAMETER_DIM_FIELDS` 集合/顺序相等。
- 解析：两定义 `(org_id=10, item_group_id=20)` 两取值 → 类型化结果正确；通配/具体度/租户优先/默认回落/类型失败回落与既有行为一致。
- 唯一性守卫：同租户同参数同 scope 同 rank → `duplicate_priority`；同 scope 不同 rank → `dimension_conflict`；不同租户/不同参数/不同维度不冲突；BO CRUD、manage API、publish、bundle 导入、Excel 导入全部拒绝重复。
- 失败与租户：交互 CRUD 查询异常 fail-open + WARNING；publish/import 查询异常 fail-closed；租户 1 模板行只读 fallback、跨租户引用拒绝。
- 元数据/审计：`decision_meta.customization.axes`/`parameter_dims` 与 owner 相等；`rule_model_audit --strict` 无漂移；负向测试改 owner/维度/schema 必须失败；无 `xxcustomizing*` 表。
- 回归：`control_parameter` 相关既有测试、`rule_center_view` 契约、`rule_simulate_service`、发布/回滚/缓存失效测试全绿。

**兼容与存量数据**：

- 无 DB schema 变更、无数据迁移；`control_parameter` 现有表/值/历史审计键不变。
- 更严唯一性语义上线前：`rule_model_audit` 只读扫描同 scope 多条 active 的存量重复并输出报告（含租户/参数/scope/行 id）；不自动删除；发布/导入遇到重复阻断并提示按报告清理；提供 dry-run 列表 API/CLI（只读）。
- `SalesConfigGuardError` 的 `field_name`/`rule` 字段保持兼容；新增语义码映射测试防止前端/调用方回归。
- 回滚：M9d 仅新增纯函数/适配/校验与元数据字段，回滚实现不涉及数据回滚；回滚前确认新旧错误映射（旧客户端按 `rule` 字段仍可识别）。

**风险与控制**：

- 风险：改动守卫打破已有测试 monkeypatch `_count_value_dup`；控制：保留 legacy 方法作为委托 shim 并标注 deprecated，新增 parity 测试。
- 风险：更严的唯一性语义阻断存量正常发布；控制：先只读审计报告 + 明确发布阻断错误信息，提供清理指引，不自动删数据。
- 风险：`decision_meta.customization` 扩展导致前端旧字段变化；控制：只新增 `parameter_dims`，不改 `axes` 语义/结构，补契约测试与前端消费测试。
- 风险：新增 `parameter_dims` 与 §15.1 context 轴混淆；控制：在 `decision_meta`/文档中明确 `axes`（决策变体作用域）与 `parameter_dims`（参数解析维度）边界，前端分别渲染且不合并排序。

### 15.11 元数据模型驱动审视与实现方案（M9/M10/M9d，2026-12-18 复核）

> 依据 §9.7.3 / §14.0 / §14.4：**schema YAML** 是表、列、类型、索引、UI 标签的元数据真源；**Python owner** 是语义词表（target_type/layer/status/value_type 等）真源；**schema 生成器 + 迁移** 是 DDL 真源；`schema_metadata` → `RULE_TARGETS`/`decision_meta`/view/`rule_fact_catalog`/bundle/audit 为唯一派生链。

#### 15.11.1 审视发现与修正

| # | 审视发现 | 违反的元数据/SSOT 约束 | 修正（写入本 spec） | 守卫 / 验收 |
|---|---|---|---|---|
| 1 | `decision_variant` §15.1.2 手列字段与索引，但未声明 schema→`schema_metadata`→`RULE_TARGETS`/view/bundle 的派生路径；scope 列易与 `AXIS_SPECS` 双写 | schema 与 owner 字段双真源 | schema 为物理列/索引/标签真源；`AXIS_SPECS.scope_column` 必须存在于 `decision_variant.yaml` 字段集合（契约相等）；`RULE_TARGETS['decision_variant']` 由 `schema_metadata.business_value_fields('decision_variant', natural_key='code')` 派生；bundle v2 `variants` 元素集合直接引用该结果 | schema-owner 契约；`test_rule_targets_schema_contract`；bundle 字段相等测试 |
| 2 | `rule_custom_field` schema 与 `CustomFieldSpec`、bundle `required_custom_fields` 可能三处各写字段清单 | 字段元数据多源 | schema 字段 id 集合必须等于 `CustomFieldSpec` 声明字段（允许显式只读/派生排除清单并测试）；`required_custom_fields` 元素取合同子集；标签/类型读取 schema 元数据 | schema-CustomFieldSpec 相等/子集测试；bundle 漂移负向测试 |
| 3 | `rule_package*` 物理列、`PACKAGE_MANIFEST_FIELDS`、`PACKAGE_LAYERS`/`PACKAGE_STATUSES`、`PACKAGE_COMPONENT_TARGETS` 可能各写一份；`target` 枚举还可能与 `RULE_TARGETS` 漂移 | 字段/词表/目标集合多源 | schema 只定义物理列/索引/FK；`PACKAGE_MANIFEST_FIELDS` 必须 ⊆ `rule_package.yaml` 字段集合，bundle `package` 字段集合与其相等；layer/status/target 为 owner 动态枚举，schema 不写第二份 `enum_values`；`PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS.keys()` 契约 | schema-owner 子集/相等测试；target 集合测试；schema 无动态 enum_values 扫描 |
| 4 | owner 拥有的动态枚举（`target_type`/`status`/`layer`/`source_kind`）若写入 YAML `enum_values`，会与 Python 常量形成双真源 | 词表双源 | 规则模型新 schema 对这些字段只声明 `type/max_length/required/default`，**不写 `enum_values`**；选项/标签由 owner → `decision_meta` / view 元数据下发；仅 schema 自身拥有的静态 UI 字典（如既有 `control_parameter_def.yaml` 的 value_type/domain）保留 `enum_values` 并作为契约 baseline | schema/owner enum 扫描；前端硬编码枚举负向检查 |
| 5 | `M9d` 现有代码已存在类型语义多源：`control_parameter_service._convert`、`sales_config_guard_service._validate_typed_value` 各自硬编码 value_type（bool/int/decimal/ref/enum/string）与 `_TRUE_VALUES`/`_FALSE_VALUES`，而 `control_parameter_def.yaml` 另有 `value_type.enum_values` | 类型词表/布尔字面量三份 | 新增 M9d-3：以 `control_parameter_service` 导出 `CONTROL_PARAMETER_VALUE_TYPES` + 类型解析/校验单点（`parse_typed_value`/`validate_typed_value`），resolver/guard/simulate 复用；契约测试断言 `CONTROL_PARAMETER_VALUE_TYPES == schema enum_values`，布尔字面量唯一 owner；不新增 schema | value_type/布尔字面量 owner 契约；resolver-guard parity；扫描禁止第二份字面量 |
| 6 | `decision_meta.customization.parameter_dims` 初稿仅说由 `PARAMETER_DIM_SPECS` 派生，未规定标签/类型来源 | UI 元数据双源 | 维度 key/顺序来自 `rule_keys.CONTROL_PARAMETER_DIM_FIELDS`，上下文映射来自 `PARAMETER_DIM_SPECS`，标签/类型/nullable 来自 `control_parameter_value.yaml` 的字段元数据（经 `schema_metadata`）；前端只消费聚合后的 `parameter_dims` | `decision_meta`/schema/owner 契约测试；前端 fixture 与后端一致 |
| 7 | 服务/工具可能直接 `yaml.safe_load` schema 或手写字段标签/类型 | 元数据读取入口分散 | 统一经 `meta/core/schema_metadata.py`（扩展只读 helper）；新增/修改规则服务禁止直接读取 schema YAML；审计/目录/API 不得复制字段标签字典 | 静态扫描/审计 finding；新增 helper 单测 |
| 8 | 新 schema 的声明项（semantics/audit/deletion_policy/tenancy/indexes/relations/ui_view_config）与生成物/迁移验证未逐 schema 列清单 | 元数据驱动不完整 | §15.11.2 给出逐 schema 声明与派生消费者；§15.11.4 固化生成/迁移/门禁命令序列 | `declaration_gate`/`schema_lint`/`sync_schema --diff`/capability matrix/migration roundtrip |
| 9 | `rule_model_audit` 的 `metadata_consistency` 未覆盖新 schema 派生链 | 审计缺口 | 新增检查项：schema 字段 ↔ owner/`RULE_TARGETS`/`decision_meta`/view/bundle；`PARAMETER_DIM_SPECS` dims ↔ `CONTROL_PARAMETER_DIM_FIELDS`；`CustomFieldSpec`/`PACKAGE_MANIFEST_FIELDS` ↔ schema；负向改 owner/schema 必须失败 | `rule_model_audit --strict`；负向测试 |
| 10 | §15 任务表未把元数据门禁/helper 作为先行任务 | 任务缺口 | §15.8 新增 `M9-0a`/`M9-0b`/`M9d-3`；各 schema 任务验收统一挂 §15.11.4 门禁 | §11 验收勾选 |

#### 15.11.2 新 schema 元数据声明清单（schema 任务验收基线）

所有新 schema 必须显式声明：`tenancy: tenant`、`semantics.category: business_config`、`aspects: [audit_aspect]`、`audit` 块、`deletion_policy`（含 `id`；父表 restrict / 子表 cascade 按关系声明）、`ui_view_config`（`skip_auto_menu: true`、字段仅引用已声明字段；标签以 schema `name` 为源）、`indexes`（与发布语义一致，tenant 唯一索引由生成器自动补 `tenant_id` 前导列）、`relations`（仅可表达的真实 FK；多态引用 `target_key`/`base_key` 走发布期应用校验）。

| schema / 表 | owner 词表与字段契约 | schema 物理定义要点 | 派生消费者 | 挂接任务 |
|---|---|---|---|---|
| `decision_variant` / `decision_variants` | `rule_customization.AXIS_SPECS`（scope 列）、`VARIANT_TARGET_TYPES`、`SPECIFICITY_ORDER`、错误码 | 字段含 §15.1.2 全量；`target_type` 不写 enum_values；partial unique active code（同 `decision_table` 先例）；索引 `(target_type, base_key, status)` | `RULE_TARGETS['decision_variant']`、`rule_center_view`、`decision_meta.customization`、bundle v2 `variants`、audit | M9a-2（契约测试）、M9-0b 门禁 |
| `rule_custom_field` / `rule_custom_fields`（可选存储） | `rule_custom_fields.CustomFieldSpec`、`CUSTOM_FIELD_STATUSES`、错误码 | 字段与 CustomFieldSpec 契约相等（或显式排除清单）；状态不写 enum_values；`(object_id, field_id)` 唯一/索引按 schema 声明 | fact catalog provider、bundle `required_custom_fields`、发布引用校验、audit | M9b-0 / M9b-2 |
| `rule_package` / `rule_packages` | `rule_package.PACKAGE_LAYERS`/`PACKAGE_STATUSES`/`PACKAGE_MANIFEST_FIELDS`/`PACKAGE_CODE_PATTERN` | `(publisher, package_id, version)` 租户内唯一；layer/status 不写 enum_values；无 `manifest_json`；索引按状态/层查询 | package service、bundle v2 `package`、CLI、audit/health | M9c-1 |
| `rule_package_component` / `rule_package_components` | `PACKAGE_COMPONENT_TARGETS`（⊆ `RULE_TARGETS`） | FK `package_row_id` → `rule_packages.id`；`target` 不写 enum_values；`(package_row_id, target, target_key)` 索引/唯一按所有权语义；所有权唯一真源 | package activate/rollback、where-used、所有权校验 | M9c-1 |
| `rule_package_dependency` / `rule_package_dependencies` | 版本约束解析器/错误码 owner | FK `package_row_id`；`(package_row_id, depends_publisher, depends_package_id)` 唯一；无 JSON 依赖 | 依赖图/环检测、where-used、bundle package 校验 | M9c-1 |
| `control_parameter_def` / `control_parameter_values`（既有，M9d 不改表） | `rule_keys.CONTROL_PARAMETER_DIM_FIELDS`、`control_parameter_service` value_type codec（M9d-3） | 既有 schema 为列/枚举/标签真源；如补索引/说明只改 YAML 走生成器；禁止 `xxcustomizing*` 宽表 | resolver、simulate/explain、`decision_meta.customization.parameter_dims`、audit | M9d-1/2/3 |

#### 15.11.3 元数据派生链与读取入口（强制）

```text
meta/schemas/*.yaml（表/列/类型/索引/标签）
  → declaration_gate + schema_lint（声明/静态校验）
  → models registry + schema_generator（generated_schema.sql / generated_schema_pg.sql / 迁移）
  → meta/core/schema_metadata.py（唯一只读元数据 helper）
  → RULE_TARGETS / decision_meta / rule_center_view / rule_fact_catalog / bundle v2 / rule_model_audit
  → API / 前端（仅消费元数据，不手写字段/标签/枚举）
```

- `schema_metadata.py` 扩展只读 helper（M9-0a）：`schema_field_map(schema_name)`、`schema_field_labels(schema_name)`、`schema_enum_values(schema_name, field_id)`（仅静态枚举）；保留既有 `business_value_fields`/`schema_required_fields`/`schema_field_defaults`。新增/修改规则服务禁止直接 `yaml.safe_load` schema；`rule_catalog_service` 读取 `rule_center_view.yaml`（视图配置）不属于 schema 读取，不在此限。
- `decision_variant` 契约：`tuple(spec.scope_column for spec in AXIS_SPECS)` 必须为 `schema_field_names('decision_variant')` 的子集且与 schema 中 `scope_*` 字段集合相等；`resolution`/`decision_meta`/view 禁止手写轴列表。
- `rule_custom_field`/`rule_package*` 契约：字段集合关系（相等/子集）、owner 动态枚举不出现在 YAML `enum_values`、`PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS.keys()`；bundle v2 字段集合只由 `BUNDLE_SPECS` + `RULE_TARGETS`/`CustomFieldSpec`/`PACKAGE_MANIFEST_FIELDS` 派生。
- `decision_meta.customization.parameter_dims`：每项 `{dim, context_attr, label, data_type, nullable, max_length, sort}` 由 owner 映射（`PARAMETER_DIM_SPECS`/`CONTROL_PARAMETER_DIM_FIELDS`）+ `schema_metadata` 读取 `control_parameter_value` 字段元数据组合；`label` 来自 schema 字段 `name`；前端不再硬编码中文维度名/类型。

#### 15.11.4 实施步骤与门禁命令（每个新 schema / M9d 必跑）

1. **M9-0a**：扩展 `schema_metadata.py` + 单测；为 M9 新 schema 建立元数据契约测试模板（owner↔schema↔RULE_TARGETS↔decision_meta↔view↔bundle 五方一致性）。
2. **M9-0b**：固化元数据门禁执行（实现为测试/工具脚本并接入 CI 与 §15.8 `M9/M10 守卫`）：
   - `python -m meta.tools.declaration_gate`
   - `python -m meta.tools.schema_lint`
   - `python -m meta.tools.sync_schema --diff` / `--check --target snapshot`（必须无漂移；SQLite/PG 生成物一致）
   - `python -m meta.tools.drift_check --strict`
   - `python -m meta.tools.gen_capability_matrix --check --strict`
   - `python -m meta.tools.migration schema plan --target schema`（复用既有三轨平台，不新建迁移框架；见 §15.13）
   - `python -m meta.tools.migration_equivalence --check`
   - `python -m meta.tools.pg_readiness_report`
   - `python d:/filework/test.py --file <新增 schema 相关测试>`（含迁移 `migrate → 重复 migrate → verify → rollback` 与 `migrate_pg` PG 兼容检查）
   - `python -m meta.tools.rule_model_audit --strict`
3. **新 schema 落地顺序**：编写 YAML（按 §15.11.2）→ declaration_gate/schema_lint → 生成 `generated_schema.sql`/`generated_schema_pg.sql` → 新增最大编号迁移 → 迁移 roundtrip 测试 → 接入 `schema_metadata`/`RULE_TARGETS`/`decision_meta`/view/bundle → 契约/负向测试 → audit strict。禁止先手写 DDL 或改历史迁移。
4. **M9d-3 类型/标签收口**：抽取 `CONTROL_PARAMETER_VALUE_TYPES` 与 `parse_typed_value`/`validate_typed_value` 单一实现；resolver/guard/simulate 复用；布尔字面量单点；`value_type` 与 `control_parameter_def.yaml` 的 `enum_values` 契约相等；`decision_meta.customization.parameter_dims` 标签/类型改由 `schema_metadata` 提供；无 schema 变更。

#### 15.11.5 元数据负向测试与任务映射

- 任务：`M9-0a`（helper/契约模板）→ `M9-0b`（门禁/CI）；`M9a-2`、`M9b-0`、`M9c-1` 的验收必须包含 §15.11.2/§15.11.4；`M9d-3` 覆盖 value_type/标签元数据；`M9/M10 守卫` 扩展 `metadata_consistency` 覆盖上述全部契约。
- 负向测试（必须失败）：
  1. 从 schema YAML 删除 `decision_variant.scope_*` 任一列 → schema-owner 契约测试失败；
  2. 在服务/前端新增第二份轴/维度/标签清单 → 静态/审计扫描捕获；
  3. 在 owner 动态枚举字段写 `enum_values` → schema lint/契约测试捕获；
  4. 服务新增直接 `yaml.safe_load` schema → 审计/静态扫描捕获；
  5. 改 `CustomFieldSpec` 字段但不同步 schema/bundle → 契约测试失败；
  6. 改 `PACKAGE_MANIFEST_FIELDS`/`PACKAGE_COMPONENT_TARGETS` 但不同步 schema/`RULE_TARGETS` → 契约测试失败；
  7. 手工改 `generated_schema.sql` 或迁移与 YAML 不一致 → `sync_schema --diff`/migration roundtrip 失败；
  8. `control_parameter_def.yaml` value_type 枚举增删但 resolver/guard codec 未同步 → 契约测试失败。
- 风险与控制：schema 字段顺序变化影响派生字段顺序 → 以 schema 字段顺序为唯一顺序（SQL 显式列名，不依赖列序）；新 schema 修改导致 drift allowlist 扩张 → 禁止以 allowlist 掩盖新增漂移；前端元数据缓存 → 由 `decision_meta`/view 版本/发布缓存失效统一控制。

### 15.12 项目存量 Customizing 采纳清单与实现细化（2026-12-18 复核）

> 复核结论（2026-12-19 更新）：M9-0/M9a/M9d 已落码，M9b/M9c/M10 未实现（M9c 已按 ADR-0002 Deferred）；当前项目 customizing 能力 = `control_parameter_defs/values` 两表（已有解析器/reader/守卫/发布）+ 3 张专用配置表（`line_type_assignments`、`sourcing_mode_policies`、`sourcing_rule_assignments`）+ `inspections` 匹配结果快照（非配置表）。采纳顺序保持：**M9d 存量收敛已完成 → M9a 已落码 → M9b/M9c/M10 需求驱动/gated**；不批量迁移专用结构表。相邻对象登记见下表（`type_definitions`、`doc_flow_rule`/`doc_flow_edges`、枚举/主数据），不纳入 `rule_package`。

#### 15.12.1 采纳分类总表

| 现有资产 | 当前形态 / 关键路径 | 与 customizing 规则模型的关系 | 采纳结论 / 任务 |
|---|---|---|---|
| `control_parameter_defs` / `control_parameter_values` | schema 两表；解析器 `meta/core/control_parameter_service.py`；读取 `meta/core/parameter_reader.py`；四十余个服务经 canonical 路径读取；多域种子迁移以租户 1 为模板 | **§15.10 选项 A 的物理基座** | **M9d-1/2/3/4 已落码**；不新建 `xxcustomizings` 宽表 |
| 直查 `control_parameter_values` 的业务代码 | `quality_inspection_service`、`store_day_close_service`、`retail_return_service`、`retail_guards`、`invoice_pricing_adapter`、`receipt/line_mixin` | 同一基座存在多份匹配/排序/类型/租户语义 | **M9d-4 收敛**（§15.12.3）；`rule_catalog_service` 只读列举保留白名单 |
| `line_type_assignments` | schema `line_type_assignment.yaml`；`(document_type_id, item_group_id, specificity_rank) → line_type_id`；已接入 rule center `line_type` 场景 | 结构选择专用表（非参数开关） | **不迁移到 M9d**；保持 line_type 载体；`document_type_id`/`line_type_id` 引用 `type_definitions.id`，不新建平行类型表 |
| `type_definitions`（单据类型/行类型统一载体） | schema `type_definition.yaml`；`level=header/line` 区分单据/行类型，`scope_bo` 分域，业务键 `(scope_bo, level, code)`；`document_type`/`line_type` 只是只读切片视图；现无 `tenant_id`、在 `PLATFORM_TABLES` | 类型字典是业务配置，不是规则/决策载体；业务语义更合理为租户级，但属数据模型/租户隔离改造，不是包问题 | **不纳入 `rule_package` 组件目标**；租户级改造、迁移/种子包交付路径记入 **TODO L20 / 研究 §6.8**；若落地，`line_type_assignment`、`control_parameter`、`decision_variant` context/resolver/测试随同一迁移更新 |
| `doc_flow_rule` / `doc_flow_edges`（下游拉上游/转单规则） | `doc_flow_rule` 在平台库、无 `tenant_id`（规则全局）；`doc_flow_edges` 有 `tenant_id`；通用 `/api/v2/doc-flow/derive` 走规则引擎，同时大量业务专属 `create_from_*`/转换 service 硬编码映射并直接 `attach_edge` | 转单规则是租户级配置候选（对标 SAP copy control / client Customizing），当前通用规则+专属服务并存；`doc_type copy control` 当前无独立 schema（`billing_pricing_mode` 是现有相近控制参数） | **不纳入 M9c `rule_package`**；租户维度/收敛评估、未来 `doc_type copy control` 设计记入 **TODO L20 / 研究 §6.7、§6.9**；转单收敛按 CAP-10 分阶段，不顺手扩 M9c 范围 |
| 枚举 / 主数据（其他相邻对象） | 系统枚举 `enum_type`/`enum_value` 受 `category/mutability/is_system` 保护；主数据为商品/往来方/仓库/单位/币种等业务数据，已有导入/治理与 MDM 方向 | 参考数据种子/业务主数据，不是规则包对象；头部产品也不进 ALM 包 | **不纳入 `rule_package`**；按 ADR-0002 D5/研究 §6.1–§6.4 分层（应用元数据层、参考数据种子层、主数据种子/MDM 层），规则包只做依赖校验 |
| `sourcing_mode_policies` | schema `sourcing_mode_policy.yaml`；`(item_group_id, item_id, org_id) → mode`；同 key active 唯一 | 业务/结构决策，不是参数开关 | 保持专用；仅登记为未来 `decision_table` + M9a `decision_variant` 候选，不入首期 |
| `sourcing_rule_assignments` | schema `sourcing_rule_assignment.yaml`；`scope_type/scope_ref_id/dest_org_id/dest_location_id/specificity_rank`；`sourcing_service._select_assignments` 独立引擎 | 高专用寻源引擎，自有 `specificity_rank → seq → id` 排序 | 保持独立；不强行复用 M9a scope helper |
| `inspections` | schema `inspection.yaml`；存 `plan_priority/plan_specificity_rank/matched_reason/policy_value` 快照 | 质量方案匹配结果快照，不是配置表 | 不改表；`quality_inspection_service.no_plan_policy` 读取路径随 M9d-4 收敛 |
| `decision_table` / `decision_definition` | M4/M5 已实现 schema + compiler + runtime + publish | M9a `decision_variant` 的承载目标 | 保留；M9a 落地后按需新增变体，不重做基础模型 |
| `approval_policies` / `DocumentApprovalResolver` | `meta/services/document_approval_service.py`：排序 `priority DESC, effective_from DESC, id DESC`；已有 `condition_mode` | 排序/作用域口径与 M9a `matches_scope`/`specificity_key` 同构；但未接 `context.*` 事实 | **M9a-4 对齐**：共享作用域/排序 helper、审批条件接入已登记 context 事实 |
| 自定义字段 | 无用户自定义字段存储/服务；`custom_field` 命中仅为查询计算字段/权限维度链，`item_group_attributes` 是物料组属性模板 | M9b 属绿地 | **暂不实施**；需求驱动，先保留 owner/契约 |
| bundle v1 / 发布 / 租户 1 模板 | `rule_model_bundle.py`（v2 骨架已随 M9-0 落码）+ `rule_config_publish_service`；控制参数种子 `tenant_id=1` 事实承担 base 模板 | 无包/ALM 分层模型；`rule_package*` 仅 owner 骨架与 bundle v2 契约（M9-0），未建包表/服务 | **M9c Deferred（ADR-0002）**；触发门禁满足前不建 `rule_package*` schema/发布服务；多租户/伙伴分发需要时再按 §15.3 实施 |
| M10 扩展/字段策略 | 无自定义 fact/metric/action handler 与 field policy 需求 | M10 为 P2 gated | 暂不实施 |

#### 15.12.2 现有 `control_parameter` 调用格局（采纳基数）

- 规范路径已覆盖销售/零售/采购/生产/仓储/质量/资产/HR/费用/客服等域；典型调用包括 `parameter_reader.read_parameter`、`ControlParameterResolver.resolve_many`、`default_resolvers`、`rule_catalog_service`、`rule_simulate_service`；这些调用方是 M9d context 适配与 `decision_meta` 的**零迁移或低改造成本采纳方**。
- 种子数据大量通过版本迁移写入 `control_parameter_defs/values`（租户 1 模板），不存在 YAML 运行期来源；符合 §15.10「YAML 仅 schema/模板，运行期真源在 DB」。
- 但规范路径之外仍有 6 处直查 SQL（§15.12.3）与两套写守卫/三处类型解析；这是 M9d 落地前必须先收敛的存量风险。

#### 15.12.3 M9d 存量直读与语义冲突收敛清单（P0，对应 M9d-4）

| # | 文件 / 入口 | 当前实现与偏差 | 收敛方案 | 测试 / 风险 |
|---|---|---|---|---|
| 1 | [parameter_reader.py](file:///d:/filework/excel-to-diagram/meta/core/parameter_reader.py) L31-37 | 便捷参数硬编码 `('org_id','document_type_id','line_type_id','item_group_id')`，与 `rule_keys.CONTROL_PARAMETER_DIM_FIELDS` 重复 | 维度循环改为从 `rule_keys.CONTROL_PARAMETER_DIM_FIELDS` 派生；便捷 kwargs 映射仍保留 `org_id/document_type_id/line_type_id/item_group_id` 四名 | 单测断言维序/集合与 owner 相等；不改变调用签名 |
| 2 | `quality_inspection_service.no_plan_policy`（L253-279） | 直查 `control_parameter_values` + defs，仅 `org_id` 匹配、`ORDER BY org_id IS NULL, specificity_rank ASC`、后置白名单 `block/warn/skip` | 改走 `read_parameter`/resolver（仅 `org_id`）；保留白名单校验与默认 `block`；若服务仅持 `conn`，通过连接适配器/`parameter_reader` 支持 conn-only 上下文，禁止服务再写 SQL | 现有质量单测 + org 命中/默认/非法值回落；查询异常行为不变 |
| 3 | `store_day_close_service.cash_variance_threshold`（L440-461） | 直查 defs LEFT JOIN values，仅 org 维度、lower rank、默认 20；自写 float 转换 | 改走 `read_parameter(self.ds, code, DEFAULT_CASH_THRESHOLD, org_id=org_id, empty_as_default=False)` + float 转换/回落 | 现有 `test_store_day_close_service.py`；覆盖 org 覆盖/默认/非法值 |
| 4 | `retail_return_service._param_raw/_param_bool/_param_decimal`（L133-170） | 自写 SQL（`v.tenant_id = d.tenant_id`、仅 org、lower rank、默认回落）；`store_id` 直接当 org 维度；返回值是原始字符串再转 bool/decimal | 改走 `parameter_reader`/resolver，显式在调用处把 `store_id→org_id`（零售门店即组织），保留调用方类型转换与默认值；输出契约保持 `bool/Decimal` | 现有 `test_retail_return_service.py`；补 `store_id→org_id`、通配/rank、缺表回落、租户模板一致性 |
| 5 | `retail_guards._cash_variance_threshold` / `_param_bool`（L1094-1139） | `_scoped_load_one` 直查 LEFT JOIN，仅 org（传 `store_id`）、lower rank；默认 20/false | 改走 `read_parameter`（经 `GuardContext` 的 datasource/connection 适配）；保留默认值与 `as_bool` 语义 | 现有 `test_retail_return_guards.py`/`test_retail_day_close_guards.py`；guard 层 org/租户/缺表测试 |
| 6 | `receipt/line_mixin._unordered_enabled`（L374-396） | 直查 defs + 本组织 values 行，排序 **`ORDER BY id DESC LIMIT 1`**；不含 `org_id IS NULL` 行；默认 false | 改走 `read_parameter(code, org_id=org_id, default=False)`；统一 canonical「rank asc → id asc」与通配规则；明确这是排序语义变更，先跑种子/存量审计与现有收货测试 | 现有收货测试；同 org 多行不同 rank 的对照用例；若历史数据依赖旧 `id DESC` 需先做数据归一化报告（不自动改） |
| 7 | `invoice_pricing_adapter.resolve_billing_pricing_mode`（L82-148） | 自写评分：**`score = specificity_rank*10 + org(2) + document_type(1)`，rank 越大越优先**；与 canonical resolver「rank 越小越优先」**方向相反**；还含 `COPY_STRATEGIES` 值域白名单与自定义回落 | **禁止静默替换**：① 先只读审计所有 active `billing_pricing_mode` 行（org/type/rank/value）与种子迁移；② 在 spec/评审中确认 canonical 方向，生成旧→新语义映射与 fixture matrix；③ 迁移/调整种子数据后切到 resolver；④ 保留值域白名单校验在 adapter；⑤ 旧算法删除，不长期并行两套排序 | 现有 `test_invoice_pricing_adapter.py` 扩充新旧 parity 矩阵；切换门禁：审核报告通过后才改代码 |
| 8 | `rule_catalog_service` 的 control_parameter 只读列举 | 直查 defs/values 用于规则中心列表/健康度，不做匹配 | **允许保留**为只读 read model；标签/字段经 `schema_metadata`，匹配/试算仍走 resolver | 审计白名单仅此文件 + 解析器/发布服务/迁移种子 |
| 9 | 写入守卫与种子 | `sales_config_guard_service` / `rule_config_semantic_guard` 语义冲突；种子迁移直接 INSERT 绕过写守卫 | 见 §15.10.3：统一语义 owner/fail-open-fail-closed；种子视为基线，另做重复 scope 只读审计，不自动清理 | §15.10.6 守卫 parity 测试；种子重复审计报告 |

**收敛实施顺序（M9d-4 子步骤）**：

1. `M9d-4a`：`parameter_reader` 维度 owner 化；补 `conn-only` 适配 helper（让 `__init__(conn)` 服务不手写 SQL 也能走 resolver）；先改低风险读路径 #2/#3/#4/#5/#6，逐文件提交并跑对应既有测试。
2. `M9d-4b`：`invoice_pricing_adapter` 先生成只读语义审计/对照报告（含种子行），再在审核通过后切换；切换前其余 adapter 行为保持不变。
3. `M9d-4c`：审计守卫扩展：`rule_model_audit`/测试扫描生产代码中直接包含 `control_parameter_values` SQL 的新增点（白名单：`control_parameter_service.py`、`rule_config_semantic_guard.py`、`rule_catalog_service.py`、`rule_config_publish_service.py`、迁移/种子/测试夹具）；负向测试在 service 中插入直查 SQL 必须失败。
4. `M9d-4d`：回归对应测试集：`test_store_day_close_service.py`、`test_retail_return_service.py`、`test_retail_return_guards.py`、`test_retail_day_close_guards.py`、`test_invoice_pricing_adapter.py` 及质量/收货相关既有测试。

**共性风险与控制**：

- 直读 SQL 与 canonical resolver 在租户回退、`org_id IS NULL` 通配、`default_value` 回落、`empty_as_default` 上可能存在细微差异：改造前逐入口写 parity 测试，以 §15.10.4 解析语义为准，不以“旧行为”反推 canonical。
- `store_id`/`org_id` 在零售域混用：只允许在调用处显式转换并注明零售门店即组织；resolver/reader 不猜业务映射。
- 部分服务在精简测试夹具中缺参数表返回默认值：改造后必须保持缺表/查询异常时回退默认且不抛业务异常（`parameter_reader` 已包异常回退）。

#### 15.12.4 M9a 存量接入点（P1，按需启动）

- **可复用基座已就绪**：`decision_table`/`decision_definition`、编译/运行/发布/审计（M4/M5/M7）；M9a 只新增 `decision_variant` 与上下文解析，不重建决策模型。
- **审批策略对齐（M9a-4）**：`DocumentApprovalResolver`（`meta/services/document_approval_service.py`）的候选排序 `priority DESC, effective_from DESC, id DESC` 与 `rule_hit_policy.ORDER_BY` 同构；M9a-1 抽共享 `matches_scope`/`specificity_key` 后，`DocumentApprovalResolver` 必须委托同一 helper 并补 parity 测试（priority/effective_from/id、条件模式 all/any_group 不变）；审批条件评估接入 `rule_customization.context_fact_specs()` 登记的事实。
- **无存量组织变体表可迁移**：目前只有 `sourcing_mode_policies` 带 `(item_group_id, item_id, org_id)`，属专用决策表，不纳入 M9a 首批迁移；`decision_variant` 从新需求/决策表覆盖起步。
- **不迁移清单**：`line_type_assignments`、`sourcing_rule_assignments`、`sourcing_mode_policies`、`inspections` 保持各自专用模型；避免为了“统一”重写已验证引擎。

#### 15.12.5 M9b/M9c/M10 现状结论（需求驱动）

- **M9b 自定义字段**：项目当前无用户自定义字段存储/服务；`item_group_attributes` 是物料组属性模板，不等同 M9b；`custom_field` 命中仅在查询计算字段/权限维度链。结论：暂不立项；保留 `CustomFieldSpec`/`FACT_SOURCE_SPECS` owner 与 schema 契约模板，出现真实需求再实施。
- **M9c Rule Package/ALM**：已有 bundle v1/v2 契约（导出/校验/导入 draft、`BUNDLE_SPECS`/`rule_package.py` owner 骨架）与发布/回滚；无包/分层/依赖/伙伴分发需求。`tenant_id=1` 模板行事实承担 base 模板，未来可映射 `PACKAGE_LAYERS` 的 `base` 层概念。结论：**Deferred（ADR-0002，2026-12-19）**；触发门禁见研究 §5；相邻对象（枚举/主数据/`type_definitions`/`doc_flow_rule`/`doc_type copy control`）不纳入 `rule_package`，各自分层见 ADR-0002 D5 与 TODO L20。
- **M10**：无扩展注册/字段策略需求，维持 P2 gated。
- **后续状态（2026-12-19）**：M9b 自定义字段 metadata/facts 已落码（`rule_custom_field` v619、provider、bundle `required_custom_fields`）；M10a 受控扩展注册表已落码并接入 `rule_dispatcher`；M10c 运营服务/API/UI 已落码；M9c-0 补完与 M10b-0 纯契约已落码；M9c-1/2 与 M10b-1+ 保持门禁。

#### 15.12.6 验收与任务映射

- 任务：§15.8 新增 `M9d-4`（存量直读与语义收敛）与 `M9a-4`（审批策略对齐）；总体验收增加：§15.12.3 直读清单清零（白名单仅只读列举/解析器/发布/迁移种子）、`billing_pricing_mode` 语义切换有审计门禁、审批排序 parity 通过。
- 负向守卫：
  1. 在业务 service 新增 `control_parameter_values` 直查 SQL → 审计/扫描失败（白名单除外）；
  2. `parameter_reader` 再手写 4 维列表 → owner 契约测试失败；
  3. `billing_pricing_mode` 保留第二排序评分或未过审计门禁切换 → 审计失败；
  4. `DocumentApprovalResolver` 另写作用域/优先级排序 → parity/owner 测试失败；
  5. `line_type_assignments`/`sourcing_mode_policies` 被误建同名 `xxcustomizing` 宽表 → schema 审计失败。
- 完成定义：§15.12.3 表中所有直读项均有对应改造/只读报告与回归测试通过；`rule_model_audit --strict` 无新增漂移；不新增 customizing 宽表 schema。

### 15.13 迁移基础能力复用与实现细化（2026-12-18 复核）

> 复核结论：项目迁移基础**已具备**（甚至比 §15.11.4 初稿更完整），M9/M10 **不新建迁移框架**；只做「复用 + 前置修复」。新 schema 迁移按**当前最大号+1** 编号（基线最大 `v616`；M9a-2 已新增 `v618__decision_variant_table.py`），既有迁移文件一律不可修改（checksum 校验会拒绝）。

#### 15.13.1 现有迁移基础能力与复用方式

| 能力 | 现有 owner / 工具 | M9/M10 复用方式 |
|---|---|---|
| 元数据/DDL 生成与检查 | `meta/tools/declaration_gate.py`、`schema_lint.py`、`sync_schema.py`（`--generate` / `--diff` / `--check --target snapshot`）、`drift_check.py`、`gen_capability_matrix.py` | 每个新 schema 按 §15.11.4 过门禁并生成 SQLite/PG 基线快照 |
| 迁移运行器 | `meta/core/migration_runner.py`：checksum、`migration_lock` 心跳锁、备份、`prerequisites`、`verify`、`rollback`、超时、`superseded.txt`；基线最大版本 `v616`，M9a-2 已新增 `v618` → 后续取当前最大号+1 | M9a/M9b/M9c schema/data 迁移统一复用；`rollback` 仅最近一版；已执行迁移改文件会 checksum mismatch |
| 统一迁移平台（三轨） | `meta/tools/migration.py` + `meta/core/migration/{kernel,registry,schema_adapter,config_adapter,data_adapter,profile,artifacts}.py`：`plan/compare/simulate/apply/verify/rollback`、plan_hash、tenant_scope、task_runs 审计、ArtifactStore | schema 轨用于新 schema 计划/应用/验证；data 轨用于 M9d/M9b/M10c 批量导入/种子；M9c 复用前先做边界 ADR（M9c-0） |
| └ Schema 轨 | `schema_adapter.py`：复用 `sync_schema.build_expected_schema`/`load_db_schema`/`compare_schema`；apply 走 `MigrationRunner.run_pending_migrations`；verify 漂移为 0；rollback 仅最近一版 | 不新增 DDL 执行器；不绕过 `schema_migrations` 唯一事实 |
| └ Config 轨 | `config_adapter.py`：`.bip` 包 manifest、`app_installer`、`app_deployments`、`ArtifactStore`、依赖校验 | M9c Rule Package/ALM 必须先定稿与 Config 轨关系（M9c-0），禁止双包/双发布/双回滚 |
| └ Data 轨 | `data_adapter.py`：`ImportStagingService`、`ImportExportService`（create/upsert/update_only/delete）、`profile` 列映射/rename、回滚工件 | M9d 批量修正/导入、M9b 自定义字段数据接入等 BO 业务数据走 data 轨；M10c 决策表配置草稿 CSV 走 owner `save_draft`（§15.6 边界说明），不新写导入器 |
| 升级等价门禁 | `meta/tools/migration_equivalence.py --check`（fresh vs upgrade：schema/seed/config/migrations；基线 `meta/core/_migration_baseline/`） | 每个 schema/配置/种子迁移 PR 必跑 `--check`；基线 `--write-baseline` 按发布窗口统一更新，不在普通 PR 随意刷新 |
| 声明/状态机迁移 | `meta/tools/migration_registry.py`（transitions 指纹、`declaration_version`） | 涉及状态机声明变更的规则对象复用；不额外造注册表 |
| 种子辅助 | `meta/migrations/_seed_helper.py`、`meta/core/seed_declaration.py`、`seed_generator.py` | 控制参数/决策表等种子幂等写入复用 helper；新 seed 需过守卫或只读审计 |
| PG 支持 | `PG_LEGACY_MAX_VERSION=585`、`meta/core/migration_runner.py::_pg_compat_hits`（>585 的 `.py` 必须含 `def migrate_pg(data_source)`）、`meta/migrations/_pg_migration_shim.py::PgMigrationConn`、`meta/tools/pg_readiness_report.py` | 新迁移必须提供 `migrate_pg`；先修复 v603–v608 的 PG 覆盖口径（§15.13.2 #1） |

#### 15.13.2 差距、风险与前置修复（M9-0c / M9c-0）

| # | 发现 | 证据 | 影响 | 处理（任务/约束） |
|---|---|---|---|---|
| 1 | `v603`–`v608` 缺失 `migrate_pg(data_source)` | `v603__finance_expense_control_metadata`、`v604__finance_expense_p1_metadata`、`v605__decision_table_tables`、`v606__decision_definition_tables`、`v607__decision_previous_ids`、`v608__approval_condition_mode`、`v608__finance_expense_seed_sync` 均无 `migrate_pg`；runner 对 >585 `.py` 要求 `def migrate_pg` | PG 模式下这些迁移会被判 PG 不兼容，无法进入待执行队列 | **禁止直接改旧迁移文件**（会触发 checksum mismatch 破坏已执行库）。M9-0c 须定稿并实现 PG 口径：① 纯结构迁移且表已进 `generated_schema_pg.sql` 基线 → 登记为 `baseline_covered`（显式 allowlist/分类，`pg_readiness_report` 校验）；② 含回填/种子的迁移通过新增后续迁移（v617+，带 `migrate_pg`）补齐 PG 数据；③ 新迁移一律提供 `migrate_pg` |
| 2 | 版本号重复 `v608` 两个文件 | `v608__approval_condition_mode.py` 与 `v608__finance_expense_seed_sync.py` | 版本排序/迁移定位/回滚歧义 | 不改已应用文件名（`schema_migrations.migration_name` 已记录）；登记为存量基线并由新门禁拒绝新增重复版本；新迁移版本号唯一且取当前最大号+1（基线 `v616`，M9a-2 已用 `v618`） |
| 3 | 版本化迁移仍需手写 | `sync_schema --generate` 只生成结构快照，不生成 `meta/migrations/v*.py` | 新 schema 若无迁移脚本，升级路径缺失 | M9-0c 固化模板与 roundtrip 测试；每个 M9 schema 任务必须交付 `migrate/verify/rollback/prerequisites/requires_tables/migrate_pg` |
| 4 | PG 新表的升级路径需明确 | 现有 `v614` 的 `migrate_pg` 假定 PG 基线已含目标表，仅执行回填/种子 | 已有 PG 库升级到新 schema 时表可能不存在 | M9-0c 定稿：新表/新列在 `migrate_pg` 中幂等 DDL 或明确「刷新 PG 基线 + delta」流程；用 `pg_readiness_report` 与 PG 兼容检查验证 |
| 5 | 种子直接 INSERT 绕过守卫 | 控制参数多域种子迁移直接写 `control_parameter_*`；`sales_config_guard_service` 仅拦截 bo_api | 基线数据可含重复 scope/非法类型 | 新种子/批量修正走 `_seed_helper` + guard-aware 预检或 `meta.tools.migration data` 轨；存量只读审计报告（§15.12.3 #9），不自动删数据 |
| 6 | M9c Rule Package 与既有 Config 轨重叠 | `config_adapter` 已有 `.bip`、`app_deployments`、`app_installer`、`ArtifactStore`、依赖校验 | 双包/双发布/双回滚/双审计风险 | 新增 `M9c-0` ADR：优先复用 `app_deployments`/`ArtifactStore`/plan_hash；若保留独立 `rule_package*`，必须证明复用同一工件/回滚/审计抽象且契约测试覆盖；未过 ADR 不写 M9c-1 |
| 7 | 迁移等价基线更新流程未写 | `migration_equivalence --write-baseline` 可重写 `meta/core/_migration_baseline/` | 普通 PR 刷新基线会掩盖升级差异 | 基线快照只在发布窗口由负责人统一刷新；allowlist 需 owner + 到期日且只减不增 |
| 8 | 元数据契约待补（**已解决**） | `schema_metadata` helper、M9 schema owner 契约已随 M9-0a/M9-0b 落码；新增 schema 仍须按 §15.11 执行契约/门禁 | 防止后续增量重新引入生成物与 owner 漂移 | 按 §15.11 执行；M9-0c 不替代 M9-0a/0b |

#### 15.13.3 实现方案：Schema 迁移模板与逐 schema 流程

**迁移文件契约（M9a/M9b/M9c schema 迁移统一模板）**：

```python
# meta/migrations/vNNN__<slug>.py  # NNN = 当时当前最大号+1；模板历史示例见 v617/v618
def requires_tables() -> list: ...          # 前置表存在校验
def prerequisites() -> list: ...            # 前置迁移名（如 v605__decision_table_tables）
def migrate(db_path, skip_backup: bool = False) -> bool:
    """SQLite 幂等迁移：仅检测/ADD COLUMN/CREATE INDEX IF NOT EXISTS/重建表；禁止破坏性操作。"""
    ...
def verify(db_path) -> bool: ...            # 目标表/列/索引齐全返回 True（或 {'ok': bool, ...}）
def rollback(db_path) -> bool: ...          # SQLite 可逆；旧 SQLite 无 DROP COLUMN 时按重建表回退
def migrate_pg(data_source) -> bool:
    """PG 迁移：通过 PgMigrationConn 幂等执行 DDL/回填/种子；失败返回 False 触发事务回滚。"""
    ...
```

**逐 schema 执行顺序（M9a-2 / M9b-0 / M9c-1 共用）**：

1. 写/更新 schema YAML → `declaration_gate`、`schema_lint`；
2. `sync_schema --generate --source sqlite` / `--source postgresql` 产出两份基线快照 → `sync_schema --diff` / `--check --target snapshot` / `drift_check --strict` 无漂移；
3. `gen_capability_matrix --check --strict`；
4. 新增最大编号迁移 `vNNN__...`（当前最大号+1；M9a-2 已用 `v618`），包含上述模板全部函数；若为纯结构且 PG 基线已覆盖，`migrate_pg` 至少注册为幂等 no-op/ensure 并注明基线覆盖口径（M9-0c 定稿）；
5. 迁移测试（新建 `meta/tests/service/migration/test_<slug>_migration.py` 或复用既有迁移契约测试文件）：fresh 应用 → 重复应用幂等 → `verify` → `rollback` → 回滚后可重应用；断言 `check_pg_compatibility` 无 hits、`migrate_pg` 可调用；
6. `python -m meta.tools.migration schema plan --target schema`（plan_hash）→ 在测试库 apply/verify（不直接对开发库执行破坏性操作）；
7. `python -m meta.tools.migration_equivalence --check` 与 `python -m meta.tools.pg_readiness_report`；
8. `python d:/filework/test.py --file <schema 迁移测试>` 与 `python -m meta.tools.rule_model_audit --strict`。

**Config/Data 迁移复用（M9d/M9b/M10c）**：

- 批量修正/导入配置：`python -m meta.tools.migration data plan --target <object>` → apply/verify/rollback；列映射/旧键重命名走 `profile`；回滚工件走 `ArtifactStore`，不另写导入器。
- 控制参数新种子：使用 `_seed_helper` 的幂等写法；涉及 active 维度组合/类型/引用时，先过 `rule_config_semantic_guard` 同一语义（`M9d-2`），或由 `data` 轨 apply 前统一校验；种子重复 scope 只读审计作为迁移 PR 证据。
- 不在普通 schema PR 中执行 `migration_equivalence --write-baseline`；PG 基线刷新归发布窗口。

#### 15.13.4 任务与负向守卫

- 任务：`M9-0c`（迁移前置修复与复用模板，先于/并行 M9a/M9b/M9c schema 任务）、`M9c-0`（Rule Package 与 Config 轨边界 ADR，先于 M9c-1）；§15.8 中 M9a-2/M9b-0/M9c-1 验收均须包含 §15.13.3 的迁移契约与 roundtrip 证明。
- 负向测试（必须失败）：
  1. 新增两个同版本号迁移文件（如 `v617__a.py` / `v617__b.py`）→ 版本唯一性门禁失败；
  2. 修改已应用迁移文件内容或文件名 → `MigrationRunner` checksum 校验/迁移审计失败；
  3. >585 新迁移缺少 `migrate_pg(data_source)` → PG 兼容检查失败；
  4. `migrate_pg` 抛错/返回 False → PG 迁移事务回滚、不写 applied；
  5. 新 schema 只改 YAML/生成器快照但未提交迁移脚本 → roundtrip/迁移契约测试失败；
  6. `sync_schema --generate` 产物与提交的 `generated_schema*.sql` 不一致 → `--check --target snapshot` 失败；
  7. `migration_equivalence --check` 因 seed/config/schema 差异失败 → 除非基线发布窗口或合法 allowlist（owner+到期日）否则阻断；
  8. 种子直接绕过守卫产生重复 scope 且未提供只读审计证据/审批 → M9d-2 守卫/审计门禁失败；
  9. M9c 未经 `M9c-0` ADR 新建第二套包/回滚表或绕过 `app_deployments`/`ArtifactStore` 审计 → 契约测试失败。
- 风险控制：**旧迁移不可变**（修复合入前先确认 PG 口径，不编辑已执行文件）；`rollback` 只允许最近一版且可能丢失数据，需文档/审批；PG 测试环境不足时至少覆盖 `check_pg_compatibility` + `PgMigrationConn` 单测 + `pg_readiness_report`，并在 CI 清单标注 PG 待验证项；所有新迁移必须可重复执行且不改已有数据语义。

### 15.14 元数据模型驱动复审与细化实现/任务（2026-12-19）

> **落码状态（2026-12-19）**：F1/F2/F3 对应 `M9a-3b`、`M9-0d`、`M9a-3c` **已实现并通过相关单测与 `rule_model_audit --strict`**；后续 `M9b`、`M10a`、`M10c`、`M9c-0 补完`、`M10b-0 契约` 已落码；`M9c-1/2` 仍 Deferred、`M10b-1+` 仍 gated。
>
> 复审范围：已落码的 M9-0/0a/0b/0c、M9a、M9b、M9d、M10a/M10c；M9c-1/2 与 M10b-1+ 只列契约与门禁任务。
> 复审口径：沿用 §9.7/§14.0/§15.0.1/§15.11 的派生链：
> `meta/schemas/*.yaml`（结构/标签/静态枚举）→ `schema_metadata`（唯一只读入口）→ owner 词表/算法 → `RULE_TARGETS`/`decision_meta`/`view`/`bundle`/`audit` → 前端只消费 metadata，禁止第二份字段/轴/维度/标签清单。

#### 15.14.1 总体结论

- **后端派生链总体符合**：`rule_customization` 的 `AXIS_SPECS`/`PARAMETER_DIM_SPECS`/`context_fact_specs`、`rule_keys.CONTROL_PARAMETER_DIM_FIELDS`、`control_parameter_service` 的 value_type/布尔字面量 owner、`rule_targets`/bundle 的 schema 派生、`decision_variant` 无动态 `enum_values` 均有契约测试；生产服务读取 schema 仅经 `schema_metadata`（唯一例外是 `rule_catalog_service` 读取 `rule_center_view.yaml` 视图配置，§15.11.3 允许）。
- **仍存在 3 类缺口**：① 前端变体编辑仍硬编码 3 个 scope 字段和 payload；② `decision_meta` 仅下发变体/参数维度元数据，entry/dependency 标签与变体候选列仍由前端硬编码；③ 上述前端硬编码、`decision_meta` 与 `PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS` 尚未进入 `rule_model_audit --strict`。
- 结论：不新增 schema/迁移；先以 `M9a-3b`、`M9-0d`、`M9a-3c` 收口当前已落码增量的元数据驱动缺口；M9b/M9c/M10 按既有任务表与 §15.11/§15.13 门禁执行。

#### 15.14.2 审视发现（带证据）

| # | 发现 | 违反约束 | 证据 | 处理任务 |
|---|---|---|---|---|
| F1 | `DecisionConfigEditor.vue` 模板虽循环 `meta.customization.axes` 渲染输入，但 `form` 仅初始化 `scope_org_id`/`scope_document_type`/`scope_role_code`；`decisionConfig.js::buildDecisionVariantPayload` 同样硬编码这三个 scope 字段 | 前端第二份轴/scope 清单；`AXIS_SPECS` 增删轴时界面能渲染但 state/payload 丢失新轴 | [DecisionConfigEditor.vue](file:///d:/filework/excel-to-diagram/src/views/RuleCenter/DecisionConfigEditor.vue#L239-L261)、[decisionConfig.js](file:///d:/filework/excel-to-diagram/src/views/RuleCenter/decisionConfig.js#L67-L89) | `M9a-3b` |
| F2 | `DecisionConfigEditor.vue` 的 `condition_json`/`output_json` 列标题硬编码；`RuleCenterPage.vue` 变体候选表列 `['code','variant_key','priority','eligible','winner','reason']` 硬编码（标签虽取 `customization.fields`，列清单本身是第二份） | UI 字段/列标签双真源 | [DecisionConfigEditor.vue](file:///d:/filework/excel-to-diagram/src/views/RuleCenter/DecisionConfigEditor.vue#L135-L152)、[RuleCenterPage.vue](file:///d:/filework/excel-to-diagram/src/views/RuleCenterPage.vue#L738-L740) | `M9a-3c` |
| F3 | `rule_model_audit.py::_audit_m9_owner_contracts` 已覆盖 BUNDLE_SPECS/CustomField/AXIS_SPECS/包 owner/value_type/参数维度/schema 动态枚举，但缺少：`PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS.keys()`；`rule_custom_field`/`rule_package*` schema 落地后的字段集合契约；`decision_meta.customization`（axes/fields/parameter_dims 标签/类型/顺序）↔ owner+schema 契约；对前端生产代码硬编码 scope/轴/维度清单的静态扫描 | 审计门禁缺口；仅靠单测，CI 只跑 audit 时漂移可能漏检 | [rule_model_audit.py](file:///d:/filework/excel-to-diagram/meta/tools/rule_model_audit.py#L554-L754)、[rule_catalog_service.py](file:///d:/filework/excel-to-diagram/meta/services/rule_catalog_service.py#L1114-L1161) | `M9-0d` |
| F4 | M9b/M9c 尚未建 schema，现有 audit 对 `rule_custom_field`/`rule_package*` 的 schema 字段集合/动态 enum 检查只在文件存在时执行；未落 schema 前不会报错属预期，但任务表需明确“schema 落地即挂契约测试+audit”，不得先建表后补 | 元数据声明先行；防止 M9b/M9c 绕开 §15.11.2/§15.11.4 门禁 | §15.11.2；`rule_model_audit.py` 第 655-671 行 `FileNotFoundError: continue` | M9b-0/M9c-1 验收细化 |
| F5 | 合规通过项：`schema_metadata` 为 schema 唯一读取入口；M9a `AXIS_SPECS` 与 `decision_variant` scope 列/类型/长度一致；M9d `PARAMETER_DIM_SPECS` 维度/顺序与 `CONTROL_PARAMETER_DIM_FIELDS` 一致、value_type/布尔字面量单点；`decision_variant` 无动态 enum_values；M9-0a/0b 已落码 | — | `test_rule_metadata_single_source.py`、`test_rule_metadata_m9_audit.py`、`test_rule_center_view_contract.py`、`test_rule_m9d_control_parameter_convergence.py` | 无需改动，作为回归基线 |

#### 15.14.3 细化实现方案

**A. `M9a-3b` 前端变体轴元数据闭环**

1. `DecisionConfigEditor.vue`：
   - 不再在 `form` 里声明三个固定 scope 字段；以 `customizationAxes`（`props.meta?.customization?.axes || []`）为唯一来源，动态建立 `scopeValues[axis.scope_column]`（`reactive({})`）并初始化为 `detail[axis.scope_column] ?? rowFactors[axis.scope_column] ?? ''`；
   - 模板 `v-model="scopeValues[axis.scope_column]"`，不再依赖 `form[axis.scope_column]` 的静态键；
   - 提交时传 `customizationAxes.value` 给 payload builder。
2. `decisionConfig.js`：
   - `buildDecisionVariantPayload(row, form, axes)` 接收 `axes`（默认 `[]` 或由调用方必传；无 axes 时不得回退硬编码 scope 名），对每个 `axis.scope_column` 写入 `form.scopeValues?.[col] ?? form[col] ?? ''`；priority/effective 等非轴字段保持不变；
   - 删除 `scope_org_id`/`scope_document_type`/`scope_role_code` 字面量。
3. 测试：
   - 更新 `src/views/RuleCenter/__tests__/decisionConfig.spec.js`：现有三轴用例改为传 metadata axes；新增“假想第四轴 `scope_region`”用例，验证 payload 自动带出；验证空值规范不变；
   - 新增静态契约测试：扫描 `src/views/RuleCenter/DecisionConfigEditor.vue` 与 `decisionConfig.js` 生产源码不得出现 `scope_org_id`/`scope_document_type`/`scope_role_code` 字面量（仅允许测试夹具出现），并验证 `customizationAxes` 来自 `decision_meta.customization.axes`。

**B. `M9-0d` 审计契约补强**

1. 从 `rule_catalog_service` 抽取纯函数（例如 `build_customization_decision_meta()`，放 `rule_customization` 或 `rule_catalog_service` 模块级，无 DB 依赖），供 `get_view_config` 与 audit 共用，避免 audit 重跑整个服务或复制字段标签逻辑；
2. `rule_model_audit.py::_audit_m9_owner_contracts` 增加：
   - `PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS.keys()`（当前即可执行；违例 finding `PACKAGE_TARGET_DIVERGE`）；
   - schema 存在时：`PACKAGE_MANIFEST_FIELDS ⊆ rule_package` 字段集合、`PACKAGE_COMPONENT_TARGETS` 与组件 target 词表一致、`CustomFieldSpec.CUSTOM_FIELD_FIELDS` 与 `rule_custom_field` 字段集合相等/显式排除；动态枚举字段不得有 `enum_values`；
   - `decision_meta.customization` 契约：`axes` 集合/顺序/scope_column/label 来自 `AXIS_SPECS` + `schema_field_labels('decision_variant')`；`fields` 等于 schema 标签；`parameter_dims` 顺序等于 `CONTROL_PARAMETER_DIM_FIELDS`，label/type/nullable/max_length 等于 `schema_field_meta('control_parameter_value', dim)`，`context_attr` 等于 `PARAMETER_DIM_SPECS`；违例 finding `DECISION_META_DIVERGE`；
   - 前端生产源码扫描：`src/views/RuleCenter/**` 与 `RuleCenterPage.vue` 中不得出现第二份 `scope_*` 硬编码/轴/维度列表（白名单仅限测试文件）；违例 finding `FRONTEND_METADATA_HARDCODE`；finding 码常量集中定义在 `rule_model_audit.py` 并在测试登记；
3. 负向测试：`meta/tests/service/rule/test_rule_metadata_m9_audit.py` 增加 monkeypatch 用例：改 `AXIS_SPECS` 顺序/scope_column、改 schema label/type、改 `PARAMETER_DIM_SPECS`、改 `PACKAGE_COMPONENT_TARGETS` 含未知 target、前端生产文件插入 `scope_org_id` 字面量——均必须产生对应 error finding；正常代码 `rule_model_audit --strict` 无新增 finding。

**C. `M9a-3c` `decision_meta` 补全（entry/dependency 标签与候选列）**

1. `rule_catalog_service.get_view_config` 的 `decision_meta.customization` 增加：
   - `entry_fields`：`schema_field_labels('decision_table_entry')`；
   - `dependency_fields`：`schema_field_labels('decision_dependency')`；
   - `candidate_fields`：`list(rule_customization.VARIANT_CANDIDATE_FIELDS)`（新 owner 常量，替代前端硬编码 `['code','variant_key','priority','eligible','winner','reason']`）；
2. `DecisionConfigEditor.vue` 的 `condition_json`/`output_json` 列标题改为 `meta.customization.entry_fields?.condition_json` / `.output_json`（缺省回退列名）；`RuleCenterPage.vue` 候选列由 `meta.customization.candidate_fields` 派生，标签仍取 `meta.customization.fields` 或 fallback key；
3. 契约测试：`test_rule_center_view_contract.py` 断言 `entry_fields`/`dependency_fields` 等于 `schema_field_labels` 结果、`candidate_fields` 等于 owner 常量；前端 `decisionConfig.spec.js` 验证 label 来自 meta、改 schema label 时 UI 标签跟随（模拟 meta 入参）。

**D. M9b/M9c 元数据门禁细化（未触发/未立项）**

- `M9b-0`：新增 `rule_custom_field` schema 时，字段集合必须等于 `CustomFieldSpec` 字段（排除清单显式且测试）；`status` 等 owner 动态枚举不得写 `enum_values`；`required_custom_fields` 仅从规则引用自动派生；fact provider 来源必须在 `FACT_SOURCE_SPECS` 注册；验收挂 §15.11.4 全套命令。
- `M9c-1`（Deferred，触发后）：`rule_package*` 三个 schema 严格按 §15.11.2 声明；无 `manifest_json`；layer/status/target 不写 `enum_values`；`PACKAGE_MANIFEST_FIELDS ⊆ rule_package.yaml`；bundle `package`/`requires` 字段由 owner 派生；`PACKAGE_COMPONENT_TARGETS ⊆ RULE_TARGETS` 且**不得**加入枚举/主数据/`type_definitions`/`doc_flow_rule`/`doc_type copy control`；验收挂 §15.11.4/§15.13.3 与 ADR-0002。
- `M10c`：Excel/CSV 列、决策表测试场景输入/输出字段由 schema + `decision_meta` 派生，不得在前端/导入器手写第二份列清单（沿用 §15.6 第 2 条）。

#### 15.14.4 任务、依赖与验收（新增/细化）

| 任务 ID | 内容 | 依赖 | 关键文件 | 验收 |
|---|---|---|---|---|
| M9-0d（P1） | 抽取 `decision_meta.customization` 纯构造 helper；`rule_model_audit` 增加包 target/schema、`decision_meta`、前端硬编码三组契约检查与 finding 码；负向测试 | M9-0b、M9a-3、M9d-3 | `meta/tools/rule_model_audit.py`、`meta/services/rule_catalog_service.py`、`meta/core/rule_customization.py`、`meta/tests/service/rule/test_rule_metadata_m9_audit.py` | `python -m meta.tools.rule_model_audit --strict` 通过；篡改 owner/schema/前端硬编码的负向用例全部失败；`test_rule_metadata_m9_audit.py` 绿 |
| M9a-3b（P1） | 前端变体 scope 字段按 `meta.customization.axes` 动态化；payload builder 接收 axes；更新/新增前端单测与静态扫描 | M9a-3 | `src/views/RuleCenter/DecisionConfigEditor.vue`、`src/views/RuleCenter/decisionConfig.js`、`src/views/RuleCenter/__tests__/decisionConfig.spec.js` | 动态新增一个假想轴的用例通过；生产前端无 `scope_org_id`/`scope_document_type`/`scope_role_code` 硬编码；`decisionConfig.spec.js` 通过 |
| M9a-3c（P2） | `decision_meta` 增加 `entry_fields`/`dependency_fields`/`candidate_fields`；前端替换硬编码标签/列清单 | M9a-3b | `meta/services/rule_catalog_service.py`、`meta/core/rule_customization.py`、`src/views/RuleCenter/DecisionConfigEditor.vue`、`src/views/RuleCenterPage.vue`、`meta/tests/service/rule/test_rule_center_view_contract.py` | 契约测试断言 metadata 与 schema/owner 一致；前端按 meta 渲染；无第二份标签/列清单 |
| M9b-0 / M9c-1（既有） | 按 §15.14.3 D 细化验收：schema 字段集合/动态枚举/无自由 JSON/包 target 边界；未触发不实施 | 既有依赖 | 既有任务表 | §15.11.4/§15.13.3 门禁 + audit strict |

**实施顺序建议**：`M9a-3b`（UI 立即修，低风险）→ `M9-0d`（抽 helper + 守卫收口，防回归）→ `M9a-3c`（metadata 补全与 UI 去硬编码）→ 触发 M9b/M9c 时按 D 项门禁执行。

**验证命令**：

- `python d:/filework/test.py --file meta/tests/service/rule/test_rule_metadata_m9_audit.py,meta/tests/service/rule/test_rule_center_view_contract.py,meta/tests/service/rule/test_rule_m9d_control_parameter_convergence.py`
- `python -m meta.tools.rule_model_audit --strict`
- 前端单测：`src/views/RuleCenter/__tests__/decisionConfig.spec.js`（按项目前端测试入口执行）
- 本次任务不新增 schema/迁移，无需触发 §15.11.4 的 schema 生成/迁移命令；M9b/M9c 一旦建 schema 必须补跑全套门禁。

### 15.15 Customizing Package（轻量 Export/Import，原 Transport 语义）与 Document Conversion / Copy Control 边界及实现细化（2026-12-19 采纳 ADR-0003）

> 状态：**规格细化已落文档，实施未排期**；决策见 [ADR-0003](../adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md)，头部产品研究见 [M9c 研究 §7](./research-m9c-rule-package-alm-value-2026-12-19.md)；M9c-1/2 / M10b-1+ 门禁不变。
> 目的：确认 `type_definitions` 租户级、`doc_flow_rule` / Copy Control / Document Flow 归一方向后，给出术语归类、通用传输契约、实现切片、验收与非目标，避免后续实现再次分叉。
> **整合方案（2026-12-19 后续研究增补）**：L0-L5 分层、扩展包复合交付、`平台默认 < 扩展包基线 < 租户覆盖`、Fusion 复核后的轻量 Customizing Package 语义、AI Coding 迭代与迁移部署任务表，统一细化见 [spec-layered-config-delivery-ai-coding-2026-12-19.md](./spec-layered-config-delivery-ai-coding-2026-12-19.md)（本节 15.15 与之一致，细节以新 spec 为落地计划）。

#### 15.15.1 术语与归类：`doc_flow_rule` 是 rule 的一种，但不是 `rule_model` typed decision

| 规则/配置类别 | 代表对象 | 执行模型 | 是否 typed decision / DECISION_TYPES | 归属 component | 交付/发布 |
|---|---|---|---|---|---|
| `rule_model` | 决策表、命名决策、决策变体、自定义字段、future field_policy | 事实/上下文 → 条件求值 → typed decision 输出 → action dispatcher | 是（现有封闭词表） | `rule_model`（现 Rule Package 范围） | bundle v2 / Rule Package draft→activate/rollback |
| `doc_conversion` | `doc_flow_rule` / Copy Control / 转单规则 | 源单据+行+上下文 → 过滤/字段映射/公式/数量分配 → 生成目标单据与 `doc_flow_edges` | **否**（独立 Document Conversion 规则，不进入 `DECISION_TYPES` / 决策表三类输出） | `doc_conversion` | Customizing Transport（租户级/平台默认+租户覆盖） |
| 配置字典/种子类 | `type_definitions`、编号、`control_parameter_value`、`line_type_assignment` | 配置读取/引用校验/业务服务消费 | 否 | `type_dictionary` / `numbering` / `control_parameter` / `line_type_assignment` | 代码迁移 + 配置种子（幂等 upsert/冲突策略） |

**结论**：

- 广义上，**`doc_flow_rule` 是业务规则/配置规则的一种**，可称 **Document Conversion Rule（Copy Control 配置侧）**；
- 但它**不是决策表/命名决策/typed decision 的同一执行模型**：不注册进 `DECISION_TYPES`、`DECISION_TABLE_DECISION_TYPES`、`RULE_ACTION_MATRIX`，也不直接作为 `rule_model` bundle 的 target；
- 因此不新建平行 `doc_type_copy_control` 表/引擎；`Copy Control` 作为 `doc_flow_rule` 的界面/业务术语与配置能力演进；
- `doc_flow_edges` 是运行期流转/追溯数据，不是规则配置，不入任何配置包；
- hooks / VOFM 式例程属于代码扩展层，不由租户上传。

#### 15.15.2 通用 Customizing / Config Package 契约（轻量 Export/Import 信封 + 领域 component）

> **SSOT 声明**：component 封闭集合/契约/依赖顺序/优先级目标/扩展包模型/`predicted_disposition`/任务清单/**设计决策快照**的文档 SSOT 是 [spec-layered-config-delivery-ai-coding-2026-12-19.md](./spec-layered-config-delivery-ai-coding-2026-12-19.md) §3/§6.1/§7/§9/§12/§13；下文仅保留规则模型域边界摘要，冲突时以该文与代码 owner 为准。

> 术语校准（2026-12-19 Fusion 深入复核）：**不做 SAP CTS 式重型 Transport Request/传输层/TMS landscape/传输锁/路由**；采用 Fusion FSM 风格轻量 Configuration Package：导出 `.zip`/确定性 manifest → 目标导入；支持 scope 过滤、dry-run/compare、按依赖顺序 apply、结果/错误明细与审计。

1. **通用信封**：建设 `customizing_package`（轻量 Export/Import）外壳（zip/确定性 manifest / 版本 / hash / scope / 依赖 / dry-run / plan/compare / apply / result / audit），不重写各领域校验与发布事务；不引入 transport request 编号/审批流/系统 landscape/传输层/锁；契约前置已落 `meta/core/customizing_package.py` + `meta/core/upgrade_preview_contract.py` + `meta/core/extension_package_contract.py`（2026-12-19）；运行时表/API/UI/账本已于 2026-12-20 按门禁落码（v624/v629/v630/v631、封套服务/API/UI 与 runbook，现状与验收以 `spec-layered-config-delivery-ai-coding-2026-12-19.md` §14 为准）；
2. **首批 component 封闭集合**（完整清单、契约与依赖顺序见 spec §3.2/§3.3，本处不再复制）：本处只固定规则模型域映射——`rule_model` 仅覆盖决策表、命名决策、变体、自定义字段（现 Rule Package 范围）；`doc_conversion` 覆盖 `doc_flow_rule`/Document Conversion/Copy Control；`type_dictionary` 覆盖租户级 `type_definitions`；`attribute_dictionary` 仅覆盖属性/特征定义、范围与物料组模板（值表 `*_attribute_values` 与 `attribute_promotion` 不入包）；其他 component 以 spec §3.2 为准。
3. **manifest 最小字段（按新 spec §9 决策 5/9）**：`package_format_version`、`package_code`、`publisher`、`version`、`scope`、`components[]`；component 含 `kind`、`name`、`schema_version`、`payload`、`checksum`、`depends_on`；**格式 = zip + 规范化 UTF-8 canonical JSON**（禁止时间戳/随机数进入 hash，复用 `release_manifest` 的 `MANIFEST.sha256` 约定，不用 XML/CSV 做包格式）；JSON Schema 由代码 owner component registry 生成并严格校验，未知 major 拒绝；
4. **应用流水线**：`plan(dry-run/compare)` → 各 component owner 校验 → 依赖拓扑排序（检测环，复用 `rule_package.find_dependency_cycle` 思路）→ 按 scope/依赖顺序应用 → 返回逐 component 结果/错误明细/审计；单次调用不得跨 component 偷偷放大事务；默认 create/update，**不自动删除目标端多余记录**；
5. **按 component 类型分 apply 策略**：

| component 类型 | 校验/应用策略 | 冲突/保留 |
|---|---|---|
| `type_dictionary` / `numbering` / `control_parameter` / `line_type_assignment` | 种子模式：dry-run/compare、幂等 create/update、依赖存在校验 | 默认保留租户修改、不自动删除；显式冲突策略（Replace/Merge/Preserve 语义） |
| `doc_conversion` | 校验源/目标 BO、字段映射、表达式/公式合法、依赖规则存在；写入租户覆盖/草稿 | 平台默认 + 租户覆盖；不覆盖别的租户 |
| `attribute_dictionary` | 校验属性编码/类型/值域、范围、物料组模板/父类目继承；种子模式 dry-run/compare、幂等 create/update；值表与 `attribute_promotion` 不入包 | 默认保留租户定义/覆盖、不自动删除；显式冲突策略；按新 spec §9 决策 6：租户物化基线 + `origin`/`source_package_code/version` provenance（平台行仍 `tenant_id=0`），解析优先级 `platform < extension baseline < tenant override`，同层 `item_group > object`，复用 `attribute_scope_service.py` |
| `rule_model` | 复用 Rule Package validation + draft→activate/rollback 原子语义 | 按包版本/所有权规则，不改成种子 upsert |

6. **明确不入包**：平台/应用元数据（`.bip`、BO、视图、菜单、系统枚举）、业务主数据种子、业务单据与 `doc_flow_edges`、代码 hooks/脚本/插件。
6.1 **扩展包（L1）是复合交付**：可包含行业代码/元数据/受控扩展 + 行业配置基线（`type_dictionary`/`control_parameter`/`doc_conversion`/`rule_model` 等模板）+ 可选主数据种子模板；实现上逻辑复合 manifest + 物理 component 分类型/分策略（参考 NetSuite 强制拆 customization/configuration bundle、Salesforce/Dynamics/ServiceNow 可 metadata 内混装、Oracle 配置与代码分轨）；优先级 **平台默认 < 扩展包基线 < 租户客户化覆盖**，扩展包升级不得静默覆盖租户覆盖或删除租户新增配置。
7. **与 M9c 关系**：M9c-1/2 仍按 ADR-0002 门禁；触发后作为 `rule_model` component 对接通用信封，不抢占通用信封设计；`type_definitions` 永不进入 `rule_package`。

#### 15.15.3 Document Conversion / Copy Control 细化（`doc_flow_rule` owner）

**现状约束（代码事实；2026-12-19 同步：`doc_flow_rule` 已由 CD-3 迁入 `meta/schemas/doc_flow_rule.yaml` + `v621` 租户覆盖，以下第 1 条为 CD-3 前记录）**：

- `doc_flow_rule` CD-3 前在平台库、无 `tenant_id`，现已支持 `tenant_id=0` 平台默认 + 租户覆盖；`doc_flow_edges` 已有 `tenant_id`（详见研究 §6.9）；
- 现有字段映射/复制/quantity pool/`split_key`/hooks 已驱动部分转单；`/api/v2/doc-flow/derive` 与 `create_from_*` 业务专属服务并存（CAP-10）；
- 部分 `create_from_*` 自行取号/写边/扣减余量，字段映射不完全由规则表描述。

**目标模型（细化）**：

1. **配置侧 owner 统一**：`doc_flow_rule` 升级为 Document Conversion / Copy Control 规则配置，承载：
   - 方向/触发：下推（源驱动生成目标）与拉单（目标从来源拉取）显式声明；
   - 单证映射：源/目标 BO + 单据类型/行类型约束（依赖 `type_definitions` 租户化）；
   - 过滤/条件：声明式条件，复用既有规则条件表达式 owner（禁止第二套 AST/脚本）；
   - 字段映射/复制：显式字段映射、复制字段与公式计算；公式仅允许声明式表达式，复用统一表达式校验；
   - 分拆/合并：复用数量池/`split_key`，补合并匹配键/聚合策略；
   - hooks：仅允许代码注册 hook 引用；复杂逻辑走代码扩展层，不存租户脚本。
2. **租户级解析**：优先“平台默认规则（如 `tenant_id=0` 模板）+ 租户覆盖”；唯一冲突按 `(tenant_id, rule_key)` 或租户覆盖键解决；`doc_flow_edges` 写入始终带当前租户；
3. **运行/发布边界**：规则配置变更按 owner 校验/审计/版本生效；派生执行仍写运行期 `doc_flow_edges` 与余量；配置包应用不修改历史边；
4. **CAP-10 收敛分两期**：
   - 一期（可独立启动）：抽“取号 + 写边 + 余量扣减”共用助手，供 `/derive` 与 `create_from_*` 复用，不改变现有业务语义；
   - 二期：过滤/字段映射/公式/分拆合并声明式化进 `doc_flow_rule`，逐业务域迁移 `create_from_*`；无法声明式化的保留代码 hook；
5. **验收场景**：下推、拉单、同源行分拆、多源行合并、条件过滤、公式计算、租户覆盖、平台默认回退、`doc_flow_edges` 数量/追溯一致、无效公式/字段映射在配置阶段拒绝。

#### 15.15.4 `type_definitions` 租户级配置字典细化（20.1/20.2；CD-2 已完成 2026-12-19）

- **决策**：已确认租户级（2026-12-19）；平台保留标准模板/基线，租户开通/初始化时复制；
- **数据模型**：`type_definitions` 加 `tenant_id`；唯一键改 `(tenant_id, scope_bo, level, code)`；`document_type`/`line_type` 视图去 `tenancy: shared` 并租户感知；
- **迁移**：存量回填（按既定平台模板/租户口径）；同租户重映射 `default_type_id`、绑定租户 `number_sequence_id`；`PLATFORM_TABLES` 分类、`type_definition_guard_service`、resolver 缓存、权限/种子/测试同步；
- **交付**：代码迁移 + 租户初始化/配置种子；种子支持 dry-run、幂等 upsert、默认 `preserve/skip` 保留租户修改、`revert/replace/delete` 显式审批审计（新 spec §9 决策 2）；依赖顺序：类型字典 → 属性字典 → 编号/控制参数 → `line_type_assignment`/`doc_conversion` → 决策表/变体；
- **不进 `rule_package`**；若未来通用 Customizing Transport 落地，作为 `type_dictionary` component 接入。

#### 15.15.5 任务拆解、依赖与门禁

| 任务 ID | 内容 | 状态/优先级 | 依赖 | 验收 |
|---|---|---|---|---|
| CD-1 CAP-10 共用转单助手 | `meta/core/doc_flow_conversion.py`：`allocate_conversion_number`（已有号不重复取号）+ `write_conversion_edge`（委托 `attach_edge`）+ `open_quantity`/`resolve_quantity`（唯一 Σ 口径）；已接入 `doc_flow_service`/`doc_flow_derive_engine` 与 requisition_po / transfer_order_from_allocation / inventory_issue_from_allocation / sales_quotation_conversion / receipt / transfer_order 取号路径 | 已完成 / P2 | 现有 `doc_flow_service`、`create_from_*` 回归基线 | 现有转单测试全绿；无重复取号/负余量；边/追溯一致 |
| CD-2 `type_definitions` 租户级迁移 | schema/迁移（`v620`）、租户视图、模板/租户初始化和种子、守卫/缓存/测试 | 已完成（2026-12-19）/ P1 | 20.1 已决策；平台模板口径确认 | 跨租户隔离；存量回填/模板复制幂等；引用/编号绑定正确 |
| CD-3 Document Conversion 租户级与 Copy Control 归一 | `doc_flow_rule` 元数据声明 + 租户覆盖/平台默认、方向/过滤/公式/字段映射/分拆合并声明式、发布/审计（`v621` + `doc_conversion_contract.py`） | 已完成（2026-12-19）/ P2 | CD-1、CD-2（类型约束）、表达式 owner | 下推/拉单/分拆/合并/过滤/公式场景；租户覆盖生效；无效配置阶段拒绝 |
| CD-4 通用 Customizing Package（Export/Import）信封 | 按新 spec §9 决策 5/9：zip + canonical JSON + `MANIFEST.sha256`、owner component registry（`customizing_package.py`）+ 生成 JSON Schema；scope 过滤、plan/compare/dry-run/纯内存 apply 模拟/审计；种子隔离接入 `master_data_seed_contract`；按 §9 决策 2 默认保留租户覆盖/新增、不自动删除、显式撤销/替换/删除走审批；不建 CTS Transport Request/landscape | 已完成（2026-12-20；账本/迁移/API/Export/7 类 component 写库适配器/UI 最小页签，清单以 `meta/core/customizing_package.py` owner registry 为准；含 CD-4u 升级预览 UI 与 CD-6c 守卫）/ P2 | CD-2、ADR-0003；不阻塞 CD-1/CD-3 局部交付 | dry-run/compare 零写入；依赖顺序/环检测；幂等重放；不自动删除/覆盖保留；跨租户隔离；冲突策略可审计；结果/错误明细可下载；JSON Schema/hash 稳定 |
| CD-5 `rule_model` component 适配 | Rule Package 作为通用 Transport 的 `rule_model` component；仍守 M9c-1/2 门禁 | 已完成（2026-12-20，规则模型适配器随 CD-4 落地；M9c-1/2 仍按 ADR-0002 D6 受控）/ P2 | M9c-1/2、CD-4 | Rule Package 原子发布/回滚契约不退化；不混用种子 apply 策略 |
| CD-6 `attribute_dictionary` component 适配 | 属性/特征定义、范围、物料组模板的包导出/比较/导入；按新 spec §9 决策 6 落租户物化基线 + `origin`/`source_package_code/version` provenance（平台行仍 `tenant_id=0`），解析优先级 `platform < extension baseline < tenant override`；排除值表/`attribute_promotion` | 已完成（2026-12-20；含 CD-6a 值层回退、CD-6b 稳定编码跨实例引用 v628、CD-6c 守卫）/ P2 | CD-4、AI-L6、新 spec §9 决策 6 | 特征定义/模板可打包；值/提升不入包；三层层级/租户覆盖保留/跨租户隔离；无第二解析引擎 |

**执行顺序建议（2026-12-20 状态同步）**：`CD-1`..`CD-6`（含 CD-4u、CD-6a/b/c）与 AI-L0..AI-L11（含 AI-L4r/AI-L6r/AI-L8/AI-L9r）均已完成并记录于 [spec-layered-config-delivery-ai-coding-2026-12-19.md](./spec-layered-config-delivery-ai-coding-2026-12-19.md) §14（含验收命令与状态）；仅 M9c-1/2 与 M10b-1+ 等按 ADR-0002 D6/§15.8 门禁受控未排期，目标规格已细化充分。决策细节与新任务表以该 spec §7/§9/§14 为准。

#### 15.15.6 非目标与硬约束

1. 不新增 `doc_type_copy_control` 平行引擎/平行表；`Copy Control` = `doc_flow_rule` 配置能力演进；属性/特征值表（`*_attribute_values`）与 `attribute_promotion` 不进 Customizing Package/`rule_package`；
2. 不把 `doc_conversion` 注册进 `DECISION_TYPES` / `DECISION_TABLE_DECISION_TYPES` / `RULE_ACTION_MATRIX`；不改变 TBD-2 决策表三类输出；
3. 不把 `type_definitions`、主数据、`.bip` 应用元数据、`doc_flow_edges`、代码 hooks 塞进 `rule_package`；
4. 不引入租户可上传脚本/任意公式执行器；公式/过滤必须经统一表达式 owner 校验并支持 explain/审计；
5. 通用 Customizing Package 未触发前不得提前建运行时表/API/UI；可先落 owner 纯函数与契约测试；
6. 不实现 SAP CTS 式 Transport Request/传输层/系统 landscape/TMS/传输锁/传输路由；不要求“请求-目标系统”配对；采用轻量 Export/Import Configuration Package 语义。
