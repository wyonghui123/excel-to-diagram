# 租户隔离加固 P0（2026-12-15）

> 范围：仅 **P0（防复发 + 跨租户负向回归）**：
> 1) 给静态护栏补上 `%s` 动态表名 / JOIN 租户表 / 直连 `sqlite3.connect` 三条盲区棘轮；
> 2) 为本轮三次审计修复的核心服务补跨租户负向回归测试。
>
> 不在本轮：899 处存量 `%s` / 143 处存量 JOIN 全面改写、`TENANT_SQL_REWRITE=enforce`
> 灰度、PostgreSQL RLS 迁移、按调用点粒度重写主护栏。
> 依据：`docs/specs/spec-tenant-model-2026-11-17/spec.md`、2026-12-15 三轮租户审计结论。

---

## 1. 背景与量化现状（2026-12-15 三次审计）

- 已修复：`25a6459f`（招聘/Offer/零售守卫/日结/知识库/客服/UOM/完工/发运/履约/编号/审批等裸 SQL）、
  `8ac20ba6`（二次检查漏网 + pre-push 护栏 hook 修正）、`39eed154`（三次检查：工单取消更新 schedule、取号动态类型表）。
- 现状（审计脚本实测，函数级 guard 口径）：
  - `%s` / 动态表名裸 SQL：约 899 处 / 135 文件（热点：`handling_unit_service`、`serial_number_service`、`work_order_service`、`inventory_reservation_service`）；
  - JOIN 租户表未带租户谓词：约 143 处 / 74 文件（热点：`subcontract_service`、`work_execution_service`、`hu_consistency_service`）；
  - 业务层直连 `sqlite3.connect`：9 文件（HCM/一致性核对等）；
  - 主护栏 `test_tenant_paths_all.py` 的三类口径只覆盖字面量 `FROM <表>`、`FROM {..}`、写语句；
    不识别 `FROM %s` / `JOIN <租户表>`，且按「整个函数是否出现 guard」跳过。

行业结论：本仓库为 SQLite 单库 Pool 模型，SQLite 无原生 RLS；外部行业（PostgreSQL FORCE RLS、
SQLAlchemy `with_loader_criteria`、Hibernate `@TenantId`、OWASP 跨租户边界测试）共同要求
「**新增代码零容忍 + 存量棘轮只降不升 + CI 跨租户负向用例**」。本轮先落地这三道闸门，不贸然
一次性 rebbaseline 全量存量（避免测试基线失真与业务回归风险）。

---

## 2. 统一契约

| 约定 | 取值 |
|---|---|
| 业务读写入口 | `meta.core.tenant_sql_guard.tenant_scoped_query / tenant_scoped_execute`（`mode='enforce'`） |
| 默认上下文 | `meta.core.tenant_context.current_tenant_id()`（测试用 `tenant_scope(n)` 切换） |
| 平台表 | `tenancy.is_tenant_scoped(table) == False`（`type_definitions` / `menus` / 属性域等） |
| 跨租户读取语义 | 表现为不存在（返回 `None` / `[]` / 抛 `DN_NOT_FOUND` 等既有错误），不新增错误码 |
| 棘轮口径 | 任意文件计数不得高于基线；**新文件必须为 0**；刷新只能调低（显式环境变量开启） |
| 防护层级 | 本轮仅加静态护栏 + 服务层负向回归；不改业务行为、不改现有运行开关（仍 `shadow`） |

---

## 3. A. 静态盲区护栏（新增 `meta/tests/service/tenant/test_tenant_blindspots.py`）

独立测试文件 + 独立基线 `tenant_blindspot_baseline.json`，不修改现有
`test_tenant_paths_all.py` 的账本/快照结构，避免触发全量 rebaseline。

### A1 `%s` 动态表名（`pct_dynamic`）

- 扫描范围与主护栏一致：`meta/` 下生产目录（排除 tests / migrations / scripts / dev / backups / generated / test_temp）。
- 识别：字符串常量 / f-string 伪 SQL 含 SQL 关键字、同一串**无 `tenant_id`**、且匹配
  `\b(?:FROM|JOIN|INTO|UPDATE|DELETE\s+FROM)\s+(?:%s|%\([^)]+\)s)\b`。
- 跳过：docstring；字符串所在行位于「已治理函数」内（函数满足主护栏 `_function_uses_guard` 口径：
  调用 `tenant_scoped_query/execute`、名字含 `scoped`/tenant 守卫帮助函数，或 `_rows/_one/_fetch/_fetch_first/_query/_execute`
  且实参为 `*_table` / `table`）。
- 已知合法平台动态表（如 `shipment_service` 查 `type_definitions`）计入初始基线，不新增豁免，
  后续只能下降。

### A2 JOIN 租户表未带租户谓词（`join_tenant`）

- 识别：SQL 字符串含 `JOIN <table>`，`tenancy.is_tenant_scoped(table)` 为真，同一串无 `tenant_id`，
  且不在已治理函数内。
- 跳过：平台表 / 系统表（`sqlite_master` 等）；docstring。

### A3 直连 `sqlite3.connect` 文件棘轮（`native_sqlite_files`）

- 统计 `meta/services` + `meta/api` 中出现 `sqlite3.connect(`（或 `from sqlite3 import connect` + `connect(`）
  的文件；记录基线文件集合。
- 断言 `current_files <= baseline_files`：不允许新增直连文件；旧文件可从基线移除（棘轮只降）。
- 目的：防止新业务服务绕过 `DataSource` / 租户改写器。

### A4 基线文件与刷新

- 文件：`meta/tests/service/tenant/tenant_blindspot_baseline.json`
  结构：`{"_note", "files": {rel: {"pct_dynamic": n, "join_tenant": n}}, "native_sqlite_files": [...]}`。
- 首跑基线（2026-12-15）：`pct_dynamic` 893 处、`join_tenant` 183 处（函数级 guard 口径，含 `meta_other`）、
  `native_sqlite_files` 9 个文件；后续只降不升。
- 刷新入口：`TENANT_BLINDSPOT_UPDATE=1 python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_blindspots.py`
  - 仅允许计数下降 / 平台表清理；新文件有违规时**拒绝写入基线**并失败；
  - 未设置环境变量时跳过刷新用例（防空跑改基线）。
- 验收：
  1. 当前基线下测试通过；
  2. 在任意新文件新增 `self.ds.query('SELECT * FROM %s WHERE id = ?' % table, ...)` 失败；
  3. 新增字面量 `JOIN sales_orders` 且无 tenant 谓词失败；
  4. 新增 `sqlite3.connect(` 的服务文件失败。

---

## 4. B. 跨租户负向回归测试（新增 `meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py`）

仿照 `test_tenant_core_all.py` 的 `tmp_path` + `get_data_source('sqlite', ...)` + `tenant_scope` 模式，
建最小表结构，验证 A 租户看不到/改不到 B 租户数据（OWASP Cross-Tenant Boundary Test）：

| # | 服务 / 方法 | 场景（租户 1 视角） | 租户 2 视角 |
|---|---|---|---|
| B1 | `DocumentNumberService._resolve_sequence_by_code` / `_resolve_sequence_id` | 看不到租户 2 的 `number_sequences`；`contract_types` 动态表按 id 查不到租户 2 行 → `None` | 正确命中本租户序列/类型 |
| B2 | `ShipmentService._load_order` / `_require_header` | 读租户 2 的 `sales_orders` / `sales_out` 交货单 → `None` / `DN_NOT_FOUND` | 正常返回 |
| B3 | `FulfillmentOrchestrationService._load_order` / `_load_lines` | 读租户 2 的履约单/行 → 抛 `ORDER_NOT_FOUND` / `[]` | 正常返回 |
| B4 | `WorkOrderClosureService._pending_tasks` / `_open_permits` / `_open_reservations` | 忽略租户 2 的未清任务/许可/预留 | 正确视为未清 |
| B5 | `StoreDayCloseService._task_id`（`_optional_scoped_rows` 带 table） | 看不到租户 2 的任务行 → `None` | 正常返回 id |

说明：使用真实 `SQLiteAdapter` + `tenant_scoped_*` 改写，验证的是运行期隔离而非桩断言；
不覆盖全局巡检例外（`delivery/transit.py` 等已在主护栏 ALLOWLIST 中登记）。

验收：上述 5 组用例在本轮提交后 `python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py` 全绿；
任一已修复服务退回裸 `self.ds.query`（不走 guard）时，租户 1 用例应失败。

---

## 5. 不在本轮 / 后续路线

- **P1（下一阶段）**
  - 主护栏按**调用点**粒度收口（消除「函数内任一 guard 掩盖其余裸 SQL」）；同步处理误报后一次性 rebaseline；
  - 清理 `handling_unit_service` / `serial_number_service` / `work_order_service` / `inventory_reservation_service` 热点 `%s` 查询；
  - 校验 HCM 直连 `conn` 路径（考勤/薪酬/缺勤/计件）的 SQL 必须带显式 `tenant_id`，并在 CI 加静态规则；
  - 为 top API 增加跨租户 HTTP 层用例（404 语义）。
- **P2（长期）**
  - 全量 `TENANT_SQL_REWRITE=enforce` → `TENANT_REQUIRE_CONTEXT=1` 灰度清单与上下文传播；
  - 评估 PostgreSQL `FORCE ROW LEVEL SECURITY` 作为数据库层硬边界；
  - `delivery_transit_reconcile_service._ensure_diff_task` 去除 `tenant_id=1` 硬编码，全局任务统一「系统角色 + 显式豁免」。

---

## 6. 验证

```powershell
python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_blindspots.py
python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py
python d:\filework\test.py --file meta/tests/service/tenant/test_tenant_paths_all.py
```

> 回归：相关服务既有测试（document/shipment/fulfillment/work_order/store_day_close）保持通过。
