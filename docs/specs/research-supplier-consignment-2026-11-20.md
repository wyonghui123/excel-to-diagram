# 供应商寄售（Vendor Consignment）场景与流程研究 —— SAP / Oracle Fusion

> 版本：v0.1（2026-11-20）
> 范围：**供应商寄售**（供应商把货放在我方工厂/仓库，所有权仍归供应商，我方消耗时才转移所有权并产生负债）。
> 与 [`research-customer-consignment-2026-11-20.md`](research-customer-consignment-2026-11-20.md) 互为镜像；客户寄售（W 库存）细节不再重复。
> 结论优先：两家都有**原生标准方案**；SAP 靠特殊库存 K + MRKO 结算，Oracle 靠 Consignment Agreement + Consumption Advice + Payables 匹配。

---

## 0. 一句话结论

| 产品 | 供应商寄售原生支持 | 标准做法 |
|---|---|---|
| SAP S/4HANA / ECC（MM） | **有**，特殊库存 K | 采购订单项目类别 K → 收货 101 K（无财务凭证）→ 消耗 201 K / 261 K 或转自有 411 K → **MRKO** 期间结算 → 付款 |
| Oracle Fusion Cloud SCM | **有**，Consigned Inventory from Supplier | Consignment Agreement + Consignment Order → 收货进寄售库存 → 消耗（Transfer to Owned / 隐式消耗）→ **Consumption Advice** → Payables 按建议匹配开票（可选 Pay on Use） |

判断一个方案是否真的是「供应商寄售」，只看四点：
1. 货物物理位置在**我方**工厂/仓库；
2. 收货时所有权与库存资产仍在**供应商**账上，我方不确认存货资产、不确认应付；
3. 我方**消耗**（领用/投料/转自有/报废）时才转移所有权并产生对供应商的负债；
4. 收货与退供应商不产生财务凭证，**结算由消耗驱动**。

> 与客户寄售的区别只有方向：客户寄售是「我方放货给别人，消耗时我方开票收钱」；供应商寄售是「别人放货给我方，消耗时供应商向我方开票收钱」。两者的库存所有权维度与消耗事实可以共用一套模型。

---

## 1. SAP MM 供应商寄售

### 1.1 主数据与前置

| 对象 | 要求 | 作用 |
|---|---|---|
| 采购订单项目类别 | **K**（Consignment） | 标识寄售采购；缺少 K 会走普通采购并形成 GR/IR |
| 寄售采购信息记录 | **ME11，类别 K，必须维护** | 决定消耗/结算价格；采购订单价格不参与估值 |
| 物料主数据 MRP2 | 特殊采购类 **10**（寄售） | 让 MRP 直接生成寄售采购申请（可选） |
| 供应商主数据 | 采购组织 + 公司代码视图 | 结算与付款对象 |
| 自动记账（OBYC） | 寄售清算/消耗科目、GR/IR 类科目 | 决定 411 K / MRKO 的科目归属 |

要点：
- 寄售 PO 的净价通常为 0 或仅作参考，**真正取价在消耗/结算时**，来自寄售信息记录；
- 没有寄售信息记录，收货/消耗会因取不到价而失败；
- 不希望 MRP 自动补货时，可不设特殊采购类 10，手工建寄售 PO。

### 1.2 核心动作与移动类型（记忆表）

| 动作 | 移动类型 | 库存方向 | 财务影响 |
|---|---|---|---|
| 收货 | **101 K** | 供应商寄售库存 K ↑ | **仅物料凭证，无 FI 凭证**（不计资产、不记应付） |
| 领用（成本中心/内部订单） | **201 K** | K ↓ | 消耗科目 / 寄售清算负债 |
| 生产投料 | **261 K** | K ↓ | 生产成本 / 寄售清算负债 |
| 转自有库存 | **411 K** | K ↓、自有非限制库存 ↑ | 自有库存 ↑、确认对供应商负债（经清算/GR-IR 类科目，再由 MRKO 结转） |
| 报废/盘亏 | **551 K** | K ↓ | 视同消耗，计提对供应商负债 |
| 退供应商（未消耗） | **102 K / 122 K** | K ↓ | **无 FI 凭证**（货权仍属供应商，不欠款） |
| 期间结算 | **MRKO** | — | Dr 寄售清算/应付暂估，Cr 供应商应付；生成发票等价的 FI 凭证 |

记忆口诀：
- **收货 101 K 不动钱**：只增加「供应商的库存」，我方账上无资产、无负债；
- **消耗（201 K / 261 K）与转自有（411 K）动钱**：所有权转移，负债在此时点产生；
- **退供应商（102 K / 122 K）不动钱**：从未消耗，谈不上结算；
- **结算只走 MRKO，不走 MIRO**：寄售没有发票校验（Invoice Verification）环节。

### 1.3 流程与所有权

```mermaid
flowchart LR
    A[寄售采购订单<br/>项目类别 K] -- "收货 101 K<br/>仅物料凭证" --> B[供应商寄售库存<br/>特殊库存 K<br/>所有权属供应商]
    B -- "领用 201 K / 投料 261 K<br/>所有权转移" --> C[消耗<br/>确认成本 + 寄售负债]
    B -- "转自有 411 K<br/>所有权转移" --> D[我方自有库存<br/>进入资产负债表]
    B -- "退货 102 K / 122 K<br/>无财务" --> E[退回供应商]
    B -- "报废 551 K<br/>视同消耗" --> C
    C --> F[MRKO 期间结算<br/>按供应商汇总]
    D --> F
    F -- "Dr 寄售清算 / Cr 供应商" --> G[供应商应付<br/>F110 付款]
```

- 收货只做「PO → MIGO 101 K」，物料凭证可查，FI 无凭证；
- 消耗可由生产反冲、成本中心领用、手工 201 K/261 K 触发；
- 转自有 411 K 是显式的所有权转移，常用于「线边仓/即将投产」场景（俗称「去 K」）；
- MRKO 按选定的期间与供应商，把未结算的消耗/转自有物料凭证找出来，**以供应商为单位合并生成一张会计凭证**；
- 结算后再走标准付款程序（F110）。

### 1.4 库存、计划与可见性

- 寄售库存按**供应商 + 物料 + 工厂/库存地点**持有，特殊库存标识 K；
- MMBE / MB52 可见，显示为「Vendor Consignment: Unrestricted Use」；
- **不进入资产负债表**，不做价值评估；管理报表可在附注/备忘中披露寄售价值；
- **参与 MRP 可用量与计划**：库存可见、可用于计划，但不形成财务价值；
- 盘点用 MI01 并选择特殊库存类型 K；盘点差异在消耗前不影响财务；
- 价格变更维护在寄售信息记录（ME12），**只影响未来消耗/结算**，不对既有寄售库存做重估；
- 已消耗未结算部分，按结算时点的有效价格结算。

### 1.5 财务口径

| 事件 | 库存/资产 | 负债与损益 |
|---|---|---|
| 收货 101 K | 无 | 无 |
| 领用 201 K / 投料 261 K | 无 | Dr 消耗/生产成本，Cr 寄售清算负债 |
| 转自有 411 K | Dr 自有库存 | Cr 寄售清算/GR-IR 类负债（金额按寄售信息记录价） |
| 报废 551 K | 无 | 视同消耗，Dr 费用，Cr 寄售清算负债 |
| 退供应商 102 K / 122 K | 无 | 无 |
| MRKO 结算 | 无 | Dr 寄售清算负债，Cr 供应商应付 |
| 付款 F110 | 无 | Dr 供应商应付，Cr 银行 |

关键点：**负债不在收货时产生，而在消耗/转自有/报废时产生；MRKO 是「清算负债 → 供应商应付」的唯一节点**。由于没有 MIRO 发票校验，MRKO 直接生成 FI 凭证，实操中需要权限与期间控制，避免误结算。

### 1.6 与客户寄售的对照（避免方向混淆）

| 维度 | 供应商寄售（K） | 客户寄售（W） |
|---|---|---|
| 货物位置 | 我方工厂/仓库 | 客户处 |
| 所有权 | 供应商 | 我方 |
| 收货/补货财务 | 无（不计资产、不记应付） | 无（仍在我方资产内，内部搬移） |
| 所有权转移动作 | 消耗 201 K/261 K、转自有 411 K | 消耗/发货 633 |
| 结算方向 | 供应商向我方开票（MRKO） | 我方向客户开票（F2） |
| 退货/回收 | 102 K/122 K，无财务 | KA 632 回收无财务；KR 634 退货有贷记 |

---

## 2. Oracle Fusion 供应商寄售

### 2.1 生命周期

1. **Consignment Agreement**：与供应商约定寄售条款、物料与价格；
2. **Consignment Order**：按协议生成寄售采购订单，明确交付地点、数量、日期；
3. **Ship & Receive**：收货后货物进入寄售库存，**物理在我方、所有权仍属供应商**；
4. **Cost Management**：不把寄售收货记为自有资产、不计提应付，只在**独立科目**跟踪寄售价值；
5. **Consumption**：消耗即所有权转移点；可显式（Transfer to Owned）或隐式（销售出库、WIP 投料、子库存调拨、组织间调拨）；
6. **Consumption Advice**：按约定频率汇总消耗，通知供应商；
7. **Invoice & Pay**：应付发票必须匹配 Consumption Advice 行；可选 **Pay on Use** 由我方代供应商建票并自动付款。

### 2.2 单据与配置

| 对象 | 说明 |
|---|---|
| Consignment Agreement | 寄售协议：条款、物料、价格；采购协议行可设 `DefaultConsignmentLineFlag`，默认按寄售行创建 |
| Consignment Order | 寄售采购订单，沿用协议条款与价格 |
| 寄售收货 | 收货进入寄售库存；**不挂应付、不计资产** |
| Consigned Transactions | 显式 `Transfer to Owned` / `Transfer to Consigned` |
| Consumption Rules | 定义哪些库存事务（如组织间调拨、子库存调拨）触发所有权转移 |
| Consumption Advice | 期间消耗汇总，作为结算依据；供应商可在 Supplier Portal 查看 |
| Payables Invoice | 必须匹配 Consumption Advice 行；一张发票对应一个 Consumption Advice 编号 |

寄售收货/寄售发运在采购侧的典型属性（Oracle 文档口径）：
- Match Approval Level = **2-Way Matching**（寄售发运不按普通发票匹配）；
- Invoice Match Option = **PO Based Matching**；
- **Accrue on Receipt = 关闭**（负债推迟到所有权转移）；
- 寄售标识开启，状态为 **Close for Invoicing**。

> 以上属性在 EBS 文档中表述最完整；Fusion 对应能力体现在「采购协议寄售行 + 收货不挂应付 + 消耗建议匹配」，落地时以当前版本文档/配置页为准。

### 2.3 消耗与所有权转移

- **显式消耗**：在 Consigned Transactions 里指定外部所有权方，执行 `Transfer to Owned`；
- **隐式消耗**：由销售订单出库、WIP 投料、子库存调拨、组织间调拨等事务自动触发，具体由 **Consumption Rules** 配置；
- 隐式消耗会生成**两笔库存事务**：一笔记录所有权变更（Transfer to Owned），一笔记录物理移动（如 Subinventory Transfer），便于把「所有权」和「移动」分开核算；
- 消耗价格按**消耗日期**取寄售协议的有效价（Sourcing Rules 决定适用协议），而不是收货时价格；
- 支持批次/序列号按所有权方选择。

### 2.4 Consumption Advice 与结算

- Consumption Advice 是按约定频率生成的**期间消耗汇总**，记录物料、数量、价值；
- 它是供应商开票/我方结算的**唯一凭据**：发票必须匹配 Consumption Advice 行，且**一张发票对应一个 Consumption Advice 编号**；
- 两种结算模式：
  1. **Manual / Supplier Invoice**：供应商按建议开票，我方在 Payables 匹配建议行后付款；
  2. **Pay on Use（Self-billing）**：我方在消耗时/按周期代供应商建票并自动付款；对应并发程序（Pay on Receipt Autoinvoice）要求 **self-billing 开启**且收货类型为 `Pay on Use` 或 `Pay on Use and Receipt`，已部分开票的只对未开票金额建票；
- 期末流程通常为：冻结事务 → 跑成本 → 生成 Consumption Advice → 追溯调价（如适用）→ 开票/付款。

### 2.5 退货、转自有与转寄售

| 场景 | 处理 |
|---|---|
| 未消耗退回供应商 | 在 Purchasing 找到寄售发运做调整/RTV；**不产生借项凭证**（尚未开票） |
| 已消耗、但 Consumption Advice 未生成 | 先做 `Transfer to Consigned` 把货退回寄售状态，再 RTV；因建议按净数量生成，**无需贷项凭证** |
| 已生成 Consumption Advice | 走杂项出库 + 杂项入库 + **手工贷项凭证**匹配对应建议，并手工调整 PPV |
| 自有转寄售 | `Transfer to Consigned`：Dr AP Accrual，Cr Inventory（资产子库存） |
| 寄售转自有 | `Transfer to Owned`：Dr Inventory，Cr AP Accrual |

### 2.6 会计口径（标准成本，摘要）

| 事务 | 自有库存科目 | 寄售库存科目 |
|---|---|---|
| 普通 PO 收货 | Dr Receiving Inspection，Cr AP Accrual | 无 |
| 寄售收货 | 无 | 无 |
| 寄售消耗 → 资产子库存 | 无 | Dr Inventory，Cr AP Accrual（+PPV） |
| 寄售消耗 → 费用子库存 | 无 | Dr Expense，Cr AP Accrual |
| 生成 Consumption Advice | 不适用 | 无 |
| 发票匹配建议 | 不适用 | Dr AP Accrual，Cr Liability（发票价），差额进 IPV |
| RTV（消耗后） | Dr AP Accrual，Cr Inventory（±PPV） | 无 |
| Transfer to Consigned | — | Dr AP Accrual，Cr Inventory（±PPV） |
| 追溯调价 | Dr/Cr Price Adjustment，Cr/Dr AP Accrual | 同左 |

关键点：**收货零金额、消耗才计价**；负债通过 AP Accrual 过渡，最终由发票（或 Pay on Use 代建票）转为供应商负债。

### 2.7 限制与前置条件

- 至少需要 **Purchasing + Inventory + Payables**；供应商可见性依赖 Supplier Portal / iSupplier；
- **不能启用承付款会计（Encumbrance Accounting）**；
- 不支持：外部加工物料、**费用类物料**（Inventory Asset Value = No）、ATO/PTO 模型、EAM 物料、不可事务/非库存物料；
- 承载寄售物料的子库存必须开启 **Quantity Tracked**，否则无法正确记录消耗；
- 寄售物料按「所有权方（owning party）」管理，收货/消耗/转自有都要带所有权方；
- Fusion **没有客户寄售**标准能力（见客户寄售研究文档）。

### 2.8 供应商可见性

- Supplier Portal / iSupplier 提供：**Consigned On-Hand**（寄售在手）、**Consigned Shipments**（寄售发运）、**Consumption Advice**（消耗建议）；
- 新版 Redwood Supplier Portal 增加了 Consigned Inventory、Consigned Inventory Transactions、Review Consumption Advices 页面；
- EBS 的 iSupplier 还提供 Consumption Orders 视图（消耗时生成的 PO/释放）；Fusion 以寄售库存与消耗建议页面为主；
- 这意味着供应商能自助看到「我还有多少货在你仓库、你消耗了多少、该开多少票」，对账成本显著低于 SAP 默认模式。

---

## 3. 对比总表

| 维度 | SAP MM 供应商寄售 | Oracle Fusion 供应商寄售 |
|---|---|---|
| 原生支持 | 是（特殊库存 K / 项目类别 K） | 是（Consignment Agreement + Order） |
| 收货载体 | 101 K，物料凭证无 FI | 寄售收货，Cost Management 只跟踪价值 |
| 所有权表达 | 特殊库存标识 K + 供应商 | Owning Party = 供应商（按子库存/组织） |
| 消耗触发 | 201 K / 261 K / 411 K（转自有） | Transfer to Owned + 隐式消耗（消耗规则） |
| 消耗定价 | 寄售信息记录价（消耗时点） | 寄售协议价（消耗日期） |
| 结算单据 | **MRKO** 期间结算，直接生成 FI 凭证 | **Consumption Advice**，应付发票匹配建议行 |
| 发票校验 | 无 MIRO，MRKO 即结算 | 有 Payables 匹配（可按建议匹配，支持 Pay on Use） |
| 自动代开票 | 无（MRKO 直接形成应付） | Pay on Use / Pay on Receipt Autoinvoice（Self-billing） |
| 供应商可见性 | 默认无系统视图，靠对账 | Supplier Portal：寄售在手 + 消耗建议 |
| 退货（未消耗） | 102 K / 122 K，无财务 | RTV/调整，无借项凭证 |
| 退货（已消耗未结算） | 未结算部分可反向冲销后重结 | Transfer to Consigned + RTV，按净额 |
| 退货（已结算） | 红字/贷项处理 | 手工贷项凭证匹配建议 + PPV 调整 |
| 转自有 | 411 K | Transfer to Owned |
| 报废 | 551 K，视同消耗 | 杂项事务/调整，视同消耗或调整 |
| 主要限制 | 必须寄售信息记录；无发票校验 | 不支持费用类/外部加工/ATO-PTO/EAM/非库存；不能启用承付款会计；子库存需数量跟踪 |
| 实施复杂度 | 低（标准配置） | 中（协议 + 消耗规则 + 建议 + 匹配 + 门户） |

---

## 4. 对本平台的映射启示（供后续设计参考）

按「单一事实 + 平台能力复用 + 元数据驱动」原则：

1. **收货事实复用现有收货单，但寄售收货不生成 AP 负债**：收货单仍是唯一履约事实；是否需要暂估由「负债触发点」决定，而不是新造一套寄售收货单。
2. **所有权用库存维度表达**：`location/subinventory + owner`（我方 / 供应商），或独立库存组织；**不要在 PO/SO 头加 `is_consignment` 布尔**，否则后续所有单据都要打补丁（与客户寄售结论一致）。
3. **消耗确认是唯一的所有权转移与负债触发事实**：显式转自有、领料/投料、销售出库、报废都应归一到「寄售消耗确认」；应付/结算锚定消耗确认行，而不是收货行，避免寄售收货被现有三单匹配误用。
4. **负债触发点参数化**：内部购销是「收货即负债（GR/IR）」，寄售是「消耗才负债」；可类比现有 `iso_title_transfer_point`，增加 `liability_trigger_point = receipt | consumption | transfer_to_owned`，让同一套采购/收货/匹配链路支持两种模式。
5. **结算按期间汇总**：对齐 MRKO / Consumption Advice，建「寄售结算单」（供应商 + 期间 + 消耗确认明细汇总），再由供应商发票匹配结算单；如需 Pay on Use，再由系统代建发票（对应 Oracle Self-billing）。
6. **退货三分支**：未消耗直接退（无财务）→ 已消耗未结算冲回消耗确认（净额）→ 已结算走红字发票；三条路径与 Oracle RTV 文档一一对应，不要用一条「退货单」硬编码所有情况。
7. **余额派生而非冗余**：寄售余额 = 收货 − 消耗 − 转自有 − 报废 − 退货，按 `供应商 + 物料 + 地点` 派生；需要性能时物化，不建第二套余额真源。
8. **与客户寄售共用模型**：两者只是方向相反，共用「所有权维度 + 消耗事实 + 期间结算」三件套；不要为供应商寄售和客户寄售各建一套单据族。
9. **供应商门户**：对齐 Oracle Supplier Portal，至少提供「寄售在手余额」「消耗建议/结算单」两个视图，可直接挂到既有供应商协同 spec 的 S1-S3 上。

---

## 5. 待确认问题（落地前）

1. 寄售库存是否计入 MRP/ATP？是否与自有库存合并可用量（SAP 参与计划、不计资产）？
2. 消耗确认粒度与结算周期：按次、按日还是按期间汇总？是否需要供应商确认对账单？
3. 转自有是否允许按批次/部分数量？转自有后成本按消耗时点价、标准价还是移动平均？
4. 报废/盘亏责任：是否一律视同消耗计提负债，是否需要供应商确认？
5. 退货三分支的审批与红字规则；已结算退货是否必须供应商确认？
6. 是否支持 Pay on Use（代供应商开票）？税务与发票合规是否允许 Self-billing？
7. 寄售协议价格有效期与追溯调价（Oracle Retroactive Price Update）如何处理？是否允许对已消耗未结算部分重算？
8. 供应商门户的寄售余额与消耗建议，是否复用现有门户权限模型（按供应商 + 组织隔离）？

---

## 6. 参考来源

### SAP

- [Special Stock & Special Procurement in SAP MM（Guru99）](https://www.guru99.com/special-stock-and-special-procurement.html)：101 K 收货、411 K 转自有。
- [Special Procurement – Vendor Consignment – S/4HANA（allabouts4hana）](https://allabouts4hana.com/special-procurement-vendor-consignment/)：收货无 FI、122 K 退货、551 K 报废、MRKO 结算、库存可见但不计价。
- [Special Stocks in SAP MM (K, E, Q)（mb-ics）](https://mb-ics.com/blog/en/special-stocks-mm-consignment-project-stock-q-stock/)：K 库存所有权与估值逻辑、消耗与 MRKO、转自有的显式所有权转移。
- [Consignment Stock – SAP MM（sapmmguy）](https://sapmmguy.wordpress.com/2013/04/24/consignment-stock/)：未消耗退货用 102/122 + 特殊库存 K；MIRO 不适用于寄售。
- [Consignment Process in SAP MM（icacourse）](https://www.icacourse.in/blog/consignment-process-in-sap-mm)：MRKO 借寄售应付、贷供应商，随后 F110 付款；寄售信息记录必填。
- [SAP 中寄售结算规则及要点分析（CSDN）](https://blog.csdn.net/lj663/article/details/106253713)：411 K 与 261 K 两种消耗路径；MRKO 按供应商合并生成会计凭证。
- [Vendor Consignment（博客园）](https://www.cnblogs.com/long2006sky/archive/2011/04/28/2031622.html)：411 K 转自有、MMBE 查看寄售库存。
- [SAP 供应商寄售及结算（CSDN）](https://saper.blog.csdn.net/article/details/144276996)：项目类别 K、特殊采购类 10、MRKO 期间结算。
- [SAP 移动类型详解（kelote）](https://www.kelote.com/news/case/1056505042091249664)：201 + K 向成本中心发货。

### Oracle Fusion / EBS

- [Consigned Inventory（25C Using Inventory Management）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/famml/consigned-inventory.html)：协议 → 订单 → 收货 → 消耗建议 → 开票付款。
- [Consigned Inventory Lifecycle（25C）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/famml/consigned-inventory-lifecycle.html)：Cost Management 不记资产/应付；发票与消耗建议一对一；Pay on Use。
- [Consigned Inventory Consumption（25C）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/famml/consigned-inventory-consumption.html)：Transfer to Owned / Transfer to Consigned、显式/隐式消耗、消耗规则、按消耗日期定价。
- [Consigning Material（EBS 12.2）](https://docs.oracle.com/cd/E26401_01/doc.122/e48822/T260819T260824.htm)：寄售发运/消耗建议操作。
- [Purchasing Material（EBS 12.2）](https://docs.oracle.com/cd/E26401_01/doc.122/e48822/T260819T260823.htm)：2-Way Matching、PO Based Matching、Accrue on Receipt 关闭、Consigned 勾选、Close for Invoicing。
- [Costing and Accounting（EBS 12.2）](https://docs.oracle.com/cd/E26401_01/doc.122/e48822/T260819T260825.htm)：寄售会计分录、RTV 三分支、追溯调价。
- [Overview（EBS 12.2）](https://docs.oracle.com/cd/E26401_01/doc.122/e48822/T260819T260822.htm)：寄售与 VMI 集成、供应商可见性、实施限制。
- [Setting Up（EBS 12.2）](https://docs.oracle.com/cd/E26401_01/doc.122/e48822/T260819T260826.htm)：消耗规则、Pay on Receipt Autoinvoice（Self-billing + Pay on Use）。
- [Consumption Advice Errors and Exceptions（26C）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/famml/consumption-advice-errors-and-exceptions.html)：建议生成失败与重提。
- [Payables Transaction Business Objects（26A）](http://docs.oracle.com/en/cloud/saas/financials/26a/faipp/payables-transaction-business-objects.html)：发票行上的 Consumption Advice Number / Line Number 匹配字段。
- [Redwood: Review Consumption Advice in Supplier Portal（25B）](http://docs.oracle.com/en/cloud/saas/readiness/scm/25b/inv25b/25B-inventory-wn-f36649.htm)：供应商门户的寄售库存与消耗建议页面。
- [Oracle iSupplier Portal User's Guide](http://docs.oracle.com/cd/E26401_01/doc.122/e48972/T463224T463231.htm)：Consigned On-Hand、Consigned Shipments、Consumption Orders。
- [REST API for Purchase Agreements（26C）](http://docs.oracle.com/en/cloud/saas/procurement/26c/fapra/op-draftpurchaseagreements-post.html)：`DefaultConsignmentLineFlag` 寄售行默认标识。
- [Using Supply Chain Financial Orchestration](https://docs.oracle.com/cd/G49759_01/trans/G46456-01/using-supply-chain-financial-orchestration.pdf)：Transfer to Owned / Transfer to Consigned / Return to Supplier 事件类型。
