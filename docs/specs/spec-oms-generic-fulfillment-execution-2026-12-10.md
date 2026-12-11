# 通用履约执行体系（多态来源 · 任务编排 · 通道适配）

> 状态：**评审稿 v10（2026-12-10 增补 §11 执行层对象关系、§12 Oracle Fusion 深挖（含 §12.9 Service↔SCM 集成、§12.10 外包执行与工时、§12.11 混编用工与工时复核）、§13 单一事实规约（含 §13.7 审视、§13.8 实现方案、§13.9 内外统一边界、§13.10 HCM 前瞻边界、§13.11 时间与考勤统一模型、§13.12 HCM 协同分工、§13.13 实施顺序与整体复核、§13.14 单一事实 × 元数据模型驱动审视）、§14 同业对照、§15 服务履约编排、§16 服务履约执行双链路、§17 物料维度（批次 / SN / HU））**；§17 已落地（commit a222389c：验收 65/66/68/69，巡检 C22–C24，无 DDL；验收 67 由发运过账 SN 数量守恒校验覆盖，用例见 `test_serial_ship_gate.py`）
> 日期：2026-12-10
> 范围：履约域通用化——来源单据多态、编排复用 Gen2 任务体系、执行通道适配；覆盖销售订单、调拨、服务采购、销售退货四类来源。Decomposition 与 Change Processing 为规划项（本篇给协议，不排实现）。
> 上游规格：`docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md`（§2.6 履约执行对照、§6 履约、§10 编排；本篇不重复其结论，只做通用化增量）
> 任务体系：`docs/specs/task-two-generation-convergence/spec.md`、`docs/specs/spec-unified-task-mobile-execution-2026-12-04.md`
> 代码依据：
> - `meta/schemas/{fulfillment_order,fulfillment_order_line,fulfillment_pickup,fulfillment_pickup_line,task,workflow_run,task_template,task_kind_profile}.yaml`
> - `meta/core/{workflow_engine,task_executor_adapter,task_state_machine,task_assignment,child_task,decision_effect}.py`
> - `meta/services/{fulfillment_routing_service,fulfillment_templates,pickup_service,delivery_change_service,sales_order_fulfillment_service}.py`

---

## 0. 实现契约摘要（实现期只读本节）

| # | 问题 | 结论 |
|---|---|---|
| 0.1 | 履约通用化是"一张万能表"还是"一套内核" | **一套内核**：履约行 + 任务编排 + 通道适配三层通用；来源单据是行的多态引用，不追求所有业务共用一张表 |
| 0.2 | 通用层边界 | 通用 = `fulfillment_orders/lines`（业务执行单据族）+ Gen2 `tasks/workflow_runs`（编排执行）+ 通道适配器。**不新建第二套执行引擎** |
| 0.3 | 来源建模 | 新增 `source_object_type` + `source_object_id`（头）与 `source_line_object_type` + `source_line_id`（行）；`order_id` / `order_line_id` 降级为兼容列，双写一个版本后移除 |
| 0.4 | 执行方式建模 | 新增 `execution_channel`（ship/pickup/receipt/acceptance/onsite）+ `direction`（outbound/inbound）；`fulfillment_type` 冻结为兼容标签，不再扩展 |
| 0.5 | 来源差异放哪 | 放元数据注册表 `fulfillment_source_profile`（敞口口径 / 校验 / 回写 / 允许通道 / 完成口径），**服务内不写 if source_type ==** |
| 0.6 | 编排与任务 | 直接复用 `workflow_engine.start_run` 建 run + `tasks`（`doc_ref_type='fulfillment_order_line'` 挂行），执行走 `task_executor_adapter`，回写只经 BO Action → 声明式迁移 |
| 0.7 | 行级任务计划（Fusion Orchestration Plan 等价物） | **不建表**：只读聚合 `workflow_runs + tasks + deps + task_events`，新增查询 API |
| 0.8 | 调拨的角色 | 区分 demand / supply：调拨作为需求来源 → 建履约单（`source_object_type=transfer_order`）；调拨作为销售订单的供应方式 → 只做任务节点 `supply_ref`，**不再套第二张履约单** |
| 0.9 | 服务履约 | 三层：履约行（计划）→ 服务计划行/工单（执行）→ 验收事实；支持按次/工时/里程碑/金额四种模式；**验收才解锁开票**，详见 §15 |
| 0.10 | 销售退货 | 不建新单据族：`source_object_type=sales_order`（原单）+ `direction=inbound`，可退数量由来源口径提供；任务链 receipt → inspection → credit |
| 0.11 | 状态机 | 行状态机不变；`transitions` 增加 `applies_to`（按来源类型/通道过滤），防止提货全开状态被调拨/退货继承 |
| 0.12 | 头状态 | 继续走 `RollupSpec` 派生 + `fulfillment_derived_at` 水位；完成口径由 `fulfillment_source_profile.completion_basis` 决定 |
| 0.13 | 拆行（Decomposition） | **规划项**，协议见 §7：规则对象 + 幂等键 + 与寻源/路由的顺序，本期不实现 |
| 0.14 | 变更处理（Change Processing） | **规划项**，协议见 §8：影响评估 + 三档处置（可改 / 撤销重建 / 仅拦截）+ 任务重排，本期只落台账字段 |
| 0.15 | 迁移次序 | v486 加多态来源与通道字段（可空）→ 回填 → 双写 → v487 收紧必填 → 后续版移除 `order_id` |
| 0.16 | 服务双链路（销售 / 采购） | 两条链**不共用验收载体**：销售侧验收 = 客户签字 + 计划行 `accepted_qty`（解锁 billing）；采购侧验收 = `receipt_lines`（`schedule_kind='service'`，解锁 2-way/3-way 发票匹配）。**采购服务不派内部工单**，执行主体是供应商；G-2 由"扩 `schedule_id` target"改为"不建挂载点"，详见 §16 |
| 0.17 | Oracle 深挖增量 | ①任务级 hold（`SCHLD_ALL`/`RESRV_ALL`/`SHIP_ALL`/`INVOICE_ALL`）采纳为任务元数据；②变更重排白名单采纳进 §8；③采购服务进度付款缺"金额/百分比"口径 → **G-11**（字段级，`purchase_order_lines.service_progress_basis` + `purchase_order_schedules.promised_amount/percent` + `receipt_lines.accepted_amount`）；④不引入 bill-only 销售订单与自开票；详见 §12.4–12.8 |
| 0.18 | Service↔SCM 集成边界 | Fusion Service 只发起需求（part requirement），**不拥有库存/发运/收款**：备件走 OM 销售订单 + DOO（drop ship / back-to-back / 预留三分支）；库存件→调拨单、采购件→采购需求；RMA 返修 = inbound 收货 + 资产调拨 + outbound 回运两段物流；履约对象是"资产（Install Base）+ 权益"而非物料。我方一致（`equipment`/`equipment_installation`/`serial_number` + `sla_coverage`），缺**费用覆盖比例** → 补强 **G-5**；详见 §12.9 |
| 0.19 | 外包执行与工时登记 | **已存在、不新建**：内部工时 = `time_entry`；用工型外包 = `external_work_order` + `timesheet` + `external_worker_invoice`；生产工序委外 = `work_order_operation.is_outside_processing` + 委外 PO。需补三点：①服务工单整单外包 `work_order.execution_mode` + `outsourced_party_id`（**G-13a**）；②工时区分作业/差旅 `time_entry.labor_type`（**G-13b**）；③工单费用汇总 → 服务计费（并入 **G-5**）；详见 §12.10 |
| 0.20 | SSOT 审视与实现方案 | 审视发现 F1–F9（§13.7）+ F10–F12（§13.10 前瞻），其中 **F1（采购实收真源 delivery_lines vs receipt_lines）、F2（accepted_qty 身份）为硬冲突**，须先修；实现按 P0–P7 分阶段，红线=数量/状态/验收/开票/工时五类写入口唯一；详见 §13.7–§13.13 |
| 0.21 | 内外工时与执行对象统一边界 | **按用工模式分治**：A 混编劳务（与员工同岗）统一执行与工时载体（`resource.resource_kind='external'` + `time_entry`，`timesheet` 仅汇总）；B 派工型外包保留 `timesheet` 独立提交；C 结果型外包不记外部人员工时；`work_order` 与 `external_work_order` 不合并，只统一任务与验收契约；详见 §13.9 |
| 0.22 | Fusion 混编用工复核 | Fusion **不建两套人员 / 工时对象**：人员类型是属性（Employee / Contingent Worker / Nonworker），T&L 是「所有 worker 的单一工时入口」且被 Payroll / Project Costing / Costing / Absence 多消费者共享；FS Debrief（labor + travel）原生进 time card；第三方现场资源与自有技师同一调度体系；Outside Processing 收货自动回报工序完成、不记内部工时。**校验结论：§13.9 分治正确**，仅需补消费者清单与「A 模式 `timesheet` 只汇总」约束（G-13c）；详见 §12.11 |
| 0.23 | HCM 前瞻边界（Payroll / Absence） | **不影响主体方案**：HCM 是**下游消费者 + 可用性提供方**，不是执行事实写方。①薪酬（pay rate）永不进入履约域，成本/计费只认 `external_rate_source` / `rate_card`；②缺勤只落 `resource_availability`（`source='hr'`、`availability_type='unavailable'`），不写 `time_entry`、不改任务状态。新增审视 F10–F12、C20 与验收 44–46；详见 §13.10 |
| 0.24 | HCM T&L 统一口径 | HCM 已确认规划 Time & Labor（考勤 + 工时）。**统一契约、分层归属**：L1 原始采集留执行域（`time_entry`，带工序/任务上下文）→ L2 考勤结算归 HCM（班次/请假/加班认定）→ L3 成本计费只读。不并表、不双写：`time_entry` 增 `source_system` + `origin_key`（唯一）/`started_at`/`ended_at`/`ot_minutes`/`approval_*`；`timesheet` 与 HCM time card 两链互不替代；开关 `hcm_time_sync` 三级；新增 F13–F15、C21、P7、验收 47–52；详见 §13.11 |
| 0.25 | HCM 协同分工 | HCM Agent **主责**：员工/外部用工主数据、考勤采集（打卡/班次/排班）、时间认定（有效工时/加班）、请假、薪酬；**不参与**任务/工序状态、`time_entry`、成本、计费、`timesheet`、pay rate。履约侧主责 L1 采集、成本归集、服务计费、劳务结算。跨域仅走接口 + `origin_key`，互不改表；P7 前置 3 个契约冻结点（`origin_key` 格式 / 审批词表 / 假别映射）；详见 §13.12–§13.13 |
| 0.26 | 元数据模型驱动审视 | 在第一维（唯一写入口）之上补第二维：**来源/通道差异必须由 `fulfillment_source_profile` 注册表驱动，枚举/只读/派生声明必须写在 YAML，缺失即 fail-closed**。新增 F16–F19：F16 profile 未建表无种子（P2 必须前置补建）；F17 7 个新枚举未声明；F18 派生/投影字段未强制 `readonly_always`；F19 `resource.org_id/cost_center_id` 与 HCM `assignment.org_unit_id` 定位分工而非同步（不建外键、不双写）。新增验收 59–64、落地要求 M1–M6（P6 扫描不新增 C 编号）；详见 §13.14 |

**一句话**：履约的通用性 = 多态来源 + 任务编排 + 通道适配；执行引擎只允许有一套（Gen2 任务体系）。

---

## 1. 结论与边界

### 1.1 三层通用（与 Fusion DOO 的映射）

| 层 | Fusion | 我方 | 复用方式 |
|---|---|---|---|
| 业务执行单据 | fulfillment line | `fulfillment_order` / `fulfillment_order_line` | 扩展多态来源，不重建 |
| 编排与任务 | orchestration process / task | `workflow_runs` / `tasks` / `task_events` | 原样复用，只补查询与词表 |
| 执行通道 | task types → Shipping/Receiving/Billing | `execution_channel` + 通道适配服务 | 按通道注册，禁止通道逻辑回流到履约服务 |

### 1.2 非目标（本篇明确不做）

- 不把 `work_order`、`receipt_line` 合并进 `fulfillment_order_line`（沿用主规格 §0.16 执行锚点结论，只通过 `doc_ref` 挂任务）。
- 不实现 Fusion 级自动拆行与变更重编排（列入 §7 / §8 规划）。
- 不新增执行引擎、任务表、状态账本；一切执行状态落在 Gen2 任务体系。

---

## 2. 现有底座盘点（复用而非新建）

| 能力 | 现状 | 结论 |
|---|---|---|
| 任务实体 | `tasks` 11 态（pending/ready/claimed/in_progress/blocked/waiting_approval/done/failed/cancelled/skipped/dead），`task.yaml` L47-53 | 原样复用 |
| 任务挂接业务对象 | `tasks.doc_ref_type` / `doc_ref_id`（`task.yaml` L196-210） | 作为履约行/单的多态挂接点，不新增外键 |
| 流程实例 | `workflow_runs` **刻意无 status**，进度由子任务聚合（`workflow_run.yaml` L4-8） | 原样复用；履约单 `workflow_run_id` 已存在 |
| 建任务 | `workflow_engine.start_run`（L221）按节点插 tasks、由 edges 生成 deps；`child_task.ensure_task` 补派生任务 | 唯一入口，服务不得自插 tasks |
| 执行派发 | `task_executor_adapter`（human→收件箱、system/cron→BO Action、webhook/agent→停等） | 唯一派发点 |
| 状态迁移 | `task_state_machine.TASK_ACTIONS`（claim/start/decision/reassign/hold/resume/withdraw/cancel） | 原样复用 |
| 回写业务 | 终态事件 `task_events` → `workflow_engine.advance_run/advance_doc`；审批"先生效后完成" `decision_effect` | 履约回写只走这条链 |
| 路由 | `fulfillment_routing_service.start_fulfillment_run`（匹配键 → workflow_key → start_run） | 升级匹配键（见 §3.5） |
| 履约派生 | `RollupSpec` + `fulfillment_derived_at`（CAP-29） | 原样复用，完成口径参数化 |

结论：任务体系已具备"执行引擎"全部要素，本 spec 不新建任何执行对象。

---

## 3. 目标模型

### 3.1 `fulfillment_order` 变更（头）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `source_object_type` | string | 是（v487 起） | `sales_order` / `transfer_order` / `sales_return` / `service_order` |
| `source_object_id` | int | 是（v487 起） | 来源单据主键（多态，不建物理外键） |
| `execution_channel` | string | 是 | `ship` / `pickup` / `receipt` / `acceptance` / `onsite` / `remote` |
| `direction` | string | 是 | `outbound` / `inbound` |
| `source_profile_key` | string | 可空 | 命中 `fulfillment_source_profile` 的键；空则按 `(source_object_type, execution_channel)` 默认 |
| `order_id` | int | 降级可空 | 兼容列：`source_object_type='sales_order'` 时双写；v488+ 移除 |
| `fulfillment_type` | string | 冻结 | 只读兼容标签，由 `(execution_channel, direction)` 映射，不再接受新取值 |

不变式：
- `source_object_type` 与 `source_object_id` 必须同空或同非空。
- `direction='inbound'` 时不允许 `execution_channel in (ship, pickup)`。
- 一个来源单据可对应多张履约单（按通道/地点拆分），但 `(source_object_type, source_object_id, execution_channel)` 在同一来源版本内唯一。

### 3.2 `fulfillment_order_line` 变更（行）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `source_line_object_type` | string | 是（v487 起） | `sales_order_line` / `transfer_order_line` / `service_order_line` |
| `source_line_id` | int | 是（v487 起） | 来源行主键（多态） |
| `open_qty_at_build` | number | 可空 | 建行时来源行敞口快照（审计/对账用，不参与派生） |
| `order_line_id` | int | 降级可空 | 兼容列，`source_line_object_type='sales_order_line'` 时双写 |

不变式（沿用现有）：
- `Σ(未作废行的 qty_requested) ≤ 来源行净敞口`；敞口口径由 §3.4 的 `open_qty_action` 提供。
- `qty_fulfilled` 只能由核销流水 SUM 派生，不接受直接写入。
- 拆行通过 `parent_line_id` / `split_seq` / `superseded_by_line_id` 表达，数量守恒（拆后合计 = 拆前）。

### 3.3 来源注册表 `fulfillment_source_profile`（新增 schema）

元数据驱动，不让来源差异回流代码。字段：

| 字段 | 说明 |
|---|---|
| `profile_key` | 主键，如 `sales_order.ship` / `transfer_order.receipt` / `sales_return.receipt` / `service_order.acceptance` |
| `source_object_type` / `source_line_object_type` | 适用来源 |
| `allowed_channels` | 允许的 `execution_channel` 集合（JSON 数组） |
| `default_direction` | 默认方向 |
| `open_qty_action` | 敞口查询 action（`action_ref`，宿主机解释），入参来源行，返回可履约数量 |
| `validate_action` | 建单校验 action（可空） |
| `writeback_action` | 履约完成后回写来源的 action（可空） |
| `completion_basis` | `fulfilled_qty` / `delivered_qty` / `accepted_qty`（决定头状态派生口径） |
| `enabled` | 开关 |

约束：
- `allowed_channels` 与 §3.1 的 `direction` 做交叉校验（inbound 只允许 receipt/acceptance）。
- `open_qty_action` 必须返回数字，且实现侧负责"已占用（含在途履约行）"扣减。

### 3.4 编排与任务复用（不新增表）

- 履约单建单只做业务分组与来源校验（保持 `fulfillment_order_service` 现状）。
- 编排入口：`fulfillment_routing_service.start_fulfillment_run` 的匹配键升级为
  `(source_object_type, execution_channel, direction, item_type, delivery_mode, site_id)`。
- 任务与行关联：`tasks.doc_ref_type='fulfillment_order_line'`，`doc_ref_id=line.id`；头级任务用 `doc_ref_type='fulfillment_order'`。
- 任务计划查询（新增只读 API）：`GET /api/fulfillment-orders/{id}/plan` 返回
  `{run: {...}, lines: [{line_id, tasks: [{task_id, task_kind, status, deps, executor_type}]}], exceptions: [...]}`，数据来自 `workflow_runs + tasks + task_events`，不落新表。
- `task_kind` **不新增履约专属词表**（修正 v1 初稿）：现有 14 值已覆盖通道动作——`wms_pick` / `wms_pack` / `wms_putaway` / `wms_count` / `wms_inspection`（仓内）、`acceptance`（验收）、`service_visit`（上门/现场）、`data_collection`（补录）。履约接入只需在 `task_kind_profiles.allowed_doc_ref_types` 放开 `fulfillment_order_line` / `fulfillment_order`，按通道映射既有 kind（见 §11.2）。
- 任务挂接原则：**有中间执行单据就挂中间单据**（`delivery_line` / `work_order_operation`），只有无中间单据的直落通道（`pickup`、无工单的 `acceptance`）才挂 `fulfillment_order_line`。

### 3.5 执行通道适配

| 通道 | 承担服务 | 核销事实 | 说明 |
|---|---|---|---|
| `ship` | `shipment_service` / `delivery_*` | `delivery_line`（`fulfillment_line_id` 真源） | 现有链路不动 |
| `pickup` | `pickup_service` | `fulfillment_pickup_lines`（只 INSERT） | 现有链路不动 |
| `receipt` | 收货/调拨收货（复用 delivery 收货侧或 receipt 视图） | 实收流水 | 调拨 demand、退货 inbound 共用 |
| `acceptance` | 服务验收（新增薄适配） | 验收记录 | 无库存、无库位；不写 `location_id` 语义 |
| `onsite` / `remote` | 现场/远程服务任务 | 任务终态 | 只走任务，不产生库存事实 |

原则：通道适配器只负责"产生核销事实"，状态推进一律回调履约行的声明式迁移；通道不得直接 UPDATE 行状态。任务挂接键与对象边界见 §11。

---

## 4. 状态机与派生

### 4.1 行状态机按上下文收窄

- 现有 `fulfillment_order_line.yaml` 的 `partial` / `complete` 已扩到 `[pending…delivered, picked_up, partially_fulfilled]`，是为提货通道全量开放。
- 新增 `transitions[].applies_to`（可选）：
  ```yaml
  - action: complete
    from: [...]
    to: fulfilled
    applies_to:
      channels: [ship, pickup]
      source_types: [sales_order, sales_return]
  ```
- `apply_state` 按行所属履约单的 `(source_object_type, execution_channel)` 过滤可选动作；未声明 `applies_to` 视为全局（向后兼容）。
- 效果：调拨/服务采购/退货不会继承销售发运的可达性。

### 4.2 头派生口径参数化

- 继续用 `RollupSpec` + `fulfillment_derived_at` 水位，派生输入不变（行状态集合）。
- 新增口径开关：`completion_basis`（来源 profile）决定"完成"用 `qty_fulfilled` 还是 `accepted_qty` 判定；`rejected` 是否计异常由 `rejected_is_exception` 配置。
- 头状态 `state_changed` 事件保持现有发射逻辑。

---

## 5. 任务执行契约

| 环节 | 规则 |
|---|---|
| 建任务 | 只允许 `workflow_engine.start_run` / `child_task.ensure_task`；服务内禁止 `INSERT INTO tasks` |
| 幂等 | run 用 `idempotency_key`（来源单据 + 版本 + 通道）；派生任务用 `origin_key` |
| 执行 | `task_executor_adapter` 唯一派发；human→收件箱，system→BO Action |
| 回写 | 任务终态 → `task_events` → BO Action → `apply_state`（行）/ `RollupSpec`（头）/ `writeback_action`（来源）；禁止 handler 直写业务状态 |
| 审批类 | 沿用"先生效后完成"（`decision_effect`，幂等键 `{task_id}:{attempt}`） |
| 异常 | 失败任务置 `failed` 并开异常（复用 task exception case），不回滚已产生事实 |
| 监控 | 任务计划 API 聚合 run/tasks/deps，等价 Fusion Orchestration Plan |

---

## 6. 四类来源规格

| 维度 | 销售出库 | 调拨（demand 侧） | 销售退货 | 服务采购 |
|---|---|---|---|---|
| `source_object_type` | `sales_order` | `transfer_order` | `sales_order`（原单） | `service_order` / `purchase_order`（服务类） |
| `direction` | outbound | outbound | **inbound** | outbound |
| `execution_channel` | ship / pickup | ship 或 receipt | receipt | acceptance |
| 敞口口径 | 订单行可履约量 − 在途履约量 | 调拨行待发量 | 原行可退量 − 在途退货 | 合同行待验收量 |
| 完成确认 | 签收 / 自提核销 | 收货确认 | 实收 + 质检结论 | 验收通过 |
| 库存事实 | 出库 | 调出/调入 | 退货入库（良/次品分流） | 无 |
| 典型任务链 | schedule → reserve → pack → ship → deliver | approve → ship → receive | authorize → receipt → inspect → credit | accept → invoice |
| 回写来源 | 订单行已履行量 | 调拨行已发/已收量 | 原行已退量 + 退货状态 | 采购/服务合同已验收量 |
| 明确不做 | — | 作为销售供应方式时不建履约单，只挂 `supply_ref` | 不建退货履约表 | 不落库位/库存字段语义 |

补充规则：
- 调拨双角色判定：`transfer_order` 的 `demand` 标记（或来源是补货申请）→ 建履约单；由销售订单驱动的跨仓调拨 → 供应节点，不建履约单。
- 退货不变量：`Σ退货 qty ≤ 原行已履约 qty − 已退 qty（含在途）`；质检结果只影响处置（`inventory_disposition`），不影响履约数量真源。

---

## 7. 拆行规则（Decomposition，规划项）

本期只定协议，不实现。

- **规则对象** `fulfillment_decomposition_rule`（YAML schema，元数据驱动）：`rule_key`、`version`、`priority`、`match_expr`（来源行属性）、`split_dimensions`（`location` / `ship_to` / `promised_date` / `item` / `transport_mode`）、`output_template`、`effective_from`、`enabled`。
- **输入**：来源单据头/行快照 + 命中的规则版本 + 现有履约行（防重复拆）。
- **输出**：`line_plan[] = {source_line_id, qty, location_id, promised_date, split_seq, parent_line_id}`。
- **顺序**：decomposition → sourcing（寻源决策）→ routing（选 workflow）→ `start_run`；拆行只决定"拆成几行"，不决定"从哪发"。
- **幂等**：`decision_key = hash(source_line_id, rule_version, 维度取值)`，写入行上已有 `decision_key`；重放返回既有行。
- **不变量**：拆后 `Σ qty = 拆前敞口`；拆行不改变来源侧已占用数量。
- **灰度**：规则按 `effective_from` + `enabled` 生效；无规则命中时退化为"一行一单"（现状行为）。
- **验收**：同一来源行重复触发不产生重复行；规则版本变更只影响新拆行，不追溯已拆行。
- **四个触发点**（Fusion 复核补充）：① 结构展开（套件/配置件按组件展开成多行）；② 寻源承诺拆分（仓、替代料、日期不同）；③ 执行期部分发运（ship confirm 部分发货）；④ 人工拆行。
- **与 Fusion 的有意分叉**：Fusion 在部分发运时**拆履约行**，让每个拆分行独立持有状态与数量；我们保持"一条履约行 + 多条交付行（1:N）"，完成量由 CAP-29 聚合。理由是交付行已是物理事实真源，再拆履约行会产生两套进度口径。若未来需要按拆分行独立寻源/独立承诺，再引入 `parent_line_id` 父子行，不在本期做。

## 8. 变更处理（Change Processing，规划项）

本期只落"变更台账字段 + 三档判定接口"，重编排不实现。

- **变更来源**：来源单据变更事件、外部系统回写、人工改址/改期/改量/取消。
- **影响评估**：沿 `source_line → fulfillment_line → tasks → reservation / delivery / pickup` 计算影响集，输出
  `{changed_fields, affected_lines, affected_tasks, affected_facts}`。
- **三档处置**（复用 `delivery_change_service` 的 editable / void_and_rebuild / intercept_only 分档）：
  | 档位 | 条件 | 动作 |
  |---|---|---|
  | `editable` | 行未开始、无预留/无发运 | 直接改字段，重算派生 |
  | `void_and_rebuild` | 已分配/已建任务但未产生物理事实 | 取消未开始任务、释放预留、作废旧行（`superseded_by_line_id`）、按新参数重建 |
  | `intercept_only` | 已发运/已过账 | 不回退事实；只做拦截与逆向单据（退货/冲销） |
- **前置校验（Fusion 复核补充）**：先查头级约束（已关闭 → 整体拒绝，不进入行级评估），再查行级约束（如已发运行不允许改量）；约束不通过即整体拒绝，不做部分补偿。
- **补偿模式（Fusion 复核补充）**：每个编排步骤声明补偿模式，取 `update`（默认，直接改）/ `cancel_create`（取消旧请求再建新请求）/ `none`（不可补偿，只能拦截）。三档处置与补偿模式对应：`editable → update`、`void_and_rebuild → cancel_create`、`intercept_only → none`。整体取消按 LIFO 逆序补偿，部分变更按 FIFO 正序。
- **任务重排**：未开始任务 `cancel`；执行中任务 `hold` + 开异常；已完成任务不可逆。
- **幂等与台账**：变更事件 id 作为幂等键；行 `change_version` 递增；变更处理必须可重放且结果一致。
- **不变量**：任何变更不得使 `Σ已履约 > 来源净敞口`；已过账库存事务不删除，只冲销。
- **验收**：同变更重放不重复重建；`intercept_only` 场景不产生回退事务。

---

## 9. 迁移与兼容

| 版本 | 内容 |
|---|---|
| v486 | `fulfillment_orders` 加 `source_object_type` / `source_object_id` / `execution_channel` / `direction` / `source_profile_key`（可空）+ 索引；`fulfillment_order_lines` 加 `source_line_object_type` / `source_line_id` / `open_qty_at_build`（可空）+ 索引 |
| v486 回填 | 存量：`source_object_type='sales_order'`、`source_object_id=order_id`、`source_line_object_type='sales_order_line'`、`source_line_id=order_line_id`；`execution_channel` 由 `fulfillment_type` 映射（delivery→ship、pickup→pickup、onsite/remote 原样）；`direction='outbound'` |
| v487 | 收紧必填（来源与通道四列 `NOT NULL`）；`order_id` / `order_line_id` 改为可空兼容列 |
| v488+ | 双写期结束，移除兼容列（单独立项，需先确认无外部读取） |

兼容规则：
- 双写期：建单服务同时写 `order_id` 与 `source_*`，以 `source_*` 为读真源。
- 生成物：`generated_schema.sql` 由 `python -m meta.tools.sync_schema --generate` 重生成，禁手改。
- 每版迁移必须带 `verify` 与 `rollback`；v486 回填失败可整体回滚。
- 测试：`meta/tests/integration/test_schema_migration_drift.py` 必须全绿（迁移后 schema 与 YAML 无漂移）。

---

## 10. 验收与风险

### 10.1 验收清单（P1 范围）

1. 建单：四类来源各建一张履约单，头/行来源字段正确，`order_id` 兼容列同步双写。
2. 敞口：同一来源行重复建单被 `open_qty_action` 拒绝或减额，不超量。
3. 编排：`start_run` 一次成功，任务 `doc_ref_type/doc_ref_id` 指向正确行，无服务内直插任务。
4. 回写：任务终态后行状态经 `apply_state` 推进、头经 `RollupSpec` 派生、水位刷新。
5. 通道：`acceptance` 不写库位/库存；`receipt` 产生实收事实；`ship`/`pickup` 行为不变。
6. 上下文收窄：调拨/服务采购行不可执行 `ship` 专属动作（`applies_to` 生效）。
7. 计划查询：`/plan` 返回 run + 行 + 任务 + 依赖，与 `tasks` 表一致。
8. 幂等：同 `idempotency_key` 重放不产生第二个 run、不重复建行。
9. 回归：现有销售发货/自提用例全绿；`test_pickup_service.py` 不变。
10. 漂移：`sync_schema --check` 与迁移漂移测试全绿。

### 10.2 风险

| 风险 | 说明 | 缓解 |
|---|---|---|
| 双写不一致 | `order_id` 与 `source_*` 漂移 | 以 `source_*` 为读真源；双写集中在建单服务一处 |
| `transitions` 上下文过滤复杂度 | `applies_to` 引入组合爆炸 | 只按 channel + source_type 两维过滤，不做任意表达式 |
| 任务词表膨胀 | `task_kind` 无节制新增 | 先核实现有 14 值，能映射则映射 |
| 拆行与寻源顺序错位 | 先寻源后拆行导致重复采购承诺 | 固定 decomposition → sourcing 顺序 |
| 并发变更 | 多变更同时重排任务 | 变更按来源单据串行化（同一单据一把锁），幂等键去重 |

### 10.3 开放问题

- 退货履约是否复用原销售履约单的行（同行多方向）还是新建 inbound 履约单？当前取"新建履约单 + 原单引用"，需与逆向单证（RMA）规格对齐后定稿。
- 服务采购的来源对象是 `purchase_order`（服务类行）还是独立 `service_order`？取决于采购域现有单证模型，实现前确认。
- `task_kind` 扩展名单需与任务体系 owner 核对，避免与 Gen1 投影值冲突。

---

## 11. 执行层对象关系（delivery / work_order / task / wave / inspection）

> 本节回答一个问题：**履约行往下执行时，到底和谁对接？** 结论是「一条主线 + 三条支线」，全部复用既有对象，不新增执行层对象。

### 11.1 分层与对象定位

| 层 | 对象 | 角色 | 权威数据 |
|---|---|---|---|
| L1 履约计划 | `fulfillment_order` / `fulfillment_order_line` | 契约与进度单位（本 spec 主体） | 计划量、已履约量、行状态 |
| L2a 交付执行 | `delivery` / `delivery_line` | **实物交付事实真源**（`doc_type` = sales_delivery / purchase_delivery / internal_transfer / sales_return / purchase_return） | 实发/实收数量、批次、库位 |
| L2b 现场/服务执行 | `work_order` / `work_order_operation` | 服务、生产、维修、安装、保养的执行载体 | 工序进度（由任务投影）、服务结果 |
| L2c 质量执行 | `inspection` / `inspection_line` / `inspection_plan` | 收货/库存/生产质检与处置 | 合格量、不合格量、处置结论 |
| L3 任务执行 | `tasks` / `warehouse_tasks` / `task_group` / `wave` / `wave_line` | 统一任务内核与仓内作业对象 | 执行事实（谁、何时、做了什么） |
| L4 事实流水 | `task_events` / `task_worklogs` / `service_events` / `inventory_transaction` | 不可变账本 | 审计、回放、派生源 |

**定位一句话**：履约行是"要交付多少"的**计划**；交付行是"实际交付了多少"的**事实**；任务是"怎么完成"的**动作**；质检是"能不能收"的**判定**。

### 11.2 关系矩阵（挂接键与写读方向）

| 关系 | 挂接键 | 写方向 | 说明 |
|---|---|---|---|
| 履约行 ↔ 交付行 | `delivery_lines.fulfillment_line_id` | 交付侧写、履约侧只读 | **唯一真源**：一条交付行只能归一条履约行；只读列，不允许履约侧反写 |
| 履约行 ↔ 任务 | `tasks.doc_ref_type='fulfillment_order_line'` + `doc_ref_id` | 任务侧写 | 仅用于**无中间单据**的直落通道（`pickup`、无工单的 `acceptance`） |
| 交付行 ↔ 任务 | `tasks.doc_ref_type='delivery_line'` | 任务侧写 | `ship` / `receipt` 通道：任务挂交付行，不挂履约行 |
| 工序 ↔ 任务 | `tasks.doc_ref_type='work_order_operation'`（另有 `work_order_operation_id` 列于 `delivery_lines`） | 任务侧写 | `onsite` / `remote` 通道：服务动作挂工序 |
| 质检 ↔ 交付 | `inspections.source_doc_type` + `source_doc_id` + `inspection_lines.source_line_id` | 质检侧写 | 质检归属交付行，不归属履约行 |
| 工单 ↔ 履约 | **无外键** | — | 故意不建：工单可由服务合同/项目独立发起；两者通过 `delivery_line` / 任务间接连通 |
| 波次行 ↔ 履约 | `wave_lines.demand_object_type` **仅** delivery_line / sales_order_line / transfer_order_line | — | **不加入** `fulfillment_order_line`：波次消费的是交付需求，不是履约计划 |
| 仓内任务 | `warehouse_tasks.task_id`（1:1 子类型，task_id 即主键） | 任务侧写 | 仓内作业不存自己的状态/执行人，全部投影自 `tasks` |
| 仓单 | `task_group.group_type='warehouse_order'` | — | **库中不存在 `warehouse_orders` 表**，仓单是任务分组投影 |

补充（Fusion 复核）：
- Fusion 的编排进程按**来源订单行**创建，履约行是其执行单元；部分发运时由 shipment task layer 拆履约行。我们同构：`workflow_run` 按来源行/履约单创建，任务按履约行 `doc_ref` 展开，**不按履约行建 run**。
- Fusion 在履约行上物化 `SHIPPED_QTY` / `FULFILLED_QTY` / `RESERVED_QTY`（`DOO_FULFILL_LINES_ALL`）；我们的等价物是行上的 `qty_fulfilled` 等字段 + CAP-29 流水派生，口径一致、来源不同。
- 调拨若"路由经 Order Management"，Fusion 会生成内部销售订单及其履约行（跨法人/跨 BU 可选路径）；单法人默认不路由，调拨只作为 supply 单据。

### 11.3 三条硬边界（沿用 WMS 统一模型规格）

1. **L1 单据不得写任务进度**：`fulfillment_order_line` / `delivery` / `work_order` 不得存 `task_status` 之类的副本列。
2. **L3 执行不写单据状态**：任务终态只经 `advance_run` / `advance_doc` 触发 BO Action，再走 `apply_state` 推进单据；不得由任务服务直接 UPDATE 单据状态。
3. **L5 不由任务复制结论副本**：任务结果通过 `RollupSpec` 聚合派生，不落副本字段。

### 11.4 质检与服务验收的数量口径

- 履约行完成量的第二口径 `completion_basis='accepted_qty'`：
  - `acceptance` / `receipt` 通道：`accepted_qty = Σ delivery_line.实际收货量 − Σ inspection_line.拒绝量`。
  - 该口径**仍走 CAP-29 核销流水 SUM 派生**（`fulfillment_derived_at` 水位刷新），不直接改 `fulfillment_status`。
  - `inspection.disposition=return/scrap` **只影响质量状态与可用量**，不改履约行 status；履约行的"未完成"由数量敞口自然表达。
- 服务验收（详见 §15）：
  - `service_visit` 任务完成 → 追加 `service_events`（`start` / `resolve` / `close`）→ 服务计划行 `status` 推进；**`work_orders` 无 `service_status` 字段**，服务状态真源 = `service_events` + 计划行状态；
  - 履约行的验收结论由"服务计划行 `accepted_qty` 达标 + `service_events(accept)` 证据"共同派生；
  - `work_orders` 不新增 `fulfillment_line_id` 外键（工单可为独立来源）。

### 11.5 缺口与决策

| # | 缺口 | 决策 |
|---|---|---|
| 1 | 服务执行与履约完全脱钩（无外键） | 不新增外键；用 `doc_ref='fulfillment_order_line'` + `acceptance` 任务 + `accepted_qty` 口径连通 |
| 2 | 无 `warehouse_order` 表 | 保持 `task_group(group_type='warehouse_order')` 投影，仓单只读 API |
| 3 | 质检处置不回流履约 | 只回流数量口径（accepted/rejected），不回流状态 |
| 4 | 调拨/退货同时存在 `delivery.doc_type` 与 `execution_channel` | 建立 doc_type ↔ channel 映射表，建单时校验，防双重记账 |
| 5 | v1 初稿提出新增 8 个 `fulfillment_*` task_kind | **已撤回**（见 §3.4）：复用现有 14 值 + 放开 `allowed_doc_ref_types` |

### 11.6 补充验收（叠加 §10.1）

11. 有 `delivery_line` 事实的履约行，不得被任务直接置为 `completed`（必须以交付行数量核销为准）。
12. `inspection.disposition=return` 不改变履约行 `status`，只改变可用量与质量状态。
13. 仓单查询走投影 API，代码与迁移中不得出现 `warehouse_orders` 表。

---

## 12. Oracle Fusion 复核（2026-12-10）

### 12.1 机制对照

| # | Fusion 机制 | 事实 | 我们的对应 | 判定 |
|---|---|---|---|---|
| 1 | 订单行 → 履约行 | 提交后订单行转换为履约行；套件/配置件可一行转多行（2 行 → 6 行） | `fulfillment_order_line` 为执行单位；拆行协议 §7 | 一致 |
| 2 | 编排进程 | **按订单行**创建一个 orchestration process，而非每个履约行一个 | `workflow_run` 按来源行/履约单创建，任务按行展开 | 一致（修正我此前"每行一实例"的说法） |
| 3 | 任务类型 | Schedule / Reservation / Shipment / Invoice / Return / Pause / Activity / DOO_Supply / DOO_Procurement | 现有 14 个 `task_kind` + `task_kind_profiles` | 一致（无需扩词表） |
| 4 | 状态派生 | 任务状态 → 进程状态 → 履约行状态 → 订单状态，按"状态条件 + 序号"顺序判定，物化存储 | `RollupSpec` 派生 + `fulfillment_derived_at` 水位 | 一致（Fusion 物化，我们读时派生，差异可接受） |
| 5 | 履约行数量 | 行上物化 `RESERVED_QTY` / `SHIPPED_QTY` / `FULFILLED_QTY` | 行上 `qty_fulfilled` + CAP-29 流水 SUM | 一致（口径同、来源不同） |
| 6 | 拆行时机 | 承诺期按仓/替代料/日期拆；执行期部分发运由 shipment task layer 拆履约行；支持人工拆 | §7 四个触发点；我们**不拆履约行**，走交付行 1:N | 有意分叉（见 §7） |
| 7 | 供应编排（SCO） | 供应订单是采购单/工单/调拨单的上位概念；规则做默认值、执行单据创建、编排进程指派；含计划、变更管理、跟踪 | 不建 `supply_order` 表，用 `supply_ref` 多态指向 PO/WO/TO；`fulfillment_source_profile` 承载差异 | 一致（更轻） |
| 8 | 调拨 | 调拨请求可"路由经 OM"，生成内部销售订单 + 履约行；否则直接走库存调拨 | 单法人默认不路由；跨法人预留 `routed_via_om` 开关 | 一致（补开关） |
| 9 | 变更处理 | 约束（头→行，关闭即拒）→ 增量 → 挂起当前任务 → 合并 → 补偿（Update / Cancel+Create / 不支持）→ 回写；整体取消 LIFO | §8 三档 + 补偿模式映射 + 前置约束 | 一致（已补入 §8） |
| 10 | 质检 | 收货三阶段：收货 → 检验 → 上架；检验结论 accept/reject 决定上架库位；检验不属于订单履行状态机 | `inspections` 挂交付行；只回流数量与可用量 | 一致 |
| 11 | 服务执行 | 服务工单是头，活动/任务是子记录；现场执行由 Field Service 承接；备件需求生成调拨单或采购需求，不生成第二张履约单 | `work_orders` + `work_order_operations` + `service_visit` 任务；备件走供应链 | 一致 |
| 12 | 编排实例与单据解耦 | 编排进程可被取消重建（"can't accommodate → cancel process, start new one"） | `workflow_runs` 与履约单解耦，返工 1:N | 一致 |
| 13 | 暂停任务 | `Pause` 任务等待日期/事件/依赖，用于跨履约行协调 | 任务 `waiting_approval` / `blocked` + deps | 一致（暂无跨行 pause 原语，列为后续） |

### 12.2 复核后的修正

1. **修正**：编排实例按"来源订单行"创建，不是"每个履约行一个实例"（§11.2 补充、§12.1 #2）。
2. **补充**：拆行四个触发点 + 部分发运不拆履约行的有意分叉说明（§7）。
3. **补充**：变更处理前置约束、补偿模式（update / cancel_create / none）、FIFO/LIFO 顺序（§8）。
4. **补充**：调拨"路由经 OM"的可选路径与单法人默认策略（§11.2 补充、§12.1 #8）。
5. **确认**：供应订单不新建统一表，PO/WO/TO 多态即供应订单，与 SCO 语义等价。
6. **补充**：任务级 hold 作用域（`SCHLD_ALL`/`RESRV_ALL`/`SHIP_ALL`/`INVOICE_ALL`）与"进行中任务也透传 hold"语义（§12.4）。
7. **补充**：变更重排白名单——Fusion 明确"改仓/手工拆行/移出 shipment set/替代料/覆盖计划发运日"不更新编排计划，我方 §8 需同样收敛（§12.4）。
8. **补充**：采购复杂工作支持"金额 / 单位量 / 百分比"三口径进度确认 + retainage，我方仅有数量口径 → **G-11**（§12.7）。
9. **补充**：服务权益按费用类型（labor/parts/expense）计算覆盖比例，落到定价而非验收（§12.6，补强 G-5）。
10. **补充**：Fusion Service 与履约的分工边界——服务只发起备件需求/回运，物流与开票全在 SCM；备件按"库存件→调拨、采购件→采购"分流，RMA 返修为两段物流；安装基础与 SLA 我方已有，缺费用覆盖比例（§12.9，补强 G-5）。
11. **补充**：外包服务执行与工时登记——我方 `time_entry`/`external_work_order`/`timesheet`/`external_worker_invoice`/工序委外已覆盖，缺"整单服务外包"（G-13a）与"作业/差旅工时区分"（G-13b）（§12.10）。

### 12.3 来源

- Fulfillment Tasks（任务类型清单）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24d/faiom/fulfillment-tasks.html
- Monitor Order Fulfillment（编排计划与任务）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/fauom/monitor-order-fulfillment.html
- Order Management Statuses（四级状态与派生）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/fauom/order-management-statuses.html
- Orchestration Process Status（状态条件）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/orchestration-process-status.html
- How Order Management Transforms Order Lines Into Fulfillment Lines：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/fauom/how-order-management-transforms-order-lines-into-fulfillment.html
- Split or Substitute Fulfillment Lines：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fascp/fulfillment-line-splits-and-substitutions.html
- Shipment Task Layer Service（部分发运拆行）：http://docs.oracle.com/cd/E56614_01/scmop_gs/FAOFO/F1171442AN11B74.htm
- How Supply Chain Orchestration Works：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26b/fauco/how-supply-orchestration-works.html
- Create Supply for Transfer Orders（调拨路由经 OM）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26a/faims/create-supply-for-internal-material-transfers.html
- Overview of Managing Change That Occurs During Order Fulfillment（补偿模式）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faiom/overview-of-managing-change-that-occurs-during-order-fulfillment.html
- Using Quality Management / Using Receiving（收货检验三阶段）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/fauqm/using-quality-management.pdf
- Fusion Service 与 Field Service 集成（工单 = 头，活动 = 子）：https://docs.oracle.com/en/cloud/saas/fusion-service/faefs/integrating-fusion-service-with-field-service.pdf
- Service Logistics 与 Field Service（备件生成调拨/采购）：https://docs.oracle.com/en/cloud/saas/service-logistics/26a/faisf/integrating-service-logistics-with-field-service.pdf
- `DOO_FULFILL_LINES_ALL`（履约行数量字段）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/oedsc/doofulfilllinesall-31195.html
- Use Holds to Temporarily Stop Processing（任务级 hold / 进行中任务透传）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/use-holds-to-temporarily-stop-processing.html
- Sales Order Hold（订单/行/履约行三级挂起）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauom/sales-order-hold.html
- Service Logistics — Overview of Managing Work Orders, Charges, and Billing（四类工单 / debrief / Post Charges）：https://docs.oracle.com/en/cloud/saas/service-logistics/23b/fasul/overview-of-managing-work-orders-charges-and-billing.html
- Service Logistics — Post Charges and Generate Invoices（bill-only SO + AR 发票）：http://docs.oracle.com/en/cloud/saas/service-logistics/25a/fasul/post-charges-and-generate-invoices.html
- Service Logistics — Overview of Depot Repair（RMA + 维修单 + 开票）：http://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/overview-of-depot-repair.html
- Fusion Service — Overview of Work Orders（工单信息与 OFS 同步）：https://docs.oracle.com/en/cloud/saas/fusion-service/fauec/overview-of-work-orders.html
- Field Service — Activity and Work Order Status Update（活动完成 → 工序 → 工单完成）：http://docs.oracle.com/en/cloud/saas/field-service/famca/c-mca-activity-and-work-order-status-update-work-flow.html
- Subscription Management — Create Standard Coverage（权益覆盖 / 计费类型 / 定价表）：https://docs.oracle.com/en/cloud/saas/subscription-management/fadsm/create-standard-coverage.html
- Procurement — Work Confirmations for Progress Payment Schedules（金额/单位/百分比 + retainage + 自动收货）：https://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/how-you-create-work-confirmations-for-purchase-orders-with-progress-payments-schedule.html
- Procurement — Match Approval Level Options（2-way / 3-way / 4-way）：http://docs.oracle.com/en/cloud/saas/procurement/26b/oapro/match-approval-level-options.html

### 12.4 订单编排执行细节（OM）

**四级状态**（自下而上派生，物化存储）：

| 层级 | 取值 | 我方对应 |
|---|---|---|
| 订单 | Draft / Approval Pending / Processing / Open / Partial / Closed / Reference / Canceled | `sales_order.status`（已有，词表更少） |
| 履约行 | Scheduled → Shipped → Awaiting Billing → Billed → Closed（+ Canceled） | `fulfillment_order_line.status`（更细，保留） |
| 编排进程 | 由任务派生，无独立业务状态 | `workflow_runs`（刻意无 status） |
| 履约任务 | 待处理 / 进行中 / 暂停 / 完成 / 失败 / 取消 | `tasks` 11 态 |

**编排计划**（`Orchestration Plan`）是"按履约行展开的任务序列 + 计划日期 + 状态"，示例进程 `ShipOrderGenericProcess`：

`Create Scheduling → Create Inventory Reservation → Create Shipping → Wait for Shipment → Create Billing Lines → Wait for Billing`

对应任务类型：Schedule / Reserve / Verify Trade Compliance / Transportation Planning / Ship / **Pause** / Invoice。其中 `Pause` 是显式的"等待装运/等待开票"任务，不是任务失败态——与我方 `blocked` / `waiting_approval` 的语义接近，但 Fusion 把它建模为序列中的一等节点。

**挂起（Holds）**：

- 支持订单头 / 订单行 / 履约行三级挂起，hold 名直接指向编排任务作用域：`SCHLD_ALL`（排期）、`RESRV_ALL`（预留）、`SHIP_ALL`（发运）、`INVOICE_ALL`（开票）。
- `Hold Tasks In Progress`：开启后即使任务已启动，也会向执行系统发 hold 请求；若流程**已越过**该任务，则 hold 只登记不阻断。
- 订单头 hold 必须由订单头释放；只释放行 hold，头 hold 仍然生效。

**变更重排的边界**（Fusion 明确不更新编排计划）：

| 变更动作 | 是否重排 |
|---|---|
| 改履约行数量 | 更新对应任务（如 Reserve） |
| 手工拆履约行 | 不重排 |
| 从 shipment set 移除订单行 | 不重排 |
| 改仓库 | 不重排 |
| 替代物料 | 不重排 |
| 覆盖计划发运日 | 不重排 |

对我方：§8 的变更处理需要同样的"重排白名单"，否则改仓会触发全量任务重建，产生大量噪声补偿。

### 12.5 供应编排（SCO）细节

SCO 的输入与规则：

| 环节 | 事实 | 我方对应 |
|---|---|---|
| 供应请求来源 | Planning Central（back-to-back）、Order Promising / OM、Inventory Min-Max、FBDI | `supply_ref` + 建单入口 |
| 默认与增强规则 | 映射/转换属性；设置发运优先级、供应商、币种；决定用 PO 还是 TO | 建单服务默认值 + `fulfillment_source_profile` |
| 执行单据创建规则 | 指定组织间供应类型、业务过程、单据类型 | `execution_channel` + 通道适配器 |
| 编排进程指派 | 按 flow 类型（make/buy/transfer）指派进程 | `fulfillment_routing_service` 匹配键 |
| 过程管理 | 计划（按任务时长排期）、变更管理、跟踪 | `workflow_engine` + 任务依赖 + 事件 |

back-to-back 示例：创建 PO → 为需求预留 PO → 收货入仓。结论不变：**不建 `supply_order` 表**，SCO 的三类规则在我方分别落到"建单默认值 / 路由匹配 / 通道适配器"，不需要规则引擎。

### 12.6 Fusion Service 执行与计费细节

**工单类型**：

| 类型 | 说明 |
|---|---|
| Generic | 不与其他应用集成，服务端直接可用 |
| Standalone | Fusion Service 创建，但不挂服务请求 |
| Oracle Field Service Cloud | 与 OFS 同步活动；技师在 OFS 执行并产生 debrief |
| Third-party | 第三方/遗留系统工单，手工补 debrief |

**生命周期**：`Unreleased → Released →（On Hold）→ Completed → Closed`，可 `Canceled`。活动完成 → 工序 `Completed`；全部工序完成 → 工单自动 `Completed`。技师侧还有 `traveling / working / on hold / complete` 等执行状态。

**执行与备件**：

1. 技师领料（parts order）→ 通过 Inventory Reservation 服务创建预留，避免后备箱库存被其他工单占用。
2. 技师提交 debrief（labor / parts / expense），OFS 经 OIC + REST 传入 Service Logistics。
3. 管理员审核/调整 debrief、补固定费用（fixed charges）。
4. **Post Charges** 一次动作产生五件事：更新维护工单（MWO）、生成库存事务并更新安装基础、**创建 bill-only 销售订单**、创建 AR 发票（经 DOO）。
5. 修改/删除 debrief 行会同步调整或释放预留。

**Depot Repair**：RMA + 维修单 + 费用 → 过账后生成销售发票，并回运修复件。

**服务合同 / 权益**：覆盖组（coverage group）+ 费用类型百分比（labor / parts / freight）决定"哪些费用被合同覆盖、覆盖多少"；标准覆盖配置计费类型、价目表、权益规则；未配置覆盖组但合同覆盖时按 100% 覆盖。

对我方的判定：

- 工单 `Completed` 由"全部工序终态"派生 → 采纳，落到 RollupSpec，不新增状态。
- `Post Charges` 的"bill-only 销售订单"**不采纳**：我方 `customer_invoice` 可直接引用履约行/计划行/验收事实，不必再绕一张只用于开票的销售订单。
- 权益覆盖比例 → 补强 G-5：覆盖比例按费用类型（人工/备件/费用）在**定价**阶段计算，不进入验收数量。

### 12.7 服务采购细节（复杂工作与进度付款）

**复杂工作采购单**（Complex Work PO）+ **进度付款计划**（Progress Payment Schedule）+ **工作确认**（Work Confirmation）：

- 供应商按期间申报完成情况，三种口径任选：**币种金额 / 完成单位数 / 完成百分比**。
- 合同摘要同时展示：合同总额、累计完成、此前已确认、本期申请、**预计保留款（retainage）**。
- 审批流可按交易属性配置；审批通知附 PDF；支持 Excel Add-in 经 REST 批量填报进度。
- **审批通过自动在 PO 上创建收货** → 支撑 3-way 匹配；启用 Pay on Receipt 时收货触发**自开票**（self-billed invoice）。
- 匹配级别：2-way（PO ↔ 发票）、3-way（PO ↔ 收货 ↔ 发票）、4-way（再加检验合格量）。

我方现状与 G-11：

| 能力 | 头部 | 我方 | 判定 |
|---|---|---|---|
| 服务进度计划 | 金额 / 单位量 / 百分比 | `purchase_order_schedules` 只有 `promised_qty`，且注释明确"采购侧开票计划不在本对象" | **缺金额/百分比落点** |
| 验收金额 | 可按金额确认 | `receipt_lines` 只有 `arrived_qty` / `rejected_qty`，验收量 = 净收 | **缺 `accepted_amount`** |
| 保留款 | retainage 比例 + 释放 | 无字段 | **缺 retainage** |
| 4-way | 检验合格量参与匹配 | `inspections` 有结论，`vendor_invoice_match` 只做 2/3-way | 采购服务不扩 4-way，归质检物料 |
| 自开票 | Pay on Receipt 自动开票 | 供应商开票为主 | 不采纳 |

建议（全部字段级，不建单据族）：

1. `purchase_order_lines.service_progress_basis`：枚举 `qty` / `amount` / `percent`，默认 `qty`。
2. `purchase_order_schedules.promised_amount` / `promised_percent`：可空，`basis != qty` 时必填；`promised_qty` 在金额/百分比口径下可空。
3. `receipt_lines.accepted_amount`：可空，金额口径验收时必填；数量口径仍用净收量。
4. `purchase_order_lines.retainage_percent` + `retainage_released_at`：可空；释放走 BO Action + 审计，不新建释放单。

### 12.8 增量判定汇总（采纳 / 不采纳）

| Fusion 机制 | 判定 | 落点 |
|---|---|---|
| 任务级 hold 作用域（`SCHLD_ALL` 等） | 采纳 | 任务 hold 元数据/原因码，不新增表 |
| 进行中任务透传 hold | 采纳 | `tasks` hold 语义；已越过的任务不回溯 |
| 变更重排白名单 | 采纳 | §8 增加"不重排动作清单" |
| 编排任务 7 类 / 四级状态 | 一致 | 现有 `task_kind` 与行状态已覆盖，不收敛 |
| `Pause` 一等任务 | 一致 | `blocked` / `waiting_approval` + deps |
| SCO 三类规则 | 一致 | 默认值 / 路由匹配 / 通道适配器 |
| 工单完成自动派生 | 采纳 | RollupSpec：全部工序终态 → 工单 `completed` |
| Post Charges 五件事 | 部分采纳 | 保留事实/库存/开票；**不建 bill-only 销售订单** |
| 权益覆盖比例（按费用类型） | 采纳 | 补强 G-5：定价阶段计算覆盖 |
| 采购进度付款三口径 | 采纳 | **G-11**：4 个字段级补充 |
| retainage | 采纳（可选） | G-11 附带；默认关闭 |
| 4-way 匹配 | 不扩服务 | 4-way 归质检物料，复用 `inspections` |
| 自开票（Pay on Receipt） | 不采纳 | 保持供应商开票 + 我方匹配 |
| 服务备件 = OM 销售订单 + DOO 编排 | 一致 | 复用 `fulfillment_order(ship)` + `delivery_line` + AR |
| 备件分类 → 调拨 / 采购需求 | 采纳 | 复用既有寻源规则；备件不入服务验收量（§15.2） |
| RMA / Depot Repair 两段物流 | 采纳 | `sales_return`(inbound) + `transfer_order` + 回运 `fulfillment_order(ship)` |
| 安装基础 = 资产（Install Base） | 一致 | `equipment` + `equipment_installation` + `serial_number` |
| 费用覆盖（coverage group + 费用类型%） | 部分 | 补强 **G-5**，定价阶段按 labor/parts/freight 计算 |
| 工时登记（自有/外部） | 已存在 | `time_entry`（作业工时）+ `timesheet`（外部工时单） |
| 外包执行（第三方服务商整单） | 需补（小） | **G-13a**：`work_order.execution_mode` + `outsourced_party_id` |
| 作业 / 差旅工时区分 | 需补（小） | **G-13b**：`time_entry.labor_type`（work/travel） |
| 工单费用 → 服务计费 | 需补（并入 G-5） | 按 labor/parts/expense 汇总 → `customer_invoice`，不建 bill-only SO |

### 12.9 Fusion Service ↔ 履约（SCM）集成细节

> 本节回答一个此前没拆开的问题：**Fusion Service 自己不发货、不收货、不收款**——它把服务过程中的物流与结算全部交给 SCM 履约。理解这条"服务 → 供应链"的边界，才能判断我方服务履约应复用哪些既有链路。

#### 12.9.1 分工边界

| 关注点 | Fusion Service 负责 | SCM 履约负责 |
|---|---|---|
| 需求 / 请求 | 服务请求、工单、活动、派工、debrief | 备件销售订单、调拨单、采购需求 |
| 库存 | 不持库存 | Inventory（预留、发运、收货、调拨） |
| 发运 / 回运 | 只发起 part requirement | Shipping / Receiving（含 RMA 收货） |
| 计费 | Post Charges 汇总 labor / part / expense | AR 发票、bill-only 销售订单 |
| 供应编排 | 不编排供应 | OM DOO / SCO（drop ship、back-to-back、预留） |

结论：**服务侧是"需求与执行"层，供应链侧才是"履约"层**。服务履约的物流与计费，本质上是"服务发起的一张销售订单 / 调拨 / 采购需求"在 SCM 里履约。

#### 12.9.2 备件订单 = OM 销售订单，走 DOO 编排

- 入口：Service Request 的 Parts 页签，或 Create / Manage Part Requirements 页面；使用绑定 **Service Activity Code（SAC）** 的客户支持 / 备件交换业务流程。
- 行类型：Buy / Return for credit / Return item，按 SAC 分配。
- 编排：每个业务流（Service Activity）指派一个 **DOO 编排流程**；OM 预置 `DOO_OrderFulfillmentGenericProcess`，含三个条件分支：drop ship → Create Shipment Request；back-to-back → back-to-back 分支；否则 Create Reservation。
- 计费：价格来自 Pricing，最终价含运输费与服务合同折扣；**发运即生成客户发票**。
- 结论：服务备件的"发运 + 开票"完全复用 OM / Delivery / AR，服务侧**不建发运引擎**。对应我方 §3.5 `ship` 通道 + `delivery_line` 核销。

#### 12.9.3 备件需求的供应方式：库存件→调拨，采购件→采购

- 技师在 OFSC 直接发起备件订单 → 在工单内生成 **part requirement line**。
- 按件分类分流：库存管理件 → **transfer order**；仅采购件（buy-only）→ **purchase requirement**。
- 四条集成点通过 OIC recipe `Oracle Field Service | Integrate Supply-Chain Data` 提供。
- SCO 跟踪 PO 排期：一个需求 100 可拆成 50/30/20 三条 tracking line，按排期独立跟踪（§12.5）。
- 结论：与我方一致——备件需求走独立库存 / 采购链（`work_order_components` → 领料 / 调拨 / 采购），**不并入服务履约数量**（§15.2 / §15.6）。"库存件调拨、采购件采购"由既有寻源规则决定，不新增字段。

#### 12.9.4 RMA / Depot Repair：返修是"两段物流 + 一次计费"

- 客服建服务请求 → 校验保修 / 服务合同 → 诊断 → 建 **RMA 销售订单**并回传 RMA 号，同时建**回运 shipment order line**。
- RMA 也可来自 OM 或电子接口；由 OM 创建时，RMA 行类型必须关联 Service Logistics 的 **Return 类型 SAC**，且绑定 depot repair 物流业务流程。
- Depot Repair Workbench 的 Logistics 页签跟踪两段：① 坏件从来源组织到维修组织的 **transfer order**；② RMA 回运的 **shipment 销售订单行**。
- 质检：通过 → 回运客户；不通过 → 维修 / 报废 + 生成 **credit memo**。
- 计费：Create Charges → MWO 的 labor/parts/expense debrief → Post Charges → **bill-only 销售订单行**（§12.6 判定不采纳 bill-only）。
- 结论：返修 = inbound 收货（RMA）+ 资产调拨（transfer order）+ outbound 回运，三段在物流侧；我方分别落到 `sales_return`（inbound）/ `transfer_order` / `fulfillment_order(ship)`，与 §3 多态来源一致。

#### 12.9.5 履约对象是"资产 + 权益"，不是"物料 + 库位"

| 概念 | Fusion | 我方 |
|---|---|---|
| 安装基础资产 | Install Base（需 opt-in Common Asset Model） | `equipment`（设备主数据）+ `serial_number` |
| 安装使用期 | 资产在某客户 / 位置的占用 | `equipment_installation`（active = 未拆卸） |
| 工单-资产关联 | 工单挂资产 | `work_order_equipment` |
| 服务请求 | Service Request / Line | `service_request` / `service_request_line` |
| SLA 覆盖 | Standard / Default / Subscription Coverage | `sla_coverage` + `sla_coverage_rule` + `sla_milestone` |
| 费用覆盖 | coverage group + 费用类型百分比（labor/parts/freight） | **无** → G-5 新口径 |

- 覆盖模板（standard coverage）决定"里程碑何时到期"（严重度越高时限越早、工作日历不同）；订阅 / 服务合同覆盖只作用于指定资产。
- 版本注记：26A 起 Fusion Service → Fusion Field Service 工单集成为原生（不再需要 OIC）；Maintenance Cloud 仍经 Maintenance Accelerator。我方不接 OFS，仅作事实记录。
- 结论：安装基础与 SLA 我方已有；**缺的是"合同权益 → 费用覆盖比例"**，即哪些 labor/parts/freight 被合同覆盖、覆盖多少——补强 G-5，落在定价阶段，不进验收数量。

#### 12.9.6 增量判定

| Fusion 机制 | 判定 | 落点 |
|---|---|---|
| 服务备件 = OM 销售订单 + DOO | 一致 | 复用 `fulfillment_order`（ship）+ `delivery_line` + AR |
| 备件分类 → 调拨 / 采购 | 采纳 | 复用寻源规则；备件不并入服务验收量 |
| DOO 三分支（drop ship / B2B / 预留） | 一致 | `fulfillment_source_profile` + 路由匹配，不建编排引擎 |
| RMA 两段物流 | 采纳 | `sales_return`(inbound) + `transfer_order` + 回运 `fulfillment_order` |
| 安装基础 = 资产 | 一致 | `equipment` / `equipment_installation` / `serial_number` |
| 权益 → 费用覆盖比例 | 部分（SLA 有、费用覆盖缺） | **G-5**：定价阶段按费用类型计算 |
| Post Charges → bill-only SO | 不采纳 | `customer_invoice` 直接引用验收事实（§12.6） |
| 26A Service→Field Service 原生集成 | 不适用 | 不接 OFS |

#### 12.9.7 来源（本节新增）

- Service Logistics — Order Management（备件销售订单 / 行类型 / DOO 编排指派）：https://docs.oracle.com/en/cloud/saas/service-logistics/24a/fasgs/order-management.html
- Service Logistics — Overview of Parts Ordering（备件履约 / 发运即开票 / 合同折扣）：https://docs.oracle.com/en/cloud/saas/service-logistics/25b/fasul/overview-of-parts-ordering.html
- Service Logistics ↔ Field Service 集成（part requirement → transfer order / purchase requirement；OIC recipe）：https://docs.oracle.com/en/cloud/saas/service-logistics/26a/faisf/integrating-service-logistics-with-field-service.pdf
- Order Management — Set Up Drop Ship（`DOO_OrderFulfillmentGenericProcess` 三分支）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/faiom/set-up-drop-ship-in-order-management.html
- SCM — How Supply Chain Orchestration Works（PO 排期拆 tracking line）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauco/how-supply-orchestration-works.html
- Service Logistics — Overview of Depot Repair（RMA 销售订单 + 回运行 + transfer order + credit memo）：http://docs.oracle.com/en/cloud/saas/service-logistics/25b/fasul/overview-of-depot-repair.html
- Service Logistics — Process a Repair RMA in Depot Repair（Logistics 页签两段物流）：https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/process-a-repair-rma-in-the-depot-repair-workbench.html
- Fusion Service — What are entitlements?（Install Base / coverage / 里程碑）：https://docs.oracle.com/en/cloud/saas/fusion-service/fairs/entitlements-background-and-terminology.html
- Fusion Service — How do I create standard coverages?（覆盖模板 / 权益规则）：http://docs.oracle.com/en/cloud/saas/fusion-service/fairs/create-standard-coverages.html
- Fusion Service — Enable Installed Base Assets（Common Asset Model opt-in）：https://docs.oracle.com/en/cloud/saas/fusion-service/fairs/enable-installed-base-assets-for-service-requests-and-work.html
- SCM — Return Material Authorization（RMA 收货 / 质检 / 回运 / credit memo）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/famlo/return-material-authorization.html
- Oracle Asset-Based Service 26A 原生集成说明（第三方，待官方核实）：https://www.kyteconsulting.com.au/insights/oracle-asset-based-service-how-it-flows-and-five-things-teams-get-wrong

### 12.10 外包服务执行与工时登记

> 回答"外包的服务执行和工时登记是否需要考虑"。结论：**需要，但绝大部分对象已存在**；真正缺的是"整单服务外包"与"作业/差旅工时区分"两个字段级缺口，以及"工时费用 → 服务计费"的汇总桥。

#### 12.10.1 现状盘点（我方已有）

| 能力 | 对象 | 覆盖范围 | 结论 |
|---|---|---|---|
| 内部工时登记 | `time_entry`（资源 × 日期 × 分钟，锚 `work_order` / `work_order_operation` / `project_task`，`billable`，manual/timer/import） | 自有技师作业工时 | 已覆盖 |
| 外部用工派工 | `external_work_order`（external_worker、在岗区间、费率卡、周工时上限） | 劳务/人力外包，按人按期 | 已覆盖 |
| 外部工时单 | `timesheet` / `timesheet_line`（按派工单汇总；draft→submitted→approved→invoiced，invoiced 后禁改） | 外部人员工时结算 | 已覆盖 |
| 外部结算单 | `external_worker_invoice`（供应商账单对账 → 应付发票） | 外包费用结算 | 已覆盖 |
| 生产工序委外 | `work_order_operation.is_outside_processing` + `planned_subcontractor_party_id` + `qty_subcontracted/qty_sent/subcontract_progress` + 委外 PO | 生产工单工序级 OSP | 已覆盖（生产语境） |
| 费率 | `resource_rate` / `external_rate_source` | 内部/外部费率取数 | 已覆盖 |

#### 12.10.2 Fusion 对照

| Fusion 机制 | 事实 | 我方 |
|---|---|---|
| Third-party work order | 四类工单之一；第三方服务商执行，我方 Create Charges 补录 debrief（labor/parts/expense） | **无"整单服务外包"模型**（仅用工型 + 生产工序委外） |
| TSP Portal | 第三方管理员门户自行接单、改期、完工 | 无（不接外部门户） |
| OSP Work Order | 一个供应商一张 OSP 工单，含多个 job | `is_outside_processing` 工序 + 委外 PO，语义接近 |
| Labor debrief | labor = travel + working time（小时），按 crew member 逐个登记；25B 起 auto debrief 自动带出，可覆盖 | `time_entry` 有分钟，但**不分作业/差旅** |
| Debrief 校验 | 最大 debrief 时长、未来 debrief 窗口由 profile 控制 | 可复用控制参数，无需新字段 |
| Third Party Repair | 自动建 third party ship + third party RMA line 往返 | 复用 `sales_return`(inbound) + `transfer_order` + `fulfillment_order`(ship) |

#### 12.10.3 三个缺口与判定

| # | 缺口 | 判定 | 建议 | 编号 |
|---|---|---|---|---|
| 1 | 服务工单无"整单外包"执行主体 | 需补（小） | `work_order.execution_mode`（internal / outsourced）+ `work_order.outsourced_party_id`（可空，须 vendor 关系）；完工以第三方 debrief / 验收为准 | **G-13a** |
| 2 | 工时不分作业 / 差旅 | 需补（小） | `time_entry.labor_type`（work / travel）；计费按 labor_type 取费率 | **G-13b** |
| 3 | 工单费用 → 服务计费无汇总桥 | 需补（并入 G-5） | 服务完工时按 labor/parts/expense 汇总 → `customer_invoice`（不建 bill-only SO）；费用覆盖比例由 G-5 提供 | **G-5** |

结论边界：
- **不新建**外包服务对象：`external_work_order` / `timesheet` / `external_worker_invoice` 已构成完整"用工型外包"闭环。
- **不建 TSP 门户**：第三方执行结果由我方录入 / 接口回传（与 §12.6 一致，不接 OFS）。
- **委外结算走采购侧**：整单外包的服务商按委外 PO + 发票匹配结算（2-way / 3-way，见 §12.7），不回写 `external_work_order`。

#### 12.10.4 来源

- Oracle Field Service — Third Party Administrator Portal：http://docs.oracle.com/cd/E18727-01/doc.121/e12787/T325183T325189.htm
- Oracle Field Service — Add Time or Labor（labor = 活动起止差）：http://docs.oracle.com/en/cloud/saas/field-service/faaca/t-add-time-or-labor.html
- Oracle Field Service — Working with Debriefing（labor = travel + working time）：http://docs.oracle.com/en/cloud/saas/field-service/faaca/c-use-debrief-plug-in.html
- Oracle Field Service — Debrief Plugin（crew member 逐个 labor）：https://docs.oracle.com/en/cloud/saas/field-service/fapcf/c-overview-debrief-plugin.html
- Oracle Fusion Field Service 25B — Auto Debrief（自动带出 labor hours + travel time）：http://docs.oracle.com/en/cloud/saas/readiness/service/25b/fscv-25b/25B-fsvc-wn-f37375.htm
- Oracle Field Service — Labor Debrief 时长校验 profile：http://docs.oracle.com/cd/E26401_01/doc.122/e49089/T325183T325196.htm
- Oracle — OSP Work Order（一个供应商一张 OSP 工单）：http://docs.oracle.com/cd/E18727_01/doc.121/e13604/T289136T298333.htm
- Oracle Depot Repair — Process a Third Party Repair（third party ship + RMA line）：http://docs.oracle.com/cd/E26401_01/doc.122/e48965/T231848T344627.htm

### 12.11 混编用工与工时（Fusion 复核，2026-12-10）

> 本节回答：外部劳务与正式员工**同仓 / 同产线 / 同服务现场混编执行**时，Fusion 是否建两套人员、两套工时对象？
> 结论：**不建**——人员类型是属性，工时单是唯一入口且多消费者共享；结果型外包不记内部工时。用于校验 §13.9 的分治结论。

#### 12.11.1 Fusion 事实（官方文档可核验）

| 领域 | 事实 | 依据 |
|---|---|---|
| 人员类型 | HCM 人员四分类：Employee / Contingent Worker / Nonworker / Pending Worker；Contingent Worker 不是独立执行体系，只是**人员类型属性**（工资关系仅 Element Entry，不走 Payroll 发薪） | §12.11.5 ① |
| 工时入口 | Time and Labor 是「**Single source of time entry for all workers (people)**」：员工与 contingent worker 同一套 time card、同一审批规则 | §12.11.5 ② |
| 工时消费者 | 原生消费方 = Payroll / **Project Costing（可计费）** / Absence / Costing；工时只录一次，多处消费，不在执行侧重复登记 | §12.11.5 ③ |
| 现场服务 | Field Service 移动端 Debrief 采集 labor hours（含 travel），作为标准 time card 提交 Time and Labor（25B Auto Debrief 自动带出） | §12.11.5 ④ |
| 第三方现场资源 | 建 `Third Party` 类型资源组 + 三种角色（Third Party Service Provider / Administrator / Technician），与自有技师**同一调度与派工体系**；官方明确「第三方资源可以是**不在本企业工资册上的员工**，也可以是供应商联系人」 | §12.11.5 ⑤ |
| 仓储作业 | WFM 按**登录用户**在设施 / 作业区 / 作业活动上 clock in/out，采集实际作业时长与 labor cost；WMS 系统活动由接口带起止时间，无需人工打卡。未见按雇佣类型分表 | §12.11.5 ⑥ |
| 结果型外包 | Manufacturing Outside Processing：供应商承接工序，in-process 期间不可报工序事务；**收货时自动回报工序完成**（非序列化工序由 Receiving 调 Manufacturing 自动报工），并通过 Orchestration 生成 Shipment / Supply Order Line | §12.11.5 ⑦ |

#### 12.11.2 与我方对照

| Fusion | 我方 | 判定 |
|---|---|---|
| Employee / Contingent Worker / Nonworker | `resource.resource_kind`（internal / external）+ `employment`（员工）+ `external_worker`（外协入场） | **一致**：人员类型是属性，不建对象族 |
| Payroll relationship = Element Entry Only | 无薪酬域；外部成本走派工单 `rate_card` / 委外结算 | 不涉及（不做 Payroll / Absence） |
| T&L 单一工时入口 + 多消费者 | `time_entry` 唯一事实；消费者 = 项目成本 / 工单成本 / 服务计费（G-5）/ 运营报表 | **一致**，需明示消费者清单（见 12.11.4） |
| Debrief：labor + travel 都进 time card | `time_entry.labor_type`（**G-13b**）承载 work / travel | **一致**（G-13b 正是补差旅口径） |
| Third Party 资源组 + 角色 | `resource_kind='external'` 资源承接 `tasks.executor_resource_id` | **一致**；缺身份桥 → **G-13c** |
| WFM 按登录用户计时 | `time_entry.resource_id` + `work_date` + `minutes` | **一致** |
| Outside Processing 不报内部工序事务 | `work_order_operation.is_outside_processing` / `work_order.execution_mode`（**G-13a**）不记外部工时 | **一致** |

#### 12.11.3 采纳与不采纳

采纳：

1. **人员类型是属性**：不建第二套人员 / 执行对象（对应 §13.9「执行层零新增」：任务、工序、报工不区分内外）。
2. **工时单一入口 + 多消费者**：`time_entry` 为唯一事实；`timesheet` 在混编模式降级为「期间汇总快照 + 审批载体」（对应 `timesheet_line.time_entry_id`）。
3. **差旅是工时的一部分**（`labor_type`），不另立单据。
4. **结果型外包不记内部工时**，只按产出 / 合同结算；不把外部产出塞进 time card。

不采纳：

- HCM Payroll / Absence / 全套人事主数据**不在本方案实现**；但若后续在 HCM 模块立项，须按 §13.10 的边界接入（只读消费工时、缺勤只写 `resource_availability`、pay rate 不进履约域），不得新开第二个工时写入口。
- VMS / TSP 自助门户：第三方结果由接口回传或内部代录（与 §12.6、§12.10 一致）。

#### 12.11.4 对 §13.9 的修正与补充

- **分治结论不变**：§13.9.5 的 A / B / C 三模式与 Fusion 取向一致，不需要退回「统一工时表」。
- **补充工时消费者清单**（并入 G-13c 验收）：项目成本、工单成本、服务计费（G-5）、运营报表；任何消费者**只读** `time_entry` 或 `labor_fact` 视图，不得回写。
- **补充约束**：A 模式下 `timesheet` 只做汇总与审批，**不得成为工时第二写入口**（与 F5、C17 一致）。
- **补充验收（编号 42–43，接 §13.9.5 验收 39–41）**：
  - 42. `labor_fact` 的四个消费者读到的同一 `time_entry` 数值一致（无二次换算分叉）。
  - 43. 差旅工时（`labor_type='travel'`）计入工时总额但不自动计费，费率口径由 G-13b 决定。

#### 12.11.5 来源

① HCM 人员类型（Employee / Contingent Worker / Nonworker / Pending Worker）：Oracle HCM 官方文档（人员类型与工资关系）；本节以 ② 的 T&L 支持范围为准。
② Oracle Time and Labor — Contingent Worker（Single source of time entry for all workers）：http://docs.oracle.com/cd/E26401_01/doc.122/e59070/T83865T412704.htm
③ Oracle Time and Labor Datasheet（原生集成 Global HR / Absence / Payroll / Project Costing，覆盖 employees + contingent workforce）：https://www.oracle.com/tw/a/ocom/docs/applications/hcm/oracle-hcm-time-and-labor-ds.pdf
④ Oracle Field Service — Working with Debriefing（labor = travel + working time）：https://docs.oracle.com/en/cloud/saas/field-service/faaca/c-use-debrief-plug-in.html
⑤ Oracle Field Service Implementation Guide — Setting up Third Party Field Service Resources（Third Party 资源组 + 三角色）：http://docs.oracle.com/cd/E18727_01/doc.121/e12786/T342471T342478.htm
⑥ Oracle WFM User Guide — Clock Process（按用户 clock in/out，24h 上限）：https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/clock-in-and-out.html
⑦ Oracle SCM — How Goods Are Received and Delivered for Outside Processing（收货自动回报工序完成）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/faims/how-goods-are-received-and-delivered-for-outside-processing.html
⑧ Oracle SCM — Using Manufacturing（Outside Processing → Orchestration → Shipment / Supply Order Line）：http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23d/faumf/using-manufacturing.pdf

---

## 13. 单一事实规约（Single Source of Truth）

> 本节回答一个问题：**每个业务事实到底由谁写？** 结论是「一事一主、事实优先、物化只读、守恒对账、幂等重放」。本节只做约束与审计，不新增对象。

### 13.1 事实清单与唯一写入口

| 事实 | 唯一真源（写入口） | 物化/只读方 | 物化字段 | 备注 |
|---|---|---|---|---|
| 计划量 | 来源单据行（`sales_order_lines.qty_ordered` 等）→ 建行时快照 | 履约行只读 | `qty_requested` | 建行后不随来源静默变更，变更走 `change_version` |
| 已分配量 | `fulfillment_order_line_service.allocate` | 只读 | `qty_allocated` | 恒等于 `qty_requested − qty_cancelled` |
| 已发运量 | **交付侧**：`delivery_lines` 实发事实（`ship` / `internal_transfer`） | 履约行只读 | `qty_shipped` | 只经物化器 SUM 重算；**禁止行服务自增** |
| 已签收/核销量 | 交付通道：`delivery_lines` 实收事实；提货通道：`fulfillment_pickup_lines` 核销流水 | 履约行只读 | `qty_fulfilled` | 唯一派生 = 流水平（跨全部来源单据） |
| 已取消量 | 变更/取消动作 | 只读 | `qty_cancelled` | 只增不减 |
| 行状态 | `transition_engine`（YAML `transitions:`）+ `apply_state` | `RollupSpec` 读 | `status` | 数量达标由物化器触发迁移，调用方不得直接改 |
| 头状态 | `derived_rollup.RollupSpec`（`fulfillment_derived_at` 水位） | 只读 | `status` | 唯一派生（CAP-29） |
| 预留 / 可用量 | `inventory_reservation` / `stock_availability_service` | 履约行只读 | `allocated_available_qty`（快照） | 快照不参与派生，实时口径只读可用量服务 |
| 实收量 | `delivery_lines`（`receipt` / `purchase_delivery`） | CAP-29 读 | — | 与发运量按 `direction` 区分 |
| 质检合格/拒绝量 | `inspection_lines`（`disposition`） | CAP-29 读 | — | 只改质量状态与可用量，不改履约 `status` |
| 任务进度 | `tasks.status`（Gen2 状态机） | `workflow_runs` 聚合；单据 `RollupSpec` 读 | — | 单据不得存任务进度副本 |
| 工序进度 | `work_order_operations.status`（tasks 投影） | 只读 | — | 服务/生产通道 |
| 仓单 | `task_group(group_type='warehouse_order')` | 只读投影 API | — | 库中无 `warehouse_orders` 表 |
| 波次 | `wave` / `wave_lines` | 只读 | — | 消费交付需求，不消费履约行 |
| 服务状态 | `service_events`（append-only 事实）+ 服务计划行 `sales_order_schedules.status` | 只读 | — | `work_orders` 无 `service_status` 字段（§15.2 已修正） |
| 来源敞口 | `fulfillment_source_profile.open_qty_action` + 来源单据行 | 建行时计算 | `open_qty_at_build` | 快照，不参与派生 |
| 完成口径（`accepted_qty`） | 交付行实收 − 质检拒绝 | CAP-29 物化 | `qty_fulfilled`（口径参数化） | 由 `completion_basis` 选择 |

### 13.2 五条规约

- **R1 一事一主**：每个事实只能有一个写入口；其它对象只读或从真源派生。写入口变更必须改本节，不得在服务里就地扩展。
- **R2 事实优先**：执行流水（交付行 / 核销行 / 质检行 / `task_events`）是最终事实；计划字段与流水冲突时以流水为准，计划字段只用于校验与展示。
- **R3 物化只读**：`qty_allocated` / `qty_shipped` / `qty_fulfilled` / `qty_cancelled` 只能由物化器重算，业务代码禁止 `+=`、禁止覆盖写、禁止跨来源求和。
- **R4 守恒与对账**：三条通道各自成立守恒式（见 §13.3 A6），并有对账巡检兜底（§13.4，期望恒为 0）。
- **R5 幂等**：所有写流水入口必须带幂等键（提货 `idempotency_key`、任务 `origin_key`、核销 `request_id`）；重放不得产生第二条事实。

### 13.3 现存双写点与收敛（审计发现）

| # | 问题 | 代码证据 | 收敛方案 |
|---|---|---|---|
| A1 | `qty_fulfilled` 有两个写方：行服务 `deliver/pickup/complete` 增量累加；`pickup_service._update_line_fulfilled` 用 `SUM(qty_picked)` **覆盖** | `pickup_service.py` `_sum_picked` 仅按**当前 pickup** 过滤（`WHERE fulfillment_pickup_id = ? AND fulfillment_line_id = ?`），`_update_line_fulfilled` 直接 `ds.update(qty_fulfilled=total)` | 提货侧只写 `fulfillment_pickup_lines` 流水；物化器按**全部 pickup** `SUM` 重算 `qty_fulfilled`。行服务 `pickup` 动作退役为校验器 |
| A2 | `qty_shipped` 双账：行服务 `ship` 自增 vs 交付行实发；且 `shipment_service` 完全不回写履约行 | grep `shipment_service.py` 对 `fulfillment_order_lines/qty_fulfilled/qty_shipped` **无匹配** | `ship` 通道的 `qty_shipped` 由物化器 `SUM(delivery_lines 实发)` 重算；行服务 `ship` 仅校验，不落数。`shipment_service` 建交付行即成为真源，无需额外回写 |
| A3 | `complete` 可绕过发运量伪造完成 | 行服务 `complete`：`qty_fulfilled = qty_requested − qty_cancelled` | `transitions.complete.applies_to` 限定 `pickup` / `acceptance`；`ship` / `receipt` 通道禁止 `complete`，完成只由数量物化推进 |
| A4 | `shipment_id` 兼容列 | `fulfillment_order_line.yaml` L652 | 声明为「最近一次展示缓存」，只读展示，**不参与派生**；v488 移除 |
| A5 | `allocated_available_qty` 是建行快照 | `fulfillment_sourcing_service.py` L311 `alloc.get('available_qty')` | 明确快照语义；实时可用量只读 `stock_availability_service`，不得据快照决策 |
| A6 | 守恒式不能跨通道复用 | 三通道语义不同 | 分别成立：`ship`：`requested = cancelled + shipped + open_unshipped`，且 `0 ≤ fulfilled ≤ shipped`；`pickup`：`requested = cancelled + fulfilled + open_unpicked`（shipped=0）；`receipt`：`requested = cancelled + received + open_unreceived`。行服务现有 `cancel` 公式按 ship 通道「在途不可取消」保守口径保留，需在 transition 注释写明 |
| A7 | 头状态存在 `_assert_status` + `transitions` 双写遗留 | `pickup_service._assert_status` 与 `apply_state` 同用 | 统一走 `transition_engine` + `RollupSpec`；`_assert_status` 只做前置断言，不写状态 |
| A8 | `fulfillment_pickup.status` 被误当履约进度 | 提货单自身 `pending/ready/completed/expired/cancelled` | 定位为**提货单据生命周期**，不是履约进度第二事实源；履约进度只看行/头 `status` 与数量 |

### 13.4 对账巡检口径（期望结果恒为 0）

| # | 巡检 | 判据 |
|---|---|---|
| C1 | 行核销量与流水平不符 | `line.qty_fulfilled ≠ Σ(fulfillment_pickup_lines.qty_picked) + Σ(delivery_lines 实收)` |
| C2 | 行发运量与交付事实不符 | `line.qty_shipped ≠ Σ(delivery_lines 实发)`（`ship` 通道） |
| C3 | 完成量超过发运量 | `ship` 通道 `line.qty_fulfilled > line.qty_shipped` |
| C4 | 分配量与计划量失衡 | `line.qty_allocated ≠ line.qty_requested − line.qty_cancelled` |
| C5 | 头状态与重算不符 | `header.status ≠ RollupSpec 重算结果` |
| C6 | 已完成行仍有敞口 | `line.status='fulfilled' AND open_qty > 0` |
| C7 | 任务悬空引用 | `tasks.doc_ref_type='fulfillment_order_line'` 且 `doc_ref_id` 不存在 |
| C8 | 已取代行仍被引用 | `line.superseded_by_line_id IS NOT NULL` 且仍被活跃任务引用 |

### 13.5 补充验收（叠加 §10.1 / §11.6）

14. 三条通道守恒式分别成立，且互不套用（`ship` / `pickup` / `receipt`）。
15. 数量物化字段全部只经物化器重算，业务代码零直接 `+=` / 覆盖写（静态扫描 + 单测断言）。
16. §13.4 对账巡检全部为 0（含多提货单场景：同一履约行跨多张 pickup 核销不丢量）。
17. `shipment_id` / `allocated_available_qty` 只读，不参与任何派生与决策。
18. `complete` 动作在 `ship` / `receipt` 通道被 transition 拒绝（`applies_to` 生效）。

### 13.6 与 CAP-29 的关系

- CAP-29 原本只解决**头状态**派生（`RollupSpec` + `fulfillment_derived_at` 水位）。
- §13 把同一原则下沉到**行级数量**：派生链变为 `执行流水 → 行数量（物化器）→ 头状态（RollupSpec）` 两段。
- 水位复用：`fulfillment_derived_at` 同时标记「行数量最近重算时间」与「头状态最近派生时间」，一次重算两段推进。
- 通道适配器即物化器：`ship` / `pickup` / `receipt` 各自的适配器只负责把流水 SUM 成行数量，**不做业务加减**。

### 13.7 单一事实审视（v10：新增章节回灌）

> 审视范围：§12.9（Service↔SCM）、§12.10（外包与工时）、§15（服务编排）、§16（服务双链路）与 §13.1–§13.6 的一致性。
> 分级：**硬冲突**（同一事实两个写入口，必须先修）/ **登记缺口**（事实存在但未登记真源）/ **口径缺口**（编号、幂等键、状态语义）。

| # | 级别 | 现状（证据） | 问题 | 裁定 |
|---|---|---|---|---|
| F1 | 硬冲突 | §13.1「实收量 = `delivery_lines`（`receipt` / `purchase_delivery`）」；§15.5 / §16.7「采购验收唯一入口 = `receipt_lines`」 | 同一"采购实收"出现两个载体，物化器与 3-way 可能各读一套 | `delivery_lines` 只承载**出库交付实收**（销售 / `internal_transfer`）；采购入库与采购服务验收一律 `receipt_lines`。存量 `purchase_delivery` 用法降级为**只读兼容**，不新增写入 |
| F2 | 硬冲突 | §13.1「完成口径 = 交付行实收 − 质检拒绝 → `qty_fulfilled`」；§15.5「`accepted_qty` 是计划行字段」；§15.8「验收真源 = `service_events(accept)`」 | `accepted_qty` 被同时当作"计算口径"与"字段"，且销售 / 采购载体不同 | 两段派生定稿：**事实流水 →（载体）`accepted_qty`（物化只读）→（汇总）`qty_fulfilled`**。销售服务载体 = 计划行 `accepted_qty`；采购载体 = `receipt_lines`（`qty_received − qty_rejected`）；`completion_basis` 只决定第三段求和口径 |
| F3 | 口径缺口 | §13.3 A6 只列 `ship` / `pickup` / `receipt` 三条守恒式 | §15.6 的 `acceptance` / `onsite` / `remote` 无守恒式 | 扩为四通道（§13.7.2）；`onsite` / `remote` **不产生数量事实**，按次计费必须落到 `acceptance` 载体，禁止直接写 `qty_fulfilled` |
| F4 | 口径缺口 | §16.6 提案新增 `billing_qty` / `billed_qty`，但 `sales_order_billing_plan` 当前只有 `billing_amount` / `billed_amount` | 新字段若成为第二套"已开票量"真源，会与发票行重复记账 | 已开票量 / 额唯一真源 = `customer_invoice_lines`（AR）与 `vendor_invoice_lines`（AP）；`billed_qty` / `billed_amount` 只是只读物化投影（C19）；`billing_qty` = 可开票量快照（来源 `Σ accepted_qty`，只读）。G-9 未立项则不建 `billed_qty`，C16 不生效 |
| F5 | 登记缺口 | §13.1 无 `time_entry` / `timesheet` / `external_worker_invoice` | §12.10 承认的三类执行事实未进事实清单 | 补 3 行（§13.7.1）；工时真源 = 登记 / 计时器，结算真源 = 结算明细，`total_hours` / `amount` 为派生投影 |
| F6 | 登记缺口 | §13.1 只声明 `work_order_operations.status` 为 tasks 投影，`qty_confirmed` 写入口未定义 | 工序合格量可能被多处回写 | `qty_confirmed` 真源 = 工序完工决策载荷，由工序服务物化回写；`status` 由 tasks 终态聚合。**现有真实写入口实现期核实**（未核实，不假设已单写） |
| F7 | 口径缺口 | 巡检 C1–C8（§13.4）、C9–C12（§15.8）、C13–C16（§16.6）分散三节 | 编号无统一登记，新增巡检易撞号 / 重复定义 | §13.7.3 建唯一编号目录；§13.4 / §15.8 / §16.6 只定义不重排；新增巡检先登记编号再写判据 |
| F8 | 口径缺口 | §13.2 R5 幂等键只列提货 / 任务 / 核销 | 验收事件、收货过账、工时、工时单无幂等约定 | 补齐：`service_events(accept)` = `{work_order_id}:{schedule_id}:{accept_seq}`；收货过账 = `{receipt_no}:{line_no}:{posting_seq}`；工时 = `{resource_id}:{work_date}:{source}:{source_ref}`；工时单 = `{external_work_order_id}:{period}` |
| F9 | 口径缺口 | `external_work_order.status` = `open/active/closed/cancelled` | 易被当作执行进度（与 A8 同构） | 定位为**派工档期状态**；执行进度只看 `timesheet.status` 与工时事实，履约数量仍走 `qty_fulfilled` |

#### 13.7.1 事实清单增量（并入 §13.1）

| 事实 | 唯一真源（写入口） | 物化 / 只读 | 物化字段 | 备注 |
|---|---|---|---|---|
| 采购实收量 | `receipt_lines.qty_received`（过账后） | 履约 / 发票匹配只读 | — | 拒收量 `qty_rejected` 由质检处置回写；与 F1 裁定一致 |
| 销售服务验收量 | `service_events(accept)`（append-only） | 计划行只读 | `sales_order_schedules.accepted_qty` | `completion_basis='accepted_qty'` 时汇总到 `qty_fulfilled` |
| 采购服务验收量 | `receipt_lines`（`schedule_kind='service'`） | 发票匹配只读 | — | 验收量 = `qty_received − qty_rejected`；3-way 依据 |
| 内部工时 | `time_entry`（资源 × 日期 × 分钟） | 成本 / 计费只读 | — | `billable` 决定可计费；`labor_type` 见 G-13b |
| 外部工时 | `timesheet`（供应商提交） | 结算只读 | `total_hours` | `submitted` 后禁改，`invoiced` 锁定 |
| 外部用工结算 | `external_worker_invoice` + 明细 | 应付只读 | `amount` | `source_timesheet_ids` 仅索引入口，明细为准（SS11） |
| 已开票量 / 额 | `customer_invoice_lines` / `vendor_invoice_lines` | billing plan / PO 只读 | `billed_amount`（`billed_qty` 若建） | 恒等式 C19；手工写被拒 |

#### 13.7.2 四通道守恒式（替换 §13.3 A6 的三通道表述）

| 通道 | 守恒式 | 约束 |
|---|---|---|
| `ship` | `requested = cancelled + shipped + open_unshipped` | `0 ≤ fulfilled ≤ shipped` |
| `pickup` | `requested = cancelled + fulfilled + open_unpicked` | `shipped = 0` |
| `receipt`（物料 / 采购服务） | `requested = cancelled + received_ok + rejected + open_unreceived`，`received_ok = Σ(qty_received − qty_rejected)` | 采购服务另加 `Σ invoiced ≤ Σ received_ok` |
| `acceptance`（销售服务） | `Σ accepted_qty（全部 service 计划行） + open_unaccepted = qty_requested − qty_cancelled` | 单计划行 `0 ≤ accepted_qty ≤ promised_qty − cancelled_qty` |

- `onsite` / `remote`：不产生数量事实；需要数量时一律折算为 `acceptance` 通道（计划行 `service_visit_no`）。按工时计费时工时只进 `time_entry`，不改履约数量。

#### 13.7.3 巡检编号目录（唯一登记处）

| 区段 | 定义位置 | 覆盖 |
|---|---|---|
| C1–C8 | §13.4 | 通用履约（数量 / 状态 / 任务引用） |
| C9–C12 | §15.8 | 服务编排（验收超计划、事件流一致、终验不足、采购超验收开票） |
| C13–C16 | §16.6 | 服务双链路（验收超计划汇总、额度、已验收被改写、未验收即开票） |
| C17–C19 | 本节 | 工时 / 外包 / 开票投影（见下） |
| C20 | 本节 | 薪酬 / 考勤侧工时汇总对账（外部口径，随 P7 启用） |
| C21 | §13.11 | 同一人员时段重叠跨来源双录（见 §13.11.5） |

| # | 巡检 | 判据 |
|---|---|---|
| C17 | 工时单与工时明细不符 | `timesheet.total_hours ≠ Σ time_entry.minutes / 60`（同一 `external_work_order_id` 下） |
| C18 | 外包结算金额与明细不符 | `external_worker_invoice.amount ≠ Σ(明细行金额)`（`source_timesheet_ids` 仅索引） |
| C19 | 开票投影与发票行不符 | `billing_plan.billed_qty / billed_amount ≠ Σ customer_invoice_lines`（字段存在时） |
| C20 | 薪酬 / 考勤侧工时汇总与本平台工时两级对账 | ①原始对账：`Σ raw_punch_minutes ≈ Σ time_entry.minutes`（发现漏打卡/重复报工）；②认定对账：`Σ approved_minutes = Σ time_entry.minutes - break - rounding`（发薪与计费一致性）。两级容差默认 5 分钟/人/日（`reconciliation_tolerance_minutes`），净工时不再要求等于原始分钟；随 P7 启用 |
| C21 | 同人时段重叠跨来源双录 | 存在两条 `time_entry`：`resource_id` 相同、`started_at/ended_at` 区间重叠、`source_system` 不同（见 §13.11.5） |

> 新增巡检必须先在本表登记编号，再在所属章节写判据；已有编号不得重排（跨章节引用稳定性优先）。

### 13.8 实现方案（P0–P6）

> 原则：只补登记与收敛写入口，**不新增对象、不新增执行引擎**；每阶段可独立合并与回滚。先立"五类写入口红线"，再改代码。

#### 13.8.1 写入口红线（五类）

| 类别 | 唯一写入口 | 明确禁止 |
|---|---|---|
| 数量 | `fulfillment_qty_materializer`（新增薄模块）+ `RollupSpec` | 行服务 `+=`、`pickup_service._update_line_fulfilled` 覆盖写、通道适配器改数量 |
| 状态 | `transition_engine`（YAML `transitions` + `applies_to`） | `_assert_status` 写状态、通道直接 UPDATE `status` |
| 验收 | `service_events(accept)`（销售）/ `receipt_lines` 过账（采购） | 工单 `Resolved`、任务终态、SLA 里程碑直接写 `accepted_qty` |
| 开票 | `customer_invoice_lines` / `vendor_invoice_lines` 过账 → 回写 `billed_*` | billing plan / PO 手工写 `billed_*`；`acceptance_gate` 未满足先开票 |
| 工时 | `time_entry` 登记（内部）/ `timesheet` 提交（外部） | 结算单改 `total_hours`、由工单状态推导工时 |

#### 13.8.2 阶段

| 阶段 | 目标 | 改动点 | 验收 | 风险 |
|---|---|---|---|---|
| P0 | 事实登记补全（仅 spec） | §13.1 / §13.3 A6 / §13.7 落定；产出写入口白名单 | 本 spec v10 评审通过；§13.1 与 §15.8 / §16.7 无相反表述 | 无代码风险 |
| P1 | 数量物化器统一 | 新增 `fulfillment_qty_materializer.recompute_line(line_id, reason)`，按通道注册 SUM；退役 `pickup_service._update_line_fulfilled` / `_sum_picked`；行服务 `ship/deliver/pickup/complete` 改为"只写流水 → 调物化器"；四处触发（交付行过账 / 提货核销 / 收货过账 / `service_events(accept)`）同事务调用 | C1–C4 = 0；多 pickup 不丢量；静态扫描零直接赋值 | **本方案最高风险**（影响全部通道数量）→ 先影子重算只对比、不写库 |
| P2 | 状态收敛 | `complete.applies_to = [pickup, acceptance]`；`_assert_status` 降级为断言；`RollupSpec` 为唯一头状态写方 | C5 / C6 = 0；§13.5 第 18 条单测 | 历史脏状态需一次性重算 |
| P3 | 服务双链路验收（G-1 / G-9） | 销售：计划行加 `accepted_qty/accepted_at/accepted_by/acceptance_evidence_ref`（v486 可空）+ `service_events(accept)` 幂等；采购：`receipt_lines` 服务语义 + `service_acceptance_required` 决定 2-way/3-way；billing：`acceptance_gate`（默认 `none`）→ `billing_qty` 快照，`billed_qty` 仅 G-9 立项才建 | C9–C16 = 0；未验收开票被拦；采购超额度被拒 | 影响开票；默认 `none` 保持向后兼容 |
| P4 | 外包与工时（G-13a / G-13b / G-13c） | `work_order.execution_mode`（`internal/supplier/mixed`）+ `outsourced_party_id`；`time_entry.labor_type`（`work/travel`，默认 `work`）；`resource.external_worker_id` + `timesheet_line.time_entry_id`（混编桥）；整单外包不派内部工序任务，改挂 `external_work_order` | C17 / C18 = 0；§13.9.5 第 39–41 条 | 与工单费用汇总桥接（并入 G-5）需同步评审 |
| P5 | 采购进度付款与费用覆盖（G-11 / G-5，评审后） | G-11：`purchase_order_lines.service_progress_basis` + `purchase_order_schedules.promised_amount/percent` + `receipt_lines.accepted_amount`；G-5：权益覆盖比例 / 额度作为定价输入 | C14 = 0；覆盖判定单测 | **前置阻塞**：`promised_qty` 可空与 R-SCH-0~4 不变量冲突尚未有迁移方案，开工前必须出方案 |
| P6 | 巡检与静态扫描固化 | C1–C21 聚合只读巡检（C20 / C21 随 P7 启用；按 org 分页，异常退出码非 0）；静态扫描白名单 = 物化器模块 + `transition_engine` | CI 接入；§13.8.5 第 33–36 条 | 巡检 SQL 成本需限流 |
| P7 | HCM 时间协同（**已确认规划，排 P4 之后**） | `time_entry` 增补可空字段：`source_system`、`origin_key`（唯一）、`started_at`/`ended_at`、`ot_minutes`、`approval_status`/`approval_ref`（`labor_type` 随 P4/G-13b）；适配器按 `origin_key` 幂等；`hcm_time_sync` 三级开关（off/read/authoritative）；C21 时段重叠巡检 | §13.11.6 第 47–52 条 | 需与 HCM 对齐 `origin_key` 格式、审批状态词表与假别映射 |

#### 13.8.3 迁移与开关

1. v486 只加可空列（`accepted_*`、`execution_mode`、`outsourced_party_id`、`labor_type`、`acceptance_gate`、`billing_qty`），flag 默认 off。
2. P1 物化器先跑**影子重算**：写对比日志（`line_id / 字段 / 现值 / 重算值`），连续一周零差异后再切写路径。
3. v487 收紧必填 / 撤 flag；旧写路径（`_update_line_fulfilled`、行服务自增）随该版本删除，不留兼容分支。
4. 回滚：P1 保留旧函数一个版本但加 `@deprecated` 与调用点告警；P3 的 `acceptance_gate` 默认 `none` 即等价回滚。

#### 13.8.4 实现期待核实（不得当结论）

| # | 待核实 | 影响 |
|---|---|---|
| V1 | `work_order_operations.qty_confirmed` 现有真实写入口 | F6 收敛方案 |
| V2 | `delivery_lines` 是否存在 `purchase_delivery` 存量用法 | F1 兼容只读范围 |
| V3 | `sales_order_schedules` / `purchase_order_schedules` 的 `promised_qty` 现状与 R-SCH-0~4 不变量 | G-11 迁移方案 |
| V4 | `receipt_lines` 是否已有 `posting_seq` 或等价过账幂等键 | F8 幂等落地方式 |

#### 13.8.5 补充验收（编号 33–36，序列接 §16.7）

33. 数量 / 状态 / 验收 / 开票 / 工时五类写入口在静态扫描白名单外零写入（§13.8.1）。
34. C1–C19 聚合巡检在影子期与切换后均恒为 0。
35. 采购实收只经 `receipt_lines`；`delivery_lines` 无新增采购写入路径（存量仅只读兼容，F1）。
36. 工时与外包结算恒等式成立（C17 / C18）；差旅工时是否计费由参数决定，默认不计入可计费工时；C20 采用「原始 / 认定两级对账 + 默认 5 分钟容差」，不要求净工时等于原始分钟。

### 13.9 内外工时与执行对象：统一边界

> 结论：**按用工模式分治 + 共同契约**。内部与外部的主要差异是"人员属性 + 审批/结算流程"；混编用工（A）必须统一执行与工时载体，派工型 / 结果型外包（B / C）保留独立单据，见 §13.9.5。

#### 13.9.1 现状差异（代码事实）

| 维度 | 内部 `time_entry` | 外部 `timesheet` / `timesheet_line` |
|---|---|---|
| 主体 | `resource_id`（内部资源档案） | `external_work_order.external_worker_id`（经派工单间接） |
| 颗粒度 | 资源 × 日期 × **作业引用**（一天可多条） | 工时单 × 日期（一天一条，跨作业合并） |
| 作业引用 | `work_order_id` / `work_order_operation_id` / `project_task_id` / `resource_assignment_id` | 仅 `external_work_order_id`（无工序 / 任务） |
| 单位 | `minutes`（整数，1–1440） | `hours` + `ot_hours`（小数，加班单列） |
| 流程 | 无审批（`manual` / `timer` / `import`） | `draft → submitted → approved → rejected → invoiced`，`invoiced` 后锁定 |
| 计费 | `billable` + 内部成本率 | `rate_card_id`（派工单）+ 结算单 |
| 权限 | 内部人员可见工单 / 项目 | 外部人员仅见自己的派工单 |

#### 13.9.2 统一什么（契约层）

1. **五要素事实契约**：主体（party）/ 日期 / 时长（统一折算为分钟）/ 作业引用（多态 `work_ref_type` + `work_ref_id`）/ `billable` + `labor_type`。两侧字段命名与精度向该契约对齐；`hours → minutes` 只做折算，不改字段语义。
2. **只读并集视图** `labor_fact`（`UNION ALL`）：供成本汇总、服务计费（G-5）、SLA / 工时报表使用；视图不可写，不构成第二真源。
3. **统一枚举**：`labor_type`（`work` / `travel`，G-13b）与 `billable` 两侧同字典；`timesheet_line` 补 `labor_type`（可空，默认 `work`）。
4. **统一汇总桥**：`labor_cost_bridge` 按工单 / 履约行输出"人工成本 + 可计费工时"，内外同口径，供 §15 计费与 G-5 覆盖判定。
5. **统一幂等键**：见 §13.7 F8（内部 `{resource_id}:{work_date}:{source}:{source_ref}`；外部 `{external_work_order_id}:{period}` + 行 `{timesheet_id}:{work_date}`）。

#### 13.9.3 不统一什么（存储层）

> 以下"保留"适用于 B / C 模式；A 混编模式的执行与工时载体见 §13.9.5。

| 对象 | 保留原因 |
|---|---|
| `time_entry` | 内部按作业 / 工序实时登记、无审批；与项目任务、工序强关联 |
| `timesheet` / `timesheet_line` | 外部按周期由供应商提交、买方审批、`invoiced` 后锁定；与结算单、费率卡绑定；A 模式下只做 `time_entry` 的周期汇总与审批 |
| `work_order` | 我方执行单据（工序 / 任务 / 物料 / 成本），状态机与权限属内部 |
| `external_work_order` | 派工档期与商务合同（供应商 / 费率 / 周上限），不是执行进度真源（F9） |

合并代价（不采纳）：外部审批流与锁定语义会污染内部实时登记；内部工序颗粒度会强加给供应商；权限边界失效；迁移期双写风险高于收益。

#### 13.9.4 与 G-13 的关系与验收

- **G-13b** 从"只加内部 `labor_type`"扩为"内外同字典"：`time_entry.labor_type` + `timesheet_line.labor_type`（均可空、默认 `work`）。
- **G-13a** 仍只加在 `work_order` 上（`execution_mode` + `outsourced_party_id`）：整单外包时 `work_order` 是执行锚，`external_work_order` 是其商务 / 派工合同，二者 1:N。
- 任务契约统一：内部执行人走 `service_visit` 任务；外部只建"供应商完工确认"任务（同一 `task_kind`，`executor_type` 不同），验收仍只走 §13.7 的验收载体。
- 迁移：v486 只加可空列与只读视图；历史 `hours` 不搬迁，视图内折算；不改任何既有写入路径。
- 验收（编号 37–38，接 §13.8.5）：37. `labor_fact` 视图只读，任何写入被拒；38. 内外 `labor_type` / `billable` 字典一致，折算后无精度丢失。

#### 13.9.5 混编用工（劳务外包与正式员工同岗执行）

> 场景：外部劳务人员与正式员工在同一仓库 / 产线 / 服务现场，按同一任务与工序执行。此时"外部 = 周期工时单"的假设不成立，需按用工模式区分。

| 用工模式 | 执行载体 | 工时事实 | 结算 |
|---|---|---|---|
| **A 混编劳务**（agency / 劳务外包） | 与员工相同：`tasks`（`executor_resource_id`）+ `work_order_operation` 报工 | **`time_entry` 唯一事实**，外部人员以 `resource.resource_kind='external'` 接入 | `timesheet` 由 `time_entry` 汇总生成（期间快照），审批后结算 |
| **B 派工型外包**（单人 / 小队独立作业） | 可选 `service_visit` 完工确认任务 | `timesheet_line`（供应商提交，无内部任务执行） | `timesheet` → `external_worker_invoice` |
| **C 结果型外包**（工序委外 / 整单外包） | `work_order_operation.is_outside_processing` / `work_order.execution_mode` | 不记外部人员工时 | 委外 PO / 委外结算，按产出或合同 |

模式 A 的统一点（新增 **G-13c** 混编用工身份与工时汇总桥）：

1. **身份桥**：外部人员以 `resource`（`resource_kind='external'`，`party_id` 必填）参与指派与工时；新增弱引用 `resource.external_worker_id` → `external_worker`，避免"同一 party 两套身份"。`external_worker` 继续管入场 / 离场 / 供应商 / 合同，不参与执行。
2. **工时**：只写 `time_entry`（`resource_id` + 作业引用 + `minutes`）；成本率由 `labor_cost_bridge` 按 `resource_kind` 解析（员工 = 内部成本率；外部 = 派工单 `rate_card`）。
3. **结算**：`timesheet_line` 增加可空 `time_entry_id`；有值时 `hours` 必须等于对应 `time_entry.minutes / 60`（C17 扩展校验），`timesheet` 只做周期汇总与审批，不再独立录工时。
4. **执行层零新增**：任务 / 工序 / 报工对象不区分内外，仅 `executor_resource_id` 指向外部资源；验收仍只走 §13.7 的验收载体。
5. **Fusion 对照校验（§12.11）**：Fusion HCM 把 Employee / Contingent Worker / Nonworker 统一为**人员类型**，Time and Labor 是「所有 worker 的单一工时入口」并被 Payroll / Project Costing / Costing / Absence 多消费者共享；第三方现场资源与自有技师同一调度体系；Outside Processing 收货自动回报工序完成、不记内部工时。→ 与本节的 A / B / C 分治**一致**，无需退回「统一工时表」；仅补两点：①工时消费者清单只读；②A 模式 `timesheet` 只做汇总与审批，不得作为第二写入口（并入 G-13c，验收 42–43）。
6. **验收（编号 39–41）**：39. 混编场景同一任务可由员工或外部资源执行，报工与 `time_entry` 正常；40. `timesheet_line.time_entry_id` 有值时工时恒等，独立篡改被拒；41. C 模式不产生外部人员 `time_entry`。

#### 13.10 前瞻：HCM 域（Payroll / Absence）接管边界

> 前提：薪酬（Payroll）、缺勤（Absence）与人事主数据后续在 **HCM 模块**规划。本节回答两件事：①会不会推翻 §13 的单一事实模型；②今天要预留什么，避免将来双写。
> 结论：**不推翻**。HCM 在本方案中的角色是「**下游消费者 + 可用性提供方**」，不是执行事实的写方。

##### 13.10.1 影响面判定

| 维度 | HCM 落地后的变化 | 影响判定 |
|---|---|---|
| 执行层（`tasks` / `work_order` / 工序报工） | 人员仍只是 `executor_resource_id` 引用 | **无影响** |
| 工时事实 `time_entry` | **HCM 已确认规划 T&L（考勤 + 工时管理）**，会形成第二个时间入口 | **需统一契约**（§13.11）：执行域保留采集，HCM 负责考勤结算；`time_entry` 增补 4 组可空字段（P7） |
| 工时单 `timesheet` | 劳务结算审批 ≠ 薪酬审批 | **无影响**，但需写明审批语义互不替代 |
| 成本 / 计费 | 成本率取 `external_rate_source` / `rate_card`；薪酬单价属 HCM | **无影响**，固化为规则（F10） |
| 排产 / 派工 | 缺勤影响人员可用性 | **弱影响**：已有 `resource_availability`（`availability_type='unavailable'`、`source='hr'`），只需 HCM 只读投影（F11） |
| 人员主数据 | `employee` / `external_worker` 可能由 HCM 主导 | **弱影响**：HCM 为主、我方为投影，靠 G-13c 的 `resource.external_worker_id` 桥接 |
| 跨域对账 | 若工时被复制到薪酬侧 | 新增 C20（本期只登记编号，不实现） |

结论：§13.9 的 A / B / C 分治、§13.8 的五类写入口红线、`time_entry` 唯一工时事实**全部成立**，无需新建表；但 HCM T&L 确认规划后，**必须统一时间契约**（§13.11），否则两域各记一套工时必然对不上。

##### 13.10.2 新增审视 F10–F12

| # | 类型 | 冲突 / 缺口 | 现状 | 裁定 |
|---|---|---|---|---|
| F10 | 口径冲突 | 薪酬单价（pay rate）、成本单价（cost rate）、计费单价（bill rate）三套口径未声明边界 | `time_entry` 不存费率；外部成本由 `external_rate_source` / `rate_card` 承载 | 履约域**只认 cost / bill**，永不读 pay rate；`time_entry` 不新增费率列；计费取 `rate_card`，成本走 `labor_cost_bridge` |
| F11 | 边界缺口 | 缺勤若被当作工时事实写入，会与 `time_entry` 冲突（同一天既有工时又"没来"） | `resource_availability` 已有 `availability_type` 与 `source`（含 `hr`） | 缺勤 = **可用性事实**，只落 `resource_availability(source='hr')`；不写 `time_entry`、不改 `tasks.status`；缺勤导致的换人走 `reassign`，不改历史报工 |
| F12 | 归属缺口 | 若 HCM 也建 Time & Labor，会出现两个工时写入口，且无幂等键 | `time_entry.entry_type` 仅 manual / timer / import，无来源系统字段 | **统一时间契约（§13.11）**：执行域是采集方，HCM 是考勤结算方；`time_entry` 增补 `source_system` + `origin_key`（唯一）等 4 组可空字段（P7）；同一 `origin_key` 禁止双写，结算口径由 `hcm_time_sync` 开关选边 |

##### 13.10.3 今天要做的 4 项预留（不新建对象；字段增量见 P7 / §13.11.3）

1. **写入口白名单**：`entry_type` 语义固定为 manual（人录）/ timer（计时器）/ import（外部适配器）；第三方与 HCM 只能走 import，并以 `source_system` 标记采集方。
2. **可用性入口**：`resource_availability.source='hr'` 定义为 HCM 投影入口，按 `(resource_id, start_at, availability_type)` 幂等 upsert；排产 / 派工只读，不反写。
3. **审批语义隔离**：`timesheet.status='approved'` 只表示**劳务结算**审批；将来薪酬审批不复用该字段，也不由 `timesheet` 驱动发薪。
4. **费用字段隔离**：履约域表（`time_entry` / `timesheet*` / `work_order*` / `fulfillment_*`）禁止薪资类字段，并入 §13.8.1 静态扫描红线。

##### 13.10.4 验收（编号 44–46，接 §12.11.4 的 42–43）

44. 缺勤只出现在 `resource_availability`（`source='hr'`），`time_entry` 无缺勤记录。
45. 同一 `(resource_id, work_date, entry_type, 作业引用)` 任一时刻只有一个写入口；`entry_type='import'` 的写入必须来自适配器白名单。
46. 履约域表不存在薪资字段（静态扫描通过）。

---

#### 13.11 时间与考勤统一模型（HCM T&L 协同）

> 前提：HCM 模块将建设 **Time & Labor（考勤 + 工时管理）**。本节回答「是否统一」以及统一到什么程度。

##### 13.11.1 结论：统一契约，分层归属（不并表、不双写）

| 层 | 职责 | 归属 | 载体 |
|---|---|---|---|
| **L1 原始时间采集** | 任务报工、工序报工、活动打卡、计时器、设备/终端时间 | **执行域（本方案）** | `time_entry`（时间事件） |
| **L2 考勤与工时结算** | 班次、请假、加班认定、异常处理、应付工时 | **HCM T&L** | HCM time card（外部） |
| **L3 成本与计费** | 工单成本、项目成本、服务计费（G-5）、报表 | 履约 / 财务（本方案） | 只读 L1 或 L2 |

关键判定：

1. **L1 必须留在执行域**：时间发生地是仓内 / 产线 / 服务现场，且必须带作业上下文（`work_order_operation_id` / `project_task_id` / `resource_assignment_id`）。HCM 无法替代工序级采集，否则成本与计费失去锚点。
2. **L2 归 HCM**：班次、假别、加班规则、考勤异常属于人事政策，不在履约域重建；HCM 消费 L1 事件，回传认定结果（加班、有效工时）。
3. **L3 按口径取数**：成本用 L1（实时）或 L2（已认定）；**计费只认 `billable` + 已认定工时**（策略开关决定是否要求 L2 已审批）。
4. **禁止双写**：同一原始时间只允许一个 `origin_key`；HCM 修正是**回写认定结果**，不是新建第二条工时。`timesheet`（外部劳务结算）与 HCM time card **无关**，两条审批链互不替代。

##### 13.11.2 归属矩阵

| 动作 | 执行域 | HCM T&L | 说明 |
|---|---|---|---|
| 采集原始时间（报工/打卡/计时） | **写** | 不收 | 设备/终端经 `source_system` 标记后导入 |
| 班次 / 请假 / 加班认定 | 只读投影 | **写** | 请假只经 `resource_availability(source='hr')` 影响排产 |
| 工时审批（考勤口径） | 只读 `approval_status` | **写** | 不建第二套审批 |
| 劳务结算审批（`timesheet`） | **写** | 不参与 | 外部劳务，与薪酬无关 |
| 成本归集 | **写**（读 L1/L2） | 不参与 | `labor_cost_bridge` |
| 服务计费（G-5） | **写**（读 L1/L2 的 `billable`） | 不参与 | pay rate 永不参与 |

##### 13.11.3 契约增量（`time_entry`，全部可空、向后兼容）

| 字段 | 类型 | 说明 | 必要性 |
|---|---|---|---|
| `source_system` | string | `erp`（本平台）/ `hcm` / `hcm_device` / `device` / `supplier`（设备打卡统一 `hcm_device`） | 区分采集方，供归一与对账 |
| `origin_key` | string | 源系统唯一键（`{source_system}:{biz_object}:{object_id}:{event_seq}`，≤ 120 字符），唯一索引（非空时） | 防双写 / 重放（落实 F12） |
| `started_at` / `ended_at` | datetime | 起止时刻；与 `minutes` 同时存在时校验 `minutes ≈ (ended-started)/60` | 考勤时段判定、重叠检测（F13） |
| `labor_type` | string | `work` / `travel` / `standby` / `training`（G-13b） | 差旅与待命口径 |
| `ot_minutes` | number | 加班分钟数，**HCM 认定值**（休息日/节假日/跨夜班允许 `ot_minutes = minutes`，不做 `≤ minutes` 硬校验）；未接入时为空 | 加班成本与合规（F14） |
| `approval_status` / `approval_ref` | string | HCM 考勤审批状态（`not_submitted/submitted/approved/rejected/cancelled/expired`）与外部实例弱引用；`source_system≠hcm` 时为空 | 只读投影，不自建审批（F15） |

不新增：费率列（F10）、请假工时行（请假只走 `resource_availability`）、第二张工时表。

##### 13.11.4 新增审视 F13–F15

| # | 类型 | 缺口 | 裁定 |
|---|---|---|---|
| F13 | 精度缺口 | `time_entry` 只有 `work_date + minutes`，无法判定班次归属、跨天、时段重叠 | 增 `started_at/ended_at`（可空）；`minutes` 仍为权威时长；有起止时做一致性校验；重叠检测进 C21 |
| F14 | 口径缺口 | 加班仅 `timesheet_line.ot_hours`（外部劳务），内部工时无加班口径 | 增 `ot_minutes`（由 HCM 认定回填）；`labor_type` 与加班**正交**（可同时"差旅 + 加班"）；成本按 `minutes` 与 `ot_minutes` 分段计价 |
| F15 | 审批缺口 | 考勤审批若在履约域重建，会与 HCM 冲突 | `approval_status/approval_ref` 仅作 HCM 投影；`timesheet.status` 不改语义（劳务结算）；两链互不驱动 |

##### 13.11.5 对现方案的影响

- **不改变**：§13.9 的 A/B/C 分治、§13.8 的五类写入口红线、`time_entry` 仍是工时唯一事实、`timesheet` 仍是外部劳务结算。
- **改变**：`time_entry` 从"只记日期+分钟"升级为"**时间事件**"（起止 + 来源 + 加班 + 审批投影），G-13b 的 `labor_type` 与 `ot_minutes` 正交。
- **新增巡检 C21**：同一 `resource_id` 的 `time_entry` 时段重叠（`started_at < 另一条.ended_at AND ended_at > 另一条.started_at`），且 `source_system` 不同 → 疑似双录（实装后**默认启用**，不依赖 `--include-p7`）。
- **开关**：`hcm_time_sync` = `off`（默认，全量本地）| `read`（L2 只读投影：带回加班与审批状态）| `authoritative`（计费/成本只认 L2 已认定工时）。迁移不阻断：`off` 时新字段为空，行为与现状一致。

##### 13.11.6 验收（编号 47–52）

47. `source_system` + `origin_key` 唯一：同键重复导入幂等返回原记录，不新增行。
48. 有 `started_at/ended_at` 的记录，`minutes` 与时长偏差 ≤ 1 分钟；缺失时按 `minutes` 正常记账。
49. 同一人员同一时段存在两条不同 `source_system` 的工时 → C21 报警，不自动合并。
50. `ot_minutes` 由 HCM 回填（`source_system='hcm'`）；履约不做 `ot_minutes ≤ minutes` 硬校验，上限由 HCM 当日认定工时决定（休息日/节假日允许 `ot_minutes = minutes`）。
51. `hcm_time_sync=authoritative` 时，未获 HCM 认定的工时不计费（`billable` 保留但不进计费汇总）。
52. 请假不产生 `time_entry`；`resource_availability(source='hr')` 与休假时段一致。

---

#### 13.12 HCM 协同分工与接口契约（跨 Agent）

> 背景：HCM 模块（Payroll / Absence / Time & Labor）由另一 Agent 负责。本节是**跨 Agent 的职责边界与接口契约**，双方按此并行开发、互不改对方表。

##### 13.12.1 分工矩阵

| 能力 | HCM 侧（另一 Agent） | 履约侧（本方案） | 共同 |
|---|---|---|---|
| 员工 / 外部用工主数据 | **主**：`employee` / `external_worker` 生命周期、入离场、用工分类 | 投影 + 执行引用（`resource`） | 身份桥 `resource.external_worker_id`（G-13c） |
| 考勤采集（打卡 / 班次 / 排班） | **主**：Web Clock、移动打卡、班次与排班规则 | 提供作业上下文（任务 / 工序 / 工位） | 原始时间事件契约（`origin_key`） |
| 工序 / 任务报工（L1） | 不参与 | **主**：`time_entry` 采集 | HCM 只读消费 |
| 时间认定（有效工时 / 加班） | **主** | 只读投影（`ot_minutes` / `approval_status`） | 认定结果回传 |
| 请假 / 缺勤 | **主** | 只读 `resource_availability(source='hr')` | 假别 → 不可用映射 |
| 劳务外包结算（`timesheet`） | 不参与 | **主** | 无 |
| 成本归集 / 服务计费 | 不参与（**不输出 pay rate**） | **主**：`labor_cost_bridge` / `rate_card` | 单价口径仅 cost / bill |
| 薪酬发放 | **主**（本方案不涉及） | 不参与 | 无 |
| 对账巡检 | 提供 HCM 侧工时汇总口径 | C20 / C21 | 差异处理流程 |

##### 13.12.2 HCM 侧应交付的 5 个能力

1. **工时认定结果回传**（HCM → 履约）：按 `origin_key` 回填 `approved_minutes`、`ot_minutes`、`approval_status`（`not_submitted / submitted / approved / rejected / cancelled / expired`）、`approval_ref`、`decided_at`、`revision`。语义：**只回填认定结果，不新建工时**；`revision` 递增表示修正，历史版本保留。
2. **可用性 / 缺勤投影**（HCM → 履约）：`resource_id`、`start_at`、`end_at`、`availability_type='unavailable'`、`reason_code`（假别）、`source='hr'`、`external_ref`。语义：按 `(resource_id, start_at, availability_type, external_ref)` 幂等 upsert；撤销用缩短 `end_at`，不物理删。
3. **人员主数据与状态变更**（HCM → 履约）：员工入离职 / 调岗 → `resource` 状态与可用性；外协 `external_worker.status`（onboarding / active / offboarding / terminated）→ 必须联动停用 `resource` 派工资格。
4. **（可选）考勤终端时间接入**（HCM/终端 → 履约 L1）：若打卡需要落到工序成本，以 `source_system='hcm_device'` 写入 `time_entry` 并携带作业锚点；**无作业锚点的打卡只留 HCM**（考勤口径），不进履约域。
5. **证据源标注与日结果冻结回传**（HCM → 履约）：`attendance_daily_result` 增 `evidence_source`（`PUNCH / TIME_ENTRY / MIXED / MANUAL`）与 `review_status`（`OPEN / FROZEN / DISPUTED / CANCELLED`）。语义：`approved` = 日结果冻结（`calc_version` 定版）、`rejected` = 异常申诉驳回、`cancelled` = 申请撤销、`expired` = 超期未处理；事件补 `attendance.daily.frozen` / `attendance.daily.disputed`。无打卡时按 `punch > time_entry > MANUAL` 优先级回退。

HCM **不需要**做：任务 / 工序状态、`time_entry` 记录、成本归集、服务计费、`timesheet` 审批、任何 pay rate 输出。

##### 13.12.3 我方向 HCM 交付的 3 个能力

1. **工时事件推送**（履约 → HCM）：`origin_key`、`resource_id`、`work_date`、`started_at`、`ended_at`、`minutes`、`labor_type`、`billable`、`source_system`、作业引用（`work_order_id` / `work_order_operation_id` / `project_task_id` / `resource_assignment_id`）。事件类型：created / revised / reversed。
2. **资源与身份映射**：`resource`（`resource_kind`、`external_worker_id`、`org_id`）与 `external_worker`/`person` 的映射查询，供 HCM 归集到人。
3. **成本 / 计费明细反馈**（可选）：按 `origin_key` 回传进入的成本 / 计费单据号，便于核对"已计费工时"。

##### 13.12.4 一致性规则

1. **L1 不可变**：修正以"新增 revision / 冲销 + 重记"表达，不原地改历史。
2. **单一写入口**：`origin_key` 唯一，同一事件只能来自一个 `source_system`。
3. **仲裁**：`hcm_time_sync=authoritative` 时计费 / 成本取 HCM 认定值；`off` 时取 L1 原值；差异不自动覆盖，落 C20 / C21。
4. **时长口径**：`minutes` 为权威时长；`started_at` / `ended_at` 仅用于时段归属与重叠判定。
5. **请假与工时互斥**：同一时段不得既有 `resource_availability(source='hr', unavailable)` 又有 `time_entry`（C21 扩展判据）。

##### 13.12.5 验收（编号 53–58）

53. 同一 `origin_key` 回传两次，`revision` 不变则幂等不写。
54. `revision` 递增时保留旧值可查，当前值唯一。
55. `approval_status='rejected'` 的工时在 `authoritative` 模式下不计费，且可追溯到 `approval_ref`。
56. 请假投影重复推送不产生多条 `resource_availability`。
57. `external_worker.status='terminated'` 后，其 `resource` 不再出现在可派工列表。
58. 同一时段"请假 + 工时"并存时 C21 报警。

---

#### 13.13 实施顺序与整体复核

##### 13.13.1 阶段顺序与依赖

| 顺序 | 阶段 | 前置 | 并行 |
|---|---|---|---|
| 1 | P0 事实登记 + P1 数量物化器统一 | — | 否（P1 依赖 P0 的 F1 / F2 裁定） |
| 2 | P2 状态收敛 | P1 | 否 |
| 3 | P3 服务双链路验收 | P1 | 与 P4 并行 |
| 4 | P4 外包与工时（G-13a/b/c） | P1、F8 幂等键 | 与 P3 并行 |
| 5 | P5 G-11 / G-5 | P2、P4 | 是 |
| 6 | P6 巡检与静态扫描 | P0–P5 编号清单 | 是 |
| 7 | P7 HCM 时间协同 | **契约冻结 F-1~F-3** + P4 的 `labor_type` | 与 P5 / P6 并行 |

P7 开工前与 HCM Agent 书面确认的 3 个冻结点：

- **F-1 `origin_key` 格式**：`{source_system}:{业务对象}:{对象id}:{事件序号}`，全局唯一，长度 ≤ 120（与 `tasks.origin_key` 对齐）。
- **F-2 审批状态词表**：`not_submitted / submitted / approved / rejected / cancelled / expired`；`approved` = 日结果冻结、`rejected` = 异常申诉驳回、`cancelled` = 申请撤销、`expired` = 超期未处理；与 `timesheet.status`（劳务结算）不复用。
- **F-3 假别映射**：HCM 假别 → `resource_availability.reason_code` + `availability_type='unavailable'`。

##### 13.13.2 本轮整体复核结论

| # | 检查项 | 结论 / 处置 |
|---|---|---|
| R1 | 阶段与巡检编号一致 | P6 原写"C1–C19"，更正为"C1–C21"（C20 / C21 随 P7 启用） |
| R2 | 加班口径双载体 | `time_entry.ot_minutes`（内部）与 `timesheet_line.ot_hours`（外部劳务）并存；A 模式 `timesheet_line.time_entry_id` 有值时 `ot_hours = ot_minutes / 60`，不互转 |
| R3 | C20 口径表述 | 原文 `Σ hcm_time_entries` 易被读成本地表，改为"HCM 侧工时汇总（外部口径）"，**不建 HCM 表副本** |
| R4 | 审批链冲突 | 三条链互不驱动：考勤审批（HCM）/ 劳务结算审批（`timesheet`）/ 费用审批（`external_worker_invoice`） |
| R5 | 跨域表边界 | 双方不互改对方表；跨域只走接口 + `origin_key` |

#### 13.14 单一事实 × 元数据模型驱动审视

> 前 13.7 / 13.10 的审视以「谁写谁读」为主轴；本节补第二个维度：**这些约束是靠代码纪律维持，还是靠元数据声明 + 加载期校验维持**。判据：能被新增一行 YAML 改变的，不应是新增一个 `if`。

##### 13.14.1 审视判据

| 维度 | 判据 | 不达标的表现 |
|---|---|---|
| SSOT-1 | 每类事实只有一个写入口 | 同一字段既有 API 写入又有旁路 UPDATE |
| SSOT-2 | 派生字段只读，且可由事实重算 | 允许直接写 `qty_fulfilled` / `billed_*` |
| SSOT-3 | 投影可重建，不落第二份汇总表 | 为报表另建 `*_summary` 表并双写 |
| SSOT-4 | 跨域事实单源，另一侧只读引用 | 两侧各存一份组织/成本归属 |
| SSOT-5 | 无第二副本（含"外部口径快照"） | 拉一份 HCM 工时到本地表 |
| MD-1 | 枚举在 YAML 声明 `enum_values` + `enum_type_id` | service 里硬编码字符串集合 |
| MD-2 | 来源/通道差异由注册表驱动 | `if source_object_type == 'transfer_order'` |
| MD-3 | 派生/投影字段带 `semantics.readonly_always` | 只靠前端置灰 |
| MD-4 | 缺失配置 fail-closed，且错误可诊断 | 缺 profile 时静默走默认分支 |
| MD-5 | 状态迁移与完成口径可声明 | 迁移表写死单一来源假设 |

##### 13.14.2 已达标项与证据

| 项 | 现有载体 | 说明 |
|---|---|---|
| 状态机按来源/通道过滤 | `transitions` 增 `applies_to`（§0.11） | 迁移规则是元数据，不是代码分支 |
| 完成口径可配 | `fulfillment_source_profile.completion_basis`（§3.3） | 头状态派生口径参数化 |
| 任务类型不扩词表 | 复用既有 `task_kind` + `task_kind_profile` | 服务执行不新增枚举值，避免词表膨胀 |
| 业务枚举声明式 | `assignment.yaml` 等已用 `enum_values` + `value_help.source.enum_type_id` | 平台惯例：业务枚举走 YAML（`meta/enums/` 仅日志枚举） |
| 派生字段只读 | `fulfillment_order_line.yaml` 已用 `semantics.readonly_always`（`qty_cancelled` / `qty_fulfilled` 等 5 处） | 有先例可直接复用 |
| 派生物料关系可声明 | `aspects.yaml` 的 `derived_from` | 关联分区由元数据推导 |

##### 13.14.3 新增审视（F16–F19）

| # | 问题 | 证据 | 结论 |
|---|---|---|---|
| **F16** | `fulfillment_source_profile` 只有设计、没有表 | `meta/schemas/fulfillment_source_profile.yaml` 不存在（Glob 无结果）；§3.3 只给字段表 | **必须补建 schema + 种子 + 加载期校验**，否则 §0.5「服务内不写 if source_type」没有落地载体，实现时必然退回硬编码 |
| **F17** | 新增枚举未声明 | `execution_channel` / `direction` / `source_object_type` / `source_object_line_type` / `labor_type` / `approval_status` / `execution_mode` 均只在正文出现，无 YAML 声明 | 每个新枚举必须在对应 schema 的 `enum_values` 内声明并挂 `value_help.source.enum_type_id`；`labor_type` 随 P4，`approval_status` 随 P7 |
| **F18** | 派生/投影字段未强制只读声明 | 新字段 `qty_fulfilled`（SUM 派生）、`billed_qty` / `billed_amount`（开票投影）、`open_qty_at_build`（建行快照）、`fulfillment_derived_at`（水位）未在正文要求 `readonly_always` | 一律标 `semantics.readonly_always: true`；`open_qty_at_build` 另需"仅创建时可写"，由服务层在更新路径拒绝 |
| **F19** | 员工组织/成本归属存在双源风险 | 履约侧 `resource.org_id` / `resource.cost_center_id`；HCM 侧 `assignment.org_unit_id`（`assignment.yaml`）。`resource` **无** `assignment_id` / `employment_id`，两套归属互不引用 | 明确定位分工而非同步：**成本归集只读 `resource.cost_center_id`，人事归属/汇报线只读 `assignment`**；不做双向同步、不在 `resource` 上复制 HCM 字段。需要人事口径时按 `resource.person_ref → employment → assignment` 只读解析，解析失败即降级为空，不落副本 |
| **F20** | 物料维度（批次 / 序列号 / HU）在履约计划层未声明 | `fulfillment_order_line.lot_id` 为整数占位且注释称「lot 主数据对象尚未落地」（`meta/schemas/batches.yaml` 已存在）；履约行无序列号承诺载体；`packing_unit_id` 语义是「最近一次装箱」缓存但未在 YAML 注明只读；`wave_line` / `work_order_operation` 无三者维度 | 见 §17：批次引用加 `relation`、序列号走 `document_serial_links` 预占（不新增列）、HU 只作执行引用；三者写入口并入 M6-2 白名单，新增巡检 C22–C24 |

补充说明（F19 为何不能靠"同步字段"解决）：`resource` 是**可调度主体**（人/班组/设备/外协），`assignment` 是**雇佣关系的任职切片**；两者基数不同（一个资源可对应多段任职，一段任职也可能对应多个可调度资源如班组）。把 `assignment_id` 塞进 `resource` 会造成"一个人只能有一段任职"的隐性假设，与 HCM 一手多岗冲突。因此本节只固化读口径，不建外键。

##### 13.14.4 落地要求

| # | 要求 | 落点 |
|---|---|---|
| M1 | 新建 `fulfillment_source_profile` schema：`profile_key` 唯一、`allowed_channels` JSON、`open_qty_action` / `validate_action` / `writeback_action` / `completion_basis` / `enabled` | `meta/schemas/` + 种子数据 |
| M2 | 加载期 fail-closed：建单前按 `(profile_key)` 或 `(source_object_type, execution_channel)` 解析 profile；未命中 → 拒绝建单并返回 `SOURCE_PROFILE_MISSING`（含两个键值），**不得**回落到默认分支 | `fulfillment_routing_service` 前置校验 |
| M3 | `action_ref` 必须可解析：种子里的 action 名在启动自检中逐个试解析，缺失即启动失败（避免运行期才发现） | 启动自检 |
| M4 | 枚举登记：F17 全部枚举写入对应 schema 的 `enum_values` 并挂 `enum_type_id`；前端下拉走 `value_help`，不写死选项 | schema YAML |
| M5 | 派生字段只读声明：F18 字段全部带 `semantics.readonly_always: true`；`open_qty_at_build` 在更新路径显式拒绝 | schema YAML + service |
| M6 | 静态扫描（并入 P6）：① `meta/services/` 内不得出现 `source_object_type ==` / `source_type ==` 字符串比较分支（白名单仅注册表解析函数）；② 派生字段名出现在 `INSERT/UPDATE` 语句即失败；③ YAML `enum_values` 与代码内硬编码集合不一致即失败 | P6 扫描项，不新增 C 编号 |

##### 13.14.5 验收（59–64）

| # | 验收项 | 判定 |
|---|---|---|
| 59 | 4 条主链路 profile 种子齐备：`sales_order.ship` / `transfer_order.receipt` / `sales_return.receipt` / `service_order.acceptance` | 查询即可见 4 行，`enabled=true` |
| 60 | 未命中 profile 时建单被拒，错误码 `SOURCE_PROFILE_MISSING` 且带键值 | 构造未知来源 → 400 + 可诊断信息 |
| 61 | 新增枚举全部在 YAML 声明 | 扫描 0 处硬编码集合 |
| 62 | F18 派生/投影字段不可写 | 直连 API 写入返回 400；`open_qty_at_build` 更新被拒 |
| 63 | 来源差异判定只经注册表 | 静态扫描 0 处 `if source_object_type ==` |
| 64 | F19 无双写：更新 `resource.cost_center_id` 不改 `assignment`，反之亦然 | 双向操作后对侧记录不变 |

##### 13.14.6 对 P 阶段的影响（不改变 §13.13.1 顺序）

| 阶段 | 增量 |
|---|---|
| P0 | 事实登记时同步登记元数据声明（F18 只读、F17 枚举），schema 变更与声明同 PR，避免"先加字段后补声明" |
| P2 | 前置增加 M1–M3（profile 建表 + 种子 + 启动自检）；P2 的状态收敛依赖 `completion_basis`，无 profile 则无法参数化 |
| P4 | 增加 `labor_type` 枚举声明；`execution_mode`（G-13a）同上 |
| P6 | 增加 M6 三条扫描项；C1–C21 清单维持不变 |
| P7 | 增加 `source_system` / `origin_key` / `approval_status` 元数据声明；`origin_key` 建唯一索引（YAML `unique: true`，NULL 不参与唯一性，兼容历史行） |

---

## 14. 同业对照：履约单类似对象（2026-12-10）

> 调研对象：SAP S/4HANA、Microsoft Dynamics 365 SCM、Oracle NetSuite、Infor M3 / CSI、Salesforce Order Management、Shopify、Adobe Commerce、Odoo、Manhattan / Blue Yonder（仅能力层）、金蝶云·星空、用友 BIP。只采信官方文档可核验的内容，不可核验处标注「待核实」。

### 14.1 三种范式

| 范式 | 代表 | 特征 | 代价 |
|---|---|---|---|
| A. 无履约单，订单行直接生成执行单据 | SAP（计划行承诺 + 交货单）、D365（work 行）、Adobe（Shipment）、Odoo（stock.picking）、Infor CSI（Shipment） | 少一层对象；履约进度靠交货/出库单状态回写订单行 | 履约逻辑压进执行单据，跨来源（调拨/退货/服务）难统一 |
| B. 独立履约单对象 | Salesforce `FulfillmentOrder`、Shopify `FulfillmentOrder`、NetSuite `Fulfillment Request`（AOM）、Infor M3 `Delivery`、金蝶「发货通知单」、用友「发货单」 | 销售订单与出库/交付解耦，**1:N** | 多一层对象与状态派生 |
| C. 供应编排层 | Oracle Fusion SCO、D365 load / wave | 计划与供应匹配，管"从哪来" | 属计划层，不解决执行事实 |

**结论**：我方选择范式 B（`fulfillment_order` / `fulfillment_order_line`）是头部产品中的主流做法；A 是 ERP 内更常见的轻量做法，但无法承载调拨/退货/服务采购的统一编排；C 与本期无关。

### 14.2 对照表

| 产品 | 履约类似对象 | 拆分维度 | 状态 / 数量派生 | 执行颗粒度 | 变更与部分履约 |
|---|---|---|---|---|---|
| SAP S/4HANA | **无**：计划行 `VBEP`（承诺）+ 交货单 `LIKP/LIPS` | 计划行按承诺日期/确认量；交货单可多张 | 交货状态 `LFSTA/LFSTK`、整体状态 `GBSTA` 存 `VBUP`，由下游单据回写 | 仓库任务 WT（EWM），WO 为作业包 | 改单需显式「更新交货」；部分交货累计 `LFIMG ≤` 订单量 |
| Dynamics 365 SCM | **无独立履约单**：work 行由波次/库位指令派生 | 装运 / 装载 / 波次 | 头 `SalesStatus` + 单据状态；行数量由过账派生 | `work line`（Open / In process / Closed） | 拆多张装运/波次；work 行可改库位、减量、取消 |
| NetSuite | `Fulfillment Request`（AOM 可选） | 履约地点 / 组；1 RF → N 张 IF | SO 状态系统计算；RF：Pending → In Progress → Picked → Packed → Shipped | `Item Fulfillment` | 一 RF 多 IF；开始履约后不能拒/取消行；删 IF 回退 RF |
| Infor M3 | `Delivery`（配送号） | 多订单可共用一个配送号 | CO 行状态阶梯（05→…→99）；Delivery 01–90 | 拣货单行 / pick mission、Shipment | 部分拣选、部分交付 |
| Salesforce OM | `FulfillmentOrder` | **库位 × 交付方式 × 收货人** | 状态值可定制，**状态类固定**：DRAFT / ACTIVATED / FULFILLING / CLOSED / CANCELLED | `Fulfillment`（发运） | 行数量分次履约；`FulfillmentOrderLineItem` 调整；拒绝触发重路由（细节待核实） |
| Shopify | `FulfillmentOrder` | **按库位**；同库位可有多个 | OPEN / SCHEDULED / ON_HOLD / IN_PROGRESS / CLOSED / CANCELLED / INCOMPLETE；行 `totalQuantity / remainingQuantity` | `Fulfillment` + `FulfillmentEvent` | `fulfillmentOrderMove` 行级部分移库；hold 独立于状态 |
| Adobe Commerce | **无** | Shipment 层选源（SSA） | 订单/发票行 → Shipment | `shipment item` | 多次部分发货，可跨 source |
| Odoo | **无** | picking / backorder | `sale.order` 状态由 picking 聚合 | `stock.move.line` | backorder 承载欠量 |
| 金蝶云·星空 | **发货通知单** | 发货批次，1:N | 累计出库 / 未出库 / 出库上下限；整单关闭、行终止、变更数量 | 销售出库单 | 行终止 + 变更数量 |
| 用友 BIP | **发货单** | 发货批次 | 审核后下推出库 | 销售出库单 | 可跳过发货单直接由订单下推出库 |
| Manhattan / Blue Yonder | 仅能力层公开资料 | 待核实 | 待核实 | wave / pick task | 待核实 |

### 14.3 对我方设计的补强

1. **拆分维度得到印证**：没有一家按日期拆履约单，均按库位（+交付方式/收货人）或发货批次。我方「一条履约行只有一个 `location_id`」正确；`promised_delivery_date` 只是计划字段，**不拆行**（已在 §3.2 约束）。
2. **状态双层值得借鉴（可选）**：Salesforce 用「固定状态类 + 可定制状态值」兼顾灵活性与统一处理。我方保留 YAML `transitions` 自定义状态，另可增加只读 `status_category`（draft / active / fulfilling / closed / cancelled）供跨通道报表聚合；**不新增表**，列为后续增强。
3. **补两个显式原语**：金蝶「行终止/整单关闭」、Shopify `fulfillmentOrderMove`、NetSuite「删除 IF 回退 RF」说明行业普遍有「行终止」与「移库」语义。我方 §8 目前只有 update / cancel_create / none，建议在 Decomposition 协议中补「行终止」与「移库（新库位建行 + 原行终止）」两个动作，**复用取消 + 新建，不新增对象**。
4. **拒绝与重路由**：Salesforce 的拒绝会触发重新路由并排除已拒绝库位（细节待核实）。我方寻源重试应记录 `rejected_location_ids`，避免反复派往同一库位——这是 `fulfillment_routing_service` 的过滤条件，不需要新对象。
5. **差异化优势**：上述产品均未把质检做成履约一等对象，也没有通用任务层。我方 `inspection` + Gen2 `tasks` 是优势，保持；同时遵守 §11.3，质检只回流数量与可用量。
6. **交付事实只引用不复制**：SAP 交货行 `VGBEL/VGPOS` 回指销售行、NetSuite IF 回写 SO 剩余量、Shopify `remainingQuantity`，都印证 §13「履约行数量由交付流水派生、不得手写」。

### 14.4 印证 §13 的行业共识

所有产品中，已履约/已发运数量要么由下游单据回写（SAP `LFIMG`、NetSuite IF），要么由执行行派生（D365 work line、Shopify `remainingQuantity`），**没有任何一家允许在履约单上手工写已履约量**。这印证 §13「事实优先、物化只读」是行业共识，而不是我方特例。

### 14.5 来源

- Salesforce `FulfillmentOrder`（粒度 = 库位 × 交付方式 × 收货人；状态值可定制、状态类固定）：https://developer.salesforce.com/docs/atlas.en-us.228.0.order_management_developer_guide.meta/order_management_developer_guide/sforce_api_objects_fulfillmentorder.htm
- Salesforce OMS 对象总览：https://developer.salesforce.com/docs/atlas.en-us.228.0.order_management_developer_guide.meta/order_management_developer_guide/order_management_objects_overview.htm
- Shopify `FulfillmentOrder`（按库位自动生成、同库位可多个）：https://shopify.dev/docs/api/admin-graphql/latest/objects/FulfillmentOrder
- Shopify `FulfillmentOrderStatus`：https://shopify.dev/docs/api/admin-graphql/latest/enums/FulfillmentOrderStatus
- Shopify `fulfillmentOrderMove`：https://shopify.dev/docs/api/admin-graphql/latest/mutations/fulfillmentOrderMove
- NetSuite「Fulfilling Orders from Fulfillment Requests」（1 RF → N IF、Picked/Packed/Shipped、删 IF 回退）：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_4658965535.html
- NetSuite 销售订单状态：https://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1220604.html
- D365 Release to warehouse：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/release-to-warehouse-process
- D365 work line 明细：https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/work-line-details
- Infor M3 Dispatch Handling：https://docs.infor.com/m3udi/16.x/en-us/m3beud/scexechs/nvv1567528610705.html
- 金蝶云·星空 发货通知单：https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%8F%91%E8%B4%A7%E9%80%9A%E7%9F%A5%E5%8D%95
- 用友发货单：https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/deliveryOrderList?nodeId=aa2d1cf8-9b4a-40c0-9903-82acb6a9a3e7&productline=u8c3.0
- Odoo 三步发货：https://www.odoo.com/documentation/17.0/applications/inventory_and_mrp/inventory/shipping_receiving/daily_operations/delivery_three_steps.html
- Adobe Commerce 订单工作流：https://experienceleague.adobe.com/en/docs/commerce-admin/stores-sales/order-management/orders/orders

> SAP 部分按经典 LE / S/4HANA Sales 口径描述（`VBAK/VBAP/VBEP`、`LIKP/LIPS`、`VBUP`、`LFSTA/LFSTK`）；help.sap.com 正文页抓取为空，**深链字段名待核实**。Manhattan / Blue Yonder 仅能力层公开资料，对象层级待核实。

---

## 15. 服务履约编排（Service Fulfillment Orchestration）

> 本节回答一个问题：**服务（售后/现场服务、服务采购、安装服务）怎么编排？** 结论：**不新建服务履约单**。行业里"履约单类似对象"就是 **工单（Work Order）**；我方按「履约行（计划）→ 服务计划行（多次上门）→ 工单（执行头）→ 任务（执行体）→ 验收事实」五段复用既有对象，且 **验收才解锁开票**。

### 15.1 行业结论（9 组产品对照）

| 产品 | 履约单类似对象 | 执行 / 活动对象 | 验收事实载体 | 开票解锁条件 | 多次上门承载 |
|---|---|---|---|---|---|
| Oracle Fusion Service | `Work Order`（服务请求 → 活动 → 工单） | 工单活动、资源派工 | 工单完成 + 客户签收 / 完工报告 | 工单计费 / 服务合同计费 | 工单下多活动、多派工 |
| SAP S/4HANA | Service Order（`AUFM`/`AFIH` 作业） | 服务确认（Service Confirmation）、作业工序 | 服务确认 / 服务采购 SES | SD 开票单引用服务确认；采购按 SES | 多确认 / 多作业 |
| Salesforce FSL + OM | `WorkOrder`（+ `WorkOrderLineItem`） | `ServiceAppointment`（预约） | `ServiceReport` + `DigitalSignature` | 合同计费 / 工单行计费 | 一工单多预约 |
| ServiceNow FSM | Work Order | Work Task / 现场访问 | 完工 + 客户签字 | 回写 ERP 计费 | 多 work task / 多访问 |
| D365 Field Service | Work Order（+ Service / Service Task） | `Bookable Resource Booking` | 完工关闭 + 客户签字 | Agreement 计费 | 多 booking |
| IFS | Work Order | Work Task、Work Order Processing | 完工报告 / 关闭 | 服务合同（预付/后付） | 多 work task / 多工单 |
| Ariba / Coupa | 服务采购单 + SOW | 服务条目表 SES / 里程碑 | **SES / 里程碑验收** | 发票匹配 SES | 多期里程碑 |
| 金蝶云·星空 | 服务工单 / 维修工单 | 服务记录、派工 | 完工确认 | 服务合同 / 收费单 | 多派工记录 |
| 用友 BIP | 服务工单 | 服务执行记录 | 完工验收单 | 服务合同 | 多执行记录 |

四条结论：

1. **"履约单类似对象" = 工单**：没有一家为服务单独造"服务履约单"，工单本身就是执行层的商业单据。
2. **普遍三层**：商业单（订单 / 合同 / 服务请求）→ 执行单（工单 / 预约 / 服务确认）→ **验收事实**（SES / 服务报告 / 签字 / 收货单）。
3. **"上门完成"≠"验收"**：SES 3-way、Service Report 签字、工单关闭后计费都说明验收是开票前置，完成只是执行终态。
4. **多次上门是执行层多条活动/预约**，不拆成多张商业单——与 §3.2 "履约行不按日期拆"一致。

### 15.2 我方对象映射（复用既有，不新建）

| 层 | 对象 | 服务场景用法 | 现状 |
|---|---|---|---|
| L1 商业计划 | `fulfillment_order_line` | 一条服务履约行 = 一次服务承诺（数量/金额/结算模式） | 已有 |
| L2 上门计划 | `sales_order_schedules`（`schedule_kind='service'`） | **每次上门一行**，`service_visit_no` 行内唯一；`promised_date` = 预约日 | 已有 |
| L2 采购服务计划 | `purchase_order_schedules`（`schedule_kind='service'`） | 服务采购按访问/里程碑排期 | 已有 |
| L3 执行头 | `work_orders`（`schedule_id`，`order_type=service/repair/install/maintenance`） | **每张服务计划行 1 张工单**；service 必填且目标为 `sales_order_schedule` | 已有 |
| L3 执行体 | `work_order_operations` + Gen2 `tasks`（`task_kind='service_visit'`） | 工序 + 上门任务，执行人/时间/证据 | 已有 |
| L4 事实 | `service_events`（append-only） | `start` / `resolve` / `close` / `cancel` / `sla_trace` / `accept`；**无数量列**，数量与证据放 `payload` | 已有 |
| L4 备件 | `work_order_components` → 领料 / 调拨 / 采购 | 备件需求**不并入**服务履约数量，走独立库存账 | 已有 |
| L5 验收 | 采购：`receipts` / `receipt_lines`；现场：service 计划行 + 签字证据 | 采购复用"方案 C"收货单双语义；现场验收量**当前无落点** | **缺口 G-1** |
| L6 开票 | `billing` 计划行（`milestone_code` / `billing_percent` / `billing_fixed_amount`）；采购 `vendor_invoice_match` | 计划行 `status='completed'` 触发 `create_service_invoice` | 已有 |

**三处必须按代码事实修正的旧口径**：

1. `work_orders` **没有 `service_status` 字段**（仅头部注释 R-ST-7 提到重算）。服务状态真源 = `service_events`（事实）+ 服务计划行 `status`（物化）。§11.4 与 §13.1 已按此修正。
2. 服务上门是 **履约行 1:N 服务计划行（`service_visit_no`）**，每个计划行 1 张工单；**不是 WO:line 1:1**。
3. `work_orders.schedule_id` 的 `display.target_type` 固定为 `sales_order_schedule`；**采购服务计划行目前无工单挂载点**（缺口 G-2）。

### 15.3 四种结算 / 验收模式

| 模式 | `service_settlement_mode` | 数量口径 | 验收事实 | 开票解锁 | 我方配置点 |
|---|---|---|---|---|---|
| 按次 | `per_visit` | 每次 `promised_qty=1`，`uom=次` | 计划行 `completed` + 签字 | 行验收达标 | 计划行默认 |
| 按工时 | `time_material` | `uom=hour`，工时由 `service_events.payload` / `task_worklogs` 提供 | 工时确认 + 客户签字 | 验收工时汇总 | 行 uom + 工时确认 |
| 按里程碑 | `milestone` | 数量恒为 1，金额按 `billing` 计划行 | 里程碑验收（`milestone_code`） | 对应 billing 期次 `completed` | `sales_order_schedules.milestone_code` |
| 按金额 | `amount` | 采购服务，数量=收货验收量 | `receipt_lines` accepted | 发票匹配（2-way / 3-way） | `purchase_order_lines.service_acceptance_required` |

- 新增元数据键 `fulfillment_source_profile.service_settlement_mode`（枚举四值），**不新增表**；缺省按来源推断（销售服务 → `per_visit`，采购服务 → `amount`）。
- 模式只影响**验收与开票判定**，不改变履约行状态机的主干。

### 15.4 编排任务链（端到端）

1. **建履约行**：来源（销售订单行 / 调拨 / 采购订单行 / 退货单）→ `fulfillment_order_line`，写 `qty_requested`、`service_settlement_mode`。
2. **排上门**：按预约拆 `sales_order_schedules(schedule_kind='service')`，`service_visit_no` 行内递增。
3. **建工单**：`work_order_service` 按计划行建 `work_orders`（`schedule_id`），service 必填（R-ST-0）。
4. **派任务**：`work_order_operations` 拆工序 → `tasks(task_kind='service_visit', doc_ref_type='work_order_operation')`；无工单的纯验收通道可挂 `doc_ref_type='fulfillment_order_line'` + `task_kind='acceptance'`。
5. **执行**：`start` → `resolve` → `close`，每次追加 `service_events`；SLA 里程碑**只由 service_events 推进**（R-ST-5），进入 Waiting 则暂停（R-ST-4）。
6. **验收**：签字 / 完工确认 → 追加 `service_events(accept)`（payload 带 `qty` 与 `evidence_ref`）→ 计划行 `status='completed'`（R-ST-7）。
7. **物化**：`accepted_qty` 由物化器 SUM 到履约行 `qty_fulfilled`（`completion_basis='accepted_qty'`），§13 单写入口不变。
8. **开票**：现场服务按 billing 计划行（`create_service_invoice`）；采购服务走 `vendor_invoice_match`（发票 ↔ 收货验收量）。
9. **头状态**：`RollupSpec` 派生，不手写。

`task_kind` **仍不新增**：复用 `service_visit` / `acceptance`（§3.4 口径）。

### 15.5 验收事实契约（核心缺口 G-1）

现场服务缺一个"验收量"落点，方案是**在服务计划行加验收字段**（不新建单据）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `accepted_qty` | number(4) | 累计已验收量；仅 `schedule_kind='service'`；默认 0 |
| `accepted_at` | datetime | 最近一次验收时间 |
| `accepted_by` | integer | 验收人（客户联系人 / 我方验收人） |
| `acceptance_evidence_ref` | string | 签字/照片/报告引用（附件 token 或 `service_events.id`） |

- **幂等键**：`{work_order_id}:{schedule_id}:{accept_seq}`；`accept_seq` 行内递增，重放不产生第二条 accept 事实。
- **部分验收**：`0 ≤ accepted_qty ≤ promised_qty − cancelled_qty`，允许多次累计；`accept` 事件携带 `qty` 增量，物化器重算累计值。
- **终验**：计划行置 `completed` 当且仅当 `accepted_qty ≥ promised_qty`（或显式终验标记）。
- **无法完成**：追加 `service_events(close, outcome='unable')`，计划行置 `cancelled`，工单同步（R-ST-8 的 `ST_SCHEDULE_DESYNC` 守卫）；**不写** `accepted_qty`。
- **采购服务**：沿用方案 C，`receipt_lines` 的验收量即事实；`service_acceptance_required=0` 时走 2-way（发票 ↔ 订单），否则 3-way（发票 ↔ 订单 ↔ 验收）。

### 15.6 状态与守恒

- **履约行状态映射**（`transitions.applies_to` 增加 `onsite` / `remote` / `acceptance`）：

| 计划行状态 | 行状态 | 触发 |
|---|---|---|
| 已排程（`planned` / `confirmed`） | `released` | 服务计划行创建 |
| 部分验收 | `partially_fulfilled` | `0 < accepted_qty < 应验收量` |
| 全部验收 | `fulfilled` | `accepted_qty` 达标且终验 |

- **守恒式**（期望恒成立）：
  1. 服务：`0 ≤ Σ accepted_qty（该履约行下全部 service 计划行） ≤ qty_requested − qty_cancelled`。
  2. 采购：`Σ receipt accepted ≤ PO line qty` 且 `Σ invoiced ≤ Σ accepted`。
  3. 备件：独立库存账，`work_order_components` 的数量**不进入**上式。
- **头 RollupSpec**：全部行 `fulfilled` → `completed`；任一 `partially_fulfilled` → `in_progress`；`cancelled` 行不计入分母。
- **`Resolved` 工单不解锁开票**：SLA 解决 ≠ 验收；只有 `accept` 事实达标或采购收货验收才解锁。

### 15.7 变更处理（对齐 §8）

| 场景 | 处置 | 落点 |
|---|---|---|
| 改期 | 计划行 `promised_date` 改，工单 `schedule_id` 不变 | 计划行 |
| 取消上门 | 计划行 `cancelled` + 工单 `Cancelled`（R-ST-8 强制同步） | 计划行 + 工单 |
| 重派 | 新工单挂同一计划行，旧工单 `Cancelled`；`service_visit_no` 不变 | 工单 |
| 无法完成 | `service_events(close, outcome='unable')`，计划行 `cancelled`；需继续则新增计划行 | 事件 + 计划行 |
| 追加服务 | 新增服务计划行（`service_visit_no + 1`），**不改原行数量** | 计划行 |
| 追加备件 | `work_order_components` 新增需求 → 领料 / 调拨 / 采购 | 备件链 |
| 部分验收 | 累计 `accepted_qty`，行 `partially_fulfilled` | 计划行 |
| 客户拒收 | `service_events(accept, outcome='rejected')` 或 `close(outcome='rejected')`，不写 `accepted_qty`，转改约/重派 | 事件 + 变更处理 |

### 15.8 与 §13 单一事实对齐

- **验收事实唯一入口**：现场 = `service_events(accept)`；采购 = `receipt_lines`。`accepted_qty` 只是**物化只读**，业务代码禁止 `+=`。
- 工单状态、任务终态、SLA 里程碑**都不得直接写** `accepted_qty`；`Resolved` 不构成验收。
- 新增对账巡检（期望恒为 0）：

| # | 巡检 | 判据 |
|---|---|---|
| C9 | 服务验收量超计划 | `Σ service 计划行 accepted_qty > qty_requested − qty_cancelled` |
| C10 | 计划行验收量与事件流不符 | `plan.accepted_qty ≠ Σ service_events(accept).payload.qty` |
| C11 | 已完成计划行验收不足 | `plan.status='completed' AND accepted_qty < promised_qty` |
| C12 | 采购超验收开票 | `Σ invoiced > Σ receipt accepted`（服务采购行） |

- `qty_fulfilled` 仍只有物化器一个写方（§13 R3），服务只是多了一条"事实来源 = `service_events`"。

### 15.9 缺口与后续

| # | 缺口 | 影响 | 建议 |
|---|---|---|---|
| G-1 | 服务计划行无验收字段 | 部分验收无落点 | §15.5 四字段（v486 加列，可空） |
| G-2 | 采购服务无工单挂载点 | 采购服务不能走工单 | 放开 `schedule_id` target 或经 `service_request` 转工单（待定） |
| G-3 | 无资源 / 容量排程 | 无法按技师日历排期 | 后续引入 `resource` / `availability`，工单只存 `assigned_to` |
| G-4 | 签字证据无实体 | 验收无凭证 | 复用 `attachment` 挂工单/计划行，声明 target 白名单 |
| G-5 | 合同 / 权益（entitlement）未接 | 无免费/保修判定 | 服务请求侧扩展，不并入履约行 |
| G-6 | SLA 只读 | 不参与履约判定 | 保持只读，§15.6 已明确不写数量 |
| G-7 | `service_settlement_mode` 未注册 | 无枚举字典 | 迁移注册枚举，禁止硬编码字符串 |

### 15.10 补充验收（叠加 §10.1 / §11.6 / §13.5，编号 19–26）

19. 服务履约**不新建单据族**，复用 `fulfillment_order_line` / `sales_order_schedules` / `work_orders` / `tasks` / `service_events`。
20. 一次服务履约 = 1 条履约行 : N 条服务计划行（`service_visit_no` 行内唯一）：每计划行 1 张工单。
21. `accept` 事实幂等：同一 `{work_order_id}:{schedule_id}:{accept_seq}` 重放不产生第二条记录。
22. `accepted_qty` 只由物化器重算，手写被静态扫描与单测拒绝。
23. `Resolved` 工单不解锁开票；只有 `accept` 累计达标或采购收货验收达标才解锁。
24. 部分验收累计满足守恒式；`accepted_qty > promised_qty − cancelled_qty` 被拒绝。
25. "无法完成"必须 `service_events(close, outcome='unable')` + 计划行 `cancelled`，且工单同步（R-ST-8）。
26. 备件数量不并入服务履约行数量；备件守恒走独立库存账。

### 15.11 来源

- Oracle Fusion Service — Work Orders 概览：https://docs.oracle.com/en/cloud/saas/fusion-service/fauec/overview-of-work-orders.html
- Oracle Fusion Service — Service Request Activities：https://docs.oracle.com/en/cloud/saas/fusion-service/fauec/overview-of-service-request-activities.html
- Oracle Fusion Service Logistics — Parts Ordering：https://docs.oracle.com/en/cloud/saas/fusion-service/25b/fasul/overview-of-parts-ordering.html
- SAP Service Order / Service Confirmation：https://help.sap.com/docs/SAP_S4HANA_ON-PREMISE（字段深链**待核实**）
- SAP Fiori App F2027（Lean Services 相关）：https://fioriappslibrary.hana.ondemand.com/sap/fix/externalViewer/#/detail/Apps(%27F2027%27)/S28OP
- Salesforce `WorkOrder`：https://developer.salesforce.com/docs/atlas.en-us.api.meta/api/sforce_api_objects_workorder.htm
- Salesforce `ServiceAppointment`：https://developer.salesforce.com/docs/atlas.en-us.api.meta/api/sforce_api_objects_serviceappointment.htm
- Salesforce `ServiceReport` / `DigitalSignature`：https://developer.salesforce.com/docs/atlas.en-us.field_service_dev.meta/field_service_dev/fsl_dev_objects.htm
- ServiceNow FSM — Work Order states：https://www.servicenow.com/docs/r/field-service-management/work-order-management/work-order-states.html
- D365 Field Service — Work order status and booking status：https://learn.microsoft.com/en-us/dynamics365/field-service/work-order-status-booking-status
- D365 Field Service — Create a work order：https://learn.microsoft.com/en-us/dynamics365/field-service/create-work-order
- IFS Work Task Management：https://docs.ifs.com/ifsclouddocs/24r1/WorkTaskManagement/AboutWorkTaskManagement.htm
- IFS Work Order Processing：https://docs.ifs.com/ifsclouddocs/24r1/WorkProcessing/AboutWorkOrder.htm
- Ariba 服务采购 / SES：https://support.ariba.com/item/view/208475
- Coupa Services Procurement：https://www.coupa.com/products/procure-to-pay/services-procurement/
- 金蝶 K/3 Cloud 维修工单：https://open.kingdee.com/K3Cloud/help/CRM_RepairOrder.html
- 用友 BIP 服务工单（**深链待核实**）：https://c2.yonyoucloud.com/iuap-hc-client/ucf-wh/client/index.html#/detail/SDS10

> SAP / 用友部分深链与字段名**待核实**；本节结论只依赖"三层结构 + 验收解锁开票"这一可核验的共同特征，不依赖具体字段名。

---

## 16. 服务履约执行：销售侧 vs 采购侧（头部产品对照）

> §15 回答"服务用哪五层对象、为什么不建履约单"；本节只回答**执行到结算的链路差异**：同一套 `fulfillment_order_line` 之下，销售侧与采购侧为什么必须用**两套验收载体**，头部产品各自怎么落，以及我方要补的字段。

### 16.1 双链路差异总表

| 维度 | 销售侧（服务销售 / 售后） | 采购侧（服务采购 / 外包） |
|---|---|---|
| 方向 | outbound（我方交付） | inbound（供应商交付） |
| 商业单 | 销售订单行 / 服务合同 | 采购订单服务行 / SOW / 服务合同 |
| 执行单 | 工单 Work Order + 预约 | 服务确认 SES / Work Confirmation / 完工报告 |
| 验收事实 | 客户签字（Service Report）+ 验收事件 | SES 审批 / 收货验收 / 里程碑签收 |
| 结算触发 | 验收 → 开票计划期次 → 应收发票 | 验收 → 2-way/3-way 发票匹配 → 应付 |
| 发票方向 | 我方开给客户（AR） | 供应商开给我方（AP） |
| 部分验收 | 按次 / 按工时累计 | 按 SES 行 / 收货行累计 |
| 多次上门 | 计划行 1:N（`service_visit_no`） | 多张 SES / 多期里程碑 |
| 变更 | 改期 / 重派 / 追加服务行 | 采购变更单 / 新里程碑 / 额度调整 |
| 备件 | 消耗件出库，不并入服务量 | 供应商自带料不入账；甲供料走独立领料 |
| 返工 | 免费重做或新开收费工单 | 返工不验收、拒收或扣款 |

三条结论：

1. **验收载体不可合并**：销售侧验收的是"客户认可的交付"，采购侧验收的是"供应商申报的完成量"。前者是收入确认依据，后者是付款依据，混用会同时破坏 AR 与 AP 的审计链。
2. **只有销售侧需要内部工单**：采购侧执行主体是供应商，头部产品用 SES / Work Confirmation 承载，**不为采购服务派内部工单**。因此 §15.9 的 G-2 结论调整为"不扩 `work_orders.schedule_id` 的 target"，而不是补挂载点。
3. **采购侧多一个"额度"维度**：SAP 的 unplanned services 用价值上限（value limit）、Ariba/Coupa 用 SOW 预算/不超支上限，允许"先给额度、按实际确认消耗"；销售侧没有对应概念，只有数量与开票计划。

### 16.2 采购侧执行链

| 步骤 | 头部通用做法 | 代表产品 | 我方对象 | 现状 |
|---|---|---|---|---|
| 1 需求入单 | 采购订单服务行（非库存物料） | SAP 服务行（item category D）、D365 采购类别、Oracle 服务行 | `purchase_order_lines`（`service_acceptance_required`） | 已有 |
| 2 排期 | 按期间 / 里程碑排服务行 | Oracle 进度付款计划、Ariba SOW 里程碑 | `purchase_order_schedules(schedule_kind='service')` | 已有 |
| 3 执行确认 | 供应商提交完成量（SES / Work Confirmation / 完工报告） | SAP `ML81N`、Oracle Work Confirmation、Coupa Milestone | **由 `receipts` 草稿承接，不新建 SES 单据族** | 见下 |
| 4 验收 | 买方审批 SES；审批通过产生收货/GR | SAP SES 接受→GR/IR；Oracle 审批→自动 receipt | `receipts` / `receipt_lines`（方案 C 双语义） | 已有 |
| 5 发票 | 引用 SES / 收货做发票校验 | SAP `MIRO`；Oracle 3-way；D365 3-way 匹配策略 | `vendor_invoice_match`（2-way / 3-way） | 已有 |
| 6 付款 | AP 付款 | — | AP | 已有 |

头部差异要点：

- **SAP**：服务采购分 **planned services**（按服务行数量确认）与 **unplanned services**（先设价值上限，SES 逐条消耗额度）。SES 审批才产生 GR/IR，发票校验（`MIRO`）必须引用 SES。
- **Oracle**：Work Confirmation 支持在线/通知/PDF 三种提交方式；审批通过**自动在 PO 上创建收货**，从而支撑 3-way；启用 Pay on Receipt 时收货直接触发自开票。支持进度付款计划（progress payment schedule）按里程碑确认。
- **Ariba / Fieldglass / Coupa**：SOW + 里程碑，供应商登记发票 → 买方验收完工报告 → 放款；范围/金额变更走正式变更单，不允许直接改已验收里程碑。
- **D365**：服务采购行走采购类别，收货数量进入 3-way 匹配；无独立 SES 对象，验收即收货。
- **IFS**：分包/服务采购挂工单，按工单或服务行开票。

我方结论：**SES 不做实体**。供应商申报 = `receipts` 草稿（`source_doc_type='purchase_order'`），我方审批 = 收货过账，SES 审批与验收合并为一次动作；这样 3-way 的"验收"仍只有 `receipt_lines` 一个真源（§15.5 / §16.6）。

### 16.3 销售侧执行链

| 步骤 | 头部通用做法 | 代表产品 | 我方对象 | 现状 |
|---|---|---|---|---|
| 1 商业单 | 订单行 / 服务合同行 | SAP Service Order、D365 Agreement、IFS Service Contract | `sales_order_line` + `fulfillment_order_line` | 已有 |
| 2 排期 | 按次 / 按周期排上门 | D365 Agreement 自动生成工单、IFS 发票计划 | `sales_order_schedules(schedule_kind='service')` | 已有 |
| 3 派工 | 工单 + 预约 + 资源 | Salesforce `ServiceAppointment`、D365 Booking | `work_orders` + `work_order_operations` + `tasks(service_visit)` | 已有 |
| 4 执行 | 工时 / 物料 / 费用回填（debrief） | Oracle Debrief、SAP Service Confirmation | `service_events` + `task_worklogs` + `work_order_components` | 已有 |
| 5 验收 | 客户签字 / 完工报告 | Salesforce `ServiceReport` + `DigitalSignature`、D365 Posted | `service_events(accept)` + 计划行 `accepted_qty` | **G-1** |
| 6 可开票量 | 执行量快照为可开票量 | D365 `Quantity to Bill` / `Duration to Bill` | 计划行 `accepted_qty` | 部分具备 |
| 7 开票 | 按次 / 工时 / 里程碑 / 合同期次 | SAP Billing Document Request、Oracle Post Charges→销售订单 | `sales_order_billing_plan` → `customer_invoice` | 已有 |
| 8 收入 | AR | — | AR | 已有 |

头部差异要点：

- **SAP**：Service Order → Service Confirmation → **Release for Billing** → Billing Document Request → Billing Document；取消确认会级联取消后续单据，已开票不可回退。
- **Oracle**：Debrief 后 **Post Charges** 生成销售订单用于开票，同时生成 SCM 维护工单用于成本/库存；服务合同折扣在定价时套用。
- **Salesforce**：`WorkOrderLineItem` 自带价目表条目、数量、单价；FSL + Billing Connector 由工单行、消耗品、费用生成 Sales Order 与 Invoice。
- **D365**：预约完成 → 工单 `Completed` → 后台审核 `Posted` → 按 `Quantity to Bill` / `Duration to Bill` 生成发票；服务行按工时 × 费率计费；Agreement 的周期发票与工单完工发票**并存但分账**。
- **IFS**：服务合同按发票计划（periodic price）预付/后付，工单继承合同服务行。
- **ServiceNow**：OMS 建工单，计费回写 ERP，自身不做总账。
- **金蝶 / 用友**：服务销售走"服务工单 + 应收单"，服务采购走"采购订单 + 收货/验收"，与 SAP 同构（深链**待核实**）。

关键差异：销售侧存在**两个量**——执行量（次数/工时/完工量）与开票量（billing 期次/`Quantity to Bill`）。头部产品在执行单上做"可开票量快照"，再由 billing 消费；我方目前只有 `accepted_qty`，billing 计划行只有金额口径，二者之间**没有数量桥**（G-9）。

### 16.4 部分验收与多次上门

| 场景 | 销售侧 | 采购侧 | 我方规则 |
|---|---|---|---|
| 一次上门只完成部分 | 计划行 `accepted_qty` 部分累计 | 一张 SES / 收货行部分数量 | 允许累计，`0 ≤ accepted_qty ≤ promised_qty − cancelled_qty` |
| 多次上门 | 新增计划行（`service_visit_no + 1`） | 多张 SES / 多期收货 | 履约行数量不变，只增计划行/收货行 |
| 客户拒收 | `accept(outcome='rejected')`，不写验收量 | `qty_rejected` + 拒收原因/处置 | 拒收量不计入 `accepted_qty`；采购 `accepted = qty_received − qty_rejected` |
| 最终验收 | 计划行 `completed` 当 `accepted_qty ≥ promised_qty` | PO 行收满 / 额度用尽 | 两端都以"累计验收 ≥ 应验收"为准，不看工单是否 `Resolved` |
| 开票 | billing 期次消费验收量 | 发票匹配消费累计收货 | 未验收不开票；超验收开票被 C12 拦截 |
| 备件 | 消耗件出库，不进服务量 | 甲供料独立领料，不进验收量 | 守恒式只约束服务量，备件走独立库存账 |

守恒（两端一致）：

- 销售：`Σ accepted_qty（该履约行下全部 service 计划行） ≤ qty_requested − qty_cancelled`。
- 采购：`Σ receipt accepted ≤ PO line qty`；启用额度时 `Σ accepted_amount ≤ service_value_limit`。

### 16.5 变更与返工

| 场景 | 销售侧处置 | 采购侧处置 | 我方落点 |
|---|---|---|---|
| 改期 | 改 `promised_date`，工单不变 | 改 PO 排期 / 里程碑日期 | 计划行；已验收行禁止改期 |
| 取消上门 | 计划行 `cancelled` + 工单同步取消 | 关闭未验收 SES / 取消排期 | 计划行 + 工单（R-ST-8） |
| 重派 | 新工单挂同一计划行，旧工单取消 | 供应商重派不在我方建模 | 工单；`service_visit_no` 不变 |
| 追加范围 | 新增计划行，不改原行数量 | 采购变更单 / 新里程碑 | 计划行 / PO 变更；已验收部分不动 |
| 返工 | 免费重做或新开收费工单 | 返工不验收、拒收或扣款 | 返工不重复写验收量；新事实追加 |
| 超量 / 超额 | 追加服务行或新订单 | 阻断并走变更单 | 销售按 C9；采购按 C14 |
| 已验收后变更 | 只追加新计划行 | 只追加新 SES/收货 | **禁止回写已验收事实**（append-only） |

### 16.6 对我方的补强（复用既有对象，不新建单据族）

| # | 变更 | 类型 | 说明 |
|---|---|---|---|
| 1 | 采购服务**不派工单** | 决策（修正 G-2） | 不扩 `work_orders.schedule_id` 的 `target_type`；采购执行事实 = `receipts/receipt_lines` |
| 2 | `purchase_order_lines.service_value_limit` | 新字段（可空） | 支撑 unplanned services 额度；`Σ accepted_amount` 超限阻断（G-8） |
| 3 | `fulfillment_source_profile.acceptance_source` | 新元数据键 | 枚举 `customer_signoff` / `receipt` / `milestone` / `none`，声明验收真源，避免代码分支 |
| 4 | `sales_order_billing_plan.acceptance_gate` | 新字段（默认 `none`） | 枚举 `none` / `plan_line_completed` / `accepted_qty`；控制"未验收不得开票"，默认不改变现有行为 |
| 5 | `sales_order_billing_plan.billing_qty` / `billed_qty` | 新字段（可空 / 只读） | 打通"验收量 → 开票量"，对齐 D365 `Quantity to Bill`；`billed_qty` 只由开票物化（G-9） |
| 6 | `service_settlement_mode` 枚举注册 | 迁移 | 沿用 §15.3 / G-7，禁止硬编码字符串 |
| 7 | 备件 / 甲供料 | 无变更 | 销售 `work_order_components` 出库；采购甲供走领料/调拨，均不进服务验收量 |

新增对账（叠加 §15.8 的 C9–C12，期望恒为 0）：

| # | 巡检 | 判据 |
|---|---|---|
| C13 | 验收超计划 | `Σ service 计划行 accepted_qty > qty_requested − qty_cancelled`（销售侧汇总口径） |
| C14 | 采购超额度验收 | `Σ receipt accepted_amount > service_value_limit`（启用额度时） |
| C15 | 已验收后被改写 | `accepted_qty > 0` 的计划行 `promised_qty` 被直接下调，或已验收收货行被改数量 |
| C16 | 未验收即开票 | billing 计划行 `acceptance_gate != none` 且 `billed_qty > Σ accepted_qty` |

### 16.7 补充验收（叠加 §10.1 / §11.6 / §13.5 / §15.10，编号 27–32）

27. 采购服务**不生成工单**；验收事实唯一入口 = `receipt_lines`（`schedule_kind='service'`），`qty_received − qty_rejected` 即验收量。
28. 采购 2-way / 3-way 只由 `purchase_order_lines.service_acceptance_required` 决定，禁止按会话/供应商临时切换。
29. 销售侧开票必须引用验收：`acceptance_gate != none` 时，`billed_qty` 不得超过累计 `accepted_qty`（C16）。
30. 部分验收累计不超应验收量；拒收量不计入验收，且拒收必须有原因与处置（沿用 R-RC-4）。
31. 已验收事实 append-only：改期/重派/追加只能新增计划行或新增收货行，禁止回写已验收数量（C15）。
32. 启用服务额度时，累计验收金额不得超过 `service_value_limit`；超限必须走采购变更单（C14）。

### 16.8 来源

- Oracle — Work Confirmation（进度付款计划场景）：https://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/how-you-create-work-confirmations-for-purchase-orders-with-progress-payments-schedule.html
- Oracle — Procurement 22B What's New（Work Confirmation 审批后自动收货 / Pay on Receipt）：https://www.oracle.com/webfolder/technetwork/tutorials/tutorial/cloud/r13/wn/proc/releases/22B/22B-procurement-wn.htm
- Oracle — Edit and Post Charges（Debrief → 费用过账 → 销售发票）：http://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/edit-and-post-charges.html
- Oracle — Overview of Managing Work Orders, Charges, and Billing（Post Charges 生成销售订单 + SCM 工单）：https://docs.oracle.com/en/cloud/saas/service-logistics/23b/fasul/overview-of-managing-work-orders-charges-and-billing.html
- SAP — Service Entry Sheet 流程（ML81N → 接受 → GR/IR；MIRO 引用 SES）：https://allabouts4hana.com/services/
- SAPinsider — Unplanned Service Procurement 价值上限策略：https://sapinsider.org/achieve-budgetary-control-of-unplanned-service-procurement-and-projects-using-value-limit-strategies/
- SAP — Service Order Management and Monitoring（确认 → 开票请求 → 开票单）：https://bestpractices.scheer-nederland.com/bp-s4hc/s-4hana-cloud-service-scope-items/service-order-management-and-monitoring-3d2-s4hc-2111/
- SAP Fieldglass — SOW 里程碑对象与流程：https://sap.gugulii.com/docs/sap-fieldglass/fg-b01/
- SAP Ariba — SOW 供应商接受：https://support.ariba.com/item/view/KB0231603
- SAP Ariba — 交付/开票使用指南（供应商登记发票 + 买方验收）：https://www.nttdata.com/global/ja/-/media/nttdataglobal-ja/files/about-us/proc/purchasing/en/ariba_use_03.pdf
- Coupa — Services Procurement（Simple / Outsourced / SOW / Staff Aug）：https://www.coupa.com/products/procure-to-pay/services-procurement/
- Coupa — 里程碑付款与自动发票匹配：https://www.coupa.com/blog/coupa-services-procurement-guide/
- D365 Field Service — Post a work order and generate an invoice：https://learn.microsoft.com/en-us/dynamics365/field-service/post-work-order-invoice
- D365 Field Service — Work order lifecycle（Completed → Posted）：https://learn.microsoft.com/en-us/dynamics365/field-service/work-order-status-booking-status
- D365 Field Service — Agreements overview（周期发票与工单发票）：https://learn.microsoft.com/en-us/dynamics365/field-service/agreements-overview
- D365 Finance — AP invoice matching（2-way / 3-way / 费用匹配）：https://learn.microsoft.com/en-us/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching
- IFS — Service Contract：https://docs.ifs.com/ifsclouddocs/25r2/ServiceContracts/AboutServiceContract.htm
- IFS — Invoice Service Contract（发票计划 / periodic price）：https://docs.ifs.com/ifsclouddocs/25r2/lang/en/ServiceContracts/ActivityInvoiceServiceContract.htm
- Salesforce — `WorkOrderLineItem`（价目表、数量、单价）：https://developer.salesforce.com/docs/atlas.en-us.224.0.object_reference.meta/object_reference/sforce_api_objects_workorderlineitem.htm
- Salesforce — Field Service + Billing Connector（工单/消耗品/费用 → 销售订单与发票）：https://crm.consulting/salesforce-app/salesforce-field-service-and-billing-connector
- ServiceNow — Order Management 与 FSM 集成（订单建工单）：https://www.servicenow.com/docs/r/order-management/order-mgt-integrating-fsm.html

> SAP 具体字段名、金蝶/用友深链**待核实**；本节结论只依赖"采购验收 = SES/收货、销售验收 = 签字、两端都验收后才结算"这一可核验的共同特征。

---

## 17. 物料维度：批次 / 序列号 / 包装单元（2026-12-11）

> 起因：审计「批次（batch/lot）、序列号（SN）、包装单元（HU）结合履约与作业是否都考虑」。
> 结论先行：**作业执行层已把三者当硬约束；履约计划层只有批次占位、无 SN 维度；中间执行行只有字符串快照；波次与工单工序完全无维度**。
> 本节按 Oracle Fusion Inventory Management / Shipping / WMS 的可核验机制补齐口径，**不新建单据族、不改数量守恒式**（§13.5 / §13.7.2 不变）。

### 17.1 维度归属与单一事实（SSOT-6）

判据：维度是**库存/包装事实**，不是履约数量事实。单据侧只允许「引用 + 快照」，主数据属性（效期、等级、层级、状态）一律回读真源。

| 维度 | 主数据真源 | 单据事实载体 | 唯一写入口 | 禁止 |
|---|---|---|---|---|
| 批次 | `batches`（`batch_no` / `expiry_date`） | 执行行 `lot_no` **字符串快照**；履约计划行 `lot_id` 引用 | 发运 / 收货过账（`BatchWriteService.resolve`）；履约行建行服务 | 单据行复制效期 / 等级等主数据属性；`lot_id` 与同行 `lot_no` 指向不同批次（同一次写入须同源） |
| 序列号 | `serial_numbers`（`serial_no` / `batch_id`） | `serial_transactions`（仓内移动事实）+ `document_serial_links`（单据行 ↔ SN） | `serial_number_service`（建链）、`work_execution_service`（仓内移动） | 单据行新增「序列号汇总列」或「SN 数量」字段；计划行存 SN 列表 |
| HU | `handling_units`（`hu_no` / `hu_type` / `parent_hu_id` / `root_hu_id`） | `handling_units` + `document_hu_link_view`（关联投影）；执行行 `hu_no` 快照；履约行 `packing_unit_id` **仅缓存** | `handling_unit_service`（装箱 / 拆并 / 状态机） | 用 `packing_unit_id` 做数量或状态派生；在单据行上复制 HU 层级 |

三条硬边界：

1. **数量口径不变**：`qty_*` 只由 §13.7.2 四通道守恒式决定，批次 / SN / HU 不得成为第五条数量来源。
2. **快照只用于追溯**：`lot_no` / `serial_no` / `hu_no` 字符串列是「当时事实」的审计快照，校验以 `id`/`link` 为准；历史行允许快照无对应主数据（不迁移）。
3. **计划层只承诺、不锁定**：履约行可声明批次（`lot_id`）与 SN 预占（`document_serial_links`），但**锁定发生在发运 / 拣货事务**，计划层不产生库存占用。

### 17.2 Fusion 事实（官方文档可核验）

| # | 机制 | Fusion 事实 | 对我方的含义 |
|---|---|---|---|
| 1 | 计划层不持有维度 | OM 销售订单行只带物料 / 数量 / 承诺期；lot / serial 在库存事务与发运确认时采集；仅当物料设置为「Entry at Sales Order / Transfer Order / Work Order Issue」时可在单据提前指定 SN | 与「履约行不存 SN」一致；提前指定走 `document_serial_links(doc_type='fulfillment_order_line')`，不新增列 |
| 2 | 批次 | lot 受控物料在发运确认 / 收货时必须指定 lot；lot 带效期与专用 UOM 转换 | `lot_id` 引用 + `lot_no` 快照两段式即可，不复制效期 |
| 3 | 序列号 | serial 受控物料发运必须逐件 SN，且 SN 数 = 发运数量；移动端支持首末号范围录入；存在「SN 差异」视图 | 校验口径与 `work_execution_service` 现有实现一致（齐套 / 重号 / 数量相等） |
| 4 | HU（Packing Unit） | 装箱支持嵌套（件 → 箱 → 托盘）；可手工或**自动装箱**（按 ship-to 等共享属性分组、按默认装箱配置）；装箱单元有主序列号、封条号、GS1-128；装箱是发运算子 | HU 是执行 / 包装事实，挂在 `handling_units`；单据只存引用与快照 |
| 5 | 作业 / 拣货 | 拣货确认时可批量录入 lot / SN（Record Lots and Serial Numbers）；发运确认时校验 SN 要求；WMS 提供 SN 仓库视图 | 我方 `warehouse_task` 扫描证据 + `serial_transactions` 已等价，无需新增对象 |

### 17.3 我方现状审计（证据）

| 维度 | 履约计划层 | 履约执行行 | 仓内作业 | 波次 / 工单工序 |
|---|---|---|---|---|
| 批次 | `lot_id` 整数占位，无 `relation`（`meta/schemas/fulfillment_order_line.yaml:318-323`） | `lot_no` 快照（`meta/schemas/delivery_line.yaml:354-362`）；发运写入并校验（`meta/services/shipment_service.py:887-913`） | `batch_id` 正式关联（`meta/schemas/warehouse_task.yaml:169-183`）+ 扫描校验 | 无（`wave_line` 仅物料 / 数量） |
| 序列号 | **无** | `serial_no` 快照（`delivery_line.yaml:363-371`）+ `document_serial_links` 正式关联（`meta/schemas/document_serial_link.yaml:63-106`） | 扫描证据校验齐套 / 重号 / 数量一致（`meta/services/work_execution_service.py:276-336`）+ 移动事实 `serial_transactions`（`:3490`） | 无 |
| HU | `packing_unit_id` 单值缓存（`fulfillment_order_line.yaml:746-752`） | `hu_no` / `hu_type` 快照（`delivery_line.yaml:372-386`） | `hu_id` 弱引用（`warehouse_task.yaml:219-224`） | 无 |

补充事实：

- `lot_id` 字段注释仍写「lot 主数据对象尚未落地，先存整数」，与 `meta/schemas/batches.yaml` 已存在的事实**不一致**，属于过时注释（F20 的一部分）。
- `packing_unit_id` 的定位在统一架构规格中已声明为「最近一次装箱」缓存（`docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md:274`），但履约行 YAML 未标注只读，容易被误用为真源。
- 拣货-发运锁号、托盘 → 箱 → 件与 SN-HU 成员聚合，已登记在序列号域 backlog（`docs/specs/spec-serial-domain-2026-12-01.md:7`、`:42`），本节不重复立项，只固化口径。

### 17.4 缺口与判定（G-14）

| # | 缺口 | 判定 | 处置 |
|---|---|---|---|
| **G-14a** | 履约行 `lot_id` 只是整数，无关联、注释过时 | 批次管理物料需要「承诺批次」，非批次管理物料应显式为空 | 改为 `relation: batches`（`display_field: batch_no`），语义 = **承诺批次（可空）**；注释改为「引用批次主数据；非批次管理物料为空」；**不回填历史** |
| **G-14b** | 履约行无序列号承诺载体 | 计划层确实需要「指定 SN 销售」场景，但不应在行上存 SN 列表或数量 | 用 `document_serial_links(doc_type='fulfillment_order_line', line_id=履约行)` 预占；同一 `serial_id` 不得同时挂两条有效行；不新增列、不改数量 |
| **G-14c** | 波次 / 工单工序无批次 / SN / HU | 三者是「执行时事实」，波次是计划分组 | **不新增列**：执行时由 `warehouse_task`（`batch_id` / `hu_id`）与扫描证据携带；工单工序需要时经 `tasks.doc_ref` 解析到执行任务 |
| **G-14d** | 执行行快照与主数据无 id 关联 | 追溯时靠字符串匹配，易断链 | 新写入时**可选**补 `lot_id` / `hu_id` 引用列（仅发货 / 收货过账路径）；读口径优先按 id，缺失时按 `*_no` 只读解析；历史不迁移 |
| **F20** | 上述维度未进元数据 / 白名单 / 巡检登记 | 靠代码纪律易回退 | 见 §17.5 / §17.6：YAML 声明 `relation` + `readonly_always`，M6-2 白名单登记写入口，新增 C22–C24 |

### 17.5 字段增量与迁移（编号以排期为准）

| 项 | 变更 | 说明 |
|---|---|---|
| 履约行批次 | `fulfillment_order_line.lot_id` 补 `semantics.display.target_type: batch` + `ui.relation: batch` | 纯元数据变更，无 DDL；序列化行为不变 |
| 履约行 HU | `packing_unit_id` 补 `semantics.readonly_always: true` + 注释「最近一次装箱缓存，真源 = handling_units」 | 纯元数据变更，防止被当作真源 |
| 序列号预占 | 扩展 `document_serial_links.doc_type` 可取值，允许 `fulfillment_order_line` | 需确认该字段是否已有枚举约束；若有则追加值（元数据 + 必要时迁移） |
| 执行行引用（G-14d） | `delivery_lines` 等新增可空 `lot_id` / `hu_id` | **待排期**，非本轮必需；不在本节承诺迁移编号 |
| 迁移编号 | 若落 DDL，编号须避开 HCM 在途版本（当前已用到 v495） | 实施期由 PM 统一分配，禁止与在途迁移撞号 |

### 17.6 与 §13 单一事实对齐

1. **M6-2 白名单扩展**（§13.8.1 写入口红线）：`lot_no` / `serial_no` / `hu_no` 属于执行快照，允许写入文件仅限 `shipment_service` / `receipt` 过账 / `work_execution_service`；唯一例外是售后补发单 `case_executors/case_service_grc.py`（按案例行生成 `delivery_lines` 行，发运确认时仍由 `shipment_service` 重新解析批次、校验 SN）；`serial_transactions` 唯一写者为 `work_execution_service`；`document_serial_links` 唯一写者为 `serial_number_service`。
2. **新增巡检**（编号接 §13.7.3 目录）：
   - **C22** 批次断链：`fulfillment_order_lines.lot_id` 非空但 `batches` 无对应行（期望 0）；
   - **C23** 序列号不一致：同一 `doc_type + doc_id + line_id` 的 `document_serial_links` 计数 ≠ 对应 `serial_transactions` 移动计数（期望 0；仅对已发运行）；
   - **C24** HU 缓存失真：`fulfillment_order_lines.packing_unit_id` 非空但 `handling_units` 无对应行，或该 HU 未关联本履约行来源单据（期望 0，按视图 `document_hu_link_view` 判定）。
3. **静态扫描**：履约 YAML 中出现 `serial_count` / `sn_qty` 一类字段即失败（禁止把 SN 变数量）；`packing_unit_id` 若被任何 `UPDATE` 语句写入，除物化缓存 owner 外一律违规。

### 17.7 补充验收（编号 65–69，接 §13.14.5）

| # | 验收项 | 判定 |
|---|---|---|
| 65 | 批次引用可解析 | 批次管理物料的履约行 `lot_id` 非空时必须解析到 `batches`；非法 id 建行返回 400；非批次管理物料允许为空 |
| 66 | 序列号预占不重复 | 同一 `serial_id` 不得同时挂在两条有效 `fulfillment_order_line` 行；预占不改变 `qty_requested` |
| 67 | 发运 SN 守恒 | `serial_tracked` 物料发运确认时 SN 数 = 发运数量；重号 / 缺号 / 未登记 SN 一律拒绝（沿用 `work_execution_service` 校验） |
| 68 | HU 不参与数量派生 | 修改 / 清空 `packing_unit_id` 不改变 `qty_fulfilled`、行状态与头状态；装箱关系以 `handling_units` 为准 |
| 69 | 元数据与扫描 | 履约行 YAML 无 SN 汇总字段；M6-2 对 `lot_no` / `serial_no` / `hu_no` 写入口 0 违规；`packing_unit_id` 标 `readonly_always` |

### 17.8 来源

- Oracle — Pack Shipments（装箱单元、嵌套、自动装箱、Packing Unit 维度）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/famlo/pack-shipments.html
- Oracle — Serial Number Generation and Assignment（单据提前指定 SN、发运 / 工单领料时分配）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/famml/serial-number-generation-and-assignment.html
- Oracle — Inventory Organization Parameters（Packing Unit 起始号、GS1-128、lot UOM 转换）：https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/faicf/inventory-organization-parameters.html
- Oracle — Using Shipping（Manage Lots / Manage Serial Numbers、拣货确认录入多 lot / SN）：https://docs.oracle.com/cd/G24923_01/trans/G17784-01/using-shipping.pdf
- Oracle — 25D Inventory What's New（移动端 SN 首末号范围、发运确认）：http://docs.oracle.com/en/cloud/saas/readiness/scm/25d/inv25d/25D-inventory-wn-f39916.htm
- Oracle — Serial Number Repository View（WMS 序列号差异视图）：http://docs.oracle.com/cloud/saas/warehouse-management/26b/owmol/serial-number-repository-view.html

> Fusion 具体「自动装箱默认配置」参数与 GS1 前缀规则**待核实**；本节结论只依赖「计划层不持有维度、发运时校验 lot/SN、装箱为发运子流程」三项可核验事实。