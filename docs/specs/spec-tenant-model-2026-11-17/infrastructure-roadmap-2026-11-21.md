# 租户隔离与多实例运维：基础设施建设路线图（2026-11）

> ⚠️ **本文件的条目排序已被 [architecture-rebaseline-2026-11-21.md](./architecture-rebaseline-2026-11-21.md) §4 取代**（2026-11-21 重新定基）；条目内容多数保留，位置与优先级变化见该文 §5。阅读顺序：先看定基文，再回本文件查条目细节。
> 版本：v1.0（2026-11-21）
> 定位：把 [industry-research-agent-era-2026-11-21.md](./industry-research-agent-era-2026-11-21.md) 的研究结论落成**可验收的工程能力清单**。
> 上游：[spec.md](./spec.md)（租户模型主结论）、[TODOS.md](../../TODOS.md)（P0 租户归属）、[tasks.md](./tasks.md)（T7 全量审计）。
> 设计层展开：[infrastructure-deep-design-2026-11-21.md](./infrastructure-deep-design-2026-11-21.md)（威胁模型、不变量、方案取舍、ADR）。
> 逐条目的行业对照：[infrastructure-items-industry-evidence-2026-11-21.md](./infrastructure-items-industry-evidence-2026-11-21.md)（A/B/C/D/E 每组条目 → 头部产品做法 → 照搬/调整/不适用；含 10 条待改项）。
> 原则：**先强制层、后拓扑；先门禁、后扩实例；每项必须有可测验收标准**。

---

## 0. 目标架构

```text
控制面（共享，单份）
  规则中心 / Schema 真源 / 迁移编排 / 实例清单 / 审计
        │
执行面（按会话隔离）
  agent 沙箱 / 工具凭据 / 默认只读通道
        │
数据面（按边界隔离，二选一按产品线）
  单实例 ERP：实例=客户，内部 org 过滤
  网络平台  ：实例内 tenant 行级隔离，企业档升级 dedicated
```

两条产品线共用同一份代码与 schema；差异只允许出现在**配置与部署**，不允许出现 per-instance 代码分支。

---

## 1. 能力地图：现状 → 目标 → 缺口

| # | 能力 | 现状（已核实） | 目标 | 缺口 | 优先级 |
|---|---|---|---|---|---|
| A1 | 写入归属强制 | `insert` / `batch_insert` 已在数据源层收口（[datasource.py](../../../meta/core/datasource.py#L190)、[sql_adapters.py](../../../meta/core/sql_adapters.py#L267)、[L631](../../../meta/core/sql_adapters.py#L631)）；回落探针已采集（A1a） | 写租户表必须显式携带租户；**无上下文 = 抛错或空集（不变量 I1）** | ✅ `TENANT_REQUIRE_CONTEXT=1` 即抛错（A1b 能力就绪，默认关，待探针清单为空再开）；显式 None 拒绝；探针失败已阻断 | P0 |
| A2 | 读取过滤 | [tenant_isolation_interceptor.py](../../../meta/core/interceptors/tenant_isolation_interceptor.py#L67) 改为 `is_tenant_scoped()` **反向默认**（平台/exempt 之外一律隔离，再用 `tenant_id` 列探针确认）；平台租户 0 直通；`find_by_id` 经 `execute` 执行，enforce 下会被注入谓词 | 所有读路径统一过滤，含 raw SQL | 非 crud 动作与直调数据源的盲区仍在；改写器已默认 shadow；动态表名无法识别 | P0 |
| A3 | 裸 SQL 守卫 / 改写 | 已有 [tenant_sql_rewriter.py](../../../meta/core/tenant_sql_rewriter.py#L1)（sqlglot AST + shadow 统计），`TENANT_SQL_REWRITE` **默认 shadow**（2026-11-21 由 off 改） | 执行入口统一改写，失败即拒绝 | **默认 off 本身就是缺陷**；已 shadow 起步，需设 enforce 到期日（30 天，逾期算 P0 缺陷）；`tools/tenant_enforce_gate.py` 已接入 CI（截止 2026-12-21）；多语句拒绝已有 | P0 |
| A4 | 视图 / 唯一键 / 索引 | 部分唯一键已带 tenant（T7.6）；✅ 2026-11-21：7 个视图全部透传 `tenant_id`（含 UNION 分支对齐、聚合视图 GROUP BY 含租户），`v_audit_all` 显式 `PLATFORM_VIEWS` | 生成器统一注入；视图必须暴露 tenant | 生成器强制未来视图：无 `tenant_id` 且无 `tenancy_gap_reason` 即失败；存量库需 `scripts/rebuild_tenant_views.py` 重建 | P1 |
| A5 | 缓存 / 导出 / 批量 / 异步 | 分散在各服务；异步链路缺少租户上下文 | 统一从 scope 对象取，禁止全局读取 | 无统一入口 | P1 |
| A6 | 数据库层兜底 | 无 RLS / 触发器 / 生成列；`resolve_tenant_db()` 当前恒返回主库（[tenancy.py](../../../meta/core/tenancy.py#L261)） | **弱等价**兜底（适配器 + 视图 + 生成列）；SQLite 无行级机制，**达不到 RLS 强度** | 底座能力缺失；迁 PG 三触发：①出现无法收口的裸 SQL 通道 ②同库混租 ③合规要求可证明隔离 | P2 |
| B1 | Schema 生成注入 | `tenancy: tenant` 已入 yaml；`sync_schema --check --against snapshot` 可校验单源 | DDL / 索引 / 唯一键 / 视图由声明统一生成 | 生成器尚未覆盖约束与视图 | P1 |
| B2 | 新表分类 | ✅ 2026-11-21：`tools/gen_tenant_tables.py` 从 schema 生成 `tenant_tables_generated.py`，手工清单只作存量并集；`is_tenant_scoped()` 改为**反向默认**（未登记 = 租户表） | 新 BO **建表 + 写 schema 即自动纳入**，无需登记代码 | 改写器仍用显式集合；`shared` 声明尚无首个案例 | P1 |
| B3 | 破坏性变更拦截 | 本次检查仅比对缺失/类型/CHECK；未拦截 DROP/ALTER | 迁移 lint：DROP / 收窄类型 / 去列需显式白名单 | 无 | P1 |
| C1 | 静态门禁（**辅助防线，非主力**） | 有 `tools/scan_ai_content.py`；CI 有 lint / schema-check / tests / docs-ci | 新增 SQL 缺租户谓词即失败 | 无租户专用规则；正则在 f-string 上误报；只能兜住可被正则识别的通道 | P1 |
| C2 | 新域脚手架 | 无统一脚手架 | 新服务自动生成 Scope 对象 + 两租户测试 | 无 | P1 |
| C3 | 两租户回归 | 有 [test_tenant_isolation.py](../../../meta/tests/test_tenant_isolation.py) | 每个新域强制含跨租户用例 | 未纳入 Definition of Done | P1 |
| D1 | 实例清单 | **未发现**（`service_manager` 管进程与端口，不是实例） | 实例 ID / 连接 / 版本 / 客户 / 产品线 / 备份策略 | 无 | P1 |
| D2 | 单制品与版本对账 | 有 schema 单源校验；无 build/实例版本对账 | 构建 hash + schema hash 对账 | 无 | P2 |
| D3 | 迁移编排 | 迁移脚本按版本号串行（v322–v327 连续）；服务启动执行 | 幂等 / 可重入 / 断点续跑 / **脚本 checksum + 显式 repair** / 逐实例 ledger 与失败隔离（证据文档编号 C3） | 仅单库，无 fan-out；台账只有版本号，脚本改动无法检测 | P1 |
| D4 | 漂移检测 | `sync_schema --check` 可发现漂移（本次即发现 1 处：`supplier_negotiations.award_outcome`） | 定时对账 + 告警 + 阻断发布；**范围含索引 / 视图 / 触发器 / 唯一键** | 无定时任务与告警 | P1 |
| D5 | 备份 / 恢复 | 有 `scripts/backup.sh`、`backup_db.py`、`backup.conf`、`backup-scheduler.sh` 与 `meta/backups/*.bak` | **验收 = 演练报告 + 实测 RPO/RTO**；没演练过的备份不算备份 | 无恢复演练与验收 | P1 |
| D6 | 凭据与防误连 | 未发现实例级凭据管理与连接前缀校验 | 每实例最小权限 + 误连即拒绝 | 无 | P2 |
| E1 | Agent 运维通道 | 当前无「默认只读 / plan-only / 审批」机制 | 部署与迁移默认 plan-only，apply 走审批 | 无 | P0 |
| E2 | 会话沙箱 | 有多 worktree 隔离（开发期），非执行沙箱 | 一会话一隔离执行环境 | 无 | P2 |
| E3 | 记忆 / 上下文隔离 | 未发现命名空间机制 | 按租户**物理分区**；禁用 metadata / 过滤式隔离 | 无 | P2 |
| E4 | 审计 | 未发现统一的「谁 / 哪实例 / 哪租户 / 改了什么」 | 全量操作审计 | 无 | P2 |

---

## 2. 分期计划

### 阶段 0：阻断类（先解当前 P0）

1. 修寻源 5 张表的租户归属，解除「读时派生」阻塞；
2. 消除 `current_tenant_id()` 的无上下文回落（强制开关已默认开启）；系统操作走显式 `system_scope(reason)` 并审计；
3. 移除业务表的 `tenant_id DEFAULT 1` 兜底（存量数据先回填）；显式 `tenant_id=None` 视为错误；
4. 静态门禁 v1：只覆盖**新增/修改的 SQL**，先拦无条件 `SELECT/UPDATE/DELETE`；
5. agent 的部署与迁移通道改为默认 plan-only。

**验收**：新增服务漏租户 → CI 失败；无上下文写入 → 报错；5 张表的两租户回归通过。

### 阶段 1：可运营

1. Schema 生成器注入：`tenancy` 声明 → 唯一键 / 索引 / 视图；
2. 服务脚手架：新域自动带 Scope 对象与两租户用例；
3. 迁移 lint：破坏性变更白名单；
4. 实例清单（哪怕当前只有 1 条记录）；
5. 备份恢复演练一次并留档。

**验收**：新域从建表到通过隔离测试无需人工补谓词；任一新迁移可被 lint 判定风险等级；恢复演练 RPO/RTO 有实测值。

### 阶段 2：规模化

1. 迁移 fan-out（同一迁移对全部实例执行，幂等、断点续跑）；
2. 版本 / schema hash 对账与漂移告警；
3. 缓存 / 导出 / 批量 / 异步上下文统一；
4. tenant 降为**产品线级开关**：核心 ERP 单实例 + org，网络平台形态才启用；
5. 实例级凭据与防误连。

**验收**：新增一个实例是全自动流程；漂移在发布前被阻断；两类产品线在同一制品上运行。

### 阶段 3：agent-native

1. 会话级执行沙箱；
2. 记忆 / 向量库按租户硬分区；
3. 工具调用策略即代码（默认拒绝，先 LOG_ONLY 再 enforce）；
4. 统一审计。

### 阶段 4：评估回迁

按研究文档 §8.3 的四个退出条件评估「补偿性 Silo → Pool」。

---

## 3. 需要拍板的五个决策

| # | 决策 | 建议 | 触发再评估的条件 |
|---|---|---|---|
| 1 | SQLite 还是 PostgreSQL | 暂不换底座，用「适配器 + 生成器 + 视图」达到 RLS 等价强制 | 需要跨实例聚合、并发写入成为瓶颈、或必须托管多实例时 |
| 2 | 上下文与强制语义 | 强制开关保持默认开启；移除无上下文回落；改写模式先 shadow 再 enforce | — |
| 3 | 裸 SQL 策略 | 存量登记 + 守卫；禁止新增无条件 SQL | 裸 SQL 数量降到基线以下后转「禁止」 |
| 4 | 单制品边界 | 只允许配置差异，禁止 schema/代码分支 | 出现第二个需要定制 schema 的客户时 |
| 5 | tenant 的层级 | 产品线级开关，不做平台全局默认 | 网络平台形态成为主营收时 |

---

## 4. 度量（先立基线，再谈改进）

- 无条件裸 SQL 数量（按模块；现有静态扫描口径）；
- 隔离缺陷数（每季度，含近似事故）；
- 门禁拦截率（被拦下的新增 SQL 占比）；
- 迁移成功率与漂移数；
- 新域从建表到「两租户回归通过」的 lead time；
- 备份恢复演练的实测 RPO / RTO。

---

## 5. 与现有任务的映射

| 路线图项 | 已有载体 |
|---|---|
| A1 / A3 | TODOS P0（寻源 5 表）、T7.1、T7.5 |
| A2 | `TenantIsolationInterceptor`、`tenant_sql_guard` |
| A4 | T7.6（唯一键） |
| C1 | TODOS G1（静态护栏） |
| C3 | `meta/tests/test_tenant_isolation.py` |
| D3 / D5 | `meta/migrations/*`、`scripts/backup*.sh` |
| D1 / D2 / D4 / D6 | **新增**（本路线图提出） |

---

## 6. 反模式（必须避免）

1. **只写文档、不设默认**：Lovable CVE 的教训是提醒无效，只有强制默认有效；
2. **先开第二实例、后建流水线**：运维债会先于收益出现；
3. **正则门禁误报后被关闭**：门禁必须 AST 级，且先只拦「新增」；
4. **把 tenant 当权限系统**：tenant 是数据边界，权限是另一条轴；
5. **缓存 / 记忆 / 向量库漏隔离**：MemLeak 已证明 metadata 软归属会泄漏；
6. **迁移在业务请求内同步执行**：迁移必须可重入且可中断。

---

## 7. 风险

- 阶段 0 的 enforce 默认开启会影响存量服务，需先完成一轮「上下文注入」排查；
- 去掉 `DEFAULT 1` 前必须回填存量数据，否则会出现 NOT NULL 失败；
- 门禁上线初期误报率决定它能否活下来，必须先只覆盖新增代码；
- 实例清单一旦建立，必须与部署流程绑定，否则会迅速失真。
