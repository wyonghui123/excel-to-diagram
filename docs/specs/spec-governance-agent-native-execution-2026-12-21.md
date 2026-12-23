# L23 B–F 治理变更执行协议与 Agent 原生能力细化规格（2026-12-21）

> 状态：B–F 已按切片落码（2026-12-21，提交 `0387c541`/`f9183c5f`/`634864d2`/`fd7b01f1`/`995c88cb`/`c17b1e3e`；不改变既有 L22/L23 A 已验收实现）
> 定位：把 `docs/TODO_LONGTERM.md` L23 的 B（23.4–23.7）、C（23.8–23.11）、D（23.12–23.14）、E（23.15–23.19）、F（23.20–23.22）从“功能补齐清单”细化为**通用执行协议 + 统一策略/证据平面 + Agent 可受控自主使用的能力面**；并基于同一原则复审既有基础设施。
> 单一事实：已于 §12 完成 SSOT 复审；冲突项按 **代码 owner > schema/迁移 > ADR > 本 spec > TODO/派生摘要** 裁决并已回改本文。

---

## 0. 文档定位与边界（SSOT 声明）

### 0.1 本文负责

1. B–F 的通用契约：Effect 执行模型、不可变执行引用、幂等/补偿/对账、统一策略评估结果、证据事件；
2. AI Agent 作为第一类执行主体时的身份、审批边界、能力发现、机器可读错误与安全约束；
3. 对既有基础设施（L22 治理控制面、MGI 主数据门禁、分层配置交付、质量 P2、迁移门禁）的**复审结论与改造点**；
4. B–F 的任务拆解、验收矩阵与实施顺序。

### 0.2 本文不负责（引用既有 SSOT）

| 主题 | 唯一真源 | 本文关系 |
|---|---|---|
| 控制面对象/状态机/表字段/审批与策略基线 | `spec-saas-transport-agent-governance-2026-12-20.md` §4–§10、§17 | 继承并补齐通用执行协议，不推翻已有表与契约 |
| 分层包/CP/EP/种子/发布列车/升级预览 | `spec-layered-config-delivery-ai-coding-2026-12-19.md` §2–§14 | 复用包/种子/账本 owner，不建第二解析器 |
| 主数据门禁/lint/台账/智能体原生增强 N-1~N-6 | `spec-masterdata-governance-infra-2026-12-21.md` §4–§16 | 复用统一 JSON/退出码/基线/人工签字边界 |
| 质量主数据 P0–P2 行为与门禁 | `spec-quality-master-data-2026-12-20.md` §4–§11 | 复用质量域执行逻辑与门禁，不复制规则 |
| 环境/健康阈值/告警/备份 | `tools/config/deploy_topology.yaml`、`spec-ops-*`、`package_delivery_ops.py`、`recover_db.py` | 只引用 owner 与现有形状，不新增阈值 |
| 迁移契约/等价性/门禁 | `meta/core/migration_policy.py`、`migration_runner.py`、`metadata_gate.py`、`tools/migration_lint.py` | L23 A 已收口，B 的迁移只按既有契约新增 |
| 规则模型边界 | `docs/adr/ADR-0002-rule-package-alm-boundary.md`、`ADR-0004` | 遵守受控待办触发门禁 |

### 0.3 不变式

- **目标 ≠ 现状**：文中新增对象、字段、状态、错误码与接口均为**目标契约**；落码前必须先更新对应代码 owner、schema YAML 与迁移；既有词表/状态机/阈值/账本不在本文复制第二份（详见 §12.2/§12.3）；
- 不建第二套执行账本/第二套结果真源：控制面只存**编排、引用、决策、状态投影**，执行事实仍归属既有账本；
- 控制面与 Agent 均不得存配置 payload、种子行原文、完整 prompt、密钥明文；
- 新表/新字段必须是 additive、runtime-managed、带 SQLite+PG 迁移契约（6 函数）与回滚/verify；
- 旧路径保留独立可用性；能力开关默认关闭、fail-closed；关闭开关时行为不回归。

---

## 1. 实现契约摘要（执行期只读本节）

1. **通用 Effect 模型**：所有可治理变更（package/seed/flag/config/migration）统一抽象为 `EffectAdapter`：`resolve → plan → validate → apply → verify → compensate/restore → reconcile`；控制面不按类型堆 if/else。
2. **不可变执行引用**：创建/计划阶段固化 `ExecutionRef`（效果类型、目标、内容摘要、解析器引用、`plan_hash`、快照/基线引用）；执行请求只携带 `execution_ref`，不再依赖调用方临时 `execution_payload`。
3. **单一解析/评估**：Agent 身份、策略决定、审批、Flag 评估、门禁就绪都返回机器可读结果：`{effect, reason_codes, policy_version, obligations, config_version, next_actions}`；运行时只能走统一 resolver。
4. **失败语义分离**：`rollback`（未生效撤回）≠ `compensation`（已生效业务补偿）≠ `restore`（快照恢复）；不可逆效果必须 fail-closed 并要求人工决定，不伪装自动回滚。
5. **幂等与对账**：每步执行有 `(change_id, target_id, step_id, plan_hash, adapter, idempotency_key)` 幂等键与租约；超时/崩溃后的 `unknown` 状态先 `reconcile` 再决定重试，禁止盲目重放。
6. **Agent 第一类主体**：`agent_id + delegation_chain + short-lived credential + scope/budget/autonomy`；提议/审批/执行分离，Agent 不得自批、不得改审计/策略扩权；所有拒绝给稳定错误码与修复提示。
7. **任务映射**：`B0`（新增公共内核）→ 23.4/23.5/23.6/23.7 → D 23.12–23.14 + E 23.15–23.19（与 B 并行、先契约后接线）→ C 23.8–23.11（复用通用门禁就绪框架）→ F 按机器可判定触发门禁立项。
8. **既有基础设施结论**：保留 L22 表/服务/门禁主体；重点补 B（真实执行/补偿闭环）、D（统一 `resolve_for` 接线）、E（Registry 生命周期 API、审批过期运营、真实 OTel/WORM）；MGI 与迁移门禁作为通用门禁基线复用，不再新建平行体系。

---

## 2. 通用性与 AI Agent 主体原则

### 2.1 通用性原则（G）

| 编号 | 原则 | 反例 | 验收口径 |
|---|---|---|---|
| G1 | **按效果抽象，不按业务模块堆分支** | `FleetRolloutService` 内直接 import 每个业务服务并硬编码 if/else | 新增效果类型只注册 adapter，控制面零改动或仅注册表改动 |
| G2 | **决策面/控制面/数据面分离** | 策略规则、状态机、业务写库混在一个 service | 策略、编排、执行分别有 owner 契约/接口；控制面可静默关闭且数据面独立可用 |
| G3 | **不可变引用 + 服务端解析** | 执行时由调用方把 manifest/rows 临时塞入请求 | 同一 `execution_ref` 任意时刻解析结果一致；日志/表中无 payload；摘要不匹配拒绝 |
| G4 | **统一效果生命周期** | 失败只更新状态字段、不恢复业务数据；把“删除记录”叫回滚 | 每类效果声明可逆/可补偿/需快照；apply/verify/compensate 都有真实数据证据 |
| G5 | **单一评估与单一事实** | 多个入口各自读 flag/各自判审批；门禁各写一套原因码 | 评估入口唯一、结果含 reason/version；控制面不复制执行结果，只引用账本 |
| G6 | **幂等、可恢复、可对账** | 超时后重试导致重复写入；进程崩溃留下永久 `applying` | 重复请求返回同一 receipt；重启后 reconciler 能收敛并留证据 |
| G7 | **机器可读证据闭环** | 只有日志/人类表格；审计可被业务请求覆盖 | 每步产生结构化事件 + receipt；关键表 append-only/WORM；可反查 change→run→审批→账本 |
| G8 | **可插拔且默认安全** | 为未来需求提前造重型平台；新能力默认开启 | 扩展点/注册表而非硬编码；默认 off、fail-closed、可灰度、可回退 |

### 2.2 AI Agent 作为主体的原则（A）

| 编号 | 原则 | 具体要求 |
|---|---|---|
| A1 | **第一类身份与委托链** | Agent 不是“带 agent: 前缀的人类会话”；每次行动可追溯到 `agent_principal`、模型/工具版本摘要、delegation chain、租户/环境 scope、短期凭证；凭证由服务端签发/校验，不信任请求体自报身份 |
| A2 | **能力发现与机器契约** | Agent 可查询“有哪些 effect 类型、需要哪些能力/审批、当前是否已就绪、下一步动作是什么”；错误返回稳定错误码、reason_codes、fix_hint、可重试性、是否需人工 |
| A3 | **提议-审批-执行分离** | Agent 只能创建 intent/plan/change 草稿或授权范围内执行；审批必须由人类或独立策略主体完成；执行主体与审批主体不可同一身份 |
| A4 | **风险分级自主与人类边界** | `read_only` / `suggest` / `execute_with_approval` / `execute_bounded` 由策略统一判定；不可逆数据变更、权限/策略修改、审计删除、业务口径签字永远不由 Agent 自主决定 |
| A5 | **可复现计划** | 同一输入 + 同一配置版本 + 同一 artifact digest 得到确定 `plan_hash`；审批绑定 plan_hash；执行前再次校验配置版本/引用未漂移 |
| A6 | **幂等与未知态优先对账** | Agent 超时/断线后通过 `execution_ref`/`idempotency_key` 查询状态；`unknown` 先 reconcile，不能“再试一次”当恢复 |
| A7 | **可解释阻断** | 策略/门禁/审批拒绝必须说明缺什么、谁能解决、如何修复、修复后如何重试；禁止“请检查配置”式空提示 |
| A8 | **预算/速率/爆炸半径/急停** | 按 principal/run/tenant 限制调用频次、成本、目标数、并发与持续时间；支持 kill switch、冻结窗口、取消/暂停；Agent 不能取消自己的审计 |
| A9 | **不可自我扩权与证据不可篡改** | Agent 不能修改 policy、flag 默认值、审批规则、审计/证据表，也不能将自身权限委派给另一个 Agent；任何扩权需人类审批并留证 |
| A10 | **多 Agent 并发安全** | 对共享资源使用租约/乐观锁/plan_hash 冲突检测；冲突返回 `*_CONCURRENT` 并给持有者/过期时间，禁止静默覆盖 |

---

## 3. 统一协议对象与数据契约

> 落码 owner 放纯契约模块（无 DB）：建议 `meta/core/effect_contract.py`、`meta/core/evidence_contract.py`，并由 `change_control_contract`/`policy_decision_contract`/`approval_policy_contract` 引用；词表只在代码 owner 定义一次。

### 3.1 核心对象

| 对象 | 核心字段（最小集） | 存放/约束 |
|---|---|---|
| `ChangeIntent` | `intent_id/change_code`、`requested_by/agent_id`、`tenant_id/env/rings`、`effect_kind`、`execution_ref`、`reason/task_ref`、`idempotency_key` | 控制面变更头；只存引用与白名单摘要，不存 payload |
| `ExecutionRef` | `ref_code`、`effect_kind`、`resource_key`、`resolver_type`、`resolver_ref`、`content_digest`、`plan_hash`、`schema_version`、`snapshot_ref`、`metadata_json`（白名单） | 提交后不可变；`content_digest` 覆盖规范化引用内容 |
| `EffectPlan` | `plan_hash`、`effect_kind`、`target`、`preconditions`、`actions_summary`、`risk_level`、`requires_approval`、`reversible/compensatable`、`policy_version` | 由 adapter 生成；控制面只存 `plan_hash` + 摘要 |
| `EffectReceipt` | `receipt_id/execution_ref`、`step_ref`、`status`、`ledger_ref`（deployment/seed/installation/flag audit id）、`evidence_uri`、`error_code`、`started_at/finished_at/attempt` | 事实以既有账本为准；receipt 只做关联与恢复索引 |
| `CompensationPlan` / `RestorePlan` | `parent_change_id`、`target_receipt_ref`、`baseline_snapshot_ref`、`mode(compensate|rollback|restore)`、`preconditions`、`irreversible_ack` | 显式审批；不可逆必须人类确认；不删除原变更证据 |
| `PolicyDecision` | `decision_code`、`subject/action/resource`、`effect`、`reason_codes`、`policy_version`、`obligations`、`config_version`、`input_hash` | 复用现有 `governance_policy_decisions`（append-only）；扩展摘要白名单字段需迁移契约 |
| `EvidenceEvent` | `event_id/event_type`、`occurred_at`、`tenant_id/env`、`change_id/execution_ref/step_ref`、`actor(agent_id/user_id/service)`、`policy/approval_ref`、`outcome`、`trace_id`、`payload_digest` | 仅结构化白名单；接入真实 OTel/日志/审计导出；不存原文 payload/密钥 |

> 上表是目标协议对象；表/字段/索引/schema 真源仍是 `meta/schemas/*.yaml` + 迁移 + 代码 owner。`ExecutionRef` 落库前必须明确与既有 `governance_change_requests.artifact_sha256/package_version/plan_hash` 等摘要字段的主从关系：以 `ExecutionRef` 作为内容摘要唯一源（既有字段只做兼容投影并校验一致）或反之，禁止双写无校验（见 §12.3 SSR-03）。

### 3.2 规范化与摘要

- 摘要输入使用规范化 JSON（键排序、UTF-8、std/时间格式统一）；**既有 `plan_hash` 的计算/校验 owner 是 `meta/core/change_control_contract.py` + `ChangeControlService`**。adapter 若需把 effect 级摘要并入 `plan_hash`，必须先改该 owner 与契约测试；本文只约束不变量，不另定义第二套算法：`plan_hash` 需覆盖 `effect_kind`、目标 `(tenant_id, env, ring)`、`execution_ref` 的 `content_digest`、adapter 契约版本、前置条件与关键参数摘要；不得覆盖随机时间/操作者字段。
- `execution_ref` 必须绑定 `tenant_id` 与 `env`（跨租户引用解析失败 `EFFECT_REF_TENANT_MISMATCH`）；resolver 解析结果必须校验 `content_digest`（`EFFECT_REF_DIGEST_MISMATCH`）。
- `metadata_json` 只允许白名单键（如 `trigger_batch_id`、`flag_name`、`manifest_sha256`、`row_count`、`snapshot_id`），不得放行数据/脚本/密钥/凭证。

### 3.3 错误码基线（新增 owner 归 `effect_contract`）

| 错误码 | 语义 | 行为 |
|---|---|---|
| `EFFECT_KIND_UNSUPPORTED` | 无对应 adapter/未注册 | 拒绝 400/422 |
| `EFFECT_REF_REQUIRED` / `EFFECT_REF_UNRESOLVED` | 缺引用或解析不到 | fail-closed，零写入 |
| `EFFECT_REF_DIGEST_MISMATCH` / `EFFECT_REF_TENANT_MISMATCH` | 摘要/租户与提交时不一致 | 拒绝 + 审计 |
| `EFFECT_IRREVERSIBLE_UNSUPPORTED` | 自动回退遇到不可逆效果 | 暂停并转人工 restore |
| `EFFECT_STATUS_UNKNOWN` | 执行结果未知 | 返回可查询状态，触发 reconcile，不重复 apply |
| `EFFECT_RECONCILE_REQUIRED` | 需要先对账 | 拒绝新 apply 直到状态收敛 |
| `EFFECT_LEASE_CONFLICT` | effect 资源租约持有冲突（区别于变更级并发 `CHANGE_CONCURRENT_APPLY`） | 409 返回持有者/过期时间 |
| `EFFECT_COMPENSATION_UNAVAILABLE` | adapter 不支持补偿 | fail-closed/人工介入 |

> **错误码 owner 边界（禁止同义再造）**：`CHANGE_*` 归 `meta/core/change_control_contract.py`（`plan_hash` 漂移复用 `CHANGE_PLAN_MISMATCH`；变更级并发复用 `CHANGE_CONCURRENT_APPLY`）；`ROLLOUT_*` 归 `meta/core/fleet_rollout_contract.py`；`REGISTRY_*` 归 `meta/core/package_registry_contract.py`；`AGENT_*` 归 `meta/core/agent_governance_contract.py`；`POLICY_*` 归 `meta/core/policy_decision_contract.py`；`APPROVAL_*` 归 `meta/core/approval_policy_contract.py`；仅上述 `EFFECT_*` 新增项归 `meta/core/effect_contract.py`。adapter/API 只能引用对应 owner，不得另造同义码。

---

## 4. 状态机、失败语义与执行生命周期

### 4.1 状态机（继承并补充既有契约 owner，不复制枚举）

- **Change**：状态词表/迁移唯一 owner 为 `meta/core/change_control_contract.py`（`CHANGE_STATUSES`/`ALLOWED_TRANSITIONS`）。补偿/回滚通过新建 change（23.7）表达，**不新增** `compensated/partially_compensated` change 状态；补偿结果复用新变更既有终态并用关联字段/表指向原 change。若确需新增状态，先改 owner、迁移语义与契约测试。
- **Step**：状态词表/迁移唯一 owner 为 `meta/core/fleet_rollout_contract.py`（`STEP_STATUSES`/`STEP_ALLOWED_TRANSITIONS`）。为真实补偿/未知态拟新增 `compensating/compensated/compensation_failed/unknown` 等属于**目标扩展**，必须先在 `fleet_rollout_contract` 落 owner 与契约测试，本文不另定义第二份取值。
- **Effect 结果（目标对象，非独立持久化枚举）**：`planned → applied → verified → compensated | restored | failed(reversible|irreversible)`；`verified` 必须由 adapter 的 verify 与健康检查共同满足；持久化状态仍以既有账本与 step/change owner 为准。

### 4.2 `rollback` / `compensation` / `restore` 判定矩阵

| 时机/条件 | 动作 | 是否自动 | 证据要求 |
|---|---|---|---|
| 尚未 apply 或 apply 明确失败且无副作用 | `rollback`（撤回/卸载未安装项） | 可按策略自动 | 原因为 `failed`/`cancelled`，目标状态与账本一致 |
| 已 apply 且 adapter 声明 `compensatable=true` | `compensation`（业务逆操作，如 seed 回退、flag restore、安装态卸载/降级） | 可由 rollout auto_rollback 触发 | 补偿前后业务数据断言、账本/审计 |
| 已 apply 且 `compensatable=false` 但有快照 | `restore`（恢复到基线/前快照） | 不自动，需人类审批/明确确认 | 快照 hash、恢复后 verify、人工决定记录 |
| 已 apply 且不可逆、无快照 | 不执行自动回退 | 否，fail-closed | 暂停 rollout、标记 `EFFECT_IRREVERSIBLE_UNSUPPORTED`、告警 |
| `unknown`（超时/断线） | `reconcile` 查询事实账本/外部状态 | 先对账后决策 | 对账查询与结果证据；禁止双重 apply |

### 4.3 幂等、租约与对账

1. **幂等键**：请求层 `Idempotency-Key`（同租户唯一）+ 执行层 `effect_idempotency_key = hash(change_id, target_id, step_id, plan_hash, adapter, adapter_version)`；adapter 必须支持按 key 返回旧 receipt。
2. **租约**：按 `resource_key = (tenant_id, env, effect_kind, target identity)` 获取有期限租约；写入/续租/释放全审计；过期需显式接管并记录原因，防止两个 Agent 并行覆盖。
3. **乐观并发**：flag 覆盖/定向规则、registry artifact、审批/变更状态使用版本号或 `plan_hash` 比较；冲突返回当前版本与持有者。
4. **对账器**：控制面提供 `reconcile_change/reconcile_rollout/reconcile_execution` 服务与周期巡检；状态只向真实账本收敛；对账失败告警而非自动重试 apply。

---

## 5. Effect SPI 与适配器注册

### 5.1 Adapter 协议（建议 `meta/core/effect_contract.py` 定义 Protocol）

```python
class EffectAdapter(Protocol):
    kind: str
    contract_version: str

    def capability(self) -> CapabilityDescriptor: ...
    def resolve(self, ref: Mapping[str, Any], context: Mapping[str, Any]) -> ResolvedEffect: ...
    def plan(self, intent: Mapping[str, Any], resolved: ResolvedEffect,
             context: Mapping[str, Any]) -> EffectPlan: ...
    def validate(self, plan: Mapping[str, Any], context: Mapping[str, Any]) -> ValidationResult: ...
    def apply(self, plan: Mapping[str, Any], context: Mapping[str, Any]) -> EffectReceipt: ...
    def verify(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
               context: Mapping[str, Any]) -> VerificationResult: ...
    def compensate(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                   context: Mapping[str, Any]) -> EffectReceipt: ...
    def restore(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                snapshot_ref: str, context: Mapping[str, Any]) -> EffectReceipt: ...
    def reconcile(self, execution_ref: Mapping[str, Any],
                  context: Mapping[str, Any]) -> Optional[EffectReceipt]: ...
```

- `CapabilityDescriptor` 至少声明：`reversible`、`compensatable`、`snapshot_required`、`supports_verify`、`supports_reconcile`、`requires_approval_action`、`blast_radius` 语义、超时/重试分类、是否可灰度。
- `plan()` 必须无副作用或只读 dry-run；`apply()` 只执行已校验 plan；`verify()` 必须能检查真实业务数据/账本；`reconcile()` 只读外部事实。
- 适配器实现归属现有 domain owner；注册采用显式白名单注册表（代码/配置声明），**不允许 Agent 动态注册或注入 adapter 代码**；未知 kind 永远 fail-closed。

### 5.2 首批 adapter

> `change_type/effect_kind` 词表唯一真源为 `meta/core/change_control_contract.py::CHANGE_TYPES`；下表只做现有类型到 adapter 的映射，不成为第二词表。新增类型需先改 owner 并注册 adapter；未注册类型按 `EFFECT_KIND_UNSUPPORTED` fail-closed。

| `effect_kind` | 复用执行面 | 引用解析 | 补偿/恢复 |
|---|---|---|---|
| `config_package` / `extension_package` | `RulePackageDeliveryService.plan_import/apply_import/rollback_installation/uninstall_installation` | registry artifact id/digest + 服务端 manifest resolver | 卸载/回滚安装态；支持导出前快照用于 restore |
| `config_apply` | 既有规则配置发布/回滚服务（CP revert 对称补齐） | 变更前快照引用 + 组件/实体摘要 | 通过 `config-revert` 逆计划补偿 |
| `seed` | `MasterDataSeedService.plan_import/apply_import` | seed manifest batch 引用 + 行数/摘要/自然键摘要（不存行） | 按已应用批次显式 revert/补偿 |
| `feature_flag` | `ReleaseFlagService`（后续统一 `resolve_for`） | flag action + 目标状态/定向规则摘要 + 快照引用 | restore 原 override/规则快照 |
| `migration` / `code_release` | 既有迁移/发布编排入口 | 迁移声明链/发布产物摘要 | 仅前滚/restore，不伪称业务回退（遵循既有原则） |

---

## 6. 任务细化（B–F）

### 6.1 B：rollout/rollback 真实执行适配（P0）

#### 新增 B0：公共执行内核（建议并入 23.4 前置）

- 交付：`effect_contract` 纯契约 + `effect_adapter_registry` + adapter contract 自测 + 统一 `reconcile` 接口定义。
- 约束：不新增第二执行账本；不改变既有 `package_deployments`/`seed_deployments`/`extension_package_installations` 结构；需要字段时按迁移契约 additive。
- 验收：契约单测（摘要稳定、租户绑定、非法引用/不可逆/并发/未知状态）；`rule_model_audit --strict`、`schema_lint` 无回归。

#### 23.4 执行引用模型

- **交付**：
  1. `ExecutionRef` 本地校验与摘要计算；`ChangeControlService.plan_change/create_change` 接收 `execution_ref`（保留旧 `execution_payload` 仅作兼容过渡，且必须写入审计并受 flag 保护）；
  2. 控制面保存不可变引用：优先在 `governance_change_requests` 增加 `effect_kind`、`execution_ref_json`（白名单 `json_contract`）；若需按目标/步骤区分引用，则新增 runtime-managed `governance_execution_refs`（`ref_code` 唯一、`change_request_id`、`target_id` 可空、`effect_kind`、`resolver_type/ref`、`content_digest`、`plan_hash`、`metadata_json`、`created_at`）；
  3. 服务端 resolver：package/seed/flag/config 从 registry、seed manifest 批次、flag 快照、config baseline 解析；执行时**不**接受临时 payload 替代已固化引用；
  4. `plan_change` 依据引用生成计划；`execute_change` 校验引用摘要、plan_hash、审批、租户/环境绑定，缺失或不一致 fail-closed。
- **新增/调整错误码**：见 §3.3；`CHANGE_INVALID` 不复用于可重试/需人工的错误。
- **验收**：正负向服务/API 测试：缺 ref、跨租户 ref、摘要篡改、plan_hash 漂移、旧 payload 路径开关关闭拒绝/开启兼容审计；数据库中无 payload/密钥断言；`migration_policy`/`migration_lint`/等价性通过。

#### 23.5 rollout 每步真实执行

- **交付**：
  1. `FleetRolloutService._execute_step` 默认路径：通过 `change_request → execution_ref → adapter` 执行；`_executor` 仅保留测试注入与受控扩展；
  2. 每步独立事务：步骤 `pending→running`，执行后回填 `rollout_steps.result_ref`（新增列，需迁移契约）或目标账本引用（`package_deployment_id/seed_deployment_id/installation_id/release_id`）与 `governance_change_request_targets.result_ref`；禁止成功路径只写占位 `change:*` 而无事实账本；
  3. 执行前后校验 `plan_hash`、引用摘要、审批有效期、租约；记录 `EffectReceipt`（可落既有字段 + 审计/新 append-only receipt 表，二选一并保持单一事实）；
  4. 失败/超时分类：可重试（仅幂等且网络瞬时）vs 不可重试；`unknown` 进入 reconcile，不自动重复 apply；健康门控复用 `package_delivery_ops` 摘要/告警形状，不新增阈值。
- **验收**：真实服务集成测试覆盖 package/seed/flag 三类 adapter 的 rollout；多租户环顺序/暂停/续跑/取消；步骤成功必须有真实账本 id；崩溃/超时模拟后 reconcile 收敛；无 payload 泄露。

#### 23.6 rollout 自动回退真实执行

- **交付**：
  1. `_rollback_step` 默认实现调用 adapter `compensate`/`restore`，按逆序处理 `succeeded` 步骤；对 `failed/running/unknown` 先 reconcile；
  2. `_rollback_steps` 不再只改状态：每步结果写 `compensated/compensation_failed/restore_required`（契约扩展）；补偿失败 fail-closed，计划暂停并保留现场，不把状态标记为 `rolled_back` 冒充成功；
  3. 健康门控失败自动回退：`auto_rollback=true` 时触发真实补偿并校验业务数据恢复（adapter verify + 业务查询断言）；不可逆效果输出 `EFFECT_IRREVERSIBLE_UNSUPPORTED` 并转人工；
  4. 审计/告警事件按既有形状映射 `rollout_auto_rolled_back` 等，不新增第二阈值体系。
- **验收**：live E2E 实际验证 package 安装态回退、seed 数据/账本回退、flag 原状态恢复；失败注入测试（补偿本身失败、不可逆、租约冲突）；状态机非法迁移与审计完整性。

#### 23.7 审批后补偿变更闭环

- **交付**：
  1. 终态 `applied/partially_applied` 变更允许新建**补偿/回滚 change**，显式关联原 `parent/compensates_change_id` 与目标 receipt/snapshot 引用；原变更不可被就地改写；
  2. 统一审批动作解析：由 adapter 声明 `compensation_action`（如 `config-revert`、package 回滚/卸载动作），修复 EP rollback 授权动作与 `package-install` 不匹配；`governance_authorization` 按该动作解析审批/授权链，不再靠调用方临时字符串；
  3. 补偿计划必须重新 plan → 策略 → 审批（若风险触发）→ 执行 → verify；记录策略决定/审批/账本引用；不可逆需 `irreversible_ack` 与人类批准；
  4. 并发保护：补偿变更与原变更/同资源租约互斥；原变更证据只读保留。
- **验收**：服务测试 + live E2E：真实数据回退断言、原记录保留、授权动作匹配（正负向）、非授权人/Agent 不能自批补偿、跨租户隔离、幂等与重复补偿拒绝。

### 6.2 C：质量 P2 运营化（P1）

#### 通用“门禁启用就绪”框架（先于或伴随 23.8/23.9）

- 就绪声明必须**单一 owner**：落码前在 MGI §5.3 所有权矩阵登记一个可执行真源（**推荐** `meta/config/gate_readiness.yaml` + 唯一校验入口 `meta/tools/gate_readiness.py`；若并入 MGI 现有工具，则删除另一入口，禁止双文件/双命令并存）。字段：`gate_id`、`owner`、`enable_flag`、`rollback_flag`、`default_state=off`、`data_readiness`（检查项/期望/工具）、`mapping_readiness`、`prerequisites`、`canary_plan`、`alerts/slo_ref`、`runbook_ref`、`decision_ref`、`human_approver`、`expires_on`。文档/runbook 只引用该真源，不复制可执行字段清单。
- 校验契约复用 MGI N-1/N-2：统一 `--json` 输出、固定退出码、`fix_hint`、owner/spec_ref；禁止出现第二个 lint/health 引擎；现网/待合并的 MGI 工具已覆盖的检查只扩展不复制。
- 开关启用/回滚必须由人工审批；Agent 只能起草声明、跑 preflight/dry-run、输出机器可读阻断原因，不得自主打开默认关闭的生产门禁。

#### 23.8 供应商资质门禁启用准备

- 补 `category/site` 主数据与 `supplier_qualification` 投影/映射数据初始化；提供 `scope_map` 校验工具（缺映射/多映射/默认范围不明确 → ERROR）；runbook 含启用/灰度/回滚/数据修复与验证查询；
- 默认开关保持 off；灰度验证后由人类审批启用；阻断返回结构化原因（缺资质、过期、范围未映射、缺主数据）+ 修复路径。

#### 23.9 校准门禁启用准备

- 补设备/仪器主数据、校准规格/记录初始化清单与归属决策（质量域/资产域边界引用现有 spec）；提供 `require_equipment_calibration` 开启 runbook；
- 明确到期/失准后的运营流程：提醒、隔离/降级、受影响批次/工单回查、人工放行审批；Agent 只读查询/起草，不自主放行。

#### 23.10 AQL 业务复核与边界

- ANSI/ASQ 75 行数值业务复核留痕：决策记录入**唯一既有决策台账**（由质量/MGI owner 定案是 `docs/masterdata/open-confirmations.yaml` 还是质量域既有确认记录，落码前二选一；记录 owner、reviewer、版本、日期、scope、结论引用），不得同时写两处，也不只手写在文档；
- 明确 B2 自动接收/拒收判定不做（或另立 ADR 触发）；缺行/歧义返回稳定 `422/409` + `fix_hint`（缺标准行、样本量不足、规则歧义、版本不匹配）；
- Agent 可执行已有抽样计算，但业务口径签字/启用由人确认。

#### 23.11 质量运营验收

- 运营准备检查器复用**同一单一入口**输出统一 JSON：数据完整率、映射完整率、开关灰度/默认值、回滚开关、告警/runbook 可达、人工签字状态；若既有 MGI/质量 ops 工具已覆盖则扩展，不新增第二检查器；
- 演练测试：开启预检→灰度→业务验证→回滚→关闭零回归；纳入 `metadata_gate`（新增步骤必须委托既有工具，不绕过现有门禁）；更新质量 spec/TODO 状态与运行手册。

### 6.3 D：配置平面收口（P1）

#### 23.12 Feature Flag 管理 API

- 在 `governance_api` 增加 release/targeting flag 路由：
  - `GET /flags`（统一视图：登记词表、默认值、override、targeting 规则数、有效状态摘要）；
  - `PUT/DELETE /flags/<flag>/override`；
  - `GET/PUT/DELETE /flags/<flag>/targeting-rules[/<priority>]`；
  - 可选 `POST /flags/<flag>/evaluate`（带 `tenant_id/ring_code/subject_key/context` 返回 decision）。
- 全部接口要求权限、审计、`Idempotency-Key`、乐观并发（版本/ETag 或期望旧值）、租户隔离；默认不可由 Agent 直接写生产 override：需要 change/审批路径或受限期租约（见 23.13/A8）。
- 约束：路由仅包装 `ReleaseFlagService` 既有能力，不复制 resolver/词表；`feature_flag_overrides`/`feature_flag_targeting_rules` 的 schema/契约 owner 仍是 `release_train_contract.py`/`feature_flags.py`/现有迁移，已有表和 service 直接复用，不新增第二 flag 表。

#### 23.13 运行时按 `resolve_for` 生效

- **Owner 划分（唯一真源）**：flag 词表/默认值/环境变量 token 与 `RELEASE_FEATURE_FLAGS` 归 `meta/core/release_train_contract.py`；评估优先级、稳定分桶、条件匹配与 decision 字段/原因码落在 `meta/core/feature_flags.py`（在现有 `resolve_release_flag_for` 上扩展，不得在 API/service 重写第二份）；`ReleaseFlagService.resolve_for_decision(...)` 只做数据源加载与兼容包装；`effective()/resolve_for()` 保留兼容。
- 单一 decision 返回（目标字段）：`value`、`source(env|override|targeting|default)`、`reason_code`、`config_version`、`bucket`、`evaluated_at`；字段/原因码先在 `feature_flags.py` owner 落定后 API/服务只引用；
- 接线（至少）：
  - `governance_api._control_plane_enabled/_feature_enabled`；
  - `governance_authorization.control_plane_enabled`；
  - `ChangeControlService.is_enabled`；
  - `rule_package_delivery_service` 的开关判断；
  - Agent gate / rollout / 其他 `effective()` 消费方（全仓扫描确认无遗漏）。
- 优先级以 `feature_flags.py` owner 现有实现为准（当前为 `env > override > targeting > default`，本文不另立第二顺序；调整先改 owner+测试）；稳定分桶基于 `flag_name + subject_key`（tenant_id/ring_code 等），非法输入/表不可用 fail-closed；决策结果写审计/事件（不存敏感上下文原文）。
- 补定向/分桶/优先级/环境覆盖/多消费方一致性的服务测试与 live 验证；旧 `effective()` 行为保持兼容。

#### 23.14 开关统一视图

- 汇总发布列车 flag、治理分项开关、`ENABLE_*`：统一清单（owner、默认值、消费者、生命周期/过期、回滚方式、当前有效值摘要）；静态守卫检查所有 flag 消费方走统一 resolver，禁止新增 legacy `is_enabled()` 读取（例外白名单只减不增）；
- 文档/健康摘要引用同一清单，避免两套配置语义漂移；不新增阈值/第二配置源。

### 6.4 E：Registry / 审批 / 观测补全（P1）

#### 23.15 Registry 生命周期 API

- 暴露 `POST /registry/artifacts/<id>/promote`、`POST .../revoke`、`GET .../dependencies`（及影响解析）路由，包装既有 `PackageRegistryService` 方法；权限/幂等/审计/租户隔离；
- `revoke` 必须有 reason、影响范围（下游安装/计划）与告警；解析/安装/rollout 引用已 revoke/deprecated 的制品按策略 fail-closed（显式覆盖需审批）；
- 补 API 正负向测试与 live 验证；registry 不存二进制/密钥。

#### 23.16 Where-used 目标键

- `package_deployments.components_json`（或兼容字段/新增关联表）记录目标 code/key/digest/entity 摘要，使 `packages` where-used 能按包/组件分组并给出升级影响分析；
- 不复制执行结果；查询基于既有账本投影；需迁移时遵守 runtime-managed/等价性契约；补影响分析正负向测试与跨租户隔离。

#### 23.17 审批运营闭环

- `ApprovalService.expire_stale` 接入定时任务/CLI 批量执行（幂等、可观测、失败告警），过期审批处置与通知（复用既有告警形状）；
- 审批角色/指派人强制校验：非管理员授权测试、指派人不存在/已停用/无权限拒绝、申请人≠审批人、Agent 不可作为审批人/票、quorum 与重复票、过期 fail-closed；
- Agent 查询审批状态返回机器可读下一步（待谁审批/缺几票/过期时间/补件要求）。

#### 23.18 可观测与告警

- 属性/摘要 owner 仍是 `tools/lib/package_delivery_ops.py::governance_otel_attributes`（在现有函数/词表上扩展，不另建第二属性 schema）；接入真实 OTel span/metric exporter（或现有 OTel 设施桥接，不建第二追踪后端）；统一事件/属性命名在其 owner 内扩展：`change_id/execution_ref/step_ref/artifact_digest/tenant_id/env/agent_id/approval_ref/policy_version/effect_kind/outcome/error_code/trace_id`；
- 指标体系覆盖：策略决策/审批时延与拒绝、变更/步骤成功率、补偿率/失败率、未知态数量、rollout 健康门控失败、registry 验签/撤销失败、flag 评估拒绝、Agent scope/budget 拒绝；
- SLO、后台巡检、告警推送复用既有阈值/路由 owner；Agent 可通过只读 API 查询自身 run 的 trace/错误分类/预算摘要（不泄露其他租户/敏感数据）。

#### 23.19 备份恢复与不可变

- 治理与质量新表纳入 `package_delivery_ops`/`recover_db` 备份覆盖、恢复演练校验与报告（最少列清单由既有 owner 维护）；
- 审计关键表（审批决策、策略决策、工具调用、执行 receipt/证据事件如新增）采用 append-only 约束/归档/WORM 策略（按现有备份设施实现，不建第二套备份）；保留演练记录与恢复验证证据；
- 任何 Agent 不可修改审计/策略/审批历史；异常写入 fail-closed 或告警。

### 6.5 F：受控待办（触发条件排期）

- 将 23.20–23.22 的触发条件转为**机器可判定门禁记录**：`trigger_gate`（owner、条件表达式/查询、当前值、阈值、最近评估时间、证据引用、决策记录）；条件满足也不自动实现，需人类立项确认后进入对应 spec。
- 23.20 规则模型受控项：按 ADR-0002 触发门禁推进；`packages` where-used 依赖 23.16；未触发仅登记，不实现。
- 23.21 质量 P3：动态抽样切换/跳批、行级多仪器校准、校准到期提醒/失准影响回查、UOM 换算、category/site 主数据按业务立项；优先复用 23.8–23.11 就绪框架与 adapter。
- 23.22 治理 Phase 2/3：TG-2.1–2.6 映射到通用能力（补偿闭环 23.7、升级预览、迁移续跑、OTel/SLO/DLQ 23.18、WORM/租户恢复 23.19、密钥引用、schema 演进）；TG-3.1–3.3（CLI/SDK、租户模拟器、发布者门户）遵守 A2/A5，面向 Agent 提供确定性机器契约，不建第二工具链/事实源。

---

## 7. 既有基础设施复审（基于 §2 原则）

### 7.1 复审范围与方法

- 代码/文档只读核验：L22 控制面（Change/Approval/Policy/Rollout/Registry/Agent/Ops）、MGI 门禁（2026-12-21 已落地部分）、分层配置交付（包/种子/flag/发布列车）、质量 P2 门禁、L23 A 迁移门禁。
- 判定：**符合**（可直接复用）、**部分符合**（补接线/契约）、**缺口**（需按本 spec 改造）；不否定既有已交付价值。

### 7.2 L22 治理控制面复审结果

| # | 位置/现有设施 | 复审结论 | 与原则的偏差 | 本 spec 处置 |
|---|---|---|---|---|
| 1 | `meta/services/change_control_service.py` `_apply_target`（约 L507–620） | **部分符合** | 执行仍依赖调用方临时 `execution_payload`（manifest/rows/flag 参数）；未传 payload 时返回 `status=applied` 和占位 `result_ref=change:*`，不写真实账本 → 违反 G3/G4/A5/A6 | 23.4/23.5：固化 `ExecutionRef` + 服务端 resolver；缺引用 fail-closed；成功必须有真实账本证据 |
| 2 | `meta/services/fleet_rollout_service.py` `_execute_step/_rollback_step`（约 L568–598） | **缺口** | 默认 `_execute_step` 委托 `_apply_target` 但无 payload，真实路径会退化为占位成功；默认 `_rollback_step` 无操作；`_rollback_steps` 只改状态 → 违反 G4/23.5/23.6；测试注入 executor 掩盖了默认路径缺口 | 23.5/23.6：默认 adapter 执行；真实 compensate/restore；不可逆 fail-closed；live E2E 断言业务数据 |
| 3 | `change_control_service.rollback_change`（约 L821–880） | **缺口** | 仅允许 `applying→rolled_back` 且只更新控制面状态；终态 `applied` 不能发起补偿变更；EP `rollback` 动作与 `config-revert`/package 授权动作未统一映射；无业务数据回退 → 违反 G4/A3/A5 | 23.7：补偿 change 与父变更关联、adapter 声明补偿动作、重新审批执行验证 |
| 4 | `meta/api/governance_api.py` `_control_plane_enabled/_feature_enabled`（L97–112）、`governance_authorization.py` `control_plane_enabled`（L45–60）、`ChangeControlService.is_enabled`（L193–203）、`rule_package_delivery_service.py`（约 L1088） | **部分符合** | `ReleaseFlagService.resolve_for`/`feature_flags.resolve_release_flag_for` 已存在且测试覆盖，但运行时消费方仍走 `effective()`/`resolve_release_flag`，未带 tenant/ring/subject 上下文 → 违反 G5/D 23.13；Agent 无法获得可解释 decision/config_version | 23.12/23.13/23.14：统一 `resolve_for_decision` 并全量接线；旧包装兼容 |
| 5 | `meta/services/package_registry_service.py` + `governance_api.py` registry 路由 | **部分符合** | 服务已有 promote/revoke/dependencies/verify，但 HTTP 只暴露 list/get/register/verify；revoke 未向交付/rollout 引用解析传播；`components_json` 仅结果摘要，缺目标 code/key 用于 where-used → 违反 G1/G7/23.15/23.16 | 23.15/23.16：补 API/权限/审计/吊销传播目标键与影响分析 |
| 6 | `meta/services/approval_service.py` + `governance_api` 审批路由 | **部分符合** | 已有 quorum/职责分离/plan_hash/过期/append-only decisions，但 `expire_stale` 无定时/CLI 接线；审批端点全部 `@login_required` 人类会话 + `governance:approve` 权限，Agent 主体无法作为独立执行主体参与；“指派人/角色强制校验、非管理员授权测试”需补齐 → 违反 A1/A3/A7/23.17 | 23.17：定时过期与通知；角色/指派人校验；Agent 仅 proposer/query，不授审批票；审批状态机机器可读 |
| 7 | `meta/services/agent_governance_service.py` + `governance_api.py` Agent 路由 | **部分符合/缺口** | 已有 principal/run/tool invocation、scope/autonomy/budget、只追加证据、撤销等基础；但 API 认证仍是人类登录会话（`current_user`）+ `_actor()` 从 id 前缀猜 `agent`；无短期凭证签发/委托链校验/工具网关强制执行路径；`record_tool_call` 是“事后上报证据”，不能证明调用被强制拦截 → 违反 A1/A3/A6/A8 | 在本 spec B0 增加 Agent 主体认证/委托契约；所有受保护执行入口绑定服务端解析的 actor 与 policy/approval；工具调用证据与执行网关联动；不允许自报主体 |
| 8 | `meta/core/policy_decision_contract.py` + `policy_decision_service.py` | **基本符合，需扩展机器契约** | 确定性内置策略、fail-closed、append-only 决策已满足 G5/A7 基础；但当前决策摘要/输入上下文有限（未含 config_version、adapter/effect 版本、delegation 摘要、修复动作），Agent 无法据此自动恢复 | 扩展 `PolicyDecision` 白名单字段（`policy_version/config_version/obligations/next_actions` 等）并保持向后兼容；不引入脚本/外部引擎 |
| 9 | `governance_otel_attributes`（仅 `rule_center_api.py` 两处返回摘要） | **缺口** | 未接真实 OTel exporter/span/metric；告警/巡检/不可变归档多为约定，缺运营闭环 → 违反 G7/23.18/23.19 | 23.18/23.19：真实 OTel 事件/指标、SLO/巡检/告警、WORM/恢复演练 |

### 7.3 其他既有基础设施（MGI / 分层配置 / 质量 P2 / 迁移）

| 设施 | 复审结论 | 说明与复用方式 |
|---|---|---|
| MGI 门禁（`masterdata_governance_infra-2026-12-21`、`masterdata_*` 工具/台账/复审报告） | **符合通用原则，可作为模板** | 已落统一 `--json` 契约、固定退出码、`fix_hint`、反作弊基线、`--handoff`、人工签字边界（N-1~N-6）；C 的就绪检查直接复用其契约与工具约定，不新建第二 lint/健康框架；需把质量门禁的“启用就绪”与通用 `gate_readiness` 声明关联 |
| 分层配置交付（`spec-layered-config-delivery-ai-coding` §14、`feature_flags.py`、`release_flag_service.py`） | **部分符合** | `resolve_release_flag_for`/targeting 基础已存在且测试通过，但如 §7.2#4 运行时消费方未统一接线；包/种子账本可复用，不需要重造；D 只做统一 resolver + API + 视图/守卫 |
| 质量 P2 门禁（`spec-quality-master-data-2026-12-20` §6.3–§6.7） | **部分符合（能力已落、运营化未闭环）** | 供应商资质/校准/抽样门禁执行能力已有，但缺主数据/映射初始化、开关注册与回滚 runbook、结构化阻断原因、到期/失准运营流程与就绪检查 → 由 C 补齐；不复制质量业务逻辑，只加通用就绪/灰度/证据层 |
| 迁移门禁（L23 A：`migration_policy`/`migration_lint`/`migration_equivalence`/`metadata_gate`） | **符合，保持** | 6 契约函数、PG 兼容、等价性 0 差异与迁移硬门禁已收口；B–F 任何新表/字段/索引严格沿用 runtime-managed + 6 函数 + 等价性/门禁，不绕过；`drift_check` 依赖本地运行库的环境前提需在干净工作树执行时显式记录 |
| 发布/运维/健康观测（`release_gate`、`package_delivery_ops`、`health_gate`、`recover_db`） | **基本符合，需接真实执行证据** | 审批/告警形状/阈值/备份覆盖为既成 owner，本 spec 只引用；B 的真实回退与 E 的 OTel/WORM 需接其摘要/告警/恢复报告，不能只产生控制面状态 |

### 7.4 复审总体结论

- **可复用**：L22 表/状态机/审批/策略/registry 索引/Agent principal 基础表、MGI 门禁、包/种子账本、迁移门禁、发布告警/备份框架；
- **必须修补**：控制面执行路径（引用/默认 adapter/真实补偿）、flag 统一接线、Registry API/吊销传播、审批运营化、Agent 独立身份与强制执行、真实 OTel/WORM、质量门禁启用就绪；
- **不做**：不推翻既有表/不建第二执行账本/不引入第二规则或迁移框架/不提前实现 F 的 Phase 2/3。

---

## 8. 实施顺序与切片

| 切片 | 内容 | 依赖 | 退出条件 |
|---|---|---|---|
| **S0 公共契约与守卫** | B0 `effect_contract`/adapter registry/evidence 契约；扩展 PolicyDecision 机器字段；Agent 身份/委托契约（只契约+守卫） | L23 A 门禁；既有 contract | 单测正负向；`rule_model_audit --strict`；`schema_lint`；无 DB/API 破坏 |
| **S1 B 执行闭环** | 23.4 引用模型/迁移（如需）→ 23.5 真实执行 → 23.6 真实补偿 → 23.7 补偿变更与授权动作 | S0、现有执行面 | 服务测试 + live E2E 业务数据回退断言；迁移 6 契约/等价性通过 |
| **S2 D+E 配置与能力面** | 23.12 Flag API → 23.13 统一 resolver 接线 → 23.14 统一视图；23.15 Registry API/吊销 → 23.16 where-used | S0；可与 S1 并行 | API/服务正负向测试；全消费方一致；无第二配置源 |
| **S3 运营化** | 23.17 审批过期/校验/通知；23.18 OTel/指标/告警；23.19 WORM/恢复演练 | S2 基础、现有 ops | ops 测试/演练证据；告警形状一致；无阈值复制 |
| **S4 C 质量启用** | 通用 gate readiness → 23.8/23.9/23.10/23.11 | S2/S3 的 flag/策略/观测接线 | 预检/灰度/回滚演练；默认 off；结构化阻断原因；runbook |
| **S5 F 触发治理** | 23.20–23.22 trigger_gate 记录与分派 | 触发事件/人类立项 | 未触发保持登记；触发有证据/决策记录 |

**建议优先级**：先 S0（统一契约/身份/证据）再做 S1；D/E 与 B 并行推进，避免 B 里硬编码 flag/registry 语义；C 依赖 D/E 的开关与观测底座；F 严格受控。

---

## 9. 测试与验收矩阵（最小集）

| 类别 | 覆盖 | 约束 |
|---|---|---|
| 契约单测 | 摘要规范化/摘要稳定、租户绑定、状态机合法/非法迁移、`rollback/compensation/restore` 判定、错误码词表、adapter capability、PolicyDecision/EvidenceEvent 白名单 | 纯函数、快；不写库；owner 单测 |
| 服务/API | 23.4 缺 ref/篡改/跨租户/plan mismatch/旧 payload 兼容；23.5 三类 adapter 真实账本；23.6 补偿失败/不可逆/未知态 reconcile；23.7 补偿变更/授权动作/自批拒绝；23.12–23.15 API 权限/幂等/并发/审计 | 负向优先；`test.py --file`；不直接 pytest |
| 迁移/元数据 | 新表 additive、6 契约函数、SQLite/PG、rollback/verify、runtime-managed 登记、YAML↔DDL/seed 门禁、迁移等价性 | 遵守 L23 A 口径；不手改生成物；`metadata_gate` 相关步骤全绿 |
| Agent 安全 | Agent 无法自批/自提权/改审计/自扩 scope；委托链/凭证过期/撤销生效；超预算/超范围/并发租约冲突拒绝；工具调用与执行网关绑定；错误信息含 fix_hint | 负向用例必须真实调用服务路径，不只测 mock |
| live E2E | 隔离 DB+本地 HTTP：plan→policy→approval→rollout 真实执行→健康门控失败→真实数据补偿/恢复；Registry 吊销阻断；Flag 目标租户生效；Agent 请求→人工审批→授权执行→拒绝链 | 不污染主库；临时资源清理；测试输出可验证业务数据 |
| 运维/可观测 | OTel span/metric 属性、告警映射、过期审批任务、WORM/append-only、备份恢复演练、SLO 摘要 | 复用现有 ops 形状；无第二阈值 |
| 门禁/文档 | `rule_model_audit --strict`、`schema_lint`、`migration_policy`、`migration_lint`、`metadata_gate` 相关步骤；spec 入库后 `scripts/gen_specs_index.py --check`；文档死链/SSOT | 不削弱既有基线；不扩白名单洗绿 |

---

## 10. 风险、开放问题与非目标

### 10.1 风险与缓解

- **引用解析不一致**：artifact/seed/flag 快照来源多；以 `content_digest + resolver owner` 绑定，解析失败 fail-closed，执行前后双校验。
- **补偿误伤业务数据**：严格区分 rollback/compensation/restore；不可逆不自动；补偿前快照/条件校验与 live E2E 数据断言。
- **新增表/字段膨胀**：优先复用既有 target/账本/审计字段；仅在高价值处新增 runtime-managed 表，迁移 6 契约+等价性门禁。
- **Agent 权限过大**：principal 默认 read_only、短期凭证、scope/预算/租约、不可自批/改策略审计；高风险人类审批边界。
- **双轨漂移（旧 effective/新 resolve_for、旧 payload/新 ref）**：阶段开关 + 扫描守卫 + 回归测试；旧路径兼容期必须有明确退场条件。

### 10.2 开放问题（待评审确认）

1. `ExecutionRef` 存储采用“扩展 `governance_change_requests` 单列 JSON”还是新增 `governance_execution_refs` 关联表（若单 change 多 effect/多 ref 建议新表）；
2. 执行 receipt 是否现有 `targets/rollout_steps` 字段足够，或需 append-only `governance_effect_receipts`（影响恢复与审计粒度）；
3. Agent 身份认证落地形态：复用现有用户/会话体系签发受限 service token，还是独立 workload identity/凭证设施（需与现有认证/密钥设施 owner 对齐）；
4. 质量门禁就绪声明放置位置与 owner（建议复用 MGI 台账/配置目录，避免第二配置源）；
5. 23.18 OTel exporter 接线方式（现有服务是否有 OTel SDK/collector 入口，只有约定则先实现桥接适配器）。

### 10.3 明确非目标

- 不引入第二套执行账本、第二套 resolver/规则引擎/迁移框架/消息队列；
- 不让 Agent 作为审批人、业务口径签字人、不可逆恢复决定人；
- 不提前实现 F 的 Phase 2/3 或重型在线变更平台；不扩领域静态 lint 清单（按 MGI §16.4）。

---

## 11. 关联文档

- [L23 长期待办](../TODO_LONGTERM.md)
- [多租户 SaaS Transport 控制面与 AI Agent 治理能力细化方案](spec-saas-transport-agent-governance-2026-12-20.md)
- [主数据工程门禁与治理运营实施规格](spec-masterdata-governance-infra-2026-12-21.md)
- [多层配置交付与 AI Coding 迭代细化方案](spec-layered-config-delivery-ai-coding-2026-12-19.md)
- [质量模块 · 主数据启用与治理实施规格](spec-quality-master-data-2026-12-20.md)
- [ADR-0002 规则包/ALM 边界](../adr/ADR-0002-rule-package-alm-boundary.md)、[ADR-0004 分层配置交付变更模式](../adr/ADR-0004-layered-config-delivery-change-mode.md)

---

## 12. 单一事实规范审视（SSOT Audit，2026-12-21）

> 审视对象：本 spec 自身（不是业务实现）。方法：对“同一事实/规则/文件/开关/入口/错误码/状态/账本”逐个追踪 owner 与副本，检查重复定义、双实现、双写、目标/现状混写和不可执行占位。
> 结论：初稿存在 **12 处单一事实风险**（其中 5 处为高风险：同义错误码、状态机自造、摘要双源、flag 解析双实现、就绪检查双入口）；均已在正文修订。实施期仍需按 §12.5 反例断言验真，任一项无法验证不得宣称“协议收口完成”。

### 12.1 冲突裁决顺序（固化）

**代码 owner / schema 迁移 > ADR > 本 spec > TODO > 派生摘要/研究/聊天记忆**；本文与既有 owner 冲突时以 owner 为准，先改 owner + 测试，再更新文档引用。

### 12.2 SSOT 矩阵

| 事实域 | 唯一真源（当前/目标） | 本 spec 消费方式 | 约束 |
|---|---|---|---|
| Change 类型/状态/迁移/风险/请求者类型/载荷白名单/错误码 | `meta/core/change_control_contract.py`（`CHANGE_TYPES/CHANGE_STATUSES/ALLOWED_TRANSITIONS/RISK_LEVELS/REQUESTER_TYPES/CHANGE_PAYLOAD_FIELDS/CHANGE_*`）；schema/表 `meta/schemas/governance_*` + 既有迁移 | 引用，不列第二套枚举；新增状态/错误码必须先改 owner | 禁止文档/服务/API 复制词表或另造同义码 |
| Rollout 计划/步骤状态/策略/错误码 | `meta/core/fleet_rollout_contract.py`（`ROLLOUT_*`/`STEP_STATUSES`/迁移校验）；`meta/schemas/rollout_*.yaml` | §4/§6.1 仅引用；拟新增补偿/unknown 状态标为“目标扩展” | 新增状态先改 owner+契约测试；不把目标写成现状 |
| 策略决策/原因码/摘要白名单 | `meta/core/policy_decision_contract.py` + `meta/services/policy_decision_service.py`；表 `governance_policy_decisions` | `PolicyDecision` 扩展字段走其白名单/owner；复用 `POLICY_*` | 不引入脚本/外部引擎，不复制 `POLICY_*` |
| 审批状态/配额/过期/职责分离/错误码 | `meta/core/approval_policy_contract.py` + `meta/services/approval_service.py`；`governance_approval_requests/decisions` | 23.7/23.17 只扩展/接线；复用 `APPROVAL_*` | 不新造审批状态/错误码；Agent 不可审批 |
| 制品与依赖契约/状态/错误码 | `meta/core/package_registry_contract.py` + `meta/services/package_registry_service.py`；`meta/schemas/package_registry_artifacts.yaml` | 23.15/23.16 暴露服务已有能力/补投影 | 不建第二 registry 表/验签规则 |
| Agent 主体/运行/工具证据契约 | `meta/core/agent_governance_contract.py` + `meta/services/agent_governance_service.py`；`agent_*.yaml`/迁移；认证归既有 `auth_middleware.py` | 复用表/服务；身份凭证与执行网关绑定为目标缺口（§7.2#7） | 不自报身份；不另建 agent 账本 |
| Feature flag 词表/默认值/环境 token | `meta/core/release_train_contract.py`（`RELEASE_FEATURE_FLAGS`/版本兼容等） | D 只引用；新 flag 先改词表 owner | 默认关闭/fail-closed；不给 YAML 写第二份枚举 |
| Feature flag 评估优先级/分桶/定向匹配/decision 字段 | `meta/core/feature_flags.py`（现有 `resolve_release_flag_for`/`targeting_bucket`）；服务包装 `ReleaseFlagService`；表 `feature_flag_overrides`/`feature_flag_targeting_rules` + 既有迁移 | 23.13 在 `feature_flags.py` 扩展单一 `resolve_for_decision`，服务只做加载/兼容包装 | 禁止 API/服务/消费方重写优先级或另立第二 resolver |
| `plan_hash` / 计划摘要算法 | `meta/core/change_control_contract.py` + `ChangeControlService`（现有计算/校验） | §3.2 只给不变量；若并入 effect 摘要必须先改 owner | 不另定义第二算法；审批/执行绑定同一值 |
| 执行账本/安装态/种子/flag 事实 | `package_deployments`（`package_delivery_contract.py`+YAML+migration）、`seed_deployments`（`master_data_seed_contract.py`）、`extension_package_installations`（`extension_package_contract.py`）、`feature_flag_overrides`（`release_train_contract.py`）、`release_history.jsonl` | B/E 只引用账本 id/摘要；控制面不存执行结果 | 禁止双账本无关联；新表仅做引用/证据索引 |
| Schema/表/字段/索引/租户归属 | `meta/schemas/*.yaml` + `sync_schema` 生成 SQL/PG + 迁移（6 契约函数）+ `schema_generator.RUNTIME_MANAGED_TABLES` | §3/§6 只给契约建议；落码前先改 YAML/迁移/生成物 | 文档清单不是 schema 真源；不手改生成物 |
| 环境/发布/回滚/健康阈值/告警/备份 | `tools/config/deploy_topology.yaml`、`spec-ops-*`、`tools/lib/package_delivery_ops.py`、`scripts/recover_db.py`、`tools/lib/release_gate.py`（`APPROVAL_ENV_VARS`） | B/E 只复用摘要/告警/审批动作/恢复校验，不新增阈值 | 新增动作先改 `release_gate.py`+测试；不建第二审批/告警/备份体系 |
| 治理 OTel 属性/健康摘要 | `tools/lib/package_delivery_ops.py::governance_otel_attributes` + 现有告警形状 | 23.18 在 owner 上扩展属性并接真实 exporter | 不在 `governance_api`/新模块另建属性词表 |
| 迁移契约/等价性/门禁 | `meta/core/migration_policy.py`、`meta/core/migration_runner.py`、`meta/tools/metadata_gate.py`、`tools/migration_lint.py` | 所有新增表/字段遵循 L23 A 口径 | 不绕过 `migration_equivalence`/契约/基线 |
| 通用门禁 JSON/退出码/基线/台账/人工签字 | `spec-masterdata-governance-infra-2026-12-21.md` §4–§16 及对应 MGI 工具/`docs/masterdata/open-confirmations.yaml` | C 复用其契约与工具入口，不新建第二 lint/health/台账 | 新增检查先登记唯一 owner；禁止双 workflow/双基线 |
| 测试/CI/守卫入口 | `d:\filework\test.py`（唯一测试入口）、`.github/workflows/schema-check.yml`、`meta/tools/metadata_gate.py`、`rule_model_audit --strict`、`layer_acceptance.py` | §9 验收矩阵统一引用 | 禁直接 pytest；不扩白名单洗绿；不建第二 runner |

### 12.3 本次发现与修订（SSR-01..SSR-12）

| 编号 | 审视项 | 初稿问题（单一事实风险） | 已做的修订 | 实施期验证 |
|---|---|---|---|---|
| SSR-01 | 同义错误码 | 新增 `EFFECT_PLAN_MISMATCH` 与既有 `CHANGE_PLAN_MISMATCH` 重复；`EFFECT_CONCURRENT_LEASE` 与 `CHANGE_CONCURRENT_APPLY` 边界不清 | 删除 `EFFECT_PLAN_MISMATCH`，明确复用 `CHANGE_PLAN_MISMATCH`/`CHANGE_CONCURRENT_APPLY`；租约冲突改名 `EFFECT_LEASE_CONFLICT` 仅限 effect 资源租约；补错误码 owner 边界 | 契约测试断言无同义码；API/服务只引用 owner |
| SSR-02 | 状态机自造 | §4.1 列出不完整 Change 状态并新增 `compensated/partially_compensated`；Step 新增 `compensating/.../unknown` 被写成现状 | 改为引用 `change_control_contract`/`fleet_rollout_contract` 唯一 owner；明确补偿通过新 change 表达，不新增 Change 状态；新增 Step 状态标为**目标扩展**，先改 owner+测试 | grep 无第二份完整枚举；新增状态须先见 owner diff/测试 |
| SSR-03 | `ExecutionRef` 与既有摘要字段双源 | 拟新增 `execution_ref_json` 但未说明与 `artifact_sha256/package_version/plan_hash` 的主从，存在双写漂移 | §3.1 补充主从约束：`ExecutionRef` 为内容摘要唯一源、既有字段仅兼容投影并校验一致（或反之）；落库前先改 YAML+迁移 | 迁移/服务测试断言同一内容两处摘要一致；禁止无校验双写 |
| SSR-04 | `plan_hash` 第二算法 | §3.2 写得像在本文定义新 plan_hash 规则，可能与既有服务/契约算法分叉 | 明确 owner 仍为 `change_control_contract.py` + `ChangeControlService`；本文只列不变量；并入 effect 摘要须先改 owner+测试 | 现有/新增 plan_hash 正负向测试同一 owner；文档无第二实现 |
| SSR-05 | change_type/adapter kind 词表复制 | §5.2 表格直接列出一组 `effect_kind`，可能被实现成第二套 `CHANGE_TYPES` | 增加引用声明：词表 owner 为 `change_control_contract.CHANGE_TYPES`，表格仅映射；未注册 kind fail-closed | 静态扫描/adapter 注册表不另定义类型清单 |
| SSR-06 | flag 解析/decision 双实现 | 23.13 拟新增 `resolve_for_decision` 并列出字段/优先级，但未指定落点，可能在 service/API 重写一份与 `feature_flags.py` 分叉 | 明确词表/默认值归 `release_train_contract.py`，优先级/分桶/decision 字段归 `feature_flags.py`，`ReleaseFlagService` 只包装；优先级引用 owner，不另定义第二顺序 | 全仓消费方走同一 resolver；反例测试 override/env/targeting 顺序一致 |
| SSR-07 | flag 表/服务重复 | 23.12 未排除新表/新 service，可能再建 flag store | 明确复用 `feature_flag_overrides`/`feature_flag_targeting_rules` 及其 schema/服务，路由只包装 | PR 检查无新 flag 表/第二 resolver 模块 |
| SSR-08 | 质量就绪声明双入口 | 初稿建议“`meta/config/gate_readiness/*.yaml` 或 `docs/quality/readiness.yaml`”并新建 `gate_readiness.py`，存在两文件/双工具风险 | 改为落码前在 MGI §5.3 所有权矩阵登记**单一 owner**（推荐 `meta/config/gate_readiness.yaml` + 唯一校验入口；若并入既有 MGI 工具则删除另一入口）；文档只读引用 | 反例测试断言不存在第二就绪文件/命令；MGI 所有权矩阵有登记 |
| SSR-09 | AQL 决策双台账 | 23.10 写“既有台账/决策证据”未定唯一位置，可能与 MGI confirmations 双写 | 明确落码前二选一唯一既有决策台账，禁止双写；文档只引用 | 测试/脚本只读一个台账；无第二份 AQL 结论真源 |
| SSR-10 | 运维检查器重复 MGI | 23.11 新增“运营准备检查器”可能与 MGI `masterdata_*` 健康/确认工具功能重叠 | 明确复用既有 MGI/质量 ops 工具入口并扩展，不新增第二检查器；新入口必须先删旧入口 | grep/CI workflow 确认无重复命令；metadata_gate 只有单一步骤 |
| SSR-11 | OTel 属性第二份 schema | 23.18 直接列属性词表，与 `package_delivery_ops.governance_otel_attributes` 可能并行演化 | 明确属性/摘要 owner 为 `package_delivery_ops.py::governance_otel_attributes`，在其上扩展；本 spec 列表仅需求清单非 owner | 代码/测试仅一处定义属性；`rule_center_api` 与 exporter 共用 owner |
| SSR-12 | 目标/现状混写 | 初稿部分章节把目标契约写成现有能力（Agent 凭证、Step 补偿态、就绪框架等） | 追加 §0.3“目标 ≠ 现状”；既有能力/缺口在 §7 明确标注；所有新对象/字段/状态/接口标为待 owner/schema/migration 落码 | 评审时逐项对照 §7 与代码，禁止把未落码项当已验收 |

### 12.4 已确认无需修改的单一事实边界

- **既有 owner 不迁移**：包/种子/安装态/flag 账本、发布列车词表、`release_gate` 审批动作、拓扑/健康/备份/告警形状、迁移门禁、MGI 门禁工具与基线保持原所有权；本文只做契约/任务提案。
- **不新造第二真相**：`ExecutionRef`/`EffectReceipt`/`EvidenceEvent` 只做引用/证据索引，执行结果仍以既有账本为准；`PolicyDecision`/`ApprovalDecision` 仍以既有 append-only 表为准。
- **文档角色不变**：本 spec 是 B–F 整合方案与任务 SSOT；L22/分层配置/质量/MGI 各 spec 保持各自章节 SSOT，TODO 仍只保留进度/链接；研究/复审记录不成为执行真源。

### 12.5 实施期反例验证清单（未验证不得宣称完成）

1. `migration_policy`/`migration_lint`/`migration_equivalence` 相关步骤通过；新增表/字段均有 YAML + 6 契约迁移 + SQLite/PG 等价/回滚/verify；
2. 代码中不存在 `EFFECT_PLAN_MISMATCH` 等与既有错误码同义的新常量；错误码只在各自 owner 模块声明；
3. `CHANGE_STATUSES/STEP_STATUSES` 完整枚举只存在于既有 owner；新增状态（如补偿/unknown）先在 owner diff 中可见且契约测试覆盖非法迁移；
4. `ExecutionRef` 与既有摘要列的一致性测试通过，无未校验双写；
5. 全仓 flag 解析/消费方扫描：除兼容包装外均走 `feature_flags.resolve_release_flag_for` / `ReleaseFlagService.resolve_for_decision`，无第二优先级/分桶实现；未新增第二 flag 表；
6. 质量就绪声明/AQL 决策/运维检查器各只有唯一文件/入口/台账，MGI §5.3 所有权矩阵已登记；无第二 CI workflow/第二检查命令；
7. `governance_otel_attributes` 只在 `package_delivery_ops.py` 维护，真实 exporter/指标/告警/恢复演练接线测试通过；
8. 所有新 spec/文档入库后运行 `python scripts/gen_specs_index.py --check`；`rule_model_audit --strict`、`schema_lint`、`test.py` 单入口回归通过，不扩基线/白名单洗绿。

### 12.6 B–F 落码记录（2026-12-21）

- **B（S0/S1，`0387c541`/`f9183c5f`）**：`meta/core/effect_contract.py` + `EffectExecutionService`/`FleetRolloutService` 执行引用、每步真实执行与补偿/回滚闭环；`ENABLE_LEGACY_EXECUTION_PAYLOAD` 作为旧兼容开关并登记 owner 词表。
- **D/E 契约（S2，`634864d2`）**：统一 `resolve_release_flag_decision_for` + flag 管理 API/统一视图；Registry promote/revoke/dependencies/impact 路由与 `components_json` 目标键 where-used；`flag_consumer_guard` 守卫。
- **E 运营化（S3，`fd7b01f1`）**：`ApprovalService.run_expire_stale` + CLI + 告警形状、审批角色/目录校验与 `approval_progress`/`next_actions`；`governance_otel_attributes` 扩展 + `meta/core/governance_otel.py` 桥接既有 telemetry/可选真实 OTel；治理/质量新表纳入备份覆盖与恢复校验；`APPEND_ONLY_AUDIT_TABLES` 触发器 + 链式摘要 WORM 归档 CLI。
- **C 质量运营（S4，`995c88cb`）**：唯一 `meta/config/gate_readiness.yaml` + `meta/tools/gate_readiness.py`（declaration/preflight、固定退出码、fix_hint/owner/spec_ref）纳入 `metadata_gate`；供应商 `scope_map` 校验唯一入口；校准规格校验复用既有 service；AQL 复核记录落唯一待确认台账 `MDC-001` 并声明 B2 自动判定不做；runbook `docs/runbooks/quality-gate-enablement.md`。说明：本分支 `spec-masterdata-governance-infra-2026-12-21.md` 尚未入库（主工作树未跟踪），已在 `gate_readiness.yaml/single_owner` 与质量 spec §12 登记单 owner，合入 MGI 分支时同步 §5.3 表行。
- **F 触发门禁（S5，`c17b1e3e`）**：`meta/config/trigger_gates.yaml` + `meta/tools/trigger_gates.py`（`--json`/`--record`/`--fail-on-trigger`）机器可判定记录条件/查询/当前值/阈值/owner/spec_ref/最近评估/证据/决策记录；条件满足仅提示人类立项/规划，`auto_implement=false`，未触发保持登记。
- **复审缺口补齐（2026-12-21）**：`collect_package_delivery_health` 增运营事件告警 + `meta/tools/governance_ops_inspect.py`（巡检/SLO/复用 `alert_monitor.send_im` 推送）+ `ops_scheduler_v1.1.py` 注册 30m 巡检/10m 审批过期任务；`scripts/backup-scheduler.sh` 纳入每日 `governance_audit_worm --ensure-triggers --verify --archive`；`meta/tools/quality_gate_seed.py` + 模板完成 23.8/23.9 初始化种子校验/确认门禁/幂等应用；`meta/tests/e2e/test_governance_live_e2e.py` 补 L23 flag/registry/审批进度与过期/run summary live 场景；MGI §5.3 行已备好待 MGI spec 入库同步。
