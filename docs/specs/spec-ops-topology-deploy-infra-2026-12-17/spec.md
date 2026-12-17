# Spec：整体拓扑 → 部署架构 → 持续运营基础设施（Phase A–D）

> 状态：草案（Phase A 细化完成，待评审；Phase 1.5 的 7 项 P1 已落地、尚未提交；A/B/C/D 均未实施）
> 日期：2026-12-17
> 范围：本项目**整体**（不限于 PostgreSQL）的运维/部署/拓扑基础设施：拓扑单一真源、发布产物链与完整性、回滚与健康门控、告警与监控、备份恢复与演练、文档与密钥治理、CI 接入、环境隔离与多实例演进。
> 关联文档：
> - [头部产品「拓扑 → 部署架构 → 持续运营」基础设施研究（2026-12-17）](../spec-tenant-pg-rls-2026-12-16/research-head-products-dev-ops-infra-2026-12-17.md)（证据附录，**不是决策真源**；本 spec 的现状证据与外部对标均引用该文 §3–§6）
> - [PG + RLS 迁移 spec](../spec-tenant-pg-rls-2026-12-16/spec.md)（运行时数据库/多后端/迁移契约真源；本 spec 只处理发布与运维链路，§6.3 列出其 Phase 1.5 已落地 P1）
> - 拓扑配置文件：[`tools/config/deploy_topology.yaml`](../../../tools/config/deploy_topology.yaml)
> - 规范级手册（将被本 spec §3.9 校正）：`docs/OPS_MANUAL.md`、`docs/DEPLOYMENT_STANDARDS.md`、`docs/AGENT_INFRA.md`、`scripts/README.md`
>
> **文档职责（SSOT 声明）**：
> - 本 spec 是 **拓扑模型 / 发布产物链 / 回滚门禁 / 告警与备份闭环 / 环境隔离路线** 的唯一决策记录（ADR 编号 `O1–O10`，与 PG spec 的 `R1–R8` 不重号）。
> - 运行时数据库引擎、RLS、迁移并发、多后端契约仍以 PG spec 为真源；本 spec 只**消费**其能力并按 `backend` 分派（不重复定义）。
> - 环境事实（host / port / path / resolver / health）的唯一真源是 `tools/config/deploy_topology.yaml`（本 spec §3.1 扩展其 schema），加载器唯一实现是既有 `tools/lib/deploy_topology.py`（不新建第二加载器）；任何脚本、文档、CI 中的环境信息不得与之冲突。
> - 命名约定：本文 `G1–G12` 是**缺口**编号（研究文档 §5.6），PG spec 的 `G0–G5` 是**门禁**编号，两者不同源、不重号；`GA*/GB*/GC*/GD*` 是本 spec 的门禁编号。
> - 研究文档只保存对标证据与现状盘点，不新增决策；冲突时以本 spec 为准。

---

## 0. 实现契约摘要（≤50 行）

1. **拓扑单一真源**：`tools/config/deploy_topology.yaml` 是全部环境事实（host、端口、部署根、resolver、应用层、控制面、健康检查）的唯一真源；执行器、健康检查、监控、打包产物**只能**通过统一加载器读取，禁止硬编码。
2. **统一加载器**：**扩展既有** `tools/lib/deploy_topology.py`（已有 `DeployTarget.from_name()`、`resolve_instances()`、`health_check` 读取），不新建 `tools/lib/topology.py`；`tools/staging_round.py`、`tools/deploy_upload.py`、`scripts/health-check.sh`、监控生成、测试守卫全部经它取环境事实；`tools/validate_deploy_topology.py` 保留为独立校验器并扩展 schema。
3. **拓扑 schema 扩展**：在既有顶层环境键（`staging:`/`production:`/`dev:`/`integration:`，**非** `environments:` 包裹）下新增 `paths:`（只放顶层没有的路径：`frontend_dist_root` / `releases_root` / `backup_root` / `backup_offsite_root` / `log_root` / `state_root`）、`services:`（`backend` / `unified` / 控制面 `log_service` / `core_service` / `observability_service` / `ops_scheduler` / `health_supervisor`），并在既有 `health_check` 下新增 `checks` 探针清单（沿用 `health_check.base_url`，不另起 `health:`）；既有 `host/gw_port/gw_https/deploy_root/apps_root/apps/db_path/resolver/owner/backend/database/dsn_env/roles/resource_overrides/instances/health_check` 语义与位置不变。
4. **fail-closed 门禁**：任何破坏性/生产变更（`prod-deploy` / `prod-rollback` / 迁移 / 回滚执行）缺显式审批环境变量时**必须非零退出**；不允许 WARN 放行。`--confirm` 只表达"已评审，非 dry-run"，不替代审批变量。
5. **密钥外部注入（12-Factor）**：网关 secret、admin 凭据、token 公式从脚本/文档中清零，运行时只从环境变量或部署主机上的受控 env 文件注入；仓库内只允许 `.env.example` 占位 `CHANGE_ME`；CI 与本地守卫扫描明文。
6. **产物完整性**：打包产物必须包含 `MANIFEST.sha256`（覆盖产物内全部文件，`sha256sum -c` 可验）与 `PG_ARTIFACTS_VERIFIED.json`（Phase 1.5 已落地）；上传与部署两端必须重验清单与 `PG_ARTIFACTS_VERIFIED`，不一致即拒绝。
7. **打包单一实现**：`scripts/build-deploy-package.sh` 与 `.ps1` 共用一套打包核心与版本规则（CI 以 Linux `.sh` 为权威实现，`.ps1` 只做本地兼容包装），禁止两侧各自维护路径/版本逻辑。
8. **回滚覆盖完整、DB 不回滚**：回滚覆盖**前端 dist + 后端代码/配置**，执行前做健康门控（失败自动回退到上一已知良好版本并留痕）；**数据库只前滚不随版本回滚**（expand → migrate → contract，见 PG spec），回滚时按 `--allow-db-forward-only` 明确声明 DB 版本兼容。
9. **部署后健康门控**：部署完成必须按拓扑 `health_check.checks` 探活（后端 API + 前端入口），连续 N 次失败自动触发回滚并写发布记录（`N` 与间隔常量的单点定义见 §3.6）；"部署命令返回 0"不等于成功。
10. **告警必须真的在工作**：监控/告警链路纳入"最近成功心跳"自检；告警任务连续失败或超时无心跳必须能触发**反向告警**（链路外通道）；控制面服务（9101/9200/9201/9202/9206）纳入健康检查与 Prometheus 采集。
11. **备份闭环**：cron/计划任务安装后必须校验生效（文件存在 + 下次触发可解析）；备份失败有告警；保留至少一份异地/异目录副本；周期 restore drill（`scripts/recover_db.py --drill`，SQLite 与 PG 双后端）按季度/月执行并记录实际 RTO/RPO。
12. **统一发布记录**：每次部署/回滚写统一格式 JSON（append-only，含 `env`、`version`、`commit`、`artifact_sha256`、`operator`、`approval`、`health`、`result`、`started_at`/`finished_at`），作为审计与 DORA 度量的唯一数据源。
13. **文档以拓扑为准**：`docs/OPS_MANUAL.md`、`scripts/README.md`、`config/environment/server-prod.toml`、`docs/AGENT_INFRA.md`、`release-sync-workflow.md` 与 `development-workflow.md` 中过期的端口/路径/`release-prep` 引用必须校正或显式标废弃；环境端点/明文凭据一致性扫描**只**由 `tools/validate_deploy_topology.py --scan-all` 负责（`scripts/check_rules_consistency.py` 只查文档死链/索引/过期引用，不重复做端点校验）。
14. **CI 接入**：新增 `build-package`（生成带 `MANIFEST.sha256` + provenance 的不可变产物）与 `verify-package`（下载后校验）工作流；发布**只晋升** CI 产物（Phase B 强制，Phase A 允许本地产物但必须带清单）。
15. **环境隔离分阶段**：Phase A 先让 staging/prod 在拓扑与文档中显式分离（独立目录/端口/凭据/备份路径，即使同机）；Phase D 拆独立主机 + 独立数据与凭据。
16. **多实例只预留不启用**：Phase A/B 保持既有 `resolve_instances()` 语义（显式 `instances` 优先，不声明则隐式派生 `<env>_default`）与既有 `InstanceDecl` 字段（`id/apps/db_path/fe_port/be_port/host/deploy_root/apps_root/health_base_url/backend/database/dsn_env/roles`），不新增 `name`/`weight`；`weight` 仅在 Phase D2 引入为可选字段。
17. **门禁清单**：GA1（拓扑驱动 + 校验通过）→ GA2（打包统一 + 清单重验）→ GA3（回滚 fail-closed + 健康门控 + 演练）→ GA4（告警链路心跳 + 控制面监控）→ GA5（备份生效/告警/异地/演练记录）→ GA6（文档/密钥守卫清零）→ GB1（CI 唯一产物 + provenance）→ GB2（健康门控自动回退 + 双槽/蓝绿 staging）→ GB3（迁移门禁）→ GB4（feature flag）→ GC1（SLI/SLO + 告警）→ GC2（事故与演练闭环）→ GD1（环境隔离）→ GD2（多实例 + 滚动）→ GD3（数据层高可用）→ GD4（DORA 度量）；判定条件与命令见 §4。
18. **红线**：GA6 通过前不宣称"拓扑已完成"；任何回滚/部署/迁移入口不得以"WARN 后继续"作为审批语义；禁止在仓库/脚本/文档提交真实密钥；禁止把 `test.py` 换成直接 `pytest`（L1）；禁止手工编辑 `docs/specs/INDEX.md`（由 `scripts/gen_specs_index.py` 生成）。
19. **已落地基线**：PG spec Phase 1.5 的 7 项 P1 已实现并验证、**尚未提交**（对应 PG spec `P1-1..P1-7`：① PG 产物链 `verify_release_pg_artifacts.py` + `PG_ARTIFACTS_VERIFIED.json` + `MANIFEST` 字段；② 迁移并发安全；③ 运维脚本公共 helper `pg_ops_common.sh`；④ 槽位 PG 隔离；⑤ `PG_TEST_COMPAT=0` 观察 job；⑥ `sync-integration-db.ps1` 后端感知；⑦ PgBouncer 兼容契约）；本 spec 在其之上补齐 G1–G12 的剩余项。
20. **单一事实源清单**：环境事实 = `tools/config/deploy_topology.yaml`（经 `tools/lib/deploy_topology.py`）；拓扑校验/环境一致性扫描 = `tools/validate_deploy_topology.py`（含 `--scan-all`）；产物完整性规则 = `tools/lib/release_manifest.py`（新建，`MANIFEST.sha256` 是唯一校验依据）；审批/门禁语义 = `tools/lib/release_gate.py`（新建）；告警心跳状态 = `<paths.state_root>/alert_monitor_heartbeat.json`（`paths.state_root` 见 §3.1，可经 `ALERT_HEARTBEAT_PATH` 覆盖）；发布记录 = `<paths.state_root>/release_history.jsonl`（§3.5，staging/production 各自独立）；告警轮询周期 = `tools/alert_monitor_config.json` 的 `alert.interval_sec`；`tools/verify_release_pg_artifacts.py` = PG 产物校验真源（已落地）。

---

## 1. 背景与现状（带证据）

> 全部现状事实来自研究文档 §5 的只读盘点（带文件:行号），此处只保留决策所需的摘要；行号以研究文档为准，不在本 spec 复述全部。

### 1.1 一句话诊断

单点工具已经很多（CI 多后端、本地 `service_manager.py doctor`、PG 产物 marker、分阶段部署脚本、已有事故复盘雏形），但**缺的是"整体架构"**：拓扑配置存在却未被发布执行器消费，staging/prod 同机同 IP，应用层与控制面不在拓扑模型内，产物无完整性清单且打包未接入 CI，回滚门禁 fail-open 且覆盖不全，告警事实停摆，备份/恢复无演练闭环，多份文档与现网端口/路径大面积漂移，密钥在脚本/文档中明文出现。对应 12 条缺口 **G1–G12**（研究文档 §5.6）：

| # | 缺口 | 证据位置 | 目标阶段 |
|---|---|---|---|
| G1 | 拓扑未被执行器消费 | `tools/staging_round.py:83`、`:1107`、`:1184`；未读取 `deploy_topology.yaml` | A |
| G2 | 应用层（unified）与控制面不在拓扑 | `deploy_topology.yaml:48-228` 仅后端/DB/resolver/health；`tools/staging_round.py:85-87` 硬编码 18081/8081 | A |
| G3 | staging 与 prod 同主机同 IP | `deploy_topology.yaml:49,152` 同为 `172.20.59.7` | D |
| G4 | 多实例未启用（隐式单实例已实现） | `deploy_topology.py:464-473` `resolve_instances()` 已在未声明时派生 `<env>_default`；`deploy_topology.yaml` 各环境 `instances:` 按 roadmap §3.3 阶段 A 刻意注释 | D（A/B 保持隐式语义，只补校验） |
| G5 | 产物无 sha256 清单与来源证明 | `build-deploy-package.{ps1,sh}` 不生成 `MANIFEST.sha256`；上传仅 md5 | A（清单）/ B（provenance） |
| G6 | 两套打包脚本分叉 | `.ps1` 版本=时间戳+序号 vs `.sh`=`date +%Y%m%d_001`；`.sh` 引用不存在的目录 | A |
| G7 | 发布链未接入 CI | `.github/workflows/` 仅 tests/lint/schema-check/docs-ci | B |
| G8 | 回滚门禁 fail-open、覆盖不全 | `tools/staging_round.py:1807-1808` 仅 `[WARN]`；`:1847` 只恢复 `.bak` + 重启 `meta-backend` | A（fail-closed + 覆盖）/ B（健康门控自动回退） |
| G9 | 告警事实停摆 | `docs/V007.86_REMOTE_MONITOR_DROPPED.md:6,27,134-148`；`docs/OPS_MANUAL.md:38-40` 三个控制面服务未监听 | A |
| G10 | 指标采集不完整且指旧端口 | `config/monitoring/prometheus.yml:29-74`；仅 `meta/api/database_api.py` 暴露 DB 指标 | A（对齐 target）/ C（通用 `/metrics`） |
| G11 | 备份/恢复/演练无闭环 | `scripts/backup-scheduler.sh:19-25` 无生效校验/异地/告警；`scripts/recover_db.py --drill`（:377）无节奏 | A（校验/告警/异地）/ C（演练制度+RTO/RPO） |
| G12 | 文档漂移 + 密钥明文 | `docs/OPS_MANUAL.md:26-39,74`、`docs/DEPLOYMENT_STANDARDS.md:661`、`scripts/README.md`、`config/environment/server-prod.toml`、`scripts/_v33_state.py`、`scripts/pm_verify.py` | A |

> 编号说明：本表 `G1–G12` 只表示**缺口**（同研究文档 §5.6），与 PG spec 的门禁编号 `G0–G5` 同名不同源，引用时以本表含义为准。

### 1.2 当前拓扑事实（决定 schema 扩展形状）

- 环境：`staging` / `production` / `dev` / `integration` 四套（`preview` 仅注释）。
- staging（`deploy_topology.yaml:48-55,69,139`）：host `172.20.59.7`、`gw_port: 19200`、`deploy_root: /opt/app/staging/deploy/current`、resolver `symlink_namespace_package`、`backend: sqlite`、`database: /opt/app/staging/meta/architecture.db`、`apps_root: /opt/app/staging/deploy/current/apps`、health `base_url: http://172.20.59.7:13011`。
- production（`:151-159,170,193`）：同 host、`gw_port: 9200`、`deploy_root: /opt/app/deployments/meta`、resolver `flat_meta_package`、`backend: sqlite`、`database: /opt/app/deployments/meta/architecture.db`、`apps_root: /opt/app/deployments/apps`、health `base_url: http://172.20.59.7:5001`。
- 现网服务（仓库文档记录）：生产前端 `meta-unified.service`（`unified_8081.py`，dist `/opt/app/deployments/frontend_dist_files`），生产后端 `meta-backend.service`（`172.20.59.7:5001`）；staging 入口 `http://172.20.59.7:18081`，dist `/opt/app/staging/frontend_dist_files`；控制面 `log_service` 9101（staging 19101）、`core_service` 9200（staging 19200 HTTPS 自签）、`observability_service` 9201、`ops_scheduler` 9202、`health_supervisor` 9206（后三者自 2026-07-14 起未监听，`docs/OPS_MANUAL.md:38-40`）。
- 本机开发：`scripts/ports.json`（FE 3006 / BE 3010，槽位步长 20，slot1 = 3026/3031），`scripts/service_manager.py` + `.runtime/port_registry.json`；本 spec 不改本机槽位模型，只在守卫中禁止硬编码。
- 已存在但需统一的运维脚本：`scripts/health-check.sh`（默认探 3010/5001/18081/8081/19200/9200）、`scripts/backup.sh`、`scripts/backup-scheduler.sh`、`scripts/recover_db.py`、`scripts/post-deploy-verify.sh`、`scripts/rollback-enhanced.sh`、`scripts/check-sha-consistency.ps1`、`tools/staging_round.py`、`tools/deploy_upload.py`、`tools/alert_monitor_v0760.py`、`tools/alert_monitor_config.json`、`tools/alert_task_register*.ps1/.xml`、`tools/validate_deploy_topology.py`。

### 1.3 对 PG spec（Phase 1.5）的继承与边界

- 已落地（未提交）7 项 P1 见 §0 第 19 条与研究文档 §6.3；本 spec **不重复**其内容，任务分解中标注 `(已完成·未提交)`。
- 本 spec 与 PG spec 的接口面：
  - 发布产物链：`PG_ARTIFACTS_VERIFIED.json` 由 `tools/verify_release_pg_artifacts.py` 产出，本 spec 的 `MANIFEST.sha256` 必须**包含**该文件并一起校验。
  - 回滚与 DB：遵守"DB 只前滚"，PG 迁移遵守 expand-contract（PG spec Phase 1.5 P1-2 并发锁）；本 spec 不定义迁移语法。
  - 运维脚本后端分派：`recover_db.py`、`health-check.sh`、备份脚本已按 `backend` 分派（P1-3），本 spec 只补"生效校验 / 告警 / 演练节奏"。
  - 监控：`prometheus.yml` 的 target 列表应能由拓扑生成/校验（P1 未覆盖）。

---

## 2. 决策（ADR O1–O10）

| 编号 | 决策 | 理由 |
|---|---|---|
| **O1** | `deploy_topology.yaml` 为**全部环境事实**唯一真源，扩展为包含应用层（unified）与控制面服务、路径、健康探针；所有脚本经既有 `tools/lib/deploy_topology.py` 读取，禁止硬编码 host/port/path | G1/G2/G12；operations as code / GitOps 对账的最小可行形态（研究 §1.4、§6.4） |
| **O2** | 密钥与凭据**只**经环境变量/受控 env 文件注入；脚本、文档、仓库只保留 `CHANGE_ME` 占位；缺失必需变量时启动/部署直接失败（fail-fast） | 12-Factor Config；G12；已有明文：`staging_round.py:83,1107,1184`、`DEPLOYMENT_STANDARDS.md:661`、`OPS_MANUAL.md:74` |
| **O3** | 构建一次、多处晋升（build once, deploy many）：产物不可变，带 `MANIFEST.sha256`（文件级）+ provenance 元数据；上传端与部署端都重验；Phase B 起只晋升 CI 产物 | G5/G6/G7；SLSA Build L1 + verifying-artifacts（研究 §3.3） |
| **O4** | 门禁一律 fail-closed：`prod-deploy` 需 `APPROVED_DEPLOY=1`，`prod-rollback` 需 `APPROVED_ROLLBACK=1`，缺失即 exit≠0；`--confirm` 仅切换 dry-run→执行，不表达审批；审批值写入发布记录 | G8；已有反例 `staging_round.py:1807-1808` 仅 WARN |
| **O5** | 回滚覆盖 = 前端 dist + 后端代码/配置 + 服务重启 + （若涉及）systemd/反代配置；**DB 不回滚**，按 expand-contract 保证旧代码兼容新 schema；回滚只是"版本指针回退到上一已知良好版本"，执行前后都跑健康门控 | G8；回滚只恢复 `.bak` 且无健康门控的风险（研究 §5.2）；PG spec R6/迁移约束 |
| **O6** | 告警链路自监控：告警任务/轮询写心跳状态文件，独立的反向检查（或 Prometheus 静态告警 + push dead-man）在心跳缺失时告警；控制面五个服务纳入拓扑健康清单与 Prometheus target | G9/G10；已有 13 小时 162 次全失败事故（`V007.83_ALERT_MONITOR_INCIDENT.md`） |
| **O7** | 备份按最小 3-2-1 集落地：本机全量 + 高频增量/DB 备份 + 至少一份异目录/异地副本；cron 安装生效校验；备份成功/失败写状态并纳入告警；周期 restore drill 记录实际 RTO/RPO（目标值单点定义见 §3.8 第 5 条） | G11；AWS DR RTO/RPO、Google DiRT（研究 §3.6） |
| **O8** | 环境隔离分阶段：Phase A 仅做配置/凭据/目录/备份的**逻辑隔离**与拓扑显式化（同机）；Phase D 迁移 staging/prod 到独立主机（或独立网络+独立数据+独立凭据） | G3；避免 Phase A 引入不可逆的大基建变更（研究 §6.2） |
| **O9** | 发布记录统一为 append-only JSONL（`<paths.state_root>/release_history.jsonl`，§3.5），字段固定；作为审计、回滚选点、DORA 度量唯一数据源；轮次备份/历史文件（`tools/.staging_rounds`、`tools/.prod_deploy_history.json`）缩为兼容只读 | G8/G9 证据链；避免证据分散（研究 §5.2 "命名规则分散"） |
| **O10** | 过期文档与失效链路显式**校正或标废弃**（`DEPRECATED` 头），不保留两套说法；`release-prep`/端口 3011 链路在拓扑与脚本中对齐或标废弃；`config/environment/server-prod.toml` 标注与拓扑的映射关系 | G12；研究和 §5.5 记录的文档冲突；避免"照文档操作即出事" |

---

## 3. 详细设计

### 3.1 拓扑 schema 扩展（`tools/config/deploy_topology.yaml`）

原则：**在既有 schema 上只增不改**。顶层键直接是环境名（`staging` / `production` / `dev` / `integration`），`DeployTarget.from_name(name)` 读 `cfg[name]`（`tools/lib/deploy_topology.py:403`），**不存在** `environments:` 包裹层；既有字段 `host` / `gw_port` / `gw_https` / `deploy_root` / `resolver` / `owner` / `backend` / `database` / `dsn_env` / `roles` / `apps_root` / `apps` / `db_path` / `resource_overrides` / `health_check` / `instances` 的语义与位置保持不变。本次新增：`paths:`（只放顶层没有的路径）、`services:`（应用层与控制面）、`health_check.checks`（探针清单挂到既有 `health_check` 下，**不另起 `health:`**）、`isolation:`（隔离声明）。`dev`/`integration` 的 `health_check` 现为 `null`，校验器允许缺省并按「无探针」处理（不放宽 staging/production）。

新增示例（staging；只列新增/扩展片段，未列出的既有字段原样保留）：

```yaml
staging:                                        # 顶层直接是环境名（既有）
  # ... 既有字段原样保留：host / gw_port / deploy_root / apps_root / apps / db_path /
  #     resolver / owner / backend / database / resource_overrides / instances / health_check ...

  paths:                                        # 新增（O1）：只放顶层没有的路径
    frontend_dist_root: /opt/app/staging/frontend_dist_files
    releases_root: /opt/app/staging/deploy/releases       # 版本化目录（Phase B 双槽/蓝绿使用）
    backup_root: /opt/app/backups/staging
    backup_offsite_root: /opt/app/backups/offsite/staging # 异地/异目录副本
    log_root: /var/log/excel-to-diagram/staging
    state_root: /var/lib/excel-to-diagram/staging         # 心跳/发布记录/备份状态/演练报告的派生根
  services:                                     # 新增（O1/O6）：应用层 + 控制面
    backend:
      unit: meta-backend-staging.service        # <A0 核实>：现网 staging unit 名
      port: 13011                               # 与既有 health_check.base_url 端口一致
      health_path: /api/v1/health
    unified:
      unit: meta-unified-staging.service        # <A0 核实>
      port: 18081                               # staging 入口（staging_round.py:85-87 现值）
      health_path: /
    control_plane:                              # 端口/unit <A0 核实>；确认废弃的服务由 A0 结论决定去留
      log_service:        { port: 19101 }
      core_service:       { port: 19200, scheme: https, self_signed: true }   # 与既有 gw_port: 19200 同源
      observability_service: { port: 19201 }
      ops_scheduler:      { port: 19202 }
      health_supervisor:  { port: 19206 }
  health_check:                                 # 既有字段（base_url / spec22_endpoints 不动），仅新增 checks
    base_url: http://172.20.59.7:13011
    checks:
      - { name: backend,  url: http://172.20.59.7:13011/api/v1/health, expected_status: [200], timeout_s: 5 }
      - { name: frontend, url: http://172.20.59.7:18081/,             expected_status: [200, 302], timeout_s: 5 }
  isolation:                                    # 新增：Phase A 同机声明（D 阶段移除）
    shared_host: true
    risk_ack: "2026-12-17"
  # instances：保持既有语义——不声明时 resolve_instances() 隐式派生 <env>_default
  #   （tools/lib/deploy_topology.py:464-473），行为与今天一致；
  #   实例项字段严格沿用既有 InstanceDecl（id / apps / db_path / fe_port / be_port 必填整数 /
  #   host / deploy_root / apps_root / health_base_url / backend / database / dsn_env / roles），
  #   id 满足 ^[a-z][a-z0-9_]{1,39}$；无 name / weight 字段（weight 仅 D2 引入为可选）。
```

校验规则（`tools/validate_deploy_topology.py` 扩展；接入 `schema-check.yml`）：
1. staging/production 必须含 `services.backend` 与 `services.unified`（`unit` / `port` / `health_path`）；`dev`/`integration` 允许整节省略。
2. `health_check.base_url` 的 host/port 必须与 `services.backend.port`（或 `services.unified.port`）在同一 host 上一致；`health_check.checks[].url` 的 host/port 必须落在本环境 `services` 已声明的 host/port 集合内。
3. `paths.*` 必须是绝对路径，且同一事实不得双写：`paths` 中出现 `deploy_root`/`apps_root`/`db_path`/`database` 即失败（它们在顶层已有位置）；staging 与 production 的 `paths.*` 前缀不得交叉（`/opt/app/staging/...` vs `/opt/app/deployments/...`）。
4. `instances` 沿用既有校验（`InstanceDecl` 字段、`id` 正则与唯一性、`fe_port`/`be_port` 必填整数、端口与 `db_path` 不跨实例重复、同 app 只落一个实例）；**未声明允许**（隐式 `<env>_default` 是受支持语义）；出现未知字段（包括 `name` / `weight`）必须失败。
5. **跨环境隔离红线（A 阶段可告警、D 阶段强制失败）**：staging 与 production 的 `paths.backup_root`、`paths.state_root`、`paths.releases_root`、`deploy_root` 不得重叠；`host` 相同必须在 `isolation:` 显式声明 `shared_host: true` + `risk_ack: <日期>`（D 阶段移除）。
6. 继续保留现有校验：backend 枚举、sqlite/pg 字段互斥、实例 override、同目标 `(backend, database)` 唯一、带口令 DSN 扫描。
7. 新增 `--scan-all`（A6，**唯一**的环境一致性与凭据扫描器）：对 `tools/staging_round.py`、`tools/deploy_upload.py`、`tools/alert_monitor_config.json`、`docs/OPS_MANUAL.md`、`docs/DEPLOYMENT_STANDARDS.md`、`config/environment/server-prod.toml`、`.env*`（tracked）扫描明文 secret/token 公式与硬编码环境 IP/端口；命中即失败（允许清单仅限 `tests/` 夹具、`.env.example` 的 `CHANGE_ME` 占位）。`scripts/check_rules_consistency.py` 不承担此职责（见 §3.9 第 3 条）。

### 3.2 统一加载器契约（扩展既有 `tools/lib/deploy_topology.py`，不新建第二加载器）

既有加载器已提供 `DeployTarget.from_name(name)`（:403，未知环境名 fail-closed）、`resolve_instances()`（:464-473）、`health_check.base_url` 读取；本 spec 在其上**只增不改**：

- 新增只读访问器（数据来自 §3.1 新增子树）：
  - `target.paths` → 映射/对象；`deploy_root` / `apps_root` 仍由既有顶层字段提供，`paths.*` 只含新增键；新增 `target.state_dir` 派生 `state_root` 下的 `alert_monitor_heartbeat.json`、`release_history.jsonl`、`backup_status.json`、`backup_scheduler_status.json`、`drills/`（**路径只在此处派生**，其他脚本/文档不得各自拼接）。
  - `target.services` → `backend` / `unified` / `control_plane.<name>` 的 `unit`/`port`/`scheme`/`self_signed`/`health_path`。
  - `target.health_checks()` → 读 `health_check.checks`；未配置时返回空列表（`dev`/`integration` 的 `health_check: null` 合法）。
- 既有 `resolve_instances()` 语义不变：显式 `instances` 优先，否则派生 `<env>_default`；本 spec 不加 `name`/`weight`（`weight` 仅 D2 作为可选扩展字段）。
- CLI：在 `tools/lib/deploy_topology.py` 的 `__main__` 提供薄入口（或独立 `tools/lib/topology_cli.py`，二选一，二者不得各自解析 yaml）：`python -m tools.lib.deploy_topology show <env> --json`、`... get <env> <dotted.key>`（如 `health_checks`、`paths.state_root`）、`... validate`。
- 约束：
  - 加载器只读 `deploy_topology.yaml`，不读 `.env`；缺失文件/字段/环境名一律抛既有异常（fail-closed），不为新增字段发明绕过路径。
  - 消费方（全部经此入口）：`tools/staging_round.py`、`tools/deploy_upload.py`、`tools/gen_monitoring_targets.py`、`scripts/health-check.sh`（bash 侧经一次 `python -m tools.lib.deploy_topology get <env> health_checks --json` 取清单，禁止再写死端口列表）；其他脚本禁止自行 `yaml.safe_load(deploy_topology.yaml)`。
  - `tools/lib/path_resolvers.py` 保留，resolver 解析继续由既有 `get_resolver()` 负责，不由新代码重复实现。
- 测试守卫（§6，位置沿用既有 `tools/tests/`，不建 `meta/tests/tools/`）：
  - `tools/tests/test_topology_single_loader.py`：断言 `staging_round.py`/`deploy_upload.py`/`health-check.sh` 中不存在硬编码环境 IP（`172.20.59.7`）与环境端口常量（5001/8081/13011/18081/19200/9200/9101/19101/9201/9202/9206），且不直接 `yaml.safe_load(deploy_topology.yaml)`；允许 `dev`/`integration` 本机端口在 `scripts/ports.json`。
  - `tools/tests/test_topology_cli_bridge.py`：`python -m tools.lib.deploy_topology get staging health_checks --json` 输出合法 JSON 且与 yaml 一致；`staging` 未声明 `instances` 时 `resolve_instances()` 仍返回 `staging_default`。

### 3.3 产物契约：`MANIFEST.sha256`、provenance、统一打包（A7/B1）

1. **产物目录布局**（`.zip` 内容，zip 内路径固定相对根）：

```
<version>/                         # 版本名已含 deploy-v 前缀（如 deploy-v20261217_120000_001/），不再叠一层 deploy-v
├── apps/...                       # 既有打包内容（后端/元数据/迁移，按 resolver 约定）
├── frontend_dist/...              # 前端 dist（若打包）
├── PG_ARTIFACTS_VERIFIED.json     # Phase 1.5 P1-1 产出，必须存在（PG 相关产物时）
├── MANIFEST                       # 既有（build-deploy-package.sh:240-272 / .ps1:256-324）：人类可读元信息，**不作校验依据**
├── MANIFEST.sha256                # 新增：唯一完整性校验清单
└── release_manifest.json          # 新增（B1）：provenance/版本元数据
```

> 双清单关系（单一校验源）：`MANIFEST.sha256` 是**唯一**完整性校验依据；既有 `MANIFEST` 降级为供人阅读的版本/commit 摘要，任何校验器/校验脚本不得再读取 `MANIFEST` 判断完整性（两者冲突时以 `MANIFEST.sha256` 为准，且由打包核心从同一输入一次生成，避免漂移）。

2. **`MANIFEST.sha256` 格式**（与 `sha256sum` 兼容，新路径行优先、路径字典序）：

```
<64-hex-sha256>  <relative/path/from/artifact/root>\n
...
<64-hex-sha256>  MANIFEST.sha256 不包含自身（与常见工具一致）
```

- 生成：打包收尾阶段遍历产物根（不含 `.zip` 本身、不含临时文件）计算 sha256；换行统一 LF；**不得包含时间戳行**（否则不可重放）。
- 校验：`tools/lib/release_manifest.py` 提供 `build_manifest(root) -> str`、`verify_manifest(root, manifest_path) -> list[Violation]`、`verify_zip(zip_path) -> Result`；上传端（`deploy_upload.py`）在 tar/zip 前本地 `verify_manifest`，部署端（`staging_round.py` 解包后）再次 `verify_manifest`，并校验 `PG_ARTIFACTS_VERIFIED.json` 内记录的摘要与清单一致；任一不符拒绝部署并非零退出。

3. **`release_manifest.json` 最小字段（Phase B 起 CI 填写；Phase A 本地打包填 `source: "local"`）**：

```json
{
  "schema_version": 1,
  "version": "deploy-v20261217_001",
  "build": {
    "source": "ci|local",
    "commit": "<40-hex>",
    "branch": "<branch>",
    "ci_run_id": "<string|null>",
    "builder": "<workflow name|local script + host>",
    "built_at": "<ISO8601 UTC>"
  },
  "artifact": {
    "manifest_sha256": "<sha256 of MANIFEST.sha256>",
    "file_count": 123,
    "size_bytes": 456789
  },
  "compat": {
    "db_backend": ["sqlite", "pg"],
    "min_schema_version": "<string|null>",
    "migration_phase": "expand|migrate|contract|none"
  }
}
```

> 字段命名与发布记录 §3.5 的 `migration_phase` 同名同义（单一命名，禁止 `expand_contract_phase` 这类别名）。

4. **统一打包（G6）**：
   - 新建/收敛打包核心：`tools/lib/package_core.py`（文件收集、路径映射、manifest、provenance 组装、PG marker 校验调用）供 `scripts/build-deploy-package.sh` 与 `.ps1` 共用；`build-deploy-package.sh` 为 CI/权威实现，`.ps1` 只保留参数转发与本地 env 适配。
   - 版本规则统一：`deploy-v<UTC yyyymmdd_HHMMSS>_<seq3>`（或 CI run 号方案 `deploy-v<run_id>_<attempt>`）；同一 commit 在本地产物与 CI 产物必须可从 `release_manifest.json` 追溯；**不再出现 `date +%Y%m%d_001` 与时间戳+序号两套规则**。
   - `.sh` 中引用不存在的 `excel-to-diagram/` 前端目录与缺失 `migrations` 目录的分支必须修正或删除（A2 验收项，需在 Linux/CI 上实跑验证，不以本地 PowerShell 通过代替）。
   - 打包脚本必须接受 `--topology <path>`/`--env <env>`（如需读环境路径），禁止硬编码 `/opt/app/...`。
   - `PG_ARTIFACTS_VERIFIED.json` 继续由 `tools/verify_release_pg_artifacts.py` 产出（P1-1 已落地）；统一核心不得绕过它。

### 3.4 审批与门禁语义（`tools/lib/release_gate.py`，新建）

| 动作 | 必需审批变量 | 默认模式 | 缺失时行为 | 写入发布记录 |
|---|---|---|---|---|
| `staging_round.py prod-deploy` | `APPROVED_DEPLOY=1`（已有 :1466-1468，保持） | 实际执行 | exit 2 + 原因 | `approval: {deploy: true, rollback: false}` |
| `staging_round.py prod-rollback`（带 `--confirm`） | `APPROVED_ROLLBACK=1` | dry-run；`--confirm` 执行 | **exit 2**（修复 :1807-1808 fail-open） | `approval: {deploy: false, rollback: true}` |
| `staging_round.py prod-rollback`（无 `--confirm`） | 无 | dry-run 打印计划 | exit 0（不动线上） | 不写 |
| 迁移执行（PG expand/migrate/contract） | `APPROVED_MIGRATION=<phase>`（与 PG spec 对齐时并入） | dry-run | exit 2 | 记录 `migration_phase` |
| 回滚 | 同上 + 健康门控 | 执行后探活，失败则保持回滚并告警 | exit 1（但线上已回滚，需人工） | `health` + `result` |

要求：
- 审批检查集中在 `release_gate.py`（`require_approval(action, env_var, env)`），异常信息包含"缺哪个变量、怎么审批"，便于自动化与排障。
- `--confirm` 与审批变量都满足才执行；任何情况下不得仅 WARN。
- 生产密钥类变量（网关 secret、admin 凭据）缺失时，preflight 阶段即 fail-fast，不等到上传/健康探测才失败（O2）。
- 单测：`test_release_gate.py` 覆盖四种组合（无 `--confirm` 无审批 → dry-run；有 `--confirm` 无审批 → exit 2；有审批无 `--confirm` → dry-run；两者都有 → 执行 mock）；`staging_round.py` 相应分支打桩。

### 3.5 发布记录与回滚流程（O5/O9）

**记录 schema**（`release_history.jsonl`，每行一个 JSON，append-only；路径取拓扑 `paths.state_root/release_history.jsonl`，staging 与 production 各自独立）：

```json
{
  "schema_version": 1,
  "id": "<uuid4>",
  "env": "staging|production",
  "action": "deploy|rollback|migration",
  "version": "deploy-v20261217_001",
  "previous_version": "deploy-v20261216_003",
  "commit": "<40-hex>",
  "artifact_sha256": "<sha256 of MANIFEST.sha256>",
  "operator": "<os user / agent id>",
  "approval": { "deploy": true, "rollback": false, "migration": null },
  "db_backend": "sqlite|pg",
  "db_forward_only": true,
  "migration_phase": "expand|migrate|contract|none",
  "health": { "passed": true, "checks": [{"name":"backend","status":200,"ok":true}], "attempts": 1 },
  "result": "success|failed|rolled_back",
  "started_at": "<ISO8601 UTC>",
  "finished_at": "<ISO8601 UTC>",
  "notes": "<string>"
}
```

**回滚流程（`prod-rollback` 改造，A4）**：
1. 默认 dry-run：解析 `--to <version>`（必填；`--to last-good` 允许取发布记录中最近一次 `result=success` 的版本），打印将回退的组件清单（前端 dist、后端 apps、resolver、服务重启清单、DB 兼容声明），不产生任何副作用。
2. `--confirm` + `APPROVED_ROLLBACK=1` 才执行；缺审批 exit 2。
3. 执行前校验：目标版本产物清单 `MANIFEST.sha256` 可校验（对保留的 `.bak`/版本目录）；DB 版本兼容性——若发布记录中 `migration_phase` ∈ {contract} 且不确定旧代码兼容，则要求显式 `--allow-db-forward-only` 并在记录中留痕（默认拒绝，fail-closed）。
4. 执行：恢复前端 dist（`frontend_dist_root` 由拓扑取）+ 后端 apps（`.bak_<stamp>` 或版本目录）+ resolver 切换 + `systemctl restart`（后端与 unified 均按拓扑 `services.*.unit`）；不再只恢复 `.bak` + 重启 `meta-backend`（修复 :1847）。
5. 回滚后健康门控：按拓扑 `health_check.checks` 探活（失败次数/间隔阈值见 §3.6 单点定义），失败则保持已回滚状态 + 写记录 `health.passed=false` + 触发告警（不二次自动切换，避免抖动循环）。
6. 写记录 `action=rollback`, `result=success|failed`, `health`。
7. 演练（A4 验收）：staging 实跑一次"部署 → 回滚 → 校验"，产出记录行；生产只做 dry-run 验证与经审批的真实滚一次（若运维窗口不允许，至少以 staging + mock 测试证据替代并在门禁说明）。

**DB 不回滚原则**：回滚不执行任何 down migration；若某次发布包含不可逆 contract 迁移，发布记录写入 `migration_phase=contract` 后，回滚工具默认拒绝（需显式 `--allow-db-forward-only`）。这与 PG spec 的 expand-contract 契约一致。

### 3.6 健康门控与自动回退（B2）

> 阈值常量单点定义（本节是唯一出处，其他章节/脚本只引用不复写数值）：`HEALTH_GATE_MAX_ATTEMPTS = 5`（连续失败次数）、`HEALTH_GATE_INTERVAL_S = 10`（探测间隔秒）；定义在 `tools/lib/health_gate.py` 模块级常量，可经拓扑 `health_check.gate` 或环境变量覆盖。

- 部署/回滚统一调用 `tools/lib/health_gate.py`（新建；`staging_round.py` 现有的 admin 登录探活迁移为按拓扑 `health_check.checks` + 关键 API 探活；admin 凭据从 env 注入，不再硬编码 :1107/:1184）。
- 探针分两层：① 拓扑 `health_check.checks`（入口 200/302）；② `critical_api_checks`（可由拓扑可选配置，如 `/api/v1/system/database/metrics/prometheus` 返回 200、登录/基础列表接口返回 200），避免仅首页 200 但 API 故障的假绿。
- 自动回退：部署流程末尾 `health_gate` 连续失败 → 记录 `result=failed` → 自动调用回滚逻辑回到 `previous_version`（无需再人工审批，因为这是"部署事务的一部分"，审批已在部署前取得；记录 `notes=auto-rollback after health gate failure`）。若自动回退后仍不健康 → 告警并退出非零。
- 测试：`test_health_gate.py`（mock HTTP server 模拟先坏后好、持续坏、超时、非期望状态码四种场景）+ `test_auto_rollback_flow.py`（mock 执行器断言调用顺序与记录字段）。
- Phase B 双槽/蓝绿（B3）：前端/后端采用版本目录 + 当前指针（`releases_root/versions/<v>` + `current` 符号链接或反代权重），staging 先行；生产在 B3 验收后按 one-box → 权重切换 → 全量（研究 §3.4/§6.2），默认仍可开关回退到单槽模式。

### 3.7 告警与监控（A5 / C1–C2）

**A5 告警恢复（G9）**：
1. 重建计划任务 `\yonaa_alert_monitor`（`tools/alert_task_register*.ps1/.xml` 路径按现网校正；参数含脚本路径、拓扑/env 文件、心跳路径），并验证任务实际存在且最近一次运行成功（`schtasks /query /tn \yonaa_alert_monitor /v` 或等价证据落盘到 `var/evidence/`）。
2. **心跳自检**：`tools/alert_monitor_v0760.py` 每轮成功/失败都写 `alert_monitor_heartbeat.json`：`{"last_success_at": ..., "last_attempt_at": ..., "consecutive_failures": n, "alerts_sent": n}`（路径由 `deploy_topology.py` 的 `target.state_dir` 派生为 `<paths.state_root>/alert_monitor_heartbeat.json`，可经 `ALERT_HEARTBEAT_PATH` 覆盖）。
3. **反向告警**：独立于告警脚本本身的检查——由 Prometheus 的 `absent()`/staleness 告警或在监控机上的 cron/计划任务检查心跳文件 mtime > `2 × alert.interval_sec`（真源 = `tools/alert_monitor_config.json` 的 `alert.interval_sec`，当前 300s；**不得**在其他位置写死 600s）→ 通过**不同通道**（如直接飞书 webhook / 另一机器人 / 邮件）报警；并做一次"模拟失联"演练（停掉告警任务或写旧心跳）验证反向告警可送达，证据留存到演练报告。A5 同步把脚本内 `HEARTBEAT_INTERVAL_SEC` 等重复常量收敛为读取 `alert.interval_sec`。
4. **告警通道凭据**（`tools/alert_monitor_config.json`）：现状**已是占位符**（`im.lark_app.*` 为 `<从环境变量 LARK_APP_ID 读取>` 等、其余通道 webhook 为 `<替换>` 占位），不含明文 token；但 `tools/alert_monitor_v0760.py` 中未见读取 `LARK_APP_ID`/`LARK_APP_SECRET`/`LARK_CHAT_ID` 的代码（A5 需核实并补齐 `os.environ` 读取），占位字符串不得被当作凭据使用。A5 要求：[脚本] 从 env 读取已启用通道的凭据，缺失即 fail-fast 并写心跳失败状态；[config] 启用通道（`im.default`）与其读取的 env 名一一对应，新增通道沿用 `<从环境变量 ... 读取>` 同一约定。
5. 控制面（log_service/core_service/observability_service/ops_scheduler/health_supervisor）纳入 `scripts/health-check.sh`（经拓扑探针）与告警：控制面端口未监听 → 告警（按严重度降级为 S2/S3，但必须可见）。

**A 阶段监控对齐（G10）**：
- `config/monitoring/prometheus.yml` 的 target 列表改为"模板/生成"来源：新增 `tools/gen_monitoring_targets.py`（读拓扑生成 targets 片段），并在 `schema-check`/CI 中以 `--check` 防漂移；同时清理旧端口（`8080`、`9091` 等需逐项确认是否仍有效，失效即删除并在文档说明）。
- 反向告警规则写入 `config/monitoring/prometheus-alerts.yml`：`AlertMonitorHeartbeatStale`（心跳文件 staleness/absent）、`ControlPlaneServiceDown`（控制面 target down）。

**C 阶段补齐（G10/G9 的运营闭环）**：
- 通用 `/metrics`（Prometheus 文本格式或 OTel exporter）：后端（请求量/延迟/错误率/DB 连接与迁移状态）、前端入口（由 unified/反代导出请求指标）、反代（upstream 状态）、控制面（自监控）；保留现有 DB 指标端点。
- SLI/SLO 最小集（§3.11）：入口可用性、API 错误率、API P95 延迟、备份成功率、迁移成功率；用多窗口 burn-rate 告警替代纯阈值告警。

### 3.8 备份与恢复闭环（A9 / C3）

1. **安装生效校验**：`scripts/backup-scheduler.sh` 安装后必须：写 `/etc/cron.d/excel-to-diagram-backup` → 重载 cron（若需要）→ 校验文件权限（0644, root）与内容 → 记录安装时间与校验结果到 `paths.state_root/backup_scheduler_status.json`；提供 `--check` 只读校验模式（CI/巡检调用）。
2. **失败告警**：`scripts/backup.sh` 每次运行写 `backup_status.json`（`last_success_at`、`last_failure_at`、`last_artifact`、`size_bytes`、`sha256`、`backend`、`retention`、`offsite_copied`）；告警监控读取该文件：超过预期周期无成功记录（默认 > 26h 无 full / > 2h 无 hourly db）或最近失败 → 告警。
3. **异地/异目录副本**：备份完成后拷到 `paths.backup_offsite_root`（Phase A 为同机异目录并可选配置 scp/rsync 到外部目标；Phase D 强制异机）；副本同样写 `sha256` 并校验。
4. **周期恢复演练**：`scripts/recover_db.py --drill` 已支持 SQLite 与 PG（P1-3）；新增 `--drill --report <path>` 写演练报告 JSON（实际恢复耗时、校验结果、RTO 实测、RPO 实测=最近成功备份的时间间隔），cron/计划任务按季度（或月度）执行并归档到 `var/drills/`；首次演练必须在 GA5 前完成（staging 环境）。
5. 目标（O7）：过渡期 RTO ≤ 4h、RPO ≤ 1h；Phase D 结合 PG PITR 收紧并在 SLO 文档更新。

### 3.9 文档、密钥与开发链治理（A6）

1. **密钥清零**：`tools/staging_round.py:83`、`:1107`、`:1184` 的网关 secret/admin 凭据改为环境变量（`STAGING_ROUND_GATEWAY_SECRET`、`OPS_ADMIN_USER`/`OPS_ADMIN_PASSWORD` 等，具体名在 A6 落地后写入 `docs/DEPLOYMENT_STANDARDS.md` 的"环境变量清单"）；`docs/DEPLOYMENT_STANDARDS.md:661` 与 `docs/OPS_MANUAL.md:74` 的默认 secret/token 公式改为占位说明"由部署环境注入"；`.env.example` 仅保留 `CHANGE_ME`；本地未提交 `.env` 不纳入版本库（`.gitignore` 校验）。
2. **文档校正/废弃**：
   - `docs/OPS_MANUAL.md`：端口/路径/服务清单以拓扑为真源重写或加"以 `deploy_topology.yaml` 为准"并列出生成方式；
   - `scripts/README.md`：删除 3011 与 `D:\filework\worktrees\release-prep` 过期引用；
   - `config/environment/server-prod.toml`：加 `DEPRECATED` 头或与拓扑映射说明（若仍被某脚本读取，明确唯一读取方与迁移计划）；
   - `docs/AGENT_INFRA.md`、`scripts/_v33_state.py`、`scripts/deploy_v33_hook.py`、`scripts/pm_verify.py`、`release-sync-workflow.md`、`development-workflow.md`：`release-prep`/端口 3011 链路对齐到实际 worktree 模型或标废弃（保留 `PM_GATE` 语义时必须指向存在路径）。
3. **守卫分工（不重叠）**：环境端点/硬编码/明文凭据扫描**只**由 `tools/validate_deploy_topology.py --scan-all` 负责（§3.1 第 7 条，白名单：历史事故文档、`.env.example`、本目录 spec/research）；`scripts/check_rules_consistency.py` 只保留文档死链/索引/过期引用检查，**不**新增端点一致性校验（避免双校验器各自维护白名单）；测试 `tools/tests/test_no_hardcoded_env_facts.py` 作为长期守卫，经 `python d:\filework\test.py --file <path>` 执行。
4. **开发链一致性（G12/P1 延续）**：`scripts/agent_bootstrap.ps1` 保持现行为；`docs/AGENT_INFRA.md` 所述多 Agent 槽位与 `scripts/ports.json`/`service_manager.py` 对齐；不新增第二套 worktree 规范。

### 3.10 CI 与发布链（B1）

`.github/workflows/` 新增：
1. `build-package.yml`：触发（`workflow_dispatch` + 版本 tag/主干 CI 成功）；步骤：checkout（记录 commit）→ 现有测试门禁（复用 `tests.yml` 必要 job）→ `python -m tools.lib.package_core build ...`（Linux，`.sh` 权威）→ 生成 `MANIFEST.sha256` + `release_manifest.json` → 上传 artifact（保存 ≥ 90 天；生产晋升用 artifact 与 sha256 记录在发布记录中）。
2. `verify-package.yml`（或整合进同一 workflow 的独立 job）：下载 artifact → `verify-package`（`release_manifest` 校验 + `PG_ARTIFACTS_VERIFIED` 校验）→ 输出校验结论；失败阻断晋升。
3. 发布执行器（`staging_round.py` / 后续统一 `tools/release.py`）在 Phase B 必须校验 `release_manifest.build.source == "ci"` 且 `ci_run_id` 非空（生产晋升红线；staging 允许 `local` 但记录来源）。
4. 包体从本地 `.zip` 上传 vs CI artifact 下载：B1 可保留现有 `deploy_upload.py` 上传通道，但产物必须来自 CI 下载；目标是"同一 sha256 在 staging/prod 一致"。

### 3.11 Feature flag、迁移门禁与 C/D 阶段契约

- **Feature flag（B4）**：最小实现 = 已有配置/元数据机制可承载的 DB 表 `feature_flags`（`key` 唯一、`enabled` 默认 false、`scope`/`tenant_id` 可空、`updated_by`/`updated_at`、变更审计走 `audit_log`）；读取集中在 `meta/core/feature_flags.py`（带短 TTL 缓存与默认关闭）。高风险切换（RLS 强制、PG 默认切流、双槽切换）必须以 flag 守护。表结构与迁移由 PG spec 的迁移生成器产出（不手写 schema）。
- **迁移 expand-contract 门禁（B4）**：`release_manifest.json` 的 `compat.migration_phase` 与发布记录 `migration_phase` 必填（同名同义，§3.3/§3.5）；CI/发布前检查：若 `contract` 阶段迁移存在，必须确认前一版本代码已不引用被删除列/表（用测试/生成器检查或人工评审记录）；`staging_round.py` 在部署前读取该字段并在发布记录中留痕。
- **SLO/事故闭环（C）**：最小 SLI/SLO 文档（新建 `docs/SLO.md`）：入口可用性 99.5%（过渡期）、API 可用性 99.5%、P95 < 1s、备份成功率 99%、迁移成功率 100%（staging/prod 分别跟踪）；burn-rate 告警（长窗口 1h/6h + 短窗口 5m/30m 组合）；事故分级 S1（数据/租户越权）/S2（服务不可用）/S3（功能退化）、EOC 可无授权止损、值班响应 SLA（S1 15min / S2 1h / S3 下一工作日）、无责复盘模板（沿用 `docs/postmortems/` 新增模板）与行动项跟踪（owner/期限/验证）；DiRT 演练报告模板（新建 `docs/drills/TEMPLATE.md`，记录场景、实际 RTO/RPO、发现、行动项），演练至少季度一次（备份恢复 + 回滚 + 单主机故障模拟）。
- **环境隔离与多实例（D）**：
  - D1：staging/prod 拆独立主机（或独立网络命名空间 + 独立数据/凭据）；拓扑 `host` 不同即校验通过；迁移切换前需在拓扑 `isolation.shared_host: false`。
  - D2：`InstanceDecl` 新增可选 `weight` 字段（本 spec 首次引入）并启用 `instances` 多实例（≥2）+ 反代 LB + 滚动（K8s RollingUpdate 或脚本化逐实例替换，maxUnavailable=0 或 1 按实例数）；槽位/健康门控沿用 B2。
  - D3：PG 主备 / PITR（若已切 PG；与 PG spec Phase 4 对齐）/ 异地备份；备份脚本后端分派已有（P1-3）。
  - D4：bulkhead/cell 预留：拓扑预留 `routing:`（按域/租户分片键）只建模不启用。
  - D5：DORA 四指标（部署频率、变更前置时间、变更失败率、恢复时间）+ 返工率，从 `release_history.jsonl` + git + 事故记录按月脚本汇总输出 `var/metrics/dora-YYYY-MM.json` 与月度回顾。
- **多 Agent 槽位（已有 P1-4）**：本 spec 不改槽位逻辑；仅在 §5 守卫检查 `scripts/ports.json` 仍是本机端口唯一真源。

---

## 4. 验收门禁（可复现命令 + 证据）

> 约定：命令在仓库根 `d:\filework\excel-to-diagram` 执行；测试统一经 `python d:\filework\test.py --file <path>` 或 `--single <path>`（**禁直接 pytest，L1**）；证据文件落到 `var/evidence/<gate>/<date>.log`（或研究/演练目录），并附在 PR/提交说明。

| 门禁 | 判定条件 | 可复现命令/检查 | 证据 |
|---|---|---|---|
| **GA1 拓扑驱动** | 执行器/健康检查/监控不再硬编码环境事实；拓扑校验通过；schema 含应用层与控制面 | `python tools/validate_deploy_topology.py`；`python -m tools.lib.deploy_topology validate`；`python d:\filework\test.py --file tools/tests/test_topology_single_loader.py` | 命令 exit 0 + 测试通过日志；grep 守卫报告（命中 0） |
| **GA2 打包统一 + 清单** | 单一打包核心；产物含 `MANIFEST.sha256` + `PG_ARTIFACTS_VERIFIED.json`；`sha256sum -c` 通过；两端重验 | Linux/CI 或 WSL：`bash scripts/build-deploy-package.sh --help` 与一次构建；`python -m tools.lib.release_manifest verify <dir>`；`python d:\filework\test.py --file tools/tests/test_release_manifest.py` | 构建日志 + `MANIFEST.sha256` 样例 + 校验输出；`.sh` 实跑记录（不可仅用 PowerShell 替代） |
| **GA3 回滚门禁 + 健康门控** | 缺 `APPROVED_ROLLBACK` 的 `--confirm` 回滚 exit≠0；回滚覆盖 dist+后端+unified；健康门控失败自动回退留痕；staging 演练成功 | `python d:\filework\test.py --file tools/tests/test_release_gate.py` 与 `--file tools/tests/test_health_gate.py`；staging：`python tools/staging_round.py prod-rollback --to last-good --confirm`（**不带审批**应 exit 2）；演练：部署→回滚→verify（staging 真实或明确的 mock 证据） | 测试输出；exit code 2 记录；发布记录 JSONL 行（含 `action=rollback`、`health`） |
| **GA4 告警链路存活** | 计划任务存在且最近成功；心跳文件持续更新；模拟失联触发反向告警；控制面纳入健康检查 | `schtasks /query /tn \yonaa_alert_monitor /v`（输出存档）；读心跳文件 mtime 与 `consecutive_failures=0`；模拟失联演练脚本（停任务/写旧心跳）→ 反向告警送达截图/消息 ID | 任务查询输出、心跳 JSON、演练报告与告警送达证据 |
| **GA5 备份闭环** | cron 已安装且校验通过；备份状态文件最新成功；失败/超时能告警；异地副本存在且 sha256 匹配；staging 一次 `recover_db.py --drill --report` 成功 | 部署主机：`bash scripts/backup-scheduler.sh --check`；读 `backup_status.json`；`sha256sum` 比对本机与异地副本；`python scripts/recover_db.py --drill --report var/drills/<date>.json` | 校验输出、状态 JSON、演练报告含实际 RTO/RPO |
| **GA6 密钥/文档清零** | 明文 secret 扫描 0 命中；过期文档已校正/标废弃；拓扑一致性检查通过 | `python tools/validate_deploy_topology.py --scan-all`（唯一端点/凭据扫描器）；`python scripts/check_rules_consistency.py --strict`（仅文档死链/索引）；`python d:\filework\test.py --file tools/tests/test_no_hardcoded_env_facts.py` | 扫描输出（0 命中）、`git diff --stat` 文档清单 |
| **GB1 CI 唯一产物** | `build-package.yml` 产出含 `MANIFEST.sha256` + `release_manifest.json`（`source=ci`）的 artifact；`verify-package` 通过；staging/prod 晋升的 `artifact_sha256` 一致 | GitHub Actions 运行链接 + 下载 artifact 后 `python -m tools.lib.release_manifest verify`；发布记录中 `artifact_sha256` 比对 | CI run URL、artifact 校验日志、两条发布记录 |
| **GB2 自动回退 + 双槽** | 注入健康检查失败触发自动回退并留痕；staging 双槽/蓝绿切换可用且可关回单槽 | 测试 `test_auto_rollback_flow.py`；staging 演练注入失败（模拟 `/health` 500）观察自动回退；发布记录 `notes` 含 auto-rollback | 测试日志、发布记录、演练报告 |
| **GB3 迁移门禁** | `release_manifest.json` 与发布记录必填 `migration_phase`（同名同义）；`contract` 阶段需兼容性检查通过 | `python d:\filework\test.py --file tools/tests/test_release_manifest.py`；发布前检查脚本输出 | 发布记录中 `migration_phase` 与检查输出 |
| **GB4 Feature flag** | `feature_flags` 表 + 读取模块 + 默认关闭 + 审计 + 高风险开关接入 | `python d:\filework\test.py --file meta/tests/service/test_feature_flags.py`（具体路径按落地调整） | 测试输出 + 表结构迁移记录 |
| **GC1 SLO/告警** | `/metrics` 可用；SLI/SLO 文档与 burn-rate 规则上线并可触发；控制面被监控 | `curl.exe http://<backend>/metrics`（或 `/api/v1/system/database/metrics/prometheus` 保留）；Prometheus rule check；演练触发 burn-rate 告警 | 响应样例、规则检查输出、告警送达证据 |
| **GC2 事故与演练闭环** | 事故分级/EOC/值班 SLA/复盘模板落地；至少一次季度 DiRT 演练报告含实际 RTO/RPO 与行动项跟踪 | 文档评审 + 演练报告 `docs/drills/<date>.md` + 行动项清单状态 | 评审记录、演练报告、行动项闭环记录 |
| **GD1 环境隔离** | staging/prod host 不同（或隔离网络/独立数据凭据）；拓扑校验 `isolation` 通过 | `python -m tools.lib.deploy_topology show production --json` 与 staging 对比；失效注入演练（停 staging 主机不影响 prod） | 拓扑输出、演练记录 |
| **GD2 多实例/滚动** | ≥2 实例 + LB；滚动更新期间可用性不中断；健康门控沿用 | 拓扑 `instances` 配置 + 滚动演练（探活连续成功） | 拓扑输出、演练记录 |
| **GD3 数据层高可用** | PG 主备/PITR/异地备份就绪（按 PG spec）；恢复演练通过 | 备库切换演练报告、PITR 验证报告 | 报告 |
| **GD4 DORA 度量** | 四指标 + 返工率月度可查 | 生成 `var/metrics/dora-YYYY-MM.json` 并复查 | 月度报告 |

---

## 5. 任务分解（按阶段；标 `(已完成·未提交)` 的为 Phase 1.5 P1，不在本轮重复实现）

### Phase A：止血一致性（首批，按依赖顺序）

| 任务 | 内容 | 涉及文件（改/新建） | 依赖 | 验收 |
|---|---|---|---|---|
| **A0** | 基线盘点确认：现网 systemd unit 名、控制面真实端口/状态、staging/prod 实际目录（只读，必要时 SSH 核实），写入 `var/evidence/ga0-baseline.json` | 无代码改动 | — | 证据文件存在，覆盖 §1.2 所有服务与路径 |
| **A1** | 拓扑 schema 扩展 + 校验器扩展 + **扩展既有** `tools/lib/deploy_topology.py` 加载器（新增访问器 + 薄 CLI） | `tools/config/deploy_topology.yaml`、`tools/validate_deploy_topology.py`、`tools/lib/deploy_topology.py`（扩展） | A0 | GA1；`validate_deploy_topology.py` 与 `python -m tools.lib.deploy_topology validate` exit 0 |
| **A2** | 发布执行器读拓扑 + 去硬编码 + 密钥外部注入：`staging_round.py` 全面改为经 `deploy_topology.py` 取 host/port/path/resolver/服务 unit/健康探针；网关 secret/admin 凭据改 env 注入并 fail-fast；`deploy_upload.py` 读拓扑目标与路径；`staging_round.py:1807-1808` 审批改 fail-closed + 回滚覆盖 dist/后端/unified（可拆 A2 与 A4 两步提交） | `tools/staging_round.py`、`tools/deploy_upload.py`、`tools/lib/release_gate.py`（新）、`tools/lib/health_gate.py`（新，Phase B 前可先内置基础版） | A1 | GA1、GA3 的 gate 部分；history 记录写入 |
| **A3** | 多实例预留只补校验（保持隐式 `<env>_default` 语义，不加 `name`/`weight`）+ 多 Agent 槽位/本机端口守卫（不改槽位逻辑，只防漂移） | `deploy_topology.yaml`（必要时补注释/校验规则）、`tools/validate_deploy_topology.py`、守卫测试 | A1 | `python -m tools.lib.deploy_topology validate` exit 0；守卫测试通过 |
| **A4** | 回滚改造：`prod-rollback` fail-closed + 覆盖前端 dist/后端 + 健康门控 + `release_history.jsonl` 记录 + `--to last-good` + staging 演练 | `tools/staging_round.py`、`tools/lib/release_gate.py`、`tools/lib/health_gate.py`、发布记录文件（部署主机） | A2 | GA3；staging 演练报告 |
| **A5** | 告警恢复：重建 `\yonaa_alert_monitor` + 心跳状态文件 + 反向告警 + 控制面健康纳入 + 核实并补齐 `alert_monitor_v0760.py` 对 `LARK_APP_ID`/`LARK_APP_SECRET`/`LARK_CHAT_ID` 等 env 的读取（缺失 fail-fast）+ 脚本重复常量收敛为 `alert.interval_sec` | `tools/alert_monitor_v0760.py`、`tools/alert_monitor_config.json`、`tools/alert_task_register*.ps1/.xml`、`scripts/health-check.sh`（经拓扑）、Prometheus alert rules（可与 A8 合并） | A1 | GA4 |
| **A6** | 密钥/文档治理：清零明文 secret/公式；校正/废弃过期文档与 release-prep/3011 链路；`validate_deploy_topology.py --scan-all` 扩展扫描全部范围（`check_rules_consistency.py` 保持只查文档一致性，不改） | `tools/staging_round.py`、`docs/DEPLOYMENT_STANDARDS.md`、`docs/OPS_MANUAL.md`、`scripts/README.md`、`config/environment/server-prod.toml`、`docs/AGENT_INFRA.md`、`scripts/_v33_state.py`、`scripts/deploy_v33_hook.py`、`scripts/pm_verify.py`、`.trae/rules/scenarios/2-deploy/release-sync-workflow.md`、`.../5-development/development-workflow.md`、`tools/validate_deploy_topology.py` | A1 | GA6 |
| **A7** | 统一打包：`tools/lib/package_core.py` + `tools/lib/release_manifest.py`、两打包脚本共用核心与版本规则、`.sh` 失效目录修复、`MANIFEST.sha256` 生成与两端重验 | `scripts/build-deploy-package.{sh,ps1}`、`tools/lib/package_core.py`（新）、`tools/lib/release_manifest.py`（新）、`tools/deploy_upload.py`、`tools/staging_round.py`、`tools/verify_release_pg_artifacts.py`（只复用不改语义） | A1（可与 A2 并行） | GA2 |
| **A8** | 监控 target 对齐：`tools/gen_monitoring_targets.py` 从拓扑生成/校验 Prometheus targets；清理旧端口；心跳/控制面告警规则 | `config/monitoring/prometheus.yml`、`config/monitoring/prometheus-alerts.yml`、`tools/gen_monitoring_targets.py`（新） | A1、A5 | GA1 + Prometheus target 全 UP（在可连监控环境验证） |
| **A9** | 备份闭环：`backup-scheduler.sh --check` + 安装生效校验；`backup.sh` 写 `backup_status.json` + 异地副目录 + sha256；告警读取状态；staging restore drill 报告 | `scripts/backup-scheduler.sh`、`scripts/backup.sh`、`scripts/recover_db.py`、告警监控脚本 | A1 | GA5 |
| **A10** | 长期守卫测试：`test_topology_single_loader.py`、`test_release_manifest.py`、`test_release_gate.py`、`test_health_gate.py`、`test_no_hardcoded_env_facts.py`（接入 `test.py` 测试清单；只加必要测试，不新建冗余套件） | `tools/tests/`（新测试文件，与既有 `test_deploy_topology_instances.py` 同目录） | A1–A7 | 通过 `python d:\filework\test.py --file ...` 全绿 |

> Phase A 完成定义：GA1–GA6 全部有证据；G1/G2/G6/G8（门禁部分）/G9/G11（校验/告警/异地）/G12 关闭；G5 部分关闭（清单已有，provenance 留 B）；G3/G4 只补校验/建模（不改变隐式单实例语义），主机拆分与多实例启用留待 D。

### Phase B：可靠发布

| 任务 | 内容 | 涉及 | 依赖 | 验收 |
|---|---|---|---|---|
| **B1** | CI `build-package.yml` + `verify-package`：Linux 权威打包、`release_manifest.json` provenance（commit/run_id/artifact sha256）、artifact 上传与下载校验 | `.github/workflows/build-package.yml`（新）、`.github/workflows/verify-package.yml`（新或合并）、`tools/lib/package_core.py` | A7 | GB1 |
| **B2** | 健康门控完善 + 自动回退：`health_gate.py` 接入部署事务尾部；失败自动回滚上一已知良好版本并写记录；critical API 探活 | `tools/staging_round.py`、`tools/lib/health_gate.py`、`tools/lib/release_gate.py` | A2/A4 | GB2（测试 + staging 演练） |
| **B3** | 双槽/蓝绿（staging 先行）：`releases_root/versions/<v>` + current 指针或反代权重；切换/回切流程；生产后置 | `tools/staging_round.py`、`deploy_topology.yaml`（`releases_root` 已预留）、反代配置模板 | B2 | staging 切换演练 + 可回退单槽 |
| **B4** | 迁移 expand-contract 门禁 + 轻量 feature flag：manifest `compat.migration_phase` 字段校验；`feature_flags` 表与 `meta/core/feature_flags.py`；高风险开关接入（RLS 强制/PG 切流/双槽） | `meta/schemas/*.yaml`（新表由生成器产出）、`meta/core/feature_flags.py`（新）、`tools/lib/release_manifest.py`、`tools/staging_round.py` | B1、A7 | GB3、GB4 |
| **B5** | 发布记录与审计归一：旧 `.staging_rounds`、`.prod_deploy_history.json` 只读兼容；发布查询命令（`release_history.jsonl` 查询/最近良好版本判定） | `tools/staging_round.py`、`tools/lib/release_history.py`（新或并入 release_gate） | A4 | 记录 schema 单测 + 查询输出 |

### Phase C：可观测与运营闭环

| 任务 | 内容 | 依赖 | 验收 |
|---|---|---|---|
| **C1** | 通用 `/metrics`（后端/前端入口/反代/控制面）+ 结构化日志与 trace_id 贯穿（OTel 可选实现，先指标与结构化日志最小集） | A8 | GC1 指标部分 |
| **C2** | SLI/SLO 文档 + burn-rate 告警 + 看板 | C1 | GC1 规则/看板 |
| **C3** | 事故分级/EOC/值班 SLA/无责复盘模板/行动项跟踪；DiRT 周期演练制度 + 首轮演练（备份恢复/回滚/主机故障）+ RTO/RPO 记录 | A9 | GC2 |
| **C4** | 监控控制面与监控自身（监控监控系统） | A5、A8 | 控制面停服可被告警 |

### Phase D：隔离与高可用

| 任务 | 内容 | 依赖 | 验收 |
|---|---|---|---|
| **D1** | staging/prod 独立主机（或隔离网络 + 独立数据/凭据）；拓扑 `isolation` 生效 | A6 | GD1 |
| **D2** | 启用多实例 + 反代 LB + 滚动更新（沿用健康门控/发布记录） | B2/B3 | GD2 |
| **D3** | 数据层高可用（PG 主备/PITR/异地备份；与 PG spec Phase 4 对齐） | PG spec Phase 4 | GD3 |
| **D4** | bulkhead/cell 路由预留建模（只建模不启用） | D1/D2 | 拓扑预留字段 + 文档 |
| **D5** | DORA 四指标 + 返工率自动汇总（`release_history.jsonl` + git + 事故记录）与月度回顾 | B5、C3 | GD4 |

---

## 6. 测试与守卫（长期防回归）

| 守卫 | 断言 | 运行方式 |
|---|---|---|
| `test_topology_single_loader.py` | 执行器/上传/健康检查/Prometheus 生成器中无硬编码环境 IP/端口/路径；均经 `tools/lib/deploy_topology.py` | `python d:\filework\test.py --file tools/tests/test_topology_single_loader.py` |
| `test_no_hardcoded_env_facts.py` | 文档/脚本/配置（tracked）中无明文 secret/token 公式、无与拓扑冲突的端点（与 `validate_deploy_topology.py --scan-all` 共用逻辑，不另建第二套白名单）；白名单仅 `.env.example`、历史事故文档、spec/research | `--file tools/tests/test_no_hardcoded_env_facts.py` |
| `test_release_manifest.py` | manifest 生成稳定（无时间戳）、篡改文件/缺失文件被检出、zip 校验、`PG_ARTIFACTS_VERIFIED.json` 纳入校验 | `--file tools/tests/test_release_manifest.py` |
| `test_release_gate.py` | 审批/`--confirm` 四组合矩阵；缺失审批 exit 2 且不产生副作用（mock） | `--file tools/tests/test_release_gate.py` |
| `test_health_gate.py` / `test_auto_rollback_flow.py` | 健康探针超时/非期望码/先坏后好/持续坏；自动回退调用顺序与记录字段 | `--file tools/tests/test_health_gate.py`（等） |
| `test_deploy_topology_instances.py`（扩展现有，不新建套件） | 扩展校验规则 1–7 正反例（含 `paths` 双写拒绝、跨环境路径重叠拒绝、`shared_host` 显式声明、`instances` 隐式 `<env>_default` 保持、`weight` 未知字段拒绝） | `--file tools/tests/test_deploy_topology_instances.py`（与 `validate_deploy_topology.py` 共用逻辑） |

> 守卫测试只新增必要文件，统一放在**既有测试目录 `tools/tests/`**（同目录已有 `test_deploy_topology_instances.py`、`test_p0_fixes_20260918.py`、`test_app_deploy_topology_20260926.py`；`meta/tests/tools/` 不存放测试）；测试登记与后端/标记按 `docs/testing/README.md`（`env_flags.py`）约定；不得把测试加入 E2E 必需浏览器流程。CI：`schema-check.yml` 继续跑拓扑校验，`tests.yml` 需按实际测试发现规则确认 `tools/tests/` 已被纳入（覆盖不到则在测试清单补登记）。

---

## 7. 非目标、风险与开放问题

### 7.1 非目标（本期不做）

- 不引入 Kubernetes/Argo CD/Spinnaker 等完整平台编排；不迁移到托管云服务；不追求多区域容灾。
- 不做全量 ORM、不重写迁移历史（属 PG spec）；不在本 spec 重新定义 RLS/多后端契约。
- 不在 Phase A 做主机拆分（属 D）；不在 Phase A/B 启用多实例（D 才启用；A/B 保持既有隐式 `<env>_default` 语义，只补校验）。
- 不修改本机多 Agent 槽位模型（`scripts/ports.json`/`service_manager.py` 语义保持不变，仅加守卫）。
- 不自动执行生产真实部署/回滚；真实演练须人工在窗口内执行。

### 7.2 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 拓扑 schema 扩展破坏既有调用方/校验器 | 部署预检失败 | 只增不改既有字段语义；`deploy_topology.py` 既有读取路径（顶层字段/`health_check`/隐式 `<env>_default`）不作破坏性改动；先跑 `validate_deploy_topology.py` 与现有 `tools/tests/` 测试；A1 小步提交 |
| 回滚 fail-closed 改变现有操作习惯 | 紧急回滚被阻塞 | 审批变量在 runbook 中固定命令模板；`--to last-good` 减少人工选点；演练验证；异常信息给出可复制命令 |
| `.sh` 打包无法在本地 Windows 验证 | 修复假阳性 | A7 验收要求在 Linux/CI 或可用的 WSL 实跑；在 GA2 证据中强制 `.sh` 构建记录 |
| 心跳/反向告警本身依赖同一条链路 | 反向告警也失效 | 反向检查独立于告警脚本（不同通道/不同进程），并做模拟失联演练（GA4） |
| 密钥外置后部署主机 env 管理缺失 | 部署 preflight 失败 | A0 盘点现有 `.env`/systemd EnvironmentFile；A6 在 runbook 写清变量名与注入位置；不把真实值入库 |
| 备份异地副目录同机 | 主机损坏仍丢备份 | A 阶段明确"异目录仅为逻辑副本"，D1 前补异机/外部目标；文档与状态字段区分 `offsite_root` 是否异机 |
| 演练/文档工作量被跳过 | 门禁形同虚设 | 每条门禁绑定证据文件；Phase A 完成定义要求 GA1–GA6 全部有证据，缺证据不算完成 |
| 文档与守卫误报 | 阻塞 CI | 白名单仅限明确的历史/夹具/示例；守卫扫描范围集中在部署与运维相关目录，逐条评审后启用 |

### 7.3 开放问题（评审时确认）

1. 控制面服务（observability_service/ops_scheduler/health_supervisor，自 2026-07-14 未监听）是**恢复**还是**标废弃**？本 spec 默认 A0 盘点后：仍需要的纳入拓扑 `services.control_plane` 并拉起；确认废弃的从拓扑与健康检查中删除并文档标注（需在 A1 前定，影响 schema 内容）。
2. `staging` 与 `production` 的 systemd unit 实际名称（研究文档只确认了生产 `meta-backend.service` / `meta-unified.service`），A0 核实后回填拓扑。
3. 生产回滚演练是否允许在 Phase A 窗口内真实执行一次，还是仅 staging 真实 + 生产 dry-run + mock 测试？（影响 GA3 证据形态）
4. `release_history.jsonl` 存放位置：**已定**（§3.5/O9）——部署主机 `<paths.state_root>/release_history.jsonl`，staging/production 各自独立，不在仓库内落盘；如需集中审计归档作为追加需求在评审提出，且不改变写入真源。
5. PG 切换后（PG spec Phase 4）`backup_offsite_root` 的异机目标与 PITR 方案需与 PG spec 对齐后再细化 D3。
6. 是否允许把 `tools/staging_round.py` 的更名/拆分到 `tools/release.py`（Phase B）？默认保留文件名以降低脚本引用风险，内部模块拆分。

---

## 8. 证据附录（链向既有文档，不在本文复制）

- 现状明细（G1–G12 逐条文件:行号证据）：[研究文档 §5](../spec-tenant-pg-rls-2026-12-16/research-head-products-dev-ops-infra-2026-12-17.md)
- 阶段路线原始建议与外部对标来源：[研究文档 §3–§4、§6–§7、§10](../spec-tenant-pg-rls-2026-12-16/research-head-products-dev-ops-infra-2026-12-17.md)
- Phase 1.5 P1 已落地状态与运维脚本后端分派细节：[PG spec](../spec-tenant-pg-rls-2026-12-16/spec.md) 末「执行状态（2026-12-17，Phase 1.5 P1 已落地）」
- 事故背景：`docs/V007.83_ALERT_MONITOR_INCIDENT.md`、`docs/V007.86_REMOTE_MONITOR_DROPPED.md`、`docs/INCIDENT_LOG.md`、`docs/postmortems/postmortem-2026-09-02-staging.md`
- 索引维护：`docs/specs/INDEX.md` 由 `python scripts/gen_specs_index.py` 生成，**禁止手工编辑**；新增本 spec 后由维护者运行生成脚本刷新。


