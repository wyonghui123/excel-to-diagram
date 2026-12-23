# DocFlow 逆向/红字与退货正向场景细化规格（S9 候选，S9-1 只读基础已落码）

> 日期：2026-12-22
> 状态：v2.20（S9-0 决策冻结 + S9-1 只读基础 + 前置 A1–A3 + S9-2a/S9-2c/S9-2d/S9-3/S9-4/U4-02/U5-01 已落码：`doc_flow_identity.py`、`v677` 边表结构化身份列与索引、`v678` 规则 S9 字段、`append_reversal/append_counter/append_red_ink` 追加原语、`derive()` 红字/部分冲销与退货来源守卫写路径、`derive_batch` 拒绝逆向规则防绕过、`/adjust/preview|apply` 调整命令与 `audit_logs` details、`/metrics/snapshot` 指标只读快照、`list_sources` 租户谓词、规则工作台 schema 驱动字段 + `flow_direction` 只读展示、调整面板写开关、playbook §5/§6 AC-RR 证据；销售退货试点 flag `DOC_FLOW_PILOT_SALES_RETURN` 已登记待业务元数据冻结；§11 待办细化方案含 S9-5 通用派生/调整 UI、DetailPage 追加/列表多选拆分交互、头部 ERP 竞品对照、单一事实校准及元数据驱动审视/可执行实现任务；§12 新增 Trace 与单据流展示深入分析（T1–T6 切片、additive 契约与验收，规划稿未改码）；§12.7 完成单一事实 D1–D8/R-SF 与元数据模型驱动审视并回改 §12 正文（禁止字符串拆解身份、符号公式统一声明 owner、唯一 legacy 适配器、租户谓词、契约字段消费者闭环）；§12.8 T1–T6 已落码并回归（trace v2 投影/声明式符号公式/唯一 legacy 适配器/edge expand/展示组件 S9 状态闭环）；§12.9 全量遗漏复查补充（预检与引擎/追加原语对齐、红字原边 reversal 预检、预览/提交同构、跨租户与 edge_ids 鉴权、legacy 前缀单一入口）；§12.10 决策落地（Q-T3 `/capabilities`+DetailPage 接线、TracePanel facts 截断下钻≤200、AC-RR-16 10 万边合成基准脚本与基线记录、`/edges?expand` 1000 边上限）；§12.11 能力闭环补齐（工作台默认开启、append 头上下文前后端闭环与 derive 同源复验、合拆目标字段预览））
> 依据：[spec-doc-flow-metadata-platform-2026-12-22.md](./spec-doc-flow-metadata-platform-2026-12-22.md)、[spec-doc-flow-single-fact-model-2026-11-05.md](./spec-doc-flow-single-fact-model-2026-11-05.md)、[spec-doc-flow-end-to-end-2026-11-05.md](./spec-doc-flow-end-to-end-2026-11-05.md)、[spec-doc-flow-header-trace-2026-11-12.md](./spec-doc-flow-header-trace-2026-11-12.md)
> **单一事实优先级（v2.3 修订）**：`spec-doc-flow-single-fact-model` 的 D1–D8 / R-SF-03/04/06/07/08/12（模型目标） > 本文目标契约 > 现有代码实现。现状 `doc_flow_reversal.py` 的 `status='reversed'` 原地翻转、级联红字子边、依赖 `derive_key` 字符串前缀等，属于**尚未完全迁移的 legacy 基线**；S9 新能力不得继续扩大对这些 legacy 行为的依赖，须在 S9-0 登记并对齐/给迁移前置条件。

---

## 0. 文档定位与边界

### 0.1 核心口径（v2.3 修订）

1. **逆向 = 取消/全额冲销 + 红字/部分冲销调整**：取消/全额冲销走 A 档；红字调整走 C 档 `red_ink`（`quantity_sign='red'`）；部分冲销/财务反向调整可用 B 档 `counter`。**边事实按单一事实规范表达**：修正以追加事实表达（`edge_kind='reversal'` + `reverses_edge_id`，原边保持 `active`；聚合按 edge_kind/sign 取号归零），不原地改写历史边、不级联抹除红字子边；legacy `status='reversed'` 仅由兼容适配器在迁移期只读识别（对齐 D3/R-SF-03/04）。
2. **退货 = 独立正向 DocFlow**：退货申请/退货交货/退货收货/检验等是正数量、独立状态机、独立池与下游规则的正向单据流，不写原正向池的 `counter/red/reversal` 边、不修改原正向边。
3. **退货与原单的关联是“来源控制 + 追溯”，不是逆向边**：退货单据必须引用原单/原行（`origin_doc_type/origin_doc_id/origin_line_id` 等），按“可退量 = 原交付/销售数量 − 累计已退数量（− 已红字/已冲销数量，按口径冻结）”做守卫；原单↔退货单通过 `/trace` 只读投影关联，不新增快照/物化表。
4. 红字/贷项通常由退货单或原发票触发，但**红字发票/贷项单属于红字调整**，可由规则（`edge_kind=red_ink/counter`，流向由 `edge_kind` 推导；既有 `direction` 仍为 push/pull，见 §0.5/§4.1）在事务内创建目标并调既有冲销原语写补偿/红字事实；退货自身不走红字档位。
5. **单一身份（对齐 D5/R-SF-08）**：新事实身份必须使用结构化字段（`edge_kind`、`reverses_edge_id`、`biz_ref_type/biz_ref_id`）与 7 元组幂等键；`derive_key` 的 `red:`/`counter:`/`count:` 前缀只作为 legacy 兼容别名，禁止作为 S9 新事实的主身份/唯一幂等键。
6. **单一数量实现（对齐 D4/R-SF-07）**：边存分配量，单据行存业务量；所有消耗/冲销/可退/可冲公式由唯一 `doc_flow_metrics` 实现（同一 SQL/符号函数），视图、引擎 Σ、对账、追溯、preview/simulate 全部引用它，禁止再新增第五份公式副本。

### 0.2 本文负责

1. 把“取消/全额冲销 / 红字调整 / 部分冲销 / 退货独立正向 / 撤销误红字 / 冲销后重派”细化为可验收场景契约；
2. 明确规则层新增 additive 字段、发布校验、错误码、preview/simulate 与 UI 能力；
3. 明确红字目标单据创建与冲销边写入的**同一事务**边界、幂等锚、数量守恒与回环/下游防护；
4. 明确退货正向 DocFlow 的来源引用、可退量守卫、池隔离与下游规则契约；
5. 给出 S9 候选切片与验收矩阵，供评审后决定是否立项；不直接落码。

### 0.3 本文不负责（引用既有 SSOT）

| 主题 | 唯一真源 | 本文关系 |
|---|---|---|
| 边模型、`edge_kind`、`quantity_sign`、`reverses_edge_id`、append-only、单一事实五判据 | `spec-doc-flow-single-fact-model-2026-11-05.md`、`meta/core/doc_flow_schema.py` | 本文服从 D1–D8；只读模型，不新增/修改事实表语义 |
| 冲销 A/B/C 写入算法与业务过账 | `doc_flow_reversal.py`、`doc_flow_reversal_all.py` | 现状作为 legacy 基线；目标按 D3/R-SF-03/04 迁移为追加补偿，不重写三档算法本身 |
| 数量池与未结量口径 | `spec-doc-flow-single-fact-model` §7.2 R-SF-07、`doc_flow_schema.py`、`doc_flow_conversion.py` | 由唯一 `doc_flow_metrics` 实现并统一取号，不新增公式副本 |
| 退货对象形态 | `spec-doc-flow-end-to-end-2026-11-05.md` 方案 A（复用交货单 + 单据类别 `return` 反向入库，不新建独立退货单） | 沿用对象方案；**流转定位为独立正向 DocFlow**，不写原正向池逆/补偿边 |
| 平台规则真源/租户覆盖/校验/生命周期 | `spec-doc-flow-metadata-platform-2026-12-22.md` §4.1/§4.2/§4.9 | 新字段走 additive 字段、发布校验、租户隔离、版本/审计与守门；规则语义对齐 D7 |
| 尾差/金额舍入、UoM 换算、组织作用域 | `research-doc-flow-s8-evaluation-2026-12-22.md`、`trigger_gates.yaml` | 仍为 pending 决策；本文只标依赖，不擅自实现 |

**明确非目标**

- 不允许普通正向规则用负数量或红字字段绕过冲销原语直写 `red_ink/counter/reversal` 边；
- 不修改 `doc_flow_edges` 既有列语义；如需补齐 D5 结构化身份列（如 `biz_ref_*`）走 additive 迁移并由 single-fact spec 评审，不在本文私加列；
- 不新建独立退货单/退货收货单对象（沿用方案 A）；不实现退货检验/维修/报废分支（ARM）；
- 不把物理退货归入逆向边（不改原正向池/不写逆/补偿边），除非某领域评审明确作为“部分冲销”例外登记；
- 不在本 spec 决定尾差/UoM/组织作用域实现方式（只登记依赖）；
- **禁止**为性能/追溯新增物化快照/跨请求缓存成为第二事实源（对齐 single-fact §7.4.3；仅允许同一引擎生成的可重建投影）。

### 0.4 单一事实规范审视结论（v2.3）

| 审视项 | single-fact 要求 | S9 草案原状态 | v2.3 修正/前置 |
|---|---|---|---|
| 事实不可变/修正=追加（D3/R-SF-03/04） | 原边不改；追加 `edge_kind='reversal'` + `reverses_edge_id`；不级联改红字子边 | 草案沿用 A 档 `status='reversed'` + 级联红字子边 | 本文目标改为追加补偿；legacy `status='reversed'` 仅兼容只读；S9-0 登记 R-SF-03/04 未落码前置，S9-2 不得新增对原地翻转/级联的依赖 |
| 结构化身份（D5/R-SF-06/08） | `edge_kind`/`reverses_edge_id`/`biz_ref_*` + 7 元组，`derive_key` 降级兼容 | 草案复用 `red:`/`counter:` 字符串前缀作为身份/幂等锚 | 新事实必须写结构化身份；前缀仅 legacy 读取映射；S9-0 核对 `biz_ref_*` 是否需 additive 迁移，缺身份字段则阻断 S9-2 新写入 |
| 单一数量权威/公式（D4/R-SF-07/G5） | 边存分配量、单据行存业务量；消耗公式唯一实现 | 草案多处分别写公式（虽声明共用 metrics，但未强制删除旧副本） | `doc_flow_metrics` 为唯一公式/SQL；`v_doc_flow_consumed_qty`、引擎 Σ、对账、追溯、preview 全部引用；S9-1 验收删除/收敛重复公式 |
| 规则语义元数据化（D7/R-SF-10） | 规则声明 `edge_kind`/`idem_key_fields`，hook 仅映射；不覆写既有 `direction`（push/pull） | 草案自造 `flow_kind/reversal_tier` 两套字段名，且 v2.3 误用既有 `direction` | 以 D7 字段为规范真源（`edge_kind`/`idem_key_fields` + 派生 `flow_direction`）；既有 `direction` 保持 push/pull；详见 §0.5/§4.1/Q-RR-09 |
| 投影不落库/无快照（§7.4.3） | `/trace` 只读、无物化视图/快照/跨请求缓存；性能优化只能同引擎可重建投影 | §5.6 曾提“汇总表/缓存”未加限制 | 明确 trace 实时只读；metrics 若需汇总表只能由同一引擎重建且不得成为写入依据/第二事实源 |
| 唯一写入口（判据 1） | 每类事实一个写路径；hook 只做映射 | 草案 hook 限制只改目标行，边界正确 | 保留并强化：规则/hook 禁止写边/身份/符号/状态；所有逆向边只能经冲销原语/统一 helper |

### 0.5 元数据模型驱动审视结论（v2.4）

> 依据 `spec-doc-flow-metadata-platform-2026-12-22.md` §3 原则（声明可执行、字段有消费者、fail-closed、代码扩展只做代码）、`doc_flow_rule.yaml` 字段定义、`doc_effect_validator.py`、`type_definition.yaml`。

| 审视项 | 元数据模型要求 | v2.3 问题/风险 | v2.4 修正/前置 |
|---|---|---|---|
| **字段名冲突：`direction`** | schema 字段语义唯一、先查现有 owner 再新增 | v2.3 把规则 `direction` 改为 `forward/reverse`，但 `doc_flow_rule.yaml` 已有 `direction`=push/pull（下推/拉取）并已有校验/消费者 | **不改既有 `direction`**（继续 push/pull）；流向由 `edge_kind` 推导（normal=正向，red_ink/counter/reversal=逆向），API/UI/breakdown 如需展示用派生字段 `flow_direction` **不落库**；同步修正 single-fact D7 中 `direction` 的歧义并记入 Q-RR-09 |
| **`doc_effect` 声明充分消费** | 元数据声明是契约，运行期/校验必须消费声明而非硬编码白名单 | V-RR-02 仅校验“有 `doc_effect.reversal`”，未消费 `reversal.to_state/from_states`、`faces`、primitives、`ref_field`、`create_document`、`type_definition.reversal_type_id` | 校验与预览从 `doc_effect`/`type_definition` 元数据解析：支持档位/原语/状态迁移/引用字段/目标类型映射均来自声明，不维护 Python 支持 BO/档位白名单；缺失/未知/不匹配 fail-closed；规则/hook 不得手写状态字段或绕过 YAML 状态机 |
| **退货/类型不硬编码** | 单据/行类型、类别、来源字段均来自元数据声明 | 草案出现硬编码 `"return"` 类别、`origin_doc_type/id/line_id` 列名及布尔开关 `origin_ref_required/returnable_guard`（布尔无字段绑定=伪元数据风险） | 类型使用既有 `source_doc_type/target_doc_type/source_line_type/target_line_type` + `type_definitions`（含 `reversal_type_id`/category 元数据）校验，不在代码硬编码 `"return"`；规则新增声明式 `origin_ref_fields`（原单类型/单号/行号字段映射）与 `return_base_field`（可退基准字段），均按源/目标 BO 元数据校验字段存在/类型/引用；gu ard 由声明非空推导，不存无绑定布尔；UI 选项由 `type_definitions` 驱动 |
| **累计指标元数据化** | 指标/公式/过滤/展示名属于声明式配置，代码只做通用解释器 | `doc_flow_metrics.py` 内硬编码 `returned/reversible` 等业务公式/名称（Q-RR-07 未决） | 指标定义改为**声明式元数据**（`meta/config/doc_flow_metrics.yaml` 或 `doc_flow_metric` schema/seed，含 metric_code、边过滤 edge_kind/sign、聚合 op、basis 类型、公式依赖、显示名/说明）；`doc_flow_metrics.py` 仅实现通用校验器/聚合执行器，无 `if metric == 'returned'` 域分支；指标配置纳入校验/种子/自定义包/版本 diff（如可租户覆盖），防 G9/G10“声明合法但不生效”重现 |
| **规则新字段消费者闭环** | 每个规则字段必须在 YAML schema 声明且有校验/引擎/API/UI 消费者，禁止只存储 | 草案仅说“additive”，未逐一列 schema/消费者/包/守卫 | S9-0/S9-2 必须同步：`doc_flow_rule.yaml` 字段定义与枚举说明、store/normalize/hash/校验/迁移、`doc_flow_rule_fields.py` 消费者登记与守卫测试、seed/platform_baseline、customizing `doc_conversion` 导出/应用、base_version/diff/XML/UI；新增字段缺任一消费者不得合入 |
| **规则包/租户/代码边界** | 规则包只带声明+已注册 hook 引用，不带代码；租户覆盖整条快照，不做隐式合并 | 草案未明确新指标/新字段的包与租户行为 | 新规则字段与指标声明纳入 Customizing `doc_conversion` 包顺序（lookup/metric/rule）与 base hash/diff；租户不可上传公式/代码/SQL；hook 仍仅注册表固定 callable，规则表达式限定安全 AST；启动只做校验/缺省不覆盖 |
| **UI/API 元数据驱动** | 控件/选项/提示由 schema/contract 元数据生成，避免 Vue 与后端双份枚举 | 草案硬编码字段名/选项与 `"return"` 标识 | Workbench 字段定义、枚举选项、`fix_hint`、类型下拉从 `doc_flow_rule.yaml`/contract/`type_definitions` 元数据读取；后端校验与前端展示共用 owner；不新增未声明的 reserved 字段；Vitest 覆盖元数据渲染 |
| **既有 D8 状态真源** | 状态枚举 YAML 单点；服务/规则不做第二套状态 | 草案“取消态/原边 reversed”含糊 | 明确业务取消态来自 BO 状态机 YAML + `doc_effect.reversal.to_state/from_states`，边事实不存业务状态；legacy edge `status` 仅兼容 adapter 内部使用 |

---

## 1. 实现契约摘要

1. **逆向与退货分离**：逆向面（取消/全额冲销、红字/部分冲销）只由冲销原语按单一事实模型写入；退货面是普通正向 DocFlow（正数量、`edge_kind=normal`、新单据/新边），二者仅通过来源引用与追溯连接。
2. **三档冲销是唯一逆向写入语义**：A 取消/全额冲销、B 部分/财务调整、C 红字调整；按 single-fact 目标模型，A/B/C 均以追加 `edge_kind='reversal'`/`red_ink`/`counter` 事实表达，原边不改、不级联改红字子边；任何规则创建都不直接写负数量或逆向边。取消/全额冲销不建新正向单；红字/部分调整目标单可由规则在同事务创建后调用冲销原语。
3. **正向/红字入口分离**：`edge_kind=normal`（含退货正向）只接受 `qty > 0`、写 normal 事实；`edge_kind=red_ink|counter` 声明红字/贷项目标（逆向流向由 `edge_kind` 推导，不改既有 `direction`=push/pull），由引擎在同事务创建/attach 目标后调用冲销原语写对应事实并带原边结构化锚。
4. **结构化身份与幂等（对齐 D5/R-SF-08）**：新事实身份由 `edge_kind`、`reverses_edge_id`、`biz_ref_type/biz_ref_id`（如尚未落码则 S9-0 先补齐/阻断）+ 7 元组幂等键确定；同单重放返回既有结果；`derive_key` 的 `#red:`/`red:`/`counter:` 仅作 legacy 兼容读取，不得新增前缀约定或作为映射表 join 依据。
5. **逆向数量守恒**：单笔与累计红字/部分冲销量不得超过可冲数量；可冲量由唯一 `doc_flow_metrics` 按边事实取号计算（normal 正、red_ink 负、reversal 反号等等价口径，见 §5.5）；超量 fail-closed 整单回滚。
6. **退货正向契约**：退货源/目标为正数量独立单据；必须带原单引用并满足可退量守卫（`Σ已退 ≤ 原交付/可退基准 − 已红字/冲销量`）；退货下游规则只消耗退货源自身数量和自身池，不回写原正向池；追溯通过 `/trace` 实时投影展示“原单→退货链→红字/贷项链”。
7. **有下游已消耗时逆向先预检**：preview 必须展示受影响原边、下游 active 边/单据、池前后余额与策略（阻断或显式强冲），默认不隐式级联/删除下游事实；写路径失败必须回滚，不留半成品目标单。
8. **无负价/负量输入歧义**：退货/红字数量字段始终取正数量，符号/边型由规则 `edge_kind`（D7）与冲销原语决定；普通派生仍拒绝 `qty <= 0`。
9. **校验 fail-closed**：目标 BO 未声明/未正确声明 `doc_effect.reversal` 元数据 / 类型不匹配 / 缺少原边或原单引用 / 超量超退 / 非法 `edge_kind` / 结构化身份缺失 / 规则冲突时，发布或运行期拒绝并给稳定错误码与 `fix_hint`。
10. **simulate/preview 零写入**：展示拟写边（kind/sign/quantity/结构化锚）、原边净额变化（追加补偿、不原地改）、目标单据草稿字段、池前后值、下游影响、可退量/守恒结果与 warning；不插目标/边/取号。
11. **权限、审计、UI 与兼容**：沿用源读+目标创建+冲销权限，审计含 actor/tenant/规则版本/原边/新单/数量/档位/结构化锚；工作台支持红字策略/退货来源守卫配置与预览追溯；既有规则默认 normal 行为不变，边表既有列语义不变，迁移可回滚。
12. **单一公式与投影边界（对齐 G5/R-SF-07/§7.4.3）**：`doc_flow_metrics` 是唯一数量/累计公式实现；视图/引擎/对账/追溯/preview 全部引用；`/trace` 实时只读不落物化快照，性能优化仅允许同引擎可重建投影。

---

## 2. 现状事实与缺口

| 事实 | 现状（代码/测试） | 缺口 |
|---|---|---|
| 冲销三档 | `doc_flow_reversal.py` 实现 A/B/C；`test_doc_flow_reversal_all.py` 54 passed | 无规则层声明；A 档现状仍原地 `status='reversed'` 并级联红字子边（违背 R-SF-03/04）；红/反向边仍靠 `red:`/`counter:` 前缀，未写结构化 `edge_kind`/`biz_ref_*`（违背 G3/R-SF-06/08），S9-0 须登记为先决缺口 |
| 正向派生 | `doc_flow_derive_engine.py` / `doc_flow_batch_engine.py` 拒绝 `qty <= 0`，注释指向 Phase 2 冲销入口 | 无 `red_adjust/red_ink/counter` 分支；退货正向规则缺少统一来源引用/可退量守卫契约 |
| 规则字段 | `doc_flow_rule.yaml` 有类型映射、selection/sort/aggregation/form_services/hook 等 S7 能力 | 无 D7 的 `edge_kind/direction/idem_key_fields`；无红字档位/锚策略、无退货来源/可退量守卫字段 |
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
| **S-RR-01 取消/全额冲销（A 档）** | 取消/冲销入口（只经冲销原语/统一 helper）；规则层仅 preflight/追溯 | 无（原目标保留，按业务取消态；边历史不改） | **目标模型**：追加 `edge_kind='reversal'` + `reverses_edge_id` 事实反号归零，原边保持 active，不级联改红字子边（D3/R-SF-03/04）；legacy `status='reversed'` 仅兼容适配器只读 | 原边仍 active 但净额归零；源行未结量恢复；重新派生可建新 normal 边 | 仅 active 且未被全额补偿的原边可冲；重复冲销幂等；下游 active 影响预检必须展示；legacy/目标双口径验收对照 |
| **S-RR-02 部分冲销/财务反向调整（B 档）** | 冲销原语 `counter` 语义；作为部分冲销/财务调整例外，不作为物理退货默认路径 | 调整/红字类目标单（评审按域确认） | 追加 `edge_kind='counter'`（`direction=reverse`）事实，数量=本次调整量，带 `reverses_edge_id`/结构化 `biz_ref_*` 锚；原边保留；不依赖 `counter:` 前缀识别 | 累计 counter ≤ 原边可冲量；净额按统一 sign 函数扣减 | 原边 active；累计超量拒绝；同单重放幂等；领域需显式登记才用 B 档 |
| **S-RR-03 红字调整（C 档）** | 冲销原语 `red_ink`；规则 `edge_kind=red_ink,direction=reverse` 可同事务创建红字/贷项目标单后调用 | 红字发票/贷项单等目标单据 | 追加 `edge_kind='red_ink'`、`quantity_sign='red'` 事实，数量为正调整量；带 `reverses_edge_id`/结构化 `biz_ref_*` 锚；`derive_key` 仅兼容别名 | 净额 = 统一 sign 函数聚合（现口径等价 `Σ active normal − Σ active red`，含 reversal 取反） | 可冲量 = metrics 按边事实计算；超红拒绝；同红字单重放幂等；红字边不可当 normal 重复派生 |
| **S-RR-04 撤销误红字** | 对红字事实追加补偿（目标 `reversal` 反号；legacy 兼容读取红字边 reversed） | 无 | 追加 `reversal` 指向红字边、按 sign 取反归零；不改原红字边 | 被调整数量恢复 | 仅撤销红字事实自身，不误冲原 normal 边；重放幂等；审计记录反向原因 |
| **S-RR-05 冲销后重派/取消后重开** | S-RR-01/02/03 + normal 规则重跑 | 新目标单据（如允许） | 仅统计未补偿净额/有效事实（`reversal` 反号）；legacy reversed 由兼容 adapter 排除 | 源未结量恢复后按统一 metrics Σ 重新分配；不得超源数量 | 重派 normal 规则必须新建边（不复活旧边）；旧目标同幂等键拒绝/返回；取消态是否允许重派由域状态机决定 |
| **S-RR-06 退货独立正向开单** | `edge_kind=normal`（正向；`flow_direction` 派生）规则（退货交货/退货申请等），来源引用原单 | 退货交货/退货单（方案 A 类别 `return`）或域内退货正向单 | 正常 `normal` 正向边（退货源→退货目标），带结构化来源引用；**不写逆向/补偿边、不改原正向边** | 退货单自身池；KPI/追溯按原单引用关联；不恢复/不扣减原正向池（除可退量守卫累计） | 必须带原单/原行引用（`origin_ref_required`）；累计已退 ≤ 可退量（`returnable_guard`）；同源超退拒绝；同退货单结构化幂等 |
| **S-RR-07 退货下游链路与贷项** | 退货单作为新源：`normal/forward` 规则（退货收货→检验等）；贷项/红字用 `edge_kind=red_ink,direction=reverse` 从原发票/退货单触发 | 退货收货/检验单/贷项红字单 | 退货链 normal 边连接退货源与下游；红字链按 C 档追加 red_ink 补偿事实连接原发票/原边（结构化锚） | 退货链只消耗退货源自身数量；红字边只抵原正向/可冲口径；不双扣原正向池 | 退货源类别/数量必须符合；红字目标必须声明红字语义；追溯显示“原单→退货链→红字链”；禁止自动循环回指原池 |
| **S-RR-08 换货/重发** | 退货正向链路 + 新正向发运/发票链路 | 新发运/发票 | 新旧链独立边集；不自动相互冲抵 | 换货新单消耗新池/订单剩余量；不得自动冲销原单的其他下游边 | 禁止规则自动循环触发（A→B→A）；由业务显式发起新单；预览/追溯展示关联链 |
| **S-RR-09 下游已消耗时红字/冲销** | preflight 必检；写路径默认策略见 Q-RR-03 | 无/按策略 | 默认阻断；显式策略下只能追加补偿事实（不得原地改/级联删既有事实）并记录 warning | 阻断时不改任何边/池；允许时同事务全有或全无 | 返回阻断清单（下游单据/边/数量），不允许静默降级 |

### 3.2 关键行为细则

1. **事务边界**：`edge_kind=red_ink|counter`（逆向流向由 `edge_kind` 推导，不覆写既有 `direction` push/pull）的派生必须在单事务内完成：源校验 → 目标单据创建/attach → 取号 → 调冲销原语追加补偿/红字/反向事实（结构化身份/锚）→ 统一 metrics Σ/守恒校验 → create_hook；任一步失败整单回滚（目标单、边、取号状态均不残留）。A 档取消/全额冲销沿用冲销入口（目标模型追加 reversal；legacy 仍经兼容 adapter）。
2. **who writes what**：目标单据字段与头行创建继续复用派生引擎/`target_data`/form_services/map_hook；事实边写入只能经 `doc_flow_reversal` 原语或统一 helper（唯一写入口），规则/hook 不得直接 INSERT/UPDATE 边表；`create_hook` patch 禁止改 `quantity_sign`、`edge_kind`、`reverses_edge_id`、`biz_ref_type/biz_ref_id`、`status`、池字段。
3. **结构化身份、锚与幂等（对齐 D5/R-SF-08）**：
   - 目标模型：新事实写 `edge_kind` + `reverses_edge_id`（补偿/红字/反向指向原边）+ `biz_ref_type/biz_ref_id`（业务权威锚，如红字/调整单）+ 规则/7 元组幂等键；同一业务锚重放命中既有结果；
   - `rule_id` 不允许再承载 `#red:` 语义后缀、`derive_key` 的 `red:`/`counter:` 前缀仅作为 legacy 兼容读取映射，禁止新增前缀或作为聚合 join 键（违反 G3/R-SF-08）；
   - 若 `biz_ref_*` 列尚未在边表落地，S9-0 必须先决定并走 additive 迁移补齐或明确阻断 S9-2 新写入；不得以“继续用前缀”作为临时默认方案；
   - 同一新单对同一原边重复提交返回既有结果；不同新单允许产生多笔（各自受累计守恒限制）。
4. **逆向守恒公式（单一实现）**：由 `doc_flow_metrics` 唯一计算，默认候选口径为对同原边（或同源行+同池）：
   - 统一签名的有效净额：`net = Σ signed_qty(e)`，其中 `signed_qty` 按 edge_kind/quantity_sign/reversal 规则一次定义（normal 正、red_ink 负、reversal 取反、legacy status reversed 仅在兼容 adapter 排除）；`reversible_qty` 由该净额基线减去已红字/已反向占用（具体公式注册于 metrics，视图/引擎/对账/追溯均引用同一实现）；
   - 任一笔 `qty <= 0`、`> reversible_qty` 或精度越界拒绝（错误码见 §4.3）；口径与锚分摊见 Q-RR-02；
   - 禁止在 preview/engine/view 中再复制公式（G5/R-SF-07）。
5. **退货可退量守卫**：
   - 退货正向源/目标必须携带原单引用（`origin_doc_type/id/line_id` 或 D5 结构化引用），缺失拒绝；业务原单引用与边身份二选一作为规则权威，不得双写冲突；
   - 累计已退量由 `doc_flow_metrics` 按退货正向规则 normal 事实（排除补偿/撤销）汇总；`used` 只能来自边事实（D4：边存分配量），业务基准 `base_qty` 来自原单行，不得用目标行数量代替分配量；
   - 可退基准默认 = 原交付/销售数量 − 已红字/已冲销量（若业务规定以原交付量为基准，红字不再二次扣减，由 Q-RR-04 冻结）；
   - 退货单不改变原正向池；原池的未结量、逆向/红字口径不受物理退货影响。
6. **已耗尽/恢复**：A/C/B 冲销后重新计算未结量，必须由边/视图聚合得到，禁止在源行做增量扣减；重派规则按 `doc_flow_derive_engine` 现有 Σ 校验重新判断。
7. **不产生负库存/负数量**：所有规则输入数量取正；`edge_kind='red_ink'|'counter'|'reversal'` 与 `quantity_sign='red'` 仅由冲销原语写入，规则/普通派生（含退货正向）始终写 `quantity_sign='normal'`、`edge_kind='normal'`，且不得用 `status` 表达补偿。
8. **回环防护**：同事务维护已访问 `(rule_id, source_bo, source_id)` 链；若退货下游规则/红字规则再次指回原正向池/原规则造成自动循环，预检给 `DOC_FLOW_REVERSAL_LOOP`/`DOC_FLOW_RETURN_LOOP` 风险，写路径默认拒绝（除非显式白名单规则，白名单评审后另定）；业务显式新建单不受循环限制。
9. **币种/金额**：数量守恒/可退量守卫优先；红字金额反向沿用原边金额/币种，部分红字按比例或显式金额字段映射（口径与尾差见 Q-RR-05 / S8-01）；金额不一致必须给出 warning 或守恒违规，不静默取整。

---

## 4. 规则契约增补（additive，评审冻结）

> 字段名与默认值为目标契约；落码时同步 `meta/schemas/doc_flow_rule.yaml`、store/normalize/hash、migration、字段守卫与 `platform_baseline`/seed/customizing 兼容。

### 4.1 建议字段（对齐 D7 + 元数据模型驱动）

> **口径冻结（v2.4 修正）**：
> 1. `doc_flow_rule.yaml` **既有 `direction`（push/pull 转单方向）保持不变**，不得改为 forward/reverse；逆向流向由 `edge_kind` 推导（`normal=正向`，`red_ink/counter/reversal=逆向`），API/UI 如需方向展示使用派生只读 `flow_direction`，不落库。
> 2. 以 D7/R-SF-10 的 `edge_kind`/`idem_key_fields` 为规则语义真源，**不新造平行的 `flow_kind/reversal_tier` 两套落库字段**；`flow_kind` 仅可作 `edge_kind` 的 UI 派生别名。
> 3. 所有新增字段必须进 `doc_flow_rule.yaml`（类型/枚举说明/描述/UI hint）、store/normalize/hash、校验、迁移、字段消费者守卫、seed/基线、Customizing 包、diff/XML/UI；禁止只落存储无消费者。

| 字段 | 类型/默认 | 语义与约束 |
|---|---|---|
| `edge_kind` | enum：`normal`（默认）/`red_ink`/`counter` | 规则语义真源；`normal` 覆盖正向派生与退货正向；`red_ink`/`counter` 创建红字/调整目标并调冲销原语写对应事实；取消/全额冲销不建目标，不走规则 `edge_kind` 创建；枚举 owner 复用平台常量/元数据，不在 Vue/服务各维护一份 |
| ~~`direction`~~（不新增/不改） | 既有 enum `push`/`pull` | 保持现状（下推/拉取方向）；不要用于表达逆向；逆向流向由 `edge_kind` 推导 |
| `reversal_anchor` | enum：`explicit`/`auto`，默认 `auto` | 仅 `edge_kind=red_ink|counter` 有效；`explicit` 由 payload 提供 `original_edge_id/original_doc_id`；`auto` 按 Q-RR-02 同源行/池唯一匹配有效原边；不得混用未冻结语义 |
| `idem_key_fields` | list（D7 既有规划） | 规则声明的结构化幂等键字段；与 `biz_ref_type/biz_ref_id`/7 元组配合，不依赖 `derive_key` 前缀；字段必须存在于源/目标 BO 元数据；S9-0 核对落码 |
| `origin_ref_fields` | dict：如 `{doc_type: field, doc_id: field, line_id: field}`（字段名均由 BO YAML 存在性/类型校验） | 仅 `edge_kind=normal` 退货正向规则可声明；定义原单/原行引用映射；空=不启用退货来源守卫；取代无字段绑定的布尔开关 |
| `return_base_field` | string（源/原单行数量字段名） | 声明可退基准取自哪个元数据字段（必须存在于原单/目标 BO 元数据且为数量类型）；与 `origin_ref_fields` 搭配启用可退量守卫；无声明不得隐式猜列名 |

> 说明：A 档全额冲销/取消仍走冲销入口（目标追加 reversal 补偿，legacy 兼容），不通过规则创建；规则层仅提供 preflight/追溯。红字目标单创建与冲销写边由引擎同事务编排，规则/hook 不写边。
> **元数据充分消费**：规则校验/引擎不维护“支持红字/退货的 BO 白名单”；目标能力从 BO 的 `doc_effect.reversal`（`to_state/from_states/faces/primitives/ref_field/create_document`）、`type_definitions.reversal_type_id`、`doc_flow.pools`、`document` 画像等 YAML 元数据解析；声明缺失/不匹配 fail-closed。

### 4.2 发布校验（`doc_conversion_contract` / `doc_flow_rule_validation` 增补）

| 编号 | 校验 | 拒绝错误码（目标） |
|---|---|---|
| V-RR-01 | `edge_kind` / `reversal_anchor` 取值合法且匹配（`normal` 不得带逆向锚/逆向目标；既有 `direction` 按 push/pull 原校验不变） | `DOC_FLOW_RULE_INVALID` |
| V-RR-02 | `edge_kind=red_ink|counter` 时按目标 BO 的 `doc_effect.reversal` 元数据校验：`to_state/from_states` 与状态机一致、`faces`/primitives 支持所需档位、`ref_field` 有效、`create_document` 已声明；`type_definitions.reversal_type_id` 与类型映射一致；**不读 Python 白名单** | `DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED` |
| V-RR-03 | 退货正向规则 `origin_ref_fields`/`return_base_field` 声明完整：各字段在对应 BO 元数据存在且类型正确、引用可落原单行；类型由 `source_doc_type/target_doc_type/source_line_type/target_line_type` + `type_definitions` 元数据匹配（不硬编码 `"return"` 字符串）；未声明则守卫不启用 | `DOC_FLOW_RETURN_SOURCE_INVALID` |
| V-RR-04 | `edge_kind=red_ink` 时目标类型元数据（`type_definitions`/`doc_effect.reversal`）具备红字/贷项语义与红字锚能力（`ref_field`/`reversal_type_id`） | `DOC_FLOW_RED_DOC_REQUIRED` |
| V-RR-05 | `reversal_anchor=explicit` 时 payload 契约/字段映射可解析原边引用；`auto` 时源 BO 元数据可定位原边（源行/池键）；无法唯一解析拒绝 | `DOC_FLOW_REVERSAL_ANCHOR_MISSING` |
| V-RR-06 | 同一 `source_bo/target_bo/pool` 不得同时存在语义冲突的 normal 与 red_ink/counter 规则（需显式允许组合时登记）；`counter` 需登记例外 | `DOC_FLOW_RULE_CONFLICT` |
| V-RR-07 | 引用未知/禁用 hook、坏 form_services、坏 aggregation 等沿用 S2/S5/S7 现有校验 | 现有 `DOC_FLOW_*` 错误码 |
| V-RR-08 | S9 新写入路径不得依赖 legacy `status` 翻转/`derive_key` 前缀身份；若结构化身份列（`edge_kind/reverses_edge_id/biz_ref_*`）不可用则拒绝发布/阻断立项（单一事实合规门禁） | `DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED` |
| V-RR-09 | **元数据闭环门禁**：S9 新规则字段/指标声明必须已登记 schema/store/normalize/hash/校验/消费者/seed 基线/Customizing 包/diff/XML/UI；缺任一消费者或只存储不生效字段拒绝发布（防 G9/G10 伪元数据） | `DOC_FLOW_RULE_META_INCOMPLETE` |
| V-RR-10 | 指标配置（`doc_flow_metrics` 声明式元数据）校验：metric_code 唯一、filters/edge_kind/sign/basis/聚合 op 合法、公式依赖存在、输出标签/权限齐备；未知/非法配置启动与发布 fail-closed | `DOC_FLOW_METRIC_INVALID` |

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
| `DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED` | 结构化身份列（`edge_kind/reverses_edge_id/biz_ref_*`）或统一 metrics 不可用，无法按单一事实写新事实 | 零写入拒绝/阻断立项（禁止回退到 `derive_key` 前缀或 `status` 翻转） |
| `DOC_FLOW_RULE_META_INCOMPLETE` | S9 新字段/声明未完成 schema/消费者/包/UI 元数据闭环（V-RR-09） | 发布拒绝/阻断立项 |
| `DOC_FLOW_METRIC_INVALID` | 指标配置声明非法/未注册/缺少执行器或权限（V-RR-10） | 启动/发布拒绝，只读接口 fail-closed |

> 错误码需映射到 API 可信响应（沿用 `_ENGINE_ERROR_MAP`/`DocFlowServiceError`），禁止泄露内部 SQL/堆栈。

---

## 5. API / 引擎 / simulate / UI 契约

### 5.1 引擎

- `doc_flow_derive_engine`：按规则 `edge_kind`（不新增/不改 `direction`）分支；逆向规则调用共享冲销 helper 完成目标创建/attach + 原语追加 `red_ink/counter`（及 reversal）事实 + 统一 metrics 守恒校验；`normal` 退货规则按 `origin_ref_fields/return_base_field` 元数据声明校验原单引用与可退量后写 normal 边；目标能力/状态迁移从 `doc_effect.reversal`/`type_definitions`/BO YAML 元数据读取（无 BO 白名单硬编码）；`DeriveResult` 增加 `reversal`/`return` 区块（edge_kind、flow_direction 派生、original_edge_id、new_edge_id、structured_ref、idempotent、pool_before/after、downstream_blockers、returnable_before/after、warnings）。
- `doc_flow_batch_engine`：支持批量红字调整（按原边/源行分组，累计守恒与幂等逐项校验，任一失败整批回滚）与退货正向批量（按原单累计可退量守卫）；保留 S7 `sort_by/aggregation/form_services` 的顺序语义（filter→sort→group→map→edge）；写入身份/符号/状态一律通过统一原语+metrics，不直接拼 `derive_key`。
- 取消/全额冲销：只经冲销入口/统一 helper；目标模型追加 `reversal` 补偿事实（原边不改、不级联），legacy `status='reversed'` 仅兼容 adapter 只读；preflight/追溯读取其预览能力。
- 事务：复用现有单事务回滚；取号失败/冲销原语异常/统一 metrics 校验异常/hook 异常均整体回滚；hook 禁止改事实身份/符号/状态/池字段。

### 5.2 只读预检与 simulate

- 新增/扩展只读接口（建议）：
  - `POST /api/v2/doc-flow/reversal/preview`：输入 `rule_id`、候选原边/源行、数量、`tier`/`anchor`；返回可冲量、原边将变化、拟写边（kind/sign/qty/anchor）、目标字段草稿、池前后余额、下游阻断清单、warnings；
  - `POST /api/v2/doc-flow/returnable/preview`：输入退货规则/原单/原行/数量；返回可退基准、累计已退、本次可退/超退阻断、引用校验结果、warnings；
  - 现有 `POST /api/v2/doc-flow/rules/simulate`：`edge_kind=red_ink|counter`（逆向流向由 `edge_kind` 推导，不覆写既有 `direction` push/pull）展示红字/逆向边计划与守恒结果；退货正向展示 normal 边计划与可退量校验结果；**零写入**（不写目标、不写边、不取号）。
- 权限：需源 BO 读 + 目标 BO 创建 + 红字/冲销操作权限（按服务层与 API 双重校验）；跨租户返回拒绝。

### 5.3 管理/工作台

- 规则编辑：增加 `edge_kind/reversal_anchor/idem_key_fields` 与 `origin_ref_fields/return_base_field` 控件与说明（控件/枚举/文案由 `doc_flow_rule.yaml`/contract/BO 元数据驱动；`flow_kind`/`flow_direction` 仅派生显示，不落库；既有 `direction` push/pull 标签不变）；非 normal 规则显示“红字/逆向调整”标识，声明了退货映射的规则显示“退货正向/可退量守卫”标识；
- 试算面板：展示逆向档位、原边、可冲量/本次/剩余、池前后、下游阻断、幂等预判；退货场景展示原单引用映射结果、可退量/本次/剩余；
- 追溯页：原单→退货正向链（normal 边）与红字/补偿边链接均可见，聚合口径由 metrics 统一返回（含 edge_kind/结构化锚）；支持从原边跳转冲销/红字单；`/trace` 实时只读无快照；
- 校验提示：所有 V-RR 错误给出面向业务的可执行 `fix_hint`（hint 文本/字段选项来自 schema/contract 元数据，不在组件内双份维护）。

### 5.4 审计

写入审计（复用既有 `audit_logs` 结构，additive 字段或 details）至少包含：`actor`、`tenant_id`、`rule_id`、`rule_version`、`edge_kind`、`flow_direction`（派生展示，非规则字段）、`original_edge_id`、`target_bo/id`、`structured_ref`、`origin_ref`、`qty`、`idempotent`、`before_hash/after_hash`。预检/模拟不写审计（或仅按访问日志策略记录只读）。

### 5.5 通用累计已 xx 统计契约（Cumulative Metrics）

**定位**：把“累计已耗/已退/已红字/已冲销/已对账……”统一为 DocFlow 边事实上的**只读指标查询能力**，避免 preview、派生引擎、列表页、追溯页各写一套 SQL/公式；本能力只读，不写边/单据，不引入第二套事实源。

**既有基础（可复用）**

- `v_doc_flow_consumed_qty`：当前通用聚合视图，按 `(tenant_id, source_bo, source_id, source_item, pool)` 输出 `consumed_qty = Σ(active normal) − Σ(active red)`；`doc_flow_service.list_sources`/`query_sources` 用其与源行数量相减得到未结量；`doc_flow_derive_engine` 的 `DocFlowState` 使用同一口径做 Σ 校验。**但 G5 指出公式仍在视图/引擎/对账/追溯多副本，S9-1 必须收敛到统一定义。**
- 派生引擎/冲销原语已有局部累计守卫（如红字/对冲前缀、可退/可冲比较），但未抽象为公共指标层。

**目标组件（元数据声明 + 通用执行器 + 只读 API）**

- **指标声明元数据**（S9-0 冻结形态）：`meta/config/doc_flow_metrics.yaml` 或 `doc_flow_metric.yaml` schema+seed，逐指标声明 `metric_code/display_name/description`、`filters`（edge_kind/quantity_sign/rule scope/status adapter）、`aggregation op`、`basis` 类型（source_line/origin_line）、公式依赖/符号函数、输出标签/权限；纳入 schema/seed 校验、Customizing `doc_conversion` 包与版本 diff，可选租户覆盖（整条快照）。
- `meta/core/doc_flow_metrics.py`：**只做通用校验器与聚合执行器**（解析声明→校验字段→生成/执行统一 SQL），禁止 `if metric == 'returned'` 之类域分支或硬编码 BO/列名；指标声明非法 fail-closed（`DOC_FLOW_METRIC_INVALID`）。
- 初版指标清单见下表，但“名称/公式/标签”以声明元数据为真源，代码不复制一份业务字典。

统一查询输入（`CumulativeQuery`）：

| 参数 | 说明 |
|---|---|
| `tenant_id` | 必填，租户隔离；平台基线 `0` 与租户覆盖按既有规则 |
| `metric` | 从指标声明元数据注册的 `metric_code`（初版：`consumed`、`red`、`reversed`、`counter`、`returned`、`reversible`、`returnable`；后续声明式扩展 `invoiced/received/reconciled`）；执行器按声明解释，无硬编码分支 |
| `subject` / `basis` | 统计主体：`source_line`（`source_bo/id/item/pool`，默认边视图维度）或 `origin_line`（原单类型/ID/行 + 可选类型元数据）；可带 `rule_id`/`edge_kind`/`flow_direction`（派生）/状态过滤 |
| `base_qty`（可选） | 基准量；可由源行/原单行适配器解析（按规则 `origin_ref_fields/return_base_field` 元数据映射）；`base_qty` 来自业务单据行，`used` 只能来自边分配量（D4） |
| `filters` | 默认统计“有效事实”（按 `edge_kind/quantity_sign/reversal` 签名聚合，不复用 `status` 语义）；legacy `status='reversed'` 仅兼容 adapter 排除；支持 `edge_kind`、`flow_direction`（由 edge_kind 派生）、`quantity_sign`、`date_from/to`（若历史能力就绪）；不跨租户/跨池串扰 |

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
    {"edge_kind": "normal", "flow_direction": "forward", "quantity_sign": "normal", "qty": 4.0},
    {"edge_kind": "red_ink", "flow_direction": "reverse", "quantity_sign": "red", "qty": 0.0},
    {"edge_kind": "reversal", "flow_direction": "reverse", "quantity_sign": "normal", "qty": 0.0}
  ],
  "excluded": {"legacy_reversed_qty": 0.0, "other_pool_qty": 0.0},
  "warnings": [],
  "as_of": "2026-12-22T12:00:00+08:00"
}
```

**指标定义（目标注册表，引擎/校验/UI 共用；唯一实现对齐 R-SF-07）**

> 下方全部基于同一个 `signed_qty(edge)` 投影函数：按 `edge_kind`/`quantity_sign`/`reversal` 一次定义符号（normal +、red_ink −、counter/reversal 按规则取反；legacy `status='reversed'` 仅在兼容 adapter 中排除）。`v_doc_flow_consumed_qty`、派生引擎 Σ、对账、`/trace`、preview/simulate 必须引用此实现或由其重写/替代，禁止各自保留公式副本（消除 G5 的 4 处复制）。

| metric | 计算口径（只读聚合边事实） | 典型用途 |
|---|---|---|
| `consumed` | `Σ signed_qty(e)` 按源行+池（对有效事实；现口径在无 reversal/counter 时等价 `Σ active normal − Σ active red`） | 列表未结量、Σ 校验、重派判断 |
| `red` | `Σ(edge_kind='red_ink' 的 signed abs qty)`（按原边/原单口径；以 `reverses_edge_id`/结构化 biz_ref 关联） | 累计已红字、超红校验、追溯/列表 |
| `reversed` | 追加补偿事实口径：`Σ(edge_kind='reversal' 且 reverses_edge_id=原边 的补偿量)`；legacy adapter 额外识别 `status='reversed'` 仅作历史兼容统计 | 累计已冲销/取消统计、审计展示 |
| `counter` | `Σ(edge_kind='counter' 的数量)`（按原边/原单口径；B 档规则例外） | 部分冲销/调整累计 |
| `returned` | 退货正向规则产生的 `edge_kind='normal'` 事实分配量，按 `origin_line`（结构化 biz_ref 或规则声明映射）汇总；排除 reversal 补偿/撤销 | 累计已退、可退量守卫、超退提示 |
| `reversible` | 由同一边投影基线 − `red` − `counter`（同原边/同源行可冲量，口径与 Q-RR-02/04 冻结对齐） | 红字/冲销 preview、超量校验 |
| `returnable` | `base_qty − returned`（`base_qty` 来自业务单据行，可选按域扣减已红字/冲销，冻结后参数化） | 退货 preview、列表“可退”、超退校验 |

**原单行维度（`origin_line`）绑定契约**

- **优先使用 D5 结构化身份**：若边表按 single-fact 补齐 `biz_ref_type/biz_ref_id`（S9-0 核对/迁移），退货正向事实在写边时即携带来源原单行引用，`returned` 直接按结构化引用聚合，不依赖目标表 JOIN，也不新增影子引用表（对齐 D5/G3/R-SF-08）；
- 若 `biz_ref_*` 暂未落码且 S9-0 未批准 additive 迁移：不得以 `derive_key` 前缀或目标行重复引用充当第二身份；只能由规则声明唯一权威的 `origin_ref_fields` 业务映射并明确标为临时兼容（带下线条件），且业务原单行仍是来源控制真源；
- 若某域无法无歧义解析原单行（跨表、按批次/合并），必须由规则显式声明口径并在 preview 返回 `basis_unresolved` warning/错误，禁止静默按单头或全局汇总；
- 同源多池/多退货规则必须分别统计并在 `breakdowns` 分桶，不能把不同池、不同退货流程的已退量混加（除非规则配置显式合并维度）。

**API 与消费方**

- 只读接口（建议）：`POST /api/v2/doc-flow/metrics/query`（或详情 `GET .../metrics?metric=...`），权限 = 对 `subject/source` BO 读；支持批量 `subjects` 供列表/追溯页一次查询，返回统一 envelope；不写库、不取号、不写审计（按普通只读访问策略）。
- 所有消费方必须复用同一能力，禁止复制公式（R-SF-07）：
  - `list_sources/query_sources` 继续返回 `consumed_qty/open_qty`，并新增/可选返回 `used/remaining/breakdowns`（数据由 metrics 单一实现提供）；
  - `simulate/preview` 展示 `returnable`/`reversible` 及各桶 breakdown；
  - `DocFlowRuleWorkbench`/追溯页统一调用 metrics 查询展示“累计已退/已红字/已冲销/可退/可冲”；`/trace` 实时只读，不落快照、不建跨请求缓存（§7.4.3）；
  - 运行期校验（`origin_ref_fields/return_base_field` 可退量守卫/`reversible` 守恒）与展示使用同一口径，避免 UI 与落库判定不一致；
  - `v_doc_flow_consumed_qty` / 派生引擎 `DocFlowState` / 对账 / 追溯视图在 S9 中必须收敛到 metrics 同一 SQL/符号函数（允许薄 wrapper 兼容旧字段），并在 S9-1 提交收敛证据；
  - 指标声明的新增/修改必须经 V-RR-10 校验与 Customizing 包/版本审计，不能通过租户脚本或任意 SQL 注入公式（代码扩展只读注册表）。
- 性能：按 §5.6 执行（覆盖索引、批量聚合、禁止 N+1、查询计划/压测门禁）；数量口径统一 Decimal/浮点 EPSILON（沿用现有 `_QTY_EPSILON`）。

---

### 5.6 性能风险与约束（强制评估）

**结论：有性能风险，且主要来自“边表全表聚合 + 原单维度 JOIN + 批量 N+1”，必须在 S9-1 用 EXPLAIN/压测验收，不得等上线后补。**

| 风险 | 现状/原因 | 影响 | 约束与缓解 |
|---|---|---|---|
| 视图全表聚合 | `v_doc_flow_consumed_qty` 对 `doc_flow_edges` 按 `tenant_id/source_bo/source_id/source_item/pool` 聚合；现有索引 `idx_doc_flow_source(source_bo, source_id, status)`、`idx_doc_flow_edges_src(source_bo, source_id, source_item, status)` 均未覆盖 `pool/quantity_sign/quantity/tenant_id`，聚合需回表/扫描 | 边表增长后 `list_sources`/metrics 查询线性变慢，列表 COUNT + 分页双重聚合 | 新增覆盖索引 `(tenant_id, source_bo, source_id, source_item, pool, status, quantity_sign)`（或按 EXPLAIN 调整列序）；`list_sources/query_sources` 的 JOIN 必须带 `tenant_id` 谓词（现有 JOIN 缺 `c.tenant_id`，存在跨租户串数据与聚合无法裁剪风险）；发布前对典型 SQL 跑 `EXPLAIN QUERY PLAN` 断言命中索引 |
| 未结量过滤无法走索引 | `list_sources` 使用 `LEFT JOIN 视图 + (s.qty - COALESCE(c.consumed,0)) > 0`，筛选取决于聚合结果 | 源表大时需扫描大量源行再聚合/过滤，分页前代价高 | 首期加覆盖索引并压测；若仍超预算，改为“源表筛选/分页后按页批量查消耗”或维护受事务保护的消耗汇总表（禁止脱离写路径缓存导致漂移）；`COUNT(*)` 与分页分开优化 |
| 逆向/红字身份索引 | 现状冲销原语用 `derive_key` 前缀（`counter:`/`red:`）查询；按单一事实目标应改用结构化 `(reverses_edge_id, edge_kind, biz_ref_type, biz_ref_id)`；现有索引无这些列（也无 `derive_key` 索引） | `reversible/returnable/red/reversed` 逐原边聚合全表扫描 | 目标索引按 D5 结构化列建（`reverses_edge_id/edge_kind/biz_ref_*` + tenant/pool/status 组合），迁移 additive `CREATE INDEX IF NOT EXISTS`；legacy 前缀仅兼容查询并带下线计划，不新增前缀约定；按实际 SQL 验证 EXPLAIN 命中 |
| 按原单行维度 JOIN | 优先走 D5 结构化 `biz_ref_*` 直接聚合退货 normal 事实；若暂用规则 `origin_ref_fields` 映射，目标表异构、原单引用字段通常无索引 | 大表 JOIN 全扫、每行查询成 N+1 | S9-0 优先评估结构化引用落码；若必须临时用目标表映射，规则发布校验要求 origin 字段存在/索引可由域迁移提供，批次一次 IN 聚合禁止逐行 SQL；无法解析时 fail-closed 不静默全表兜底 |
| 批量/列表 N+1 与参数上限 | 列表/追溯/试算逐 subject 逐行查询会放大 IO；SQLite 变量上限约 999 | 页 50 行 × 多次聚合、导出/批量场景严重变慢 | `metrics/query` 必须批量聚合一次 SQL（或分块 ≤500 IN），接口层禁止循环调用单行查询；全表批量/导出走异步或分页 |
| 写事务与大查询争锁 | SQLite 单写者；派生事务内执行复杂指标聚合/视图 JOIN 会延长写锁 | 并发派生成串行等待/超时，重试放大 | 写路径优先用行级/索引范围 Σ（已有 `DocFlowState` 思路），避免事务内全表/跨原单大 JOIN；先只读预检聚合再短事务写入；慢查询日志/压测纳入 S9-1/S9-3 门禁 |
| 数据无限增长（append-only） | 边表只增不删；未来历史 `as_of` 查询会引入时间范围扫描 | 视图/指标随时间线性劣化 | 首期 metrics 仅当前状态快照（不承诺历史 as_of）；建立容量/行数基线（如 10 万/50 万边）并压测 p95；超阈值再评估归档/汇总表/按日期分区（SQLite 优先汇总表，需写路径同事务维护） |

**通用约束（S9 所有切片）**

1. `metrics/query`、`list_sources`、`query_sources`、preview 的聚合 SQL 必须有 EXPLAIN 断言与压测记录（边表小样本 + 合成大规模），不新增明显全表扫描的常规路径。
2. 禁止 N+1；批量 subject 一次查询聚合，IN 分块 ≤500；返回 `breakdowns` 不重复展开全表。
3. 跨租户/跨池隔离必须在 SQL 谓词中显式存在（`tenant_id` + `pool`），既防串数也助索引裁剪。
4. 索引/迁移只能 additive（`CREATE INDEX IF NOT EXISTS`），不得改边表列语义；新索引纳入 migration_lint/metadata_gate 与性能用例。
5. 若汇总表方案入选，只能作为同一 `doc_flow_metrics` 引擎生成的**可重建投影**（对齐 single-fact §7.4.3），不得作为写入校验的唯一依据/第二事实源；必须提供重建命令与一致性校验；`/trace` 必须保持实时只读，禁止物化快照/跨请求缓存，禁止在 trace 路径引用未校验缓存。

**错误/告警（目标）**

- `DOC_FLOW_METRIC_UNKNOWN`：未注册指标名；
- `DOC_FLOW_METRIC_BASIS_UNRESOLVED`：原单行/基准量无法解析（缺映射、跨表冲突、多义）；
- `DOC_FLOW_METRIC_OVER_BASIS`：运行期写入校验 `used > base_qty`（数量守恒/超退/超红统一拦截）；
- 只读展示场景可降级为 `warnings`（`basis_unresolved`），但写路径校验必须 fail-closed。

---

## 6. 实施切片（S9 候选，评审后启动）

| 切片 | 范围 | 关键文件 | 退出条件 |
|---|---|---|---|
| **S9-0 冻结与守卫（含单一事实 + 元数据模型先决评估）** | 评审冻结 Q-RR-01..09；冻结 `edge_kind` 规则语义（既有 `direction` push/pull 不改、`flow_direction` 仅派生）、`origin_ref_fields/return_base_field`、指标声明元数据格式/位置；拉齐 single-fact R-SF-03/04/06/07/08 与元数据缺口（D7 `direction` 命名冲突、`doc_effect` 全量声明消费、字段消费者/包闭环）并明确前置/阻断 | 本 spec、single-fact spec 对照清单、`doc_flow_rule.yaml` 规划、`doc_flow_rule_fields.py`、指标元数据 schema 规划 | 字段/错误码/场景矩阵评审通过；单一事实与元数据缺口清单及迁移/阻断结论明确（V-RR-08/09、AC-RR-17/18）；无运行代码改动 |
| **S9-1 逆向预检、校验与通用累计指标** | 规则校验 V-RR-01..10；只读 reversal preview + returnable preview + simulate 扩展（零写入）；落指标声明元数据（`meta/config/doc_flow_metrics.yaml` 或 schema/seed）+ 通用执行器 `doc_flow_metrics.py`（初版 `consumed/red/reversed/counter/returned/reversible/returnable`，统一签名/envelope/批量，无域硬编码）；收敛 `v_doc_flow_consumed_qty`/引擎 Σ/对账/追溯公式副本；权限 helper | 指标声明元数据（新）、`doc_flow_metrics.py`（新）、`doc_flow_rule_validation.py`、`doc_flow_service.py`、`doc_flow_api.py`、`doc_flow_reversal.py` 只读封装、相关 view/engine/reconcile 收敛点 | 非法规则/指标配置拒绝；preview 覆盖 A/B/C、可退量与下游阻断；metrics 各指标/空值/跨池/批量/零写入一致；公式副本消除证据；声明元数据可校验/可打包；`/trace` 无快照/缓存；simulate 零写入；单测/API/权限测试通过 |
| **S9-2 声明式红字/部分调整派生** | 仅落已声明字段：D7 `edge_kind/idem_key_fields` + `reversal_anchor`（不改既有 `direction`）落 `doc_flow_rule.yaml`/store/normalize/hash/迁移（下一编号 additive，不动边表原有列；D5 `biz_ref_*` additive 先决按 S9-0 结论）；同步字段消费者守卫/seed 基线/Customizing 包/版本 diff/XML/UI；引擎逆向分支消费 `doc_effect`/`type_definitions` 元数据同事务创建目标并调用冲销原语追加事实；禁止依赖 legacy status 翻转/前缀身份/BO 硬编码 | `doc_flow_rule.yaml`、`doc_flow_rule_store.py`、`doc_conversion_contract.py`、`doc_flow_rule_fields.py`、`doc_flow_derive_engine.py`、`doc_flow_batch_engine.py`、Customizing/seed/UI 相关、新迁移 | 同事务回滚测试；C(及登记例外 B) 结构化 identity/锚正确；重放幂等；超量/超红/循环拒绝；字段元数据/消费者/包/diff 闭环（V-RR-09）；无 status 翻转/无新前缀依赖/无 BO 白名单；旧 normal 规则零回归 |
| **S9-3 退货独立正向与试点** | 方案 A 退货正向链路（销售退货交货→退货收货/检验等）规则化试点；规则声明 `origin_ref_fields/return_base_field` 元数据（字段存在/类型校验，不硬编码列名/类别字符串）与可退量守卫；贷项红字从退货/发票触发；换货链路不自动互冲 | 试点域 `platform_baseline.yaml`、退货/下游 wrapper（如有 flag）、测试 | 退货只写 normal 正向边、不污染原池；超退/缺原单引用拒绝；类型/字段来自元数据校验；下游不双扣；与既有服务行为等价；灰度回滚路径测试 |
| **S9-4 UI 与收口** | 工作台字段控件/选项/`fix_hint`/类型下拉由 schema/contract/`type_definitions` 元数据驱动；preview/可退量面板、追溯链接、错误码提示；文档/索引/验收证据 | `DocFlowRuleWorkbench.vue`、`docFlowService.js`、Vitest/API 测试、文档 | 前端/后端测试通过；无 Vue 与后端双份枚举/硬编码文案；AC-RR 证据齐全；知识入口检查通过 |

---

## 7. 验收矩阵（AC-RR）

| 编号 | 场景 | 预期 |
|---|---|---|
| AC-RR-01 | 普通 normal 规则（含退货正向） | 仍拒绝 `qty <= 0`、不写 red/counter 边；既有正向/聚合/表单服务回归全通过 |
| AC-RR-02 | A 档取消/全额冲销 | 目标模型：原边保持 active，追加 `reversal` 事实且净额归零，不级联改红字子边；legacy 适配器兼容读取既有 `status='reversed'` 行为但新增路径不依赖；未结量/可重派正确；预检零写入 |
| AC-RR-03 | 部分冲销（B 档例外） | `counter` 边带原边/新单锚；累计可冲量正确；同单重放幂等；超量拒绝并回滚目标单；物理退货不走此路径 |
| AC-RR-04 | 红字调整（C 档） | `red_ink` 边 `quantity_sign='red'`；Σ 口径正确；超红拒绝；同红字单重放幂等；红字边撤销正确 |
| AC-RR-05 | 事务原子性 | 目标创建后冲销原语/守恒/create_hook 任一步失败，目标单/边/取号全部回滚，无残留 |
| AC-RR-06 | 发布校验 | 非法 `edge_kind/anchor/idem_key_fields/origin_ref_fields/return_base_field`、目标 `doc_effect`/类型元数据不支持、退货类型/字段不匹配、锚/原单引用缺失、规则冲突、结构化身份不可用均拒绝并给 fix_hint |
| AC-RR-07 | 下游阻断 | 下游 active 事实存在时 default 阻断并返回清单；不产生部分写入 |
| AC-RR-08 | 冲销后重派 | reversal/red_ink/counter 均按统一 sign 投影抵减，不重复计为正常消耗；重派不超源数量；旧结构化幂等键不复活旧边 |
| AC-RR-09 | 退货独立正向 | 退货单/边为正数量 normal 边；不写 counter/red、不改原正向边/池；必须带原单引用；累计超退拒绝并回滚 |
| AC-RR-10 | 退货下游与追溯 | 退货源下游 normal 规则只消耗退货自身数量，不双扣原正向池；追溯可见“原单→退货链→红字/贷项链”；无自动循环 |
| AC-RR-11 | simulate/preview | 预览红字边计划/可退量/池前后/下游影响/warning；DB 行数/边/取号/审计写零变化 |
| AC-RR-12 | 权限/租户/审计 | 缺源读/目标创建/冲销权限被拒 `DOC_FLOW_FORBIDDEN`；跨租户拒绝；写审计字段完整 |
| AC-RR-13 | 试点等价与回滚 | 试点域新旧实现输出/边/金额/数量一致；flag/配置回退后旧路径不变 |
| AC-RR-14 | 旧库兼容 | 既有 `doc_flow_reversal`/`doc_flow_edges`/API/规则/包/迁移测试全部通过；新迁移幂等可回滚 |
| AC-RR-15 | 通用累计统计 | 同一 `CumulativeQuery` 可返回 `consumed/red/reversed/counter/returned/reversible/returnable` 的 `base_qty/used/remaining/breakdowns`；列表/preview/追溯/引擎校验口径一致；跨池/跨规则/跨租户不串扰；批量查询无 N+1；只读 API 零写入；无原单映射时写路径失败关闭、展示给 warning |
| AC-RR-16 | 性能门禁 | `list_sources/query_sources/metrics/preview` 关键 SQL 有 `EXPLAIN QUERY PLAN` 命中覆盖索引证据；批量/列表查询为常数次 SQL（非 N+1）；合成大规模边表（≥10 万级）下 p95 达到冻结预算或给出可重建投影/分页优化方案；写事务内无跨原单全表聚合；`/trace` 无物化快照/跨请求缓存 |
| AC-RR-17 | 单一事实合规 | 新写入无 `status='reversed'` 原地翻转依赖、无级联修改红字子边、无新增 `derive_key` 前缀身份（legacy 仅适配器只读）；规则字段为 D7 `edge_kind/idem_key_fields`（既有 `direction` push/pull 不改）单一真源；公式仅 `doc_flow_metrics` 一处实现（旧副本已收敛）；`/trace` 实时只读无快照；hook 无法写边/身份/符号/池 |
| AC-RR-18 | 元数据模型驱动 | 所有 S9 新规则字段/指标在 YAML schema/seed/customizing/consumer guard/UI 完整闭环（V-RR-09）；目标能力/状态迁移/类型来自 `doc_effect.reversal`/`type_definitions`/BO 状态机元数据而非代码白名单；退货字段来自 `origin_ref_fields/return_base_field` 且校验存在/类型；指标定义来自声明元数据，执行器无域硬编码；无重复 `direction` 语义、无无绑定布尔伪元数据 |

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
| Q-RR-07 | 通用累计指标的注册/扩展边界：指标定义放 `meta/config/doc_flow_metrics.yaml` 还是 `doc_flow_metric` schema/seed？是否允许租户覆盖？ | 按元数据驱动原则：指标定义必须声明式（YAML/schema+seed，校验+打包+版本 diff），`doc_flow_metrics.py` 仅通用执行器；初版可平台基线文件+只读 API，是否租户覆盖按业务需求再开（若开则整条快照+校验+包）；禁止在 Python 硬编码业务指标公式/名称 |
| Q-RR-08 | 单一事实模型未落码项如何衔接：R-SF-03/04（reversal 追加补偿/不级联）、R-SF-06/08（结构化 edge_kind/biz_ref_*、derive_key 降级）、R-SF-07（公式单一实现）未完成时，S9 是“先补齐再落码”还是允许 legacy adapter 过渡？ | 推荐 S9-0 先明确缺口清单：以“新写入必须结构化/target 模型，legacy 只读适配”为底线；若 `biz_ref_*`/reversal 迁移无法在 S9-2 前完成则阻断 S9-2 写入，只落 S9-1 只读预览/metrics，禁止继续扩大 legacy 技术债 |
| Q-RR-09 | D7 `direction` 命名冲突如何冻结：`doc_flow_rule.yaml` 已有 `direction`=push/pull，新增逆向方向语义如何表达？ | 推荐：既有 `direction` 保持 push/pull 不动，逆向流向由 `edge_kind` 推导（API/UI 派生 `flow_direction` 不落库）；同步在 single-fact D7 注释中澄清或改名，避免“同一字段两种语义”；如确需显式落库字段应命名 `edge_direction` 且由 contract 强校验与 `edge_kind` 一致（不推荐双字段） |

---

## 10. S9-0 决策冻结与前置结论（2026-12-22，v2.5）

### 10.1 Q-RR-01..09 冻结结论

| 编号 | 冻结结论 |
|---|---|
| Q-RR-01 | **退货 = 独立正向 DocFlow**（正数量、`edge_kind=normal`、新池/新边）。物理退货默认不写 `counter`/`red`/`reversal` 边、不改原正向池/边；仅红字/财务调整走逆向档位。某域确需 B 档扣原池须单独登记例外（当前无登记）。 |
| Q-RR-02 | 红字/部分冲销锚定默认 **`explicit` 优先**（payload 提供 `original_edge_id`）；`auto` 仅在按同源行+池可唯一匹配 active 原边时允许，多原边必须显式清单，禁止静默 FIFO/分摊。实现见指标 `reversible`（`reversal_anchor` 规则字段于 S9-2 落地）。 |
| Q-RR-03 | 下游已消耗默认**阻断**并返回 active 阻断清单；不隐式级联/删除下游事实。强冲须显式 `force` + 独立权限 + 审计（S9-2 实现，本切片 preview 只读展示 `downstream_blockers`）。 |
| Q-RR-04 | 可退基准按原单行：`可退 = 原量(base_qty) − 已退(returned)`；已红字/冲销作为独立指标（`red`/`reversed`）联动展示，不隐式混入 `returned`。禁止只按单笔数量校验。 |
| Q-RR-05 | 数量守恒优先；红字金额按比例或显式映射，尾差服从 S8-01 冻结口径（当前 pending，不阻塞数量侧）。 |
| Q-RR-06 | 审计复用既有 `audit_logs` + `details` JSON，不新增表；字段集合按 §5.4（写路径在 S9-2/S9-3 落地）。 |
| Q-RR-07 | 指标声明**唯一真源 = `meta/config/doc_flow_metrics.yaml`**；`meta/core/doc_flow_metrics.py` 仅通用校验器/聚合执行器（无 `if metric == 'returned'` 域分支）；初版不开放租户覆盖/租户脚本，仅平台基线；后续如需租户覆盖走整条快照 + V-RR-10 校验 + Customizing 包。 |
| Q-RR-08 | 单一事实未落码项按 §10.2 登记：**S9-1 只读（预检/指标/模拟）先行**；**S9-2 新写入阻断**直至结构化身份前提完成，禁止回退依赖 legacy `status='reversed'` 原地翻转/级联或新增 `derive_key` 前缀身份。 |
| Q-RR-09 | `doc_flow_rule.yaml` 既有 `direction` 维持 push/pull 语义**不改**；流向统一由 `edge_kind` 推导为只读派生 `flow_direction`（`normal=forward`，`red_ink/counter/reversal=reverse`），不落库、不做第二字段。 |

### 10.2 单一事实前置缺口清单（S9-0 核对结果）

| 项 | single-fact 目标 | 现状（代码/Schema） | S9 衔接结论 |
|---|---|---|---|
| R-SF-03/04 追加补偿/不级联 | 原边保持 active，追加 `edge_kind='reversal'`+`reverses_edge_id`；不级联改红字子边 | `compensate_edge` 已追加补偿；但 `reverse_edge` A 档仍原地 `status='reversed'` 并级联红字子边 | legacy 仅兼容只读（metrics `reversed` 以声明式 `legacy_compat` 计入历史翻转，不写回）；S9-2 新路径禁止调用原地翻转/级联，不阻断 S9-1 只读 |
| R-SF-06/08 结构化身份 | `edge_kind`/`reverses_edge_id`/`biz_ref_type`/`biz_ref_id` + 7 元组；`derive_key` 降级 | 边表已有 `edge_kind`/`reverses_edge_id`，**缺 `biz_ref_type/biz_ref_id` 列**；`red_ink_edge`/`counter_edge` 未写结构化 `edge_kind`/`reverses_edge_id`，仍用 `rule_id #red:`/`rule_id` 后缀、`derive_key` 前缀 | **S9-2 新写入阻断**（`DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED`）；本次不擅自 additive 改边表列（须 single-fact 评审迁移）；S9-1 `returned/returnable` 因缺结构化原单引用 fail-closed 返回 `basis_unresolved` warning，不硬编码映射、不静默返回 0 |
| R-SF-07 公式单一实现 | 唯一 SQL/符号函数 | 视图 `v_doc_flow_consumed_qty`、`doc_flow_conversion._POOL_CONSUMED_SQL`、`doc_flow_reconcile._compare_view_sums` 三处复制 | S9-1 收敛：统一由 `meta/core/doc_flow_metrics.py` 的 `SIGNED_ACTIVE_SUM_SQL` 生成，schema 视图 / `pool_consumed` / 对账复算全部引用；`DocFlowState` 经 `pool_consumed` 间接同源 |
| D7 `direction` 命名冲突 | 规则语义真源 `edge_kind`/`idem_key_fields` | `doc_flow_rule.yaml` 已有 `direction`=push/pull；新字段尚未落 schema | 维持 `direction` push/pull；`flow_direction` 仅派生只读；`edge_kind` 等字段按 S9-2 additive 全链路闭环后落码（本切片不改规则 schema） |
| 指标元数据声明 | 声明式指标 + 通用执行器 | 新增 `meta/config/doc_flow_metrics.yaml` + `meta/core/doc_flow_metrics.py` | 7 个初版指标全部声明式；V-RR-10 校验（`DOC_FLOW_METRIC_INVALID`）覆盖唯一性/过滤器列白名单/度量/公式依赖/环检测；未知指标 `DOC_FLOW_METRIC_UNKNOWN` |

> 结论：S9-1 交付只读 metrics 查询 + 预检（零写入）+ 公式收敛证据；S9-2 声明式红字/部分调整派生须先完成 `biz_ref_*`/结构化身份的 additive 迁移评审与 legacy A 档切换，再启动。

---

## 9. 参考

- `meta/core/doc_flow_reversal.py`（三档冲销原语；legacy `status='reversed'`/前缀行为按本文 v2.3 审视作为兼容基线，目标对齐 single-fact D3/D5）
- `meta/core/doc_effect_validator.py`、`meta/schemas/type_definition.yaml`、`meta/schemas/doc_flow_rule.yaml`、`meta/schemas/delivery.yaml`（`doc_effect.reversal`、`reversal_type_id`、既有 `direction` push/pull、`doc_flow.pools` 等元数据 owner）
- `meta/core/doc_flow_derive_engine.py`、`meta/core/doc_flow_batch_engine.py`（正向派生、数量守恒、拒绝负数量）
- `meta/tests/service/doc_flow/test_doc_flow_reversal_all.py`（冲销 54 passed 基线）
- `docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md`（规则元数据/字段消费者/校验/包/工作台原则）
- `docs/specs/spec-doc-flow-single-fact-model-2026-11-05.md`（边事实/红字/退货回环原则）
- `docs/specs/spec-doc-flow-end-to-end-2026-11-05.md`（退货方案 A 与 G7）
- `docs/specs/spec-doc-flow-header-trace-2026-11-12.md`（`Σ正数 − Σ红字` 口径）
- `docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md`（规则 schema/校验/试算/工作台）
- `docs/specs/research-doc-flow-s8-evaluation-2026-12-22.md`（尾差/UoM/组织作用域/可视化门禁）

---

## 11. 待办细化方案（2026-12-22，规划稿；未落码）

> 细化范围 = TODO L25 当前未完成项：S9-2 前置（单一事实结构化身份 + legacy A 档）、S9-2 规则字段与逆向写路径、S9-3 退货正向、S9-4 UI、S9-1 三个非阻断补充、S8 四个 manual 门禁。
> 原则：迁移全 additive、幂等可回滚；先评审冻结再落码；写路径复用 `doc_flow_metrics` 严格模式；不新增 `status` 原地翻转/`derive_key` 前缀身份/BO 白名单。

### 11.1 前置 P0：single-fact 结构化身份与 legacy A 档（阻断 S9-2）

#### A1 评审包（只读产出，先评后改）

评审材料 = 本 spec §10.2 + single-fact D3/D5 + 下表决策点，评审结论回写 single-fact 与本节：

| 决策点 | 备选 | 推荐结论 |
|---|---|---|
| `biz_ref_type/biz_ref_id` 值与编码 | ① 两列自由文本；② 规范枚举 + 稳定编码 helper | ②：新增 `meta/core/doc_flow_identity.py` 作为唯一编码/解码入口；初版枚举建议 `doc_flow_edge`（值=原边 id）、`doc_line`（值=`<bo>:<id>[:<item>]`）、`document`（值=`<bo>:<id>`）；枚举评审冻结，禁止业务代码手拼 |
| legacy A 档数据处置 | ① 永久只读兼容，不重写历史行；② 一次性迁移把 `status='reversed'` 转成追加 `reversal` | ① 作为 S9-2 默认：历史行不改，兼容 adapter 只读识别；② 仅在实际盘点确认必须清洗时单独立项（独立 gate，不进 S9-2） |
| legacy `reverse_edge` 入口切换 | ① 立即全部改 append-only；② 新路径先切，旧入口保留并收口 | ②：新派生/新 API 只走追加 helper；旧入口打 deprecation 日志并加调用白名单测试，待用例迁移完再切 |
| 身份写入唯一入口 | 规则引擎直写 vs 统一 helper | 唯一 helper（`doc_flow_reversal` 或新 `doc_flow_compensation.py`）写边；规则/hook 禁止 INSERT/UPDATE 边表 |

#### A2 边表 additive 迁移 + 索引（建议 `v677__doc_flow_edge_identity_and_indexes.py`）

- `ALTER TABLE doc_flow_edges ADD COLUMN biz_ref_type TEXT NOT NULL DEFAULT ''`（存量空串，走 legacy 兼容）
- `ALTER TABLE doc_flow_edges ADD COLUMN biz_ref_id TEXT NOT NULL DEFAULT ''`
- 索引（`CREATE INDEX IF NOT EXISTS`，全部 additive）：
  - `idx_doc_flow_edges_biz_ref(tenant_id, biz_ref_type, biz_ref_id, status, edge_kind)`
  - `idx_doc_flow_edges_reverses(tenant_id, reverses_edge_id, edge_kind, status)`
  - S9-1 §5.6 覆盖索引 `idx_doc_flow_edge_metrics(tenant_id, source_bo, source_id, source_item, pool, status, quantity_sign)`；是否在末尾追加 `quantity` 形成 covering index，以 EXPLAIN 结果定（不改变前缀列顺序）
- 迁移/校验：`doc_flow_schema.ensure_doc_flow_edge_tables` 同步 `_ensure_columns` 兜底；`downgrade` 只删索引不动列（SQLite 列删除不安全）；`verify()` 断言列/索引存在 + 存量行 `biz_ref_type=''` 未丢。
- 测试：旧库升级幂等、二次执行终态一致、索引命中 EXPLAIN、迁移门禁 `metadata_gate migration_lint`。

#### A3 legacy A 档切换与兼容 adapter

- 读路径：`doc_flow_metrics.yaml` 的 `legacy_compat` 继续只读识别 `status='reversed'` 及旧 `derive_key` 前缀；不得写回。
- 写路径：
  1. 新增追加 helper：`append_reversal`（全额/部分反号）、`append_counter`（`edge_kind=counter`）、`append_red_ink`（`edge_kind=red_ink, quantity_sign=red`）；统一写 `biz_ref_type/biz_ref_id`、`reverses_edge_id`、结构化 `rule_id`（不拼 `#red:`）。
  2. 幂等重放：先查 `(tenant_id, rule_id, source_bo, source_id, source_item, target_bo, target_id, target_item, reverses_edge_id, biz_ref_type, biz_ref_id)`；命中返回既有结果；重复键唯一性由 7 元组既有唯一索引 + 上述查询保证，是否加 partial unique index（`WHERE biz_ref_type<>''`）随 A2 EXPLAIN/评审定。
  3. 新派生引擎与新 API 只走 helper；`reverse_edge`/旧 `red_ink_edge`/`counter_edge` 保留为 legacy adapter，新增调用断言（新代码调用即失败）。
- 验收：AC-RR-02/14/17；旧 `test_doc_flow_reversal_all.py` 54 passed 不回归；新增测试断言“新路径写入后原边 `status` 仍为 active、无级联修改、无前缀身份”。

### 11.2 S9-1 非阻断补充（可在 A2 之后并行）

| 编号 | 事项 | 细化动作 | 退出条件 |
|---|---|---|---|
| B1 | 覆盖索引与性能 | A2 落 `idx_doc_flow_edge_metrics`；为 `metrics/query`（单/批量）、`list_sources`、`query_sources`、`reversal_preview` 增加 `EXPLAIN QUERY PLAN` 单测；新增合成 10 万边基准脚本（临时脚本/测试工具，不新增物化表）记录 p95；检查写事务内无跨原单全表聚合 | EXPLAIN 命中索引（理想 covering）；批量/列表 SQL 次数为常数（断言无 N+1）；基准记录附在验证证据，超过冻结预算给出分页/投影方案，不新增第二事实源 |
| B2 | `list_sources` 租户对齐 | ① 先盘点 `SELECT tenant_id, COUNT(*) FROM doc_flow_edges GROUP BY tenant_id`；② `list_sources`/`query_sources` 的 view join 补 `c.tenant_id = :tenant`（与 metrics 同谓词）；③ 若存量存在 tenant_id=0 的历史边：默认部署用单独 additive 数据迁移回填（dry-run 报表 + 事务提交 + 回滚脚本，需评审）或过渡期只在 legacy 兼容分支 scan，禁止永久无谓词 join | 跨租户不串数测试；默认租户存量数据可见性回归；EXPLAIN 仍命中 tenant 前缀索引 |
| B3 | 指标纳入 Customizing/base hash/diff | 初版按 Q-RR-07 仍“平台基线、不开放租户覆盖”：把 `doc_flow_metrics.yaml` 规范化快照与 `base_hash` 纳入 `doc_conversion` 包 manifest/package diff/XML 或只读快照导出；apply 前走 V-RR-10 校验（非法配置整包拒绝）；差异展示指标增删改；不写入租户脚本。租户覆盖另开评审（整条快照+校验+包+缓存失效），本切片不做 | 包往返/哈希变化/diff/非法指标拒绝测试；无租户覆盖入口；Q-RR-07 不变 |

### 11.3 S9-2 声明式红字/部分调整派生（拆分 4 步，每步可独立验证提交）

| 切片 | 范围与文件 | 关键交付 | 退出条件 |
|---|---|---|---|
| **S9-2a 规则字段全链路** | `doc_flow_rule.yaml`、`doc_flow_rule_store.py`、`doc_flow_rule_fields.py`、`doc_flow_rule_validation.py`、`doc_conversion_contract.py`、`doc_flow_rule_seed.py`、`platform_baseline.yaml`、Customizing 包/diff/XML、新迁移 `v678__doc_flow_rule_s9_fields.py` | additive 字段：`edge_kind`(normal/red_ink/counter)、`idem_key_fields`、`reversal_anchor`(explicit/auto)、`origin_ref_fields`、`return_base_field`；默认值保持既有 23 条规则全为 `normal/auto/[]/{}`；DDL/`_ADDED_COLUMNS`/`_UPSERT_DECL_FIELDS`/normalize/hash 全接入；V-RR-01..09 校验（含元数据闭环门禁）；seed/baseline/customizing/diff/XML 字段贯通 | schema/store/字段守卫一致；旧库升级幂等可回滚；现有 seed/admin/contract/package/XML 测试全通过；非法组合（normal 带逆向锚、红字目标缺 `doc_effect.reversal`、锚缺等）拒绝且 fix_hint 完整 |
| **S9-2b 追加写入原语** | `doc_flow_identity.py`（新）、`doc_flow_reversal.py`（新增 append helper，legacy 保留）、`doc_flow_metrics.yaml`/`doc_flow_metrics.py`（仅公式映射与单测，无域分支） | reversal/counter/red_ink 结构化写边；`biz_ref_*` 编码；重放幂等；原边不变；指标签名覆盖 `edge_kind=reversal/red_ink/counter`（含对红字边再补偿）；下游阻断查询 | 单测覆盖三档 + 重放 + 对红字撤销 + 部分/累计守恒；无 status 翻转/前缀身份；legacy 54 用例不回归 |
| **S9-2c 引擎/批量/入口** | `doc_flow_derive_engine.py`、`doc_flow_batch_engine.py`、`doc_flow_service.py`、`doc_flow_api.py` | `derive` 按 `rule.edge_kind` 分支：先只读预检/严格 metrics → 同事务创建目标（`doc_effect.reversal`/`type_definitions` 元数据）→ 追加补偿 → 守恒复验 → hooks（禁改身份/符号/池/状态）；A 档取消走独立写入口（无目标单，复用同一 helper）；批量按锚/源行分组全有或全无；`DeriveResult` 增 `reversal` 区块；审计写 `audit_logs` details（原边/新边/锚/qty/pool before-after/downstream/idempotent）；错误码映射 §4.3；可选写入开关默认关、回归通过后开放 | AC-RR-02/03/04/05/07/08/12/17 用例通过；任一步失败目标/边/取号零残留；无 BO 白名单；旧 normal 规则零回归 |
| **S9-2d 场景回归与证据** | 测试与文档 | `docs/playbooks/doc-flow-rule-management.md` 补逆向规则/操作说明；TODO 勾选；AC-RR 证据汇总 | `python d:\filework\test.py --root D:/filework/gov-exec-worktree --file ...` 全部相关文件通过；`lint_tests --changed`、`metadata_gate`、`check_agent_knowledge --strict` 通过 |

### 11.4 S9-3 退货独立正向与试点

1. **规则与校验**：`origin_ref_fields`（`{doc_type, doc_id, line_id}` 字段映射，逐字段校验在源/目标 BO 存在且类型正确）、`return_base_field`（原单行基准量字段，验证存在/数值类型）；V-RR-03；类型/类别从 `type_definitions`/BO 元数据解析，不硬编码 `"return"`。
2. **写路径守卫**：normal 派生遇到 `origin_ref_fields` 非空时：解析原单/原行 → 缺引用拒 `DOC_FLOW_RETURN_ORIGIN_REQUIRED`；从原单行取 `base_qty` → 严格模式查 `returnable` 指标（按 `biz_ref_*` 聚合已退）→ `used+requested <= base_qty`，超量拒 `DOC_FLOW_RETURN_QTY_EXCEEDED` 并整单回滚；退货边写 `edge_kind=normal`、`quantity_sign=normal`、`biz_ref_type/id`、新池/新边，不写原正向池/边；legacy 缺列仍 fail-closed。
3. **试点域**：销售退货（方案 A：交货单类别 return）→ 退货收货/检验链路；在 kickoff 冻结试点规则 id、池名与 `platform_baseline` 声明，使用 feature flag 切换并保留旧路径回退；贷项红字由 S9-2 的 `red_ink` 规则从原发票/退货单触发，退货链不自动回指原池。
4. **验收**：AC-RR-09/10/11/13/18；缺引用/超退/跨池/跨租户/循环拒绝；新旧服务输出/边/金额/数量 parity；flag 回退测试。

### 11.5 S9-4 规则配置 UI 与逆向/退货面板收口

- `DocFlowRuleWorkbench.vue`：`edge_kind`/`reversal_anchor`/`idem_key_fields`/`origin_ref_fields`/`return_base_field` 控件与枚举选项由 schema/contract 元数据接口提供（禁止 Vue 与后端双份枚举）；`flow_direction` 只读派生展示；校验 `fix_hint`/错误码文案统一映射。
- 只读面板：调用已有 `metrics/query`、`reversal/preview`、`returnable/preview`；展示可冲/可退/池前后/下游阻断/warning；追溯链接带原边/原单引用；无动画/图表也可先表格。配置工作台仅做规则配置，不承担业务生单/调整；业务侧的通用派生与调整见 §11.6（S9-5），两者共享只读预览组件与文案映射。
- 测试：Vitest 覆盖字段渲染/提交/只读派生/错误提示；API 契约测试；`check_agent_knowledge --strict`。

### 11.6 S9-5 通用推拉生单与编辑调整工作台 UI（新增细化）

#### 11.6.1 目标与边界

- 一个**规则驱动 + BO 元数据驱动**的通用业务工作台，覆盖：下推（push）、拉单（pull）、追加来源（append）、生单时目标字段/数量编辑、生单前零写入预览、生单后追加补偿式调整、以及逆向/退货预检入口；不按 BO 写死页面。
- **回写原则不变**：所有数量/来源/调整事实只追加到 `doc_flow_edges`；已生成目标行的普通业务字段编辑仍走各 BO 自身表单；影响边事实的修改（改量、删行、取消、红字、退货）必须通过调整命令追加 `normal/reversal/red_ink/counter` 边，禁止前端或接口直接 `UPDATE/DELETE doc_flow_edges`、禁止原地 `status='reversed'`。
- 与规则配置 UI 分离：`DocFlowRuleWorkbench.vue` 继续负责规则编辑/发布/回滚/diff/XML；本工作台只消费已发布规则与元数据。

#### 11.6.2 现状差距（据当前代码）

- `GenericObjectList.vue` 用 `rules.find(r => r.source_bo === objectType)` 只取**第一条**规则触发下推；不区分 `direction`，无法选择多规则/目标对象。
- `DocFlowDerivePanel.vue` 固定 `target.mode='create'`，只支持选源 + 改本次数量；不调用 `/rules/simulate` 预览，不编辑目标字段，不支持 `append`、不支持目标头行头字段。
- `DocFlowSourcePicker.vue` 只在已加载列表上本地过滤；未接 `/sources` 服务端筛选/分页；未接 `/sources/query` 的 `push/select/append` 选单条件。
- 无拉单入口（从目标 BO 反查上游候选）、无追加入口、无生单后调整面板、无逆向/退货业务操作入口。
- 后端已有可复用能力：`GET /rules`（可过滤 `source_bo/target_bo`）、`GET /sources`（服务端分页/未结量）、`POST /sources/query`（`push/select/append` 只读选单/条件/排序）、`POST /rules/simulate`（零写入预测）、`POST /derive`（`target.mode=create/append`、`target.data`、单表与头行模式、7 元组幂等）。
- 需补的契约见 11.6.6（主要是 `rules` 视图缺方向/目标字段元数据/可编辑锁定态/权限，`derive` 未按选单 mode 复验条件，拉单新建带头单据的原子创建需确认或补齐）。

#### 11.6.3 入口矩阵与权限

| 入口 | 承载页面 | 规则筛选 | 行为 | 依赖 |
|---|---|---|---|---|
| 下推生成 | 源单列表/详情（当前 BO 命中规则 `source_bo`） | 所有 active、方向 push、有权限规则 | 打开工作台，默认带入当前选中源行；选目标/数量/字段 → 预览 → 派生 | U1–U3 |
| 拉单生成 | 目标单列表/详情（当前 BO 命中 `target_bo/target_line_bo`） | 所有 active、方向 pull 规则 | 从上游候选列表拉源行；填目标字段；创建或挂接头行 → 预览 → 派生 | U1–U3 |
| 追加来源 | 已存在的目标单详情（头行模式，单表模式仅当规则显式含 append） | 目标匹配 + `allow_append` + 规则 `target_modes` 含 append + `edge_kind=normal` | `target.mode=append` + `target.id`；目标头固定当前单；候选由服务端按前置条件过滤（未结量、已耗池、条件、单据头上下文、已挂本单排除，详见 §11.6.5.1） | U1–U3 |
| 生单时编辑 | 工作台第 3 步 | 同入口 | 仅编辑后端标记可编辑字段 + 本次数量；锁定字段只读并显示原因 | U1、U3 |
| 生单后调整 | 目标/源单详情追溯或调整入口 | 有既有边/已生成 | 追加补偿预览 → 确认写入；未启用写路径时只读展示并说明原因 | U4（依赖 S9-2/S9-3） |
| 逆向/退货预检 | 详情页操作区 | 对应规则/权限 | 调 `reversal/preview`、`returnable/preview`；写入口仅在 S9-2/S9-3 开关开放后启用 | U4 |

权限：入口可见性按规则读取 + 源/目标 BO 读写 + `check_rule_derive_permissions` 判定；无权限按钮禁用并展示原因，后端仍强制校验（403 映射统一文案）；隐藏/禁用不得替代后端校验。

#### 11.6.4 组件拆分与复用

新增目录 `src/components/business/DocFlow/derive/`：

- `DocFlowDeriveLauncher.vue`：统一入口组件，按 `objectType` + 入口类型（source-push/target-pull/append/adjust）向后端取可执行规则，**取代** `GenericObjectList.vue` 的首条 `find` 逻辑；无规则时不渲染按钮。
- `DocFlowDeriveWorkbench.vue`：容器与五步状态机（规则 → 源 → 目标/数量 → 预览 → 结果），关闭/取消不落任何写请求。
- `DocFlowRulePicker.vue`：多规则卡片（源→目标、pool、`edge_kind/flow_direction` 只读展示、create/append 能力、权限/阻断原因）。
- `DocFlowSourceTable.vue`：服务端分页/筛选/多选；列来自 `rule.source_columns`；显示源数量、已耗、未结、池；条件/排序选单调用 `/sources/query`（只读），跨页保留选中 key=`source_id+source_item`。
- `DocFlowTargetEditor.vue`：`create` 填目标头/行字段；`append` 固定当前目标头，只允许填写**本次新增目标行**的字段（既有目标头/既有行字段修改走目标单自身表单，不经 append 修改）；字段控件由 BO 元数据（类型/必填/只读/ui）生成；不提交整实体 JSON，只提交 `target.data` 中本次可编辑的字段覆盖项。
- `DocFlowQtyPlan.vue`：逐行本次数量（默认=未结，软校验 ≤ 未结/target 基准，后端硬校验）、合计、按 `split_key/merge_key/aggregation` 的分组预览（多选拆分时渲染组卡片：组键/组内行/合并后目标行/组头批量填充与 `group_overrides`/整组排除/零数量行排除）、单位/池/租户只读提示；分组结构完全来自服务端 `simulate.groups`，不自行实现第二套分组或数量公式。
- `DocFlowPreviewPanel.vue`：调用 `/rules/simulate` 与 S9-1预览，展示将创建/追加的目标行、边数量、警告/错误、幂等重放预计；**零写入**；错误阻断提交并可定位回字段/行。
- `DocFlowAdjustPanel.vue`：展示既有边/追溯与调整计划（改量/取消/红字/退货），先预览后确认；写路径未开放时只读并提供禁用原因。
- `docFlowService.js` 增加：`getDeriveOptions(objectType, entry)`、`querySources(ruleId, payload)`、`simulateDerive(payload)`、`previewAdjust/applyAdjust`（后者仅在后端存在时暴露）；复用 `listRules/listSources/deriveDocuments`。现有 `DocFlowDerivePanel.vue`/`DocFlowSourcePicker.vue` 收口为兼容包装或删除，不再保留两套选源逻辑。
- 入口挂载：`GenericObjectList.vue` 批量/工具栏按 `DeriveLauncher` 提供下推与拉单；`DetailPageContent.vue` 现有追溯旁增加“追加来源 / 调整 / 逆向退货”入口（按能力与权限渲染）。

#### 11.6.5 五步交互约定

1. **规则**：展示全部匹配规则，含方向、pool、create/append 能力与禁用原因；不得再默认取第一条。
2. **源**：服务端分页/筛选；选单条件与排序由后端执行，页面只展示 `filtered/expression/type_mapping` 结果；未结量 ≤ 0 默认不显示（可与后端 `include_zero_open` 对齐）。
3. **目标与数量**：默认预填 `simulate` 映射结果中可编辑字段；锁定字段（id/状态/审计/映射/transform/form_service/hook 产出）只读并显示来源；数量默认未结量，软提示上限；改目标/改量即时按需重新预览；合拆组只提示不越权写库。
4. **预览**：调用零写入接口；展示目标行、边数、警告/阻断错误、幂等重放；**存在阻断错误时提交按钮禁用**；预览与提交使用同一 payload 构造器，避免参数漂移。
5. **结果**：展示 created/replayed、目标单/行 ID、edge_id、可点击追溯；失败展示后端错误码 + `fix_hint`；刷新列表/追溯但不假设未返回的写入成功。

##### 11.6.5.1 DetailPage 拉上游 / 追加来源（append）

**结论：支持，但仅面向“已保存、有 id 的目标单”，复用同一工作台的 append 模式，不另写一套选源逻辑。**

- **入口与前置**：目标单详情操作区渲染“追加来源”（单表模式仅在规则 `target_modes` 显式含 `append` 时显示）。未保存/新建态不显示或禁用并提示“请先保存单据”（append 必须有 `target.id` 挂接既有单头/行）；无权限（源读 + 目标更新/创建 + `check_rule_derive_permissions`）按钮禁用并显示原因。
- **规则筛选**：`rules/effective?bo=<当前目标BO>&target_id=<id>&entry=append` 返回规则须同时满足：`active`、`target_bo`（或单表 `target_line_bo`）等于当前 BO、`allow_append=true`、`target_modes` 含 `append`、`edge_kind=normal`、当前用户有权；拉取上游候选沿用规则方向 `push/pull` 不区分（append 只看 `selection_conditions.append`，规则无 append 条件时回退 `condition`）；红字/红冲/退货不走 append，归 `DocFlowAdjustPanel`。
- **服务端候选过滤（必须后端执行，前端只展示 `eligible/blocked_reason`）**：
  1. 租户/池隔离：`tenant_id` 一致、`pool` 命中规则池，未结量 `remaining > 0`（默认隐藏 0 未结，可显式勾选查看但不可选）；`remaining/used` 必须由唯一 `doc_flow_metrics` 实时计算，禁止候选查询或前端另写 `qty − consumed` 公式；legacy `status='reversed'` 等旧状态仅由兼容适配器/metrics 解释，候选判定不得直接读旧状态列；
  2. 条件匹配：`selection_conditions.append`（缺省回退 `condition`）与类型映射 `source_doc_type/target_doc_type/source_line_type/target_line_type` 由后端执行并返回 `filtered/expression/type_mapping`；`/sources/query` 需新增 `target_bo/target_id/head_context` 入参；
  3. 目标头上下文约束：头行模式按当前单头的分单键/关键头字段（`split_key`、往来方、组织等规则声明字段）校验，不匹配返回 `blocked_reason`（如“目标单头字段与源行分组键不一致”）；
  4. **已挂本单排除**：已有 edge 指向当前 `target.id` 的源行（`already_linked=true`）标灰不可选并提示“已在本单，如需改量请使用调整”（判定按有效边事实/metrics 语义，不按 legacy status 列；头行模式同源行追加到同一单头且数量不同会触发 `HEAD_LINE_MULTI_NOT_SUPPORTED`，同量仅命中 7 元组幂等重放，没有业务意义）；
  5. 已耗/部分未结：允许追加剩余未结量，数量默认 = `remaining`，软上限 ≤ `remaining`，超量前端预警 + 后端硬校验。
- **写路径**：提交 `POST /derive`，`rule_id` + `mode=append` + `target.mode=append` + `target.id=<当前单>` + `sources/target.data`（仅新增行字段）；服务端必须在写事务内按同一过滤逻辑与 `doc_flow_metrics` 重新复验（条件/头上下文/已挂/未结量/权限），不信任前端候选结果或过期 `remaining`；新事实身份以 7 元组 + `edge_kind=normal` + 结构化引用（`biz_ref_type/biz_ref_id`，缺列按 A2/S9-2 前置阻断）为准，**不得依赖 `derive_key` 前缀**；命中幂等时返回既有结果、不新增边；失败整批回滚并保留工作台状态；`tenant/actor/derived_by/trace_id` 由服务端会话注入，不接受前端伪造。
- **保存后刷新**：成功后刷新目标单行/追溯与未结量（重新查询 metrics 投影，不在前端本地扣减）；追加只新增目标行与 `normal` 边（每条新边对应一个源行分配量），原边与既有目标头/目标行不原地改；目标行上的普通备注/日期等不涉边字段仍走目标单自身表单；若追加涉及向既有目标单新增行，新增行与边在同一事务提交（判据 5 边界原子）。
- **与调整的边界**：DetailPage 上“追加来源”只增加/接入新的上游来源行；对已有边改量、删行、取消、红字、退货，入口是“调整”面板（§11.6.7），两者在 UI 上分开、禁止用 append 绕过数量校验改写既有行。
- **覆盖式选单仅限未保存态**（竞品校准 C1）：已保存目标单只允许 append，不提供清空重选；未保存新建态可选“重新选单”清空**仅前端未保存草稿**并二次确认，不调用任何删除边/删除已保存目标行的接口；对应金蝶“覆盖式选单保存后禁止”与“追加过滤”做法，避免保存后静默覆盖既有分录。

##### 11.6.5.2 列表多选与拆分分组（`split_key` / `merge_key` / `aggregation`）

列表页多选 N 行后点击“生成下游/拉单”，**是否拆分、拆成几张单、哪些行合并，一律由后端 `simulate` 按已发布规则计算**，前端不重算分组键、不允许把源行跨组拖拽；工作台只负责把服务端返回的分组呈现为可编辑、可排除、可一次提交的“组卡片”。

- **结构**：`POST /rules/simulate` 接收全部选中 `items`（源行+数量）+ `head_context` + 可选的 `group_overrides` 草稿，返回 `summary`（`source_count / group_count / target_line_count / excluded_count`）与 `groups[]`：每组含 `group_key`（`split_key` 取值元组）、`split_values`（展示用源字段值）、源行清单（含 `source_id/source_item/qty_remaining/qty_this/open_after`）、聚合后的目标行预览（`merge_key` + `aggregation` 的 `sum/avg/count/min/max/join` 结果）、目标头字段初值（`head_overrides` 候选）、`editable_fields/locked_fields`、`issues/warnings`。`summary/groups/qty_remaining/open_after` 均为**当次请求的只读投影**：不落库、不跨请求缓存、不作为事实身份；`group_key` 仅当次请求内定位用，真正写入事实的身份仍是 7 元组 + `edge_kind`/`biz_ref_*`。
- **顶部摘要 + 组导航**：顶部固定摘要条“已选 12 行 → 预计生成 3 张目标单 / 合并后 9 行（排除 2 行，剩余 1 项未结量不足）”，支持按组折叠/展开与快速跳转；组数较多（建议阈值 >10 组，UI 常量可配）默认折叠、仅展开有 `issues` 的组。
- **组卡片编辑**：
  - 组头展示 `split_values`（如“往来方=华东 / 币别=CNY”），组内行可整体“排除本组”（排除后该组源行不提交、未结量保留，不写任何边）；
  - 目标头字段：共享字段可在顶部“批量填充”到所有包含组（`common_head_fields`），差异字段在组卡片内单独编辑，最终按 `group_overrides[{group_key, head: {...}}]` 提交；锁定字段只读并显示来源；
  - 逐行数量：固定双列展示“本次数量 / 未结量”，默认 = 未结量，可改为 `0`（该行本组排除，不消耗）；改后前端按服务端返回的 `aggregation` 结果即时重算展示聚合预览（只做展示换算，提交仍由后端复算）；单行本次数量 ≤ 未结量、合计与聚合结果以后端为准；**部分派生显式确认（竞品校准 C4）**：本次数量 < 未结量时摘要与提交确认明确“剩余 X 留作未结量，可后续再派生”，不静默丢弃也不自动关闭；“关闭剩余未结”归调整/关闭命令，不在派生工作台内实现；
  - 同组内 `split_key` 相同的源行按规则 `merge_key/aggregation` 合并为一条或多条目标行；不同组之间不合并、不互相拖拽；**合并只合并目标业务行/非数量聚合字段，不得把多源行合并成单条边**——每个源行仍各写一条边保存其分配量，且 `Σ组内边分配量 = 合并目标行业务量`（`sum`；`avg/count/min/max/join` 只影响非数量展示/派生字段，不改变分配量守恒）；合并预览/提交用同一后端聚合函数，前端只展示；
  - **单个源行的拆分限制**：当前批量引擎一项只进一个分组，不能在一次提交里把同一源行拆到多张目标单；部分数量派生后剩余未结量保留，需要再拆时二次派生（UI 在数量 < 未结时提示“剩余 X 将留作未结量”）。若组内任意行出现 `HEAD_LINE_MULTI_NOT_SUPPORTED` 等引擎不支持组合，`simulate` 阶段给出阻断 `issues` 并定位到组+行，禁止提交。
- **选单/规则与多选行的关系**：多选行先按规则归属预检；若多选行命中多条规则，`RulePicker` 展示各规则覆盖的行数，按规则分批次分别提交（`/derive` 单调用只接收一个 `rule_id`，不混合规则）；不属于当前入口规则的行默认不选并显示 `blocked_reason`。
- **预览与提交**：
  - 第 4 步预览仍走零写入接口，展示每组的最终目标头、目标行（合并后）、边数/幂等重放预计与阻断错误；有阻断的组禁用提交，可单独排除该组后提交其余组。
  - 提交为**一次批量请求**：`POST /derive` 带 `items` + `groups/group_overrides`，服务端按规则复算分组并按 `doc_flow_metrics` 在事务内重验未结量；沿用 `derive_batch` 整批一个事务全成/全败（避免部分成功导致源行归属混乱；每张目标单+目标行+其边同一事务，判据 5）；主按钮文案“生成 N 张单据（共 M 行）”，并明确“任一失败将整批回滚”；幂等重放以 7 元组 + 结构化身份判定，命中返回既有结果，不新增边。
  - 失败回滚后不丢失工作台状态：按后端错误 `group_key + row + field` 定位并展开该组卡片、标红对应字段；修正后重试沿用幂等键，重放不新增边；若因并发导致未结量不足/条件失效（`DOC_FLOW_QTY_EXCEEDED`/条件冲突），提示重新预览并重拉 metrics，不在前端本地改数绕过。
  - 结果页按组展示目标单号/目标行/edge_id/追溯入口及 `skipped_replays`；若有未结量剩余一并提示，可再发起派生的入口。
- **降级场景**：规则无 `split_key`（头行模式每行一组或单表逐项独立）时退化为 N 组简单列表/原单列表格视图；只有 1 组时直接展示单目标编辑表单，不额外显示组导航。

#### 11.6.6 后端/API 契约补齐（U1 先做，全部零写入优先）

| 契约 | 需补内容 | 说明 |
|---|---|---|
| `GET /api/v2/doc-flow/rules` 或新增 `/rules/effective?bo=&entry=&target_id=` | 规则视图补 `direction`、`flow_direction`（由 edge_kind 派生只读）、`edge_kind`、`source_columns`、`target_fields`（id/name/type/required/readonly/ui）、`target_modes`、`selection_modes`、`rule_permissions`、`blocked_reason`；入口按 `source_bo` 或 `target_bo/target_line_bo` 过滤；`entry=append` 叠加入 `allow_append`、`target_modes` 含 append、`edge_kind=normal`、当前用户权限与未保存态判定（返回 `append_available/blocked_reason`） | 前端不复制枚举/方向逻辑；目标字段元数据由后端基于 BO 元数据与规则产出 |
| `GET /sources`、`POST /sources/query` | 确认分页 token/过滤/排序/条件由后端执行；返回 `remaining/used/open/expression/filtered/type_mapping`，其中 `remaining/used` 必须来自唯一 `doc_flow_metrics`（不另写公式）；`append` 模式必须排除已耗池；补充目标侧拉单查询（按 `target_bo` 找规则即可，复用 source 查询）；**追加场景需支持 `target_bo/target_id/head_context` 入参**，服务端按 `selection_conditions.append`（缺省 `condition`）、目标头上下文（split_key/关键头字段）、池/租户、`remaining>0` 过滤，逐行返回 `eligible` 与 `blocked_reason`（含 `already_linked` 已挂本单，按有效边事实/metrics 判定，不按 legacy status） | 保持只读；`sources/query` 不写表、不写序列表/幂等登记表；过滤与未结量逻辑与 `/derive` 复用同一服务端函数 |
| `POST /rules/simulate` | 与 `/derive` 共用 payload 校验器；返回 `writes:0`、`previews`（目标行/边/字段值）、`editable_fields/locked_fields`、`warnings/issues`、重放预计；**批量多选时新增 `summary` 与 `groups[]`**（`group_key/split_values/items/merged_target_lines/aggregation_previews/head_defaults/editable_fields/locked_fields/issues`），支持传入草稿 `group_overrides` 复算，供列表多选拆分预览与逐组编辑；`groups` 为当次只读投影，不得持久化/缓存/写入事实表 | 预览与提交同构并复用同一聚合/校验函数；分组键/聚合结果只由后端计算；重放预计用只读存在性查询；测试断言零写入（含不消耗取号/不写幂等表） |
| `POST /derive` | 统一接收 `mode=push|select|append`（与 `sources/query` 对齐）并在写事务内复验对应 `selection_conditions`/`condition`、类型映射、metrics 未结量、append 的目标头上下文/已挂本单；**批量拆分场景新增 `group_overrides[{group_key, head, exclude}]`**（或与 `items` 合并传递，最终由服务端按规则复算分组，不接受前端自造分组）；确认拉单新建带头目标单时的原子创建能力（头+行+边同事务），若现有仅支持既有头则工作台拉单只提供“创建单表目标”或先建头再追加并明确提示；写入身份/幂等走 7 元组 + `edge_kind` + `biz_ref_*`，`tenant/actor/derived_by/trace_id` 由会话注入 | 选单条件不能只在前端过滤；写路径仍走引擎/hook/审计；合并目标行时仍按源行逐条写边（Σ分配量=目标行量）；整批仍沿用 `derive_batch` 全成/全败事务，响应按组返回目标单/行/edge 以便失败定位 |
| 调整接口（S9-2c 定名，建议 `/adjust/preview` + `/adjust/apply`） | 输入原边/原单行 + 期望变更；返回计划追加的补偿边/新边、池前后、阻断；apply 同事务写边；支持 `idempotency_key` | 由 S9-2b helper 与 S9-2c 引擎提供；禁止直接 UPDATE 原边或目标行数量绕行；S9-2/S9-3 开关关闭时返回明确不可用错误，UI 禁用 |

#### 11.6.7 生单后“编辑调整”语义

- **普通字段编辑**：目标单的备注、日期等不影响边事实的字段继续走业务单表单；工作台不重复造表单。
- **数量/行变更**：调增 → 追加新 `normal` 边（`doc_flow_metrics` 校验不超源行未结量）；调减 → 追加 `counter`/`reversal`（按其当前 `edge_kind` 与政策，由后端决定，前端只展示计划）；删除目标行不物理删边，等价于取消整行并阻断下游（目标行业务状态由 BO 状态机更新，边事实只追加补偿，二者同事务）；取消/红字/退货分别走 S9-2/S9-3 命令。所有操作先预览后确认，原边保持不变（不改原边 status/数量），累计量由 `doc_flow_metrics` 实时重算；**禁止**直接 UPDATE 目标行数量/边的分配量并用 `+=/-=` 增量维护（对齐 D4/R-SF-05，业务量由分配量投影/同事务重算）；所有补偿边经唯一 append helper 写入并带 `reverses_edge_id`/`biz_ref_type/biz_ref_id`，旧 `reverse_edge` 仅 legacy 适配。
- **legacy 存量**：识别到 `status='reversed'`/旧 `derive_key` 前缀的边时，调整面板只读并提示“legacy 兼容数据”，不提供原地改状态按钮；新写入不得产生此类 legacy 形态。
- **并发**：提交时携带 `as_of`/幂等键；后端在事务内按严格 metrics 重新校验，超量/基准不可解析整单拒绝；`as_of` 只作乐观前置条件（不落库为边字段/状态列），冲突返回明确错误并提示重新预览；前端过期预览只作提示，不作为最终依据。

#### 11.6.8 切片与退出条件

| 切片 | 内容 | 依赖 | 退出条件 |
|---|---|---|---|
| **U1 契约补齐（只读）** | rules/effective 视图（含 append 能力与 blocked_reason）、simulate 同构输出（含 `summary/groups[]/group_overrides` 草稿复算，统一 metrics/聚合函数）、sources 查询确认（含 `target_bo/target_id/head_context` 与 `eligible/blocked_reason/already_linked`、remaining 来自 metrics）、derive mode 复验与 `group_overrides` 设计、字段可编辑/锁定元数据 | 无（可立即做） | API 契约测试；模拟请求零写入（含不写取号/幂等表）；§11.6.10 验收断言 1–2；前端不再需要 `find` 首规则与本地枚举；append 候选过滤与分组结果均由服务端返回 |
| **U2 工作台骨架与入口** | Launcher + Workbench + RulePicker + SourceTable 服务端分页；GenericObjectList 接 push/pull；DetailPage 接 append 入口（已保存判定、头固定、已挂本单标灰、覆盖重选仅新建草稿） | U1 | 多规则选择、push/pull/append 入口出现条件与权限测试；未保存禁用 append；取消零写入 |
| **U3 编辑/数量/预览/提交** | TargetEditor/QtyPlan（含多选分组卡片/组头覆盖/排除组/聚合预览）/PreviewPanel；create/append 正常派生（沿用现有 normal 写路径）；多选一次批量提交与失败按组定位 | U1、U2 | 字段编辑/锁定、未结量校验、列表多选按 `split_key` 分组预览与 `merge_key/aggregation` 合并（逐源行写边且 Σ 守恒）、排除组/零数量行、simulate 零写入、整批回滚定位、幂等重放（7 元组+结构化身份）、并发冲突零写入、旧下推场景零回归；§11.6.10 验收断言 3–6 |
| **U4 调整与逆向/退货入口** | AdjustPanel + 调整 preview/apply + reversal/returnable 预检入口 | U3、S9-2c、S9-3 开关 | 原边不变/追加补偿/池前后/阻断/legacy 只读/开关关闭不可用测试；未开放前无写按钮 |
| **U5 测试与文档** | Vitest + MSW 组件测试、API 契约测试、必要 E2E（push/pull/append）、playbook 更新 | U2–U4 对应切片 | 前端测试通过；`lint_tests`/knowledge 门禁通过；playbook 含操作步骤与禁止直改边说明 |

- 通用性验收：不得出现按具体 BO 名写死的判断（测试/静态检查）；用任意注册 BO + 规则即可渲染工作台；目标字段、方向、能力、锁定态均来自后端元数据。
- 预览零写入验收：调用 simulate/preview 后断言 `doc_flow_edges` 与目标表行数不变；提交失败回滚无残留；重放不新增边。

#### 11.6.9 头部 ERP 竞品对照与设计校准（2026-12-22）

> 完整调研见 [research-doc-flow-push-pull-ux-2026-12-22.md](./research-doc-flow-push-pull-ux-2026-12-22.md)（金蝶云星空 BOTP、用友 YonBIP、SAP SD Copying Control、NetSuite、Odoo、D365 SCM）。

| 竞品共性做法 | 来源 | 本规格落点/校准 |
|---|---|---|
| 覆盖式选单与追加以参数显式区分，已保存单据禁止覆盖式选单；再次选单用“追加过滤”感知已选上下文 | 金蝶 BOTP/选单 | §11.6.5.1：已保存只允许 append；覆盖重选仅未保存态；`already_linked/head_context` 必须服务端过滤；C1/C2 |
| 生成前统一“参数选择”（规则/单据类型/组织），分单与合并由规则声明（1:1/N:1/按分组合并/汇总字段） | 金蝶、用友 | 步骤 1 RulePicker；多选跨规则按规则分批，不做“首行决定类型”隐式逻辑；分组只由后端 `split_key` 决定；C3/C7 |
| 数量/剩余量双列展示，部分生成让用户显式确认剩余（backorder/剩余数量），关闭剩余是独立决策 | NetSuite、Odoo、D365 | 源行双列“本次数量/未结量”；部分派生确认“剩余 X 留作未结”；“关闭剩余”归调整/关闭命令；C4/C5 |
| 后序单据累计参照量驱动完成状态，回写仅用于数量控制，不手改历史流转 | SAP Document Flow、用友回写 | 完成度/剩余量只读来自 `doc_flow_edges` + `doc_flow_metrics` 投影；不新增“回写源单”写路径；C6 |

#### 11.6.10 单一事实规范审视与校准（S9-5 交互/契约）

> 对照 `spec-doc-flow-single-fact-model-2026-11-05.md` D1–D8、R-SF-03/04/05/06/07/08/12 与附录 B 五判据。

| 审视项 | 单一事实要求 | 原 §11.6 风险点 | 已落校准（本文对应处） |
|---|---|---|---|
| 事实不可变/修正=追加（D3/R-SF-03/04，判据 3） | 原边不能改；改量/删行/取消/红字只追加补偿边 | 调整面板“改量/删行”可能被实现为原地改目标行数量或删边 | §11.6.7：补偿边经唯一 append helper 写入（`reverses_edge_id`/`biz_ref_*`），与目标行 BO 状态同事务；禁止 UPDATE 分配量、禁止 `+=/-=` 增量；legacy 只读 |
| 唯一写入口（判据 1） | 每类事实一个写路径，hook/接口只做映射 | append/调整/取消可能各自写边或直接写目标表 | §11.6.5.1/§11.6.7/§11.6.6：写路径统一 `/derive` + 引擎 + 冲销原语/append helper；append 只新增目标行+normal 边，不改既有头/行字段 |
| 结构化身份与 7 元组幂等（D5/R-SF-06/08，判据 2） | `edge_kind`/`reverses_edge_id`/`biz_ref_*` + 7 元组；`derive_key` 前缀仅 legacy 读取 | “幂等重放/已挂本单”可能按 `derive_key` 前缀或旧 status 判断；`group_key` 可能被当持久身份 | §11.6.5.1/§11.6.5.2/§11.6.6：幂等按 7 元组+结构化身份；`already_linked` 按有效边/metrics；`group_key` 仅请求内定位，不落库 |
| 唯一数量实现（D4/R-SF-05/07，判据 4） | 边存分配量，单据行存业务量；公式唯一 `doc_flow_metrics`；禁止增量算术/第五份公式 | 候选 `remaining`、分组预览、前端聚合展示可能各自算一套；合并可能把多源行压成一条边 | §11.6.5.1/§11.6.5.2/§11.6.6：`remaining/used` 必须来自 `doc_flow_metrics`，写事务内重验；合并只合并业务行/非数量字段，逐源行写边且 Σ分配量=目标行量；前端只展示不重算；**现有派生引擎 `_consumed_in_pool` 等重复消耗计算收敛列为 S9-2c/U1 前置（不得复制到新接口）** |
| 无快照/投影只读（§7.4.3） | `/trace` 与预览实时只读，无物化视图/跨请求缓存 | simulate `groups/summary/open_after` 可能被缓存或落表；预检可能消耗取号/写幂等表 | §11.6.5.2/§11.6.6：`groups/summary` 当次请求只读投影，不落库不缓存；simulate/preview/sources 不写事实表/序列表/幂等表；重放预计用只读查询 |
| 边界原子（判据 5） | 目标单/行/边同事务；整批全成全败 | 多组批量可能出现部分目标单成功、部分失败留半成品 | §11.6.5.1/§11.6.5.2：单组目标单+行+边同事务；整批沿用 `derive_batch` 全成/全败；失败按组+行+字段定位并回滚 |
| 审计与会话归属（§0.4/§1.11） | 审计含 actor/tenant/规则版本/锚/新旧单/数量/档位；由服务端注入 | 前端可能传 `derived_by/tenant/actor`；调整缺审计字段 | §11.6.5.1/§11.6.6：`tenant/actor/derived_by/trace_id` 由会话注入；调整/追加审计原子落库并带原边/新边/结构化锚 |
| 权限与对象边界 | 源读+目标创建/更新+规则权限，越权 403 | append 要求目标更新权限，原入口表只写目标创建 | §11.6.3/§11.6.6：append 校验当前用户对目标 BO 的更新权限与服务端 `check_rule_derive_permissions`；无权限按钮禁用并返回原因 |

**新增/修订的验收断言（并入 U1/U3）**：
1. 任意 simulate/sources 请求后，`doc_flow_edges`、目标单/行表、取号序列、幂等登记表均无变化（`writes:0` 覆盖非事实写入）。
2. 反复提交同一 append/派生 payload，命中幂等返回既有 edge_id，边数不增，且不依赖 `derive_key` 前缀匹配。
3. 合并派生场景：N 个源行合并到 1 个目标行时产生 N 条边、各带源行锚，`Σ边分配量 = 目标行业务量`；后续调减/取消按边逐条追加补偿，原边不变。
4. 调整/删除目标行后原边仍为有效事实，补偿边带 `reverses_edge_id`/`biz_ref_*`，metrics 取号归零；legacy `status='reversed'` 未被新写入产生。
5. 并发下候选未结量与提交时不一致时，事务内校验拒绝且零写入；前端重新预览后可用新剩余量重试成功。
6. 审计记录含服务端注入的 actor/tenant/trace_id、规则版本、原边/新单/新边与数量，不接受客户端覆盖字段。

#### 11.6.11 元数据模型驱动审视与实现任务细化（S9-5）

> 对照 `spec-doc-flow-metadata-platform-2026-12-22.md` §3 六原则（元数据是契约/平台默认+租户覆盖/代码扩展只做代码/先只读试算/来源可追溯/小步收敛）、§4.9 声明式策略与 `meta/core/doc_flow_rule_fields.py` 字段消费者守卫。

**A. 审视结论与校准**

| # | 元数据原则 | 现状/风险 | 校准（实现约束） |
|---|---|---|---|
| M1 | 字段必须是 schema 真源，不得出现“幽灵规则字段” | `allow_append` 在 `doc_flow_service.py` 由 `target_line_bo` 推导（`two_level`），并非 `doc_flow_rule.yaml` 字段；`target_modes/selection_modes/rule_permissions` 目前也不是 schema 字段 | `/rules/effective` 明确区分 `configurable_fields` 与 `derived_capabilities`；`allow_append/target_modes/selection_modes` 由 `target_line_bo` 与规则元数据派生，`rule_permissions` 来自权限网关/BO 权限，**不伪装成规则可配字段**（本 spec §11.6 既有的 `allow_append=true` 一律按此派生语义理解）；若 S9-2a 需新增“可配置追加开关”，必须走 `doc_flow_rule.yaml` additive 字段 + 消费者登记 + 迁移 + 包/基线 hash，否则不给前端配置入口 |
| M2 | 每个可配字段必须有消费者且受守卫测试约束 | S9-2 新字段（`edge_kind/idem_key_fields/reversal_anchor/origin_ref_fields/return_base_field`）尚无 schema/消费者；`aggregation` 消费者仅 `contract/store/batch`，预览若由 service/前端另写聚合将与批量引擎漂移 | 新字段落 `doc_flow_rule.yaml` 后在 `doc_flow_rule_fields.py` 登记 `contract/store/validation/engine/service/batch/api` 等真实消费者，新增 `ui_contract` owner 指向 `meta/core/doc_flow_workbench_contract.py`；守卫测试必须绿；`aggregation/sort_by/selection_conditions` 的 simulate 预览必须直接复用 `doc_flow_batch_engine` 同一实现（不得在 service/Vue 另写聚合或分组公式）；仅当 service 直接消费该字段时才将其加入 `aggregation` 消费者登记 |
| M3 | 派生值只读、单一来源 | `flow_direction` 来自 `meta/config/doc_flow_metrics.yaml::flow_direction_by_edge_kind`；`edge_kind` 枚举属规则 schema；前端若自建映射将与后端漂移 | `/rules/effective` 返回 `flow_direction` 派生值与 `enums.edge_kind`（取自 schema/metrics config）；前端只渲染 DTO，不复制映射表；`enums/labels/options` 全部随 DTO 下发 |
| M4 | 字段控件/选项/锁定由元数据生成，不硬编码 BO/字段 | 规则只声明 `display_fields/field_map/field_target/aggregation` 等，目标字段 required/readonly/editable 未出现在现有规则返回中；VO 可能内嵌字段清单 | 工作台 DTO 统一由新模块 `meta/core/doc_flow_workbench_contract.py` 生成：目标头/行字段元数据合并 BO 元数据（类型/必填/默认值/引用）+ `field_policy_engine` 字段权限 + 规则可编辑白名单；append 仅暴露新增行字段；`type_definitions` 选项由后端返回，代码/Vue 不硬编码枚举 |
| M5 | fail-closed，校验/试算/发布共享同一函数 | 新请求参数（`group_overrides/target_id/head_context/mode`）若无统一校验器会出现前端通过、后端忽略的伪参数 | 新增 `validate_workbench_payload(payload, rule, mode)` 纯校验器（服务层/API/simulate/derive 共用）：未知 `mode`、未知 `group_key`、`group_overrides.head` 非目标可编辑字段、非法 `selection_conditions` 键、未知错误码均拒绝；issues 统一 `{path, code, message, severity, fix_hint}`；新增错误码注册进 `error_codes.py` + `error_fix_hints.py` |
| M6 | 租户覆盖与配置包一致 | 新字段/新策略若只改平台默认或只改代码，租户覆盖与 `doc_conversion` 包、`base_hash`/diff 会漂移；`/rules/effective` 可能绕过租户覆盖 | 新规则字段纳入 seed、`doc_conversion` 导出/应用/version diff、`base_hash`、平台基线；effective 查询固定“租户 active 覆盖 → 平台 active 基线”；测试覆盖租户覆盖后 append 条件/可编辑字段生效、跨租户不可见、包 roundtrip 无丢字段 |
| M7 | 只读试算先于写、writes:0 可验证 | simulate/sources 可能意外写审计/序列/幂等登记表，或为新接口新建快照表 | `sources/query`、`rules/simulate`、`rules/effective` 仅读取；不得新增快照/物化表；测试断言事实表/目标表/序列/幂等表均零变化；`group_overrides` 只是请求草稿，不落库 |
| M8 | 代码扩展只做代码，租户包不带代码 | 容易把 `group_overrides` 里的字段计算或 `aggregation` 表达式扩展成前端可配置脚本 | 工作台不引入新公式/脚本：`aggregation`/`selection_conditions`/`form_services` 语义沿用既有后端实现；hook 仍只走平台注册表；租户配置只含声明与 hook 引用 ID |
| M9 | 小步收敛、行为等价替代 | 现有 `GenericObjectList` 只取首规则、`DocFlowDerivePanel` 固定 create，直接大改风险高 | U1/U2 先只读 DTO + 入口灰度（旧路径保留到 U3 验证通过）；每一步有独立测试与回滚开关（前后端契约版本字段），不一次性替换全部入口 |

**B. 可执行任务分解（任务 ID 可直接映射 issue/提交）**

> 文件归属：后端 `meta/core/doc_flow_workbench_contract.py`（新增，契约 DTO/校验，不写库）、`meta/services/doc_flow_service.py`、`meta/api/doc_flow_api.py`、`meta/core/doc_flow_rule_fields.py`、`meta/core/error_codes.py`、`error_fix_hints.py`；前端 `src/services/domain/X1/docFlowService.js`、`src/components/business/DocFlow/derive/`、`GenericObjectList.vue`、`DetailPageContent.vue`。测试统一入口 `python D:/filework/test.py --root D:/filework/gov-exec-worktree --file <path>`。

**U1 只读契约（可立即开始，无写路径依赖）**

| 任务 ID | 交付物 | 验收 |
|---|---|---|
| S9-5-U1-01 | 新增 `meta/core/doc_flow_workbench_contract.py`：effective rule DTO（`configurable_fields/derived_capabilities/flow_direction/enums/target_fields/rule_permissions/blocked_reason` 来源标注）、工作台请求参数校验器、issues `{path,code,message,severity,fix_hint}` 拼装；纯函数无 IO | 单测证明 DTO 字段均标注来源（schema/BO 元数据/权限/派生）；无硬编码 BO/字段名；未知参数 fail-closed |
| S9-5-U1-02 | `/rules/effective`（或扩展 `GET /rules`）接入 DTO；effective 解析租户覆盖→平台基线；`allow_append/target_modes` 由 `target_line_bo` 派生并返回 `append_available/blocked_reason`；`flow_direction` 从 `doc_flow_metrics.yaml` 读取 | API 契约测试；租户覆盖优先级/隔离测试；只读零写入；Vue 无需再 `find` 首规则或自建枚举 |
| S9-5-U1-03 | `POST /sources/query` 支持 `target_bo/target_id/head_context`：复用与 `/derive` 同一候选过滤函数（`selection_conditions.append` 缺省回退 `condition`、类型映射、头上下文、metrics `remaining>0`、`already_linked` 按有效边/metrics）；返回 `eligible/blocked_reason/columns` 元数据 | 过滤函数唯一性单测（同一断言 p进 derive/simulate/sources）；零写入；legacy status 不被当作有效判据；已挂本单不可选 |
| S9-5-U1-04 | `POST /rules/simulate` 批量分组契约：`summary/groups[]/group_overrides` 草稿复算，`aggregation`/`sort_by`/`selection_conditions` 直接复用 `doc_flow_batch_engine` 同一实现（不复制公式）；`groups` 当次只读投影不落库；重放预计用只读查询 | 零写入断言含 `doc_flow_edges`/目标表/序列表/幂等表；同入参 simulate 与 derive 的分组/字段/数量一致；`group_key` 不出现在任何持久化行；多租户/多规则隔离；评测确认无服务层/前端聚合副本 |
| S9-5-U1-05 | 错误码/fix_hint 注册：至少 `DOC_FLOW_TARGET_NOT_SAVED`、`DOC_FLOW_APPEND_UNSUPPORTED`、`DOC_FLOW_SOURCE_ALREADY_LINKED`、`DOC_FLOW_GROUP_OVERRIDE_INVALID`、`DOC_FLOW_HEAD_CONTEXT_MISMATCH`、`DOC_FLOW_QTY_EXCEEDED`（可复用已有则复用），同步 `error_codes.py`/`error_fix_hints.py`；API/issue 引用同名常量 | 注册表测试；错误响应含 `code/message/fix_hint/details{group_key,row,field}`；前端不硬编码中文报错文案 |
| S9-5-U1-06 | 契约/守卫测试：`doc_flow_rule_fields.py` 消费者登记校验（新 owner `ui_contract`、`aggregation` 补 `service`）；DTO JSON schema 快照；字段来源元测试 | 运行 `test.py --file` 对应文件全绿；新增消费者 owner 文件存在性断言通过；未改业务行为 |

**U2 工作台骨架与入口（依赖 U1）**

| 任务 ID | 交付物 | 验收 |
|---|---|---|
| S9-5-U2-01 | `docFlowService.js` 增加通用方法（`fetchEffectiveRules/fetchSources/runSimulate`），仅类型/字段透传，无业务枚举与分组算法；MSW mock 按契约 | Vitest：组件不调用已废弃首规则接口；请求参数与 DTO 契约测试；无重复公式/枚举 |
| S9-5-U2-02 | `DocFlowDeriveLauncher/Workbench/RulePicker/SourceTable`：服务端分页/过滤；入口由 DTO `rule_permissions/blocked_reason` 控制；多规则选择/多选跨规则提示按规则分批 | 组件测试：多规则/无权限/未保存/拉单场景；取消/切换零请求写入（mock 断言无 derive 调用） |
| S9-5-U2-03 | `GenericObjectList.vue` 接入 Launcher（push/pull），旧首规则面板由开关灰度/最终移除；`DetailPageContent.vue` 接入 append 入口（已保存判定、目标头固定、头字段只读、已挂标灰、覆盖重选仅新建草稿） | 回归：旧下推场景表单/提交结果等价；append 未保存禁用并有原因；权限拒绝 403 展示 `fix_hint` |
| S9-5-U2-04 | 权限/租户：前端不再按规则字段自判权限，全部消费 `rule_permissions`；租户切换后重新拉 effective 规则；`blocked_reason` 直接展示 | 测试：无权限按钮禁用且不可绕过调用；租户 A 看不到租户 B 规则/候选 |

**U3 编辑/数量/预览/提交（依赖 U1/U2；normal 写路径可先接通，逆向类留 U4）**

| 任务 ID | 交付物 | 验收 |
|---|---|---|
| S9-5-U3-01 | `DocFlowTargetEditor`：按 DTO `target_fields`（BO 元数据 + field_policy + 规则白名单）渲染控件；创建填头/行，append 仅新增行字段；只提交可编辑覆盖项 | 组件测试：必填/只读/锁定/append 既有字段不可改；非法值前端仅提示、后端仍拒绝；无硬编码字段清单 |
| S9-5-U3-02 | `DocFlowQtyPlan`：双列“本次/未结”、组卡片/组头批量填充与 `group_overrides`、排除组/零数量、部分派生显式确认；聚合展示只读 DTO，不在前端算分组/聚合 | 组件测试：分组结构来自 simulate mock；改数量只触发 simulate 复算；`group_overrides` 仅目标可编辑字段；无本地聚合公式 |
| S9-5-U3-03 | `DocFlowPreviewPanel` + 提交：预览/提交同构 payload；主按钮文案按组统计；提交前阻断 issues；结果按组展示单号/行/edge/追溯；失败按 `group_key+row+field` 定位、保留状态、重试幂等 | 前端集成测试（MSW）：部分剩余提示、幂等重放不重复、整批失败回滚定位、并发冲突重新预览 |
| S9-5-U3-04 | 后端 `/derive` 写侧补齐：`validate_workbench_payload` 复验；按服务端分组应用 `group_overrides`（仅目标可编辑字段）；合并目标行逐源行写边且 Σ=目标行量；7 元组+结构化身份幂等、事务全成全败、审计服务端注入 | 单测/API：`group_overrides` 越权字段拒绝；非法 `group_key` 拒绝；并发/超量零写入；原边不变；审计字段齐全；重放不新增边 |
| S9-5-U3-05 | 旧路径回归：`DocFlowDerivePanel`/首规则下推在灰度开关下保持等价；切流开关默认保守；移除旧代码前确认调用方清空 | 旧用例在开关两侧通过；无引用后可删旧面板（按最小必要，不提前删） |

**U4 生单后调整面板（依赖 A1–A3、S9-2b/S9-2c、S9-3 写开关）**

| 任务 ID | 交付物 | 验收 |
|---|---|---|
| S9-5-U4-01 | `DocFlowAdjustPanel` 只读预览：复用 S9-1 `/metrics/query`、`/reversal/preview`、`/trace`；展示受影响原边/下游/池余额、legacy 只读标记 | 预览零写入；legacy 行禁用编辑并说明原因；无新公式 |
| S9-5-U4-02 | 调整命令：调增经 derive normal 边、调减经唯一 append helper 写 `counter/reversal`（带 `reverses_edge_id/biz_ref_*`），与目标行状态同事务；禁止 UPDATE 分配量/`+=/-=`；旧 `reverse_edge` 仅兼容适配 | 原边不变、补偿边结构化锚/审计断言；超量/基准不可解析整单回滚；重放幂等；legacy 不被新写产生 |
| S9-5-U4-03 | 逆向/退货入口：取消/红字/退货走 S9-2/S9-3 命令与 S9-1 预检；UI 仅按 `flow_direction/edge_kind` 元数据展示并引导对应面板 | 权限/档位测试；不出现规则/前端直写逆向边；预检到提交数量一致 |

**U5 规则配置 UI 扩展（依赖 S9-2a 新字段 + S9-4 规则工作台）**

| 任务 ID | 交付物 | 验收 |
|---|---|---|
| S9-5-U5-01 | 规则工作台动态渲染 S9-2 新字段（schema 驱动，`display_fields/form_services/selection_conditions/aggregation/sort_by` 与 `edge_kind/idem_key_fields/reversal_anchor/origin_ref_fields/return_base_field`）；校验 issues/fix_hint 原样展示；租户覆盖/基线 diff | 新增字段无消费者或校验失败时发布按钮禁用；UI 无硬编码字段/枚举；租户包 roundtrip/base_hash/diff 测试通过 |

**C. 实施顺序与门禁**

1. U1 六项可并行（U1-01 先行），全部为只读契约/校验，不触发新迁移；完成后即可独立合入并供前端并行开发（MSW 契约）。
2. U2 → U3 依次推进；U3-04 需在 `S9-2` 写路径解禁后接真实写库测试（解禁前以 mock/契约测试 + 只读 simulate 验收，不得绕过 A1–A3 前置）。
3. U4 必须等 S9-2b/S9-2c/S9-3 完成；U5 跟随 S9-2a schema 字段与 S9-4 规则工作台。
4. 每个任务单独提交、附测试；元数据守卫（字段消费者、无硬编码枚举/BO、零写入、租户隔离、包 roundtrip）作为合入门禁。

### 11.7 S8 四个 manual pending 门禁（不落运行逻辑）

| 门禁 | 当前状态 | 决策前准备（只读材料） | 触发后动作（需重新评审立项） |
|---|---|---|---|
| `TG-L25-S8-01` 尾差/舍入 | pending（业务/财务/PM） | research 文档列明按比例/显式金额/舍入位数的选项矩阵与对数量守恒影响 | 若改金额公式，只改 metrics/映射层金额口径并补舍入测试；数量守恒优先不变 |
| `TG-L25-S8-02` UoM 换算 | pending（业务/架构/PM） | 明确换算主数据 owner、换算发生点（映射前/后）、基准量与分配量单位 | 增元数据 owner 与换算助手，指标按统一单位口径；需迁移/校验设计 |
| `TG-L25-S8-03` 组织作用域 | pending（架构/PM） | 评估边表/规则/池增 org 维度的 additive 方案与索引影响 | 若启用，边事实增组织列/租户内组织隔离谓词，先迁移评审后落码 |
| `TG-L25-S8-04` 链路可视化 | pending（产品/PM） | 评估只读图投影/查询接口（禁止第二事实源/物化快照） | 只做实时只读投影与前端展示，不写边、不缓存跨请求 |

### 11.8 依赖顺序与建议执行队列

1. **A1 评审冻结**（单一事实身份枚举、legacy 只读策略、可选数据迁移是否立项）→ 2. **A2/A3**（`v677` 边表列+索引 + append helper + legacy adapter）→ 3. **S9-2a**（`v678` 规则字段全链路，可先于 A3 合入但发布校验需检测身份列）→ 4. **S9-2b/2c/2d**（逆向写路径与回归）→ 5. **S9-3**（退货正向试点）→ 6. **S9-4**（规则配置 UI 收口）→ 7. **U4/U5**（通用工作台调整与收口）。**U1/U2/U3** 可自即日起与 A/S9-2 并行（只读契约与既有 normal 派生写路径），但 U4 调整/逆向/退货写入口必须等 S9-2c/S9-3 开关开放。B1/B2/B3 在 A2 后可并行，不阻断写路径；S8 四门禁仅等外部决策，不排入默认开发队列。
2. 每个切片独立提交、独立证据；迁移编号按实际落码时最新编号顺延（当前最新为 `v676`），提交前重查避免编号冲突；所有新增字段遵守 V-RR-09 元数据闭环，不接受“只存不消费”。

---

## 12. Trace 与单据流展示深入分析（v2.15，2026-12-23，规划稿；未改码）

> 本文承接 §11 落码后的展示层缺口：前端组件本身不是根因，**trace 聚合语义 / edges 查询能力 / 展示契约** 决定了页面能看到什么。以下为只读分析 + additive 契约细化，不改边表语义、不新增物化快照/跨请求缓存，遵循单一事实 D1–D8、R-SF-07/08 与 §7.4.3。

### 12.0 结论摘要

1. **头级详情页看不到行级边**：`DocFlowAdjustPanel` 用 `listEdges` 按头 BO+头 ID 查边，而 `list_edges()` 无头→行展开；`trace_records()` 已有展开但只用于 `DocFlowTracePanel`。展示层存在两套 scope 实现。
2. **S9 逆向/退货事实在 trace 中不可辨识**：`_EDGE_COLUMNS` 未返回 `biz_ref_type/biz_ref_id`；聚合只按 `(peer, rule_id)` 和 `signed_edge_qty(qty, sign)` 汇总；结构化 `rule_id=<base>#<ref_type>:<ref_id>` 会把同一规则的红字/反向边拆成多行并暴露内部后缀；`counter` 按 `normal` 符号计正，与 §0.1/§5.5“counter 扣减”语义不一致。
3. **展示层写路径不可达且提交契约不一致**：`DetailPageContent` 未向 `DocFlowAdjustPanel` 传 `writeEnabled`，默认只读文案已过时；`AdjustPanel.submitAdjust` 固定 `action=decrease` 且 `rule_id` 取原 normal 边规则、不传所选档位，后端必拒 `DOC_FLOW_ADJUST_ACTION_INVALID`；成功后不刷新边/指标/追溯。
4. **展示健壮性缺口**：`DocFlowTracePanel` 无错误态/空态且失败保留旧数据；`DocFlowPreviewPanel` 多目标组只追溯首张目标单；`DocFlowRuleWorkbench` 40 个 schema 字段平铺、忽略 `widget=textarea`。
5. **目标**：新增只读投影层 `doc_flow_projection`（唯一派生字段/符号/legacy 判定），`/trace` 与 `/edges` 做 additive 扩展，前端按契约渲染并补齐状态闭环；不引入第二公式/第二状态源。

### 12.1 现状代码核验（证据）

| # | 证据位置 | 现状 | 展示影响 |
|---|---|---|---|
| E1 | `doc_flow_service._EDGE_COLUMNS` | 含 `edge_kind/reverses_edge_id/quantity_sign/status`，**缺** `biz_ref_type/biz_ref_id` | 展示层无法显示红字单/贷项单/原单行结构化锚 |
| E2 | `doc_flow_service._aggregate_edges` | 聚合键 `(对端 bo, 对端 id, 对端 item, rule_id)`；`quantity += signed_edge_qty(qty, sign)`；仅 `status='active'` 计数 | S9 结构化 `rule_id` 后缀拆行；legacy `#red:` 后缀同样拆行；counter 方向错误 |
| E3 | `doc_flow_batch_engine` / `doc_flow_derive_engine`（S9-2c 已落） | red_ink 写 `quantity_sign='red'`；counter 写 `quantity_sign='normal'` + `edge_kind='counter'`；reversal 按原边反号 | `signed_edge_qty` 仅看 sign：counter 被计正、撤销红字（reversal+normal）计正——需按 `edge_kind + sign` 统一符号表 |
| E4 | `doc_flow_reversal.py` legacy 路径 | `reverse_edge` 原地 `status='reversed'` 并级联；legacy 红/反向边用 `derive_key` `red:/count:/rev:` 或 `rule_id #red:` 识别 | 展示需区分 legacy 兼容数据与 S9 结构化事实，且禁止对 legacy 行发起新写 |
| E5 | `doc_flow_service.list_edges` | 仅按 `source_bo+source_id` 或 `target_bo+target_id` 等值过滤；返回无 `expanded/line_scope` | 头级详情页 `AdjustPanel` 边列表为空；行级边不可选 |
| E6 | `DocFlowAdjustPanel.submitAdjust` | 固定 `action='decrease'`；`rule_id = selectedEdge.rule_id`（原 normal 规则）；payload 无所选 `tier/edge_kind`；成功后不 reload | 写操作必失败；档位与规则不一致；页面停留在旧数据 |
| E7 | `DetailPageContent.vue` | 仅传 `object-type/object-id`，未传 `writeEnabled`；注释仍为“写路径未开放”；`AdjustPanel` 默认 `writeDisabledReason` 文案过时 | 写能力不可达；用户看到错误原因 |
| E8 | `DocFlowTracePanel.vue` | `reload()` 只有 `try/finally` 无 `catch`；失败不提示且保留旧数据；无空态；表格列无 S9 字段/legacy 标记 | 接口失败时静默/串旧单；逆向链无法辨识 |
| E9 | `DocFlowPreviewPanel.vue` | `traceGroup` 只取 `entries[0].target_id`；`refreshPreview` 不清旧 `result`；`blockingIssues` 未去重；`props.loading` 未消费 | 多目标组追溯不完整；重新预览后结果可能过期；阻断项重复 |
| E10 | `DocFlowRuleWorkbench.vue` | schema 字段全部平铺为一行 input/select；JSON 字段忽略 `widget=textarea`，仅 blur 时解析 | 40 字段密集难编辑；JSON 输入错误提示滞后 |
| E11 | 展示样式 | `TracePanel` 用 `el-table/el-alert`，`AdjustPanel/PreviewPanel` 用原生 table/button/select | 视觉、空态、loading、a11y 不一致 |

### 12.2 Trace 契约 v2（additive，向后兼容）

**端点不变**：`GET /api/v2/doc-flow/trace?bo=<BO>&id=<ID>`；不新增写入；不落快照/缓存。响应保留现有顶层字段（`object/root_object/root_id/upstream/downstream/expanded/line_scope/truncated`），新增/additive：

#### 12.2.1 顶层 additive 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema_version` | str | 固定 `"doc-flow-trace-v2"`，供前端判定字段可用性；旧消费者忽略 |
| `legend` | object | 只读图例元数据：`edge_kinds` / `quantity_signs` / `flow_directions`，必须从声明式元数据 owner（`doc_flow_metrics.yaml` 事实枚举/流向 + `doc_flow_schema` 字段枚举）读取并校验一致，投影层不得新写 literal 枚举；前端不硬编码枚举 |
| `scope_mode` | str | `head_expanded` / `direct` / `line_to_head`，说明本次 scope 解析路径，便于调试与展示提示 |

#### 12.2.2 聚合与分组（目标口径，覆盖 header-trace spec §4.3 在 S9 场景下的口径）

- 聚合键：`(peer_bo, peer_id, peer_item, display_rule_id, pool)`。
  - `display_rule_id` **只能由图关系派生**（§12.7.1 审视修订，禁止 `rule_id.split('#')` 字符串拆解）：沿 `reverses_edge_id` 上溯到根原边，取其 `rule_id`（链深上限 8，环/缺失兜底为自身 `rule_id` 并置 `orphan_compensation=true`）；legacy `#red:`/`#count:`/`#rev:` 后缀映射**仅由唯一 legacy 适配器**在读取期处理，不得成为通用身份规则。
  - `rule_id` 仍返回存储原值，另返回 `raw_rule_ids`（实际存储 rule_id 去重集合）与 `originating_rule_id`（根原边规则，缺失时为空）。
  - 含 `pool` 防止同对端跨池被错误合并（S9 多池场景）；`display_rule_id` 仅本次响应派生，不落库、不作幂等键/联表键。
- 数量符号**唯一公式**（由声明式 owner `doc_flow_metrics.yaml` 的 sign 规则生成 SQL/Python 实现，入口 `doc_flow_metrics.signed_edge_qty(edge_kind, quantity_sign, quantity)`；trace/metrics/preview/消耗视图/对账全部消费同一实现，禁止第五份副本；详见 §12.7.2 修订，不得只改 trace 而留下 `SIGNED_ACTIVE_SUM_SQL`/`_MEASURE_SQL`/视图旧公式）：

| `edge_kind` | `quantity_sign` | 净额符号 | 说明 |
|---|---|---|---|
| `normal` | `normal` | `+quantity` | 正向/退货正向 |
| `normal`（legacy 红字） | `red` | `-quantity` | legacy 兼容事实 |
| `red_ink` | `red` | `-quantity` | S9 结构化红字 |
| `counter` | `normal`/`red` | `-quantity` | S9 部分冲销，按扣减计 |
| `reversal` | `red`（原 normal 反号） | `-quantity` | 补偿正向边 |
| `reversal` | `normal`（原 red 反号，撤销误红字） | `+quantity` | 抵消红字 |
| 其他/未知 | `red` | `-quantity` | fail-safe 按 sign |
| 其他/未知 | `normal` | `+quantity` | fail-safe |

- `status != 'active'` 不进入净额与 `edge_count`；计入 `raw_count` 并置 `has_retired=true`（legacy `reversed` 只读兼容，不参与新写）。
- 聚合项字段（additive，保留原有 `peer_bo/peer_id/peer_item/rule_id/quantity/unit/edge_ids/edge_count/raw_count/first_derived_at/last_derived_at`）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `display_rule_id` / `originating_rule_id` / `raw_rule_ids` | str / str / list[str] | 图关系派生的展示分组规则名、根原边规则、真实存储 rule_id 集合 |
| `originating_edge_id` / `orphan_compensation` | str / bool | 沿 `reverses_edge_id` 上溯到的根原边；链断/环/超深时为 `true`（只读兜底，不主导归并） |
| `pool` | str | 所属池 |
| `quantity` | float | 统一符号净额（公式见上表），`round(...,6)` |
| `gross_qty` / `red_qty` / `counter_qty` / `reversal_qty` | float | 分项量（正向量、红字量、反向量、补偿量绝对值；供展示拆解，不参与守恒判定） |
| `quantity_sign`（聚合） | 省略 | 聚合混合符号，不输出单一 sign；由分项字段解释 |
| `edge_kinds` | list[str] | 出现的边类型（`normal/red_ink/counter/reversal`） |
| `balanced` | bool | `abs(quantity) < ε`，保留不隐藏 |
| `legacy` | bool | 任一边被唯一 legacy 适配器判定为 legacy 兼容数据（判定逻辑见 `doc_flow_legacy_adapter`，投影层不得自建字符串前缀检测） |
| `has_retired` | bool | 是否含非 active 历史边 |
| `biz_refs` | list[object] | `{biz_ref_type, biz_ref_id, edge_kind, quantity, direction}` 去重（上限 50，超出置 `facts_truncated`） |
| `reverses_edge_ids` | list[str] | 被补偿边 ID 列表（去重，上限 50） |
| `facts` | list[object] | 单边只读投影：`{edge_id, edge_kind, quantity_sign, quantity, reverses_edge_id, biz_ref_type, biz_ref_id, derived_at, legacy, status}`（上限 50；`facts_truncated` 标记）——供展示层下钻，不额外请求 `/edges` |

- 说明：`facts` 是同一 SQL 结果的内存投影，不是第二事实源/物化；`edge_ids` 仍返回全部 active 边 ID（既有契约）。
- 兼容：无 S9 数据的旧库响应新增字段为默认值，原字段值不变；既有测试断言 `quantity/edge_count/rule_id` 在 normal-only 场景保持等价。`counter` 符号变化属于目标口径修正，需更新现有 counter 相关断言并登记于验收。

#### 12.2.3 legacy 只读分类（唯一入口）

后端新增只读投影模块（建议 `meta/core/doc_flow_projection.py`，纯函数、无状态/无缓存）；legacy 判定抽到唯一只读适配器（建议 `meta/core/doc_flow_legacy_adapter.py`，§12.7.1 审视修订）：

- `edge_flow_direction(edge_kind) -> 'forward'|'reverse'`：读取声明式 owner（`doc_flow_metrics.yaml` `flow_direction_by_edge_kind`），不得与 `doc_conversion_contract` 常量双写。
- `edge_signed_qty(edge_kind, quantity_sign, quantity) -> float`：调用 `doc_flow_metrics.signed_edge_qty`（配置驱动唯一公式），禁止复制公式。
- `legacy_adapter.classify_edge(row)` → `{legacy, kind, base_rule_id?}`：**唯一**识别 legacy `status='reversed'` / `derive_key` 前缀 / `#red:` 旧后缀的地方；`doc_flow_metrics`、`doc_flow_reversal` 守恒守卫、`doc_flow_projection` 均复用它，禁止新增第二套前缀判断。S9 新写（有 `biz_ref_*`/`edge_kind`/`reverses_edge_id`）恒为非 legacy。
- `project_edge(row)`：字段列表由 `doc_flow_schema._build_edge_meta()` 派生（不得在投影/new API 中维护第二份列清单），输出展示字段（含 `signed_qty/flow_direction/legacy/unknown_kind`，不含 `tenant_id`）。
- `project_trace_item(...)`：聚合项 + `facts/biz_refs/legacy/...`；`facts` 与 `/edges` 必须调用同一 `project_edge`（契约快照测试比对）。
- 未知 `edge_kind`/`quantity_sign` 值：读取期不崩溃，按 sign fail-safe 计号并标 `unknown_kind=true`；写入/发布期仍 fail-closed（不得借读取容错绕过校验）。

`/edges`、`/trace`、`/reversal/preview` 全部通过该模块输出 `flow_direction/legacy/signed_qty`，前端不得自行重算符号/legacy/流向；响应 DTO 字段须登记进契约快照/消费者守卫（T1 交付）。**租户隔离**：`/edges` 与 `/trace` 查询必须补 `tenant_id = 当前租户（缺省 1）` 谓词（与 metrics/`list_sources` 一致），跨租户不可见，补隔离测试。

### 12.3 `/edges` additive 扩展（支撑调整面板 scope 与下钻）

- 请求保持既有 `source_bo+source_id|source_item` / `target_bo+target_id` 两种方式；新增可选：
  - `expand=true|false`（默认 `false`，保持旧契约逐字段不变）：为 `true` 时复用 `trace_records` 的 `_resolve_scope()`，接受头 BO+头 ID/行 BO+行 ID，返回同名 `expanded/line_scope/truncated/scope_mode` 字段。
  - `edge_ids=<id,id,...>`（可选，上限 200）：按精确边 ID 查询（用于 `trace.facts`/`edge_ids` 下钻）；与 scope 参数互斥，权限校验同 `/trace`。
- 响应 `items[]` 在原有列基础上新增 `biz_ref_type/biz_ref_id/flow_direction/legacy/signed_qty/unknown_kind`；列清单由 `doc_flow_schema._build_edge_meta()` 派生（避免第二份 `_EDGE_COLUMNS` 漂移），`SELECT` 只读、不返回 `tenant_id`、查询补 `tenant_id` 谓词。
- `edge_ids` 与 `expand` 共用同一租户/权限过滤；`expand` scope 解析复用 `_resolve_scope`，不复制头→行逻辑。
- 错误码：缺过滤参数沿用 `DOC_FLOW_EDGE_FILTER_REQUIRED`；`edge_ids` 格式非法新增或复用 `DOC_FLOW_TRACE_ARGS_REQUIRED`（评审冻结）；无读权限 `DOC_FLOW_FORBIDDEN`。

### 12.4 前端展示组件契约

#### 12.4.1 `DocFlowTracePanel`（追溯展示）

- **列**：对端单据/单号/行、规则（显示 `base_rule_id`，`legacy`/多 raw 规则时显示徽标与 tooltip）、`数量（净额）`、分项（`gross/red/counter/reversal` 仅非零展示）、`类型`（`edge_kinds` 徽标：正向/红字/部分冲销/补偿）、`结构化锚`（`biz_refs` 摘要）、`边数`（`edge_count/raw_count`）。
- **状态**：`loading` 骨架；`error` 错误框展示 `errorMessage + errorFixHint`（复用 `deriveGuards`），失败时清空或保留但标注错误，禁止显示旧单据数据；`empty` 文案；`truncated` 提示；`balanced` 行灰显并显示“已平衡”；`legacy` 行显示“legacy 兼容数据（只读）”。
- **下钻**：点击聚合行展开 `facts` 明细（展示单边 sign/kind/anchor/reverses/derived_at），不额外请求；`facts_truncated` 时提示“明细已截断，点击查看全部”（可调用 `/edges?edge_ids=`）。
- **交互**：可选 emit `select-peer` 供父级跳转；watch 采用 immediate 单入口避免重复请求；切换对象时先清空旧数据。
- **数据来源**：仅 `traceDocuments`，不自行聚合/计算符号；枚举从 `legend` 读取，无硬编码。

#### 12.4.2 `DetailPageContent`（入口与布局）

- **能力判定**：调整写入口由后端能力/权限（effective rule `rule_permissions` + 写开关/`capabilities`，具体来源在 U-API 契约中统一）驱动，不在 Vue 硬编码；未开放时传 `writeDisabledReason`（如“当前环境未开启调整写操作”），禁止使用过期的“需 S9-2c/S9-3”文案。
- **约定**：`DocFlowDeriveLauncher`（追加/拉上游正向）与 `DocFlowAdjustPanel`（调增/调减/红字/取消/退货预检）职责分离；`adjustVisible` 懒加载；`docFlowMatched=false` 不渲染整个区块；历史只读视图 `viewReadonly` 强制只读。
- **布局**：追溯结果与调整预检分节展示；加载/错误独立，不互相阻塞。

#### 12.4.3 `DocFlowAdjustPanel`（调整/逆向/退货）

- **边列表**：调用 `listEdges({..., expand: true})` 获取头→行边并显示 `expanded/line_scope` 提示；列增加 `quantity_sign`、`flow_direction`、`biz_ref_*`、`legacy`；`legacy` 行禁选/只读原因；`edge_kind=red_ink/counter/reversal` 行与 normal 行视觉区分。
- **调整规则解析**：从 effective rules 过滤 `edge_kind in (red_ink,counter)`（以及取消场景的可用规则/能力），提供“调整规则”选择（默认按选中 `tier` 匹配：cancel→对应取消能力/规则，partial→counter 规则，red→red_ink 规则）；若无法匹配则禁用提交并给 `blocked_reason`，禁止拿原 normal 规则提交。
- **提交 payload**：携带选定调整 `rule_id`、`action='decrease'`、`original_edge_id`、`quantity`、`tier/edge_kind`（后端按规则 edge_kind 校验一致）、可选 `target.mode/append id`、`force+reason`；提交前必须已有当前 payload 的预览结果（预览/提交同构，数量/档位变化使预览失效需重算）。
- **成功后**：刷新 `listEdges`、`trace`、`metrics` 与本地预览；展示 `writes/replay/edge_kind/original_edge_id/new_edge_id/biz_ref_*`；幂等重放提示“已存在同一调整”。
- **退出/异常**：切换对象清空选择与结果；`applyError` 展示 `fix_hint`；403/409 语义与原样透传。
- **退货预检 tab**：保留只读预检；当存在退货正向可用规则时给出“去生成退货单（追加/拉上游）”引导，不在此 tab 直写逆向边。

#### 12.4.4 `DocFlowPreviewPanel`（派生预览结果）

- 溯源分组：`traceGroup` 应支持该组全部目标 ID（遍历 `target.ids` 或展开多目标），或者展示目标列表并逐个追溯；不得静默只取首张。
- 状态：重新预览/改 payload 时清空旧 `result/error/failureLocation`；`blockingIssues` 按 `code+path+message` 去重；`props.loading` 参与按钮/占位；`traceByGroup` 展示 S9 追溯摘要时复用 `DocFlowTracePanel` 契约字段。
- 结果行：显示 `edge_kind/flow_direction/quantity_sign`（若后端返回），保持零写入预览标记。

#### 12.4.5 `DocFlowRuleWorkbench`（规则字段展示）

- 动态字段按 `schema` 的 `widget` 渲染：`select`→下拉（选项来自 `enum`/`enums`）、`textarea`→多行输入（JSON 字段实时校验，错误就地展示且禁用保存/发布）、`input/number/switch`→对应控件；字段按 `semantics`/S9 分组折叠，不改变底层 JSON 契约。
- `flow_direction` 为只读派生徽标；发布按钮在 `validationIssues.length>0` 时禁用（已落）；新增字段在无元数据/无消费者时显示元数据门禁错误。
- 所有枚举/字段名来自 effective DTO/schema，无本地硬编码。

#### 12.4.6 一致性与可访问性（P2）

- 统一 `el-table` 或原生组件到同一套视觉规范（loading/empty/error/按钮/表单间距/暗色主题变量）；关键操作/单选/折叠加 `aria-*` 与键盘可达；`AdjustPanel` 表格与 `PreviewPanel` 结果保持一致的 `fix_hint` 呈现。

### 12.5 切片与验收（T-系列）

| 切片 | 交付物 | 验收 |
|---|---|---|
| T1（后端投影与 trace v2） | `doc_flow_projection.py` 只读投影 + `doc_flow_legacy_adapter.py` 唯一 legacy 适配器；声明式 sign 规则生成的唯一公式（metrics/trace/preview/消耗视图/Σ 共用，含视图重建/迁移方案）；trace 聚合键/字段/legacy/facts；列清单从 `_build_edge_meta()` 派生；DTO 字段消费者守卫 | 单测：counter 净额扣减、reversal 撤销红字加回、`display_rule_id` 按 `reverses_edge_id` 归并（含链断/环 `orphan_compensation`）、**禁止 split('#') 的静态守卫**、legacy 徽标仅经适配器、`facts/biz_refs` 截断、无 S9 旧库字段默认兼容、跨租户不可见、零新增写入；视图/metrics/trace 同口径对比；旧公式引用清零扫描；`test_doc_flow_metrics.py`/`test_doc_flow_trace.py` 回归通过 |
| T2（/edges additive） | `expand=true`（复用 `_resolve_scope`）+ `edge_ids` 过滤 + 响应新增字段；租户谓词/权限/兼容；与 trace.facts 共用 `project_edge` | 单测：头 BO+头 ID 返回行级边与 `expanded/line_scope`；旧 4 种调用逐字段不变；facts 与 `/edges` 字段快照一致；跨租户隔离；无权限 403；超限截断 |
| T3（TracePanel） | S9 列/徽标/分项/legacy/平衡行/`facts` 下钻/错误空态/去重请求 | Vitest：加载/错误含 fix_hint/空态/结构化红字净额/legacy 只读/展开明细不请求 `/edges`；旧 trace 字段回归 |
| T4（AdjustPanel + DetailPage） | 头→行边列表、调整规则选择与 tier 映射、payload 预览提交同构、成功刷新、`writeEnabled` 能力驱动与真实 disabled 文案、退货引导 | Vitest：头级详情页能选行边；无 red/counter 规则时禁用并给原因；提交 payload 含正确规则与档位；成功后重新拉取/显示结果；legacy 不可选；写开关关闭只读原因正确 |
| T5（PreviewPanel + RuleWorkbench） | 多目标追溯、旧结果清理、issues 去重、loading；schema widget/分组/JSON 就校 | Vitest：多目标逐个追溯；重新预览清空旧结果；JSON 非法即时禁用；textarea 渲染；无硬编码枚举 |
| T6（一致性，可选） | 统一样式/空态/a11y | 视觉/键盘回归 + 组件测试 |

**合并门禁**：修改后运行相关后端单文件 `test.py --file`（前后端分别）、`lint_tests --changed`、`metadata_gate`、`check_agent_knowledge --strict`；每切片独立提交。**兼容回滚**：所有响应字段 additive，前端可按 `schema_version`/字段缺失降级；无迁移（T1 不改表）；如回退只需前端忽略新增字段、后端保留旧字段计算路径（`signed_edge_qty` 切换前后需以回归测试对比并记录 counter 口径变更）。

### 12.6 开放问题（评审冻结）

| # | 问题 | 默认建议 |
|---|---|---|
| Q-T1 | trace 是否在 `facts` 返回完整单边（新增响应体积）还是下钻时再请求 `/edges?edge_ids=`？ | 默认 `facts` 最多 50 条、超出 `facts_truncated=true`，前端下钻再按需请求；避免首屏过大 |
| Q-T2 | `counter` 净额是否统一按扣减展示（影响 trace 旧断言）？ | 统一扣减（S-RR-02/§5.5 目标口径），在 T1 更新断言并记录变更 |
| Q-T3 | 调整写入口的 `writeEnabled` 能力来源：effective rule `rule_permissions` + 写开关，还是独立 `/capabilities`？ | 优先复用 effective DTO 权限/开关字段；没有则新增只读 capabilities 端点，禁止前端硬编码 |
| Q-T4 | 多目标组追溯展示是逐目标请求 `/trace` 还是后端 `/trace` 支持批量 `ids`？ | 首期前端逐目标调用（数量小、零后端改动）；后续如多目标常见再评估批量 |
| Q-T5 | `legend` 是否由后端投影层常量输出，还是复用 schema/contract 元数据？ | **v2.16 审视修订：必须引用声明式 owner**（`doc_flow_metrics.yaml` 事实枚举/流向 + `doc_flow_schema`/`doc_flow_rule.yaml` 字段枚举），并加枚举三方一致性守卫；禁止投影层自写 literal 或 contract/yaml 双 owner；前端只消费 |

### 12.7 单一事实与元数据模型驱动审视结论（v2.16，2026-12-23，只读审视；已回改 §12 正文）

> 审视基准：`spec-doc-flow-single-fact-model-2026-11-05.md` D1–D8 / R-SF-03/04/06/07/08/12，`spec-doc-flow-metadata-platform-2026-12-22.md` 四原则（声明可执行、字段有消费者、读写 fail-closed、代码扩展只做代码）。§12 v2.15 原稿有 6 处违反/滑向“第二公式、第二身份、第二适配器/第二 owner”，逐条修订如下。

#### 12.7.1 单一事实审视（D1–D8）

| 判据 | 原稿表现 | 结论 | 修订落点 |
|---|---|---|---|
| D1/D3/R-SF-03/04 边为不可变事实、冲销追加 | trace 计划只读投影，无写入/无原地改状态 | 符合；补充：**不可把 `display_rule_id/originating_rule_id` 落库或作为幂等/唯一键**，仅响应内派生 | §12.2.2 |
| D4 每数量单一权威（边存分配量） | trace 用边数量汇总而非读目标单/计划行 | 符合；补充前端不得二次计算净额，只展示后端 `signed_qty` | §12.4.1 |
| D5/R-SF-06/08 身份结构化，不靠字符串前缀 | **违反**：原稿 `base_rule_id = stored_rule_id.split('#',1)[0]` 属于新展示层字符串拆身份，且 legacy `#red:` 与结构化 `#ref:` 混用同一套解析 | 改为图关系派生：沿 `reverses_edge_id` 上溯根原边取 `rule_id`；环/链断/超深 fail-safe 标 `orphan_compensation`；legacy 后缀映射只允许出现在唯一适配器 | §12.2.2、§12.2.3、T1 静态守卫 |
| D7 规则语义元数据化、`flow_direction` 派生只读 | 原稿仅说投影层输出，但现状已有 `doc_flow_metrics.yaml:flow_direction_by_edge_kind` 与 `doc_conversion_contract.FLOW_DIRECTION_BY_EDGE_KIND` **双 owner**；再加投影层会成第三份 | 冻结声明式 yaml 为 owner；contract 常量改为由 yaml 派生/校验或删除；投影/前端仅消费 | §12.2.1、§12.2.3、§12.7.2 |
| R-SF-07/G5 消耗量公式单一实现 | **违反**：原稿只改 `signed_edge_qty` 签名，未列现状多处旧公式：`SIGNED_ACTIVE_SUM_SQL`、`pool_consumed_sql`、`_MEASURE_SQL['signed_quantity']`、`_build_consumed_view_meta()` 视图定义、preview 仅查 `quantity_sign='normal'` 原边；只改 trace 会留 4+ 份副本，且 `counter` 在 consumed/view 仍计正 | 符号语义声明化：`doc_flow_metrics.yaml` 声明 `sign_by_edge_kind`（normal:+、red_ink:−、counter:−、reversal:按 sign 反号），由唯一 SQL 表达式生成器与 Python 求值器共享；调用点清单进 T1 验收；消耗视图定义变更需同步/迁移重建（新增迁移编号顺延，不改边数据） | §12.2.2、T1、§12.7.2 |
| R-SF-12 追溯按图遍历、不加固定视图 | `/trace` 既有多跳 scope；新聚合以图关系归并比字符串拆更符合图遍历 | 符合；补充 `display_rule_id` 解析批量取根边（禁止 N+1），缺失原边不报错只标记 | §12.2.2 |
| 唯一 legacy 适配器（§0.4 / 元数据平台） | **滑向第二适配器**：现状 legacy 识别散落 `doc_flow_metrics`（legacy_reversed/filters）、`doc_flow_reversal._legacy_red_sum`、`doc_flow_preview`（normal-only 假定）；原稿再加 `projection.is_legacy_edge` 会成为第 4 处 | 新增唯一 `doc_flow_legacy_adapter.py`（只读），现有 legacy 判定逐步迁入并复用；投影/展示不得自建前缀判断；legacy 只读不参与新写/归并身份 | §12.2.3、T1、§12.7.2 |
| 单一租户事实边界 | **缺口**：现状 `/edges`、`/trace` 查询均无 `tenant_id` 谓词（此前仅修了 `list_sources` join），跨租户边可能被展示；与 metrics 的租户过滤不一致 | 只读查询统一补当前租户谓词（缺省 1），`expand/edge_ids/facts` 同路径生效；补跨租户隔离测试；不改边表 | §12.2.3、§12.3、T1/T2 |
| 不落第二事实源/无物化缓存 | `facts` 为同次 SQL 的内存投影；`legend/display_rule_id` 响应派生 | 符合；T1 约束不得新增表/物化视图/跨请求缓存，`facts` 超限只截断+下钻，不落库 | §12.2.2、§12.5 合并门禁 |

#### 12.7.2 元数据模型驱动审视（四原则）

| 原则 | 现状/原稿问题 | 审视结论与修订 |
|---|---|---|
| 声明可执行（枚举/公式/语义来自元数据，代码只做通用执行） | 1) 事实 `edge_kind` 有 4 值（含 `reversal`）而规则 `edge_kind` 有 3 值（normal/red_ink/counter），现状散布于 `doc_conversion_contract.EDGE_KINDS`、`doc_flow_rule.yaml:enum_values`、`doc_flow_metrics.yaml` filters、本次新增 `legend`；2) `flow_direction_by_edge_kind` 在 yaml 与 contract 双写；3) 符号公式 SQL/Python 多处手写 | **冻结 owner 分工**：事实枚举+流向+sign 规则 owner = `doc_flow_metrics.yaml`（可执行声明）；规则字段枚举 owner = `doc_flow_rule.yaml`（3 值，须为事实枚举子集）；`doc_conversion_contract` 常量改为从 owner 读取/校验或删除重复；`doc_flow_projection.legend` 只能投影上述元数据；新增守卫测试断言 规则枚举⊆事实枚举、流向映射键==事实枚举、schema/config/legend 一致；符号公式由配置生成唯一 SQL 表达式+Python 求值器 |
| 字段有消费者（新增字段必须声明+有下游消费） | 原稿新增 `schema_version/legend/scope_mode/display_rule_id/*_qty/edge_kinds/biz_refs/reverses_edge_ids/facts/orphan_*` 等字段，但未登记契约快照/消费者矩阵；`facts` 与 `/edges` 有双投影风险；`_EDGE_COLUMNS` 手写清单与 schema 字段清单并存 | T1 需提交 trace/edge DTO 契约快照（字段/类型/默认值/上限）与消费者对照（TracePanel/AdjustPanel/PreviewPanel/测试）；前端必须消费 `signed_qty/legend/legacy` 等派生字段；`_EDGE_COLUMNS` 改由 `doc_flow_schema._build_edge_meta()` 派生；`facts` 与 `/edges` 共用 `project_edge` 并以快照测试比对；未登记/无消费者的字段不得进响应 |
| 读写 fail-closed | 未知 `edge_kind/sign` 若静默按正数会误导净额；`display_rule_id` 链断/环可能错归并；删除/升级旧视图公式存在漂移风险 | 写入/发布期枚举与元数据闭环保持 fail-closed；读取期未知值按 sign fail-safe 并标 `unknown_kind=true`/告警字段（不崩、不伪装已知）；`display_rule_id` 环/超深/缺根边标 `orphan_compensation=true` 且不跨组错误合并；视图重建/迁移须有 verify（断言新公式生效、旧库可升级、不改边数据） |
| 代码扩展只做代码（新增 BO/字段/规则不改投影/视图 SQL） | 原聚合若用字符串拆 `rule_id` 或按 BO 特判即破坏通用性；`facts` 若对特定 BO 加分支同样违规 | `doc_flow_projection` 必须 BO 无关、无域分支；`display_rule_id` 走通用 `reverses_edge_id` 图关系；新增 BO/规则只需元数据即可被 trace 投影展示（T1 验收加 1 个通用性用例或复用 R-SF-12 AC-SF-11） |

#### 12.7.3 对 §12 正文的修订清单（已回改）

1. §12.2.2 聚合键由 `base_rule_id`（字符串 split）改为 `display_rule_id`（`reverses_edge_id` 图关系派生），新增 `originating_rule_id/originating_edge_id/orphan_compensation`，`raw_rule_ids` 保留真实存储值；禁止 `split('#')` 作为身份/分组逻辑（仅 legacy 适配器内部可做映射）。
2. §12.2.2 符号公式改为声明式 owner `doc_flow_metrics.yaml:sign_by_edge_kind` 生成唯一 SQL/Python 实现；补充调用点清单（`SIGNED_ACTIVE_SUM_SQL`、`pool_consumed_sql`、`_MEASURE_SQL.signed_quantity`、消耗视图定义、metrics/trace/preview），视图定义变更纳入迁移+verify；不随之切换的话 T1 不通过。
3. §12.2.1 `legend` 改由声明式 owner 读取；明确事实枚举（4 值）与规则枚举（3 值）owner 分工，消除 yaml/contract 双写，新增枚举一致性守卫。
4. §12.2.3 新增唯一 `doc_flow_legacy_adapter.py`；投影层/展示层不再自建 legacy 前缀检测；现有散落 legacy 判定迁入复用。
5. §12.2.3/§12.3 `/edges` 与 `/trace` 统一补租户谓词（缺省 1），`expand/edge_ids/facts` 同路径生效；列清单从 `doc_flow_schema` 派生；`facts` 与 `/edges` 共用 `project_edge`，补 DTO 契约快照与消费者守卫。
6. §12.4 前端枚举/状态只消费 `legend`/schema/contract，不得在 Vue 维护第二份枚举/符号映射；展示直接使用后端 `signed_qty/flow_direction/legacy`。
7. §12.5 T1/T2 验收新增：图关系归并及链断/环用例、禁止 split 静态守卫、视图/metrics/trace 同口径对比、旧公式引用清零扫描、跨租户隔离、DTO 快照/消费者守卫、未知值只读兜底；§12.6 Q-T5 更新为声明式 owner。

**审视结论**：v2.16 修订后，§12 满足单一事实（边唯一事实、图关系而非字符串做归并、唯一符号公式、唯一 legacy 适配器、租户边界统一）与元数据驱动（枚举/流向/符号声明化且单 owner、字段声明+消费者闭环、读写 fail-closed、通用无 BO 特判）。仍未改码；T1 起按修订后的验收项执行。

### 12.8 T1–T6 落码记录（v2.17，2026-12-23）

| 切片 | 落码文件 | 验收结果 |
|---|---|---|
| T1 | `meta/config/doc_flow_metrics.yaml`（`sign_by_edge_kind`/`quantity_signs` 声明式 owner）；`meta/core/doc_flow_metrics.py`（配置生成唯一 SQL 表达式 + `signed_edge_qty(edge_kind,sign,qty)`；`SIGNED_ACTIVE_SUM_SQL`/`pool_consumed_sql`/measure 同口径）；`meta/core/doc_flow_legacy_adapter.py`（唯一只读 legacy 适配器）；`meta/core/doc_flow_projection.py`（`project_edge`/`aggregate_trace_edges` 图关系归并/facts/legend/unknown 兜底；列由 `_build_edge_meta` 派生）；`meta/migrations/v679__doc_flow_consumed_view_sign_v2.py`（视图重建+verify）；`meta/core/doc_conversion_contract.py`（删除重复流向映射） | `test_doc_flow_trace.py` 20 passed（新增 6：枚举闭合/符号公式/图归并/legacy+orphan/租户/edge API）；`test_doc_flow_metrics.py` 17 passed；`test_doc_flow_identity_append.py` 8 passed（新增 v679 升级/取号/verify/rollback）；`migration_lint` 0 FAIL |
| T2 | `meta/services/doc_flow_service.py`（`list_edges` 增 `expand`/`edge_ids`/租户谓词/投影字段；`trace_records` 租户谓词+根边批量加载+schema_version/legend/scope_mode）；`meta/api/doc_flow_api.py`（`_EDGE_ARGS` 增 expand/edge_ids + scope 权限） | 同文件测试：头 BO expand 返回行边+`line_scope`；`edge_ids` 互斥/跨租户隔离；默认调用逐字段向后兼容；`test_doc_flow_service.py` 13 passed；API `test_doc_flow_api.py` passed |
| T3 | `DocFlowTracePanel.vue`（S9 列/分项/类型/锚/legacy/已平衡/历史边/facts 展开不请求/错误兜底+fix_hint/空态/截断/切换清旧数据）；`DocFlowTracePanel.spec.js`（新增 3） | `DocFlowTracePanel.spec.js` 3 passed |
| T4 | `DocFlowAdjustPanel.vue`（头→行 `expand:true` 单请求、调整规则选择与档位映射、payload 含 rule/tier/edge_kind、成功后刷新边/追溯/指标、legacy/无规则阻断说明、默认文案更新）；`DetailPageContent.vue`（`docFlowWriteEnabled/docFlowWriteDisabledReason` capability 透传、只读/历史视图强制只读）；`doc_flow_service.adjust_apply`（tier/edge_kind 与规则一致性校验） | `DocFlowAdjustPanel.spec.js` 9 passed；`test_doc_flow_s9_write_paths.py` 11 passed（含档位/kind 不一致 fail-closed）；`doc_flow_service.py adjust_apply` 回归 |
| T5 | `DocFlowPreviewPanel.vue`（多目标逐个追溯/清旧 result+trace/issue 去重/消费 loading/结果行 S9 字段）；`DocFlowRuleWorkbench.vue`（widget 渲染含 textarea、元数据分组折叠、JSON 即时校验错误就显+禁用保存/发布、`flow_direction` 取 DTO 元数据）；`doc_flow_workbench_contract`（enums 增加 `flow_direction_by_edge_kind`） | `docFlowDeriveU3.spec.js`/`DocFlowRuleWorkbench.spec.js`/`docFlowDeriveWorkbench.spec.js` 全通过；`test_doc_flow_workbench_contract.py` 13 passed |
| T6 | TracePanel/AdjustPanel/PreviewPanel 统一 CSS 变量、按钮 aria-expanded、错误/fix_hint/空态/loading 文案；关键操作可键盘触达 | 组件测试覆盖状态闭环；最小样式统一（未引入额外依赖） |

**回归边界备注**：`test_doc_flow_edges_all.py` 测试夹具补 `tenant_id/biz_ref_type/biz_ref_id` 条件加列以对齐 S9 schema（23 passed）；`test_doc_flow_metrics.py` 的 returned/returnable 缺结构化引用用例在零边/有结构化边时保持 resolved、在仅有 legacy 无边引用时 fail-closed；未新增表/物化缓存/写路径。

### 12.9 全量遗漏复查（v2.18，2026-12-23，已补码/回归）

> 复查范围：S9 规格 §11/§12、playbook §5/§6、TODO S9 项、`meta/core/doc_flow*`、`doc_flow_service/api`、`DocFlow*` 与 `DetailPage*` 组件。以下为发现并补上的缺口；业务/性能待立项项单列于后。

| # | 遗漏/不一致 | 补充落点 | 验证 |
|---|---|---|---|
| G1 | 预检 `reversal_preview` 候选边/下游阻断仍按 `quantity_sign='normal'`，与引擎按 `edge_kind='normal'` 不一致；红字原边在预检被一律 `edge_not_normal` 拒绝，但追加原语允许 `reversal` 补偿红字原边（按反号） | `doc_flow_preview.py`：候选/下游按 `COALESCE(edge_kind,'normal')='normal'`；`red_ink/counter` 才要求正向原边，`reversal` 允许红字原边并按反号计划；`force=true` 允许带阻断计划（仍保留 warning）；`original_edge` 补 `edge_kind/flow_direction/reverses_edge_id/biz_ref_*` | `test_doc_flow_metrics.py` 19 passed（新增红字原边/跨租户/force 阻断 2 用例） |
| G2 | 预检 `_read_edge` 未按租户过滤（跨租户原边仅显式 payload 时拒绝）；`adjust_apply` 取原边未带 `tenant_id` | `doc_flow_preview._read_edge` 强制租户并过滤（统一按锚不存在 fail-closed）；`doc_flow_service.adjust_apply` 原边查询补 `tenant_id=当前租户`；`_authorize_metrics_payload` 缺省租户统一 `current or 1` | 同 G1；`test_doc_flow_s9_write_paths.py` 11 passed |
| G3 | `/edges?edge_ids=` 无法在查询前按 BO 鉴权，原实现直接返回任意边 | `doc_flow_api._edges_view` 对 `edge_ids` 结果逐边按 `source_bo/target_bo` 过滤（无读权限对象不返回） | `test_doc_flow_trace.py` 新增权限过滤用例 |
| G4 | 调整面板预览 payload 与提交 payload 不同构（缺 `edge_kind/force/reason`），force/reason/规则变更不使预览失效 | `DocFlowAdjustPanel.vue` 预览携带 `edge_kind/force/reason`；watch `force/reason/selectedAdjustRuleId` 清空预览与旧结果；`adjust_apply` 校验 tier/edge_kind 与规则一致 | `DocFlowAdjustPanel.spec.js` 9 passed；`test_doc_flow_s9_write_paths.py` 含不一致用例 |
| G5 | legacy 红字前缀仍散落在 `doc_flow_reversal` | `doc_flow_legacy_adapter.legacy_red_prefix` 唯一形态定义，`doc_flow_reversal._red_prefix` 委托适配器 | `test_doc_flow_identity_append.py` 8 passed、legacy reversal 54 passed |
| G6 | trace 响应字段/消费者守卫未显式断言完整字段 | `test_doc_flow_trace.py` 增加顶层/聚合项/facts DTO 字段快照断言 | `test_doc_flow_trace.py` 21 passed |
| G7 | playbook 仍写“写路径未开放/S9-2c 开关前”，与 T4 实现不一致 | `docs/playbooks/doc-flow-rule-management.md` §5 更新调整面板/写能力/档位校验/跨租户说明 | 文档门禁 |

**尚未落码的已知待办（非本次代码遗漏，需业务/性能/产品决策）**：
1. **AC-RR-13 销售退货试点**：`DOC_FLOW_PILOT_SALES_RETURN` 仅登记 flag 默认 false；按推荐先做影子验证，但需业务先冻结试点域（delivery 退货类别或 retail_returns）、规则 id/池名、原单引用字段、可退基准字段与 parity 验收人；在此之前保持只读/不写业务边（playbook §5.4）。
2. **AC-RR-16 性能预算确认与优化**：10 万合成基准已跑（见 §12.10，当前 p95 超出软预算），需性能评审确认正式 SLA/阈值并选择优化方案（covering index / list_sources 页内批量消耗 / metrics 过滤前置），不阻断 CI 仅告警。
3. **B3 包 manifest/租户覆盖**：按推荐保持平台基线（不支持租户覆盖）；若后续有交付包需求再做包 manifest 导入导出（B），不开放租户覆盖。
4. **T6 全量设计系统/a11y**：按推荐保持增量统一（已补关键状态/aria）；仅在触碰组件时继续统一，不做全站重构（除非出现合规/设计系统要求）。

### 12.10 决策落地与 10 万边基线（v2.19，2026-12-23）

- **Q-T3（选择 C 后端 capabilities）**：新增只读 `GET /api/v2/doc-flow/capabilities?bo&id`，按当前用户 + effective rules（`edge_kind in red_ink/counter` 且对象匹配）+ 与 `/adjust/apply` 同源权限（源单读 + 目标头/目标行 `crud_create`）输出 `{adjust_write, blocked_reason, allowed_rule_ids, allowed_edge_kinds, rules, blocked_rules}`；`useDetailPageView` 加载并注入 `DetailPage.vue` → `DetailPageContent` → `DocFlowAdjustPanel`（`allowedRuleIds` 白名单过滤，默认仍保守只读）；历史只读视图强制禁用。
- **TracePanel facts 截断下钻**：`facts_truncated` 时“查看全部（最多 200 条）”按 `edge_ids` 调用 `/edges?edge_ids=` 原地展开；超过 200 条保留截断提示（不新增契约）。
- **`/edges?expand=true` 上限**：单次返回与 trace 对齐 LIMIT 1000（查询 1001 条探测），超出置 `truncated=true`，避免巨型对象响应无界。
- **AC-RR-16 基准脚本（选 B 非阻断）**：`scripts/doc_flow_scale_bench.py --edges 100000 --runs 3`，临时 SQLite 合成 100,000 边 / 20,000 源行 + 3 索引 + 消耗视图：
  - metrics 聚合 p95 ≈ 2469.6 ms
  - trace_scope（500 行 scope + 根边批量 + Python 聚合，截断 1000 边）p95 ≈ 1080.5 ms
  - edges_expand（500 行 scope + LIMIT 1000）p95 ≈ 592.4 ms
  - list_sources_join（消耗视图 JOIN + 剩余量过滤 + 分页）p95 ≈ 1400.5 ms
  - 结果均超出软预算（metrics 200 / trace 300 / edges 300 / list_sources 200ms），脚本输出 `warnings` 不阻断；**说明**：脚本为单租户合成最坏场景，正式阈值待性能评审；候选优化：① metrics 聚合按 subject 索引范围过滤前置/覆盖索引补 `quantity+edge_kind`；② list_sources 改为源表筛选分页后按页批量查消耗（避免整视图物化 JOIN）；③ trace/edges 维持 1000 上限与单次根边批量无 N+1。**未新增表/物化快照。**

**测试与门禁**：新增 API capabilities 用例（9 passed 含 2 个能力用例）、`detailPageViewCapabilities.spec.js` 2 passed、`DocFlowAdjustPanel.spec.js` 12 passed、`DocFlowTracePanel.spec.js` 3 passed；`test_doc_flow_workbench_api.py` 9 passed；`test_doc_flow_trace.py`/`service` 回归通过。

### 12.11 能力闭环补齐（v2.20，2026-12-23）

对照“下推/拉单/追加/自动合拆单/逆向/累计统计/详情页追加/列表操作/trace 展示”能力检查后补齐 3 个接线缺口：

1. **列表页工作台默认开启**：`featureFlags.js` 的 `docFlowWorkbench` 默认由 `false` 改为 `true`，列表页默认走 Launcher/Workbench（push + pull + 多规则 + 目标编辑 + 合拆分组 + 预览提交）；仍可用 `?ff_docFlowWorkbench=0` 或 `VITE_FF_DOCFLOWWORKBENCH=0` 回退旧首规则面板。
2. **DetailPage append 前置条件完整闭环**：
   - 前端 `DocFlowWorkbench` 汇总当前目标单 `targetData + target_bo + target_id` 作为 `head_context`，经 `DocFlowSourceTable` 传入 `POST /sources/query`；
   - 后端 `query_sources` 在 `mode=append` 时按 `split_key`（支持 `field_map` 映射目标字段）对比候选源行分组键与 `head_context`，不匹配时保留候选但 `eligible=false`、`head_context_match=false`、`blocked_reason='目标单头字段与源行分组键不一致'`；
   - 写路径 `/derive` 在事务内调用 `_validate_derive_preconditions`：pull(select)/append 按 `_selection_expression` + `_candidate_reject_reason`（类型/表达式）复验，append 额外读取当前目标单头 DB 实值复核 `split_key` 一致性；不满足分别返回 `DOC_FLOW_SELECTION_INVALID` / `DOC_FLOW_HEAD_CONTEXT_MISMATCH`（409）并整单零写入；幂等重放仍由引擎 7 元组判定。
3. **自动合拆单预览补齐**：`DocFlowQtyPlan` 组卡片新增只读展示 `group.target_fields`（服务端 `simulate`/`aggregation` 计算的目标行字段值，前端仅展示不重算）。

**测试**：`test_doc_flow_workbench_contract.py` 15 passed（新增 append 头上下文 mismatch 与 derive 前置条件复验用例）；前端 `docFlowEntryIntegration`/`docFlowDeriveWorkbench`/`docFlowDeriveU3` 45 passed（新增 head_context 断言与合并目标字段展示用例）；`test_doc_flow_service.py` 13、`test_doc_flow_s9_write_paths.py` 11 回归通过。
