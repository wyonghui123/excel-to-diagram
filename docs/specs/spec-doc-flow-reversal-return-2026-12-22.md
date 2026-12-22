# DocFlow 逆向/红字与退货正向场景细化规格（S9 候选，未落码）

> 日期：2026-12-22
> 状态：草案 v2（仅细化目标契约与验收口径，未进入实施、未改运行代码/规则 schema/迁移）
> 依据：[spec-doc-flow-metadata-platform-2026-12-22.md](./spec-doc-flow-metadata-platform-2026-12-22.md)、[spec-doc-flow-single-fact-model-2026-11-05.md](./spec-doc-flow-single-fact-model-2026-11-05.md)、[spec-doc-flow-end-to-end-2026-11-05.md](./spec-doc-flow-end-to-end-2026-11-05.md)、[spec-doc-flow-header-trace-2026-11-12.md](./spec-doc-flow-header-trace-2026-11-12.md)
> 单一事实：既有冲销引擎/边模型 > 本文目标契约 > 实施计划；本文不重写 `doc_flow_reversal.py` 三档语义，不修改 `doc_flow_edges` 事实模型。

---

## 0. 文档定位与边界

### 0.1 核心口径（v2 修订）

1. **逆向 = 取消/全额冲销 + 红字/部分冲销调整**：取消/全额冲销走 A 档 `reverse_edge`（原边变 `reversed`，不产生正向新单）；红字调整走 C 档 `red_ink`（同向红字边，`quantity_sign='red'`）；部分冲销/财务反向调整可用 B 档 `counter_edge`。
2. **退货 = 独立正向 DocFlow**：退货申请/退货交货/退货收货/检验等是正数量、独立状态机、独立池与下游规则的正向单据流，不写原正向池的 `counter/red` 边、不把原正向边改成 `reversed`。
3. **退货与原单的关联是“来源控制 + 追溯”，不是逆向边**：退货单据必须引用原单/原行（`origin_doc_type/origin_doc_id/origin_line_id` 等），按“可退量 = 原交付/销售数量 − 累计已退数量（− 已红字/已冲销数量，按口径冻结）”做守卫；原单↔退货单通过追溯视图关联。
4. 红字/贷项通常由退货单或原发票触发，但**红字发票/贷项单属于红字调整**，可由 `flow_kind=red_adjust` 规则在事务内创建目标并调既有冲销原语写 `red_ink/counter` 边；退货自身不走 `reversal_tier`。

### 0.2 本文负责

1. 把“取消/全额冲销 / 红字调整 / 部分冲销 / 退货独立正向 / 撤销误红字 / 冲销后重派”细化为可验收场景契约；
2. 明确规则层新增 additive 字段、发布校验、错误码、preview/simulate 与 UI 能力；
3. 明确红字目标单据创建与冲销边写入的**同一事务**边界、幂等锚、数量守恒与回环/下游防护；
4. 明确退货正向 DocFlow 的来源引用、可退量守卫、池隔离与下游规则契约；
5. 给出 S9 候选切片与验收矩阵，供评审后决定是否立项；不直接落码。

### 0.3 本文不负责（引用既有 SSOT）

| 主题 | 唯一真源 | 本文关系 |
|---|---|---|
| 边模型、`edge_kind`、`quantity_sign`、`reverses_edge_id`、append-only | `meta/core/doc_flow_schema.py`、`meta/core/doc_flow_reversal.py` | 只读继承，不新增/修改边表列 |
| 冲销 A/B/C 三档写入算法与业务过账 | `doc_flow_reversal.py`、`doc_flow_reversal_all.py` | 不重写；规则层通过既有入口/原语编排 |
| 数量池与未结量口径 | `doc_flow_schema.py`、`doc_flow_conversion.py`、`spec-doc-flow-header-trace-2026-11-12.md` | 沿用 `Σ active normal − Σ active red`、`reversed` 不计 |
| 退货对象形态 | `spec-doc-flow-end-to-end-2026-11-05.md` 方案 A（复用交货单 + 单据类别 `return` 反向入库，不新建独立退货单） | 沿用对象方案；**流转定位为独立正向 DocFlow**，不再把物理退货写成原正向池的 counter 边 |
| 平台规则真源/租户覆盖/校验/生命周期 | `spec-doc-flow-metadata-platform-2026-12-22.md` §4.1/§4.2/§4.9 | 新字段走 additive 字段、发布校验、租户隔离、版本/审计与守门 |
| 尾差/金额舍入、UoM 换算、组织作用域 | `research-doc-flow-s8-evaluation-2026-12-22.md`、`trigger_gates.yaml` | 仍为 pending 决策；本文只标依赖，不擅自实现 |

**明确非目标**

- 不允许普通 `flow_kind=normal` 规则用负数量或红字字段绕过冲销引擎直写 `red_ink/counter` 边；
- 不改造 `doc_flow_edges` 表结构、不改变 A 档原边 `status=reversed` 与级联语义；
- 不新建独立退货单/退货收货单对象（沿用方案 A）；不实现退货检验/维修/报废分支（ARM）；
- 不把物理退货归入逆向边（不改原正向池/不写 counter_edge），除非某领域评审明确作为“部分冲销”例外登记；
- 不在本 spec 决定尾差/UoM/组织作用域实现方式（只登记依赖）。

---

## 1. 实现契约摘要

1. **逆向与退货分离**：逆向面（取消/全额冲销、红字/部分冲销）只由冲销引擎三档写入；退货面是普通正向 DocFlow（正数量、`flow_kind=normal`、新单据/新边），二者仅通过来源引用与追溯连接。
2. **三档冲销仍是唯一逆向写入面**：A 全冲销 `reverse_edge`；B 部分/财务调整 `counter_edge`；C 红字调整 `red_ink_edge`；任何规则创建都不直接写负数量普通边。取消/全额冲销不建新正向单，走既有取消/冲销入口；红字/部分调整目标单可由 `flow_kind=red_adjust` 规则在同事务创建。
3. **正向/红字入口分离**：`flow_kind=normal`（含退货正向）仍只接受 `qty > 0`、写 `edge_kind=normal`；`flow_kind=red_adjust` 声明红字/贷项目标，由引擎在同事务创建/attach 目标后调用既有冲销原语写 `red_ink/counter` 边并带原边锚。
4. **锚与幂等**：红字/部分冲销边身份由“原边/原单 + 红字/调整单 ID + 规则”确定；同单重放返回既有边与结果；锚格式复用既有 `red:` / `counter:` 约定，不新增第二套幂等键。
5. **逆向数量守恒**：单笔与累计红字/部分冲销量不得超过可冲数量；候选可冲量 = 对同原边/同源行口径的 `Σ(active normal) − Σ(active red) − Σ(active counter)`；超量 fail-closed 整单回滚。
6. **退货正向契约**：退货源/目标为正数量独立单据；必须带原单引用并满足可退量守卫（`Σ已退 ≤ 原交付/可退基准 − 已红字/冲销量`）；退货下游规则只消耗退货源自身数量和自身池，不回写原正向池；追溯展示“原单→退货链→红字/贷项链”。
7. **有下游已消耗时逆向先预检**：preview 必须展示受影响原边、下游 active 边/单据、池前后余额与策略（阻断或显式强冲），默认不隐式级联删除下游事实；写路径失败必须回滚，不留半成品目标单。
8. **无负价/负量输入歧义**：退货/红字数量字段始终取正数量，符号/边型由 `flow_kind/reversal_tier` 与冲销原语决定；普通派生仍拒绝 `qty <= 0`。
9. **校验 fail-closed**：目标 BO 未声明 `doc_effect.reversal` / 源单类别不匹配 / 缺少原边或原单引用 / 超量超退 / 非法 `flow_kind` / 规则冲突时，发布或运行期拒绝并给稳定错误码与 `fix_hint`。
10. **simulate/preview 零写入**：展示拟写边（kind/sign/quantity/锚）、原边状态变化（A）、目标单据草稿字段、池前后值、下游影响、可退量/守恒结果与 warning；不插目标/边/取号。
11. **权限、审计、UI 与兼容**：沿用源读+目标创建+冲销权限，审计含 actor/tenant/规则版本/原边/新单/数量/档位/锚；工作台支持红字策略/退货来源守卫配置与预览追溯；既有规则默认 `flow_kind=normal` 行为不变，边表列不变，迁移可回滚。

---

## 2. 现状事实与缺口

| 事实 | 现状（代码/测试） | 缺口 |
|---|---|---|
| 冲销三档 | `doc_flow_reversal.py` 实现 A/B/C；`test_doc_flow_reversal_all.py` 54 passed | 无规则层声明；红字/部分调整需要业务服务手工编排 |
| 正向派生 | `doc_flow_derive_engine.py` / `doc_flow_batch_engine.py` 拒绝 `qty <= 0`，注释指向 Phase 2 冲销入口 | 无 `red_adjust` 分支；退货正向规则缺少统一来源引用/可退量守卫契约 |
| 规则字段 | `doc_flow_rule.yaml` 有类型映射、selection/sort/aggregation/form_services/hook 等 S7 能力 | 无红字档位/锚策略字段、无退货来源/可退量守卫字段 |
| 基线规则 | `platform_baseline.yaml` 已有 `customer_invoice_to_credit_memo`、`return_shipment_line_to_credit_memo` 等规则声明 | 无逆向/退货专项校验、simulate、守恒/可退量守卫与下游阻断验收 |
| 退货对象 | 方案 A 已在 end-to-end spec 冻结（交付单 + `return` 类别） | 退货正向链路（退货交货→退货收货→检验/贷项）未纳入 DocFlow 规则验收与可退量守卫 |
| 预检/试算 | `simulate` 仅覆盖正向派生（含聚合/表单服务） | 无红字/冲销 preview；无退货可退量/超退预览 |
| 通用累计统计 | 底层有 `v_doc_flow_consumed_qty`（按租户/源行/池聚合 `Σ active normal − Σ active red`）；引擎 `DocFlowState` 计算 `source_qty/consumed_qty/open_qty`；`list_sources` 返回 `quantity/consumed_qty` 并按差值过滤未结 | 无通用“累计已xx”指标契约/API：未抽象 `returned/reversed/red/counter/reconciled` 等指标、无统一 `basis/used/remaining/breakdown` 返回、无按原单行维度（origin line）的通用累计查询 |
| UI | 工作台覆盖规则/校验/试算/版本/基线 diff/XML | 无红字标识与策略、退货来源/可退量守卫展示、冲销影响预检与追溯联动 |

---

## 3. 场景目标契约

### 3.1 场景矩阵

| 场景 | 规则/入口形态 | 目标单据 | 边事实 | 源池/开票口径 | 关键校验 |
|---|---|---|---|---|---|
| **S-RR-01 取消/全额冲销（A 档）** | 既有取消/冲销入口 `reverse_edge`；规则层仅 preflight/追溯 | 无（原目标保留，按业务取消态/原边 reversed） | 原边 `active→reversed`；按既有语义级联反转 `red:` 子边；边不删 | 原边不再计入池；源行未结量恢复；重新派生可建新 normal 边 | 仅 active 边可冲；已 reversed 幂等/拒绝；下游 active 影响预检必须展示 |
| **S-RR-02 部分冲销/财务反向调整（B 档）** | 既有 `counter_edge`；作为部分冲销/财务调整例外，不作为物理退货默认路径 | 调整/退货红字类目标单（评审按域确认） | 新建 `counter` 反向边，数量=本次调整量，带原边/新单锚；原边保留 | 累计 counter ≤ 原边可冲量；原池按反向边扣减 | 原边 active；累计超量拒绝；同单重放幂等；领域需显式登记才用 B 档 |
| **S-RR-03 红字调整（C 档）** | 既有 `red_ink_edge`；`flow_kind=red_adjust` 规则可同事务创建红字/贷项目标单后调用 | 红字发票/贷项单等目标单据 | 同向 `red_ink` 新边，`quantity_sign='red'`，数量为正的调整量；`rule_id/derive_key` 带 `red:` 锚 | 聚合 = `SUM(active normal) − SUM(active red)`（同 AR 场景 header-trace 口径） | 可冲量 = normal − red − counter；超红拒绝；同红字单重放幂等；红字边不可当 normal 重复派生 |
| **S-RR-04 撤销误红字** | 对红字边调用 `reverse_edge`（既有能力：任何 active 边可反转） | 无 | 红字边 `active→reversed`；不再计入负向聚合 | 被调整数量恢复 | 仅撤销红字边自身，不误反转原 normal 边；重放幂等；审计记录反向原因 |
| **S-RR-05 冲销后重派/取消后重开** | S-RR-01/02/03 + normal 规则重跑 | 新目标单据（如允许） | 仅统计 active normal/red/counter；旧 reversed 边不参与 | 源未结量恢复后按 Σ 重新分配；不得超源数量 | 重派 normal 规则必须新建边（不复活旧边）；旧目标同幂等键拒绝/返回；取消态是否允许重派由域状态机决定 |
| **S-RR-06 退货独立正向开单** | `flow_kind=normal` 规则（退货交货/退货申请等），来源引用原单 | 退货交货/退货单（方案 A 类别 `return`）或域内退货正向单 | 正常 `normal` 正向边（退货源→退货目标），**不写 counter/red 边、不改原正向边** | 退货单自身池；KPI/追溯按原单引用关联；不恢复/不扣减原正向池（除可退量守卫累计） | 必须带原单/原行引用（`origin_ref_required`）；累计已退 ≤ 可退量（`returnable_guard`）；同源超退拒绝；同退货单幂等 |
| **S-RR-07 退货下游链路与贷项** | 退货单作为新源：`flow_kind=normal` 规则（退货收货→检验等）；贷项/红字用 `flow_kind=red_adjust` 从原发票/退货单触发 | 退货收货/检验单/贷项红字单 | 退货链 normal 边连接退货源与下游；红字链按 C 档写 red_ink 边连接原发票/原边 | 退货链只消耗退货源自身数量；红字边只抵原正向/可冲口径；不双扣原正向池 | 退货源类别/数量必须符合；红字目标必须声明红字语义；追溯显示“原单→退货链→红字链”；禁止自动循环回指原池 |
| **S-RR-08 换货/重发** | 退货正向链路 + 新正向发运/发票链路 | 新发运/发票 | 新旧链独立边集；不自动相互冲抵 | 换货新单消耗新池/订单剩余量；不得自动冲销原单的其他下游边 | 禁止规则自动循环触发（A→B→A）；由业务显式发起新单；预览/追溯展示关联链 |
| **S-RR-09 下游已消耗时红字/冲销** | preflight 必检；写路径默认策略见 Q-RR-03 | 无/按策略 | 默认阻断；显式策略下按既有级联/补偿能力执行并记录 warning | 阻断时不改任何边/池；允许时同事务全有或全无 | 返回阻断清单（下游单据/边/数量），不允许静默降级 |

### 3.2 关键行为细则

1. **事务边界**：`flow_kind=red_adjust` 的派生必须在单事务内完成：源校验 → 目标单据创建/attach → 取号 → 调既有冲销原语写 `red_ink/counter` 边（及原边状态变化如适用）→ Σ/守恒校验 → create_hook；任一步失败整单回滚（目标单、边、取号状态均不残留）。A 档取消/冲销沿用既有冲销事务。
2. **who writes what**：目标单据字段与头行创建继续复用派生引擎/`target_data`/form_services/map_hook；边写入只能经 `doc_flow_reversal` 原语或统一冲销 helper，规则/hook 不得直接 INSERT/UPDATE 边表；`create_hook` patch 禁止改 `quantity_sign`、`edge_kind`、`reverses_edge_id`、`status`、池字段。
3. **锚与幂等**：
   - 红字：`rule_id` 使用既有 `#red:{红字单id}` 锚定后缀，`derive_key` 使用 `red:` 前缀（由冲销原语生成），同单重放命中既有边；
   - counter 部分调整：`derive_key` 使用 `counter:` 前缀 + 新单 ID；
   - 同一新单对同一原边重复提交返回既有结果；不同新单允许产生多笔（各自受累计守恒限制）。
4. **逆向守恒公式**：默认候选口径为对同原边（或同源行+同池）计算：
   - `reversible_qty = Σ(active normal.qty) − Σ(active red.qty) − Σ(active counter.qty)`；
   - 任一笔 `qty <= 0`、`> reversible_qty` 或精度越界拒绝（错误码见 §4.3）；口径与锚分摊见 Q-RR-02。
5. **退货可退量守卫**：
   - 退货正向源/目标必须携带原单引用（`origin_doc_type/id/line_id` 或映射字段），缺失拒绝；
   - 累计已退量（按原行汇总 active 退货正向单行数量）不得超过可退基准；可退基准默认 = 原交付/销售数量 − 已红字/已冲销量（若业务规定以原交付量为基准，红字不再二次扣减，由 Q-RR-04 冻结）；
   - 退货单不改变原正向池；原池的未结量、反向/红字口径不受物理退货影响。
6. **已耗尽/恢复**：A/C/B 冲销后重新计算未结量，必须由边/视图聚合得到，禁止在源行做增量扣减；重派规则按 `doc_flow_derive_engine` 现有 Σ 校验重新判断。
7. **不产生负库存/负数量**：所有规则输入数量取正；`quantity_sign='red'` 仅由 C 档原语写入；普通派生（含退货正向）始终写 `quantity_sign='normal'`、`edge_kind='normal'`。
8. **回环防护**：同事务维护已访问 `(rule_id, source_bo, source_id)` 链；若退货下游规则/红字规则再次指回原正向池/原规则造成自动循环，预检给 `DOC_FLOW_REVERSAL_LOOP`/`DOC_FLOW_RETURN_LOOP` 风险，写路径默认拒绝（除非显式白名单规则，白名单评审后另定）；业务显式新建单不受循环限制。
9. **币种/金额**：数量守恒/可退量守卫优先；红字金额反向沿用原边金额/币种，部分红字按比例或显式金额字段映射（口径与尾差见 Q-RR-05 / S8-01）；金额不一致必须给出 warning 或守恒违规，不静默取整。

---

## 4. 规则契约增补（additive，评审冻结）

> 字段名与默认值为目标契约；落码时同步 `meta/schemas/doc_flow_rule.yaml`、store/normalize/hash、migration、字段守卫与 `platform_baseline`/seed/customizing 兼容。

### 4.1 建议字段

| 字段 | 类型/默认 | 语义与约束 |
|---|---|---|
| `flow_kind` | enum：`normal`（默认）/`red_adjust` | `normal` 覆盖正向派生与退货正向；`red_adjust` 创建红字/贷项目标并调冲销原语写 `red_ink`(默认)/`counter` 边；取消/全额冲销不建目标，不走该字段 |
| `reversal_tier` | enum：`red_ink`（默认）/`counter`，可空 | 仅 `flow_kind=red_adjust` 有效；`normal` 必须为空；`counter` 需域评审登记为部分冲销/财务调整例外，不作为物理退货默认 |
| `reversal_anchor` | enum：`explicit`/`auto`，默认 `auto` | 仅 `flow_kind=red_adjust` 有效；`explicit` 由 payload 提供 `original_edge_id/original_doc_id`；`auto` 按 Q-RR-02 在同源行/池匹配 active 原边；不得混用未冻结语义 |
| `origin_ref_required` | bool，默认 false | `normal` 退货正向规则置 true：目标/源必须带原单/原行引用；消费者为校验/派生/追溯 |
| `returnable_guard` | bool，默认 false | 仅退货正向规则置 true：派生时校验累计已退量 ≤ 可退基准；需与 `origin_ref_required` 搭配 |

> 说明：A 档全额冲销/取消仍走既有 `reverse_edge`/取消入口，不通过 `flow_kind` 规则创建；规则层仅提供 preflight/追溯。红字目标单的创建与冲销写边由引擎同事务编排。

### 4.2 发布校验（`doc_conversion_contract` / `doc_flow_rule_validation` 增补）

| 编号 | 校验 | 拒绝错误码（目标） |
|---|---|---|
| V-RR-01 | `flow_kind` / `reversal_tier` / `reversal_anchor` 取值合法且互相匹配（`normal` 不得带红字字段） | `DOC_FLOW_RULE_INVALID` |
| V-RR-02 | `flow_kind=red_adjust` 时目标 BO 有 `doc_effect.reversal` 声明（或登记兼容 profile），且 tier 对应模式受支持 | `DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED` |
| V-RR-03 | 退货正向规则 `origin_ref_required/returnable_guard` 组合合法，源/目标单据类别符合方案 A（如 `return` 类别），类型映射可解析原单引用与可退量基准字段 | `DOC_FLOW_RETURN_SOURCE_INVALID` |
| V-RR-04 | `flow_kind=red_adjust` 时目标单据具备红字/贷项语义并声明红字锚能力 | `DOC_FLOW_RED_DOC_REQUIRED` |
| V-RR-05 | `reversal_anchor=explicit` 时 payload 契约/字段映射可解析原边引用；`auto` 时源 BO 可定位原边（源行/池键） | `DOC_FLOW_REVERSAL_ANCHOR_MISSING` |
| V-RR-06 | 同一 `source_bo/target_bo/pool` 不得同时存在语义冲突的 normal 与 red_adjust 规则（需显式允许组合时登记）；`counter` tier 需登记例外 | `DOC_FLOW_RULE_CONFLICT` |
| V-RR-07 | 引用未知/禁用 hook、坏 form_services、坏 aggregation 等沿用 S2/S5/S7 现有校验 | 现有 `DOC_FLOW_*` 错误码 |

### 4.3 运行期错误码（目标）

| 错误码 | 触发 | 副作用 |
|---|---|---|
| `DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED` | 目标 BO/单据不支持对应红字/冲销档位 | 零写入拒绝 |
| `DOC_FLOW_RETURN_SOURCE_INVALID` | 退货源/目标类别或类型映射非法 | 零写入拒绝 |
| `DOC_FLOW_RETURN_ORIGIN_REQUIRED` | 退货正向规则开启来源引用但缺少原单/原行引用 | 零写入拒绝 |
| `DOC_FLOW_RETURN_QTY_EXCEEDED` | 累计退货量超过可退基准 | 整单回滚，details 带 returnable_qty/requested |
| `DOC_FLOW_RED_DOC_REQUIRED` | 红字目标缺少红字语义 | 零写入拒绝 |
| `DOC_FLOW_REVERSAL_ANCHOR_MISSING` | 找不到原边/原单或锚不唯一 | 零写入拒绝，details 带 candidate_edges |
| `DOC_FLOW_REVERSAL_OVER_QTY` | 单笔或累计红字/部分冲销量超过可冲量 | 整单回滚，details 带 reversible_qty/requested |
| `DOC_FLOW_REVERSAL_EDGE_REVERSED` | 对非 active 边执行冲销（非幂等重放场景） | 零写入拒绝/幂等返回 |
| `DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED` | 存在阻断的下游 active 事实且策略为默认阻断 | 零写入拒绝，details 带下游列表 |
| `DOC_FLOW_REVERSAL_LOOP` | 红字/调整链路回指原正向池形成循环 | 零写入拒绝，details 带路径 |
| `DOC_FLOW_RETURN_LOOP` | 退货下游规则自动回指原正向池/原规则形成循环 | 零写入拒绝，details 带路径 |
| `DOC_FLOW_REVERSAL_IDEMPOTENT_REPLAY` | 同锚重放命中既有结果 | 返回既有结果，不重复写 |

> 错误码需映射到 API 可信响应（沿用 `_ENGINE_ERROR_MAP`/`DocFlowServiceError`），禁止泄露内部 SQL/堆栈。

---

## 5. API / 引擎 / simulate / UI 契约

### 5.1 引擎

- `doc_flow_derive_engine`：按 `flow_kind` 分支；`red_adjust` 调用共享冲销 helper 完成目标创建/attach + 原语写 `red_ink/counter` 边 + 守恒校验；`normal` 退货规则校验原单引用与可退量后按普通正向写 normal 边；`DeriveResult` 增加 `reversal`/`return` 区块（tier、original_edge_id、new_edge_id、idempotent、pool_before/after、downstream_blockers、returnable_before/after、warnings）。
- `doc_flow_batch_engine`：支持批量红字调整（按原边/源行分组，累计守恒与幂等逐项校验，任一失败整批回滚）与退货正向批量（按原单累计可退量守卫）；保留 S7 `sort_by/aggregation/form_services` 的顺序语义（filter→sort→group→map→edge）。
- 取消/全额冲销：沿用既有 `doc_flow_reversal.reverse_edge` 服务/事务，不新增规则创建分支；preflight/追溯读取其预览能力。
- 事务：复用现有单事务回滚；取号失败/冲销原语异常/hook 异常均整体回滚。

### 5.2 只读预检与 simulate

- 新增/扩展只读接口（建议）：
  - `POST /api/v2/doc-flow/reversal/preview`：输入 `rule_id`、候选原边/源行、数量、`tier`/`anchor`；返回可冲量、原边将变化、拟写边（kind/sign/qty/anchor）、目标字段草稿、池前后余额、下游阻断清单、warnings；
  - `POST /api/v2/doc-flow/returnable/preview`：输入退货规则/原单/原行/数量；返回可退基准、累计已退、本次可退/超退阻断、引用校验结果、warnings；
  - 现有 `POST /api/v2/doc-flow/rules/simulate`：`flow_kind=red_adjust` 展示红字/反向边计划与守恒结果；退货正向展示 normal 边计划与可退量校验结果；**零写入**（不写目标、不写边、不取号）。
- 权限：需源 BO 读 + 目标 BO 创建 + 红字/冲销操作权限（按服务层与 API 双重校验）；跨租户返回拒绝。

### 5.3 管理/工作台

- 规则编辑：增加 `flow_kind/reversal_tier/reversal_anchor` 与 `origin_ref_required/returnable_guard` 控件与说明；非 normal 规则显示“红字调整”标识，退货规则显示“退货正向/可退量守卫”标识；
- 试算面板：展示红字档位、原边、可冲量/本次/剩余、池前后、下游阻断、幂等预判；退货场景展示原单引用、可退量/本次/剩余；
- 追溯页：原单→退货正向链（normal 边）与红字/反向边链接均可见，聚合口径显示 `Σ normal − Σ red` 及 `counter` 标识；支持从原边跳转冲销/红字单；
- 校验提示：所有 V-RR 错误给出面向业务的可执行 `fix_hint`。

### 5.4 审计

写入审计（复用既有 `audit_logs` 结构，additive 字段或 details）至少包含：`actor`、`tenant_id`、`rule_id`、`rule_version`、`flow_kind`、`tier`、`original_edge_id`、`target_bo/id`、`origin_ref`、`qty`、`anchor`、`idempotent`、`before_hash/after_hash`。预检/模拟不写审计（或仅按访问日志策略记录只读）。

### 5.5 通用累计已 xx 统计契约（Cumulative Metrics）

**定位**：把“累计已耗/已退/已红字/已冲销/已对账……”统一为 DocFlow 边事实上的**只读指标查询能力**，避免 preview、派生引擎、列表页、追溯页各写一套 SQL/公式；本能力只读，不写边/单据，不引入第二套事实源。

**既有基础（可复用）**

- `v_doc_flow_consumed_qty`：当前唯一通用聚合视图，按 `(tenant_id, source_bo, source_id, source_item, pool)` 输出 `consumed_qty = Σ(active normal) − Σ(active red)`；`doc_flow_service.list_sources`/`query_sources` 用其与源行数量相减得到未结量；`doc_flow_derive_engine` 的 `DocFlowState` 使用同一口径做 Σ 校验。
- 派生引擎/冲销原语已有局部累计守卫（如红字/对冲前缀、可退/可冲比较），但未抽象为公共指标层。

**目标组件（建议 `meta/core/doc_flow_metrics.py` + 只读 API）**

统一查询输入（`CumulativeQuery`）：

| 参数 | 说明 |
|---|---|
| `tenant_id` | 必填，租户隔离；平台基线 `0` 与租户覆盖按既有规则 |
| `metric` | 指标注册名：`consumed`（已耗）、`red`（累计红字）、`reversed`（累计已冲销/作废）、`counter`（累计反向调整）、`returned`（累计已退）、`reversible`（可冲量，派生指标）、`returnable`（可退量，派生指标）；后续可扩展 `invoiced/received/reconciled` 等域指标 |
| `subject` / `basis` | 统计主体：`source_line`（`source_bo/id/item/pool`，默认边视图维度）或 `origin_line`（原单类型/ID/行 + 可选退货类别）；可带 `rule_id`/`flow_kind`/状态过滤 |
| `base_qty`（可选） | 基准量；可由源行/原单行适配器解析（调用方未传时需提供可解析的原单引用字段映射） |
| `filters` | `status`（默认仅 `active`，`reversed` 单独统计/排除）、`edge_kind`、`quantity_sign`、`date_from/to`（若历史能力就绪）；默认排除 `reversed` 边、不跨租户/跨池串扰 |

统一输出（向后兼容 `list_sources` 的 `consumed_qty/open_qty`）：

```json
{
  "metric": "returned",
  "subject": {"bo": "delivery", "id": "123", "item": "10", "pool": "default"},
  "basis": {"doc_type": "delivery", "doc_id": "123", "line_id": "10"},
  "base_qty": 10.0,
  "used": 4.0,
  "remaining": 6.0,
  "breakdowns": [
    {"edge_kind": "normal", "quantity_sign": "normal", "status": "active", "qty": 4.0},
    {"edge_kind": "normal", "quantity_sign": "red", "status": "active", "qty": 0.0}
  ],
  "excluded": {"reversed_qty": 0.0, "other_pool_qty": 0.0},
  "warnings": [],
  "as_of": "2026-12-22T12:00:00+08:00"
}
```

**指标定义（目标注册表，引擎/校验/UI 共用）**

| metric | 计算口径（只读聚合边事实） | 典型用途 |
|---|---|---|
| `consumed` | `Σ(active normal.qty) − Σ(active red.qty)`（按源行+池，等价既有视图） | 列表未结量、Σ 校验、重派判断 |
| `red` | `Σ(active red.qty)`（按原边/原单口径） | 累计已红字、超红校验、追溯/列表 |
| `reversed` | `Σ(status='reversed' 的原边数量)` 或反转历史明细（按原边/原单口径） | 累计已冲销/取消统计、审计展示 |
| `counter` | `Σ(active counter 边数量)`（按原边/原单口径；若 B 档列为规则例外） | 部分冲销/调整累计 |
| `returned` | 退货正向规则产生的 `normal` 边行数量，按 `origin_line`（原单/原行）汇总；不含 `reversed` | 累计已退、可退量守卫、超退提示 |
| `reversible` | `consumed` 基线 − `red` − `counter`（同原边/同源行可冲量，口径与 Q-RR-02/04 冻结对齐） | 红字/冲销 preview、超量校验 |
| `returnable` | `base_qty − returned`（可选按域扣减已红字/冲销，冻结后参数化） | 退货 preview、列表“可退”、超退校验 |

**原单行维度（`origin_line`）绑定契约**

- 边表不新增业务原单列（保持 append-only/边表结构不变）；`returned`/`returnable` 等按原单维度的累计通过规则声明的**来源绑定适配器**解析：规则新增 additive 映射（如 `origin_ref_fields: {origin_doc_type, origin_doc_id, origin_line_id}`，或复用目标/源表既有字段映射）把退货目标行关联到原单行，再由 `doc_flow_metrics` 聚合退货规则 normal 边；
- 若某域无法无歧义 JOIN 原单行（跨表、按批次/合并），必须由规则显式声明口径并在 preview 返回 `basis_unresolved` warning/错误，禁止静默按单头或全局汇总；
- 同源多池/多退货规则必须分别统计并在 `breakdowns` 分桶，不能把不同池、不同退货流程的已退量混加（除非规则配置显式合并维度）。

**API 与消费方**

- 只读接口（建议）：`POST /api/v2/doc-flow/metrics/query`（或详情 `GET .../metrics?metric=...`），权限 = 对 `subject/source` BO 读；支持批量 `subjects` 供列表/追溯页一次查询，返回统一 envelope；不写库、不取号、不写审计（按普通只读访问策略）。
- 所有消费方必须复用同一能力，禁止复制公式：
  - `list_sources/query_sources` 继续返回 `consumed_qty/open_qty`，并新增/可选返回 `used/remaining/breakdowns`；
  - `simulate/preview` 展示 `returnable`/`reversible` 及各桶 breakdown；
  - `DocFlowRuleWorkbench`/追溯页统一调用 metrics 查询展示“累计已退/已红字/已冲销/可退/可冲”；
  - 运行期校验（`returnable_guard`/`reversible` 守恒）与展示使用同一口径，避免 UI 与落库判定不一致。
- 性能：按 §5.6 执行（覆盖索引、批量聚合、禁止 N+1、查询计划/压测门禁）；数量口径统一 Decimal/浮点 EPSILON（沿用现有 `_QTY_EPSILON`）。

---

### 5.6 性能风险与约束（强制评估）

**结论：有性能风险，且主要来自“边表全表聚合 + 原单维度 JOIN + 批量 N+1”，必须在 S9-1 用 EXPLAIN/压测验收，不得等上线后补。**

| 风险 | 现状/原因 | 影响 | 约束与缓解 |
|---|---|---|---|
| 视图全表聚合 | `v_doc_flow_consumed_qty` 对 `doc_flow_edges` 按 `tenant_id/source_bo/source_id/source_item/pool` 聚合；现有索引 `idx_doc_flow_source(source_bo, source_id, status)`、`idx_doc_flow_edges_src(source_bo, source_id, source_item, status)` 均未覆盖 `pool/quantity_sign/quantity/tenant_id`，聚合需回表/扫描 | 边表增长后 `list_sources`/metrics 查询线性变慢，列表 COUNT + 分页双重聚合 | 新增覆盖索引 `(tenant_id, source_bo, source_id, source_item, pool, status, quantity_sign)`（或按 EXPLAIN 调整列序）；`list_sources/query_sources` 的 JOIN 必须带 `tenant_id` 谓词（现有 JOIN 缺 `c.tenant_id`，存在跨租户串数据与聚合无法裁剪风险）；发布前对典型 SQL 跑 `EXPLAIN QUERY PLAN` 断言命中索引 |
| 未结量过滤无法走索引 | `list_sources` 使用 `LEFT JOIN 视图 + (s.qty - COALESCE(c.consumed,0)) > 0`，筛选取决于聚合结果 | 源表大时需扫描大量源行再聚合/过滤，分页前代价高 | 首期加覆盖索引并压测；若仍超预算，改为“源表筛选/分页后按页批量查消耗”或维护受事务保护的消耗汇总表（禁止脱离写路径缓存导致漂移）；`COUNT(*)` 与分页分开优化 |
| 冲销/红字/退货前缀查询 | 冲销原语常用 `derive_key` 前缀（`counter:`/`red:`）与 `edge_kind/status/quantity_sign` 查询；现有索引无 `derive_key`、无 `edge_kind/quantity_sign` 组合 | `reversible/returnable` 逐原边聚合可能全表扫描 | 评估新增索引 `(derive_key)`（SQLite 前缀 LIKE 支持）、`(reverses_edge_id, edge_kind, status)`、`(rule_id, tenant_id, status)`；迁移 additive `CREATE INDEX IF NOT EXISTS`；按实际 SQL 验证是否命中 |
| 按原单行维度 JOIN | `returned/returnable` 需从退货规则/目标表解析 `origin_ref_fields` 后再聚合，目标表异构、原单引用字段通常无索引 | 大表 JOIN 全扫、每行查询成 N+1 | 规则发布校验要求 origin 引用字段存在；批次查询用一次 IN/临时维度集合聚合，禁止逐行 SQL；必要时为目标表 origin 字段 additive 索引（由域迁移评审）；无法解析时 fail-closed 不静默全表兜底 |
| 批量/列表 N+1 与参数上限 | 列表/追溯/试算逐 subject 逐行查询会放大 IO；SQLite 变量上限约 999 | 页 50 行 × 多次聚合、导出/批量场景严重变慢 | `metrics/query` 必须批量聚合一次 SQL（或分块 ≤500 IN），接口层禁止循环调用单行查询；全表批量/导出走异步或分页 |
| 写事务与大查询争锁 | SQLite 单写者；派生事务内执行复杂指标聚合/视图 JOIN 会延长写锁 | 并发派生成串行等待/超时，重试放大 | 写路径优先用行级/索引范围 Σ（已有 `DocFlowState` 思路），避免事务内全表/跨原单大 JOIN；先只读预检聚合再短事务写入；慢查询日志/压测纳入 S9-1/S9-3 门禁 |
| 数据无限增长（append-only） | 边表只增不删；未来历史 `as_of` 查询会引入时间范围扫描 | 视图/指标随时间线性劣化 | 首期 metrics 仅当前状态快照（不承诺历史 as_of）；建立容量/行数基线（如 10 万/50 万边）并压测 p95；超阈值再评估归档/汇总表/按日期分区（SQLite 优先汇总表，需写路径同事务维护） |

**通用约束（S9 所有切片）**

1. `metrics/query`、`list_sources`、`query_sources`、preview 的聚合 SQL 必须有 EXPLAIN 断言与压测记录（边表小样本 + 合成大规模），不新增明显全表扫描的常规路径。
2. 禁止 N+1；批量 subject 一次查询聚合，IN 分块 ≤500；返回 `breakdowns` 不重复展开全表。
3. 跨租户/跨池隔离必须在 SQL 谓词中显式存在（`tenant_id` + `pool`），既防串数也助索引裁剪。
4. 索引/迁移只能 additive（`CREATE INDEX IF NOT EXISTS`），不得改边表列语义；新索引纳入 migration_lint/metadata_gate 与性能用例。
5. 若汇总表/缓存方案入选，只能由写路径同事务维护（或可重建派生表），且必须提供重建命令与一致性校验；禁止长期未校验的缓存成为“第二事实源”。

**错误/告警（目标）**

- `DOC_FLOW_METRIC_UNKNOWN`：未注册指标名；
- `DOC_FLOW_METRIC_BASIS_UNRESOLVED`：原单行/基准量无法解析（缺映射、跨表冲突、多义）；
- `DOC_FLOW_METRIC_OVER_BASIS`：运行期写入校验 `used > base_qty`（数量守恒/超退/超红统一拦截）；
- 只读展示场景可降级为 `warnings`（`basis_unresolved`），但写路径校验必须 fail-closed。

---

## 6. 实施切片（S9 候选，评审后启动）

| 切片 | 范围 | 关键文件 | 退出条件 |
|---|---|---|---|
| **S9-0 冻结与守卫** | 评审冻结 Q-RR-01..06；定义字段契约、错误码、红字锚/守恒公式、退货来源引用/可退量口径；增加字段消费者/守卫登记 | 本 spec、`doc_flow_rule.yaml` 规划、`doc_flow_rule_fields.py` | 字段/错误码/场景矩阵评审通过；无运行代码改动 |
| **S9-1 逆向预检、校验与通用累计指标** | 规则校验 V-RR-01..08；只读 reversal preview + returnable preview + simulate 扩展（零写入）；新建只读累计指标查询（`consumed/red/reversed/counter/returned/reversible/returnable`，统一 envelope/批量）；权限 helper | `doc_flow_metrics.py`（新）、`doc_flow_rule_validation.py`、`doc_flow_service.py`、`doc_flow_api.py`、`doc_flow_reversal.py` 只读封装 | 非法规则发布拒绝；preview 覆盖 A/B/C、可退量与下游阻断；metrics 各指标/空值/跨池/批量/零写入一致；simulate 零写入；单测/API/权限测试通过 |
| **S9-2 声明式红字/部分调整派生** | `flow_kind/reversal_*` 字段落 schema/store/normalize/hash/迁移（下一编号 additive，不动边表）；引擎 red_adjust 分支同事务创建目标并调用冲销原语；幂等/守恒/循环防护 | `doc_flow_rule.yaml`、`doc_flow_rule_store.py`、`doc_conversion_contract.py`、`doc_flow_derive_engine.py`、`doc_flow_batch_engine.py`、新迁移 | 同事务回滚测试；C(及登记例外 B) 边与锚正确；重放幂等；超量/超红/循环拒绝；旧 normal 规则零回归 |
| **S9-3 退货独立正向与试点** | 方案 A 退货正向链路（销售退货交货→退货收货/检验等）规则化试点；`origin_ref_required/returnable_guard` 守卫与追溯；贷项红字从退货/发票触发；换货链路不自动互冲 | 试点域 `platform_baseline.yaml`、退货/下游 wrapper（如有 flag）、测试 | 退货只写 normal 正向边、不污染原池；超退/缺原单拒绝；下游不双扣；与既有服务行为等价；灰度回滚路径测试 |
| **S9-4 UI 与收口** | 工作台字段控件、preview/可退量面板、追溯链接、错误码提示；文档/索引/验收证据 | `DocFlowRuleWorkbench.vue`、`docFlowService.js`、Vitest/API 测试、文档 | 前端/后端测试通过；AC-RR 证据齐全；知识入口检查通过 |

---

## 7. 验收矩阵（AC-RR）

| 编号 | 场景 | 预期 |
|---|---|---|
| AC-RR-01 | 普通 normal 规则（含退货正向） | 仍拒绝 `qty <= 0`、不写 red/counter 边；既有正向/聚合/表单服务回归全通过 |
| AC-RR-02 | A 档取消/全额冲销 | 原边 `reversed` 且不再计池；级联语义符合既有测试；未结量/可重派正确；预检零写入 |
| AC-RR-03 | 部分冲销（B 档例外） | `counter` 边带原边/新单锚；累计可冲量正确；同单重放幂等；超量拒绝并回滚目标单；物理退货不走此路径 |
| AC-RR-04 | 红字调整（C 档） | `red_ink` 边 `quantity_sign='red'`；Σ 口径正确；超红拒绝；同红字单重放幂等；红字边撤销正确 |
| AC-RR-05 | 事务原子性 | 目标创建后冲销原语/守恒/create_hook 任一步失败，目标单/边/取号全部回滚，无残留 |
| AC-RR-06 | 发布校验 | 非法 `flow_kind`/tier/anchor、目标不支持红字冲销、退货类别不匹配、锚/原单引用缺失、规则冲突均拒绝并给 fix_hint |
| AC-RR-07 | 下游阻断 | 下游 active 事实存在时 default 阻断并返回清单；不产生部分写入 |
| AC-RR-08 | 冲销后重派 | reversed/red/counter 均不重复计为 normal；重派不超源数量；旧幂等键不复活旧边 |
| AC-RR-09 | 退货独立正向 | 退货单/边为正数量 normal 边；不写 counter/red、不改原正向边/池；必须带原单引用；累计超退拒绝并回滚 |
| AC-RR-10 | 退货下游与追溯 | 退货源下游 normal 规则只消耗退货自身数量，不双扣原正向池；追溯可见“原单→退货链→红字/贷项链”；无自动循环 |
| AC-RR-11 | simulate/preview | 预览红字边计划/可退量/池前后/下游影响/warning；DB 行数/边/取号/审计写零变化 |
| AC-RR-12 | 权限/租户/审计 | 缺源读/目标创建/冲销权限被拒 `DOC_FLOW_FORBIDDEN`；跨租户拒绝；写审计字段完整 |
| AC-RR-13 | 试点等价与回滚 | 试点域新旧实现输出/边/金额/数量一致；flag/配置回退后旧路径不变 |
| AC-RR-14 | 旧库兼容 | 既有 `doc_flow_reversal`/`doc_flow_edges`/API/规则/包/迁移测试全部通过；新迁移幂等可回滚 |
| AC-RR-15 | 通用累计统计 | 同一 `CumulativeQuery` 可返回 `consumed/red/reversed/counter/returned/reversible/returnable` 的 `base_qty/used/remaining/breakdowns`；列表/preview/追溯/引擎校验口径一致；跨池/跨规则/跨租户不串扰；批量查询无 N+1；只读 API 零写入；无原单映射时写路径失败关闭、展示给 warning |
| AC-RR-16 | 性能门禁 | `list_sources/query_sources/metrics/preview` 关键 SQL 有 `EXPLAIN QUERY PLAN` 命中覆盖索引证据；批量/列表查询为常数次 SQL（非 N+1）；合成大规模边表（≥10 万级）下 p95 达到冻结预算或给出汇总表/分页优化方案；写事务内无跨原单全表聚合 |

---

## 8. 开放问题（落码前评审冻结）

| 编号 | 问题 | 备选/默认建议 |
|---|---|---|
| Q-RR-01 | 退货对象与逆向边界：物理退货全部作为独立正向（默认），仅红字/部分财务调整走逆向边；是否仍有领域需要物理退货写 B 档 `counter_edge` 以扣原池？ | 默认物理退货=正向 DocFlow、不写 counter；如某域要 B 档扣原池须登记例外并说明为何不能只靠可退量守卫 |
| Q-RR-02 | 红字/部分冲销自动锚定原边的口径：`original_edge_id` 显式传入 vs 按源行+池 FIFO/最近 active 边自动匹配；多原边如何分摊？ | 建议默认 `explicit` 优先、`auto` 仅在唯一原边时允许；多原边需显式清单，禁止静默 FIFO |
| Q-RR-03 | 下游已消耗时的默认策略：阻断 vs 允许级联/补偿 | 默认阻断并返回清单；强冲需要独立权限+显式 `force`+审计，不静默级联 |
| Q-RR-04 | 退货可退基准口径：原交付/销售数量 − 累计已退；是否再扣已红字/已冲销？跨交付/分次退货如何累计？ | 默认按原单行：`可退 = 原量 − 已退`，红字/冲销作为独立口径联动展示（是否扣减按域冻结）；禁止只按单笔数量校验 |
| Q-RR-05 | 部分退货/红字的金额/币种/尾差处理（与 S8-01 尾差决策联动） | 数量守恒/可退量优先；红字金额按比例或显式字段映射；尾差服从 S8-01 冻结口径 |
| Q-RR-06 | 红字/冲销与退货追溯的审计存储：复用现有 `audit_logs` details 还是新增结构？是否需要记录原边/原单快照 hash？ | 优先复用 `audit_logs` + details JSON，避免新表；需要 before/after hash 与锚/原单引用 |
| Q-RR-07 | 通用累计指标的注册/扩展边界：指标注册表放在 core Python（`doc_flow_metrics.py`）还是元数据 YAML（租户可配口径）？原单行绑定用规则 additive 映射字段还是平台视图适配器？ | 首期 core 注册表 + 规则字段映射（简单可测）；跨域如需配置化再迁移 YAML，但必须保持单一聚合实现与同一返回值 envelope |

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
