# 头部产品仓内作业对象模型研究（拣货任务）

> 目的：把 SAP EWM、D365、Oracle WMS、Manhattan/Blue Yonder 的"仓内作业"对象模型拆到字段级，收敛出我们可落地的拣货任务模型。
> 证据：〔官〕厂商官方文档；〔中〕合作伙伴/行业资料（原文为准）。
> 结论用于修正综合设计中的 `wave / task / warehouse_order` 部分。
> 作业层综合定稿：[作业层统一对象模型与多场景覆盖评估](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-unified-model-2026-11-23.md)（对象/关系/覆盖度以该文为准）。
> 实现规格：[作业层实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md)（字段/事务/验收以此为准）。

---

## 0. 结论：最小完备集是 6 个对象

| # | 对象 | 职责 | 我们的落点 |
|---|---|---|---|
| 1 | 波次 `wave` | 需求分批与策略入口 | 已有设计 |
| 2 | 波次行 `wave_line` | 一条需求（订单行）在波次中的投影 | 已有设计 |
| 3 | 分配 `allocation` | 把需求钉到"哪个位、哪个批次、多少量" | **复用 `inventory_reservation`** |
| 4 | 作业任务 `warehouse_task` | **一物一移**的最小执行单元 | `task` 的 1:1 子类型（新增） |
| 5 | 派工包 `task_group` | 一组任务分给一个人/设备（`warehouse_order` 只是它的一个 `group_type`） | 新建（P1 基础版） |
| 6 | 异常 `task_exception` | 短拣/破损/错货/空位 | **新增（P1）** |

**三条最关键的收敛**：

1. **执行单元必须"一 SKU、一源、一目标"**——SAP 的 WT、D365 的 work line、Oracle 的 task 都是这个粒度；多行靠派工包聚合，不靠"任务行"。
2. **派工单元 ≠ 执行单元**——SAP `WO`、D365 `work header` 是分给资源的单位；我们没有它也能跑，但不能把两者合成一个对象。
3. **异常是一等对象**——短拣不是"数量填小一点"，它要带"是否再分配 / 是否调账 / 是否去预留"三个决策。

---

## 1. 五家产品对照

| 维度 | SAP EWM | D365 | Oracle WMS | Manhattan / Blue Yonder |
|---|---|---|---|---|
| 执行单元 | Warehouse Task（WT） | Work line | Task | Task |
| 分组/派工单元 | Warehouse Order（WO） | Work header | Task group / assignment | Assignment / wave |
| 分组规则 | WOCR（作业区/品类/重量体积/最大 WT 数） | Work template + work pool | Task type + resource | Wave/assignment rules |
| 分配结果 | WT 直接带源/目标 bin | Work line 带 from/to location | Task 带 from/to locator | Task 带 from/to |
| 资源模型 | Queue → Resource（人工/设备） | Work pool / work class / user | Task type → 1 人工资源 + 0/1 设备 | Labor management |
| 异常 | 例外代码（pick denial 等） | Work exception（Short pick 三参数） | OSD / adjustment | Exception code |
| 确认 | WT confirmation | Work line complete | Task confirmation | Task confirm |
| 任务类型 | Activity（Pick/Putaway/Internal） | Work type（Pick/Put）+ order type | 系统任务类型（Pick/Putaway/Count/Replenish/MOXfer/MOIssue/Inspection/Staging） | Task type |

---

## 2. SAP EWM：WT / WO / Queue / Resource

**【官/中】结构**

```
Warehouse Request (需求)
   └─ Warehouse Task (WT)：一物、一源 bin、一目标 bin、数量、活动类型
        └─ 按 WOCR 聚合成 Warehouse Order (WO)
             └─ 分配到 Queue → Resource（人/设备）
```

**WOCR（WO 创建规则）的聚合维度**：Activity Area、产品类别、重量/体积上限、最大 WT 数。

**对我们的启示**

| 启示 | 落点 |
|---|---|
| WT 是唯一执行单元，WO 只是分组 | `warehouse_task` 1:1 `task`；分组用 `parent_task_id` |
| WO 绑定 Queue/Resource，任务本身不绑人 | `task.assign_policy/executor_*` 已有；`work_area_id` 做队列 |
| 作业区是聚合与派工的键 | `work_area`（已在主数据规格） |
| 异常码是确认的一部分 | `task_exception` |

**不跟进**：WOCR 的 15 字段排序/包装/目的地过滤（R27 已定）。

---

## 3. D365：Work header / line / template / exception

**【官】**

- Work template = 头 + 行；行是 `Pick`/`Put` 动作序列；每行带 **work class**。
- Work header 由模板的分组规则决定何时新建（最大行数等）；**work pool** 用于分组派工。
- **Short pick 异常有三个参数**：`Item reallocation`（是否再分配）、`Adjust inventory`（是否调账）、`Remove reservations`（是否去预留）。
- 另有"hard cancel"（取消工作），用于卡死单据的兜底。

**对我们的启示**

| D365 | 我们 |
|---|---|
| Work line 一物一源一目标 | `warehouse_task` 同粒度 |
| Work template 的 Pick→Put 序列 | `wave_template.task_split_rule` |
| Work class | `warehouse_task.work_class_id`（P2，可先由 task_kind 代替） |
| Work pool | `work_area` + `executor_candidates`（P1） |
| Short pick 三参数 | `task_exception.resolution` 的枚举来源 |
| Hard cancel | `task` 的 `cancelled` + 审计（已有） |

---

## 4. Oracle WMS / WMS Cloud：Task Type 是策略键

**【官】**

- 系统任务类型：`Pick / Putaway / Cycle Count / Replenish / MOXfer / MOIssue / Inspection / Staging Move`。
- 每个任务类型关联 **1 个人工资源 + 0 或 1 个设备资源**，派工引擎按"有资质的操作员"派任务。
- 波次模板三段：`Allocation Mode → Task Creation Template → Task Type`，且**分配 UOM 必须与任务类型的 UOM 匹配**。
- WMS Cloud 有 `REPLEN-LPN`（整托补货）等具体任务类型。

**对我们的启示**

| Oracle | 我们 |
|---|---|
| Task Type 决定派工资格与策略 | `task.task_kind`（wms_pick/putaway/replenish/move/count/inspection） |
| Task Type → 资源 | `task.executor_candidates` + `work_area` |
| 分配 UOM 与任务类型必须匹配 | `wave_template` 校验：allocation_mode.uom ∈ task_kind 支持集合 |
| 补货是任务类型，不是单据 | `task_kind=wms_replenish`，由缺口触发 |

---

## 5. Manhattan / Blue Yonder：机制层

**【中】**

- 波次 → 任务 → 分配（assignment）；Labor 模块按任务类型/区域实时调配。
- 动态分配策略：小量优先清位、同库位合并、FIFO/FEFO、渠道差异化。
- Agent 化：Wave Coordinator 重排、Labor Agent 调人——**说明"派工"是独立于"任务"的一层**。

**对我们的启示**：`warehouse_order`（派工包）值得保留在 P2；当前用 `parent_task_id + work_area + executor_candidates` 可先跑通。

---

## 6. 收敛出的 8 条设计律

| # | 规律 | 依据 |
|---|---|---|
| L1 | 执行单元一物一源一目标 | SAP WT / D365 line / Oracle task |
| L2 | 派工单元是执行单元的聚合，不合并 | SAP WO / D365 header |
| L3 | 任务必须带源/目标位置，不能只带单据号 | 五家一致 |
| L4 | 确认必须产生库存事务，禁止只改状态 | 五家一致 |
| L5 | 异常是一等对象，且带处理策略 | D365 short pick 三参数 |
| L6 | 任务类型是策略/派工键，不是 UI 标签 | Oracle task type → resource |
| L7 | 补货任务由拣货缺口触发 | Oracle replenish / D365 replen work |
| L8 | 波次只产出任务，不直接动账 | 五家一致 |

---

## 7. 我们的对象模型

### 7.1 ER

```
delivery_line 1 ── 1 wave_line 1 ── N inventory_reservation
                                      │ 1
                                      ▼ N
                               warehouse_task 1 ── 1 task
                                      │ 1
                                      ├── N task_exception
                                      ├── N inventory_transaction（MOVE_OUT / MOVE_IN）
                                      └── N:1 location（from / to）、item、batch、handling_unit

wave 1 ── N wave_line
wave N ── 1 wave_template
warehouse_task N ── 1 work_area（P1）
task N ── 1 task_group（P1；group_type = warehouse_order / pick_batch / count_batch / production_batch / vas_batch）
```

### 7.2 `warehouse_task`（新建，1:1 子类型，P1）

> 主键即 `task_id`，**不重复状态、优先级、执行人**（这些在 `task` 上，避免双写）。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `task_id` | int | 是 | PK + FK → `task.id` |
| `from_location_id` | int | 否 | 源位（盘点任务可空） |
| `to_location_id` | int | 否 | 目标位 |
| `item_id` / `uom_id` | int | 是 | 物料/单位 |
| `qty` / `base_qty` | number | 是 | 计划量（基本单位归一） |
| `stock_status` | string | 是 | 选择快照；移动不改变状态 |
| `batch_id` / `hu_id` / `to_hu_id` | int | 否 | 批次、源容器、目标容器 |
| `wave_id` / `wave_line_id` | int | 否 | 波次来源 |
| `reservation_id` | int | 否 | 分配来源（唯一权威） |
| `work_area_id` | int | 否 | 作业区（派工队列） |

- 唯一键：`task_id`；索引：`(wave_id)`、`(reservation_id)`、`(from_location_id)`、`(work_area_id)`。
- **不落确认结果**：实际量 = 成对事务合计；完成时间/人取 `task.finished_at / executor_assignee`（实现规格 W-01/W-02）。
- **不落路径序号**：`task.group_seq` 表达组内顺序；路径优化（P2）再单独设计（W-03）。
- **快照只读**：`qty / batch_id / stock_status` 创建后不可改（W-06）。
- `task.task_kind` 取值：`wms_pick / wms_putaway / wms_replenish / wms_move / wms_count / wms_inspection / wms_stage / wms_pack`（`wms_load / service_visit / acceptance` P2）。
- **不建** `pick_confirmation` 对象：确认 = `task` 状态迁移 + `inventory_transaction` + 预留核销。

### 7.3 `task_exception`（新建，P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `task_id` | int | 是 | 关联任务 |
| `exception_type` | enum | 是 | short_pick / damage / wrong_item / empty_location / qty_mismatch / hu_mismatch / other |
| `qty_affected` | number | 否 | 影响数量 |
| `resolution` | enum | 是 | reallocate / adjust_inventory / remove_reservation / short_close / return_to_stock |
| `reason_code_id` | int | 否 | 原因码 |
| `note` | string(255) | 否 | 说明 |
| `status` | enum | 是 | active / resolved / cancelled |
| `resolved_by` / `resolved_at` | string / datetime | 否 | 处理留痕 |

- 动作：`resolve`（带 resolution）、`cancel`。
- 状态机：`active → resolved`、`active → cancelled`。

### 7.4 与既有对象的关系裁决

| 议题 | 裁决 | 理由 |
|---|---|---|
| 是否新建 `pick_task` | **否**，用 `task` + `warehouse_task` 子类型 | 避免与通用任务引擎双轨 |
| 是否新建 `pick_confirmation` | **否** | 确认是动作，不是实体（L4） |
| 是否新建 `allocation` | **否**，复用 `inventory_reservation` | 分配=预留，已定 |
| 是否建 `warehouse_order` | **不建**；用泛化的 `task_group`（`group_type=warehouse_order`） | L2：分组对象应泛化，避免每类任务各造一个包 |
| `task_group` 是否就是 `task` | **不是**；组本身不可执行、无物理字段 | 组是"分配与进度"单位，任务是"执行"单位 |
| `parent_task_id` 是否替代 `group_id` | **不能**；两者语义不同 | 父子是拆分关系，group 是并列关系 |
| `work_order` 是否就是 `task_group` | **不是** | 工单是业务聚合（BOM/成本/交期），派工包是临时执行聚合 |
| 任务是否带多行 | **否**，一任务一移 | L1 |
| 任务类型放哪 | `task.task_kind`（唯一） | 防止 task_kind/action 双写 |
| `warehouse_id` 是否落列 | **不落**，经 `work_area` 或库位树取 | 避免派生列漂移 |

### 7.5 `task` / `task_group` / `parent_task_id` / `workflow_run` 四者分工

| 概念 | 回答什么 | 能否执行 | 状态归属 | 典型用法 |
|---|---|---|---|---|
| `task` | 一件要执行的事 | 是 | 自己 | 拣货、审批、自动化动作 |
| `warehouse_task` | 这次执行搬什么、从哪到哪 | 依附 `task` | 不持有 | 一物一移 |
| `task_group` | 把这批任务打包给谁 | 否 | 组自己（分配生命周期） | 派工包、拣货批次、生产派工、VAS 批次 |
| `parent_task_id` | 一个任务拆成几步 | 是（父子都是任务） | 各自 | 大任务拆子任务 |
| `workflow_run` | 跨任务的流程编排 | 否 | 流程运行 | 审批流、SOP |

**四条规则**

1. 组只做"分配 / 排序 / 进度"，**不产生库存事务**。
2. 组状态显式（released/assigned/in_progress/completed/cancelled），进度**读时聚合**，不落 `completed_count`（SOT）。
3. 任务执行人优先级：`task.executor_assignee` > `group.executor_assignee`。
4. `group_type` 决定允许的任务类型：`warehouse_order → wms_*`、`production_dispatch → production_*`、`vas_batch → vas_operation`。

### 7.6 `task_group`（新建，P1 基础版）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `group_no` | string(30) | 是 | 唯一 |
| `group_type` | enum | 是 | warehouse_order / pick_batch / count_batch / production_dispatch / vas_batch |
| `title` | string(100) | 否 | 描述 |
| `status` | enum | 是 | draft / released / assigned / in_progress / completed / cancelled |
| `priority` | int | 否 | 组级优先级 |
| `work_area_id` | int | 否 | 派工队列 |
| `executor_type` / `executor_assignee` / `executor_candidates` | string | 否 | 组级执行人（任务可覆盖） |
| `planned_start_at` | datetime | 否 | 计划开始 |
| `parent_group_id` | int | 否 | 组嵌套 |
| `org_id` | int | 是 | 组织域 |
| `doc_ref_type` / `doc_ref_id` | string / int | 否 | 来源单据弱引用 |

- 唯一键：`group_no`；索引：`(group_type, status)`、`(work_area_id, status)`、`(executor_assignee, status)`。
- 动作：`release` / `assign` / `start` / `complete` / `cancel`。
- 不存 `completed_count` / `total_count`，一律读时聚合。

### 7.7 与生产作业对象的边界（`work_order` / `work_order_operation`）

**先回答：已存在，且不在本次重建范围内。** 平台已有 `work_order`（含 `order_type=production/vas`）、`work_order_operation`（工序：`seq / resource_group / setup/run/teardown / count_point / qty_confirmed / status`）、`work_order_component`（用料）、`work_definition`（工艺路线 + 用料 + 产出）。

**五层分工**

| 层 | 对象 | 回答什么 | 状态归属 |
|---|---|---|---|
| 业务 | `work_order` | 做什么、多少、何时交（BOM/成本/交期） | `work_order.status` |
| 计划 | `work_order_operation` | 按什么顺序、用哪个资源组、报工多少 | `operation.status` |
| 执行 | `task` | 这一次谁做、何时做、结果如何 | `task.status` |
| 物理 | `warehouse_task` | 仅当这次执行产生库位移动 | 不持有 |
| 派工 | `task_group` | 把这批任务临时打包给一个人/班组 | `task_group.status` |

**六条边界规则**

1. **工单不是派工包**：不建"每工单一个 `task_group`"；工单是业务聚合，派工包是执行期的临时聚合。
2. **工序不是任务**：一个工序可产生 N 个任务（备料、加工、质检、搬运）；任务通过 `doc_ref_type='work_order_operation'` 指向工序。
3. **生产任务不产生 MOVE**：领料走 `ISSUE_TO_WO`，完工走 `RCV_WO`；只有"线边补料/库内搬运"才挂 `warehouse_task`。
4. **任务完成回写工序累计**：`operation.qty_confirmed` 是累计值；任务明细必须可重算（见下方缺口）。
5. **VAS 同构**：`order_type=vas` → 工序即服务步骤 → `task_kind=vas_operation`；组套/拆套的物理移动挂 `warehouse_task`。
6. **`production_dispatch` 是派工包类型，不是工单类型**：它按班组/设备/班次聚合，可跨工单。

**一个必须记录的缺口**

`work_order_operation` 目前只有 `qty_confirmed`，**没有 `qty_good / qty_scrapped`**。若任务引擎接管生产报工，则：

- 任务不存数量 → 无法重算工序累计（违反 SOT 的"可重算"要求）；
- 任务存数量 → 需要类型化字段，不能塞 `outputs` JSON。

**裁决**：本期（WMS P0/P1）**不改生产执行**——任务只做编排与引用，报工仍由工序动作完成；`production_task`（1:1 扩展，含 `operation_id / qty_good / qty_scrapped / resource_id`）列为 **P2**，与 MES 深化同批做。这样避免在 WMS 项目里顺手改坏生产域。

### 7.8 delivery 与 task / warehouse_task / work_order

**三条链路**

| 链路 | 路径 | 性质 |
|---|---|---|
| 履行链 | `delivery_line → wave_line → inventory_reservation → warehouse_task` | 必然，出库主链 |
| 生产链 | 见下方三类 | 按需 |
| 状态链 | `task` 完成 → 不改 `delivery.status`；`stage/ship` 动作才改 | 单向 |

**delivery 上的三类 WO 作业**

| 类型 | 谁驱动 | 链接方式 |
|---|---|---|
| MTO（按单生产） | 销售订单行 → WO | `source_demand_type=sales_order_line`；计划钉住走 `demand_trace_links`，执行消耗走 `doc_flow_edges` |
| VAS / 组套 / 拆套 | delivery 行 → `work_order(order_type=vas)` | `source_demand_type` 增 `delivery_line`（P1）；完工 `RCV_WO` 后才可为 delivery 分配 |
| 返工 | 退货 delivery → `order_type=repair` WO | 同上，`source_demand_type=delivery_line` |

**四条硬约束**

1. **delivery 不存 `work_order_id`**：一律走 `demand_trace_links`（计划）与 `doc_flow_edges`（执行），避免第二套外键。
2. **VAS 不是仓库任务**：`task_kind` 不设 `wms_vas`；VAS 是 `work_order_operation`，只有其物理移动才挂 `warehouse_task`。
3. **任务不驱动 delivery 状态**：`stage` 写 `staged_at`、`ship` 写 `shipped_at`；任务只报进度。
4. **一个 delivery 可跨多个 wave**：`wave_line` 引用 `delivery_line`，部分发运天然支持。

**任务类型补充**：`wms_pack`（P1）、`wms_load`（P2）。

### 7.9 验收与上门服务（已有承载，任务只做执行）

**先回答：有，而且已经在平台里。**

| 场景 | 承载对象 | 任务 | 动库存？ |
|---|---|---|---|
| 到货签收（POD） | `delivery.pod_ref / pod_received_at`；`delivery_line` 签收差异；`document_type.requires_pod` | 不建独立任务；签收是单据动作 | 否 |
| 安装 / 投运验收 | `equipment_installation.commission_result`（PASS/CONDITIONAL/FAIL）、`commissioned_at`、`work_order_id` | `task_kind=acceptance`（P2） | 否 |
| 质量验收 / 来料检验 | `inspection / inspection_plan / inspection_line` | `wms_inspection` | 可能（状态转移 `STS_*`） |
| 上门服务 / 维修 / 保养 | `service_request` → `work_order(order_type=service/repair/install/maintenance)` → `work_order_operation` | `task_kind=service_visit`（P2） | 备件 `ISSUE_TO_WO` |
| 送货上门 | `fulfillment_order.fulfillment_type=onsite` / `delivery_mode=onsite` | `wms_pick/stage/ship` + POD | 是（出库事务） |

**关键证据**：`work_order_operations` 的表注释原文就是"工单内部作业步骤（**生产工序 / 上门服务步骤统一命名**；多次上门 / 多道处置）"——平台已经统一了这两类作业步骤，不需要再建"上门服务"对象。

**五条硬约束**

1. **不建 `acceptance` 对象**：验收结论落在被验收单据上（`equipment_installation` / `delivery` / `inspection` / `service_request`），避免"验收单"与"被验收单据"双真相。
2. **不建 `service_visit` 对象**：多次上门 = 多张 `work_order`，每次的步骤是 `work_order_operation`。
3. **任务只做执行与留痕**：验收结论、POD、检验结果写各自单据；任务不复制结论。
4. **上门任务不产生 MOVE**：备件消耗走 `ISSUE_TO_WO`；只有仓内备件搬运才挂 `warehouse_task`。
5. **`service_dispatch` 只是派工包类型**（P2）：按工程师/日期/路线聚合任务，不替代工单。

---

## 8. 状态机与短拣处理

### 8.1 任务状态（复用 `task`）

```
pending → ready → claimed → in_progress → done
                                  ├→ failed
                                  ├→ blocked（等补货/等审批）
                                  └→ cancelled
```

`done` 允许 `qty_actual < qty_required`（短拣结案），但必须存在 `task_exception`。

### 8.2 短拣四分支（对齐 D365 三参数）

| resolution | 动作 | 账务 |
|---|---|---|
| `reallocate` | 释放剩余预留，在别的位建新任务 | 无 |
| `adjust_inventory` | 按实盘调账，预留同步缩减 | 生成盘盈亏事务 |
| `remove_reservation` | 取消剩余预留，需求回未分配 | 无 |
| `short_close` | 任务按实拣量结案，需求转欠交 | 无 |
| `return_to_stock` | 已拣部分退回 | 反向移动 |

---

## 9. 出库拣货时序

```
1 波次释放        wave: released
2 分配            inventory_reservation（钉位/批次/量）
3 建任务          task(kind=wms_pick) + warehouse_task（一物一移）
4 派工            claim（work_area / executor_candidates）
5 拣货确认        MOVE_OUT + MOVE_IN（只换位，不出账）
6 异常            有缺口 → task_exception → 四分支之一
7 补货            缺口触发 wms_replenish（L7）
8 集货/复核       wms_stage（可选）
9 发运            ISSUE_TO_SHIP（此刻才出账）
```

**边界**：第 5 步只做库位移动；第 9 步才减库存。这与"拣货≠发运"的两步口径一致。

### 9.1 事务映射：不是所有 task 都是"库位间移动"

| task_kind | 位置变化 | 事务 | 说明 |
|---|---|---|---|
| `wms_putaway` | 收货位 → 存储位 | `MOVE_OUT` + `MOVE_IN` | 同组织、同量、同状态 |
| `wms_pick` | 存储位 → 集货/打包位 | `MOVE_OUT` + `MOVE_IN` | 只换位，不出账 |
| `wms_replenish` | 储备位 → 拣货面 | `MOVE_OUT` + `MOVE_IN` | 同上 |
| `wms_move` | 任意位 → 任意位 | `MOVE_OUT` + `MOVE_IN` | 库内移位 |
| `wms_stage` | 打包位 → 月台 | `MOVE_OUT` + `MOVE_IN` | 发运前暂存 |
| `wms_count` | 不变 | 无（有差异才 `ADJ_IN/ADJ_OUT`） | 盘点是"量"的变化 |
| `wms_inspection` | 不变 | `STS_OUT` + `STS_IN` | 同库位改状态 |
| 发运（非 task） | 位 → 外部 | `ISSUE_TO_SHIP` | 出账 |
| 收货（非 task） | 外部 → 位 | `RCV_PO / RCV_TO` | 入账 |
| 生产领料/完工（非 task） | 位 ↔ 工单 | `ISSUE_TO_WO / RCV_WO` | 进/出 WIP |

**四条判定规则**

1. **同组织 + 同数量 + 同状态 + 同库存段** → 一对 `MOVE_OUT/MOVE_IN`，共享 `transfer_group_id`。
2. **状态变、段不变** → `STS_OUT/STS_IN`（同库位）；**段变** → 段转移事务。
3. **跨组织** → 不走 MOVE，走 `transfer_order`（在途 + 两段事务）。
4. **跨越库存边界**（收/发/领料/完工）→ 各自事务类型，不是库位移动。

**一个任务 vs 多条分录**：业务上"一次移动"，账上可能产生 N 对分录（HU 内含多物料/多批次）。任务是执行单元，分录是数量单元，不要求 1:1。

---

## 10. 分期

| 期 | 内容 |
|---|---|
| P0 | 沿用 `task` 跑通"波次→任务→确认→移动"；先不加子类型字段，用 `inputs` 临时承载（仅过渡） |
| P1 | `warehouse_task` 子类型 + `task_exception` + `task_group` 基础版 + `work_area_id` + `wms_pack` + 短拣四分支 |
| P2 | `work_class`、`wms_load`、`service_visit`、`acceptance`、`service_dispatch` 派工、批量/集群拣货、路径优化、WOCR 式分组规则；`production_task` 扩展（接管生产报工） |

> P0 的 `inputs` 承载是**过渡态**，必须在 P1 迁到类型化字段（JSON 不得承载核心事实）。

---

## 11. 开放问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 一个预留是否允许拆成多个任务 | 允许（部分拣），`qty_actual` 累加 |
| Q2 | 短拣是否自动触发补货任务 | 是，但需阈值（避免抖动） |
| Q3 | 批量拣货的容器归属 | 用 `to_hu_id`（拣货车/周转箱） |
| Q4 | 派工包何时必须引入 | 当出现"一人多任务排序/路径"需求时 |

---

## Sources

- [Control warehouse work by using work templates and location directives – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/control-warehouse-location-directives)
- [Set up a work template for purchase orders（Pick/Put + work class）– Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/tasks/set-up-work-template-purchase-orders)
- [Flexible warehouse-level dimension reservation（Short pick 三参数）– Microsoft Learn](https://learn.microsoft.com/fil-ph/dynamics365/supply-chain/warehousing/flexible-warehouse-level-dimension-reservation)
- [Cancel warehouse work for exception handling – Microsoft Learn](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/cancel-warehouse-work)
- [Define Task Types（系统任务类型与资源绑定）– Oracle WMS Implementation Guide](http://docs.oracle.com/cd/E26401_01/doc.122/e48828/T210618T211203.htm)
- [Creating Wave Templates（Allocation Mode → Task Creation → Task Type）– Oracle WMS Cloud](https://docs.oracle.com/en/cloud/saas/warehouse-management/20d/owmol/user/topics/creating_wave_templates.html)
- [Task type 列表（REPLEN-LPN 等）– Oracle WMS Cloud](http://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/optional-step-additional-configuration-parameters.html)
- [SAP EWM：WO 自动分配依赖 queue / resource / activity area / WOCR](https://www.sapewmhelp.com/?question=warehouse-order-not-assigned-to-resource-automatically-in-sap-ewm-what-could-be-the-reason)
- [SAP EWM：WT 由 WOCR 聚合为 WO（作业区/品类/重量体积/最大 WT 数）](https://okgood0412.tistory.com/m/404)
- [Manhattan – Agentic Warehouse（Wave Coordinator / Labor Agent）](https://www.manh.com/our-insights/resources/demo-series/inside-the-agentic-warehouse)
