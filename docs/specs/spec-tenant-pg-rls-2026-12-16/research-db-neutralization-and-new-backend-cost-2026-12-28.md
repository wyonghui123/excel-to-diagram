# 研究附录：DB 类型逻辑中性化与新增后端成本分析（2026-12-28）

> 定位：证据与估算附录，**不是决策真源**。决策落在 [spec.md](./spec.md) §2 R9、§3.11.2、§3.11.3 与 Phase 1.6。
> 基线说明：本文代码行数、分支位置、清单条目数均为 **2026-12-28 仓库快照**；`baseline-phase0.json` 为 2026-12-16 冻结基线；行业资料抓取日期 2026-12-28。数量类事实以代码/注册表真源与运行时集合为准，本文只做可读快照。

---

## 1. 结论摘要

1. **本仓库已经具备中性化的“种子”，但尚未形成强制边界**：`BackendProfile` / `BackendCapabilities` / `REQUIRED_SUPPORTED_CAPABILITIES` / `PG_PROFILE_DEFAULTS` 派生别名 / 动态加载 `meta.tests.<backend>_test_provider` / `test_entry --db` 从注册表取选项 / 拓扑校验按 profile 校验，方向正确。
2. **主要泄漏不在“数据库驱动”，而在四类耦合**：
   - 核心与业务模块散落 `backend == 'pg'` / `is_postgres` / `_is_pg` 与 `sqlite3` 假设（启动、DDL、迁移、健康监控、运维脚本）；
   - 运行时工厂反向 import 测试模块（`meta/core/datasource.py:754-759`）；
   - 测试就绪/跳过/兼容清单是 `meta/core/db_backends.py` 中约 1.5 万行手工常量（`TEST_READY_FILES` 1,696 项、`SQLITE_ONLY_TESTS` 2,401 项）；
   - 业务层仍有 SQLite 直连与专有语法债务（Phase 0 冻结基线：`sqlite3.connect` 1,538 次/660 文件、`PRAGMA` 776/456、`sqlite_master` 1,018/639、`?` 占位 16,910/1,127）。
3. **行业成熟框架的共同解法是“显式能力 + 策略插件 + 分级支持”**，不是“最低公共分母 SQL”：
   - SQLAlchemy：Dialect 策略类 + 编译/反射/类型钩子 + 能力标志位 + Supported / Best effort 分级；
   - Django：独立 backend 包（`DatabaseWrapper` + `DatabaseFeatures`）+ 多库 router + 明确列出各后端特性；
   - Rails：`AbstractAdapter` 大量 `supports_*?` 能力谓词默认 false，由适配器显式声明。
4. **新增 DB 类型成本应分两级准入**：
   - `experimental`（仅开发/测试）：Profile + Adapter/DialectStrategy + DDL 生成 + TestProvider，SQL 类且有可用驱动时量级约 **5–12 人日**；
   - `supported`（生产可用）：必须补齐数据库级强制隔离（RLS 等价能力）、OpsProvider（备份/恢复/健康/迁移/发布/CI）、全量测试适配与 strict 门禁，量级约 **15–45 人日**；无原生行级隔离能力的引擎不得按当前红线升 `supported`，需另立隔离架构 spec。
5. **降低未来增量成本的关键杠杆**：Phase 1.6 的 provider 插件化 + 生成 per-backend test manifest + `db_ops` 中性门面 + 能力位分派守卫 + fake backend 契约测试；同时不阻塞 PG 主线（Phase 2–4 仍优先）。

---

## 2. 行业研究：成熟框架如何隔离 DB 类型差异

### 2.1 SQLAlchemy：Dialect 作为策略对象 + 能力标志

来源：SQLAlchemy 2.0 Core Internals — Dialect API（https://docs.sqlalchemy.org/en/20/core/internals.html）。

- 每个数据库方言是一个 `Dialect` 子类/实例，核心通过固定契约方法调用：连接参数（`create_connect_args`）、执行与事务（`do_execute` / `do_begin` / `do_commit` / `do_rollback` / `do_savepoint`）、连通性（`do_ping`）、系统目录反射（`has_table` / `get_columns` / `get_pk_constraint` / `get_foreign_keys` / `get_indexes`）等。
- 差异以**能力标志**显式暴露，例如 `supports_native_boolean`、`supports_native_enum`、`supports_identity_columns`、`insert_returning` / `update_returning` / `delete_returning`、`supports_sequences` 等；编译器、类型系统、标识符规则也是可替换策略。
- 官方将方言分为 **Supported version** 与 **Best effort**，并允许第三方方言包独立维护；核心不内嵌各数据库细节。

**可借鉴点**：能力位 + 策略钩子 + 分级支持；**不可照搬点**：SQLAlchemy 仍是 ORM/表达式层，无法替本仓库解决 RLS 策略生成、角色权限、测试隔离与运维闭环。

### 2.2 Django：backend 包 + `DatabaseFeatures` + 多库 router

来源：Django Databases reference（https://docs.djangoproject.com/en/stable/ref/databases/）、Multiple databases（https://docs.djangoproject.com/en/stable/topics/db/multi-db/）。

- 一个数据库后端是一个独立 Python 包，核心是 `base.py` 中的 `DatabaseWrapper`（连接、事务、schema editor、introspection）与 `DatabaseFeatures`（通过 `features_class` 挂载）能力声明；内置后端与大量第三方后端并存，后端特定行为/限制在文档逐项列明。
- 多数据库通过 `DATABASES` 别名与 router（`db_for_read` / `db_for_write` / `allow_relation` / `allow_migrate`）编排，并明确不支持跨库外键。

**可借鉴点**：后端实现按包/模块隔离、能力声明类集中、支持第三方扩展；**边界**：Django 的隔离模型是应用/路由层，不提供跨后端的行级安全等价保证。

### 2.3 Rails ActiveRecord：`AbstractAdapter` 的 `supports_*?` 能力谓词

来源：Rails API — `ActiveRecord::ConnectionAdapters::AbstractAdapter`（https://api.rubyonrails.org/classes/ActiveRecord/ConnectionAdapters/AbstractAdapter.html）。

- 适配器基类定义大量 `supports_*?` 谓词，默认值保守（多为 false），由具体适配器显式打开，例如 `supports_savepoints?`、`supports_transaction_isolation?`、`supports_insert_returning?`、`supports_insert_on_duplicate_skip?` / `supports_insert_on_duplicate_update?`、`supports_partial_index?`、`supports_advisory_locks?`、`supports_ddl_transactions?` 等。
- 调用方按谓词决策，而不是判断“是不是 PostgreSQL/MySQL”；连接生命周期、schema introspection 与 `SchemaStatements` 也是可替换方法。

**可借鉴点**：**能力谓词默认 false（fail-closed）**；调用方只问能力，不问后端名字。

### 2.4 PostgreSQL RLS 能力边界（为什么隔离不能抽象成“通用 SQL”）

来源：PostgreSQL 文档 Row Security Policies（https://www.postgresql.org/docs/current/ddl-rowsecurity.html）。

- 表 owner 默认绕过 RLS，必须 `FORCE ROW LEVEL SECURITY` 才受约束；`BYPASSRLS` 角色与 superuser 始终绕过。
- `TRUNCATE`、`REFERENCES` 不受 RLS 约束；引用完整性检查可绕过 RLS，可能形成侧信道；`row_security=off` 在查询会受影响时直接报错而非静默放行。
- 策略按 permissive（OR）/ restrictive（AND）组合，支持 `USING` 与 `WITH CHECK`；策略内引用其他表/子查询存在竞态与性能注意事项。
- 结论：**“数据库级强制隔离”是后端能力，不是 SQL 翻译问题**。没有等价能力的后端不能通过翻译层/应用谓词冒充 `supported`。

### 2.5 云/SaaS 参考：AWS SaaS Lens — Tenant Isolation

来源：AWS Well-Architected SaaS Lens — Tenant isolation（https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/tenant-isolation.html）。

- 将租户隔离列为 SaaS 基础能力（foundational），并强调隔离方式随业务域、合规与部署模型变化，没有单一通用实现；需要在架构设计阶段明确隔离边界与验证方式。

**可借鉴点**：隔离方案必须显式设计、可验证、与部署形态绑定；不能把“多租户”当作方言适配的副产品。

### 2.6 共性模式与反模式

| 模式 | SQLAlchemy | Django | Rails | 本仓库对应 |
|---|---|---|---|---|
| 声明式后端 profile / 注册表 | Dialect 类 | backend 包 + settings | adapter 类 | `BACKEND_PROFILES` |
| 显式能力位/谓词（默认保守） | `supports_*` / `*_returning` | `DatabaseFeatures` | `supports_*?` | `BackendCapabilities` |
| 策略/插件接口 | compiler / type / reflection | `DatabaseWrapper` / schema editor | adapter methods | 待正式化的 provider 契约 |
| 分级支持 | Supported / Best effort | 内置 / 第三方 | 各 adapter | `supported` / `experimental` / `retired` |
| 禁止调用方判断后端名 | 是（走 dialect/编译） | 基本是（走 features） | 是（走 supports 谓词） | 尚未强制（散落 PG 分支） |

**反模式（本仓库已出现的苗头）**：
- 运行时模块 import 测试模块（`meta/core/datasource.py:754-759`）；
- 核心/业务/脚本散落 `backend == 'pg'`、`is_pg_backend`、`_is_pg`；
- 用巨型手工清单承载测试就绪/跳过（无生成器、无 owner/到期）；
- 用全局正则翻译层无限兜底差异（会掩盖真实语义差，造成“双后端假绿”）；
- 追求“最低公共分母 SQL”或全量 ORM 重写（无法消除隔离/DDL/事务/运维差异，且与本仓库 523 表/1,127 文件 raw SQL 现状不匹配）。

---

## 3. 本仓库中性化现状与泄漏地图（2026-12-28 快照）

### 3.1 已有中性化种子（应保留并正式化）

| 种子 | 位置 | 说明 |
|---|---|---|
| Profile / 能力矩阵 / 必备能力 | `meta/core/db_backends.py`：`BackendCapabilities`（:180）、`BackendProfile`（:209）、`BACKEND_PROFILES`（:234）、`REQUIRED_SUPPORTED_CAPABILITIES`（:197） | 已声明隔离机制、RLS、事务/保存点、平台默认只读、advisory lock、迁移 DDL、备份恢复、健康检查、测试隔离 |
| profile 默认值派生别名 | `meta/core/pg_rls.py` `PG_PROFILE_DEFAULTS` | 由 `BACKEND_PROFILES['pg'].env_defaults` 派生，不二次声明（正确模式） |
| 后端选择入口 | `meta/core/db_backends.py` `resolve_runtime_backend` / `resolve_test_backend`；`meta/core/datasource.py:741` `create_runtime_data_source` | 运行时 `DB_BACKEND` / 测试 `TEST_DB_BACKEND` 命名空间分离 |
| 测试 provider 动态加载 | `meta/tests/test_db_support.py:360-381`（`meta.tests.<backend>_test_provider`） | 已有插件化雏形，但接口是 duck-typed，无 Protocol |
| 测试入口选项派生 | `scripts/test_entry.py:120`（`--db` choices 来自 `BACKEND_PROFILES.keys()`） | 避免第二份后端枚举 |
| 部署拓扑校验 | `tools/validate_deploy_topology.py`（按 profile 校验 `backend`/`database`/`dsn_env`/`roles`） | 拓扑取值来自契约 |
| 运维分派入口 | `meta/core/pg_ops.py:628` `dispatch_backend`；`scripts/lib/pg_ops_common.sh` | 已有唯一分派点，但命名与模块归属仍是 PG 专用 |
| 数据源抽象 | `meta/core/datasource.py` `DataSourceType` / `DataSourceFactory`；`meta/core/sql_adapters.py` `SQLDataSource` | 连接层抽象存在，但工厂与适配器内部仍按后端硬分支 |
| 槽位隔离 | `meta/core/db_backends.py` `resolve_slot_id` / `pg_slot_*` | PG 槽位隔离已落地，但字段命名仍 PG 化 |

### 3.2 泄漏地图 L1–L10

| 层 | 现状证据（2026-12-28 快照） | 风险 | 目标 |
|---|---|---|---|
| **L1 契约注册表** | `meta/core/db_backends.py` 共 15,911 行；契约核心 1–636 行，测试清单 637–15,910 行（`TEST_READY_FILES` 1,696 项、`SQLITE_ONLY_TESTS` 2,401 项、`SQLITE_ONLY_SCAFFOLDS` 18 项、`SQLITE_ONLY_PATTERNS` 7 项）；`DIALECT_DIFFS` 18、`TEST_COMPAT_OBJECTS` 6、`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 4 | 手工维护巨型元组，新增/调整测试需改核心文件；条目缺 owner/到期/生成校验；合并冲突与漂移风险高 | 生成 per-backend test manifest（#18）+ `--check`；核心契约保持小而稳定；条目带 reason/owner/移除阶段 |
| **L2 运行时工厂** | `meta/core/datasource.py:726` `_DIALECT_TO_BACKEND` 仅 `sqlite/sqlite3/postgresql/pg`；`:754-759` 当 `TEST_DB_BACKEND` 存在时运行时 import `meta.tests.test_db_support`；`:764` `if backend == BACKEND_PG`；`:791` 断言实际 dialect | 运行时依赖测试包（打包/分层/安全边界破坏）；新后端需改工厂分支与映射表 | 工厂不 import `meta.tests.*`；测试注入走显式测试入口/provider；按 Profile/能力选择 adapter |
| **L3 启动/装配** | `meta/core/app_builder.py:7` 导入 `BACKEND_PG, BACKEND_SQLITE`，分支于 `:49/:182/:335/:757/:832/:852`；`meta/server.py:507` `_is_pg`，`sqlite3.connect` 于 `:283/:306/:340/:400/:522`；`meta/core/db_health_monitor.py:388-390` `_runtime_backend_is_pg()` | 启动链路按 PG 名分叉；SQLite 专有步骤（WAL/`-wal`/`-shm`/文件锁）散落；新后端需改多处 | 能力位/Provider 分派；SQLite 细节收进 SQLite provider；启动只做 profile 校验 + provider 钩子 |
| **L4 Schema/DDL** | `meta/core/schema_generator.py:480` `is_postgres`，16 处分支（`:486/:540/:559/:571/:615/:637/:800/:815/:821/:826/:943/:947/:955/:1021/:1052` 等）；硬编码 `dialect == 'sqlite'` | 新方言 DDL 需在生成器内加分支；复合键/索引/IDENTITY/视图差异易漏 | `SchemaDDLProvider` 按 profile 选择；生成物与快照名由 profile 声明；`--check` 通用化 |
| **L5 迁移** | `meta/core/migration_runner.py:324` `is_postgres`，分支于 `:331/:411/:972/:1485/:1664/:2091-2168`；CLI 选项固定 `sqlite/pg`；`PG_INCOMPATIBLE_SQL_PATTERNS` 直接 import | 迁移器与 PG 强绑定；新后端要复制分支；兼容检查只针对 PG | 迁移策略/能力位驱动；CLI 选项由注册表派生；迁移兼容规则由 provider 提供 |
| **L6 方言翻译** | `meta/core/sql_adapters.py` 共 3,380 行：`SQLiteAdapter`（:1338）、`MySQLAdapter`（:1911，预留）、`PostgreSQLAdapter`（:2155）；`PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（:53） | 单一模块承载多方言与 PG 专有规则；翻译规则有膨胀趋势；MySQLAdapter 半成品状态不清 | `DialectStrategy` 接口 + 后端插件模块；翻译项只在 `DIALECT_DIFFS` 登记并双测；清理预留实现或明确状态 |
| **L7 业务 SQLite 耦合** | 冻结基线：`sqlite3.connect` 1,538 次/660 文件；`PRAGMA` 776/456；`sqlite_master` 1,018/639；`INSERT OR REPLACE` 21/17；`AUTOINCREMENT` 343/148；`datetime('now')` 641/243；`?` 占位 16,910/1,127（含迁移与注释，真源见 `baseline-phase0.json`）。补充生产扫描快照：`meta/services` 6 文件 7 处直连（`audit_hash_chain.py:212`、`change_event_archive.py:176,331`、`confirmation_token_service.py:82`、`hu_consistency_service.py:509`、`message_recorder.py:203`、`permission_cache.py:205`）；`meta/api` 3 文件 11 处（`db_admin_api.py`、`unified_permission_api.py:207,232`、`intent_api.py` 注释） | 业务层绕过数据源抽象；新后端即使接入也会被 SQLite 语法/直连卡住；翻译层被迫兜底 | Phase 2/4 业务层清零；新增禁止；守卫按基线只降不升；差异优先修 SQL 而非加翻译 |
| **L8 测试基础设施** | `meta/tests/test_db_support.py:369` 动态加载 provider（良好种子），但 `:601` `_redirect_platform_sqlite_connect` 硬编码 `backend != 'pg'`；`meta/tests/conftest.py:301` `_pg_test_schema_cleanup`、`:2028` `_apply_sqlite_only_skips`、`:900/:2506/:2755` `resolve_test_backend() != BACKEND_SQLITE`；`meta/tests/pg_test_provider.py` 1,387 行 duck-typed；`scripts/lint_tests.py:1492` 读取 `TEST_DB_BACKEND`；CI `tests.yml` `backend-pg` 仅 5 个文件（`:168-172`），`backend-pg-strict` `continue-on-error: true`（`:178-234`） | 新后端要改 conftest/lint/CI；skip/就绪清单与实现耦合；strict 非阻塞导致兼容债不可见 | 正式 `BackendTestProvider` Protocol；生成 manifest；conftest/lint/CI 只消费 manifest；CI 矩阵由 profile/manifest 派生 |
| **L9 运维/脚本** | `meta/core/pg_ops.py:628` 通用 `dispatch_backend` 位于 PG 命名模块；`scripts/lib/pg_ops_common.sh` 名为 PG 专用；`scripts/backup_db.py:58`、`scripts/recover_db.py:437`、`scripts/health-check.sh:260`、`scripts/service_manager.py:1931` 存在 PG 分支/直接 import PG 函数 | 新后端要复制脚本分支或改 PG 模块；通用门面命名误导 | `meta/core/db_ops.py` 中性门面 + `OpsProvider` 插件；PG 实现独立模块并保留兼容别名；shell helper 中性命名 |
| **L10 命名/环境/角色** | `meta/core/db_backends.py` 核心内嵌 `ENV_RUNTIME_PG_DSN='PG_DSN'`、`ENV_TEST_PG_DSN`、`ENV_TEST_PG_COMPAT` 等 PG 名称与 PG role DSN 映射；`scripts/lib/pg_ops_common.sh` 的 `mask_pg_dsn` | PG 名称进入通用契约核心，新后端易复制 PG 模式；环境变量命名不统一 | Profile 声明 env 名/别名/role 映射；PG 名称作为 profile 数据；通用门面提供 `mask_dsn` 等中性接口 |

### 3.3 泄漏面优先级

| 优先级 | 项 | 理由 |
|---|---|---|
| P0 | L2 运行时 import tests、L8 manifest/CI、L9 `db_ops` 门面、L1 注册表拆分 | 直接破坏分层/扩展边界，且改动范围可控 |
| P0 | L3/L4/L5 能力位分派 + L7 新增守卫 | 新后端接入必改点；先建立“不再新增分支”的棘轮 |
| P1 | L6 DialectStrategy 插件化、L10 命名中性化 | 影响长期维护成本，可与 Phase 2–4 并行 |
| P1 | L7 存量业务清零 | 属 Phase 2/4 主线，按基线只降不升 |

---

## 4. 目标接缝与接口设计（对应 spec §3.11.2）

### 4.1 Provider 契约（建议命名，最终以代码评审为准）

| 契约 | 职责 | 关键方法/属性（示意） | 现有对应物 |
|---|---|---|---|
| `BackendProfile` / `BackendCapabilities` | 声明后端身份、状态、env/DSN 命名、版本下限、测试隔离形态、能力位 | 现有字段 + `provider_entry` / `manifest_ref` / `support_tier` | `meta/core/db_backends.py:180-304` |
| `DialectStrategy` | 占位符/字面 `%`、类型映射、冲突/自增语义、结果类型归一、introspection、错误语义 | `translate_sql`、`normalize_param`、`introspect_*`、`map_type` | `sql_adapters.py` 内各 Adapter 的翻译逻辑 |
| `SchemaDDLProvider` | 对象模型 → 后端 DDL、快照文件名、`--check` | `render_table` / `render_index` / `snapshot_name` / `check` | `schema_generator.py` 的 `is_postgres` 分支 |
| `IsolationPolicyProvider` | 租户隔离策略/角色/权限/审计对象生成与校验 | `render_policies` / `audit_isolation` / `isolation_mechanism` | `tools/gen_rls_policies.py`、`pg_rls.py` |
| `OpsProvider` | 迁移、备份/恢复、健康检查、发布前校验、角色管理 | `migrate` / `backup` / `restore` / `health` / `verify_release` | `pg_ops.py`、`backup_db.py`、`recover_db.py`、`service_manager.py` |
| `BackendTestProvider` | 测试隔离生命周期、preflight、清理、seed/模板、兼容对象安装 | `preflight` / `make_ds` / `cleanup_all` / `sweep_orphans` / `install_compat` | `meta/tests/pg_test_provider.py`（duck-typed） |

### 4.2 设计约束

1. **Provider 发现单一真源**：profile 声明入口或按命名约定加载，但只能在契约模块登记一次；缺 provider / 能力声明未知 → fail-closed。
2. **能力位优先于后端名**：调用方问 `capabilities.advisory_lock` / `capabilities.isolation_mechanism` / `capabilities.test_isolation`，不写 `if backend == 'pg'`。
3. **白名单模块**：确实需要后端特有实现时放入 `BACKEND_SPECIFIC_MODULE_ALLOWLIST` 登记的模块（如迁移内部、测试 provider、PG 运维实现）；守卫需全仓扫描白名单外出现后端专用分支/字面量。
4. **生成物不手改**：per-backend manifest、`generated_schema_*.sql`、`generated_rls.sql`、`docs/specs/INDEX.md` 均由生成器产出并 `--check`。
5. **运行时/测试分层**：`meta/core/**`、`meta/services/**`、`meta/api/**` 不得 import `meta.tests.*`；测试注入走显式入口。
6. **契约测试含 fake backend**：用最小 `experimental` 假后端验证“仅加插件不改核心”的扩展缝；`supported` 缺必备能力/隔离 provider 必须被拒绝。
7. **不追求最低公共分母**：允许 provider 暴露后端特有优化；不可移植 SQL 由 `DIALECT_DIFFS` 有界登记并双测，不靠翻译层掩盖语义差。

---

## 5. 新增 DB 类型成本模型（对应 spec §3.11.3）

> 以下为**数量级估算（人日）**，不是承诺；假设：团队熟悉目标引擎、驱动可用、不改变租户隔离红线、不包含业务功能开发。实际以立项评审与试点结果校准。

### 5.1 两级准入

| 级别 | 目标 | 必须具备 | 禁止 | 量级（SQL 类、有可用驱动） |
|---|---|---|---|---|
| `experimental` | 开发/测试评估：验证方言、DDL、迁移、测试隔离可行性 | Profile + Adapter/DialectStrategy + SchemaDDLProvider + BackendTestProvider（schema/临时库隔离）+ 基础契约测试 | 生产 `DB_BACKEND` 选中；对外承诺；进入主 CI 阻塞门禁 | 约 5–12 人日 |
| `supported` | 生产可用 | experimental 全部 + `REQUIRED_SUPPORTED_CAPABILITIES` 全满足 + IsolationPolicyProvider（数据库级强制隔离，等价 RLS 红线）+ OpsProvider（备份/恢复/健康/迁移/发布/CI）+ 全量测试适配与 strict 门禁 + 运维演练 | 无数据库级强制隔离；应用谓词/兼容视图冒充；放宽 PG RLS/角色红线；跳过 strict/CI | 约 15–45 人日；无原生行级隔离需另立隔离架构，不在本估算内 |

### 5.2 分组件估算

| 组件 | experimental | supported 增量 | 成本驱动 |
|---|---|---|---|
| 契约注册与 Profile/能力声明 | 0.5–1.5 | 0–0.5 | 能力核实与契约测试，不是写注册表 |
| Adapter + DialectStrategy | 2–5 | 1–3 | 占位符/类型/事务/保存点/错误语义/introspection；驱动成熟度 |
| SchemaDDLProvider + 快照/`--check` | 1–3 | 1–2 | 复合唯一键、索引、IDENTITY/序列、视图、约束、类型严格性 |
| Migration runner 适配 | 1–3 | 1–3 | DDL 锁、基线装载、迁移兼容检查、回滚策略 |
| IsolationPolicyProvider（隔离安全） | —（experimental 不做生产隔离） | 3–8（有原生 RLS 等价能力）；否则阻塞 | 策略生成、角色/权限、跨租户矩阵与红队、越权审计 |
| BackendTestProvider + 测试清单/跳过适配 | 2–5 | 3–10+ | 与现有 SQLite/PG 测试债务重叠度；全量 1,696 白名单/465 含跳过文件的适配不是固定值 |
| OpsProvider + 运维/CI/发布 | — | 2–6 | 备份恢复演练、健康检查、doctor、发布产物链、CI service、槽位隔离 |
| 文档/spec/runbook/演练记录 | 0.5–1 | 0.5–1 | 更新真源引用与快照说明 |

### 5.3 场景判断

| 场景 | 判断 |
|---|---|
| **PG 协议兼容的 SQL 引擎** | Adapter/工具链可大量复用，experimental 约 3–8 人日；但 RLS 语义、系统目录、锁、DDL 差异必须逐项验证，`supported` 仍按上表走隔离/运维/CI 闭环，不能因“协议兼容”免检 |
| **独立 SQL 引擎，具备数据库级行级隔离等价能力** | experimental 约 5–12 人日；`supported` 约 20–50 人日（Adapter/DDL/RLS/ops/全量测试均需新建） |
| **无数据库级强制隔离能力的 SQL 引擎**（如 MySQL/MariaDB 当前未见与 PG RLS FORCE 等价的内置行级强制能力） | 不能按本契约升 `supported`；若要支持，必须另立“隔离架构变更”spec（如 schema-per-tenant silo 或独立安全层），成本不按方言适配估算，且不得降低 PG 红线 |
| **非关系型/非 SQL 存储**（文档/KV/搜索等） | 不在当前 SQL/RLS 契约范围内，需另立持久化契约；不纳入本成本模型 |

### 5.4 降低未来增量成本的杠杆（按收益排序）

1. **契约与 provider 插件化（Phase 1.6）**：新后端只改插件目录 + 注册 profile，不改核心分派；契约测试（含 fake backend）替代人工回归。
2. **生成 per-backend test manifest**：把 1,696 白名单 / 2,401 跳过项从手工常量变为生成物，新增后端只生成/消费清单，避免手改巨型元组与漂移。
3. **测试隔离 provider 标准化**：统一 per-case schema/database/temp 隔离接口与清理协议，复用 conftest/CI 编排。
4. **能力矩阵与两级准入**：`experimental` 低成本试错，`supported` 才投入隔离/运维/全量适配；避免“半支持”长期漂移。
5. **清理 SQLite 语法债务与翻译层 sunset（R7 / Phase 4–5）**：存量债务越低，新后端方言适配越接近“可移植子集 + 少量差异”。
6. **方言差异登记有界化**：`DIALECT_DIFFS` 每条带 owner / 测试 / 里程碑，防止翻译层线性膨胀。
7. **不引入最低公共分母 SQL / 全量 ORM 重写**：行业经验显示 ORM/方言抽象能降低接入成本，但无法消除隔离、DDL、事务与运维差异，且会与 523 表 / 1,127 文件 raw SQL 现状冲突。

### 5.5 明确不做

- 不承诺“任意数据库开箱即用”；
- 不为降低新后端成本而削弱 PG 的 RLS/角色/事务红线；
- 不维持多生产引擎双主；
- 不把 Phase 1.6 变成 PG 主线的前置阻塞（并行推进，PG 主线优先）。

---

## 6. 证据与来源

### 6.1 行业资料（WebFetch，2026-12-28）

- SQLAlchemy 2.0 Core Internals — Dialect API：https://docs.sqlalchemy.org/en/20/core/internals.html
- Django Databases reference：https://docs.djangoproject.com/en/stable/ref/databases/
- Django Multiple databases：https://docs.djangoproject.com/en/stable/topics/db/multi-db/
- Rails `ActiveRecord::ConnectionAdapters::AbstractAdapter`：https://api.rubyonrails.org/classes/ActiveRecord/ConnectionAdapters/AbstractAdapter.html
- PostgreSQL Row Security Policies：https://www.postgresql.org/docs/current/ddl-rowsecurity.html
- AWS Well-Architected SaaS Lens — Tenant isolation：https://docs.aws.amazon.com/wellarchitected/latest/saas-lens/tenant-isolation.html

### 6.2 仓库内真源与基线

- 契约与注册表：`meta/core/db_backends.py`（15,911 行；核心 1–636 行；`TEST_READY_FILES` 1,696 项、`SQLITE_ONLY_TESTS` 2,401 项、`SQLITE_ONLY_SCAFFOLDS` 18 项、`SQLITE_ONLY_PATTERNS` 7 项、`DIALECT_DIFFS` 18 项、`TEST_COMPAT_OBJECTS` 6 项、`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 4 项）
- 冻结基线：`docs/specs/spec-tenant-pg-rls-2026-12-16/baseline-phase0.json`（2026-12-16；生产文件扫描 2,023；租户表 486 / 平台 26 / 豁免 7 / 共 523；`sqlite3.connect` 1,538 次/660 文件；SQLite 语法计数见 §3.2 L7）
- 既有研究：[research-multi-db-compat-2026-12-16.md](./research-multi-db-compat-2026-12-16.md)、[research-head-products-2026-12-16.md](./research-head-products-2026-12-16.md)、[research-head-products-dev-ops-infra-2026-12-17.md](./research-head-products-dev-ops-infra-2026-12-17.md)
- 测试与 CI 快照：`meta/tests/test_db_support.py`、`meta/tests/pg_test_provider.py`、`meta/tests/conftest.py`、`scripts/test_entry.py`、`scripts/lint_tests.py`、`.github/workflows/tests.yml`
- 运行时与运维快照：`meta/core/datasource.py`、`meta/core/app_builder.py`、`meta/server.py`、`meta/core/schema_generator.py`、`meta/core/migration_runner.py`、`meta/core/sql_adapters.py`、`meta/core/db_health_monitor.py`、`meta/core/pg_ops.py`、`scripts/lib/pg_ops_common.sh`、`scripts/backup_db.py`、`scripts/recover_db.py`、`scripts/health-check.sh`、`scripts/service_manager.py`

---

## 7. PG/SQLite 单一事实（SSOT）重复面取证（2026-12-28 快照）

> 本节为证据附录，决策与红线见 [spec.md §3.11.4](./spec.md#3114-pgsqlite-单一事实ssot审视与架构准备) 与 Phase 1.6 WP1–WP11。行号/计数均为 **2026-12-28** 快照，实现时以代码真源为准。

### 7.1 取证矩阵（S1–S10）

| 编号 | 事实域 | 重复/泄漏证据（2026-12-28） | 漂移/风险点 |
|---|---|---|---|
| **S1** | 后端身份/角色/env/DSN | `meta/core/db_backends.py:33` 通用核心 import `meta.core.pg_rls` 的 `MIN_PG_VERSION`/`ROLE_APP`/`ROLE_MIGRATOR`/`ROLE_OPS`；`:124-165` 内嵌 `PG_DSN`、`META_MIGRATOR_DSN`/`META_APP_DSN`/`META_OPS_DSN`、`ENV_TEST_PG_*` 与槽位 env，`allowed_dsn_env_names()` 并入 PG 角色 DSN；`sql_adapters.py:2276` 直读 `PG_DSN`，`:2285-2297` 内嵌 `PG_APP_NAME`/`PGDATABASE`/`PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD` 默认值；`migration_runner.py:124-138` 硬编码 `PG_BASELINE_SCHEMA_PATH`/`PG_BASELINE_RLS_PATH`/`PG_MIGRATION_*`；`pg_ops.py:42` 硬编码 `PG_RLS_ARTIFACT_REL`；`scripts/lib/pg_ops_common.sh:49-64` 硬编码 `pg`/`sqlite`/`PG_DSN`/`mask_pg_dsn` | 通用契约核心反向依赖 PG 专有模块；PG env/角色规则多处复制，新增后端需改通用核心 |
| **S2** | 结构 YAML → 各后端 DDL 快照 | `schema_generator.py:458-475` 双份 `TYPE_MAPPING`/`PG_TYPE_MAPPING`；`:479-486` `dialect`/`is_postgres` 及 16 处分支（`:540/:559/:571/:615/:637/:800/:802/:815/:821/:826/:943/:947/:955/:1021/:1052`）；`_sql_check`（`:489-500`）`dialect != 'sqlite'` 时 `return None`；`SchemaMigrator` `sqlite_master`/trigger 分支 `:1385/:1450/:1575` 与 `pg_indexes` `:1834`；`sync_schema.py:35-36` 硬编码两份快照路径、`:491` 分支；消费方硬编码 `generated_schema.sql`：`identity_contract.py:733`、`unique_constraint_plan.py:325/334`、`tm_masterdata_lint.py:150`、`wms_masterdata_lint.py:20`、`rebuild_tenant_views.py:24`、`test_entry.py:1750`；profile 已声明 `schema_snapshot_name`（`db_backends.py:227/269/300`）与 `schema_snapshot_path()`（`:15573`） | **PG DDL 静默省略 enum CHECK**；快照名/路径存在两份声明；消费方绕过 profile |
| **S3** | 方言翻译与禁用规则 | `DIALECT_DIFFS` 18 条（`db_backends.py:311-493`）`impl` 为自由文本；`sql_adapters.py` 3,380 行含 `SQLiteAdapter:1338`、`MySQLAdapter:1911`（预留半成品）、`PostgreSQLAdapter:2155`；`PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（`sql_adapters.py:53-59`）含会话级 `SET`、`RESET`/`DISCARD`、advisory lock；`PG_INCOMPATIBLE_SQL_PATTERNS`（`db_backends.py:498-510`）含 `AUTOINCREMENT`/`PRAGMA`/`sqlite_master`/`INSERT OR`/`datetime('now')`/`strftime`/`SET`/advisory lock 但**缺 `RESET`/`DISCARD`**；`migration_runner.py:36/256/262` 的 `pg_compat` 只消费后者 | **已发生漂移**：迁移可绕过会话级 `RESET`/`DISCARD` 检查；`DIALECT_DIFFS` 无测试绑定 |
| **S4** | 运行时工厂/启动/健康 | `datasource.py:726-731` 字面量 `_DIALECT_TO_BACKEND`；`:754-759` 运行时 import `meta.tests.test_db_support`；`:764` `if backend == BACKEND_PG`；`:791` 断言实际 dialect；`app_builder.py:7` 导入后端常量，分支 `:49/:182/:335/:757/:832/:852`，`sqlite3.connect` `:795/:1023`；`server.py:507` `_is_pg`，分支 `:509/:516/:531/:571/:576/:584/:590/:596/:732`，`sqlite3.connect` `:283/:306/:340/:400/:522`；`db_health_monitor.py:388-390` `_runtime_backend_is_pg()`，分支 `:398/:420` | 运行时反向 import 测试包；启动/健康分支散落，新增后端需改多处核心 |
| **S5** | 迁移策略 | `migration_runner.py:124-126` 基线路径，`:132-138` 锁/超时 env 默认值，`:152` `PG_MIGRATIONS_TABLE`，`:324` `is_postgres` 及分支 `:331/:411/:972/:1485/:1664/:2091-2168`；`:1475` 硬编码 `SELECT set_config('app.tenant_id', '1', true)` 而非 `pg_rls.GUC_TENANT_ID`（`pg_rls.py:24`）；CLI `--db-backend` 帮助文案固定 `sqlite/pg`；`migration_policy.py:22/24` 的 `PG_LEGACY_MAX_VERSION=585`/`PG_NEW_MIGRATION_MIN_VERSION=617` | GUC 名硬编码；CLI 未由注册表派生；PG 策略与迁移器耦合 |
| **S6** | 环境变量/路径/租户键 | profile 声明 `ENV_RUNTIME_SQLITE_PATH='SQLITE_DB_PATH'` + 别名 `ARCH_DB_PATH`（`db_backends.py:125-126`）与 `env_defaults`（`:244-248`），但字面量重复于 `db_path.py:30`、`bo_framework.py:112-116`、`item_location_contract.py:744`、`org_relation_contract.py:815-816`、`sql_config.py:100`、`bo_pick_service.py:40-41`、`hu_consistency_service.py:445`、`user_authenticate.py:43`、`auth_api.py:51`、`intent_api.py:44`、`permission_set_dimension_scope_api.py:418-419`、`service_manager.py:464/1687/1757/1806/1849/1951`、`test_entry.py:907/1467/1515-1516`；租户键硬编码于 `tenant_context.py:102/179`、`sql_adapters.py:726`、`tenant_sql_rewriter.py:42`、`tenant_sql_guard.py:74` | 已声明真源但消费方复制字面量，改名/新增别名需全仓改 |
| **S7** | 测试清单/基础设施 | `db_backends.py` 共 15,911 行：核心 1–636、测试清单 637–15,910；`TEST_READY_FILES` 1,696 项（`:637`）、`SQLITE_ONLY_TESTS` 2,401 项（`:2471`）、`SQLITE_ONLY_SCAFFOLDS` 18 项（`:15393`）、`SQLITE_ONLY_PATTERNS` 7 项（`:15519`）、`TEST_COMPAT_OBJECTS` 6 项（`:519`）；消费方 `test_entry.py:1781-1837`、`conftest.py:2028-2047`、`lint_tests.py:179/186/908/934/1492`；`test_db_support.py:360-381` 动态加载 provider，`:601` 硬编码 `backend != 'pg'`；`pg_test_provider.py` 1,387 行 duck-typed；`conftest.py:301` `_pg_test_schema_cleanup` 实为通用非 SQLite 清理，`:900/:2506/:2755` 按 `resolve_test_backend() != BACKEND_SQLITE` 分支；CI `tests.yml:168-172` 手写 5 文件清单，`:178-234` strict job `continue-on-error: true` | 1.5 万行手工元组；新增后端需手写巨型清单；strict 非阻塞 |
| **S8** | 运维/脚本 | `pg_ops.py:628` 的通用 `dispatch_backend` 位于 PG 命名模块；`pg_ops_common.sh` 全 PG 命名并含 `mask_pg_dsn`（`:64`）、硬编码 `pg`/`sqlite`（`:53`）；`backup_db.py:58/242/275`、`recover_db.py:437/461/608`、`health-check.sh:260/359`、`service_manager.py:1918-1931` 有 PG 分支或直接 import PG 函数 | 运维门面/脚本命名与实现绑定 PG，新增后端需改脚本 |
| **S9** | 生成物/文档 | `sync_schema.py:35-36` 认识两份快照名；`pg_ops.py:42` 认识 RLS 产物路径；`docs/specs/INDEX.md` 为生成物；本 spec/research 计数为快照说明 | 生成物清单散落，无统一循环 `--check` |
| **S10** | 测试语义/兼容债 | PG 兼容对象无条件安装（§3.12 #7）；strict job 非阻塞（`tests.yml:178-234`）；2,401 条 SQLite-only skip 登记；后端相关测试分支散落 conftest/lint | 静默跳过/兼容债可能造成假绿 |

### 7.2 关键漂移结论

1. **规则双份已漂移**：`RESET`/`DISCARD` 仅在运行时 `PGBOUNCER_FORBIDDEN_SQL_PATTERNS` 存在，迁移 `pg_compat` 消费的 `PG_INCOMPATIBLE_SQL_PATTERNS` 缺失（S3）——应合并为单一规则源，运行时与迁移共用。
2. **PG DDL 静默丢约束**：`_sql_check` 在 `dialect != 'sqlite'` 时返回 `None`，PG 快照无 enum CHECK（S2）——须显式渲染或登记 `DIALECT_DIFFS` 并配双后端测试，禁止静默丢弃。
3. **依赖方向倒置**：通用契约核心 import PG 专有模块（S1）；运行时 `datasource` import 测试包（S4）——应拆通用核心与 PG profile、测试注入走显式入口。
4. **手工清单规模失控**：`db_backends.py` 15,911 行中 15,274 行为测试清单（S7）——应生成 per-backend manifest 并 `--check`。
5. **启动/健康/迁移/运维后端分支散落**（S4/S5/S8）——新增后端成本主要来自这些分派点与测试债务，而非 SQL 方言本身。

### 7.3 与成本模型的对应

- S1/S4/S5/S8 的收敛直接降低 §2/§5 中“Adapter/DialectStrategy”“Migration runner 适配”“OpsProvider”“测试清单适配”的增量成本；
- S7 生成化把新后端测试适配从“手改巨型常量”变为“生成/消费 manifest”；
- S2/S3 的规则单一化避免新后端重复实现翻译/DDL 分叉；
- WP10 fake backend 契约测试用于验证“只加插件不改核心”的成本承诺，是 `experimental` 5–12 人日估算的验收锚点。
