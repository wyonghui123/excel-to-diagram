# 领域事务/业务流程级 BO 层单一事实收口规格（DTBO，v1，2026-12-24）

> **v1.1（2026-12-26）**：M0–M7 全部完成且台账清零后，追加 §13「BO 层系统分析增补」——沉淀单据共性 9 面收口结论，登记候选规则 DTBO-13（组合根平台 Action 声明化）/ DTBO-14（数量守恒不变量声明化）与 G6 豁免到期治理；core 域内容物理搬家归分层 spec §13.10，不在本 spec 开工作包。§13 为分析→细化性质，**待评审实施**。
> **v1.2（2026-12-26 同日）**：§13 补行业对标（§13.7，SAP BOPF/RAP × 金蝶 BOTP × Dataverse × Odoo）与候选规则 DTBO-15（单据草稿轻量机制，is_draft 声明）/ DTBO-16（Determination 声明化）；G-C 字段级变更文档核实已闭环（audit v2 逐字段 diff，§13.10），G-D BO 实例归档远期记账。
> **v1.3（2026-12-26 同日）**：§13.11 二次评审（过度设计批判）——**DTBO-16 撤销**（RuleType.DEFAULT 全链已存在，373 个 YAML 采用率为 0，缺的是采用率不是新词汇表）、**DTBO-15 降级**（`category: draft`/`is_initial` 声明与守卫已存在，并入声明规范零代码）；DTBO-13 保留（先非 auth 17 个）、DTBO-14 保留但缩批（首批 1 条守恒链注记，不做通用 DSL）。终版候选 = DTBO-13/14。新增方法论：新候选规则立项前必须先跑「已有机制检索」。
> **v1.4（2026-12-26 同日）**：§13.12 三次复核修正 §13.11 两处误判——①「采用率为 0」实为 **2 条**（items 试点，脚本级复核排除 ui.actions 假阳性）；②「零新代码」不成立：实测**触发过滤陷阱**（DEFAULT 声明 triggers≠BEFORE_SAVE 时挂载点永不执行且无告警）与 **pseudo 取值缺口**（source_type 无 today/user/org，域 service 315 处 setdefault 无法迁移）两处机制实锤缺陷。新增 **DTBO-17 DEFAULT 规则复兴**（陷阱修复 + pseudo 取值 + customer_invoice/sales_order 首批迁移 + 采用棘轮）。方法论补全：三轮根因审查——存量机制采用率 ≈0 时必须查「机制本身是否挡路」，不能只归咎「没人用」。
> **v1.5（2026-12-26 同日）**：§13.13 实现方案细化与任务分解——DTBO-17 D1–D4 逐步挂点/验收/回滚、DTBO-13 声明 schema + 18 项迁移批次表 + 棘轮、DTBO-14 注记 schema + 扫描器 + 首批主链实例、分批交接清单与实施顺序；**勘误 §13.2/§13.3「25 个」为 26 个**（实测 `registry.register` 调用数，分类和亦为 26），「非 auth 17 个」修正为 18 个；登记 D3-P0 阻塞项（customer_invoice 7 处 setdefault 不经 apply_defaults 挂载点，迁移前必须验证）。**仍为待评审实施，未改代码**。
> **v1.6（2026-12-26 实施完成）**：§13.13 全部批次落地 —— DTBO-17 D1 `18e070ee` / D2 `11c1e87a` / D3 实证 `7e9f9b6e`（裁决「仅记录不迁移」）/ D4 `afffe84e`；DTBO-14 `88c7e377`；DTBO-13 批 A–D `bf196af9`·`23740ba0`·`24da35b1`·`336bd7ba` + 门禁 `f7231126`·`8708cca9`。DTBO 规则集 15 条（DTBO-01..14 + DTBO-17）`--strict` 全 PASS；§13.13.4/§13.13.5 回填状态与处置结果，§13.13.6 登记遗留待办，§13.14 为 T2–T6 细化方案（待排期）。

> **v1.7（2026-12-26 同日）**：§13.15 新增「BO 与关系业务逻辑审视」（只读全量盘点 625 schema / 1204 关系，产出 O1–O7 七项细化方案 + 5 项待决策 D-O1..D-O5）。核心发现：① `deliveries`/`delivery_lines` 被 4 个 BO 共表（P0）；② 22/24 个 `*_snapshot` 字段无不可变保护（P0）；③ 12 个服务文件直写 `status` 不走 `apply_state`（P1，`change_control_service` 对应 `change_request` 已声明 transitions）；④ 30 个 BO 有 `states` 无 `transitions`（P1）；⑤ 221 个关系孤岛、7 个死对象、10 处隐式系统列约定。健康项：悬空 target 0、12 对双向关系均不同列。**仍为待评审实施，未改代码**。

> **v1.8（2026-12-26 同日）**：§13.15.11 门禁化方案（把 O1–O7 固化为 7 条静态检查 G-O1..G-O7，分三层落点：`domain_tx_bo_gate` 新增 DTBO-18 / 新工具 `model_health_check.py` / pytest 棘轮，存量走 baseline 只减不增，分 H1–H4 四批）+ §13.16 行业对标（Dataverse `EnforceStateTransitions`+`TransitionData`、SAP 状态参数文件与 BS22、Salesforce Health Check 基线打分与「遗留堆积」域、金蝶 BOS 字段锁定性、Odoo `_inherits`）。据对标给出 2 处修正：① `apply_state` 对未声明 `transitions` 的对象应**拒绝**而非放行；② `model_health_check` 输出格式参照 Solution Checker（规则号/严重级/位置/修复锚点 + `--write-baseline`）。

> **v1.9（2026-12-26 同日）**：§13.17 新增「单一事实（SSOT）审视」—— 按「同一业务事实是否有唯一声明真源」再盘一次，产出 S1–S8 多真源清单 + 收口方案 + D-S1..D-S3 待决策。关键实证：① **S1 状态真源三轨**（transitions → rules 派生 → 服务 SQL 直写）；② **S2 字段不可改有 4 种声明位置**（`field_policies` 164 条 readonly / `validation_guards` 123 条 guard_rule / `fields[].readonly` 10 处 / transition 级 `state_field_immutability` 6 个 schema）；③ **S3 默认值双真源**（schema 内无双写，但服务层 `or` 兜底仍在 4 处：catalog:146-147 / quality:165-166 / recruiting:253 / performance_admin:413）→ 新增门禁 G-O8；④ S8 的 55 个无出边初始态是 O4 下游表现，非新矛盾。S7（关系真源 vs 物理 FK）标为待取证。

> **v1.10（2026-12-26 同日）**：§13.18 待确认项分析与建议 —— 对 D-O1..D-O5 / D-S1..D-S3 共 8 项做证据化分析并给推荐（6 项采纳且低风险、D-S3 修正原选项表述、D-O5 改为「全量分 2 批 + 可显式豁免」）；含 **数字更正**（快照字段实测 26 个 / 2 受保护 / 24 无保护，DTBO-18 baseline 取 24）与关键证据（`delivery` 代码引用 369 vs 其余 3 个 0；真孤岛 180 而非 221；`created_by` 33 个字段仅 1 条关系；DDL 已有 1047 条 FK 由 relations 派生）。

> **v1.11（2026-12-26 同日）**：§13.19 元数据模型驱动审视（625 schema / 106 个顶层键的键位使用矩阵）—— M1 多容器 4 组（**字段只读实为 6 种**、守卫 2 容器、默认值 3 容器 + 服务兜底、校验 2 种）；M2 声明不生效 1 例（`engineering_change_line` 声明 `requires_state_machine: true` 却 0 态 0 迁移）+ 已核实 `state_field_policies` 键与 `states[].code` 无违规（大小写混用非缺陷）；M3 死键 3 个（`context_levels`/`filter_dependencies`/`conditional_required_examples`）+ 长尾键 30 个分「平台能力/实验遗留」；发现 `write_owners`（9 schema）是 S1 写路径的元数据表达但闲置。**同步更正 §13.17 S2（4→6 种、`state_field_immutability` 在顶层 `guards` 而非 transition 级）与 S3（2→3 容器）**。

> **v1.12（2026-12-26 同日）**：§13.20 元数据模型驱动审视实现方案 —— 用户拍板 **D-M1 / D-M2 / D-M3 采纳推荐项**，**D-M4 先做治本评估**：取证确认 `write_owners` 仅 9 schema + 仅静态契约消费（`org_relation_contract` / `masterdata_target_contract` / `declaration_consumers`），**运行时零强制**；O3 存量按表与 schema 交叉后真实面为 **16 个（文件,表）命中（业务 10 / 工具种子 6）**，另有 9 处属「有 states 无 transitions」（O4 下游）、5 处无 schema 系统表；附带发现 `TransitionService.apply` 仍 **fail-open**（§13.16 修正 1 的真实落点是它而非 `apply_state`）。**D-M4 结论：取「静态棘轮 + 状态列写入口单轨化」组合，不推广 `write_owners`**（避免与 `transitions` 构成第二真源）。给出 M-A..M-D 的 P1–P5 分批实施表（文件/验收/回滚/风险）。

> 状态：**§13.13 已实施完成（2026-12-26，v1.6）；§13.15 待评审（v1.7）；§13.15.11 + §13.16 待评审（v1.8）；§13.17 待评审（v1.9）；§13.18 待拍板（v1.10）；§13.19 待评审（v1.11）；§13.20 实现方案（D-M1/M2/M3 已采纳，D-M4 评估完成；P1–P4 已实施，P5 已全量完成，v1.14）**（此前：已细化待评审，v2；审视基线 main `f517a9e0`，v2 增补基线 main `f784b272`）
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

---

## 13. BO 层系统分析增补（2026-12-26，分析→细化）

> 背景：对「领域业务事务单据 BO 层」做整体系统性分析后，确认 M0–M7 已把单据 9 大共性面（状态机/状态目录/状态常量/确认编排/冲销/转单/审批/字段策略/不变量登记）全部收口为「YAML 单一真源 + 单一解释器 + fail-closed 门禁」。本节沉淀分析结论，并登记两个新候选规则（DTBO-13/14）与一项治理到期事项；**均为待评审实施，不在已完成范围**。

### 13.1 分析结论（一句话）

纵切已收口、横切有残留：新增一张领域单据只需写 YAML（schema + transitions/states + action_runtime + doc_flow.pools + approval + validation_guards），平台自动提供状态机、9 步确认、审批派生、组织/租户/审计全套能力；剩余解耦工作是「core 内域内容文件物理搬家」（归 `spec-platform-layering-domain-axis-refinement-2026-12-04` §13.10 T21/T22/T23），不涉及本 spec 机制改造。

### 13.2 现状快照（2026-12-26 实测，worktree agent/domain-layering）

| 维度 | 数值 |
|---|---|
| meta/core 模块 | 598 py 文件（最重 yaml_loader 220KB / action_executor 173KB） |
| schema 对象 / 含 status / 顶层 document | 638 / 347 / 121 |
| `action_runtime` 声明 | 83 文件 / 363 动作（声明优先 + 棘轮迁移） |
| Python 组合根注册 | 25 个（auth 5 / profile 1 / crud 2 / ops 2 / function 4 / enum_type 3 / allocation 2 / amount.recalc 1 / version 1 / subscription 1 / project_baseline 2 / doc_flow 2） |
| 拦截器 | 36 个（租户/权限/审计/锁/级联/写域/组织链） |
| validation_guards | 123 条 / 77 模块全登记 |
| DocumentLifecycleService 接入 | 12 服务（pending_services 清零） |

### 13.3 候选规则 DTBO-13：组合根平台 Action 声明化（G4）

**问题**：`bo_action_registrations.py` 内 12 类 25 个平台级 Action（user.\* / batch_save / audit.\* / allocation.\* / amount.recalc / doc_flow.derive|reverse 等）仍是 Python 硬注册。它们不属于任何业务对象 YAML（或归属对象为 `*`），无法走现有 `action_runtime` 声明机制；新增平台 Action 仍需改组合根代码。

**目标**：新增 `meta/config/platform_actions.yaml`（或等价声明位置），按 `action_runtime` 同构模型声明平台级 Action（action_ref/handler_ref/permission/governance/org_scope 四要件沿用 `bo_action_contract` 校验）；`register_all_bo_actions` 改为「声明优先加载 platform_actions + YAML action_runtime + 剩余 Python 块」，并加棘轮：Python 注册块只减不增，迁完删除。

**边界**：不改 handler 实现与权限语义；auth 类动作如涉及启动顺序（无 schema 上下文）允许保留 Python 块并登记基线；`composition_root_modules` 剔除逻辑不变。

**验收**：`domain_tx_bo_gate --check DTBO-13` 全量注册数 == 声明数 + Python 存量数；逐条四要件校验通过；行为等价回归（登录/批量保存/金额重算/doc_flow 动作各 1 条 golden）。

### 13.4 候选规则 DTBO-14：数量守恒不变量声明化（G5）

**问题**：单据共性中唯一未元数据化的是数量守恒（上游良量 ≥ 入库量 ≥ 发运量三层守恒）。现状散在域 service 校验 + `meta/core/fulfillment_qty_materializer.py` / `fulfillment_static_scan.py`，M5 只做了身份登记（`validation_guards`），无统一声明模型——新增一条守恒链要改多处代码。

**目标**：扩展 `validation_guards` 新增 kind=`invariant`（或并列 `conservation` 声明块）：声明形如 `{id, chain: [source_bo.field → mid_bo.field → target_bo.field], op: ">=", scope: line/header}`；`rule_ids` 扩展受控 ID；`fulfillment_static_scan` 改为消费声明做静态核对；运行期校验仍由既有 guard handler 按引用执行（M5 同款「只登记身份，不换执行器」起步，后续再评估统一求值器）。

**边界**：不改任何过账/发运业务语义；首批只登记生产→交货→发运主链（工单良量/入库量/发运量）与调拨链，其他链路按域 owner 分批。

**验收**：声明↔handler 映射可解析、rule_catalog 纳入 invariant 条目、mutant（删声明/改 chain 方向）必须 FAIL；既有履约守恒测试全绿。

### 13.5 治理到期事项（G6）

- `state_machine.enum_only_exemptions` 11 条 + `no_declaration_exemptions` 4 条，到期 2027-06-30，归属域 owner 补 transitions/states；到期前 `domain_tx_bo_gate` 会自动 ERROR，无需新增机制。
- 提醒：`customer_credit_release_request` / `fulfillment_order` 等 4 个无声明 document 是信用释放/履约主链对象，建议优先排期，不要拖到过期。

### 13.6 与分层 spec 的交叉引用

- core 内域内容文件（retail_guards / omni_guards / fulfillment_* / work_order_commands / asset_rule_codes / contract_clause_rule_engine / pricing_seed / *_masterdata_seed / stocking_type_policy 等约 10 个）、core→services 54 行 import、跨域直连 33 对/139 引用、D06 在 L1 16 文件——**全部归 `spec-platform-layering-domain-axis-refinement-2026-12-04` §13.10 的 T21/T22/T23 靶点**，本 spec 不重复开工作包。

### 13.7 行业对标结论（2026-12-26，SAP BOPF/RAP × 金蝶 BOTP × Dataverse × Odoo）

以 SAP BOPF/RAP（Action/Determination/Validation/Query 四要素 + 状态管理/变更文档/取号/锁/草稿）为主轴，交叉金蝶 BOTP（转换路线/下推/选单）、Dataverse（业务规则/计算列/汇总列）、Odoo（自动化规则触发器五类）做能力对标，16 项能力判定：

| 分层 | 能力 | 结论 |
|---|---|---|
| 底盘（9 项全达标，对齐度 ~90%） | 状态机/动作契约/校验/转单/取号/锁/授权/审批/无代码规则 | 取号（gapless+peek/preview）与状态×字段策略（三声明归一）持平或优于行业默认 |
| 必要有缺口（3 项） | **G-A 草稿**（BOPF/RAP draft 一等公民，国内单据普遍有草稿态）→ DTBO-15；**G-B Determination 声明化**（四要素独缺声明式触发点）→ DTBO-16；**G-C 字段级变更文档** | G-C 已核实闭环（见 §13.10），无需立项 |
| 远期（1 项记账） | **G-D BO 实例归档**（BOPF Data Archiving；单据量到千万级才成硬问题） | 不立项，到期前评估 |

### 13.8 候选规则 DTBO-15：单据草稿机制（G-A，轻量方案）

**问题**：平台级无草稿基础设施。BOPF/RAP 的 draft 是「草稿缓存表与生产数据隔离、激活时才落生产」的重型方案；国内单据语义普遍是「草稿是一种状态」。目前各单据仅靠状态机里个别 draft 状态，无统一的编辑锁、草稿保留与激活语义约定。

**目标**（轻量，不做缓存表）：以**声明规范 + 平台语义**承载——
1. schema 声明规范：单据首个状态声明 `is_draft: true`（transitions 声明侧扩展），平台据此授予草稿语义（可编辑/可删除/不进统计/允许任意撤回到草稿）；
2. 编辑锁复用 `lock_interceptor`（乐观锁已有），草稿态默认启用悲观编辑锁（防多人同时编辑同一草稿）；
3. 激活语义 = 现有状态机 `build_state_graph` 的 draft→首审态迁移，复用确认编排；draft 态字段策略由 FieldPolicyEngine 按 is_draft 调整（草稿可空字段集）。

**边界**：不建草稿缓存表、不改生产表结构；不引入 RAP 式 draft admin API；存量单据已用 `draft` 状态码的（白名单 27 清零后的现存声明）需迁移到 is_draft 声明。

**验收**：`domain_tx_bo_gate --check DTBO-15`：含 draft 状态的对象 100% 有 is_draft 声明；mutant（删 is_draft/草稿态进统计口径）必须 FAIL；golden：草稿→激活→撤回全链路 1 条。

### 13.9 候选规则 DTBO-16：Determination 声明化（G-B）

**问题**：BOPF 四要素（Action/Determination/Validation/Query）中，Action（action_runtime）、Validation（validation_guards）、Query（查询引擎）均已声明化，唯 Determination（字段派生/自动赋值：on_create 补默认、on_change 联动、on_status_enter 结算日期等）仍散在域 service 代码与个别规则引擎调用里，无声明式触发点——新增一条「状态进入已确认时自动带出交货日期」要改多处代码。

**目标**：schema/`action_runtime` 增 `determinations` 声明段：
```yaml
determinations:
  - id: det_delivery_date_on_confirm
    trigger: on_status_enter        # on_create | on_field_change | on_status_enter
    when: { status: confirmed }     # trigger 参数
    source: handler_ref             # rule_ref（复用规则引擎）| handler_ref（复用 handler）| field_copy
    assign: [{ field: delivery_date, from: param:requested_date }]
```
求值复用现有规则引擎（rule_ref）或既有 handler（handler_ref），**不新造求值器**；执行点挂 ActionExecutor 写入路径（create/update/transition 后），与 validation_guards 同款「声明↔实现映射可解析」门禁。

**边界**：只覆盖赋值/派生类逻辑，不改校验（validation_guards 已管）、不碰过账与守恒（DTBO-14 范畴）；首批只迁移散落最广的 2–3 类触发场景（创建默认值、状态进入派生、单字段联动），其余按域 owner 分批。

**验收**：`domain_tx_bo_gate --check DTBO-16`：声明↔handler/rule 映射全量可解析；mutant（删声明/改 trigger 参数）必须 FAIL；与 validation_guards 执行顺序契约固定（determination 在 validation 前）；golden：on_create 默认值 + on_status_enter 派生各 1 条。

### 13.10 G-C 核实结论与 G-D 记账

- **G-C 字段级变更文档：已闭环，无需立项**。核实证据：[action_executor.py](file:///D:/filework/domain-layering-worktree/meta/core/action_executor.py) `log_update` → `_detect_changes(old_data, new_data)` 逐字段生成 `field_name/old_value/new_value` 审计行（排除 updated_at/updated_by 等系统字段防误判），叠加 change_set_id 一次保存归组、exclude_fields 敏感字段排除、revision_policy 对 changed_fields 的检查——等价于 BOPF change documents 的字段级 before/after 能力。
- **G-D BO 实例归档：远期记账**。仅审计有冷热归档（audit_logs_archive + audit_logs_effective 视图）；业务单据表级归档等单据量到千万级再评估，届时优先复用审计归档的分区/归并模式。

### 13.11 二次评审：过度设计风险批判（2026-12-26 同日，证据复核）

> 对 §13.3–§13.9 的四个候选做一轮「自我批判」复核：逐项用代码证据检验「问题是否真实存在、平台是否已有等价机制、声明化的边际收益是否覆盖边际成本」。结论：**DTBO-16 降级撤销、DTBO-15 降级为规范口径、DTBO-13 保留、DTBO-14 保留但缩小首批范围**。

#### 13.11.1 逐项批判与裁决

| 候选 | 过度设计风险（实测证据） | 裁决 |
|---|---|---|
| **DTBO-15 草稿** | **平台已有草稿声明与守卫**：status 枚举原生支持 `category: draft` + `is_initial: true`（[sales_order.yaml#L485-L508](file:///D:/filework/domain-layering-worktree/meta/schemas/sales_order.yaml#L485-L508)），state guard 测试按 `is_initial/category=initial` 判初始态并**兜底把 `draft` 加入初始集**（[test_state_guard_all.py#L307-L319](file:///D:/filework/domain-layering-worktree/meta/tests/service/state/test_state_guard_all.py#L307-L319)）；`draft_batch_save` 服务与 action_runtime 里的 batch_save 声明已在。缺的只是「is_draft 语义（可编辑/不进统计）」**文档化**，不需要新机制。原方案里的悲观编辑锁是锦上添花，收益低。 | **降级**：撤销独立 gate（原 DTBO-15），改为状态机声明规范一节：要求草稿态用 `category: draft` 声明（已有 68 缺口归零机制自然覆盖），补一行「draft 不进业务统计口径」的口径约定。**零新代码**。 |
| **DTBO-16 Determination** | **机制已全量存在，且 YAML 采用率为 0**：`RuleType.DEFAULT` 属性确定规则有完整链路——解析器 `parse_default_rule`（target_fields/source_type/apply_mode/apply_on/recompute/change_source 全套语义，[yaml_loader.py#L3335](file:///D:/filework/domain-layering-worktree/meta/core/yaml_loader.py#L3335)）+ 求值器 `apply_defaults`（target_field 分组 + 首个命中获胜 + change_source 感知，[rule_executor.py#L2247](file:///D:/filework/domain-layering-worktree/meta/core/rule_executor.py#L2247)）+ create/update 双挂点（[action_executor.py#L1796/L2235](file:///D:/filework/domain-layering-worktree/meta/core/action_executor.py#L1796)）+ dry-run 试算；RuleTrigger 已有 13 个触发点枚举（ON_CHANGE/BEFORE_CREATE/AFTER_CREATE/...，[models_enums.py#L122](file:///D:/filework/domain-layering-worktree/meta/core/models_enums.py#L122)）。**但 `meta/schemas` 373 个 YAML 中 `type: default` 规则为 0、`triggers:` 为 0**——说明缺的不是「新声明段」，而是**存量 DEFAULT 机制从未被业务 YAML 采用**。在此之上再发明 `determinations:` 段 = 同语义第二套词汇表，是教科书式重复造轮子。 | **撤销**：删去 DTBO-16 与 `determinations:` 提案。改为**采用率问题**：域 owner 迁移存量 on_create 默认值/on_change 联动到已有 DEFAULT 规则（首批 2–3 个域），并在规则中心暴露 dry-run 试算；on_status_enter 触发点若确有需求，**在 RuleTrigger 枚举上加一个值**（1 行）而非新声明模型。验收并入规则声明采用率口径，不设独立 gate。 |
| **DTBO-13 组合根声明化** | 复核确认 25 个 Python 注册是「平台级、无归属对象」，现有 action_runtime 机制覆盖不了，且组合根在 services 内属合法形态——问题真实但**收益中等**：改完也只是把 25 个注册块从 .py 搬到 YAML，运行时行为不变。风险点：auth 类动作在无 schema 上下文时加载顺序敏感。 | **保留**，但降优先级：P2，排在 DTBO-14 之后；先做无加载顺序依赖的 17 个（非 auth 类），auth 5 个保留 Python 块登记基线。 |
| **DTBO-14 守恒不变量** | 问题真实（守恒散在域 service + fulfillment_*），但原方案「validation_guards 扩 kind=invariant + 静态扫描消费」涉及声明模型、求值挂点、扫描器三处改动，而首批实际只需覆盖**生产→交货→发运一条主链**。为一条链建通用不变量 DSL = 过早抽象。 | **保留但缩批**：首批不做通用 DSL，仅在 `validation_guards` 现有登记上加 `conservation_chain` 注记字段（声明三元组文本 + handler 引用），静态扫描只做「声明存在性 + 指向 handler 可解析」校验；通用求值器与 DSL 推迟到第三条守恒链出现时再评估（YAGNI 熔断）。 |

#### 13.11.2 复核后的 §13 候选全集（终版）

| ID | 内容 | 优先级 | 形态 |
|---|---|---|---|
| DTBO-13 | 组合根 25 个平台 Action 声明化（先非 auth 17 个） | P2 | YAML 声明 + 棘轮 |
| DTBO-14 | 守恒链注记登记（首批 1 条主链，非通用 DSL） | P2 | validation_guards 扩展注记 |
| ~~DTBO-15~~ | ~~草稿机制~~ → 并入状态机声明规范（category: draft 已有） | — | 规范条文，零代码 |
| ~~DTBO-16~~ | ~~determinations 声明段~~ → 并入 DEFAULT 规则采用率迁移 | — | 存量机制采用，零新代码 |

**方法论沉淀**：行业对标（§13.7）回答「行业有什么」，二次批判（本节）回答「我们已有什么」——两者缺一不可；仅凭对标得出缺口清单会系统性高估工作量（本案高估 2 项/4 项）。后续凡新候选规则，必须先跑「已有机制检索」：grep RuleType/rule_type_registry/RuleTrigger/enum category 确认等价物不存在，才允许立项。

### 13.12 三次复核：DEFAULT 采用率 ≈0 的根因与哪些该采用（2026-12-26 第三轮，修正 §13.11 两处误判）

> §13.11 撤销 DTBO-16 时写「`type: default` 采用率为 0」——经脚本级复核（顶层 `rules:` 段内逐行扫描，排除 `ui.actions[].type: default` 按钮样式假阳性），**真实采用数是 2 条**（仅 [items.yaml#L1284-L1302](file:///D:/filework/domain-layering-worktree/meta/schemas/items.yaml#L1284-L1302) 2026-10-06 试点：毛重默认，state_transition 504 条 / validation 9 条 / constraint·anchor_policy 各 1 条）。「≈0」结论不变，但根因分析必须修正：**不只是没人用，机制本身有两处实锤缺陷挡住了采用**。

#### 13.12.1 采用率 ≈0 的三个根因（代码级证据）

| # | 根因 | 证据 | 影响 |
|---|---|---|---|
| ① | **触发过滤陷阱**：`apply_defaults` 默认 `trigger=BEFORE_SAVE`，create/update 挂载点均不传 trigger（[action_executor.py#L1796/L2235](file:///D:/filework/domain-layering-worktree/meta/core/action_executor.py#L1796)）；过滤条件 `not r.triggers or trigger in r.triggers`（[rule_executor.py#L2196](file:///D:/filework/domain-layering-worktree/meta/core/rule_executor.py#L2196)）⇒ 按 rules: 段惯例写 `triggers: [before_update]` 的 DEFAULT 规则**永不执行且无告警**。items 试点恰好未写 triggers 才幸存。 | [action_executor.py#L1796](file:///D:/filework/domain-layering-worktree/meta/core/action_executor.py#L1796) | 「写了不生效」暗坑，无人踩过则无人敢用 |
| ② | **取值类型覆盖不了刚需场景**：`source_type` 仅 constant/field/expression/cross_object 四类（[rule_executor.py#L989-L1009](file:///D:/filework/domain-layering-worktree/meta/core/rule_executor.py#L989-L1009)），而域内最常见默认值是动态语义——`invoice_date = 今天` 在 [customer_invoice_actions.py](file:///D:/filework/domain-layering-worktree/meta/services/customer_invoice_actions.py) 重复 **7 处** `setdefault('invoice_date', today_str())`；域 service 共 **315 处 setdefault**、115 处条件空值赋值。 | customer_invoice_actions.py L79/L111/L148/... | 声明式写不出 today/user/org，只能留在 handler |
| ③ | **价值/成本不匹配**：静态字面量默认值已被字段级 `default:` 覆盖（**1830 处**，采用率极高）；金额计算已被 computation + amount.recalc 覆盖。DEFAULT 规则卡在中间：比字段 default 强一点，够不到 handler 的动态取值，试点场景（毛重=0）恰是字段 default 就能覆盖的。 | 脚本统计 1830/315/115 | 迁移收益在 2 条规模下不可见 |

#### 13.12.2 哪些应该采用（按性价比）

| 候选场景 | 现状规模 | 适合度 | 理由 |
|---|---|---|---|
| **条件字段联动**（A 有值时 B 默认取 C） | 115 处空值赋值的一部分 | ⭐⭐⭐ | `source_type: field` + condition 正好覆盖，DEFAULT 的甜点区 |
| **动态上下文默认值**（today/current_user/current_org） | setdefault 315 处的大头（invoice_date 7 处） | ⭐⭐ | 需先给 source_type 加 `pseudo` 类，复用既有 `_pseudo_resolver`（约 20 行） |
| 静态字面量默认值 | 字段级 `default:` 1830 处 | ❌ 不迁 | 字段 default 是正确载体，已是 SSOT |
| 金额/数量计算联动 | computation 规则 + amount.recalc | ❌ 不迁 | 已有归属，双写反而破坏单一事实 |

#### 13.12.3 修订后的 DEFAULT 复兴工作包（并入终版全集，替代原 DTBO-16 裁决的「零新代码」表述）

| 步骤 | 内容 | 规模 |
|---|---|---|
| D1（前置必做） | 触发陷阱修复：DEFAULT 规则显式声明 triggers 时，挂载点按 apply_on 语义解析（或加载期对「DEFAULT + triggers≠BEFORE_SAVE」告警）——不修复就推广 = 埋雷 | ~15 行 |
| D2 | `source_type: pseudo`（today/current_user/current_org/current_ts），复用 `_pseudo_resolver` | ~20 行 |
| D3 | 首批迁移：customer_invoice（7 处 invoice_date 统一为 1 条 pseudo 规则）+ sales_order（payment_terms/price_list 条件默认值 2 条）；用既有 dry-run API + 规则中心 explain 端点做迁移验证 | 声明 ~10 条，删 handler setdefault ~15 处 |
| D4 | 采用率棘轮：`rules:` 段内 type=default 计数入 baseline 只增不减（2→目标 ≥10），防试点后再沉睡 | 守卫 1 项 |

**边界**：不建新声明段（DTBO-16 撤销结论不变）；不做 on_status_enter 触发（确需时 RuleTrigger 枚举加 1 值即可）；on_change 联动仅限「同一次保存内的字段联动」，跨单据联动归 doc_flow。

#### 13.12.4 终版候选全集（v1.4 修订版，覆盖 §13.11.2）

| ID | 内容 | 优先级 | 形态 |
|---|---|---|---|
| DTBO-13 | 组合根 25 个平台 Action 声明化（先非 auth 17 个） | P2 | YAML 声明 + 棘轮 |
| DTBO-14 | 守恒链注记登记（首批 1 条主链，非通用 DSL） | P2 | validation_guards 扩展注记 |
| DTBO-17 | **DEFAULT 规则复兴**（D1 陷阱修复 + D2 pseudo 取值 + D3 首批迁移 + D4 采用棘轮） | P2 | 机制修补 ~35 行 + 声明迁移 |
| ~~DTBO-15~~ | ~~草稿机制~~ → 并入状态机声明规范（category: draft 已有） | — | 规范条文，零代码 |
| ~~DTBO-16~~ | ~~determinations 声明段~~ → 撤销（由 DTBO-17 承接其合理内核） | — | — |

**三次复核的方法论补全**：一轮对标（行业有什么）→ 二轮批判（我们已有什么）→ **三轮根因（为什么已有机制没人用）**。第二轮只回答「机制存在」，容易得出「零成本推广」的乐观结论；只有查清「为什么 2026-10-06 试点后 2.5 个月零扩散」，才能发现触发陷阱与取值缺口这类「存在但不可用」的实况。审查存量机制采用率时，**必须同时回答「该用而未用的场景在哪」与「机制本身是否挡路」**。

### 13.13 实现方案细化与任务分解（2026-12-26，已实施 v1.6）

> 把 §13.12.4 终版候选（DTBO-13/14/17）细化为**文件级挂点 + 验收（含 mutant）+ 回滚 + 分批交接**。所有行号基于 worktree `agent/domain-layering` 2026-12-26 实测；**本轮只细化方案，不实施代码**。

#### 13.13.0 前置勘误与实施顺序

**勘误（实测复核）**：
1. §13.2/§13.3 写「25 个 Python 注册」为**笔误**：`meta/services/bo_action_registrations.py` 实测 `registry.register(` 调用 **26 处**（L133–L790），分类和 5+1+2+2+4+3+2+1+1+1+2+2 亦为 26。多出的是 `user.reset_password`（代码区块注释误置于 ops 区，`category='auth'` 实为 auth）。
2. §13.11.1「先做非 auth 17 个」→ **修正为 18 个**（26 − auth 5 − profile 1 − crud 2 = 18）；保留 Python 块 8 个（auth 5 + profile 1 + crud 2）入基线，只减不增。

**实施顺序（依赖图）**：

```text
DTBO-17: D1（陷阱修复）──┐
         D2（pseudo）────┴─→ D3（首批迁移，含 D3-P0 前置验证）─→ D4（采用棘轮）
DTBO-14: 独立（仅依赖 M5 validation_guards 已登记，已完成）── 可与 D1 并行
DTBO-13: 最后（依赖 action_runtime_loader 扩展；与 DTBO-14 无耦合）
```

---

#### 13.13.1 DTBO-17 工作包细化（D1–D4）

##### D1 触发陷阱修复（前置必做，~20 行）

**现状挂点（实测）**：
- `meta/core/rule_executor.py` L2193-2196：`default_by_priority` 过滤 `if not r.triggers or trigger in r.triggers`
- `meta/core/rule_executor.py` L2247-2249：`apply_defaults(..., trigger: RuleTrigger = RuleTrigger.BEFORE_SAVE, ...)`
- `meta/core/action_executor.py` L1796-1799（create）/ L2235-2238（update）：两处挂载点均**不传 trigger**，故 `trigger` 恒为 `BEFORE_SAVE`

**改动**：
1. `action_executor.py` L1796 create 挂载点 → 传 `trigger=RuleTrigger.BEFORE_CREATE`
2. `action_executor.py` L2235 update 挂载点 → 传 `trigger=RuleTrigger.BEFORE_UPDATE`
3. `rule_executor.py` L2195-2196 过滤逻辑改为「`BEFORE_SAVE` 视为通配」：

```python
if trigger is not None:
    rules = [r for r in rules
             if not r.triggers
             or trigger in r.triggers
             or RuleTrigger.BEFORE_SAVE in r.triggers]
```

4. 加载期校验（`rule_declaration_validator` 或 `yaml_loader.parse_default_rule` 后的校验入口）：`type: default` 的 `triggers` 白名单仅 `{before_save, before_create, before_update}`，其他值声明期报错（不静默忽略）。

**兼容性**：现有 2 条 items 试点规则（`items.yaml` L1284-1302）`triggers` 为空 → 空 = 通配，行为不变。

**验收**：
- 单测：`triggers: [before_update]` 的 DEFAULT 规则在 update 挂载点执行、create 不执行；`triggers: [before_save]` 与 `triggers: []` 两者都执行；非法 trigger（如 `after_save`）加载期报错。
- mutant：回退过滤逻辑（去掉 `or RuleTrigger.BEFORE_SAVE in r.triggers`）→「before_update 规则在 update 生效」用例必须 FAIL。
- 回归：`python d:\filework\test.py --file meta/tests/core/test_rule_executor.py`（相关 DEFAULT 用例）。

**回滚**：单 commit revert（4 处代码 + 校验）；无数据/DDL 变更。

##### D2 `source_type: pseudo`（~25 行）

**现状挂点（实测）**：
- `meta/core/rule_executor.py` L989-1009：`DefaultExecutor._resolve_source` 四类 `constant/field/expression/cross_object`
- `meta/core/action_executor.py` L482-501：`PseudoVariableResolver` 仅 `$now/$user.id/$user.name/$uuid`（L491-499）；L575 `self._pseudo_resolver = PseudoVariableResolver(self.audit_logger._current_user)`

**改动**：
1. 把 `PseudoVariableResolver` 抽到 `meta/core/pseudo_variables.py`（单一实现），`action_executor.py` 改为 import 复用——**禁止第二份伪变量实现**。
2. 变量集：`$today`（YYYY-MM-DD）、`$now`（ISO datetime）、`$user.id`、`$user.name`、`$uuid`；`$org.id` 仅在 `RuleContext` 可得 org 上下文时纳入，否则登记 TBD 不硬造。
3. `DefaultExecutor._resolve_source` 增加分支：

```python
if source_type == "pseudo":
    return self._pseudo.resolve(str(raw))
```

`DefaultExecutor` 经 `RuleEngine` 构造注入 resolver（同 `data_source` 注入方式）；`RuleContext` 透传 user 上下文。
4. 加载期校验：`source_type` 白名单 `{constant, field, expression, cross_object, pseudo}`；`pseudo` 的 `source_value` 必须以 `$` 开头且在白名单变量集内，否则声明期报错。

**验收**：
- 单测：`$today` 在 create 填 `YYYY-MM-DD`；`$user.id` 填当前用户；未知 `$foo` 加载期报错。
- mutant：删 `_resolve_source` 的 pseudo 分支 → 用例 FAIL；从变量白名单删 `$today` → 对应用例 FAIL。
- 回归：`test_rule_executor.py` 相关用例 + `items.yaml` 2 条试点不受影响。

**回滚**：revert commit（新文件 `pseudo_variables.py` + 两处引用 + 校验）。

##### D3 首批迁移（含 D3-P0 阻塞项）

**D3-P0 前置验证（硬门槛，先验证再迁移）**：
- 实测发现：[customer_invoice_actions.py](file:///D:/filework/domain-layering-worktree/meta/services/customer_invoice_actions.py) L75-85 是 action handler 内 `payload.setdefault('invoice_date', today_str())` 后直接 `_service().create_from_shipment(payload)`——**不经 `action_executor.py` L1796/L2235 的 `apply_defaults` 挂载点**；7 处 setdefault（L79/111/148/202/230/258/287）若同构，迁到 YAML DEFAULT 规则后**不会执行**。
- 处置（评审二选一）：
  - (a) 在 `create_from_shipment` 入口补挂 `apply_defaults`（domain service 入口改造，超出「声明迁移」预估，需单独评估）；
  - (b) D3 首批改选「经过 BO 通用 create/update 路径」的字段；customer_invoice 7 处保留 handler，登记为「DEFAULT 规则不适用」。
- **纪律**：不验证挂载点不迁移——避免「写了不生效」的触发陷阱重演。

**迁移清单（按裁决结果执行，逐条独立 commit）**：
- 规则形态（以 customer_invoice 为例）：

```yaml
rules:
  - id: default_invoice_date_today
    name: 开票日期默认当天
    type: default
    target_fields: [invoice_date]
    source_type: pseudo
    source_value: "$today"
    apply_mode: fill_if_empty
    priority: 10
```

- 候选：customer_invoice `invoice_date`（7 处 → 1 条）；sales_order `payment_term_id` / `price_list_id` 条件默认值（来源 `default_resolvers.py`，字段名以 schema 实测为准）；其余按域 owner 分批。
- 每条迁移步骤：删 handler setdefault → 加 YAML 规则 → 跑 dry-run 试算 → 规则中心 explain 端点核对命中记录 → 同请求 payload 迁移前后对比。

**验收**：
- 迁移前后同请求 `invoice_date` 等值一致；dry-run 命中记录可见；
- `type: default` 计数 2 → ≥ 迁移条数（D3 后目标 ≥ 4）；
- 相关 service 测试全绿（`test.py --file`）。

**回滚**：逐条 revert（该条 YAML + 恢复 setdefault）。

> **D3 实施期实证结论（2026-12-26，v1.5 批 2）**：按「不验证挂载点不迁移」纪律实测——
> ① customer_invoice 7 处 `setdefault('invoice_date', …)` 链路 = handler → 域服务
> `prepare_header`（invoice_date 为**必填校验**非补默认，input_mixin L76-81）→ 直接
> INSERT，全链不经 apply_defaults 挂载点；② sales_order `payment_term_id` 已由
> sales_order.yaml L2297 `defaults:` 段声明（DP-03 机制，guard 拦截器消费），无需迁移；
> ③ 全量盘点 `meta/services` 141 个含 setdefault 函数，**0 个**走 BO 通用
> create/update 路径（bo_api `bo.create()` → ActionExecutor 挂载点），处置 (b)
> 「改选经通用路径字段」**无候选**；④ bo_api 通用路径消费的是 `defaults:` 段
> （`_apply_create_defaults`）而非 `rules: type=default`，两套机制并存。
> ⇒ 处置落在 (a)（域服务入口补挂，超出预估需单独评估）与「仅记录不迁移」之间，
> **实施暂停待用户裁决**；D3 迁移未执行，D4 棘轮 min_count 基线取现存量 2 条。
>
> **D3 裁决（2026-12-26，v1.6）**：用户未选 (a)/(b)/(c) 而指示继续推进 ⇒ 取保守口径
> **「仅记录不迁移」**——customer_invoice 7 处 `invoice_date` setdefault 保留在 handler
> （登记为「DEFAULT 规则不适用」，对应 D3-P0 处置 (b) 的保留口径）；D4 棘轮
> `min_count` 基线维持现存量 **2** 条；处置 (a)「域服务入口补挂 `apply_defaults`」
> 超出本批预估，列为后续可选工作项、不立项。

##### D4 采用率棘轮（方向与既有基线相反，须显式标注）

**设计**：
- `meta/config/domain_tx_bo_governance.yaml` 新增顶层段 `default_rules: {min_count: 2, target: 10}`（`domain_tx_bo_gate._ALLOWED_CONFIG_KEYS` 加 `default_rules`）。
- `domain_tx_bo_gate.py`：`RULES` 元组 12 → 13；`IMPLEMENTED` 加 `DTBO-17`；新增 `_check_dtbo17` 注册到 `_CHECKERS`（L2427-2440）。
- 统计口径：`meta/schemas/*.yaml` 顶层 `rules:` 段内 `type: default` 条目数（排除 `ui.actions[].type: default` 假阳性——§13.12 脚本复核教训）。
- 判定：`count < min_count` → ERROR（`DTBO-17|default_rules_count`）；`min_count` 只能随迁移批次上调（棘轮测试守单调不减：新值 ≥ 旧值，且上调须同 commit 带迁移证据）。
- **不写入** `domain_tx_bo_baselines.yaml`（该文件语义是「只减不增」，方向相反会破坏既有 `baseline_growth_issues` 语义），写入 governance 并在段头注释标注方向差异。

**验收**：`domain_tx_bo_gate --check DTBO-17 --strict` 绿；mutant：删一条 `type: default` 规则 → count 下降 → FAIL；min_count 单调测试通过。

**回滚**：revert（governance 段 + gate 注册 + 棘轮测试）。

---

#### 13.13.2 DTBO-13 实现细化（组合根平台 Action 声明化）

**声明文件**：`meta/config/platform_actions.yaml`

```yaml
version: 1
spec: docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md
actions:
  - action_ref: function.value_help.resolve
    handler: meta.services.function_value_help_resolve:function_value_help_resolve_handler
    description: 函数值帮助解析
    object_type: '*'
    category: function
    governance: audit
    requires_auth: true
    idempotent: true
    input_schema: {...}
    output_schema: {...}
```

- 键集 = `action_runtime_loader.ALLOWED_ITEM_KEYS`（L42-58，不新增词汇）；`handler` 格式与既有 `action_runtime` 一致（`module:callable`，复用 `_validate_service`）。
- 与 YAML `action_runtime` 的差异：声明文件不在 `meta/schemas/` 下（无 BO 对象归属），`object_type` 缺省 `*`。

**加载与注册**：
- `meta/core/action_runtime_loader.py` 新增 `load_platform_declarations()`：读 `meta/config/platform_actions.yaml`，复用 `_validate_service / _validate_policy / _validate_ui_hints / _validate_approval` 与 `ActionRuntimeDeclaration` 结构，产出同构声明；重复 `action_ref` 抛 `DeclarationError`。
- `register_declared_actions(registry)` 改为「先 platform_actions，再 schema action_runtime」（顺序确定：文件名升序 + 文件内原序）；同 `action_ref` 重复 → `DeclarationError`。
- `bo_action_registrations.py`：每迁一批删除对应 Python `registry.register(...)` 块（否则后注册覆盖声明并告警，L34-36 已声明该约束）；`_register_declared` 调用点不变。

**迁移批次表（18 个；保留 Python 8 个入基线）**：

| 批 | 动作 | 个数 | 依据 |
|---|---|---:|---|
| A | `function.value_help.resolve` / `function.aggregate.query` / `function.aggregate.refresh` / `function.subscription.list` | 4 | 纯查询工具，无启动顺序依赖 |
| B | `enum_type.create` / `enum_type.update` / `enum_type.delete` / `allocation.apply` / `allocation.split` | 5 | 平台 CRUD/分摊工具 |
| C | `audit.retry` / `audit.export` / `amount.recalc` / `version.clear_other_current` / `subscription.create` | 5 | 运维/金额/版本/订阅 |
| D | `project_structure_baseline.check_drift` / `project_structure_baseline.refresh` / `doc_flow.derive` / `doc_flow.reverse` | 4 | 项目基线/单据流（doc_flow 两个 `requires_auth: false`，声明键已支持） |
| 保留 Python | `user.authenticate` / `user.logout` / `user.get_current` / `user.change_password` / `user.reset_password` / `user.update_profile` / `batch_save` / `batch_delete` | 8 | auth 登录前路径 + 通用 CRUD 入口；入 `platform_action_python_blocks` 基线，只减不增 |

**棘轮（`domain_tx_bo_gate --check DTBO-13`）**：
- 注册表全量 `registry.list_ids()` == platform 声明 + YAML 声明 + Python 存量白名单（`platform_action_python_blocks`，带 owner/expires_on/approved_by/reason/decision_ref，复用 `baseline_growth_issues` 只减不增）。
- 四要件：每条 platform 声明经 `meta.core.bo_action_contract` 校验（idempotent / preconditions / input_schema / output_schema）。
- 反向：声明了但 handler 模块不存在 → 加载期 `DeclarationError`。
- mutant：删一条声明 → 注册数不等/白名单不匹配 FAIL；改 handler 指向不存在模块 → 加载期 FAIL。

**验收**：`--check DTBO-13 --strict` 绿；行为等价 golden（登录 / 批量保存 / 金额重算 / doc_flow derive 各 1 条）；`composition_root_modules` 登记不变（B2 边界）。

**回滚**：每批独立 commit，revert 该批 YAML + 恢复 Python 注册块。

---

#### 13.13.3 DTBO-14 实现细化（守恒链注记）

**注记 schema**（挂在 `validation_guards` 既有登记项上，纯新增键）：

```yaml
validation_guards:
  - id: <existing_guard_id>
    type: guard_rule
    handler: <module:Class.method>
    trigger: [before_update]
    severity: error
    message: "..."
    conservation_chain:                 # 仅注记，不参与执行
      chain: [work_order.confirmed_qty, receipt_line.received_qty, shipment_line.shipped_qty]
      op: ">="
      scope: line
      handler_ref: meta.core.fulfillment_qty_materializer:<callable>
```

- 约束：`chain` 2–4 段（`bo.field` 形式）；`op` ∈ `{">=", "=="}`；`scope` ∈ `{line, header}`；`handler_ref` 可解析（复用 `_validate_service` 同款 `module:callable` 解析）。
- 字段名以 `meta/schemas/*.yaml` 实测为准（上例为示意），不臆造。

**扫描器**：`meta/tools/fulfillment_static_scan.py` 新增 M6-⑥「conservation_chain 注记一致性」（或在 `domain_tx_bo_gate --check DTBO-14` 实现，建议 gate 做、扫描器只读）：
- 存在性：含 `conservation_chain` 的项必须属于 `validation_guards` 且 `id`/`handler` 非空；
- 可解析：`handler_ref` 可 import 解析；`chain` 各段 `bo.field` 在 schema 索引中存在；
- 方向：`op` 与 `chain` 顺序匹配（`>=` 为递减链）；
- 不连库、不 import 服务层（沿用 `fulfillment_static_scan` 只读口径）。

**首批实例（1 条，生产→交货→发运主链）**：
- 挂在 M5 已登记的 123 条 `validation_guards` 中履约相关 guard 上（不新增执行器、不改执行语义）；
- 三元组：工单报工良量 ≥ 入库量 ≥ 发运量（`work_order.confirmed_qty >= receipt_line.received_qty >= shipment_line.shipped_qty`，字段名实施时以 schema 为准）；
- 注记 = 三元组文本 + handler 引用。

**边界重申**：不做通用 DSL、不做求值器、不改过账/发运语义；第三条守恒链出现再评估（YAGNI 熔断）。

**验收**：`--check DTBO-14 --strict` 绿；mutant（删 `chain` / 反转 `op` / 删 `handler_ref`）FAIL；既有履约守恒测试全绿。

**回滚**：注记字段为纯新增键，revert 即可，不影响执行。

---

#### 13.13.4 分批实施交接清单

| 批 | 目标 | 改动文件 | 验收命令 | 回滚 | 依赖 | 状态（commit） |
|---|---|---|---|---|---|---|
| 0 | DTBO-17 D1 触发陷阱修复 | `meta/core/action_executor.py`（L1796/L2235）、`meta/core/rule_executor.py`（L2195-2196）、`rule_declaration_validator`、测试 | `test.py --file` + `--check DTBO-17`（D4 前以单测为准） | revert commit | 无 | 已落地 `18e070ee` |
| 1 | DTBO-17 D2 pseudo 取值 | 新 `meta/core/pseudo_variables.py`、`rule_executor.py`（L989-1009）、`action_executor.py`（L482-501 改 import）、加载期校验、测试 | 同上 | revert commit | 无 | 已落地 `11c1e87a` |
| 2 | DTBO-17 D3 首批迁移 | 先 D3-P0 验证；`customer_invoice.yaml` / `sales_order.yaml` 规则段、对应 action/service setdefault 删除 | `--check DTBO-17`；迁移前后 payload 对比；`test.py --file` | 逐条 revert | D1、D2 | 实证结论 `7e9f9b6e`；裁决「仅记录不迁移」（未迁移） |
| 3 | DTBO-17 D4 采用棘轮 | `domain_tx_bo_governance.yaml`（`default_rules`）、`domain_tx_bo_gate.py`（`RULES`/`IMPLEMENTED`/`_check_dtbo17`/`_CHECKERS`）、棘轮测试 | `--check DTBO-17 --strict`；mutant | revert | D3 | 已落地 `afffe84e` |
| 4 | DTBO-14 守恒注记 | 履约 schema `validation_guards` 注记、`fulfillment_static_scan.py`（M6-⑥）或 `domain_tx_bo_gate._check_dtbo14`、测试 | `--check DTBO-14 --strict`；mutant | revert | 无（可与 0/1 并行） | 已落地 `88c7e377`（gate 实现，未改扫描器） |
| 5A–5D | DTBO-13 平台 Action 声明化 | 新 `meta/config/platform_actions.yaml`、`action_runtime_loader.py`（`load_platform_declarations`）、`bo_action_registrations.py`（删对应 Python 块）、governance 基线、测试 | `--check DTBO-13 --strict`；golden 4 条 | 逐批 revert | 无（最后做） | 已落地 `bf196af9` / `23740ba0` / `24da35b1` / `336bd7ba` |
| 5E | DTBO-13 门禁 | `domain_tx_bo_gate.py`（`_check_dtbo13` + `platform_action_python_blocks` 基线段）、`domain_tx_bo_baselines.yaml`、`test_platform_action_gate.py` | `--check DTBO-13 --strict`；mutant | revert | 5A–5D | 已落地 `f7231126` + 静态化 `8708cca9` |

**实施完成记录（2026-12-26，v1.6）**：以上 7 批全部落地并验证 ——
`domain_tx_bo_gate --strict` 15/15 PASS（DTBO-01..14 + DTBO-17）；`metadata_gate --steps domain_tx_bo_gate` OK；
`declaration_gate` 0 错误；`sync_schema --check --against snapshot` 0 diff；`rule_catalog --check` OK；
`test_layering_contract.py` 45 passed / 2 skipped（ssot-facts 与 boundary_out_pairs 10 已同步 `6b64624a` / `7d3b2f47`）；
新增测试：D1 17、D2 26、D4 7、DTBO-14 11、platform_actions 22、platform_action_gate 12 用例全绿；
注册棘轮 `bo_action_registrations.py` 834 行/26 次 → 373 行/8 次。

**通用门禁（每批必跑）**：`python -m meta.tools.domain_tx_bo_gate --strict`、`python -m meta.tools.metadata_gate --steps domain_tx_bo_gate`、`sync_schema --check`（DDL 零 diff）、`python d:\filework\test.py --file <相关测试>`（worktree 需 `TEST_PROJECT_ROOT`）。

---

#### 13.13.5 风险与未决项

| # | 风险/未决 | 处置 | 处置结果（2026-12-26，v1.6） |
|---|---|---|---|
| R1 | **D3-P0**：customer_invoice 7 处 setdefault 位于 action handler 内（直接调 service），不经 `apply_defaults` 挂载点 → 迁移后规则不生效 | 先验证挂载点再迁移；二选一裁决（service 入口补挂 / 改选通用路径字段）；未验证不迁移 | 已实证（`7e9f9b6e`）：处置 (b) 无候选；裁决「仅记录不迁移」，`min_count=2` 守底；处置 (a) 留 §13.13.6 |
| R2 | DTBO-13 `doc_flow.derive/reverse` 的 `requires_auth: false` 需声明侧支持 | `ALLOWED_ITEM_KEYS` 已含 `requires_auth`（L45），加载期校验通过即可 | 已验证：`platform_actions.yaml` 批 D 两条 `requires_auth: false` 正常加载注册（`336bd7ba` + golden） |
| R3 | `$org.id` 依赖 `RuleContext` 是否可得 org 上下文 | 可得则纳入 D2，不可得登记 TBD，不硬造 | 不可得：`pseudo_variables.py` 模块注释登记 TBD，`PSEUDO_VARIABLES` 不含 `$org.id`（`11c1e87a`） |
| R4 | DTBO-14 字段名以 schema 为准 | 实施时以 `meta/schemas/*.yaml` 实测替换示例值 | 已按实测落地：`work_order_operation.qty_confirmed >= receipt_line.qty_received >= shipment_line.shipped_qty`（`shipment.yaml`，`88c7e377`） |
| R5 | D4 棘轮方向与 `domain_tx_bo_baselines.yaml`「只减不增」相反 | 写入 governance 而非 baselines，段头注释标注方向差异 | 已落地：`domain_tx_bo_governance.yaml` `default_rules: {min_count: 2, target: 10}` 含方向注释（`afffe84e`） |
| R6 | 迁移删除 Python 注册块后，若 YAML 声明漏写字段 → 启动期注册缺失 | 加载期 `DeclarationError` fail-closed + 启动日志 `Registered N business action(s)` 计数断言（golden 覆盖） | 已落地：加载期 fail-closed + 18 条精确集合断言 + 4 条 golden（`bf196af9`–`336bd7ba`、`test_platform_actions.py`） |

#### 13.13.6 遗留待办（2026-12-26 核对，非本批阻塞）

| # | 待办 | 现状 / 入口 | 建议 |
|---|---|---|---|
| T1 | **DTBO-15 降级条文未落规范正文**（§13.11.1 裁决「规范条文，零代码」）：要求草稿态用 `category: draft` 声明 + 一行「draft 不进业务统计口径」口径约定 | **已落地**：`meta/schemas/README.md` 新增「状态机与草稿态声明规范（DTBO-15 降级条文，零代码）」节（4 条：草稿态声明 / 两套词表不混用 / 统计口径 / 既有守卫） | 已关闭（零代码，纯文档条文） |
| T2 | DTBO-13 保留的 8 个 Python 块（auth 5 + profile 1 + crud 2）白名单到期 | **已落地**：续批 6A–6C 迁至 `platform_actions.yaml`（共 26 条），`bo_action_registrations.py` 80 行 / 0 次 register，白名单清空 | 已关闭（方案见 §13.14.1） |
| T3 | D3 处置 (a)：域服务入口补挂 `apply_defaults` | **已落地**：`customer_invoice_actions.py` 新增 `_apply_invoice_defaults`（handler 层挂 `apply_defaults`），7 处 `setdefault('invoice_date')` 删除；`customer_invoice.yaml` 新增 `default_customer_invoice_date_today`（pseudo `$today`）；`min_count`/`MIN_COUNT_FLOOR` 2→3 | 已关闭（方案见 §13.14.2） |
| T4 | `$org.id` 伪变量 TBD | **已核查，维持 TBD**：token payload 无 `org_id`（`token_service.create_token` L98-108），`current_user()` 无可靠 org 来源，不硬造 | 已关闭（方案见 §13.14.3） |
| T5 | DTBO-17 采用率目标 `target: 15` 已达成（当前 15 条：items 存量 2 + batch 1 随 T3 1 + batch 2 4 + batch 3 3 + batch 4 5；`min_count` 15 / `target` 15） | **已落地 batch 1–4（T5 收尾）**：`candidate.yaml` / `performance_template.yaml` / `rebate_eligibility.yaml` 各新增 `rules:` 共 5 条 + 三服务入口挂 `_apply_*_defaults`；`recruiting_requisition.yaml` 追加 3 条（`default_requisition_headcount_planned` / `default_requisition_type_new` / `default_requisition_employment_type`）+ `recruiting_service.py` 新增 `_apply_requisition_defaults`；`service_catalog_item.yaml` 新增 `default_catalog_item_request_mode` / `default_catalog_item_request_kind`；`service_quality_plan.yaml` 新增 `default_quality_plan_sample_method` / `default_quality_plan_inspection_mode`；两服务入口补挂 `_apply_catalog_defaults` / `_apply_plan_defaults`（apply_defaults，失败不阻断），4 处 `setdefault` 删除；`min_count`/`MIN_COUNT_FLOOR` 3→7（batch 3 续升至 10、batch 4 收尾至 15，见 §13.14.4） | batch 1–4 已关闭（方案与实证见 §13.14.4）；T5 收尾，`target: 15` 已达成 |
| T6 | `platform_check --actions` 29 条 `expense_*` reason 报错 | **已落地**：`6780554b` 8 个 `expense_*.yaml` 29 条动作补 `reason`（均为业务副作用 handler，走 (b) 口径），`--actions` 0 ERROR | 已关闭（方案见 §13.14.5） |

### 13.14 遗留待办细化方案（T2–T6，2026-12-26，待排期实施）

> 口径：T1 已关闭（`meta/schemas/README.md` 状态机与草稿态声明规范节）；
> T2 已落地（续批 6A–6C 声明化，platform_actions.yaml 26 条 / 白名单清空）；T6 已落地（expense_* 29 条补 reason）；
> T4 已核查（token payload 无 `org_id`，维持 TBD 不硬造）；T3 已落地（customer_invoice 默认开票日期规则化，min_count 3）；
> T5 已落地 batch 1–4（收尾；默认规则 3 → 15，min_count 15，`target: 15` 达成）。
> 建议排期：**T6 → T2 → T5 → T4 → T3**
> （先清存量 ERROR 与到期风险，再做采用率，最后立项中风险项）。
> 每项遵循 §13.13 同一纪律：worktree 独立分支、逐批 commit、逐批验收/回滚、
> 改测试须 `rule_catalog --write`、新增测试走 `python d:/filework/test.py`。

#### 13.14.1 T2 —— DTBO-13 续批 6：剩余 8 个 Python 块声明化（**已落地 2026-12-26**）

| 项 | 内容 |
|---|---|
| 实证事实 | `meta/services/bo_action_registrations.py` 现存 8 次 `registry.register`（L98/123/133/143/161/185/213/234）：`user.authenticate` / `user.logout` / `user.get_current` / `user.change_password` / `user.update_profile` / `batch_save` / `batch_delete` / `user.reset_password`；handler 位于 `meta/services/user_authenticate.py` 等 8 个模块（L59-66）；`ALLOWED_ITEM_KEYS`（`action_runtime_loader.py` L47-59）已覆盖这 8 条全部字段（`governance` / `category` / `requires_auth` / `requires_admin` / `idempotent` / `visibility` / `input_schema` / `output_schema`），与已迁 18 条同构 |
| 分批 | **6A**：user.authenticate（`requires_auth: false`，登录前入口）+ user.logout + user.get_current + user.change_password；**6B**：user.update_profile + user.reset_password（`requires_admin: true`）；**6C**：batch_save + batch_delete（`object_type: '*'` 显式声明，补 `reason: 通用批量入口，跨对象复用`） |
| 挂点 | ① `meta/config/platform_actions.yaml` 追加条目（handler 写 `meta.services.<module>:<handler>`）；② 删 `bo_action_registrations.py` 对应块与 8 个 import；③ `domain_tx_bo_baselines.yaml` 同步删 `platform_action_python_blocks` 条目（strict 下 stale 报 ERROR，必须同 commit 删）；④ `test_platform_actions.py`：`ALL_PLATFORM` 18→26、`PYTHON_BLOCKS_KEPT` 8→0，新增 golden 3 条（authenticate 缺参、batch_save 空 drafts、reset_password 非管理员拒绝）；⑤ `test_platform_action_gate.py` 白名单断言与 `test_action_registration_ratchet.py` 上限 373/8 → 0/0 |
| 前置验证 | `user.authenticate` 注册时机：platform 声明与现 Python 块同在 `register_all_bo_actions` 内（platform 先于 schema），无顺序差；`requires_auth: false` 与 `permission` 缺省 None 已由批 D `doc_flow` 两条验证；`object_type: '*'` 需在 gate `migrated` 口径（`object_type != '*'`）确认不误报 |
| 验收 | `python d:/filework/test.py --file meta/tests/declaration/test_platform_actions.py`（26 条精确集合 + golden）；`--file meta/tests/declaration/test_platform_action_gate.py`；`--file meta/tests/service/action/test_action_registration_ratchet.py`；`python -m meta.tools.domain_tx_bo_gate --strict`（15/15） |
| 回滚 | 逐批 revert commit；恢复 Python 块 + 白名单条目即可 |
| 到期兜底 | 若 2027-06-30 前不实施 6A–6C：在 `domain_tx_bo_baselines.yaml` 对 8 条续期（更新 `expires_on` + `reason` 写明原因 + `approved_by`/`decision_ref`），否则 gate 报 `expires_on` 过期（`domain_tx_bo_gate.py` L69/L146-164 `APPROVAL_FIELDS` 校验） |
| 风险 | 低（字段与已迁 18 条同构）；注意 `test_action_registration_ratchet.py` 只统计 `register(` 字面量，`register_customer_consignment_actions` 与 availability 调用不计入 |

#### 13.14.2 T3 —— D3 处置 (a)：域服务入口补挂 `apply_defaults`（**已落地 2026-12-26**）

| 项 | 内容 |
|---|---|
| 实证事实 | `meta/services/customer_invoice_actions.py` 7 处 `payload.setdefault('invoice_date', today_str())`（L79/111/148/202/230/258/287）；handler 直接调 `_service().create_from_shipment(payload)`（L85 等），不经 `action_executor.apply_defaults` 挂载点 |
| 方案 | 在 `customer_invoice_actions.py` 的统一 `_service()` 包装或 7 个 handler 入口先调 `apply_defaults(meta_object, payload, trigger='BEFORE_CREATE', user_context=current_user())` 再调 service（或由 `action_executor` 对 service 调用型动作统一挂 defaults）；随后把 7 处 setdefault 换成 1 条 `customer_invoice.yaml` default 规则（`source_type: pseudo`, `source_value: $now.today`），迁 1 条即达 D4 `min_count` 3 |
| 前置验证（必须先做） | ① 确认 `customer_invoice_service.create_from_shipment` 是否被非 action 路径调用（若是，挂点改在 action handler 层，不动 service）；② dry-run 对比迁移前后 payload（无值时 today、有值保留、显式传入不被覆盖）；③ 确认事务边界仍由 `_atomic(self.ds)` 控制不变 |
| 验收 | `python d:/filework/test.py --file meta/tests/declaration/test_platform_actions.py`（invoice_date golden 保留）+ `--file meta/tests/declaration/test_default_rules_ratchet.py`（同 commit 上调 `min_count` 到 3 并附迁移证据）+ `python -m meta.tools.domain_tx_bo_gate --strict`（DTBO-17） |
| 回滚 | revert commit（YAML 规则 + setdefault 恢复） |
| 风险 | 中（涉及域服务入口；若 `create_from_shipment` 有非 action 调用方，需限定挂点或扩大评估） |
| 落地记录（2026-12-26） | ① 调用方实证：`create_from_shipment` / `create_from_schedule` 生产调用方仅 `customer_invoice_actions.py` 两个 handler，其余均为测试 ⇒ 挂点放 handler 层；② `customer_invoice.yaml` `rules:` 新增 `default_customer_invoice_date_today`（`source_type: pseudo` / `source_value: "$today"` / `fill_if_empty` / priority 10）；③ `customer_invoice_actions.py` 新增 `_apply_invoice_defaults`（`RuleEngine().apply_defaults(meta_obj, payload)`，失败不阻断）替换 7 处 `setdefault('invoice_date', today_str())`，移除 `today_str` import；④ `domain_tx_bo_governance.yaml` `min_count` 2→3、`test_default_rules_ratchet.py` `MIN_COUNT_FLOOR` 2→3；⑤ `rule_catalog --write` 重生成（2010 条）；⑥ 验收：DTBO gate 15/15 PASS、`test_default_rules_ratchet.py` passed、`test_customer_invoice_actions_all.py` + `test_customer_invoice_declaration_all.py` 66 passed |

#### 13.14.3 T4 —— `$org.id` 伪变量 TBD（**已核查 2026-12-26：维持 TBD**）

| 项 | 内容 |
|---|---|
| 实证事实 | `RuleContext`（`rule_executor.py` L170-190）有 `user_context` 无 `org_id`；`current_user()`（`user_context.py` L26-44）返回 user dict（`g.current_user` / 线程局部），不含稳定 org 字段 |
| 实证结论（2026-12-26） | `TokenService.create_token`（`meta/services/token_service.py` L98-108）payload 仅含 `jti / user_id / username / display_name / roles / permissions / token_version / exp / iat`，**无 `org_id`**；`auth_middleware.py` L67 `g.current_user = user_info` 原样透传；线程局部 user 同为该 dict ⇒ 当前无可靠 org 上下文来源，**维持 TBD 不硬造**；如未来要在会话/Token 引入 org 上下文，另立项后再补 `$org.id` |
| 方案 | 先核查 user dict 是否携带 `org_id`（auth 登录会话写入点）；可取则在 `meta/core/pseudo_variables.py` 增加 `$org.id` 白名单与取值函数（消费 `RuleContext.user_context`，未传入回退 `current_user()` 同 `$user.*` 口径），并加 1 条单测；不可取则维持 TBD，不硬造 |
| 验收 | `python d:/filework/test.py --file meta/tests/unit/test_default_rule_pseudo_source.py` 新增 `$org.id` 用例；`--check DTBO-17 --strict` |
| 回滚 | revert commit |
| 风险 | 低 |

#### 13.14.4 T5 —— DTBO-17 采用率 `target: 10`（当前 2 条）

| 项 | 内容 |
|---|---|
| 实证事实 | `meta/config/domain_tx_bo_governance.yaml` `default_rules: {min_count: 2, target: 10}`；当前 `rules:` 中 `type: default` 仅 2 条；候选源 `meta/services` 实测 56 处 `setdefault(`（25 文件），其中 handler 内对 payload 的 `setdefault` 为甜点区（如 `customer_invoice_actions.py` 7 处、`shipment_service.py` 2 处、`sales_quotation_conversion_service.py` 1 处） |
| 分批（三批 7→4→3） | 每批：① AST 盘点候选（`setdefault` 首参为 payload 字段且走 BO create/update 路径；排除业务推导类）；② 在对应 `meta/schemas/*.yaml` `rules:` 新增 `type: default` 规则（`source_type: constant / pseudo / field`，条件联动加 `condition`）；③ 删 handler 内 setdefault；④ 同 commit 上调 `domain_tx_bo_governance.yaml` `default_rules.min_count` 到实际条数（`test_default_rules_ratchet.py` `MIN_COUNT_FLOOR` 同步）并附迁移证据；⑤ 回归该域测试 |
| 验收 | 每批 `python -m meta.tools.domain_tx_bo_gate --strict`（DTBO-17）+ `python d:/filework/test.py --file meta/tests/declaration/test_default_rules_ratchet.py` + `--file meta/tests/unit/test_default_rule_trigger_mount.py` |
| 回滚 | 逐批 revert commit（YAML 规则 + setdefault 恢复 + `min_count` 回退需同 commit 内一致） |
| 风险 | 中（只迁纯默认值，业务推导 setdefault 不迁；条件联动需 `condition` 校验通过；T3 的 customer_invoice 7 处不计入本项甜点区，归 T3） |
| 实证结论（2026-12-26） | ① batch 1 = T3 复用（customer_invoice `invoice_date`），默认规则 2 → 3、`min_count` 3；② batch 2 候选盘点：`shared_service_catalog_service.create_catalog_item` 2 处（`request_mode` / `request_kind`）、`shared_service_quality_service.create_plan` 2 处（`sample_method` / `inspection_mode`）、`stock_segment_service.consume_consignment` 1 处（嵌套 dict）——**均位于直连 `insert_row` 的服务入口，不经 `apply_defaults` 挂载点**；`supplier_negotiation_service.py` L67-68 为异常 extra 合并（非 BO 默认）；其余 `*_actions.py` 仅 customer_invoice 有 payload setdefault（已随 T3 迁移）；③ 结论：batch 2 须按 T3 模式先在服务入口补 `apply_defaults` 挂载（中风险，逐域立项），或等 T3 模式推广后统一迁移；本批不硬迁以免改变非 action 调用方行为 |
| batch 2 落地记录（2026-12-26，已立项实施） | ① 规则：`service_catalog_item.yaml` `rules:` 追加 `default_catalog_item_request_mode`（constant `service_request`）与 `default_catalog_item_request_kind`（constant `service`）；`service_quality_plan.yaml` 新增 `rules:` 段含 `default_quality_plan_sample_method`（constant `random`）与 `default_quality_plan_inspection_mode`（constant `manual`），均 `apply_mode: fill_if_empty` / `priority: 10`；② 挂载：`shared_service_catalog_service.py` 新增 `_apply_catalog_defaults`、`shared_service_quality_service.py` 新增 `_apply_plan_defaults`（`RuleEngine().apply_defaults(meta_obj, payload)`，失败不阻断；`_normalize_*_payload` 的 `or` 兜底保留 ⇒ 行为等价），删除 `create_catalog_item` 2 处与 `create_plan` 2 处 `setdefault`；③ `stock_segment_service.consume_consignment` 的 `from_seg.setdefault('stock_segment_type', ...)` 为嵌套段 dict（非 BO schema 字段），**本批不迁**；④ 棘轮：`domain_tx_bo_governance.yaml` `min_count` 3→7、`test_default_rules_ratchet.py` `MIN_COUNT_FLOOR` 3→7；⑤ 生成物重生成：`rule_catalog --write`（2014 条）/`rule_execution_matrix --write`/`.rule_ids_snapshot.json`（+4 ID）/`specs/INDEX.md`；⑥ 验收：DTBO gate 15/15 PASS、`test_default_rules_ratchet.py` 7 passed、`test_default_rule_trigger_mount.py` 17 passed、脚本实测 `_apply_catalog_defaults` / `_apply_plan_defaults` / `_apply_invoice_defaults` 均填充默认值且显式值不被覆盖（`T5B2_DEFAULTS_OK`）；⑦ 说明：`test_ssc_phase0.py` / `test_ssc_phase2b_quality.py` 在本 worktree 因既有 `insert_row` 租户重写 `INSERT ... WHERE tenant_id = ?` 语法错误失败（已 `git stash` 对照 clean HEAD 复现同 5 失败，与本批改动无关） |
| batch 3 落地记录（2026-12-26，已立项实施，target 达成） | ① 必要性结论：DTBO-17 门禁只卡 `min_count` 棘轮，`target: 10` 属路线图指标、门禁不强制；但 batch 3 候选（`recruiting_service.create_requisition` 3 处纯默认 `headcount_planned=1` / `requisition_type='NEW'` / `employment_type='full_time'`）与字段级 `default:` 完全一致、零业务派生，补齐成本低且风险低，故立项补齐至 10/10；② 规则：`recruiting_requisition.yaml` `rules:` 追加 `default_requisition_headcount_planned`（constant 1）/ `default_requisition_type_new`（constant NEW）/ `default_requisition_employment_type`（constant full_time），均 `apply_mode: fill_if_empty` / `priority: 10`；③ 挂载：`recruiting_service.py` 新增 `_apply_requisition_defaults`（`RuleEngine().apply_defaults`，失败回退原 3 处默认值），删除 `create_requisition` 3 处 `payload.setdefault`；④ 棘轮：`default_rules.min_count` 7→10、`MIN_COUNT_FLOOR` 7→10（`target: 10` 不变）；⑤ 生成物重生成：`rule_catalog --write`（2017 条）/ `rule_execution_matrix --write` / `.rule_ids_snapshot.json`（+3 ID）/ `specs/INDEX.md`；⑥ 验收：DTBO gate 15/15 PASS、`test_default_rules_ratchet.py` passed、`test_default_rule_trigger_mount.py` passed、脚本实测 `_apply_requisition_defaults` 填充 3 默认值且显式值不被覆盖（`T5B3_DEFAULTS_OK`）；⑦ 后续：`target: 10` 达成，不再为凑数迁移；剩余候选（`stock_segment_service` 嵌套 dict、`performance_admin_service` / `rebate_contract_service` 等）仅在出现自然改动时顺带迁移 |
| batch 4 落地记录（2026-12-26，收尾，全部候选清零） | ① 范围：按用户「剩余候选现在就完成收尾」要求，对剩余 `setdefault` 全量盘点后迁移 3 个域 5 处纯默认：`candidate` `consent_scope`='CURRENT_ONLY' / `recontact_allowed`=0（`recruiting_service.register_candidate`）、`performance_template` `template_type`='ANNUAL' / `calc_method`='WEIGHTED_AVERAGE'（`performance_admin_service.create_template`）、`rebate_eligibility` `priority`=0（`rebate_contract_service.save_eligibility`）；② 规则：`candidate.yaml` / `performance_template.yaml` / `rebate_eligibility.yaml` 各新增 `rules:` 段共 5 条 default 规则（`default_candidate_consent_scope` / `default_candidate_recontact_allowed` / `default_performance_template_type` / `default_performance_template_calc_method` / `default_rebate_eligibility_priority`，均 `fill_if_empty` / `priority: 10`）；③ 挂载：`recruiting_service.py` 新增 `_apply_candidate_defaults`、`performance_admin_service.py` 新增 `_apply_template_defaults`、`rebate_contract_service.py` 新增 `_apply_eligibility_defaults`（`RuleEngine().apply_defaults`，失败回退原 setdefault 默认值），删除对应 5 处 `setdefault`；④ 棘轮：`min_count` 10→15、`target` 10→15（门禁要求 `target >= min_count`）、`MIN_COUNT_FLOOR` 10→15；⑤ 不迁项（结构/语义不适用）：`stock_segment_service.consume_consignment` 的 `from_seg.setdefault('stock_segment_type', ...)` 为嵌套段 dict 非 BO 字段；`piece_rate_service.derive_on_create_hook` 的 `price_origin` 为条件业务派生（仅手工单价时）；`sales_order_fulfillment_service` `order_line_id` 为派生键；`shared_service_task_service` `task_inputs` 为审计快照嵌套 dict；`retail_transaction_service` / `retail_return_service` `field_name` 为循环内校验辅助；`skill_service` / `shipment_service` `tenant_id` 为租户列；`permission_config_loader` / `stage_indicator_service` 为配置归一化非 BO 载荷；`omni_*` ctx 字典为运行时上下文；⑥ 生成物重生成：`rule_catalog --write`（2022 条）/ `rule_execution_matrix --write` / `.rule_ids_snapshot.json`（+5 ID）/ `specs/INDEX.md`；⑦ 验收：DTBO gate 15/15 PASS、`test_default_rules_ratchet.py` 7 passed、`test_rebate_contract_service.py` 18 passed、脚本实测三处默认值填充且显式值不被覆盖（`T5B4_DEFAULTS_OK`）；⑧ T5 收尾：默认规则 15 条（items 2 + customer_invoice 1 + service_catalog_item 2 + service_quality_plan 2 + recruiting_requisition 3 + candidate 2 + performance_template 2 + rebate_eligibility 1），`min_count` 15 / `target` 15 达成 |

#### 13.14.5 T6 —— `platform_check --actions` 29 条 `expense_*` reason 报错

| 项 | 内容 |
|---|---|
| 实证事实 | 29 条 ERROR 分布：`expense_claim` 8 / `expense_budget` 5 / `expense_advance` 4 / `expense_request` 4 / `expense_payment` 3 / `expense_card_transaction` 2 / `expense_policy` 2 / `expense_document_verification` 1；全部为 `meta/schemas/expense_*.yaml` 的 `action_runtime:` 带 `handler:` 但缺 `reason`（`platform_check.py` L469-472 规则「带 handler 的动作未说明为何不能通用执行」）；`platform_baseline.json` 无 expense 条目、`platform_domain_ratchet.json` 无 `actions` 段 → 当前仅 `--actions` 独立报错 |
| 方案（逐动作二选一） | **(a) 删 handler 交通用执行器**：纯状态推进动作（submit / withdraw / approve / reject / pay 等，需确认 transitions 声明覆盖该动作且无额外业务副作用）；**(b) 补 `reason`**：有业务副作用必须 handler（如预算占用/余额校验/凭证生成），补 1 行说明为何不能通用执行。建议先 (a) 后 (b)，每文件一批 commit |
| 验收 | `python -m meta.tools.platform_check --actions` 0 ERROR；`python -m meta.tools.domain_tx_bo_gate --strict`（DTBO-13 不受影响）；expense 域相关测试回归（`test.py --file meta/tests/service/.../test_expense_*.py` 按实际文件） |
| 回滚 | 逐文件 revert commit |
| 风险 | 低–中（删 handler 前必须确认 transitions 能承接，否则动作不可用；纯补 `reason` 零行为风险） |

### 13.15 BO 与关系业务逻辑审视（2026-12-26，细化方案，待评审实施）

> 口径：§13.14 待办（T6/T2/T4/T3/T5）已全部关闭；本节是**新一轮「业务逻辑视角」审视**（用户 2026-12-26 提出「针对领域业务层的 BO 和关系更多从业务逻辑角度审视」），
> 只做只读盘点 + 细化方案，**未改任何代码**。审视项编号 O1–O7（O = Object/Relation）。
> 建议排期：**O2 → O7 → O3 → O4 → O1 → O5 → O6**（先低风险纯声明、再中风险行为改动、最后结构合并与清理）。
> 每项沿用 §13.13 纪律：worktree 独立分支、逐批 commit、逐批验收/回滚、改测试须 `rule_catalog --write`、测试走 `python d:/filework/test.py`。

#### 13.15.1 实测盘点（2026-12-26，worktree agent/domain-layering，只读脚本全量解析 625 schema）

| 维度 | 实测值 | 结论 |
|---|---|---|
| BO schema 总数 | 625 | — |
| 关系总数 | 1204（reference 1173 / parent_child 24 / composition 7） | — |
| 关系基数分布 | N:1 1178 / 1:N 20 / 1:1 6 | 基本合理 |
| 悬空 target（目标 BO 不存在） | **0** | 健康，无需处理 |
| 双向关系对 | 12 对，**均指向不同列**（如 `location.org_id` ↔ `org.default_inventory_location_id`、`uom.uom_group_id` ↔ `uom_group.base_uom_id`） | 合法双向导航，非重复声明，无需处理 |
| 关系孤岛（零关系 BO） | 221（占 35%） | 需区分配置型白名单 vs 漏建关系 → O5 |
| 物理表重名 | `deliveries` 4 BO / `delivery_lines` 4 BO | **语义分裂，最高风险** → O1 |
| 死对象（零关系 + 无 schema 引用 + 代码无字面引用） | 7 | 可清理 → O6 |
| 声明 `transitions` 的 BO | 146 | — |
| 有 `states` 无 `transitions` 的 BO | 30 | 状态可被任意改写 → O4 |
| 含 `status` 写入的服务文件 | 47，其中 12 个**完全未用** `apply_state` | 状态机双轨 → O3 |
| `*_snapshot` 字段 | 24，仅 2 个有不可变保护 | 快照可漂移 → O2 |
| `source_field` 不在 `fields` | 10（9×`document_type_id` + 1×`created_by`） | 隐式系统列约定 → O7 |

**方法论注记**：本节先做「已有机制检索」再提方案 —— 不可变保护已存在两套机制（`validation_guards` 的 `state_field_immutability.params.immutable_fields`，7 个 schema 使用；`field_policies`，116 个 schema 使用；`readonly: true` 共 540 处），故 O2 **复用既有机制、不新造词汇**（沿用 §13.11 方法论）。

#### 13.15.2 O1 —— `deliveries` / `delivery_lines` 四 BO 共表（P0，需决策先行）

| 项 | 内容 |
|---|---|
| 实证事实 | 4 个 BO 同声明 `table_name: deliveries`：`delivery` / `shipment_delivery` / `internal_transfer_delivery` / `purchase_receipt_delivery`（字段数 25/23/17/13）；4 个 `*_line` 同声明 `delivery_lines`：`delivery_line` / `shipment_delivery_line` / `internal_transfer_delivery_line` / `purchase_receipt_delivery_line`。其中 `purchase_receipt_delivery` / `internal_transfer_delivery` / `shipment_delivery_line` 属死对象（零关系 + 无 schema 引用 + 服务/API 无字面引用）；`delivery` 有 2 处 schema 引用且被 `case_executors/case_service_grc.py`、`delivery_discrepancy.py`、`case_intake.py`、`change_request_service.py`、`channel_order_change_service.py` 引用 |
| 业务风险 | 同一物理表 4 套字段声明：任一侧加字段/改校验，其余三侧变「声明不一致」；写库按哪个 BO 校验取决于调用方 ⇒ 同一行数据可过一套规则绕另一套规则。与项目「同应用内重复物理表名启动期守卫」不变量直接冲突 |
| 方案（决策 D-O1） | 二选一：**(a) 合并**——保留 `delivery` + `delivery_line` 为唯一真源，用 `delivery_type` 区分 `shipment / purchase_receipt / internal_transfer` 语义，其余 3 个 BO 标 `deprecated: true` 后删除；**(b) 分表**——3 个 BO 各自改独立 `table_name`（`shipment_deliveries` 等），保留各自字段集。推荐 (a)（与「单据类型规范」一致，避免再建三张近似表） |
| 前置核查（必须先做） | ① 4 个 schema 分属哪个 app manifest / 是否走 legacy 白名单（解释守卫为何未拦截）；② 真实库 `deliveries` 表实际列集合与哪一侧 schema 一致；③ 若选 (a)：删除 schema 需同步 `python -m meta.tools.sync_schema`（`meta/schemas/generated_schema.sql` 快照）并过 Schema drift 钩子；④ 确认 `delivery_type` 字段是否已存在 |
| 验收 | `python -m meta.tools.domain_tx_bo_gate --strict`（15/15）；Layering domain guard（schema unique）；Schema drift 钩子通过；引用 3 个死 BO 的测试若有则同步清理 |
| 回滚 | revert commit（schema 恢复 + 重新生成 `generated_schema.sql`） |
| 风险 | 中高（涉物理表语义与 DDL 快照；必须先完成前置核查与 D-O1 决策，不得直接删 schema） |

#### 13.15.3 O2 —— 快照字段不可变保护（P0，纯声明低风险，可立即开工）

| 项 | 内容 |
|---|---|
| 实证事实 | 24 个 `*_snapshot` / `*_snapshot_json` 字段中仅 2 个有保护（`expense_claim.policy_snapshot` 见 `expense_claim.yaml:151-162` 的 `validation_guards[state_field_immutability].params.immutable_fields`；`expense_request.policy_snapshot` 同构）。**22 个无保护**：`sales_order_line.price_snapshot` / `config_snapshot`、`sales_quotation_line.price_snapshot` / `config_snapshot`、`freight_order_line.rate_snapshot`、`grir_accrual_line.{qty,price,amount}_snapshot`、`expense_payment.bank_account_snapshot`、`expense_claim_line.policy_snapshot`、`rebate_settlement.approval_snapshot`、`contract_version.rule_snapshot`、`calc_detail.factor_snapshot`、`calc_result.fact_snapshot`、`benefit_enrollment.calc_snapshot_json`、`piece_rate_record.rule_snapshot_json`、`performance_review_item.{title,description,target,actual,unit}_snapshot`、`workflow_run.definition_snapshot`、`customer_credit_check_log.{credit_limit,tolerance_pct}_snapshot` |
| 业务语义 | 快照是「单据成立/计算发生时的历史事实」：允许普通 update 改写，则审计追溯、返利与 GRIR 复算、绩效回顾比对全部失去基准（不是理论风险，是口径风险） |
| 方案 | 复用 `validation_guards` 的 `state_field_immutability`（`params.immutable_fields` 增列快照字段，配 `immutable_unless: <草稿态>`；无草稿态的对象用 `field_policies` readonly）。**不新增机制、不新增字段** |
| 分批 | **O2-A（交易单据 12 字段）**：sales_order_line 2 / sales_quotation_line 2 / freight_order_line 1 / grir_accrual_line 3 / expense_payment 1 / expense_claim_line 1 / rebate_settlement 1 / contract_version 1；**O2-B（计算与审计 10 字段）**：calc_detail 1 / calc_result 1 / benefit_enrollment 1 / piece_rate_record 1 / performance_review_item 5 / workflow_run 1 / customer_credit_check_log 2 |
| 门禁建议（候选规则 DTBO-18） | 扫描所有 `*_snapshot` / `*_snapshot_json` 字段必须落在某条 `validation_guards[*].params.immutable_fields` 或 `field_policies` readonly 中；存量走 baseline 只减不增（与 DTBO-01/17 同构）。**实施前提**：`domain_tx_bo_gate.py` 的 `RULES` 常量需扩到 DTBO-18（当前硬编码 `DTBO-01..14 + DTBO-17`） |
| 验收 | 每批：`python -m meta.tools.domain_tx_bo_gate --strict`；对应域测试回归（如 `test_sales_order_*`、`test_expense_*`）；若加 DTBO-18 则加 `test_domain_tx_bo_gate.py` 用例 |
| 回滚 | 逐批 revert commit |
| 风险 | 低（纯声明；唯一注意点是 `immutable_unless` 草稿态取值必须与对象状态枚举一致，否则会拦住正常的草稿期编辑） |

#### 13.15.4 O3 —— 状态机双轨：服务直写 `status` 不走 `apply_state`（P1，中风险）

| 项 | 内容 |
|---|---|
| 实证事实 | 47 个服务文件含 `status` 写入；其中 **12 个完全未用 `apply_state`**：`change_control_service.py`（9 处 `UPDATE ... SET status = ?`，L745/764/791…）、`inventory_reservation_service.py`（7 处，L321/414/724…）、`rule_package_delivery_service.py`（5）、`approval_service.py`（4）、`print_repository.py`（4）、`org_role_service.py`（3）、`skill_service.py`（3）、`receipt/cancel_reverse_mixin.py`（3）、`employee_mobility_service.py`（2）、`external_worker_account_service.py`（2）、`external_worker_settlement_service.py`（2）、`import_staging_service.py`（2） |
| 最清晰缺口 | `change_control_service.py` 对应 `change_request.yaml` **已声明 `transitions`**，服务侧却用裸 SQL 改状态 ⇒ 声明被绕过：无 guard、无 CAS 并发保护、不校验合法迁移 |
| 方案 | **O3-C1**：`change_control_service.py` 9 处 SQL 改走 `apply_state`（`meta/core/state_action.py`，语义同 `supplier_negotiation_service._apply_transition` 的封装方式），补并发/非法迁移测试；**O3-C2**：其余 11 个文件逐个判定——对应 BO 有 transitions 的照 C1 改，无 transitions 的先归 O4 补声明再改；**O3-C3（可选门禁）**：服务层 `SET ... status = ?` 计数棘轮（存量只减不增） |
| 验收 | 每批：`python -m meta.tools.domain_tx_bo_gate --strict`；`python d:/filework/test.py --file meta/tests/service/<域>/test_<service>.py`；`change_request` 状态迁移 golden 用例（非法迁移必须被拒） |
| 回滚 | 逐文件 revert commit |
| 风险 | 中（改状态写入路径会改变并发与非法迁移行为；必须先确认该域现有测试覆盖迁移路径，未覆盖的先补测试再改） |

#### 13.15.5 O4 —— 30 个 BO 有 `states` 无 `transitions`（P1，需域 owner 确认边集）

| 项 | 内容 |
|---|---|
| 实证事实 | 30 个 BO 声明了 `states` 但无 `transitions`：`inventory_reservation`(6 态) / `serial_number`(8) / `case`(6) / `case_action`(8) / `signature_request`(8) / `global_assignment`(11) / `timesheet`(5) / `transfer_shipment`(3) / `payslip`(2) / `store_shift`(5) / `store_receipt_note`(3) / `store_stock_clearance`(4) / `sales_order_schedule`(4) / `sales_quotation_line`(3) / `work_plan_forecast`(4) / `external_work_order`(4) / `external_worker_asset`(5) / `external_worker_invoice`(4) / `background_check`(4) / `person_document`(4) / `person_identification`(4) / `security_access`(5) / `mobility_document`(5) / `engagement`(5) / `internal_opportunity`(3) / `gig_assignment`(3) / `absence_certification`(4) / `attendance_period_summary`(3) / `attendance_schedule`(4) / `cash_drawer_session`(2) |
| 业务风险 | 状态枚举只当字典用：任何调用方能从任意态改到任意态，无合法迁移校验、无并发保护（`inventory_reservation_service.py` 7 处直写 SQL 正是此缺口） |
| 方案 | 分批补 `transitions`（按业务重要性）：**O4-D1** 库存/履约类 `inventory_reservation` / `transfer_shipment` / `sales_order_schedule`；**O4-D2** 工单与案例 `case` / `case_action` / `signature_request` / `external_work_order`；**O4-D3** 人资类 `timesheet` / `payslip` / `global_assignment` / `background_check` 等；**O4-D4** 零售/门店类 `store_shift` / `store_receipt_note` / `store_stock_clearance` / `cash_drawer_session` |
| 硬约束 | ① 边集必须逐对象经域 owner 确认（§8 风险）；② 补 `transitions` 后必须跑 `python -m meta.tools.sync_transition_rules`（§12.3）同步 `rules[state_transition]`，否则 DTBO-01 报「双轨分叉」；③ 无出边状态需按 DTBO-03 标 `category: terminal`（当前 DTBO-03 已报 4 条：`interview.NO_SHOW`、`inventory_count.posted`、`retail_transactions.draft/suspended`，补边集时一并处理） |
| 验收 | `python -m meta.tools.domain_tx_bo_gate --strict`（DTBO-01/03 通过）；`sync_transition_rules` 后 `rule_catalog --write`；对应域测试 |
| 回滚 | 逐对象 revert commit |
| 风险 | 中（补边集可能收紧既有业务路径；必须先跑该域全量测试确认无「现在能改、补边后改不了」的路径） |

#### 13.15.6 O5 —— 221 个关系孤岛（P2，需分类，非全量补关系）

| 项 | 内容 |
|---|---|
| 实证事实 | 221 个 BO 零关系（占 625 的 35%）。其中合理孤立：`audit_log` / `attachment` / `agent_runs` / `agent_tool_invocations` / `attribute_definition` / `annotation` 等平台与配置型对象；**疑似漏建关系的业务对象**：`allocation_rule` / `batch_selection_policy` / `benefit_option` / `calc_detail` / `calc_procedure` / `calc_procedure_step` / `background_check` / `assignment_package`（例：`calc_detail.factor_snapshot` 存在但无指向 `calc_procedure` 的关系 ⇒「算出来但说不清依据哪条规程」） |
| 方案 | **O5-E1（只读盘点，先做）**：对 221 个孤岛做机器分类——按表名前缀/目录归属 + 是否有 `action_runtime`/`states`/`rules` 判定「配置型 / 平台型 / 业务型」，输出清单交域 owner 过目；**O5-E2**：业务型孤岛逐个补关系（每条关系需给出业务语义说明）；**O5-E3（可选门禁）**：新增「关系孤岛登记」配置（如 `meta/config/relation_islands_allowlist.yaml`），未登记的零关系 BO 报 WARN（新增 BO 必须显式声明「为何无关系」） |
| 验收 | O5-E1：清单产出并附分类依据；O5-E2：每批 `domain_tx_bo_gate --strict` + Layering domain guard；O5-E3：门禁用例 + 存量进 allowlist |
| 回滚 | 逐批 revert commit |
| 风险 | 低（纯声明）；但**不要为了降数字批量补假关系**——每条关系必须能说出业务语义 |

#### 13.15.7 O6 —— 7 个死对象清理（P2，纯清理）

| 项 | 内容 |
|---|---|
| 实证事实 | 零关系 + 无任何 schema 引用 + `meta/services|api|core` 无字面引用的 BO 共 7 个：`internal_transfer_delivery`(13 字段) / `internal_transfer_delivery_line`(9) / `purchase_receipt_delivery`(25) / `purchase_receipt_delivery_line`(23) / `shipment_delivery_line`(17) / `permission_resource_inheritance`(7) / `stock_segment_stocking_policy`(7)；均无 `states` / 无 `action_runtime` |
| 方案 | 前 5 个随 O1 决策一并处理（若选合并则一起删）；后 2 个（`permission_resource_inheritance` / `stock_segment_stocking_policy`）单独确认后标 `deprecated: true` 或删除 |
| 前置核查 | ① 是否有 DB 表仍在用（真实库 `data_permission_rules` / `stock_segment_stocking_policies` 是否被非 schema 路径写入）；② 删除后必须 `python -m meta.tools.sync_schema` 重生成 `generated_schema.sql` 并过 Schema drift 钩子；③ 删除前 grep 迁移脚本/种子数据是否引用 |
| 验收 | `python -m meta.tools.domain_tx_bo_gate --strict`；Schema drift 钩子；Layering domain guard |
| 回滚 | revert commit（schema 恢复 + 重生成 DDL 快照） |
| 风险 | 低–中（删 schema 影响 DDL 快照；必须先确认无 DB 侧引用） |

#### 13.15.8 O7 —— 隐式系统列约定显式化（P3，低风险）

| 项 | 内容 |
|---|---|
| 实证事实 | 10 处关系的 `source_field` 不在本 BO `fields` 中：9 处为 `document_type_id`（走 `document_type_field:` 声明，如 `purchase_order.yaml:1676-1683` 的 `purchase_order_to_type_definition`），1 处为 `org_hierarchy_def.created_by`（`org_hierarchy_def.yaml:339`）。两类都是平台注入列，但「不算普通字段」是隐式约定 ⇒ 静态校验只能特判放行 |
| 方案 | ① 在 schema 声明规范里把「系统保留列」（`document_type_id`、`created_by`、`updated_by`、`tenant_id`）显式化为 `system_columns:` 或字段级 `injected: true`，让门禁能真正校验（而不是白名单特判）；② 顺带决策：`created_by → user` 全库仅 1 处建模，其余 577 个 schema 无「创建人」关系 —— 是否统一补，或明确「审计列不建关系」写进规范 |
| 验收 | `python -m meta.tools.domain_tx_bo_gate --strict`；Declaration gate（schema keys）；`python d:/filework/test.py --file meta/tests/declaration/...` |
| 回滚 | revert commit |
| 风险 | 低（声明层；若新增 `system_columns` 键需同步 `meta/schemas/README.md` 与 Declaration gate 白名单） |

#### 13.15.9 分批实施顺序与依赖

| 顺序 | 批 | 内容 | 依赖 | 风险 |
|---|---|---|---|---|
| 1 | O2-A / O2-B | 22 个快照字段补不可变（复用 `state_field_immutability`） | 无 | 低 |
| 2 | O7 | 系统列约定显式化（先写规范再改 schema） | 无 | 低 |
| 3 | O3-C1 | `change_control_service` 改走 `apply_state` | 先补该域迁移测试 | 中 |
| 4 | O4-D1..D4 | 30 个 BO 补 `transitions`（逐对象域 owner 确认） | 与 O3-C2 联动 | 中 |
| 5 | O1 | `deliveries` 四合一（决策 D-O1 先行） | 前置核查 4 项 | 中高 |
| 6 | O5-E1..E3 | 221 孤岛分类 → 业务型补关系 → 可选门禁 | O5-E1 只读盘点 | 低 |
| 7 | O6 | 7 个死对象清理 | O1 决策 | 低–中 |

#### 13.15.10 待决策项（需用户/域 owner 拍板）

| 编号 | 决策 | 选项 |
|---|---|---|
| D-O1 | `deliveries` / `delivery_lines` 四 BO 共表如何处理 | (a) 合并为 `delivery` + `delivery_type`（推荐） / (b) 各 BO 独立表名 |
| D-O2 | 快照不可变是否加门禁 DTBO-18（存量 baseline 只减不增） | 加 / 不加（只补声明） |
| D-O3 | 审计列 `created_by` 是否统一建「创建人」关系 | 统一建 / 明确不建并写进规范 |
| D-O4 | 关系孤岛是否加登记门禁（新增 BO 零关系须显式声明） | 加 / 不加 |
| D-O5 | O4 的 30 个 BO 补 `transitions` 是否全部推进，或只推库存/履约主链 | 全量 / 只主链 |

#### 13.15.11 门禁化方案（把 O1–O7 固化为静态检查 + 存量棘轮）

> 目标：**避免「发现一次、修一次、下一轮再漏一批」**。原则：能静态判定的全部进门禁；存量走 baseline **只减不增**；不做「只报告不阻断」的摆设（WARN 项也要有棘轮）。
> 根因回顾（用户 2026-12-26 追问「为何之前没发现」）：DTBO-01..17 全部校验「声明 ↔ 声明」一致性（YAML 内部、与基线比对、allowlist 过期），**不校验「声明 ↔ 物理事实」**（表名是否撞、快照是否受保护、服务 SQL 是否绕过状态机、关系是否成孤岛）⇒ 门禁全 PASS 不等于模型无问题。本节把这一层补上。

**落点分三层**（避免全塞进一个 gate）：

| 层 | 落点 | 管什么 | 现状 |
|---|---|---|---|
| 层 1 | `meta/tools/domain_tx_bo_gate.py`（DTBO 规则集） | 纯 schema 声明类可静态判定 | 现有 15 条规则（DTBO-01..14 + 17）；`RULES` 常量硬编码，新增需同步扩 |
| 层 2 | 新工具 `meta/tools/model_health_check.py` | 跨文件聚合类（共表、孤岛、死对象、服务层 status 直写） | **不存在**，对标 Dataverse Solution Checker / Salesforce Health Check |
| 层 3 | pytest 棘轮（参考 `test_action_registration_ratchet.py`） | 需读 Python 源码的计数类 | 已有 1 个（action 注册棘轮），本层新增 2 个 |

**门禁清单**：

| 编号 | 判定规则 | 对应 | 落点 | 存量 | 严重级 |
|---|---|---|---|---|---|
| G-O1 | 同一 `table_name` 被 >1 个 BO 声明（先查是否同 app；跨 app 记 INFO） | O1 | 层 2 | 2 组（`deliveries` / `delivery_lines` 各 4 BO） | ERROR（先入 baseline） |
| G-O2（= **DTBO-18**） | `*_snapshot` / `*_snapshot_json` 字段必须出现在某条 `validation_guards[*].params.immutable_fields` 或 `field_policies` readonly 中 | O2 | 层 1 | 22 | ERROR（baseline 22，只减不增） |
| G-O3 | 服务文件内 `SET ... status = ?`（或 `payload['status'] =`）处数按文件计数 | O3 | 层 3 | 47 文件含 status 写，其中 12 文件未用 `apply_state` | 棘轮（只降不升） |
| G-O4 | `states` 非空但 `transitions` 为空的 BO 数 | O4 | 层 3 或层 2 | 30 | 棘轮（只降不升） |
| G-O5 | 零关系 BO 必须在 `meta/config/relation_islands_allowlist.yaml` 登记（登记需带 `reason`） | O5 | 层 2 | 221（一次性生成） | 未登记 ERROR |
| G-O6 | 零关系 + 无 schema 引用 + 代码无字面引用 → 死对象清单 | O6 | 层 2 | 7 | WARN（报告，不阻断；数量棘轮只降不升） |
| G-O7 | `relations[].source_field` 不在 `fields` 中必须命中 `system_columns` 显式声明 | O7 | 层 1 或 Declaration gate | 10（9×`document_type_id` + 1×`created_by`） | ERROR |

**分批**：

| 批 | 内容 | 依赖 | 风险 |
|---|---|---|---|
| **H1** | 纯声明门禁：`domain_tx_bo_gate.py` 的 `RULES` 常量扩到 `DTBO-18` + 新增 `_check_dtbo18`（快照保护扫描，存量 baseline 22，只减不增）+ `test_domain_tx_bo_gate.py` 用例；G-O7 系统列显式化（schema 声明规范 + 校验） | 无 | 低 |
| **H2** | 新工具 `meta/tools/model_health_check.py`：输出 ERROR/WARN/INFO 三段 + `--write-baseline`（写 `meta/config/model_health_baseline.json`，只降不升）+ `--check <G-Ox>` 单查；挂 `.pre-commit-config.yaml`（id: `model-health-check`，与现有 34 个 hook 并列，仅对变更文件触发可省时） | H1 无硬依赖，可并行 | 低 |
| **H3** | 层 3 两个 pytest 棘轮：G-O3（服务 status 直写，按文件计数上限）+ G-O4（states 无 transitions 数上限），形态照抄 `meta/tests/service/action/test_action_registration_ratchet.py`（`MAX_*` 常量 + 只降不升断言） | 无 | 低 |
| **H4** | G-O5 孤岛登记：一次性生成 221 条 `relation_islands_allowlist.yaml`（带分类 + reason），未登记的新零关系 BO 报 ERROR | H2 | 低 |

**验收**：每批 `python -m meta.tools.domain_tx_bo_gate --strict`（15/15，H1 后 16/16）；`python d:/filework/test.py --file meta/tests/declaration/test_domain_tx_bo_gate.py`；新棘轮测试文件；`git commit` 时 pre-commit 新 hook 通过；`python -m meta.tools.rule_catalog --write` 若动 schema。

**回滚**：逐批 revert commit（H1 回滚需同时回退 `RULES` 常量与 baseline；H2/H3 回滚删文件 + 摘 hook）。

**风险**：低（全部为检查器与基线，不改业务代码）；唯一注意点是 H1 的 DTBO-18 存量基线必须精确等于实测 22，否则 `--strict` 会红；H4 的 allowlist 生成必须按「配置型 / 平台型 / 业务型」分类给出 reason，避免把业务孤岛一次性洗白。

**与既有门禁的关系（不重复造）**：DTBO-01 管 `transitions ↔ rules[state_transition]` 派生一致性、DTBO-03 管状态 category 建议、DTBO-17 管 default 规则采用率、DTBO-13 管平台动作声明化；本节 7 条只补**「声明 ↔ 物理事实」**（表名/快照/系统列）与**「跨文件聚合」**（孤岛/死对象/服务直写）两块空白，与既有规则无重叠。

---

### 13.16 行业对标：头部产品如何处理同类问题（2026-12-26，Web 检索）

> 目的：验证 §13.15 的 7 项判断是否符合主流做法，并给「门禁化」方案找参照系。检索事实如下（链接见各条）。

| 平台 / 产品 | 机制事实 | 对应审视项 | 对我们的启示 |
|---|---|---|---|
| **Microsoft Dataverse** | ① 表有 `StateCode` / `StatusCode` 配对；② 表可设 `EntityMetadata.EnforceStateTransitions = true`，每个 `StatusOptionMetadata.TransitionData` 存一份 XML 声明「当前状态允许迁到哪些状态」，**由平台强制校验**（[Define custom state model transitions](https://learn.microsoft.com/en-us/power-apps/developer/data-platform/define-custom-state-model-transitions)）；③ Solution Checker 对组件做规则化体检（规则名 + 严重级 + 修复文档链接）；Solution Component Validator 做 ALM 分层校验（[Solution component validator](https://learn.microsoft.com/en-au/dynamics365/guidance/resources/solution-component-validator)） | O4 / O3 / 门禁化 | ① 状态机的正确形态是「元数据声明合法迁移 + **平台强制**」，不是「服务自觉调 `apply_state`」⇒ O3 与 O4 必须一起做，只补声明不强制等于没补；② 聚合类问题应由**体检器**统一出报告，而非等人工审视 |
| **SAP S/4HANA** | 状态管理是表驱动：用户状态参数文件（TJ30T）、系统状态（TJ02T / JEST 由业务事务写入）；事务码 BS22 控制「某业务事务在某状态下允许/禁止」；字段编辑性按状态设定（[SAP status management](https://gary5496.github.io/2018/03/sap-status-functions/)） | O3 / O4 | 「服务里直接 `UPDATE ... SET status`」在 SAP 语境里等于**绕过业务事务**，属模型违规而非实现细节 ⇒ O3 的整改方向正确（改走 `apply_state`），不是可选项 |
| **Salesforce** | Health Check 按基线打分（Salesforce Baseline Standard 或自定义 baseline，可导出/导入，见 [Salesforce Security Guide Spring '26](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/salesforce_security_impl_guide.pdf)）；完整 org 体检六域包含「**遗留或不再支持的构建堆积**」「数据可信」（[Salesforce Health Check 2026](https://www.getclientell.com/salesforce-blogs/salesforce-health-check-complete-guide-2026)、[六域清单](https://www.abstraktsolutions.com/resources/salesforce-health-check-checklist/)） | O6 / O2 / 门禁化 | ① 「基线 + 打分」与我们 DTBO 基线棘轮（只降不升）是同一思路，说明方向对；② 「遗留堆积」被列为独立审视域 ⇒ O6 死对象清理应**常态化**（进体检器），不是一次性清扫 |
| **金蝶云星空 BOS** | 字段锁定性是一等公民：`修改时锁定`、按「单据状态列表」配置各状态下的字段锁定性、单据类型级「修改时不可维护」；字段值更新事件 / 实体服务规则均为声明式配置（[BOS 字段锁定](https://vip.kingdee.com/article/373274761772030208)、[按状态控制字段锁定性](https://vip.kingdee.com/questions/622810052067604736)） | O2 | 快照不可变在国产主流 ERP 里就是「**字段级声明 + 状态驱动锁定**」。我们已有 `validation_guards.state_field_immutability` 机制（7 个 schema 在用），**缺的是覆盖率（22/24）不是能力** ⇒ O2 纯声明即可闭环 |
| **Odoo**（参考） | `_inherits` 委托继承允许「同一物理表多个 model」，但必须**显式声明**；`compute` + `store` 字段可 `readonly` | O1 | 同表多 BO 本身不是错，**错在「隐式共表」**：要么显式契约（委托/继承声明），要么分表 ⇒ D-O1 的两个选项都成立，但不能维持现状 |

**共性结论（5 条）**：

1. **状态机必须平台强制**（Dataverse `EnforceStateTransitions`、SAP 业务事务控制）：声明合法迁移只是第一步，**不强制则等于没声明** ⇒ O3（改走 `apply_state`）+ O4（补 `transitions`）应合并推进，并在 `apply_state` 侧对「未声明 transitions 的对象」拒绝写状态（而不是放行）。
2. **不可变/快照是字段级一等公民声明**（金蝶 BOS 字段锁定性、Salesforce formula 只读）：我们机制已有、覆盖不足 ⇒ O2 + DTBO-18 方向正确，成本最低、收益最直接，**应排第一**。
3. **模型体检工具要常态化**（Solution Checker / Health Check / SAP ATC）：头部产品都把「模型/元数据体检」做成独立工具 + 基线打分，而不是靠人工评审 ⇒ O1/O5/O6 进 `model_health_check.py` 并挂 pre-commit 是必要投入，不是锦上添花。
4. **遗留物清理是独立审视域**（Salesforce 六域之「遗留堆积」）：O6 死对象不该只做一次，要有持续检测（G-O6 棘轮）。
5. **同表多 BO 需要显式契约**（Odoo `_inherits`）：O1 的 D-O1 决策必须落到「显式声明」——无论选合并还是分表，都要有可被门禁读到的声明。

**对 §13.15.11 门禁化方案的两处修正（据对标）**：

- **修正 1**：`apply_state` 对「目标 BO 未声明 `transitions`」应**拒绝并报错**（对应 Dataverse `EnforceStateTransitions`），而不是静默放行 —— 否则 O4 补声明永远可以被绕过。建议在 O3-C1 同批加该拒绝逻辑（配 1 条测试）。
- **修正 2**：`model_health_check.py` 的输出格式参照 Solution Checker：每条 finding 带 `规则编号 / 严重级 / 位置 / 修复文档链接（spec 锚点）`，并支持 `--write-baseline` 生成只降不升基线，与 DTBO 基线同构（便于统一「基线只减不增」的团队认知）。

---

### 13.17 单一事实（SSOT）审视：多真源清单与收口方案（2026-12-26，v1.9）

> 口径：本 spec 名为「**单一事实**收口规格」，§13.15 从「模型结构」视角盘点（表/关系/快照/状态），本节换「**同一业务事实是否有唯一声明真源**」的视角再盘一次：
> 一个事实如果能在两处以上被独立声明或独立改写，就是多真源；多真源必然漂移。**只做只读取证 + 收口方案，未改代码**。
> 编号 S1–S8（S = Single-truth 审视项）。取证脚本为只读解析（625 schema + 服务源码 grep）。

#### 13.17.1 判定口径（四问 + 五类真源形态）

对每个业务事实问四句：**① 谁定义它？② 谁派生它？③ 谁可以改写它？④ 不一致时以谁为准？** 四问答不齐即为多真源。
按形态分五类，收口方向固定为「**声明真源唯一 + 派生只读 + 写路径唯一 + 物理事实可校验 + 隐式注入显式化**」：

| 形态 | 含义 | 收口方向 |
|---|---|---|
| 声明真源 | YAML 元数据里定义事实的地方 | 只允许一处，其余必须是派生 |
| 派生缓存 | 由声明生成、可重建的产物（`rules[state_transition]`、`rule_catalog.json`、`generated_schema.sql`） | 只读、由工具生成、禁止手改 |
| 运行时写路径 | 服务代码直接写库（`UPDATE ... SET status`、`payload['x'] or 默认值`） | 必须经统一入口（`apply_state` / `apply_defaults`），不得绕过 |
| 物理事实 | 物理表列、FK、实际数据 | 必须能被静态校验（表名唯一、系统列显式） |
| 隐式注入 | 平台注入但未声明的列（`document_type_id` / `created_by`） | 显式声明为 `system_columns` |

#### 13.17.2 多真源清单（S1–S8，实测取证）

| 编号 | 业务事实 | 真源候选（几处） | 冲突形态 | 实测证据 | 收口方向 | 优先级 |
|---|---|---|---|---|---|---|
| **S1** | 单据状态与合法迁移 | **3**：`transitions`（声明）→ `rules[state_transition]`（派生）→ 服务 SQL 直写（写路径） | 声明了 transitions 却被服务绕过；无 transitions 的对象可任意改 | 146 BO 有 transitions；47 服务文件含 status 写，其中 **12 个完全未用 `apply_state`**（`change_control_service` 9 处 SQL 对应已声明 transitions 的 `change_request`） | 唯一真源 = `transitions`；`rules` 为派生缓存（DTBO-01 已管）；服务一律经 `apply_state` 且对无 transitions 对象**拒绝**（§13.16 修正 1） | P0 |
| **S2** | 字段「不可改」 | **6**（**v1.11 更正**：原写 4 种且把 `state_field_immutability` 记成 transition 级，实际它在**顶层 `guards:` 键**下）：`field_policies.effect=readonly`（46 schema / 164 条）· `state_field_policies`（**69 schema**，`{状态: {readonly/hidden/required}}`）· `field_freezes`（**8 schema**）· `guards[name=state_field_immutability]`（6 schema：expense_advance:99 / expense_claim:151 / expense_payment:82 / expense_policy:84 / expense_request:101 / purchase_order:377）· `fields[].readonly: true`（10 字段）· `validation_guards[type=guard_rule]`（51 schema / 123 条） | 同一事实 6 种声明位置，审计/门禁要查 6 处；写的人各选一种 ⇒ 覆盖漏洞（24 个快照无保护就是漏的结果） | 详见 §13.19.2 | 收敛方向已有（`test_state_field_policy_all.py:258`：旧 `state_field_policies` 已并入列表语法，带 legacy 告警）⇒ **新增只允许 `field_policies`**，老形态分批迁；DTBO-18 判定写清「6 处任一命中即算受保护」 | P0 |
| **S3** | 字段默认值 | **3 + 服务兜底**（**v1.11 更正**：原写 2 种，漏了 `defaults:` 顶层键 9 schema，见 §13.19.2）：`rules[type: default]`（15 条，T3/T5 新迁）· `defaults:`（9 schema，消费方 `deep_insert_engine`/`defaults_resolver`）· 字段级 `fields[].default` · 服务层 `or '<默认>'` 兜底（仍在） | YAML 与 Python 各写一份默认值，改一处忘一处即漂移 | **schema 内无双写（实测字段级 `default:` 与 rules default 冲突 0）**，但服务层兜底仍在：`shared_service_catalog_service.py:146-147`（request_mode/request_kind）、`shared_service_quality_service.py:165-166`（sample_method/inspection_mode）、`recruiting_service.py:253`（requisition_type）、`performance_admin_service.py:413`（cycle_type） | 删除写路径的硬编码兜底（只留 YAML）；读路径兜底可留但须加一条「与 YAML 一致」断言测试 | P1 |
| **S4** | 快照 = 成立时的历史事实 | **2**：当前值列 vs 快照列，但快照列可被通用 update 改写 | 历史事实与当前事实共用同一种写入权限 ⇒ 快照可漂移 | 24 个 `*_snapshot` 仅 2 个受保护（22 个无保护） | 快照字段进 S2 的「恒定不可变」通道（`field_policies.effect=readonly` 或 transition 级）；DTBO-18 扫存量 | P0 |
| **S5** | `deliveries` / `delivery_lines` 的列定义 | **4 份**（4 个 BO 各一份，字段数 25/23/17/13） | 同表 4 份字段真源，写库校验取决于调用方 | `delivery` / `shipment_delivery` / `internal_transfer_delivery` / `purchase_receipt_delivery` 同表；4 个 `*_line` 同表 | D-O1 决策后一表一 BO（或显式委托声明），见 §13.15.2 | P0 |
| **S6** | 系统列清单（`document_type_id` / `created_by`） | **2**：平台隐式注入 vs schema 未声明 | 字段清单不完整 ⇒ 静态校验只能白名单特判 | 10 处 `source_field` 不在 `fields`（9×`document_type_id` + 1×`created_by`） | 显式声明 `system_columns`（见 §13.15.8 O7） | P2 |
| **S7** | 关系（外键语义） | **3 候选**：`relations` 声明 · 物理 FK（DDL）· 服务层手写 JOIN/WHERE | 关系只声明在 YAML，物理 FK 与服务手写 join 不受其约束 ⇒ 「声明了关系但库层无约束」 | **本轮未定量**（需扫 DDL 中 FOREIGN KEY 数与服务层 JOIN 数） | 先取证再定：若物理 FK 普遍缺失，明确「关系真源 = `relations` 声明，DDL 不建 FK」并写进规范；若有 FK 则建一致性校验 | P2（待取证） |
| **S8** | 状态是否终态 | **2**：`states[].category` 声明 vs `transitions` 出边推导 | 同一事实两处表达，可能不一致 | 30 个无 transitions 的 BO 里 **55 个** `initial/normal` 态无出边（= O4 的下游表现，**不是新矛盾**）；另有 4 条 DTBO-03 WARN（`interview.NO_SHOW`、`inventory_count.posted`、`retail_transactions.draft/suspended`） | category 应视为**派生事实**（由出边推导）；O4 补 transitions 后自然消解；DTBO-03 可从 WARN 升 ERROR | P1（随 O4） |

#### 13.17.3 与 §13.15.11 门禁的挂接关系

| S 项 | 挂接的 G 项 | 是否需新增门禁 |
|---|---|---|
| S1 | G-O3（服务 status 直写棘轮）+ G-O4（states 无 transitions 棘轮） | 复用，另加 `apply_state` 拒绝逻辑（§13.16 修正 1） |
| S2 | G-O2（= DTBO-18） | 复用；DTBO-18 判定需写清「4 处任一命中即受保护」 |
| S3 | **新增 G-O8**：`rules[type: default]` 的 `field` 不得在服务源码里出现同值 `or '<default>'` 兜底（按文件计数棘轮，存量 4 处只降不升） | **新增 1 条** |
| S4 | G-O2 | 复用 |
| S5 | G-O1 | 复用 |
| S6 | G-O7 | 复用 |
| S7 | — | 待取证后再定 |
| S8 | DTBO-03（现有 WARN） | 建议 O4 完成后升 ERROR |

#### 13.17.4 收口顺序（并入 §13.15.9 排期）

1. **S2 + S4**（不可变真源分工 + 22 个快照补保护）→ 同时落 DTBO-18（G-O2）：纯声明，最低风险。
2. **S3**（删服务层 4 处默认值兜底 + 加一致性断言 + G-O8 棘轮）：纯代码小改，但要过对应域测试。
3. **S1 + S8**（`apply_state` 拒绝无 transitions 对象 + O3-C1 改 `change_control_service` + O4 补 transitions）：中风险，按域推进。
4. **S5**（D-O1 决策后四表合一）：中高，决策先行。
5. **S6**（系统列显式化）：低。
6. **S7**：先跑取证脚本再定，不排期。

#### 13.17.5 待决策（新增）

| 编号 | 决策 | 选项 |
|---|---|---|
| D-S1 | 字段「不可改」的 4 种表达如何分工 | (a) 按 §13.17.2 S2 收口方向（恒定→field_policies / 按状态→state_field_immutability / readonly 仅 UI / guard_rule 留给业务守卫，**推荐**）；(b) 统一收敛到 `field_policies` 一种 |
| D-S2 | 服务层默认值兜底是否删除 | (a) 删除写路径兜底，只留 YAML（推荐）；(b) 保留兜底但加一致性断言测试 |
| D-S3 | 物理 FK 是否作为关系真源 | (a) 明确「关系真源 = `relations` 声明，DDL 不建 FK」；(b) 建 DDL FK 并加一致性校验（需先取证） |

---

### 13.18 待确认项分析与建议（2026-12-26，v1.10，仍待拍板未执行）

> 对 §13.15.10（D-O1..D-O5）与 §13.17.5（D-S1..D-S3）共 **8 项**待决策做证据化分析，每项给出「证据 → 推荐 → 影响面 → 不决策的代价」。**本节只做分析与建议，未改任何代码/schema。**
> 取证方式：只读脚本（625 schema 反向引用统计 + `meta/services|api|core` 字面引用计数 + transition/`field_policies` 保护面扫描 + `generated_schema.sql` FK 统计）。

**数字更正（以本节为准）**：§13.15.3 写「24 个 `*_snapshot`，22 个无保护」→ 本轮重测为 **26 个快照字段、2 个受保护、24 个无保护**，分布在 15 个 BO（受保护者：`expense_claim.policy_snapshot`、`expense_request.policy_snapshot`）。DTBO-18 的存量 baseline 应取 **24**。

#### 13.18.1 决策建议总表

| 编号 | 议题 | 关键证据（本轮实测） | **推荐** | 影响面 | 不决策的代价 |
|---|---|---|---|---|---|
| **D-O1** | `deliveries`/`delivery_lines` 四 BO 共表 | `delivery`：64 字段 / 代码引用 **369** / 入边 2 / 8 态 13 迁移；`delivery_line`：38 字段 / 23 引用。其余 6 个 BO：**入边 0、代码引用 0**（`shipment_delivery` 仅 1 次字面命中）、0 态 0 迁移 | **(a) 合并**：保留 `delivery` + `delivery_line` 为唯一真源；其余 6 个 BO 标 `deprecated` 后删除（不是改表名、不 drop 表） | 删除前需核 view_config / 权限 / 菜单 / 迁移脚本是否引用 6 个 BO id；`sync_schema` 不 drop 表，风险低 | 同表 4 份字段声明持续分叉，任何字段变更都要改 4 处且必然漏 |
| **D-O2** | 快照不可变是否加 DTBO-18 | 26 个快照字段，仅 2 个受保护（24 无保护，15 BO） | **加**（baseline 24，只减不增） | 新增 1 条规则 + 1 个测试 + baseline；不改业务 | 「只补声明不加门禁」⇒ 下一个人新增快照字段时继续漏（本轮 24 个就是没有门禁的产物） |
| **D-O3** | `created_by` 是否统一建「创建人」关系 | `created_by` 字段出现在 **33** 个 BO，其中建了关系的仅 **1** 个（`org_hierarchy_def`） | **不统一建，写进规范**：审计列（`created_by`/`updated_by`/`tenant_id`）不建业务关系，追溯走 `audit_logs` + `current_user()` | 若统一建 = 33 条 N:1 到 user 的噪音关系，对单据流/权限/联动无增益 | 每轮审视都要重复讨论同一问题（本轮已第二次） |
| **D-O4** | 关系孤岛是否加登记门禁 | 无出边 BO **221**；其中「无出边且无入边」的真孤岛 **180**（= 221 减去 41 个有入边者）；180 里配置型 49 / 业务型 131 | **加**，但 allowlist 分批：49 配置型直接入白名单（带 reason）；131 业务型由域 owner 分 3 批确认，**禁止一次性全洗白** | 一次性生成 180 条 allowlist 文件；新增零关系 BO 未登记即 ERROR | 新 BO 继续零关系落地，模型关系图长期不完整 |
| **D-O5** | 30 个「有 states 无 transitions」BO 补不补、补多少 | 按代码引用热度：`case` 716、`payslip` 55、`timesheet` 30、`transfer_shipment` 30、`case_action` 28、`sales_order_schedule` 22、`engagement` 16、`serial_number` 13；其余 22 个 ≤ 10 | **全量但分 2 批**：batch1 = 热度 top8 + 含不可逆终态者（closed/cancelled/void）；batch2 = 其余 22 个由域 owner 逐个确认，纯 CRUD 可显式标 `state_machine: none` 豁免 | 需跑 `sync_transition_rules` 重新派生 `rules`；每批改完跑 DTBO 门禁 | 「只推主链」会漏掉热度最高的 `case`/`payslip`（都不属库存/履约主链）；不补则任意状态可互跳 |
| **D-S1** | 字段「不可改」4 种表达如何分工 | `field_policies` readonly 164 / `validation_guards` guard_rule 123 / `fields[].readonly` 10 / transition 级 `state_field_immutability` 6 | **(a) 分工**（恒定不可变→`field_policies.effect=readonly`；按状态→`state_field_immutability`；`fields[].readonly` 仅 UI 提示；`guard_rule` 留给需业务计算的守卫） | 仅规范 + DTBO-18 判定认「4 处任一命中」；不改存量 | 选 (b) 单一化需改 123 条 guard_rule 的 Python handler，成本高且行为风险大，不建议 |
| **D-S2** | 服务层默认值 `or` 兜底是否删 | 写路径兜底 4 处：`shared_service_catalog_service.py:146-147`、`shared_service_quality_service.py:165-166`、`recruiting_service.py:253`、`performance_admin_service.py:413` | **(a) 删除写路径兜底，只留 YAML**；读路径兜底保留但加「与 YAML 一致」断言测试；配 G-O8 棘轮 | 4 个文件小改 + 4 个域测试；前提是 `apply_defaults` 必执行（异常时记录日志但不静默降级） | YAML 与 Python 各写一份默认值，改一处必漂移 |
| **D-S3** | 关系真源 vs 物理 FK | `generated_schema.sql` 有 **1047 条 FOREIGN KEY**（由 `schema_generator.py:863/1512` 从 `relations` 生成）vs `relations` 1204 条 | **明确：关系真源 = `relations` 声明，DDL FK 是派生**（已有，不需新建机制）；**修正原选项 (a) 的表述**（原写「DDL 不建 FK」与事实不符）；差值 157 条需补一份「不生成 FK 的原因清单」 | 只需文档 + 一条「FK 数 = 可建 FK 关系数」的核对测试（可选） | 无法回答「为什么 1204 条关系只有 1047 条 FK」，审计时被追问 |

#### 13.18.2 推荐组合（若全部采纳推荐项）

- **纯声明/文档（低风险，可立即开工）**：D-O2（DTBO-18，baseline 24）+ D-O3（规范条文）+ D-S1（规范条文）+ D-S3（文档 + 可选核对测试）
- **小改代码（中低风险）**：D-S2（删 4 处兜底 + G-O8 棘轮）
- **需要域 owner 确认**：D-O4（allowlist 分 3 批）、D-O5（batch2 的 22 个逐个确认）
- **需要一次性清理动作**：D-O1（6 个死 BO 标 deprecated 后删除，需先核引用）

#### 13.18.3 建议的拍板顺序

1. 先拍 **D-O2 + D-O3 + D-S1 + D-S3**（4 项均为规范/门禁，无业务行为变更）→ 直接开 H1 批（DTBO-18 + 系统列）。
2. 再拍 **D-S2**（删兜底 + G-O8）→ 开 H3 批。
3. 再拍 **D-O1**（合并 4 表为 1）→ 开清理批。
4. 最后 **D-O4 / D-O5**（都要域 owner 参与，排后面）。

> 一句话结论：8 项里 **6 项推荐「采纳且低风险」**，1 项（D-S3）需**修正原选项表述**，1 项（D-O5）建议**把「全量/只主链」改为「全量分 2 批 + 可显式豁免」**。

---

### 13.19 元数据模型驱动审视：元数据键位使用矩阵与多容器收口（2026-12-26，v1.11）

> 视角切换：§13.15（O）= **模型结构**（表/关系/快照/状态）；§13.17（S）= **业务事实**是否有唯一真源；本节（M）= **元数据键位本身**。
> 「元数据模型驱动」的定义：元数据是唯一模型，运行时只消费、不硬编码。因此要问三件事：**M1 同一概念有几个顶层键？M2 每个键有没有运行时消费者？M3 声明是否被运行时真的执行？**
> 取证：只读脚本（625 schema 顶层键聚合 + `meta/core|services|api|tools|scripts` 字面消费 grep + `lint_metamodel.py` 校验口径核对）。

#### 13.19.1 键位总览（625 schema / 106 个不同顶层键）

| 频段 | 键（出现 schema 数） |
|---|---|
| 高频 ≥100 | `id`/`name`/`description`/`semantics` 625 · `fields` 623 · `table_name` 623 · `indexes` 579 · `ui_view_config` 573 · `audit` 534 · `display_name_field` 518 · `deletion_policy` 515 · `relations` 502 · `aspects` 479 · `tenancy` 253 · `category_config` 207 · `states` 176 · `org_scope` 168 · `transitions` 146 · `rules` 136 · `parent_object` 136 · `document` 121 · `master_data_profile` 120 · `hierarchy` 108 |
| 中频 20–99 | `seeds` 99 · `import_export` 95 · `guards` 89 · `actions` 88 · `action_runtime` 83 · `authorization` 75 · `state_field_policies` 69 · `tenancy_reason` 60 · `validation_guards` 51 · `temporal_semantics` 50 · `approval` 46 · `field_policies` 46 · `generic_api_mode` 43 · `object_type` 41 · `nested` 39 · `routes` 35 · `list` 33 · `persistence` 33 · `skip_generic_api` 32 · `alternative_keys` 23 |
| 长尾 ≤9 | 约 **30 个键**（`defaults` 9 · `field_sets` 9 · `write_owners` 9 · `field_freezes` 8 · `requires_state_machine` 3 · `shared_service` 2 · `line_source_policy` 2 · `revision_policy` 2 · `print_templates` 2 · `base_object` 2 · `computed`/`milestones`/`line_transitions`/`base_table`/`aliases`/`metrics`/`security`/`lifecycle`/`hierarchies` 系列/`dimension_*` 系列 各 1） |

#### 13.19.2 M1：同一概念多容器（4 组，含对 §13.17 S2 的更正）

| 概念 | 容器（实测 schema 数 / 条数） | 判断 |
|---|---|---|
| **字段只读 / 不可改** | **6 种**：`field_policies`（46 / 164 条，`when.state` + `effect`）· `state_field_policies`（69，`{状态: {readonly/hidden/required}}`）· `field_freezes`（8，`{fields, when, effect, rule}`）· `guards[name=state_field_immutability]`（6）· `fields[].readonly: true`（10 字段）· `validation_guards[type=guard_rule]`（51 / 123 条） | **§13.17 S2 写「4 种」有漏**：漏了 `state_field_policies`（69，数量最大）与 `field_freezes`（8）。以本节 6 种为准。收敛方向其实已有：`test_state_field_policy_all.py:258` 注明「[R2 2026-11-21] 旧 `state_field_policies` 已并入列表语法」且带 legacy 告警开关 ⇒ 新形态 = `field_policies` 列表，老形态 69 个 schema 尚未迁 |
| **守卫** | **2 个并列容器**：`guards`（89 / 167 条，形状 `{name, actions, params}`）· `validation_guards`（51 / 123 条，形状 `{type: guard_rule}`） | 两者都被运行时消费（`guards` 命中 17 文件、`validation_guards` 命中 5 文件），但语义同为「动作守卫」、形状不同、分发器不同 ⇒ 新人不知道该写哪个；无任何 lint 校验「同一 BO 同时用两个容器」是否合理 |
| **默认值** | **3 种 + 服务兜底**：`fields[].default` · `rules[type: default]`（15 条，T3/T5 新迁）· `defaults:`（9 schema：purchase_order / purchase_order_line / purchase_receipt_delivery / sales_order / sales_order_line / sales_quotation …，消费方 `deep_insert_engine` / `defaults_resolver`）· 服务层 `or` 兜底（4 处） | §13.17 S3 只写了「rules + 服务兜底」两种，**漏了 `defaults:` 顶层键（9 schema）**。同一默认值事实在元数据层就有 3 个容器 ⇒ 门禁 G-O8 的扫描面要扩到 `defaults:` |
| **校验** | **2 种**：`validations`（12 schema，`{id, field, rule: min, other_field}`）· `rules`（136 schema） | 同一件事两套表达；`validations` 只 12 个 schema，属长尾实验 |

#### 13.19.3 M2：声明是否被真执行（2 个可验证点）

1. **`requires_state_machine: true` 3 个 schema，其中 1 个自相矛盾**：`engineering_change`（6 态 / 5 迁移）、`task`（11 / 24）、**`engineering_change_line`（0 态 / 0 迁移）** ⇒ 声明需要状态机却没有 `states`/`transitions`，是 O4「30 个无 transitions」之外的第 4 个实例，且更严重（连状态都没声明）。`state_machine_guard.py` 是消费者（该键 live），因此这是声明与事实不符，不是死键。
2. **`state_field_policies` 状态键与 `states[].code` 一致性 —— 已核实无违规**：`lint_metamodel.py:1055-1058` 按 `str(state) not in state_codes` 严格比对；实测 69 个 schema 的键全部命中 `states[].code`（大写 `SUBMITTED/OVERDUE/WAIVED/…` 的 BO 其 states 码本身就是大写）。**结论：大小写混用是风格不统一（BO 间），不是 bug，不得按缺陷报。**

#### 13.19.4 M3：死键与长尾键（消费率实测）

- **死键 3 个**（字面消费 grep 仅命中 `declaration_schema.py`，无任何运行时消费者）：
  `context_levels`（`hierarchies`）· `filter_dependencies`（`hierarchies`）· `conditional_required_examples`（`business_object`）
- **长尾键 30 个**（≤9 schema），分两类：
  - **平台能力键（保留）**：`hierarchies` 系列（`hierarchies`/`hierarchy_paths`/`hierarchy_scopes`/`api_mappings`/`dimensions`/`dimension_profiles`，均在 `hierarchies` 一个 schema 上）· `dimension_priority`/`dimension_object_mappings`/`combination_policy`（`dimension_object_mapping`）· `computed`（`consignment_settlement`）· `field_sets`（9）· `write_owners`（9）· `print_templates`（2）· `revision_policy`（2）· `shared_service`（2）· `line_source_policy`（2）· `milestones`（1）· `line_transitions`（1）· `base_table`/`base_object`（权限继承）· `aliases`（`org_member`）· `metrics`（`inventory_count_line`）· `security`（`org`）· `lifecycle`（`org_hierarchy`）
  - **实验遗留（建议清理或补消费者）**：上述 3 个死键
- **特别提示 `write_owners`（9 schema）**：结构 `{table, owner, entrypoints, readonly}`，是 §13.17 S1「写路径唯一真源」的**元数据表达**（`entrypoints` 就是允许的写入口白名单）。目前只有 9 个 schema 用（`assignment`/`employment`/`org`/`org_entity_version`/`org_hierarchy_node`/`org_member` 等），而 §13.15 O3 发现 47 个服务文件直接写 status ⇒ **能力闲置**：若把 `write_owners` 推广到「有 status 写的 BO」，O3 的「服务直写」就能由元数据声明判定，而不必靠 pytest 棘轮猜。

#### 13.19.5 三轮审视的交叉印证

| 本轮（M） | 前轮（O / S） | 关系 |
|---|---|---|
| 字段只读 6 种容器 | S2 写 4 种 | **本轮更正 S2**：+`state_field_policies`(69) +`field_freezes`(8) |
| 默认值 3 容器 + 服务兜底 | S3 写 2 种 | **本轮更正 S3**：+`defaults:`(9 schema) |
| `requires_state_machine` 自相矛盾 1 例 | O4 30 个无 transitions | 新增第 4 例（`engineering_change_line`） |
| `write_owners` 能力闲置 | S1 写路径多轨 / O3 服务直写 | 元数据已有能力未推广 |
| 守卫 2 容器 | — | 新发现（前两轮未覆盖） |

#### 13.19.6 建议动作（M-A..M-E，均未执行）

| 编号 | 动作 | 风险 | 说明 |
|---|---|---|---|
| M-A | `state_field_policies`（69）+ `field_freezes`（8）**冻结新增**，新增只允许 `field_policies`；老形态分批迁（按域） | 低 | 收敛方向已有（R2 已归一 + legacy 告警），只需加门禁禁止新增 |
| M-B | 明确 `guards` 与 `validation_guards` 分工（建议：`guards` = 具名可复用守卫；`validation_guards` = `guard_rule` 规则），并加 lint 报「同一 BO 两个容器并存」 | 低 | 不改行为，只定规范 |
| M-C | 删 3 个死键（`context_levels`/`filter_dependencies`/`conditional_required_examples`）或补消费者 | 低 | 均只出现在 1 个 schema |
| M-D | `engineering_change_line` 补 `states`/`transitions` 或删 `requires_state_machine` | 低 | 与 O4 同批 |
| M-E | 把 `write_owners` 推广到「有 status 写的 BO」，作为 O3 的元数据替代方案（`entrypoints` 白名单） | 中 | 与 O3 合并评估，二选一：pytest 棘轮（轻）vs `write_owners` 元数据（重但治本） |

#### 13.19.7 待决策（新增）

| 编号 | 决策 | 选项 |
|---|---|---|
| D-M1 | `state_field_policies`/`field_freezes` 如何收口 | (a) 冻结新增 + 分批迁到 `field_policies`（**推荐**）；(b) 保持双形态并存，仅加 lint 说明 |
| D-M2 | 守卫两容器如何处理 | (a) 明确分工 + lint 报并存（**推荐**）；(b) 合并为单一容器（需迁 123 条 `guard_rule`） |
| D-M3 | 3 个死键 | (a) 删除（**推荐**，均仅 1 个 schema）；(b) 保留并标注「平台预留」 |
| D-M4 | O3 用 pytest 棘轮还是 `write_owners` 元数据 | (a) 先用棘轮止损，再推广 `write_owners`；(b) 直接推广 `write_owners`；**(c) 棘轮 + 状态列写入口单轨化，不推广 `write_owners`（§13.20.1 评估后推荐，取代 (a)/(b)）** |

---

### 13.20 元数据模型驱动审视实现方案（2026-12-26，v1.12；D-M1/M2/M3 采纳 + D-M4 治本评估）

> 输入：§13.19 的 M-A..M-E 与 D-M1..D-M4。用户拍板（2026-12-26）：**D-M1 / D-M2 / D-M3 采纳推荐项**；**D-M4 先做治本评估再定路线**（13.20.1 即该评估）。本节全部为「方案待实施」，未改代码。

#### 13.20.1 D-M4 治本评估：`write_owners` 推广 vs 静态棘轮 vs 状态列写入口单轨化

**一、`write_owners` 现状（全库取证）**

| 面 | 实测 |
|---|---|
| 声明形态 | `[{table, owner, entrypoints, allowed_entrypoints, readonly, reason, fields, group}]`（`declaration_schema.py:307-309` KNOWN_KEYS；`readonly` 必须 bool，`:1488-1532`） |
| 加载 | `yaml_loader.py:4563` → `MetaObject.write_owners`（`models.py:1439 List[Dict]`） |
| 使用面 | **9 schema**：`assignment` / `employment` / `org` / `org_entity_version` / `org_hierarchy_node` / `org_member` / `org_role_assignment` / `org_unit` / `position_hierarchy_edge` |
| 消费方 | 全部是**静态契约**：① `org_relation_contract.py:163` / `:475-487`（canonical 对象必须声明 `entrypoints`，且 `projection_source.writer` ∈ entrypoints）；② `masterdata_target_contract.py:278/287/526-529`（`readonly` 由 `write_owners.readonly` 派生，不一致报 READONLY）；③ `declaration_consumers.py:257/270` 登记为元数据消费方 |
| **运行时强制** | **无**。全库 grep `entrypoints`：除 `declaration_schema` 键白名单、`org_relation_contract` 契约校验、mto 迁移/测试外，**没有任何写路径（`bo_framework` / `action_executor` / `datasource.execute` / 中间件）读 `write_owners`** |

结论：`write_owners` 目前 = 「声明 + lint 契约」，不是运行时门禁；把它当 O3 治本方案，前提是**先新建一套运行时 writer 身份机制**（当前平台没有「谁在写」的概念：服务直接 `ds.execute` / `ds.update`，只有 `apply_state` / `TransitionService` 是带语义的唯一写入口）。

**二、O3 存量面交叉取证（本轮新增）**

对 47 个含 `UPDATE <表> SET … status =` 字面量的文件（`meta/core|services|api`，排除 tests；其中 42 个不调用 `apply_state`、5 个调用），按表名与 schema 交叉（56 个 (文件,表) 命中）：

| 分类 | 命中数 | 明细 | 处置含义 |
|---|---:|---|---|
| **A. 目标 BO 已声明 `transitions`** | **16** | 业务 10：`org_hierarchy_service`(defs/versions) · `member_account_service` + `member_identity_service`(member_identities) · `external_worker_account_service`(users) · `org_party_mirror_service`(parties) · `purchase_order_guard_service`(demand_allocations) · `sales_quotation_actions` / `task_stage` / `customer_credit/release_service`(tasks)；工具/种子 6：`bo_completeness`(3 表) · `audit_retry_worker`(audit_logs) · `seed_declaration`(number_sequences) · `seed_generator`(type_definitions) | **O3 真正的存量面**：`apply_state` 可承接，逐域迁移或登记豁免 |
| **B. 只有 `states` 无 `transitions`** | 9 | `case_actions` · `global_assignments` · `timesheets` · `attendance_period_summaries` · `attendance_schedules` · `background_checks` · `gig_assignments` · `internal_opportunities`（9 文件各 1） | 属 O4 下游：先补 `transitions`（D-O5）才能迁 `apply_state`；当前调 `apply_state` 会被拒（`state_action.py:261-265`） |
| **C. 无 schema 对应表** | 5 | `schema_migrations` · `task_executions` · `attachment_links` · `hu_exceptions` 等系统/队列表 | 不属 BO 状态机范畴，写守卫按表名豁免 |

**三、附带发现：`TransitionService.apply` 仍是 fail-open**（`transition_service.py:78-95` `resolve()` 未声明时返回 None；`:116-126` 用调用方 `to_state` 放行）
- `apply_state` 已在 `state_action.py:261-265` 拒绝未声明 transitions 的对象 ⇒ **§13.16 修正 1 的落点是 `TransitionService.apply`，不是 `apply_state`**。
- 直调 `TransitionService(...).apply` 的生产调用点约 **20 处**（`handling_unit_service` ×9 · `inventory_adjustment_service` ×3 · `engineering_change_service` ×2 · `attribute_promotion_service` ×2 · `shared_service_catalog_service` · `shared_service_task_service` · `vendor_invoice_match/lifecycle` · `transport_execution_service` · `supplier_award_service` · `customer_consignment_service` · `consignment_consumption_service` · `case_remediation_task` · `document_lifecycle`）⇒ 去 fail-open 前必须逐个确认对象已声明 `transitions`（handling_unit / task / engineering_change / attribute_promotion / inventory_adjustment 等已声明）。

**四、三条路线对比**

| 路线 | 做法 | 改动面 | 风险 | 治本度 |
|---|---|---|---|---|
| A 静态棘轮（G-O3） | 扫 47 文件，按文件计数设上限（只降不升） | 1 测试 + baseline | 低 | 只止损：新增能被挡，运行时仍可绕过 |
| B 推广 `write_owners` | 47+ schema 补 `write_owners.entrypoints` + 新建运行时写入口校验 | schema 批量声明 + **新建 writer 身份机制** + 存量 16 处改 | 中高 | 名义治本，实为**第二真源**（`transitions` 管合法迁移、`write_owners` 管合法写手）；且 `entrypoints` 是「模块名」粒度，而合法写手是 `apply_state`（函数级），**语义错配** |
| **C 状态列写入口单轨化**（推荐） | ① `TransitionService.apply` 去 fail-open；② 在 `datasource.execute` 收口点加「状态列写入守卫」：命中 `UPDATE <表> SET <state_field>=` 且该表 BO 已声明 `transitions` 且**不在** `apply_state` / `TransitionService` 上下文内 → 抛 `E_STATUS_WRITE_BYPASS`（上下文用 `contextvars` 标记；豁免进 `meta/config/domain_tx_bo_governance.yaml` 的 `status_write.exemptions`，带 owner/reason/expires_on）；③ 存量 16 处按域迁 `apply_state` 或进豁免 | 1 守卫模块 + 2 处钩子（`transition_service` 设上下文、`datasource.execute` 校验）+ 16 处迁移 | 中（每次 `UPDATE` 多一次廉价判定；白名单要覆盖种子/迁移/队列/工具） | **是**：直接堵「绕过 `apply_state` 改状态」，与 O3 同语义；与 `transitions` 同一真源，不新增概念 |

**五、D-M4 结论（取代 §13.19.7 原选项表述）**
- 取 **「A + C」组合**，**不取 B**：`write_owners` 维持现状 9 schema（org/masterdata 契约用途），不推广到 status。
- 分期（并入 H 批）：
  - **M-E1**（H3 内）= G-O3 静态棘轮（止损，低风险）；
  - **M-E2** = `TransitionService.apply` 去 fail-open（补测试锁住；先核对 ~20 个直调点对象均有 `transitions`）；
  - **M-E3** = `datasource.execute` 状态列写守卫（运行时治本，带开关 `status_write.enabled` 默认 true）；
  - **M-E4** = 存量 16 处按域迁移/豁免（B 类 9 处依赖 O4 补 `transitions`，随 D-O5 批推进）。
- 验收：
  - M-E1：`python -m meta.tools.domain_tx_bo_gate --strict` 全绿 + 新棘轮测试（基线 47 文件 / 16 表，只降不升）；
  - M-E2：单测——构造无 `transitions` 对象调 `TransitionService.apply(to_state=...)` 必须抛 `E_TRANSITION_NOT_ALLOWED`；`apply_state` 行为不变（既有测试全绿）；
  - M-E3：单测——上下文外 `ds.execute("UPDATE members SET status='x' WHERE id=1")` 抛 `E_STATUS_WRITE_BYPASS`；`apply_state` 内正常；豁免表（`schema_migrations` / `task_executions` / `attachment_links` / `audit_logs` 等）放行；`--strict` 下过期豁免 = ERROR；
  - M-E4：每域迁移后 `status_write.exemptions` 条目减少；域测试全绿。
- 回滚：每期独立 commit；M-E2 若触发现有直调失败，用迁移期开关 `allow_undeclared_transitions`（带 expires_on，`--strict` 下过期即 ERROR）；M-E3 紧急可置 `status_write.enabled: false`。
- 风险：M-E3 需注意性能（仅在 SQL 首词为 `UPDATE` 且 `SET` 后含 `<state_field>` 时解析表名，表名→BO 映射做缓存）；不要误伤通用 CRUD（CRUD 更新不写 `status` 时不受影响；写 status 且该 BO 声明了 `transitions` 的，本来就该走 `apply_state`——若 CRUD 路径存在合法直写场景，须进豁免并写 reason）。

#### 13.20.2 M-A：`state_field_policies` / `field_freezes` 冻结新增 + 分批迁移（采纳 D-M1(a)）

- 现状与可行性：`field_policy_model.py` 已将 `state_field_policies`（`SOURCE_STATE_MATRIX`）与 `field_policies`（列表形态）**归一到同一 `NormalizedFieldPolicy`**（`:108-117` 读 `{state: {readonly/hidden/required}}`；`:249-253` 校验 `effect ∈ {hidden, readonly, required}`）⇒ 两种形态语义等价、迁移是 **schema 文本重写**，不改运行时内核。
- 实施：
  1. **冻结新增**：`lint_metamodel.py --field-policies` 新增判定——`state_field_policies` / `field_freezes` 出现在**不在基线**的 schema → ERROR。基线进 `meta/config/meta_model_baselines.yaml` 的 `meta_legacy_containers` 段（69 + 8 条，只减不增；因 `domain_tx_bo_baselines.yaml` 段名受 `domain_tx_bo_gate` 严格白名单校验，故独立成文件）。规则归属独立 lint（不塞进 DTBO 规则集，避免 `RULES` 常量扩面）。
  2. **迁移批次**（每批：schema 文本重写 → 等价性测试 → `lint_metamodel --field-policies` + `domain_tx_bo_gate --strict` + `test_state_field_policy_all.py`）：
     - 批 1（试点 1–2 个）：验证映射规则 `state_field_policies: {state: {readonly: [a,b], hidden: [c], required: [d]}}` → `field_policies: [{id, fields: [...], when: {state: [state]}, effect: readonly}]`（hidden/required 同理；`allow_override` 缺省）；
     - 批 2–4：按域（财务费控 → 销售/采购/库存 → HR/组织/其余），每批 ≤20 schema；
     - `field_freezes`（8 schema）：`{fields, when, effect, rule}` → `field_policies`（`id` 用原 `rule` 值保留可追溯）。
  3. **等价性测试**（新增 `meta/tests/declaration/test_field_policy_container_equivalence.py`）：对每个迁移对象取 `states × fields` 笛卡尔积，迁移前后 `FieldPolicyEngine` 求值结果必须完全一致；迁移完成的 schema 不得再出现旧容器键。
- 验收：`python -m meta.tools.lint_metamodel --field-policies`、`python d:/filework/test.py --file meta/tests/declaration/test_field_policy_consistency.py`、`--file meta/tests/service/state/test_state_field_policy_all.py`、`python -m meta.tools.domain_tx_bo_gate --strict`。
- 回滚：逐批 revert schema；冻结规则误伤则补基线条目（需审批字段）。
- 风险：低。注意 `state_field_policies` 的大写状态码（如 `SUBMITTED`）必须原样保留到 `when.state` 列表，不得改写大小写。

#### 13.20.3 M-B：守卫两容器分工 + lint 报并存（采纳 D-M2(a)）

- 规范（写入 `meta/schemas/README.md` / 声明规范）：`guards`（`{name, actions, params}`，89 schema / 167 条）= **具名可复用守卫**（跨对象复用、分发器按 `name` 执行）；`validation_guards`（`{type: guard_rule, ...}`，51 schema / 123 条）= **对象内校验规则**。新增守卫：跨对象复用 → `guards`；对象内一次性规则 → `validation_guards`。
- lint：`metadata_model_lint.py`（CLI `--json`，退出码 0/1）新增规则（L-M 系列下一号）：同一 BO 同时声明 `guards` 与 `validation_guards` → WARN 级报告（不阻断；清单作为后续评估输入，不自动迁移）。需要基线时进 `meta/config/model_health_baseline.json`（H2 工具产物）。
- 验收：`python -m meta.tools.metadata_model_lint --json` 退出码 0；`python d:/filework/test.py --file meta/tests/declaration/test_metadata_model_lint.py`。
- 回滚：revert；WARN 不影响退出码。
- 风险：低（纯规范 + 报告）。

#### 13.20.4 M-C：删 3 个死键（采纳 D-M3(a)）

- 目标键：`context_levels`（`hierarchies`）· `filter_dependencies`（`hierarchies`）· `conditional_required_examples`（`business_object`）。
- 改动：① 删除 schema 中 3 键；② 删除 `declaration_schema.py` KNOWN_KEYS 对应项（若有）；③ 检查 `lint_metamodel.py` / `platform_check.py` 是否引用；④ schema 变动后 `python -m meta.tools.rule_catalog --write` 重生 `rule_catalog.json`。
- 验收：`python -m meta.tools.domain_tx_bo_gate --strict`、`python -m meta.tools.metadata_gate --steps domain_tx_bo_gate`、`python d:/filework/test.py --file meta/tests/declaration/test_declaration_loader.py`。
- 回滚：revert commit。风险：低。

#### 13.20.5 M-D：`engineering_change_line` 处置（推荐：删 `requires_state_machine`）

- 事实：`engineering_change_line` 声明 `requires_state_machine: true` 但 0 态 0 迁移（`engineering_change` 6 态 5 迁移、`task` 11 态 24 迁移，均正常）。
- 处置：删 `engineering_change_line.yaml` 的 `requires_state_machine: true`（明细行对象状态由头对象 `engineering_change` 承载）；`state_machine_guard.py` 是消费者，删除后该对象不再被要求状态机。备选：补 `states`/`transitions`（成本高、业务语义不明，需域 owner）。
- 验收：`python d:/filework/test.py --file meta/tests/declaration/test_state_machine_contract.py`、`python -m meta.tools.domain_tx_bo_gate --strict`。
- 回滚：revert。风险：低。

#### 13.20.6 实施批次与交接（M 系列）

| 批 | 内容 | 主要文件 | 验收命令 | 回滚 | 风险 |
|---|---|---|---|---|---|
| **P1**（规范/清理） | M-C 删 3 死键 + M-D 删 `requires_state_machine` + M-B lint 规则 | 3 schema（`hierarchies` / `business_object` / `engineering_change_line`）+ `declaration_schema.py` + `metadata_model_lint.py` + 声明规范文档 | `domain_tx_bo_gate --strict`；`metadata_model_lint --json`；`test.py --file meta/tests/declaration/test_metadata_model_lint.py` | revert | 低 |
| **P2**（冻结 + 棘轮） | M-A 冻结新增（`state_field_policies`/`field_freezes` 基线 69+8）+ M-E1 G-O3 棘轮（47 文件 / 21 表命中对） | `lint_metamodel.py` + `meta/config/meta_model_baselines.yaml`（`meta_legacy_containers` + `status_write_ratchet`，实测 21 个 (文件\|表) 命中对）+ 新棘轮测试 `meta/tests/declaration/test_status_write_ratchet.py` | `lint_metamodel --field-policies`；`domain_tx_bo_gate --strict`；新棘轮测试 | revert | 低 |
| **P3**（去 fail-open） | M-E2 `TransitionService.apply` 未声明 transitions 即拒 + 测试；核对 ~20 个直调点对象 | `meta/core/transition_service.py` + 相关域测试 | `test.py --file meta/tests/unit/test_transition_engine.py`；`--file meta/tests/service/transition/test_transition_all.py`；`--file meta/tests/service/state/test_state_transition_all.py` | revert 或迁移期开关 `allow_undeclared_transitions`（带 expires_on） | 中 |
| **P4**（运行时守卫 + 迁移） | M-E3 `datasource.execute` 状态列写守卫 + `status_write.exemptions`；M-E4 存量 16 处按域迁 `apply_state` / 豁免 | 新 `meta/core/status_write_guard.py` + `meta/core/datasource.py` 钩子 + `meta/core/transition_service.py`（设上下文）+ `domain_tx_bo_governance.yaml` 新段（需同步 `_ALLOWED_CONFIG_KEYS`）+ 10 个业务文件 | 守卫单测；`domain_tx_bo_gate --strict`；受影响域测试 | 开关 `status_write.enabled: false`；revert | 中 |
| **P5**（容器迁移） | M-A 迁移 `state_field_policies`（69）+ `field_freezes`（8）→ `field_policies`（按域 4 批）+ 等价性测试 | 77 schema + 新测试 `test_field_policy_container_equivalence.py` | `lint_metamodel --field-policies`；`test_state_field_policy_all.py`；`test_field_policy_consistency.py`；`domain_tx_bo_gate --strict` | 逐批 revert | 低 |

依赖与顺序：P1 可立即做（无依赖）；P2 与 P1 并行；P3 先于 P4；P4 的 M-E4 对 B 类 9 处依赖 O4/D-O5 补 `transitions`；P5 独立可随时推进（建议 P1 后先做批 1 试点）。
与 H 批（§13.15.11）的关系：P2 的 G-O3 = H3 的 G-O3（同一测试，不重复建）；P1 的 M-B lint 建议并入 H2 `model_health_check` 输出；P4 的运行时守卫是 H 批之外的新增层（H 批只做静态检查）。

#### 13.20.7 实施状态（2026-12-27，v1.13）

| 批 | 状态 | commit | 实施偏差/说明 |
|---|---|---|---|
| P1 | 已实施 | `1ff8a7d6` | M-B 并存报告落在 `lint_metamodel --guard-containers`（`metadata_model_lint` 仅扫 org 域，不复用）；实测 9 个 schema WARN，不阻断 |
| P2 | 已实施 | `fa9c4a66` | 基线放独立文件 `meta/config/meta_model_baselines.yaml`（原计划写 `domain_tx_bo_baselines.yaml`，但其段名受 gate 白名单校验导致 exit 2）；记忆条目只保留文件名（诚实：后续不再自由增补） |
| P3 | 已实施 | `39f5ddc5` | 引入治理白名单 `state_machine.allow_undeclared_transitions`（当前仅 `attribute_promotion`，无 YAML schema，`expires_on` 2027-06-30），避免直接去 fail-open 破坏该服务 |
| P4 | 已实施 | `ae0aff3e` | 首个运行模式为 `warn`（观察期），15 张表豁免登记 `status_write.exemptions`；hook 落在 3 个 SQL 适配器 `execute` 入口，`TransitionService.apply` 用 contextvar 包裹唯一 UPDATE |
| P5 | **已实施（批 1 试点 + 批 2 全量完成，v1.14）** | 批 1 随 v1.13；批 2 见 v1.14 | 迁移工具 `meta/tools/migrate_field_policy_containers.py` + 等价性测试 `meta/tests/declaration/test_field_policy_container_equivalence.py`；试点 `contract_template` / `contract_template_version`（4 条 inline 条目，旧 `id` 保留为 inline id 保持规则 slug 稳定）；批 2 剩余 67 个 schema 一次迁移完成，`meta_legacy_containers.state_field_policies` 基线清空（69→0） |

P5 关键发现与剩余工作：
- `field_policy_model.normalize_field_policies` 的 dict 路径未把列表形态 `when.state` 并入 `state_keys`（仅 MetaObject 路径并入），与 `FieldPolicyEngine._state_policy` 的兜底判定相关 → 本批已补齐 dict 路径合并（`field_policy_model.py`），等价性测试断言 `state_keys` 不收缩。
- `field_freezes`（8 个 schema）**暂不迁移**：`gen_state_field_matrix._state_policies_from_model` 依赖 `source_mechanism == SOURCE_FIELD_FREEZES` 跳过冻结条目，迁入 `field_policies` 会把冻结项投影进状态矩阵 ⇒ 语义不等价；需先决定冻结条目的独立机制标识（或保留旧容器并标注长期例外）后再迁。
- 剩余 67 个 `state_field_policies`：工具已支持整批（`--all --write`），等价性测试对全部剩余 schema 逐条验证（当前 PASS）；迁移每批后需：从基线移除对应文件 → `python -m meta.tools.rule_catalog --write` → 跑 `lint_metamodel --field-policies`、`test_state_field_policy_all.py`、`test_field_policy_consistency.py`、`test_field_policy_engine_parity.py`、`domain_tx_bo_gate --strict`。
- `lint_field_policies` 旧容器冻结校验只在仓库真实 `meta/schemas` 目录生效（测试 monkeypatch 的临时目录不套用基线）。

#### 13.20.7 完成态补充（2026-12-27，v1.14）

**批 2 全量迁移（剩余 67 个 `state_field_policies`）**：
- 迁移前普查（只读脚本）：67 个文件中 0 个已有 `field_policies` 键（无合并冲突）、全部状态条目均带旧 `id` 且为单 effect、状态/字段引用全部合法 ⇒ 迁移工具无需扩展（`--all --write` 一次完成，67 MIGRATED / 0 SKIP），旧 `id` 全部保留为 inline `id`（规则 slug 稳定）。
- `meta_legacy_containers.state_field_policies` 基线清空为 `[]`；等价性测试改为「收口守卫」：基线为空 + 全量扫描无任何 schema 残留 `state_field_policies`，并保留 `convert_state_field_policies` 夹具级投影等价测试。
- `meta/tools/rule_test_matrix.py` 的 `_state_field_policy_cases` / `state_field_policy_states` 改走归一模型 `normalize_field_policies`（原先只读 `state_field_policies` 原始 dict，迁移后会丢用例）；重生成 `rule_test_matrix.json` + `test_rule_matrix_top_domains.py`（digest `e61c9f8704d6`）、`rule_catalog.json`（total=2022，digest `3c40a30f75f5`）、`rule_execution_matrix.json`（total=2022）；`gen_state_field_matrix --check` 一致（version `1d8ae4533322`，投影零变化）。

**`field_freezes` 裁定：不迁移，永久保留为独立机制**
- 调研结论：`field_freezes`（8 个 schema）与 `field_policies` 不是同一语义的两个容器，而是两种机制：
  1. **语义不同**：`field_policies` 是存在感知策略（字段出现在请求里即按状态/角色判 hidden/readonly/required，进 `FieldPolicyEngine` 与状态矩阵投影）；`field_freezes` 是变更感知冻结（仅当字段值实际变化才拒绝），并由 `field_freeze` 注入 `rule` 错误码，另有 `freeze_all_except` 白名单语义。
  2. **消费方不同**：`gen_state_field_matrix._state_policies_from_model` 依赖 `source_mechanism == SOURCE_FIELD_FREEZES` 跳过冻结条目（否则冻结项会投影进状态矩阵）；`field_freeze.policies_for` 按 `source_mechanism` / `rule` 单独取用；`domain_tx_bo_gate` DTBO-10 机制冲突名与治理 `overrides.allow: [field_freezes]` 也以机制名为口径。合并进 `field_policies` 需在每个消费方重新引入判别键，等于把同一件事换个容器再做一遍，纯成本无收益。
  3. **语法已统一**：`field_freezes` 本身就是列表形态，走同一个 `parse_inline_field_policies` / `normalize_field_policies` 解析归一（`source_mechanism=SOURCE_FIELD_FREEZES`），不存在「双语法/双解析器」债。
- 落地动作：从 `meta_legacy_containers` 移除 `field_freezes` 冻结基线，`lint_metamodel` 不再对其报「旧容器已冻结」（新 schema 允许使用该机制）；`state_field_policies` 冻结保留且基线为空（防回流）。
- 验证：`lint_metamodel --field-policies` 仍仅 6 条既有 violation（4 条 `expense_*` `when.state: all` 未声明状态 + 2 条未覆盖事实单据）；`domain_tx_bo_gate --strict` PASS；`field_policy_consistency`(10)/`field_policy_engine_parity`(123)/`field_freeze`(22)/`state_field_policy_all`(18P+16S)/`field_policy_role`(14)/`field_policy_single_source`(5)/`rule_test_matrix_guards`(4)/`rule_execution_guards`(7)/`rule_governance_guards`(7)/`rule_catalog_governance`(9)/`rule_data_config_guards`(7)/`domain_rule_id_guards`(12)/`meta_impact_service`(9)/`rule_m10b0_field_policy_contract`(5) 全绿。




