# 作业层缺口补齐：入口 / 冲销 / 幂等（实现契约 + 单一事实审视）

> 上游盘点：本册承接 2026-11-27 通盘取证结论（作业层 D1–D6 / C1–C6 / wave / pack 服务与测试已闭环，断点在入口层与冲销能力）。
> 关联契约：[确认载荷契约 TS-9](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md)、[任务看板](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-task-board-ui-2026-11-26.md)、[单一事实矩阵 SOT-E1~E31](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md)、[工艺参数 §9](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md)。
> 本文只定契约，不改代码；执行顺序见 §8。

---

## 0. 范围

| 编号 | 缺口 | 本册处置 |
|---|---|---|
| P0-1 | `confirm_task` / `report` 无 HTTP 入口 | §2 确认 API 契约 |
| P0-2 | 看板只读，无确认/异常/采集表单 | §3 前端入口契约 |
| P1-3 | `measurement_records` 冲销零生产写入方 | §5 冲销服务契约 |
| P1-4 | 确认幂等的物理落点 | §4 裁定（过账层已闭环，无过账层登记 P2） |
| P1-6 | `strategy_sequence` / `putaway_rule` / `replenishment_policy` | §6 裁定不建（登记 P3） |
| P2 | G4 必填口径 / `MOVE_*` 码 / `uk_mr_obs` 同秒撞车 | §7 登记 |

---

## 1. 单一事实审视

### 1.1 入口层不是事实源

| 事实 | 唯一权威 | 入口层（API/前端）允许做的事 | 禁止 |
|---|---|---|---|
| 任务状态 | `task.status` | 只读展示 | API 自行改状态 |
| 确认/过账结果 | `inventory_transaction` 合计（SOT-E5/E13） | 只透传并回读服务返回投影 | API 自行写事务或累计量 |
| 异常 | `task_exception` | 只透传 | 用 `task` 备注代替 |
| 采集读数 | `measurement_record` | 只透传 | 前端缓存当作事实来源 |

**裁定（新增 SOT-E32）**：作业入口层（HTTP / UI）职责 = 鉴权 + 结构校验 + 分流 + 错误映射 + 审计，**零业务写入**；所有写库只能经 `WorkExecutionService` / `ProductionReportingService` / `AssetTaskService` 等既有服务。

### 1.2 幂等键三层：两层已物理闭环，一层只有读时查重

| 层 | 键 | 物理约束（已取证） | 结论 |
|---|---|---|---|
| 创建 | `task.origin_key` | `uq_tasks_origin_key (tenant_id, origin_key)` ✅ | 闭环 |
| 过账 | `(source_event_key, source_line_id)` | `uq_inv_tx_source_line (tenant_id, source_event_key, source_line_id)` ✅ | 闭环（并发由 DB 兜底） |
| 确认 | `client_token` → `task_events.doc_ref` | 仅 `idx_task_events_doc` 普通索引 ❌ | **仅应用层 `_event_posted` 读时查重** |

**裁定**：
1. 有过账动作的确认（移动/生产/状态对/服务备件）：以过账层唯一索引为权威；服务捕获 `IntegrityError` 后按幂等返回首次投影（不再只靠先查后写）。
2. 无过账动作的确认（`none` 结果行、资产确认、纯采集）：重复只产生重复 `task_events` 结果行，**不产账**；登记 P2 增 `task_events` 部分唯一索引（需先清洗存量重复，见 §7-3），P0 不阻塞。

### 1.3 读数冲销：reversal 行是权威，`is_reversed` 是投影

| 事实 | 唯一权威 | 投影 | 禁止 |
|---|---|---|---|
| 某条读数是否被冲销 | 存在 `reversal_of_id` 指向它的行 | `is_reversed=1`（列表展示用） | 手工改 `is_reversed`；两列分别写 |

**裁定（新增 SOT-E33）**：冲销由 `reverse_measurement` 单入口同事务写「反向行 + 原行 `is_reversed`」；读时派生（`in_range_of`）**先看反向行、再兜底 `is_reversed`**（当前实现已是双条件排除，保持）。

### 1.4 与既有 SOT 的一致性

- SOT-E14 保持：分流按 `task_kind_profile` 配置，不按 `task_kind` 硬编码。
- SOT-E27 保持三层键命名，本册只补「物理落点」列（见 §4）。
- SOT-E29~E31（工艺参数）不受影响。

---

## 2. P0-1 确认 API 契约

### 2.1 路由与文件

| 项 | 约定 |
|---|---|
| 新文件 | `meta/api/wms_task_confirm_api.py`（独立 blueprint `wms_task_confirm`） |
| 确认 | `POST /api/v1/tasks/<task_id>/confirm` |
| 冲销读数 | `POST /api/v1/tasks/<task_id>/measurements/<record_id>/reverse`（§5） |
| 注册 | 与 `task_board_api` 同处注册（Flask blueprint 列表） |

### 2.2 流程（固定顺序）

```
1) login_required → actor = 当前用户
2) 读 task（含 task_kind）；按 task_kind_profile 取配置（不按 kind 分支）
3) 权限：{confirm_permission}（A15 未收口前用 'warehouse_task:confirm' 兜底）
4) 结构校验：client_token 非空、lines 为非空数组（不做业务校验）
5) 分流：
   · transaction_profile='wo_pair' 或 result_profile='operation_qty'
       → ProductionReportingService.report(task_id, payload, actor)
   · 其余 → WorkExecutionService.confirm_task(task_id, payload, actor)
6) 返回服务结果 + idempotent_replay；InventoryError → §2.4 HTTP 映射
```

**禁止**：API 层出现任何 `INSERT/UPDATE`；不得自行拼装 `result_profile` 分支；不得在分流前改写 payload（TS-9 §5 EX-15：快照不可被载荷覆盖）。

### 2.3 请求 / 响应

- 请求体 = [TS-9 §3 载荷](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-confirm-payload-contract-2026-11-26.md) 原样透传（`client_token` / `lines[]` / `exception` / `measurements` / `transaction_date`）。
- 响应 `data`：`task_status`、`confirmed_qty`、`remaining_qty`、`transaction_ids`、`exception_ids`、`reversal_ids`、`idempotent_replay`（重放时后三者空数组，TS-9 §6）。

### 2.4 错误映射

| `InventoryError.code` | HTTP |
|---|---|
| `TASK_TOKEN_REQUIRED` / `TASK_LINE_REQUIRED` / `TASK_LINE_INVALID` / `PRODUCTION_*_REQUIRED` / `PRODUCTION_PARAMETER_*` | 422 |
| `TASK_QTY_EXCEEDED` / `TASK_STATUS_INVALID` / `TASK_BATCH_MISMATCH` / `TASK_SERIAL_*` / `TASK_HU_CONTENT_MISMATCH` / `PRODUCTION_OUTPUT_ALREADY_REPORTED` | 409 |
| `TASK_FEATURE_DISABLED` / `TASK_ORG_FEATURE_DISABLED` / `INV_POSTING_DISABLED` | 403 |
| `TASK_USE_PRODUCTION_REPORTING` | 409（`hint='report'`，前端跳生产报工） |
| 其余 | 422，`code` 原样返回 |

### 2.5 验收（API 层）

| ID | 用例 | 断言 |
|---|---|---|
| API-1 | 移动类确认 | 返回 `task_status='done'`，事务数 = 计划展开数 |
| API-2 | 同 token 重放 | `idempotent_replay=true`，事务数不变 |
| API-3 | 生产任务 | 分流到 `report`，产生 `RCV_WO`；不经通用确认 |
| API-4 | 特性关闭 | 403 + `TASK_FEATURE_DISABLED` |
| API-5 | 无确认权限 | 403 |
| API-6 | 异常载荷（`resolution` 不在矩阵） | 422 + `TASK_EXCEPTION_MATRIX_INVALID` |

---

## 3. P0-2 前端入口契约

| 项 | 约定 |
|---|---|
| 服务层 | `src/services/taskBoardService.js` 增加 `confirmTask(taskId, payload)`、`escalateException(taskId, payload)`、`reverseMeasurement(taskId, recordId, payload)` |
| 抽屉 | `TaskBoardDetailDrawer` 按 `result_profile` 渲染：移动类（扫描顺序见 TS-9 §5）/ 采集 / 服务备件 / 报工三量 + 工艺参数 / 资产（只读事实） |
| 幂等 | token 由前端生成并持久化（TS-9 §7），**重试复用原 token** |
| 只读面板 | 物理事实面板标注「计划/快照」；已确认量读时聚合，不读 `warehouse_task`（task-board §2.5） |
| 不做 | 离线队列 / RF 扫码 / 打印标签（P3，task-board §5 已登记） |

---

## 4. P1-4 幂等落点裁定（回写 SOT-E27 物理列）

| 层 | 键 | 物理落点 | 状态 |
|---|---|---|---|
| 创建 | `origin_key` | `uq_tasks_origin_key` | 已存在 |
| 过账 | `(source_event_key, source_line_id)` | `uq_inv_tx_source_line` | 已存在；服务改为捕 `IntegrityError` 幂等化 |
| 确认 | `client_token` | 过账类：随分录唯一键；无过账类：`task_events` 读时查重 | **无过账类待 P2 加部分唯一索引** |

P2 候选（不阻塞 P0）：`CREATE UNIQUE INDEX uq_task_events_confirm ON task_events(tenant_id, task_id, event_type, doc_ref) WHERE doc_ref IS NOT NULL AND event_type IN ('confirm','production_report')`；建前需 v384 清洗存量重复（每组保留最早一条），并回归 `test_work_execution_service` / `test_task_exception_case`。

---

## 5. P1-3 读数冲销服务契约

### 5.1 落点与签名

`WorkExecutionService.reverse_measurement(task_id, record_id, payload, actor)`

| 步骤 | 规则 |
|---|---|
| 1 | 任务存在且 `record.source_ref = 'work_order_operation:<id>'` 与任务匹配（跨任务冲销拒绝 `MEASUREMENT_TASK_MISMATCH`） |
| 2 | 原行不存在 → `MEASUREMENT_NOT_FOUND` |
| 3 | 已冲销（`is_reversed=1` 或已有 `reversal_of_id` 指向）→ `MEASUREMENT_ALREADY_REVERSED`（409） |
| 4 | 同事务：`INSERT` 反向行（复制原行，`reversal_of_id=原 id`、`is_reversed=0`、`created_at=now`）+ `UPDATE` 原行 `is_reversed=1` |
| 5 | 写 `task_events(event_type='measurement_reversed', doc_ref=<原行 source_ref>)`，`payload={record_id, reversal_id, reason}` |
| 6 | **0 库存事务**；不改 `value_num` / 快照列 |

### 5.2 权限与 UI

- 权限码：`measurement_record:reverse`（A15 收口时并入 `task_kind_profile` 映射）。
- 前端：读数行「撤销」按钮，二次确认弹窗，成功后刷新读数列表（`in_range` 显示「已冲销」）。

### 5.3 验收

| ID | 用例 | 断言 |
|---|---|---|
| M-1 | 冲销成功 | 新增 1 行且 `reversal_of_id` 指向原行；原行 `is_reversed=1`；0 事务 |
| M-2 | 二次冲销 | 409 `MEASUREMENT_ALREADY_REVERSED`，行数不变 |
| M-3 | 冲销后派生 | `in_range_of(原行) is None`；反向行不参与必填累计 |
| M-4 | 跨任务冲销 | 409 `MEASUREMENT_TASK_MISMATCH` |

---

## 6. P1-6 主数据策略对象裁定

| 对象 | 裁定 | 理由 |
|---|---|---|
| `strategy_sequence` | **P2 不建，登记 P3** | 波次分配已由 `wave.allocation_mode` + `batch_selection_policy.rule_json.sort` 两层覆盖（§13 已落地）；再建序列=第三套排序源，违反单一事实 |
| `putaway_rule` | **P3 登记** | 当前上架目标由任务创建方指定（C2 `create_putaway_tasks`），无策略引擎需求 |
| `replenishment_policy` | **P3 登记** | 补货仍靠 `wms_replenish` 任务手工/补批触发 |

> 若后续确需策略序列，只能作为「配置」存在，不得落执行事实；与 `batch_selection_policy` 的边界须在 SOT 中另行声明。

---

## 7. P2 登记（口径与稳健性）

| # | 事项 | 结论 / 处置 |
|---|---|---|
| P2-1 | G4：有必填参数的工序，纯返工 / `reverse_to_ready` 报工是否也强制采集 | **维持「必须采集」**（返工也是对工序参数的复测）；已细化于 §10.3，本册无代码改动，待 PM 复核 |
| P2-2 | `MOVE_*` 事务码在迁移中检索不到 | **已核实**：`v371__work_execution_seeds.py` 已注册 `MOVE_OUT` / `MOVE_IN`（category=transfer），无需补种 |
| P2-3 | `uk_mr_obs` 含秒级 `observed_at`，同秒同测点重复采集抛裸 `IntegrityError` | **已实现（§10.1）**：`confirm_task` / `report` 捕获 `measurement_records` 冲突转 `MEASUREMENT_DUPLICATE`（422），重放优先不降级；冲销反向行微秒 `observed_at` 规避保留 |
| P2-4 | 无过账确认的 `task_events` 唯一索引 | **已实现（§10.2）**：`uq_task_events_confirm` 部分唯一索引（yaml 声明 + snapshot 再生成）+ 迁移 `v384` 先清洗存量后建索引 |

---

## 8. 执行顺序与验证

`§4（幂等捕获改造，最小） → §2（确认 API + 测试） → §3（前端 service + 抽屉） → §5（冲销 + 测试） → §7（口径收尾）`

每步验证（唯一入口）：

```
python -m meta.tools.schema_lint
python -m meta.tools.sync_schema --check --against snapshot
python d:\filework\test.py --file meta/tests/api/test_wms_task_confirm_api.py
python d:\filework\test.py --file meta/tests/service/test_measurement_reverse.py
python d:\filework\test.py --file meta/tests/service/test_work_execution_d_series.py
python d:\filework\test.py --file meta/tests/service/test_work_execution_service.py
```

> 本册不改 DDL（除 §4 的 P2 索引与 §5 无新表）；不新增业务表；不碰 `generated_schema.sql` 手写。

---

## 9. 实施落地（2026-11-27）

| 契约 | 落点 |
|---|---|
| §4 幂等兜底 | `WorkExecutionService.confirm_task` / `ProductionReportingService.report` 捕获 `sqlite3.IntegrityError` → `_event_posted` 命中则返回首次投影（`idempotent_replay=true`） |
| §2 确认 API | `meta/api/wms_task_confirm_api.py`（`wms_task_confirm` 蓝图；`server.py` 于 tasks 门控内注册）；按 profile 分流 `report` / `confirm_task`；`TASK_NOT_WORK_TASK` 拒绝非作业任务 |
| §5 读数冲销 | `WorkExecutionService.reverse_measurement` + `POST /api/v1/tasks/<id>/measurements/<rid>/reverse`；反向行微秒 `observed_at` 避开 `uk_mr_obs`；`_collected_parameter_ids` 排除反向行 |
| 异常升级 | `POST /api/v1/tasks/<id>/exceptions/<eid>/escalate` 复用 `escalate_exception`（同任务校验） |
| §3 前端 | `taskBoardService` 增 `confirmTask` / `reverseMeasurement` / `escalateException`；`components/wms/WmsTaskConfirmPanel.vue` 内嵌 `TaskDetailDrawer`（token 持久化复用） |
| 验收 | `test_wms_task_confirm_api.py`（API-1~6）、`test_measurement_reverse.py`（M-1~4）、`test_work_execution_service.py`（新增 2 条幂等兜底用例） |

---

## 10. P2 细化契约（2026-11-27）

### 10.1 P2-3 重复采集 → `MEASUREMENT_DUPLICATE`

| 项 | 约定 |
|---|---|
| 物理触发 | `uk_mr_obs(tenant_id, subject_type, subject_id, measuring_point_id, characteristic_id, observed_at, source_ref)` 冲突（同一测点同一秒重复提交） |
| 落点 | `WorkExecutionService.confirm_task` / `ProductionReportingService.report` 的外层 `sqlite3.IntegrityError` 处理链 |
| 判定顺序 | ① `client_token` 且 `_event_posted` 命中 → 幂等重放（不得降级为 422）；② 异常文本含 `measurement_records` → `MEASUREMENT_DUPLICATE`；③ 其余原样抛出 |
| 错误码 | `MEASUREMENT_DUPLICATE`，`details={'constraint': 'uk_mr_obs'}`，HTTP 422（API 默认映射） |
| 禁止 | 不改 `observed_at` 精度规避、不静默覆盖原读数（读数 append-only）；冲销仍是唯一纠错入口 |

> 可空列（`measuring_point_id` / `characteristic_id` 为 NULL）在 SQLite 唯一索引中不去重，属既有口径（yaml 注释已声明由服务层兜底），本册不改。

### 10.2 P2-4 `task_events` 确认幂等锚（部分唯一索引）

| 项 | 约定 |
|---|---|
| 索引 | `uq_task_events_confirm`：`(tenant_id, task_id, event_type, doc_ref) WHERE doc_ref IS NOT NULL AND event_type IN ('confirm','production_report')` |
| 声明 | `meta/schemas/task_event.yaml`（partial + unique）；`generated_schema.sql` 由 `sync_schema --generate` 再生成，禁止手写 |
| 迁移 | `v384__task_events_confirm_unique.py`：先清洗存量重复（同键组保留 rowid 最小一条，**仅删重复结果行**），再 `CREATE UNIQUE INDEX`；`verify` 校验索引存在且无残留重复；`rollback` 仅删索引（不回填已删行） |
| 并发语义 | 同 token 并发确认第二笔在 DB 层触发 `IntegrityError` → 外层按 §4 链路查 `_event_posted` 转幂等重放 |
| 影响面 | 仅 `event_type IN ('confirm','production_report')`；`status_changed` / `hold` 等既有事件不受约束 |

### 10.3 P2-1 G4 口径

维持「有必填参数的工序必须采集」（返工 / `reverse_to_ready` 亦复测），本册无代码改动，待 PM 复核后如需放开再单独立项。

### 10.4 验收（P2）

| ID | 用例 | 断言 |
|---|---|---|
| P2-3-a | 采集重复（非重放） | 422 `MEASUREMENT_DUPLICATE`，无半写入 |
| P2-3-b | 同 token 并发重放且含采集 | 幂等重放优先，不返回 422 |
| P2-4-a | 同任务同类型同 token 插两条结果行 | 第二条 `IntegrityError`（索引生效） |
| P2-4-b | 迁移重复执行 | `migrate` / `verify` 均幂等 PASS |

---

## 11. 作业层 P2 补齐契约（2026-11-27 第二轮）

> 来源：`research-work-execution-secondpass` D2 遗留项。
> G1 经复核**无需新建 `operation_parameter`**：工艺参数已由 `process_instructions`（`instruction_kind='parameter'`，SOT-E29）承载，必填/类型/规格校验（W-19/W-22/W-23）已落地，本册仅记录核对结论。

### 11.1 D2 倒冲原则 `flushing_principle`

| 项 | 约定 |
|---|---|
| 字段 | `work_definition_item_requirements.flushing_principle`（VARCHAR(30)，可空）；枚举 `manual/start/finish/available_at_location`，生成 CHECK 约束 |
| 默认推导 | 空值按 `supply_type`：`pull` → `start`（保持现值行为），非 `pull` → `manual` |
| 生效范围 | 仅 `supply_type='pull'` 参与自动倒冲；`push` 恒不自动领料（现状保留） |
| `manual` | 报工不自动过账 `ISSUE_TO_WO` |
| `start` / `finish` | 本期无独立开工事件，报工即完成时点，两者同路径（报工时倒冲）；先记录口径，未来接开工事件再分流 |
| `available_at_location` | 报工时须存在已确认（`tasks.status='done'`）且 `to_location_id` = 本次 `line_side_location_id`、`item_id` = 需求物料的移库任务（`warehouse_tasks`）；冲减量 = `min(需求计划量, 该物料已确认移入量)` |
| 拒绝 | 无已确认移库任务 → 409 `PRODUCTION_FLUSH_NOT_AVAILABLE`；移入量 < 计划量 → 409 `PRODUCTION_FLUSH_QTY_MISMATCH`（`details={'required','available'}`）；不静默按计划量扣 |
| 落点 | `ProductionReportingService._post_backflush`；不改事务码 / 过账键 |
| 迁移 | `v385__requirement_flushing_principle.py`：`ALTER TABLE ... ADD COLUMN`（存在即跳过）+ 注册枚举类型 `flushing_principle` 四值（`enum_types` 缺失时跳过）；`verify` 校验列与枚举；`rollback` 删列 + 删枚举 |

### 11.2 验收（FL）

| ID | 用例 | 断言 |
|---|---|---|
| FL-1 | `manual` | 报工成功但 0 条 `ISSUE_TO_WO` |
| FL-2 | `start` / `finish` / 空值 | 1 条 `ISSUE_TO_WO`，qty = `qty_per × qty_good` |
| FL-3 | `available_at_location` 无已确认移库 | 409 `PRODUCTION_FLUSH_NOT_AVAILABLE`，0 事务 |
| FL-4 | `available_at_location` 已确认移入足量 | 1 条 `ISSUE_TO_WO`，qty = `min(计划量, 移入量)` |
| FL-5 | `available_at_location` 移入不足 | 409 `PRODUCTION_FLUSH_QTY_MISMATCH`，0 事务 |

> 落地（2026-11-27）：`meta/schemas/work_definition_item_requirement.yaml` → `generated_schema.sql` 快照、迁移 `v385`、服务 `_flushing_principle` / `_available_flush_qty`；FL-1~FL-5 在 `meta/tests/service/test_work_execution_d_series.py`（40 passed）。
