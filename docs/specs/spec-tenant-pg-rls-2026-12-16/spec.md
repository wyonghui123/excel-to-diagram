# Spec：PostgreSQL + RLS FORCE 迁移与租户护栏收敛（路线 B）

> 状态：草案（Phase 0 已执行；Phase 1 代码主体已落地 + 本地 PG 17.5 真实实例验证；G1 三套核心测试 PG/SQLite 双后端已全绿；已细化多 DB 兼容方案（ADR R7/R8、§3.11–§3.13）；Phase 1.5 P0 双后端基础设施已落地 + 本地 PG 空库 dry-run/备份恢复演练取证通过，G1.5 待评审；业务层 `sqlite3.connect` 清零归 Phase 2/4；2026-12-28 补充 DB 中性化与新增测试合规契约（§3.10 #17–#23、§3.11.2、§3.12.1）；Phase 2+ 未开始）
> 日期：2026-12-16
> 更新：2026-12-28
> 范围：从「SQLite + 应用层三层防线」升级为「PostgreSQL + RLS FORCE 主防线」，含分期计划、门禁、角色模型、测试与运维要求。
> 关联文档：
> - [租户模型与多租户隔离方案（原 spec）](../spec-tenant-model-2026-11-17/spec.md)
> - [数据库原生多租户能力调研](../spec-tenant-model-2026-11-17/db-native-multitenancy-2026-11-21.md)
> - [头部平台多租户架构研究（第三轮）](../spec-tenant-model-2026-11-17/industry-research-platform-giants-2026-11-21.md)
> - [头部产品与一手资料补充研究（本轮）](./research-head-products-2026-12-16.md)（证据附录，**不是决策真源**）
> - [多 DB 兼容方案研究（SQLite + PostgreSQL 过渡期）](./research-multi-db-compat-2026-12-16.md)（证据附录，**不是决策真源**；结论落在 R7/R8 与 §3.11–§3.13）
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
| 13 | 运行时 DB 后端选择与连接串 | **声明真源** `meta/core/db_backends.py`（Phase 1.5 新建：`Backend` 名称枚举、运行时 `DB_BACKEND` 与连接串环境变量名及优先级、非法值集合）；运行期**取值**来自环境变量/拓扑（`DB_BACKEND`、`PG_DSN`；SQLite 用文件路径），不是第二份声明 | `app_builder.py`、`server.py`、`health-check.sh`、`backup_db.py`、`recover_db.py`、`service_manager doctor` | 缺失/非法值启动 fail-fast；健康检查与测试断言实际 backend 与声明一致；全仓只 import 契约常量（禁止硬编码后端字面量或环境变量名，CI 扫描） |
| 14 | 部署实例与 DB 归属 | `tools/config/deploy_topology.yaml`（Phase 1.5 新增 `backend` / `database` / `dsn_env` 字段，每实例唯一声明；字段取值枚举由 #13/#16 校验） | 部署脚本、`build-deploy-package.ps1`/`.sh`、`sync-integration-db.ps1`、备份/巡检脚本 | 拓扑校验脚本拒绝缺字段/不自洽/未注册 backend；`deploy_topology` 消费方只读该文件 |
| 15 | 测试后端与兼容开关 | **声明真源** `meta/core/db_backends.py`（Phase 1.5 新建：测试命名空间 `TEST_DB_BACKEND`/`PG_TEST_DSN`、DSN 守卫规则、`PG_TEST_COMPAT` 及兼容对象清单、SQLite-only 跳过登记）；`scripts/test_entry.py` 只做 `--db` 参数解析与消费，不另存常量；profile 默认值引用 #9 不重复定义 | `meta/tests/pg_test_support.py`、`conftest.py`、CI job 矩阵 | 契约单测断言支持后端集合/非法值 fail-fast；`--db=pg` 无/非法 DSN 直接退出不回落；`PG_TEST_DSN` 库名必须 `*_test`；`--failed` 清单按 backend 分文件；profile 默认值强制写入；`PG_TEST_COMPAT=0` 关闭兼容对象用于 strict 门禁 |
| 16 | 多后端契约与能力矩阵（后端清单 / 隔离能力 / 方言规则 / 模块白名单） | `meta/core/db_backends.py`（Phase 1.5 新建）：`BACKEND_PROFILES`（状态 `supported`/`experimental`/`retired`、env 默认值、测试隔离形态、能力声明）、`DIALECT_DIFFS`（方言翻译差异有界清单）、`BACKEND_SPECIFIC_MODULE_ALLOWLIST`、`TEST_COMPAT_OBJECTS` | adapter 工厂、schema/RLS 生成器、`test_entry.py`、`pg_test_support.py`、运维/部署脚本分派、§3.11 规则 | 能力矩阵契约测试：每个 `supported` 后端必须声明并满足必备能力（隔离/事务/迁移/备份/健康检查/测试隔离）；每条 `DIALECT_DIFFS` 必须映射 ≥1 条双后端测试（`test_dialect_compat_matrix.py`）；`PG_TEST_COMPAT=0` 下 `TEST_COMPAT_OBJECTS` 必须为空安装；新增后端未注册即启动/测试报错 |
| 17 | 后端接入组件绑定（adapter / 测试 provider / 结构生成 / 迁移钩子 / 种子 / readiness / CI 镜像） | `meta/core/db_backends.py::BackendSpec`（由 `BACKEND_PROFILES` 扩展，每后端唯一声明上述组件字段） | `create_runtime_data_source`、`test_db_support`/`conftest`、`schema_generator`、`migration_policy`/`migration_runner`、seed loader、`test_entry.py`、CI workflow | 契约测试遍历注册表：未知/未注册后端 fail-fast；`create_runtime_data_source` 禁止 `else→sqlite`；缺任一必填组件即失败 |
| 18 | 测试 provider 接口与一致性 | 目标路径 `meta/tests/db_provider_contract.py`（`TestProvider` Protocol/ABC + 共享一致性套件；`pg_test_provider.py` 仅作实现方） | `get_provider()` 按注册表取 provider（不再按模块名约定 import）；`test_entry.py`/`conftest.py` 消费 | provider 一致性套件对每个已注册测试后端全绿（隔离/seed 克隆独立/cleanup 幂等/禁直连驱动/失败路径）；接口缺方法即失败 |
| 19 | 迁移钩子必需集与可移植实现 | `meta/core/db_backends.py`（注册后端派生必需钩子集）+ `meta/core/migration_policy.py`（只消费派生结果，不手写 `migrate_pg` 字面量） | `migration_runner`、迁移守卫、CI 全新实例重建 job | 新迁移缺当前后端所需钩子即失败；全新实例从 YAML + 基线 + 迁移 + 种子可重建 |
| 20 | 结构生成类型映射与每后端生成物 | `meta/core/db_backends.py::BackendSpec.schema_type_map`（数据化）；对象模型仍为 #7 `meta/schemas/*.yaml` | `meta/core/schema_generator.py` → 每后端 `generated_schema_<backend>.sql` + `--check` | 生成器不含 `is_postgres` 式硬编码分支；每后端生成物漂移检查入 CI；类型映射未声明即失败 |
| 21 | 种子逻辑源与跨后端一致性 | 逻辑种子源（统一导出/DSL，路径实施时登记于本矩阵）+ `BackendSpec.seed_adapter`（每后端 loader） | `pg_reference_seed.json` 等为派生生成物；测试 session seed | 跨后端一致性校验：表集合/行数/关键列 checksum 对齐；生成器 `--check` 防漂移 |
| 22 | 新增测试双后端合规门禁（模式清单/豁免/登记/CI 执行） | `meta/core/db_backends.py`（模式清单、豁免登记、`TEST_READY_FILES`、`SQLITE_ONLY_TESTS`）+ `scripts/lint_tests.py`（执行）+ `.github/workflows/lint.yml`/`tests.yml`（CI 执行） | 测试模板 `meta/tests/_templates/test_file_template.py.tpl`、pre-commit、DoD | CI changed/full lint 必须启用 `--sqlite-patterns`；`ALLOW_SQLITE_SYNTAX` 必须带原因/owner/移除阶段并登记；`SQLITE_ONLY_*`、豁免文件数、`TEST_COMPAT_OBJECTS` 只降不升；新增/修改测试文件必须在全部 supported 测试后端实际运行通过（登记仅作元数据） |
| 23 | 方言名称归一与能力判断 | `meta/core/db_backends.py::normalize_dialect`（或 `Dialect` 枚举/能力对象，实施时登记） | `sql_adapters.py`、`tenant_sql_guard.py`、运维/测试脚本 | 新增 `dialect ==/in '...'` 字面量分支即失败（`BACKEND_SPECIFIC_MODULE_ALLOWLIST` 除外）；能力判断使用 `BackendProfile.capabilities` 而非后端名 |

> 2026-12-28 增补 #17–#23：来源为 [retro §8](./retro-test-suite-pg-adaptation-2026-12-28.md) 的 DB 中性化与新增测试合规缺口盘点；对应强制条款见 §3.11.2 / §3.12.1。

**落地约束**
- `generated_schema.sql` 只负责表/索引/约束/序列；`generated_rls.sql` 只负责角色/授权/RLS/策略；同一事实不得两处输出（如 owner/`GRANT` 只出现在后者）。
- 2026-12-28 增补 #17–#23 的单一事实约束：组件字段/路径/状态枚举/清单取值只在 #17–#23 指向的真源声明；§3.11.2 / §3.12.1 只声明要求与验收并按编号引用，不复制清单；复盘/计划/CI 只引用或消费注册表/生成物，不另存第二份后端清单。
- 数量类门禁不写死：G3 覆盖率按运行时 `TENANT_SCOPED_TABLES` 计算并报告实际值，不比较固定数字。
- 表级属性扩展（白名单、豁免理由）只在 `tenancy.py` 声明，禁止在 YAML 或生成器模板另存一份。
- 实施期新增任何生成物/白名单前先补本矩阵一行并指定漂移守卫；矩阵本身是设计约束，不替代代码真源。

### 3.11 多 DB 兼容策略（R7）

> 证据附录：[research-multi-db-compat-2026-12-16.md](./research-multi-db-compat-2026-12-16.md)（方案族 A–G 对比与本仓库适配评估）；本节只写**决策与落地规则**。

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
2. `Adapter`：实现 `SQLDataSource` 接口（连接/事务/游标语义、占位符、introspection、DDL 自增/冲突语义、类型归一、锁/上下文注入）；新后端的方言翻译项必须登记 `DIALECT_DIFFS`。
3. `Capability` 声明：以能力位显式声明而非隐式假定——租户隔离机制（`rls`/`schema`/`row_filter_app_only`/无）、平台默认行只读支持、事务/保存点语义、advisory/单实例锁、迁移与 DDL 生成、备份恢复、健康巡检、测试隔离。`supported` 后端必须满足必备能力位；缺任一能力只能保持 `experimental`（仅开发/测试，不可生产）。
4. 结构生成：`meta/schemas/*.yaml` 对象模型 → 每后端一份生成物与漂移检查（PG = `generated_schema_pg.sql` + `generated_rls.sql`；新后端须提供自己的 DDL 生成器与 `--check`，不得复用 PG 的 RLS 产物）。
5. 安全隔离方案：该后端自己的租户隔离策略与越权测试矩阵；**无行级安全能力的后端不得 `supported`**（不能以应用层谓词冒充 L3 主防线）。
6. 运维闭环：启动链路、迁移门禁、备份/恢复演练、`doctor`/健康检查、发布流水线、`deploy_topology.yaml` 字段取值与 CI service 全部具备该后端分派；测试矩阵（含 strict 模式）通过后才可从 `experimental` 升 `supported`。

**明确不做/不承诺**：多引擎同时为生产真源；以 ORM/SQLAlchemy 作为通用兼容层；跨引擎透明事务/复制；为新后端放宽 PG 的 RLS/角色红线。**评估结论**：新增方言的「配置与适配接入」有统一契约可循（成本可控部分）；新增后端的「生产级支持」= 隔离安全设计 + DDL 生成 + 运维脚本 + 测试/CI，量级接近本轮 Phase 1–3 的子集，须走评审立项。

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
| 8 | 跳过与兼容白名单 | `--db=pg` 跳过 `_prepare_shared_db`，仅白名单套件可跑；11 项 SQLite-only skip | 非 PG 就绪套件在 `--db=pg` 下显式报错/标注 `pg_unsupported`（禁止静默跳过造成假绿）；SQLite-only skip 逐项登记原因与移除阶段 |
| 9 | CI | `tests.yml` 仅 SQLite；`schema-check.yml` 仅校验 `generated_schema.sql`；`psycopg2-binary` 在 `requirements.txt` 被注释 | `tests.yml` 增加 `postgres:17` service job 跑核心租户套件（并保留 SQLite 回归）；`schema-check.yml` 增加 `generated_schema_pg.sql` 漂移检查、`pg_readiness_report.py --check`（Phase 3 起再加 `generated_rls.sql`）；依赖启用 `psycopg2-binary`（test/prod 分列） |
| 10 | 成本与形态 | 每用例建/删 schema，G1 实测可接受 | 套件扩大后评估每 worker 模板库（克隆 database）或事务回滚复用；Phase 4 默认 PG 时记录全量套件时长基线并设回归阈值 |

#### 3.12.1 新增测试自然合规门禁（2026-12-28 补充）

> 目标：新写的测试默认在全部 supported 测试后端通过，不依赖作者记忆与 pre-commit 自觉。事实真源见 §3.10 #22；与 §3.12 表格同等强制；模式清单/豁免/登记取值以真源为准，本节不另存清单；盘点证据见 [retro §8](./retro-test-suite-pg-adaptation-2026-12-28.md)。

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
| 11 | SQLite 退役 | 运维/同步/备份脚本与 SQLite-only 分支长期并存 | Phase 5 归档退役 SQLite 专用脚本与分支；SQLite 只读回滚快照保留期明确；退役前运维脚本按后端分派统一收口（公共 helper，不在各脚本散落 `if backend`） |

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
14. 中心化跳过清单迁移到 pytest marker 的节奏与兼容期：是否保留 `db_backends.py` 生成清单作为过渡、过渡期多长。
15. 方言感知 SQL lint（sqlglot/sqlfluff）是否作为阻塞门禁、覆盖范围（仅新增/修改测试或含服务层 SQL）与目标方言集合。
16. 是否将容器化/Testcontainers 类 DB 供给作为无预装 PG 开发者的默认形态（与便携 PG 并存的策略）。

---

## 9. 参考

- 根因分析与本轮补充：[research-head-products-2026-12-16.md](./research-head-products-2026-12-16.md)
- 多 DB 兼容方案研究（A–G 方案族与适配评估）：[research-multi-db-compat-2026-12-16.md](./research-multi-db-compat-2026-12-16.md)
- 全量测试套件 PG 适配改造清单：[plan-full-suite-pg-adaptation-2026-12-18.md](./plan-full-suite-pg-adaptation-2026-12-18.md)
- 测试套件 PG 适配复盘（含 §8 DB 中性化与新增测试合规补充）：[retro-test-suite-pg-adaptation-2026-12-28.md](./retro-test-suite-pg-adaptation-2026-12-28.md)
- 既有数据库原生能力调研：[db-native-multitenancy-2026-11-21.md](../spec-tenant-model-2026-11-17/db-native-multitenancy-2026-11-21.md)
- 既有头部平台研究：[industry-research-platform-giants-2026-11-21.md](../spec-tenant-model-2026-11-17/industry-research-platform-giants-2026-11-21.md)
- 原 spec SSOT 原则：[spec-tenant-model-2026-11-17/spec.md §3.8.1](../spec-tenant-model-2026-11-17/spec.md)（本 spec §3.10 继承并扩展到 PG 对象）
