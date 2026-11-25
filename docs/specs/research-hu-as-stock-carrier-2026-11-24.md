# HU 作为库存载体：能否用"只移 HU"替代库存移动

> 命题：把 HU 当作 location，库存作为 HU 的子节点；移库只改 HU 位置，库存自动跟随。
> 关联：[HU Move 研究与设计](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-move-2026-11-23.md)（方案 A：扇出事务）、[主数据深化](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md)（H5）。
> 证据：Oracle / D365 官方文档〔官〕；SAP EWM 对象模型〔中，原文待核〕。

---

## 0. 结论

**可以简化，而且这是主流 WMS 的做法；但它不是"HU 变成 location 主数据"，而是"HU 成为库存载体，location 变成 HU 的属性"。**

| 判断 | 说明 |
|---|---|
| 命题是否成立 | 成立。SAP/Oracle/D365 的库存都以 LPN/HU 为载体，移动容器即移动库存 |
| 能否只移 HU | 能。前提是**库存账以 HU 为键**，而不是以库位为键 |
| 是否"HU 是 location" | 不是主数据意义上的 location；是"根 HU 持有库位，子 HU 与库存继承" |
| 代价 | 余额键、事务语义、预留、查询、历史数据都要改；不是局部优化 |
| 推荐 | **已采纳 B′（2026-11-24）**：HU 为主载体、`hu_id` 可空、库位继续存储；纯 B（强制虚拟 HU）不采纳，A 仅作无 HU 散货兜底 |

### 0.1 决策记录（已采纳）

| 决策 | 内容 |
|---|---|
| D-HU-1 | `inventory_balances` / `inventory_transactions` 增 `hu_id`（默认 0） |
| D-HU-2 | 有 HU 库存：唯一键按 `hu_id`，`location_id` 是 HU 位置投影；无 HU 散货按库位 |
| D-HU-3 | 移 HU 只写 HU 位置事件；**不写** `MOVE_OUT/MOVE_IN` |
| D-HU-4 | 无 HU 散货仍走 `MOVE_OUT/MOVE_IN` 扇出 |
| D-HU-5 | 不强制虚拟 HU；`hu_id` 一旦有值不得清空 |
| D-HU-6 | HU 仍是事务对象，**不**做成 `location` 主数据行 |

**一句话**：现在的 `MOVE_OUT + MOVE_IN` 扇出，是"位置被塞进数量账"的症状；HU 载体方案把位置还给了容器账，症状自然消失。

---

## 1. 先把命题拆成三种含义

| 说法 | 含义 | 是否可行 |
|---|---|---|
| ① HU 是 `location` 表的一行（`location_type='hu'`） | HU 作为库位树节点 | **不推荐**：主数据被事务数据污染，地址/日历/组织/状态语义冲突 |
| ② HU 是库存的载体，location 是根 HU 的属性 | 两棵树：库位树 + HU 树；库存在 HU 上 | **推荐**（SAP/Oracle 模型） |
| ③ HU 只是 UI 上的操作单位，账仍按库位 | 移 HU 仍要扇出分录 | 可行但不简化，只是换了操作入口 |

用户直觉对应 ②，但表述容易滑向 ①。本文只讨论 ②。

---

## 2. SAP EWM 事实核验：HU 不是 bin，但 quant 挂在两者上

EWM 的对象是三层：

| 对象 | 性质 | 说明 |
|---|---|---|
| Storage Bin | **主数据** | 最细物理位置，唯一 ID，容量/类型/分区 |
| Handling Unit | **事务对象** | 包装单元，可嵌套（HU in HU），有状态与内容 |
| Quant | **库存记录** | 某个物料/批次在某 bin + 某 HU 上的数量 |

关键点：

- Quant 同时引用 **bin 和 HU**；所以"库存挂在哪"有两个坐标。
- **HU-managed storage bin**：一个 bin 只允许一个 HU 占用（定制项）。使用上"一个 HU 占一个位"，于是常被口语化为"HU 即 bin"。
- **对象层面不是**：HU 不是 bin 主数据，不能被当作库位树节点维护容量/分区。
- 移库用 **WT（Warehouse Task）**：源 bin → 目标 bin，HU 随 WT 移动；quant 因引用 HU 而自动跟随。

**结论**：你记的"HU 即 bin"在**使用层面**成立，在**对象层面**不成立。正确的建模是"HU 是库存载体，bin 是 HU 的位置"。

---

## 3. 其他头部产品

| 产品 | 载体 | 位置关系 | 证据 |
|---|---|---|---|
| Oracle WMS | LPN | 库存挂在 LPN + Locator；LPN 可嵌套、可不代表实物 | 〔官〕LPN 是"holds items 的对象"，可 track/transact/nest；LPN Inquiry 显示 current location |
| D365 SCM | License Plate | 库存维度含 Location + LP；一个库位可放多个 LP（LP Position 排序） | 〔官〕Location license plate positioning |
| SAP EWM | HU | Quant 引用 bin + HU；HU-managed bin 一位一 HU | 〔中〕对象模型 |
| Manhattan / Blue Yonder | LPN | LPN 为中心，移动 LPN 即移动库存 | 行业通用 |

**共性**：先进 WMS 都把"容器"作为库存的第一坐标，"库位"是容器的属性。我们目前的模型是反过来的。

### 3.1 采纳度矩阵：谁真正采纳了"HU 载体"？

| 设计要素 | SAP EWM | Oracle WMS | D365 SCM | 结论 |
|---|---|---|---|---|
| 库存以 HU/LPN 为主载体 | 是（Quant 挂 HU） | 是（LPN 持有物品） | **部分**：LP 是库存维度之一 | EWM/Oracle 最彻底 |
| 库位是否仍被存储 | 是（Quant 同时存 bin） | 是（LPN 存 locator） | 是（Location + LP 双维度） | **没有一家"库位纯派生"** |
| 内部移库是否写数量分录 | 否（WT 是位置事件；内部 WT 不产生物料凭证）〔中〕 | 以 LPN 为事务单元〔中〕 | **是**：移动工作按物料行产生库存事务 | EWM 最接近 B |
| 是否要求每笔库存都有 HU | 否（允许无 HU 的 Quant） | 否（允许无 LPN 库存） | 否（LP 可空） | **不需要虚拟 HU** |
| HU 是否可嵌套 | 是 | 是 | 需核实 | EWM/Oracle 支持 |
| 是否把 HU 做成 location 主数据 | 否 | 否 | 否 | **全行业否决①** |

**关键纠正**：头部产品采纳的是"**HU 为主、库位并存、HU 可空**"的双坐标模型，**不是**"HU 唯一键 + 虚拟 HU"。

- EWM 的 Quant 同时有 bin 和 HU；
- Oracle 的库存同时有 LPN 和 locator；
- D365 的库存维度同时有 Location 和 License Plate，另有 LP Position。

所以最贴近头部产品的目标不是纯 B，而是 **B′：HU 为主载体、`hu_id` 可空、库位继续存储**。虚拟 HU 只是"强制全容器化"的一种实现，并非行业必需。


---

## 4. 两种账本架构对比

| 维度 | A. 库位为键（现状） | B. HU 为键（HU 载体） |
|---|---|---|
| 余额键 | `(org, location, item, batch, status, 段)` | `(org, hu_id, item, batch, status, 段)` |
| 库位来源 | 余额自带 | 根 HU 的 `location_id`，子节点继承 |
| 移库 | N 对 MOVE_OUT/MOVE_IN | 1 条 HU 位置事件（`hu_transactions`） |
| 移动成本 | O(内容行数) | O(1)（加锁与校验除外） |
| 松散货 | 天然支持 | 需要"虚拟 HU"或允许 `hu_id=null` |
| 按库位查询 | 直接 | 需 join HU 树（或保留库位投影） |
| 历史位置 | 事务行带 location | `hu_transactions` 的 from/to |
| 数量历史 | 事务账 | 事务账（更纯：只记数量变化） |
| 迁移成本 | 无 | 高：余额键、事务、预留、报表 |
| 与头部产品 | 偏离 | 一致 |

---

## 5. 关键洞察：MOVE 对是"位置进了数量账"的症状

现在的设计把 `location_id` 放进 `inventory_transaction`，于是"数量没变、只是换位"也必须写成"出 + 入"两笔数量分录。这在会计上很别扭：

- 数量账本应只记"数量变化"；
- 位置变化应记在"容器/位置账"；
- 两件事混在一张表，才需要 MOVE 对和扇出。

B 方案把两张账分开：

| 账本 | 记什么 | 谁写 |
|---|---|---|
| 数量账（`inventory_transactions`） | 收货、发运、领用、完工、调整 | 单据动作 |
| 位置账（`hu_transactions`） | HU 在库位间移动、装箱/拆箱、状态 | 任务/容器动作 |

这是比"扇出"更彻底的单一事实：**数量归数量账，位置归容器账**。

---

## 6. 三个可选方案

### 方案 A：库位为键 + 扇出（现有设计）

- 移 HU 时按内容生成 N 对 MOVE 分录；
- 优点：不改余额键，松散货天然支持，报表直接；
- 缺点：移动成本高、易漂移、数量账里混入位置事件。

### 方案 B：HU 为键 + 虚拟 HU（目标架构）

- 所有库存必须有 HU；散货用"虚拟 HU"（系统创建，可复用/可合并）；
- 根 HU 有 `location_id`；子 HU 继承；库存在 HU 上；
- 移库只写 `hu_transactions`；发运/收货才写数量账；
- 优点：移库 O(1)、与 SAP/Oracle 一致、数量账更纯；
- 缺点：余额键迁移、预留与查询改造、虚拟 HU 生命周期。

### 方案 C：双轨（过渡态）

- `hu_id` 可空：有 HU 的按 B，无 HU 的按 A；
- 优点：可分阶段迁移，不阻塞业务；
- 缺点：两套移动语义并存，必须有**强制截止时间**，否则永久双轨。

**明确否决**：把 HU 做成 `location` 表的一行。HU 是事务对象，有状态机、内容、包装属性；塞进 location 会同时污染主数据与位置树。

---

## 7. 若选 B：目标模型

```
库位树：site → warehouse → zone → bin
容器树：pallet HU → carton HU → 叶 HU
库存：  (hu_id, item, batch, status, 段, qty)

根 HU.location_id → bin
子 HU.location_id → 继承根（或只存根，读时继承）
```

规则：

| 编号 | 规则 |
|---|---|
| B-1 | 库存必须挂 HU；散货用虚拟 HU，虚拟 HU 也有 `hu_id` |
| B-2 | 只有根 HU 持有物理库位；子 HU 的位置读时继承，避免冗余漂移 |
| B-3 | 移根 HU = 移动其下所有库存；不产生数量分录 |
| B-4 | 数量账只记"跨库存边界"的事件（收/发/领/完工/调整） |
| B-5 | 位置账只记 HU 位置/层级/状态变化 |
| B-6 | 装箱/拆箱只改 HU 树，不改库位 |
| B-7 | 预留按 HU + item 分配；按库位查询经 HU 树 |
| B-8 | 跨组织不让 HU 直接移；需换箱或调拨 |

---

## 8. 迁移路径（若选 B）

1. **加列**：`inventory_balance.hu_id`、`inventory_transaction.hu_id`（可空）。
2. **虚拟 HU**：为存量散货按 `(location, item, batch, status)` 或"每库位一个虚拟 HU"生成。
3. **回填**：余额与历史事务挂到 HU；库位仍保留为投影。
4. **切换移库**：新移库只写 `hu_transactions`，停止 MOVE 分录。
5. **查询改造**：按库位查询改为 `balance ⋈ hu`；必要时保留 `balance.location_id` 作为可重建投影。
6. **收口**：确认无 `hu_id=null` 的新库存后，把 `hu_id` 设为必填，删除双轨。

**风险**：

- 预留/分配目前按库位，需改为按 HU；
- 序列号与批次要保证"一序列号只在一个 HU"；
- 跨组织、寄售、客供料的所有权与 HU 绑定；
- 历史事务的 location 与 HU 回溯；
- 报表与锁/容量校验全部要经 HU 树。

---

## 9. 对现有文档的影响

| 文档/决定 | 影响 |
|---|---|
| H5（余额不存 `hu_id`） | 若选 B，必须修订；H5 是 A 方案的前提 |
| 作业层规格的 `MOVE_OUT/MOVE_IN` | B 方案下不再是移库必需；仅保留给"无 HU 的松散货"或彻底取消 |
| HU Move 文档的扇出规则 | 降级为 A 方案；B 方案下移库只写 `hu_transactions` |
| `task_kind_profile.transaction_profile='move_pair'` | B 方案改为 `hu_location_event` |
| 盘点/预留/锁 | 维度从库位改为 HU（或 HU + 库位） |

---

## 10. 推荐与决策点

**推荐**：

1. **不要**把 HU 做成 `location` 主数据行。
2. 若 WMS 尚未上线、且业务以托盘/箱为主：**目标选 B**，现在切换成本最低。
3. 若松散货占比高、或已有大量库存账：**先按 A 上线**，把 B 作为 P2 架构演进，用方案 C 过渡并设截止时间。
4. 无论选哪个，都先做一次**余额键迁移 spike**：选一个仓、一批多物料 HU，测移库耗时、按库位查询耗时、预留改造量。

**需要拍板**：

- 是否接受"所有库存必须有 HU"（含虚拟 HU）？
- 是否接受按库位查询改为 join HU 树（或维护投影）？
- 是否愿意在 WMS 上线前改余额键？

---

## 11. 验收（若选 B）

| 编号 | 断言 |
|---|---|
| B-01 | 移一个 20 行内容的托盘，只产生 1 条 HU 位置事件，0 条数量分录 |
| B-02 | 移库前后，按 HU 汇总的数量完全不变 |
| B-03 | 按库位查询的结果与 HU 树推导一致 |
| B-04 | 散货虚拟 HU 可正常收/发/移 |
| B-05 | 拆箱后子 HU 继承位置，无需补数量分录 |
| B-06 | 发运只写数量账，HU 状态与位置同步 |
| B-07 | 历史事务可按 HU 回溯位置 |

---

## 12. 开放问题

1. 虚拟 HU 是"每库位一个"还是"每收货行一个"；前者省 HU，后者追溯细。
2. 子 HU 是否落 `location_id`：落则冗余需校验，不落则查询需递归。
3. 预留是否必须精确到 HU，还是仍可按 item + 库位（再由分配选 HU）。
4. 跨组织调拨时 HU 是随货走还是换箱；若随货走，`org_id` 不可变的前提要改。
5. 若保留 `balance.location_id` 投影，重建频率与漂移告警阈值。
