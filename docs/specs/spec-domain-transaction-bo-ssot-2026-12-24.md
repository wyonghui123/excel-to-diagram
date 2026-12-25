# 领域事务/业务流程级 BO 层单一事实收口规格（DTBO，v1，2026-12-24）

> 状态：**已细化，待评审实施**（v2；审视基线 main `f517a9e0`，v2 增补基线 main `f784b272`）
> 性质：把「领域事务/业务流程级 BO 层」的单一事实缺口（状态机、状态×字段策略、冲销/转单、审批编排、确认管线、业务不变量、校验内核）细化为可实施的分批规格。
> v2 变更：新增漂移面 SS-DTBO-6/7/8 与规则 DTBO-10/11/12、工作包 M6、§11 单一事实×元数据模型驱动审视矩阵、§12 文件级实施契约。
> 关联：
> - [spec-tenant-bo-generalization-2026-12-24.md](spec-tenant-bo-generalization-2026-12-24.md) §12（平台级 BO 层：tenancy/identity 单一事实，已完成；本规格是它的上一层：领域事务/业务流程 BO 层）
> - [spec-transaction-governance-2026-12-21.md](spec-transaction-governance-2026-12-21.md)（TBG 治理框架：TBG-01..07、`transaction_meta_gate`、`meta/governance` 共享内核；本规格只增 DTBO-01..12，不重复 TBG）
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
   - 规则编号 DTBO-01..12（单一所有权见 §3/§5.2）；TBG-01..07 归属不变。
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
5b. 状态×字段策略（DTBO-10）：field_policy_model.NormalizedFieldPolicy 为唯一归一模型、
   FieldPolicyEngine 为唯一求值内核；field_write_guard 删除私有 _state_matches/直读 YAML 并委托
   内核（含 freeze_all_except/except 语义）；state_field_policies/field_policies/field_freezes 允许
   并存但重叠对象须通过交叉一致性（同字段同状态不得既 readonly 又 editable/except），歧义显式修正
   或 override；新声明统一列表形态（id/fields/when/effect）。
5c. 确认骨架（DTBO-11）：DocumentLifecycleService 为唯一 9 步编排；document_confirmation.Confirmation
   降级为委托 facade（其 2 个调用方迁移后删除）；禁止第三套骨架。
5d. 校验内核（DTBO-12）：单一内核 meta.core.state_machine_contract（validate/derive/build）供
   yaml_loader、declaration_schema、transition_engine、platform_check、transaction_meta_gate、
   rule_ids、domain_tx_bo_gate 共同委派；禁止各自重写集合比较/派生/终态判断。
6. 存量策略：不一次性重写 347 个状态对象/129 个守卫拦截文件；缺口冻结到基线并带 owner/expires_on，
   按 M0→M6 独立批次推进；每批 DDL 零 diff（sync_schema --check 必须绿）。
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
| `state_field_policies` / `field_policies` / `field_freezes` | 72 / 46 / 8 份 schema | 三套状态×字段声明并存；重叠对象：fp+ff 4、sfp+fp 3、sfp+ff 2（`sales_order` 三套全有）；`field_policies` 有映射/列表两形态（`field_policy_model` 归一） |
| 确认骨架实现 | `DocumentLifecycleService` 2 服务 / `document_confirmation.Confirmation` 2 服务 | 两套并行平台编排骨架（`inventory_adjustment_service`、`consignment_settlement_service` 用 Confirmation）；其余 13 自建 |
| 状态机校验/派生实现点 | ≥6 处 | `yaml_loader._validate_state_declarations`、`declaration_schema`、`transition_engine.build_state_graph`、`platform_check` `_missing_edges`/`_state_transition_rules`、`transaction_meta_gate._delegated_tbg01_issues`、`rule_ids` action_ref 校验各自部分重写 |

单源状态缺口明细（review 必须记录，后续批次逐项消化）：

- **双轨已分叉 5 个对象**（实测边集不一致）：
  - 仅 `transitions` 有边：`attendance_shift_swap`（`draft→pending_approval`）、`inventory_count`（`counting→approved`）、`service_request`（`approved/submitted→closed`）、`task`（`claimed/ready→done`）；
  - 仅 `rules` 有边：`process_instance`（`approved→approved_waiting/withdrawn`、`approved_waiting→failed/processing`、`draft→in_progress`、`failed→reactivated`）。
- **无状态声明 4 个 document**：`customer_credit_release_request`、`equipment_calibration`、`equipment_calibration_spec`、`fulfillment_order`。
- **冲销两源差异 8 个对象**（仅 schema `doc_effect.reversal` 有声明，不在 `REVERSAL_PROFILES`）：`delivery`、`grir_accrual_run`、`rebate_accrual`、`rebate_settlement`、`rebate_settlement_run`、`receipt_line`、`retail_returns`、`retail_transactions`。
- **状态常量独立全集**：`meta/core/work_order_status.py` 自持 `New/In Progress/Waiting/Resolved/Closed/Cancelled` 全集与终态，而 `work_order.yaml` 仅有 transitions、无 `states` 目录；至少 15 个模块以字面量定义 `*STATUS*` 常量。
- **字段策略重叠与求值分叉**：`receipt.yaml` posted 态下 `field_policies` 将 `actual_arrival_date` 列为 readonly，而 `field_freezes` 的 `except` 白名单允许该字段变更；`field_write_guard.py` 另持私有 `_state_matches` 且直接读 YAML 的 `field_policies`/`field_freezes`，未走 `field_policy_model`/`FieldPolicyEngine`，并忽略 `freeze_all_except/except` 语义。
- **双确认骨架**：`document_confirmation.Confirmation`（5 段顺序骨架，2 服务）与 `document_lifecycle.DocumentLifecycleService`（9 步，2 服务）并行；其余 13 个服务自建。
- **状态机校验逻辑分散**：同一状态声明被 ≥6 处工具各校验一部分（`yaml_loader` 仅覆盖 `rules.state_transition`、`transaction_meta_gate` 注释自认顶层 `transitions` 需自行复核、`platform_check` 另做派生可还原性 + 字面量白名单）。

### 1.2 单一事实漂移面（本规格要防的漂移面）

| 编号 | 漂移面 | 实测表现 | 防法（规则编号） |
|---|---|---|---|
| SS-DTBO-1 | 状态机双写 + 解释器口径相反 | `build_state_graph` 有 transitions 就不读 rules；`state_machine_guard._effective_rules` 有 rules 就不读 transitions（`meta/core/transition_engine.py` L837-843、`meta/core/state_machine_guard.py` L102-106）。7 个既有白名单对象与 5 个已分叉对象绕过守卫；`sales_order.yaml` L1906-1985 注释称 rules 为派生产物但实际手工复制 | DTBO-01/02 |
| SS-DTBO-2 | 状态目录/状态常量多真源 | 68 个 transitions 对象无 states；31 个 states-only；107 个 states 对象 status 字段均无枚举对齐；代码常量自持全集（`work_order_status.py`） | DTBO-03/04 |
| SS-DTBO-3 | 冲销/转单配置多处真源 | `REVERSAL_PROFILES`（9 对象）与 schema `doc_effect.reversal`（17 对象）各自被一条路径消费，注释自认「新增字段不会影响 execute 路径」；24 条规则 id 的 28 处字面量散落 12 个服务/核心文件；池默认表与 15 份 YAML 声明完全重复 | DTBO-05/06 |
| SS-DTBO-4 | 审批编排静态注册表 | `approval_handlers.py` `WITHDRAW_HANDLERS` 6 类 / `SUBMIT_HANDLERS` 8 类写死；`approval_meta_loader.APPROVAL_DECISION_REGISTRY` 17 条手工登记；新增审批单据仍需改代码 | DTBO-07 |
| SS-DTBO-5 | 业务流程实现层事实无声明身份 | 9 步确认管线仅 2 服务接入，13 个服务自写 confirm/post；业务不变量在 74+55 守卫/拦截文件（如 `sales_order.yaml` L16-32 注释式 W0-R1~R13），无规则 id/严重级/阻塞点/可解释证据 | DTBO-08/09 |
| SS-DTBO-6 | 状态×字段策略三声明重叠 + 求值分叉 | `state_field_policies` 72 / `field_policies` 46 / `field_freezes` 8 并存，重叠对象 9 个；`receipt.actual_arrival_date` posted 态两机制口径冲突；`field_write_guard.py` 自有 `_state_matches` + 直读 YAML，绕过 `field_policy_model`/`FieldPolicyEngine` 且未实现 `freeze_all_except/except` | DTBO-10 |
| SS-DTBO-7 | 双确认骨架并存 | `DocumentLifecycleService`（9 步）与 `document_confirmation.Confirmation`（5 段骨架）各被 2 个服务使用，另 13 服务自建；无统一入口与门禁 | DTBO-11 |
| SS-DTBO-8 | 状态机校验/派生内核分散 | `yaml_loader`/`declaration_schema`/`build_state_graph`/`platform_check`/`transaction_meta_gate`/`rule_ids` 各自实现部分集合比较、成员校验、终态推导、派生还原、动词校验；任一语义变更需改 6 处 | DTBO-12 |

### 1.3 已存在但不足的守卫

- `meta/tests/architecture/test_state_transition_parity.py`：只校验顶层 `document:` 对象（非 document 的双轨对象如 `process_instance` 不进检查）；方向只保证 transitions ⊆ rules 覆盖 + rules 可派生；用 `LEGACY_TRANSITION_EDGE_WHITELIST`（7 个对象）常量放行分叉边，白名单无 owner/到期，且仍无法阻止 guard 与 graph 行为分歧。
- `transaction_meta_gate.py` TBG-01：仅覆盖 `semantics.category=business_document`，只委派 yaml_loader 校验声明结构，不做双轨一致/解释器一致/states 完备/代码常量检查。
- `reversal_orchestrator.py` 与 `doc_flow_reversal.py` 两套读法并存（`reversal_profiles` vs schema `doc_effect.reversal`）；`doc_flow_schema._DEFAULT_POOLS_BY_SOURCE_BO` 仍被 `doc_flow_registry` 当回落。
- `rule_catalog`/`rule_ids` 已覆盖 YAML 规则（含 `state_transition`/`validation` 等），但不覆盖服务层 guard 代码不变量，也不生成 doc_flow 规则/状态码常量。
- `meta/core/field_policy_model.py` 已把 `state_field_policies` / `field_policies` 两形态 / `field_freezes` 内联键归一为 `NormalizedFieldPolicy` 并由 `FieldPolicyEngine` 求值（已是单模型雏形），但缺「多声明重叠一致性」门禁；且 `meta/core/field_write_guard.py` 绕过该模型自行实现状态匹配并漏读 `freeze_all_except/except`，形成第二个求值器。
- `meta/core/document_confirmation.py`（`Confirmation` 5 段骨架）与 `meta/core/document_lifecycle.py`（9 步）都自称统一入口；前者的 `inventory_adjustment_service`、`consignment_settlement_service` 与后者的 2 个接入方并存，平台层实际存在两套确认编排。
- 状态声明校验重复：`transaction_meta_gate._delegated_tbg01_issues` 注释明示 yaml_loader 只校验 `rules.state_transition`、顶层 `transitions` 自行复核；`platform_check` 另持 `_missing_edges`/`_state_transition_rules` 派生还原与 `EX-01` 字面量白名单；`transition_engine.build_state_graph` 再验一遍成员/重复/终态；`rule_ids` 另验 action_ref 词表。无单一校验内核 → 新增状态语义（终态、并发、条件边）需改多处。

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
| 状态×字段策略 | BO YAML `state_field_policies` / `field_policies` / `field_freezes`（归一为 `NormalizedFieldPolicy`） | `field_policy_model` + `FieldPolicyEngine`（唯一求值内核；`field_write_guard` 必须委托） | DTBO-10 | 重叠对象交叉一致性 + 新声明统一列表形态 |
| 单据确认/过账编排 | `DocumentLifecycleService`（9 步） | `LifecycleHooks`；`document_confirmation.Confirmation` 降级委托 facade | DTBO-08/11 | 禁止第二/第三套骨架 |
| 状态机校验/派生内核 | BO YAML states/transitions | `meta.core.state_machine_contract`（validate/derive/build） | DTBO-12 | 所有校验工具/门禁共同委派 |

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

5. **校验内核单源（DTBO-12）**：
   - 新增 `meta/core/state_machine_contract.py`，仅暴露三个入口：`validate(obj_id, raw_doc, *, strict=True) -> list[StateIssue]`、`derive_rule_edges(transitions) -> list[dict]`、`build_graph(obj_id, state_field='status') -> StateGraph`；`StateIssue` 字段 `rule_id/object/field/severity/reason/fix_hint`；
   - 现有 6 处改为薄适配并删除重复逻辑：`yaml_loader._validate_state_declarations`（顺带覆盖顶层 transitions）、`declaration_schema` 状态结构校验、`transition_engine.build_state_graph`（委托 build_graph 并保留签名）、`platform_check._missing_edges/_state_transition_rules`（委托 derive_graph/派生还原，保留 `EX-01` 仅作白名单登记而非独立校验）、`transaction_meta_gate._delegated_tbg01_issues`（委托 validate）、`rule_ids` action_ref 词表校验（委托 validate 的动词/引用校验）；
   - `sync_transition_rules`、`sync_state_catalog`（M1）与 `domain_tx_bo_gate` 全部调用该内核；新增/修改校验语义只改一处。

**验收**：`domain_tx_bo_gate --check DTBO-01,DTBO-02,DTBO-12 --strict` 退出 0；`legacy_edge_exemptions` 为空或仅带审批字段的存量条目；双轨分叉对象 0；状态声明只经 `state_machine_contract` 校验（grep 无重复集合比较实现）；DDL 零 diff。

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
4b. **双骨架收敛（DTBO-11）**：
   - `meta/core/document_confirmation.py` 的 `Confirmation` 改为 `DocumentLifecycleService` 的薄委托（保持构造签名与返回结构，内部执行 9 步）；`inventory_adjustment_service`、`consignment_settlement_service` 的调用改传 `LifecycleHooks`（原 5 段确认逻辑逐段映射到 9 步：load/validate→guard→compute→post→transition；差缺步骤在 hooks 中补齐并测试锁行为）；
   - 迁移完成后 `Confirmation` 文件仅保留转调与 deprecated 标记，禁止新增第二个调用方；`domain_tx_bo_gate` 扫描 `from meta.core.document_confirmation import` 白名单收敛为 0（或仅测试夹具）。
5. **测试**：每迁移一个服务，其现有域测试全绿 + lifecycle 步序/失败断点断言（`meta/tests/service/document/test_document_lifecycle_all.py` 增补参数化钩子用例）；事务一致性测试（失败回滚不留边/状态）；新增双骨架等价测试（Confirmation 两个调用方迁移前后逐用例等价）。

**验收**：`pending_services` 逐批清零后为 `[]`；`DocumentLifecycleService` 覆盖全部单据确认入口（含原 `Confirmation` 2 服务）；`document_confirmation` 调用方清零且无第二套编排；既有单据域测试全绿；DDL 零 diff。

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

### M6 状态×字段策略归一一致（DTBO-10）

**目标**：`FieldPolicyEngine` 成为唯一求值内核；三套状态×字段声明允许并存，但重叠对象须通过交叉一致性检查，冲突显式修正/登记。

1. **求值内核单源**：
   - `meta/core/field_write_guard.py` 删除私有 `_state_matches` 与手写字段收集；`readonly_fields(object_type, state, include_snapshots=True)` 改为 `field_policy_model.parse_inline_field_policies(load_declaration(object_type))` → `FieldPolicyEngine` 计算 `effect in {readonly, forbidden} 且 when 命中` 的字段并集，并完整支持 `freeze_all_except/except`（与 `field_freeze.assert_unlocked` 同口径）；依赖 `load_declaration` 缓存钩子与 `field_freezes` 现有归一模型一致；
   - 新增参数化等价测试 `meta/tests/core/test_field_policy_engine_parity.py`：对全部声明 `state_field_policies`/`field_policies`/`field_freezes` 的对象，`readonly_fields` 与 `FieldPolicyEngine.matches` 结果一致（覆盖 list/mapping 两形态、`state='all'`/None、`freeze_all_except+except`）；
   - `state_field_matrix` 生成物与元数据 API 列表投影只能来自归一模型（不新增第二解析器）。
2. **交叉一致性（DTBO-10 算法见 §12.8）**：
   - 同一对象同一字段在「同一状态」下被多机制同时约束时：不得同时命中 `readonly/forbidden` 与 `editable`（或 `freeze_all_except.except` 白名单）；发现即 ERROR（含既有 `receipt.actual_arrival_date` posted 冲突：修正 `field_policies` posted 列表移除该字段或从 `except` 移除，二者取业务意图由域 owner 确认并写记录）；
   - `state_field_policies[state].readonly` 与 `field_policies`/`field_freezes` 在相同 `when.state` 下的受限字段集合必须一致；故意更宽松/更严格必须显式声明 `override: {by: field_freezes, reason, owner, expires_on}`（写入 `domain_tx_bo_governance.yaml field_policies.overrides`），否则 ERROR；
   - 新声明强制列表形态（`id/fields/when/effect` + 可选 `rule_key`）、`when.state` 必须落在对象 states（复用 `state_machine_contract`）；`field_policies` 映射形态仅兼容读取，新增以配置 `field_policies.legacy_mapping_objects`（只减）拦截；
   - `rule_ids`/`state_field_matrix` 纳入新声明（列表形态）校验；旧映射形态迁移为列表形态可作为后续减项。
3. **门禁 DTBO-10**：`domain_tx_bo_gate` 内置检查；`field_write_guard` 仍存在私有 `_state_matches` 或直接读取 YAML 策略（AST/字符串扫描）→ ERROR；冲突未登记 override → ERROR；mutant 用例：构造同状态 `readonly`+`editable` 声明必须 FAIL。
4. **验收**：`field_write_guard` 无私有求值器；`receipt` 冲突已按业务意图修正或登记 override；`test_field_policy_engine_parity.py` 全绿；`existing field policy/expense/write guard` 域测试全绿；DDL 零 diff。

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
| DTBO-10 | 字段策略求值单源（write_guard 委托 FieldPolicyEngine）；重叠声明同状态不冲突；新声明统一列表形态；映射形态只减 | 归一模型 + schema + 代码扫描 | M6 |
| DTBO-11 | 确认编排单源：Confirmation 仅委托 facade；无第二套 5 段/9 步骨架；调用方只减 | 代码扫描 + config | M4 |
| DTBO-12 | 状态机校验/派生仅经 state_machine_contract；无第二套集合比较/派生/终态推导实现 | 代码结构扫描 + 单测 | M0 |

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
field_policies:
  overrides: []                   # 跨机制故意放宽/收紧（by/reason/owner/expires_on，必填审批字段）
  legacy_mapping_objects: []      # field_policies 旧映射形态对象（M6 只减）
```

- 历史存量缺口统一放 `meta/config/domain_tx_bo_baselines.yaml`（键 `rule_id|object|field`，`--emit-baseline` 仅输出草稿到 stdout，人工补审批后合入；`--base` 校验禁止新增/扩大）。
- 不允许在测试文件中以 Python 常量白名单（如 `LEGACY_TRANSITION_EDGE_WHITELIST`）替代上述配置；测试只保留 fixture 用的合成数据表。

---

## 6. 批次交付顺序与回滚

| 批次 | 交付内容 | 独立可合入条件 | 回滚 |
|---|---|---|---|
| M0 | `state_machine_contract` 校验内核统一（DTBO-12） + `sync_transition_rules` + guard 统一解释器 + 分叉修复 + 双轨门禁 | 全对象边一致；校验/派生/终态仅内核实现；guard/graph 行为等价测试；既有 state/transition 测试绿；DDL 零 diff | revert 本批 commit；`rule_catalog.json` 随批重生 |
| M1 | states 目录补齐 + 状态常量生成器 + 4 无声明对象处置 | DTBO-03/04 通过；枚举/常量一致性测试；无 DDL 变化 | revert；若已生成 `state_codes.py` 一并回退 |
| M2 | `doc_effect.reversal` 档位扩展 + `reversal_contract` + doc_flow 常量生成 | DTBO-05/06 通过；reversal/doc_flow 测试等价；字面量清零 | revert；schema 字段为可选增量，无迁移 |
| M3 | `approval` 派生器 + 静态 handler 字典移除 + 决策豁免元数据化 | DTBO-07 通过；31 对象行为等价 | revert；旧 `approval_handlers` 兼容层随批恢复 |
| M4 | `Confirmation` 降级委托 facade（DTBO-11） + 逐服务迁入 `DocumentLifecycleService` + pending 台账 | 每服务独立 commit；域测试绿；原 Confirmation 2 调用方等价迁移；台账只减 | 按服务 revert，不跨批回滚 |
| M5 | `validation_guards` 声明块 + 编目/影响面 + 试点守卫登记 | DTBO-09 通过；试点链路测试绿；基线只减 | revert；编目/快照随批重生 |
| M6 | `field_write_guard` 委托 `FieldPolicyEngine` + 重叠一致性检查（DTBO-10） + 新声明形态统一 | DTBO-10 通过；冲突修正/override 闭环；字段策略等价测试绿；DDL 零 diff | revert；原 write_guard 逻辑随批恢复 |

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
| `meta/tests/declaration/test_state_machine_contract.py`（新） | DTBO-12：内核覆盖结构/成员/重复/终态/派生；所有调用方委派且旧入口结果等价 | M0 |
| `meta/tests/declaration/test_confirmation_delegation.py`（新） | DTBO-11：Confirmation 两调用方迁移等价、无第二骨架实现 | M4 |
| `meta/tests/core/test_field_policy_engine_parity.py`（新） | DTBO-10：write_guard==FieldPolicyEngine、freeze_all_except/except、冲突 fixture | M6 |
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
- M0（扩展）：`state_machine_contract` 为唯一校验/派生/终态内核；grep 无第二套 states/transitions 集合比较实现；旧入口与新内核逐对象 diff=0。
- M4（扩展）：`document_confirmation` 实际调用方 2→0（仅保留 facade 自测）；`Confirmation` 不含步骤顺序实现（委托断言）。
- M6：`field_write_guard` 私有 `_state_matches` 移除、无直读 YAML 策略；重叠冲突（含 `receipt.actual_arrival_date`）0 或已登记 override；`legacy_mapping_objects` 只减；`test_field_policy_engine_parity.py` 全绿。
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
| `field_write_guard` 切到 `FieldPolicyEngine` 后 `freeze_all_except/except` 被纳入只读集合 | 可能收紧部分对象 payload 写入（之前漏拦） | 先跑全量字段策略/费用/域测试；差异对象逐项确认是漏拦修复或需 override；`except` 相关白名单进 override 台账 |
| 双骨架迁移（`Confirmation` 5 段→`Lifecycle` 9 步补齐校验/审计） | 可能新增校验拦截或审计事件 | 逐服务行为等价测试（含失败分支/回滚）；新审计字段按 lifecycle 既有契约；保留 facade 便于灰度 revert |
| 校验内核统一改变既有报错文案/顺序 | 既有测试或前端依赖文案/错误码 | 内核 issue 保留旧 `code/reason` 映射；先做旧校验 vs 新内核逐对象 diff=0 参数化测试再切调用 |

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
| 9 | 状态×字段策略是否合并成一种声明 | 不合并存储（保留三声明各自职责），统一 `NormalizedFieldPolicy`/`FieldPolicyEngine` 内核 + 重叠交叉一致性 + override 台账；新声明统一列表形态 |
| 10 | `receipt` posted `actual_arrival_date` 冲突归属 | 默认倾向 `field_freezes` 原意图（过账后可改实际到货日期）→ 从 `field_policies` posted 只读列表移除该字段，并以域测试确认；如域 owner 判定不可改则反向从 `except` 移除 |
| 11 | `Confirmation` 去留 | 保留为 `DocumentLifecycleService` 委托 facade 一个批次，2 个调用方迁完即删除/标 deprecated；禁止新调用方 |
| 12 | `state_machine_contract` 落点 | 新建 `meta/core/state_machine_contract.py` 纯函数无 IO 内核；`platform_check` 的 `EX-01` 仅保留为白名单登记并复用内核校验 |

---

## 10. 实施记录

| 批次 | 状态 | commit | 验证结果 |
|---|---|---|---|
| M0 状态机单源与解释器统一 | 已完成 | `119ae26a` | `domain_tx_bo_gate --strict --check DTBO-01,DTBO-02,DTBO-12` 通过（全量 `--strict` 对 9 条未实现规则 fail-closed）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check` OK（1709）；`transaction_meta_gate --strict` / `masterdata_lint MDL-05,06,07` / tenant+uid 生成物检查通过；测试 `test_state_machine_single_source`+`test_state_machine_contract`+`test_state_transition_parity` 22 passed、`test_transaction_meta_gate` 10 passed；双轨分叉 0、`legacy_edge_exemptions` 空、guard==graph 全量一致；补齐 `attendance_shift_swap`/`inventory_count`/`service_request`/`task` 5 条派生规则，`org_role_assignment.inactive` 终态改 normal，新增动词 auto_approve/close_on_case/task_ready_to_done/task_claimed_to_done |
| M1 状态目录与状态常量单源 | 已完成 | `47ec9e74` | `domain_tx_bo_gate --strict --check DTBO-01,DTBO-02,DTBO-03,DTBO-04,DTBO-12` 通过（全量 `--strict` 对 7 条未实现规则 fail-closed）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check` / `rule_execution_matrix --check` / `ssot_lint --fast` OK；测试 `test_state_catalog_and_codes`+`test_state_machine_single_source`+`test_state_machine_contract`+`test_state_transition_parity` 30 passed；68 个 transitions 无 states 归零（含 `work_order` New/In Progress/Waiting/Resolved/Closed/Cancelled，terminal Closed/Cancelled），`promotion` 枚举补 `expired`；`sync_state_catalog --check` 零差异、`meta/generated/state_codes.py` 与 YAML 零漂移（登记 artifact_registry + hook `state-codes-drift`）；`work_order_status` 改读生成常量，27 模块登记 `code_const_allowlist`（work_order 已迁出），11 个非 business_document 枚举目录登记 `enum_only_exemptions`、4 个无声明 document 登记 `no_declaration_exemptions`（均带审批字段）；`state_field_matrix` 随批重生 |
| M2 冲销与转单配置单源 | 已完成 | `635be669` | `domain_tx_bo_gate --strict --check DTBO-01,DTBO-02,DTBO-03,DTBO-04,DTBO-05,DTBO-06,DTBO-12` 通过（全量 `--strict` 对 5 条未实现规则 fail-closed）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check` / `rule_execution_matrix --check` / `ssot_lint --fast` / `gen_capability_matrix --check` OK；新增 `test_doc_flow_rules_catalog` 6 passed，冲销/转单/声明消费/规则断言回归 155 passed；9 个冲销档位逐项迁入 schema（7 个 `doc_effect.reversal` 扩展字段 + `transfer_shipment`/`inventory_count` 的 `doc_effect.reversal_profile`），`reversal_profiles.py` 删除 `REVERSAL_PROFILES` 字典字面量改惰性 facade，`reversal_contract` 统一 plan/execute 读取；`doc_flow_rule_catalog` 生成 `meta/generated/doc_flow_rules.py`（24 条规则，登记 artifact_registry + hook `doc-flow-rules-drift`），core/services 转单规则 id 字面量清零（16 文件；`reversal_profiles` 5 处随表删除）；删除 `doc_flow_schema._DEFAULT_POOLS_BY_SOURCE_BO`/`POOLS_BY_SOURCE_BO`，`doc_flow_registry.get_pools` 未声明返回空元组；`grir_accrual_run`/`rebate_accrual`/`rebate_settlement` 登记 `reversal.orchestrator_only`（带审批字段）；重生 `rule_catalog`/`rule_execution_matrix` |
| M3 审批编排元数据派生 | 已完成 | `fa0352cd` | `domain_tx_bo_gate --strict --check DTBO-01,DTBO-02,DTBO-03,DTBO-04,DTBO-05,DTBO-06,DTBO-07,DTBO-12` 通过（全量 `--strict` 对 4 条未实现规则 fail-closed）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check` / `rule_execution_matrix --check` / `ssot_lint --fast` / `gen_capability_matrix --check` OK；新增 `test_approval_handlers_factory` 5 passed，审批/声明相关回归 103 passed；新增 `approval_handlers_factory` 按 YAML `approval` + `action_runtime` 派生 submit/withdraw（31 个 approval 对象 + `customer_invoice`/`vendor_invoice` 共 33 个处理器，`transfer_order.withdraw.strategy=transfer_order` 枚举声明，旧 6/8 类型行为等价）；`approval_handlers.py` 删除 6/8 静态映射字典改模块级 `__getattr__` 惰性导出；`approval_meta_loader` 删除 `APPROVAL_DECISION_REGISTRY` 字典字面量，17 条迁入 `approval.decision_exemptions` 并补登记并行变更新增的 `org_adjustment`（18 条，带审批字段），保留只读访问器 `decision_exemptions()`/`decision_exemption()`/兼容 `APPROVAL_DECISION_REGISTRY`；`domain_tx_bo_gate` 启用 DTBO-07（静态映射/硬编码字典/派生覆盖/候选豁免四类检查）并纳入 `metadata_gate`；重生 `rule_catalog` |
| M4 单据确认管线统一 | 已完成 | `d72df40b` | `domain_tx_bo_gate --strict --check DTBO-01,DTBO-02,DTBO-03,DTBO-04,DTBO-05,DTBO-06,DTBO-07,DTBO-08,DTBO-11,DTBO-12` 通过（全量 `--strict` 对 2 条未实现规则 DTBO-09/10 fail-closed）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check` / `rule_execution_matrix --check` / `ssot_lint --fast` / `gen_capability_matrix --check` OK；新增 `test_confirmation_delegation` 6 passed，lifecycle 回归 28 passed（1 项 `test_guard_rejects_illegal_transition` 为 main 基线既有失败），Confirmation 调用方回归 50 passed（1 项 `test_release_required_blocks_draft_post_then_release_allows_post` 为 main 基线既有失败）；`Confirmation` 降级为 `DocumentLifecycleService` 委托门面（步骤顺序/事务/状态写入全部迁入 `run_confirmation` + `ConfirmationSpec`，门面仅参数/返回适配与 deprecated 标记）；`domain_tx_bo_gate` 启用 DTBO-08（扫描顶层 `*_service.py` 自建 confirm/post 管线，`pipeline.pending_services` 登记 10 个待迁服务、`migrated_services` 登记 2 个已接 lifecycle 服务防回退，过期/stale/回退/未登记均拦截）；启用 DTBO-11（门面委托校验 + 禁止第二套编排骨架类 + `confirmation.legacy_services` 登记 3 个存量调用方，只减不增）；`metadata_gate` 检查清单纳入 DTBO-08/11；重生 `rule_catalog` |
| M5 业务不变量规则登记 | 已完成 | `34f29b65` | `domain_tx_bo_gate --strict --check DTBO-01,DTBO-02,DTBO-03,DTBO-04,DTBO-05,DTBO-06,DTBO-07,DTBO-08,DTBO-09,DTBO-11,DTBO-12` 通过（全量 `--strict` 对 1 条未实现规则 DTBO-10 fail-closed）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check`（1754，guard 45）/ `rule_execution_matrix --check` / `ssot_lint --fast` / `gen_capability_matrix --check` OK；新增 `test_validation_guards_registry` 8 passed（YAML↔handler 解析↔编目同步 + 5 类 mutant：handler 不可解析 / 缺编目 / 未登记模块 / 规则常量未映射 / `--base` 基线增长），`test_domain_rule_id_guards` 11 passed（增 guard kind 覆盖）、`test_rule_governance_guards` 7 passed、`test_declaration_consumers` 3 passed、`test_state_machine_contract` 9 passed、`test_declaration_loader` 3 passed；新增 schema 顶层 `validation_guards`（`ValidationGuardDef`，yaml_loader 解析并把 trigger 词表委派 `state_machine_contract.trigger_vocabulary`/`validate_trigger_list`，目录缓存 `_DIR_CACHE_VERSION` v6），declaration_schema/consumers 登记条目键并校验 type/handler/trigger/severity/message；`rule_ids` 增受控 kind=guard（ID `<object>:guard:<slug>`，快照 1754 IDs），`rule_catalog` 收集 guard 条目并把 handler 作为 consumer、关联测试入 tests（`rule_execution_matrix` 新增 guard kind 消费者/测试）；`domain_tx_bo_gate` 启用 DTBO-09（handler AST 可解析、rule_catalog guard 重算一致、guard/interceptor 模块未登记与规则常量未映射、`guards.modules_baseline` 过期/stale/`--base` 增长拒绝）并纳入 `metadata_gate` 清单；首批试点登记 5 对象 45 条（sales_order 13 条 W0-R1~R13 注释迁入、purchase_order 19、inventory_adjustment 4、inventory_count 4、inventory_issue 5），`guards.modules_baseline` 初始化 77 条（实际扫描 84 个 guard/interceptor 模块 = 82 顶层 + 2 子目录 mixin，7 个试点模块移出，带审批字段）；只登记身份/元数据，无执行语义变化 |
| M6 状态×字段策略归一一致 | 已完成 | `c38df3a2`（随批 `rule_catalog` last_change 同步 `3b9b3590`） | `domain_tx_bo_gate --strict` 全量 12/12 PASS（DTBO-01..12 均已实现，无 deferred/skipped；DTBO-10 errors=0，override 命中降级 WARN 带台账字段）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4 通过；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check`（1754）/ `rule_execution_matrix --check` / `ssot_lint --fast` / `gen_capability_matrix --check` / `state_field_matrix --check` / `rule_data_config_matrix --check` / `declaration_gate` / `schema_lint` OK；新增 `test_field_policy_engine_parity` 123 passed（全部声明 `state_field_policies`/`field_policies`/`field_freezes` 对象：`readonly_fields` == 归一模型 + `FieldPolicyEngine.matches`，覆盖 list/mapping 两形态、`state=all`/None、`freeze_all_except+except` 与 `field_freeze.assert_unlocked` 同口径，receipt posted/reversed 固定 fixture）；新增 `test_field_policy_consistency` 8 passed（仓库 DTBO-10 一致 + mutant：`readonly` vs `freeze_all_except.except` 冲突 FAIL、restricted_set_mismatch 未登记 override FAIL、`mapping_form_new` FAIL、`unknown_state` FAIL/父对象状态回退 PASS、write_guard 私有 `_state_matches` 与未委托 FAIL、override 审批字段缺失 FAIL）；回归 `test_field_freeze` 22、`test_field_policy_single_source` 5、`test_field_policy_role` 14、`test_field_policy_interceptor` 16、`test_state_field_policy_all` 34（18 passed/16 skipped）、receipt 系列 57、`test_validation_guards_registry` 8、`test_state_machine_single_source` 11（更新全量实现断言 + 模拟 deferred fail-closed）均绿，`test_field_policy` 50 passed/1 failed 与 `test_expense_*` sqlite 失败为 main 基线既有失败；`field_policy_model.NormalizedFieldPolicy` 增 `source_mechanism`，`normalize_field_policies(raw, include_field_freezes=True)` 为唯一归一入口（含 `expand_fields` 白名单展开），`FieldPolicyEngine.matches` 支持 `when.state: all` 通配；`field_write_guard` 删除私有 `_state_matches` 与直读 YAML，委托归一模型 + `FieldPolicyEngine.matches`（含 `freeze_all_except/except`）；`receipt` 按 §9#10 裁定从 `field_policies` posted 列表移除 `actual_arrival_date`（reversed 同步移除 `actual_arrival_date`/`remark`），与 `field_freezes.except` 业务意图一致并经域测试确认；`state_machine_contract.declared_state_codes` 供 `when.state` 成员校验（行对象回退 `parent_object` states）；治理配置 `field_policies.legacy_mapping_objects` 登记 3 个映射形态存量对象（`sales_order`/`vendor_invoice`/`work_order`）、`field_policies.overrides` 登记 5 条跨机制刻意口径差异（`receipt`/`sales_order`/`sales_contract`/`sales_quotation`/`transfer_order`，均带审批字段，stale/过期/`--base` 增长拦截）；`domain_tx_bo_gate` 启用 DTBO-10（write_guard 私有求值 AST 扫描、同状态同字段 `readonly_vs_allowing` 冲突、多机制受限集合不一致、`mapping_form_new`、`unknown_state`、override 审批字段校验）并纳入 `metadata_gate` 清单；`gen_state_field_matrix` 投影改走归一模型（不新增第二解析器）；生成物 `rule_catalog.json`/`state_field_matrix.yaml` 随批重生 |

> **里程碑审视补遗（2026-12-25，`e6288e12`）**：逐条核对 §4 M0–M6 / §12 实施契约后补齐以下遗漏——
> ① M6 `rule_ids`/`rule_catalog` 纳入列表形态 `field_policies`/`field_freezes`（158 个受控 ID 沿用 `state_field_policy` kind，快照/编目 1754→1912，`rule_catalog.resolve_block` 支持列表路径；`gen_state_field_matrix` 列表校验覆盖 `field_freezes` 且投影不变）；`rule_ids` 对缺 id 列表项 fail-closed。
> ② M6 `domain_tx_bo_gate` 配置加载按 §12.2 收口：未知顶层键 → 配置错误 exit 2；配置/基线缺审批字段（`config_fatal` / `BASELINE-META` 等）→ CLI exit 2；`expires_on < today` 仍为 ERROR（exit 1）。
> ③ M2 `reversal_contract` 补齐 §12.5 约定的 `requires_reason` / `close_guard_enabled`（未声明档位返回 False，测试覆盖 9 档位 + 未知对象）。
> ④ M0 `sync_transition_rules` 补齐 §4 M0 约定的 `--tracked-only`（只扫描 git 索引内 schema 文件）。
> 验证：`rule_catalog --check`（1912；state_field_policy 449）/ `rule_execution_matrix --check`（1912；enforced 1802）/ `rule_test_matrix --check` / `rule_data_config_matrix --check` / `gen_capability_matrix --check` / `declaration_gate` / `ssot_lint --fast` / `sync_schema --check --against snapshot --tracked-only`（DDL 零 diff）/ `state_field_matrix --check` 全绿；`domain_tx_bo_gate --strict` 12/12 PASS（errors=0，155 warnings 同上：151 override + 4 既存 DTBO-03 终态建议）；测试 `test_domain_rule_id_guards` 12、`test_reversal_profiles` 12、`test_state_machine_single_source` 12、`test_field_policy_consistency` 10、`test_field_policy_engine_parity` 123、其余 6 个 DTBO declaration 测试 8+9+8+6+6+5、`test_rule_governance_guards` 7、`test_rule_execution_guards` 7、`test_rule_catalog_governance` 9 全绿。
> 已登记台账未清项（按 §0.6 存量策略逐批只减，非遗漏；**2026-12-25 已全部清零**，见下方 M7/M4 收尾记录）：M4 `pipeline.pending_services` 10 + `confirmation.legacy_services` 3；M5 `guards.modules_baseline` 77；M1 `code_const_allowlist` 27；M2 `reversal.orchestrator_only` 3；M3 `approval.decision_exemptions` 18；M6 `field_policies.overrides` 5 + `legacy_mapping_objects` 3。

> **M7 存量台账清零（2026-12-25，`ec5ae8be` + `3c2befca`，已完成）**：
> ① M2 `reversal.orchestrator_only` 3→0：`grir_accrual_run`/`rebate_accrual`/`rebate_settlement` 的 `doc_effect.reversal` 补齐 `mode/commitment/close_guard/reason_required/edges`（`get_all_profiles` 9→12，无运行时分派变化）；
> ② M3 `approval.decision_exemptions` 18→0：15 个对象豁免迁入各自 YAML `approval.exemption`（含 owner/reason/expires_on/approved_by/decision_ref 卫生字段）；`contract_version`/`supplier_response`/`task` 经核实非审批候选直接删除；`approval_handlers_factory` 将「仅 exemption 的 approval 块」视同未接入（handler 集合保持 33，不新增处理器）；`approval_meta_loader.decision_exemptions()` 合并 YAML 源；`validate_approval`/`declaration_gate` 放行 exemption-only；`ptom_gate` PTOM-09 合并 YAML 豁免并允许配置列表为空；
> ③ M6 `field_policies` 台账 8→0：`sales_order`/`vendor_invoice`/`work_order` 的 `state_field_policies` + 映射形态合并为单一列表形态（保留原 sfp id，角色规则改写为 `when.role` 列表项）；`receipt`/`sales_contract`/`sales_quotation`/`transfer_order` 的 `field_policies` 与 `field_freezes` 受限集合对齐（receipt 补 `id/created_at/reversed_at`；sales_contract 3→13；sales_quotation 6→12；transfer_order fp 补 `document_type_id` 且 freezes 拆为 released/cancelled 与 closed/reversed 两条）；`sales_order_guard_service` R9 汇率冻结判定前移以保持 `exchange_rate_frozen` 错误码；
> ④ M1 `code_const_allowlist` 27→0：17 个真映射模块改用 `meta.generated.state_codes.states_of`（retail_guards 保持 `frozenset`），6 处死常量删除，9 处撞值/投影表改标量别名（值/顺序不变）；
> ⑤ M5 `guards.modules_baseline` 77→0：77 个存量 guard/interceptor 模块在对应对象 YAML 追加 `validation_guards`（`guard` 编目 45→123，handler 全部可解析；`_rule_constants` 支持 `RULE_ID = RULE_ID_XXX` 导入常量解析，`purchase_contract_line_release`/`contract_line_release` 等 slug 对齐；consignment 双 slug）；
> ⑥ M4 `confirmation.legacy_services` 3→0：`inventory_adjustment_service`/`consignment_settlement_service`/`vendor_invoice_match` 去掉 `document_confirmation` 导入，改为直连 `DocumentLifecycleService.run_confirmation(ConfirmationSpec(...))`；`migrated_services` 2→4；
> 验证：`domain_tx_bo_gate --strict` 全量 12/12 PASS（errors=0，warnings=4 仅既存 DTBO-03 终态建议）；`rule_catalog --check` / `rule_execution_matrix --check`（1997；guard 123）/ `rule_test_matrix --check` / `rule_data_config_matrix --check` / `gen_capability_matrix --check` / `declaration_gate` / `ssot_lint --fast` / `sync_schema --check --against snapshot --tracked-only`（DDL 零 diff）/ `state_field_matrix --check` 全绿；测试 `test_field_policy_engine_parity` 123、`test_field_policy_consistency` 10、`test_field_freeze` 22、`test_sales_order_guard_write` 36、`test_sales_quotation_controls_all` 43、`test_transfer_order_guard` 32、`test_validation_guards_registry` 8、`test_state_catalog_and_codes` 8、`test_rule_m9_bundle_contracts` 10、`test_signature_model` 11、`test_workflow_engine` 34、`test_case_kernel` 27、`test_retail_return_guards` 7、`test_confirmation_delegation` 6、`test_consignment_settlement_match` 10、`test_approval_handlers_factory` 6、`test_approval_projection_guard` 6、`test_doc_flow_rules_catalog` / `test_reversal_profiles` 全绿；main 基线既有失败（`test_inventory_adjustment_service` release_required、`test_sales_contract_guard` 7、`test_field_policy` 1、`test_frontend_convention_guard` 2、`test_expense_*` sqlite、`test_rule_convergence_all` 2 项脚本/集合既有）非本批引入；
> **剩余待续（M4 `pipeline.pending_services` 10，需域 owner 决策/分批）**：已由下一节「M4 剩余台账清零」全部处理完毕。

> **M4 剩余台账清零（2026-12-25，`aaa88a51` 改名 + `f0e8b78c` 迁移）**：
> ① 改名脱离管线入口（语义不变，不改单据流程）：`InventoryPostingService.post → post_entries`（库存流水落账原语；`posting.ledger` 适配、`meta/core/document_lifecycle._post`、`posting_stage` 及全部服务调用方/测试 fake 同步）；`RebateSettlementRunService.post → run_batch`（结算批处理过程对象，保留部分成功语义；`rebate_handlers` 与测试同步）。
> ② 8 个服务迁入 `DocumentLifecycleService.run_confirmation(ConfirmationSpec(...))`（保留原公共签名/返回形状/异常类型与消息/幂等与事务语义）：
> - `grir_accrual_service.post`：load 校验存在；replay = 已 posted 幂等返回（不落账）；precheck 算分录并校验平衡；apply_status 走原 `apply_state` CAS 写 `posted_at`；
> - `rebate_accrual_service.post`：load 取行+合同（保持取合同先于状态闸门）；已 posted 走 replay `_apply_posting`；pending→posted 状态提交后再 `_apply_posting`（台账/GL 批次外部写入不变）；
> - `rebate_settlement_service.post`：posted/closed 幂等重试兑现（FR-013）保留；precheck 保留声明迁移/救回（clawback）/审批校验；work 内 final 冲回计提；`_posting_effect`/`_issue_credit` 仍在状态提交之后（失败可重试、不回滚过账）；
> - `retail_transaction_service.post`：以 `posting_state` 为状态字段；voided 守卫前置于 load；过账失败不抛错保持（事务内写 `failed`+`posting_error`，`after_commit` 建过账失败任务）；
> - `inventory_count_service.post`：approved 闸门 + precheck（过账开关/实盘完整/holds/差异/序列预检/幂等键准备）+ work（保留 `run_idempotent` 幂等键、内层事务建调整单+行、`posting.post_entries` 过账、序列登记、原 `_apply_transition('post')`、差异任务）；
> - `transport_appointment_service.confirm`：目标/允许前态取自 YAML `_load_transitions()['confirm']`，状态 SQL 写入不变，失败 `_trace_error` 留痕后原样抛出；其他动作仍走 `_apply`；
> - `asset_task_service.confirm`：不改 `task.yaml`（无 `document:` 前置）；load 先校验 `client_token`/功能开关；precheck 保留资产事实/warehouse_task 禁挂/`asset_confirm` 事件 replay/未处置异常/设备存在校验；work `_apply_asset` → apply_status `_set_task_done` → after_write `_write_event` 顺序与原子性不变；
> - `transfer_shipment_service.post`：`transfer_shipments` 兼容视图写穿路径不改（仍由 `order_service.ship` + `advance_milestone` 写 `deliveries`），run_confirmation 只托管 load（`_require_header`）/行非空 precheck/work 与状态前态闸门，`_view_status` 回读不变。
> ③ 台账收口：`pipeline.pending_services` 10→`[]`，`pipeline.migrated_services` 4→12（8 服务全部登记带审批字段，DTBO-08 防回退）；`test_confirmation_delegation` 期望改为 `self_built == []` + 12 migrated。
> 验证：`domain_tx_bo_gate --strict` 12/12 PASS（errors=0，warnings=4 既存 DTBO-03）；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract` 4/4；`sync_schema --check --against snapshot --tracked-only` DDL 零 diff；`rule_catalog --check`（1997）/ `rule_execution_matrix --check`（1997）/ `rule_test_matrix --check` / `state_field_matrix --check` / `gen_capability_matrix --check` / `rule_data_config_matrix --check` / `declaration_gate` / `schema_lint` / `ssot_lint --fast` 全绿；测试：改名基线 `test_inventory_posting` 26、`test_posting_stage`、`test_rebate_settlement_service` 31、`test_work_order_component_issue_posting` 全绿；迁移回归 `test_grir_accrual_service` 16、`test_rebate_accrual_service` 25、`test_rebate_settlement_service` 31、`test_retail_transaction_service` 36、`test_inventory_count_service` 21/22（1 项 `test_post_generates_count_difference_adjustment_and_balances` 为 main 基线既有失败，已在基线 worktree 复现）、`test_inventory_count_variance_task` 4、`test_inventory_counting_freeze` 7、`test_serial_adjustment_count_posting` 7、`test_transport_execution` 11、`test_transport_rule_model` 30、`test_confirmation_delegation` 6、`test_asset_warranty_retire_hint` 8、`test_work_execution_d_series` 67、`test_inventory_transfer_bridge` 9、`test_transfer_order_tbd` 41 全绿；`test_status_write_boundary` 2 failed 为 main 基线既有（其列出文件未在本批改动）。

> **M4 收尾后审视补遗（2026-12-25）**：① 全仓复查改名调用点：`InventoryPostingService` 仅 `meta/core/document_lifecycle._post`、`posting_stage`、各域服务与测试 fake 调用 `post_entries`；`RebateSettlementRunService` 仅 `meta/handlers/rebate_handlers.py` 与 `post_handler` 调用 `run_batch`，全仓无残留 `.post(` 调用（历史设计文档示例不改）。② §11 矩阵 DT-MD-03/04/05/09 行口径与 M7 清零后的实际状态对齐（27 白名单/映射形态 3 对象/overrides 5 条/18 条决策豁免均已清零）。③ 复现确认以下为 main 既存、非本批引入：`test_status_write_boundary` 2 项（其 `_LEGACY_WRITES` 计数增长来源提交 `987387a4f`/`d5e390a27` 早于 DTBO，16 个未登记文件亦非本批改动）、`test_inventory_count_service::test_post_generates_count_difference_adjustment_and_balances`（基线 worktree 同失败）、`schema_lint` 3 处 LINT-8 baseline 死豁免告警（exit 0，baseline 由 quality/MGI 提交维护）。

> **M0–M6 复审补遗（2026-12-25，`92387a4d`）**：逐条复核 M0–M6 代码/测试/派生工具与 §7.1/§12 契约——① 旧实现清理确认：`LEGACY_TRANSITION_EDGE_WHITELIST`、`REVERSAL_PROFILES` 字面量、`_DEFAULT_POOLS_BY_SOURCE_BO`、`_state_matches`、`approval_handlers.py` 静态字典均已移除或仅剩惰性/只读兼容视图；`doc_flow_rule_catalog`/`sync_state_catalog`/`sync_transition_rules` 一致性检查零差异；M0–M6 必需测试文件齐全。② 发现并修复 M7 合并 3 个列表形态对象后的遗留消费者：`meta_impact_service._state_refs` 原仅遍历 `state_field_policies` 映射，现追加归一模型（`field_policies`/`field_freezes` 来源同口径）影响面引用，新增用例 `test_list_form_field_policies_are_referenced`（`test_meta_impact_service.py` 9/9 PASS）。③ 阶段声明层回归：`test_state_machine_single_source` 12/12 PASS；`test_state_catalog_and_codes` 在 main 工作树因其上未提交的 `journey*.yaml` WIP 使 `enum_only_exemptions` 中 `journey/journey_task` 暂时 stale（非提交态问题），其余 7/8 PASS。④ 发现并修复 1 处 M0 守卫测试桩口径回归：`test_document_lifecycle_all.py::test_guard_rejects_illegal_transition` 仅在内存对象上设 `demo_object.rules = [_StateRule()]`，M0 将 `state_machine_guard._effective_rules` 改为只读统一状态图（不再直读 `meta_object.rules` 边）后，未落 YAML 的 `lifecycle_demo` 取不到图边而放行；按单一事实口径将测试桩改为 monkeypatch `meta.core.state_machine_loader.get_state_machine` 提供状态机（与 `test_state_machine_single_source.py::test_guard_follows_graph_on_conflict_fixture` 同模式），不恢复 legacy 直读，该文件 24/24 PASS。⑤ 复核结论：M0–M6 功能项无缺口（修复上述 1 处测试桩口径回归），M6 归一模型唯一解析口径已覆盖 API 投影（`meta_v2.py`）与影响面（本次补齐）。

---

## 11. 单一事实×元数据模型驱动审视矩阵（v2）

判据四问（全部通过 ✅，部分 ⚠，未达 ❌）：
① **单一真源**：事实只在元数据/策略真源声明一次（无同名双写、无代码全集常量）；
② **单一解释器**：运行期/校验期只有一个求值或读取入口（无第二实现/绕过）；
③ **可审视投影 + fail-closed 门禁**：有矩阵/报告/issue 投影且门禁覆盖，不靠测试白名单常量；
④ **无对象特判**：平台层无按对象 id 分支或字面量表，例外只进治理配置。

| 编号 | 事实面 | ① | ② | ③ | ④ | 结论 / 归属 |
|---|---|---|---|---|---|---|
| DT-MD-01 | 状态迁移与展示规则（transitions + rules） | ✅ transitions 唯一动作级真源，rules 由 `sync_transition_rules` 派生（双轨分叉 0） | ✅ guard 只消费统一状态图（graph==guard 全量一致） | ✅ DTBO-01/02 gate + parity/single_source 测试（无对象白名单） | ✅ alias 动作按边覆盖通用处理，无对象特判 | **M0 已收口**（✅） |
| DT-MD-02 | 状态目录 states / 终态 | ✅ transitions 对象均有 states（68 缺口归零）；states-only 31（20 business_document 由 TBG-01、11 登记 `enum_only_exemptions`）；4 无声明 document 登记 `no_declaration_exemptions` | ✅ `sync_state_catalog` 单一补齐/校验；state_machine_contract 统一终态与成员判断 | ✅ DTBO-03 gate + `test_state_catalog_and_codes`（缺目录/枚举不一致 mutant FAIL） | ✅ 豁免元数据化（带审批字段/过期），无对象特判 | **M1 已收口**（✅） |
| DT-MD-03 | 状态常量 / 生成物 | ✅ `meta/generated/state_codes.py` 唯一生成全集，`work_order_status` 删除自持全集；`code_const_allowlist` 清零（M7 27→0，全部改用 `meta.generated.state_codes`） | ✅ 运行期经 `meta.generated.state_codes` 读取（work_order），YAML 为唯一真源 | ✅ DTBO-04 扫描 + `state_codes_drift`/`allowlist_expired` + artifact_registry/hook `state-codes-drift` | ✅ 扫描规则/白名单元数据化，无对象特判 | **M1 已收口**（✅） |
| DT-MD-04 | 字段×状态只读/必填矩阵 | ✅ `state_field_policies` 旧矩阵 + `field_policies` 列表形态统一归一模型（`normalize_field_policies`，列表形态纳入 `rule_ids` 受控 ID）；M7 起映射形态 3 对象（sales_order/vendor_invoice/work_order）已合并为列表形态，`legacy_mapping_objects` 清零 | ✅ `document_state_service` / `FieldPolicyEngine` 统一读归一模型 | ✅ `state_field_matrix` 生成物只投影自归一模型 + DTBO-10 同状态受限/放行交叉一致性门禁 | ✅ 无对象特判 | **M6 已收口**（✅；审视补遗 `e6288e12` 补齐列表形态 `rule_ids` 校验） |
| DT-MD-05 | 状态×字段策略三机制与写守卫 | ✅ 三声明并存但统一归一模型（`NormalizedFieldPolicy.source_mechanism`，`normalize_field_policies(raw, include_field_freezes=True)` 唯一入口 + `expand_fields`）；`receipt.actual_arrival_date` 冲突按 §9#10 裁定移除；M7 后豁免/合并台账清零：3 个映射形态对象合并为单一列表形态（`legacy_mapping_objects` 清零），`field_policies.overrides` 5→0（重叠声明按裁定对齐或合并），`receipt.actual_arrival_date` 冲突移除 | ✅ `field_write_guard` 删除私有 `_state_matches` 与直读 YAML，委托归一模型 + `FieldPolicyEngine.matches`（`state=all` 通配/`freeze_all_except+except` 同口径）；`gen_state_field_matrix` 与元数据投影只走归一模型 | ✅ DTBO-10 gate（write_guard 私有求值 AST 扫描 / `readonly_vs_allowing` / `restricted_set_mismatch` / `mapping_form_new` / `unknown_state` / override 审批+stale+`--base` 增长）+ `test_field_policy_engine_parity`（全对象三机制等价 + receipt fixture）+ `test_field_policy_consistency`（mutant 全覆盖） | ✅ 豁免/override 全元数据化带审批字段，无对象特判（行对象状态校验按 `parent_object` 通用回退） | **M6 已收口**（✅） |
| DT-MD-06 | 自定义业务动作 action_runtime | ✅ 62 份 document 声明 handler 绑定 | ✅ `action_executor` 单一执行 | ⚠ rule_ids 仅局部校验 | ✅ | 维持；校验统一委派 DTBO-12 |
| DT-MD-07 | 冲销档位 | ✅ 唯一真源 = schema `doc_effect.reversal`/`reversal_profile`（9 档逐项迁入）；`reversal_profiles` 仅词表 + 惰性 facade | ✅ `reversal_contract` 统一 plan/execute、校验器与 loader 读取 | ✅ DTBO-05 gate + `test_reversal_profiles` 黄金快照/parity/mutant | ✅ 完全数据驱动，无对象分支 | **M2 已收口**（✅） |
| DT-MD-08 | 转单规则 id / 消耗池 | ✅ 24 条规则唯一真源 = YAML 目录 + `meta/generated/doc_flow_rules.py`；16 文件 rule_id 字面量清零；`doc_flow_schema` 默认池表删除、未声明返回空 | ✅ 服务层经 `RULE_ID_*` 常量；池只读 YAML `doc_flow.pools` | ✅ DTBO-06（drift/引用/字面量/默认表）+ hook `doc-flow-rules-drift` + `test_doc_flow_rules_catalog` | ✅ 豁免元数据化/字面量扫描，无对象特判 | **M2 已收口**（✅） |
| DT-MD-09 | 审批对象与处理策略 | ✅ YAML `approval` 为唯一对象真源（31 + 2 action_name_only 对象）；`approval_handlers.py` 静态 6/8 映射字典清零；M7 起 18 条决策豁免全部内联为对象 YAML `approval.exemption`（15 个对象，带 owner/reason/expires_on/approved_by/decision_ref），配置 `approval.decision_exemptions` 清零 | ✅ `approval_handlers_factory` 单一派生（submit/withdraw 规格 + 策略枚举 `transfer_order`），`approval_handlers` 仅惰性导出 | ✅ DTBO-07 gate（静态映射/硬编码字典/派生覆盖/候选豁免/过期）+ `test_approval_handlers_factory`（31 对象派生 + 旧 6/8 行为等价 + mutant） | ✅ 按策略枚举分派，无对象 id 分支 | **M3 已收口**（✅） |
| DT-MD-10 | 单据确认/过账编排 | ✅ 编排骨架单源：`DocumentLifecycleService` 为唯一编排（Confirmation 已降级委托门面，5 段顺序迁入 `run_confirmation`）；`pipeline.pending_services` 清零（2 个原语/批处理服务改名脱离入口 + 8 个服务迁入 `DocumentLifecycleService`，`migrated_services` 12 条防回退）；`confirmation.legacy_services` 清零 | ✅ 门面仅转调 `DocumentLifecycleService`，无第二套编排实现（`document_confirmation` 不含事务/TransitionService/顺序） | ✅ DTBO-08（自建管线未登记/过期/stale/迁移回退/未登记 migrated）+ DTBO-11（门面未委托/第二套骨架类/调用方未登记）gate + `test_confirmation_delegation`（mutant 全覆盖） | ✅ 台账/白名单元数据化带审批字段，无对象特判 | **M4 已收口**（✅；M7 清完门面调用方，M4 收尾批清完 10 个 pending 服务） |
| DT-MD-11 | 业务不变量（守卫规则） | ✅ 对象 YAML `validation_guards` 为唯一真源（M5 试点 5 对象 45 条 → M7 存量 77 个 guard/interceptor 模块全部登记，共 123 条）；`guards.modules_baseline` 清零 | ✅ 执行仍由既有 guard/interceptor（handler 可解析校验，不换执行器） | ✅ `rule_ids` kind=guard 入快照/编目（handler 为 consumer、关联 tests）+ DTBO-09 gate（handler 不可解析/编目漂移/模块与规则常量未登记/`--base` 基线增长/过期 stale）+ `test_validation_guards_registry` mutant | ✅ 声明元数据化 + 基线审批字段，无对象特判 | **M5 已收口**（✅；M7 存量基线清零） |
| DT-MD-12 | 状态机校验/派生内核 | ✅ `state_machine_contract` 单一内核 | ✅ 6 处校验入口 + build_graph 全部委派，EX-01 仅登记 | ✅ DTBO-12 gate（委派/重复实现扫描）+ 内核与 mutant 测试 | ✅ 无对象特判 | **M0 已收口**（✅） |

审视结论：12 项中 DT-MD-01/02/03/04/05/07/08/09/10/11/12 全部已收口（M0/M1/M2/M3/M4/M5/M6 + M7/M4 台账清零）；DT-MD-06 为既有单源能力（62 份 `action_runtime` 声明 + `action_executor` 单一执行，`action_ref` 校验已委派 DTBO-12；`rule_ids` 对 `action_runtime` 仅局部校验 → 维持 ⚠ 说明）；DT-MD-10 编排骨架/门禁已收口，并已在 M7/M4 收尾批把 3 个门面调用方与 10 个 pending 服务全部清零（`DocumentLifecycleService` 覆盖全部单据确认/过账入口，`pending_services`/`confirmation.legacy_services` 均为空）。

---

## 12. 文件级实施契约（细化）

### 12.1 校验内核 `meta/core/state_machine_contract.py`

```python
@dataclass(frozen=True)
class StateIssue:
    rule_id: str      # DTBO-01/03/12
    object: str
    field: str        # 默认 'status'
    severity: str     # error | warning
    reason: str       # 机器码（见下）
    message: str
    fix_hint: str

def validate(obj_id: str, raw_doc: Mapping[str, Any], *, strict: bool = True) -> list[StateIssue]: ...
def derive_rule_edges(transitions: Sequence[Mapping[str, Any]]) -> list[dict]: ...
def build_graph(obj_id: str, state_field: str = 'status') -> StateGraph: ...
```

- `StateIssue.reason` 受控词表（新增需改内核与门禁表）：`invalid_states_shape`、`invalid_transitions_shape`、`unknown_from_state`、`unknown_to_state`、`unknown_state_field`、`duplicate_transition_edge`、`duplicate_rule_edge`、`terminal_has_outgoing`、`missing_terminal_flag`、`action_ref_unknown`、`rule_edge_not_derivable`、`transition_edge_missing_in_rules`。
- `StateGraph` 兼容现有属性（`states/transitions/editable_states` 与 legacy rules 回落视图）；`build_graph` 内部先 `validate`；无对象 id 判断。
- 调用方改造清单（旧逻辑删除，全部委派）：

| 文件/入口 | 旧职责（删/降级） | 新调用 |
|---|---|---|
| `meta/core/yaml_loader.py::_validate_state_declarations` | 仅校验 `rules.state_transition` 成员 | `state_machine_contract.validate`（覆盖 transitions + states） |
| `meta/core/declaration_schema.py` 状态结构校验 | 自写字段类型/枚举检查 | `validate` 的结构校验分支 |
| `meta/core/transition_engine.py::build_state_graph` | 自写成员/重复/终态检查 + 回落 | `contract.build_graph`（保留公开签名） |
| `meta/tools/platform_check.py::_missing_edges/_state_transition_rules` | 自写派生还原/集合比较 | `contract.derive_rule_edges`；`EX-01` 仅作白名单登记 |
| `meta/tools/transaction_meta_gate.py::_delegated_tbg01_issues` | 自写顶层 transitions 成员复核 | `contract.validate`（TBG-01 仍委派） |
| `meta/core/rule_ids.py` action_ref 校验 | 自写动词/引用存在校验 | `contract.validate` 的 action 分支 |

### 12.2 `meta/tools/domain_tx_bo_gate.py` 结构与算法

```python
RULES = ('DTBO-01', ..., 'DTBO-12')

@dataclass
class GateContext:
    root: Path
    strict: bool
    changed_only: bool
    schemas: Mapping[str, dict]        # schema_index: object_id -> raw YAML dict
    config: GovernanceConfig           # domain_tx_bo_governance.yaml
    baseline: BaselineStore            # domain_tx_bo_baselines.yaml
    changed_files: tuple[str, ...]

@dataclass
class GateSpec:
    rule_id: str
    run: Callable[[GateContext], list[Issue]]
    baseline_key: Callable[[Issue], str]
    mutant: Callable[[Path], None]     # 仅测试调用：注入违规必须产出对应 issue
```

- CLI：`python -m meta.tools.domain_tx_bo_gate [--root .] [--check DTBO-01,...] [--strict] [--json [out|-]] [--base <git-ref>] [--changed-only] [--emit-baseline]`；退出码 `0` 通过、`1` issue、`2` 配置/环境错误。
- 复用 `meta.governance.runtime`（issue dataclass/序列化/退出码）、`meta.governance.baseline`（只减校验/stale）、`meta.governance.schema_index`（唯一 YAML 加载入口）。
- JSON 报告：`{version, tool, root, strict, checks:{DTBO-xx:{status,errors,warnings,baselines}}, summary:{errors,warnings,baselines,stale}, issues:[{rule_id,severity,object,field,file,message,fix_hint,baseline_key,owner,expires_on}]}`。
- 配置加载校验：未知顶层键 → 退出 2；豁免/基线缺 `owner/reason/expires_on/approved_by/decision_ref` → 退出 2；`expires_on < today` → ERROR（strict 下同）；`--base` 对比每个 `(rule_id, baseline_key)` 计数，新增/扩大 → 退出 1；不再触发的基线项 → strict 下 ERROR。
- 各规则 `run` 算法（全部无对象 id 字面量）：

| 规则 | 输入 | 算法 | 主要 issue reason |
|---|---|---|---|
| DTBO-01 | schemas | 遍历全部含 transitions 或 legacy rules 的对象：`derive_rule_edges(transitions)` 与 legacy 边集合逐边比对；legacy-only 对象要求登记豁免；忽略展示字段差异 | `rule_edge_mismatch`、`legacy_rules_only`、`exempt_required` |
| DTBO-02 | 代码 AST/文本 + 单测 | 断言 `state_machine_guard` 不再引用 `rules[state_transition]` 直读路径（AST Call/Attribute 扫描）；graph/guard 边集等式由单测参数化锁定 | `rules_first_branch_present`、`guard_graph_diverged` |
| DTBO-03 | schemas | transitions 无 states、from/to ∉ states、terminal 标注（出边为空应有 terminal/closed 分类或豁免）、status 枚举与 states 不等 | `transitions_without_states`、`from_to_not_in_states`、`missing_terminal_flag`、`status_enum_mismatch` |
| DTBO-04 | 代码 AST + 生成物 | 扫描 `meta/core,meta/services` 模块级 `*STATES*`/`*STATUS*` 常量全集（排除映射别名白名单）；`meta/generated/state_codes.py` 与 `sync_state_catalog` 重算一致 | `standalone_state_consts`、`state_codes_drift`、`allowlist_expired` |
| DTBO-05 | schemas + 代码扫描 | 所有 `doc_effect.reversal` 对象具备完整档位字段（或 `orchestrator_only` 登记）；`reversal_profiles.py` 无 `REVERSAL_PROFILES` 字典字面量；两路径引用 `reversal_contract` | `reversal_profile_drift`、`reversal_literal_dict`、`reversal_reader_bypass` |
| DTBO-06 | 规则目录 + 代码扫描 | `meta/generated/doc_flow_rules.py` 与 YAML 目录重算一致；`meta/services,meta/core` 无规则 id 字面量（排除读取层/生成物）；无 `_DEFAULT_POOLS_BY_SOURCE_BO` | `doc_flow_rules_drift`、`rule_id_literal`、`default_pools_table` |
| DTBO-07 | schemas + config + 派生器 | 每个声明 approval 的对象 `build_handlers(obj)` 非空或登记 `decision_exemptions`；`approval_handlers.py` 无 dict 字面量映射；loader 无手写 decision 字典 | `approval_handler_underived`、`approval_static_registry`、`approval_exemption_required` |
| DTBO-08 | 代码扫描 + config | 扫描自建 confirm/post 管线特征（`def confirm/post` + 手工状态写入）→ 必须已迁 lifecycle（无签名特征）或登记 `pending_services`；过期条目 ERROR | `pipeline_unregistered`、`pending_expired` |
| DTBO-09 | schemas + 编目 + 代码扫描 | 每个 `validation_guards` 条目 handler 可 import 解析；`rule_catalog.json` 重算含 guard 条目；guard/interceptor 模块在登记或被 `modules_baseline` 覆盖 | `validation_guard_unresolved`、`guard_not_in_catalog`、`guard_module_unregistered` |
| DTBO-10 | schemas + 归一模型 + 代码扫描 | 见 §12.8；AST 扫描 `field_write_guard.py` 不含 `_state_matches` 定义/直读 YAML 字段策略；新映射形态对象只减 | `field_policy_conflict`、`write_guard_private_evaluator`、`mapping_form_new` |
| DTBO-11 | 代码扫描 + config | `document_confirmation` 仅调用 `DocumentLifecycleService`（AST import/call 约束），调用方白名单只减；禁止新增骨架类 | `confirmation_second_orchestrator`、`confirmation_caller_unregistered` |
| DTBO-12 | 代码结构扫描 + 单测 | 校验/派生/终态判断符号仅允许出现在 `state_machine_contract.py`（AST 扫描旧关键函数/集合比较模式）；调用方须 import 内核 | `duplicated_state_validator`、`non_delegated_caller` |

- 规则 mutant 自测（`domain_tx_bo_gate` 单测）：每规则至少 1 个负例 fixture（删除派生边、删 states、注入字面量 rule_id、加静态 handler、加冲突字段策略、加第二套确认编排、复制一份校验实现等），断言必 FAIL；并含 1 个正例（合法仓库快照）断言通过。

### 12.3 `meta/tools/sync_transition_rules.py`

- CLI：`--root .`、`--check` | `--write`、`--object <id>`（可重复）、`--json`；`--check` 不改文件，差异时退出 1。
- 派生算法：`validate` → 取每个 `transition` 的 `state_field`（缺省 `document.state_field` 或 `status`）、`from`（`'*'` 展开为全部 states 或按现有语义保留）、`to`、`action`；输出 rule `id` 沿用现有 `rule_ids` 约定（`{object}:state_transition:{action}`，若已有同 action 规则则复用其 id），`name/ui_hints/triggers` 按 action 匹配保留；`action_ref` 缺省 `{object}:{action}` 并经 `rule_ids` 动词词表校验；不改变规则顺序以外业务语义。
- `--check` 报告：`{object, missing:[], extra:[], edge_changed:[{action,expected,actual}], legacy_rules_only:bool}`；`--write` 后提示执行 `python -m meta.tools.rule_catalog --write`（编目随批重生，pre-commit 钩子校验）。

### 12.4 `meta/tools/sync_state_catalog.py` 与生成物

- CLI：`--root .`、`--check` | `--write` | `--write-codes`、`--object`、`--json`；`--write` 仅补缺失 states 条目与缺失 `terminal` 标记，不覆盖既有 `label/seq/category`；`--write-codes` 生成常量文件。
- 候选来源：transitions/rules 的 from/to 并集 + `status` 字段默认值/枚举；`terminal` 候选=无出边（需域 owner 在评审中确认，不自动改既有 DDL/语义）。
- `--check` 报告：`{object, missing_states:[], from_to_unknown:[], missing_terminal:[], status_enum_diff:{only_states, only_enum}}`。
- 生成物 `meta/generated/state_codes.py`：头注释「由 sync_state_catalog --write-codes 生成，勿手改」；导出 `STATE_CODES: dict[str, tuple[str,...]]`、`TERMINAL_STATES: dict[str, tuple[str,...]]`、`states_of(obj_id) -> tuple[str,...]`；`domain_tx_bo_gate` DTBO-04 重算比对。

### 12.5 `meta/core/reversal_contract.py`

- API：`get_profile(object_id: str) -> dict | None`（返回与旧 `REVERSAL_PROFILES[obj]` 同形 dict：`mode/commitment/close_guard/reason_required/edges` 等）、`get_all_profiles() -> dict[str, dict]`、`requires_reason(object_id)`、`close_guard_enabled(object_id)`；无对象 id 硬编码。
- schema 字段映射（新增字段均为可选增量，无 DDL 变化）：

| 旧 `REVERSAL_PROFILES` 键 | 新 schema 路径（`doc_effect.reversal`） | 缺省 |
|---|---|---|
| `mode` | `mode`（`red_reverse|red_ink|counter`） | 现字典值逐对象迁入 |
| `commitment` | `commitment`（`no_revert|release_remaining`） | 现字典值 |
| `close_guard` | `close_guard`（bool） | 现字典值 |
| `reason_required` | `reason_required`（bool） | 现字典值 |
| `edges` | `edges: [{rule_id, source_bo}]` | 现字典值；rule_id 必须 ∈ 规则目录 |
| — | `from_states/to_state/idempotent_states/order/create_document/write_audit_fields`（已有） | 不变 |

- `reversal_profiles.py` 仅保留枚举（`REVERSAL_MODES` 等）与兼容 facade：`REVERSAL_PROFILES` 不再有字典字面量（若需保留名称，定义为 `__getattr__`/惰性 `get_all_profiles()` 视图）；`reversal_orchestrator.reverse_document/reverse_document_edges/execute` 与 `doc_flow_reversal` 统一读 `reversal_contract`。
- 8 个 schema-only 对象（`delivery/grir_accrual_run/rebate_*/receipt_line/retail_returns/retail_transactions`）：若仍走 orchestrator 路径，在 `domain_tx_bo_governance.yaml reversal.orchestrator_only` 登记；否则补齐档位字段。

### 12.6 `meta/tools/doc_flow_rule_catalog.py` 与生成物

- CLI：`--root .`、`--check` | `--write`、`--json`；输入复用 `meta.core.doc_conversion_contract.load_declared_rule_catalog`（唯一加载器），输出 `meta/generated/doc_flow_rules.py`。
- 生成物 API：`RULE_IDS: frozenset[str]`、`get_rule(rule_id) -> dict`（不存在抛 `KeyError`/`ValueError`）、每规则 `RULE_ID_<UPPER_SNAKE>` 常量；头注释生成标记；`DTBO-06` 重算 digest 比对。
- 服务层字面量清零映射（示例）：`shipment_service.DOC_FLOW_RULE_ID = RULE_ID_SHIPMENT_LINE_TO_ISSUE_TXN`；`inventory_issue_service`、`transfer_order_service`、`freight_order_service`、`transfer_order_from_allocation`、契约/订单守卫与拦截器、`doc_flow_reconcile`、`reversal_profiles` 同理；schema `doc_flow.pools`/`edges` 中的 rule_id 字符串属元数据，由 `doc_flow_rule_catalog --check` 校验成员存在。
- 删除 `doc_flow_schema._DEFAULT_POOLS_BY_SOURCE_BO`；`doc_flow_registry.get_pools()` 对未声明对象返回 `[]`（fail-closed），并更新既有默认池断言测试。

### 12.7 `meta/core/approval_handlers_factory.py`

- API：`build_handlers(object_id: str) -> HandlerPair | None`、`derive_submit_spec(object_id) -> SubmitSpec | None`、`derive_withdraw_spec(object_id) -> WithdrawSpec | None`；`approval_handlers.py` 仅组合导出（`SUBMIT_HANDLERS`/`WITHDRAW_HANDLERS` 兼容视图由 factory 惰性生成，不再是字面量字典）。
- 派生算法：
  1. 读 `approval_meta_loader` 的 `approval` 元数据；无 → `None`；
  2. submit：`approval.submit.action`（缺省 `submit`）在对象 `action_runtime`/`transitions` 中存在 → 动作型；否则 `crud_update status=submitted`；`approval_meta_loader` 删除手工 decision 字典，改 `decision_exemption(object_id, decision)` 查询 `approval.exemption` 或治理配置；
  3. withdraw：`approval.withdraw.strategy` 缺省 `status_revert`（`target` 缺省 `draft`）；`transfer_order` 等特殊策略以枚举名注册在 factory 的策略映射（按 strategy 名分派，不按对象 id 分支），在对象 YAML 显式声明 `approval.withdraw.strategy: transfer_order`；
  4. 解析结果写进 `approval_meta_loader` 的缓存；所有 31 个 approval 对象必须可派生或命中 `approval.decision_exemptions`。
- 行为等价基线：以现有 `WITHDRAW_HANDLERS`/`SUBMIT_HANDLERS` 6/8 类型为旧快照，`test_approval_handlers_factory.py` 逐对象断言派生结果与旧处理器同语义（提交状态、撤回目标状态、幂等、回读校验）。

### 12.8 DTBO-10 交叉一致性算法

```python
def check_field_policy_consistency(ctx):
    for obj_id, raw in ctx.schemas.items():
        decls = normalize_field_policies(raw)          # field_policy_model 唯一归一入口
        states = state_machine_contract.build_graph(obj_id).states or [None]
        for state in states:
            by_field = defaultdict(list)               # field -> [(mechanism, effect)]
            for d in decls:
                if not state_matches(d.when, state): continue
                for f in expand_fields(d):             # fields 或 freeze_all_except 展开 ∪ except
                    by_field[f].append((d.source_mechanism, d.effect, d.rule_key))
            for field, entries in by_field.items():
                restricting = [e for e in entries if e.effect in ('readonly', 'forbidden', 'frozen')]
                allowing = [e for e in entries if e.effect in ('editable', 'allow_except')]
                if restricting and allowing and not has_override(ctx, obj_id, field, state, entries):
                    yield Issue(rule_id='DTBO-10', object=obj_id, field=field,
                                reason='field_policy_conflict', kind='readonly_vs_allowing', entries=entries)
```

- 归一模型 `NormalizedFieldPolicy` 增加 `source_mechanism`（`state_field_policies|field_policies|field_freezes`）与 `rule_key`（`id` 或 `<field>`）；`expand_fields` 对 `freeze_all_except=true` 展开为「对象全部字段 ∪ except 白名单」并按「除 except 外全部受限」语义记录（`allow_except` 仅豁免 except 字段）；该语义与 `field_freeze.assert_unlocked` 一致。
- override 查询：`domain_tx_bo_governance.yaml field_policies.overrides[]` 条目 `{object, field, state, allow: [mechanism], reason, owner, expires_on, approved_by, decision_ref}`；命中则降级 warning 并带台账字段输出。
- `receipt.yaml` 作为固定 fixture：posted 态下 `field_policies.receipt_posted_readonly`（含 `actual_arrival_date`）与 `field_freezes.receipt_posted_immutable.except`（含 `actual_arrival_date`）必须由 §9#10 裁定后通过。
- 新映射形态拦截：若 `field_policies` 为映射且对象不在 `legacy_mapping_objects` → ERROR `mapping_form_new`；`when.state` 不在 states → `unknown_state`（复用内核）。

### 12.9 `validation_guards` 模型与接入文件清单

| 文件 | 改动 |
|---|---|
| `meta/core/models.py` | 新增 `ValidationGuardDef(id, type, handler, trigger, severity, message)`；`MetaObject.validation_guards: list[ValidationGuardDef] = field(default_factory=list)` |
| `meta/core/yaml_loader.py` | 解析顶层 `validation_guards`（对象反序列化），委托 `state_machine_contract` 校验 `trigger` 词表；若改动派生/缓存逻辑须同步 bump `_DIR_CACHE_VERSION` |
| `meta/core/declaration_schema.py` | 顶层允许键 + 子字段类型/必填校验；`handler` 形如 `module:callable` |
| `meta/core/rule_ids.py` | `RULE_KINDS` 增加 `guard`；ID 生成 `<object>:guard:<slug>`；重生成 `.rule_ids_snapshot.json` |
| `meta/tools/rule_catalog.py` | 收集 `validation_guards` 条目、handler 为 consumer、关联测试为 tests；重生成 `rule_catalog.json` |
| `meta/core/rule_impact.py`（若存在） | guard 符号进入影响面索引（当前仓库无此模块，未新增） |
| `meta/tools/domain_tx_bo_gate.py` | DTBO-09 规则（见 §12.2 表）；mutant：删除条目 handler → FAIL |
| `meta/config/domain_tx_bo_governance.yaml` | `guards.modules_baseline` 初始化（实际扫描 84 模块：82 顶层 + 2 子目录 mixin；7 个试点模块移出后基线 77 条，带审批字段） |

### 12.10 分批实施交接清单（每批固定动作）

1. **准备**：`git worktree add ../dtbo-mN-worktree -b agent/dtbo-mN`；读本 spec §0 + 对应 M 段 + §12 契约；不改主工作树。
2. **实施**：先写/改 fixture 与等价测试（旧行为快照），再改实现；所有新声明/豁免写治理配置（带审批字段），不写测试白名单常量。
3. **验证（worktree，`$env:TEST_PROJECT_ROOT=<wt>`）**：目标测试 `python d:\filework\test.py --file <paths>`；`python -m meta.tools.domain_tx_bo_gate --strict --check DTBO-xx`；`metadata_gate --steps domain_tx_bo_gate,transaction_meta_gate,declaration_gate,identity_contract`；`sync_schema --check --against snapshot --tracked-only`；`rule_catalog --check`（若生成物/规则变化则先 `--write` 随批提交）。
4. **提交/合入**：conventional commit；pre-commit 全绿（`rule_catalog`/`dp`/UI 视图钩子）；`git -C D:/filework/excel-to-diagram merge --ff-only agent/dtbo-mN`；记录 `git log --oneline -1` 新 hash。
5. **回填**：更新本 spec §10 行（commit + 验证摘要 + 基线数量前后值）与 §11 对应 `DT-MD-xx` 状态；更新 `docs/specs/INDEX.md`（由钩子自动生成）；清理 worktree/分支（`git worktree remove --force` + `git branch -d`）。
6. **禁止**：本批顺带改业务语义/过账/库存/财务/审批策略；跨批混合提交；放宽基线或新增无到期豁免；跳过 §7.2 全量验收。



