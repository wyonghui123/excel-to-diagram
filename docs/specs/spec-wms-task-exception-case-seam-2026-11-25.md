# Spec — WMS 作业层 B4：异常升级与案接缝

> 任务来源：`tasks-wms-work-execution-2026-11-25.md` §4 B4（第 228 行）
> 上游规格：`spec-wms-work-execution-impl-2026-11-23.md` §2.3 / §SOT-E16 / EX-19–22 / AC-13–15
> 状态：待批准（批准后按 `tasks-wms-task-exception-case-seam-2026-11-25.md` 执行）

---

## 1. 目标

把 `task_exception` 与平台 `case` 接起来，做到：

1. **AC-13**：现场可闭环的异常（reallocate / adjust / reserve_release / return_to_stock / manual_review）只落异常行，**不建案**。
2. **AC-14**：`escalate_case` 时异常与案**双向互指**；案内处置动作执行**只过账一次**，过账事务 `source_doc_type='case_action'`、`source_doc_id=case_action.id`（EX-22）。
3. **AC-15 / EX-21**：同一异常重复升级 / 同一来源存在未关闭案时**复用**，不产生第二个未关闭案。
4. **EX-19 / EX-20**：`resolution='escalate_case'` ⇔ `case_id` 非空且状态 `escalated`；开案必须走 `CaseService`，来源必须是 `source_object_type='task_exception'` + `source_object_id=异常 id`，且案类型 `source_object_types` 含 `task_exception`。

## 2. 现状（已核实）

| 事实 | 位置 |
|---|---|
| `task_exceptions` 已有 `case_id / status(open/escalated/resolved/cancelled) / resolution` | `meta/schemas/task_exception.yaml` |
| 7×6 处置矩阵、`escalate_case` 必须带 `case_id`、`case_id` 全表唯一 | `meta/services/work_execution_service.py` `_write_exception` |
| `open_case` 事务内禁止取号，必须先 `next_case_no()` 再传 `case_no` | `meta/services/case_service.py` L469–478 |
| `execute_action` 对 `status='executed'` 直接返回（天然幂等） | `meta/services/case_service.py` L992–1006 |
| `quality_case_executors` 按 `case_type_code` 注册 no-op 处置执行器 | `meta/services/quality_case_executors.py` |
| 质量检验已有「预取号 → 事务内 open_case(commit=False)」范式 | `meta/services/quality_inspection_service.py` L772–822 |
| 现最大迁移 `v373` | `meta/migrations/` |

## 3. 设计决策

### 3.1 新案类型（迁移 v374）

新增 `meta/migrations/v374__wms_task_exception_case_type.py`，幂等种一行 `case_types`：

| 列 | 值 |
|---|---|
| `code` | `WMS_TASK_EXCEPTION` |
| `name` | 作业异常 |
| `domain` | `quality` |
| `source_object_types` | `["task_exception"]` |
| `default_severity` | `major` |
| `stages` | `["triage","disposition","verification"]` |
| `allowed_action_codes` | `["use_as_is","rework","scrap","return","pending_mrb","adjust_qty"]` |
| `number_sequence_id` | 按 `code='CASE_NO'` 查 id（不写死） |
| `liability_mode` | `none` |
| `close_requires_verification` | `1` |
| `close_evidence_required` | `1` |

- 前 5 个动作码复用 `quality_case_executors`（no-op 处置留痕）。
- `adjust_qty` 是唯一**过账动作**（AC-14 的「一次过账」）。
- 迁移提供可复用函数 `seed_case_type(conn) -> bool`（测试夹具直接调用，不依赖真实 DB 迁移）、`verify(db_path)`、`rollback(db_path)`；rollback 在 `cases` 引用该类型时拒绝。
- **不新增表/列**，不改 `generated_schema.sql` 与 `.schema_version.json`，schema_lint 保持 0 违规。

### 3.2 执行器注册

1. `meta/services/quality_case_executors.py`：`ensure_registered(case_type_code=CASE_TYPE_CODE)` 参数化，`_registered` 改为按类型集合；对外行为不变（默认仍注册 `QUALITY`）。
2. 新增 `meta/services/case_executors/task_exception.py`：
   - `CASE_TYPE_CODE = 'WMS_TASK_EXCEPTION'`
   - `register_task_exception_executors()`：调用 `quality_case_executors.ensure_registered('WMS_TASK_EXCEPTION')` 后注册 `adjust_qty`。
   - `_AdjustQtyExecutor`（`action_code='adjust_qty'`，`qty_mode='required'`）：
     - `validate`：案来源必须是 `task_exception`；能定位异常行与任务；`expected_qty/actual_qty` 均非空。
     - `execute`：`delta = actual - expected`；`|delta| < 1e-9` → 0 过账并返回 executed；否则按符号选 `ADJ_INCREASE`（actual>expected）/`ADJ_DECREASE`（actual<expected），数量 `abs(delta)`。
     - 过账走 `InventoryPostingService.post(entries, source)`，`source={'source_doc_type':'case_action','source_doc_id':action.id,'source_event_key':'case_action:<action_id>'}`（EX-22 + 幂等）；条目取 `warehouse_tasks` 的 `from_location_id/item_id/uom_id/batch_id/stock_status` 与库位所属 `org_id`。
     - **不改** `cases/case_lines/case_actions` 状态（状态由 `CaseService` 独占）。
3. `CaseService._ensure_domain_executors()` 追加 `task_exception.register_task_exception_executors()`，保证 lint L12 与 `execute_action` 可用。

### 3.3 `WorkExecutionService` 接缝

`confirm_task`（公共入口）在**事务外**预取号：当 `payload.exception.resolution == 'escalate_case'` 且未带 `case_id` 时，调用 `CaseService(ds).next_case_no('WMS_TASK_EXCEPTION')`，把 `case_no` 传入 `_confirm_task`。

`_write_exception` 调整为「先插异常行（open/resolved），escalate 再升级」：

1. 矩阵校验、`case_id` 唯一校验保持不变（错误码不变）。
2. 插入时 `case_id` 先置空、`status='open'`（非升级）/`'open'`→升级后再 `escalated`。
3. `resolution == 'escalate_case'` → `_escalate_exception(exception_id, case_id=None, case_no=..., actor=...)`：
   - 若显式给 `case_id`：校验案存在、`case_type_code='WMS_TASK_EXCEPTION'`、`source_object_type='task_exception'`、`source_object_id == str(exception_id)`；不符 → `TASK_EXCEPTION_CASE_MISMATCH`（EX-19/20）。
   - 未给 `case_id`：先按 `(source_object_type='task_exception', source_object_id=str(exception_id), case_type_code='WMS_TASK_EXCEPTION', status<>'cancelled')` 查未关闭案，命中则复用（AC-15/EX-21）；否则 `case_service.open_case({...}, actor, commit=False)`（EX-20）。
   - 回写 `task_exceptions.case_id / status='escalated' / resolution='escalate_case' / resolved_by / resolved_at`。
4. 新增公共方法 `escalate_exception(exception_id, payload=None, actor=None)`：事务外预取号 + 事务内升级，供「先落 open 异常、后单独升级」路径；重复调用复用同案（AC-15）。
5. 非升级处置保持原逻辑：`status='resolved'`，**0 个 case**（AC-13）。
6. `_apply_resolution` 只负责状态映射（escalate_case → blocked），不再假设 case 已存在。

**错误码**：沿用 `InventoryError`；新增 `TASK_EXCEPTION_CASE_MISMATCH`、`TASK_EXCEPTION_CASE_INVALID`（案不存在）、`TASK_EXCEPTION_STATUS_INVALID`（非 open 升级）。

### 3.4 测试

新增 `meta/tests/service/test_task_exception_case.py`；DML 全部放 `meta/tests/shared/work_execution_fixtures.py`（conftest 守卫禁止测试文件裸 SQL）：

- `build_task_exception_case_db()`：`build_non_move_db()` + `cases/case_lines/case_actions/case_links/case_types/number_sequences/event_outbox` + `v374.seed_case_type(conn)` + `CASE_NO` 序列。
- 用例：
  - `test_ac13_onsite_resolution_no_case`：short_pick + reallocate → 1 条 resolved 异常、`cases` 0 行。
  - `test_ac14_escalate_bidirectional_and_single_posting`：confirm 带 `exception{type:'short_pick',resolution:'escalate_case'}`（不传 case_id）→ 1 案，`案.source_object_id == str(异常.id)` 且 `异常.case_id == 案.id`、异常 `escalated`；propose→approve→execute `adjust_qty` → `inventory_transactions` 中 `source_doc_type='case_action' AND source_doc_id=action.id` 恰 1 条；再次 execute → 仍 1 条（EX-22）。
  - `test_ac15_repeat_escalate_reuses_case`：对同一异常调 `escalate_exception` 两次 → `cases` 仍 1 行，`case_id` 不变。
  - `test_ex19_case_id_must_match_source`：传别的案 `case_id` → `TASK_EXCEPTION_CASE_MISMATCH`。
  - `test_ex20_case_type_source_whitelist`：案类型 `source_object_types` 不含 `task_exception` → 开案被拒（`CASE_SOURCE_INVALID`）。
  - `test_ex21_open_case_reused`：预置同来源未关闭案 → 升级复用，不新建。
  - `test_ex22_case_action_posting_source`：过账事务来源类型/ID 断言（与 AC-14 同链路）。

## 4. 不做的事

- 不改 `task_exception.yaml` / 任何 schema（无需 schema_lint baseline 变更）。
- 不新增异常清单存储、不在案侧重复存异常列表（SOT-E16）。
- 不实现 P2 的短拣再分配细化、也不改动 A8 移动/冲销逻辑。
- 不手改生成物；不 commit 主工作树（由 PM 授权后按任务册记录提交）。

## 5. 验证步骤

1. `python d:\filework\test.py --file meta/tests/service/test_task_exception_case.py`
2. 回归：`python d:\filework\test.py --file meta/tests/service/test_non_move_execution.py`、`--file meta/tests/service/test_work_execution_service.py`
3. `python -m meta.tools.schema_lint` → 0 违规
4. 迁移自检：`python meta/migrations/v374__wms_task_exception_case_type.py --verify`（指向测试 DB 或开发库副本，不写生产）
5. 任务册 B4 行标记 ✅ + 证据（用例数与通过情况）
