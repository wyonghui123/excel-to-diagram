# 多 DB 兼容方案研究（SQLite + PostgreSQL 双后端过渡期）（2026-12-16）

> 定位：本文是 [spec.md](./spec.md) 的**证据附录**，记录业界多数据库兼容方案的调研与在本仓库的适配判断；**不单独作为决策真源**。决策落在 spec §2 ADR R7/R8、§3.11–§3.13 与 Phase 1.5。
> 背景：路线 B 目标引擎为 PostgreSQL + RLS；Phase 1 通过「适配器方言翻译」让 G1 三套核心测试在 SQLite/PG 双后端全绿，同时暴露了测试入口、CI、运行时启动、部署/备份/巡检仍按单 SQLite 文件假设。本文回答：**有没有成熟的多 DB 兼容方案可选，以及该选哪条**。
> 基线规模（`phase0-decisions.md`，2026-12-16 快照）：523 表（租户表 486）；`sqlite3.connect` 1538 处 / 660 文件；`PRAGMA` 776 处 / 456 文件；`sqlite_master*` 1018 处 / 639 文件；`?` 占位符 16910 处 / 1127 文件；`INSERT OR REPLACE` 21 处 / 17 文件；`AUTOINCREMENT` 343 处 / 148 文件；`datetime('now')` 641 处 / 243 文件。

---

## 1. SQLite 与 PostgreSQL 的不可忽视差异

| 维度 | SQLite | PostgreSQL | 对兼容方案的含义 |
|---|---|---|---|
| 类型系统 | 动态类型，比较宽松（text 可和 integer 比较） | 强类型，`text = integer` 直接报错 | 翻译器无法兜住类型不匹配；必须在 SQL/参数层约束（本次 G1 已踩：`doc_ref_id`/`source_id`） |
| SQL 方言 | 自有一批函数与语法：`IFNULL`、`GROUP_CONCAT`、`datetime('now')`、`julianday`、`rowid`、`PRAGMA`、`sqlite_master`、`INSERT OR REPLACE`、`AUTOINCREMENT` | `COALESCE`、`string_agg`、`now()/CURRENT_TIMESTAMP`、序列/IDENTITY、`ON CONFLICT` | 双后端要么统一子集+helper，要么维护翻译表 |
| 分组/子查询严格性 | 宽松（允许未分组列出现在相关子查询） | 严格（`GroupingError`） | 翻译层无法改写语义；只能修 SQL（本次 G1 `hu_consistency`） |
| 自增与回填 | `rowid`/`lastrowid` 隐式 | `IDENTITY`/序列 + `RETURNING` | 需要 adapter 统一 `lastrowid` 语义 |
| Upsert | `INSERT OR IGNORE/REPLACE` | `ON CONFLICT ... DO UPDATE/NOTHING` | 语义不完全等价（REPLACE=删+插） |
| 事务/错误恢复 | 单条语句失败不影响后续 | 事务内语句失败会中止事务（需 SAVEPOINT 才能对齐） | 适配器需要 SAVEPOINT；这是 G1 已做的兼容层 |
| 并发/锁 | 单写者/文件锁 | MVCC/行锁/advisory lock | 锁与多实例单例语义不能照搬文件锁 |
| 安全 | 无 RLS | RLS/FORCE/角色权限 | 两后端长期并存意味着租户安全模型长期不一致（与路线 B 冲突） |
| 生态/备份 | 文件复制、`sqlite3 .backup` | `pg_dump`/WAL/PITR | 运维脚本必须按后端分派 |

**结论**：SQLite 与 PG 的差异不只在语法，更在**类型严格性、事务错误语义、并发模型、安全模型、运维模型**。任何“多 DB 兼容”方案，如果只做 SQL 文本翻译，必然要持续打补丁且存在语义差；兼容策略应服务于**过渡窗口**，而不是长期双主。

---

## 2. 业界常见做法（方案族）

| 方案族 | 代表 | 做法 | 优点 | 局限 |
|---|---|---|---|---|
| **A. 薄适配器 + 方言翻译层** | 自建 `DataSource`/Adapter；小团队双后端产品常见；本次 G1 路线 | 业务保持 SQLite 方言（`?`、部分函数），PG adapter 翻译 | 业务零改动，G1 最快；已有 `sql_adapters.py` | 翻译范围无界，语法/类型/语义差异逐个补；容易掩盖真实 PG 兼容性（需 strict 模式） |
| **B. ORM / 统一 SQL 表达式 + 迁移框架** | SQLAlchemy Core/ORM + Alembic（Python 主流）；Prisma/Drizzle/TypeORM（TS，按 provider）；Hibernate `Dialect`；2026 年仍有新库主打“一份代码跑 PG+SQLite”（如 `yara-orm`、Rust `diesel-dualdb`、`dbkit-rs` 的 `Any` 驱动） | 模型/Criteria 表达查询，dialect 生成目标 SQL | 多后端兼容的正统方案；连接池/类型/迁移体系完整 | 本仓库 523 表、1127 文件 raw SQL、16,910 占位符全量重写成本极高；动态表名/复杂报表 SQL 难以表达 |
| **C. SQL 转译器（AST 级）** | `sqlglot`（30+ 方言，解析/转译/优化/自建表达式）；`libsqlglot`（Rust 绑定） | 标准/SQLite SQL 解析为 AST，再按 PG 方言生成 | 比正则翻译可靠得多；本仓库已有 `sqlglot`（`tenant_sql_rewriter` 使用） | 转译≠语义等价（类型、聚合严格性、锁、错误语义仍需处理）；运行时解析有成本，可缓存 |
| **D. 可移植 SQL 子集 + 能力 Profile + 仓储 helper（纪律型）** | 许多跨库产品的事实做法：统一 ANSI 子集；分页/upsert/布尔/日期/字符串/自增/错误映射收敛到少数 helper/适配器；CI 双后端契约测试 | 禁止业务新增方言专有语法；差异集中枚举 | 不引入重框架；可与现有架构、YAML 生成器共存；差异有界且可审计 | 需要 lint/评审纪律；存量 SQLite 专有语法要按冻结基线逐步清理 |
| **E. 每后端独立 Repository 双实现** | 领域仓储接口 + `SqliteXxxRepo`/`PgXxxRepo` | 各后端写原生最优 SQL（PG 可用 RLS/ON CONFLICT/窗口） | 不互相妥协；适合差异大或热路径模块 | 双份实现/双份测试，不适合全量铺开 |
| **F. 兼容代理 / 兼容端点** | Babelfish for PostgreSQL（AWS 开源，T-SQL + TDS 协议端点，实现于 PG 扩展）；部分商业库提供兼容模式 | 在 PG 前模拟另一种数据库协议/语法 | 对 SQL Server→PG 迁移有效 | **没有成熟的 SQLite→PG 兼容层**；SQLite 是库内嵌引擎，无服务协议；自建 proxy 等于重造 F 且不可靠 |
| **G. 单引擎化（用真实 PG 替代 SQLite 的本地/测试）** | Docker `postgres` service；`pytest-databases`（Docker/Podman 或本地 embedded PG）；Go `embedded-postgres`、Node `embedded-postgres`/`miniPG`；`PGlite`（WASM PG，JS 侧） | 本地/CI/测试统一跑真 PG；SQLite 仅留极快纯单测或只读开发快照 | 从根上消除双轨漂移，测试/生产同引擎 | 本地启动成本；`PGlite` 是 JS/WASM 不适合本 Python 后端；便携 PG/容器可接受（本机已有 `D:\pg`） |

参考链接见文末 Sources。

---

## 3. 在本仓库的适配评估

判定维度：改造成本（与 §1 基线规模匹配）、能否与现有 YAML→DDL 生成器/迁移基线共存、安全与漂移风险、对 Phase 2–5 的支撑。

| 方案 | 适配判断 | 风险 | 结论 |
|---|---|---|---|
| A 手写适配器翻译 | 已在 G1 证明能跑通三套核心测试；但继续无限扩翻译表会变成“自建 SQL 方言编译器”，且掩盖类型/严格性/语义差异 | 中高（长期维护、假绿） | **仅作过渡层**，必须配合 D、C、strict 模式与 sunset |
| B SQLAlchemy 全量 ORM | 523 表 + 1127 文件 raw SQL，全量迁移不现实；与 YAML schema 生成器/392 迁移历史并存成本高 | 极高 | **不采用全量**；新模块如确有需要可局部使用 SQLAlchemy Core 做表达式构造 |
| C sqlglot 转译 | 仓库已依赖 sqlglot；把 adapter 中正则翻译替换为“解析→按目标方言生成”可提升可靠性；但无法解决类型严格性与事务语义 | 中 | **作为 adapter 内部方言引擎增强**，不是独立方案；保留测试覆盖 |
| D 可移植 SQL 子集 + helper + 双后端测试 | 与现有架构最契合；把差异收敛为可枚举清单；G1 已做的翻译/SAVEPOINT/列限定/日期归一可登记为“过渡兼容层清单”；配 lint 阻止新增 SQLite-only 语法 | 低中 | **采用（过渡期主策略）** |
| E 后端独立仓储 | 适合少数差异大/性能敏感模块；不适合全量 | 中 | **作为 D 的补充**：统一接口 + 可移植默认实现 + 白名单 backend-specific hooks |
| F 兼容代理 | 无成熟 SQLite→PG 兼容网关；Babelfish 仅 T-SQL/TDS | — | **不采用** |
| G 单引擎化 | 长期终态（路线 B R1/R6）；CI 用 `postgres:17` service，本地可用便携 PG；SQLite 保留快速单测/只读过渡 | 低（短期配置成本） | **Phase 4/5 目标**；Phase 1.5 起 CI 先跑 PG job |

### 建议结论（写入 spec R7）

1. **战略**：不再追求“长期双 DB 等价兼容”。目标引擎 PG ≥ 15；SQLite 只保留过渡期开发/测试 profile，Phase 4 默认 PG，Phase 5 退役。
2. **过渡期策略**：D + A + C 组合——
   - 业务 SQL 只写“可移植 SQL 子集”（ANSIC + `?` 占位由 adapter 翻译）；禁止新增 SQLite 专有语法（`PRAGMA`、`sqlite_master`、`rowid`、`sequential` 语义、`INSERT OR REPLACE`、`AUTOINCREMENT`、`datetime('now')`、`IFNULL` 等），存量按 Phase 0 冻结基线只降不升；
   - 所有已存在的方言差异登记为**有界列表**（见 spec §3.12 与 Phase 1 已列翻译清单），每条必须有双后端测试；优先用 sqlglot AST 重写替代脆弱正则；
   - 新模块允许在统一接口后提供少量 backend-specific 仓储实现，但需登记与双测；
   - SQLite/PG 双后端契约测试 + strict 模式（关闭测试兼容对象）作为 Phase 4 门禁。
3. **不做的事**：不全量迁移 SQLAlchemy ORM；不引入 SQLite→PG 兼容代理；不让“翻译层”无限膨胀为长期双主。
4. **单引擎化路径**：CI 先用 `postgres:17` service 跑租户套件（Phase 1.5），本地/测试默认在 Phase 4 切 PG；SQLite 只留在快速纯单测与只读 profile。

---

## 4. 与 spec 其他部分的关系

- 与 §2 R1（PG 为目标引擎、SQLite 过渡只读 profile）一致；R7 把“过渡期怎么兼容”写成可执行策略。
- 与 §3.10 SSOT 矩阵配套：新增“测试后端/兼容开关”“部署实例 DB 声明”事实行，避免多处硬编码。
- 基础设施差距细化见 spec §3.12（测试）与 §3.13（部署/运维），执行落在 Phase 1.5（门禁 G1.5）与 Phase 4/5 收口。

---

## Sources

- [sqlglot API documentation](https://sqlglot.com/sqlglot.html)
- [SQLAlchemy Features (Core vs ORM)](https://www.sqlalchemy.org/features.html)
- [SQLAlchemy 2.0 Documentation](https://www.sqlalchemy.org/docs/)
- [Django — Multiple databases](https://docs.djangoproject.com/en/stable/topics/db/multi-db/)
- [Rails Guides — Multiple Databases with Active Record](https://guides.rubyonrails.org/active_record_multiple_databases.html)
- [Babelfish for PostgreSQL — Documentation](https://babelfishpg.org/docs/)
- [Babelfish for PostgreSQL — What is Babelfish (presentation)](https://postgresconf.org/system/events/document/000/001/931/San_Jose_Babelfish_Final_Presentation.pdf)
- [PGlite — About](https://pglite.dev/docs/about)
- [pytest-databases — PyPI](https://pypi.org/project/pytest-databases/)
- [miniPG — PostgreSQL without Docker](https://dev.to/alanwest/how-to-run-postgresql-without-docker-minipg-works-like-sqlite3-no-pgvector-1klh)
- [yara-orm — PyPI (PostgreSQL + SQLite)](https://pypi.org/project/yara-orm/1.1.0/)
- [diesel-dualdb — crates.io (one query code on PostgreSQL and SQLite)](https://crates.io/crates/diesel-dualdb/0.1.0)
- [dbkit-rs — Docs.rs](https://docs.rs/crate/dbkit-rs/0.5.5)
- [embedded-postgres — Go package](https://pkg.go.dev/github.com/fergusstrange/embedded-postgres)
- [PostgreSQL `postgresql.conf` / psql tooling 官方文档（pg_dump/pg_restore/pg_isready）](https://www.postgresql.org/docs/current/app-pgdump.html)
