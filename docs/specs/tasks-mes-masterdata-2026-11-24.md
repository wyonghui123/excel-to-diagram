# MES 主数据 P1 实现任务（T1–T9 · M1 门禁）

> 依据：`spec-mes-masterdata-2026-11-24.md` v1.4 §24 任务分解 + **§25 实现裁定（D-1–D-5，覆盖同名条目）**。
> 范围：P1 模型（T1–T9，已完成）+ 第二分册（T10–T15，见文末「阶段二」）+ 第三分册（T16–T19，见文末「阶段三」，依据 spec v1.5 §26）。
> 执行约束：不 commit 主工作树；测试唯一入口 `python d:\filework\test.py`；**不手改** `meta/schemas/generated_schema.sql`。

## 0. 执行契约

**允许改动**

| 类型 | 路径 |
|---|---|
| 新建 | `meta/migrations/v364__mes_masterdata_enums.py`、`meta/schemas/reason_code.yaml` |
| 修改 | `meta/schemas/work_definition.yaml`（仅加索引）、`work_definition_operation.yaml`、`work_definition_item_requirement.yaml`、`operation_resource_requirement.yaml`、`resource_capacity.yaml`、`resource_group.yaml` |
| 生成物 | `meta/schemas/generated_schema.sql`、`meta/schemas/.schema_version.json`、租户表清单（仅由生成命令改写） |

**禁止**：改 `items.yaml`、`work_definition_operation_output.yaml`（D-2/D-4）；建 `operation_parameters` 表（P2）；加 `work_center_id`；给 `reason_code` 加 `org_scope`。

**完成判据**：`sync_schema --check` 0 漂移 + `reason_codes` 在 DDL 中且不在租户表清单 + 枚举 API 取到全部新值。

---

## [x] T1 枚举注册（迁移 v364）

**文件**：新建 `meta/migrations/v364__mes_masterdata_enums.py`

**实现**（照 `v175__resource_domain_foundation.py::_do_enums` 的「先查后用」写法；entrypoint 照 `v363` 的 `migrate/verify/rollback + __main__`）：

```python
# 既有类型追加值：(enum_type_id, ((code, name, name_en), ...))
ENUM_APPENDS = (
    ('definition_kind', (
        ('standard_operation', '标准工序', 'Standard Operation'),
    )),
    ('resource_group_kind', (
        ('station', '工位', 'Station'),
        ('work_unit', '工作单元', 'Work Unit'),
    )),
)

# 新建类型：(enum_type_id, 显示名, 描述, values)
ENUM_TYPES = (
    ('supply_type', '供应方式', '备件供应方式（推式领料 / 拉式倒冲）',
     (('push', '推式', 'Push'), ('pull', '拉式', 'Pull'))),
    ('reason_code_scope', '原因码适用范围', '原因码的业务域',
     (('production', '生产', 'Production'), ('quality', '质量', 'Quality'),
      ('wms', '仓储', 'WMS'), ('transport', '运输', 'Transport'),
      ('common', '通用', 'Common'))),
    ('reason_category', '原因码分类', '原因码的业务分类',
     (('scrap', '报废', 'Scrap'), ('reject', '拒收', 'Reject'),
      ('deviation', '偏差', 'Deviation'), ('downtime', '停机', 'Downtime'),
      ('exception', '异常', 'Exception'))),
)
```

- 建类型：`INSERT INTO enum_types (id, name, category, mutability, dimension_schema, description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))`，存在则 `[SKIP]`。
- 建值：`INSERT INTO enum_values (enum_type_id, code, name, name_en, sort_order, is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))`，`sort_order` 从 1 起；`(enum_type_id, code)` 存在则跳过（保证追加不破坏既有值顺序）。
- `migrate` 前校验 `enum_types` / `enum_values` 存在，否则返回 False；`rollback` **只删** `ENUM_TYPES` 的值与类型，不删 `ENUM_APPENDS` 的既有类型。
- `verify`：断言 3 个新类型存在、5 个类型的值集合与上表完全一致（含既有值）。

**验证**

```
python meta\migrations\v364__mes_masterdata_enums.py migrate
python meta\migrations\v364__mes_masterdata_enums.py verify
```

（若 `--db-path` 为空则走 `meta.core.db_path.get_meta_db_path()`；先看 `--help` 确认参数。）

---

## [x] T2 `work_definition_operation.yaml`（+7 字段，+2 索引）

插入位置：`- id: qty_per` 块之后、`- id: status` 之前。

```yaml
  - id: source_standard_operation_id
    name: 来源标准工序
    type: integer
    db_column: source_standard_operation_id
    nullable: true
    description: 引用的标准工序（目标 definition_kind=standard_operation）；弱引用，不建外键
    semantics:
      meaning: 来源标准工序
    ui:
      widget: number
      fieldGroup: 标准工序
      fieldGroupPosition: 45

  - id: is_referenced
    name: 仍引用标准工序
    type: boolean
    db_column: is_referenced
    required: true
    default: false
    description: true = 仍引用标准工序；false = 已脱钩（保留来源痕迹）
    semantics:
      meaning: 是否仍引用标准工序
      filterable: true
      filter_type: boolean
      filter_label: 引用标准工序
      filter_scope: local
    ui:
      widget: switch
      fieldGroup: 标准工序
      fieldGroupPosition: 46

  - id: is_count_point
    name: 报工点
    type: boolean
    db_column: is_count_point
    required: true
    default: true
    description: 是否报工点（与自动过账互斥）
    semantics:
      meaning: 是否报工点
    ui:
      widget: switch
      fieldGroup: 执行属性
      fieldGroupPosition: 47

  - id: is_auto_transact
    name: 自动过账
    type: boolean
    db_column: is_auto_transact
    required: true
    default: false
    description: 是否自动过账（与报工点互斥）
    semantics:
      meaning: 是否自动过账
    ui:
      widget: switch
      fieldGroup: 执行属性
      fieldGroupPosition: 48

  - id: is_outside_processing
    name: 外协工序
    type: boolean
    db_column: is_outside_processing
    required: true
    default: false
    description: 外协标记；P1 仅标记，不建外协链
    semantics:
      meaning: 是否外协工序
      filterable: true
      filter_type: boolean
      filter_label: 外协工序
      filter_scope: local
    ui:
      widget: switch
      fieldGroup: 执行属性
      fieldGroupPosition: 49

  - id: min_queue_minutes
    name: 最小排队工时（分钟）
    type: number
    db_column: min_queue_minutes
    nullable: true
    description: 排队时间下限；空表示不限
    constraints:
      - type: numeric_range
        gte: 0
        decimal_places: 0
    semantics:
      meaning: 最小排队工时
    ui:
      widget: number
      fieldGroup: 工时
      fieldGroupPosition: 85

  - id: max_queue_minutes
    name: 最大排队工时（分钟）
    type: number
    db_column: max_queue_minutes
    nullable: true
    description: 排队时间上限；空表示无上限
    constraints:
      - type: numeric_range
        gte: 0
        decimal_places: 0
    semantics:
      meaning: 最大排队工时
    ui:
      widget: number
      fieldGroup: 工时
      fieldGroupPosition: 86
```

`indexes:` 追加：

```yaml
  - fields: [source_standard_operation_id]
    name: idx_wd_operation_source_std
  - fields: [is_outside_processing]
    name: idx_wd_operation_outside
```

`ui_view_config.form.sections` 追加 3 行；`detail.tabs[0].fields` 追加 7 个 id：

```yaml
      - title: 标准工序与执行
        columns:
          - fields: [source_standard_operation_id, is_referenced]
          - fields: [is_count_point, is_auto_transact, is_outside_processing]
          - fields: [min_queue_minutes, max_queue_minutes]
```

---

## [x] T3 两个子表扩展

### T3a `work_definition_item_requirement.yaml`（+3 字段，+1 索引）

插入位置：`- id: is_optional` 之后、`- id: note` 之前。

```yaml
  - id: is_adhoc
    name: 临时物料
    type: boolean
    db_column: is_adhoc
    required: true
    default: false
    description: 非 BOM 组件；true 时必须指定工序（operation_seq 非空）
    semantics:
      meaning: 是否临时物料
      filterable: true
      filter_type: boolean
      filter_label: 临时物料
      filter_scope: local
    ui:
      widget: switch

  - id: substitute_group
    name: 替代组
    type: string
    db_column: substitute_group
    nullable: true
    max_length: 30
    description: 替代组；同工序同组内的备件可互换（至少 2 行）
    semantics:
      meaning: 备件替代组
      data_category: code
      searchable: true
    ui:
      widget: input

  - id: supply_type
    name: 供应方式
    type: string
    db_column: supply_type
    nullable: true
    default: push
    max_length: 20
    description: 供应方式（推式领料 / 拉式倒冲）
    enum_values:
      - value: push
        label: 推式
        color: primary
        is_initial: true
      - value: pull
        label: 拉式
        color: success
    value_help:
      source:
        type: enum
        enum_type_id: supply_type
        sort_by: sort_order
      behavior:
        validation: true
        binding_strength: strict
        multiple: false
      presentation:
        result_type: dropdown
    semantics:
      meaning: 备件供应方式
      filterable: true
      filter_type: enum
      filter_label: 供应方式
      filter_scope: local
    ui:
      widget: select
```

`indexes:` 追加：

```yaml
  - fields: [substitute_group]
    name: idx_wd_item_req_subst
```

### T3b `operation_resource_requirement.yaml`（+2 字段，+1 relation）

插入位置：`- id: qty` 之后、`- id: required_skill_id` 之前。

```yaml
  - id: usage_per_unit
    name: 单位用量
    type: number
    db_column: usage_per_unit
    nullable: true
    decimal_places: 6
    description: 每单位产出的资源用量（工时/次数）；空表示按需求量
    constraints:
      - type: numeric_range
        gt: 0
        decimal_places: 6
    semantics:
      meaning: 每单位产出资源用量
    ui:
      widget: number
      fieldGroup: 认定
      fieldGroupPosition: 55

  - id: usage_uom_id
    name: 用量单位
    type: integer
    db_column: usage_uom_id
    nullable: true
    description: 用量单位（TIME / COUNT 组）；空表示按需求量的默认单位
    semantics:
      meaning: 用量单位引用
      display:
        type: association
        target_type: uom
        display_field: name
        placeholder: "按需求量单位"
    value_help:
      source:
        type: bo
        target_bo: uom
        value_field: id
        display_field: name
        code_field: code
        apply_target_permissions: true
      behavior:
        multiple: false
        validation: true
        binding_strength: strict
        min_search_length: 0
      presentation:
        result_type: dialog
        display_format: "{code} - {name}"
        columns:
          - field: code
            label: 单位编码
            width: 120
          - field: name
            label: 单位名称
            width: 160
    ui:
      widget: select
      relation: uom
      multiple: false
      clearable: true
      fieldGroup: 认定
      fieldGroupPosition: 56
```

`relations:` 追加：

```yaml
  - id: requirement_to_usage_uom
    name: 用量单位
    type: reference
    target: uom
    source_field: usage_uom_id
    target_field: id
    cardinality: N:1
    description: 用量单位引用（可空；真外键）
```

---

## [x] T4 `resource_capacity`（+3 字段）与 `resource_group`（+2 枚举值）

### T4a `resource_capacity.yaml`

插入位置：`- id: utilization_pct` 之后、`- id: valid_from` 之前。

```yaml
  - id: is_available_24h
    name: 24 小时可用
    type: boolean
    db_column: is_available_24h
    required: true
    default: false
    description: 是否 24 小时可用；true 时 hours_per_day 必须为空
    semantics:
      meaning: 是否 24 小时可用
      filterable: true
      filter_type: boolean
      filter_label: 24 小时可用
      filter_scope: local
    ui:
      widget: switch
      fieldGroup: 产能
      fieldGroupPosition: 75

  - id: efficiency_pct
    name: 效率（%）
    type: number
    db_column: efficiency_pct
    nullable: true
    default: 100
    description: 效率百分比（1–100）
    constraints:
      - type: numeric_range
        gte: 1
        lte: 100
    semantics:
      meaning: 产能效率百分比
    ui:
      widget: number
      fieldGroup: 产能
      fieldGroupPosition: 76

  - id: hours_per_day
    name: 每日可用小时
    type: number
    db_column: hours_per_day
    nullable: true
    description: 非 24 小时制时每日可用小时数（0–24）
    constraints:
      - type: numeric_range
        gte: 0
        lte: 24
    semantics:
      meaning: 每日可用小时数
    ui:
      widget: number
      fieldGroup: 产能
      fieldGroupPosition: 77
```

索引不动（复用既有 `uq_resource_capacity`）。

### T4b `resource_group.yaml`

`group_kind.enum_values` 末尾（`site_group` 之后）追加：

```yaml
      - value: station
        label: 工位
        color: info
      - value: work_unit
        label: 工作单元
        color: warning
```

`description` 同步为「资源组类型（工作中心/班组/资源池/车队/场地组/工位/工作单元）」。

---

## [x] T5 `work_definition.yaml`（仅 +1 索引，落实 D-1）

`indexes:` 追加：

```yaml
  - fields: [valid_from, valid_to]
    name: idx_work_definitions_validity
```

不新增 `effective_from/effective_to`；不改既有 `valid_from/valid_to` 类型。

---

## [x] T6 新建 `meta/schemas/reason_code.yaml`

参照同类字典表（`tax_code.yaml` / `rate_type.yaml`）完整结构：header 注释、`aspects`、`semantics`、`deletion_policy`、`audit`、`fields`、`indexes`、`ui_view_config`。字段与约束：

| 字段 | 类型 | 必填/默认 | 标注 |
|---|---|---|---|
| `id` | integer | PK | `primary_key: true` |
| `scope` | string(20) | 必填 | 枚举 `reason_code_scope`；`filterable` |
| `code` | string(30) | 必填 | `business_key: true` + `immutable: true` + `data_category: code` + `searchable` |
| `name` | string(100) | 必填 | `display_name: true` + `searchable` |
| `category` | string(30) | 可空 | 枚举 `reason_category`；`filterable` |
| `description` | string(255) | 可空 | — |
| `is_active` | boolean | 必填 / `true` | `filterable` |
| `sort_order` | integer | 可空 | `numeric_range` gte 0 |
| `created_at` / `updated_at` | datetime | — | `audit_field: true` |

```yaml
id: reason_code
name: 原因码
table_name: reason_codes
description: 全局原因码字典（生产/质量/仓储/运输）
display_name_field: name
aspects: [audit_aspect]

semantics:
  meaning: 原因码
  category: reference_data
  business_key: []
  aliases: [原因码, reason code]

deletion_policy:
  mode: restrict
  restrict_on: []
  cascade_delete: []

audit:  # 与 work_definition_operation 同款五段式
  ...

indexes:
  - fields: [scope, code]
    unique: true
    name: uidx_reason_codes_scope_code
  - fields: [scope, category, is_active]
    name: idx_reason_codes_scope_category
```

- **无 `org_scope`**、无 `org_id`（MD-M4）；`scope` + `category` 均双写 `enum_values` + `value_help.source.enum_type_id`（MD-M1）。
- `ui_view_config`：`skip_auto_menu: false`；list 列 `scope/code/name/category/is_active/sort_order`，`is_active` 与 `category` 可筛选；form 分「基本信息（scope,code,name,category）」「其他（description,is_active,sort_order）」；detail 单 tab 全字段。

---

## [x] T7（P2，跳过 / 2026-12-18 校准）

`operation_parameter.yaml` 取消新建（superseded：由既有 `process_instruction` 接管，见 `spec-mes-masterdata-followup-2026-12-18.md` PE-M5）；`equipment` 校准/寿命字段已由 PE-M2 在 followup 实现（v620 + 两个守卫）。

---

## [x] T8 生成 DDL 与租户表清单

```
python -m meta.tools.sync_schema --generate
python tools/gen_tenant_tables.py
```

**必须验证（L5：不信 exit 0）**

```
git -C d:\filework\excel-to-diagram status --short meta/schemas/generated_schema.sql meta/schemas/.schema_version.json
Select-String -Path meta\schemas\generated_schema.sql -Pattern "CREATE TABLE IF NOT EXISTS reason_codes"
Select-String -Path meta\schemas\generated_schema.sql -Pattern "is_outside_processing|usage_per_unit|hours_per_day"
Select-String -Path meta\schemas\generated_schema.sql -Pattern "work_center_id"   # 必须 0 命中
```

租户表清单：`reason_codes` 必须**不在**清单内；`operation_parameters` 未建（P2）。

**回滚**：`git checkout -- meta/schemas/generated_schema.sql meta/schemas/.schema_version.json`（YAML 保留）。

---

## [x] T9 漂移校验

```
python -m meta.tools.sync_schema --check --against <基线快照>
```

- 先用 `python -m meta.tools.sync_schema --help` 确认 `--against` 所需快照格式与位置（仓库既有基线或本轮生成前的 `generated_schema.sql` 副本）。
- 判定：**0 漂移**为通过；若有漂移，逐条比对是否本轮引入，非本轮引入的记入报告但不回改。

---

## 门禁与提交

| 检查 | 命令 | 判据 |
|---|---|---|
| 枚举 | `v364 ... verify` | PASS，值集合一致 |
| DDL | 生成 + 三个 Select-String | reason_codes 存在、新列存在、无 work_center_id |
| 漂移 | `sync_schema --check` | 0 漂移 |
| 回归 | `python d:\filework\test.py --file meta/tests/test_resource_domain_schema.py` | 全绿（防 resource_group 枚举破坏既有断言） |

清零后按 `efficient-git-workflow` 在独立 worktree 提交，消息体注明 `spec v1.4 §25 D-1..D-5`。

## 待批准

1. §25 的 5 条裁定（尤其 **D-4 复用 `batch_tracked`/`serial_tracked`、放弃 `lot_control=warn` / `serial_control=preset`**）是否认可。
2. 本轮不实现 P2（`operation_parameter`、设备校准/寿命）。
3. `work_definition.valid_from/valid_to` 维持 `date` 日粒度，不升级为 datetime。

---

## 执行记录（2026-11-24）

| 项 | 结果 |
|---|---|
| `v364 migrate / verify` | `[v364 verify] PASS`（definition_kind +standard_operation；resource_group_kind +station/work_unit；新建 supply_type / reason_code_scope / reason_category） |
| `sync_schema --generate` | Exit 0，`generated_schema.sql` 已含 `reason_codes` 与全部新列 |
| `sync_schema --check --against snapshot` | 表缺失 0 / 列缺失 0 / 类型不符 0 / CHECK 0 → **0 漂移** |
| `gen_tenant_tables.py` | tenant=278 exempt=5 shared=3；`reason_codes` 仅在 `SCHEMA_SHARED_TABLES` |
| 回归 `test_resource_domain_schema.py` | 32 passed |
| 回归 `test_resource_domain_p2b_schema.py` | 29 passed（同步修期望值：`definition_kind` 补 `maintenance`+`standard_operation`；FK 补 `usage_uom_id → uoms`） |
| 回归 `test_work_definition_sequence_schema.py` | 19 passed |
| 回归 `test_production_version_schema.py` | 21 passed |
| 未实现（P2） | `operation_parameter`、`equipment` 校准/寿命、`cost_share_pct`（D-2 复用 `cost_allocation_pct`） |
| 既有债务（非本轮引入） | `employee_shift_assignments.work_center_id` 2 处；LINT-3 全库清零归 T11 |

---

# 阶段二：规则就绪（T10–T15）

> 依据 spec v1.4 §15 / §22 / §24 / §25。前置门禁 M1（T1–T9）已过。
> 测试唯一入口：`python d:\filework\test.py --file|--single|--failed`（禁 pytest）。

## [x] T10 业务守卫（P1 子集：G1–G6、G9–G11、G13–G14）

### T10.1 守卫清单与实现契约

全部追加到 `meta/core/guard_registry.py` **文件末尾**，复用 `_to_int` / `_load_one` / `_is_true`；不改动文件中已有的 work_area / carrier 代码块。通用约定：
- `_load_one` 返回 `None`（表/列缺失、夹具库）→ `pass_()` fail-open；返回 `{}`（表在、行不存在）→ `fail()`。
- 布尔默认值必须按 YAML 补齐：新增内部 helper `_bool_default(data, key, default)`，避免「创建时只传反向值」被误判。
- 错误 `field_name` 指向可修正字段，`rule` 用 `MD_Gx` 常量字符串。

| 规则 | 守卫名 | YAML 落点 | actions | 判定 |
|---|---|---|---|---|
| MD-G1 | `work_definition_kind_item_consistency` | `work_definition.yaml` | create, update | `definition_kind=standard_operation` → `item_id` 必须空；`=routing` → 非空；其余 kind 不判 |
| MD-G2 | `work_order_operation_not_standard_operation` | `work_order_operation.yaml` | create, update | `work_definition_id` 非空时查 `work_definitions.definition_kind`，为 `standard_operation` 拒绝 |
| MD-G3 | `work_definition_operation_referenced_source_valid` | `work_definition_operation.yaml` | create, update | `is_referenced=true` → `source_standard_operation_id` 非空、行存在、`definition_kind=standard_operation` |
| MD-G4 | `work_definition_operation_count_point_exclusive` | `work_definition_operation.yaml` | create, update | `is_count_point`（缺省 true）与 `is_auto_transact`（缺省 false）不得同为 true |
| MD-G5 | `work_definition_item_requirement_operation_scope` | `work_definition_item_requirement.yaml` | create, update | `operation_seq` 非空 → 必须存在 `(definition_id, seq)` 同属一行工序 |
| MD-G6 | `work_definition_item_requirement_adhoc_requires_operation` | `work_definition_item_requirement.yaml` | create, update | `is_adhoc=true` → `operation_seq` 非空 |
| MD-G9 | `resource_capacity_availability_consistency` | `resource_capacity.yaml` | create, update | `efficiency_pct` ∈ [1,100]；`is_available_24h=true` → `hours_per_day` 必须空 |
| MD-G10 | `reason_code_scope_code_unique` | `reason_code.yaml` | create, update | `(scope, code)` 查重，排除 `ctx.row_id`；DB 唯一索引 `uidx_reason_codes_scope_code` 为最终防线 |
| MD-G11 | `resource_capacity_no_overlap` | `resource_capacity.yaml` | create, update | 同 `resource_id` + 同 `capacity_category` 的时段不得重叠 |
| MD-G13 | `resource_group_station_hierarchy` | `resource_group.yaml` | create, update | `station` 必须有父组且父 `group_kind ∈ {work_center, work_unit, site_group}`；父不得为 `station`；有子组的组不得改为 `station` |
| MD-G14 | `equipment_resource_compatibility` | `equipment.yaml` | create, update | `resource_id` 唯一（排除自身）+ `resource_kind` 与 `asset_class` 相容 |
| MD-G17 | → 转 T11 `LINT-3` | — | — | schema 静态扫描，不做业务守卫 |
| MD-G18 | N/A（D-4 复用布尔开关，无枚举列） | — | — | 在 T13 用「全库无 lot_control/serial_control 列」断言替代 |

**MD-G11 区间语义（定稿）**：`[valid_from, valid_to)`，空 `valid_from` = -∞，空 `valid_to` = +∞；日期统一 `str(x)[:10]` 后按字典序比较；重叠判定 `a_start < b_end and b_start < a_end`。

**MD-G14 映射（定稿）**：`PRODUCTION→machine`、`TOOL→tool`、`FACILITY→facility`、`VEHICLE→vehicle`；`IT` / `METER` 及未列出的 class 只做唯一性检查。

### T10.2 YAML 声明

每个文件在顶层 `relations:` 之后、`ui_view_config:` 之前插入：

```yaml
guards:
  - name: <守卫名>
    actions: [crud_create, crud_update]
```

### T10.3 验证

`test_mes_masterdata.py` 中每条守卫至少 1 组正例 + 1 组反例（含 `_load_one` 缺表 fail-open 用例）。

## [x] T11 Schema Lint（LINT-1–LINT-7）

**新建** `meta/tools/schema_lint.py`，入口 `python -m meta.tools.schema_lint [--json]`：

| 项 | 检查 | 豁免策略 |
|---|---|---|
| LINT-1 | `ui.editable: false` 时必须满足：`semantics.readonly_always: true` 或（`semantics.import_visible: false` + `ui.readonly: true`） | 存量违规进 baseline |
| LINT-2 | 有 `enum_values` 的字段必须有 `value_help.source.type=enum` + 已注册 `enum_type_id`，且 YAML 值集合 ⊆ 注册表值集合，本轮新枚举要求**完全相等** | 存量类型允许子集 |
| LINT-3 | 全库 schema 字段 `id` / `db_column` 不含 `work_center_id` | 无豁免，先清零 |
| LINT-4 | 无 `changeover_matrix` / `operation_dependency`（文件名与 `table_name` 双向） | 无豁免 |
| LINT-5 | `reason_code.yaml` 无 `org_scope` / `org_id`；`reason_codes` 不在租户表清单 | 无豁免 |
| LINT-6 | `type: boolean` 字段 `id` 以 `is_` 开头 | 存量布尔字段冻结进 baseline |
| LINT-7 | `relations` 中 `target: reason_code` 不得 `type: reference` | 无豁免 |

- **baseline**：新建 `meta/tools/schema_lint_baseline.json`，按 `{ "lint1": [...], "lint6": [...] }` 记录存量豁免键（`object.field`），实现时一次性审计生成，之后只减不增。
- **接入**：`meta/tools/sync_schema.py` 的 `--check` 分支在漂移校验后调用 `schema_lint.run_all()`；有违规 → exit 1；提供 `--no-lint` 逃生口（仅调试用）。
- **清零前置**：`employee_shift_assignments.work_center_id` 2 处改名 `resource_group_id`（YAML 字段/索引/UI + 重新 generate），属本轮 schema 变更，需重跑 T9 漂移校验。

## [x] T12 `reason_code` 种子迁移

**新建** `meta/migrations/v365__reason_code_seed.py`（entrypoint 同 v364：`migrate/verify/rollback/--db-path`）：

| scope | code | name | category |
|---|---|---|---|
| production | `SCRAP_MATERIAL` | 物料报废 | scrap |
| production | `SCRAP_PROCESS` | 工艺报废 | scrap |
| production | `DEVIATION_PROCESS` | 工艺偏差 | deviation |
| production | `DOWNTIME_EQUIP` | 设备停机 | downtime |
| production | `DOWNTIME_MATERIAL` | 缺料停机 | downtime |
| quality | `REJECT_INCOMING` | 来料拒收 | reject |
| quality | `REJECT_FINAL` | 终检拒收 | reject |
| quality | `DEVIATION_DIMENSION` | 尺寸偏差 | deviation |
| wms | `SCRAP_DAMAGED` | 破损报废 | scrap |
| wms | `EXCEPTION_COUNT_DIFF` | 盘点差异 | exception |
| transport | `DISCREPANCY_QTY` | 数量差异 | exception |
| transport | `DISCREPANCY_DAMAGE` | 货损 | exception |
| common | `OTHER` | 其他 | exception |

- 幂等：`(scope, code)` 存在即 `[SKIP]`；`sort_order` 按 scope 内 10/20/30…递增。
- 不 `--apply` 共享 dev 库；仅本地/独立 worktree 库 apply 后回读计数 13 行。
- `rollback` 只删本脚本写入的 13 个 code。

## [x] T13 `meta/tests/test_mes_masterdata.py`

单文件覆盖 AC-1–AC-16 + 每条守卫；结构：

1. `test_schema_declarations`：新字段/类型/默认值/索引/唯一键/`guards` 声明（含 `reason_code` 无 `org_scope`）。
2. `test_guard_*`：11 条守卫各正反例，stub `data_source` 按 SQL 前缀返回预置行（照 `test_transport_carrier.py::_StubSource`）。
3. `test_lint_green`：`schema_lint.run_all()` 返回空违规集。
4. `test_ac_*`：AC-1–AC-16 映射；AC-9/AC-14 用 Grep 式扫描，AC-16 读租户表清单常量。

验证：`python d:\filework\test.py --file meta/tests/test_mes_masterdata.py`（失败后再 `--failed` 串行确认）。

## [x] T14 跨文档修订（XD-1 / XD-4 / XD-5）

1. 先枚举：`Grep "work_center_id"`（`meta/schemas` + `docs/`）、`Grep "lot_control|serial_control"`（`docs/`）。
2. XD-1：`production_task.work_center_id` → `resource_group_id`（字段/索引/UI/守卫）；与 T11 的清零合并为同一次 schema 变更。
3. XD-4：在库存/WMS/事务层文档补「`batch_tracked`/`serial_tracked` 事务校验随后续迭代接入」。
4. XD-5：在 project 模块规格与本 spec §0.1 写明「project 是计划层实例，不承载工艺网络」。
5. 判据：`meta/schemas` 与 `docs` 中 `work_center_id` 为 0（历史 changelog 除外）。

## [x] T15 UI 三态

- `reason_code.yaml` 独立菜单（无 `parent_object`，自动菜单）+ list/form/detail 三态已具备，本轮只补断言：`skip_auto_menu` 不出现、`detail_mode: drawer`、`scope`/`category` 筛选为 `select`。
- `operation_parameter` 属 P2，本轮不建菜单（不实现）。
- 断言写入 T13 `test_ui_three_layers`。

## 门禁与提交

| 里程碑 | 包含 | 通过条件 |
|---|---|---|
| M2 规则就绪 | T10–T13 | 守卫单测 + `test_mes_masterdata.py` 全绿 + lint 0 违规 |
| M3 可交付 | T14–T15 | 跨文档零残留 + UI 断言通过 + `test.py --all` 后 `--failed` 串行确认 |

**提交约束（重要）**
`meta/core/guard_registry.py` 当前含**他人未提交**的 work_area/carrier 守卫 408 行，且未跟踪的 `meta/schemas/carrier.yaml` 会阻断 pre-commit。因此：
1. T10–T13 改动先留在工作树，**不提交**；
2. 提交前置条件：① 上述他人改动已由其作者提交；② PM 明确授权；③ 只 stage 本任务文件（`--no-verify` 仅当钩子被他人文件阻断时使用）。
3. 若需提前交付 T10，改为独立 worktree（`agent_bootstrap.ps1`）实现并在该 worktree 提交。

## 待批准（4 项）

1. **重复校验取舍**：MD-G10/G14 的 DB 唯一索引已存在，仍加业务守卫（换取友好报错 + 一致 `field_name`），是否认可？
2. **LINT baseline**：LINT-1/LINT-6 采用「存量冻结白名单、只减不增」，是否认可（否则需一次性修全库历史字段）？
3. **`employee_shift_assignments.work_center_id` 改名 `resource_group_id`**：会触发 DDL 变更与 T9 重校，是否批准？
4. **T10 暂不提交**（guard_registry.py 被他人占用），待协调后再提交，是否认可？

---

## 执行记录（阶段二 · 2026-11-25）

> 上述 4 项待批准均已获用户批准，按批准方案执行。

| 项 | 结果 |
|---|---|
| T10 守卫 | `meta/core/guard_registry.py` 追加 11 条：G1/G2/G3/G4/G5/G6/G9/G10/G11/G13/G14；8 个 YAML 增加 `guards:` 声明（work_definition、work_definition_operation、work_definition_item_requirement、resource_capacity、resource_group、equipment、reason_code、work_order_operation）；G17 转 LINT-3，G18 因 D-4 以静态断言替代 |
| T11 Lint | 新建 `meta/tools/schema_lint.py`（LINT-1–7）+ `meta/tools/schema_lint_baseline.json`（存量 1002 条豁免，本轮新增字段由 `PROTECTED_KEYS` 拒绝进入 baseline）+ `sync_schema --check` 接入（`--no-lint` 逃生口）；LINT-3/4/5/7 零豁免 |
| T11 清零 | `employee_shift_assignment.work_center_id → resource_group_id`（YAML/服务/测试同步）；新增 `v366__employee_shift_resource_group.py`（RENAME COLUMN，可回滚）；`generated_schema.sql` 与 `.schema_version.json` 已重生成 |
| T11 校验 | `sync_schema --check --against snapshot`：0 漂移 + Lint 全绿；`test_employee_schema.py` / `test_employee_service.py` 全绿 |
| T12 种子 | 新建 `meta/migrations/v365__reason_code_seed.py`（13 行）；在 `test_temp/base_test.db` 副本上 `migrate` → `[v365 verify] PASS rows=13`；重复执行幂等 `[SKIP]` |
| T13 测试 | 新建 `meta/tests/test_mes_masterdata.py`：27 passed（声明层 + 静态扫描 AC-8/9/12/14/16 + 11 条守卫正反例 + Lint 全绿 + reason_code 三态） |
| T14 文档 | XD-1/XD-4 写入 `spec-wms-work-execution-impl-2026-11-23.md`；XD-4 库存口径写入 `spec-asset-p0-8b-inventory-issue-2026-11-23.md`；XD-5 边界写入 `spec-project-g15-eto-P2-tasks.md` |
| T15 UI | `reason_code.yaml` 三态（list/form/detail + drawer + scope/category select 筛选）由 T13 `test_reason_code_ui_three_layers` 断言 |
| 未实现（P2，2026-12-18 校准） | `operation_parameter` → superseded（由 `process_instruction` 接管，不建表）；`equipment` 校准/寿命 → PE-M2 已落地；`min/max_queue_minutes` 守卫 MD-G12 + 快照/报工校验 → PE-M3 已落地；`inspection_plan_line` 扩展 → PE-M4 已落地 |
| 提交状态 | 未提交：`meta/core/guard_registry.py` 含他人未提交的 work_area / carrier 守卫，需其作者先提交后再由 PM 授权提交本任务文件 |
| M3 全量门禁 | `test.py --all --chunks 8` 8 批均 `no tests ran`（exit 5）。定位为**环境级 xdist 故障**：`pytest <任意项目测试文件> -n 1/-n 2` 在 Python 3.14.3 + pytest 9.0.3 + xdist 3.8.0 下 worker 启动即崩（未触碰的 `test_action_api.py` 同样失败），与本任务改动无关；同命令 `-n 0` 单进程正常。另：运行期间有其他 Agent 并发把 service 测试迁入 `meta/tests/service/` |
| M3 替代验证 | `test.py --failed` → 2 passed（上轮 2 条失败已修复）；作用域回归 14 文件 → **249 passed**：test_mes_masterdata / employee schema+service / declarative_guard / resource_domain_schema / resource_domain_p2b / work_definition_sequence_schema / production_version_schema / transport_carrier / sync_schema_hash / sync_schema_drift_allowlist / yaml_single_source_of_truth / schema_single_source / platform_single_source |

---

## 阶段三：执行接缝收口（T16–T19）

> 依据：`spec-mes-masterdata-2026-11-24.md` v1.5 §26（D-6–D-9）、§15 MD-G22、§18 XD-6/XD-7、§22 LINT-8。
> 背景：单一事实审计确认 T10–T15 未新增第二真源，剩余缺口全部在**工单 ↔ 任务接缝**，属跨模块改动，需与事务层（`spec-wms-work-execution-impl-2026-11-23.md`）同批实施。
> 执行约束不变：测试唯一入口 `python d:\filework\test.py`；不 commit 主工作树；不手改生成物。

### 决策

| # | 决策 | 要点 |
|---|---|---|
| D-6 | 保留 `work_order_operation.status`，仅允许 `operation_status_projection.recompute()` 写入 | 派生源 = `tasks.line_refs`；与任务迁移同事务；无任务→`pending`；不新增状态值；若不实现则删列改视图，禁止「保留列 + 无人写」 |
| D-7 | 桥接任务时按 `seq` 链式物化 `deps` | 仅 `source_demand_type='project_task'`；重入幂等；并行留 P3 |
| D-8 | 守卫默认值从 `meta_object` 声明读取 | 删除 5 处字面量兜底；补「改 YAML 默认 → 守卫跟随」单测 |
| D-9 | LINT-8 + 种子 ⊆ 枚举 + 文档只留链接 | 死豁免可检；越界种子可拦；规范源唯一 |

### 任务

- [x] T16 工序状态投影唯一写入口：新建 `meta/services/operation_status_projection.py`（`recompute(conn, operation_ids)`），在任务迁移落账（`task_event_schema.record_transition`）与桥接建任务后同事务调用；实现 §26.1 聚合表
- [x] T17 顺序物化：`work_order_execution_service` 建任务时按 `seq` 升序写 `deps=[上一条任务 id]`，重入按 `line_refs` 反查补建并重建链；同步修改 `work_order_operation.yaml` 注释为「按 `seq` 串行；任务 `deps` 由桥接物化」
- [x] T18 守卫默认值单一来源：`guard_registry.py` 新增 `_declared_default(ctx, field_id)`，改造 `is_count_point`/`is_auto_transact`/`is_referenced`/`is_adhoc`/`is_available_24h` 五处
- [x] T19 质量门：`schema_lint.py` 新增 LINT-8 与 `--fail-on-stale`；`test_mes_masterdata` 增加 `(scope, category)` ⊆ 枚举断言；三份关联规格的「跨文档对齐」改为摘要 + 链接
- [x] T20 单据级推进（补 P1 缺口）：`workflow_engine.advance_doc(data_source, doc_ref)` 扫 `doc_ref=? AND workflow_run_id IS NULL`，复用抽出后的 `_promote_pending_tasks`；桥接建任务后与 `record_transition` 终态（done/skipped/cancelled/dead）后各调用一次，使无 run 的串行链能逐条 `pending→ready`

### 涉及文件

| 类型 | 路径 |
|---|---|
| 新建 | `meta/services/operation_status_projection.py` |
| 修改 | `meta/services/work_order_execution_service.py`、`meta/core/guard_registry.py`、`meta/core/workflow_engine.py`（T20 抽 `_promote_pending_tasks` + 新增 `advance_doc`）、`meta/core/task_event_schema.py`（D-6 投影 + D-7 终态触发）、`meta/tools/schema_lint.py`、`meta/schemas/work_order_operation.yaml`（仅注释）、`meta/tests/test_mes_masterdata.py` |
| 文档 | 本文件、`spec-mes-masterdata-2026-11-24.md`、`spec-wms-work-execution-impl-2026-11-23.md`（XD-6/XD-7）、`spec-project-g15-eto-P2-tasks.md`（XD-7） |

### 验收

- AC-17–AC-20（spec §26.5）
- `python d:\filework\test.py --file meta/tests/test_mes_masterdata.py,meta/tests/test_work_order_execution_bridge.py,meta/tests/test_single_point_trace.py` 全绿
- `python -m meta.tools.sync_schema --check --against snapshot` 0 漂移；`schema_lint` 含 LINT-8 在内 0 违规
- 全量门禁：待 `pytest-xdist` 在 Py3.14 下 worker 崩溃问题修复后跑 `test.py --all --chunks 8`；未修复前以作用域回归 + `--failed` 记录，不得宣称全绿

### 风险

| 风险 | 处置 |
|---|---|
| 投影被通用更新/导入绕过 | 保持 `readonly_always` + 测试断言；投影只由事务层调用 |
| 串行 `deps` 误伤真实并行工艺 | 注释与文档写明本轮串行；P3 `operation_dependency` 启用时改为图物化 |
| `recompute` 在任务事务外调用 | 强制同事务，事务层验收项 |
| 与事务层规格不同步 | 先落 XD-6/XD-7 再动代码 |

### 执行记录（阶段三 · 2026-11-25）

| 项 | 结果 |
|---|---|
| T16 投影 | 新建 `meta/services/operation_status_projection.py`：`aggregate()` 按 §26.1 聚合（无任务/执行中/全完成且含 done/全取消/混合），`recompute()` 唯一写入口，缺 `work_order_operations` 表时静默返回。两个同事务调用点：① `task_event_schema.record_transition` 落账后按 `line_refs` 重算（覆盖 claim/start/complete 等全部 A3 路径，失败仅告警不回滚）；② 桥接建任务后重算待办投影 |
| T17 物化 | `work_order_execution_service.create_operation_tasks` 改 `ORDER BY seq, id`；逐条写 `deps=[{"task_id": 上一条, "when": "done_or_skipped"}]`（首条为空，跳过不阻断后继），重入时对已有任务回写 `deps` 整链重建；`work_order_operation.yaml` 头注释改为「按 seq 串行；任务 deps 由桥接物化（D-7）」 |
| T18 守卫默认值 | `guard_registry._declared_default(ctx, field_id)` 读 `meta_object.get_field(...).default`；`_bool_default(ctx, key)` 改为「有效值 → 声明默认 → false」，5 处字面量删除；补 `test_g4_default_follows_declaration`（改声明 → 守卫跟随；声明缺失 → false） |
| T19 质量门 | `schema_lint.py` 新增 LINT-8 `stale_baseline()` + `--fail-on-stale`（默认仅 WARN 不影响 exit code）；`test_v365_seed_values_are_declared_enums` 断言 SEEDS 的 `(scope, category)` ⊆ v364 枚举值；`test_schema_lint_no_dead_baseline_entries` 断言当前 0 死豁免 |
| MD-G22 | `work_order.yaml` 末尾追加 `guards: work_order_project_task_same_project`（不动他人 work_area/carrier 段落）；`guard_registry` 实现：`source_demand_type='project_task'` 时 `project_id` 必填且等于来源 `project_tasks.project_id`，缺表/缺来源 fail-open |
| 测试夹具 | `test_single_point_trace.py` 工序骨架表补 `updated_at`（对齐真实 schema）；桥接夹具补 `updated_at`；投影种子 SQL 收进 `meta/tests/shared/projection_fixture.py`（避免 conftest raw-SQL 整文件 skip） |
| 验收 | `test.py --file` 三文件 → **61 passed**（T20 后 +1）；P2 收口后 mes + single_point 两文件 → **47 passed**；`--failed` → 7 passed；任务迁移/守卫回归 5 文件 → **127 passed**；T20 回归 5 文件（workflow_engine / workflow_inputs / mes_masterdata / bridge / single_point）→ **101 passed**；`sync_schema --check --against snapshot` → 0 漂移；`schema_lint` → LINT-1–LINT-7 全绿（LINT-8 0 死豁免） |
| 二次复查（2026-11-25） | ① 链式 `deps` 的 `when` 由 `done` 改 `done_or_skipped`（与「完成类=done/skipped」一致，避免前序跳过导致后继永久阻塞），补 `test_deps_门控语义`；② 补 WMS 规格缺失的 **XD-2 11 态→四类映射表**（§26.1 引用但事务层原本没有）；③ 修复桥接测试 flaky（同秒 `created_at` + 随机 uuid 排序，改为按 `line_refs` 定位） |
| 二次复查待办收口（2026-11-25） | P1 由 T20 收口。P2-1：`operation_status_projection._table_exists` 不再查 `sqlite_master`，改为 `SELECT 1 FROM <t> WHERE 1 = 0` 空查询探表（SQLite/PG 通用，缺表/无权限一律视为不存在 → 不投影）。P2-2：新增 `test_schema_lint_cli_exit_code_on_stale`（monkeypatch 死豁免：默认仅告警 exit 0，`--fail-on-stale` exit 1 且输出 FAIL）。剩余仅环境项：`--all` 受 Py3.14 + xdist 阻塞、`architecture.db` 62 处他人未提交 YAML 漂移 |
| T20 单据级推进 | `workflow_engine` 把 `advance_run` 的选任务/提升循环抽为 `_promote_pending_tasks(...)`（`advance_run` 变为薄壳，行为不变），新增 `advance_doc(data_source, doc_ref)`：按 `doc_ref = ? AND workflow_run_id IS NULL` 取任务，复用同一提升逻辑且不做 `inputs_template` 解析。两个触发点：① `work_order_execution_service.create_operation_tasks` 建链后立即推进首条；② `task_event_schema.record_transition` 在 `to_status ∈ {done, skipped, cancelled, dead}` 且 `doc_ref` 以 `work_order:` 开头时推进后继（异常仅告警，不回滚本次迁移；`ready` 不在触发集，不会递归）。
| 行为变更 | `test_single_point_trace.test_任务迁移不写工序状态` 按 v1.5 D-6 改为 `test_任务迁移重算工序状态投影`（任务 done → 工序 completed），旧「双通道不写」口径作废 |
| 未做 | 全量 `--all --chunks 8` 仍受 Py3.14 + xdist worker 崩溃阻塞（环境级）；`sync_schema --check`（对 `architecture.db`）有 62 处他人未提交 YAML 造成的存量漂移，本任务只对 snapshot 负责 |
| 提交状态 | 未提交；`guard_registry.py` 仍含他人未提交的 work_area/carrier 守卫，需其作者先提交后再由 PM 授权 |
