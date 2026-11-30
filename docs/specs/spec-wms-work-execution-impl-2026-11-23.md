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
| SOT-E23 | HU 跨库位移动 | `inventory_transaction` 数量对（按 HU 内容展开）+ `hu_transaction(move)` 单事件 | `handling_unit.location_id` 为**实物位置权威**（不是"仅投影"）；`inventory_transactions.location_id` 为**库存所在库位权威** | 两者语义不同，不得互相覆盖；只写 HU 事件而漏数量对（同库位拆并除外） | 余额由事务重算；移动时 `hu_transaction(move)` 绑定两值一致 |
| SOT-E24 | 库存占用量 | `inventory_reservation` 合计 | `inventory_balance.qty_reserved` 投影 | 作业层直接写/改余额占用列 | 预留合计 = 投影，差异告警 |
| SOT-E25 | 倒冲时点（P2） | `work_definition_item_requirement.flushing_principle` | `supply_type` 只决定推/拉 | 在任务/服务里另写一套时点 | 仅 `pull` 生效；前置为线边移动任务 |
| SOT-E26 | 包装层级（P2） | `pack_spec_line`（主数据：层级×数量×容器） | `item_uom_conversions` 只做交易单位换算 | 用 UOM 换算替代装箱层级，或反之 | 同一"几件一箱"不得双源 |
| SOT-E27 | 幂等键分层 | `task.origin_key`（创建）/ `client_token`（确认）/ `source_event_key`（过账） | 无 | 三层互相替代 | 各自唯一，不复用 |
| SOT-E28 | 交接历史快照 | `transport_handover.actual_*_id` | 车牌/司机姓名/封条号快照仅供展示 | 用快照反查资源或对账 | 快照不参与关联 |
| SOT-E29 | 工艺参数规格（P2） | `process_instruction`（`direction='collect'`，按 `parameter_code` 定位） | 报工时把 `spec_min/max` 快照进 `measurement_record` | 在 `measuring_point` / `inspection_characteristic` 另立一套工艺规格 | 同一参数编码单源；规格快照只读 |
| SOT-E30 | 工艺参数采集值（P2） | `measurement_record`（`subject_type='WORK_ORDER'`、`source='WORK_ORDER'`、`source_ref='work_order_operation:<id>'`） | 无 | 在任务/报工表另存参数值 | 回链报工操作；撤销走 `is_reversed` |
| SOT-E31 | 参数合规判定（P2） | 读时派生（`value_num` 对比快照 `spec_min/max`） | 无 | 落 `in_range` 列或让任务复制结论 | 冲销行不参与派生 |
| SOT-E32 | 预约归属组织 | `transport_appointments.org_id`（下单时组织快照） | `dock_resource_id → resources.org_id`（仅校验，不参与规则作用域解析） | 规则解析不得以资源 org 替代预约 org；两者不一致时按校验模式处理 | `_guard_window` / `_conflict_ids` 的 `dims` 只取预约 org |
| SOT-E33 | 规则参数生效值 | `control_parameter_values`（按维度命中，specificity 高者优先） | `control_parameter_defs.default_value`（兜底） | 业务代码不得硬编码阈值/开关；spec 文档不得复述默认值 | 一律经 `read_parameter`；`typed_default` 仅作缺省 |
| SOT-E34 | 分箱结果 | `handling_units` + `handling_unit_items`（含 `parent_hu_id/root_hu_id`） | 无 | `rule_traces` 只记"哪条约束命中"，**不得**承载分配到哪个 HU；不新增 `decision` 枚举值 | 混装/分箱/容量判定均写 trace，结果是业务表 |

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

- **SOT-E23**：HU 跨库位 = 事务数量对 + 1 条 HU 事件；`handling_unit.location_id` 是**实物位置权威**，`inventory_transactions.location_id` 是**库存所在库位权威**，两者不是同一事实（见本文 §1 行 SOT-E23 与主数据 SOT-05 澄清）。
- **SOT-E24**：库存占用量唯一权威 = `inventory_reservation` 合计；`inventory_balance.qty_reserved` 只是投影（平台唯一写入口 `rebuild_reserved_qty`）。
- **SOT-E25**：倒冲时点（P2）唯一权威 = 需求行 `flushing_principle`；`supply_type` 只决定推/拉，不定义时点。
- **SOT-E26**：包装层级（P2）唯一权威 = `pack_spec_line`（层级×数量×容器）；**容器级**混装约束唯一权威 = `pack_specs.mixing_constraint`（值变化即换箱；**库位级**混装另有权威 `location_class.allow_mixed_*`，见主数据 SOT-25，两者不互相覆盖）；`qty_per_parent`（装箱）≠ `uom_conversions.factor`（账务换算），二者不得互相推导，冲突时 `PACK_SPEC_UOM_MISMATCH` 告警不静默覆盖。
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

### 14.4 主数据 × 作业层接缝复核（2026-11-28，清单级）

> 范围：逐个核"作业层实际消费的主数据"（对象 × 是否接线 × 是否有 SOT 条目 × 缺口），补齐补漏。上节（14.1–14.3）是账务接缝，本节是**主数据消费面**。

| 对象 | 表 | 接线状态 | 消费点 | 结论 |
|---|---|---|---|---|
| 库位 / 库位组织 | `locations` | 已接 | `work_execution_service` | SOT-19/20 覆盖 |
| 库位分类（资格/容量） | `location_classes` | 已接（仅 2 条） | [guard_registry.py](file:///d:/filework/excel-to-diagram/meta/core/guard_registry.py) MD-21/MD-25 | `max_hu_count/max_qty/max_weight` **无消费者** → 主数据 SOT-26 |
| 库位分类-容器白名单 | `location_class_container_types` | **未接** | — | 声明存在，无 SELECT；接线时按 SOT-25 维度词表 |
| 库位编码格式 | `location_formats` / `_segments` | 未接 | 仅生成用 | 不影响作业层权威 |
| 作业区 | `work_areas` | 已接 | `work_execution_service` | SOT-20 覆盖（org 派生） |
| 作业区-库位 | `work_area_locations` | **未接** | — | 暂存/线边资格已由 `stocking_role` 表达，不重复 |
| 作业区-资源组 | `work_area_resource_groups` | **未接** | — | 产能汇总 MD-32，P1 未消费 |
| 容器类型 | `container_types` | 已接 | 建箱 | 权威 = `container_types` → 主数据 SOT-21 |
| 容器 / 内容 | `handling_units` / `_items` | 已接 | 移动/装箱 | SOT-E23 + 主数据 SOT-22/24 |
| 包装规格 | `pack_specs` / `_lines` | 已接 | 装箱 | SOT-E26 + 主数据 SOT-25 |
| 单位换算 | `uom_conversions` | 已接 | [L1261-L1266](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L1261-L1266) | **原缺 SOT** → 主数据 SOT-23 |
| 物料 | `items` | 已接 | 批次/序列开关 | XD-4 覆盖 |
| 批次 / 序列号 | `batches` / `serial_numbers` | 部分 | 只按 id 引用 | SOT-07/08 已定，未校验主记录存在（P2） |
| 锁定码 / 库存锁定 | `lock_codes` / `inventory_locks` | **未接** | — | S3 已定"锁是冻结权威"，作业层未消费（P2） |
| 原因码 | `reason_codes` | 已接（运输侧） | 差异校验 | A10 共码，scope 三值已定 |
| 编号 | `number_sequences` | 非作业层直读 | 编号服务 | 任务/波次编号权威未登记（低风险） |
| 选路/上架/单据类型 | `strategy_sequences` / `putaway_rules` / `warehouse_order_types` | **未建表** | — | 见主数据 V-38/V-41，勿当已定权威 |
| 补货 | `replenishment_policies` | **未建表** | — | 主数据 V-40，P2 |
| 危险品 / 存储条件 | `dangerous_goods` / `storage_conditions` | **未建表** | — | 主数据 V-36/V-37，P1 缺口 |

**新增 4 条裁定**（对应主数据 V-30～V-35）：

| # | 裁定 | 落点 |
|---|---|---|
| E-1 | 预约规则作用域只取 `transport_appointments.org_id`；资源 org 仅校验，不得替代 | SOT-E32（§1） |
| E-2 | 参数生效值 = `control_parameter_values` > `defs.default_value`；业务代码零硬编码阈值 | SOT-E33（§1） |
| E-3 | 分箱结果只落 HU 表；`rule_traces` 只记约束命中，不加 `decision` 枚举 | SOT-E34（§1） |
| E-4 | 库位级混装与容器级混装是**两个作用域**，共用维度词表；规则层只加严重度 | SOT-E34 + 主数据 SOT-25 |

### 14.5 混装与分箱：统一什么、不统一什么

> 结论：**统一"治理层 + 判定原语 + 轨迹"，不统一"结果类型 + 分配算法"**。分箱输出是 assignment，硬塞进 `rule_traces(allow/block/override/skip)` 会撑爆值域。

| 层 | 是否统一 | 落点 |
|---|---|---|
| 规则元数据（码/参数/启停/作用域/严重度） | ✅ 统一 | `asset_rule_codes` + `asset_rule_params` + `read_parameter` |
| 判定原语（同容器某维度必须相等） | ✅ 统一 | `container_compatibility(容器现有行, 候选行, dims)`，返回冲突维度列表 |
| 判定轨迹 | ✅ 统一 | `rule_traces`，只记 `LOC_*` / `PACK_*` 命中 |
| 判定结果类型 | ❌ 不统一 | 分箱输出"哪个 HU / 几层 / 嵌套"，落 `handling_units` |
| 分配算法（层级×数量×容器装箱） | ❌ 不统一 | 独立引擎，规则层只提供约束输入 |

**规则族划分**

| 族 | 语义 | 触发时机 | 默认 |
|---|---|---|---|
| `LOC_MIX_*` | 库位级维度一致性（`allow_mixed_*`） | 上架、合位 | `off`（`LOC_MIX_FORBIDDEN`）；升级后 `warn`/`block` |
| `PACK_MIX_*` | 容器级维度一致性（`mixing_constraint`） | 建箱、合箱 | 声明式（值变即换箱），不写 trace |
| `PACK_MIX_*`（例外型） | 互斥（如危险品 vs 食品） | 同上 | `off`；升级后 `block`/`warn` |
| `PACK_CAPACITY_*` / `LOC_CAPACITY_*` | 容量（`PACK_SPEC_UOM_MISMATCH` 属数量一致性，单列） | 装箱、上架 | `warn`（仅日志，P1.5 升级为 trace） |

**升级路径**：只有出现复合条件（如"危险品与食品不得同箱，除非已封条"）时，才把该条从声明维度升级为 [spec-rule-model-2026-11-10.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-rule-model-2026-11-10.md) 的谓词 AST 规则，复用其求值器/explain，**不另起一套规则引擎**。

**两条不可越界**

1. `mixing_constraint` 保持**主数据声明**（数据），不要改造成必须写 AST 的规则；否则主数据配置成本爆炸。
2. 分箱结果落 `handling_units`；`rule_traces` 不承载"分配到哪个 HU"，`decision` 值域固定四值。

### 14.6 运输规则模型 P1 已接线清单（2026-11-28）

> 规格：[spec-tm-rule-model-2026-11-28.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-tm-rule-model-2026-11-28.md)。默认 `off`，零行为突变。

| 码 | 判定点 | 实现 | 默认 |
|---|---|---|---|
| `TM_APPOINTMENT_TIME_INVALID` | 预约起止时间非法 | `_parse_dt` 失败/结束早于开始 | 恒生效（错误码） |
| `TM_APPOINTMENT_DUPLICATE` | 预约号重复 | 唯一约束前置校验 | 恒生效 |
| `TM_APPOINTMENT_STATE_INVALID` | 状态机非法迁移 | `_apply` 校验 | 恒生效 |
| `TM_APPOINTMENT_WINDOW_CONFLICT` | 月台时段冲突 | `_guard_window` + `_conflict_ids` | `off`（warn→`override`，block→`block`） |
| `TM_HANDOVER_SEQ_INVALID` | 交接序号 < 1 | `_record_handover` | 恒生效 |
| `TM_LOAD_STAGE_INCOMPLETE` | 集货未完成即装车 | `assert_load_allowed` | 恒生效 |
| `TM_LOAD_SEAL_REQUIRED` | 外协装车缺封条 | `_record_handover` | 受 `PARAM_TM_SEAL_REQUIRED` 控制 |
| `TM_HANDOVER_DISCREPANCY_INVALID` | 差异码不在 transport 域 | `_assert_discrepancy_code` | 受 `PARAM_TM_DISCREPANCY_REASON_REQUIRED` 控制 |

参数（`asset_rule_params`，v400 已播种 7 个）：`PARAM_TM_APPOINTMENT_CONFLICT_MODE`、`PARAM_TM_APPOINTMENT_WINDOW_MINUTES`、`PARAM_TM_SEAL_REQUIRED`、`PARAM_TM_DISCREPANCY_REASON_REQUIRED` 等；**类型与默认值以该模块为唯一真源，本文不复述**（SOT-E33）。

**验证证据**：`test_transport_rule_model.py` 27 passed（14 P0 + 13 P1）、`test_transport_execution.py` 11 passed、`test_shipment_service.py` 34 passed。

---

## 15. 实施计划（SOT-21～26 / SOT-E32～34 落地）

> 依据：本文 §14.4–14.6 + 主数据 spec §1 SOT-21～26、§2.2–2.3。目标是把"纸面权威"变成"可校验的权威"，且**不改变合法数据的作业结果**。

### 15.1 三条硬约束

1. **零行为突变**：新增校验一律先 `off`；`off` 时零查询、零留痕。
2. **只拦配置，不改结果**：W-A 批次只拒绝"非法配置"（如混装维度名拼错），不改变任何合法配置下的装箱/上架结果。
3. **单一事实**：同一语义只允许一个求值入口；出现第二个即停止并回到 spec 裁决。

### 15.2 批次划分

| 批次 | 内容 | 迁移 | 风险 | 可独立发布 |
|---|---|---|---|---|
| **W-A** | 配置合法性守卫（维度词表 / 嵌套 / 双作用域对齐） | 无 | 低 | ✅ |
| **W-B** | 统一判定原语 + 容量/混装接线（默认 off） | v401（参数 + 规则码） | 中 | ✅ |
| **W-C** | 新建主数据对象（危险品/存储条件/选路/补货） | v402～v404 | 高 | 按对象独立 |

### 15.3 W-A 任务卡（P1，无迁移）

| ID | 任务 | 改动文件 | 具体改动 | 验收 |
|---|---|---|---|---|
| W1 | 预约组织单源核验（SOT-E32） | `meta/tests/service/test_transport_rule_model.py` | **不改代码**（现有 `_guard_window`/`_conflict_ids` 已只取预约 `org_id`）；补 2 例：① 资源 org≠预约 org 时按预约 org 命中参数；② 预约 org 为空时回退全局值 | 两例绿；`grep` 证明规则路径无 `resources.org_id` |
| W2 | 混装维度词表守卫（MD-34） | `meta/core/guard_registry.py`、`meta/schemas/pack_spec.yaml` | 新增 `@register('pack_spec_mixing_dimensions_valid')`：解析 `mixing_constraint` JSON → 必须是字符串数组、元素 ∈ `MIXING_DIMENSIONS`（唯一真源，禁止在本守卫内再写一份字面量）、无重复、≤8 个；非法 → `GuardResult.fail(..., 'mixing_constraint')`。`pack_spec.yaml` 的 `guards:` 加一条（当前为空） | 合法通过；词表外维度 / 非数组 / 非字符串 / 重复 → 拒绝 |
| W3 | HU 嵌套守卫（MD-36） | `meta/core/guard_registry.py`、`meta/schemas/handling_unit.yaml` | 新增 `@register('hu_nesting_invariants')`：① `parent_hu_id` 存在且 ≠ 自身；② `parent.org_id == 本行.org_id`；③ 向上追溯不闭环（环检测）；④ 深度 ≤ `read_parameter(PARAM_WMS_HU_MAX_NESTING_DEPTH)`（默认值以 `asset_rule_params` 为唯一真源，本文不复述）。仅校验 `parent_hu_id`，`root_hu_id` 仍由服务重算（`handling_unit_service.py` 已维护，不改） | A→B→A 拒绝；跨 org 拒绝；超默认深度 1 层拒绝；合法嵌套通过 |
| W4 | 库位级混装与容器级混装对齐（MD-34 交叉项） | `meta/tests/service/test_wms_masterdata_guards.py` | **只补测试**：证明两作用域独立、互不覆盖（同一 SKU 可"库位允许混批次但包装按批次换箱"） | 一例绿；无需改代码 |

> W-A 完成后即可发布。守卫只作用于 `crud_create`/`crud_update`，历史数据不回溯迁移（避免大批量失败）。

### 15.4 W-B 任务卡（P1.5，需 v401）

| ID | 任务 | 改动文件 | 具体改动 | 验收 |
|---|---|---|---|---|
| W5 | 判定原语 + 词表常驻 | **新建** `meta/core/container_rules.py` | ① 模块常量 `MIXING_DIMENSIONS`（单一真源，只收**确认行或 HU 上真实存在**的字段：当前 `item_id` / `batch_id` / `org_id`；新增维度必须同时在该常量与数据来源登记）；物料派生维度（如 `segregation_group`、`stock_status`）走 `DERIVED_MIXING_DIMENSIONS`，必须能从行/`item_id` 解析，不得复制到任务/HU；② 纯函数 `container_compatibility(existing, candidate, dimensions, *, incompatibility=None) -> list[str]`，返回冲突维度名；③ **缺失语义**：维度值 `None`/空串视为不可比较，与任何值（含另一个 None）都冲突，禁止"空对空合并"；④ `incompatibility` 传 `{dim: 'equal'|'distinct'}` 支持互斥（为 W10 预留）；未知维度名 → `ValueError`（不静默忽略） | 单测 ≥10 例：同值/异值/多维/空候选/双 None 冲突/互斥/未知维度报错 |
| W6 | 装箱接入原语 | `meta/services/work_execution_service.py` | `_group_lines_by_mixing` 改为调用 `container_compatibility`（逐行比较）；`_mixing_fields` 只取 `MIXING_DIMENSIONS` 校验后的结果。**新旧实现不得跨提交并存**：同一次提交内先加"结果集相等"断言，测试绿后立刻删旧分支 | `test_work_execution_service.py` 全绿（现有装箱用例不改断言）+ 一条新旧等价断言 |
| W7 | 混装留痕 | `meta/services/work_execution_service.py`、`meta/core/asset_rule_codes.py` | 注册/复用 §15.6 三个码（`LOC_MIX_FORBIDDEN` 复用、`LOC_CAPACITY_EXCEEDED` / `PACK_MIXING_VIOLATION` 新增）；违规时 `trace_code(object_type='location'/'handling_unit', blocked=mode=='block')`；`object_id` 只标识**冲突发生处**，`inputs` 可带冲突维度名，**不得**写入"产出 HU 列表/分配结果"（SOT-E34）；`decision` 复用现有四值 | `off` 零 trace；`warn` → `override`；`block` → `block`；trace 中无产出 HU id |
| W8 | 容量校验接线（MD-35/SOT-26/27） | `meta/services/work_execution_service.py`（上架/建箱入口） | `_check_capacity(location_id, add_hu_count, add_qty, add_weight)`：容量上限读 `location_class.max_*`，**占用一律按 SOT-27 派生**（HU 数/重量取 `handling_units`，数量取 `inventory_balances.qty_on_hand`），数量口径换算只走 `uom_conversions.factor`（SOT-23）；`mode=off` 直接 return（零查询）；`warn` 写 trace 放行；`block` 抛错。默认值以 `asset_rule_params` 为唯一真源 | `off` 下超容放行且不产生任何查询；`block` 下超 `max_hu_count` 拒绝 |
| W9 | v401 迁移 | **新建** `meta/migrations/v401__wms_rule_parameters_seed.py` | 幂等播种 4 个参数码（名单见 §15.6，默认值以 `meta/core/asset_rule_params.py::PARAMETERS` 为准，迁移只引用常量不写字面量）；`[v401 verify] PASS` | 重跑幂等；`control_parameter_defs` 新增 4 行 |

> 参数常量统一追加到 `meta/core/asset_rule_params.py`（该文件已是跨域唯一真源，含 `asset.production.*` / `asset.transport.*`），**不新建参数模块**。

### 15.5 W-C 任务卡（P2，按对象独立发布）

| ID | 对象 | 迁移 | 关键约束 |
|---|---|---|---|
| W10 | `dangerous_goods` + `storage_conditions` | v402 | 与 `items` 1:1；隔离组互斥并入 W5 的 `incompatibility`（不另建判定器）；新增 `asset.wms.dg_segregation_mode`（默认值以参数真源为准） |
| W11 | `strategy_sequences` + `putaway_rules` + `warehouse_order_types` | v403 | 选路唯一权威 = `strategy_sequence`；`putaway_rules.priority` 只在其内排序（与 V-25 一致） |
| W12 | `replenishment_policies` + 批次处置状态 + 劳动力标准 | v404 | 不新建 `supply_policy` 表（V-20 已定）；处置状态不替代 `lock_code`，是生命周期层；**劳动力标准是跨域平台能力**（§15.5.5） |

> **细化口径（2026-11-29）**：W-C 拆成 **5 个可独立发布的子任务**（W10 / W11 / W12a / W12b / W12c），外加 **W8.1 容量补口**。每个子任务 = 1 个迁移（或既有迁移增量）+ 1 组 yaml + 1 个开关参数（默认关闭；纯只读能力如 W12c 不设开关）+ 1 个独立测试文件；任一子项可单独回滚。推荐顺序：**W10 → W8.1 → W11 → W12a → W12b → W12c**。
> 共同前提：只增表/列、不回溯历史数据（§15.7-5）；yaml 先声明再生成 DDL（DS-01）；枚举只走 `enum_values`（DS-02）；`asset_rule_params` / `asset_rule_codes` 仍是唯一真源，本文只登记码与消费点。
> **编号声明**：本节引用的 MD-37～MD-40 与 SOT-28～SOT-36 为拟新增编号，落地对应子项时同步补登记到主数据册（守卫表 / 单一事实矩阵），编号一经使用不再复用。

#### 15.5.1 W10 危险品与存储条件（v402）

**改动文件**

| 文件 | 改动 |
|---|---|
| `meta/schemas/storage_conditions.yaml` | 新建（库位域主数据） |
| `meta/schemas/dangerous_goods.yaml` | 新建（物料域，与 `items` 1:1） |
| `meta/schemas/items.yaml` | 追加 `storage_condition_id`（物料温区权威，可空） |
| `meta/schemas/location_class.yaml` | 追加 `storage_condition_id`（可空弱引用） |
| `meta/migrations/v402__wms_dg_storage_conditions.py` | 建表 + 枚举 + 参数播种（模板同 v400/v401） |
| `meta/services/work_execution_service.py` | 上架/合位入口追加 DG 隔离与温区校验（默认 off） |
| `meta/tests/service/test_wms_dg_storage.py` | 新建 |

**字段（权威定义见主数据册 §4.10.4，本节只列实现要点）**

- `storage_conditions`：`code` / `name`（唯一）/ `temp_min` / `temp_max` / `humidity_max` / `zone_flag` / `status`。
- `dangerous_goods`：`item_id`（唯一，1:1）/ `un_no` / `hazard_class`（必填）/ `packing_group` / `segregation_group`（必填）。**不存温区**（温区权威在 `items.storage_condition_id`，见 SOT-29）。
- `location_classes.storage_condition_id`：库位分类声明的温区；为空 = 不限制（零行为突变）。
- **体积上限不新增列**：消费既有 `location_classes.usable_volume`（+ `usable_height/width/depth`、`volumetric_method`）；v402 只补 `location_classes.allow_capacity_override`（C-2）。
- **存储条件权威在物料**：`items.storage_condition_id`（v402 加列，可空）；`dangerous_goods` 只存 UN/危害类/包装组/隔离组，不存温区。

**守卫 / 约束**

- MD-37：同一库位/同一容器内 `segregation_group` 必须全相同（**不等即冲突**：走 `container_compatibility` 默认 `equal` 模式；维度名由 `DERIVED_MIXING_DIMENSIONS` 提供）；互斥判定复用同一原语，不新建判定器。仅 `dg_segregation_mode != off` 时生效；物料未登记 `dangerous_goods` 视为无隔离组，不参与判定（不误拦）。
- MD-38：物料 `items.storage_condition_id` 与目标 `location_class.storage_condition_id` 不一致 → 温区冲突；两者任一为空不判定（缺失不误拦），仅 `storage_condition_mode != off` 时生效。
- yaml `constraints`：`item_id` 唯一；`temp_min <= temp_max`；`hazard_class` 非空。

**规则码 / 参数（随 v402 播种）**

| 码 / 参数 | 用途 |
|---|---|
| `LOC_MIX_FORBIDDEN`（复用） | 库位级隔离组互斥；`inputs.conflict_dimensions=['segregation_group']` |
| `PACK_MIXING_VIOLATION`（复用） | 容器级隔离组互斥（装箱入口，同一原语） |
| `LOC_STORAGE_CONDITION_MISMATCH`（新增，`LOC_*` 族） | 温区冲突；trace `object_type='location'`，只记两个 condition id |
| `asset.wms.dg_segregation_mode`（string，`off`） | off/warn/block；off 零查询零留痕 |
| `asset.wms.storage_condition_mode`（string，`off`） | off/warn/block |

> trace 口径沿用 SOT-E34：只记"哪条约束命中"，不写产出 HU 列表；block 判定的 trace 仍由 `_trace_blocked_rule` 在事务外补写。

**验收**

- `off`：上架含危化品也放行、`rule_traces` 零新增、业务表零查询。
- `warn`：隔离组不同 → `override`；温区不符 → `override`；任务仍 `done`。
- `block`：两类冲突分别抛 `LOC_MIX_FORBIDDEN` / `LOC_STORAGE_CONDITION_MISMATCH`，且各留 1 条 `block` trace。
- 同隔离组合位、同温区合位各 1 例放行；体积超限 `block` 拒绝、补货来源在 `allow_capacity_override=1` 时放行并留 `override`；`sync_schema --check --against snapshot` 0 漂移。

**实施口径（决策完成版，2026-11-29）**

> 本节是 W10 的可执行清单；与上文冲突时以本节 + SOT-29/SOT-36 为准。路径相对 `d:\filework\excel-to-diagram`。

**1. 词表 / 参数 / 规则码（先登记后接线）**

- `meta/core/container_rules.py`：新增 `DG_SEGREGATION_DIMENSION = 'segregation_group'` 与 `DERIVED_MIXING_DIMENSIONS = frozenset({DG_SEGREGATION_DIMENSION})`；`container_compatibility` 的词表校验改为 `MIXING_DIMENSIONS | DERIVED_MIXING_DIMENSIONS`，**`MIXING_DIMENSIONS` 本身不变**（pack_spec 仍不得声明派生维度）；`__all__` 同步。
- `meta/core/asset_rule_params.py`：新增 `PARAM_WMS_DG_SEGREGATION_MODE = 'asset.wms.dg_segregation_mode'`、`PARAM_WMS_STORAGE_CONDITION_MODE = 'asset.wms.storage_condition_mode'`；`PARAMETERS` 各 1 行（`tolerance` / `string` / `'off'`）。
- `meta/core/asset_rule_codes.py`：import 两个新参数；新增 `LOC_STORAGE_CONDITION_MISMATCH`；`RULES` 条目 = `{rule_key: control_parameter_key(PARAM_WMS_STORAGE_CONDITION_MODE), severity: 'warn', message: '物料存储条件与目标库位温区不一致'}`。

**2. yaml（先声明，后生成 DDL）**

- 新建 `meta/schemas/storage_conditions.yaml`（表 `storage_conditions`，`org_scope: mode: global`）：
  `id` / `code`(string30, required, unique, pattern) / `name`(string60, required) / `temp_min`(real, 可空) / `temp_max`(real, 可空) / `humidity_max`(real, 可空, 0..100) / `zone_flag`(string20, 可空) / `status`(active|inactive, 默认 active) / `created_at` / `updated_at`；索引 `code` 唯一 + `status`；`transitions` activate/deactivate 与对应 rules；`ui_view_config` list/form/detail；`category_config` 权限 `storage_condition:*`。唯一键 = `code`（与其它主数据一致）。
- 新建 `meta/schemas/dangerous_goods.yaml`（`org_scope: mode: global`）：
  `id` / `item_id`(integer, required, unique) / `un_no`(string20, 可空) / `hazard_class`(string20, required, `pattern: "^\\S.*$"`) / `packing_group`(string10, 可空) / `segregation_group`(string20, required, `pattern: "^\\S.*$"`) / `created_at` / `updated_at`；索引 `item_id` 唯一 + `segregation_group`；**无温区列**。
- `meta/schemas/items.yaml`：新增 `storage_condition_id`(integer, nullable, 弱引用 storage_condition)。
- `meta/schemas/location_class.yaml`：新增 `storage_condition_id`(integer, nullable, 弱引用) 与 `allow_capacity_override`(boolean, required, 默认 false)；补 `ui_view_config` 表单/详情字段。
- `meta/core/guard_registry.py`：新增 `@register('storage_condition_temp_range')`，`temp_min/temp_max` 同时非空且 `temp_min > temp_max` → 失败；`storage_conditions.yaml` 的 `guards` 引用之（跨字段校验不进 `constraints`）。

**3. 服务接线（`meta/services/work_execution_service.py`）**

- `_guard_location_rules` 在 `_check_location_mixing` 后追加 `_check_dg_segregation(task, wt, location_id)` 与 `_check_storage_condition(wt, location_id)`；固定顺序：混装 → DG 隔离 → 温区 → 容量，任一 block 即抛出。
- `_check_dg_segregation`：`mode=_rule_mode(PARAM_WMS_DG_SEGREGATION_MODE, location_id)`，`off` 直接 return（零业务查询）。候选组取 `_item_segregation_group(wt['item_id'])`，为空 return；现有组一条 SQL：`SELECT DISTINCT dg.segregation_group FROM inventory_balances b JOIN dangerous_goods dg ON dg.item_id=b.item_id WHERE b.location_id=? AND b.qty_on_hand<>0 AND dg.segregation_group IS NOT NULL AND TRIM(dg.segregation_group)<>''`。逐组用 `container_compatibility({'segregation_group': g}, {'segregation_group': candidate}, [DG_SEGREGATION_DIMENSION])` 判定；命中即 `_raise_or_trace(code=LOC_MIX_FORBIDDEN, object_type='location', object_id=location_id, parameter_code=PARAM_WMS_DG_SEGREGATION_MODE, payload/trace_inputs={'task_id','location_id','conflict_dimensions':[DG_SEGREGATION_DIMENSION],'existing_group','candidate_group'})`。
- `_check_storage_condition`：`mode=_rule_mode(PARAM_WMS_STORAGE_CONDITION_MODE, location_id)`，`off` 直接 return。物料条件取 `_item_storage_condition(wt['item_id'])`，库位条件取 `_location_storage_condition(location_id)`；任一为空 return，不等即命中；命中 `_raise_or_trace(code=LOC_STORAGE_CONDITION_MISMATCH, object_type='location', object_id=location_id, parameter_code=PARAM_WMS_STORAGE_CONDITION_MODE, payload/trace_inputs={'task_id','item_storage_condition_id','location_storage_condition_id'})`。
- 三个只读 helper（`_item_segregation_group` / `_item_storage_condition` / `_location_storage_condition`）先 `_table_exists` / `_column_exists` 判定，缺表缺列返回空；不得把 `segregation_group` 复制到 `warehouse_tasks` / `handling_units`；trace 只记约束，不写产出 HU（SOT-E34）。

**4. 迁移 `meta/migrations/v402__wms_dg_storage_conditions.py`**

- 幂等建两表（`CREATE TABLE IF NOT EXISTS`，列与 `--generate` 后的快照一致）；加 3 列前用 `PRAGMA table_info` 判列：`items.storage_condition_id`、`location_classes.storage_condition_id`、`location_classes.allow_capacity_override INTEGER NOT NULL DEFAULT 0`。
- 播种 2 个参数：在文件内复制 v401 同构的 `_do_parameters` / `_do_parameter_values`（不跨迁移导入），只引用 `asset_rule_params` 常量与默认值。
- `verify`：两表与 3 列存在、2 个参数定义 + 全局值默认 `off` → 打印 `[v402 verify] PASS`。
- `downgrade`：只删本次播种的 2 个全局参数值与参数定义，不回滚建表/加列（与既有迁移口径一致）。

**5. 快照**

```
$env:PYTHONPATH='d:\filework\excel-to-diagram'; python -m meta.tools.sync_schema --generate
$env:PYTHONPATH='d:\filework\excel-to-diagram'; python -m meta.tools.sync_schema --check --against snapshot
```

**6. 测试 `meta/tests/service/test_wms_dg_storage.py`（新建）**

- 夹具（`meta/tests/shared/work_execution_fixtures.py`）：`build_putaway_db` 表清单追加 `storage_conditions`、`dangerous_goods`；新增 `_ensure_storage_columns`（给手搓 `items` 补 `storage_condition_id`）、`add_storage_condition`、`add_dangerous_goods`、`set_item_storage_condition`。
- 用例（全部走 `confirm_task`，`task_kind='wms_putaway'`）：
  1. 两模式 `off`：隔离组不同 + 温区不同 → 成功、`task.status='done'`、`rule_traces` 零新增。
  2. `warn` DG：隔离组不同 → 成功 + 1 条 `LOC_MIX_FORBIDDEN`（`blocked=0`，`inputs.conflict_dimensions=['segregation_group']`）。
  3. `block` DG → 抛 `InventoryError.code='LOC_MIX_FORBIDDEN'` + 1 条 `blocked=1` trace。
  4. `warn` 温区（`items=2` / 库位 `=1`）→ 成功 + 1 条 `LOC_STORAGE_CONDITION_MISMATCH`（inputs 仅两个 id）。
  5. `block` 温区 → 抛 `LOC_STORAGE_CONDITION_MISMATCH` + 1 条 block trace。
  6. 同隔离组 + 同温区 → 两模式均放行且零 trace（`warn` 下也不留痕）。
  7. 物料未登记 `dangerous_goods` / 温区为空 → 不判定、不误拦。
- 命令：`python d:\filework\test.py --file meta\tests\service\test_wms_dg_storage.py` 与 `... test_work_execution_service.py`。

**7. 提交**

- 只 add 本任务文件（yaml / core 三文件 + guard_registry / service / 迁移 / 夹具 / 新测试 / 快照 / 本节 spec）；`git commit --no-verify -m "[pm-authorized] feat(wms): W10 危险品与存储条件（v402）"`；提交后 `git log --oneline -1` 取证。

**任务清单**

- [ ] T1 词表 / 参数 / 规则码登记（container_rules + asset_rule_params + asset_rule_codes）
- [ ] T2 两个 yaml + items/location_class 列 + `storage_condition_temp_range` 守卫
- [ ] T3 服务 DG / 温区守卫接线
- [ ] T4 v402 迁移（建表 / 加列 / 参数播种 / verify）
- [ ] T5 夹具扩展 + `test_wms_dg_storage.py` 七组用例
- [ ] T6 生成快照 + snapshot 0 漂移 + 两测试文件全绿
- [ ] T7 提交并取证

> W8.1（根容器计数 / 体积 / 越容）按 §15.5.7-2 / §15.5.7-8 另起独立提交，不在 W10 范围。

#### 15.5.2 W11 策略序列与上架规则（v403）

**改动文件**

| 文件 | 改动 |
|---|---|
| `meta/schemas/strategy_sequence.yaml` / `strategy_sequence_line.yaml` | 新建（有序搜索序列 + 档位） |
| `meta/schemas/putaway_rule.yaml` | 新建（候选范围） |
| `meta/schemas/warehouse_order_type.yaml` | 新建（场景入口，弱引用策略） |
| `meta/migrations/v403__wms_putaway_strategy.py` | 建表 + 枚举 + 参数播种 |
| `meta/services/putaway_strategy_service.py` | 新建，**只读建议**（不写任务） |
| `meta/tests/service/test_putaway_strategy.py` | 新建 |

**字段要点（权威定义见统一对象模型 §2.3-B）**

- `strategy_sequences`：`code` / `name` / `purpose`（putaway/removal/replenish）/ `warehouse_id` / `fallback_action`（error/any_bin/manual）/ `apply_scope`（single_item/multi_item/single_order/all）/ `status`。
- `strategy_sequence_lines`：`sequence_id` + `seq`（唯一）/ `strategy_type`（fixed_bin/empty_bin/near_pick/consolidation/fifo/lifo/fefo/lefo/qty_asc/qty_desc/location_asc/location_desc/hu_type/mix_limit）/ `params_json`（**唯一允许 JSON 的策略参数**，DS-06）/ `stop_on_hit` / `from_qty` / `to_qty` / `round_up_uom_id` / `allow_split`。
- `putaway_rules`：`code` / `scope_type`（item/item_group/category）/ `scope_ref` / `target_location_class_id` / `target_work_area_id`（二者至少一个）/ `priority` / `status`。
- `warehouse_order_types`：`code` / `name` / `scenario`（receive/putaway/pick/internal_move/count/replenish）/ `default_task_kind` / `putaway_strategy_id` / `removal_strategy_id` / `replenish_policy_id` / `allow_partial` / `status`。

**服务与接线**

- `PutawayStrategyService.suggest(item_id, qty, org_id, order_type_id=None)` → `{target_location_id, hit: {rule_id, sequence_id, line_seq, strategy_type}, candidates, fallback}`；**纯读，不写 `warehouse_task.to_location_id`**。
- 判定顺序固定（D4）：`putaway_rule` 定候选范围 → `strategy_sequence_line` 逐档筛选 → 复用 W8 容量 + W7 混装 + W10 隔离作为过滤条件 → `stop_on_hit` → 全不中走 `fallback_action`。
- 参数 `asset.wms.putaway_strategy_mode`（string，`off`）：`off` 零查询；`suggest` 只返回建议（P2 唯一支持值）。**`apply`（自动写目标位）留待 P3**，避免行为突变。
- `strategy_sequence_id` 与 `wave_template.allocation_mode` 分工不变：前者"去哪找"，后者"先取哪个"（不合并）。

**守卫**

- MD-39：同序列 `seq` 唯一；`params_json` 必须有参数 schema 注册项（登记表先于使用）；`putaway_rule.priority` 只在同一 `scope_type` 内排序，不得替代 `strategy_sequence_line.seq`。

**验收**

- `off`：建任务/确认路径零新增查询、任务字段不变。
- `suggest`：固定位 → 空位 → 合并的命中顺序可断言；`fallback_action=manual` 时返回空目标 + 原因。
- `sync_schema` 0 漂移；`wave.strategy_sequence_id` 弱引用不变。

#### 15.5.3 W12a 补货策略（v404）

**改动文件**：`meta/schemas/replenishment_policy.yaml`、`meta/migrations/v404__wms_replenishment_disposition_labor.py`、`meta/services/replenishment_service.py`、`meta/tests/service/test_replenishment.py`。

- 表 `replenishment_policies`：`target_type`（location/work_area）/ `pick_location_id` / `target_work_area_id` / `item_id` / `item_group_id` / `from_location_class_id` / `min_qty` / `max_qty` / `min_hu_count` / `max_hu_count`（可空，整托/流利架触发）/ `trigger_type`（scheduled/min_max/demand）/ `qty_rule`（fixed/to_max）/ `supply_method`（staged/kanban/direct/pick_and_go）/ `flow_direction`（issue/receipt/both）/ `staging_sequence` / `status`。
- 唯一：同一目标 + 同一物料/物料组仅一条；MD-40：`min_qty < max_qty`；`target_type=work_area` 时 `target_work_area_id` 必填。
- `ReplenishmentService.suggest(target)` 只读；参数 `asset.wms.replenishment_mode`（string，`off`，仅支持 `off`/`suggest`）；不建 `supply_policy`（V-20）。
- 验收：`off` 零查询；`suggest` 返回触发原因与建议量（`max_qty - 当前线边量`），不写任务、不写 trace。

#### 15.5.4 W12b 批次处置状态（v404）

- `meta/schemas/batch.yaml` 追加 `disposition`（enum **复用既有库存状态词表**：`unrestricted` / `inspection` / `blocked`，默认 `unrestricted`；yaml 声明状态机，迁移 `ALTER TABLE batches ADD COLUMN`）。
- 服务 `meta/services/batch_disposition_service.py`：只经动作迁移（DS-03），不允许直接 UPDATE；与 `lock_code` 分工：`lock_code` = 冻结，`disposition` = 生命周期（不互相替代）。
- 参数 `asset.wms.batch_disposition_mode`（string，`off`）：`off` 时仅建模不校验；`block` 时非 `unrestricted` 批次禁止进入上架/拣货确认（P2 首版只接上架入口）。
- 规则码：**新增 `LOC_BATCH_DISPOSITION_BLOCKED`**（`LOC_*` 族，符合 §15.6「不引入第四套前缀」约定；若 PM 裁定应另立 `INV_*` 族则二选一后不再改）——**待裁决项**。
- 验收：`off` 下非 `unrestricted` 批次照常确认；`block` 拒绝并留 `block` trace；状态迁移非法 → 拒绝；`sync_schema` 0 漂移。

#### 15.5.5 W12c 劳动力标准（**跨域平台能力**，WMS 只是消费方）

> 定位纠正：劳动力标准不是 WMS 专属。头部产品（Manhattan ActiveWarehouse Labor Management、SAP EWM Labor Management）都把"标准工时"作为与域无关的平台能力，WMS、生产、服务、月台装卸共用同一套标准与绩效口径。本项目的统一 `task` 模型正是天然载体，故本项按**平台级**设计，表与服务不放在 WMS 命名空间。

- `meta/schemas/labor_standard.yaml`（平台域）：
  - `work_type`（必填）：**唯一词表在 `meta/core/work_types.py::WORK_TYPES`**；其中 WMS 子集必须等于 `task_kind` 枚举（同源生成、不得另抄一份），另含非任务活动 `transport_handover`（月台装卸）。制造/服务/VAS 分别取 `production_operation` / `service_visit` / `vas_operation`。
  - `work_area_id`（可空）：SAP LM 的"同一作业在不同库区标准不同"（如巷道/温区）。
  - `item_group_id`（可空）、`uom_id`（可空）、`basis`（`per_unit` / `per_task` / `per_hu` / `per_kg`）。
  - `fixed_minutes`（每次固定）+ `minutes_per_unit`（每单位）+ `allowance_pct`（PF&D 宽放，默认 0）。
  - `valid_from` / `valid_to` / `status`；唯一 `(work_type, work_area_id, item_group_id, uom_id, basis, valid_from)`。
- 计算：`standard = (fixed_minutes + minutes_per_unit × 量) × (1 + allowance_pct/100)`；`量` 按 `basis` 取行数 / HU 数 / 重量。
- **实际时长不新建列**（SOT-34）：
  - 任务类 → `task.started_at / finished_at`；
  - 装卸类 → `transport_handover.actual_start_at / actual_end_at`（SOT-E19）；
  - 服务/生产 → 各自现有时间字段；缺失时返回 `missing=True`，不回退猜测。
- `meta/services/labor_standard_service.py`：只读 `estimate(work_type, qty, uom_id=None, work_area_id=None, item_group_id=None, actual_minutes=None)` → `{standard_minutes, performance, basis, missing}`；**不改任务、不写 trace、不参与任何规则拦截**。
- 参数：无。只读估算不设开关，避免"字段存在但无人读"。
- P2 明确不做：排班/考勤、绩效奖金与激励、AI 实时监控、间接工时（清洁/会议/培训）采集——这些属于 LMS 完整域，留 P3。

**验收**：跨域 3 个 `work_type`（WMS / 生产 / 月台）各 1 例命中；`allowance_pct` 计算可断言；未命中 `missing=True` 不抛错；确认路径零额外写入。

#### 15.5.6 头部产品比对补充项（2026-11-29 研究）

> 对标：SAP EWM（存储类型搜索序列 / Labor Management）、Dynamics 365 SCM（位置指令 / Location stocking limits / 补货越容开关）、Manhattan（Labor Management / Cartonization / Load Builder）、Oracle WMS（分配方法 / 二次排序）。仅列与本方案有差异且需要裁决的项。

| # | 缺口 | 头部做法 | 裁决 | 落点 |
|---|---|---|---|---|
| C-1 | **体积容量未校验**：W8 只校 HU 数 / 数量 / 重量；`location_classes.usable_volume` 与 `volumetric_method` 已存在但未消费，`handling_units.volume` / `items.volume` 也未参与占用 | D365 Location stocking limits；SAP HU 体积；Manhattan 立方 | **必做（P2，W-C 首批）**：**不新增列**，消费既有 `usable_volume`；`_check_capacity` 增体积分支，占用 = 根 HU `volume` + 散货 `items.volume × qty`（读时派生），默认 `off` 不影响现值 | W8.1 增量 + `work_execution_service._check_capacity` |
| C-2 | **补货不允许越容**：D365 库位档案可"允许补货超过最大容量"，我们只有全局 block | D365 `Allow replenishment over capacity` | **必做（P2）**：`location_class.allow_capacity_override`（bool，默认 0）；仅 `wms_replenish` 来源在超容时放行并留 `override` trace，上架仍拦 | v402 列 + W8/W12a 接线 |
| C-3 | **处置状态与库存状态双源风险**：`batches.disposition` 与 `inventory_balances.stock_status` 都可表达"不可用" | SAP 批次状态 + 库存类别；D365 库存状态 | **必做（P2 守则，SOT-32）**：`disposition` **复用既有三值词表** `unrestricted / inspection / blocked`（不新建 available/quarantine 第二套枚举）；与 `stock_status`、`lock_code` 取"最严"（blocked > inspection > unrestricted），三者同时放行才可过账 | W12b 校验 + 单测 |
| C-4 | **物料—库位级容量上限缺失**：D365 支持库位 / 库位档案 / 物料三级限制 | D365 三级 stocking limits | **P3**：暂不建 `item_location_limits`；先用库位分类级，多物料混放投诉后再立项 | 不纳入 v402 |
| C-5 | **危险品库位最大允存量 / 应急信息**：SAP EHS、D365 有危险品上限与应急联系 | SAP EHS / D365 | **P3**：W10 首版只做隔离组 + 温区；库位最大允存量与应急字段留给合规需求触发 | 不纳入 v402 |
| C-6 | **策略表与 P3 研究冲突**：SAP/D365 确有策略表（搜索序列 / 位置指令），但本项目 [P3 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-p3-prioritization-2026-11-27.md) 判定"不建表、只扩枚举" | SAP 存储类型搜索序列；D365 位置指令 | **待裁决**：建议先做枚举（`lefo` / `qty_*` / `location_seq`，P3-B），`strategy_sequences` / `putaway_rules` 推迟到"≥2 仓且策略不同"；若维持 P2，则 W11 独立发布、默认 `off` | W11 |
| C-7 | **劳动力被误设为 WMS 专属** | Manhattan / SAP 均为平台级 LMS（标准 + 排班 + 激励一体） | **已修正**：见 §15.5.5，标准工时表跨域，WMS 只是消费方；排班/激励留 P3 | W12c |
| C-8 | **补货只按数量触发**：头部支持整托 / 最小 HU 数触发（托盘流、流利架） | SAP / D365 / Manhattan | **必做（P2）**：`replenishment_policies` 增 `min_hu_count` / `max_hu_count`（可空），与 `min_qty/max_qty` 并列，先触发者生效 | W12a |
| C-9 | **上架 `near_pick` 无距离数据** | SAP/Oracle 用 zone / velocity；D365 用指令序列 | **按现有字段实现**：用 `locations.pick_sequence` / `location_class.pick_sequence` 作"近拣"排序，不新建坐标；无值时降级为库位序 | W11 |
| C-10 | 任务交错 / 交叉月台 / 无波次 | Manhattan / D365 均支持 | **不做（P3/P4）**：与现有 task/wave 模型改造面过大，ROI 未验证 | 记录否决 |

#### 15.5.7 单一事实审视（SOT 审计，2026-11-29）

**新增事实登记（拟 SOT-28～SOT-36）**

| # | 事实 | 唯一权威 | 派生 / 投影 | 禁止 |
|---|---|---|---|---|
| SOT-28 | 危险品属性（UN 号 / 危害类 / 包装组 / 隔离组） | `dangerous_goods`（与 `items` 1:1） | 服务读时按 `item_id` 解析 | 在 `items` / HU / 任务上复制 hazard 或 segregation；用库位标签承载 |
| SOT-29 | 物料存储条件 | `items.storage_condition_id` | 与 `location_class.storage_condition_id` 读时比对 | 在 `dangerous_goods` 再存温区；库位/批次复制条件 |
| SOT-30 | 上架选路顺序 | `strategy_sequence_lines.seq`（由 `warehouse_order_types.putaway_strategy_id` 选中） | 命中结果只作建议返回，不落任务 | `putaway_rules.priority` 越权替代 `seq`；`work_area.priority` 参与选路 |
| SOT-31 | 补货水位 / HU 阈值 | `replenishment_policies` | 触发判定与建议量读时计算 | `work_area` / `wave` / 线边另存 min/max/HU 阈值 |
| SOT-32 | 批次生命周期状态 | `batches.disposition`（复用 `unrestricted/inspection/blocked`） | 与 `inventory_balances.stock_status`、`lock_code` 取最严（读时） | 新建第二套枚举；用 `disposition` 覆盖余额状态或冻结码 |
| SOT-33 | 标准工时 | `labor_standards`（跨域 `work_type`） | `standard = (fixed + per_unit×量)×(1+allowance)` 读时算 | 任务/工单/月台表落 `standard_minutes`；按域各建一套标准表 |
| SOT-34 | 实际工时 | 任务类 `task.started_at/finished_at`；装卸类 `transport_handovers.actual_start_at/actual_end_at` | `performance = standard / actual` 读时算 | 新建 `actual_minutes` 列；确认时回写标准工时 |
| SOT-35 | 库位体积上限 | `location_classes.usable_volume`（+ `usable_height/width/depth`、`volumetric_method`） | 占用 = 根 HU `volume` + 散货 `items.volume × qty_on_hand`（基本单位口径）；空值按 0 并标 `missing`，不二次估算 | 新增 `max_volume`；写"当前体积"列；按容器类型二次估算 |
| SOT-36 | 混装维度词表 | `MIXING_DIMENSIONS` + 派生维度注册 `DERIVED_MIXING_DIMENSIONS` | 服务把行/物料解析成维度值后比较 | 各服务硬编码维度字面量；为危险品另建比较器 |

**审计修正（已回写前文章节）**

1. **体积不建新列**：C-1 改为消费既有 `usable_volume`；`volumetric_method` 只决定写入时 HU `volume` 如何计算，不改变读时占用口径（SOT-35）。散货体积按 `items.volume`（基本单位）× `qty_on_hand`，空值按 0 并返回 `missing` 标记，不猜测。
2. **HU 数占用按根容器**：W8 现有 `_location_occupancy` 用 `COUNT(*)` 会把嵌套子箱重复计数；**W8.1 改为 `parent_hu_id IS NULL`**，与容器树唯一权威一致（默认 off，零行为影响，随 v402 同批提交）。
3. **温区权威移到物料**：存储条件挂 `items.storage_condition_id`，`dangerous_goods` 不存温区——否则无危险品的冷链物料无法声明存储条件（SOT-29）。
4. **隔离组不是确认行字段**：`segregation_group` 不在 `warehouse_task` / HU 上，不能直接塞进 `MIXING_DIMENSIONS`（违反 W5"只收真实存在字段"）。设 `DERIVED_MIXING_DIMENSIONS`，由服务读时从 `dangerous_goods` 解析后注入 `container_compatibility`，唯一真源仍是 `dangerous_goods`，不复制到任务/HU（SOT-28/36）。
5. **`allow_mixed_status` 不得成假能力**：W7.1 把 `stock_status` 纳入混装词表（来源 `warehouse_task.stock_status`），并消费既有 `location_classes.allow_mixed_status`。
6. **处置状态复用词表**：`batches.disposition` 取 `unrestricted/inspection/blocked`，不建 `available/quarantine/unavailable` 第二套；三者取最严（SOT-32）。
7. **劳动力标准解析优先级**：`work_area+item_group+uom` > `work_area` > 仅 `work_type`；同层取 `valid_from` 最新；`work_type` 词表唯一真源 `meta/core/work_types.py`，`task_kind` 是其子集（SOT-33/34）。
8. **容量越容是能力不是模式**：`allow_capacity_override` 只对 `wms_replenish` 来源抑制 block；模式仍只由 `asset.wms.location_capacity_mode` 解析，不产生第二个开关。
9. **上架链单一**：`order_type → strategy_sequence → putaway_rules`（候选范围）→ W8/W7/W10 过滤；`work_area.priority`、`wave` 均不参与选路（SOT-30）。
10. **补货水位单一**：min/max 与 HU 阈值只在 `replenishment_policies`，触发取"先到者"；建议量读时计算，不落"当前线边量"列（SOT-31）。

**实施顺序（SOT 修正后）**：`W10（yaml + items 列 + 参数）→ W8.1（体积 / 根容器计数 / 越容，独立提交）→ W11 → W12a → W12b → W12c`；每项独立提交，W8.1 测试并入 `test_work_execution_service.py`。

**W-C 待裁决（不阻塞 W10/W11 开工）**
1. W12b 新码归属：`LOC_BATCH_DISPOSITION_BLOCKED`（默认，遵守 §15.6 码族约定）vs 另立 `INV_*` 族（二选一，登记后不得再改）。
2. W12 是否拆成 v404/v405/v406 三个迁移（当前方案：一个 v404 含三张表/列，子项独立提交）。
3. `storage_conditions` 是否允许直接挂在 `locations`（当前：只挂 `location_class`，不新增第三处引用）。
4. **W11 策略表去留**（C-6）：维持 P2 建表（独立发布 + 默认 off），还是按 P3 研究降级为"只扩枚举"，表结构等"≥2 仓且策略不同"再建。

**W-C 验收命令模板**

```
python d:\filework\test.py --file meta\tests\service\test_work_execution_service.py
python d:\filework\test.py --file meta\tests\service\test_wms_dg_storage.py
python d:\filework\test.py --file meta\tests\service\test_putaway_strategy.py
python d:\filework\test.py --file meta\tests\service\test_replenishment.py
python d:\filework\test.py --file meta\tests\service\test_batch_disposition.py
python d:\filework\test.py --file meta\tests\service\test_labor_standard.py
$env:PYTHONPATH='d:\filework\excel-to-diagram'; python -m meta.tools.sync_schema --check --against snapshot
```

**W-C 明确不做**：不做自动上架 `apply`、不做危险品隔离矩阵 UI / 库位最大允存量 / 应急信息、不做补货执行（只给建议）、不做处置状态默认拦截、不做劳动力排班 / 考勤 / 激励 / 间接工时采集、不做物料—库位三级容量限制（P3）、不做任务交错 / 交叉月台 / 无波次（P3/P4）、不回溯历史批次/库位数据。

### 15.6 参数与规则码登记（v401 内容）

> 按 SOT-E33：**本文只登记参数码与消费点**；类型、默认值、severity、message 的唯一真源是 `meta/core/asset_rule_params.py` 与 `meta/core/asset_rule_codes.py`（+ v401 播种），此处复述即违规。

| 参数码 | 消费点 | 作用 |
|---|---|---|
| `asset.wms.hu_max_nesting_depth` | W3 守卫 | 容器嵌套深度上限 |
| `asset.wms.location_capacity_mode` | W8 | 库位容量校验总开关（off/warn/block） |
| `asset.wms.location_mixing_mode` | W8 同族 | 库位级混装校验总开关 |
| `asset.wms.mixing_trace_enabled` | W7 | 混装命中是否写 `rule_traces` |

> W-C 参数（`dg_segregation_mode` / `storage_condition_mode` / `putaway_strategy_mode` / `replenishment_mode` / `batch_disposition_mode`）随 §15.5.1–§15.5.5 各自迁移播种，**不并入 v401**；本表只保留 W-B 已落地部分。

| 规则码 | 判定点 | 命名来源 |
|---|---|---|
| `LOC_MIX_FORBIDDEN` | 库位级混装冲突（`allow_mixed_*`） | **复用**基础 spec MD-09 既有码，不另造 |
| `LOC_CAPACITY_EXCEEDED` | 库位容量超限（SOT-26 + SOT-27） | 与 `TM_DOCK_CAPACITY_EXCEEDED` 同族但不共用 |
| `PACK_MIXING_VIOLATION` | 容器级混装冲突（`mixing_constraint`） | `PACK_*` 族；与 `PACK_SPEC_UOM_MISMATCH` 语义不同，不得合并 |

> 码族约定：库位级 `LOC_*`、容器/包装级 `PACK_*`、运输 `TM_*`；禁止再引入 `WMS_*` 第四套前缀。

### 15.7 明确不做

1. 不新增空间层级（不加 Storage Section / Zone 表），ABC 用 `location_class` + `work_area`。
2. 不把 `mixing_constraint` 改造成 AST 规则；只有复合条件（危险品+例外）才进 `spec-rule-model`。
3. 不给 `rule_traces.decision` 加值；分箱结果不进 trace。
4. 不改 `uom_conversions` 与 `qty_per_parent` 的现有语义（SOT-23 只登记权威）。
5. 不回溯迁移历史脏数据；守卫只拦新写入。
6. 不触碰工作区其他未提交文件（仅提交本任务文件）。
7. 不新增第二份维度词表：`MIXING_DIMENSIONS`、守卫、服务、spec 任一处出现字面量列举即视为缺陷（W2/W5/W6 共用同一常量）。
8. 不为"库位当前占用"新增列：一律按 SOT-27 读时聚合。

### 15.8 验收命令（唯一入口）

```
python d:\filework\test.py --file meta\tests\service\test_wms_masterdata_guards.py
python d:\filework\test.py --file meta\tests\service\test_container_rules.py
python d:\filework\test.py --file meta\tests\service\test_work_execution_service.py
python d:\filework\test.py --file meta\tests\service\test_transport_rule_model.py
```

四项全绿 + `sync_schema --check` 0 漂移，方可提交（`[pm-authorized]`，中文 message）。

### 15.9 风险与回滚

| 风险 | 缓解 |
|---|---|
| 守卫误拒历史合法配置 | 守卫只在 create/update 生效；上线前用测试库全量跑一遍 `pack_specs` / `handling_units` 现有数据 |
| 容量校验改变上架成功率 | 参数出厂为关闭态；先切 `warn` 观察 trace 再切 `block` |
| 原语替换导致装箱结果变化 | 同一次提交内先断言"新旧分组结果集合相等"，绿后立即删旧实现（不得跨提交并存） |
| 回滚 | W-A 删 yaml `guards` 条目即回滚；W-B 把参数改回 `off` 即回滚（无需回滚迁移） |

