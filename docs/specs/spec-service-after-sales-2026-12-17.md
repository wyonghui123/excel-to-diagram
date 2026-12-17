# 服务域售后（Entitlement / RMA / 返修 / 备件 / 计费）实施规格

> 日期：2026-12-17 ｜ 状态：Draft（实施级）｜ 已过「单一事实 + 元数据模型驱动」审视（2026-12-17），修订点见 §13
> 服务于：research-fusion-after-sales-service-2026-12-17.md
> 上游：spec-shared-service-center-object-model-2026-10-31.md（S11 entitlement 缺、SLA 单层）；spec-service-return-2026-11-19.md（服务退货仅红字 D1–D6）；spec-commerce-after-sales-customer-service-2026-12-17.md（共用底座契约 §1.2）
> 范围：服务域售后 = 服务权益（Entitlement）+ 安装基地（复用 `equipment`）+ RMA（返修 / 换货 / 退供应商 / 客户退回 / 备件交换）+ 返修 / 现场 / 退运路由 + 费用覆盖与开票（debrief → covered / billable → 红字或账单发票）。
> 非目标：不建万能售后引擎；不建交易域第二套退货引擎；不重造 `equipment` 为 installed_base；不重造工单 / 任务 / 审批 / 工单成本；不做客户自助门户（一期沿用 `case` / 客服入口）；服务退货不写库存直接入库（仅红字 + 退货执行走底座）；不建实时 IM。
> 置信度口径：厂商事实见研究文档；本文决策标「【决】」，推断标「【推】」。

---

## 0. 实现契约摘要（≤50 行）

1. **复用优先**：`service_request / service_request_line`、`work_order`（`order_type` 增 `depot_repair`；`source_demand_type` 若缺补 `service_request`；新增 `entitlement_id`、`rma_order_id`）、`equipment`（安装基地；**保修字段仅作同步输入，保修判定真源 = entitlement**）、`sla_coverage / sla_coverage_rule / sla_milestone`、`service_event`、`work_order_cost / work_order_cost_snapshot`、`customer_invoice`（credit_memo + `reversal_of_invoice_id`）、`order_processing_rule`、`case_action`（同 Spec 1）。
2. **新增对象**：`entitlement` + `entitlement_usage`（权益与用量台账）、`rma_order` + `rma_order_line`、`work_order_charge`（计费行，唯一金额真源；见 §2.4）。
3. **`equipment` 不新建 installed_base**；客户归属由 `entitlement.party_id` 承载；不新增 `owner_party_id`（一期）。
4. **Entitlement 判定**：`entitlement_service.check(party_id, equipment_id, service_type, at)`，优先级 `contract > warranty > subscription > goodwill`；**只读 entitlement**（不双读 `equipment.warranty_*` OR 兜底，保修已同步为 entitlement）；系统码 `ENTITLEMENT_*` 登记 error_codes + message catalog；覆盖比例 / 限额唯一真源 = `sla_coverage`，`entitlement.terms` 只放扩展条款。
5. **RMA 状态机**：`draft → submitted → authorized → in_transit → received → inspecting → dispositioned → (repairing → replaced / refunded) → closed`，旁路 `rejected / cancelled`；**处置真源 = `rma_order_line.disposition`**（复用既有处置语义 `repair / replace / restock / scrap / return_supplier / reject`），表头 `disposition_reason` 由行派生（全同取同值；混合为 `mixed`）。
6. **服务退货仅红字**：退款 / 退费只开 `customer_invoice(document_category=credit_memo, reversal_of_invoice_id=原发票)`；不写 `SalesOrderRefundService`；无原发票走 `create_credit_on_account`（沿用 spec-service-return D1–D6）。
7. **库存**：返修备件领用沿用 `inventory_issue` / `work_order_component`；RMA 收货 / 备件交换 / 报废通过 `InventoryPostingService`；`restock` 才回库。
8. **费用覆盖单一真源**：金额只落在计费对象——**方案 A（推荐）**：`work_order_charge` 为逐项计费行唯一真源（`covered_amount / billable_amount` 在此），`work_order_cost` / snapshot 为派生汇总，不可独立手输；方案 B（不建 charge）须以 `work_order_cost` 汇总为唯一真源、明细由 `work_order_component` + 工时重建；二选一在 T5 定案，禁止两处同时手输同一金额。
9. **开票**：billable 由 `customer_invoice(document_category=invoice)` 开账单，行来源 = `work_order_charge`；已收费后减免开 `credit_memo`（`reversal_of_invoice_id`）；bill-only 直接开票。
10. **SLA**：工单 `sla_milestone` 已有；`Waiting` / `holds` 暂停沿用 `holds` + `service_event`；`entitlement.sla_coverage_id` 决定规则；暂停开关走参数码 `service.sla.pause_on_waiting`。
11. **`case` 协同**：服务投诉 / 售后咨询 / 返修进度用 `case` + `HelpdeskService`（`domain='service'`）；`work_order.source_case_id` 已有；工作台动作台账复用 `case_action`。
12. **权限元数据驱动**：角色 `service_agent / service_supervisor / depot_technician / warranty_specialist / billing_clerk` 走权限元数据注册；goodwill / 超限 / 超预算走 `approval`。
13. **幂等**：`entitlement_no` / `rma_no` 唯一；`(source_type, source_id, rma_type)` 一单一次；用量 `unique(entitlement_id, work_order_id, usage_type)`；红字沿用 `uq_customer_invoice_reversal_of`；`finalize_costs` 已 finalized 返回既有快照。
14. **元数据登记**：新 schema / 枚举 / 错误码 / 参数 / 视图按 §2.7 六项登记；落地顺序 P0 = T1–T3；P1 = T4–T7；P2 = T8–T10。
15. **通用举证复用**：RMA 拒收 / 让步接收申诉、B2B 质量索赔 / 8D 等举证复用 Spec 1 §2.3 的 `case_evidence`（`subject_type='rma_order'` 等）+ `attachment_links`；不新建 RMA 举证表，不存文件本体。
16. **B2B 适用**：B2B 复用 `entitlement` / `rma_order` / `work_order_charge` / `credit_memo` / `sales_contract`；批量 RMA、批次 / 序列号、让步接收、质量索赔、rebate 回收为扩展点；不新造 `b2b` domain（§1.3）。

---

## 1. 边界与定位

### 1.1 与服务域既有模块、交易域售后的关系

| 模块 / 文档 | 本文关系 |
|---|---|
| `work_order` / `work_order_cost` / `work_order_component` / `inventory_issue` | 返修 / 现场执行的工单底座；本文只扩展字段 + 补 `finalize_costs` |
| `equipment` | 安装基地（序列号 / 保修起止 / 生命周期）；不新建 installed_base |
| `sla_coverage / sla_coverage_rule / sla_milestone` | 服务权益的 SLA 与覆盖比例来源；entitlement 可引用 |
| `customer_invoice`（credit_memo / reversal） | 服务退货 / 减免唯一财务出口（红字） |
| spec-service-return-2026-11-19 | 服务退货仅红字；本文复用其口径，不重开决策 |
| [spec-commerce-after-sales-customer-service-2026-12-17.md](spec-commerce-after-sales-customer-service-2026-12-17.md) | 交易域退货 / 退款；共用底座契约见其 §1.2 |

### 1.2 共用底座契约（与 Spec 1 §1.2 一致）

| 底座 | 服务域用法 | 约束 |
|---|---|---|
| 退运 / 退货执行 | `rma_order`（授权 / 在途 / 收货 / 检验 / 处置）；需退费只开红字；需退货执行时生成 `sales_orders(return)`（`retail_returns` 仅线下 POS，服务域不用） | 不直写交易域退货单 |
| 库存 | `InventoryPostingService`（回库 / 隔离 / 报废） | 只有过账写库存 |
| 财务 | `customer_invoice`（`credit_memo` / `invoice` / `reversal_of_invoice_id`） | 金额真值在财务单据；服务域不调 `SalesOrderRefundService` |
| 工单协同 | `case` + `case_message` + `HelpdeskService` | 工单只工作流 |
| 规则容器 | `sla_coverage / sla_coverage_rule / entitlement`；`order_processing_rule` 按 `rule_type` 隔离 | 服务域规则不命中交易域 |
| 任务 / 审批 | `tasks` + `approval` + `holds` | 超限 / goodwill / 超预算必审批 |
| 知识 | `kb_article`（服务分类 / sensitivity） | 不跨域混检 |
| 审计 | `audit_logs` + `service_event` + `case_action`（工作台动作） | 动作必留痕 |

### 1.3 B2B 适用性与通用举证

- **B2B 复用同一底座**：`entitlement`（`contract_id → contract / sales_contract`、`sales_order_id`）、`rma_order` / `rma_order_line`（按 `sales_channel=b2b` 的销售单建单）、`work_order_charge` / `finalize_costs`、`customer_invoice(credit_memo, reversal_of_invoice_id)` 均不区分 B2C / B2B；不新建 B2B 售后表 / 引擎 / domain。
- **差异点落扩展位**：① 权益优先级与覆盖条款由 `contract` / `sla_coverage` 驱动（B2B 合同覆盖默认优先于保修）；② 退费默认红字（服务域本就仅红字，与 B2B 口径一致）；③ B2B 专属形态——批量 RMA / 退货授权、批次 / 序列号追溯、让步接收（`disposition=accept_with_concession` 可作行级处置值扩展）、质量索赔（8D / 责任判定）、rebate 回收、对账单调整——分别落 RMA / 财务 / 既有 `quality` 域，不另建售后引擎。
- **通用举证**：RMA 拒收 / 让步接收申诉（`scene=rma_appeal`）、B2B 质量索赔 / 8D（`scene=quality_claim`）、客服投诉（`scene=complaint`）统一写 `case_evidence`（`subject_type='rma_order' | 'work_order' | 'sales_order'` + `subject_id`，`case_id` 可空），文件经 `attachments` + `attachment_links(target_type='case_evidence')`；不建 RMA 专属举证表。
- **边界**：B2B 合同账本（blanket / standing / call-off）为 `docs/TODOS.md` G-10 订单侧缺口，不阻塞服务售后；质量索赔走既有 `quality` 域（`case_type.domain='quality'`）。

---

## 2. 对象模型

### 2.1 复用对象（字段核对后按需补，不重建）

| 对象 | 关键字段（已有） | 本文用途 |
|---|---|---|
| `equipment` | `equipment_no / name / asset_class / equipment_kind / criticality / lifecycle_status / operational_status / org_id / location_id / parent_equipment_id / item_id / serial_number_id / supplier_party_id / manufacturer / model_no / serial_no_text / warranty_start / warranty_end / service_start / service_end / retirement_*` | 安装基地；**保修字段仅作同步输入**：create/update 时 upsert `entitlement(coverage_type=warranty, source_type=equipment, source_id=equipment_id)`，判定只读 entitlement（§4.1） |
| `service_request` / `service_request_line` | `request_no / status(draft/submitted/approved/rejected/completed/closed/cancelled) / priority / requester_org_id / provider_org_id / requester_party_id / need_date / closed_at` | 服务受理入口；可转 `work_order` |
| `work_order` | `order_type(service/production/repair/install/maintenance)`、`source_demand_type`、`priority`、`channel`、`status(New/In Progress/Waiting/Resolved/Closed/Cancelled)`、`coverage_id`、`asset_ref`、`source_case_id`、`failure_required`、`failure_code`、`reopen_count`、`cost_finalized_at`、`budget_amount / budget_currency / budget_override_task_id` | 返修 / 现场 / 安装工单 |
| `work_order_equipment` | `work_order_id / equipment_id / is_primary / sequence / note` | 工单关联设备（安装基地） |
| `work_order_component` | `component_item_id / qty_required / qty_issued / qty_consumed / issue_unit_cost / issue_cost_amount` | 备件清单与领用 |
| `work_order_cost` / `work_order_cost_snapshot` | `material_actual_amount / labor_minutes / labor_actual_amount / outsourced_actual_amount / overhead_allocated / total_actual_amount / cost_status(draft/finalized) / cost_finalized_at / finalized_total_amount / finalized_covered_amount / finalized_billable_amount / finalized_at / snapshot_id` | 费用覆盖与开票依据；**schema 已有，服务层尚无 finalize 实现** |
| `sla_coverage / sla_coverage_rule / sla_milestone` | 覆盖比例（labor / parts / freight / 限额）、按 severity / channel 的首响与解决分钟 | 权益覆盖与 SLA 计时 |
| `service_event` | `work_order_id / event_type(create/accept/start/hold/resume/resolve/close/cancel/sla_trace/…) / occurred_at / actor / payload / dedupe_key` | 审计 / 时间线；新增事件类型见 §2.5 |
| `customer_invoice` | `document_category(invoice/credit_memo/debit_memo/cancellation) / status(draft/submitted/posted/cancelled/reversed) / reversal_of_invoice_id / reversal_reason`；唯一约束 `uq_customer_invoice_reversal_of` | 账单 / 红字 / 贷项 |
| `inventory_issue / inventory_issue_line` | 备件出库 | 返修领料 |

### 2.2 新增表 `entitlement` + `entitlement_usage`

`entitlement`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `entitlement_no` | string | 唯一 |
| `party_id` | int | 客户（客户归属承载） |
| `equipment_id` | int null | 设备（序列号级权益） |
| `contract_id` | int null | 引用既有 `contract` |
| `sales_order_id` | int null | 来源销售单 |
| `coverage_type` | enum(locked) | `warranty / service_contract / subscription / goodwill` |
| `service_type` | enum(locked) | `repair / maintenance / install / calibration / inspection / replacement / all` |
| `sla_coverage_id` | int null | 关联 SLA 覆盖模板（**覆盖比例 / 限额唯一真源**） |
| `start_at / end_at` | datetime | 权益期间 |
| `status` | enum(locked) | `draft / active / expired / suspended / revoked` |
| `source_type` | enum(locked) | `equipment / sales_order / contract / manual` |
| `source_id` | int null | |
| `max_amount / currency` | decimal / string | 金额上限（按次 / 按金额） |
| `terms` | JSON | **仅扩展条款**：`deductible / exclusions / per_order_cap / visit_limit / waiting_days`；不放覆盖比例与 limit（真源 = `sla_coverage`） |
| `note` | string(500) | |
| `created_at / updated_at` | datetime | |

- **不设 `consumed_amount` 列**（冗余易漂移）：已用 = `SUM(entitlement_usage.amount)`，查询 / 判定时聚合。
- 约束：唯一 `entitlement_no`；索引 `(tenant_id, party_id, equipment_id, status)`、`(equipment_id, coverage_type, status)`；`status` 由到期扫描（`tasks` / 定时 job）置 `expired`。

`entitlement_usage`（用量台账，append-only）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `entitlement_id` | int | |
| `work_order_id` | int null | 关联工单 |
| `rma_order_id` | int null | 关联 RMA |
| `usage_type` | enum(locked) | `covered_amount / visit / order` |
| `amount` | decimal | `covered_amount` 时为金额；次数类为 1 |
| `currency` | string | |
| `occurred_at` | datetime | |
| `source_event` | string | `service_event` / 审计关联 |

- 约束：`unique(entitlement_id, work_order_id, usage_type)`（幂等）；只追加，撤销走反向行 + 审批（不改历史）。
- 写入时机：`finalize_costs` 落 `covered_amount` 后记 1 行；校验 `SUM(amount) + 本次 ≤ max_amount`。

### 2.3 新增表 `rma_order` + `rma_order_line`

`rma_order`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `rma_no` | string | 唯一 |
| `rma_type` | enum(locked) | `repair_return / exchange / return_to_supplier / customer_return / part_exchange` |
| `source_type` | enum(locked) | `work_order / sales_order / service_request / manual` |
| `source_id` | int null | |
| `case_id` | int null | 客服 / 售后 case |
| `party_id` | int null | 客户 |
| `equipment_id` | int null | 设备 |
| `sales_order_id` | int null | 原销售单（退费 / 红字参照） |
| `entitlement_id` | int null | 适用权益 |
| `ship_from_type` | enum(locked) | `customer / depot / supplier` |
| `ship_from_location_id` | int null | |
| `ship_to_type` | enum(locked) | `depot / supplier / customer / scrap` |
| `return_location_id` | int null | 收货仓 / 返修仓 |
| `status` | enum(locked) | 见 §3.2 |
| `carrier / tracking_no` | string | 退回物流 |
| `shipped_at / received_at / received_by` | datetime / int | 发出 / 收货 |
| `inspection_result` | enum(locked) | `pass / fail / partial` |
| `disposition_reason` | enum(locked) null | **派生**：由行 `disposition` 汇总（全同取同值；混合为 `mixed`；未处置为 null）；不独立手填 |
| `disposition_at / disposition_by` | datetime / int | |
| `deadline_at` | datetime null | 退运 / 返修时限 |
| `note` | string(500) | |
| `created_at / updated_at` | datetime | |

- **不设 `linked_*_id` 反向引用**（易漂移）：下游持 source ref——`work_order.rma_order_id`、`sales_orders.source_*` / 退货单来源、`customer_invoice.source_type='rma_order' + source_id`；RMA 侧查询派生。需要「是否已建下游」的判定以查询结果为准，未建不得置 `closed`（I-4）。
- 约束：唯一 `rma_no`；幂等 `(source_type, source_id, rma_type)` 至多 1 条（`manual` 除外）；索引 `(status, deadline_at)`、`(case_id)`、`(equipment_id)`。

`rma_order_line`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `rma_order_id` | int | |
| `line_no` | int | |
| `item_id` | int null | 物料 / 备件 |
| `description` | string | 序列号 / 批次 / 故障描述 |
| `qty` | decimal | |
| `serial_no` | string null | |
| `defect_code` | string null | 引用既有故障字典（`case_type.defect_enum_type_id` 指向的 `enum_type` / `failure_code`），**不新建故障码表** |
| `disposition` | enum(locked) | `repair / replace / restock / scrap / return_supplier / reject`（**处置真源**，行级） |
| `repair_action` | string null | |
| `replacement_item_id` | int null | 换货物料 |

- **不设 `charge_amount / covered_amount`**：金额唯一真源在计费对象（`work_order_charge`，见 §2.4）；RMA 侧展示按 `work_order.rma_order_id` 聚合派生。

### 2.4 费用模型：`work_order_charge`（计费唯一真源）+ `work_order_cost`（派生汇总）【决】

**方案 A（推荐，本文采用）**：`work_order_charge` 为逐项计费行唯一真源；`work_order_cost` / `work_order_cost_snapshot` 只做汇总派生，不可独立手输。

`work_order_charge`（新增）：

| 字段 | 说明 |
|---|---|
| `work_order_id / charge_type(labor/parts/travel/diagnostic/other) / description / qty / unit_price / amount / currency` | 计费项（枚举 locked inline） |
| `coverage_type(covered/warranty/contract/billable/goodwill)` | 覆盖判定（locked inline） |
| `covered_amount / billable_amount` | 拆分（`amount = covered + billable`） |
| `entitlement_id` | 判定依据 |
| `source_type / source_id` | `work_order_component` / `inventory_issue_line` / `labor_log` / 手工 |
| `invoiced_flag / customer_invoice_line_id` | 开票回填 |

`finalize_costs(work_order_id)`：
- 汇总 `total_actual = Σ charge.amount`（校验与 `material_actual + labor_actual + outsourced_actual + overhead_allocated` 一致，否则拒绝 finalize）；`finalized_covered_amount = Σ charge.covered_amount`；`finalized_billable_amount = Σ charge.billable_amount`；写 `finalized_*`、`cost_status=finalized`、`cost_finalized_at`；生成 `work_order_cost_snapshot`；幂等（已 finalized 返回既有快照）。
- 写 `entitlement_usage`（`usage_type=covered_amount`，`unique(entitlement_id, work_order_id, usage_type)`）。
- 禁止两处手输同一金额：`work_order_cost` 汇总字段只能由 `finalize_costs` 写入（schema 保留，写入入口收口）。

**方案 B（不采用，留作 T5 回退）**：不建 `work_order_charge`，`work_order_cost` 汇总为唯一真源，明细由 `work_order_component` + 工时记录重建；若 T5 证明逐项拆分无业务必要，可切 B，但不得 A/B 并存。

### 2.5 `work_order` 扩展与事件

- `order_type` 枚举增 `depot_repair`（返修仓维修）。
- `source_demand_type` 若缺 `service_request` 则补。
- 新增字段：`entitlement_id`（int null）、`rma_order_id`（int null，引用 `rma_order`，单向）、`service_type`（enum，可空）。
- `service_event.event_type` 新增：`rma.created / rma.authorized / rma.received / rma.dispositioned / rma.closed`、`wo.cost_finalized`、`wo.invoiced`、`entitlement.used`（替代 `entitlement.consumed`，对应用量台账）、`wo.sla_paused / wo.sla_resumed`。

### 2.6 枚举与字典分层

| 层 | 机制 | 本 spec 内容 |
|---|---|---|
| 状态机 / 行为绑定枚举 | schema inline enum（locked） | `entitlement.coverage_type / service_type / status / source_type`、`entitlement_usage.usage_type`、`rma_order.rma_type / source_type / ship_from_type / ship_to_type / status / inspection_result / disposition_reason`、`rma_order_line.disposition`、`work_order_charge.charge_type / coverage_type` |
| 业务字典（可扩） | `enum_type / enum_value`（extensible） | `defect_code`（复用既有故障字典）、`rma_reject_reason`、`entitlement_adjust_reason`（新建，种子化）、`case_evidence_scene` / `case_evidence_type`（Spec 1 §2.3 统一维护，服务域复用） |
| 系统错误码 | `meta/core/error_codes.py` + message catalog | `ENTITLEMENT_*`（§4.1，locked，每码一条文案） |
| 阈值 / 开关 | `parameter_reader.read_parameter` | `service.rma.replace_cost_ratio`、`service.goodwill_approval_amount`、`service.rma.deadline_hours`、`service.sla.pause_on_waiting`、`service.rma.diagnostic_fee` |

### 2.7 元数据登记清单（所有 schema / 枚举 / 错误码 / 参数改动必附）

1. `python -m meta.tools.sync_schema`（DDL 同步，禁止手写迁移偏离 schema）。
2. `python tools/gen_tenant_tables.py`（新表注册到 `meta/core/tenant_tables_generated.py`）。
3. `python tools/gen_uid_type_codes.py`（新单据编号类型注册到 `meta/uid_type_codes.yaml`：`entitlement_no`、`rma_no`）。
4. message catalog（`meta/messages/*.yaml` + `meta/core/error_codes.py`）登记 `ENTITLEMENT_*` 文案。
5. `meta/tools/declaration_gate.py`（声明门禁：新 schema 字段 / 枚举 / 权限声明完整）。
6. ui view config 校验（`meta/tools/validate_ui_view_config.py`，工作台视图配置）。
7. 权限 / 角色 / 菜单元数据注册（`service_rma` 等，不在代码硬编码角色判断）。

---

## 3. 状态机

### 3.1 `entitlement`

```
draft → active → expired（到期扫描）
              ├→ suspended（审批 / 欠款 / 争议）→ active
              └→ revoked（终止）
```

- `active` 进入条件：`start_at <= now < end_at` 且来源单据有效。
- 到期由定时任务 / `tasks` 扫描置 `expired`，并写 `audit_logs`。
- `revoked / suspended` 不可被 `check` 命中为可覆盖（除非审批放行 goodwill）。

### 3.2 `rma_order`

```
draft → submitted → authorized → in_transit → received → inspecting → dispositioned
                                                     ├→ repairing → closed
                                                     ├→ replaced  → closed
                                                     ├→ restocked → closed
                                                     ├→ scrapped  → closed
                                                     └→ return_supplier → closed
      任意未关闭态 → rejected / cancelled
```

- `submitted` 需通过 `entitlement_service.check`（或标记 billable / goodwill 并审批）。
- `authorized` 生成退货授权号 / 面单指引；`in_transit` 填物流；`received` 收货（仓库 / 返修仓）→ `InventoryPostingService` 过账（如适用）；`inspecting` 检验结果；`dispositioned` 以**行级 `rma_order_line.disposition`** 为真源（全部行处置完才置 `dispositioned`，表头 `disposition_reason` 派生）→ 生成下游：
  - `repair` → `work_order(order_type=depot_repair, rma_order_id, source_demand_type=manual)`；
  - `replace` → 换货发出（`sales_order` exchange 或出库单）+ `rma_order_line.replacement_item_id`；
  - `restock` → 回库过账；
  - `scrap` → 报废过账；
  - `return_supplier` → 供应商退货（`external_work_order` 或 `rma_type=return_to_supplier` 关联）；
  - `reject` → 关闭并通知（可开 billable 诊断费）。
- 退费路径：需要退费时只开 `customer_invoice(credit_memo, reversal_of_invoice_id=原发票)`；无原发票走 `create_credit_on_account`；如需退货执行（非退费）生成 `sales_orders(return)`（`retail_returns` 仅线下 POS，服务域不用）。
- 下游引用：下游单据持 source ref（`work_order.rma_order_id`、`customer_invoice.source_type='rma_order' + source_id`），RMA 不存 `linked_*_id`；`close` 校验下游单据已存在且状态有效，失败不置 `closed`（F-E-7 不伪造完成）。

### 3.3 与工单状态映射

| `rma_order` | `work_order` | 说明 |
|---|---|---|
| `received / inspecting` | `New / In Progress` | 返修工单创建前 |
| `dispositioned(repair)` | `New → In Progress → Resolved → Closed` | 返修工单走既有 6 态 |
| `closed` | `Closed` + `cost_finalized_at` 非空 | 费用已结算 |
| `rejected / cancelled` | `Cancelled`（如已建工单） | |

### 3.4 服务退货仅红字

- 服务退货 / 减免的财务出口唯一为 `customer_invoice(credit_memo)`；不调用 `SalesOrderRefundService`、不写退款流水。
- 红字必须带 `reversal_of_invoice_id` + `reversal_reason`（沿用 `uq_customer_invoice_reversal_of`）；无原发票 → `create_credit_on_account` 或手工调整单。
- 红字金额 ≤ 原发票可红冲余额；红字以 `source_type='rma_order' + source_id` 反查（不回填 `linked_credit_memo_id`）。

---

## 4. 规则与算法

### 4.1 权益判定 `entitlement_service.check`【决】

输入：`party_id`、`equipment_id`、`service_type`、`at`、`order_id?`、`amount?`。
输出：`{ covered, code, entitlement_id, coverage_type, sla_coverage_id, limits:{labor/parts/freight/limit}, reasons[] }`。

判定顺序：
1. 按 `equipment_id` / `party_id` / `sales_order_id` 查 `status=active` 且 `start_at <= at < end_at` 的 entitlement。
2. 优先级：`service_contract > warranty > subscription > goodwill`；同级取 `end_at` 最晚。
3. 检查 `service_type` 覆盖（`all` 视为全覆盖）；不覆盖 → `ENTITLEMENT_NOT_COVERED_SERVICE`。
4. 检查 `terms` 扩展条款（排除项 / 免赔额 / 每单上限 / 次数）与 `max_amount`（已用 = `SUM(entitlement_usage.amount)`）→ 超限 `ENTITLEMENT_LIMIT_EXCEEDED`。
5. 检查 `sla_coverage` 有效性与 `active`。
6. **只读 entitlement**：保修来源由 `equipment.warranty_start/end` 同步为 `entitlement(coverage_type=warranty, source_type=equipment)`（create/update 时 upsert，T2 回填），`check` 不再双读 `equipment.warranty_*` 做 OR 兜底；无 entitlement → `ENTITLEMENT_OUT_OF_WARRANTY`（可走 billable，需客户确认 / 审批）。

拒绝码（系统码，locked，登记 `error_codes` + message catalog）：`ENTITLEMENT_NO_ENTITLEMENT / ENTITLEMENT_OUT_OF_WARRANTY / ENTITLEMENT_EXPIRED / ENTITLEMENT_NOT_YET_EFFECTIVE / ENTITLEMENT_NOT_COVERED_SERVICE / ENTITLEMENT_SUSPENDED / ENTITLEMENT_REVOKED / ENTITLEMENT_LIMIT_EXCEEDED / ENTITLEMENT_EXCLUDED_ITEM / ENTITLEMENT_EQUIPMENT_NOT_FOUND / ENTITLEMENT_PARTY_MISMATCH`。

### 4.2 费用覆盖与 billable

- 逐项：`covered_amount = min(charge_amount, limit_remaining) × coverage_percent`（比例来自 `sla_coverage` 的 labor / parts / freight；goodwill 需审批后按审批金额）；`billable_amount = charge_amount − covered_amount`（含免赔额）；写 `work_order_charge`。
- 汇总：`finalize_costs` 只做 Σ 汇总（§2.4），不二次计算覆盖。
- 用量：`finalize_costs` 后向 `entitlement_usage` 追加 1 行（`usage_type=covered_amount`，幂等 `unique(entitlement_id, work_order_id, usage_type)`）；已用额度 = `SUM(amount)`，不存冗余列。
- 超 `budget_amount` 触发 `work_order.budget_override_task_id` 审批（已有字段）；goodwill 权益创建 / 修改走 `approval`。
- 输出 `work_order_cost_snapshot` 作为不可变快照；后续红字 / 调整不改快照，走红字或调整单。

### 4.3 开票

- billable > 0 → `customer_invoice(document_category=invoice)`；行来源 = `work_order_charge`（`billable_amount > 0` 且 `invoiced_flag=false`）；开票后回填 `invoiced_flag / customer_invoice_line_id`。
- bill-only（无工单 / 纯计费）→ 直接 `customer_invoice`，`source_type=manual/rma_order`。
- 退费 / 减免 → `credit_memo`（§3.4）。
- 发票过账后不可改；错误走红字冲销（`reversal_of_invoice_id`）。

### 4.4 SLA 暂停与升级

- `work_order.status='Waiting'` 或 `holds` 生效 → 暂停 `sla_milestone` 计时，写 `service_event(wo.sla_paused)`；恢复写 `wo.sla_resumed`，累计暂停时长不扣减。
- 返修在 `rma_order.status ∈ {in_transit, received, inspecting}` 等客户 / 物流等待期不计入返修 SLA（开关参数码 `service.sla.pause_on_waiting`，走 `parameter_reader`）。
- 首次响应 / 解决超时 → 升级（`escalate` / `tasks`）+ `audit_logs`；`reopen_count` 沿用已有。

### 4.5 路由（返修 vs 现场 vs 供应商）

| 条件 | 路由 |
|---|---|
| 维修费 > 替换成本 × `service.rma.replace_cost_ratio` | 建议 replace（阈值参数码） |
| 需返厂 / 返修仓 | `rma_order(rma_type=repair_return)` → `work_order(depot_repair)` |
| 现场可修 | `work_order(order_type=repair/install/maintenance)`，`source_demand_type` 已有 |
| 供应商保修 | `rma_type=return_to_supplier` + `external_work_order`（若已有） |
| 备件先发后返 | `rma_type=part_exchange`（旧件退回时限 `deadline_at`，默认 `service.rma.deadline_hours` + `tasks`） |

参数码（统一 `parameter_reader.read_parameter`）：`service.rma.replace_cost_ratio`、`service.rma.deadline_hours`、`service.goodwill_approval_amount`、`service.sla.pause_on_waiting`、`service.rma.diagnostic_fee`。业务代码不写死阈值。

---

## 5. 接口清单

### 5.1 服务层（`meta/services/`）

| 方法 | 服务 | 说明 |
|---|---|---|
| `create / update / activate / suspend / revoke / expire_due` | `entitlement_service`（新） | 权益维护（equipment 保修同步 upsert 走这里） |
| `check(party_id, equipment_id, service_type, at, ...)` | 同上 | 判定（§4.1，只读 entitlement） |
| `record_usage(entitlement_id, usage_type, amount, work_order_id)` | 同上 | 追加 `entitlement_usage`（幂等 unique 键） |
| `used_amount(entitlement_id)` | 同上 | `SUM(entitlement_usage.amount)` |
| `create(payload) / authorize / reject / cancel` | `rma_service`（新） | RMA 建单 / 授权 |
| `mark_shipped / receive / inspect / disposition` | 同上 | 物流 / 收货 / 检验 / 行级处置（表头派生） |
| `close(rma_id)` | 同上 | 校验下游单据已存在（按 source ref 反查） |
| `add_charge / finalize_costs(work_order_id)` | `work_order_cost_service`（新或扩展工单服务） | `work_order_charge` 计费行 + Σ 汇总 + 快照 + `entitlement_usage` |
| `create_credit_from_invoice / create_credit_on_account` | `customer_invoice_service`（已有） | 红字 |
| `create_invoice(...)` | 同上 | 账单发票（行来源 `work_order_charge`） |
| `propose_case_action / execute_case_action` | `case_action` 服务（同 Spec 1） | 工作台动作台账 |
| `submit_evidence / list_evidence / set_result` | `case_evidence_service`（Spec 1 通用） | RMA 申诉 / 让步接收 / 质量索赔举证（`subject_type='rma_order'` 等，文件走 `attachment_links`） |
| `open_ticket / reply / claim / assign / escalate / resolve / close / reopen / scan_sla` | `HelpdeskService`（已有） | 服务域 case |

### 5.2 HTTP

- 权益：`GET/POST /api/v1/service/entitlements`、`GET /api/v1/service/entitlements/{id}`、`POST /api/v1/service/entitlements/check`、`POST /api/v1/service/entitlements/{id}/{activate|suspend|revoke}`。
- RMA：`GET/POST /api/v1/service/rma-orders`、`GET /api/v1/service/rma-orders/{id}`、`POST /api/v1/service/rma-orders/{id}/{authorize|reject|cancel|ship|receive|inspect|disposition|close}`。
- 工单费用：`POST /api/v1/service/work-orders/{id}/finalize-costs`、`POST /api/v1/service/work-orders/{id}/invoice`。
- 红字 / 发票：复用 `/api/v1/finance/customer-invoices/*`（按现有命名）。
- 举证：`GET/POST /api/v1/service/rma-orders/{id}/evidence`（内部委托 `case_evidence_service`，`subject_type='rma_order'`）；通用接口 `/api/v1/cases/{id}/evidence` 可选。
- 复用：`/api/v1/helpdesk/*`、`/api/v1/self/help/*`。

### 5.3 幂等

- `entitlement_no` 唯一；`rma_no` 唯一；`(source_type, source_id, rma_type)` 唯一；`finalize_costs` 幂等（已 finalized 返回既有快照）；红字 `uq_customer_invoice_reversal_of`；用量 `unique(entitlement_id, work_order_id, usage_type)`；工作台动作 `case_action.dedupe_key`。

---

## 6. 权限 / 审计

| 角色 | 权限码 |
|---|---|
| `service_agent` | `service_case:view/reply/claim/close`、`entitlement:view`、`rma:create/view` |
| `service_supervisor` | 上述 + `entitlement:create/update/approve`、`rma:authorize/reject/disposition`、`work_order_cost:finalize`、`service_stats:view` |
| `warranty_specialist` | `entitlement:view/create/update`、`rma:authorize`、`work_order_cost:finalize` |
| `depot_technician` | `rma:receive/inspect/disposition`、`work_order:execute` |
| `billing_clerk` | `customer_invoice:view/create/credit_memo`（沿用已有权限码） |

- 权限码 / 角色 / BO 菜单走现有权限元数据注册（不在代码硬编码角色判断）；菜单 `service_rma`（`skip_auto_menu` 视约定）。
- goodwill 权益 / 超限 / 超预算 → `approval`（`approval_rules` 配置）。
- 审计：`audit_logs` + `service_event` + `case_action`；权益变更、RMA 处置、费用 finalize、红字 / 发票均留痕。
- PII：沿用既有 pii 元数据 + `PII_KEY_HINTS`；客户联系方式脱敏；`equipment` 序列号 / 资产信息按 `sensitivity` 控制。

---

## 7. 工作台（服务台 / 返修仓 / 技师）

- **服务台**：权益查询（按客户 / 设备 / 序列号）、RMA 列表（状态 / 时限 / 是否超期）、一键建 RMA、转工单、关联 case。
- **返修仓**：待收货 / 待检验 / 待处置队列；扫码收货（`tracking_no` / `rma_no`）；处置动作 + 库存过账；超期提醒。
- **技师 / 返修工单**：`work_order(depot_repair)` 执行、备件领用、工时记录；完成后 `finalize_costs` 预览 covered / billable。
- **计费**：待开票 billable 列表、红字入口、快照对比。
- 读模型：`rma_workbench_view` 为**查询投影**（BO 查询 + view config + data permission，不落表、不双写）；BO 菜单 `service_rma`（`skip_auto_menu` 视约定）。
- 工作台写动作一律委托领域服务并落 `case_action`（同 Spec 1 §5.1）；不直写权益 / RMA / 计费 / 发票。
- RMA 详情侧栏「证据」Tab 复用 `case_evidence`（`subject_type='rma_order'`，`scene` 含 `rma_appeal / quality_claim`），文件走 `attachment_links`。

---

## 8. 分期与任务卡

| 卡 | 期 | 内容 | 涉及文件 | 验收 |
|---|---|---|---|---|
| **T1** | P0 | `entitlement` + `entitlement_usage` 表 + 枚举 + `entitlement_service`（CRUD + `check` + `record_usage` + 到期扫描）；`ENTITLEMENT_*` 错误码 + message catalog；参数码注册；6 项元数据登记 | 新 schema、迁移（序号 ≥ v599 顺延）、`error_codes` / messages、参数元数据、服务、API、单测 | 拒绝码全覆盖；优先级正确；到期置 expired；用量可聚合；直接查 DB 验证 |
| **T2** | P0 | `equipment` 保修字段 → entitlement 同步 upsert（create/update + 历史回填）；`equipment` 不加 `owner_party_id` | 服务 / 迁移脚本 | 老设备有 seed entitlement；`check` 只读 entitlement；不新建 installed_base |
| **T3** | P0 | `rma_order` + `rma_order_line` + `rma_service`（建单 / 授权 / 拒绝 / 取消 / 幂等）；行级 `disposition`；`defect_code` 复用既有字典；6 项元数据登记 | 新 schema、迁移、服务、API | 状态机正确；幂等键生效；`submitted` 必过权益或标记 billable；表头无 `linked_*` |
| **T4** | P1 | 收货 / 检验 / 行级处置（表头派生）+ 库存过账 + 下游联动（工单 / 换货 / 退供应商 / 红字） | `rma_service`、`InventoryPostingService`、`customer_invoice_service` | 处置生成下游单据；下游持 source ref；失败不置 closed；库存流水可查 |
| **T5** | P1 | `work_order` 扩展（`depot_repair`、`entitlement_id`、`rma_order_id`）+ `work_order_charge` + `finalize_costs`（Σ 汇总 + 快照 + 用量）；方案 A/B 定案 | schema、迁移、工单服务 | 方案 A 唯一金额真源；`work_order_cost` 仅由 finalize 写；covered / billable 与权益一致；幂等 |
| **T6** | P1 | 开票 / 红字联动（billable → invoice，行来源 `work_order_charge`；退费 → credit_memo；bill-only） | 财务服务、RMA 服务 | 红字带 `reversal_of_invoice_id`；金额不超原发票余额；`invoiced_flag` 回填 |
| **T7** | P1 | 服务域 case 种子（`domain='service'`，同步 `DOMAIN_WHITELIST`）+ SLA 暂停 / 升级（`Waiting` / `holds`，开关 `service.sla.pause_on_waiting`）+ 业务字典 `enum_type` 种子 | `case_type` 迁移、工单 / SLA 服务 | 暂停 / 恢复事件可查；超时升级；字典可扩 |
| **T8** | P2 | 路由规则（返修 / 现场 / 供应商 / 换货阈值参数码）+ 备件交换时限 | 规则服务、参数元数据、迁移 | 各路由可参数覆盖；超期任务生成 |
| **T9** | P2 | 供应商退货协同（`external_work_order` / 供应商 RMA） | RMA 服务、供应商协同 | 外部单号回填；对账可查 |
| **T10** | P2 | 工作台（服务台 / 返修仓 / 计费）+ 查询投影 + 看板（权益覆盖率 / 返修周期 / 费用覆盖比） | BO view config、报表 | 无物理读模型表；只读可重建；指标口径固定 |

依赖：T3 依赖 T1；T4 依赖 T3；T5 依赖 T1 + T3；T6 依赖 T5；T7 可与 T4 并行；T8–T10 依赖 P1 完成。所有 schema / 枚举 / 错误码 / 参数改动卡必须附 §2.7 元数据登记。

---

## 9. 验收与测试点（统一走 `python d:\filework\test.py`）

1. 权益：无 / 过期 / 未生效 / 暂停 / 撤销 / 超限 / 排除项 / 设备不存在 / 客户不匹配 各 1 用例；优先级 `contract > warranty > subscription > goodwill`；拒绝码有 message catalog 文案；`check` 不读 `equipment.warranty_*` 兜底。
2. RMA：状态机全路径；非法迁移拒绝；幂等重复提交只 1 条；表头 `disposition_reason` 由行派生（混合为 `mixed`）。
3. 处置：`repair` 建返修工单；`replace` 建换货单；`restock` 回库过账；`scrap` 报废过账；`return_supplier` 关联供应商单；`reject` 可开诊断费。
4. 红字：`reversal_of_invoice_id` 必填；超余额拒绝；无原发票走 `create_credit_on_account`；服务域不出现 `SalesOrderRefundService` 调用。
5. 费用：`work_order_charge` 为唯一金额真源；`finalize_costs` 仅 Σ 汇总；`work_order_cost` 不可独立手输；`entitlement_usage` 幂等累加、已用额度可聚合；快照不可变。
6. SLA：`Waiting` / `hold` 暂停、恢复累计正确；`service.sla.pause_on_waiting` 可参数覆盖；超时升级有记录。
7. 审计：权益、RMA、费用、发票动作均有 `audit_logs` / `service_event`；工作台动作落 `case_action`。
8. 边界：服务域规则不命中交易域；未新增 installed_base / service_ticket / 万能售后引擎；投影不落表。

---

## 10. 不变量

- **I-1** 服务退货 / 减免仅红字（`customer_invoice.credit_memo`），不写交易域退款（spec-service-return D1–D6）。
- **I-2** 安装基地 = `equipment`；客户归属由 `entitlement.party_id` 承载，不重建设备表。
- **I-3** 库存唯一写入方 `InventoryPostingService`；`restock` 才回库。
- **I-4** 下游单据未创建，`rma_order` 不得置 `closed`（按 source ref 反查，不伪造完成）。
- **I-5** `finalize_costs` 幂等；已 finalized 不重算（修正走审批 + 红字 / 调整）。
- **I-6** 权益 `check` 为唯一判定出口；无权益默认 `ENTITLEMENT_OUT_OF_WARRANTY`，billable / goodwill 需审批。
- **I-7** 规则按域隔离；服务域不命中 `order_processing_rule` 交易域动作。
- **I-8** 动作必留痕；PII 沿用 `PII_KEY_HINTS` 脱敏。
- **I-9** 已用额度唯一真源 = `entitlement_usage` 台账（append-only）；`entitlement` 不存 `consumed_amount` 冗余列。
- **I-10** 覆盖比例 / 限额唯一真源 = `sla_coverage`；`entitlement.terms` 只放扩展条款。
- **I-11** 保修判定唯一真源 = entitlement（由 `equipment.warranty_*` 同步）；`check` 不双读设备表。
- **I-12** 计费金额唯一真源 = `work_order_charge`（方案 A）；`work_order_cost` / snapshot 为派生汇总，禁止两处手输。
- **I-13** 处置唯一真源 = `rma_order_line.disposition`；表头 `disposition_reason` 派生。
- **I-14** 引用单向：下游持 source ref（`work_order.rma_order_id`、`customer_invoice.source_type/source_id`）；RMA 不存 `linked_*_id`。
- **I-15** 故障码 / 拒绝原因复用业务字典 `enum_type`，不新建故障码表；系统码进 `error_codes` + message catalog。
- **I-16** 阈值 / 开关唯一真源 = 参数注册表（`parameter_reader`）；业务代码不写死数字。
- **I-17** 工作台读模型为查询投影，不落表、不双写；写动作落 `case_action` 并委托领域服务。
- **I-18** 服务域举证唯一真源 = 通用 `case_evidence` + `attachment_links(target_type='case_evidence')`；不建 RMA 专属举证表，不存文件本体。

---

## 11. 待裁决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | `work_order_charge` 是否建（方案 A/B） | 推荐方案 A：charge 为唯一金额真源，cost 只派生；T5 定案，禁止并存 |
| Q2 | `equipment` 是否加 `owner_party_id` | 一期不加以免改既有数据；由 entitlement / sales_order 反查；不足再 T2 加 |
| Q3 | 保修期是否自动 seed entitlement | 必须 seed（T2），`check` 只读 entitlement，避免双真源 |
| Q4 | 返修仓 / 备件交换是否单独建库位 | 复用 `location_id` / `return_location_id`，不新建仓模型 |
| Q5 | 换货发出走 `sales_order(exchange)` 还是出库单 | 优先 `sales_order(exchange)` 统一口径；无销售单场景走出库 |
| Q6 | 供应商退货是否走 `external_work_order` | 优先复用；不足再扩 RMA 类型 |
| Q7 | 服务域 CSAT / 知识 | 复用 `case` CSAT 与 `kb_article`（分类 `SERVICE` 或新增） |
| Q8 | SLA 等待期暂停口径 | 参数码 `service.sla.pause_on_waiting`，默认 `Waiting/holds` 暂停 |
| Q9 | 现有 `work_order_cost` 是否已有写入入口 | T5 前 grep 核对；有则收口到 `finalize_costs`，避免绕过 charge |
| Q10 | `defect_code` 字典归属 | 复用 `case_type.defect_enum_type_id` 指向的 `enum_type`；无则种子化，不建新表 |
| Q11 | 返修工单 `source_demand_type` 是否已有 `service_request` | T5 前核对 schema 枚举；缺则补 |
| Q12 | `case_action` 服务是否已有 | 先查 `meta/services` 既有实现；缺则补薄封装，不建新表 |
| Q13 | RMA 拒收 / 让步接收是否算 `disposition` 值 | 一期 `reject` 已覆盖拒收；让步接收如需独立语义，作为 `rma_order_line.disposition` 枚举扩展（改 schema），不另建审批表 |
| Q14 | B2B 质量索赔（8D / 责任判定）是否走 QMS | 走既有 `quality` 域 + `case_evidence(scene=quality_claim)`；服务域只做 RMA / 红字，不新建 QMS |

---

## 12. 关联文档与变更记录

- [research-fusion-after-sales-service-2026-12-17.md](research-fusion-after-sales-service-2026-12-17.md)
- [spec-shared-service-center-object-model-2026-10-31.md](spec-shared-service-center-object-model-2026-10-31.md)
- [spec-service-return-2026-11-19.md](spec-service-return-2026-11-19.md)
- [spec-commerce-after-sales-customer-service-2026-12-17.md](spec-commerce-after-sales-customer-service-2026-12-17.md)
- [research-commerce-after-sales-customer-service-2026-12-17.md](research-commerce-after-sales-customer-service-2026-12-17.md)

| 日期 | 变更 |
|---|---|
| 2026-12-17 | 首版：服务域售后实施规格（Entitlement / RMA / 返修 / 备件 / 计费） |
| 2026-12-17 | 「单一事实 + 元数据模型驱动」审视修订：新增 `entitlement_usage` 台账去 `consumed_amount`；保修真源收口 entitlement；`work_order_charge` 为金额唯一真源；RMA 去 `linked_*` 反向引用；行级处置为真源；错误码 `ENTITLEMENT_*` + message catalog；参数码；元数据登记；投影不落表；新增 I-9..I-17 |
| 2026-12-17 | 补通用举证复用（`case_evidence`，不建 RMA 专属举证表）与 B2B 适用性（§1.3）；新增 I-18、Q13/Q14、R14/R15 |

---

## 13. 审视修订点（单一事实 + 元数据模型驱动）

| # | 原稿问题 | 修订 |
|---|---|---|
| R1 | `entitlement.consumed_amount` 冗余列，与 usage 易漂移 | 新增 `entitlement_usage`（append-only，`unique(entitlement_id, work_order_id, usage_type)`），已用 = `SUM(amount)`；删除 `consumed_amount` 列 |
| R2 | `entitlement.terms` 与 `sla_coverage` 重复覆盖比例 / 限额 | `terms` 只放扩展条款（deductible / exclusions / per_order_cap / visit_limit / waiting_days）；比例与 limit 唯一真源 = `sla_coverage` |
| R3 | `equipment.warranty_start/end` 与 entitlement 双真源（`check` 双读 OR） | 单一真源 = entitlement；`equipment` 保修字段仅同步输入（upsert `source_type=equipment`）；`check` 只读 entitlement；`contract_id` 引用既有 `contract` |
| R4 | `rma_order_line.charge_amount / covered_amount` 与计费对象重复 | 删除行金额列；金额唯一真源在 `work_order_charge` |
| R5 | `work_order_charge` vs `work_order_cost` 双轨风险 | 定方案 A：`work_order_charge` 逐项唯一真源，`work_order_cost` / snapshot 派生汇总、只由 `finalize_costs` 写；方案 B 留 T5 回退，禁止并存 |
| R6 | `rma_order.linked_*_id` 反向引用易漂移 | 删除；下游持 source ref（`work_order.rma_order_id`、`customer_invoice.source_type/source_id`）；RMA 侧派生查询；`close` 反查校验 |
| R7 | `rma_order.disposition_reason` 与行级 `disposition` 双真源 | 行级为真源；表头由行派生（全同取同值；混合为 `mixed`；未处置 null） |
| R8 | `defect_code` 未指明字典归属 | 复用 `case_type.defect_enum_type_id` 指向的 `enum_type` / `failure_code`，不新建故障码表 |
| R9 | 拒绝码无前缀、未登记 message catalog | 系统码统一 `ENTITLEMENT_*`，登记 `error_codes` + message catalog；与业务字典分离 |
| R10 | 阈值未指定参数注册表 | 参数码 `service.rma.replace_cost_ratio` / `service.goodwill_approval_amount` / `service.rma.deadline_hours` / `service.sla.pause_on_waiting` / `service.rma.diagnostic_fee`，统一 `parameter_reader` |
| R11 | 未写元数据登记步骤 | 补 §2.7 七项登记（sync_schema / gen_tenant_tables / gen_uid_type_codes / message catalog / declaration gate / ui view config / 权限元数据） |
| R12 | 枚举与业务字典混写 | §2.6 四层分层（locked inline / extensible `enum_type` / 系统码 / 参数码） |
| R13 | `rma_workbench_view` 易被理解为落表；工作台动作未接台账 | 改查询投影（BO view config + data permission，不落表）；写动作落 `case_action` 并委托领域服务 |
| R14 | RMA 申诉 / 质量索赔举证未定归属，易另建表 | 复用 Spec 1 §2.3 通用 `case_evidence`（多态 `subject_type='rma_order'` 等）+ `attachment_links`；`case_evidence_service` 通用 |
| R15 | 未说明 B2B 适用性 | §1.3：复用 entitlement / RMA / charge / credit_memo / contract；红字优先；批量 RMA、批次 / 序列号、让步接收、质量索赔 / 8D、rebate 回收为扩展点；不新造 `b2b` domain |
