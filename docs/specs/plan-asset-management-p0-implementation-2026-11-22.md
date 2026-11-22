# 资产域 P0 实现方案：对象关系、上下游与推演

> 版本 v1.0 · 2026-11-22 · 性质：**实现级设计（不含代码改动、不提交）**
> 基线：[资产域统一模型 v0.2](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、[Case/Measurement/Notification 复用复核](file:///d:/filework/excel-to-diagram/docs/specs/research-case-measurement-notification-reuse-2026-11-22.md)、[复用二次复核](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-reuse-second-review-2026-11-22.md)
> 目标：把 11 张新表 + 1 个视图 + 5 处现有对象扩展，拆成可独立交付、可验收的 7 个切片，并给出事务边界、幂等键、失败模式与端到端推演。

---

## 0. 范围与总原则

### 0.1 P0 交付物

| 类别 | 数量 | 内容 |
|---|---|---|
| 新表 | 11 | equipment、equipment_installation、equipment_bom_line、measuring_point、measurement_record、work_definition_item_requirement、maintenance_plan、maintenance_item、maintenance_forecast、work_order_equipment、asset_financial_link |
| 只读视图 | 1 | work_order_cost |
| 现有对象扩展 | 5 | location（+2 列）、work_definition（+1 枚举）、work_order（+7 列）、work_order_operation（+4 列）、work_order_component（补发出/退回） |
| 配置/种子 | 6 | number_sequence ×1、case_type ×2、enum_type ×3 |
| 复用 | 14 类 | cases、notification_delivery、item_structure、inspection_characteristic、time_entry、resource_assignment、serial_number、item、org、calendar、SLA、attachment、project、event_outbox |

### 0.2 四条实现原则

1. **事实与投影分离**：安装记录、读数、工时、领料是事实；`equipment.current_location_id`、`work_order_cost`、`maintenance_item.next_due_at` 是投影，只由服务重算，禁止人工改。
2. **单一写入口**：工单状态只由工单服务写；case 状态只由 case 服务写；读数只由测量服务写；成本只由成本投影重算。
3. **幂等键先于重试**：任何跨对象生成（forecast→WO、case→WO、测量→预测）都必须有数据库唯一约束兜底，不能只靠应用判断。
4. **同事务落库 + outbox 发事件**：状态变更与 `event_outbox` 同一事务提交；下游消费至少一次、按幂等键去重。

---

## 1. 对象关系全景

```mermaid
erDiagram
    ORG ||--o{ LOCATION : owns
    LOCATION ||--o{ LOCATION : parent
    LOCATION ||--o{ EQUIPMENT_INSTALLATION : hosts
    EQUIPMENT ||--o{ EQUIPMENT_INSTALLATION : installed
    EQUIPMENT ||--o{ EQUIPMENT : parent
    ITEM ||--o{ EQUIPMENT : model
    SERIAL_NUMBER ||--o| EQUIPMENT : identity
    ITEM ||--o{ ITEM_STRUCTURE : designed_bom
    EQUIPMENT ||--o{ EQUIPMENT_BOM_LINE : as_maintained
    EQUIPMENT ||--o{ MEASURING_POINT : measures
    LOCATION ||--o{ MEASURING_POINT : measures
    MEASURING_POINT ||--o{ MEASUREMENT_RECORD : records
    WORK_DEFINITION ||--o{ WORK_DEFINITION_OPERATION : steps
    WORK_DEFINITION ||--o{ WORK_DEFINITION_ITEM_REQUIREMENT : spares
    WORK_DEFINITION ||--o{ MAINTENANCE_ITEM : task_list
    MAINTENANCE_PLAN ||--o{ MAINTENANCE_ITEM : lines
    MAINTENANCE_ITEM ||--o{ MAINTENANCE_FORECAST : due
    MAINTENANCE_FORECAST ||--o| WORK_ORDER : converts
    CASES ||--o{ CASE_LINE : affected
    CASES ||--o{ CASE_ACTION : actions
    CASES ||--o| WORK_ORDER : creates
    WORK_ORDER ||--o{ WORK_ORDER_EQUIPMENT : assets
    WORK_ORDER ||--o{ WORK_ORDER_OPERATION : operations
    WORK_ORDER_OPERATION ||--o{ WORK_ORDER_COMPONENT : materials
    WORK_ORDER_OPERATION ||--o{ RESOURCE_ASSIGNMENT : assigned
    WORK_ORDER_OPERATION ||--o{ TIME_ENTRY : hours
    EQUIPMENT ||--o{ ASSET_FINANCIAL_LINK : financial
```

**三条关系纪律**：

- `equipment` 与 `location` 之间**没有直接外键**，唯一连接是 `equipment_installation`（使用期）；`current_location_id` 是投影。
- `cases` 与 `work_order` 之间**不互相持有外键**：case 用 `case_actions.external_ref` + `case_links`；工单只存 `source_case_id` 只读溯源。
- `equipment` 与 `item` 是「实例 → 型号」：设备可无物料；有物料时序列必须同物料。

---

## 2. 上下游依赖拓扑

| 层 | 对象 | 上游依赖 | 下游消费者 | 触发方式 |
|---|---|---|---|---|
| L0 配置 | number_sequence、enum_type、case_type、location、calendar、uom、org | 无 | 所有层 | 初始化 |
| L1 主数据 | equipment、installation、bom、measuring_point | L0 + item/serial/org | 计划、工单、case、财务 | 人工/收货 |
| L2 策略 | work_definition(maintenance)、wd_item_requirement、maintenance_plan/item | L1 | forecast | 人工 |
| L3 需求 | measurement_record、maintenance_forecast、cases | L1/L2 | 工单生成、成本、指标 | 人工/IoT/事件 |
| L4 执行 | work_order、wo_equipment、wo_operation、wo_component | L1/L3 + 库存 | 成本、指标 | 人工/生成 |
| L5 结算 | work_order_cost、case 关闭 | L4 + time_entry + 库存 | 财务交接 | 服务重算 |
| L6 财务 | asset_financial_link、asset_handoff | L1 + L5 | 外部 FA | 人工/批次 |

**依赖方向只能是 L0 → L6**。禁止 L1 反查 L4（例如设备档案里存"最近工单号"）；需要时用投影或报表。

### 2.1 上下游写入者矩阵

| 对象 | 唯一写入方 | 其他方只能 |
|---|---|---|
| equipment | 设备服务 | 读、通过事件更新投影 |
| equipment_installation | 安装服务 | 读 |
| measuring_point | 设备/位置服务 | 读 |
| measurement_record | 测量服务 | 读 |
| maintenance_plan/item | 计划服务 | 读 |
| maintenance_forecast | 预测服务 | 读 |
| cases | case 服务 | 通过 action 请求变更 |
| work_order 状态 | 工单状态服务 | 提交动作请求 |
| work_order_operation 状态 | 工序状态服务（tasks 投影） | 读 |
| work_order_cost | 成本投影服务 | 读 |
| asset_financial_link | 财务衔接服务 | 读 |

---

## 3. 事务边界与幂等

| # | 操作 | 事务范围 | 幂等键 / 唯一约束 | 失败处理 |
|---|---|---|---|---|
| T1 | 设备安装 | 结束旧安装 + 插入新安装 + 回写 `current_location_id` + outbox | 每设备仅一条 `dismantled_at IS NULL`；使用期不重叠 | 整单回滚，返回冲突位置 |
| T2 | 读数录入 | 插入 measurement_record + 计数器校验 + outbox | `(subject_type, subject_id, definition_id, observed_at, source_ref)` | 重复 → 拒；回卷未声明 → 拒 |
| T3 | 生成预测 | 按计划行批量：算到期 + 插入 forecast + outbox | `(item_id, due_at)` PLANNED 唯一 | 单行失败不影响其他行，记日志 |
| T4 | 预测→工单 | 建工单 + 写 `forecast_id` + 链接设备 + outbox | `forecast_id` 唯一；工单号序列唯一 | 冲突 → 返回已存在工单 |
| T5 | case→工单 | 执行 action：建工单 + action 状态 executed + `external_ref` + case_links + outbox | `case_action.id` 只能 executed 一次；`(case_id, action_code)` 可配唯一 | 已执行 → 返回原工单 |
| T6 | 释放工单 | 校验工序/许可/设备 + 写 `released_at` + outbox | 状态前置 New；重复释放无副作用 | 校验失败 → 列出原因 |
| T7 | 领料 | 库存事务 + `work_order_component` 数量 + 成本入账 | `(work_order_id, component_id, txn_ref)` | 库存不足 → 整单失败 |
| T8 | 报工时 | time_entry 插入 + 工序累计 + outbox | `(resource_id, work_date, work_order_operation_id, source)` | 超上限 → 需原因或拒 |
| T9 | 技术完成 | 校验 count point + 写 `technically_completed_at` + outbox | 状态前置 In Progress/Waiting | 未确认工序 → 列出 |
| T10 | 关单 | 校验成本定稿/无未清 + 写 `closed_at` + 快照成本 | 状态前置 Resolved | 未清 → 拒 |
| T11 | 设备退役 | 校验无 active 安装/open 工单/open case + 状态变更 + 结束财务关联 + outbox | 状态前置 In Service/Installed | 有阻断 → 列出 |
| T12 | 生成巡检工单 | 路线实例化 + 工单 + 点位 | `(route_id, planned_date)` 唯一 | 跳过已生成 |

**跨对象一致性**：T4/T5/T12 都采用「先插入幂等行，再发事件」；事件消费者失败只重试，不反向回滚主事务。

---

## 4. 端到端推演

### 4.1 采购收货 → 建档 → 安装投运

| # | 动作 | 对象 | 写入 | 事件 | 失败处理 |
|---|---|---|---|---|---|
| 1 | 收货 | receipt / serial | 序列号、库存事务 | `SerialReceived` | 序列冲突 → 拒收 |
| 2 | 设备建档 | equipment | 设备号（序列）、item、org、class | `AssetRegistered` | 序列/物料不一致 → 拒 |
| 3 | 建 BOM | equipment_bom_line | 从 `item_structure` 快照 | — | 差异件需原因 |
| 4 | 建测点 | measuring_point | 里程/小时/温度 | — | code 重复 → 拒 |
| 5 | 安装 | equipment_installation | 使用期 + 投影 | `EquipmentInstalled` | 位置类型/占用冲突 → 拒 |
| 6 | 启用 | equipment | 状态 In Service | `EquipmentInService` | 无安装 → 拒 |

### 4.2 计划保养全链路

```mermaid
sequenceDiagram
    participant SCH as 预测任务
    participant FC as maintenance_forecast
    participant WO as work_order
    participant INV as 库存
    participant TE as time_entry
    participant COST as work_order_cost
    SCH->>FC: 到期计算（日历/读数/季节/提前期）
    FC-->>SCH: due
    SCH->>WO: 生成工单（幂等 forecast_id）
    WO->>WO: 释放（工序/许可校验）
    WO->>INV: 领料（component）
    WO->>TE: 报工时（operation）
    WO->>WO: 技术完成（count point）
    WO->>COST: 成本重算
    WO->>WO: 关闭（成本定稿）
```

| # | 动作 | 校验 | 结果 |
|---|---|---|---|
| 1 | 预测生成 | FIXED/FLOATING、季节窗口、bypass、extended | PLANNED 行 |
| 2 | 转工单 | 幂等 forecast_id | New 工单 + 主设备 |
| 3 | 释放 | ≥1 工序、无阻断许可、设备非退役 | In Progress + released_at |
| 4 | 领料 | 已释放、库存可用、数量 ≤ 需求 | component + 库存事务 |
| 5 | 报工时 | 已释放、资源 active | time_entry + 工序累计 |
| 6 | 技术完成 | count point 全确认 | Resolved + technically_completed_at |
| 7 | 关闭 | 成本定稿、无未清 | Closed + closed_at |

### 4.3 计量保养（读数驱动）

| # | 动作 | 规则 |
|---|---|---|
| 1 | 录读数 | `observed_at` 唯一；方向单调 |
| 2 | 回卷 | `is_rollover=true`，`logical_value` 累加 |
| 3 | 到期计算 | `next_due_reading = last_due + cycle_value`；与日历到期取先到者 |
| 4 | 生成预测 | `(item_id, due_at)` 唯一；同读数不重复触发 |
| 5 | 报警 | 超上下限 → 生成 case（MAINT_NOTIFICATION，severity=major） |

### 4.4 客户报修 → case → 工单

| # | 动作 | 对象 | 写入 | 事件 |
|---|---|---|---|---|
| 1 | 客户提单 | service_request | 服务需求单（可选） | `ServiceRequested` |
| 2 | 生成 case | cases | case_type=MAINT_NOTIFICATION，source=equipment | `CaseReported` |
| 3 | 分派 | cases | owner、severity、due_at | `CaseAssigned` |
| 4 | 转工单 | case_actions | action=CREATE_WORK_ORDER，executor_key | `CaseActionExecuted` |
| 5 | 建单 | work_order | source_case_id、equipment | `WorkOrderCreated` |
| 6 | 维修 | work_order | 工序/领料/工时 | — |
| 7 | 故障代码 | case_lines / case_action | defect_code、root_cause | — |
| 8 | 关闭 case | cases | resolved_at / closed_at、close_code | `CaseClosed` |

**门禁**：case 关闭前必须 `case_type.close_requires_verification` 满足；有关联 open 工单时不允许关闭（可配置强制）。

### 4.5 故障停机与指标

| 步骤 | 写入 | 说明 |
|---|---|---|
| 故障开始 | case.detected_at | 停机起 |
| 停机时长 | `resolved_at − detected_at` | 或 action RECORD_DOWNTIME |
| 工单 | work_order.source_case_id | 维修执行 |
| 结束 | case.closed_at | 停机止 |
| 指标 | MTBF / MTTR / 可用率 | 按设备 + 时间窗 + 4 级码 Pareto |

**边界**：同一设备同一时段只允许一个 open 的 MAINT_FAILURE case（部分唯一索引），避免重复计入停机。

### 4.6 设备退役与财务衔接

| # | 动作 | 校验 |
|---|---|---|
| 1 | 退役申请 | 无 active 安装、无 open 工单、无 open case |
| 2 | 状态 Retired | 投影 operational_status 清空 |
| 3 | 交接清单 | 方案 A：`asset_handoff` 冲销/退役行 |
| 4 | 财务关联 | `asset_financial_link.valid_to` 结束 |
| 5 | 处置 | Scrapped（可选） |

### 4.7 变体：多设备工单 / 巡检 / 调拨

| 变体 | 关键点 |
|---|---|
| 多设备工单 | `work_order_equipment` 主设备唯一；工序默认挂主设备，允许工序级指定设备（Q12） |
| 巡检路线 | `(route_id, planned_date)` 幂等；异常点位生成 case 或直接生成纠正工单 |
| 设备调拨 | 有物料 + 序列 → 复用 `transfer_order`（P2）；结果回写安装使用期；无物料设施不走调拨 |

---

## 5. 实现切片（7 个）

### P0-1 配置与基础扩展

- 改表：`location`（`object_level`、`serials_allowed`、删除 restrict）。
- 配置：`number_sequence(EQUIPMENT_NO)`；`enum_type` ×3；`case_type` ×2；`case_links.relation` / `case_types.domain` 扩枚举。
- 服务：无新业务服务；配置校验。
- 验收：
  1. 位置层级可用 `object_level` 约束；`serials_allowed=false` 时拒绝挂设备。
  2. 设备号按 `EQ-{DATE:yyyy}-{SEQ:6}` 生成且允许空号。
  3. 两条 case_type 可被 case 创建页选中，来源对象限定 equipment/location。
  4. 故障码四级可选且层级 ≤4。
- 依赖：无。

### P0-2 设备台账与安装

- 新表：`equipment`、`equipment_installation`、`equipment_bom_line`。
- 复用：item、serial_number、org、resource、item_structure。
- 服务：设备服务、安装服务、BOM 服务。
- API/动作：建档、安装、拆卸、退役、BOM 增删、按位置/父设备查询。
- 事件：`AssetRegistered`、`EquipmentInstalled`、`EquipmentDismantled`、`EquipmentRetired`。
- 验收：
  1. 无物料设备可建档；有物料时序列与物料一致（I5）。
  2. 同时点仅一条 active 安装；重叠安装被拒（I3）。
  3. 安装到 warehouse/bin 被拒（I4）。
  4. 有 active 安装的位置不能停用/删除（I24）。
  5. `current_location_id` 不可人工改，拆卸后清空。
  6. BOM 差异件必须给原因；可追溯到 `item_structure`。
- 依赖：P0-1。

### P0-3 测量

- 新表：`measuring_point`、`measurement_record`。
- 复用：inspection_characteristic（P1 引用）。
- 服务：测量点服务、读数服务。
- 验收：
  1. 测点 code 在对象内唯一（I6）。
  2. `observed_at` 唯一（I7）。
  3. 计数器回卷必须声明且逻辑值累加（I8）。
  4. 非计数器填 `logical_value` 被拒。
  5. 充销后不能再次冲销。
  6. 超限读数生成 case（可配置）。
- 依赖：P0-2。

### P0-4 保养计划与预测

- 新表：`work_definition_item_requirement`、`maintenance_plan`、`maintenance_item`、`maintenance_forecast`。
- 改表：`work_definition` 加 `definition_kind=maintenance`，允许 `item_id` 空。
- 服务：计划服务、预测服务。
- 验收：
  1. 覆盖类型与覆盖对象一致（I10）。
  2. FIXED/FLOATING 锚点不同（I25）。
  3. 季节窗口外不生成；`extended_due_at ≥ due_at`（I26）。
  4. `(item_id, due_at)` 唯一（I11）。
  5. minor 不早于 major；无环（I27）。
  6. `bypass_until` 内不生成（I28）。
  7. 预测→工单幂等（I12）。
- 依赖：P0-2；与 P0-3 可并行。

### P0-5 工单执行扩展与成本

- 新表：`work_order_equipment`；视图：`work_order_cost`。
- 改表：`work_order`（equipment_id、source_case_id、三个时间戳、forecast/plan/item、reopen_count）；`work_order_operation`（count point、control key、planned_duration、qty_confirmed）；`work_order_component`（发出/退回）。
- 复用：resource_assignment、time_entry、库存。
- 验收：
  1. 释放至少 1 道工序（I14）。
  2. 未释放不能领料/报工时（I15）。
  3. 超领需原因；累计确认不超上限（I16/I17）。
  4. 技术完成需 count point 全确认或强制原因（I18）。
  5. 关闭需成本定稿、无未清（I19）。
  6. 关闭后不可改（I20）。
  7. 成本视图 = 物料实际 + 人工实际 + 外协 + 间接。
- 依赖：P0-2、P0-4（可选）。

### P0-6 Case 集成（报修与故障）

- 复用：cases、case_type、case_line、case_action、case_links、notification_delivery。
- 服务：case 扩展动作执行器 `create_work_order`；故障代码校验。
- 验收：
  1. 报修可无工单存在。
  2. 转单动作执行一次，重复点击返回原工单（T5）。
  3. case 关闭前置校验通过（I21）。
  4. 同设备同时段仅一个 open 故障 case。
  5. 关闭 case 后不可改；`reopen_count` 递增。
  6. 通知投递失败只重试，不回滚 case。
- 依赖：P0-5（转单需要工单）。

### P0-7 财务衔接

- 新表：`asset_financial_link`；复用方案 A 的 `asset_handoff`。
- 验收：
  1. 同设备同外部资产有效期不重叠（I23）。
  2. 同步场景 1:1。
  3. 法人归属走 `org_legal_entity`。
  4. 退役时自动结束关联。
- 依赖：P0-2、P0-5。

### 5.1 交付顺序

```
P0-1 ──▶ P0-2 ──┬──▶ P0-3 ──┐
                ├──▶ P0-4 ──┤
                └───────────┴──▶ P0-5 ──▶ P0-6 ──▶ P0-7
```

P0-3 与 P0-4 可并行；P0-6 必须在 P0-5 之后（动作要建单）；P0-7 最后。

---

## 6. 状态与事件编排

### 6.1 写入所有权

| 状态 | 写入方 | 触发 |
|---|---|---|
| equipment.lifecycle_status | 设备服务 | 建档/安装/退役/处置 |
| equipment.operational_status（投影） | 状态投影 | 工单/case 事件 |
| installation active/ended | 安装服务 | 安装/拆卸 |
| forecast PLANNED→CONVERTED | 预测服务 | 生成工单事件 |
| case open→resolved→closed | case 服务 | 动作/校验 |
| work_order 5 态 | 工单状态服务 | 释放/完成/关闭/取消 |
| operation 状态 | 工序状态服务 | tasks 投影 |
| cost | 成本投影 | 领料/工时/外协事件 |

### 6.2 事件与消费者

| 事件 | 消费者 | 幂等 |
|---|---|---|
| `EquipmentInstalled/Dismantled` | 状态投影、财务衔接 | equipment_id + 时间 |
| `MeasurementRecorded` | 预测服务（读数到期）、case（超限） | record_id |
| `ForecastDue` | 工单生成器 | forecast_id |
| `CaseActionExecuted` | 工单服务 / 通知投递 | action_id |
| `WorkOrderReleased` | 库存预留、派工 | work_order_id |
| `ComponentIssued` / `TimeEntryPosted` | 成本投影 | 事务 id |
| `WorkOrderTechnicallyCompleted/Closed` | 状态投影、case 关闭校验、指标 | work_order_id |
| `AssetRetired` | 财务衔接、状态投影 | equipment_id |

### 6.3 规则接线（不新增表）

门禁与默认值不写死在代码里，按 [规则模型接线清单](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-rule-model-wiring-2026-11-22.md) 落到现有场景：

| 规则 | 场景 | 动作 |
|---|---|---|
| G1 工单释放 | `state_transition` | block / warn_ack / hold |
| G2 技术完成 | `state_transition` | block / warn_ack |
| G3 case 关闭 | `state_transition` | block / hold |
| G4 设备退役 | `state_transition` | block |
| G5 报修严重度 | `default` | default |
| G6 超领/超预算 | `approval` | route |

阈值放 `control_parameter`（最少工序数、超领容差、预测窗口等），规则只引用 `@cp:`，不写死数字。

### 6.4 投影重建

`equipment.current_location_id`、`equipment.operational_status`、`maintenance_item.next_due_at`、`work_order_cost` 均提供**按源事实重建**的脚本/命令；投影异常时重建，不手工修数。

---

## 7. 失败模式与对策

| # | 失败模式 | 对策 |
|---|---|---|
| F1 | 两个任务同时把同一 forecast 转单 | `forecast_id` 唯一索引；冲突方读回已有单 |
| F2 | case 转单按钮重复点击 | action 状态机 + `(case_id, action_code)` 互斥；执行器幂等 |
| F3 | 读数乱序/重复 | `observed_at + source_ref` 唯一；乱序允许但逻辑值按时间重算 |
| F4 | 计数器更换表计导致跳变 | 回卷声明 + 逻辑值累加；换表需新建测点并迁移基线 |
| F5 | 并发安装导致双 active | 部分唯一索引 + 事务串行化；冲突返回占用位置 |
| F6 | 删除位置导致设备悬空 | `restrict_on` + active 安装校验 |
| F7 | 领料超量/超领 | 库存事务前校验；超领需原因码 |
| F8 | 报工时未释放 | 服务层前置校验；API 返回状态错误 |
| F9 | 关单时仍有未清工时/领料 | 关单前置扫描；列未清清单 |
| F10 | case 关闭但工单未完成 | 默认阻断；可按 case_type 配置豁免 |
| F11 | 退役设备仍有 open case | 退役前置校验；列阻断项 |
| F12 | 枚举值被停用但历史引用 | 只允许停用不允许删除；展示保留 |
| F13 | 预测任务停机错过窗口 | 补跑按 `last_run_at` 补齐；`(item_id,due_at)` 去重 |
| F14 | 时区导致日切错误 | 所有日期按位置/组织日历时区，禁止系统时区 |
| F15 | 成本视图滞后 | 事件驱动重算 + 定时兜底；展示"截至时间" |

---

## 8. 配置与种子

### 8.1 编号序列

| code | pattern | 用途 |
|---|---|---|
| `EQUIPMENT_NO` | `EQ-{DATE:yyyy}-{SEQ:6}` | 设备号 |
| `MAINT_PLAN_NO` | `MP-{DATE:yyyy}-{SEQ:5}` | 计划号 |

> 工单/通知编号沿用平台既有规则；case 用平台 CASE_NO。

### 8.2 case_type 种子

| 字段 | `MAINT_NOTIFICATION` | `MAINT_FAILURE` |
|---|---|---|
| domain | maintenance | maintenance |
| source_object_types | equipment, location | equipment |
| reason_enum_type | FAULT_CAUSE | FAULT_CAUSE |
| defect_enum_type | FAULT_DAMAGE | FAULT_DAMAGE |
| allowed_action_codes | CREATE_WORK_ORDER、REJECT、RECORD_DOWNTIME | CREATE_WORK_ORDER、RECORD_DOWNTIME、SCRAP |
| due_days | 2 | 1 |
| close_requires_verification | false | true |
| close_evidence_required | false | true |

### 8.3 枚举种子

| enum_type | 层级示例 |
|---|---|
| `FAULT_DAMAGE` | 机械 → 轴承 → 磨损；电气 → 线圈 → 烧毁 |
| `FAULT_CAUSE` | 设计 → 选型不当；运行 → 超负荷；维护 → 润滑缺失 |
| `FAULT_ACTION` | 更换、修复、调整、清洗、监测 |

### 8.4 位置与任务清单示例

- 位置树：`上海工厂(site) → 一号线(zone) → 冲压区(zone) → 压机位(zone)`；仓库/库位不参与安装。
- 任务清单：`WD-PM-PRESS-001`（revision A，definition_kind=maintenance），3 道工序 + 2 条备件需求。

---

## 9. 测试策略

| 层 | 覆盖 |
|---|---|
| 单元 | I1–I33 不变量；日期/周期计算（FIXED/FLOATING/季节/回卷）；状态迁移守卫 |
| 服务 | T1–T12 事务与幂等；并发安装、重复转单、乱序读数 |
| 集成 | 事件链：forecast→WO→issue→time→TECO→close→cost；case→WO→case close |
| E2E | 4 条黄金路径：采购投运、计划保养、报修转单、计量保养（+ 退役交接） |
| 投影 | 重建脚本与源事实一致（current_location、next_due_at、cost） |

> 实际实现时测试统一走 `python d:\filework\test.py --failed|--all|--single|--file`，禁直接 pytest。

---

## 10. 风险与待决（编码前必须定）

| # | 决策 | 默认建议 | 影响 |
|---|---|---|---|
| R1 | 停机分钟落点 | 先派生，P1 加 `cases.impact_minutes` | MTTR 精度 |
| R2 | 多设备事件粒度 | 一设备一 case + parent_case | 报表口径 |
| R3 | 多设备工单工序归属 | 默认主设备，允许工序覆盖 | 执行与成本 |
| R4 | 质量检验与测量关系 | P1 `inspection_line.measurement_id` 可空引用 | 避免双写 |
| R5 | 序列跨组织 | 仅 shipped/customer 场景放行 | I5 约束 |
| R6 | 成本间接分摊 | P0 不分摊，P1 按工作中心 | 成本口径 |
| R7 | 位置层级是否需要编码掩码 | 不需要，`object_level` 足够 | 主数据录入 |
| R8 | case 关闭是否强制关联工单完成 | 默认强制，case_type 可豁免 | 闭环严格度 |

---

## 11. 交付物清单

| 交付物 | 状态 |
|---|---|
| 统一模型 v0.2（对象/关系/流程/不变量） | 已完成 |
| 复用复核（两轮） | 已完成 |
| Case/Measurement/Notification 复用裁决 | 已完成 |
| **本实现方案（切片/事务/推演/失败模式）** | 本次 |
| P0 字段级 schema 清单（逐表 YAML 口径） | 待办 |
| P0 验收用例清单（E2E 黄金路径） | 待办 |

---

## 12. 细化执行方案（2026-11-22 追加，P0-3 尾部 → P0-7）

> 适用范围：补齐 §5 中 P0-3 的三个缺口、成本前置字段、P0-6 的 schema 骨架、P0-7 的财务关联表。
> 本轮只做**声明层**（`meta/schemas/*.yaml` + 快照生成）；迁移、种子数据、服务代码另行确认。

### 12.1 实施决定（编码前锁定）

| # | 决定 | 理由 |
|---|---|---|
| D1 | 预测表命名 `work_plan_forecast`（表 `work_plan_forecasts`） | R9 已把计划头泛化为 `work_plan`；预测必须挂 `work_plan_line_id`，沿用 `maintenance_*` 会与 R9 冲突 |
| D2 | 计划备件需求表命名 `work_definition_item_requirement` | 与 spec §6 一致；`operation_seq` 空表示整单 |
| D3 | `work_order.forecast_id` 关系目标改为 `work_plan_forecast` | 本轮预测表落地后，悬空列补成真关系 |
| D4 | `P0-7` 只落 `asset_financial_link`；`asset_handoff` 不作为“复用” | 全仓无 `asset_handoff` / `asset_handoff_line` schema，方案 A 交接面整体延期到 P1 |
| D5 | `work_order_cost` 视图仍延期 | 计划备件口径未定；先落 `issue_unit_cost` / `issue_cost_amount` / `cost_finalized_at`，视图待服务层与费率口径确认 |

### 12.2 `work_plan_forecast`（新表，替换 maintenance_forecast）

| 字段 | 类型 | 空 | 默认 | 说明 |
|---|---|---|---|---|
| `work_plan_line_id` | integer | 否 | — | 计划行（原 `maintenance_item_id`） |
| `due_at` | date | 否 | — | 到期日 |
| `due_reading` | decimal(18,4) | 是 | — | 读数到期值 |
| `forecast_type` | varchar(16) | 否 | — | CALENDAR/METER/SEASON/MANUAL |
| `status` | varchar(16) | 否 | PLANNED | PLANNED/CONVERTED/SKIPPED/CANCELLED |
| `work_order_id` | integer | 是 | — | 生成后回写，唯一 |
| `generated_at` | datetime | 否 | — | 生成时刻 |
| `window_start` / `window_end` | date | 是 | — | 计划窗口 |
| `is_extended` | boolean | 否 | false | 是否延伸 |
| `extended_due_at` | date | 是 | — | 延伸后到期 |
| `note` | varchar(500) | 是 | — | 跳过/异常原因 |
| `org_id` | integer | 否 | — | 组织 |

**唯一/索引**：`uk_wpf_line_due(work_plan_line_id, due_at)`；`uk_wpf_wo(work_order_id)`；`ix_wpf_status_due(status, due_at)`。
**规则**：I11/I12；`extended_due_at ≥ due_at`；CONVERTED 必须有 `work_order_id`。

### 12.3 `work_definition_item_requirement`（新表）

| 字段 | 类型 | 空 | 默认 | 说明 |
|---|---|---|---|---|
| `definition_id` | integer | 否 | — | 任务清单（父字段；沿用 work_definition_operation 同名口径） |
| `operation_seq` | integer | 是 | — | 关联工序；空 = 整单 |
| `item_id` | integer | 否 | — | 备件 |
| `qty_per` | decimal(18,4) | 否 | — | 每次数量（> 0） |
| `uom_id` | integer | 否 | — | 单位 |
| `is_optional` | boolean | 否 | false | 可选备件 |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_wdir(definition_id, operation_seq, item_id)`；`ix_wdir_item(item_id)`。
**规则**：`operation_seq` 必须存在于该 `work_definition`；`qty_per > 0`。

### 12.4 现有对象补充字段

| 对象 | 新增 | 用途 |
|---|---|---|
| `work_definition` | `definition_kind += maintenance` | 保养任务清单 |
| `work_order_component` | `issue_unit_cost` decimal(18,4)、`issue_cost_amount` decimal(18,4) 默认 0 | 领料成本快照（I19 成本定稿前置） |
| `work_order` | `cost_finalized_at` datetime、`teco_override_reason` varchar(200) | 关单门禁 / I18 强制完成原因 |
| `case_type` | `allow_close_with_open_order` boolean 默认 false | R8：默认强制关联工单完成 |

### 12.5 `asset_financial_link`（新表，P0-7）

字段与索引按 [schema 清单 §12](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-p0-schema-2026-11-22.md) 落地：
`equipment_id`、`legal_entity_org_id`、`external_system`、`external_asset_id`、`external_asset_name`、
`link_type`(SYNC/REFERENCE)、`sync_enabled`、`valid_from`、`valid_to`、`note`。
唯一键 `uk_afl(equipment_id, external_system, external_asset_id, valid_from)`；`(equipment_id) WHERE valid_to IS NULL AND link_type='SYNC'` 由服务层守卫。

### 12.6 执行顺序与验收

1. 声明层改动 → `python scripts/audit_declaration.py --json .runtime/audit-p05b.json`（必须 0 issue）。
2. `python d:\filework\test.py --file meta/tests/test_yaml_loader.py`（必须全 passed）。
3. `python -m meta.tools.sync_schema --generate` 重生成 `generated_schema.sql` 快照（须在仓库根执行，消除 CI drift）。
4. 本轮**不做**：case_type / enum_type 种子（需 migration）、`create_work_order` 执行器、成本视图、asset_handoff 三表。

### 12.7 执行结果（2026-11-22）

- 已完成：`work_plan_forecast`、`work_definition_item_requirement`、`work_definition.definition_kind=maintenance`、成本快照 3 列、`case_types.allow_close_with_open_order`、`asset_financial_link`。
- 验证：`audit_declaration` declaration_issues=[]；`test_yaml_loader` 53 passed；`python -m meta.tools.sync_schema --generate` 已重生成快照（含 4 张新表）。
- 仍待：P0-6 种子与执行器（需 migration）、P0-7 `asset_handoff` 三表（P1）、`work_order_cost` 视图（待计划备件口径）。

---

## 13. P0-6 种子迁移执行方案（待批准）

> 目标：只落「数据种子」，不改业务服务。新增 `meta/migrations/v353__asset_p0_maintenance_case_types.py`。

### 13.1 编码前锁定的决定

| 编号 | 决定 | 依据 |
|---|---|---|
| D6-1 | 动作码一律**小写蛇形**（`create_work_order` / `record_downtime` / `scrap`） | `case_kernel/config.py` L44 `_ACTION_CODE_PATTERN=^[a-z][a-z0-9_]*$`；文档中的大写只作展示 |
| D6-2 | 同步把 `maintenance` 加入 `meta/core/case_kernel/config.py` 的 `DOMAIN_WHITELIST`（L25-26） | 否则 L1 lint 直接拒绝新种子；DB CHECK 与 YAML 枚举已允许 maintenance |
| D6-3 | 种子 `status='active'`，动作码按 §8.2 全量写入；**执行器注册（L12 门禁）留到 P0-6b** | L12 只拦截「实际建案/执行」，不会波及其他 case 类型；执行器落地前这两类 case 无法创建（fail-closed，符合预期） |
| D6-4 | 迁移 `verify` 调 lint 时 `action_exists=None`（跳过 L12） | 与 D6-3 配套；其余 L1–L11/L13 全量校验 |
| D6-5 | 不在本次新增 `EQUIPMENT_NO` / `MAINT_PLAN_NO` 序列 | 属 P0-1/P0-4 种子，避免越界 |

### 13.2 迁移文件内容

文件：`meta/migrations/v353__asset_p0_maintenance_case_types.py`（骨架照 `v322__case_service_grc_types.py`）。

1. `ENUMS` 三组，均用 `enum_values.parent_code` 组织 ≤4 级：
   - `FAULT_DAMAGE`（损坏部位/对象）：`MECH`(机械)→`MECH_BEARING`(轴承)→`MECH_BEARING_INNER`(内圈)→`..._WEAR`(磨损) 等；覆盖机械/电气/泄漏三类。
   - `FAULT_CAUSE`（故障原因）：`DESIGN`/`OPERATION`/`MAINTENANCE`/`WEAR`/`EXTERNAL`/`OTHER` 六个根，含设计选型、超负荷、润滑缺失、腐蚀等。
   - `FAULT_ACTION`（处置动作）：`REPLACE`/`REPAIR`/`ADJUST`/`CLEAN`/`LUBRICATE`/`TIGHTEN`/`MONITOR`/`OTHER`。
   - 所有 code ≤40 字符（`case_lines.defect_code VARCHAR(40)`）。
2. `CASE_TYPES` 两条（字段严格按 §8.2 + 以下补齐）：

| 字段 | MAINT_NOTIFICATION | MAINT_FAILURE |
|---|---|---|
| name | 报修 | 故障 |
| domain | maintenance | maintenance |
| source_object_types | `["equipment","location"]` | `["equipment"]` |
| default_severity | major | critical |
| stages | triage / dispatch / execution / verification | triage / dispatch / repair / verification |
| reason / defect 枚举 | FAULT_CAUSE / FAULT_DAMAGE | FAULT_CAUSE / FAULT_DAMAGE |
| allowed_action_codes | create_work_order / record_downtime | create_work_order / record_downtime / scrap |
| default_action_by_reason | `{}` | `{}` |
| liability_mode | none | none |
| due / action_due / verification | 2 / 1 / 2 | 1 / 1 / 2 |
| close_requires_verification | 0 | 1 |
| close_evidence_required | 0 | 1 |
| allow_close_with_open_order | 1 | 0（R8） |
| sort_order | 50 | 51 |

   INSERT 显式包含 `allow_close_with_open_order` 列；`number_sequence_id` 按 `CASE_NO` 查 id（不写死）。
3. `migrate`：`BEGIN IMMEDIATE`；表存在性校验（`enum_types`/`enum_values`/`case_types`/`number_sequences`）；逐行先查后用，已存在打印 `[SKIP]`。
4. `verify`：行级校验（两条 case_type 的 domain/枚举/序列/开关值/动作码可解析）+ lint（`action_exists=None`）。
5. `rollback`：`cases` 引用任一类型时拒绝；否则删 case_types → 无引用时删枚举；`downgrade = rollback`。
6. `__main__` 支持 `[db_path] [--verify|--rollback]`，默认 `get_meta_db_path()`。

### 13.3 仅此一处非迁移代码改动

`meta/core/case_kernel/config.py` L25-26：

```python
DOMAIN_WHITELIST: Tuple[str, ...] = (
    'quality', 'delivery', 'service', 'audit', 'compliance', 'maintenance', 'generic')
```

### 13.4 验收命令（仓库根依次执行）

1. `python meta/migrations/v353__asset_p0_maintenance_case_types.py --verify`（迁移前应为 FAIL）
2. `python meta/migrations/v353__asset_p0_maintenance_case_types.py`（migrate + verify 应为 PASS）
3. 再跑一次第 2 步（幂等，应全部 `[SKIP]` 且 verify PASS）
4. `python d:\filework\test.py --file meta/tests/test_case_kernel.py`（L1 白名单改动回归）

### 13.5 不在本次范围

- `create_work_order` / `record_downtime` / `scrap` 执行器注册（P0-6b，落地后才允许对外暴露维保 case 入口）。
- 菜单/权限/`ui_view_config`、`EQUIPMENT_NO`/`MAINT_PLAN_NO` 序列、`work_order_cost` 视图、`asset_handoff` 三表。

### 13.6 执行结果（2026-11-22）

- 已完成：`v353__asset_p0_maintenance_case_types.py`（3 组枚举 75 值 + 2 个 case_type，含 verify/rollback）；`case_kernel/config.py` 白名单加 `maintenance`。
- 验证（按声明快照新建临时库）：首次 migrate `[v353 verify] PASS`；幂等复跑全部 `[SKIP]` 且 PASS；`--rollback` 正常删除 2 类型 + 3 枚举；`test_case_kernel` 27 passed。
- 主库 rollout（最小范围，仅 case_types）：备份 `.runtime/backup-architecture-before-v353-20261122-203437.db` → 补列 `allow_close_with_open_order` → 重建 CHECK 含 `maintenance`（4 行数据、4 个索引保留）→ v353 migrate PASS，幂等复跑 PASS。
- 未处理：其余 18 张缺失表与 27 列漂移（含 collab/quality 等其他会话声明）不在本次范围，待各自负责人 rollout。

