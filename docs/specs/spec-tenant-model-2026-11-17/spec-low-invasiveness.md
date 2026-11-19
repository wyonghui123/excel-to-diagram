# 租户隔离低侵入方案 Spec（补充）

> 状态：草案，待评审（2026-11-18）
> 关联：`spec.md` §6.5、`tasks.md` T2.4 / T3、`industry-research.md`
> 目标：在不回滚已完成隔离的前提下，把 raw SQL 的逐条手工谓词收敛到**唯一数据入口**，让业务代码恢复“只写意图查询”。

---

## 1. 背景与问题

现状（P2 已完成）：

| 访问路径 | 收口方式 | 业务侵入 |
|---|---|---|
| 结构化读写（BO/registry） | `TenantIsolationInterceptor` | 零改 |
| 写入（含服务直写） | `SQLDataSource.insert` 自动补 `tenant_id` | 零改 |
| raw 读/写 SQL | 每处手工 `apply_tenant_scope` / `tenant_condition` | **高**：调用点逐个改、join 需前缀、易漏 |

用户质疑“侵入性太强”。二次行业研究结论：

- Salesforce：SOQL/Apex **不写 OrgID**，平台内核访问 `MT_Data` 时统一注入；只有外部数据虚拟化、迁移、集成需显式处理。
- Oracle Fusion：隔离在 schema/PDB + VPD，业务 SQL 不改；**新自定义对象必须显式注册**安全策略。
- ServiceNow：基表内置 `sys_domain`，系统查询自动按域过滤；自定义表需手加列；跨域用 `queryNoDomain()` 显式 bypass。
- 框架层（Hibernate `@TenantId`、EF Core Global Query Filter、MyBatis-Plus `TenantLineInnerInterceptor`、Rails `default_scope`）：均在**查询生成/改写层**统一注入，raw SQL 是共同盲区，需要显式逃逸口。

**结论**：头部零侵入的前提是“业务代码不直接生成 SQL”。本项目是单体 + 手写 SQL，缺少这层“平台”。本方案的目标就是补上它，而不是继续逐条改。

---

## 2. 目标与非目标

### 2.1 目标

1. raw SQL 租户过滤下沉到 `SQLDataSource` 执行入口，业务调用点不再手写谓词。
2. 无租户上下文时 **fail-closed**（拒绝），不再静默默认租户 1。
3. bypass 集中、显式、可审计（`system_scope(reason=...)` / `bypass_tenant=True`）。
4. 现有 `apply_tenant_scope` 保留为“显式兜底/第二道防线”，但不再是新增代码的默认做法。
5. 影子模式可灰度：先只观察不改写，验证等价后再强制。

### 2.2 非目标

- 不引入 per-tenant DB / schema（Silo 仍只保留 `resolve_tenant_db()` 缝）。
- 不替换 SQLite，不依赖数据库 RLS/VPD。
- 不自动改写 DDL、迁移、PRAGMA、跨库 ATTACH。
- 不改变权限模型（租户过滤与 DataPermission 仍是 AND 关系）。

---

## 3. 目标架构

```
请求/任务入口
  └─ tenant_scope(tenant_id)            # 唯一上下文来源（ContextVar → g → session）
       ├─ BO 读写 → TenantIsolationInterceptor        （已实现）
       ├─ 写入    → SQLDataSource.insert              （已实现）
       └─ raw SQL → SQLiteAdapter.execute / query
                        └─ TenantSqlRewriter（新增）
                             ├─ 解析（sqlglot, SQLite 方言）
                             ├─ 表分类（TENANT_SCOPED / PLATFORM / EXEMPT）
                             ├─ 注入 tenant_id = ?（含 join 别名 / 子查询 / CTE）
                             └─ bypass / 未解析 → 按模式放行、告警或拒绝
```

新增模块：`meta/core/tenant_sql_rewriter.py`

```python
class TenantSqlRewriter:
    def rewrite(self, sql: str, params: Sequence[Any]) -> tuple[str, list]:
        """返回注入租户谓词后的 SQL 与参数；无法安全改写时抛 TenantRewriteError。"""

class TenantRewriteError(RuntimeError):
    """SQL 无法解析、含未登记表、或多语句等不可安全改写场景。"""

class TenantContextMissingError(RuntimeError):
    """enforce 模式下缺少租户上下文。"""
```

开关（环境变量，集中读取）：

| 值 | 行为 |
|---|---|
| `off` | 完全关闭，行为同今天 |
| `shadow`（默认灰度值） | 只计算并记录“将要执行的 SQL/参数差异”，执行原 SQL |
| `enforce` | 实际执行改写后的 SQL；上下文缺失时抛错 |

---

## 4. SQL 改写规则（契约）

### 4.1 注入位置

- `SELECT`：每个 `FROM`/`JOIN` 的租户表，在对应 `WHERE`/`ON` 中追加 `<alias>.tenant_id = ?`；无 WHERE 则新建。
- `UPDATE` / `DELETE`：目标表追加 `<table>.tenant_id = ?`。
- `INSERT ... VALUES`：目标为租户表且列集无 `tenant_id` 时，补列与 `current_tenant_id()`。
- `INSERT ... SELECT`：源表按 SELECT 规则注入；目标表补列；无法判定则 `TenantRewriteError`。
- 谓词参数统一**追加到参数列表末尾**，顺序 = 表出现顺序。
- 已显式包含该表 `tenant_id` 条件时跳过，避免重复。

### 4.2 表与别名

- 表名/别名一律显式限定，禁止裸 `tenant_id` 造成歧义。
- 子查询、CTE（`WITH`）、`UNION` 的每个分支独立处理。
- 动态表名（`_get_table_name` 结果）在拼接后仍需经改写器；未登记表 → `TenantRewriteError`（分类测试已保证全覆盖）。

### 4.3 平台/豁免表

`PLATFORM_TABLES`、`EXEMPT_TABLES` 不注入；若 SQL 同时引用租户表与平台表，只注入租户表。

### 4.4 必须 bypass 的场景（白名单）

| 场景 | 方式 |
|---|---|
| 登录/认证（租户未确定） | `system_scope(reason='auth')` |
| 迁移/DDL/PRAGMA | 迁移执行器内部 + `bypass_tenant=True` |
| 平台运维 / 跨租户报表 | `system_scope(reason=...)`，审计日志记录租户 0 与操作者 |
| 后台 job / cron | 逐租户 `tenant_scope` 循环（对标 ServiceNow Domain Iterator） |
| 健康检查 / 元数据探测 | `bypass_tenant=True`，只允许只读 |

禁止在业务 API 中直接使用 bypass；CI 静态检查扫描 `bypass_tenant=True` 的出现位置。

### 4.5 失败策略

| 情况 | shadow | enforce |
|---|---|---|
| SQL 解析失败 | 原样执行 + warning | `TenantRewriteError` |
| 未登记表 | 原样执行 + warning | `TenantRewriteError` |
| 多语句 | 原样执行 + warning | `TenantRewriteError` |
| 无租户上下文 | 用默认 1 + warning | `TenantContextMissingError` |

兼容说明：最小测试库/旧库无 `tenant_id` 列时沿用 `has_tenant_column` 探针跳过（仅测试与迁移期）；生产 enforce 模式下探针缺失视为错误。

### 4.6 性能与缓存（二次确认）

sqlglot 官方 parse benchmark（CPython）：`short` ≈ 0.257ms、`tpch` ≈ 2.99ms、`deep_arithmetic` ≈ 7.9ms、`large_in` ≈ 0.44s；`sqlglot[c]`（mypyc）约为 1/3。结论：**改写开销经常高于 SQLite 查询本身，热路径必须缓存**。

策略：

1. 缓存**改写后的 SQL 文本**，不缓存 AST（AST 每次使用需 copy，反而更慢）。
2. 缓存 key = 原始 SQL 原文（不做空白归一化，避免等价性风险）；租户值参数化后改写结果与租户无关，命中率高。
3. 快路径：先用轻量正则提取 `FROM/JOIN/INTO/UPDATE/DELETE FROM` 后的表名；若无 `TENANT_SCOPED_TABLES`，直接返回原 SQL 并缓存 identity，不进入解析器。
4. LRU 上限 4096 条；单条 SQL > 20KB → enforce 拒绝、shadow 告警（防 `large_in`/超大 union 拖垮）。
5. 指标：缓存命中率、rewrite p50/p95/p99、parse 失败率、被拒绝 SQL 数。
6. 上线门槛：命中级 p99 < 0.5ms 且命中率 ≥ 90%；不达标则评估“每租户独立 DB（Silo）”而非继续加缓存。

### 4.7 事务与执行语义

- 改写是**纯函数**：不打开连接、不执行任何 SQL，在 `BEGIN`/`SAVEPOINT`/`executemany` 之前完成；失败发生在 prepare 之前，事务状态不变，外层回滚逻辑照旧。
- shadow 模式的日志必须走 Python logging / 独立文件，**禁止写入同一 DB 连接**，否则会污染当前事务。
- 一律参数化 `tenant_id = ?`，不内联租户值：共享连接/多线程安全，且不影响缓存命中。
- `executemany`：只改写一次；参数按行前置 `(tenant_id,)+row`，用生成器避免整表物化。
- `INSERT INTO t VALUES (?,?)` 无列名：先用 `PRAGMA table_info` 展开列名再补 `tenant_id`，禁止盲加值。
- 多语句：`parse_one` 对多语句返回 `exp.Block`，必须拒绝；`executescript` 会先隐式 COMMIT 且完全绕过入口，CI 禁用。
- `INSERT OR REPLACE` / UPSERT：唯一索引必须含 `tenant_id`（T1.2 已迁移）；迁移测试作为启用前置，否则跨租户覆盖。
- `lastrowid` 不变；`executemany.rowcount` 为累计值，改写层不做修正。
- **错误不可吞没**：`TenantEnforcementError` 继承 `BaseException`，避免现有大量 `except Exception` 把越权/改写失败静默转成 `None`/空集；同时在 CI 扫描“`except Exception` 内调用 `execute`”的位置。
- DDL / PRAGMA / ATTACH / VACUUM：白名单 bypass，不进入改写器。
- 定位说明：本方案是**减少人为遗漏的工程手段**，不是数据库级安全边界；未走唯一入口的裸连接仍靠 lint + 越权测试兜底。

### 4.8 接入点与代码现状核对（2026-11-18）

| 事实 | 影响 | 结论 |
|---|---|---|
| `SQLiteAdapter.execute`（[sql_adapters.py:799](../../../meta/core/sql_adapters.py)）先 `_classify_operation` 再分派读池/写队列 | 改写若放在分派后，读池重试会重复解析 | 改写放在**分派前一次完成** |
| 读池重试循环用 `except Exception` 捕获 I/O 错误 | 改写错误若在循环内抛出会被当 I/O 重试 | 改写前置；`TenantEnforcementError` 继承 `BaseException` 不被该循环捕获 |
| `query()`（:1068）直接委托 `execute()` | — | 一个 hook 同时覆盖 query/execute |
| `SQLDataSource.insert` 已自动补 `tenant_id` | 改写器若再加列会重复 | 改写器检测列集已有 `tenant_id` 即跳过 |
| `executescript` 仅出现在迁移与测试 | 隐式 COMMIT、绕过入口 | 迁移/测试白名单，生产代码 CI 禁用 |
| MySQL/PostgreSQL adapter 各有独立 `execute` | 只挂 SQLite 会留下旁路 | 短期在基类加模板方法，三个 adapter 统一调用（当前仅 SQLite 启用） |
| 存在直接 `conn.cursor().execute()` 的服务/脚本 | 绕过唯一入口 | 上线前做一次清单；生产路径全部改走 `ds.execute/query`，其余列白名单 |

> 性能与事务影响的结论：改写本身是纯 Python 文本处理，**不改变 SQLite 的 BEGIN/SAVEPOINT/连接池路由**；主要成本是解析，靠“快路径 + 改写文本 LRU”消化。真正需要工程投入的是**入口覆盖率**（4.8 清单），而不是事务语义。

---

## 5. 实施阶段

### P0 — PoC 与影子模式

- 引入 `sqlglot`（纯 Python，SQLite 方言），新增 `tenant_sql_rewriter.py`。
- 在 `SQLiteAdapter.execute/query` 前挂 `shadow`，记录 diff 日志。
- 用现有 `test_tenant_isolation.py` + 各服务测试跑全量，统计解析失败率与差异。
- 验收：`shadow` 下全部测试通过；解析失败率 < 1%，且每条失败都有明确原因。

### P1 — 读路径 enforce

- 打开 `enforce` 仅对 `SELECT`，改为执行改写后 SQL。
- 补齐 join/子查询/CTE/UNION 用例；`apply_tenant_scope` 仍保留（改写器检测到 `tenant_id` 即跳过，无双重过滤）。
- 验收：双租户越权矩阵全绿；`test_tenant_raw_sql_guard.py` 基线不再作为主要防线。

### P2 — 写路径与脏数据

- `UPDATE`/`DELETE` enforce；`INSERT` 走既有 `insert` 收口。
- 增加“跨租户 UPDATE/DELETE 影响行数=0”断言。
- 验收：跨租户写测试全绿；审计日志可追溯 bypass。

### P3 — 清理手工谓词

- 将各服务中的 `_scope()` / `tenant_condition()` 调用逐批删除，仅保留：
  - join 场景确实需要前缀且改写器未覆盖的少数位置；
  - 显式 bypass 的系统路径。
- 更新 `tasks.md` T2.4 口径：raw SQL 基线从“手工覆盖数”改为“改写器覆盖率 + bypass 清单”。

### P4 — 可选：数据库层

若未来迁移 PostgreSQL：在 P1 规则不变的前提下增加 RLS 策略作为第二道防线（`FORCE ROW LEVEL SECURITY`、非 owner 应用角色、`SET LOCAL app.tenant`）。

---

## 6. 测试矩阵

| 类别 | 用例 |
|---|---|
| 上下文 | 缺失拒绝；嵌套 `tenant_scope` 还原；异步线程传递 |
| 改写 | 单表 SELECT、join 别名、子查询、CTE、UNION、`INSERT SELECT`、动态表名 |
| 表分类 | 平台表不注入；混合 join 只注入租户表；未登记表拒绝 |
| 参数 | 参数顺序与占位符数量一致；已有 `tenant_id` 不重复注入 |
| 越权 | 双租户读写删、跨租户聚合、跨租户 join |
| bypass | 白名单生效；业务代码使用 bypass 被静态检查拦截 |
| 兼容 | 最小测试库无列时跳过；`off` 模式行为与今天一致 |
| 性能 | 命中缓存 p99 < 0.5ms；命中率 ≥ 90%；LRU 上限淘汰正确；大 SQL 拒绝 |
| 事务 | 改写抛错时无部分写入；SAVEPOINT 嵌套正常；`executemany` 参数逐行前置；`lastrowid`/`rowcount` 不变 |
| 吞错 | `except Exception` 不能吞掉 `TenantEnforcementError`（用真实服务写一条越权 SQL 验证） |
| 多语句 | `executescript` 与多语句 SQL 被拒绝；DDL/PRAGMA 走白名单 |

---

## 7. 风险与回滚

| 风险 | 缓解 |
|---|---|
| SQL 解析器覆盖不足 | shadow 先跑；失败即显式报错，不静默放行 |
| 改写后语义变化（如 OR 优先级） | 谓词以 AND 包裹整体条件；快照对比 SQL |
| 参数顺序错乱 | 统一“按表出现顺序追加”，单测覆盖 |
| 性能下降 | 改写文本 LRU（4096）+ 表名快路径；命中率与 p99 监控；不达标切 Silo |
| 错误被吞 | `TenantEnforcementError` 继承 `BaseException`；CI 扫描 `except Exception` 内 execute |
| 事务污染 | shadow 只写 Python 日志；改写是纯函数；错误在 prepare 前抛出 |
| 唯一键缺失 | 启用前跑迁移测试，确认唯一索引首列为 `tenant_id` |
| 误伤平台/登录路径 | bypass 白名单 + 审计；enforce 分读/写两阶段 |
| 回滚 | 环境变量切回 `off`，无需改代码；手工 `_scope` 在 P3 前保留 |

---

## 8. 与现有 Spec 的修订关系

- 修订 `spec.md` §6.5 第 3 条：raw 读 SQL 从“逐条 `apply_tenant_scope`”改为“唯一执行入口统一改写，helper 仅作兜底”。
- 修订同节“为何不在 DB 层全自动”：保留 SQLite 无 RLS 的结论，但补充“应用层 SQL 改写器”是行业在无 DB 策略时的等价做法（Salesforce/ServiceNow/MyBatis-Plus 同构）。
- `tasks.md` T2.4 的“未整改”清单在 P3 完成后关闭。

---

## 9. 任务清单（待排期）

- [ ] T5.1 引入 `sqlglot`，新增 `TenantSqlRewriter` 与单测（不改主链路）
- [ ] T5.2 `SQLiteAdapter.execute/query/executemany` 挂 `shadow`，采集差异、失败率、命中率与 p99
- [ ] T5.3 读路径 `enforce`，补齐 join/CTE/UNION/RETURNING 用例
- [ ] T5.4 写路径 `enforce`，跨租户影响行数断言；校验复合唯一索引
- [ ] T5.5 上下文 fail-closed，`system_scope` 白名单与审计
- [ ] T5.6 分批删除服务层手工 `_scope`，更新基线口径
- [ ] T5.7 文档同步：`spec.md` §6.5、`tasks.md`、`ARCHITECTURE_V3.md`
- [ ] T5.8 真实 SQL 语料基准：命中率、p50/p95/p99、失败率；不达标输出 Silo 评估
