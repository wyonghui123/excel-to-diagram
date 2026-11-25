# WMS 域模型综合设计：对象 / 关系 / 流程

> 输入（三篇研究，均已交叉链接）：
> ① [Oracle 全景](file:///d:/filework/excel-to-diagram/docs/specs/research-wm-oracle-2026-11-23.md)（R1–R11）
> ② [Fusion WMS 深入](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md)（R12–R19）
> ③ [SAP EWM](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-ewm-2026-11-23.md)（R20–R27）
> 细化篇：[主数据与基础数据深化设计](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md)（库位分类 / 作业区 / 库存四本账 / HU 不变量）
> 外部校准：[其他头部 WMS 补充研究](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-other-vendors-2026-11-23.md)（D365 / Manhattan / Blue Yonder / FLUX；S1–S15）
> 实现规格：[主数据与基础数据实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)（单一事实矩阵 + 16 条审视裁决，**以此为准**）
> 场景延伸：[线边仓 / 生产存储一体 / VAS 覆盖度分析](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-lineside-vas-2026-11-23.md) · [Fusion 制造 × 仓储 × VAS 校准](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-lineside-manufacturing-2026-11-23.md)（已采纳）
> 作业模型：[仓内作业对象模型研究（拣货任务）](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-task-object-model-2026-11-23.md)（`warehouse_task` / `task_exception`，**任务部分以此为准**）
> 作业层定稿：[作业层统一对象模型与多场景覆盖评估](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-unified-model-2026-11-23.md)（**作业层对象、关系、覆盖度以此为准**）
>
> 本文只回答三件事：**建哪些对象、对象之间怎么连、货怎么流**。
> 所有"现有对象"均按仓库当前 schema 实际字段描述，未核实的字段不写。
>
> 一句话结论：**复用 14 个既有对象，新建 9 个对象，库内账务只补 `MOVE_IN/MOVE_OUT` 一对移动类型。**

---

## 0. 定位与口径

### 0.1 平台边界（承 R1）

本项目定位 = **Fusion Inventory 等价 + 轻量库内执行**：

| 在范围内 | 不在范围内（R11/R19/R27） |
|---|---|
| 收货、上架、预留、波次、拣货、补货、移库、盘点、调拨、发运 | 波次优化算法、立方体装箱、面单/LTL、月台预约、VAS 流程引擎 |
| 库位行为分类、作业区、策略搜索序列、任务引擎 | WOCR 五档装配、DEF/UNDE/MFS 兜底、CIF/iDoc/MFS |
| 容器（HU）事件级追踪 | HU 级库存余额（H5 已定：余额不挂 HU）、Quant 对象 |
| 暂存 + 异步 + 可重放的集成（R14） | 同步分布式事务、OAuth scope 编排 |

### 0.2 四组同名异义（**禁止混用**）

| 名字 | 在本项目的真实含义 | WMS 语境下的含义 | 结论 |
|---|---|---|---|
| `allocation_rule` / `allocation_result` / `calc_*` | 财务/成本分摊规则与结果 | 库存分配（选库存） | **不得复用**，WMS 分配走 `inventory_reservation` + `strategy_sequence` |
| `demand_allocation` | 需求行 ↔ 执行行的 pegging 数量分配 | 库存分配 | **不得复用**，它是需求追踪，不是选批次选库位 |
| `lookup_sequence` | **定价**查找序列（`steps[{seq,key_schema_id}]`，被 `rate_type` 引用） | 上架/下架存取序列 | **不得复用**，语义与键结构都不兼容（见 §3.4） |
| `shipment` vs `delivery` vs `receipt` | `delivery` 是出/入/调拨三种方向的**统一交付头**；`receipt` 是入站视图/写锚（共享 `deliveries` 表）；`shipment` 是销售域历史交货单 | 发运单 | 新流程**只写 `delivery`/`receipt`**，`shipment` 不扩 |

---

## 1. 设计原则（D1–D9）

| # | 原则 | 落地后果 |
|---|---|---|
| **D1** | 事务为真相、余额是投影；**不引入 Quant**（R24） | 所有库存变化只 INSERT `inventory_transactions`；`inventory_balances` 由投影维护 |
| **D2** | 余额不挂 HU（沿用 H5）；HU 只做**容器事件层** | 拣货可达"库位+批次"，不可达"具体哪箱"；箱级路径由 `hu_transactions` 记录 |
| **D3** | 库位需要**行为分类层**，不只是空间树（R20，合并 R2/R13） | 新增 `location_class`；`location.location_type` 保持结构枚举不动 |
| **D4** | 策略 = **有序搜索序列 + 兜底**，不是单条规则（R23） | 新增 `strategy_sequence` + 行；命中日志可回溯 |
| **D5** | 任务 = 执行原子；**任务类型（动作）≠ 作业类型（场景）**（R4/R22） | `task` 扩两个字段；策略由 `warehouse_order_type` 解析 |
| **D6** | 波次必须**落到任务**，且任务可按作业区聚合 | `wave` 只有三段（选单/分配/切任务），不做"波次头+状态"空壳 |
| **D7** | 库内移动 = **双分录 + `transfer_group_id`**，不扩 from/to 字段 | 只新增 `MOVE_OUT` / `MOVE_IN` 两个移动类型 |
| **D8** | 可用量 = `on_hand - reserved - locked`；锁码独立多对多（R8/R16） | 新增 `lock_code` + `inventory_lock`，与 `stock_status` 分离 |
| **D9** | 边界外置：集成走暂存 + 异步 + 可重放（R14） | 复用 `import_staging_rows`，不新增同步管道 |

---

## 2. 对象清单

### 2.1 直接复用（不改结构）

| 对象 | 在 WMS 中承担 | 关键事实 |
|---|---|---|
| [location.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/location.yaml) | 空间树 site→warehouse→zone→bin（`object_level` 1–8） | 无容量/行为字段 → 由 `location_class` 补 |
| [handling_unit.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/handling_unit.yaml) | LPN / 托盘 / 箱，含父子 HU | `status`: planned/open/sealed/in_transit/shipped/void |
| [handling_unit_item.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/handling_unit_item.yaml) | 容器内容（物料/批次/序列/子容器） | `content_type` 区分 item/batch/serial/hu |
| [hu_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/hu_transaction.yaml) | **容器搬运事件账**（含 `from_location_id` / `to_location_id` / `from_hu_id` / `to_hu_id`） | 唯一已有 from→to 语义的表，库内路径靠它 |
| [document_hu_link.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/document_hu_link.yaml) | 单据 ↔ 容器关系（`doc_type/doc_id/line_id`） | 收货、发运挂箱 |
| [inventory_transaction.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_transaction.yaml) | 数量事件账（唯一真相） | 只有 `location_id + direction`；幂等键 `(source_event_key, source_line_id)` |
| [inventory_balance.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_balance.yaml) | 余额投影 | 键 = org×库位×物料×批次×状态×库存段，**无 hu_id** |
| [inventory_reservation.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_reservation.yaml) | **预留 = WMS"分配结果"的唯一载体** | 有 `demand_object_type/id/line`、`peg_type`、`qty_reserved/qty_fulfilled`、`reservation_key` |
| [delivery.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/delivery.yaml) | 出/入/调拨统一交付头 | `direction`、`from/to_location_id`、`staged_at`、`posted_out_at/posted_in_at`、状态 draft→released→shipped→arrived→posted→closed（+reversed/cancelled） |
| [delivery_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/delivery_line.yaml) | 交付行（计划/已发/已到/已过账/拒收） | 已有 `hu_no/hu_type`、`putaway_location_id`、`planned_qty/shipped_qty/arrived_qty/posted_qty` |
| [receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml) + [receipt_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt_line.yaml) | 入库写锚（`post_receipt` / `reverse_receipt`） | 状态 draft/posted/reversed/cancelled |
| [inventory_count.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_count.yaml) + [inventory_count_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_count_line.yaml) | 盘点单 + 行（`snapshot_qty/counted_qty/variance_qty/source_balance_id`） | 状态 draft/counting/submitted/approved/posted/cancelled |
| [inventory_adjustment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_adjustment.yaml) | 盘点差异过账载体（`source_count_id`） | `ADJ_INCREASE/ADJ_DECREASE` 已种 |
| [inventory_issue.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_issue.yaml) + line | 非销售出库（工单/资产/费用/项目领用） | 状态 draft→submitted→approved→issued→closed（+cancelled/reversed） |
| [transfer_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/transfer_order.yaml) | 组织间调拨（`from/to_org_id`、`from/to_location_id`） | 状态 draft/released/closed/cancelled/reversed |
| [task.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task.yaml) | **所有库内作业的执行原子** | 11 态状态机、`doc_ref_type/doc_ref_id`、`line_refs`、`stage_no`、`deps`、`priority`、`executor_*` |
| [batch_selection_policy.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/batch_selection_policy.yaml) | 批次维度排序（FIFO/FEFO…） | `rule_json` + `priority` + `scope_type/scope_ref` |
| [import_staging_rows.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/import_staging_rows.yaml) | 外部集成暂存与可重放 | 与 R14 对齐 |

### 2.2 需要改造（加字段 / 加枚举，均向后兼容）

| 对象 | 改动 | 优先级 | 依据 |
|---|---|---|---|
| `location` | 加 `location_class_id`（bin 可空）、`pick_sequence`（拣货顺序，可空） | P0 | R20/R2 |
| `task` | 加 `task_kind`（putaway/pick/replenish/move/count/load，可空）、`work_type_id`（P1 起引用 `warehouse_order_type`）、`group_id`（泛化派工包，P1） | P0/P1 | R4/R22 |
| `inventory_transaction_type` | 新增 `MOVE_OUT` / `MOVE_IN`（`category='transfer'`，v201 的 CHECK 已允许） | P0 | D7 |
| `delivery_line` | 加 `wave_id`（可空） | P1 | R6 |
| `inventory_reservation` | 加 `wave_id`（可空）；`demand_object_type` 允许 `delivery_line` | P1 | R6 |
| `inventory_count` | 加 `count_template_id`（可空） | P1 | R9 |

> 说明：`task.type` 现有语义是 **UI 业务分类**（story/automation/…，不参与调度），因此 WMS 任务种类**不能**塞进 `type`，必须走新字段 `task_kind`。

### 2.3 新建对象

#### A. 库位行为层（P0/P1）

| 对象 | 定位 | 关键字段 | 优先级 |
|---|---|---|---|
| **`location_class`（库位分类 / 存储类型）** | 库位的**行为**模板，1:N 挂到 bin；对标 SAP Storage Type、Oracle Location Size Type | `code, name, is_storable, is_pickable, hu_policy, mixed_item_allowed, mixed_batch_allowed, mixed_status_allowed, max_qty, max_volume, max_weight, uom_id, putaway_sequence, status` | P0（R20） |
| **`work_area`（作业区）** | 任务分派与聚合的作业范围；对标 SAP Activity Area、Oracle Task Zone | `code, name, warehouse_id, area_type(pick/putaway/count/replenish), priority, status` | P1（R21） |
| **`work_area_location`** | 作业区 ↔ 库位 **N:M**（一个 bin 可同属拣货区与盘点区） | `work_area_id, location_id` | P1（R21） |

#### B. 策略层（P1）

| 对象 | 定位 | 关键字段 | 优先级 |
|---|---|---|---|
| **`warehouse_order_type`（仓库作业类型）** | 业务场景 → 策略与任务类型的入口；对标 SAP WPT | `code, name, scenario(receive/putaway/pick/internal_move/count/replenish), default_task_kind, putaway_strategy_id, removal_strategy_id, replenish_policy_id, allow_partial, status` | P1（R22） |
| **`strategy_sequence`（策略序列）** | 有序搜索序列 + 兜底（D4） | `code, name, purpose(putaway/removal/replenish), warehouse_id, fallback_action(error/any_bin/manual), status` | P1（R23） |
| **`strategy_sequence_line`** | 序列中的一档 | `sequence_id, seq, strategy_type, params_json, stop_on_hit`（`strategy_type` ∈ fixed_bin / empty_bin / near_pick / consolidation / fifo / lifo / fefo / lefo / qty_asc / qty_desc / location_asc / location_desc / hu_type / mix_limit） | P1（R23） |
| **`putaway_rule`（上架规则）** | 物料/类别 → 目标库位分类或作业区（约束 + 去向） | `code, scope_type(item/item_group/category), scope_ref, target_location_class_id, target_work_area_id, priority, status` | P1（R5/R22） |
| **`replenishment_policy`（补货策略）** | 补货位对与阈值 | `code, warehouse_id, pick_location_id/from_location_class_id, item_id/item_group_id, trigger_type(min_max/demand/emergency), min_qty, max_qty, qty_rule, priority, status` | P1（R7） |

#### C. 执行层（P1）

| 对象 | 定位 | 关键字段 | 优先级 |
|---|---|---|---|
| **`wave`（波次）** | 装配线产物：选单条件 + 分配模式 + 切任务规则 | `wave_no, wave_template_id, warehouse_id, status(draft/released/allocated/tasking/picking/shipped/closed/cancelled), release_date, priority, allocation_mode, task_split_rule, staged_at` | P1（R6） |
| **`wave_line`** | 波次行：来源交付行 + 分配量 + 任务 | `wave_id, delivery_line_id, item_id, uom_id, qty, allocated_qty, from_location_id, reservation_id, task_id, status` | P1（R6） |
| **`wave_template`** | 选单/分配/切任务的可复用模板 | `code, name, warehouse_id, selection_rule_json, allocation_mode, task_split_rule, status` | P1（R6） |

> 分配结果**不建新表**：写 `inventory_reservation`（`demand_object_type='delivery_line'`，`wave_id` 关联），避免第二套分配事实。

#### D. 控制层（P1）

| 对象 | 定位 | 关键字段 | 优先级 |
|---|---|---|---|
| **`lock_code`（锁码）** | 锁因字典（质量/召回/客户专用/待检） | `code, name, lock_level(org/warehouse/bin/hu/item/batch), default_scope, status` | P1（R8/R16） |
| **`inventory_lock`（库存锁定）** | 锁码 × 库存范围的 **N:M 叠加**，与 `stock_status` 分离 | `lock_code_id, org_id, item_id, batch_id, location_id, hu_id, qty, reason, source_doc_type/id, locked_at, released_at, status` | P1（R16） |
| **`count_template`（盘点模板）** | 自动生成盘点单（R9） | `code, name, warehouse_id, scope_type(location_class/work_area/abc/batch), scope_ref, count_type(physical/cycle), frequency, tolerance_qty_pct, approval_rule, status` | P1（R9） |

#### E. P2（先占位，不实施）

| 对象 | 内容 | 依据 |
|---|---|---|
| `reslot_suggestion` | 储位重排建议清单（不自动搬移） | R17/R26 |
| `recall_notice` | 召回通知：按批次/序列批量锁定 + 溯源 | R10 |

> `task_group`（泛化派工包）基础版已升级为 **P1**，`warehouse_order` 只是它的 `group_type` 取值，不单独建表。详见 [任务对象模型 §7.5](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-task-object-model-2026-11-23.md)。

---

## 3. 关系

### 3.1 粒度与键（先定这三条，再谈 ER）

1. **数量粒度**：`org × location(bin) × item × batch × stock_status × stock_segment`（`inventory_balance` 唯一键）。**不含 HU**。
2. **容器粒度**：HU 通过 `handling_unit_item` 描述"箱里有什么"，通过 `hu_transactions` 描述"箱从哪搬到哪"。**容器 ≠ 数量账**。
3. **执行粒度**：一个 `task` 对应"一次动作 × 一个来源行 × 一个源/目标库位"。跨行批量作业必须切成多个 task（`deps`/`parent_task_id` 组织）。

### 3.2 ER 总览

```mermaid
erDiagram
    location ||--o{ location : parent
    location_class ||--o{ location : classifies
    work_area ||--o{ work_area_location : contains
    location ||--o{ work_area_location : belongs

    warehouse_order_type }o--|| strategy_sequence : putaway
    warehouse_order_type }o--|| strategy_sequence : removal
    warehouse_order_type }o--|| replenishment_policy : replenish
    strategy_sequence ||--|{ strategy_sequence_line : ordered
    putaway_rule }o--o| location_class : target

    delivery ||--|{ delivery_line : lines
    receipt ||--|{ receipt_line : lines
    delivery ||--o{ wave_line : waved
    wave ||--|{ wave_line : lines
    wave_template ||--o{ wave : template
    wave_line ||--o| inventory_reservation : allocates
    wave_line ||--o| task : creates

    inventory_reservation }o--|| location : at
    inventory_reservation }o--o| batch : batch
    delivery_line ||--o{ inventory_reservation : demand

    task }o--o| delivery : doc_ref
    task }o--o| receipt : doc_ref
    task }o--o| transfer_order : doc_ref
    task }o--o| inventory_count : doc_ref
    task }o--o| wave : doc_ref
    task }o--o| location : from
    task }o--o| location : to

    handling_unit ||--o{ handling_unit_item : contains
    handling_unit ||--o{ hu_transaction : moves
    document_hu_link }o--|| handling_unit : links
    delivery_line }o--o{ handling_unit : hu_no

    inventory_transaction }o--|| location : posts_at
    inventory_transaction }o--o| inventory_reservation : source
    inventory_transaction ||--o| inventory_transaction : reversal
    inventory_balance }o--|| location : projected

    inventory_count ||--|{ inventory_count_line : lines
    inventory_count_line }o--o| inventory_balance : snapshot
    inventory_count ||--o| inventory_adjustment : generates
    inventory_adjustment ||--o{ inventory_transaction : posts

    lock_code ||--o{ inventory_lock : applied
    inventory_lock }o--o| handling_unit : hu
```

> `task` 与单据/库位为**弱引用**（`doc_ref_type/doc_ref_id`、`inputs.from_location_id/to_location_id`），不建物理外键——这是既有 `task` 的约定，避免任务表被业务单据锁死。

### 3.3 关键关系表

| # | 关系 | 基数 | 连接键 | 语义 / 约束 |
|---|---|---|---|---|
| R-01 | `location_class` → `location` | 1:N | `location.location_class_id` | 仅 `location_type='bin'` 可挂；容量/混存校验在此 |
| R-02 | `work_area` ↔ `location` | N:M | `work_area_location` | 聚合任务用；一个 bin 可属多区 |
| R-03 | `warehouse_order_type` → `strategy_sequence` | N:1（两条） | `putaway_strategy_id` / `removal_strategy_id` | 场景决定用哪条序列 |
| R-04 | `strategy_sequence` → `strategy_sequence_line` | 1:N 有序 | `sequence_id + seq` 唯一 | 逐档命中，`stop_on_hit` 决定是否继续 |
| R-05 | `putaway_rule` → 目标 | N:1 | `target_location_class_id` / `target_work_area_id` | 只做"分类 + 选位"，不做完整规则引擎 |
| R-06 | `delivery` → `delivery_line` | 1:N | `delivery_id` | 出/入/调拨共用；`direction` 派生 |
| R-07 | `receipt` → `receipt_line` | 1:N | `receipt_id` | 入站视图，物理同 `deliveries` 表 |
| R-08 | `wave` → `wave_line` | 1:N | `wave_id` | 波次行的 `delivery_line_id` 必填 |
| R-09 | `wave_line` → `inventory_reservation` | 1:1（分配成功时） | `reservation_id` + `wave_id` | **分配 = 预留**；不建第二套分配表 |
| R-10 | `wave_line` → `task` | 1:1（切任务后） | `task_id` / `task.doc_ref_type='wave'` | 波次必须产出任务（D6） |
| R-11 | `inventory_reservation` → 库存 | N:1 | `org/location/item/batch/stock_segment` | 预留不落账，只占可用量 |
| R-12 | `task` → 业务单据 | N:1 弱引用 | `doc_ref_type/doc_ref_id` + `line_refs` | 不建 FK；`task_kind` 决定动作 |
| R-13 | `task` → 源/目标库位 | N:1 弱引用 | `inputs.from_location_id` / `inputs.to_location_id` | 双库位动作（上架/拣货/补货/移库）必填 |
| R-14 | `handling_unit` → `handling_unit_item` | 1:N | `hu_id` | `content_type` 多态 |
| R-15 | `hu_transaction` → HU × 库位 | N:1 ×2 | `hu_id`、`from_location_id`、`to_location_id` | **唯一记录 from→to 的账** |
| R-16 | `document_hu_link` → 单据 × HU | N:M | `doc_type/doc_id/line_id` + `hu_id` | 收货/发运挂箱，`direction` 表进出 |
| R-17 | `inventory_transaction` → 余额 | N:1（投影） | `org/location/item/batch/status/segment` | 只 INSERT；`REVERSAL` 反冲 |
| R-18 | `inventory_transaction` → 原分录 | 1:0..1 | `reversal_of_transaction_id` | 部分唯一索引已存在 |
| R-19 | `inventory_count_line` → 余额 | N:1 | `source_balance_id` | 快照锚点，防盘点期间漂移 |
| R-20 | `inventory_count` → `inventory_adjustment` | 1:0..1 | `generated_adjustment_id` / `source_count_id` | 差异过账；容忍度内可免调整 |
| R-21 | `lock_code` → `inventory_lock` | 1:N | `lock_code_id` | 同一库存可叠加多把锁 |
| R-22 | `inventory_lock` → 库存范围 | N:M | `org/item/batch/location/hu + qty` | 可用量扣减项 |

### 3.4 三处"看起来像、其实不能用"的复用陷阱

| 陷阱 | 为什么不能复用 | 正确做法 |
|---|---|---|
| 用 `lookup_sequence` 存上架搜索序列 | 它只承载 `steps[{seq, key_schema_id}]`（定价键检索计划），无 `strategy_type/params/fallback`；且被 `rate_type` 外键 restrict | 新建 `strategy_sequence` + line，勿改 `lookup_sequence` 语义 |
| 用 `allocation_rule/allocation_result` 存选库存结果 | 它们是财务分摊/成本计算结果 | 分配结果写 `inventory_reservation` |
| 用 `demand_allocation` 存波次分配 | 它是需求 ↔ 执行行的 pegging，多态且无库位/批次维度 | 同上 |

---

## 4. 状态机

### 4.1 任务（复用 `task` 现有 11 态，不新增状态）

| WMS 阶段 | `task.status` | 触发者 |
|---|---|---|
| 任务已生成、等派工 | `pending` → `ready` | 波次/上架规则/补货策略生成服务 |
| 已认领（人/设备） | `ready` → `claimed` | 移动端/控制台领取（`executor_type`） |
| 作业中 | `claimed` → `in_progress` | 开始扫描 |
| 需复核/超容差 | `in_progress` → `waiting_approval` | 盘点差异、超量拣货 |
| 缺货/库位锁 | `in_progress` → `blocked` → `in_progress` | 缺货、目标库位被锁 |
| 完成（**事务已过账**） | `in_progress` → `done` | 过账回调；**先过账再 done** |
| 失败可重试 / 终止 | `failed` → `ready` / `dead` | 重试策略 `retry_policy` |

> 铁律：`done` 必须晚于 `inventory_transactions` 落库；过账失败只能 `failed`，禁止"任务完成但账没记"。

### 4.2 单据状态（沿用既有枚举）

| 单据 | 状态链 | WMS 关注点 |
|---|---|---|
| `receipt` | draft → posted →（reversed）/ cancelled | `post_receipt` 写 `RCV_PO`；入站唯一过账点 |
| `delivery`（出站） | draft → released → shipped → arrived → posted → closed（+reversed/cancelled） | `staged_at` 表示拣货完成；**不新增 staged 状态**，避免动统一交付状态机 |
| `delivery`（调拨） | 同上 | 出站 `ISSUE_TO_SHIP`，入站 `RCV_TO` |
| `inventory_count` | draft → counting → submitted → approved → posted（+cancelled） | `posted` 才允许生成调整 |
| `inventory_adjustment` | draft → released → posted →（reversed）/ cancelled | 盘点差异唯一过账载体 |
| `inventory_issue` | draft → submitted → approved → issued → closed（+cancelled/reversed） | 非销售出库 |
| `transfer_order` | draft → released → closed（+cancelled/reversed） | 调拨头，行有 `qty_shipped/qty_received` |

### 4.3 容器（`handling_unit.status`）

`planned`（建箱未装）→ `open`（装货中）→ `sealed`（封箱）→ `in_transit`（在途）→ `shipped`（已发）；异常 `void`。
**库存数量与 HU 状态解耦**：封箱/发运不写数量账，数量账只认库位。

### 4.4 新增对象状态

| 对象 | 状态链 | 说明 |
|---|---|---|
| `wave` | draft → released → allocated → tasking → picking → shipped → closed（+cancelled） | 每步都有可回退的"未落账"边界；`allocated` 才写预留 |
| `inventory_lock` | active → released（+expired） | 锁定不改 `stock_status`，只减可用量 |
| `task`（补货） | 同 §4.1 | 补货任务不单独建单 |

---

## 5. 流程

### 5.0 三条主流程与事务类型总表

| 流程 | 关键单据 | 过账点 | 事务类型 |
|---|---|---|---|
| 入库 | `delivery(direction=in)` / `receipt` → `task(wms_putaway)` | 收货过账、上架确认 | `RCV_PO`、`MOVE_OUT/MOVE_IN` |
| 出库 | `delivery(direction=out)` → `wave` → `task(wms_pick)` | 拣货确认（库内移）、发运确认（出账） | `MOVE_OUT/MOVE_IN`、`ISSUE_TO_SHIP`（或 `ISSUE_TO_*`） |
| 内部 | `transfer_order` / 补货 / 移库 / `inventory_count` | 各自过账点 | `ISSUE_TO_SHIP + RCV_TO`、`MOVE_*`、`ADJ_*`、`REVERSAL` |

### 5.1 入库（预约 → 收货 → 上架）

| # | 步骤 | 触发 | 输入 | 输出 | 涉及对象 | 事务/事件 | 失败回退 |
|---|---|---|---|---|---|---|---|
| 1 | 到货预告 | PO/ASN 导入 | 供应商、物料、数量、预计到货 | `delivery(direction=in, doc_type=purchase_delivery)`，状态 draft/released | `delivery`、`delivery_line` | 无 | 取消单据；暂存行可重放（R14） |
| 2 | 到货登记 | 月台扫描 | 车牌/箱号/实到量 | `arrived`、`arrived_at`、`hu_no` | `delivery`、`handling_unit`、`document_hu_link` | 无 | 差异记 `variance_reason` |
| 3 | 收货过账 | 质检通过 | 行数量、批次/序列、收货库位 | `receipt.status=posted`，余额增加 | `receipt(_line)`、`inventory_transaction`、`inventory_balance` | **`RCV_PO`（in）** | 反冲 `REVERSAL`；`reverse_receipt` |
| 4 | 上架建议 | 过账后异步 | 物料、批次、数量、`warehouse_order_type(scenario=putaway)` | 目标 bin + 理由（命中序列第几档） | `putaway_rule`、`strategy_sequence(_line)`、`location_class`、`work_area` | 无（只读计算） | 无合适位 → 回退"人工指定"，序列 `fallback_action=manual` |
| 5 | 生成上架任务 | 建议成功 | 源库位=`deliver_to_location_id`、目标 bin、数量 | `task(task_kind=putaway, doc_ref=receipt)`，`ready` | `task` | 无 | 任务 `blocked`（目标容量不足/混存冲突） |
| 6 | 上架确认 | 扫描目标 bin | 实上数量、HU | 双分录 + 余额迁移 | `inventory_transaction`、`hu_transaction`、`task` | **`MOVE_OUT`（源）+ `MOVE_IN`（目标）**，共享 `transfer_group_id` | 数量不符 → `waiting_approval`；过账失败 → `failed` |
| 7 | 任务完成 | 过账成功 | — | `task.status=done`，`receipt` 行 `putaway_location_id` 回写 | `task`、`receipt_line` | 无 | — |

**上架判定顺序（D4）**：`putaway_rule` 定"候选范围" → `strategy_sequence` 逐档筛选（`empty_bin` → `consolidation` → `near_pick` → `fixed_bin`）→ `location_class` 校验容量/混存 → 命中即 `stop_on_hit` → 全不中走 `fallback_action`。

### 5.2 出库（需求 → 预留 → 波次 → 拣货 → 发运）

| # | 步骤 | 触发 | 输入 | 输出 | 涉及对象 | 事务/事件 | 失败回退 |
|---|---|---|---|---|---|---|---|
| 1 | 需求生成 | SO 确认 / 调拨 / 领用 | 物料、数量、需求日 | `delivery(direction=out)` 或 `inventory_issue` | `delivery(_line)`、`inventory_issue(_line)` | 无 | 取消单据 |
| 2 | 预留 | 单据释放 | 需求行、允许的段/批次 | `inventory_reservation`（`qty_reserved`） | `inventory_reservation`、`inventory_balance.qty_reserved` | 无 | 释放预留（`release` 动作） |
| 3 | 可用量模拟 | 波次前 | 选单条件 | **只读**清单：够/不够、缺口 | 余额 + 预留 + 锁 | 不落账（R15） | — |
| 4 | 波次生成 | 波次台 | 模板（选单/分配/切任务） | `wave`，状态 `released` | `wave`、`wave_template` | 无 | 撤波次（未分配可直接取消） |
| 5 | 分配 | 波次释放 | 可用库存 | `wave_line.allocated_qty` + 预留落 `wave_id` | `wave_line`、`inventory_reservation` | 无（占可用量） | 分配不足 → 部分分配，余量回需求池 |
| 6 | 切任务 | 分配完成 | 行 × 源库位 | 一个或多个 `task(task_kind=pick)`，`doc_ref=wave` | `task`、`work_area` | 无 | 任务 `dead` → 重新分配 |
| 7 | 拣货确认 | 扫描库位/物料 | 实拣量 | 库内移动：bin → 暂存/打包位 | `inventory_transaction`、`hu_transaction`、`task` | **`MOVE_OUT` + `MOVE_IN`**（同组） | 短拣 → 差异原因 + 补拣任务；拣错 → 反向 `MOVE_*` |
| 8 | 拣货完成标记 | 全部行拣完 | — | `delivery.staged_at`、`delivery_line.shipped_qty` 预置 | `delivery(_line)` | 无 | 回退拣货任务 |
| 9 | 发运确认 | 装车/交运 | 承运商、运单号 | `delivery.status=shipped`，库存出账 | `delivery`、`inventory_transaction`、`inventory_balance` | **`ISSUE_TO_SHIP`（out，从暂存位）** | `reverse_shipment`/红字 → `REVERSAL` |
| 10 | 到货确认（可选） | 客户签收/POD | 签收量 | `arrived/posted`、`arrived_qty` | `delivery`、`delivery_line` | 无 | 差异走 `rejected_qty` |

**为什么拣货与出账拆两步**：拣货只是换库位（库内移动），出账必须等发运确认；这样暂存区库存可见、可复核，且避免"拣了就算发出"的账实不符。

### 5.3 内部：补货

| # | 步骤 | 触发 | 输入 | 输出 | 对象 | 事务 | 回退 |
|---|---|---|---|---|---|---|---|
| 1 | 触发判定 | 定时 / 拣货前 / 拣货缺货 | 拣货位余额 vs `replenishment_policy` | 补货需求（缺口量） | `replenishment_policy`、`inventory_balance` | 无 | — |
| 2 | 生成任务 | 缺口 > 0 | 源（储备位）→ 目标（拣货位） | `task(task_kind=replenish)` | `task`、`location_class` | 无 | 源不足 → `blocked` |
| 3 | 执行 | 扫描源/目标 | 实补量 | 双分录 | `inventory_transaction`、`hu_transaction`、`task` | `MOVE_OUT` + `MOVE_IN` | 失败 `failed`，可重试 |

三种触发：`min_max`（主动）、`demand`（波次前按需）、`emergency`（拣货缺货即时）。MLR 多层补货 P2。

### 5.4 内部：移库（含盘点前整理、储位重排执行）

单步动作：`task(task_kind=move)` → 确认后 `MOVE_OUT + MOVE_IN`。
与补货的差别：移库无策略阈值，来源是人/建议清单；P2 的 `reslot_suggestion` 只产出建议，执行仍走移库任务。

### 5.5 内部：组织间调拨（复用既有）

| # | 步骤 | 单据 | 事务 |
|---|---|---|---|
| 1 | 调拨单释放 | `transfer_order.status=released` | 无 |
| 2 | 出库交付 | `internal_transfer_delivery`（`delivery` 写锚） | `ISSUE_TO_SHIP`（out） |
| 3 | 在途 | `delivery.status=shipped`，在途库位 `transit_location_id` | 无（数量在途） |
| 4 | 收货 | 目标组织 `receipt` / 入站 `delivery` | `RCV_TO`（in） |
| 5 | 上架 | 入库流程 §5.1 步 4–7 | `MOVE_*` |

### 5.6 盘点

| # | 步骤 | 触发 | 输出 | 对象 | 事务 |
|---|---|---|---|---|---|
| 1 | 生成盘点单 | `count_template` / 手工 | `inventory_count(draft)` + 行 `snapshot_qty`、`source_balance_id` | `count_template`、`inventory_count(_line)` | 无 |
| 2 | 开始盘点 | 人工 | `counting`，`posting_block=1`（该库位禁止动账） | `inventory_count` | 无 |
| 3 | 录入实盘 | 扫描/导入 | `counted_qty`、`variance_qty`、`serial_no` | `inventory_count_line` | 无 |
| 4 | 提交/审批 | 差异超容差 | `submitted` → `approved`（`tolerance_qty_pct/abs`） | `inventory_count` | 无 |
| 5 | 过账 | 审批通过 | `posted`；生成 `inventory_adjustment` | `inventory_adjustment(_line)` | `ADJ_INCREASE` / `ADJ_DECREASE` |
| 6 | 差异后续 | 差异原因 | 报废/退货/调整原因码 | `inventory_adjustment.reason_code` | 同上 |
| 7 | 取消/反冲 | 异常 | `cancelled` / `REVERSAL` | — | `REVERSAL` |

`posting_block` 是盘点的核心防漂移机制：盘点期间该库位禁止任何其他过账，否则快照失真。

### 5.7 逆向（共性）

| 场景 | 做法 | 注意 |
|---|---|---|
| 收货错 | `reverse_receipt` → 红字 `receipt` + `REVERSAL` | 一条原分录只允许一次反冲（已有部分唯一索引） |
| 发运错 | 红字 `delivery`（`reversal_of_id`）→ `REVERSAL` | 不改原单，只加红字单 |
| 上架/拣货/移库错 | 反向 `MOVE_OUT/MOVE_IN`，新 `transfer_group_id` | **不要**直接删原分录 |
| 盘点错 | 反冲 `inventory_adjustment` | 不重开盘点单 |
| 任务错 | `cancelled`（未过账） / 反向移动（已过账） | 过账后禁止改任务 inputs |

---

## 6. 与现有 schema 的精确接入点

### 6.1 库内移动怎么记账（最关键的一条）

`inventory_transaction` 只有 `location_id + direction`，没有 from/to。因此：

```
上架：MOVE_OUT(location=收货库位, qty=10, source_event_key='putaway:{task_id}:out')
      MOVE_IN (location=目标bin,  qty=10, source_event_key='putaway:{task_id}:in')
      两行共享 transfer_group_id='putaway:{task_id}'
```

- 幂等：`(source_event_key, source_line_id)` 唯一 → `:out` / `:in` 天然区分，不冲突。
- 反冲：对两行各生成 `REVERSAL`（`reversal_of_transaction_id` 各自一条）。
- 余额：投影按 `location_id + direction` 就地加减，无需新维度。
- 移动类型：`MOVE_OUT`（`category='transfer'`, `direction='out'`）、`MOVE_IN`（`category='transfer'`, `direction='in'`）。v201 的 `CHECK (category IN ('receipt','issue','transfer','adjustment'))` 已允许 `transfer`，**不需要改表约束**。

> 备选方案（已否决）：给 `inventory_transaction` 加 `from_location_id/to_location_id`。否决理由：会让"方向 + 库位"出现两套表达，且违反"一条分录一个库位"的既有投影逻辑。

### 6.2 `task` 的接入

| 需要 | 现有能力 | 缺口 / 方案 |
|---|---|---|
| 任务种类 | `type` 是 UI 分类（story/…），**不能放 WMS 种类** | 加 `task_kind`（P0） |
| 挂业务单据 | `doc_ref_type/doc_ref_id`、`line_refs` | 直接复用，弱引用 |
| 挂源/目标库位 | `inputs`/`outputs` JSON | 约定 `inputs.from_location_id/to_location_id/to_hu_no` |
| 作业顺序 | `deps`、`stage_no`、`parent_task_id` | 波次→拣货任务用 `parent_task_id` 聚合 |
| 派工 | `executor_type/assign_policy/executor_candidates` | 复用 |
| 作业区聚合 | 无 | P1 用 `work_area_location` 查询；P2 才建 `warehouse_order` |
| 状态 | 11 态状态机 | 直接复用，不新增状态 |

### 6.3 变更清单（按实施顺序）

| # | 变更 | 文件 | 类型 | 优先级 |
|---|---|---|---|---|
| 1 | `location_class` 表 + `location.location_class_id/pick_sequence` | 新 schema + `location.yaml` | 迁移 | P0 |
| 2 | `inventory_transaction_type` 种 `MOVE_OUT/MOVE_IN` | 新迁移（沿用 v201/v203 风格） | 种子 | P0 |
| 3 | `task.task_kind` | `task.yaml` | 字段 | P0 |
| 4 | 上架建议服务（规则 + 序列 + 容量校验，只读） | 新 service | 代码 | P0 |
| 5 | `work_area` / `work_area_location` | 新 schema | 迁移 | P1 |
| 6 | `warehouse_order_type` / `strategy_sequence(_line)` / `putaway_rule` | 新 schema | 迁移 | P1 |
| 7 | `wave` / `wave_line` / `wave_template` + `delivery_line.wave_id/allocated_qty` + `inventory_reservation.wave_id` | 新 schema + 两处字段 | 迁移 | P1 |
| 8 | `replenishment_policy` + 补货任务生成 | 新 schema + service | 迁移/代码 | P1 |
| 9 | `lock_code` / `inventory_lock` + 可用量口径 | 新 schema + 查询 | 迁移 | P1 |
| 10 | `count_template` + `inventory_count.count_template_id` | 新 schema + 生成服务 | 迁移/代码 | P1 |
| 11 | `warehouse_order` / `reslot_suggestion` / `recall_notice` | 新 schema | 迁移 | P2 |

> 所有新对象沿用项目约定：`org_scope`、`number_sequence`、`state_machine`、`import_export.auto_crud=false`（只读面另声明 read/list 动作）、`skip_auto_menu` 按需。

---

## 7. 分期与验收

| 期 | 内容 | 验收口径（可观察） |
|---|---|---|
| **P0**<br>能跑通"收货→上架" | ① `location_class` + 库位字段；② `MOVE_IN/MOVE_OUT`；③ `task.task_kind`；④ 上架建议服务；⑤ 上架任务生成 + 确认过账 | 一张采购收货单 → 上架任务 → 确认后：源库位余额 -N、目标 bin +N、两条分录共享 `transfer_group_id`、任务 `done`；重复确认不重复记账 |
| **P1**<br>能跑通"波次→拣货→发运" | ⑥ 作业区/作业类型/策略序列；⑦ 波次三件套 + 预留复用；⑧ 补货策略；⑨ 锁码；⑩ 盘点模板 | 波次释放 → 分配写预留 → 每个 `wave_line` 有且仅有一个 pick 任务 → 拣货后货在暂存位 → 发运后 `ISSUE_TO_SHIP`，余额减少一次 |
| **P2**<br>效率与治理 | ⑪ 派工包/队列/资源；⑫ 储位重排建议；⑬ 召回；⑭ 原因码分域 | 派工包能按作业区汇总任务；其余只读建议 |

**依赖顺序**：P0 的 1→2→3 必须先做（否则后面全是空中楼阁）；P1 的 6 是 7/8 的前置；9 可与 7 并行；10 依赖 P0 的余额与 `MOVE_*`。

---

## 8. 开放问题（需决策，不在本文擅自定）

| # | 问题 | 选项 | 影响 |
|---|---|---|---|
| Q1 | 是否多货主/多法人仓 | A. 保持单 org（推荐先做）；B. 引入 `facility` 层（R12） | B 会改权限与数据可见性，代价大 |
| Q2 | 拣货是否允许"越过暂存直接发运" | A. 强制两步（推荐）；B. 单步出账 | B 少一次移动，但失去复核点 |
| Q3 | 锁码是否影响 `stock_status` 投影 | A. 只减可用量，不改状态（推荐）；B. 落成 `blocked` | B 会让"锁多久、谁锁的"丢失 |
| Q4 | 波次分配是否允许跨批次混拣 | A. 由 `batch_selection_policy` 决定（推荐）；B. 波次级强制 | B 与现有策略表重复 |
| Q5 | 盘点 `posting_block` 粒度 | A. 库位级（推荐）；B. 仓库级 | B 影响面过大 |
| Q6 | 任务 `done` 与过账的事务边界 | A. 过账成功再 `done`（推荐）；B. 先 `done` 异步过账 | B 会出现"完成但无账" |
| Q7 | `warehouse_order` 是否值得做（P2） | A. 先只加排序字段（R25 推荐）；B. 直接建三层 | B 复杂度税高 |
| Q8 | 上架建议失败时是否允许"强制上架" | A. 允许，记例外原因（推荐）；B. 禁止 | A 符合现场实际，B 会卡死收货 |

---

## 9. 与三篇研究的一致性核对

| 建议 | 本文落点 |
|---|---|
| R1 平台边界 | §0.1 |
| R2/R13/R20 库位物理与行为分类 | §2.3-A `location_class` |
| R3 余额是否挂 HU | D2（不挂，沿用 H5） |
| R4 任务类型集 | §2.2 `task.task_kind`、§6.2 |
| R5 上架最小集 | §2.3-B `putaway_rule` + §5.1 步 4 |
| R6 波次最小集 | §2.3-C 三件套 + §5.2 |
| R7 补货最小集 | §2.3-B `replenishment_policy` + §5.3 |
| R8/R16 锁码 | §2.3-D `lock_code` + `inventory_lock` |
| R9 盘点模板 | §2.3-D `count_template` + §5.6 |
| R10 召回 | §2.3-E P2 |
| R11/R19/R27 不跟进清单 | §0.1 |
| R12 设施层 | §8-Q1（未定，默认不做） |
| R14 集成暂存 | D9 |
| R15 可用量模拟 | §5.2 步 3 |
| R17/R26 储位重排 | §2.3-E P2 |
| R18 原因码分域 | P2（未单列对象，挂在调整单 `reason_code`） |
| R21 作业区 | §2.3-A `work_area` |
| R22 作业类型 | §2.3-B `warehouse_order_type` |
| R23 搜索序列 + 兜底 | §2.3-B `strategy_sequence` + §3.4 陷阱表 |
| R24 不做 Quant | D1 |
| R25 WO/队列 P2 | §2.3-E `warehouse_order` |
