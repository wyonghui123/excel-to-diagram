# HU 移库（HU Move）研究与设计

> 范围：容器（HU/LPN）在库位之间的移动，以及它与库存数量账、任务、发运/装箱动作的边界。
> 关联：[作业层实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md)（MOVE_OUT/MOVE_IN）、[主数据深化](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md)（I1 不变量）。
> 结论以仓库现有 schema 与代码为准；未核实的字段不写。
> **已采纳 B′（2026-11-24）**：有 HU 的移库走 **HU 位置事件**（不写数量分录）；无 HU 的散货才走本文的 `MOVE_OUT/MOVE_IN` 扇出。架构见 [HU 作为库存载体](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-as-stock-carrier-2026-11-24.md)。

---

## 0. 结论

**HU 移库现在是"只改容器位置、不动库存账"的半截动作，必须改成"容器 + 内容数量"的原子移动。**

| 判定 | 说明 |
|---|---|
| 现状 | `handling_unit_service.move()` 更新 `handling_units.location_id` 并写 `hu_transactions`，**不写 `inventory_transactions`、不改余额** |
| 后果 | 箱子挪到新位后，`inventory_balances.location_id` 仍在旧位；按库位查库存会查错 |
| 根因 | `inventory_balances` 不存 `hu_id`（H5 既定），HU 位置与数量位置是两个事实，缺绑定 |
| 修复 | 移库时按 HU 内容**扇出 N 对 MOVE_OUT/MOVE_IN**，与 HU 位置更新同事务 |
| 不改 | 不给余额加 `hu_id`；不建 HU 数量账；`hu_transactions` 只做事件留痕 |

---

## 1. 现状：代码事实

`handling_unit_service.move()`（[handling_unit_service.py](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L798-L825)）：

1. 校验 HU 状态不是 `shipped` / `void`；
2. 校验目标库位存在、且与 HU 同组织；
3. 取 `_descendant_ids(hu.id)`（含自身与所有子容器）；
4. 逐个 `UPDATE handling_units SET location_id = ?`；
5. 每个容器写一条 `hu_transactions(txn_type='move', from_location_id, to_location_id)`；
6. **结束。没有 `inventory_transactions`，没有余额改动。**

`hu_transactions` 已有 `move` 事件类型，字段含 `hu_id / from_location_id / to_location_id / doc_type / doc_id / line_id`（[hu_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/hu_transaction.yaml)）。

`inventory_balance` 的维度是 `(org, location, item, batch, stock_status, 段…)`，**没有 `hu_id`**；`handling_unit_item` 才是"箱里有什么"。

---

## 2. 问题：两个位置事实没有绑定

```
handling_units.location_id      = 箱子在哪（容器事实）
inventory_balances.location_id  = 数量在哪（数量事实）
```

移动只改前者 → 两者分裂。典型症状：

- 按库位查可用量，箱子已在新位，库存仍算在旧位；
- 拣货任务按旧位找不到货；
- 循环盘点按库位生成任务，扫不到箱；
- 预留/锁按旧位生效，实际货已不在。

**这不是"少写一张表"，而是违反单一事实：数量位置只能由事务改变。**

---

## 3. 三种模型对比

| 模型 | 做法 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| A. 扇出事务 | 每个内容行生成一对 MOVE_OUT/MOVE_IN | 与现有余额维度一致；无需改余额键 | 一个箱子多行时事务多 | **采用** |
| B. 余额加 `hu_id` | 余额按 HU 记账，移箱只改 HU | 移箱成本低 | 破坏 H5；多物料箱余额爆炸；与现有报表不兼容 | 否决 |
| C. 独立移库单 | 建 HU 移库单据，再生成库存事务 | 可审批、可追溯 | 与 task 重复；多一层单据 | 否决（任务已是执行单） |

**为什么选 A**：头部产品（SAP/Oracle/D365）把库存挂在 HU 上，所以移 HU 就是移库存；我们的余额不挂 HU，就必须在移动时把 HU 内容"翻译"成数量分录。这是既定 H5 的必然代价。

---

## 4. 目标语义：HU Move 的 12 条规则

| 编号 | 规则 |
|---|---|
| H-M1 | HU 位置与数量位置必须同事务更新；任一失败全部回滚 |
| H-M2 | 扇出粒度 = `(org, item, batch, stock_status, 库存段)`；同一组合可合并为一对分录 |
| H-M3 | 分录 `source_doc_type='warehouse_task'`、`source_doc_id=task_id`；`source_line_id=handling_unit_item.id` |
| H-M4 | 幂等键 `wms_task:{task_id}:confirm` + `:out/:in`；独立移库用 `hu_txn:{hu_transaction_id}` |
| H-M5 | 空箱移动只写 `hu_transactions`，不产生数量分录 |
| H-M6 | 多状态/多批次箱 → N 对分录；`hu_transactions` 仍只记一条（容器级事件） |
| H-M7 | 只允许移动**根容器**；子容器位置由根推导并强制等于根 |
| H-M8 | 跨组织禁止；HU 的 `org_id` 不可变，跨组织只能拆箱/换箱 |
| H-M9 | 目标库位必须 active、可用、未锁、满足 `location_class` 容量与混放规则 |
| H-M10 | `shipped` / `void` 不可移动；`in_transit` 只能经收货动作落位，不能手工移库 |
| H-M11 | 部分移动必须先拆分（生成子 HU）再移子 HU；禁止从密封箱直接移出数量 |
| H-M12 | 装箱/拆箱不是移库：只改 `parent_hu_id/root_hu_id` 与内容，不改库位 |

---

## 5. 执行流程

```
任务确认 / 独立移库
   ↓
① 锁：根 HU → 子 HU → 目标库位 → 相关余额行（固定顺序，防死锁）
   ↓
② 校验：状态 / 组织 / 目标库位 / 锁码 / 容量 / 混放
   ↓
③ 展开内容：material 行 → 聚合为 move lines（item,batch,status,segment,qty）
   ↓
④ 过账：每行 MOVE_OUT + MOVE_IN（共享 transfer_group_id）
   ↓
⑤ 落容器：UPDATE 根与子 HU.location_id
   ↓
⑥ 留痕：INSERT hu_transactions(move, transfer_group_id)
   ↓
⑦ 提交；任一步失败 → 全部回滚
```

**事务边界**：④ 与 ⑤ 必须同一数据库事务；不能先提交库存再改箱，也不能先改箱再补账。

**锁顺序**：所有移库入口统一按"HU id 升序 → 库位 id 升序"，避免两个任务互搬造成死锁。

---

## 6. 与其他动作的边界

| 动作 | 改什么 | 是否动库存账 |
|---|---|---|
| `move` | 根 HU + 子 HU 的 `location_id` | **是**（扇出 MOVE 对） |
| `pack` | 内容行 + `parent_hu_id` | 否（同一库位内） |
| `unpack` | 删内容行 + `parent_hu_id` | 否 |
| `consolidate` | 内容行迁移到目标箱 | 否（同库位） |
| `split` | 新建子箱 + 内容行拆分 | 否（同库位） |
| `seal` / `unseal` | `status` | 否 |
| `ship` | `status=in_transit/shipped` + `shipped_at` | 是（`ISSUE_TO_SHIP`，由发运动作负责） |
| `receive` | `status=sealed` + `location_id` | 是（`RCV_*`，由收货动作负责） |

**关键区分**：`move` 是"同一组织内的位置变化"；`ship/receive` 是"跨库存边界"。两者不能互相替代，否则会出现"用移库出库"的账。

---

## 7. 头部产品对照

| 产品 | 移动单元 | 库存挂在哪 | 对我们的含义 |
|---|---|---|---|
| SAP EWM | WT 移动 HU | Quant 挂 HU/库位 | 移 HU 即移库存；我们需扇出 |
| Oracle WMS | Task 移动 LPN | 库存挂 LPN + Locator | 同上 |
| D365 SCM | Work line 移动 License Plate | 库存事务按物料行过账 | 与我们最接近：移动时按物料扇出 |

D365 的做法直接证明模型 A 可行：**容器移动 + 按物料行过账**，不是"容器账单独一套"。

---

## 8. 最小 schema 变更

| 变更 | 必要性 | 说明 |
|---|---|---|
| `inventory_transaction_type` 增 `MOVE_OUT / MOVE_IN` | 必须 | 作业层 P1 已列 |
| `hu_transactions` 增 `transfer_group_id` | 建议 | 与库存分录对账；可空 |
| `handling_unit.location_id` 语义收紧 | 必须 | 仅根箱权威；子箱必须等于根（校验，不加列） |
| 不新增 `hu_id` 到余额 | 禁止 | 维持 H5 |

> `hu_transactions` 加 `transfer_group_id` 是"关联键"，不是第二套数量账；数量仍只在 `inventory_transactions`。

---

## 9. 缺陷清单与优先级

| 编号 | 缺陷 | 影响 | 优先级 |
|---|---|---|---|
| D1 | `move()` 不写库存事务 | 位置账与数量账分裂 | **P0** |
| D2 | 子容器位置无"等于根"约束 | 可能出现子箱在 A、根箱在 B | P1 |
| D3 | 目标库位未校验 active/锁/容量/混放 | 可把货移进禁用位 | P1 |
| D4 | 无幂等键 | 重试产生重复 `hu_transactions` | P1 |
| D5 | `in_transit` 可被 `move` 移动 | 在途箱被改位，收货对不上 | P1 |
| D6 | `consolidate/split` 未校验目标库位一致性 | 跨位合并会绕开库存账 | P1 |
| D7 | 锁顺序未统一 | 并发移箱可能死锁 | P2 |

---

## 10. 测试用例

| 编号 | 场景 | 断言 |
|---|---|---|
| HU-01 | 非空箱移库 | 旧位余额归零、新位等量；总量不变；N 对分录 |
| HU-02 | 空箱移库 | 无库存分录；仅 1 条 `hu_transactions` |
| HU-03 | 多物料 + 多批次箱 | 分录数 = 内容聚合组数；任务仍 1 个 |
| HU-04 | 嵌套箱移库 | 子箱位置 = 根箱位置；不重复过账 |
| HU-05 | 发运/作废箱移库 | 被拒绝 |
| HU-06 | 在途箱移库 | 被拒绝，提示走收货 |
| HU-07 | 跨组织移库 | 被拒绝 |
| HU-08 | 目标位禁用/锁定/超容 | 被拒绝，错误码可区分 |
| HU-09 | 同事件键重放 | 不新增分录与 HU 事件 |
| HU-10 | 过账中途失败 | HU 位置与库存全部回滚 |
| HU-11 | 并发两任务搬同一箱 | 一个成功、一个冲突失败，无死锁 |
| HU-12 | 密封箱部分移出 | 被拒绝，提示先拆分 |

---

## 11. 实施建议

1. **先补事务类型**（MOVE_OUT/MOVE_IN），否则 HU 移库无法修。
2. 把 `handling_unit_service.move()` 拆成：
   - `apply_location_change()`：纯容器位置与事件；
   - `move_with_stock()`：编排库存过账 + 调用前者；
   - 对外只暴露后者，避免再出现"只改箱"的调用。
3. 任务确认路径统一走 `move_with_stock()`；独立移库动作也走同一入口。
4. 在 `task_kind_profile` 中把 `wms_move` 的 `transaction_profile` 设为 `move_pair`，由 profile 驱动，不写死分支。
5. 上线前用 HU-01～HU-12 作为回归门槛；HU-01/HU-10 为阻断项。

---

## 12. 开放问题

1. `hu_transactions.transfer_group_id` 是否与 `inventory_transactions.transfer_group_id` 同值（建议同值，便于对账）。
2. 子箱位置是"冗余存储 + 校验"还是"只存根箱、子箱读时继承"；当前 schema 已有 `location_id`，建议保留并加强校验。
3. 大箱（数百行）过账性能：是否需要批量 INSERT 与分片提交（分片会破坏原子性，需谨慎）。
4. 循环盘点按 HU 生成任务时，是否要求"箱内所有行同一库位"作为前置校验。
