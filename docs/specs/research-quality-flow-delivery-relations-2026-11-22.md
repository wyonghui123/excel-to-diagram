# 质量检验与入库 / 生产 / 出库 / 库内 / delivery 关系推演

> 版本 v1.0 · 2026-11-22 · 性质：只读推演（不改代码）
> 目的：把质量检验挂到现有单据与库存对象上，回答"检验单从哪来、拦在哪、状态写哪"。
> 结论先行：**`deliveries` 是入库/出库/调拨的唯一物理表；`receipt` 只是视图。质量单的来源锚点必须记 `source_doc_type + deliveries.id`，可用性只有 `batches.quality_status` 一个主事实，`stock_status` 是数量桶，不是第二状态源。**

---

## 0. 事实基线（已核实）

| 事实 | 证据 |
|---|---|
| `deliveries` 承载交付/收货/调拨到货，`receipts` 是视图 | [receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml#L50-L90) |
| 收货物理 id = `deliveries.id`（视图直接 `SELECT d.id`） | 同上 `:58` |
| 出库交付状态链 draft→released→shipped→arrived→posted→closed | [delivery.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/delivery.yaml#L45-L115) |
| 收货过账按 `qty_received - qty_rejected` 净收写入库存 | [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L2074-L2152) |
| 收货只按 `lot_no` 查批次；查不到返回 `None`，不阻断过账 | [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L2266-L2276) |
| 生产工单 = `work_order.order_type='production'`，组件按 BOM 展开 | [work_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_order.yaml#L149-L165)、[work_order_service.py](file:///d:/filework/excel-to-diagram/meta/services/work_order_service.py#L582-L682) |
| 完工入库走 `receipt.source_doc_type='work_order'` 的 `_post_work_order` | [receipt_service.py](file:///d:/filework/excel-to-diagram/meta/services/receipt_service.py#L1466-L1510) |
| 数量唯一真相是 `inventory_transactions`（含 `stock_status`、`source_*`） | [inventory_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_transaction.yaml#L13-L15)、`:186-L220` |
| 余额按 `stock_status` 分桶，唯一键含该列 | [inventory_balance.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_balance.yaml#L6-L6)、`:126-L129` |
| 出库守卫**只拦 `blocked`，不拦 `inspection`** | [inventory_guard_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_guard_service.py#L213-L224) |
| 批次三值 `unrestricted/inspection/blocked`；`blocked` 不许关批 | [batch_service.py](file:///d:/filework/excel-to-diagram/meta/services/batch_service.py#L10-L11)、`:41-L43` |
| `status_transfer` 已支持 `from_stock_status → to_stock_status` | [inventory_adjustment_service.py](file:///d:/filework/excel-to-diagram/meta/services/inventory_adjustment_service.py#L490-L565) |

---

## 1. 对象关系总图

```
                    ┌──────────────── deliveries（唯一物理表）────────────────┐
                    │ doc_type / direction / title_transfer_point / source_*   │
                    └───┬───────────────┬──────────────────┬──────────────────┘
                        │               │                  │
             receipt(视图)         delivery(出库)     transfer_shipment(调拨发出)
                        │               │                  │
                     receipt_line    delivery_line      internal_transfer_delivery
                        │               │                  │ (到货，doc_type=internal_transfer
                        │               │                  │  title_transfer_point=arrival → 又落回 receipt 视图)
                        ▼               ▼                  ▼
              inventory_transactions（数量唯一真相，追加式）
                        │
                        ▼
              inventory_balance（按 stock_status 分桶的余额）
                        │
                        ▼
              batches / serial_number（quality_status 三值 = 可用性主事实）

  work_order(order_type=production)
        ├─ work_order_components（BOM 展开 + 预留）
        └─ 完工 → receipt(source_doc_type='work_order') → 入库 → 可触发检验
```

---

## 2. 入库（收货）推演

### 2.1 现有链路

1. `receipt` 视图读 `deliveries`（`purchase_delivery / purchase_return / sales_return / 调拨到货`）。
2. `ReceiptService.post`：
   - 服务类物料行直接跳过库存（`service_item_ids`）。
   - 净收 = `qty_received - qty_rejected`；`<= 0` 跳过。
   - `lot_no → batches` 查批次；查不到 `batch_id=None` 继续过账。
   - 写 `inventory_transactions` + 余额桶。
3. 冲销：`source_event_key = receipt:{id}:post`，反向分录可回滚。

### 2.2 质量落点

| 点 | 处理 |
|---|---|
| 触发 | `items.inspection_required=1`（A1 新增）；无单收货同样适用 |
| 建检时机 | 与 `post` **同一事务**；失败回滚收货（A4） |
| 检验范围 | 有批次 → `batch:{batch_id}`；无批次 → `receipt_line`（不伪造批次） |
| 入库桶 | 建议直接以 `stock_status='inspection'` 入账；若 `inventory_in` 原语暂不支持，则退化为"入库后同事务 `status_transfer` unrestricted→inspection" |
| 批次状态 | 若批次已存在，同事务置 `quality_status='inspection'` |
| 冲销 | `void_for_source('receipt', id)`；已有结果则拒绝冲销 |

**关键取舍**：不建议"先入可用桶、判定后再冻结"——中间态在任何并发报表里都会显示为可发货库存，与"未检不得发货"冲突。

---

## 3. 生产推演

### 3.1 现有链路

- 生产工单是 `work_order(order_type='production')`，不是独立生产订单对象。
- 创建时按 `item_structures(usage='production')` 展开 `work_order_components`，同步库存预留。
- 完工入库：`receipt.source_doc_type='work_order'` → `_post_work_order`，并按需登记完工序列（`serial_completion` 可反向解除）。

### 3.2 质量落点

| 环节 | P0 | 说明 |
|---|---|---|
| 投料（组件出库） | 闸门拦截 `inspection/blocked` 组件 | 走库存守卫，按移动类型豁免调拨/盘点 |
| 完工入库 | 复用 `receiving` 触发类型，`source_doc_type='work_order'` | 不新增 `inspection_type` 枚举 |
| 完工序列 | 检验冻结全部完工序列（默认 `lot` 判定） | 与收货一致 |
| 工序中检 / 首件 | P1 | P0 不做 |
| 返工 / 报废 | 处置矩阵已覆盖；返工后复检 P1 | — |

**结论**：生产不需要新对象，也不需要新触发机制；"生产完工"就是一张 `source_doc_type='work_order'` 的入库，质量按入库处理。

---

## 4. 出库（销售交付）推演

### 4.1 现有链路

- `delivery`（`deliveries`）：`draft → released → shipped → arrived → posted → closed`，另有 `reversed/cancelled`。
- 库存扣减发生在 `posted`（`posted_out_at`）；`shipped` 是发运事实。
- 出库过账最终落到 `InventoryPostingService.post`，守卫在 `InventoryGuardService.resolve_batch`。

### 4.2 质量闸门

| 时点 | P0 行为 | 理由 |
|---|---|---|
| `released` | 只提示，不阻断 | 还未实际出货 |
| `shipped` | 建议阻断 `inspection/blocked` | 防止实物离场 |
| `posted` | 必须阻断 | 库存扣减，最后一道硬闸门 |

**注意**：现守卫只拦 `blocked`。若直接扩成"所有 out 都拦 `inspection`"，会错误阻断库内调拨与状态转移；必须按**库存移动类型**区分（见 §6）。

---

## 5. 库内推演

### 5.1 调拨（库内 / 跨组织）

- `transfer_order` → `transfer_shipment`（发出，出库）→ `internal_transfer_delivery`（到货写锚，`doc_type='internal_transfer'`、`title_transfer_point='arrival'`）→ 落回 `receipt` 视图入库。
- 同一组织内库位移动：批次不变，质量状态天然保持，**允许**。
- **跨组织**：批次身份是 `(item_id, org_id, batch_no)`；到货组织可能不存在该批次，`handling_unit_service` 会按 `batch_no` 重建。若重建时未复制 `quality_status`，`inspection/blocked` 会被洗成 `unrestricted` —— **这是必须堵的漏洞**（T0-16）。

### 5.2 盘点 / 调整

- 盘点差异 → `adjustment_type='count_difference'`；允许，不拦。
- `status_transfer`：正是"检验桶 → 可用/冻结"的现成通道，P0 应复用它，而不是另写改状态逻辑。
- 授权：`inspection/blocked → unrestricted` 必须 `has_accepted_inspection` 或 `override_release` + 理由 + case（§17.4.3）。

---

## 6. 闸门矩阵（按交易类型，不按方向一刀切）

| 交易 | 现状 | P0 |
|---|---|---|
| 收货入库 | 不拦 | 建检；入 `inspection` 桶 |
| 生产投料 / 领料 | 只拦 `blocked` | 拦 `inspection + blocked` |
| 销售发货 | 只拦 `blocked` | 拦 `inspection + blocked` |
| 库内调拨（同组织） | 不拦 `inspection` | 保持放行 |
| 跨组织调拨 | 不拦 | 放行，但**必须继承质量状态** |
| 盘点 / 盘亏 | 放行 | 保持放行 |
| 报废 / 退货 | `allow_blocked` 放行 | 保持放行 |
| `status_transfer` | 无质量校验 | 授权 + 理由 + case |

实现建议：不要在 `resolve_batch` 里加全局 `inspection` 判断，而是给调用方传 `require_releasable=True`（投料/发货），调拨/报废/盘点保持 `False`，避免误伤库内作业。

---

## 7. delivery 对象关系详解

`deliveries` 一张表按三个字段扮演多种单据：

| 业务 | `doc_type` | 方向 | 读取面 | 状态主链 | 库存 |
|---|---|---|---|---|---|
| 采购收货 | `purchase_delivery` | in | `receipt` 视图 | draft→posted→reversed | 入 |
| 无单收货 | `purchase_delivery` + `source_doc_type='unordered'` | in | `receipt` 视图 | 同上 | 入 |
| 生产完工 | `purchase_delivery` + `source_doc_type='work_order'` | in | `receipt` 视图 | 同上 | 入 |
| 采购退货 | `purchase_return` | out | `receipt` 视图 | 同上 | 出 |
| 销售退货 | `sales_return` + `source_doc_type='sales_return'` | in | `receipt` 视图 | 同上 | 入 |
| 调拨到货 | `internal_transfer` + `title_transfer_point='arrival'` | in | `receipt` 视图 | 同上 | 入 |
| 销售交付 | 交付类型（`delivery.doc_type`） | out | `delivery` 列表 | released→shipped→arrived→posted→closed | 出 |

对质量检验的三条硬约束：

1. **锚点唯一**：`inspection.source_doc_id` 记 `deliveries.id`；`receipt` 视图 id 与之相同，禁止同时存"收货 id"和"交付 id"。
2. **来源类型只记业务语义**：`source_doc_type ∈ {purchase_delivery, purchase_return, sales_return, internal_transfer, work_order, unordered, delivery}`；`inspection_type` 仍只表示 `receiving/inventory` 触发类型。
3. **行级引用用 `delivery_lines.id`**：`receipt_line` 是 `delivery_lines` 的投影，行 id 同源；`source_key` 用 `receipt_line:{delivery_lines.id}` 才幂等。

---

## 8. 双事实风险与收敛口径

现有三个"状态/桶"：

| 层 | 字段 | 语义 | 建议角色 |
|---|---|---|---|
| 批次主档 | `batches.quality_status` | 整批可用性 | **主事实**，检验判定只写这里 |
| 余额 | `inventory_balance.stock_status` | 数量所在桶 | 由 `status_transfer` 移动，只跟随，不独立判定 |
| 事务 | `inventory_transactions.stock_status` | 事件发生时的桶 | 只读历史，不回写 |

不变量：同一批次的非零余额桶，必须与 `batches.quality_status` 一致（报废/冻结场景允许同时存在多桶，但可用桶只能由 `unrestricted` 批次贡献）。

---

## 9. P0 最小改造清单（与 A1–A8 对齐）

| # | 改造 | 对应 |
|---|---|---|
| 1 | `items.inspection_required` 物理列 | A1 |
| 2 | `ReceiptService.post` 同事务建检（含 `work_order` 来源） | A4 |
| 3 | 入库桶按检验要求入 `inspection` | §2.2 |
| 4 | 出库守卫按移动类型加 `require_releasable` | §6 |
| 5 | `status_transfer` 接授权/理由/case | A7、§5.2 |
| 6 | 跨组织调拨继承 `quality_status` | T0-16 |
| 7 | 检验单来源锚点用 `deliveries.id` + `source_doc_type` | §7 |

---

## 10. 待验证（T0 追加，已并入 spec §17.10 第 13–16 项）

1. `inventory_in` 原语能否直接以 `stock_status='inspection'` 入账。
2. `delivery` 的 `posted` 与 `shipped` 分别调用哪个库存入口，守卫是否都经过 `resolve_batch`。
3. 跨组织调拨重建批次的实际代码路径与字段复制清单。
4. `receipt_line` 视图行 id 是否稳定等于 `delivery_lines.id`。

---

## 11. 生产过程与工序 step 的关系

### 11.1 两层工序

| 层 | 对象 | 关键字段 | 状态 |
|---|---|---|---|
| 主数据 | `work_definition`（作业定义：routing / recipe / service_template） | `code + revision` 多版本、`item_id`（routing 必填） | draft / active / obsolete |
| 主数据 | `work_definition_sequence` | `seq_type = std / parallel / alternative`，branch/return | — |
| 主数据 | `work_definition_operation`（标准工序） | `seq`、`sequence_id`、6 类工时、`qty_per` | draft / active / obsolete |
| 主数据附件 | `operation_resource_requirement` | 资源组 / 技能 / priority | — |
| 主数据附件 | `work_definition_operation_output` | 主产品 / 联产品 / 副产品 | — |
| 主数据附件 | `process_instruction` | 文本指令 / 结构化参数（target/min/max） | — |
| 运行态 | `work_order`（`order_type='production'`） | 计划数量、来源需求 | 工单状态机 |
| 运行态 | `work_order_operation`（作业步骤） | `work_definition_id`、`work_definition_operation_id`（均可空）、`seq`、资源组/技能 | pending / running / completed / cancelled（只读投影） |

关系是**引用复制**：工单工序通过两个可空外键指向模板，空 = 手填步骤；不是继承，也没有强制绑定。

### 11.2 五个缺口（代码现状）

1. **无自动下推**：全仓没有 `INSERT INTO work_order_operations` 的代码路径，`work_definition_service` 只读模板（`work_definition_service.py:633-676`），工单工序靠手工/UI 建。
2. **工单无路线头**：`work_order` 没有 `work_definition_id`，无法回答"用哪版路线"。
3. **实例层丢路线结构**：`sequence_id` 只在模板；工单工序没有，替代/并行路线在实例层消失。
4. **实例层无数量**：`work_order_operations` 无 qty（`resource_matching_service.py:699-707`），数量在 `work_order.planned_qty`。
5. **生产工序无执行入口**：工序状态只读、动作走 `tasks`，但桥接仅允许 `source_demand_type='project_task'`（`work_order_execution_service.py:2-15`），生产工序停在 pending。

### 11.3 对质量的结论

- **P0 不按工序检**：检验仍挂完工入库（`receipt.source_doc_type='work_order'`），数量基准是净收量。
- **P1 工序检的前置条件**（顺序不能反）：
  1. 补报工对象 `work_order_operation_report(operation_id, qty_completed, qty_scrapped, reported_at)`；
  2. `work_definition_operation` 增 `inspection_required` 与计划绑定；
  3. 报工时同事务建检，`source_doc_type='work_order_operation'`、`source_doc_id=报工行`；
  4. 未放行则阻塞下一道 `seq` 与完工入库。
- 不要把检验挂到 `work_definition_operation`：模板不是运行态，承载不了数量与批次。
