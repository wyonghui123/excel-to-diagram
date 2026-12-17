# 能力缺口细化与补充计划（2026-12-17）

> 依据：`meta/generated/bo_capability_matrix.yaml`（version=8ef5b9de8210，548 对象 / 15 archetype）
> 基线配置：`meta/config/bo_capability_baseline.yaml`
> 目标：把「expected 缺口」按成因拆清，区分**真欠账**与**基线过宽/语义不适用**，分阶段补齐且不臆造声明。

## 1. 缺口总览

| 指标 | 数值 |
|---|---|
| required 覆盖 | 480/480（缺口 0） |
| expected 覆盖 | 165/304（waived 6，missing 133） |
| expected 缺口构成 | state_machine 34 · numbering 75 · revision 20 · audit 4 |
| posting 但未达 reversible | 15（doc_flow 缺失 14，其中 4 个同时缺 reversal；receipt_line 为行对象误计 1） |

> 说明：`business_document_line` 基线已把 reversible 标为 `not_applicable`，但矩阵逐对象仍计算了 `receipt_line`，需在工具侧按 archetype 过滤派生能力的缺口口径（见 Phase 0）。

## 2. 细化分类与处置

### 2.1 state_machine 缺口（34）

**A1 有「状态」字段但未声明状态机（14）→ 真欠账，补声明**

`allocation_result`、`benefit_enrollment_dependent`、`calc_result`、`engagement`、`external_work_order`、`external_worker_asset`、`gig_assignment`、`internal_opportunity`、`journey`、`journey_task`、`kb_article`、`security_access`、`social_insurance_city`、`timesheet`

- 处置：补 `states` / `transitions` / `document.state_field`（或 `requires_state_machine` + `rules.state_transition`）。
- 其中 `external_work_order`、`external_worker_asset`、`journey_task` 带 `parent_object`：先确认状态是独立流转还是随父单联动；随父则改为对象级 `not_applicable`。
- `kb_article` 已声明 `numbering`，状态字段为内容审核状态，可优先补。

**A2 无状态字段的子明细（4）→ 对象级 not_applicable（随父）**

`interview_participants`、`offer_revisions`、`payroll_result_line`、`retail_payment`

- 处置：在基线配置登记 `not_applicable_objects`（语义不适用），不计 expected 缺口。

**A3 无状态字段且非子明细（16）→ 逐对象判定**

- 候选「事实/结果/事件/流水」（11），倾向登记 not_applicable 或 waiver：
  `adjustment`、`attendance_punch_record`、`benefit_contribution`、`calc_detail`、`cumulative_usage`、`device_event`、`equipment_downtime`、`hu_transaction`、`measurement_record`、`overtime_record`、`workflow_run`
- 疑似流程单据（5），需确认是否补状态机或降级为记录：
  `classification_review`、`external_worker_invoice`、`job_application`、`piece_rate_warning`、`sales_quotation_conversion`

### 2.2 numbering 缺口（75）

**B1 已声明 `document.number_field`、由服务层取号（5）→ 登记 service_managed_exceptions**

`delivery`、`signature_request`、`supplier_response`、`task_group`、`transport_appointment`

- 现状：对应服务层取号（`shipment_service.allocate_delivery_no`、signature service、`supplier_response_service`、`task_group_service`、`transport_appointment_service`），未走 `DocumentNumberService` 的声明式取号。
- 处置：先登记为服务层自管能力例外（单列 `service_managed`，不计 missing）；中期在服务层迁移到 `DocumentNumberService` 后补顶层 `numbering`。

**B2 有自有「单号/编号」字段但无 `numbering` 声明（12）→ 补声明或登记例外**

`classification_review`、`equipment_downtime`、`external_work_order`、`external_worker_asset`、`gig_assignment`、`internal_opportunity`、`journey`、`mobility_document`、`person_document`、`retail_return`、`security_access`、`timesheet`

- 处置：确认取号来源；统一取号者补顶层 `numbering`，服务层自取者登记 `service_managed_exceptions`。
- `person_document` / `mobility_document` 带父对象，先确认编号是否全局唯一。

**B3 有 document 配置、无编号字段（35）→ 基线过宽，按类别降级/豁免**

`absence_certification`、`absence_request`、`asset_task`、`attendance_exception_appeal`、`attendance_makeup_request`、`attendance_payroll_input`、`attendance_period_summary`、`attendance_schedule`、`attendance_shift_swap`、`background_check`、`benefit_enrollment`、`benefit_enrollment_window`、`cash_drawer_session`、`change_request`、`demand_allocation`、`equipment_installation`、`global_assignment`、`interview`、`overtime_request`、`payroll_period`、`payroll_result_batch`、`person_identification`、`piece_rate_record`、`production_task`、`project_structure_baseline`、`promotion`、`retail_transaction`、`store_day_close`、`store_receipt_note`、`store_shift`、`store_stock_clearance`、`task_exception`、`transport_handover`、`warehouse_task`、`work_plan_forecast`

- 处置：这些多为审批/排班/任务/盘点/快照类单据，业务上不要求自动编号。建议把 `business_document.numbering` 从 `expected` 下调为 `optional`，仅对「订单/收发货/发票/库存调整/合同/付款」等核心单据保留 expected（通过新增对象级/子类覆盖实现，避免一刀切）。

**B4 无 document 配置、无编号字段（23）→ 对象级 not_applicable**

`adjustment`、`allocation_result`、`attendance_punch_record`、`benefit_contribution`、`benefit_enrollment_dependent`、`calc_detail`、`calc_result`、`cumulative_usage`、`device_event`、`engagement`、`external_worker_invoice`、`hu_transaction`、`interview_participants`、`journey_task`、`measurement_record`、`offer_revisions`、`overtime_record`、`payroll_result_line`、`piece_rate_warning`、`retail_payment`、`sales_quotation_conversion`、`social_insurance_city`、`workflow_run`

- 处置：登记对象级 `not_applicable_objects`（与 waiver 区分：这是语义不适用，不是欠账豁免）。

### 2.3 revision 缺口（20，均为 business_config）

对象：`batch_selection_policy`、`config_rule`、`config_rule_term`、`configuration_component`、`configuration_value`、`contract_clause_rule`、`contract_template_clause`、`control_parameter_value`、`fulfillment_routing_rule`、`fulfillment_source_profile`、`inventory_allocation_rule`、`pack_spec`、`piece_rate_rule`、`piece_rate_rule_tier`、`stock_segment_stocking_policy`、`task_kind_profile`、`task_template`、`transport_mode`、`wave_template`、`workflow`

- 现状：均未声明 `revision_policy` / 显式 `document.version_field`。
- 处置：先确认平台配置变更是否需要版本化审计（变更留痕/并发控制）。
  - 需要：在配置基类统一提供 revision 能力并批量补 `revision_policy`；
  - 不需要（静态规则/只读模板）：把 `business_config.revision` 从 `expected` 下调为 `optional`，并在基线注释说明理由。

### 2.4 audit 缺口（4）

`signature_event`（auxiliary）、`permission_resource`、`permission_resource_inheritance`、`permission_set_dimension_scopes`（security_entity）

- 处置：核实是否为系统/派生/只追加表；是则登记对象级 `not_applicable_objects`，否则补 `audit.enabled: true`。

### 2.5 reversible 缺口（15 个 posting 对象）

| 缺失前置 | 对象 | 处置 |
|---|---|---|
| 仅缺 `doc_flow`（10） | `consignment_consumption`、`grir_accrual_run`、`inventory_adjustment`、`inventory_count`、`purchase_order`、`rebate_accrual`、`rebate_settlement`、`sales_quotation`、`transfer_shipment`、`vendor_invoice` | 按域补 `doc_flow.pools` 注册（采购/销售/库存/应付/返利/寄售），补完后矩阵自动转绿 |
| 缺 `reversal` + `doc_flow`（4） | `delivery`、`rebate_settlement_run`、`retail_return`、`retail_transaction` | 先确认是否允许红字冲销；需要则补 `doc_effect.reversal` 与 doc_flow，不需要则登记对象级 not_applicable |
| 仅缺 `reversal`（1） | `receipt_line` | 行对象，reversal 已豁免给单头；基线口径下不应计缺口（工具侧按 archetype 过滤） |

## 3. 工具/配置补充（Phase 0 前置）

1. `bo_capability_baseline.yaml` 新增 `not_applicable_objects`（对象 → 能力 → 理由），与 `waivers` 区分：前者语义不适用（不计 total/missing），后者是 expected 缺口的显式豁免（保留在 waived）。
2. `gen_capability_matrix.py` 的缺口计算接入 `service_managed_exceptions`：单列 `service_managed` 计数并从 `missing` 排除，保留理由；`waived_objects` 保持只读审计信息。
3. 派生能力 `reversible` 的缺口口径按 archetype 基线过滤：`not_applicable` 的 archetype（如 `business_document_line`）不进入缺口清单。
4. `gaps` 输出补充 `gap_details`（对象 → 能力 → 缺失前置/分类），便于后续自动化分派。

## 4. 分阶段执行计划

### Phase 0 — 口径校准（不改业务语义）

- 扩展基线配置与生成器（第 3 节 1–4 项）。
- 登记已确认的语义不适用项：A2 4 个、A3 中确认的事件/结果类、B4 23 个、audit 4 个（若确认系统表）。
- 登记 B1 5 个为 `service_managed_exceptions`；B3 35 个随基线下调一并消解。
- 验收：`python -m meta.tools.gen_capability_matrix` 生成，`--check --strict` 通过；核对缺口数只剩真欠账（预计 A1 14 + B2 12 + 部分 A3 + reversible 14 + revision 视决策）。

### Phase 1 — 低风险声明补齐

- A1 14 个补状态机声明（先做无 parent 的 11 个；带 parent 的 3 个确认独立/随父）。
- B2 12 个补 `numbering` 或登记服务层例外。
- 逐对象改 YAML 后跑 loader/lint 与对应服务测试，避免声明与运行期状态值不一致。
- 验收：矩阵 `--check --strict`；相关单测通过。

### Phase 2 — 领域语义补齐

- reversible：按域补 `doc_flow.pools`（10 个），确认并处置 4 个 reversal+doc_flow 候选。
- revision：确认配置版本化策略后批量补或下调基线。
- 每域一批提交/验证，优先主链：采购（`purchase_order`、`vendor_invoice`）→ 销售（`sales_quotation`）→ 库存（`inventory_adjustment`、`inventory_count`、`transfer_shipment`）→ 应付/返利（`grir_accrual_run`、`rebate_accrual`、`rebate_settlement`）→ 寄售/零售（`consignment_consumption`、`delivery`、`retail_return`、`retail_transaction`、`rebate_settlement_run`）。

### Phase 3 — 收尾与固化

- 更新基线配置注释与相关 spec/文档说明（口径变更需可追溯）。
- 重新生成 `meta/generated/bo_capability_matrix.yaml`，`--check --strict` 通过。
- 运行相关测试（`test_bo_semantics_derivation.py`、`test_bo_capabilities.py`、`test_capability_layer_lint.py`）。
- 记录最终覆盖率与剩余例外清单。

## 5. 执行进度（2026-12-17）

- **Phase 0 已完成**
  - 基线配置新增 `not_applicable_objects`（A2 4 个、A3 候选 11 个、B3 35 个、B4 23 个、audit 4 个）；`service_managed_exceptions` 登记 B1 5 个服务层取号，`customer_invoice` 例外键归一到能力名 `posting`。
  - 生成器接入对象级 NA（不计 total/missing）、`service_managed` 单列且计入 satisfied 覆盖率、`gap_details` 输出；`--check` 校验新增配置合法性（未知对象/能力、缺理由、NA 与已启用冲突）。
  - 重新生成矩阵（version=76fd15eadda6）：required 480/480，expected 170/226（missing 50 = state_machine 19 · numbering 11 · revision 20，service_managed 5，waived 6）。
  - 测试：`test_bo_semantics_derivation.py` 通过（新增 Phase 0 效应断言）。
- **Phase 1 已完成**
  - 配置侧（Phase 0 + Phase 1）：
    - 19 个状态机缺口对象已逐对象核查：A 补声明 10（engagement/external_work_order/external_worker_asset/gig_assignment/internal_opportunity/journey/journey_task/security_access/timesheet/external_worker_invoice）；B `service_managed_exceptions` 2（kb_article 服务 `_require_status` 守卫、job_application stage CAS）；C `not_applicable_objects` 7（allocation_result、calc_result、benefit_enrollment_dependent、classification_review、piece_rate_warning、sales_quotation_conversion、social_insurance_city）。
    - 11 个编号缺口对象已核查：A 补声明 5（classification_review/external_work_order/external_worker_asset/security_access/timesheet）；B `service_managed_exceptions` 5（gig_assignment、internal_opportunity、journey、person_document、retail_return）；C NA 1（mobility_document，外部来号）。
  - 声明补齐（2026-12-17 本轮）：
    - 状态机 A 类 10 个 schema 追加 `states:`（category 仅 initial/normal/terminal；不追加 transitions / document.state_field / requires_state_machine，遵循 21 个既有「仅 states」先例，避免启用运行期 state_machine_guard 与 field_policies 覆盖矩阵副作用）：engagement（status，draft→…→completed/terminated）、external_work_order（status）、external_worker_asset（status）、security_access（status）、timesheet（status）、gig_assignment（status）、internal_opportunity（status）、journey（status）、journey_task（status）、external_worker_invoice（match_status：unmatched/matched/variance/approved）。
    - 编号 A 类 5 个 schema 补顶层 `numbering` + `seeds.numbering`：classification_review（CR/review_no/review_date）、external_work_order（EWO/work_order_no/start_date）、external_worker_asset（EWA/issue_no/issued_at）、security_access（ACC/access_no/granted_at）、timesheet（TS/timesheet_no/period_start）；新增迁移 `v601__hcm_external_worker_numbering.py` 幂等播种 number_sequences（迁移号避开并发会话已占用的 v599/v600）。
    - 同步更新 `test_bo_semantics_derivation.py` 的 Phase 1 断言（service_managed=10、numbering 49/49、state_machine 81/87、gap_details 为空、allocation_result 已 NA）。
  - 验证：矩阵（含并发会话已合入的 5 个 skill schema，553 对象）version=30b2671e4cee / required 485/485，`--check --strict` 通过；`test_bo_semantics_derivation.py` 10 passed；`test_numbering_declarations.py` 12 passed；`test_state_transition_parity.py` 失败项均为无关存量对象（calibration_session/goal/performance_*/process_instance 等无 state_transition 规则），不涉及本轮 10 个对象。
- **Phase 2 已完成（语义核定后以基线例外处置，不臆造 doc_flow 源池）**
  - reversible 15 个缺口逐对象核定：现有 14 个 `doc_flow.pools` 声明对象全部是 doc_flow 规则的 source_bo；本批 10 个对象均为目标侧/非 doc_flow 文档/冲销走反向单或声明原语（inventory_adjustment/inventory_count 属 `doc_flow_reconcile._NON_DOC_FLOW_DOC_TYPES`，sales_quotation 注释明确不注册 doc_flow，vendor_invoice 行是规则 target_bo 且红字由 red_ink_edge 回冲来源边，transfer_shipment 委派 transfer_order，rebate_* 由 rebate_actions 反向单/台账迁移），补 `doc_flow.pools` 会臆造不存在的源池。
  - 4 个 reversal+doc_flow 候选（delivery/rebate_settlement_run/retail_return/retail_transaction）与 receipt_line 均已有 `doc_effect.reversal=false + reversal_waiver`（冲销由反向单/父单承接）；连同上述 10 个共 15 个对象在 `not_applicable_objects` 登记 `reversible` 理由（显式披露，非静默降级）。
  - revision 20 个 `business_config`：全部为规则/模板/参数/工作流静态配置，无 revision_no 字段与版本化需求（变更审计由 audit 承担），`business_config.revision` 由 expected 下调为 optional 并注释理由。
  - 验证：矩阵（553 对象）version=30b2671e4cee，required 485/485，expected 198 项（met 180 + service_managed 12 + waived 6，missing 0，覆盖率 192/198（waived 6 单列））；`--check --strict` 通过。
- **Phase 3 已完成**：
  - `test_bo_semantics_derivation.py` 已补充 Phase 2 基线断言（expected missing=0、business_config.revision=optional、reversible NA 对象集合），10 passed。
  - v601 迁移临时库 `migrate → 重复 migrate → verify → rollback` 全部通过（5 条序列 CR/EWO/EWA/ACC/TS，幂等 SKIP，rollback 后清零）。
  - HCM 相关服务回归通过：test_external_document_number（8 passed）、test_external_worker_account（23 passed）、test_gig_opportunity_service（9 passed）、test_journey_service（7 passed）。
  - 临时扫描脚本已清理。

## 6. 约束与风险

- 不批量臆造声明：所有 `states/transitions`、`numbering`、`doc_flow` 必须与运行期服务/守卫实际行为一致；不确定项先登记例外并写明理由。
- `service_managed_exceptions` 与 `not_applicable_objects` 仅作只读审计，不改变运行期判定。
- main 工作区存在他人未提交改动，本计划实施时不得触碰/暂存他人文件，未获 PM 授权不提交。
- 每批改动后必须用生成器 `--check --strict` 与相关测试取证，不只看退出码。

## 7. 证据索引与收尾四清单（2026-12-17 复盘固化）

### 7.1 每条缺口处置的证据来源

| 处置项 | 证据来源 |
|---|---|
| 状态机 A 类 10 个 → 仅追加 `states` | 21 个既有“仅 states 无 transitions”schema 先例；`yaml_loader.py` states 校验；`test_state_transition_parity.py` 双轨约束；避免启用运行时 `state_machine_guard`/field_policies 副作用 |
| 编号 A 类 5 个 → `numbering` + `seeds.numbering` + v601 序列 | `test_numbering_declarations.py`；`DocumentNumberService._read_numbering`/`bo_completeness._derive_numbering` 读取路径；v583/v596 迁移先例；migration 目录 max+1 探测（v599/v600 已被并发会话占用） |
| reversible 10 个 doc_flow 缺口 + 4 个 reversal 候选 + receipt_line → NA | 14 个既有 `doc_flow.pools` 对象均为规则 `source_bo`；`doc_flow_reconcile._NON_DOC_FLOW_DOC_TYPES`；`sales_quotation.yaml` 注释；`REVERSAL_PROFILES` / `ORCHESTRATOR_ONLY_REVERSAL`；各 schema `reversal_waiver` |
| business_config revision 20 个 → optional | 20 对象均为静态规则/模板/参数定义、无 revision_no 字段；全库仅 items/sales_order 声明 `revision_policy` |

**后续计划硬性要求**：每条缺口处置必须先写“证据来源”列，无代码/规则表/schema 先例证据不得动手。

### 7.2 收尾四清单（本任务）

- **已验证**：`gen_capability_matrix --check --strict`（553 对象 version=30b2671e4cee，required 485/485，expected 198：met 180 + service_managed 12 + waived 6 + missing 0）；`test_bo_semantics_derivation.py` 10 passed；`test_numbering_declarations.py` 12 passed；v601 临时库三件套通过；HCM 4 个服务测试文件共 47 passed。
- **未验证**：`test_state_transition_parity.py` 改动前基线未留存（本次失败项为 calibration_session/goal/performance_*/process_instance/fulfillment_order_line/rating_scale/retail_* 等存量无关对象，未定位到本任务对象）；states 仅声明未启用运行期状态守卫（运行时行为未改变，也未新增验证）。
- **已知例外**：A 类 10 个状态机为声明覆盖（`states` only）非运行期强制；15 个 reversible 对象经 `not_applicable_objects` 显式豁免；20 个 business_config 的 revision 下调 optional。
- **工具/口径债**：矩阵 `state_machine` 对 states-only 即判 met；矩阵 `posting` 对仅含 `reversal_waiver` 的 `doc_effect` 也判 enabled；矩阵 `reversible` 仅检查源池不识别目标侧 doc_flow（如 vendor_invoice）。以上应先加 `declaration_only/runtime_enforced` 标记，再评审是否收紧基线。

### 7.3 改动前基线记录规范（固定动作）

后续任何改动前，先用 `python d:/filework/test.py --file <相关测试>` 跑一次并记录初始失败清单（文件+用例名）；改动后跑同一清单对比，禁止用“失败对象名与我无关”推断存量失败。本任务基线补记为：`test_state_transition_parity.py` 1 failed（存量对象）；其余相关测试 0 failed。
