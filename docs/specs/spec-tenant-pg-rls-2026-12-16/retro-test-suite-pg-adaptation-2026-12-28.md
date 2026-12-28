# 测试套件 PG 适配复盘（2026-12-28）

> 状态：已完成
> 日期：2026-12-28
> 关联文档：
> - [全量测试套件 PG 适配改造清单（基础设施 → 写法 → 套件）](./plan-full-suite-pg-adaptation-2026-12-18.md)（执行真源，§11 批记录 / §12 变更记录）
> - [P2 待办池剩余 58 文件交接单](./handover-p2-remaining-pool-2026-12-28.md)
> - [Spec：PostgreSQL + RLS FORCE 迁移与租户护栏收敛（路线 B）](./spec.md)

## 1. 复盘目标与判定口径

目标：回答「额外支持 PG 的测试用例适配整体做到哪一步、质量如何、下一步做什么」。

判定口径（唯一真源：`meta/core/db_backends.py`）：

- **文件级**：`meta/tests/**/test_*.py` 共 **1854** 个。
- **纳入白名单**：文件登记在 `TEST_READY_FILES['pg']`，表示 SQLite 基线绿且 PG 侧全绿（或其中 SQLite 专有用例已逐条登记 skip）。
- **SQLITE_ONLY_TESTS**：用例级登记（`test` / `reason` / `removal_phase`），PG 下显式 skip，记录技术债去向。
- **SQLITE_ONLY_SCAFFOLDS**：脚手架级登记（18 条），旧 SQLite 专用脚手架按 D-3 显式拒绝。
- **豁免前缀**：`e2e` / `performance` / `bo_action` 等不在双后端口径内的目录。

## 2. 成果数字（截至批 122，commit `ce8dcdd`）

| 指标 | 数值 | 说明 |
|---|---|---|
| 测试文件总数 | 1854 | `meta/tests/**/test_*.py` |
| PG 白名单（`TEST_READY_FILES['pg']`） | **1741** | 覆盖率 93.9%；其中 487 文件含局部 sqlite-only 用例，10 个属豁免前缀 |
| `SQLITE_ONLY_TESTS` | **2449** | 用例级登记（含迁移/文件直连/开发库依赖等） |
| `SQLITE_ONLY_SCAFFOLDS` | 18 | 脚手架级拒绝 |
| 仅 sqlite-only 文件（整文件登记） | 26 | 文件级不在白名单，PG 侧全部 skip |
| 豁免前缀文件 | 33 | e2e/performance/bo_action 减去已入白名单 10 个 |
| 待办池剩余 | 54 | 53 个已复判 ★（归因剔除）+ `test_db_support.py`（helper，非测试用例） |

批 119 → 批 122 增量：`TEST_READY_FILES['pg']` 1736 → **1741**（+5 文件），`SQLITE_ONLY_TESTS` 2446 → **2449**（+3 条）。

## 3. 四条主线

1. **PG 侧基础设施**：`PostgreSQLAdapter`（布尔 0/1 改写、参数类型归一、`information_schema` 元数据缓存与失效、JSONB/文本兼容）、租户严格守卫、PG 参考种子 `pg_reference_seed.json` + `--check` 漂移自检、克隆窗口 `statement_timeout` 放宽、schema 双基线（`generated_schema.sql` / `generated_schema_pg.sql`）。
2. **测试写法改造**：`make_ds` 后端无关化、替身补齐 `tenant_id` / `dialect` / `information_schema` 分支、`P2_NO_SESSION_TENANT` 模块级 opt-out、`system_scope` / `tenant_scope` 夹具、JSONB 返回值归一文本、日期断言 `[:10]` 归一。
3. **批量纳白**：按目录/文件池分批「SQLite 基线 → PG 试跑 → 双绿登记」；平台期后转入待办池复判（批 116–122），对剩余文件做测试侧漂移修复或归因剔除。
4. **登记与门禁**：`lint_tests.py --sqlite-patterns`（含 `unregistered-new-test` 新门禁）、pre-commit 校验、`gen_pg_reference_seed.py --check`、CI `backend-pg`（5 个核心租户/契约文件）与 `backend-pg-strict` 观察 job。

## 4. 踩坑与教训

- **布尔列同名冲突（批 109 / 115 / 122）**：`is_active` 等列在不同表里既有 BOOLEAN 又有 INTEGER。全局「同名非布尔即剔除」会屏蔽 boolean 表的改写，于是引入按 SQL 引用表的表级判定；但表级判定此前只 `add` 不 `discard`，且 `_pg_table_types` 会把过期快照中的缺表缓存成 `{}`（表克隆走管理连接直连，不经过 `adapter.execute` 的 DDL 失效），最终导致批 122 `doc_flow_lookup.is_active`（INTEGER）被改写为 `= FALSE` 报 `integer = boolean`。本次已修（见 §6）。
- **租户守卫方言别名（本次修）**：`_probe_column_exists` 只认 `postgresql` / `pg`，`dialect='postgres'` 会回退 SQLite `PRAGMA`，在 PG 连接上直接报错。
- **会话种子与无上下文用例（批 84）**：`P2_SESSION_SEED=1` 会预绑定 `tenant_scope(1)`，无租户上下文用例需模块级 `P2_NO_SESSION_TENANT` 显式退出。
- **超时与冷 seed（批 108）**：`.platform_seed_cache` 冷启动可触发 600s 卡死守卫；长超时复判需单文件独跑，避免并发放大。
- **陈旧候选（批 102 / 116+）**：跨会话删除/迁移会造成候选文件消失，复判前先做存在性核查；工具类脚本型测试（直连 dev 库 / 依赖开发数据）归因剔除，不硬改。
- **测试入口纪律**：统一 `scripts/test_entry.py`，先 `mkdir -p test_temp`；`--json` 传入的文件名会再拼 `test_temp/` 前缀；SQLite 与 PG 环境变量集合不同，跑前务必清理对方残留变量。

## 5. 遗留风险与 Backlog

| 优先级 | 项 | 说明 |
|---|---|---|
| P0（本次已执行） | 布尔改写表级 `discard` + 过期 schema 快照刷新 | 生产侧 `meta/core/sql_adapters.py`，附契约单测 |
| P0（本次已执行） | 租户守卫 `'postgres'` 方言别名 | 生产侧 `meta/core/tenant_sql_guard.py`，附单测 |
| P1 | 51 个 ★ 文件定性 | 已复判但均归因剔除（evaluation_plan 漂移 / schema 元模型漂移 / ON CONFLICT 不兼容 / 守卫分层漂移 / 开发库数据依赖 / 缺失脚本）；建议逐类开专项或正式标注「不纳入 PG 口径」，避免长期挂在待办池 |
| P1 | `SQLITE_ONLY_TESTS` 2449 条债治理 | 按 `removal_phase` 聚合（迁移直连 / 文件系统模板库 / `:memory:` 手写 DDL / 开发库依赖），分批转 `make_ds` 或随对应模块退役 |
| P2 | CI 扩面 | `backend-pg` 目前仅跑 5 个核心文件；白名单 1741 文件未在 CI 常态回归，建议按目录抽样或夜间全量 |
| P2 | 批 122 `doc_flow_lookup` 测试侧绕回 | 生产修复落地后，可将 `test_rule_package_delivery_service.py` 中「查列值判定」恢复为原 `is_active = 0` 断言（需在 PG 终验通过后） |
| P3 | 复用测试替身漂移清理 | `test_db_support.py::_AdapterCompatConnection._pg_bool_column_names` 仍为独立全局实现（无表级判定），后续按需收敛到 adapter 单点 |

## 6. 本次执行记录（2026-12-28）

### 6.1 生产侧修复

1. `meta/core/sql_adapters.py::_pg_bool_columns_for_sql`：表级判定由「只增」改为「按引用表真实列类型增删」——已知全布尔列 `add`，已知非布尔列 `discard`，避免过期全局集合或同名 boolean 列误改写 INTEGER 列。
2. `meta/core/sql_adapters.py::_pg_table_types`：元数据快照缺表时（克隆走管理连接直连，不触发 `adapter.execute` 的 DDL 失效）失效 `_schema_meta_cache` / `_pg_col_types_cache` / `_bool_col_names` 并重载一次；新增重入保护 `_pg_meta_refreshing`。
3. `meta/core/tenant_sql_guard.py::_probe_column_exists`：方言判定补 `'postgres'` 别名，统一走 `information_schema.columns`。

### 6.2 测试与验证

- 新增契约单测：
  - `meta/tests/service/sql/test_pg_adapter_dialect.py`：表级非布尔列剔除、过期快照刷新且二次命中缓存。
  - `meta/tests/service/tenant/test_tenant_guard_strict.py`：`dialect='postgres'` 走 `information_schema`。
- 顺带修复同文件既有测试漂移：两处「避免布尔探针插入执行序列」由失效属性 `_bool_col_names` 改为 `_schema_meta_cache = {'_bool_col_names': set()}`；两处参数断言对齐 `_stringify_int_params`（整型参数转字符串）。
- 验证结果：
  - `lint_tests.py --changed --baseline meta/tests/lint_baseline.json --fail-on medium --sqlite-patterns`：high=0 / medium=0 / low=0，门禁通过。
  - SQLite 基线：`test_pg_adapter_dialect.py` + `test_tenant_guard_strict.py` **41 passed**。
  - PG 终验：同两文件 **41 passed**（`meta_test`，`P2_SESSION_SEED=1`）。

## 7. 结论

PG 适配在文件级已覆盖 93.9%（1741/1854），剩余项均已定性或登记为显式技术债；本次修复了两处生产侧隐患（布尔改写表级判定/元数据过期、租户守卫方言别名）并补齐契约单测。后续工作重心从「批量纳白」转向「债治理与 CI 扩面」。
