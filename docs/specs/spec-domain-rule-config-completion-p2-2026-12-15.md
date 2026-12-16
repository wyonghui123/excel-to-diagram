# Spec：领域层规则配置补齐二期（覆盖度 · 取号单源 · 逆向/审批/删除 · 门禁防回归）

> 日期：2026-12-15｜状态：待执行
> 关联：`spec-domain-rule-config-completion-2026-12-15.md`（一期 B0–B7 已实施）、`spec-bo-generalization-p8-2026-12-12.md`、`meta/config/bo_capabilities.yaml`
> 依据：一期收口后对 527 个 schema 的二次全量扫描（`lint_metamodel --all`、`platform_check --schema --actions --policy --transitions --taxonomy`、`declaration_gate`、干净临时库 `bo_completeness --check`、逐文件 YAML 盘点）

## 0. 实现契约摘要（执行期只读本节）

**目标**：一期把“已声明配置的一致性”补齐到门禁全绿；二期补齐门禁未强制、仍处于基线豁免或根本未声明的**规则配置覆盖度**，并把 6 类门禁盲区固化为守卫，防止再次出现“门禁全绿但覆盖不全”。

**硬约束**：
- 不新增 `platform_baseline.json` / `schema_lint_baseline.json` 豁免；已有豁免只减不增；确需保留的逐对象登记理由 + 到期日。
- 不改 `bo_capabilities.yaml` 放松约束；主数据 `status` 只允许小写 `active/inactive`（若对象本质有生命周期，改归 `business_object`/`transactional`，不得在主数据上保留多态状态）；交易/流水禁 `transitions`；单据行禁 `transitions` 与独立 `action_runtime`。
- 既有 5 个 PII 揭示码不改名，不新增 PII 揭示面；不扩大数据脱敏范围改变既有读面行为。
- 每批先补失败守卫/测试，再改 YAML/服务；显式 pathspec 单独提交，可按批 `git revert <hash>` 回滚。
- 改 `semantics.category`、状态枚举、删除策略前，先 `Grep` 服务/种子/测试引用，受影响域回归一次跑完；存量库需回填时附幂等且可逆的数据迁移。
- 并行会话 WIP（performance 域对象、`task.yaml`/`generated_schema.sql` 等）不得纳入本 spec 提交，边界见 §9。

| 批次 | 做什么 | 出口条件 |
|---|---|---|
| **B8a** | 前置 SSOT 止血（二次 SSOT 审视发现）：3 项 SSOT 棘轮失败、`case`/`payslip` loader S1、`shipment` org_scope、终态出边、运行库迁移复验 | SSOT 棘轮/边界测试全绿；loader 无 S1；`bo_completeness --check` 无 org_scope ERROR；retail 域回归通过 |
| **B8** | 状态字段策略覆盖：36 个有状态事实单据补 `state_field_policies`（6 个仅业务日期的无状态事实档案退出覆盖分母），清零未覆盖清单 | `field-policies` 0 violation，有状态事实单据覆盖 72/72 |
| **B9** | 状态机/分类残余：7 个单据行 `transitions`、`fulfillment_order_line` 残余规则、`process_instance` 重分类、11 个主数据 `status_enum`、`configuration` 流约束 | `platform_check --taxonomy` 基线 WARN 清零（status_enum/transitions/action_runtime/configuration） |
| **B10** | 单据画像补齐：14 个 `business_document` 补 `document`，4 个有 `state_transition` 缺 `document/transitions` 对象收口 | `doc-flow` 0 violation；除登记的日志/投影对象外业务单据 100% 有 `document` |
| **B11** | 取号单源：7 个 `number_field` 无编号对象补绑定或显式登记；11 个仅顶层 `numbering` 迁入 `document.numbering`；`inventory_reservation` 声明收敛 | `numbering` 0 violation；无「有 `number_field` 无编号声明」对象 |
| **B12** | 逆向/审批/删除/校验/动作 reason：posted 逆向声明全覆盖、17 个审批候选判定、26 对象 `deletion_policy`、校验规则显式 trigger、96 条 action reason | 各子项清单逐对象闭环；`platform_check --actions` reason WARN 0 |
| **B13** | 门禁增强与迁移验证：6 条盲区补校验/守卫测试；全新测试库验证 v580–v582 自动执行 | 新守卫测试通过；`platform_check` / `lint_metamodel --all` / `declaration_gate` 0；全新库 `bo_completeness --check` 0 ERROR |

**明确不做（本轮）**：PII 待产品确认项（地址快照、`user.email`、`audit_log.ip_address`、`supplier_tax_no` 等，维持 allowlist 待确认）；37 个 `ui_view_config` 缺失；行级数据权限；88 个存量对象 `states` 目录补齐；performance 域 WIP 本体（另见 §9）；不新造业务语义，只补齐/收敛已有声明。

**验证入口**（禁 pytest，L1）：`python d:\filework\test.py --file <测试文件>`；CLI：`python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`、`python -m meta.tools.lint_metamodel --all`、`python -m meta.tools.declaration_gate`、`python -m meta.core.bo_completeness --check`。

## 1. 二次扫描基线（2026-12-15）

| 检查 | 结果 |
|---|---|
| `lint_metamodel --all` | 全部子项 0 violation；`field-policies` 事实单据覆盖 36/78，42 个未覆盖；`numbering` 43 对象扫描 0 violation（但不校验 `number_field` 必须有编号） |
| `platform_check --schema --actions --policy --transitions --taxonomy` | ERROR 0；WARN 125 = actions `reason` 96 + taxonomy 29（`status_enum` 11、单据行 `transitions` 7、`configuration` 流/effects 6、`document` 缺失 4、`action_runtime` 1） |
| `declaration_gate` | YAML 声明错误 0；未登记消费者 0 |
| 种子完备性 | 临时基库副本手动应用 `v580`/`v581` 后 `bo_completeness --check` 0 ERROR / 1 WARN（`fulfillment_order` 豁免至 2027-03-31）；未应用迁移时 34 个种子 ERROR（见 B13） |
| 逐文件盘点 | 527 schema：`business_document` 78、`business_object` 57、`transactional` 32、`business_document_line` 66；已声明 `state_field_policies` 仅 13 个对象，有状态但无策略 252 个（其中开放通用 CRUD 227 个）；`deletion_policy` 缺失 26 个；`semantics.pii` 38 字段、失效 `sensitive` 残留 0 |

### 1.1 二轮 SSOT 与元数据模型驱动审视（2026-12-16）

| 检查 | 结果 |
|---|---|
| `platform_check --all`（全量机制） | 1032 问题：ERROR 386 / WARN 646；主要为 `table_const` 221 ERROR（服务硬编码表名，如 `retail_return_service` 12、`retail_transaction_service` 11、`employee_lifecycle_support` 9、`benefit_plan_service` 8）、`raw_sql` 79 ERROR、`raw_write` 12 ERROR、`db`/`seeds` 34/31 ERROR、`inline_time` 2 ERROR、`numeric_guard` 1 ERROR、`errors` 6 ERROR |
| SSOT 棘轮与边界守卫（22 项） | **3 失败**：`retail_return_service` 新增本地 `TRANSITIONS` 表（5>4）、`in_clause` 81>80（新文件 `retail_return_service.py`）、`retail_transaction_service._mark_voided` 裸写 `SET status`；其余 19 项通过 |
| 生成物一致性 | `specs/INDEX` ✅、`state_field_matrix` ✅（36/78）；`gen_capability_matrix.py --check` ❌（产物漂移 + loader S1） |
| 元数据完整性 | `case`/`payslip` 的 `state_field_policies` 引用状态未被 loader 识别（`[S1]`）；`shipment.org_scope.field=org_id` 对象无该字段；`contract.expired` 与 `rebate_contract_type.inactive` 终态仍有出边（`STATE_TERMINAL_OUTGOING`） |

**B8a 执行项（SSOT 止血，先于 B8）**：
1. `retail_return_service`：删除本地 `TRANSITIONS` 常量，改从 `retail_returns.yaml` 顶层 `transitions:`（经 `load_transitions()`）校验状态迁移；两处自拼 IN 占位符（`original_line_id IN (...)`、`id IN (...)`）改用 `meta.core.sql_predicates.in_clause`。
2. `retail_transaction_service._mark_voided`：改走 `state_action.apply_state`（对象 `retail_transaction`），`retail_transactions.yaml` 补 `void: posted → voided` 迁移声明；保留 CAS 失败返回 False 的幂等语义。
3. 元数据一致性：`case.yaml` / `payslip.yaml` 补顶层 `states:`（与 `status` 枚举对齐，修复 loader `[S1]`）；`shipment.yaml` 的 `org_scope` 按 chain(host=location) 语义移除无效 `field: org_id`；`contract.yaml` 的 `expired`、`rebate_contract_type.yaml` 的 `inactive` 从 `terminal` 改 `normal`（两者均有合法出边：续约/关闭、重新启用）。
4. 生成物与运行库：`bo_capability_matrix.yaml` 漂移记为**待 WIP 合入后重生成**（避免把未跟踪 performance schema 固化进产物，B13 处理）；临时库复验 `v580`/`v581` 应用后 `bo_completeness --check` 0 ERROR / 1 WARN。
5. 注意：全量 `--all` 中 `table_const/raw_sql/raw_write` 的 300+ ERROR 属跨域服务存量迁移（超出本 spec 范围），在 §10 风险中列为后续 SSOT 专项，不纳入本轮批量改写。

**B8a 出口**：SSOT 棘轮与边界守卫 22/22 通过；`gen_capability_matrix` 加载不再出现 `case`/`payslip` S1；`bo_completeness --check` 无 `org_scope` ERROR；retail 退货/交易服务测试通过；`lint_metamodel --all` 与常规 `platform_check` 5 项 0 violation/0 ERROR。

## 2. B8 状态字段策略覆盖

**问题**：一期 B4 只为 12 个事实单据补了 `state_field_policies`，当前仅 13 个对象有策略；事实单据覆盖 36/78，42 个未覆盖（清单由 `lint_metamodel --field-policies` 输出）。没有策略的单据在 `posted`/`approved`/`closed` 后仍可被通用写接口改编号、金额、往来方、行。

**改动**：
1. 为下列 36 个有状态未覆盖对象补 `state_field_policies`（模板同 B4，按对象实际状态与字段声明）；6 个仅声明 `business_date_field`、无状态字段的纯事实档案（`asset_task`、`equipment_installation`、`production_task`、`project_structure_baseline`、`transport_handover`、`warehouse_task`）不适用状态策略，在生成器覆盖分母中排除：

| 域分组 | 对象 |
|---|---|
| HCM / 门店（16） | `absence_request`、`attendance_exception_appeal`、`attendance_makeup_request`、`attendance_payroll_input`、`attendance_shift_swap`、`benefit_enrollment`、`benefit_enrollment_window`、`interview`、`offer`、`overtime_request`、`payroll_period`、`payroll_result_batch`、`piece_rate_record`、`promotion`、`recruiting_requisition`、`store_day_close` |
| 合同 / 供应商（8） | `contract_clause`、`contract_obligation`、`contract_revision`、`contract_template`、`contract_template_version`、`contract_version`、`supplier_form_template`、`supplier_form_template_version` |
| 履约 / 库存 / 任务 / 物流（11） | `automation_task`、`delivery`、`demand_allocation`、`inventory_reservation`、`signature_request`、`supplier_response`、`task_exception`、`task_group`、`transport_appointment`、`wave`、`work_plan_forecast` |
| 返利（1） | `rebate_contract_type` |

2. 策略口径：
   - `posting_state`（若有）与终态（`posted`/`approved`/`closed`/`fulfilled`/`cancelled`/`rejected`/`reversed`/`expired` 等按对象枚举）后：编号、日期、类型、往来方（客户/供应商/组织/员工）、金额/数量/单价、行引用锁定为 `readonly`；已取消/已关闭单禁止新增行或关键字段写入；
   - 状态字段本身沿用 `state_transition` 规则守卫，不重复锁死；
   - 与对象既有 inline `field_policies` 冲突时先按一期口径收敛到 `state_field_policies`，不得两套共存。
3. 剩余 227 个“有状态 + 开放通用 CRUD”的对象**不要求本轮全补**：本批输出按域筛选清单（优先 `business_document`/`business_object` 且有审批/过账/终态者），作为下一轮输入；不得以“未列入 42 清单”为由新增豁免。
4. 守卫：扩展 `meta/tests/architecture/` 状态字段策略守卫测试——`lint_metamodel --field-policies` 的未覆盖清单必须为空（5 个批处理/计提对象豁免已在 `STATE_FIELD_POLICY_EXEMPT` 登记，不得扩大）。

**验收**：`python -m meta.tools.lint_metamodel --field-policies` 0 violation、有状态事实单据覆盖 72/72（6 个无状态纯事实档案不参与）；（实现记录见 §11）不改变现有非锁定字段的写行为。

## 3. B9 状态机与分类残余

### 3.1 单据行存量 `transitions` / `action_runtime`

一期 B1 只清理了 `fulfillment_order_line`、`sales_order_billing_plan`、`purchase_contract_schedule`，其余单据行仍在基线豁免中：

| 对象 | 残余 | 处理 |
|---|---|---|
| `purchase_order_line`、`purchase_order_schedule`、`requisition_line`、`sales_order_line`、`sales_order_schedule`、`sales_quotation_line`、`service_request_line` | 顶层 `transitions` | 删除行级 `transitions`；若行状态由服务直接写 `status`，改为随头动作/服务维护并与抬头状态机对齐；同步清理行级 `rules[type=state_transition]` |
| `sales_quotation_line` | `action_runtime`（基线 WARN） | 删除行级 `action_runtime` 与行级动作，动作挂到抬头 `sales_quotation` |
| `fulfillment_order_line` | 11 条 `state_transition` 规则 + 旧式 `field_policies` | 一期末尾只删了 `transitions`/`action_runtime`；本批清理残余规则与旧 `field_policies`，确认行状态只经抬头履约动作迁移；若服务/测试确实依赖行级守卫，改为在抬头动作/服务层校验并登记理由，禁止恢复行级状态机 |

**注意**：改前先 `Grep` 行状态写入点、UI 动作、测试断言；高影响回归：采购订单/请购/销售订单/销售报价/服务请求/履约拣货-打包-发货，以及 `test_document_profile*`、状态机相关测试。

### 3.2 `process_instance` 分类与状态机口径

现状：`semantics.category: transactional`，但对象注释明确承载「审批 → 待生效 → 执行 → 失败/恢复」业务状态机，声明了 `state_field: state` 的多条 `rules[type=state_transition]` 与 approve/reject 动作；`platform_check --taxonomy` 因只检查顶层 `transitions` 未拦截（门禁盲区见 B13）。

- 处理：改 `semantics.category: business_object`（业务可见流程实例，非纯流水）；按 6+ 条规则补顶层 `transitions` 与 `document`（`state_field: state`、`number_field: process_no`、`business_date_field` 按实际字段）；同步审批/流程域回归与 HCM 流程测试。
- 若确认应作为单据进入通用单据流，则改 `business_document` 并补完整 `document` 画像；二选一但必须以 `--transitions`/`--taxonomy` 均无 WARN/ERROR 且流程域回归通过为准。

### 3.3 主数据 `status_enum` 基线清零（11 个对象）

`attribute_definition`、`batch`、`employee`、`handling_unit`、`item_structure`、`item`、`measuring_point`（`ACTIVE/INACTIVE` 大写）、`production_version`、`service_catalog_item`、`work_definition`、`work_plan`（`DRAFT/ACTIVE/INACTIVE` 大写）。

逐对象判定并执行（先查服务/种子/测试引用）：

| 类型 | 处理 |
|---|---|
| 纯启停主数据 | 归一为小写 `active/inactive`；同步服务常量/查询、seeds、测试断言；存量库附幂等归一迁移（大小写/`retired`→`inactive`） |
| 有真实业务生命周期（批次 `batch`、`handling_unit`、`item`/`item_structure`/`production_version`、`work_definition`/`work_plan`、`employee`） | 判定改归 `business_object`（保留状态枚举与流转）或在对象上拆分 `status`（启停）与 `lifecycle_status`（生命周期）；禁止用主数据 category 承载多态状态 |

若某对象经判定需保留现状，必须在本 spec §11 实施记录登记理由与到期日，且不得新增 baseline。出口：`platform_check --taxonomy` 的 `status_enum` 基线 WARN 清零。

### 3.4 `configuration` 流约束

- `configuration` 对象当前 transitions（`solve`/`invalidate`/`reopen`/`freeze`/`supersede` 等）超出 `business_config` 允许的 `draft→published→archived`，且缺 `effects: event`。
- 按对象语义二选一：若属于配置发布策略，收敛为 `draft→published→archived` 且每条迁移声明 `effects: [event]`；若属于业务对象的方案生命周期，改归 `business_object` 并补 `document` 画像。出口：`configuration` 相关 6 条 taxonomy WARN 清零。

### 3.5 B9 验收

- `python -m meta.tools.platform_check --taxonomy --transitions`：0 ERROR；`status_enum` / 单据行 `transitions` / `action_runtime` / `configuration` WARN 清零（确需保留者登记到期豁免，不新增 baseline）。
- 受影响域回归全部通过；不改业务状态流转结果，只收敛声明与入口。

## 4. B10 单据画像补齐

### 4.1 14 个 `business_document` 无 `document` 画像

`absence_certification`、`attendance_period_summary`、`attendance_schedule`、`background_check`、`cash_drawer_session`、`global_assignment`、`mobility_document`、`person_document`、`person_identification`、`retail_return`、`retail_transaction`、`store_receipt_note`、`store_shift`、`store_stock_clearance`

- 按实际字段补 `document`（`state_field` 必填；`number_field`/`business_date_field`/`document_type_field`/`line_object` 等按实际存在字段声明，参照 `sales_order.yaml`）。
- 对象若无状态字段：先判定是否需要状态机（应补状态枚举则按业务实际补；确属流水/汇总的改为 `transactional`/登记为投影对象并写入 §4.2 豁免名单，不得留在 `business_document` 下无 `document`）。
- 4 个已登记日志/投影对象维持不补：`hu_transaction`、`kb_article`、`measurement_record`、`workflow_run`。

### 4.2 4 个有 `state_transition` 但缺 `document`/`transitions` 的对象

`project`、`project_task`、`supplier_negotiation`、`task`（`platform_check --document` 基线 WARN）。

- 按各自 `rules[type=state_transition]` 的 `state_field` 补 `document.state_field` 与顶层 `transitions`（边与规则对齐），必要时补 `business_date_field`/`line_object`；`supplier_negotiation` 已有顶层 `approval`，补全后与审批链回归一起验证。
- 不得为消警告把对象类别改成不需状态机的类型（除非业务确认无状态流转并删除对应规则）。

### 4.3 B10 验收

- `python -m meta.tools.lint_metamodel --doc-flow` 0 violation；`platform_check --taxonomy` 的 4 条 `document` WARN 清零。
- 新增守卫：所有 `business_document` 必须声明 `document`（豁免名单集中在测试常量：4 个日志/投影对象，新增须评审）；新增对象不得静默落在名单外。
- `test_document_profile*` / `test_schema_migration_drift` 与相关域回归通过。

## 5. B11 取号声明单源

### 5.1 7 个 `document.number_field` 已声明但无编号绑定

`delivery`（`delivery_no`）、`promotion`（`number_field: code`）、`signature_request`（`request_no`）、`supplier_response`（`response_no`）、`task_group`（`group_no`）、`transport_appointment`（`appointment_no`）、`wave`（`wave_no`）。

- 逐对象先核对服务取号实现（`Grep` `DocumentNumberService` / 手写生成）：
  - 走统一取号的：补 `document.numbering`（`code`/`pattern`/`date_field`/`fallback_sequence_code`）与 `seeds.numbering`（如有种子要求），并新增幂等迁移 `v582` 播种对应 `number_sequences`（同时补 `test_b5_seed_closure` 类似断言，验证 `allocate_for` 格式）；
  - 领域自定义取号或确实不取号的：在 YAML 注释 + 本 spec 登记“自定义取号/不取号”理由，并确保 `number_field` 声明与运行时一致（如不取号则清空 `number_field` 或改走统一门面），不得保留“声明了 number_field 但运行时静默 fallback 旧格式”的状态。
- `promotion` 的 `document.number_field: code` 需复核是否为业务编号列（若 `code` 是枚举代码而非流水号，移除该 `number_field` 声明并改声明真实编号字段）。

### 5.2 11 个仍仅顶层 `numbering` 的对象迁入 `document.numbering`

`contract`、`inspection`、`inspection_plan`、`inventory_issue`、`purchase_contract`、`purchase_order`、`receipt`、`sales_contract`、`sales_order`、`sales_quotation`、`transfer_order`。

- 将顶层 `numbering` 迁入 `document.numbering`（保留 `document.number_field` 非空校验），删除顶层 `numbering`；确认 `resolve_document_numbering` 返回一致，`seeds.numbering` 与 `document.numbering` 字段一致，`test_numbering_declarations.CONSISTENT_OBJECTS` 守卫同步更新。
- `inventory_reservation` 顶层 `numbering` 与 `document.numbering` 分散声明（当前无重叠键，lint 放行）一并收敛为一处 `document.numbering`。

### 5.3 B11 验收

- `python -m meta.tools.lint_metamodel --numbering` 0 violation；`test_numbering_declarations.py` 扩展并通过；7 个对象取号测试或显式登记均闭环。
- 补守卫（B13 落地）：存在 `document.number_field` 时必须有 `document.numbering` 或在显式 `NO_NUMBERING` 注册表内，禁止静默 fallback。

## 6. B12 逆向、审批、删除、校验与动作 reason

### 6.1 `doc_effect` 逆向声明覆盖

含 `posted` 状态但无任何 `doc_effect` 的 3 个对象：`receipt_line`、`retail_return`、`retail_transaction`；以及仅以旧式 `doc_effect.faces/posting` 声明、无 `reversal: true` 或 `reversal_waiver` 的对象（`customer_invoice`、`inventory_adjustment`、`inventory_issue`、`receipt`、`shipment`、`transfer_order`、`vendor_invoice`）。

- 逐对象确认红冲承载：
  - 有冲销链路的补 `doc_effect.reversal` 声明（与既有 `reversal_orchestrator` / 域服务一致）；
  - 由其他单据/父单/调整单承接或批处理日志的补 `reversal: false` + `reversal_waiver`（`reason`，必要时 `delegated_to`），口径参照 `delivery` / `inventory_count` / `transfer_shipment` / `rebate_settlement_run`；
  - `receipt_line` 若确认行对象不承载过账，应调整其 `posted` 状态/类别或按行随头登记 waiver。
- `rebate_accrual`、`rebate_settlement`、`grir_accrual_run` 等编排器驱动对象沿用既有 `doc_effect.reversal` 与 `ORCHESTRATOR_ONLY_REVERSAL` 登记，不重复造声明。
- 守卫（B13）：凡对象声明 `posted` 状态或 `document.posting_state`，必须有 `doc_effect.reversal: true`（块或布尔）或 `reversal: false` + `reversal_waiver`，否则 `lint_metamodel --doc-flow` 报错。

### 6.2 审批声明判定（17 个候选）

存在 approve/reject/submit 类动作或 `approval_*` 字段但无顶层 `approval` 的对象：

`benefit_enrollment`、`change_request`、`contract_revision`、`contract_version`、`customer_invoice`、`engineering_change`、`quality_plan`（对象 id 须核对）、`inventory_count`、`process_instance`、`rate_table`、`rebate_contract`、`supplier_form_response`、`supplier_response`、`task`、`vendor_invoice`、`offer_revisions`、`time_entry`（已登记豁免）。

- 逐对象判定并在本 spec §11 登记结论：
  - 接入通用审批引擎：按 `supplier_negotiation` 模板补顶层 `approval`（`table`、`title_field`、状态/决策映射、`amount_fields` 仅引用真实字段）+ `seeds.approval` 策略 + 审批链路测试；
  - 自定义审批/仅借动作名（如 `submit` 是提交而非审批、`withdraw` 是撤回）：在 YAML 注释并登记豁免理由，不补 `approval`；
  - `time_entry.approval_status` 维持 HCM 外部同步豁免。
- 出口：17 个候选全部有结论（补声明或登记豁免），不留“悬空候选”。

### 6.3 `deletion_policy` 补齐（26 个对象）

`carrier_capability`、`cash_drawer_session`、`change_request_line`、`delivery_slot`、`demand_trace_link`、`document_hu_link`、`document_serial_link`、`fulfillment_pickup_line`、`handling_unit_item`、`inventory_quota_ledger`、`inventory_transaction`、`item_listing`、`production_task_output`、`promotion`、`retail_payment`、`retail_return`、`retail_transaction`、`serial_transaction`、`store_calendar`、`store_day_close`、`store_profile`、`store_receipt_note`、`store_shift`、`store_stock_clearance`、`task`、`wave_line`。

- 默认 `deletion_policy: {mode: restrict, restrict_on: [], cascade_delete: []}`；子表/行/关联表按真实外键声明 `cascade_delete` 或 `restrict_on`，随父删除的写明父对象/外键；不凭猜测填表名。
- 权限配置/测试对象维持既有审计关闭结论（`permission_resource`、`permission_resource_inheritance`、`permission_set_dimension_scopes`、`signature_event`、`test_table`）。
- 守卫：业务单据/交易/业务对象必须有 `deletion_policy`；行/关联对象可登记“随父删除”名单（不得扩大）。

### 6.4 校验规则声明规范

- 现有 7 个声明对象（`contract`、`contract_revision`、`contract_template_version`、`contract_version`、`relationship`、`sales_order`、`vendor_invoice_line`）的执行链已覆盖：无 `triggers` 的规则按 `before_save` 执行，`manual` 规则由寄售守卫显式调用（已有 B5 测试）。
- 本轮规范：所有 `rules[type=validation]` 必须显式声明 `triggers`（`before_save` 或 `manual`），`manual` 必须登记调用方；`relationship.source_not_equal_target` 补 `triggers: [before_save]` 并补执行测试；`trigger` 非法值纳入 lint 校验。
- 其余域的业务不变量（跨字段/跨行）不在本轮凭猜测铺开，由域 spec 按需新增；新增规则必须同步执行覆盖测试。

### 6.5 动作 `reason` 收尾（96 条 WARN）

- `platform_check --actions` 报 96 条“带 handler 的动作未说明为何不能通用执行”（基线豁免）。按域分批：纯状态切换动作删除 handler 交给通用执行器；其他动作在 YAML 动作声明补 `reason`。
- 出口：reason WARN 0（基线只减不增）；`platform_check --actions` 0 violation。

### 6.6 B12 验收

- 6.1 对象全部有 `reversal` 或 `reversal_waiver`（逐对象表见 §11）；6.2 候选清单 17/17 判定；6.3 26 对象补策略；6.4 trigger 规范化通过；6.5 reason WARN 0。
- 相关回归：销售/采购/库存/履约/财务开票/合同/审批/删除权限测试；涉及动作声明或 UI 按钮变化时跑对应前端 vitest。

## 7. B13 门禁增强与迁移验证

### 7.1 6 条盲区补门禁/守卫

| # | 盲区 | 落地 |
|---|---|---|
| 1 | `lint_metamodel --numbering` 不校验“有 `number_field` 必须有编号” | 增加校验：`document.number_field` 非空时必须存在 `document.numbering` 或在显式 `NO_NUMBERING` 注册表（7 个已登记不取号对象保持），否则违规 |
| 2 | `platform_check --taxonomy` 的 `forbid_transitions` 只看顶层 `transitions` | 检查 `rules[type=state_transition]`：`transactional`/`fact`/`business_document_line`/`relationship` 出现即 ERROR；`document_header` 有 state_transition 但缺 `document.state_field` 或顶层 `transitions` 由 WARN 升 ERROR（先清 B9/B10 缺口再切换） |
| 3 | `lint_metamodel --field-policies` 只算比值 | 未覆盖清单必须为空（除 `STATE_FIELD_POLICY_EXEMPT` 5 个批处理/计提对象），不再允许“36/78 通过” |
| 4 | `doc-flow` 不要求 `business_document` 有 `document` | 新增文档完整性守卫：`business_document` 必须有 `document`，4 个日志/投影对象在测试常量注册 |
| 5 | posted 单据无逆向声明不被拦截 | `--doc-flow` 校验：有 `posted` 状态或 `posting_state` 的对象必须 `reversal: true` 或 `reversal: false` + `reversal_waiver` |
| 6 | `approval`/`validation`/`deletion_policy` 无完备性检查 | 架构守卫测试：`rules[type=validation]` 必须显式 `triggers` 且有执行覆盖/调用方登记；`business_document`/`business_object`/`transactional` 必须有 `deletion_policy`（行/关联表登记随父删除）；审批候选由守卫输出清单，新增需登记决定 |

守卫测试文件建议：`meta/tests/architecture/test_domain_rule_config_guards.py`（或分拆到既有 PII/编号/字段策略守卫文件），与 `lint_metamodel` / `platform_check` 共用判定函数，避免两份口径。

### 7.2 迁移执行链验证

- 现状：未应用 `v580`/`v581` 的 `test_temp/base_test.db` 副本 `bo_completeness --check` 报 34 个种子 ERROR（retail 8 权限、supplier-sourcing 菜单、7 个序列、YAML 声明权限等）；手工应用两迁移后 0 ERROR / 1 WARN。
- 处理：在**全新临时测试库**（不手工执行脚本）走标准迁移发现/执行链，验证 `v580`、`v581`（及 B11 新增 `v582`）会被自动执行；若未自动执行，修正迁移注册/发现逻辑（不得手写数据库）。随后确认 `bo_completeness --check` 0 ERROR / WARN 仅 `fulfillment_order` 豁免。

### 7.3 B13 验收

- `python -m meta.tools.lint_metamodel --all`：0 violation；`python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`：0 ERROR、0 WARN（或仅剩 §11 登记的到期豁免且不新增）；`declaration_gate` 0/0。
- 新守卫在缺口回滚时能失败（对每条守卫做一次反向验证：人为构造/回退到缺口状态会报错）。
- 全新测试库种子完备性 0 ERROR。

## 8. 最终验收清单

1. `platform_check` 全量：ERROR 0，WARN 0（或仅显式登记到期项，数量只减不增）。
2. `lint_metamodel --all`：0 violation；field-policies 覆盖 78/78（豁免 5 个）；doc-flow 0；numbering 0。
3. `declaration_gate`：YAML 声明错误 0、未登记消费者 0。
4. 全新测试库 `bo_completeness --check`：0 ERROR，WARN 仅 `fulfillment_order` 豁免。
5. 守卫与回归：`meta/tests/architecture/`（新增 6 条守卫测试）、文档号/取号、状态字段策略、PII、受影响的 HCM/零售/采购/销售/履约/库存/合同/任务域测试通过；前端相关 vitest 通过。
6. 本 spec §11 实施记录逐批回填 commit hash 与验证结果；`docs/specs/INDEX.md` 同步。

## 9. 并行 WIP 边界（不纳入本 spec 提交）

performance 域 13 个未跟踪 schema（`performance_*`、`goal`、`calibration_*`、`rating_scale*`）正在并行开发：

- 其中 8 个有顶层 `transitions` 但无 `state_transition` 规则：`calibration_session`、`goal`、`performance_cycle`、`performance_feedback`、`performance_review`、`performance_review_participant`、`performance_template`、`rating_scale`；
- 13 个均无 `state_field_policies`，且未做 PII/敏感字段判定；
- 处理：本 spec 任何批次不得修改/提交这些文件；由 performance 域在其自身 spec/批次中补齐，并在其落地后跑本 spec 新增守卫（B13）确认不引入违规。

## 10. 风险与回滚

- **状态枚举/分类变更**（B9）：影响 service 常量、seeds、枚举保护、租户推断与导航；改前 grep 引用，数据归一迁移幂等可逆，域回归一次跑完；出错按对象单独回退迁移与 YAML。
- **行状态机迁移与动作删除**（B9/B12）：可能影响前端行按钮与事件订阅；先梳理 UI/API 引用，动作挂到抬头后跑 E2E/服务测试，再删声明。
- **删除策略与审批接入**（B12）：`restrict` 可能拦截既有删除路径，需按真实外键核对子表后声明；审批接入仅改声明与种子，不改既有决策状态机。
- **门禁升级**（B13）：先用守卫清账再切 ERROR，避免“守卫上线即全红”；每条守卫配反向失败验证。
- **回滚**：每批单独 commit（显式 pathspec），`git revert <hash>`；不混入并行 WIP；数据迁移脚本保留 rollback 段。

## 11. 实施记录

| 批次 | 提交 | 验证结果 |
|---|---|---|
| B8a | `3be7c5e8` | ✅ SSOT 棘轮/边界 22/22；retail_transaction 27/27、return/approval 服务回归通过（`test_create_cross_store_requires_switch` 为基线种子重复参数行导致的既有失败，非本批引入）；loader 无 case/payslip S1；临时库 `v580/v581` 后 `bo_completeness` 0 ERROR/1 WARN；`lint_metamodel --all` & 常规 platform_check 0 violation/0 ERROR；`gen_capability_matrix --check` 仅剩漂移（待 WIP 合入后重生成） |
| B8 | `4a67ccb5` | ✅ `lint_metamodel --all` 0 violation（field-policies 覆盖 72/72、73 对象已声明）；`declaration_gate` 0/0；`test_state_field_policy_all` 18 passed/16 skipped（quarantine）；`gen_state_field_matrix` version `637a28faea49`；`gen_capability_matrix --check` 无 loader S1（仅剩产物漂移待 WIP 后重生成） |
| B9 | `e2502e63` + `a7d6a11c`（部分） | ✅ 3.2 `process_instance` 改 `business_object` + `document`/`states` 13 态/`transitions` 13 条/`state_field_policies`（`test_process_instance_service` 8/8）；✅ 3.4 `configuration` 归 `business_object` + `document`/`states`/策略（`test_configuration_api` 26/26；taxonomy WARN 125→119，消除 6 条 config 流告警）；`lint_metamodel --all` 0 violation（覆盖 **74/74**）；`declaration_gate` 0/0；`gen_capability_matrix --check` 无 loader S1（仅产物漂移）。⏳ 待续：3.1 七个单据行状态机/action_runtime 清理及动作迁抬头；3.3 11 个主数据 `status_enum` 基线；另 6.4 `relationship` 校验已补 `triggers: [before_save]` |
| B9.1 | `4af329c6` | ✅ 3.1：7 个单据行删除顶层 `transitions` 并清理行级 `state_transition` 规则/`action_runtime`（动作迁抬头）；`fulfillment_order_line` 残余规则与旧式 `field_policies` 清理，行状态随抬头动作维护；采购/请购/销售/报价/服务请求/履约相关回归通过 |
| B9.3 | `b7ac2402` | ✅ 3.3：11 个主数据 `status_enum` 基线清零（纯启停归一为小写 `active/inactive`，生命周期对象改归业务对象并补 `states`/`state_field_policies`）；`v582__measuring_point_status_normalize.py` 幂等归一迁移；`platform_check --taxonomy` 相关 WARN 清零 |
| B10 | `9264253c` | ✅ 14 个 `business_document` 补 `document` 画像，4 个有 `state_transition` 缺画像对象收口（`doc-flow` 0 violation）；14 个 schema 顶层 `states:` 与 `status` 枚举对齐（修复 loader `[S1]`，540 yaml 全量加载 0 错误） |
| B11 | `b8f82329` | ✅ `numbering` 单源：7 个有 `number_field` 无编号对象补绑定或显式登记，11 个仅顶层 `numbering` 迁入 `document.numbering`，`inventory_reservation` 声明收敛，`wave` 统一取号；`numbering` 0 violation；`v583` 取号迁移随批落地 |
| B12 | `ec68597a` + `8221f651` | ✅ 6.3：25 个对象补 `deletion_policy`（默认 `mode: restrict`；`task` 因并行 WIP 未动）；6.4：`relationship.source_not_equal_target` 补 `triggers: [before_save]`；6.1/6.2：17 个审批候选判定、4 对象 `validations` 显式 trigger；6.5：95 条 action `reason` 收敛 + `receipt_line` waiver；6.6：`doc_effect` 修复（`v582__b12_decl_cleanup.py`）；`platform_check --actions` reason WARN 0 |
| B13 | `c26f2c4b` | ✅ 6 类盲区守卫固化于 `meta/tests/architecture/test_domain_rule_config_guards.py`（numbering/taxonomy/field-policies/doc-flow/validation triggers/deletion_policy/approval registry，13 个用例含 synthetic 反向失败验证）；`lint_metamodel --all` 0 violation（533 schema 扫描）、`platform_check` ERROR 0（仅 1 条 `task` 并行 WIP WARN）、`declaration_gate` 0/0；定向回归 6 文件 **100 passed**；`bo_capability_matrix.yaml` 按 tracked schema 重生成（514 对象，`--check` 匹配）；全新临时库 `v580–v584` 自动执行并记录（`v584__b13_seed_closure.py` 补种 20 权限 + 4 菜单；`v582` 修复 lowercase `DEFAULT 'active'` 误判正则；`bo_completeness._check_org_scope` 支持 `mode: chain` host 校验）→ `bo_completeness --check` **0 ERROR / 1 WARN**（仅 `fulfillment_order` 豁免至 2027-03-31）。注：新守卫文件 66s 未登记 duration baseline（PERF-GATE 仅提示，不改基线） |
