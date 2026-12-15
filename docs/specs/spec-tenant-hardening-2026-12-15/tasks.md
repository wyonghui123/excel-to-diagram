# 任务清单（2026-12-15）

> 执行顺序：A（静态盲区护栏）→ B（跨租户负向回归）→ 回归 → 提交。

## A. 静态盲区护栏
- [x] 新增 `meta/tests/service/tenant/test_tenant_blindspots.py`：`%s` 动态表名 / JOIN 租户表 / 直连 sqlite3 三项扫描
- [x] 生成基线 `meta/tests/service/tenant/tenant_blindspot_baseline.json`（首跑 bootstrap：pct_dynamic=893 / join_tenant=183 / native=9）
- [x] 验证棘轮：新文件违规被拒（`test_scanner_detects_blindspot_sql` 自检覆盖扫描器）
- [x] 运行 `python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_blindspots.py`（2 passed, 1 skipped）

## B. 跨租户负向回归
- [x] 新增 `meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py`
  - [x] B1 DocumentNumberService（number_sequences + contract_types）
  - [x] B2 ShipmentService（_load_order / _require_header）
  - [x] B3 FulfillmentOrchestrationService（_load_order / _load_lines）
  - [x] B4 WorkOrderClosureService（_pending_tasks / _open_operations / _open_permits / _open_materials / _open_reservations）
  - [x] B5 StoreDayCloseService（_task_id / _optional_scoped_rows）
  - [x] 防夹具误用断言：用例涉及的表均登记为租户表
- [x] 运行 `python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py`（6 passed）

## 回归与收尾
- [x] 回归 `test_tenant_paths_all.py`（16 passed, 1 skipped）
- [x] 回归相关服务既有测试（前两轮已跑：document / shipment / fulfillment / work_order / store_day_close 全绿）
- [x] 清理 `test_temp` 临时脚本
- [x] 显式 pathspec 提交（spec 文档 + 两个测试 + 基线 JSON）
