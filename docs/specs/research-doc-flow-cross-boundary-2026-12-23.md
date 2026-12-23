# 头部产品调研：跨系统 / 跨租户部署下的 DocFlow 方案（能力 · 约束 · 范畴 · 交互 · 展示）

> 日期：2026-12-23
> 类型：研究稿（只调研 + 给方案建议，不改运行代码）
> 关联：[spec-doc-flow-reversal-return-2026-12-22.md](./spec-doc-flow-reversal-return-2026-12-22.md)（S9 逆向/追加/合拆/trace）、[spec-cross-instance-collaboration-2026-11-21.md](./spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md)（uid/入站/异常）、[spec-cross-instance-roadmap-2026-11-22.md](./spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md)（collab 边）、[cross-instance-process-design-2026-11-21.md](./spec-tenant-model-2026-11-17/cross-instance-process-design-2026-11-21.md)（P1–P5 原则）、[spec-b2b-direct-connect-2026-11-22.md](./spec-tenant-model-2026-11-17/spec-b2b-direct-connect-2026-11-22.md)（跨租户传输）
> 范围：回答「上下游单据跨系统/跨租户部署时，DocFlow 应该提供什么、不提供什么、怎么交互与展示」。同租户单实例的现有能力（下推/拉/append/合拆/逆向/红字/累计/trace）不在本文重复。

---

## 0. 结论摘要

1. **头部产品都把单据流拆成两层**：**本地单据流**（同库同租户，事务内写边、强一致、可冲销/合并/拆分/守恒）与**跨边界关联**（跨实例/跨租户，引用 + 状态镜像，最终一致，不参与本地数量池）。SAP 的 VBFA、Oracle 的 supply order、D365 的 intercompany 链、NetSuite 的 paired intercompany、Odoo 的 inter-company 都属于前者（同一实例/同一库内的不同法人）；SAP Business Network/Ariba、EDI、Peppol 属于后者（跨实例/跨租户）。
2. **跨边界边是"关系事实 + 状态镜像"，不是"数量事实"**：对端确认、发货、收货、开票只推进对端状态，不在本侧生成 normal/red_ink/counter/reversal 边，不进入本侧已消耗/未结/可退/可冲。
3. **身份必须全局唯一**：头部产品用「单号 + 公司代码/逻辑系统」（SAP）、网络单据号（Ariba/SBN）、「发送方/接收方 ID + 单据号」（Peppol）、uid（我们的跨实例 spec）。本地自增 id 只在本实例有效，不能当跨边界主键。
4. **对账是一等能力**：NetSuite 的 paired intercompany 可纠正配对、SBN 有争议/异常队列、EDI 有 997/824 回执、Peppol 有状态回执。跨边界必然出现差异（数量、状态、迟到、重复），产品必须提供对账视图与人工处置，而不是自动跨系统扣减。
5. **交互上"本地可操作、跨边界只读 + 显式动作"**：本地工作台（下推/拉/追加/合拆/逆向/红字）只对本地单据开放；跨边界只提供「发送/确认/重试/查看快照/对账」等动作，且明确标注"对端处理"。
6. **展示上必须显式画出"边界"**：本地节点实线、外部节点虚线并带实例徽标、collab 边带同步状态色；外部数量标注"对端参考、未纳入本侧守恒"；不递归展开对端内部链（默认 1 跳快照）。
7. **约束不可协商**：一条规则不跨边界执行；跨边界不建本地目标单、不写逆向边、不做 append/合拆/守恒；跨边界无本地事务/无全局锁；幂等靠 uid + 版本 + 幂等窗口；快照只读、带同步时间，不作为写入依据。
8. **范畴**：本文建议的跨边界 DocFlow 只覆盖「collab 关系边 + 边界展示 + 状态镜像 + 对账/异常 + 只读快照」；跨实例生单/合拆/逆向、同实例多公司内部交易（AIS 式）均不在本期。
9. **对现状的直接风险点**：`doc_flow_metrics.yaml` 的 `consumed` 仅按 `status=active` 过滤，未排除 `edge_kind='collab'`；`query_sources` 的 `already_linked`/`remaining` 与 `/trace` 也未区分 collab。一旦写入 collab 边，会被误算进已消耗/未结并出现在候选过滤里。**必须先做只读隔离（指标/候选/调整/追溯），再开写入**（与 cross-instance roadmap v1.3 的「视图/对账先排除 collab」一致）。
10. **建议分三期**：Phase 0 只读隔离与展示（小改动、先防误操作）→ Phase 1 collab 边写入与状态镜像（复用既有 uid/投递/异常通道）→ Phase 2 对账中心与差异处置；同实例多公司内部交易另行立项。

---

## 1. 调研样本与一手事实

> 以下均为公开文档/实施指南（2026-12-23 检索），链接见 §6。

### 1.1 SAP S/4HANA：VBFA 单据流 + Advanced Intercompany Sales（同实例跨公司）

- **VBFA 单据流**：以"前序单据 → 后续单据"的有向链存储（报价→订单→交货→发票→会计凭证），每条边带单据类别、单号、行号、数量与状态；界面在单据工具栏「Display Document Flow」一次性展示整条链（前后单据都在同一列表）。读取是单向的（由前序找后续）。
- **Advanced Intercompany Sales（AIS）**：销售公司接客户订单、由另一公司代码的工厂发货时，SAP 自动生成**公司间采购订单（销售公司）+ 公司间销售订单（交货公司）**，并与客户订单/交货/开票链接；文档流可贯通「客户订单→公司间 PO→公司间 SO→交货→开票」。
- **关键点**：AIS 之所以能事务内生成并保持数量守恒，是因为两端**在同一个 S/4 实例、同一个库**，只是公司代码不同；这不是跨实例集成。

### 1.2 SAP Business Network / Ariba（跨租户网络）

- PO 是 "source document"，后续确认（Order Confirmation）、发货通知（ASN）、收货/服务确认、发票都引用 PO；供应商与采购方是网络上的两个租户，靠网络做中介。
- 供应商侧界面以 **Related Documents** 展示与某张 PO 相关的全部文档（PO Confirmation、ASN、Invoice 等），只做**关联展示与状态跟踪**，不在供应商侧对采购方的数量池做合并/冲销。
- 发票/收货可触发 ERS（Evaluated Receipt Settlement）等由采购方主导的结算，但仍是**各自账本 + 引用**，不是共享一个事务。

### 1.3 Oracle Fusion Cloud：Order Management + Supply Chain Orchestration（同实例跨组织）

- 销售订单行被转换为 **fulfillment lines**，Supply Chain Orchestration 据此创建 **supply order**，再派生 PO/工单/调拨单等执行单据；跨组织调拨由 transfer order 承担，跨业务单元的财务关系由 Supply Chain Financial Orchestration 管理。
- 界面在订单页「Switch to Fulfillment View」只读展示订单行与编排过程/执行单据；文档关系是**分层引用**（订单→履行行→供应单→执行单），不是把不同组织的数量并成一个池。
- 跨组织仍是同一 Fusion 实例内的组织维度；跨实例走集成/外部系统。

### 1.4 Microsoft Dynamics 365 SCM：Intercompany + Cross-company data sharing

- **Intercompany**：在法人 A 建销售订单，系统自动在法人 B 生成对应采购订单（反向亦然），支持 2 级/3 级公司间链（A→B→C）；单据之间靠系统维护的链接关系追溯。
- **Cross-company data sharing**：只共享**主数据**（已发布产品、客户、供应商、站点/仓库等），**交易单据仍各法人本地**，不共享。
- 跨系统集成强调按顺序投递、幂等入站（官方有 "Resilient inbound integration" 参考架构）。

### 1.5 NetSuite：Intercompany Framework（同实例跨子公司）

- 子公司间交易必须成对：A 开客户发票给 B，则 B 有对应供应商账单；独立开票/账单时用 **Paired Intercompany Transaction** 字段把两张单据配对，配错可纠正。
- 跨子公司履约生成 cross-charge；合并层面的 **elimination** 只生成抵消分录，不改业务单据流。
- 启示：**配对/对账是显式对象**，允许人工纠正，不假设自动永远一致。

### 1.6 Odoo：Multi-company + Inter-company transactions（同库跨公司）

- 同一数据库内多公司，启用 inter-company transactions 后订单/发票可自动生成并同步对方单据；产品等记录可共享。
- 公司间规则靠 company 维度隔离；**跨库不自动生成对方单据**，只能靠 origin/ref 文本与外部集成。

### 1.7 Salesforce Order Management（单实例分层对象）

- 用 `OrderSummary` / `OrderItemSummary` / `FulfillmentOrder` / `FulfillmentOrderLineItem` 分层表达订单、变更（退货/取消作为后续订单汇总进 OrderSummary）与履行；跨 org 无原生单据流，靠 Salesforce Connect/外部对象或集成。
- 启示：**变更（退货/取消）是追加到汇总层的新事实**，不是原地改历史——与我们 S9 的 append-only 一致。

### 1.8 跨机构标准：Peppol BIS / EDI

- Peppol BIS Billing 3 在**文档级**引用采购订单、合同、发运单（`cac:DespatchDocumentReference` 等）、收货单；行级引用有限。单据身份是「发送方/接收方 Peppol ID + 单据号」。
- EDI（856 ASN / 810 发票）在报文里引用 PO 号 + 行号，靠 997/824 做回执/异常。
- 启示：跨边界**只传引用与状态**，不传内部数量池；行级对账常需额外字段或人工。

### 1.9 归纳对照表

| 产品/标准 | 边界类型 | 单据流表达 | 是否本地事务 | 数量池是否共享 | 逆向/冲销 | 展示 |
|---|---|---|---|---|---|---|
| SAP S/4HANA（VBFA / AIS） | 同实例跨公司代码 | 有向单据链（含公司间 PO/SO） | 是 | 同一实例内可贯通 | 走冲销/红字单据，同实例 | 单据流列表/图，状态+数量 |
| SAP Business Network/Ariba | 跨租户（网络中介） | 引用 PO 的 Related Documents | 否 | 否 | 各自账本，各自处理 | 关联文档列表 + 状态 |
| Oracle Fusion（Order Mgmt + SCO） | 同实例跨组织 | 订单→履行行→供应单→执行单 | 是 | 分层，不并池 | 同实例流程 | Fulfillment View 只读展示 |
| D365 SCM（Intercompany） | 同实例跨法人 | 自动生成对方 PO/SO，链式链接 | 是 | 各法人本地 | 各法人本地 | 单据链接/链 |
| NetSuite（Intercompany） | 同实例跨子公司 | 成对单据（Paired 字段） | 是 | 各子公司本地 | 各子公司本地 | 配对字段 + 报表/对账 |
| Odoo（Multi-company） | 同库跨公司 | 自动生成并同步对方单据 | 是 | 各公司本地 | 各公司本地 | 单据关联/chatter |
| Salesforce OMS | 单实例分层 | OrderSummary→FulfillmentOrder | 是 | 单 org 内 | 后续订单汇总 | 分层对象视图 |
| Peppol / EDI | 跨机构/跨系统 | 文档级/行级引用 + 回执 | 否 | 否 | 各自处理 | 报文引用 + 状态/回执 |

---

## 2. 归纳：跨边界 DocFlow 的 6 条产品规律

1. **强一致只在边界内**：能事务内自动生单、守恒、冲销的，都是同实例同库（哪怕跨公司/跨组织）；跨实例只做引用与状态。
2. **跨边界边不是数量事实**：只表达"哪张单关联哪张单、什么状态"，数量池、可退量、可冲量只在本侧账本计算。
3. **对账是一等能力**：配对/差异/争议/超时是常态，产品要提供显式对账视图与人工处置。
4. **身份全局唯一、外部单号只是引用**：uid/网络单号 + 来源实例；本地 id 不出实例。
5. **交互：本地可写、边界只读 + 显式动作**（发送/确认/重试/对账/查看快照），不在本地工作台对跨边界单做追加/合拆/冲销。
6. **展示必须画出边界**：外部节点、同步状态、快照时间、参考数量都要与本地事实视觉区分，避免把"对端已发货"误读成"本侧已消耗/已入账"。

---

## 3. 我们产品的方案建议

### 3.1 三层边界定义（先把概念钉死）

| 层 | 定义 | 例子 | 本期定位 |
|---|---|---|---|
| L0 单实例同租户 | 同一库、同一 `tenant_id` | 当前 S9 全部能力 | **已支持**：下推/拉/append/合拆/逆向/红字/累计/trace/调整 |
| L1 同实例跨公司/组织 | 同一库、不同 company/org 维度 | SAP AIS、D365 intercompany、NetSuite 子公司 | **扩展位**：需 company/org 维度进规则/边/权限，另行立项；不能与 L2 混为一谈 |
| L2 跨实例/跨租户 | 不同部署/不同库，经协作通道 | SBN、EDI、Peppol、我们的 collab | **本文方案**：只做关系边 + 状态镜像 + 只读快照 + 对账 |

> 说明：现有 `doc_flow_edges` 已有 `source_instance_id/target_instance_id`（[doc_flow_schema.py](../../meta/core/doc_flow_schema.py#L213-L215)）；跨实例 roadmap v1.3 已约定 `pool='collab'`、`edge_kind='collab'`、`rule_id='collab.link.*'`、7 元组幂等（[spec-cross-instance-roadmap-2026-11-22.md](./spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md#L206-L225)）。本文不另造模型，只补 DocFlow 侧的能力/交互/展示口径。

### 3.2 能力矩阵（建议）

| 能力 | L0 单实例同租户 | L1 同实例跨公司（未来） | L2 跨实例/跨租户 |
|---|---|---|---|
| 下推/拉生成（normal 边） | ✅ | 待立项（内部单链） | ❌ 本侧不建单 |
| 追加 append（含头上下文复验） | ✅ | 待立项 | ❌ |
| 自动合拆单（split_key/aggregation） | ✅ | 待立项 | ❌ 对端合并/拆分只作为关系事件记录 |
| 逆向/红字/部分冲销（reversal/red_ink/counter） | ✅ | 待立项 | ❌ 各自账本各自处理 |
| 累计统计（consumed/remaining/reversible/returnable） | ✅ 仅本地边 | 待立项 | ❌ collab 边不计入；仅展示"对端参考数量" |
| 单据流 / trace | ✅ 全链 | 待立项 | ⚠️ 本地链 + 外部节点（默认 1 跳快照，不递归） |
| 写能力（`/capabilities`） | ✅ | 待立项 | ❌ 对 collab 边恒为只读 |
| 跨边界动作 | — | — | ✅ 发送/确认/重试/查看快照/对账/异常处置 |
| 对账 | 无（同事务守恒） | 待立项 | ✅ 一等能力（差异/超时/争议/人工关闭） |

### 3.3 能力与约束（不可协商）

1. **规则不跨边界**：一条 `doc_flow_rule` 只在 L0 执行；collab 边用保留前缀 `collab.link.*`，不写入 `doc_flow_rules`（该表无 enabled 字段，会被引擎当规则执行——roadmap 已明确）。
2. **跨边界不写数量事实**：不建本地目标单、不写 normal/red_ink/counter/reversal 边、不做数量守恒校验；collab 边只表达关系与状态。
3. **指标排除 collab**：`doc_flow_metrics.yaml` 的 `consumed` 目前只过滤 `status=active`，**必须显式排除 `edge_kind='collab'`**（建议在指标过滤器加 `edge_kind not_in: [collab]` 或在执行器统一排除并单测）；`red/reversed/counter/returned/reversible/returnable` 同理核对。视图/对账的排除见 roadmap S11（`doc_flow_consumed_view`、`doc_flow_reconcile` 加 `edge_kind <> 'collab'`）。
4. **候选与写路径排除 collab**：`query_sources` 的 `already_linked` 不能把 collab 边当成本地已挂单；`remaining` 不能被 collab 污染；`/derive`（pull/append）遇到跨边界来源应拒绝或标 `ineligible`，原因文案明确（如"跨系统单据仅支持查看，不支持在本侧追加/派生"）；`/reversal/preview`、`/adjust/apply` 对 collab 边拒绝（稳定错误码 + fix_hint）。
5. **无跨边界事务/无全局锁**：跨边界状态推进是最终一致；以 uid + 版本 + 幂等窗口 + 投递记录保证不重不漏；失败进异常队列，不自动改数量。
6. **快照只读、带时间**：对端摘要（单号、类型、状态、数量、时间、实例码）是外部事实镜像，必须带 `synced_at`/`source_instance`，不作为本侧写入依据，也不是第二事实源。
7. **字段白名单与租户隔离**：对端快照只暴露连接/规则声明的白名单字段，不返回对端内部 id、客户、价格等敏感字段；跨租户请求继续 403（`DOC_FLOW_FORBIDDEN`）。
8. **关系不可变、变更追加**：collab 边 append-only；对端改量/取消以新事件更新状态镜像与对账差异，不改写历史边；关系结束用状态/新事件表达，不 UPDATE 历史事实。
9. **取消/红字不跨系统自动联动**：本侧冲销只作用于本侧 normal 边；对端取消只作为对端状态展示，需人工对账或按流程在对端处理。
10. **trace 边界默认 1 跳**：本地边全量投影（受既有 `MAX_TRACE_EDGES=1000` 限制），跨边界只返回对端快照节点，不递归抓取对端内部链；如需对端链路摘要，必须显式授权且单独接口/限流。

### 3.4 范畴（In / Out）

**In（建议纳入跨边界 DocFlow 切片）**
- collab 关系边的只读投影与边界标记（含 `source_instance_id/target_instance_id`、对端单号/类型、状态镜像）。
- 指标/候选/逆向/调整/trace 对 collab 边的统一排除与拒绝（Phase 0，先防误操作）。
- 边界展示：列表徽标/筛选、详情页来源与下游外部节点、Trace 外部节点与状态、指标"对端参考数量"灰显。
- 跨边界动作：发送/确认/重试/查看快照/对账；异常与对账视图（复用 `notification_deliveries`、`change_events`、`collab_inbound_hold`、`/integrations/collab/reconcile`）。
- 权限与字段白名单。

**Out（本期不做）**
- 跨实例生单、追加、合拆、逆向、红字、数量守恒。
- 自动跨租户冲销/自动调账/自动改本地单据状态。
- 递归抓取对端内部单据链。
- 同实例多公司内部交易（AIS 式自动生成公司间 PO/SO 并贯通文档流）——单独立项。
- 把对端单据复制成本地影子单据作为第二事实源。

### 3.5 交互设计（按页面）

| 页面/组件 | 交互 | 约束/说明 |
|---|---|---|
| 单据列表页 | 增加"外部关联"标识（有 collab 边）；筛选「仅本系统 / 含外部关联」；点击标识打开**只读抽屉**（对端实例、对端单号/类型、状态、最近同步、快照字段） | 列表页不提供跨边界批量操作；外部关联行不出现本侧的追加/合拆/逆向入口 |
| 详情页顶部/来源区 | 若有外部上游，显示「来源：外部实例 X · 单号 Y · 状态 Z（同步于 T）」 | 只读；不可作为本侧来源单执行派生 |
| 详情页工作台（推/拉/append） | 规则/源行/目标仅本地；候选排除外部节点；如出现外部节点，`eligible=false` 且给出原因 | 不显示数量计划/合拆分组；不允许提交 |
| 详情页下游区 | 外部目标节点只读展示（实例、单号、状态、参考数量） | 不显示目标字段编辑、不显示合拆 |
| 调整/逆向/退货面板（`DocFlowAdjustPanel`） | 对 collab 边隐藏/禁用写操作，提示"跨系统关系仅支持查看；逆向/红字请在本侧或对端各自处理"；本侧逆向只针对本侧 normal 边 | 写能力由 `/capabilities` 统一判定；后端对 collab 边拒绝写 |
| Trace 面板（`DocFlowTracePanel`） | 本地链 + 外部节点（默认 1 跳）；节点/边样式区分；点击外部节点看快照；显示状态与同步时间 | 不提供"展开对端内部链"（或需授权、限 1 跳）；边界处给明确提示 |
| 指标/累计统计 | 仅统计本地边；外部节点显示"对端参考数量（未纳入本侧守恒）"灰显 | 不把外部数量混入 consumed/remaining/returnable；差异走对账视图 |
| 异常/对账中心 | 列表：伙伴/实例/对象/uid/状态/差异/最近同步；动作：重发、重放、丢弃、标记已处理、关闭 | 复用既有 inbound hold / reconcile / change_events 通道；所有处置留审计 |
| 发送/确认动作 | 出站发送、回执确认、超时重试（幂等） | 仅对 collab 关系；重试不重复写边/不重复通知 |

### 3.6 展示规范

**节点与边**
- 本地单据节点：实线边框、常规主色；本地边（normal）：实线箭头；逆向边（reversal/red_ink/counter）：反向色/虚线（沿用现有 S9 样式）。
- 外部单据节点：虚线边框、灰色/蓝色、带**实例码徽标**与外部图标；collab 边：虚线箭头 + 状态色。
- 节点字段只显示白名单摘要：`instance_code`、`external_doc_type`、`external_doc_no`、`external_status`、`sync_state`、`last_synced_at`、参考数量（如授权）。不显示对端内部 id/内部字段。

**状态徽标**（collab 关系）
`pending_send`（待发送）→ `sent`（已发送）→ `confirmed`（对端已确认）/ `failed`（失败）/ `disputed`（争议）/ `cancelled_by_peer`（对端取消）；超时未确认标黄并显示最近同步时间。

**文案口径**
- 外部节点数量一律用「对端参考数量（未纳入本侧守恒）」或「对端已发货/已开票（未对账）」，**禁用**"已消耗/可退/可冲"等本侧口径词。
- 边界提示统一文案：如「跨系统关系：仅展示对端摘要，点击查看快照；不支持在本侧追加/合拆/冲销」。
- 失败/不可达：显示「最近同步时间 + 重试」，不伪造本地边、不把失败静默成成功。

**空态与错误**
- 无外部关联时不展示外部区块（不占位）；对端快照缺失时显示"暂无快照"与同步时间，不显示 0 数量（避免误读为已对账）。

### 3.7 数据与契约建议（对齐既有 spec，不另造模型）

1. **边模型**：复用 `doc_flow_edges` 的 `edge_kind='collab'`、`pool='collab'`、`source_instance_id/target_instance_id`、`biz_ref_*`（或 `source_doc_no` 存对端 uid），`rule_id='collab.link.*'`，7 元组幂等；边不可变。
2. **状态镜像**：关系状态/同步状态/对端摘要放独立只读投影或事件表（复用 `change_events` / 投递事实），不改写边事实；快照字段白名单由连接/规则配置声明。
3. **指标**：`doc_flow_metrics.yaml` 增加/统一 collab 排除；执行器兜底排除未知 `edge_kind`（fail-closed：未在 `sign_by_edge_kind` 声明的 edge_kind 不得计入任何指标）。
4. **候选/写路径**：`query_sources`、`_candidate_reject_reason`、`/derive`、`/reversal/preview`、`/adjust/apply` 统一排除/拒绝 collab，错误码稳定（如 `DOC_FLOW_EDGE_NOT_ADJUSTABLE` / `DOC_FLOW_CROSS_INSTANCE_UNSUPPORTED`，具体命名由实现评审定）。
5. **trace 投影**：`doc_flow_projection.py` 输出外部节点对象与 `boundary=true`，1 跳截断；沿用 `MAX_TRACE_EDGES`。
6. **能力位**：`GET /api/v2/doc-flow/capabilities` 对 collab 边返回只读并说明原因（复用现有 `blocked_reason` 机制）。

### 3.8 验收草案（供后续切片引用，编号避开现有 AC）

| 编号 | 验收点 |
|---|---|
| AC-X1 | 存在 collab 边时，`consumed/red/reversed/counter/returned/reversible/returnable` 结果与无 collab 边完全一致（collab 不计入任何指标） |
| AC-X2 | `query_sources`（push/select/append）不把 collab 边当 `already_linked`，外部来源标 `eligible=false` 且原因明确；`/derive` 对其拒绝且零写入 |
| AC-X3 | collab 边在 `DocFlowAdjustPanel` 不可写；`/reversal/preview`、`/adjust/apply` 拒绝并返回稳定错误码 |
| AC-X4 | `/trace` 展示外部节点与边界标记、状态、同步时间；默认 1 跳；快照字段仅白名单 |
| AC-X5 | 跨租户请求 403；对端内部字段不泄漏（快照投影断言） |
| AC-X6 | collab 关系变更/对端取消不修改历史 collab 边；差异进入对账视图，处置留审计 |
| AC-X7 | 本侧 normal 边逆向/红字成功后，collab 边保持不变、不级联改对端状态 |
| AC-X8 | 入站重复/乱序：按 uid + 版本幂等，不重复写边/不重复通知；异常进入异常/对账队列 |

### 3.9 分期建议

- **Phase 0（只读隔离与展示，优先）**：指标排除 collab + 执行器 fail-closed；候选/派生/逆向/调整拒绝 collab；trace 边界标记与外部节点只读；列表/详情只读展示；`/capabilities` 只读原因。目的：在写入通道开启前先杜绝误算与误操作。（已落码，实现方案与验收见 `plan-doc-flow-cross-boundary-2026-12-23.md`）
- **Phase 1（collab 写入与状态镜像）**：复用 uid/投递/回执/入站受理（cross-instance S1–S7）写 collab 边与状态镜像；异常队列；幂等与乱序处理。
- **Phase 2（对账中心）**：差异/超时/争议视图与人工处置；对接 `/integrations/collab/reconcile`；运营指标（超时率、差异条数、异常积压）。
- **Phase 3（可选，另行立项）**：同实例多公司内部交易（AIS 式内部单链 + 文档流贯通），需公司/组织维度进入规则、边与权限模型。

---

## 4. 与既有文档的关系

- 传输/身份/入站/异常/对账通道：`spec-cross-instance-collaboration`、`spec-b2b-direct-connect`、`spec-cross-instance-roadmap`（本文不重复，只引用）。
- 设计原则：`cross-instance-process-design` 的 P1「文档即边界」、P2「引用而不连接」、P3「每个跳点都是一个 Port」、P4「内部态与外部态分离」、P5「快照 + 幂等 + 可对账」——本文的 DocFlow 口径与之逐条一致。
- S9 能力边界：`spec-doc-flow-reversal-return` 的逆向/追加/合拆/累计/trace 仅覆盖 L0；本文给出 L2 的只读边界与后续切片建议。是否把 §3 落成正式规格章节，待评审确认后再回写 S9 spec 与任务清单。

---

## 5. 待确认问题（建议由产品/架构拍板）

1. 跨边界是否允许「请求对端链路摘要」（1 跳以上）？默认建议不允许，若需要则独立授权 + 限流 + 审计。
2. 对端参考数量是否需要展示？建议默认展示（白名单、带"未纳入本侧守恒"提示），但需确认是否泄露敏感数量信息。
3. 关系状态机命名与超时阈值（如 `sent` 超过 N 天标黄）由谁配置（连接级还是平台默认）？
4. Phase 0 的拒绝错误码命名与前端文案，是否需要与既有 `DOC_FLOW_*` 错误码体系统一登记到 `error_codes.py`/`error_fix_hints.py`？
5. 同实例多公司（L1）是否在近期路线内？若在，需提前评估 company/org 维度对规则、边、指标、权限的影响。

---

## 6. 参考来源

- SAP Document Flow（VBFA）说明：[SAP Document Flow: Trace an Invoice Back to Its Order](https://keyusertraining.com/en/sap-document-flow-vbfa/)、[SALES_DOC_FLOW / VBFA data description](https://docs.rhondos.com/powerconnect-for-sap-solutions/sales_doc_flow.md)
- SAP Advanced Intercompany Sales：[SAP Advanced Intercompany Sales in S/4HANA: Process and Benefits](https://erpcorp.com/sap-controlling-blog/sap-advanced-intercompany-sales)、[Intro to SAP Advanced Intercompany Sales](https://artthewalls.com/sap-controlling-blog/intro-to-sap-advanced-intercompany-sales)
- SAP Business Network / Ariba：[PO and INV Template V3（PO 为 source document）](https://support.ariba.com/item/view/215535)、[Supplier standard account guide（Related Documents）](https://futuresmart.angloamerican.com/~/media/Files/A/Anglo-American-Group-v5/PLC/suppliers/tools-for-suppliers/supplier-support/ariba-network-standard-account-user-guide.pdf)
- Oracle Fusion SCM：[Using Supply Chain Orchestration](https://docs.oracle.com/cd/G11810_01/trans/F92869-01/using-supply-chain-orchestration.pdf)、[Monitor Order Fulfillment（Fulfillment View）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauom/monitor-order-fulfillment.html)
- Microsoft Dynamics 365：[Describe intercompany orders](https://learn.microsoft.com/en-us/training/modules/describe-sales-processes-dynamics-365-supply-chain-management/6-describe-inter-company-orders)、[Intercompany parameters（多级链）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/intercompany-parameters)、[Cross-company data sharing](https://learn.microsoft.com/en-us/dynamics365/fin-ops-core/dev-itpro/sysadmin/drs-srs-tables)
- NetSuite：[Pairing Intercompany Transactions](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/article_158989895273.html)、[Elimination Subsidiaries](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N268759.html)
- Odoo：[Multi-company（Inter-company transactions）](https://www.odoo.com/documentation/19.0/applications/general/companies/multi_company.html)
- Salesforce：[Order Management Standard Objects](https://developer.salesforce.com/docs/atlas.en-us.order_management_developer_guide.meta/order_management_developer_guide/order_management_objects_overview.htm)
- Peppol：[BIS Billing 3.0（Despatch/Receipt advice references）](https://peppol-docs.agid.gov.it/docs/docs/ENG/invoice/guide/bis/main.html)、[Peppol BIS Billing（order reference）](https://docs.peppol.eu/poacc/billing/3.0/2024-Q4/bis/)
