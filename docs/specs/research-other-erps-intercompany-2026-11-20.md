# 其他头部 ERP 内部交易研究（D365 / NetSuite / Odoo / Acumatica / 金蝶 / 用友）

> **证据层**：本文只承载取证与对标，裁决与禁止项以
> [`spec-internal-trade-ssot-2026-11-19.md`](spec-internal-trade-ssot-2026-11-19.md) 为唯一真源。
> 版本 v1.1 · 2026-11-20 · 性质：对标研究（只读，不含代码改动）
> v1.1 变更：金蝶章节补「PO+SO 自动生成」模式（V7.0.10 集采/集销方案），修正「仅结算清单」的旧结论。
> 目的：校验 [`spec-intercompany-iso-so-po-2026-11-20.md`](spec-intercompany-iso-so-po-2026-11-20.md) 的 SO-PO 成对方案是否为行业主流。

---

## 0. 结论摘要

1. **SO-PO 成对是主流，不是特例**：D365 F&O、NetSuite OneWorld、Acumatica、Odoo 四家均以「内部 PO ↔ 内部 SO 自动成对」为核心机制。
2. **PO 通常是配对起点**：NetSuite 明确「先建内部 PO，再生成内部 SO」；D365 / Acumatica 双向可触发，但单据链同形。
3. **价格单一是共识**：D365 强制「内部客户发票净额 = 内部供应商发票净额」；Odoo 明确「同一价格同时用于卖方 SO 与买方 PO」。
4. **第三种模式（中国厂商，双模式）**：金蝶既有「组织间结算清单」聚合模式（官方默认），也有「PO+SO 自动生成」模式（V7.0.10 集采/集销方案）：物流出入库单审核触发组织间结算服务，生成内部 SO + 内部 PO（可多段），再由业务流生成内部出入库与财务应收/应付；跨组织退货不回写内部 SO/PO，直接红字出入库。用友用「内部交易规则 + 结算类型 + 价格依据 + 加价率」。
5. 对本系统的结论：**我们的 spec 与 D365 / NetSuite / Acumatica 同构**，无需推翻；只需补两点说明（数量差与净额等式的边界、开票载体）。

---

## 1. Microsoft Dynamics 365 Finance & Supply Chain

### 机制

- 创建内部销售订单时，**自动在对应法人创建内部采购订单**；反向亦然（Create intercompany purchase order / sales order）。
- 支持两级、三级内部交易链（A 卖 B、B 卖 C），头信息从原始外部订单向下传递。
- 内部 SO 与内部 PO 的**价格由「内部销售价 / 转移价」控制**，可配置为成本价 + 加价百分比，或按内部价目表。
- 发票匹配页面明确：**内部供应商发票与内部客户发票的净额必须相等**，该要求**覆盖**普通发票匹配的容差与审批。

### 对本系统的意义

- 「PO 为配对源、价格一次定价」与 D365 一致。
- D365 的「净额必须相等」是我们需要显式说明的边界：我们允许发货量 ≠ 收货量，因此净额等式只在**同一数量口径**下成立；数量差用对账清单解释，而不是强行抹平。

---

## 2. Oracle NetSuite OneWorld

### 机制

- Automated Intercompany Management：按子公司创建**内部采购订单**，再在「Manage Intercompany Sales Orders」页面把未关联的内部 PO 与销售订单**配对**，生成内部销售订单。
- 内部 PO / SO 支持内部库存调拨、退货、内部直发（drop ship）。
- ARM（Advanced Revenue Management）与期末抵销：内部交易按独立交易原则（arm's length）做抵销分录。

### 对本系统的意义

- 「PO 先建、SO 由 PO 生成、配对界面选择未关联 PO」与我们的设计完全一致。
- 提示一个交互需求：需要「未配对内部 PO 列表 + 生成 SO」的入口，而不是让用户手工两头建单。

---

## 3. Odoo（17/18/19）

### 机制

- 多公司 + Inter-Company Transactions 开关，三种自动化方向可选：
  1. PO 确认 → 自动建 SO；
  2. SO 确认 → 自动建 PO；
  3. 发票确认 → 自动建供应商账单。
- 明确「**同一价格同时应用到源公司 SO 与目标公司 PO**」，产品可映射（product mapping）。
- 可选 transfer pricing 模块做加价。

### 对本系统的意义

- 方向可配置这一点我们不做（避免双源），固定 PO → SO 单向即可。
- 「同一价格两侧一致」再次验证价格单一口径。

---

## 4. Acumatica

### 机制

- Cross-Company Transactions：在一家公司由 PO **自动创建另一家公司的 SO**。
- 完整链路：卖方发货 → 买方自动生成采购收货；买方创建 AP 账单 → 卖方自动生成 AR 发票。
- Global Financials 支持多币种与跨公司审批。

### 对本系统的意义

- 链路与我们几乎逐节点对应：PO → SO → 发货 → 收货 → AP 账单 → AR 发票。
- 差异：Acumatica 由 **AP 账单驱动 AR 发票**（账单为源），我们由**交货驱动 AR、收货驱动 AP**。两种都满足单一事实，但我们的两侧独立派生更适合「发货 ≠ 收货」的场景。

---

## 5. 金蝶云（组织间结算）

金蝶有两套并行机制：官方产品手册描述模式 A，社区实施文档（V7.0.10）给出模式 B。

### 模式 A：结算清单聚合（官方默认）

- 跨组织采购 / 销售 / 调拨单据产生后，按会计核算体系、核算组织范围、业务组织范围、日期范围，**逐单据分录**生成「结算清单」，按「供货方核算组织 / 接收方核算组织」分别生成 **AR / AP 立账记录**。
- 前提：内部客户 / 内部供应商（双方组织互设为对方往来单位）、结算价目表、组织间结算关系。
- 特点：不生成内部 SO / 内部 PO；结算清单是聚合层，金额从业务单据取值。
- 适用：审计只要求内部往来立账，不要求内部订单链。

### 模式 B：PO+SO 自动生成（V7.0.10 集采 / 集销方案）

- **触发点**：集采的「物流采购入库单」、集销的「物流销售出库单」审核时调用组织间结算服务。
- **生成物**：内部销售订单 + 内部采购订单成对（虚单）；多段组织间生成多组 SO/PO（例：供应商 → 集采法人 → 需求法人）。
- **后续业务流**：供应方「SO → 内部销售出库单 → 财务应收单」；需求方「PO → 内部采购入库单 → 财务应付单」；集销末段额外「PO → 采购入库 → 对外销售出库 → 应收」，保证末段先入后出。
- **顺序控制**：组织间先出后入、组织内先入后出，靠业务流广播 / 等待。
- **取价**：结算取价规则（结算价目表 / 实际成本等），不在订单层随意改。
- **退货**：集中采购 / 销售退货**不生成内部红字 SO/PO**，直接生成内部红字销售出库单 + 红字采购入库单，再派生红字应收 / 应付。
- 证据等级：社区方案（非官方手册），仅作机制参考。

### 对本系统的意义

- 模式 B 与我们的 SO-PO 成对**同构**，说明「集采 / 集销需要内部订单链」时，成对是行业做法，不是特例。
- **触发方向差异**：金蝶由履约单据审核反向生成内部 SO/PO；我们由需求方内部 PO 正向派生 SO。前者适合物流先行，后者价格冻结更早、责任更清晰。
- **多段差异**：金蝶一次可生成多段 SO/PO；我们明确 pair 一卖一买，多段用多个 pair 串联。
- **退货差异**：金蝶退货只红冲履约层，不回写订单层。我们的「红字成对」也应落在退货单与 AR/AP，不回写 SO/PO —— 与金蝶一致，需在 §1.4-C 明确。
- **载体差异**：金蝶结算清单可作为立账 / 开票载体；我们 P2 不建结算单，AR/AP 直接锚履约事实；未来若做合规结算单，只能引用 SO/PO 事实。

---

## 6. 用友（YonSuite / U8C 内部交易）

### 机制

- 统一「内部交易规则」配置：内部结算类型（跨组织销售 / 采购 / 调拨 / 委外结算）、价格依据（来源单据价格等）、加价率 / 固定加价。
- 支持集采业务与跨组织销售的内部结算，业务单据一键生成财务凭证。
- 内部客户 / 内部供应商同样是前置主数据。

### 对本系统的意义

- 用友把「价格依据 + 加价」放在**规则配置层**，不落单据字段——与我们的「配置不产生第二事实」一致。
- 我们的 P2 暂不做加价引擎，属于合理裁剪；未来加价可作为定价规则的输入，而不是新增单据字段。

---

## 7. 五种模式归类

| 模式 | 代表 | 核心机制 | 单一事实风险点 |
|---|---|---|---|
| ① 单据成对 | D365 / NetSuite / Acumatica / Odoo | 内部 PO ↔ 内部 SO 自动生成 | 价格 / 数量若两侧可编辑则双源 |
| ② 结算清单聚合 | 金蝶（官方默认） | 跨组织业务单据 → 结算清单 → AR/AP | 结算单与源单金额需单向引用 |
| ②' SO/PO 自动生成 | 金蝶 V7.0.10 集采/集销方案 | 物流出入库单 → 内部 SO+PO（可多段）→ 业务流出入库 / 应收应付 | 虚单与物流单数量需一致；退货不回写订单层 |
| ③ 规则 + 加价 | 用友 / Fusion | 内部交易规则 + 转移价 + markup | 规则版本需快照 |
| ④ 发票对 | Workday | 客户发票 ↔ 供应商发票 | 无 SO/PO 时缺履约事实 |
| ⑤ 单据流 + 条件 | SAP | STO / 公司间销售 + IV 发票 | 单文档双角色，抬头公司代码强约束 |

---

## 8. 对 SO-PO spec 的校验结论

| spec 设计点 | 外部一致性 | 结论 |
|---|---|---|
| PO 为配对源、SO 跟随 | NetSuite、D365、Acumatica 一致 | 保留 |
| 价格只在 PO 行定价 | D365「净额必须相等」、Odoo「同一价格」 | 保留，补「数量差」说明 |
| 单向引用、PO 无反向字段 | 各家实现为双向可查，但源单只有一个 | 保留（更严格） |
| 收货沿用 purchase_order 来源 | Acumatica 买方自动生成收货 | 保留 |
| 不做 markup 引擎 | 用友 / Fusion 有 | 合理裁剪，留扩展点 |

需要补进 spec 的两句话：
1. **净额等式边界**：AR 与 AP 净额相等仅在数量口径一致时成立；发货 ≠ 收货时，差额必须能在对账清单中由在途 / 短收解释。
2. **开票载体**：若目标市场要求内部发票合规，可增设「内部结算单」作为开票载体，但其金额只能引用 SO / PO 事实，不得独立编辑。

---

## 9. 来源

- Microsoft Learn：[Intercompany parameters](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/intercompany-parameters)、[Invoice matching and intercompany purchase orders](https://learn.microsoft.com/en-us/dynamics365/finance/accounts-payable/invoice-matching-intercompany-purchase-orders)、[Intercompany trading overview](https://learn.microsoft.com/en-ie/training/modules/set-up-intercompany-trade/intercompany-trading-overview)
- NetSuite：[Automated Intercompany Management Overview](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1486393.html)、[Generating an Intercompany Sales Order](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_159249226797.html)、[Intercompany Inventory Transfers](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N1492766.html)
- Odoo：[Multi-company documentation](https://www.odoo.com/documentation/19.0/applications/general/companies/multi_company.html)、[Inter-Company Purchase](https://apps.odoo.com/apps/modules/19.0/intercompany_purchase)
- Acumatica：[Sales Order Management — Cross-Company Transactions](https://www.acumatica.com/cloud-erp-software/distribution-management/sales-order-management/)、[Global Financials](https://cdn.acumatica.com/cloud-erp-software/financial-management/global-financials/)
- 金蝶：[组织间结算](https://help.open.kingdee.com/dokuwiki/doku.php?id=%E7%BB%84%E7%BB%87%E9%97%B4%E7%BB%93%E7%AE%97)、[创建结算清单](https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%88%9B%E5%BB%BA%E7%BB%93%E7%AE%97%E6%B8%85%E5%8D%95)、[内部客户内部供应商设置](https://help.open.kingdee.com/dokuwiki/doku.php?id=%E5%86%85%E9%83%A8%E5%AE%A2%E6%88%B7%E5%86%85%E9%83%A8%E4%BE%9B%E5%BA%94%E5%95%86%E8%AE%BE%E7%BD%AE)、[组织间结算 PO+SO 模式自动化方案](https://club.kdcloud.com/knowledge/700790519286033664)
- 用友：[YonSuite 敏捷供应链](https://www.yonsuite.com/Product/gongyingl/)、[内部交易说明](https://www.yonyou.com/subject/ys-mjgyl)
