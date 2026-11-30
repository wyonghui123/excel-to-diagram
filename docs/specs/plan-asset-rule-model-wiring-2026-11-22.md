# 资产域规则模型接线 — 实现方案（SSOT 修订版）

- 依据：`spec-asset-rule-model-wiring-2026-11-22.md`（G1–G6 与验收 1–8）
- 状态：G1–G6 已落地并验证；批次 1（故障码门禁）已完成；3 个未决项已决议（见 §8）；本文档覆盖剩余 10 项待办的落地方式
- 实施约束：`python d:\filework\test.py --file <路径>` 为唯一测试入口；未授权不 commit/push

## 0. 单一事实（SSOT）审视结论

| 事实域 | 唯一真源 | 当前问题 | 本次约束 |
|---|---|---|---|
| 参数码 | 新增 `meta/core/asset_rule_params.py` | 迁移 `v388` 字面量 + 服务层常量各写一份（`work_order_service` 3 处、`case_service` 1 处） | 迁移与服务**只从此模块取** code/default；禁止再写字面量 |
| 违规码 | 新增 `meta/core/asset_rule_codes.py` | `WorkOrderError(rule='WO_...')` 字符串散落在服务与测试 | 服务、trace、API 错误统一取注册表常量；测试可断言常量值 |
| 规则 key | 既有 `meta/core/rule_keys.py` | 本切片尚未接入 | trace 的 `rule_key` 一律由 `rule_keys.*` 生成，**不新增 `rule_scenarios` 来源**，避免目录里出现无适配器的幽灵来源 |
| 表结构 | `meta/schemas/*.yaml` → `generated_schema.sql` | 手工 DDL 与快照可能漂移 | 先改 yaml → `sync_schema --generate` → 迁移只做数据/参数/回填，不手写 DDL |
| 测试表结构 | `meta/tests/shared/schema_subset.py`（从快照派生） | `test_work_order_service.py` 仍手搓 DDL | 新表测试一律走 `create_tables(ds, TABLES)`；旧文件维持现状，不再扩写手搓 DDL |
| 释放事实 | `work_orders.released_at` | 无 | 不新增 `released` 布尔/状态冗余；许可、备件门禁都以该字段为前置 |
| 预留事实 | `inventory_reservations` | 无 | 工单侧**不落** `reserved_flag`，按需 join 计算 |
| 预算事实 | `work_orders.budget_amount`（可空）→ 回退 `projects.budget_amount`（**项目总额上限**） | 无 | 不落 `over_budget` 冗余列；**不做 WBS/任务均摊**；项目预算只校验"项目内工单承诺合计 ≤ 总额 × (1+容差)"，超支每次按当前成本实时计算 |
| 参数覆盖维度 | `control_parameter_value` 的 4 维（`org_id` / `document_type_id` / `line_type_id` / `item_group_id`）+ `specificity_rank` | 无 | 关键件 block 只用 item_group/org 维覆盖行表达；**不新建维度表、不在服务里维护关键件清单**；守卫解析参数必须传 dims |
| 许可类型 | 平台字典 `enum_types(code='PERMIT_TYPE')` + `enum_values` | 无 | **不建 `permit_types` 表**；`work_order_permits.permit_type` 存码值字符串、无 FK；新增类型只加字典行 |
| 备件覆盖口径 | `inventory_reservations`（`demand_object_type='work_order_component'`、`demand_object_id=component.id`） | 无 | 覆盖量 = Σ(`qty_reserved - qty_fulfilled`)，状态仅 `open/partially_fulfilled`；工单侧**不落**覆盖冗余列 |
| 迁移编号 | `meta/migrations/vNNN__*.py` | 现网已提交最高 v387，`v388` 为本切片未提交文件 | 下一号 **v389**，批次 2–7 依次 **v389–v394**；实际写迁移时以当时最高已提交号 +1 为准 |
| 死参数 | 同上 | `allow_without_permit`、`forecast.window_days`、`forecast.batch_size`、`alert.silence_minutes` 无消费方 | 前 1 个改名为 `allow_permit_bypass` 并在批次 4 接线；后 3 个从 v388 **删除**，随对应切片重新引入 |

## 1. 契约摘要

| 对象 | 变更 | 关键字段 | 消费者 |
|---|---|---|---|
| `failure_codes` | **不建表**（复用平台字典） | `enum_types(code='FAILURE_CODE')` + `enum_values(enum_type_id, parent_code)` 四级树 | 工单 resolve、案例关闭 |
| `work_orders` | 加列 | `failure_code`（码值字符串，无 FK）、`is_permit_required`、`release_override_reason`、`budget_amount`、`budget_currency`、`budget_override_task_id` | 各守卫 |
| `work_order_permits` | 新表 | `permit_type`（PERMIT_TYPE 字典码值，无 FK）、`status`、`valid_from/valid_to`、`issued_by/at`、`returned_by/at` | 释放门禁 |
| `work_order_components` | 加列 | `over_issue_task_id` | 超领审批 |
| `case_types` | 加列 | `close_code_required` | `close_case` |
| `rule_traces` | 新表 | `trace_id`、`rule_key`、`violation_code`、`decision`、`inputs_json` | 全守卫 |
| `asset_rule_params.py` | 新模块 | code → `{default, type, batch, consumer}` | 迁移 + 服务 |
| `asset_rule_codes.py` | 新模块 | code → `{rule_key_prefix, severity, message}` | 服务 + trace |

## 2. 参数注册表（唯一真源）

```python
# meta/core/asset_rule_params.py（已落地：元组驱动，迁移与服务同源导入）
PARAMETERS = (
    (code, name, domain, value_type, default_value, description),
    ...
)
# 9 个参数码（G1/G3/G4/G6 + 故障码 + 预算）
#   asset.release.min_operations / asset.release.allow_permit_bypass
#   asset.release.require_spare_reservation（off|warn|block）
#   asset.issue.over_issue_tolerance_pct / asset.issue.over_issue_approval_required
#   asset.work_order.failure_code_enforced
#   asset.case.close_evidence_min
#   asset.budget.control_mode（off|warn|block）/ asset.budget.overrun_tolerance_pct

def default_of(code): ...
```

`v388` 通过 `from meta.core.asset_rule_params import LEGACY_PARAM_CODES, PARAMETERS` 生成 9 条种子并删除 4 个遗留参数；后续批次新增参数时**只追加一行 + 一条新迁移种子**，不改 `v388`。

## 3. 违规码注册表

| code | 守卫 | 批次 | rule_key 前缀 |
|---|---|---|---|
| `WO_RELEASE_MIN_OPERATIONS` | `_assert_release_ready` | G1 | `control_parameter:asset.release.min_operations` |
| `WO_RELEASE_EQUIPMENT_RETIRED` | `_assert_release_ready` | G1 | `state_machine:equipment.lifecycle` |
| `WO_TECO_COUNT_POINT_PENDING` | `_assert_teco_ready` | G2 | `state_machine:work_order_operation` |
| `WO_FAILURE_CODE_REQUIRED` / `_INVALID` | `_assert_failure_code` | 1 | `control_parameter:asset.work_order.failure_code_enforced` |
| `CASE_CLOSE_CODE_REQUIRED` | `close_case` | 2 | `state_machine:case.close` |
| `WO_RELEASE_SPARE_NOT_RESERVED` | `_assert_spare_reserved` | 3 | `control_parameter:asset.release.require_spare_reservation` |
| `WO_RELEASE_PERMIT_REQUIRED` | `_assert_release_permits` | 4 | `control_parameter:asset.release.allow_permit_bypass` |
| `WO_OVER_ISSUE_APPROVAL_REQUIRED` | `record_component_issue` | 5 | `approval:WO_OVER_ISSUE` |
| `WO_OVER_BUDGET` / `_APPROVAL_REQUIRED` | `_assert_budget` | 6 | `control_parameter:asset.budget.control_mode` |
| `WO_ISSUE_NOT_RELEASED` / `WO_COMPONENT_NOT_FOUND` / `WO_ISSUE_QTY_INVALID` / `WO_OVER_ISSUE_REASON` | `record_component_issue` | G6 | `state_machine:work_order.release` |
| `CASE_CLOSE_OPEN_WORK_ORDER` / `CASE_EVIDENCE_REQUIRED` | `close_case` | G3 | `state_machine:case.close` |

## 4. 分批实施

### 批次 1 — 故障码门禁（复用平台字典，无 DDL 迁移）✅ 已完成

- 字典：**不新建 `failure_codes` 表**，复用平台 `enum_types(code='FAILURE_CODE')` + `enum_values(parent_code)` 层级字典；`work_orders.failure_code` 存叶子码值字符串，不加 FK。
- schema：`work_order.yaml` 加 `failure_code`（`max_length: 60`，可空，`semantics.data_category: code`）→ `sync_schema --generate` 已生成快照。
- 参数：`asset.work_order.failure_code_enforced=false`，已随 `v388` 统一 9 参数种子落库。
- 服务：`_assert_failure_code(work_order)` 在 `resolve_event` 入口调用（`_assert_teco_ready` 之后）；参数开启时要求已填、存在、启用且无子节点；字典未配置/查询异常均 fail-open。
- 测试：未填阻断、非叶子阻断、叶子放行（`test_work_order_service.py`）；`case_service` 的参数码常量已改为从 `asset_rule_params.py` 取。
- 验收：`test_work_order_service.py`（30 passed）、`test_service_style_guard.py`（2 passed）、`test_case_service_grc.py`（19 passed）。

### 批次 2 — 关闭代码门禁（v389）

- schema：`meta/schemas/case_type.yaml`（表 `case_types`）加 `is_close_code_required`（boolean，默认 0；遵循 LINT-6 `is_` 前缀）。
- 服务：`CaseTypeConfig.close_code_required` 映射自 `is_close_code_required`；`close_case` 在证据校验后加门禁：仅当开启 **且存在关联工单**时，要求 `work_orders.failure_code` 非空且为 `FAILURE_CODE` 字典叶子；无关联工单不拦（避免案例独立关闭被误伤）。
- 测试：`test_case_service_grc.py` 加 3 条（开启且缺失→阻断、开启且有码→放行、无关联工单→放行）。
- 验收：`test_case_service_grc.py`。

### 批次 3 — 备件预留校验（v390）

- 参数：`asset.release.require_spare_reservation`（off/warn/block，默认 **off**；生产建议基线 `warn`，关键件用 item_group/org 维覆盖为 `block`）。
- 位置：`start_work_order` 内 `_assert_release_ready` 之后、`_apply_transition('accept')` 之前（本系统 release = New → In Progress，并在该转换写 `released_at`）。
- 数据源（唯一）：`inventory_reservations`。事实口径：`sync_work_order_components` 写的是 `demand_object_type='work_order_component'`、`demand_object_id=component.id`、`peg_type='soft'`，因此守卫按 **组件 ID + 有效状态** 聚合，不按 `demand_object_type='work_order'`：
  - 覆盖量 = `Σ(qty_reserved - qty_fulfilled)`，状态限 `open/partially_fulfilled`，按 `demand_object_id` 分组；
  - 仅校验 `optional_flag=0` 且 `qty_required > 0` 的组件；缺口 = `qty_required - 覆盖量 > 0`。
- 参数维度：按组件解析 `dims={'org_id': 组织, 'item_group_id': items.item_group_id}`；`org_id` 优先取该工单预留行，无预留行时由 `InventoryReservationService` 的组织解析提供（批次 3 把私有方法提为公开 `resolve_work_order_org`，不另写一套解析）。关键件 block 由维度覆盖行表达，不改服务逻辑。
- 三档行为：
  - `off`：跳过，返回值不新增键；
  - `warn`：写事件 `wo.material_shortage`（details 带缺口清单），`start_work_order` 返回 `material_status='SHORT'`；
  - `block`：抛 `WO_RELEASE_SPARE_NOT_RESERVED`（details 带 `shortages`：component_id/item_id/qty_required/qty_reserved）。
- 测试：3 条（无预留 + block 阻断、off 放行、warn 放行且 `material_status='SHORT'`）+ 1 条维度覆盖（item_group 维 block、其余 warn）。
- 风险：软预留由组件展开自动生成，warn/block 实际校验"展开已执行且数量足"；无 BOM 结构/未展开的工单无组件即放行。生产开 block 前必须先确认 `sync_work_order_components` 稳定运行。

### 批次 4 — 工作许可（v391）

- 字典：**不建 `permit_types` 表**。许可类型走平台 `enum_types(code='PERMIT_TYPE')` + `enum_values`，初始值 `electrical`（电气）/ `thermal`（热工）/ `confined_space`（受限空间）/ `work_at_height`（高处）/ `hot_work`（动火）；`work_order_permits.permit_type` 存码值字符串、**无 FK**。
- schema：新 `meta/schemas/work_order_permit.yaml`（`parent_object: work_order`，`hierarchy.parent_field: work_order_id`，表 `work_order_permits`）；`work_orders` 加 `is_permit_required`（boolean，默认 0；LINT-6）与 `release_override_reason`（可空）；`work_order.yaml` 的 `child_sections` 挂许可段。
- 字段：`permit_no`（`numbering.code=PT`，不手写取号）、`permit_type`、`status`(draft/requested/approved/issued/returned/closed/cancelled)、`valid_from`、`valid_to`、`issued_by/at`、`returned_by/at`、`isolation_ref`；有效期是"许可是否有效"的唯一事实。
- 服务：`record_permit` / `revoke_permit`；`_assert_release_permits` 仅在 `is_permit_required=1` 时要求存在 `status='issued'` 且 `valid_from <= now <= valid_to` 的许可，否则 `details.reason` 为 `missing|not_issued|expired`；旁路需 `asset.release.allow_permit_bypass=true` **且** `release_override_reason` 非空，写 `permit_bypassed` 事件；`start_work_order` 增加 `release_override_reason=None` 入参并透传。
- 测试：新 `meta/tests/service/test_work_order_permit.py` 5 条（无许可阻断、未签发阻断、过期阻断、有效放行、旁路需原因）。
- 验收：新文件 + `test_service_style_guard.py`。

### 批次 5 — 超领审批（v392）

- schema：`work_order_component.yaml` 补 `approval` 块（policy `WO_OVER_ISSUE`，approver 角色 planner），加 `over_issue_task_id`。
- 参数：`asset.issue.over_issue_approval_required`（默认 false）。
- 服务：G6 超容差分支内，参数开启时查任务状态；无任务→创建并抛 `WO_OVER_ISSUE_APPROVAL_REQUIRED`（details 带 `task_id`）；`approved` 才入账。
- 测试：G6 用例 +2（待审批阻断、审批通过入账）。

### 批次 6 — 工单预算（v393）

- schema：`work_order.yaml` 加 `budget_amount`、`budget_currency`、`budget_override_task_id`（均空），并补 `approval` 块（policy `WO_OVER_BUDGET`，approver 角色 planner），与批次 5 的任务创建机制同源。
- 参数：`asset.budget.control_mode`（off/warn/block，默认 off）、`asset.budget.overrun_tolerance_pct`（默认 0）。
- 口径（**不做 WBS/任务均摊**）：
  - 工单级：`work_orders.budget_amount` 非空 → 上限 = 本单预算；
  - 项目级：本单预算为空且 `project_id` 非空 → 上限 = `projects.budget_amount`，比较对象 = 项目内**其它工单承诺合计 + 本单本次承诺**（项目预算只作总额上限）；
  - 两者皆空 → 跳过（trace 记 `skip`）。
  - `commitment = 最新 work_order_costs.total_actual_amount（无行按 0） + 本次 qty × unit_cost`；判定 `commitment > 上限 × (1 + tolerance_pct/100)`。
- 行为：`warn` 写 `wo.budget_warn`；`block` 且 `budget_override_task_id` 无已批准任务 → 创建 `WO_OVER_BUDGET` 审批任务并抛 `WO_OVER_BUDGET_APPROVAL_REQUIRED`（details 带 `task_id`/上限/承诺）；有已批准覆盖任务才入账。
- 测试：4 条（off 放行、warn 留痕、block 阻断、有审批放行）。

### 批次 7 — 规则 trace（v394）

- schema：新 `meta/schemas/rule_trace.yaml`（表 `rule_traces`），字段 `trace_id`、`rule_key`、`violation_code`、`object_type/id`、`decision`(allow/block/override/skip)、`parameter_code`、`parameter_value`、`inputs_json`、`message`、`actor`、`created_at`；索引 `(rule_key, created_at)`、`(object_type, object_id)`。
- 模块：`meta/core/rule_trace.py::trace_rule(...)`，**fail-open**（异常只记 debug，不影响业务事务）；`trace_id` 由服务方法入口 `uuid4()` 生成，透传守卫并写入错误 `details.trace_id`。
- 插桩：上表 12 个守卫；只写 trace，不改判定逻辑。
- 测试：`meta/tests/service/test_rule_trace.py` 3 条（allow/block 各落一行、写失败不阻断）。

### 批次 8 — 收口

- ~~删除 `v388` 中 3 个死参数~~ → 已在 v388 落地：4 个遗留参数（`allow_without_permit` / `forecast.window_days` / `forecast.batch_size` / `alert.silence_minutes`）由 `LEGACY_PARAM_CODES` 清理；`allow_without_permit` 改名 `allow_permit_bypass` 并随批次 4 接线。
- 存量违规码字面量切换：`work_order_service.py` / `case_service.py` / 相关测试里仍以裸字符串出现的 `WO_*` / `CASE_*` 违规码，统一改为 `meta/core/asset_rule_codes.py` 常量。
- `doctor` 增加 `enum_types(FAILURE_CODE)` / `enum_types(PERMIT_TYPE)` / `work_order_permits / rule_traces` 漂移检查；参数 `asset.strict_schema`（默认 false）需先在 `asset_rule_params.py` 追加一行（§2 的 9 条之外的第 10 条）并随批次 8 迁移种子落库。
- P1 口径：未清工时容差、未领料按 0、G5 多维严重度。
- 全量回归：`--all` 后必须再跑 `--failed` 串行确认。

## 5. Schema 与迁移作业流

```powershell
# 1) 只改 yaml，再生成快照
python -m meta.tools.sync_schema --generate

# 2) 快照零漂移校验
python -m meta.tools.sync_schema --check --against snapshot

# 3) 真实库漂移（存量环境加列）
python -m meta.tools.sync_schema --apply
python -m meta.tools.drift_check --strict
```

迁移只做三件事：参数种子、存量数据回填、yaml 表达不了的索引/触发器；结构一律由 yaml 生成。

## 6. 测试策略

| 批次 | 文件 | 新增 |
|---|---|---|
| 1 | `meta/tests/service/test_work_order_service.py` | 3 |
| 2 | `meta/tests/service/test_case_service_grc.py` | 3 |
| 3 | `meta/tests/service/test_work_order_service.py` | 4 |
| 4 | `meta/tests/service/test_work_order_permit.py`（新） | 5 |
| 5 | `meta/tests/service/test_work_order_service.py` | 2 |
| 6 | `meta/tests/service/test_work_order_service.py` | 4 |
| 7 | `meta/tests/service/test_rule_trace.py`（新） | 3 |

每批次固定附加：`test_service_style_guard.py`（禁裸 DML）。新表测试用 `schema_subset.create_tables`，不手搓 DDL。

## 7. 风险与回滚

| 风险 | 处置 |
|---|---|
| 新门禁误拦存量数据 | 全部参数默认 off / 仅 warn；block 需显式开启 |
| 迁移与 yaml 双写导致漂移 | 迁移禁止 DDL；CI 跑 `--check --against snapshot` |
| 审批块缺失导致任务创建返回 None | 批次 5 同批提交 yaml，缺块时降级为阻断并记 trace |
| trace 写失败影响主事务 | fail-open，独立 try/except，不参与业务回滚 |
| 回滚 | 每批独立迁移 + 参数开关关闭即恢复旧行为；表可保留不删 |

## 8. 已决议（2026-11-28）

### 8.1 备件预留：默认值与阻断范围

- 决议：默认 `off`；生产基线 `warn`；`block` 只作用于关键件，由 `control_parameter_value` 的 `item_group_id` / `org_id` 维度覆盖行表达，非关键件沿用基线 `warn`。
- 依据：Maximo 的硬预留只对关键备件强制，普通件走警告避免停线；平台已有 4 维参数覆盖机制，无需新表或服务内关键件清单。
- 备选（未采纳）：全局默认 `warn`（存量库无预留会普遍告警）；全局 `block`（误拦风险高）。
- 影响：批次 3；语义固定为 off=不校验 / warn=放行+事件 / block=关键件拒绝。

### 8.2 许可类型：字典而非实体表

- 决议：不建 `permit_types` 表；复用 `enum_types(code='PERMIT_TYPE')` + `enum_values`，初始 5 类（`electrical` / `thermal` / `confined_space` / `work_at_height` / `hot_work`）；`work_order_permits.permit_type` 存码值字符串、无 FK；`valid_from/valid_to` 是许可有效性的唯一事实。
- 依据：Oracle EAM 的许可类型是值集而非独立实体；国内 EHS 票种常由企业自定义扩展，字典可运营配置，避免每加一种票就发版。
- 备选（未采纳）：独立表 + 外键（多一层 join、迁移成本高、与平台字典体系重复）。
- 影响：批次 4；新增票种只加字典行。

### 8.3 预算回退：项目总额上限，不做 WBS 均摊

- 决议：优先级 `work_orders.budget_amount` → `projects.budget_amount`（仅作项目总额上限）；都为空则跳过；不新增 `project_tasks` 预算列，不做自动均摊。
- 依据：SAP PS 预算按 WBS 显式分配、不自动均摊；自动分摊是"伪精确"，且需新增任务预算列与分摊算法。
- 备选（未采纳）：按任务工时/成本比例均摊（规则不透明、口径争议大）。
- 影响：批次 6；参数默认 `off`，生产建议 `warn` + 5–10% 容差。

### 8.4 遗留风险（实现前须知）

| 风险 | 说明 | 处置 |
|---|---|---|
| 迁移编号被占用 | 并行切片可能先落地 v389 | 写迁移时以当时最高**已提交**号 +1，不以本文档编号为准 |
| 备件覆盖依赖组件展开 | 无 BOM / 未展开的工单没有组件即放行 | 开 `block` 前先确认 `sync_work_order_components` 稳定运行 |
| 项目预算并发超限 | 项目级上限按实时合计校验，并发领料可能同时通过 | 批次 6 在同一事务内二次校验，或对 `projects` 行加更新锁 |
| 许可字典未配置 | `PERMIT_TYPE` 缺失时 `permit_required=1` 的工单无法释放 | 迁移种子随批次 4 一起落库；`doctor` 增加字典存在性检查 |
