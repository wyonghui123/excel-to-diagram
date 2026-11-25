# Oracle Fusion 制造 × 仓储 × VAS 深化分析（线边仓口径校准）

> 目的：把"线边仓 / 生产存储一体 / VAS"的建议放到 Fusion 的真实机制上校准，确认哪些该学、哪些不该学。
> 证据：Oracle 官方文档（docs.oracle.com，字段级可核）；Fusion WMS Cloud 部分为产品文档与官方数据表。
> 结论对 [线边仓/VAS 覆盖度分析](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-lineside-vas-2026-11-23.md) 的 G1–G10 做增补与修正。

---

## 0. 结论

| 议题 | Fusion 的做法 | 对我们的裁决 |
|---|---|---|
| 线边仓怎么表达 | **不建"线边仓"对象**：靠 `Supply Subinventory + Supply Locator` 指向库位 | ✅ 采纳；线边位就是普通库位，加 `is_line_side` 标记 |
| 工单怎么知道从哪领料 | 用料行上带 supply subinventory/locator，默认链：**工艺路线 → 物料 → 工厂参数** | ✅ 采纳；G3 精确化为"用料行带库位 + 回退链" |
| 什么时候自动扣料 | 六种 supply type：Push / Assembly Pull / Operation Pull / Bulk / Supplier / Phantom | ✅ 采纳；G2 的 `issue_method` 直接对齐这六值 |
| 工序在哪执行 | Fusion 工序不绑库位，只绑"供应位/完工位" | ⚠️ 部分采纳：G1 绑的是**线边位**，不是工位设备 |
| WIP 是不是库位 | **不是**。WIP 是独立实体 + 工序内步骤（Queue/Run/To Move/Reject/Scrap） | ❌ 不引入 WIP 对象；我们走"线边位入账"（口径 A） |
| 完工入到哪 | 工艺路线/工单上的 `Completion Subinventory + Locator` | ✅ 采纳；新增 G11 |
| 联产品/副产品 | 离散制造支持 additional outputs，报到指定完工位 | ✅ 已有 `output_type`，补完工位即可 |
| VAS 是什么 | WMS Cloud 两类：**Work Order Type = Assembly / Dis-Assembly**（组套/拆套）+ 可配置 VAS 服务（贴标/包装/收费） | ✅ 强验证"VAS = work_order"的结论 |
| Kitting 归谁 | **归 WMS**，用 WMS 的 work order 执行，不走制造工单 | ✅ 与 D2 一致：`work_order.order_type=vas` |

一句话：**Fusion 把"位置"放在用料/完工两头，把"工序"留在制造侧**——这正是我们该学的边界。

---

## 1. Fusion 的五个关键机制

### 1.1 供应类型（Supply Type）——决定"谁触发扣料"

| 值 | 触发时点 | 典型场景 |
|---|---|---|
| Push | 人工发料 | 数量不定、需人工确认 |
| Assembly Pull | **完工入库时**倒冲 | 离散制造主料 |
| Operation Pull | **后续 count point 工序完成时**倒冲 | 工序级消耗 |
| Bulk | 只显示需求，不自动扣 | 散装料 |
| Supplier | 供应商直送/外协（OSP） | 委外工序 |
| Phantom | 虚拟件，穿透到下层 | 虚拟 BOM |

默认链（官方）：工艺路线 → 物料定义 → 工厂参数；未配置时回落 **Push**。

### 1.2 供应位（Supply Subinventory / Locator）

- 挂在**用料行**上，不是工序上。
- 默认链同样是：工艺路线 → 物料 → 工厂参数。
- 这正是"线边仓"在 Fusion 里的真实形态：**线边仓 = 一个 subinventory（可再细到 locator），由用料行指向它**。

### 1.3 Count Point（报工点）

- `Operation Pull` 的扣料发生在"**后续 count point 工序完成**"时。
- 我们的 `work_definition_operation` **已有 `count_point` 字段**，语义可直接复用，只是尚未与扣料联动。

### 1.4 完工位（Completion Subinventory / Locator）

- 配在工艺路线或工单上；完工事务把成品移入该位。
- 对应我们的 `RCV_WO`，缺的是"完工目标库位"字段。

### 1.5 工序内步骤（Intraoperation Steps）

`Queue → Run → To Move → Reject → Scrap`，是 WIP 内的数量状态，不是库位。Fusion 用它表达"在制"。

**裁决**：这是 MES 级细度。我们若引入，会把 WMS 拖进车间执行域；建议**不跟进**，只在 `work_order_operation` 保留 `qty_confirmed / qty_scrapped` 两个汇总值。

---

## 2. WIP 是实体，不是库位——这是最重要的差异

| 维度 | Fusion | 我们（建议口径 A） |
|---|---|---|
| WIP 存储 | 独立 WIP 实体，按工单归集 | 线边库位的普通余额 |
| 领料 | 组件从供应位扣，进 WIP | 组件从线边位扣（`ISSUE_TO_WO`） |
| 完工 | WIP → 完工位 | 线边位 → 成品位（`RCV_WO`） |
| 盘点 | WIP 单独盘 | 线边位一起盘 |
| 复杂度 | 高（WIP 成本、工序步骤） | 低（位置即账） |

**为什么我们不走 Fusion 的 WIP 实体**：

1. 平台已有"位置 + 事务"这套强模型，WIP 再建一套等于双账。
2. 线边入账能直接盘点、直接看库龄。
3. 倒冲只是"自动生成 ISSUE_TO_WO"，不需要 WIP 科目也能算成本（`work_order_cost` 已有）。

**代价**：工序内步骤（Queue/Run）无法表达。若将来需要，用 `work_order_operation.qty_*` 汇总字段扩展，不建 WIP 对象。

---

## 3. Fusion WMS Cloud 的 VAS / Kitting——直接验证我们的结论

Oracle WMS Cloud 官方把这两件事分开：

| 能力 | 形态 | 说明 |
|---|---|---|
| **Kitting / De-kitting** | **WMS 的 Work Order**，`Work Order Type = Assembly / Dis-Assembly` | 组套=把子件装成父件；拆套=反向。走波次拣货 + 任务执行 |
| **VAS** | 可配置服务（贴标、打标、包装、客户定制），可带收费 | 可在库存生命周期任意时点执行；可与包装类型联动 |

两点启示：

1. **组套/拆套在 Oracle 里就是 work order**——我们"复用 `work_order` + `order_type=vas`"的判断与厂商一致，不需要新对象。
2. **VAS 与 kitting 是两件事**：VAS 可能完全不改物料（A 类），kitting 一定改（C 类）。这正好对应我们提出的 `inventory_effect ∈ {none, repack, consume_produce}`。

---

## 4. G1–G11 的 Fusion 校准（已采纳）

| # | 我们的字段/改动 | Fusion 依据 | 修正 |
|---|---|---|---|
| G1 | `work_order_operation.location_id` | Fusion 工序不绑位；位在用料/完工行 | **降级为可选**：仅当整道工序固定在一个线边位时使用 |
| G2 | `work_definition_item_requirement.issue_method` | Supply Type 六值 | **取值对齐**：`push / assembly_pull / operation_pull / bulk / supplier / phantom` |
| G3 | `work_order_component.supply_location_id` + `issue_method` | Supply Subinventory/Locator 在用料行 | **必做**；默认链：工艺路线 → 物料 → 工厂参数 |
| G4 | `order_type=vas`；`definition_kind=vas_template` | WMS Cloud Work Order Type | 采纳 |
| G5 | `location_class.is_line_side`；`work_area.area_type=line_side` | 线边=supply subinventory | 采纳 |
| G6 | `replenishment_policy.trigger_type` | 无直接对应（WMS Cloud 用补货任务） | 采纳，min/max 起步 |
| G7 | `work_definition.inventory_effect` | VAS vs Kitting 的差异 | 采纳 |
| G8 | `work_definition_operation.backflush_point` | Operation Pull 在后续 count point 触发 | **可由 `count_point` 推导**，不新增字段 |
| G9 | `work_definition_item_requirement.supply_type` 与 G2 重复 | — | **合并进 G2** |
| G10 | `task_kind` 增 `production_operation/vas_operation` | WMS Cloud 任务执行 | 采纳 |
| **G11** | **`work_order.completion_location_id`（完工位）** | Completion Subinventory/Locator | **新增（P1）** |

---

## 5. 该学 / 不该学

| 学 | 理由 |
|---|---|
| Supply Type 六值 | 一套枚举覆盖推/拉/倒冲/外协/虚拟，避免自造概念 |
| 用料行带供应位 | 线边仓的落点，天然多线边位 |
| 默认链（工艺→物料→工厂） | 减少配置量 |
| Count Point 触发倒冲 | 我们已有字段 |
| 完工位 | 完工入库必须有目标 |
| Kitting 用 work order | 与厂商一致 |

| 不学 | 理由 |
|---|---|
| WIP 独立实体 | 与"位置即账"冲突，双账 |
| Queue/Run/To Move 工序步骤 | MES 域，超出 WMS |
| 供应商寄售的 OSP 全流程 | 已有 supplier_consignment 段，够用 |
| WMS Cloud 的 VAS 收费引擎 | 计费属商务域，P2 再看 |

---

## 6. 采纳后的最终改动清单

| 对象 | 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|---|
| `work_definition_item_requirement` | `issue_method` | enum | push | push/assembly_pull/operation_pull/bulk/supplier/phantom |
| 同上 | `supply_location_id` | int | 空 | 线边位；空则按默认链 |
| `work_order_component` | `issue_method` | enum | 继承 | 工单快照 |
| 同上 | `supply_location_id` | int | 继承 | 线边位快照 |
| `work_order_operation` | `location_id` | int | 空 | 可选；整序固定位 |
| `work_order` | `completion_location_id` | int | 空 | 完工位 |
| `work_definition` | `inventory_effect` | enum | consume_produce | none/repack/consume_produce |
| `work_order.order_type` | 枚举增 `vas` | — | — | 复用生产链路 |
| `location_class` | `is_line_side` | bool | false | 线边位标记 |
| `work_area.area_type` | 枚举增 `line_side` | — | — | 作业区 |
| `replenishment_policy` | `trigger_type` | enum | min_max | min_max/kanban/two_bin |

---

## 7. 开放问题

| # | 问题 | 影响 |
|---|---|---|
| Q1 | 线边位是否允许散货（无 HU） | 与 `requires_hu` 联动 |
| Q2 | 倒冲失败（线边无库存）如何处理 | 建议：阻断报工 + 生成补货任务 |
| Q3 | 多线边位时按工序还是按物料选位 | Fusion 按物料行；建议一致 |
| Q4 | VAS 的收费是否进 `work_order_cost` | 商务域，P2 |

---

## Sources

- [How You Add and Edit Operation Items（Supply Type / Subinventory / Locator）– Oracle](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/faumm/how-you-add-and-edit-operation-items.html)
- [How You Manage Work Order Operation Items – Oracle](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/faumf/how-you-manage-work-order-operation-items.html)
- [Work Orders（supply subinventory 默认链）– Oracle](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faumm/manage-work-orders.html)
- [Item Manufacturing Attributes（WIP supply subinventory/locator）– Oracle](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fapim/item-manufacturing-attributes.html)
- [Complete/Incomplete Operation Steps（intraoperation steps）– Oracle WIP Guide](http://docs.oracle.com/cd/E26401_01/doc.122/e48905/T228107T228116.htm)
- [Completing Assemblies（completion subinventory/locator）– Oracle WIP Guide](http://docs.oracle.com/cd/E26401_01/doc.122/e48905/T228107T228111.htm)
- [Define Additional Outputs in Discrete Manufacturing – Oracle 24C](http://docs.oracle.com/en/cloud/saas/readiness/scm/24c/mfg24c/24C-mfg-wn-f33378.htm)
- [Work Order Type（Assembly / Dis-Assembly）– Oracle WMS Cloud](http://docs.oracle.com/en/cloud/saas/warehouse-management/25c/owmol/work-order-type.html)
- [Oracle Warehouse Management（VAS / Kitting & De-kitting）– 产品数据表](https://www.oracle.com/a/ocom/docs/applications/scm/warehouse-management-cloud-ds.pdf)
- [Oracle WMS Cloud User Guide（Kit Assembly / De-Kitting 流程）](https://docs.oracle.com/cloud/owm20b/owmcs_gs-cloud/OWMSU/toc.htm)
