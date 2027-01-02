# Spec：PostgreSQL + RLS FORCE 迁移与租户护栏收敛（路线 B）

> 状态：草案（Phase 0 已执行；Phase 1 代码主体已落地 + 本地 PG 17.5 真实实例验证；G1 三套核心测试 PG/SQLite 双后端已全绿；已细化多 DB 兼容方案（ADR R7/R8、§3.11–§3.13）；Phase 1.5 P0 双后端基础设施已落地 + 本地 PG 空库 dry-run/备份恢复演练取证通过，G1.5 待评审；已细化 DB 类型逻辑中性化与新增后端成本模型（ADR R9、§3.11.2–§3.11.3、Phase 1.6）；已细化 PG/SQLite 单一事实（SSOT）审视与 Phase 1.6 工作包 WP1–WP11（§3.11.4）及子任务/接口/测试/DoD（§3.11.5）；2026-12-28 补充 DB 中性化与新增测试合规契约（§3.10 #17–#23、§3.11.2、§3.12.1）；业务层 `sqlite3.connect` 清零归 Phase 2/4；Phase 2+ 未开始）
> 日期：2026-12-16（2026-12-28 细化 R9 / §3.11.2–§3.11.5 / Phase 1.6 工作包与任务分解；补充 DB 中性化与新增测试合规契约）
> 范围：从「SQLite + 应用层三层防线」升级为「PostgreSQL + RLS FORCE 主防线」，含分期计划、门禁、角色模型、测试与运维要求。
> 关联文档：
> - [租户模型与多租户隔离方案（原 spec）](../spec-tenant-model-2026-11-17/spec.md)
> - [数据库原生多租户能力调研](../spec-tenant-model-2026-11-17/db-native-multitenancy-2026-11-21.md)
> - [头部平台多租户架构研究（第三轮）](../spec-tenant-model-2026-11-17/industry-research-platform-giants-2026-11-21.md)
> - [头部产品与一手资料补充研究（本轮）](./research-head-products-2026-12-16.md)（证据附录，**不是决策真源**）
> - [多 DB 兼容方案研究（SQLite + PostgreSQL 过渡期）](./research-multi-db-compat-2026-12-16.md)（证据附录，**不是决策真源**；结论落在 R7/R8 与 §3.11–§3.13）
> - [DB 类型逻辑中性化与新增后端成本研究（2026-12-28）](./research-db-neutralization-and-new-backend-cost-2026-12-28.md)（证据附录，**不是决策真源**；结论落在 R9、§3.11.2–§3.11.4 与 Phase 1.6；§7 为 PG/SQLite SSOT 取证）
> - [全量测试套件 PG 适配改造清单（基础设施 → 写法 → 套件）](./plan-full-suite-pg-adaptation-2026-12-18.md)（执行计划真源）
> - [测试套件 PG 适配复盘（2026-12-28）](./retro-test-suite-pg-adaptation-2026-12-28.md)（§8 为本次补充盘点的证据与优先级）
> - [Phase 0 基线快照](./baseline-phase0.json)（生成物，由 `meta/tools/pg_readiness_report.py` 产出）
> - [Phase 0 冻结规则与豁免/旁路决策记录](./phase0-decisions.md)
>
> **文档职责（SSOT 声明）**：本 spec 是 **PG + RLS 目标架构** 的唯一决策记录；原 tenant-model spec 继续作为 SQLite 时期 ADR/护栏与历史证据的真源（本 spec §1.3 只声明继承与变更，不复述其细节）；research 文档只保存对标证据，不新增决策。G0 批准后，若本 spec 与原 spec 在「目标引擎 / 运行时护栏」上冲突，以本 spec 为准；运行时事实以 §3.10 的事实归属矩阵为准。

---

## 0. 实现契约摘要（≤50 行）

1. **目标引擎**：PostgreSQL ≥ 15，Pool 模型（共享库 + 行级 `tenant_id` + RLS），保留 Silo（独立库/schema）演进空间。
2. **主防线**：每张租户表 `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` + 严格策略；应用层守卫降为第二道防线，不再承担正确性。
3. **三角色**：`meta_migrator`（owner/DDL/迁移）、`meta_app`（运行时，仅 DML，无 `BYPASSRLS`、非 owner）、`meta_ops`（平台运维，独立连接池 + 显式策略 + 审计）。应用角色回收 `TRUNCATE`/`REFERENCES`/`COPY`/DDL 权限。
4. **上下文契约**：每个工作单元 = 显式事务；事务开头 `SELECT set_config('app.tenant_id', %s, true)`（事务级）；禁止会话级 `SET`。策略用 `current_setting('app.tenant_id')::int` 且不带 `missing_ok`，缺上下文直接报错（fail-closed）。
5. **策略不复杂化**：租户策略只做 `tenant_id = 当前租户`；不在策略里做跨表查询/权限叠加（避免竞态与性能问题）；org/visibility/owner 仍在应用层。
6. **平台默认值**：仅显式白名单配置表允许租户**只读** `tenant_id = 0` 行（单独 `FOR SELECT` 策略）；写入只允许本租户；`tenant_id = 0` 的写入只归 `meta_ops`。
7. **数据模型**：沿用原 spec ADR-2/3/4；唯一键保持 `(tenant_id, 原唯一列)`；租户表索引以 `tenant_id` 为前导列；外键尽量复合 `(tenant_id, x_id)` 以降低引用完整性侧信道。
8. **迁移方式**：不重放 392 条历史 SQLite 迁移；PG 基线由 schema 生成器产出 + 数据 ETL；新迁移必须 PG 兼容并由生成器补齐 RLS。
9. **护栏收敛顺序**：先建 `pg_catalog` 审计 + 跨租户矩阵 + 红队套件（G3/G4 全绿并稳定一个发布周期），才退役改写器与大范围静态扫描。
10. **门禁**：G0 清点 → G1 PG 可跑 → G2 上下文 fail-closed → G3 RLS 覆盖率 100% → G4 全量测试/红队/性能通过 → G5 生产切换与旧护栏退役。
11. **不在本期**：分库分表/Citus、按租户加密、Oracle Application Containers、多区域容灾；按租户资源配额与噪声邻居治理列为并行工作流（§3.8），不阻塞安全主线但必须在 Pool 多租户放量前完成。
12. **红线**：G4 通过前不拆任何现有租户护栏；`meta_app` 永不授予 `SUPERUSER`/`BYPASSRLS`/owner；任何策略禁用/放宽必须走评审并在 `generated_rls.sql` 留痕。
13. **单一事实源**：表分类 = `meta/core/tenancy.py`；PG 角色/策略/GUC/白名单/版本下限/profile 默认值 = `meta/core/pg_rls.py`（Phase 1 已建）；多后端契约（后端名称、环境变量名、profile 注册表、能力矩阵、方言规则/白名单）= `meta/core/db_backends.py`（Phase 1.5 新建）；结构 = `meta/schemas/*.yaml`；`generated_schema.sql`、`generated_rls.sql` 为生成物禁止手改，`--check` 防漂移。本文中的角色名、策略名、`486/7/392` 等均为可读说明或基线快照，落地以代码真源与运行时集合为准（详见 §3.10）。
14. **多 DB 兼容策略（R7）**：不追求长期双 DB 等价兼容；过渡期采用「可移植 SQL 子集 + 薄适配器 + sqlglot AST 增强 + 双后端契约测试（strict 模式）」；新代码禁 SQLite 专有语法（冻结基线只降不升）；差异有界清单与兼容白名单只在契约模块登记并逐条双后端测试；不做全量 ORM 重写、不依赖兼容代理；Phase 4 默认 PG、Phase 5 退役 SQLite（§3.11）。
15. **双后端基础设施原则（R8）**：后端选择只认契约模块声明的入口——运行时 `DB_BACKEND` / 测试 `TEST_DB_BACKEND`（测试不隐式继承运行时后端）；profile 默认值启动期强制并 fail-fast；测试护栏禁止 PG 模式回落 SQLite；备份/恢复/巡检/迁移/部署必须提供 PG 等价能力并按后端分派；执行落在 Phase 1.5（门禁 G1.5）并收口于 Phase 4/5（§3.12–§3.13）。
16. **DB 类型逻辑中性化与新增后端成本（R9）**：后端差异只经契约模块与可插拔 provider 暴露（Profile/Capability、DialectStrategy、SchemaDDLProvider、IsolationPolicyProvider、OpsProvider、BackendTestProvider）；运行时禁止 import 测试模块，业务/启动/生成/迁移/运维禁止散落 `backend == 'pg'`（按能力位分派，白名单模块须守卫扫描）；测试就绪/跳过/兼容清单由生成器按后端产出 manifest 并 `--check`；新增后端分 `experimental`（仅开发/测试，量级 5–12 人日）与 `supported`（生产级，量级 15–45 人日起，必须自带等价隔离与运维/CI 闭环，不得放宽 PG 红线）；执行落 Phase 1.6（并行、不阻塞 PG 主线）（§3.11.2–§3.11.3）。

---

## 1. 背景与现状（带证据）

### 1.1 现状

- 运行时：Flask + Waitress + SQLite（Pool，单库），元数据 YAML 驱动（`meta/schemas/*.yaml`），生成物 `meta/schemas/generated_schema.sql`。
- 租户表分类：`meta/core/tenancy.py`（`TENANT_SCOPED_TABLES` 反向默认、`PLATFORM_TABLES`、`EXEMPT_TABLES`）；`tools/gen_tenant_tables.py`（既有路径）生成 `meta/core/tenant_tables_generated.py`，2026-12-16 基线快照：租户表 486 / 平台表 26 / 豁免 7 / 平台视图 1 / schema shared 4 / 共 523 表（**真源为运行时集合与 `baseline-phase0.json`，后续变化不修文档数字**）。
- 应用层三层防线：
  1. `TenantIsolationInterceptor`（读注入 `tenant_conditions`、写强制/校验、读单条 404、写跨租户 403）。
  2. `meta/core/tenant_sql_guard.py`（`tenant_condition` / `apply_tenant_scope` / `tenant_exists` 等）。
  3. `meta/core/tenant_sql_rewriter.py`（sqlglot 纯函数改写器；`TENANT_SQL_REWRITE` 默认 `shadow`，`enforce` 可 fail-closed）。
- 上下文与兜底：`meta/core/tenant_context.py`；`current_tenant_id()` 无上下文默认回落租户 `1`；`TENANT_REQUIRE_CONTEXT` 默认 `0`；`system_scope` 审计旁路已有。
- 静态护栏：`meta/tests/service/tenant/` 下 `test_tenant_paths_all.py`（字面量/动态/写语句扫描 + 基线账本/指纹/按文件快照 + ALLOWLIST）、`test_tenant_blindspots.py`（动态表名/JOIN/直连盲区棘轮）、`test_tenant_core_all.py`、`test_tenant_cross_tenant_boundary.py`。
- 多数据库适配：`meta/core/sql_adapters.py` 已有 `SQLiteAdapter`、`MySQLAdapter`、`PostgreSQLAdapter`（基于 psycopg2，当前为“预留”实现：基础连接与 introspection，无池化、无事务化租户上下文、无 RLS 集成）。
- RLS 现状：仓库内尚无 `CREATE POLICY` / `pg_policies` / RLS 安装代码。

### 1.2 为什么走路线 B

- SQLite 无行级安全机制（`db-native-multitenancy-2026-11-21.md`），应用层改写器已是该底座上限。
- 当前风险的本质是**无界调用点纪律**：每个手写 SQL、每个 raw 连接、每个新表都可能漏谓词；护栏靠静态扫描与事后基线追赶。
- RLS 把强制点搬进数据库内核（PostgreSQL L2 档），把风险面从「486 表 × 数千 SQL 调用点」收敛到「486 表 × 若干策略 + 3 个角色 + 上下文契约」，**有界、可枚举、可审计**（数字为 2026-12-16 基线快照）。
- 与头部产品一致：Supabase 的 RLS-first + Advisors、Salesforce 内核注入谓词、AWS SaaS Factory Pool 模型下的“强制授权 + 逐租户观测”要求（详见本轮研究文档）。

### 1.3 对原 tenant-model spec 的继承与变更

| 原决策 | 本 spec 处理 |
|---|---|
| ADR-1 共享库 + 行级 `tenant_id`；SQLite 无 schema；预留 Silo | **升级运行时引擎为 PostgreSQL ≥ 15**；Pool 模型不变；Silo 演进路径保留（独立库/独立 schema） |
| ADR-2 隔离是硬边界、管理员不豁免、读 404/写 403、平台运维显式通道 | **全部保留**；读/写语义仍由应用层返回，RLS 只兜底“不可见/不可写” |
| ADR-3 元数据/权限定义平台共享；配置覆盖 `platform(0) < tenant < org` | **保留**；租户只读平台默认行需单独策略（§3.3） |
| ADR-4 唯一键重建为 `(tenant_id, 原唯一列)` | **保留并扩展**：索引前导列 `tenant_id`，外键尽量复合（§3.6） |

> 冲突仲裁：G0 批准前以原 spec + 代码真源为准；G0 批准后，目标引擎与 RLS 相关决策以本 spec 为准，原 spec 的 SSOT 原则（§3.8.1）由本 spec §3.10 继承并扩展到 PG 对象。原 spec 的 `392` 条迁移/@表数等同样视为当时快照。

---

## 2. 决策（ADR）

| 编号 | 决策 | 理由 |
|---|---|---|
| **R1** | 运行时切 PostgreSQL ≥ 15；SQLite 仅保留过渡期只读/开发 profile，最终退役 | PG 15+ 提供 `security_invoker` 视图、成熟 RLS；测试与生产同版本减少行为漂移 |
| **R2** | RLS FORCE 为主防线；应用层 `tenant_sql_guard`/拦截器保留为第二道防线与业务语义层（404/403）；显式 `tenant_id = ?` 在热点查询保留 | RLS 负责安全；显式谓词 + `tenant_id` 索引负责性能与可读性（Supabase：“Do not rely on RLS for filtering but only for security”） |
| **R3** | 三角色分离：`meta_migrator` / `meta_app` / `meta_ops`；应用角色无 owner、无 `BYPASSRLS`、无 DDL/`TRUNCATE`/`COPY` | owner 默认绕过 RLS；`SUPERUSER`/`BYPASSRLS` 永远绕过；`TRUNCATE`/`REFERENCES` 不受 RLS 约束（PG 官方 §5.10） |
| **R4** | 上下文事务级注入：`set_config('app.tenant_id', ..., true)`；策略 `current_setting('app.tenant_id')::int` 不带 `missing_ok`；PG profile 下 `TENANT_REQUIRE_CONTEXT=1` 且取消默认租户回落 | 缺上下文必须报错而非静默空集；会话级 `SET` 在连接池会串租户 |
| **R5** | 策略表达式保持单表简单谓词；租户策略仅 `tenant_id = 当前租户`；平台默认行用独立 `FOR SELECT` 策略白名单放开；写检查严格本租户 | PG 官方提示策略引用其他表/行可能产生竞态与泄露；避免 OR 策略把平台行写权限一起放开 |
| **R6** | 历史 SQLite 迁移不重放；PG 基线由 schema 生成器 + RLS 生成器产出；数据走 ETL；新迁移强制 PG 兼容 + RLS 检查 | 392 条历史迁移含 SQLite 专有语法，重放成本高且不可验证 |
| **R7** | 过渡期兼容策略 = 可移植 SQL 子集 + 薄适配器（A 层）+ sqlglot AST 增强（C）+ 双后端契约测试 + strict 模式；不做全量 ORM（B）、不依赖兼容代理（F）；SQLite 仅过渡开发/测试 profile，Phase 4 默认 PG、Phase 5 退役；PG 是唯一目标生产引擎，新后端准入边界见 §3.11.1 | 双后端差异在类型严格性、事务错误语义、并发/安全/运维模型而非仅语法（[research-multi-db-compat-2026-12-16.md](./research-multi-db-compat-2026-12-16.md) §1–§2）；翻译层无界膨胀会掩盖真实 PG 兼容性并造成“双后端假绿”；全量 ORM 成本与 523 表/1127 文件 raw SQL 不匹配；无成熟 SQLite→PG 兼容代理 |
| **R8** | 部署与测试基础设施按双后端对齐：后端单入口契约（`meta/core/db_backends.py` 声明，运行时 `DB_BACKEND` / 测试 `TEST_DB_BACKEND` 两套命名空间）；profile 默认值启动期强制（不静默回落）；测试侧 `--db=pg` 禁回退 SQLite、强制 profile 默认值、DSN `*_test` 守卫、`--failed` 后端隔离；运维/备份/恢复/健康检查/发布链提供 PG 等价实现并按后端分派；Phase 1.5（G1.5）为先决门禁 | 当前 `app_builder`/`server.py` 启动链路、`test_entry.py`、CI（仅 SQLite）、备份/巡检/部署脚本（`backup_db.py`/`recover_db.py`/`health-check.sh`/`deploy_topology.yaml` 等）仍按单 SQLite 文件假设，PG 无法真实上线且测试/运维会产生假绿 |
| **R9** | DB 类型逻辑中性化与两级后端准入：差异收敛到契约注册表 + 可插拔 provider（方言/DDL/隔离策略/运维/测试）；运行时代码不 import 测试模块；业务、启动、迁移、生成器按能力位分派，禁止散落后端字面量分支；测试就绪/跳过/兼容清单由生成器按后端产出 manifest 并 `--check`；新增后端分 `experimental`（仅开发/测试）与 `supported`（生产，必备能力 + 等价隔离 + 运维/CI 闭环），成本按 §3.11.3 估算并立项评审 | 契约核心已成型，但 `datasource`/`app_builder`/`schema_generator`/`migration_runner`/`pg_ops` 等仍散落 PG 分支与 SQLite 假设，`db_backends.py` 约 95% 为手工测试清单；不中性化则每加一种 DB 都要改核心与全量测试清单，成本与回归风险随后端数线性增长；行业成熟框架（SQLAlchemy Dialect / Django DatabaseFeatures / Rails AbstractAdapter）均以“显式能力 + 策略插件 + 分级支持”控制扩展成本（[研究附录](./research-db-neutralization-and-new-backend-cost-2026-12-28.md)） |

---

## 3. 目标架构

### 3.1 角色与权限

```sql
-- 角色（NOLOGIN 组角色 + 服务 LOGIN 角色由部署侧创建，密码/凭证不入库）
CREATE ROLE meta_migrator NOLOGIN;  -- 表 owner，迁移/DDL 专用
CREATE ROLE meta_app      LOGIN;    -- 应用运行时，仅 DML
CREATE ROLE meta_ops      LOGIN;    -- 平台运维，独立连接池

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO meta_app, meta_ops;

ALTER TABLE ... OWNER TO meta_migrator;  -- 所有表/序列/视图 owner 迁移角色

GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO meta_app;
REVOKE TRUNCATE, REFERENCES, TRIGGER, COPY ON ALL TABLES IN SCHEMA public FROM meta_app;
-- 注：COPY 权限通过表级授权/角色属性与审计收敛；应用代码禁止 COPY/TRUNCATE/DDL

ALTER DEFAULT PRIVILEGES FOR ROLE meta_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO meta_app;

-- 断言：meta_app 非 owner、无 SUPERUSER/BYPASSRLS/CREATEDB/CREATEROLE
-- 注：本节 SQL 仅为形状说明；落地时角色/GRANT/owner 的唯一产出方是 `meta/tools/gen_rls_policies.py` 模板，
--     `generated_schema.sql` 不输出任何所有者/授权/RLS 语句（见 §3.10）。
-- 平台表：meta_app 仅授予必要的 SELECT（如 tenants）；写入归 meta_ops/migrator
-- meta_ops 不授予 BYPASSRLS，改用显式 ops 策略（见 §3.3），在 pg_policies 可见可审计
```

- 平台运维通道：`meta_ops` 独立连接池，仅平台运维接口与后台任务可达；每次使用写审计（沿用 `system_scope` 审计日志并增加 DB 侧 `application_name`/`app.ops_reason` 标记）。
- 鉴权前查询（登录解析 `users.tenant_id`）：走 `meta_ops` 收窄只读函数/查询，不把整表 `users` 放开给未认证路径。
- 迁移/ETL：`meta_migrator` 受 `FORCE RLS` 约束，跨租户批量作业按租户批次设置 `app.tenant_id`；禁止依赖 owner 绕过做隐式全表读写。

### 3.2 连接与上下文契约

所有数据库访问经 `SQLDataSource` / adapter 收口，业务层禁止 `sqlite3.connect` / 裸连接。

```python
with ds.tenant_transaction(tenant_id) as cur:
    # 内部：BEGIN; SELECT set_config('app.tenant_id', %s, true);
    cur.execute("SELECT ... WHERE tenant_id = ?", [tenant_id])  # 显式谓词可选，用于索引/可读性
# 提交/回滚时事务结束，SET LOCAL 自动失效；归还连接前断言上下文已清空
```

要求：
1. **必须事务内**：`tenant_transaction` 显式 `BEGIN`，不允许 autocommit 下单条执行 `SET LOCAL`（否则本地设置不生效/告警）。
2. **连接池**：每连接记录上次租户标签；归还时校验 `current_setting('app.tenant_id', true)` 为空或由下一次事务重置；若引入 pgbouncer，必须 transaction pooling + 仅 `SET LOCAL`，并增加串租户测试。
3. **上下文缺失 fail-closed**：策略表达式不使用 `missing_ok=true`；`current_setting('app.tenant_id')::int` 在未设置时直接抛错。`TENANT_REQUIRE_CONTEXT=1` 在 PG profile 下为默认。
4. **同步/异步传播**：Flask 请求线程经 `g.tenant_id` → `explicit_tenant_id()`；后台线程/定时任务显式 `tenant_scope(tenant_id)`；无租户含义的任务走 `meta_ops` + 审计。
5. **`system_scope`**：继续作为应用层显式声明；在 PG 上映射到 `meta_ops` 连接池，不得在 `meta_app` 池上放开策略。

### 3.3 策略生成器与表分类

新建 `meta/tools/gen_rls_policies.py`（与 `meta/tools/sync_schema.py` 同目录），与 `sync_schema.py` 共用 `meta/core/schema_generator.py` 的对象模型作为表/列唯一输入，并消费 `meta/core/tenancy.py` 分类与 `meta/core/pg_rls.py` 契约常量；输出 `meta/schemas/generated_rls.sql`（tracked，支持 `--check` 漂移检测），只产出角色/GRANT/RLS/策略，不产出表结构。

标准租户表：

```sql
ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <t> FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON <t> TO meta_app
  USING (tenant_id = (SELECT current_setting('app.tenant_id')::int))
  WITH CHECK (tenant_id = (SELECT current_setting('app.tenant_id')::int));
CREATE POLICY ops_platform ON <t> TO meta_ops
  USING (true) WITH CHECK (true);
```

说明：
- `(SELECT current_setting(...)::int)` 为无关联子查询，planner 作为 initPlan 每条语句求值一次，避免逐行调用（Supabase `auth_rls_initplan` 同类优化）。
- 策略表达式只做本行 `tenant_id` 比较；不做跨表子查询。

分类处理：

| 类别 | 策略 |
|---|---|
| `TENANT_SCOPED_TABLES`（2026-12-16 快照 486，真源为运行时集合） | 上述标准策略，全部 `ENABLE` + `FORCE` |
| 配置类租户表（支持平台默认 0，白名单唯一声明 = `tenancy.py::PLATFORM_DEFAULT_READ_TABLES`，不在本表/YAML/模板另列） | 增加**仅 SELECT** 策略：`CREATE POLICY <POLICY_PLATFORM_DEFAULT_READ> ON <t> FOR SELECT TO meta_app USING (tenant_id = 0)`；标准策略的 `WITH CHECK` 仍只允许本租户写入；删改平台行必须走 `meta_ops` |
| `PLATFORM_TABLES` | 不启用 RLS；`meta_app` 仅授必要 SELECT；写入归 `meta_ops`/`meta_migrator` |
| `EXEMPT_TABLES`（2026-12-16 快照 7 张：4 张带 `tenant_id` 属性表 + `item_attribute_values` + `supplier_form_answer` + `supplier_form_template_version`） | G0 逐表拍板（建议见 [phase0-decisions.md](./phase0-decisions.md)）：并入租户表或明确归平台表并在分类文件写理由；不允许悬空 |
| 未来 schema YAML 新增表 | 生成器自动纳入；未分类即报错（沿用 `test_every_table_is_classified`） |

列与索引：
- 租户表 `tenant_id` 列 `NOT NULL`，并设 `DEFAULT (SELECT current_setting('app.tenant_id')::int)`（防御性兜底，应用层仍显式写入）；
- 所有租户表在 `tenant_id` 上建索引；高频查询按 `(tenant_id, ...)` 复合索引；
- 生成物只被部署流程与测试消费，禁止手改；`generated_rls.sql` 不反向供 `sync_schema.py` 使用，两者输入唯一且不重叠；审计测试引用 `meta/core/pg_rls.py` 常量，不解析 SQL 文本里的策略名。

### 3.4 `tenant_id = 0` / 平台默认值语义

- `0` 为平台层（不可登录）；业务租户从 1 开始（沿用原 spec）。
- 平台默认行只对有白名单的配置表开放**只读**；租户不能 `UPDATE/DELETE/INSERT tenant_id = 0`。
- `meta_ops` 可跨租户/写平台行；所有此类写入记审计。

### 3.5 视图、物化视图、函数、分区

- 视图统一 `WITH (security_invoker = true)`（PG 15+）；否则按视图 owner 权限执行会绕过 RLS。生成器与审计测试覆盖。
- 物化视图不支持 RLS：数据落地即全量可见；只允许平台级物化视图（`meta_ops`/`meta_app` 仅授必要 SELECT），租户数据物化视图必须按租户分片或禁用。
- 函数默认 `SECURITY INVOKER`；禁止无评审的 `SECURITY DEFINER`。若必须使用：owner 不得为高权限角色（不得 `BYPASSRLS`/`SUPERUSER`），固定 `search_path`，在 `test_rls_coverage` 中登记白名单。
- 分区：如后续按 `tenant_id` 分区，专项验证“直查叶子分区是否受父表策略约束”，必要时在叶子分区单独启用/收口授权；`meta_app` 不直接授予叶子分区权限。
- 扩展/外部表（`dblink`、`postgres_fdw`、`file_fdw`）：应用角色无 `CREATE EXTENSION`/`CREATE SERVER` 权限；存在性纳入审计。

### 3.6 引用完整性与侧信道

PostgreSQL 官方 §5.10 明确：唯一约束、主键、外键检查**始终绕过 RLS**，可能形成“covert channel”。要求：
- 租户表唯一约束一律 `(tenant_id, 原唯一列)`（ADR-4），避免通过全局唯一冲突探测他租户数据是否存在；
- 外键尽量使用复合键 `(tenant_id, x_id)` 引用 `(tenant_id, id)`（分阶段推进，G3 前完成分类决策），至少保证新表按复合外键建模；
- 主键序列为全局共享（仅暴露 ID 大小/数量级，不含租户数据），作为已知残余风险记录；
- 策略内查询其他表/行的写法禁止（PG 官方提示竞态与泄露风险）。

### 3.7 非 DB 旁路（RLS 覆盖不到）

P0 清点并在后续阶段并行收口：
- 附件/对象存储路径按 `tenant_id/` 分桶，下载/删除接口校验归属；
- 导出文件/临时文件按租户隔离 + 过期清理；
- 缓存 key 带 tenant（如引入缓存）；
- 检索/索引按 tenant 过滤或物理分索引；
- 队列/事件/后台任务消息体带 tenant，消费端显式 `tenant_scope`；
- 日志/审计保留租户字段与脱敏策略。

### 3.8 观测与资源治理（Pool 模型新增要求）

来源：AWS SaaS Factory 指出 Pool 模型下 PostgreSQL 默认不知道哪个租户在消耗资源，需应用侧额外埋点。要求：
- SQL 标签/连接属性带租户（如事务内 `set_config('app.tenant_id', ...)` 已可；`application_name` 可带 request/tenant 标识），按租户聚合 QPS/慢查询/错误率；
- 每租户连接上限与查询速率限制（先观测后限流），降低噪声邻居影响；
- `statement_timeout` 与慢查询审计按角色配置；
- 指标进入运维看板，不达标不阻塞安全切换，但多租户放量前必须就绪。

### 3.9 AI coding 防呆

- 策略由生成器产生，不靠 AI 手写 policy；
- 新表/新迁移若缺 RLS 配置，CI 直接红；
- 在 `.trae/rules` / `AGENTS.md` 增加“PG + RLS 契约”条目：禁止 DDL/直连/`SECURITY DEFINER`/会话级 `SET`；
- 错误信息可读：缺上下文时给出 `tenant_transaction` 用法提示，便于 agent 自愈。

### 3.10 单一事实源（SSOT）与事实归属矩阵

**原则**
1. 每条事实只有一个**可执行真源**（代码常量 / 声明文件 / YAML）；其余位置只能是派生生成物或消费方，不得二次声明。
2. 生成物（`generated_schema.sql`、`generated_rls.sql`、`tenant_tables_generated.py`、`docs/specs/INDEX.md`）禁止手改，必须由生成器产出并接入 `--check`。
3. 文档（含本 spec、research、规则）只引用真源，不复述真值；本文中的角色名/策略名/GUC/数量均为可读说明或**基线快照（2026-12-16）**，实现时以代码真源与运行时集合为准。
4. 新增一条事实前先问：能否从已列真源派生？能派生就不新增声明。

| # | 事实 | 唯一真源 | 派生 / 消费方 | 漂移守卫 |
|---|---|---|---|---|
| 1 | 表分类（租户/平台/豁免三集合互斥） | `meta/core/tenancy.py` | `tools/gen_tenant_tables.py` → `meta/core/tenant_tables_generated.py`；`meta/tools/gen_rls_policies.py`；分类测试 | 生成器 `--check`；未分类表即失败（`test_every_table_is_classified`） |
| 2 | 平台租户 `0` / 默认租户 `1` | `meta/core/tenancy.py`（`PLATFORM_TENANT_ID`/`DEFAULT_TENANT_ID`） | adapter、上下文、测试 | 只可 import 常量，禁写字面量 0/1 语义判断 |
| 3 | 平台默认只读白名单（允许租户读 `tenant_id=0` 的配置表） | `meta/core/tenancy.py::PLATFORM_DEFAULT_READ_TABLES`（Phase 3 新增，与分类同文件） | RLS 生成器、`test_rls_coverage.py` 第 9 项 | 审计实时比对；白名单只能从真源读取 |
| 4 | `EXEMPT_TABLES` 最终归属决策 | `meta/core/tenancy.py::EXEMPT_TABLES`（G0 拍板后落到集合本身，理由记于 [phase0-decisions.md](./phase0-decisions.md)） | 生成器、测试 | G0 门禁「无悬空表」；不另建决策账本 |
| 5 | PG 角色名、GUC 名、策略名、引擎版本下限 | `meta/core/pg_rls.py`（Phase 1/3 新建）：`ROLE_MIGRATOR/ROLE_APP/ROLE_OPS`、`GUC_TENANT_ID='app.tenant_id'`、`POLICY_TENANT_ISOLATION/POLICY_OPS_PLATFORM/POLICY_PLATFORM_DEFAULT_READ`、`MIN_PG_VERSION=15` | 生成器模板、`sql_adapters.py`、`tenant_context.py`、测试 | 所有代码/测试 import 常量；CI 扫描新代码不出现硬编码字面量 |
| 6 | 对象白名单（`SECURITY DEFINER` 函数、物化视图、扩展、豁免对象） | `meta/core/pg_rls.py` 内 `*_ALLOWLIST`（每项含 owner / reason / expires） | 生成器、`test_rls_coverage.py` 第 6 项 | 无到期或已过期的白名单条目直接失败；不维护第二份 JSON 账本 |
| 7 | 业务结构（表/列/约束/索引） | `meta/schemas/*.yaml`（原 spec R3） | `meta/core/schema_generator.py` → `meta/tools/sync_schema.py` → `generated_schema.sql`（PG 基线） | schema-check CI；禁止手改 DDL |
| 8 | 角色授权 / RLS / 策略 DDL | `meta/tools/gen_rls_policies.py` 模板（输入 = #1、#3、#5、#6、#7 对象模型） | `meta/schemas/generated_rls.sql` | `--check` 接入 CI；生成物禁止手改 |
| 9 | PG profile 默认值（`TENANT_REQUIRE_CONTEXT=1`、`TENANT_SQL_REWRITE=off`、取消默认租户回落） | 注册表 `meta/core/db_backends.py::BACKEND_PROFILES["pg"].env_defaults`（#16）；`meta/core/pg_rls.py::PG_PROFILE_DEFAULTS` 仅作为兼容别名/视图派生，不二次声明（环境变量可覆盖；`tenant_context.py`/`sql_adapters.py` 读取它） | 启动、测试、部署配置 | 单测断言默认值与 profile 一致且别名与注册表同源；文档描述语义，实现取值以注册表为准 |
| 10 | 迁移基线与数据 ETL 入口 | 基线 = #7 + #8 两个生成物；ETL = `meta/tools/sqlite_to_pg.py` | `migration_runner`、部署 | CI 校验生成物最新；校验脚本不另存表结构 |
| 11 | 决策记录 | 本 spec（PG 目标）+ 原 tenant-model spec（保留条款/历史）；research 仅证据附录 | 人 / Agent 文档 | 冲突时按文档职责声明仲裁；research 不回写决策 |
| 12 | spec 索引 | `scripts/gen_specs_index.py` → `docs/specs/INDEX.md`（只收录 git tracked） | 人 / Agent | `python scripts/gen_specs_index.py --check` |
| 13 | 运行时 DB 后端选择与连接串 | **声明真源** `meta/core/db_backends.py`（Phase 1.5 新建：`Backend` 名称枚举、运行时 `DB_BACKEND` 与连接串环境变量名及优先级、非法值集合）；运行期**取值**来自环境变量/拓扑（`DB_BACKEND`、`PG_DSN`；SQLite 用文件路径），不是第二份声明 | `app_builder.py`、`server.py`、`health-check.sh`、`backup_db.py`、`recover_db.py`、`service_manager doctor` | 缺失/非法值启动 fail-fast；健康检查与测试断言实际 backend 与声明一致；全仓只 import 契约常量（禁止硬编码后端字面量或环境变量名，CI 扫描）；运行时工厂禁止 import `meta.tests.*`（测试注入走独立入口）；SSOT 重复面 S1/S4/S6（§3.11.4） |
| 14 | 部署实例与 DB 归属 | `tools/config/deploy_topology.yaml`（Phase 1.5 新增 `backend` / `database` / `dsn_env` 字段，每实例唯一声明；字段取值枚举由 #13/#16 校验） | 部署脚本、`build-deploy-package.ps1`/`.sh`、`sync-integration-db.ps1`、备份/巡检脚本 | 拓扑校验脚本拒绝缺字段/不自洽/未注册 backend；`deploy_topology` 消费方只读该文件 |
| 15 | 测试后端与兼容开关 | **声明真源** `meta/core/db_backends.py`（Phase 1.5 新建：测试命名空间 `TEST_DB_BACKEND`/`PG_TEST_DSN`、DSN 守卫规则、`PG_TEST_COMPAT` 及兼容对象清单、SQLite-only 跳过登记）；`scripts/test_entry.py` 只做 `--db` 参数解析与消费，不另存常量；profile 默认值引用 #9 不重复定义；就绪/跳过/兼容清单由生成器产出 per-backend manifest（#25），消费方只读不手改 | `meta/tests/pg_test_support.py`、`conftest.py`、`lint_tests.py`、CI job 矩阵 | 契约单测断言支持后端集合/非法值 fail-fast；`--db=pg` 无/非法 DSN 直接退出不回落；`PG_TEST_DSN` 库名必须 `*_test`；`--failed` 清单按 backend 分文件；profile 默认值强制写入；`PG_TEST_COMPAT=0` 关闭兼容对象用于 strict 门禁；生成物 `--check` 防漂移；SSOT 重复面 S7（§3.11.4） |
| 16 | 多后端契约与能力矩阵（后端清单 / 隔离能力 / 方言规则 / 模块白名单） | `meta/core/db_backends.py`（Phase 1.5 新建）：`BACKEND_PROFILES`（状态 `supported`/`experimental`/`retired`、env 默认值、测试隔离形态、能力声明）、`DIALECT_DIFFS`（方言翻译差异有界清单）、`BACKEND_SPECIFIC_MODULE_ALLOWLIST`、`TEST_COMPAT_OBJECTS` | adapter 工厂、schema/RLS 生成器、`test_entry.py`、`pg_test_support.py`、运维/部署脚本分派、§3.11 规则 | 能力矩阵契约测试：每个 `supported` 后端必须声明并满足必备能力（隔离/事务/迁移/备份/健康检查/测试隔离）；每条 `DIALECT_DIFFS` 必须映射 ≥1 条双后端测试（`test_dialect_compat_matrix.py`）；`PG_TEST_COMPAT=0` 下 `TEST_COMPAT_OBJECTS` 必须为空安装；新增后端未注册即启动/测试报错；能力位驱动分派，禁止业务/启动/迁移/生成器散落 `backend == 'pg'`（白名单模块守卫扫描）；SSOT 重复面 S1–S3（§3.11.4） |
| 17 | 后端接入组件绑定（adapter / 测试 provider / 结构生成 / 迁移钩子 / 种子 / readiness / CI 镜像） | `meta/core/db_backends.py::BackendSpec`（由 `BACKEND_PROFILES` 扩展，每后端唯一声明上述组件字段） | `create_runtime_data_source`、`test_db_support`/`conftest`、`schema_generator`、`migration_policy`/`migration_runner`、seed loader、`test_entry.py`、CI workflow | 契约测试遍历注册表：未知/未注册后端 fail-fast；`create_runtime_data_source` 禁止 `else→sqlite`；缺任一必填组件即失败 |
| 18 | 测试 provider 接口与一致性 | 目标路径 `meta/tests/db_provider_contract.py`（`TestProvider` Protocol/ABC + 共享一致性套件；`pg_test_provider.py` 仅作实现方） | `get_provider()` 按注册表取 provider（不再按模块名约定 import）；`test_entry.py`/`conftest.py` 消费 | provider 一致性套件对每个已注册测试后端全绿（隔离/seed 克隆独立/cleanup 幂等/禁直连驱动/失败路径）；接口缺方法即失败 |
| 19 | 迁移钩子必需集与可移植实现 | `meta/core/db_backends.py`（注册后端派生必需钩子集）+ `meta/core/migration_policy.py`（只消费派生结果，不手写 `migrate_pg` 字面量） | `migration_runner`、迁移守卫、CI 全新实例重建 job | 新迁移缺当前后端所需钩子即失败；全新实例从 YAML + 基线 + 迁移 + 种子可重建 |
| 20 | 结构生成类型映射与每后端生成物 | `meta/core/db_backends.py::BackendSpec.schema_type_map`（数据化）；对象模型仍为 #7 `meta/schemas/*.yaml` | `meta/core/schema_generator.py` → 每后端 `generated_schema_<backend>.sql` + `--check` | 生成器不含 `is_postgres` 式硬编码分支；每后端生成物漂移检查入 CI；类型映射未声明即失败 |
| 21 | 种子逻辑源与跨后端一致性 | 逻辑种子源（统一导出/DSL，路径实施时登记于本矩阵）+ `BackendSpec.seed_adapter`（每后端 loader） | `pg_reference_seed.json` 等为派生生成物；测试 session seed | 跨后端一致性校验：表集合/行数/关键列 checksum 对齐；生成器 `--check` 防漂移 |
| 22 | 新增测试双后端合规门禁（模式清单/豁免/登记/CI 执行） | `meta/core/db_backends.py`（模式清单、豁免登记、`TEST_READY_FILES`、`SQLITE_ONLY_TESTS`）+ `scripts/lint_tests.py`（执行）+ `.github/workflows/lint.yml`/`tests.yml`（CI 执行） | 测试模板 `meta/tests/_templates/test_file_template.py.tpl`、pre-commit、DoD | CI changed/full lint 必须启用 `--sqlite-patterns`；`ALLOW_SQLITE_SYNTAX` 必须带原因/owner/移除阶段并登记；`SQLITE_ONLY_*`、豁免文件数、`TEST_COMPAT_OBJECTS` 只降不升；新增/修改测试文件必须在全部 supported 测试后端实际运行通过（登记仅作元数据） |
| 23 | 方言名称归一与能力判断 | `meta/core/db_backends.py::normalize_dialect`（或 `Dialect` 枚举/能力对象，实施时登记） | `sql_adapters.py`、`tenant_sql_guard.py`、运维/测试脚本 | 新增 `dialect ==/in '...'` 字面量分支即失败（`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 除外）；能力判断使用 `BackendProfile.capabilities` 而非后端名 |
| 24 | 后端实现插件与策略接缝 | `meta/core/db_backends.py`（或独立 `meta/core/backend_contracts.py`）声明 `DialectStrategy` / `SchemaDDLProvider` / `IsolationPolicyProvider` / `OpsProvider` / `BackendTestProvider` Protocol 与注册入口；各后端实现模块登记进 `BACKEND_SPECIFIC_MODULE_ALLOWLIST` | adapter 工厂、schema 生成器、迁移器、RLS 生成器、运维 `db_ops` 门面、测试 provider | 契约测试：每个 `supported` 后端必备 provider 齐全；fake/`experimental` 后端仅改插件注册即可跑通契约 smoke（不改核心模块）；白名单外后端分支/字面量扫描失败；SSOT 重复面 S2/S3/S4/S5/S8（§3.11.4） |
| 25 | 测试就绪/跳过/兼容清单（per-backend manifest） | 生成器 `scripts/gen_backend_manifests.py`（输入：测试标记/契约注册表/显式登记，产出 per-backend manifest 生成物，如 `meta/core/backend_manifests/<backend>.json` 或等价生成段） | `test_entry.py`、`conftest.py`、`lint_tests.py`、CI 矩阵、`db_backends` 消费函数 | 生成器 `--check` 接入 CI；禁止手改生成物；清单条目必须带 reason/owner/移除阶段；就绪/跳过/兼容项只降不升棘轮；SSOT 重复面 S7（§3.11.4） |

> 2026-12-28 增补 #17–#23：来源为 [retro §8](./retro-test-suite-pg-adaptation-2026-12-28.md) 的 DB 中性化与新增测试合规缺口盘点；对应强制条款见 §3.11.2 / §3.12.1。#24–#25 为 Phase 1.6 细化补充（后端插件/策略接缝、per-backend manifest）。

**落地约束**
- `generated_schema.sql` 只负责表/索引/约束/序列；`generated_rls.sql` 只负责角色/授权/RLS/策略；同一事实不得两处输出（如 owner/`GRANT` 只出现在后者）。
- 2026-12-28 增补 #17–#23 的单一事实约束：组件字段/路径/状态枚举/清单取值只在 #17–#23 指向的真源声明；§3.11.2 / §3.12.1 只声明要求与验收并按编号引用，不复制清单；复盘/计划/CI 只引用或消费注册表/生成物，不另存第二份后端清单。
- 数量类门禁不写死：G3 覆盖率按运行时 `TENANT_SCOPED_TABLES` 计算并报告实际值，不比较固定数字。
- 表级属性扩展（白名单、豁免理由）只在 `tenancy.py` 声明，禁止在 YAML 或生成器模板另存一份。
- 实施期新增任何生成物/白名单前先补本矩阵一行并指定漂移守卫；矩阵本身是设计约束，不替代代码真源。

### 3.11 多 DB 兼容策略（R7）

> 证据附录：[research-multi-db-compat-2026-12-16.md](./research-multi-db-compat-2026-12-16.md)（方案族 A–G 对比与本仓库适配评估）、[research-db-neutralization-and-new-backend-cost-2026-12-28.md](./research-db-neutralization-and-new-backend-cost-2026-12-28.md)（DB 类型逻辑中性化、行业对标与新增后端成本）；本节只写**决策与落地规则**。

**结论**
- **不追求长期双 DB 等价兼容**：目标引擎只有 PG ≥ 15（R1）；SQLite 仅作为过渡期开发/测试 profile，Phase 4 默认 PG、Phase 5 退役。
- 过渡期采用 **D + A + C**：
  - **D（主策略）**：业务 SQL 限定在可移植子集（ANSI + `?` 占位由 adapter 翻译）+ 少数收敛 helper + 双后端契约测试；
  - **A（过渡层）**：保留 `meta/core/sql_adapters.py` 的方言翻译层，但登记为有界清单并设 sunset，不得无限扩容；
  - **C（增强）**：优先用现有依赖 `sqlglot` 做 AST 级解析/按目标方言生成，替代脆弱正则；解析失败才回退显式翻译表并计数。
- **不做**：全量迁移 SQLAlchemy ORM（B 成本与 523 表/1127 文件/16910 占位符不匹配）；新模块默认不引入 SQLAlchemy（如确有需要，仅限局部 Core 表达式并走评审）；不引入 SQLite→PG 兼容代理（F：无成熟方案，Babelfish 仅 T-SQL/TDS）；不让翻译层演变为长期双主。

**落地规则**
1. **可移植 SQL 子集**：新代码禁止 SQLite 专有语法——`PRAGMA`、`sqlite_master`/`sqlite_temp_master`/`sqlite_sequence`、`rowid`、`INSERT OR IGNORE/REPLACE`、`AUTOINCREMENT`、`datetime('now')`、`IFNULL`、`GROUP_CONCAT`、`julianday`、`sequential` 语义等；存量按 Phase 0 冻结基线只降不升（`python meta/tools/pg_readiness_report.py --check`）。
2. **差异有界清单**：唯一登记处 = `meta/core/db_backends.py::DIALECT_DIFFS`（#16）；每条含差异标识、SQLite/PG 语义、翻译实现位置（adapter/sqlglot 规则）、对应双后端测试 nodeid、里程碑（移除/保留）。本文下列枚举仅为 2026-12-16 快照示例（占位符 `?`↔`%s` 与字面 `%` 转义、DDL 自增触发器、`INSERT OR IGNORE/REPLACE`、`datetime('now')`→`CURRENT_TIMESTAMP`、`IFNULL`→`COALESCE`、`PRAGMA table_info`→`pg_catalog`、`GROUP_CONCAT`→`string_agg`、标量 `MIN/MAX`→`LEAST/GREATEST`、`julianday`→`EXTRACT(EPOCH ...)/86400.0`、`rowid`→`id`、`ON CONFLICT DO UPDATE SET` 列限定、`RETURNING id` 回填 `lastrowid`、查询结果 `datetime/date` 归一、事务内每语句 SAVEPOINT；以及 PG 严格性差异：类型不匹配、`GroupingError`），**以注册表为准**；新增翻译项必须同时登记 `DIALECT_DIFFS` 与双后端测试，否则契约测试失败。
3. **不靠翻译掩盖语义差**：类型严格性/分组严格性/事务错误语义/锁与并发/安全（RLS）不能被翻译层“兜住”；遇到差异优先修 SQL/参数类型或抽 helper，而非加翻译规则。
4. **后端专用实现白名单**：唯一登记处 = `meta/core/db_backends.py::BACKEND_SPECIFIC_MODULE_ALLOWLIST`（每项含模块、理由、owner、双后端测试）；仅允许白名单模块在统一接口后挂 backend-specific 实现（如迁移内部、测试支持层、极少数差异大/热路径模块）；禁止业务层散落 `if is_pg_backend()` 分支（迁移与兼容层除外）。
5. **strict 模式**：`PG_TEST_COMPAT=0` 关闭测试兼容对象；兼容对象清单唯一登记处 = `meta/core/db_backends.py::TEST_COMPAT_OBJECTS`（含名称、依赖测试、移除阶段；本文提及的 `sqlite_master` 视图、`json_valid`/`json_extract`、`round(double precision, integer)` 为快照示例）；SQLite-only 跳过登记进同一契约模块（原因 + 移除阶段），不另建 JSON 账本。Phase 4 门禁要求 strict 下核心租户套件全绿，清单只降不升。
6. **红线**：不得以兼容性为由放宽 `meta_app` 策略/授权；不得在生产 PG 路径依赖测试兼容对象或 SQLite 专有语法；不得为过测试抬高 Phase 0 冻结基线。

#### 3.11.1 新增数据库后端的准入契约（扩展性边界）

**结论**：架构按「可插拔接入契约」设计，但**不承诺任意新 DB 开箱即用**；PG 是唯一目标生产引擎（一等公民），SQLite 是退役中的过渡 profile。新增 DB 类型属于独立立项，必须自带隔离安全方案并逐项通过下列门槛。

**接入契约（Phase 1.5 起由 `meta/core/db_backends.py` 登记，状态先 `experimental`，禁止生产 `DB_BACKEND` 选中）**
1. `BackendProfile`：后端名称、环境变量/DSN 约定、profile 默认值、测试隔离形态（schema/database/temp-file）、版本下限、状态（`experimental`/`supported`/`retired`）。
2. `Adapter`：实现 `SQLDataSource` 接口（连接/事务/游标语义、占位符、introspection、DDL 自增/冲突语义、类型归一、锁/上下文注入）；实现 `DialectStrategy`（正式接口见 §3.11.2 N4）；新后端的方言翻译项必须登记 `DIALECT_DIFFS`。
3. `Capability` 声明：以能力位显式声明而非隐式假定——租户隔离机制（`rls`/`schema`/`row_filter_app_only`/无）、平台默认行只读支持、事务/保存点语义、advisory/单实例锁、迁移与 DDL 生成、备份恢复、健康巡检、测试隔离。`supported` 后端必须满足必备能力位；缺任一能力只能保持 `experimental`（仅开发/测试，不可生产）。
4. 结构生成：`meta/schemas/*.yaml` 对象模型 → 每后端一份生成物与漂移检查（PG = `generated_schema_pg.sql` + `generated_rls.sql`；新后端须提供自己的 DDL 生成器与 `--check`，不得复用 PG 的 RLS 产物）。
5. 安全隔离方案：该后端自己的租户隔离策略与越权测试矩阵；**无行级安全能力的后端不得 `supported`**（不能以应用层谓词冒充 L3 主防线）。
6. 运维闭环：启动链路、迁移门禁、备份/恢复演练、`doctor`/健康检查、发布流水线、`deploy_topology.yaml` 字段取值与 CI service 全部具备该后端分派；测试矩阵（含 strict 模式）通过后才可从 `experimental` 升 `supported`。
7. Provider 插件：按 §3.11.2 N4 实现 `DialectStrategy` / `SchemaDDLProvider` / `IsolationPolicyProvider` / `OpsProvider` / `BackendTestProvider`；新后端只新增 Profile 与插件模块（登记 `BACKEND_SPECIFIC_MODULE_ALLOWLIST`），不改 `app_builder`/`server`/`schema_generator`/`migration_runner`/`datasource` 核心分派；测试就绪/跳过清单由生成器按后端产出 manifest（§3.11.2 N6 / §3.10 #25）。

**明确不做/不承诺**：多引擎同时为生产真源；以 ORM/SQLAlchemy 作为通用兼容层；跨引擎透明事务/复制；为新后端放宽 PG 的 RLS/角色红线。**评估结论**：新增方言的「配置与适配接入」有统一契约可循（成本可控部分）；新增后端的「生产级支持」= 隔离安全设计 + DDL 生成 + 运维脚本 + 测试/CI，量级接近本轮 Phase 1–3 的子集，须走评审立项。中性化现状、逐文件泄漏地图与成本拆分见 §3.11.2–§3.11.3 及研究附录。

#### 3.11.2 DB 类型逻辑中性化（能力驱动）

> 证据与逐文件快照：[research-db-neutralization-and-new-backend-cost-2026-12-28.md](./research-db-neutralization-and-new-backend-cost-2026-12-28.md) §3；下列行号/计数为 **2026-12-28 快照**，实现时以代码真源为准。

**泄漏地图（2026-12-28 快照）**

| 层 | 现状证据 | 风险 | 目标 |
|---|---|---|---|
| L1 契约注册表 | `meta/core/db_backends.py` 15,911 行；契约核心 1–636 行，测试清单 637–15,910 行（`TEST_READY_FILES` 1,698 项、`SQLITE_ONLY_TESTS` 2,401 项、`SQLITE_ONLY_SCAFFOLDS` 18、`SQLITE_ONLY_PATTERNS` 7）；`DIALECT_DIFFS` 18、`TEST_COMPAT_OBJECTS` 6、`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 4 | 手工维护巨型元组，新增/调整测试需改核心文件；条目缺 owner/到期/生成校验；合并冲突与漂移风险高 | 生成 per-backend test manifest（#25）+ `--check`；核心契约保持小而稳定；条目带 reason/owner/移除阶段 |
| L2 运行时工厂 | `meta/core/datasource.py:726` `_DIALECT_TO_BACKEND` 仅 `sqlite/sqlite3/postgresql/pg`；`:754-759` 当 `TEST_DB_BACKEND` 存在时运行时 import `meta.tests.test_db_support`；`:764` `if backend == BACKEND_PG`；`:791` 断言实际 dialect | 运行时依赖测试包（打包/分层/安全边界破坏）；新后端需改工厂分支与映射表 | 工厂不 import `meta.tests.*`；测试注入走显式测试入口/provider；按 Profile/能力选择 adapter |
| L3 启动/装配 | `meta/core/app_builder.py:7` 导入 `BACKEND_PG, BACKEND_SQLITE`，分支于 `:49/:182/:335/:757/:832/:852`；`meta/server.py:507` `_is_pg`，`sqlite3.connect` 于 `:283/:306/:340/:400/:522`；`meta/core/db_health_monitor.py:388-390` `_runtime_backend_is_pg()` | 启动链路按 PG 名分叉；SQLite 专有步骤（WAL/`-wal`/`-shm`/文件锁）散落；新后端需改多处 | 能力位/Provider 分派；SQLite 细节收进 SQLite provider；启动只做 profile 校验 + provider 钩子 |
| L4 Schema/DDL | `meta/core/schema_generator.py:480` `is_postgres`，16 处分支（`:486/:540/:559/:571/:615/:637/:800/:815/:821/:826/:943/:947/:955/:1021/:1052` 等）；硬编码 `dialect == 'sqlite'` | 新方言 DDL 需在生成器内加分支；复合键/索引/IDENTITY/视图差异易漏 | `SchemaDDLProvider` 按 profile 选择；生成物与快照名由 profile 声明；`--check` 通用化 |
| L5 迁移 | `meta/core/migration_runner.py:324` `is_postgres`，分支于 `:331/:411/:972/:1485/:1664/:2091-2168`；CLI 选项固定 `sqlite/pg`；`PG_INCOMPATIBLE_SQL_PATTERNS` 直接 import | 迁移器与 PG 强绑定；新后端要复制分支；兼容检查只针对 PG | 迁移策略/能力位驱动；CLI 选项由注册表派生；迁移兼容规则由 provider 提供 |
| L6 方言翻译 | `meta/core/sql_adapters.py` 3,380 行：`SQLiteAdapter`（:1338）、`MySQLAdapter`（:1911，预留）、`PostgreSQLAdapter`（:2155）；`PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（:53） | 单一模块承载多方言与 PG 专有规则；翻译规则有膨胀趋势；MySQLAdapter 半成品状态不清 | `DialectStrategy` 接口 + 后端插件模块；翻译项只在 `DIALECT_DIFFS` 登记并双测；清理预留实现或明确状态 |
| L7 业务 SQLite 耦合 | 冻结基线：`sqlite3.connect` 1,538 次/660 文件；`PRAGMA` 776/456；`sqlite_master` 1,018/639；`INSERT OR REPLACE` 21/17；`AUTOINCREMENT` 343/148；`datetime('now')` 641/243；`?` 占位 16,910/1,127（含迁移与注释，真源 `baseline-phase0.json`）。补充生产扫描快照：`meta/services` 6 文件 7 处直连、`meta/api` 3 文件 11 处（含注释） | 业务层绕过数据源抽象；新后端即使接入也会被 SQLite 语法/直连卡住；翻译层被迫兜底 | Phase 2/4 业务层清零；新增禁止；守卫按基线只降不升；差异优先修 SQL 而非加翻译 |
| L8 测试基础设施 | `meta/tests/test_db_support.py:369` 动态加载 provider（良好种子），但 `:601` 硬编码 `backend != 'pg'`；`meta/tests/conftest.py:301` `_pg_test_schema_cleanup`、`:2028` `_apply_sqlite_only_skips`；`meta/tests/pg_test_provider.py` 1,387 行 duck-typed；`scripts/lint_tests.py:1492` 读取 `TEST_DB_BACKEND`；CI `tests.yml` `backend-pg` 仅 5 个文件（`:168-172`），`backend-pg-strict` `continue-on-error: true`（`:178-234`） | 新后端要改 conftest/lint/CI；skip/就绪清单与实现耦合；strict 非阻塞导致兼容债不可见 | 正式 `BackendTestProvider` Protocol；生成 manifest；conftest/lint/CI 只消费 manifest；CI 矩阵由 profile/manifest 派生 |
| L9 运维/脚本 | `meta/core/pg_ops.py:628` 通用 `dispatch_backend` 位于 PG 命名模块；`scripts/lib/pg_ops_common.sh`；`scripts/backup_db.py:58`、`scripts/recover_db.py:437`、`scripts/health-check.sh:260`、`scripts/service_manager.py:1931` 存在 PG 分支/直接 import PG 函数 | 新后端要复制脚本分支或改 PG 模块；通用门面命名误导 | `meta/core/db_ops.py` 中性门面 + `OpsProvider` 插件；PG 实现独立模块并保留兼容别名；shell helper 中性命名 |
| L10 命名/环境/角色 | `meta/core/db_backends.py` 核心内嵌 `ENV_RUNTIME_PG_DSN='PG_DSN'`、`ENV_TEST_PG_DSN`、`ENV_TEST_PG_COMPAT` 等 PG 名称与 PG role DSN 映射；`scripts/lib/pg_ops_common.sh` 的 `mask_pg_dsn` | PG 名称进入通用契约核心，新后端易复制 PG 模式；环境变量命名不统一 | Profile 声明 env 名/别名/role 映射；PG 名称作为 profile 数据；通用门面提供 `mask_dsn` 等中性接口 |

**中性化规则（硬约束）**
- **N1 后端知识单点**：后端名称/状态/环境变量/DSN 规则/能力位/版本下限/测试隔离形态只在 Profile 声明；新增字段先入 Profile，禁止在业务模块另立常量。
- **N2 能力驱动分派**：优先读 `capabilities`（如 `isolation_mechanism`、`advisory_lock`、`test_isolation`），禁止新增 `backend == 'pg'` / `is_pg_backend()` 字面量分支；确需后端特有逻辑只允许在 `BACKEND_SPECIFIC_MODULE_ALLOWLIST` 模块内，且由守卫全仓扫描（不仅结构测试）。
- **N3 运行时与测试隔离**：`meta/core/**`、`meta/services/**`、`meta/api/**` 不得 import `meta.tests.*`；测试数据源注入走显式测试入口/provider；移除 `datasource.py:754-759`。
- **N4 Provider 契约**：`DialectStrategy` / `SchemaDDLProvider` / `IsolationPolicyProvider` / `OpsProvider` / `BackendTestProvider` 以 Protocol/ABC 定义并版本化；每个 `supported` 后端必须实现全部必备 provider；`experimental` 可只实现 adapter + test provider，且禁止被生产 `DB_BACKEND` 选中。
- **N5 隔离能力不可降级**：`IsolationPolicyProvider` 必须声明 `isolation_mechanism`；无数据库级强制隔离（RLS 等价能力）的后端不得 `supported`，不得以应用层谓词/兼容视图冒充。
- **N6 生成物优先**：per-backend test manifest、DDL、RLS 策略、`docs/specs/INDEX.md` 等均由生成器产出并 `--check`；清单条目必须带 reason/owner/移除阶段，只降不升。
- **N7 方言翻译有界**：翻译规则只经 `DialectStrategy` + `DIALECT_DIFFS` 登记，每条映射双后端测试；禁止为新后端扩写全局正则翻译或引入最低公共分母 SQL。
- **N8 能力缺口 fail-closed**：Profile 声明缺失/未知能力/未知后端在启动、测试入口、迁移 CLI、运维分派处立即报错；不得静默回落 SQLite 或默认后端。
- **N9 守卫可执行**：`meta/tests/service/sql/test_db_backends_contract.py` 增加全仓扫描（backend 字面量分支、运行时 import tests、白名单外 PG 模块、未登记翻译项、未生成 manifest）；失败不得靠放宽基线通过。
- **N10 文档只引用真源**：spec/research/runbook 中的文件行数与计数标注快照日期，不复制注册表内容。

**验收（Phase 1.6 / G1.6）**
- fake/`experimental` backend 契约测试：仅新增 Profile + adapter + provider 插件（不改 `app_builder`/`server`/`schema_generator`/`migration_runner`/`datasource` 核心分支）即可通过契约测试并跑通一组 `--db=<fake>` smoke；`supported` 缺能力被拒绝。
- 扫描：运行时 import tests = 0；白名单外 `backend == 'pg'` 分支 = 0（存量棘轮只降不升）；手写测试清单生成物 `--check` 通过。
- `db_ops` 门面 + provider：`pg` 与 `sqlite` 行为回归不变。

#### 3.11.3 新增数据库后端成本模型（两级准入与低增量成本）

> 估算为数量级参考（人日），不是承诺；假设团队熟悉目标引擎、驱动可用、不改变租户隔离红线；实际以立项评审与试点结果为准。证据与行业对标见 [research-db-neutralization-and-new-backend-cost-2026-12-28.md](./research-db-neutralization-and-new-backend-cost-2026-12-28.md) §2、§5。

**两级准入**

| 级别 | 目标 | 必须具备 | 禁止 | 量级（SQL 类、有可用驱动） |
|---|---|---|---|---|
| `experimental` | 开发/测试评估：验证方言、DDL、迁移、测试隔离可行性 | Profile + Adapter/DialectStrategy + SchemaDDLProvider + BackendTestProvider（schema/临时库隔离）+ 基础契约测试 | 生产 `DB_BACKEND` 选中；对外承诺；进入主 CI 阻塞门禁 | 约 5–12 人日 |
| `supported` | 生产可用 | experimental 全部 + `REQUIRED_SUPPORTED_CAPABILITIES` 全满足 + IsolationPolicyProvider（数据库级强制隔离，等价 RLS 红线）+ OpsProvider（备份/恢复/健康/迁移/发布/CI）+ 全量测试适配与 strict 门禁 + 运维演练 | 无数据库级强制隔离；应用谓词/兼容视图冒充；放宽 PG RLS/角色红线；跳过 strict/CI | 约 15–45 人日；无原生行级隔离需另立隔离架构，不在本估算内 |

**分组件估算（数量级，含测试与文档）**

| 组件 | experimental | supported 增量 | 成本驱动 |
|---|---|---|---|
| 契约注册与 Profile/能力声明 | 0.5–1.5 | 0–0.5 | 能力核实与契约测试，不是写注册表 |
| Adapter + DialectStrategy | 2–5 | 1–3 | 占位符/类型/事务/保存点/错误语义/introspection；驱动成熟度 |
| SchemaDDLProvider + 快照/`--check` | 1–3 | 1–2 | 复合唯一键、索引、IDENTITY/序列、视图、约束、类型严格性 |
| Migration runner 适配 | 1–3 | 1–3 | DDL 锁、基线装载、迁移兼容检查、回滚策略 |
| IsolationPolicyProvider（隔离安全） | —（experimental 不做生产隔离） | 3–8（有原生 RLS 等价能力）；否则阻塞 | 策略生成、角色/权限、跨租户矩阵与红队、越权审计 |
| BackendTestProvider + 测试清单/跳过适配 | 2–5 | 3–10+ | 与现有 SQLite/PG 测试债务重叠度；全量 1,698 白名单/465 含跳过文件的适配不是固定值 |
| OpsProvider + 运维/CI/发布 | — | 2–6 | 备份恢复演练、健康检查、doctor、发布产物链、CI service、槽位隔离 |
| 文档/spec/runbook/演练记录 | 0.5–1 | 0.5–1 | 更新真源引用与快照说明 |

**场景判断**
- **PG 协议兼容的 SQL 引擎**：Adapter/工具链可大量复用，experimental 约 3–8 人日；但 RLS 语义、系统目录、锁、DDL 差异必须逐项验证，`supported` 仍按上表走隔离/运维/CI 闭环，不能因“协议兼容”免检。
- **独立 SQL 引擎且具备数据库级行级隔离等价能力**：experimental 约 5–12 人日；`supported` 约 20–50 人日（Adapter/DDL/RLS/ops/全量测试均需新建）。
- **无数据库级强制隔离能力的 SQL 引擎**（如 MySQL/MariaDB 当前未见与 PG RLS FORCE 等价的内置行级强制能力）：不能按本契约升 `supported`；若要支持，必须另立“隔离架构变更”spec（如 schema-per-tenant silo 或独立安全层），成本不按方言适配估算，且不得降低 PG 红线。
- **非关系型/非 SQL 存储**（文档/KV/搜索等）：不在当前 SQL/RLS 契约范围内，需另立持久化契约；不纳入本成本模型。

**降低未来增量成本的杠杆（按收益排序）**
1. 契约与 provider 插件化（Phase 1.6）：新后端只改插件目录 + 注册 profile，不改核心分派；契约测试（含 fake backend）替代人工回归。
2. 生成 per-backend test manifest：把 1,698 白名单 / 2,401 跳过项从手工常量变为生成物，新增后端只生成/消费清单，避免手改巨型元组与漂移。
3. 测试隔离 provider 标准化：统一 per-case schema/database/temp 隔离接口与清理协议，复用 conftest/CI 编排。
4. 能力矩阵与两级准入：`experimental` 低成本试错，`supported` 才投入隔离/运维/全量适配；避免“半支持”长期漂移。
5. 清理 SQLite 语法债务与翻译层 sunset（R7 / Phase 4–5）：存量债务越低，新后端方言适配越接近“可移植子集 + 少量差异”。
6. 方言差异登记有界化（`DIALECT_DIFFS` 每条带 owner/测试/里程碑），防止翻译层线性膨胀。
7. 不引入最低公共分母 SQL / 全量 ORM 重写：行业经验显示 ORM/方言抽象能降低接入成本，但无法消除隔离、DDL、事务与运维差异，且会与 523 表/1,127 文件 raw SQL 现状冲突。

**明确不做**：不承诺“任意数据库开箱即用”；不为降低新后端成本而削弱 PG 的 RLS/角色/事务红线；不维持多生产引擎双主；不把 Phase 1.6 变成 PG 主线的前置阻塞（并行推进，PG 主线优先）。

#### 3.11.4 PG/SQLite 单一事实（SSOT）审视与架构准备

> 证据与逐项取证：[research-db-neutralization-and-new-backend-cost-2026-12-28.md](./research-db-neutralization-and-new-backend-cost-2026-12-28.md) §7；下列行号/计数均为 **2026-12-28 快照**，实现时以代码真源为准。本节把 §3.10 的 SSOT 原则落到**代码架构层**：先识别 PG/SQLite 两套事实的重复与泄漏，再用 WP1–WP11 收敛。

**判定标准（每条事实必须能回答四问）**
1. **可执行真源在哪**（代码常量/注册表/YAML/Protocol 实现，唯一 owner）？
2. **谁派生/谁消费**（生成器、profile 注册表、provider 接口；消费方只读不二次声明）？
3. **漂移守卫是什么**（生成器 `--check`、契约测试、全仓扫描、只降不升基线）？
4. **过渡兼容何时到期**（兼容别名/re-export/旧脚本名必须有 removal_phase，禁止永久双写）？

**SSOT 重复与泄漏矩阵（S1–S10，2026-12-28 快照）**

| 编号 | 事实域 | 当前重复或泄漏证据 | 目标唯一真源与消费方式 | 漂移守卫 |
|---|---|---|---|---|
| **S1** | 后端身份/角色/env/DSN | 通用契约核心 `meta/core/db_backends.py:33` 反向 import PG 专有模块 `meta.core.pg_rls` 的 `MIN_PG_VERSION`/`ROLE_APP`/`ROLE_MIGRATOR`/`ROLE_OPS`；`:124-165` 在通用核心内嵌 `ENV_RUNTIME_PG_DSN='PG_DSN'`、`ENV_RUNTIME_PG_ROLE_DSNS`（`META_MIGRATOR_DSN`/`META_APP_DSN`/`META_OPS_DSN`）、`ENV_TEST_PG_*` 与槽位 env 名，`allowed_dsn_env_names()` 显式并入 PG 角色 DSN；`meta/core/sql_adapters.py:2276` 直接读 `os.environ.get('PG_DSN')`，`:2285-2297` 内嵌 `PG_APP_NAME`/`PGDATABASE`/`PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD` 默认值；`meta/core/migration_runner.py:124-138` 硬编码 `PG_BASELINE_SCHEMA_PATH`/`PG_BASELINE_RLS_PATH`/`PG_MIGRATION_*` env；`meta/core/pg_ops.py:42` 硬编码 `PG_RLS_ARTIFACT_REL`；`scripts/lib/pg_ops_common.sh:49-64` 硬编码 `pg`/`sqlite`/`PG_DSN`/`mask_pg_dsn` | 通用契约模块只声明中性枚举/Protocol/注册/校验；PG 常量、env 名、角色映射、DSN 规则迁入 PG profile 模块（如 `meta/core/backend_profiles/pg.py`），由注册表登记；`pg_rls.py` 仍是 PG 隔离契约真源，但只被 PG profile/隔离 provider 消费，不再被通用核心 import；adapter/迁移/运维从 profile 取 env 名；shell 提供中性 `mask_dsn` | import 边界契约测试（通用核心不得 import PG 专有模块）；全仓扫描禁止白名单/profile 外硬编码后端 env 名；单测断言 `allowed_dsn_env_names()` 仅由 profile 派生；兼容 re-export 必须带到期 |
| **S2** | 结构 YAML → 各后端 DDL 快照 | `meta/core/schema_generator.py:458-475` 双份 `TYPE_MAPPING`/`PG_TYPE_MAPPING`；`:479-486` `dialect`/`is_postgres` 及 16 处分支（`:540/:559/:571/:615/:637/:800/:802/:815/:821/:826/:943/:947/:955/:1021/:1052`）；`_sql_check`（`:489-500`）在 `dialect != 'sqlite'` 时直接 `return None`，**PG DDL 静默省略 enum CHECK**；`SchemaMigrator` 内 `sqlite_master`/trigger 分支（`:1385/:1450/:1575`）与 PG `pg_indexes` 分支（`:1834`）；`meta/tools/sync_schema.py:35-36` 硬编码两份快照路径、`:491` 分支；消费方硬编码 `generated_schema.sql`：`meta/core/identity_contract.py:733`、`meta/core/unique_constraint_plan.py:325/334`、`meta/tools/tm_masterdata_lint.py:150`、`meta/tools/wms_masterdata_lint.py:20`、`scripts/rebuild_tenant_views.py:24`、`scripts/test_entry.py:1750`；而 profile 已声明 `schema_snapshot_name`（`db_backends.py:227/269/300`）与 `schema_snapshot_path()`（`:15573`） | `SchemaDDLProvider` 按 profile 实现：类型映射、CHECK/约束、IDENTITY/序列、索引/视图、快照名；`schema_generator` 退化为中性编排；`sync_schema --check` 循环所有 active profile；所有消费方改用 `schema_snapshot_path(backend)`；PG enum CHECK 要么真实渲染，要么登记为 `DIALECT_DIFFS` 并配双后端测试，**禁止静默丢弃** | 每个 profile 快照 `--check`；扫描禁止 profile/generator 外硬编码 `generated_schema*.sql`；契约测试断言 active profile 均有快照且可再生成；enum CHECK 差异有显式测试或登记 |
| **S3** | 方言翻译与禁用规则 | `DIALECT_DIFFS` 18 条（`db_backends.py:311-493`）的 `impl` 为自由文本；`meta/core/sql_adapters.py` 3,380 行承载 `SQLiteAdapter`（`:1338`）、`MySQLAdapter`（`:1911`，预留半成品）、`PostgreSQLAdapter`（`:2155`）；**禁用规则已漂移**：`PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（`sql_adapters.py:53-59`）含会话级 `SET`、`RESET`/`DISCARD`、advisory lock，而 `PG_INCOMPATIBLE_SQL_PATTERNS`（`db_backends.py:498-510`）含 `AUTOINCREMENT`/`PRAGMA`/`sqlite_master`/`INSERT OR`/`datetime('now')`/`strftime`/`SET`/advisory lock 却**缺 `RESET`/`DISCARD`**；`migration_runner.py:36/256/262` 的 `pg_compat` 只消费后者，导致迁移可绕过会话级 `RESET`/`DISCARD` 检查 | 定义 `DialectStrategy` Protocol（翻译、参数归一、类型映射、introspection、禁用规则）；各后端实现并注册；禁用规则合并为单一规则源，运行时与迁移 `pg_compat` 共用；`DIALECT_DIFFS` 每条绑定真实测试 nodeid；`MySQLAdapter` 明确为 `experimental` 插件或删除预留实现 | 契约测试断言运行时/迁移禁用规则同源且 `RESET`/`DISCARD` 均被拦截；`DIALECT_DIFFS` 每条测试 nodeid 存在；扫描禁止 adapter 内新增未登记正则/翻译项 |
| **S4** | 运行时工厂/启动/健康 | `meta/core/datasource.py:726-731` 字面量 `_DIALECT_TO_BACKEND`；`:754-759` 当 `TEST_DB_BACKEND` 存在时运行时 import `meta.tests.test_db_support`；`:764` `if backend == BACKEND_PG`；`:791` 断言实际 dialect；`meta/core/app_builder.py:7` 导入 `BACKEND_PG`/`BACKEND_SQLITE`，分支于 `:49/:182/:335/:757/:832/:852`，直连 `sqlite3.connect` 于 `:795/:1023`；`meta/server.py:507` `_is_pg`，分支于 `:509/:516/:531/:571/:576/:584/:590/:596/:732`，直连 `sqlite3.connect` 于 `:283/:306/:340/:400/:522`；`meta/core/db_health_monitor.py:388-390` `_runtime_backend_is_pg()`，分支于 `:398/:420` | 工厂按 profile/能力从 adapter 注册表创建，不 import 测试包；测试注入走显式测试入口/provider；启动/健康通过 provider 钩子与能力位分派；SQLite WAL/`-wal`/`-shm`/文件锁细节迁入 SQLite provider；白名单外禁止 `backend == 'pg'`/`_is_pg` 分支 | 运行时/业务层 import tests = 0 扫描；白名单外后端分支扫描只降不升；契约测试断言 fake backend 可经工厂与启动钩子装配 |
| **S5** | 迁移策略 | `meta/core/migration_runner.py:124-126` 硬编码基线路径，`:132-138` 硬编码锁/超时 env 与默认值，`:152` `PG_MIGRATIONS_TABLE`，`:324` `is_postgres` 及分支（`:331/:411/:972/:1485/:1664/:2091-2168`）；`:1475` 硬编码 `SELECT set_config('app.tenant_id', '1', true)` 而非 `pg_rls.GUC_TENANT_ID`（`pg_rls.py:24`）；CLI `--db-backend` 帮助文案固定 `sqlite/pg` 且未由注册表派生；`meta/core/migration_policy.py:22/24` 的 `PG_LEGACY_MAX_VERSION=585`/`PG_NEW_MIGRATION_MIN_VERSION=617` 为 PG 专用常量 | 迁移策略 provider 按 profile 提供：基线路径、迁移表、锁/超时 env、兼容检查规则、基线装载流程；CLI 选项由 profile 注册表派生；租户 GUC 名只从契约常量读取；PG 专有实现迁入 PG provider 模块 | 契约测试断言 CLI 选项 == 注册表；扫描禁止 PG provider 外硬编码 GUC/基线路径/迁移 env；迁移兼容规则与 S3 单一规则源联动 |
| **S6** | 环境变量/路径/租户键 | profile 已声明 `ENV_RUNTIME_SQLITE_PATH='SQLITE_DB_PATH'` + 别名 `ARCH_DB_PATH`（`db_backends.py:125-126`）与 `env_defaults`（`:244-248`：`TENANT_REQUIRE_CONTEXT=1`、`TENANT_SQL_REWRITE=shadow`、`TENANT_GUARD_STRICT=1`），但字面量在多处重复：`db_path.py:30`、`bo_framework.py:112-116`、`item_location_contract.py:744`、`org_relation_contract.py:815-816`、`sql_config.py:100`、`services/bo_pick_service.py:40-41`、`services/hu_consistency_service.py:445`、`services/user_authenticate.py:43`、`api/auth_api.py:51`、`api/intent_api.py:44`、`api/permission_set_dimension_scope_api.py:418-419`、`scripts/service_manager.py:464/1687/1757/1806/1849/1951`、`scripts/test_entry.py:907/1467/1515-1516`；租户键硬编码于 `tenant_context.py:102/179`、`sql_adapters.py:726`、`tenant_sql_rewriter.py:42`、`tenant_sql_guard.py:74` | `meta/core/db_path.py` 为 SQLite 路径唯一解析器（读取 profile env 常量与别名）；租户 env 键集中到契约常量模块（或 profile 派生常量），由 `tenant_context`/`sql_adapters`/`tenant_sql_rewriter`/`tenant_sql_guard` 消费；脚本经解析器/注册表读取，不复制字面量 | 全仓硬编码 env 字面量扫描（仅 profile/定义处白名单）；契约测试断言 profile `env_defaults` 与消费方读取一致 |
| **S7** | 测试清单/基础设施 | `meta/core/db_backends.py` 共 15,911 行，契约核心 1–636 行、测试清单 637–15,910 行：`TEST_READY_FILES` 1,696 项（`:637`）、`SQLITE_ONLY_TESTS` 2,401 项（`:2471`）、`SQLITE_ONLY_SCAFFOLDS` 18 项（`:15393`）、`SQLITE_ONLY_PATTERNS` 7 项（`:15519`）、`TEST_COMPAT_OBJECTS` 6 项（`:519`）；消费方 `scripts/test_entry.py:1781-1837`、`meta/tests/conftest.py:2028-2047`、`scripts/lint_tests.py:179/186/908/934/1492`；`meta/tests/test_db_support.py:360-381` 动态加载 provider，但 `:601` `_redirect_platform_sqlite_connect` 硬编码 `backend != 'pg'`；`meta/tests/pg_test_provider.py` 1,387 行 duck-typed；`conftest.py:301` `_pg_test_schema_cleanup` 实为通用非 SQLite 清理，`:900/:2506/:2755` 按 `resolve_test_backend() != BACKEND_SQLITE` 分支；CI `.github/workflows/tests.yml:168-172` 手写 5 文件清单，`:178-234` strict job `continue-on-error: true` | `scripts/gen_backend_manifests.py` 产出 per-backend manifest（就绪/跳过/脚手架/模式/兼容对象/方言差异），条目带 reason/owner/removal_phase；`test_entry`/`conftest`/`lint_tests`/CI 只读 manifest；`BackendTestProvider` 正式 Protocol；conftest 清理函数中性命名；CI job 矩阵由 profile/manifest 派生 | 生成器 `--check` 接入 CI；禁止手改生成物；契约测试校验 manifest schema 与条目字段；新增测试文件未登记即失败；strict job 转阻塞时间表登记 |
| **S8** | 运维/脚本 | `meta/core/pg_ops.py:628` 的通用 `dispatch_backend` 位于 PG 命名模块；`scripts/lib/pg_ops_common.sh` 全为 PG 命名并含 `mask_pg_dsn`（`:64`）、硬编码 `pg`/`sqlite`（`:53`）；`scripts/backup_db.py:58/242/275`、`scripts/recover_db.py:437/461/608`、`scripts/health-check.sh:260/359`、`scripts/service_manager.py:1918-1931` 存在 PG 分支或直接 import PG 函数 | 新增 `meta/core/db_ops.py` 中性门面 + `OpsProvider` 插件（`meta/core/ops_providers/pg_ops.py`、`sqlite_ops.py`）；`meta/core/pg_ops.py` 保留兼容别名至 Phase 5；shell 中性化 `db_ops_common.sh` 并保留旧名 source 兼容；业务脚本只调门面 | 扫描脚本直接 import `pg_ops`（兼容别名模块除外）；SQLite/PG 运维回归；fake backend ops provider smoke；旧 shell 入口兼容测试 |
| **S9** | 生成物/文档 | `sync_schema.py:35-36` 认识两份快照名；`pg_ops.py:42` 认识 RLS 产物路径；`docs/specs/INDEX.md` 为生成物；本 spec/research 的计数为快照说明 | 生成物清单（快照名、RLS 产物、manifest、spec 索引）由 profile/provider 声明，统一 `--check` 循环；文档只引用真源并标注快照日期 | 所有生成物 `--check` 通过；文档不复制注册表真值；快照计数变更不手改历史数字 |
| **S10** | 测试语义/兼容债 | PG 兼容对象当前无条件安装（§3.12 #7）；strict job 非阻塞（`tests.yml:178-234`）；2,401 条 SQLite-only skip 登记；后端相关测试分支散落 conftest/lint | 就绪/跳过/兼容语义由 manifest 显式声明；strict 模式门禁转正有时间表；禁止静默跳过造成假绿；兼容对象逐项带移除阶段且只降不升 | manifest `--check`；skip/兼容条目计数只降不升棘轮；strict job 可见性与转正计划；`PG_TEST_COMPAT=0` 契约测试 |

**审视结论**
- **最大风险不是“支持了几个后端”，而是“同一事实有两份实现且已经漂移”**：`RESET`/`DISCARD` 规则只在运行时存在、迁移 `pg_compat` 缺失（S3）；PG DDL 静默省略 enum CHECK（S2）；通用契约核心反向依赖 PG 模块（S1）；运行时工厂反向 import 测试包（S4）；测试清单以 1.5 万行手工元组存在（S7）。
- **中性化不是“把所有后端代码塞进一个通用模块”**：正确形态是“小核心（注册/校验/协议）+ 每后端 profile/provider 插件 + 生成物/清单 + 守卫”；后端专有逻辑允许存在，但必须登记在 `BACKEND_SPECIFIC_MODULE_ALLOWLIST` 并由全仓扫描约束。
- **收敛顺序**：先冻结基线与守卫（WP1）→ 拆通用核心/PG profile、去运行时测试耦合、清单生成化（WP2–WP4）→ DDL/迁移/启动/运维 provider 与规则去重、fake backend 契约（WP5–WP7、WP9–WP10）→ env/路径/租户键与 CI 派生（WP8、WP11）。
- **红线（不得）**：不得以中性化名义放宽 PG 的 RLS/角色/事务红线；不得为通过守卫抬高冻结基线或删除守卫；不得让通用核心长期 import PG 专有模块（过渡 re-export 必须登记到期）；不得让运行时/业务层 import `meta.tests.*`；不得手改生成物或 manifest；不得在 provider 白名单外新增后端字面量分支；不得把 PG CHECK 等差异静默丢弃当作兼容。

#### 3.11.5 Phase 1.6 任务细化（WP1–WP11 子任务、接口、测试与 DoD）

> 本节是 §3.11.4 WP1–WP11 的**执行级拆分**：每个子任务给出目标文件、接口/契约、测试与完成定义（DoD）。代码行号/计数均为 **2026-12-28 快照**，实施时以代码真源为准；`WPn.m` 为任务编号，不改变 §3.11.4 的决策口径。所有兼容别名必须登记 `removal_phase`，禁止永久双写；所有生成物必须由脚本再生成并 `--check`，禁止手改。

##### 3.11.5.1 目标模块布局与兼容边界

| 目标模块/路径 | 职责与唯一事实 | 迁移来源（2026-12-28 快照） | 兼容别名与到期 |
|---|---|---|---|
| `meta/core/backend_contracts.py` | 中性枚举/状态、`BackendProfile`、`BackendCapabilities`、`ForbiddenSqlPattern`、Provider Protocol、注册表 API、校验与异常、`COMPAT_ALIASES` 兼容别名登记表；**不 import PG 专有模块/测试包** | `db_backends.py` 契约核心 1–636 行（常量、状态、profile、能力位、DIALECT_DIFFS 容器、错误、槽位常量） | `db_backends.py` 保留 re-export 门面至 Phase 5；门面不得新增逻辑；兼容别名须在 `COMPAT_ALIASES` 登记 `owner`/`removal_phase` |
| `meta/core/backend_profiles/__init__.py`、`sqlite.py`、`pg.py` | 每后端 profile 实例与 provider 引用；PG env/角色 DSN/默认值/RLS 常量只在此与 PG provider 消费；SQLite env/路径别名/默认值 | `db_backends.py:33` 的 `pg_rls` import、`:124-165` 的 PG env/角色 DSN、`:214-305` 的 profile 定义；`pg_rls.py` 保持 PG 隔离契约真源 | `pg_rls.PG_PROFILE_DEFAULTS` 别名至 Phase 4；`db_backends.BACKEND_PROFILES` 与 `ENV_*` 旧导入路径经门面至 Phase 5 |
| `meta/core/backend_manifests/pg.json`、`sqlite.json` | 生成的 per-backend manifest：就绪/跳过/脚手架/模式/兼容对象/方言差异/CI 核心清单；条目带 reason/owner/removal_phase | 替代 `db_backends.py:637-15910` 的巨型手工元组；消费方 `test_entry.py`/`conftest.py`/`lint_tests.py`/CI | `db_backends.TEST_READY_FILES`/`PG_READY_TEST_FILES`/`SQLITE_ONLY_*`/`TEST_COMPAT_OBJECTS` 兼容视图至 Phase 4；不得手改 |
| `meta/core/dialect_strategies/__init__.py`、`sqlite.py`、`pg.py` | `DialectStrategy` 实现：翻译/参数归一/禁用规则/introspection；禁用规则唯一来源（运行时+迁移共用） | `sql_adapters.py` 的 `SQLiteAdapter`（`:1338`）、`PostgreSQLAdapter`（`:2155`）、`PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（`:53-59`）、`PG_INCOMPATIBLE_SQL_PATTERNS`（`db_backends.py:498-510`） | `SQLiteAdapter`/`PostgreSQLAdapter`/`translate_sql_to_postgres` 兼容别名至 Phase 5；旧规则常量派生视图至 Phase 4 |
| `meta/core/schema_ddl/__init__.py`、`sqlite.py`、`pg.py` | `SchemaDDLProvider` 实现：类型映射/CHECK/IDENTITY/索引/视图/内省/快照名；`schema_generator.py` 退化为中性编排 | `schema_generator.py:458-475` 双类型表、`:479-500` 分支与 `_sql_check`、`:540-1052` 16 处 `is_postgres` 分支、`:1385/:1450/:1575/:1834` 内省分支 | `SchemaGenerator(dialect=...)` 旧构造兼容至 Phase 4；快照名消费方统一走 `schema_snapshot_path(backend)` |
| `meta/core/migration_providers/__init__.py`、`sqlite.py`、`pg.py` | `MigrationProvider` 实现：基线路径/迁移表/锁与超时/兼容规则/基线装载/版本常量 | `migration_runner.py:124-138` 路径/env/超时、`:152` `PG_MIGRATIONS_TABLE`、`:324` 分支、`:1475` 租户 GUC 硬编码；`migration_policy.py:22/24` | `migration_runner.PG_*` 旧常量兼容至 Phase 4；`pg_compat` 与运行时规则同源 |
| `meta/core/isolation_providers/__init__.py`、`sqlite.py`、`pg.py` | `IsolationProvider`：隔离机制声明、事务租户绑定、GUC/上下文校验；PG 消费 `pg_rls` 常量，SQLite 声明应用层模式 | `pg_rls.py` 常量（`GUC_TENANT_ID` 等）、`tenant_context.py`/`tenant_sql_guard.py` 的租户上下文入口 | `pg_rls` 模块名保留（PG 契约真源）；通用核心不得 import |
| `meta/core/ops_providers/__init__.py`、`pg_ops.py`、`sqlite_ops.py` + `meta/core/db_ops.py` | `OpsProvider` 实现 + 中性门面：`resolve_backend`/`mask_dsn`/`health_checks`/`backup`/`verify_backup`/`restore_drill` | `pg_ops.py`（`dispatch_backend` `:628`、`mask_dsn`、`resolve_ops_pg_dsn`、健康/备份函数）、`scripts/backup_db.py`/`recover_db.py` 的 SQLite 逻辑 | `pg_ops.py` 保留兼容别名至 Phase 5；旧函数名可转发；业务脚本只调 `db_ops` |
| `scripts/lib/db_ops_common.sh` | shell 中性 helper：仓库根、Python/CLI 解析、`resolve_db_backend`、`mask_dsn`、`is_backend` | `scripts/lib/pg_ops_common.sh:49-64` 的硬编码 `pg`/`sqlite`/`PG_DSN`/`mask_pg_dsn` | `pg_ops_common.sh` 保留 source 兼容（旧函数名转发）至 Phase 5 |
| `scripts/check_db_ssot.py` + `db_ssot_baseline.json` | SSOT 扫描器 + 冻结基线（只降不升）；WP1 落地，后续 WP 持续消费 | 新增；扫描规则见 §3.11.5.3 WP1 | 基线为评审决策物（非生成物）；新增条目需 reason/owner/removal_phase 并人工评审 |
| `scripts/gen_backend_manifests.py` | manifest 生成器：`--write`/`--check`/`--backend`，确定性排序，禁止手改 | 新增；输入为 profile 注册表 + 现有清单/`DIALECT_DIFFS` 元数据 | 生成物 `meta/core/backend_manifests/*.json` 入库；`--check` 接入 CI |

**通用契约核心的硬边界**：`backend_contracts.py`、`datasource.py`、`app_builder.py`、`server.py`、`schema_generator.py`、`migration_runner.py`、`db_health_monitor.py` 不得 import `meta.core.pg_rls`、`meta.core.pg_ops`、`meta.core.backend_profiles.pg`、`meta.tests.*`；需要后端差异时只经注册表 `resolve_provider(backend, kind)` 取 Provider 或读能力位。

##### 3.11.5.2 公共契约（Protocol/注册表/校验）

**注册表 API（`meta/core/backend_contracts.py`）**

- `register_profile(profile, *, allow_override=False) -> None`：重复注册默认抛 `BackendConfigError`；测试插件可用 `allow_override=True` 且需显式测试上下文。
- `get_profile(backend) -> BackendProfile`：未知后端抛 `BackendConfigError`（禁止回落 SQLite）。
- `list_profiles(status=None) -> tuple[BackendProfile, ...]`：按 status 过滤，供 CLI/CI/schema-check 派生。
- `resolve_provider(backend, kind) -> Any`：`kind` 取 `dialect_strategy`/`schema_ddl`/`migration`/`isolation`/`ops`/`runtime`/`test`；profile 未声明或模块加载失败抛 `BackendProviderMissingError`（fail-closed，禁止静默 no-op）。
- `resolve_runtime_backend(env=None) -> str` / `resolve_test_backend(env=None) -> str`：只读 `ENV_RUNTIME_BACKEND`/`ENV_TEST_BACKEND`，默认值与合法集合由 profile 派生；非法值 fail-fast。
- `allowed_dsn_env_names() -> tuple[str, ...]`：仅从已注册 profile 的 `dsn_env` + 角色 DSN 映射派生，不硬编码。
- `schema_snapshot_path(backend) -> Path`：基于 profile `schema_snapshot_name` 解析；无快照声明的后端抛 `BackendConfigError`。
- `validate_profile(profile) -> None`：校验名称/状态/能力位/provider 完整性；`supported` 必须满足 `REQUIRED_SUPPORTED_CAPABILITIES`（含 `rls_force`/`tenant_context_fail_closed`）且 6 类 Provider 齐全；`retired` 过渡期同样要求 6 类 Provider 可用；`experimental` 至少要求 `dialect_strategy` + `test`，缺项须在 profile 显式列出并由使用方 fail-closed。
- 异常层级：`BackendConfigError`（配置/校验/未知后端）、`BackendProviderMissingError`、`BackendCapabilityError`（能力不满足）、`BackendNotFoundError`（可并入配置错误，保持单一基类）。

**`BackendProfile` 扩展字段（向后兼容构造）**

- 保留现有字段（`name/status/runtime_env/dsn_env/sqlite_path_env/.../schema_snapshot_name/test_forbidden_*`）。
- 新增 `providers: Mapping[str, str] = MappingProxyType({})`：`kind -> 'module:factory'` 或已注册 provider 标识；PG/SQLite profile 填全 6 类；解析由 `resolve_provider` 懒加载，避免循环 import。
- 新增 `dialects: Tuple[str, ...] = ()`：DSN scheme/适配器别名（PG：`postgresql`/`pg`；SQLite：`sqlite`/`sqlite3`），替代 `datasource.py:726-731` 字面量映射。
- 新增 `env_constants: Mapping[str, str] = MappingProxyType({})`：该后端 env 名/默认值/角色映射（PG 角色 DSN、测试 env、槽位派生），供消费方只读。
- 新增 `capability_notes: Mapping[str, str] = MappingProxyType({})`：experimental/retired 缺项或限制说明（用于报告/守卫，不替代能力位）。

**Provider Protocol 最小面**

- `DialectStrategy`：`backend`；`normalize_sql(sql: str, has_params: bool = True) -> str`；`forbidden_patterns(scope: str = 'both') -> tuple[ForbiddenSqlPattern, ...]`（`scope` 取 `runtime`/`migration`/`both`）；`introspect_columns(conn, table: str) -> tuple[ColumnInfo, ...]`；`type_mapping()` 委托 `SchemaDDLProvider`，不复制第二份类型表；`translate_statement(sql, has_params)` 兼容旧入口。
- `SchemaDDLProvider`：`backend`；`snapshot_name() -> str`；`snapshot_path() -> Path`；`type_mapping() -> Mapping[str, str]`（类型映射唯一真源）；`sql_type(field) -> str`；`sql_check(field) -> Optional[str]`（PG enum CHECK 不得静默 `None`，见 WP5.2）；`column_definition(field, ...) -> str`；`identity_clause(field) -> str`；`create_table_sql(table_spec, ...) -> str`；`create_index_sql(index_spec, ...) -> str`；`view_sql(view_spec, ...) -> str`；`list_tables/list_columns/list_indexes/list_triggers(conn, ...)`；`rebuild_table_with_checks(...)`（SQLite 专用语义由 SQLite provider 实现，PG provider 走 `ALTER`/重建策略）。
- `MigrationProvider`：`backend`；`baseline_paths() -> tuple[Path, ...]`；`baseline_migration_name() -> str`；`migrations_table() -> str`；`lock_config() -> MigrationLockConfig`（锁模式/键/超时 env 名/默认值）；`compat_patterns() -> tuple[ForbiddenSqlPattern, ...]`（必须来自 `DialectStrategy` 同一规则源，`scope` 含 `migration`）；`legacy_max_version() -> Optional[int]`；`new_migration_min_version() -> Optional[int]`；`apply_baseline(conn, ...) -> None`；`tenant_guc_name() -> Optional[str]`（仅 PG 返回 `pg_rls.GUC_TENANT_ID`）。
- `IsolationProvider`：`backend`；`mechanism() -> str`；`bind_transaction_tenant(conn, tenant_id) -> None`（PG：`SELECT set_config(<GUC>, %s, true)`，GUC 名取自 `pg_rls`；SQLite：应用层上下文/no-op）；`transaction_tenant_guc() -> Optional[str]`；`required_rls() -> bool`；`verify_context(conn) -> bool`（PG 校验 `current_setting` 非空）。
- `RuntimeProvider`：`backend`；`prepare_startup(ctx) -> None`；`create_health_monitor(ctx)`；`shutdown(ctx) -> None`；SQLite 实现承载 WAL/`-wal`/`-shm`/文件锁/`sqlite3.connect` 细节；PG 实现承载连接池/RLS 产物校验/迁移后检查。
- `OpsProvider`：`backend`；`resolve_dsn(env=None) -> str`；`mask_dsn(dsn) -> str`；`health_checks(env=None) -> tuple[HealthCheckResult, ...]`；`backup(...) -> BackupResult`；`verify_backup(...) -> VerifyResult`；`restore_drill(...) -> RestoreResult`。
- `BackendTestProvider`：`backend`；`preflight(config) -> PreflightResult`；`make_ds(...)`；`make_seed(...)`；`clone_seed(...)`；`bind_session_seed(...)`；`release_session_seed(...)`；`cleanup_all(...)`；`cleanup_case_state(...)`；`case_ds_used(...)`；`app_data_source(...)`；`app_scope_key(...)`；`wrap_platform_data_source(...)`；`prepare_test_backend(...)`；`sweep_orphan_schemas(...)`；`install_compat_objects(...)`（非 PG no-op 但必须显式声明）；入参统一为中性 `TestBackendConfig`（`backend/dsn/test_schema_prefix/statement_timeout_ms/schema_ttl_hours/app_name/slot/compat_enabled`），不得读取运行时 `DB_BACKEND`。

**运行时测试注入契约（替代 `datasource.py:754-759`）**

- `meta/core/datasource.py` 暴露 `register_runtime_override(hook)` / `clear_runtime_override()`，`hook` 实现 `create_data_source(backend, **kwargs)` 与 `active()`；生产进程不得注册。
- 测试侧在 `meta/tests/conftest.py`/`test_db_support.preflight()` 中显式注册 `BackendTestProvider` 的 override；`TEST_DB_BACKEND`/`TEST_PG_DSN` 等测试 env 只在 `meta/tests/*` 与测试入口读取，运行时核心不得出现字面量。
- 若 `TEST_DB_BACKEND` 已设置但未注册 override，测试入口 preflight 必须 fail-fast 并提示通过合法入口运行，禁止静默回落 SQLite。

##### 3.11.5.3 任务分解（WP1–WP11）

**WP1 — SSOT 守卫与冻结基线（P0，S1–S10）**

依赖：无；先于其他 WP 落地，为后续 WP 提供“只降不升”的度量。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP1.1 | `scripts/check_db_ssot.py`（新增） | 实现确定性扫描器（AST + 文本正则结合，排序输出，支持 `--check`/`--format json`/`--baseline`/`--update-baseline --reason`）。规则：R1 通用核心 import PG 专有模块（`meta/core/` 白名单外出现 `pg_rls`/`pg_ops`/`backend_profiles.pg`）；R2 运行时/业务层（`meta/core`、`meta/services`、`meta/api`、`meta/server.py`、`meta/tools`）import `meta.tests.*`；R3 白名单外后端字面量分支（`== 'pg'`/`== 'sqlite'`/`== BACKEND_*`/`_is_pg`/`dialect == 'postgresql'`）；R4 硬编码生成物名（`generated_schema.sql`/`generated_schema_pg.sql`/`generated_rls.sql`）；R5 硬编码后端 env/DSN/租户 env 字面量（`PG_DSN`/`META_*_DSN`/`SQLITE_DB_PATH`/`ARCH_DB_PATH`/`DB_BACKEND`/`TEST_DB_BACKEND`/`PG_TEST_*`/`TENANT_*` 等）；R6 adapter 内未登记翻译/正则项（`re.compile`/`_PATTERNS` 不在 strategy/manifest 登记）；R7 运行时直接读测试 env 字面量。白名单按 §3.11.5.1 的 provider/profile 目录与生成器目录限定，不得宽泛排除 `meta/core` | `python scripts/check_db_ssot.py --check` 退出码 0；注入临时违规样例（单测/临时文件）必失败；同输入两次扫描输出字节一致；扫描不依赖 git 历史 |
| WP1.2 | `docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json`（新增，非生成物） | schema：`schema_version`、`snapshot_date`（2026-12-28）、`policy`（`only_decrease: true`）、`rules`（R1–R7 计数与说明）、`entries`（`rule`/`file`/`key`/`category`/`reason`/`owner`/`removal_phase`/`line_at_snapshot`；匹配用稳定 `key`，行号仅作快照说明避免漂移误报）。初始条目覆盖 §3.11.4 S1–S10 取证点（`db_backends.py:33`、`datasource.py:754-759`、`db_backends.py:637-15910`、`sql_adapters.py:53-59`、`pg_ops.py:42/628` 等） | 基线 schema 契约测试通过；每条含 reason/owner/removal_phase；基线计数与扫描结果一致；评审记录基线冻结 |
| WP1.3 | `meta/tests/service/sql/test_db_ssot_guard.py`（新增） | 用例：基线 schema/字段完整；当前违规集合是基线的子集（只降不升）；基线中已修复条目必须删除（防止僵尸豁免）；新增文件/新文件违规零容忍；扫描器白名单外不得出现后端字面量；`resolve_runtime_backend`/`resolve_test_backend` 无 `meta.tests` import；扫描结果稳定；`--update-baseline` 无 `--reason` 必失败 | `python scripts/test_entry.py --db=sqlite --file meta/tests/service/sql/test_db_ssot_guard.py` 通过；`--db=pg` 同文件通过；新增违规的红灯用例通过 |
| WP1.4 | `scripts/check_db_ssot.py` CLI + 文档 | `--check` 默认只读；`--update-baseline --reason <text>` 才写文件且需人工审；输出违规 `rule/file/key/owner/removal_phase`；不自动放宽基线 | CLI 单测覆盖退出码 0/1/2；帮助文本说明红线；CI 接入在 WP11.3 |

DoD：基线冻结、可复现、只降不升；任何 WP 完成时必须同步降低对应基线条目；禁止以修改白名单/抬高计数替代修复。

**WP2 — 通用契约核心与 PG/SQLite Profile 拆分（P0，S1）**

依赖：WP1.1/WP1.2（基线可度量）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP2.1 | `meta/core/backend_contracts.py`（新增）；`meta/core/db_backends.py`（改为门面） | 迁出契约核心 1–636 行：状态常量、env 常量（中性部分）、`BackendCapabilities`、`BackendProfile`、`DIALECT_DIFFS` 容器/校验、槽位常量（`AGENT_SLOT`/`SM_SLOT`/`AGENT_PORT`/`BACKEND_PORT`/`SLOT_PORT_STRIDE`/`DEFAULT_SLOT` 属多 Agent 中性能力，保留在契约模块）、错误类、注册表 API；删除对 `meta.core.pg_rls` 的 import（原 `db_backends.py:33`）；`db_backends.py` 只做 re-export 门面（目标 < 200 行，禁止新增逻辑） | import 边界契约测试：`backend_contracts.py` 不得出现 `pg_rls`/`pg_ops`/`meta.tests`；现有 `test_db_backends_contract.py` 全绿；`from meta.core.db_backends import ...` 旧导入全兼容 |
| WP2.2 | `meta/core/backend_profiles/__init__.py`、`pg.py`（新增） | 迁入 PG env 常量（`ENV_RUNTIME_PG_DSN`、`ENV_RUNTIME_PG_ROLE_DSNS`、`ENV_TEST_PG_*`、`DEFAULT_PG_*`）、角色 DSN 映射、`allowed_dsn_env_names()` 的 PG 贡献、`env_defaults`、`min_version=MIN_PG_VERSION`、provider 引用（6 类）；仅此模块与 PG provider 可 import `meta.core.pg_rls`；`pg_rls.PG_PROFILE_DEFAULTS` 保留派生别名并登记到期 Phase 4 | 单测：`allowed_dsn_env_names()` 仅由 profile 派生且包含 `PG_DSN`/`META_MIGRATOR_DSN`/`META_APP_DSN`/`META_OPS_DSN`；`PG_PROFILE_DEFAULTS` 与 `BACKEND_PROFILES['pg'].env_defaults` 一致；未知后端 fail-fast；PG 模块 import 仅出现在白名单文件 |
| WP2.3 | `meta/core/backend_profiles/sqlite.py`（新增） | 迁入 SQLite env/路径常量（`SQLITE_DB_PATH`、`ARCH_DB_PATH`、`SQLITE_DB_DIR` 定义处）、`schema_snapshot_name`、`test_schema_prefix`、能力位（`row_filter_app_only`、`rls_force=False`、`tenant_context_fail_closed=False`）、provider 引用；status 保持 `retired`；明确 `missing_capabilities` 说明（不得冒充 supported） | 单测：SQLite profile 字段与 2026-12-28 快照一致；`schema_snapshot_path('sqlite')` 指向 `meta/schemas/generated_schema.sql`；`supported` 校验拒绝 SQLite 能力位 |
| WP2.4 | `meta/core/backend_contracts.py` | 实现 `resolve_provider` 懒加载与 `validate_profile`：`supported` 要求 6 类 Provider 齐全 + `REQUIRED_SUPPORTED_CAPABILITIES` + `isolation_mechanism == 'rls'`；`retired` 要求 6 类 Provider 可用；`experimental` 至少 `dialect_strategy` + `test`，缺项显式声明并在运行/运维路径 fail-closed；循环依赖检测（provider 模块 import 契约模块允许，反向禁止） | 契约单测：缺 provider 的 supported profile 抛 `BackendCapabilityError`；未知 provider 抛 `BackendProviderMissingError`；重复注册失败；测试插件 `allow_override=True` 可控 |
| WP2.5 | `meta/core/sql_adapters.py`、`meta/core/migration_runner.py`、`meta/core/pg_ops.py` | 消费方改从 profile/contracts 取 env 名与默认值：`sql_adapters.py:2276-2297` 不再硬编码 `PG_DSN`/`PGAPPNAME`/`PGDATABASE`/`PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD`，改为 profile `env_constants`；`migration_runner.py:124-138`/`pg_ops.py:42` 的 PG 常量在 WP6/WP7 迁入 provider 前先经 profile 读取，不再直接 import `pg_rls` 常量；`pg_rls` 仍为 PG 隔离契约真源 | 扫描 R5 基线下降；单测覆盖 env 默认值/角色 DSN 解析；PG adapter 测试通过；`migration_runner --dry-run`/`pg_ops health` 冒烟通过 |
| WP2.6 | 兼容与文档 | 在 `backend_contracts.COMPAT_ALIASES` 登记兼容别名/到期（`db_backends` 门面 Phase 5、`pg_rls.PG_PROFILE_DEFAULTS` Phase 4、`ENV_*` 旧导入路径经门面 Phase 5、测试清单兼容视图 Phase 4），`validate_compat_aliases()` 校验字段完整与别名唯一；更新 §3.11.5.1 表与基线 | 兼容测试：旧导入可用；每个别名有 `owner`/`removal_phase` 并在 `test_db_ssot_guard.py` 守卫中登记；无新增 emoji |

DoD：通用契约核心不 import PG 专有模块/测试包；`allowed_dsn_env_names()` 仅由 profile 派生；PG/SQLite profile 自描述；`db_backends.py` 门面兼容旧导入；WP1 基线 R1/R5 对应条目下降。

**WP3 — 运行时工厂去测试耦合与适配器注册（P0，S4）**

依赖：WP2.1/WP2.3/WP2.4。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP3.1 | `meta/core/datasource.py` | 删除 `:754-759` 的 `if os.environ.get('TEST_DB_BACKEND'): import meta.tests.test_db_support`；`_DIALECT_TO_BACKEND`（`:726-731`）改由 profile `dialects` 派生；`create_runtime_data_source` 按 profile/provider 从适配器工厂创建，删除 `:764` `if backend == BACKEND_PG` 分支；`:791` dialect 断言用 profile 期望值；`_force_runtime_profile_env` 只消费 profile `env_defaults`/`env_constants` | 运行时核心无 `meta.tests` import（扫描 R2 = 0）；未知 backend/dialect fail-fast；现有 datasource 单测通过；fake backend 可经工厂创建（WP10 联动） |
| WP3.2 | `meta/core/datasource.py`、`meta/core/backend_contracts.py` | 新增 `register_runtime_override(hook)`/`clear_runtime_override()` 与 `RuntimeTestHook` 协议；运行时只在显式注册时调用 hook；`TEST_DB_BACKEND` 字面量移出运行时核心（只在测试支持/入口读取）；若测试 env 已设但无 hook，由测试入口 preflight 报错 | 单测：生产路径无 hook 正常按 `DB_BACKEND`；注册 hook 后走测试 provider；测试 env 无 hook 时 preflight 失败并提示；扫描 R7 基线下降 |
| WP3.3 | `meta/core/backend_contracts.py`、`meta/core/sql_adapters.py`、profiles | 适配器工厂注册表：`register_adapter(backend, factory)`/`get_adapter(backend)`/`list_adapters()`；SQLite/PG 在各自 profile/strategy 注册；`get_adapter` 对未知/禁用后端 fail-closed；`SQLiteAdapter`/`PostgreSQLAdapter` 兼容导出保留至 Phase 5；测试期禁止适配器/驱动检查仍由 profile `test_forbidden_adapters`/`test_forbidden_drivers` 驱动 | 单测：工厂不构造 `SQLiteAdapter` 于 PG；`get_adapter('unknown')` 失败；旧 `get_data_source('sqlite')`/`get_data_source('pg')` 兼容；扫描 R3 对应条目下降 |
| WP3.4 | `meta/tests/test_db_support.py`、`meta/tests/conftest.py` | `get_provider` 保持动态加载但类型改为 `BackendTestProvider` 协议；`_redirect_platform_sqlite_connect` 的 `backend != 'pg'` 改为读取 provider 声明/能力位；conftest 在 session 启动显式注册 runtime override；`TEST_DB_BACKEND` 解析只走测试入口/支持模块 | 单测：测试入口 `--db=sqlite`/`--db=pg` 行为不变；PG 下禁止 SQLite 驱动断言仍生效；扫描 R2 零违规；`conftest` 冒烟套件通过 |

DoD：运行时/业务层 import `meta.tests.*` = 0；运行时核心无测试 env 字面量；工厂与适配器由 profile/注册表驱动；fake backend 工厂路径可装配。

**WP4 — Per-backend Manifest 生成化（P0，S7）**

依赖：WP2.4（profile/注册表稳定）；可与 WP2.2/WP2.3 并行开发，合并前对齐。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP4.1 | `scripts/gen_backend_manifests.py`（新增） | 输入：已注册 profile、现有 `TEST_READY_FILES`（1,698）/`SQLITE_ONLY_TESTS`（2,401）/`SQLITE_ONLY_SCAFFOLDS`（18）/`SQLITE_ONLY_PATTERNS`（7）/`TEST_COMPAT_OBJECTS`（6）/`DIALECT_DIFFS`（18）；输出 `meta/core/backend_manifests/<backend>.json`。schema：`schema_version`、`backend`、`scope_mode`（PG `allowlist`，SQLite `all`）、`source_snapshot_date`、`ready_test_files`、`excluded_tests`、`excluded_scaffolds`、`excluded_patterns`、`compat_objects`、`dialect_diffs`、`ci_core_test_files`；每条含 reason/owner/removal_phase；旧字符串条目按类别默认元数据补齐，`DIALECT_DIFFS` 保留既有 `tests`/`removal_phase` 并补 owner/reason；确定性排序、无运行时时间戳；`--check` 比对磁盘；`--write` 生成；`--backend` 可单后端 | 生成器单测：`--check` 在无漂移时 0、手改 manifest 后 1；缺失 reason/owner/removal_phase 的条目使生成失败；同输入重复生成字节一致；PG manifest 覆盖 6 类计数与 2026-12-28 快照一致 |
| WP4.2 | `meta/core/backend_manifests.py`（新增，或契约模块内 reader） | 只读加载器：`load_manifest(backend)`、`ready_test_files(backend)`、`is_ready(backend, path)`、`excluded_*`、`compat_objects(backend)`、`dialect_diffs(backend)`、`ci_core_test_files(backend)`；manifest 缺失/损坏/schema_version 不匹配 fail-closed；不读 `meta.tests` | 单测：schema 校验失败抛错；未知 backend 抛错；缓存可清；与旧 `ready_test_files()` 返回集合一致（迁移期对比测试） |
| WP4.3 | `scripts/test_entry.py`、`meta/tests/conftest.py`、`scripts/lint_tests.py` | 消费方改只读 manifest：`test_entry.py:1781-1837` 用 `is_ready`/`ready_test_files(backend)`，`_ready_scope_error` 逻辑保持（非就绪套件显式 `[PG-UNSUPPORTED] pg_unsupported`，退出码 2，禁止静默 skip）；`conftest.py:2028-2047` 的 skip/scaffold/pattern 判定改读 manifest；`lint_tests.py:179/186/908/934/1492` 改读 manifest 并保留 `--changed`；`db_backends.py` 巨型元组删除或改为只读兼容视图（removal_phase Phase 4），禁止手改 | 单测：现有 test_entry 选择逻辑不变；新增未登记测试文件在 `--db=pg` 下被拒绝/`lint_tests --changed` 失败；`PG_TEST_COMPAT`/strict 相关行为不变；SQLite 全量选择不变；扫描 R4/R5 不新增 |
| WP4.4 | `meta/tests/service/sql/test_db_backends_contract.py` 等 | 更新契约测试指向 manifest：`test_pg_ready_test_files_registry_points_to_existing_files` 改验 manifest 条目文件存在；新增 manifest schema 契约测试；新增“清单只降不升”棘轮（excluded 计数/条目不得增加，除非基线评审）；`TEST_READY_FILES` 兼容视图与 manifest 一致性测试（过渡期） | 契约测试全绿；棘轮测试注入新增 excluded 必失败；生成器 `--check` 通过 |

DoD：`gen_backend_manifests.py --check` 通过；消费方不再从 1.5 万行手工元组读取；新增测试未登记即失败；manifest 条目元数据完整；手改生成物必被 `--check` 拦截。

**WP5 — SchemaDDLProvider、快照路径与 PG enum CHECK（P0，S2、S9）**

依赖：WP2.4、WP9.1（类型映射归 DDL provider，DialectStrategy 委托）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP5.1 | `meta/core/schema_ddl/__init__.py`、`sqlite.py`、`pg.py`（新增）；`meta/core/schema_generator.py` | 定义并实现 `SchemaDDLProvider`；迁出 `TYPE_MAPPING`/`PG_TYPE_MAPPING`（`:458-475`）、`_sql_type`（`:482`）、`_sql_check`（`:489`）、`_generate_column_definition`（`:784`）、`_generate_create_index`（`:867`）、`_generate_pg_full_schema`（`:1098`）及 `:540-1052` 的 16 处 `is_postgres` 分支；`SchemaGenerator` 接受 profile/provider（默认 SQLite 保持兼容），只做编排/校验；旧 `dialect="sqlite"/"postgresql"` 构造映射到 profile | 单测：SQLite 生成 DDL 与改造前逐字节一致（快照对比）；PG 生成 DDL 除 enum CHECK 决策外与改造前一致；provider 类型/列/索引/identity 单测；`schema_generator` 无 `is_postgres` 分支（扫描 R3 下降） |
| WP5.2 | `meta/core/schema_ddl/pg.py`、`DIALECT_DIFFS`/文档 | PG enum CHECK 决策落地（对应 Q14）：优先真实渲染 `CHECK (col IN (...))` 并与 PG 实际类型/约束兼容性验证；若不可行，则登记 `DIALECT_DIFFS` 条目（含 owner/reason/removal_phase/双后端测试 nodeid）且 `_sql_check` 返回显式 `None` 必须伴随登记，禁止静默省略；更新 `generated_schema_pg.sql` 生成物（脚本再生成，不手改） | 单测：PG enum 字段 DDL 含 CHECK 或差异登记存在且测试 nodeid 可收集；`sync_schema --check --against snapshot` PG 通过；SQLite 不受影响；决策记录在 spec/research 引用 |
| WP5.3 | `meta/core/schema_generator.py`、`meta/core/schema_ddl/*.py` | `SchemaMigrator` 内省分支迁入 provider：`sqlite_master`/trigger 分支（`:1385/:1450/:1575`）归 SQLite provider，`pg_indexes` 分支（`:1834`）归 PG provider；`SchemaComparator` 只消费 provider 返回的中性结构；`rebuild_table_with_checks` 等 SQLite 专有重建逻辑归 SQLite provider | 单测：SQLite 迁移比较/重建行为不变；PG 索引/表内省测试通过；`schema_generator` 不再直接拼后端系统表 SQL；现有 schema/migration 测试全绿 |
| WP5.4 | `meta/tools/sync_schema.py`、消费方 | `sync_schema.py:35-36` 两份路径常量改由 `schema_snapshot_path(backend)` 解析；`:491` 分支改循环 `list_profiles()`（active 快照）；`--source sqlite/mysql/postgresql` 兼容但内部映射 profile；消费方 `identity_contract.py:733`、`unique_constraint_plan.py:325/334`、`tm_masterdata_lint.py:150`、`wms_masterdata_lint.py:20`、`rebuild_tenant_views.py:24`、`test_entry.py:1750` 改用快照路径解析器；扫描 R4 硬编码清零 | 单测：`sync_schema --check --against snapshot` 循环 SQLite+PG 通过；硬编码扫描 R4 白名单外为 0；消费方单测通过；`generated_schema*.sql` 未手改 |

DoD：每个 active/retired profile 快照可生成并 `--check`；PG enum CHECK 不再静默丢弃；硬编码快照路径清零；provider 单测覆盖类型/CHECK/索引/identity/内省。

**WP6 — 迁移策略 Provider 与方言禁用规则单一来源（P0，S3、S5）**

依赖：WP2.4、WP9.1（禁用规则归 DialectStrategy）、WP5.1（基线快照路径）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP6.1 | `meta/core/migration_providers/__init__.py`、`sqlite.py`、`pg.py`（新增）；`meta/core/migration_runner.py` | 定义/实现 `MigrationProvider`；迁出 `PG_BASELINE_MIGRATION_NAME`/`PG_BASELINE_SCHEMA_PATH`/`PG_BASELINE_RLS_PATH`/`PG_MIGRATIONS_TABLE`/`PG_MIGRATION_*` env 与默认超时/锁键（`migration_runner.py:124-138/152`）、PG `is_postgres` 分支（`:324` 等）；`migration_runner` 只做通用编排；`:1475` `set_config('app.tenant_id','1',true)` 改用 PG provider 从 `pg_rls.GUC_TENANT_ID` 派生；CLI `--db-backend` choices/帮助由 `list_profiles()` 派生（不再固定 `sqlite/pg`）；`migration_policy.py:22/24` 的 `PG_LEGACY_MAX_VERSION`/`PG_NEW_MIGRATION_MIN_VERSION` 归 PG provider（兼容别名至 Phase 4） | 单测：CLI choices == 注册 profile 集合；PG dry-run 空库/现有迁移行为不变；GUC 名唯一来自 `pg_rls`（扫描禁止其他字面量）；迁移表/基线路径由 provider 返回；SQLite 迁移路径全绿 |
| WP6.2 | `meta/core/backend_contracts.py`、`meta/core/dialect_strategies/pg.py`、`meta/core/sql_adapters.py`、`meta/core/migration_runner.py` | 定义 `ForbiddenSqlPattern`（`id`/`regex`/`reason`/`scope`/`backend`/`removal_phase`）；合并 `PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（`sql_adapters.py:53-59`）与 `PG_INCOMPATIBLE_SQL_PATTERNS`（`db_backends.py:498-510`）为单一规则源，补齐 `RESET`/`DISCARD`；运行时 `PostgreSQLAdapter.execute()` 与迁移 `pg_compat` 同源调用 `forbidden_patterns(scope)`；旧常量变为派生视图（`PGBOUNCER_*`/`PG_INCOMPATIBLE_*` 兼容至 Phase 4/5，登记到期） | 单测：运行时与迁移对 `RESET`/`DISCARD`/会话级 `SET`/会话级 advisory lock 全部拦截；规则源只有一份（扫描 R6 零未登记项）；旧常量视图与策略返回一致；现有 pgbouncer/pg_compat 测试全绿 |
| WP6.3 | `meta/core/migration_runner.py`、`meta/core/migration_policy.py` | 兼容别名与调用方清理：旧 `PG_*` 常量从 `migration_runner` 移除或转发 provider；`migration_policy` 消费 provider 的版本边界；错误消息/帮助文本不含硬编码后端枚举；基线装载流程按 provider 执行（SQLite 基线、PG 基线+RLS 产物顺序） | 单测：旧导入兼容测试；`migration_runner --help` 展示注册表派生后端；迁移 dry-run 对 `RESET`/`DISCARD` 报错；迁移全量 dry-run 冒烟无新增违规 |

DoD：迁移策略由 provider 提供；CLI 选项由注册表派生；运行时/迁移禁用规则同源且漂移修复；迁移测试与 dry-run 全绿；扫描 R5/R6 对应条目下降。

**WP7 — 启动/健康/运维中性化与 `db_ops` 门面（P0，S4、S8、S9）**

依赖：WP2.4、WP3.1（工厂/override）、WP6.1（迁移 provider 边界）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP7.1 | `meta/core/backend_contracts.py`、`meta/core/backend_profiles/*.py`、`meta/core/runtime_providers`（或 profiles 内 provider） | 定义 `RuntimeProvider` 协议；SQLite provider 承载 WAL/`-wal`/`-shm`/文件锁/`sqlite3.connect` 细节（`app_builder.py:795/1023`、`server.py:283/306/340/400/522` 迁入）；PG provider 承载连接池/RLS 产物校验/迁移后检查；`app_builder.py:7/49/182/335/757/832/852` 与 `server.py:507` `_is_pg` 及 10 处分支（`:509/:516/:531/:571/:576/:584/:590/:596/:732`）改为 `resolve_provider(backend, 'runtime')` 钩子/能力位分派；`db_health_monitor.py:388-390/398/420` 改为 provider 选择 monitor | 单测：SQLite/PG 启动冒烟行为不变；`app_builder`/`server`/`db_health_monitor` 无 `_is_pg`/`backend == 'pg'` 分支（扫描 R3 下降）；SQLite 专有文件/WAL 逻辑只在 SQLite provider；健康监控两后端单测通过 |
| WP7.2 | `meta/core/db_ops.py`（新增）、`meta/core/ops_providers/__init__.py`、`pg_ops.py`、`sqlite_ops.py`（新增） | 新增中性门面：`resolve_backend(env=None)`、`resolve_dsn(backend, env=None)`、`mask_dsn(backend, dsn)`、`health_checks(backend, env=None)`、`backup(...)`、`verify_backup(...)`、`restore_drill(...)`、`dispatch_backend(env=None)`；`ops_providers/pg_ops.py` 承载/委托现有 `pg_ops.py` 逻辑；`ops_providers/sqlite_ops.py` 承载 `backup_db.py`/`recover_db.py` 的 SQLite 逻辑；`meta/core/pg_ops.py` 保留兼容别名（函数转发至 `db_ops`/PG provider）至 Phase 5 | 单测：`db_ops` 两后端分派；`pg_ops` 旧函数名/CLI 子命令兼容；fake backend ops smoke（WP10）；未知 backend fail-fast；扫描禁止 provider 外 import `pg_ops`（兼容模块/测试除外） |
| WP7.3 | `scripts/backup_db.py`、`scripts/recover_db.py`、`scripts/health-check.sh`、`scripts/service_manager.py`、`scripts/lib/db_ops_common.sh`（新增）、`scripts/lib/pg_ops_common.sh` | 业务脚本只调 `db_ops` 门面/中性 shell helper；`scripts/lib/pg_ops_common.sh:49-64` 的 `pg`/`sqlite`/`PG_DSN`/`mask_pg_dsn` 迁入 `db_ops_common.sh`（`resolve_db_backend`/`is_backend`/`mask_dsn`/`db_ops_python`/`db_ops_cli`/`db_ops_repo_root`）；`pg_ops_common.sh` 保留 source 兼容（旧函数名转发，Phase 5 到期）；`service_manager.py:1918-1931` PG 分支改门面 | 单测/shell smoke：旧 `source pg_ops_common.sh` 调用旧函数仍可用；新 helper 函数测试；`backup_db.py`/`recover_db.py`/`health-check.sh` SQLite/PG 回归；扫描 R5 硬编码下降；`pg_ops.py` 兼容别名测试通过 |

DoD：启动/健康/运维经 provider/门面分派；`db_ops` 在 SQLite/PG 回归全绿；`pg_ops` 兼容别名可用；白名单外后端字面量分支扫描只降不升；SQLite 专有细节集中在 SQLite provider。

**WP8 — env/路径/租户键单一事实（P1，S6）**

依赖：WP2.2/WP2.3（env 常量定义处）、WP6.1（迁移 env 归 provider）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP8.1 | `meta/core/db_path.py` | 作为 SQLite 路径唯一解析器：从 SQLite profile 读取 `SQLITE_DB_PATH`/别名 `ARCH_DB_PATH`/`SQLITE_DB_DIR` 常量；解析优先级 `SQLITE_DB_PATH` > `ARCH_DB_PATH` > 默认仓库 `meta/architecture.db`；`get_meta_db_path`/`get_app_data_dir`/`get_app_db_path`/`get_db_lock_path` 复用统一 helper；不再复制 env 字面量 | 单测：优先级/空值/别名/目录模式；扫描 R5 定义处白名单外无 `SQLITE_DB_PATH`/`ARCH_DB_PATH`/`SQLITE_DB_DIR` 字面量 |
| WP8.2 | `meta/core/backend_contracts.py`、`backend_profiles/*.py`、`tenant_context.py`、`sql_adapters.py`、`tenant_sql_rewriter.py`、`tenant_sql_guard.py` | 租户 env 键集中到契约常量（或 profile `env_defaults` 派生常量）：`TENANT_REQUIRE_CONTEXT`/`TENANT_SQL_REWRITE`/`TENANT_GUARD_STRICT` 定义唯一；`tenant_context.py:102/179`、`sql_adapters.py:726`、`tenant_sql_rewriter.py:42`、`tenant_sql_guard.py:74` 消费常量/默认值派生；不再手写字面量 | 单测：profile `env_defaults` 与消费方读取一致；租户 env 开关行为不变；扫描 R5 对应条目清零 |
| WP8.3 | 硬编码字面量替换清单 | 按 §3.11.4 S6 清单逐项替换为解析器/常量/注册表读取：`bo_framework.py:112-116`、`item_location_contract.py:744`、`org_relation_contract.py:815-816`、`sql_config.py:100`、`services/bo_pick_service.py:40-41`、`services/hu_consistency_service.py:445`、`services/user_authenticate.py:43`、`api/auth_api.py:51`、`api/intent_api.py:44`、`api/permission_set_dimension_scope_api.py:418-419`、`scripts/service_manager.py:464/1687/1757/1806/1849/1951`、`scripts/test_entry.py:907/1467/1515-1516`；不改变业务默认值 | 单测：受影响模块配置读取测试；扫描 R5 白名单外清零；SQLite/PG 测试入口回归；无行为漂移 |
| WP8.4 | 守卫/文档 | 将 env 字面量扫描纳入 `test_db_ssot_guard.py` 白名单（仅定义处/profile）；更新 §3.11.5.1 与基线；`docs/agent/ENV_AND_PORTS.md` 引用真源（若涉及） | 扫描通过；基线只降不升；文档无重复真值 |

DoD：硬编码 env/路径/租户键字面量清零（仅定义处/profile 白名单）；契约测试断言 profile `env_defaults` 与消费方一致；SQLite/PG 路径解析行为不变。

**WP9 — DialectStrategy 协议、差异测试绑定与 MySQLAdapter 决策（P0，S3）**

依赖：WP2.4（provider 注册）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP9.1 | `meta/core/dialect_strategies/__init__.py`、`sqlite.py`、`pg.py`（新增）；`meta/core/sql_adapters.py` | 定义 `DialectStrategy` 协议并实现 SQLite/PG；`SQLiteAdapter`/`PostgreSQLAdapter` 保留类与旧入口（`translate_sql_to_postgres` 等）作为兼容包装，内部委托 strategy；类型映射委托 `SchemaDDLProvider`（唯一类型表）；introspection 方法迁入或委托 provider；禁用规则从 WP6.2 单一来源读取；`sql_adapters.py` 不再新增翻译/正则分支 | 单测：策略与旧 adapter 输出一致（对既有测试矩阵）；`translate_sql_to_postgres` 兼容；扫描 R6 零未登记项；SQLite/PG 适配器测试全绿 |
| WP9.2 | `meta/core/backend_contracts.py`、`DIALECT_DIFFS` 消费方 | `DIALECT_DIFFS` 18 条：每条 `impl` 指向 strategy/registry 的稳定 key（不再是自由文本）；`tests` 绑定真实测试 nodeid；契约测试动态收集/解析 nodeid（文件存在 + 测试名存在，必要时用 AST/collect 校验）；每条保留 `removal_phase` 与 owner/reason（WP4 manifest 同步） | 契约测试：18 条均有有效 nodeid；删除/重命名测试立即失败；`impl` key 可解析到 strategy；`test_dialect_diffs_bounded_and_each_has_real_dual_backend_test` 保持通过 |
| WP9.3 | `meta/core/sql_adapters.py`、`meta/core/dialect_strategies/`、决策记录 | `MySQLAdapter`（`:1911` 半成品）决策落地：默认**删除预留实现**（无生产调用/无真实集成测试，避免“看似支持”）；若保留为下一候选后端校准，则移入 `meta/core/dialect_strategies/mysql_experimental.py` 或 experimental 插件目录，标注 `status=experimental`、不得注册到生产 profile/工厂，补齐 capabilities 缺项说明与最小契约测试；无论哪种都不得留在主 adapter 注册表造成 supported 假象 | 单测/扫描：主 adapter 无未登记 MySQL 支持路径；决策记录登记 owner/到期；若保留则 experimental 校验通过且生产选择被拒绝 |

DoD：`DialectStrategy` 协议与实现落地；`DIALECT_DIFFS` 每条绑定真实测试；禁用规则与 WP6 同源；MySQL 决策明确无僵尸代码；扫描无未登记翻译项。

**WP10 — Fake `experimental` 后端插件契约测试（P0，S1–S9）**

依赖：WP2.4、WP3.1–WP3.3、WP5.1、WP6.1、WP7.1–WP7.2、WP9.1（全部 Provider 协议）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP10.1 | `meta/tests/service/sql/fake_backend/`（或 `meta/tests/fake_backend_plugin.py`，新增，仅测试） | 提供仅测试用 `fake` 后端插件：profile（`status=experimental`、`isolation_mechanism='none'` 或测试隔离机制、`capabilities` 显式缺项/满足项、`providers` 指向 fake 实现）、`FakeDialectStrategy`、`FakeSchemaDDLProvider`、`FakeMigrationProvider`、`FakeIsolationProvider`、`FakeRuntimeProvider`、`FakeOpsProvider`、`FakeTestProvider`；不注册生产 profile（仅测试 fixture 注册，`allow_override=True`）；不得修改 `meta/core` 生产模块 | 测试 fixture 可注册/清理 fake profile；未注册时 `get_profile('fake')` 失败；生产 import 不加载 fake；fake provider 全部实现最小 Protocol 方法 |
| WP10.2 | `meta/tests/service/sql/test_backend_plugin_contract.py`（新增） | 契约用例：只通过 profile + provider 插件注册，经 `create_runtime_data_source`/适配器工厂装配成功；`SchemaDDLProvider` 生成最小 DDL；`MigrationProvider` 返回基线/锁配置/兼容规则且 dry-run 计划可生成；`RuntimeProvider` 启动/健康钩子可调用；`OpsProvider` health/backup/verify/restore smoke；`BackendTestProvider` 可 preflight/make_ds/cleanup；`test_entry --db=fake` 仅跑 manifest 中 fake smoke 文件；负例：`supported` 缺 `isolation_provider`/能力位被 `validate_profile` 拒绝；缺 provider 抛 `BackendProviderMissingError`；未知 backend fail-fast；重复注册失败 | `python scripts/test_entry.py --db=sqlite --file meta/tests/service/sql/test_backend_plugin_contract.py` 通过；fake smoke 通过；负例全部按预期失败；无需修改 `app_builder.py`/`server.py`/`schema_generator.py`/`migration_runner.py`/`datasource.py` 的核心分支即可跑通（代码审查 + 扫描 R3 不新增） |
| WP10.3 | `docs/specs/spec-tenant-pg-rls-2026-12-16/`（插件清单，如 `backend-plugin-checklist.md` 或 spec 附录） | 记录新增后端插件清单：profile 字段、6 类 Provider 最小方法、manifest 登记、测试/CI 接入、能力位与两级准入映射（对齐 §3.11.3 成本模型）；作为 Q14 下一候选后端评估输入；明确 `experimental` 不得生产选中、无隔离能力不得 `supported` | 文档无新 emoji；清单与 Protocol 一致；契约测试引用清单项无遗漏 |

DoD：fake experimental 后端只改插件即可通过契约测试与 `--db=fake` smoke；`supported` 缺能力/缺隔离 provider 必被拒绝；证明扩展缝真实可用。

**WP11 — CI/生成物派生、Strict 转正计划与文档收口（P1，S7、S9、S10）**

依赖：WP4（manifest）、WP5（快照循环）、WP6（迁移规则）、WP9（dialect 测试绑定）。

| 子任务 | 目标文件 | 具体改动 | 验收/测试 |
|---|---|---|---|
| WP11.1 | `scripts/ci_backend_matrix.py`（新增或并入 manifest 工具）、`.github/workflows/tests.yml` | PG core job 手写 5 文件清单（`tests.yml:168-172`：`test_db_backends_contract.py`/`test_dialect_compat_matrix.py`/`test_tenant_core_all.py`/`test_tenant_isolation.py`/`test_tenant_cross_tenant_boundary.py`）改为从 manifest `ci_core_test_files` 派生；workflow 用 prepare job 输出 matrix + `strategy.matrix` 或等价脚本生成步骤，禁止手写文件列表；SQLite 回归 job 保留；job 名称/backend 标注从 profile 派生 | YAML 契约测试：tests.yml 不再含 5 文件硬编码清单；matrix 脚本输出与 manifest 一致；`--db=pg` core job 选择集合与改造前一致；CI 语法校验通过 |
| WP11.2 | `.github/workflows/tests.yml`、spec/runbook（strict 转正计划） | `backend-pg-strict`（`:178-234`，当前 `continue-on-error: true`）登记转阻塞时间表与依赖清单：兼容对象清零、SQLite-only 跳过核心清零、PG 核心/扩展套件连续稳定 N 次、运行时 import tests = 0、DDL/迁移/ops/provider 门禁全绿；在 workflow 注释/元数据中标注 observer 状态与目标里程碑（Phase 4/G4）；到期未转正由守卫/评审阻断（不在 Phase 1.6 直接移除 `continue-on-error`，避免假绿被误读为已阻塞） | YAML 契约测试：strict job 存在且 `TEST_DB_BACKEND=pg`/`PG_TEST_COMPAT=0` 配置完整；转正计划登记 owner/日期/依赖；strict job 运行结果可见（非静默） |
| WP11.3 | `.github/workflows/schema-check.yml`、`scripts/check_db_ssot.py`、manifest 生成器 | `schema-check.yml`：SQLite/PG 快照 `--check` 循环 profile；新增 `gen_backend_manifests.py --check`、`check_db_ssot.py --check`、`pg_readiness_report.py --check`；Phase 3 后追加 `generated_rls.sql --check`；paths 触发包含 `meta/core/backend_contracts.py`、`backend_profiles/**`、`backend_manifests/**`、`schema_ddl/**`、`migration_providers/**`、`dialect_strategies/**`、`ops_providers/**`、生成器与基线；CI 中生成器只读不写 | workflow 契约测试/本地 dry-run：各 `--check` 通过；改动生成物/基线可触发 job；路径列表覆盖新增模块；无手写快照路径 |
| WP11.4 | `docs/specs/INDEX.md`、本 spec/research、`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 扫描 | `gen_specs_index.py --check` 通过；本 spec/research 快照引用标注日期与真源；`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 生效扫描：白名单外不得新增后端专有模块/分支；文档不复制注册表真值（只引用路径/生成命令）；生成物清单（快照/RLS/manifest/spec 索引）统一 `--check` 闭环 | `python3 scripts/gen_specs_index.py --check` 通过；扫描通过；文档链接/快照日期检查；无新增 emoji；生成物全部可再生成且无 diff |

DoD：CI 矩阵与 schema-check 由 manifest/profile 派生；strict job 可见性与转正计划登记；所有生成物 `--check` 通过；文档/基线/白名单闭环。

##### 3.11.5.4 依赖顺序与并行建议

| 阶段 | 任务 | 说明 |
|---|---|---|
| S0 冻结 | WP1.1 → WP1.2 → WP1.3/WP1.4 | 先有度量与红灯守卫；后续每个 WP 合并时基线只降不升 |
| S1 契约底座 | WP2.1 → WP2.2/WP2.3 → WP2.4/WP2.5/WP2.6 | 先拆中性契约与 profile；WP2 是 WP3/WP5/WP6/WP7/WP9 的共同前置 |
| S1 并行 | WP3（依赖 WP2.1–WP2.4）、WP4（依赖 WP2.4，可与 WP2.2/WP2.3 并行）、WP9（依赖 WP2.4） | WP3/WP4/WP9 文件边界相对独立；`db_backends.py`/`sql_adapters.py` 改动需串行合并避免冲突 |
| S2 核心接缝 | WP5（依赖 WP2.4+WP9.1）→ WP6（依赖 WP2.4+WP9.1+WP5.1）→ WP7（依赖 WP2.4+WP3.1+WP6.1） | DDL 快照先于迁移基线；迁移 provider 先于启动/运维中的迁移调用；WP7 的 `db_ops` 可在 WP6 期间并行开发 SQLite/PG provider |
| S3 扩展验证 | WP10（依赖 WP2.4+WP3+WP5+WP6+WP7+WP9） | 用 fake experimental 后端证明插件缝完整；先有各 Provider 再验插件 |
| P1 收口 | WP8（依赖 WP2.2/WP2.3+WP6.1）、WP11（依赖 WP4+WP5+WP6+WP9） | 不阻塞 PG 主线；Phase 4 前完成；WP11.3 的 CI 检查可在 WP1/WP4/WP5 完成后先接入，再随 WP11 补全 |

**合并顺序约束**：每个 WP 的合并必须同时提交“代码 + 单测/守卫 + 基线下降（如适用）+ 兼容别名到期登记”；禁止先合并生成物再补生成器；禁止先删旧常量再补消费方；跨 WP 改动同一文件时由后合并方 rebase 并重跑 `check_db_ssot.py --check` 与 `gen_backend_manifests.py --check`。

##### 3.11.5.5 全局完成定义（DoD）与验收命令

**通用 DoD（每个 WP 必须满足）**

1. 新增/修改模块遵守 §3.11.5.1 边界：通用核心不 import PG 专有模块/`meta.tests.*`；后端差异经 Provider/能力位/注册表。
2. 所有新增/修改行为有单测或契约测试；测试入口遵循项目规则（禁止裸 `pytest`/`python -m pytest`；使用 `scripts/test_entry.py` 或项目既有入口）。
3. 守卫与基线：`scripts/check_db_ssot.py --check` 通过；WP 修复的条目必须从基线移除/降低；不得抬高基线、放宽白名单或删除守卫。
4. 生成物：`scripts/gen_backend_manifests.py --check`、`python -m meta.tools.sync_schema --check --against snapshot`（SQLite+PG）、`python3 scripts/gen_specs_index.py --check` 通过；禁止手改生成物。
5. 兼容别名：每个旧名/旧路径/旧模块有 `removal_phase` 与 owner；无永久双写；旧入口有兼容测试。
6. 文档：更新本 spec 相关条目/快照日期与 §3.11.5.1 表；不新增 emoji；research 仅证据不改决策。
7. 不回归：SQLite 回归 + PG 核心套件（`--db=pg`）通过；PG 主线 Phase 2 不被阻塞；PG RLS/角色/事务红线不放宽。

**验收命令（示例，按环境选用 `python`/`python3`/项目入口）**

- SSOT 守卫：`python scripts/check_db_ssot.py --check`
- manifest 漂移：`python scripts/gen_backend_manifests.py --check`
- 快照漂移：`python -m meta.tools.sync_schema --check --against snapshot`
- spec 索引：`python3 scripts/gen_specs_index.py --check`
- 契约/守卫单测：`python scripts/test_entry.py --db=sqlite --file meta/tests/service/sql/test_db_ssot_guard.py`、`python scripts/test_entry.py --db=pg --file meta/tests/service/sql/test_db_ssot_guard.py`、`python scripts/test_entry.py --db=sqlite --file meta/tests/service/sql/test_backend_plugin_contract.py`
- PG 核心回归：`python scripts/test_entry.py --db=pg --file meta/tests/service/sql/test_db_backends_contract.py`（以及 manifest 的 `ci_core_test_files` 对应文件）

**风险与回滚**

- WP6.2 收紧迁移 `pg_compat`（补 `RESET`/`DISCARD`）可能暴露存量迁移违规：合并前对全部迁移执行 `migration_runner --dry-run` 扫描并修复违规迁移，不得通过放宽规则或加豁免掩盖；确需例外按 §3.11.4 基线/评审流程登记 owner/removal_phase。
- WP5.2 若 PG enum CHECK 真实渲染导致现有 PG 快照/约束命名变化：先跑双后端 schema 测试与 `sync_schema --check`，以生成物再生成 + 迁移评估为准；若风险超预期，退回“登记 `DIALECT_DIFFS` + 双后端测试”路径并记录决策，不得静默丢弃。
- 每个 WP 独立可回滚：兼容别名保证旧入口可用；回滚时同步回滚生成物与基线条目（由脚本再生成，不手改）。

#### 3.11.2 DB 中性化实施契约（接入新后端效率，2026-12-28 补充）

> 目标：把「接入新 DB」的成本从「复刻 PG 经验 + 改散落核心代码」收敛为「按注册表补齐组件 + 通过准入套件」。事实真源见 §3.10 #17–#23；本节条款为强制要求，由守卫/契约测试拦截；字段/路径/枚举以矩阵对应真源为准，本节不另存清单；盘点证据见 [retro §8](./retro-test-suite-pg-adaptation-2026-12-28.md)。

| 编号 | 要求 | 验收 / 守卫 |
|---|---|---|
| N-1 | **后端组件单点绑定**：每个后端在 `meta/core/db_backends.py::BackendSpec` 唯一声明 adapter、test_provider、schema_type_map、migration_hook、seed_adapter、readiness、ci_image；所有分派消费注册表，禁止 `else→sqlite` 或按模块名约定隐式发现 | 契约测试遍历注册表：未知/未注册后端 fail-fast；缺任一必填组件即失败；新后端不注册无法启动/测试 |
| N-2 | **方言兼容单点**：生产适配器与测试兼容层共享同一方言兼容实现（布尔/日期归一、元数据探测、DDL/冲突/函数翻译）；禁止维护第二套 `_pg_*` 规则；方言名统一经 `normalize_dialect()`/能力对象判断 | 新增 `dialect ==/in '...'` 字面量分支仅允许出现在 `BACKEND_SPECIFIC_MODULE_ALLOWLIST`；两处行为由同一组单测覆盖；架构守卫拦截新增字面量分支 |
| N-3 | **测试 provider 契约**：`TestProvider` Protocol/ABC 明确隔离/种子克隆/清理/结果元数据/禁直连驱动/失败路径钩子；provider 经注册表获取，不按模块名直接 import | provider 一致性套件对每个已注册测试后端全绿；接口缺方法在契约测试阶段失败；`prepare_test_backend` 失败路径有测试 |
| N-4 | **迁移/结构/种子通用契约**：迁移必需钩子集由注册表派生（`migrate_<backend>` 或可移植 `migrate(ds)`）；schema 类型映射数据化，生成器不写 `is_postgres` 分支；种子 = 逻辑源 + 每后端 loader，带跨后端一致性校验；readiness 报告支持 `--backend X` | 新迁移缺当前后端所需钩子即失败；每后端生成物 `--check` 入 CI；全新实例从 YAML + 基线 + 迁移 + 种子可重建；种子一致性校验（表集合/行数/关键列 checksum）失败即阻断 |
| N-5 | **能力矩阵驱动跳过与差异**：用例级后端限制用能力位/`@pytest.mark.backend_only(backend, reason, removal_phase)` 声明（`--strict-markers`），中心化清单仅作生成物/过渡；`DIALECT_DIFFS` 每条必须给出每个 active 后端的处置（翻译规则/不支持）并映射测试 | `DIALECT_DIFFS` 覆盖契约：缺后端处置或测试映射即失败；新增 marker 缺 reason/removal_phase 即失败；中心化跳过/豁免清单数量只降不升（`TEST_READY_FILES` 准入白名单除外） |
| N-6 | **CI/本地供给通用化**：CI job 矩阵从注册表生成（镜像锁定生产同大版本）；本地支持容器化/Testcontainers 类供给与便携实例并存，统一 `test_entry.py --db X` 入口；新后端接入不改业务脚本 | workflow 与注册表一致性检查；新后端准入 PR 只需补注册表组件 + provider 实现 + 迁移/结构/种子产物；CI 矩阵自动出现该后端 |
| N-7 | **新后端准入套件**（`experimental → supported` 门禁）：provider 一致性 + 租户隔离越权矩阵 + schema 生成/迁移/种子重建 + 适配器方言契约 + readiness/备份恢复/健康检查 + strict 模式全绿 | 套件未全绿只能保持 `experimental`（禁止生产 `DB_BACKEND` 选中）；`supported` 必须在 §3.10 #16 能力矩阵声明并满足必备能力 |
| N-8 | **明确不做**：不因兼容性放宽 PG RLS/角色红线；不新增第三套兼容层；不把后端名分支写进业务层（仅白名单模块）；不维护与注册表并行的第二份后端清单（文档/脚本/CI 均消费注册表或生成物） | 评审红线 + 架构守卫 |

### 3.12 测试基础设施适配（双后端）

> 执行落点：Phase 1.5（P0/P1，门禁 G1.5）与 Phase 4 门禁；事实真源见 §3.10 #15/#16。

| # | 项目 | 现状 | 目标要求 |
|---|---|---|---|
| 1 | 后端护栏 | `test.py --db=pg` 缺 `PG_TEST_DSN` 已返回码 2、不回落 SQLite；测试用 `TEST_DB_BACKEND`/`TEST_PG_DSN`，运行时用 `DB_BACKEND`/`PG_DSN`，命名未收口到契约模块 | 后端名称/环境变量/别名唯一来自 `db_backends.py`（#13/#15/#16），`test_entry.py` 只做 `--db` 解析；测试命名空间（`TEST_DB_BACKEND`/`PG_TEST_DSN`）与运行时隔离，不隐式继承运行时 `DB_BACKEND`；增加「PG profile 下 adapter 工厂拒绝 SQLiteAdapter / 运行时统计 `sqlite3.connect` 调用应为 0」断言；结果 JSON/摘要标注 `backend` |
| 2 | profile 默认值 | `PG_PROFILE_DEFAULTS` 用 `setdefault` 注入，已有环境变量可悄改 | 测试入口改为**强制写入**（值取自注册表 `BACKEND_PROFILES['pg'].env_defaults`，`pg_rls.PG_PROFILE_DEFAULTS` 仅别名）；用例内显式覆盖须写原因并限迁移/边界类用例（如 `receipt_cancel_reverse`） |
| 3 | DSN 守卫 | 仅检查非空与可解析/psycopg2 可用 | `PG_TEST_DSN` 数据库名必须 `_test` 后缀（逃生口 `PG_TEST_DSN_ALLOW_NON_TEST=1` 且在结果中显著标记）；校验 PG 版本 ≥ `MIN_PG_VERSION`；DSN 不入仓 |
| 4 | `--failed` 状态机 | `FAILED_TESTS_FILE = _failed_path(trace_id)` 无 backend 维度 | 失败清单/结果摘要按 backend 分文件（如 `test_failed_last_run_pg.json`）；`--failed --db=pg` 只消费 PG 清单，避免跨后端误跑；状态机记录 backend |
| 5 | PG 隔离与回收 | 每用例 schema `t_<uuid12>` + `cleanup_all()` 断连/清缓存/`DROP SCHEMA CASCADE` | 补孤儿 schema 清扫（会话起止按前缀+TTL，防中断残留）、`statement_timeout`（防挂死）、连接池残留与 `pg_stat_activity` 断言、`application_name` 带 worker/槽位标识 |
| 6 | 多 Agent/槽位 | 共享 `meta_test`，多 Agent 可能同时建/删 schema 或占满连接 | per-slot database 或 schema 前缀（`slot<N>`）+ `application_name`；槽位登记含 PG 测试库；`DROP SCHEMA` 仅限自身前缀；连接上限低于实例 `max_connections` |
| 7 | 兼容对象 strict | `_install_pg_compat` 无条件安装 | 由 `PG_TEST_COMPAT` 控制（过渡期默认开）；兼容对象清单化（名称/依赖测试/移除计划）；`PG_TEST_COMPAT=0` 作为观察 job，Phase 4 转门禁 |
| 8 | 跳过与兼容白名单 | `--db=pg` 跳过 `_prepare_shared_db`，仅白名单套件可跑；11 项 SQLite-only skip | 非 PG 就绪套件在 `--db=pg` 下显式报错/标注 `pg_unsupported`（禁止静默跳过造成假绿）；SQLite-only skip 逐项登记原因与移除阶段；就绪/跳过清单由 §3.10 #25 per-backend manifest 生成并 `--check`，`--db=<backend>` 按 manifest 判定 |
| 9 | CI | `tests.yml` 仅 SQLite；`schema-check.yml` 仅校验 `generated_schema.sql`；`psycopg2-binary` 在 `requirements.txt` 被注释 | `tests.yml` 增加 `postgres:17` service job 跑核心租户套件（并保留 SQLite 回归）；`schema-check.yml` 增加 `generated_schema_pg.sql` 漂移检查、`pg_readiness_report.py --check`（Phase 3 起再加 `generated_rls.sql`）；依赖启用 `psycopg2-binary`（test/prod 分列）；CI job 矩阵与测试文件列表由 profile/manifest 派生，避免手工硬编码 |
| 10 | 成本与形态 | 每用例建/删 schema，G1 实测可接受 | 套件扩大后评估每 worker 模板库（克隆 database）或事务回滚复用；Phase 4 默认 PG 时记录全量套件时长基线并设回归阈值 |

#### 3.12.1 新增测试自然合规门禁（2026-12-28 补充）

> 目标：新写的测试默认在全部 supported 测试后端通过，不依赖作者记忆与 pre-commit 自觉。事实真源见 §3.10 #22；与 §3.12 表格同等强制；模式清单/豁免/登记取值以真源为准，本节不另存清单；盘点证据见 [retro §8](./retro-test-suite-pg-adaptation-2026-12-28.md)。
> 细化实施设计（规则语法 / CLI 契约 / CI job / 里程碑 / 验收）：[spec-test-db-neutrality-and-agent-guardrails-2027-01-02.md](./spec-test-db-neutrality-and-agent-guardrails-2027-01-02.md)（状态：草案 · 规划完成未实施）。

| 编号 | 要求 | 验收 / 守卫 |
|---|---|---|
| T-1 | **CI 强制 lint**：changed 与 full lint 均启用 `--sqlite-patterns`；pre-commit 仅作本地加速，不得作为唯一门禁；测试模板 DoD 命令与 CI 一致 | `lint.yml` 两个 job 均带 `--sqlite-patterns`；缺失即门禁回归 |
| T-2 | **豁免与登记卫生**：`ALLOW_SQLITE_SYNTAX` 必须带原因/owner/移除阶段并与 `SQLITE_ONLY_TESTS`/`SQLITE_ONLY_SCAFFOLDS` 登记一致；`SQLITE_ONLY_*`、豁免文件数、`TEST_COMPAT_OBJECTS` 只降不升；模式清单补齐 `IFNULL`/`strftime`/`INSERT OR REPLACE`/`GROUP_CONCAT` 等并禁 `sqlite3` import | lint 规则 + 棘轮基线；缺元数据/不一致即失败；基线抬高需评审并写 reason |
| T-3 | **登记必须被执行验证**：CI changed-test job 对新增/修改的测试文件在全部 supported 测试后端（至少 sqlite + pg）实际运行 `test_entry.py --file`；已登记文件内新增用例同样覆盖；全量后端回归放夜间/分片 | PR 双后端 changed 测试全绿才可合并；`TEST_READY_FILES` 仅作元数据/调度，不得替代执行；结果 JSON/摘要含 backend |
| T-4 | **模板与写法规约**：模板展示 `db`/`make_ds`/`new_compat_conn` 等中性夹具，注明禁 `sqlite3`/`PRAGMA`/`sqlite_master`/后端名分支、种子使用与 PG 登记步骤；lint 以 banned-api 风格拦截驱动直连 | 新模板文件自身通过 lint；抽查新测试文件无直连驱动/后端名分支 |
| T-5 | **strict 与差异声明**：新增/修改测试在 `PG_TEST_COMPAT=0` 下运行（不得依赖 compat 对象）；`DIALECT_DIFFS` 覆盖契约要求每条差异对每个 active 后端有处置与测试；用例级限制迁 `backend_only` marker 并强制 reason/removal_phase | strict changed job 绿；新增依赖 `TEST_COMPAT_OBJECTS` 即失败；marker 元数据校验 |
| T-6 | **种子一致性与反馈成本**：参考种子跨后端一致性校验入 CI；session seed/隔离策略按 `BackendProfile` 能力分派（不再按 `!= BACKEND_PG` 判断）；长套件有统一超时指引与分片/模板库克隆路径 | 种子一致性校验失败阻断；新后端无需改 `conftest` 即获得会话优化；`test_entry` 超时默认值 ≥ 卡死守卫阈值并有文档说明 |
| T-7 | **SQL 可移植性检查（过渡→目标）**：对新增/修改测试与服务层 SQL 字符串做方言感知解析/lint（sqlglot/sqlfluff），先告警后阻塞；翻译层改写优先迁 AST 规则，减少正则 | 解析失败/使用非可移植子集需登记 `DIALECT_DIFFS` 或改写；CI 记录规则命中趋势 |

### 3.13 部署与运维基础设施适配（PG 等价）

> 执行落点：Phase 1.5（P0 最小可启动/备份恢复/巡检）、Phase 2–3（完整 PG 运行时与 RLS 安装）、Phase 5（SQLite 脚本退役）；事实真源见 §3.10 #13/#14/#16。

| # | 项目 | 现状（SQLite 假设） | 目标要求 |
|---|---|---|---|
| 1 | 运行时后端入口 | `meta/core/app_builder.py` 硬编码 `get_data_source("sqlite", ...)` | 新增统一工厂按 `db_backends.py` 声明的运行时 `DB_BACKEND`/profile 返回数据源（后端口径与状态只从 #13/#16 取）；启动断言实际 backend 与声明一致；非法/缺失值 fail-fast；禁止业务硬编码后端或环境变量名 |
| 2 | 启动链路 | `meta/server.py` 按 sqlite3、WAL、`_prepare_db`、preflight、config detector、health monitor、auth init、migration、audit init 的 SQLite 语义启动 | 按 backend 分支：PG 下连接池初始化、强制 `PG_PROFILE_DEFAULTS`、迁移用 `meta_migrator` 连接（基线/新迁移，运行时不做隐式 DDL）、校验 `generated_rls.sql` 已安装且与生成物一致、健康监控改查 `pg_stat_activity`/池/延迟（不读 `-wal`/`-shm` 文件） |
| 3 | 配置与凭证 | `.env`/`.env.example` 无 `DB_BACKEND`/PG 配置 | `.env.example` 增 `DB_BACKEND`、`PG_DSN`（或 `PG_HOST/PORT/DBNAME`）、三角色凭证占位（`META_MIGRATOR_*`/`META_APP_*`/`META_OPS_*` 或分离 DSN）；运行时只注入 `meta_app`（`meta_ops` 限域通道），`meta_migrator` 仅部署/迁移作业持有；密钥不入库/不入仓 |
| 4 | 部署拓扑 | `tools/config/deploy_topology.yaml` 实例只认 `db_path` | 每实例增加 `backend`、`database`/`dsn_env`、角色引用；`backend` 取值与 `dsn_env` 名称由 #13/#16 校验（禁止拓扑自定义枚举）；校验脚本拒绝缺失/不自洽；local/integration/staging/production 归属明确 |
| 5 | 发布流水线 | `build-deploy-package.ps1`/`.sh` 无 PG 角色/基线/迁移发布链 | PG 产物链：生成物 `--check` → 幂等创建/校验角色（密码来自密钥管理）→ 基线/新迁移（`meta_migrator`）→ 安装 RLS（`--check`）→ 权限审计（`meta_app` 非 owner、无 `BYPASSRLS`/DDL）→ 健康检查（`pg_isready` + `meta_app` 可行查询）；配套回滚步骤 |
| 6 | 备份/恢复 | `backup_db.py`、`backup.sh`、`backup-scheduler.sh`、`recover_db.py` 全 SQLite 文件/快照 | 按 backend 分派：PG 用 `pg_dump -Fc --no-owner`（初期；物理备份+WAL/PITR 选型见 §8）；校验 `pg_restore --list` 与恢复演练；恢复校验用 `row_security=off` 检测静默丢行；备份不含明文凭证 |
| 7 | 巡检/健康检查 | `health-check.sh`、`service_manager doctor` 只查 SQLite 文件锁/文件 | 增加 PG 分支：`pg_isready`、连接数/长事务/锁等待、`schema_migrations` 含 `__pg_baseline__`、RLS 生成物校验和、`meta_app` 角色属性、孤儿 schema；SQLite 分支保留至退役 |
| 8 | 集成库同步 | `sync-integration-db.ps1` 覆盖 SQLite 文件（8 步+备份） | 后端感知：PG 下改为库/迁移版本对齐校验 + 必要时 dump/restore 到测试库，禁止直接覆盖受 RLS 约束的共享库；流程遵循 `INFRA_HANDOVER.md` |
| 9 | 运行时单例/锁 | 依赖 SQLite 文件锁/WAL 的写串行与单实例假设 | PG 下用 advisory lock（`pg_try_advisory_lock`）承接单例/调度锁；多实例部署语义重新验证并补测试 |
| 10 | 本地/CI PG 形态 | 本地已有便携 PG 17.5（`D:\pg`，`launch_detached.ps1` 起停，已验证）；CI 无 PG | 本地便携 PG 作为开发/测试默认；CI 用 `postgres:17` service；部署脚本只认 DSN 不绑定托管/自建/容器形态 |
| 11 | SQLite 退役 | 运维/同步/备份脚本与 SQLite-only 分支长期并存 | Phase 5 归档退役 SQLite 专用脚本与分支；SQLite 只读回滚快照保留期明确；退役前运维脚本按后端分派统一收口（统一经 `meta/core/db_ops.py` 中性门面 + 后端 `OpsProvider`；shell 公共 helper 中性命名，保留 `pg_ops_common.sh` 兼容别名） |

---

## 4. 分阶段计划与门禁

### Phase 0 — 清点与冻结（不改架构）

**任务**
- 新增 `meta/tools/pg_readiness_report.py`：输出租户表数、raw SQL 分布、`system_scope` 调用点、`current_tenant_id` 回落点、`sqlite3.connect` 文件、SQLite 专有语法分布（`PRAGMA`/`sqlite_master`/`INSERT OR REPLACE`/`AUTOINCREMENT`/`datetime('now')`/`?` 占位符）、非 DB 旁路清单。
- 记录指标基线：`get_fallback_stats()`、`get_rewrite_stats()`、四道护栏现状，并保存快照。
- 冻结规则：新代码禁止新增 SQLite 专有语法/直连；新表必须归类；`EXEMPT_TABLES` 逐表拍板。

**交付物**：清点报告脚本 + 首份基线 JSON；EXEMPT 表决策记录；非 DB 旁路清单。
**门禁 G0**：所有类别有数字和 owner；无悬空表。

**执行状态（2026-12-16）**：已完成清点与基线落盘——脚本 `meta/tools/pg_readiness_report.py`、基线 [baseline-phase0.json](./baseline-phase0.json)、冻结规则/豁免建议/旁路清单 [phase0-decisions.md](./phase0-decisions.md)；冻结校验 `python meta/tools/pg_readiness_report.py --check` 已通过。G0 仍待评审（owner 与 7 张豁免表方案待确认）。

---

### Phase 1 — 数据访问收口 + PG 适配器能跑

**任务**
- `meta/core/sql_adapters.py`：
  - 统一占位符：调用点保持 `?`，PG adapter 转 `%s` 并正确转义字面 `%`（覆盖 LIKE/JSON/`%` 字面量测试）。
  - `PostgreSQLAdapter` 补全：连接池（psycopg2 `ThreadedConnectionPool` 或 psycopg3 pool）、`transaction()`/`tenant_transaction()`、`set_config` 事务级上下文、归还连接上下文断言、PG introspection（`information_schema`/`pg_catalog`）、类型映射（bool/int/bigint/timestamptz/jsonb 等）、`GENERATED BY DEFAULT AS IDENTITY`。
- Schema 生成器输出 PG DDL（含复合唯一键、`tenant_id` 前导索引、`NOT NULL`、`DEFAULT current_setting`）。
- `migration_runner.py` 支持 PG 基线模式；旧迁移标记 SQLite-only；新迁移 PG 兼容检查。
- `test.py` 支持 `--db=pg`（per-worker 模板库或事务回滚隔离）。

**门禁 G1**：同一套租户核心测试（`test_tenant_core_all.py`、`test_tenant_isolation.py`、`test_tenant_cross_tenant_boundary.py`）在 PG 通过；SQLite 仍全绿；业务层 `sqlite3.connect` 清零；LIKE/JSON/占位符测试通过。

**执行状态（2026-12-16，Phase 1 进行中）**：
- 已落地：`meta/core/pg_rls.py` 契约常量 SSOT；`meta/core/sql_adapters.py` 占位符翻译（`?`→`%s`、LIKE/JSON/注释/dollar-quote 字面 `%` 转义、原生 `%s` 保留）、`PostgreSQLAdapter` 连接池/版本校验/事务级 `tenant_transaction`（`set_config('app.tenant_id', ..., true)`）/归还上下文断言/introspection/类型映射/IDENTITY+RETURNING；`meta/core/schema_generator.py` PG DDL（IDENTITY、TIMESTAMPTZ/BOOLEAN/JSONB、`tenant_id DEFAULT current_setting`、`uid VARCHAR(40)`、`security_invoker` 视图、租户表索引 `tenant_id` 前导、GIN tsvector FTS）；`meta/tools/sync_schema.py --generate --source postgresql` 产出 `meta/schemas/generated_schema_pg.sql`；`meta/core/migration_runner.py` PG 基线模式（`__pg_baseline__`）、版本 <=585 旧迁移 SQLite-only、新迁移 PG 兼容检查（`.py` 需 `migrate_pg(data_source)`）；`test.py --db=pg` 参数 + DSN/psycopg2 校验 + PG profile 默认开关注入 + 跳过 SQLite 快照。
- 验证：新增 `meta/tests/service/sql/test_pg_adapter_dialect.py`（29 项全绿，含假 psycopg2 池的事务/上下文清理路径）；SQLite 回归 `test_tenant_core_all.py`、`test_sql_adapters_filters.py`、`test_tenant_isolation.py`、`test_tenant_cross_tenant_boundary.py` 全绿；`--db=pg` 缺 `PG_TEST_DSN` 时返回码 2、不回落 SQLite。
- 本地 PG 实跑验证（2026-12-16，环境：D 盘便携版 PostgreSQL 17.5，数据目录 `D:\pg\data`，端口 5432，`meta_test` 库 OWNER `meta_migrator`，`psycopg2-binary` 2.9.13；DSN 约定 `PG_TEST_DSN=postgresql://meta_migrator@127.0.0.1:5432/meta_test`，长驻实例用 `scripts/launch_detached.ps1` 启动）：
  - 真实 PG 上 `apply_pg_baseline()` 成功：501 张基线表 + 899 条延迟外键（缺失目标/类型不匹配的少量 FK 以 `-- SKIPPED FK` 记录）、视图 16 个（悬空/依赖缺失视图 `-- SKIPPED VIEW` 跳过）、`schema_migrations` 落 `__pg_baseline__ / SUCCESS`；二次调用幂等（0.0s 直接返回 True）。
  - `tenant_transaction(7)` 上下文真实生效：事务内 `current_setting('app.tenant_id')=7`、事务外为 `''`/NULL；`tenant_id DEFAULT (current_setting('app.tenant_id')::int)` 实测插入自动盖章 7；占位符 `?`→`%s` + LIKE 查询实测通过。
  - 真实 PG 暴露并已修复的兼容性缺陷：`PostgreSQLAdapter.execute` 返回游标（psycopg2 的 `cursor.execute()` 返回 None）；PG schema 逐句 `;` 结尾；内联 FK 改后置 `ALTER TABLE ... ADD FOREIGN KEY`；多行注释逐行 `-- `；BOOLEAN 默认值/部分索引条件/视图 `COALESCE(bool, 1/0)` 改 TRUE/FALSE；TIMESTAMPTZ 索引表达式 `COALESCE(valid_from, '-infinity'::timestamptz)`；视图按依赖拓扑排序且 `datetime('now')` 改 `CURRENT_TIMESTAMP`；`tenant_sql_guard` 的列探针改用 `information_schema`（原 `PRAGMA table_info` 在 PG 事务内报错会中止整个事务）；`delivery_ledger`/`document_hu_link_view` 的 UNION/COALESCE 混合类型统一 `CAST(... AS TEXT)`；`migration_runner._execute_pg_sql_files` 捕获首个失败语句索引与原文，避免事务中止后异常被 `InFailedSqlTransaction` 掩盖。
  - 回归：`test_pg_adapter_dialect.py` 29 项全绿；SQLite `test_tenant_core_all.py` / `test_tenant_isolation.py` 89 项全绿；`generated_schema_pg.sql` 全量逐句在真实 PG 校验通过（含事务模式）。
- **G1 核心测试实跑（2026-12-16 完成）**：
  - 测试隔离：每用例在 `meta_test` 建独立 schema `t_<uuid12>`（`pg_test_support.make_ds` + `PostgreSQLAdapter.connect(options='-c search_path=<schema>')`），`adapter._db_path='<database>#<schema>'` 隔离列探针缓存；`conftest.py` autouse fixture teardown 调 `cleanup_all()`（断连 + `reset_tenant_column_cache()` + `DROP SCHEMA CASCADE`）。测试 schema 兼容对象（`_install_pg_compat`）：`sqlite_master` 视图、`json_valid(text)`、`json_extract(text, text)`、`round(double precision, integer)`。
  - 结果：PG `--db=pg` 三套核心测试 `204 passed, 11 skipped`；同三套 SQLite 回归 `215 passed`（11 项跳过为 SQLite-only 迁移内部/标记用例）。
  - 适配器 SQLite→PG 过渡层（G1 方言兼容；生产 PG 服务改造在 Phase 2/4 收敛）：`?`/`%s` 占位符双向翻译与字面 `%` 转义、DDL 自增主键改触发器、`INSERT OR IGNORE/REPLACE` 翻译、`datetime('now')`→`CURRENT_TIMESTAMP`、`IFNULL`→`COALESCE`、`PRAGMA table_info` 转 `pg_catalog` 查询返回 SQLite 列结构、`GROUP_CONCAT`→`string_agg`、标量 `MIN/MAX`→`LEAST/GREATEST`、`julianday`→`EXTRACT(EPOCH ...)/86400.0`、`rowid`→`id`、`ON CONFLICT DO UPDATE SET` 裸目标列加表名前缀、`RETURNING id` 回填 `lastrowid`、查询结果 `datetime/date` 归一为 SQLite 风格字符串、事务内每语句独立 SAVEPOINT（对齐 SQLite「失败语句被捕获后事务仍可继续」语义）。
  - 本阶段修复的跨方言测试/服务问题：`transport_execution_service` 查询 TEXT 列 `doc_ref_id` 传字符串；`hu_consistency_service._check_balance_shortage` 改派生表聚合 + LEFT JOIN（消除 PG 不允许的未分组相关子查询）；`customer_consignment_service._invoiced` 的 `source_id` 参数转字符串；`test_tenant_cross_tenant_boundary.py` 的 pii_backfill 用例按后端分支（PG 用 `ds` 建表/写入/读回）、`receipt_cancel_reverse` 用例显式去除 `TENANT_REQUIRE_CONTEXT` 以验证默认租户收敛。
- G1 遗留项：① 业务层 `sqlite3.connect` 清零属 Phase 2/4 切换范围；② `SchemaComparator` 的 PG 类型比较、复合外键 `(tenant_id, x_id)` 尚未适配；③ 其余约定见 Phase 2+；④ 双后端测试/运行时/运维基础设施差距见 Phase 1.5 与 §3.12–§3.13。

---

### Phase 1.5 — 双后端基础设施适配

> 入口：G1 双后端核心测试已通过，但测试入口、CI、运行时启动与备份/巡检/部署脚本仍按单 SQLite 假设。本阶段补齐「PG 可真实运行、双后端不假绿」的基础设施；不改变 PG 目标架构，不提前做 Phase 2 的上下文事务化。

**任务（P0，门禁 G1.5 必需）**
- 多后端契约模块（§3.10 #9、#13、#15、#16）：新建 `meta/core/db_backends.py`（后端枚举与状态、运行时/测试环境变量命名空间、`BACKEND_PROFILES`、能力位、`DIALECT_DIFFS`、`TEST_COMPAT_OBJECTS`、`BACKEND_SPECIFIC_MODULE_ALLOWLIST`）；`pg_rls.PG_PROFILE_DEFAULTS` 改为由注册表派生的别名；补契约单测（支持后端集合、别名同源、未注册/非法值 fail-fast）。
- 测试入口（§3.12 #1–#4、#8）：`scripts/test_entry.py` 强制 `PG_PROFILE_DEFAULTS`（替换 `setdefault`）；`--db=pg` 拒绝 SQLite 回退/误用；`PG_TEST_DSN` 库名 `*_test` 校验；`--failed` 清单与结果按 backend 隔离；PG 未就绪套件显式报错/标注，禁止静默跳过。
- PG 测试隔离（§3.12 #5）：`pg_test_support.py` 补孤儿 schema 清扫、`statement_timeout`、连接回收断言、`application_name` 标识；三套核心租户测试在本地 PG 可重复稳定通过。
- CI（§3.12 #9）：`tests.yml` 增加 `postgres:17` service job 跑核心租户套件（保留 SQLite 回归）；`schema-check.yml` 增加 `generated_schema_pg.sql` 漂移检查与 `pg_readiness_report.py --check`；启用 `psycopg2-binary` 依赖（test/prod 分列）。
- 运行时单入口（§3.13 #1–#3）：新增 `DB_BACKEND` 配置与统一数据源工厂；`meta/core/app_builder.py` 去掉硬编码 `sqlite`；`meta/server.py` 启动链路按 backend 分支（PG 最小可启动路径：连接池 → profile 强制 → 迁移版本/RLS 前置检查 → 不依赖 `-wal`/`-shm` 的健康检查）；`.env.example` 增补配置与三角色凭证占位。
- 部署/运维 PG 等价（§3.13 #4、#6、#7）：`backup_db.py`/`recover_db.py`/`health-check.sh`/`service_manager doctor`/`deploy_topology.yaml` 增加 PG 分支与字段；PG 备份 + 恢复在本地 staging 演练一次通过。

**任务（P1，Phase 2–4 前完成，不阻塞 G1.5）**
- 多 Agent/槽位 PG 隔离（per-slot database 或 schema 前缀 + `application_name`，§3.12 #6）。
- `PG_TEST_COMPAT=0` strict 观察 job 与兼容对象依赖清单；每用例 schema 成本评估（必要时 worker 模板库，§3.12 #7、#10）。
- 发布流水线 PG 产物链（角色/基线/迁移/RLS/权限审计/健康检查）与回滚步骤（§3.13 #5）。
- `sync-integration-db.ps1` 后端感知改造（§3.13 #8）；运行时单例/写锁改 advisory lock 的设计与验证（§3.13 #9）。
- 运维脚本按后端分派统一收口（公共 helper，不在各脚本散落 `if backend`）。

**门禁 G1.5**：
- 多后端契约模块已落地：`db_backends.py` 契约单测通过，`pg_rls.PG_PROFILE_DEFAULTS` 与注册表同源，新增/未注册后端被拒绝；
- `--db=pg` 三套核心租户测试稳定全绿且无 SQLite 回退（缺 DSN/非 `*_test` 库/误用 SQLite 适配器均明确报错）；
- CI 双后端 job 绿：PG 核心套件、SQLite 回归、`generated_schema_pg.sql` 与 `generated_schema.sql` 漂移检查、`pg_readiness_report.py --check` 通过且指标不升高；
- `DB_BACKEND=pg` 下空库 → 角色/基线/迁移/健康检查在本地或 staging PG dry-run 通过一次；备份 + 恢复演练一次通过；
- `doctor` / `health-check` 在 PG 形态输出正常（角色/迁移版本/RLS 生成物状态可识别），SQLite 形态回归不变。

**执行状态（2026-12-17，Phase 1.5 P0 已落地，G1.5 待评审）**：
- 多后端契约：新建 `meta/core/db_backends.py`（后端枚举/状态、环境变量命名空间与 role DSN 映射、`BACKEND_PROFILES`、能力矩阵、`DIALECT_DIFFS`、`TEST_COMPAT_OBJECTS`、`BACKEND_SPECIFIC_MODULE_ALLOWLIST`、`resolve_runtime_backend`/`validate_runtime_pg_dsn`）；`pg_rls.PG_PROFILE_DEFAULTS` 改为由注册表派生的别名；契约单测 `meta/tests/service/sql/test_db_backends_contract.py`（17 passed，`--db=pg` 与 SQLite 均通过）。
- 测试入口：`scripts/test_entry.py` 启动即强制 `PG_PROFILE_DEFAULTS` 并 fail-fast；`--db=pg` 缺 `PG_TEST_DSN` / 非 `*_test` 库名 / 误用 SQLite 适配器明确报错且退出码 2，不回落 SQLite；`--failed` 清单与结果按 backend 隔离；PG 未就绪套件按 `BACKEND_SPECIFIC_MODULE_ALLOWLIST` 显式 `pg_unsupported`，不静默跳过。
- PG 测试隔离：`meta/tests/pg_test_support.py` 增加孤儿 schema 清扫、`statement_timeout`、连接回收断言、`application_name` 标识；三套核心租户测试本地 PG 稳定全绿（`test_tenant_core_all.py` 48 passed + 11 skipped、`test_tenant_isolation.py` 30 passed、`test_tenant_cross_tenant_boundary.py` 126 passed；SQLite 回归 `test_tenant_core_all.py` 59 passed）。
- CI：`tests.yml` 新增 `backend-pg` job（`postgres:17` service，跑 `test_db_backends_contract.py` / `test_dialect_compat_matrix.py` + 三套核心租户套件），保留 SQLite 回归；`schema-check.yml` 增加 `generated_schema_pg.sql` 漂移检查、`pg_readiness_report.py --check` 与 `tools/validate_deploy_topology.py`（含触发路径）；`requirements.txt`/`meta/requirements.txt` 启用 `psycopg2-binary`。
- 运行时单入口：`meta/core/datasource.py` 新增 `create_runtime_data_source`（按 `DB_BACKEND` 唯一入口，PG 下强制 profile 默认值并校验实际 backend 与声明一致）；`app_builder.py`/`server.py` 启动按 backend 分支（PG 走 `preflight_pg_runtime(strict=True)`：连接池/角色/基线迁移版本/RLS 生成物前置检查，不依赖 `-wal`/`-shm`，运行时不做隐式 DDL）；`.env.example` 增补 `DB_BACKEND`、`PG_DSN` 与 `META_MIGRATOR_DSN`/`META_APP_DSN`/`META_OPS_DSN` 占位。
- 迁移 CLI（PG 补全，2026-12-17）：`meta/core/migration_runner.py` CLI 新增 `--db-backend {sqlite,pg}`（默认取运行时 `DB_BACKEND`，未注册值 fail-fast）；PG 模式经 `pg_ops.resolve_ops_pg_dsn(role=ROLE_MIGRATOR)` 解析 `META_MIGRATOR_DSN`/`PG_DSN`（缺 DSN/非法 scheme 退出码 2）、强制 profile 默认值、连接失败或实际方言非 PG 立即报错；`--dry-run` 仅列版本号 `> PG_LEGACY_MAX_VERSION` 的候选并显示 PG 基线状态与 `pg_compat` 检查结果；`--status` 兼容；`--rollback` 在 PG 下明确拒绝（退出码 2）；正式执行先显式校验 `apply_pg_baseline()` 成功再跑 `run_pg_pending_migrations()`，基线失败返回非 0（不静默成功）。
- 部署/运维 PG 等价：`backup.sh`/`backup-scheduler.sh` 通过 `pg_ops.dispatch_backend` 按后端分派，PG 用 `pg_dump -Fc` 产出 `*.pgdump` + 脱敏元数据，备份不含明文凭证；`backup_db.py --check`、`health-check.sh`、`recover_db.py --drill/--scratch-db` 支持 PG；`pg_ops.py` 修复 Windows 中文 locale 子进程解码（UTF-8→GBK 回退）；`tools/validate_deploy_topology.py` 按 `db_backends.py` 校验每实例 `backend`/`database`/`dsn_env`/`roles`，拒绝明文口令/含口令 DSN 且不回显（`tools/tests/test_deploy_topology_backend_contract.py` 17 passed）；`service_manager.py doctor` 新增 DB 后端检查（PG 角色/baseline/RLS 生成物/孤儿 schema）。
- 离线单测：`meta/tests/unit/test_pg_ops_offline.py`（19 passed）。
- G1.5 取证（本地 PG 17.5，库 `meta_test`）：
  - 空库 dry-run：新建空库 `meta_cli_dryrun_test`（OWNER `meta_migrator`）→ `DB_BACKEND=pg` + `PG_DSN` 下 `--dry-run` 输出 `Backend: pg` / `Executed: 0` / `PG baseline: pending` / `Pending: 0` → 正式运行建基线成功（513 张 public 表、`schema_migrations` 落 `__pg_baseline__ / SUCCESS`），`--status` 正常；`--rollback` 与缺 DSN 均退出码 2 并给出明确错误；`pg_ops health --json` 9 项检查 8 pass / 0 fail / 1 warn（`rls_artifact` 待 Phase 3 生成，`overall=degraded`，退出码 2 符合预期）；临时库已删除。
  - 备份 + 恢复演练：`pg_ops backup` 产出 `.pgdump`（2.6MB、checksum 一致、`verify-backup` 通过、无明文密码）；`pg_ops restore-drill` 恢复表数与源库一致且 `row_security=off` 行数 source=restored（mismatch=0），临时演练库自动清理；`recover_db.py --drill` 退出码 2（演练通过）。
  - SQLite 形态回归：`doctor` 与 SQLite 测试保持通过；`gen_specs_index.py --check`/`pg_readiness_report.py --check` 通过。
- G1.5 剩余评审项：CI 远端实跑待 PR 触发；P1 项（多 Agent 槽位 PG 隔离、`PG_TEST_COMPAT=0` strict 观察 job、发布流水线 PG 产物链、`sync-integration-db.ps1` 后端感知、advisory lock、运维脚本公共 helper 收口）按计划在 Phase 2–4 前完成。

**执行状态（2026-12-17，Phase 1.5 P1 已落地）**：
- **P1-1 发布流水线 PG 产物链**：新增 `tools/verify_release_pg_artifacts.py`，发布前强制校验 ① `meta/schemas/generated_schema_pg.sql` 存在非空 ② `sync_schema --check --against snapshot --source postgresql`（及 SQLite 快照）无漂移 ③ `tools/validate_deploy_topology.py` 通过；任一失败退出码非 0，`build-deploy-package.sh` / `.ps1` 中止打包（fail-closed）；通过后写出 `PG_ARTIFACTS_VERIFIED.json`（含产物 sha256）随包发布并在 `MANIFEST` 记录 `pg_artifacts_verified: true`；打包同时复制 `scripts/lib/`。
- **P1-2 迁移并发安全**：`sql_adapters.PostgreSQLAdapter` 新增 `acquire_advisory_xact_lock(key, timeout_ms)` / `release_advisory_xact_lock()`（独立连接事务持有 `pg_advisory_xact_lock`，`SET LOCAL lock_timeout` 超时返回 False，断开时自动释放）与 `apply_local_timeouts()`（仅事务内 `SET LOCAL lock_timeout/statement_timeout`）；`migration_runner.run_pg_pending_migrations` 外层加互斥锁（`PG_MIGRATION_ADVISORY_LOCK_KEY='META_MIG'`，`PG_MIGRATION_LOCK_TIMEOUT_MS` 默认 60000，取锁失败跳过本轮返回 0）；基线装载 / `.sql` 迁移 / `.py` 迁移（包事务）统一应用 `PG_MIGRATION_DDL_LOCK_TIMEOUT_MS`（默认 5000）与 `PG_MIGRATION_STATEMENT_TIMEOUT_MS`（默认 300000）。
- **P1-3 运维脚本公共 helper 收口**：`pg_ops.py` CLI 新增 `backend`（唯一后端分派入口）与 `mask-dsn`（DSN 脱敏）；新增 `scripts/lib/pg_ops_common.sh`（`resolve_db_backend` / `is_pg_backend` / `mask_pg_dsn` / `pg_ops_cli`），`backup.sh`、`health-check.sh` 删除内联 python，统一 source 公共库。
- **P1-4 多 Agent 槽位 PG 隔离**：`db_backends.py` 新增 `resolve_slot_id`（`AGENT_SLOT`/`SM_SLOT` → 端口按 `ports.json` 基准 + 步长 20 反推 → slot0）、`pg_slot_schema_prefix`（slot0=`t_`，slotN=`t_slotN_`）、`pg_slot_application_name`（`*-slotN`）、`pg_slot_isolation`；`pg_test_support.py` 按槽位前缀建 schema、孤儿清扫仅清本槽（slot0 显式排除 `t_slotN_`）、`application_name` 带槽位号；`service_manager.py` 注册表新增 `db_backend_info`（`db_backend` / `pg_schema_prefix` / `pg_application_name` / `pg_test_database`，不含凭证），`acquire-session` 与 `registry list` 输出 PG 隔离信息。
- **P1-5 strict 观察 job + 迁移兼容检查清单**：`tests.yml` 新增 `backend-pg-strict` job（`postgres:17` + `PG_TEST_COMPAT=0` + `continue-on-error: true`，观察期后移除该行转阻塞）。
- **P1-6 `sync-integration-db.ps1` 后端感知**：`validate_deploy_topology.py` 新增 `--print-backend <target>`；脚本按 `integration.backend` 分派，`backend=pg` 时拒绝 SQLite 文件拷贝（exit 2）并输出 `pg_ops backup` / `verify-backup` / `pg_restore` / `restore-drill` 路径；SQLite 分支保持原逻辑。
- **P1-7 PgBouncer transaction pooling 契约**：`sql_adapters.py` 新增 `PGBOUNCER_FORBIDDEN_SQL_PATTERNS` / `pgbouncer_transaction_pooling_violation()`，`PostgreSQLAdapter.execute()` 运行时拒绝会话级 `SET`/`RESET`/`DISCARD` 与会话级 `pg_advisory_lock()`（放行 `SET LOCAL`/`SET TRANSACTION`/`SET CONSTRAINTS`/`pg_advisory_xact_lock`）；`db_backends.PG_INCOMPATIBLE_SQL_PATTERNS` 同步纳入两类模式，新迁移 `pg_compat` 检查直接拦截；契约单测见 `meta/tests/service/sql/test_db_backends_contract.py`。

**PgBouncer 事务池兼容矩阵（P1-7）**：

| 能力 / SQL | transaction pooling | 约束与替代 |
|---|---|---|
| 普通事务 `BEGIN/COMMIT/ROLLBACK` | ✅ 兼容 | 连接在事务间复用，禁止依赖连接级状态 |
| `SET LOCAL lock_timeout/statement_timeout` | ✅ 兼容 | 仅事务内，`apply_local_timeouts()` 封装 |
| `SET TRANSACTION ...` / `SET CONSTRAINTS ...` | ✅ 兼容 | 事务作用域 |
| `SELECT set_config('app.tenant_id', %s, true)` | ✅ 兼容 | `tenant_transaction()` 已使用事务内 `true` |
| `pg_advisory_xact_lock(key)` | ✅ 兼容 | 迁移互斥使用；连接事务持有，回滚即释放 |
| 会话级 `SET` / `RESET` / `DISCARD ALL` | ❌ 禁止 | `execute()` 运行时抛 `ValueError`；新迁移 `pg_compat` 拦截 |
| 会话级 `pg_advisory_lock()` / `pg_try_advisory_lock()` / `pg_advisory_unlock*()` | ❌ 禁止 | 运行时 + 静态/迁移检查双重拦截 |
| 预处理语句跨事务复用（`PREPARE`） | ⚠️ 受限 | 事务池下不可依赖会话级 prepared statement 命名复用 |
| `LISTEN/NOTIFY`、临时表跨事务 | ❌ 禁止 | 需改用独立直连（session pooling）通道 |

**新迁移 PG 兼容检查清单（P1-5，`migration_runner --dry-run` 的 `pg_compat` 自动检查 + 评审必读）**：
1. 仅使用 SQLite/PG 双方言语法（占位符 `%s`、类型、`ON CONFLICT`、`RETURNING` 等按 `DIALECT_DIFFS` 对齐，禁止 `strftime()` 等 SQLite 专有函数）；
2. 禁止会话级 `SET` / `RESET` / `DISCARD`，超时统一用事务内 `SET LOCAL`；
3. 禁止会话级 `pg_advisory_lock()` 系列，互斥用 `pg_advisory_xact_lock`；
4. 新建租户表必须同时 `ENABLE` + `FORCE ROW LEVEL SECURITY` 并带 `tenant_isolation` 策略（Phase 3 起由 `test_rls_coverage` 强制）；
5. 新迁移版本号必须 `> PG_LEGACY_MAX_VERSION`（585），不得重放历史 SQLite 迁移；
6. 新增/修改 SQL 后运行 `python -m meta.core.migration_runner --db-backend pg --dry-run` 与 `PG_TEST_COMPAT=0` strict 套件确认；
7. 大表 DDL 需可重入（`IF NOT EXISTS` / 幂等），并评估 `PG_MIGRATION_DDL_LOCK_TIMEOUT_MS` 下锁等待失败时的重试策略。

---

### Phase 1.6 — DB 类型逻辑中性化与扩展接缝（并行，不阻塞 PG 主线）

> 入口：Phase 1.5 已落地契约注册表与 PG 基础设施；本阶段只做中性化与扩展接缝，不改变 PG 目标架构，不新增生产后端，不替代 Phase 2–4 的 PG 切换。证据与快照见 [research-db-neutralization-and-new-backend-cost-2026-12-28.md](./research-db-neutralization-and-new-backend-cost-2026-12-28.md) §3、§7；SSOT 矩阵与红线见 §3.11.4。
>
> 与旧任务号映射：N1→WP2/WP9、N2→WP3、N3→WP3/WP5/WP6/WP7、N4→WP4、N5（业务层 `sqlite3.connect` 清理）不在 Phase 1.6 新增范围、按原计划归 Phase 2/4（WP1 守卫冻结存量只降不升）、N6→WP7、N7→WP1 及 WP2–WP7 各守卫、N8→WP10。WP1–WP10 与旧 N1–N8 覆盖同一范围，但拆成可独立验收的工作包并补齐 SSOT 重复面 S1–S10（§3.11.4）。

**工作包（WP1–WP11，2026-12-28 细化）**

| WP | 优先级 | SSOT 面 | 任务（可验收粒度） | 交付物 | 守卫/验收 |
|---|---|---|---|---|---|
| **WP1** | P0 | S1–S10 基线 | 冻结 SSOT 重复面基线并落守卫：新增 `meta/tests/service/sql/test_db_ssot_guard.py` + `docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json`（记录 2026-12-28 快照的 5 类计数：通用核心 import PG 模块、运行时 import tests、白名单外后端字面量分支、硬编码 `generated_schema*.sql`/env 字面量、未登记方言翻译项；每条带 reason/owner/removal_phase，只降不升） | 守卫测试 + 冻结基线 JSON（非生成物） | 基线扫描可复现；新增违规立即失败；禁止靠抬高基线通过 |
| **WP2** | P0 | S1 | 拆“通用契约核心”与“PG profile”：移除 `db_backends.py:33` 对 `meta.core.pg_rls` 的 import；把 `db_backends.py:124-165` 的 PG env/角色 DSN/槽位名、`allowed_dsn_env_names()` 的 PG 并入逻辑迁入 PG profile 模块（如 `meta/core/backend_profiles/pg.py`），由注册表登记并派生；`pg_rls.py` 仍是 PG 隔离契约真源，仅被 PG profile/隔离 provider 消费；`sql_adapters.py:2276-2297` 改从 profile 取 env 名与默认值；`migration_runner.py:124-138`、`pg_ops.py:42` 的 PG 路径/env 迁入 PG provider；兼容 re-export 登记到期 | 中性 `meta/core/backend_contracts.py`（或 `db_backends.py` 核心段）+ `backend_profiles/pg.py`；兼容别名带 removal_phase | import 边界契约测试（通用核心不得 import PG 专有模块）；`allowed_dsn_env_names()` 仅由 profile 派生；全仓扫描禁止 profile 外硬编码后端 env 名 |
| **WP3** | P0 | S4 | 去运行时→测试耦合 + 工厂中性化：删除 `datasource.py:754-759` 对 `meta.tests.test_db_support` 的 import；adapter 工厂按 profile/能力从 adapter 注册表创建；`datasource.py:726-731` 字面量映射改由 profile 派生；`PostgreSQLAdapter` 不直接读 `PG_DSN`；测试注入走显式测试入口/provider（`BackendTestProvider`）；运行时 import tests 全仓扫描接入守卫 | 工厂/profile 派生改造 + 测试注入入口 | 运行时/业务层 import `meta.tests.*` = 0；`--db` 与运行时各自从 profile 取 env 名；契约测试断言 fake backend 可经工厂装配 |
| **WP4** | P0 | S7 | 测试清单生成化：新增 `scripts/gen_backend_manifests.py`，产出 per-backend manifest（`meta/core/backend_manifests/<backend>.json` 或等价生成段），覆盖 `TEST_READY_FILES` 1,698 / `SQLITE_ONLY_TESTS` 2,401 / `SQLITE_ONLY_SCAFFOLDS` 18 / `SQLITE_ONLY_PATTERNS` 7 / `TEST_COMPAT_OBJECTS` 6 / `DIALECT_DIFFS` 18；条目带 reason/owner/removal_phase；`test_entry.py` / `conftest.py` / `lint_tests.py` / CI 改为只读 manifest，`db_backends.py` 巨型元组退为生成物或删除；`--check` 接入 CI；禁止手改生成物 | 生成器 + manifest 生成物 + 消费方改造 | `gen_backend_manifests.py --check` 通过；新增测试未登记即失败；manifest schema 契约测试；只降不升棘轮 |
| **WP5** | P0 | S2、S9 | DDL provider 与快照路径统一：定义 `SchemaDDLProvider`（类型映射、CHECK/约束、IDENTITY/序列、索引/视图、快照名）；`schema_generator.py:458-475/479-486` 双类型表与 16 处 `is_postgres` 分支收敛到 provider，`schema_generator` 退化为中性编排；**修复 `_sql_check`（`:489-500`）在 PG 静默省略 enum CHECK**——要么真实渲染，要么登记 `DIALECT_DIFFS` 并配双后端测试；`SchemaMigrator` 的 `sqlite_master`/`pg_indexes` 分支（`:1385/:1450/:1575/:1834`）迁入 provider；`sync_schema.py:35-36` 改为循环 active profile 并用 `schema_snapshot_path(backend)`；消费方 `identity_contract.py:733`、`unique_constraint_plan.py:325/334`、`tm_masterdata_lint.py:150`、`wms_masterdata_lint.py:20`、`rebuild_tenant_views.py:24`、`test_entry.py:1750` 改用快照路径解析 | `SchemaDDLProvider` 实现（sqlite/pg）+ 快照路径统一 + enum CHECK 决策与测试 | 每个 active profile 快照 `--check`；扫描禁止 profile/generator 外硬编码 `generated_schema*.sql`；enum CHECK 差异有显式测试或登记 |
| **WP6** | P0 | S3、S5 | 迁移策略 provider + 方言禁用规则去重：迁移策略 provider 按 profile 提供基线路径、迁移表、锁/超时 env、兼容检查规则、基线装载流程；`migration_runner.py:124-138/152/324` 等 PG 专有实现迁入 PG provider；`:1475` 硬编码 `set_config('app.tenant_id','1',true)` 改用 `pg_rls.GUC_TENANT_ID`；CLI `--db-backend` 选项由 profile 注册表派生（不再固定 `sqlite/pg`）；`migration_policy.py:22/24` 的 `PG_LEGACY_MAX_VERSION`/`PG_NEW_MIGRATION_MIN_VERSION` 归 PG profile；**合并 `PGBOUNCER_FORBIDDEN_SQL_PATTERNS`（`sql_adapters.py:53-59`）与 `PG_INCOMPATIBLE_SQL_PATTERNS`（`db_backends.py:498-510`）为单一规则源，补齐 `RESET`/`DISCARD` 漂移**，运行时与迁移 `pg_compat` 共用 | 迁移策略 provider + 单一禁用规则源 + CLI 派生 | 契约测试断言 CLI 选项 == 注册表；运行时/迁移禁用规则同源且 `RESET`/`DISCARD` 均被拦截；扫描禁止 PG provider 外硬编码 GUC/基线路径/迁移 env |
| **WP7** | P0 | S4、S8、S9 | 启动/健康/运维中性化：`app_builder.py:7/49/182/335/757/832/852`、`server.py:507` `_is_pg` 及 10 处分支、`db_health_monitor.py:388-390/398/420` 改为 provider 钩子/能力位分派；SQLite 专有启动细节（WAL/`-wal`/`-shm`/文件锁、`sqlite3.connect` 直连点 `app_builder.py:795/1023`、`server.py:283/306/340/400/522`）迁入 SQLite provider；新增 `meta/core/db_ops.py` 中性门面 + `OpsProvider` 插件（`meta/core/ops_providers/pg_ops.py`、`sqlite_ops.py`），`pg_ops.py` 保留兼容别名至 Phase 5；`scripts/lib/pg_ops_common.sh` 中性化 `db_ops_common.sh` 并保留旧名 source 兼容；`backup_db.py`/`recover_db.py`/`health-check.sh`/`service_manager.py` 只调门面 | 启动/健康 provider 钩子 + `db_ops` 门面 + `ops_providers/` + shell 中性 helper | 白名单外后端字面量分支扫描只降不升；SQLite/PG 运维回归全绿；`pg_ops` 兼容别名可用；fake backend ops provider smoke |
| **WP8** | P1 | S6 | env/路径/租户键单一事实：`meta/core/db_path.py` 为 SQLite 路径唯一解析器（读取 profile env 常量与 `ARCH_DB_PATH` 别名）；替换硬编码字面量 `db_path.py:30`、`bo_framework.py:112-116`、`item_location_contract.py:744`、`org_relation_contract.py:815-816`、`sql_config.py:100`、`bo_pick_service.py:40-41`、`hu_consistency_service.py:445`、`user_authenticate.py:43`、`auth_api.py:51`、`intent_api.py:44`、`permission_set_dimension_scope_api.py:418-419`、`service_manager.py:464/1687/1757/1806/1849/1951`、`test_entry.py:907/1467/1515-1516`；租户 env 键集中到契约常量模块，由 `tenant_context.py:102/179`、`sql_adapters.py:726`、`tenant_sql_rewriter.py:42`、`tenant_sql_guard.py:74` 消费；脚本经解析器/注册表读取 | 路径解析器 + 租户 env 键常量 + 字面量清理 | 全仓硬编码 env 字面量扫描（仅 profile/定义处白名单）；契约测试断言 profile `env_defaults` 与消费方一致 |
| **WP9** | P0 | S3 | `DialectStrategy` 协议与规则注册表：定义 `DialectStrategy` Protocol（翻译、参数归一、类型映射、introspection、禁用规则）；`SQLiteAdapter`（`sql_adapters.py:1338`）/`PostgreSQLAdapter`（`:2155`）实现并注册；`DIALECT_DIFFS` 每条绑定真实测试 nodeid；`MySQLAdapter`（`:1911` 半成品）明确决策为 `experimental` 插件或删除预留实现，不留“看似支持”的僵尸代码 | `DialectStrategy` Protocol + 注册实现 + MySQLAdapter 决策记录 | 契约测试：`DIALECT_DIFFS` 每条测试 nodeid 存在；扫描禁止 adapter 内新增未登记正则/翻译项；MySQL 决策落地 |
| **WP10** | P0 | S1–S9 | fake `experimental` backend 契约测试：新增仅测试用的 `experimental` 假后端（不注册生产 profile 或仅测试注册），验证“只加 profile + adapter + provider 插件，不改 `app_builder`/`server`/`schema_generator`/`migration_runner`/`datasource` 核心分支”即可通过契约测试并跑通 `--db=<fake>` smoke；`supported` 缺必备能力/无隔离 provider 必须被拒绝 | `meta/tests/service/sql/test_backend_plugin_contract.py` + 测试插件 | 只改插件完成注册与 smoke；`supported` 缺能力被拒绝；证明扩展缝真实可用 |
| **WP11** | P1 | S7、S9、S10 | CI/生成物派生与文档收口：`tests.yml:168-172` 手写 5 文件清单改为从 manifest/profile 派生 job 矩阵；`tests.yml:178-234` strict job（`continue-on-error: true`）登记转阻塞时间表与依赖清单；`schema-check.yml` 循环 profile 快照 + `pg_readiness_report.py --check`；`docs/specs/INDEX.md`、本 spec/research 快照引用与生成物 `--check` 全量纳入；`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 生效扫描落地 | CI 派生改造 + strict 转正计划 + 文档/生成物闭环 | CI 矩阵由 manifest/profile 派生；strict job 可见性与转正计划登记；所有生成物 `--check` 通过 |

**门禁 G1.6（按工作包拆分）**

- **G1.6-P0-A（WP1–WP4，先决：冻结基线/去耦合/清单生成化）**：
  - SSOT 守卫 + 冻结基线落地，新增违规即失败，基线只降不升；
  - 通用核心不 import PG 专有模块；运行时/业务层 import `meta.tests.*` = 0；`allowed_dsn_env_names()` 仅由 profile 派生；
  - per-backend manifest 生成器 `--check` 通过并被 `test_entry.py`/`conftest.py`/`lint_tests.py`/CI 消费，手写常量不再漂移。
- **G1.6-P0-B（WP5–WP7、WP9–WP10，核心接缝）**：
  - DDL provider/快照路径统一，PG enum CHECK 不再静默丢弃；`sync_schema --check` 循环 active profile；
  - 迁移策略 provider 落地，CLI 选项 == 注册表，运行时/迁移禁用规则同源且 `RESET`/`DISCARD` 均拦截；
  - 启动/健康/运维经 provider/门面分派，白名单外后端分支扫描为 0 或仅存量棘轮；`db_ops` 门面在 SQLite/PG 回归全绿；`pg_ops` 兼容别名可用；
  - `DialectStrategy` 协议落地、`DIALECT_DIFFS` 每条绑定测试；MySQLAdapter 决策落地；
  - fake backend 契约测试通过：只改插件完成注册与 smoke；缺能力 `supported` 被拒绝。
- **G1.6-P1（WP8、WP11，Phase 4 前完成，不阻塞 PG 主线）**：
  - 路径/env/租户键字面量清理，扫描通过；CI 矩阵与 schema-check 由 manifest/profile 派生；strict job 转正计划登记；文档/生成物 `--check` 全通过。
- **总约束**：全量契约单测 + SQLite 回归 + PG 核心套件不回归；PG 主线（Phase 2）不被阻塞；不得以中性化名义放宽 PG 的 RLS/角色/事务红线。

**执行状态（2026-12-29，Phase 1.6 WP1–WP11 已落地，G1.6-P0-A/P0-B/P1 完成）**：
- **WP1 SSOT 守卫与冻结基线**：新增 `scripts/check_db_ssot.py`（AST+文本扫描 R1–R7，`--check`/`--format json`/`--update-baseline --reason`，默认只降不升）与 `docs/specs/spec-tenant-pg-rls-2026-12-16/db_ssot_baseline.json`（`snapshot_date=2026-12-28`，初始 145 条：R1 13 / R2 0 / R3 42 / R4 23 / R5 48 / R6 19 / R7 0；WP2/WP5 后当前 111 条：R1 12 / R2 0 / R3 32 / R4 0 / R5 48 / R6 19 / R7 0）；新增 `meta/tests/service/sql/test_db_ssot_guard.py`（13 passed）；基线仅通过 `--update-baseline --reason` 缩减，无新增条目。
- **WP2 通用契约核心与 PG/SQLite Profile**：`meta/core/backend_contracts.py` 承载中性契约（错误类、`BackendCapabilities`/`BackendProfile`、注册表、`resolve_provider`/`validate_profile`/`validate_compat_aliases`、槽位与 DSN 辅助）；`meta/core/backend_profiles/pg.py`、`sqlite.py` 自描述 env 常量/能力位/provider 引用并注册 profile 与适配器工厂；`meta/core/db_backends.py` 退为 44 行兼容门面（旧 `from meta.core.db_backends import ...` 可用）；`sql_adapters.py`/`migration_runner.py`/`pg_ops.py`/`pg_readiness_report.py`/`server.py` 改为经 profile/契约读取常量与默认值；`pg_rls.py` 仍是 PG 隔离契约真源。
- **WP3 运行时工厂去测试耦合与适配器注册**：`meta/core/datasource.py` 删除对 `meta.tests.test_db_support` 的 import 与 `TEST_DB_BACKEND` 分支，`create_runtime_data_source` 经 `resolve_runtime_backend` → `_force_runtime_profile_env` → `get_adapter(backend)` 创建并做 dialect 断言；`_DIALECT_TO_BACKEND` 改由 profile `dialects` 派生；`backend_contracts.py` 新增 `RuntimeTestHook`/`register_runtime_override`/`clear_runtime_override` 与 `register_adapter`/`get_adapter`/`list_adapters`；`meta/tests/test_db_support.py` 定义 `BackendTestProvider` 协议与 `install_runtime_override`，`meta/tests/conftest.py` 在 `pytest_configure` 显式注册，`pg_test_provider.py` 声明 `platform_sqlite_redirect_enabled`/`active_data_source`；R2 由 2 降为 0（`performance_metrics` 迁至 `meta/core/performance_metrics.py`，`layering` 公共实现迁至 `meta/tools/layering_common.py` 并保留 `meta.tests.shared.layering` 兼容导出），R7 = 0。
- **WP3 验收测试**：`meta/tests/service/sql/test_db_backends_contract.py` 追加运行时 override 路由、preflight fail-closed、生产路径适配器工厂、profile env 强制与 dialect 断言、注册表 fail-closed/override、fake backend 工厂装配、dialect 映射冲突、profile provider 声明等用例；本轮结果：契约测试 42 passed（另有 1 项既有失败：工作区缺少 `tools/verify_release_pg_artifacts.py`，非 WP3 引入）；`test_test_db_support.py` 12 passed；`test_db_ssot_guard.py` 13 passed；`check_db_ssot.py --check` 退出码 0（current=baseline=145, new=0, stale=0）。
- **WP4 per-backend manifest 生成化**：新增生成器 `scripts/gen_backend_manifests.py`（`--write`/`--check`/`--backend`/`--root`，退出码 0 通过 / 1 漂移或缺失 / 2 生成或用法错误；`schema_version=1`、`source_snapshot_date=2026-12-28`）与只读加载器 `meta/core/backend_manifests.py`（fail-closed 校验、深拷贝 API、路径缓存与 `clear_cache()`、不 import `meta.tests`）；生成 `meta/core/backend_manifests/pg.json`（`scope_mode=allowlist`，ready 1,698 / excluded_tests 2,401 / excluded_scaffolds 18 / excluded_patterns 7 / compat_objects 6 / dialect_diffs 18 / ci_core_test_files 5）与 `sqlite.json`（`scope_mode=all`）；新增只降不升冻结基线 `docs/specs/spec-tenant-pg-rls-2026-12-16/backend_manifest_baseline.json`（按 stable_key 比对 excluded_tests/excluded_scaffolds/excluded_patterns）；`scripts/test_entry.py`、`meta/tests/conftest.py`、`scripts/lint_tests.py`、`meta/tests/test_db_support.py`、`meta/tests/pg_test_provider.py`、`scripts/pg_baseline_drift_screen.py` 全部改由 manifest 加载器消费，`meta/core/backend_test_registry.py` 保留旧视图兼容导出；CI `tests.yml` 三个后端 job 增加 `gen_backend_manifests.py --check` 且 PG 文件清单由 `ci_core_test_files('pg')` 派生，`schema-check.yml` 增加触发路径与漂移检查；新增 `meta/tests/service/sql/test_backend_manifests.py`（23 passed，覆盖 schema 契约、计数、旧注册表一致性、加载器就绪/排除原因、fail-closed、深拷贝/缓存、AST 禁止 `meta.tests` import、生成器确定性与失败注入、CLI 0/1/2、基线棘轮及注入/移除检测）；`test_db_backends_contract.py` 追加 manifest 文件存在性/元数据/`is_ready` 与旧视图一致性校验（2 项定向用例 passed）；`gen_backend_manifests.py --check` 退出码 0。
- **WP5 DDL provider、快照路径与 PG enum CHECK**：
  - **WP5.1 provider 分层**：新增 `meta/core/schema_ddl/__init__.py`（`SchemaDDLProvider` 默认契约、`LegacyGenericDDLProvider` 与中性 DDL helper：枚举/CHECK 归一、类型归一、DDL 解析/拆分/列定义替换等）、`sqlite.py`（`SqliteDDLProvider`：`sqlite_master` 内省、触发器快照/恢复、缺失 FK 补落、冗余表级 UNIQUE 清理、索引对齐、过时 `uidx_` 清理、`rebuild_table_with_checks`）、`pg.py`（`PgDDLProvider`：PG 类型映射、列默认值/`GENERATED BY DEFAULT AS IDENTITY`、租户列 `current_setting('app.tenant_id')::int`、`CREATE OR REPLACE VIEW ... WITH (security_invoker = true)` 与视图 SQL 改写、租户前导索引、`TIMESTAMPTZ` COALESCE 表达式修正、布尔部分条件、GIN 全文索引、延迟外键/视图拓扑整库生成、类型家族比较、`pg_indexes` 过时索引清理）；`meta/core/schema_generator.py` 退化为中性编排（构造支持 `dialect`/`profile`/`provider`，类型/CHECK/列定义/索引/视图/整库生成与 `SchemaMigrator`/`SchemaComparator` 均委托 provider），文件内已无 `is_postgres` 分支与 `sqlite_master`/`pg_indexes` 直连 SQL；`schema_generator.py`、`schema_ddl/__init__.py`、`schema_ddl/sqlite.py` 不 import `meta.core.pg_rls`，仅 `schema_ddl/pg.py` 允许；旧 `dialect="sqlite"/"postgresql"` 映射到 profile provider，`mysql` 走 `LegacyGenericDDLProvider`（保留 `PRIMARY KEY AUTO_INCREMENT` 与 `_sql_check -> None`），无 `.dialect` 的 datasource 兼容保留。
  - **WP5.2 PG enum CHECK 决策（Q14）**：采用**真实渲染**路径，不登记 `DIALECT_DIFFS` 差异；`PgDDLProvider` 复用中性 `sql_check` 并覆盖 `check_literal`（字符串单引号转义、布尔枚举输出 `TRUE`/`FALSE`），生成 `CHECK (col IN (...))`；`generated_schema_pg.sql` 由 `sync_schema --generate --source postgresql` 再生成（非手改），`--check --against snapshot --source postgresql` 通过；SQLite 输出保持 `'1'/'0'` 布尔 CHECK；新增定向测试 `test_schema_generator_pg_renders_enum_check_not_silently_skipped`（`test_pg_adapter_dialect.py`，该类 30 passed）。
  - **WP5.3 内省/重建归 provider**：`SchemaMigrator` 的触发器快照恢复、缺失 FK 补落、冗余 UNIQUE 清理、索引对齐、`uidx_` 清理及 SQLite 重建逻辑均经 provider 方法分派；`SchemaComparator` 仅消费 provider 的中性类型比较（`comparison_type`/`types_equivalent`）；SQLite/PG 系统表 SQL 仅出现在对应 provider 子模块。
  - **WP5.4 快照路径统一与消费方迁移**：`meta/tools/sync_schema.py` 快照路径/表头由 profile 提供（`schema_snapshot_name`/`schema_snapshot_file`），`--check` 循环全部 active profile（PG+SQLite），`--source sqlite/postgresql/mysql` 兼容映射 profile；`drift_check.py`、`identity_contract.py`、`unique_constraint_plan.py`、`tm_masterdata_lint.py`、`wms_masterdata_lint.py`、`scripts/rebuild_tenant_views.py`、`scripts/test_entry.py` 改用 `schema_snapshot_file`/`schema_snapshot_name` + profile 后端常量（运行时错误文案保持原快照名）；`generated_schema.sql`/`generated_schema_pg.sql` 经脚本再生成（表集合与 HEAD 一致，580 个 CREATE TABLE；除时间戳行外重复生成确定一致）；`db_ssot_baseline.json` 经 `--update-baseline --reason "WP5.4: profile-driven snapshot paths; clear R3/R4 violations"` 更新为 111 条（added=0/removed=34，R4 23→0，R3 42→32，R1 13→12）。
  - **WP5 验收证据**：`sync_schema --check --against snapshot --source sqlite` / `--source postgresql` / 无 source（循环双 profile）均退出码 0；`check_db_ssot.py --check` 退出码 0（current=baseline=111，new=0，stale=0）；`gen_backend_manifests.py --check` 输出 `[MANIFEST] ok (pg, sqlite)`；测试：`test_db_ssot_guard.py` 13 passed、`test_schema_single_source.py` 26 passed、`test_masterdata_wms_followup.py` 16 passed、`test_tm_masterdata_followup.py` 51 passed、`test_schema_enum_consistency.py` 2 passed、`test_backend_manifests.py` 23 passed、`test_drift_and_table_naming.py` 3 passed、`test_pg_adapter_dialect.py` 30 passed；`scripts/lint_tests.py --changed` 5 个变更测试文件 / 101 个测试函数无问题；`meta/tests/core/test_identity_contract.py` 62 passed / 2 项既有无关失败（`test_real_repo_review_baseline_numbers` 期望 546 实际 549、`test_real_repo_gate_ok` 期望 601 实际 604，因近期提交新增 `candidate.yaml`/`performance_template.yaml`/`rebate_eligibility.yaml` 三表未同步预期值，非 WP5 引入）。
- **WP9.1/WP6.2 DialectStrategy 与禁用规则单一来源（提交 301733ab2）**：新增 `meta/core/dialect_strategies/` 包（惰性入口 `__init__.py`、`sqlite.py::SqliteDialectStrategy`、`pg.py::PGDialectStrategy`），`backend_profiles` 通过 `resolve_provider(backend, 'dialect_strategy')` 解析；`meta/core/backend_contracts.py` 新增 `ForbiddenSqlPattern` 与 `forbidden_patterns(scope)` 单一规则源并补齐 `RESET`/`DISCARD`，运行时 `PostgreSQLAdapter.execute()` 与迁移 `pg_compat` 同源消费；`meta/core/sql_adapters.py` 翻译/正则/内省逻辑迁入策略并保留兼容入口；`db_ssot_baseline.json` 经 `--update-baseline --reason` 缩减至 92 条（R6 19→0）。
- **WP9.2 `DIALECT_DIFFS` 稳定 key 与测试绑定**：`meta/core/backend_contracts.py` 将 18 条 `DIALECT_DIFFS.impl` 自由文本改为稳定 key（`strategy:pg#<method>` / `registry:pg#<method>`），新增 `DIALECT_DIFF_BOUNDARIES`、不可变 `DialectDiffImpl` 与 fail-closed 的 `resolve_dialect_diff_impl(key)`（解析 provider、校验可调用方法、后端匹配与 registry 边界）；`meta/core/backend_manifests.py` 与 `scripts/gen_backend_manifests.py` 在加载/生成时校验每个 impl key 可解析；`pg.json`/`sqlite.json` 经生成器 `--write` 刷新，`--check` 输出 `[MANIFEST] ok (pg, sqlite)`；`test_db_backends_contract.py` 改为解析 impl 并用 `ast` 校验 tests 中文件/函数节点真实存在，`test_backend_manifests.py` 断言解析结果的后端/类型/可调用 handler。
- **WP9.3 `MySQLAdapter` 决策落地（删除预留实现）**：从 `meta/core/sql_adapters.py` 删除半成品 `MySQLAdapter` 及 `DataSourceType.MYSQL` 工厂注册（生产仅保留 SQLite/PG），保留 `DataSourceType.MYSQL` 枚举与 `LegacyGenericDDLProvider` 的 mysql DDL 兼容路径；`test_tenant_core_all.py` 移除 `MySQLAdapter` 导入与参数化，单保留 `PostgreSQLAdapter` 改写入口用例，并按 PG 绑定参数自适应契约断言整型参数转为字符串字面量 `['1']`。
- **WP6.1/WP6.3 迁移策略 provider 与旧常量清理（2026-12-29）**：
  - 新增 `meta/core/migration_providers/`：`__init__.py`（`MigrationLockConfig`、`MigrationProvider` 最小契约、`P1_COLUMNS`/`MIGRATION_LOCK_TABLE`/`split_sql_statements`）、`sqlite.py::SqliteMigrationProvider`（迁移表 DDL、P1 列、`mode='table'` 锁、无基线）、`pg.py::PgMigrationProvider`（基线名/路径、`GENERATED BY DEFAULT AS IDENTITY` 迁移表、advisory xact 锁键与超时 env 默认值、版本边界、`compat_patterns` 委托 `DialectStrategy`、`apply_baseline` 按 schema→RLS 顺序装载、租户 GUC 名来自 `pg_rls.GUC_TENANT_ID`）；`backend_profiles` allowlist 登记两模块。
  - `meta/core/migration_runner.py` 改为 provider 消费方：迁移表/锁表/基线路径/锁键/超时 env/兼容规则均经 `resolve_provider(backend,'migration')` 派生并保留旧 `PG_*`/`P1_COLUMNS`/`MIGRATIONS_TABLE` 兼容别名；`MigrationRunner` 新增 `_backend_name`/`_migration_provider`，未知/空 dialect 默认 SQLite；`apply_pg_baseline` 经 provider 装载，GUC 不再出现 `app.tenant_id` 字面量；`pg_ops` 改为惰性 `importlib` 解析；CLI `--db-backend` choices 由 `list_backends()`、help 由 `list_profiles()` 派生（抽出 `_build_cli_parser`）；`migration_policy.py` 的 `PG_LEGACY_MAX_VERSION=585`/`PG_NEW_MIGRATION_MIN_VERSION=617` 改为 PG provider 派生并保留兼容别名。
  - `db_ssot_baseline.json` 经 `--update-baseline --reason "WP6.1/WP6.3: migration provider boundary; remove fixed migration_runner entries"` 缩减至 88 条（added=0/removed=4：`migration_runner.py` R1×1/R3×3，R1 12→11、R3 32→29）；`test_db_ssot_guard.py` 断言 `migration_runner` 不再命中 R1/R3；新增 `meta/tests/service/migration/test_migration_providers.py`（6 passed）。
- **WP6.1/WP6.3 验收证据（2026-12-29）**：`test_migration_providers.py` 6 passed；`test_migration_policy.py` 10 passed；`test_migration_runtime_all.py` 22 passed；`test_db_ssot_guard.py` 13 passed；`test_pg_adapter_dialect.py` 30 passed；`test_backend_manifests.py` 23 passed；`test_dialect_compat_matrix.py` 18 passed；`test_db_backends_contract.py` 43 passed、1 项既有失败（缺少 `tools/verify_release_pg_artifacts.py`）；`check_db_ssot.py --check` 退出码 0（current=baseline=88，new=0，stale=0）；`gen_backend_manifests.py --check` 退出码 0。
- **WP9/WP6.2 验收证据（2026-12-29）**：`meta/tests/service/sql/test_backend_manifests.py` 23 passed；`meta/tests/service/sql/test_db_backends_contract.py` 43 passed、1 项既有失败（工作区缺少 `tools/verify_release_pg_artifacts.py`，非本轮引入）；`meta/tests/service/sql/test_dialect_compat_matrix.py` 18 passed；`meta/tests/service/sql/test_pg_adapter_dialect.py` 30 passed；`meta/tests/service/sql/test_db_ssot_guard.py` 13 passed；`meta/tests/service/tenant/test_tenant_core_all.py` 58 passed；`check_db_ssot.py --check` 退出码 0（current=baseline=92，new=0，stale=0，R6=0）；`gen_backend_manifests.py --check` 退出码 0。
- **WP7.1–WP7.3 运行时/隔离/运维 provider 与 `db_ops` 门面（提交 21c715c0a）**：
  - 新增 `meta/core/runtime_providers/`（`RuntimeProvider` 契约 + `sqlite.py`/`pg.py`）、`meta/core/isolation_providers/`（租户隔离与 GUC 合成 provider）与 `meta/core/ops_providers/`（`sqlite_ops.py`/`pg_ops.py` 运维动作 provider）；`backend_profiles` 通过 `resolve_provider(backend, 'runtime'/'isolation'/'ops')` 解析。
  - `meta/core/app_builder.py`、`meta/core/db_health_monitor.py`、`meta/server.py` 改为经 provider 分派启动/健康检查逻辑；`meta/core/db_ops.py` 新增统一门面（健康、备份、恢复、运维动作按 active profile 路由）；`meta/core/pg_ops.py` 退为兼容门面保留旧导出。
  - `scripts/backup.sh`、`scripts/backup_db.py`、`scripts/health-check.sh`、`scripts/recover_db.py`、`scripts/service_manager.py` 及 `scripts/lib/db_ops_common.sh`/`pg_ops_common.sh` 的 backend 分支改由 `db_ops`/profile 派生；新增 `meta/tests/service/sql/test_db_ops_facade.py`（3 项用例覆盖门面路由与兼容别名）。
  - `db_ssot_baseline.json` 经 `--update-baseline --reason` 大幅缩减至 4 条（均为 R3 存量：`pg_readiness_report.py` 2 条、`pg_baseline_drift_screen.py` 2 条）。
- **WP10 fake experimental backend 插件与接入清单（提交 d757bdfee）**：
  - 新增 `meta/tests/fake_backend_plugin.py`（仅改插件完成 profile/适配器/DDL/迁移/运行时/隔离/运维注册与能力声明）与 `meta/tests/fake_test_provider.py`；`meta/tests/service/sql/test_backend_plugin_contract.py` 与 `test_fake_backend_smoke.py` 覆盖注册、smoke、能力位校验、缺能力 `supported` 被 fail-closed 拒绝及非白名单后端行为。
  - 新增接入清单 `docs/specs/spec-tenant-pg-rls-2026-12-16/backend-plugin-checklist.md`（新数据库类型接入步骤、必需 provider/能力位、测试与门禁清单），`docs/specs/INDEX.md` 同步登记。
- **WP8 环境变量/路径/租户键单一事实（提交 58ed13d80）**：
  - 清理 `meta/api/`（`auth_api.py`、`intent_api.py`、`permission_set_dimension_scope_api.py`）、`meta/core/`（`bo_framework.py`、`db_path.py`、`item_location_contract.py`、`org_relation_contract.py`、`sql_config.py`、`tenant_context.py`、`tenant_sql_rewriter.py`）、`meta/services/`（`bo_pick_service.py`、`hu_consistency_service.py`、`user_authenticate.py`）、`meta/tools/org_hierarchy.py`、`meta/tools/pg_readiness_report.py`、`scripts/lint_tests.py`、`scripts/pg_baseline_drift_screen.py`、`scripts/service_manager.py`、`scripts/test_entry.py` 中的后端字面量/路径/env/租户键，统一经 profile 与单点 helper（DSN env、快照路径、租户 GUC/租户键）读取。
  - `db_ssot_baseline.json` 缩减至 4 条 R3 存量；`check_db_ssot.py --check` 退出码 0（R1/R2/R4/R5/R6/R7 均为 0）。
- **WP11 CI 矩阵派生、schema-check 与白名单扫描收口（2026-12-29）**：
  - `BackendProfile` 新增 `display_name`，PG/SQLite profile 声明 `PostgreSQL`/`SQLite`；`backend_profiles/__init__.py` allowlist 补登记 `meta.core.sqlite_tx_state`、`meta.core.sqlite_version_guard`、`scripts.gen_pg_reference_seed`、`scripts.pg_baseline_drift_screen`。
  - 新增 `scripts/ci_backend_matrix.py`（从 profile + manifest 派生 CI 后端矩阵，支持 `--check`/`--json`/`--github-output`/`--files`，输出 `backend_matrix`）；`.github/workflows/tests.yml` 增加 `backend-matrix` 准备 job，`backend-pg`/`backend-pg-strict` 改用 `fromJSON(needs.backend-matrix.outputs.backend_matrix)`，strict observer job 登记转正计划 `review_due: 2027-03-31` 并保留 `continue-on-error: true`、`PG_TEST_COMPAT: '0'` 与 `$GITHUB_STEP_SUMMARY` 可见性。
  - `.github/workflows/schema-check.yml` 的 schema 校验改为 `python -m meta.tools.sync_schema --check --against snapshot` 单入口 profile 循环，并新增 `scripts/check_db_ssot.py --check` 门禁与 PR/push 路径触发扩展。
  - `scripts/check_db_ssot.py` 新增 WP11.4 白名单扫描：AST 解析 `backend_profiles/__init__.py` allowlist，扫描后端专属模块候选并输出 `unlisted_backend_modules`，漂移即退出码 1；当前 `unlisted_backend_modules=0`。
  - 测试：`test_backend_manifests.py` 新增矩阵派生、workflow 无硬编码核心文件、schema-check profile 循环与产物门禁断言；`test_db_backends_contract.py` 扩充 strict job 计划元数据/可见性/矩阵/到期守卫；`test_db_ssot_guard.py` 新增 allowlist 扫描检测与真实仓库无未登记模块断言；本轮定向套件 84 passed（另有 1 项既有失败：`test_p1_release_verifier_and_ops_common_lib_present`，工作区缺少 `tools/verify_release_pg_artifacts.py`）。
  - 校验证据：`gen_specs_index.py --check` 输出 `[OK] 索引一致`；`ci_backend_matrix.py --check` 输出 `[MATRIX] ok (pg=PostgreSQL)`；`gen_backend_manifests.py --check` 输出 `[MANIFEST] ok (pg, sqlite)`；`check_db_ssot.py --check` 退出码 0（current=baseline=4, new=0, stale=0, unlisted_backend_modules=0）；两份 workflow YAML 解析通过。
- **未完成/后续（环境依赖与既有问题，不阻塞 Phase 1.6 收口）**：本工作区无 PG 测试 DSN，`--db=pg` 实跑与 `tools/verify_release_pg_artifacts.py` 相关发布校验待具备环境后补验；`pg_readiness_report.py --check` 因 2026-12-17 冻结基线以来的既有 stale drift 仍失败（非 WP11 引入）；`test_identity_contract.py` 的 2 项既有基线数字期望需另行核对修正（非 WP5 范围）；`backend-pg-strict` 保持观察模式，转正评审到期日 2027-03-31。

---

### Phase 2 — 租户上下文事务化 + fail-closed

**任务**
- 前置：G1.5 通过；PG profile 默认值由运行时单入口强制（不再依赖测试入口注入）。
- 请求链路：登录 → session tenant → `g.tenant_id` → `tenant_transaction(tenant_id)`。
- 移除 PG profile 下的默认租户回落：启用 `PG_PROFILE_DEFAULTS`（见 §3.10 #9；`TENANT_REQUIRE_CONTEXT=1`、`TENANT_SQL_REWRITE=off`）。
- `meta/core/tenant_context.py`：无上下文调用 DB 直接抛 `TenantContextMissingError`（`BaseException` 子类，避免被 `except Exception` 吞）；保留回落探针用于统计。
- `system_scope` → `meta_ops` 独立连接池 + 审计；鉴权前用户查询走 `meta_ops` 收窄只读函数。
- 后台任务/CLI 显式租户或 ops 通道。

**门禁 G2**：
- 无上下文查询报错用例通过；
- 连接池串租户测试（A 事务结束后复用给 B，B 查不到 A 行）通过；
- 后台线程/异步上下文传播测试通过；
- 每次 `system_scope`/ops 使用有审计记录。

---

### Phase 3 — RLS 策略生成与分批启用

**任务**
1. 落角色与权限 SQL + 角色属性审计（G3 前先在测试环境验证）。
2. `meta/tools/gen_rls_policies.py` + `meta/schemas/generated_rls.sql`（`--check` 接入 CI）；同时落地 `meta/core/pg_rls.py` 契约常量与 `tenancy.py::PLATFORM_DEFAULT_READ_TABLES`。
3. 按风险从低到高分批启用（每批独立可回滚：`DROP POLICY` / `DISABLE ROW LEVEL SECURITY`）：
   - 配置/字典/枚举 → 中低风险查询类 → 单据与写入主链路 → 新域（HCM 绩效等）→ 历史低频表。
4. 每批：全量租户测试 + 跨租户矩阵抽样 + `EXPLAIN` 性能冒烟（确认 `(tenant_id, ...)` 索引可用）。
5. 新建 `meta/tests/service/tenant/test_rls_coverage.py`（审计见 §5）。
6. 为综合门禁加 `test_rls_cross_tenant_matrix.py` 与红队套件（§5.2/§5.3）。

**门禁 G3**：全部 `TENANT_SCOPED_TABLES`（运行时集合，2026-12-16 快照 486）`ENABLE+FORCE+policy` 覆盖率 100%（豁免仅限分类文件中已决策项），报告输出实际表数；角色/视图/物化视图/函数/分区审计全绿；迁移脚本检查通过；`generated_rls.sql` `--check` 通过。

---

### Phase 4 — 测试体系与 CI 切换

**任务**
- `test.py` 默认切 PG（`--db` 默认 `pg`）；SQLite 保留只读兼容 profile，过渡结束后删除。
- `PG_TEST_COMPAT=0` strict 模式纳入门禁：测试兼容对象与 SQLite-only 跳过名单清零（逐项移除或迁移，只降不升，§3.11、§3.12 #7/#8）。
- CI 门禁切 PG 全量（`postgres:17` service），SQLite 回归 job 保留至退役；`generated_schema_pg.sql` / `generated_rls.sql` 漂移检查与 `pg_readiness_report.py --check` 必须绿。
- 运行时 `DB_BACKEND` 默认值切 PG；部署拓扑与运维脚本以 PG 为主路径，SQLite 仅回滚/只读；`sqlite3.connect` 仅允许迁移/兼容层白名单。
- 跨租户矩阵测试：按表 × 操作（SELECT / 跨租户 INSERT / UPDATE / DELETE / JOIN / 子查询 / 聚合 / RETURNING / CTE / 视图）。
- 红队专项（§5.3）。
- 性能基线：关键查询 `EXPLAIN (ANALYZE)` 快照，开 RLS 前后对比；阈值门禁。
- 旧护栏降级前置条件：`test_rls_coverage` + 矩阵 + 红队全绿并稳定一个发布周期。

**门禁 G4**：`python d:\filework\test.py --all` 在 PG 全绿；红队全绿；无超阈值性能回归；旧护栏降级评审通过。

---

### Phase 5 — 数据迁移、切流与退役

**任务**
1. `meta/tools/sqlite_to_pg.py`：按表导出→导入；校验每表/每租户行数、checksum、租户表 `tenant_id` 无 NULL、序列 `setval` 到 max(id)。
2. schema 基线 + RLS 策略应用；不重放历史迁移。
3. 切流节奏：dev/tests → staging（生产快照演练 ETL/校验/回滚）→ 生产维护窗口（停写 → final dump → ETL → 校验 → 切连接串 → 启动 → 冒烟）。保留 SQLite 只读快照用于回滚。
4. 更新 `migration_equivalence` 门禁为 PG 兼容；新增迁移同时过 `test_rls_coverage`。
5. 退役：`tenant_sql_rewriter`、静态扫描基线账本/快照（归档不删）；`tenant_sql_guard` 仅按需保留。
6. 运维/部署 PG 收口（§3.13）：备份/恢复/巡检/发布流水线以 PG 为唯一主路径（`pg_dump/pg_restore` 或 WAL/PITR）；SQLite 专用脚本与 `sync-integration-db` 的 SQLite 分支归档退役；明确 SQLite 只读回滚快照的保留期与清理策略。

**门禁 G5**：生产 PG 两个发布周期无租户事故；回滚演练通过一次；旧护栏退役评审通过。

---

## 5. 护栏替换与测试体系

### 5.1 现有护栏处置矩阵

| 现有护栏 | RLS 后处置 | 替代检查 |
|---|---|---|
| `tenant_sql_rewriter.py` | 默认 `off`，最终退役 | 无（DB 强制） |
| `test_tenant_paths_all.py` 字面量/动态/写语句扫描 + 基线账本/快照/指纹 | 降级为提示，最终退役 | `test_rls_coverage.py` + 迁移脚本检查 |
| `test_tenant_blindspots.py`（动态表名/JOIN/直连） | 保留直连/`SET ROLE` 等 RLS 外盲区扫描 | 直连=0；新迁移扫描 |
| `TenantIsolationInterceptor` 读条件注入 | 降为第二道防线/业务语义 | 读跨租户 404 / 写跨租户 403 测试保留 |
| `tenant_sql_guard.py` 调用点 | 可选保留（显式谓词利于索引） | 不再承担安全边界 |
| `test_tenant_core_all.py`（分类/回落/enforce） | 保留并改造（分类必填、上下文 fail-closed） | 与 `test_rls_coverage.py` 合并入口 |
| `test_tenant_cross_tenant_boundary.py` | 保留为回归，新增矩阵 | §5.2 |

### 5.2 `test_rls_coverage.py`：`pg_catalog` 审计清单

> 审计实时查询 `pg_catalog`（不维护第二份配置账本）；下表角色名/策略名/白名单一律从 `meta/core/pg_rls.py` 与 `meta/core/tenancy.py` 读取常量，不写字符串字面量。

1. 每张租户表：`pg_class.relrowsecurity = true` 且 `relforcerowsecurity = true`；
2. 每张租户表：至少一条 `tenant_isolation` 策略，`qual` 与 `with_check` 均引用 `tenant_id` 与 `current_setting`；
3. **休眠策略检查**：存在 policy 但 `relrowsecurity = false` 的表（策略不生效）必须报错；
4. 角色：`meta_app` 非任何表 owner；无 `rolsuper`/`rolbypassrls`；无 `TRUNCATE`/DDL/`REFERENCES`；`meta_ops` 无 `BYPASSRLS`（其跨租户能力仅来自显式 `ops_platform` policy）；
5. 新迁移脚本扫描：每个针对租户表的 `CREATE TABLE` 必须伴随 `ENABLE`/`FORCE`/policy；
6. 对象：所有视图 `security_invoker = true`；物化视图无非授权暴露；`SECURITY DEFINER` 函数必须白名单+固定 `search_path`；扩展无应用可达；
7. 默认权限：`ALTER DEFAULT PRIVILEGES` 生效，新表自动授 `meta_app` DML；
8. 策略收缩性检查：`USING (true)` 仅允许出现在 `meta_ops` 策略；租户策略禁止 `OR tenant_id = 0` 写路径（平台只读策略必须是 `FOR SELECT`）；
9. 平台默认行白名单：`platform_default_read` 策略只允许出现在已登记配置表；
10. 分区/叶子表：`meta_app` 不得直接拥有叶子分区授权；如有分区表，验证直查分区受控。

> 可参考社区工具 `pgrls`（如 `SEC032` table has policies but RLS not enabled）和 Supabase Advisors 的检查项；但本仓库以自有 `test_rls_coverage.py` 为准，不引入外部服务依赖。

### 5.3 跨租户矩阵与红队

**矩阵**（A/B 租户 + 一行交叉数据）：SELECT、INSERT（指定他租户 `tenant_id`）、UPDATE（改 `tenant_id`）、DELETE、JOIN 双租户表、子查询/CTE、聚合/`count(*)`、`RETURNING`、视图、`ON CONFLICT`、`MERGE`、批量插入。

**红队用例**
- owner 绕过：以 `meta_app` 访问 `meta_migrator` 拥有的表（应受 RLS）；
- 未 FORCE 表：临时创建一张仅 `ENABLE` 未 `FORCE` 的表，owner 查询必须被过滤（验证 FORCE 生效与审计能抓出）；
- 休眠策略：建表加策略但未 ENABLE，审计必须报错；
- 高权限角色：`SUPERUSER`/`BYPASSRLS` 连接不得出现在应用连接串；审计断言无其他应用角色；
- 权限绕过：`TRUNCATE`、`COPY`、DDL 对 `meta_app` 必须被拒；
- 视图/物化视图/`SECURITY DEFINER`/`search_path` 注入；
- 引用完整性侧信道：跨租户唯一键/外键探测应返回与“不存在”不可区分的行为；
- 上下文：未设置 `app.tenant_id`、计算为 NULL/非法值、事务外 `SET`、事务池复用、异步/后台线程丢失上下文、异常回滚后残留；
- `system_scope`/ops 误用：请求路径不可达 ops 池；每次 ops 访问有审计。

### 5.4 性能与运维验收

- 策略表达式用 `(SELECT current_setting('app.tenant_id')::int)` 走 initPlan；禁止在策略中调用逐行函数/跨表查询；
- 热点表必须有 `(tenant_id, ...)` 索引；`EXPLAIN` 对比开启 RLS 前后；
- 备份/恢复：`row_security = off` 在恢复校验中用于**报错检测**（PG 官方：`row_security=off` 会在查询会被策略过滤时报错，防止备份静默丢行）；
- 运维权限：数据库超级用户/DBA 仍可读全库，属接受风险并需操作审计与最小化授权；密钥不进配置文件（可参考 AWS Aurora DSQL 用 IAM 认证）；
- 观测：按租户 QPS/慢查询/错误率/连接数看板（§3.8）；
- 双后端验收（G1.5 起）：PG 形态下 `doctor`/健康检查/备份恢复/迁移门禁各有可执行验收项；备份恢复后用 `row_security=off` 校验查询确认无静默丢行；strict 模式（`PG_TEST_COMPAT=0`）在 G4 前清零测试兼容债务；运行时后端只由 `DB_BACKEND`/拓扑决定，健康检查报告实际 backend 与声明一致（§3.12–§3.13）。

---

## 6. 风险清单

| # | 风险 | 缓解 |
|---|---|---|
| 1 | 表 owner / `BYPASSRLS` / `SUPERUSER` 绕过 RLS | 三角色 + FORCE + `pg_catalog` 审计 + 部署凭证隔离 |
| 2 | 连接池 / pgbouncer 串租户 | 仅事务级 `SET LOCAL`；归还断言；串租户测试；transaction pooling |
| 3 | 缺上下文静默空集 | 策略不带 `missing_ok`；`TENANT_REQUIRE_CONTEXT=1`；无上下文报错测试 |
| 4 | `TRUNCATE` / `REFERENCES` / `COPY` / 物化视图 / 视图 / `SECURITY DEFINER` / 分区直查绕过 | 回收权限；`security_invoker`；白名单 + 搜索路径固定；审计项全列 |
| 5 | 引用完整性侧信道（唯一键/外键探测他租户数据） | 复合唯一键/外键；禁止全局唯一；残余风险记录 |
| 6 | 新表/迁移漏配策略或策略休眠 | 生成器 `--check` + 迁移扫描 + 休眠策略审计 |
| 7 | 性能回退（索引/策略逐行求值） | initPlan 包装；`tenant_id` 前导索引；`EXPLAIN` 基线；RLS 不用作筛选 |
| 8 | 鉴权前查 `users` 无租户上下文 | `meta_ops` 收窄只读函数；不放开整表 |
| 9 | SQLite/PG 双轨行为漂移 | 尽快让 CI 默认 PG；SQLite 仅过渡只读 profile |
| 10 | 数据迁移错乱（NULL/序列/外键/校验不一致） | ETL 逐表/逐租户校验；校验失败中止；回滚快照 |
| 11 | 非 DB 旁路遗漏（附件/导出/缓存/检索/队列） | 独立工作流 + A/B 租户专项测试 |
| 12 | 噪声邻居/资源争抢（Pool 模型） | 逐租户观测 + 连接/速率限制 + `statement_timeout`（§3.8） |
| 13 | `row_security=off` 误用 | 仅运维/备份校验使用；应用角色无超管；审计 |
| 14 | 备份/DBA 可读全量数据 | 接受为运维残余风险；权限最小化、操作审计、密钥管理 |
| 15 | 双后端测试假绿（翻译层掩盖真实 PG 语义差异） | strict 模式（`PG_TEST_COMPAT=0`）纳入 G4；差异有界清单每条双测；禁止业务新增 SQLite 专有语法（冻结基线只降不升） |
| 16 | `--db=pg` 误连非测试库或静默回落 SQLite | `PG_TEST_DSN` 库名 `*_test` 守卫（显式逃生口）；PG profile 拒绝 SQLite 适配器；结果与健康检查报告实际 backend |
| 17 | PG 运维/部署脚本缺位（备份/恢复/巡检/发布仍按 SQLite 文件假设） | Phase 1.5 P0 补齐 PG 分支与演练；G1.5 含备份恢复与空库 dry-run；脚本按后端分派统一收口 |
| 18 | 多 Agent/多槽位共享 `meta_test` 互相干扰（DROP SCHEMA、连接占满） | per-slot database 或 schema 前缀 + `application_name`；TTL 清扫孤儿 schema；`statement_timeout`；Phase 1.5 P1 |
| 19 | 过渡期双轨长期漂移（翻译层膨胀、SQLite-only 分支残留） | R7 明确 sunset（Phase 4 默认 PG、Phase 5 退役）；`pg_readiness_report --check` 冻结基线只降不升；兼容对象与跳过名单只降不升 |
| 20 | 过度抽象/为未来后端拖慢 PG 主线，或抽象层掩盖真实语义差异 | R9 两级准入 + Phase 1.6 并行不阻塞 PG 主线；不追求最低公共分母 SQL；provider 契约以现有 SQLite/PG 真实实现校验；fake backend 仅作契约测试 |
| 21 | 低估新后端成本（隔离/DDL/运维/全量测试债务） | §3.11.3 分组件估算与场景边界；无数据库级强制隔离不得 `supported`；立项评审按 `experimental`→`supported` 分阶段验收；不承诺任意 DB |

---

## 7. 验收与指标

| 指标 | 目标 |
|---|---|
| 租户表 RLS 覆盖率 | 100%（`ENABLE` + `FORCE` + 有效策略） |
| 应用角色越权属性 | 0（无 owner / `SUPERUSER` / `BYPASSRLS` / DDL / `TRUNCATE` / `COPY`） |
| 无上下文查询 | 100% 报错（fail-closed），不出现静默空集 |
| 业务层 `sqlite3.connect` 直连 | 0 |
| 跨租户矩阵 / 红队 | 全通过，且纳入 CI |
| `EXPLAIN` 性能回归 | 关键查询不超过约定阈值 |
| 旧护栏退役条件 | G4 全绿 + 稳定一个发布周期 + 评审通过 |
| 逐租户观测 | Pool 放量前具备按租户 QPS/慢查询/连接数统计 |
| 测试后端护栏 | `--db=pg` 缺 DSN / 非 `*_test` 库 / 误用 SQLite 适配器 100% 拒绝；`--failed` 与结果摘要含 backend 维度 |
| 双后端 CI | PG 核心套件 + SQLite 回归 + 双 schema 漂移 + `pg_readiness_report --check` 纳入 CI（G1.5 起） |
| 运行时后端单入口 | 100% 经 `DB_BACKEND`/拓扑声明选择，无硬编码 SQLite；健康检查报告实际 backend |
| 运维 PG 等价 | 备份/恢复/巡检/迁移门禁在 PG 形态有可执行路径且演练通过（G1.5 前） |
| strict 兼容债务 | `PG_TEST_COMPAT=0` 下核心套件全绿于 G4；测试兼容对象与 SQLite-only skip 清单只降不升 |
| DB 类型逻辑中性化 | 运行时/业务层 import 测试模块 = 0；白名单外后端字面量分支只降不升；契约/生成物 `--check` 通过；fake backend 只改插件可跑通契约 smoke |
| PG/SQLite SSOT 收敛 | 通用核心不 import PG 专有模块；运行时/迁移方言禁用规则同源；PG enum CHECK 不静默丢弃；硬编码 `generated_schema*.sql`/env 字面量清零（仅 profile/generator 白名单）；per-backend manifest 生成物 `--check` 通过；SSOT 守卫基线只降不升（§3.11.4） |
| 新增后端成本可控性 | 新增 `experimental` 后端无需改核心分派模块（仅 profile + 插件）；`supported` 必备能力/provider/运维/CI 闭环缺一即拒绝 |
| 新后端接入 | 未知/未注册后端 100% fail-fast；无注册表外后端分派；`BackendSpec` 组件齐全且准入套件全绿才可 `supported` |
| 新增测试双后端合规 | CI 对新增/修改测试文件在全部 supported 测试后端实际执行且全绿；`--sqlite-patterns` 为阻塞门禁；跳过/豁免/兼容对象清单只降不升 |
| 方言实现单点 | 生产适配器与测试兼容层共享方言兼容实现（无重复 `_pg_*` 规则）；新增方言字面量分支仅限白名单 |

---

## 8. 未决问题（待评审拍板）

1. PG 部署形态与版本（本地/staging/生产：自建、云托管、容器；版本 ≥15 锁定哪一版）。
2. 是否引入 pgbouncer（若引入，transaction pooling 的压测与串租户测试纳入 G2）。
3. `EXEMPT_TABLES`（快照 7 张，真源 `meta/core/tenancy.py`）最终归类：并入租户表还是归平台表；逐表建议见 [phase0-decisions.md](./phase0-decisions.md)，拍板结果直接改 `tenancy.py` 集合并记录理由。
4. 复合外键迁移范围：全量历史表 vs 新表先行 + 存量分批。
5. `meta_ops` 运维通道的入口与审批流程（独立服务账号？IP 白名单？是否需要双人复核）。
6. 是否保留 SQLite 开发模式及保留多久。
7. 是否将 IAM/短期凭证认证纳入首期（当前先密码凭证 + 环境变量，不入库）。
8. R7 多 DB 兼容策略与 §3.11.1 扩展性边界是否确认（可移植子集 + 薄适配器 + sqlglot 增强 + strict 双后端测试，单 PG 终态；新后端须自带隔离安全方案并走 experimental→supported 准入流程）；新模块是否允许局部使用 SQLAlchemy Core 构造查询（默认不允许，按需评审）。
9. PG 测试隔离形态：每用例 schema（现状）vs 每 worker 模板库/事务回滚复用；多 Agent/槽位用 per-slot database 还是 schema 前缀。
10. 本地/CI PG 形态：本地便携 PG（`D:\pg`）+ CI `postgres:17` service 是否长期统一；是否需要嵌入式/容器化 PG 供无本地 PG 的开发者使用。
11. PG 备份策略：逻辑备份 `pg_dump -Fc`（初期）vs 物理备份 + WAL 归档/PITR（生产）；备份保留期与恢复演练频率。
12. 三角色凭证管理：密码/DSN 的密钥管理方式（环境变量 / 密钥管理服务 / IAM 认证），以及发布流水线中 `meta_migrator` 凭证的持有方与审批。
13. SQLite 过渡经济边界：Phase 4 前是否继续支持 SQLite 开发 profile；Phase 5 后 SQLite 只读回滚快照保留多久。
14. 是否批准 Phase 1.6（中性化 + 生成 per-backend manifest + `db_ops` 门面）及其优先级/时间窗，以及按 §3.11.4 细化后的 WP1–WP11 拆分与 G1.6-P0-A / P0-B / P1 分批（WP1–WP4 先行冻结基线与去耦合；子任务/接口/DoD 见 §3.11.5）；下一候选后端（用于校准 §3.11.3 成本估算）是哪一类（PG 协议兼容 / 独立 SQL / 暂不新增）；per-backend test manifest 的生成器输入（测试标记约定 vs 显式登记文件）与迁移节奏；PG enum CHECK 的处置（真实渲染 vs 登记 `DIALECT_DIFFS` 并配双后端测试）。
15. 中心化跳过清单迁移到 pytest marker 的节奏与兼容期：是否保留 `db_backends.py` 生成清单作为过渡、过渡期多长。
16. 方言感知 SQL lint（sqlglot/sqlfluff）是否作为阻塞门禁、覆盖范围（仅新增/修改测试或含服务层 SQL）与目标方言集合。
17. 是否将容器化/Testcontainers 类 DB 供给作为无预装 PG 开发者的默认形态（与便携 PG 并存的策略）。

---

## 9. 参考

- 根因分析与本轮补充：[research-head-products-2026-12-16.md](./research-head-products-2026-12-16.md)
- 多 DB 兼容方案研究（A–G 方案族与适配评估）：[research-multi-db-compat-2026-12-16.md](./research-multi-db-compat-2026-12-16.md)
- DB 类型逻辑中性化与新增后端成本研究（行业对标 + 泄漏地图 + 成本模型）：[research-db-neutralization-and-new-backend-cost-2026-12-28.md](./research-db-neutralization-and-new-backend-cost-2026-12-28.md)
- 全量测试套件 PG 适配改造清单：[plan-full-suite-pg-adaptation-2026-12-18.md](./plan-full-suite-pg-adaptation-2026-12-18.md)
- 测试套件 PG 适配复盘（含 §8 DB 中性化与新增测试合规补充）：[retro-test-suite-pg-adaptation-2026-12-28.md](./retro-test-suite-pg-adaptation-2026-12-28.md)
- 既有数据库原生能力调研：[db-native-multitenancy-2026-11-21.md](../spec-tenant-model-2026-11-17/db-native-multitenancy-2026-11-21.md)
- 既有头部平台研究：[industry-research-platform-giants-2026-11-21.md](../spec-tenant-model-2026-11-17/industry-research-platform-giants-2026-11-21.md)
- 原 spec SSOT 原则：[spec-tenant-model-2026-11-17/spec.md §3.8.1](../spec-tenant-model-2026-11-17/spec.md)（本 spec §3.10 继承并扩展到 PG 对象）
