# 设备装配 BOM（as-maintained）启用规格（实施规格 v1.0，2026-12-20）

> 状态：**已实施（实施规格 v1.0，2026-12-20 落地；2026-12-21 合入 main）**
> 性质：将 [research-plm-asset-bom-2026-12-20.md](file:///d:/filework/excel-to-diagram/docs/specs/research-plm-asset-bom-2026-12-20.md) 的研究结论落为可实施规格。**零 DDL**：仅 YAML `action_runtime` / 只读声明 + 服务 / 守卫 / 动作 / 测试 / 种子。
> 关联：[spec-item-bom-variant-master-data-2026-12-20.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-item-bom-variant-master-data-2026-12-20.md)（T09 表态、T10 只读、SS-02、T05 展开口径）、[spec-asset-master-data-2026-12-20.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-master-data-2026-12-20.md)（已有对象、D3/D9）、[spec-plm-config-effectivity-mbom-recon-2026-12-06.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-plm-config-effectivity-mbom-recon-2026-12-06.md)。
> 范围：启用 `equipment_bom_lines`（设备实际装配行 / as-maintained BOM）：首次基线（从设计 BOM 初始化）、换件/偏差登记、拆除、当前/历史读取、与设计 BOM 差异对账（只读）。不新建资产 BOM/SBOM 主数据表，不纳入工程变更流程，不写库存账。

---

## 1. 背景与目标

### 1.1 背景（研究结论摘要）

- `equipment_bom_lines` schema 完整（14 字段、`uk_bom_pos`、`source`/`status` 枚举、`ui_view_config` list/form/detail），但全仓**无 service/api/guard/测试引用**（仅生成表、迁移 v356、菜单 217804、BO 元数据）；实库 `equipment`、`equipment_bom_lines`、`equipment_installations`、`work_orders`、`work_order_equipments`、`work_order_components`、`work_definitions`、`work_definition_item_requirements`、`work_plans*`、`asset_*`、`warranty_coverages`、`measuring_points`、`serial_numbers` **全 0 行**；`items` 四开关（`asset_managed`/`maintainable`/`requires_installation`/`serial_tracked`）**0/43**；`asset_lifecycle_actions.py` 8 个 Action 无 replace / baseline；通用 BO CRUD 是唯一入口（口径③④**无人执行**）。
- 头部对标（SAP 设备/功能位置 BOM、Oracle 资产 Parts List、Maximo Apply Item Assembly Structure、Teamcenter SBOM + as-built/as-maintained）：资产 BOM =「设计结构 + 实例化装配位置 + 序列号/有效期 + 偏差 + 换件版本链」；设计变更不自动改实际装配；PLM↔EAM 闭环。
- 研究建议（§7）：**启用** `equipment_bom_lines`（回答 spec-item T09），零 DDL，服务层补执行，不建新表、不纳入工程变更流、不写库存账。

### 1.2 目标

- **O-1 首次基线**：`register_baseline` 从设计 BOM（`item_structures` + `item_structure_lines`）生成设备实际装配行（`source=ITEM_STRUCTURE` + `source_structure_line_id`），幂等。
- **O-2 换件 / 拆除时间链**：`replace_component` / `remove_component`：同事务旧行 `valid_to + REPLACED/REMOVED`、新行 `valid_from + ACTIVE`；不覆盖写、不物理删除。
- **O-3 口径执行**：YAML 头部口径 ③④⑤ 落为服务校验 + 守卫（唯一写入入口）。
- **O-4 只读能力**：`get_current` / `list_history` / `diff_design_bom`（对比设计 BOM，输出差异分类与来源结构版本）。
- **O-5 可验证**：种子（1 台设备 + 设计结构 + 基线 + 偏差 + 换件历史）+ 单测/API 冒烟；元数据收口（`action_runtime` 3 动作 + 只读字段声明）。

### 1.3 非目标

- 不新建 `asset_bom` / `sbom` 主数据表；SBOM 独立视图不做（P2 派生：设计结构 ∩ `items.maintainable`）。
- 不把设备 BOM 挂入 `engineering_changes`（设计变更不自动改设备 BOM，asset spec 已裁决，SS-02 保持）。
- 不写 `inventory_transactions` / 不自动领料或旧件回收（资产账 ≠ 库存账；换件领用/回收走库存单据）。
- 不新增 `component_equipment_id`（部件本身是设备实例走 `equipment.parent_equipment_id`，二选一，P2 再评）。
- 不做多级递归资产 BOM（v1 单层：设备 → 组件行；层级用 `equipment.parent_equipment_id`）、不做序列号/批次 effectivity（仅日期窗 `valid_from`/`valid_to`）。
- 不改 `uk_bom_pos` / 既有字段 / 既有唯一索引；不接 `items` 四开关（asset spec D3 维持）。
- 不自动随 `install` / `commission` 生成基线（显式动作；P2 再议联动）。
- 不改 `work_definition_item_requirements` / `work_order_components` 结构（P2 联动只读引用）或既有任务清单备件口径。

---

## 2. 现状事实（实施基线，2026-12-20 只读）

### 2.1 `equipment_bom_lines` 字段与约束（`meta/schemas/equipment_bom_line.yaml`）

| 字段 | 类型 / 约束 | 枚举 / 引用 | 写入归属（本 spec） |
|---|---|---|---|
| `id` | integer PK 自增 | — | 系统 |
| `equipment_id` | integer required | `equipment.id`（value_help BO） | 动作参数 |
| `position_no` | string(20) required | 同设备内装配位（D-04：基线取 `item_structure_lines.line_no`） | 动作参数 |
| `item_id` | integer required | `items.id` | 动作参数 / 基线展开 |
| `qty` | number(18,4) required default 1 | — | 动作参数 / 基线展开 |
| `uom_id` | integer nullable | `uoms.id` | 动作参数 / 缺省取物料基本单位（D-08） |
| `serial_number_id` | integer nullable | `serial_numbers.id` | 动作参数（同物料校验，D-09） |
| `valid_from` | date required | — | 服务（`effective_at`，默认今天） |
| `valid_to` | date nullable（空 = 当前有效） | — | 服务独写 |
| `source` | string(20) required default `MANUAL` | 本地枚举 `{ITEM_STRUCTURE, MANUAL}` | 服务决定（D-05） |
| `source_structure_line_id` | integer nullable | `item_structure_lines.id` | 服务独写（只读声明，D-11） |
| `deviation_reason` | string(200) nullable | — | 动作参数（必填规则 D-05） |
| `status` | string(16) required default `ACTIVE` | 本地枚举 `{ACTIVE, REPLACED, REMOVED}` | 服务独写（只读声明，D-06） |
| `note` | text nullable | — | 动作参数 |

- **索引**：`uk_bom_pos(equipment_id, position_no, valid_from)` unique（已入 YAML/generated_schema SQLite+PG，三处一致，勿动）；`ix_bom_item(item_id)`；`ix_bom_serial(serial_number_id)`。
- **规则块**：YAML **无 `rules:` 块**；头部口径 ①–⑤ 为注释约定 → 本 spec §6 以服务校验/守卫执行。
- **元数据现状**：`source`/`status` 为本地 `enum_values`（未挂 `enum_type_id`）→ 枚举单源化归 spec-item **T13**，本 spec 不重复做；`ui_view_config` list/form/detail 已配；**无 `action_runtime`**。

### 2.2 关联对象事实（实施依赖）

| 对象 | 关键事实（用于本 spec） |
|---|---|
| `equipment`（0 行） | `item_id`（设备物料）、`quantity`（数量，默认 1）、`org_id`、`lifecycle_status ∈ {DRAFT, IN_STOCK, INSTALLED, IN_SERVICE, RETIRED, SCRAPPED}`、`operational_status`、`location_id`（安装投影只读）、`parent_equipment_id`（同组织禁环 I22，0 行）；`equipment_bom_lines.equipment_id` 为子表关系（`equipment.yaml:40`）；**无 org 列可写**（org 由 `equipment.org_id` 推导，口径⑤） |
| `item_structures` / `item_structure_lines` | `usage ∈ {production, engineering, sales, costing}`；`status ∈ {draft, active, inactive}`；头 `revision`、`base_qty`、`base_uom_id`；行：`structure_id`、`line_no`、`component_item_id`、`qty_per`、`fixed_qty`、`scrap_rate`、`optional_flag`、`default_flag`、`default_qty`、`valid_from`/`valid_to`、`phantom_flag`、`substitute_group_code`；实库 14 结构 / 27 行 |
| `serial_numbers`（0 行） | 序列号主档；`equipment.serial_number_id` 唯一 + 同物料 I5；`items.serial_tracked` 全 0 |
| `asset_lifecycle_actions.py` | 8 个 Action（create_from_receipt / create_from_inventory_issue / install / dismantle / commission / capitalize / reverse_capitalization / retire）；声明于 `equipment.yaml:1364 action_runtime`；模式：`handler: meta.services.<mod>:<fn>_handler`、`permission: equipment:update` 等；业务写入委托服务、事务服务层自持、handler 做参数收敛/错误翻译 |
| `equipment_guard_interceptor.py` | 守卫模式：`ServiceGuardInterceptor` 子类，`objects=(BO,)`、`actions=('crud_create','crud_update')`、`_guard(context, params, old)`；`meta.core.domain_rules` 跨通道校验 |
| `work_definition_item_requirements`（0 行） | 任务清单备件计划（`work_definition_item_requirement.yaml` 头部：计划需求；实际领料在 `work_order_component`）——本 spec 只读引用，不改 |

---

## 3. 决策与默认裁决（待确认）

| 编号 | 决策 | 口径 / 理由 |
|---|---|---|
| **D-01** | **唯一写入入口** = `EquipmentBomService`（经 BO Action `equipment_bom_line.*` 调用）；通用 BO create/update/delete 由守卫拒绝（`DIRECT_WRITE_FORBIDDEN`），读/列表/导出允许；口径③④⑤只在服务执行 | SS-B1；0 行表无兼容包袱；动作承接 UI/API；守卫模式同 `equipment_guard_interceptor.py` |
| **D-02** | **基线/diff 的设计结构口径**：`item_structures` where `item_id = equipment.item_id` AND `usage='production'` AND `status='active'`，按 `effective_at/as_of` 行日期窗（`valid_from <= date` 且 `valid_to IS NULL OR valid_to >= date`）；必须**恰有 1 条** active 结构（>1 → `STRUCTURE_AMBIGUOUS`，0 → `STRUCTURE_NOT_FOUND`）；v1 不接 `production_versions`、不改用 `engineering` | 回答 Q-A1；与 explode 服务的版本解析一致；`usage` 未来如改为 `engineering` 仅改常量/参数 |
| **D-03** | **基线展开口径**：复用 `ItemStructureExplodeService`（**不另写展开**）；补 `include_lineage=True` 让结果携带叶子 `structure_line_id`；规则：幻影穿透（`phantom_flag=1` 不落行、落叶子行）、`optional_flag=0` 或（optional 且 `default_flag=1`）纳入、可选非默认剔除、行日期窗、`scrap_rate` 不计入装配实量（实装=净需求）；同组件不同叶子行各自成行，`position_no = 叶子行 line_no` | SS-B2；避免第二套结构展开；基线 = 设计默认配置的物理装配合集 |
| **D-04** | **`position_no` 来源**：基线取 `item_structure_lines.line_no`（≤20；若超长取前 20；同结构内 line_no 重复视为结构脏数据 → `STRUCTURE_LINE_INVALID`）；换件默认沿用旧行 `position_no`（保位） | 回答 Q-A2；diff 以 `position_no` 为匹配键 |
| **D-05** | **`source` 与偏差规则**：基线行 `source=ITEM_STRUCTURE` + `source_structure_line_id=叶子行 id`；仅数量偏差（同物料）保留 `ITEM_STRUCTURE` + `deviation_reason` 必填；物料替换/新增（无对应结构行或物料不同）→ `source=MANUAL`、`source_structure_line_id=NULL`、`deviation_reason` **必填**；任何 `MANUAL` 一律必填 `deviation_reason`；`source=ITEM_STRUCTURE` 时 `item_id` 必须等于该结构行的 `component_item_id`（否则必须走 `MANUAL` + 偏差原因），结构行父项 `item_structures.item_id` 必须等于 `equipment.item_id` | 回答 Q-A3；口径③可执行化；跨设备物料/错结构行直接拒绝 |
| **D-06** | **状态机**：`ACTIVE`（当前有效）/ `REPLACED`（被新行替换）/ `REMOVED`（拆除）；仅服务迁移；不变量：`valid_to IS NULL ⇔ status='ACTIVE'`；同设备同 `position_no` 至多 1 条 `valid_to IS NULL` 当前行；旧行不物理删除 | 口径④；SS-B8 |
| **D-07** | **换件事务**：`replace_component` 同事务：旧行 `valid_to=effective_at` + `status='REPLACED'`；新行 `valid_from=effective_at` + `status='ACTIVE'` + `valid_to=NULL`；`effective_at` 默认今天，必须 `>= 旧行 valid_from`（否则 `EFFECTIVE_DATE_BEFORE_CURRENT`）；若 `uk_bom_pos` 冲突 → `POSITION_CONFLICT`；`remove_component` 同事务置 `valid_to=effective_at` + `REMOVED`（`reason` 写入 `note` 前缀「拆除原因：」）；不允许把 `effective_at` 设在未来超过 1 年（`EFFECTIVE_DATE_TOO_FAR`，防脏计划） | 回答 Q-A4；时间链可追溯，满足 `uk_bom_pos`（同位置不同 `valid_from`） |
| **D-08** | **数量与单位**：`qty > 0`、精度 ≤4；未传 `uom_id` 时取物料基本单位（`items.base_uom_id`）；若传 `uom_id`，必须与物料基本单位可换算（复用既有 uom 换算服务/校验，不另写换算） | 复用 `uom` 口径；基线 qty 取 explode 净需求（按 `equipment.quantity` 缩放） |
| **D-09** | **序列号**：`serial_number_id` 可空；若填 → `serial_numbers.id` 存在、其 `item_id`（若字段存在）等于行 `item_id`；同 `serial_number_id` 同时只允许一条 `valid_to IS NULL` 当前行（否则 `SERIAL_ALREADY_ACTIVE`）；`serial_numbers` 0 行期间传入即不存在被拒 | 口径 I5 同物料；回答 G-4 的最小集合 |
| **D-10** | **基线幂等**：设备已有当前行（`valid_to IS NULL`）→ 不重复生成，返回 `{idempotent: true, created: 0, existing: [...]}`；v1 不提供「自动重建」，需先 `remove_component` 清空后重跑（或 P2 显式 force） | 动作 `idempotent: true`（同 equipment 动作惯例） |
| **D-11** | **只读/派生字段声明**：`source_structure_line_id`（T10）、`status`、`valid_to`、`source` 在 YAML 标 `semantics.readonly_always: true` + `ui.editable: false` + `ui.import_visible: false`；服务内部写（system 通道）不受限 | MD-1/MD-3；防通用 BO/导入/API 直写伪造 |
| **D-12** | **动作与权限**：`equipment_bom_line.yaml` 增 `action_runtime:` 3 个动作——`register_baseline`（permission `equipment_bom_line:create`）、`replace_component` / `remove_component`（permission `equipment_bom_line:update`），`governance: audit`、`idempotent: true`；**不新增权限码/菜单/前端**；读端点复用 `equipment_bom_line:read`（若种子缺失 `equipment_bom_line:*` 权限码，按 MD-8 在 T-B1 补种子并记录） | 对齐 `equipment.yaml:1364 action_runtime` 模式；`handler: meta.services.equipment_bom_actions:<fn>_handler` |

### 3.1 开放问题默认裁决（确认即可）

| 研究问题 | 默认裁决 |
|---|---|
| Q-A1 对照结构 usage/版本 | D-02：`usage='production'` + active + 日期窗唯一 |
| Q-A2 diff 匹配键 | D-04：`position_no = line_no`，diff 按 `position_no` 匹配 |
| Q-A3 `deviation_reason` 必填边界 | D-05：`MANUAL` 一律必填；`ITEM_STRUCTURE` 仅在 qty/item 与结构行不一致时必填 |
| Q-A4 旧行 status | D-06/D-07：replace→`REPLACED`，remove→`REMOVED` |
| Q-A5 基线自动 vs 显式 | 显式 `register_baseline` 动作（不随 install/commission 自动） |
| Q-A6 SBOM 独立 vs 派生 | 派生（P2：设计结构 ∩ `items.maintainable`），不建表、不做 |
| Q-A7 `component_equipment_id` | v1 不做；子设备走 `equipment.parent_equipment_id`（SS-B5），P2 再评 |

---

## 4. 单一事实规范审视

### 4.1 SS 事实口径（本域）

| 编号 | 事实点 | 现状证据 | 裁决 / 落点 |
|---|---|---|---|
| **SS-B1** | **设备 BOM 唯一写入入口** | YAML 口径③④⑤只写注释、无 service/guard 引用；通用 BO 可直接写任意脏行（`equipment_bom` 全仓 0 处服务引用） | 唯一写入 = `EquipmentBomService` + BO Action；通用 BO CUD 由守卫拒绝（D-01）；T-B1 |
| **SS-B2** | **结构展开单一实现** | 若基线/对账自行遍历 `item_structure_lines` 会形成第二套展开（与 `ItemStructureExplodeService` / T05 口径漂移） | 基线/对账**必须**调 `ItemStructureExplodeService.explode_item(..., include_lineage=True)`（新增可选参数，单一实现）；T-B1 先补 lineage 并补回归 |
| **SS-B3** | **设计 BOM ≠ 设备装配 BOM** | SS-02 已裁决：两套事实语义不同、允许偏差；设计变更不自动改设备 BOM（asset spec 已裁决） | 保持；`diff_design_bom` 只读、不自动修；`engineering_changes` 不纳入设备 BOM；T-B3 |
| **SS-B4** | **资产账 ≠ 库存账** | asset spec 已定「资产位置变化不写 `inventory_transactions`」；设备 BOM 只记装配事实 | 任何 `EquipmentBomService` 方法不得写 `inventory_*`（测试断言）；换件领用/回收走库存单据，T-B5（P2）只做调用方联动，不在 BOM 事务内建库存事务 |
| **SS-B5** | **资产层级 vs BOM 行** | `equipment.parent_equipment_id`（设备→子设备）与 `equipment_bom_lines.item_id`（设备→物料/备件）是两条关系；`equipment_bom_lines` 无 `component_equipment_id` | 二选一：可独立序列号/独立维护的部件建子设备（`equipment`），不可独立者留 BOM 行；同一装配不得两种表达并行（D-09 序列号仅作追溯，不建子设备）；P2 再评 `component_equipment_id` |
| **SS-B6** | **计划 / 需求 / 事实三分** | `work_definition_item_requirements`（作业定义备件=计划，0 行）、`work_order_components`（工单需求/领料，0 行）、`equipment_bom_lines`（装配事实，0 行） | 三者互不写；P2 才做「任务清单备件只读引用设备 BOM」与「工单完工后调用 replace」；本 spec 不触碰 |
| **SS-B7** | **组织与租户** | 表无 `org_scope`（口径⑤）；组织由 `equipment.org_id` 推导；结构 `item_structures` 的组织口径由 explode 服务既有规则处理 | 从设备读取 org；跨租户/跨组织 `equipment_id` 不存在即 `EQUIPMENT_NOT_FOUND`；不新增 org 列；结构组织兼容沿用 explode 服务 |
| **SS-B8** | **状态与有效期单一口径** | `status` 与 `valid_to` 双字段可被独立写脏（如 `valid_to IS NULL` 但 `status='REMOVED'`） | 不变量 `valid_to IS NULL ⇔ status='ACTIVE'`；服务统一维护；守卫拦截违背不变量的直接写；同位置当前行唯一（服务校验 + 测试） |
| **SS-B9** | **来源结构版本追溯** | 表只有 `source_structure_line_id`（无 `structure_id`/`revision` 列） | 不新增列；追溯路径 `source_structure_line_id → item_structure_lines.structure_id → item_structures.revision`；`diff_design_bom`/`get_current` 输出 `structure_id/structure_revision`；`note` 仅放备注（拆除原因可入 `note`） |
| **SS-B10** | **零 DDL 与派生元数据一致** | 本 spec 仅 YAML 描述/只读/action_runtime 改动；YAML 改动后 `meta/generated/*`（rule catalog、BO capability、drift report 等）可能需重生成 | 不改 schema 列/索引；改 YAML 后重生成派生文件并跑 `python -m meta.tools.sync_schema --check` 零漂移（T-B1 验收） |

### 4.2 MD 元数据审视（本域）

| 判据 | 结论 / 动作 |
|---|---|
| MD-1 单写入口 | 缺口 → 服务 + 守卫 + 4 字段只读声明（D-01/D-11，T-B1） |
| MD-2 枚举单源 | `source`/`status` 为本地 `enum_values`（无 `enum_type_id`、无种子）→ **归 spec-item T13**（业务枚举单源化），本 spec 不重复；`status` 迁移由服务守卫非法值 |
| MD-3 派生/只读 | `source_structure_line_id`/`status`/`valid_to`/`source` 标 `readonly_always` + `ui.editable:false`（D-11）；`source_structure_line_id` 原 T10 候选一并关闭 |
| MD-4 JSON 契约 | 无 JSON 列，不涉及 |
| MD-5 fail-closed | 校验/查询异常一律抛 `EquipmentBomError`，动作返回 `_fail(error, code)`（同 `asset_lifecycle_actions.py` 模式），不得静默跳过或返回 ok |
| MD-6 漂移检测 | 零 DDL；`action_runtime`/只读声明不改变生成 DDL；派生元数据重生成后 `--check` 零漂移 |
| MD-7 可诊断 | 错误码表见 §5.1；每条校验错误码可映射到动作/服务响应与测试用例 |
| MD-8 权限/菜单 | 不新增菜单/权限码；动作 permission 复用 `equipment_bom_line:create`/`update`；若权限种子缺该码 → T-B1 按 MD-8 补（记录到验收） |

---

## 5. 服务与接口契约

### 5.1 错误码（`meta/services/equipment_bom_service.py` 定义 `EquipmentBomError(code, message)`；动作返回 `_fail(message, code)`；API 按 §5.5 映射）

| code | 触发条件 | HTTP |
|---|---|---:|
| `VALIDATION_ERROR` | 参数缺失/格式非法（日期格式、空设备、缺 item 等） | 400 |
| `EQUIPMENT_NOT_FOUND` | 设备不存在（含跨租户） | 404 |
| `EQUIPMENT_NOT_ACTIVE` | 设备 `lifecycle_status ∈ {RETIRED, SCRAPPED}` | 409 |
| `STRUCTURE_NOT_FOUND` / `STRUCTURE_AMBIGUOUS` / `STRUCTURE_EMPTY` / `STRUCTURE_LINE_INVALID` | 设计结构 0 条 / 多条 active / 无行 / line_no 重复或脏行 | 404 / 409 / 409 / 409 |
| `ITEM_NOT_IN_STRUCTURE` | `source=ITEM_STRUCTURE` 时 `item_id` 与所引结构行 `component_item_id` 不一致，或结构行父项 ≠ `equipment.item_id` | 409 |
| `SOURCE_LINE_REQUIRED` / `SOURCE_LINE_FORBIDDEN` | `ITEM_STRUCTURE` 缺 `source_structure_line_id`；`MANUAL` 却带了 `source_structure_line_id` | 409 |
| `DEVIATION_REASON_REQUIRED` | 偏差必填规则未满足（D-05 / BR-07） | 409 |
| `POSITION_NOT_FOUND` / `POSITION_CONFLICT` | 位置无当前行 / `uk_bom_pos` 冲突或同位置同日重复 | 404 / 409 |
| `EFFECTIVE_DATE_BEFORE_CURRENT` / `EFFECTIVE_DATE_TOO_FAR` | 生效日早于当前行 `valid_from` / 超今天 +365 天 | 409 |
| `CURRENT_ROW_CONFLICT` | 同设备同位置存在多条 `valid_to IS NULL`，或 `valid_to IS NULL ⇔ ACTIVE` 被破坏 | 409 |
| `QTY_INVALID` / `UOM_INVALID` | `qty <= 0`/精度超 4；`uom_id` 与物料基本单位不可换算 | 400 / 409 |
| `SERIAL_NOT_FOUND` / `SERIAL_ITEM_MISMATCH` / `SERIAL_ALREADY_ACTIVE` | 序列号不存在 / 不同物料 / 已有当前装配行 | 409 |
| `DIRECT_WRITE_FORBIDDEN` | 非服务通道对 `equipment_bom_lines` 的 create/update/delete | 403 |
| `ALREADY_INITIALIZED` | 仅在显式 `strict=True` 时作为错误；默认幂等命中走成功结果 `idempotent: true`（D-10） | — |

### 5.2 `EquipmentBomService`（`meta/services/equipment_bom_service.py`）

实例化同 `AssetLifecycleService()`（无参/内部取 `data_source`）；事务 `with ds.transaction():` 由服务自持；所有写方法接受 `actor`（写入审计）。

**`register_baseline(equipment_id, structure_id=None, deviations=None, effective_at=None, actor=None) -> Dict`**
1. `effective_at` 归一化（YYYY-MM-DD；默认今天；> 今天+365 → `EFFECTIVE_DATE_TOO_FAR`）。
2. 读 `equipment`：不存在 → `EQUIPMENT_NOT_FOUND`；`lifecycle_status ∈ {RETIRED, SCRAPPED}` → `EQUIPMENT_NOT_ACTIVE`；`item_id` 空 → `VALIDATION_ERROR`。
3. 解析设计结构（D-02）：给定 `structure_id` 时校验 `item_id == equipment.item_id`、`usage='production'`、`status='active'`、结构头日期窗；未给时按 `(item_id, 'production', 'active', 日期窗)` 查询——0 条 → `STRUCTURE_NOT_FOUND`，>1 条 → `STRUCTURE_AMBIGUOUS`。
4. **幂等**（D-10）：查询 `equipment_bom_lines WHERE equipment_id=? AND valid_to IS NULL` 非空 → 返回 `{idempotent: True, created: 0, existing: [...], structure_id, structure_revision}`。
5. 展开（D-03）：调 `ItemStructureExplodeService().explode_item(equipment.item_id, usage='production', qty=equipment.quantity or 1, as_of=effective_at, include_lineage=True)`；空结果 → `STRUCTURE_EMPTY`；异常向上抛（fail-closed）。
6. 组装基线行：`position_no = line_no[:20]`、`item_id`、`qty`（净需求）、`uom_id`（组件基本单位）、`source='ITEM_STRUCTURE'`、`source_structure_line_id`、`valid_from=effective_at`、`valid_to=None`、`status='ACTIVE'`、`deviation_reason=None`；`position_no` 重复 → `STRUCTURE_LINE_INVALID`。
7. 应用 `deviations`（可选 `[{structure_line_id|position_no, item_id?, qty?, uom_id?, serial_number_id?, deviation_reason}]`）：目标必须命中一条基线行（否则 `POSITION_NOT_FOUND`）；改 `item_id` → `source='MANUAL'` + `source_structure_line_id=None` + `deviation_reason` 必填；仅改 `qty` → 保留 `ITEM_STRUCTURE` + `deviation_reason` 必填（D-05）。
8. 逐行调用 `_validate_row(...)`（§6 BR-01~BR-13）；任一行失败整批不写。
9. 事务内批量插入；返回 `{idempotent: False, created: N, structure_id, structure_revision, rows: [...]}`。

**`replace_component(equipment_id, position_no, item_id, qty=None, uom_id=None, serial_number_id=None, source=None, source_structure_line_id=None, deviation_reason=None, effective_at=None, actor=None) -> Dict`**
1. 校验设备（同 5.2 步骤 2）；读当前行 `valid_to IS NULL AND status='ACTIVE' AND position_no=?` → 否则 `POSITION_NOT_FOUND`。
2. `effective_at` 默认今天；`< old.valid_from` → `EFFECTIVE_DATE_BEFORE_CURRENT`；`> 今天+365` → `EFFECTIVE_DATE_TOO_FAR`。
3. 缺省值：`qty=old.qty`；`uom_id` 未给时：同物料沿用 `old.uom_id`，换物料取新物料基本单位 `items.base_uom`；`source` 未给时：传了 `source_structure_line_id` → `ITEM_STRUCTURE`，否则 `MANUAL`；按 D-05 校验来源/偏差。
4. **幂等**：同位置已存在 `valid_from == effective_at` 的 `ACTIVE` 行且 `item_id/qty/uom_id/serial_number_id/source/source_structure_line_id/deviation_reason` 全同 → 返回 `{idempotent: True, new_line_id, ...}`；`effective_at` 相同但内容不同 → `POSITION_CONFLICT`。
5. `_validate_row(...)` 全检（含结构行归属、序列号、uom）；事务：旧行 `UPDATE valid_to=effective_at, status='REPLACED'`（`updated_*` 由审计）；插入新行 `valid_from=effective_at, status='ACTIVE', valid_to=None`（`position_no` 沿用旧行，D-04）。
6. 返回 `{idempotent: False, replaced_line_id, new_line_id, position_no, effective_at, source, deviation_reason}`。

**`remove_component(equipment_id, position_no, effective_at=None, reason=None, actor=None) -> Dict`**
同 `replace_component` 步骤 1–2（`effective_at` 默认今天，须 `>= old.valid_from`）；事务置旧行 `valid_to=effective_at`、`status='REMOVED'`；`reason` 非空写入 `note`（前缀「拆除原因：」）；无新行。返回 `{line_id, position_no, effective_at, status: 'REMOVED'}`。

**只读方法**
- `get_valid_rows(equipment_id, as_of=None) -> List[Dict]`：`as_of` 默认今天；返回 `valid_from <= as_of AND (valid_to IS NULL OR valid_to >= as_of)` 的行（含历史窗口内被替换/拆除的行），每行附 `is_current = (valid_to IS NULL)`；设备不存在 → `EQUIPMENT_NOT_FOUND`。
- `list_history(equipment_id, position_no=None) -> List[Dict]`：全量行按 `position_no ASC, valid_from ASC`。
- `diff_design_bom(equipment_id, structure_id=None, as_of=None) -> Dict`：
  - 设计侧 = `explode_item(..., as_of, include_lineage=True)` 的净需求映射 `position_no -> {item_id, qty, structure_line_id, line_no}`（D-02/D-03）；设备侧 = `get_valid_rows(equipment_id, as_of)` 当前行（`is_current=True`）；
  - 按 `position_no` 匹配（D-04），分类：`OK`（item 同且 qty 差 ≤1e-4）、`ITEM_DIFF`、`QTY_DIFF`、`MISSING_IN_ASSET`（设计有、设备无当前行）、`EXTRA_IN_ASSET`（设备有、设计无该位置）；`deviation_rows` 计数（有 `deviation_reason` 的行，含 OK 但带偏差）；
  - 输出：`{equipment_id, as_of, structure_id, structure_revision, summary: {ok, item_diff, qty_diff, missing_in_asset, extra_in_asset, deviation_rows}, rows: [{position_no, design: {...}|null, asset: {...}|null, diff, deviation_reason}]}`；只读、不修数据。

**校验单一实现**：`_validate_row(row, equipment, structure, design_map=None)` 同时被 `register_baseline` / `replace_component` / 守卫（系统通道）调用，禁止在动作或守卫复制规则（SS-B1）。

### 5.3 BO Actions（`meta/services/equipment_bom_actions.py` + `equipment_bom_line.yaml` 的 `action_runtime`）

- Handler 契约对齐 `asset_lifecycle_actions.py`：`_service()` 取 `EquipmentBomService()`、`_actor(params, context)`、`success/failure from meta.core.action_kernel`、`inject_user_context`；`except EquipmentBomError as error: return _fail(str(error), error.code)`；成功 `_ok(result, message)`（消息：基线完成/幂等命中、换件完成、拆除完成）。
- `equipment_bom_line.yaml` 增 `action_runtime:`（不改其它块）：

```yaml
action_runtime:
  - action_ref: equipment_bom_line.register_baseline
    handler: meta.services.equipment_bom_actions:register_baseline_handler
    description: "按设计 BOM 生成设备首次装配基线（幂等；已初始化不重复生成）"
    reason: "需校验设备/结构行归属并批量写入实际装配行"
    permission: equipment_bom_line:create
    governance: audit
    idempotent: true
    input_schema:
      type: object
      required: [equipment_id]
      properties:
        equipment_id: {type: integer}
        structure_id: {type: integer}
        deviations: {type: array}
        effective_at: {type: string}
        actor: {type: string}
  - action_ref: equipment_bom_line.replace_component
    handler: meta.services.equipment_bom_actions:replace_component_handler
    description: "换件/偏差登记（旧行 REPLACED + 新行 ACTIVE，同事务）"
    reason: "需保证换件时间链、结构行归属与偏差原因"
    permission: equipment_bom_line:update
    governance: audit
    idempotent: true
    input_schema:
      type: object
      required: [equipment_id, position_no, item_id]
      properties:
        equipment_id: {type: integer}
        position_no: {type: string}
        item_id: {type: integer}
        qty: {type: number}
        uom_id: {type: integer}
        serial_number_id: {type: integer}
        source: {type: string}
        source_structure_line_id: {type: integer}
        deviation_reason: {type: string}
        effective_at: {type: string}
        actor: {type: string}
  - action_ref: equipment_bom_line.remove_component
    handler: meta.services.equipment_bom_actions:remove_component_handler
    description: "拆除装配位（旧行 REMOVED + 失效日期，同事务）"
    reason: "需校验当前行与生效日并保留拆除原因"
    permission: equipment_bom_line:update
    governance: audit
    idempotent: true
    input_schema:
      type: object
      required: [equipment_id, position_no]
      properties:
        equipment_id: {type: integer}
        position_no: {type: string}
        effective_at: {type: string}
        reason: {type: string}
        actor: {type: string}
```

### 5.4 守卫（`meta/services/equipment_bom_guard_interceptor.py`，模式同 `equipment_guard_interceptor.py`）

- `objects = ('equipment_bom_line',)`；`actions = ('crud_create', 'crud_update', 'crud_delete')`；`guard_priority = 50`；`_guard(context, params, old)`：
  - 非服务系统通道（服务写入时带内部标记 `context.system_service == 'equipment_bom_service'` 或等价约定）→ 抛 `ValidationFailedError(message='设备装配行仅允许通过动作维护（register_baseline / replace_component / remove_component）', details=[{'code': 'DIRECT_WRITE_FORBIDDEN'}])`；
  - 系统通道 → 合并 `old` 与 `params` 调 `EquipmentBomService._validate_row`（不变量：`valid_to IS NULL ⇔ status='ACTIVE'`、当前行唯一、source/结构行/偏差/uom/序列号），失败抛 `ValidationFailedError(message, details=...)`。
- 读通道不拦截（列表/详情/导出可用；表单字段只读由 YAML 声明约束）。

### 5.5 只读 API（`meta/api/equipment_bom_api.py`）

- `GET /api/v1/equipment-bom/<int:equipment_id>`（query：`as_of` 可选）：返回 `{equipment_id, as_of, structure_id, structure_revision, rows: [...]}`（当前/时点视图）；权限 `equipment_bom_line:read`（缺则 `equipment:read`，实施时对齐）；租户过滤；404 `EQUIPMENT_NOT_FOUND`，400 日期非法，500 其余。
- `GET /api/v1/equipment-bom/<int:equipment_id>/diff`（query：`structure_id?`、`as_of?`）：返回 §5.2 diff 契约；404 `STRUCTURE_NOT_FOUND`，409 `STRUCTURE_AMBIGUOUS`。
- 注册到 `meta/core/app_builder.py` 与 `meta/server.py`（双份蓝图注册）；不新增菜单/前端（BO 列表/详情已存在，字段只读生效；动作按钮按 `action_runtime` 惯例暴露）。

### 5.6 元数据改动清单（T-B1，零 DDL）

1. `equipment_bom_line.yaml`：`action_runtime` 3 动作；`source_structure_line_id` / `status` / `valid_to` / `source` 加 `semantics.readonly_always: true` + `ui.editable: false` + `ui.import_visible: false`；`source_structure_line_id` 描述补「服务写，仅 source=ITEM_STRUCTURE」。
2. `equipment.yaml`：不改（`equipment_bom_lines` 反向关系已声明）。
3. 重生成派生元数据（rule catalog / BO capability / drift report 等，按 `meta/tools` 既有命令），跑 `python -m meta.tools.sync_schema --check` 零漂移。
4. 权限种子：若 `equipment_bom_line:create/update/read` 不存在 → 在权限种子补（不新增语义；记录到验收）。

---

## 6. 校验规则矩阵（`_validate_row` + 入口方法统一执行；禁止复制到动作/守卫）

| 规则 | 触发 / 判定 | 错误码 / 结果 | 入口 |
|---|---|---|---|
| **BR-01** | 设备不存在；`lifecycle_status ∈ {RETIRED, SCRAPPED}` | `EQUIPMENT_NOT_FOUND` / `EQUIPMENT_NOT_ACTIVE` | 全部写入口（baseline / replace / remove） |
| **BR-02** | 设备 `item_id` 为空 | `VALIDATION_ERROR` | baseline / diff |
| **BR-03** | 设计结构 0 条 active / >1 条 / 无行 | `STRUCTURE_NOT_FOUND` / `STRUCTURE_AMBIGUOUS` / `STRUCTURE_EMPTY` | baseline / diff / replace（结构行校验前） |
| **BR-04** | `source=ITEM_STRUCTURE`：`source_structure_line_id` 不存在、不属于设备物料的结构、结构父项 `item_id ≠ equipment.item_id`、行不在结构日期窗 | `STRUCTURE_LINE_INVALID` / `ITEM_NOT_IN_STRUCTURE` | replace / baseline / 守卫（系统通道） |
| **BR-05** | `ITEM_STRUCTURE` 缺 `source_structure_line_id`；`MANUAL` 却带 `source_structure_line_id` | `SOURCE_LINE_REQUIRED` / `SOURCE_LINE_FORBIDDEN` | 同上 |
| **BR-06** | `ITEM_STRUCTURE` 时 `item_id ≠ 结构行 component_item_id`；或 `qty` 与设计净需求不等且无 `deviation_reason` | `ITEM_NOT_IN_STRUCTURE` / `DEVIATION_REASON_REQUIRED` | replace / baseline / 守卫 |
| **BR-07** | `source=MANUAL` 且 `deviation_reason` 空/空白 | `DEVIATION_REASON_REQUIRED` | 全部写入口 |
| **BR-08** | `qty <= 0`、精度 > 4；`uom_id` 与物料基本单位不可换算 | `QTY_INVALID` / `UOM_INVALID` | 全部写入口 |
| **BR-09** | `serial_number_id` 不存在 / 与行 `item_id` 不同物料 / 该序列号已有 `valid_to IS NULL` 当前行 | `SERIAL_NOT_FOUND` / `SERIAL_ITEM_MISMATCH` / `SERIAL_ALREADY_ACTIVE` | 全部写入口 |
| **BR-10** | 生效日早于旧行 `valid_from`；生效日 > 今天 + 365 天 | `EFFECTIVE_DATE_BEFORE_CURRENT` / `EFFECTIVE_DATE_TOO_FAR` | replace / remove / baseline（`effective_at`） |
| **BR-11** | 同设备同位置 >1 条 `valid_to IS NULL`；`valid_to IS NULL ⇔ status='ACTIVE'` 不成立；`uk_bom_pos` 冲突 | `CURRENT_ROW_CONFLICT` / `POSITION_CONFLICT` | 服务事务 + 守卫（系统通道） |
| **BR-12** | 非服务通道对 `equipment_bom_lines` 的 create/update/delete | `DIRECT_WRITE_FORBIDDEN` | 守卫 |
| **BR-13** | baseline 时设备已有当前行 | 成功结果 `{idempotent: true, created: 0}`（非错误，D-10） | `register_baseline` |

- **代码组织**：规则判定集中在 `EquipmentBomService._validate_row`；结构/来源/偏差规则只在此处实现一次；守卫/动作只调用，不复制。
- **日期语义**：`effective_at`/`as_of` 一律 `YYYY-MM-DD`（字符串或 date 归一化）；时区口径同项目既有日期口径（业务日，不引入时间片）。

---

## 7. 任务拆分与实现方案

| 任务 | 优先级 | 改动文件 | 依赖 | 验收 |
|---|---|---|---|---|
| **T-B0 展开口径补 lineage** | P0（前置，可并入 T-B1） | `meta/services/item_structure_explode_service.py`：`explode_item(..., include_lineage=False)`（默认 False 保持既有返回；True 时每个叶子组件附加 `structure_line_id`、`line_no`；幻影穿透/可选默认/日期窗口径不变）；补 explode 回归测试（既有用例不变 + lineage 用例） | T05 收敛后的同一实现（不得另写展开） | `python d:\filework\test.py --file <explode 测试文件>` 全绿；既有调用方零变化 |
| **T-B1 设备 BOM 服务 + 动作 + 守卫 + 元数据** | P0 | 新增 `meta/services/equipment_bom_service.py`（含 `EquipmentBomError`、`_validate_row`、`register_baseline` / `replace_component` / `remove_component` / `get_valid_rows` / `list_history` / `diff_design_bom`）；新增 `meta/services/equipment_bom_actions.py`（3 handler）；新增 `meta/services/equipment_bom_guard_interceptor.py`；改 `meta/schemas/equipment_bom_line.yaml`（`action_runtime` 3 动作 + 四字段只读/不可导入，§5.6）；重生成派生元数据 | T-B0 | `sync_schema --check` 零漂移；新增 `meta/tests/service/asset/test_equipment_bom_service.py` 全绿（§8）；无 DDL |
| **T-B2 种子（演示/回归数据）** | P0 | 新增 `init_asset_bom_seed.py`（沿用既有种子脚本目录与 `SCN` 前缀惯例）：S15 = 1 台设备（`equipment_no='SCN-EQ-KIT-001'`，`item_id` 指向 SCN 结构父项、`quantity=1`、`org` 取默认、`lifecycle_status=INSTALLED`）+ 1 条 active `production` 结构（≥3 叶子行：常规/可选默认/幻影）+ `register_baseline` 生成基线 + 1 行偏差（`MANUAL` 替换 + `deviation_reason`）+ 1 条换件历史（replace 后旧行 REPLACED / 新行 ACTIVE）；幂等（按 equipment_no/position+valid_from 查重）；`--cleanup` | T-B1 | 运行两次幂等；查询计数符合预期；`--cleanup` 清理干净 |
| **T-B3 读取/对账 API** | P1 | 新增 `meta/api/equipment_bom_api.py`（`GET /api/v1/equipment-bom/<equipment_id>`、`GET .../diff`）；注册 `meta/core/app_builder.py` 与 `meta/server.py`（双份）；权限复用 `equipment_bom_line:read`（缺则对齐）；错误映射（§5.5） | T-B1 | 新增 `meta/tests/api/test_equipment_bom_api.py` 或服务层 diff 用例全绿（§8）；只读无副作用 |
| **T-B4 前端/菜单接线（可选）** | P2 | 复用既有 BO 列表/详情（只读字段生效）；如需「对照设计 BOM」按钮/差异面板，按动作与 API 另行评估 | T-B3 | 视业务需要 |
| **T-B5 下游联动** | P2 | 工单完工/领料后调用 `replace_component`（提示或触发）；`work_definition_item_requirements` 只读引用设备 BOM；SBOM 派生视图（设计结构 ∩ `items.maintainable`）；`component_equipment_id` 评估；`install`/`dismantle` 与基线联动 | T-B1/T-B3 + 业务触发 | 另立子任务 |

**提交建议**（每任务单独 commit，不 push）：
1. `feat(bom): explode_item 支持 include_lineage 返回来源结构行` — T-B0
2. `feat(asset): 设备装配 BOM 服务、换件/偏差动作与守卫（启用 equipment_bom_lines）` — T-B1 + T-B2（可拆两个 commit：服务与元数据 / 种子）
3. `feat(asset): 设备 BOM 只读查询与设计 BOM 差异对账 API` — T-B3

**实施顺序约束**：
- T-B0 必须先行（T-B1 依赖 lineage；不得在 T-B1 内自写遍历 `item_structure_lines` 展开——SS-B2）。
- T-B1 的 `diff_design_bom` 与 `register_baseline` 共用同一设计侧展开函数（私有 `_explode_design(equipment, structure_id, as_of)`），禁止两份设计侧需求构造。
- T-B2 种子与既有 S1–S10（BOM 场景）兼容：结构用 SCN 前缀新建，不复用/不改既有种子场景。

---

## 8. 测试矩阵（`meta/tests/service/asset/test_equipment_bom_service.py`；API 冒烟可同文件或 `meta/tests/api/test_equipment_bom_api.py`）

| # | 用例 | 断言要点 |
|---|---|---|
| 1 | `test_explode_item_lineage`（T-B0） | `include_lineage=True` 叶子组件带 `structure_line_id`/`line_no`；默认 `False` 与旧返回一致；幻影穿透/可选默认/日期窗不变 |
| 2 | `test_register_baseline_generates_rows` | 基线行 = 默认展开（可选默认纳入、可选非默认剔除、幻影穿透）；`source=ITEM_STRUCTURE` 且 `source_structure_line_id` 全部指向结构行；`status=ACTIVE`、`valid_to IS NULL`；`position_no=line_no` |
| 3 | `test_register_baseline_idempotent` | 二次调用返回 `idempotent=True, created=0`，行数不变（D-10） |
| 4 | `test_register_baseline_equipment_guards` | 设备不存在 → `EQUIPMENT_NOT_FOUND`；`RETIRED/SCRAPPED` → `EQUIPMENT_NOT_ACTIVE`；无 `item_id` → `VALIDATION_ERROR` |
| 5 | `test_register_baseline_structure_resolution` | 两条 active production 结构 → `STRUCTURE_AMBIGUOUS`；无结构 → `STRUCTURE_NOT_FOUND`；active 结构无行 → `STRUCTURE_EMPTY` |
| 6 | `test_register_baseline_deviations` | 改 item → `MANUAL` + `source_structure_line_id=NULL` + `deviation_reason`；仅改 qty → 保留 `ITEM_STRUCTURE` + `deviation_reason`；缺 `deviation_reason` → `DEVIATION_REASON_REQUIRED` |
| 7 | `test_replace_component_time_chain` | 旧行 `REPLACED` + `valid_to=effective_at`；新行 `ACTIVE` + `valid_to=NULL`；`get_valid_rows(today)` 仅新行；`get_valid_rows(旧日期)` 返回旧行且 `is_current=False` |
| 8 | `test_replace_component_validations` | 结构行归属/父项不符 → `ITEM_NOT_IN_STRUCTURE`/`STRUCTURE_LINE_INVALID`；`ITEM_STRUCTURE` 缺行 → `SOURCE_LINE_REQUIRED`；`MANUAL` 带行 → `SOURCE_LINE_FORBIDDEN`；`qty<=0` → `QTY_INVALID`；uom 不可换算 → `UOM_INVALID`；`effective_at < old.valid_from` → `EFFECTIVE_DATE_BEFORE_CURRENT`；`> today+365` → `EFFECTIVE_DATE_TOO_FAR` |
| 9 | `test_replace_component_idempotent_and_conflict` | 同 `effective_at` 同内容 → `idempotent=True`；不同内容 → `POSITION_CONFLICT` |
| 10 | `test_replace_component_serial_checks` | 序列号不存在 → `SERIAL_NOT_FOUND`；不同物料 → `SERIAL_ITEM_MISMATCH`；该序列号已有当前行 → `SERIAL_ALREADY_ACTIVE` |
| 11 | `test_remove_component` | 旧行 `REMOVED` + `valid_to`，`note` 含拆除原因；移除后 `replace_component` → `POSITION_NOT_FOUND` |
| 12 | `test_direct_write_forbidden` | 通用 BO create/update/delete 被守卫拒绝（`DIRECT_WRITE_FORBIDDEN`）；读/列表可用 |
| 13 | `test_status_valid_to_invariant` | `valid_to IS NULL ⇔ status='ACTIVE'` 被破坏（如直接造 `valid_to=NULL + REMOVED`）→ 守卫/服务 `CURRENT_ROW_CONFLICT` |
| 14 | `test_diff_design_bom_classes` | `OK` / `ITEM_DIFF` / `QTY_DIFF` / `MISSING_IN_ASSET` / `EXTRA_IN_ASSET` 各一例；`summary` 计数与 `deviation_rows` 正确；输出含 `structure_id/structure_revision` |
| 15 | `test_diff_after_replace_and_remove` | 换件为 `MANUAL` 后原位置 `ITEM_DIFF` + `deviation_reason`；拆除后 `MISSING_IN_ASSET`；只读不写库 |
| 16 | `test_no_inventory_side_effects` | 全部写方法前后 `inventory_balance` / `inventory_transactions` / `inventory_reservations` 行数与值不变（SS-B4） |
| 17 | `test_metadata_readonly_declared` | `source_structure_line_id`/`status`/`valid_to`/`source` 具备 `readonly_always` + `ui.editable:false`（读取 BO 元数据断言） |
| 18 | `test_action_handlers_smoke` | 3 个 handler 成功返回 `success` 结构、错误返回 `error.code`（同 `asset_lifecycle_actions` 风格） |
| 19 | `test_api_get_and_diff`（T-B3） | 200 结构；400 非法 `as_of`；404 设备/结构不存在；409 `STRUCTURE_AMBIGUOUS`；权限/租户校验 |

---

## 9. 验收清单（2026-12-20 实施完成回填）

- [x] T-B0：`test_item_structure.py` 87 项全绿（含新增 3 项 lineage/可选默认用例）；`include_lineage=False` 行为不变；既有调用方零改动。
- [x] T-B1：`test_equipment_bom_service.py` 19 项全绿；无 DDL；`action_runtime` 3 动作可被 `action_runtime_loader` 加载；`equipment_bom_bp` 与 `EquipmentBomGuardInterceptor` 已注册。
  - 备注：`sync_schema --check --against snapshot --source sqlite` 的 5 处漂移（`doc_flow_rule` / `extension_package_installations` / `feature_flag_overrides` / `package_deployments` / `seed_deployments`）与 1 处 LINT（`absence_plan.eligibility_scope`）均为其他会话在途 YAML 草稿，**不含 `equipment_bom_line`**；本规格零 DDL，未全量重生成 `generated_schema.sql` 以免混入他人草稿。
  - 备注：`items` 基本单位字段实名为 `base_uom`（D-08 文中 `base_uom_id` 按实库字段实现）。
  - 备注：幻影穿透叶子行（父结构为虚拟件子结构）在 `_validate_row` 中按「结构父项 == 设备物料 或 设备设计结构经幻影链可达」判定归属（D-03 与 D-05 的交集口径），跨设备/非幻影错结构行仍 `ITEM_NOT_IN_STRUCTURE`。
  - 备注：D-11 的不可导入声明落在 `semantics.import_visible: false`（加载器唯一识别路径），`ui.editable: false` + `semantics.readonly_always: true` 同步声明。
- [x] 只读/守卫：通用 BO 直写被拒（`DIRECT_WRITE_FORBIDDEN`）；四字段只读声明生效（测试 #12/#17）。
- [x] SS 复核：`equipment_bom_service.py` 展开一律调用 `ItemStructureExplodeService.explode_item(include_lineage=True, include_optional_defaults=True)`；`item_structure_lines` 仅用于 `_validate_row` 结构行校验与 `_phantom_reaches_item` 幻影可达判定；基线/对账共用 `_explode_design`。
- [x] 无库存/工单副作用：测试 #16 通过；`work_order_*` / `work_definition_*` 未被写。
- [x] T-B2：`python -m meta.scripts.init_asset_bom_seed` 两次运行幂等（首次 created=5，二次 idempotent=True）；`--cleanup` 清理 6 行装配行/1 设备/6 结构行/2 结构/8 物料；`--verify` 4 项 PASS（1 设备、5 条基线当前行、1 条 MANUAL 偏差、位置 10 换件历史）；当前实库保留 S15 演示数据。
- [x] T-B3（P1）：`GET /api/v1/equipment-bom/<id>` 与 `.../diff` 已在 `app_builder.py` 与 `server.py` 双处注册；状态码/错误码按 §5.5；diff 五类分类正确（测试 #14/#15/#19）。
- [x] 权限：权限码由 `PermissionSyncService.sync_all()` 从 BO 注册表自动派生（`equipment_bom_line:create/update/read/delete`），无需手工补种子；`equipment_bom_line:read` 由 API 复用；测试 #17 断言 `derive_object_permissions(equipment_bom_line)` 含四个标准 CRUD 码且 3 个动作的 `permission` 均在派生集合内。
- [x] P2（T-B4/T-B5）未开始、无残留半成品代码。

---

## 10. 不做清单（防误改）

- 不新建资产 BOM / SBOM 主数据表；不加列/索引；不改 `uk_bom_pos`；不物理删除行。
- 不把设备 BOM 纳入 `engineering_changes`；不自动把设计变更同步到设备 BOM。
- 不在设备 BOM 任何方法写 `inventory_*` 或创建库存单据；资产账 ≠ 库存账。
- 不建 `component_equipment_id`（v1）；不做多级递归 BOM；不做序列号/批次 effectivity。
- 不做 SBOM 独立视图；不接 `items` 四开关（asset spec D3 维持）；不改 `work_definition_item_requirements` / `work_order_components` 结构。
- 不新增菜单/权限码/前端页面（v1）；不改既有 `equipment.yaml` 8 个 Action；不自动随 `install`/`commission` 生成基线。
- 不修改既有 S1–S10 BOM 种子场景（S15 独立新建）。

---

## 11. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-20 | v1.0 | 初版（基于 research-plm-asset-bom-2026-12-20.md）：设备装配 BOM 启用规格（零 DDL）；D-01~D-12 默认决策；SS-B1~SS-B10 + MD 审视；`EquipmentBomService` / BO Actions / 守卫 / 只读 API 契约；BR-01~BR-13 校验矩阵；T-B0~T-B5 任务与实现方案；19 项测试矩阵；验收与不做清单 |
| 2026-12-20 | v1.1 | 实施落地记录（T-B0~T-B3）：explode 增 `include_lineage` / `include_optional_defaults`；新增 `equipment_bom_service.py` / `equipment_bom_actions.py` / `equipment_bom_guard_interceptor.py` / `equipment_bom_api.py`；`equipment_bom_line.yaml` 增 3 动作 + 四字段只读声明；新增 `init_asset_bom_seed.py`（S15）；测试 19 项 + explode 回归 87 项全绿；§9 回填实施口径差异（items.base_uom、幻影叶子归属、semantics.import_visible、权限自动派生） |
