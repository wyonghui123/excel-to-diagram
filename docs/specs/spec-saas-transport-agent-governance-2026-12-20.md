# Spec：多租户 SaaS Transport 控制面与 AI Agent 治理能力细化方案（2026-12-20）

> 状态：评审已确认（2026-12-20；D-01..D-14 与 5 个开放问题结论见 §15；Phase 0 已落契约/守卫，Phase 1+ 按触发门禁与评审结论推进）
> 依据：`spec-layered-config-delivery-ai-coding-2026-12-19.md`（分层/包/升级/任务 SSOT）、`spec-ops-topology-deploy-infra-2026-12-17/spec.md` + `tools/config/deploy_topology.yaml`（环境/部署/审批/运维 SSOT）、ADR-0002（D6 触发门禁）、ADR-0003、ADR-0004、2026-12-20 头部产品（SAP BTP / Salesforce 2GP / ServiceNow / Power Platform / Argo CD & Rollouts / Sigstore / OPA / GitHub Copilot / Claude Code / MCP）研究结论。
> 目标：在**不推翻**现有 CP/EP/种子账本、契约与门禁的前提下，补齐“跨包统一变更控制面、可审计审批与策略决策、多租户舰队渐进发布、制品供应链信任、AI Agent 操作治理”五类 P0 缺口，并给出 P1/P2 演进与可验收任务表。

---

## 0. 文档职责（SSOT 声明）与边界

### 0.1 本文负责什么

本文是以下内容的**文档 SSOT**（实现落码后以代码 owner 为准）：

1. 跨包统一 **Change（变更请求）** 控制面的对象模型、状态机、幂等与接口契约；
2. **Approval / PolicyDecision** 的运行时语义（与 `tools/lib/release_gate.py` 的 env 审批共存和收敛路径）；
3. **多租户 Fleet / Ring 渐进发布**、健康门控与自动回退的编排契约；
4. **制品仓库与供应链信任**（registry 索引、签名验签、SBOM、依赖版本约束解析）；
5. **Agent 治理平面**（AgentPrincipal、AgentRun、工具调用证据、自治分级、预算/观测）；
6. 上述能力的分阶段任务（`TG-*`）、验收矩阵与风险。

### 0.2 本文不负责什么（引用既有 SSOT）

| 主题 | 唯一真源 | 本文只做 |
|---|---|---|
| 分层/术语 EP/CP/DEM、component 集合/契约、升级预览、AI-L/CD 任务 | `spec-layered-config-delivery-ai-coding-2026-12-19.md` §2/§3/§6.1/§7/§9/§12/§13/§14 | 引用，不复制 component 清单/词表 |
| 环境拓扑、主机/端口/路径/健康阈值/告警/备份/回滚流程 | `spec-ops-topology-deploy-infra-2026-12-17/spec.md` + `tools/config/deploy_topology.yaml` | 引用 env 键与阈值 owner，不重新定义数值 |
| 发布门禁审批 env 变量与 `release_history` 记录格式 | `tools/lib/release_gate.py`（`APPROVAL_ENV_VARS` / `RECORD_FIELDS`） | 定义上层 `governance_approval_requests` 如何映射到该 owner |
| CP manifest / component registry / 规范化 zip | `meta/core/customizing_package.py` | 复用，不建第二套解析/打包 |
| EP manifest / 生命周期 / 安装态契约 | `meta/core/extension_package_contract.py` | 复用并扩展依赖版本约束字段（§8） |
| 发布列车版本/兼容/N-1/expand-contract/feature flag 词表 | `meta/core/release_train_contract.py` | 引用；定向灰度扩展见 §7.4 |
| feature flag 解析与覆盖表 | `meta/core/feature_flags.py`（`resolve_release_flag`/`load_feature_flag_overrides`）、`meta/services/release_flag_service.py`、`feature_flag_overrides` | 控制面开关登记词表并按该通道解析；定向规则见 §7.4 |
| 现有执行账本 | `package_deployments` / `seed_deployments` / `extension_package_installations` / `feature_flag_overrides` | 只做编排索引与状态投影，**不复制执行结果真源** |
| 健康探针/告警映射/备份覆盖/恢复演练 | `tools/lib/package_delivery_ops.py`、`scripts/recover_db.py` | 复用其摘要与事件，不新增第二套阈值 |
| 规则模型域边界/所有权 | ADR-0002/0003/0004、`spec-rule-model-evolution-2026-12-18.md §15` | 遵守，不新建平行规则引擎 |

### 0.3 与旧 Spec §1.2 非目标、ADR-0002 D6 的关系（关键定调）

1. **不建重型 CTS**：旧 Spec §1.2“不建 SAP CTS 式 transport request / 审批 / 传输层 / TMS landscape / 传输锁 / 路由”仍然有效。本文不建独立传输实例、不复制 payload、不引入传输锁/路由/landscape 建模，不替代 CP/EP 的 plan/apply。
2. **“薄控制面”不是 CTS**：本文定义的控制面只是**编排与索引投影层**：`governance_change_requests` 记录“谁、对哪个租户/环境/环、以什么制品与计划、经过什么审批/策略、结果指向哪条既有账本”；实际校验、依赖拓扑、写库、回滚、幂等重放全部复用现有 owner。若去掉控制面表，仍可从既有账本 + `audit_logs` 还原事实（Phase 0 可先以只读投影形式验证）。
3. **对旧 §1.2 第 6 条（未触发门禁前不提前建运行时表/API/UI）的遵守**：本文把新表/API 全部放在 Phase 1+，并要求先满足触发判定。Phase 0 只允许纯契约/守卫/只读投影，不建表。
4. **ADR-0002 D6 触发判定（2026-12-20 评审确认触发，见 §15 D-01 / ADR-0002 D6 触发记录）**：用户场景“多租户 SaaS 扩展包跨租户 transport + 外部伙伴/行业模板分发 + 对外 API/交付物 + AI Agent 参与发布运维”同时接近 D6 条件 1（≥2 外部租户/伙伴分发）、2（平台级行业模板授权/版本化交付/可回滚安装）、4（bundle 导出导入升级为对外 API/交付物且需依赖版本与命名空间治理）。本 Spec 按“**触发后默认瘦身基线**”设计：默认复用 CP `rule_model` component + 现有账本；仅当外部发布者/多租户模板分发需要独立包身份时，才在现有 `extension_package_contract` 上扩展，不另建 `rule_package*` 三表、不做全局 `publish_in_tx` 重构。
5. **不建第二套事实**：本文所有新表均为 runtime-managed（DDL 归迁移，YAML 只做字段/语义/审计契约，登记 `schema_generator.RUNTIME_MANAGED_TABLES`），且不存配置 payload/主数据行/脚本/密钥明文。新表登记前必须同步 owner、迁移、YAML、迁移探针与 `metadata_driven` 守卫（沿用 §14.12 MD-1..MD-8）。

---

## 1. 研究摘要：现状强项与能力缺口

> 外部对标证据与来源见 §16.2；本节只固化结论。

### 1.1 现有强项（0→1 已具备，不重做）

- **包原语**：CP component 封闭集合 + canonical zip + `MANIFEST.sha256` + 依赖拓扑 + dry-run/compare/plan/apply/export；EP 生命周期 + 复合 manifest + 物理子包 + `depends_on` + `managed_properties` + `upgrade_policy`（`customizing_package.py`、`extension_package_contract.py`）。
- **运行时账本与幂等**：`package_deployments`（v624）、`seed_deployments`（v629）、`extension_package_installations`（v630）、`feature_flag_overrides`（v631）；`plan_hash` 幂等重放与 `REPLAY_CONFLICT` 审计；升级回滚/卸载/跨租户隔离已有测试与 live E2E 证据。
- **契约与守卫**：`release_train_contract`（N-1、expand→migrate→contract、feature flag 词表、弃用窗口）、`release_gate` env 审批 fail-closed、`package_delivery_ops` 健康/告警/备份/恢复演练、`rule_model_audit --strict`、`schema_lint`、`layer_acceptance`、`test.py` 单入口、CI schema-check。
- **工程治理**：worktree/独立端口、Spec/ADR/SSOT 矩阵、MD-1..MD-8 元数据驱动守卫。

### 1.2 缺口（对标头部产品后的 P0）

| # | 缺口 | 现状 | 对标证据（摘要） | 本 Spec 落点 |
|---|---|---|---|---|
| G1 | 跨包统一 Change / Transport 控制面 | CP/EP/seed 各自有账本/API，无统一 change 身份、目标租户/环境、审批与发布状态；push/pull、审批、MR/工单之间无关联 | SAP BTP 中心化 transport/审计/跨环境同步；Power Platform Pipelines/Delegated deployments；ServiceNow Update Set API + 审批 | §4.1–§4.4、§5、§12 TG-1.1 |
| G2 | 真实审批与策略决策 | 仅 `APPROVED_*` 环境变量，无审批人/quorum/职责分离/过期/策略解释/证据链 | ServiceNow 审批与治理、Salesforce Agent 审批/审计、OPA decision logs | §6、§12 TG-1.1 |
| G3 | 多租户舰队渐进发布 | `feature_flag_overrides` 仅环境级 on/off；无 ring/canary、租户定向、健康门控自动回退、暂停/续跑 | LaunchDarkly Release Autopilot；Argo Rollouts analysis；Argo CD 应用 spec；Power Platform 分阶段部署 | §7、§12 TG-1.2 |
| G4 | 制品仓库与供应链信任 | 包以本地 zip/文件流转，无 registry 索引/不可变版本/验签/SBOM/依赖版本约束解析 | Salesforce 2GP 版本不可变；Sigstore Cosign；SLSA provenance；SAP 归档 | §8、§12 TG-1.3 |
| G5 | AI Agent 治理平面 | 仅有 `AGENTS.md`/worktree/独立 DB 等工程约定；无 Agent 身份、权限范围、短时凭证、沙箱/预览、工具治理、provenance、执行账本、预算/成本观测、只读→建议→执行分级 | GitHub Copilot cloud agent 隔离与 human review；Claude Code security/permissions；MCP security best practices；Salesforce Coding Agent Governance；ServiceNow Build Agent governance | §9、§12 TG-1.4 |

### 1.3 缺口（P1/P2，后续阶段）

- **P1**：升级/依赖运行时（semver 约束在安装/升级/回滚全链路执行、迁移执行与续跑、CP 回滚对称、租户升级前快照预览）；可观测/韧性（OTel 属性 `transport_id/change_code/package_version/tenant_id/agent_run_id`、SLO 门禁、告警/事故联动、DLQ/重试、WORM 审计、租户级恢复）；环境差异配置/密钥/连接引用。
- **P2**：生态与开发者体验（CLI/SDK/scaffold、租户模拟器、发布者门户、包目录/认证/许可/订阅/Usage analytics）。
- **防过度设计红线**：第一阶段不复刻 SAP CTS/ServiceNow 重型多实例 ALM；不自研 OCI/签名/策略语言/追踪标准，优先复用 OCI/Cosign/SLSA、OPA/Cedar、OpenTelemetry；控制面只做编排与索引投影。

---

## 2. 目标与非目标

### 2.1 目标（可验证）

1. **统一变更身份**：任何跨租户/跨环境的配置包、扩展包、种子、feature flag、迁移或代码发布，都能关联到一个 `change_request`，并追溯到 `package_deployments`/`seed_deployments`/`extension_package_installations`/`release_history.jsonl` 的真实执行记录。
2. **审批与策略可审计**：受保护动作必须在运行时产生 `policy_decision` 与 `approval_request`（或合法的 break-glass 记录），审批人≠申请人、quorum/过期/职责分离 fail-closed，旧 `APPROVED_*` 收缩为 break-glass 或服务启动前置。
3. **多租户渐进发布**：同一变更可按 `ring`/租户分批执行，步间健康门控失败自动暂停或回退，可审计地续跑/继续/回滚；租户之间隔离、互不影响。
4. **供应链可验证**：制品发布到 registry 后不可变（版本+sha256+签名），安装/升级前强制验签与 SBOM/来源检查，依赖约束不满足零写入。
5. **Agent 可治理**：每个自动化执行体有稳定身份、最小权限、短时凭证与预算；默认只读或建议模式，执行动作必须经过策略与审批；全链路可追溯到 prompt/commit/tool call/文件与命令证据。
6. **可观测与运维闭环**：变更与发布状态可在现有健康/告警/审计/恢复体系中看到；不新增第二套阈值/告警形状。

### 2.2 非目标（硬约束）

- 不建 SAP CTS 式 Transport Request 实体（不建 `transport_request`/传输层/TMS landscape/传输锁/路由表）、不把 `governance_change_requests` 实现为“必须经 CTS 才能 apply”的唯一通道；现有 CP/EP/seed runtime API 仍可独立工作（受策略门禁保护）。
- 不把 CP/EP/seed 的 payload、行数据、主数据、业务单据、`doc_flow_edges`、脚本/公式/密钥明文写入控制面表；控制面只存引用、hash、计数与白名单摘要。
- 不建第二套包解析器/依赖拓扑/差异引擎/写库适配器/健康阈值/告警框架/策略引擎自研 DSL；策略首期可用内置确定性规则，后续接 OPA/Cedar，不自创策略语言。
- 不在 Phase 0 建运行时表/API/UI；不在触发条件未确认前自动排期 Phase 1。
- 不绕过 `test.py` 唯一测试入口、`rule_model_audit --strict`、`schema_lint`、迁移门禁、SSOT/MD 守卫；不弱化断言或删除审计记录。
- 不把 Agent 身份混入人类用户表或复用人类会话绕过权限；不允许 Agent 自批、**作为审批人/审批票**、自合并、自提升权限。

---

## 3. 概念模型与总体架构

### 3.1 两层架构

| 层 | 职责 | 组成 | 事实归属 |
|---|---|---|---|
| **控制面（Control Plane）** | 变更编排、审批/策略、舰队发布、制品索引、Agent 治理 | 新增 `change_*`/`approval_*`/`policy_*`/`rollout_*`/`package_registry_*`/`agent_*`（Phase 1+） | 只存编排/索引/决策/状态；不存执行 payload |
| **执行面（Execution Plane，既有）** | 包校验、dry-run/plan、写库/回滚、种子导入、feature flag 解析、健康探针、release_gate、账本 | `customizing_package` / `extension_package_contract` / `rule_package_delivery_service` / `master_data_seed_service` / `release_flag_service` / `package_delivery_ops` / `release_gate` / 既有四张账本 | 唯一执行结果真源 |

数据流向：

```
[人类/Agent/CI] -> (认证) -> 控制面 API
     -> policy_decision（allow / deny / require_approval）
     -> approval_request（如需要；审批决策 append-only）
     -> change_request（目标 tenant/env/ring + artifact 引用 + plan_hash）
     -> rollout（按 ring/租户分批）
         -> 执行面：既有 plan/apply/install/upgrade/seed/flag/migrate 入口
         -> 账本：package_deployments / seed_deployments / extension_package_installations / release_history
         -> 健康门控：health_gate / package_delivery_ops 摘要
         -> 回写 governance_change_request_targets / rollout_steps 的引用与状态（仅投影）
```

### 3.2 关键对象关系（文本 ER）

```
governance_change_requests 1---N governance_change_request_targets
governance_change_requests 1---N governance_approval_requests 1---N governance_approval_decisions
governance_change_requests 1---N governance_policy_decisions
governance_change_requests 1---1 rollout_plan 1---N rollout_steps
package_registry_artifacts 1---N governance_change_requests (by publisher/namespace/package_code/version/sha256)
agent_principals 1---N agent_runs 1---N agent_tool_invocations
agent_runs 0---1 governance_change_requests (agent 发起的变更)
governance_change_request_targets N---1 既有账本记录（deployment_id / seed_deployment_id / installation_id / release_id）
```

### 3.3 术语

| 术语 | 定义 |
|---|---|
| Change / 变更请求（`change_request`） | 一次受治理交付意图（“把某制品/配置/迁移按某计划应用到某组租户/环境”）；不含 payload。对外可称 Change；不叫 Transport Request |
| Target / 目标 | `(tenant_id, env, ring)` 三元组；平台级目标 `tenant_id=0` |
| Ring / 环 | 发布批次分组（环码词表 owner `fleet_rollout_contract`，常见形如 `canary`（内部/金丝雀租户）→ `early` → `general`，不在此固定枚举）；具体 ring 与租户映射由 rollout plan 显式声明 |
| Artifact / 制品 | registry 中不可变版本条目（manifest + zip/文件 + sha256 + 签名 + SBOM 引用） |
| Plan Hash | 执行面 dry-run 计划哈希，用于幂等与审批绑定（“批的是这个计划”） |
| PolicyDecision | 策略评估结果（allow/deny/require_approval/allow_with_conditions）及依据摘要 |
| AgentPrincipal | 非人类执行主体（编码/运维 Agent）的稳定身份与自治级别 |
| AgentRun | Agent 一次任务执行尝试（含 worktree/commit、工具调用、变更关联、预算） |
| Provenance | 制品/变更/AgentRun 的来源证据链（commit、CI run、prompt/摘要、签名、SBOM、审批/策略决定） |

---

## 4. 控制面数据模型

### 4.1 通用约束（所有新表适用）

1. **runtime-managed 例外**：每张新表 = `meta/schemas/<table>.yaml`（字段/类型/语义/`json_contract`/注释，不写 `enum_values`）+ 迁移建表（DDL/索引/SQLite+PG/回滚）+ `schema_generator.RUNTIME_MANAGED_TABLES` 登记 + 唯一写入口服务 + owner 常量（状态/类型词表唯一真源）。状态/类型词表只在代码 owner，不在 YAML/文档复制第二份。
2. **JSON 列**：只允许白名单摘要（`counts/reasons/refs`），不得出现 payload/行数据/密钥/完整 prompt 或工具参数原文；必须在 YAML 写 `semantics.json_contract` 且由 owner 校验（沿用 MD-4）。
3. **不可变与只追加**：`governance_approval_decisions`、`governance_policy_decisions`、`agent_tool_invocations` 为 append-only（服务只 INSERT，禁止 UPDATE/DELETE；纠错用新记录并在摘要/原因码中引用被纠正记录）；其余表允许状态更新但必须有状态时间字段（`updated_at`，或语义等价的 `finished_at/decided_at/verified_at`）与审计。
4. **租户隔离**：涉及租户目标的表含 `tenant_id`（平台级为 0）并在服务层强制过滤；子表（`governance_approval_decisions`/`agent_tool_invocations`）不带 `tenant_id`，通过父表联结继承租户，服务层联结校验后写入/查询，不允许跨租户挂载；跨租户查询/写入 fail-closed。权限复用/新增见 §5.6。
5. **时间与幂等**：时间统一 UTC ISO8601 字符串（与既有账本一致）；写接口接受 `Idempotency-Key`：创建/执行幂等由 `governance_change_requests.request_idempotency_key`/`execute_idempotency_key` + 租户内唯一索引兜底并返回原结果，冲突返回 `CHANGE_IDEMPOTENCY_CONFLICT`；其余写操作由业务唯一键自然幂等（审批重复票唯一键、制品版本不可变唯一键、`agent_run_id + seq`）。
6. **与既有账本一致性**：删除/回滚控制面记录不得删除既有账本；账本存在但控制面索引缺失时以账本为准（可重建投影）；控制面状态与账本状态冲突时 fail-closed 并告警（`CHANGE_LEDGER_DIVERGENCE`）。
7. **Phase 0 无表**：可先定义 owner 契约（错误码/状态机/纯函数校验）与只读投影（从既有账本 + `audit_logs` + `release_history` 聚合），Phase 1 才落表。

### 4.2 表清单与阶段

| 表 | 阶段 | 用途 | 写入 owner 服务 |
|---|---|---|---|
| `governance_change_requests` | Phase 1（TG-1.1） | 统一变更头：身份/类型/制品/计划 hash/状态/风险 | `ChangeControlService`（owner `change_control_contract.py`） |
| `governance_change_request_targets` | Phase 1（TG-1.1） | 变更目标 `(tenant, env, ring)` 与既有账本外键/结果投影 | 同上 |
| `governance_approval_requests` / `governance_approval_decisions` | Phase 1（TG-1.1） | 审批单与只追加审批决策（quorum/过期/职责分离） | `ApprovalService`（owner `approval_policy_contract.py`） |
| `governance_policy_decisions` | Phase 1（TG-1.1） | 策略评估结果与依据摘要（allow/deny/require_approval/conditions） | `PolicyDecisionService`（owner `policy_decision_contract.py`） |
| `rollout_plans` / `rollout_steps` | Phase 1（TG-1.2） | 舰队发布计划/批次步骤/健康门控与暂停回退状态 | `FleetRolloutService`（owner `fleet_rollout_contract.py`） |
| `package_registry_artifacts` | Phase 1（TG-1.3） | 不可变制品索引：manifest/sha256/签名/SBOM/依赖声明/状态 | `PackageRegistryService`（owner `package_registry_contract.py`） |
| `agent_principals` / `agent_runs` / `agent_tool_invocations` | Phase 1（TG-1.4，可先 principals+runs，tool_calls 紧随） | Agent 身份/执行账本/工具调用证据 | `AgentGovernanceService`（owner `agent_governance_contract.py`） |

> 最小化原则：不新增“传输锁/路由/landscape/审批模板/策略脚本/通知模板”表；审批策略与自治分级用 owner 常量 + 可选配置 JSON（白名单），不建模板系统。

### 4.3 表字段定义（契约级）

> **物理表名定稿（2026-12-20）**：仓库既有业务单据「变更申请」已占用物理表 `change_requests`（`meta/schemas/change_request.yaml`，M3/FR-007）。为避免元数据/迁移冲突，控制面 5 张表物理名统一加 `governance_` 前缀：`governance_change_requests`、`governance_change_request_targets`、`governance_approval_requests`、`governance_approval_decisions`、`governance_policy_decisions`；服务/API/契约概念名（Change / ApprovalRequest / PolicyDecision）与字段名不变。

#### 4.3.1 `governance_change_requests`

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `id` | integer PK | 自增 |
| `change_code` | string(64) | 全局唯一，形如 `CR-<env>-<yyyyMMdd>-<6位随机>`；发布后不可改 |
| `change_type` | string(32) | 封闭词表 owner `CHANGE_TYPES`：`config_package`/`extension_package`/`seed`/`feature_flag`/`migration`/`code_release`/`config_apply`（与 `release_gate.APPROVAL_ENV_VARS` action 映射见 §6.3） |
| `title` | string(200) | 人读摘要；不含密钥/payload |
| `publisher` / `namespace` / `package_code` / `package_version` | string | 可空（非包类变更为空）；标识被变更物 |
| `artifact_sha256` | string(64) | 可空；registry 制品或 release artifact sha256 |
| `plan_hash` | string(64) | 可空；执行面 dry-run 计划哈希；审批与执行必须绑定同一 `plan_hash` |
| `plan_summary_json` | text(JSON) | 白名单：`{components:[{kind,rows,insert,update,skip,preserve,manual_merge,revert}], totals:{...}}`，禁止行内容 |
| `risk_level` | string(16) | `low|medium|high|critical`，由策略计算，不接受客户端直填 |
| `status` | string(24) | 状态机/词表唯一见 §4.4.1（owner `change_control_contract.CHANGE_STATUSES`） |
| `tenant_id` | integer | 主目标租户（平台级=0）；多租户批量见 targets |
| `env` | string(16) | 合法值以 `deploy_topology` 环境键为准（不在此复制枚举；`dev`/`integration` 不参与发布控制面） |
| `requested_by` | string(64) | 申请人主体 id（用户/agent principal code）；不得与审批人相同 |
| `requested_by_type` | string(16) | `user|agent|service` |
| `source_system` / `external_ref` | string | 可空；CI run id / 工单号 / PR 号 |
| `approval_request_id` | integer | 可空；最近/主审批单 |
| `rollout_plan_id` | integer | 可空；舰队发布时关联 |
| `created_at` / `submitted_at` / `decided_at` / `finished_at` / `updated_at` | string(32) | UTC ISO8601 |
| `request_idempotency_key` / `execute_idempotency_key` | string(128) | 可空；创建/执行幂等键（`Idempotency-Key` 头或服务端键），同租户内唯一 |

索引/唯一：`UNIQUE(change_code)`；`UNIQUE(tenant_id, request_idempotency_key)`；`UNIQUE(tenant_id, execute_idempotency_key)`；`INDEX(tenant_id, env, status)`；`INDEX(status, updated_at)`；`INDEX(package_code, package_version)`。

#### 4.3.2 `governance_change_request_targets`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `change_request_id` | integer | FK → `governance_change_requests.id` |
| `tenant_id` | integer | 目标租户（平台级=0） |
| `env` | string(16) | 目标环境 |
| `ring_code` | string(24) | 可空；环码取自 rollout owner 词表（见 §3.3），owner 校验 |
| `status` | string(24) | `pending|in_progress|applied|skipped|failed|rolled_back|cancelled`（owner `change_control_contract.TARGET_STATUSES`） |
| `package_deployment_id` | integer | 可空；既有 CP/EP 账本 `package_deployments.id` |
| `seed_deployment_id` | integer | 可空；`seed_deployments.id` |
| `installation_id` | integer | 可空；`extension_package_installations.id` |
| `release_id` | string(64) | 可空；`release_history.jsonl` 记录 `id` |
| `result_ref` | string(256) | 可空；通用结果引用（如 `config_apply` 审计 id/摘要、flag 变更审计引用） |
| `rollout_step_id` | integer | 可空 |
| `error_code` / `error_summary` | string | 可空；只存错误码/摘要（不泄露 payload） |
| `started_at` / `finished_at` | string(32) | |

唯一：`UNIQUE(change_request_id, tenant_id, env)`；`INDEX(tenant_id, env, status)`。

#### 4.3.3 `governance_approval_requests` / `governance_approval_decisions`

`governance_approval_requests`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `change_request_id` | integer | FK |
| `action` | string(32) | 取值必须属于 `release_gate.APPROVAL_ENV_VARS` 的 key（不复制词表，owner 校验） |
| `tenant_id` / `env` | integer/string | 目标上下文 |
| `quorum_rule` | string(16) | `all_of|any_of|percent`（owner `approval_policy_contract`；语义见 §6.4），由策略输出，不接受客户端下调 |
| `required_approvals` | integer | `all_of` 为所需不同审批人数；`any_of` 为 1；`percent` 时可为 0（以 `required_percent` 计）；高风险默认 ≥2 见 §6.2/§6.4 |
| `required_percent` | integer | 可空；0–100，仅 `percent` 规则使用 |
| `plan_hash` | string(64) | 审批绑定的计划哈希快照（与 `governance_change_requests.plan_hash` 一致；不一致则审批失效 `CHANGE_PLAN_MISMATCH`） |
| `status` | string(16) | 状态机/词表见 §4.4.2（owner `approval_policy_contract`） |
| `requested_by` | string(64) | |
| `requested_at` / `expires_at` / `decided_at` / `updated_at` | string(32) | `expires_at` 到期后服务拒绝决策且状态转 `expired` |
| `policy_decision_id` | integer | 可空；触发本审批的策略决定 |
| `reason` | string(500) | 可空；摘要，不含密钥 |

`governance_approval_decisions`（append-only）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `approval_request_id` | integer | FK |
| `approver_id` | string(64) | 人类用户 id（Agent principal 禁止作为审批人/审批票；`service` 主体仅限 break-glass 流程且需审计） |
| `approver_roles` | string(200) | 审批时的角色快照（用于审计） |
| `decision` | string(16) | `approve|reject` |
| `comment` | string(500) | 可空 |
| `policy_decision_id` | integer | 审批动作本身的策略决定 |
| `created_at` | string(32) | |

唯一：`UNIQUE(approval_request_id, approver_id)`（同一人不能重复计票）；不变量：`requested_by != approver_id`（除 break-glass 记录，见 §6.5）。

#### 4.3.4 `governance_policy_decisions`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `decision_code` | string(64) | `PD-<yyyyMMdd>-<8位>` 唯一 |
| `change_request_id` | integer | 可空（如审批动作、tool 调用） |
| `action` | string(48) | 受治理动作名（owner 词表：change/submit/approve/apply/rollback/seed.apply/flag.set/registry.publish/agent.run/tool.invoke 等） |
| `subject_type` / `subject_id` | string | `user|agent|service` + id |
| `resource_type` / `resource_id` | string | 如 `change_request`/`package`/`tenant` |
| `tenant_id` / `env` | integer/string | 可空 |
| `effect` | string(24) | 词表唯一 owner `policy_decision_contract.EFFECTS`（`allow|deny|require_approval|allow_with_conditions`；§17.2 不再复制字面量） |
| `reason_codes_json` | text(JSON) | 字符串数组（稳定错误/原因码）；禁止自由文本解释泄漏敏感信息 |
| `input_hash` | string(64) | 归一化输入（action/subject/resource/context 白名单字段）哈希 |
| `policy_set_version` | string(32) | 内置规则版本或 OPA bundle/Cedar policy 版本 |
| `engine` | string(24) | `builtin|opa|cedar`（首期 `builtin`） |
| `evaluated_at` | string(32) | |

索引：`INDEX(change_request_id)`、`INDEX(subject_type, subject_id, evaluated_at)`、`UNIQUE(decision_code)`。append-only（纠错新记录）。

#### 4.3.5 `rollout_plans` / `rollout_steps`

`rollout_plans`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `change_request_id` | integer | 1:1 |
| `strategy` | string(16) | `all_at_once|rings|canary` |
| `status` | string(20) | `draft|running|paused|completed|failed|rolled_back|cancelled` |
| `auto_rollback` | boolean/integer | 默认 1；失败时按策略自动回退（沿用 `health_gate` 语义） |
| `health_gate_ref` | string(128) | 引用 `deploy_topology.health_check`/`health_gate` owner（不存阈值数值） |
| `current_ring` | string(24) | 可空 |
| `created_by` / `paused_reason` | string | |
| `created_at` / `started_at` / `finished_at` / `updated_at` | string(32) | |

`rollout_steps`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `rollout_plan_id` | integer | FK |
| `sequence` | integer | 执行顺序（同 plan 内唯一） |
| `ring_code` | string(24) | 环码 |
| `tenant_id` / `env` | integer/string | 目标 |
| `status` | string(20) | `pending|running|succeeded|failed|skipped|paused|rolled_back` |
| `change_target_id` | integer | 可空；关联 `governance_change_request_targets` |
| `attempt_count` | integer | 默认 0 |
| `last_error_code` | string(48) | 可空 |
| `health_json` | text(JSON) | 白名单：`{passed,attempts,checks:[{name,ok,status}]}`，来自 `health_gate`/健康探针摘要，禁止凭据/响应 body |
| `started_at` / `finished_at` | string(32) | |

唯一：`UNIQUE(rollout_plan_id, sequence)`；`UNIQUE(rollout_plan_id, tenant_id, env)`；`INDEX(status, sequence)`。

#### 4.3.6 `package_registry_artifacts`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `publisher` / `namespace` / `package_code` | string | 与 EP/CP manifest 一致 |
| `package_version` | string(32) | semver `x.y.z`（复用 `release_train_contract.parse_release_version` 规则或 manifest 约定；owner 统一） |
| `package_type` | string(24) | EP 复用 `EXTENSION_PACKAGE_TYPES`（owner `extension_package_contract`，不在此复制枚举）；CP 制品用 `customizing`（registry owner 校验） |
| `format_version` | string(16) | 复用 `customizing_package.PACKAGE_FORMAT_VERSION`/EP 规则 |
| `platform_compat` | string(32) | 兼容范围 |
| `manifest_sha256` | string(64) | canonical manifest 哈希 |
| `package_sha256` | string(64) | 包体哈希 |
| `signature_status` | string(16) | `unsigned|verified|failed|revoked` |
| `signature_ref` | string(256) | 签名存储引用（Cosign bundle/透明日志索引），不存私钥 |
| `sbom_ref` / `provenance_ref` | string(256) | 可空；SBOM 与 SLSA provenance 引用 |
| `size_bytes` | integer | |
| `storage_uri` | string(512) | OCI/对象存储地址（不存二进制） |
| `status` | string(16) | 状态机/词表见 §4.4.4（owner `package_registry_contract.ARTIFACT_STATUSES`） |
| `metadata_json` | text(JSON) | 白名单：`{dependencies:[{package,version_range,optional}], component_kinds:[...], counts:{...}}`，禁止 payload/行数据 |
| `published_at` / `verified_at` / `created_at` | string(32) | |

唯一：`UNIQUE(publisher, namespace, package_code, package_version)`（不可变，禁止覆盖同版本不同 sha256；冲突 `REGISTRY_VERSION_IMMUTABLE`）；`INDEX(package_code, package_version, status)`；`UNIQUE(package_sha256)` 可选（同包体去重，不同版本同体允许时则不加）。

#### 4.3.7 `agent_principals` / `agent_runs` / `agent_tool_invocations`

`agent_principals`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `principal_code` | string(64) | 唯一，如 `agent-codex-01` |
| `principal_type` | string(16) | `agent|service`（owner `agent_governance_contract`；service 复用模型但不假称 Agent，见 §9.2） |
| `display_name` | string(120) | |
| `owner_user_id` | string(64) | 人类责任人 |
| `autonomy_level` | string(24) | `read_only|suggest|execute_with_approval|execute_bounded`（默认 `read_only`） |
| `scope_json` | text(JSON) | 白名单：`{tenants:[...],envs:[...],tools:[...],repos:[...],max_budget_usd}`；工具名引用 MCP/命令白名单 owner |
| `credential_mode` | string(24) | 固定 `short_lived`（不存 token 明文；凭证由既有密钥/身份设施签发） |
| `status` | string(16) | `active|suspended|revoked` |
| `created_at` / `updated_at` / `revoked_at` | string(32) | |

`agent_runs`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `run_code` | string(64) | 唯一 UUID/可读前缀 |
| `agent_principal_id` | integer | FK |
| `parent_run_id` | integer | 可空（子任务） |
| `task_ref` | string(200) | 任务/工单/PR 摘要 |
| `worktree` / `branch` / `commit_sha` | string | 可空；代码执行证据 |
| `tenant_id` / `env` | integer/string | 目标上下文（可空） |
| `autonomy_level` | string(24) | 运行时采用的级别（≤ principal 上限） |
| `status` | string(24) | 状态机/词表见 §4.4.4（owner `agent_governance_contract.RUN_STATUSES`） |
| `policy_decision_id` | integer | 启动/关键动作的策略决定 |
| `change_request_id` | integer | 可空 |
| `token_usage` / `cost_usd` | integer/number | 预算与成本观测 |
| `tool_call_count` | integer | |
| `evidence_uri` | string(512) | 日志/trace/产物引用（不存大文本/密钥） |
| `error_code` | string(48) | 可空 |
| `started_at` / `finished_at` / `created_at` | string(32) | |

`agent_tool_invocations`（append-only）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | integer PK | |
| `agent_run_id` | integer | FK |
| `tool_name` | string(120) | MCP tool/命令类别（白名单 owner 校验） |
| `args_hash` | string(64) | 参数归一化哈希（不存参数原文；敏感参数仅存 `redacted_args_digest`） |
| `decision_effect` | string(24) | 该调用的策略结果 |
| `policy_decision_id` | integer | |
| `status` | string(16) | `allowed|denied|succeeded|failed|timeout` |
| `duration_ms` | integer | |
| `cost_usd` | number | 可空 |
| `created_at` | string(32) | |

索引：`agent_runs UNIQUE(run_code)`、`INDEX(agent_principal_id, started_at)`、`INDEX(tenant_id, env)`；`agent_tool_invocations INDEX(agent_run_id)`。

### 4.4 状态机

#### 4.4.1 Change 状态机（owner `change_control_contract`）

词表唯一定义处（`CHANGE_STATUSES`）：`draft`、`submitted`、`approved`、`rejected`、`scheduled`、`applying`、`applied`、`partially_applied`、`failed`、`rolled_back`、`cancelled`；§4.3.1 仅引用本节。合法迁移：

```
draft --submit--> submitted
submitted --policy:require_approval--> submitted (等待审批)
submitted --审批通过/策略 allow--> approved
submitted --审批拒绝/策略 deny--> rejected
submitted --撤回--> cancelled
approved --scheduled(有 rollout)--> scheduled --> applying
approved --直接执行--> applying
applying --全部目标成功--> applied
applying --部分成功/部分失败且不可继续--> partially_applied
applying --全部失败--> failed
applying --显式回滚完成--> rolled_back
scheduled/applying --取消(未开始目标)--> cancelled (已有目标结果保留)
```

约束：状态只能按上述迁移；`applying` 进入前必须有 `governance_policy_decisions.effect ∈ {allow, allow_with_conditions}` 且（若需审批）审批单 `approved`；`plan_hash` 非空时执行面必须校验一致，不一致拒绝（`CHANGE_PLAN_MISMATCH`）；终态（`applied|partially_applied|rejected|cancelled|rolled_back|failed`）不可回退，仅允许新建 change 做补偿/回滚。

#### 4.4.2 Approval 状态机

词表唯一定义处（owner `approval_policy_contract`）：`pending`、`approved`、`rejected`、`expired`、`cancelled`；§4.3.3 仅引用本节。合法迁移：

```
pending --达到 quorum 规则且无 reject--> approved
pending --任一 reject--> rejected
pending --到达 expires_at--> expired
pending --change cancelled/撤回--> cancelled
```

约束：终态为 `approved/rejected/expired/cancelled`（`pending` 非终态）；每次决策前检查审批人权限（必须人类用户、非 Agent principal）、职责分离（`requested_by != approver_id`）、策略决定、`plan_hash` 未变；重复决策/已过期/已撤销 fail-closed。

#### 4.4.3 Rollout 状态机

```
draft -> running -> paused -> running
running -> completed | failed | rolled_back | cancelled
paused -> cancelled | rolled_back
failed -> rolled_back（如 auto_rollback/人工回滚）
```

约束：同一 `rollout_plan` 同时最多一个 `running` step；ring 内目标全部成功才能进入下一 ring；失败时按 `auto_rollback` 决定自动回退或 `paused` 等待人工；任何状态写操作幂等并写审计。

#### 4.4.4 Registry / AgentRun 状态机（词表唯一定义处）

- Registry（owner `package_registry_contract.ARTIFACT_STATUSES`，§4.3.6 引用本节）：`uploaded -> verified -> published -> deprecated -> revoked`；`verified` 前不可安装；`deprecated` 允许已安装租户继续使用但禁止新安装（除非显式兼容策略）；`revoked` 立即禁止新安装/升级，并触发受影响安装清单告警（不自动卸载）。
- AgentRun（owner `agent_governance_contract.RUN_STATUSES`，§4.3.7 引用本节）：`planned -> running -> succeeded|failed|cancelled|rejected`；`running -> awaiting_approval -> running|rejected`。

### 4.5 关键不变量

1. `governance_change_request_targets` 标记 `applied` 时，既有账本外键（`package_deployment_id`/`seed_deployment_id`/`installation_id`/`release_id`）或通用 `result_ref` 至少一个非空；`config_apply`/`feature_flag`/外部记录类以 `result_ref` 引用审计或结果摘要（不建第二结果表）；
2. `approval_request` 覆盖的 `(change_request_id, action)` 与最终执行动作一致，且审批通过时 `change_request.plan_hash` 未变化（与 `governance_approval_requests.plan_hash` 快照一致）；
3. 任一 `governance_policy_decisions.effect=deny` 不得产生成功写入；策略引擎异常/超时视为 deny（fail-closed）；
4. `extension_package_installations` 的 `installed_version` 变更必须能追溯到 `change_request` 或被标记为 legacy/direct（受控偏差，仅限旧运行时 API 直连，后续收敛）；
5. 同一 `(tenant, env)` 不允许两个同时处于 `applying` 的 `change_request` 修改同一 `package_code`（乐观并发检查，冲突 `CHANGE_CONCURRENT_APPLY`）。

---

## 5. 统一 Change / Transport 流程（薄控制面）

### 5.1 流程总览（单目标与多目标统一）

```
1) 准备：执行面 dry-run（CP plan / EP plan / seed plan / release preflight）得到 plan_hash + plan_summary
2) create change：POST /changes {change_type, target(s), artifact/package refs, plan_hash, plan_summary, source_system, external_ref}
   → 状态 draft（若客户端要求 dry_run 则只返回预估，不落库）
3) submit：POST /changes/{code}/submit
   → 策略评估 PolicyDecision
   → require_approval → 创建/复用 approval_request（待审批）
   → allow → approved
   → deny → rejected（返回 reason_codes）
4) approve（如需要）：POST /approvals/{id}/decisions {decision, comment}
   → 每次决策产生 policy_decision；quorum 满足后 change 转 approved
5) execute：POST /changes/{code}/execute {idempotency_key}
   → 再次校验策略/审批/plan_hash/并发
   → 调执行面既有 plan/apply/install/upgrade/seed/flag/migrate 入口（不复制逻辑）
   → 写 governance_change_request_targets 外键；rollout 场景由 rollout 驱动逐 step 执行
6) 收尾：回写 applied/failed/partially_applied；失败/健康异常按 §7 自动回退或暂停
```

**Pull / Push 语义（与旧 Spec §3.4 对齐）**：

- **pull（默认）**：租户管理员/平台运营创建 change 并确认；适用于所有配置基线与大版本。
- **push（受限）**：仅 `push_allowed=true` 且 `upgrade_policy` 白名单的补丁子集，由发布者发起；必须经策略（风险 ≤ medium、变更范围仅白名单组件）与审批，按 ring 灰度，失败自动回退；不得 push 结构/代码/删除类变更。
- 不引入“传输锁”；并发保护用 §4.5 第 5 条的 `(tenant, env, package_code)` 应用锁检查 + 数据库唯一约束/事务。

### 5.2 执行面调用契约（不复制执行逻辑）

控制面只允许调用以下既有入口（通过服务函数，不直接写账本/业务表）：

| change_type | 执行面入口（复用） | 账本/结果引用 |
|---|---|---|
| `config_package` / `extension_package` | `RulePackageDeliveryService.plan_import/apply_import`、`rollback_installation/uninstall_installation`、安装/升级/回滚 API（`/api/v2/rules/packages/*`） | `package_deployments.id`、`extension_package_installations.id` |
| `seed` | `MasterDataSeedService.plan_import/apply_import`（`/api/v2/rules/seeds/*`） | `seed_deployments.id` |
| `feature_flag` | `ReleaseFlagService.set_override/clear_override`（定向规则 P1 见 §7.4） | `feature_flag_overrides`/`feature_flag_targeting_rules` + 审计；change target 记录 flag 快照 |
| `migration` / `code_release` | 现有 staging/prod 发布入口（`staging_round.py` / `release_gate` / `release_manifest`） | `release_history.jsonl` 记录 `id`、`artifact_sha256` |
| `config_apply` | 既有规则配置发布/回滚服务（`RuleConfigPublishService` 等） | `audit_logs` + 结果摘要（`targets.result_ref` 引用；不建第二结果表） |

要求：

1. 执行面入口继续保留**独立可用性**（旧 API 不强制经过控制面）；控制面开启（feature flag `ENABLE_CHANGE_CONTROL_PLANE`）后，受保护动作在入口处校验“有效 change/审批/策略”，无则 fail-closed（`CHANGE_REQUIRED`），并记录 legacy 直连审计。
2. 控制面不得在支付/写入事务内跨服务放大事务；每个目标/step 独立事务，失败记录明确到 target/step。
3. 调执行面时透传 `approval_ref`/`change_code` 到账本/审计（若既有账本字段不足，优先复用 `approval` 字符串或审计关联，不改既有表结构；确需字段时按迁移契约新增）。
4. 幂等：`execute` 重复调用必须返回同一结果；已 `applied` 的 change 不重复调执行面；执行面自身 `plan_hash` 幂等重放继续生效。

### 5.3 HTTP API 契约（Phase 1）

统一前缀 `/api/v2/governance`（新路由，权限见 §5.6；响应沿用既有 `{ok,data,error}` 风格，错误码稳定）。所有写接口支持 `Idempotency-Key` 头。

| 方法与路径 | 用途 | 请求要点 | 响应要点 |
|---|---|---|---|
| `POST /changes/plan` | 预演（不落库） | `change_type`、目标、制品/包引用；服务调执行面 dry-run | `plan_hash`、`plan_summary`、`risk_level`、`policy_preview` |
| `POST /changes` | 创建 change（draft） | 同上 + `title`、`source_system`、`external_ref` | `change_code`、`status=draft` |
| `POST /changes/{code}/submit` | 提交并策略评估 | 可选 `comment` | `status`、`approval_request`（如需）、`policy_decision` |
| `GET /changes` / `GET /changes/{code}` | 列表/详情（含 targets/approval/rollout/账本引用） | `tenant_id/env/status/package_code` 过滤 | 白名单摘要，不含 payload |
| `POST /changes/{code}/execute` | 执行（单目标或启动 rollout） | `idempotency_key` | `status`、`targets[]`（含账本 id/错误码） |
| `POST /changes/{code}/cancel` | 取消未开始/暂停中的变更 | `reason` | `status` |
| `POST /changes/{code}/rollback` | 显式回滚已应用变更 | `targets[]` 或 `all`、`reason` | 回滚结果引用；需策略+审批（`prod-rollback`/`config-revert`） |
| `GET /approvals` / `GET /approvals/{id}` | 审批列表/详情 | `status/assignee/tenant` | 审批单与 decisions（append-only 只读） |
| `POST /approvals/{id}/decisions` | 审批决策 | `{decision:"approve|reject", comment}` | 新状态；触发 change 状态迁移 |
| `POST /rollouts/{id}/start|pause|resume|cancel|rollback` | 舰队发布控制 | `reason`（pause/cancel/rollback 必填） | rollout 状态与 steps |
| `POST /registry/artifacts` | 登记/发布制品（元数据，二进制走对象存储/OCI） | manifest ref、sha256、签名/SBOM ref | artifact 状态；不可变冲突拒绝 |
| `POST /registry/artifacts/{id}/verify` | 验签/SBOM/依赖校验 | 可选策略参数（owner 约束） | `verified/failed` + reason codes |
| `GET /registry/artifacts` / `GET /registry/artifacts/{id}` | 查询可用版本/依赖解析 | `publisher/namespace/package_code` | 版本列表/解析结果（不回传包体） |
| `POST /agents` / `GET /agents` / `PATCH /agents/{code}` | Agent 主体管理（创建/授权/降级/吊销） | owner、autonomy、scope | principal 状态（不返回凭证） |
| `POST /agents/{code}/runs` / `POST /runs/{id}/finish` | AgentRun 开始/结束上报 | task_ref、tenant/env、worktree/commit、token/cost、evidence_uri | run_code/状态；策略拒绝则 `rejected` |
| `POST /runs/{id}/tool-calls` | 工具调用证据上报 | tool_name、args_hash、policy_decision_id、status、duration/cost | 仅 append 记录 |

响应示例（`POST /changes/{code}/submit`）：

```json
{
  "ok": true,
  "data": {
    "change_code": "CR-production-20261220-a1b2c3",
    "status": "submitted",
    "policy_decision": {
      "decision_code": "PD-20261220-7f3a9c21",
      "effect": "require_approval",
      "reason_codes": ["HIGH_RISK_TENANT_SCOPE", "PRODUCTION_ENV"]
    },
    "approval_request": {
      "id": 12,
      "status": "pending",
      "required_approvals": 2,
      "expires_at": "2026-12-20T12:00:00Z"
    }
  }
}
```

### 5.4 错误码（owner `change_control_contract` / `approval_policy_contract` / `policy_decision_contract`）

| 错误码 | 含义 | 行为 |
|---|---|---|
| `CHANGE_INVALID` | 请求字段/类型/目标非法 | 零写入 400 |
| `CHANGE_INVALID_TRANSITION` | 非法状态迁移 | 零写入 409 |
| `CHANGE_PLAN_MISMATCH` | 执行时 `plan_hash` 与审批/创建时不一致 | 拒绝，要求重新提交/审批 |
| `CHANGE_REQUIRED` | 受保护动作缺少有效 change（控制面开启后） | 拒绝 403/409 |
| `CHANGE_CONCURRENT_APPLY` | 同 `(tenant, env, package_code)` 有正在执行的变更 | 409，可重试 |
| `CHANGE_IDEMPOTENCY_CONFLICT` | 同 Idempotency-Key 不同请求体 | 409 |
| `CHANGE_LEDGER_DIVERGENCE` | 控制面与既有账本状态不一致 | fail-closed + 告警 |
| `APPROVAL_SELF_NOT_ALLOWED` | 申请人自批 | 拒绝，零写入 |
| `APPROVAL_QUORUM_NOT_MET` | 审批票数不足 | 保持 pending/拒绝执行 |
| `APPROVAL_EXPIRED` | 审批单过期 | 拒绝决策/执行 |
| `APPROVAL_DUPLICATE_DECISION` | 同一审批人重复决策 | 拒绝 |
| `POLICY_DENIED` | 策略拒绝 | 返回 `reason_codes`，零写入 |
| `POLICY_ENGINE_UNAVAILABLE` | 策略引擎错误/超时 | 按 deny 处理（fail-closed） |
| `ROLLOUT_INVALID_TRANSITION` | 发布计划非法迁移 | 409 |
| `ROLLOUT_RING_INCOMPLETE` | 当前环未全部成功即请求下一环 | 409 |
| `ROLLOUT_HEALTH_GATE_FAILED` | 健康门控失败 | 暂停或自动回退并记录 |
| `REGISTRY_VERSION_IMMUTABLE` | 同版本不同 sha256/内容 | 拒绝 |
| `REGISTRY_SIGNATURE_INVALID` | 验签失败/未签名且策略要求签名 | 拒绝安装/发布 |
| `REGISTRY_DEPENDENCY_UNRESOLVED` | semver 约束不可满足/环 | 零写入 |
| `AGENT_SCOPE_DENIED` | Agent 超出 tenant/env/tool 范围 | 拒绝并写 policy_decision |
| `AGENT_AUTONOMY_EXCEEDED` | 请求自治级别超过上限 | 拒绝/降级为建议模式 |
| `AGENT_BUDGET_EXCEEDED` | token/成本超预算 | 拒绝新动作/暂停 run |

### 5.5 传输/回滚语义

- **回滚不是删除**：`change_request` 回滚调用执行面既有 rollback（EP revert、CP revert、seed 显式 revert、release rollback）；受 `release_gate` 审批约束；不回滚 DB down migration（沿用 `spec-ops` §3.5 “DB 不回滚原则”）。
- **CP 回滚对称（P1）**：CP 目前以幂等 apply + `revert/replace/delete` 显式处置为主；P1 补齐 `config-apply`→对应 `config-revert` 的逆操作计划（记录变更前快照/引用，显式审批），在控制面 `rollback` 中使用。首期不伪称 CP 全量自动回滚。
- **部分失败**：不自动补偿已成功 target（除非 rollout `auto_rollback` 明确配置）；`partially_applied` 必须列出每个 target 的最终状态与账本引用，可对失败 target 新建 change 重试。

### 5.6 权限、审计与 UI 边界

- **权限**：不新增平行权限体系；读/写复用 `rule_center:read`/`rule_center:write`；新增最小权限码与角色映射以 §15 D-04 评审结论为准（建议 `governance:approve`/`governance:admin`/`registry:publish`，并新增专用角色 `release_approver` 承载 `governance:approve`；对标见 §17.10），由 permissions 迁移种子单源登记（实现见 §11 规则 4）。权限码字面量只出现在 permissions owner/种子，不在服务散落硬编码；职责分离（申请人≠审批人、Agent 不授票）由服务层硬校验，不依赖 RBAC 装饰器。
- **审计**：所有状态迁移写 `audit_logs`（action 前缀 `GOV_*`，含 change_code/decision_code/审批人/目标/错误码，不含 payload/密钥）；`governance_approval_decisions`/`governance_policy_decisions` 本身即可审计证据；沿用既有审计查询。
- **UI（不做重型新页面）**：复用规则中心包交付页签扩展“变更/审批/发布”视图（Phase 1 可先 API + 最小只读面板）；不建独立 ALM 门户；不新增菜单除非经 `ui_view_config` 登记。
- **Feature flag**：控制面总开关 `ENABLE_CHANGE_CONTROL_PLANE`（默认关闭，登记 `RELEASE_FEATURE_FLAGS` owner）；分项开关 `ENABLE_FLEET_ROLLOUT`、`ENABLE_PACKAGE_REGISTRY`、`ENABLE_AGENT_GOVERNANCE` 默认关闭。开关只做能力启用，不替代审批/策略。
- **flag 解析口径（2026-12-20 基础设施复核）**：必须经发布列车 flag 通道解析（`ReleaseFlagService.effective(name, env=...)` 或 `feature_flags.resolve_release_flag(name, overrides=load_feature_flag_overrides(ds), env=...)`），优先级 env（合法 token）> `feature_flag_overrides` 覆盖表 > 词表默认（off）；fail-closed。**禁止使用 legacy `feature_flags.is_enabled()`**（其 `DEFAULT_FLAGS` 缺省为 True，且不读覆盖表）。`ReleaseFlagService.effective()` 默认 `env=None` 不自动读 `os.environ`，需要 env 覆盖时显式传 `env=os.environ`。

---

## 6. 审批与策略决策

### 6.1 评估顺序（单点 `PolicyDecisionService`）

```
输入归一化（subject/action/resource/tenant/env/risk/plan_summary 白名单）
 → 1. 身份/状态校验（Agent principal 必须 active；用户必须已认证）
 → 2. 权限校验（RBAC，复用既有权限）
 → 3. 内置策略规则（owner `policy_decision_contract`，确定性纯函数）
 → 4. （P1）外部策略引擎 OPA/Cedar（可选，失败即 deny）
 → 5. 输出 effect + reason_codes + obligations（如 required_approvals/expires_in/conditions）
 → 落 governance_policy_decisions（append-only）
```

- 首期只做 `engine=builtin` 确定性规则，不引入脚本/表达式执行（遵守旧 Spec §1.2）；OPA/Cedar 通过适配器接入时，输入输出仍映射到本契约，策略包版本写入 `policy_set_version`。
- 每条规则有稳定 `reason_code`；规则变更需版本号 + 契约测试；禁止在服务内散落 `if role == 'admin'` 绕过策略。

### 6.2 首期内置策略（最小集，可评审调整）

| 场景 | 默认 effect | 说明 |
|---|---|---|
| `dev`/`integration` 本地读取/plan | allow | 不进入生产控制面 |
| `staging` 非生产 apply | allow 或 require_approval（低风险 allow） | 由 `risk_level` 与策略配置决定；默认允许但记录 |
| `production` 任何 apply/install/upgrade/seed/flag/migrate/rollback | require_approval | 至少 1 人；高风险（critical/删除/revert/contract/跨租户批量）≥2 人 |
| 高风险动作（删除组件、revert/replace、contract 迁移、push、回滚） | require_approval + 职责分离 | 即使 staging 也要求审批（与旧 Spec 一致） |
| `push` 变更 | require_approval + 白名单校验 | 仅 `push_allowed=true` 且补丁子集；否则 deny |
| Agent 请求 | 按 `autonomy_level` 降级 | `read_only` 只允许 dry-run/查询；`suggest` 产出 change 草稿；`execute_with_approval` 可提交但执行需人审；`execute_bounded` 仅限 scope 内低风险且不涉及 production 删除/回滚/权限 |
| 跨租户批量（目标 > 策略阈值） | require_approval（高风险） | 阈值配置在 owner，不在本文/拓扑复制 |
| 制品未 `verified` 或被 `revoked` | deny | 无例外；存在残留安装时告警 |
| 策略/审批数据不可读/异常 | deny | fail-closed |

### 6.3 与 `release_gate.APPROVAL_ENV_VARS` 的收敛

| change_type / 动作 | 对应 `release_gate` action | 兼容策略 |
|---|---|---|
| `extension_package` 安装 | `package-install` | 控制面开启时以 `approval_request(approved)` 作为授权；`APPROVED_PACKAGE_INSTALL` 仅作为 **break-glass** 或服务级预授权，不再作为唯一通道 |
| 扩展包升级 | `package-upgrade` | 同上（`APPROVED_PACKAGE_UPGRADE`） |
| CP 应用/回滚 | `config-apply` / `config-revert` | 同上（`APPROVED_CONFIG_APPLY` / `APPROVED_CONFIG_REVERT`） |
| seed 应用 | `seed-apply` | 同上（`APPROVED_SEED_APPLY`） |
| 生产部署/回滚 | `prod-deploy` / `prod-rollback` | `release_history` 记录 `approval` 字段增加/保留来源；控制面审批 id 写入同记录或关联审计 |
| 迁移 | `migrate` | `APPROVED_MIGRATION=<phase>` 保留为迁移执行器硬门禁；控制面审批作为其上游 |

要求：

1. `APPROVAL_ENV_VARS` 仍是动作→env 变量名的唯一 owner；控制面 `governance_approval_requests.action` 只能取 owner 中的 key（owner 校验），不复制一份独立枚举。
2. 控制面审批通过后，调用执行面时按既有契约传入授权上下文（服务函数参数/一次性内部凭证），不要求运维手工设置 env；但为兼容现有 CLI/脚本，两者可并存：**有效授权 =（控制面 approved 审批单）OR（合法 break-glass 记录）**。
3. 未启用控制面时行为不变（env 审批 fail-closed）；启用后“无有效审批而直接调用执行面”必须拒绝（feature flag 灰度，默认关闭）。
4. `release_history` 记录字段由 `release_gate.RECORD_FIELDS` 拥有；控制面关联通过 `approval` 对象或 `notes`/外部 ref 传递，不擅自改 schema；若需新增字段，同步 owner 与测试。

### 6.4 职责分离与 quorum

- 申请人 `requested_by` 不得成为审批人（服务层硬校验，`APPROVAL_SELF_NOT_ALLOWED`）；同一审批人只能投一次。
- 审批票仅限人类用户：Agent principal 即便持有 RBAC 权限也不得审批；`quorum_rule`（`all_of|any_of|percent`，owner `approval_policy_contract`）由策略输出并固化在 `governance_approval_requests.quorum_rule`，客户端不可下调；`all_of` 票数由策略给出（高风险管理动作至少 2 票），`any_of` 任一具审批权者即可，`percent` 按 `required_percent` 计。
- 审批单默认 `expires_at` 由策略配置（如 24h/7d，具体在 owner，不写死）；到期自动 `expired`，执行前校验过期即拒绝。
- 审批必须绑定 `plan_hash`；若提交后 plan 重新生成导致 hash 变化，审批失效，需重新审批（`CHANGE_PLAN_MISMATCH`）。

### 6.5 Break-glass（受控例外）

- 仅在控制面/策略服务不可用或紧急事故时允许，沿用 `release_gate.require_approval(action, env_var)` 的 env 方式，但必须：
  1. 记录 `break_glass=true`、操作人、原因、关联事故单号到 `audit_logs`（及 `governance_policy_decisions` 若有服务可用）；
  2. 事后 24h 内在控制面补录/复核（不自动免除审计）；
  3. 任何情况下不得以 break-glass 绕过 `rule_model_audit --strict`/测试/迁移校验等质量门禁，仅绕过审批流程。
- 告警：break-glass 事件映射为高优告警（复用 `backup_ops` 告警形状/事件映射 owner，不新建告警框架；具体告警事件在 `package_delivery_ops`/ops owner 登记）。

---

## 7. 多租户舰队渐进发布

### 7.1 设计目标

将“同一变更应用到多租户”从逐租户手工重复，升级为**声明式 rollout**：按环/租户分批、每步调用执行面、每步健康门控、失败暂停或自动回退、全程可审计可续跑；不改变 CP/EP 的每租户 apply 语义与账本。

### 7.2 Rollout 定义

- 输入：`change_request` + targets（每个 `(tenant_id, env, ring_code)`）。
- 环由 `rollout_plan` 显式声明（顺序 + 每环目标）；支持 `all_at_once`（单环）与 `canary`（首环 1 个或少数租户，后自动进入剩余环）。不引入全局固定的“生产环拓扑表”；如有平台默认环模板，属于配置/owner 常量，可按租户清单生成 targets。
- **租户隔离**：每个 step 只调用该租户的执行面；一步失败不得写入其他租户；跨租户批量查询/重试按租户过滤。
- **前置条件**：目标租户已存在/已开通；制品 `verified`；依赖解析通过；变更 `approved`；无并发冲突。

### 7.3 执行与健康门控

每一步：

```
step running → 调执行面（单租户 apply/install/upgrade/seed/flag）
  → 成功 → 取健康摘要（package_delivery_ops / rule health / 拓扑 health_check 或 critical_api）
       → 通过 → step succeeded；当前环全部成功 → 下一环
       → 失败/异常 → 按 auto_rollback：调用既有回滚（显式审批/预授权）→ step rolled_back / plan rolled_back
  → 执行面失败 → step failed；auto_rollback=false 时 plan paused（等待人工 resume/rollback）
```

- 健康检查复用：`tools/lib/health_gate.py`（阈值单点定义在 `spec-ops` §3.6 常量/拓扑）与 `tools/lib/package_delivery_ops.py`（账本失败/partial/重放冲突/安装态摘要）。**控制面不定义新阈值**；如需“变更后观察窗口/冷却时间”，作为 rollout 策略字段引用 owner 常量/拓扑配置，数值不在本文写死。
- 自动回滚属于“已审批变更事务的一部分”（与 `spec-ops` §3.6 语义一致）：回滚动作仍受策略约束，记录 `rolled_back` 与原因 `ROLLOUT_HEALTH_GATE_FAILED`；自动回滚后若仍不健康 → 告警并保持 paused/failed，不无限重试。
- **续跑幂等**：`resume` 只执行 `pending`/`failed`（可重试）step；已 `succeeded` 的 step 不重复执行；执行面 `plan_hash` 幂等继续兜底。

### 7.4 Feature flag 定向扩展（P1，先契约后运行时）

现状 `feature_flag_overrides` 唯一键 `flag_name`（环境级 on/off）。目标支持“租户/环/百分比/上下文”定向，但保持默认关闭、fail-closed、无脚本求值：

1. **解析优先级**：请求上下文精确覆盖 > 环/租户覆盖 > 环境级覆盖 > 词表默认（off）。
2. **数据表达（§15 D-05；对标依据见 §17.10）**：新建轻量规则表 `feature_flag_targeting_rules`（runtime-managed；字段 `flag_name, priority, clauses_json, segment_code, variant, rollout_percentage(0–10000), enabled`），`feature_flag_overrides` 的语义/唯一键/API 保持不变（环境级覆盖）。求值顺序：env 合法 token > `feature_flag_overrides` > `feature_flag_targeting_rules`（按 priority）> 词表默认（off）。**本节是定向规则字段/分桶算法的唯一文档定义处**，§17.3/§17.10 只引用不复制字面量。
3. **百分比分桶**：确定性哈希 `sha256(f"{flag_name}:{targeting_key}:{salt}") % 10000 < rollout_percentage`（`targeting_key` 首期取 `tenant_id`，可回退 `ring_code`；stable bucketing 可复现，不依赖随机）。salt/算法版本为 owner 常量；变更 salt 等于重新分桶，需审批。
4. **契约**：`resolve_release_flag` 保持现有签名兼容（无上下文时按 global/env），新增 `resolve_release_flag_for(flag, tenant_id, env, ...)`；未知 flag/非法值/覆盖表不可读一律 False（fail-closed）。
5. **审计**：覆盖变更写审计；租户级 flag 变更可作为 `feature_flag` change 管理（复用控制面），但 runtime 解析不依赖控制面可用（控制面宕机不应让已发布 flag 失效——按最后已知覆盖表解析，读取异常仍 fail-closed off）。

---

## 8. 制品仓库与供应链信任

### 8.1 目标与复用

- 目标：包制品从“本地 zip 文件”升级为“registry 中不可变、可验证、可追溯的版本”，安装/升级/回滚前强制验证制品来源与完整性；对外分发时可审计“谁发布了什么、签名者是谁、包含什么依赖与组件”。
- 复用：
  - `customizing_package.py`：CP manifest/canonical zip/`MANIFEST.sha256`；
  - `extension_package_contract.py`：EP manifest、`artifacts[]` sha256、`platform_compat`、`managed_properties`、`upgrade_policy`、`depends_on`；
  - `release_train_contract.py`：semver 解析、N-1 兼容、`DEPRECATION_WINDOW_FIELDS`；
  - `release_manifest`：构建产物清单与 sha256 约定；
  - 外部标准：OCI Registry / Cosign（签名与透明日志）/ SLSA provenance / SPDX/CycloneDX SBOM。**不自研签名/哈希/包格式标准**。

### 8.2 发布（publish）流程

```
1. CI 构建：生成 CP/EP zip + manifest + MANIFEST.sha256 + SBOM + provenance（SLSA），记录 commit/CI run
2. 上传二进制到 OCI/对象存储（storage_uri），计算包体 sha256 与 manifest sha256
3. （可选但推荐）发布者用 Cosign 签名（keyless/OIDC 或受管密钥）；产出签名 bundle 存 signature_ref
4. POST /registry/artifacts 登记元数据（不传二进制）→ 状态 uploaded（重复同版本不同 sha256 拒绝）
5. POST /registry/artifacts/{id}/verify：
   - 重算 sha256 与登记一致；
   - 验签（按策略：production 可强制要求签名；staging/内部可配置允许 unsigned 但记录状态）；
   - 校验 manifest schema/平台兼容/artifacts 完整性；
   - 校验依赖约束可解析（§8.4）与禁止自依赖/环；
   - SBOM/provenance 存在性按策略检查；
   - 通过 → verified；失败 → failed（reason codes），不得进入 published
6. 发布者显式 publish（经策略/审批，可按环境策略要求）→ published；后续 deprecate/revoke 属于受治理动作
```

### 8.3 安装/升级集成

- `RulePackageDeliveryService` 入口新增可选 `artifact_ref`（registry artifact id/uri）：当控制面/registry 开启且启用签名策略时，安装/升级必须提供已 `verified` 且非 `revoked` 的制品，且校验 registry 中 manifest 与传入 zip 的 `package_code/version/sha256` 一致；否则 fail-closed（`REGISTRY_SIGNATURE_INVALID` / `REGISTRY_VERSION_IMMUTABLE`）。
- 兼容直传 zip 的旧路径：通过 feature flag 灰度；旧路径记录 `source=direct` 审计（受控偏差），后续收敛。
- 已安装租户在制品 `deprecated` 时允许继续使用/升级到替代版本；`revoked` 时阻止新安装/升级并产出受影响安装清单告警（不自动卸载/回滚，避免扩大故障）。
- 溯源输出：change/deployment 详情可展示 `publisher/namespace/package_code/version/sha256/signature_status/sbom_ref`（只读引用）。

### 8.4 依赖版本约束（semver）

现状：EP `depends_on` 是包编码列表，无版本约束。目标（保持向后兼容）：

1. **Manifest 扩展（owner `extension_package_contract`，格式版本升级策略）**：
   - 新增可选字段 `dependencies: [{package_code, publisher?, namespace?, version_range, optional?}]`；旧 `depends_on` 视为 `version_range="*"` 的依赖（继续校验存在性与环）。
   - `version_range` 支持受限子集：精确 `1.2.3`、`^1.2.0`（同 major，>=1.2.0）、`~1.2.0`（同 minor，>=1.2.0）、比较组合 `>=1.0.0 <2.0.0`；不接受任意表达式/脚本。解析器为 owner 纯函数。
   - 依赖标识：默认在同一 `publisher/namespace` 内解析 `package_code`；跨命名空间依赖需显式 `publisher`+`namespace`，且受信任发布者白名单约束。
2. **解析规则**：
   - 在 registry `published` 版本中选择满足范围且 `platform_compat` 与当前平台版本兼容的最高版本；
   - 无候选/多候选歧义/环/依赖被 revoke → fail-closed（`REGISTRY_DEPENDENCY_UNRESOLVED`）；
   - 已解析依赖图在安装时冻结，写入 `extension_package_installations.managed_json`（扩展 `json_contract`，owner 更新）或 change 详情摘要；升级时重新解析并比较，删除/降级依赖需显式迁移计划+审批（沿用 EP `upgrade` 语义）。
3. **平台兼容**：沿用 `release_train_contract.compatibility_matrix()`（N-1/N）校验；不另写版本矩阵。
4. **不变性**：已发布版本不可撤回重打；修订发新版本，`deprecated`/`revoked` 状态变更留审计。

### 8.5 安全基线（必须）

- 制品存储只读引用；registry 表不存二进制/大文本；`storage_uri` 访问凭据来自环境/密钥设施，不入库、不进日志。
- 验签失败/哈希不一致/篡改 `artifacts[]`（沿用 AI-L6r 已 fossil 的 fail-closed 测试）→ 零写入并告警。
- 发布者身份与签名身份绑定；撤销（revoked）与密钥轮换有 runbook（Phase 1 文档任务）。
- 外部依赖/工具链漏洞扫描与 SBOM 作为发布门禁的一部分（CI 既有测试门禁之上增量，不另建流水线）。

---

## 9. AI Agent 治理平面

### 9.1 原则（与旧 Spec §5.1 一致并强化）

1. **Agent 不是人**：不共享人类会话/超级账号；所有动作以 `agent_principal` 身份执行并受同等或更严格策略约束；
2. **最小权限 + 短时凭证**：按 `scope_json` 限制租户/环境/工具/仓库；凭证短时签发（复用既有身份/密钥设施），不把长期 token 写入配置或表；
3. **默认只读/建议**：`read_only` 默认；写操作从 `suggest`（产出 change 草稿/补丁）逐级授权到 `execute_with_approval`；`execute_bounded` 仅用于 scope 内低风险且不涉及生产删除/回滚/权限/密钥；
4. **人审不可省**：Agent 不得自批、**不得作为任何变更的审批人/审批票**、不得自合并、不得自提升自治级别、不得直接改生产/租户 DB；生产变更遵循 §6/§7 审批与渐进发布；
5. **可复现证据**：每个 `agent_run` 记录 worktree/branch/commit、任务引用、工具调用哈希、策略决定、预算/成本、产物引用；不存 prompt 全文/密钥（必要时存脱敏摘要或外部受控证据引用）；
6. **沙箱与隔离**：Agent 编码/试跑在独立 worktree + 独立端口/隔离 DB（沿用 L11/现有 worktree 约定）；预览环境不连生产租户数据；不得读取未授权租户数据。

### 9.2 身份与自治分级

| autonomy_level | 允许 | 禁止 | 策略结果 |
|---|---|---|---|
| `read_only` | 读代码/元数据/文档、dry-run/plan、生成报告 | 任何写入、提交/发布、调用写工具 | 写动作 deny |
| `suggest` | 生成补丁/change 草稿/测试建议；可在隔离 worktree 运行只读命令与测试 | 直接 apply/approve/push/merge | 写动作 require_approval（由人创建/接管） |
| `execute_with_approval` | 提交 change（含 plan）、执行非生产 dry-run/测试；经人审批后执行允许的变更 | 自批、绕过审批、超出 scope | 执行 require_approval |
| `execute_bounded` | 在 scope 内、低风险、可自动回退的动作（如测试环境配置同步、白名单补丁 push 若策略允许） | production 删除/回滚/权限/密钥/contract 迁移/跨租户批量 | allow_with_conditions（需条件满足）或 require_approval |

- 自治级别由 `agent_principals.autonomy_level` 上限 + 单次 run 请求级别取较小值；策略可在运行时进一步降级。
- 变更发布者（人类 owner）可随时 suspend/revoke principal；revoke 后所有进行中 run 的后续工具调用被拒绝。
- 服务账号（非 AI CI/service）可复用 principal 模型但 `principal_type=service`（owner 词表），不假称 Agent。

### 9.3 工具 / MCP 治理

- **工具白名单**：`scope_json.tools` 引用统一工具注册 owner（Phase 1 先在 owner 维护最小白名单：CI 测试命令、包 plan/apply 服务调用、registry verify、只读查询；不开放任意 shell/网络/DB 写）。
- **调用前策略**：每次工具调用（或批量同类调用）经 `PolicyDecisionService` 评估，落 `agent_tool_invocations`（`tool_name`、`args_hash`、decision、status、duration、cost）；写操作必须绑定有效 `change_request`/审批。
- **MCP 安全基线**（对齐 MCP security best practices）：工具服务最小权限、不信任工具返回内容中的指令（防 prompt injection 诱导越权）、参数化调用、敏感数据最小化、服务端鉴权与审计；MCP server 凭证由环境注入，不进入 Agent 上下文/tool 参数明文。
- **速率/预算**：按 run/principal 限制调用频率与成本（token + 工具费用）；超限暂停并写 `AGENT_BUDGET_EXCEEDED`。

### 9.4 执行账本与 Provenance

- `agent_runs` 记录每次任务（含子任务 `parent_run_id`）；`agent_tool_invocations` 为只追加证据；关联的 `change_request`、`policy_decision`、`approval_request`、commits/PR/CI run 通过既有字段/审计串联。
- 与现有工程入口对齐：`test.py` 单入口、`rule_model_audit --strict`、`schema_lint`、`layer_acceptance` 的结果作为 run 证据引用/摘要（不复制完整日志入库）。
- 溯源查询：给定 `change_code` 能反查 `agent_run → tool calls → policy decisions → approval → deployment/release id`；给定 `agent_run` 能查其触发的所有 change/PR/commit。
- WORM/留存（P1）：关键治理证据（审批决策、策略决定、工具调用）只追加 + 归档/备份；与既有 `backup_ops`/`recover_db` 覆盖清单整合，不建第二套备份体系。

### 9.5 成本与体验（P2 前置）

- `token_usage`/`cost_usd` 最小汇总（run 级 + principal 级），供预算控制与周报；详细模型/tool 维度分析归 P2。
- Developer 体验（P2）：Agent CLI/SDK 包装（复用既有 API，不建第二套工具链）、租户模拟器/预览环境、发布者门户/包目录/认证/许可/订阅/Usage analytics。

---

## 10. 可观测、运维与韧性

### 10.1 OpenTelemetry 属性（复用现有指标/追踪设施）

- 为控制面/执行面请求与后台步骤补充标准属性（不新建追踪后端）：`change_code`、`transport_id`（= change_code，兼容外部命名；不新增第二身份）、`package_code`、`package_version`、`artifact_sha256`、`tenant_id`、`env`、`ring_code`、`rollout_step_id`、`agent_run_id`、`policy_decision_code`、`approval_request_id`。
- 指标最小集（Phase 1）：变更提交/批准/拒绝/执行成功失败计数与时长、rollout step 成功/失败/回退计数、制品验签失败计数、Agent run 失败/预算超限计数、策略 deny 计数。复用既有 Prometheus/OTel exporter 约定。

### 10.2 SLO 门禁与告警联动

- 阈值/路由/告警形状 owner 仍是 `spec-ops` + `deploy_topology.yaml` / `backup_ops` / `package_delivery_ops`；本 Spec 只新增事件映射（Phase 1）：
  - `change_apply_failed` / `change_partial` / `rollout_health_gate_failed` / `rollout_auto_rolled_back` / `approval_expired` / `break_glass_used` / `registry_signature_failed` / `agent_budget_exceeded` / `agent_scope_denied_spike`；
  - 映射到既有告警形状 `{id, severity, summary, detail}`，阈值集中 owner；不新增第二套 `evaluate_*`。
- SLO 门禁（P1）：变更成功率/回滚率/健康门控失败率纳入既有 SLI/SLO 文档与 burn-rate 告警，作为发布列车 gate（`ENABLE_RELEASE_TRAIN_GATES`）输入；不在控制面重复计算 SLO 数值。

### 10.3 重试 / DLQ / 幂等（P1）

- 控制面只对**可重试失败**（执行面幂等可重放、网络/超时、健康门控瞬时失败按策略）重试，指数退避 + 上限（owner 常量，可配置不写死）；非幂等/审批失败/策略拒绝不重试。
- 超过上限进入 `paused/failed` 并在 `rollout_steps.last_error_code` 记录；提供人工 resume/retry/rollback；不引入独立消息队列（Phase 1 同步执行/后台任务复用现有调度 `ops_scheduler`/线程；大规模异步化归 P1 评估，避免过度建设）。
- 幂等由 `change_code + Idempotency-Key + plan_hash` 三层保证；重放冲突写审计（沿用 `REPLAY_CONFLICT` 模式）。

### 10.4 租户级恢复与漂移（P1）

- **租户级恢复**：现有 `recover_db` 做库级恢复；租户级恢复复用 `package_deployments`/安装态/配置包导出与显式 revert（不新建租户备份副本表）；恢复演练报告引用既有 `checks.ledger_tables` + 控制面表覆盖校验（`governance_change_requests` 等加入 `backup_coverage_report` 最小列清单）。
- **漂移检测**：复用 `meta/tools/drift_check.py` 与 `drift_check_baseline`；新增控制面 schema 后按既有 drift 基线流程登记，不手工绕过。
- **环境差异配置/密钥/连接引用（P2→P1 评估）**：环境差异（dev/staging/prod）继续由 `deploy_topology.yaml` + 环境变量/密钥设施承载；控制面只存引用（`external_ref`），不存环境配置值/密钥；租户级连接引用不进入包 payload。

### 10.5 每次迭代的 Migration 与柔性敏捷决策门（2026-12-20 研究补充）

**结论**：不是“每次迭代都必须写 migration”，但**每次迭代都必须做一次变更形态判定**；“柔性敏捷”不是可选项，而是变更设计约束。既有研究口径见 [schema-evolution-capability.md](../../research/schema-evolution-capability.md)（v3.2：产品柔性 ≈ 业务架构柔性 60% × 部署能力 20% × schema 规范 10%；反对规范过载）与 [MIGRATION_SPEC.md](../../MIGRATION_SPEC.md)（v1.1：expand-contract / 幂等 / checksum / 并发锁 / 回滚）。

| 迭代类型 | 需要 migration？ | 必须做 | 禁止 |
|---|---|---|---|
| 文档/测试/只读 UI/无持久化变化 | 否 | 常规测试/文档门禁 | 制造空 migration 凑流程 |
| 纯代码/API/逻辑新增（无 schema 变更） | 否 | N-1 兼容、flag 默认关闭、可关闭回退 | 代码依赖未上线的新列/新表 |
| 纯配置/规则/包（CP/EP/seed/flag） | 否（走 plan/apply 账本） | dry-run/`plan_hash`/保留租户覆盖/审批/回滚 | 用 DDL/直接写库替代包机制 |
| 加表/可空列/默认列/索引/新枚举（additive） | 是（expand） | 幂等 + `verify` + `rollback` + `migrate_pg` + 快照等价 + 迁移阶段声明 | 同版本顺手 contract/删除 |
| 改语义/重命名/删列/合表/大表回填（breaking/data） | 是（多版本 expand→migrate→contract） | 双写/回填校验、延迟 contract、审批、只前滚保护 | 单迭代内 expand+contract、未校验即删、假称回滚可还原数据 |
| 新运行期账本表（如本 Spec 控制面表） | 是（additive） | `RUNTIME_MANAGED_TABLES` 登记；迁移拥有 DDL；flag 默认关闭；只追加约束 | 进 schema 基线预建；跳过迁移/漂移基线 |

**多租户关键约束**：当前为共享库/共享 schema，DDL 是**全局**的，无法按租户或 ring 做 DDL 金丝雀。因此顺序固定为：①先全局部署 expand（旧代码可忽略新列/表）→ ②部署/开启新逻辑（flag 按租户/环激活）→ ③观察与回填 → ④下一发布再做 contract。§7 的 Fleet Rollout 只覆盖配置包/种子/flag/逻辑，不承诺 DDL 分批；迁移执行仍由既有 env 审批/发布流程治理。

**现有能力（直接复用，不重造）**：

- `meta/core/migration_runner.py`：`.sql/.py` 扫描、checksum 篡改检测、`schema_migrations` 6 字段、`migration_lock`+心跳、300s 超时、批次备份、`prerequisites/verify/rollback`、PG `migrate_pg` + advisory lock、`superseded.txt`；
- `meta/core/migration_policy.py`：版本号唯一/重复基线、PG 覆盖口径（baseline_covered/followup_backfill/new_required）、新迁移 6 函数契约（`requires_tables/prerequisites/migrate/verify/rollback/migrate_pg`，owner `NEW_MIGRATION_CONTRACT_FUNCTIONS`；另约定 `downgrade = rollback` 别名）；
- `meta/tools/metadata_gate.py` 的 `GATE_STEPS`（9 步，以代码为准；当前含 declaration_gate/schema_lint/sync_schema_sqlite/sync_schema_pg/drift_check/capability_matrix/migration_equivalence/rule_model_audit/migration_policy，明细见 §17.1）；
- `tools/migration_lint.py`（L1–L8：命名/签名/幂等/docstring/破坏性标记/版本唯一/prereq/verify 建议）、`tools/staging_deploy_orchestrator.py`/`prod_deploy_orchestrator.py`（backfill→lint→dry-run→apply→status+monitor）、`tools/STAGING_LEADS_RULE.md`（staging 领先 24h + 全链彩排）；
- `meta/core/release_train_contract.py`：`MIGRATION_PHASES`（expand→migrate→contract）声明链校验、N-1 兼容、feature flag 词表；`tools/staging_round.py` 对 `migration_phase=contract` 回滚默认拒绝；
- `meta/core/schema_generator.RUNTIME_MANAGED_TABLES` + `schema_sync_guard.guarded_sync_schema`（声明哈希守卫，运行期表由迁移拥有）；
- 特性开关/灰度：`feature_flag_overrides`（环境级 fail-closed）+ 本 Spec §7.4 定向扩展。

**缺口（本 Spec 需要补的“柔性门禁”，不是新框架）**：

1. `MIGRATION_PHASES` 目前主要停留在纯契约/单测/runbook，未与**实际迁移文件**形成机器可读声明链（`chain_id/phase/release_version/depends_on` 与文件映射），CI 默认链未强制每个新迁移声明阶段/回滚策略/执行模式；
2. `tools/migration_lint.py` 未接入 `metadata_gate`/CI 默认链（目前部署脚本调用）；
3. 缺少“每迭代柔性检查单”与 PR/评审强制项（变更分类、业务领域/聚合边界、N-1 破坏性、flag/回滚、回填验证）；
4. 无通用双写/阴影读框架与大表分批回填 checkpoint 标准：首期依赖 expand + flag + 单迁移幂等/verify + 测试矩阵纪律，不提前造重型在线变更平台；
5. 共享 schema 无法 DDL 按租户分批，属于架构约束（用 expand-first + flag 分批 + 延迟 contract 缓解，不试图改造为每租户 schema）。

**每迭代最小检查（30 秒）**：①变更分类（上表）→ ②是否破坏 N-1/旧数据（是→必须 expand/flag/延迟 contract）→ ③是否跨业务领域/聚合边界（是→先拆边界或拆迁移）→ ④回滚/降级路径（关 flag / 前向修复 / 快照；DB 默认不回滚）→ ⑤DB 变更必须同时提交：迁移文件 + 迁移/幂等/回滚/verify/等价测试 + 发布记录 `migration_phase` + 迁移阶段声明；非 DB 迭代不写 migration，但仍需兼容/flag/可观测性检查。

### 10.6 行业方案研究：Migration / 柔性敏捷 / 多租户演进（2026-12-20）

调研对象：版本化迁移（Flyway/Liquibase/golang-migrate/Atlas/Bytebase）、声明式 schema 与漂移（Atlas/Skeema/Prisma）、零停机模式（Prisma/GitLab/LaunchDarkly/Azure Well-Architected/GrowthBook）、多租户 schema 管理（Azure SQL Elastic Jobs/golden template、共享表多租户迁移研究）。外部链接见 §16.2。

| 方向 | 代表方案/做法 | 行业共识 | 本仓库采用（不重造） |
|---|---|---|---|
| 版本化迁移 | Flyway/Liquibase/golang-migrate/Atlas/Bytebase：显式有序迁移脚本 + version/checksum + CI/CD apply | 迁移可追溯、可重放、进代码评审；工具只做执行/校验/追踪 | 现有 `MigrationRunner`（checksum/lock/backup/verify/rollback/migrate_pg）；TG-0.6 补声明链与 CI lint |
| 声明式 schema + 漂移 | Atlas/Skeema/Prisma：声明式真相源，pre-apply + 持续 drift 检测（Atlas drift action 与 apply 共用锁，避免部署中误报） | Drift 要“部署前 + 周期监控”双点；以期望 schema 为上下文 | 复用 `meta/schemas` YAML + generated_schema.sql/PG + `metadata_gate` 的 drift/sync 快照；TG-2.6 补周期只读 drift 调度与告警（不引入 Atlas 工具链） |
| 零停机 expand-contract | Prisma/GitLab/GrowthBook/LaunchDarkly：expand（仅新增）→ 兼容代码双写/双读 → 分批 backfill + verify → 切流/开关 → 旧代码下线后后续 release 再 contract；GitLab 明确迁移不得要求停机、长任务拆后台迁移 | 单次发布不同时 expand+contract；结构与数据迁移分离、可观测、可续跑 | §10.5 分类 + TG-0.6 声明链 + TG-2.6 回填/续跑/锁策略/contract 弃用窗口 |
| 迁移期 feature flag | LaunchDarkly：dual mode → fill/verify/fix → switch；Azure 渐进式暴露/Canary/Blue-Green + flag；Argo Rollouts analysis 自动门控 | 开关负责按租户/批次切换行为，失败先关 flag 而非回滚 DB；flag 变更必须审计 | §7.4 定向 flag + §6 审批/策略 + §7 rollout 健康门控（覆盖逻辑/配置，不覆盖 DDL） |
| 多租户 schema 管理 | Azure SQL Elastic Jobs 对多库执行 schema 变更与 golden template；共享表多租户迁移研究强调租户级迁移隔离 | 每租户独立库/schema 才可分批；共享 schema 时结构变更全局先行，功能按租户灰度 | 维持共享 schema：固定 expand-first + 租户 flag 灰度 + 延迟 contract；不引入每租户 schema（如未来强隔离/合规/规模需要另立 ADR，见 D-14） |

**行业结论（落到本方案）**：

1. 迁移工具只承担“执行/校验/追踪”；柔性来自**变更形态**（expand-first、兼容代码、开关灰度、回填分离、延迟 contract），不是多引入一个工具。
2. 漂移检测要双向（pre-apply + 周期只读），并与 apply 互斥协调避免误报；本仓库已有门禁能力，周期化/告警放 TG-2.6。
3. 无停机要求下，大表回填/在线 DDL 必须拆为可续跑后台任务，具备 `lock_timeout`/重试/指标/checkpoint；单迁移 300s 超时内不得塞大回填。
4. Feature flag 是切流开关，不是 schema 版本管理；flag 不能替代 expand/contract 声明与审批。
5. Agent 生成迁移必须过同一套 lint/声明/dry-run/verify/等价门禁（对齐 §9）；AI 只加速编写，不降门禁。

**缺口对齐**：新增/深化 `TG-0.6`（声明链 + lint 入 CI + 检查单）与 `TG-2.6`（周期 drift、回填/续跑规范、在线 DDL 锁策略、迁移监控/告警、contract 弃用窗口扫描）；**不引入 Flyway/Liquibase/Atlas/Bytebase 作为第二迁移框架**，避免双轨事实与额外工具链。

---

## 11. 与现有基础设施的映射与改造点

| 现有设施/owner | 现状 | 本方案如何使用 | 需要的增量（不破坏现状） |
|---|---|---|---|
| `tools/lib/release_gate.py` | env 审批 fail-closed；`APPROVAL_ENV_VARS` 8 个动作；`RECORD_FIELDS` 发布记录 | 控制面审批的兼容/break-glass 基线；动作词表 owner | 不删除 env 审批；release_gate 仅新增纯 env 判定 helper（`env_approval_granted`，见 §17.2）；授权来源解析（approval_ref/break-glass/DB 审批）归服务层 `meta/services/governance_authorization.py`；owner 增加映射测试 |
| `tools/config/deploy_topology.yaml` + `spec-ops` | 环境/路径/健康阈值/告警/备份 SSOT | env 合法值、健康门控、告警形状、备份覆盖的来源 | 不改阈值；按需登记控制面表到备份覆盖清单（`backup_ops` owner）与健康探针（只读摘要） |
| `package_deployments`（v624） | CP/EP plan/apply 账本；`components_json`；`plan_hash` | 每个 change target 的 `package_deployment_id` 事实引用；health 摘要来源 | 不改表结构（如确需 change 关联，优先审计/`approval` 字段；改表须走迁移契约） |
| `seed_deployments`（v629） | 独立 L4 种子账本（AI-L4r） | seed change target 的 `seed_deployment_id` 引用 | 不改表结构 |
| `extension_package_installations`（v630） | 安装态（版本/状态/managed_json/来源 deployment） | 安装/升级/回滚/卸载事实来源；依赖解析结果扩展 `managed_json` json_contract | 扩展 owner json_contract（resolved_dependencies）；改表须走迁移契约 |
| `feature_flag_overrides`（v631） | 环境级 flag 覆盖（唯一键 `flag_name`） | 控制面总开关与分项开关（不动本表） | 定向规则按 §7.4 新建 `feature_flag_targeting_rules`（D-05 建议，见 §17.10）；`resolve_release_flag` 签名保持兼容 |
| `meta/core/customizing_package.py` | CP component registry/manifest/zip/plan | change `config_package` 的执行面；registry 格式来源 | 不新建第二解析器；仅在 registry 校验中复用其校验函数 |
| `meta/core/extension_package_contract.py` | EP manifest/生命周期/安装契约/`depends_on` 列表 | change `extension_package` 执行面；制品/依赖来源 | 新增可选 `dependencies`（semver）与验签/registry 字段校验；保持旧 manifest 兼容 |
| `meta/core/release_train_contract.py` | 版本/N-1/迁移阶段/flag 词表/弃用窗口 | 制品 semver/兼容/迁移阶段/flag 开关来源 | 新增控制面 flag 到 `RELEASE_FEATURE_FLAGS`（默认关闭）；不复制词表 |
| `meta/services/rule_package_delivery_service.py` | CP/EP `plan_import/apply_import`/安装/升级/回滚/卸载/账本 | 控制面执行面唯一入口（服务调用） | 增加可选 `artifact_ref`/授权上下文/`change_code` 透传；不复制校验/写库逻辑 |
| `meta/services/master_data_seed_service.py` | seed `plan_import/apply_import`/账本/审批 | seed change 执行面 | 透传 change/approval 上下文（可选）；不改种子逻辑 |
| `meta/services/release_flag_service.py` | flag 覆盖读写/有效值 | 控制面开关与 flag change | P1 定向解析扩展；保持 fail-closed |
| `tools/lib/package_delivery_ops.py` | 包/种子/安装态健康摘要、告警事件映射、备份覆盖、恢复演练账本校验 | rollout 健康门控输入；控制面表备份覆盖/恢复校验；告警事件映射扩展 | 新增控制面表最小列纳入备份覆盖；新增事件映射到现有形状；不新增阈值 |
| `tools/lib/health_gate.py` / `staging_round.py` | 部署健康门控/自动回退/发布记录 | rollout 步骤健康门控与回滚语义参考；`code_release` 执行面 | 不重写；控制面步骤复用其探活能力或调用其结果摘要 |
| `scripts/recover_db.py` | 恢复演练 + `checks.ledger_tables` | 控制面表恢复校验 | 将控制面表纳入演练报告最小校验（阶段 1） |
| `meta/tools/rule_model_audit.py` / `schema_lint.py` / `drift_check.py` | SSOT/metadata_driven/迁移/schema 守卫 | 新增表/owner 的守卫接入 | 新表按 runtime-managed 登记；`metadata_driven` 校验 owner↔YAML/迁移；`doc_ssot` 校验本 Spec 引用 owner |
| `meta/tests/e2e/test_layered_delivery_live_e2e.py` | 本地 HTTP+SQLite live E2E（5 tests） | 控制面 live E2E 的基线与隔离库模式 | 新增 governance live E2E（新文件），复用隔离库/服务启停方式，不污染主库 |
| `test.py` / CI schema-check / `layer_acceptance` | 测试单入口与门禁 | 所有阶段验收 | 新测试文件登记到 `layer_acceptance`/CI 显式清单（按需），禁止直接 pytest |

**关键接线规则**：

1. 控制面依赖执行面，执行面不依赖控制面内部实现（只接受可选上下文字符串/参数）；避免循环依赖。
2. 所有新 owner 契约模块放 `meta/core/*_contract.py`（纯函数/词表/校验，无 DB），服务放 `meta/services/*`；词表/枚举在本文只在 §4.3/§4.4（及 §7.4 定向规则、§5.4 错误码）定义一次，其他章节只引用；落码后以代码 owner 为唯一真源，不写 YAML `enum_values` 或第二份副本。
3. 新表迁移编号以合并后主干为准（2026-12-20 复核：主干最大 `v632__quality_master_data_alignment.py`；PR-1.1 分配 `v633`/`v634`，**编码前重新确认**，禁止撞号/与未合并迁移冲突；切片见 §17.3）。
4. 控制面 API 路由放新 `meta/api/governance_api.py`（`Blueprint('governance_api', __name__, url_prefix='/api/v2/governance')`），在 **`meta/server.py`** 中 import 并 `app.register_blueprint(governance_bp)`（现有 `rule_center_bp` 同位置；`meta/api/wiring.py` 只做 hook/port/BO action 注册，**不注册 Flask blueprint**）。端点鉴权用 `meta/api/decorators.py` 的 `@login_required` + `@require_permission('<code>')`，响应统一用 `meta/api/_response_contract.py` 的 `ok()` / `error_response()`。权限码不新建权限表：随迁移用 `meta/migrations/_seed_helper.ensure_permissions(conn, PERMISSIONS)` 补种并在 `verify()` 用 `verify_permissions` 校验（v629 模式）；菜单/UI 沿用 `meta/schemas/rule_center_view.yaml` + `meta/scripts/init_menu_permissions.py` / schema `ui_view_config` 既有单源，不建第二菜单体系。
5. 服务写审计用 `meta.core.audit_service.AuditService(ds).log(object_type=..., object_id=..., action=..., user_id=..., user_name=..., old_data=..., new_data=..., extra_data={...})`（范本 `RulePackageDeliveryService._audit`，失败不阻断业务）；禁止手写 `INSERT INTO audit_logs`。
6. 执行面方法签名以实际代码为准（2026-12-20 复核）：`RulePackageDeliveryService.plan_import(manifest, *, tenant_id, env='default', existing_rows=None, base_rows=None, previous_version=None, revert_requests=(), approved_reverts=(), code_release_id=None, lifecycle_state='published', platform_version=None)`、`apply_import(manifest, *, tenant_id, env='default', operator='', user_id=None, user_name=None, ..., approval_env=None, ...)`、`rollback_installation(...)`、`uninstall_installation(...)`；`MasterDataSeedService.plan_import/apply_import/record_deployment/update_status`；`ReleaseFlagService.effective/set_override/clear_override/list_flags/get_override`。审批 env 映射（`approval_env`）只能由服务端在控制面校验/旧 env 审批收敛后构造，不得直接取客户端请求体。
7. 迁移模板（v631 为准）：`meta/migrations/v<NNN>__<desc>.py` 需含 `requires_tables()/prerequisites()/migrate(db_path, skip_backup=False)/verify(db_path)/rollback(db_path)/migrate_pg(data_source)`（`meta.core.migration_policy.NEW_MIGRATION_CONTRACT_FUNCTIONS` 6 个），并写 `downgrade = rollback`；`migration_lint` L1–L8 已存在并已接入 `meta/tools/metadata_gate.py`（PR-0.2 起为第 10 步 `migration_lint`，存量白名单 `tools/migration_lint.legacy.yaml` 只减不增；原 9 步：`declaration_gate/schema_lint/sync_schema_sqlite/sync_schema_pg/drift_check/capability_matrix/migration_equivalence/rule_model_audit/migration_policy`）；`drift_check` 会跳过 `RUNTIME_MANAGED_TABLES` 并把 `skipped` 写入生成物 `meta/schemas/.drift_report.json`（不手改，运行工具刷新）。

---

## 12. 分阶段任务拆分

> 优先级：P0 = 触发后首批；P1/P2 为后续阶段。任务默认状态 `未开始（受触发门禁）`；Phase 0 可在评审后先行。每项完成必须附验收命令输出/测试证据，且不弱化既有门禁。
> **文件级实现蓝图、函数签名、迁移/API/测试接线与 PR 切片见 §17**（2026-12-20 基础设施复核后新增）。

> 进度（2026-12-20）：评审已确认并落码——Phase 0（TG-0.1..0.6）已完成（`e9fe4fa5`、`bdb76a2b`）；Phase 1 TG-1.1 已完成（`7c3b7beb`，PR-1.1），PR-1.2 执行面审批收敛已完成（`446efa22`），PR-1.3/TG-1.2 舰队发布+定向 flag 已完成（`ca887eb7`），PR-1.4/PR-1.5 TG-1.3/TG-1.4 registry+Agent 治理已完成（`763be488`），PR-1.6/TG-1.5 ops 接线已完成（`b3a51348`），PR-1.7/TG-1.6 live E2E 隔离环境用例已完成（`6d565196`；缺失隔离环境自动 skip；2026-12-21 在隔离库+本地 HTTP 服务实跑并补全为 5 passed：production 审批→执行/账本关联→rollout 暂停显式回滚、2 租户 rollout 健康门控失败自动回退、registry 验签失败零写入、Agent scope/预算拒绝；`43eeae9a`，临时服务/目录已清理）。Phase 1 代码/测试/文档完成。

### Phase 0：契约与守卫（无运行时表/API；可先启动）

| 任务 | 优先级 | 内容 | 依赖 | 验收 |
|---|---|---|---|---|
| **TG-0.1** 控制面契约 owner | P0 | 新增纯契约模块（`change_control_contract.py`/`approval_policy_contract.py`/`policy_decision_contract.py`/`fleet_rollout_contract.py`/`package_registry_contract.py`/`agent_governance_contract.py`）：状态机、错误码、字段清单、白名单摘要校验、与 `release_gate.APPROVAL_ENV_VARS`/`RELEASE_FEATURE_FLAGS` 的映射校验；**无 DB/无表** | 本 Spec 评审通过 | 单测正负向（非法迁移/自批/quorum/依赖范围/验签状态）；`rule_model_audit --strict` 0 error |
| **TG-0.2** 触发门禁与范围确认 | P0 | 更新 ADR-0002/0003 的边界记录（若评审确认触发 D6）；把新能力 flag 登记到 `RELEASE_FEATURE_FLAGS`（默认 off）；明确不建 CTS 的边界条款与旧 Spec §1.2 修订说明 | TG-0.1 | ADR 更新评审记录；词表 owner 单测；旧 Spec 交叉引用不冲突 |
| **TG-0.3** 只读投影 PoC | P1 | 纯只读函数从既有账本 + `audit_logs` + `release_history` 聚合“虚拟 change 视图”，验证控制面不存第二事实的可行性；不建表、不改 API 默认行为 | TG-0.1 | 投影一致性单测（账本→投影幂等/缺失降级）；不新增写路径 |
| **TG-0.4** 权限/菜单/UI 单源方案 | P1 | 确定最小新增权限码（建议 `governance:approve`/`governance:admin`/`registry:publish`）与复用矩阵；走 permissions 种子/`ui_view_config` 方案评审 | TG-0.1 | 权限单源守卫测试方案；不硬编码散落 |
| **TG-0.5** 文档与 SSOT 接线 | P1 | 本 Spec 纳入规范索引流程（git add 后运行 `python scripts/gen_specs_index.py`，不手改 INDEX）；`docs/TODO_LONGTERM.md` 新增 L22 链接；与旧 Spec §1.2/§14 交叉引用对齐 | 本 Spec | `python scripts/gen_specs_index.py --check`（入库后）；文档死链检查通过 |
| **TG-0.6** 迁移声明链与柔性门禁 | P1 | 将 `release_train_contract.MIGRATION_PHASES` 与实际迁移文件绑定（机器可读声明：`chain_id/phase/release_version/depends_on/rollback_strategy`，不改历史迁移）；把 `tools/migration_lint.py` 纳入 `metadata_gate`/CI 增量（新迁移失败即阻断，存量走 legacy 白名单）；补充每迭代柔性检查单（§10.5）与 PR 评审项；不新建迁移框架/在线变更平台 | TG-0.1、`migration_policy`、`migration_lint`、`release_train_contract` | 声明链正负向测试（contract 早于 expand / 同版本 expand+contract 拒绝）；新迁移 lint 0 FAIL；`metadata_gate` 含迁移 lint 后全绿不回归；检查单接入评审模板 |

### Phase 1：P0 能力（触发后首批，按增量逐步落表/API）

| 任务 | 优先级 | 内容 | 依赖 | 验收 |
|---|---|---|---|---|
| **TG-1.1** Change + Approval + Policy 控制面 | P0 | 落 `governance_change_requests`/`governance_change_request_targets`/`governance_approval_requests`/`governance_approval_decisions`/`governance_policy_decisions`（YAML+迁移+`RUNTIME_MANAGED_TABLES`+owner+服务+API）；实现 §5 流程、§6 策略/职责分离/quorum/过期/plan_hash 绑定/幂等/并发锁；与 `release_gate` 授权收敛（flag 灰度） | TG-0.1、TG-0.2、TG-0.3 | 迁移探针 3+ passed；服务/API 单测与正负向（自批/重复票/quorum/过期/plan mismatch/并发/跨租户/策略异常 deny/幂等）；无 payload 泄露断言；`rule_model_audit --strict`、`schema_lint`、迁移契约全绿 |
| **TG-1.2** Fleet Rollout + 定向 flag | P0 | 落 `rollout_plans`/`rollout_steps` + `FleetRolloutService` + API；实现 ring/canary、步间健康门控、暂停/续跑/回滚、自动回退；按 §7.4 决策扩展定向 flag（默认 off、稳定分桶、fail-closed） | TG-1.1、`package_delivery_ops`/`health_gate` | 多租户隔离 rollout 测试（环顺序/失败暂停/自动回退/续跑幂等/取消/跨租户不串）；健康门控 mock 正负向；flag 定向解析单测（优先级/百分比/非法值/表不可读）；无第二阈值 |
| **TG-1.3** Registry + 供应链验证 | P0 | 落 `package_registry_artifacts` + `PackageRegistryService` + API；发布/验签（Cosign 接口抽象，可先验签适配器/mock）/SBOM/provenance 引用；EP `dependencies` semver 解析与安装态冻结；服务集成 `artifact_ref` 强制校验 | TG-1.1、`extension_package_contract`、`release_train_contract` | 不可变版本/哈希篡改/签名失败/未验证/revoked/dep 约束不满足/环/降级需审批 等正负向；旧 manifest 兼容；跨租户隔离；registry 表无二进制/密钥；安装账本关联测试 |
| **TG-1.4** Agent 治理平面 | P0 | 落 `agent_principals`/`agent_runs`/`agent_tool_invocations` + `AgentGovernanceService` + API；自治分级/scope/预算/策略拒绝/工具调用证据；与 change/approval/policy 关联；最小只读/建议/执行审批链路 | TG-1.1、TG-0.4 | principal 默认 read_only；越 scope/超自治/超预算拒绝；自批拒绝；工具调用 append-only；provenance 反查（run→change→审批→账本）；撤销后拒绝；无 prompt/密钥入库；跨租户隔离 |
| **TG-1.5** 运维/可观测接线 | P0 | 控制面表纳入 `package_delivery_ops` 备份覆盖/恢复演练与健康摘要；事件映射接入现有告警形状；OTel 属性/最小指标接入；健康接口只读摘要（鉴权路由） | TG-1.1~1.4 | ops 测试（健康/告警/BACKUP 覆盖/恢复演练/降级 fail-closed）；无 payload 泄露；拓扑/告警回归；不新增阈值 |
| **TG-1.6** live E2E（governance） | P0 | 新增隔离库 live HTTP E2E：创建→提交→策略 require_approval→审批→执行→账本关联→回滚；多租户 rollout（2 租户+健康门控失败自动回退）；registry 验签失败零写入；Agent scope/预算拒绝 | TG-1.1~1.5 | `python d:\filework\test.py --file <新 e2e>` 全部通过且可信汇总；不污染主库（隔离 DB/临时服务清理） |

### Phase 2：P1 深化（依赖 Phase 1 稳定与真实运维需求）

| 任务 | 优先级 | 内容 | 依赖 | 验收 |
|---|---|---|---|---|
| **TG-2.1** CP 回滚对称与租户升级预览 | P1 | CP `config-apply` 对应 `config-revert` 逆计划（变更前快照引用 + 显式审批）；租户升级前快照/差异预览复用 `upgrade_preview_contract`/CP 导出，不建第二差异引擎 | TG-1.1、CD-4 | 正负向 revert/审批/租户隔离；升级预览一致；账本/审计 |
| **TG-2.2** 迁移执行/续跑与依赖运行时 | P1 | 将 `MIGRATION_PHASES`/`APPROVED_MIGRATION` 纳入 change 编排与续跑；升级时自动解析 semver 并冻结/比较依赖；contract 阶段回滚保护 | TG-1.3、AI-L8 | 迁移阶段顺序/续跑/幂等/contract 拒绝回滚；N-1 兼容回归 |
| **TG-2.3** OTel/SLO/事故联动与 DLQ | P1 | 全链路 OTel 属性与最小指标上线；SLO 门禁/burn-rate 告警接入现有 SLO 文档与 `ENABLE_RELEASE_TRAIN_GATES`；重试/DLQ 策略（有界、可观测、人工介入） | TG-1.5 | 指标/告警映射测试；重试上限与不重试负向；告警形状一致 |
| **TG-2.4** WORM 审计与租户级恢复 | P1 | 审批/策略/工具调用不可变留存与归档；控制面表纳入备份/恢复演练；租户级配置恢复演练（基于导出/revert，不做副本表） | TG-1.5、`recover_db` | 恢复后账本/投影一致；只追加约束测试；演练报告更新 |
| **TG-2.5** 环境差异/密钥/连接引用治理 | P1 | 明确环境差异配置与密钥只走 `deploy_topology`/env/密钥设施；控制面与包只存引用；扫描守卫禁止密钥/环境值进控制面表/日志 | TG-1.1 | 守卫测试（负向：密钥样式/payload 字段写入拒绝）；拓扑扫描回归 |
| **TG-2.6** Schema 演进与迁移柔性强化（行业基线） | P1 | 在 TG-0.6 基础上补：周期只读 drift 检测（复用 `drift_check`，不与迁移并发）；大表回填/后台迁移规范（分批、checkpoint、verify、可续跑、超时/锁超时）；在线 DDL 锁策略复用 PG `lock_timeout/statement_timeout`；`monitor_migrations` 结果接入健康摘要/告警（复用现有形状）；contract 弃用窗口与引用扫描证据；评估（不默认采用）双写/阴影读框架与每租户 schema（D-14） | TG-0.6、TG-1.5 | 正负向单测/演练：长回填续跑、锁超时/重试、周期 drift 不误报、contract 引用扫描阻断、监控降级 fail-closed；不引入第二迁移框架；既有门禁全绿 |

### Phase 3：P2 生态与开发者体验

| 任务 | 优先级 | 内容 | 依赖 | 验收 |
|---|---|---|---|---|
| **TG-3.1** CLI/SDK/scaffold | P2 | 封装既有控制面/包 API 的 CLI/SDK 与包脚手架（不建第二套工具链）；模板生成 CP/EP manifest/测试骨架 | TG-1.x | CLI 契约测试；roundtrip；不重复实现校验 |
| **TG-3.2** 租户模拟器/预览环境 | P2 | 隔离租户沙箱模拟安装/升级/回滚与影响分析（复用虚拟分发仿真/隔离 DB），不接生产数据 | TG-2.1 | 沙箱隔离测试；虚拟分发回归 |
| **TG-3.3** 发布者门户/包目录/许可/Usage | P2 | 发布者自助发布、目录/认证/许可/订阅、租户 usage 分析（面向商业化；复用 registry/审计/账本事实） | TG-1.3、TG-2.3 | 权限/租户隔离/审计；无第二事实源 |

### 12.4 整体实施路线图与阶段门禁（整合 Migration / 柔性敏捷）

| 阶段 | 范围（治理 + 迁移/柔性） | 进入条件 | 退出/门禁 |
|---|---|---|---|
| **Phase 0** | 控制面契约/守卫/只读投影 + **TG-0.6 迁移声明链、migration_lint 入 CI、每迭代柔性检查单** | 本 Spec 评审；D-01/D-02 确认；不建新表 | 契约正负向单测；`rule_model_audit --strict`、`metadata_gate` 全绿；检查单进入评审模板；无运行时行为变化 |
| **Phase 1** | P0 治理：Change/Approval/Policy、Fleet Rollout、Registry/供应链、Agent 治理、运维接线、live E2E；所有新表按 §10.5 以 additive/runtime-managed 迁移落地 | Phase 0 完成；feature flag 默认关闭；迁移门禁生效；现行 CP/EP/seed/flag 基线测试绿 | 各 TG DoD；迁移/幂等/回滚/verify/PG 等价/无泄露测试；live E2E 可信通过；旧路径可回退（关 flag） |
| **Phase 2** | P1：CP 回滚对称/租户升级预览、迁移续跑与依赖、OTel/SLO/DLQ、WORM/租户恢复、环境差异与密钥引用、**TG-2.6 schema 演进与迁移柔性强化** | Phase 1 稳定运行；真实运维/回滚/观测需求出现；TG-0.6 已生效 | 回填/续跑/锁超时/周期 drift/contract 引用扫描正负向；告警/巡检回归；不新增第二迁移框架/阈值 |
| **Phase 3** | P2：CLI/SDK/scaffold、租户模拟器、发布者门户/包目录/许可/Usage | Phase 2 出口；商业化/生态需求明确 | 权限/租户隔离/审计；复用既有 registry/账本事实；不复制解析/校验逻辑 |

**顺序原则**：Migration 柔性门禁（TG-0.6）与 Phase 1 并行启动但不依赖控制面表；任何 Phase 1 新表必须先通过该门禁；`TG-2.6` 依赖真实回填/长期运维需求，避免提前造在线变更平台。

---

## 13. 验收与测试矩阵

### 13.1 按能力分类的最小测试集

| 类别 | 必须覆盖 | 说明 |
|---|---|---|
| 契约单测 | 状态机合法/非法迁移、错误码、词表 owner 一致性、`release_gate` action 映射、依赖版本范围解析、验签状态迁移、白名单 JSON 摘要 | 纯函数，快速，CI 必跑；新 owner 落 `meta/tests/...` 或 `tools/tests/...`（按归属） |
| 迁移与元数据 | 每张新表 v 迁移 SQLite+PG/回滚、迁移探针、`RUNTIME_MANAGED_TABLES` 登记、YAML↔迁移字段双向一致、`semantics.json_contract`、owner 枚举不写 `enum_values` | 沿用 v629/v630/v631 模式与 `metadata_driven` 守卫 |
| 服务/API | 创建/提交/策略/审批/quorum/职责分离/过期/执行/取消/回滚/幂等/并发冲突/跨租户隔离/账本关联/无 payload 泄露 | 用既有 API 测试夹具；权限复用与角色矩阵 |
| rollout | ring 顺序、环未完成禁止下一环、健康门控失败暂停/自动回退、续跑幂等、取消、失败隔离、flag 定向解析优先级/百分比稳定性/fail-closed | mock 健康探针/执行面；不新增阈值 |
| registry/供应链 | 不可变版本、sha256 篡改、验签失败/未签名策略、SBOM/provenance 缺失策略、revoked/deprecated、依赖不可解/环/降级需审批、旧 manifest 兼容 | 签名适配器可 mock（测试不依赖外网）；生产接线用 Cosign 文档/演练 |
| Agent 治理 | 身份/scope/自治降级/预算/工具白名单/策略拒绝/append-only/撤销/自批拒绝/证据反查/无 prompt 密钥入库 | 负向优先；与真实 `test.py` 单入口一致 |
| 运维/恢复 | 控制面表备份覆盖、恢复演练校验、健康摘要降级 fail-closed、告警映射、OTel 属性/指标、无阈值重复定义 | 扩展现有 `tools/tests` |
| live E2E | 隔离库+本地 HTTP+真实 SQLite：完整 change→审批→执行→回滚；多租户 rollout；registry 失败零写入；Agent 拒绝链 | 新增 `meta/tests/e2e/test_governance_live_e2e.py`（或等价命名）；环境变量隔离 DB/服务；清理临时资源 |
| 安全/静态守卫 | 无硬编码密钥/环境事实（`validate_deploy_topology --scan-all`）、无直接 pytest、无绕过 `release_gate`、无第二词表/阈值/解析器、权限/菜单单源 | CI schema-check + 现有守卫扩展；负向桩测试 |
| 文档/SSOT | 新 owner 被 `rule_model_audit` `doc_ssot`/`layered_delivery`/`metadata_driven` 引用；`gen_specs_index.py --check`（入库后）；无复制清单/阈值 | `rule_model_audit --strict` 0 error/0 warning |

### 13.2 统一验收命令（按仓库约定）

```powershell
# 单个/批量测试（唯一入口，禁止直接 pytest）
python d:\filework\test.py --file <test_path>[,<test_path2>...]

# 契约/静态/元数据门禁（按增量）
python -m meta.tools.rule_model_audit --strict
python -m meta.tools.schema_lint
python -m meta.tools.migration_equivalence --check

# 迁移相关（编码后按实际文件）
python d:\filework\test.py --file meta\tests\migrations\<new_migration_test>.py

# 拓扑/发布门禁相关
python tools\validate_deploy_topology.py
python d:\filework\test.py --file tools\tests\test_release_gate.py
python d:\filework\test.py --file tools\tests\test_package_delivery_ops.py

# 文档索引（新 spec 入库 git add 后；不手改 INDEX）
python scripts\gen_specs_index.py --check

# 前端（若 Phase 1 最小面板落地）
npx eslint <changed files>; npx vitest run <changed spec files>
```

### 13.3 完成定义（DoD，每个 TG 任务）

1. 代码 owner/契约/迁移/服务/API/测试齐备，且不弱化/删除既有断言；
2. 相关单测 + 既有回归 + `rule_model_audit --strict` + `schema_lint` 通过（迁移任务加迁移契约/SQLite/PG 快照检查）；
3. 新表已登记 `RUNTIME_MANAGED_TABLES`、YAML↔DDL↔owner 三方一致；新 JSON 列有 `json_contract`；
4. 权限/菜单/UI 复用或单源登记；审计不泄露 payload/密钥；
5. live E2E 证据（Phase 1 起）与隔离环境清理；
6. Spec/TODO/ADR/runbook 状态同步（不手改生成物）。

---

## 14. 风险与回滚

| 风险 | 影响 | 缓解/回滚 |
|---|---|---|
| 控制面表/索引与既有账本状态不一致 | 发布误判、重复执行 | 账本为事实源；投影可重建；`CHANGE_LEDGER_DIVERGENCE` fail-closed + 告警；控制面只见索引不存 payload |
| 审批模型与 `APPROVED_*` 双轨冲突/绕过 | 权限钻空子 | 单点授权解析（§6.3）；feature flag 默认关闭；负向测试覆盖“无审批直连执行面拒绝”；break-glass 强制审计+告警 |
| 多租户 rollout 故障扩散 | 批量租户受影响 | 环/金丝雀先行；步间健康门控；并发锁 + 租户隔离；`auto_rollback` 可配置；`paused` 人工介入；回滚不执行 down migration |
| Registry 验签/依赖解析引入发布阻塞 | 交付变慢 | staging/内部可配置 unsigned 但留痕；旧直传路径 feature flag 兼容；验签适配器可替换；失败零写入且错误码明确 |
| Agent 权限过大/提示注入导致越权 | 数据泄露/破坏 | 默认 read_only；scope+短时凭证；工具白名单；策略每次评估；禁止自批/自合并；沙箱隔离；工具返回内容不视作指令；预算上限与撤销 |
| 新表/迁移膨胀与维护成本 | 复杂度上升 | 只建 §4.2 最小表；不建模板/锁/路由/landscape/策略 DSL；复用既有账本/探针/阈值；Phase 0 先契约与只读投影；每表单写入口 |
| 与共享工作区/未合并迁移冲突 | 迁移撞号/回归 | 编码前以合并后主干重排 v 号；不修改他人脏文件；新测试独立文件登记；不盲目重生成公共产物（如 capability matrix/INDEX） |
| 过度设计/早建系统 | 投入浪费 | Phase 1 严格按触发条件与评审；每阶段可独立停下；P1/P2 不做重型多实例 ALM；对外部标准优先复用 |

**整体回滚策略**：Phase 1 功能全部在 feature flag 默认关闭后灰度；关闭 flag 即回到现有 CP/EP/seed/flag + env 审批路径（控制面表保留只读/可忽略，不影响执行面）；新增迁移只做 additive 表/列，回滚脚本按既有迁移规范提供，不在生产中执行 drop 数据。

---

## 15. 决策快照与开放问题

> 各评审点的头部产品对标研究与推荐结论见 **§17.10**（2026-12-20 补充研究）；下表为决策快照。
> **评审结论（2026-12-20 已确认）**：D-01..D-14 全部按本 Spec 建议采纳（其中 D-04 的三码最小集与 `release_approver` 角色、D-05 的 `feature_flag_targeting_rules` 已定稿）；开放问题 1–5 的结论见本节末。

| 编号 | 问题 | 评审结论（2026-12-20 已确认；写入 ADR/owner） |
|---|---|---|
| **D-01** | 是否正式触发 ADR-0002 D6？ | 触发条件 1/2/4 已由本场景满足；建议评审确认后更新 ADR-0002 状态记录，并按“瘦身基线”实施（不建 `rule_package*` 三表/全局发布重构） |
| **D-02** | 新控制面与旧 Spec §1.2 的关系 | 旧硬非目标（CTS/传输层/TMS/传输锁/路由）保留；新增“薄控制面”仅编排+索引投影，不存 payload、不替代执行面；在旧 Spec §1.2 增加指向本文的边界注释（不改变原非目标） |
| **D-03** | Change 是否强制所有包交付必经？ | 否。控制面开启后受保护动作需有效 change/审批；旧 API 保留独立可用但记录 legacy 审计；通过 flag 灰度收敛，不做一刀切迁移 |
| **D-04** | 新增权限码命名与最小集 | 仅 `governance:approve`、`governance:admin`、`registry:publish`（其余复用 `rule_center:read/write`）；新增专用角色 `release_approver` 承载 `governance:approve`（不默认给写权限角色）；职责分离在服务层硬约束（admin 不豁免、Agent 不授票）；对标见 §17.10 |
| **D-05** | 定向 feature flag 数据表达 | 建议新建 `feature_flag_targeting_rules`（规则/分段/百分比，确定性分桶），**不改** `feature_flag_overrides` 既有语义与唯一键；对标依据见 §17.10；Phase 0 决策并记录 |
| **D-06** | 策略引擎选型 | 首期内置确定性规则（`builtin`）；P1 评估 OPA/Cedar 适配器，不自研 DSL；策略版本化、失败即 deny |
| **D-07** | 制品签名是否生产强制 | staging/内部允许可配置 unsigned 但留痕；production 强制签名（可经策略按包类型调整）；验签失败零写入 |
| **D-08** | Agent 默认自治级别与执行边界 | 默认 `read_only`；`execute_bounded` 仅非生产且不覆盖 production 删除/回滚/权限/密钥/contract 迁移/跨租户批量；每个 principal 需人类 owner；**Agent 不得作为审批人/审批票、不得合并自己发起的变更**；对标见 §17.10 |
| **D-09** | 健康/告警阈值是否复制 | 不复制；引用 `spec-ops`/`deploy_topology`/`health_gate`/`backup_ops`/`package_delivery_ops` owner；本文只定义事件映射与步骤状态 |
| **D-10** | 制品存储选型 | 首期允许对象存储/本地 registry 适配器（接口抽象 `storage_uri`），生产推荐 OCI；不把二进制存入平台 DB |
| **D-11** | rollout 异步执行方式 | 首期同步/后台线程沿用现有调度（`ops_scheduler` 等），不引入新 MQ；有界重试+暂停/续跑；P1 再评估异步化 |
| **D-12** | 控制面与既有 `release_history` 的关系 | `governance_change_request_targets.release_id` 只存引用；发布记录字段仍由 `release_gate.RECORD_FIELDS` 拥有；不改字段，必要时通过 `approval`/`notes` 关联 |
| **D-13** | 每次迭代是否强制 migration/柔性评审 | 否“强制写 migration”，是“强制做变更分类”（§10.5）：仅 schema/数据/运行期表变更触发迁移契约与 expand-contract 声明；纯代码/配置/文档迭代不造空迁移，但必须过兼容/flag/回滚检查；共享 schema 下 DDL 不做租户环分批 |
| **D-14** | 是否引入每租户 schema/独立库或第二迁移工具 | 当前不采用：维持共享 schema + expand-first + 租户 flag 灰度 + 延迟 contract（§10.6）；不引入 Flyway/Liquibase/Atlas/Bytebase 作为第二迁移框架；仅在强合规隔离/单租户规模/迁移 SLA 无法满足时另立 ADR 评估 |

**开放问题（2026-12-20 评审确认）**：

1. **分批**：Phase 1 按 TG-1.1 → 1.2 → 1.3 → 1.4 分批，每批验收通过后再开放下一 flag，不一次性覆盖 G1–G5。
2. **命名空间 = 发布者身份**；外部发布者/伙伴制品必须签名 + 签名身份在白名单，内部 `platform` 命名空间与外部隔离（跨 publisher 依赖须目标 publisher 在信任白名单）。
3. **审批人**：`governance:approve` 绑定独立人类角色 `release_approver`（不默认授予写权限角色/默认开发者）；**不做多级审批模板**，首期仅 quorum（`any_of`/`all_of`/`percent`）。
4. **租户级恢复放 P1**；Phase 1 仅将新增控制面表纳入现有备份覆盖清单与恢复演练检查（复用 `package_delivery_ops`/`recover_db`）。
5. **OTel**：Phase 1 先落结构化日志 + Prometheus 指标 + 统一属性（`change_code`/`tenant_id`/`package_version`/`agent_run_id`/`principal_code`），不新建后端；OTel SDK 作为门面可选。

---

## 16. 关联文档与外部证据

### 16.1 仓库内文档/代码锚点

- [spec-layered-config-delivery-ai-coding-2026-12-19.md](spec-layered-config-delivery-ai-coding-2026-12-19.md)（§1.2/§3/§6.1/§7/§9/§12/§13/§14）
- [spec-ops-topology-deploy-infra-2026-12-17/spec.md](spec-ops-topology-deploy-infra-2026-12-17/spec.md)（§3.4/§3.5/§3.6/§3.7/§3.8/§3.11）
- [spec-rule-model-evolution-2026-12-18.md](spec-rule-model-evolution-2026-12-18.md)（§15）
- [ADR-0002-rule-package-alm-boundary.md](../adr/ADR-0002-rule-package-alm-boundary.md)（D6）
- [ADR-0003-customizing-transport-and-doc-conversion-boundary.md](../adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md)
- [ADR-0004-layered-config-delivery-change-mode.md](../adr/ADR-0004-layered-config-delivery-change-mode.md)
- 代码 owner：`meta/core/customizing_package.py`、`meta/core/extension_package_contract.py`、`meta/core/release_train_contract.py`、`meta/core/feature_flags.py`、`tools/lib/release_gate.py`、`tools/lib/package_delivery_ops.py`、`tools/lib/release_manifest.py`、`tools/config/deploy_topology.yaml`
- 运行时：`meta/services/rule_package_delivery_service.py`、`meta/services/release_flag_service.py`、`meta/services/master_data_seed_service.py`、`scripts/recover_db.py`、`meta/tools/rule_model_audit.py`、`meta/tools/schema_lint.py`、`meta/tools/drift_check.py`
- 测试基线：`meta/tests/e2e/test_layered_delivery_live_e2e.py`、`meta/tests/service/package/test_extension_package_install_runtime.py`、`tools/tests/test_package_delivery_ops.py`、`meta/tests/service/rule/test_rule_layered_phase0_guards.py`
- Runbook：`docs/runbooks/package-release-train.md`（现有发布列车/回滚审批点；Phase 1 扩展治理 runbook）

### 16.2 外部对标证据（2026-12-20 研究时读取）

> 仅作为对标证据，不是本仓库决策真源；具体页码/更新日期以来源页面为准。

| 主题 | 来源 |
|---|---|
| SAP BTP 中心化 transport / 审计 / 跨环境 / 回滚 / 可观测 | `https://architecture.learning.sap.com/docs/ref-arch/b51e91`；`https://sap.gugulii.com/docs/sap-btp/btp-e06/` |
| Salesforce 2GP 不可变版本 / Agent 治理与部署审批 | `https://developer.salesforce.com/docs/platform/pkg2-dev/guide/sfdx-dev-dev2gp.html`；`https://www.salesforce.com/blog/platform-winter-27-release/`；`https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/devops_center_dev.pdf` |
| ServiceNow Build Agent 部署/治理、Update Set API | `https://www.servicenow.com/docs/r/zurich/application-development/build-agent-deployment.html`；`https://www.servicenow.com/docs/r/zurich/application-development/build-agent-governance.html`；`https://www.servicenow.com/docs/r/de-DE/api-reference/rest-apis/cicd-update-set-api.html` |
| Power Platform ALM / Solution / Pipelines / Delegated deployments | `https://learn.microsoft.com/en-us/power-platform/alm/`；`https://learn.microsoft.com/en-us/power-platform/alm/solution-concepts-alm`；`https://learn.microsoft.com/en-us/power-platform/alm/pipelines`；`https://learn.microsoft.com/en-ca/power-platform/alm/delegated-deployments-setup` |
| Agent 沙箱/权限/治理（GitHub Copilot、Claude Code、Microsoft） | `https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent`；`https://docs.claude.com/en/docs/claude-code/security`；`https://learn.microsoft.com/en-us/copilot/code/code-admin` |
| MCP 安全最佳实践/规范 | `https://modelcontextprotocol.io/docs/draft/tutorials/security/security_best_practices`；`https://modelcontextprotocol.io/specification/2025-11-25` |
| 渐进发布/健康分析 | `https://argo-cd.readthedocs.io/en/release-3.2/user-guide/application-specification/`；`https://argoproj.github.io/argo-rollouts/features/analysis/`；`https://launchdarkly.com/blog/release-autopilot-releases-that-run-themselves/` |
| 签名与供应链 | `https://docs.sigstore.dev/cosign/signing/signing_with_blobs/` |
| 策略决策日志 | `https://www.openpolicyagent.org/docs/management-decision-logs` |
| 漂移检测 | `https://www.hashicorp.com/ja/blog/detecting-and-managing-drift-with-terraform` |
| 数据库迁移工具对比（2026） | `https://www.bytebase.com/blog/top-database-schema-change-tool-evolution/` |
| 版本化迁移/在线迁移规范（GitLab） | `https://docs.gitlab.com/ee/development/migration_style_guide.html` |
| 声明式 schema 漂移检测（Atlas） | `https://atlasgo.dev/use-cases/drift-detection`；`https://atlasgo.io/changelog/github-action-migrate-drift` |
| Expand-Contract / 无共享 staging 的风险演进 | `https://www.prisma.io/blog/ship-risky-schema-changes-without-a-shared-staging-database`；`https://www.kbytechnologies.com/devops-automation/expand-contract-zero-downtime-schema-migrations`；`https://nexzem.com/blog/zero-downtime-database-migrations-expand-contract` |
| 渐进式暴露 / 蓝绿与迁移期 feature flag | `https://learn.microsoft.com/zh-cn/azure/well-architected/operational-excellence/safe-deployments`；`https://d1.awsstatic.com/events/reinvent/2021/Using_feature_flags_to_avoid_downtime_during_migrations_sponsored_by_LaunchDarkly__DOP212-S.pdf`；`https://www.growthbook.io/insights/blue-green-deployment` |
| 多租户 schema 管理 | `https://learn.microsoft.com/ja-jp/previous-versions/sql/database/saas-multitenantdb-schema-management?view=azuresql`；`https://inria.hal.science/hal-03381116/file/camera_ready.pdf` |
| 审批策略/审批定义/审批规则（2026-12-20 补研） | `https://www.servicenow.com/docs/r/australia/it-service-management/change-management/change-approval-policy.html`；`https://www.servicenow.com/docs/r/it-service-management/change-management/create-approval-definitions.html`；`https://www.servicenow.com/docs/r/build-workflows/workflow-studio/ask-approval-action-designer.html` |
| 部署环境必需审批/禁止自审（2026-12-20 补研） | `https://safeguard.sh/resources/blog/protect-deployment-secrets-from-contractors-with-environments`；`https://learn.microsoft.com/en-us/azure/deployment-environments/tutorial-deploy-environments-in-cicd-github` |
| 定向规则/分段/百分比与评估上下文（2026-12-20 补研） | `https://launchdarkly.netlify.app/features/feature-flags/`；`https://skillselion.com/skills/launchdarkly/agent-skills/configs-targeting`；`https://openfeature.dev/docs/reference/concepts/evaluation-context/`；`https://docs.datadoghq.com/feature_flags/concepts/evaluation_context/`；`https://flagd.dev/architecture-decisions/flag-configuration/` |
| 签名策略控制器 enforce/warn 与信任约束（2026-12-20 补研） | `https://docs.sigstore.dev/policy-controller/overview/`；`https://docs.sigstore.dev/policy-controller/installation/`；`https://docs.docker.com/learn/content/only-run-trusted-images-in-production/` |
| 策略引擎定位 OPA vs Cedar（2026-12-20 补研） | `https://openleash.ai/blog/where-policy-engines-stop-for-ai-agents/`；`https://www.truefoundry.com/pt/blog/claude-code-enterprise-mcp-gateway`；`https://aws.amazon.com/ko/blogs/tech/agentic-ai-foundation-platform-part3/` |
| 迁移门禁与评审留痕（2026-12-20 补研） | `https://docs.liquibase.com/secure/deliver-changes-6-0/design-your-deployment-pipeline`；`https://www.bytebase.com/blog/how-to-build-cicd-pipeline-for-database-schema-migration/`；`https://documentation.red-gate.com/fd/tutorial-fleet-rollout-with-migrations-based-deployment-342852719.html`；`https://safeguard.sh/resources/blog/review-database-migrations-and-change-logs-for-security-impact-with-safeguard` |
| 渐进发布/分析暂停与回滚指标（2026-12-20 补研） | `https://argoproj.github.io/argo-rollouts/features/analysis/`；`https://argoproj.github.io/argo-rollouts/features/specification/`；`https://argo-rollouts.readthedocs.io/en/latest/features/controller-metrics/` |
| Agent 三权分离/有界非人主体（2026-12-20 补研） | `https://techcommunity.microsoft.com/blog/AzureArchitectureBlog/enterprise-github-governance--agentic-development-reference-architecture-and-wor/4575986`；`https://vantagepoint.io/docs/salesforce-release-checklist` |

---

## 17. 实现蓝图（基础设施复核后的文件级改造清单，2026-12-20）

> 本节把 §3–§13 的契约落到具体文件/函数/迁移/路由/测试与 PR 切片。路径基于 `d:\filework\excel-to-diagram`。实施前先以合并后主干复核迁移最大版本号（**2026-12-20 二次复核：主干已有 `v635`/`v636` quality 迁移，PR-1.1 已落 `v633`/`v634`，后续切片从 `v637` 起顺延（v637~v640）；禁止撞号/改写他人迁移文件**）。

### 17.1 基础设施复核结论（原假设 vs 核实事实）

| # | 原 Spec 假设/表述 | 核实事实（文件/代码） | 处理 |
|---|---|---|---|
| 1 | 新 API 接入 `meta/api/wiring.py`（§11 原规则 4） | `wiring.py` 只做 hook/port/BO action 注册；Flask blueprint 在 `meta/server.py` 注册（`rule_center_bp` 约 L1322–L1326） | **已修正 §11 规则 4**：新 `meta/api/governance_api.py` + `meta/server.py` 注册 |
| 2 | 响应 `{ok,data,error}` 风格（§5.3） | `meta/api/_response_contract.py` 提供 `ok(data, message=None)`、`ok_list`、`ok_message`、`error_response(message, error_code=..., status=..., details=...)`；`meta/api/rule_center_api.py` 用 `@login_required` + `@require_permission('<code>')`（`decorators.py`，内调 `permission_gate.evaluate_code`，admin 特权在 RBAC 层短路） | 保持；**职责分离/自批禁止必须在服务层硬校验**，不能只靠装饰器（admin 可绕过 RBAC） |
| 3 | 权限码经 permissions 种子单源登记（§5.6/D-04） | v629 既有模式：迁移内 `PERMISSIONS: Tuple[Tuple[str,str], ...]` + `meta.migrations._seed_helper.ensure_permissions(conn, PERMISSIONS)`，`verify()` 用 `verify_permissions(conn, codes)`；菜单/UI 单源为 `init_menu_permissions.py`/schema `ui_view_config` | 新权限码随对应建表迁移补种并进 `verify()`；不建第二权限体系 |
| 4 | `ENABLE_*` 开关登记 `RELEASE_FEATURE_FLAGS`（§5.6） | 存在两套 flag：legacy `feature_flags.is_enabled()`（`DEFAULT_FLAGS` 缺省 True、不读覆盖表）与发布列车 `resolve_release_flag(flag, overrides=..., env=...)` + `load_feature_flag_overrides(ds)` + `ReleaseFlagService.effective()`（默认 off、env 合法 token > 覆盖表 > 默认、fail-closed；`effective()` 的 `env` 默认 `None`，不自动读 `os.environ`） | **已修正 §5.6**：只能用发布列车通道；禁止 `is_enabled()`；需要 env 覆盖时显式传 `env=os.environ` |
| 5 | 迁移契约函数/"metadata_gate 9 步" | `migration_policy.NEW_MIGRATION_CONTRACT_FUNCTIONS` = 6 个：`requires_tables/prerequisites/migrate/verify/rollback/migrate_pg`；`migration_lint` L1–L8 已存在并已接入 `metadata_gate`（PR-0.2 起为第 10 步，存量 `tools/migration_lint.legacy.yaml` 只减不增；9 步：declaration_gate/schema_lint/sync_schema_sqlite/sync_schema_pg/drift_check/capability_matrix/migration_equivalence/rule_model_audit/migration_policy）；`RUNTIME_MANAGED_TABLES` 被 schema_generator/sync_schema/schema_lint/drift_check 统一跳过；`drift_check` 生成 `meta/schemas/.drift_report.json` | 迁移按 v631 模板（`downgrade = rollback` 别名）；**已同步 §10.5**（6 函数 + `GATE_STEPS` 以代码为准）；`migration_lint` 已按 PR-0.2 接入 `metadata_gate`（带 `tools/migration_lint.legacy.yaml` 存量白名单） |
| 6 | 执行面入口泛称 "`plan/apply`"（§5.2） | 实际方法：`RulePackageDeliveryService.plan_import/apply_import/rollback_installation/uninstall_installation/get_installation/list_installations/record_deployment/update_status`；`MasterDataSeedService.plan_import/apply_import/record_deployment/update_status`；`ReleaseFlagService.effective/set_override/clear_override/list_flags/get_override`；审批 env 以 `approval_env: Mapping[str,str]` 传入并由服务内调 `release_gate.require_approval(action, env_var, env=...)` | **已同步 §5.2 与 §11 规则 6**：蓝图按真实签名接线；`approval_env` 仅服务端构造 |
| 7 | 审计写 `audit_logs`（§5.6） | 既有服务用 `meta.core.audit_service.AuditService(ds).log(object_type=..., object_id=..., action=..., user_id=..., user_name=..., old_data=..., new_data=..., extra_data={...})`（见 `RulePackageDeliveryService._audit`，异常不阻断业务） | 新服务沿用 `AuditService.log`；不手写 INSERT |
| 8 | rollout 复用健康/告警/备份（§7.3/§11） | `tools/lib/package_delivery_ops.py`：`collect_package_delivery_health`、`evaluate_package_delivery_alerts`、`map_package_delivery_event`、`backup_coverage_report`、`inspect_restored_ledgers`；`BACKUP_COVERED_LEDGER_TABLES` 在 `package_delivery_ops.py`（表名常量来自 `tools/lib/package_delivery_contract.py`） | TG-1.5 扩展该 owner 的覆盖清单/事件映射；不新增阈值 |
| 9 | 新 JSON 列 `semantics.json_contract` 由 owner 校验（§4.1） | YAML 的 `semantics.json_contract` 是声明（架构测试 `meta/tests/architecture/test_target_master_metadata_md.py` 校验缺口）；运行期校验靠 `meta/core/json_contract.py` 的按对象校验函数（`validate_*`/`validate_object_json`） | 新 JSON 摘要校验函数放各自 `*_contract.py` 并在服务写入口强制调用；YAML 同步写 `json_contract` |
| 10 | live E2E 形态（§13） | `meta/tests/e2e/test_layered_delivery_live_e2e.py` 依赖外部已启动隔离后端 + `E2E_BASE_URL`/`E2E_DB_PATH`（缺失则 skip）；`LiveClient` 用 `/api/v1/auth/dev-login?username=admin` 取 cookie | governance live E2E 复用同模式（独立新文件 + 独立隔离库/端口） |

### 17.2 Phase 0 文件级蓝图（无运行时表/API）

| 文件 | 类型 | 内容/接口要点 | 测试（`test.py --file`） |
|---|---|---|---|
| `meta/core/change_control_contract.py` | 新增 | `CHANGE_TYPES`、`CHANGE_STATUSES`、`TARGET_STATUSES`、`ALLOWED_TRANSITIONS: Dict[str, Tuple[str,...]]`、`validate_transition(cur, nxt)`（非法抛带错误码异常）、`validate_change_payload(data)`（白名单键/摘要形状，拒 payload/密钥键）、`new_change_code(env, prefix)` | `meta/tests/core/test_governance_contracts.py` |
| `meta/core/approval_policy_contract.py` | 新增 | `REQUIRED_APPROVALS`、`APPROVAL_DECISIONS`、`validate_action(action)`（必须 ∈ `release_gate.APPROVAL_ENV_VARS` keys，只读引用不复制词表）、`required_quorum(risk_level, env)`、`expires_at_for(policy)` | 同上 |
| `meta/core/policy_decision_contract.py` | 新增 | `EFFECTS`（词表唯一见 §4.3.4）、`REASON_CODES`、纯函数 `evaluate_builtin(subject, action, resource, *, env, risk_level, target_count) -> dict`（确定性、按 §6.2 最小集）、`validate_summary_json` | 同上 |
| `meta/core/fleet_rollout_contract.py` | 新增 | `ROLLOUT_STATUSES`、`STEP_STATUSES`、`ALLOWED_TRANSITIONS`、`validate_rings(rings, targets)`（环完整/顺序/租户唯一）、`validate_step_transition` | 同上 |
| `meta/core/package_registry_contract.py` | 新增 | `ARTIFACT_STATUSES`、semver 解析 `parse_constraint/ satisfies(version, constraint)/resolve_dependencies(manifest, available)`、`validate_artifact_metadata(meta)`（拒二进制/密钥键）、`validate_signature_policy` | 同上 |
| `meta/core/agent_governance_contract.py` | 新增 | `AUTONOMY_LEVELS`（词表唯一见 §4.3.7）、`PRINCIPAL_TYPES`、`PRINCIPAL_STATUSES`、`RUN_STATUSES`（词表唯一见 §4.4.4）、`validate_scope`、`autonomy_allows(level, action)`、`validate_tool_call_evidence` | 同上 |
| `meta/core/release_train_contract.py` | 修改 | `RELEASE_FEATURE_FLAGS` 增加 `ENABLE_CHANGE_CONTROL_PLANE/ENABLE_FLEET_ROLLOUT/ENABLE_PACKAGE_REGISTRY/ENABLE_AGENT_GOVERNANCE`（`default: False` + 描述） | `meta/tests/service/feature/test_feature_flags_eng.py` 及新增契约单测 |
| `tools/lib/release_gate.py` | 修改 | 保留 `APPROVAL_ENV_VARS`/`approval_record`/`require_approval` 不变；新增纯函数 `env_approval_granted(action, env=None) -> bool`（只判 env token，供收敛层复用，不改变旧 fail-closed 语义） | `tools/tests/test_release_gate.py` |
| `meta/core/migration_declaration.py`（可选，TG-0.6） | 新增 | 声明链解析 `parse_declarations()`：`chain_id/phase/release_version/depends_on/rollback_strategy`，校验 contract 晚于 expand 且不得同版本；不改历史迁移 | `meta/tests/core/test_migration_declaration_chain.py` |
| `meta/tools/metadata_gate.py` + `tools/migration_lint.py`（TG-0.6） | 修改 | 在 `GATE_STEPS` 增 `migration_lint`（增量/失败阻断；存量走 `tools/migration_lint.legacy.yaml`），先跑全量基线确认 0 FAIL 再入库 | `meta/tests/migrations/...` + `metadata_gate --steps migration_lint` |

### 17.3 Phase 1 数据层蓝图（YAML + 迁移 + 守卫）

统一模式（逐表照做，参数化到 `meta/migrations/_seed_helper.py`）：

1. `meta/schemas/<table>.yaml`：`id/name/table_name/tenancy/description/fields/semantics/indexes`；不写 `enum_values`/`CHECK`；`semantics.json_contract` 只写 JSON 摘要列（`type: object/array` + 键 owner 说明）；`tenancy` 按 §4.3（平台控制面表可 `exempt`，带 `tenant_id` 的目标/步骤表按既有租户表口径）。
2. `meta/migrations/v<NNN>__<desc>.py`：照 `v631__feature_flag_overrides.py` 模板（文件头 `# ALLOW_RAW_SQL:` 说明 DDL 归迁移；`REQUIRED_COLUMNS`/`EXPECTED_INDEXES`；`requires_tables/prerequisites/migrate/verify/rollback/migrate_pg`；`downgrade = rollback`；需要权限码时 `PERMISSIONS` + `seed_helper.ensure_permissions/verify_permissions`）。
3. `meta/core/schema_generator.py`：`RUNTIME_MANAGED_TABLES` 增加新表名；运行 `drift_check` 刷新 `meta/schemas/.drift_report.json`（生成物，只允许新增 `runtime_managed` 条目）。
4. `meta/tests/migrations/test_v<NNN>__<desc>.py`：参照 `test_v631_feature_flag_overrides.py`（建表/唯一键/迁移探针/回滚/重复执行幂等/PG 兼容或 `migrate_pg` 桩验证）。

暂定迁移切片（2026-12-20 二次复核：主干最大 v636，后续从 v637 起顺延）：

| 迁移 | 表 | 关键索引/约束（对齐 §4.3） | 权限码补种 | 归属 PR | 状态 |
|---|---|---|---|---|---|
| `v633__change_control_tables.py` | `governance_change_requests`、`governance_change_request_targets` | 字段/索引以 §4.3.1–§4.3.2 为唯一契约：`change_code` 唯一；`(tenant_id, request_idempotency_key)`/`(tenant_id, execute_idempotency_key)` 唯一；`(tenant_id, env, status)` 索引；`governance_change_request_targets(change_request_id, tenant_id, env)` 唯一；`result_ref` 列 | `governance:approve`、`governance:admin`（D-04）+ 角色 `release_approver` 授权种子 | PR-1.1 | 已落（`7c3b7beb`） |
| `v634__approval_policy_tables.py` | `governance_approval_requests`、`governance_approval_decisions`、`governance_policy_decisions` | 以 §4.3.3–§4.3.4 为唯一契约：`governance_approval_requests(change_request_id, action, status)` 索引（含 `plan_hash`/`quorum_rule`/`required_percent`）；`governance_approval_decisions(approval_request_id, approver_id)` 唯一；`governance_policy_decisions.decision_code` 唯一；`governance_approval_requests` 允许状态更新（带 `updated_at`/审计），后两表只追加 | — | PR-1.1 | 已落（`7c3b7beb`） |
| `v637__fleet_rollout_tables.py` | `rollout_plans`、`rollout_steps` | 以 §4.3.5 为唯一契约：`rollout_plans.change_request_id` 唯一；`rollout_steps(rollout_plan_id, sequence)` 唯一；`rollout_steps(rollout_plan_id, tenant_id, env)` 唯一；`(rollout_plan_id, status)` 索引 | — | PR-1.3 | 已落（`ca887eb7`） |
| `v666__package_registry_tables.py`（原 v638，2026-12-21 去重重编） | `package_registry_artifacts` | 以 §4.3.6 为唯一契约：`(publisher, namespace, package_code, package_version)` 唯一；`(package_code, package_version, status)` 索引；`package_sha256` 索引/按 §4.3.6 可选唯一 | `registry:publish` | PR-1.4 | 已落（`763be488`） |
| `v667__agent_governance_tables.py`（原 v639，2026-12-21 去重重编） | `agent_principals`、`agent_runs`、`agent_tool_invocations` | 以 §4.3.7 为唯一契约：`principal_code` 唯一；`agent_runs.run_code` 唯一、`(agent_principal_id, started_at)` 索引、`(tenant_id, env)` 索引；`agent_tool_invocations(agent_run_id)` 索引（append-only） | — | PR-1.5 | 已落（`763be488`） |
| `v640__feature_flag_targeting_rules.py` | `feature_flag_targeting_rules` | 字段/分桶/求值顺序唯一见 §7.4（本节不复制字面量）；`(flag_name, priority)` 索引/唯一按 owner 建；不动 `feature_flag_overrides` 既有语义与唯一键 | — | PR-1.3（D-05） | 已落（`ca887eb7`） |

PG 要求：每个 `migrate` 对应 `migrate_pg(data_source)`（用 `meta.migrations._pg_migration_shim.PgMigrationConn`，`CREATE TABLE/INDEX IF NOT EXISTS`），索引名与 SQLite 一致；`rollback` 按索引→表顺序 DROP（仅用于测试/开发回滚，生产不执行 drop 数据，遵循 §14）。

### 17.4 Phase 1 服务层蓝图

| 文件 | 类型 | 核心接口（签名级） | 依赖/注意 |
|---|---|---|---|
| `meta/services/policy_decision_service.py` | 新增 | `class PolicyDecisionService(ds)`：`evaluate(subject: Mapping, action: Mapping, resource: Mapping, *, tenant_id, env, risk_level='low', persist=True) -> dict`；异常/未知情形返回 `effect='deny'` + `POLICY_ENGINE_UNAVAILABLE`（fail-closed） | 只调 `policy_decision_contract.evaluate_builtin`；写 `governance_policy_decisions`（append-only）+ `AuditService.log` |
| `meta/services/approval_service.py` | 新增 | `create_request(change_id, *, action, requested_by, quorum_rule, required_approvals, required_percent=None, plan_hash, ttl) -> dict`（`plan_hash` 固化到 `governance_approval_requests`）；`decide(approval_id, *, actor_id, decision, comment) -> dict`；`evaluate_quorum(approval_id) -> dict`；`expire_stale()`；`get/list` | 服务层硬校验：`actor_id` 必须为人类用户（Agent principal 拒绝）；`actor_id != requested_by`→`APPROVAL_SELF_NOT_ALLOWED`；`plan_hash` 与 change 不一致→`CHANGE_PLAN_MISMATCH`；重复票→`APPROVAL_DUPLICATE_DECISION`（唯一键兜底）；过期→`APPROVAL_EXPIRED`；quorum 按 `quorum_rule`（词表/语义见 §4.3.3、§6.4）判定；决策写 `governance_approval_decisions`（append-only）并驱动 change 状态 |
| `meta/services/change_control_service.py` | 新增 | `class ChangeControlError(code, message)`；`plan_change(payload) -> dict`（调执行面 `plan_import` 预览，零写入）；`create_change(payload, actor) -> dict`；`submit_change(code, *, actor, comment=None) -> dict`；`execute_change(code, *, idempotency_key, actor) -> dict`；`cancel_change/rollback_change/get_change/list_changes` | 执行面适配私有方法 `_apply_target(target)` 按 `change_type` 分派：CP/EP→`RulePackageDeliveryService.apply_import/rollback_installation/uninstall_installation`（传入服务端构造的 `approval_env`/`change_code`），seed→`MasterDataSeedService.apply_import`，flag→`ReleaseFlagService.set_override/clear_override`，migration/code_release→既有 staging/release 入口（只读调用/委托） |
| `meta/services/fleet_rollout_service.py` | 新增 | `create_plan(change_code, rings)`；`start/pause/resume/cancel/rollback(plan_id, *, actor, reason=None)`；内部 `_run_ring(plan_id)`、`_run_step(step)`、`_health_ok(tenant_id, env) -> bool`（调 `package_delivery_ops.collect_package_delivery_health`，异常 fail-closed） | 每 step 独立事务；续跑只处理 `pending/failed`；不定义新阈值；自动回滚调用既有 rollback 入口并记 `ROLLOUT_HEALTH_GATE_FAILED` |
| `meta/services/package_registry_service.py` | 新增 | `publish_artifact(meta, *, actor)`（同版本不同 sha256→`REGISTRY_VERSION_IMMUTABLE`）；`verify_artifact(artifact_id, *, policy=None)`（签名适配器 `verify_signature(sha256, signature_ref)` 可注入 mock）；`resolve_dependencies(namespace, package_code, constraint)`；`list_artifacts/get_artifact/revoke` | 不存二进制（仅 `storage_uri`/sha256/签名/SBOM ref）；验证结果写 artifact 状态字段 + 审计 |
| `meta/services/agent_governance_service.py` | 新增 | `create_principal/update_principal/list_principals`；`start_run(principal_code, *, task_ref, tenant_id, env, worktree, commit) -> dict`；`finish_run(run_id, *, status, tokens, cost, evidence_uri)`；`record_tool_call(run_id, *, tool_name, args_hash, policy_decision_id, status, duration_ms, cost)`；`check_scope/enforce_budget` | 默认 `read_only`；越权/超预算拒并写 `governance_policy_decisions`；`agent_tool_invocations` 只插入；不存 prompt/密钥/工具参数原文 |
| `meta/services/governance_authorization.py` | 新增 | `resolve_execution_approval(action, *, plan_hash=None, approval_ref=None, env=None) -> dict`：flag 关→原样 `release_gate.require_approval(...)`；flag 开→校验 `governance_approval_requests(approved, action 匹配, plan_hash 匹配, 未过期)`，否则回退合法 break-glass env（记录审计），都不满足抛 `ReleaseGateError`/`CHANGE_REQUIRED` | 放在服务层（不放进 `tools/lib/release_gate.py`，避免 tools 反向依赖 DB）；`approval_env` 只由本函数产出的映射注入既有服务 |
| `meta/services/rule_package_delivery_service.py` / `master_data_seed_service.py` | 仅必要修改 | 在既有方法上新增 keyword-only 可选参数（如 `change_code=None`/`approval_ref=None`，默认 None）用于透传审计/账本 `approval` 字段；flag 关闭时行为 100% 不变；不复制校验/写库逻辑 | 旧调用方与旧测试保持兼容；改动需补 flag off 回归 + flag on 拒绝/放行用例 |

> 说明：`AuditService` 写入失败不阻断业务（沿用 `_audit` 行为）；但审批/策略记录本身是控制面表强一致写入，不做“写失败忽略”。

### 17.5 Phase 1 API 层蓝图

- 新文件 `meta/api/governance_api.py`：`governance_bp = Blueprint('governance_api', __name__, url_prefix='/api/v2/governance')`；所有端点 `@login_required` + `@require_permission('<code>')`；响应只用 `ok()` / `error_response()`；写接口读取 `Idempotency-Key` 头（缺省按服务端幂等键规则处理），请求体 `request.get_json(silent=True) or {}`。
- `meta/server.py`：在 `rule_center_bp` 注册附近增加 `from meta.api.governance_api import governance_bp` 与 `app.register_blueprint(governance_bp)`（不经过 `meta/api/wiring.py`）。
- 权限映射（权限码唯一见 §5.6/§15 D-04；评审后固化）：`GET /changes|/approvals|/registry/artifacts` → `rule_center:read`；创建/提交/执行/取消/回滚 → `rule_center:write`；审批决策 → `governance:approve`；Agent 主体/策略管理 → `governance:admin`；registry 发布 → `registry:publish`。装饰器只做 RBAC，服务层再做职责分离与 scope 校验。
- 错误码 → HTTP 状态（错误码唯一见 §5.4，本节只给映射实现建议）：`CHANGE_INVALID/CHANGE_INVALID_TRANSITION`→400/409（分别）；`CHANGE_PLAN_MISMATCH/CHANGE_REQUIRED/CHANGE_CONCURRENT_APPLY/CHANGE_IDEMPOTENCY_CONFLICT/APPROVAL_*/ROLLOUT_*/REGISTRY_VERSION_IMMUTABLE/REGISTRY_DEPENDENCY_UNRESOLVED/AGENT_AUTONOMY_EXCEEDED/AGENT_BUDGET_EXCEEDED`→409 或 403（权限类 403，状态/版本冲突类 409）；`POLICY_DENIED/AGENT_SCOPE_DENIED`→403；`POLICY_ENGINE_UNAVAILABLE`→503（fail-closed 语义不变）；`REGISTRY_SIGNATURE_INVALID`→422/400。
- 路由表以 §5.3 为准（`/changes/plan`、`/changes`、`/changes/{code}/submit|execute|cancel|rollback`、`/approvals`、`/approvals/{id}/decisions`、`/rollouts/{id}/start|pause|resume|cancel|rollback`、`/registry/artifacts`、`/registry/artifacts/{id}/verify`、`/agents`、`/agents/{code}/runs`、`/runs/{id}/finish`、`/runs/{id}/tool-calls`）；路由集与服务方法一一对应，不在 API 内写业务规则。
- 权限种子测试：若新增路由绑定检查，参照 `meta/tools/check_expense_route_bindings.py` 思路只做“每个治理端点有 `@login_required` + `@require_permission` 且权限码在迁移种子里”的静态断言。

### 17.6 测试文件清单与验收命令

| 归属 | 文件（新增/修改） | 关键用例 |
|---|---|---|
| 契约 | `meta/tests/core/test_governance_contracts.py` | 状态机合法/非法迁移、错误码集合、action 必须 ∈ `APPROVAL_ENV_VARS`、内置策略正负向、semver 依赖不可解/环、自治级别拒绝 |
| 迁移 | `meta/tests/migrations/test_v633__change_control_tables.py`、`test_v634__approval_policy_tables.py` 等（每迁移一文件） | 建表/唯一键/探针/回滚/幂等/权限种子校验 |
| 服务 | `meta/tests/service/governance/test_change_control_service.py`、`test_approval_policy_service.py`、`test_governance_authorization.py`、`test_fleet_rollout_service.py`、`test_package_registry_service.py`、`test_agent_governance_service.py` | 自批/重复票/quorum/过期/plan mismatch/并发/跨租户/策略异常 deny/幂等；flag off 旧 env 行为不变、flag on 无审批拒绝/有审批放行/break-glass 审计告警/伪造字段拒绝；rollout 环顺序/失败暂停/自动回退/续跑；registry 不可变/验签失败/依赖不满足；Agent scope/预算/撤销 |
| API | `meta/tests/api/test_governance_api.py` | flag 关闭 404；权限缺失 403（`rule_center:write`/`governance:approve`）；actor/幂等键/tenant_id 透传；错误码→HTTP 状态映射（400/403/409/503）；响应 `ok()`/`error_response()` 结构 |
| 执行面收敛 | `meta/tests/service/package/test_extension_package_install_runtime.py`（扩展）、`meta/tests/service/rule/...`、`tools/tests/test_release_gate.py` | flag off：旧 env 审批行为不变；flag on：无有效审批直连执行面拒绝（`CHANGE_REQUIRED`/gate error）、有审批放行并透传 ref |
| 运维 | `tools/tests/test_package_delivery_ops.py`（扩展） | 控制面表备份覆盖/恢复演练/告警事件映射/健康摘要降级 fail-closed |
| live E2E | `meta/tests/e2e/test_governance_live_e2e.py` | 隔离库 + 本地 HTTP：change→提交→require_approval→审批→执行→账本关联→回滚；2 租户 rollout 健康门控失败自动回退；registry 验签失败零写入；Agent scope/预算拒绝（参照 `test_layered_delivery_live_e2e.py`，需 `E2E_BASE_URL`/`E2E_DB_PATH`，缺失自动 skip，不污染主库） |

验收命令（唯一测试入口，禁直接 pytest）：

```powershell
python d:\filework\test.py --file meta\tests\core\test_governance_contracts.py
python d:\filework\test.py --file meta\tests\migrations\test_v633__change_control_tables.py
python d:\filework\test.py --file meta\tests\service\governance\test_change_control_service.py,meta\tests\service\governance\test_governance_authorization.py
python d:\filework\test.py --file meta\tests\service\governance\test_fleet_rollout_service.py,meta\tests\service\governance\test_feature_flag_targeting.py
python d:\filework\test.py --file meta\tests\api\test_governance_api.py
python d:\filework\test.py --file tools\tests\test_release_gate.py,tools\tests\test_package_delivery_ops.py
python -m meta.tools.rule_model_audit --checks doc_ssot --strict
python -m meta.tools.metadata_gate --steps declaration_gate,schema_lint,migration_policy,rule_model_audit
python -m meta.tools.rule_model_audit --strict
python -m meta.tools.schema_lint
python -m meta.tools.migration_equivalence --check
python d:\filework\test.py --file meta\tests\e2e\test_governance_live_e2e.py   # 配 E2E_BASE_URL/E2E_DB_PATH 后执行
```

### 17.7 PR 切片与依赖顺序

| 切片 | 内容 | 依赖 | 验收/回滚 | 状态 |
|---|---|---|---|---|
| **PR-0.1** | 6 个 `meta/core/*_contract.py` 契约模块 + 单测 | 本 Spec 评审 | 单测全绿；`rule_model_audit --checks doc_ssot --strict` 0 error；无运行时影响 | ✅ `e9fe4fa5` |
| **PR-0.2** | `RELEASE_FEATURE_FLAGS` 4 开关 + `release_gate.env_approval_granted` + `migration_declaration`（可选）+ `migration_lint` 接入 `metadata_gate`（TG-0.6） | PR-0.1 | 新迁移 lint 0 FAIL、存量白名单不回归；`metadata_gate` 全绿；flag 默认 off 断言 | ✅ `e9fe4fa5` |
| **PR-0.3** | 只读投影 PoC（TG-0.3）+ 权限名/种子方案评审（TG-0.4）+ 文档 SSOT/INDEX（TG-0.5，git add 后 `gen_specs_index.py`） | PR-0.1 | 投影一致性单测；无写路径；文档检查通过 | ✅ `bdb76a2b` |
| **PR-1.1** | `v633` + `v634` 迁移/YAML/`RUNTIME_MANAGED_TABLES`/权限种子 + `PolicyDecisionService`/`ApprovalService`/`ChangeControlService` + `/api/v2/governance` 首批路由（changes/approvals）+ `server.py` 注册 | PR-0.1/0.2/0.3 | TG-1.1 验收；服务/API 正负向；迁移探针；无 payload 泄露；旧测试全绿 | ✅ `7c3b7beb` |
| **PR-1.2** | 执行面审批收敛（`governance_authorization.py` + 执行面可选上下文透传 + flag 灰度门禁） | PR-1.1 | flag off 回归不变；flag on 无审批拒绝/有审批放行；break-glass 审计告警 | ✅ `446efa22` |
| **PR-1.3** | `v637` rollout + `FleetRolloutService` + 路由 + 定向 flag 规则表 `v640`（按 §7.4 D-05 定稿，不改 `feature_flag_overrides`） | PR-1.1、PR-1.2 | TG-1.2 验收；多租户隔离/健康门控/续跑；flag 解析 fail-closed | ✅ `ca887eb7` |
| **PR-1.4** | `v666`（原 `v638`）registry + `PackageRegistryService` + 路由 + EP `dependencies` 校验/安装态冻结 | PR-1.1 | TG-1.3 验收；验签 mock/不可变/依赖解析；旧 manifest 兼容 | ✅ `763be488` |
| **PR-1.5** | `v667`（原 `v639`）agent 三表 + `AgentGovernanceService` + 路由 + 与 change/policy 关联 | PR-1.1、PR-0.3 | TG-1.4 验收；负向优先；无 prompt/密钥入库 | ✅ `763be488` |
| **PR-1.6** | ops/可观测接线（`package_delivery_ops` 覆盖清单/事件映射/健康摘要，`recover_db` 演练校验，OTel 属性） | PR-1.1~1.5 | TG-1.5 验收；不新增阈值；拓扑/告警回归 | ✅ `b3a51348` |
| **PR-1.7** | governance live E2E（独立隔离库/服务）+ runbook 增补 | PR-1.1~1.6 | TG-1.6 验收；`test.py --file` 可信通过；隔离库清理 | ✅ `6d565196` + `43eeae9a`（缺失隔离环境自动 skip；2026-12-21 隔离库实跑 5 passed：审批执行回滚/2 租户 rollout 自动回退/registry/Agent，隔离环境已清理） |

依赖原则：PR-0.x 全部无运行时表，可先合；PR-1.1 是数据/服务/API 基座；PR-1.2 可在 PR-1.1 合并后独立验证收敛；PR-1.3~1.5 彼此无硬依赖但共享 PR-1.1 基座，按 D-01 评审优先级顺序合入；每个 PR 合入时对应 flag 仍保持默认 off，按 §7/§14 灰度步骤单独开。

Phase 1 补漏记录（2026-12-21，`f89affd9`）：① EP 安装在 `ENABLE_PACKAGE_REGISTRY` 开启时强制 `artifact_ref` 为 registry 中 verified/published 且非 revoked、版本/sha256/身份一致的制品，并将 semver 依赖解析结果冻结进 `managed_json.resolved_dependencies`；② `ChangeControlService._apply_target` 按 change_type 以调用方临时传入的 `execution_payload` 分派既有 RulePackageDeliveryService/MasterDataSeedService/ReleaseFlagService，回填 package_deployment_id/installation_id/seed_deployment_id 与 result_ref，缺清单 fail-closed 且不落控制面表；③ 策略 allow 自动通过、无审批单的 approved/scheduled/applying 变更可按 change_type 动作白名单 + plan_hash/tenant/env 校验后执行；④ 修复 `governance_authorization.control_plane_enabled` 与 `ChangeControlService.is_enabled` 未显式传 `env=os.environ` 导致 env-only 开启总开关时执行面仍走旧路径；⑤ `/changes/<code>/execute` 的 rings 与既有 rollout_plan_id 路径走 `ENABLE_FLEET_ROLLOUT` 分项门控；⑥ health 响应附加 `package_delivery.otel_attributes`；⑦ live E2E 扩展 change→执行→包账本/安装态关联与 Agent 预算超限场景，实测 3 passed。补充（`43eeae9a`）：live E2E 增至 5 场景并实跑 5 passed——production 策略 require_approval→审批通过→执行/账本关联；审批后 rollout 健康门控暂停（change 保持 applying）→显式回滚 rolled_back；2 租户 rollout 第二租户健康失败→自动回退 rolled_back（paused_reason=ROLLOUT_HEALTH_GATE_FAILED）；隔离服务/目录已清理。

### 17.8 灰度与回滚操作步骤（Phase 1）

1. 部署含新迁移版本（迁移仅 additive，`schema_migrations` 记录 checksum；PG 走 `migrate_pg`）；迁移失败按既有 runner 回滚/排查，不动业务表。
2. 用 `ReleaseFlagService.set_override('ENABLE_CHANGE_CONTROL_PLANE', 'on', updated_by=..., reason=...)` 在 staging/测试环境开启（`state` 合法值由 `release_train_contract.validate_feature_flag` 校验）；`effective()` 读覆盖表；env 显式覆盖优先（`ENABLE_CHANGE_CONTROL_PLANE` 取值须为 `release_train_contract.env_flag_token` 认可的合法 token，否则按 fail-closed）。
3. 灰度顺序：控制面 API（flag off 时只读/404 或 disabled 响应）→ 审批写入路径 → 执行面收敛门禁 → rollout → registry → agent。
4. 回滚：`clear_override` 或置 `off` 即恢复旧 env 审批路径；控制面表保留只读，不删除数据；不执行 DB down migration；若需回滚结构仅在开发/测试库执行迁移 `rollback()`。
5. live E2E（隔离库/本地 HTTP，PR-1.7）：在独立测试库/端口开启 `ENABLE_CHANGE_CONTROL_PLANE` + 分项 flag 后，设置 `E2E_BASE_URL`/`E2E_DB_PATH` 运行 `python d:\filework\test.py --file meta\tests\e2e\test_governance_live_e2e.py`；完成后停止临时服务并删除隔离 DB/临时产物，不触碰主库。缺失这两个环境变量时用例自动 skip（默认 CI 安全）。

### 17.9 复核后仍需评审/确认的检查点

1. D-04 权限码最终命名与角色分配（建议 `governance:approve/governance:admin/registry:publish`，否则改名后需同步迁移种子与路由装饰器）。——2026-12-20 已确认并落迁移种子/权限契约（`7c3b7beb`）。
2. D-05 定向 flag 数据表达（建议新建 `feature_flag_targeting_rules` 规则表，不改 `feature_flag_overrides` 唯一键；对标依据见 §17.10）。——已确认并落表（PR-1.3 `ca887eb7`，`v640` + `resolve_release_flag_for`）。
3. 迁移编号：2026-12-20 二次复核主干最大 `v636`（quality 权限/UD 枚举）；PR-1.1 已落 `v633`/`v634`，后续切片 `v637~v640`（rollout v637、registry v638、agent v639、定向规则 v640）；编码前仍须重新确认主干最大版本，禁止与未合并迁移撞号。2026-12-21 去重：registry/agent 与质量侧 v638/v639 撞号，重编为 `v666`/`v667`（质量侧保持 v638/v639，避免破坏 v641–v648 依赖顺序；v649–v665 已被合并主干占用）。
4. `tools/migration_lint.py` 接入 `metadata_gate` 时先跑存量基线（`legacy.yaml` 白名单）确认 0 FAIL，避免阻断既有 CI。——已完成（PR-0.2 `e9fe4fa5`，新迁移 0 新增违规）。
5. `approval_env` 注入路径必须只存在于服务端收敛函数（`governance_authorization.py`），不得透传客户端字段；负向测试须覆盖“客户端伪造 approval 字段被忽略/拒绝”。——已完成（PR-1.2 `446efa22`：API 边界拒绝 `approval_env`/`approval`/`approved_env` 字段并补负向测试）。

### 17.10 评审点对标建议（头部产品研究，2026-12-20 补充）

> 逐项对应 §15 的 D-01..D-14 与 5 个开放问题、§17.9 检查点。外部证据见 §16.2「2026-12-20 补研」行；建议默认按“采纳”评审，确认后写入 ADR/owner 或更新本 Spec 决策快照。

| 评审点 | 头部产品做法（证据摘要） | 推荐结论 |
|---|---|---|
| **D-04 权限码与角色** | GitHub Environments：部署审批人（required reviewers）与写代码权限分离，并提供 prevent self-review；ServiceNow：审批策略/审批准入由 `change_manager` 等角色治理，与执行者分离；Microsoft Agentic 参考架构：把“接受变更 / 构建制品 / 授权生产部署”拆成三个独立决定；Salesforce 发布清单：构建者与测试者/业务审批人分离 | 采纳三码最小集 `governance:approve` / `governance:admin` / `registry:publish`；**新增专用角色 `release_approver` 并在迁移种子中显式授予 `governance:approve`**（不默认给 admin 之外的默认开发者/持有 `rule_center:write` 者；本地 admin 仅 dev 环境便利）；服务层硬校验 `requester != approver`（admin 也不豁免）；`governance:admin` 仅平台管理员；`registry:publish` 仅发布 CI/发布者主体。 |
| **D-05 定向 flag 数据表达** | LaunchDarkly：目标规则（clauses）+ 分段（segments）+ 百分比发布；OpenFeature/Datadog/flagd：评估上下文 + `targetingKey` 用于**确定性分桶**；行业模型是“规则求值 + 稳定哈希分桶”，不是按租户逐行落库 | **改为新建 `feature_flag_targeting_rules`**（字段/分桶/求值顺序唯一见 §7.4，本节不复制）；**不改** `feature_flag_overrides` 的既有语义/唯一键/API；首期上下文键支持 `tenant_id`/`ring` 两项，P1 再扩分段管理；迁移风险低于改既有表唯一键。 |
| **D-06 策略引擎** | OPA/Rego：适合跨服务、复杂多步、外部数据与集中 decision log；Cedar：可嵌入的 RBAC/ABAC（principal/action/resource），AWS AgentCore Policy 用它做 Agent 工具调用事前授权，强调形式化验证；Sigstore Policy Controller：策略有 enforce/warn 模式 | Phase 1 保持内置确定性规则（`BuiltinPolicyEngine`）并固定输入/判定/decision log schema（对齐 OPA 字段形态，`allow/deny/require_approval/allow_with_conditions` + reason codes）；**先定义 `PolicyEngine` 端口**。P1 按需要二选一（做 spike，不自研 DSL）：以跨服务策略/外部数据/中心决策日志为主 → **OPA**；以平台对象 + Agent 工具调用授权、嵌入式与可验证为主 → **Cedar**。策略版本化；支持每策略 `enforce|warn` 模式（灰度用 warn，仍审计）；引擎异常一律 deny。 |
| **D-07 制品签名强制** | Sigstore Policy Controller：校验失败默认拒绝，可按策略/命名空间配 `warn`（放行但告警）；Docker 可信镜像实践：按 digest 引用 + 发布工作流 keyless 签名 + 同工作流 SBOM attestation，并测试“已签名放行、未签名/非受信分支拒绝” | 采纳：production **强制验签**（按 `sha256` digest + 签名身份约束：issuer/仓库/分支或密钥白名单，防他处合法签名冒充）；staging/内部可配 `warn`（留痕+告警，便于灰度）；SBOM attestation 按包类型策略可配强制；验签失败**零写入**；单测固化正反例（未签名/错误身份/篡改 digest）。 |
| **D-08 Agent 自治** | Microsoft：Agent 是“有界非人主体”，不是开发者权限延伸，三权分离；GitHub Copilot cloud agent：隔离环境 + 人工 review；Claude Code：最小权限/工具白名单/沙箱；AWS AgentCore：工具调用逐次策略评估 | 采纳并补强：默认 `read_only`；`execute_bounded` 仅限非生产 + 工具白名单，禁止生产删除/回滚/权限/密钥/contract 迁移/跨租户批量；**Agent 永远不能作为审批人/审批票，也不能合并自己发起的变更**；跨环境授权矩阵（dev/test 可 `execute_bounded`，prod 必须人类审批）；每次工具调用走策略评估（Cedar 风格三元组）；人类 owner 必填 + 短时凭证 + 预算上限 + 可撤销；`agent_run_id` 全链路关联。 |
| **D-10 制品存储** | 内容寻址（digest）与不可变版本是通行做法；OCI 是制品分发标准；本地/对象存储作开发与内部落地 | 采纳：`ArtifactStorage` 端口 + `storage_uri` 抽象（`file://`/`s3://`/`oci://`）；首期本地/对象存储按 `sha256` 内容寻址；生产对外分发推荐 OCI registry；DB 只存元数据与引用，不存二进制。 |
| **D-11 rollout 异步** | Argo Rollouts：声明式 Rollout + 控制器 reconcile，AnalysisRun 阻塞步骤，`pauseConditions`/`failureLimit`，失败自动 abort/回滚；指标含 rollout 总时长与人工暂停时长 | 采纳并明确：Phase 1 不引入新 MQ，用 DB 状态机 + 租约/心跳 worker（沿用现有调度器）推进步骤；API 立即返回（不阻塞 HTTP），步骤幂等、串行事务、失败自动暂停或回滚；指标命名参考 Argo（`rollout_duration`、`manual_pause_duration`）。P1 若需多实例 worker，用 DB outbox 队列，不自建 broker。 |
| **D-13 每迭代 migration/柔性评审** | Liquibase Secure：pre-merge CI 跑变更范围策略检查 + 部署前检查；Bytebase：PR 阶段 SQL review，严格度按环境分级；Flyway：`check -code` 项目级 + 按目标 drift/changes/dryrun；Safeguard：评审结论留痕（谁审、结论）供审计 | 维持“强制变更分类，不强制空迁移”。落地：PR/CI 加**分类门**（触碰 `meta/migrations/**`、`meta/schemas/**`、runtime-managed 表服务 ⇒ 必须有迁移契约 + expand/contract 声明 + rollback/verify + PG 对齐；纯代码/配置/文档 ⇒ 兼容/flag/回滚清单）；评审人与结论留痕到 PR/审计；`migration_lint` 增量阻断、存量白名单只减不增；迁移 dry-run/drift 按目标环境执行。 |
| **D-14 每租户 schema/第二迁移工具** | 多租户共享 schema + expand-contract 是成本最优默认；显式 trigger（合规物理隔离、SLA/在线 DDL 限制、爆炸半径）才引入隔离模式 | 维持不采用；把重评触发条件写死（合规要求物理隔离、单租户噪声/SLA、迁移时长或在线 DDL 限制、跨租户事故），触发时另立 ADR 评估 schema-per-tenant / DB-per-tenant / 第二工具。 |
| **D-01/D-02/D-03** | Salesforce Change Set 因缺审批工作流被视为已知缺陷；GitHub/Power Platform 采用环境/阶段门禁把“写代码”与“上生产”分离；Microsoft 三权分离 | 确认 D-01 触发并采用瘦身基线；D-02 旧 §1.2 硬非目标保留 + 增加指向本文的边界注释；D-03 不强制所有交付经控制面：flag 开启后受保护动作需有效 change/审批，旧 API 保留并写 legacy 审计，按环境灰度收敛。 |
| **D-09/D-12** | 行业以既有观测/发布记录 owner 为真源，新控制面只做引用 | 维持不复制阈值/不改 `release_history` 字段；rollout 事件映射引用 `package_delivery_ops`/`deploy_topology`；release 关联只经 `approval`/`notes` 引用 `change_code`。 |
| **开放问题 1 首批范围** | 渐进交付/分环境审批普遍按阶段启用 | 采纳分批：TG-1.1 → 1.2 → 1.3 → 1.4，每批验收通过后再开下一 flag；不一次性全量。 |
| **开放问题 2 外部发布者命名空间/信任** | Sigstore 身份约束 + 白名单；Docker 可信镜像要求来自受信工作流/分支 | 命名空间 = 发布者身份；外部命名空间制品必须签名且签名身份在白名单；内部 `platform` 命名空间与外部隔离；跨 publisher 依赖须目标 publisher 在信任白名单；未信任/未签名拒绝且零写入。 |
| **开放问题 3 审批人映射/多级审批** | ServiceNow 审批规则支持“任意人/全部人/全部回应且一人同意/% 用户同意”；GitHub 是刚性 required reviewers + prevent self-review | `governance:approve` 绑定独立 `release_approver` 角色（不默认给写权限角色）；首期 quorum 支持 `any_of`/`all_of`/`percent` 三种规则（按 action 配置），不做多级审批模板/流程设计器；自批与重复票硬拒绝；break-glass 走 env + flag + 审计 + 告警。 |
| **开放问题 4 租户级恢复** | 恢复演练优先覆盖新增账本，租户级恢复是高成本能力 | 放 P1；Phase 1 只把新控制面表纳入现有备份覆盖清单与恢复演练检查（复用 `package_delivery_ops`/`recover_db`，成本低）。 |
| **开放问题 5 OTel 后端** | 可观测先标准化属性与指标，再按现有栈导出 | Phase 1 先盘点现有后端；只落结构化日志 + Prometheus 指标 + 统一属性（`change_code/tenant_id/package_version/agent_run_id/principal_code`），OTel SDK 作为门面可选，不新建后端。 |
| **§17.9 迁移编号与 lint 基线** | 迁移工具普遍用版本唯一 + 增量门禁 + 存量白名单只减不增 | 迁移编号在 PR rebase 后抢占（2026-12-20 二次复核主干最大 `v636`，PR-1.1 已用 `v633`/`v634`，后续从 `v637` 起顺延 `v637~v640`，禁止与未合并迁移撞号）；`migration_lint` 已接入 `metadata_gate`（存量白名单只减不增）；新迁移严格 0 FAIL。 |
| **§17.9 approval_env 注入** | 审批令牌/批准上下文不应由客户端提交（GitHub 审批由平台侧记录） | 维持：`approval_env` 仅由服务端 `governance_authorization.resolve_execution_approval()` 构造；客户端伪造字段直接忽略/拒绝并记审计；负向测试强制覆盖。 |

---

## 附录 A：术语与 ID 速查

| 项 | 值 |
|---|---|
| 本 Spec 任务前缀 | `TG-<phase>.<n>`（Transport & Governance） |
| 新增代码 owner 前缀 | `meta/core/{change_control,approval_policy,policy_decision,fleet_rollout,package_registry,agent_governance}_contract.py` |
| 新增运行时表 | 见 §4.2；全部 runtime-managed，DDL 归迁移，YAML 仅字段/语义/审计契约 |
| 新增 feature flag（拟） | `ENABLE_CHANGE_CONTROL_PLANE`、`ENABLE_FLEET_ROLLOUT`、`ENABLE_PACKAGE_REGISTRY`、`ENABLE_AGENT_GOVERNANCE`（默认 off，登记 `RELEASE_FEATURE_FLAGS`） |
| 兼容的旧机制 | `release_gate.APPROVAL_ENV_VARS`（保留/break-glass）、现有四张账本、CP/EP/seed runtime API、`package_delivery_ops`、`health_gate`、`release_manifest`、`release_train_contract` |




