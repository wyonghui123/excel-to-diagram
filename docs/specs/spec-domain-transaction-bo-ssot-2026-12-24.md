# 领域事务/业务流程级 BO 层单一事实收口规格（DTBO，v1，2026-12-24）

> 状态：**已细化，待评审实施**（v1；审视基线 main `f517a9e0`，落盘时 main `c056719a`）
> 性质：把「领域事务/业务流程级 BO 层」的单一事实缺口（状态机、冲销/转单、审批编排、确认管线、业务不变量）细化为可实施的分批规格。
> 关联：
> - [spec-tenant-bo-generalization-2026-12-24.md](spec-tenant-bo-generalization-2026-12-24.md) §12（平台级 BO 层：tenancy/identity 单一事实，已完成；本规格是它的上一层：领域事务/业务流程 BO 层）
> - [spec-transaction-governance-2026-12-21.md](spec-transaction-governance-2026-12-21.md)（TBG 治理框架：TBG-01..07、`transaction_meta_gate`、`meta/governance` 共享内核；本规格只增 DTBO-01..09，不重复 TBG）
> - [spec-doc-flow-single-fact-model-2026-11-05.md](spec-doc-flow-single-fact-model-2026-11-05.md)、[spec-state-machine-2026-11-17.md](spec-state-machine-2026-11-17.md)
> - 代码：`meta/core/transition_engine.py`、`state_machine_guard.py`、`document_lifecycle.py`、`reversal_profiles.py`、`reversal_orchestrator.py`、`doc_flow_schema.py`、`meta/services/approval_handlers.py`
> 边界：**不改业务语义/过账/库存/财务/审批策略、不改运行期事务边界、不新增业务表/DDL**；只做元数据声明收敛、统一解释器、删除重复真源、补门禁与测试。涉及 `transitions` 边集变化的对象必须逐对象经域 owner 确认（见 §8 风险）。

---

## 0. 实现契约摘要（≤50 行，执行期只读本节）

```text
0. 唯一入口与分层：
   - 静态门禁：新 CLI meta.tools.domain_tx_bo_gate，作为新步骤挂入
     meta.tools.metadata_gate.GATE_STEPS（不建第二套总门禁）；复用 meta/governance 的
     runtime/baseline/schema_index 契约与 TBG 的 issue 字段/退出码/--json/--strict/--changed-only。
   - 规则编号 DTBO-01..09（单一所有权见 §3）；TBG-01..07 归属不变。
   - 配置唯一真源：meta/config/domain_tx_bo_governance.yaml（声明/豁免，均带
     owner/reason/expires_on/approved_by/decision_ref）；历史未迁移项只进
     meta/config/domain_tx_bo_baselines.yaml（只减不增）；禁止代码内对象清单/白名单常量。
1. 状态机（DTBO-01/02/03/04）：
   - 动作级迁移唯一真源 = BO YAML 顶层 transitions；rules[type=state_transition] 降级为
     派生/展示元数据（保留 ui_hints/triggers/name），边字段必须由 transitions 机械派生，
     由 meta.tools.sync_transition_rules --check/--write 维护；口径覆盖全部对象（不限 document）。
   - 运行期唯一解释器 = transition_engine.build_state_graph；state_machine_guard、
     transition_service 及动作/UI 查询一律只消费它；删除 guard 的 rules-first 分支。
   - states 目录是状态全集/终态/展示唯一真源；声明 transitions 的对象必须有 states（或带审批的
     豁免）；status 字段枚举与 states 对齐；服务代码不得自持状态全集常量（改为
     meta.generated.state_codes 或 state_machine_loader 读取）。
2. 冲销/转单（DTBO-05/06）：
   - 冲销档位唯一真源 = schema doc_effect.reversal（在现有 from_states/to_state/idempotent_states/
     order/create_document/write_audit_fields 上补 mode/commitment/close_guard/reason_required/edges）；
     plan 分派与 execute 共用 meta.core.reversal_contract 读取器；删除 reversal_profiles.REVERSAL_PROFILES。
   - 转单规则 id/池唯一真源 = meta/config/doc_flow_rules/*.yaml；由 meta.tools.doc_flow_rule_catalog
     生成 meta/generated/doc_flow_rules.py 常量；服务层禁止字面量 rule_id；删除
     doc_flow_schema._DEFAULT_POOLS_BY_SOURCE_BO（15 份 YAML 声明已覆盖）。
3. 审批（DTBO-07）：YAML approval 为唯一对象真源；提交/撤回处理器由
   meta.core.approval_handlers_factory 按声明派生（特殊策略用 approval.withdraw_strategy 声明），
   删除 approval_handlers.py 静态单据映射与 approval_meta_loader.APPROVAL_DECISION_REGISTRY 手工表。
4. 确认管线（DTBO-08）：DocumentLifecycleService 9 步是单据确认/过账唯一编排；领域服务只保留
   hooks（validate/compute/posting_params/qty_basis/post）；迁移进度登记
   config.pipeline.pending_services，只减不增。
5. 业务不变量（DTBO-09）：新增 schema validation_guards 声明块（id/type/handler/trigger/severity/
   message）登记守卫不变量；rule_ids 扩展 kind=guard；存量 guard/interceptor 模块进基线只减不增，
   首批试点销售/采购/库存主链路。
6. 存量策略：不一次性重写 347 个状态对象/129 个守卫拦截文件；缺口冻结到基线并带 owner/expires_on，
   按 M0→M5 独立批次推进；每批 DDL 零 diff（sync_schema --check 必须绿）。
7. 反洗绿：基线/豁免/白名单全部元数据化并带审批字段；过期=ERROR、stale 在 --strict 下=ERROR；
   --base 技术校验只减不增；门禁 mutant 自测（删规则/改期望必须 FAIL）；禁止注释式绕过。
8. 兼容与回滚：每批独立 commit、可 revert；生成物（rule_catalog.json、.rule_ids_snapshot.json、
   generated 常量）随批重生；旧入口保留一期兼容 facade，下一批删除。
9. 验证：python -m meta.tools.domain_tx_bo_gate --strict；metadata_gate --steps domain_tx_bo_gate；
   transaction_meta_gate --strict；sync_schema --check --against snapshot --tracked-only；
   rule_catalog --check；python d:\filework\test.py --file <相关测试>。
```

---

## 1. 单一事实审视（main `f517a9e0` 实测，2026-12-24）

### 1.1 覆盖盘点

| 事实面 | 实测数值 | 说明 |
|---|---:|---|
| schema 对象总数 | 638 | `meta/schemas/*.yaml` 解析后 |
| 含 `status` 字段对象 | 347 | 状态字段存在但未必有状态机声明 |
| 声明顶层 `transitions` 对象 | 143 | 动作级迁移声明 |
| 声明顶层 `states` 目录对象 | 107 | 状态全集/标签/分类目录 |
| 含 `rules[type=state_transition]` | 121 个对象 / 487 条规则 | 遗留字段级规则，仍是 guard 的实际依据 |
| 同时写 `transitions` 与 `rules[state_transition]` | 122 | 双轨声明，无统一派生关系 |
| 有 status 但无任何状态声明 | 175 | 含 4 个顶层 `document:` 对象 |
| 顶层 `document:` 对象 | 121（含 status 114） | transitions 92 / states 86 / 无声明 4 |
| transitions 无 states 目录 | 68 | 无终态标注、无 from/to 目录校验 |
| 仅 states 无 transitions | 31 | 纯枚举目录型；无动作级迁移图 |
| `state_field_policies` 声明 | 72 | 字段×状态只读矩阵，已是元数据驱动 |
| schema 规则类型分布 | 487 state_transition + 10 validation + 1 constraint | 业务不变量几乎不在元数据层 |
| `action_runtime` 声明（document） | 62 | 自定义动作已声明式绑定 handler |
| 服务层 `*guard*.py` / `*interceptor*.py` | 74 / 55（`meta/services` 顶层） | 领域不变量主要实现位置 |
| `doc_flow` 规则声明目录 | 24 条（`platform_baseline.yaml`） | 规则 id 仍写死在 12 个服务/核心文件 |
| `doc_flow` 默认池表 vs YAML 声明 | 15 keys == 15 份 YAML `doc_flow.pools` | 完整重复副本 |
| 冲销声明 `doc_effect.reversal` | 17 份 schema | 与代码 `REVERSAL_PROFILES` 9 个对象并存 |
| `approval` 声明 | 31 份 schema（其中 document 28） | 执行侧仍有静态处理器映射表 |
| `DocumentLifecycleService` 接入 | 2 个服务 | 顶层 `meta/services` 13 个文件仍自建 confirm/post |

单源状态缺口明细（review 必须记录，后续批次逐项消化）：

- **双轨已分叉 5 个对象**（实测边集不一致）：
  - 仅 `transitions` 有边：`attendance_shift_swap`（`draft→pending_approval`）、`inventory_count`（`counting→approved`）、`service_request`（`approved/submitted→closed`）、`task`（`claimed/ready→done`）；
  - 仅 `rules` 有边：`process_instance`（`approved→approved_waiting/withdrawn`、`approved_waiting→failed/processing`、`draft→in_progress`、`failed→reactivated`）。
- **无状态声明 4 个 document**：`customer_credit_release_request`、`equipment_calibration`、`equipment_calibration_spec`、`fulfillment_order`。
- **冲销两源差异 8 个对象**（仅 schema `doc_effect.reversal` 有声明，不在 `REVERSAL_PROFILES`）：`delivery`、`grir_accrual_run`、`rebate_accrual`、`rebate_settlement`、`rebate_settlement_run`、`receipt_line`、`retail_returns`、`retail_transactions`。
- **状态常量独立全集**：`meta/core/work_order_status.py` 自持 `New/In Progress/Waiting/Resolved/Closed/Cancelled` 全集与终态，而 `work_order.yaml` 仅有 transitions、无 `states` 目录；至少 15 个模块以字面量定义 `*STATUS*` 常量。

### 1.2 单一事实漂移面（本规格要防的漂移面）

| 编号 | 漂移面 | 实测表现 | 防法（规则编号） |
|---|---|---|---|
| SS-DTBO-1 | 状态机双写 + 解释器口径相反 | `build_state_graph` 有 transitions 就不读 rules；`state_machine_guard._effective_rules` 有 rules 就不读 transitions（`meta/core/transition_engine.py` L837-843、`meta/core/state_machine_guard.py` L102-106）。7 个既有白名单对象与 5 个已分叉对象绕过守卫；`sales_order.yaml` L1906-1985 注释称 rules 为派生产物但实际手工复制 | DTBO-01/02 |
| SS-DTBO-2 | 状态目录/状态常量多真源 | 68 个 transitions 对象无 states；31 个 states-only；107 个 states 对象 status 字段均无枚举对齐；代码常量自持全集（`work_order_status.py`） | DTBO-03/04 |
| SS-DTBO-3 | 冲销/转单配置多处真源 | `REVERSAL_PROFILES`（9 对象）与 schema `doc_effect.reversal`（17 对象）各自被一条路径消费，注释自认「新增字段不会影响 execute 路径」；24 条规则 id 的 28 处字面量散落 12 个服务/核心文件；池默认表与 15 份 YAML 声明完全重复 | DTBO-05/06 |
| SS-DTBO-4 | 审批编排静态注册表 | `approval_handlers.py` `WITHDRAW_HANDLERS` 6 类 / `SUBMIT_HANDLERS` 8 类写死；`approval_meta_loader.APPROVAL_DECISION_REGISTRY` 17 条手工登记；新增审批单据仍需改代码 | DTBO-07 |
| SS-DTBO-5 | 业务流程实现层事实无声明身份 | 9 步确认管线仅 2 服务接入，13 个服务自写 confirm/post；业务不变量在 74+55 守卫/拦截文件（如 `sales_order.yaml` L16-32 注释式 W0-R1~R13），无规则 id/严重级/阻塞点/可解释证据 | DTBO-08/09 |

### 1.3 已存在但不足的守卫

- `meta/tests/architecture/test_state_transition_parity.py`：只校验顶层 `document:` 对象（非 document 的双轨对象如 `process_instance` 不进检查）；方向只保证 transitions ⊆ rules 覆盖 + rules 可派生；用 `LEGACY_TRANSITION_EDGE_WHITELIST`（7 个对象）常量放行分叉边，白名单无 owner/到期，且仍无法阻止 guard 与 graph 行为分歧。
- `transaction_meta_gate.py` TBG-01：仅覆盖 `semantics.category=business_document`，只委派 yaml_loader 校验声明结构，不做双轨一致/解释器一致/states 完备/代码常量检查。
- `reversal_orchestrator.py` 与 `doc_flow_reversal.py` 两套读法并存（`reversal_profiles` vs schema `doc_effect.reversal`）；`doc_flow_schema._DEFAULT_POOLS_BY_SOURCE_BO` 仍被 `doc_flow_registry` 当回落。
- `rule_catalog`/`rule_ids` 已覆盖 YAML 规则（含 `state_transition`/`validation` 等），但不覆盖服务层 guard 代码不变量，也不生成 doc_flow 规则/状态码常量。

---

## 2. 目标、非目标与边界

### 2.1 目标

1. 状态机只有一套声明（`transitions`）+ 一套解释器（`build_state_graph`）+ 一套状态目录（`states`），守卫、服务、UI 动作查询不再各自读取不同来源。
2. 冲销档位、转单规则/消耗池、审批处理器、确认管线、业务不变量都有唯一真源与可审视证据；新增对象/动作/规则只改元数据，不改多个模块。
3. 所有漂移面由 fail-closed 门禁覆盖，存量缺口进入只减不增基线；不依赖测试白名单常量。

### 2.2 非目标

- 不重写单据业务规则/过账/库存/财务/审批策略；不改变已确认运行期迁移的业务结果（`transitions` 边集变化逐对象评审，见 §8）。
- 不强制所有状态字段进入同一套复杂动作模型：纯枚举型对象允许登记 `enum_only` 豁免；`business_document` 仍按 TBG-01 要求有 transitions 或豁免。
- 不把全部 Python 守卫翻译成表达式 DSL；M5 只要求「有稳定规则身份 + 声明登记 + 可入编目/影响面」，不改变守卫执行方式。
- 不一次批量重写全部 347 对象/129 守卫文件；按批次 + 只减基线推进。
- 不新增/修改业务表 DDL、不新增业务迁移；如某步生成物导致 DDL 变化必须回退并改设计。

---

## 3. 事实分层与单一所有权矩阵

| 事实 | 唯一声明（真源） | 唯一解释器 / 读者 | 门禁规则 | 备注 |
|---|---|---|---|---|
| 动作级状态迁移 | BO YAML `transitions` | `transition_engine.build_state_graph` | DTBO-01/02 | `rules[state_transition]` 仅展示元数据 + 派生校验 |
| 状态目录/终态/标签 | BO YAML `states`（`code/category/seq`） | `state_machine_loader` / `build_state_graph` | DTBO-03 | status 枚举、UI 下拉、代码常量均由它对齐 |
| 状态常量 | 由 `states` 生成 `meta/generated/state_codes.py` | 服务/拦截器 import 或 loader 读取 | DTBO-04 | 禁止服务自持全集 |
| 字段×状态只读/必填矩阵 | BO YAML `state_field_policies` | `document_state_service` 等现有读者 | TBG/MDL 既有 | 已单源，不改 |
| 自定义业务动作 | BO YAML `action_runtime` | `action_executor`/`action_runtime` | 既有 rule_ids | 已单源，不改 |
| 冲销档位与能力 | BO YAML `doc_effect.reversal`（扩展完整档位） | `reversal_contract` → `reversal_orchestrator` / `doc_flow_reversal` | DTBO-05 | 删除 `REVERSAL_PROFILES` 字典 |
| 转单规则/池 | `meta/config/doc_flow_rules/*.yaml` + YAML `doc_flow.pools` | `doc_flow_rule_catalog` 生成常量 / `doc_flow_registry` | DTBO-06 | 删除池默认表与规则 id 字面量 |
| 审批对象与处理策略 | BO YAML `approval`（+ `action_runtime`） | `approval_meta_loader` + `approval_handlers_factory` | DTBO-07 | 静态 handler 字典清零 |
| 单据确认/过账编排 | 平台 `DocumentLifecycleService`（9 步） | 领域 service 仅提供 `LifecycleHooks` | DTBO-08 | 迁移进度只减基线 |
| 业务不变量（守卫） | BO YAML `validation_guards`（新增） | 既有 `*_guard_*.py` handler（按引用执行） | DTBO-09 | 只登记身份/元数据，不换执行器 |

分层纪律：门禁与解释器不得写对象 id 特判；对象级例外只允许出现在 `domain_tx_bo_governance.yaml` / `domain_tx_bo_baselines.yaml` 且带 `owner/reason/expires_on/approved_by/decision_ref`。所有工具复用 `meta/governance/runtime.py`、`baseline.py`、`schema_index.py` 的 issue/运行/基线能力，不复制第三套 runner。

---

## 4. 工作包（M0–M5）

### M0 状态机单真源与解释器统一（DTBO-01 / DTBO-02）

**目标**：`transitions` 成为唯一动作级迁移真源，`build_state_graph` 成为唯一解释器，消除 122 个双写对象与 7 个白名单分叉。

1. **派生工具**：新增 `meta/tools/sync_transition_rules.py`（`--check` / `--write`，支持 `--object`、`--tracked-only`）
   - 由 `transitions` 派生每个对象的 `rules[type=state_transition]` 边字段：`action_ref`（缺省 `{object}:{action}`，已有则保留并校验动词一致）、`state_field`、`from_states`、`to_state`；
   - 仅保留展示/触发字段 `name/triggers/ui_hints/id`（`id` 沿用 `{action}_{object}` 约定并通过 `rule_ids` 校验；与 `rule_ids` 快照兼容）；
   - `--check` 输出逐对象差异（missing/extra/edge_changed），不通过退出 1；`--write` 生成/更新并给出 `rule_catalog.json` 需重生的提示；
   - 缺失 transitions 但有 legacy rules 的对象：`--check` 报 `DTBO-01 legacy_rules_only`，由域 owner 选择「补 transitions」或登记基线（迁移期只读兜底保留在 `build_state_graph`，但不再作为 guard 入口）。
2. **解释器统一**：`meta/core/state_machine_guard.py`
   - `_effective_rules` 改为只经 `state_machine_loader.get_state_machine/get_state_graph` 取边（graph 内部已含 legacy rules 回落）；删除 `_state_rules` 优先分支；
   - `transition_engine.build_state_graph` 保持 transitions 优先；对 `state_field != document.state_field` 的 legacy 字段规则回落逻辑不变；
   - `meta/core/transition_service.py` 仅消费 `build_state_graph` 输出（核对现有调用，无需新增入口）。
3. **存量分叉清理**（逐对象决策，记录在 spec §9 实施记录）：
   - 7 个 `LEGACY_TRANSITION_EDGE_WHITELIST` 对象（`attendance_shift_swap`、`inventory_count`、`purchase_contract`、`purchase_order`、`sales_contract`、`service_request`、`task`）+ `process_instance`：确认边集归属（保留 transitions / 同步到 rules / 删除非法边）；保留 edges 时需确认 guard 启用后不破坏既有服务测试（专用动作路径）；
   - 删除 `LEGACY_TRANSITION_EDGE_WHITELIST` 常量与 `test_state_transition_parity.py` 中的 document-only 限定；改由 `domain_tx_bo_gate` DTBO-01 全对象校验，迁移期例外迁入 `domain_tx_bo_governance.yaml state_machine.legacy_edge_exemptions`（初始仅允许已评审对象，`expires_on` 必填）。
4. **测试**：
   - 新增 `meta/tests/declaration/test_state_machine_single_source.py`：① 全对象派生一致；② guard 与 graph 边集相等（含 whitelisted 对象修复后）；③ guard 不再读 `rules` 优先（构造双轨冲突 fixture，断言 guard 行为跟随 transitions）；④ `sync_transition_rules --check` 零差异；
   - 既有 `test_state_transition_parity.py` 改造为薄 façade 或合并；`meta/tests/declaration/test_transition_declarations.py`、`meta/tests/declaration/test_service_transition_parity.py` 保持绿（`rebate_contract`/`task_group` 服务内 TRANSITIONS 继续作为只读镜像测试）。

**验收**：`domain_tx_bo_gate --check DTBO-01,DTBO-02 --strict` 退出 0；`legacy_edge_exemptions` 为空或仅带审批字段的存量条目；双轨分叉对象 0；DDL 零 diff。

### M1 状态目录与状态常量单源（DTBO-03 / DTBO-04）

**目标**：`states` 目录补齐并成为状态全集唯一真源；代码状态常量不再独立定义全集。

1. **states 目录补齐（68 个 transitions 无 states 对象）**：
   - 新增 `meta/tools/sync_state_catalog.py --check/--write`：以 transitions/rules 的 from/to 并集为候选、`status` 字段默认值/枚举（如有）为补充，生成 `states` 条目草案（`code/category`，`terminal` 由出边为空推导并须人工确认 `seq`/`label`）；
   - `--write` 仅写缺失目录对象（不覆盖已有手工元数据）；`--check` 报缺目录/状态码不一致；
   - `work_order` 等 7 个代码自持全集对象先由手工/生成目录落 YAML（`New/In Progress/Waiting/Resolved/Closed/Cancelled` + terminal `Closed/Cancelled`），再切代码常量（见第 3 点）。
2. **states-only（31 个）与无声明（4 个 document）处置**：
   - 纯枚举目录型对象（非 `business_document`）允许登记 `state_machine.enum_only_exemptions`（带 owner/reason/expires_on/approved_by/decision_ref）；
   - `business_document` 类别仍按 TBG-01 要求有 transitions 或 `status_only_exemptions`；
   - 4 个无声明 document：由域 owner 补 transitions/states，或登记豁免（需评审）。
3. **状态码一致与代码常量收敛（DTBO-03/04）**：
   - `states` 的 code 集合与 `status` 字段枚举（若声明）必须相等；声明 transitions 的对象所有 from/to 必须落在 states（现有 `build_state_graph` 校验保留并全对象覆盖）；
   - 新增生成物 `meta/generated/state_codes.py`（由 `sync_state_catalog --write-codes` 生成，导出 `STATE_CODES` / `TERMINAL_STATES` per object，或 `state_machine_loader.states_of(object_id)`）；
   - 至少先将 `work_order_status.py` 与 `work_order.yaml` 对齐；其余 14+ 模块登记 `state_machine.code_const_allowlist`（只减不增，每项 owner/expires_on），禁止新增独立状态常量模块（DTBO-04 扫描 `meta/core,meta/services` 中 `*STATES* = (` 模式，新增未登记即失败）。
4. **测试**：`meta/tests/declaration/test_state_catalog_and_codes.py`（目录完备、terminal 标注、枚举一致、生成常量与 YAML 同步、work_order 常量=states）；`domain_tx_bo_gate` DTBO-03/04；既有 `test_state_transition_parity` 的 states 校验保持绿。

**验收**：transitions 无 states 对象 68→0（或全部带豁免）；states-only/无声明均有 transitions 或豁免；`state_codes` 与 YAML 零漂移；DDL 零 diff。

### M2 冲销与转单配置单源（DTBO-05 / DTBO-06）

**目标**：冲销档位只有 schema `doc_effect.reversal` 一份；转单规则 id 与消耗池由目录生成，服务不再写死。

1. **冲销档位收口（DTBO-05）**：
   - 扩展 schema `doc_effect.reversal` 字段（与现有 17 份对象兼容，新增字段可选）：`mode`（`red_reverse|red_ink|counter`）、`commitment`（`no_revert|release_remaining`）、`close_guard`（bool）、`reason_required`（bool）、`edges`（`[{rule_id, source_bo}]`）；现 `reversal_profiles.REVERSAL_PROFILES` 9 个对象的属性逐项迁入对应 schema（`receipt/shipment/transfer_shipment/transfer_order/inventory_count/inventory_adjustment/inventory_issue/customer_invoice/vendor_invoice`）；其余 8 个 schema-only 对象（`delivery/grir_accrual_run/rebate_*/receipt_line/retail_returns/retail_transactions`）核对是否需补档位字段或登记「仅 orchestrator 路径」；
   - 新增唯一读取器 `meta/core/reversal_contract.py`：`get_profile(object_id)` 从 schema 声明构造与现 `REVERSAL_PROFILES[obj]` 同形的 dict；`get_all_profiles()` 供审视/测试；
   - `meta/core/reversal_profiles.py` 降级为枚举常量与兼容 facade（`REVERSAL_PROFILES` 如保留仅作为 `get_all_profiles()` 的惰性视图，禁止独立字面量）；`reversal_orchestrator.py` 的 `reverse_document`/`reverse_document_edges` 与 `execute` 都改读 `reversal_contract`；
   - schema 校验：`doc_effect.reversal` 的 `mode`/`from_states`/`to_state`/`idempotent_states` 组合必须自洽（`mode=counter` 时 `to_state` 不在原对象终态集合的语义由声明/测试锁定，不新增业务规则）；
   - 测试：`meta/tests/core/test_reversal_profiles.py` 改为校验 schema 声明 vs 参考快照（与旧 dict 逐对象等价）；`meta/tests/service/doc_flow/test_doc_flow_reversal_all.py`、`meta/tests/service/doc_flow/test_doc_flow_rule_metadata_guard.py` 保持行为等价。
2. **转单规则 id/池单源（DTBO-06）**：
   - 新增 `meta/tools/doc_flow_rule_catalog.py`（或扩展既有 `doc_flow_rule_seed.py` 的子命令，不新建第二套目录读取器，复用 `doc_conversion_contract.load_declared_rule_catalog`）：`--check` 校验 `meta/config/doc_flow_rules/*.yaml` 与生成物一致；`--write` 生成 `meta/generated/doc_flow_rules.py`，导出每个规则的 `RULE_ID_*` 常量 + `RULE_IDS` + `get_rule(rule_id)`；
   - 服务/核心层清零字面量 rule_id（12 文件 28 处：`shipment_service.py`、`transfer_order_service.py`、`inventory_issue_service.py`、`freight_order_service.py`、`transfer_order_from_allocation.py`、`sales_contract_guard_service.py`、`purchase_contract_guard_service.py`、`sales_order_guard_interceptor.py`、`purchase_contract_guard_interceptor.py`、`doc_flow_schema.py`、`doc_flow_reconcile.py`、`reversal_profiles.py`），改为 import 生成常量或 `get_rule_id(rule_id)` 校验存在；`map_hook` 等 schema 内 rule_id 引用由校验器保证存在于目录；
   - 删除 `doc_flow_schema._DEFAULT_POOLS_BY_SOURCE_BO`（15 个来源已在 15 份 YAML 声明，`doc_flow_registry.get_pools()` 未声明即返回空并 fail-closed）：同步更新 `doc_flow_registry.py` docstring/回落逻辑与 `test_doc_flow_registry_all.py`、`test_doc_flow.py` 等对默认池的断言（如存在）；
   - 门禁 DTBO-06：扫描 `meta/services`, `meta/core`（排除 `doc_flow_rule_store`/`doc_flow_registry` 等读取层）中的 rule_id 字面量与 `_DEFAULT_POOLS_BY_SOURCE_BO`；任何字面量/默认表命中即 ERROR。

**验收**：`REVERSAL_PROFILES` 字典字面量消失（引用全部经 `reversal_contract`）；17 对象冲销声明自洽；doc_flow 规则常量生成物 `--check` 零差异；字面量扫描 28→0；`doc_flow_schema` 无默认池表；现有 doc_flow/reversal 测试全绿；DDL 零 diff。

### M3 审批编排元数据派生（DTBO-07）

**目标**：YAML `approval` 为唯一对象真源，提交/撤回处理器不再靠 `approval_handlers.py` 静态映射表。

1. **声明扩展**（向后兼容，全部可选）：
   ```yaml
   approval:
     ... # 现有 table/amount_fields/title_prefix/title_field/id_key/app_id/decision_actions
     submit:
       action: submit            # 缺省：存在 action_runtime submit 动作时调用；否则 crud_update status=submitted
     withdraw:
       strategy: status_revert   # 缺省 status_revert（submitted → draft）；特殊单据声明 transfer_order
       target: draft
   ```
   - 若沿用对象当前实际行为（`purchase_order`/`sales_order` 为 `crud_update status=submitted`、`customer_invoice`/`vendor_invoice`/`transfer_order` 走 `submit` 动作、`transfer_order` 撤回走专用处理器），由派生器按「对象 transitions/action_runtime 是否声明 submit 动作」自动判定缺省策略，只有偏离缺省者需显式声明（`transfer_order.withdraw.strategy`）；
2. **派生器**：新增 `meta/core/approval_handlers_factory.py`（可放 `approval_meta_loader` 内，不新建第二真源）：`build_handlers(object_id)` 读取 `approval_meta_loader` + `action_runtime`/`transitions` 派生 `submit/withdraw` callable；
   - `meta/services/approval_handlers.py` 改为薄兼容层：`WITHDRAW_HANDLERS`/`SUBMIT_HANDLERS` 由 `build_handlers` 惰性构建（`__getattr__`/重新导出函数），不再有 6/8 条对象字面量；`approval_flow` 的调用入口不变；
   - `APPROVAL_DECISION_REGISTRY` 17 条迁为 YAML `approval.exemption: {decision, reason}` 或 `meta/config/domain_tx_bo_governance.yaml approval.decision_exemptions`（带卫生字段）；`test_domain_rule_config_guards.py` B13 守卫改为读元数据；`approval_meta_loader` 保留只读访问器。
3. **门禁 DTBO-07**：所有声明顶层 `approval` 的对象必须能由派生器解析出 submit + withdraw（或显式 `exemption`）；配置里不得出现对象级静态 handler 映射；`approval_meta_loader` 中不得保留硬编码 OBJECT→decision 字典。
4. **测试**：`meta/tests/core/test_approval_flow.py`、`meta/tests/service/approval/test_approval_flow_all.py`、`meta/tests/declaration/test_declaration_gate_approval.py` 保持绿；新增 `meta/tests/declaration/test_approval_handlers_factory.py`：31 个 approval 对象全部可派生、与迁移前 6/8 行为逐对象等价（含 submit_via_bo / withdraw 幂等）。

**验收**：`approval_handlers.py` 无对象字面量映射；31 个 approval 对象解析通过；行为等价测试全绿；DDL 零 diff。

### M4 单据确认管线统一（DTBO-08）

**目标**：`DocumentLifecycleService` 9 步管线成为单据确认/过账唯一编排；领域服务只保留 hooks。

1. **迁移清单从扫描派生**：`meta/tools/domain_tx_bo_gate.py` 扫描 `meta/services/*_service.py` 中自建 `confirm/post_document/post` 入口（当前 13 个顶层文件），把「已接入 lifecycle」与「待迁移」写入报告；待迁移清单登记 `domain_tx_bo_governance.yaml pipeline.pending_services`（含 owner/批次/expires_on/approved_by/decision_ref），只减不增。
2. **迁移模式**（每个服务独立提交，先测试锁定后替换）：
   - 领域 `confirm()` 保留对外签名，内部改为 `DocumentLifecycleService(ds).confirm(object_type, id, hooks=LifecycleHooks(...), actor=...)`；`post` 钩子承载当前域内过账原语调用，事务由 lifecycle 托管；
   - 删除服务内重复的「加载→校验→守卫→计算→过账→迁移→写边→快照→审计」顺序代码与重复错误映射；失败码沿用现有 `LifecycleResult` 契约；
   - 不在 `DocumentLifecycleService` 中加对象 id 分支：缺能力（如特定边规则/数量口径）通过 `LifecycleHooks` 或元数据（`doc_effect`/`action_runtime`）表达。
3. **首批迁移**：`inventory_adjustment_service`、`inventory_count_service`、`inventory_posting_service`、`transfer_shipment_service`、`retail_transaction_service`、`asset_task_service`、`grir_accrual_service`、`rebate_accrual_service`、`rebate_settlement_service`、`rebate_settlement_run_service`、`transport_appointment_service`（逐批按测试通过数为准）；已接入的 `customer_consignment_service` / `consignment_consumption_service` 保持。
4. **门禁 DTBO-08**：新增/存在自建 confirm/post 管线未在 `pending_services` 且未接入 lifecycle → ERROR；已迁移对象不得回退；`pending_services` 条目过期=ERROR。
5. **测试**：每迁移一个服务，其现有域测试全绿 + lifecycle 步序/失败断点断言（`meta/tests/service/document/test_document_lifecycle_all.py` 增补参数化钩子用例）；事务一致性测试（失败回滚不留边/状态）。

**验收**：`pending_services` 逐批清零后为 `[]`；`DocumentLifecycleService` 覆盖全部单据确认入口；既有单据域测试全绿；DDL 零 diff。

### M5 业务不变量规则登记（DTBO-09）

**目标**：把单据守卫/拦截器中的领域不变量纳入统一可审视的身份与目录，不改变其执行方式。

1. **声明契约**：BO YAML 新增顶层 `validation_guards` 声明块（与 `rules` 并行；**只登记身份/元数据，执行仍由现有 guard/interceptor 代码完成**）：
   ```yaml
   validation_guards:
     - id: w0_r2_qty_positive          # 生成全局规则 ID：<object>:guard:<id>
       type: guard_rule
       handler: meta.services.sales_order_guard_service:validate_line_qty
       trigger: [before_create, before_update]
       severity: error
       message: "行数量必须大于 0"
   ```
   - 允许 `handler` 指向现有服务函数或拦截器方法；不要求把逻辑改写成表达式；
   - `rule_ids` 扩展受控 `RULE_KINDS` 增加 `guard`（ID = `<object>:guard:<slug>`），纳入 `.rule_ids_snapshot.json` 与 `rule_catalog.json`；`rule_catalog` 生成器增加 guard 条目（含 `tests` / `consumers` 影响面）。
2. **存量治理（只减不增）**：
   - `domain_tx_bo_gate` DTBO-09 扫描 `meta/services/*guard*.py`、`*interceptor*.py`：模块级规则表/`*_RULE` 常量必须能映射到 `validation_guards` 条目或登记在 `domain_tx_bo_governance.yaml guards.modules_baseline`（含 owner/reason/expires_on/approved_by/decision_ref）；
   - 首批试点（核心链路，优先 `core_flows`：order_to_cash / procurement_to_pay）：
     - `sales_order_guard_service`（W0-R1~R13 从 `sales_order.yaml` 注释迁为 `validation_guards` 条目，注释保留简要索引）；
     - `purchase_order_guard_service`、`inventory_adjustment/count/issue` 守卫；
   - 其余模块由各域 owner 逐批登记；`modules_baseline` 只减不增。
3. **门禁 mutant**：删除任一已登记 `validation_guards` 条目的 handler 引用/映射 → DTBO-09 必须 FAIL；新增未登记 guard 模块/规则常量 → FAIL（或要求同时登记基线，基线新增/扩大由 `--base` 技术校验拒绝）。
4. **测试**：`meta/tests/architecture/test_domain_rule_id_guards.py` 增 guard kind 覆盖；新增 `meta/tests/declaration/test_validation_guards_registry.py`（YAML 声明 ↔ handler 可解析 ↔ rule_catalog 同步）；`test_rule_governance_guards.py` 编目重放保持绿。

**验收**：`validation_guards` 编目进入 `rule_catalog.json` 且 `--check` 绿；试点主链路 guard 不变量完成登记；`modules_baseline` 条目数量只降不升；无执行语义变化（既有域测试全绿）。

---

## 5. 统一门禁与配置

### 5.1 门禁工具 `meta/tools/domain_tx_bo_gate.py`

- 挂载：加入 `meta/tools/metadata_gate.py` 的 `GATE_STEPS`（步骤名 `domain_tx_bo_gate`，命令 `python -m meta.tools.domain_tx_bo_gate --strict`）；pre-commit / CI 复用同一入口，不新建 workflow。
- CLI：`python -m meta.tools.domain_tx_bo_gate [--root .] [--check DTBO-01,...] [--strict] [--json [out.json|-]] [--base <ref>] [--changed-only] [--emit-baseline]`；退出码 `0/1/2` 与 TBG 一致。
- 复用：`meta.governance.runtime`（issue 结构、退出码）、`meta.governance.baseline`（基线校验/只减不增/stale）、`meta.governance.schema_index`（读取全部 schema）；不复制 runner。
- Issue 字段沿用 TBG 统一结构：`rule_id/severity/status/object/field/file/line/message/fix_hint/owner/expires_on/baseline_hit/check_id/baseline_key`。

### 5.2 规则所有权矩阵（DTBO-01..09）

| 规则 | 检查内容 | 数据来源 | 归属 |
|---|---|---|---|
| DTBO-01 | 全对象 `rules[state_transition]` 边派生自 `transitions`，双轨零分叉；legacy rules-only 对象必须登记 | schema YAML | M0 |
| DTBO-02 | `state_machine_guard` 解释边集 == `build_state_graph` 边集；禁止 rules-first 分支 | 代码结构扫描 + 单测 | M0 |
| DTBO-03 | 声明 transitions 必须有 states（或豁免）；from/to 落 states；terminal 标注；status 枚举一致 | schema YAML | M1 |
| DTBO-04 | 禁止服务自持状态全集常量；`state_codes` 生成物与 states 同步；allowlist 只减 | 代码扫描 + 生成物 | M1 |
| DTBO-05 | 冲销档位只来自 schema `doc_effect.reversal`；`REVERSAL_PROFILES` 无独立字面量；两路径共用 reader | schema + 代码扫描 | M2 |
| DTBO-06 | 无硬编码 doc_flow rule_id；无 `_DEFAULT_POOLS_BY_SOURCE_BO`；生成常量与目录一致 | 代码扫描 + 生成物 | M2 |
| DTBO-07 | approval 全部可由元数据派生 submit/withdraw；无静态对象映射；豁免元数据化 | schema + 代码扫描 | M3 |
| DTBO-08 | 自建 confirm/post 管线必须登记 pending 或已迁 lifecycle；只减不增 | 代码扫描 + config | M4 |
| DTBO-09 | validation_guards 登记与编目同步；guard/interceptor 模块进基线或登记；只减不增 | schema + config + 编目 | M5 |

### 5.3 配置真源

`meta/config/domain_tx_bo_governance.yaml`（声明，全部条目必填 `owner/reason/expires_on/approved_by/decision_ref`）：

```yaml
version: 1
state_machine:
  enum_only_exemptions: []        # 纯枚举目录、无动作级迁移的对象
  no_declaration_exemptions: []   # 含 status 但无状态声明的对象（business_document 须先过 TBG-01）
  legacy_edge_exemptions: []      # 迁移期双轨分叉白名单（M0 清零）
  code_const_allowlist: []        # 服务自持状态常量模块（M1 起只减）
reversal:
  orchestrator_only: []           # 仅执行 orchestrator 路径、无档位分派的声明对象
approval:
  decision_exemptions: []         # 原 APPROVAL_DECISION_REGISTRY 元数据化
pipeline:
  pending_services: []            # 待迁入 DocumentLifecycleService 的服务（M4 逐批清）
guards:
  modules_baseline: []            # 尚未登记 validation_guards 的 guard/interceptor 模块（M5 只减）
```

- 历史存量缺口统一放 `meta/config/domain_tx_bo_baselines.yaml`（键 `rule_id|object|field`，`--emit-baseline` 仅输出草稿到 stdout，人工补审批后合入；`--base` 校验禁止新增/扩大）。
- 不允许在测试文件中以 Python 常量白名单（如 `LEGACY_TRANSITION_EDGE_WHITELIST`）替代上述配置；测试只保留 fixture 用的合成数据表。

---

## 6. 批次交付顺序与回滚

| 批次 | 交付内容 | 独立可合入条件 | 回滚 |
|---|---|---|---|
| M0 | `sync_transition_rules` + guard 统一解释器 + 分叉修复 + 双轨门禁 | 全对象边一致；guard/graph 行为等价测试；既有 state/transition 测试绿；DDL 零 diff | revert 本批 commit；`rule_catalog.json` 随批重生 |
| M1 | states 目录补齐 + 状态常量生成器 + 4 无声明对象处置 | DTBO-03/04 通过；枚举/常量一致性测试；无 DDL 变化 | revert；若已生成 `state_codes.py` 一并回退 |
| M2 | `doc_effect.reversal` 档位扩展 + `reversal_contract` + doc_flow 常量生成 | DTBO-05/06 通过；reversal/doc_flow 测试等价；字面量清零 | revert；schema 字段为可选增量，无迁移 |
| M3 | `approval` 派生器 + 静态 handler 字典移除 + 决策豁免元数据化 | DTBO-07 通过；31 对象行为等价 | revert；旧 `approval_handlers` 兼容层随批恢复 |
| M4 | 逐服务迁入 `DocumentLifecycleService` + pending 台账 | 每服务独立 commit；域测试绿；台账只减 | 按服务 revert，不跨批回滚 |
| M5 | `validation_guards` 声明块 + 编目/影响面 + 试点守卫登记 | DTBO-09 通过；试点链路测试绿；基线只减 | revert；编目/快照随批重生 |

批次纪律：每批在独立 worktree 完成（`agent/dtbo-mN`），fast-forward 合入 main 前必须跑 §7.2 全量门禁；每批合入后清理 worktree/分支；不把两批合并为一个提交。

---

## 7. 测试矩阵与验收

### 7.1 新增/受影响测试

| 测试文件 | 覆盖 | 批次 |
|---|---|---|
| `meta/tests/declaration/test_state_machine_single_source.py`（新） | DTBO-01/02：派生一致、guard==graph、双轨冲突 fixture | M0 |
| `meta/tests/architecture/test_state_transition_parity.py`（改） | 去白名单/去 document 限定，委托统一检查 | M0 |
| `meta/tests/declaration/test_state_catalog_and_codes.py`（新） | DTBO-03/04：目录完备/terminal/枚举/生成常量 | M1 |
| `meta/tests/core/test_reversal_profiles.py`（改） | 档位 schema 单源与等价快照 | M2 |
| `meta/tests/declaration/test_doc_flow_rules_catalog.py`（新） | 生成常量/无字面量/无默认池表 | M2 |
| `meta/tests/declaration/test_approval_handlers_factory.py`（新） | 31 对象派生、行为等价、无静态映射 | M3 |
| `meta/tests/service/document/test_document_lifecycle_all.py`（改） | 每迁移服务步序/失败断点/事务回滚 | M4 |
| `meta/tests/declaration/test_validation_guards_registry.py`（新） | 声明↔handler↔编目同步；mutant | M5 |
| 既有回归 | `test_transition_declarations.py`、`test_domain_rule_config_guards.py`、`test_rule_governance_guards.py`、`test_domain_rule_id_guards.py`、`test_reversal_profiles.py`、`test_approval_flow.py`、`test_approval_flow_all.py`、`test_doc_flow_*.py`、各单据域测试 | M0–M5 |

测试唯一入口：`python d:\filework\test.py --file <path>`（禁 pytest）；worktree 中先设 `$env:TEST_PROJECT_ROOT=<worktree>`。

### 7.2 全量验收命令（每批合入前必跑）

```text
python -m meta.tools.domain_tx_bo_gate --strict
python -m meta.tools.metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract
python -m meta.tools.transaction_meta_gate --strict
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python -m meta.tools.rule_catalog --check
python -m meta.tools.masterdata_lint --rule MDL-05,MDL-06,MDL-07
python d:\filework\test.py --file meta/tests/declaration/test_state_machine_single_source.py,...
```

### 7.3 验收指标（spec 级）

- M0：双轨分叉对象 0；`legacy_edge_exemptions` 空；guard 与 graph 对同一对象边集 100% 相等；`test_state_transition_parity.py` 不含对象白名单常量。
- M1：transitions 无 states 对象 68→0（或全部带审批豁免）；states-only/无声明对象全部有 transitions 或豁免；`state_codes` 生成物 `--check` 零差异；新增状态常量模块 0。
- M2：`REVERSAL_PROFILES` 不再有独立字典字面量；17 个 `doc_effect.reversal` 声明自洽；doc_flow rule_id 字面量 28→0；`_DEFAULT_POOLS_BY_SOURCE_BO` 删除；24 条规则常量生成物与目录一致。
- M3：`approval_handlers.py` 静态映射 0；31 个 approval 对象可派生或显式豁免；`APPROVAL_DECISION_REGISTRY` 硬编码字典移除/元数据化。
- M4：`pipeline.pending_services` 逐批递减到 `[]`；全部确认入口走 `DocumentLifecycleService`，无自建 9 步流程。
- M5：试点主链路 `validation_guards` 入编目并通过重放；`guards.modules_baseline` 条目只减不增；门禁 mutant（删条目/加未登记模块）均 FAIL。
- 全程：`sync_schema --check --against snapshot --tracked-only` 绿（DDL 零 diff）；`rule_catalog --check` 绿；无新增业务迁移脚本。

---

## 8. 风险与规避

| 风险 | 影响 | 规避 |
|---|---|---|
| 统一解释器后，原有 7 个白名单边（及 process_instance 规则边）在通用 PUT 路径被显式拦截或放行 | 可能改变个别动作路径的可用性 | 逐对象评审并在 M0 分对象提交/测试：确认边归属（保留则同步双方，删除则删除 transitions 边）；专用服务路径回归；不改变过账/库存事实 |
| `rules[state_transition]` 仍被 UI/权限/编目消费（`ui_hints`、`action_ref`、`triggers`） | 直接删除导致按钮/权限丢失 | 采用派生工具保留展示字段；`rule_ids`/`rule_catalog` 随批重生；删除仅限边字段重复值 |
| 状态目录/常量生成物与 YAML 漂移（缓存/生成器未跑） | gate 假失败或运行期状态不符 | 生成物纳入 pre-commit `--check`；沿用 `yaml_loader` 目录缓存失效依赖（见 `18879777`） |
| 冲销档位从 Python 迁 YAML 时字段语义差异（尤其 `edges`/`close_guard`） | 冲销模式或承诺量释放行为变化 | 先构造「旧 dict = 新 schema 派生」逐对象等价测试再替换；orchestrator 两路径共用 reader 后用 `test_doc_flow_reversal_all.py` + 域测试锁行为 |
| 审批派生器覆盖 31 个对象时特殊策略（transfer_order 正交审批状态、无 approval_status 的发票） | 撤回/提交行为回退 | 以旧行为为基线写逐对象契约测试（幂等、状态回退、回读校验）后再删静态表 |
| M4 迁移改动事务边界/审计时机 | 确认失败回滚不一致 | 每服务一提交 + 等价测试 + 失败断点断言；`DocumentLifecycleService` 保管事务；必要时保留服务原入口 facade |
| `validation_guards` 变成新形式主义（只登记不消费） | 伪 SSOT | 强制 handler 可解析 + 编目/影响面同步 + mutant 自测；不接受空声明过门禁 |
| 基线膨胀洗绿 | 门禁失效 | 复用 TBG 基线卫生（owner/approver/expires_on/stale/--base 只减不增）；禁止测试内白名单常量 |

---

## 9. 实施前待确认（默认值可直接采用）

| # | 待确认 | 默认裁定 |
|---|---|---|
| 1 | `rules[state_transition]` 去留 | 保留展示字段（`ui_hints/triggers/name/id`），边字段由 `transitions` 机械派生；不再手改 |
| 2 | `states` 补齐时终态推导 | 由出边为空推导候选，需域 owner 确认；`seq/label` 保留 YAML 手工维护 |
| 3 | 纯枚举对象（31 个 states-only）是否必须有 transitions | 非 `business_document` 允许 `enum_only_exemptions`；`business_document` 必须有 transitions 或 TBG 豁免 |
| 4 | 冲销档位落点 | 扩展 `doc_effect.reversal`（不新增顶层 reversal 块）；删除 `REVERSAL_PROFILES` 字典 |
| 5 | 转单规则常量形态 | 生成 `meta/generated/doc_flow_rules.py`（常量 + `get_rule`）；服务 import 常量，模块导入时校验存在 |
| 6 | 审批特殊策略表达 | `approval.withdraw.strategy` 枚举 + `approval_handlers_factory` 内策略分支；禁止按对象 id 分支 |
| 7 | 业务不变量声明位置 | 对象 YAML `validation_guards`；`rule_ids` 增加 kind=`guard`；存量模块进 config 基线 |
| 8 | 门禁归属 | 新工具 `domain_tx_bo_gate` 挂入 `metadata_gate`；不扩 TBG-01..07 语义，不重复跑已有 TBG 规则 |

---

## 10. 实施记录

| 批次 | 状态 | commit | 验证结果 |
|---|---|---|---|
| M0 状态机单源与解释器统一 | 待实施 | — | — |
| M1 状态目录与状态常量单源 | 待实施 | — | — |
| M2 冲销与转单配置单源 | 待实施 | — | — |
| M3 审批编排元数据派生 | 待实施 | — | — |
| M4 单据确认管线统一 | 待实施 | — | — |
| M5 业务不变量规则登记 | 待实施 | — | — |

