# 生产执行（MES）主数据待办实施规格（PE-M1～PE-M8）

> 状态：草案（待确认后实施）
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
  - `meta/services/production_definition_snapshot.py`（工单工序快照）
  - `meta/services/inspection_plan_resolver.py`（工序检验计划读取）
  - `meta/services/resource_matching_service.py` 扩展派工校验
- **新增错误/规则码**：
  - `PRODUCTION_SCRAP_REASON_INVALID`
  - `PRODUCTION_SNAPSHOT_MISMATCH`
  - `PRODUCTION_QUEUE_TIME_BELOW_MIN`
  - `PRODUCTION_QUEUE_TIME_EXCEEDED`
  - 分配校验 code：`SKILL_BELOW_MIN_LEVEL`、`EQUIPMENT_CALIBRATION_OVERDUE`、`EQUIPMENT_LIFE_EXCEEDED`、`ASSIGNMENT_OUTSIDE_AVAILABILITY`、`EQUIPMENT_DOWNTIME_CONFLICT`
- **迁移**：预计 `v620`～`v622`（按实施时最新序号顺延），仅加列/索引，不新增租户表。
- **验收**：目标测试通过；`sync_schema --check`/schema 单一真源通过；存量测试无回归；旧 spec 校准表同步；不修改 `layering_baseline.json`。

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

### 1.2 边界与易混点（必须写入实现注释/测试）

1. `line_type` 是通用类型字典，**不是**生产产线；产线继续用 `resource_group.work_center_kind='production_line'`。
2. `work_area` 是 WMS 仓内作业区（挂单一 warehouse），**不是** MES 车间/工作中心。
3. `calibration_session` / `calibration_placement` 是 HCM 绩效校准，**不得**与 `equipment.calibration_*` 混用。
4. 工装 = `equipment` + `operation_resource_requirement(role='tool')`，不建独立 `tool` 表。
5. 旧 `spec-mes-masterdata` §8 的 `operation_parameter` 与 `process_instruction` 存在双真源风险：本规格以 `process_instruction` 为唯一参数定义，详见 PE-M5。

### 1.3 不在本规格范围

- 生产执行规则模型的生产事实缺口：报工冲销（G5）、批次谱系（G6）、实际工时（G7）、报工资源资质硬阻断（G8 中人员资质，另见 PE-M6 仅做技能等级/设备合规）。
- 换线矩阵 `changeover_matrix`、流程网络 `operation_dependency`（P3 触发项）。
- OEE/分析类、eBR、检验单自动生成（质量检验单域）。
- 新建产线/工作中心/工装/参数主对象表。

---

## 2. 通用实施规范

### 2.1 元数据 / Schema 约束

- 所有新增字段必须落入对应 `meta/schemas/*.yaml`，并同步：
  - `meta/schemas/generated_schema.sql`
  - 受影响 `ui_view_config`（表单 + 详情均可见/可读，字段分组延续已有风格）
  - `deletion_policy`（若新增关联，按现有对象模式补 restrict；弱引用 code 快照不建真 FK）
- 投影/派生字段（`calibration_status`、`life_used`）必须标 `readonly_always: true`，表单与导入不可写；其值只由服务层填写。
- 弱引用（`reason_codes.code`、`work_definition_id` 等历史弱关联）不新增强制外键；校验放服务层/守卫。
- 新增字段的 `description` 必须写明单位/枚举/来源；枚举使用 `enum_values`，不在代码中散落魔法字符串。

### 2.2 守卫约定

- 守卫注册在 `meta/core/guard_registry.py`，并在 schema YAML 的 `guards` 中声明。
- 守卫查询缺表时 **fail-open**（兼容最小测试夹具/旧库）；存在表时严格校验。
- 对租户表/可能被租户隔离的表，SQL 必须经现有 `_scoped_one` / `_scoped_query` 或同类租户封装，禁止裸 SQL 造成 `tenant_paths` 基线漂移。
- 守卫只做跨字段/跨表结构一致性校验；跨对象业务累计（如 `life_used` 累加）走服务层。

### 2.3 迁移约定

- 迁移放 `meta/migrations/`，命名 `v620__*.py` 起；只做幂等 `ALTER TABLE ADD COLUMN` / `CREATE INDEX IF NOT EXISTS`；不得重建已有表加 FK。
- `migrate(db_path)` / `verify(db_path)` 均需返回 bool；回滚函数只删本迁移新增索引，不删已存在业务列（沿用项目迁移习惯）。
- 进度以实施时最新版本号为准顺延；不得修改既有 `v365` 种子脚本。

### 2.4 错误码与测试

- 报工阻断类错误：在 `meta/core/asset_rule_codes.py` 注册常量并加入 `RULES`（block + message），报工路径使用 `_rule_details` 写轨迹；如有 message catalog 检查，同步补登记。
- 资源分配类错误：`ResourceMatchingError(..., code)`；新 code 在测试中精确断言。
- 测试唯一入口（禁直接 pytest，L1）：
  ```powershell
  python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/test_mes_masterdata_followup.py
  python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/work/test_mes_execution_followup.py
  python D:/filework/test.py --root D:/filework/after-sales-worktree --file meta/tests/service/resource/test_resource_matching_service.py
  ```
- 测试夹具更新原则：现有测试若使用不存在/停用的原因码，改为 `reason_codes` 种子值；不得靠关闭服务校验绕过。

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
   - 同步字段 `description`（删除“scope=wms/common”旧描述）。
2. **唯一校验函数** `meta/core/reason_code_ref.py`：
   ```python
   PRODUCTION_SCRAP_SCOPES = ('production', 'wms', 'common')

   def check_reason_code(ds, code, scopes=PRODUCTION_SCRAP_SCOPES) -> dict:
       """返回 {'valid': bool, 'status': 'ok'|'unknown'|'inactive'|'scope'|'table_missing'}"""
   ```
   - `code` 去空白；`reason_codes` 表不存在 → `{'valid': True, 'status': 'table_missing'}`（fail-open，不破坏最小夹具）。
   - 支持 `DataSource` 和 sqlite3 connection；实现复用现有租户安全查询方式，不写第二套查询。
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
- 迁移 `v620__equipment_calibration_life.py`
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
- `calibration_status` / `life_used` 在表单、详情只读；`ui_view_config` 列表可筛选 `calibration_status`（或按现有列表筛选模式）。
- 关系：`equipment.life_uom_id` 声明关联元数据/值帮助指向 `uom`（禁止裸字符串）；迁移只加列，不重建表加物理 FK，守卫/服务兜底。

**守卫**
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
   - 表单/导入不得直接赋值 `life_used`：由 `readonly_always` 承担，守卫拒绝“无服务标记直接新增 `life_used`”的场景（若平台 intercept 层可读 `context.action`，在服务写入通道放行；否则记录到 PE-M2 测试清单，至少保证 metadata readonly 生效）。

**服务** `meta/services/equipment_masterdata_service.py`
1. `compute_calibration_status(due_at, as_of=None, due_soon_days=30) -> str`
   - `due_at` 空 → `not_required`。
   - 以自然日比较（取 `due_at[:10]`）：`due < as_of` → `overdue`；`0 <= (due - as_of).days <= due_soon_days` → `due_soon`；否则 `valid`。
   - `due_soon_days` 默认 30，允许参数覆盖，不写死散落。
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

**迁移** `v620__equipment_calibration_life.py`
- 对既有 `equipment` 表幂等 ADD COLUMN：`calibration_due_at`（TEXT）、`calibration_status`（TEXT）、`life_limit`（INTEGER）、`life_uom_id`（INTEGER）、`life_warn_pct`（REAL 默认 80）、`life_used`（INTEGER 默认 0）；补索引 `idx_equipment_calibration_due (calibration_due_at)`。
- `verify` 检查列与索引存在；重复执行不报错。

**测试**
- schema：字段类型/nullable/enum/readonly、`equipment.life_uom_id` 关联元数据、`ui_view_config` 表单/详情包含新字段。
- 守卫：非 TOOL/METER 填校准字段被拒；due_at/status 组合；life_limit 非正、缺 uom、错误 uom 组、warn_pct 越界；合法 TOOL/METER 通过。
- 服务：`compute_calibration_status` 边界（到期当天=valid? 规则：`overdue` 仅 `due < as_of`，到期当天不算 overdue；`due_soon` 含 0..30 天）；刷新写回；寿命累计、预警/超限标志；无设备资源不阻断。
- 迁移幂等/verify；旧库缺表 fail-open。

---

### PE-M3 工单工序定义快照与排队时间校验（P1）

**目标**：把 `work_definition.revision` 与 `min/max_queue_minutes` 固化到工单工序，补 MD-G12 与报工排队校验，保证工程变更不漂移在制工单。

**范围**
- `meta/schemas/work_definition_operation.yaml`（补守卫声明）
- `meta/schemas/work_order_operation.yaml`（新增 3 字段 + UI + 索引?)
- 新 `meta/services/production_definition_snapshot.py`
- `meta/core/guard_registry.py`（`work_definition_operation_queue_window`）
- `meta/services/production_reporting_service.py`（排队校验）
- 迁移 `v621__work_order_operation_snapshot.py`
- 测试

**字段与守卫**
1. `work_definition_operation_queue_window`（MD-G12）
   - `queue_minutes`、`min_queue_minutes`、`max_queue_minutes` 非空时均须 `>= 0`。
   - `min_queue_minutes` 与 `max_queue_minutes` 均非空：`min <= max`。
   - `queue_minutes` 非空且某边界非空：`min <= queue_minutes <= max`。
   - 仅填一侧边界时只校验对应一侧；全空直接通过。
2. `work_order_operation` 新增（全部 nullable）：
   - `work_definition_revision` integer：来源 `work_definition.revision` 快照；只读展示，不随定义后续修订变化。
   - `min_queue_minutes` integer：来源工序最小排队分钟快照。
   - `max_queue_minutes` integer：来源工序最大排队分钟快照。
   - 在表单/详情作为“定义溯源/快照”只读分组（或现有详情分组），不可由普通表单编辑；存量记录为空表示手工步骤/历史数据。
   - 不新增物理外键；`work_definition_id` / `work_definition_operation_id` 仍是弱引用溯源。

**快照服务** `meta/services/production_definition_snapshot.py`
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
- 接入：在 `work_order_operation` 创建/更新写入口（BO 写前拦截器或服务入口，参照 `resource_capability_guard.ResourceCapabilityGuardInterceptor` 模式）调用 `capture_operation_snapshot`，仅填充空值/校验一致性；**写入后不再随定义变更自动重算**；手工步骤不填。若平台无统一 BO 写入口可用，必须在 `meta/services/work_order_operation_snapshot_service.py` 暴露 create helper 并由创建路径调用，禁止散落重复逻辑。

**报工排队校验**（`production_reporting_service`）
- 触发时机：生产任务首次报工（任务尚未 `done`/首次进入 `in_progress`）且当前工单工序 `min/max_queue_minutes` 非空、任务非返工（`source_task_id` 为空）。
- 数据来源：
  - 当前工序 = `production_task.operation_id` 对应 `work_order_operation`；
  - 前序工序：复用既有 `_assert_sequence` 的工序顺序解析（`work_definition_sequence` / `seq` 兼容口径）；取前序工序下所有生产任务 `finished_at` 的最大值；
  - 当前开始时间：`tasks.started_at` 若已存在，否则 `MetaRepository.now()`；
  - 任一时刻缺失 / 前序未完成 / 前序任务不存在 → **fail-open 跳过**。
- 计算 `wait_minutes = (start_dt - prev_finish_dt).total_seconds() / 60`：
  - `min_queue_minutes` 非空且 `wait_minutes < min` → 抛 `InventoryError` code `PRODUCTION_QUEUE_TIME_BELOW_MIN`。
  - `max_queue_minutes` 非空且 `wait_minutes > max` → 抛 `InventoryError` code `PRODUCTION_QUEUE_TIME_EXCEEDED`。
  - 两错误加入 `asset_rule_codes.RULES`（block + trace），details 含 `{task_id, operation_id, wait_minutes, min_queue_minutes, max_queue_minutes}`。
- 校验发生在写账/推进状态之前，失败回滚且轨迹可查（沿用现有报工事务模式）。

**迁移** `v621__work_order_operation_snapshot.py`
- 幂等为 `work_order_operations` 加 3 列；`verify` 检查列存在；不回溯存量。

**测试**
- 守卫各边界：负值、min>max、queue 越界、只填单侧、全空。
- 快照：显式定义 op → 自动回填 revision/queue/父定义；手工步骤保持空；不匹配拒绝；定义 revision 变更后工单旧快照不变。
- 报工：min 未满足 / max 超时各阻断；边界相等通过；返工跳过；无前序/无时间戳跳过；未配置队列约束不回归旧测试。

---

### PE-M4 检验计划行绑定工序（P1）

**目标**：让检验计划能表达“该检验特性属于哪条工艺/哪个工序”，提供按工序读取的单一解析服务。

**范围**
- `meta/schemas/inspection_plan_line.yaml`
- `meta/core/guard_registry.py`（`inspection_plan_line_operation_same_definition`）
- 新 `meta/services/inspection_plan_resolver.py`
- 迁移 `v622__inspection_plan_line_operation_binding.py`
- 测试

**字段**
| 字段 | 类型 | 可为空 | 说明 |
|---|---|---|---|
| `work_definition_id` | integer | 是 | 适用工艺（`work_definition` 弱引用/值帮助） |
| `operation_id` | integer | 是 | 适用工序（`work_definition_operation` 值帮助；对应列名沿用本表 `operation_id`） |

- 两字段均空 = 通用计划行；仅 `work_definition_id` 非空 = 整条工艺级；`operation_id` 非空 = 工序级（更细）。
- `operation_id` 值帮助展示 `seq + operation_name`；与 `work_definition_id` 联动时前端按所选定义过滤（若元数据联动不可配置，至少服务/守卫兜底）。
- UI 表单/详情增加“适用范围”分组；新增索引 `idx_inspection_plan_line_definition_op (work_definition_id, operation_id)`。

**守卫** `inspection_plan_line_operation_same_definition`（MD-G16）
- `operation_id` 非空：
  - `work_definition_id` 必须非空（否则 block，提示同时指定工艺）；
  - 查 `work_definition_operations`，该工序必须存在且其 `work_definition_id` 等于本行 `work_definition_id`，否则 block。
- 相关表缺失时 fail-open；仅 `work_definition_id` 非空、`operation_id` 空 → 通过。

**读取服务** `meta/services/inspection_plan_resolver.py`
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

**迁移** `v622__inspection_plan_line_operation_binding.py`
- 幂等加 `work_definition_id`、`operation_id` 两列 + 索引；不回溯存量。

**测试**
- schema 字段/索引/UI。
- 守卫：工序不存在、跨工艺、operation 无 definition 被拒；同工艺通过；仅 definition 通过；全空通过。
- resolver：approved 过滤、工序级/定义级拆分、排序稳定、无数据返回空数组、缺表 fail-open。

---

### PE-M5 工艺参数口径校准：`process_instruction` 为唯一真源（P1）

**目标**：取消重复建 `operation_parameter` 的计划，校准旧 spec，并补 `process_instruction` 结构化参数守卫，防止“参数写进自由文本/半结构化”。

**范围（文档 + 守卫 + 测试，不建表）**
- `meta/schemas/process_instruction.yaml`（若缺 guard 声明则补）
- `meta/core/guard_registry.py`（`process_instruction_parameter_consistency`）
- 旧 spec 校准（`spec-mes-masterdata-2026-11-24.md` §8 / 分期 / 任务表；`docs/specs/INDEX.md`）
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

**守卫** `process_instruction_parameter_consistency`（schema 已有约束但未注册守卫）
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
- 缺 parameter_code/name、numeric 非法数字、min>max、set 无 target_value、text 带参数属性被拒。
- 旧 spec 校准断言（文档文本或任务状态检查可由现有文档测试承担；若无则只做人工验收）。

---

### PE-M6 派工校验接缝：技能等级 + 设备校准/寿命（P1）

**目标**：把已有技能与设备主数据接进 `validate_assignment`，让派工可阻断不合格资源（默认对旧调用兼容，但提供阻断策略且接入生产写入入口）。

**范围**
- `meta/services/resource_matching_service.py`（`validate_assignment`）
- `meta/services/equipment_masterdata_service.py` 读取
- 可能的 `resource_assignments` BO 写前拦截器/服务入口（按现有框架）
- 测试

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
- `meta/services/resource_matching_service.py`
- 复用 `equipment_downtime` / `resource_availability` 读取
- 测试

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
1. `sync_schema --check` / schema 单一真源测试 0 漂移；枚举种子测试通过。
2. `tenant_paths_all`：本次新增查询若涉及租户表必须走租户封装；**不改 `tenant_raw_sql_baseline.json` 指纹**（如确需新增租户表——本规格不允许——才走流程）。
3. 分层门禁：不新增 `meta/core` 对 `meta/services` 的反向依赖；`equipment_masterdata_service` 等放在 services，纯函数可放 core 但不得反向 import services（遵循现有 layering 测试；不修改 `layering_baseline.json`）。
4. 文档：更新 `spec-mes-masterdata-2026-11-24.md` 的校准/分期状态；`docs/specs/INDEX.md` 同步；新 spec 自身加入索引。
5. 运行并记录：
   - `test.py --file meta/tests/test_mes_masterdata_followup.py`
   - `test.py --file meta/tests/service/work/test_mes_execution_followup.py`
   - 既有 `test_mes_masterdata.py`、`test_resource_matching_service.py`、`test_skill_holding_adapter.py`、`test_production_version_schema.py`、`test_work_order_operation_trace.py`、报工 D 系列测试
   - 迁移幂等矩阵/相关 schema 测试
6. 如新增 `asset_rule_codes` 错误码影响消息目录测试，同步补登记。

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
4. **日期语义**：`overdue` 以自然日 `due_date < as_of` 判断，到期当天为 `valid`；`due_soon` 含当天至 +30 天。测试固定日期，避免依赖系统时钟。
5. **生命周期投影**：`equipment.calibration_status` 存量投影可能过期；所有派工判断必须调用实时 `compute/resolve_calibration_status`，不得只读存储字段。`refresh_calibration_status` 仅用于列表/报表投影。
6. **未自动建检验单**：PE-M4 只解决主数据挂接与解析，不改变质量检验单生成流程；后续若需“报工自动按工序建检验单”，另立质量域 spec。
7. **批次谱系/报工冲销/实际工时**：属于生产执行规则模型 P2，不在本规格，避免与主数据变更混提。

## 6. 待确认决策（实施前确认）

| # | 决策 | 建议 | 影响 |
|---|---|---|---|
| D1 | 生产报废原因允许 scope 是否含 `wms`/`common` | 允许 `production/wms/common`，`production` 新增 seed 已具备 | 影响 PE-M1 value_filter 与服务校验 |
| D2 | `calibration_due_at` 空时 `calibration_status` 存 `not_required` 还是 null | 服务计算返回 `not_required`；存量字段可空 | 影响 UI 筛选与测试期望 |
| D3 | 工单工序快照写入口 | 优先 BO 写前拦截器；否则统一 service helper | 影响 PE-M3 接入方式 |
| D4 | 排队时间违规是否硬阻断 | min 与 max 均 block（仅配置时生效） | 影响报工错误码与业务接受度 |
| D5 | `equipment.life_limit` 是否要求 `asset_class in TOOL/METER` | 不强制 asset_class；仅要求 uom 组与正数 | 兼容计量/工装共用设备 |
| D6 | 派工入口技能策略默认 | `validate_assignment` 默认 `warn` 兼容；生产写入口显式 `block` | 影响旧调用兼容性 |
| D7 | PE-M7 无日历资源的语义 | 无日历=不限制，有日历才硬校验 | 避免存量资源被全部拦截 |

## 7. 全局验收矩阵（DoD）

| 编号 | 验收标准 | 证据 |
|---|---|---|
| AC-1 | 5 个新守卫全部注册、schema 声明，合法/非法用例通过 | `test_mes_masterdata_followup.py` |
| AC-2 | 3 个迁移可重复执行，verify 为 True，旧库缺表 fail-open | 迁移测试 |
| AC-3 | 报工无效/停用/越权 scope 报废原因被阻断并可追踪；合法 scope 通过 | PE-M1 测试 |
| AC-4 | 设备非 TOOL/METER 填校准字段被拒；寿命字段/单位/阈值校验生效；`life_used` 仅服务层写 | PE-M2 测试 |
| AC-5 | 工序队列字段约束生效；工单工序快照/不漂移；PQT 阻断与跳过错例覆盖 | PE-M3 测试 |
| AC-6 | 检验计划行按工序/工艺绑定，resolver 只返回 approved 且拆分正确 | PE-M4 测试 |
| AC-7 | 旧 spec 中 `operation_parameter` 已标记被 `process_instruction` 接管；无新增 `operation_parameters` 表 | 文档 diff + schema lint |
| AC-8 | `validate_assignment` 支持技能 warning/block 与设备合规阻断；默认兼容旧测试 | PE-M6 测试 + 既有测试 |
| AC-9 | 班次/可用性/停机约束与 fail-open 语义通过测试 | PE-M7 测试 |
| AC-10 | `sync_schema --check` 0 漂移；无新增租户表；不修改 layering / tenant baseline | 治理命令输出 |
| AC-11 | `docs/specs/INDEX.md` 同步，新的 spec 可检索 | `gen_specs_index.py` + git diff |
| AC-12 | 禁直接 pytest/L1、提交后 `git log --oneline -1` 验证 | 执行记录 |
