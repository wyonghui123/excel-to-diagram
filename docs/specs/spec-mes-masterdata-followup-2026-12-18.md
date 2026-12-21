# 生产执行（MES）主数据待办实施规格（PE-M1～PE-M8）

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：工序技能/设备要求真源 `operation_resource_requirement`；HCM `skill_requirement` 不含工序 scope；日历/班次不合并；`reason_code` 为唯一全局原因字典，`lock_code` 等域内枚举不并入。

> 状态：已实施（PE-M1～PE-M8 已落地，2026-12-19；2026-12-21 合入 main，迁移重编号为 v655～v657）
> 日期：2026-12-18
> 父规格：[spec-mes-masterdata-2026-11-24.md](spec-mes-masterdata-2026-11-24.md)（v1.5）
> 研究依据：[research-mes-masterdata-2026-11-24.md](research-mes-masterdata-2026-11-24.md)、[research-mes-leaders-2026-11-24.md](research-mes-leaders-2026-11-24.md)、[spec-production-operations-rule-model-2026-11-28.md](spec-production-operations-rule-model-2026-11-28.md)
> 工作树：`D:/filework/after-sales-worktree`（分支 `after-sales-main`，不 push）
> 前置规则：[IRON-RULES-CHEATSHEET.md](../../../.trae/rules/IRON-RULES-CHEATSHEET.md)（L1–L11）

---

## 0. 实现契约摘要（≤50 行）

- **目标**：收口生产执行主数据 P2 遗留项与执行接缝，不新建第二套工作中心/产线/工装/参数主数据。
- **新增主数据对象**：**0 个**；明确**不新建** `operation_parameters`、`tool`、`work_center`、`production_line`、`changeover_matrix`、`operation_dependency`。
- **扩展对象**：`equipment`、`work_order_operation`、`inspection_plan_line`、`process_instruction`（仅补服务/守卫，不增表）。
- **单一真源（SSOT）**：
  - 工序参数 = `process_instruction`（`instruction_kind='parameter'`）
  - 工装/校准/寿命 = `equipment`（经 `equipment.resource_id` 关联 `resource`，`resource` 不复制校准字段）
  - 生产原因码 = `reason_codes`（全局共享字典，弱引用 code 快照）
  - 产线/工位层级 = `resource_group`（`group_kind` + `work_center_kind`）
- **新增字段**：
  - `equipment`：`calibration_due_at`、`calibration_status`、`life_limit`、`life_uom_id`、`life_warn_pct`、`life_used`
  - `work_order_operation`：`work_definition_revision`、`min_queue_minutes`、`max_queue_minutes`
  - `inspection_plan_line`：`work_definition_id`、`operation_id`
- **新增/补强守卫**：
  - `equipment_calibration_consistency`
  - `equipment_life_consistency`
  - `work_definition_operation_queue_window`
  - `inspection_plan_line_operation_same_definition`
  - `process_instruction_parameter_consistency`
- **新增服务/适配**：
  - `meta/core/reason_code_ref.py`（原因码有效性校验，唯一实现）
  - `meta/services/equipment_masterdata_service.py`（校准状态/寿命累计/派工状态）
  - `meta/services/production_reporting_definition_snapshot.py`（工单工序快照）
  - `meta/services/work_definition_inspection_resolver.py`（工序检验计划读取）
  - `meta/services/resource_matching_service.py` 扩展派工校验
- **新增错误/规则码**：
  - `PRODUCTION_SCRAP_REASON_INVALID`
  - `PRODUCTION_SNAPSHOT_MISMATCH`
  - `PRODUCTION_QUEUE_TIME_BELOW_MIN`
  - `PRODUCTION_QUEUE_TIME_EXCEEDED`
  - 分配校验 code：`SKILL_BELOW_MIN_LEVEL`、`EQUIPMENT_CALIBRATION_OVERDUE`、`EQUIPMENT_LIFE_EXCEEDED`、`ASSIGNMENT_OUTSIDE_AVAILABILITY`、`EQUIPMENT_DOWNTIME_CONFLICT`
- **迁移**：预计 `v620`～`v622`（按实施时最新序号顺延），仅加列/索引，不新增租户表。
- **元数据/SSOT 约束**：所有扩展字段按 §2.1 完整声明（`semantics`/`value_help`/`ui`/`indexes`/`guards`/`ui_view_config`）；服务层例外仅限 §1.3.1 登记项；SSOT 边界见 §1.2。
- **验收**：目标测试通过；`sync_schema --check`/schema 单一真源通过；存量测试无回归；旧 spec 校准表同步；不修改 `layering_baseline.json`、`tenant_raw_sql_baseline.json`。

---

## 1. 背景与复核事实

### 1.1 旧规格实际落地情况（代码核对）

| 项 | 旧规格要求 | 代码现状 | 结论 |
|---|---|---|---|
| 原因码对象 | `reason_code` P1 + 种子 | `reason_codes` 已建，`(scope, code)` 唯一，`v365` 已有 13 条种子；`production_task` / `production_task_output.scrap_reason_code` 为弱引用字符串 | 对象已落地；**服务层未校验字典** |
| `equipment` 校准/寿命 | P2：2 校准字段 + 4 寿命字段 | `equipment` 无 `calibration_*` / `life_*` 字段；`calibration_session/placement` 属 HCM 绩效校准，与设备无关 | **未实现** |
| 排队时间 | P2：`min/max_queue_minutes` + MD-G12 | 仅 `work_definition_operation` 有 `min_queue_minutes/max_queue_minutes` 字段；`work_order_operation` 无快照；无 MD-G12 守卫；报工无排队校验 | **半落地** |
| 检验计划挂接 | P2：`inspection_plan_line` 增 `work_definition_id` / `operation_id` + MD-G16 | `inspection_plan_line` 只有 `plan_id/line_no/characteristic_id/...`，无工序/工艺字段；报工仅靠 `production_tasks.inspection_id` 回链检验单 | **未实现** |
| 工序参数 | P2：新建 `operation_parameter` | 未建表；但 `process_instruction` 已有 `instruction_kind=parameter`、`parameter_code`、`data_type`、`min_value/max_value`、`target_value`、`direction`、`uom_id`、`is_required`，报工 `_collect_parameters` 已消费 `direction='collect'` | **旧设计被 `process_instruction` 替代，需校准，禁止重复建表** |
| 技能/资质 | 技能等级可校验 | `match_resources` 支持 `min_level`；但 `validate_assignment` 对 `required_skill_id` 仅 warning `SKILL_NOT_VERIFIED`，未读 `operation_resource_requirement.min_level`，未阻断；`work_order_operation` 只有 `required_skill_id` | **执行校验未闭环** |
| 日历/班次/停机 | 资源可用性 | `resource_matching_service` 已有日历/班次/可用分钟/覆盖函数，但 `validate_assignment` / `match_resources` 未强制校验班次窗口、资源可用性、设备停机 | **可计算未强制接入** |
| 工单工艺版本 | 待决 M6 | `work_order_operation` 有 `work_definition_id` / `work_definition_operation_id` 引用；未发现 revision 快照字段 | **待补快照** |
| 成本分摊 | P2：`cost_share_pct` | `work_definition_operation_output` 已用 `cost_allocation_pct`（D-2 裁定） | 已落地（不重复做） |

### 1.2 单一事实规范复核结论（SSOT 审视，2026-12-18）

> 审视范围：本 spec 全部任务与旧 spec、既有 schema/服务、HCM/WMS/TM 相邻域的交叉面。以下为**强制约束**；各任务正文按此收敛，实施时不得另起第二套实现。

| # | 审出的重复/冲突 | 收敛后的单一事实 |
|---|---|---|
| S1 | 旧 spec §8 `operation_parameter` 与既有 `process_instruction(instruction_kind='parameter')` 双候选真源 | **`process_instruction` 为工序参数唯一真源**；旧 `operation_parameter`/`operation_parameters` 表取消，不建表、不建同义字段；参数唯一键沿用既有部分唯一索引 `(operation_id, parameter_code)`；`measurement_records` 为实测值唯一载体，不回写参数定义 |
| S2 | 工装校准/寿命散落在 `resource_capability`、设备运行状态、保养域的可能扩展中 | **`equipment` 为工装/设备校准与寿命主数据唯一真源**；通过 `equipment.resource_id → resource` 关联，`resource` / `resource_group` / `operation_resource_requirement` 均不复制校准/寿命字段；不建独立 `tool` / `calibration_record` 表；`calibration_session/placement`（HCM 绩效校准）排除在域外 |
| S3 | `reason_codes.scope` 允许集合在 YAML `value_filter`、报工服务、其它域可能各写一份 | **`reason_codes` 为全局原因码唯一真源**；生产报废允许 scope 集合代码唯一常量 = `meta/core/reason_code_ref.py::PRODUCTION_SCRAP_SCOPES`，schema YAML 的 `value_filter.scope__in` 必须与之相等并有断言；其它服务禁止再手写 `in` 判断；业务表只存 code 快照（弱引用，不建 FK） |
| S4 | 排队时间可能被复制到 `work_definition_item_requirement` / `production_task` / 资源产能字段 | **`work_definition_operation.min_queue_minutes/max_queue_minutes` 是排队约束唯一主数据**；`work_order_operation` 仅存创建时快照；报工只读快照；需求表、资源产能、任务表不新增 queue 字段；快照算法只在 `production_reporting_definition_snapshot`，执行判定只在 `production_reporting_service` |
| S5 | 检验适用性可能同时挂在 `inspection_plan`、`inspection_characteristic`、`process_instruction` 或 `production_task` | **`inspection_plan_line.work_definition_id/operation_id` 为检验计划适用性唯一挂接点**；`inspection_characteristic` 只存特性定义；`production_tasks.inspection_id` 仍只回链 `inspection` 单（弱引用）；resolver 只读不复制特性、不自动建检验单 |
| S6 | 技能要求/等级在 `operation_resource_requirement` 与 `work_order_operation.required_skill_id` 并存，人员/非人员技能表双轨 | **`operation_resource_requirement` 是技能要求与 `min_level` 主数据真源**；`work_order_operation.required_skill_id` 是执行快照；等级读取唯一经 `skill_holding_adapter`（人员读 `person_skills`、非人员读 `resource_capabilities`）；`validate_assignment` 不得另写等级查询 SQL；`match_resources` 既有 `min_level` 参数语义不变 |
| S7 | 班次/可用性/停机可能被复制成资源组或设备布尔字段 | **`calendar`/`shift`/`resource_availability` 为可用性唯一真源**（复用 `resource_matching_service` 既有 `resolve_resource_calendar`/`shift_windows_for_date`/`availability_overrides`/`available_minutes`）；`equipment_downtimes` 为停机唯一真源；PE-M7 只组合调用，不新增可用性字段、不重写日期窗口算法 |
| S8 | 工单工艺版本可能读当前 `work_definition` 实时值或复制整套工序 | **`work_definitions.revision` 是定义版本唯一真源**；工单只存 `work_order_operation.work_definition_revision` 单标量快照，不复制工艺头/工序集合；快照后不随定义修订变化；读取方不得再实时反查定义 revision 覆盖快照 |
| S9 | 产线/工作中心/车间/作业区跨对象命名混用 | **MES 产线/工作中心/工位唯一承载 = `resource_group`**（`group_kind` + `work_center_kind`）；`line_type`（通用类型字典）、`work_area`（WMS 仓内作业区）、`location`（地址/库位）不得当产线/工作中心；不建 `work_center`/`production_line` 表或映射表 |
| S10 | 派生投影字段（校准状态、寿命已用、快照）多写入口 | **每个派生字段唯一写方**：`equipment.calibration_status` 只由 `equipment_masterdata_service` 计算/刷新；`life_used` 只由 `record_life_usage` 累加；`work_order_operation` 快照只由 `capture_operation_snapshot` 写；表单/导入只读。读取判定用实时计算值，不信任可能过期的存储投影 |
| S11 | 旧 spec 修订分散在 PE-M1～M8 各处易重复/漏改 | **唯一登记点 = §2.5「旧 spec 校准登记表」**；每个旧文档/章节只对应一个责任任务；PE-M8 只按表验收，不重复描述修改内容 |

### 1.3 元数据模型驱动审视结论（MDM 审视，2026-12-18）

> 审视标准：能用 YAML 元数据表达（字段/类型/枚举/默认/唯一/索引/relations/deletion_policy/guards/actions/ui_view_config/category_config）的，不得藏进服务代码；服务只承担**算法、跨聚合协调、时间/累计计算**，每个例外必须登记于 §1.3.1。

| # | 原稿的“非元数据”/缺口 | 收敛要求 |
|---|---|---|
| M1 | 任务正文只列字段业务表，未要求补齐字段全套元数据（`semantics`/`value_help`/`ui`/`indexes`/`guards`/`ui_view_config`） | 每个扩展字段必须按 §2.1 模板声明完整：类型只取 `FIELD_TYPE_MAP` 合法值；关联显示 `semantics.display`；值帮助 `value_help`；UI `ui` + `ui_view_config`（表单 + 详情；可筛选字段进列表/筛选）；索引同时声明于 YAML `indexes` 与迁移；每个切片执行 `validate_ui_view_config` |
| M2 | 派生/只读字段与普通可编辑字段混写，易被表单/导入覆盖 | `equipment.calibration_status`、`life_used` 与 `work_order_operation` 的 revision/queue 快照均声明 `semantics.readonly_always: true` + `ui.editable: false`（参照 `equipment.operational_status` 既有投影写法）；快照字段通过服务/拦截器内部写路径填充，普通 CRUD 表单与导入不可改 |
| M3 | 新字段类型/枚举书写不统一（`number`/`float`、枚举缺 label/color） | 新字段统一 `string/integer/number/boolean/date/datetime`；`life_limit`、`life_used`、`work_definition_revision` 用 `integer`；`min/max_queue_minutes`（与源字段 `work_definition_operation` 类型一致）、`life_warn_pct` 用 `number`；`calibration_due_at` 用 `datetime`；`calibration_status` 用 `string(20)` + `enum_values`（4 个值均带 `label`/`color`）；枚举值不散落在服务中（服务常量仅限 §1.3.1 登记项） |
| M4 | `life_uom_id`、`work_definition_id`、`operation_id` 只写“integer”，缺值帮助/关联元数据与 UI 呈现 | 全部按 §2.1 关系/引用字段模板声明 `semantics.display: {type: association, target_type: ..., display_field: ...}` + `value_help` + `ui.widget: select`；`inspection_plan_line.operation_id` 明确指向 `work_definition_operation`（与 `process_instruction.operation_id` 命名/目标一致）；缺字段关系元数据不得进入验收 |
| M5 | 守卫只在服务代码里描述，schema 未声明或未列 `actions` | 5 个新守卫均须在 `guard_registry.py` 注册、在对应 schema `guards:` 声明 `name` 与 `actions: [crud_create, crud_update]`；测试断言 `_guard_names(schema)` 包含守卫名；独立守卫不新增无意义 `params`，共享参数化守卫才声明 `params` 并测试 |
| M6 | 既有对象加字段未要求同步 `ui_view_config` 的 list/form/detail 三态 | `equipment` 校准/寿命字段进表单与详情（列表可加 `calibration_status` 列/筛选）；`work_order_operation` 快照字段进详情只读分组（表单可隐藏/只读）；`inspection_plan_line` 两字段进表单/详情“适用范围”分组；`validate_ui_view_config` 纳入每个切片 DoD |
| M7 | YAML 元数据与迁移 DDL 双写易漂移；迁移可能写 SQLite 专有语句破坏 PG 兼容 | YAML 为列/默认/索引唯一来源；`sync_schema --generate` 生成 SQLite/PG 后用迁移只做旧库补列/建索引；迁移使用 `_migration_schema` 的 `has_table`/`table_columns`/`index_names`/`index_sqls` 探测，不在迁移写 SQLite 专有词元；测试比对 YAML 生成物与迁移结果（列名/类型/默认值/索引） |
| M8 | 默认值与派生值混放，YAML 默认与迁移默认可能不一致 | `life_warn_pct` 默认 80、`life_used` 默认 0 只在 YAML 字段声明，迁移复制相同默认；`calibration_status` 不在 YAML 硬设默认枚举值（可空由服务计算）；`work_order_operation` 快照字段无默认；迁移测试断言旧库补列后的默认行为与新建库一致 |
| M9 | 既有对象扩展未说明 `audit`/`deletion_policy`/`category_config` 继承与权限约束 | 本规格不新建主数据对象，不新增权限/菜单；`equipment`、`work_order_operation`、`inspection_plan_line`、`production_task` 沿用既有 `audit`/`category_config`/`skip_auto_menu` 等块；新增字段不改变 `business_key`/删除策略（`inspection_plan_line` 若补 relations 遵守父行 restrict；弱引用不生成强制外键） |
| M10 | `process_instruction` 头注释已有结构化参数约束，但未注册为 YAML guard，易停留在注释层 | PE-M5 必须把参数一致性校验落成 `process_instruction_parameter_consistency` 守卫并在 YAML `guards:` 声明；服务只保留“跨对象/时序”逻辑，不重复实现参数格式校验 |

#### 1.3.1 服务层校验/逻辑例外登记（元数据无法覆盖，必须单实现并测试）

| 例外 | 归属（唯一实现位置） | 原因 / 约束 |
|---|---|---|
| 原因码字典存在性/`active`/scope 校验（`PRODUCTION_SCRAP_REASON_INVALID`） | `meta/core/reason_code_ref.py::check_reason_code` | 弱引用 code 快照无 FK；需跨 `reason_codes` 按 scope+active 查询；生产报工路径唯一调用，缺表 fail-open |
| 生产报废原因 scope 常量 | `meta/core/reason_code_ref.py::PRODUCTION_SCRAP_SCOPES` | 代码唯一常量；schema `value_filter.scope__in` 必须与之一致（测试断言），其它域不得复制 |
| 校准状态实时计算（`overdue`/`due_soon`/`valid`/`not_required`） | `meta/services/equipment_masterdata_service.py::compute_calibration_status` / `resolve_calibration_status` | 依赖当前日期与 30 天窗口，静态 YAML 无法表达；`equipment_calibration_consistency` 只校验字段结构 |
| 校准状态投影刷新 | `equipment_masterdata_service.refresh_calibration_status` | 批量/写后投影更新，需事务写库；不把派生字段交给 CRUD |
| 寿命已用累计（`life_used += delta`） | `equipment_masterdata_service.record_life_usage` | 运行累计事务，YAML/守卫无法累加；校验 `delta > 0`，不自动生工单 |
| 工单工序快照填充与冲突判定（`PRODUCTION_SNAPSHOT_MISMATCH`） | `meta/services/production_reporting_definition_snapshot.py::capture_operation_snapshot` | 跨 `work_definitions`/`work_definition_operations`/`work_order_operations` 的创建时快照，需写前拦截器/统一写入口协调 |
| 排队等待时间计算与报工判定（`PRODUCTION_QUEUE_TIME_BELOW_MIN` / `..._EXCEEDED`） | `production_reporting_definition_snapshot.queue_wait_minutes`（纯计算）+ `production_reporting_service._assert_queue_time`（规则判定） | 依赖前序 `tasks.finished_at` 与当前 `tasks.started_at`，属时序/聚合逻辑；定义字段不变量仍由 `work_definition_operation_queue_window` 守卫承担 |
| 派工校验组合（技能等级 warning/block、设备校准/寿命、可用性、停机） | `meta/services/resource_matching_service.py::validate_assignment`（及薄包装/BO 写前拦截器） | 读取分配时点、技能有效期、设备投影与班次/停机多表条件；禁止在 `work_order_service`、UI、报表各写一份 |
| 检验计划按工序解析（approved 过滤、工序级/定义级拆分） | `meta/services/work_definition_inspection_resolver.py::resolve_plan_lines_for_operation` | 只读跨表聚合/排序算法，无存储对象；不改变检验单域事务 |
| 设备停机重叠判定 | `resource_matching_service.validate_assignment` 内的 PE-M7 分支 | 依赖分配入参 `planned_start/planned_end` 与 `equipment_downtimes.start_at/end_at`；不在 `equipment`/`resource_group` 复制停机字段 |
| 5 个 YAML 守卫（`equipment_calibration_consistency`、`equipment_life_consistency`、`work_definition_operation_queue_window`、`inspection_plan_line_operation_same_definition`、`process_instruction_parameter_consistency`） | `meta/core/guard_registry.py` + 各 schema `guards` 声明 | **属于元数据声明的守卫，不是服务例外**；列出以明确禁止把这些校验再写进服务 |

### 1.4 边界与易混点（必须写入实现注释/测试）

1. `line_type` 是通用类型字典，**不是**生产产线；产线继续用 `resource_group.work_center_kind='production_line'`。
2. `work_area` 是 WMS 仓内作业区（挂单一 warehouse），**不是** MES 车间/工作中心。
3. `calibration_session` / `calibration_placement` 是 HCM 绩效校准，**不得**与 `equipment.calibration_*` 混用。
4. 工装 = `equipment` + `operation_resource_requirement(role='tool')`，不建独立 `tool` 表。
5. 旧 `spec-mes-masterdata` §8 的 `operation_parameter` 与 `process_instruction` 存在双真源风险：本规格以 `process_instruction` 为唯一参数定义，详见 PE-M5。

### 1.5 不在本规格范围

- 生产执行规则模型的生产事实缺口：报工冲销（G5）、批次谱系（G6）、实际工时（G7）、报工资源资质硬阻断（G8 中人员资质，另见 PE-M6 仅做技能等级/设备合规）。
- 换线矩阵 `changeover_matrix`、流程网络 `operation_dependency`（P3 触发项）。
- OEE/分析类、eBR、检验单自动生成（质量检验单域）。
- 新建产线/工作中心/工装/参数主对象表。

---

## 2. 通用实施规范

### 2.1 Schema/YAML 元数据模板（扩展对象/新字段必须按此声明）

- 本规格**无新对象**；所有改动落到既有 schema：`equipment.yaml`、`work_order_operation.yaml`、`inspection_plan_line.yaml`、`process_instruction.yaml`、`production_task.yaml`、`production_task_output.yaml`。每个新增/修改字段必须同时具备：
  - `id`、`name`、`type`、`db_column`、`nullable`/`required`、`description`（写清单位/来源/生成规则）；
  - 数值约束用声明式 `constraints: [{type: numeric_range, gte: ..., lte: ...}]`，不在服务里重复范围判断（服务只保留跨字段/时序逻辑）；
  - `semantics`：`meaning`；关联字段 `display: {type: association, target_type, display_field}`；可筛选字段 `filterable/filter_type/filter_label/filter_scope: local`；派生字段 `readonly_always: true`；
  - `value_help`（引用/字典字段）：`source`、`behavior`、`presentation` 三段齐全；
  - `ui`（`widget`、`fieldGroup`、`fieldGroupPosition`、`editable`/`clearable` 等）且同步写入 `ui_view_config`：表单 `form.sections` + 详情 `detail.facets`，需要时进 `list.columns`/筛选。
- **引用字段模板**（本规格 `life_uom_id`、`inspection_plan_line.work_definition_id/operation_id` 按此要求填写，非一段类型说明）：
```yaml
- id: life_uom_id
  name: 寿命单位
  type: integer
  db_column: life_uom_id
  nullable: true
  description: 工装寿命计量单位（仅 COUNT/TIME 组有效）
  semantics:
    meaning: 寿命计量单位
    display: {type: association, target_type: uom, display_field: name}
    filterable: true
    filter_type: relation
    filter_label: 寿命单位
    filter_scope: local
  value_help:
    source:
      type: bo
      target_bo: uom
      value_field: id
      display_field: name
      code_field: code
      apply_target_permissions: true
    behavior: {multiple: false, validation: true, binding_strength: strict, min_search_length: 0}
    presentation: {result_type: dropdown, display_format: "{code} {name}"}
  ui:
    widget: select
    relation: uom
    multiple: false
    clearable: true
    fieldGroup: 状态与寿命
    fieldGroupPosition: 20
```
- **派生/投影字段模板**（参照 [equipment.yaml](../../meta/schemas/equipment.yaml) `operational_status`）：
```yaml
- id: calibration_status
  name: 校准状态
  type: string
  db_column: calibration_status
  nullable: true
  max_length: 20
  description: 校准状态投影（not_required/valid/due_soon/overdue；唯一写入方 equipment_masterdata_service）
  enum_values:
    - {value: not_required, label: 免校准, color: info}
    - {value: valid, label: 有效, color: success}
    - {value: due_soon, label: 即将到期, color: warning}
    - {value: overdue, label: 已过期, color: danger}
  semantics:
    meaning: 设备校准状态（投影字段）
    readonly_always: true
    filterable: true
    filter_type: enum
    filter_label: 校准状态
    filter_scope: local
  ui:
    widget: select
    editable: false
    fieldGroup: 状态与寿命
    fieldGroupPosition: 10
```
- **字段类型约束**：只用 `meta/core/yaml_loader.py::FIELD_TYPE_MAP` 合法值（`string/integer/number/boolean/date/datetime/text/json`）；本规格所有新数值字段：
  - `integer`：`work_definition_revision`、`life_limit`、`life_used`；
  - `number`：`min_queue_minutes`、`max_queue_minutes`（与源字段类型一致）、`life_warn_pct`；
  - `datetime`：`calibration_due_at`；
  - `string`：`calibration_status`（`max_length: 20` + 枚举带 `label/color`）。
- **关系/外键策略**：
  - `equipment.life_uom_id` 可按既有 `equipment` 关系模式声明 relation/value_help；旧库迁移不重建表加 FK，服务/守卫兜底；
  - `inspection_plan_line.work_definition_id/operation_id`、`work_order_operation` 快照字段与 `reason_codes.code` 是**弱引用/快照**：只声明 association + value_help + 守卫/服务校验，不新增物理外键；
  - 候选值过滤（`reason_codes` scope / active）声明在 `value_help.source.value_filter`，并由测试对齐代码常量（S3）。
- **元数据驱动边界（哪些放 YAML / 哪些放服务）**：

  | 能力 | 落点 | 禁止 |
  |---|---|---|
  | 必填/类型/长度/数值范围/枚举/默认/唯一/索引 | YAML 字段、`constraints`、`enum_values`、`indexes` | 在服务/迁移另写一份枚举、默认值或范围 |
  | 单表/跨表结构不变量（字段组合、同工艺一致、uom 组、参数格式） | YAML `guards` + `guard_registry` | 在多个服务各写一份 if/raise |
  | 跨对象快照填充、结果累计、时间差/状态时效计算、只读聚合解析 | 服务层（§1.3.1 清单） | 在 UI/报表/其它服务另实现 |
  | 派生/投影字段 | YAML `semantics.readonly_always: true` + 服务唯一写方 | 把投影字段当录入真源或编辑字段 |
  | 弱引用 code 快照 | YAML `value_help` + 服务/守卫校验 | 为字典 code 建强制外键锁定业务表 |

- **YAML 改动后必跑门禁（每个切片）**：
  ```powershell
  python -m meta.tools.sync_schema --generate
  python -m meta.tools.sync_schema --generate --source postgresql
  python -m meta.tools.declaration_gate
  python -m meta.tools.schema_lint
  python tools/gen_tenant_tables.py --check
  python tools/gen_uid_type_codes.py --check
  python -m meta.tools.validate_ui_view_config
  ```
- 不新增 schema/table/permission；不得修改 `layering_baseline.json`、`tenant_raw_sql_baseline.json`。

### 2.2 守卫约定

- 位置：`meta/core/guard_registry.py`，`@register('<name>')`；YAML `guards:` 声明：
  ```yaml
  guards:
    - name: work_definition_operation_queue_window
      actions: [crud_create, crud_update]
  ```
- 错误：沿用 `GuardResult.fail(message, field_name)`（默认 `GUARD_VIOLATION`），文案带字段值与期望；不新增 guard 专属 rule 码，避免改变响应契约。
- fail-open：目标表/列缺失时直接 `pass_()`（兼容最小夹具与旧库）；空值放行由元数据 nullable 负责。
- 查询统一使用 `guard_registry` 现有 `_scoped_one`/`_scoped_query`/`_load_one`/`_load_rows` 等封装，禁止裸 SQL 触发租户基线漂移；守卫内禁止写库。
- 守卫只做跨字段/跨表结构一致性；不要将 §1.3.1 的累计/时间算法塞进守卫。
- 每个守卫测试直接构造最小 sqlite 表与 `GuardContext`（参照 `meta/tests/test_mes_masterdata.py`），覆盖合法、非法、缺表 fail-open、空值边界。

### 2.3 迁移约定（预计 v620～v622）

- 模板同 `meta/migrations/v654__carrier_qualifications.py`：`MIGRATION_NAME`、`MARKER`、`migrate_conn(conn) -> bool`、`verify_conn(conn) -> bool`、`rollback(target)`、`migrate(db_path, skip_backup=False)`、`verify(db_path)`、`upgrade = migrate`、`migrate_pg`。
- 表/列/索引探测只用 `meta/migrations/_migration_schema.py`（`has_table`、`table_columns`、`index_names`、`index_sqls`、`table_sql`、`object_names`）；迁移文件不得出现 SQLite 专有词元（PG 兼容静态检查）。
- 只做幂等加列/建索引；不重建既有表、不新增物理 FK、不新增租户表；列类型/默认值与 YAML 生成物一致（M7/M8）。
- 回滚：只撤销本迁移新增索引并在 `rollback` 打印保留列原因；不删除既有业务列/业务数据；不修改既有 `v365` 种子脚本。
- 实施时按仓库最新版本号顺延；若被并行任务占用，顺延编号并同步本 spec 登记。
- 每个迁移测试覆盖：重复执行幂等、`verify_conn=True`、旧库缺表 fail-open/合理失败、回滚不误删业务数据、`migrate_pg` 入口可调用、迁移结果与 `generated_schema.sql` 列/索引一致。

### 2.4 错误码与测试

- 报工阻断类错误：在 `meta/core/asset_rule_codes.py` 注册常量并加入 `RULES`（block + message），报工路径使用 `_rule_details` 写轨迹；如有 message catalog 检查，同步补登记。
- 资源分配类错误：`ResourceMatchingError(..., code)`；新 code 在测试中精确断言。
- 测试夹具：用 `sqlite3.connect(':memory:')` + `meta.tests.shared.schema_subset.create_tables(conn, tables)` 或 `_StubSource`（参照 `test_mes_masterdata.py` / `test_tm_masterdata_followup.py`）；迁移测试用临时 db 文件；时间敏感用例固定日期/时钟。
- 测试唯一入口（禁直接 pytest，L1）：
  ```powershell
  python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_mes_masterdata_followup.py
  python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/work/test_mes_execution_followup.py
  python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/resource/test_resource_matching_service.py
  ```
- 现有测试若使用不存在/停用的原因码，改为 `reason_codes` 种子值；不得靠关闭服务校验绕过。

### 2.5 旧 spec 校准登记表（单一维护点）

> 实施/验收时只按本表修改旧 spec 对应段落的“修订注记”，不重写历史结论；PE-M8 只验证本表完成情况。修改需在旧文档头部注明“2026-12-18 MES 主数据 followup 校准（PE-Mx）”。

| 旧文档 | 校准位置 | 修改内容 | 唯一责任任务 |
|---|---|---|---|
| `spec-mes-masterdata-2026-11-24.md` | 头部状态 + §8 + §16 分期 + 任务表 T7 | `operation_parameter` 不再新建，标记“已被 `process_instruction` 取代”；字段映射见 PE-M5；`operation_parameters` 不进租户表 | PE-M5 |
| 同上 | §9（`inspection_plan_line` 扩展） | P2 字段已由 PE-M4 落地；字段名 `work_definition_id` / `operation_id` 保持不变；说明为弱引用非强制 FK | PE-M4 |
| 同上 | §10（`equipment` 扩展）+ §14.14 SS14 + §15 MD-G15/G19/G20 + §16 | 校准/寿命字段与 2 个字段一致性守卫由 PE-M2 落地；`calibration_status` 判定窗口 30 天、到期当天按 `due_soon`（仅 `due < as_of` 为 `overdue`）；`life_used` 仅服务累加 | PE-M2 |
| 同上 | §3（工序排队时间）+ §15 MD-G12 + §16 | `min/max_queue_minutes` 字段已存在，PE-M3 补 MD-G12 守卫、`work_order_operation` 快照与报工排队校验 | PE-M3 |
| `research-mes-masterdata-2026-11-24.md` | 待决问题（参数目录 vs `process_instruction`） | 裁定：`process_instruction` 唯一真源，不建 `operation_parameter`；更新结论注记 | PE-M5 |
| 同上 | 待决问题（工单 revision 快照） | 裁定：`work_order_operation.work_definition_revision` 单标量快照，不复制工序；由 PE-M3 落地 | PE-M3 |
| `tasks-mes-masterdata-2026-11-24.md` | P2 未落地清单 | `operation_parameter` 标记 superseded；其余 P2 项标注对应 PE-Mx 任务 | PE-M8 |

### 2.6 时间/等待分钟契约（复用既有工具，禁止第三套日期比较）

- 日期规范化/窗口比较复用 `meta/core/date_windows.py`（`normalize_date` 等）：
  - `equipment` 校准到期判断：把 `calibration_due_at` 取前 10 位日期，与 `as_of` 日期按自然日比较；`due < as_of` → `overdue`，`0 <= (due - as_of).days <= CALIBRATION_DUE_SOON_DAYS(30)` → `due_soon`，否则 `valid`；`due_at` 空 → `not_required`。
  - `resource_matching` 分配窗口日期沿用现有 `_normalize_datetime`/`_normalize_date`，不新写正则。
- 排队等待分钟纯函数：
  ```python
  # meta/services/production_reporting_definition_snapshot.py
  def queue_wait_minutes(previous_finished_at, started_at) -> Optional[float]
  ```
  - 支持 ISO datetime/日期时间字符串解析；任一为空/解析失败返回 `None`（调用方 fail-open 跳过）。
  - 返回 `(started - previous_finished).total_seconds() / 60.0`；精确到秒，边界比较含等号（`wait == min` / `max` 通过）。
  - 唯一实现；`production_reporting_service` 只调用该函数，不再自写 datetime 解析。

### 2.7 主数据读取/校验服务所有权（唯一实现位置）

- `meta/core/reason_code_ref.py`：原因码有效性/scope 常量；PE-M1 创建，禁止其它模块复制 scope/active 查询。
- `meta/services/equipment_masterdata_service.py`：PE-M2 创建；校验/状态/寿命/派工状态读取；PE-M6 只调用它。
- `meta/services/production_reporting_definition_snapshot.py`：PE-M3 创建；快照填充 + `queue_wait_minutes` 纯函数。
- `meta/services/work_definition_inspection_resolver.py`：PE-M4 创建；只读解析。
- `meta/services/resource_matching_service.py`：既有文件；PE-M6/PE-M7 只增量加强 `validate_assignment`，不另建 `assignment_validator.py`。
- 新增服务命名遵循现有分层模式，不得修改 `layering_baseline.json`；`core` 模块不得反向 import `services`（`reason_code_ref` 保持纯 core 查询/常量）。

---

## 3. 待办任务（PE-M1～PE-M8）

### PE-M1 原因码字典接入生产报废校验（P0）

**目标**：生产报工的 `scrap_reason_code` 不再只判非空，真正以 `reason_codes` 为字典并校验 scope/active。

**范围**
- `meta/schemas/production_task.yaml`、`meta/schemas/production_task_output.yaml`
- 新 `meta/core/reason_code_ref.py`
- `meta/services/production_reporting_service.py`
- `meta/core/asset_rule_codes.py`
- 测试夹具与新增测试

**实施细节**
1. **唯一口径**：生产报废允许 scope = `('production', 'wms', 'common')`，`is_active=1`。
   - 更新两个 schema 的 `scrap_reason_code.value_help.source.value_filter` 为：
     ```yaml
     scope__in: [production, wms, common]
     is_active: true
     ```
   - 同步字段 `description`（删除“scope=wms/common”旧描述）；`value_filter` 与代码常量 `PRODUCTION_SCRAP_SCOPES` 必须完全一致，由 schema 声明测试断言（SSOT S3 / MDM M1、M4）。
2. **唯一校验函数** `meta/core/reason_code_ref.py`：
   ```python
   PRODUCTION_SCRAP_SCOPES = ('production', 'wms', 'common')

   def check_reason_code(ds, code, scopes=PRODUCTION_SCRAP_SCOPES) -> dict:
       """返回 {'valid': bool, 'status': 'ok'|'unknown'|'inactive'|'scope'|'table_missing'}"""
   ```
   - `code` 去空白；`reason_codes` 表不存在 → `{'valid': True, 'status': 'table_missing'}`（fail-open，不破坏最小夹具）。
   - 支持 `DataSource` 和 sqlite3 connection；实现复用现有租户安全查询方式，不写第二套查询。
   - 该校验登记为服务层例外（§1.3.1），**不新增 `production_task` 守卫**，避免与报工路径重复；其它域不得复制 scope/active 逻辑。
3. **报工路径** `production_reporting_service._report`：
   - 保留现有必填校验：`qty_scrapped > 0` 且无 `scrap_reason` → `PRODUCTION_SCRAP_REASON_REQUIRED`。
   - 新增：任何非空 `header_scrap_reason` 与每行 `line.get('scrap_reason_code')` 都调用 `check_reason_code`：
     - `status` 为 `unknown` / `inactive` / `scope` → 抛 `InventoryError`，code = `PRODUCTION_SCRAP_REASON_INVALID`，details 含 `{scrap_reason_code, status, task_id, seq}`，并写 `_rule_details` 轨迹。
     - `table_missing` 放行（兼容旧夹具）。
   - 校验顺序：required → invalid → disposition 校验（保持旧错误优先级不变）。
4. **错误码登记**：`asset_rule_codes.py` 新增 `PRODUCTION_SCRAP_REASON_INVALID`，`RULES` 中 rule_key 与 `PRODUCTION_SCRAP_REASON_REQUIRED` 同组（`state_machine_key('production_task.report')`），severity=`block`，message=`报废原因码不存在、已停用或不在生产允许范围`。
5. **测试**：
   - 合法 `production.SCRAP_MATERIAL` / `wms.SCRAP_DAMAGED` / `common.OTHER` 通过并落 code 快照。
   - 不存在 code、`is_active=0`、非允许 scope（如 `quality` / `equipment` / `transport`）被阻断，错误码/轨迹正确。
   - header 级与 line 级分别校验；line 覆盖 header；仅 header 时也校验。
   - `reason_codes` 表缺失时旧报工用例仍通过（fail-open）。
   - schema 断言 `value_filter` scope 列表与 `production_task_output` 一致。

**非范围**：不改设备停机、WMS、运输等其它域的原因码消费；不新增原因码种子。

---

### PE-M2 设备/工装校准与寿命主数据（P1）

**目标**：按旧 spec §10 / SS14 / MD-G15/G19/G20 补齐 `equipment` 校准与寿命主数据，并提供可被派工/开工读取的单一服务。

**范围**
- `meta/schemas/equipment.yaml`（字段 + UI + relations）
- `meta/core/guard_registry.py`（2 个守卫）
- 新 `meta/services/equipment_masterdata_service.py`
- 迁移 `v655__equipment_calibration_life.py`
- 测试

**字段设计（全部可空，除注明默认）**

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `calibration_due_at` | datetime | 空 | 下次校准到期；仅 `asset_class in ('TOOL','METER')` 可填；可筛选，建索引 `idx_equipment_calibration_due` |
| `calibration_status` | string(20) | 空 | 枚举 `not_required` / `valid` / `due_soon` / `overdue`；`readonly_always: true`，服务层派生投影 |
| `life_limit` | integer | 空 | 寿命上限；`> 0`；仅工装/计量类有意义，但不对 asset_class 强限（由 guard 与资产类型联动时可空） |
| `life_uom_id` | integer | 空 | 寿命单位；值帮助/关联到 `uom`，组别须为 `COUNT` 或 `TIME`；`life_limit` 非空时必填 |
| `life_warn_pct` | number | 80 | 预警阈值百分比；范围 1–100；`life_limit` 空时仍允许默认/空 |
| `life_used` | integer | 0 | 已用计数；`readonly_always: true`，只能由服务层/事务累加，>=0 |

- `asset_class` 复用现有枚举（含 `TOOL` / `METER`），不新增枚举值。
- **元数据完整声明（M1/M2/M3/M4/M6/M8）**：
  - 6 个字段全部按 §2.1 补齐 `description`/`semantics`/`ui`；`calibration_due_at` 可筛选并声明索引 `idx_equipment_calibration_due`；
  - `calibration_status` 按 §2.1 派生字段模板（`enum_values` 4 值带 `label/color`、`semantics.readonly_always: true`、`filterable: true`、`ui.editable: false`）；`life_used` 同样 `readonly_always: true` + `ui.editable: false`；
  - `life_uom_id` 按 §2.1 关系字段模板（`semantics.display` + `value_help → uom` + `ui.widget: select`）；
  - `life_limit` 声明 `constraints.numeric_range gte: 1`；`life_warn_pct` 默认 80、`constraints.numeric_range gte: 1 lte: 100`；`life_used` 默认 0、`constraints.numeric_range gte: 0`；
  - `calibration_status` 不在 YAML 硬设默认枚举值；YAML 默认值（80/0）与迁移默认值必须一致；
  - `ui_view_config`：字段加入表单/详情“状态与寿命”分组；列表增加 `calibration_status` 列并可筛选；`life_uom_id` 关联展示用 `render_as: association` + `target_type: uom`；
  - 关系：`equipment.life_uom_id` 声明关联元数据/值帮助指向 `uom`（禁止裸字符串）；迁移只加列，不重建表加物理 FK，守卫/服务兜底。

**守卫（YAML `guards:` 声明 `actions: [crud_create, crud_update]`）**
1. `equipment_calibration_consistency`（MD-G15）
   - `asset_class` 不属于 `TOOL`/`METER` 时：`calibration_due_at`、`calibration_status` 必须为空/空值；若填写，block 并给出字段。
   - `calibration_status` 为 `valid` / `due_soon` / `overdue` 时：`calibration_due_at` 必须非空。
   - `calibration_status='not_required'` 时：`calibration_due_at` 必须为空。
   - `calibration_status` 不在枚举内：block。
2. `equipment_life_consistency`（MD-G19/G20）
   - `life_limit` 非空：必须 `> 0`；`life_uom_id` 必填且对应 uom 的计量组为 `COUNT`/`TIME`（`uoms` 表/列缺失时该子校验 fail-open，但非空/正数校验仍执行）。
   - `life_warn_pct` 非空：须在 `[1, 100]`。
   - `life_used` 非空：须 `>= 0`。
   - `life_limit` 为空时：`life_uom_id` 必须为空（避免无上限却挂计量单位的歧义）。
   - `life_used` 只读：由 `semantics.readonly_always: true` + `ui.editable: false` 阻止表单/导入直接写入；服务 `record_life_usage` 通过事务 SQL 修改，不经过表单 payload（与 `operational_status` 投影写路径一致）。守卫不另做“服务标记”分支。
- 查询相关表缺失 fail-open；`uoms` 表存在时按租户/全局既有规则查询；不新增规则码，`GuardResult.fail` 带字段与期望值。

**服务** `meta/services/equipment_masterdata_service.py`（唯一写/读实现，§1.3.1）
1. `compute_calibration_status(due_at, as_of=None, due_soon_days=None) -> str`
   - `due_at` 空 → `not_required`。
   - 以自然日比较（`meta/core/date_windows.py::normalize_date` 归一后取日期）：`due < as_of` → `overdue`；`0 <= (due - as_of).days <= due_soon_days` → `due_soon`；否则 `valid`。
   - 模块常量 `CALIBRATION_DUE_SOON_DAYS = 30`；`due_soon_days` 参数缺省取该常量，允许测试/调用覆盖；不在其它模块复制 30 这个字面量。
2. `resolve_calibration_status(equipment_row, as_of=None) -> str`
   - 读取时以 `calibration_due_at` 实时计算为权威（防止存量投影过期）；无 `due_at` 时返回 `not_required`。
3. `refresh_calibration_status(ds, equipment_ids=None, as_of=None) -> int`
   - 将计算结果写回 `calibration_status`（仅限存在该列的库）；按需刷新，返回更新条数；供设备保存后/批处理调用。
4. `record_life_usage(ds, equipment_id, delta, occurred_at=None) -> dict`
   - `delta` 必须为正整数（`>0`；否则抛 `ValueError`/领域错误 `EQUIPMENT_LIFE_DELTA_INVALID`）。
   - 事务内 `UPDATE equipment SET life_used = COALESCE(life_used,0) + ? WHERE id=?`；返回最新 `life_used`、`life_limit`、`life_warn_pct`、`life_exceeded`、`life_warning`。
   - 不做自动工单/维修；不改其它设备字段。
5. `get_equipment_dispatch_state(ds, resource_id, as_of=None) -> dict`
   - 按 `resource_id` 查设备（一资源一设备，`equipment.resource_id`），返回：
     ```python
     {
       'calibration_status': 'valid'|'due_soon'|'overdue'|'not_required',
       'calibration_block': bool,   # overdue 时 True
       'life_block': bool,          # life_limit 非空且 life_used >= life_limit
       'life_warning': bool,        # life_limit 非空且 life_used/life_limit >= life_warn_pct/100
       'reasons': [...]
     }
     ```
   - 无设备记录/缺表 → 全部 False/`not_required`（fail-open；非工装资源不受影响）。

**迁移** `v655__equipment_calibration_life.py`
- 按 §2.3 模板对既有 `equipment` 表幂等 ADD COLUMN：`calibration_due_at`（DATETIME/TEXT）、`calibration_status`（TEXT）、`life_limit`（INTEGER）、`life_uom_id`（INTEGER）、`life_warn_pct`（REAL 默认 80）、`life_used`（INTEGER 默认 0）；补索引 `idx_equipment_calibration_due (calibration_due_at)`；默认值与 YAML 声明一致（M8）。
- 使用 `_migration_schema` 探测列/索引；`verify_conn` 校验列与索引存在；重复执行不报错；回滚只删索引；`migrate_pg` 可调用。

**测试**
- schema/元数据：字段类型/nullable/enum/readonly、`equipment.life_uom_id` 关联元数据、`ui_view_config` 表单/详情/列表筛选包含新字段；`validate_ui_view_config` 通过；生成 DDL 含新列/索引。
- 守卫：非 TOOL/METER 填校准字段被拒；due_at/status 组合；life_limit 非正、缺 uom、错误 uom 组、warn_pct 越界；合法 TOOL/METER 通过；缺表 fail-open；YAML `guards` 声明含两个守卫名与 actions。
- 服务：`compute_calibration_status` 边界（`due < as_of` 为 `overdue`；`due_soon` 含 0..30 天，到期当天=`due_soon`；超过 30 天为 `valid`）；刷新写回；寿命累计、预警/超限标志；无设备资源不阻断。纯逻辑与租户查询在 `meta/core/equipment_state.py`，`equipment_masterdata_service` 服务入口转出（避免 L1 `resource_matching_service` 跨层 import L3）；存储投影字段名 `calibration_status` 与枚举值沿用 `equipment.yaml`。
- 迁移：幂等/verify/回滚、列与索引与 `generated_schema.sql` 一致、PG shim 入口可调用。

---

### PE-M3 工单工序定义快照与排队时间校验（P1）

**目标**：把 `work_definition.revision` 与 `min/max_queue_minutes` 固化到工单工序，补 MD-G12 与报工排队校验，保证工程变更不漂移在制工单。

**范围**
- `meta/schemas/work_definition_operation.yaml`（补守卫声明）
- `meta/schemas/work_order_operation.yaml`（新增 3 字段 + 元数据 + UI）
- 新 `meta/services/production_reporting_definition_snapshot.py`
- `meta/core/guard_registry.py`（`work_definition_operation_queue_window`）
- `meta/services/production_reporting_service.py`（排队校验）
- 迁移 `v656__work_order_operation_snapshot.py`
- 测试

**字段与守卫**
1. `work_definition_operation_queue_window`（MD-G12）
   - `queue_minutes`、`min_queue_minutes`、`max_queue_minutes` 非空时均须 `>= 0`；`work_definition_operation.yaml` 补 YAML `guards` 声明（`actions: [crud_create, crud_update]`）。
   - `min_queue_minutes` 与 `max_queue_minutes` 均非空：`min <= max`。
   - `queue_minutes` 非空且某边界非空：`min <= queue_minutes <= max`。
   - 仅填一侧边界时只校验对应一侧；全空直接通过。
2. `work_order_operation` 新增（全部 nullable，元数据 M1/M2/M3/M6）：
   - `work_definition_revision` integer：来源 `work_definition.revision` 快照；只读展示，不随定义后续修订变化。
   - `min_queue_minutes` number：来源工序最小排队分钟快照（与 `work_definition_operation` 源字段类型一致）；`constraints.numeric_range gte: 0`。
   - `max_queue_minutes` number：来源工序最大排队分钟快照（与源字段类型一致）；`constraints.numeric_range gte: 0`。
   - 三字段均声明 `semantics.readonly_always: true` + `ui.editable: false`（M2），加入 `ui_view_config` 详情“定义溯源/快照”只读分组（表单可不展示/只读）；不改 `business_key`。
   - 不新增物理外键/索引（仅随工单查询，已有 `work_order_id` 索引）；快照不写入 `production_task` / `work_definition_item_requirement`（SSOT S4）；存量记录为空表示手工步骤/历史数据。

**快照服务** `meta/services/production_reporting_definition_snapshot.py`
- 接口：
  ```python
  def capture_operation_snapshot(ds, payload: dict) -> dict:
      """返回补齐后的 payload；不写库。"""
  ```
- 规则：
  - `work_definition_operation_id` 为空 → 原样返回；不填 revision/queue 快照。
  - 查 `work_definition_operations`（缺表/查无 → 抛领域错误 code `PRODUCTION_DEFINITION_NOT_FOUND`）。
  - 查父 `work_definitions` 取 `revision`；回填：
    - `work_definition_revision` = 定义 revision
    - `min_queue_minutes` / `max_queue_minutes` = 工序对应字段
    - `work_definition_id` 为空时回填父定义 id；若显式传入且与工序父定义不一致 → 抛 `PRODUCTION_SNAPSHOT_MISMATCH`
  - 若 payload 显式传入非空的 `work_definition_revision` / queue 快照且与定义不同 → 抛 `PRODUCTION_SNAPSHOT_MISMATCH`。
- 接入：在 `work_order_operation` 创建/更新写入口（BO 写前拦截器或服务入口，参照 `resource_capability_guard.ResourceCapabilityGuardInterceptor` 模式）调用 `capture_operation_snapshot`，仅填充空值/校验一致性；**写入后不再随定义变更自动重算**；手工步骤不填。若平台无统一 BO 写入口可用，必须在 `meta/services/production_reporting_definition_snapshot.py` 暴露 create helper 并由创建路径调用，禁止散落重复逻辑。
- 同一模块同时提供 §2.6 的 `queue_wait_minutes(previous_finished_at, started_at)` 纯函数（唯一实现）。

**报工排队校验**（`production_reporting_service`）
- 触发时机：生产任务首次报工（任务尚未 `done`/首次进入 `in_progress`）且当前工单工序 `min/max_queue_minutes` 非空、任务非返工（`source_task_id` 为空）。
- 数据来源：
  - 当前工序 = `production_task.operation_id` 对应 `work_order_operation`；
  - 前序工序：复用既有 `_assert_sequence` 的工序顺序解析（`work_definition_sequence` / `seq` 兼容口径）；取前序工序下所有生产任务 `finished_at` 的最大值；
  - 当前开始时间：`tasks.started_at` 若已存在，否则 `MetaRepository.now()`；
  - 任一时刻缺失 / 前序未完成 / 前序任务不存在 / 解析失败 → **fail-open 跳过**。
- 计算：调用 `production_reporting_definition_snapshot.queue_wait_minutes(prev_finish, start)`，`None` 则跳过；不在报工服务内另写 datetime 解析（§2.6）。
  - `min_queue_minutes` 非空且 `wait_minutes < min` → 抛 `InventoryError` code `PRODUCTION_QUEUE_TIME_BELOW_MIN`。
  - `max_queue_minutes` 非空且 `wait_minutes > max` → 抛 `InventoryError` code `PRODUCTION_QUEUE_TIME_EXCEEDED`。
  - 两错误加入 `asset_rule_codes.RULES`（block + trace），details 含 `{task_id, operation_id, wait_minutes, min_queue_minutes, max_queue_minutes}`。
- 校验发生在写账/推进状态之前，失败回滚且轨迹可查（沿用现有报工事务模式）；该项登记为服务例外（§1.3.1），不要搬到 `work_order_service`。

**迁移** `v656__work_order_operation_snapshot.py`
- 按 §2.3 模板幂等为 `work_order_operations` 加 3 列；`verify_conn` 检查列存在；不回溯存量；回滚保留列；不新增索引/FK；`migrate_pg` 可调用。

**测试**
- 元数据：`work_order_operation` 三字段类型/可空/只读语义/详情 UI；`validate_ui_view_config` 通过；`work_definition_operation` YAML `guards` 声明含守卫名与 actions；生成 DDL 含新列。
- 守卫各边界：负值、min>max、queue 越界、只填单侧、全空；缺表 fail-open。
- 快照：显式定义 op → 自动回填 revision/queue/父定义；手工步骤保持空；不匹配拒绝；定义 revision 变更后工单旧快照不变；`queue_wait_minutes` 解析/空值/精确边界单测。
- 报工：min 未满足 / max 超时各阻断；边界相等通过；返工跳过；无前序/无时间戳跳过；未配置队列约束不回归旧测试。

---

### PE-M4 检验计划行绑定工序（P1）

**目标**：让检验计划能表达“该检验特性属于哪条工艺/哪个工序”，提供按工序读取的单一解析服务。

**范围**
- `meta/schemas/inspection_plan_line.yaml`
- `meta/core/guard_registry.py`（`inspection_plan_line_operation_same_definition`）
- 新 `meta/services/work_definition_inspection_resolver.py`
- 迁移 `v657__inspection_plan_line_operation_binding.py`
- 测试

**字段**
| 字段 | 类型 | 可为空 | 说明 |
|---|---|---|---|
| `work_definition_id` | integer | 是 | 适用工艺（`work_definition` 弱引用/值帮助） |
| `operation_id` | integer | 是 | 适用工序（`work_definition_operation` 值帮助；对应列名沿用本表 `operation_id`） |

- 两字段均空 = 通用计划行；仅 `work_definition_id` 非空 = 整条工艺级；`operation_id` 非空 = 工序级（更细）。
- **元数据（M1/M3/M4/M6/M9）**：两字段均按 §2.1 引用字段模板声明 `semantics.display` + `value_help` + `ui`：
  - `work_definition_id` → `target_bo: work_definition`，展示 `code + name`；
  - `operation_id` → `target_bo: work_definition_operation`，展示 `seq + operation_name`；
  - 弱引用：只声明 association/value_help 与守卫，不新增物理外键 relation（M9）；不改 `business_key`/删除策略；
  - `operation_id` 值帮助联动：按所选 `work_definition_id` 过滤；若元数据联动不可配置，前后端以过滤参数实现，守卫兜底；
  - UI 表单/详情增加“适用范围”分组（`fieldGroup: 适用范围`）；索引在 YAML `indexes` 声明并在迁移创建 `idx_inspection_plan_line_definition_op (work_definition_id, operation_id)`。

**守卫** `inspection_plan_line_operation_same_definition`（MD-G16；YAML `guards` 声明 `actions: [crud_create, crud_update]`）
- `operation_id` 非空：
  - `work_definition_id` 必须非空（否则 block，提示同时指定工艺）；
  - 查 `work_definition_operations`，该工序必须存在且其 `work_definition_id` 等于本行 `work_definition_id`，否则 block。
- 相关表缺失时 fail-open；仅 `work_definition_id` 非空、`operation_id` 空 → 通过。

**读取服务** `meta/services/work_definition_inspection_resolver.py`
```python
def resolve_plan_lines_for_operation(ds, work_definition_operation_id) -> dict:
    # {
    #   'work_definition_id': int|None,
    #   'operation_id': int,
    #   'operation_lines': [...],     # 精确绑定该工序的 approved 计划行
    #   'definition_lines': [...],    # 绑定到所属工艺且 operation_id 为空的 approved 计划行
    #   'plan_ids': [...],            # 去重排序后的计划 id
    # }
```
- 仅统计 `inspection_plans.status = 'approved'`；排除 draft/on_hold/obsolete。
- 返回行含 `inspection_plan_line` 原字段 + `plan_id`；按 `(plan_id, line_no)` 确定性排序；不复制特性定义。
- 该服务为只读解析；**不自动创建检验单**（`production_tasks.inspection_id` 仍回链 `inspection` 单，自动建单属质量域后续任务）。
- 报工流程保持现有逻辑：`production_tasks.inspection_id` 非空且无 measurements → `PRODUCTION_MEASUREMENT_REQUIRED`；本任务不改报工入库契约。

**迁移** `v657__inspection_plan_line_operation_binding.py`
- 按 §2.3 模板幂等加 `work_definition_id`、`operation_id` 两列 + 索引；不回溯存量；回滚删除新增索引保留列；`migrate_pg` 可调用。

**测试**
- 元数据：schema 字段类型/可空/value_help/association/UI 分组/索引声明；`validate_ui_view_config` 通过；生成 DDL 含两列与索引。
- 守卫：工序不存在、跨工艺、operation 无 definition 被拒；同工艺通过；仅 definition 通过；全空通过；缺表 fail-open；YAML guards 声明断言。
- resolver：approved 过滤、工序级/定义级拆分、排序稳定、无数据返回空数组、缺表 fail-open。
- 迁移：幂等/verify/回滚、列与索引与 `generated_schema.sql` 一致。

---

### PE-M5 工艺参数口径校准：`process_instruction` 为唯一真源（P1）

**目标**：取消重复建 `operation_parameter` 的计划，校准旧 spec，并补 `process_instruction` 结构化参数守卫，防止“参数写进自由文本/半结构化”。

**范围（文档 + 守卫 + 测试，不建表）**
- `meta/schemas/process_instruction.yaml`（补 YAML `guards` 声明；字段/枚举/索引/PK 沿用既有，不新增字段/不改 UI 结构）
- `meta/core/guard_registry.py`（`process_instruction_parameter_consistency`）
- 旧 spec 校准：按 §2.5 登记表改 `spec-mes-masterdata-2026-11-24.md` §8/§16/T7 与 `research-mes-masterdata-2026-11-24.md` / `tasks-mes-masterdata-2026-11-24.md`；`docs/specs/INDEX.md` 重新生成
- 测试

**口径裁定（写入 spec 与代码注释）**
- 旧 §8 `operation_parameter` 的字段映射：
  - `param_code` → `process_instruction.parameter_code`
  - `name` → `parameter_name`
  - `target_value` → `target_value`
  - `lower_limit`/`upper_limit` → `min_value`/`max_value`
  - `uom_id` → `uom_id`
  - `is_required` → `is_required`
  - `sequence` → `seq`
  - `is_critical`：**本轮不新增字段**（如确需关键参数标记，另行评估；不在参数主数据落第二字段）
- 唯一约束已存在：`(operation_id, parameter_code)` 部分唯一索引 + `(operation_id, seq)` 唯一。
- 实测值仍只落 `measurement_records`，不回写 `process_instructions`。
- 旧 spec §16 分期中 `operation_parameter` 标记为“已被 `process_instruction` 取代（2026-12-18 校准）”，任务表 T7 标记 superseded；`docs/specs/INDEX.md` 重新生成。

**守卫** `process_instruction_parameter_consistency`（MDM M10；schema 已有约束但未注册守卫；YAML `guards` 声明 `actions: [crud_create, crud_update]`）
- `instruction_kind='parameter'`：
  - `parameter_code`、`parameter_name`、`data_type`、`direction` 必填；
  - `data_type='numeric'` 时：`target_value` / `min_value` / `max_value` 若非空须能解析为十进制数；`min_value <= max_value`（两者都填）；
  - `direction='set'` 时 `target_value` 必填；`direction='collect'` 时 `target_value` 可空；
  - `parameter_code` 空或 `parameter_name` 空 → block。
- `instruction_kind='text'`：
  - `parameter_code`、`data_type`、`direction` 必须为空（避免文本指令挂参数半结构化字段；如存量/测试有冲突，先修正夹具）。
- 枚举由 schema 已有 `enum_values` 校验；表缺失时 fail-open。

**测试**
- 合法 parameter numeric set / collect、文本型参数、text 指令通过。
- 缺 parameter_code/name、numeric 非法数字、min>max、set 无 target_value、text 带参数属性被拒；缺表 fail-open。
- schema 断言：YAML guards 声明该守卫名与 actions；schema 中不存在 `operation_parameter`/`operation_parameters` 表；生成 DDL/租户表清单无新增。
- 旧 spec 校准按 §2.5 表验收（文档 diff/注记检查）。

---

### PE-M6 派工校验接缝：技能等级 + 设备校准/寿命（P1）

**目标**：把已有技能与设备主数据接进 `validate_assignment`，让派工可阻断不合格资源（默认对旧调用兼容，但提供阻断策略且接入生产写入入口）。

**范围**
- `meta/services/resource_matching_service.py`（`validate_assignment`，唯一实现；不另建 validator）
- `meta/services/equipment_masterdata_service.py` 读取（实时调用 `resolve_calibration_status` / 派生 `life_block`，不读过期存储投影；S2/S10）
- 可能的 `resource_assignments` BO 写前拦截器/服务入口（按现有框架）
- 测试

- **元数据/SSOT**：本任务不新增 YAML 字段/守卫；技能最低等级以 `operation_resource_requirement.min_level` 为真源（S6），等级读取经 `skill_holding_adapter`（S6）；服务组合逻辑按 §1.3.1 登记，不在 `work_order_service` / UI 再实现一份。

**契约**
1. `validate_assignment` 增加关键字参数（保持已有参数兼容）：
   ```python
   def validate_assignment(conn, work_order_operation_id, resource_id,
                           planned_start, planned_end,
                           planned_qty=None, max_qty=None,
                           allow_overlap=False, exclude_assignment_id=None,
                           skill_policy='warn',       # 'warn' | 'block'
                           enforce_equipment=True) -> dict:
   ```
2. **技能等级解析**：
   - 若 `work_order_operation.required_skill_id` 非空：
     - 经 `skill_holding_adapter.get_resource_skill_level` 取 `planned_start[:10]` 的有效等级（人员读 `person_skills`，非人员读 `resource_capabilities`，过期自动排除；沿用适配层）。
     - 解析最低等级：若存在 `work_definition_operation_id`，查 `operation_resource_requirements` 中 `operation_id = work_definition_operation_id` 且 `required_skill_id = required_skill_id` 的 `MAX(min_level)`；无配置/缺表 → 不设最低等级（仅要求有技能记录）。
     - `level is None` → warning `SKILL_NOT_VERIFIED`；
     - `min_level` 存在且 `level < min_level` → warning `SKILL_BELOW_MIN_LEVEL`（details 不塞 warning 字符串里；结果新增可选 `skill_level`/`required_min_level` 字段，保持 `warnings` 列表为 code 字符串兼容旧测试）。
     - `skill_policy='block'` 时，上述任一违规改为抛 `ResourceMatchingError`（code 同名字符串），错误消息含所需/实际等级；`warn` 默认行为保持旧测试不变。
3. **设备校准/寿命**：
   - `enforce_equipment=True` 时，按 `resource_id` 查 `equipment`（缺表 fail-open）：
     - 调用 `equipment_masterdata_service` 计算 `calibration_status` / `life_block`（以 `planned_start` 日期为 as_of）；
     - `calibration_block`（overdue）→ 抛 `ResourceMatchingError(..., 'EQUIPMENT_CALIBRATION_OVERDUE')`；
     - `life_block`（`life_used >= life_limit`）→ 抛 `ResourceMatchingError(..., 'EQUIPMENT_LIFE_EXCEEDED')`；
     - 无设备记录/字段缺失 → 不阻断。
   - 与旧行为关系：只有 `equipment` 存在且字段有效才触发阻断；未配置校准/寿命的旧夹具不受影响。
4. **入口**：在 `resource_assignments` 的生产写入入口（优先 BO 写前拦截器，目标对象 `resource_assignment`，创建/更新 action）以 `skill_policy='block'` 调用 `validate_assignment`；若仓库暂无该入口，则在 `resource_matching_service` 增加薄包装 `create_validated_assignment(conn, ...)` 并在测试中覆盖，不直接在 UI 旁路写表。拦截器仅在目标 action/对象命中时执行，不改变其它域。

**测试**
- 技能缺失/低于 min_level 在 `skill_policy='warn'` 下返回 warning；`block` 下抛对应 code；人员 `person_skills` 过期被排除；非人员 `resource_capabilities` 正常。
- equipment overdue / life 超限阻断；合法/字段为空不阻断；设备表缺失 fail-open。
- 旧 `test_resource_matching_service.py`、`test_skill_holding_adapter.py` 全部通过。

---

### PE-M7 日历/可用性/停机纳入分配校验（P2）

**目标**：复用已有 `resource_matching_service` 日历/可用分钟/覆盖逻辑，把“班次外、不可用时段、设备停机重叠”变为分配硬约束；未配置资源仍兼容。

**范围**
- `meta/services/resource_matching_service.py`（唯一实现，§1.3.1）
- 复用 `equipment_downtime` / `resource_availability` 读取（S7）
- 测试

- **元数据/SSOT**：不新增 YAML 字段/守卫；`calendar`/`shift`/`resource_availability`/`equipment_downtimes` 为既有唯一真源（S7）；不重写窗口算法、不在 `resource_group`/`equipment` 复制可用性布尔字段。

**规则**
1. `validate_assignment` 增加关键字参数 `enforce_availability: bool = True`。
2. **班次/日历窗口**（仅当资源配置了 `calendar_id` 或存在有效 `resource_availability` 覆盖时生效）：
   - 使用现有 `resolve_resource_calendar` / `shift_windows_for_date` / `availability_overrides` / `_resource_windows` 的组合结果，按计划起止跨越的自然日检查覆盖；
   - 计划时间窗存在完全不可用或不连续覆盖 → 抛 `ResourceMatchingError(..., 'ASSIGNMENT_OUTSIDE_AVAILABILITY')`；
   - 无 `calendar_id` 且无可用性覆盖 → 跳过（不强制）。
   - 不得在 PE-M7 重写一套班次/覆盖算法；仅调用现有函数。
3. **设备停机**（当 `resource_id` 对应 `equipment` 且 `equipment_downtimes` 表存在）：
   - 查 `start_at < planned_end AND (end_at IS NULL OR end_at > planned_start)` 的停机区间（按现有时间格式规范化）；
   - 有重叠 → 抛 `ResourceMatchingError(..., 'EQUIPMENT_DOWNTIME_CONFLICT')`；
   - 无设备/无停机表 → 跳过。
4. **资源可用性覆盖**：`availability_type` 为不可用的覆盖窗口与计划窗重叠 → 按规则 2 阻断；可用覆盖可以扩班（沿用现有 `availability_overrides` 语义）。
5. 与 PE-M6 校验顺序：资源存在/启用 → 组归属 → 时间窗合法/重叠 → 数量 → 技能 → 设备校准/寿命 → 班次/可用性 → 设备停机。每步抛错 code 独立。

**测试**
- 有日历资源：安排在白班窗口内通过；跨班次/休息时间/不可用覆盖阻断；无日历资源通过。
- 设备停机重叠阻断、边界相接（`end_at == planned_start`）不阻断；无停机表 fail-open。
- 现有 `resource_matching_service` 与排班相关测试无回归。

---

### PE-M8 迁移、治理门禁与验收收口（P2）

**目标**：保证 PE-M1～PE-M7 的元数据、迁移、文档、租户/分层门禁与测试一致。

**范围**
- `meta/schemas/generated_schema.sql`（`python -m meta.tools.sync_schema --generate` 或项目现行命令）
- 迁移 `v620` / `v621` / `v622`（按实施时序号顺延）
- 新测试文件：
  - `meta/tests/test_mes_masterdata_followup.py`（schema、守卫、迁移幂等）
  - `meta/tests/service/work/test_mes_execution_followup.py`（原因码、快照、PQT、检验 resolver、派工校验）
- 旧 spec 校准与 `docs/specs/INDEX.md`（`python scripts/gen_specs_index.py`）
- 全量相关测试

**治理检查**
1. 元数据门禁全量执行并记录结果：
   ```powershell
   python -m meta.tools.sync_schema --generate
   python -m meta.tools.sync_schema --generate --source postgresql
   python -m meta.tools.declaration_gate
   python -m meta.tools.schema_lint
   python tools/gen_tenant_tables.py --check
   python tools/gen_uid_type_codes.py --check
   python -m meta.tools.validate_ui_view_config
   ```
   确认 `sync_schema --check` / schema 单一真源测试 0 漂移、枚举种子测试通过；无新增 tenant tables。
2. `tenant_paths_all`：本次新增查询若涉及租户表必须走租户封装；**不改 `tenant_raw_sql_baseline.json` 指纹**（本规格不允许新增租户表）。
3. 分层门禁：不新增 `meta/core` 对 `meta/services` 的反向依赖；`equipment_masterdata_service` 等放在 services，纯函数可放 core 但不得反向 import services（遵循现有 layering 测试；不修改 `layering_baseline.json`）。
4. 文档：严格按 §2.5 旧 spec 校准登记表逐项完成，不重复/不漏改；`docs/specs/INDEX.md` 用 `python scripts/gen_specs_index.py` 重新生成并确认本 spec 可检索。
5. 运行并记录：
   - `test.py --file meta/tests/test_mes_masterdata_followup.py`
   - `test.py --file meta/tests/service/work/test_mes_execution_followup.py`
   - 既有 `test_mes_masterdata.py`、`test_resource_matching_service.py`、`test_skill_holding_adapter.py`、`test_production_version_schema.py`、`test_work_order_operation_trace.py`、报工 D 系列测试
   - 迁移幂等矩阵/相关 schema 测试
6. 如新增 `asset_rule_codes` 错误码影响消息目录测试，同步补登记。
7. 元数据/SSOT 自查清单：
   - 5 个新守卫均已注册 + YAML `guards` 声明含 `name`/`actions`；
   - 所有新字段具备 `semantics`/`value_help`/`ui` 且进 `ui_view_config`；
   - 新字段类型/默认/枚举/索引与 `generated_schema.sql`、迁移一致；
   - 未新增 `operation_parameter`/`tool`/`work_center`/`production_line` 表，未复制 `reason_code` scope 列表或日期比较实现。

---

## 4. 实施顺序与依赖

| 阶段 | 任务 | 依赖 | 说明 |
|---|---|---|---|
| 1 | PE-M1 | 无 | P0，范围小，先收口原因码（含测试夹具） |
| 2 | PE-M5 | 文档/口径 | 先校准参数 SSOT，避免后续误建 `operation_parameter` |
| 3 | PE-M2 | 无 | 设备校准/寿命字段、服务、守卫、v620 |
| 4 | PE-M3 | PE-M2 独立 | 快照/队列守卫/报工 PQT，v621 |
| 5 | PE-M4 | 无 | 检验计划绑定/resolver，v622 |
| 6 | PE-M6 | PE-M2 | 派工校验接缝：技能 + 设备合规 |
| 7 | PE-M7 | PE-M6 | 班次/可用性/停机校验，放最后避免同时改变多条校验顺序 |
| 8 | PE-M8 | PE-M1～M7 | schema 生成、门禁、旧 spec 校准、索引 |

## 5. 风险与已知限制

1. **旧测试夹具影响**：PE-M1 严格校验后，若测试夹具使用任意字符串报废原因会失败；必须改为允许 scope 的已存在 code 或保留无表 fail-open 场景，不能通过删校验规避。
2. **`process_instruction` 既有数据**：PE-M5 守卫可能暴露历史/测试中 `instruction_kind='text'` 却带参数字段的行；实施时先跑 `test_mes_masterdata` 与 routing/measurement 相关测试定位并修正夹具，不改存量真实数据。
3. **快照写入入口**：若平台对 `work_order_operation` 无统一 service 创建路径，需通过 BO 写前拦截器接入；若拦截器无法可靠区分创建/更新，确保“更新不覆盖已有非空快照，仅当来源工序变化时重算”，并有测试。
4. **日期语义**：`overdue` 以自然日 `due_date < as_of` 判断；`due_soon` 含当天至 +30 天（到期当天为 `due_soon`）；超过 30 天为 `valid`。测试固定日期，避免依赖系统时钟。
5. **生命周期投影**：`equipment.calibration_status` 存量投影可能过期；所有派工判断必须调用实时 `compute/resolve_calibration_status`，不得只读存储字段。`refresh_calibration_status` 仅用于列表/报表投影。
6. **未自动建检验单**：PE-M4 只解决主数据挂接与解析，不改变质量检验单生成流程；后续若需“报工自动按工序建检验单”，另立质量域 spec。
7. **批次谱系/报工冲销/实际工时**：属于生产执行规则模型 P2，不在本规格，避免与主数据变更混提。
8. **元数据漂移**：本规格改动 4 个既有 schema，若只改服务/SQL 不改 YAML 或未跑 `validate_ui_view_config`，会出现“字段可用但 UI 不可见/不可筛”或迁移/DDL 不一致；每个切片必须按 §2.1 门禁执行，PE-M8 做最终对比。
9. **SSOT 边界回退**：实施中最易回退的点是把 `reason_codes` scope 列表、30 天校准窗口、队列等待解析、班次窗口算法再各写一份；评审时以 §1.2/§1.3.1 表为准，发现第二实现即打回。

## 6. 待确认决策（实施前确认）

| # | 决策 | 建议 | 影响 |
|---|---|---|---|
| D1 | 生产报废原因允许 scope 是否含 `wms`/`common` | 允许 `production/wms/common`；v365 种子已含 production/wms/common 相关码，无需新增 seed | 影响 PE-M1 value_filter 与服务校验 |
| D2 | `calibration_due_at` 空时 `calibration_status` 存 `not_required` 还是 null | YAML 字段保持可空、不设默认；服务实时计算在 due_at 空时返回 `not_required`；刷新投影写 `not_required`；读取不依赖存储值 | 影响 UI 筛选与测试期望 |
| D3 | 工单工序快照写入口 | 优先 BO 写前拦截器；否则统一 service helper | 影响 PE-M3 接入方式 |
| D4 | 排队时间违规是否硬阻断 | min 与 max 均 block（仅配置时生效） | 影响报工错误码与业务接受度 |
| D5 | `equipment.life_limit` 是否要求 `asset_class in TOOL/METER` | 不强制 asset_class；仅要求 uom 组与正数 | 兼容计量/工装共用设备 |
| D6 | 派工入口技能策略默认 | `validate_assignment` 默认 `warn` 兼容；生产写入口显式 `block` | 影响旧调用兼容性 |
| D7 | PE-M7 无日历资源的语义 | 无日历=不限制，有日历才硬校验 | 避免存量资源被全部拦截 |

## 7. 全局验收矩阵（DoD）

| 编号 | 验收标准 | 证据 |
|---|---|---|
| AC-1 | 5 个新守卫全部注册、schema YAML 声明（name + actions），合法/非法/缺表 fail-open 用例通过 | `test_mes_masterdata_followup.py` + schema 断言 |
| AC-2 | 3 个迁移按 §2.3 模板可重复执行，`verify_conn=True`，回滚不误删，列/索引与 `generated_schema.sql` 一致，PG 入口可调用 | 迁移测试 |
| AC-3 | 报工无效/停用/越权 scope 报废原因被阻断并可追踪；合法 scope 通过 | PE-M1 测试 |
| AC-4 | 设备非 TOOL/METER 填校准字段被拒；寿命字段/单位/阈值校验生效；`life_used` 仅服务层写 | PE-M2 测试 |
| AC-5 | 工序队列字段约束生效；工单工序快照/不漂移；PQT 阻断与跳过错例覆盖 | PE-M3 测试 |
| AC-6 | 检验计划行按工序/工艺绑定，resolver 只返回 approved 且拆分正确 | PE-M4 测试 |
| AC-7 | 旧 spec 中 `operation_parameter` 已标记被 `process_instruction` 接管；无新增 `operation_parameters` 表 | 文档 diff + schema lint |
| AC-8 | `validate_assignment` 支持技能 warning/block 与设备合规阻断；默认兼容旧测试 | PE-M6 测试 + 既有测试 |
| AC-9 | 班次/可用性/停机约束与 fail-open 语义通过测试 | PE-M7 测试 |
| AC-10 | §2.1 元数据门禁全部通过（`declaration_gate`/`schema_lint`/`validate_ui_view_config`/tenant/uid 检查）；`sync_schema` 0 漂移；无新增租户表；不修改 layering / tenant baseline | 治理命令输出 |
| AC-11 | 旧 spec 按 §2.5 登记表完成校准；`docs/specs/INDEX.md` 同步，本 spec 可检索 | 文档 diff + `gen_specs_index.py` |
| AC-12 | 禁直接 pytest/L1、提交后 `git log --oneline -1` 验证 | 执行记录 |
| AC-13 | 新增字段全部具备完整元数据（类型/约束/枚举/`semantics`/`value_help`/`ui`/`ui_view_config`），派生字段只读且服务唯一写方 | schema 断言测试 + UI 校验 |
| AC-14 | SSOT 无第二实现：无 `operation_parameters`/`tool` 表；reason scope、30 天校准窗口、排队等待解析、班次窗口算法均仅一处定义 | code review + 测试 |
