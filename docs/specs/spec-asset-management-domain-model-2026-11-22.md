# 资产域统一模型细化：对象、关系、流程与业务逻辑（草案 v0.2）

> 版本 v0.2 · 2026-11-22 · 状态：**设计草案，待评审；不实施、不提交**
> v0.2 变更：① 落入头部产品横向研究的 M1–M14；② 复用平台现有 `location` / `item` / `serial_number` / `work_definition` / `resource` / `time_entry`，取消 4 张重复新表；③ 新增第 4 章「对象复用与归属」；④ 报修/故障事件改复用平台 `cases`，故障码改复用 `enum_type`；⑤ P0 新增 11 表 + 1 视图。
> 综合来源：
> - [Fusion 业务资产管理](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-operational-asset-management-2026-11-22.md)（Installed Base + Maintenance）
> - [SAP 业务资产管理](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-operational-asset-management-2026-11-22.md)（功能位置 + 设备 + 通知 + 订单）
> - [头部 EAM 横向研究](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)（Maximo / HxGN / IFS，M1–M14）
> - [Fusion 财务资产管理](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-deep-dive-2026-11-22.md)（FA 边界）
> - 平台现状：`meta/schemas/location.yaml` / `items.yaml` / `serial_number.yaml` / `org.yaml` / `resource.yaml` / `work_definition.yaml` / `work_order.yaml` / `time_entry.yaml` / `inspection_plan.yaml` / `service_request.yaml`
> - [不复用对象二次复核](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-reuse-second-review-2026-11-22.md)（service_request / task / hierarchies / item_group 维持不复用；item_structure / inspection_characteristic / transfer_order / 法人面 改判复用）
> - [Case / Measurement / Notification 复用复核](file:///d:/filework/excel-to-diagram/docs/specs/research-case-measurement-notification-reuse-2026-11-22.md)（报修/故障事件复用 `cases`；测量通用化为 `measurement_record`）
> - [P0 实现方案](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)（7 个切片、事务边界与幂等、6 条端到端推演、15 类失败模式）
> - [P0 八项决策](file:///d:/filework/excel-to-diagram/docs/specs/decision-asset-p0-2026-11-22.md)（R1–R8 头部对照与裁决）
> - [P0 字段级 Schema](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-p0-schema-2026-11-22.md)（11 表 + 1 视图 + 5 处扩展 + 种子）
> - [规则模型接线清单](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-rule-model-wiring-2026-11-22.md)（6 条 P0 门禁/默认/审批 + 2 条 P1；0 新表）
> 定位：把外部模型的差异收敛成**一套可落地的平台对象模型**，回答「建什么、复用什么、怎么连、按什么流程走、硬规则在哪」

---

## 0. 结论摘要（13 条设计决策）

| # | 决策 | 依据 |
|---|---|---|
| D1 | **不新建 `functional_location`**，复用现有 `location` 自引用树（site / warehouse / zone / bin）作为「位置/功能位置」唯一载体 | 平台已有位置树 + org + address + calendar + 树形 UI；再造第二棵树会形成同构维护负担 |
| D2 | 采用**双轴**：`location`（位置树，相对固定）+ `equipment`（可移动设备），用 `equipment_installation` 记录使用期 | SAP / Maximo / HxGN 均为双轴 |
| D3 | **设备位置变更 = 拆卸 + 安装**，不直接改位置字段；`equipment.current_location_id` 只是投影 | 保留「当时装在哪」的追溯 |
| D4 | `equipment` 与 `serial_number` 是**可空 1:1**；`equipment.item_id` 可空（设施/建筑无物料） | SAP 允许无物料设备；平台序列号强制挂物料 |
| D5 | 计量采用 **测量点 + 通用测量观测 `measurement_record`**，观测记 `value` 与 `logical_value`（M3） | 计数器回卷、更换表计后仍能累计；观测可跨域复用 |
| D6 | 保养复用 **`work_definition`（definition_kind=maintenance）** 作为任务清单模板，不新建 `maintenance_task_list` | `work_definition` 已有版本、工序 6 类工时、resource_group、资源要求 |
| D7 | 保养策略：`work_definition` → `maintenance_plan` → `maintenance_item` → `maintenance_forecast`；P1 再加可复用 `maintenance_program` | SAP 任务清单可复用；Fusion Forecast 适合调度器 |
| D8 | **报修与故障事件复用平台 `cases`**（`case_type` 驱动；`case_line` 记录受影响物；`case_action` 转工单）；投递复用 `notification_delivery` | `cases` 已有多态来源 + 责任方 + 闭环 + 时限 + 审批；不重建通知与事件表 |
| D9 | 工单**复用 `work_order`**（`order_type` 已含 maintenance），不新建第二张订单表 | 已有工序/组件/SLA/审批/项目挂载 |
| D10 | 状态沿用 5 态 + 时间戳：`New → In Progress → Waiting → Resolved → Closed`，另有 `Cancelled`；新增 `released_at` / `technically_completed_at` / `closed_at` | 时间戳表达 SAP REL/TECO/CLSD，避免再造状态机 |
| D11 | 释放是硬门禁：未释放不能领料/报工；技术完成（Resolved）后才允许关单 | SAP REL/TECO |
| D12 | 故障码复用 **`enum_type` / `enum_value`**（`parent_code` 表达 4 级）；故障事件落 `cases` + `case_lines`（M10） | `enum_value` 已支持层级枚举；`cases` 已有 root_cause / containment / reopen_count |
| D13 | 运营资产 ↔ 财务资产用 `asset_financial_link`（**有效期 + N:M**）；方案 A 仍走交接清单，不合并主数据 | Fusion N:M + 有效期；SAP N:1 不够用 |

---

## 1. 设计基线与取舍

### 1.1 五家模型差异（v0.2 补 Maximo / HxGN / IFS 列）

| 维度 | SAP | Fusion | Maximo | HxGN | IFS | 平台取舍 |
|---|---|---|---|---|---|---|
| 资产身份 | FL + Equipment | 单一 IB Asset | Location + Asset + System 视图 | 超类四类型 | 单表双类型 | **location 树 + equipment**（复用位置树） |
| 位置单值 | 设备同时点一个 FL | 层级 + 分配 | 一个 Location、一个 Parent | 一个位置 | 一个 Current Position | 安装使用期保证同时点单值 |
| 多父视图 | — | 逻辑层级 | System（位置多父） | System | — | P1 `asset_system` N:M，不改主树 |
| 层级深度约束 | 掩码 | 层级类型 | 位置层级校验 | 固定四类 | `Object Level` + `Serials Allowed` | `location.object_level` + `serials_allowed`（M1） |
| 任务清单 | Task List | Work Definition | Job Plan（可轮换） | PM 嵌套 | PM Program + 修订 | 复用 `work_definition`；P1 加 program/轮换 |
| 计数 | 测量点 + 凭证 | Meter Reading | Continuous / Gauge | 物理表 + 逻辑表 | Test Point + Measurement | 读数 + logical_value + rollover（M3） |
| 通知 | 独立通知 | 直接工单 | Service Request | Work Request | Fault Report | **复用平台 `cases`** |
| 工单状态 | CRTD/REL/TECO/CLSD | 少状态 | 10+ 状态 | 阶段 + 授权 | 阶段化可跳步 | 5 态 + 时间戳 |
| 多资产工单 | 支持 | 支持 | 支持 | 支持 | 支持 | `work_order_equipment`（M8） |
| 工时 | 确认 | 工序确认 | Labor | Labor | Assignment | **复用 `time_entry`** |
| 财务关联 | 设备资产字段 N:1 | IB↔FA N:M | 资产字段 | 资产字段 | 资产字段 | **N:M + 有效期** |

### 1.2 不做什么

- 不做折旧、账簿、分录、总账——仍归财务 FA 或外部系统。
- 不做 `functional_location` 新表、不做第二张 `maintenance_order`、不做第二套任务清单、不做第二套工时表。
- P0 不做：条件监控自动建单、保修索赔、线性资产、跨组织保养、成本资本化回写。

---

## 2. 领域划分与聚合边界

```
┌─ BC1 资产主数据 ──────────────────────────────────────────┐
│ location（复用；位置/功能位置树，site→zone→bin）             │
│ equipment（设备）── equipment_installation（使用期）        │
│   ├── equipment_bom_line（备件清单）                        │
│   ├── measuring_point ── measurement_document（读数）       │
│   └── equipment_attribute_values（扩展属性，P1）             │
│ 复用：item / serial_number / org / address / calendar       │
└───────────────────────────────────────────────────────────┘
                 ▲ equipment_id
┌─ BC2 维护执行 ────────────────────────────────────────────┐
│ work_definition（复用，definition_kind=maintenance）         │
│   ├─ work_definition_operation（复用）                      │
│   └─ work_definition_item_requirement（新增：备件需求模板）   │
│ maintenance_plan ── maintenance_item ── maintenance_forecast│
│ cases（复用）+ case_line / case_action（报修/故障事件）       │
│ work_order（复用，order_type=maintenance）                   │
│   ├── work_order_equipment（新增：多资产，M8）                │
│   ├── work_order_operation（复用，补 count point）           │
│   ├── work_order_component（复用）                           │
│   ├── resource_assignment（复用：派工）                       │
│   ├── time_entry（复用：实际工时）                            │
│   └── work_order_cost（只读投影）                            │
│ enum_type / enum_value（故障码 4 级，复用）                  │
│ 复用：resource / resource_group / employee / calendar / SLA  │
└───────────────────────────────────────────────────────────┘
                 ▲ equipment_id
┌─ BC3 财务衔接 ────────────────────────────────────────────┐
│ asset_financial_link（设备 × 外部资产 × 有效期）             │
│ asset_handoff / asset_handoff_line（方案 A，另文）           │
└───────────────────────────────────────────────────────────┘
```

**聚合规则**：

- `equipment` 聚合含安装、BOM、测量点定义；读数与工单不在聚合内（量大）。
- `maintenance_plan` 聚合含项目与预测；工单独立聚合，靠 `forecast_id` / `equipment_id` 关联。
- `work_order` 聚合含设备清单、工序、组件、派工、工时、成本投影；报修/故障由平台 `cases` 独立聚合，经 `case_actions` 与 `case_links` 引用工单。

---

## 3. 对象清单（v0.2）

| # | 对象 | 类型 | BC | 业务键 | 状态 | 说明 |
|---|---|---|---|---|---|---|
| 1 | `location` | **复用** | BC1 | `code` | Active / Inactive | 位置/功能位置树；补 `object_level` / `serials_allowed` |
| 2 | `equipment` | 新增 | BC1 | `equipment_no` | Registered / Installed / In Service / Retired / Scrapped | 设备主档；可无物料/序列 |
| 3 | `equipment_installation` | 新增 | BC1 | `equipment_id + installed_at` | Active / Ended | 使用期；同时点仅一条 active |
| 4 | `equipment_bom_line` | 新增 | BC1 | `equipment_id + item_id + valid_from` | Active / Expired | 实际装配（as-maintained）；标准 BOM/备件清单复用 `item_structure` |
| 5 | `measuring_point` | 新增 | BC1 | `object_type + object_id + code` | Active / Inactive | 测量点/计数器定义 |
| 6 | `measurement_record` | 新增 | BC1 | `subject_type + subject_id + observed_at` | Posted / Reversed | 通用测量观测；含 `characteristic_id` / `logical_value` / `is_rollover` |
| 7 | `work_definition` | **复用** | BC2 | `code + revision` | Draft / Active / Inactive | `definition_kind=maintenance`；替代任务清单 |
| 8 | `work_definition_operation` | **复用** | BC2 | `definition_id + seq` | — | 工序：6 类工时、resource_group |
| 9 | `work_definition_item_requirement` | 新增 | BC2 | `definition_id + operation_seq + item_id` | — | 备件需求模板（原 `task_list_component`） |
| 10 | `maintenance_plan` | 新增 | BC2 | `plan_code` | Draft / Active / Inactive | 计划头 |
| 11 | `maintenance_item` | 新增 | BC2 | `plan_id + seq` | Draft / Active / Ended | 计划任务行；周期/偏移/PM 类型 |
| 12 | `maintenance_forecast` | 新增 | BC2 | `item_id + due_at` | Planned / Converted / Skipped / Cancelled | 到期预测 |
| 13 | `cases` / `case_type` / `case_line` / `case_action` | **复用** | BC2 | `case_no` | draft / open / in_progress / resolved / closed / cancelled | 报修与故障事件；case_type 驱动来源、代码、动作、时限 |
| 14 | `notification_delivery` | **复用** | BC2 | `event_id + subscription_id + channel` | 投递状态机 | 通知投递账本（事件订阅） |
| 15 | `work_order` | **复用** | BC2 | `work_order_no` | 5 态 + Cancelled | 补设备/时间戳/重开字段 |
| 16 | `work_order_equipment` | 新增 | BC2 | `work_order_id + equipment_id` | — | 多资产工单（M8） |
| 17 | `work_order_operation` | **复用** | BC2 | `work_order_id + seq` | tasks 投影 | 补 count point / 计划工时 |
| 18 | `work_order_component` | **复用** | BC2 | `work_order_id + operation_seq + item_id` | — | 领料/退料 |
| 19 | `resource_assignment` | **复用** | BC2 | `operation_id + resource_id + planned_start` | — | 派工（原 M9 的 Assignment） |
| 20 | `time_entry` | **复用** | BC2 | `resource_id + work_date` | — | 实际工时（替代确认表） |
| 21 | `work_order_cost`（视图） | 新增 | BC2 | `work_order_id` | — | 物料+人工+外协+间接，只读 |
| 22 | `enum_type` / `enum_value` | **复用** | BC2 | `enum_type.code + value` | Active / Inactive | 故障/原因/措施码（4 级，`parent_code`） |
| 24 | `asset_financial_link` | 新增 | BC3 | `equipment_id + external_asset_id + valid_from` | Active / Ended | 运营 ↔ 财务 N:M + 有效期 |
| 25 | `asset_handoff` / `asset_handoff_line` | 已有设计 | BC3 | 见方案 A 文档 | DRAFT…HANDED_OFF | 财务交接清单（不重定义） |

> 与 v0.1 的差：删除 `functional_location`、`maintenance_task_list`、`task_list_operation`、`task_list_component`、`work_order_confirmation`；新增 `work_order_equipment`、`work_definition_item_requirement`；另有 4 张原计划新表改为复用平台 `cases` / `enum_type`（报修、通知行、故障目录、故障事件）；`measurement_document` 更名 `measurement_record`。

---

## 4. 对象复用与归属（v0.2 重点）

### 4.1 平台已有两条并列主数据锚

| 锚 | 对象 | 管什么 | 现状 |
|---|---|---|---|
| **物** | `item` | 物料型号/服务、UoM、序列跟踪、检验、分组 | 成熟；`item_type` goods/service；`serial_tracked`；`inspection_required` |
| **地** | `location` | 自引用树 site → warehouse → zone → bin；org / address / calendar | 成熟；树形 UI、org 归属、restrict 删除 |

**结论：`location` 与 `item` 之间没有直接外键，也不需要。** 二者通过业务对象连接：

```
item ──1:N── serial_number ──current_location_id──▶ location
item ──1:N── equipment.item_id（可空）
equipment ──equipment_installation.location_id──▶ location
item ──1:N── inventory_balance.org_id + location_id
```

### 4.2 `location` 复用裁决

- **复用**：位置树、层级校验、org 归属、address/calendar 引用、树形导航、停用动作。
- **新增列**：`object_level`（smallint，默认 1，层级深度约束）、`serials_allowed`（boolean，默认 true）→ 落 M1。
- **新增约束**：允许安装设备的位置类型为 `site` / `zone`（`warehouse` / `bin` 归库存）；有 active 安装时禁止停用/删除（`deletion_policy.restrict_on` 增加 `equipment_installations.location_id`）。
- **不新增**：`structure_indicator` 编码掩码、`cost_center_id`、`plant_id`——需要时再评估，本期不加。
- **代价与风险**：位置被库存与维护共享，跨域 restrict 会让「删位置」更严；`location` 现有 `location_type` 校验在建表期，安装校验需在服务层补。

### 4.3 `item` 关系裁决

| 关系 | 规则 |
|---|---|
| `equipment.item_id` | 可空；填了就必须是 `item_type=goods` |
| `equipment.serial_number_id` | 可空且唯一；序列的 `item_id` 必须等于 `equipment.item_id`（两者都有时） |
| `item.serial_tracked` | 为 true 时，设备若要绑定序列，序列必须已存在 |
| 备件 | `equipment_bom_line.item_id` / `work_definition_item_requirement.item_id` / `work_order_component.item_id` 全部引用 `item`，不复制物料属性 |
| 物料可维护标记 | **不加列**；用 `maintenance_plan.coverage_type=ITEM` 表达，避免主数据膨胀（P1 若需要筛选再加 `maintenance_relevant`） |
| 分类 | `item_group` 只用于物料分类，**不复用为设备分类**；设备分类用 `asset_class` 枚举 + 扩展属性 |

### 4.4 其他对象复用矩阵

| 现有对象 | 用途 | 复用方式 | 结论 |
|---|---|---|---|
| `org` | 组织（company/department/team/division，自引用） | 设备/位置/工单的组织归属 | **复用**，不建 maintenance_org |
| `serial_number` | 按号识别的实物身份 + 事件账 | `equipment.serial_number_id` 1:1；`parent_serial_id` 复用为部件谱系 | **复用**，不把 equipment 并入 serial |
| `serial_transaction` | 序列状态事件 | 收货/发运/报废联动；安装不写（非库存事件） | **复用** |
| `resource` | 可调度资源（人/设备/车辆/工具/场地/外协） | 设备对应 `resource_kind=equipment` 的 1:1 调度身份 | **复用**；`equipment.resource_id` 可选 |
| `resource_group` | 工作中心 | 工序/任务清单引用 | **复用** |
| `resource_assignment` | 工序 × 资源 × 计划时间窗 × 计划量 | 派工 | **复用**（替代 IFS Assignment） |
| `time_entry` | 唯一实际工时载体（含 `work_order_id` / `work_order_operation_id`） | 工时确认 | **复用**，不建 confirmation 表 |
| `employee` | 员工主数据 | 报修人/负责人/保管人 | **复用** |
| `calendar` / `calendar_day` / `shift` | 日历与班次 | PM 排程、工单日期推进 | **复用**，禁止自然日推算 |
| `address` | 地址库 | location.site 已引用 | **复用** |
| `work_definition` / `work_definition_operation` | 标准作业定义（routing / service_template） | 新增 `definition_kind=maintenance` | **复用**，替代任务清单 |
| `item_structure` | 型号级设计 BOM（`item_id + usage + revision`，生效版本唯一） | `usage='maintenance'` 存标准备件清单；实例差异落 `equipment_bom_line` | **复用**（二次复核改判） |
| `operation_resource_requirement` | 工序资源要求 | 任务清单资源要求 | **复用** |
| `inspection_plan` | 质量检验计划（适用范围 + 审批 + 版本） | PM 检验任务引用 | **复用引用**，不合并测量点 |
| `inspection_characteristic` | 全局测量量定义（数据类型/上下限/单位/精度） | P1：`measuring_point.characteristic_id` 可空引用；P0 不引外键 | **条件复用**（二次复核改判） |
| `service_request` | 服务需求单（行 = goods/service） | 客户报修先落此单，再生成 case | **不复用**（二次复核维持，见 4.6） |
| `cases` / `case_type` / `case_line` / `case_action` | 平台级问题/风险/事件统一头（多态来源 + 责任方 + 闭环 + 时限 + 动作审批） | 报修与故障事件；动作转工单 | **复用**；扩 domain / relation 枚举 + 种子 |
| `notification_delivery` | 事件 × 订阅 × 通道投递账本（重试状态机） | 提醒推送 | **复用**（只做投递，不当业务单） |
| `item_group` | 物料组（树形分类，仅物料） | 不复用为设备分类 | **不复用**；P1 `asset_group` 复制其形态 |
| `type_definition` | 单据/行类型字典（scope_bo + level） | 单据类型 | **复用**；设备分类不用它（用 enum） |
| `enum_type` / `enum_value` | 枚举字典，支持 `parent_code` 层级 | asset_class / criticality / 故障 4 级码 | **复用** |
| `attribute_definition` + `*_attribute_values` | 租户级扩展属性（EAV） | 设备类型特有属性（车牌、量程、校准周期） | **复用**；新增 `equipment_attribute_values` |
| `hierarchies` | **元模型层**层级定义（导航/过滤） | 不是业务数据树 | **不复用**，勿混淆 |
| `task` / `task_run` / `task_template` | 工作流任务引擎（弱引用业务对象） | 维修工序用 `work_order_operation`；审批复用 `tasks(type=approval)` | **不复用**（二次复核维持） |
| `inventory_*` / `purchase_*` / `transfer_*` | 库存、采购、调拨（调拨行支持 `serial_no`） | 备件收发；有物料 + 序列化设备调拨可复用（P2） | **复用 / 条件复用**；设备移动不写库存事务 |
| `org_legal_entity` | 法人主体面（`org_functions` 谓词，非裸 org） | `asset_financial_link.legal_entity_org_id` | **复用**（二次复核新增） |
| `project` / `project_task` | 项目/WBS | 大修、改造 | **复用**（`work_order.project_id` 已支持） |
| `sla_coverage` / `sla_milestone` | SLA 覆盖与里程碑 | 维护工单响应/修复时限 | **复用**（按需启用） |
| `attachment` / `attachment_link` / `document_type` / `document_serial_link` | 附件与单据-序列关系 | 设备图纸、工单附件 | **复用** |
| `change_event` / `audit_log` / `event_outbox` | 变更审计与事件 | 全对象 | **复用** |

### 4.5 复用带来的 4 个硬约束

1. `work_definition` 现有服务断言「`definition_kind=routing` 时 `item_id` 必填」→ 放宽为：`maintenance` 允许 `item_id` 为空（通用清单），且 `base_qty=1`。
2. `time_entry` 的 R-TE-1 要求 `project_task_id` 与 `work_order_operation_id` 至少一个 → 维护工时只填后者，天然满足。
3. `location` 的层级合法性目前在建表期 → 安装校验必须在 `equipment_installation` 服务层补（目标类型、active、org）。
4. `asset_financial_link` 的法人归属必须走 `org_legal_entity` 面，`equipment.org_id`（运维组织）不得代替法人。

### 4.6 不复用对象的二次确认（2026-11-22）

按「语义 / 行模型 / 状态机 / 约束 / 跨域耦合」5 个判据逐项复核，结论见 [二次复核](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-reuse-second-review-2026-11-22.md)。

| 对象 | 结论 | 关键理由 | 再评估触发 |
|---|---|---|---|
| `service_request` | 维持不复用 | 行模型 goods/service 与通知的故障/原因/措施冲突；状态是审批流 | 平台建「统一需求中心」 |
| `task` / `task_template` | 维持不复用 | 流程编排任务、对业务对象弱引用；只有审批复用 `tasks(type=approval)` | 维修需要人工审批节点 |
| `hierarchies` | 维持不复用 | 元模型层导航定义，不是业务数据树 | 无 |
| `item_group` | 维持不复用 | 物料分类不能承担资产分类语义；P1 `asset_group` 复制其形态 | 设备需要多级分组 |
| `item_structure` | **改判复用** | 型号级设计 BOM；`usage='maintenance'` 存标准备件清单 | 设备 BOM 需标准件清单 |
| `inspection_characteristic` | **改判条件复用** | 量纲/上下限/精度与测量点重叠；P1 可空引用，P0 解耦 | 同测点兼做点检与质量抽检 |
| `transfer_order` | **改判条件复用** | 调拨行支持 `serial_no`，但有物料前置；无物料设施不适用 | 跨站点设备调拨 |
| `org_legal_entity` | **改判复用** | 裸 org 会混入部门/团队，法人归属失真 | 已落 `asset_financial_link` |

> 净效果：二次复核没有新增任何表，只把 4 处「不复用」改成「复用 / 条件复用」。

---

## 5. 核心对象字段卡（v0.2 增量）

### 5.1 `location`（扩展）

- 新增：`object_level`（smallint，默认 1，≤ 父级 + 1）、`serials_allowed`（boolean，默认 true）。
- 规则：`object_level` 与 `location_type` 不冲突（type 决定业务语义，level 决定深度上限）；`parent_id` 空时 level=1。
- 安装目标：仅 `site` / `zone`；`warehouse` / `bin` 不接受安装。

### 5.2 `equipment`

- 必填：`equipment_no`、`name`、`org_id`、`asset_class`（EQUIPMENT / FACILITY / VEHICLE / TOOL）、`lifecycle_status`。
- 可空：`item_id`、`serial_number_id`（唯一）、`resource_id`（唯一）、`parent_equipment_id`、`manufacturer`、`model`、`criticality`、`warranty_start/end`。
- 新增：`assembly_allowed`（boolean，能否挂子设备，默认 true）、`current_location_id`（**投影**，由安装服务维护，禁止手改）。
- 派生：`operational_status`（Running / Idle / Down / Maintenance）由工单/故障推导，**不落库**。
- 约束：同组织、无环、退役前无 active 安装/无 open 工单；`serial_number_id` 与 `item_id` 一致。

### 5.3 `equipment_installation`

- 必填：`equipment_id`、`location_id`、`installed_at`。
- 可空：`dismantled_at`、`reason_code`、`work_order_id`。
- 约束：`dismantled_at IS NULL` 时每设备唯一（部分唯一索引）；使用期不重叠；目标 location Active 且类型合法。

### 5.4 `measuring_point` / `measurement_document`

- 测量点：`object_type`（EQUIPMENT / LOCATION）、`object_id`、`code`、`category`（MEASUREMENT / COUNTER）、`unit`、`direction`（ASC / DESC）、`lower_limit` / `upper_limit`、`status`。
- P1：可空 `characteristic_id` 引用 `inspection_characteristic`；填写后量纲/上下限/精度以它为准，测量点只保留方向与计数器语义。
- 凭证：`reading_value`、`logical_value`（全寿命累计，M3）、`is_rollover`、`reading_at`、`source`（MANUAL / IOT / WORK_ORDER）、`work_order_id`、`reversed_by_id`。
- 规则：同一测量点 `reading_at` 唯一；计数器按方向单调，回卷必须 `is_rollover=true` 且累加逻辑值；更正 = 冲销 + 新凭证。

### 5.5 `work_definition`（维护扩展）

- 复用字段：`code`、`revision`、`definition_kind`、`item_id`、`org_id`、`status`、`valid_from/to`。
- 新增枚举值：`definition_kind=maintenance`（通用/设备/位置三类靠 `item_id` + 适用范围字段区分，P1 再加 `scope_type`）。
- 子表：工序（6 类工时、`resource_group_id`、`qty_per`）+ 备件需求（`work_definition_item_requirement`）。
- 约束：Active 后不可改，只能升版；P1 加 `maintenance_program` 做模板层。

### 5.6 `maintenance_plan` / `maintenance_item` / `maintenance_forecast`

- 计划：`plan_code`、`name`、`coverage_type`（EQUIPMENT / ITEM / LOCATION）、`coverage_id`、`call_horizon_days`、`completion_requirement`（YES / NO）、`shift_rule`、`status`。
- 项目（M4/M5）：`plan_id`、`seq`、`object_type` / `object_id`、`work_definition_id`、`cycle_value`、`cycle_unit`（DAY / WEEK / MONTH / READING）、`offset`、`pm_type`（FIXED / FLOATING）、`lead_time_days`、`seasonal_from/to`、`extended_due_at`、`parent_item_id`、`bypass_until`、`last_completed_at`、`last_reading`、`status`。
- 预测：`item_id`、`due_at`、`due_reading`、`basis`（CALENDAR / METER / CONDITION）、`status`。
- 规则：
  - FIXED：按计划起始日 + 周期锚定；FLOATING：按 `last_completed_at` + 周期。
  - 提前 `lead_time_days` 生成 forecast；`seasonal_from/to` 外不生成（顺延到窗口内）。
  - `extended_due_at ≥ due_at`，用于批准的延期。
  - `parent_item_id` 同计划、无环；minor 不早于 major。
  - `bypass_until` 期间不生成 forecast。
  - `(item_id, due_at)` 在 PLANNED 唯一；`completion_requirement=YES` 时上次未完成不生成下次。

### 5.7 报修与故障事件（复用平台 `cases`）

- 报修 = `case_type=MAINT_NOTIFICATION`：`source_object_type/id` 指 equipment/location；`severity` 代替 priority；`detected_at` / `opened_by` 代替 reported_at/by。
- 故障事件 = `case_type=MAINT_FAILURE`：`detected_at` / `resolved_at` / `closed_at` 即起止；`root_cause`、`containment_summary`、`reopen_count` 已有；受影响物与缺陷码落 `case_lines`（item/serial/lot/hu/location/defect_code）。
- 转工单 = `case_actions(action_code='CREATE_WORK_ORDER', executor_key='work_order_create')`；对方单据落 `case_links(relation='work_order')`（需扩枚举）。
- 闭环：由 `case_types.close_requires_verification` / `close_evidence_required` 控制；不再单独建通知状态机。
- 投递：邮件/站内信由 `notification_delivery`（事件 × 订阅 × 通道）承担，重试不在 case 内做。
- 边界：`service_request` 仍是客户服务需求单，可生成 case；不合并。

### 5.8 `work_order`（维护扩展）

- 现有：`work_order_no`、`order_type`（含 maintenance）、`status`、`asset_ref`（字符串）、工序/组件/SLA/审批/项目。
- 新增：`equipment_id`（主设备 FK）、`source_case_id`、`released_at` / `released_by`、`technically_completed_at`、`closed_at`、`maintenance_plan_id` / `maintenance_item_id` / `forecast_id`、`failure_required`、`reopen_count` / `reopened_at`（M13，P2）。
- 多资产：`work_order_equipment`（`work_order_id`、`equipment_id`、`is_primary`，主设备唯一一条）。
- 工序扩展：`is_count_point`、`control_key`、`planned_duration_min`、`qty_confirmed`（累计投影）。
- 工时：复用 `time_entry`，不建确认表；数量确认累计到工序，超产需原因。
- 成本投影：物料实际 + 人工实际（time_entry × 费率）+ 外协 + 间接。

### 5.9 故障码（复用 `enum_type` / `enum_value`，M10）

- 三个枚举类型：`FAULT_DAMAGE` / `FAULT_CAUSE` / `FAULT_ACTION`；`enum_value.parent_code` 表达 1–4 级，保存校验深度 ≤4。
- `case_types.reason_enum_type_id` / `defect_enum_type_id` 绑定到具体 case_type；`case_lines.defect_code` 存具体码值。
- 若需按设备类限定可用码：用 `attribute_definition` 的枚举域或 `control_parameter` 的维度取值，不新建目录表。
- 规则：同一 `enum_type` 内 `code` 唯一、父级同类型、层级 ≤4；被引用的枚举值只能停用不能删除。

### 5.10 `asset_financial_link`

- 必填：`equipment_id`、`legal_entity_org_id`（引用 `org_legal_entity` 法人面）、`external_system`、`external_asset_id`、`valid_from`。
- 可空：`valid_to`、`sync_location`、`sync_retirement`、`status`。
- 规则：同一设备同一时点只有一条「参与同步」的 active 关联；历史不重叠；同步定位/退役要求 1:1。

---

## 6. 关系与不变量

### 6.1 核心关系

| 关系 | 基数 | 说明 |
|---|---|---|
| location → 子 location | 1:N | 复用树；禁止循环 |
| location → equipment（安装） | 1:N（按时段） | 同时点设备只在一个位置 |
| equipment → 子 equipment | 1:N | 装配层级；与位置树并行 |
| equipment → installation | 1:N | 使用期历史 |
| equipment → measuring point | 1:N | 测量点定义 |
| measuring point → measurement document | 1:N | 读数流水 |
| item → equipment | 1:N（可空） | 设备型号；设备可无物料 |
| serial → equipment | 1:0..1 | 可空 1:1 |
| equipment → resource | 1:0..1 | 调度身份 |
| work_definition → operation | 1:N | 复用 |
| work_definition → item requirement | 1:N | 备件模板 |
| plan → item | 1:N | 计划任务行 |
| item → forecast | 1:N | 到期预测 |
| forecast → work order | 0..1 | 生成后回填 |
| notification → work order | N:1（可空） | 一单可挂多通知 |
| work order → equipment | 1:N | `work_order_equipment`，主设备唯一 |
| work order → operation | 1:N | 至少 1 道才能释放 |
| operation → component / assignment / time entry | 1:N | 领料、派工、工时 |
| equipment → failure event | 1:N | 故障/停机 |
| equipment ↔ financial asset | N:M（有效期） | 同步场景 1:1 |

### 6.2 不变量（校验清单）

| # | 不变量 | 校验时机 |
|---|---|---|
| I1 | location 父子同组织、无环、类型层级合法 | 保存（复用现有） |
| I2 | 设备父设备同组织、无环、不能是自身 | 保存 |
| I3 | 同一设备同一时点只有一条 active 安装 | 安装/拆卸 |
| I4 | 安装目标 location 为 site/zone 且 Active；设备不得 Retired/Scrapped | 安装 |
| I5 | `equipment.serial_number_id` 唯一；序列与设备物料一致 | 保存 |
| I6 | 测量点属于且仅属于一个对象；同对象 `code` 唯一 | 保存 |
| I7 | 同一测量点 `reading_at` 唯一 | 录入 |
| I8 | 计数器按方向单调；回卷必须 `is_rollover`；冲销不可再冲销 | 录入/冲销 |
| I9 | `work_definition` Active 后不可改，只能升版 | 保存/激活 |
| I10 | 计划覆盖类型与覆盖对象一致 | 保存/激活 |
| I11 | `(item_id, due_at)` 在 PLANNED 唯一 | 生成预测 |
| I12 | 预测→工单幂等；同一预测不生成两张 open 单 | 生成 |
| I13 | `completion_requirement=YES` 时上次未完成不生成下次 | 生成 |
| I14 | 工单释放至少 1 道工序；有阻断性许可不得释放 | 释放 |
| I15 | 未释放不得领料/报工 | 领料/工时 |
| I16 | 领料数量 ≤ 需求（超领需原因） | 领料 |
| I17 | 累计确认数量/工时不得超工序上限（除非允许超产） | 确认 |
| I18 | Resolved 需全部 count point 工序已确认，或有强制完成原因 | 技术完成 |
| I19 | Closed 需 Resolved + 无未清预留/领料 + 成本已定稿 | 关单 |
| I20 | Closed 后不可改，只能冲销/归档 | 任何写操作 |
| I21 | case 关闭前按 `case_type` 校验必录代码；`close_requires_verification` 未满足不得关；Closed 后不可改 | case 流转 |
| I22 | 退役设备不得有 active 安装或 open 工单 | 退役 |
| I23 | 财务关联有效期内不重叠；同步场景 1:1 | 关联/同步 |
| I24 | 有 active 安装的 location 不得停用/删除 | 停用/删除 |
| I25 | FIXED/FLOATING 锚点不同：FIXED 不看上次完成，FLOATING 看 | 生成预测 |
| I26 | `extended_due_at ≥ due_at`；`seasonal` 窗口外不生成 | 生成预测 |
| I27 | `parent_item_id` 同计划、无环；minor 不早于 major | 保存 |
| I28 | `bypass_until` 期间不生成 forecast | 生成预测 |
| I29 | 多资产工单主设备唯一（`is_primary` 至多一条） | 保存 |
| I30 | 故障码 `enum_value` 层级 ≤4 且父级同 `enum_type`；被引用值只能停用不能删除 | 保存 |
| I31 | 保修判定按 `basis`（TIME / METER / BOTH，先到者）；METER 需 `meter_limit` | 判定（P1） |
| I32 | `work_definition.definition_kind=maintenance` 允许 `item_id` 为空 | 保存 |
| I33 | `equipment.resource_id` 唯一且 `resource.org_id` 一致 | 保存 |

---

## 7. 流程

### 7.1 建档与投运

```
采购/收货 ──▶ 序列号（复用）──▶ 设备建档 ──▶ 安装到 location ──▶ 启用
                                        │
                                        └─ 可选：财务交接（方案 A）/ 财务关联（B/C）
```

- 门禁：设备号唯一；序列同物料；安装目标 location 为 site/zone 且 Active；`current_location_id` 由安装服务回写。

### 7.2 位置变更

```
拆卸（结束旧使用期）──▶ 安装（新 location）──▶ 可选：工单关联
```

- 门禁：不得直接 UPDATE 位置字段；新旧使用期不重叠；历史可追溯。

### 7.3 计量与预测（v0.2 补 M3/M4）

```
读数录入 ──▶ 校验（时间唯一 / 单调 / 回卷）──▶ 计算 logical_value
                                                    │
                                                    ▼
                          next_due = min(日历到期, 读数到期)（FIXED / FLOATING）
                                                    │
                          季节窗口 + 提前期 + 绕过 + 延伸到期 ──▶ Forecast
```

- 门禁：回卷必须声明；FIXED 不因延迟完成而漂移；FLOATING 从完成日重算；`bypass_until` 内不生成。

### 7.4 报修 → 通知 → 建单

```
报修 ──▶ case（MAINT_NOTIFICATION，Open）──▶ 分派/评估（In Progress）
                              │
              ┌───────────────┼────────────────┐
              ▼               ▼                ▼
       转工单（case_action）  拒绝（Cancelled）  完成（Resolved → Closed）
```

- 门禁：`case_type` 要求的代码必录；转单后 `case_actions.external_ref` 不可改指向；客户报修可先经 `service_request` 再生成 case。

### 7.5 计划保养 → 排程 → 工单

```
计划 Active ──▶ 项目到期 ──▶ Forecast ──▶ 生成工单（New）
                                            │
                                            └─ 默认：maintenance / 优先级 1
```

- 门禁：`call_horizon_days` 内生成；同一预测不重复生成；P1 任务清单轮换（M6）、major/minor（M5）。

### 7.6 执行 → 技术完成 → 关闭

```
New ──释放──▶ In Progress ──领料/派工/工时──▶ Waiting（可选）
                    │
                    └──────确认（count point）──────┘
                              │
                     成本定稿 + 无未清事务
                              ▼
                     Resolved（TECO）──▶ Closed（CLSD）
```

- 门禁：释放需工序；未释放不能领料/报工时；Resolved 需 count point 全确认或强制原因；Closed 需成本定稿。

### 7.7 故障分析

```
故障发生 ──▶ case（MAINT_FAILURE，Open）──▶ 维修工单 ──▶ 结束（Closed）
                                        │
                                        ▼
                              MTBF / MTTR / 可用率 / Pareto（按 4 级代码）
```

### 7.8 退役与财务衔接

```
设备退役（无 active 安装/无 open 工单）──▶ 方案 A：交接清单冲销/退役申请
                                        └─ 方案 B/C：财务关联结束（valid_to）
```

### 7.9 巡检路线（P1，M11）

```
inspection_route（路线）──▶ route_point（按序 location/equipment）──▶ 巡检工单 ──▶ 读数/异常生成 case
```

---

## 8. 状态机

### 8.1 工单状态与外部映射

| 平台状态 | SAP | Fusion | IFS | 允许动作 |
|---|---|---|---|---|
| `New` | CRTD | Unreleased | Work Request | 编辑、排程、释放 |
| `In Progress` | REL | Released | Released / Started | 领料、派工、报工时、转 Waiting |
| `Waiting` | REL + 用户状态 | On Hold | On Hold | 恢复、取消 |
| `Resolved` | TECO | Completed | Work Done / Reported | 成本补记、关闭 |
| `Closed` | CLSD | Closed | Finished | 查询、归档 |
| `Cancelled` | Cancelled | Canceled | Cancelled | 查询 |

- 释放写 `released_at`；技术完成写 `technically_completed_at`；关闭写 `closed_at`。
- 不引入 Maximo 10+ 状态；重开用 `reopen_count` 记录（P2）。

### 8.2 报修 Case / 计划 / 设备

```
Case:  draft ──▶ open ──▶ in_progress ──▶ resolved ──▶ closed；cancelled
计划: Draft ──▶ Active ──▶ Inactive
项目: Draft ──▶ Active ──▶ Ended
预测: Planned ──▶ Converted / Skipped / Cancelled
设备: Registered ──安装──▶ Installed ──启用──▶ In Service ──退役──▶ Retired ──处置──▶ Scrapped
```

---

## 9. 业务逻辑

### 9.1 派生字段

| 派生值 | 规则 | 写入方 |
|---|---|---|
| `equipment.operational_status` | open 纠正性工单且故障未结束 → Down；open 维护单 → Maintenance；有安装无工单 → Running/Idle | 视图/服务 |
| `equipment.current_location_id` | 取 `equipment_installation` 中 `dismantled_at IS NULL` 的 location | 安装服务 |
| `maintenance_item.next_due_at` | min(日历到期, 读数到期)，按 FIXED/FLOATING 锚点 | 预测服务 |
| `work_order.cost_*` | 物料实际 + 人工实际（time_entry）+ 外协 + 间接 | 成本投影 |
| `case.downtime_minutes`（派生） | `resolved_at − detected_at`（扣除计划停机）；精确停机用 `case_actions(action_code='RECORD_DOWNTIME', qty=分钟)` | 故障服务 |
| `work_order_operation.qty_confirmed` | Σ 数量确认（超产单独记） | 确认服务 |

**纪律**：派生值只读；唯一写入口在服务层，禁止人工编辑（与 `inventory_balances` 投影范式一致）。

### 9.2 校验分层

| 层 | 校验 |
|---|---|
| 保存 | 必填、唯一键、同组织、无环、枚举、`level ≤ 4` |
| 释放 | 至少 1 道工序、许可齐备、设备可用 |
| 领料 | 已释放、数量 ≤ 需求、库存可用 |
| 工时 | 已释放、`time_entry` 上限、资源 active |
| 技术完成 | count point 全确认或强制原因、故障代码必录 |
| 关闭 | 成本定稿、无未清预留/领料、无 open 子任务 |

### 9.3 幂等键

| 场景 | 幂等键 |
|---|---|
| 预测 → 工单 | `forecast_id`（唯一） |
| 通知 → 工单 | `notification_id + order_type` |
| IoT/条件事件 → 工单 | `event_id`（外部唯一） |
| 财务交接 | `source_type + source_doc_id + source_line_id + serial_no`（方案 A） |
| 读数导入 | `measuring_point_id + reading_at + source_ref` |

### 9.4 成本

```
物料实际 = Σ 领料数量 × 移动价 − 退料
人工实际 = Σ time_entry.minutes / 60 × 费率
外协实际 = Σ 外协服务确认
间接     = 按订单类型/工作中心费率分摊
差异     = 实际 − 计划
```

- 无 GL：只写 `work_order_cost` 投影，不产生分录、不做结算。
- 有 GL：按订单类型结算到成本中心 / WBS / 资产 / 物料；结算在 Resolved 后、Closed 前。

### 9.5 指标

| 指标 | 公式 | 数据源 |
|---|---|---|
| MTBF | 运行时长 / 故障次数 | 安装期 − 停机 |
| MTTR | 维修停机总时长 / 故障次数 | `cases`（MAINT_FAILURE） |
| 可用率 | 运行时长 / (运行 + 停机) | 安装期 + 故障 |
| PM 达成率 | 按期完成项目数 / 到期项目数 | `forecast` + 工单 |
| 备件消耗 | 按设备/工单汇总领料 | `work_order_component` + 库存事务 |

### 9.6 领域事件

`AssetRegistered`、`EquipmentInstalled`、`EquipmentDismantled`、`MeasurementRecorded`、`ForecastDue`、`CaseReported`、`CaseConverted`、`OrderReleased`、`ComponentIssued`、`OrderTechnicallyCompleted`、`OrderClosed`、`AssetRetired`、`FinancialLinkChanged`、`HandoffSent` / `HandoffAcknowledged`。

> 复用 `event_outbox`：同事务入队、至少一次、幂等消费；不新建第二套 outbox。

---

## 10. 与平台现状的差量

| 现有对象 | 差量 | 处置 |
|---|---|---|
| `location` | 无 `object_level` / `serials_allowed`；无设备安装 restrict | 加 2 列 + 补 `restrict_on`（P0） |
| `work_order` | 有 `order_type=maintenance`、`asset_ref`（字符串）、5 态 | 加 `equipment_id`、时间戳、`forecast_id`、`reopen_count`；`asset_ref` 降级展示 |
| `work_order_operation` | `seq`、`resource_group_id`、状态投影 | 加 `is_count_point`、`control_key`、`planned_duration_min`、`qty_confirmed` |
| `work_order_component` | `qty_per` / `qty_required` | 复用；补 `qty_issued` / `qty_returned`（若缺） |
| `work_definition` | `definition_kind` 仅 routing / service_template | 加 `maintenance`；放宽 `item_id` 断言 |
| `time_entry` | 已支持 `work_order_id` / `work_order_operation_id` | 直接复用，不再建确认表 |
| `resource` | `resource_kind` 含 equipment | 设备可 1:1 关联调度身份 |
| `resource_assignment` | 工序 × 资源 × 计划窗 | 直接复用为派工 |
| `serial_number` | 有 `current_location_id` / `parent_serial_id` | 复用身份与谱系；不合并 equipment |
| `cases` / `case_type` / `case_line` / `case_action` | `domain` 无 maintenance；`case_links.relation` 无 work_order | 扩枚举 + 种子两条 case_type + 执行器（P0） |
| `enum_type` / `enum_value` | 无故障码种子 | 种子 3 个层级枚举（P0） |
| `inspection_characteristic` | 无资产测点引用 | P1 加 `measuring_point.characteristic_id` |
| `item` | `serial_tracked` / `item_type` / `inspection_required` | 复用；不加维护字段 |
| `inventory_*` / `purchase_*` / `transfer_*` | 已成熟 | 备件与设备来源复用 |
| `project` / `project_task` | 已有 | 大修/改造挂 WBS |
| `sla_*` | 已有 | 维护工单按需启用 |
| `attribute_definition` | 已有 EAV | 新增 `equipment_attribute_values`（P1） |

**不建议**：

- 新建 `functional_location`（与 `location` 重复）。
- 新建 `maintenance_task_list`（与 `work_definition` 重复）。
- 新建 `work_order_confirmation`（与 `time_entry` 重复）与 `work_assignment`（与 `resource_assignment` 重复）。
- 把 `serial_number` 改造成 `equipment`（库存身份 ≠ 资产身份）。
- 用 `asset_group` 驱动保养；用 `task_template` 当维修任务。

---

## 11. 落地切分

### P0（台账 + 保养 + 工单闭环）

1. `location` 扩展（object_level / serials_allowed / 安装 restrict）。
2. `equipment` + `equipment_installation` + `equipment_bom_line`。
3. `measuring_point` + `measurement_record`（含 logical_value / rollover）。
4. `work_definition(definition_kind=maintenance)` + `work_definition_item_requirement`。
5. `maintenance_plan` + `maintenance_item`（含 M4）+ `maintenance_forecast`。
6. 平台 `cases` 扩展：`case_types.domain=maintenance`、`case_links.relation=work_order`、种子 `MAINT_NOTIFICATION` / `MAINT_FAILURE`、执行器 `create_work_order`。
7. `work_order` 维护扩展 + `work_order_equipment` + `work_order_cost` 视图。
8. `enum_type` 种子：`FAULT_DAMAGE` / `FAULT_CAUSE` / `FAULT_ACTION`（4 级）。
9. `asset_financial_link`。

### P1

1. `asset_system` + `asset_system_member`（M2，N:M 视图）。
2. `maintenance_program`（M7）+ `maintenance_plan_definition`（M6 轮换）。
3. major/minor + `bypass_until`（M5）；`inspection_route` + `route_point`（M11）。
4. `warranty_coverage`（`basis` + `meter_limit`，M12）。
5. 许可/工作票、指标看板、`equipment_attribute_values`。

### P2

1. 条件监控/IoT 自动建单；重开计数（M13）。
2. 跨组织保养与共享设备；线性资产。
3. 成本资本化回写财务资产。

### 明确不建

折旧、账簿、分录、总账、税务账、合并报表、资金/支付。

---

## 12. 待决问题（v0.2）

| # | 问题 | 影响 |
|---|---|---|
| Q1 | 设备允许 `item_id` 为空的范围？（默认：允许，仅设施/建筑） | 影响采购/库存/序列与成本归集 |
| Q2 | 序列与设备跨组织（客户现场设备）是否放行？ | 影响 I5 的「同组织」约束 |
| Q3 | `asset_class` 用 `enum_type` 还是 `attribute_definition` 的枚举域？ | 影响分类维护与报表 |
| Q4 | 一个 case 是否允许生成多张工单？ | 影响 `case_actions` 多动作还是 `case_links` 多链接 |
| Q5 | 计划排程用平台调度器还是独立作业？ | 影响 forecast 生成与幂等 |
| Q6 | 成本投影是否按工作中心费率分摊间接费用？ | 影响 `work_order_cost` 口径 |
| Q7 | 财务关联允许多少个外部资产？同步字段范围？ | 影响 `asset_financial_link` 唯一约束 |
| Q8 | `asset_ref` 字符串是否保留历史兼容？ | 影响迁移与查询 |
| Q9 | `location` 复用后，是否还需要「功能位置」专用编码掩码？ | 影响是否给 location 加 `structure_indicator` |
| Q10 | `work_definition` 的 maintenance 分支是否需要适用范围（设备/位置/通用）字段？ | 影响 P1 `scope_type` |
| Q11 | 巡检路线用独立表还是 `work_definition` + `location` 序列？ | 影响 M11 实现 |
| Q12 | `work_order_equipment` 是否允许非主设备承担独立工序？ | 影响工序-设备分配粒度 |
| Q13 | 标准备件清单是否统一建 `item_structure(usage='maintenance')`？ | 影响 `equipment_bom_line` 的数据来源 |
| Q14 | 点检与质量抽检是否共用 `inspection_characteristic` 量纲库？ | 影响 P1 `measuring_point.characteristic_id` |

---

## 13. 参考

- Fusion 业务资产：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-assets.html>
- Fusion 保养计划：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-programs.html>
- Fusion 工单状态：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-update-work-order-status.html>
- Fusion 仪表读数：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-record-meter-readings-for-an-asset.html>
- Fusion IB ↔ FA：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-connect-your-installed-base-assets-to-fixed-assets.html>
- SAP Asset Management 产品页：<https://www.sap.com/products/erp/asset-management.html>
- SAP 对象/状态细节：见 [SAP 研究稿](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-operational-asset-management-2026-11-22.md) 的「待验证清单」（`help.sap.com` 本环境不可达）
- 头部产品横向研究：见 [EAM 横向研究](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)
- 平台现有 schema：`meta/schemas/location.yaml`、`items.yaml`、`serial_number.yaml`、`org.yaml`、`resource.yaml`、`resource_assignment.yaml`、`time_entry.yaml`、`work_definition.yaml`、`work_order.yaml`、`inspection_plan.yaml`、`service_request.yaml`
