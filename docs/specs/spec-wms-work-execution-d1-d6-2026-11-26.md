# 作业层 P2 扩展域实现规格（D1–D6 · B5 登记）

> 上游：`spec-wms-work-execution-impl-2026-11-23.md`（§2.6 / §10.3 / §13.1 A14 / §12.8 G1–G6）与
> `tasks-wms-work-execution-2026-11-25.md`（§6 D1–D6）。
> 本文只回答「D1–D6 具体怎么落」；与上游冲突时以本文为准，并回写上游。
> 基线：迁移已到 `v375`（C1–C6 已提交）；新增迁移自 `v376` 起。

---

## 0. 全局裁决（先定口径）

| # | 事项 | 裁决 |
|---|---|---|
| J1 | 工作中心字段 | 一律 `resource_group_id`，**全库无 `work_center_id`**（XD-1；规格 §2.6 旧写法作废） |
| J2 | `production_task` 三量 | 存聚合值，但事实源是 `production_task_outputs` 明细；`recompute_*` 必须零漂移 |
| J3 | 报工入库回链 | `source_doc_type='production_task_output'`，`source_doc_id=production_task_outputs.id`，`source_line_id=output_line_id`（G6；禁止另建关联表） |
| J4 | 成品序列号落点 | G3 的「`inventory_transaction_serial`」= 既有 `serial_transactions`（A8 表，含 `inventory_transaction_id`），不新建表 |
| J5 | 批次策略 | `work_definition.batch_policy`（新列，枚举 `own_each/same_number_as_primary/none`，默认 `own_each`），创建任务时快照到 `production_tasks.batch_policy` |
| J6 | 推/拉 | `work_definition_item_requirements.supply_type='pull'` 由报工触发倒冲 `ISSUE_TO_WO`；`push` 不自动领料（由领料任务承担）。现表无 `flushing_principle`，P2 不新增 |
| J7 | 依赖分层 | 新建执行层 `task_dependency`；**不复用** `project_task_dependency`（XD-5）。P2 只物化 FS 到 `tasks.deps`；**不加** `warehouse_task.sequence_no`（W-03） |
| J8 | B5 Pack 落点 | 本册**不实现**，登记「待主数据册 P2（`pack_spec` / `pack_spec_line`）」 |
| J9 | 生产三量的唯一真源 | `production_task_outputs` 是事实源；`production_tasks.qty_*`、`work_order_operations.qty_confirmed` 均为投影，唯一写入口分别是 `recompute_header` / `recompute_operation_qty` |
| J10 | 工序状态唯一写入口 | `work_order_operations.status` 只由 `operation_status_projection.recompute()` 写；报工/确认改变任务状态后必须在同一事务内调用（XD-6） |
| J11 | 资产位置双存口径 | `asset_tasks` 是作业事件事实（from/to 快照）；`equipment.location_id` 是当前状态投影，只由 `AssetTaskService` 写；两者不互相对账 |
| J12 | 依赖双存口径 | `task_dependencies` 是作者源；`tasks.deps` 是其 FS 物化投影，只由 `TaskDependencyService` 写（加边即刷新），其他写入一律禁止 |
| J13 | 任务完成前置 | 任何把任务置 `done` 的服务都必须先过 EX-12（无 open 异常），并在同事务内重算工序投影 |
| J14 | 测量幂等与转回可用 | `measurement_records` 以**采集事件**（任务 `client_token`）幂等，不加行级唯一键（多抽样是合法事实，撤销走 `is_reversed`）；`reverse_to_ready` 只回 WIP、0 事务，且禁止与 `complete=True` 同用 |
| J15 | 处置决策必填 | `qty_rejected > 0` 时 `disposition` 必填（Opcenter 关闭前强制处置口径），取值限 `scrap / rework / reverse_to_ready` |
| J16 | 返工回链 | 返工任务用 `production_tasks.source_task_id` 回链原任务（SAP CO07 口径）；源任务必须有返工量或 `disposition='rework'`；不建 rework order 对象 |
| J17 | 批次 / 库存 / ATP 三层不合并 | ATP 只承诺数量与时间（读时派生，不落表）；stock determination 决定库存段/状态；batch determination 只在候选集内排序取批；三者只共享“合格候选集”函数与**物料状态开关**（可预留/可ATP/可拣），预留不钉批 |

---

## 1. 对象与文件清单

### 1.1 新建 YAML（4 个）

| YAML | 表 | 关键字段 |
|---|---|---|
| `meta/schemas/asset_task.yaml` | `asset_tasks` | `id` / `task_id`(唯一) / `equipment_id` / `asset_action` / `from_location_id` / `to_location_id` / `from_custodian` / `to_custodian` / `created_at` |
| `meta/schemas/production_task.yaml` | `production_tasks` | `task_id`(PK) / `operation_id` / `batch_policy`(快照) / `scrap_reason_code` / `disposition` / `resource_id` / `resource_group_id` / `inspection_id` / `qty_good` / `qty_rejected` / `qty_scrapped` / `created_at` |
| `meta/schemas/production_task_output.yaml` | `production_task_outputs` | `id`(PK) / `task_id` / `output_line_id` / `item_id` / `uom_id` / `batch_id` / 三量 / `scrap_reason_code` / `created_at`；唯一 `(task_id, output_line_id)` |
| `meta/schemas/task_dependency.yaml` | `task_dependencies` | `id`(PK) / `predecessor_task_id` / `successor_task_id` / `dependency_type`(FS 默认) / `lag_minutes` / 审计两列；唯一 `(predecessor, successor)` |

约束：全部 `aspects: []`、`skip_generic_api: true`（作业层事实/执行表走动作服务，不开通用 CRUD）。
`asset_tasks` 与 `production_tasks` 不存 `status` / `org_id` / `warehouse_id`（状态在 `tasks`）。

### 1.2 修改既有 YAML（1 个）

`meta/schemas/work_definition.yaml` 追加 `batch_policy`（string(20)，默认 `own_each`，枚举 `batch_policy`，创建后可改但任务快照不跟随）。

### 1.3 新建服务（3 个）

| 文件 | 职责 |
|---|---|
| `meta/services/asset_task_service.py` | `confirm(task_id, payload, actor)`：校验 `asset_tasks` 1:1 行 → 写 `task_events` 结果行 → 更新 `equipment.location_id`（位置投影）→ 任务 `done`；**0 `inventory_transaction`、0 `warehouse_task`** |
| `meta/services/production_reporting_service.py` | `create_production_task(...)`（生成 header + 快照批次策略）、`report(task_id, payload, actor)`（三量 + 明细 + 入库 + 倒冲 + 序列）、`recompute_operation_qty(operation_id)`（写回 `work_order_operations.qty_confirmed`） |
| `meta/services/task_dependency_service.py` | `add(...)`（自环/环路校验 + 仅 P2 允许 FS 物化）、`materialize_deps(task_id)`（把 FS 边写进 `tasks.deps`，唯一物化源）、`can_start(task_id)`（复用 `deps_satisfied`） |

### 1.4 修改既有服务（1 个）

`meta/services/work_execution_service.py`：

1. `RESULT_LANDING['service_result'] = '_confirm_service_visit'`。
2. 新增 `_confirm_service_visit`：必须 `doc_ref_type='work_order_operation'`；`lines` 为备件（`item_id/qty/location_id/uom_id`）→ 只写 `ISSUE_TO_WO` 出账腿（`source_doc_type=EXEC_DOC_TYPE`）；0 `warehouse_task`；无备件则只写结果行。
3. `RESULT_LANDING['measurement'] = '_confirm_measurement'`（新）：先写 `measurement_records`（`subject_type='ITEM'` + `subject_id=item_id`（库表 CHECK 白名单内）、`source='INSPECTION'`、`source_ref='inspection_line:<id>'` 或 `'inspection:<id>'`，回链即此列）；`doc_ref_type='inspection'` 且 `to_stock_status≠from_stock_status` 时再走既有 `_confirm_inspection` STS 对（`allow_non_unrestricted=True`）。
4. `data_collection` 强制采集：`doc_ref_type='inspection_line'` 时 `payload['measurements']` 为空 → `TASK_MEASUREMENT_REQUIRED`。
5. `transaction_profile='wo_pair'` 的任务走 `confirm_task` → `TASK_USE_PRODUCTION_REPORTING`（强制经生产报工服务，防静默绕过）。按 `transaction_profile` 判定，不按 kind 分支（SOT-E14）。

### 1.5 迁移（3 个）

| 迁移 | 内容 |
|---|---|
| `v376__work_execution_d_enums.py` | 注册枚举：`asset_action`（move/install/uninstall/custodian_change/retire）、`production_disposition`（scrap/rework/reverse_to_ready）、`batch_policy`（own_each/same_number_as_primary/none）；含 migrate/verify/rollback |
| `v377__work_definition_batch_policy.py` | `work_definitions` 补 `batch_policy` 列（默认 `own_each`，幂等） |
| `v378__production_profile_enable.py` | 将 `task_kind_profiles` 中 `production_operation` / `service_visit` 的 `phase` 保持 `P2`、`is_enabled=1`（幂等校验；不改枚举值） |

### 1.6 测试（1 夹具 + 1 测试文件）

| 文件 | 内容 |
|---|---|
| `meta/tests/shared/work_execution_d_fixtures.py` | `build_d_series_db()` + 种子函数（DML 全在此，测试正文零裸 SQL） |
| `meta/tests/service/test_work_execution_d_series.py` | 16 用例（D5×2 / D3×2 / D4×3 / D1×3 / D2×4 / D6×2），用例名带 D/AC/G 编号 |

---

## 2. 各任务验收口径（可测）

### D5 资产作业
- `confirm` 后 `inventory_transactions` 计数 = 0；`warehouse_tasks` 计数 = 0。
- `equipment.location_id` == `asset_tasks.to_location_id`；`asset_tasks` 行唯一（1:1）。
- 负向：任务无 `asset_tasks` 行 → `ASSET_TASK_NOT_FOUND`。

### D3 `service_visit`
- 有备件：`ISSUE_TO_WO` 出账腿逐行生成；`warehouse_tasks` 计数 = 0；任务 `done`。
- 重放同一 `client_token`：不新增事务与结果行。
- 无备件：只写 `task_events` 结果行。

### D4 `data_collection` + 检验采集
- `doc_ref_type='inspection_line'` + `measurements` → `measurement_records` 行数 = 输入条数，`source_ref=client_token`；任务不写检验结论。
- `measurements` 为空 → `TASK_MEASUREMENT_REQUIRED`。
- `wms_inspection` 传 `to_stock_status` → `STS_OUT/STS_IN` 成对（既有行为不回归）。

### D1 `production_task`
- `create_production_task` 快照 `batch_policy`（来自 `work_definition.batch_policy`）。
- 报工后：`production_tasks` 三量 == `production_task_outputs` 三量合计（`recompute` 零漂移）。
- 每笔 `RCV_WO`：`source_doc_type='production_task_output'`，`source_line_id=output_line_id`，可按 output 行反查。
- `work_order_operations.qty_confirmed` == `SUM(production_tasks.qty_good)`（投影）。
- 无 `work_center_id` 列；`resource_group_id` 存在。

### D2 生产报工
- `qty_good/qty_rejected/qty_scrapped` 分列落库；`qty_scrapped>0` 缺 `scrap_reason_code` → `PRODUCTION_SCRAP_REASON_REQUIRED`。
- `disposition='rework'` 必须给 `to_batch_id` 且产生事务；缺失 → `PRODUCTION_REWORK_BATCH_REQUIRED`。
- `supply_type='pull'`：报工自动倒冲 `ISSUE_TO_WO`；`push`：0 自动领料事务。
- 成品序列号条数 ≠ `qty_good` → `PRODUCTION_SERIAL_COUNT_MISMATCH`；相等则写 `serial_transactions`。

### D6 `task_dependency`
- FS 边物化后 `tasks.deps` = `[{task_id: pred, when: 'done'}]`；`can_start` 在前置未完成时 False。
- 自环/环路 → `TASK_DEPENDENCY_CYCLE`；`warehouse_tasks` 无 `sequence_no` 列。
- 非 FS（SS/FF/SF）本册不物化（登记 P3），保持可存不可用。

---

## 3. 执行顺序

`D5 → D3 → D4 → D1 → D2 → D6`；每步：YAML/迁移 → `sync_schema --generate` → 服务 → 夹具/测试 → `test.py --file` 全绿 → 下一项。

## 4. 验证命令（唯一入口）

```
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
python -m meta.tools.schema_lint
python d:\filework\test.py --file meta/tests/service/test_work_execution_d_series.py
python d:\filework\test.py --file meta/tests/service/test_work_execution_service.py
python d:\filework\test.py --file meta/tests/service/test_non_move_execution.py
python d:\filework\test.py --file meta/tests/service/test_task_exception_case.py
python d:\filework\test.py --file meta/tests/service/test_transport_execution.py
```

## 5. 边界与不做

- 不建 `pick_task` / `move_task` / `pack_task` / `shipment_stop` / `wave_template` 表。
- 不给 `warehouse_task` 加 `status` / `confirmed_qty` / `sequence_no`。
- 不改 `task.type` 语义；不改 `generated_schema.sql` / `.schema_version.json`（只由生成命令改写）。
- 不动主数据册文件（`pack_spec` 归主数据册 P2）；B5 只在任务册登记。
- 不 commit 他人文件；提交仅 stage 本册产物，message 带 `[pm-authorized]`。

## 6. 复核补遗（2026-11-26 单一事实复核）

| # | 缺口 | 处置 |
|---|---|---|
| R1 | D2 报工后未重算 `work_order_operations.status`（XD-6） | 报工事务内调用 `operation_status_projection.recompute`；用例断言 `running` |
| R2 | 同一产出行同时报合格与返工时，过账幂等键 `(source_event_key, source_line_id)` 撞车，返工事务被“重复过账”吞掉 | 返工过账用独立事件键 `<client_token>:rework`；用例断言两笔 `RCV_WO` |
| R3 | 不同 token 重复报同一产出行会抛裸 SQLite 唯一约束异常 | 前置校验 → `PRODUCTION_OUTPUT_ALREADY_REPORTED` |
| R4 | D2/D5 直接置 `done` 绕过 EX-12（open 异常）与工序投影 | 统一加 `_open_exception_count` 守卫；生产报工同事务重算投影 |
| R5 | D6 加边后未刷新 `tasks.deps`，投影与依赖表可漂移 | `add()` 在事务内立即物化 FS；`materialize_deps` 仅作回填入口 |
| R6 | 报工不支持工艺参数采集（任务册 D2 / G1） | `report()` 接受 `measurements`，写 `measurement_records`（`subject_type='WORK_ORDER'`、`source='WORK_ORDER'`、`source_ref='work_order_operation:<id>'`）；`inspection_id` 非空时强制 |
| R7 | `reverse_to_ready` 只存字段、行为未定义 | 明确“回 WIP 不过账”，并禁止与 `complete=True` 同用（`PRODUCTION_REVERSE_TO_READY_CANNOT_COMPLETE`） |
| R8 | `qty_rejected > 0` 但无处置决策也可报工 | 置 `PRODUCTION_DISPOSITION_REQUIRED`；`disposition` 非法值 → `PRODUCTION_DISPOSITION_INVALID` |
| R9 | 返工任务无法追溯原单 | `production_tasks.source_task_id`（v379）+ `create_production_task(source_task_id=...)`；源自引用/无返工量/不存在 → `PRODUCTION_REWORK_SOURCE_INVALID` |
| R10 | 批次确定仍是硬编码策略 | **P3 设计**（见 §8），本册不实现 |

## 7. 需用户确认的点

1. `task_dependency` 作为新执行层对象（与 `project_task_dependency` 并存、互不写入）是否接受。
2. 三量「存聚合 + 明细可重算」的口径是否接受（对比「只存明细、读时聚合」）。
3. `serial_transactions` 作为 G3 落点是否接受（现库无 `inventory_transaction_serials` 表）。

## 8. P3 实施细化：批次 / 库存 / ATP（本册不实现，先定方案）

### 8.0 单一事实审视（2026-11-26 复核）

| 检查项 | 现状 | 结论 / 处置 |
|---|---|---|
| 批次选择规则 | **已有** `batch_selection_policy`（scope item→item_group→org、priority、`rule_json` v1: filters/sort/limit/allow_blocked、审计）+ `BatchSelectionService` | **不新建 `batch_determination_rule`**（原草案重复，作废）；在现有对象上扩 v2 |
| 批次选择调用方 | `BatchSelectionService.select_batches` 全仓 **0 调用** | 选批能力已实现但从未生效 → P3-3 接线 |
| 候选集口径 | `_apply_policy` 只查 `batches` 表（属性/生命周期），不看 `inventory_balances` | 可能选中 0 可用批 → P3-1 统一可用量、P3-2 改 SQL |
| 可用量公式 | `inventory_reservation_service.available_on_hand/atp` 一处；批次默认谓词另写 `quality_status='unrestricted'` | 两处口径 → P3-1 抽公共函数，预留服务改为委托 |
| 状态语义 | 23 个服务硬编码 `'unrestricted'`（75 处） | **不做全量重构**；新增 `stock_status_policy` 常量作为新代码唯一入口，旧代码增量迁移 |
| 批次落点 | `warehouse_task.batch_id`（执行快照）+ `inventory_transaction.batch_id`（事实） | 已符合 SOT，不改 |

### 8.1 任务分解（P3，按依赖排序）

| ID | 任务 | 改动 | 验收 |
|---|---|---|---|
| P3-1 | 统一候选集服务 | 新建 `meta/services/stock_availability_service.py`：`available_qty(item, org, segment, location, batch)` / `eligible_batches(...)` / `eligible_locations(...)`，唯一公式 `SUM(qty_on_hand - 活跃 qty_reserved)`；`inventory_reservation_service.available_on_hand/atp` 委托它 | 预留/ATP 既有用例全绿且数值不变；新增：0 库存批被排除、冻结状态按策略排除 |
| P3-2 | 批次策略 v2 | `rule_json` 顶层加 `shelf_life_days`（相对需求日）、`single_batch`；`_apply_policy` 改 `batches JOIN inventory_balances`（按批聚合，`HAVING` 可用量 > 0）；新增 `allocate(item, org, qty, required_date)` → `[(batch_id, qty)]`（按 sort 拆分；`single_batch` 不足即 `NoBatchMatchError`） | FEFO 取最早到期；临期被 `shelf_life_days` 排除；跨批拆分数量守恒；无策略/无匹配仍抛 `NoBatchMatchError` |
| P3-3 | 选批接线（P3 唯一行为变更点） | ①`warehouse_task` 创建且未给 `batch_id`、物料启用批次管理 → `allocate()` 写 WT 快照；②生产报工 `consumed_batch_id` 缺省时 → `allocate()` 写 `ISSUE_TO_WO.batch_id`；③预留层**不**选批（J17） | 建 WT 自动带批且与余额一致；倒冲缺省批自动选批；预留仍无 batch 列；跨批时按 WT 1:1 拆任务/拆行 |
| P3-4 | 状态策略常量 | 新建 `meta/core/stock_status_policy.py`：`RESERVABLE / ATP_ELIGIBLE / PICKABLE` 三集合；P3-1/P3-2 只读它 | 新代码无 `== 'unrestricted'` 字面量；旧服务不在本期改 |
| P3-5 | 明确不做 | 预留钉批（客户指定批 → P3.5）、ATP 在途（仍抛 `ATP_INBOUND_UNSUPPORTED`）、波次保质期窗口（随 `wave_template`）、`stock_status_profiles` 配置表（P4，需后台维护再建） | 代码中无上述对象/列 |

**顺序理由**：先有唯一可用量（P3-1），批次策略才可能正确（P3-2），接线才不会选出空批（P3-3）；状态常量随前两项一并落地（P3-4）。

**迁移位次**：P3 **无 DDL**（`rule_json` 是 JSON 列，扩键属应用层校验）；不改 `generated_schema.sql`。

### 8.2 与 stock determination / ATP 的边界（2026-11-26 研究结论）

三层决策**不合并为一个对象**，只统一“候选库存口径”：

| 层 | 回答的问题 | 本项目落点 | 触发时点 | 真源 |
|---|---|---|---|---|
| ATP | 能不能承诺、承诺多少 | `inventory_reservation_service.atp()`（读时派生：`on_hand - 活跃预留 - 已 hard 钉住的未收货供应`） | 接单 / 分配 | `inventory_balances` + 预留，不落 ATP 表 |
| stock determination | 用哪一类库存（自有/寄售/项目段、可用/冻结） | `stock_segment_service.resolve_segment()` + `stock_status` 过滤 | 分配时 | `stock_segment_type` / `stock_status` 维度 |
| batch determination | 用哪一批 | P3 `batch_selection_policy` v2 + `stock_availability_service` | 建 `warehouse_task` 前（执行定位） | `inventory_transaction.batch_id` |

规则：
1. **ATP 不锁批**：ATP 只算数量与时间，批次在分配或执行时确定；过早锁批会让可承诺量失真、批次僵化。
2. **批次规则不重算可用量**：`batch_selection_policy` 的候选集直接复用 `stock_availability_service` 的段/状态/可用量结果，只在候选集内排序取批（FIFO / FEFO），不另写一套库存口径。
3. **唯一共享点** = “合格候选集”函数（item + segment + stock_status + 库位范围）；三层各自加自己的约束，不互相复制。
4. **当前预留不含批次**（SOT-E6 保持）：批次固定在 `warehouse_task` 创建时写入；若出现“客户指定批”诉求，再给预留加批次钉（P3.5），不改 P3 规则表。

### 8.3 Oracle Fusion 对照（2026-11-26 补充）

Fusion 的分层比 SAP 更清晰地印证了 J17：

| Fusion 能力 | 对应层 | 对我们的启示 |
|---|---|---|
| Order Promising / ATP rule | ATP | 承诺可含未来供应；预留只认**现存实物**（Fusion 明确“不预留未来供应”） |
| Material status control | 库存决定 | 状态是共享开关：同一状态同时决定“可预留 / 可计入 ATP / 可拣货”，不给每层各写一套过滤 |
| Picking rules（Shelf Life Days、Enforce Single Lot、子库存/货位） | 批次 + 库位决定 | 规则挂在**拣货动作**上，不挂在 ATP；我们 P3 补 `shelf_life_days` / `single_batch_only` 即对齐 |
| 预留在下发拣货时补子库存/批次（26D） | 分配 → 执行 | 印证“预留不钉批、拣货/建任务时才落批” |
| 工序报工 `Lot Selection During Backflush` = Manual / FIFO / FEFO | 消耗时选批 | 选批是**消耗步骤的参数**，不是全局对象；`batch_selection_policy` 按物料/分类/组织作用域即可覆盖 |
| Wave 模板 Expiry Date Range | 波次计划 | 保质期窗口是波次策略，属 P3+，不在本册 |

**结论**：Fusion 与 SAP、D365 一致——ATP、状态、库位/批次是**四个决策点**，靠“状态开关 + 候选集”衔接，不合并成一张表。



