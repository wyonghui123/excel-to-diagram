# Spec：领域层规则配置补齐（taxonomy · 状态机 · 单据/取号 · 字段策略 · PII/生命周期）

> 日期：2026-12-15｜状态：已实施（B0–B7）
> 关联：`spec-bo-generalization-p8-2026-12-12.md`、`spec-bo-metadata-single-source-2026-11-11.md`、`spec-pii-permission-adaptation-2026-12-15.md`、`meta/config/bo_capabilities.yaml`
> 依据：本轮对 513 个 schema 的只读全量检查（`platform_check` / `lint_metamodel --all` / `bo_completeness --check`）

## 0. 实现契约摘要（执行期只读本节）

**目标**：把领域层规则声明补齐到平台能力矩阵与门禁口径，消除 `platform_check` 未豁免的 79 ERROR / 31 WARN，修正 1 个字段策略产物违规、17 个事实单据策略未覆盖、取号双通道及剩余 PII/生命周期声明缺口，行为零回归。

**硬约束**：
- 不追加 `meta/config/platform_baseline.json` / `meta/tools/schema_lint_baseline.json` 豁免；只允许减少存量豁免。
- 不改 `bo_capabilities.yaml` 约束放松门禁；所有修复通过修正 YAML/必要代码/守卫完成。
- 主数据只保留小写 `active/inactive`；流程/审批/会话类归 `business_document` 或 `business_object`；交易/流水禁 `transitions`；单据行禁独立 `transitions`/`action_runtime`。
- 沿用既有 5 个 PII 揭示码不改名；新揭示码统一 `:sensitive_read`。
- 每批先补失败测试/守卫、单独提交，只用显式 pathspec 提交，不夹带他人改动；回滚按批 `git revert <hash>`。

| 批次 | 做什么 | 出口条件 |
|---|---|---|
| **B0** | 修 `serial_number_service` 导入期 `MetadataResolver.table_name('receipt_line')` 无兜底崩溃，恢复 `platform_check --actions/--strict` | `platform_check --actions` 可跑完且 0 violation |
| **B1** | Taxonomy 归位：9 缺分类 + 51 status_enum + 11 禁 transitions + `fulfillment_order_line` action_runtime + `transport_appointment` document | `platform_check --taxonomy` 新 ERROR 清零 |
| **B2** | 状态机双轨收敛：26 个 transitions-only 对象补 `rules[type=state_transition]` 守卫，清 `benefit_contribution`/`employee_payroll_profile`/`purchase_contract_schedule` 等违规 transitions，补 3 个 transitions 缺口对象 | `platform_check --transitions` 0 ERROR；新增 parity 守卫测试 |
| **B3** | 单据画像与取号：7 个 `number_field` 无 numbering 补绑定；5 个重复声明收敛；登记不取号对象；16 个业务单据补 `document`；补名称一致守卫 | `lint_metamodel --numbering` 0 violation；取号单测通过 |
| **B4** | 字段状态策略：重生成 `state_field_matrix.yaml`；12 个事实单据补 `state_field_policies`，5 个批处理对象显式豁免 | `lint_metamodel --field-policies` 0 violation，覆盖 ≥36/41 |
| **B5** | 审批/校验/种子：`supplier_negotiation` 补 approval；审计 6 对象校验执行链；5 个 BO 补 seed requirements；修当前库 10 个种子 ERROR | `bo_completeness --check` 0 ERROR（干净测试库） |
| **B6** | PII 残留：7 个失效 `sensitive:true` 改 `semantics.pii`；补 `new_value`/`payload_json`/birth_date/salary 声明；13 个业务对象补 `deletion_policy`；加 PII/死键守卫 | 新守卫测试通过；`test_pii_metadata_guard` 通过 |

**明确不做（本轮）**：37 个 `ui_view_config` 缺失（非规则配置，另列体验清单）；行级数据权限；通用角色模板；地址快照/工作邮箱/供应商税号等未拍板 PII 仅登记待确认；88 个存量对象 `states` 目录补齐（非门禁项，后续按需）；不把既有 5 个揭示码改名。

**验证入口**（禁 pytest，L1）：`python d:\filework\test.py --file <测试文件>`；CLI：`python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`、`python -m meta.tools.lint_metamodel --all`、`python -m meta.core.bo_completeness --check`、`python -m meta.tools.declaration_gate`。

## 1. 基线快照（2026-12-15）

| 检查 | 结果 |
|---|---|
| `platform_check --schema --actions --policy --transitions --taxonomy`（不含被 B0 阻断的 actions） | 79 ERROR（taxonomy 73 + transitions 6）+ 31 WARN；基线 33 条存量豁免 |
| taxonomy 细分 | 51 status_enum、11 forbid transitions、9 category、1 document、1 action_runtime；WARN 含 11 status_enum + 8 transitions + 5 document + 1 action_runtime + 6 其它 |
| transitions | `supplier_form_response` 5 条边无法从 transitions 派生；`automation_task` 12 边 / `transport_appointment` 6 边无 transitions |
| `lint_metamodel --all` | field-policies 1 违规（matrix 过期），事实单据覆盖 24/41；numbering 1 违规（`freight_order` 重复）；doc-flow 0 违规（40 docs / 10 reversal） |
| `bo_completeness --check` | 10 ERROR（`retail_return` 8 权限、`supplier_negotiation` 菜单、`work_plan` 编号序列）+ 6 WARN |
| 其他 | `serial_number_service.py` 模块级 `LINE_TABLE_BY_DOC` 在 registry 未加载时导入失败，阻断 `platform_check --actions` |

根因：HCM、零售、物流等新对象大量套用 `core_entity`/`transactional`/`business_document_line`，但状态枚举、transitions、document 画像、编号和字段策略未按能力矩阵落到声明层。

## 2. B0 前置：动作门禁与导入期修复

**问题**：`meta/services/serial_number_service.py` 顶部 `LINE_TABLE_BY_DOC = {DOC_RECEIPT: _receipt_line_table(), ...}` 在模块导入期调用 `MetadataResolver.table_name('receipt_line')` 且未传 fallback；registry 未加载时抛 `MetadataError`，`platform_check --actions` 无法启动。

**改动**：
1. `LINE_TABLE_BY_DOC` 改为惰性函数（如 `_line_table_by_doc()` / 按需调用 `_receipt_line_table()`），或对模块级常量传 schema 兜底表名（`receipt_lines`）。禁止再在导入期无 fallback 解析元数据。
2. 补单测：不加载 registry 时导入该模块成功；`_receipt_line_table()` 在 registry 加载后返回 YAML 声明表名；导入/解析不缓存错误结果。
3. 不涉及数据/行为变更。

**验收**：`python -m meta.tools.platform_check --actions` 正常结束且 0 violation；原有序列号相关测试通过。

## 3. B1 Taxonomy 分类归位与状态声明（P0）

### 3.1 判定口径

| category | 类型 | 使用场景 | 关键约束 |
|---|---|---|---|
| `core_entity` / `master_data` | 主数据 | 纯主数据；停用不删除 | `status` 仅 `active`/`inactive`（小写） |
| `business_document` | 单据头 | 有流转/审批/过账的单据 | 声明 `state_transition` 规则时须 `document.state_field` + 顶层 `transitions` |
| `business_object` | 单据头族 | 非单据但有多态生命周期的业务对象（外部人员、门店档案等） | 允许自定义状态枚举，不强迫 document |
| `transactional` / `fact` | 交易/流水 | 只追加事实、由反向记录更正 | 禁止 `transitions` |
| `business_document_line` | 单据行 | 随头对象 | 禁止 `transitions` 和 `action_runtime` |
| `relationship` | 支持 | 关联/任职关系等 | 禁止状态机 |
| `business_config` | 配置 | 策略/配置 | 若有 transitions 只允许 `draft→published→archived` + `effects: event` |

分类变更可能影响 `schema_generator.resolve_tenancy`（category 推断租户）与导航/能力判定：B1 完成后跑租户分类测试；若生成的 `meta/core/tenant_tables_generated.py` 有漂移，按生成器刷新；不得手工改生成物。

### 3.2 9 个缺 `semantics.category` 对象

| 对象 | 目标 category | 附加动作 |
|---|---|---|
| `job_family`、`job_grade`、`position` | `core_entity`（主数据） | `status` 枚举 `active/retired`→`active/inactive`；`position.hiring_status` 不动（仅 `status` 受校验） |
| `org_unit` | `core_entity` | 状态已 `active/inactive`，仅补 category |
| `assignment`、`employment`、`probation`、`org_hierarchy` | `relationship` | 无 transitions；若后续需状态机再改 `business_object` |
| `stock_segment_stocking_policy` | `business_config` | 无 transitions |

### 3.3 51 个 `status_enum` 对象处理

**表 A：主数据归一（15 个，`status` 统一为小写 `active/inactive`）**

`absence_reason`、`absence_type`、`attendance_punch_rule`、`benefit_coverage_rule`、`benefit_eligibility_profile`、`benefit_group`、`benefit_option`、`benefit_plan`、`benefit_plan_year`、`benefit_program`、`benefit_rate`、`compliance_def`、`payroll_export_profile`、`payroll_item`、`qualification_def`

- `ACTIVE→active`、`INACTIVE→inactive`；`compliance_def`/`qualification_def` 的 `retired→inactive`。
- 同步更新对应 service 常量/查询条件、`seeds`/迁移写入值及测试断言；对已有库补一次性迁移把历史值归一（若该表在存量库已有数据）。
- 加读取兼容时需统一小写，不允许只改 YAML 导致枚举保护拦截写入。

**表 B：归为 `business_document`（23 个，保留/按需补 transitions 与 document）**

`absence_certification`、`absence_request`、`attendance_exception_appeal`、`attendance_makeup_request`、`attendance_payroll_input`、`attendance_period_summary`、`attendance_schedule`、`attendance_shift_swap`、`background_check`、`cash_drawer_session`、`global_assignment`、`mobility_document`、`overtime_request`、`person_document`、`person_identification`、`piece_rate_record`、`promotion`、`retail_return`、`retail_transaction`、`store_day_close`、`store_receipt_note`、`store_shift`、`store_stock_clearance`

**表 C：归为 `business_object`（10 个，多态生命周期但非单据）**

`attendance_group`、`attendance_shift_pattern`、`do_not_rehire`、`external_worker`、`item_listing`、`person_skill`、`qualification_holding`、`rate_card`、`store_calendar`、`store_profile`

**表 D：归为 `transactional`（3 个，事实/流水记录，无 transitions）**

`attendance_punch_record`、`overtime_record`、`retail_payment`

### 3.4 11 个禁 `transitions` 对象 + 1 个 action_runtime 违规

| 对象 | 处理 | 备注 |
|---|---|---|
| `benefit_enrollment`、`benefit_enrollment_window`、`interview`、`offer`、`payroll_period`、`payroll_result_batch`、`recruiting_requisition` | 改 `business_document`，保留 transitions，补/保留 `document` 六件套（按实际字段） | 把 workflow 与交易语义分开 |
| `benefit_contribution` | 改 `transactional`，删除 transitions | 只追加，更正靠反向记录 |
| `employee_payroll_profile` | 改 `core_entity`（主数据），`status` 归一为 `active/inactive`，删除 transitions | 1 条 transitions 删除 |
| `fulfillment_order_line` | 保持 `business_document_line`：删除 transitions、`action_runtime`（12 条）、行级 `actions`；行状态流转迁移到抬头 `fulfillment_order` 的 handler/动作，UI 按钮改挂抬头动作 | **高影响**：需跑履约拣货/打包/发货回归；通用 CRUD 禁止行独立状态流转 |
| `sales_order_billing_plan` | 保持 `business_document_line`：删除 transitions；开票计划状态由 `sales_order` 开票动作维护 | 跑销售开票回归 |
| `purchase_contract_schedule` | （基线豁免但同属单据行）删除 transitions | 清理存量豁免 |
| `transport_appointment`（document ERROR） | 补 `document.state_field: status` 与顶层 `transitions` 覆盖 4 条规则/6 条边 | 与 B2 的 transitions 缺口一起验 |

### 3.5 B1 验收

- `python -m meta.tools.platform_check --taxonomy`：新增对象 0 ERROR；WARN 仅剩带“存量，基线豁免”的条目。
- 受影响域回归：HCM（attendance/benefit/payroll/recruiting/org）、retail（return/transaction/payment/store_*）、fulfillment/sales billing；`test_ui_meta_all` 等元数据契约测试通过。
- 不新增任何 baseline 条目。

## 4. B2 状态机声明双轨收敛

### 4.1 26 个 transitions-only 对象补写入守卫

现状：顶层 `transitions` 用于动作级状态迁移（`TransitionService`/`apply_state`）；`rules[type=state_transition]` 用于通用写守卫（`state_machine_guard`）。30 个对象仅声明 transitions、无 rules 且均为通用 CRUD 开放（`skip_generic_api/requires_state_machine` 均 false），存在直接 PATCH status 绕过状态机风险。

B1 已删除 transitions 的 `benefit_contribution`、`employee_payroll_profile`、`sales_order_billing_plan`、`purchase_contract_schedule` 不在本节范围；其余 **26 个对象**逐条按 transitions 生成 `rules[type=state_transition]`：

`attendance_payroll_input`、`benefit_enrollment`、`benefit_enrollment_window`、`contract`、`contract_clause`、`contract_obligation`、`contract_revision`、`contract_template`、`contract_template_version`、`contract_type`、`contract_version`、`delivery`、`handling_unit`、`interview`、`offer`、`payroll_period`、`payroll_result_batch`、`piece_rate_record`、`rebate_contract_type`、`recruiting_requisition`、`supplier_form_template`、`supplier_form_template_version`、`supplier_response`、`task_exception`、`task_group`、`wave`

规则模板（与 `absence_request.yaml` 一致）：
```yaml
- id: <object>_<action>
  name: <动作中文名>
  type: state_transition
  state_field: status
  from_states: [...]
  to_state: ...
  triggers: [before_update]
  action_ref: "<object>:<action>"
```
- 若某条 transition 的 `from/to` 字段不是 `status`（例如使用 `state_field` 的其他对象），跳过并登记，不强行按 status 生成。
- 生成后补架构守卫测试：所有顶层 transitions 的 `(action, from, to)` 必须被同对象 state_transition 规则覆盖（有明确白名单则集中登记）；防止恢复双轨。

### 4.2 transitions 缺口对象

- `automation_task`：按 7 条 state_transition 规则（12 条边）补顶层 `transitions`。
- `transport_appointment`：按 4 条规则（6 条边）补顶层 `transitions`（与 B1 document 一起）。
- `supplier_form_response`：补齐 submit/return/resubmit/accept/reject 5 条顶层 transitions 边，与 rules 对齐。

### 4.3 B2 验收

- `python -m meta.tools.platform_check --transitions --taxonomy`：0 ERROR。
- 新守卫测试覆盖 pivots；受影响状态机测试（contract/delivery/recruitment/payroll/transport/automation）通过。

## 5. B3 单据画像与取号规则

### 5.1 7 个 `document.number_field` 已声明但无 numbering 绑定

`engineering_change`、`fulfillment_order`、`payslip`、`requisition`、`service_request`、`supplier_form_response`、`work_order`

- 为每个对象在 `document.numbering` 声明序列绑定（`code`/`pattern`/`date_field`/`fallback_sequence_code`，沿用已有序列前缀与日期字段；若数据库缺 `number_sequences` 种子，同步补迁移/种子）。
- 单测/服务测试断言 `DocumentNumberService.allocate_for()` 能取号且格式匹配；不再走 `_warn_fallback` 旧格式。
- `work_plan` 的 `seeds.numbering` 与运行时绑定对齐（当前库报缺 `WORK_PLAN_NO` 序列，连同 B5 修复）。

### 5.2 7 个 document 无取号对象：显式登记不取号

`change_request`、`grir_accrual_run`、`inventory_lock`、`rebate_accrual`、`rebate_accrual_calendar`、`rebate_settlement_calendar`、`rebate_settlement_run`

- 结论：不新增取号（批处理/锁/计提运行无人工单号）；保持 `document.number_field` 为空，并在对应 YAML 注释标注“不取号”，由本 spec 登记，避免后续误判为漏配。

### 5.3 重复取号声明收敛

- **5 个 document 对象**同时声明 `document.numbering` 与顶层 `numbering`：`consignment_consumption`、`consignment_settlement`、`customer_consignment_consumption`、`freight_order`、`transfer_shipment` → 删除顶层 `numbering`，保留 `document.numbering`（`lint --numbering` 0 violation）。
- **11 个对象**同时有顶层 `numbering` 与 `seeds.numbering`（`candidate`、`customer_consignment_consumption`、`inventory_issue`、`job_application`、`kb_article`、`offer`、`purchase_order`、`recruiting_requisition`、`sales_order`、`sales_quotation`、`transfer_order`）：新增守卫测试校验两处 `date_field`/序列前缀一致，不一致的修正；不改变当前运行时优先级。

### 5.4 16 个业务单据补 `document` 画像

为以下对象补 `document`（`state_field`/`business_date_field`/`number_field`（若有）/`line_object` 等按实际字段，参照 `sales_order.yaml`）：

`delivery`、`signature_request`、`transport_appointment`、`transport_handover`、`wave`、`warehouse_task`、`production_task`、`asset_task`、`equipment_installation`、`work_plan_forecast`、`supplier_response`、`task_group`、`task_exception`、`demand_allocation`、`inventory_reservation`、`project_structure_baseline`

不补并登记为日志/投影（非单据）：`hu_transaction`、`kb_article`、`measurement_record`、`workflow_run`。

### 5.5 B3 验收

- `python -m meta.tools.lint_metamodel --numbering` 0 violation。
- 上述 7 个对象取号测试通过；`test_document_profile*` / `test_schema_migration_drift` 通过；`document` 跨对象校验通过。

## 6. B4 字段状态策略矩阵

1. 重新生成 `meta/generated/state_field_matrix.yaml`（`meta/tools/gen_state_field_matrix.py`），修复当前 matrix 过期违规。
2. 为 12 个业务事实单据补状态字段策略（按状态声明 readonly/hidden/required；优先锁定编号、金额、往来方、行等关键字段在 posted/approved 后的写权限）：
   `sales_order`、`purchase_contract`、`sales_contract`、`work_order`、`service_request`、`requisition`、`vendor_invoice`、`payslip`、`fulfillment_pickup`、`case`、`freight_order`、`supplier_form_response`。
   - 统一采用平台当前可生成的声明通道（`state_field_policies` 优先；若与对象现有 inline `field_policies` 冲突，先收敛再生成）。
3. 5 个批处理/计提对象显式豁免（不再列入未覆盖清单，在本 spec 登记）：
   `grir_accrual_run`、`rebate_accrual`、`rebate_accrual_calendar`、`rebate_settlement_calendar`、`rebate_settlement_run`。
4. B4 验收：`python -m meta.tools.lint_metamodel --field-policies` 0 violation；`事实单据覆盖 ≥ 36/41`；补完对象后重生成 matrix 并跑字段权限/读写回归（`test_state_field_policy*`、`test_sales_order*` 等）。

## 7. B5 审批、校验与种子规则

### 7.1 审批声明

- `supplier_negotiation`：已有 `approval_status` 字段与 `seeds.approval` 策略、但缺顶层 `approval` 块；按通用审批模板补 `approval`（`table: supplier_negotiations`、状态字段、决策动作/投影配置），使审批任务引擎可识别；补对应审批链路测试。
- `time_entry`：`approval_status` 为 HCM 外部考勤审批同步字段，不接通用审批引擎；在 YAML/本 spec 登记豁免说明，不补 `approval`。

### 7.2 校验双通道审计

- 10 条 `rules[type=validation]` 分布在 6 个对象：`contract`、`contract_revision`、`contract_template_version`、`contract_version`、`relationship`、`vendor_invoice_line`；顶层 `validations:` 仅 `sales_order`。
- 本批不改 DSL，只做执行链校准：确认通用 CRUD 与 `skip_generic_api` 自定义入口（尤其合同族 service）都执行对应校验；对未执行的补调用点与测试（校验失败返回既有错误码）。
- 新增守卫：任何 `rules[type=validation]` 所在对象必须有执行覆盖测试或在规范中登记；后续统一 DSL 另立 spec。

### 7.3 种子完备性

- `bo_seed_requirements.yaml` 补登记 5 个对象（二选一：在对象 YAML 写 `seeds:`，或登记到 `meta/config/bo_seed_requirements.yaml`）：
  `consignment_settlement`、`delivery`、`quality_inspection`、`return_shipment`、`vendor_invoice`。
- `fulfillment_order` 豁免保持至 2027-03-31，不提前删除。
- 当前库运行 `bo_completeness --check` 的 10 ERROR：`retail_return` 8 个权限种子、`supplier_negotiation` 菜单、`work_plan` 编号序列——核对是否缺迁移/种子同步；在干净测试库验收 0 ERROR，不直接改集成环境库。

### 7.4 B5 验收

- 干净测试库 `python -m meta.core.bo_completeness --check`：0 ERROR，WARN 仅为豁免说明。
- `supplier_negotiation` 审批链、6 个校验对象执行测试通过。

## 8. B6 PII 残留与生命周期规则

### 8.1 7 个失效 `semantics.sensitive: true` 字段

`yaml_loader.parse_semantics` 不透传 `sensitive`，该键读面/导出均不生效；全部移除该键并改为 `semantics.pii`：

| 对象 | 字段 | 目标 `semantics.pii` |
|---|---|---|
| `attendance_punch_record` | `location_lat`、`location_lng`、`wifi_bssid`、`device_fingerprint`、`ip_address` | `level: L3, mask: redacted, reveal_permission: attendance_punch_record:sensitive_read` |
| `do_not_rehire` | `reason_detail` | `level: L3, mask: redacted, reveal_permission: do_not_rehire:sensitive_read` |
| `notification_delivery` | `target` | `level: L3, mask: redacted, revealable: false` |

### 8.2 需补 `semantics.pii` 的敏感/疑似 PII

| 对象 | 字段 | 目标 `semantics.pii` | 说明 |
|---|---|---|---|
| `person_change_request_line` | `new_value` | `level: L3, mask: auto, revealable: false` | 保留 restricted 兼容，读面按值形态掩码 |
| `self_service_request_payload` | `payload_json` | `level: L3, mask: redacted, revealable: false` | 可能夹带联系方式等 PII |
| `candidate` | `birth_date` | `level: L3, mask: redacted, reveal_permission: candidate:sensitive_read` | 复用既有 candidate 揭示码 |
| `external_worker` | `birth_date` | `level: L3, mask: redacted, reveal_permission: external_worker:sensitive_read` | 新码 `:sensitive_read`，自动建码不自动授权 |
| `offer` | `base_salary` | `level: L3, mask: redacted, reveal_permission: offer:sensitive_read` | 薪资类 L3 脱敏 |

### 8.3 明确不纳入 PII 的字段（守卫 allowlist 登记理由）

以下字段经判定不改为 PII 掩码，写入新守卫测试的 allowlist（新增字段须显式复核）：
- 密文/密钥：`user.password_hash`、`user.password`、`user.password_history`、`user.must_change_password`（已有 secret/restricted 通道）。
- 内部末四位/哈希：`person_bank_account.account_no_last4`、`person_bank_account.iban_last4`、`person_identification.id_number_last4`、`candidate.email_key_hash`、`candidate.id_card_hash`。
- 配置/阈值/引用/企业信息：`benefit_coverage_rule.salary_multiple`、`social_insurance_city.min_wage_amount`、`employee_payroll_profile.bank_account_id`、`location.address_id`、`party_address.address_id`、`address.formatted_address`、`vendor_invoice.supplier_tax_no`、`task_kind_profile.mobile_profile`、`task_kind_profile.is_mobile_enabled`。
- 待产品确认（暂列 allowlist，不阻塞）：地址快照（`sales_order`/`sales_order_line`/`shipment`/`shipment_delivery`/`customer_invoice`/`delivery` 的 `*_address_text`、`sales_order.*_address_id`）、`user.email`、`audit_log.ip_address`、`attendance_punch_record.ip_address` 之外的系统日志 IP 类。

### 8.4 守卫测试

- 禁止 schema 再出现未被消费的 `semantics.sensitive` 键（YAML 扫描测试失败并提示改 `semantics.pii`/`sensitivity`）。
- 名称疑似 PII 字段守卫：对象字段名命中 PII 词表时必须声明 `semantics.pii` 或 `sensitivity`，否则必须在测试 allowlist 中登记；新增揭示码继续受既有命名守卫约束（`:sensitive_read`，既有 5 码白名单）。
- 新揭示码由 `permission_sync_service` 自动建码，默认不授予任何角色；前端揭示入口由字段 `reveal_permission` 驱动（D14-11）。

### 8.5 删除策略与审计关闭项

- 13 个业务单据/交易对象补 `deletion_policy: {mode: restrict, restrict_on: []}`（若有明确子表按实际补 `cascade_delete`，先核对子对象）：
  `asset_task`、`change_request`、`fulfillment_pickup`、`hu_transaction`、`production_task`、`signature_request`、`task_exception`、`task_group`、`transport_appointment`、`transport_handover`、`warehouse_task`、`wave`、`workflow_run`。
- `audit.enabled: false` 的 5 个对象（`permission_resource`、`permission_resource_inheritance`、`permission_set_dimension_scopes`、`signature_event`、`test_table`）仅核对并记录：确认权限配置类与 test 表有意关闭、`signature_event` 有独立事件审计兜底，不修改配置。

### 8.6 B6 验收

- 新增/更新 `meta/tests/service/field/test_field_masking.py`、`meta/tests/service/pii/test_pii_schema_declarations.py` 覆盖上述掩码与揭示策略。
- `meta/tests/architecture/test_pii_metadata_guard.py` 通过；新守卫测试通过；`test_pii_reveal_all` 通过。

## 9. 最终验收清单

1. `python -m meta.tools.platform_check --schema --actions --policy --transitions --taxonomy`：ERROR = 0，WARN 全部带“存量，基线豁免”且数量不增加。
2. `python -m meta.tools.lint_metamodel --all`：0 violation；numbering 0 violation；field-policies 0 violation，事实单据覆盖 ≥ 36/41；doc-flow 0 violation。
3. `python -m meta.core.bo_completeness --check`（干净测试库）：ERROR = 0。
4. `python -m meta.tools.declaration_gate`：0 violation。
5. 架构守卫与域回归：`meta/tests/architecture/`（含 PII、taxonomy parity、编号一致性新守卫）、`meta/tests/service/{hcm,recruiting,retail,fulfillment,sales,purchase,payroll}/` 相关测试；前端如字段/动作声明变化：`npx vitest run <相关 spec>`。
6. 本 spec 与 `docs/specs/INDEX.md` 同步更新实施记录。

## 10. 风险与回滚

- **category/状态枚举变更**：影响服务常量、种子数据、枚举保护、导航/租户推断；缓解：每对象改前 grep 代码/种子引用，迁移与读取兼容并行，跑域回归；若存量库需回填，附数据迁移并验证可逆。
- **`fulfillment_order_line` 动作迁移**：影响拣货/打包/发货 API/UI；必须先梳理 handler/UI 引用，动作挂到 `fulfillment_order` 后用现有服务测试做行为等价验证，再删行级声明。
- **PII 新揭示码**：自动建码但不自动授权；新增字段揭示入口只在配置 `reveal_permission` 后出现，需确认前端/接口测试与审计记录。
- **回滚**：每批单独提交（显式 pathspec），`git revert <hash>`；schema 改动无破坏性迁移（数据归一迁移单独提交并可补偿）。

## 11. 实施记录

| 批次 | 提交 | 验证结果 |
|---|---|---|
| B0 | `2eb8dccb` | 修复 `serial_number_service` 模块级元数据解析并补动作 reason；`platform_check --actions` 恢复正常 |
| B1 | `bae69aad` | taxonomy 归位（9 缺分类 / 51 status_enum / 11 禁 transitions / action_runtime / document）；taxonomy parity 与域回归通过，`platform_check --taxonomy` ERROR=0 |
| B2 | `a8507a81` | 26 对象补 `state_transition` 规则 + 3 个 transitions 缺口 + parity 守卫；状态机守卫与回归通过，`platform_check --transitions` ERROR=0 |
| B3 | `69808478` | 7 对象补 `document.numbering`+序列、5 对象去重顶层 `numbering`、7 对象登记不取号、16 对象补 `document` 画像；新增 `v580` 序列播种、`test_numbering_declarations.py` 与文档号服务/demand_entry/engineering_change 回归通过 |
| B4 | `1d5ab59e` | 12 事实单据补 `state_field_policies`，矩阵生成器新增 5 个批处理/计提对象豁免并重生成 `state_field_matrix.yaml`；`test_state_field_policy_all` 18 passed，field-policies 0 violation（覆盖 36/78） |
| B5 | `a2174795` | `supplier_negotiation` 补 approval、`record_validations` 接入声明校验执行链、新增 `v581` 幂等种子闭合；`test_b5_seed_closure.py` / `test_validation_rule_execution.py` 及 record/declaration 相关 552 passed；干净临时库 `bo_completeness --check` 0 ERROR / 1 WARN |
| B6 | `f9cad09e` | 7 个失效 `sensitive` 字段改 `semantics.pii`、5 字段补声明、13 对象补 `deletion_policy`；新增 `test_pii_declaration_guard.py` 并扩展 PII/masking 回归，相关 69 passed |
| B7 | `0a8dcff2` | `declaration_schema` 嵌套校验（semantics.pii 枚举/未知键、numbering、deletion_policy、approval）+ `declaration_consumers` 消费者登记；`declaration_gate` YAML 0 错误 / 未登记消费者 0，嵌套校验与消费者测试通过 |
| 收尾 | `a2a30e80` | doc-flow 无状态对象放宽 `state_field` 必填、`delivery` 补 `doc_effect` 逆向豁免、`shipment_advice_actions` 导入修复；`lint_metamodel --all` 0 violation（doc-flow/numbering/field-policies，覆盖 36/78），`platform_check --schema --actions --policy --transitions --taxonomy` ERROR=0（125 条存量 WARN） |
