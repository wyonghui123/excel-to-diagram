# WMS 确认载荷契约（TS-9）

> 依据：`tasks-wms-work-execution-2026-11-25.md` §10 TS-9、§14.9-9；`spec-wms-work-execution-impl-2026-11-23.md` EX-05 / EX-06 / EX-15。
> 定位：移动端 / 前端提交给 `WorkExecutionService` 的**输入侧唯一契约**。服务端权威，客户端只提交观察到的事实，不提交计算结果。
> 状态：2026-11-26 已交付（服务端 A8 已按此实现；前端/移动端按此对接）。

---

## 1. 基本原则

1. **服务端权威**：数量、库存余额、预留、任务状态均由服务端计算；客户端不得提交 `confirmed_qty` / 任务状态 / 余额调整。
2. **组织与仓由服务端派生**：组织沿 `warehouse_task` 的源/目标库位（`locations.org_id`）取，不信任客户端 `org_id`（兼容旧客户端时可传，仅作回落）。
3. **一个 `client_token` = 一个确认事件**：直接作为 `inventory_transactions.source_event_key`，不另建幂等表。
4. **快照只读（EX-15）**：`warehouse_task` 的 `qty / batch_id / stock_status` 创建后不得通过确认载荷修改；不一致只能走异常处置。
5. **不产生副作用的分支 = 结果行**：无事务的确认（pack 等）也必须落一条 `task_events` 结果行。

## 2. 入口与适用

| 能力 | 服务方法 | 说明 |
|---|---|---|
| 确认 | `WorkExecutionService.confirm_task(task_id, payload, actor)` | 单事务；按 `task_kind_profile.result_profile` 分发结果落点 |
| 冲销 | `WorkExecutionService.reverse_task(task_id, payload, actor)` | 只冲已有确认事务，任务状态不回退 |

**前置拒绝**：`transaction_profile='wo_pair'` 且 `result_profile='operation_qty'` 的生产工序任务必须走 `ProductionReportingService`（`TASK_USE_PRODUCTION_REPORTING`），不走本契约。

## 3. 确认载荷

### 3.1 通用字段（所有 task_kind）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `client_token` | string(≤64) | 是 | 幂等键；同一事件重试用同一值，**禁止重试时重新生成** |
| `lines` | array | 是 | 至少一行；每行对应一次扫描/称重结果 |
| `lines[].seq` | integer ≥1 | 是 | 行号；服务端据此生成 `source_line_id`（出 `seq*10+1` / 入 `seq*10+2`） |
| `lines[].qty` | decimal >0 | 是 | 本行确认量（基本单位）；Σ 不得超过计划量 |
| `lines[].batch_id` | integer | 批次管理时是 | 必须与 `warehouse_task.batch_id` 一致（`TASK_BATCH_MISMATCH`） |
| `lines[].serial_nos` | array | 序列号管理时是 | 元素为 `serial_no` 或序列号 `id`；**长度必须等于该行 `qty`** |
| `exception` | object | 否 | 见 §3.3；数量不足/异常时使用 |
| `transaction_date` | datetime | 否 | 缺省为服务端当前时间 |

### 3.2 按 `result_profile` 追加

| result_profile | 追加字段 | 说明 |
|---|---|---|
| `none`（含移动类） | — | 移动类靠 `warehouse_task` 快照；有 HU 时按 HU 内容展开 |
| `count_variance` | `lines[].snapshot_qty`、`lines[].location_id/item_id/uom_id/batch_id/stock_status` | 回写 `inventory_count_lines.counted_qty`，差异过 `ADJ_INCREASE/ADJ_DECREASE` |
| `measurement` | `measurements[]`，每项 `item_id` + `measuring_point_id` 或 `characteristic_id`，值用 `value_num/value_text` | 写 `measurement_record`；`inspection_line` 采集必须提供读数 |
| `acceptance_result` | `conclusion`（必填）、`note` | 结论写被验收单据（当前 `equipment_installation`） |
| `operation_qty`（VAS） | `inventory_effect` + `lines[].from_item_id/to_item_id/from_qty/to_qty` | `none` = 只留结果行；否则按 effect 过账 |
| 状态变更（P2） | `to_stock_status`、`from_stock_status` | `STS_OUT / STS_IN` 对；P1 不启用 |
| `service_result` | 任务 `doc_ref_type='work_order_operation'` 且 `doc_ref_id` 非空；`lines[]` 给备件 `item_id/qty` | 备件只出账（`ISSUE_TO_WO`），0 WT、0 MOVE |

### 3.3 异常对象

| 字段 | 必填 | 说明 |
|---|---|---|
| `type` | 是 | `short_pick / damage / wrong_item / empty_location / qty_mismatch / hu_mismatch / other` |
| `resolution` | 是 | 必须命中 `EXCEPTION_MATRIX[type]`，否则 `TASK_EXCEPTION_MATRIX_INVALID` |
| `note` | 否 | 现场说明 |
| `case_id` | 条件 | 仅 `resolution='escalate_case'` 使用；缺省由服务端取号开案，已有案号则校验归属 |

异常本身不写账：`expected_qty / actual_qty` 只是诊断快照；数量后果由任务自身事务承担（短拣的分支见 AC-04）。

## 4. 冲销载荷

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `reason` | string | 否 | 冲销原因，写入冲销事务备注 |
| `transaction_date` | datetime | 否 | 缺省服务端当前时间 |
| `event_keys` | array | 否 | 只冲指定确认事件；缺省冲该任务全部未冲销事件 |

同一事件二次冲销返回 `TASK_REVERSAL_DUPLICATE`；没有可冲事务返回 `TASK_REVERSAL_EMPTY`。

## 5. 扫码顺序（客户端动作 ↔ 服务端校验）

客户端按下列顺序采集，前一步不通过不得进入下一步；服务端逐项复核，客户端校验仅为体验优化。

| 步骤 | 扫码/输入 | 服务端权威校验 |
|---|---|---|
| 1 | 任务码 → `task_id` | 任务存在、状态 ∈ `ready/claimed/in_progress` |
| 2 | 源库位码 | 与 `warehouse_task.from_location_id` 一致；不一致按 `empty_location` 等异常处置，**不得换库位硬确认** |
| 3 | 物料码 + 批次码 | 物料与任务一致；`batch_tracked=true` 必须有 `batch_id`，且等于快照（EX-05 / EX-15） |
| 4 | HU 码（如需整箱搬） | EX-06：HU 组织与任务一致、内容与 `item/batch` 一致；整 HU 搬，部分取出须**先拆 HU** |
| 5 | 序列号逐个扫 | 数量 = 本行 `qty`；`usage_status ∈ in_stores/issued`；`current_location_id` = 源库位 |
| 6 | 数量录入/称重 | Σ(已确认 + 本次) ≤ 计划量 |
| 7 | 提交确认 | 生成/复用 `client_token` 提交；成功返回投影 |

**EX-15 口径**：第 2–5 步发现的任何不一致都**不允许**通过载荷改写快照（数量/批次/状态），只能走 `exception` 处置或走任务失败/重做。

## 6. 幂等与重放

- `client_token` 直接作为 `source_event_key`；分录唯一键 `(source_event_key, source_line_id)`。
- 重放判定在**开关、状态、数量校验之前**：同一 `client_token` 再次提交，返回首次结果投影并带 `idempotent_replay=true`，不新增分录。
  - 因此离线补传不受「后续全局/按仓停用」「任务已 done」影响。
- 同一 token 携带不同载荷：仍按首次结果返回，**不覆盖**首次事实；客户端要表达新事实必须换 token。
- 响应字段：`task_status`、`confirmed_qty`、`remaining_qty`、`transaction_ids`、`exception_ids`、`reversal_ids`（重放时后三者空数组）。

## 7. 离线队列

| 项 | 约定 |
|---|---|
| Token 生成 | 设备 UUID + 本地单调计数 + 任务 id 摘要；离线持久化，App 重启不变 |
| 提交粒度 | 一次确认 = 一个 token = 一个原子事务；**不做部分行提交** |
| 失败重试 | 网络/超时用**原 token** 指数退避重试；服务端按 token 去重，重复提交无副作用 |
| 成功判定 | HTTP 2xx；或响应 `idempotent_replay=true` |
| 提交顺序 | 同一任务多个 token 按采集顺序串行；不同任务可并行 |
| 业务拒绝 | `TASK_QTY_EXCEEDED` / `TASK_STATUS_INVALID` / 异常矩阵不合法 → 进人工队列，**不自动改数量重试** |
| 本地保留 | 服务端确认后保留 7 天用于审计/补证 |

## 8. 错误码与客户端处置

| 错误码 | 含义 | 客户端动作 |
|---|---|---|
| `TASK_TOKEN_REQUIRED` | 缺 `client_token` | 生成 token 后重试 |
| `TASK_LINE_REQUIRED` | 无确认行 | 至少提交一行 |
| `TASK_LINE_INVALID` | 行缺 `seq` 或 `qty<=0` | 修正行数据 |
| `TASK_QTY_EXCEEDED` | 超计划量 | 人工核对，不自动改量 |
| `TASK_STATUS_INVALID` | 任务状态不可确认 | 刷新任务 |
| `TASK_SERIAL_MISMATCH` | 序列号数量 ≠ 数量 | 补扫/删扫 |
| `TASK_SERIAL_NOT_FOUND` | 序列号不在主档/组织 | 重扫或转异常 |
| `TASK_SERIAL_STATUS_INVALID` | 序列号状态不可移动 | 转异常 |
| `TASK_SERIAL_LOCATION_MISMATCH` | 序列号不在源库位 | 重扫或转异常 |
| `TASK_BATCH_MISMATCH` | 确认批次 ≠ 快照 | 按快照重扫；不可改快照 |
| `TASK_HU_CONTENT_MISMATCH` | HU 内容合计 ≠ 确认量 | 整 HU 搬，或先拆 HU |
| `TASK_FEATURE_DISABLED` | 作业层全局关闭 | 隐藏/禁用入口 |
| `TASK_ORG_FEATURE_DISABLED` | 该仓未启用作业层 | 隐藏/禁用入口 |
| `TASK_USE_PRODUCTION_REPORTING` | 生产工序任务 | 跳转生产报工页 |
| `INV_POSTING_DISABLED` | 库存过账总开关关闭 | 提示联系管理员 |

## 9. 与 EX-05 / EX-06 / EX-15 对齐

| 规则 | 原文 | 本契约落点 |
|---|---|---|
| EX-05 | `batch_tracked=true` 时必须给 `batch_id` | §5 步骤 3；缺失或与快照不一致即拒 |
| EX-06 | HU 组织一致、内容与 `item/batch` 一致 | §5 步骤 4；`TASK_HU_CONTENT_MISMATCH` / `TASK_HU_CONTENT_UOM_MISMATCH` |
| EX-15 | 快照字段创建后禁止修改 | §1-4 与 §5 末；载荷不能改 `qty/batch_id/stock_status`，差异走异常 |

## 10. 范围外

打印/标签模板、扫码事件推送、扫码枪硬件协议、P2 `STS_*` 状态变更与 `transport_handover` 交接载荷：均不在本页，登记为 P3 / P2 独立事项。

## 11. 验收

1. 服务端用例覆盖：token 必填、行必填、重放幂等、按仓门禁、序列号/批次/HU 校验（`test_work_execution_service.py`）。
2. 前端/移动端按本文件字段名与错误码实现；字段变更先改本文件再改服务，禁止两端各自扩字段。
3. 离线队列用例：同一 token 断网重试 N 次，服务端分录数不变。
