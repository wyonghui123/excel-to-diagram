# 服务域售后（Entitlement / RMA / 返修 / 备件 / 计费）实施规格

> 日期：2026-12-17 ｜ 状态：Draft（实施级）
> 服务于：research-fusion-after-sales-service-2026-12-17.md
> 上游：spec-shared-service-center-object-model-2026-10-31.md（S11 entitlement 缺、SLA 单层）；spec-service-return-2026-11-19.md（服务退货仅红字 D1–D6）；spec-commerce-after-sales-customer-service-2026-12-17.md（共用底座契约 §1.2）
> 范围：服务域售后 = 服务权益（Entitlement）+ 安装基地（复用 `equipment`）+ RMA（返修 / 换货 / 退供应商 / 客户退回 / 备件交换）+ 返修 / 现场 / 退运路由 + 费用覆盖与开票（debrief → covered / billable → 红字或账单发票）。
> 非目标：不建万能售后引擎；不建交易域第二套退货引擎；不重造 `equipment` 为 installed_base；不重造工单 / 任务 / 审批 / 工单成本；不做客户自助门户（一期沿用 `case` / 客服入口）；服务退货不写库存直接入库（仅红字 + 退货执行走底座）；不建实时 IM。
> 置信度口径：厂商事实见研究文档；本文决策标「【决】」，推断标「【推】」。

---

## 0. 实现契约摘要（≤50 行）

1. **复用优先**：`service_request / service_request_line`、`work_order`（`order_type` 增 `depot_repair`；`source_type` 若缺补 `service_request`；新增 `entitlement_id`、`rma_order_id` 字段）、`equipment`（作安装基地：已有 `warranty_start/warranty_end/service_start/service_end`）、`sla_coverage / sla_coverage_rule / sla_milestone`、`service_event`、`work_order_cost / work_order_cost_snapshot`、`customer_invoice`（credit_memo + `reversal_of_invoice_id`）、`order_processing_rule`。
2. **新增 3 个对象**：`entitlement`（服务权益）、`rma_order` + `rma_order_line`（退运 / 返修授权单）；`work_order_charge` 可选（若 `work_order_cost` 无法承载逐项覆盖明细才建，见 §2.4 决策）。
3. **`equipment` 不新建 installed_base**；客户归属由 `entitlement.party_id`（及 `sales_order.customer_id` 反查）承载；如确需 `equipment.owner_party_id` 列为可选扩展（T2 评估）。
4. **Entitlement 判定**：`entitlement_service.check(party_id, equipment_id, service_type, at)`，优先级 `contract > warranty > subscription > goodwill`；原因码封闭枚举 §4.1；覆盖范围（labor / parts / freight）与限额来自权益 + `sla_coverage`。
5. **RMA 状态机**：`draft → submitted → authorized → in_transit → received → inspecting → dispositioned → (repairing → replaced / refunded) → closed`，旁路 `rejected / cancelled`；`disposition_reason` = `repair / replace / restock / scrap / return_supplier / reject`。
6. **服务退货仅红字**：退款 / 退费只开 `customer_invoice(document_category=credit_memo, reversal_of_invoice_id=原发票)`；不直接退款、不写 `SalesOrderRefundService`；无原发票走 `create_credit_on_account` 或手工调整（沿用 spec-service-return D1–D6）。
7. **库存**：返修备件领用沿用 `inventory_issue` / `work_order_component`；RMA 收货 / 备件交换 / 报废通过 `InventoryPostingService`；`restock` 仅在 `ACCEPTED` 等价条件下回库（`disposition_reason=restock`）。
8. **费用覆盖**：`work_order_cost` 已有 `finalized_covered_amount / finalized_billable_amount / cost_status(draft/finalized)`；一期补 `finalize_costs(work_order_id)` 计算逻辑（entitlement + coverage 决定 covered，其余 billable）；逐项明细若需则加 `work_order_charge`（§2.4）。
9. **开票**：billable 部分由 `customer_invoice` 开账单（`document_category=invoice`）；已收费后再退费 / 减免开 `credit_memo`（`reversal_of_invoice_id`）；bill-only（无工时单的纯计费）走 `customer_invoice` 直接开票。
10. **SLA**：工单 `sla_milestone` 已有；`Waiting` / `hold` 期间暂停计时（沿用 `holds`）；`entitlement.sla_coverage_id` 决定适用规则；现场 / 返修 / 供应商各阶段可各自计时。
11. **`case` 协同**：服务投诉 / 售后咨询 / 返修进度用 `case` + `HelpdeskService`（同 Spec 1 §2.4 种子，服务域用 `domain='service'`）；`work_order.source_case_id` 已有。
12. **权限**：`service_agent / service_supervisor / depot_technician / warranty_specialist / billing_clerk`；权益审批（goodwill / 超限）走 `approval`。
13. **幂等**：RMA `rma_no` 唯一；`(source_type, source_id)` 一单一次；`entitlement_no` 唯一；红字沿用 `uq_customer_invoice_reversal_of`。
14. **落地顺序**：P0 = T1–T3（entitlement 表 + 判定 + 种子 / rma_order / work_order 扩展）；P1 = T4–T7（返修与备件 / 费用覆盖与开票 / 工作台 / SLA 暂停）；P2 = T8–T10（现场服务路由 / 供应商退货协同 / 看板）。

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
| 退运 / 退货执行 | `rma_order`（授权 / 在途 / 收货 / 检验 / 处置）；需退款时生成 `sales_orders(return)`（走 `retail_returns` 口径） | 不直写交易域退货单 |
| 库存 | `InventoryPostingService`（回库 / 隔离 / 报废） | 只有过账写库存 |
| 财务 | `customer_invoice`（`credit_memo` / `invoice` / `reversal_of_invoice_id`） | 金额真值在财务单据；服务域不调 `SalesOrderRefundService` |
| 工单协同 | `case` + `case_message` + `HelpdeskService` | 工单只工作流 |
| 规则容器 | `sla_coverage / sla_coverage_rule / entitlement`；`order_processing_rule` 按 `rule_type` 隔离 | 服务域规则不命中交易域 |
| 任务 / 审批 | `tasks` + `approval` + `holds` | 超限 / goodwill / 超预算必审批 |
| 知识 | `kb_article`（服务分类 / sensitivity） | 不跨域混检 |
| 审计 | `audit_logs` + `service_event` | 动作必留痕 |

---

## 2. 对象模型

### 2.1 复用对象（字段核对后按需补，不重建）

| 对象 | 关键字段（已有） | 本文用途 |
|---|---|---|
| `equipment` | `equipment_no / name / asset_class / equipment_kind / criticality / lifecycle_status / operational_status / org_id / location_id / parent_equipment_id / item_id / serial_number_id / supplier_party_id / manufacturer / model_no / serial_no_text / warranty_start / warranty_end / service_start / service_end / retirement_*` | 安装基地；保修期来源之一 |
| `service_request` / `service_request_line` | `request_no / status(draft/submitted/approved/rejected/completed/closed/cancelled) / priority / requester_org_id / provider_org_id / requester_party_id / need_date / closed_at` | 服务受理入口；可转 `work_order` |
| `work_order` | `order_type(service/production/repair/install/maintenance)`、`source_demand_type`、`priority`、`channel`、`status(New/In Progress/Waiting/Resolved/Closed/Cancelled)`、`coverage_id`、`asset_ref`、`source_case_id`、`failure_required`、`failure_code`、`reopen_count`、`cost_finalized_at`、`budget_amount / budget_currency / budget_override_task_id` | 返修 / 现场 / 安装工单 |
| `work_order_equipment` | `work_order_id / equipment_id / is_primary / sequence / note` | 工单关联设备（安装基地） |
| `work_order_component` | `component_item_id / qty_required / qty_issued / qty_consumed / issue_unit_cost / issue_cost_amount` | 备件清单与领用 |
| `work_order_cost` / `work_order_cost_snapshot` | `material_actual_amount / labor_minutes / labor_actual_amount / outsourced_actual_amount / overhead_allocated / total_actual_amount / cost_status(draft/finalized) / cost_finalized_at / finalized_total_amount / finalized_covered_amount / finalized_billable_amount / finalized_at / snapshot_id` | 费用覆盖与开票依据；**schema 已有，服务层尚无 finalize 实现** |
| `sla_coverage / sla_coverage_rule / sla_milestone` | 覆盖比例（labor / parts / freight / 限额）、按 severity / channel 的首响与解决分钟 | 权益覆盖与 SLA 计时 |
| `service_event` | `work_order_id / event_type(create/accept/start/hold/resume/resolve/close/cancel/sla_trace/…) / occurred_at / actor / payload / dedupe_key` | 审计 / 时间线；新增事件类型见 §2.5 |
| `customer_invoice` | `document_category(invoice/credit_memo/debit_memo/cancellation) / status(draft/submitted/posted/cancelled/reversed) / reversal_of_invoice_id / reversal_reason`；唯一约束 `uq_customer_invoice_reversal_of` | 账单 / 红字 / 贷项 |
| `inventory_issue / inventory_issue_line` | 备件出库 | 返修领料 |

### 2.2 新增表 `entitlement`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `entitlement_no` | string | 唯一 |
| `party_id` | int | 客户（客户归属承载） |
| `equipment_id` | int null | 设备（序列号级权益） |
| `contract_id` | int null | 合同 / 服务协议（若已有 contract 对象则外键） |
| `sales_order_id` | int null | 来源销售单 |
| `coverage_type` | enum | `warranty / service_contract / subscription / goodwill` |
| `service_type` | enum | `repair / maintenance / install / calibration / inspection / replacement / all` |
| `sla_coverage_id` | int null | 关联 SLA 覆盖模板 |
| `start_at / end_at` | datetime | 权益期间 |
| `status` | enum | `draft / active / expired / suspended / revoked` |
| `source_type` | enum | `equipment / sales_order / contract / manual` |
| `source_id` | int null | |
| `max_amount / consumed_amount / currency` | decimal / string | 限额与已用（可选，按次 / 按金额） |
| `terms` | JSON | 免赔额、覆盖比例、排除项、每单上限、上门次数等 |
| `note` | string(500) | |
| `created_at / updated_at` | datetime | |

约束：唯一 `entitlement_no`；索引 `(tenant_id, party_id, equipment_id, status)`、`(equipment_id, coverage_type, status)`；`status` 由到期扫描（`tasks` / 定时 job）置 `expired`；`consumed_amount` 只在 `work_order_cost.finalized` 时累加（幂等 `work_order_id`）。

### 2.3 新增表 `rma_order` + `rma_order_line`

`rma_order`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `rma_no` | string | 唯一 |
| `rma_type` | enum | `repair_return / exchange / return_to_supplier / customer_return / part_exchange` |
| `source_type` | enum | `work_order / sales_order / service_request / manual` |
| `source_id` | int null | |
| `case_id` | int null | 客服 / 售后 case |
| `party_id` | int null | 客户 |
| `equipment_id` | int null | 设备 |
| `sales_order_id` | int null | 原销售单（退费 / 红字参照） |
| `entitlement_id` | int null | 适用权益 |
| `ship_from_type` | enum | `customer / depot / supplier` |
| `ship_from_location_id` | int null | |
| `ship_to_type` | enum | `depot / supplier / customer / scrap` |
| `return_location_id` | int null | 收货仓 / 返修仓 |
| `status` | enum | 见 §3.2 |
| `carrier / tracking_no` | string | 退回物流 |
| `shipped_at / received_at / received_by` | datetime / int | 发出 / 收货 |
| `inspection_result` | enum | `pass / fail / partial` |
| `disposition_reason` | enum | `repair / replace / restock / scrap / return_supplier / reject` |
| `disposition_at / disposition_by` | datetime / int | |
| `linked_work_order_id` | int null | 返修工单 |
| `linked_replacement_order_id` | int null | 换货发出单（如走 sales_order exchange） |
| `linked_return_order_id` | int null | 退款退货单（如走 sales_order return） |
| `linked_credit_memo_id` | int null | 红字发票 |
| `deadline_at` | datetime null | 退运 / 返修时限 |
| `note` | string(500) | |
| `created_at / updated_at` | datetime | |

约束：唯一 `rma_no`；幂等 `(source_type, source_id, rma_type)` 至多 1 条（`manual` 除外）；索引 `(status, deadline_at)`、`(case_id)`、`(equipment_id)`。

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
| `defect_code` | string null | 故障码（可复用 `failure_code` 字典） |
| `disposition` | enum | `repair / replace / restock / scrap / return_supplier / reject`（行级覆盖） |
| `repair_action` | string null | |
| `replacement_item_id` | int null | 换货物料 |
| `charge_amount` | decimal | 行计费额 |
| `covered_amount` | decimal | 行覆盖额 |

### 2.4 费用模型：`work_order_cost` 复用 + `work_order_charge`（决策）

【决】优先复用 `work_order_cost`：
- `finalize_costs(work_order_id)` 计算：`total_actual = material_actual + labor_actual + outsourced_actual + overhead_allocated`；按 entitlement / coverage 比例算 `covered` 与 `billable`，写 `finalized_*`、`cost_status=finalized`、`cost_finalized_at`；生成 `work_order_cost_snapshot`；幂等（已 finalized 不重算，除非撤销审批）。
- 若业务需要**逐项明细**（每项 labor / parts / travel / diagnostic 的 covered / billable 拆分、开票行来源），新增 `work_order_charge`（仅明细，不替代汇总）：

| 字段 | 说明 |
|---|---|
| `work_order_id / charge_type(labor/parts/travel/diagnostic/other) / description / qty / unit_price / amount / currency` | 计费项 |
| `coverage_type(covered/warranty/contract/billable/goodwill)` | 覆盖判定 |
| `covered_amount / billable_amount` | 拆分 |
| `entitlement_id` | 判定依据 |
| `source_type / source_id` | `work_order_component` / `inventory_issue_line` / 手工 |
| `invoiced_flag / customer_invoice_line_id` | 开票回填 |

- 落地前置检查：若 T5 时确认 `work_order_cost` 汇总足够、明细由 `work_order_component` + 工时记录重建，则**不建** `work_order_charge`（避免双轨）；此判断写入 T5 任务卡。

### 2.5 `work_order` 扩展与事件

- `order_type` 枚举增 `depot_repair`（返修仓维修）。
- `source_demand_type` 若缺 `service_request` 则补。
- 新增字段：`entitlement_id`（int null）、`rma_order_id`（int null）、`service_type`（enum，可空）。
- `service_event.event_type` 新增：`rma.created / rma.authorized / rma.received / rma.dispositioned / rma.closed`、`wo.cost_finalized`、`wo.invoiced`、`entitlement.consumed`、`wo.sla_paused / wo.sla_resumed`。

### 2.6 枚举汇总

- `entitlement_coverage_type`：`warranty / service_contract / subscription / goodwill`
- `entitlement_status`：`draft / active / expired / suspended / revoked`
- `rma_type`：`repair_return / exchange / return_to_supplier / customer_return / part_exchange`
- `rma_status`：见 §3.2
- `rma_disposition_reason`：`repair / replace / restock / scrap / return_supplier / reject`
- `entitlement_check_code`：见 §4.1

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
- `authorized` 生成退货授权号 / 面单指引；`in_transit` 填物流；`received` 收货（仓库 / 返修仓）→ `InventoryPostingService` 过账（如适用）；`inspecting` 检验结果；`dispositioned` 写处置原因 → 生成下游：
  - `repair` → `work_order(order_type=depot_repair, rma_order_id, source_demand_type=manual)`；
  - `replace` → 换货发出（`sales_order` exchange 或出库单）+ `rma_order_line.replacement_item_id`；
  - `restock` → 回库过账；
  - `scrap` → 报废过账；
  - `return_supplier` → 供应商退货（`external_work_order` 或 `rma_type=return_to_supplier` 关联）；
  - `reject` → 关闭并通知（可开 billable 诊断费）。
- 退款路径：需要退费时 → 生成 `sales_orders(return)`（走底座退货 / `retail_returns`）+ `customer_invoice(credit_memo, reversal_of_invoice_id=原发票)`；无原发票走 `create_credit_on_account`。
- `linked_*_id` 仅在对应下游单据创建成功后回填；失败不置 `closed`（F-E-7 不伪造完成）。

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
- 红字金额 ≤ 原发票可红冲余额；红字过账后回填 `rma_order.linked_credit_memo_id`。

---

## 4. 规则与算法

### 4.1 权益判定 `entitlement_service.check`【决】

输入：`party_id`、`equipment_id`、`service_type`、`at`、`order_id?`、`amount?`。
输出：`{ covered, code, entitlement_id, coverage_type, sla_coverage_id, limits:{labor/parts/freight/limit}, reasons[] }`。

判定顺序：
1. 按 `equipment_id` / `party_id` / `sales_order_id` 查 `status=active` 且 `start_at <= at < end_at` 的 entitlement。
2. 优先级：`service_contract > warranty > subscription > goodwill`；同级取 `end_at` 最晚。
3. 检查 `service_type` 覆盖（`all` 视为全覆盖）；不覆盖 → `NOT_COVERED_SERVICE`。
4. 检查 `terms` 排除项 / 免赔额 / 每单上限 / 次数 → 超限 `LIMIT_EXCEEDED`。
5. 检查 `sla_coverage` 有效性与 `active`。
6. 无 entitlement 但 `equipment.warranty_start/end` 覆盖 → 视为 `warranty` 推断权益（写 `source_type=equipment` 的 entitlement 或返回虚拟结果【推】；建议 T1 建立 seed entitlement，避免每次推断）。
7. 无任何权益 → `OUT_OF_WARRANTY`（可走 billable，需客户确认 / 审批）。

拒绝码封闭枚举：`NO_ENTITLEMENT / OUT_OF_WARRANTY / EXPIRED / NOT_YET_EFFECTIVE / NOT_COVERED_SERVICE / SUSPENDED / REVOKED / LIMIT_EXCEEDED / EXCLUDED_ITEM / EQUIPMENT_NOT_FOUND / PARTY_MISMATCH`。

### 4.2 费用覆盖与 billable

- `covered_amount = Σ min(charge, limit_remaining) × coverage_percent`（按 `coverage_type` 与 `sla_coverage` 的 labor / parts / freight 比例；goodwill 需审批后按审批金额）。
- `billable_amount = total_actual − covered_amount`；客户免赔额计入 billable。
- `consumed_amount += covered_amount`（仅 `finalized` 时，幂等）。
- 超 `budget_amount` 触发 `work_order.budget_override_task_id` 审批（已有字段）；goodwill 权益创建 / 修改走 `approval`。
- 输出 `work_order_cost_snapshot` 作为不可变快照；后续红字 / 调整不改快照，走红字或调整单。

### 4.3 开票

- billable > 0 → `customer_invoice(document_category=invoice)`；行来源 = `work_order_charge`（若建）或 `work_order_cost` 汇总拆分；`invoiced_flag` 回填。
- bill-only（无工单 / 纯计费）→ 直接 `customer_invoice`，`source_type=manual/rma_order`。
- 退费 / 减免 → `credit_memo`（§3.4）。
- 发票过账后不可改；错误走红字冲销（`reversal_of_invoice_id`）。

### 4.4 SLA 暂停与升级

- `work_order.status='Waiting'` 或 `holds` 生效 → 暂停 `sla_milestone` 计时，写 `service_event(wo.sla_paused)`；恢复写 `wo.sla_resumed`，累计暂停时长不扣减。
- 返修在 `rma_order.status ∈ {in_transit, received, inspecting}` 等客户 / 物流等待期不计入返修 SLA（【推】，按 `sla_coverage_rule` 配置项 `pause_on_waiting`）。
- 首次响应 / 解决超时 → 升级（`escalate` / `tasks`）+ `audit_logs`；`reopen_count` 沿用已有。

### 4.5 路由（返修 vs 现场 vs 供应商）

| 条件 | 路由 |
|---|---|
| `equipment.low_value_flag=true` 或维修费 > 替换成本 | 建议 replace（【推】，参数化阈值） |
| 需返厂 / 返修仓 | `rma_order(rma_type=repair_return)` → `work_order(depot_repair)` |
| 现场可修 | `work_order(order_type=repair/install/maintenance)`，`source_demand_type` 已有 |
| 供应商保修 | `rma_type=return_to_supplier` + `external_work_order`（若已有） |
| 备件先发后返 | `rma_type=part_exchange`（旧件退回时限 `deadline_at` + `tasks`） |

路由规则可配置（参数 / 规则）；不硬编码阈值。

---

## 5. 接口清单

### 5.1 服务层（`meta/services/`）

| 方法 | 服务 | 说明 |
|---|---|---|
| `create / update / activate / suspend / revoke / expire_due` | `entitlement_service`（新） | 权益维护 |
| `check(party_id, equipment_id, service_type, at, ...)` | 同上 | 判定（§4.1） |
| `consume(entitlement_id, amount, work_order_id)` | 同上 | 幂等扣减 |
| `create(payload) / authorize / reject / cancel` | `rma_service`（新） | RMA 建单 / 授权 |
| `mark_shipped / receive / inspect / disposition` | 同上 | 物流 / 收货 / 检验 / 处置 |
| `close(rma_id)` | 同上 | 校验下游单据已回填 |
| `finalize_costs(work_order_id)` | `work_order_cost_service`（新或扩展工单服务） | 计算 covered / billable + 快照 |
| `create_credit_from_invoice / create_credit_on_account` | `customer_invoice_service`（已有） | 红字 |
| `create_invoice(...)` | 同上 | 账单发票 |
| `open_ticket / reply / claim / assign / escalate / resolve / close / reopen / scan_sla` | `HelpdeskService`（已有） | 服务域 case |

### 5.2 HTTP

- 权益：`GET/POST /api/v1/service/entitlements`、`GET /api/v1/service/entitlements/{id}`、`POST /api/v1/service/entitlements/check`、`POST /api/v1/service/entitlements/{id}/{activate|suspend|revoke}`。
- RMA：`GET/POST /api/v1/service/rma-orders`、`GET /api/v1/service/rma-orders/{id}`、`POST /api/v1/service/rma-orders/{id}/{authorize|reject|cancel|ship|receive|inspect|disposition|close}`。
- 工单费用：`POST /api/v1/service/work-orders/{id}/finalize-costs`、`POST /api/v1/service/work-orders/{id}/invoice`。
- 红字 / 发票：复用 `/api/v1/finance/customer-invoices/*`（按现有命名）。
- 复用：`/api/v1/helpdesk/*`、`/api/v1/self/help/*`。

### 5.3 幂等

- `entitlement_no` 唯一；`rma_no` 唯一；`(source_type, source_id, rma_type)` 唯一；`finalize_costs` 幂等（已 finalized 返回既有快照）；红字 `uq_customer_invoice_reversal_of`；`consume` 幂等 `work_order_id`。

---

## 6. 权限 / 审计

| 角色 | 权限码 |
|---|---|
| `service_agent` | `service_case:view/reply/claim/close`、`entitlement:view`、`rma:create/view` |
| `service_supervisor` | 上述 + `entitlement:create/update/approve`、`rma:authorize/reject/disposition`、`work_order_cost:finalize`、`service_stats:view` |
| `warranty_specialist` | `entitlement:view/create/update`、`rma:authorize`、`work_order_cost:finalize` |
| `depot_technician` | `rma:receive/inspect/disposition`、`work_order:execute` |
| `billing_clerk` | `customer_invoice:view/create/credit_memo`（沿用已有权限码） |

- goodwill 权益 / 超限 / 超预算 → `approval`（`approval_rules` 配置）。
- 审计：`audit_logs` + `service_event`；权益变更、RMA 处置、费用 finalize、红字 / 发票均留痕。
- PII：客户联系方式脱敏；`equipment` 序列号 / 资产信息按 `sensitivity` 控制。

---

## 7. 工作台（服务台 / 返修仓 / 技师）

- **服务台**：权益查询（按客户 / 设备 / 序列号）、RMA 列表（状态 / 时限 / 是否超期）、一键建 RMA、转工单、关联 case。
- **返修仓**：待收货 / 待检验 / 待处置队列；扫码收货（`tracking_no` / `rma_no`）；处置动作 + 库存过账；超期提醒。
- **技师 / 返修工单**：`work_order(depot_repair)` 执行、备件领用、工时记录；完成后 `finalize_costs` 预览 covered / billable。
- **计费**：待开票 billable 列表、红字入口、快照对比。
- 读模型：`rma_workbench_view`（可重建）；BO 菜单 `service_rma`（`skip_auto_menu` 视约定）。

---

## 8. 分期与任务卡

| 卡 | 期 | 内容 | 涉及文件 | 验收 |
|---|---|---|---|---|
| **T1** | P0 | `entitlement` 表 + 枚举 + `entitlement_service`（CRUD + `check` + 到期扫描） | 新 schema、迁移（序号 ≥ v599 顺延）、服务、API、单测 | 拒绝码全覆盖；优先级正确；到期置 expired；直接查 DB 验证 |
| **T2** | P0 | `equipment` 归属评估（是否加 `owner_party_id`）+ 保修期 seed entitlement | schema / 迁移 | 老设备可按保修期判定；不新建 installed_base |
| **T3** | P0 | `rma_order` + `rma_order_line` + `rma_service`（建单 / 授权 / 拒绝 / 取消 / 幂等） | 新 schema、迁移、服务、API | 状态机正确；幂等键生效；`submitted` 必过权益或标记 billable |
| **T4** | P1 | 收货 / 检验 / 处置 + 库存过账 + 下游联动（工单 / 换货 / 退供应商 / 红字） | `rma_service`、`InventoryPostingService`、`customer_invoice_service` | 处置生成下游单据；失败不置 closed；库存流水可查 |
| **T5** | P1 | `work_order` 扩展（`depot_repair`、`entitlement_id`、`rma_order_id`）+ `finalize_costs`（含是否建 `work_order_charge` 判定） | schema、迁移、工单服务 | covered / billable 与权益一致；快照不可变；幂等 |
| **T6** | P1 | 开票 / 红字联动（billable → invoice；退费 → credit_memo；bill-only） | 财务服务、RMA 服务 | 红字带 `reversal_of_invoice_id`；金额不超原发票余额 |
| **T7** | P1 | 服务域 case 种子（`domain='service'`）+ SLA 暂停 / 升级（`Waiting` / `holds` 暂停 `sla_milestone`） | `case_type` 迁移、工单 / SLA 服务 | 暂停 / 恢复事件可查；超时升级 |
| **T8** | P2 | 路由规则（返修 / 现场 / 供应商 / 换货阈值）+ 备件交换时限 | 规则服务、迁移 | 各路由可配置；超期任务生成 |
| **T9** | P2 | 供应商退货协同（`external_work_order` / 供应商 RMA） | RMA 服务、供应商协同 | 外部单号回填；对账可查 |
| **T10** | P2 | 工作台（服务台 / 返修仓 / 计费）+ 看板（权益覆盖率 / 返修周期 / 费用覆盖比） | 读模型、BO、报表 | 只读可重建；指标口径固定 |

依赖：T3 依赖 T1；T4 依赖 T3；T5 依赖 T1 + T3；T6 依赖 T5；T7 可与 T4 并行；T8–T10 依赖 P1 完成。

---

## 9. 验收与测试点（统一走 `python d:\filework\test.py`）

1. 权益：无 / 过期 / 未生效 / 暂停 / 撤销 / 超限 / 排除项 / 设备不存在 / 客户不匹配 各 1 用例；优先级 `contract > warranty > subscription > goodwill`。
2. RMA：状态机全路径；非法迁移拒绝；幂等重复提交只 1 条。
3. 处置：`repair` 建返修工单；`replace` 建换货单；`restock` 回库过账；`scrap` 报废过账；`return_supplier` 关联供应商单；`reject` 可开诊断费。
4. 红字：`reversal_of_invoice_id` 必填；超余额拒绝；无原发票走 `create_credit_on_account`；服务域不出现 `SalesOrderRefundService` 调用。
5. 费用：`finalize_costs` 覆盖 / 自费拆分正确；`consumed_amount` 幂等累加；快照不可变。
6. SLA：`Waiting` / `hold` 暂停、恢复累计正确；超时升级有记录。
7. 审计：权益、RMA、费用、发票动作均有 `audit_logs` / `service_event`。
8. 边界：服务域规则不命中交易域；未新增 installed_base / service_ticket / 万能售后引擎。

---

## 10. 不变量

- **I-1** 服务退货 / 减免仅红字（`customer_invoice.credit_memo`），不写交易域退款（spec-service-return D1–D6）。
- **I-2** 安装基地 = `equipment`；客户归属由 `entitlement.party_id` 承载，不重建设备表。
- **I-3** 库存唯一写入方 `InventoryPostingService`；`restock` 才回库。
- **I-4** 下游单据未创建 / 未回填，`rma_order` 不得置 `closed`（不伪造完成）。
- **I-5** `finalize_costs` 幂等；已 finalized 不重算（修正走审批 + 红字 / 调整）。
- **I-6** 权益 `check` 为唯一判定出口；无权益默认 `OUT_OF_WARRANTY`，billable / goodwill 需审批。
- **I-7** 规则按域隔离；服务域不命中 `order_processing_rule` 交易域动作。
- **I-8** 动作必留痕；PII 脱敏。

---

## 11. 待裁决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 是否建 `work_order_charge` 明细表 | T5 评估：汇总够用则不建，避免与 `work_order_cost` 双轨 |
| Q2 | `equipment` 是否加 `owner_party_id` | 一期不加以免改既有数据；由 entitlement / sales_order 反查；不足再 T2 加 |
| Q3 | 保修期是否自动 seed entitlement | 建议 seed（T2），避免每次推断；历史数据一次性回填 |
| Q4 | 返修仓 / 备件交换是否单独建库位 | 复用 `location_id` / `return_location_id`，不新建仓模型 |
| Q5 | 换货发出走 `sales_order(exchange)` 还是出库单 | 优先 `sales_order(exchange)` 统一口径；无销售单场景走出库 |
| Q6 | 供应商退货是否走 `external_work_order` | 优先复用；不足再扩 RMA 类型 |
| Q7 | 服务域 CSAT / 知识 | 复用 `case` CSAT 与 `kb_article`（分类 `SERVICE` 或新增） |
| Q8 | SLA 等待期暂停口径 | 参数化 `pause_on_waiting`，默认在 `Waiting/holds` 暂停 |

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
