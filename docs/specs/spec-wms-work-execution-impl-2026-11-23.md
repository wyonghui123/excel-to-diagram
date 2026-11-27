# 作业层实现规格：任务 / 派工包 / 波次 / 物理移动

> 范围：**作业层**（`task` 改造、`warehouse_task`、`task_exception`、`task_group`、`wave`、事务映射）。
> 不含：主数据（见 [主数据实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)）、生产/服务域改造（P2）。
> 架构前提：[作业层统一对象模型](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-unified-model-2026-11-23.md)；头部校准：[执行模型研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-leaders-2026-11-23.md)。
> HU 移库专项：[HU Move 研究与设计](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-move-2026-11-23.md)（移库扇出规则以此为准）；替代架构：[HU 作为库存载体](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-as-stock-carrier-2026-11-24.md)。
> 资产作业：[资产相关作业研究与设计](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-operations-2026-11-24.md)（资产不写库存事务）。
> 异常与案例：[作业异常与 Case 关系研究](file:///d:/filework/excel-to-diagram/docs/specs/research-task-exception-case-2026-11-24.md)（异常不写账、案头不写账、动作执行器过账）。
> 本文是作业层的**实现口径**；与旧文档冲突时以本文为准。

---

## 0. 不可协商的前提

1. **一个执行引擎**：所有作业都是 `task`，不建 `pick_task` / `move_task` / `pack_task`。
2. **`task.type` 不动**：它是 UI 业务分类（story/automation）；新增 `task.task_kind` 表达作业动作。
3. **物理事实才建子类型**：只有"源位/目标位/物料/数量"这类核心事实进 `warehouse_task`，其余不建。
4. **执行是事件**：每次确认必须产生事务或结果行；禁止只改累计字段。
5. **分组不产生事务**：`task_group` / `wave` 只做分配与聚合。
6. **快照与派生必须显式声明**：不得把"创建时的选择快照"或"读时聚合"伪装成事实字段。
7. **装卸不是任务**：装车/卸车是月台活动（`transport_handover`），不建 `task_kind`、不写库存事务。

---

## 1. 单一事实矩阵

| # | 事实 | 唯一权威 | 投影/派生 | 禁止 | 校验 |
|---|---|---|---|---|---|
| SOT-E1 | 任务状态 | `task.status` | 无 | 子类型表再存 status | 只经动作迁移 |
| SOT-E2 | 任务动作类型 | `task.task_kind` | 无 | 复用 `task.type` | 枚举受控 |
| SOT-E3 | 派工分组 | `task.group_id` | 组进度读时聚合 | 子类型表另存 group | 组存在性 |
| SOT-E4 | 物理移动事实 | `warehouse_task` | 无 | 放 `task.inputs` JSON | 仅移动类 |
| SOT-E5 | 移动数量 | `inventory_transaction` | `inventory_balance` | 直接改余额 | 重算零差异 |
| SOT-E6 | 分配结果 | `inventory_reservation` | `wave_line` 不存已分配量 | 加 `allocated_qty` | 预留合计 |
| SOT-E7 | 异常 | `task_exception` | 无 | 用备注字段代替 | 类型+处置 |
| SOT-E8 | 波次需求 | `wave_line.qty_requested` | 分配量取预留 | 波次行存分配量 | 需求=来源行 |
| SOT-E9 | 生产报工 | `production_task`（P2） | `operation.qty_confirmed` | 直接改累计 | 三量可重算 |
| SOT-E10 | 检验结果 | `measurement_record` | 检验结论 | 任务复制结果 | 回链检验行 |
| SOT-E11 | 验收结论 | 被验收单据 | 无 | 建验收单 | 唯一落点 |
| SOT-E12 | 单据状态 | 各单据自身 | 无 | 任务回写单据状态 | 动作驱动 |
| SOT-E13 | 任务确认数量 | `inventory_transaction` | 任务"实际量"= 事务合计 | `warehouse_task.confirmed_qty` | 重算 |
| SOT-E14 | 任务行为 | `task_kind_profile`（配置） | 无 | service 内 `if kind in [...]` | 创建时校验 |
| SOT-E15 | 来源归属 | 波次任务经预留；非波次任务用 `doc_ref` | 无 | 两者同时写 | 互斥校验 |
| SOT-E16 | 异常是否已升级 | `task_exception.case_id` | 案详情"来源异常" | 案侧存异常清单或 `case_link` 重复承载 | 双向一致 |
| SOT-E17 | 任务作业区 | `warehouse_task.work_area_id` | `task_group.work_area_id` 仅队列默认 | 创建任务时不复制组值 | 组级只做派工 |
| SOT-E18 | 作业区语义 | 派工区 | 源/目标所属区由 location 派生 | 不落"源区/目标区"列 | 同仓校验（EX-23） |
| SOT-E19 | 装卸交接实际值（车牌/封条/司机/门/起止） | `transport_handover` | 无 | 写进 `shipment.remark` 或任务备注 | EX-27/29 |
| SOT-E20 | 趟次与停靠顺序 | `task_group(transport_trip)` + `task.group_seq` | 无 | 建 stop 表 | EX-05/EX-26 |
| SOT-E21 | 装卸的库存后果 | 收货/发运动作产生的事务 | 交接不产账 | 在 `transport_handover` 写事务 | EX-31 |
| SOT-E22 | 自有运力资源 | `resource`（vehicle / person+driver / external+party） | 无 | 新建 vehicle/driver 表 | EX-29 |
| SOT-E23 | HU 跨库位移动 | `inventory_transaction` 数量对（按 HU 内容展开）+ `hu_transaction(move)` 单事件 | `handling_unit.location_id` 仅物理位置投影 | 只写 HU 事件而漏数量对（同库位拆并除外） | 余额由事务重算；HU 内容与余额同库位 |
| SOT-E24 | 库存占用量 | `inventory_reservation` 合计 | `inventory_balance.qty_reserved` 投影 | 作业层直接写/改余额占用列 | 预留合计 = 投影，差异告警 |
| SOT-E25 | 倒冲时点（P2） | `work_definition_item_requirement.flushing_principle` | `supply_type` 只决定推/拉 | 在任务/服务里另写一套时点 | 仅 `pull` 生效；前置为线边移动任务 |
| SOT-E26 | 包装层级（P2） | `pack_spec_line`（主数据：层级×数量×容器） | `item_uom_conversions` 只做交易单位换算 | 用 UOM 换算替代装箱层级，或反之 | 同一"几件一箱"不得双源 |
| SOT-E27 | 幂等键分层 | `task.origin_key`（创建）/ `client_token`（确认）/ `source_event_key`（过账） | 无 | 三层互相替代 | 各自唯一，不复用 |
| SOT-E28 | 交接历史快照 | `transport_handover.actual_*_id` | 车牌/司机姓名/封条号快照仅供展示 | 用快照反查资源或对账 | 快照不参与关联 |
| SOT-E29 | 工艺参数规格（P2） | `process_instruction`（`direction='collect'`，按 `parameter_code` 定位） | 报工时把 `spec_min/max` 快照进 `measurement_record` | 在 `measuring_point` / `inspection_characteristic` 另立一套工艺规格 | 同一参数编码单源；规格快照只读 |
| SOT-E30 | 工艺参数采集值（P2） | `measurement_record`（`subject_type='WORK_ORDER'`、`source='WORK_ORDER'`、`source_ref='work_order_operation:<id>'`） | 无 | 在任务/报工表另存参数值 | 回链报工操作；撤销走 `is_reversed` |
| SOT-E31 | 参数合规判定（P2） | 读时派生（`value_num` 对比快照 `spec_min/max`） | 无 | 落 `in_range` 列或让任务复制结论 | 冲销行不参与派生 |

---

## 2. 对象定义

### 2.1 `task` 改造（不新建表）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `task_kind` | string(40) | 否 | 作业动作；为空表示非作业类任务（审批/自动化） |
| `group_id` | integer | 否 | 派工包；`task_group.id` |
| `group_seq` | integer | 否 | 组内顺序 |

**`task_kind` 枚举**

| 类别 | 值 |
|---|---|
| 移动 | `wms_pick` / `wms_putaway` / `wms_replenish` / `wms_move` / `wms_stage` |
| 处理 | `wms_pack` / `production_operation` / `vas_operation` |
| 校验 | `wms_inspection` / `wms_count` / `acceptance` |
| 采集 | `data_collection` |
| P2 | `service_visit` |

**索引**：`(task_kind, status)`、`(group_id, group_seq)`。

**约束**：`task_kind` 为移动类时必须存在 `warehouse_task`；非移动类必须不存在 `warehouse_task`。

**装卸不是任务**：装车/卸车属于月台活动，见 §2.8 `transport_handover`；禁止新增 `wms_load` / `wms_unload` 任务类型。依据：[运输执行厂商研究](file:///d:/filework/excel-to-diagram/docs/specs/research-transport-execution-vendors-2026-11-24.md)（D365 / Manhattan / Blue Yonder / Körber 一致）。

### 2.2 `warehouse_task`（新建，P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `task_id` | integer | 是 | PK，1:1 指向 `task` |
| `work_area_id` | integer | 否 | 作业区（派工/策略） |
| `from_location_id` | integer | 是 | 源库位 |
| `to_location_id` | integer | 是 | 目标库位；必须 ≠ 源位 |
| `item_id` | integer | 是 | 物料 |
| `uom_id` | integer | 是 | 单位 |
| `qty` | number | 是 | 计划数量，> 0 |
| `base_qty` | number | 是 | 基本单位数量，> 0 |
| `batch_id` | integer | 否 | 批次 |
| `stock_status` | string(20) | 是 | 默认 `unrestricted`；移动不改变状态 |
| `hu_id` | integer | 否 | 搬运容器；为空表示散货 |
| `reservation_id` | integer | 否 | 分配来源 |
| `wave_id` | integer | 否 | 波次 |
| `wave_line_id` | integer | 否 | 波次行 |
| `created_at` | datetime | 是 | 创建时间 |

- 唯一键：`task_id`。
- 索引：`(wave_id)`、`(wave_line_id)`、`(reservation_id)`、`(from_location_id)`、`(to_location_id)`、`(hu_id)`、`(work_area_id)`。
- `work_area_id` 非空时必须与 `from/to_location_id` 沿父链派生的仓库一致（EX-23）；值 = **派工区**，源/目标所属区由库位派生、不落列（SOT-E18）。
- **不存**：`status`（在 `task`）、`warehouse_id`（由库位树推导）、`org_id`（由库位/预留推导）、`from/to` 冗余名称。
- **不存确认结果**：实际数量 = 成对事务的合计；完成时间/人取 `task.finished_at / executor_assignee`。
- **快照字段**（只读，创建后不可改，确认时须与预留/事务一致）：`qty / batch_id / stock_status`；不一致时任务失败，不回写快照。
- `wave_id / wave_line_id` 是**执行定位副本**（创建时写入，只读）；波次归属的唯一权威是 `inventory_reservation.wave_line_id`（SOT-E6）。

### 2.3 `task_exception`（新建，P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 代理主键（供 `case.source_object_type='task_exception'` 多态引用） |
| `task_id` | integer | 是 | 关联任务 |
| `seq` | integer | 是 | 任务内序号 |
| `exception_type` | string(30) | 是 | short_pick / damage / wrong_item / empty_location / qty_mismatch / hu_mismatch / other |
| `status` | string(20) | 是 | open / escalated / resolved / cancelled；默认 open |
| `expected_qty` | number | 否 | 期望数量（不可变诊断快照） |
| `actual_qty` | number | 否 | 实际数量（不可变诊断快照） |
| `reason_code` | string(40) | 否 | 受控原因码；`value_help → reason_code`（共享字典，禁止另立码表） |
| `resolution` | string(30) | 否 | reallocate / adjust / reserve_release / return_to_stock / manual_review / escalate_case；**关闭前必填**（EX-C8） |
| `case_id` | integer | 否 | 升级目标案；`resolution='escalate_case'` 时必填，且状态必须为 `escalated`（EX-C1/C2） |
| `resolved_by` | string(200) | 否 | 处置人 |
| `resolved_at` | datetime | 否 | 处置时间 |
| `attachment_ref` | string(255) | 否 | 照片/附件引用 |
| `note` | string(255) | 否 | 备注 |
| `created_at` | datetime | 是 | 创建时间 |

- 唯一键：`(task_id, seq)`；主键：`id`；索引：`(exception_type, status)`、`(case_id)`。
- 短拣必须同时写：`task_exception(resolution)` + 实际量事务 + 预留核销/再分配。
- `expected_qty / actual_qty` 是**不可变诊断快照**（记录发生时的值），不参与对账；对账以事务为准。
- **异常不是案例**：只有命中升级条件（见异常与 Case 研究 §5）才建 `case`；现场可闭环的异常不建案。
- **异常不直接写账**：数量后果由任务自身事务承担；升级后由 `case_action` 的领域执行器过账，事务回链 `case_action`（EX-C6）。

### 2.4 `task_group`（新建，P1 基础版）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `group_no` | string(30) | 是 | 唯一 |
| `group_type` | string(30) | 是 | warehouse_order / pick_batch / count_batch / production_dispatch / vas_batch / transport_trip / load_batch（P2：service_dispatch） |
| `title` | string(100) | 否 | 描述 |
| `status` | string(20) | 是 | draft / released / assigned / in_progress / closed / cancelled |
| `priority` | integer | 否 | 组级优先级 |
| `work_area_id` | integer | 否 | 派工队列 |
| `executor_type` | string(20) | 否 | user / team / device |
| `executor_assignee` | string(200) | 否 | 组级执行人 |
| `executor_candidates` | string(500) | 否 | 候选（逗号分隔） |
| `executor_resource_id` | integer | 否 | 趟次/批次级资源（车辆或司机），`resource` 弱引用 |
| `planned_start_at` | datetime | 否 | 计划开始 |
| `released_at` | datetime | 否 | 发布 |
| `closed_at` | datetime | 否 | 关闭 |
| `parent_group_id` | integer | 否 | 组嵌套 |
| `org_id` | integer | 是 | 组织域 |
| `doc_ref_type` | string(50) | 否 | 来源单据类型 |
| `doc_ref_id` | integer | 否 | 来源单据 |
| `remark` | string(255) | 否 | 备注 |
| `created_by` / `created_at` / `updated_at` | — | — | 审计 |

- 唯一键：`group_no`；索引：`(group_type, status)`、`(work_area_id, status)`、`(executor_assignee, status)`。
- **不存** `total_count / completed_count`：一律读时聚合。
- **`closed` 是"派工关闭"**（调度员收口），不代表所有任务已完成；任务进度另由视图聚合。
- 执行人继承：组上的 `executor_*` 是默认值，任务上的执行人是覆盖值；**不在创建时复制**。
- `work_area_id` 非空时必须是 `org_id` 可见范围内的单仓作业区（EX-24）：作业区只做派工队列，不承载组织归属，也不写事务；组上的值**不复制**到任务（SOT-E17）。
- 状态机：`draft → released → assigned → in_progress → closed`；任意非终态 → `cancelled`。
- 动作：`release / assign / start / close / cancel`。
- `group_type='transport_trip'` 表示自有运力一趟多停靠：停靠顺序用子任务 `task.group_seq`，**不建 stop 表**；`executor_resource_id` 存车辆或司机资源。`load_batch` 表示外协装车批次。

### 2.5 `wave` / `wave_line`（新建，P1）

**`wave`**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `wave_no` | string(30) | 是 | 唯一 |
| `status` | string(20) | 是 | draft / released / in_progress / closed / cancelled |
| `strategy_sequence_id` | integer | 否 | 分配策略序列 |
| `planned_start_at` | datetime | 否 | 计划开始 |
| `released_at` / `closed_at` | datetime | 否 | 发布/关闭 |
| `org_id` | integer | 是 | 组织 |
| `remark` | string(255) | 否 | 备注 |

**`wave_line`**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `wave_id` | integer | 是 | 波次 |
| `line_no` | integer | 是 | 行号 |
| `demand_object_type` | string(50) | 是 | delivery_line / sales_order_line / transfer_order_line |
| `demand_object_id` | integer | 是 | 需求单据 |
| `demand_line_id` | integer | 是 | 需求行 |
| `item_id` | integer | 是 | 物料 |
| `qty_requested` | number | 是 | 需求数量 |

- 唯一键：`(wave_id, line_no)`；索引：`(demand_object_type, demand_object_id)`、`(item_id)`。
- **不存** `qty_allocated` / `status` / `reservation_group_key`：分配结果与波次归属的唯一落点是 `inventory_reservation.wave_line_id`（TS-2），链路 `wave_line → reservation(wave_line_id) → task(reservation_id) → warehouse_task`。
- `qty_requested` 是**波次拆分决策**（可小于来源行未分配量），不是来源行数量的副本；发布后只读，且必须 ≤ 来源行未分配量。
- `item_id` 是拆分时的物料快照（供查询/索引），来源行的物料仍是权威；二者不一致视为数据错误，不静默修正。
- 波次动作：`release / allocate / close / cancel`；**allocate 只写预留与任务，不写事务、不改 wave 状态**（分配进度读时聚合）。

### 2.6 `production_task`（P2 草案，暂不建表）

| 字段 | 说明 |
|---|---|
| `task_id` | PK |
| `operation_id` | `work_order_operation` |
| `qty_good` / `qty_rejected` / `qty_scrapped` | 三量分开 |
| `scrap_reason_code` | 报废原因（受控） |
| `disposition` | scrap / rework / reverse_to_ready |
| `resource_id` | 设备/工位 |
| `work_center_id` | P2：引用 `work_center`（plant 级）承载产能/成本归属；为空表示不指定 |
| `inspection_id` | 检验单回链（可空） |

> 建表前置：确认 `work_order_operation.qty_confirmed` 改为由本表聚合的投影，并补 `qty_scrapped` 语义。**本期不做**。

### 2.7 不动的对象与禁区

| 对象/字段 | 规则 |
|---|---|
| `task.type` | 不改语义 |
| `task.inputs/outputs` | 不得承载核心物理事实；P0 过渡后必须迁移 |
| `delivery.allocated_qty` | 禁止新增 |
| `delivery.work_order_id` | 禁止新增；走 `demand_trace_links` / `doc_flow_edges` |
| `wave_line.allocated_qty` | 禁止新增 |
| `task_group.completed_count` | 禁止新增 |

### 2.8 `transport_handover`（新建；P1 建表，P2 启用）

**定位**：月台装卸活动的事实记录。**不是任务**，不产生 `warehouse_task`，不写库存事务。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `doc_ref_type` | string(50) | 是 | shipment / delivery / transfer_order |
| `doc_ref_id` | integer | 是 | 运输单据 |
| `handover_type` | string(20) | 是 | load / unload / return |
| `seq` | integer | 是 | 单据内序号 |
| `appointment_id` | integer | 否 | 月台预约（P2）；为空表示无预约到场 |
| `actual_dock_resource_id` | integer | 否 | 实际使用的门，`resource_kind='facility'`、`role='dock_door'` |
| `actual_carrier_party_id` | integer | 否 | 实际承运商；与 FO 计划承运商不一致时 `discrepancy_code` 必填 |
| `actual_vehicle_resource_id` | integer | 否 | 实际车辆，`resource_kind='vehicle'` |
| `actual_trailer_resource_id` | integer | 否 | 实际挂车/厢，`resource_kind='vehicle'` |
| `actual_driver_resource_id` | integer | 否 | 实际司机，`resource_kind='person'`、`role='driver'` |
| `plate_no` | string(20) | 否 | 车牌快照 |
| `driver_name` | string(80) | 否 | 司机姓名快照 |
| `seal_no` | string(40) | 否 | 封条号 |
| `actual_start_at` | datetime | 是 | 实际开始 |
| `actual_end_at` | datetime | 否 | 实际结束 |
| `handover_by` | string(200) | 否 | 我方交接人 |
| `signature_ref` | string(255) | 否 | 签字/照片引用 |
| `attachment_ref` | string(255) | 否 | 附件 |
| `discrepancy_code` | string(40) | 否 | `value_help → reason_code`（scope=transport） |
| `note` | string(255) | 否 | 备注 |
| `created_at` | datetime | 是 | 创建时间 |

- 唯一键：`(doc_ref_type, doc_ref_id, handover_type, seq)`；索引：`(doc_ref_type, doc_ref_id)`、`(actual_vehicle_resource_id)`、`(actual_dock_resource_id)`、`(actual_start_at)`。
- **不写库存账、不建任务、不改单据状态**（SOT-E19/E21）。
- 库存后果由收货/发运动作承担：入库 `RECEIPT`、出库 `ISSUE`、调拨 `TRANSFER`。
- 交接实际值（车牌/封条/司机/门/时间）的唯一权威在此；`shipment/delivery` 上的 `carrier_name / waybill_no / tracking_no` 是单据值，两者不互相复制。
- `discrepancy_code` 只做现场记录；需要调账时走收货/发货差异单或 `case_action`。
- 无预约到场（blind arrival）允许，`appointment_id` 为空；是否强制预约由仓参数控制。

---

## 3. 关系与基数

| 关系 | 基数 | 实现 |
|---|---|---|
| `task_group → task` | 1:N | `task.group_id` |
| `task → warehouse_task` | 1:0..1 | `warehouse_task.task_id` |
| `task → task_exception` | 1:N | `task_exception.task_id` |
| `task_exception → case` | N:0..1 | `task_exception.case_id`（升级后回填；案侧不存异常清单） |
| `wave → wave_line` | 1:N | `wave_line.wave_id` |
| `wave_line → task` | 1:N | 经 `inventory_reservation.wave_line_id`（TS-2；`wave_line` 不存分组键） |
| `delivery_line → wave_line` | 1:N | `demand_object_type/id/line_id` |
| `warehouse_task → location` | N:1 ×2 | `from_location_id` / `to_location_id` |
| `warehouse_task → handling_unit` | N:0..1 | `hu_id` |
| `warehouse_task → inventory_reservation` | N:0..1 | `reservation_id` |
| `work_area → work_area_locations` | 1:N | `work_area_locations.work_area_id` |
| `warehouse_task → work_area` | N:0..1 | `warehouse_task.work_area_id`（必须同仓） |
| `work_area ↔ work_center` | N:M（P2） | `work_area_work_centers` |
| `work_order_operation → task` | 1:N | `task.doc_ref_type/id`（弱引用） |
| `shipment/delivery/transfer_order → transport_handover` | 1:N | `doc_ref_type` + `doc_ref_id`（弱引用） |
| `transport_handover → resource(vehicle)` | N:0..1 | `actual_vehicle_resource_id`（`resource_kind='vehicle'`） |
| `transport_handover → resource(person)` | N:0..1 | `actual_driver_resource_id`（`role='driver'`） |
| `transport_handover → resource(facility)` | N:0..1 | `actual_dock_resource_id`（`role='dock_door'`） |
| `task_group(transport_trip) → task` | 1:N | `task.group_id` + `task.group_seq`（停靠顺序） |

---

## 4. 事务映射

### 4.1 移动类（pick / putaway / replenish / move / stage）

**按库存形态分流（2026-11-25 修正，对齐 AC-05 与研究 V-1）**：

| 形态 | 事务 | 说明 |
|---|---|---|
| 有 HU（`hu_id > 0`）跨库位 | **数量对**（按 HU 内容逐 物料×批次 展开）+ **1 条** `hu_transactions(move)` | 余额唯一键无 `hu_id`，只写 HU 事件会让余额停在源库位；HU 事件只更新物理位置 |
| 有 HU 同库位拆并 | 仅 `hu_transactions(split/consolidate)` | 余额桶不变，不写数量分录 |
| 无 HU 散货（`hu_id = 0`） | `MOVE_OUT` + `MOVE_IN` | 本文下方的配对规则 |

散货配对规则：

| 项 | 规则 |
|---|---|
| 事务 | `MOVE_OUT` + `MOVE_IN`，`category='transfer'` |
| 配对 | `transfer_group_id = 'task:{task_id}'` |
| 幂等键 | `source_event_key = 'wms_task:{task_id}:confirm'` + 后缀 `:out` / `:in` |
| 来源 | `source_doc_type='warehouse_task'`、`source_doc_id=task_id` |
| 来源行 | `source_line_id = 0`（散货） |
| 数量 | 两笔 `qty` 相等、方向相反、同组织/同状态/同段 |
| 禁止 | 同一确认既有 HU 事件又漏数量对（跨库位）；同库位拆并且写数量对 |

### 4.2 非移动类

| task_kind | 事务/结果 | 说明 |
|---|---|---|
| `wms_pack` | 无数量事务 | 只改 HU 层级/归属；不挂 `warehouse_task` |
| `wms_inspection` | `STS_OUT + STS_IN`（若改状态） | 同库位、同数量；`category='status'`（TS-4） |
| `wms_count` | 差异 `ADJ_INCREASE / ADJ_DECREASE` | 盘点确认本身不动账；码名按 TS-3 统一 |
| `acceptance` | 无 | 结论写被验收单据 |
| `production_operation` | `ISSUE_TO_WO` / `RCV_WO` | 报工明细见 P2 |
| `vas_operation` | 按 `inventory_effect` | none / repack / consume_produce |
| `service_visit` | 备件 `ISSUE_TO_WO` | 不产生 MOVE |
| `data_collection` | 无 | 写 `measurement_record` |

### 4.3 事务类型登记

| 类型 | category | 期 | 备注 |
|---|---|---|---|
| `MOVE_OUT` / `MOVE_IN` | transfer | P1 | 散货与 HU 跨库位都用（v371 已种子）；HU 另加 1 条 `hu_transactions(move)` |
| `STS_OUT` / `STS_IN` | status | P2 | 扩 `category` CHECK 为 5 值（receipt/issue/transfer/adjustment/status，TS-4） |
| `ISSUE_TO_WO` / `RCV_WO` | 现有 | — | 不新增 |

### 4.4 月台装卸（非任务）

| 事项 | 规则 |
|---|---|
| 事务 | 装卸本身不产生库存事务 |
| 库存后果 | 收货/发运动作（`inventory_transaction` 的 RECEIPT / ISSUE / TRANSFER） |
| 仓内任务 | 只有 `wms_stage`（库位→月台暂存）与 `wms_putaway`（月台暂存→库位） |
| 禁止 | 建 `wms_load` / `wms_unload`；在 `transport_handover` 里写数量事务 |

---

## 5. 校验规则（EX）

| 编号 | 规则 | 层 |
|---|---|---|
| EX-01 | `task_kind` 必须在枚举内；非作业任务可为空 | yaml + 服务 |
| EX-02 | 移动类必须有 `warehouse_task`；非移动类必须没有 | 服务 |
| EX-03 | `from_location_id ≠ to_location_id`，两者必填且有效 | DB + 服务 |
| EX-04 | `qty/base_qty > 0`；实际事务量 ≤ 计划量；短拣必须有异常 | DB + 服务 |
| EX-05 | 物料的 `batch_tracked=true` 时必须给 `batch_id` | 服务 |
| EX-06 | HU 的 `org_id` 与任务组织一致；HU 内容与 `item/batch` 一致 | 服务 |
| EX-07 | 确认幂等：同一 `source_event_key` 重放返回原结果，不新增分录 | 服务 |
| EX-08 | 移动类任务完成前必须存在成对事务 | 服务（完成钩子） |
| EX-09 | 执行人优先级：`task.executor_assignee` > `group.executor_assignee` | 派工 |
| EX-10 | `wave_line.demand_object_type` 仅限三类白名单 | yaml |
| EX-11 | 跨组织移动禁止；必须走 `transfer_order` | 服务 |
| EX-12 | 短拣必须有 `task_exception` 且 `resolution` 非空 | 服务 |
| EX-13 | Pack / 检验 / 盘点 / 验收不得创建 `warehouse_task` | 服务 |
| EX-14 | `task_group` 不得存进度计数 | yaml（无字段） |
| EX-15 | 快照字段（`qty/batch_id/stock_status`）创建后禁止修改 | 服务（写守卫） |
| EX-16 | 任务创建必须匹配 `task_kind_profile`（是否需要 WT/事务/结果/允许单据） | 服务 |
| EX-17 | 波次任务不得同时写 `doc_ref`；非波次任务不得写 `wave_line_id` | 服务 |
| EX-18 | 跨库位移动必须有数量对（有 HU 时按内容展开）+（有 HU 时）1 条 HU 事件；同库位拆并只允许 HU 事件 | 服务 |
| EX-19 | `task_exception.resolution='escalate_case'` ⇔ `case_id` 非空且 `status='escalated'`（双向一致） | 服务 |
| EX-20 | 开案必须走 `CaseService`；`case.source_object_type='task_exception'` 时来源 id 必须是异常 `id`，且 `case_type.source_object_types` 含 `task_exception` | 开案服务 |
| EX-21 | 同一 `(source_object_type, source_object_id, case_type_code)` 存在未关闭案时禁止重复开案，只能追加 | 开案服务 |
| EX-22 | `case_action` 执行产生的事务必须 `source_doc_type='case_action'`、`source_doc_id=case_action.id`；案头不得直接改余额 | 执行器 + 全局守卫 |
| EX-23 | `warehouse_task.work_area_id` 非空时必须与 `from_location_id` / `to_location_id` 派生的 warehouse 一致（`WORK_AREA_CROSS_WAREHOUSE`） | 服务 |
| EX-24 | `task_group.work_area_id` 非空时必须属于 `org_id` 可见范围且为单仓作业区；作业区不得充当组织归属 | 服务 |
| EX-25 | 产能/成本事实（`work_center_id`）只允许出现在 P2 `production_task`，禁止写进 `warehouse_task` | 服务（P2 生效） |
| EX-26 | 任务作业区只存于 `warehouse_task.work_area_id`；`task_group.work_area_id` 仅队列默认，创建任务时不复制；非移动类任务不得有作业区 | 服务 |
| EX-27 | `transport_handover` 必须关联 `doc_ref_type/id`（shipment / delivery / transfer_order），不得只挂任务 | 服务 |
| EX-28 | `handover_type` 为 load / unload 时 `actual_start_at` 必填；`actual_end_at` 不得早于 `actual_start_at` | yaml + 服务 |
| EX-29 | `actual_vehicle/actual_trailer_resource_id` 必须 `resource_kind='vehicle'`；`actual_driver_resource_id` 必须 `person` 且 `role='driver'`；`actual_dock_resource_id` 必须 `facility` 且 `role='dock_door'` | 服务 |
| EX-30 | 外协（`actual_carrier_party_id` 对应 `party_internal = false`）的 load 交接 `seal_no` 必填；自有运力可空 | 服务 |
| EX-31 | 交接不得写 `inventory_transaction` / `hu_transaction`，不得改单据状态；差异只记 `discrepancy_code` | 服务 |
| EX-32 | 作业层只写 `inventory_transaction` 与 `hu_transaction`；禁止直接 UPDATE `inventory_balances`（含 `qty_reserved` 投影，SOT-E24） | 服务 + 全局守卫 |
| EX-33 | 同一工单/需求行的倒冲（`available_at_location` 等）与手工领料必须共用同一幂等键空间，禁止双写同量（P2） | 服务（P2） |
| EX-34 | 包装层级只能来自 `pack_spec_line`，不得用 `item_uom_conversions` 推导"几件一箱"（P2，SOT-E26） | 服务（P2） |

---

## 6. 状态机

### 6.1 `task`

```
pending → ready → claimed → in_progress → done
                     ├→ blocked
                     ├→ waiting_approval → in_progress
                     └→ failed → ready（重试） / cancelled
```

- `done` / `failed` / `cancelled` / `skipped` 为终态（`failed` 可经重试回到 `ready`）。
- 移动类进入 `done` 前必须通过 EX-08。

### 6.2 `task_group`

```
draft → released → assigned → in_progress → closed
   └──────────────┴───────────┴→ cancelled
```

> `closed` 只表示派工关闭；不代表任务全部完成。

### 6.3 `wave`

```
draft → released → in_progress → closed
   └──────────────┴───────────────┴→ cancelled
```

> 没有 `allocated` 状态：分配进度由预留读时聚合。

### 6.4 `task_exception`

```
open → resolved
  └──→ escalated → resolved（案关闭后回填结论，单向）
任意非终态 → cancelled
```

> `escalated` 表示已移交案例；后续处置在 `case` / `case_action` 侧。案侧状态不回写异常状态。

---

## 7. 迁移与种子

| 编号 | 内容 | 说明 |
|---|---|---|
| M1 | `task` 加 `task_kind / group_id / group_seq` + 索引 | 全部可空，不回填 |
| M2 | 建 `warehouse_task` / `task_exception` / `task_group` / `wave` / `wave_line` | 空表上线 |
| M3 | 登记 `MOVE_OUT / MOVE_IN` | `category=transfer` |
| M4 | 枚举登记到 yaml | `task_kind`、`group_type`、`exception_type`、`resolution` |
| M5 | 动作与权限 | `task_group`、`wave`、`task_exception` 的 read/list/动作权限 |
| M6 | 特性开关 | 作业层默认关闭，按仓启用 |
| M7 | `task_kind_profile` 配置数据 | 种子行，配置对象（非业务数据） |
| M8 | 案例类型 `WMS_TASK_EXCEPTION` | 种一行：`source_object_types=["task_exception"]`、`domain=quality`、`stages`、`allowed_action_codes` |
| M9 | `transport_handover` 建表 | P1 建表、P2 启用；无 `org_id`，不进租户表 |
| M10 | `task_group` 扩展 | `group_type` 增 `transport_trip` / `load_batch`；新增 `executor_resource_id` |

**不做**：不迁移历史 `task.inputs` 数据；不新增 `allocated_qty` 列；不改 `task.type`。

---

## 8. 验收标准

| 编号 | 断言 |
|---|---|
| AC-01 | 同一上架任务重复确认，账上只有一对 MOVE 分录 |
| AC-02 | 拣货确认后总余额不变，只有库位维度变化 |
| AC-03 | 发运确认后余额只减一次；重复发运被拒 |
| AC-04 | 短拣三分支（再分配 / 调账 / 释放预留）各产生预期结果 |
| AC-05 | 搬一个含 2 物料 + 2 批次的 HU，产生 4 对分录但只有 1 个任务 |
| AC-06 | 盘点确认不产生事务；有差异才产生调整 |
| AC-07 | 质检状态转移产生 `STS_OUT/STS_IN`，总量不变 |
| AC-08 | `task_group` 进度由任务读时聚合，表中无计数字段 |
| AC-09 | 跨组织移动被拒，提示走调拨 |
| AC-10 | Pack 任务不产生事务、不挂 `warehouse_task` |
| AC-11 | 审批/自动化任务的 `task_kind` 为空，且无 WMS 字段 |
| AC-12 | 同一事件键重放，返回原结果且不新增分录 |
| AC-13 | 短拣现场再分配成功：仅 1 条异常（resolved），不产生 case |
| AC-14 | 异常升级后：异常 `case_id` 与案来源互指；案内处置动作执行只产生一次过账且回链 `case_action` |
| AC-15 | 同一异常重复升级：不产生第二个未关闭案 |
| AC-16 | 装车/卸车：不产生 `task`、不产生 `inventory_transaction` |
| AC-17 | 装车前后 HU 位置不变（车辆不是库位） |
| AC-18 | 无预约到场：`appointment_id` 为空仍可记录交接 |
| AC-19 | 外协 load 缺 `seal_no` 被拒；自有运力通过 |
| AC-20 | 同一 `doc_ref + handover_type` 重复提交按 `seq` 幂等，不产生第二条 |

---

## 9. 分期

| 期 | 内容 |
|---|---|
| P0 | `task` 跑通"波次→任务→确认→移动"；`inputs` 过渡承载；MOVE 对 |
| P1 | 本规格 §2.1–2.5 全部对象 + `wms_pack` + 事务映射 + EX 规则 |
| P2 | `production_task`、`service_visit`、`data_collection`、`packaging_profile`、检验强制采集、`transport_handover` 启用、`transport_appointment` |

---

## 10. 单一事实 × 元数据驱动审视

### 10.1 裁决（15 条）

| 编号 | 问题 | 裁决 |
|---|---|---|
| W-01 | `warehouse_task.confirmed_qty` 与事务数量重复 | **删除**；实际量 = 成对事务合计 |
| W-02 | `confirmed_at/by` 与 `task.finished_at/executor_assignee` 重复 | **删除** |
| W-03 | `sequence_no` 与 `group_seq` 双排序 | **删除**；路径优化（P2）再加 |
| W-04 | `wave.status='allocated'` 是预留的投影 | **删除该状态**；分配进度读时聚合 |
| W-05 | `group.status='completed'` 暗示任务全部完成 | **改 `closed`**（派工关闭），进度另算 |
| W-06 | `warehouse_task.qty/batch_id/stock_status` 被当事实 | 定位为**选择快照**，只读；确认时不符即失败 |
| W-07 | `wave_line.qty_requested` 可能复制来源行 | 定位为**波次拆分决策**，≤ 来源未分配量，发布后只读 |
| W-08 | `task.doc_ref` 与 `wave_line_id` 双来源 | 互斥：波次任务经预留取来源，非波次任务才用 `doc_ref` |
| W-09 | 组执行人复制到任务 | 组是默认、任务是覆盖；**不落副本** |
| W-10 | 异常 `expected/actual_qty` 与任务/事务重复 | 声明为**不可变诊断快照**，不参与对账 |
| W-11 | `task_kind` 行为散落在 service 的 if/else | 建 **`task_kind_profile`** 配置对象 |
| W-12 | 事务映射硬编码 | 由 `profile.transaction_profile` 声明 |
| W-13 | 想给 `warehouse_task` 加 `org_id` | **不加**，由库位/预留派生 |
| W-14 | `group.work_area_id` 与任务作业区混淆 | 组是派工默认，`warehouse_task.work_area_id` 是执行事实 |
| W-15 | `task.inputs` 承载核心事实 | 只允许 P0 过渡；P1 后由 EX-16 拦截 |
| W-16 | 给装卸建 `task_kind` | 否；装卸是月台活动 `transport_handover` |
| W-17 | 用 `transport_handover` 承载库存后果 | 否；库存由收货/发运动作承担 |

### 10.2 元数据声明清单

| 声明项 | 落点 | 禁止 |
|---|---|---|
| `task_kind` 枚举 | `task.yaml` 的 `enum_values` | 代码常量 |
| 任务行为 | `task_kind_profile`（配置表） | service 内 `if kind in [...]` |
| 状态机 | 各对象 `state_machine` | 代码里手写流转 |
| 动作 | `actions` 声明 | 私有端点 |
| 约束 | yaml `constraints`（required_if / numeric_range） | 只在前端校验 |
| 权限 | `authorization.permissions` | 前端隐藏代替授权 |
| 进度 | 读时视图（`v_task_group_progress` / `v_wave_progress`） | 表内计数字段 |
| 快照 | `semantics.readonly` + 写守卫 | 可编辑 |
| 枚举标签/颜色/过滤 | `enum_values` + `semantics` | 前端硬编码 |
| 配置对象读写 | `import_export.auto_crud: false` + 管理端动作 | 业务用户直改 |

### 10.3 `task_kind_profile`（P1 配置对象）

| 字段 | 类型 | 说明 |
|---|---|---|
| `kind` | string(40) | 唯一，对应 `task.task_kind` |
| `label` | string(50) | 显示名 |
| `category` | string(20) | move / process / verify / collect |
| `requires_warehouse_task` | boolean | 是否必须 1:1 `warehouse_task` |
| `transaction_profile` | string(30) | move_pair / location_event / status_pair / adjust / wo_pair / effect_driven / none |
| `stock_mode` | string(10) | hu / loose / any（移库走位置事件还是 MOVE 对） |
| `allowed_doc_ref_types` | string(200) | 允许的来源单据类型（逗号分隔） |
| `allowed_group_types` | string(200) | 允许挂的派工包类型 |
| `result_profile` | string(30) | none / measurement / count_variance / operation_qty / acceptance_result / service_result |
| `phase` | string(10) | P1 / P2 |
| `enabled` | boolean | 开关 |

**种子（13 行）**

| kind | category | WT | transaction | doc_ref | group | result |
|---|---|---|---|---|---|---|
| `wms_pick` | move | 是 | move_pair | delivery_line / transfer_order_line | warehouse_order / pick_batch | none |
| `wms_putaway` | move | 是 | move_pair | receipt_line | warehouse_order | none |
| `wms_replenish` | move | 是 | move_pair | manual | warehouse_order | none |
| `wms_move` | move | 是 | move_pair | manual | warehouse_order | none |
| `wms_stage` | move | 是 | move_pair | delivery_line | warehouse_order | none |
| `wms_pack` | process | 否 | none | delivery_line | pick_batch | none |
| `wms_inspection` | verify | 否 | status_pair | inspection | count_batch | measurement |
| `wms_count` | verify | 否 | adjust | inventory_count_line | count_batch | count_variance |
| `vas_operation` | process | 否 | effect_driven | work_order_operation | vas_batch | operation_qty |
| `acceptance` | verify | 否 | none | equipment_installation / delivery | service_dispatch | acceptance_result |
| `production_operation` | process | 否 | wo_pair | work_order_operation | production_dispatch | operation_qty |
| `service_visit` | process | 否 | wo_pair | work_order_operation | service_dispatch | service_result |
| `data_collection` | collect | 否 | none | inspection_line | — | measurement |

**规则**：任务创建、确认、完成全部读 profile；新增作业类型只加配置行，不改 service 分支。
**移库分流（2026-11-25 修正）**：移动类一律写数量对（有 HU 时按 HU 内容展开）；仅同库位 `split / consolidate` 走纯 HU 事件。`transaction_profile='location_event'` 只表达"无数量事务"，不得用于跨库位移动。

**装卸无 profile**：装卸不是任务，`task_kind_profile` 不设 load / unload 行；若历史数据存在 `wms_load`，P2 迁移时映射到 `transport_handover`。

---

## 11. 开放问题

1. `production_task` 是否直接落 `work_order_operation`（少一张表，但历史明细不可重算）——当前倾向建表。
2. ~~`STS_*` 的 `category` 取值需按 v201 CHECK 实际枚举核对~~ → 已定：扩 CHECK 为 5 值，`STS_*` 归 `status`（TS-4）。
3. ~~`wave_line.reservation_group_key` 与 `inventory_reservation` 的分组字段是否已有现成键可复用~~ → 已定：删除该字段，用 `inventory_reservation.wave_line_id`（TS-2）。
4. 路径优化若上线，`sequence_no` 放 `warehouse_task` 还是独立路径表。
5. `task_group` 是否需要在 P1 就支持 `parent_group_id` 嵌套。
6. `task_kind_profile` 用配置表还是 yaml 顶层块；取决于 loader 是否支持类型化配置（当前按配置表设计）。

---

## 12. 运输执行：上下游、流程、异常与逆向

> 适用范围：**自营物流**（自有运力 + 外协承运商，不对第三方经营运输服务）。分层依据见 [运输执行厂商研究](file:///d:/filework/excel-to-diagram/docs/specs/research-transport-execution-vendors-2026-11-24.md)。

### 12.1 上下游对象链

```
L1 需求单据   采购/收货单 · 销售交货单 · 调拨单 · 工单/领料单 · 退货单(RMA)
                    │ demand
L2 运输单据   shipment / delivery（承运商、运单号、追踪号、货权转移点、POD）
                    │ 计划/执行
L3 月台层     transport_appointment(P2, 门+时段) ── transport_handover(load/unload/return)
                    │ 作业
L4 仓内执行   task_group(transport_trip) ── task(wms_stage / wms_putaway) ── warehouse_task
                    │ 确认
L5 库存事实   inventory_transaction（RECEIPT / ISSUE / TRANSFER）· hu_transaction
                    │ 差异
L6 异常/案     task_exception ── case ── case_action（过账执行器）
```

- **单据流转**走 `demand_trace_link`，不在业务表加冗余来源外键。
- **跨层只发事件**：`task_events` 与集成事件；任一层不得回写另一层状态（SOT-E12）。

### 12.2 四条主流程

| # | 流程 | 步骤 | 库存过账点 |
|---|---|---|---|
| F1 | 入库卸货（外协/自有） | 预约或到场 → `handover(unload)` → 过账收货 → `task(wms_putaway)` → 上架完成 | 过账收货（`RECEIPT`） |
| F2 | 出库装车（外协/自有） | 波次/分配 → `task(wms_pick)` → `task(wms_stage)` → 集货复核 → `handover(load)` → 确认发运 → POD 回传 | 确认发运（`ISSUE`） |
| F3 | 仓间调拨（自有） | 调拨发布 → 出库 `pick/stage` → `handover(load)` → 调拨发运（在途）→ `task_group(transport_trip)` 多停靠 → `handover(unload)` → 调拨收货 → `putaway` | 发运（出库）+ 收货（入库），在途为调拨在途量 |
| F4 | 线边/厂内配送（自有） | 工单/领料需求 → `task(pick)` → `task_group(transport_trip)` 多点 → 投料确认（`wms_move`/`wms_stage`）→ 工单消耗 | 投料确认（`ISSUE_TO_WO`） |

关键顺序约束：

- **卸货先于收货过账，上架任务后于过账**；`wms_putaway` 不得在收货过账前创建（可配置弱化）。
- **装车在确认发运之前或同时**；装车本身不减库存。
- 调拨的「在途」不建新表：由调拨单状态 + 已发运未收货的事务差额表达。

### 12.3 异常分层

| 层 | 典型异常 | 唯一落点 | 禁止 |
|---|---|---|---|
| 预约/到场 | 迟到、早到、门不可用、无预约 | `transport_appointment` 状态 + 改窗/改门 | 写 `task_exception` |
| 月台装卸 | 短装、多装、破损、封条异常、单据不符 | `transport_handover.discrepancy_code` + 收货/发货差异单 | 建任务 / 写库存 |
| 仓内作业 | 短拣、空位、错料、HU 不符 | `task_exception` → `case` | 用备注代替 |
| 在途 | 延误、拒收、货损 | TMS 事件 / `case` | WMS 改单据状态 |
| 逆向到仓 | 退货差异、质检不合格 | 退货收货差异 + `task_exception`（仓内） | 交接里直接调账 |

**判据**：异常后果是「数量/位置」→ 走单据或事务；是「作业执行」→ 走 `task_exception`；是「跨组织/需审批的处置」→ 升 `case`。三者不互相承载。

### 12.4 逆向流程

| # | 场景 | 流程 | 落点 |
|---|---|---|---|
| R1 | 销售退货 | 客户 → 承运商 → `handover(unload)` → 退货收货 → 检验 → 上架/报废 | 退货单 + 检验 + `task_exception`（仓内差异） |
| R2 | 采购退货 | 仓内 `pick` → `handover(load)` → 供应商 | 退货单 + 发货事务 |
| R3 | 调拨退回 | 反向 `transport_trip` + 反向两段事务 | 调拨退回单 |
| R4 | 容器/托盘回收 | `handover(return)` | 不写数量账；HU 状态变化 |
| R5 | 拒收退回 | 客户拒收 → 在途 → 回仓 `handover(unload)` | 运输事件 + 退货收货 |

逆向不新建单据族：复用 `return` 类单据 + `handover_type='return'`；只有仓内执行差异才进 `task_exception`。

### 12.5 状态与事件边界

| 对象 | 状态/记录 | 说明 |
|---|---|---|
| `transport_appointment` | requested / confirmed / checked_in / completed / cancelled | P2；门与时段 |
| `transport_handover` | 追加式事实（`actual_start_at` / `actual_end_at`） | **无独立状态机** |
| `shipment` / `delivery` | 单据自身状态（计划/发运/送达） | 任务与交接不得回写 |
| `task` | pending → ready → claimed → in_progress → done | 仓内执行 |

三层状态各自独立，跨层只通过事件传递；`transport_handover` 只记录事实，不驱动状态迁移。

### 12.6 校验与待裁定

| # | 事项 | 建议 |
|---|---|---|
| 1 | 无预约到场（blind arrival） | 允许，`appointment_id` 为空并记 `note` |
| 2 | 卸货前是否强制 `checked_in` | 软约束，按仓参数 |
| 3 | 装车前是否强制 `wms_stage` 完成 | 强约束（`wms_stage` 未完成不允许 load） |
| 4 | `discrepancy_code` 取值 | 共用 `reason_code`，scope=transport |
| 5 | 退货复用 `delivery` 反向还是独立 RMA | 建议复用 `return` 单据，不建新表 |

---

## 13. 开发任务补遗与单一事实复审（2026-11-24）

> 作业层 × 运输计划整体复审结论。运输侧对应项见 [FO 实现规格 §9](file:///d:/filework/excel-to-diagram/docs/specs/spec-transport-freight-order-impl-2026-11-24.md#L245)。

### 13.1 遗漏任务

| ID | 任务 | 期 | 验收 |
|---|---|---|---|
| A10 | 共享 `reason_code` 字典；`task_exception.reason_code` 改 value_help | P1.5 | WMS 与 handover 共用一份码表 |
| A11 | 删除 `wave.wave_template_id` | P1 | 无悬空 value_help；模板留 P2 |
| A12 | 确认幂等键 | P1 | 同一 `client_token` 重试不产生第二条事务 |
| A13 | 盘点/检验回链规则 | P1 | `wms_count` 必须 `doc_ref_type='inventory_count_line'`；`wms_inspection` 必须 `inspection_id` |
| A14 | `task_dependency` | P2 | 支持 finish_to_start；P1 只用 kind 规则 + `group_seq` |
| B5 | Pack 结果落点 | P2 | 包装类型/尺寸/毛重可查 |
| A15 | 菜单与权限 | P1.5 | 任务看板/波次/异常菜单 + 权限码 |

### 13.2 单一事实冲突与裁定

| # | 冲突 | 裁定 |
|---|---|---|
| S1 | `task_group.executor_resource_id` 与 `freight_order.vehicle_resource_id` | `transport_trip` 组不写车/司机，只读 FO；该字段仅用于非运输批次 |
| S2 | 移动端重复提交 | 以 `client_token` 唯一约束为准，禁止靠前端防抖 |
| S3 | `lock_code` / `inventory_lock` 与 `warehouse_task.stock_status` | 锁是冻结权威；`stock_status` 是库存属性；移动不改状态；状态变更走独立库存状态事务，不新增 task_kind |
| S4 | `wave_line.qty_requested` 与需求行余额 | 发布时校验 ≤ 未分配余额；发布后只读 |
| S5 | `task_exception.reason_code` 与 handover `discrepancy_code` | 共用 `reason_code`；scope = wms / transport / common |

### 13.3 Phase 0 追加冻结

1. 排序：P1 只用 `group_seq`，P2 才上 `task_dependency`
2. 原因码：全局一份
3. 幂等：`client_token` 必填于 confirm / load / unload
4. 盘点/检验：只用 `doc_ref`，不进 JSON
5. 库存状态变更：不进 `task_kind`

### 13.4 修订后的实施顺序

```
A1 → A3 → A4 → A2 → A5 → A6(删模板字段) → A7 → A8 → A9
      └→ A12 / A13（与 A8 同期）
A10 / A15（P1.5）
B1–B5（P1.5，可与 C 并行）
C1 → C2 → C3 → C4 → C5 → C6 → D1–D6
```

---

## 跨文档对齐：MES 主数据（2026-11-25）

> 上游：`spec-mes-masterdata-2026-11-24.md` v1.4 §18 XD-1 / XD-4。schema 已落地，本文记录作业层取值口径。

- **XD-1 工作中心字段统一**：`meta/schemas/` 已无 `work_center_id`（`employee_shift_assignments.work_center_id → resource_group_id`，迁移 `v366`；`sync_schema --check` 0 漂移；LINT-3 全库清零）。作业层凡引用工作中心/工位，一律 `resource_group_id`；工位/工作单元是 `resource_group.group_kind` 枚举，不是 `location`。
- **XD-4 批次/序列号控制**：控制开关唯一在 `items.batch_tracked` / `serial_tracked` / `require_on_receipt` / `require_on_issue`（D-4 复用，未新增 `lot_control` / `serial_control`）。`batch_tracked=1` 时作业层收货/投料/发运必须携带批次；`serial_tracked=1` 时按 `require_on_receipt` / `require_on_issue` 决定序列号录入点；作业层只读取物料开关，不回写。
- **XD-6 工序状态投影**（规范源：`spec-mes-masterdata-2026-11-24.md` v1.5 §26 D-6）：`work_order_operation.status` 是**派生投影**，唯一写入口为 `meta/services/operation_status_projection.py::recompute(conn, operation_ids)`，必须与任务状态迁移**同一事务**调用；禁止任何 service 直接 UPDATE 该列（schema 标注 `readonly_always`，通用 update 已拒）。派生源 = `tasks.line_refs` 中包含该工序 id 的任务集合，聚合口径：

  | 任务集合 | 投影值 |
  |---|---|
  | 无任务 | `pending` |
  | 任一任务处于执行中类（已认领 / 进行中 / 暂停 / 整改） | `running` |
  | 全部为完成类且至少一条 `completed` | `completed` |
  | 全部为取消类 | `cancelled` |
  | 其他混合（完成 + 取消，无执行中） | `pending`（不再新增状态值） |

  作业层只读该列做展示/筛选，不把它当事实源回写任务。
- **XD-7 工序顺序物化**（规范源：`spec-mes-masterdata-2026-11-24.md` v1.5 §26 D-7）：工单桥接建任务时按 `work_order_operations.seq` **升序**逐条建 `task`，第 n 条任务 `deps` = `[{"task_id": 第 n−1 条任务 id, "when": "done_or_skipped"}]`（首条为空；跳过不阻断后继），即串行链由桥接物化，`work_order_operation` 不存 `deps`；重入时按 `tasks.line_refs` 反查已建任务、补建缺失项并**重建整链**（幂等）。仅 `source_demand_type='project_task'` 走该桥接。桥接任务无 `workflow_run_id`，就绪推进由 `workflow_engine.advance_doc(doc_ref)` 负责（建链后 + 任务终态落账后触发）。
- **XD-2 状态映射**（规范源同上 §26.1）：任务 11 态归入四类，供工序状态投影聚合；本文只定归属，不改 11 态本身。

  | 归属 | `task.status` |
  |---|---|
  | 执行中 | `claimed` / `in_progress` / `blocked`（暂停）/ `waiting_approval`（整改） |
  | 完成类 | `done` / `skipped` |
  | 取消类 | `cancelled` / `dead` |
  | 未开始/异常 | `pending` / `ready` / `failed` |

---

## 14. 单一事实复核（2026-11-25）

> 范围：SOT-E1–E28 × 已落地 A1–A9（schema / service / tests）+ P2 方案口径。只核"同一事实是否有两个权威"，不评审代码风格。

### 14.1 文档口径冲突（已修）

| # | 位置 | 冲突 | 处置 |
|---|---|---|---|
| 1 | §4.1 / §10.3 / EX-18 vs AC-05 | 原文称"有 HU 只写 HU 事件、不写数量分录"，与 AC-05"4 对分录 + 1 事件"直接矛盾；`inventory_balance` 唯一键无 `hu_id`，只写事件会让余额停源位 | 统一为：跨库位 = 数量对（按 HU 内容展开）+ 1 条 HU `move`；同库位拆并才只写 HU 事件 |
| 2 | §2.5 / §3 | `wave_line.reservation_group_key` 是 TS-2 已废弃的双轨字段（实际 schema 无此列），但规格仍保留 | 删除；波次归属唯一落点 = `inventory_reservation.wave_line_id` |
| 3 | §4.2 / §4.3 | 调整码仍写 `ADJ_IN/ADJ_OUT`（TS-3 已统一为 `ADJ_INCREASE/ADJ_DECREASE`）；`STS_*` 的 category 仍"待核"（TS-4 已定 `status`） | 已改为定稿口径 |
| 4 | §2.2 / §2.5 | `warehouse_task.wave_id/wave_line_id`、`wave_line.item_id` 未声明是副本/快照，易被当第二权威 | 已声明：定位副本与拆分快照，只读、不参与对账 |

### 14.2 已补规则（新增 SOT 条目）

- **SOT-E23**：HU 跨库位 = 事务数量对 + 1 条 HU 事件；`handling_unit.location_id` 仅为物理位置投影。
- **SOT-E24**：库存占用量唯一权威 = `inventory_reservation` 合计；`inventory_balance.qty_reserved` 只是投影（平台唯一写入口 `rebuild_reserved_qty`）。
- **SOT-E25**：倒冲时点（P2）唯一权威 = 需求行 `flushing_principle`；`supply_type` 只决定推/拉，不定义时点。
- **SOT-E26**：包装层级（P2）唯一权威 = `pack_spec_line`（层级×数量×容器）；混装约束唯一权威 = `pack_spec.mixing_constraint`（值变化即换箱）；`qty_per_parent`（装箱）≠ `uom_conversion.factor`（账务换算），二者不得互相推导，冲突时 `PACK_SPEC_UOM_MISMATCH` 告警不静默覆盖。
- **SOT-E27**：三层幂等键不得复用——`task.origin_key`（创建）/ `client_token`（确认）/ `source_event_key`（过账）。
- **SOT-E28**：交接的车牌/司机名/封条号是历史快照，只展示、不反查资源、不参与对账。
- 配套负向约束：EX-32（禁止直接写 `inventory_balances`，含 `qty_reserved`）、EX-33（倒冲与手工领料共用幂等键，P2）、EX-34（包装层级不得由 UOM 换算推导，P2）。

### 14.3 实现缺口（2026-11-25 已收口）

| # | 缺口 | 处置 | 状态 |
|---|---|---|---|
| G1 | **AC-05 未实现**：`_post_move_pair` 只按 `warehouse_task.item_id / batch_id` 生成 1 对分录，未按 `handling_unit_items` 逐"物料×批次"展开；多内容 HU 会少记账 | 新增 `_move_contents` + `_hu_content_lines`，有 HU 时按内容逐"物料×批次"生成数量对；每条内容独立 `transfer_group_id`，同事务另写 1 条 `hu_transactions(move)` | 已收口（测试 16） |
| G2 | `_refresh_reservation` 只改预留行，未调用 `rebuild_reserved_qty`，`inventory_balance.qty_reserved` 投影会停留在分配时点 | 预留核销/回退后调用 `posting.rebuild_reserved_qty(org_id)`（唯一写入口，SOT-E24） | 已收口（测试 18） |
| G3 | `hu_transactions` 分支只写事件、未校验 HU 内容与数量对一致（物料/批次/数量集合） | `_move_contents` 校验内容合计 == 确认量（误差 1e-6）且内容 `uom_id` 与任务一致，否则 `TASK_HU_CONTENT_MISMATCH` / `TASK_HU_CONTENT_UOM_MISMATCH` | 已收口（测试 17） |

> 验证证据：`python d:\filework\test.py --file meta/tests/service/test_work_execution_service.py` → **18 passed**（含 AC-05 多物料多批次 4 对分录 + 1 条 HU move、部分确认拒绝、占用投影重算）。
> 仍开放：同库位拆并（`location_event`、无数量对）属 P1 拆并服务范围，本服务不做数量过账，用例在拆并场景补齐。

