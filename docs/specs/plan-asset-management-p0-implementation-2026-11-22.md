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

- 菜单/权限/`ui_view_config`、`MAINT_PLAN_NO` 序列、`work_order_cost` 视图、`asset_handoff` 三表。
- 停机台账实体（P0 的 `record_downtime` 只做追溯；`equipment_downtime` 与资产处置审批在 P1）。

### 13.6 执行结果（2026-11-22）

- 已完成：`v353__asset_p0_maintenance_case_types.py`（3 组枚举 75 值 + 2 个 case_type，含 verify/rollback）；`case_kernel/config.py` 白名单加 `maintenance`。
- 验证（按声明快照新建临时库）：首次 migrate `[v353 verify] PASS`；幂等复跑全部 `[SKIP]` 且 PASS；`--rollback` 正常删除 2 类型 + 3 枚举；`test_case_kernel` 27 passed。
- 主库 rollout（最小范围，仅 case_types）：备份 `.runtime/backup-architecture-before-v353-20261122-203437.db` → 补列 `allow_close_with_open_order` → 重建 CHECK 含 `maintenance`（4 行数据、4 个索引保留）→ v353 migrate PASS，幂等复跑 PASS。
- 资产域 schema 定向补齐（2026-11-23，`v356__asset_p0_schema_rollout.py`）：备份 `meta/backups/architecture.db.backup-20261123-083723.bak` → 先在副本 `.runtime/trial_v356.db` 试跑（migrate/幂等/verify/drift 全过）→ 主库执行 PASS。内容：建 5 张资产族表（`equipment`/`equipment_bom_lines`/`equipment_installations`/`work_order_equipments`/`asset_financial_links`，含索引）；补 8 张表共 40 列（`items`/`item_groups`/`requisition_lines`/`delivery_lines`/`work_orders`/`work_order_components`/`work_order_operations`/`locations`）；重建 `receipt_lines` 视图；补齐 `work_definitions.definition_kind` 与 `case_links.relation` 的 CHECK 枚举。DDL 全部由 `SchemaGenerator` 从 yaml 现场生成，不手抄列定义。
- 剩余漂移（20 处，均非资产域）：collab_* / inspection* / measurement* / work_plan* / work_definition_item_requirements 共 14 张表 + `integration_connection` 4 列 + `supplier_negotiations`/`vendor_invoices` 2 处 CHECK，分别归属其他会话。
- P0-6b 执行器（2026-11-23）：新增 `meta/services/case_executors/maintenance.py`，按 case 类型注册 3 个动作（`create_work_order` / `record_downtime` / `scrap`），接入 `CaseService._ensure_domain_executors`，L12 门禁解除。`create_work_order` 真实建 `order_type=maintenance` 工单（挂 `equipment_id`、`source_case_id`，以 `source_case_id` 幂等，T5）；`record_downtime` / `scrap` 只做追溯记录（无停机实体 / 退役走处置审批）。验证：新增 `meta/tests/test_maintenance_case_executors.py` 8 passed；`test_case_executors` 10 passed、`test_case_kernel` 27 passed。
- T3 种子（2026-11-23，`v357__asset_p0_parameters_seed.py`）：备份 `meta/backups/architecture.db.backup-20261123-090847.bak` → 副本 `.runtime/trial_v357.db` 试跑通过 → 主库执行 PASS，幂等复跑全 `[SYNC]/[SKIP]` + PASS。内容：11 个 `control_parameter_defs` + 全局 `control_parameter_values`（维度全空、`specificity_rank=100`，作为覆盖模板基座）；`number_sequences.EQUIPMENT_NO`（模式从 `equipment.yaml seeds.numbering` 读取，`EQ-{DATE:yyyy}-{SEQ:6}`）；`inventory_transaction_types.ISSUE_TO_ASSET`（category=issue、direction=out、affects_on_hand=1）。资产参数 `domain` 借用 procurement/inventory/tolerance，未扩平台 CHECK（§6.6 决议）。
- 工单成本视图（2026-11-23，`v358__work_order_cost_view.py` + `meta/schemas/work_order_cost.yaml`）：备份 `architecture.db.backup-20261123-091704.bak` → 副本试跑 `[NEW]` PASS、幂等复跑 `[SKIP]` PASS → 主库 PASS。口径：物料实际 = `work_order_components.issue_cost_amount` 求和；人工 = `time_entries.minutes` 求和（P0 无费率，`labor_actual_amount` 固定 0）；外协 / 间接固定 0（R6）；`cost_status` 由 `cost_finalized_at` 派生，`as_of` 供 F15 报表标注。视图由 `SchemaGenerator` 从 yaml 生成，声明门禁（`declaration_gate`）0 错误。
- P0-8a（2026-11-23，`v359__asset_lifecycle_contract.py` + `meta/services/asset_lifecycle_service.py`）：`backup_db.py --keep 7` → 副本 `.runtime/v359_probe.db` migrate/verify/幂等 全 PASS → 主库 migrate + verify PASS + 幂等复跑 PASS。内容：`equipment.source_inventory_txn_id`（列定义由 SchemaGenerator 现场生成）+ `uk_equipment_receipt_card` / `uk_equipment_issue_card` 两条唯一索引 + 参数 `asset.registration.default_asset_class`。`sync_schema --generate` 后 snapshot 检查 0 漂移；`--against db` 仍仅 20 处存量漂移（非资产域）。单测 `test_asset_lifecycle_service.py` 26 passed；回归 `test_case_kernel` 27 / `test_case_service_grc` 15 / `test_case_overdue` 6 / `test_maintenance_case_executors` 8 / `test_receipt_service` 35 全通过。实现期修正：equipment / equipment_installations 物理表无 `tenant_id`、`updated_at`；枚举派生必须用对象 id `equipment_installation`（表名查不到元对象）；`inventory_transaction_types` 无 YAML 声明，跨域只读走 `ds.query`。

### 13.7 后续切片 P0-8

采购 → 验收 → 建卡 → 安装 → 投运 → 资本化（含 RTV/换货/已资本化退役）的字段级 spec 见
[spec-asset-procurement-lifecycle-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-procurement-lifecycle-2026-11-22.md)。

### 13.8 P0-8a 实现契约摘要（v1，2026-11-23，**已作废**）

> ⚠️ 本版未对齐「YAML 单一事实 / 元数据模型驱动」规范（见 [01-principles.md](../architecture/01-principles.md)）。
> 违规项与修正见 §13.9，**执行一律以 §13.9 为准**。

新增 `meta/services/asset_lifecycle_service.py`（`AssetLifecycleService` + `AssetLifecycleError(code, message, details)`），
是 `equipment` / `equipment_installations` / `asset_financial_links` 的三表唯一写入方；**不改** `receipt_service` / 库存服务。

| 项 | 契约 |
|---|---|
| 事务 | 每个公开方法自开事务（`with ds.transaction()`）；outbox 事件与业务写同事务 |
| 取号 | `NumberSequenceEngine(EQUIPMENT_NO)` 必须在事务外先取齐全部设备号，再进事务写入 |
| 幂等 | 收货建卡 `(source_receipt_line_id, card_seq)`；领用建卡 `(source_inventory_txn_id, card_seq)`；安装=同设备同位置 active；投运=已 IN_SERVICE；资本化=已 CAPITALIZED；退役=已 RETIRED |
| 事件 | 新增 `asset.registered/installed/dismantled/in_service/capitalized/capitalization_reversed/retired` 到 `meta/core/event_names.py` 及 `ALL_EVENTS` |

方法（签名即契约）：

1. `create_from_receipt(receipt_id, *, asset_class='PRODUCTION', actor=None)` → `{created, existing, equipment_ids, skipped, reason}`
   - 只处理 `delivery_lines.charge_basis='ASSET'`、`reversal_of_line_id IS NULL`、`arrived_qty>0`；
     `asset.ledger.creation_timing != 'receipt'` 时跳过。
   - 序列件按 `document_serial_links(doc_type='receipt', line_id)` 每序列一卡；非序列件按
     `asset.nonserial.unit_card` / `asset.nonserial.max_cards` 拆卡。
   - 成本 = PO 行 `unit_price` × 卡数量；币种 `purchase_orders.currency_id → currencies.code`，缺省 CNY；
     低值判定用 `asset.capitalization.threshold` / `asset.low_value.threshold`。
2. `create_from_inventory_issue(transaction_id, *, asset_class='PRODUCTION', actor=None)` → 同上结构
   - 校验库存事务 `direction='out'` 且 `transaction_type.code='ISSUE_TO_ASSET'`；按数量建卡（序列件按序列）。
   - 幂等锚点需新增 `equipment.source_inventory_txn_id`（migration v359，声明驱动生成 DDL）。
3. `install(equipment_id, location_id, *, installed_at, installed_by, work_order_id, source_type, reason_code, actor)`
   - 位置须 `location_type ∈ (site, zone)` 且 `serials_allowed` 为真；同设备同位置 active → 幂等返回。
   - 关闭旧 active 使用期 → 插入新使用期 → 回写 `equipment.location_id` 与 `lifecycle_status='INSTALLED'`。
4. `dismantle(equipment_id, *, dismantled_at, dismantled_by, reason_code, actor)` → 无 active 时幂等；
   回写 `location_id=NULL`，`INSTALLED → IN_STOCK`。
5. `commission(equipment_id, *, commissioned_at, commission_result='PASS', commission_note, actor)`
   - 须有 active 安装；`FAIL` 拒绝（`ASSET_COMMISSION_FAILED`）；写 `equipment_installations.commission_*`、
     `equipment.lifecycle_status='IN_SERVICE'`、`commission_date`。
6. `capitalize(equipment_id, *, capitalized_cost, capitalization_date, external_system, external_asset_id, legal_entity_org_id, link_type, actor)`
   - `low_value_flag=1` → `ASSET_LOW_VALUE`；金额 < 资本化阈值 → `ASSET_BELOW_THRESHOLD`；
     日期基准按 `asset.capitalization.date_basis`；给定外部系统+资产号则建 `asset_financial_links`（`valid_from`=资本化日）。
7. `reverse_capitalization(equipment_id, *, reason, actor)` → `CAPITALIZED → REVERSED`，关闭全部有效财务关联。
8. `retire(equipment_id, *, retired_at, retirement_reason, retirement_ref, scrapped, actor)`
   - 阻断项（任一即 `ASSET_RETIRE_BLOCKED` + `details.blockers`）：active 安装 / 未关闭工单
     （status ∉ {Closed, Cancelled}）/ 未关闭案件（status ∉ {closed, cancelled}）。
   - 置 RETIRED 或 SCRAPPED、清 `operational_status`、写 `retired_at/retirement_date/retirement_ref`、关闭财务关联。
9. `rtv_blockers(equipment_id) -> List[str]` / `assert_rtv_allowed(equipment_id)`：已资本化→须先冲销/退役；
   有 active 安装→先拆卸；有未关闭工单/案件→先关闭。P0-8b 的 RTV 入口调用本方法。

验收：新增 `meta/tests/test_asset_lifecycle_service.py`（内存库 + `schema_subset.create_tables`），覆盖建卡幂等/拆卡/低值、
安装投影、投运、资本化+财务关联、退役阻断、RTV 拦截；`python d:\filework\test.py --file meta/tests/test_asset_lifecycle_service.py`。
任务清单见 [tasks-asset-p0-8a-lifecycle-service-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/tasks-asset-p0-8a-lifecycle-service-2026-11-23.md)。

### 13.9 P0-8a 实现契约 v2（2026-11-23，按「单一事实 + 元数据模型驱动」复核后重写）

#### 13.9.1 v1 的 8 处「单一事实」违规与修正

| # | v1 违规 | 后果 | v2 修正 |
|---|---|---|---|
| S1 | `equipment.location_id` 在 YAML 仍可编辑（有 value_help、无只读声明） | 用户直接改位置，与 `equipment_installations` 双真源 | YAML 加 `semantics.computed: true` + `ui.editable: false`；只由 install/dismantle 回写 |
| S2 | `lifecycle_status` 可编辑 | 绕过安装/投运直接置 IN_SERVICE | 同 S1 置只读；创建仅初始 DRAFT，转移由服务守卫 |
| S3 | `operational_status` 可编辑 | 运行态可被人工伪造 | 置 computed |
| S4 | `commission_date` 与 `equipment_installations.commissioned_at` 双真源 | 投运时间两处不一致 | 唯一事实 = `commissioned_at`；`commission_date` 声明投影，只由 commission() 回写；`date_basis=commissioning` 读安装记录 |
| S5 | `acquisition_cost` / `low_value_flag` 可编辑 | 与 `quantity×unit_cost`、阈值参数双源 | 置 computed，建卡时一次性计算 |
| S6 | `capitalization_status/capitalized_cost/capitalization_date/card_seq/retired_at/retirement_date/retirement_ref` 可编辑 | 财务状态与拆卡序号可被人工改写 | 全部置 computed；退役事实 = `retired_at`，`retirement_date` 为投影 |
| S7 | 幂等键只写在文档，未进 YAML `indexes` | 并发下重复建卡 | `equipment.yaml` 增加 `uk_equipment_receipt_card(source_receipt_line_id, card_seq)`、`uk_equipment_issue_card(source_inventory_txn_id, card_seq)` |
| S8 | 终态判定用硬编码字符串 | 与 YAML 枚举双源 | 终态 = 枚举 `category: 'inactive'`；`work_order.yaml` 已满足，`case.yaml` 为 closed/cancelled 补 `category: inactive` |

#### 13.9.2 v1 的 5 处「元数据模型驱动」违规与修正

| # | v1 违规 | v2 修正 |
|---|---|---|
| M1 | 自写 `_insert/_update` 拼 SQL 列名 | 改用 `ds.insert(table, dict)` / `ds.update(table, id, dict)` / `ds.find(table, filters)`；SQL 仅用于跨域只读（receipt_lines、purchase_order_lines） |
| M2 | 状态/来源枚举硬编码 | 从 `get_meta_object(obj_id).get_field(field_id).enum_values` 取值，服务只校验转移合法性 |
| M3 | `asset_class` 默认值写在函数签名 | 新增控制参数 `asset.registration.default_asset_class`（v359 seed），调用方可覆盖 |
| M4 | 新增列只提迁移，未提快照 | 改 YAML → `python -m meta.tools.sync_schema --generate` 重生成 `generated_schema.sql`；`--check --against snapshot` 必须 0 漂移 |
| M5 | 事件是否进 `app.yaml` 未决 | 平台自有事件（`case.*`）先例：只登记 `event_names.ALL_EVENTS`，不写 app.yaml；`asset.*` 同规 |

#### 13.9.3 修订后的服务契约

`meta/services/asset_lifecycle_service.py`，`equipment` / `equipment_installations` / `asset_financial_links` 三表唯一写入方；**不改** receipt / 库存服务。

| 项 | 契约 |
|---|---|
| 写库 | `ds.insert / ds.update / ds.find`；`ds.query` 只读跨域（receipt_lines、purchase_order_lines） |
| 事务 | 每方法 `with ds.transaction():`，outbox 事件同事务 |
| 取号 | `NumberSequenceEngine('EQUIPMENT_NO')` 在事务外取齐（引擎自开事务，禁止嵌套） |
| 枚举 | `_enum_values('equipment','lifecycle_status')` 等，全部来自 YAML registry |
| 终态 | `_inactive_values('work_order','status')`、`_inactive_values('case','status')` |
| 参数 | 既有 11 个 + `asset.registration.default_asset_class` |

方法（9 个，签名沿用 v1；行为增补）：
1. `create_from_receipt(...)`：`card_seq` 取同来源行 `max+1`；币种 ≠ `asset.capitalization.currency` → `PENDING_REVIEW`；`low_value_flag` = 资本化阈值 ≤ 成本 < 低值上限。
2. `create_from_inventory_issue(...)`：来源锚点 `source_inventory_txn_id`。
3. `install(...)` / 4. `dismantle(...)` / 5. `commission(...)`：只写安装记录 + 两个投影列。
6. `capitalize(...)`：`|capitalized_cost − acquisition_cost| / acquisition_cost > asset.cost.tolerance_pct` → `PENDING_REVIEW`（须 `approved_by` 才置 CAPITALIZED）。
7. `reverse_capitalization(...)`：CAPITALIZED → REVERSED，关闭全部有效财务关联。
8. `retire(...)`：阻断 = active 安装 / 未关闭工单 / 未关闭案件（终态由 category 派生）；置 RETIRED 或 SCRAPPED。
9. `rtv_blockers(...)` / `assert_rtv_allowed(...)`：已资本化、active 安装、未关闭工单/案件。

#### 13.9.4 验收

```
python -m meta.tools.sync_schema --check --against snapshot
python d:\filework\test.py --file meta/tests/test_asset_lifecycle_service.py
python d:\filework\test.py --file meta/tests/test_maintenance_case_executors.py
# case.yaml category 变更回归（实际文件名以 Glob meta/tests/test_case*.py 为准）
```

任务清单见 [tasks-asset-p0-8a-lifecycle-service-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/tasks-asset-p0-8a-lifecycle-service-2026-11-23.md)（已同步为 v2）。

**验收结果（2026-11-23）**：snapshot 检查 0 漂移；`test_asset_lifecycle_service` 26 passed；
`case_kernel` 27 / `case_service_grc` 15 / `case_overdue` 6 / `maintenance_case_executors` 8 / `receipt_service` 35 全通过。
主库 v359 已 rollout（migrate + verify + 幂等复跑 PASS）。

### 13.10 P0-8a 收口方案（2026-11-23 二次审视，A/B/C/D 四组）

> 定位：T1–T7 已让服务「可跑通」，本节把剩余缺口收敛为可执行、可验收的收口项。
> 原则不变：YAML 是字段/枚举/索引唯一真源；`asset_lifecycle_service` 是 3 表唯一写入方；
> 状态是投影，只能由事实派生（§13.9.1 S1–S8）。

#### 13.10.1 二次审视新发现（R1–R6）

| # | 发现 | 影响 | 归属 |
|---|---|---|---|
| R1 | `lifecycle_status` 在 install / dismantle / commission / retire 四处各自硬写目标值 | 同一状态有 4 个推导入口，改动易漏；与「状态=投影」冲突 | A3/A4 |
| R2 | `_param()` 恒传 `dims={}`，org/item_group 级参数配置静默失效 | 多维参数可用但永不命中（`_matches` 对「行声明维度而调用方未提供」判不命中） | A2 |
| R3 | `equipment` / `equipment_installations` 物理表无 `tenant_id` | 多租户隔离口径未确认（现有表即无，非本次引入） | 记录待决 |
| R4 | 库存水位（`delivery_lines.asset_card_status`）从未回写 | 上游无法感知建卡进度，重复触发/漏建无信号 | A1 |
| R5 | `readonly_always` 只在 update 分支生效，create 不拦截 | 新建时可直接传 `lifecycle_status=IN_SERVICE`，绕过服务 | B |
| R6 | `asset.ledger.creation_timing` 只被 `create_from_receipt` 读取，领用/安装路径未接入 | 「建卡时点」参数实际只覆盖 1/3 场景 | A5 |

#### 13.10.2 A 组：单一事实收口（服务内可独立完成）

**A1 水位回写**（`delivery_lines.asset_card_status`，枚举见 `meta/schemas/delivery_line.yaml:150-185`：PENDING `is_initial` / CREATED / SKIPPED / FAILED）

- `create_from_receipt` 结束前按来源行批量 `ds.update('delivery_lines', line_id, {'asset_card_status': ...})`：
  实际建卡（含幂等命中）→ `CREATED`；因时点/条件跳过 → `SKIPPED`；异常 → 由调用方 `FAILED`（服务不吞异常后写失败态，避免事务回滚）。
- 只回写 `charge_basis='ASSET'` 且 `reversal_of_line_id IS NULL` 的行，与建卡筛选口径同源。

**A2 参数维度**（对齐 `meta/services/control_parameter_service.py:218-227` 的 `_matches` 语义）

- `_param(code, *, org_id=None, item_group_id=None)`：dims 只放非空值；`item_group_id` 由 `items.item_group_id` 反查
  （`equipment` 只有 `item_id`/`org_id`，无 `item_group_id`），反查走 `ds.query` 跨域只读。
- 调用点：建卡（org_id 来自收货单/库存事务）、资本化阈值判定（org_id）、低值判定。
- 注意语义：值行声明了某维度而调用方未提供 ⇒ **不命中并回落默认值**，不是「通配命中」。因此「维度未提供」与「维度为空」必须区分，禁止用 `None` 填 dims。

**A3/A4 状态集中派生**（`_derive_lifecycle(eq)` 唯一推导入口）

优先级从高到低，命中即返回：

| 顺序 | 事实 | 派生 `lifecycle_status` |
|---|---|---|
| 1 | `retired_at` 非空且 `scrapped` 事实成立 | `SCRAPPED` |
| 2 | `retired_at` 非空 | `RETIRED` |
| 3 | 存在安装记录 `commissioned_at` 非空 | `IN_SERVICE` |
| 4 | 存在安装记录 `dismantled_at IS NULL` | `INSTALLED` |
| 5 | 已建卡（来源锚点任一非空） | `IN_STOCK` |
| 6 | 其余 | `DRAFT` |

- install / dismantle / commission / retire 全部改为：先写事实行 → `_derive_lifecycle()` → `_transition(当前值, 派生值)` 校验后写 1 列。
- 资本化/CAPITALIZED 是**财务事实**，不进本派生（不改变实物状态）。
- **待拍板 D1**：拆卸在用设备（`IN_SERVICE` 且无其他 active 安装）→ 派生为 `IN_STOCK`（推荐，拆卸≠退役，与 SAP/Oracle 口径一致）；
  若要强制「先退役再拆卸」，改为报错 `ASSET_DISMANTLE_REQUIRES_RETIRE`。影响 A3 第 3/4 条优先级。

**A5 建卡时点门禁**（`asset.ledger.creation_timing ∈ {receipt, inventory_issue, installation}`）

| 时点 | 收货路径 | 领用路径 | 安装路径 |
|---|---|---|---|
| `receipt`（默认） | 执行建卡 | 拒绝（已建卡） | 不建卡 |
| `inventory_issue` | 跳过并回写 `SKIPPED` | 执行建卡 | 不建卡 |
| `installation` | 跳过并回写 `SKIPPED` | 跳过 | `install()` 首次安装时建卡 |

- 参数只读一次并显式传入，禁止各方法各读一次（避免同单不同步）。
- 与 A1 联动：`SKIPPED` 必须带 `reason`（`CREATION_TIMING_MISMATCH`）。

**A6 资本化前置**

- `capitalize()` 前置：必须有 `commissioned_at`（无安装记录 → `ASSET_NOT_COMMISSIONED`）；
  且该安装记录 `commission_result` 的枚举 `category` ∈ {`pass`, `conditional`}（`FAIL` 拒绝，`ASSET_COMMISSION_FAILED`）。
- 日期基准仍按 `asset.capitalization.date_basis`，取 `commissioned_at`。

#### 13.10.3 B 组：只读字段创建口拦截（平台级，二选一）

| 方案 | 改动 | 影响面 | 结论 |
|---|---|---|---|
| **B1** 平台统一 | `meta/core/action_executor.py` 的 create 分支复用 `readonly_always` 过滤（与 update 同规则：剥离字段、保留默认值/NULL） | 所有声明 `readonly_always` 的对象 | 推荐；语义一致，但需全量回归 `test_action_executor*` + 各对象创建用例 |
| B2 域内守卫 | 仅 `asset_lifecycle_actions` 的建卡 handler 剥离只读字段 | 仅资产域 | 过渡可用；平台缺陷仍在，后续对象会复发 |

**待拍板 D2**：B1（推荐）或 B2。

#### 13.10.4 C 组：接线、动作与前端（T8–T12）

| 任务 | 内容 | 验收 |
|---|---|---|
| T8 | `equipment.yaml` 增 `action_runtime:`（建卡/安装/拆卸/投运/资本化/冲销/退役），handler 落 `meta/services/asset_lifecycle_actions.py`；模式对齐 `meta/schemas/receipt.yaml:1029-1047` | schema 声明门禁 0 错误；动作可被 `bo_framework` 解析（**已完成 2026-11-23**：8 个 action_ref，`platform_check --actions` 0 问题，声明门禁测试 8+8 passed） |
| T9 | `meta/tests/test_asset_spec_contract.py`：13 个只读字段 + 2 条唯一索引 + 动作声明 + 枚举 category | 新增测试通过（**已完成 2026-11-23**：6 passed） |
| T10 | 事件接线：`receipt.posted` 由「仅工单完工」改为全量 dispatch（`receipt_service.py:1554-1568` 扩展），新增 `meta/services/asset_card_handlers.py` 以 `register/dispatch` 模式订阅；无 `work_order_id` 时 no-op；红冲不回撤已建卡（写入本 spec） | 收货单过账后自动建卡；工单收货不重复建卡（**已完成 2026-11-23**：`_dispatch_receipt_posted` 统一出口；`test_asset_card_handlers` 9 passed，收货 35 + 红冲 11 + 无单 10 + 承诺 7 回归通过） |
| T11 | 领用链路：见 §13.11，出库扣减与建卡同事务（`InventoryPostingService.post` 在 asset 侧事务内调用） | 出库/序列/建卡三者要么全成要么全回滚（**已完成 2026-11-23**：P0-8b `inventory_issue_service.issue` 内 `_SameTxnDataSource` 折叠建卡事务，`test_inventory_issue_service` 24 passed） |
| T12 | 前端：设备台账菜单 + 生命周期按钮组 + 财务关联页签（`asset_financial_links`） | 浏览器验证通过 |
| T13 | v361 迁移（原编号 v360 已被 `action_confirmations` 占用）：`equipment_installations` 部分唯一索引 `uk_install_active(equipment_id) WHERE dismantled_at IS NULL`；历史 `lifecycle_status` 按 `_derive_lifecycle` 回填 | 副本试跑 → 主库；verify 含回填行数断言 |

#### 13.10.5 D 组：收尾

1. v361 副本试跑（migrate/verify/幂等/rollback）→ 主库（2026-11-23 已执行，回填 0 行）；
2. v359 `--rollback` 的 `DROP COLUMN` 分支实测（SQLite 版本相关）；
3. 20 条存量漂移（非资产域）归属其他会话，需协调后清理；
4. 全部验证通过并经用户授权后再 `git commit`（当前主库已改，未提交）。

#### 13.10.6 决策清单（编码前锁定）

| # | 决策 | 选项 | 建议 |
|---|---|---|---|
| D1 | 拆卸在用设备语义 | 转 `IN_STOCK` / 要求先退役 | 转 `IN_STOCK` |
| D2 | 只读创建口修复 | B1 平台统一 / B2 域内守卫 | B1 |
| D3 | 领用单据承载 | R-A 复用调整单 / **R-B 通用 `inventory_issue`** / R-C 仅保留接口 | R-B（见 §13.11.9） |

### 13.11 领料/领用单据业务流程与上下游调研（2026-11-23）

#### 13.11.1 结论先行

1. **平台没有「领料单」对象**。`docs/specs/p6c-serial-genealogy/spec.md:38` 明确「领料单据本体（不新建 `material_issue` 对象）」；
   `:58` 记为「本系统没有领料单，完工单补录是唯一可行点——模型缺口」。`requisition` 是采购申请，`service_request` 是服务型需求单，均非领料执行单。
2. **`ISSUE_TO_ASSET` 只有消费方、没有生产方**。全仓仅 `v357__asset_p0_parameters_seed.py`（种子）与
   `asset_lifecycle_service.create_from_inventory_issue`（消费）引用；没有任何单据/服务会写入该类型库存事务。
   ⇒ 领用建卡链路目前**无法从业务入口触发**。
3. **RTV 并非空白**：平台已有「采购退货」载体——`receipt.create_vendor_return`
   （`meta/services/receipt_actions.py`）生成 `RETURN_PO` 采购订单 + 退货出库草稿，移动类型 `RETURN_TO_VENDOR`（v227/v355）。
   资产 RTV 应**复用采购退货单**，不要新造 `return_to_vendor` 对象；`assert_rtv_allowed` 作为前置守卫接在该动作之前。

#### 13.11.2 现有库存出入库链路（单一口径）

| 链路 | 触发单据 | 写入方法 | 移动类型 | 写库存事务 |
|---|---|---|---|---|
| 采购收货 | `receipt` 过账 | `receipt_service` → `InventoryPostingService.post` | `RCV_PO` / `RCV_TO` | 是 |
| 工单投料 | `work_order` 完工/组件 | `inventory_reservation_service.fulfill_work_order_components`（核销预留）+ `serial_number_service._consume_component`（序列 `IN_STORES→ISSUED`） | 无（仅 `serial_transactions.txn_type='issue'`） | **否** |
| 对外发运 | `shipment` 确认 | `shipment_service._post_issue_inventory` → `InventoryPostingService.post` | `ISSUE_TO_SHIP` / 退货 `RETURN_IN` | 是 |
| 库存调整/盘点/寄售消耗 | `inventory_adjustment` / `inventory_count` / 寄售消耗 | `InventoryPostingService.post` | `qty_decrease` / `scrap` / `CONSIGN_CONSUME` | 是 |
| **内部领用转资产** | **无** | **无** | `ISSUE_TO_ASSET`（已种子） | **否** |

唯一写入口 `InventoryPostingService.post(entries, source)`（`meta/services/inventory_posting_service.py:108-199`）契约：

- 必填 `source.source_doc_type` / `source_doc_id` / `source.source_event_key`；每条 entry 必填 `source_line_id`；
- 幂等键 `(source_event_key, source_line_id)`；同一 `entry` 重复过账返回 `existing`；
- 同步 UPSERT `inventory_balances`（数量 + 最早入库日），禁止绕过该服务直接改余额；
- 返回 `{created, existing, transactions, skipped}`；开关关闭时显式 `skipped=True`（调用方必须处理，不得当作成功）。

#### 13.11.3 领用链路的上下游

```
上游入库（期初 OPENING / 采购收货 RCV_PO / 调拨 RCV_TO / 工单入库 RCV_WO）
        ↓ 形成 inventory_balances + 可选 inventory_reservations
领用申请（可选：service_request / requisition 作为需求层，不产生库存事务）
        ↓
领用出库单（缺失）→ InventoryPostingService.post(ISSUE_TO_ASSET, direction=out)
        ↓ 扣减余额；序列 usage_status IN_STORES → ISSUED（serial_transactions）
资产建卡（asset_lifecycle_service.create_from_inventory_issue，幂等键 source_inventory_txn_id + card_seq）
        ↓
安装 → 投运 → 资本化（asset_financial_links）→ 退役 / 采购退货（RTV）
```

- **上游事实源**：`inventory_transactions`（出库事实）、`inventory_balances`（余额投影，只由过账服务更新）、
  `serial_transactions`（序列事实）。资产服务只读这三者的既有事实，不自行扣减。
- **下游**：`equipment` / `equipment_installations` / `asset_financial_links`；事件 `asset.registered` 等（7 个）。
- **禁止**：资产服务直接改 `inventory_balances`；领用单据直接写 `equipment`。

#### 13.11.4 关键字段契约（已核实）

| 表 | 字段 | 说明 |
|---|---|---|
| `inventory_transactions` | `transaction_type_id` / `direction` / `item_id` / `qty` / `base_qty` / `org_id` / `location_id` / `source_doc_type` / `source_doc_id` / `source_line_id` / `source_event_key` / `reversal_of_transaction_id` | 无 `serial_id` 列；序列关系走 `serial_transactions` |
| `work_order_components` | `qty_required` / `qty_issued` / `qty_returned` / `issue_unit_cost` / `issue_cost_amount` | `qty_issued` 目前无写入方（模型预留） |
| `delivery_lines` | `asset_card_status`（`PENDING` is_initial / `CREATED` / `SKIPPED` / `FAILED`）、`charge_basis='ASSET'` | 建卡水位，A1 负责回写 |

#### 13.11.5 领用单据承载方案（对应 D3）

| 方案 | 做法 | 优点 | 代价 |
|---|---|---|---|
| **R-A** 复用库存调整单 | `inventory_adjustment` 增 `reason_code='asset_issue'` + 过账类型 `ISSUE_TO_ASSET` | 零新对象、最快打通 | 语义借用调整单；序列/多行建卡表达弱 |
| **R-B** 新增 `inventory_issue`（头+行，通用出库单；原称 `asset_issue`） | 声明式 `action_runtime: issue` → `InventoryPostingService.post` → `create_from_inventory_issue`，同事务；行含 `item_id/serial_id/qty/charge_basis` | 语义干净、可审批、天然支持序列逐件建卡；一个对象覆盖生产/资产/费用/项目四类领用 | 新增 2 表 + 1 迁移 + 动作声明 + 测试（见 §13.11.9） |
| **R-C** P0 不实现 | 仅保留 `create_from_inventory_issue` + `assert_rtv_allowed` 接口，文档标注「待领料单落地」 | 成本最低 | 领用建卡无入口，P0 只覆盖「收货直建卡」 |

**建议**：D3 选 R-B，但对象须按 §13.11.9 做成通用 `inventory_issue`（`issue_type` 枚举），不要造 `asset_issue` 专用对象；若排期紧张，先 R-A 打通端到端并标注「P1 升级 R-B」。

#### 13.11.6 对既有方案的修正

1. §13.7/§13.8 中「RTV 需新建对象」的判断作废，改为「复用采购退货单（`RETURN_PO` + `RETURN_TO_VENDOR`）」。
2. T11 的口径改为「领用出库与建卡同事务」，并明确由领用单据（R-A/R-B）作为 `source_doc_type`，事件键 `asset_issue:{id}`。
3. `work_order_components.qty_issued` 无写入方 → 工单投料与库存出库当前**未打通**，不属于 P0-8a 范围，单列 P1 待办。

#### 13.11.7 头部产品领料出库对象对标（2026-11-23，支撑 D3）

| 产品 | 领料/出库对象 | 是否独立单据 | 资产化路径 | 凭证与单据关系 |
|---|---|---|---|---|
| **SAP S/4HANA** | 物料凭证（Material Document）+ 预留（Reservation）；MIGO 按移动类型过账：`261` 生产订单发料、`201` 成本中心领用、`241` **库存转固定资产**、`281` 网络/项目领用、`601` 交货出库 | **无独立「领料单」对象**；业务依据 = 生产订单组件需求 / 预留 | `241` 直接把库存转为固定资产（资产/在建工程），资产主数据由 FI-AA 承接 | 物料凭证是唯一库存事实；业务单据只提供依据 |
| **Oracle Fusion** | Inventory Transaction，事务类型：`Miscellaneous Issue`、`Subinventory Transfer`、`Interorganization Transfer`、`Project Transfer`、工单发料 | **无独立领料单**；`Miscellaneous Issue` = 无来源单据的手工出库，可指向个人/项目 | 由「子库存类型 asset / expense」+ 物料成本配置决定；资产→费用子库存转移即消耗 | 事务即凭证；来源单据（工单/调拨/项目）驱动事务 |
| **NetSuite** | `Work Order Issue`（独立记录，挂装配件与工单）、`Inventory Adjustment`（负数量）、`Item Fulfillment` | 有独立「工单发料」对象 | 无原生资产建卡；资本化靠科目映射/调整 | 记录驱动库存与总账 |
| **金蝶云星空** | 生产领料申请单 → 生产领料单 → **领料出库单**；`其他出库单` 兜底非生产领用 | **有**，申请/业务/出库三层分离 | 领料出库单可生成资产卡片 | 出库单是库存事实；申请单只是需求 |
| **用友 U8/U9** | 领料申请单 → **材料出库单**（生产领用）；`其他出库单`（备件/服务领用）；物资需求申请 | **有** | **材料出库单可直接生成设备卡片** | 出库单驱动库存；设备卡片由出库单生成 |

四家共同模式：

1. **三层分离**：需求层（申请单/工单组件/预留）→ 执行层（领料出库单/物料凭证）→ 凭证层（库存事务）→ 资产层（资产卡片）。**没有一家由「申请单」直接写库存或写资产**。
2. **移动类型/事务类型是语义开关**：SAP `241` vs `261/201`；Oracle asset/expense 子库存；我们的 `ISSUE_TO_ASSET` 与 `ISSUE_TO_SHIP` 同构，设计方向正确。
3. **资本化判定在库存层或资产层**，不在申请层：SAP `241` 直接转固，Oracle 按子库存类型判定，用友由出库单生成卡片。
4. **序列/批次在执行层绑定**：SAP 发货时录序列号、Oracle 事务级序列、金蝶辅助属性/库存状态；对应我们的 `document_serial_links` + `serial_transactions`。

**对 D3 的结论**：

- **支持 R-B（新增 `asset_issue` 头+行）**：其定位等价于金蝶「领料出库单」/用友「材料出库单（可生成设备卡片）」，与四家「执行层独立单据」一致。
- **不建议 R-A（复用库存调整单）**：头部产品均把「业务出库」与「调整/盘盈亏」分对象（SAP `201/261` vs `309/701`；Oracle Miscellaneous Issue vs Cycle Count Adjustment；金蝶 `其他出库单` vs `盘亏单`）。用调整单承载领用会污染审计语义。
- **R-C 仅在 P0 范围裁剪时可选**，且必须明确「领用建卡无业务入口」。

`asset_issue` 最小对象集（对标后收敛）：

| 层 | 字段 |
|---|---|
| 头 | `issue_no` / `issue_date` / `org_id` / `location_id`（默认发料库位）/ `issue_type` / `source_doc_type`+`source_doc_id`（work_order / service_request / 空）/ `requested_by` / `approved_by` / `status`（draft → submitted → approved → issued，可 cancelled）/ `asset_class` / `remark` |
| 行 | `line_no` / `item_id` / `uom_id` / `qty` / `batch_id` / `from_location_id` / `unit_cost` / `project_id`+`project_task_id`（库存段）/ `line_status`；序列件逐件一行或走 `document_serial_links(doc_type='asset_issue')` |
| 动作 | `submit` / `approve` / `issue`（写 `ISSUE_TO_ASSET` + 序列 `IN_STORES→ISSUED` + 建卡，同事务）/ `cancel` / `reverse`（红冲不删卡，走资产退役/冲销） |

时序：`create_from_work_order`（P1 工单投料打通后）→ `submit` → `approve` → `issue` →
`InventoryPostingService.post(source_doc_type='asset_issue', source_event_key='asset_issue:{id}')` →
`create_from_inventory_issue`（幂等键 `source_inventory_txn_id + card_seq`）→ 事件 `asset.registered`。

#### 13.11.8 为什么 requisition 不能承担出库执行（单一事实视角）

**结论：requisition 可作「需求」复用，不能作「执行」复用。**

证据：

- `meta/schemas/requisition.yaml:5-19`：定位为「承诺型需求单……只表达要什么、多少、何时、送到哪，**不预判载体**」；① 不设 `requisition_type`，内外/采购/调拨/自制均由 sourcing 求值派生。
- `meta/schemas/requisition_line.yaml:15-16`：「行不携带价格」「`fulfilled_qty` 由执行单据派生（M2+），本里程碑不落列」——执行量在设计上就是**派生事实**，不属于需求行。
- `requisition_line` 仅有需求侧字段：`qty` / `need_date` / `expected_charge_basis` / `asset_category_code` / `cost_center_id`；**无** `from_location_id`、批次、序列、库存状态；状态机 `draft→submitted→approved→closed` 不含 `issued`。

三条单一事实理由：

1. **事实类型冲突**：requisition 已拥有「需求量」事实。若它再写出库，「已领量」会同时来自 `requisition_line` 与 `inventory_transactions`，形成两个写入口，直接违反「一个事实一个写入口」。
2. **列语义污染**：内部领用需要发料库位/批次/序列，采购申请永远用不上；长在同一张表上会产生大面积 NULL 多态列。这也与 `demand_allocation.yaml:9-13` 把成本归属下沉到分配行的设计相反。
3. **生命周期错位**：需求 approved 后可能走采购、调拨、自制、内部领用四条载体，执行态各不相同；塞进一个状态机会被迫引入 `partially_issued` 之类与载体无关的伪状态。

正确分层（现有对象已支撑大半）：

```
需求事实  requisition_line.qty / expected_charge_basis / asset_category_code
   ↓
分配事实  demand_allocation（charge_basis ∈ inventory/project/expense/asset；target_bo 需增出库单）
   ↓
出库事实  inventory_issue → inventory_transactions（唯一库存写入口）
   ↓
资产事实  equipment（仅 charge_basis=asset 分支）
```

`demand_allocation` 已具备 `charge_basis` 四值（`inventory/project/expense/asset`）与 `asset_category_code`，
说明平台本来就按「成本归属」而不是「单据类型」来区分场景——这正是不能只为资产造对象的依据。

#### 13.11.9 修正 D3：不是 `asset_issue`，而是通用 `inventory_issue`

原 R-B 命名过窄。按元数据驱动，应「一个出库单 + 两个枚举」覆盖全部领料（同 SAP 一个 MIGO + 移动类型、Oracle 一个 Inventory Transaction + 事务类型）：

| 层 | 字段 |
|---|---|
| 头 | `issue_no` / `issue_date` / `org_id` / `location_id` / `issue_type` / `source_doc_type`+`source_doc_id` / `requested_by` / `approved_by` / `status` |
| 行 | `line_no` / `item_id` / `uom_id` / `qty` / `from_location_id` / `batch_id` / `unit_cost` / `charge_basis`（继承分配行）/ `asset_category_code` / `project_id`+`project_task_id` / `cost_center_id` / `line_status` |

`issue_type × charge_basis → 移动类型` 映射（元数据配置，不在代码里 if/else）：

| issue_type | charge_basis | 移动类型 | 下游 |
|---|---|---|---|
| `production_issue` | inventory | `ISSUE_TO_WO`（新增，≈SAP 261） | `work_order_component.qty_issued`（P1） |
| `asset_issue` | asset | `ISSUE_TO_ASSET`（已有，≈SAP 241） | 资产建卡（本切片） |
| `expense_issue` | expense | `ISSUE_TO_COST_CENTER`（新增，≈SAP 201） | 部门/成本中心费用 |
| `project_issue` | project | `ISSUE_TO_PROJECT`（新增，≈SAP 281） | 项目成本 |
| `other_issue` | 任一 | 按配置 | 按配置 |

- **资产化只是 `charge_basis='asset'` 的一个分支**，不单独成对象；未来新增场景 = 加一个枚举值 + 一行移动类型配置，**不加表**。
- `demand_allocation.target_bo` 枚举需增 `inventory_issue`（现为 purchase_order / receipt / transfer_order / work_order / sales_order）；
  `demand_bo` 若接工单投料需增 `work_order_component`。
- P0 可以只实现 `asset_issue` 这一支，但对象与映射必须是通用的，避免二次改名。

### 13.12 `inventory_issue` 实现方案（对象模型 / 上下游 / 逆向异常）

> 状态：**已实现（2026-11-23，P0-8b）**。实现与验收记录见
> [spec-asset-p0-8b-inventory-issue-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-p0-8b-inventory-issue-2026-11-23.md)
> 与 [tasks-asset-p0-8b-inventory-issue-2026-11-23.md](file:///d:/filework/excel-to-diagram/docs/specs/tasks-asset-p0-8b-inventory-issue-2026-11-23.md)；
> 迁移 v362（建表/种子）+ v363（doc_flow 边规则），`test_inventory_issue_service` 24 passed。
> 原则不变：YAML 声明唯一真源；库存事实只由
> `InventoryPostingService` 写；`inventory_issue` 只写自己的头/行与分配指向，不直写余额。

#### 13.12.1 对象与声明骨架

| 对象 | 表 | 定位 |
|---|---|---|
| `inventory_issue` | `inventory_issues` | 领料出库单头（业务单据、执行载体） |
| `inventory_issue_line` | `inventory_issue_lines` | 出库行，挂需求分配与成本归属 |

头 YAML 必填声明（缺一即加载期/lint 失败）：

```yaml
document:
  number_field: issue_no
  business_date_field: issue_date
  state_field: status
  line_object: inventory_issue_line
  line_parent_field: inventory_issue_id
  line_sequence_field: line_no
  version_field: version
  reversal_profile: inventory_issue     # 需同时登记 meta/core/reversal_profiles.py
aspects: [audit_aspect, document_type_aspect]
org_scope: {mode: direct, field: org_id, write_check: true}
numbering: {no_field: issue_no, date_field: issue_date, type_table: type_definitions}
approval: {table: inventory_issues, amount_fields: [], title_field: issue_no, app_id: inventory}
```

字段口径：

| 层 | 字段 | 说明 |
|---|---|---|
| 头 | `issue_no`（业务键、不可改）/ `issue_date` / `document_type_id` / `org_id` / `location_id`（默认发料库位）/ `issue_type` / `source_doc_type`+`source_doc_id` / `requested_by` / `approved_by` / `status` / `closed_at` / `reversal_of_issue_id` / `version` | `issue_type` 枚举：`production_issue` / `asset_issue` / `expense_issue` / `project_issue` / `other_issue` |
| 行 | `issue_id` / `line_no` / `item_id` / `uom_id` / `qty` / `from_location_id` / `batch_id` / `unit_cost` / `charge_basis` / `asset_category_code` / `project_id` / `project_task_id` / `cost_center_id` / `line_status` / `issued_qty` | `charge_basis` 复用 `demand_allocation` 四值；序列不落行，走 `document_serial_links` |
| 状态 | `status`：`draft`(is_initial) → `submitted` → `approved` → `issued` → `closed`；`cancelled` / `reversed` 为 `category: inactive` | 终态由 `category` 判定，禁止用值名硬编码判断 |

索引与唯一约束：

- `uk_inventory_issue_no(issue_no)`；
- `uk_inventory_issue_source(source_doc_type, source_doc_id)`（同一业务单据只允许一张出库单）；
- `uk_inventory_issue_line(issue_id, line_no)`；
- `idx_inventory_issue_status(status)`、`idx_inventory_issue_line_issue(issue_id)`。

#### 13.12.2 对象模型关系规则

| 关系 | 基数 | 写入口 | 规则 |
|---|---|---|---|
| `inventory_issue` → `inventory_issue_line` | 1:N（composition） | 本对象服务 | `document.line_object` 声明；`issued` 后禁止增删行；`draft` 才可 cascade delete |
| `inventory_issue_line` → `item` / `uom` / `location` / `batch` | N:1 | 引用 | `item.item_type='service'` 的行拒绝；库位必须属本 `org_id` |
| `demand_allocation` → `inventory_issue_line` | N:1（pegging） | 转单服务回写 | `target_bo='inventory_issue'`、`target_id`、`target_line_id`；active 合计 ≤ 需求行 qty（沿用 `purchase_order_guard_service` 不变量） |
| `inventory_issue_line` → `inventory_transactions` | 1:N（派生，无 FK 写） | `InventoryPostingService.post` | 事务带 `source_doc_type='inventory_issue'`、`source_line_id`、`source_event_key='inventory_issue:{id}'`；幂等键 `(source_event_key, source_line_id)` |
| `inventory_issue_line` → `document_serial_links` | 1:N | 序列服务 | `doc_type='inventory_issue'`；序列件要求 `qty == 链接数` |
| `inventory_issue_line` → `equipment` | 1:N（仅 asset 分支） | 资产服务 | `equipment.source_inventory_txn_id` 指事务；唯一索引 `(source_inventory_txn_id, card_seq)` |
| `work_order_component` → `inventory_issue_line` | 1:N（P1） | 转单服务 | 来源单据 `work_order`；回写 `qty_issued` 为派生值 |
| `inventory_issue` → `doc_flow_edges` | 1:N | `attach_edge` | 规则：`allocation_to_issue_line`、`issue_line_to_inventory_txn`、`issue_line_to_asset_card` |

跨对象不变量（服务层守卫，`inventory_issue_guard_service`）：

1. 分配已被其他载体占用（`purchase_order` / `receipt` / `transfer_order` / `work_order` / `sales_order` / `inventory_issue` 且已有 `target_id`）⇒ 拒绝重复转换；需同步把 `inventory_issue` 加入
   `transfer_order_from_allocation.py:46` 的 `_PEGGED_TARGET_BOS`。
2. 行 `issued_qty ≤ qty`；单据累计 ≤ 分配量。
3. 序列件必须逐件指定序列（`document_serial_links`），且序列 `usage_status='IN_STORES'`。
4. `charge_basis='asset'` 时 `asset_category_code` 必填；`project` 时 `project_id` 必填；`expense` 时 `cost_center_id` 必填（沿用 `demand_allocation` 联动规则）。
5. 组织/库位/批次三者同组织；发料库位必须启用 `inventory` 职能。

#### 13.12.3 上下游流程（状态机 + 时序）

```
需求(requisition approved) ─┐
工单组件(work_order, P1)  ──┼─→ demand_allocation(active) ─→ create_from_allocation ─→ draft
服务请求(service_request) ──┘                                                        │ submit
                                                                                    submitted
                                                                                        │ approve
                                                                                     approved
                                                                                        │ issue（单事务）
        ┌───────────────────────────────────────────────────────────────────────────────┘
        ▼
  InventoryPostingService.post(ISSUE_TO_*) ─→ 序列 IN_STORES→ISSUED ─→ 行 issued_qty / 头 issued
        │                                                    │
        │                                                    └─（asset 分支）create_from_inventory_issue
        ▼
  demand_allocation 消耗回写 + doc_flow_edges + 事件 inventory.issued / asset.registered
        │
        ▼
     close（下游完成）        或        reverse（红字单）
```

动作与副作用（`action_runtime:` 声明，handler 落 `meta/services/inventory_issue_actions.py`）：

| 动作 | 前置 | 写入事实 | 事件 |
|---|---|---|---|
| `create_from_allocation` | 分配 `status='active'` 且未挂其他载体 | 头+行；分配改指；`attach_edge` | — |
| `submit` | `draft`、行非空、数量/序列/库位齐全 | `submitted`（取号在事务外） | — |
| `approve` | `submitted`、审批通过 | `approved` | — |
| `issue` | `approved`、库存足够、序列在库 | 库存事务 + 序列 + 行/头状态 + 分配消耗 + 建卡（asset） | `inventory.issued`、`asset.registered` |
| `close` | `issued`、下游完成（asset 分支要求卡已建） | `closed` | — |
| `cancel` | `draft/submitted/approved` 且无库存事实 | `cancelled`；分配解除指向（`target_bo/target_id` 清空，仍 active） | — |
| `reverse` | `issued`、`close_guard` 通过、原因必填 | 红字单 + REVERSAL 事务 + 序列回退 + 分配反向边 | `inventory.issue_reversed` |

`issue` 的原子性：取号、建红字号一律在事务外；`post` / 序列 / 建卡 / 分配回写全部在
`with ds.transaction():` 内，任一失败整体回滚，`source_event_key` 保证重试幂等。

#### 13.12.4 逆向与异常处理（四层）

| 层 | 场景 | 处理 | 结果 |
|---|---|---|---|
| L1 单据层 | 提交/审批阶段发现错误 | `cancel` 或退回修订 | 无库存事实，分配可重新挂载 |
| L2 过账层 | `issue` 时库存不足 / 序列状态不符 / 库位越权 | 抛业务错误，整事务回滚 | 单据保持 `approved`，可修数据后重试 |
| L3 业务反悔 | 已 `issued` 需要撤销 | `reverse` 生成红字单 | 原单 `reversed`；原事务保留，写 REVERSAL；序列回 `IN_STORES` |
| L4 数据修复 | 已过账但无事务 / 有事务无卡 / 卡重复 | 幂等重放 `issue`，或运行对账断言 | 以事务与卡的双向锚点为唯一判据 |

错误码（对前端可直接展示）：

| 错误码 | 触发 |
|---|---|
| `ISSUE_QTY_EXCEEDS_ALLOCATION` | 行/单据累计超过分配量 |
| `ISSUE_SERIAL_NOT_IN_STORES` | 序列不在库或已被占用 |
| `ISSUE_SERIAL_QTY_MISMATCH` | 序列件数量与链接数不一致 |
| `ISSUE_LOCATION_ORG_MISMATCH` | 库位/批次不属单据组织 |
| `ISSUE_CHARGE_BASIS_INCOMPLETE` | `asset/project/expense` 缺少对应归属字段 |
| `ISSUE_INSUFFICIENT_ONHAND` | 过账服务报库存不足 |
| `ISSUE_NOT_REVERSIBLE` | 卡片已安装/已资本化（见下方矩阵） |
| `ISSUE_ALREADY_ISSUED` | 重复 `issue`（幂等返回原结果，不报错） |

**逆向前置矩阵（`close_guard` 的资产侧实现）**：

| 资产卡状态 | 出库单能否反向 | 正确顺序 |
|---|---|---|
| 卡在库（`IN_STOCK`） | 是 | 红字单 + 卡置 `RETIRED`（不删卡） |
| 已安装（`INSTALLED`） | 否 | 先 `dismantle` → 再反向 |
| 已投运（`IN_SERVICE`） | 否 | `dismantle` → 反向 |
| 已资本化 | 否 | `reverse_capitalization` → `dismantle` → 反向 |
| 已退役 | 是 | 仅红字库存，卡保持 `RETIRED` 审计 |

冲销档位登记（两处，缺一 lint 失败）：

```python
# meta/core/reversal_profiles.py
'inventory_issue': {
    'mode': MODE_RED_REVERSE,          # 红字单 + 原单 red_reverse
    'commitment': 'release_remaining', # 未执行分配释放
    'close_guard': True,
    'reason_required': True,
    'edges': ({'rule_id': 'issue_line_to_inventory_txn',
               'source_bo': 'inventory_issue_line'},),
}
```

```yaml
# meta/schemas/inventory_issue.yaml
doc_effect:
  posting:
    event_key: "inventory_issue:{id}:issue"
    primitives: [inventory_issue]
  faces:
    - id: inventory
      primitive: inventory_reverse_by_event
      args: {event_key: "{posting.event_key}", new_event_key: "inventory_issue:{id}:reverse", ...}
      on_missing: skip
    - id: serial
      primitive: serial_reverse_completion
      args: {issue_id: "{id}"}
      on_missing: skip
    - id: doc_flow
      primitive: edge_compensate_by_source
      args: {source_bo: inventory_issue_line, rule_ids: [issue_line_to_inventory_txn], source_ids: "{reversal.doc.line_ids}", ref: "{reversal.doc.id}"}
      on_missing: skip
```

`meta/seeds/reverse_policy.yaml` 增一行（`mode: reverse`、`bo: inventory_issue`、`txn_type: REVERSAL`、`direction` 取反、`reason.required: true`、`single_source: true`、`consistency: [item_id, uom_id]`）。

#### 13.12.5 实施任务（P0-8b，D3 通过后执行）

| # | 任务 | 产物 | 验收 |
|---|---|---|---|
| B1 | 声明层 | `meta/schemas/inventory_issue.yaml` / `inventory_issue_line.yaml`；`demand_allocation.target_bo` 增 `inventory_issue` | `lint_metamodel` 0 错误；reversal_profile 登记校验通过 |
| B2 | 迁移 v361 | 建表由 SchemaGenerator 生成；`type_definitions`(ISSUE_STD) + `number_sequences` + `ISSUE_TO_WO/ISSUE_TO_COST_CENTER/ISSUE_TO_PROJECT` 种子 + `inventory.issued` 事件名 | 副本试跑 → 主库；`--verify` 幂等 |
| B3 | 服务层 | `meta/services/inventory_issue_service.py`（状态机/守卫/过账编排/建卡编排） | 单测：状态机 6 态、超分配、序列、回滚 |
| B4 | 动作层 | `meta/services/inventory_issue_actions.py` + yaml `action_runtime:` 7 个动作 | BO 框架可解析，权限/审计声明齐全 |
| B5 | 分配接入 | `meta/services/inventory_issue_from_allocation.py`（镜像 `transfer_order_from_allocation.py`） | 分配改指 + `attach_edge` + 幂等 |
| B6 | 资产分支 | `issue` 事务内调 `asset_lifecycle_service.create_from_inventory_issue` | 出库/序列/卡同事务回滚验证 |
| B7 | 逆向 | reversal_profile + `doc_effect.faces` + reverse_action | 红字单、序列回退、卡状态矩阵全部覆盖 |
| B8 | 前端 | 出库单列表/详情、`issue` 按钮、建卡结果提示 | 浏览器验证 |

命令统一：`python d:\filework\test.py --file meta/tests/test_inventory_issue_service.py` 等。

#### 13.12.6 验收口径

- schema 门禁 0 错误、snapshot 0 漂移；
- 端到端：`requisition approved → allocation → issue → 卡 IN_STOCK → 事件`；
- 逆向：`issue → reverse → 事务 REVERSAL + 序列回库 + 原单 reversed`；已资本化场景被正确拒绝；
- 幂等：`issue` 重复调用返回同一结果、不产生第二笔事务；
- 只读：`issued` 后行/头关键字段不可改（`readonly_always` + 状态守卫双保险）。



