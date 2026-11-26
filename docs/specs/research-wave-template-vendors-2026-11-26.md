# 波次模板（wave_template）头部产品研究：Fusion / SAP EWM / Manhattan

> 目的：为 `spec-wms-wave-template-2026-11-26.md` 的对象字段与三段式口径做厂商对齐，识别需修正/补充的点。
> 范围：Oracle Fusion Cloud WMS（26C）、SAP EWM（S/4HANA）、Manhattan WMOS。
> 状态：研究结论（仅文档），不改代码不改表。

---

## 1. Oracle Fusion WMS：波次模板是「四段」

官方 26C 文档明确 Wave Template 由 **4 个配置件**组成：

1. **Wave Search Template**（选单过滤）
2. **Allocation Mode**（分配 UOM 序列 + 区域/配送参数）
3. **Task Creation Template**（任务类型序列 + 拆分阈值）
4. **Allocation Method**（排序算法）

### 1.1 Wave Search Template

按字段过滤待分配订单：`route`、`SKU`、`order number`、`order type` 等（示例：route=ROUTE1 且 SKU=ITEM1；或订单号集合）。

### 1.2 Allocation Mode（注意：≠ 排序）

Fusion 的「Allocation Mode」是**分配 UOM 序列**（LPN → Pack → Case → Unit 的先后），附带参数：

| 参数 | 含义 |
|---|---|
| Sequence Nbr | 查找顺序 |
| Location Type | Reserve / Active（从哪类库位分配） |
| Restrict Area / Restrict Alloc Zone | 限定分配区域 |
| Cartonize UOM | 按 UOM 自动建箱 |
| Alloc Distribution Mode | No Distribution / Distribution Residuals OK / Distribution No Residuals / Consolidate and Distribute |
| Ignore Attribute A–O | 忽略订单头库存属性 |

### 1.3 Task Creation Template

决定「用哪些 Task Type」+ 拆分粒度：

| 字段 | 含义 |
|---|---|
| Sequence Nbr + Task Type | 任务类型序列（须与 Allocation Mode 的 UOM 匹配） |
| Break By Quantity / Weight / Volume | 按数量/重量/体积拆分任务（累计到阈值即断，开新任务） |
| Priority | 任务类型优先级（可覆盖序列号） |
| Create Held | 任务创建即挂起，超管 release 后才可见 |
| Destination Zone / Dynamic Destination Zone | 拣完后的目标区（动态多区依次评估） |

**Task Type 是策略键**：每个 Task Type 关联 RF 模块与派工资格（`DISTRIBUTE-LPN / FULL-CONTAINER / LPNMOVE / REPLEN-LPN / CC-LOCATION ...`），分配 UOM 必须匹配任务类型。

### 1.4 Allocation Method（排序，这才对应我们的 `policy`）

| 方法 | 排序键 |
|---|---|
| FIFO | 入库 create timestamp 升序 |
| LIFO | 入库 create timestamp 降序 |
| FEFO | Priority Date（到期日）升序 |
| LEFO | Priority Date 降序 |
| Quantity Descending / Ascending | 数量大/小优先 |
| Location Descending | 库位序 |

---

## 2. SAP EWM：模板承载「选单 + 容量 + 释放条件」

### 2.1 Wave Template 字段

| 字段 | 含义 |
|---|---|
| Wave Template ID / Description | 标识 |
| Warehouse No | 仓库号（**模板含仓库维度**） |
| Wave Type | Manual / Automatic |
| Planning Horizon | 向前搜索订单的时间窗（小时） |
| Max. Number of Deliveries per Wave | 单波次最大交货单数 |
| Max. Number of Warehouse Orders per Wave | 单波次 WO 容量 |

### 2.2 过滤条件（选单）

Shipping Point / Goods Issue Date / Delivery Priority / Route-Carrier / Storage Type。

### 2.3 释放条件（Wave Release Criteria）

- **Manual**：计划员手工释放（`/SCWM/WAVE`）。
- **Time-based**：定时自动释放（每日 06:00/10:00/14:00）。
- **Rule-based**：库存全齐 / 交货单数超阈值 / 距发运 X 小时。

### 2.4 Warehouse Order Creation Rules（切任务）

- Grouping Criteria：同拣选区 / 同产品组 / 同拣货车。
- Max. Number of Warehouse Tasks per WO：单 WO 最大任务数（控制单趟负载）。
- Warehouse Order Type：picking / replenishment / transfer。
- Activity Area：物理拣选区。

**关键约束**：wave `released` 后不可再加交货单（须新建波次）；缺库存则任务转 backorder 组。

---

## 3. Manhattan WMOS：模板 = 三件事

官方表述（学术论文 + 官网）：**wave template 是一组预定义可配置参数，管三件事**——wave 如何处理、从哪分配库存、订单如何拣货。

- 拣货方式：batch / individual / wave-like / **wave-less**。
- 分配：AI 管理的分配（Maximize Allocation）优化拣货密度。
- Slotting：储位优化独立于波次。

---

## 4. 三厂商对照与对我们 spec 的修正

| 维度 | Fusion | SAP EWM | Manhattan | 我们 spec 现状 | 修正 |
|---|---|---|---|---|---|
| 选单过滤 | Wave Search Template（route/SKU/order/order type） | 过滤条件 + Planning Horizon + 容量上限 | 用户自定义 criteria | `selection_rule_json`（仅笼统） | **补** `planning_horizon_hours` + `max_lines/max_deliveries` + 过滤维度（route/carrier/priority/item） |
| 分配 UOM | Allocation Mode（UOM 序列 + 区域） | 存储类型搜索序列 | — | B1 固定 `base_uom` | **澄清**：UOM 序列属 P2 可选项，当前 base_uom 即单值序列 |
| 排序算法 | **Allocation Method**（FIFO/LIFO/FEFO/**LEFO**/数量/库位） | 存储类型/产品级策略 | FIFO/FEFO + 渠道差异 | `allocation_mode` = fefo/fifo/lifo | **命名澄清**：`allocation_mode` 实为排序（对应 Fusion Allocation Method，B1 `policy`）；**补 P3 候选枚举** LEFO/数量/库位 |
| 切任务 | Task Creation Template（Break By qty/weight/volume + Destination Zone + Held） | WO Creation Rules（分组 + 单 WO 任务上限） | — | `task_split_rule_json`（pick_mode + max_lines/max_qty） | **补** `max_weight/max_volume`（Break By）+ `destination_zone` + `create_held` |
| 释放 | Executing Waves | Manual / Time / Rule-based | — | `wave.release`（无条件） | **补**：模板可承载 `release_mode`（P3 可选，时间/规则释放） |
| 仓库维度 | （company 视图） | **Warehouse No** | — | 决定不放 `warehouse_id`（org 维度） | **保留** org 维度，但记录 SAP 有仓库维度，P3 多仓再议 |

---

## 5. 结论（落地到 spec 的三处修正）

1. **命名**：把「三段式」表述校正为 Fusion「四段」（Search / Allocation Mode=UOM / Task Creation / Allocation Method=排序）；我们 spec 的 `allocation_mode` 对应的是排序（Allocation Method / B1 `policy`），不是 Fusion 的 Allocation Mode（UOM 序列）。
2. **`task_split_rule_json` 细化**：`pick_mode` + `max_lines/max_qty` + **`max_weight/max_volume`**（Break By）+ `destination_zone`（可选）+ `create_held`（可选）。
3. **`selection_rule_json` 细化**：加 `planning_horizon_hours`、`max_lines`、过滤维度（route/carrier/delivery_priority/item）。

**不做**（P2 范围收敛）：LEFO/数量/库位排序枚举、UOM 多级序列、自动/规则释放、仓库维度——均记入 P3 候选，不在 P2 落地。

---

## 来源

- Oracle Fusion WMS 26C「Creating Wave Templates」— https://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/optional-step-additional-configuration-parameters.html
- Oracle WMS 20D「Creating Wave Templates（Allocation Method）」— https://docs.oracle.com/en/cloud/saas/warehouse-management/20d/owmol/user/topics/creating_wave_templates.html
- Oracle WMS 21B「Creating Wave Templates（LEFO）」— https://docs.oracle.com/en/cloud/saas/warehouse-management/21b/owmol/onlinehelp/topics/creating_wave_templates.html
- MDP Group「SAP EWM Wave Management: Wave Creation and Picking Optimization」— https://mdpgroup.com/en/blog/sap-ewm-wave-management-wave-creation-and-picking-optimization/
- Manhattan WMOS 论文（University of Malta）「Increasing Resilience of Warehouse ... Use of the Manhattan WMOS」— https://www.um.edu.mt/library/oar/bitstream/123456789/109556/1/ERSJ26%281%29A5.pdf
