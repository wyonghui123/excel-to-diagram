# 仓储 ↔ 配送 ↔ 工厂 / 服务执行协同（Fusion 对标）实施规格

- 日期：2026-12-11
- 状态：草案 v2（已做单一事实 SSOT 审视；阶段 A 可实施；阶段 B 设计冻结；阶段 C 研究）
- 上游研究：
  - `docs/specs/research-fusion-tms-2026-11-24.md`（OTM 四段业务键 AS-T09、TMS↔WMS 交接）
  - `docs/specs/research-fusion-lineside-manufacturing-2026-11-23.md`、`research-wms-lineside-vas-2026-11-23.md`
  - 本规格新增网络研究：Oracle Fusion SCM（Inventory / Shipping / Manufacturing / OTM）与服务执行（Field Service / Service Logistics / Depot Repair）官方文档，出处见 §2 各行「Fusion 依据」。
- 适用范围：`meta/schemas/`、`meta/migrations/`、`meta/services/`、`meta/tests/`
- 本轮只实施阶段 A；B/C 仅冻结设计，禁止顺手实现。

---

## 0. 结论摘要（≤12 行）

1. Fusion 的协同骨架是「**维度（Org/Subinventory/Locator）— 单据（TO/MR/Shipment）— 事务（Inventory Transaction）**」三段，任何一个库存变化都必须落事务；仓储↔运输只有**一个确认点 Ship Confirm**，库存更新时点是策略项而不是自由写入。
2. Fusion 跨系统对齐一律用**业务键**（ORDER NUMBER / ORDER LINE / **FULFILLMENT LINE** / FlexField），禁止内部 ID 外传。
3. 制造侧没有独立「补料单/退料单」，补料 = Shop Floor Movement Request + Issue；完工 = Completion 事务；外协 = Shipment + Ship Confirm + 收货交付后自动完成供应商工序。
4. 服务侧没有「service_order」这种执行对象：需求单是 Part Requirement（四个来源），执行单据是 Work Order / Activity；备件下单三分支 = Sales Order / Transfer Order / Inventory Reservation；车载库就是一个**子库存**而不是车辆主数据。
5. 本仓库已具备躯干（`deliveries`/`delivery_lines` 为交付真源，`inventory_transactions` 含 TRANSIT_OUT/IN、`receipt` 按 source_doc_type 分派、月台预约 + 交接已落地），但缺三样关键连接件：**外部业务键、履约行对运输可见、领料/完工与库存的强制闭环**。
6. 阶段 A 只补「连接件」：`deliveries` 外部业务键、`shipment_line` 视图暴露 `fulfillment_line_id`、只读履约维度聚合。B/C 不动基础设施。
7. 单一事实审视结论：阶段 A = 1 个口径补正（A0）+ 3 个只读连接件/建单一次性写入；交付量唯一口径 = `SUM(COALESCE(shipped_qty, planned_qty))`（状态 `shipped/delivered/closed`），与 `_refresh_schedule_delivery` 同表达式。
8. 审视发现 **`shipped_qty` / `arrived_qty` 全库无生产写入口**（SSOT-1），已决定**修复并支持短装**（A0）；A2 外部键冲突采用**幂等返回 + 请求指纹校验**（非硬拒绝）。

---

## 0.5 单一事实（SSOT）审计

审计口径：**每个业务事实只允许一个可写入口**；其余出现形式必须是只读投影，且投影不得反向写回。范围 = 阶段 A 触及的全部事实 + 阶段 B 要改变的三个事实（表内标 `B-`）。

### 0.5.1 事实登记表

| # | 事实 | 唯一真源（可写） | 只读投影 | 禁止的第二写入口 |
|---|---|---|---|---|
| F-1 | 交付行计划量 `delivery_lines.planned_qty` | `shipment_delivery_line`（`create_shipment` / 行更新） | `shipment_lines.qty` | TM / 聚合 / 报表回写；A3 任何写操作 |
| F-2 | 交付行实发量 `delivery_lines.shipped_qty` | `ship_confirm`（A0 起，支持行级短装） | `shipment_lines.shipped_qty`（A1 新增） | 到货 / 红冲 / 聚合写它；用计划量顶替 |
| F-2a | 交付行到货量 `delivery_lines.arrived_qty` | 签收确认（无差异 `receive` / 有差异 `delivery_discrepancy_confirm`，两路径互斥） | 视图未暴露 | 第三个签收入口；用计划量顶替 |
| F-3 | 交付行状态 `delivery_lines.status` | `shipment_service`（stage / ship / cancel / reverse） | `shipment_lines.status` | 聚合服务、月台、TM |
| F-4 | 交付单状态 `deliveries.status` | `advance_milestone`（`derive_status` 派生，唯一推进入口 `lifecycle.py:687`） | `shipment.status`（**别名映射**） | 任何 `UPDATE deliveries SET status`；按视图别名过滤 |
| F-5 | 计划行交付量 `sales_order_schedules.delivered_qty` | `_refresh_schedule_delivery`（`shipment_service.py:1141`，A0 起求和 `COALESCE(shipped_qty, qty)`，禁止增量算术） | — | A3 另算 / 回写；任何非重算式累加 |
| F-6 | 履约行数量 `fulfillment_order_lines.qty_shipped / qty_fulfilled` | `fulfillment_qty_materializer`（`shadow` / `apply` 由环境变量切换） | — | A2 / A3 直接 UPDATE；TM 侧重算入库 |
| F-7 | 单据身份 `deliveries.delivery_no` | numbering（`scope_bo=delivery`，`fallback_sequence_code=DLV`） | `shipment.delivery_no` | 从 `external_ref` 反推或改写编号 |
| F-8 | 外部对齐键 `deliveries.(external_system, external_ref)` | `create_shipment` 建单一次性写入（**immutable**） | `shipment.external_*` | 后续 update、导入覆盖、由单号反推 |
| F-9 | 履约行外键 `delivery_lines.fulfillment_line_id` | `shipment_delivery_line` | `shipment_lines.fulfillment_line_id`（A1 新增） | 回填存量；聚合服务反写 |
| F-10 | 外部键不重复 | DB partial unique index `uq_deliveries_external_ref` | 服务层错误码映射 | 服务层"先查后写"当唯一性依据（并发必漏） |
| F-11 | 在途库存 | `inventory_transactions(TRANSIT_OUT/IN)` + 虚拟在途库位 | 报表 | 独立在途台账（C 阶段也不建） |
| F-12 | 库存余额 | `inventory_posting_service` | 所有查询 | B1 / B2 直接改余额 |
| B-13 | 生产领料量 `work_order_components.qty_issued` | B1 后降级为 `inventory_transactions(ISSUE_TO_WO)` 的投影 | `qty_issued` | 现状 `record_component_issue` 只累加、不落事务（G3） |
| B-14 | 完工入库量 | `receipt_lines`（`status='posted'`） | — | 报工事务内直接加库存（B2 禁止） |
| B-15 | 未过账待办 | B6 期间 `hu_exceptions(stage='ship_confirm')` | 报表（须标注"未过账"） | deferred 期间把库存当已出库 |

### 0.5.2 审计发现（先承认的口径缺陷）

| # | 发现 | 证据 | 阶段 A 处置 |
|---|---|---|---|
| SSOT-1 | **`delivery_lines.shipped_qty` 全库无生产写入口**：`ship_confirm` 只把行置 `shipped`，不写 `shipped_qty`；而履约物化器 ship 通道只读 `shipped_qty` ⇒ 销售交货通道 `qty_shipped` 恒 0，`_shadow_fulfillment_qty` 每次发运都在报漂移 | `shipment_service.py:383-386`（仅 `SET status`）、`fulfillment_qty_materializer.py:169-174`（只读 `shipped_qty`）；`meta/services/` 内 `shipped_qty` 仅 4 处读取、0 处写入 | **修**（A0）：`ship_confirm` 逐行写实发量、`receive` 写到货量；G6 守卫与 `backorder_close` 随之转正，`internal_iso_match` 状态集合同步修正 |
| SSOT-2 | 视图别名 `delivered ⇄ 物理 arrived`、`staged ⇄ released + staged_at` ⇒ 按视图语义过滤会漏单 | `shipment.yaml:55-93` | A3 一律用物理值；§5 加断言 |
| SSOT-3 | `shipment_lines.qty = planned_qty` 是**计划量**，不是已发运量 | `shipment_line.yaml:26-49` | 口径锁定（§0.5.3）+ 视图字段语义写明 |
| SSOT-4 | A3 初稿"仅 shipped/delivered"与既有唯一权威 `_refresh_schedule_delivery` 的三值集合不一致 | `shipment_service.py:1144-1159` | 统一为三值 `shipped/delivered/closed` + `A0` 后的 `COALESCE(shipped_qty, qty)` 求和 |
| SSOT-5 | `create_shipment` 若"软幂等返回既有单"会隐藏写（单号分配 / 行写入），并让 `external_ref` 成为第二身份 | — | 已决策**幂等返回 + 请求指纹校验**：指纹不一致抛 `DN_EXTERNAL_REF_CONFLICT`，幂等路径纯读 |

### 0.5.3 口径锁定（阶段 A 唯一口径，禁止另立）

1. **交付量口径**：`delivered_qty = Σ COALESCE(delivery_lines.shipped_qty, planned_qty)`，行状态 ∈ `shipped / delivered / closed`（`reversed / cancelled` 不在集合内天然排除）。A0 之后这是 `_refresh_schedule_delivery` 的唯一表达式；计划行剩余量 = `promised_qty − delivered_qty`，短装后据此续发，不建 backorder 单据。
2. **履约行聚合口径**：A3 与上一条**同表达式**（`SUM(COALESCE(shipped_qty, planned_qty))`），只聚类，不派生"未发运量"，不写 `fulfillment_order_lines`。
3. **单据状态口径**：一律物理值（`shipped / arrived / closed`），不用视图别名。
4. **外部键口径**：仅建单写入、创建后不可变；唯一性以 DB 索引为最终真源，服务层只负责错误映射。
5. **写保护**：A3 及其他只读服务不得出现对 `deliveries / delivery_lines / sales_order_schedules / fulfillment_order_lines` 的 INSERT / UPDATE / DELETE。

---

## 1. 现状基线（实测，路径:行号）

### 1.1 对象与物理载体

| 语义 | 对象（视图/物理表） | 关键事实 |
|---|---|---|
| 交货单 | `shipment`（视图）→ `deliveries`（物理） | `meta/schemas/shipment.yaml:55-93`；`doc_type ∈ sales_delivery / sales_return` 才进视图；`posting_state: shipped`（`:41`） |
| 交货行 | `shipment_line`（视图）→ `delivery_lines`（物理） | `meta/schemas/shipment_line.yaml:24-49`；**视图未暴露 `fulfillment_line_id`** |
| 交付真源 | `delivery_lines` | `fulfillment_line_id` 说明见 `meta/schemas/delivery_line.yaml:425`；委外回指 `work_order_operation_id`（`:306`） |
| 在途库存 | `inventory_transactions.TRANSIT_OUT/TRANSIT_IN` + 虚拟在途库位 | `meta/services/shipment_service.py:618,660,715,731`；`transit_mode ∈ none/memo/inventory`（`spec-unified-delivery-2026-11-18.md:324`） |
| 工单（生产/维修/安装/服务） | `work_orders`（name 即「服务工单」） | `meta/schemas/work_order.yaml:39-45`；组件 `work_order_components.qty_required/qty_issued` |
| 生产报工 | `production_tasks` / `production_task_outputs` | 倒冲 + ISSUE_TO_WO + RCV_WO：`meta/services/production_reporting_service.py:503,509,544,548-561,608` |
| 服务执行载体 | `work_orders` + `work_order_operations` + `tasks(task_kind='service_visit')` | `meta/schemas/task.yaml:266-271`；**无 `service_order*` schema** |
| 备件需求 | `inventory_reservations.source_doc_type`（含 `DEMAND_WORK_ORDER_COMPONENT`） | `meta/services/inventory_reservation_service.py:68,90,624,1038` |
| 运输 | `transport_appointments` / `transport_handovers` | 挂载点仅 `shipment / delivery / transfer_order`（`transport_appointment.yaml:58-64`）；交接永不写库存/任务（`spec-wms-transport-execution-c1-c6-2026-11-25.md:16,21`） |
| 履约 | `fulfillment_orders` / `fulfillment_order_lines` | 来源枚举已含 `service_order`（`fulfillment_order.yaml:198-221`），但**无对应对象/服务**，属提前埋点 |

### 1.2 已落地的协同（可复用，不重写）

- 出站：Ship Confirm 出库 → `InventoryPostingService.post` → 在途段 → 到货接收（`shipment_service.py:463,565,969`）。
- 调拨：`transfer_shipment_service.post()` → `transfer_order_service.ship(delivery_id=...)`；默认 `memo`，只有 `deliveries.transit_mode='inventory'` 才走 TRANSIT（`transfer_shipment_service.py:275-302`、`transfer_order_service.py:548-562`）。
- 收货：`receipt/posting_mixin.py:62-70` 按 `source_doc_type` 分派 transfer_order / work_order / unordered；`receipt/creation_mixin.py:198-222` 已有 `create_from_work_order`，但**生产/服务完成时不自动调用**。
- 履约回链（只读）：`shipment_service._shadow_fulfillment_qty` 按 `delivery_lines.fulfillment_line_id` 做影子比对（`shipment_service.py:1123-1139`）。

### 1.3 缺口（附反证）

| # | 缺口 | 反证 |
|---|---|---|
| G1 | 单据无外部业务键 | `shipment/receipt/work_order/fulfillment/transfer_order/delivery/transfer_shipment` 全库 grep `external` 0 命中；仅 `tasks.origin_key`（`task.yaml:295-301`）有外部键 |
| G2 | 运输侧看不到履约行 | `shipment_line` 视图 SELECT 列表无 `fulfillment_line_id`（`shipment_line.yaml:27-43`）；TM 聚合只能到行 id |
| G3 | 手工领料不落库存 | `work_order_service.record_component_issue` 只累加 `qty_issued`，全文件无 `InventoryPostingService`/`inventory_transactions` 引用 |
| G4 | 完工不入库 | `create_from_work_order` 唯一调用点在测试 `meta/tests/service/test_serial_completion_genealogy.py:122` |
| G5 | 服务备件无调拨/配送 | `transfer_order_service.py`、`shipment_service.py` 无 `work_order` 引用 |
| G6 | 月台预约无白名单、无自动建单 | `transport_appointment_service.py:134-187` 只校验必填；`doc_ref_type` 无枚举（`transport_appointment.yaml:58-64`） |
| G7 | 服务退货无物流段且有假物流风险 | `docs/specs/spec-service-return-2026-11-19.md:13,18` |
| G8 | RMA/退货不回运输 | `sales_order_return_actions.py:571-621` 只写 RETURN_IN 事务；无 `sales_return → transport_appointment/handover` |

---

## 2. Fusion 协同场景矩阵（研究结论 → 本仓库决策）

研究口径均为 Oracle 官方文档（版本 24C–26C），「未确认」项明确标注，不编造章节。

| # | 场景 | Fusion 机制（依据） | 本仓库决策 |
|---|---|---|---|
| S1 | 仓↔配送交接 | Ship Confirm = 确认 → 打印 → shipment advice → 启动库存更新；库存更新可 **Defer**（[External System Shipping Integration](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/famlo/external-system-shipping-integration-processes.html)、[Ship Confirm Rules](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25a/faims/ship-confirm-rules.html)） | **保持单点**（`shipment_service.ship` 已满足）；Defer 列为阶段 B6，不在 A 实施 |
| S2 | 仓↔运输建单对齐 | 四段键 `ORDER NUMBER + ORDER LINE + FULFILLMENT LINE + FLEXFIELD`（[WMS 26B What's New](http://docs.oracle.com/en/cloud/saas/readiness/logistics/26b/wms26b/26B-wms-wn-f44026.htm)）；OM 履约行 ↔ OTM Order Release 1:1（[OM↔TM 集成](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/faiom/guidelines-for-integrating-order-management-with-transportation.html)） | **阶段 A**：header 补 `external_system/external_ref`；行级用既有 `order_line_id + fulfillment_line_id` 组合（不新增行级外键列，理由见 §3.2） |
| S3 | 装车/月台 | LOAD PLAN 状态由仓库系统回写；APPOINTMENTS 状态类型在 OTM（[OTM Shipment Status](http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/planning/shipment_manager/shipment_status_def.htm)）；Dock Scheduling 归 OTM（[Dock Scheduling AI Agent](http://docs.oracle.com/en/cloud/saas/transportation/26c/otmol/ai/agents/dock_scheduling_ai_agent1.htm)） | 现模型正确（预约+交接在运输侧、装载校验 wms_stage 全 done）；**B3** 只补 `doc_ref_type` 白名单 + 由 shipped 交货单生成预约建议 |
| S4 | 调拨/在途 | 在途不并入任一组织 on-hand，挂 Trade In-Transit 科目；在途是独立 supply type，且未关联在途 shipment 的 TO 才计入可用量（[跨 BU 调拨会计](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24c/fapma/example-of-accounting-of-interorganization-transfers-across.html)、[供应/需求复核](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/famml/how-you-review-item-supply-and-demand.html)） | 已有虚拟在途库位 + TRANSIT 事务；**不建独立在途台账**（C 仅补期末对账报表） |
| S5 | 制造↔仓储：领料/退料 | 无独立补料单；补料 = Shop Floor Movement Request + Issue；退料 = Return 事务，且必须在最后一次发料之后（[Report Material Transactions](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faumf/how-you-report-material-transactions.html)、[Movement Requests](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/famml/movement-requests.html)） | **B1**：手工领料强制落 `ISSUE_TO_WO` 事务，`qty_issued` 降级为事务投影；退料用负数 ISSUE，不建「补料单」 |
| S6 | 制造↔仓储：完工/倒冲/超欠量 | Completion → completion subinventory；Backflush 按 supply type；overcompletion 受容差参数控制，供应商工序禁止超量（[Operation Transactions](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faumf/how-you-report-operation-transactions.html)） | **B2**：完工报工后自动建 `RCV_WO` 草稿并回链；超欠量沿用现有报工容量校验，不新增容差参数 |
| S7 | 制造↔配送：外协 | 外协发料 → 生成 Shipment Line → ship confirm → 供应商 ASN → 收货交付 → 自动完成供应商工序（[Outside Processing](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25a/faims/how-outside-processing-is-managed-and-executed.html)、[Shipping for Outside Processing](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/famlo/how-shipping-accepts-shipment-lines-for-shipment-to-suppliers.html)） | 现状已由 `subcontract_service` + `delivery_lines.work_order_operation_id` 覆盖发运与回指；**验收缺口**：收货后是否自动完成供应商工序需补测试，不新增对象 |
| S8 | 厂际调拨/线边配送 | 厂际 = Transfer Order + Shipping；线边 = 组织内 Shop Floor MR，不经 Shipment（[Movement Requests](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/famml/movement-requests.html)） | 与现状一致（`transfer_orders` + `warehouse_tasks`）；线边仓**不建对象**，用 `warehouse_tasks.doc_ref_type='work_order_operation'` 表达（`task.yaml:230-271` 已含 production_operation 作业类型） |
| S9 | 服务需求→备件三分支 | Part Requirement 四来源；下单三选一：SO（卖件/换件/RMA）、TO（有人仓→技师/现场库）、Reservation（技师车载库/无人库）（[Initiate Part Requirements](https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/initiate-part-requirements.html)、[Overview of Parts Ordering](https://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/overview-of-parts-ordering.html)） | **B4 设计冻结**：复用 `inventory_reservations`（已有 `source_doc_type`）+ `transfer_order`，**不建需求单对象**；三分支在服务层按「来源仓类型」判定 |
| S10 | 车载库（van stock） | 车载库 = Org 下的 **Subinventory**，四种类型 Technician/Manned/Unmanned/Site Dedicated + condition Usable/Defective；OFSC 侧只建 truck resource 镜像（[Set Up Stocking Locations](https://docs.oracle.com/en/cloud/saas/service-logistics/26a/fasgs/set-up-your-stocking-locations.html)） | **C 研究**：本仓库 `locations.location_type` 仅 site/warehouse/zone/bin（`location.yaml:148-153`），加子库存类型属基础设施变更，A/B 均不做；**禁止**新建「车辆」主数据 |
| S11 | 逆向：RMA/退件路由 | RMA 收退货、Parts Exchange 成对链接、Reverse Logistics Disposition 分诊（可直开维修工单）、Return Routing 规则决定目的地（[Return Parts](https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/return-parts.html)、[Reverse Logistics Dispositions](https://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/overview-of-reverse-logistics-dispositions.html)） | **B5**：先立规则（退货路由 + 处置分诊），再谈自动开维修工单；A 不触碰退货链路（避免与并发会话冲突） |
| S12 | 退场维修（Depot Repair） | 建 **Maintenance Work Order**（非制造工单对象），可一 RMA 多工单、多段 TO；修好件从修理中心月台发运（[Depot Repair Overview](https://docs.oracle.com/en/cloud/saas/service-logistics/25b/fasul/overview-of-depot-repair.html)、[多段 TO](https://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/use-transfer-orders-to-manage-complex-depot-repair-logistics.html)） | 本仓库 `work_orders` 已同表承载维修；**不新增维修工单对象**；多段 TO 由 `transfer_orders` 多张表达，B5 验收 |
| S13 | 服务成本/结算 | debrief → post charges 才产生成本与开票；post 后不可编辑（[Managing WO Charges & Billing](https://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/overview-of-managing-work-orders-charges-and-billing.html)） | 现状报工/结算未闭环，列 C；A/B 不引入成本对象 |
| S14 | 失败模式控制点 | 在途丢件 → 强制 shipment number + Inspection 收货；技师私调 → 权限过滤 + 路由规则锁目的地；RMA 未闭环 → 单一工作台（见 §2 S11 出处） | **B** 阶段按场景逐条落为校验/权限，A 不实施 |

---

## 3. 阶段 A 实施规格（本轮唯一交付）

> 施工顺序：**A0 → A1 → A2 → A3**。A0 不落地，A1/A3 都建立在「`shipped_qty` 恒 0」的假事实上。

### 3.0 A0 发运/到货数量口径补正（SSOT-1 修复 + 短装支持）

**问题**：`ship_confirm` 只写行状态、不写 `shipped_qty`；`receive` 不写 `arrived_qty`；而履约物化器按 `shipped_qty` 汇总 ⇒ 已发运量恒 0，`backorder_close` 会把计划量清零，`internal_iso_match` 少算。

**已定**：支持短装 / 部分发运（实际发运量 < 计划量）。

1. **输入契约**（`shipment_service.ship_confirm`）
   - 签名扩展为 `ship_confirm(delivery_id, actual_ship_date=None, ship_lines=None)`；
   - `ship_lines: [{line_id, shipped_qty}]`，可空：未传 = 全额（`shipped_qty = planned_qty`），保证 `fulfillment_action_registrations.py:309` 等既有调用零改动；
   - API / 拦截器从 `payload['ship_lines']` 透传（`shipment_guard_interceptor.py:143`），**不复用 `payload['lines']`**（子表 CRUD 已占用该键，会撞语义）。
2. **校验**（`_normalize_ship_qty`，过账之前）
   - 行必须属于该单且 `status <> 'cancelled'`：否则 `DN_LINE_NOT_FOUND`；
   - `0 < shipped_qty <= planned_qty`：超发拒绝 `DN_SHIP_QTY_EXCEED`（与计划行 `_assert_not_exceed` 是两道不同守卫：一道防单行超发，一道防计划行累计超交）；
   - 有 `hu_no` 的行必须全额（整箱不可拆）：`DN_HU_SHORT_SHIP_FORBIDDEN`；
   - 未列出的行默认全额。
3. **写入**（同一事务）
   - 行更新改逐行：`UPDATE delivery_lines SET status='shipped', shipped_qty=?, updated_at=? WHERE id=?`（替换现在整单一条统一写状态）；
   - 内存副本把 `line['qty']` 覆写为实发量（保留 `planned_qty`），让既有下游自动走实发量：库存过账 `_post_issue_inventory:515` / 在途 `_post_transit_ship:715` / DOC_FLOW 边 `_write_issue_edges:790` / 预留核销 `_fulfill_reservations:943`；
   - 序列号前置校验扩参：`_validate_serial_tracking(delivery_id, qty_map)` → `SerialNumberService.precheck_shipment(delivery_id, qty_map=None)`，按实发量校验 link 数（短装只需实发数量的序列号）。
4. **到货**（`receive`）
   - 行更新语句改为 `SET status='delivered', arrived_qty=COALESCE(shipped_qty, planned_qty)`；
   - 在途到达过账 `_post_transit_arrival` 改用 `COALESCE(shipped_qty, planned_qty)`（否则短装会把计划量整笔从在途扣掉）；
   - 有差异签收仍走 `delivery_discrepancy_confirm`（`arrived_qty/rejected_qty` 的差异写入口），两路径互斥。
5. **交付量口径**（`_refresh_schedule_delivery`，F-5 唯一权威）
   - 求和列 `SUM(qty)` → `SUM(COALESCE(shipped_qty, qty))`（`shipment_service.py:1165-1168`）；`COALESCE` 仅兜底历史数据（旧行 `shipped_qty` 为空视为全额）；
   - 计划行 completed 判定不变（`delivered_qty >= promised_qty`）：短装后计划行保持 open，剩余量可再开交货单，`_assert_not_exceed` 天然正确，**不建 backorder 单据**。
6. **视图**：`shipment_lines` 增加 `l.shipped_qty`（见 A1），供 TM / 装车看板读实发量。
7. **红冲**：`reverse` 走 `ReversalOrchestrator` 按已过账事务反向；验收必须覆盖「短装 3/10 红冲只回滚 3」，若实现按行 `qty` 反向则改用 `shipped_qty`。
8. **顺带修正**（同 PR）：`internal_iso_match_service.py:157-162` 的状态集合 `('shipped','delivered','closed')` 含不存在的物理值 `delivered` 且漏 `arrived/posted`，改为 `('shipped','arrived','posted','closed')`，数量列改 `sv.shipped_qty`；**该文件整体随 A1 提交**（数量列依赖视图 `shipped_qty`，拆到 A0 会出现中间态 `no such column`）；修好后 `case_executors/delivery_discrepancy.py:344-351` 的 `backorder_close` 自动转正。

**不变量**：`shipped_qty` 唯一写入口 = `ship_confirm`；`arrived_qty` 唯一写入口 = 签收确认（无差异 `receive` / 有差异 `delivery_discrepancy_confirm`，互斥）；G6 守卫（`shipped_qty > 0` 禁改计划量）开始真正生效，属正确结果，不计回归。

### 3.1 A1 交货行视图暴露履约行与实发量

- 目标：TM/装载聚合可按履约行统计，不新增物理列、不双写。
- 改动：
  1. `meta/schemas/shipment_line.yaml`
     - `view_definition` 的 SELECT 列表在 `l.order_line_id` 后加 `l.fulfillment_line_id,`，在 `l.planned_qty AS qty,` 后加 `l.shipped_qty,`；
     - 字段声明区新增两列：
       - `fulfillment_line_id`（`type: integer`、`db_column: fulfillment_line_id`，`semantics.display.type: association` 指向 `fulfillment_order_line`，`ui.hidden_in_form: true`，照 `order_line_id` 写法 `shipment_line.yaml:175-190`）；
       - `shipped_qty`（`type: number`、`db_column: shipped_qty`、`ui.readonly: true`、`ui.hidden_in_form: true`），description 写明「实发量：发运确认时写入，未确认行为空；`qty` 是计划量」。
  2. `meta/migrations/v508__transport_fulfillment_alignment.py`
     - `DROP VIEW IF EXISTS shipment_lines; CREATE VIEW shipment_lines AS ...`（SQL 与 YAML 一致，模板照 `v302__shipment_return_classification.py:105`）；
     - `down()` 还原为 v505 时视图 SQL（不含两列）。
- 不变量（SSOT）：
  - 两列都是**只读投影**：`fulfillment_line_id` 写面在 `shipment_delivery_line`，`shipped_qty` 写面在 `ship_confirm`（A0）；视图本身不可写。
  - A1 不回填存量：`fulfillment_line_id` 空值合法（`delivery_line.yaml:425`）；`shipped_qty` 空值经 `COALESCE(shipped_qty, planned_qty)` 解释为全额。
  - 视图列顺序只在末尾附近追加，`line_no` 仍不出现（`shipment_line.yaml:23` 的既有约束）。
  - `qty` 语义保持「计划量」，`shipped_qty` 语义为「实发量」，两者在字段 description 中各写一句，禁止下游互换（SSOT-3）。

### 3.2 A2 交货单外部业务键（对应 AS-T09）

- 目标：外部 TMS/WMS/ASN 用业务键对齐，内部 ID 不出域。
- 改动：
  1. `meta/schemas/delivery.yaml`（物理表 `deliveries`）
     - 新增可空字段 `external_system`（string(40)）、`external_ref`（string(80)），`required: false`，说明「外部来源系统标识 + 上游单号；仅用于跨系统对齐，不参与业务唯一性以外判断」；
     - 新增 partial unique 索引：`uq_deliveries_external_ref`，列 `(tenant_id, external_system, external_ref)`，`type: partial` + `condition: "external_system IS NOT NULL AND external_ref IS NOT NULL"`（与 `uq_delivery_reversal_of` 同写法，`delivery.yaml:702-706`）。
  2. `meta/schemas/shipment.yaml` 视图追加 `d.external_system, d.external_ref`；字段声明同步（`readonly: true`）。
  3. `meta/services/shipment_service.py`
     - `create_shipment` 透传 `external_system/external_ref`（可空；**不参与 `delivery_no` 分配**）；
     - 唯一冲突后**幂等返回既定语义**（已决策）：捕获唯一索引冲突 → 按 `(tenant_id, external_system, external_ref)` 查既有单；
       - 请求指纹一致（`order_id` + 行多重集 `{(schedule_id, qty)}`，与既有行逐项比对）→ 返回既有单 `{'id','delivery_no','idempotent': True}`，**不写任何行、不写审计**；
       - 指纹不一致 → 抛 `DN_EXTERNAL_REF_CONFLICT`（同号不同内容，属调用方错误，不静默合并）；
     - 错误码按现有 `ValueError('CODE: ...')` 风格，不新增枚举类；并发双写由 DB 唯一索引兜底，服务层不做"先查后写"。
  4. `meta/migrations/v508__transport_fulfillment_alignment.py` 同步：`ALTER TABLE deliveries ADD COLUMN external_system ...`、`... external_ref ...`、建索引。
  5. **附带修复**（视图写穿透，非本需求新增缺陷）：统一库 `shipments`/`shipment_lines` 是视图，`INSTEAD OF INSERT` 触发器的 `NEW.tenant_id` 在服务层不显式插入时为 `NULL`，而 `deliveries.tenant_id NOT NULL` ⇒ 统一库下建单必失败。`create_shipment` 抬头与行级插入通过 `has_tenant_column` 判定后显式注入 `current_tenant_id()`；同时视图写入后 `cursor.lastrowid` 不反映真实新主键，改按 `delivery_no` 回查（`_is_view` 判定），避免把上一次真实插入的行号当成新 header id。
- 不变量（SSOT）：
  - **immutable**：创建后不提供任何更新路径（含通用 BO 编辑）；要改只能作废重建（F-8）。
  - **唯一性真源是 DB 索引**，服务层不得用"先 SELECT 再 INSERT"当唯一性依据（并发会漏，F-10）；读既有单只发生在**冲突之后**。
  - 幂等路径是**纯读**：不分配单号、不写行、不写审计（未产生新事实）；单据 count 必须不变（§5 断言）。
  - `external_*` 不参与编号：`delivery_no` 仍由 numbering 唯一分配（F-7），二者不可互相推导。
- 为什么行级不新增外部键（对齐 Fusion 四段键的裁剪决策）：
  - Fusion 行段 = `ORDER LINE NUMBER + FULFILLMENT LINE NUMBER(.EXT)`；本仓库已有 `order_line_id`（订单行内部键）与 `fulfillment_line_id`（履约行内部键），**订单号与履约单号可从父表取**，无需另存一份外部行号；
  - `shipment_line` 明确「不对外暴露行号」（`shipment_line.yaml:23`），加 `external_line_ref` 会与既有契约冲突；
  - 仅在「上游不是本系统单据」时才需要行级外部引用，该场景（供应商 ASN 行）留到 B5 与 RMA 一起设计。

### 3.3 A3 只读履约维度聚合（口径见 §0.5.3，不得另立）

- 新增 `meta/services/transport_fulfillment_summary.py`：
  - `summarize_by_delivery(ds, tenant_id, delivery_ids)` → `[{fulfillment_line_id, fulfillment_no, item_id, shipped_qty, line_count}]`；
  - 数据源：**物理表 `delivery_lines`** JOIN `fulfillment_order_lines` JOIN `fulfillment_orders`（按传入 `delivery_ids` 限域，`fulfillment_line_id IS NOT NULL` 本身即限域，不做 `doc_type` 白名单）；
  - 谓词与求和列照抄 A0 后的 `_refresh_schedule_delivery`：`status IN ('shipped','delivered','closed')`，`SUM(COALESCE(shipped_qty, planned_qty))` —— 与计划行交付量**同一谓词、同一求和表达式**，不做增量算术；
  - 租户谓词走 `tenant_condition`，不拼裸 SQL。
- 明确不做：
  1. 不按视图状态别名过滤（SSOT-2：`delivered` 在物理表是 `arrived`）；
  2. 不读/写 `fulfillment_order_lines.qty_shipped`（F-6：真源在物化器，仅作对账参考）；
  3. 不派生"未发运量"字段（剩余量由计划行 `delivered_qty` 差额表达，避免第二个口径）。
- 字段名恢复为 `shipped_qty`：A0 之后该名字在 `delivery_lines` 上是真实事实（实发量），与视图列同名同义，不再有撞名问题。
- 用途：TM 装载看板、月台预约时的履约行数展示；**不提供写入口**，不得出现任何 INSERT / UPDATE / DELETE。

### 3.4 A4 发运确认行级实发录入（短装入口，前端 + 只读投影）

- 入口链路（不新增 API）：`StateTransitionButtons.vue` 读 `GET /bo/{obj}/{id}/state_transitions` 的 `input_fields` → 弹窗录入 → `PUT /bo/{obj}/{id}` 带 `{status, ...input_values}`。
- 后端只读投影（`shipment.yaml` 的 `ship_shipment.ui_hints.input_fields`）：
  1. `actual_ship_date`（`type: date`，默认当天），随状态推进写 `deliveries.shipped_at`；
  2. `ship_lines`（`type: line_quantities`、`source_object: shipment_line`、`parent_field: delivery_id`、`key_field: id`、`qty_field: qty`）—— 仅声明"按行录实发量"的投影契约，**不是物理列**。
- 前端弹窗：打开时 `GET /bo/shipment_line?delivery_id=<id>` 拉当前行，逐行可填实发量；校验 `>0`、`<= planned`（`qty`）、有 `hu_no` 的行必须整行实发（与后端 `DN_HU_SHORT_SHIP_FORBIDDEN` 同口径，前端先拦一道）。
- 落库路径：`ship_lines` 不是 schema 字段，`_prepare_data` 会丢弃它而保留在 `ActionContext.params`；守卫拦截器（`shipment_guard_interceptor`）从 params 取出后转交 `ship_confirm(ship_lines=[...])` —— 与 A0 的唯一写入口一致，**前端不得直写 `shipped_qty`**。
- 不变量：未传 `ship_lines` 或某行留空 → 退化为全额发运（与 A0 前行为一致）；弹窗失败（行加载失败/校验不过）不得推进状态。

---

## 4. 迁移与兼容

- 迁移唯一新增：`v508__transport_fulfillment_alignment.py`（加 2 列 + 1 partial unique index + 重建 2 个视图/触发器；v506/v507 已被 HCM 会话占用，编号顺延）。
- 不建表、不加业务状态字段、不新增 ErrorCode 枚举、不动 `hu_exceptions` / `audit_logs`。
- 存量库：视图重建幂等；`external_*` 全空时行为与 v505 完全一致。
- 不提供 `external_*` 回填脚本、不提供更新路径（F-8 immutable）；迁移脚本只做 DDL，不做数据写。
- `generated_schema.sql` 的 diff 必须只含：`deliveries` 2 列 + `uq_deliveries_external_ref` + 2 个视图定义，出现其他表变更即视为越界。
- 与并发会话边界：本规格**不触碰** `meta/api/menu_permission_api.py`、`meta/tests/layering_baseline.json`、`meta/scripts/init_task_menus.py`、perf baselines、HCM 决策/路线图文档及其测试。

---

## 5. 验收测试（阶段 A）

| 测试文件 | 覆盖 | 关键断言 |
|---|---|---|
| `meta/tests/service/test_shipment_short_ship.py`（新建） | A0 | ① 短装 3/10 → `shipped_qty=3`、库存只出 3、计划行 `delivered_qty=3`；② 未传 `ship_lines` → 全额且与旧行为一致；③ 超发 → `DN_SHIP_QTY_EXCEED` 且零写入；④ 有 `hu_no` 的行短装 → `DN_HU_SHORT_SHIP_FORBIDDEN`；⑤ 重复发运确认幂等（`shipped_qty` 不变、事务不重复）；⑥ 签收后 `arrived_qty=3` 且在途只扣 3；⑦ 短装单红冲只回滚 3；⑧ `internal_iso_match` 对 `arrived` 单据计数正确 |
| `meta/tests/services/test_transport_fulfillment_alignment.py`（新建） | A1 + A2 + A3 | ① 视图两列（`fulfillment_line_id` / `shipped_qty`）与物理表逐行一致；② `external_system/external_ref` 透传写入、空值不冲突；③ 同系统同单号**同内容**重复推送 → 幂等返回既有单且 count 不变；④ 同号**不同内容** → `DN_EXTERNAL_REF_CONFLICT` 且零写入；⑤ 聚合按履约行求和正确、跨单据合并、`arrived` 计入 |
| `meta/tests/service/test_shipment_lifecycle.py`（回归） | Ship Confirm 主链路 | 出库事务、在途段、状态推进不变（全额路径） |
| `meta/tests/service/test_unified_delivery*.py`（回归） | 交付真源 | `delivery_lines` 与视图一致性 |
| `meta/tests/architecture/test_schema_*`（回归） | schema 契约 | 新字段/视图进元数据契约与 generated_schema 一致 |

运行口径：`python d:\filework\test.py --file meta/tests/services/test_transport_fulfillment_alignment.py`，回归用 `--file` 逐文件；收尾再按 `--failed` 串行复核。

### 5.2 写保护与口径断言（SSOT 回归，必须成对断言）

| # | 断言 | 手段 |
|---|---|---|
| S1 | A3 调用前后，`deliveries / delivery_lines / sales_order_schedules / fulfillment_order_lines` 的行数与内容校验和不变 | 调用前取 `COUNT(*)` + 逐行 tuple 快照，调用后比对 |
| S2 | 同号重复推送：指纹一致 → 返回既有单；指纹不一致 → 拒绝。两种情形 `deliveries` / `delivery_lines` 行数与内容都不变 | 前后 count + 逐行快照比对 |
| S3 | 同一批 delivery 下，A3 结果 == 手写 SQL（`SUM(COALESCE(shipped_qty, planned_qty))` + 三状态）结果 | 测试内独立 SQL 对照，防口径分叉 |
| S4 | 视图 `fulfillment_line_id` / `shipped_qty` 集合 == 物理 `delivery_lines` 同列集合（同一 `delivery_id`） | 两路查询对照 |
| S5 | 构造 `status='arrived'` 的发运单，A3 必须计入（证明按物理值过滤，未被视图别名骗过） | 夹具直写物理状态 |
| S6 | 短装 3/10 后计划行 `delivered_qty` 只加 3；剩余 7 可再开一张交货单，累计不超承诺 | 两次建单 + 发运后的计划行断言 |
| S7 | 除 `ship_confirm` 外无任何路径写 `shipped_qty`（代码级检索 + 运行时快照） | `Grep` 断言 + 调用前后快照 |

---

## 6. 阶段 B 设计冻结（只记录决策，不实施）

| 编号 | 决策 | 禁止项 |
|---|---|---|
| B1 | 手工领料必须落 `ISSUE_TO_WO` 库存事务；`qty_issued` 改为事务投影（按 `work_order_components.id` 汇总） | 禁止新增「补料单」对象；禁止负数补料绕过事务 |
| B2 | 完工报工成功后自动建 `RCV_WO` 收货草稿并回链 `production_task_output` | 禁止在报工事务内直接加库存（必须经 receipt 过账） |
| B3 | `transport_appointments.doc_ref_type` 加白名单校验（`shipment/delivery/transfer_order`）；shipped 交货单可生成「预约建议」（不自动建单） | 禁止把 fulfillment/work_order 直接作为 doc_ref_type（装载粒度不是履约单/工单） |
| B4 | 服务备件按「来源仓类型」三分支：有人仓→`transfer_order`；车载/无人库→`inventory_reservations`；卖件/换件/RMA→销售订单 | 禁止建 `service_order` 对象；禁止建「车辆」主数据 |
| B5 | 逆向先立规则：退货路由 + 处置分诊（可用/待修/报废）+ 质检 receipt routing；RMA 可挂多张 TO 与维修工单 | 禁止在无处置结果时自动开维修工单；禁止让服务退货绕过库存事务 |
| B6 | `ship_confirm.inventory_posting = immediate|deferred` 作为策略项；deferred 时写 `hu_exceptions`（stage=`ship_confirm`）等 worker 补记 | 禁止在 deferred 期间把库存当作已出库 |

**B 阶段 SSOT 条款**（实施时与 §0.5 同表维护）：

- B1：`inventory_transactions(ISSUE_TO_WO)` 是领料量真源，`qty_issued` 只做同事务投影（B-13）；`record_component_issue` 不得再"只累加不落事务"。
- B2：入库量真源是 `receipt_lines(status='posted')`（B-14）；报工只建草稿，不写余额。
- B6：deferred 期间 `hu_exceptions` 是"尚未过账"的唯一待办真源（B-15）；报表与看板必须显式标注，不得混入"已出库"口径。
- 在途：真源仍是 `inventory_transactions(TRANSIT_*)` + 虚拟在途库位（F-11），B 阶段不得新增独立在途台账。

---

## 7. 阶段 C 研究项（明确不排期）

1. MTO/ATO 下「完工 → 自动触发发运」的编排规则（Fusion 官方未给出硬联动，需研究 OM 编排 + SO 承诺）。
2. 在途库存盘点/对账（Fusion 仅见期末在途估值报表，是否支持循环盘点**未确认**）。
3. 运费结算（OTM Payment Invoice ↔ Payables 直连方式**未确认**；本仓库无 `freight_order`，`spec-wms-transport-execution-c1-c6-2026-11-25.md:5` 明确不建）。
4. 服务成本闭环（debrief → post charges → 开票/成本归集），需先有服务执行单据模型。
5. 子库存类型（Technician/Manned/Unmanned/Site）作为基础设施扩展的代价评估。

---

## 8. 实施顺序（阶段 A）

1. **A0**：`ship_confirm`/`receive` 写实发/到货量（含短装校验 + 序列号预检扩参）+ `_refresh_schedule_delivery` 求和表达式 + `internal_iso_match` 状态集合；新建 `test_shipment_short_ship.py` 跑绿。
2. `v508` 迁移 + `delivery.yaml`/`shipment.yaml`/`shipment_line.yaml` 字段声明 + 重生成 `generated_schema.sql`。
3. `shipment_service.create_shipment` 透传外部键 + 幂等/指纹冲突处理。
4. `transport_fulfillment_summary.py` 只读聚合。
5. 新建 `test_transport_fulfillment_alignment.py` 跑绿（含 §5.2 的 S1–S7 写保护断言）；回归 3 个既有测试文件。
6. **A4**：交货单「发运确认」行级实发录入弹窗（前端 + `state_transitions` 只读投影），见 §3.4；E2E/组件测试跑绿。
7. 提交（中文提交信息 + `[pm-authorized]`；A0 与 A1–A3 建议拆两次提交，便于回滚口径补正；A4 前端单独一次）。

---

## 9. 开放项（需 PM 决策）

1. 阶段 A 是否包含 `deliveries` 外部键？若担心与并发会话的 deliveries 变更冲突，可拆为 A2 单独提交。
2. B1 的「领料强制事务」会改变现有 `record_component_issue` 行为，是否需要兼容开关？
3. S9 备件三分支的「来源仓类型」判定依据：当前 `locations.location_type` 无子库存维度，B4 可能需要先补最小枚举（仅 `warehouse` 层上加 `stocking_type`）。
4. ~~短装录入界面归属~~ **已决策**：本轮连行级录入弹窗一起做（设计见 §3.4 A4，实现细节待前端链路核实后冻结）。
5. ~~`precheck_shipment` 扩参协调~~ **已决策**：直接加 `qty_map=None`（向后兼容）；已核实 `serial_number_service.py` 无未提交改动（末次提交 `a222389c`），无合并顺序风险。

**已决策（记录，不再询问）**：SSOT-1 修复并支持短装（A0）；A2 冲突采用幂等返回 + 请求指纹校验；短装行级录入弹窗本轮同期实现（A4）；序列号预检按实发量校验（`qty_map` 可选参数）。

---

## 10. 阶段 B 实施规格（B1，本轮唯一实施项）

> 决策已冻结（§9 开放项 2 已答复：**不设兼容开关，直接强制**）。本节只覆盖 B1；B2–B6 仍为冻结设计。

### 10.1 不变量

| # | 不变量 |
|---|---|
| I-1 | 任何改变 `work_order_components.qty_issued` 的业务动作，都必须在**同一调用内**先落 `inventory_transactions`（`source_doc_type='work_order_component'`）；`qty_issued` 只能由数量投影写入 |
| I-2 | 过账关闭（`inventory.posting_enabled` 非 `1`）或过账校验失败 → 整体失败，禁止静默跳过（`skipped` 必须转异常） |
| I-3 | 禁止负数量过账；退料以 `RETURN_FROM_WO`（`direction='in'`）表达，等价于「负数 ISSUE」，净领料 = Σ`ISSUE_TO_WO` − Σ`RETURN_FROM_WO` |
| I-4 | 委外发料（`ISSUE_TO_SUBCONTRACTOR`）纳入同一 `qty_issued` 事实流：`inventory_issue_lines` 增 `component_id`，委外服务不再增量直写 `qty_issued` |

### 10.2 数据模型（迁移 `v513__work_order_component_issue_projection.py`）

| 变更 | 内容 |
|---|---|
| `work_order_components.qty_issued_opening` REAL DEFAULT 0 | 期初已领量：迁移回填 = 当前 `qty_issued`（历史领料无事务事实，按冻结口径固化），之后**只读**，业务代码禁止写 |
| `inventory_issue_lines.component_id` INTEGER NULL | 委外发料/退料行回指工单组件，作为 `ISSUE_TO_SUBCONTRACTOR` 事实流的分组键 |
| 事务类型播种子 | `RETURN_FROM_WO`（工单退料，`direction='in'`，`affects_on_hand=1`） |
| 明确不做 | 不建「补料单/退料单」对象、不建独立在途台账、不新增 ErrorCode 枚举 |

迁移要求：`migrate/verify/down/rollback` 四件套 + 幂等（列已存在跳过、种子 `OR IGNORE`）+ 回填只做一次（`qty_issued_opening=0` 的行按 `qty_issued` 回填）；`down` 删除两列删除种子（仅当无引用行）。

### 10.3 写入口

| 入口 | 行为 |
|---|---|
| `work_order_service.record_component_issue` | 新增可选参数 `org_id/location_id/batch_id/stock_status/transaction_date/event_key`（`org_id` 缺省用 `resolve_work_order_org`，`location_id` 缺省由守卫取组织默认库位）→ 既有校验不变 → 过账 `ISSUE_TO_WO`（`source_line_id=component.id`，`qty`，`item_id=component_item_id`）→ 更新 `issue_unit_cost/issue_cost_amount` → 刷新投影 → 回读 `qty_issued` 生成变更事件/返回值。**删除对 `qty_issued` 的增量写与 CAS（`WO_ISSUE_CONFLICT`）** |
| `work_order_service.record_component_return`（新增） | 不校验锁定状态/预算；校验 `released`、`qty>0`、`qty ≤ 净领料`；过账 `RETURN_FROM_WO`（`direction='in'`，`source_line_id=component.id`）→ 成本按组件 `issue_unit_cost` 回冲 → 刷新投影 → 变更事件 |
| `subcontract_service.issue_materials` | 发料行的 `inventory_issue_lines` 写入 `component_id`；`_add_projection(qty_issued, +qty)` 改为 `_apply_qty_projection('work_order_component_issue_qty', [component_id])`；委外退料口径不变（仍计入 `qty_returned`，不回冲 `qty_issued`） |

### 10.4 投影定义（`work_order_component_issue_qty`）

- 注册：`table=work_order_components, pk=id, columns=['qty_issued'], stream=work_order_service.component_issue_qty_stream`。
- 聚合表达式（`opening` = `qty_issued_opening`）：

```
qty_issued = opening
  + [ISSUE_TO_WO]        (out +qty / in −qty，in=红冲)
  − [RETURN_FROM_WO]     (in +qty / out −qty，out=退料红冲)
  + [ISSUE_TO_SUBCONTRACTOR]  (out +qty / in −qty，经 inventory_issue_lines.component_id 归组)
```

- 红冲净额：`LEFT JOIN inventory_transactions o ON o.id=t.reversal_of_transaction_id`，类型取 `COALESCE(o.transaction_type_id,t.transaction_type_id)`，符号按上式显式 `CASE`。
- 手工领料事实必须带 `source_doc_type='work_order_component'` 过滤，避免与 `source_line_id` 数值相同的发料行（`inventory_issue`）互相污染。实现取 `COALESCE(o.source_doc_type, t.source_doc_type)`：红冲分录的 `source_doc_type` 由调用方传入，直接取它会漏掉手工领料红冲，故回退到原分录来源。

### 10.5 验收测试

| 测试 | 覆盖 | 关键断言 |
|---|---|---|
| `meta/tests/service/test_work_order_component_issue_posting.py`（新建） | B1 | ① 领料落 1 条 `ISSUE_TO_WO`（`source_doc_type/source_line_id/qty/direction/location` 正确）且余额减、`qty_issued=数量`；② 两次领料投影=事务和；③ 过账关闭 → 抛错且 `qty_issued` 不变、零事务；④ 无法解析组织/库位 → 抛错且零写入；⑤ 期初 `qty_issued_opening` 计入；⑥ 退料落 `RETURN_FROM_WO` 且 `qty_issued` 净减；⑦ 退料超过净领料 → 抛错；⑧ 红冲 ISSUE 事务后投影回退 |
| `meta/tests/service/test_work_order_service.py`（更新） | 回归 | 夹具补库存表/主数据/默认库位；原「stale qty 冲突」用例改为「投影覆盖越权直写」断言 |
| `meta/tests/service/test_subcontract_operation.py`（回归） | I-4 | 发料后 `qty_issued=20` 不变（投影结果一致） |
| `meta/tests/architecture/test_projection_write_owners.py`（更新） | 写归属 | 新增 `('work_order_components','qty_issued')` → 投影内核归属 |

### 10.6 SSOT 验收断言

1. `Grep` 全库：`work_order_components` 上 `qty_issued` 无直接 `UPDATE/SET`（投影内核 `meta/core/aggregate_projection.py` 除外）。
2. 投影幂等：重复调用 `apply` 结果不变；无事务时投影 = `opening`。
3. 零写入断言：任一步失败（过账/成本/投影）后，`inventory_transactions`、库存余额、`qty_issued` 均不变（同事务边界）。