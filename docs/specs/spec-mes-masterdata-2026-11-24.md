# MES 主数据实现规格（P1 / P2）

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：工序技能/设备要求真源为 `operation_resource_requirement`（`required_skill_id + min_level`）；HCM `skill_requirement` 仅服务岗位/人员资格，不含工序 scope；`calendar`/`calendar_shift`/`shift`/`resource_availability` 各自真源，不合并；原因码唯一全局字典为 `reason_code`。不改写下方历史结论。

> v1.5 · 2026-11-25 · 性质：实现规格（本文为准）
> 上游研究：[Fusion MES 主数据](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-mes-masterdata-2026-11-24.md) · [Siemens MES 主数据](file:///d:/filework/excel-to-diagram/docs/specs/research-mes-masterdata-2026-11-24.md) · [Fusion MES 事务](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-mes-2026-11-24.md) · [四家头部产品二次研究](file:///d:/filework/excel-to-diagram/docs/specs/research-mes-leaders-2026-11-24.md) · [跨行业：流程/换线/工装寿命/批次控制](file:///d:/filework/excel-to-diagram/docs/specs/research-mes-process-crossindustry-2026-11-24.md)
> 范围：制造主数据（工艺/资源/设备/原因码/参数/批次控制），不含工单执行事务。
> 原则：能扩展不新建；能复用不重复；标准工序、产线、工装、配方都不建独立表。
>
> **v1.1 变更**：并入二次研究 R1–R4；新增 §14 单一事实裁定 SS1–SS12（含总则优先级）；新增 MD-G11–G16；新增 §18 跨文档修订 XD-1/XD-2；删除 v1.0 §2 中冗余的 `work_definition.source_standard_operation_id`（来源唯一在工序行）。
>
> **v1.2 变更**：新增 §0.1 适用行业与边界；`items` 补批次/序列号控制（R5，P1）；`equipment` 补寿命上限（R6，P2）；新增 SS13–SS16（批次控制 / 工装寿命 / 换线矩阵 / 流程网络）；新增 MD-G18–G21；换线矩阵与流程网络定为 P3 触发项，只留最小模型不实现。
>
> **v1.3 变更**：新增 §20 元数据实现约定（MD-M1–MD-M10）、§21 新增字段元数据清单、§22 Schema Lint 项、§23 种子与初始化、§24 实现任务分解；布尔字段统一 `is_*` 前缀（`is_count_point` / `is_auto_transact` / `is_available_24h`）；明确投影字段两种写入通道的标注规则（专用通道 `readonly_always` vs 通用 update 钩子三件套）。

---

> **v1.4 变更**：新增 §25 实现裁定 D-1–D-5——实测发现 4 组新增字段与既有字段同义（`effective_*`↔`valid_*`、`cost_share_pct`↔`cost_allocation_pct`、`operation_id`↔`operation_seq`、`lot/serial_control`↔`batch/serial_tracked`），按单一事实原则一律复用；本轮实际改动面收敛为 7 个 YAML + 1 个新建 + 1 个枚举迁移。
>
> **v1.5 变更**：对「工艺定义网络 / 项目计划网络 / 工单执行层 / 任务编排网络」四层做单一事实审计（T10–T15 未引入第二真源，缺口集中在跨层接缝）。新增 §26 裁定 D-6–D-9：工序状态投影唯一写入口、`seq`→`deps` 顺序物化、守卫默认值单一来源、baseline/种子/文档质量门；新增 MD-G22、XD-6/XD-7、LINT-8；§24 追加 T16–T20。
>
> **v1.6 变更（2026-12-18 MES 主数据 followup 校准，PE-M5）**：§8 `operation_parameter` 不再新建，**已被既有 `process_instruction(instruction_kind='parameter')` 取代**；字段映射见 `spec-mes-masterdata-followup-2026-12-18.md` PE-M5；任务表 T7 同步标记 superseded。

## 0. 结论与影响面

| 类别 | 数量 | 对象 |
|---|---|---|
| 新建 | 2 | `reason_code`（P1）、`operation_parameter`（P2） |
| 扩展 | 10 | `work_definition`、`work_definition_operation`、`work_definition_item_requirement`、`operation_resource_requirement`、`work_definition_operation_output`、`resource_capacity`、`inspection_plan_line`、`equipment`（P2）、`resource_group`（枚举）、`items`（批次控制，P1） |
| 复用 | 10 | `item`、`item_structure`、`resource`、`resource_group`、`resource_rate`、`resource_capability`、`skill`、`calendar`、`shift`、`uom` |
| 明确不建 | 7 | Standard Operation 表、Production Line 表、Tool/Die 表、Operation Item 表、Supplier Operation 表、Recipe/Formula 表（用 `definition_kind=recipe`）、Control Recipe 表（属批次事务） |
| P3 触发项（只留模型，不实现） | 2 | `changeover_matrix`（换线矩阵）、`operation_dependency`（流程网络） |

**关键判断（v1.1 定稿）**：

1. 标准工序 = `work_definition.definition_kind` 新增枚举值 `standard_operation`，**不加布尔字段**。
2. 产能属性统一落 `resource_capacity`；`resource.capacity_*` 降级为「未配置分时段产能时的标称兜底」，见 SS1。
3. 工序物料在 `work_definition_item_requirement` 加 `operation_id`，**不建 operation_item 表**。
4. 不建 `yield_pct`：产出用 `output.qty` 表达（沿用既有决定）。
5. 工位/工作单元用 `resource_group.group_kind` 枚举表达（补 `station` / `work_unit`），**不建 Station 表、不把 station 当 location**。
6. 工装台账唯一在 `equipment`（`asset_class=TOOL`），排产主体唯一在 `resource`，两者经 `equipment.resource_id` 1:1 关联，见 SS4。
7. 排队时间区间用 `work_definition_operation.min_queue_minutes/max_queue_minutes` 表达，`queue_minutes` 仍是计划基准值，见 SS5。
8. 配方/称重参数属主数据，落 `operation_parameter`（P2），实测值落 `measurement_record`，见 SS8。
9. 批次/序列号控制是**物料主数据开关**（`items.lot_control` / `serial_control`），不是库存事务属性，见 SS13。
10. 工装寿命：上限是主数据（`equipment`），已用计数是投影，见 SS14。
11. 配方分层遵循 ISA-88：`work_definition(recipe)` 只对应 **Master recipe**；General/Site 用 `org_id` + `revision`，Control recipe 属批次事务，不入主数据。

---

## 0.1 适用行业与边界

| 行业 / 场景 | 支持度 | 已覆盖 | 缺口 | 触发动作 |
|---|---|---|---|---|
| 离散装配 / 加工 | 高 | routing、工序、工序物料、资源与工位、标准工序、PQT | 无结构性缺口 | — |
| 按订单配置 CTO | 高 | `items.variant_*`、`item_structure` 可选/替代/可配置属性 | 无 | — |
| 流程（化工/食品/涂料/医药） | 中 | `definition_kind=recipe`、`operation_parameter`、`batches`、批次属性、`uom_conversion`、物料效期 `shelf_life_days` | 工序网络、换线/清洗矩阵、洁净状态 | P3 评估 |
| 混合（前段流程 + 后段装配） | 中高 | recipe + routing 同表不同 kind | 同上 | P3 评估 |
| 大批量重复制造 | 中 | `work_unit` / `station` | takt（节拍）主数据 | P3 评估 |
| 项目型 / ETO | 低 | 物料 + 工艺 | 项目号 / WBS 不在主数据 | 订单层解决 |
| 半导体 / 制药合规 | 低 | 参数、检验计划 | SPC、eBR、载具级 genealogy | 不做 |

**行业差异的承载机制**（不在表结构里硬编码行业）：`attribute_definition` + `attribute_scope` + `item_attribute_values` / `batch_attribute_values` 三层 EAV；新增行业属性（浓度、粘度、洁净等级、法规类别）不需改表。这是跨行业能力的主要来源。

**明确不做**：独立 Recipe/Formula 表、Control Recipe 表、Tool/Die 表、洁净状态模型、eBR/MBR、21 CFR Part 11、SPC、OEE、载具级 genealogy、项目 WBS。

## 1. `reason_code`（新建，P1）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `scope` | string(20) | 是 | `production` / `quality` / `wms` / `transport` / `common` |
| `code` | string(30) | 是 | 原因码；scope 内唯一 |
| `name` | string(100) | 是 | 名称 |
| `category` | string(30) | 否 | `scrap` / `reject` / `deviation` / `downtime` / `exception` |
| `description` | string(255) | 否 | 说明 |
| `is_active` | boolean | 是 | 默认 true |
| `sort_order` | integer | 否 | 排序 |

- 唯一键：`(scope, code)`；索引：`(scope, category, is_active)`。
- 全局字典，**无 `org_id`、不进租户表**。
- 引用方：`production_task.scrap_reason_code`、`task_exception.reason_code`、`transport_handover.discrepancy_code`。
- 引用方式见 SS9：业务表保存 `reason_code` 快照 + 可选 `reason_code_id`，禁止自由文本。

---

## 2. `work_definition`（扩展，P1）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `effective_from` | datetime | 否 | 空 | 生效时间；空表示立即生效 |
| `effective_to` | datetime | 否 | 空 | 失效时间；空表示长期有效 |

- `definition_kind` 枚举新增 `standard_operation`。
- 约束：
  - `definition_kind=standard_operation` → `item_id` 必须为空；
  - `definition_kind=routing` → `item_id` 必填（既有规则不变）；
  - `definition_kind=standard_operation` 不可被工单直接引用。
- 唯一键 `(code, revision)` 不变；标准工序也走 revision。
- **不新增** `source_standard_operation_id`：一条工艺引用多个标准工序，来源只能在工序行表达（SS5）。
- 生命周期与排程有效期分离，见 SS10。

---

## 3. `work_definition_operation`（扩展，P1 / P2）

| 字段 | 类型 | 必填 | 默认 | 期 | 说明 |
|---|---|---|---|---|---|
| `source_standard_operation_id` | integer | 否 | 空 | P1 | 引用的标准工序（`work_definition.id`） |
| `is_referenced` | boolean | 是 | false | P1 | true = 仍引用标准工序；false = 已脱钩 |
| `is_count_point` | boolean | 是 | true | P1 | 是否报工点 |
| `is_auto_transact` | boolean | 是 | false | P1 | 是否自动过账 |
| `is_outside_processing` | boolean | 是 | false | P1 | 外协标记；P1 仅标记，不建外协链 |
| `min_queue_minutes` | number | 否 | 空 | P2 | 最小排队时间（PQT 下限） |
| `max_queue_minutes` | number | 否 | 空 | P2 | 最大排队时间（PQT 上限）；空 = 无上限 |

- 既有 `setup_minutes` / `teardown_minutes` / `run_minutes` / `queue_minutes` / `move_minutes` / `travel_minutes` / `qty_per` 复用，不重复设计。
- 约束：
  - 2026-12-18 校准（PE-M3）：`min_queue_minutes` / `max_queue_minutes` 字段已存在，已补 MD-G12 守卫 `work_definition_operation_queue_window`、`work_order_operation` 快照与报工排队校验；
  - `is_referenced=true` → `source_standard_operation_id` 非空，且目标 `definition_kind=standard_operation`；
  - `is_referenced=false` 时保留 `source_standard_operation_id` 作为来源痕迹；
  - `is_count_point` 与 `is_auto_transact` 互斥；
  - `min_queue_minutes ≤ queue_minutes ≤ max_queue_minutes`（后两者非空时），见 MD-G12。

---

## 4. `work_definition_item_requirement`（扩展，P1）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `operation_id` | integer | 否 | 空 | 归属工序；空表示定义级物料（首工序投料） |
| `is_adhoc` | boolean | 是 | false | 非 BOM 组件（临时物料） |
| `substitute_group` | string(30) | 否 | 空 | 替代组；同组内可互换 |
| `supply_type` | string(20) | 否 | `push` | `push` / `pull`（拉式/倒冲） |

- 约束：
  - `operation_id` 必须属于同一 `work_definition_id`；
  - `is_adhoc=true` 时必须指定 `operation_id`；
  - `substitute_group` 非空时，同工序同组至少 2 行；
  - `qty_per` 与 `uom_id` 规则不变（既有）。
- 与 BOM 的语义边界见 SS6：本表是「工艺消耗」，`item_structure_line` 是「产品结构」，不做数值相等校验。

---

## 5. `operation_resource_requirement`（扩展，P1）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `usage_per_unit` | number | 否 | 空 | 每单位产出的资源用量（工时/次数） |
| `usage_uom_id` | integer | 否 | 空 | 用量单位；空表示按 `qty` 的默认单位 |

- 既有 `role`、`qty`、`required_skill_id`、`min_level`、`is_primary`、`priority`、`lead_time_days`、`substitute_group`、`replacement_group` 复用。
- 工装在该表用 `role='tool'` + `resource_id` 指向工装资源；台账在 `equipment`，见 SS4。
- 约束：`usage_per_unit > 0`；`usage_uom_id` 必须属 TIME/COUNT 组。
- 资源费率仍在 `resource_rate`，本表**不存费率**（M6）。

---

## 6. `work_definition_operation_output`（扩展，P2）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `cost_share_pct` | number | 否 | 空 | 联产品/副产品成本分摊比例 |

- `output_type`、`is_primary`、`qty`、`qty_uom_id` **已存在**，不重复设计。
- 约束：
  - 同工序 `is_primary=true` 至多一条；
  - 同工序非主产出的 `cost_share_pct` 合计 = 100（全空表示不分摊）。

---

## 7. `resource_capacity`（扩展，P1）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `is_available_24h` | boolean | 是 | false | 是否 24 小时可用 |
| `efficiency_pct` | number | 否 | 100 | 效率百分比（1–100） |
| `hours_per_day` | number | 否 | 空 | 非 24h 时每日可用小时数 |

- 既有 `capacity_category`、`capacity_uom_id`、`capacity_per_day`、`capacity_units`、`utilization_pct`、`valid_from`、`valid_to` 复用。
- 唯一键按既有 `(resource_id | resource_group_id, capacity_category, valid_from)` 维度，不新增。
- 约束：`efficiency_pct` ∈ [1,100]；`is_available_24h=true` 时 `hours_per_day` 必须为空。
- 与 `resource.capacity_*` 的优先级见 SS1。

---

## 8. `operation_parameter`（新建，P2）

> **2026-12-18 校准（PE-M5）**：本对象**取消新建**，已被既有 `process_instruction`（`instruction_kind='parameter'`，字段 `parameter_code/parameter_name/data_type/direction/target_value/min_value/max_value/uom_id/is_required/seq`）接管为工序参数唯一真源；`is_critical` 本轮不新增字段。实测值仍只落 `measurement_record`。下方历史字段表仅作对照保留，不再建 `operation_parameters` 表/租户表。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `work_definition_operation_id` | integer | 是 | 归属工序 |
| `param_code` | string(40) | 是 | 参数编码；工序内唯一 |
| `name` | string(100) | 是 | 参数名 |
| `target_value` | string(60) | 否 | 目标值（兼容数值/文本） |
| `lower_limit` / `upper_limit` | string(60) | 否 | 上下限 |
| `uom_id` | integer | 否 | 单位；数值型必填 |
| `is_critical` | boolean | 是 | 关键参数（默认 false） |
| `is_required` | boolean | 是 | 是否必录（默认 true） |
| `sequence` | integer | 否 | 采集顺序 |

- 唯一键：`(work_definition_operation_id, param_code)`。
- 实测值落 `measurement_record`，**不回写本表**（SS8/SS12）。

---

## 9. `inspection_plan_line`（扩展，P2）

> **2026-12-18 校准（PE-M4）**：本扩展已落地；字段名保持 `work_definition_id` / `operation_id`；为弱引用（association + value_help + 守卫 `inspection_plan_line_operation_same_definition`，不新增物理 FK）；配置了工序级行时仍要求 `operation_id` 非空时与 `work_definition_id` 同工艺；两字段都空仍表示通用计划行。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `work_definition_id` | integer | 否 | 挂工艺 |
| `operation_id` | integer | 否 | 挂工序（更细） |

- 二者至少一个非空；都空表示通用检验计划。
- `operation_id` 非空时必须与 `work_definition_id` 同属一条工艺。
- 不复制特性定义；特性仍归 `inspection_characteristic`（M10）。

---

## 10. `equipment`（扩展，P2）

> **2026-12-18 校准（PE-M2）**：校准 2 字段 + 寿命 4 字段及守卫 MD-G15/G19/G20 已落地（`equipment_calibration_consistency` / `equipment_life_consistency`，迁移 `v620`）；`calibration_status` 判定窗口 30 天，`due < as_of` 为 `overdue`，到期当天按 `due_soon`；`life_used` 仅由 `equipment_masterdata_service.record_life_usage` 累加；排产/派工实时调用 `equipment_masterdata_service` 计算，不依赖可能过期的存储投影。

| 字段 | 类型 | 必填 | 默认 | 期 | 说明 |
|---|---|---|---|---|---|
| `calibration_due_at` | datetime | 否 | 空 | P2 | 下次校准到期时间；仅计量/工装/仪表类适用 |
| `calibration_status` | string(20) | 否 | 空 | P2 | `not_required` / `valid` / `due_soon` / `overdue`；投影字段 |
| `life_limit` | integer | 否 | 空 | P2 | 工装寿命上限（次数或时长，按 `life_uom_id`） |
| `life_uom_id` | integer | 否 | 空 | P2 | 寿命计量单位（COUNT / TIME 组） |
| `life_warn_pct` | number | 否 | 80 | P2 | 预警阈值百分比（1–100） |
| `life_used` | integer | 否 | 0 | P2 | 已用计数；**派生投影**，由使用/维修事务累加，表单不可编辑 |

- `asset_class` 已有 `TOOL` / `METER`，不新增枚举。
- `calibration_status` / `life_used` 均由服务层写入，**表单不可编辑**（沿用既有 `operational_status` 投影模式）。
- 寿命上限是主数据，已用计数是运行累计的投影；二者不得互相推导（SS14）。
- 与排产的连接：`equipment.resource_id` → `resource` → `operation_resource_requirement.resource_id`；排产/开工校验在资源可用性判定时读取 `calibration_status` 与寿命状态，见 SS4。
- 校准记录、校准规程、寿命明细不建表；如后续需要，走保养/校准域，不在本规格。

---

## 11. `resource_group`（扩展枚举，P1）

`group_kind` 枚举新增：

| 值 | 含义 | 层级位置 |
|---|---|---|
| `station` | 工位：不可再拆的作业点 | 叶子节点 |
| `work_unit` | 工作单元：产线内一段可独立排产的作业段 | 叶子/中间节点 |

- 既有 `work_center` / `crew` / `pool` / `fleet` / `site_group` 不变。
- 层级唯一走 `parent_group_id`（`membership_mode` 既有），不新增关系表。
- **station 不是 location**：物理位置仍由 `location_id` 表达；station 是组织/排产维度，见 SS3。

---

## 12. 关系与基数

| 关系 | 基数 | 实现 |
|---|---|---|
| work_definition → operation | 1:N | 现有 |
| work_definition → item_requirement | 1:N | 现有 |
| operation → item_requirement | 1:N | 新增 `operation_id` |
| operation → resource_requirement | 1:N | 现有 |
| operation → output | 1:N | 现有 |
| operation → parameter | 1:N | P2 新表 |
| standard_operation → operation | 1:N | `source_standard_operation_id` |
| work_definition → inspection_plan_line | 1:N | P2 弱引用 |
| reason_code → 各业务表 | 1:N | 弱引用（code 快照 + 可选 id） |
| equipment → resource | 1:1 可选 | `equipment.resource_id` 唯一 |
| resource_group → resource / 子组 | 1:N | 现有 `parent_group_id` |

---

## 13. 单一事实矩阵（M1–M12）

| # | 事实 | 唯一权威 | 禁止 |
|---|---|---|---|
| M1 | 标准工序 | `work_definition.definition_kind='standard_operation'` | 另建标准工序表 |
| M2 | 工序引用关系 | `operation.source_standard_operation_id` + `is_referenced` | 复制标准工序资源到工序 |
| M3 | 工序物料归属 | `item_requirement.operation_id` | 另建 operation_item 表 |
| M4 | BOM 标准用量 | `item_structure_line.qty_per` / `fixed_qty` | 工序物料再写一份「标准用量」 |
| M5 | 产能与效率 | `resource_capacity` | 工序或工作中心再存一份 |
| M6 | 资源费率 | `resource_rate` | 工序资源要求里存费率 |
| M7 | 产出类型 | `output.output_type` / `is_primary` | 联产品另建表 |
| M8 | 参数定义 | `operation_parameter` | 写进 `process_instruction` 文本 |
| M9 | 原因码 | `reason_code` | 各表自由文本 |
| M10 | 质量特性 | `inspection_characteristic` | 工艺或工单复制特性 |
| M11 | 批次/序列号控制 | `items.lot_control` / `serial_control` | 库存、工艺、工单再存开关 |
| M12 | 工装寿命上限 | `equipment.life_limit` + `life_uom_id` | 另建工具表或按工序写死寿命 |
| M13 | 工艺网络 | `operation_dependency`（P3，工艺定义层） | 用 `project_task_dependency` 承载工艺网络 |

---

## 14. 单一事实裁定（SS1–SS16）

### 14.0 总则（判定顺序，优先级从高到低）

1. **定义态与运行态分离**：主数据表不存运行结果（实绩工时、实测值、实际产出）；运行态写事务表。
2. **同义事实只允许一处可写**：其余位置必须是派生（derived）或快照（snapshot），并在 YAML 字段 `description` 中显式标注。
3. **判定顺序**：有效期内分时段配置 > 表级标称默认 > 空（未定义，按不可用处理）。
4. **跨层只发事件**：主数据变更发事件，不反向回写事务表历史行。

### 14.1 SS1 产能

- 权威：`resource_capacity`（按 `valid_from` 分时段，支持资源级与组级）。
- 兜底：`resource.capacity_per_day` / `capacity_units` / `utilization_pct` 仅在「该资源在目标日期无任何 `resource_capacity` 行」时使用，只读不写。
- 禁止：同一资源同一时段两处维护；排产计算不得混合两个来源。
- 组级产能与成员产能的关系由既有 `resource_group.capacity_aggregation`（sum/max/bottleneck）决定，本规格不改。

### 14.2 SS2 日历 / 班次 / 可用性

| 事实 | 唯一权威 | 说明 |
|---|---|---|
| 标准工作时间 | `calendar` + `shift` | 日历定义工作日，班次定义每日时段 |
| 资源例外（停机/加班/临时调整） | `resource_availability` | 只记偏差，不复制整份日历 |
| 人员排班 | `employee_shift_assignment` | 人员可用性 |
| 资源默认日历 | `resource.calendar_id` / `resource_group.calendar_id` | 二者冲突时以资源自身为准 |

- 禁止：在 `resource_capacity.hours_per_day` 之外再复制一套班次时段；`hours_per_day` 只表达「日可用工时总量」，不表达时段。

### 14.3 SS3 层级与工作中心

- 资源分组唯一权威：`resource_group`（`parent_group_id` 单父树）。
- 工位/工作单元是 `group_kind`，不是独立表，不是 `location`。
- **禁止 `work_center_id` 字段**：一律用 `resource_group_id`，见 §18 XD-1。
- 跨组织/跨工厂的工作中心差异由 `org_id` + `parent_group_id` 表达，不建 Production Line 表。

### 14.4 SS4 设备与工装

- 资产台账唯一：`equipment`（`asset_class` = PRODUCTION / TOOL / METER / FACILITY / VEHICLE / IT）。
- 排产主体唯一：`resource`（`resource_kind` = machine / tool 等）。
- 链接：`equipment.resource_id`（可空、唯一）单向指向 resource；**resource 表不存资产属性**（资产编号、校准、生命周期状态）。
- 校准：只写 `equipment.calibration_due_at` / `calibration_status`；排产校验通过 resource → equipment 反查，不复制到 requirement。
- 禁止：为工装单独建 Tool/Die 表；在 `operation_resource_requirement` 加 `equipment_id`。

### 14.5 SS5 标准工序与快照

- 引用时**快照**工时与资源需求到本工序行；`source_standard_operation_id` 只表来源。
- 标准工序后续变更**不回灌**已引用的工艺（`is_referenced=true` 也不回灌），如需同步由用户显式「重新引用」。
- `is_referenced=false` 保留来源 ID 作审计痕迹，不表示仍同步。
- 排队时间：`queue_minutes` 是计划基准，`min/max_queue_minutes` 是允许区间（PQT），二者不是同一事实。

### 14.6 SS6 BOM 与工序用量

- 产品结构唯一权威：`item_structure_line`（`qty_per` / `fixed_qty` / `scrap_rate` / `optional_flag` / `phantom_flag`）。
- 工艺消耗唯一权威：`work_definition_item_requirement.qty_per`（可含工艺损耗，按工序投料点归属）。
- 二者语义不同，**不做数值相等校验**；差异由工艺/成本解释。`is_adhoc=true` 的行允许完全不在 BOM 中。

### 14.7 SS7 产出

- 产出类型/主次唯一权威：`work_definition_operation_output.output_type` + `is_primary`。
- 成本分摊比例只在 `cost_share_pct`，不在物料主数据或工单上另存。
- 不建联产品表；联产品就是 `output_type='co_product'` 的产出行。

### 14.8 SS8 参数与质量特性

| 事实 | 权威 | 用途 |
|---|---|---|
| 过程设定值（温度/压力/转速/称重） | `operation_parameter` | 指导生产、约束采集 |
| 验收标准（规格上下限/抽样） | `inspection_characteristic` + `inspection_plan_line` | 判定合格 |
| 实测结果 | `measurement_record` | 唯一结果载体 |

- `operation_parameter` 与 `inspection_characteristic` 不互抄；需要「同一点既设定又判定」时，经 `inspection_plan_line` 关联，各自保留。
- 禁止把参数写进 `process_instruction` 自由文本（M8）。

### 14.9 SS9 原因码

- 唯一权威：`reason_code`（全局，无 `org_id`）。
- 业务表保存 `code` 快照 + 可选 `reason_code_id`；名称展示取当前字典，历史判定以快照 `code` 为准。
- 禁止自由文本原因；停用的原因码不可新增引用，历史引用仍可读。

### 14.10 SS10 生效期与状态

| 字段 | 语义 | 谁写 |
|---|---|---|
| `status` | 生命周期（draft / active / inactive / obsolete） | 人工流转 |
| `effective_from/to` | 排程可用窗口 | 人工维护 |
| `valid_from/to`（capacity 等） | 分时段参数区间 | 人工维护 |

- 可排程判定 = `status=active` **且** 当日落在 `[effective_from, effective_to]` 内（空视为无边界）。
- 禁止用 `status` 表达生效期，或反之。

### 14.11 SS11 资质

- `resource_role` = 职能标签（操作工/司机/检验员）；`skill` / `resource_capability` = 资质与能力。
- 工序侧只引用 `required_skill_id` + `min_level`；不在工序上冻结人员名单。
- 人员指派属执行域（`production_task` 扩展字段），不属主数据。

### 14.12 SS12 实测结果

- 唯一载体：`measurement_record`；不回写 `operation_parameter` 或 `inspection_characteristic` 的定义字段。
- 工单/工序上的「实际值」类字段（若存在）为派生投影，必须标注 derived，且可随时由 measurement 重算。

### 14.13 SS13 批次与序列号控制

| 事实 | 权威 | 说明 |
|---|---|---|
| 物料是否批次管理 | `items.lot_control` | `none` / `warn` / `full`；默认 `none` |
| 物料是否序列号管理 | `items.serial_control` | `none` / `entry`（收货时录入）/ `preset`（预置） |
| 批次实例 | `batches` | 事务产物，不在主数据 |
| 批次属性值 | `batch_attribute_values` | EAV，按 `attribute_scope` 约束 |

- 控制开关属于**物料主数据**，不是库存事务属性，也不是工艺属性（对齐 Oracle item 属性 / SAP 物料主数据 batch indicator）。
- 禁止：在工艺或工单上再存一份「是否批次管理」；由 `items` 单向决定。
- `lot_control=full` 时，`batches` 的必填字段（批次号、生产日期、效期）由事务层守卫；`warn` 只提示不阻断。

### 14.14 SS14 工装寿命

| 事实 | 权威 | 标注 |
|---|---|---|
| 寿命上限与计量单位 | `equipment.life_limit` / `life_uom_id` | 主数据 |
| 预警阈值 | `equipment.life_warn_pct` | 主数据 |
| 已用计数 | `equipment.life_used` | **derived**，由使用/维修事务累加 |

- 寿命状态（正常 / 预警 / 超限）由 `life_used / life_limit` 实时计算，不单独存状态字段。
- 禁止：在主数据里手改 `life_used`；禁止用寿命上限反推已用次数。
- 超限只做「不可排产 / 开工拦截」判定，不自动产生工单。

### 14.15 SS15 换线矩阵（P3 触发，不实现）

- 现状：`work_definition_operation.setup_minutes` 是固定换型时间，无法表达「A→B 与 A→C 不同」。
- 最小模型（触发后启用）：`changeover_matrix(resource_group_id, from_group_code, to_group_code, setup_minutes, clean_minutes)`，两级分组对齐 SAP setup matrix。
- 在此之前：`setup_minutes` 视为「同组内换型」的默认值；跨组换型由人工在排程时覆盖，不落主数据。
- 禁止：用 `attribute` / `rate` 机制硬凑换线矩阵。

### 14.16 SS16 流程网络（P3 触发，不实现）

- 现状：`work_definition_operation.seq` 是线性顺序，流程行业的反应→分离→混合→回流需要网状依赖。
- 最小模型（触发后启用）：`operation_dependency(definition_id, predecessor_operation_id, successor_operation_id, dependency_type, lag_minutes)`。
- `dependency_type` 枚举**沿用** `project_task_dependency` 的 `FS` / `SS` / `FF` / `SF`，`lag_minutes` 可正可负，语义与项目计划层一致；**不另造** `finish_to_start` 等新命名。
- 与 project 模块的边界：`project_task_dependency` 是**计划实例**依赖（有 planned_start/end、percent_complete、owner），本表是**工艺定义**依赖（无时间、被多工单复用）。前者不得充当工艺网络，见 M13 / XD-5。
- 在此之前：线性 `seq` 是唯一权威，禁止用 `operation_parameter` 或备注字段表达工序依赖。
- 触发条件：承接流程行业正式项目，且出现分叉/汇合/回流工艺。

---

## 15. 校验规则

| # | 规则 |
|---|---|
| MD-G1 | `standard_operation` → `item_id` 为空；`routing` → `item_id` 非空 |
| MD-G2 | `standard_operation` 不可被 `work_order` 引用 |
| MD-G3 | `is_referenced=true` → 来源必须存在且为 `standard_operation` |
| MD-G4 | `is_count_point` 与 `is_auto_transact` 互斥 |
| MD-G5 | `item_requirement.operation_id` 必须同属一个 `work_definition` |
| MD-G6 | `is_adhoc=true` → `operation_id` 非空 |
| MD-G7 | 同工序 `is_primary=true` 至多一条 |
| MD-G8 | `cost_share_pct` 合计 = 100（非全空时） |
| MD-G9 | `efficiency_pct` ∈ [1,100]；`is_available_24h=true` → `hours_per_day` 为空 |
| MD-G10 | `reason_code` 的 `(scope, code)` 唯一 |
| MD-G11 | 同一 `resource_id` 的 `resource_capacity` 时段不得重叠（按 `capacity_category`） |
| MD-G12 | `min_queue_minutes ≤ queue_minutes ≤ max_queue_minutes`（如填） |
| MD-G13 | `group_kind=station` 不得有子组；`station` 必须有父组，且父组 `group_kind ∈ {work_center, work_unit, site_group}` |
| MD-G14 | `equipment.resource_id` 唯一；被引用的 resource 其 `resource_kind` 必须与 `asset_class` 相容（TOOL↔tool、PRODUCTION↔machine） |
| MD-G15 | `calibration_status` 只允许服务层写入；`asset_class` 不属于 TOOL/METER 时该字段必须为空 |
| MD-G16 | `inspection_plan_line.operation_id` 非空时，必须与 `work_definition_id` 同属一条工艺 |
| MD-G17 | 禁止出现字段 `work_center_id`（守卫：schema lint 扫描） |
| MD-G18 | `items.lot_control` / `serial_control` 只允许枚举值；`serial_control≠none` 不强制要求 `lot_control≠none`，但同一物料二者同时启用时事务层必须同时产出批次与序列号 |
| MD-G19 | `equipment.life_limit` 非空 → `life_uom_id` 必填且属 COUNT/TIME 组；`life_limit > 0`；`life_warn_pct` ∈ [1,100] 且 ≤ 100 |
| MD-G20 | `equipment.life_used` 只能由服务层/事务累加写入，表单与导入不得直接赋值 |
| MD-G21 | P3 之前，schema 中不得出现 `changeover_matrix` / `operation_dependency` 表；出现即视为越期实现 |
| MD-G22 | `work_order.source_demand_type='project_task'` 时，`project_id` 必须非空且等于来源 `project_task.project_id`（创建/更新均校验；缺表 fail-open） |

---

## 16. 分期与落地步骤

| 期 | 内容 |
|---|---|
| P1 | `reason_code` 表 + 种子；`work_definition.effective_*`；`operation` 四个标记位；`item_requirement.operation_id` 等四字段；`resource_requirement` 用量；`resource_capacity` 三字段；`resource_group` 枚举补项；`items.lot_control/serial_control`；MD-G1–G6、G9–G11、G13–G14、G17–G18 |
| P2 | `operation_parameter`（**2026-12-18 校准：已被 `process_instruction` 取代，不建表**）；`cost_share_pct`（已复用 `cost_allocation_pct`）；`inspection_plan_line` 挂接（PE-M4 已落地）；`equipment` 校准两字段 + 寿命四字段（PE-M2 已落地）；`min/max_queue_minutes` 守卫 MD-G12 + 工单快照/报工校验（PE-M3 已落地）；MD-G7、G8、G12、G15、G16、G19–G20 |
| P3 | 外协工序（采购 + 发运）；换线矩阵与流程网络的触发评估（仅在承接对应行业时启用）；MD-G21 |

落步骤：

1. 改 8 个既有 YAML（P1 字段，含 `items`）+ 新建 `reason_code.yaml`
2. `python -m meta.tools.sync_schema --generate`
3. `python tools/gen_tenant_tables.py`（`reason_code`、`operation_parameter` 判断是否全局表：前者全局，后者随工艺属租户）
4. `python -m meta.tools.sync_schema --check --against <snapshot>` → 0 漂移
5. 注册 MD-G1–G21 守卫（G17/G21 进 schema lint），并接入 §22 LINT-1–LINT-7
6. 种子 `reason_code`（scrap / reject / deviation 各若干）
7. 测试 `meta/tests/test_mes_masterdata.py`
8. 执行 §18 跨文档修订

---

## 17. 验收标准

| # | 判据 |
|---|---|
| AC-1 | `sync_schema --check` 0 漂移；`gen_tenant_tables --check` 无新增租户表（除 `operation_parameter`） |
| AC-2 | 标准工序无 `item_id`，且不能建工单 |
| AC-3 | 引用标准工序的工序继承资源与用量快照；标准工序后续变更不影响已引用工序 |
| AC-4 | 工序物料跨工艺被拒 |
| AC-5 | 同工序多主产出被拒 |
| AC-6 | 产能效率越界被拒；同一资源产能时段重叠被拒 |
| AC-7 | 原因码重复被拒；业务表无自由文本原因字段 |
| AC-8 | 不存在的表：`standard_operation`、`production_line`、`tool`、`operation_item` |
| AC-9 | 全库 schema 中 grep 不到 `work_center_id` |
| AC-10 | 工装资源的校准信息只存在于 `equipment`，`resource` 表无校准字段 |
| AC-11 | `min/max_queue_minutes` 越界（与 `queue_minutes` 冲突）被拒 |
| AC-12 | 物料批次/序列号控制只存在于 `items`，工艺、工单、库存表均无同类开关字段 |
| AC-13 | 工装寿命上限在 `equipment`，`life_used` 无法通过表单或导入直接写入 |
| AC-14 | P1/P2 落地后 schema 中不存在 `changeover_matrix` / `operation_dependency` |
| AC-15 | §22 LINT-1–LINT-7 全部通过；投影字段均按 M2 显式选择写入通道，无「裸 ui 只读」 |
| AC-16 | `reason_codes` 不在租户表清单；`operation_parameters` 在租户表清单 |

---

## 18. 跨文档修订（必须同步）

| # | 内容 | 影响文档 |
|---|---|---|
| XD-1 | `production_task.work_center_id` → `resource_group_id`（字段名、索引、UI、守卫一并改） | 本规格 · WMS 作业层实现规格 · 事务层 schema |
| XD-2 | `task` 11 态不变；MES 工序状态映射到 `task.status` 子集，映射表写在事务层实现规格，不进主数据 | 事务层实现规格 |
| XD-3 | `operation_resource_requirement.role='tool'` 需在 UI 与种子中体现；WMS 作业层若引用工装，同样经 resource 间接引用，不直连 equipment | WMS 作业层实现规格 |
| XD-4 | `items.lot_control/serial_control` 新增后，库存/收货/发运/生产投料的事务层校验需按 `lot_control=full` 生效（P1 落库、下游校验随后续迭代接入） | 库存域 · WMS 实现规格 · 事务层 |
| XD-5 | project 模块（`project` / `project_task` / `project_task_dependency`）是**计划层实例**，不得承载工艺网络；工艺网络只在 `work_definition` 侧扩展。两层经 `work_order.project_id` 关联，不互相替代 | project 模块规格 · 事务层 |
| XD-6 | `work_order_operation.status` 的唯一写入口是事务层投影（`operation_status_projection.recompute`），通用更新/导入一律拒绝；聚合口径见 §26.1 | 事务层实现规格 · WMS 作业层实现规格 |
| XD-7 | 任务 `deps` 由桥接按工单 `seq` 链式物化，不由工艺定义或项目计划直接赋值；并行分支待 P3 `operation_dependency` 启用后改为图物化 | 事务层实现规格 · project 模块规格 |

---

## 19. 待决

> **状态（2026-11-25）**：1–2 已由 §25 D-1/D-2 裁定（复用既有 `valid_*` / `cost_allocation_pct`，不新增同义字段）；3 随 P2（`operation_parameter`，T7 跳过）整体推迟；6 已定（存量按 DDL 默认 `none` 回填，见 §23）；4/5 未在本轮收口；7 维持 P3 不实现。

1. `effective_from/to` 是否 P1 就需要？（建议 P1，排程取值硬依赖）
2. `cost_share_pct` 由工艺产出维护，还是完全交给成本模块？（建议工艺产出维护，成本模块只读）
3. `operation_parameter` 的上下限用 string(60) 还是数值 + 比较符两列？（建议 P2 先 string，兼容文本型参数）
4. `equipment.calibration_status` 是否需要定时任务刷新，还是查询时实时计算？（建议查询时算 + 每日快照留痕，P2 再定）
5. `resource_group.group_kind=station` 是否允许直接挂 `resource`（而非经子组）？（建议允许，且 `membership_mode=members`）
6. `items.lot_control` 存量物料迁移策略：全部 `none` 还是按物料类别批量回填？（建议全部 `none`，由业务逐类开启）
7. 换线矩阵与流程网络是否在本项目周期内出现真实需求？（若无，维持 P3 不实现，只保留模型定义）

---

## 20. 元数据实现约定（MD-M1–MD-M10）

> 本章回答「同一业务事实在 YAML 里只能有一种写法」。以下是从既有 schema 提炼的事实，新增字段必须遵守，否则 `--check` 通过但运行时行为不一致。

| # | 约定 | 正确写法 | 反例（会导致什么） |
|---|---|---|---|
| MD-M1 | 枚举双写 | schema 内 `enum_values` + `value_help.source: {type: enum, enum_type_id: <snake_case>}`，两处值必须一致 | 只写 `enum_values` 不注册 → 元数据接口取不到枚举；两处不一致 → 列表筛选与表单下拉不同步 |
| MD-M2 | 派生/投影字段 | 按写入通道二选一：① 由**专用领域服务/事件通道**写 → `semantics.readonly_always: true`（通用 update 会剥离该字段，人工不可写；asset 域 13 个投影字段即此模式）；② 需在**通用 update 的 ComputedFieldHandler** 重新派生 → `semantics.import_visible: false` + `ui.editable: false` + `ui.readonly: true`（address.formatted_address 模式） | 两者混用：用通用 update 写 `readonly_always` 字段 → 静默丢弃，值永远不更新 |
| MD-M3 | 租户主数据 | 表级 `org_scope: {mode: direct, field: org_id, write_check: true}`；子表不设 org_scope，随父表 | 子表重复 org_id 校验 → 与父表不一致 |
| MD-M4 | 全局字典 | 无 `org_scope`，且不列入 `gen_tenant_tables` | 给 `reason_code` 加 `org_id` → 字典被租户割裂 |
| MD-M5 | 真外键 | `relations: {type: reference, source_field, target_field}` + `value_help.binding_strength: strict` | 关系的字段用 strict 但不声明 relations → 删除保护失效 |
| MD-M6 | 弱引用 / 快照 | 只存 `*_code` 字符串（+ 可选 `*_id`），`value_help` 用 soft，**不写 relations** | 给 `reason_code` 建真外键 → 字典清理被业务表锁死 |
| MD-M7 | 索引命名 | `uidx_<表>_<语义>` / `idx_<表>_<语义>`；跨列唯一在 `indexes` 声明 | 只给单字段 `unique: true` 表达跨列唯一 → 约束落不到 DB |
| MD-M8 | 布尔命名 | 新增字段统一 `is_*` 前缀 | `count_point` / `available_24h` → 同一表内风格分裂（本轮已统一为 `is_*`） |
| MD-M9 | 子表形态 | `parent_object` + `ui_view_config.skip_auto_menu: true` + `deletion_policy.mode`（明细用 cascade，被引用用 restrict） | 子表独立开菜单 → 菜单膨胀、面包屑缺父上下文 |
| MD-M10 | 业务键 | `semantics.business_key: true` + `immutable: true`（编号类字段） | 允许改编号 → 下游快照对不上 |

---

## 21. 新增字段元数据清单

> 列含义：类型/长度为 DB 列口径；「标注」为 `semantics` 必须体现的键。

### 21.1 既有表扩展

| 对象.字段 | 类型 | 必填/默认 | 枚举来源 | 索引 / 约束 | 标注 |
|---|---|---|---|---|---|
| `work_definition.effective_from` | datetime | 可空 | — | `idx_work_definitions_effective` | `filterable: true` |
| `work_definition.effective_to` | datetime | 可空 | — | 同上（复合） | `filterable: true` |
| `work_definition_operation.source_standard_operation_id` | integer | 可空 | — | `idx_wd_operation_source_std` | 弱关联，不写 relations（M6） |
| `work_definition_operation.is_referenced` | boolean | 是 / false | — | — | 普通字段 |
| `work_definition_operation.is_count_point` | boolean | 是 / true | — | — | 普通字段 |
| `work_definition_operation.is_auto_transact` | boolean | 是 / false | — | — | 普通字段 |
| `work_definition_operation.is_outside_processing` | boolean | 是 / false | — | `idx_wd_operation_outside` | `filterable: true` |
| `work_definition_operation.min_queue_minutes` | number | 可空 | — | — | 与 `queue_minutes` 联动（MD-G12） |
| `work_definition_operation.max_queue_minutes` | number | 可空 | — | — | 同上 |
| `work_definition_item_requirement.operation_id` | integer | 可空 | — | `idx_wd_item_req_operation` | 真外键 → operation，`strict` |
| `work_definition_item_requirement.is_adhoc` | boolean | 是 / false | — | — | 普通字段 |
| `work_definition_item_requirement.substitute_group` | string(30) | 可空 | — | `idx_wd_item_req_subst` | `data_category: code` |
| `work_definition_item_requirement.supply_type` | string(20) | 可空 / push | `push` / `pull` | — | 枚举双写（M1） |
| `operation_resource_requirement.usage_per_unit` | number | 可空 | — | — | `decimal_places: 6`；`> 0` |
| `operation_resource_requirement.usage_uom_id` | integer | 可空 | — | — | 真外键 → uom，`strict` |
| `work_definition_operation_output.cost_share_pct` | number | 可空 | — | — | `numeric_range` 0–100 |
| `resource_capacity.is_available_24h` | boolean | 是 / false | — | — | 普通字段（MD-G9） |
| `resource_capacity.efficiency_pct` | number | 可空 / 100 | — | — | `numeric_range` 1–100 |
| `resource_capacity.hours_per_day` | number | 可空 | — | — | `numeric_range` 0–24 |
| `inspection_plan_line.work_definition_id` | integer | 可空 | — | `idx_inspection_plan_line_wd` | 真外键 → work_definition |
| `inspection_plan_line.operation_id` | integer | 可空 | — | `idx_inspection_plan_line_op` | 真外键 → work_definition_operation |
| `equipment.calibration_due_at` | datetime | 可空 | — | `idx_equipment_calibration_due` | `filterable: true` |
| `equipment.calibration_status` | string(20) | 可空 | `not_required/valid/due_soon/overdue` | — | **派生**：专用通道写 → `readonly_always`（同 asset 域投影字段） |
| `equipment.life_limit` | integer | 可空 | — | — | `gt: 0`；与 `life_uom_id` 联动 |
| `equipment.life_uom_id` | integer | 可空 | — | — | 真外键 → uom，`strict` |
| `equipment.life_warn_pct` | number | 可空 / 80 | — | — | `numeric_range` 1–100 |
| `equipment.life_used` | integer | 可空 / 0 | — | — | **派生**：专用通道写 → `readonly_always`；`import_visible: false` |
| `resource_group.group_kind` | string(20) | 是 | 既有枚举**追加** `station` / `work_unit` | `idx_resource_group_kind` 已存在 | 只加值不删值（M1） |
| `items.lot_control` | string(10) | 是 / `none` | `none/warn/full` | `idx_items_lot_control` | 枚举双写 |
| `items.serial_control` | string(10) | 是 / `none` | `none/entry/preset` | `idx_items_serial_control` | 枚举双写 |

### 21.2 新建表

| 对象 | 关键实现 |
|---|---|
| `reason_code` | `table_name: reason_codes`；**无** `org_scope`（M4）；`business_key: [code]`（与 scope 复合，通过 `indexes` 表达）；`audit_aspect`；`deletion_policy.mode: restrict`（被业务引用）；独立菜单；种子走 §23 |
| `operation_parameter` | `table_name: operation_parameters`；`parent_object: work_definition_operation`；`skip_auto_menu: true`（M9）；`deletion_policy.mode: cascade`；**属租户表**，需 `gen_tenant_tables` 生成；唯一索引 `uidx_operation_parameters_code` 覆盖 `(work_definition_operation_id, param_code)` |

---

## 22. Schema Lint（LINT-1–LINT-8）

> 与 §15 的 MD-G（业务守卫）分工：MD-G 在服务层校验业务规则，LINT 在 schema 层静态扫描，落地时并入 `sync_schema --check` 或独立 lint 脚本。

| # | 检查项 | 失败示例 |
|---|---|---|
| LINT-1 | 投影/派生字段必须显式选择写入通道：专用通道写 → `readonly_always`；通用 update 钩子重算 → M2 三件套。禁止只加 `ui.editable: false` 而无任何后端保护 | `calibration_status` 只有 ui 只读 |
| LINT-2 | 每个带 `enum_values` 的字段必须有对应 `value_help.source.type=enum` + `enum_type_id`，且值集合一致 | `supply_type` 只有 enum_values |
| LINT-3 | 全库 schema 不存在 `work_center_id` | 历史残留字段 |
| LINT-4 | 不存在 `changeover_matrix` / `operation_dependency` 表（P3 前） | 越期实现 |
| LINT-5 | `reason_codes` 无 `org_scope`，且不在租户表清单 | 字典被租户化 |
| LINT-6 | 新增布尔字段以 `is_` 开头（存量字段豁免） | `count_point` |
| LINT-7 | 指向 `reason_code` 的关系不得声明为 `relations.type=reference` | 建 FK 锁死字典 |
| LINT-8 | baseline 中命中数为 0 的豁免键 = 死豁免；默认告警，`--fail-on-stale` 计违规 | 豁免名单只增不减 |

---

## 23. 种子与初始化

- `reason_code` 种子（scrap / reject / deviation / downtime）走 **migration 脚本**，不直连共享 dev 库：
  1. 生成脚本：`python -m <seed 模块> --emit-migration`（产物入库前人工审 diff）
  2. 在本地/独立 worktree 库 `--apply` 验证
  3. 提交 migration，由发布流程应用
- `operation_parameter` 无种子；随工艺数据自然产生。
- `resource_group.group_kind` 新增枚举值只需改 YAML + 枚举注册，不需数据迁移（存量行取值不变）。
- `items.lot_control/serial_control` 存量行由 DDL 默认值 `none` 回填，不做业务回填（§19 待决 6）。

---

## 24. 实现任务分解（T1–T20）

> 顺序原则：**模型 → 生成 → 守卫 → 种子 → 测试 → 跨文档 → UI**；前序门禁未过不进入后序。
> 执行约束：测试唯一入口 `python d:\filework\test.py`（禁 pytest）；种子不 `--apply` 共享 dev 库；如需 commit 走独立 worktree。

| ID | 任务 | 前置 | 产物 | 完成判据 |
|---|---|---|---|---|
| T1 | 枚举注册：`definition_kind` + `standard_operation`；`resource_group_kind` + `station`/`work_unit`；新建 `lot_control` / `serial_control` / `supply_type` / `calibration_status` 枚举 | — | 枚举定义（与 `resource_group_kind` 同法注册） | 枚举接口可取到全部值；与 YAML `enum_values` 值集合一致（LINT-2） |
| T2 | 扩展 `work_definition`（effective_from/to）+ `work_definition_operation`（7 字段） | T1 | 2 个 YAML | 字段、类型、默认值、索引与 §21.1 一致 |
| T3 | 扩展 `work_definition_item_requirement`（4）+ `operation_resource_requirement`（2）+ `work_definition_operation_output`（1） | T1 | 3 个 YAML | 同上；`operation_id` 声明真外键 relations + strict |
| T4 | 扩展 `resource_capacity`（3）+ `resource_group`（枚举）+ `items`（2） | T1 | 3 个 YAML | `is_*` 命名；`items` 两字段枚举双写 |
| T5 | 扩展 `equipment`（校准 2 + 寿命 4，P2） | T4 | 1 个 YAML | 投影字段用 `readonly_always`；寿命字段约束齐全 |
| T6 | 新建 `reason_code.yaml`（P1） | T1 | 1 个 YAML | 无 `org_scope`；`(scope, code)` 复合唯一；restrict 删除 |
| T7 | 新建 `operation_parameter.yaml`（P2） | T1 | 1 个 YAML | `parent_object` + `skip_auto_menu` + cascade |
| T8 | 生成 DDL：`python -m meta.tools.sync_schema --generate`；`python tools/gen_tenant_tables.py` | T2–T7 | `generated_schema.sql`、租户表清单 | `operation_parameters` 在租户表清单；`reason_codes` 不在 |
| T9 | 漂移校验：`python -m meta.tools.sync_schema --check --against <snapshot>` | T8 | 校验报告 | **0 漂移** |
| T10 | 业务守卫 MD-G1–G21（P1 先 G1–G6、G9–G11、G13–G14、G17–G18；P2 其余） | T8 | 守卫代码 + 注册 | 每条守卫有对应单测用例 |
| T11 | Schema Lint LINT-1–LINT-7 接入 `--check` 或独立脚本 | T8 | lint 脚本 | 对当前 schema 全绿；故意违规可被拦截 |
| T12 | `reason_code` 种子 migration | T6 | migration 脚本 | `--emit-migration` 产物经人工审 diff；本地库 apply 后回读校验 |
| T13 | 测试 `meta/tests/test_mes_masterdata.py`（覆盖 AC-1–AC-16） | T8–T12 | 测试文件 | `python d:\filework\test.py --single meta/tests/test_mes_masterdata.py` 全绿 |
| T14 | 跨文档修订 XD-1 / XD-4 / XD-5 | T8 | 3 份文档 | 全库 grep 不到 `work_center_id`；project 边界写明 |
| T15 | UI：`reason_code` 独立菜单；`operation_parameter` 子表不建菜单；枚举筛选与详情抽屉 | T8 | `ui_view_config` | 列表/表单/详情三态齐全（见 meta-ui-view-config 规则） |
| T16 | 工序状态投影唯一写入口（D-6） | T10–T15 | `meta/services/operation_status_projection.py` + 调用点 | 无任务→`pending`、混合态→`running`、全完成→`completed`；通用更新仍被拒；与任务迁移同事务 |
| T17 | 顺序物化 `seq`→`deps`（D-7） | T16 | `work_order_execution_service` 建任务逻辑 | 链式 `deps`；乱序认领被 `deps_satisfied` 拦截；重入幂等 |
| T18 | 守卫默认值单一来源（D-8） | T10 | `guard_registry.py` 5 处改造 | 改 YAML `default` 后守卫跟随；代码内无字面量兜底 |
| T19 | 质量门补充（D-9） | T11–T13 | lint + 测试 + 文档链接化 | LINT-8 可报死豁免；SEEDS ⊆ 枚举；三份关联文档只留摘要+链接 |
| T20 | 单据级推进（补 D-7 缺口）：`workflow_engine.advance_doc(doc_ref)` | T17 | `workflow_engine` + 两个调用点 + 端到端用例 | 桥接链首条 `ready`；前序终态后后继自动 `ready`；`advance_run` 行为不变 |

**门禁**

| 里程碑 | 包含 | 通过条件 |
|---|---|---|
| M1 模型就绪 | T1–T9 | 0 漂移 + 租户表清单正确 |
| M2 规则就绪 | T10–T13 | 守卫单测 + 主测试文件全绿 |
| M3 可交付 | T14–T15 | 跨文档对齐 + UI 三态齐全 + `test.py --all` 后 `--failed` 串行确认 |
| M4 执行接缝闭环 | T16–T20 | 投影/`deps`/默认值/质量门/单据级推进单测全绿 + lint 0 违规 + 事务层 XD-6/XD-7 已落 |

**回滚**

- T8 会改写 `generated_schema.sql` / `.schema_version.json`：失败时 `git checkout -- meta/schemas/generated_schema.sql meta/schemas/.schema_version.json`，YAML 保留。
- T12 种子只经 migration 应用，不直接改库；回滚用 migration 的下行脚本或恢复快照。
- T5/T7 属 P2，可独立回滚，不影响 P1 的 M1 门禁。

---

## 附录 A：`items` 批次与序列号控制（P1）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `lot_control` | string(10) | 是 | `none` | `none` / `warn` / `full` |
| `serial_control` | string(10) | 是 | `none` | `none` / `entry`（收货时录入）/ `preset`（预置） |

- 既有 `shelf_life_days` 复用，不重复设计；效期计算与批次属性由事务层使用。
- 约束：MD-G18；`lot_control=full` 时下游事务必须提供批次号；`serial_control=entry` 时序列号在收货环节产生，`preset` 时在入库前预生成。
- 唯一键不变；两字段进物料列表筛选（`filter_scope: local`）。
- 迁移：存量物料默认 `none`，不允许在无下游校验的情况下批量置 `full`。
- 定位：这是**物料属性**，只进 `items`；WMS/库存/生产投料只读取，不回写（XD-4）。

---

## 25. 实现裁定：与既有 schema 的单一事实冲突（D-1–D-5）

> v1.4 新增。落地 T1–T9 前通读 `meta/schemas/` 实测发现：§21 有 4 组「新增字段」与既有字段**语义完全重复**。按 §20 MD-M6 与「单一事实」原则，一律**复用既有字段**，不新增同义列。**本章覆盖 §2/§4/§6/附录 A 与 §21.1 的对应条目，执行以本章为准。**

| # | 规格原字段 | 既有字段（已核实） | 裁定 | 影响 |
|---|---|---|---|---|
| D-1 | `work_definition.effective_from/effective_to`（datetime） | `valid_from/valid_to`（date，作业定义有效期起含/止不含） | **复用**，不新增。补索引 `idx_work_definitions_validity(valid_from, valid_to)` | T2 只做工序 7 字段；§2 字段表作废 |
| D-2 | `work_definition_operation_output.cost_share_pct` | `cost_allocation_pct`（number，0–100，同工序合计 ≤100，仅联产品/副产品） | **复用**，不新增（本就在 P2） | T3 不含该字段 |
| D-3 | `work_definition_item_requirement.operation_id`（真外键） | `operation_seq`（int 可空，空=整单级；唯一键 `(definition_id, operation_seq, item_id)` 已存在） | **复用弱引用**，不新增 `operation_id`、不写 relations（MD-M6） | T3 只加 3 字段 |
| D-4 | `items.lot_control` / `items.serial_control`（枚举） | `batch_tracked`、`serial_tracked`、`require_on_receipt`、`require_on_issue`（布尔） | **复用布尔开关**，不新增枚举列；`warn` 级批次提示、`preset` 预置序列号列为 P3 增量（需双写迁移） | T4 只做 `resource_capacity` 3 字段 + `resource_group` 枚举；附录 A 作废 |
| D-5 | `definition_kind += standard_operation` | 既有 4 值：routing / recipe / service_template / maintenance | **追加第 5 值**；`item_id` 必须为空由服务层守卫保证（T10，不在本轮） | T1 追加枚举值即可 |

补充说明：

1. **D-1 精度**：复用 `date` 保持日粒度。若排程确需分钟粒度，另开迁移把 `work_definition.valid_from/valid_to` 由 DATE 升 DATETIME（不在本轮，避免既有数据/UI 行为变更）。
2. **D-3 约束迁移**：`is_adhoc=true` 时要求「必须指定工序」改用 `operation_seq IS NOT NULL` 表达，不再引入第二个工序指针。
3. **D-4 语义映射**（供业务确认）：`batch_tracked=1` ≈ `lot_control=full`；`serial_tracked=1` + `require_on_receipt=1` ≈ `serial_control=entry`；`warn` / `preset` 两种中间态暂无承载，P3 再评估。
4. **未变的 P2 项**：`equipment` 校准/寿命、`operation_parameter`、`inspection_plan_line` 扩展仍不进入本轮。

**本轮实际改动面（P1 / M1 门禁）**

| 对象 | 动作 |
|---|---|
| 枚举：`definition_kind`（+1 值）、`resource_group_kind`（+2 值） | 迁移 v364 追加 |
| 枚举：`supply_type`、`reason_code_scope`、`reason_category` | 迁移 v364 新建 |
| `work_definition_operation` | +7 字段 +2 索引 +relations/ui 不变 |
| `work_definition_item_requirement` | +3 字段 +1 索引 |
| `operation_resource_requirement` | +2 字段 +1 relation（uom） |
| `resource_capacity` | +3 字段 |
| `resource_group` | `group_kind` +2 枚举值 |
| `work_definition` | 仅 +1 索引（D-1） |
| `reason_code` | 新建 YAML + 表 |
| `items` / `work_definition_operation_output` | 无改动（D-2 / D-4） |

---

## 26. 执行接缝的单一事实裁定（D-6–D-9）

> v1.5 新增。对「工艺定义网络 / 项目计划网络 / 工单执行层 / 任务编排网络」四层审计后确认：T10–T15 自身未引入第二真源，缺口全部位于**跨层交接处**。本章为裁定，覆盖前文冲突处；T16–T19 完成前不得宣称 MES 执行链单一事实闭环。

| # | 现状问题 | 裁定 | 任务 |
|---|---|---|---|
| D-6 | `work_order_operation.status` 声明 `readonly_always`、通用更新被拒、任务迁移不写，但全库无任何投影计算，该列恒为初始值 | 保留该列，定义**唯一派生规则 + 唯一写入口**；禁止第二写入通道 | T16 |
| D-7 | 工艺/工单 `seq` 是顺序唯一事实，但桥接任务时 `deps` 为空，执行层不感知顺序 | 桥接按 `seq` 链式物化 `deps`；并行放行等 P3，本轮不引入并行标记 | T17 |
| D-8 | 守卫用字面量兜底默认值（`is_count_point`/`is_auto_transact`/`is_referenced`/`is_adhoc`/`is_available_24h`），与 YAML `default` 双写 | 守卫默认值一律从 `meta_object` 字段声明读取，代码内禁止字面量默认 | T18 |
| D-9 | ① baseline 无失效检测；② v365 种子分类未与枚举对齐；③ 决策在 4 份文档各写一遍 | ① LINT-8（死豁免）；② 测试断言 SEEDS ⊆ 枚举；③ 规范源唯一为本规格，其他文档只留链接 | T19 |

### 26.1 D-6 工序状态投影

- **唯一写入口**：`meta/services/operation_status_projection.py::recompute(conn, operation_ids)`，由事务层在任务状态迁移的同一事务内调用；其他任何路径写 `work_order_operations.status` 均违规（`readonly_always` + 通用更新拒绝保持不变）。
- **派生源**：`tasks.line_refs` 中含该工序 id 的全部任务；无任务即 `pending`。
- **聚合口径**（不新增状态值，沿用列既有枚举）：

  | 任务集合 | 工序状态 |
  |---|---|
  | 无任务 | `pending` |
  | 任一任务处于执行中类（已认领/进行中/暂停/整改） | `running` |
  | 全部 ∈ 完成类（completed/skipped）且至少一条 completed | `completed` |
  | 全部 ∈ 取消类 | `cancelled` |
  | 其他（全部未开始） | `pending` |

  11 态到「执行中/完成/取消/未开始」四类的归属以事务层映射表（XD-2）为准，本文只定聚合口径。
- **替代方案**：若 T16 不实现，则删除该列改为视图派生；不允许「保留列 + 无人写」的第三态。

### 26.2 D-7 顺序物化（`seq` → `deps`）

- 仅 `source_demand_type='project_task'` 的工单走桥接生成任务（既有约束不变）。
- 任务按 `work_order_operations.seq` 升序创建；第 i 条 `deps=[{"task_id": 第 i-1 条任务 id, "when": "done_or_skipped"}]`，首条为空（跳过不阻断后继，与「完成类」口径一致）；`deps` 只承载就绪判定，不复制 `seq` 数值。
- 未建任务的工序（跳过/禁用）由链式自动跨接；重入按 `line_refs` 反查已有任务，缺则补建并重建链（幂等）。
- 边界：工艺层无并行分支表达（`sequence` 是整条替代路线），本期串行链与工艺语义一致；P3 启用 `operation_dependency` 后由网络图替换链式规则，`deps` 仍是运行时物化结果而非第二份定义。
- 同步：`work_order_operation.yaml` 注释「按工单模板顺序执行」改为「按 `seq` 串行；任务 `deps` 由桥接物化」。
- 推进（T20）：桥接任务无 `workflow_run_id`，`advance_run` 覆盖不到；由 `workflow_engine.advance_doc(doc_ref)` 按 `doc_ref` 扫描无 run 任务并复用同一提升逻辑。调用点两处——桥接建链后；任务终态（`done`/`skipped`/`cancelled`/`dead`）落账后。`pending→ready` 的合法判定仍只在本引擎内发生，通用更新保持 fail-closed。

### 26.3 D-8 守卫默认值单一来源

- 新增 helper `_declared_default(ctx, field_id)`：从 `ctx.meta_object` 读取字段 `default`；声明无默认时才按类型零值处理。
- 改造上述 5 处 `_bool_default(..., 字面量)`；补单测：改 YAML `default` → 守卫判定随之变化。
- 目的：默认值只有 YAML 一处真源。

### 26.4 D-9 质量门

- **LINT-8**：baseline 中命中数为 0 的键即死豁免，默认告警，`--fail-on-stale` 计违规。
- **种子 ⊆ 枚举**：`test_mes_masterdata` 断言 v365 `SEEDS` 的 `(scope, category)` 均存在于对应枚举值集合。
- **文档单一规范源**：XD/裁定只在本文维护；三份关联规格的「跨文档对齐」章节改为 3–5 行摘要 + 链接，不再复述条目内容。

### 26.5 验收

| # | 验收 |
|---|---|
| AC-17 | 无任务→`pending`；混合态→`running`；全完成→`completed`；通用更新仍被拒；投影与任务状态同事务 |
| AC-18 | 桥接后 `deps` 链完整；第 2 条任务在第 1 条未完成时不可认领；重入幂等不重复建任务 |
| AC-19 | 修改 YAML `default` 后守卫行为跟随，代码内 grep 不到 5 个字段的字面量兜底 |
| AC-20 | 人为制造死豁免时 LINT-8 报警；越界 `category` 的种子用例被测试拦截 |
