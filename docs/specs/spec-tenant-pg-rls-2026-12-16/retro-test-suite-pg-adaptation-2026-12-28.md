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

## 2. 成果数字（截至批 123，2026-12-29 复盘收尾）

> 口径说明：**登记口径** = `TEST_READY_FILES['pg']` 文件数 / 总数；**实跑口径** = 登记白名单扣除「整文件 `SQLITE_ONLY_TESTS`（与白名单重叠，PG 下整文件显式 skip）」后的实际执行文件数 / 总数。两者分母均给出「全量」与「在范围（扣除豁免前缀）」两组。

| 指标 | 数值 | 说明 |
|---|---|---|
| 测试文件总数 | 1866 | `meta/tests/**/test_*.py` |
| PG 白名单（`TEST_READY_FILES['pg']`） | **1753** | 登记口径 93.9%（1753/1866）、在范围 96.2%（1753/1823）；其中 367 文件含局部 sqlite-only 用例，10 个属豁免前缀 |
| 有效实跑文件（白名单 − 整文件 skip 重叠） | **1628** | 实跑口径 87.2%（1628/1866）、在范围 89.3%（1628/1823） |
| `SQLITE_ONLY_TESTS` | **1518** | 用例级登记（含迁移/文件直连/开发库依赖等）；批 125 回收 33 条 + 批 126 试点回收 33 条 + 批 127 回收 77 条 + 批 128 回收 24 条 + 批 129 回收 87 条 + 批 130 回收 72 条 + 批 131 回收 59 条 + 批 132 回收 40 条 + 批 133 回收 53 条 + 批 134 回收 48 条 + 批 135 回收 55 条 + 批 136 回收 54 条 + 批 137 回收 34 条 + 批 138 回收 43 条 + 批 139 回收 13 条 + 批 140 回收 7 条 + 批 141 回收 6 条 + 批 142 回收 4 条 + 批 143 回收 99 条 + 批 144 回收 43 条 + 145 回收 19 条 + 批 146 回收 3 条 + 批 147 回收 5 条 + 批 148 回收 8 条 + 批 149 回收 8 条 + 批 150 回收 4 条 + 批 151 回收 3 条 + 批 152 回收 2 条（2454 → 2421 → 2388 → 2311 → 2287 → 2200 → 2128 → 2069 → 2029 → 1976 → 1928 → 1873 → 1819 → 1785 → 1742 → 1729 → 1722 → 1716 → 1712 → 1613 → 1570 → 1551 → 1548 → 1543 → 1535 → 1527 → 1523 → 1520 → 1518）；整文件 128 条（其中 118 与白名单重叠） |
| `SQLITE_ONLY_SCAFFOLDS` | 18 | 脚手架级拒绝 |
| 仅 sqlite-only 文件（整文件登记、不在白名单） | 10 | 文件级不在白名单，PG 侧全部 skip |
| 豁免前缀文件 | 33 | e2e/performance/bo_action 共 43 个，减去已入白名单 10 个 |
| 待办池剩余 | 0 | 批 120–122 已清零；原 ★ 项归因剔除、`test_db_support.py` 为 helper 非测试文件 |

批 122 → 本次：大分支合入新增 12 个测试文件（6 个已在合入时登记）；本批补登记 6 个（5 个双后端可跑 + 1 个 `test_pricing_amount_wp3.py` 整文件 sqlite-only）。白名单 1741 → **1753**（+12），`SQLITE_ONLY_TESTS` 2449 → **2451**（+2），整文件登记 150 → 151，与白名单重叠 124 → 125。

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

> 2026-12-28 补充盘点（DB 中性化 + 新增测试合规）见 §8；正式要求已细化进 [spec.md](./spec.md) §3.10 #17–#23、§3.11.2、§3.12.1，本节不重复登记。

| 优先级 | 项 | 说明 |
|---|---|---|
| P0（本次已执行） | 布尔改写表级 `discard` + 过期 schema 快照刷新 | 生产侧 `meta/core/sql_adapters.py`，附契约单测 |
| P0（本次已执行） | 租户守卫 `'postgres'` 方言别名 | 生产侧 `meta/core/tenant_sql_guard.py`，附单测 |
| P1 | 51 个 ★ 文件定性 | 已复判但均归因剔除（evaluation_plan 漂移 / schema 元模型漂移 / ON CONFLICT 不兼容 / 守卫分层漂移 / 开发库数据依赖 / 缺失脚本）；建议逐类开专项或正式标注「不纳入 PG 口径」，避免长期挂在待办池 |
| P1 | `SQLITE_ONLY_TESTS` 2029 条债治理 | 按 `removal_phase` 聚合（迁移直连 / 文件系统模板库 / `:memory:` 手写 DDL / 开发库依赖），分批转 `make_ds` 或随对应模块退役；2026-12-29 批 125 回收 33 条、批 126 试点回收 33 条、批 127 回收 77 条、批 128 回收 24 条、2026-12-30 批 129 回收 87 条、批 130 回收 72 条、批 131 回收 59 条、批 132 回收 40 条、批 133 回收 53 条、批 134 回收 48 条、批 135 回收 55 条、批 136 回收 54 条、批 137 回收 34 条、批 138 回收 43 条（主线 2454 → 2421 → 2388 → 2311 → 2287 → 2200 → 2128 → 2069 → 2029 → 1976 → 1928 → 1873 → 1819 → 1785 → 1742），剩余见 §10 |
| P2 | CI 扩面 | `backend-pg` 目前仅跑 5 个核心文件；白名单 1753 文件未在 CI 常态回归，建议按目录抽样或夜间全量（`--sqlite-patterns` 已在 CI lint 全量/增量 job 启用，见 §9） |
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

PG 适配在文件级按两套口径报告：登记口径 93.9%（1753/1866，在范围 96.2%）；扣除 125 个整文件 sqlite-only 显式 skip 后，实跑口径 87.2%（1628/1866，在范围 89.3%）。剩余项均已定性或登记为显式技术债；本次修复了两处生产侧隐患（布尔改写表级判定/元数据过期、租户守卫方言别名）并补齐契约单测。后续工作重心从「批量纳白」转向「债治理与 CI 扩面」。

---

## 8. 补充：DB 中性化与新增测试合规缺口（2026-12-28）

> 方法：重读本复盘与 [plan §10](./plan-full-suite-pg-adaptation-2026-12-18.md)，对当前代码做静态盘点，并对照行业机制（Django DatabaseFeatures、SQLAlchemy/Alembic 方言一致性套件、sqlglot/sqlfluff、Testcontainers、CI service matrix）。**正式要求以 [spec.md](./spec.md) §3.10 #17–#23 / §3.11.2 / §3.12.1 为准**，本节仅保留盘点证据与优先级。

### 8.1 DB 中性化（接入新 DB 的效率）

| # | 缺口（证据） | 影响 | 补充方向 |
|---|---|---|---|
| G-1 | 存在两套 PG 方言实现：生产 `PostgreSQLAdapter` 与测试 `_AdapterCompatConnection`（约 500 行 PG 专属改写：布尔/日期归一、`PRAGMA`→`information_schema`、`sqlite_master` 兼容视图、`INSERT OR IGNORE`、触发器、DDL/索引/FK 改写） | 新 DB 需写第三套兼容层或重构；两套实现已发生漂移（本次只修了生产侧） | 抽共享方言兼容模块，生产适配器与测试兼容层共用；兼容层只保留 sqlite3 API 形状 |
| G-2 | 后端分派残留硬编码：`datasource.create_runtime_data_source` 的 `if backend == PG ... else sqlite`（未知后端静默降级）；`test_db_support._ds_redirect_hook` 直接 import `pg_test_provider`；`conftest.py` session seed 按 `!= BACKEND_PG` 判断；`MySQLAdapter` 有类无 profile/provider/迁移/CI | 新后端行为不可预测，需改散落核心代码 | `BackendSpec` 注册表统一绑定 adapter/provider/schema/migration/seed/readiness/CI；未知后端 fail-fast；契约测试遍历注册表 |
| G-3 | 迁移契约只认 PG：`migration_policy` 必需函数写死 `('migrate', 'migrate_pg')`；721 个 Python 迁移中 121 个有 `migrate_pg`，其余靠 PG 基线快照 | 新后端需重做基线快照，且后续迁移漏写钩子不会被策略发现 | 必需迁移函数集由注册表派生；新迁移优先可移植 `migrate(ds)`；CI 全新实例从 YAML + 基线 + 迁移 + 种子重建 |
| G-4 | schema/seed/readiness 为 PG 专用资产：`schema_generator` 硬编码 `is_postgres` 与 PG/SQLite 类型映射；`generated_schema_pg.sql`、`pg_readiness_report`、`sync_schema --source postgresql`、`pg_reference_seed.json` 单后端 | 接第三 DB 需改生成器核心、再造 readiness 与种子 | 类型映射数据化入注册表；`backend_readiness_report --backend X` 通用化；种子 = 逻辑源 + 每后端 loader + 跨后端一致性校验（表/行数/关键列 checksum） |
| G-5 | `TestProvider` 接口是隐式约定：`get_provider()` 按模块名约定动态 import，契约测试只校验 6 个 hook，其余 `getattr` 可选回退 | 新 provider 缺实现要运行到具体路径才暴露 | 显式 Protocol/ABC + provider 一致性套件（隔离、seed 克隆独立、cleanup 幂等、禁直连驱动、失败路径） |
| G-6 | 方言字符串分支散落：`meta/core|services|api` 仍有 10 处 `dialect ==/in '...'` 比较（本次修 `tenant_sql_guard` 别名即同类） | 新后端需逐处补字符串，易漏 | 统一 `normalize_dialect()`/`Dialect` 能力对象；新增字面量分支棘轮（白名单除外） |
| G-7 | CI/本地供给未模板化：`backend-pg` 仅固定 5 文件且直调 pytest；新后端需手改 workflow/脚本 | 接入成本高、无法复用 | reusable workflow + 从注册表生成 matrix；Testcontainers 类本地/CI 供给并锁定生产同大版本 |

### 8.2 新增测试“自然合规”

| # | 缺口（证据） | 影响 | 补充方向 |
|---|---|---|---|
| N-1 | **CI 未开 `--sqlite-patterns`**：pre-commit 带了，但 `lint.yml` 的 changed/full lint 与测试模板 DoD 命令都没带 | 绕过 pre-commit 的提交可落地 SQLite 专属写法 | **（2026-12-29 已修复，见 §9）** CI changed/full lint 均启用 `--sqlite-patterns`；模板 DoD 同步 |
| N-2 | 模式面窄（7 条）且 `ALLOW_SQLITE_SYNTAX` 仅子串判断，不要求原因/owner/移除阶段/登记一致（已有 20 文件使用） | 逃生口无成本，债不可追踪 | 扩充模式（`IFNULL`/`strftime`/`INSERT OR REPLACE`/`GROUP_CONCAT` 等）；豁免头强制元数据并与登记一致；`SQLITE_ONLY_TESTS`/`SCAFFOLDS`/豁免文件数只降不升棘轮 |
| N-3 | 登记是自声明，CI 从不运行新登记文件：`unregistered-new-test` 只要求加入 `TEST_READY_FILES['pg']`，但 PG job 仅跑 5 个固定文件；已登记文件内新增用例更完全绕过 PG CI | “已 PG 就绪”无法被验证，易假绿 | changed-test job 对新增/修改的测试文件实际跑全部 supported 测试后端；全量放夜间/分片；登记仅作元数据，执行通过才是准入 |
| N-4 | 模板未教双后端写法：`test_file_template.py.tpl` 无中性夹具/禁直连/登记说明 | 照模板写的新测试不天然合规 | 模板展示 `db`/`make_ds`/`new_compat_conn` 用法与禁止项；DoD 含 lint + 登记；禁 `sqlite3` import（banned-api 风格） |
| N-5 | 兼容层/差异表可能假通过：`TEST_COMPAT_OBJECTS`（6 项，如 `sqlite_master` 视图）兜住 SQLite 风格查询；`PG_TEST_COMPAT=0` 仅观察 job；`DIALECT_DIFFS` 18 条只按 sqlite/pg 两键声明 | 新测试可依赖兼容对象；新后端无差异声明契约 | 新/改测试在 strict 模式下运行；禁止新增依赖 compat 对象；`DIALECT_DIFFS` 按后端能力矩阵声明并加覆盖契约；用例级排除逐步迁 `@pytest.mark.backend_only(reason, removal_phase)` |
| N-6 | 原始 SQL 可移植性缺语义检查：正则只查表层特征，`IFNULL` 等经适配器改写后 PG 能过、第三后端会挂；种子数据也可能跨后端不一致 | 新用例换后端才暴露 | 对新增/修改 SQL 做方言感知解析/lint（sqlglot/sqlfluff，注意 sqlglot 是 transpiler 非完整语义校验器）；种子跨后端一致性校验；session seed/隔离策略按能力分派并统一超时指引 |

### 8.3 行业机制映射

| 行业机制 | 做法 | 本仓映射 |
|---|---|---|
| Django 能力标志 | `DatabaseFeatures.supports_*` + `skipUnlessDBFeature`，测试不写 `if backend ==`；tox 分后端矩阵 | 能力矩阵替代 `is_pg_backend`/中心化 skip 清单；每后端 CI 矩阵 |
| SQLAlchemy / Alembic 方言一致性套件 | 第三方方言必须通过共享 compliance suite 并声明不支持项 | 新后端准入套件：provider 契约 + 租户隔离 + 迁移/建表/种子 + 适配器方言 + readiness，全绿才 `supported` |
| sqlglot / sqlfluff | 方言感知解析、lint、转译 | 逐步用 AST 改写替代脆弱正则；CI 对新增/修改 SQL 做多方言解析检查 |
| Testcontainers / 服务容器 | 测试拉起生产同大版本真实 DB；模板库克隆做快速隔离 | 本地/CI 统一 `--db X` 自动供给；session seed 优化通用化 |
| 架构适应度函数 | import-linter / ruff banned-api / 自定义守卫 | 本仓已有分层守卫，增加“新增后端名分支/直连驱动/豁免头”棘轮 |

### 8.4 优先级（正式条款见 spec）

- **P0**：CI lint 启用 `--sqlite-patterns` + 模板 DoD；changed-test 双后端实际执行；未知后端 fail-fast、`_ds_redirect_hook`/session seed 去硬编码、方言归一 helper；豁免头强制元数据 + 只降不升棘轮。
- **P1**：`BackendSpec` 注册表 + `TestProvider` Protocol/一致性套件；合并两套 PG 方言兼容实现；迁移钩子派生、类型映射数据化、种子一致性校验、通用 readiness；`DIALECT_DIFFS` 多后端覆盖契约与用例级 marker 迁移。
- **P2**：新后端准入套件 + Testcontainers 化 CI 矩阵 + 夜间全量 PG；sqlglot/sqlfluff 方言感知 SQL lint/改写；`PG_TEST_COMPAT=0` 转阻塞并收缩 compat 对象；分片/模板库克隆通用化。

### 8.5 行业参考

- [Django Testing tools — skipUnlessDBFeature / database features](https://docs.djangoproject.com/en/2.1/topics/testing/tools/)
- [Django Unit tests — tox database backends](https://docs.djangoproject.com/en/5.1/internals/contributing/writing-code/unit-tests/)
- [SQLAlchemy 2.0 Changelog — dialect compliance test suite](https://docs.sqlalchemy.org/en/latest/changelog/changelog_20.html)
- [Alembic Changelog — third-party dialect test suite](https://alembic.sqlalchemy.org/en/latest/changelog.html)
- [sqlglot on PyPI](https://pypi.org/project/sqlglot/)
- [sqlfluff on PyPI](https://pypi.org/project/sqlfluff/)
- [pytest-testcontainers on PyPI](https://pypi.org/project/pytest-testcontainers/)
- [Integration Tests in CI: Real Databases and Service Containers](https://kindatechnical.com/continuous-integration-continuous-deployment/docker-compose-for-integration-testing.html)

---

## 9. 复盘收尾执行记录（2026-12-29，批 123）

- **6 个未登记测试分级登记**（`meta/core/backend_test_registry.py` + `gen_backend_manifests.py --write` + `backend_manifest_baseline.json` 评审追加 1 条 excluded key）：
  - 5 个双后端可跑加入 `TEST_READY_FILES['pg']`：`test_retail_amount_wp5.py`、`test_backend_plugin_contract.py`、`test_db_ops_facade.py`、`test_fake_backend_smoke.py`、`test_amount_types.py`；
  - `test_pricing_amount_wp3.py` 整文件登记 `SQLITE_ONLY_TESTS`（并保留在白名单中以便 PG 下显式 skip）。
  - 验证：SQLite 8 文件（6 新 + 2 修改）**108 passed**；PG 终验 6 文件 **65 passed / 11 skipped / 0 failed**（`test_pricing_amount_wp3.py` 11 例全部显式 skip，retail WP5 经 `_AdapterCompatConnection` 翻译 DDL 后 PG 全绿）。
- **SQLite pattern lint 债务清零**：`lint_tests.py --changed dec8bba9 --fail-on medium --baseline meta/tests/lint_baseline.json --sqlite-patterns` 由 high=6 / medium=19 降到 **high=0 / medium=13（均 ≤ 基线）**，门禁通过。处理方式：6 个未登记文件登记后消除 `unregistered-new-test`；`test_pricing_amount_wp3.py` / `test_retail_amount_wp5.py` / `test_migration_providers.py` / `test_backend_manifests.py` 文件头补 `ALLOW_SQLITE_SYNTAX:<理由>`（其中 retail 经兼容层翻译 DDL，实测 PG 全绿）。
- **CI lint 缺口 N-1 关闭**：`.github/workflows/lint.yml` 的 `test-asset-lint`（全量 ratchet）与 `test-asset-lint-changed`（PR changed medium）均补 `--sqlite-patterns`；本地全量 `--fail-on high --sqlite-patterns` 实测 exit 0（存量冻结，只降不升）。
- **统计口径修正**：覆盖率改为「登记 / 实跑」双口径（见 §2），避免把 125 个整文件 skip 文件算作 PG 实跑覆盖。
- **全量登记门禁补齐（批 124，2026-12-29 追加）**：`lint_tests.py` 的 `unregistered-new-test` 原仅 `--changed` 生效，CI push 全量 job 查不到；现全量模式同样校验全部测试文件，87 个存量未登记文件按 ratchet 冻结进 `meta/tests/lint_baseline.json`。验证：未登记探针文件 `--changed HEAD` 被拦（exit 1）；全量 `--fail-on high --sqlite-patterns` exit 0（high=89 均 ≤ 基线），`--changed dec8bba9` exit 0（high=0/medium=13/low=17）。

---

## 10. SQLite-only 债审计产出的缺陷与长期项（2026-12-29，批 125）

> 批 125/126/127/128/129/130/131/132/133/134/135/136/137/138/139/140/141/142/143/144/145/146/147/148/149/150/151/152 从 `SQLITE_ONLY_TESTS` 累计回收 936 条（主线 2454 → 2421 → 2388 → 2311 → 2287 → 2200 → 2128 → 2069 → 2029 → 1976 → 1928 → 1873 → 1819 → 1785 → 1742 → 1729 → 1722 → 1716 → 1712 → 1613 → 1570 → 1551 → 1548 → 1543 → 1535 → 1527 → 1523 → 1520 → 1518；批 151–152 整文件解禁 5 个、真实测试增量 106 个）。下列无法在用例层回收的项，按「生产 SQLite 文件直连缺陷」与「迁移入口仅接受 sqlite 文件路径（长期 providerize）」登记，不新建文档。

### 10.1 生产 SQLite 文件直连依赖（缺陷台账，按优先级跟进）

| 项 | 位置 | 现状 / 风险 | 建议收口方向 |
|---|---|---|---|
| TokenBlacklistService 文件分支 | `meta/services/token_blacklist_service.py`（`meta/token_blacklist.db`） | 批 51 已为 PG 平台库加数据源分支，但 SQLite 文件路径与建表逻辑仍保留；双后端行为需保持一致 | 统一经 `get_platform_data_source()`，文件分支仅限 SQLite profile；补 PG 回归 |
| RuntimeDimensionResolver | `meta/core/` 运行期维度解析（`meta/architecture.db`） | 仍按默认平台库文件路径解析（SQLite fallback），PG 运行期依赖测试重定向钩子/禁止驱动守卫兜底 | 改 `get_platform_data_source()`；禁止硬编码 `architecture.db` 路径 |
| 审计哈希链 | `meta/core/audit_hash.py` | 直连 SQLite 平台库（文件锁/工具脚本假设），PG 测试走守卫/重定向；跨库审计链校验尚未后端无关化 | 抽象 `audit_logs` 访问层，哈希链校验走统一数据源 |
| 静态守卫 / 脚本工具 | `ssot_lint`、`execute_parity`、菜单可达性脚本（`meta/scripts/*`、`meta/tools/*`） | 以 SQLite 文件路径或 `sqlite3` 直读 `meta/architecture.db` 为默认；PG 部署下运维/守卫脚本不可直接复用 | 脚本入口探测运行时后端；文件路径仅作显式 `--db sqlite` 参数 |
| 遗留迁移文件契约 | `meta/migrations/v135/v143/v215/v225/v4xx/v5xx/v6xx/v7xx` 等 | 仍以 `migrate(db_path)` / `verify(db_path)` 接收 SQLite 文件路径；批 125 已为 v721 提供 `migrate_pg(data_source)`，存量并非全部有 PG 路径 | 新迁移强制双入口（`migrate` SQLite + `migrate_pg` PG）；存量按 `removal_phase` 分批补 `migrate_pg` 或标注仅历史库回放 |
| 运维端点（能力 provider 化） | `meta/api/database_api.py`、`meta/api/db_admin_api.py`、`meta/core/ops_providers/` | 批 125 已按 `OpsProvider` 能力声明收口：API 不再按后端名/dialect 分支，全部经 `db_ops` provider 调用；`reindex` PG 走 `REINDEX TABLE`、`analyze` 逐表执行，其余非支持能力返回 **501 + provider 工具指引**。PG 等价运维能力（VACUUM/pg_dump/pg_restore/pg_amcheck）仍待接入 provider | 新增 DB 只需实现 `OpsProvider` 并声明 `maintenance_capabilities()`；API/测试无需改动，PG 原生工具能力后续补充到 `PgOpsProvider` |

### 10.2 仅接受 sqlite 文件路径的迁移测试（长期 providerize，保留 skip）

| 项 | 位置 | 保留原因 | 长期方案 |
|---|---|---|---|
| `test_v596_verify_passes` | `meta/tests/performance/test_performance_metadata_contract.py`（`SQLITE_ONLY_TESTS`） | 直接调用 `v596.verify(sqlite_path)` 校验 SQLite 迁移库文件，迁移入口仅接受文件路径 | 迁移 runner 提供后端无关 `verify` 入口（PG 走 data_source/连接），用例改走统一入口后移除登记 |
| `migrate(db_path)` / `verify(db_path)` 契约类用例 | 各迁移幂等/回滚矩阵文件（`SQLITE_ONLY_TESTS` 中 `removal_phase` 指向迁移直连的条目） | 旧迁移只实现 SQLite 文件路径接口，PG 侧无等价 `verify` | 按批补 `migrate_pg(data_source)` / `verify_pg(ds)` 协议，测试按后端分派；无法后端无关的随迁移退役 |

### 10.3 批 125 已落地（不在台账内，供追溯）

- 回收 33 条用例：10 条 stale（5 CHECK、reservation closed、v2 权限、permission_set、export enum×2）+ 7 条 `source_line_id` 类型修复 + 16 条适配（export pagination、menu create、task_group 视图夹具、rule_hold 索引断言、database_api 5、p0 post_operations 5、db_admin 2）；主线 rebase 后 `excluded_tests` 2454 → 2421，`backend_manifest_baseline.json` 追加 SASS B2/B3/B4 新增 3 条整文件登记（count 2451 → 2454），迁移改号 `v721`（避让主线 v713 与 v716-v720 税务迁移）；
- 后端中性化（2026-12-29 复审）：`OpsProvider` 新增 `maintenance_capabilities()` / `maintenance_unsupported_message()` / `maintenance_health_snapshot()` 与维护操作接口，SQLite/PG provider 各自实现；`database_api.py` / `db_admin_api.py` 移除 `sqlite3` 直连与 `_is_sqlite_dialect` / `_is_file_backed_sqlite` 分支（含 `_db_health` 也走 provider 快照与 `list_backups`）；测试新增 `test_db_support.current_maintenance_capabilities()`，运维端点用例按能力断言 200/501，`rule_hold` 改用跨后端 `db_introspection.table_indexes()` 验证部分索引，不再比较后端名；
- 生产修复见 [plan-full-suite-pg-adaptation-2026-12-18.md](./plan-full-suite-pg-adaptation-2026-12-18.md) 批 125 记录。

### 10.4 Track C 平台改造落地（批 153，2026-12-30）

- `generated_schema_pg.sql` 重新生成，补齐 22 张缺失表；当时误将 `permission_sets` / `products` / `versions` 当作过期表移除（实为 YAML S1 布尔状态轴校验失败导致对象未加载，批 154 已修复并补回，快照现为 603 表）；
- 新增 `v722__party_lifecycle_stage_enum_seed.py` 补齐 `party_lifecycle_stage` 枚举，LINT-11 恢复全绿；
- `generated_schema.sql` 重新生成对齐 generator 顺序，`verify_release_pg_artifacts.py` PASS；
- 验证：SQLite schema/migration 契约测试与 PG schema_projection / pg_adapter_dialect / migration_providers 全绿；
- 批 154 完成 Track C 收尾：布尔状态轴归一化修复 + 快照 603 表回补；迁移入口支持 `verify_pg` / `verify_conn` + PG `schema_table_sql` 含 CHECK 约束；`test_performance_metadata_contract.py` 解除 2 条用例级登记（1518 → 1516），SQLite/PG 均 7P/0F；lint high=0/medium=0/low=0。
- 批 155 批量回收 25 条：contract 规则服务 10 条（v446 `migrate_conn` + 兼容连接）、platform outbox/template 8 条（`replay_dead_range` 修正无 tenant_id 表严格模式调用）、serial 写入口 7 条（`_find_txn_id` `doc_type IS ?` 改标准 null-safe 比较）；`SQLITE_ONLY_TESTS` 1516 → 1491，三文件 SQLite/PG 双后端 0F；`test_doc_flow_rule_admin_service.py` 因 PG `audit_logs.object_id` INTEGER 与字符串 resource_id 冲突暂缓。
- 批 156 大批量回收 46 条：object_adaptation_role 15 条（兼容连接夹具 + `action_executor._cleanup_m2m_tables` 无 tenant 列中间表跳过租户作用域）、f4_calendar 15 条（兼容连接夹具 + 日期 LIKE 标准 CAST + business_key 语义断言更新）、signature_ui_actions 15 条（v437 `migrate_conn` + 兼容连接夹具）、doc_flow_metrics 1 条（清理失效登记）；`SQLITE_ONLY_TESTS` 1491 → 1445，四文件 SQLite/PG 双后端均 0F，lint high=0/medium=0/low=8。
- 批 157 大批量回收 62 条：signature 11 个测试文件全套夹具改 `new_compat_conn` + `v437.migrate_conn`（`v269` 抽 `migrate_conn`；evidence/target_writeback 的 ENUM_DDL 经兼容层翻译并补 `ALLOW_SQLITE_SYNTAX` 理由）；平台侧 `attachment_service` 对无 tenant_id 列的 attachments/attachment_links 改由 `has_tenant_column` 判定后再走 `tenant_condition` / `tenant_insert_parts`，修复 PG 严格模式 `TenantScopeMisuseError`；`SQLITE_ONLY_TESTS` 1445 → 1383，signature 11 文件 SQLite/PG 各 64P，attachment 回归双后端 0F，lint high=0/medium=0/low=14；`test_signature_model.py` 3 条暂保留。
- 批 158 大批量回收 23 条：attachment 10 + attachment_tenant_scope 2 + supplier_item_info 2 + pii_backfill 9 夹具改 `new_compat_conn`；v269 增 `verify_conn` 且 `attachment_links.target_id` 由 INTEGER 改 TEXT 支持 UUID；v468 增 migrate_conn / verify_conn / rollback_conn；enrichment_engine / pii_backfill_service 增加 `has_tenant_column` 守卫修复 PG 严格模式 `TenantScopeMisuseError`；`SQLITE_ONLY_TESTS` 1383 → 1360，SQLite 53P、PG 分组 53P，lint high=0/medium=0/low=5。
- 批 159 大批量回收 39 条：HCM 薪资/福利 6 个迁移测试（v537 6 + v538 7 + v539 6 + v546 7 + v547 5 + v548 8）夹具改 `new_compat_conn`，6 个迁移模块各抽 `verify_conn` / `rollback_conn`（`v539` 回滚先撤列与索引再删除 `payroll_export_profiles`，规避 PG 列级 FK 依赖）；修复 `v546` 测试 DDL 双引号字符串默认值改单引号以兼容 PG；`SQLITE_ONLY_TESTS` 1360 → 1321，SQLite 41P、PG 分组 41P，lint high=0/medium=0/low=22。
- 批 160 大批量回收 30 条：HCM 菜单结构 + 零售 POS 6 个迁移测试（v501 5 + v502 5 + v503 5 + v563 5 + v567 5 + v568 5）夹具改 `new_compat_conn`，v501/v502/v503/v563 新抽 `migrate_conn` / `verify_conn` / `downgrade_conn`，v567/v568 新抽 `verify_conn` / `rollback_conn`；`v568` 计数辅助改统计表集合总数以避开 PG 兼容层 `COUNT(*) FROM sqlite_master` 无法回填；`SQLITE_ONLY_TESTS` 1321 → 1291，SQLite 30P、PG 分组 30P（571s），lint high=0/medium=0/low=14。
- 批 161 大批量回收 45 条：履约来源画像 18 + 作业定义序列图 19 + 认证服务 8；v487/v488/v199 各抽 `migrate_conn` / `verify_conn` / `rollback_conn`，3 文件夹具统一改 `new_compat_conn` 并移除慢速 `_p2_bind_pg_seed_session`；`fulfillment_source_profile._require_table` 改为先探测表存在再走租户守卫，`TokenBlacklistService._init` 在 PG 平台库下跳过本地 SQLite 建表；`SQLITE_ONLY_TESTS` 1291 → 1246，SQLite 66P、PG 66P，lint high=0/medium=0/low=3。
- 批 162 大批量回收 46 条：7 个迁移测试（v566 6 / v536 7 / v534 7 / v516 9 / v514 6 / v515 6 / v495 5）；6 个迁移模块补 `*_conn` 包装，`v514` 的 `HAVING n > 1` 改 `HAVING COUNT(*) > 1` 修正 PG 列别名限制；`SQLITE_ONLY_TESTS` 1246 → 1200，SQLite 46P、PG 46P，lint high=0/medium=0/low=7。
- 批 163 大批量回收 39 条：6 个测试文件（权限迁移 p3 14 / v497 5 / v494 5 / v558 5 / v570 5 / v598 5）；v497/v494 新抽 `migrate_conn` / `verify_conn` / `rollback_conn`，v558/v570/v598 补抽 `verify_conn` / `rollback_conn`；权限迁移夹具移除 MockDS/tempfile 改 `new_compat_conn`，v570 最小库补齐视图依赖表（`retail_transactions` / `retail_payments`）以通过 PG 视图校验；`SQLITE_ONLY_TESTS` 1200 → 1161，SQLite 42P、PG 42P，lint high=0/medium=0/low=7。
- 批 164 大批量回收 39 条：4 个测试文件（cs_p1 导出 11 / employee 迁移 6 / v103 日历 7 / app_installer 15）；v612 抽 `rollback_conn`，v185/v103/v090 抽 `*_conn` 包装；兼容连接补 `in_transaction` 供 `MemDataSource` 使用；v611 视图创建仅在 `is_pg_shim` 且视图已存在时跳过（隔离 schema 补建 `cs_case_view`）；cs_p1/app_installer 夹具补 `tenant_scope(1)`，cs_p1 seed 后显式 commit；`SQLITE_ONLY_TESTS` 1161 → 1122，SQLite 42P、PG 42P，lint high=0/medium=0/low=2。
- 批 165 大批量回收 35 条：4 个测试文件（project p2b1 17 / hu momp 6 / party address 6 / org domain legal entity 6）；v213/v126/v175-v178/v183 抽 `*_conn` 包装，v659/v660 补 `rollback_conn`；compat 层 `schema_*` 在 SQLite 下改走 `sqlite_master`/`PRAGMA`；`org_party_mirror_service._function_codes` 豁免表直连查询；v126 改 `HAVING COUNT(*) > 1` 并兼容 PG 默认值强转；`SQLITE_ONLY_TESTS` 1122 → 1087，SQLite 53P、PG 53P，lint high=0/medium=0/low=4。
- 批 166 大批量回收 24 条：5 个测试文件（self service seed 7 / v565 门店收货 5 / v504 重复自动菜单 4 / v498 考勤枚举 4 / v533 请假原因字典 4）；v483/v498/v533/v504 抽 `*_conn` 包装（v504 为 `downgrade_conn`），v565 补 `verify_conn`/`rollback_conn`；测试统一改 `new_compat_conn` 并移除 P2 seed 夹具，v565 最小库补 `locations`/`employees`/`tasks` 桩表满足 PG 外键；`SQLITE_ONLY_TESTS` 1087 → 1063，SQLite 24P、PG 24P，lint high=0/medium=0/low=1。
- 批 167 大批量回收 20 条：5 个迁移测试文件（v540 薪资明细快照 4 / v628 属性字典稳定引用 4 / v571 HR 服务台作业 4 / v562 招聘作业 4 / v512 假勤作业 4）；v512/v571/v562 抽 `migrate_conn`/`verify_conn`，v540 补 `verify_conn`/`rollback_conn`，v628 补 `migrate_conn`/`verify_conn`/`rollback_conn` 并按 `is_pg_shim` 选 PG DDL；测试统一改 `new_compat_conn` 并移除 P2 seed 夹具；`SQLITE_ONLY_TESTS` 1063 → 1043，SQLite 21P、PG 21P，lint high=0/medium=0/low=8。
- 批 168 大批量回收 20 条：5 个迁移测试文件（v458 盘点手持 4 / v459 验收与上门手持 4 / v460 上门离线 4 / v407 供应商待开票台账 4 / v413 GRIR 期间暂估 4）；v458/v459/v460 抽 `migrate_conn`/`verify_conn`/`rollback_conn`，v407 补抽三件套，v413 补 `verify_conn`/`rollback_conn`；测试统一改 `new_compat_conn` 并移除 P2 seed 夹具，v413 的 `sqlite_master` 计数改列表断言、唯一冲突改通用 `Exception` + 消息校验；`SQLITE_ONLY_TESTS` 1043 → 1023，SQLite 20P、PG 20P，lint high=0/medium=0/low=11。
- 批 169 大批量回收 19 条：9 个控制面/注册表/治理迁移探针文件（v629 2 / v630 2 / v631 2 / v633 3 / v634 2 / v637 2 / v640 2 / v666 2 / v667 2）；9 个迁移模块补 `migrate_conn`/`verify_conn`/`rollback_conn` 并按 `is_pg_shim` 选 PG/SQLite DDL，`migrate_pg` 复用 `migrate_conn`；测试统一 `new_compat_conn`，权限表自增主键 DDL 双后端适配，唯一冲突改通用 `Exception` + 消息校验；`SQLITE_ONLY_TESTS` 1023 → 1004，SQLite 28P、PG 28P，lint high=0/medium=0/low=21。
- 批 170 大批量回收 4 条：4 个迁移探针文件（v708 品类/授权、v709 临时有效期、v577 会员索引、v713 PLM effectivity），3 个整文件登记 + v577 用例级 1 条，实际 12 测试；v708/v709 补 verify_conn/rollback_conn，v577 补 migrate_conn/verify_conn/rollback_conn，v713 补 rollback_conn；测试改 `new_compat_conn`，v713 自增主键 DDL 双后端适配；`_migration_schema.all_index_names` 补 compat PG `_adapter` 分支；`SQLITE_ONLY_TESTS` 1004 → 1000，SQLite 12P、PG 12P，lint high=0/medium=0/low=0。
- 批 171 大批量回收 14 条：5 个迁移测试文件（v406 发票匹配模式 3 / v352 MDM 权限种子 3 / v559 schema lint 枚举种子 3 / v457 资产作业类型 3 / v456 作业类型移动端字段 2）；5 个迁移模块各抽 `migrate_conn`/`verify_conn`/`rollback_conn`（v352 为 `migrate_conn`/`verify_conn`），表存在性检查统一走 `_migration_schema.has_table`；测试改 `new_compat_conn` 用例级隔离库，自增主键 DDL 双后端适配，补 `ALLOW_SQLITE_SYNTAX` 理由；`SQLITE_ONLY_TESTS` 1000 → 986，SQLite 14P、PG 14P，lint high=0/medium=0/low=2。
- 批 172 大批量回收 11 条：4 个迁移测试文件（v408 发票例外处置 4 / v305 采购退货锚点改列 3 / v530 计件补发字段 2 / v531 计件稽核预警表 2）；4 个迁移模块各抽 `migrate_conn`/`verify_conn`/`rollback_conn`，表存在性检查统一走 `_migration_schema.has_table`；v530 回滚 PG 走 `DROP COLUMN`；测试改 `new_compat_conn`，补 lint 豁免理由；`SQLITE_ONLY_TESTS` 986 → 975，SQLite 11P、PG 11P，lint high=0/medium=0/low=0。
- 剩余：Track C 迁移类登记约 42 文件 / 111 条，按 `migrate_pg` / `verify_pg` 协议逐批迁移。
