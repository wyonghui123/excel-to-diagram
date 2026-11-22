# 资产域 P0-1 / P0-2 Schema 落地 Spec

> 版本 v1.0 · 2026-11-22 · 状态：已批准并已实现（验证见 tasks.md T5）
> 上游真源：
> - 字段级清单：`docs/specs/spec-asset-p0-schema-2026-11-22.md` §1–§3、§13.1、§14
> - 决策：`docs/specs/decision-asset-p0-2026-11-22.md`（R3/R5/R7/R8）
> - 领域模型：`docs/specs/spec-asset-management-domain-model-2026-11-22.md`（I1–I33）
> - 实现方案：`docs/specs/plan-asset-management-p0-implementation-2026-11-22.md`

## 1. 目标

只做声明层（`meta/schemas/*.yaml`），不改业务代码、不加迁移、不提交 git：

1. **P0-1**：`location` 增 2 个字段（`object_level`、`serials_allowed`）。
2. **P0-2**：新增 3 个对象声明 `equipment` / `equipment_installation` / `equipment_bom_line`。
3. 注册设备编号序列 `EQUIPMENT_NO`。

## 2. 生效路径（为什么只改 YAML）

`meta/core/yaml_loader.register_from_directory` 在应用装配时扫描 `meta/schemas/` 目录，自动装载对象声明，无需修改清单/注册表。因此新增 YAML 即生效；`python scripts/audit_declaration.py` 可对声明做静态校验（未知键 / 形态错误）。

## 3. 精确改动清单

### 3.1 `meta/schemas/location.yaml`（修改）

在 `location_type` 字段之后、`org_id` 之前插入两个字段，保持现有 `semantics / ui` 风格：

| 字段 | 声明要点 |
|---|---|
| `object_level` | `type: integer`；`nullable: true`；1–8；说明"安装目标仅 site / zone"；`ui.widget: number` |
| `serials_allowed` | `type: boolean`；`required: true`；`default: false`；说明"是否允许挂设备；warehouse / bin 强制 false"；`ui.widget: switch` |

不改 `rules`、`indexes`、`deletion_policy`。

### 3.2 `meta/schemas/equipment.yaml`（新增）

- 标识：`id: equipment`、`table_name: equipment`、`display_name_field: name`、`aspects: [audit_aspect]`。
- `semantics`：`business_key: [equipment_no]`。
- `org_scope`：`mode: direct`、`field: org_id`、`write_check: true`。
- `deletion_policy`：`restrict`；保护 `equipment_installations.equipment_id`、`equipment_bom_lines.equipment_id`、`equipment.parent_equipment_id`。
- 字段（顺序）：`id`、`equipment_no`、`name`、`asset_class`、`criticality`、`lifecycle_status`、`operational_status`、`org_id`、`location_id`、`parent_equipment_id`、`item_id`、`serial_number_id`、`resource_id`、`manufacturer`、`model_no`、`serial_no_text`、`manufacture_date`、`commission_date`、`warranty_start`、`warranty_end`、`retirement_date`、`retirement_reason`、`note`。
- 枚举：`asset_class`（PRODUCTION/FACILITY/VEHICLE/TOOL/IT/METER）、`criticality`（A/B/C）、`lifecycle_status`（DRAFT 为初始 / INSTALLED / IN_SERVICE / RETIRED / SCRAPPED）、`operational_status`（RUNNING/IDLE/DOWN/MAINTENANCE，标注"投影"）。
- 关联：`org_id → org`、`location_id → location`、`parent_equipment_id → equipment`（自引用）、`item_id → item`、`serial_number_id → serial_number`（display `serial_no`）、`resource_id → resource`；每项带 `value_help` 与 `semantics.display`。
- 投影约束注释：`location_id` 只由安装服务回写，表单只读。
- `indexes`：`uk_equipment_no`、`uk_equipment_serial`、`uk_equipment_resource`、`ix_equipment_org_status`、`ix_equipment_parent`、`ix_equipment_location`。
- `seeds.numbering`：`code: EQUIPMENT_NO`、`name: 设备编号`、`pattern: 'EQ-{DATE:yyyy}-{SEQ:6}'`、`date_field: created_at`、`start_value: 1`、`on_exhaust: error`。

### 3.3 `meta/schemas/equipment_installation.yaml`（新增）

- 标识：`id: equipment_installation`、`table_name: equipment_installations`、`aspects: [audit_aspect]`。
- 不设 `org_scope`（组织由 `equipment.org_id` 推导），不设 `parent_object`（独立事实表）。
- `deletion_policy`：`restrict`，`restrict_on: []`。
- 字段：`id`、`equipment_id`、`location_id`、`installed_at`、`dismantled_at`、`installed_by`、`dismantled_by`、`reason_code`、`work_order_id`、`source_type`、`note`。
- 枚举：`source_type`（MANUAL 为初始 / TRANSFER / PURCHASE / REPAIR）。
- 时间字段：`timestamp`（`installed_at` 必填，`dismantled_at` 可空=active）。
- 关联：`equipment_id → equipment`、`location_id → location`、`installed_by/dismantled_by → employee`、`work_order_id → work_order`。
- `indexes`：`ix_install_location(location_id, dismantled_at)`、`ix_install_period(equipment_id, installed_at, dismantled_at)`。
- 部分唯一 `uk_install_active(equipment_id) WHERE dismantled_at IS NULL` 平台 `indexes` 无法表达 WHERE，**以注释 + 服务层守卫落**，不声明为普通唯一索引。

### 3.4 `meta/schemas/equipment_bom_line.yaml`（新增）

- 标识：`id: equipment_bom_line`、`table_name: equipment_bom_lines`、`aspects: [audit_aspect]`。
- 不设 `org_scope`；不设 `parent_object`。
- 字段：`id`、`equipment_id`、`position_no`、`item_id`、`qty`、`uom_id`、`serial_number_id`、`valid_from`、`valid_to`、`source`、`source_structure_line_id`、`deviation_reason`、`status`、`note`。
- 数值：`qty` 用 `type: number` + `decimal_places: 4`，默认 1。
- 枚举：`source`（ITEM_STRUCTURE / MANUAL 为初始）、`status`（ACTIVE 为初始 / REPLACED / REMOVED）。
- 关联：`equipment_id → equipment`、`item_id → item`、`uom_id → uom`、`serial_number_id → serial_number`、`source_structure_line_id → item_structure_line`。
- `indexes`：`uk_bom_pos(equipment_id, position_no, valid_from)`、`ix_bom_item(item_id)`、`ix_bom_serial(serial_number_id)`。
- 注释记录 I9：`source=ITEM_STRUCTURE` 时 `item_id` 必须存在于被引用结构；差异件必须给 `deviation_reason`（服务层）。

### 3.5 平台枚举扩展与 UI 三态（P0-1 补齐）

- `meta/schemas/case_type.yaml`：`domain` 枚举增加 `maintenance`（维保）。
- `meta/schemas/case_link.yaml`：`relation` 枚举增加 `work_order`（维修工单）。
- 三个新对象各补 `ui_view_config` 的 list / form / detail 三态（对象即使不挂独立菜单，也可能被列表/抽屉渲染）。

### 3.6 P0-3 测量对象（追加）

- `meta/schemas/measuring_point.yaml`（新建，`measuring_points`）：多态归属（EQUIPMENT/LOCATION）+ 编码；`category` 区分 MEASUREMENT/COUNTER；`rollover_value` 仅 COUNTER；`last_reading_at`/`last_logical_value` 为投影；唯一 `uk_mp_code(object_type, object_id, code)`。
- `meta/schemas/measurement_record.yaml`（新建，`measurement_records`）：八类多态主体；`measuring_point_id` 与 `characteristic_id` 至少一个非空；计数器逻辑值与冲销字段；`uk_mr_obs` 六列唯一；只增不改的事件账。
- 两对象均补 `ui_view_config` 三态。

### 3.7 P0-4 通用作业计划（替代 maintenance_plan）

- `meta/schemas/work_plan.yaml`（新建，`work_plans`）：`plan_type` ∈ MAINTENANCE/INSPECTION/CONDITION_MONITORING/QUALITY/STOCKTAKE/CALIBRATION/OTHER；调度参数 `schedule_type`、`lead_time_days`、`call_horizon_pct`、`horizon_days`、`catch_up_policy`、`auto_release`；`seeds.numbering: WORK_PLAN_NO = WP-{DATE:yyyy}-{SEQ:5}`。
- `meta/schemas/work_plan_target.yaml`（新建，`work_plan_targets`）：多态覆盖（EQUIPMENT/LOCATION/ITEM/ITEM_CATEGORY/SUPPLIER/ORG/OTHER）+ `include_children`；`uk_wpt_plan_target`。
- `meta/schemas/work_plan_line.yaml`（新建，`work_plan_lines`）：`content_type` ∈ WORK_DEFINITION/INSPECTION_PLAN/MANUAL；`pm_type` FIXED/FLOATING；`cycle_type` CALENDAR/METER/MIXED；行级周期、计量测点、季节窗口、延伸/绕过、执行投影；`uk_wpl_plan_seq`。
- 与 schedule job 的边界：本切片只落声明层；技术侧 `work_plan_tick` handler、`generation_key` 幂等与事件接线属代码切片，未包含。
- **依赖方向（复盘确认）**：`work_plan` 不持有任何 `job_id` / `trigger_id` / `cron` / `next_run_at` 字段；调度内核不引用 `work_plan`。两者仅通过白名单 handler（建议 `work_plan_scan`，`trigger_type=interval`，`params` 不含 `plan_id`）适配：调度器唤起 handler，handler 调应用服务扫描到期计划。计划启停只改 `work_plan.status`，不增删触发器。即“调度器扫描计划”，而非“计划依赖调度器”。

## 4. 明确不做（防范围蔓延）

- 不新增迁移脚本、不改 `meta/core`、不改任何 Python 代码。
- 不改 `work_definition` / `work_order` / `work_order_operation` / `work_order_component`（属后续切片）。
- 不建 `case_type` 种子与 `FAULT_*` 枚举种子：`seeds.type_item` 白名单不含 case_type 业务字段，且 `enum_types` 的种子落点未确认，先不猜路径。
- 不建 `MAINT_PLAN_NO`：`maintenance_plan` 不在本次 P0-2 范围。

## 5. 验证（必须全部通过才可宣称完成）

1. `python scripts/audit_declaration.py`：新增文件不得引入任何 ERROR（基线只许缩小）。
2. 抽查加载：确认 3 个新 YAML 能被 `register_from_directory` 解析（无异常、字段数符合本 spec）。
3. `python d:\filework\test.py --failed`：无待修复失败则跳过；若出现 schema 相关回归，按 `--failed` 串行确认（禁直接 pytest）。
4. 副作用核对：`git status --short` 只应出现上述 4 个 schema 文件与 docs 产物。

## 6. 待批准问题

1. `equipment` 表名用单数 `equipment`（与 `plan` 对齐）而非 `equipments`，是否认可？本 spec 默认单数。
2. `equipment_no` 是否需要在本次一并接 `key_template` 自动生成？本 spec 仅注册编号序列种子，不接自动生成（避免双机制冲突）。
3. 第 4 节列出的种子延期项是否认可？
