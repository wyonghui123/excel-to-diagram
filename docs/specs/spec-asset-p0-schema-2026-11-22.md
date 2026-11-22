# 资产域 P0 字段级 Schema 清单

> 版本 v1.0 · 2026-11-22 · 性质：实现级 schema 口径（不含代码改动、不提交）
> 基线：[统一模型 v0.2](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)、[P0 实现方案](file:///d:/filework/excel-to-diagram/docs/specs/plan-asset-management-p0-implementation-2026-11-22.md)、[八项决策](file:///d:/filework/excel-to-diagram/docs/specs/decision-asset-p0-2026-11-22.md)
> 用途：作为编写 `meta/schemas/*.yaml` 与迁移脚本的直接输入。

---

## 0. 全局约定

| 项 | 约定 |
|---|---|
| 主键 | `id integer` 自增；所有表由 `audit_aspect` 提供 `created_at/updated_at/created_by/updated_by` |
| 金额/数量 | `decimal(18,4)`；百分比 `decimal(9,4)`；读数 `decimal(18,4)` |
| 日期/时间 | 业务日期 `date`；时间点 `timestamp`（UTC 存储，展示按 org/location 时区） |
| 编码/名称 | `code varchar(64)`、`name varchar(200)`、`note varchar(1000)` |
| 外键 | `integer`；不建数据库级 FK 时由服务层校验（与平台现有 schema 一致） |
| 枚举 | `varchar(32)` + `enum_values`；状态值大写 |
| 布尔 | `boolean not null default false` |
| 删除 | 不用软删除；用 `status` 停用/作废；事实表 `restrict` |
| 唯一约束命名 | `uk_<table>_<cols>`；索引 `ix_<table>_<cols>` |
| 组织归属 | 表内 `org_id` 必填；跨法人校验在服务层 |

> 状态枚举在本清单内定义，不再单独建 enum_type（业务可配置的故障码除外）。

---

## 1. `equipment` 设备

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `equipment_no` | varchar(32) | 否 | — | 唯一、不可改；`EQUIPMENT_NO` 序列生成 |
| `name` | varchar(200) | 否 | — | 设备名称 |
| `asset_class` | varchar(32) | 否 | — | PRODUCTION/FACILITY/VEHICLE/TOOL/IT/METER |
| `criticality` | varchar(2) | 是 | — | A/B/C |
| `lifecycle_status` | varchar(20) | 否 | DRAFT | DRAFT/INSTALLED/IN_SERVICE/RETIRED/SCRAPPED |
| `operational_status` | varchar(16) | 是 | — | **投影**：RUNNING/IDLE/DOWN/MAINTENANCE |
| `org_id` | integer | 否 | — | 运维组织；跨法人禁止直接改 |
| `location_id` | integer | 是 | — | **投影**：当前安装位置，只由安装服务写 |
| `parent_equipment_id` | integer | 是 | — | 父设备；必须同 org，禁止环 |
| `item_id` | integer | 是 | — | 型号物料；可空（设施/建筑） |
| `serial_number_id` | integer | 是 | — | 唯一；填了必须与 `item_id` 同物料 |
| `resource_id` | integer | 是 | — | 唯一；调度身份，`resource_kind=equipment` |
| `manufacturer` | varchar(200) | 是 | — | 制造商 |
| `model_no` | varchar(100) | 是 | — | 型号 |
| `serial_no_text` | varchar(100) | 是 | — | 外部序列文本（无序列主数据时） |
| `manufacture_date` | date | 是 | — | 出厂日期 |
| `commission_date` | date | 是 | — | 投运日期 |
| `warranty_start` / `warranty_end` | date | 是 | — | 保修起止（P1 换 warranty_coverage） |
| `retirement_date` | date | 是 | — | 退役日期 |
| `retirement_reason` | varchar(200) | 是 | — | 退役原因 |
| `note` | varchar(1000) | 是 | — | 备注 |

**唯一/索引**：`uk_equipment_no`；`uk_equipment_serial(serial_number_id)`；`uk_equipment_resource(resource_id)`；`ix_equipment_org_status(org_id, lifecycle_status)`；`ix_equipment_parent(parent_equipment_id)`；`ix_equipment_location(location_id)`。

**规则**：I1/I2/I5/I22（见 spec §6.2）；`location_id` 禁止直接编辑；退役需无 active 安装、无 open 工单、无 open case。

---

## 2. `equipment_installation` 安装使用期

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `equipment_id` | integer | 否 | — | 设备 |
| `location_id` | integer | 否 | — | 目标位置；仅 site/zone |
| `installed_at` | timestamp | 否 | — | 安装时刻 |
| `dismantled_at` | timestamp | 是 | — | 拆卸时刻；空 = active |
| `installed_by` | integer | 是 | — | employee/resource |
| `dismantled_by` | integer | 是 | — | 同上 |
| `reason_code` | varchar(32) | 是 | — | 安装/拆卸原因 |
| `work_order_id` | integer | 是 | — | 来源工单（安装/维修） |
| `source_type` | varchar(20) | 否 | MANUAL | MANUAL/TRANSFER/PURCHASE/REPAIR |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_install_active(equipment_id) WHERE dismantled_at IS NULL`（部分唯一）；`ix_install_location(location_id, dismantled_at)`；`ix_install_period(equipment_id, installed_at, dismantled_at)`。

**规则**：I3/I4；同一设备使用期不重叠；`location.object_level` 与 `serials_allowed` 校验；安装与拆卸同事务回写 `equipment.location_id`。

---

## 3. `equipment_bom_line` 实际装配

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `equipment_id` | integer | 否 | — | 设备 |
| `position_no` | varchar(20) | 否 | — | 装配位置号 |
| `item_id` | integer | 否 | — | 组件物料 |
| `qty` | decimal(18,4) | 否 | 1 | 数量 |
| `uom_id` | integer | 是 | — | 单位 |
| `serial_number_id` | integer | 是 | — | 装的具体序列 |
| `valid_from` | date | 否 | — | 生效日 |
| `valid_to` | date | 是 | — | 失效日；空 = 当前 |
| `source` | varchar(20) | 否 | MANUAL | ITEM_STRUCTURE/MANUAL |
| `source_structure_line_id` | integer | 是 | — | 设计 BOM 行 |
| `deviation_reason` | varchar(200) | 是 | — | 与设计 BOM 差异原因 |
| `status` | varchar(16) | 否 | ACTIVE | ACTIVE/REPLACED/REMOVED |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_bom_pos(equipment_id, position_no, valid_from)`；`ix_bom_item(item_id)`；`ix_bom_serial(serial_number_id)`。

**规则**：I9；若来源为 `ITEM_STRUCTURE`，`item_id` 必须存在于所引用结构；差异件必须给 `deviation_reason`。

---

## 4. `measuring_point` 测量点

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `object_type` | varchar(16) | 否 | — | EQUIPMENT/LOCATION |
| `object_id` | integer | 否 | — | 对象 id |
| `code` | varchar(40) | 否 | — | 对象内唯一 |
| `name` | varchar(200) | 否 | — | 名称 |
| `category` | varchar(16) | 否 | — | MEASUREMENT/COUNTER |
| `characteristic_id` | integer | 是 | — | P1 引用 `inspection_characteristic` |
| `unit_id` | integer | 否 | — | 单位 |
| `direction` | varchar(8) | 否 | ASC | ASC/DESC |
| `lower_limit` | decimal(18,4) | 是 | — | 下限 |
| `upper_limit` | decimal(18,4) | 是 | — | 上限 |
| `rollover_value` | decimal(18,4) | 是 | — | 计数器回卷值 |
| `decimal_places` | smallint | 否 | 2 | 精度 |
| `is_mandatory` | boolean | 否 | false | 是否必录 |
| `status` | varchar(16) | 否 | ACTIVE | ACTIVE/INACTIVE |
| `last_reading_at` | timestamp | 是 | — | **投影** |
| `last_logical_value` | decimal(18,4) | 是 | — | **投影** |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_mp_code(object_type, object_id, code)`；`ix_mp_object(object_type, object_id)`。

**规则**：I6；COUNTER 才能填 `rollover_value`；`lower_limit < upper_limit`。

---

## 5. `measurement_record` 测量观测

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `subject_type` | varchar(20) | 否 | — | EQUIPMENT/LOCATION/ITEM/LOT/SUPPLIER/ORDER/WORK_ORDER/RESOURCE |
| `subject_id` | integer | 否 | — | 主体 id |
| `measuring_point_id` | integer | 是 | — | 与 `characteristic_id` 至少一个非空 |
| `characteristic_id` | integer | 是 | — | 通用量定义 |
| `value_num` | decimal(18,4) | 是 | — | 数值 |
| `value_text` | varchar(200) | 是 | — | 文本值（非数值类型） |
| `uom_id` | integer | 是 | — | 单位 |
| `observed_at` | timestamp | 否 | — | 观测时刻 |
| `source` | varchar(20) | 否 | MANUAL | MANUAL/IOT/INSPECTION/WORK_ORDER/API |
| `source_ref` | varchar(64) | 是 | — | 来源单据号/设备报文 id |
| `is_rollover` | boolean | 否 | false | 仅 COUNTER |
| `logical_value` | decimal(18,4) | 是 | — | 仅 COUNTER |
| `is_reversed` | boolean | 否 | false | 是否已冲销 |
| `reversal_of_id` | integer | 是 | — | 被冲销记录 |
| `entered_by` | integer | 是 | — | 录入人 |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_mr_obs(subject_type, subject_id, measuring_point_id, characteristic_id, observed_at, source_ref)`；`ix_mr_subject(subject_type, subject_id, observed_at)`；`ix_mr_point(measuring_point_id, observed_at)`。

**规则**：I7/I8；`is_rollover` 或 `logical_value` 非空时，主体必须是 EQUIPMENT 且测点为 COUNTER；冲销行不可再被冲销。

---

## 6. `work_definition_item_requirement` 任务清单备件需求

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `work_definition_id` | integer | 否 | — | 任务清单 |
| `operation_seq` | integer | 是 | — | 关联工序；空 = 整单 |
| `item_id` | integer | 否 | — | 备件 |
| `qty_per` | decimal(18,4) | 否 | — | 每次数量 |
| `uom_id` | integer | 否 | — | 单位 |
| `is_optional` | boolean | 否 | false | 可选备件 |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_wdir(wd_id, operation_seq, item_id)`；`ix_wdir_item(item_id)`。

**规则**：`operation_seq` 必须存在于该 `work_definition`；数量 > 0。

---

## 7. `maintenance_plan` 保养计划

> **修订（2026-11-22）**：本节已泛化为 `work_plan` / `work_plan_target` / `work_plan_line` 三表，
> 实施口径见 `docs/specs/asset-p0-schema-exec-2026-11-22/spec.md` §3.7（`plan_type=MAINTENANCE`）。
> 下表保留为“维修类型”的字段映射基线；盘点/质检/检测改由 `plan_type` 区分，不再各自建计划表。

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `plan_no` | varchar(32) | 否 | — | 唯一，`MAINT_PLAN_NO` 生成 |
| `name` | varchar(200) | 否 | — | 名称 |
| `coverage_type` | varchar(16) | 否 | — | EQUIPMENT/ITEM/LOCATION/MIXED |
| `equipment_id` | integer | 是 | — | 单设备覆盖 |
| `item_id` | integer | 是 | — | 按物料覆盖 |
| `location_id` | integer | 是 | — | 按位置覆盖 |
| `org_id` | integer | 否 | — | 组织 |
| `status` | varchar(16) | 否 | DRAFT | DRAFT/ACTIVE/INACTIVE |
| `start_date` | date | 否 | — | 生效日 |
| `end_date` | date | 是 | — | 失效日 |
| `calendar_id` | integer | 是 | — | 排程日历 |
| `program_id` | integer | 是 | — | P1 模板引用 |
| `revision` | integer | 否 | 1 | 修订号 |
| `note` | varchar(1000) | 是 | — | 备注 |

**唯一/索引**：`uk_plan_no`；`ix_plan_org_status(org_id, status)`；`ix_plan_coverage(coverage_type, equipment_id, item_id, location_id)`。

**规则**：I10；`coverage_type` 与填写的覆盖字段一一对应；激活时至少一条 `maintenance_item`。

---

## 8. `maintenance_item` 计划任务行

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `plan_id` | integer | 否 | — | 计划 |
| `seq` | integer | 否 | — | 行号 |
| `work_definition_id` | integer | 否 | — | 任务清单（maintenance） |
| `pm_type` | varchar(10) | 否 | FIXED | FIXED/FLOATING |
| `cycle_type` | varchar(12) | 否 | CALENDAR | CALENDAR/METER/MIXED |
| `interval_days` | integer | 是 | — | 日历周期 |
| `interval_reading` | decimal(18,4) | 是 | — | 读数周期 |
| `meter_point_id` | integer | 是 | — | 读数测点 |
| `start_date` | date | 是 | — | 起始锚点 |
| `last_done_at` | timestamp | 是 | — | 上次完成 |
| `last_done_reading` | decimal(18,4) | 是 | — | 上次完成读数 |
| `lead_time_days` | integer | 否 | 0 | 提前生成天数 |
| `season_start` | varchar(5) | 是 | — | `MM-DD` |
| `season_end` | varchar(5) | 是 | — | `MM-DD` |
| `extend_days` | integer | 否 | 0 | 允许延伸天数 |
| `bypass_until` | date | 是 | — | 停机检修绕过截止 |
| `parent_item_id` | integer | 是 | — | major/minor 父行（P1 启用） |
| `sequence_no` | integer | 否 | 1 | 任务清单轮换序号 |
| `priority` | varchar(8) | 是 | — | HIGH/MEDIUM/LOW |
| `next_due_at` | date | 是 | — | **投影** |
| `status` | varchar(16) | 否 | ACTIVE | ACTIVE/INACTIVE |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_mi_seq(plan_id, seq)`；`ix_mi_due(status, next_due_at)`；`ix_mi_meter(meter_point_id)`。

**规则**：I25–I28；CALENDAR 需 `interval_days`，METER 需 `interval_reading + meter_point_id`；`parent_item_id` 同计划且无环；`extend_days ≥ 0`。

---

## 9. `maintenance_forecast` 到期预测

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `item_id` | integer | 否 | — | 计划任务行 |
| `due_at` | date | 否 | — | 到期日 |
| `due_reading` | decimal(18,4) | 是 | — | 读数到期值 |
| `forecast_type` | varchar(16) | 否 | — | CALENDAR/METER/SEASON/MANUAL |
| `status` | varchar(16) | 否 | PLANNED | PLANNED/CONVERTED/SKIPPED/CANCELLED |
| `work_order_id` | integer | 是 | — | 生成后回写；唯一 |
| `generated_at` | timestamp | 否 | — | 生成时刻 |
| `window_start` | date | 是 | — | 计划窗口起 |
| `window_end` | date | 是 | — | 计划窗口止 |
| `is_extended` | boolean | 否 | false | 是否延伸 |
| `extended_due_at` | date | 是 | — | 延伸后到期 |
| `org_id` | integer | 否 | — | 组织 |

**唯一/索引**：`uk_fc_due(item_id, due_at)`；`uk_fc_wo(work_order_id)`；`ix_fc_status_due(status, due_at)`。

**规则**：I11/I12；`extended_due_at ≥ due_at`；CONVERTED 必须有 `work_order_id`；SKIPPED 需原因（note）。

---

## 10. `work_order_equipment` 工单设备清单

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `work_order_id` | integer | 否 | — | 工单 |
| `equipment_id` | integer | 否 | — | 设备 |
| `is_primary` | boolean | 否 | false | 主设备唯一 |
| `sequence` | integer | 否 | 1 | 顺序 |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_woe(work_order_id, equipment_id)`；`uk_woe_primary(work_order_id) WHERE is_primary`；`ix_woe_equipment(equipment_id)`。

**规则**：I13；设备与工单同 org/同法人；主设备必须在工单释放前确定。

---

## 11. `work_order_cost` 工单成本视图（只读）

| 列 | 类型 | 来源 |
|---|---|---|
| `work_order_id` | integer | work_order |
| `planned_cost` | decimal(18,4) | 工序计划工时 × 费率 + 计划备件 |
| `material_actual` | decimal(18,4) | 领料实际（qty_issued − qty_returned）× 成本 |
| `labor_actual` | decimal(18,4) | time_entry 实际工时 × 费率 |
| `external_actual` | decimal(18,4) | 外协行 |
| `overhead_allocated` | decimal(18,4) | P0 固定 0（R6） |
| `total_actual` | decimal(18,4) | 前三项 + 间接 |
| `variance` | decimal(18,4) | actual − planned |
| `currency` | varchar(8) | org 本位币 |
| `as_of` | timestamp | 重算时刻 |

**实现**：视图或物化视图，由 `ComponentIssued`、`TimeEntryPosted`、`WorkOrderClosed` 事件触发重算；禁止人工写入。

---

## 12. `asset_financial_link` 设备-财务资产关联

| 字段 | 类型 | 空 | 默认 | 约束/说明 |
|---|---|---|---|---|
| `equipment_id` | integer | 否 | — | 设备 |
| `legal_entity_org_id` | integer | 否 | — | 法人面 `org_legal_entity` |
| `external_system` | varchar(40) | 否 | — | FA 系统标识 |
| `external_asset_id` | varchar(64) | 否 | — | 外部资产号 |
| `external_asset_name` | varchar(200) | 是 | — | 名称快照 |
| `link_type` | varchar(12) | 否 | REFERENCE | SYNC/REFERENCE |
| `sync_enabled` | boolean | 否 | false | 位置/退役同步开关 |
| `valid_from` | date | 否 | — | 生效日 |
| `valid_to` | date | 是 | — | 失效日 |
| `note` | varchar(500) | 是 | — | 备注 |

**唯一/索引**：`uk_afl(equipment_id, external_system, external_asset_id, valid_from)`；`uk_afl_sync(equipment_id) WHERE valid_to IS NULL AND link_type='SYNC'`；`ix_afl_external(external_system, external_asset_id)`。

**规则**：I23；`valid_to > valid_from`；法人归属必须来自 `org_legal_entity`；退役时自动写 `valid_to`。

---

## 13. 现有对象扩展

### 13.1 `location`（+2）

| 字段 | 类型 | 空 | 默认 | 说明 |
|---|---|---|---|---|
| `object_level` | smallint | 是 | — | 1–8；安装目标仅 site/zone |
| `serials_allowed` | boolean | 否 | false | 是否允许挂设备 |

**补充约束**：有 active 安装时禁止停用/删除；`warehouse/bin` 的 `serials_allowed` 强制 false。

### 13.2 `work_definition`（+1 枚举值）

- `definition_kind` 增加 `maintenance`；该类型允许 `item_id` 为空；发布/版本规则沿用现有。

### 13.3 `work_order`（+8）

| 字段 | 类型 | 空 | 说明 |
|---|---|---|---|
| `equipment_id` | integer | 是 | 主设备；`asset_ref` 保留只读兼容，不再新写 |
| `source_case_id` | integer | 是 | 来源 case，只读溯源 |
| `released_at` | timestamp | 是 | 释放 |
| `released_by` | integer | 是 | 释放人 |
| `technically_completed_at` | timestamp | 是 | 技术完成 |
| `closed_at` | timestamp | 是 | 关闭 |
| `maintenance_plan_id` / `maintenance_item_id` / `forecast_id` | integer | 是 | 保养来源追溯；`forecast_id` 唯一 |
| `failure_required` | boolean | 否 | 是否要求故障代码（默认 false） |

> `status` 继续用现有 5 态 + Cancelled；P0 不加 Maximo 式状态集。

### 13.4 `work_order_operation`（+4）

| 字段 | 类型 | 空 | 说明 |
|---|---|---|---|
| `count_point` | boolean | 否 | 完成确认点 |
| `control_key` | varchar(16) | 是 | 工序控制码（如 PM01） |
| `planned_duration_minutes` | integer | 是 | 计划工时 |
| `qty_confirmed` | decimal(18,4) | 否 | 已确认数量，默认 0 |

> 不加工序级 `equipment_id`（R3），默认继承主设备。

### 13.5 `work_order_component`（+2）

| 字段 | 类型 | 空 | 说明 |
|---|---|---|---|
| `qty_issued` | decimal(18,4) | 否 | 已发出，默认 0 |
| `qty_returned` | decimal(18,4) | 否 | 已退回，默认 0 |

**规则**：`qty_issued − qty_returned ≤ qty_required × (1 + 超领容差)`；超领需 `deviation_reason`。

---

## 14. 配置与种子

### 14.1 编号序列

| code | pattern |
|---|---|
| `EQUIPMENT_NO` | `EQ-{DATE:yyyy}-{SEQ:6}` |
| `MAINT_PLAN_NO` | `MP-{DATE:yyyy}-{SEQ:5}` |

### 14.2 `case_type` 种子

| 字段 | MAINT_NOTIFICATION | MAINT_FAILURE |
|---|---|---|
| domain | maintenance | maintenance |
| source_object_types | equipment, location | equipment |
| reason_enum_type | FAULT_CAUSE | FAULT_CAUSE |
| defect_enum_type | FAULT_DAMAGE | FAULT_DAMAGE |
| allowed_action_codes | CREATE_WORK_ORDER, REJECT, RECORD_DOWNTIME | CREATE_WORK_ORDER, RECORD_DOWNTIME, SCRAP |
| due_days | 2 | 1 |
| close_requires_verification | false | true |
| close_evidence_required | false | true |
| allow_close_with_open_order | true | false（R8） |

### 14.3 故障码枚举种子

| enum_type | 示例 |
|---|---|
| `FAULT_DAMAGE` | 机械/轴承/磨损；电气/线圈/烧毁 |
| `FAULT_CAUSE` | 设计/选型不当；运行/超负荷；维护/润滑缺失 |
| `FAULT_ACTION` | 更换、修复、调整、清洗、监测 |

---

## 15. 索引与约束汇总（编码时逐条落）

| 表 | 关键唯一约束 |
|---|---|
| equipment | equipment_no；serial_number_id；resource_id |
| equipment_installation | (equipment_id) WHERE dismantled_at IS NULL |
| equipment_bom_line | (equipment_id, position_no, valid_from) |
| measuring_point | (object_type, object_id, code) |
| measurement_record | (subject_type, subject_id, measuring_point_id, characteristic_id, observed_at, source_ref) |
| work_definition_item_requirement | (work_definition_id, operation_seq, item_id) |
| maintenance_plan | plan_no |
| maintenance_item | (plan_id, seq) |
| maintenance_forecast | (item_id, due_at)；work_order_id |
| work_order_equipment | (work_order_id, equipment_id)；(work_order_id) WHERE is_primary |
| asset_financial_link | (equipment_id, external_system, external_asset_id, valid_from)；(equipment_id) WHERE valid_to IS NULL AND link_type='SYNC' |

---

## 16. 与不变量对照

本清单字段支撑 spec §6.2 的 I1–I33；实现时每条不变量必须有对应的服务层守卫或数据库约束，并在用例中至少覆盖一次。重点：

- I3/I4/I24：安装期唯一、目标类型、位置停用
- I5：设备-序列-物料一致
- I7/I8：读数幂等与回卷
- I11/I12：预测唯一与转单幂等
- I13：多设备主设备唯一
- I15–I21：工单释放/领料/完成/关闭门禁
- I23：财务关联有效期

> **门禁不写死在 schema 里**：G1–G6 走规则模型 `state_transition` / `default` / `approval`，阈值走 `control_parameter`；schema 只保留数据库级唯一/非空/check。详见 [规则模型接线清单](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-rule-model-wiring-2026-11-22.md)。

---

## 17. 下一步

1. 按本清单生成 `meta/schemas/*.yaml`（逐表 + 中文 label + value_help）。
2. 生成迁移脚本与种子脚本（编号序列、case_type、enum_type）。
3. 按 7 个切片实现服务与守卫，每片附单测 + 一条 E2E。
4. 投影重建命令与对账报表。
