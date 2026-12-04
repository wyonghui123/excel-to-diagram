# Spec: 规则模型适用范围与分域契约（Rule Model Scope）

> 版本：v1.5（RF 异常处置登记）｜ 状态：评审中
> 日期：2026-12-04
> v1.1 修订：TBD-1 决议为**租户级**——条款规则落 `contract_clause_rules`（tenant_id=0 平台种子 + N 租户覆盖，按 `rule_key` 合并、租户优先）；新增 §9.6 单一事实审视、§9.7 元数据模型规范审视、§9.8 细化实施步骤；FR-009 调整为「零新增引擎/rule_type，允许一张租户级规则表」。
> v1.2 修订：M1 已落地——`meta/schemas/contract_clause_rule.yaml`、`v446__contract_clause_rules.py`（建表+索引+种子导入）、`RULE_TARGETS.contract_clause_rule`、`validate` 条款分支、种子幂等导入测试；TBD-7/TBD-9 随实现决议；索引口径按生成器实际修正（tenant_id 走平台自动索引）。
> v1.3 修订：M2 已落地——`meta/core/contract_clause_rule_engine.py`（租户合并/过滤/谓词匹配/explain 纯逻辑）、`meta/services/contract_clause_rule_service.py`（LRU 缓存 + 默认数据源 facade）、`rule_scenarios` 注册 `contract_clause`（instrumented/configurable/publishable，stage=`publish_gate`）、trace handler `contract_clause`、`strategic_contract_clause_triggers` 运行期改读 DB；规则中心只读 adapter 顺延至 M3，`list_rules.sources` 暂如实标记 `not_instrumented`。
> v1.4 修订：M3 已落地——TBD-6 决议新增 `contract_versions.rule_snapshot` JSON 列（`meta/migrations/v447`）；发布门禁写规则快照并返回 `required_clause_codes`；规则中心只读 adapter 注册 `contract_clause`（列表/详情，explain/simulate 复用 trace 场景与 `rule_simulate_service`）。
> v1.5 修订：登记 RF 异常处置规则族 `task_exception`（载体为 `EXCEPTION_MATRIX` 代码常量，仅登记不改代码、不入注册表/不求值；无命中 block）；对应 RF 规格 §1.8 与执行方案 T24。
> 关联：[规则模型 Spec](./spec-rule-model-2026-11-10.md)（M1–M8）、[规则场景注册表](../../meta/core/rule_scenarios.py)、[规则族治理研究](./research-process-entry-rules-2026-11-22.md#L201-L210)
> 触发：近一周（2026-11-25 ~ 12-03）新增返利 P2、战略合同 P2 条款触发、CPQ 参考规范、电子签署、财务 Phase0 后，需要回答「哪些域进规则模型、哪些只做规则载体、哪些不做」。

---

## 1. 背景与目标

### 1.1 背景

平台已有规则模型 M1–M8：统一谓词 AST、typed 判定、`rule_type × action` 封闭矩阵、命中策略、`holds`、explain/试算。规则场景注册表当前登记 9 个场景：

`default / control_parameter / line_type / approval / state_transition / doc_flow / sourcing / notification / integration_route`

近一周新增的开发内容中，规则相关能力分散出现：

| 开发内容 | 证据 | 现状 |
|---|---|---|
| 返利 P2 | `50512ef7`（审批矩阵/折算时点/含税口径/兑现形态）、`7beab623`（合同资格条件下推）、`8a1dde9a`（日历过账/AP 兑现） | 规则落在返利协议对象，未接规则中心 |
| 战略合同 P2 条款触发 | [strategic_contract_clause_triggers.py](../../meta/services/strategic_contract_clause_triggers.py)、[clause_triggers.yaml](../../meta/seeds/strategic_contract_clause_triggers.yaml) | **自建第 7 套规则族**（YAML + 7 个比较符） |
| CPQ 参考规范 | [spec-cpq-reference-2026-12-01.md](./spec-cpq-reference-2026-12-01.md) | 仅研究：Product Rules 四类 + Price Rules |
| 电子签署 | `spec-platform-e-signature-2026-12-03.md`、`e58e244d`（profile/targets） | 场景 profile，无规则模型 |
| 财务 Phase0 | `spec-finance-phase0-2026-12-03.md` | 仅边界，会计/税确定规则未落地 |

问题不是「缺规则引擎」，而是**判定语义、计算语义、路由语义混在一起**：如果每个域都按自己的形状再加一套规则族，规则中心将无法解释、无法试算、无法审计。

### 1.2 业务目标

- 用一页矩阵回答：每个域的规则**真源在哪、谁求值、命中怎么排、无命中怎么办**。
- 阻止出现第 7、第 8 套不可见规则族；已出现的合同条款触发收敛进规则模型。
- 明确返利/CPQ 这类「计算/选择」语义**不强行套用处置矩阵**。

### 1.3 涉众目标

- 建模者：一条规则 = 条件 + 判定 + 动作 + 治理，可在规则中心看到 explain。
- 领域开发：知道自己的规则该落在域对象还是规则场景，不再每次重新论证。
- 测试/运维：可用统一 simulate 做发布前回归，规则变更可追溯。

---

## 2. 需求类型概览

| 类型 | 适用 | 证据 |
|---|---|---|
| Business | 是 | 近一周多点规则化开发，规则族扩散风险 |
| User/Stakeholder | 是 | 建模者/领域开发/测试对统一 explain 的需求 |
| Solution | 是 | 「判定类进场景、计算类留域对象、规则中心只读接入」三分法 |
| Functional | 是 | FR-001 ~ FR-009 |
| Nonfunctional | 是 | 求值确定性、加载期失败、零新增表 |
| External Interface | 是 | rule_center explain/simulate、YAML 形状 |
| Transition | 是 | 合同条款触发从自建比较器迁移 |

---

## 3. 功能需求

### FR-001: 规则族分类与登记矩阵

- **描述**：所有规则必须先归类为 `disposition`（判定→处置）、`computation`（计算/选择）、`routing`（路由）三类；只有 `disposition` 与 `routing` 进规则场景注册表，`computation` 留在域对象，规则中心只做只读接入。
- **验收标准**：
  - 新增一页矩阵（§9.3.1），每行声明：载体/真源、作用域因子、排序/命中策略、无命中语义、处置动作、是否快照、是否 trace、本期动作。
  - 新增域未登记矩阵即视为不合规，评审不通过。
- **优先级**：Must
- **来源**：`research-process-entry-rules` §5 治理建议；本次近一周开发复核

### FR-002: 战略合同条款触发收敛进规则模型

- **描述**：`strategic_contract_clause_triggers` 的 `when` 条件必须表达为统一谓词 AST，由统一求值器执行；场景登记为 `contract_clause`，`rule_type=constraint`、`disposition=block`（缺强制条款即阻断发布）。
- **验收标准**：
  - YAML 形状保持兼容：`{id, when:{field, op, value}, required_clause_codes:[...]}`；`op ∈ >= > <= < == != in`。
  - 字段缺失或 `None` 不触发；非法规则跳过并 warning；配置缺失降级为空，不阻断发布。
  - 命中编码与 `contract_type.required_clause_codes` 取并集后由发布门禁统一校验。
  - explain 能输出：命中规则 id、字段、期望值、实际值、`required_clause_codes`。
  - 规则版本/生效期/优先级进入治理字段；发布时按合同版本快照。
  - **租户级**：平台规则（`tenant_id=0`）与租户规则（`tenant_id=N`）按 `rule_key` 合并，同键租户行覆盖平台行，租户可新增或 `enabled=false` 禁用；无租户行时继承平台规则。
  - **运行期只读 DB**：`active` 行是唯一运行期真源；YAML 仅作为平台种子（tenant 0）由生成器导入，不再在求值路径读取。
- **优先级**：Must
- **来源**：`spec-strategic-contract` §8.10；`meta/services/strategic_contract_clause_triggers.py`

### FR-003: 签署条件路由按 trigger/route 接入（按需）

- **描述**：签署场景 profile 保持不变；仅当出现「按金额/合同类型/组织动态加签或改路由」时，登记 `signature_routing` 场景，`rule_type=trigger`、`disposition=route`，默认无命中走单签署人。
- **验收标准**：
  - 无命中语义为「按 profile 默认路由」，不得默认放行到无签署人。
  - 路由结果写入 `signature_request` 快照，事后规则变更不影响在途请求。
- **优先级**：Could（触发条件出现前不实现）
- **来源**：`spec-platform-e-signature-2026-12-03.md`；DocuSign conditional routing

### FR-004: 返利保持域对象为真源，规则中心只读接入

- **描述**：返利资格条件、阶梯/累计计算、审批矩阵、折算时点、含税口径、兑现形态由返利协议/政策对象承载，**不新增 rule_type、不新增规则表**；规则中心以只读 adapter 暴露候选规则、命中解释与试算。
- **验收标准**：
  - `rule_scenarios.READ_ONLY_SOURCES` 登记 `rebate`（有统一读取入口，不参与 trace 求值）；或登记为不参与求值的来源。
  - explain 能回答「为什么这笔交易命中/不命中该返利政策」，但金额计算仍由返利域服务完成。
  - 不改变现有返利协议表结构。
- **优先级**：Must
- **来源**：`research-rebate-landscape-2026-12-02.md`（头部产品均以协议/政策为规则载体）

### FR-005: CPQ 规则只做映射，不落地

- **描述**：记录 CPQ 规则到平台语义的映射，作为后续商品域实施的参考；本期不新增场景、不写代码。
- **验收标准**：
  - 映射表：`Validation → validation/block`、`Alert → validation/warn_ack`、`Selection/Filter → 配置引擎（非处置，不入规则模型）`、`Price Rule → computation（价格域计算，不入处置矩阵）`。
  - SAP 约束式配置（constraint/selection condition）标注为「配置引擎」而非规则场景。
- **优先级**：Could
- **来源**：`spec-cpq-reference-2026-12-01.md`；Salesforce CPQ Product Rules

### FR-006: 财务确定规则暂不纳入

- **描述**：会计科目确定、税码确定、期间关账属于 `determination` 语义，与 `control_parameter` 同族但因子不同；本期只登记为未来候选，不实现、不新增场景。
- **验收标准**：
  - 在矩阵中标注「P4 之后再评估」。
  - 若后续落地，必须复用 `control_parameter` 的 `best` 命中语义，禁止另造求值器。
- **优先级**：Could
- **来源**：`spec-finance-phase0-2026-12-03.md`

### FR-007: 无命中语义必须显式

- **描述**：每个登记规则族必须声明无命中行为，只允许 `allow`（放行/不返利）、`block`（阻断）、`warn`（告警）三选一；禁止默认放行且不留痕。
- **验收标准**：
  - 矩阵「无命中语义」列必填。
  - explain 输出 `no_hit_policy` 与最终动作。
- **优先级**：Must
- **来源**：`research-process-entry-rules` §5 第 6 条

### FR-008: 规则快照与 explain

- **描述**：凡「进入时选择」的规则（合同条款触发、签署路由、返利政策），必须在单据/请求上快照命中的规则 id 与版本；运行期不再回查配置。
- **验收标准**：
  - 合同版本快照包含触发规则 id 与 `required_clause_codes`；签署请求快照包含路由规则 id；返利结算单据快照政策版本。
  - 统一 explain/simulate 可复现快照时点的判定。
- **优先级**：Must
- **来源**：`spec-rule-model` FR-008；头部产品 playbook/政策版本实践

### FR-009: 零新增引擎/rule_type（允许一张租户级规则表）

- **描述**：不新增 `rule_type`、不引入 BPMN/DMN 引擎、不建通用规则表；因租户级覆盖需要，**允许且仅允许**新增一张域级租户表 `contract_clause_rules`，其余场景仍在 `rule_scenarios.py` 追加声明与 adapter。
- **验收标准**：
  - 新增表仅 `contract_clause_rules` 一张，字段与索引按 §9.3.2；其他域零新增表/列。
  - `rule_type` 枚举与动作词表不变。
  - `meta/tests/test_layering_contract.py` 全绿，`core_services_import_lines` 不回涨。
- **优先级**：Must
- **来源**：项目分层与 SSOT 约束；TBD-1 租户级决议

---

## 4. 非功能需求

### NFR-001: 求值确定性

- **描述**：同一输入快照 + 同一规则版本，求值结果、explain 顺序必须完全一致。
- **度量**：同输入重复 100 次，explain 的规则 id 序列与动作序列 100% 一致。
- **优先级**：Must

### NFR-002: 配置期失败优于运行期失败

- **描述**：非法 `op`、空条件、引用不存在字段、非法 `rule_type × action` 必须在加载期或保存期报错。
- **度量**：构造 10 条非法规则，100% 在加载期被拒并带 `rule_key`。
- **优先级**：Must

### NFR-003: 可观测性

- **描述**：规则命中/未命中/跳过均可在 trace 与审计中定位到 `rule_key`、场景、版本。
- **度量**：一次合同发布可导出完整 explain 链，含无命中原因。
- **优先级**：Should

---

## 5. 外部接口需求

### IF-001: 规则中心 explain / simulate

- **类型**：API
- **入口**：现有 `rule_center_view.yaml` 的 `simulate(config_modes)` / `trace(scenarios)`
- **请求/响应**：沿用 `explain[]` 结构；`contract_clause` 场景额外输出 `required_clause_codes`、`matched_rule_id`、`source_layer`、`overridden`。
- **错误处理**：运行期无配置 → 空集 + warning（无命中 allow）；非法规则在保存/发布期拒绝。
- **来源**：`spec-rule-model` §5

### IF-002: 条款规则配置与种子

- **类型**：配置 API + 种子文件
- **入口**：规则配置 API（`target=contract_clause_rule`）；种子 `meta/seeds/strategic_contract_clause_triggers.yaml`
- **形状**：种子 `{version, rules:[{id, when:{field, op, value}, required_clause_codes:[...]}]}`；`id` 映射为 `rule_key`；运行期只读 DB `active` 行。
- **错误处理**：种子非法 → 导入失败并报错（配置期）；非法 API 载荷 → 400 + `rule_key`；单条运行期规则异常 → 跳过并 warning。
- **来源**：`spec-strategic-contract` §8.10；§9.3.2

---

## 6. 过渡需求

### TR-001: 条款触发迁移

- **描述**：从自建 YAML 运行时比较器迁移到「DB 规则 + 统一谓词求值」；对外函数 `load_rules / evaluate / triggered_clause_codes` 保持不变。
- **策略**：
  1. 建 `contract_clause_rules` 表，YAML 作为 tenant 0 种子导入（幂等）。
  2. 登记场景 + 解析服务，双跑对账旧/新结果（平台规则集）。
  3. 对账一致后切换门禁与快照，删除运行期 YAML 读取；保留旧比较器一个版本做回退。
- **回滚**：规则行置 `status='inactive'` 即停用；代码按开关切回旧比较器；迁移头注释提供 DROP 表/索引的回滚说明（平台迁移无 down 约定）。
- **来源**：FR-002

### TR-002: 规则族矩阵生效

- **描述**：矩阵落地后，新增域评审必须引用矩阵行；未登记不得进入开发。
- **策略**：先作为文档约束，后续可加 lint（检查 `rule_scenarios.SCENARIOS` 与矩阵行一致）。
- **回滚**：纯文档约束，可直接撤销。
- **来源**：FR-001

---

## 7. 约束与假设

### 7.1 技术约束

- 规则场景唯一真源：`meta/core/rule_scenarios.py`；下游只能 import，不得另写清单。
- `rule_type` 封闭枚举：`validation / constraint / computation / state_transition / permission / trigger / derivation / default`。
- 动作封闭枚举：`block / warn_ack / hold / route / notify / default / lock`。
- 分层：不得新增 `meta/core → meta.services` 导入；适配器放 `meta/services`，经 wiring/hook 注入。

### 7.2 业务约束

- 不为了「统一」而重写已生效的返利计算；返利金额口径不变。
- 合同条款触发的发布门禁语义不变：缺强制条款即阻断。
- 电子签署本期只做 profile，不引入路由引擎。

### 7.3 假设

- 返利协议对象已能表达资格条件与阶梯（已实现 P2 部分）。来源：代码/提交，已验证。
- 合同条款触发当前只读合同头字段。来源：`clause_triggers.py` docstring，已验证。
- CPQ 本期无实施计划。来源：`spec-cpq-reference` 状态 DRAFT，已验证。

---

## 8. 优先级与里程碑

| ID | 需求 | 优先级 | 理由 |
|---|---|---|---|
| FR-001 | 规则族登记矩阵 | Must | 防止规则族扩散，成本最低 |
| FR-002 | 条款触发收敛 | Must | 已出现第 7 套规则族 |
| FR-004 | 返利只读接入 | Must | 近一周最大规则域，但不应改载体 |
| FR-007 | 无命中语义 | Must | 治理底线 |
| FR-008 | 快照与 explain | Must | 可审计/可复现 |
| FR-009 | 零新增引擎 | Must | 架构约束 |
| FR-003 | 签署路由 | Could | 触发条件未出现 |
| FR-005 | CPQ 映射 | Could | 仅参考 |
| FR-006 | 财务确定 | Could | 未落地 |

- 里程碑 M1：FR-001 + FR-002（矩阵 + `contract_clause_rules` 表/种子/发布目标 + 条款触发收敛），含 parity 与租户隔离测试。
- 里程碑 M2：FR-004 + FR-007 + FR-008（返利只读 adapter、无命中口径、快照）。
- 里程碑 M3：FR-003（签署路由，按需）。
- 不做：FR-005 落地、FR-006 落地。

---

## 9. 变更/设计方案（RFC）

### 9.1 现状分析

- 规则场景注册表 9 个场景，覆盖审批/校验/状态/参数/来源/通知/集成，均为 `disposition` 或 `routing`。
- 合同条款触发自建 YAML + 7 个比较符，未登记场景、未接 explain、无版本治理。
- 返利域的资格/阶梯是计算输入，不是处置动作，当前无规则中心接入。
- CPQ/财务仅文档。

**问题**：同一「条件→结果」写法出现多套；合同条款规则的命中无法在规则中心解释；返利规则对建模者不可见。

### 9.2 目标状态

- 新增场景 `contract_clause`（constraint/block）；`signature_routing` 预留（trigger/route）。
- 返利登记为只读来源 `rebate`，只做 explain/trace，不求值。
- 一页矩阵成为规则族登记唯一入口。
- 零新增引擎/rule_type；仅新增一张租户级规则表 `contract_clause_rules`。

### 9.3 详细设计

#### 9.3.1 规则族命中口径矩阵（唯一真源）

| 规则族/场景 | 载体（真源） | 作用域因子 | 排序/命中 | 无命中语义 | 处置动作 | 快照 | trace | 本期 |
|---|---|---|---|---|---|---|---|---|
| default | BO YAML | 对象 | first | allow | default | 否 | 是 | 既有 |
| control_parameter | 控制参数 | org/doc_type/line_type/item_group | best | allow | default/block | 是 | 是 | 既有 |
| line_type | 行类型 | doc_type/item_group | best | allow | default | 是 | 是 | 既有 |
| approval | 审批策略 | 单据/组织 | first | 免审批 | route/hold | 是 | 是 | 既有 |
| state_transition | BO YAML | 对象/状态 | all | block | block | 否 | 是 | 既有 |
| doc_flow | BO YAML | 单据链 | all | allow | block | 否 | 是 | 既有 |
| sourcing | 供应来源 | org/item/usage/date | first | 无来源 | block/warn | 是 | 是 | 既有 |
| notification | BO YAML trigger | 对象/事件/org | all | 不通知 | notify | 否 | 是 | 既有 |
| integration_route | 集成配置 | 事件/对象/连接 | all | 不发送 | notify | 否 | 是 | 既有 |
| **contract_clause** | `contract_clause_rules`（tenant 0 平台 + N 租户） | contract_type/合同头字段 | all（并集） | allow | block（发布门禁） | 是 | 是 | **本期新增** |
| **signature_routing** | 签署 profile | 单据类型/金额/org | first | profile 默认 | route | 是 | 是 | 预留 |
| **rebate**（只读） | 返利协议/政策 | org/customer/item_group/period | 域内自定 | 不返利 | 域内计算 | 是 | 只读 | 本期接入 |
| **cpq_rules**（只读） | 商品配置 | item/属性/价目表 | 域内自定 | 不配置 | 域内计算 | 是 | 否 | 仅映射 |
| **finance_determination** | 科目/税配置 | org/doc_type/item | best | block/warn | 域内确定 | 是 | 否 | P4 评估 |
| **task_exception**（RF，未入注册表） | `work_execution_service.EXCEPTION_MATRIX`（代码常量） | 无（全局） | 精确 `exception_type` | block | 允许的处置集合 | 否 | 否 | 仅登记（T24）；配置化后再补快照/trace |

#### 9.3.2 数据模型：`contract_clause_rules`（本期唯一新表）

新增 BO YAML `meta/schemas/contract_clause_rule.yaml`，表 `contract_clause_rules`：

| 字段 | 类型 | 约束/说明 |
|---|---|---|
| `id` | integer | 主键 |
| `tenant_id` | integer | 租户列，由 tenancy 自动注入；`0`=平台种子，`N`=租户覆盖；**YAML 不手写** |
| `rule_key` | text | 自然键；同一 `(tenant_id, rule_key)` 内稳定，**不可改名** |
| `contract_type_id` | integer | 可空；空=适用所有合同类型；引用 `contract_types` |
| `when_json` | text(JSON) | 条件表达式，加载/保存期编译为谓词 AST |
| `required_clause_codes_json` | text(JSON) | 命中后要求的条款编码数组 |
| `priority` | integer | 默认 100，越小越先 |
| `enabled` | boolean | 默认 true；租户可置 false 显式禁用平台规则 |
| `status` | enum | `draft / active / inactive`，发布流唯一状态位 |
| `version` | text | 规则集版本（YAML 头 / 发布批次） |
| `effective_from` / `effective_to` | date | 可空；运行期按发布日过滤 |
| `description` | text | 可空 |
| `created_at/updated_at/created_by/updated_by` | — | 平台通用审计列 |

索引：

- 唯一部分索引 `uq_contract_clause_rule_active (tenant_id, rule_key) WHERE status='active'`：同层同键只有一条生效版；历史版本保留供回滚。
- 普通索引 `(contract_type_id, enabled, status)`：覆盖运行期取数。
- `tenant_id` 单列索引由平台租户表规则自动生成（`idx_contract_clause_rules_tenant`），YAML 不重复声明。

`status` 不建独立状态机表；发布流沿用 `draft → active → inactive`，每次 save/publish/rollback 写 `audit_logs`（`object_type='rule_config'`，`object_id='contract_clause_rule:<rule_key>'`）。

#### 9.3.3 租户合并与解析（唯一合并入口）

新增 `meta/services/contract_clause_rule_service.py`，唯一对外入口：

```python
effective_rules(tenant_id: int, contract_type_id: int | None,
                on_date: date, ds=None) -> list[EffectiveClauseRule]
```

合并算法（固定顺序，禁止在别处复制）：

1. 读取 `status='active' AND tenant_id IN (0, :current)` 的行（平台层用 `tenancy.PLATFORM_TENANT_ID=0`，**不复制** `control_parameter_service` 的 `IN (?, 1)` 历史口径）。
2. 按 `rule_key` 合并：租户行覆盖平台行；租户行 `enabled=false` 表示显式禁用；租户新增 `rule_key` 直接加入。
3. 过滤 `contract_type_id IN (NULL, :given)`、`effective_from/to` 覆盖 `on_date`、`enabled=true`。
4. 按 `priority ASC, rule_key ASC` 排序。
5. 每条输出 `source_layer = platform|tenant`、`overridden = bool`、`version`，供 explain 与快照。

缓存：按 `(tenant_id, contract_type_id, on_date)` 请求级缓存；发布/回滚后 bump 规则集版本使缓存失效。禁止跨租户共享缓存键。

#### 9.3.4 `contract_clause` 场景声明与求值

```python
ScenarioSpec(
    scenario='contract_clause', source='contract_clause',
    semantic_class='constraint', semantic_type='declaration',
    legacy_rule_type='constraint', trace_policy='all',
    factor_keys=('contract_type_id', 'contract_amount', 'currency', 'org_id'),
    instrumented=True, configurable=True, publishable=True,
    stage='publish_gate', handler='contract_clause',
    selection_hit_policy='all', global_projection=False,
)
```

- `SOURCE_ORDER` 追加 `'contract_clause'`；`configurable/publishable=True` 由规则配置发布流提供编辑/发布/回滚。
- `when_json` 在保存期编译：`op` 仅允许 `>= > <= < == != in`；未知算子、引用不存在字段、空条件 → 拒绝保存（错误码 `RULE_ACTION_INVALID` / 新增 `CONTRACT_CLAUSE_RULE_INVALID`，附 `rule_key`）。
- 求值流：

```
合同发布
  → 取 contract 快照 + contract_type
  → contract_clause_rule_service.effective_rules(tenant, type, today)
  → 逐条求值（字段缺失或 None 不命中）
  → explain[]（rule_key/source_layer/field/op/expected/actual/passed/overridden）
  → required = contract_type.required_clause_codes ∪ 命中规则 required_clause_codes
  → 版本条款集合 ⊇ required ? 放行 : block
  → 快照命中 rule_key + version + required 到 contract_version
```

- 规则快照落点：**TBD-6 已决议**新增 `contract_versions.rule_snapshot` JSON 列（现有字段无可承载位）。
- 无命中：`allow`（不追加强制条款），但 explain 必须输出 `no_hit_policy='allow'`。

#### 9.3.5 返利只读 adapter

- `READ_ONLY_SOURCES` 追加 `'rebate'`；`SOURCE_CARRIERS` 不登记（不参与求值）。
- adapter 输出：政策版本、适用组织/客户/商品组/期间、阶梯定义、资格条件文本化解释。
- 不改变返利计算；只读接口失败不影响结算。

### 9.4 方案对比

| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| A 维持现状（各域自建） | 改动最小 | 规则族继续扩散，不可解释 | 否决 |
| B 引入通用规则引擎（DMN/BPMN） | 统一 | 重、与现有元数据模型重复，违背零新增引擎 | 否决 |
| C 场景注册 + 域对象真源 + 只读接入 | 复用 M1–M8，成本低，可解释 | 需要一次性治理矩阵 | **采用** |

### 9.5 实施顺序、风险与回滚

- **顺序**：见 §9.8（M1 表与种子 → M2 解析与场景 → M3 门禁/快照 → M4 清理）。
- **风险与缓解**：
  - 租户合并语义出错 → `effective_rules` 单点实现 + 表驱动单测（平台/租户/禁用/新增/过期 5 类）。
  - 双读导致「存 A 求 B」→ 运行期只读 DB；YAML 仅 seed，CI 加检查禁止求值路径 import YAML。
  - 发布流与草稿混用 → 运行期只读 `active`，草稿永不参与解析。
  - 规则快照遗漏 → 发布门禁强制写快照，缺失即失败。
  - 规则族矩阵漂移 → 后续 lint 比对 `SCENARIOS` 与矩阵。
- **回滚**：
  - 代码回滚：保留旧 `strategic_contract_clause_triggers` 比较器一个版本，按开关切回。
  - 数据回滚：表保留，`status='inactive'` 即停用；迁移提供 down。
  - 租户影响：租户行可整体禁用，自动回落到平台规则。

### 9.6 单一事实（SSOT）审视

判定口径：**同一事实只允许一个可写真源、一个解析入口、一个快照落点**；「多处读取」可以，「多处各自合并/各自求值」不可以。

| # | 事实 | 唯一真源 | 只读投影/入口 | 禁止 |
|---|---|---|---|---|
| R1 | 条款触发规则 | `contract_clause_rules` 的 `active` 行（tenant 0 + N） | 规则中心列表、explain | YAML 与 DB 双读；运行期读 YAML |
| R2 | 平台/租户合并 | `contract_clause_rule_service.effective_rules` | 发布门禁、explain、simulate 共用 | 各服务各写一套合并 |
| R3 | 规则身份 | `rule_key`（同租户稳定） | 唯一部分索引 `(tenant_id, rule_key) WHERE active` | 改名代替新建；同键多条 active |
| R4 | 命中事实 | `contract_version` 的规则快照 | 发布记录、审计 | 单据另存 `required_clause_codes` 汇总列 |
| R5 | 配置生命周期 | `status draft/active/inactive` + `audit_logs` | 发布/回滚/历史 | 服务里直接改 active 行 |
| R6 | 强制条款集合 | `contract_type.required_clause_codes ∪ 命中规则编码`，只在发布门禁计算 | 发布门禁 | 条款库/合同服务各算一份 |
| R7 | 无条件/禁用/过期 | 三者语义分离：无命中=allow、`enabled=false`=显式禁用、过期=不参与 | explain 输出 `no_hit_reason` | 静默放行且不留痕 |
| R8 | 失败语义 | 保存期拒绝非法规则；运行期配置缺失=空集 + warning | 加载/保存校验 | 「存 A 求 B」、运行期静默降级 |

**第二真源消除清单**：

| 可能出现的第二真源 | 处置 |
|---|---|
| YAML 规则文件与 DB 同时被读 | YAML 降级为 seed；运行期只读 DB |
| 前端维护 `source → 表` 映射 | 复用 `RULE_TARGETS` / `target_for_source` |
| 发布门禁自己解析 `when` | 统一走 `effective_rules` + 谓词求值 |
| 合同类型静态条款另存一份 | 仅在发布门禁与命中编码求并集 |
| 单据冗余 `hold/required` 汇总列 | 不建；需要时由快照/`holds` 派生 |
| 规则版本写在代码常量 | 版本落 `version` 字段与 YAML 头 |

### 9.7 元数据模型规范审视

| 检查项 | 结论 | 依据/动作 |
|---|---|---|
| 顶层键白名单 | 通过（零新增键） | 只用 `fields/indexes/deletion_policy/audit/org_scope/semantics/tenancy` 等 `_BO_KEYS` 已有键 |
| `tenant_id` 注入 | 通过 | 由 tenancy 自动注入，YAML 不手写；`tools/gen_tenant_tables.py` 生成清单 |
| 租户表分类 | 必须通过 | `meta/tests/test_tenant_classification.py`；新表属业务运行表（tenant-scoped） |
| Schema 生成/漂移 | 必须通过 | `sync_schema --generate` 生成 DDL；`sync_schema --check --against snapshot` 0 drift |
| 字段类型 | 受控 | `when_json` / `required_clause_codes_json` 为 JSON 文本，保存期编译校验，运行期只消费 AST |
| ID 稳定性 | 通过 | `rule_key` 不可改名；停用用 `enabled=false`/`status=inactive`，不删行 |
| `org_scope` | global | 租户是隔离轴，组织只作为条件因子，不作为归属 |
| 审计/删除策略 | 已声明 | `audit.enabled=true`；`deletion_policy: restrict` |
| 权限码 | 复用 | 复用规则配置的编辑/发布权限码；本期不新增权限码（TBD-7 核验现有码） |
| UI/菜单 | 复用 | 规则中心通过 `RULE_TARGETS` 暴露编辑；不新建菜单 |
| 种子幂等 | 必须 | seed 以 `(tenant_id=0, rule_key)` upsert；不得覆盖租户行 |
| 迁移可回滚 | 必须 | 迁移头注释写明 DROP 回滚；seed 可重复执行 |

### 9.8 细化实施步骤

**M1：表 + 种子 + 发布目标**

1. 新增 `meta/schemas/contract_clause_rule.yaml`（字段/索引如 §9.3.2，`tenant_id` 不手写）。
2. `python -m meta.tools.sync_schema --generate` → 生成 `generated_schema.sql`；迁移 `v446__contract_clause_rules.py`（建表 + 索引 + 种子导入，幂等，头注释含回滚说明）。
3. `meta/core/rule_targets.py` 增加 `contract_clause_rule` 目标；`rule_config_publish_service.validate` 增加分支：JSON 形状、`op` 白名单、条款编码存在性、合同类型存在性。
4. 新增 seed 导入器：`meta/seeds/strategic_contract_clause_triggers.yaml` → tenant 0 行（按 `rule_key` 幂等 upsert），接入初始化/迁移；禁止写租户行。
5. 测试：schema drift 0、租户分类通过、seed 重复执行幂等、非法规则保存被拒。

**M2：解析服务 + 场景注册**

6. 新增 `meta/services/contract_clause_rule_service.py`：`effective_rules` 单点合并 + 请求级缓存 + explain。
7. `meta/core/rule_scenarios.py` 注册 `contract_clause`；`SOURCE_ORDER` 追加；trace handler/stage 接线。
8. 改造 `strategic_contract_clause_triggers.py`：`load_rules/evaluate/triggered_clause_codes` 签名不变；内部改为 DB 解析 + `when` 编译 AST；删除运行期 YAML 读取。
9. 测试：平台继承、租户覆盖、租户禁用、租户新增、过期规则、`in`/比较符、字段缺失/None、跨租户隔离、旧/新 parity。

> **M2 落地记录（2026-12-03）**
> - 分层：合并/求值纯逻辑落 `meta/core/contract_clause_rule_engine.py`（避免 core→services 棘轮）；`meta/services/contract_clause_rule_service.py` 仅缓存与默认数据源 facade。
> - 场景：`contract_clause` 登记为 instrumented/configurable/publishable，`stage=publish_gate`、`handler=contract_clause`；同步补 trace handler 与声明校验器（no-op，真源在 DB）。
> - 触发：`strategic_contract_clause_triggers` 保留原签名，`load_rules(path=None)` 走 DB，`triggered_clause_codes` 用 `rules_for_contract` 推导租户/类型/生效日。
> - 缓存：发布路径 `_invalidate()` 联动清空 `effective_rules` 缓存。
> - 测试：新增 10 用例（合并/隔离/过滤/缓存/parity）；回归 172 passed（layering / rule_center / integration_route / schema drift / tenant / simulate / strategic_contract）。
> - 偏差：规则中心只读 adapter 按 §9.8 第 11 条留在 M3；`list_rules.sources` 对无 adapter 来源统一回填 `not_instrumented`。

**M3：门禁 + 快照 + 规则中心**

10. 发布门禁消费 `explain` 与合并后的 `required`；写 `contract_version` 规则快照（落点见 TBD-6）。
11. 规则中心只读 adapter 注册 `contract_clause`（列表/详情/explain/simulate）。
12. 测试：缺条款阻断、全齐放行、无命中 allow、发布/回滚、快照可复现。

> **M3 落地记录（2026-12-04）**
> - TBD-6 决议：现有 `contract_versions` 无可承载任意规则快照的 JSON 位，新增 `rule_snapshot` TEXT(JSON) 列；新库由 `contract_version.yaml` 生成 DDL，存量走 `v447__contract_version_rule_snapshot.py`（幂等 ALTER，`downgrade` 空操作）。
> - 快照结构：`{snapshot_version, tenant_id, contract_type_id, rules[], required_clause_codes[], no_hit_policy='allow'}`；`rules[]` 仅保留 `rule_key/source_layer/overridden/version/matched/skipped/reason/required_clause_codes`。
> - 门禁：`_gate_clauses` 始终生成快照，静态强制与触发条款取并集；追加 `static_clause_codes`/`triggered_clause_codes`/`required_clause_codes`/`gate_required_clause_codes` 后写入版本发布 `extra_fields.rule_snapshot`，发布结果回传 `required_clause_codes`。规则配置/求值异常一律降级为空快照，不阻断发布。
> - 规则中心：`rule_catalog_service._ADAPTERS['contract_clause']` 读取 `load_all_rules`（平台 0 + 当前租户合并、仅 enabled），`rule_key` 前缀 `contract_clause:`，下发 `source_layer/overridden/contract_type_id/when/required_clause_codes` 与 `contract_clause_rule` 发布目标。
> - 测试：新增快照（显式规则/空规则降级）、发布写快照、目录 adapter 用例；批次 70 passed，回归 175 passed（layering / rule_center / integration_route / schema drift / tenant / simulate / contract_clause 系列 / strategic_contract_publish）。

**M4：清理与观测**

13. 删除旧 YAML 运行期路径（保留 seed 文件）；CI 检查求值路径不得 import seed 文件。
14. 补充审计事件与指标：规则命中数、无命中数、租户覆盖数、发布耗时。
15. 文档索引更新与上线观察（规则集版本、回滚演练）。

---

## 10. TBD 清单

| ID | 事项 | 缺失信息 | 下一步 |
|---|---|---|---|
| TBD-1 | ✅ 已决议：租户级 | 平台（0）+ 租户（N）按 `rule_key` 合并，租户优先 | 已落入 §3 FR-002 / §9.3.2-9.3.3 |
| TBD-2 | 条款触发是否扩展到合同行字段 | 当前只读合同头 | 等真实条款场景 |
| TBD-3 | 返利「多政策叠加」的命中与优先级归属 | 头部产品支持 stack/best deal，我们未定义 | 返利域 Spec 单独决策，不进本 Spec |
| TBD-4 | 财务 determination 是否复用 `control_parameter` | Phase0 未落地 | P4 评估时决策 |
| TBD-5 | 规则矩阵是否加 lint 守卫 | 需要与 `rule_scenarios.py` 对齐的机检成本 | M1 后评估 |
| TBD-6 | ✅ 已决议：新增 `rule_snapshot` JSON 列 | 现有 `contract_version` 快照字段无可承载任意规则快照的 JSON 位 | M3 已落地 `contract_versions.rule_snapshot` + `v447` 迁移 |
| TBD-7 | ✅ 已决议：复用 | 复用 `rule_center:read` / `rule_center:write`，不新增权限码 | 已落入 `contract_clause_rule.yaml` `category_config` |
| TBD-8 | 平台层租户口径 | `control_parameter_service` 历史用 `IN (?, 1)`，tenancy 定义平台层=0 | 新表统一用 0；不改旧服务 |
| TBD-9 | ✅ 已决议：允许 | 租户行 `enabled=false` 显式禁用同名平台规则，不是删除 | 已落入 §9.3.3 合并算法与表结构 |
