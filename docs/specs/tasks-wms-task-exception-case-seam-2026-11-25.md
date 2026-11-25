# Tasks — WMS 作业层 B4：异常升级与案接缝

> 依据：`spec-wms-task-exception-case-seam-2026-11-25.md`
> 执行约束：测试唯一入口 `python d:\filework\test.py --file <path>`；测试文件禁止裸 DML（放 `meta/tests/shared/work_execution_fixtures.py`）；不手改生成物；不 commit 主工作树。

| ID | 任务 | 文件 / 函数 | 验收 |
|---|---|---|---|
| ✅ B4-1 | 新案类型迁移 v374 | 新建 `meta/migrations/v374__wms_task_exception_case_type.py`：`seed_case_type(conn)`、`migrate/verify/rollback`；种 `WMS_TASK_EXCEPTION`（`domain=quality`、`source_object_types=['task_exception']`、`allowed_action_codes` 6 值、`CASE_NO` 序列按 code 查） | 幂等重跑 `[SKIP]`；verify 校验 domain / 来源白名单 / 动作码 / 序列 |
| ✅ B4-2 | 处置执行器复用 + 过账执行器 | 改 `meta/services/quality_case_executors.py`：`ensure_registered(case_type_code=CASE_TYPE_CODE)` 参数化（`_registered` 按类型）；新建 `meta/services/case_executors/task_exception.py`：`register_task_exception_executors()` + `adjust_qty` 执行器（`ADJ_INCREASE/ADJ_DECREASE`，`source_doc_type='case_action'`、`source_event_key='case_action:<id>'`） | `adjust_qty` 重复 execute 只 1 条事务；0 差异 0 事务 |
| ✅ B4-3 | CaseService 注册接缝 | `meta/services/case_service.py` `_ensure_domain_executors()` 追加 `task_exception.register_task_exception_executors()` | lint L12 通过；`execute_action` 可取到 `adjust_qty` |
| ✅ B4-4 | 异常升级接缝 | `meta/services/work_execution_service.py`：`confirm_task` 事务外预取 `WMS_TASK_EXCEPTION` 案号；`_write_exception` 先插异常再升级；新增 `_escalate_exception()`（显式 case_id 校验 / 复用未关闭案 / `open_case(commit=False)` / 回写 case_id+escalated）；新增公共 `escalate_exception()` | AC-13 / AC-14 / AC-15；EX-19 / EX-20 / EX-21；错误码 `TASK_EXCEPTION_CASE_MISMATCH` / `TASK_EXCEPTION_CASE_INVALID` / `TASK_EXCEPTION_STATUS_INVALID` |
| ✅ B4-5 | 测试与夹具 | 改 `meta/tests/shared/work_execution_fixtures.py` 增 `build_task_exception_case_db()`；新建 `meta/tests/service/test_task_exception_case.py`（7 个用例，名带 AC/EX 编号） | 全绿（7 passed） |
| ✅ B4-6 | 回归与收尾 | 跑回归 + schema_lint；任务册 B4 行标 ✅ 并写证据 | 回归绿、0 违规 |

## 验证命令

```powershell
python d:\filework\test.py --file meta/tests/service/test_task_exception_case.py
python d:\filework\test.py --file meta/tests/service/test_non_move_execution.py
python d:\filework\test.py --file meta/tests/service/test_work_execution_service.py
python -m meta.tools.schema_lint
```

## 依赖顺序

`B4-1 → B4-2 → B4-3 → B4-4 → B4-5 → B4-6`

## 二次检查补充（已完成）

| ID | 补充项 | 落点 | 验证 |
|---|---|---|---|
| ✅ B4-7 | EX-23：WT 派工区必须与源/目标库位同仓 | `WorkExecutionService._assert_work_area_warehouse` / `_location_within`（确认入口，沿库位父链） | `test_ex23_work_area_cross_warehouse_rejected` / `..._same_warehouse_allowed` |
| ✅ B4-8 | A13：`wms_inspection` 确认必须有 inspection 回链 | `_confirm_inspection` 前置校验（`TASK_INSPECTION_REF_MISSING`） | `test_a13_inspection_missing_doc_ref_rejected` |
| ✅ B4-9 | EX-C1/C2：非升级处置不得携带 `case_id` | `_write_exception` 前置校验（`TASK_EXCEPTION_CASE_NOT_ALLOWED`） | `test_exc_case_id_only_for_escalation` |
| ✅ B4-10 | 执行器注册以注册表内容判重，`clear_registry()` 后可恢复 | `quality_case_executors.ensure_registered` / `task_exception.register_task_exception_executors` | `test_registry_recovered_after_clear` |
| ✅ B4-11 | A8 批次 / 序列号：移动确认写 `serial_transactions`（transfer_out/in）并改主档位置；冲销回退位置 + adjust 反向事件；散货行批次一致性校验 | `WorkExecutionService._assert_serials` / `_write_serial_moves` / `_reverse_serial_moves` / `_move_contents` | `test_a8_move_serial_ledger_and_location` / `..._serial_location_mismatch_rejected` / `..._serial_reversal_restores_location` / `..._batch_mismatch_rejected` |
| ✅ B4-12 | v374 已对开发库 `meta/architecture.db` 执行并 verify PASS；重跑 `[SKIP]` 幂等 | `python meta/migrations/v374__wms_task_exception_case_type.py` | `[NEW]` → `[SKIP]`，两次 verify PASS |

> 补充后 `test_task_exception_case.py` 16 passed；回归 non_move 14 / work_execution 18 / case_executors 10 / case_actions 12 / quality_inspection 19 / delivery_discrepancy 10 全绿；schema_lint 全绿。

## 待批准项

- 是否接受「复用 quality 处置动作 + 新增 `adjust_qty` 过账动作」作为 AC-14「一次过账」的落点。
- 是否接受 `close_requires_verification=1` / `close_evidence_required=1`（升级案关闭需验证与证据）。
