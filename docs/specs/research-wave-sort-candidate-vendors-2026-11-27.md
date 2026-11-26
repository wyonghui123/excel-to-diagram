# 波次排序与候选集（批次确定）头部产品研究：SAP EWM / Oracle Fusion

> 目的：为 `spec-wms-wave-template-2026-11-26.md` §12.3/§12.5/§12.7 与新增 §13（排序统一与候选集收敛）做厂商对齐，回答两个核心决策：
> 1. 排序「物料级覆盖 > 波次级默认」是否主流做法、怎么表达。
> 2. 可用库存候选集的过滤口径（质量状态 / 批次生命周期 / 库存段）是否可统一。
> 范围：SAP EWM（S/4HANA）、Oracle Fusion Cloud WMS（+ 参考既有 `research-wave-template-vendors-2026-11-26.md`）。
> 状态：研究结论（仅文档），不改代码不改表。

---

## 1. 结论摘要（TL;DR）

1. **排序分层是主流，且是「同一套策略代码、不同作用域」**：SAP EWM 的 Picking Strategy 是**两层控制**——Storage Type 级默认 + Warehouse Product 级覆盖，产品级**优先于**存储类型默认。这印证我们 §12.3「物料级覆盖 > 波次级默认」的方向，但暴露一个关键差异：SAP 两层是**同一套策略枚举**（FIFO/LIFO/FEFO/…），我们是**两套排序表达**（波次硬编码 fefo/fifo/lifo vs 物料级 DSL sort）——这正是 §12.7「排序不强行统一」的根源。

2. **排序键天然分两层（时间语义不同）**：FIFO/LIFO 按**收货日期（GR date）**排序（落在库存余额层 = 我们的 `inventory_balances.first_received_date`）；FEFO 按**批次到期日（SLED/BBD）**排序（落在批次主数据层 = 我们的 `batches.expiry_date`）。二者**不同粒度、不同物理列**，不能合并进「只描述批次属性」的 DSL——**支持 §12.7「fifo/lifo 保留波次硬编码、不强行统一」的裁定**。

3. **候选集过滤是「状态开关」单一口径**：Oracle Fusion Material Status 明确**同一状态同时决定「可预留 / 可计入 ATP / 可拣/可发运」**，状态可设在 Subinventory/Locator/Lot/Serial/On-hand 各层。这印证我们 `stock_status_policy` 的「跨层共享开关」设计，也支持 §13 把 `wave._candidate_balances` 的硬编码 `'unrestricted'` 收敛到策略常量。

---

## 2. SAP EWM：Picking Strategy 是「两层控制 + 排序键分层」

### 2.1 两层控制（产品级覆盖优先于存储类型默认）

官方口径：Picking Strategy 是「two-layer control mechanism」——Storage Type 级定义默认策略，Warehouse Product Master（`/SCWM/MAT1`）提供**产品级覆盖（override）**，**优先于 Storage Type 默认**。

| 组织层级 | 配置点 | 字段 | 是否独立覆盖 |
|---|---|---|---|
| Warehouse Number | SPRO（仓定义） | — | 无策略，仅作用域 |
| Storage Type | `/SCWM/TPGTYP`（SPRO） | Picking Strategy Code、Sort Sequence、Rounding Profile | **主定义点**（每存储类型一个策略） |
| Storage Section | 继承 Storage Type | — | 无独立策略 |
| Warehouse Product | `/SCWM/MATMAS`（`/SCWM/MAT1`） | Picking Strategy Override、Min. Remaining Shelf Life | **产品级覆盖，优先于 Storage Type** |
| Batch | Batch Master / Classification | SLED / BBD、批次特性 | 供 FEFO/Shelf Life 取排序值 |

**对我们的映射**：

| SAP EWM | 本项目 |
|---|---|
| Storage Type 级默认策略 | `wave.allocation_mode`（波次级默认 fefo/fifo/lifo） |
| Warehouse Product 级覆盖 | `batch_selection_policy.rule_json.sort`（物料级覆盖） |
| Sort Sequence（tie-breaker） | `location_id, batch_id` + `prefer_full_hu` / `clear_location` 修饰符 |

**关键差异（决定 §13 边界）**：SAP 两层是**同一套策略代码**（A=FIFO / B=LIFO / C=FEFO / D=Fixed Bin / E=Large Qty First / F=Shelf Life），只是作用域不同，因此「覆盖」是**换一个同域枚举值**；而我们 `wave.allocation_mode`（fefo/fifo/lifo）与 `batch_selection_policy.rule_json.sort`（DSL）是**两套不同表达**——所以「物料级覆盖波次级」在我们这里无法像 SAP 那样直接换枚举值，必须先统一排序键的表达（这正是 §12.7 说「不强行统一」的原因）。

### 2.2 排序键分层（时间语义不同）

| 策略 | 排序键 | 物理层 | 我们对应列 |
|---|---|---|---|
| FIFO | 收货日期（GR date，WDATU）升序 | quant（库存余额） | `inventory_balances.first_received_date` |
| LIFO | 收货日期降序 | quant | 同上 |
| FEFO | 到期日（SLED/BBD）升序 | batch（批次主数据） | `batches.expiry_date` |
| Shelf Life（Remaining Life） | 剩余保质期满足客户最低要求 | batch + 产品主数据 | `min_remaining_shelf_life_days` |
| Large Quantity First | 可用数量最大优先 | quant | `prefer_full_hu`（数量降序） |

**裁定支撑**：FIFO/LIFO 的排序键在 **quant（余额）层**，FEFO 在 **batch（批次）层**。我们的 `batch_selection_policy.FIELD_KINDS` 白名单只允许 `batches` 物理列（不含 `first_received_date`），故 **fifo/lifo 无法用物料级 DSL 表达**，只能保留波次硬编码——§12.7「不强行统一」得到厂商印证。

**附加发现**：SAP EWM 的 FIFO 若 SLED 未维护，FEFO 会**降级为 FIFO**（「FEFO sort degrades to FIFO」）。这提示我们：`min_remaining_shelf_life_days`（P3）生效前，`expiry_date` 为 NULL 时 FEFO 应回退按 `first_received_date` 排（现有 `_order_clause` 的 `expiry_null` 兜底已覆盖）。

---

## 3. Oracle Fusion：Material Status 是「跨层状态开关」

### 3.1 状态控制（印证 stock_status_policy）

Oracle Material Status Control 明确：**同一状态同时决定**——

| 属性 | 语义 |
|---|---|
| Allow Reservations | 是否可被预留 |
| Include in ATP | 是否计入可承诺量 |
| Nettable | 是否计入生产计划净算 |
| （可拣 / 可发运） | 是否可对客户拣货/发运、是否可生产发料 |

状态可设置在 **Subinventory / Locator / Lot / Serial / On-hand** 各层；事务时系统检查**所有层**的状态，任一层不允许即失败。

**对我们 §12.7 / §13 的支撑**：这印证 `stock_status_policy` 的「状态是跨层共享开关，不给每层各写一套过滤」——`RESERVABLE / ATP_ELIGIBLE / PICKABLE` 三集合的单一入口设计是对的。§13 把 `wave._candidate_balances` 的 `b.stock_status='unrestricted'` 字面量收敛到 `stock_status_policy.in_clause`，是对齐 Fusion 的正确方向。

### 3.2 不可分配库存（对应我们的候选集谓词）

Fusion 明确「Unavailable/Unallocatable inventory」包括：已分配给出库单、处于不可分配状态、未上架、VAS 处理中、Drop Zone、带锁码库位等。这与我们「`qty_on_hand - qty_reserved > 0` + 状态可拣 + 段 owned」的可用性谓词同构，且 Fusion 把「已分配（qty_reserved）」与「状态不可分配」并列——印证我们把「余额投影扣减预留」作为候选集可用量的口径正确（§12.7 / D1-D6 §8.5）。

---

## 4. 三厂商对照与回写 §13 的结论

| 维度 | SAP EWM | Oracle Fusion | 我们 §13 现状 | 回写/裁定 |
|---|---|---|---|---|
| 排序分层 | Storage Type 默认 + Product 覆盖（**同域枚举**） | 波次模板 Allocation Method（FIFO/LIFO/FEFO/LEFO/数量/库位） | `allocation_mode`（波次级）+ `rule_json.sort`（物料级，**不同表达**） | **保留两层**，但承认表达不统一 → 排序「不强行统一」，仅落地 fefo 有限覆盖 |
| FIFO 排序键 | GR date（quant 层） | 入库 create timestamp（quant 层） | `first_received_date`（balances 层） | **fifo/lifo 保留波次硬编码**（DSL 白名单无此列） |
| FEFO 排序键 | SLED/BBD（batch 层） | Priority Date（batch 层） | `expiry_date`（batches 层） | **fefo 可映射 DSL**（物料级覆盖可生效） |
| 状态开关 | — | Material Status（可预留/ATP/拣发运单一口径） | `stock_status_policy` | **候选集过滤统一到策略常量**（§13 落地） |
| 保质期窗口 | Shelf Life 策略（Remaining Life） | 波次模板 Expiry Date Range | `min_remaining_shelf_life_days`（P3） | P3 启用，NULL 到期回退 FIFO |
| 数量优先 | Large Quantity First | Quantity Desc/Asc | `prefer_full_hu` | 已对齐 |

---

## 5. 结论（回写 spec §13 的三处确认）

1. **候选集过滤统一是正确且必做**（§13.2）：Fusion 状态开关 + 不可分配库存口径，均印证 `stock_status_policy` 单一入口 + 余额投影扣预留。`wave._candidate_balances` 收敛到 `pickable_balance_predicate` 方向正确。

2. **排序不强行统一是对的**（§13.3）：SAP/Fusion 均证明 FIFO/LIFO 排序键在 **quant/余额层**，FEFO 在 **batch 层**，两套排序键不同粒度、不同物理列。我们物料级 DSL 白名单只认 batches 列，故「fefo 可覆盖、fifo/lifo 保留波次硬编码」是符合厂商语义的有限落地，而非偷懒。

3. **物料级覆盖的长期形态**：若要完整实现「物料级覆盖波次级」（含 fifo/lifo），需把物料级策略排序 DSL 从「只描述批次属性」扩展为「可描述余额层排序键（first_received_date）」，但这会污染「批次策略只描述批次」的语义。**建议 P3 再议**，P2 维持 §13 的「fefo 有限覆盖」边界。

---

## 来源

- SAP EWM Picking Strategy（SAP Consulting Knowledge，gugulii.com）— https://sap.gugulii.com/docs/s4-ewm/ewm-a03-04/
- SAP EWM Stock Removal Strategy（RSP InfoTech）— https://www.rspinfotech.com/resources-1/extended-warehouse-management/outbound-process/stock-removal-strategy
- SAP EWM Putaway & Stock Removal Strategies（PDFCOFFEE）— https://pdfcoffee.com/put-away-and-stock-removal-strategies-pdf-free.html
- Oracle Warehouse Management User's Guide（Material Status Control）— https://docs.oracle.com/cd/E18727-01/doc.121/e13433/T211976T321834.htm
- Oracle Inventory User's Guide（Material Status Transactions）— https://docs.oracle.com/cd/E26401_01/doc.122/e48820/T291651T439508.htm
- Oracle Fusion WMS 20C Inventory Management（Unavailable/Unallocatable Inventory）— https://docs.oracle.com/en/cloud/saas/warehouse-management/20c/owmsu/inventory-management.html
- 既有研究 `research-wave-template-vendors-2026-11-26.md`（Fusion 四段 / Allocation Method 排序键）
