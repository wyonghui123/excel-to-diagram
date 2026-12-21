# 交易业务数据治理研究与缺口清单（v1.0，2026-12-21）

> 范围：项目内交易业务数据对象（`semantics.category` ∈ `business_document` / `business_document_line` / `transactional` / `relationship` / `fact`），共 **203** 个 schema。
> 不含：76 个 `master_data_profile` 主数据画像对象（MGI 框架治理范围）；`business_object`、`business_config`、`core_entity`、`auxiliary` 等其他类别不在本文统计内。
> 数据来源：`mgi-impl-worktree`（已合并 main，HEAD `3798eb3d`）的 `meta/schemas/*.yaml`、`meta/tools/*`；主工作树 `meta/architecture.db` 只读查询（当前执行到迁移 `v648`，仓库最新迁移到 `v670`，存在 22 个版本差，运行态缺表需结合迁移待执行判断）。

---

## 1. 总览

| 类别 | 对象数 | 运行态非空 | 运行态为空 | 缺表 | 元数据特征 |
|---|---:|---:|---:|---:|---|
| business_document | 85 | 7 | 74 | 4 | 62 个 `states`、56 个 `transitions`、26 个 `approval`、79 个 `document` |
| business_document_line | 73 | 12 | 57 | 4 | 仅 2 个 `states`、8 个 `guards` |
| transactional | 32 | 5 | 27 | 0 | 32 个全部 `audit.enabled=true`，11 个 `states` |
| relationship | 11 | 4 | 6 | 1 | 4 个非空、11,325 行（`relationships` 11,307 行） |
| fact | 2 | 0 | 1 | 1 | 基本空置 |
| **合计** | **203** | **28** | **165** | **10** | 非空率约 14% |

运行态（`meta/architecture.db`，只读）：

- 交易类表合计约 **11,753 行**；其中 `relationships` 11,307 行、`calc_details/calc_results` 281 行，合计约 **98.6%**；真正业务单据/行仅 **139 行**（非空对象 19/158）。
- 非空主要样例：`purchase_orders` 23、`purchase_order_lines` 22、`sales_orders` 19、`sales_order_lines` 20、`vendor_invoices` 2、`service_requests` 5 等。
- 质量、运输、仓储等核心交易流水当前基本空置；空库无法验证孤儿行、状态错配、快照回读等一致性风险。

### 1.1 元数据治理能力覆盖

| 元数据能力 | 覆盖 | 说明 |
|---|---:|---|
| `states` | 75 / 203 | 与 `transitions` 同时存在 45 个；有 states 无 transitions 30 个 |
| `transitions` | 57 / 203 | 仅 transitions 无 states 12 个 |
| `approval` | 28 / 203 | 集中于单据头（采购/销售/费用/请假/调拨/服务请求等） |
| `audit.enabled=true` | 179 / 203 | 24 个未开启/缺失 |
| `deletion_policy` | 197 / 203 | `restrict` 161、`cascade` 36、未声明 6 |
| `guards` | 29 / 203 | 元数据层显式守卫有限，其余依赖服务层 |
| `field_policies` | 27 / 203 | 状态字段锁定/只读策略另有 `state_field_policies` 52 个 |
| `readonly_always` 字段 | 57 个 schema / 302 字段 | 单据头 194、单据行 86、流水 15、关系 7 |
| `ui_view_config` | 191 / 203 | 12 个无 UI 配置 |
| `display_name_field` | 192 / 203 | 11 个缺失 |
| `doc_flow` / `doc_effect` | 各 14 / 203 | 集中于核心单据流 |
| `org_scope` | 76 / 203 | 组织隔离声明 |
| `tenancy` | 48 显式 `tenant` / 155 未声明 | 未声明按默认租户表处理，`tenant_tables_generated.py` 已含 `purchase_orders`/`inventory_transactions` 等 |

### 1.2 跨边界校验结果

- `validate_readonly_forms`（MG-06）扫描 625 个文档：**0 违规**。
- MG-05 服务绑定共 8 条，其中交易/记录型 BO 仅 3 个：`inspection`、`inspection_line`、`equipment_calibration`；`inspection` 登记了 9 个建单快照字段只读契约。相对 57 个含 `readonly_always` 的交易 schema，快照契约登记覆盖率较低。
- 交易数据不进入 `master_data_profile` / MG-01~04 / MDL / 主数据 health；现有通用闸门为 `declaration_gate`、`schema_lint`、`sync_schema`、`drift_check`、`capability_matrix`、`rule_model_audit`、`migration_policy`、`migration_lint` 等，经 `metadata_gate` 汇聚。

---

## 2. 交易 BO 治理缺口清单（可逐项勾选）

### 2.1 P0：主库缺表（10 张，需核对并执行尚未落库迁移）

> 主库执行到 `v648`，仓库迁移到 `v670`；以下对象表尚未在主库创建，先确认是否属于待执行 `v649+` 迁移，再补运行态验证。

- [ ] `receipt`（`receipts`）
- [ ] `receipt_line`（`receipt_lines`）
- [ ] `shipment`（`shipments`）
- [ ] `shipment_line`（`shipment_lines`）
- [ ] `transfer_shipment`（`transfer_shipments`）
- [ ] `transfer_shipment_line`（`transfer_shipment_lines`）
- [ ] `org_adjustment`（`org_adjustments`）
- [ ] `org_adjustment_item`（`org_adjustment_items`）
- [ ] `org_entity_version`（`org_entity_versions`）
- [ ] `position_hierarchy_edge`（`position_hierarchy_edges`）

### 2.2 P0：有 status/state 字段但无 states/transitions 的对象（55 个）

> 判定口径：字段 id 含 `status` 或为 `state`，且 schema 未声明 `states` 也未声明 `transitions`。
> 处理规则建议：按对象角色分级——单据头需状态机；单据行/台账/事件/计算结果/简单状态枚举可登记豁免（owner/reason/expires_on），不得 silent skip。

- [ ] `allocation_result`
- [ ] `assignment`
- [ ] `attendance_punch_record`
- [ ] `benefit_contribution`
- [ ] `benefit_enrollment_dependent`
- [ ] `calc_result`
- [ ] `case_action`
- [ ] `customer_credit_release_request`
- [ ] `customer_invoice_schedule`
- [ ] `delivery_line`
- [ ] `device_event`
- [ ] `employment`
- [ ] `equipment_bom_line`
- [ ] `equipment_calibration`
- [ ] `expense_advance_application`
- [ ] `expense_claim_line`
- [ ] `expense_compliance_finding`
- [ ] `fulfillment_order`
- [ ] `fulfillment_order_line`
- [ ] `inventory_adjustment_line`
- [ ] `inventory_balance`
- [ ] `inventory_count_line`
- [ ] `inventory_issue_line`
- [ ] `inventory_quota_ledger`
- [ ] `inventory_transaction`
- [ ] `kb_article`
- [ ] `org_adjustment_item`
- [ ] `org_entity_version`
- [ ] `overtime_record`
- [ ] `person_change_request_line`
- [ ] `purchase_contract_line`
- [ ] `purchase_contract_schedule`
- [ ] `purchase_order_line`
- [ ] `purchase_order_schedule`
- [ ] `receipt_line`
- [ ] `requisition_line`
- [ ] `resource_assignment`
- [ ] `retail_payment`
- [ ] `sales_contract_line`
- [ ] `sales_order_billing_plan`
- [ ] `sales_order_line`
- [ ] `service_request_line`
- [ ] `shipment_line`
- [ ] `social_insurance_city`
- [ ] `supplier_negotiation_line`
- [ ] `supplier_negotiation_supplier`
- [ ] `supplier_response_line`
- [ ] `time_entry`
- [ ] `transfer_order_line`
- [ ] `vendor_invoice_line`
- [ ] `vendor_invoice_schedule`
- [ ] `warehouse_task`
- [ ] `work_definition_operation`
- [ ] `work_order_operation`
- [ ] `work_order_permit`

### 2.3 P0：状态机声明形式不统一（42 个需核对）

**仅 transitions 无 states（12 个）：**

- [ ] `customer_invoice`
- [ ] `engineering_change`
- [ ] `fulfillment_pickup`
- [ ] `inventory_issue`
- [ ] `party_relation`
- [ ] `requisition`
- [ ] `sales_order`
- [ ] `service_request`
- [ ] `supplier_response`
- [ ] `transfer_order`
- [ ] `vendor_invoice`
- [ ] `work_order`

**有 states 无 transitions（30 个）：**

- [ ] `absence_certification`
- [ ] `attendance_period_summary`
- [ ] `attendance_schedule`
- [ ] `background_check`
- [ ] `case`
- [ ] `cash_drawer_session`
- [ ] `engagement`
- [ ] `external_work_order`
- [ ] `external_worker_asset`
- [ ] `external_worker_invoice`
- [ ] `gig_assignment`
- [ ] `global_assignment`
- [ ] `internal_opportunity`
- [ ] `inventory_reservation`
- [ ] `journey`
- [ ] `journey_task`
- [ ] `mobility_document`
- [ ] `payslip`
- [ ] `person_document`
- [ ] `person_identification`
- [ ] `sales_order_schedule`
- [ ] `sales_quotation_line`
- [ ] `security_access`
- [ ] `signature_request`
- [ ] `store_receipt_note`
- [ ] `store_shift`
- [ ] `store_stock_clearance`
- [ ] `timesheet`
- [ ] `transfer_shipment`
- [ ] `work_plan_forecast`

### 2.4 P1：未开启/缺失 audit（24 个，需确认账本/技术表豁免或补声明）

- [ ] `asset_task`
- [ ] `assignment`
- [ ] `employment`
- [ ] `fulfillment_pickup`
- [ ] `fulfillment_pickup_line`
- [ ] `hu_transaction`
- [ ] `inventory_quota_ledger`
- [ ] `inventory_transaction`
- [ ] `kb_article`
- [ ] `org_hierarchy`
- [ ] `person_change_request_line`
- [ ] `position_hierarchy_edge`
- [ ] `probation`
- [ ] `production_task`
- [ ] `production_task_output`
- [ ] `self_service_request_payload`
- [ ] `serial_transaction`
- [ ] `supplier_lifecycle_process`
- [ ] `task_dependency`
- [ ] `task_exception`
- [ ] `transport_appointment`
- [ ] `transport_handover`
- [ ] `warehouse_task`
- [ ] `wave_line`

### 2.5 P1：未声明 deletion_policy（6 个）

- [ ] `inventory_balance`
- [ ] `item_xref`
- [ ] `org_hierarchy`
- [ ] `probation`
- [ ] `relationship`
- [ ] `task_dependency`

### 2.6 P1：无 ui_view_config（12 个，确认内部无界面对象或缺 UI 声明）

- [ ] `change_request`
- [ ] `change_request_line`
- [ ] `classification_review`
- [ ] `engagement`
- [ ] `engineering_change_line`
- [ ] `freight_order_line`
- [ ] `global_assignment`
- [ ] `inventory_quota_ledger`
- [ ] `journey`
- [ ] `security_access`
- [ ] `self_service_request_payload`
- [ ] `timesheet`

### 2.7 P1：快照/只读字段治理（57 个 schema / 302 字段）

> 现状：仅 `inspection`、`inspection_line`、`equipment_calibration` 3 个交易 BO 登记 MG-05 绑定；`validate_readonly_forms` 0 违规，但快照不可变更多依赖服务层测试。

- [ ] 确认是否将高风险单据快照契约扩展登记到 `masterdata_service_bindings.yaml`（或独立交易快照契约配置）
- [ ] 优先核对高风险对象：`expense_claim`（20）、`fulfillment_order_line`（27）、`inspection`（18）、`expense_claim_line`（9）、`inventory_issue`（10）、`retail_transaction`（10）、`org_adjustment`（10）、`attendance_period_summary`（13）

### 2.8 P1：运行态核心链路演练与一致性检查

- [ ] 在主库（或独立演练库）执行一次核心链路：采购 → 收货 → 检验 → 入库 → 销售 → 开票 → 收付款 → 退货/冲销
- [ ] 演练后核对孤儿行（单据行无头）、状态非法值、快照字段回读、跨租户/组织越界、删除/冲销残留
- [ ] 对空置核心流水（质量、运输、仓储）补最小样例数据与运行态健康指标

---

## 3. 通用性分析：把交易治理做成通用框架，而非模块专用检查

### 3.1 为什么必须通用

- 交易对象有 **203 个**，跨采购、销售、库存、质量、财务、人资、售后、平台等十余个模块；若按模块写死检查，规则会碎片化，新增 BO 无法自动覆盖。
- 当前交易对象的元数据声明形式存在多套约定（states+transitions / 仅 transitions / 仅 states / 无状态机），说明仅靠口头约定和零散测试无法保证一致性。
- 主数据 MGI 的成功点在于“范围声明 + 元数据契约 + 统一 runner + 基线只减不增 + 健康采集”；交易治理应复用这套**方法论**，但不能套用 `master_data_profile`——交易对象与主数据对象的生命周期、所有权和风险不同。

### 3.2 建议的通用分层

| 层 | 通用内容 | 领域专属内容 |
|---|---|---|
| L1 声明与范围 | `meta/config/transaction_governance.yaml`：声明治理范围（按 schema category/属性）、状态机豁免（行/台账/事件/简单枚举）、audit 豁免、无界面内部单据、不可变台账标记；每条豁免需 owner/reason/expires_on | 不写模块名常量；对象清单由 schema 属性推导，插件只扩展规则 |
| L2 元数据契约门禁 | 通用规则：状态机完整性（有 status 的单据头必须有状态迁移或显式豁免）、拒绝 silent default；audit/deletion_policy 例外须声明；readonly/snapshot 字段不得作为可编辑入口；UI 或 `internal_only` 显式二选一；租户/组织隔离声明 | 领域 guard/lint 插件：库存余额/流水一致性、质量快照、财务过账对称性等，通过统一插件接口注册，不进入通用核心 |
| L3 运行态健康 | 通用采集器：迁移与表存在一致性、孤儿外键、状态非法值、空置核心链路、快照回读、基线/豁免到期；`--json` 输出 + 统一退出码 | 领域指标（库存负结存、未开票台账、质量待检积压等）作为扩展 collector |
| L4 执行与交接 | 单一 CLI/`metadata_gate` 入口；`--json`、固定退出码、`fix_hint` + 真源路径、`--handoff`、preflight/postcheck、基线只减不增、mutation 测试 | 领域 runbook/审批边界 |

### 3.3 通用规则草案（全部数据驱动）

- **TBG-01 状态机显式化**：`business_document` 且有 `status/state` 字段的对象，必须声明 `states + transitions` 或进入 `status_machine_exemptions`（owner/reason/expires_on，基线只减不增）。
- **TBG-02 审计例外显式化**：`audit.enabled != true` 的交易对象须进入 `audit_exemptions`（区分不可变台账/技术表/待补）。
- **TBG-03 删除语义显式化**：`deletion_policy` 缺失即违规；账本/台账对象需声明不可变或 `restrict`。
- **TBG-04 只读/快照字段不可编辑**：复用并扩展 MG-06 风格检查；高风险快照对象需登记字段只读契约。
- **TBG-05 UI/内部对象二分**：无 `ui_view_config` 须显式声明 `internal_only: true` 或补 UI 配置。
- **TBG-06 迁移与运行态对齐**：schema 对应表在主库不存在且迁移尚未执行时，健康检查必须显式 `skipped/migration_pending`，不能误报通过。
- **TBG-07 豁免只减不增**：所有例外配置含 owner/reason/expires_on；到期转 ERROR；禁止门禁静默跳过或基线自动扩容。

### 3.4 不做什么

- 不把 203 个交易对象塞进 `master_data_profile` 或主数据 `required_first_batch`。
- 不强制所有对象都有状态机：单据行、台账、事件、计算表允许豁免，但豁免必须显式可追踪。
- 不写死模块/对象清单到 Python；范围与豁免配置化（与 `masterdata_scope.yaml` 同思路）。
- 不在门禁里自动修数据或自动改 schema；修正必须由受控变更/迁移完成。

---

## 4. 智能体作为主体时的必要性分析

> 前提：AI 智能体是交易数据的主要生产者（写 schema/service/migration/tests）、部署者（迁移/开关/发布）和运维者（查数/修数/状态推进/回滚）。治理框架需按“agent-first、human-approved”设计。

### 4.1 智能体主体面临的新风险

| 风险 | 具体表现 | 治理需求 |
|---|---|---|
| 隐式规则靠猜 | 状态机写法不统一、豁免无声明，智能体可能漏声明或误用通用 API 绕过状态约束 | 显式契约 + 机器可读错误 + `fix_hint` 指到 schema/配置真源 |
| 为通过门禁而“作弊” | 删除测试、放宽 baseline、关闭 audit/改 deletion_policy、把内部校验改成跳过 | 基线只减不增、豁免需 owner/审批、mutation 测试验证门禁有效性、证据留痕 |
| 结构变更不同步 | 改了 schema 但忘迁移/快照/PG 路径，造成主库缺表或漂移 | 一个门禁串起 declaration/schema_lint/sync_schema/migration_policy；preflight 先拦住 |
| 运行态破坏 | 智能体直接对共享库做修数、状态跳转、批量回填，产生孤儿行或非法状态 | 默认只读/沙箱夹具；写操作走受控服务与幂等脚本；生产变更需人工审批 + 备份/回滚 |
| 虚假验证 | 主库空表/旧版本下测试全绿，误判链路可用 | 健康检查显式报告 migration_pending/空置链路；核心链路演练作为独立证据 |
| 上下文与交接丢失 | 多智能体接力修同一交易对象，规则理解漂移 | `--json` + `--handoff` 固定交接格式；单一入口 `metadata_gate`；基线/豁免库可审计 |

### 4.2 对智能体的治理协议要求（沿用并泛化 MGI 的 N-1~N-6）

1. **统一机器契约**：所有交易治理工具支持 `--json`、固定退出码（0 通过 / 1 违规 / 2 执行或配置错误）、稳定字段（issue/severity/rule_id/object/field/fix_hint/source_path）。
2. **每个问题给修复路径**：`fix_hint` 必须指向配置文件/schema/迁移/测试真源，避免智能体盲目重试或改错文件。
3. **反作弊与只减不增**：豁免基线只可减少；门禁自带 mutation/负向测试；禁止通过删除/弱化规则让门禁变绿；豁免与审批写入受版本控制的台账。
4. **机器可读交接**：`--handoff` 输出剩余待办、责任域（masterdata/transaction/domain）、下一步命令与阻塞原因，供下一智能体或人工接手。
5. **同一门禁复用于部署/运维**：迁移/发布前 preflight 与完成后 postcheck 复用同一检查；缺失迁移、孤儿行、快照漂移必须 fail-closed 或显式 blocked。
6. **人工审批边界（不可下放给智能体）**：
   - 新增/修改状态机豁免、audit 豁免、deletion_policy 例外；
   - 生产库数据修复/回填、状态强制跳转、批量撤销/作废；
   - 迁移或种子在主库执行、开关启用；
   - 关闭/修改门禁本身、调整 baseline。

### 4.3 智能体主体下的实施优先级

- **P0**：落“交易范围与豁免配置 + 通用契约门禁（TBG-01/02/03/05）+ `--json`/`fix_hint`/`--handoff` + baseline 只减不增 + mutation 测试”；先清理显式例外，不追求一次性零缺口。
- **P0**：把 10 张待迁移表/迁移版本差纳入 preflight；主库未应用迁移时健康检查输出 `migration_pending` 而非 PASS。
- **P1**：逐项确认状态机（55 + 12 + 30）、audit（24）、deletion（6）、UI（12）；同步补齐高风险的只读/快照契约与核心链路演练。
- **P1**：通用运行态采集器（孤儿、非法状态、快照回读、空置链路、豁免到期）+ 领域 lint 插件试点（库存/质量/财务各 1 条）。
- **P2**：把交易治理纳入扩展后的 `metadata_gate`/CI，并在部署与运维脚本中复用 preflight/postcheck；对外提供智能体交接清单与规则手册。

---

## 5. 结论

1. 交易业务数据与主数据是两套治理对象：交易数据目前结构化元数据较丰富（75 状态机、28 审批、179 审计、81 编号），但运行态极空（非空率 14%、业务单据/行仅 139 行）、缺表 10 张（迁移版本差）、状态机/审计/删除/守卫声明存在明显例外。
2. 通用性上，交易治理应采用“数据驱动范围与豁免 + 通用元数据门禁 + 通用运行态采集 + 领域 lint 插件”的分层框架；核心规则与对象清单不得硬编码模块逻辑，豁免必须显式、有 owner、可过期、只减不增。
3. 以智能体为主体时，必要性与风险都高于人工治理：智能体需要确定性 JSON 契约、明确修复路径、反作弊基线与观察证据，以及不可下放的人工审批边界；否则容易出现跳过状态机、关闭审计、修改 baseline、共享库修数造成孤儿/非法状态等系统性风险。
