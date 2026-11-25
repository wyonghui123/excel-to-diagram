# 作业层二次头部产品研究（TS 项裁决建议）

> 目的：针对 [作业层任务册 §10](file:///d:/filework/excel-to-diagram/docs/specs/tasks-wms-work-execution-2026-11-25.md) 的 TS-1–TS-9，用头部产品的既有做法给**可裁决的建议**，不做新架构。
> 方法：复用第一轮仓内研究（[执行模型头部校准](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-leaders-2026-11-23.md)、[跨行业 MES 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-mes-process-crossindustry-2026-11-24.md)、[运输执行厂商研究](file:///d:/filework/excel-to-diagram/docs/specs/research-transport-execution-vendors-2026-11-24.md)、[HU Move](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-move-2026-11-23.md)），只对 TS 涉及的具体机制做公开资料核对。
> 对标：SAP S/4HANA EWM + PP-PI、Microsoft Dynamics 365 SCM、Manhattan Active WM、Blue Yonder WMS；流程行业以 SAP 流程订单为主证据。
> 结论先行：**9 项全部可裁决，其中 5 项建议直接采纳（含 2 项推翻本册原写法），3 项建议调口径，1 项无需研究。**

---

## 1. 结论总表

| TS | 建议 | 依据（产品做法） | 改对象？ | 影响 |
|---|---|---|---|---|
| TS-1 | **采纳**：`MOVE_OUT/MOVE_IN` 作为账务码种子（`category=transfer`），WT（`warehouse_task`）是执行实体；事务码不进 UI 流程 | EWM 用 WT 承载移动、HU WT 不预留；账务码只是过账语义 | 否 | A8 的 M3 改为「种子两行」；§4.3 回写 |
| TS-2 | **采纳方案 ①**：`inventory_reservation` 加 `wave_line_id`；`wave_line.reservation_group_key` **删除** | EWM 波次生成 WO 的任务直接引用需求行 + 库存确定结果；分配结果不在需求行冗余 | 是（主数据对象，需跨册协调） | B1 可开工；§2.5/§3 回写 |
| TS-3 | **采纳**：统一 `ADJ_INCREASE/ADJ_DECREASE` | 产品不设同义码；D365 也只有 issue/receipt 两类语义 | 否（只改文档/实现） | B3 盘点差异过账 |
| TS-4 | **调口径**：新增 `category='status'`，`STS_OUT/STS_IN` 归该 category | 库存类别变更（unrestricted→blocked）无物理移动，SAP 也按「库存类别转移」单独处理 | 是（扩 CHECK） | AC-07 归 P2；报表不被 transfer 污染 |
| TS-5 | **调口径**：策略三对象归主数据册；本册 `strategy_sequence_id` 仅弱引用；过渡期用 FIFO/FEFO 两条内建策略 | EWM：搜索序列（控制指示符 + 过程类型）→ 存储类型序列 → 存取策略，两层配置；策略是独立主数据 | 否（本册不建） | B1 前确认归属册，否则走过渡策略 |
| TS-6 | **采纳 + 1 处不照搬**：报工按 `output` 行、数量用正数 + `output_type`；倒冲用 flushing 语义 | SAP 联副产品在流程订单物料清单中以负数量表示，leading co-product = 主产品；D365 flushing 四种（Manual / Start / Finish / Available at location） | 是（`production_task_output`，P2） | D1/D2 改造；P1 用 `supply_type` 推导 |
| TS-7 | 无需研究（正面结论） | — | 否 | 直接作为「依赖已就绪」证据 |
| TS-8 | **采纳方案 ②**：事务×序列号明细 + `serial_number` 存当前状态 | D365 把序列号作为库存维度随每笔事务落账；SAP 序列号挂单据/WT | 是（P1 新表/明细） | A8 扩展；`serial_tracked` 物料可作业 |
| TS-9 | **采纳**：定义确认载荷契约，服务端权威，离线只重放同一 `client_token` | EWM RF 框架、D365 仓库移动应用均为任务驱动 + 服务端校验；不做本地先扣减 | 否（契约文档） | A9/A12 输入侧对齐 |

---

## 2. 逐项研究

### 2.1 TS-1：移动的事实载体

**产品做法**
- SAP EWM 的执行文档是 **WT（warehouse task）**：HU WT 表示「搬一个 HU」，**不预留库存**，只带 HU、数量、源/目标位；产品 WT 才管数量与预留。装/卸也由 HU WT 承载。
- 账务只发生在 WT 确认时；WT 类型决定动作语义，**不存在「先写 OUT 再写 IN」的 UI 流程**。

**建议**
- 保留 `MOVE_OUT` + `MOVE_IN` 配对：本地数量账是复式（SOT-E5 / 余额投影），配对是零差异重算的前提。
- 但明确分层：`warehouse_task` = 执行实体（对应 WT）；事务类型 = **账务码**，只在过账层出现，不进任务 UI / 不进状态机。
- M3 从「登记已允许」改为「向 `inventory_transaction_types` 种子两行（`category=transfer`）」，并补 `description='库内移动（内部，无财务影响）'`。
- **不照搬** EWM 的 WT Type 树：本册用 `task_kind_profile.transaction_profile` 表达差异；P2 若出现装卸/中转等特殊过账，再加 profile 行。

### 2.2 TS-2：预留与波次的关联

**产品做法**
- EWM：波次生成 warehouse order，WO 的任务直接引用需求行 + 库存确定结果；波次行不保存「已分配量」。
- Manhattan：wave planning 只做分组与释放，分配在分配引擎完成，结果落在分配/预留记录。

**建议（唯一与 SOT 一致的选择）**
- 在 `inventory_reservation` 加 `wave_line_id`（弱引用、可空）。
- 删掉 `wave_line.reservation_group_key`：它是「预留分组」的另一种说法，会与 `wave_line_id` 形成双轨，且违反 W-07（波次行不存分配）。
- 追溯链改为：`wave_line → reservation(wave_line_id) → task(reservation_id) → warehouse_task`；`warehouse_task.wave_line_id` 保留为冗余定位（只读，创建时写入，不参与对账）。
- 影响：`inventory_reservation` 属主数据/库存对象（他人文件）→ 需跨册协调；B1 开工前必须落，否则只能靠 `demand_object_*` 反查。

### 2.3 TS-3：调整类事务码命名

**产品做法**：产品只保留一种语义（issue / receipt / adjustment），不维护同义码。

**建议**：规格 §4.2 统一为 `ADJ_INCREASE / ADJ_DECREASE`；B3 盘点差异只用这两个码，不新增 `ADJ_IN/ADJ_OUT`。文档回写即可，代码零改动。

### 2.4 TS-4：`STS_*` 的归类

**产品做法**：SAP 的库存类别变更（unrestricted → blocked / quality）是「库存类别转移」，不产生物理移动，报表上与库内移动分开统计。

**建议**
- 扩 `inventory_transaction_types.category` CHECK 为 5 值：`receipt / issue / transfer / adjustment / status`。
- `STS_OUT / STS_IN` 落 `category='status'`，`description='库存状态变更（质检/冻结）'`。
- 好处：`transfer` 报表只含物理移动（MOVE 对），质检状态变化不污染移动量；AC-07 仍在 P2 验收。
- 备选（不推荐）：`category='transfer'` + `is_status_change` 标记 —— 需要在每个报表里再过滤一次，容易漏。

### 2.5 TS-5：波次与上架/补货策略

**产品做法**
- EWM：**存储类型搜索序列**由「上架控制指示符 + 过程类型」决定 → 命中存储类型序列 → 再由存取策略（如加库存/空位/固定位）选具体库位；策略是独立配置对象，不是波次字段。
- Manhattan：slotting 与 putaway 算法独立于波次。

**建议**
- 本册只保留 `wave.strategy_sequence_id` 弱引用（可空），**不建策略表**；`strategy_sequence / strategy_sequence_line / putaway_rule / replenishment_policy` 归主数据册 P1（统一对象模型已列）。
- 过渡方案（若主数据册未先落）：B1 内建 `fifo / fefo` 两条排序策略，用 `strategy_sequence_id` 为空表示「默认」，并在 profile 里选。**退出条件**：主数据册落地后切表，不改任务模型。
- 注意：不要把「策略」写进 `wave_line`（会变成第二个分配事实）。

### 2.6 TS-6：联副产品与倒冲

**产品做法**
- SAP 流程订单：联产品/副产品在物料清单中以**负数量**出现；leading co-product 为主产品，其余为非主导联产品；副产品是负数量的物料行。
- D365：**flushing principle** 四种 —— `Manual`（手工领料）/ `Start`（开工倒冲）/ `Finish`（完工倒冲）/ `Available at location`（库位可用即扣）；按物料默认值 → BOM 行 → 工序分层覆盖。

**建议**
- 报工明细独立：`production_task_output(task_id, output_line_id, qty, uom_id, output_type, batch_id)`，`output_type` 直接取主数据 `work_definition_operation_output.output_type`（`product / co_product / by_product`）。
- **数量一律正数 + 类型区分**，不照搬 SAP 负数量：负数只解决成本符号，会让库存、报表、移动端读数都别扭；成本符号由 `is_primary / cost_allocation_pct` 处理。
- 倒冲：P1 先按 `supply_type` 推导（`pull` → 报工自动 `ISSUE_TO_WO`；`push` → 生成领料任务）；P2 在 `work_definition_item_requirement` 加 `flushing_principle`（manual/start/finish/available_at_location），把 `supply_type` 降为默认值来源。这样 D365 的四种策略能逐步对齐，不一次性上。
- 混合工艺：同一工单内 recipe 段（连续、产出多品）与装配段（离散、单产出）都只是 op，不需要新对象。

### 2.7 TS-7：正面结论

已核实：`hu_transaction.action_type` 含 `move`；`resource` 有 `resource_kind / resource_role`；`case_type` 有 `source_object_types / stages / allowed_action_codes`；`items` 有批次/序列号开关；`uom_conversion` 存在。结论成立，直接作为依赖证据，不再重复调研。

### 2.8 TS-8：序列号的执行落点

**产品做法**
- D365：序列号是**库存维度**，随每笔库存事务写入（`InventTrans` + `InventDim`），主数据只保留「当前维度值」。
- SAP：序列号挂在单据/WT 上，序列号主数据维护当前状态与历史。

**建议（方案 ②）**
- 新增 `inventory_transaction_serial(transaction_id, serial_id)` 明细（P1 随 A8）；`serial_number` 表保留当前状态（`location_id / hu_id / status`）。
- 移动：散货 → MOVE 对 + 序列号明细；HU → 位置事件 + 序列号 `location_id` 跟随 HU（仍不写数量事务）。
- 创建 WT 时必须带序列号集合（`serial_tracked` 物料），确认时校验集合与预留/WT 一致；不一致走 `task_exception(hu_mismatch / qty_mismatch)`。
- 若产品决定 P1 不做：必须在 A1/A9 的 profile 中显式拒绝 `serial_tracked` 物料作业（给明确错误码），**不允许「静默只记数量」** —— 否则 XD-4 的承诺落空且不可追溯。

### 2.9 TS-9：扫码与离线契约

**产品做法**：EWM RF 框架（RF 屏幕 + 强制校验字段）、D365 仓库移动应用（流程引导 + 逐项扫描）、Manhattan 任务驱动移动端 —— 共同点是**服务端权威**，客户端只做采集与提示。

**建议**
- 契约（放 A9，字段进 A12）：`task_id + client_token + 扫描项{item_id, location_id, hu_id, batch_id, serial_ids[]} + 实数量 + exception{type, reason_code}`。
- 必扫项由 `task_kind_profile` + 物料开关推导（`batch_tracked` / `serial_tracked`），不由前端硬编码。
- 离线：队列只缓存「未提交的确认」，重连后按 `client_token` 重放；**禁止本地先扣减**、禁止无 token 重试。
- 打印/标签、事件推送（WebSocket）登记 P3，不预建。

---

### 2.10 V-2：联产品的批次派生（本轮已确认）

**产品做法**

| 产品 | 规则 | 证据强度 |
|---|---|---|
| D365 | 联产品/副产品必须**分别登记产量**（公式主产品 + 每个联产品/副产品各登记输出）；批次是物料级跟踪维度；**副产品通常不分配跟踪维度，因而不可追溯** | 高（Learn 原文） |
| Oracle Process Mfg | 联副产品按批次固定比例产出；每个批次按 output 行登记 | 高（Oracle 文档） |
| SAP PP-PI | 默认每个产出物料各自分配批次；「同批号」需配置 batch derivation（派生策略），**不是默认** | 中（未检索到公开文档，按产品机制与顾问经验） |

**结论**
1. **批次是产出物料维度，不是任务维度**：一行 output 一个批次，默认各自建批。
2. **同批号是可选能力**：`batches` 唯一键为 `(item_id, org_id, batch_no)`（已核实），同号跨物料合法 → 可只复用 `batch_no`，不必共用批次记录。
3. **副产品默认不跟踪批次**：与 D365 一致（副产品的跟踪维度通常为空）。
4. **等级品不需要新对象**：`batches.grade_code` 已存在，报工时写等级即可。

**建议（通用功能口径）**
- `production_task_output(task_id, output_line_id, item_id, qty_good, qty_rejected, uom_id, batch_id, grade_code)`，`batch_id` 可空。
- 批次策略枚举落 `work_definition`（`production_task` 创建时快照，之后只读）：`own_each`（默认）/ `same_number_as_primary`（同号派生）/ `none`（不跟踪，`by_product` 默认）。
- 比例来自 `output.qty`（每 `base_qty` 产出量）；报工时按比例给出建议值，差异走 `task_exception(qty_mismatch)`，不硬拦。

---

### 2.11 V-1：HU 部分取出（跨产品核对，已结案）

**产品做法**

| 产品 | 机制 | 结论 |
|---|---|---|
| Oracle WMS | LPN 是「装东西的载体」；提供 Split Lot / Merge Lot，打包工作台把 1 个父 LPN 拆成多个 LPN | 部分取出 = 拆 LPN |
| JD Edwards | License Plate Breakdown 开关（默认 `N`）：允许 LPN 按更小单位拆开 | 拆分是**显式能力**，不是隐式 |
| D365 | 发运确认可「把数量拆到新 load」；LP 是可拆容器 | 部分数量进新载具 |
| EWM | HU WT 搬整 HU；部分数量需拆 HU 后再搬 | 同向（此前已核） |

**通则**：**LPN/HU 是移动的最小单位，不存在「搬半个 HU」**。部分取出 = `split`（源 HU 减量、新建子 HU）+ `move`（搬子 HU）。

**本平台可落地性（已核实）**：`hu_transaction.action_type` 已含 `create / pack / unpack / move / consolidate / split / seal / unseal / ship / reverse / reuse / void` —— **无需新增对象**。

**结论（账务层已按任务册 §12.1 修正）**
- **同库位拆并** → 只写 `hu_transaction(split/consolidate)`，无数量分录（余额桶不变）。
- **跨库位移动（含整 HU）** → 必须写数量对（按物料×批次，N 对）+ 1 条 HU `move`；因为 `inventory_balances` 唯一键无 `hu_id`、`hu_transactions` 无 `qty`，只写事件会让余额停在源库位。
- AC-05 恢复规格原文：2 物料 2 批次 = 4 对分录 + 1 条 HU 事件。
- **部分取出** → 先 `split`（无账）+ 再搬子 HU（有账）；「先拆再搬」跨产品一致，这一步无需 EWM 实操。

**为什么之前只盯 EWM**：B′ 的原始依据就是 EWM「HU WT 不预留库存」，AC-05 的冲突也出自 EWM 文档，属于单产品求证。跨产品核对后确认这是行业通则（Oracle/JDE/D365 同向），EWM 只是其中一例，不是特例来源。

---

## 3. 对任务册的最小改动

| 位置 | 改动 |
|---|---|
| §7-2（TS-2） | 由「二选一」改为「采纳 ①：reservation 加 `wave_line_id`；删 `wave_line.reservation_group_key`」 |
| §7-4（TS-4） | 由「category 取 transfer 或扩 CHECK」改为「新增 `category='status'`」 |
| §7-8 / §10 | 补一行「TS 裁决见本研究」，避免任务册与研究结论分叉 |
| A8 | 追加 `inventory_transaction_serial` 与序列号集合校验（P1） |
| D1/D2 | 改为 `production_task_output` 明细 + `flushing_principle` 分阶段（P1 用 `supply_type` 推导） |
| B1 | 定案为 `wave_line_id` 方案；过渡策略 FIFO/FEFO + 退出条件 |

---

## 4. 仍需二次验证（仅 V-3 未定）

| # | 问题 | 为什么需要验证 | 影响 |
|---|---|---|---|
| V-1 | 已结案（§2.11）：LPN/HU 不可分割移动，部分取出 = `split` + `move` | 已定：拆并先行；账务层按任务册 §12.1 修正——跨库位仍写数量对 | A8 / AC-05 |
| V-2 | 已研究（§2.10）：默认按 output 各自建批；同号改为可选策略 | 已定：`batch_id` 可空 + 策略枚举，不阻塞 D1 | D1/D2 |
| V-3 | D365 `Available at location` 倒冲与库位级预留的交互顺序 | 决定 P2 倒冲是否允许「无预留直接扣」及其权限边界 | D2 / B3 |

建议：V-1 已按跨产品通则结案（§2.11），不再需要 EWM 实操；V-2 已按 output 级批次结案（§2.10）；仅 V-3 留到 P2 立项时确认。

---

## 5. 引用来源

- [EWM Documents（Product WT / HU WT 区别）](https://saps4h.com/2021/08/01/ewm-documents/)
- [EWM 110 全文（HU Warehouse Task）](https://archive.org/stream/ewm-110/EWM110_djvu.txt)
- [Storage Type Search Sequence in SAP EWM Explained](https://keyusertraining.com/en/sap-ewm-storage-type-search-sequence/)
- [SAP Process Orders vs. Production Orders（联产品/副产品负数量）](https://userapps.erpcorp.com/sap-controlling-blog/sap-controlling-tip-understanding-process-versus-production-orders)
- [Dynamics 365：Control raw material consumption by using flushing principles](https://learn.microsoft.com/en-in/dynamics365/supply-chain/production-control/flushing-principles)
- [Dynamics 365：Production parameters for manufacturing execution](https://learn.microsoft.com/en-us/dynamics365/supply-chain/production-control/production-parameters-manufacturing-execution)
- [Dynamics 365：Configure serial and batch numbers](https://learn.microsoft.com/en-us/training/modules/get-started-inventory-management-supply-chain/configure-serial-batch)
- [Dynamics 365：Inventory transaction details](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/inventory/inventory-transactions-details)
- [Dynamics 365：How workers use the production floor execution interface（联产品/副产品分别报工）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/production-control/production-floor-execution-use)
- [Dynamics 365：Trace items（副产品通常不可追溯）](https://learn.microsoft.com/nb-no/dynamics365/supply-chain/inventory/trace-items-raw-materials-inventory-production-sales)
- [Oracle Process Manufacturing：Working With Process Manufacturing（联副产品比例）](http://docs.oracle.com/cd/E16582_01/doc.91/e15128/work_w_process_mfg.htm)
- [Manhattan WMS（Wave Planning / Allocation）](https://www.manh.com/solutions/supply-chain-management-software/warehouse-management-system)
