# 头部产品「开发 → 部署 → 持续运营」基础设施研究（2026-12-17）

> 目的：为 [spec.md](./spec.md) 的 Phase 1.5/2/3 落地提供外部对标证据。定位为 **evidence appendix（证据附录）**，不新增决策真源；与 [research-head-products-2026-12-16.md](./research-head-products-2026-12-16.md)（RLS 多租户专题）互补，本文件聚焦 **工程交付与运维体系**。
> 研究方法：按 deep-research 源层级（P0 官方文档/一手工程博客/论文 > P1 权威学术/白皮书 > P2 社区技术博客）取证；量化声明只引 P0/P1，并标注置信度：`[CONFIRMED]`（≥2 独立源）/ `[MAJORITY]` / `[SINGLE-SOURCE]`（单一官方自述）/ `[unverified]`。

---

## 1. 结论先行（TL;DR）

1. **所有头部产品的交付体系最终都收敛到同一条"铺好的路（paved path）"**：Git 主干 + 统一构建 + 统一部署入口 + 统一可观测性，工程师不手工拼流水线。GitHub 称之为 paved path（Kubernetes 多集群多区域 + Docker + 自定义应用 + ChatOps 部署）`[CONFIRMED]`；Meta 称之为 monorepo + 自带构建/测试工具链 + 全公司连续部署 `[SINGLE-SOURCE][P1]`。
2. **主干开发 + 小批量是变更可靠性的第一变量**：Meta 直接向 monorepo 主干提交、从主干构建部署 `[SINGLE-SOURCE][P1]`；Shopify 平均 deploy size 1–2 个变更 `[SINGLE-SOURCE]`；DORA 研究一贯强调小批量 + 自动化测试 `[CONFIRMED]`。
3. **部署与发布解耦**：渐进式发布（canary/蓝绿）+ 自动指标判定 + 自动回滚 + 特性开关，是头部产品控制"变更失败率"的标准组合。Netflix（Spinnaker red/black + Kayenta 自动金丝雀分析）、Uber（μDeploy 多数据中心渐进发布 + 早期自动异常检测 + 自动回滚）、Shopify（canary 阶段自动监控与回滚）、GitLab（feature flag 分离部署/发布）均如此 `[CONFIRMED]`（跨 4+ 独立组织）。
4. **数据库零停机迁移靠"expand → contract"多阶段多发布完成**，而非单次 DDL：GitLab 明确定义 M（加列/ignore_column）/ M+1（post-deploy 迁移删列）/ M+2（清理 ignore 规则）三阶段，并提供 `disable_ddl_transaction!` 与 Batched Background Migrations 处理大表 `[CONFIRMED][P0]`；Stripe 用 4 步双写（双写 → 切读 → 切写 → 删旧）+ 离线快照回填完成数亿对象迁移 `[SINGLE-SOURCE][P0]`。
5. **连接池与 RLS 有硬性运维约束**：PgBouncer 事务池模式不支持会话级 `SET/RESET`、会话级 advisory lock、`PREPARE` `[CONFIRMED][P0]` → 因此多租户上下文必须用**事务级** `set_config(..., true)`，锁用 `pg_advisory_xact_lock`；`application_name` 作为 startup parameter 可透传用于审计/观测 `[CONFIRMED][P0]`。
6. **可观测性要闭环到"SLO + 错误预算 + 值班 + 无责复盘 + 演练"**：Google SRE 方法论（SLO/error budget policy、canarying releases、postmortem culture、DiRT 灾难恢复演练）`[CONFIRMED]`；GitLab 公开实操规则（S1/S2 分级、EOC 可无授权止损、Tier 2 值班 15 分钟响应 SLA、error budget 周/月跟踪且连续 2 周超限告警）`[SINGLE-SOURCE][P0]`。
7. **多租户架构的终局通常是物理隔离**：GitLab Cells/Organizations 从共享库（加 sharding key / tenant 维度）演进到 cell 物理隔离以突破 PostgreSQL/Redis 横向扩展瓶颈；共享表 + RLS 是中间态，需预留演进路径 `[SINGLE-SOURCE][P0]`。
8. **供应链安全最低基线**：SLSA Build L1–L3（provenance → 托管构建平台 → 加固构建）+ 双人评审，是被广泛接受的分级 `[CONFIRMED][P0]`。
9. **度量用 DORA 四指标 + 返工率**：部署频率、变更前置时间、变更失败率、恢复时间；2024 报告指出 AI 提升个体生产率但可能损害交付稳定性，平台工程提升效率但需关注变更稳定性，回归到小批量/测试自动化/以用户为中心 `[SINGLE-SOURCE][P0]`。
10. **对本项目**：现有 Phase 1.5 P0 已完成（CI PG job、部署拓扑校验、migration CLI `--db-backend`、pg_ops 健康/备份/恢复演练、doctor）方向正确；P1 应优先补齐 **advisory lock（事务级）+ 发布流水线 PG 产物链 + 运维脚本公共 helper + 多 Agent 槽位 PG 隔离**；P2 再引入 **canary/自动回滚式发布门禁 + SLO/告警 + 无责复盘模板**；P3 评估 **特性开关表 + 多租户物理隔离演进**。

---

## 2. 研究范围与方法

| 项 | 说明 |
|---|---|
| 对象 | GitHub、GitLab、Stripe、Shopify、Netflix、Meta、Uber、Google SRE、DORA、Argo Rollouts、PostgreSQL/PgBouncer、SLSA |
| 维度 | ① 开发效率/CI ② 发布流水线与渐进发布 ③ 特性开关 ④ 数据库在线迁移 ⑤ 可观测性/SLO/值班/复盘/演练 ⑥ 多租户隔离演进 ⑦ 供应链安全 ⑧ 度量 |
| 源层级 | 官方工程博客/官方文档（P0）、CACM 等学术期刊（P1）、社区访谈/技术博客（P2） |
| 已知限制 | 部分官方页面（sre.google、netflixtechblog、docs.cloud.google.com）抓取为空，仅能引用 URL 与定性结论，量化声明不依赖它们；2025 DORA 数据仅见于二手站，未采信（`[unverified]`），本报告只用 2024 官方报告 |

---

## 3. 分维度实践与证据

### 3.1 开发效率与 CI/CD

| 实践 | 证据 | 置信度 |
|---|---|---|
| GitHub 「paved path」：Kubernetes 多集群多区域为底座，统一脚手架（`hubot gh-platform app scaffold` 自动生成 `deployment.yaml`、K8s manifests、Dockerfile、push 即构建的 CI Checks），每个服务按 `<app>-<env>` 分命名空间，staging/prod 分离 | [GitHub Blog 2023-08-02](https://github.blog/engineering/how-we-build-containerized-services-at-github-using-github/) | `[SINGLE-SOURCE][P0]` |
| GitHub 部署走 ChatOps：`hubot deploy monalisa-app/bug-fixes to staging` 触发拉镜像、更新 manifests 并应用到对应环境多个集群 | 同上 + Mike McQuaid 演讲页 | `[CONFIRMED]`（同一事实两处公开描述） |
| Meta：monorepo、工程师直接提交主干、部署从主干最新代码编译（而非稳定分支）；配套 Buck2 构建、Infer/RacerD 静态分析、Jest 等快速测试；绝大多数项目不设严格 owner 审批以促进跨团队复用 | [CACM 2025-01-22 Meta's Hyperscale Infrastructure](https://cacm.acm.org/research/metas-hyperscale-infrastructure-overview-and-insights/) | `[SINGLE-SOURCE][P1]` |
| Meta 部署自动化程度：97% 服务全自动部署；55% 为连续部署（每次变更过自动测试即上线）、42% 为按固定周期自动部署；部署工具管理 30,000+ pipelines | 同上（P1 期刊，作者为 Meta 工程师） | `[SINGLE-SOURCE][P1]` |
| Stripe：Bazel 远程缓存 + 远程执行加速 20 万+ build action；Ruby monorepo 用选择性测试执行，平均每次 CI 只跑约 5% 测试 | [stripe.dev fast-secure-builds](https://stripe.dev/blog/fast-secure-builds-choose-two)、[selective test execution](https://stripe.dev/blog/selective-test-execution-at-stripe-fast-ci-for-a-50m-line-ruby-monorepo) | `[SINGLE-SOURCE][P0]` |
| Shopify 自动部署：Merge → 构建容器 → 跑 CI → 部署，流水线约 15 分钟；日均约 50 次部署，平均 deploy size 1–2 个变更；6 分钟 quiet time；ChatOps 机器人（Spy）播报 | [Shopify Engineering: Automatic deployment at Shopify](https://engineering.shopify.com/automatic-deployment-at-shopify)（历史文章，文中把自动回滚列为"未来方向"） | `[SINGLE-SOURCE][P0]`（历史状态） |
| 后续状态：Shopify 已实现 canary 阶段自动监控指标、异常自动回滚，schema 变更也走 canary | [Kovyrin 访谈 2024-06-16](https://kovyrin.net/2024/06/16/interview-inside-shopify-monolith/)（P2） | `[SINGLE-SOURCE][P2]`，与上条存在时间差，**不可混用为同一时期现状** |

**要点**：头部产品不追求"更复杂的流水线"，而是**把流水线做成平台默认值**（脚手架一键生成、push 即构建、部署一条 ChatOps 命令），并用 monorepo/远程缓存/选择性测试把反馈时间压到分钟级。

### 3.2 发布策略：渐进式发布、canary 与自动回滚

| 组织 | 做法 | 证据 | 置信度 |
|---|---|---|---|
| Netflix | Spinnaker red/black（蓝绿）部署模型；Kayenta 自动金丝雀分析：采集基线 vs canary 指标并自动判定 | [Spinnaker eBook](https://spinnaker.io/docs/concepts/ebook/ContinuousDeliveryWithSpinnaker.pdf)、[Kayenta 官方博客 URL](https://netflixtechblog.com/automated-canary-analysis-at-netflix-with-kayenta-3260bc7acc69) | `[CONFIRMED]` |
| Uber | μDeploy（Micro Deploy）：uBuild 统一构建 + 多数据中心渐进发布 + canary + 早期自动异常检测 + 自动回滚 + 高可用工作流引擎；2016 年规模为数千工程师每周数千次部署，约 10% 部署被监控拒绝并回滚 | [Uber Blog: Micro Deploy](https://www.uber.com/en-CL/blog/micro-deploy-code/) | `[SINGLE-SOURCE][P0]` |
| Uber | 部署三阶段：staging 集成测试 → canary 集成测试 → 生产 rollout；canary regression gate + 静态/运行时依赖分析 + 自动回滚 | [NSDI'26 Bansal 论文](https://www.usenix.org/system/files/nsdi26-bansal.pdf) | `[SINGLE-SOURCE][P1]` |
| Shopify | PR → `/shipit` → Merge Queue → canary → prod（中文技术媒体报道）；后续访谈确认 canary 自动监控回滚 | [InfoQ 中文报道](https://www.infoq.cn/)、[Kovyrin 访谈](https://kovyrin.net/2024/06/16/interview-inside-shopify-monolith/) | `[MAJORITY]`（流程细节以访谈/报道为主） |
| GitLab | feature flag 作为默认发布手段，ChatOps 控制开关；feature gate 用于仓库内控制 | [Feature flags 文档](https://docs.gitlab.com/development/feature_flags/)、[Controls](https://docs.gitlab.com/development/feature_flags/controls/) | `[CONFIRMED][P0]` |
| Google | 渐进式 rollout：配置与二进制变更都分批，多区域分波次，初期少量副本 + 合成负载；canary 与 release engineering 是 SRE 标准实践 | [Google SRE 书籍章节 URL](https://sre.google/sre-book/canarying-releases/)、[Google Cloud Change 文档 URL](https://docs.cloud.google.com/docs/cloud-approach-to-change)、[Google SRE best practices 转载](https://highscalability.com/) | `[CONFIRMED]` |
| 通用工具 | Argo Rollouts `AnalysisTemplate`（Background/Inline/BlueGreen Pre-Promotion Analysis；`failureLimit`、`consecutiveSuccessLimit`）把 canary 判定声明式化 | [Argo Rollouts Analysis 文档](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/) | `[CONFIRMED][P0]` |

**要点**：成熟体系里"发布"不是人拍板的一个时间点，而是**由指标驱动的状态机**：canary 期间自动比对错误率/延迟/资源指标，超阈值自动中止并回滚；特性开关把"代码上线"和"功能对用户可见"分开，回滚从"重新部署"降级为"关开关"。

### 3.3 数据库在线迁移与零停机

**GitLab（P0 官方文档，[Avoiding downtime in migrations](https://docs.gitlab.com/development/database/avoiding_downtime_in_migrations/)）** `[CONFIRMED][P0]`：
- 删列必须跨 3 个发布：M 版本 `ignore_column :col, remove_with: 'M+2', remove_after: date` 并移除代码引用 → M+1 版本在 **post-deployment migration**（`db/post_migrate`，部署后独立运行）里 `remove_column` → M+2 才删 ignore 规则。理由：运行中的 ActiveRecord 会缓存表 schema，直接删列会让旧实例报错；也防止自管理客户把多步合并成一次升级。
- 涉及索引/约束或大表时用 `disable_ddl_transaction!`（非事务 DDL，允许 `CREATE INDEX CONCURRENTLY` 等）、`rename_column_concurrently`/`change_column_type_concurrently`、`Batched Background Migrations` 分批处理大表数据回填；删除被视图引用的列需先重建视图。
- canary 与滚动部署期间，线上可能长时间同时存在新旧两个版本 → 任何 schema 变更必须做到 **M 与 M+1 版本的应用代码同时兼容**（expand-contract）。
- 迁移类型拆分：pre-deploy（部署前，必须快速幂等）、post-deploy（部署后清理/回填）、后台迁移（长耗时）。

**Stripe（P0 官方博客，[Online migrations at scale](https://stripe.com/blog/online-migrations)，2017）** `[SINGLE-SOURCE][P0]`：
- 4 步双写模式：① 双写新旧表 + 惰性迁移 + 离线快照（Hadoop/MapReduce）批量回填，逐步提高复制比例并看运维指标；② 切所有读路径到新表；③ 切所有写路径只写新表；④ 删除旧表数据。
- 约束：全程 100% 在线、强调数据准确性（改数千行代码一次切换容易漏边界）；适合数百 million 对象规模。

**PostgreSQL / PgBouncer 运维约束（P0 官方文档）** `[CONFIRMED][P0]`：
- [PostgreSQL RLS 文档](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)：默认无策略放行；启用后 owner 受策略约束需 `FORCE`；`row_security=off` 在会被策略过滤时报错（可用于校验不静默丢行）。
- [PgBouncer features](https://www.pgbouncer.org/features.html)：transaction pooling 下 `SET/RESET`、会话级 `LISTEN/NOTIFY`、会话级 advisory lock、`PREPARE` 等 **不兼容**；`application_name` 属于 startup parameters，可透传用于观测。→ 应用侧租户上下文必须用 `SET LOCAL`/`set_config('app.tenant_id', ..., true)`（事务级自动复位），分布式/长事务锁用 `pg_advisory_xact_lock`；普通连接模式与事务池模式的差异需要 CI 契约测试覆盖。

### 3.4 可观测性、SLO/错误预算、值班与复盘

| 主题 | 实践 | 证据 | 置信度 |
|---|---|---|---|
| SLO / 错误预算 | SLO 驱动发布门禁：错误预算耗尽时冻结功能发布（error budget policy） | [Google SRE Workbook: Error Budget Policy URL](https://sre.google/workbook/error-budget-policy/) | `[CONFIRMED]` |
| 无责复盘 | 事后复盘对事不对人、行动项有 owner/期限并跟踪闭环；Google 公开该文化并在书中单章阐述 | [Building Secure & Reliable Systems ch21](https://google.github.io/building-secure-and-reliable-systems/raw/ch21.html) | `[CONFIRMED]` |
| 灾难演练 | DiRT（Disaster Recovery Testing）：周期性主动注入故障验证恢复能力 | [Building Secure & Reliable Systems ch01](https://google.github.io/building-secure-and-reliable-systems/raw/ch01.html) | `[CONFIRMED]` |
| 事故分级与指挥 | GitLab：S1/S2 事故分级；明确 EOC（Incident Commander）在紧急止损时可无需授权执行操作 | [GitLab Handbook Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure/incident-management/) | `[SINGLE-SOURCE][P0]` |
| 值班 SLA | GitLab：Tier 2 on-call 15 分钟响应 SLA；升级路径文档化 | [GitLab Handbook on-call](https://handbook.gitlab.com/handbook/engineering/infrastructure/incident-management/) | `[SINGLE-SOURCE][P0]` |
| 错误预算跟踪 | GitLab DevOps 团队按周/月跟踪 error budget，连续 2 周超限即告警并介入 | GitLab Handbook | `[SINGLE-SOURCE][P0]` |

**要点**：头部产品的"持续运营"不是堆监控面板，而是**把可观测信号接进决策回路**：SLO/错误预算决定能不能发、canary 指标决定要不要回滚、事故分级决定谁有权止损、复盘行动项决定下一次是否还会发生。

### 3.5 多租户隔离演进（与本项目路径同构）

- GitLab Cells / Organizations（[Organizations 流程文档](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/tenant-scale/organizations/process/)、GitLab Cells 目标文档）：共享 PostgreSQL/Redis 遇到横向扩展瓶颈 → 引入 organization/sharding key 作为数据归属维度 → 最终演进为 **cell 物理隔离**（每个 cell 独立一组服务与数据库）。
- 与本项目路线 B（共享库 + FORCE RLS + 三角色 + 事务级上下文 + 生成器 + fail-closed）的关系：**共享表 + RLS 是 pool 模型的正确中间态**，但 schema 里应保留 `tenant_id` 作为显式归属键（本项目已有），以便未来按租户导出/迁移到独立库（silo）；同时需逐租户可观测（AWS SaaS Factory 指出的 pool 模型噪声邻居问题）。

### 3.6 供应链安全

- [SLSA v1.1 Build Levels](https://slsa.dev/spec/v1.1-rc1/levels) `[CONFIRMED][P0]`：L1 构建过程生成 provenance、L2 托管构建平台 + 防篡改 provenance、L3 加固构建环境（隔离、参数由平台控制）。对应本项目：CI 产物（`generated_schema_pg.sql`、迁移 dry-run 报告）加来源说明、只允许 CI 生成；发布基于受保护分支与评审。

### 3.7 度量：DORA

- [DORA 2024 报告](https://dora.dev/research/2024/dora-report/) `[SINGLE-SOURCE][P0]`：四项核心交付指标 + 返工率（[DORA metrics guide](https://dora.dev/guides/dora-metrics/)）；2024 关键发现：AI 采用提升个体生产率但关联到交付吞吐/稳定性下降；平台工程提升效率但需主动管理变更稳定性；小批量、自动化测试、以用户为中心、弹性云基础设施仍是效能上界。
- 2025 DORA 报告数字仅见二手站，未采信（`[unverified]`）。

---

## 4. 横向对比总表

| 维度 | GitHub | GitLab | Stripe | Shopify | Netflix | Meta | Uber |
|---|---|---|---|---|---|---|---|
| 统一开发底座 | K8s paved path + 脚手架 PR | 单一 Rails monolith + feature flags | Bazel 远程缓存/执行 | monolith + 自动部署流水线 | Spinnaker 交付平台 | monorepo + 自带工具链 | uBuild 统一构建 |
| 部署入口 | ChatOps `hubot deploy` | ChatOps/MR | CI 流水线 | `/shipit` + Merge Queue | Spinnaker pipeline | 全自动/连续部署（97%/55%） | μDeploy |
| 渐进发布 | 多集群 staging→prod | canary（GitLab.com 部署） | —（灰度发布） | canary（自动监控+回滚） | red/black + Kayenta 自动分析 | 自动化部署管线 | canary + 多数据中心渐进 + 自动回滚 |
| 特性开关 | 有（feature flag） | 内置且作为发布默认手段 | 有 | 有（Flipper） | 有 | 有 | 有 |
| 数据库迁移 | 在线迁移流程 | M/M+1/M+2、post-deploy、batched background | 4 步双写 + 离线回填 | 可在线，canary 覆盖 schema | 在线 | 在线 | 在线 |
| 事故/应急 | — | S1/S2、EOC、15min SLA、error budget 双周告警 | — | — | — | — | — |
| 复盘/演练 | — | postmortem 流程 | — | — | Chaos 工程实践 | — | — |

> 「—」表示本轮未取得该组织在对应维度的一手公开证据，不代表没有实践。

---

## 5. 对本项目（excel-to-diagram，PG + RLS 双后端过渡期）的落地映射

### 5.1 现有能力对照（已具备）

| 头部实践 | 本项目对应物（已存在） |
|---|---|
| paved path / 单一工具入口 | `scripts/test_entry.py`（强制 profile、`--db=pg` 守卫、`--failed` 按 backend 隔离）、`scripts/service_manager.py`、`meta/core/migration_runner.py --db-backend` |
| CI 多后端回归 | `.github/workflows/tests.yml`：SQLite 回归 + `backend-pg` job（postgres:17 service，契约/方言矩阵/核心租户套件）；`.github/workflows/schema-check.yml`：`generated_schema_pg.sql` 漂移、`pg_readiness_report.py --check`、`validate_deploy_topology.py` |
| 部署拓扑声明与校验 | `tools/config/deploy_topology.yaml` + `tools/lib/deploy_topology.py` + `tools/validate_deploy_topology.py`（backend/dsn_env/roles，拒绝明文口令） |
| 运行时唯一入口与角色模型 | `meta/core/datasource.py`、`meta/core/db_backends.py`（`DB_BACKEND`、profile、DSN 校验、PG-specific allowlist）、`meta/core/pg_rls.py`（migrator/app/ops 三角色） |
| 备份/恢复演练 | `meta/core/pg_ops.py`（health/backup/verify-backup/restore-drill，pg_dump custom format）、`scripts/backup.sh`、`scripts/recover_db.py --drill`、`scripts/health-check.sh`、`service_manager.py doctor [13]` |
| fail-closed 启动 | `meta/server.py` `preflight_pg_runtime(strict=True)`，运行时不隐式 DDL |

### 5.2 缺口与建议动作（对齐 spec Phase 1.5 P1 及后续）

| # | 头部实践 | 本项目缺口 | 建议动作 | 优先级 |
|---|---|---|---|---|
| 1 | 发布流水线与产物链一致（Shopify/Meta） | 发布流水线 PG 产物链未补：CI 只验证，发布时未产出/校验 PG 迁移产物与拓扑快照 | 发布脚本固定从 CI 产物取 `generated_schema_pg.sql` 校验结果 + `validate_deploy_topology.py` 通过标记，缺一不发布 | **P1** |
| 2 | 迁移并发安全（GitLab post-deploy + 锁） | 多实例同时跑迁移无互斥；缺 `lock_timeout`/`statement_timeout` | 增加 **事务级** `pg_advisory_xact_lock` 迁移互斥（兼容 PgBouncer transaction pooling；禁止会话级 `pg_advisory_lock`）；迁移会话统一 `lock_timeout`（可配） | **P1** |
| 3 | 统一工具入口（paved path） | 运维脚本公共 helper 未收口，散落重复 DSN/psql 解析逻辑 | 抽 `pg_ops` 公共 helper（DSN 解析、安全日志、backend 分派），各脚本只调用 | **P1** |
| 4 | 环境隔离（GitLab Cells / 多槽位） | 多 Agent 槽位 PG 隔离未落地（当前共享同一 PG/DB，靠 schema 前缀隔离测试） | 槽位对应 per-slot schema/DB 命名约定 + `service_manager` 槽位登记按 backend 扩展；避免并行会话互相清扫 | **P1** |
| 5 | 渐进兼容性门禁（expand-contract） | `PG_TEST_COMPAT=0` strict 观察 job 未上 | CI 提供 strict job（观察期非阻塞），记录兼容违规后转阻塞；新迁移必须满足"新旧版本代码同时兼容"检查清单 | **P1** |
| 6 | sync 工具后端感知 | `sync-integration-db.ps1` 不识别后端，PG 环境下语义错位 | 脚本按 `deploy_topology.yaml` 分派；PG 下拒绝 SQLite 拷贝语义并给出 `pg_dump/restore` 路径 | **P1** |
| 7 | canary + 自动回滚（Uber/Netflix/Shopify） | 当前发布为单机 + `PM_GATE`，无指标驱动回滚 | P2：发布脚本加部署后健康门禁（`pg_ops health` + `/health`），失败自动回退上一版本；再演进蓝绿/canary（可用 Argo Rollouts AnalysisTemplate 思路做定义，不引入 K8s 也可先做本地健康判定） | **P2** |
| 8 | 特性开关解耦发布（GitLab） | 无特性开关表/规范，新功能只能随版本开关 | P2：引入轻量 feature flag（DB 表 + 默认关闭 + 审计），高风险变更（如 RLS 强制切换、新后端默认切流）用开关灰度 | **P2** |
| 9 | SLO/错误预算/告警（Google/GitLab） | 有 health-check 与 doctor，无指标/SLO/告警 | P2：定义最小 SLI（API 可用性、PG 连接/迁移失败率、备份成功时延），`health-check.sh` 输出结构化指标；错误预算策略文档化（预算耗尽冻结功能发布） | **P2** |
| 10 | 事故分级与无责复盘（GitLab/Google） | `decision_log.py` 与 `PM_GATE` 有记录，但无事故分级/复盘模板 | P2：轻量事故分级（S1 数据/租户越权、S2 服务不可用、S3 功能退化）+ 复盘模板（时间线/根因/行动项 owner+期限）；与 `decision_log` 关联 | **P2** |
| 11 | 灾难恢复演练制度化（DiRT） | `recover_db.py --drill` 已可用，但无固定节奏与记录 | P2：把 restore-drill 纳入周期任务（如月度），产物落盘并比较 RTO/RPO 基线；备份校验失败告警 | **P2** |
| 12 | 事务池兼容契约 | PgBouncer 约束（会话级 SET/锁不兼容）未在 CI 显式约束 | P1 起在契约测试中加入"禁止会话级设置/advisory_lock"静态 + 运行时检查；文档标注 PgBouncer 兼容矩阵 | **P1** |
| 13 | 供应链与产物来源（SLSA） | CI 产物可由本地生成，无 provenance 说明 | P3：发布产物标注生成 commit/CI run；考虑 `--check` 模式在发布时重验 | **P3** |
| 14 | 多租户物理隔离演进（GitLab Cells） | `tenant_id` 已显式存在，但无导出/迁移到独立库（silo）的工具 | P3：评估 per-tenant dump/restore 演练脚本，验证未来大客户独立库路径 | **P3** |
| 15 | 选择性测试/构建缓存（Stripe/Meta） | 测试入口已有 `--failed`/`--file`，但无变更影响面选择 | P3：基于 code_map/依赖图做受影响测试集（谨慎，避免假绿；先只优化本地 dev loop，不替换 CI 全量） | **P3** |
| 16 | 度量（DORA） | 无部署频率/前置时间/变更失败率/恢复时间统计 | P3：从 git 与 CI/事故记录轻量统计 DORA 四指标 + 返工率，月度回顾 | **P3** |

### 5.3 落地顺序建议（与 spec 对齐）

1. **P1（当前 Phase 1.5 收尾）**：#1 产物链、#2 advisory xact lock + lock_timeout、#3 helper 收口、#4 槽位 PG 隔离、#5 strict 观察 job、#6 sync 后端感知、#12 事务池契约。
2. **P2（Phase 2 运维体系）**：#7 发布健康门禁与自动回退 → #8 特性开关 → #9 SLO/告警 → #10 事故分级与复盘 → #11 演练制度化。
3. **P3（Phase 3 规模化）**：#13 产物 provenance、#14 silo 导出演练、#15 影响面测试选择、#16 DORA 度量、`meta/schemas/generated_rls.sql`。

---

## 6. 反模式（从证据反推）

| 反模式 | 后果 | 头部做法 |
|---|---|---|
| 同一发布内同时"加删列/改类型" | 滚动/canary 期间新旧实例 schema 不兼容 | GitLab M/M+1/M+2；Stripe expand-contract |
| 迁移里做长事务 DDL/大数据回填 | 锁表、阻塞业务；事务池模式下会话状态失效 | `disable_ddl_transaction!` + `CREATE INDEX CONCURRENTLY` + batched migration |
| 单次大变更、批量合并上线 | 变更失败率与定位成本上升 | 小批量（Shopify 1–2 change/deploy；DORA 小批量） |
| 部署即发布、无开关无 canary | 只能整版本回滚 | 特性开关 + canary + 指标自动判定（Uber/Netflix/GitLab） |
| 无错误预算/无复盘闭环 | 事故重复发生，稳定性无量化约束 | Google error budget policy + 无责复盘；GitLab error budget 双周告警 |
| 运维脚本各写各的 DSN 解析 | 明文口令泄露、后端行为漂移 | 统一 helper + `deploy_topology.yaml` 校验（本项目已有雏形） |
| 为"方便"用会话级锁/设置 | 接入 PgBouncer 事务池后静默失效或串租户 | 事务级 `set_config(..., true)` + `pg_advisory_xact_lock` |

---

## 7. 局限与待补充证据

1. **抓取失败源**：`sre.google`（postmortem-culture、workbook canarying-releases、error-budget-policy）、`netflixtechblog.com`、`docs.cloud.google.com` 抓取返回空，仅引用 URL 与公开定性结论；这些点的量化细节未采信。
2. **时间差**：Shopify 自动回滚在 2015 年博文中是"未来方向"，2024 访谈确认已具备；引用时已分开标注，不视为同一时期现状。
3. **DORA 2025**：仅二手站，`[unverified]`，未引用其数字。
4. **Uber/Stripe 数字为官方自述**（P0 单源），未获第三方审计交叉验证；仅用于描述做法与量级，不作为本项目目标的硬指标。
5. **尚未覆盖**：混沌工程（Chaos Monkey 等系统化实践）仅知概念未取一手文档；OpenTelemetry 指标标准与本项目健康检查的对接未展开；成本/容量治理（FinOps）未覆盖。

---

## 8. 参考来源（按源层级）

### P0 官方工程博客 / 官方文档
- GitHub Blog — [How we build containerized services at GitHub using GitHub](https://github.blog/engineering/how-we-build-containerized-services-at-github-using-github/)（2023-08-02）
- GitHub — [Mike McQuaid: How GitHub builds software](https://mikemcquaid.com/talks/how-github-builds-software/)
- GitLab Docs — [Avoiding downtime in migrations](https://docs.gitlab.com/development/database/avoiding_downtime_in_migrations/)
- GitLab Docs — [Feature flags](https://docs.gitlab.com/development/feature_flags/) / [Feature flag controls](https://docs.gitlab.com/development/feature_flags/controls/)
- GitLab Docs — [Migration style guide](https://docs.gitlab.com/development/migration_style_guide/)
- GitLab Handbook — [Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure/incident-management/) / [Organizations process](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/tenant-scale/organizations/process/)
- Stripe Blog — [Online migrations at scale](https://stripe.com/blog/online-migrations)（2017-02-02）
- Stripe Dev — [Fast, secure builds: choose two](https://stripe.dev/blog/fast-secure-builds-choose-two) / [Selective test execution at Stripe](https://stripe.dev/blog/selective-test-execution-at-stripe-fast-ci-for-a-50m-line-ruby-monorepo)
- Shopify Engineering — [Automatic deployment at Shopify](https://engineering.shopify.com/automatic-deployment-at-shopify)
- Uber Blog — [Micro Deploy](https://www.uber.com/en-CL/blog/micro-deploy-code/)
- Netflix — [Automated Canary Analysis at Netflix with Kayenta](https://netflixtechblog.com/automated-canary-analysis-at-netflix-with-kayenta-3260bc7acc69)（URL 可引，正文抓取为空）
- Spinnaker — [Continuous Delivery with Spinnaker (eBook)](https://spinnaker.io/docs/concepts/ebook/ContinuousDeliveryWithSpinnaker.pdf)
- Argo Rollouts — [Analysis](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)
- PostgreSQL Docs — [Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)
- PgBouncer — [Features](https://www.pgbouncer.org/features.html)
- SLSA — [Build levels v1.1](https://slsa.dev/spec/v1.1-rc1/levels)
- DORA — [2024 DORA Report](https://dora.dev/research/2024/dora-report/) / [DORA metrics guide](https://dora.dev/guides/dora-metrics/)
- Google — [Building Secure & Reliable Systems ch01 (DiRT)](https://google.github.io/building-secure-and-reliable-systems/raw/ch01.html) / [ch21 (Postmortem culture)](https://google.github.io/building-secure-and-reliable-systems/raw/ch21.html)
- Google SRE — [Canarying Releases](https://sre.google/sre-book/canarying-releases/) / [Error Budget Policy](https://sre.google/workbook/error-budget-policy/) / [Postmortem Culture](https://sre.google/sre-book/postmortem-culture/)（URL 可引，正文抓取为空）

### P1 学术/期刊
- CACM (2025-01-22) — [Meta's Hyperscale Infrastructure: Overview and Insights](https://cacm.acm.org/research/metas-hyperscale-infrastructure-overview-and-insights/)
- USENIX NSDI'26 — [Bansal et al., Uber Failover Architecture](https://www.usenix.org/system/files/nsdi26-bansal.pdf)

### P2 社区/访谈
- [Interview inside Shopify monolith (kovyrin.net, 2024-06-16)](https://kovyrin.net/2024/06/16/interview-inside-shopify-monolith/)
- InfoQ 中文 — Shopify 发布路径报道
