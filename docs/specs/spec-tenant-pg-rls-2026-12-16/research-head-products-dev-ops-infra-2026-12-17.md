# 头部产品「拓扑 → 部署架构 → 持续运营」基础设施研究（2026-12-17）

> 目的：为**本项目整体**的运维/部署/拓扑架构演进提供外部对标证据，而不只围绕 PostgreSQL。
> 定位为 **evidence appendix（证据附录）**，不新增决策真源；与 [research-head-products-2026-12-16.md](./research-head-products-2026-12-16.md)（RLS 多租户专题）及 [spec.md](./spec.md)（Phase 1.5 已落地）互补。
> 研究方法：按 deep-research 源层级取证（P0 官方文档/一手工程博客/论文 > P1 权威期刊/白皮书 > P2 社区访谈/博客）；量化声明只引 P0/P1，并标注置信度：`[CONFIRMED]`（≥2 独立源）/ `[MAJORITY]` / `[SINGLE-SOURCE]`（单一官方自述）/ `[unverified]`。
> 事实区分：第 5 章「本研究核实的事实」均来自仓库文件（带路径与行号）；第 6 章「建议」不是决策真源，落地需写回 spec/ADR。

---

## 1. 结论先行（TL;DR）

1. **头部产品的运维体系是「一条铺好的路（paved path）」**：Git 主干 + 统一构建 + 统一部署入口 + 统一可观测性 + 统一配置注入；工程师不手工拼流水线和路径。GitHub（K8s 多集群多区域 + 脚手架生成 manifests/Dockerfile + ChatOps 部署）`[CONFIRMED]`；Meta（monorepo + 自带工具链 + 97% 自动部署、55% 连续部署）`[SINGLE-SOURCE][P1]`；DORA 2024 明确指出平台工程（IDP/自助服务）是效能杠杆，但需同时管理变更稳定性 `[SINGLE-SOURCE][P0]`。
2. **拓扑上把「数据面」与「控制面」分开，并把环境与爆炸半径当真**：staging 与 production 物理/网络隔离、按环境独立数据与凭据；进一步用 bulkhead / cell-based architecture 限制故障影响范围（AWS Well-Architected REL10-BP04：cell 无共享状态、按分区键切分）`[CONFIRMED][P0]`。GitLab 把这一思路做到多租户终局（Organizations → Cells）`[SINGLE-SOURCE][P0]`。
3. **部署架构的核心是「构建一次、多处晋升（build once, deploy many）」**：产物不可变、带完整性清单（sha256 manifest）与来源证明（SLSA provenance），环境晋升只换配置不重打包；配置与代码分离（12-Factor Config：配置放环境变量/外部配置，不放代码库）`[CONFIRMED][P0]`；密钥必须有单一托管源（不接受明文硬编码/默认公式）。
4. **声明式 + 自动对账（GitOps）取代命令式手工部署**：OpenGitOps 四原则（声明式、版本化不可变、自动拉取、持续对账）`[CONFIRMED][P0]`；AWS 运维卓越支柱首条原则就是 "operations as code" `[CONFIRMED][P0]`。最小可行形态不一定要 K8s/Argo：一个从 `deploy_topology.yaml` 读取目标的幂等部署执行器 + 漂移检查（doctor/对账脚本）就能成立。
5. **渐进发布是变更可靠性的标准组合**：one-box（单个 box = 单服务/单容器/单 AZ/单 cell，先限流 + 监控再放量）→ canary → 滚动/全量；指标自动分析 + 自动回滚。AWS DevOps Guidance `[DL.ADS.3]`、AWS Builders' Library（gamma one-box → prod one-box ≤10% 流量 → rolling）、Kubernetes 默认 RollingUpdate（maxUnavailable/maxSurge 25%）、Azure AKS Blue-Green vs Canary 对比、Netflix Spinnaker/Kayenta、Uber μDeploy、Shopify canary、Argo Rollouts AnalysisTemplate（successCondition/failureLimit）均指向同一模式 `[CONFIRMED]`。
6. **部署与发布解耦**：feature flag 把「代码上线」与「功能可见」分开，回滚从重新部署降级为关开关（GitLab 以 feature flag 为默认发布手段）`[CONFIRMED][P0]`。
7. **数据层变更走 expand → contract 多阶段多发布**：GitLab M/M+1/M+2 + post-deploy migration + batched background migration `[CONFIRMED][P0]`；Stripe 4 步双写 + 离线回填 `[SINGLE-SOURCE][P0]`；PgBouncer 事务池不兼容会话级 `SET`/会话级 advisory lock/`PREPARE`，因此租户上下文与迁移锁必须是事务级（`set_config(..., true)`、`pg_advisory_xact_lock`）`[CONFIRMED][P0]`。
8. **持续运营 = 可观测三信号 + SLO/错误预算 + 告警找人 + 事故闭环**：OpenTelemetry 定义 Traces/Metrics/Logs/Baggage 三信号 `[CONFIRMED][P0]`；Google SRE 用 SLO/error budget 当发布门禁（预算耗尽冻结功能发布）、无责复盘、DiRT 灾难演练 `[CONFIRMED]`；GitLab 公开 S1/S2 分级、EOC 可无授权止损、值班响应 SLA、error budget 连续两周超限告警 `[SINGLE-SOURCE][P0]`。告警必须真的有人在收（本项目现状恰好是反例：告警计划任务被删未重建）。
9. **备份/恢复要按 RTO/RPO 分级设计并演练到期**：AWS DR 白皮书（Backup & Restore / Pilot Light / Warm Standby / 多站点；PITR 可做到分钟级，backup&restore 通常小时级）`[CONFIRMED][P0]`；没有演练的备份不算恢复能力（DiRT）`[CONFIRMED]`。
10. **供应链安全有公认分级与最低基线**：SLSA Build L1（生成 provenance）→ L2（托管构建 + 防篡改 provenance）→ L3（加固构建环境），配合受保护分支/评审；发布时按 SLSA verifying-artifacts 校验来源 `[CONFIRMED][P0]`。
11. **度量用 DORA 四指标 + 返工率**（部署频率、变更前置时间、变更失败率、恢复时间），小批量、自动化测试、以用户为中心仍是效能上界 `[SINGLE-SOURCE][P0]`。
12. **对本项目整体结论**：单点工具（CI 多后端、doctor、PG 产物校验、分阶段部署脚本）已相当丰富，但**缺的是"整体架构"本身**——拓扑配置未被部署执行器读取、staging/prod 同机同 IP、应用层（unified）不在拓扑模型里、发布产物无完整性清单且未接入 CI、发布/回滚门禁与覆盖范围不完整、监控告警停摆、备份/演练无闭环、多份文档与现网路径/端口大面积过期。→ **先止血一致性（Phase A），再做可靠发布（Phase B），再做可观测/SLO/演练闭环（Phase C），最后做环境隔离与多实例/高可用（Phase D）**（见 §6）。

---

## 2. 研究范围与方法

| 项 | 说明 |
|---|---|
| 对象 | GitHub、GitLab、Stripe、Shopify、Netflix、Meta、Uber、Google SRE、DORA、AWS Well-Architected、Kubernetes、Azure AKS、Argo Rollouts、OpenGitOps、OpenTelemetry、12-Factor、SLSA、OWASP、PostgreSQL/PgBouncer |
| 维度 | ① 拓扑与环境隔离 ② 开发效率/CI ③ 产物与供应链 ④ 配置与密钥 ⑤ 声明式部署/对账 ⑥ 渐进发布与回滚 ⑦ 数据变更 ⑧ 可观测性/SLO/告警/事故/演练/DR ⑨ 控制面可靠性 ⑩ 度量 |
| 源层级 | P0 官方文档/官方工程博客/官方规范（AWS、K8s、GitLab、Google、SLSA、OpenGitOps、OTel、12factor、Stripe、Uber、Shopify、GitHub、Argo）；P1 学术期刊（CACM、USENIX）；P2 社区访谈 |
| 已知限制 | 部分官方页面（sre.google、netflixtechblog、docs.cloud.google.com）抓取为空，仅引 URL 与公开定性结论；2025 DORA 数据仅二手站，未采信 `[unverified]`；本项目现状依据只读代码/文档盘点，未登录远程主机复测（除文档记录的事实外） |

---

## 3. 分维度实践与证据

### 3.1 拓扑模式：环境隔离、反代入口、bulkhead/cell

| 实践 | 证据 | 置信度 |
|---|---|---|
| 环境是真隔离：staging 与 prod 分离集群/命名空间/数据与凭据；每服务按 `<app>-<env>` 分区 | [GitHub Blog 2023-08-02](https://github.blog/engineering/how-we-build-containerized-services-at-github-using-github/) | `[SINGLE-SOURCE][P0]` |
| 限制爆炸半径：bulkhead / cell-based architecture，cell 内无共享状态、按分区键路由；先做小范围的金丝雀 box | [AWS Well-Architected REL10-BP04 Use bulkhead architectures](https://docs.aws.amazon.com/wellarchitected/2024-06-27/framework/rel_fault_isolation_use_bulkhead.html) | `[CONFIRMED][P0]` |
| 渐进发布中的「box」定义：单服务/单容器/单 AZ/单 cell；one-box 阶段先限流并监控，再扩大 | [AWS DevOps Guidance DL.ADS.3](https://docs.aws.amazon.com/id_id/wellarchitected/latest/devops-guidance/dl.ads.3-use-staggered-deployment-and-release-strategies.html)、[AWS Builders' Library: Automating safe, hands-off deployments](https://d1.awsstatic.com.rproxy.govskope.ca/onedam/marketing-channels/website/aws/en_US/product-categories/developer-tools/approved/pdfs/automating-safe-hands-off-deployments.pdf) | `[CONFIRMED][P0]` |
| 滚动更新是默认工作负载策略，`maxUnavailable`/`maxSurge` 默认 25%，保证最小可用副本 | [Kubernetes Managing Workloads](https://kubernetes.io/docs/concepts/workloads/management/) | `[CONFIRMED][P0]` |
| 多租户规模化的终局是物理隔离（Cells），共享库+RLS 是中间态 | [GitLab Organizations process](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/tenant-scale/organizations/process/) | `[SINGLE-SOURCE][P0]` |

**要点**：头部拓扑 = 明确分层（接入/反代 → 无状态应用多实例 → 异步任务 → 数据层 → 运维控制面）+ 环境级数据/凭据隔离 + 按 box 限制影响面。**控制面（部署/监控/日志/调度）必须与被管服务在配置上解耦，且可被独立观测其存活**——控制面自己挂了却无人知道是常见反模式。

### 3.2 开发效率与 CI（paved path）

| 实践 | 证据 | 置信度 |
|---|---|---|
| GitHub paved path：脚手架自动生成 `deployment.yaml`/K8s manifests/Dockerfile + push 即构建 CI | [GitHub Blog](https://github.blog/engineering/how-we-build-containerized-services-at-github-using-github/) | `[SINGLE-SOURCE][P0]` |
| GitHub ChatOps 部署：一条命令拉镜像、更新 manifests、应用到多集群 | 同上 + [Mike McQuaid talk](https://mikemcquaid.com/talks/how-github-builds-software/) | `[CONFIRMED]` |
| Meta：monorepo 主干提交、从主干最新代码构建部署；97% 全自动部署、55% 连续部署、42% 周期自动；30,000+ pipelines | [CACM 2025-01-22](https://cacm.acm.org/research/metas-hyperscale-infrastructure-overview-and-insights/) | `[SINGLE-SOURCE][P1]` |
| Stripe：Bazel 远程缓存/执行（20 万+ build action）；选择性测试平均只跑约 5% | [Stripe Dev fast-secure-builds](https://stripe.dev/blog/fast-secure-builds-choose-two)、[Selective test execution](https://stripe.dev/blog/selective-test-execution-at-stripe-fast-ci-for-a-50m-line-ruby-monorepo) | `[SINGLE-SOURCE][P0]` |
| Shopify：Merge → 构建 → CI → 部署约 15 分钟；日均约 50 次部署，平均 1–2 个变更/deploy；6 分钟 quiet time | [Shopify Engineering](https://engineering.shopify.com/automatic-deployment-at-shopify) | `[SINGLE-SOURCE][P0]`（历史状态） |
| 后续状态：Shopify canary 自动监控 + 异常回滚，schema 变更也走 canary | [Kovyrin 访谈 2024-06-16](https://kovyrin.net/2024/06/16/interview-inside-shopify-monolith/) | `[SINGLE-SOURCE][P2]` |
| DORA 2024：平台工程（IDP/自助能力）提升效能，但需主动管理变更稳定性；小批量/自动化测试/以用户为中心 | [DORA 2024 questions](https://www.dora.dev/research/2024/questions/)、[InfoQ 报道](https://www.infoq.com/news/2024/11/2024-dora-report/) | `[SINGLE-SOURCE][P0]` |

**要点**：CI 的职责不止"跑测试"：它还负责**产出唯一可信的构建产物与验证报告**，让发布只做晋升。当前很多团队 CI 只做验证，发布却本地重新打包——这是产物不一致的根源。

### 3.3 产物、供应链与配置密钥

| 实践 | 证据 | 置信度 |
|---|---|---|
| 产物完整性：不可变构建产物 + sha256/校验和清单 + 发布时重验；签名与来源（provenance） | [SLSA v1.2 Verifying artifacts](https://slsa.dev/spec/v1.2/verifying-artifacts) | `[CONFIRMED][P0]` |
| SLSA Build 等级：L1 provenance 存在 → L2 托管构建 + 防篡改 provenance → L3 加固构建环境；校验时核对 builder identity 与签名 | [SLSA v1.1 Build levels](https://slsa.dev/spec/v1.1-rc1/levels)、[SLSA v1.2 Verifying artifacts](https://slsa.dev/spec/v1.2/verifying-artifacts) | `[CONFIRMED][P0]` |
| 配置与代码分离：配置存环境变量（或外部托管配置），不写进代码/仓库 | [12-Factor App: Config](https://12factor.net/config) | `[CONFIRMED][P0]` |
| 声明式 + 版本化 + 自动拉取 + 持续对账（GitOps 四原则）；运维即代码（operations as code） | [OpenGitOps](https://opengitops.dev/)、[AWS Well-Architected OpEx PDF](https://docs.aws.amazon.com/pdfs/wellarchitected/latest/operational-excellence-pillar/wellarchitected-operational-excellence-pillar.pdf) | `[CONFIRMED][P0]` |
| 自动分析裁决：Argo Rollouts `AnalysisTemplate`（background/inline、successCondition、failureLimit、consecutiveSuccessLimit，Prometheus provider） | [Argo Rollouts Specification](https://argoproj.github.io/argo-rollouts/features/specification/)、[Analysis 文档](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/) | `[CONFIRMED][P0]` |
| Blue-Green vs Canary 的取舍（切换成本 vs 渐进暴露与自动判定） | [Azure AKS zero-downtime migration](https://learn.microsoft.com/en-us/azure/aks/zero-downtime-migration) | `[CONFIRMED][P0]` |

**要点**：发布安全性来自三件事同时成立——**产物可验证（trustworthy build）**、**配置与密钥有唯一来源且可审计**、**发布过程幂等且能对账漂移**。本地手工打包 + 明文 secret + 硬编码 host/path 会同时破坏这三条。

### 3.4 渐进发布、回滚与特性开关

| 组织 | 做法 | 证据 | 置信度 |
|---|---|---|---|
| Netflix | Spinnaker red/black（蓝绿）；Kayenta 自动金丝雀分析（基线 vs canary 指标自动判定） | [Spinnaker eBook](https://spinnaker.io/docs/concepts/ebook/ContinuousDeliveryWithSpinnaker.pdf)、[Kayenta 官方博客](https://netflixtechblog.com/automated-canary-analysis-at-netflix-with-kayenta-3260bc7acc69) | `[CONFIRMED]` |
| Uber | μDeploy：统一构建 + 多数据中心渐进 + canary + 自动异常检测 + 自动回滚；约 10% 部署被监控拒绝并回滚 | [Uber Blog: Micro Deploy](https://www.uber.com/en-CL/blog/micro-deploy-code/) | `[SINGLE-SOURCE][P0]` |
| Uber | 三阶段：staging → canary → prod rollout + 自动回滚 | [NSDI'26 Bansal](https://www.usenix.org/system/files/nsdi26-bansal.pdf) | `[SINGLE-SOURCE][P1]` |
| GitLab | feature flag 是默认发布手段，ChatOps 控制开关 | [GitLab Feature flags](https://docs.gitlab.com/development/feature_flags/)、[Controls](https://docs.gitlab.com/development/feature_flags/controls/) | `[CONFIRMED][P0]` |
| Google | 渐进式 rollout：配置与二进制分批、多区域分波次、初期少量副本 + 合成负载；canary 为 SRE 标准实践 | [Google SRE Canarying URL](https://sre.google/sre-book/canarying-releases/)、[Google Cloud approach to change URL](https://docs.cloud.google.com/docs/cloud-approach-to-change) | `[CONFIRMED]` |
| 通用工具 | canary/blue-green 由指标驱动状态机自动判定与中止 | [Argo Rollouts Analysis](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)、[OpenShift Argo Rollouts overview](https://docs.openshift.com/gitops/1.15/argo_rollouts/argo-rollouts-overview.html) | `[CONFIRMED][P0]` |

**要点**：**回滚必须是"完整且自动"的**：能从健康指标判定失败并回到上一稳定版本（含应用产物 + 配置 +（必要时）数据兼容），且门禁是 fail-closed（缺审批/缺备份/缺健康检查一律中止，而不是 WARN 放行）。同时「回滚范围」要明确覆盖：应用二进制/代码、前端 dist、DB 备份/schema 兼容、配置与拓扑版本——头部系统靠 expand-contract 保证回滚不需要回滚 DB。

### 3.5 数据层：在线迁移与运行约束（摘要）

- **GitLab（[Avoiding downtime in migrations](https://docs.gitlab.com/development/database/avoiding_downtime_in_migrations/)）** `[CONFIRMED][P0]`：删列跨 3 个发布（M：`ignore_column` + 去代码引用 → M+1：post-deploy migration 删列 → M+2：删 ignore）；大表/索引用 `disable_ddl_transaction!` + `CREATE INDEX CONCURRENTLY` + Batched Background Migrations；canary/滚动期间新旧代码必须同时兼容（expand-contract）；迁移拆成 pre-deploy（快且幂等）/ post-deploy / background。
- **Stripe（[Online migrations at scale](https://stripe.com/blog/online-migrations)）** `[SINGLE-SOURCE][P0]`：4 步双写（双写+离线快照回填 → 切读 → 切写 → 删旧）。
- **PostgreSQL / PgBouncer** `[CONFIRMED][P0]`：[RLS 文档](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)（owner 需 `FORCE`）；[PgBouncer Features](https://www.pgbouncer.org/features.html)（transaction pooling 不支持会话级 `SET/RESET`、会话级 advisory lock、`PREPARE`、会话级 `LISTEN/NOTIFY`；`application_name` 走 startup parameters 可透传）。→ 应用侧租户上下文用 `set_config(..., true)`/`SET LOCAL`，迁移互斥用 `pg_advisory_xact_lock`，迁移前设 `lock_timeout`/`statement_timeout`。

### 3.6 持续运维：可观测、告警、事故、演练、DR

| 主题 | 实践 | 证据 | 置信度 |
|---|---|---|---|
| 三信号 | OpenTelemetry 统一 Traces/Metrics/Logs（+Baggage）语义 | [OpenTelemetry Signals](https://opentelemetry.io/docs/concepts/signals/) | `[CONFIRMED][P0]` |
| SLO/错误预算 | 错误预算当发布门禁，预算耗尽冻结功能发布；多窗口 burn-rate 告警（Google SRE Workbook） | [Google SRE Error Budget Policy URL](https://sre.google/workbook/error-budget-policy/)、[The Evolution of SRE at Google](https://www.usenix.org/publications/loginonline/evolution-sre-google) | `[CONFIRMED]` |
| 告警原则 | 告警只报"用户可感知症状"，配 SLO burn rate 分页；告警通路本身要监控（避免"静默停摆"） | Google SRE 方法论（同上）；GitLab Incident Management（下） | `[CONFIRMED]` |
| 事故指挥 | S1/S2 分级；EOC 紧急止损可无需授权；值班响应 SLA（15 分钟）；升级路径文档化 | [GitLab Handbook Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure/incident-management/) | `[SINGLE-SOURCE][P0]` |
| 无责复盘 | 对事不对人；时间线/根因/行动项 owner+期限并跟踪闭环 | [Building Secure & Reliable Systems ch21](https://google.github.io/building-secure-and-reliable-systems/raw/ch21.html) | `[CONFIRMED]` |
| 灾难演练 | DiRT：周期性主动注入/模拟故障验证恢复与应急流程 | [Building Secure & Reliable Systems ch01](https://google.github.io/building-secure-and-reliable-systems/raw/ch01.html) | `[CONFIRMED]` |
| DR 分级 | RTO/RPO 明确；Backup&Restore（RPO 小时级、RTO≤24h 常见）→ Pilot Light → Warm Standby；PITR 可到分钟级 | [AWS DR whitepaper](https://docs.aws.amazon.com/en_us/wellarchitected/latest/reliability-pillar/rel_planning_for_recovery_disaster_recovery.html) | `[CONFIRMED][P0]` |
| 错误预算跟踪 | 按周/月跟踪，连续 2 周超限即告警并介入 | GitLab Handbook（同上） | `[SINGLE-SOURCE][P0]` |

**要点**：头部运维不是"面板越多越好"，而是**把信号接进决策回路并就位责任人**：SLO/预算决定能不能发，canary 指标决定是否自动回滚，事故分级决定谁有权止损，复盘行动项决定问题是否复发；**告警链路自身必须有存活校验**（否则会出现"监控配置存在但从不触发"的静默失明）。备份同理：**没有定期恢复演练与耗时记录的备份 = 未知状态**。

### 3.7 控制面可靠性与多 Agent 开发平台

- **控制面独立可观测**：部署器、监控、日志、调度器、自愈器本身需要被健康检查与告警覆盖（否则控制面挂掉时主服务仍"看起来正常"）。Google SRE 的"监控监控系统"与 DiRT 同源 `[CONFIRMED]`。
- **开发平台 paved road**：统一入口（脚手架/worktree 创建/端口与槽位注册/测试入口/部署入口），并把约束变成自动守卫而非口头规范（GitHub 脚手架、Meta 自带工具链、DORA 平台工程）`[CONFIRMED]`。
- **多 Agent/多任务隔离**：每个并行工作单元应有独立的代码工作树 + 独立端口 + 独立数据快照/命名空间，登记到统一注册表并可查询/回收——与 bulkhead 思想同构（AWS REL10-BP04）`[CONFIRMED][P0]`。

---

## 4. 横向对比总表

| 维度 | GitHub | GitLab | Stripe | Shopify | Netflix | Meta | Uber |
|---|---|---|---|---|---|---|---|
| 开发底座 | K8s paved path + 脚手架 | 单一 Rails monolith + feature flags | Bazel 远程缓存/执行 + 选择性测试 | monolith + 自动部署流水线 | Spinnaker 交付平台 | monorepo + 自带工具链 | uBuild 统一构建 |
| 部署入口 | ChatOps `hubot deploy` | ChatOps/MR + canary | CI 流水线 | `/shipit` + Merge Queue | Spinnaker pipeline | 全自动/连续部署（97%/55%） | μDeploy |
| 渐进发布 | 多集群 staging→prod | canary（GitLab.com） | 灰度发布 | canary + 自动监控回滚 | red/black + Kayenta | 自动化管线 | canary + 多数据中心 + 自动回滚 |
| 特性开关 | 有 | 默认发布手段 | 有 | 有（Flipper） | 有 | 有 | 有 |
| 数据迁移 | 在线迁移 | M/M+1/M+2 + post-deploy + batched | 4 步双写 + 离线回填 | 在线，canary 覆盖 schema | 在线 | 在线 | 在线 |
| 事故/应急 | — | S1/S2、EOC、15min SLA、error budget 双周告警 | — | — | — | — | — |
| 复盘/演练 | — | postmortem 流程 | — | — | Chaos 工程 | — | — |
| 供应链/产物 | 托管构建 + 脚手架 | CI 产物 | Bazel 可复现 | 流水线产物 | — | 统一构建 | — |

> 「—」表示本轮未取得该组织在对应维度的一手公开证据，不代表没有实践。

---

## 5. 本项目整体现状盘点（核实事实，2026-12-17）

> 以下均来自对仓库文件的只读盘点（带路径与行号）；远程主机状态引用仓库文档记录，未另行登录复测。

### 5.1 拓扑与环境

- **拓扑唯一真源** `tools/config/deploy_topology.yaml`（4 个环境，`preview` 仅注释提及）：
  - `staging`（:48-55）：host `172.20.59.7`、`gw_port: 19200`、`deploy_root: /opt/app/staging/deploy/current`、resolver `symlink_namespace_package`、owner `platform-ops`、backend `sqlite`、database `/opt/app/staging/meta/architecture.db`；apps_root `/opt/app/staging/deploy/current/apps`（:69）；health `base_url: http://172.20.59.7:13011`（:139）。
  - `production`（:151-159）：**同一 host `172.20.59.7`**、`gw_port: 9200`、`deploy_root: /opt/app/deployments/meta`、resolver `flat_meta_package`、owner `platform-ops`、backend `sqlite`、database `/opt/app/deployments/meta/architecture.db`；apps_root `/opt/app/deployments/apps`（:170）；health `base_url: http://172.20.59.7:5001`（:193）。
  - `dev`（:196-203）与 `integration`（:221-228）resolver `local`，database 分别为 `meta/architecture.db`、`data/integration.db`。
  - 所有环境的 `instances:` 均被注释 → 运行时只派生隐式单实例 `<env>_default`；resolver 实现位于 `tools/lib/path_resolvers.py`（`symlink_namespace_package` / `flat_meta_package` / `volume_mount` / `local`）。
- **现网进程与服务（仓库文档记录）**：生产前端 `meta-unified.service`（`unified_8081.py`，dist `/opt/app/deployments/frontend_dist_files`），生产后端 `meta-backend.service`（`172.20.59.7:5001`）；staging 入口 `http://172.20.59.7:18081`（`tools/staging_round.py:85-87`），dist `/opt/app/staging/frontend_dist_files`。
- **远程运维控制面**（`docs/OPS_MANUAL.md:20-40`）：`log_service` 9101（staging 19101）、`core_service` 9200（staging 19200 HTTPS 自签）、`observability_service` 9201、`ops_scheduler` 9202、`health_supervisor` 9206——后三者文档标注 **2026-07-14 起未检测到监听**（:38-40）。控制面自身的存活不在任何自动告警链路内。
- **本机开发拓扑**：端口真源 `scripts/ports.json`（FE 3006 / BE 3010，槽位步长 20，slot1 = 3026/3031），由 `scripts/service_manager.py` 管理（start/stop/restart/status/doctor/acquire-session/release-session），服务登记 `.runtime/port_registry.json`（心跳 TTL 30min），日志 `.service_manager.log` 与 `scripts/logs/`。
- **已发现的拓扑问题**：① staging 与 production 同机同 IP（网络/主机级隔离为零，一台主机故障同时打挂两环境）；② 应用层（`unified_8081` 前端代理/静态）不在 `deploy_topology.yaml` 模型中，仅后端与 DB 在模型内；③ 拓扑模型有 `instances` 字段但未启用（单实例）；④ 多份文档端口/路径与拓扑真源冲突（见 §5.5）。

### 5.2 开发与发布链

- **多 Agent 开发**：`scripts/agent_bootstrap.ps1` 创建 worktree（`../<name>-worktree/` + 分支 `agent/<name>` + `AGENT_PORT`）；当前 `git worktree list` 为 main、`crm-worktree`、`omni-impl-worktree`。但 `docs/AGENT_INFRA.md`、`scripts/_v33_state.py`、`scripts/deploy_v33_hook.py`、`scripts/pm_verify.py` 及 `.trae/rules/scenarios/2-deploy/release-sync-workflow.md`、`.../5-development/development-workflow.md` 仍指向已不存在的 `D:\filework\worktrees\release-prep` 与旧端口 3011 → `PM_GATE`/release-prep 链路实际已断。
- **打包**：`scripts/build-deploy-package.ps1`（步骤 0.5 调 `tools/verify_release_pg_artifacts.py` 写 `PG_ARTIFACTS_VERIFIED.json`，见 :71-83, :283-284；失败即退出）与 `scripts/build-deploy-package.sh`（同逻辑 :39-45, :251-252, :349）**两脚本已分叉**：默认版本规则不同（ps1 时间戳+序号 vs sh `date +%Y%m%d_001`），sh 侧仍引用不存在的目录；MANIFEST 含 `pg_artifacts_*` 但**没有文件级 sha256 清单**，产物无签名/provenance，且打包未接入 CI。
- **上传**：`tools/deploy_upload.py` 用 md5 校验与一次重试、生产 stale 检查（`stale_days=7`、`--force-allow-stale`），子命令 resolve/upload/verify/healthcheck/sync。
- **部署执行**：`tools/staging_round.py` 是事实上的发布执行器（init/preflight/pack/deploy/verify/status/rollback；prod-preflight/prod-deploy/prod-verify/prod-status/app-status/prod-rollback）：
  - `prod-deploy` 有 `APPROVED_DEPLOY=1` 门禁（:1466-1468）、DB 备份（:1500-1509）、上传（:1533-1555）、`systemctl restart meta-backend.service`（:1573-1574）；但**未读取 `deploy_topology.yaml`**，host/port/path/secret 硬编码（网关 secret :83，admin 凭据 :1107/:1184），健康探测靠 admin 登录。
  - `prod-rollback`：`--to` 必填、默认 dry-run、`--confirm` 执行（:1785-1804），但 `APPROVED_ROLLBACK/APPROVED_DEPLOY` 未设置时仅 `[WARN]` 不中止（:1807-1808）→ 门禁 fail-open；回滚只恢复文件 `.bak_<stamp>` + 重启 `meta-backend`（:1847），**不覆盖 DB schema、不覆盖前端 dist、无部署后健康门控/自动回退**。轮次备份 dist `_bak_<stamp>` 在 :620。
  - 部署/备份/轮次版本命名规则分散（staging `r{n:03d}_{head_short}`、生产备份 `prod_时间_sha`、包 `deploy-v*.zip`）。
- **发布前检查**：`scripts/check-sha-consistency.ps1` 仍指向旧 worktree 路径；`scripts/post-deploy-verify.sh`、`scripts/rollback-enhanced.sh`、`scripts/health-check.sh` 存在但未与 `staging_round.py` 形成统一流水线（后者自带探活）。

### 5.3 持续运维（健康、备份恢复、日志、监控告警、事故）

- **本地健康**：`scripts/service_manager.py ... doctor`（:1993-2164 起）检查 ports.json、服务/孤儿进程、`.architecture.lock`、状态文件 PID/端口漂移、硬编码端口漂移、会话注册表、deploy_topology 实例冲突；只覆盖本机，不含远程环境。
- **远程健康/部署后校验**：`scripts/health-check.sh` 默认探测 3010/5001/18081/8081/19200/9200（:361, :537-538 等，且默认值 5001/8081 与真源一致但未读拓扑文件）。
- **备份**：`scripts/backup.sh`（sqlite/pg，默认 `/opt/app/backups`，`--type full|db --retention N`）；`scripts/backup-scheduler.sh` 写 `/etc/cron.d/excel-to-diagram-backup`（:8）：每日 02:00 full 保留 7 天（:19）、每小时 db 保留 1 天（:22）、周日 03:00 full 保留 30 天（:25）；**无安装生效校验、无异地副本、无备份失败告警**。
- **恢复**：`scripts/recover_db.py` 已按 backend 分派（:268-269 → `meta.core.pg_ops.dispatch_backend`；:294 `pg_restore_drill`；`--drill` :377），SQLite 路径含 integrity_check + 回滚保险（:191-247）。但**恢复演练未制度化**（无周期任务/无 RTO/RPO 记录/无演练报告）。
- **日志**：`scripts/logrotate.conf`（`/var/log/excel-to-diagram/*.log` daily rotate 30）；`ops_scheduler` 的 `log_archive` 因服务未监听而不生效。
- **监控**：`config/monitoring/prometheus.yml`（15s，:6）仍采集旧端口目标：`172.20.59.7:5001`（:29）、`:8081`（:37）、`:8080`（:44）、`:9100`（:51）、`:9091`（:74）与 blackbox（:55-60）；`prometheus-alerts.yml` 有 ServiceDown/FrontendDown/HighHTTPErrorRate/HighDiskUsage/DatabaseLockTimeoutHigh/WALFileTooLarge；后端仅暴露 `/api/v1/system/database/metrics/prometheus`（`meta/api/database_api.py`），**无通用 `/metrics`**，前端/反代/控制面无指标。
- **告警**：`tools/alert_monitor_v0760.py` + `tools/alert_monitor_config.json`（`lark_app`、`interval_sec: 300`、`cooldown_sec: 600`，阈值 80/80/85）；计划任务 `\yonaa_alert_monitor` 在 `docs/V007.86_REMOTE_MONITOR_DROPPED.md`（:6, :27, :134-148）记录被删未重建，`docs/V007.83_ALERT_MONITOR_INCIDENT.md` 记录连续 13 小时 162 次全失败；`tools/alert_task_register*.ps1/.xml` 路径过期。→ **当前持续告警事实停摆**。
- **事故与复盘文档**：`docs/INCIDENT_RESPONSE_RUNBOOK.md`、`docs/INCIDENT_ALERT_SETUP.md`、`docs/INCIDENT_LOG.md`、`docs/INCIDENT_2026-09-02.md`、`docs/INCIDENT_REPORT_2026-07-14.md`、`docs/postmortems/postmortem-2026-09-02-staging.md` 存在（具备雏形）；**无 SLO/SLI/错误预算文档、无 DR 演练报告/定期节奏**。

### 5.4 配置与密钥

- 配置来源 6 处：`tools/config/deploy_topology.yaml`、`.env`/`.env.production`/`.env.example`（tracked 占位 `CHANGE_ME`）、`config/environment/server-prod.toml`（旧单机 `/opt/app`，8 个 systemd 单元定义）、`scripts/ports.json`、`config/monitoring/*`、`tools/_env_global.txt`（tracked，BIND 端口）。**无 vault/SOPS/加密密钥存储**。
- 明文风险：`tools/staging_round.py:83` 网关 secret、:1107/:1184 admin 凭据；`docs/DEPLOYMENT_STANDARDS.md:661` 与 `docs/OPS_MANUAL.md:74` 含默认 secret/token 公式；本地未提交 `.env` 含 `JWT_SECRET_KEY`。
- 校验：`tools/validate_deploy_topology.py` 校验 backend 枚举、sqlite/pg 字段互斥、实例 override、同目标 (backend,database) 唯一、明文凭据/带口令 DSN 扫描（已接入 `schema-check.yml`），但**只扫该 yaml**，不覆盖 staging_round.py / .env / OPS_MANUAL 里的硬编码与默认公式。

### 5.5 CI 与文档漂移

- `.github/workflows/tests.yml` 5 job：backend-fast、backend-pg、**backend-pg-strict（PG_TEST_COMPAT=0，`continue-on-error: true` 观察期，:150-172）**、frontend-unit、backend-full；`lint.yml`（stylelint/ESLint/Test Asset Lint/ratchet/Meta Lint）；`schema-check.yml`（schema 漂移 + deploy_topology 校验）；`docs-ci.yml`（Markdown Lint/Link Check/Docs Build Sanity）。**无任何 build/package/deploy/publish/CD workflow** → 发布仍靠本地手工打包上传。
- 文档冲突示例：`docs/OPS_MANUAL.md:26-39` 写生产 `server.py` 3011、staging 13011、unified 代理转发 5001，与 `deploy_topology.yaml:139,193`（staging 13011 / prod 5001）及 `health-check.sh`（检查 3010/5001/18081/8081/19200/9200）不一致；`scripts/README.md` 仍写 3006/3011 + `D:\filework\worktrees\release-prep`；`config/environment/server-prod.toml` 仍按旧单机 `/opt/app` + 8081/5001/8080 描述。

### 5.6 主要缺口总表（按整体架构，不限于 PG）

| # | 缺口 | 现状证据 | 对标（§3） | 风险 |
|---|---|---|---|---|
| G1 | 拓扑配置未被发布执行器消费 | `staging_round.py` 硬编码 host/port/path/secret（:83 等），未 import `deploy_topology` | paved path / operations as code / GitOps | 拓扑漂移、双份真源 |
| G2 | 应用层（unified 前端代理/静态）与运维控制面不在拓扑模型 | `deploy_topology.yaml:48-228` 只有后端/DB/resolver/health | 全栈拓扑模型 | 升级/回滚/健康检查漏覆盖前端 |
| G3 | staging/prod 同机同 IP | `deploy_topology.yaml:49,152` 均为 `172.20.59.7` | 环境隔离 / bulkhead | 单主机故障打挂双环境 |
| G4 | 实例模型未启用 | `instances:` 全部注释 | 多实例 + LB / rolling | 单实例=无滚动可用性，迁移锁/发布靠人 |
| G5 | 产物无完整性清单与来源 | 两打包脚本无 sha256 manifest；仅 md5 上传校验；无 CI 产物 | SLSA / build once | 产物可能被替换/不一致、无法追溯 |
| G6 | 两套打包脚本分叉、sh 侧引用失效目录 | `build-deploy-package.ps1` vs `.sh` 版本规则与路径不同 | 统一 paved path | Linux/CI 侧不可复现 |
| G7 | 发布链未接入 CI | `.github/workflows` 无 build/deploy workflow | CI 产出唯一可信产物 | 手工打包、CI 验证与发布脱节 |
| G8 | 回滚门禁 fail-open 且覆盖不全 | `staging_round.py:1807-1808` 仅 WARN；回滚只恢复 .bak 文件+重启后端，无 DB/dist 回滚、无健康门控 | fail-closed 门禁 / 自动回滚 | 误操作/半回滚；数据与代码版本错配 |
| G9 | 监控告警事实停摆 | `V007.86_REMOTE_MONITOR_DROPPED.md:6,27,134-148`；`OPS_MANUAL.md:38-40` 三个控制面服务未监听 | 告警链路自监控 / on-call | 故障无人知晓（已有 13 小时失明事故） |
| G10 | 指标采集不完整且指向旧端口 | `prometheus.yml:29-74`；仅 DB 指标端点，无通用 `/metrics` | OTel 三信号 / SLO burn-rate | 无法做 SLO 与自动发布判定 |
| G11 | 备份/恢复/演练无闭环 | `backup-scheduler.sh:19-25` 无生效校验/无异地副本/无告警；`recover_db.py` 有 `--drill` 但无周期节奏与 RTO/RPO 记录 | DiRT / AWS DR RTO-RPO | 备份不可恢复而不自知 |
| G12 | 文档与现网路径/端口大面积漂移；密钥多处明文 | `OPS_MANUAL.md:26-39`、`scripts/README.md`、`config/environment/server-prod.toml`、`staging_round.py:83`、`docs/DEPLOYMENT_STANDARDS.md:661` | 12-Factor Config / 单一真源 | 照文档操作即出事；密钥泄露 |

---

## 6. 对标映射：目标参考架构与阶段化路线图

> 本节为**建议**（非决策真源）；落地需写回 spec / ADR。原则：**不追求一步上 K8s，而是先把"单一真源 + 唯一产物 + 可验证发布 + 可观测闭环"补全**，阶段之间可独立验收。

### 6.1 目标参考架构（阶段化，文本拓扑）

```
                       ┌───────────── CI（唯一产物源 + provenance）─────────────┐
                       │ test → package(sha256 manifest) → sign/attest → publish │
                       └───────────────────────────┬────────────────────────────┘
                                                   │ 不可变产物（deploy-v*/ + MANIFEST.sha256 + PG_ARTIFACTS_VERIFIED）
   ┌───────────────────────────── 环境 A: staging（独立主机/命名空间）─────────────────────────────┐
   │  入口 LB/反代 ──▶ 前端代理(unified，多实例/双槽) ──▶ 后端 API(waitress，多实例)                │
   │                        │                               │                                     │
   │                        └─────▶ 静态 dist(按版本目录 + 当前指针)                               │
   │  运维控制面：部署执行器(读 deploy_topology.yaml) · 健康检查 · 指标/日志 · 告警               │
   │  数据层：PG（或过渡期 sqlite） · 备份（本机+异地） · 迁移（pre/post/expand-contract）        │
   └───────────────────────────────────────────────────────────────────────────────────────────────┘
                                   │ 同一产物晋升（只换配置/拓扑，不重打包）
   ┌───────────────────────────── 环境 B: production（独立主机/命名空间）────────────────────────────┐
   │  同上；发布执行器按 one-box → canary/蓝绿权重 → 全量；指标自动分析；失败自动回退上一版本       │
   │  配置/密钥：外部注入（不在仓库、不在脚本），拓扑唯一真源 deploy_topology.yaml（含应用/控制面/实例）│
   │  备份：每日全量 + 高频增量/WAL，异地副本；周期 restore drill 记录 RTO/RPO                      │
   └───────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 6.2 阶段划分与验收标准

| 阶段 | 目标（一句话） | 关键动作 | 验收（可观测证据） |
|---|---|---|---|
| **Phase A：止血一致性** | 所有环境信息只有一个真源，告警/备份恢复"真的在工作" | ① 发布执行器改为读 `deploy_topology.yaml`（含应用层与控制面端口），硬编码 host/port/path 清零，明文 secret/admin 凭据移出脚本；② 拓扑模型补应用层（unified）与控制面（9101/9200/9201/9202/9206）；③ 告警恢复：重建并注册 `yonaa_alert_monitor` 计划任务 + 心跳自检（连续 N 次失败/超时无心跳 → 反向告警）；控制面服务纳入健康检查；④ 统一打包（保留一个权威脚本或两脚本共用同一核心 + 版本规则），产物生成 `MANIFEST.sha256`，上传/部署端重验；⑤ `prod-rollback` 门禁改 fail-closed（无 `APPROVED_ROLLBACK=1` 直接中止），回滚覆盖前端 dist + 后端 · 明确 DB 兼容策略；⑥ 修改过期文档（OPS_MANUAL/scripts/README/server-prod.toml/AGENT_INFRA/release-prep 链路），或直接标废弃；⑦ 备份 cron 安装校验 + 备份失败告警 + 至少一份异地副本 | 任意脚本/文档中不再出现与拓扑冲突的端口路径（grep 守卫）；`validate_deploy_topology.py` 通过；告警任务存在且有最近成功记录；备份文件存在且有校验与异地副本记录；`prod-rollback` 缺 `APPROVED_ROLLBACK` 时 exit≠0 |
| **Phase B：可靠发布** | 一次发布可回放、可验证、可自动回退 | ① 发布链接入 CI：CI 产出唯一不可变产物（sha256 manifest + provenance 元数据），发布只晋升该产物；② 健康门控：部署后按 `/health`（后端 + 前端入口）与关键 API 探活，连续失败自动回退；③ 双槽/蓝绿前端与后端切换（反代权重或端口切换），staging 先跑通再 prod；④ 迁移全面 expand-contract（M/M+1/post-deploy），部署前检查旧版本代码兼容；⑤ 发布记录统一（版本、commit、产物 sha256、操作者、审批、健康结果）；⑥ 轻量 feature flag（DB 表 + 默认关 + 审计）覆盖高风险切换（RLS 强制、PG 默认切流） | 同一产物在 staging/prod 的 sha256 一致；注入失败的健康检查能触发自动回退并留痕；CI 可重放一次完整"打包→验证"；回滚演练成功 |
| **Phase C：可观测与运营闭环** | 有 SLO、有告警、有事故与演练闭环 | ① OpenTelemetry/结构化日志统一（trace_id 贯穿反代→后端→DB），后端/前端/反代暴露基础指标；② 定义最小 SLI/SLO（入口可用性、API 错误率/延迟、DB 迁移与备份成功率），用多窗口 burn-rate 告警（替代只为阈值服务的静态告警）；③ 事故分级（S1 数据/租户越权、S2 服务不可用、S3 功能退化）+ EOC 止损授权 + 值班响应 SLA + 无责复盘模板与行动项跟踪；④ DiRT 式定期演练：备份恢复 + 回滚 + 单主机故障，记录 RTO/RPO 实际值并对比目标；⑤ 监控覆盖控制面本身（监控监控系统） | SLO 面板与 burn-rate 告警可触发；一次演练报告含实际 RTO/RPO；复盘行动项有 owner/期限且闭环；控制面停服能被告警捕获 |
| **Phase D：隔离与高可用** | 爆炸半径受控、可横向扩展 | ① staging 与 production 拆独立主机（或独立网络/命名空间 + 独立数据与凭据）；② 启用 `instances` 多实例模型 + 反代 LB + 滚动更新；③ 数据层高可用：PG 主备/托管、PITR、备份异地；④ 按业务域/租户的 bulkhead 路由（为未来 cell/物理隔离预留）；⑤ 正式 DORA 四指标 + 返工率度量（从 git/CI/事故记录自动汇总）与月度回顾 | staging 主机故障不影响 prod；滚动更新期间可用性不中断；主备切换演练通过；DORA 指标月度可查 |

### 6.3 上一轮（spec Phase 1.5）7 项 P1 的状态

以下 7 项**已实现并验证**（2026-12-17，详见 `spec.md` 末「执行状态（2026-12-17，Phase 1.5 P1 已落地）」，尚未提交）：

| 项 | 内容 | 状态 |
|---|---|---|
| P1-1 | 发布流水线 PG 产物链：`tools/verify_release_pg_artifacts.py` + 两打包脚本生成/校验 `PG_ARTIFACTS_VERIFIED.json` + MANIFEST 字段 | 已落地 |
| P1-2 | 迁移并发安全：`pg_advisory_xact_lock` 互斥 + 事务级 `SET LOCAL`（兼容事务池）+ 可配 `lock_timeout` | 已落地 |
| P1-3 | 运维脚本公共 helper：`meta/core/pg_ops.py` CLI + `scripts/lib/pg_ops_common.sh`；`recover_db.py` 按 backend 分派（:268-269） | 已落地 |
| P1-4 | 多 Agent 槽位 PG 隔离：槽位 schema 前缀 + `port_registry` 按 backend 扩展 | 已落地 |
| P1-5 | CI 非阻塞严格观察 job（`PG_TEST_COMPAT=0`，`continue-on-error: true`）+ 迁移兼容检查清单 | 已落地 |
| P1-6 | `sync-integration-db.ps1` 后端感知（按拓扑分派，PG 下拒绝 SQLite 拷贝语义） | 已落地 |
| P1-7 | PgBouncer transaction pooling 契约：运行时 guard + 静态测试 + 兼容矩阵文档 | 已落地 |

> 说明：P1-1/P1-3/P1-6 属于 PG 专题，也是整体 Phase A 的一部分；**Phase A 中尚未覆盖的**是 G1/G2/G3/G4/G6/G7/G8/G9/G10/G11/G12 中未被 P1 触及的部分（例如告警恢复、统一打包、回滚门禁 fail-closed、文档漂移、备份生效校验）。

### 6.4 缺口 → 建议动作映射（按阶段）

| 缺口 | 阶段 | 建议动作 | 验收证据 |
|---|---|---|---|
| G1 拓扑未被执行器消费 | A | `staging_round.py` 改为从 `deploy_topology.yaml` 读取 host/port/root/resolver/health；secret 与凭据改环境变量/外部注入（12-Factor） | 代码中无硬编码 host/port/path；拓扑改一处全链路生效 |
| G8 回滚门禁 fail-open | A | `prod-rollback` 缺 `APPROVED_ROLLBACK=1` 直接中止；回滚覆盖 dist+后端；补部署后健康门控与自动回退 | 缺审批 exit≠0；演练回滚成功并留痕 |
| G6/G7 打包分叉且未接入 CI | A→B | 统一打包核心 + sha256 manifest；新增 CI job 产出并校验唯一产物（P1-1 已有 PG marker 基础） | CI 产物含 MANIFEST.sha256，staging/prod sha256 一致 |
| G9 告警停摆 | A | 重建 `yonaa_alert_monitor` 计划任务 + 心跳；控制面服务纳入健康检查 | 任务存在且最近成功；模拟失联能触发反向告警 |
| G10 指标不完整/旧端口 | A→C | Prometheus targets 与拓扑对齐；补通用 `/metrics`（后端/前端/反代/控制面） | 所有 target UP；关键指标有看板 |
| G12 密钥与文档漂移 | A | 清理明文 secret/admin 公式；文档以拓扑为真源批量校正/废弃 | grep 守卫；`validate_deploy_topology.py` 扩展扫描范围 |
| G11 备份恢复未闭环 | A→C | cron 安装校验 + 备份失败告警 + 异地副本；周期 restore drill 记录 RTO/RPO（`recover_db.py --drill` 已有） | 备份校验记录 + 演练报告 |
| G5 产物无来源/完整性 | B | 产物 provenance（commit、CI run、sha256）；发布时重验 | 发布记录可追溯到 commit 与 CI |
| G2 应用层/控制面不在拓扑 | A | `deploy_topology.yaml` 增加 applications/services 段（unified、backend、控制面端口） | 拓扑校验覆盖应用层 |
| G3 环境同机 | D | staging/prod 拆主机（或独立网络+独立凭据） | 单主机故障不影响另一环境 |
| G4 实例模型未启用 | D | 启用 `instances` + 反代 LB + 滚动更新 | 滚动期间可用性不中断 |
| 无 SLO/事故闭环 | C | 最小 SLI/SLO + burn-rate 告警；事故分级/EOC/复盘模板；DiRT 演练 | SLO 面板；演练报告；复盘行动项闭环 |
| 无 DORA 度量 | D | 从 git/CI/事故记录统计四指标 + 返工率，月度回顾 | 月度报告 |

---

## 7. 落地顺序建议

1. **Phase A（先做，止血与单一真源）**：G1 拓扑驱动执行器 + G9 告警恢复 + G6/G7 统一打包与 sha256 + G8 回滚 fail-closed + G12 密钥/文档清理 + G2 拓扑补全 + G10 监控 target 对齐 + G11 备份校验/告警。验收标准：任何脚本/文档里的环境信息与 `deploy_topology.yaml` 一致；告警与备份有"最近成功"证据；回滚缺审批直接拒绝。
2. **Phase B（可靠发布）**：CI 唯一产物 + provenance；部署后健康门控 + 自动回退；双槽/蓝绿切换（先 staging 后 prod）；迁移 expand-contract 门禁；feature flag 覆盖高风险切换。
3. **Phase C（运营闭环）**：三信号指标 + SLI/SLO + burn-rate 告警；事故分级/EOC/值班 SLA/复盘；DiRT 定期演练（恢复、回滚、主机故障）。
4. **Phase D（隔离与高可用）**：staging/prod 独立主机；多实例 + LB + 滚动；PG 主备/PITR/异地备份；bulkhead/cell 预留；DORA 度量。

---

## 8. 反模式（从证据反推）

| 反模式 | 后果 | 头部做法 |
|---|---|---|
| 拓扑配置只是"文档/校验对象"，部署器自己硬编码 host/port/path/secret | 双份真源、改一处漏一处；密钥泄露 | operations as code / GitOps 对账；配置进环境变量（12-Factor） |
| staging 与 prod 同机、共享数据/凭据 | 单故障打挂双环境；误操作直击生产 | 环境隔离 + bulkhead/cell |
| 发布门禁"WARN 了事"（fail-open）、回滚只覆盖部分组件 | 半回滚、DB 与代码版本错配 | fail-closed 门禁；expand-contract 让回滚不需要回滚 DB |
| 本地重新打包发布、产物无校验和/来源 | 构建不可追溯、环境间不一致 | build once、sha256 manifest、SLSA provenance |
| 监控配置存在但告警任务被删/控制面服务未监听 | 静默失明（已有 13 小时全失败事故） | 监控监控系统；告警链路心跳；控制面纳入健康检查 |
| 备份有定时任务但从不校验是否安装生效、从不演练恢复 | 真出事时无备份可用/不可恢复 | cron 生效校验 + 失败告警 + 异地副本 + DiRT 演练（记录 RTO/RPO） |
| 迁移与发布耦合在单次上线里 | 滚动/canary 期间新旧代码 schema 不兼容 | M/M+1/M+2 + post-deploy + batched migration |
| 为方便用会话级锁/设置 | 接 PgBouncer 事务池后静默失效或串租户 | 事务级 `set_config(..., true)` + `pg_advisory_xact_lock` |

---

## 9. 局限与待补充证据

1. **抓取失败源**：`sre.google`（postmortem-culture、error-budget-policy、canarying）、`netflixtechblog.com`、`docs.cloud.google.com` 抓取为空，仅引 URL 与公开定性结论，量化细节未采信。
2. **时间差**：Shopify 自动回滚在早期博文中为"未来方向"，2024 访谈确认已具备，引用已分开标注。
3. **DORA 2025** 仅二手来源 `[unverified]`，未引用其数字。
4. **本项目现状**：远程主机（`172.20.59.7`）当前存活/监听状态引用仓库文档记录（`OPS_MANUAL.md` 等），未登录复测；行号以 2026-12-17 工作区为准。
5. **尚未覆盖**：混沌工程（Chaos Monkey 等）仅知概念未取一手文档；成本/容量治理（FinOps）未覆盖；多区域/跨云 DR 实施细节未展开。

---

## 10. 参考来源（按源层级）

### P0 官方文档 / 官方工程博客 / 规范
- AWS Well-Architected — [Operational Excellence Pillar (PDF)](https://docs.aws.amazon.com/pdfs/wellarchitected/latest/operational-excellence-pillar/wellarchitected-operational-excellence-pillar.pdf)
- AWS DevOps Guidance — [DL.ADS.3 Use staggered deployment and release strategies](https://docs.aws.amazon.com/id_id/wellarchitected/latest/devops-guidance/dl.ads.3-use-staggered-deployment-and-release-strategies.html)
- AWS Builders' Library — [Automating safe, hands-off deployments (PDF)](https://d1.awsstatic.com.rproxy.govskope.ca/onedam/marketing-channels/website/aws/en_US/product-categories/developer-tools/approved/pdfs/automating-safe-hands-off-deployments.pdf)
- AWS Well-Architected — [Disaster Recovery planning (RTO/RPO, Backup & Restore / Pilot Light / Warm Standby)](https://docs.aws.amazon.com/en_us/wellarchitected/latest/reliability-pillar/rel_planning_for_recovery_disaster_recovery.html)
- AWS Well-Architected — [REL10-BP04 Use bulkhead architectures](https://docs.aws.amazon.com/wellarchitected/2024-06-27/framework/rel_fault_isolation_use_bulkhead.html)
- Kubernetes — [Managing Workloads (RollingUpdate)](https://kubernetes.io/docs/concepts/workloads/management/)
- Azure — [AKS zero-downtime migration (Blue-Green vs Canary)](https://learn.microsoft.com/en-us/azure/aks/zero-downtime-migration)
- OpenGitOps — [Four principles](https://opengitops.dev/)
- OpenTelemetry — [Signals](https://opentelemetry.io/docs/concepts/signals/)
- 12-Factor — [Config](https://12factor.net/config)
- SLSA — [Build levels v1.1](https://slsa.dev/spec/v1.1-rc1/levels) / [Verifying artifacts v1.2](https://slsa.dev/spec/v1.2/verifying-artifacts)
- Argo Rollouts — [Specification](https://argoproj.github.io/argo-rollouts/features/specification/) / [Analysis](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)；OpenShift — [Argo Rollouts overview](https://docs.openshift.com/gitops/1.15/argo_rollouts/argo-rollouts-overview.html)
- GitHub Blog — [How we build containerized services at GitHub using GitHub](https://github.blog/engineering/how-we-build-containerized-services-at-github-using-github/)；[Mike McQuaid talk](https://mikemcquaid.com/talks/how-github-builds-software/)
- GitLab Docs — [Avoiding downtime in migrations](https://docs.gitlab.com/development/database/avoiding_downtime_in_migrations/) / [Migration style guide](https://docs.gitlab.com/development/migration_style_guide/) / [Feature flags](https://docs.gitlab.com/development/feature_flags/) / [Feature flag controls](https://docs.gitlab.com/development/feature_flags/controls/)
- GitLab Handbook — [Incident Management](https://handbook.gitlab.com/handbook/engineering/infrastructure/incident-management/) / [Organizations process](https://handbook.gitlab.com/handbook/engineering/infrastructure-platforms/tenant-scale/organizations/process/)
- Stripe — [Online migrations at scale](https://stripe.com/blog/online-migrations) / [Fast, secure builds: choose two](https://stripe.dev/blog/fast-secure-builds-choose-two) / [Selective test execution](https://stripe.dev/blog/selective-test-execution-at-stripe-fast-ci-for-a-50m-line-ruby-monorepo)
- Shopify Engineering — [Automatic deployment at Shopify](https://engineering.shopify.com/automatic-deployment-at-shopify)
- Uber Blog — [Micro Deploy](https://www.uber.com/en-CL/blog/micro-deploy-code/)
- Netflix — [Automated Canary Analysis at Netflix with Kayenta](https://netflixtechblog.com/automated-canary-analysis-at-netflix-with-kayenta-3260bc7acc69)；Spinnaker — [Continuous Delivery with Spinnaker (eBook)](https://spinnaker.io/docs/concepts/ebook/ContinuousDeliveryWithSpinnaker.pdf)
- PostgreSQL — [Row Security Policies](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)；PgBouncer — [Features](https://www.pgbouncer.org/features.html)
- Google — [Building Secure & Reliable Systems ch01 (DiRT)](https://google.github.io/building-secure-and-reliable-systems/raw/ch01.html) / [ch21 (Postmortem culture)](https://google.github.io/building-secure-and-reliable-systems/raw/ch21.html)；[SRE Error Budget Policy URL](https://sre.google/workbook/error-budget-policy/) / [Canarying Releases URL](https://sre.google/sre-book/canarying-releases/)（正文抓取为空）
- DORA — [2024 DORA Report](https://dora.dev/research/2024/dora-report/) / [2024 questions (platform capabilities)](https://www.dora.dev/research/2024/questions/) / [DORA metrics guide](https://dora.dev/guides/dora-metrics/)；InfoQ — [2024 DORA 报道](https://www.infoq.com/news/2024/11/2024-dora-report/)

### P1 学术/期刊
- CACM (2025-01-22) — [Meta's Hyperscale Infrastructure: Overview and Insights](https://cacm.acm.org/research/metas-hyperscale-infrastructure-overview-and-insights/)
- USENIX — [NSDI'26 Bansal et al. (Uber)](https://www.usenix.org/system/files/nsdi26-bansal.pdf)；[The Evolution of SRE at Google](https://www.usenix.org/publications/loginonline/evolution-sre-google)

### P2 社区/访谈
- [Interview inside Shopify monolith (kovyrin.net, 2024-06-16)](https://kovyrin.net/2024/06/16/interview-inside-shopify-monolith/)
- InfoQ 中文 — Shopify 发布路径报道（[infoq.cn](https://www.infoq.cn/)）

### 本项目证据文件（现状盘点来源）
- `tools/config/deploy_topology.yaml`、`tools/lib/path_resolvers.py`、`tools/validate_deploy_topology.py`
- `tools/staging_round.py`、`tools/deploy_upload.py`、`scripts/build-deploy-package.{ps1,sh}`、`scripts/check-sha-consistency.ps1`
- `scripts/service_manager.py`、`scripts/ports.json`、`scripts/health-check.sh`、`scripts/post-deploy-verify.sh`、`scripts/rollback-enhanced.sh`
- `scripts/backup.sh`、`scripts/backup.conf`、`scripts/backup-scheduler.sh`、`scripts/recover_db.py`、`scripts/logrotate.conf`
- `config/monitoring/prometheus.yml`、`config/monitoring/prometheus-alerts.yml`、`tools/alert_monitor_v0760.py`、`tools/alert_monitor_config.json`
- `config/environment/server-prod.toml`、`.github/workflows/{tests,lint,schema-check,docs-ci}.yml`
- `docs/OPS_MANUAL.md`、`docs/AGENT_INFRA.md`、`docs/V007.86_REMOTE_MONITOR_DROPPED.md`、`docs/V007.83_ALERT_MONITOR_INCIDENT.md`、`docs/INCIDENT_*.md`、`docs/postmortems/*`、`scripts/README.md`、`docs/DEPLOYMENT_STANDARDS.md`





