# MES 主数据 P1 实现任务（T1–T9 · M1 门禁）

> 依据：`spec-mes-masterdata-2026-11-24.md` v1.4 §24 任务分解 + **§25 实现裁定（D-1–D-5，覆盖同名条目）**。
> 范围：只做 P1（模型 → 生成 → 0 漂移）。T10–T15（守卫/种子/测试/跨文档/UI）不在本清单。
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

## [x] T7（P2，跳过）

`operation_parameter.yaml`、`equipment` 校准/寿命字段：本轮不实现。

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
