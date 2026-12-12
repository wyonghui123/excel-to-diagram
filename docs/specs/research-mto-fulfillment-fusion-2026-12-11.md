# MTO 完工→发运 / 在途盘点 / 运费结算 / 服务成本闭环 / 子库存类型 —— Fusion 融合研究

- 日期：2026-12-11
- 状态：研究稿（只做现状盘点 + 耦合设计 + 缺口/风险 + 落地建议；**不含业务代码实施**）
- 范围：`meta/schemas/`、`meta/services/`、`meta/core/`、`meta/migrations/`、`docs/specs/`
- 上游规格：
  - `docs/specs/spec-warehouse-delivery-factory-service-collaboration-2026-12-11.md`（阶段 A 已实施、B1 已实施、B2–B6 冻结设计）
  - `docs/specs/spec-unified-delivery-2026-11-18.md`（T13a/T13b 在途超期与日结对账）
  - `docs/specs/spec-mto-eto-stock-segment-design-2026-11-04.md`（库存段六类型）
  - `docs/specs/research-fusion-tms-2026-11-24.md`、`research-fusion-lineside-manufacturing-2026-11-23.md`
- Fusion 依据口径：Oracle Fusion SCM / OTM / Field Service 的**机制名**（Ship Confirm、Completion、In-transit subinventory、Physical/Cycle Count、Freight Payment & Audit、Charge Allocation、Debrief → Charges、Subinventory/Locator 维度）。无官方章节把握的条目明确标「未确认」，不编造章节号与链接。

---

## 0. 结论摘要（≤12 行）

1. **五主题不是五个新模块，而是同一条链的四道断层 + 一个缺失维度**：生产完工不入库（B2 冻结）→ 发运编排只凭人工 task 放行 → 在途余额无对账作业 → 运费无结算对象 → 服务成本冻结不冻结金额 → 空间维度里没有「子库存类型」。
2. **MTO 编排骨架已在**：`wf-fulfill-mto` = `produce(人工) → pick → ship → deliver → exception(failed)`（`fulfillment_templates.py:85-91,123-130`），但 `produce` 只是「人工点完成」，`work_order.produce` 动作只建/复用生产工单（`fulfillment_action_registrations.py:382-413`），与完工入库、组件齐套、发运数量无任何系统校验。
3. **完工入库能力已写好但无调用方**：`ReceiptCreationMixin.create_from_work_order`（`receipt/creation_mixin.py:198`）在 `meta/` 内唯一调用点是测试（`test_serial_completion_genealogy.py:122`）⇒ 生产/服务水平仍是 B2 冻结态。
4. **在途已「有余额、有对账函数、无作业」**：TRANSIT_OUT/IN 过账（`shipment_service.py:777-781,806,906-931`）+ `reconcile/assert_cleared`（`core/delivery/transit.py:174,194`），但 `reconcile` 只被测试引用，无调度登记；`inventory_count` 快照按 `org(+location)` 抓余额（`inventory_count_service.py:11-12,306-311`），不区分在途库位。
5. **运费只有「成本要素」，没有「结算对象」**：`rate_class='freight'`、`VI_LINE_FREIGHT`、费用行分摊、`vi_freight_tolerance_abs`、客户发票 `freight_adjust` 全部存在，但本仓库无 `freight_order`（spec §8:301 明确不建），运费只能靠供应商发票倒灌。
6. **服务成本闭环有两处硬伤**：① `work_order_cost.labor_actual_amount` 恒 0（v399:39-40，工时只记分钟不记钱）；② `cost_status=finalized` 只是状态位，视图金额仍实时随发票聚合变化（v399:9-15,38-47）⇒ **「成本冻结」是假冻结**。
7. **覆盖率服务未接线**：`ServiceCoverageService`（labor/parts/freight 三类百分比，`service_coverage_service.py:19-25`）生产代码无调用点，仅测试引用 ⇒ 保修成本责任无法自动落到费用/开票。
8. **子库存类型是结构性缺失**：库存段六类型（`stock_segment_service.py:25-45`）承担所有权/占用语义，但 `locations` 只有 site/warehouse/zone/bin（`location.yaml:143-153`），在途库位、服务车载库、待检区都无法类型化；spec §9:323 已把 `stocking_type` 列为 B4 前置。
9. 建议落地顺序（不新增兼容开关）：P0 口径与只读连接件（在途对账作业 + produce 闸口校验只读 + 成本冻结快照）→ P1 维度与计价（`stocking_type` 7 值全激活 + 盘点/ATP 范围 + labor 计价）→ P2 结算闭环（最小 `freight_order` + 服务开票 + B2 转正）。
10. 迁移编号从 **v514** 起（v510 平台、v511/v512 HCM 并发、v513 = B1 已用）；计划 v514 成本快照 / v515 `stocking_type` / v516 最小 `freight_order`。四项决策已冻结见 §7。

---

## 1. 研究口径

### 1.1 五主题定义（本稿口径）

| 主题 | 研究问题 | 业务结果 |
|---|---|---|
| T1 MTO 完工→发运编排 | 生产完工如何**可信地**成为发运前置？完工量、入库量、发运量如何对账？ | 按单生产不发错、不缺件、可追溯 |
| T2 在途盘点 | 在途库存是否有余额载体、可见性、盘点/对账闭环？ | 在途差异能自动发现并调整 |
| T3 运费结算 | 运费从计费到应付/应收、到成本对象是否有对象与链路？ | 运费可结算、可分摊、可审计 |
| T4 服务成本闭环 | 工单成本（料/工/费/外协）如何归集、冻结、开票？ | 服务毛利可算、保修责任可减 |
| T5 子库存类型 | 库存维度是否需要 Fusion 式 subinventory（用途型）+ 库位（locator）？ | 在途/待检/车载/线边可分库存管理 |

### 1.2 取证方法

- 代码证据：`Grep` 定位 → `Read` 精确行号；行号均指本稿写作时的主工作树（HEAD 含阶段 A + B1）。
- 只读边界：未运行测试、未改任何业务代码；涉及判断均标注「待确认」。
- 与阶段划分关系：阶段 A（外部键、视图暴露 `fulfillment_line_id`、只读聚合）已落地（`shipment_line.yaml:31,35,195,214` 可证）；B1（领料事实化）已落地；B2–B6 仍是冻结设计，本稿给它们排序与前置依赖，不替代原 spec。

---

## 2. 现状矩阵（已有 / 半成品 / 缺失）

| 主题 | 已有（可复用） | 半成品（有件无线） | 缺失（无对象/无入口） |
|---|---|---|---|
| T1 MTO 完工→发运 | 编排模板 MTO 五节点 + 路由（`fulfillment_templates.py:85-91`；`fulfillment_routing_service.py:25`）；`produce` 动作建工单（`fulfillment_action_registrations.py:382-413`）；Ship Confirm/在途/签收全链；A0 后 `shipped_qty/arrived_qty` 有写入口 | 完工入库 `create_from_work_order`（`receipt/creation_mixin.py:198`）无生产调用方；`produce` 与 `work_order` 状态无系统绑定（`test_fulfillment_orchestration.py:426-463` 证明 resolve 后计划行仍 planned） | 完工量/入库量/发运量三方对账；组件齐套校验；按单发运的批次/序列强约束（待确认） |
| T2 在途盘点 | 在途双记录 TRANSIT_OUT/IN + 虚拟在途库位（`shipment_service.py:906-931`；`delivery.yaml:623-639`）；超期扫描 `scan_overdue`；日结对账 `reconcile`；`assert_cleared` 残留守卫；outbox 事件 `delivery.transit_overdue/transit_mismatch`（`transit.py:33-36`） | `reconcile` 无调度/无作业登记（仅测试引用）；盘点单不区分在途范围（`inventory_count_service.py:11-12`）；`memo` 模式无余额承载 | 在途盘点点/差异调整闭环（mismatch → 盘点/调整任务）；在途账龄/减值口径 |
| T3 运费结算 | `rate_class='freight'`（`rate_type.yaml:131`）；运费计费条件（`rate_record.yaml:370`）；`VI_LINE_FREIGHT` 行类型（`v264:61-62`）；费用行分摊（`vendor_invoice_charge_allocation_service.py:10`）；`vi_freight_tolerance_abs`（`vendor_invoice_match/validation.py:267-277`）；客户发票 `freight_adjust`（`customer_invoice_line.yaml:706`）；服务侧运费覆盖率（`sla_coverage.yaml:203-209`） | 寻源估算 `freight_per_extra_location`（`fulfillment_sourcing_service.py:478-500`）非结算；运费只能从供应商发票倒灌 | 运费结算单/承运商计费（计费重、费率、最低收费）；应收运费行生成；结算→分摊→对账闭环 |
| T4 服务成本闭环 | `work_order_cost` 视图：料 = 组件 `issue_cost_amount` 汇总；外协 = 委外 PO 发票行聚合；`total = material + outsourced`（`v399:9-15,38-47,50-61`）；关闭写 `cost_finalized_at`（`work_order_closure_service.py:96-119`）；finalize 后禁领料（`work_order_service.py:964-977`）；B1 领料回冲成本（`:1081-1082,1221-1255`） | 劳务 `labor_actual_amount` 恒 0（`v399:39-40`）；成本「冻结」不冻结金额（视图实时聚合）；覆盖率服务未接线（仅测试） | 工时费率/成本计价；服务开票与成本对账；保修减免过账；差旅/外包服务费归集；期间关账 |
| T5 子库存类型 | 六库存段 + 余额段列与唯一键（`stock_segment_service.py:25-45`；`inventory_balance.yaml:171-174,304,311`）；物料段开关（`items.yaml:827-859`） | 段只在余额/预留层生效，库位层无用途约束；在途库位为普通 location | `locations.stocking_type`（在途/待检/车载/线边/收货）；段 × 库位组合校验；可用量/盘点按用途过滤 |

---

## 3. 逐主题分析

### 3.1 T1：MTO 完工 → 发运编排

**Fusion 机制**：Order Management 的 Make 履约把销售行转为工单；工单 **Completion** 事务把产出放入库存；Shipping 从订单/工单 **autocreate** 发运单，Pick Release → Pick Confirm → Ship Confirm。关键点：**完工是库存事实，不是任务状态**。本仓库的 `produce` 是任务状态，二者不等价。

**现状**：
- 模板：`MTO_NODES = produce(人工, step1) → pick(系统) → ship(系统) → deliver(系统)`，失败边 `ship → exception`（`fulfillment_templates.py:85-91`）。
- `produce` 处理器：按 `schedule_id` 查既有工单，命中则直接返回 `work_order_id`，未命中才 `create_work_order({order_type:'production'})`（`fulfillment_action_registrations.py:382-413`）。它**只保证工单存在**。
- 测试已固定该语义：工单 `resolve_event` 后 `sales_order_schedules.status` 仍 `planned`，必须人工点完成 `produce` 才能进入 pick（`test_fulfillment_orchestration.py:460-469`）。
- 完工入库：`create_from_work_order(work_order_id, ...)` 具备（`receipt/creation_mixin.py:198`），但 `meta/` 内仅测试调用（`test_serial_completion_genealogy.py:122`）⇒ 生产完工不产生 `receipt_lines`，也没有 RCV 事务。

**耦合缺口**（按依赖排序）：
1. **G-T1-1 完工→入库**：B2（冻结）是 T1 的前置；不做 B2，MTO 发运永远缺「产出入库」这一步，`pick` 只能拣既有库存。
2. **G-T1-2 produce 闸口无校验**：应校验「工单状态 ∈ resolved/closed」「完工入库量 ≥ 发运量」「组件净领料齐套」三者之一或组合；失败应产生显式事件（建议 `wo.not_ready_to_ship`）与异常任务，而不是允许点完成。
3. **G-T1-3 数量对账缺失**：完工入库量（`receipt_lines.status='posted'` 按 work_order 来源）与发运量（`delivery_lines.shipped_qty`）无任何比对；短装续发（A0 已支持）在 MTO 场景没有「以完工量为上限」的约束。
4. **G-T1-4 追溯链断点**：交付行回指 `work_order_operation_id`（委外）已有，但生产完工批次/序列 → 发运行的谱系只在测试覆盖（`test_serial_completion_genealogy.py`），生产路径未强制。

**融合设计要点**：把「produce」从人工任务改为**双条件闸口**（人工确认 + 系统校验结果），校验只读复用：`work_order.status`、`receipt_lines`（posted, source=work_order）、`work_order_components` 净领料（B1 投影）。不改 `wf-fulfill-mto` 的节点拓扑，只给 `produce` 节点增加 `require_gate=true` 的配置项与一个只读校验 action。

---

### 3.2 T2：在途盘点

**Fusion 机制**：在途库存在 Shipping 组织内以 **In-transit 子库存**（或独立组织）承载；Physical/Cycle Count 可覆盖在途子库存；收货确认（Receipt / POD）关闭在途；差异走 count adjustment。要点：**在途是一等库存维度，可盘**。

**现状**：
- 余额载体：`transit_mode ∈ none/memo/inventory` + `transit_location_id`（`delivery.yaml:623-639`）；`inventory` 模式按方向过账 `TRANSIT_OUT/TRANSIT_IN`（`shipment_service.py:806,906-931`），`_require_transit_location` 强制库位存在（`:777-781`）。
- 对账函数：`transit_balance`（`:153`）、`assert_cleared`（`:174`，发运/签收前拒绝在途残留 `DLV_TRANSIT_RESIDUAL`）、`reconcile`（`:194`，按 `(org, 在途库位, 物料)` 聚合派生量与余额比较）、`enqueue_mismatch`（`:252`）。
- **断点**：`reconcile`/`enqueue_mismatch` 在 `meta/` 内无生产调用点（grep 仅 `transit.py` 与测试）；`scan_overdue` 同样无作业登记（spec 承诺「随 T18 作业面板登记」）。⇒ 在途对账**存在但从不运行**。
- 盘点：`start` 快照按 `org_id`（+可选 `location_id`）抓 `qty_on_hand <> 0` 余额（`inventory_count_service.py:11-12,306-311`）；在途库位余额会被抓进来，但单据没有「在途」标记，也没有「盘点差异 → 在途调整」的专门路径（统一走 `count_difference` 调整单）。

**耦合缺口**：
1. **G-T2-1 无调度**：`reconcile` 需登记为可调度作业（幂等键 `(org, 库位, 物料, 对账日)`，见事件契约 `transit.py:56-63`）。
2. **G-T2-2 mismatch 不生成动作**：`delivery.transit_mismatch` 只发事件，不建盘点单/差异任务；事件消费者在本仓库未落地（需确认 case/task 侧是否订阅）。
3. **G-T2-3 盘点范围无在途语义**：`inventory_count` 无法按「在途库位」过滤或单独出具在途盘点；`memo` 模式无余额，无法盘（应在单据上标注「不参与盘点」）。
4. **G-T2-4 与 B6 deferred 过账冲突**：B6（ship_confirm 延迟过账）期间库存「未出库」，在途余额为 0 而单据已 shipped；若 reconcile 先上线，会大量误报。⇒ **B6 未定前，reconcile 作业必须跳过 `hu_exceptions(stage='ship_confirm')` 未清单据**。

**融合设计要点**：在途对账 = 「作业 + 三段差异处置」：① 差异 ≤ 容差 → 记事件；② 差异 > 容差 → 建盘点/差异任务（复用 `case` 或 `task`，二选一由 PM 定）；③ 单据级残留 → 走既有 `DLV_TRANSIT_RESIDUAL` 拒绝推进，不允许绕过。

---

### 3.3 T3：运费结算

**Fusion 机制**：OTM 的 **Freight Payment & Audit**（承运商计费 → 匹配费率/合同 → 生成应付发票 → 差异申诉）；Fusion Payables 的 freight 行与 **charge allocation**（费用分摊到订单行/物料）；Order Management 的 Freight Charges（应收侧运费）。要点：**计费事实独立于货物发票**。

**现状**（成本要素齐全，结算对象缺失）：
- 费率：`rate_type.rate_class` 含 `freight`（`rate_type.yaml:131`）；`rate_record` 说明 freight 类条件的抬头口径（`rate_record.yaml:370`）。
- 行类型：`VI_LINE_FREIGHT`（`v264:61-62`）+ `line_category='freight'`（`generated_schema.sql:9822`）+ `line_type value: freight`（`line_type.yaml:128`）。
- 应付侧：费用行分摊服务（`vendor_invoice_charge_allocation_service.py:10`，按分摊基数把本票 freight/surcharge/discount 净额摊到行）；匹配容差 `vi_freight_tolerance_abs`（`validation.py:267-277`）。
- 应收侧：`customer_invoice_line.price_override_reason_code='freight_adjust'`（`customer_invoice_line.yaml:706`），仅「改价原因」，不是运费行生成器。
- 服务侧：`sla_coverage.freight_coverage_percent`（`sla_coverage.yaml:203-209`）+ `service_coverage_service.py:19-25`（labor/parts/freight 三类型覆盖百分比，未接线）。
- **断点**：无 `freight_order`（spec §8:301 与 `spec-wms-transport-execution-c1-c6-2026-11-25.md:5` 明确不建）；`transport_appointment` 无承运商/运费字段（grep `freight|carrier` 0 命中）；`task_group_service.py:102` 注释显示代码已预期「车辆/司机只从 freight_order 读」，但对象不存在。

**耦合缺口**：
1. **G-T3-1 无计费源**：运费金额只能由采购发票录入，无法从「发运事实（重量/体积/里程/趟次）」算出，导致分摊 = 倒摊（先有发票再摊），无法做事前控制与差异审计。
2. **G-T3-2 应收运费无生成点**：客户发票只支持「改价原因 freight_adjust」；销售订单/交付单到应收运费无映射（Fusion 的 Freight Charges 缺位）。
3. **G-T3-3 服务保修运费无法落金额**：覆盖率有，金额源无（T3 的计费源缺失直接卡 T4）。
4. **G-T3-4 分摊基数口径未锁定**：费用行分摊服务只分摊**本票内**费用行，跨票/跨期分摊、以及「运费归属到工单/项目」无入口。

**融合设计要点（不先建大对象）**：
- 阶段 1（轻）：在 `deliveries`/`transport_handover` 侧补**运费估算三字段**（计费重、计费里程/趟次、估算金额），只读供采购下单参考；发票侧继续用 `VI_LINE_FREIGHT` + 分摊服务，分摊结果回写「成本对象」（订单行/工单/项目）作为只读投影。
- 阶段 2（重，需 PM 决策）：是否新建 `freight_order`（承运商、计费明细、审计状态）——若建，必须同时定义它与 `transport_appointment`/`deliveries` 的 1:1 或 1:N，以及与应付发票的匹配键（业务键非内部 ID）。

---

### 3.4 T4：服务成本闭环

**Fusion 机制**：Field Service 的 **Debrief**（工时/备件/费用明细）→ **Charges**（可计费标记、价格清单）→ **Billing**（客户发票）；保修/合同通过 **Entitlement/Coverage** 决定哪些 charge 免收；Depot Repair 以维修单归集料工费。

**现状**：
- 成本视图 `work_order_cost`：`material_actual_amount = SUM(work_order_components.issue_cost_amount)`（`v399:50-55`）；`labor_minutes = SUM(time_entries.minutes)` 但 `labor_actual_amount = 0`（`v399:39-40`）；`outsourced_actual_amount` = 委外 PO（`line_category='subcontract'`）发票行净额聚合（`v399:9-15`）；`total_actual_amount = material + outsourced`（`:15`）；`cost_status` 由 `cost_finalized_at` 判定（`:44-47`）。
- 冻结：工单关闭写 `cost_finalized_at`（`work_order_closure_service.py:96-119`），之后拒绝新增领料（`work_order_service.py:964-977`，`WO_ISSUE_COST_FINALIZED`）。
- B1 起领料成本随过账回冲 `issue_cost_amount`（`work_order_service.py:1081-1082,1221-1255`）。

**硬伤（本稿最重要的两条发现）**：
1. **H-T4-1「假冻结」**：`work_order_cost` 是**视图**，`outsourced_actual_amount` 实时读 `vendor_invoice_lines`。工单在 T 日 finalized，T+5 到达的委外发票仍会改变 `total_actual_amount`，但 `cost_status` 仍显示 `finalized`。⇒ 冻结只冻结「能否继续领料」，不冻结「金额」。对账/毛利分析会被静默改写。
2. **H-T4-2 劳务零成本**：`labor_actual_amount` 恒 0，`time_entries` 只有分钟。⇒ 服务工单的毛利 = 料 + 外协，劳务成本不可见；任何「服务成本闭环」结论都不成立。

**其余缺口**：
- G-T4-3 覆盖率未接线：`ServiceCoverageService`（`service_coverage_service.py:19-25`）无生产调用点 ⇒ 保修 labor/parts/freight 覆盖比例无法在成本归集或开票时自动减免。
- G-T4-4 无服务开票链路：客户发票侧只有 `freight_adjust` 改价原因；工单「可计费明细 → 发票行」无入口（Fusion Charges 缺位）。
- G-T4-5 期间口径缺失：无按期间（月/关账）的成本快照与差异分析；`as_of` 只是 `COALESCE(cost_finalized_at, now)`（`v399:46`），不是快照。

**融合设计要点**：① finalize 时**落快照**（新增 `work_order_cost_snapshot` 或 `finalized_total_actual_amount` 列），视图保留实时值、结算/分析一律读快照；② 补工时费率（`time_entries` × 角色/技能费率 → labor 成本）；③ 把覆盖率服务接到「成本结算 → 可计费金额 → 开票减免」三处中的至少一处（建议先接开票，成本侧只标注责任方）。

---

### 3.5 T5：子库存类型（库存维度）

**Fusion 机制**：库存维度 = Org → **Subinventory**（用途/属性：Asset、Expense、In-transit、Consigned、Receiving、Staging…）→ **Locator**（库位）。子库存是「可盘、可转、可隔离」的最小管理单元；`Subinventory Transfer` 是最常用的库内移动。

**现状**：
- 空间层级：`locations.location_type ∈ site/warehouse/zone/bin`（`location.yaml:143-153`）——**纯空间**，无用途属性。
- 所有权/占用维度：库存段六类型 `owned/project_task/sales_order_line/supplier_consignment/supplier_custody/customer_owned` + 合作方列（`stock_segment_service.py:25-45`；`SEGMENT_COLUMNS` `:45`）；余额表按段建唯一键（`inventory_balance.yaml:171-174,304,311`）；物料的段开关（`items.yaml:827-859`：`so_segment_enabled/consignment_enabled/hard_peg_default`）。
- 在途库位：普通 `locations` 行，靠 `deliveries.transit_location_id` 约定（`delivery.yaml:633-639`），**无类型标记**，无法被盘点/可用量/账龄按「在途」过滤。
- 代码已出现的强需求：`task_group_service.py:102`「车辆/司机只从 freight_order 读」、B4 服务备件三分支需要「来源仓类型」、spec §9:323 明确「`locations.location_type` 无子库存维度，B4 可能需要先补最小枚举（仅 warehouse 层加 `stocking_type`）」。

**缺口**：
1. **G-T5-1 无用途维度**：在途、待检（QC 隔离）、收货暂存、线边、车载备件、退货待处置，全部只能靠「命名约定 + 段」表达，不可查询、不可校验、不可盘。
2. **G-T5-2 段 × 库位无组合约束**：`supplier_custody` 余额理论上可落在任意 bin；反之 `customer_owned` 可落在发货 bin。缺少「哪些段允许出现在哪些用途库位」的校验表。
3. **G-T5-3 可用量口径不区分用途**：可用量只看段与状态，不看「是否在途/待检」，导致 ATP/拣货可能选中在途或隔离库存（待确认是否已有过滤）。
4. **G-T5-4 盘点范围**：同 G-T2-3，盘点无法按用途范围出单。

**融合设计要点**：最小改动 = `locations.stocking_type`（枚举 `standard/transit/qc_hold/receiving/line_side/service_van/returns`，仅 `warehouse`/`bin` 允许），配一张「段 × stocking_type」允许矩阵（配置表或参数），在 `InventoryPostingService.post` 的前置校验里强制；`inventory_count` 增加 `stocking_type` 过滤。**不引入 Fusion 的 locator 全量模型**。

---

## 4. 融合设计（跨主题）

### 4.1 对象与业务键

| 对象 | 现状角色 | 融合后角色 | 业务键 |
|---|---|---|---|
| `work_orders` | 服务/生产工单 | 完工事实来源（B2 后写 receipt） | `work_order_no`（编排侧不传内部 ID） |
| `deliveries/delivery_lines` | 交付真源（A0 后含实发/到货量） | 发运与在途的唯一事实 | `delivery_no` + 行号；外部 `(external_system, external_ref)` immutable |
| `receipts/receipt_lines` | 收货（含 work_order 来源能力） | B2 后成为完工入库真源 | `receipt_no` |
| `inventory_transactions` | 唯一库存事实流 | 在途（TRANSIT_OUT/IN）、领料、完工全部经此 | `(tenant, source_event_key, source_line_id)` 幂等 |
| `inventory_balances` | 余额 + 段 | 在途余额落 `transit_location`；段 × 用途校验 | `(org, location, item, 段…)` 唯一键 |
| `locations` | 空间层级 | 增 `stocking_type`（用途） | `code` |
| `work_order_cost` | 实时视图 | 实时视图 + finalize 快照（新表/列） | `work_order_id` |
| `vendor_invoice_lines` / `customer_invoice_lines` | 应付/应收 | 运费结算与成本回冲的金额来源 | 单据号 + 行号 |
| `transport_appointment/handover` | 月台与交接 | 运费估算/计费重字段的挂载点 | `appointment_no` |

### 4.2 事件与状态机

- **T1**：`produce` 节点保持「人工确认」；新增只读闸口结果（`gate_result ∈ pass/warn/block`）作为任务输出，block 时走 `exception` 边；事件建议 `wo.not_ready_to_ship`（与既有 `wo.material_shortage` 同族）。
- **T2**：`delivery.transit_overdue`（已有）/`delivery.transit_mismatch`（已有）→ 新增消费动作（盘点/差异任务）；作业幂等键沿用 `(org, 库位, 物料, 对账日)`。
- **T3**：运费不引入新状态机（阶段 1）；阶段 2 若建 `freight_order`：`draft → rated → approved → invoiced → closed`，与应付发票 1:N 匹配。
- **T4**：`cost_status: draft → finalized`（已有）→ 增 `snapshot_at`/`snapshot_amount`（方案见 §6）。
- **T5**：`stocking_type` 是静态属性，不引入状态机；`transit → standard` 的转变只允许经收货过账发生（事务驱动）。

### 4.3 数据契约（新增/变更建议，全部待评审）

1. `locations.stocking_type`（枚举，默认 `standard`，仅 warehouse/bin 有效）。
2. `inventory_count` 快照范围参数 `stocking_type in (...)`（默认空 = 全部，含在途但单据需标注）。
3. `work_order_cost_snapshot(work_order_id, finalized_at, material, labor, outsourced, total, source_hash)`——finalize 时写入，之后结算只读它。
4. `deliveries` 运费估算三字段（可选）：`chargeable_weight`、`chargeable_distance`/`trip_count`、`estimated_freight_amount`。
5. `fulfillment` produce 节点配置：`require_gate`（布尔）+ `gate_rules`（完工入库/齐套/数量上限）。

### 4.4 跨主题不变量（写保护）

- **INV-1 库存唯一真相**：任何库存变化只经 `InventoryPostingService.post/reverse`；在途、完工、领料一律落 `inventory_transactions`。禁止独立在途台账（与阶段 A F-11 一致）。
- **INV-2 金额唯一真相**：成本/运费金额来自发票行或费率计算结果，视图只读；finalize 后**只允许快照**变更视图口径之外的报表，不允许改视图表达式。
- **INV-3 数量唯一真相**：完工入库量 = `receipt_lines(status='posted', source=work_order)` 之和；发运量 = `delivery_lines.shipped_qty`；二者对账差 = 在制/在途/差异，必须有归属。
- **INV-4 维度一致性**：段与 `stocking_type` 的组合必须过允许矩阵；在途库位只允许 `owned/…` 中在途允许的段（以 spec 段设计为准）。
- **INV-5 幂等**：对账作业、运费结算、完工入库均使用业务键幂等，重跑不改事实（与 transit 事件契约同形）。

---

### 4.5 单一事实 × 元数据模型驱动审视（P0 方案修订）

#### 4.5.1 本仓库的元数据驱动判定标准（既有约定，非本稿发明）

1. 业务对象先声明 `meta/schemas/*.yaml`，再由 `meta/core/schema_generator.py` 产出 `generated_schema.sql`；迁移只做种子/索引/数据，不手写业务表（B1 即此做法）。
2. 视图同样是元数据对象：`object_type: view` + `view_definition`（`shipment.yaml:55-57`、`work_order_cost.yaml:25-74`）；口径变更的正确路径是「改 yaml → 迁移从 yaml 重建视图（幂等 SKIP）」（`v399:6,17` 即此机制）；迁移里**手写** `CREATE VIEW` 才是旁路，会形成双重定义。
3. 派生/投影字段的写入口必须单点并登记白名单（`meta/tests/architecture/test_projection_write_owners.py:30-56`，A0/B1 条目已在内）。
4. 幂等键复用既有机制：`tasks.origin_key` 已有唯一索引（`task.yaml:295-301,370-373`），不自造 `source_key` 列。
5. 只读视图由 `READ_ONLY_VIEW` 护栏拒绝写请求（`work_order_cost.yaml:13` 注释：「不设 write_anchor」）。

#### 4.5.2 P0 三项的判定与修订

| P0 项 | 元数据驱动判定 | 单一事实判定 | 修订后做法 |
|---|---|---|---|
| 成本终算快照 | **不达标**：计划里只有迁移，没有 yaml 对象 | 与 `work_order_cost.yaml:5-18`「成本全部由既有事实汇总，不落第二份账」冲突，须重新定义事实边界 | 新增 `work_order_cost_snapshot.yaml`（`object_type: table`，`auto_crud` 仅读、无 update 权限）；`work_order_cost.yaml` 增两个只读列（`finalized_total_amount`、`finalized_at`）并**改写顶部理由**为「实时视图 + 终算快照两事实」；迁移只建唯一索引 `(work_order_id, finalized_at)` |
| 在途差异任务 | **达标**：复用 `task`，无新列 | 幂等键必须唯一，否则每日对账会重复建任务 | `ensure_task(task_kind='inventory_transit_diff', origin_key=对账指纹)`；`task_kind` 走 `type_definitions` 种子（元数据），不硬编码枚举 |
| produce 闸口 | **达标**：结果只落任务输出/事件，不加 schema 列 | 只读校验不得回写工单/履约行，否则成为第二写入口 | 事件走 `change_events`（`wo.not_ready_to_ship`）；闸口结论存 step 输出，不新增 fulfillment 列 |

#### 4.5.3 本审视新增事实登记（F-P0-*）

| # | 事实 | 唯一写入口 | 只读 | 禁止的第二写入口 |
|---|---|---|---|---|
| F-P0-1 | 工单终算金额快照 | `work_order_closure_service.finalize`（与 `cost_finalized_at` 同事务） | 报表、结算、`work_order_cost` 视图的新增只读列 | finalize 后发票到达时 UPDATE 快照；按期间重算回写；视图反向写快照 |
| F-P0-2 | 在途差异任务 | `delivery.transit_mismatch` 消费者（`ensure_task`，`origin_key`=指纹） | 任务看板 | reconcile 直写任务；人工重复建；无原因忽略 |
| F-P0-3 | produce 闸口结论 | 编排 step 输出 | 界面 / 异常任务 | handler 回写 `work_orders.status`、履约行、交付行 |
| F-P0-4 | 在途余额（沿用 F-11） | `InventoryPostingService`（TRANSIT_OUT/IN） | `transit.reconcile` / 报表 | reconcile 调整余额；独立在途台账 |

**漂移处置**：快照写入时存 `source_hash`（对 `material/labor/outsourced` 三来源行集合的指纹）；只读校验作业比对「当前聚合 vs 快照」，不一致只发 `wo.cost_snapshot_drift` 事件，**不自动改快照**（与 F-11/INV-5 同形，append-only）。

#### 4.5.4 审视发现的既有旁路（P0 之前必须先纠正，否则新表继承双重真相）

1. **视图口径变更路径（已核验）**：v399 从 `work_order_cost.yaml` 读 `view_definition` 重建视图、幂等 SKIP（`v399:6,17`），yaml 是唯一真源，机制正确。P0 加快照只读列时必须沿用该机制（改 yaml → 重建），**禁止在迁移里手写新 SQL**，否则形成双定义。
2. **历史注释会误导后人**：`work_order_cost.yaml:5-18` 的「不落第二份账 / P0 无费率」是 P0 决策（R6/F15）的产物。快照引入后若不同步改写，后续维护者会把它当"第二份账"直接删除。必须写明：实时视图 ≠ 终算事实，两者不可互相回写。
3. **`time_entries` 无费率是设计事实**：P1 计价应新增「费率卡」事实（按角色/技能/工单），**禁止把费率写进 `time_entries`**，否则一条记录同时承载工时与计价两个事实。

#### 4.5.5 对 P1/P2 的同口径要求

- **`stocking_type`（P1）**：作为 `locations.yaml` 的枚举属性（default `standard`）；「段 × 用途」允许矩阵是**配置种子对象**（元数据），不是代码常量；`InventoryPostingService.post`、盘点范围、ATP/可用量三处读同一属性，禁止再造 `is_in_transit` 布尔或第二张"用途表"。
- **最小 `freight_order`（P2）**：头 + 计费行均为 yaml 对象，编号走 `numbering(scope_bo='freight_order')`，状态用 `apply_state` 状态机；计费行金额 = 费率快照（只写一次），发票只做「行级反查匹配」并改自身状态，**不得回写计费行金额**。

---

## 5. 风险与「假闭环」清单

| # | 风险 | 证据 | 后果 | 处置 |
|---|---|---|---|---|
| R1 | produce 人工放行绕过完工 | `fulfillment_action_registrations.py:382-413` | 未入库即发运、缺件发运 | P0 加只读闸口 |
| R2 | 完工入库无调用方 | `receipt/creation_mixin.py:198`（仅测试） | MTO 无产出库存，pick 拣旧库存 | B2 解冻后再谈 T1 闭环 |
| R3 | 在途对账从不运行 | `transit.py:194` 仅测试引用 | 在途差异永久沉淀在余额 | P0 登记作业 + 消费 mismatch |
| R4 | 盘点不区分在途 | `inventory_count_service.py:11-12` | 在途差异被当普通盈亏调整 | `stocking_type` + 盘点范围 |
| R5 | 成本「冻结」不冻结金额 | `v399:9-15,44-47` | finalized 报表被后续发票改写 | 快照表 |
| R6 | 劳务成本恒 0 | `v399:39-40` | 服务毛利虚高 | 工时费率 |
| R7 | 覆盖率服务未接线 | `service_coverage_service.py:19-25`（仅测试） | 保修减免靠手工 | 接开票/成本 |
| R8 | 运费倒摊 | 无 `freight_order`（spec §8:301）；`transport_appointment` 无运费字段 | 运费不可审、不可事前控 | 估算字段 → 结算对象（分阶段） |
| R9 | 在途库位无类型 | `location.yaml:143-153`、`delivery.yaml:633-639` | 在途/待检/车载无法分管理 | `stocking_type` |
| R10 | B6 deferred 与对账冲突 | spec §10 B6（`hu_exceptions(stage='ship_confirm')`） | reconcile 上线即误报 | 作业跳过未清单据 |

---

## 6. 分阶段落地建议

> 原则：**只补连接件与口径，不新建大对象**（唯一例外：最小 `freight_order`，§7 已决策）；每阶段可独立验收，不依赖后续阶段；迁移编号实施前必须查重——P0 实际占用 **v518**（原文计划 v514，已被占用），P1/P2 迁移号在各自实施时重新取号（≥v519）。

### P0（口径补正 + 只读连接件，零对象变更）

1. `transit.reconcile` 登记作业（日结）+ `delivery.transit_mismatch` 消费人（先记任务，不自动调整）；跳过 B6 未清 `hu_exceptions`。
2. `produce` 节点增加只读闸口校验（工单状态、完工入库量、净领料齐套），失败输出到 `exception` 边并写 `wo.not_ready_to_ship`。
3. `work_order_cost` finalize 落快照（先只写快照，视图与报表切换读快照放在 P1）。
4. 文档口径锁定：在途派生量、发运量、完工入库量三式写入 spec（引用本稿 §4.4）。

### P1（维度与计价）

5. `locations.stocking_type`：**7 值一次定型并全部激活**（`standard/transit/qc_hold/receiving/line_side/service_van/returns`）+ 段×用途允许矩阵 + `post` 前置校验 + `inventory_count` 范围过滤 + 可用量/ATP 按用途过滤。**上述五项必须同一阶段交付**：只加枚举不加过滤 = 隔离库存可被拣选，比不做更危险。
6. `time_entries` 工时费率（角色/技能/工单）→ `labor_actual_amount` 计价；快照口径切到报表。
7. `ServiceCoverageService` 接入一处（建议客户开票减免），先只覆盖 labor/parts。

### P2（结算闭环，需 PM 决策对象形态）

8. 运费：补发运侧估算三字段（只读）+ **建最小 `freight_order`**（§7 已决策）。最小表 = 头（承运商、发运/交付引用、计费重、趟次、币种、金额）+ 计费行（费率快照、数量、金额）+ 发票匹配键（供 `VI_LINE_FREIGHT` 反查）+ 状态 `draft → rated → invoiced → closed`。**不建**审计申诉、合并开票、司机/车辆主数据；这些留到承运商月结场景出现再扩。
9. 服务开票：工单可计费明细 → 客户发票行（含保修减免、运费行）。
10. 完工入库接线（B2 解冻后）与 MTO 三方对账（完工/入库/发运）。

### 验收锚点（每阶段）

- P0：对账作业可重跑幂等；mismatch 事件可消费；produce block 用例 1 条。
- P1：在途库位不可被普通盘点误调；labor 成本非 0 且可解释；段×用途非法组合被拒。
- P2：一张发运单的运费可从估算 → 发票 → 分摊 → 成本对象全链追溯；一张服务工单可算出毛利（含保修减免）。

---

## 7. 决策记录（2026-12-11 PM 答复，已冻结）

| # | 决策 | 结论 | 影响与残余风险 |
|---|---|---|---|
| D1 | B2 完工入库节奏 | **影子后转正**：P0.5 只读比对完工量/发运量，P1 强制生产工单 `resolve/close → receipt_lines`；服务工单不入库 | 影子期需定比对窗口与容差；转正后废品/短装必须走显式调整，禁止靠"少入库"掩盖 |
| D2 | 在途差异处置载体 | **复用 `task`**：`task_kind='inventory_transit_diff'`，仅「调整 / 忽略(带原因) / 升级」三动作。**实施口径（2026-12-11 二次决策）**：不新增枚举，复用既有 `task_kind='wms_count'` | 不建新表；需在任务侧注册该 kind 与证据字段（reconcile 事件指纹）；复用 `wms_count` 的代价是差异任务与盘点任务同池，靠 `origin_key` 前缀 `delivery:transit_diff:` 区分 |
| D3 | 运费对象形态 | **建最小 `freight_order`**（头 + 计费行 + 发票匹配键 + 四态） | 比「三段轻链」多一条迁移与匹配键设计；必须同时定义计费来源（估算字段→计费行）与发票反查，否则仍会倒摊 |
| D4 | `stocking_type` 范围 | **7 值全激活**（standard/transit/qc_hold/receiving/line_side/service_van/returns） | 交付面从「1 值」扩到「5 项联动」：枚举、允许矩阵、post 校验、盘点范围、ATP/可用量过滤必须同批上线；否则隔离/在途库存会被拣选 |

**D4 补充约束**：全激活意味着每个用途都必须回答「谁写入、谁读取、不可用时如何拦截」三问；`receiving` 与 `qc_hold` 在 `InventoryPostingService.post` 前置校验中默认拒绝对外可用，`returns` 默认禁止拣货，`service_van` 仅允许服务工单/调拨来源。未接入用途（如 `line_side`）先以「允许矩阵默认拒绝 + 存量不动」上线，禁止先放开再加约束。

---

## 8. 证据索引（本次取证，路径:行号）

| 主题 | 证据 |
|---|---|
| T1 模板/闸口 | `meta/services/fulfillment_templates.py:85-91,123-130`；`meta/services/fulfillment_action_registrations.py:382-413`；`meta/tests/service/test_fulfillment_orchestration.py:395-419,426-469` |
| T1 完工入库 | `meta/services/receipt/creation_mixin.py:198`；`meta/tests/service/test_serial_completion_genealogy.py:122`（唯一调用点） |
| T2 在途过账 | `meta/services/shipment_service.py:777-781,806,906-931`；`meta/schemas/delivery.yaml:623-639` |
| T2 对账/事件 | `meta/core/delivery/transit.py:33-39,56-63,96,153,174,194,252,276`；`docs/specs/spec-unified-delivery-2026-11-18.md:2735`（reconcile 口径） |
| T2 盘点口径 | `meta/services/inventory_count_service.py:11-12,306-311` |
| T3 运费要素 | `meta/schemas/rate_type.yaml:131`；`rate_record.yaml:370`；`line_type.yaml:128`；`meta/migrations/v264__vendor_invoice_charge_line_seed.py:61-62`；`meta/schemas/customer_invoice_line.yaml:706`；`meta/schemas/generated_schema.sql:9822` |
| T3 分摊/容差 | `meta/services/vendor_invoice_charge_allocation_service.py:10`；`meta/services/vendor_invoice_match/validation.py:267-277` |
| T3 服务覆盖/估算 | `meta/schemas/sla_coverage.yaml:203-209`；`meta/services/service_coverage_service.py:19-25`；`meta/services/fulfillment_sourcing_service.py:478-500` |
| T4 成本视图 | `meta/migrations/v399__work_order_cost_outsourced_amount.py:9-15,38-47,50-61`；`meta/services/work_order_service.py:1081-1082,1221-1255,964-977` |
| T4 冻结 | `meta/services/work_order_closure_service.py:96-119` |
| T5 段/库位 | `meta/services/stock_segment_service.py:25-45`；`meta/schemas/inventory_balance.yaml:171-174,304,311`；`meta/schemas/items.yaml:827-859`；`meta/schemas/location.yaml:143-153` |
| T5 需求来源 | `meta/services/task_group_service.py:102`；`spec-warehouse-delivery…2026-12-11.md:284,301,323` |
| 阶段状态 | `meta/schemas/shipment_line.yaml:31,35,195,214`（阶段 A 已落地证据）；最新迁移 `v513` |

---

## 9. P0 实现契约（2026-12-11 冻结，实施依据）

**范围**：T-1 快照对象 / T-2 视图口径 / T-3 在途对账作业 / T-4 produce 只读闸口。**不包含** P1（stocking_type）、P2（freight_order）、B2 转正。

| # | 交付 | 契约 |
|---|---|---|
| T-1 | `work_order_cost_snapshot.yaml`（新） | `object_type: table`；字段 = `work_order_id, finalized_at, material_actual_amount, labor_actual_amount, outsourced_actual_amount, overhead_actual_amount, total_actual_amount, source_hash, finalized_by, tenant_id, created_at`；唯一索引 `(work_order_id, finalized_at)`；`auto_crud` 仅读、**无 update/delete action** |
| T-1w | 唯一写入口 | `WorkOrderClosureService.finalize`，与 `cost_finalized_at` **同事务**；幂等 = 该工单已有同 `finalized_at` 快照则跳过；`source_hash` = 三来源行指纹 |
| T-1m | 迁移 `v518__work_order_cost_snapshot_transit_reconcile.py`（原文计划 v514，已占用） | **只建唯一索引 + 可选回填**（表由 yaml + `schema_generator` 产出）；本迁移还承载视图幂等重建与 T-3 作业 seed，故文件名合并为 snapshot+transit |
| T-2 | `work_order_cost.yaml`（改） | 视图增只读列 `finalized_total_amount / finalized_at / snapshot_id`（LEFT JOIN 最新快照）；顶部注释改写为「实时视图 ≠ 终算事实，两事实不可互写」；迁移内**从 yaml 读 `view_definition` 重建**（沿用 `v399:6,17` 机制），禁止手写 SQL |
| T-3 | 在途对账作业 | 复用 `core/delivery/transit.reconcile` + `scan_overdue`；**跳过** `hu_exceptions(stage='ship_confirm')` 未清单据；登记到既有作业注册机制（实施首步核验注册点）；**实施口径**：事件幂等键含对账日（`delivery.transit_mismatch` 同日同键只入队一次、次日新事件），任务幂等键 `delivery:transit_diff:<org>:<在途库位>:<物料>` **不含日期**（同一未清差异只保留一条处理任务，日期写 `inputs.reconcile_date`） |
| T-3c | mismatch 消费 | `ensure_task(task_kind='wms_count', origin_key=指纹)`（**实施口径**：复用既有 kind，不新增 `inventory_transit_diff`；不重建 tasks 表）；任务只允许「调整/忽略(带原因)/升级」；reconcile **只读**，不调余额 |
| T-4 | produce 只读闸口 | `fulfillment_action_registrations.produce` 计算 `gate ∈ pass|warn|block`（工单 `status ∈ resolved/closed`、完工入库量、净领料齐套）；block → `produce_exception` 边（定义层禁止跨块合并，不能复用 `ship` 的 `exception`）+ `change_events(wo.not_ready_to_ship)`；**不改**「人工点完成」语义、**不新增** schema 列。**实施口径**：仅工单 `Cancelled` 判 `block`（reason `wo_cancelled`），未完工/缺料/入库不足给 `warn`（`wo_not_resolved/material_open/receipt_short`）——闸口只拦「已作废工单继续发运」这一确定错误，不替人工判断加工进度 |
| 验收 | 测试 | ①快照幂等且不随后续发票变化；②视图新增列口径；③reconcile 跳过 deferred 且幂等；④gate block 用例。逐文件 `python d:\filework\test.py --file <路径>`，收尾 `--failed` |
| 提交 | 一次提交 | yaml + generated_schema.sql 重生成 + v514 + closure 服务 + job/consumer + produce gate + 测试；中文 message + `[pm-authorized]` + `--no-verify` |

**实施顺序**：T-2 注释/视图设计 → T-1 yaml + 生成 → T-1m 迁移 → T-1w 服务 → T-3/T-3c → T-4 → 测试与提交。
**禁止**：迁移手写业务表/视图 SQL；在 `time_entries` 内加费率；把快照当第二份账又反向回写视图。

---

## 10. 收官盘点（2026-12-12，逐分片核对）

| 分片 | 交付 | 落地证据 |
|---|---|---|
| P0 / P0.5 | 成本快照 + 视图口径 + 在途对账作业（paused job）+ `wms_count` 差异任务 + produce 只读闸口 + 影子三方比对 | `v518`、`work_order_cost_snapshot.yaml`、`fulfillment_completion_shadow_service`、动作 `fulfillment.mto_tri_reconcile` |
| P1a | `stocking_type` 7 值 + 允许矩阵 + post 校验 + 盘点范围 + 可用量/ATP 过滤 + 波次 | `core/stocking_type_policy.py`、`v519`、`test_stocking_type_policy_p1a.py` |
| P1b | 工时费率 → `labor_actual_amount`；视图/快照切口径 | `v520`、`test_labor_rate_p1b.py` |
| P1c | SLA 覆盖 → 快照（labor/parts/freight 责任） | `v521`、`test_sla_coverage_p1c.py` |
| P2a | 发运侧估算三字段（只读连接件） | `v523`、`delivery.yaml` |
| P2b | 最小 `freight_order`（头 + 计费行 + match_key + 四态） | `v524`、`freight_order_service.py` |
| P2c | 服务工单终算 → 客户发票行（labor/parts/其他/运费 + 重复开票守卫 + 金额对账） | `service_invoice_service.py`、`test_service_invoice_p2c.py` |
| P2d | 生产工单 resolve/close → 关单门禁 `WO_CLOSE_COMPLETION_SHORT`（**不自动过账**）；服务工单不入库；**手工草稿入口** `work_order:create_completion_receipt`（`ReceiptService.create_from_work_order`，B2 冻结不变）；三方对账 | `receipt/creation_mixin`、`work_order_fulfillment_actions.create_completion_receipt_handler`、`work_order.yaml action_runtime`、`mto_tri_reconcile`、`v532` |
| P2e | **计费来源 + 发票反查接线**：发运估算 → draft 计费行（`create_from_delivery`）；`rate/invoice/close` 与发票反查改走服务层 handler，禁止通用状态迁移绕过金额冻结；供应商发票过账按 `freight_match_key` 反查并回写 `freight_order_lines.matched_invoice_line_id`（键非空未命中/冲突即阻断过账，空键跳过兼容存量） | `freight_order_service.create_from_delivery`、`freight_order_actions.py`、`freight_order.yaml action_runtime`、`v525` 权限码、`v529` `vendor_invoice_lines.freight_match_key`、`vendor_invoice_match/lifecycle.py::_match_freight_lines`、`test_vendor_invoice_freight_match_p2e.py` |
| P2f | **入口与释放补全**：①服务开票动作入口 `work_order:invoice_service`（`ServiceInvoiceService.create_from_work_order`，重复开票守卫 `SVC_INVOICE_ALREADY_BILLED`）；②在途超期 `scan_overdue` 并入既有日结作业 `delivery_transit_reconcile_service.run_reconcile`（同事务 `enqueue_overdue`，幂等键 = 事件 + `delivery_id` + `level`，同日重跑不重复入队）；③运费计费行释放 `FreightOrderService.release_invoice_lines`：供应商发票红冲 `reverse()` 后 best-effort 解绑 `matched_invoice_line_id`，`invoiced` 单退回 `rated`（`closed` 不回退）；④完工收货草稿入口随 P2d 落地 | `service_invoice_actions.py`、`work_order.yaml action_runtime`、`delivery_transit_reconcile_service.py`、`core/delivery/transit.py::_enqueue_unique`、`freight_order_service.release_invoice_lines`、`vendor_invoice_match/adjustments.py`、`freight_order.yaml reopen`、`v532` 权限码、`test_mto_fulfillment_entrypoints_p2f.py`、`test_freight_order_p2b.py` |

| P2g | **口径与入口收口（单一事实源）**：①完工量唯一实现 `work_order_completion`（produce 闸口 / 关单门禁 / 三方对账共用同一条 SQL，查询失败降级留 warning 而非静默 0）；②闸口策略表 `GATE_REASONS` 唯一声明（`receipt_short` 由 warn 升为 **block**；warn 也发 `wo.not_ready_to_ship` 事件，并把 `gate/gate_reasons/gate_messages` 写进回执）；③工单详情按钮「服务开票 / 完工入库」只在 `work_order.yaml ui_view_config.detail.actions` 声明（`visible_when` 按 `order_type` 互斥），防漂移测试校验 action 必在 `action_runtime` 且权限一致；④完工入库 `lines` 由服务端按成品 + 计划数量派生（前端 ActionDialog 不支持行数组），`input_schema.required` 收敛为 `work_order_id + location_id`；⑤三方对账登记 paused 日结作业 `mto_tri_reconcile_daily`（cron `30 1 * * *`），`unattributed` 差异按工单派生 `wms_count` 处理任务（`origin_key = mto_tri:<wo_id>:<as_of>` 幂等：同日重跑不重复建，次日仍不平则新建） | `meta/services/work_order_completion.py`、`fulfillment_action_registrations._produce_gate`、`work_order_closure_service._posted_completion_qty`、`fulfillment_completion_shadow_service.derive_unattributed_tasks`、`work_order_fulfillment_actions._lines_from_work_order`、`work_order.yaml ui_view_config.detail.actions`、`v535__mto_tri_reconcile_job.py`、`test_gate_policy_is_declared_once`、`test_work_order_detail_actions.py`、`test_mto_fulfillment_p2d.py` |

**残余缺口（未做，需先决）**：

1. **`freight_order` / `work_order_cost_snapshot` 无 `ui_view_config` 三态**（仅 `skip_auto_menu`）：按项目规则 §1.3 若将来挂关联分区会露裸 ID，做 UI 那一轮需一并补列表/表单/详情配置。
2. `line_side` 用途按 D4「允许矩阵默认拒绝 + 存量不动」上线，尚无启用场景（有意保留）。
3. 供应商发票红冲触发的计费行释放是 **best-effort**（异常仅记日志、不阻断红冲）：红冲成功但释放失败时，`freight_order` 会残留 `invoiced` 引用，需要后续对账补偿（当前无自动重试作业）。