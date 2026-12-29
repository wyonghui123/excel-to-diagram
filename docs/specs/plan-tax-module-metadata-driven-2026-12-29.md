# 税务模块元数据模型驱动审视与实施任务

> 日期：2026-12-29
> 状态：**v0.3（DM-1…DM-5 全部确认，任务可执行；MD-R1…MD-R8 已合入详细设计 v0.3 §10）**
> 统一主清单：[plan-tax-module-master-tasks-2026-12-29.md](plan-tax-module-master-tasks-2026-12-29.md)
> 审视对象：[spec-tax-module-detailed-design-2026-12-29.md](spec-tax-module-detailed-design-2026-12-29.md)（v0.2）
> 前序产出：[plan-tax-module-implementation-2026-12-29.md](plan-tax-module-implementation-2026-12-29.md)（单一事实源审视，S-01…S-24 / RC-01…RC-11 / G0–G3）
> 依据：平台既有 schema 写法（`meta/schemas/tax_rate.yaml`、`tax_code.yaml`、`tax_classification.yaml`、`party_tax_registration.yaml`、`customer_invoice_line.yaml`）与门禁工具实态（`meta/tools/metadata_gate.py`、`rule_model_audit.py`、`masterdata_meta_gate.py`、`validate_ui_view_config.py`、`rule_catalog.py`、`rule_execution_matrix.py`）。
> 性质：回答「税务模块的每个对象/规则/状态/枚举/权限/菜单/守卫，是否以平台元数据模型为唯一落点，而不是在代码或 spec 里另立一套」；并把它拆成可逐项验收的元数据任务卡。

---

## 0. 结论摘要

1. **总判断**：spec v0.2 的「对象字段 + 守卫 + 状态机」内容完整，但**未按平台元数据模型声明**——7 个新对象只给了字段表，缺 `audit / deletion_policy / temporal_semantics / master_data_profile / category_config / ui_view_config（list/form/detail）/ validation_guards / authorization / semantics / indexes / relations / value_help` 等必备块；这些块缺失会直接卡 `metadata_gate`（`declaration_gate`、`schema_lint`、`masterdata_*`、`validate_ui_view_config`）。
2. **最大风险是「第二套规则内核」**：spec 设计了 `tax_rules/tax_condition_sets/tax_condition_lines` + 自建因子注册表 + 自定义运算符 + 自定义 trace 格式 + 自带模拟器，而平台已有完整规则模型（`rule_ids` / `rule_fact_catalog` / `rule_predicate` / `rule_decisions` / `rule_trace` / `rule_dry_run` / `rule_overlap_check` / `rule_change_reports`）。**裁定：配置数据仍落 BO 表，但语义/算子/判定信封/trace/模拟器复用平台规则内核，不另起一套**（MD-04、§4.3）。
3. **多态引用 `result_ref_id` 不适合元数据驱动**：单列裸 id 无法挂 `value_help`、无法被详情渲染、无法被 AI-L11 `RULE_TARGETS` 派生校验。**裁定：拆为显式引用列**（`result_tax_code_id / result_tax_rate_id / result_tax_status_id / result_jurisdiction_id`，按 `result_type` 必填其一，守卫保证唯一）——元数据与守卫都能直接校验（MD-06）。
4. **状态机必须元数据化**：`tax_reporting_period` 的 `draft→preliminary→final→locked` 与 `unlock/reopen` 必须写入 BO YAML 顶层 `states + transitions + rules[state_transition]`，由 `sync_transition_rules` / `sync_state_catalog` 派生；服务里禁止裸 `UPDATE ... SET status`（`rule_execution_matrix` 绕过扫描会判 `bypassable`）。
5. **守卫走 `validation_guards` 声明 + 服务方法实现**：`tax_code.yaml` 已给出范式（`validation_guards: [{type: guard_rule, handler: meta.services.tax_guard_service:...}]`）。新对象守卫一律按此声明，并配 `rules[type=validation]` 的 rule_id 与测试，避免规则执行矩阵里堆积 `declared_only / untested`。
6. **枚举/权限/菜单/种子/主数据注册均有单源门禁**：枚举走 `value_help.source.enum_type_id` + 枚举迁移三处同步；权限走 `authorization.permissions` ↔ 迁移定义 ↔ `init_menu_permissions.py` 声明集（MG-04）；种子走 `SEED_MANIFEST`（MG-03）；主数据对象走 `master_data_profile` + `masterdata_classification.yaml` + `masterdata_registry --generate`。
7. **细化为 6 批元数据任务**（§5）：T-M0 规范/枚举底座 → T-M1 主数据 BO 元数据化（逐对象任务卡）→ T-M2 事务/底座 BO + 期间状态机 → T-M3 规则模型对接 → T-M4 服务改造增量 → T-M5 生成物同步与门禁验收。前一文档的 M0–M3 服务 WBS 不变，本文件补充其**元数据侧依赖与 DoD**。

---

## 1. 平台元数据模型基线（本平台「模型驱动」的准确含义）

| 机制 | 载体/工具（已核实） | 对税务模块的约束 |
|---|---|---|
| Schema 即模型 | `meta/schemas/*.yaml`：字段 `type/constraints/value_help/ui/semantics`；顶层 `semantics/states/transitions/rules/audit/deletion_policy/temporal_semantics/indexes/relations/ui_view_config/category_config/master_data_profile/authorization/validation_guards` | 新对象 = 新 YAML 文件，所有行为从 YAML 派生，代码只写 YAML 表达不了的部分（跨表/有效期/业务算法） |
| 数值声明 | 两类写法并存：`type: number`（`customer_invoice_line.net_amount`、税额/金额列）与 `type: float`（`tax_rate.rate_percent` 历史列）；均配 `constraints: numeric_range` + `decimal_places` | 新增数值列统一 `type: number` + `numeric_range decimal_places: 4`（比率/税率列同）；存量列不改写 |
| 值帮助 | `value_help.source.type: bo`（下拉、strict 绑定）或 `enum`（`enum_type_id`）；`semantics.display.type: association` | 所有引用列（`tax_code_id`、`tax_classification_id`、`regime_id`…）必须声明 value_help，禁止只写裸 integer |
| 状态机 | `states`（code/label/category/seq）+ `transitions`（唯一动作级真源）+ `rules[type=state_transition]`（由 `sync_transition_rules` 机械派生）+ `state_field_policies` | 期间/主数据启停状态一律元数据化；状态写入走平台 transition 执行器 |
| 规则模型 | `rule_ids`（`<object>:<kind>:<slug>` + `.rule_ids_snapshot.json`）、`rule_fact_catalog`（事实=BO 字段/系统字段/派生指标/命名决策；扩展事实走 `extension_provider`）、`rule_predicate.OPERATOR_SPECS`（算子唯一真源）、`rule_decisions`（typed envelope）、`rule_trace`、`rule_dry_run`、`rule_overlap_check`、`rule_extensions`、`rule_customization` | 税规则不新建算子/因子/决策/trace 第二套；以配置表 + 平台规则原语组合实现 |
| 规则变更治理 | `rule_catalog`（声明指纹；规则增删改须在 `meta/config/rule_change_reports.json` 登记影响面报告）；`rule_execution_matrix`（四态 enforced/declared_only/untested/bypassable + 绕过扫描） | 新规则必登记变更影响面；每条 validation/state_transition 要有消费者与测试 |
| 守卫声明 | `validation_guards`（`guard_rule` + `handler` + `trigger` + `severity`），`tax_code.yaml` 已有两条存量范式 | 新守卫以 YAML 声明为主，`TaxGuardService.validate_*` 为 handler 实现 |
| UI 配置 | `ui_view_config`（`list/form/detail` 三态、`child_sections`、`actions.permission`、`skip_auto_menu`），由 `meta/tools/validate_ui_view_config.py` 校验字段引用与 widget 词表；MG-06 另查只读字段不入表单 | 每个新 BO 必须给齐三态；子表 `skip_auto_menu: true` + 父对象 `child_sections`（tax_rate 已有范式） |
| 权限/菜单 | `category_config`（双段权限码 `{bo}:{action}`）；`authorization.permissions`；迁移/初始化脚本中的权限定义与 `MENUS.required_permissions`/`*_GRANTS`；`meta/scripts/init_menu_permissions.py` 声明集合（MG-04） | 权限码必须在 schema、迁移、init_menu_permissions 三处闭合；不建独立菜单的子表不声明菜单 |
| 主数据治理 | `master_data_profile`（`kind: reference/configuration/...`、`domain`、`owner: masterdata.finance`、`sharing: tenant`、`change_fields`）；`meta/config/masterdata_classification.yaml`（`tax_code` 已在 `reference/finance` 组）；种子迁移顶层 `SEED_MANIFEST={'seed_id','table','natural_key','row_count'}`（MG-03）；`masterdata_registry --generate/--check`；`masterdata_confirmations` | 新主数据对象需补 profile + classification 登记 + seed manifest + registry 生成；交易/日志表不纳主数据 |
| 生成物与门禁 | `metadata_gate.py` 18 步：`declaration_gate`、`schema_lint`、`masterdata_declaration_lint`、`identity_contract`、`sync_schema`（sqlite+pg 快照）、`drift_check`、`capability_matrix`、`migration_equivalence`、`rule_model_audit --strict`、`gate_readiness`、`migration_policy`、`migration_lint`、`masterdata_meta_gate`、`masterdata_lint`、`masterdata_confirmations`、`transaction_meta_gate`、`domain_tx_bo_gate`、`ptom_gate` | 每个元数据任务卡的 DoD 必须包含对应门禁命令通过；生成物只生成不手写 |
| 元数据驱动守卫 | `rule_model_audit --checks metadata_driven`（AI-L11）：`RULE_TARGETS` 的 `key_fields/value_fields/required` 必须由 schema `semantics.rule_target` 派生；`customizing_package` 组件 `export_fields` 必须由 schema 派生；`extension_governance`（AI-L5）禁止动态求值/脚本载荷 | 若税规则接入规则目标/定制包，必须在 schema 声明 `semantics.rule_target`，不得在代码硬编码目标字段清单 |

---

## 2. 元数据模型驱动审视发现（MD-01…MD-16）

| 编号 | 发现 | 平台事实 | 裁定 / 修订 |
|---|---|---|---|
| MD-01 | spec §3 新对象只有字段表，缺平台必备顶层块与字段级元数据 | `tax_rate.yaml` 有 `temporal_semantics / deletion_policy / audit / semantics / indexes / relations / ui_view_config / category_config / master_data_profile`；`tax_code.yaml` 另有 `states/transitions/validation_guards/authorization` | 交付 §4.1 的 BO 骨架模板；每个新对象必须写齐：`semantics(business_key/category)`、`audit`、`deletion_policy`、`indexes`、`relations`、`ui_view_config`（list/form/detail）、`category_config`、`master_data_profile`（主数据对象）、`validation_guards`、`states/transitions`（有状态对象）；字段必须有 `db_column / type / description / semantics.meaning`，引用列必须有 `value_help` + `ui.widget` |
| MD-02 | 数值类型写法不一致（spec 用 `type: number` + 裸写 `decimal_places: 4`；存量 `tax_rate` 用 `type: float` + `constraints.numeric_range`） | 两种写法平台都支持，`number` 为单据金额列现行写法 | 新列统一 `type: number` + `constraints: [{type: numeric_range, decimal_places: 4}]`（区间有上下界时一并写，如回收率 `gte: 0, lte: 100`）；存量 `tax_rate.rate_percent` 保持 `float` 不改 |
| MD-03 | 枚举只写「复用枚举」，未走字典与同步链 | 枚举以 `value_help.source.enum_type_id` 引用、`migrate_enums` 落库 + DDL CHECK + 一致性测试三处同步（金额层 §4.2.13 约定） | 列出 `tax_type`（复用）、`tax_treatment`（复用）、`line_behavior`（新）、`jurisdiction_type`（新）、`owner_scope`（新）、`tax_rule.stage`（新）、`result_type`（新）、`place_basis`（复用/新按既有定义）、`condition_operator`（复用 `rule_predicate.OPERATORS` 白名单，不新建枚举）、`match_mode`（新，2 值）、`exemption_type`（新）——清单见 §4.4，T-M0-2 统一登记 |
| MD-04 | **第二套规则内核风险**：spec 自建因子表/运算符/trace/模拟器 vs 平台规则模型 | `rule_fact_catalog` 支持 `register_fact_provider('extension_provider', ...)`；`rule_predicate.OPERATOR_SPECS` 为算子唯一真源（number: eq/ne/gt/ge/lt/le/in/not_in；date: eq/ne/gt/ge/lt/le；boolean: eq/ne；string: eq/ne/like/in/not_in）；`rule_decisions` 有 typed envelope 且 severity 限 error/warning/info/tech_debt；`rule_trace` / `rule_dry_run` 已存在；`rule_model_audit` 含 `metadata_consistency`、`explain_decision`、`overlap`、`extension_governance` | **裁定（混合架构）**：① `tax_condition_lines.operator` 取值域 = `rule_predicate` 对应字段类型算子白名单（schema `value_help` 枚举来自统一词表），不新造运算符；② 税务因子通过 `rule_fact_catalog.register_fact_provider('extension_provider', tax_fact_provider)` 注入，`meta/core/tax_factors.py` 只做「上下文→事实值」provider 适配，不再作为独立第二套因子目录；③ 判定结果新增 typed envelope `TaxDeterminationDecision`，登记到 `rule_type_registry` 与 `rule_action_matrix`，不在税服务里自造 DTO 语言；④ trace 使用 `meta/core/rule_trace.py` 的事件/摘要约定并保留 `tax-trace.v1` 结构（二者关系：`tax-trace.v1` 是 `steps` 载荷 schema，外层走平台 trace 信封）；⑤ 模拟器与 `rule_dry_run` 对齐契约（只读、无副作用、逐条命中/淘汰 + explain 摘要），不新造 dry-run 引擎；⑥ 条件集求值复用 `rule_predicate` 的求值函数，不另写比较语义 |
| MD-05 | 守卫只在 spec 列编号（T2/R1–R7/J1–J3/E1–E5/S1–S3/C4–C5/W1–W4），未声明元数据挂点 | `tax_code.yaml` 已用 `validation_guards` 声明 `guard_rule` + `handler: meta.services.tax_guard_service:...` + `trigger: [before_create, before_update]` + `severity` | 每个新对象 schema 的 `validation_guards` 显式声明其守卫 handler 与方法名（`TaxGuardService.validate_tax_regime_write` 等），handler 实现归 `tax_guard_service.py`；涉及字段级单行约束的优先用 `constraints/rules[validation]` 表达；每条守卫登记 rule_id 并配测试（否则 `rule_execution_matrix` 报 untested/declared_only） |
| MD-06 | `tax_rules.result_ref_id` 为多态裸引用 | 多态 id 无法挂 `value_help`（下拉/严格绑定）、无法被详情渲染、无法被 `RULE_TARGETS` 派生校验；可能被 `rule_model_audit` 判为不可校验的目标字段 | **拆列**：`result_tax_code_id` / `result_tax_rate_id` / `result_tax_status_id` / `result_jurisdiction_id`（均 nullable，各带 `value_help.source.type: bo` + `semantics.display.type: association`）；守卫按 `result_type` 校验「恰好一个非空」；详情页按列展示；`result_rate_percent` 等派生展示不入表 |
| MD-07 | 分类/豁免/税码 additive 字段已有挂点，但新增列缺 `value_help`/`ui` 声明 | `tax_classification.yaml` 有 `skip_auto_menu: true` + `form/detail` + `master_data_profile(kind: reference)`；`customer_invoice_line` 的 `tax_code_id` 用 `semantics.display.type: association` | 在 `tax_classification.yaml` 增 `default_tax_code_id`（`value_help` → `tax_code`，`behavior.binding_strength: strict`，`ui.widget: select`）；`tax_code.yaml` 增 `regime_id / jurisdiction_id / tax_status_id`（各 `value_help` → 对应新 BO，`ui.widget: select`，`clearable`）与 `reporting_code`（`type: string max_length: 40`，`semantics.searchable: true`）；同步更新 `master_data_profile.change_fields`（含新列或说明不含） |
| MD-08 | 期间状态机未元数据化，存在服务内直写 `status` 风险 | `rule_execution_matrix` AST 扫描裸 `UPDATE <table> SET ... status = ...` → 判 `bypassable`；`sync_state_catalog` 要求 `states` 含 code/label/category/seq 且 `status` 字段枚举对齐；`sync_transition_rules` 由 `transitions` 派生 `rules[state_transition]` | `tax_reporting_period.yaml` 顶层声明 `states`（draft / preliminary / final / locked / cancelled 等按 §5.8 收敛）、`transitions`（preliminary / finalize / lock / unlock / reopen，含 `required_permission` 与守卫条件挂点）、`rules[type=state_transition]`（由 `sync_transition_rules --write` 生成）；服务只调用平台 transition 执行器，不写 `UPDATE ... SET status` |
| MD-09 | UI 三态与子表挂载未声明 | `validate_ui_view_config.py` 校验 `ui_view_config` 结构、`widget` 词表、字段引用；`tax_code.yaml` 用 `child_sections` 把 `tax_rate` 内联为页签 | 每个新 BO 写 `ui_view_config.list/form/detail`；子表（`tax_condition_lines` 挂 `tax_condition_set`、`tax_rates` 已挂 `tax_code`、`tax_statuses` 挂税制?）用 `skip_auto_menu: true` + 父对象 `child_sections`；`actions.permission` 与 `category_config` 权限码一致；`detail` 用 tabs/facets 展示引用对象 |
| MD-10 | 权限/菜单未闭合三处 | MG-04：schema `authorization.permissions` 的权限码必须在迁移/初始化脚本存在；迁移 `MENUS.required_permissions`、`*_GRANTS` 必须存在；`menu_code` 必须在 `init_menu_permissions.py` 声明集合；`category_config` 双段式 `{bo}:{action}` | 清单：`tax_regime/tax_jurisdiction/tax_status/tax_rule/tax_condition_set/tax_exemption` 各 `create/read/update/delete`（+ 需要的 `activate/deactivate`），`tax_transaction_line:read/adjust`、`tax_reporting_period:read/preliminary/finalize/lock/unlock/reopen`、`tax_determination:simulate`（修正前一文档 `tax_simulate` 单段式命名，统一双段式）、`tax_determination_trace:read`；菜单分组建议：税务配置（regime/jurisdiction/status/exemption/rule+condition_set 父子）、税务工作台（transaction_line/reporting_period/trace 查询）；同步补 `init_menu_permissions.py` 声明与权限迁移 |
| MD-11 | 主数据治理属性未声明 | `master_data_profile` 需 `kind/domain/owner/sharing`（+`change_fields`）；`masterdata_classification.yaml` 按 `objects` 组登记（`tax_code` 在 `reference/finance`）；`masterdata_registry --generate/--check`；MG-03 seed `SEED_MANIFEST`；MG-08 `masterdata_confirmations` | 主数据（reference/configuration）：`tax_regime`（configuration/finance）、`tax_jurisdiction`（configuration/finance）、`tax_status`（reference/finance）、`tax_rule`（configuration/finance）、`tax_condition_set`/`tax_condition_lines`（configuration，子表 sharing 跟随父）、`tax_exemption`（configuration/finance，`change_fields` 含 override 列）；`tax_code`/`tax_classification` 已有 profile 需增补列到 `change_fields`（按需）；**交易/日志类不纳主数据**：`tax_transaction_lines`、`tax_determination_traces`、`tax_report_runs`（仅声明审计/租户/索引，不写 master_data_profile 或按平台 transaction profile 约定声明） |
| MD-12 | 种子与迁移未按门禁规范 | MG-03：迁移模块顶层 `SEED_MANIFEST`（row data 只留一处真源，禁止 YAML+迁移双写）；`migration_lint`、`migration_equivalence`、`sync_schema --check`（sqlite+pg 快照） | 税状态 4 条全局词表、控制参数定义等种子写迁移并声明 `SEED_MANIFEST`；生成物用工具产出：`sync_schema` 快照、`generated_schema.sql`、`meta/generated/masterdata_registry.json`、`rule_ids` 快照、`state_codes` 等，不手改 |
| MD-13 | 审计段缺失 | `tax_rate.yaml` 明确 `audit` 各动作字段策略；`tax_code.yaml` 存量节点使用 `audit_field: true` | 配置类 BO：`audit.enabled: true`，create `fields: all`，update `fields: changed_only` + exclude 系统列，delete `fields: business_only`；事实行/轨迹行：仅需要 create 审计（或 `update.enabled: false`）避免与业务留痕双写；审计查询走 `audit_logs_effective` 视图（既有口径） |
| MD-14 | 删除策略/时间语义/层级未声明 | `tax_rate.yaml`：`deletion_policy: restrict`、`temporal_semantics: half_open`、`parent_object/hierarchy`；`party_tax_registration.yaml`：`parent_object: party` | `tax_regime / tax_jurisdiction / tax_status / tax_exemption`：`deletion_policy` = restrict（被引用则禁删，改为停用）；`tax_condition_set → tax_condition_lines` 与 `tax_code → tax_rates`：`parent_object/hierarchy` + 子表 restrict/级联按平台约定；带有效期对象（regime/jurisdiction/exemption/rule）声明 `temporal_semantics: half_open`；`tax_exemption` 按客户/物料/辖区/税码多挂点用 `relations` N:1 声明，不做多态列（同 MD-06 原则） |
| MD-15 | 引用列关系未声明 `relations` | `tax_rate.tax_code_id` 有 `ui.relation: tax_code` + `relations` 条目 + `value_help` 三重声明 | 每个引用列同时写：`fields[].semantics.display.type: association + target_type + display_field`、`ui.relation`、`value_help`、`relations[]` 四项一致（`validate_ui_view_config` 与详情渲染依赖） |
| MD-16 | 元数据驱动守卫/扩展治理未评估 | `rule_model_audit --checks metadata_driven`：`RULE_TARGETS` 字段必须由 schema `semantics.rule_target` 派生；customizing_package `export_fields` 由 schema 派生；`extension_governance` 禁止动态求值/脚本载荷 | 若 `tax_rules`/`tax_condition_lines` 进入 `rule_targets.py` 的 `RULE_TARGETS`（建议：仅当平台规则模型直接消费税规则时才登记），必须同步在 schema 增加 `semantics.rule_target`（否则 `METADATA_RULE_TARGET_NOT_DERIVED`）；税务扩展只允许 `extension_provider` 注册型事实，禁止在规则里存表达式字符串/脚本；`customizing_package` 涉及新增对象时重新生成 component registry（不手写 export_fields） |

---

## 3. 对 spec v0.2 的修订点（MD-R，接续 RC 编号体系）

| 编号 | 修订 | 落点 |
|---|---|---|
| MD-R1 | 新增 §3 顶部「元数据契约总则」：每个新对象必须写齐 §4.1 的 12 类块；字段表只是摘要，以 YAML 为准 | spec §3 开头 |
| MD-R2 | §3.8 `tax_rules.result_ref_id` 拆为 4 个显式引用列（MD-06）；`tax_conditions` 条件行改为统一 predicate `{factor_key, operator, value_json}`，where `operator` 域 = `rule_predicate` 算子白名单、`factor_key` 由 fact provider 声明 | spec §3.6–3.8 |
| MD-R3 | §3.4 `tax_statuses` 增加 `line_behavior` 为枚举 `tax_line_behavior`；`tax_rules.stage` 为枚举 `tax_rule_stage`；`result_type` 为枚举 `tax_rule_result_type`；所有枚举在 §4.4 登记并走 `value_help/enum` 三处同步 | spec §2.1、§3.1–3.8 |
| MD-R4 | §5.8 期间状态机补 `states/transitions` 元数据声明与动作权限码 `tax_reporting_period:{preliminary,finalize,lock,unlock,reopen}`；服务不得直写 status | spec §5.8、§5.11 |
| MD-R5 | §5.11 权限表改双段式：`tax_determination:simulate` 替代 `tax_simulate`；`tax_determination_trace:read` 替代 `tax_trace:read`；补充 `tax_transaction_line:read/adjust`；明确不建独立菜单的子表 | spec §5.11 |
| MD-R6 | §5.1 规则求值明确复用 `rule_predicate` 求值语义与 `rule_decisions` typed envelope；新增 `TaxDeterminationDecision` 登记要求；`tax-trace.v1` 降为 `steps` 载荷 schema，外层用平台 trace 信封；模拟器对齐 `rule_dry_run` 契约 | spec §5.1、§5.5 |
| MD-R7 | §3 所有带有效期对象补 `temporal_semantics: half_open`；主数据对象补 `master_data_profile` 与 `masterdata_classification.yaml` 登记；交易/日志对象明确不纳主数据 | spec §3 |
| MD-R8 | §2.1 `tax_codes` additive 列补 `value_help/ui.widget/semantics` 声明；`tax_classifications.default_tax_code_id` 同 | spec §2.1、§2.3 |

---

## 4. 元数据落地模板

### 4.1 新 BO schema 骨架（以 `tax_status` 为例，按 `tax_rate.yaml`/`tax_code.yaml` 现有写法）

```yaml
id: tax_status
name: 税状态
table_name: tax_statuses
description: 税状态（应税/零税率/免税/不征税；决定税行行为与是否要求税率）
deletion_policy: {id: restrict, mode: restrict, restrict_on: [], cascade_delete: []}
audit:
  enabled: true
  create: {enabled: true, fields: all}
  update: {enabled: true, fields: changed_only, exclude: [id, created_at, updated_at]}
  delete: {enabled: true, fields: business_only, exclude: [id, created_at, updated_at]}
semantics:
  business_key: [code]
  category: reference              # 主数据参照类；配置类用 configuration
states:                            # 有启停状态的对象必填（sync_state_catalog 校验）
  - {code: active, label: 启用, category: initial, seq: 1}
  - {code: inactive, label: 停用, category: terminal, seq: 2}
transitions:
  - id: deactivate_tax_status
    name: 停用
    from_states: [active]
    to_state: inactive
    required_permission: tax_status:deactivate
  - id: activate_tax_status
    name: 启用
    from_states: [inactive]
    to_state: active
    required_permission: tax_status:activate
rules: []                          # state_transition 规则由 sync_transition_rules --write 派生补齐
fields:
  - id: id
    name: ID
    type: integer
    db_column: id
    required: true
    unique: true
  - id: code
    name: 状态编码
    type: string
    db_column: code
    required: true
    max_length: 40
    semantics: {meaning: 税状态编码（租户内唯一，大写字母/数字/下划线）, searchable: true}
  - id: regime_id
    name: 税制
    type: integer
    db_column: regime_id
    nullable: true
    value_help:
      source: {type: bo, target_bo: tax_regime, value_field: id, display_field: name, apply_target_permissions: true}
      behavior: {multiple: false, validation: true, binding_strength: strict}
      presentation: {result_type: dropdown, display_format: "{code} - {name}"}
    ui: {widget: select, relation: tax_regime}
  - id: tax_treatment
    name: 税务处理
    type: string
    db_column: tax_treatment
    required: true
    value_help:
      source: {type: enum, enum_type_id: tax_treatment}
    ui: {widget: select}
  - id: line_behavior
    name: 税行行为
    type: string
    db_column: line_behavior
    required: true
    value_help:
      source: {type: enum, enum_type_id: tax_line_behavior}
    ui: {widget: select}
  - id: default_rate_required
    name: 要求税率
    type: boolean
    db_column: default_rate_required
    required: true
    default: true
    ui: {widget: switch}
  - id: status
    name: 状态
    type: string
    db_column: status
    required: true
    default: active
    ui: {widget: select}
  - id: created_at
    name: 创建时间
    type: datetime
    db_column: created_at
    semantics: {meaning: 记录创建时间, audit_field: true}
indexes:
  - {fields: [code], unique: true, name: idx_tax_status_code}
  - {fields: [regime_id, status], name: idx_tax_status_regime}
relations:
  - {id: tax_status_to_regime, name: 税制, type: reference, target: tax_regime, source_field: regime_id, target_field: id, cardinality: N:1}
ui_view_config:
  list:
    title: 税状态
    columns:
      - {field: code, width: 160}
      - {field: regime_id, width: 200}
      - {field: tax_treatment, width: 120, render_as: tag}
      - {field: line_behavior, width: 120}
      - {field: status, width: 90, render_as: tag}
    actions:
      - {id: create, label: 新建税状态, icon: plus, type: primary, permission: tax_status:create}
    defaultSort: {field: code, order: asc}
  form:
    sections:
      - {id: basic, title: 基本信息, fields: [code, regime_id, tax_treatment, line_behavior, default_rate_required, status]}
  detail:
    layout: tabs
    tabs:
      - {id: basic, label: 基本信息, type: fields, fields: [code, regime_id, tax_treatment, line_behavior, default_rate_required, status]}
category_config:
  create_permission: tax_status:create
  update_permission: tax_status:update
  delete_permission: tax_status:delete
  owner_auto_permission: false
master_data_profile:
  kind: reference
  domain: finance
  owner: masterdata.finance
  sharing: tenant
  change_fields: [code, tax_treatment, line_behavior, default_rate_required, status]
authorization:
  permissions: [tax_status:read, tax_status:create, tax_status:update, tax_status:delete, tax_status:activate, tax_status:deactivate]
validation_guards:
  - {id: "tax_status", type: "guard_rule", handler: "meta.services.tax_guard_service:TaxGuardService.validate_tax_status_write", trigger: [before_create, before_update], severity: "error", message: "税状态编码唯一与归属税制合法"}
```

> 说明：`ui_view_config.form/detail` 字段名必须可解析（`validate_ui_view_config` 校验）；只读/系统列不入 form（MG-06）；`semantics.rule_target` 仅当对象进入 `RULE_TARGETS` 时声明（MD-16）。

### 4.2 对象元数据画像表（一次定死，后续不漂移）

| 对象 | 类别 | master_data_profile.kind/domain/sharing | 菜单 | 状态机 | 删除策略 | 审计 | 备注 |
|---|---|---|---|---|---|---|---|
| `tax_regime` | 配置 | configuration / finance / tenant | 税务配置·税制 | active/inactive | restrict | 全量 | `temporal_semantics: half_open` |
| `tax_jurisdiction` | 配置 | configuration / finance / tenant | 税务配置·辖区 | active/inactive | restrict | 全量 | 上级用 `region` 既有值帮助 |
| `tax_status` | 参照 | reference / finance / tenant | 税务配置·税状态 | active/inactive | restrict | 全量 | 全局词表 4 条种子 |
| `tax_rule` | 配置 | configuration / finance / tenant | 税务配置·规则 | active/inactive | restrict | 全量 | 不登记 `rule_change_reports.json`（DM-1=A）；增改走轻量治理（变更审计 + 生效前新旧规则 diff 试算） |
| `tax_condition_set` | 配置（子表宿主） | configuration / finance / tenant | 规则详情内页签 | active/inactive | 随父 restrict | 全量 | 父对象 `child_sections` 挂 `tax_condition_lines` |
| `tax_condition_lines` | 配置子表 | configuration（跟随父）/ finance / tenant | 无菜单（`skip_auto_menu`） | 无 | restrict | 全量 | `parent_object: tax_condition_set` |
| `tax_exemption` | 配置 | configuration / finance / tenant | 税务配置·豁免 | active/inactive | restrict | 全量 | 有效期半开；多挂点走纯引用列 |
| `tax_determination_trace` | 日志 | 不纳主数据（transaction 约定） | 税务工作台·轨迹查询 | 无 | restrict | 仅 create | 只追加 |
| `tax_transaction_lines` | 交易底座 | 不纳主数据 | 税务工作台·事实行 | 无（`event_type` 区分） | restrict | 仅 create | RAW 追加，锁期后不可改 |
| `tax_reporting_period` | 交易/期间 | 不纳主数据 | 税务工作台·期间 | 5 态 + unlock/reopen | restrict | 全量 | `states/transitions` 元数据化 |
| `tax_report_runs` | 交易/日志（P2） | 不纳主数据 | 期间详情内页签 | 简态 | restrict | 仅 create | P2 |
| `tax_code`（现有） | 参照 | reference / finance / tenant（已声明） | 已内联（无独立菜单） | 已有 | 现有 | 现有 | additive 列 + `change_fields` 更新 |
| `tax_classification`（现有） | 参照 | reference / finance / tenant | 已内联（无独立菜单） | 已有 | 现有 | 现有 | 增 `default_tax_code_id` |

### 4.3 规则模型对接口径（MD-04 落地）

| 税模块概念 | 复用平台件 | 不再新建 |
|---|---|---|
| 条件行运算符 | `meta/core/rule_predicate.py::OPERATOR_SPECS` / `FIELD_TYPE_OPERATORS` | 自定义 operator 枚举/比较函数 |
| 税务因子目录 | `rule_fact_catalog.register_fact_provider('extension_provider', provider)`；`meta/core/tax_factors.py` 仅作上下文取值适配 | 独立第二份因子总目录 |
| 条件求值 | `rule_predicate` 求值原语 + `meta/core/condition_eval` 包装（只做 all/any 组合） | 自写比较/空值语义 |
| 判定结果 | `rule_decisions` typed envelope（新增 `TaxDeterminationDecision` 须登记 `rule_type_registry` + `rule_action_matrix`；severity 限 error/warning/info/tech_debt） | 自定义无注册结果类 |
| 规则 ID / 变更治理 | `rule_ids`（`<object>:<kind>:<slug>`）+ `.rule_ids_snapshot.json`（仅命名对齐，不登记 `rule_change_reports.json`，DM-1=A）；变更治理走税模块轻量方案：变更审计 + 生效前新旧规则 diff 试算 | 自定义规则编号 |
| trace | `rule_trace` 事件信封 + `tax-trace.v1` 作为 steps 载荷 schema | 第二套 trace 协议/哈希 |
| 模拟器 | 参照 `rule_dry_run` 的只读契约与输出结构（只读无副作用、逐条命中/淘汰、explain 摘要），入口自建、不接入平台 `rule_dry_run` 执行（DM-1=A） | 自制 dry-run 引擎 |
| 重叠检查 | `rule_overlap_check`（`hit_policy=unique` 时） | 自制冲突检测 |

### 4.4 枚举登记清单（T-M0-2 一次落地）

| 枚举名 | 取值 | 归属列 | 动作 |
|---|---|---|---|
| `tax_type` | vat/gst/sales_tax/excise/customs_duty/other/none | `tax_codes.tax_type`、`tax_regimes.tax_type`（新列引用同枚举） | 复用既有 |
| `tax_treatment` | standard/zero_rated/exempt/out_of_scope | `tax_codes.tax_treatment`、`tax_statuses.tax_treatment` | 复用既有 |
| `tax_line_behavior` | taxable/zero_line/no_line | `tax_statuses.line_behavior` | 新增（三处同步） |
| `tax_jurisdiction_type` | country/state/province/city/special_zone（锁定评审后不得漂移，见 spec §3.2 说明） | `tax_jurisdictions.jurisdiction_type` | 新增 |
| `tax_regime_owner_scope` | global/legal_entity | `tax_regimes.owner_scope` | 新增 |
| `tax_rule_stage` | place_of_supply/applicability/registration/tax_status/rate/tax_basis/calculation/recovery | `tax_rules.stage` | 新增 |
| `tax_rule_result_type` | place_basis/tax_code/tax_status/rate_row/tax_basis/recovery_rate | `tax_rules.result_type` | 新增 |
| `tax_condition_match_mode` | all/any | `tax_condition_sets.match_mode` | 新增 |
| `tax_exemption_type` | customer/item/classification/jurisdiction/tax_code（按 spec §3.9 收敛） | `tax_exemptions.exemption_type` | 新增 |
| `condition_operator` | 引用 `rule_predicate.OPERATORS` 白名单子集（按字段类型） | `tax_condition_lines.operator` | **不建枚举**，`value_help` 取规则谓词词表 |
| `tax_rounding_level` | line/tax_group/document | `tax_codes.tax_rounding_level` | 归金额层 WP12（G1），税模块不重复建 |

---

## 5. 细化实施任务（元数据侧）

> 约定：任务卡 = 「改哪些文件 + 必须写齐哪些元数据块 + 跑哪些门禁」。服务/纯函数实现任务见 [plan-tax-module-implementation-2026-12-29.md](plan-tax-module-implementation-2026-12-29.md) §5（M0–M4），本表只列元数据增量与门禁 DoD，避免重复。

### 5.1 T-M0 规范与枚举底座

| 任务 | 内容 | 落点 | DoD（门禁/验证） |
|---|---|---|---|
| T-M0-0 | 定稿 §4.1 模板（复制到 `meta/schemas/` 头部注释或工具文档，评审一致） | 本文件 §4 + spec v0.3 MD-R1 | 评审通过；模板字段与 `schema_lint` 无冲突 |
| T-M0-1 | 枚举注册：8 个新枚举按「YAML `value_help.enum_type_id` + `migrate_enums` 五字段 + seed + DDL CHECK + 一致性测试」三处同步 | `meta/scripts/migrate_enums.py`（扩）、对应 schema、一致性测试 | `python -m meta.tools.metadata_gate` 的 schema_lint/declaration_gate 段通过；测试登记 |
| T-M0-2 | 字段规范复核：新增数值列统一 `type: number` + `constraints.numeric_range.decimal_places: 4`；引用列四件套（value_help/ui.relation/semantics.display/relations） | 全部新 schema | `schema_lint` 通过；`validate_ui_view_config.py` 通过 |

### 5.2 T-M1 主数据 BO 元数据化（每对象一张任务卡，可并行）

| 任务 | 对象/文件 | 必备内容（除 §4.1 模板外） | 守卫声明（validation_guards → handler） | 配套（seed/权限/菜单） | DoD |
|---|---|---|---|---|---|
| T-M1-1 | `tax_regime.yaml` | `owner_scope/owner_org_id` 自洽约束；`temporal_semantics: half_open`；code 唯一索引 | `validate_tax_regime_write`（R1–R3） | 权限集 + 菜单「税务配置·税制」 | metadata_gate 相关步 + `init_menu_permissions` 声明 |
| T-M1-2 | `tax_jurisdiction.yaml` | `region_id` 值帮助 → `region`；唯一索引 (country_id, region_id, jurisdiction_type)（region_id 空时国家唯一由守卫兜底） | `validate_tax_jurisdiction_write`（J1–J3） | 同上「辖区」 | 同上 |
| T-M1-3 | `tax_status.yaml` | 全局词表 4 条种子（STANDARD/ZERO/EXEMPT/OUT_OF_SCOPE） | `validate_tax_status_write`（S1–S3） | 种子迁移（`SEED_MANIFEST`）+ 权限 + 菜单 | MG-03 seed gate + MG-04 权限菜单 gate |
| T-M1-4 | `tax_rule.yaml` | 拆 `result_tax_code_id/result_tax_rate_id/result_tax_status_id/result_jurisdiction_id`（MD-06）；`condition_set_id` 值帮助 → `tax_condition_set`；`result_type` 必填其一由守卫校验；**不登记 `RULE_TARGETS`、不声明 `semantics.rule_target`（DM-1=A）** | `validate_tax_rule_write`（R4–R7 + result 唯一非空） | 权限 + 菜单「税务配置·规则」；不登记 `rule_change_reports.json`；补轻治理（变更审计 + 生效前 diff 试算） | 上述 + `rule_model_audit --strict` |
| T-M1-5 | `tax_condition_set.yaml` + `tax_condition_lines.yaml` | `tax_condition_lines` 设 `parent_object/hierarchy`、`skip_auto_menu` 无独立菜单；`match_mode` 枚举；`operator` 值帮助取规则谓词词表；`factor_key` 值帮助由 fact provider/枚举给出 | `validate_tax_condition_set_write` / `validate_tax_condition_line_write`（C4–C5、因子登记校验） | 父对象 `child_sections` 挂 lines | metadata_gate + `validate_ui_view_config` |
| T-M1-6 | `tax_exemption.yaml` | 有效期半开；各维度纯引用列（`party_id/item_id/classification_id/jurisdiction_id/tax_code_id/override_tax_code_id` 全走 value_help）；`exemption_type` 枚举 | `validate_tax_exemption_write`（E1–E5） | 权限 + 菜单「税务配置·豁免」 | metadata_gate |
| T-M1-7 | `tax_code.yaml`（改） | additive 列（regime_id/jurisdiction_id/tax_status_id/reporting_code）四件套；`master_data_profile.change_fields` 评估更新；`validation_guards` 追加 T2 handler | `validate_tax_code_write` 增补 T2 | 无新权限 | `drift_check`、`sync_schema --check`（sqlite+pg） |
| T-M1-8 | `tax_classification.yaml`（改） | `default_tax_code_id` 四件套 + form/detail 更新；`change_fields` 评估更新 | `validate_tax_classification_write` 增补 T3 | 无新权限 | 同上 |
| T-M1-9 | `meta/config/masterdata_classification.yaml`（改）+ 生成物 | 登记新主数据对象分组（configuration/reference, finance, tenant）；运行 `masterdata_registry --generate`、`masterdata_confirmations` | — | — | `masterdata_registry --check`、`masterdata_meta_gate`、`masterdata_lint` 通过 |

### 5.3 T-M2 事务/底座 BO 与期间状态机

| 任务 | 对象/文件 | 必备内容 | DoD |
|---|---|---|---|
| T-M2-1 | `tax_reporting_period.yaml` | 顶层 `states`（draft/preliminary/final/locked + 按需 cancelled）；`transitions`（preliminary/finalize/lock/unlock/reopen，含 `required_permission`）；`rules[state_transition]` 由 `sync_transition_rules --write` 派生；`audit` 全量；无 `master_data_profile`（非主数据） | `sync_state_catalog --check`、`sync_transition_rules --check`、`gen_state_field_matrix`、`rule_execution_matrix` 无 bypassable |
| T-M2-2 | `tax_transaction_lines.yaml` | `source_key` 唯一索引（含税码按 RC-06）；字段 `type: number`+`decimal_places: 4`（税基/税额）；所有维度引用列四件套；`audit` 仅 create；不写 `master_data_profile` | `drift_check`、`sync_schema --check` |
| T-M2-3 | `tax_determination_trace.yaml` | 仅追加；`audit` 仅 create；`trace_id` 索引；`trace_json` 为 `type: json`/`text`（按平台既有 json 表述） | 同上 |
| T-M2-4 | `tax_condition_lines`/子表与 `state_field_policies` | 期间 `locked/final` 状态下的字段只读策略按平台 `state_field_policies` 或 `document_invariants` 兜底声明；`gen_state_field_matrix` 校验 | `gen_state_field_matrix` 零差异 |

### 5.4 T-M3 规则模型对接任务

| 任务 | 内容 | 落点 | DoD |
|---|---|---|---|
| T-M3-1 | 事实 provider：把税务上下文因子注册为 `extension_provider` 事实，字段类型/标签/允许算子由 `rule_fact_catalog` 派生 | `meta/core/tax_factors.py`（改为 provider 适配）、注册点（应用启动/模块导入） | `rule_model_audit --checks fact_catalog` 无新增 error |
| T-M3-2 | 条件求值改走 `rule_predicate` 原语；`tax_condition_eval` 只做 all/any 组合；移除自建算子比较 | `meta/core/tax_condition_eval.py`、`meta/core/tax_determination.py` | 单测覆盖各字段类型算子；`metadata_consistency` 无第二算子表 |
| T-M3-3 | 判定信封：新增 `TaxDeterminationDecision` 并登记 `rule_type_registry` / `rule_action_matrix` | `meta/core/rule_type_registry.py`（扩）、`rule_decisions.py`（按扩展点） | `rule_model_audit --checks explain_decision` 覆盖；`decision_variants` 无冲突 |
| T-M3-4 | trace 对齐：`tax-trace.v1` 作为步骤载荷，外层用 `rule_trace` 信封；步骤含输入/输出/命中/淘汰/舍入 | `meta/services/tax/tax_trace_service.py` | trace 单测；`rule_trace` 结构校验通过 |
| T-M3-5 | 模拟器**参照** `rule_dry_run` 的只读契约与输出结构（只读、无副作用、`explain` 摘要），入口自建、不接入平台 `rule_dry_run` 执行（DM-1=A）；细化契约见 [spec-tax-calculation-engine-2026-12-29.md](spec-tax-calculation-engine-2026-12-29.md) §6 | `meta/services/tax/tax_simulator_service.py` | T1-09 集成测试；模拟前后无 DB 变更 |
| T-M3-6 | 轻量变更治理（DM-1=A）：税规则增改写变更审计（before/after 快照）+ 生效前新旧规则 diff 试算（复用模拟器同源纯函数）；**不登记 `rule_change_reports.json`**；仅 `rule_ids` 命名对齐并再生 `.rule_ids_snapshot.json`；预留只读 `tax_rule_projection` 供未来统一规则中心消费 | `meta/services/tax/tax_rule_change_service.py`、`tax_rule_projection`（只读视图，P2 视图/服务）、`.rule_ids_snapshot.json`（生成） | diff 试算单测；`rule_catalog` check 通过（不因税规则新增声明负担） |

### 5.5 T-M4 权限/菜单/种子/迁移任务

| 任务 | 内容 | 落点 | DoD |
|---|---|---|---|
| T-M4-1 | 权限与菜单三处闭合（§4.2 清单）：schema `authorization.permissions`、迁移中的权限定义/`MENUS.required_permissions`/`*_GRANTS`、`init_menu_permissions.py` 声明集 | 迁移文件、`meta/scripts/init_menu_permissions.py` | `masterdata_permission_menu_gate --strict`、MG-04 通过 |
| T-M4-2 | 种子：税状态 4 条、控制参数 6 条（含 `tax.determination.mode`）迁移 + `SEED_MANIFEST` | 迁移模块 | `masterdata_seed_gate --strict`（MG-03）通过；重复声明为零 |
| T-M4-3 | 菜单迁移脚本：新菜单/按钮权限对既有库可重放；`MENUS` 修改与已发布权限码不冲突 | 迁移 + `init_menu_permissions.py` | `migration_lint`、`migration_equivalence` 通过 |
| T-M4-4 | 生成物刷新（一次性）：`sync_schema` 快照 sqlite+pg、`generated_schema.sql`、`meta/generated/state_codes.py`、`meta/generated/masterdata_registry.json`、`meta/generated/state_field_matrix.yaml`、`capability_matrix`、`rule_catalog`、`rule_execution_matrix` | 工具命令产出 | 各生成物 `--check` 零差异 |

### 5.6 T-M5 门禁验收（每个里程碑收尾执行）

| 顺序 | 命令（工作目录仓库根） | 期望 |
|---|---|---|
| 1 | `python -m meta.tools.metadata_gate` | 18 步全过 |
| 2 | `python meta/tools/validate_ui_view_config.py` | 退出码 0 |
| 3 | `python -m meta.tools.masterdata_meta_gate --strict` | 无 ERROR |
| 4 | `python -m meta.tools.rule_model_audit --strict` | 无新增 error/warning |
| 5 | `python -m meta.tools.rule_execution_matrix --check`（按工具用法） | 新规则非 bypassable；declared_only/untested 不增长 |
| 6 | `python -m meta.tools.masterdata_permission_menu_gate --strict` 与 `python -m meta.tools.masterdata_seed_gate --strict` | 通过 |
| 7 | `python -m meta.tools.sync_state_catalog --check`、`python -m meta.tools.sync_transition_rules --check` | 零差异 |
| 8 | `python d:\filework\test.py --all`（再 `--failed` 串行确认） | 全绿；新增测试已登记 |

---

## 6. 风险与待决策

| 编号 | 事项 | 默认建议 |
|---|---|---|
| DM-1 | 税规则是否真正接入平台规则模型（作为 `RULE_TARGETS` 目标 / 参与 `rule_dry_run`），还是只复用原语（predicate/fact provider/decision 信封）而不登记为目标 | **已确认 2026-12-29（用户认可）**：选项 A——复用平台规则原语（`rule_predicate` 算子白名单、`rule_fact_catalog` 的 `extension_provider`、typed decision envelope、`rule_trace` 信封），**不登记 `RULE_TARGETS`、不纳入平台 `rule_dry_run`**；对标依据见 [research-tax-calculation-engines-2026-12-29.md](research-tax-calculation-engines-2026-12-29.md) 与既有三份头部产品研究（无头部产品将税确定规则放进通用业务规则引擎）。附 3 条治理补丁：① 税规则 ID 命名对齐 `<object>:<kind>:<slug>` 并预留映射；② 自建轻量变更治理（规则变更审计 + 生效前新旧规则 diff 试算）；③ 预留只读 `tax_rule_projection` 供未来统一规则中心消费。改判选项 B 的触发条件：平台统一规则中心要求单一规则清单 / 税规则需被通用单据校验或审批引用 / AI 需经统一 rule API 读写税规则 |
| DM-2 | 税规则条件值 `value_json` 形态（字符串化 JSON vs 结构化子表 `tax_condition_line_values`，用于 `in/not_in` 多值） | **已确认 2026-12-29（用户批复处理 4 项收口）**：采用 `value_json`（text）+ `rule_predicate` 解析校验；多值用 JSON 数组；守卫 C4 校验类型、元素类型一致与数组长度上限（默认 50）；不建子表 |
| DM-3 | `tax_regime`/`tax_jurisdiction`/`tax_status` 是否合并到既有「财务基础配置」菜单组，或新建「税务」一级菜单 | **已确认**：新建「税务配置」与「税务工作台」两组菜单（归财务域）；子表（`tax_condition_lines`、`tax_transaction_lines` 等）不建独立菜单 |
| DM-4 | `tax_exemption` 多维度挂点是拆成独立维度表，还是单表多 nullable 引用列 + 守卫 | **已确认**：单表多 nullable 引用列 + 守卫（按 `exemption_type` 要求恰好一个主维度非空，兼容维度可同填）；不拆维度表 |
| DM-5 | 新增 7 个 BO 是否需要 `masterdata_confirmations` 登记确认项（MG-08） | **已确认**：按 `masterdata_confirmations --check --strict-overdue` 输出逐项登记，不遗漏、不逾期；登记动作计入 Wave 1 任务卡 |

> DM-1 决议附注（2026-12-29）：选项 A 已确认，计税引擎与元数据任务的进一步细化见 [spec-tax-calculation-engine-2026-12-29.md](spec-tax-calculation-engine-2026-12-29.md)（计算/舍入/聚合/trace/模拟器/路由/EC 任务卡）与 [research-tax-calculation-engines-2026-12-29.md](research-tax-calculation-engines-2026-12-29.md)（头部产品计税引擎对标）。

---

> 变更记录：
> - v0.1（2026-12-29）首版：平台元数据基线（§1）、元数据驱动审视发现 MD-01…MD-16（§2）、spec 修订点 MD-R1…MD-R8（§3）、落地模板与画像/规则/枚举清单（§4）、元数据侧任务 T-M0…T-M5（§5）、风险待决策 DM-1…DM-5（§6）。
> - v0.2（2026-12-29）DM-1 确认选项 A（3 条治理补丁）+ T-M1-4/T-M3-5/T-M3-6 修订。
> - v0.3（2026-12-29）DM-2…DM-5 全部确认（值形态/菜单分组/豁免单表/确认项登记）；MD-R1…MD-R8 已合入详细设计 v0.3 §10；统一主清单见 [plan-tax-module-master-tasks-2026-12-29.md](plan-tax-module-master-tasks-2026-12-29.md)。
> - v0.2（2026-12-29）：DM-1 确认选项 A（复用原语、不登记 `RULE_TARGETS`/`rule_change_reports`），同步修订 §4.2 `tax_rule` 行、§4.3 规则模型对接口径、T-M1-4、T-M3-5/T-M3-6；新增 3 条治理补丁与计税引擎细化文档引用。
