# DocFlow 逆向/退货/红字场景细化规格（S9 候选，未落码）

> 日期：2026-12-22
> 状态：草案（仅细化目标契约与验收口径，未进入实施、未改运行代码/规则 schema/迁移）
> 依据：[spec-doc-flow-metadata-platform-2026-12-22.md](./spec-doc-flow-metadata-platform-2026-12-22.md)、[spec-doc-flow-single-fact-model-2026-11-05.md](./spec-doc-flow-single-fact-model-2026-11-05.md)、[spec-doc-flow-end-to-end-2026-11-05.md](./spec-doc-flow-end-to-end-2026-11-05.md)、[spec-doc-flow-header-trace-2026-11-12.md](./spec-doc-flow-header-trace-2026-11-12.md)
> 单一事实：既有冲销引擎/边模型 > 本文目标契约 > 实施计划；本文不重写 `doc_flow_reversal.py` 三档语义，不修改 `doc_flow_edges` 事实模型。

---

## 0. 文档定位与边界

### 0.1 本文负责

1. 把“逆向 / 退货 / 红字 / 撤销误红字 / 冲销后重派”从既有三档冲销引擎的行为，细化为可验收的 DocFlow 场景契约；
2. 明确规则层新增的 additive 字段、发布校验、错误码、simulate/preview 与 UI 能力；
3. 明确退货/红字目标单据创建与冲销边写入的**同一事务**边界、幂等锚、数量守恒与回环/下游防护；
4. 给出 S9 候选切片与验收矩阵，供评审后决定是否立项；不直接落码。

### 0.2 本文不负责（引用既有 SSOT）

| 主题 | 唯一真源 | 本文关系 |
|---|---|---|
| 边模型、`edge_kind`、`quantity_sign`、`reverses_edge_id`、append-only | `meta/core/doc_flow_schema.py`、`meta/core/doc_flow_reversal.py` | 只读继承，不新增/修改边表列 |
| 冲销 A/B/C 三档写入算法与业务过账 | `doc_flow_reversal.py`、`doc_flow_reversal_all.py` | 不重写；规则层通过既有入口/原语编排 |
| 数量池与未结量口径 | `doc_flow_schema.py`、`doc_flow_conversion.py`、`spec-doc-flow-header-trace-2026-11-12.md` | 沿用 `Σ active normal − Σ active red`、`reversed` 不计 |
| 退货对象形态 | `spec-doc-flow-end-to-end-2026-11-05.md` 方案 A（复用交货单 + 单据类别 `return` 反向入库，不新建独立退货单） | 沿用；若业务要独立退货单另开 spec 评审 |
| 平台规则真源/租户覆盖/校验/生命周期 | `spec-doc-flow-metadata-platform-2026-12-22.md` §4.1/§4.2/§4.9 | 新字段走 additive 字段、发布校验、租户隔离、版本/审计与守门 |
| 尾差/金额舍入、UoM 换算、组织作用域 | `research-doc-flow-s8-evaluation-2026-12-22.md`、`trigger_gates.yaml` | 仍为 pending 决策；本文只标依赖，不擅自实现 |

**明确非目标**

- 不允许普通 `flow_kind=normal` 规则用负数量或红字字段绕过冲销引擎直写 `red_ink/counter` 边；
- 不改造 `doc_flow_edges` 表结构、不改变 A 档原边 `status=reversed` 与级联语义；
- 不新建独立退货单/退货收货单对象（沿用方案 A）；不实现退货检验/维修/报废分支（ARM）；
- 不在本 spec 决定尾差/UoM/组织作用域实现方式（只登记依赖）。

---

## 1. 实现契约摘要

1. **三档冲销仍是唯一逆向写入面**：A 全冲销 `reverse_edge`；B 部分/退货 `counter_edge`；C 红字调整 `red_ink_edge`；任何规则创建都不直接写负数量普通边。
2. **正向/逆向入口分离**：`flow_kind=normal` 仍只接受 `qty > 0`、写 `edge_kind=normal`；退货/红字目标单据通过新 `flow_kind=return|red_adjust` 声明，由引擎在**同一事务**内创建目标单据（或 attach）后调用既有冲销原语写 `counter/red_ink` 边并带原边锚。
3. **锚与幂等**：退货/红字边身份由“原边/原单 + 退货/红字单 ID + 规则”确定；同一单据重放返回既有边与结果（幂等），异单多笔调整各自成边；锚格式复用既有 `red:` / `counter:` 约定，不新增第二套幂等键。
4. **数量守恒**：单笔与累计红字/退货量不得超过可冲数量；候选可冲量 = `Σ(active normal) − Σ(active red) − Σ(active counter)`（按原边/同源行口径冻结，见 Q-RR-02）；超量 fail-closed 并整单回滚。
5. **有下游已消耗时先预检**：preview 必须展示受影响原边、下游 active 边/单据、池前后余额与策略（阻断或显式强冲），默认不隐式级联删除下游事实；写路径失败必须回滚，不留半成品目标单。
6. **无负价/负量输入歧义**：规则层 `source_qty_field` 始终取正数量（退货/红字数量），数量符号由 `reversal_tier` 决定，不像普通派生那样允许负数输入。
7. **校验 fail-closed**：目标 BO 未声明 `doc_effect.reversal` / 源单类别不匹配 / 缺少原边 / 超量 / 非法 `flow_kind` / 与现有 normal 规则冲突时，发布或运行期拒绝并给稳定错误码与 `fix_hint`。
8. **simulate/preview 零写入**：展示将写入的边（kind/sign/quantity/锚）、原边状态变化（A）、目标单据草稿字段、池前后值、下游影响、守恒结果与 warning；不插目标/边/取号。
9. **权限与审计**：沿用源 BO 读 + 目标 BO 创建 + 冲销操作权限；写入审计包含 actor/tenant/规则版本/原边/新单据/数量/档位/幂等锚；跨租户拒绝。
10. **UI 可解释**：工作台支持 `flow_kind`、`reversal_tier`、`reversal_anchor` 选择与提示；试算面板与追溯页显示正向/红字/反向边及“原边↔冲销边”链接、已冲量/可冲量。
11. **兼容**：既有规则默认 `flow_kind=normal`，行为不变；`doc_flow_edges` 列与既有冲销 API 兼容；新增字段/接口 additive，迁移可回滚。

---

## 2. 现状事实与缺口

| 事实 | 现状（代码/测试） | 缺口 |
|---|---|---|
| 冲销三档 | `doc_flow_reversal.py` 实现 A/B/C；`test_doc_flow_reversal_all.py` 54 passed | 无规则层声明，退货/红字需要业务服务手工编排 |
| 正向派生 | `doc_flow_derive_engine.py` / `doc_flow_batch_engine.py` 拒绝 `qty <= 0`，注释指向 Phase 2 冲销入口 | 无 `flow_kind` 概念，无法从 S7 声明式规则直接产出退货/红字目标单据与对应边 |
| 规则字段 | `doc_flow_rule.yaml` 有类型映射、selection/sort/aggregation/form_services/hook 等 S7 能力 | 无逆向档位、锚策略、逆向目标约束字段 |
| 基线规则 | `platform_baseline.yaml` 已有 `customer_invoice_to_credit_memo`、`return_shipment_line_to_credit_memo` 等规则声明 | 仅声明/seed，无逆向专项校验、simulate、守恒与下游阻断验收 |
| 退货对象 | 方案 A 已在 end-to-end spec 冻结（交付单 + `return` 类别） | 退货交货→退货收货→贷项/检验的多段逆向链路未纳入 DocFlow 规则验收 |
| 预检/试算 | `simulate` 仅覆盖正向派生（含聚合/表单服务） | 无冲销/退货 preview：不展示可冲量、下游影响、原边状态与池解锁 |
| UI | 工作台覆盖规则/校验/试算/版本/基线 diff/XML | 无逆向标识、红字/退货策略、冲销影响预检与追溯联动 |

---

## 3. 场景目标契约

### 3.1 场景矩阵

| 场景 | 规则/入口形态 | 目标单据 | 边事实 | 源池/开票口径 | 关键校验 |
|---|---|---|---|---|---|
| **S-RR-01 全额冲销（A 档）** | 沿用 `reverse_edge`；规则层仅 preflight/追溯 | 无（原目标保留） | 原边 `active→reversed`；按既有语义级联反转 `red:` 子边；边不删 | 原边不再计入池；源行未结量恢复；重新派生可建新 normal 边 | 仅 active 边可冲；已 reversed 拒绝或幂等返回；下游 active 影响预检必须展示 |
| **S-RR-02 部分冲销/退货（B 档）** | 既有 `counter_edge`；可由 `flow_kind=return` 规则在同事务创建退货目标单后调用 | 退货交货/退货单（方案 A 类别 `return`）或退货目标行 | 新建 `counter` 反向边，数量=本次退货量，带原边/新单锚；原边保留 | 累计 counter ≤ 原边可冲量；原池未结量按反向边扣减 | 退货类别/类型匹配；原边 active；累计超退拒绝；同退货单重放幂等 |
| **S-RR-03 红字调整（C 档）** | 既有 `red_ink_edge`；可由 `flow_kind=red_adjust` 规则创建红字目标单后调用 | 红字发票/贷项单等目标单据 | 同向 `red_ink` 新边，`quantity_sign='red'`，数量为正的调整量；`rule_id/derive_key` 带 `red:` 锚 | 聚合 = `SUM(active normal) − SUM(active red)`（同 AR 场景 header-trace 口径） | 可冲量 = normal − red − counter；超红拒绝；同红字单重放幂等；不可把红字边再当 normal 重复派生 |
| **S-RR-04 撤销误红字** | 对红字边调用 `reverse_edge`（既有能力：任何 active 边可反转） | 无 | 红字边 `active→reversed`；不再计入负向聚合 | 被调整数量恢复 | 应只允许撤销红字边自身，不误反转原 normal 边；重放幂等；审计记录反向原因 |
| **S-RR-05 冲销后重派** | S-RR-01/02/03 + normal 规则重跑 | 新目标单据 | 仅统计 active normal/red/counter；旧 reversed 边不参与 | 源未结量恢复后按 Σ 重新分配；不得超源数量 | 重派 normal 规则必须新建边（不复活旧边）；同旧目标重复派生仍按原幂等键拒绝/返回 |
| **S-RR-06 退货下游链路** | 退货单作为新源：`flow_kind=normal` 规则（如退货收货→检验/贷项） | 退货收货/贷项等 | 正常 normal 边，连接退货源与新目标；与原销售正向链通过追溯视图关联，不写入原正向池 | 退货源使用自身数量字段；不二次消耗原发运池 | 需校验退货源类别/行数量>0；不得因退货下游规则回写原正向池造成双扣；追溯显示“退货回环” |
| **S-RR-07 换货/重发** | 退货/红字链路 + 新正向发运/发票链路 | 新发运/发票 | 新旧链独立边集；不自动相互冲抵 | 换货新单消耗新池/订单剩余量；不得自动冲销原单的其他下游边 | 禁止规则自动循环触发（A→B→A）；由业务显式发起新单；预览展示关联链 |
| **S-RR-08 下游已消耗时冲销** | preflight 必检；写路径默认策略见 Q-RR-03 | 无/按策略 | 默认阻断；显式策略下按既有级联/补偿能力执行并记录 warning | 阻断时不改任何边/池；允许时同事务全有或全无 | 返回阻断清单（下游单据/边/数量），不允许静默降级 |

### 3.2 关键行为细则

1. **事务边界**：`flow_kind=return|red_adjust` 的派生必须在单事务内完成：源校验 → 目标单据创建/attach → 取号 → 调既有冲销原语写 counter/red_ink 边（及原边状态变化如适用）→ Σ/守恒校验 → create_hook；任一步失败整单回滚（目标单、边、取号状态均不残留）。
2. **who writes what**：目标单据字段与头行创建继续复用派生引擎/`target_data`/form_services/map_hook；边写入只能经 `doc_flow_reversal` 原语或统一冲销 helper，规则/hook 不得直接 INSERT/UPDATE 边表；`create_hook` patch 禁止改 `quantity_sign`、`edge_kind`、`reverses_edge_id`、`status`、池字段。
3. **锚与幂等**：
   - 红字：`rule_id` 使用既有 `#red:{红字单id}` 锚定后缀，`derive_key` 使用 `red:` 前缀（由冲销原语生成），同单重放命中既有边；
   - 退货 counter：`derive_key` 使用 `counter:` 前缀 + 退货/新单 ID；
   - 同一新单对同一原边重复提交返回既有结果；不同新单允许产生多笔（各自受累计守恒限制）。
4. **守恒公式**：按 Q-RR-02 冻结后实现；默认候选口径为对同原边（或同源行+同池）计算：
   - `reversible_qty = Σ(active normal.qty) − Σ(active red.qty) − Σ(active counter.qty)`；
   - 任一笔 `qty <= 0`、`> reversible_qty` 或精度越界拒绝（错误码见 §4.3）。
5. **已耗尽/恢复**：A/C/B 冲销后重新计算未结量，必须由边/视图聚合得到，禁止在源行做增量扣减；重派规则按 `doc_flow_derive_engine` 现有 Σ 校验重新判断。
6. **不产生负库存/负数量**：所有规则输入数量取正；`quantity_sign='red'` 仅由 C 档原语写入；普通派生仍拒绝 `qty <= 0`。
7. **回环防护**：同事务维护已访问 `(rule_id, source_bo, source_id)` 链；若退货下游规则再次指回原正向池/原规则，预检给 `DOC_FLOW_REVERSAL_LOOP` 风险，写路径默认拒绝（除非显式白名单规则，白名单评审后另定）。
8. **币种/金额**：数量守恒优先；金额反向沿用原边金额/币种，部分冲销按比例或显式金额字段映射（口径与尾差见 Q-RR-05 / S8-01）；金额不一致必须给出 warning 或守恒违规，不静默取整。

---

## 4. 规则契约增补（additive，评审冻结）

> 字段名与默认值为目标契约；落码时同步 `meta/schemas/doc_flow_rule.yaml`、store/normalize/hash、migration、字段守卫与 `platform_baseline`/seed/customizing 兼容。

### 4.1 建议字段

| 字段 | 类型/默认 | 语义与约束 |
|---|---|---|
| `flow_kind` | enum：`normal`（默认）/`return`/`red_adjust` | `normal` 保持现有正向派生；`return` 写 counter 边；`red_adjust` 写 red_ink 边；非 `normal` 时禁止写 normal 边且必须声明有效目标 doc_effect |
| `reversal_tier` | enum：`counter`/`red_ink`，可空 | `flow_kind=return` 默认 `counter`；`flow_kind=red_adjust` 默认 `red_ink`；显式值必须与 `flow_kind` 匹配（`normal` 必须为空） |
| `reversal_anchor` | enum：`explicit`/`auto`，默认 `auto` | `explicit`：由派生 payload 提供 `original_edge_id`/`original_doc_id`；`auto`：按 Q-RR-02 规则在同源行/池匹配 active 原边；同一规则不得混用未冻结语义 |
| `reverse_target_required` | bool，默认 true | 非 normal 规则是否必须显式携带/创建逆向目标单据（禁止仅改边不建单的隐式冲销，A 档除外） |

> 说明：A 档全额冲销仍走既有 `reverse_edge` 服务/动作，不通过 `flow_kind` 规则创建；规则层仅提供 preflight/追溯与引用配置。

### 4.2 发布校验（`doc_conversion_contract` / `doc_flow_rule_validation` 增补）

| 编号 | 校验 | 拒绝错误码（目标） |
|---|---|---|
| V-RR-01 | `flow_kind` / `reversal_tier` 取值合法且互相匹配 | `DOC_FLOW_RULE_INVALID` |
| V-RR-02 | 目标 BO 有 `doc_effect.reversal` 声明（或已登记兼容 profile），且 tier 对应模式受支持 | `DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED` |
| V-RR-03 | `flow_kind=return` 时目标/源单据类别声明符合方案 A（如 `return` 类别/对应类型映射），且 `source_doc_type/target_doc_type` 与普通正向规则不冲突 | `DOC_FLOW_RETURN_SOURCE_INVALID` |
| V-RR-04 | `flow_kind=red_adjust` 时目标单据具备红字/贷项语义并声明红字锚能力 | `DOC_FLOW_RED_DOC_REQUIRED` |
| V-RR-05 | `reversal_anchor=explicit` 时 payload 契约/字段映射可解析原边引用；`auto` 时源 BO 可定位原边（源行/池键） | `DOC_FLOW_REVERSAL_ANCHOR_MISSING` |
| V-RR-06 | 同一 `source_bo/target_bo/pool` 不得同时存在语义冲突的 normal 与 return/red 规则（需显式允许组合时登记） | `DOC_FLOW_RULE_CONFLICT` |
| V-RR-07 | 引用未知/禁用 hook、坏 form_services、坏 aggregation 等沿用 S2/S5/S7 现有校验 | 现有 `DOC_FLOW_*` 错误码 |

### 4.3 运行期错误码（目标）

| 错误码 | 触发 | 副作用 |
|---|---|---|
| `DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED` | 目标 BO/单据不支持对应冲销档位 | 零写入拒绝 |
| `DOC_FLOW_RETURN_SOURCE_INVALID` | 退货源/目标类别或类型映射非法 | 零写入拒绝 |
| `DOC_FLOW_RED_DOC_REQUIRED` | 红字目标缺少红字语义 | 零写入拒绝 |
| `DOC_FLOW_REVERSAL_ANCHOR_MISSING` | 找不到原边/原单或锚不唯一 | 零写入拒绝，details 带 candidate_edges |
| `DOC_FLOW_REVERSAL_OVER_QTY` | 单笔或累计冲销/退货量超过可冲量 | 整单回滚，details 带 reversible_qty/requested |
| `DOC_FLOW_REVERSAL_EDGE_REVERSED` | 对非 active 边执行冲销（非幂等重放场景） | 零写入拒绝/幂等返回 |
| `DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED` | 存在阻断的下游 active 事实且策略为默认阻断 | 零写入拒绝，details 带下游列表 |
| `DOC_FLOW_REVERSAL_LOOP` | 冲销/退货链路回指原正向池形成循环 | 零写入拒绝，details 带路径 |
| `DOC_FLOW_REVERSAL_IDEMPOTENT_REPLAY` | 同锚重放命中既有结果 | 返回既有结果，不重复写 |

> 错误码需映射到 API 可信响应（沿用 `_ENGINE_ERROR_MAP`/`DocFlowServiceError`），禁止泄露内部 SQL/堆栈。

---

## 5. API / 引擎 / simulate / UI 契约

### 5.1 引擎

- `doc_flow_derive_engine`：按 `flow_kind` 分支；`return/red_adjust` 调用共享冲销 helper 完成目标创建/attach + 原语写边 + 守恒校验；`DeriveResult` 增加 `reversal` 区块（tier、original_edge_id、new_edge_id、idempotent、pool_before/after、downstream_blockers、warnings）。
- `doc_flow_batch_engine`：支持批量退货/红字派生时按原边/源行分组，累计守恒与幂等逐项校验；任一失败整批回滚；保留 S7 `sort_by/aggregation/form_services` 的顺序语义（filter→sort→group→map→reverse edge）。
- 事务：复用现有单事务回滚；取号失败/冲销原语异常/hook 异常均整体回滚。

### 5.2 只读预检与 simulate

- 新增/扩展只读接口（建议）：
  - `POST /api/v2/doc-flow/reversal/preview`：输入 `rule_id`、候选原边/源行、数量、`tier`/`anchor`；返回可冲量、原边将变化、拟写边（kind/sign/qty/anchor）、目标字段草稿、池前后余额、下游阻断清单、warnings；
  - 现有 `POST /api/v2/doc-flow/rules/simulate` 增加 `flow_kind=return|red_adjust` 试算：展示红字/反向边计划与守恒结果，**零写入**（不写目标、不写边、不取号）。
- 权限：需源 BO 读 + 目标 BO 创建 + 冲销操作权限（按服务层与 API 双重校验）；跨租户返回拒绝。

### 5.3 管理/工作台

- 规则编辑：增加 `flow_kind/reversal_tier/reversal_anchor` 控件与说明；非 normal 规则在列表中显示“退货/红字”标识和“不可当普通正向规则使用”提示；
- 试算面板：展示冲销档位、原边、可冲量/本次冲销/剩余、池前后、下游阻断、幂等预判；
- 追溯页：红字/反向边与原边显示链接与锚，聚合口径显示 `Σ normal − Σ red` 及 `counter` 标识；支持从原边跳转冲销/红字单；
- 校验提示：所有 V-RR 错误给出面向业务的可执行 `fix_hint`（例如“目标单据未声明红字/冲销能力，请在 BO YAML 声明 doc_effect.reversal 或更换目标单据”）。

### 5.4 审计

写入审计（复用既有 `audit_logs` 结构，additive 字段或 details）至少包含：`actor`、`tenant_id`、`rule_id`、`rule_version`、`flow_kind`、`tier`、`original_edge_id`、`target_bo/id`、`qty`、`anchor`、`idempotent`、`before_hash/after_hash`。预检/模拟不写审计（或仅按访问日志策略记录只读）。

---

## 6. 实施切片（S9 候选，评审后启动）

| 切片 | 范围 | 关键文件 | 退出条件 |
|---|---|---|---|
| **S9-0 冻结与守卫** | 评审冻结 Q-RR-01..06；定义字段契约、错误码、锚/守恒公式；增加文档字段消费者/守卫登记 | 本 spec、`doc_flow_rule.yaml` 规划、`doc_flow_rule_fields.py` | 字段/错误码/场景矩阵评审通过；无运行代码改动 |
| **S9-1 预检与校验** | 规则校验 V-RR-01..08；只读 reversal preview + simulate 扩展（零写入）；权限 helper | `doc_flow_rule_validation.py`、`doc_flow_service.py`、`doc_flow_api.py`、`doc_flow_reversal.py` 只读封装 | 非法规则发布拒绝；preview 覆盖 A/B/C 与下游阻断；simulate 零写入；单测/API/权限测试通过 |
| **S9-2 声明式退货/红字派生** | `flow_kind` 字段落 schema/store/normalize/hash/迁移（下一编号迁移 additive，不动边表）；引擎 return/red_adjust 分支同事务调用冲销原语；幂等/守恒/循环防护 | `doc_flow_rule.yaml`、`doc_flow_rule_store.py`、`doc_conversion_contract.py`、`doc_flow_derive_engine.py`、`doc_flow_batch_engine.py`、新迁移 | 同事务回滚测试；B/C 边与锚正确；重放幂等；超量/超红/循环拒绝；旧 normal 规则零回归 |
| **S9-3 退货下游与换货试点** | 方案 A 退货链路（如销售退货交货→退货收货/检验/贷项）规则化试点 + 追溯展示；换货链路不自动互冲 | 试点域 `platform_baseline.yaml`、业务 wrapper（如有 flag）、测试 | 试点与既有服务行为等价；退货不双扣原池；追溯可解释；灰度回滚路径测试 |
| **S9-4 UI 与收口** | 工作台字段控件、preview 面板、追溯链接、错误码提示；文档/索引/验收证据 | `DocFlowRuleWorkbench.vue`、`docFlowService.js`、Vitest/API 测试、文档 | 前端/后端测试通过；AC-RR 证据齐全；知识入口检查通过 |

---

## 7. 验收矩阵（AC-RR）

| 编号 | 场景 | 预期 |
|---|---|---|
| AC-RR-01 | 普通 normal 规则 | 仍拒绝 `qty <= 0`、不写 red/counter 边；既有正向/聚合/表单服务回归全通过 |
| AC-RR-02 | A 档全额冲销 | 原边 `reversed` 且不再计池；级联语义符合既有测试；未结量/可重派正确；预检零写入 |
| AC-RR-03 | B 档部分/退货 | `counter` 边带原边/新单锚；累计可冲量正确；同退货单重放幂等；超退拒绝并回滚目标单 |
| AC-RR-04 | C 档红字 | `red_ink` 边 `quantity_sign='red'`；Σ 口径正确；超红拒绝；同红字单重放幂等；红字边撤销正确 |
| AC-RR-05 | 事务原子性 | 目标创建后冲销原语/守恒/create_hook 任一步失败，目标单/边/取号全部回滚，无残留 |
| AC-RR-06 | 发布校验 | 非法 `flow_kind`/tier、目标不支持冲销、退货类别不匹配、锚缺失、规则冲突均拒绝并给 fix_hint |
| AC-RR-07 | 下游阻断 | 下游 active 事实存在时 default 阻断并返回清单；不产生部分写入 |
| AC-RR-08 | 冲销后重派 | reversed/red/counter 均不重复计为 normal；重派不超源数量；旧幂等键不复活旧边 |
| AC-RR-09 | 退货下游链路 | 退货源下游 normal 规则只消耗退货源自身数量，不双扣原正向池；追溯可见原链↔退货链 |
| AC-RR-10 | 换货/循环防护 | 不自动循环创建；显式换货新单独立计量；循环规则预检/运行拒绝 |
| AC-RR-11 | simulate/preview | 预览边计划、池前后、可冲量、下游影响与 warning；DB 行数/边/取号/审计写零变化 |
| AC-RR-12 | 权限/租户/审计 | 缺源读/目标创建/冲销权限被拒 `DOC_FLOW_FORBIDDEN`；跨租户拒绝；写审计字段完整 |
| AC-RR-13 | 试点等价与回滚 | 试点域新旧实现输出/边/金额/数量一致；flag/配置回退后旧路径不变 |
| AC-RR-14 | 旧库兼容 | 既有 `doc_flow_reversal`/`doc_flow_edges`/API/规则/包/迁移测试全部通过；新迁移幂等可回滚 |

---

## 8. 开放问题（落码前评审冻结）

| 编号 | 问题 | 备选/默认建议 |
|---|---|---|
| Q-RR-01 | 退货/红字目标单据形态：是否全部沿用方案 A（复用交货单+类别 return），还是为销售退货/采购退货引入独立对象？ | 默认沿用方案 A；新增独立退货对象需另立 spec 并评估迁移/菜单/权限 |
| Q-RR-02 | 自动锚定原边的口径：`original_edge_id` 显式传入 vs 按源行+池 FIFO/最近 active 边自动匹配；多原边时如何分摊？ | 建议默认 `explicit` 优先、`auto` 仅在唯一原边时允许；多原边需显式清单，禁止静默 FIFO |
| Q-RR-03 | 下游已消耗时的默认策略：阻断 vs 允许级联/补偿 | 默认阻断并返回清单；强冲需要独立权限+显式 `force`+审计，不静默级联 |
| Q-RR-04 | 退货/红字是否允许作源继续正常派生下游？其规则与原池隔离键如何冻结？ | 允许（S-RR-06），但强制规则声明 `source_doc_type/line_type` 与池隔离，禁止回写原正向池 |
| Q-RR-05 | 部分退货/红字的金额/币种/尾差处理（与 S8-01 尾差决策联动） | 数量守恒优先；金额按比例或显式字段映射；尾差服从 S8-01 冻结口径 |
| Q-RR-06 | 冲销审计存储：复用现有 `audit_logs` details 还是新增冲销审计结构？是否需要记录原边快照 hash？ | 优先复用 `audit_logs` + details JSON，避免新表；需要 before/after hash 与幂等锚 |

---

## 9. 参考

- `meta/core/doc_flow_reversal.py`（三档冲销原语、锚前缀）
- `meta/core/doc_flow_derive_engine.py`、`meta/core/doc_flow_batch_engine.py`（正向派生、数量守恒、拒绝负数量）
- `meta/tests/service/doc_flow/test_doc_flow_reversal_all.py`（冲销 54 passed 基线）
- `docs/specs/spec-doc-flow-single-fact-model-2026-11-05.md`（边事实/红字/退货回环原则）
- `docs/specs/spec-doc-flow-end-to-end-2026-11-05.md`（退货方案 A 与 G7）
- `docs/specs/spec-doc-flow-header-trace-2026-11-12.md`（`Σ正数 − Σ红字` 口径）
- `docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md`（规则 schema/校验/试算/工作台）
- `docs/specs/research-doc-flow-s8-evaluation-2026-12-22.md`（尾差/UoM/组织作用域/可视化门禁）
