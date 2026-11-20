# Oracle Fusion 组织间购销 / 内部交易研究

> **证据层**：本文只承载取证与对标，裁决与禁止项以
> [`spec-internal-trade-ssot-2026-11-19.md`](spec-internal-trade-ssot-2026-11-19.md) 为唯一真源。

> 版本 v1.0 · 2026-11-19 · 性质：对标研究（只读，不含代码改动）
> 关联：`docs/specs/spec-transfer-order-object-model-2026-11-02.md`（同法人调拨 / 跨法人 ISO 已有结论）
> 结论先行：Fusion 把内部交易拆成「**物理流** + **财务流**」两层，用 **Financial Orchestration Flow** 编排；销售到开票、采购到发票在内部交易里各自成对出现（AR 发票 ↔ 镜像 AP 发票）。

---

## 0. 结论摘要

1. Fusion 内部交易不是一种单据，而是**两两配对**：卖方 BU 一张 AR 发票，买方 BU 一张镜像 AP 发票。
2. 物理流与财务流**解耦**：货物按调拨 / 发运 / 收货走，钱按 **transfer price** 在法人之间结算。
3. 编排对象是 **Financial Orchestration Flow**：Primary Route（谁卖谁买）→ Financial Route（开票 / 记账 / 定价规则）→ Transfer Pricing Rule。
4. 跨 LE 与同 LE 不同利润中心 BU 都走同一套编排：前者 intercompany（需 ICO 发票与 ICO 会计），后者 intracompany（只做贸易分销，不开 ICO 发票）。
5. 退货同样是编排产物：Financial Route 上预先配置 **credit memo type**，退货即反向镜像。

---

## 1. 组织与主体模型

| 层 | Fusion 对象 | 作用 | 与内部交易的关系 |
|---|---|---|---|
| 法人 | Legal Entity (LE) | 签约 / 开票 / 记账主体 | **provider LE**（卖方）与 **receiver LE**（买方）；ICO 会计按 LE 对记 |
| 业务单元 | Business Unit (BU)，含 Profit Center BU | 业务运营主体 | 一个 LE 下可多 BU；Primary Route 的起点 / 终点都是 BU |
| 库存组织 | Inventory Organization / Plant | 实物存放与发运 | 发运 / 收货发生在库存组织，不直接等于开票主体 |
| 往来方 | Customer / Supplier（TCA） | 交易对手 | 每个 LE 需在对方 LE 的客户 / 供应商册中各有一条**唯一**表示，且**只能绑定一个 LE** |

要点：
- LE 之间互为对方的客户 / 供应商（customer association / supplier association），这是 ICO 发票能自动开出的前提。
- 同一 LE 下两个利润中心 BU 之间的交易 = **intracompany**：有贸易分销与转移价，但**不生成 ICO 发票**。
- 物理路径可跨多个节点（intermediate nodes），每个节点按转移价各自确认收入 / 成本。

---

## 2. 三种业务流程（Primary Route 的类型）

| 业务过程 | 起点单据 | 起点 BU（start node） | 终点 BU（end node） | 物理单据 |
|---|---|---|---|---|
| Shipment（销售发货） | 销售订单 | Shipping BU | Selling BU | Shipment / 交货 |
| Procurement（采购） | 请购单（含内部物料转移请购） | Sold-to BU | Receiving BU | PO / 内部销售订单 / 调拨单 |
| Internal Transfer（内部调拨） | 调拨单 | Shipping BU | Receiving BU | Transfer Order |

- Procurement 与 Internal Transfer 的区别：前者由**需求方**发起（请购 → 内部供应）；后者由**库存方**发起（主动调拨）。
- 「内部供应商」并不产生真实采购发票：收货 / 验收完成后进入财务编排，生成 ICO 借贷两方发票。

---

## 3. 财务编排对象链（核心）

```
Financial Orchestration Flow
├─ Primary Route（起点 BU → 终点 BU，按业务过程类型解释）
│   └─ Financial Route × N（可含中间节点）
│       ├─ Documentation and Accounting Rules
│       │    ├─ Trade Distributions        （贸易分销：成本 / 收入 / 利润中心）
│       │    └─ Intercompany Invoices      （生成 AR 发票 + 镜像 AP 发票）
│       ├─ Transfer Pricing Rule           （成本 / PO 价 / SO 价 / 价目表 + 加价率）
│       ├─ 税determinant：sell side / buy side（分别用于 AR / AP 发票计税）
│       └─ AR 发票类型、Credit Memo 类型、付款条件
├─ ICO Seller Profile / ICO Buyer Profile（生成发票时使用的内部客户 / 供应商档案）
└─ Intercompany Agreement（主体对之间的长期协议，可人工审批）
```

关键规则：
- 一个 Primary Route **至少**一条 Financial Route；有中间节点时拆多条，逐段开票。
- 只有打开 `Intercompany Invoices` 选项才生成 ICO 发票；纯分销（`Trade Distributions`）不生成发票。
- 非实物销售（nonshippable）必须**关闭** Trade Distributions、**打开** Intercompany Invoices —— 服务类内部交易正是这条路径。
- AR 发票生成后，系统用同一发票号生成买方 AP 发票（镜像），24D 起支持按发票号做 ICO 匹配。

---

## 4. 端到端流程

### 4.1 销售到开票（Shipment Flow，含内部客户）

| # | 步骤 | 产生对象 |
|---|---|---|
| 1 | 销售 BU 接单 | Sales Order |
| 2 | 发货 BU 拣货发运 | Shipment / 库存事务（按转移价或成本） |
| 3 | 财务编排识别 Primary Route | ICO 交易头（provider LE / receiver LE） |
| 4 | Financial Route 计算转移价与税 | Trade Distribution 分录 |
| 5 | 开票 | AR Invoice（卖方 LE） |
| 6 | 镜像 | AP Invoice（买方 LE，同号） |
| 7 | 会计 | ICO Receivable / ICO Payable；期末抵销 |

### 4.2 采购到发票（Procurement Flow，内部供应商）

| # | 步骤 | 产生对象 |
|---|---|---|
| 1 | 需求 BU 提内部请购（inventory / expense 目的地） | Requisition（internal） |
| 2 | 供应来源判定（sourcing rule / 距离 / 可用量） | 内部来源组织 |
| 3 | 生成供应单据 | 内部销售订单（跨 LE）或 Transfer Order（同 LE） |
| 4 | 供应方发运、需求方收货 / 验收 | Shipment + Receipt |
| 5 | 财务编排 | Trade Distribution + 转移价 |
| 6 | 开票 | AR Invoice（供应 LE）→ 镜像 AP Invoice（需求 LE） |
| 7 | 退货 / 折让 | 反向 Shipment/Receipt + Credit Memo（类型在 Financial Route 上预置） |

### 4.3 内部调拨（Internal Transfer Flow）

- 同 LE：Transfer Order 走完即可，只有库存与成本转移，无 ICO 发票（intracompany）。
- 跨 LE：本质等同 4.2，只是发起方是库存方；仍生成 ICO AR/AP 发票。

### 4.4 集采分收（centralized / global procurement）

Fusion 用同一套 Procurement Flow 覆盖两种形态，区别只在「谁付款、谁收货」是否同一主体：

| 形态 | Procurement BU | Receiving BU | Sold-to LE（付款方） | 是否有 ICO | 典型场景 |
|---|---|---|---|---|---|
| **集中采购（一步式）** | 集团采购 BU（仅代办寻源 / 下单） | 需求方 BU | 与 Receiving BU 同一主体 | **无** | 集团代谈价、分公司自己收货并付款 |
| **全球采购（两步式）** | 集团采购 BU | 需求方 BU | 另一个 LE | **有**：AR + 镜像 AP，含转移价与 markup | 采购主体买断后内销给收货主体 |

关键点：
- 一步式的本质是「采购 BU 只是操作方」，PO 上 sold-to LE = receiving BU，供应商直接向收货主体开票 → 不产生内部交易。
- 两步式在**收货时点**发生所有权转移，按 Financial Route 的 Accounting Transfer Price（可基于单据价 + 加价率）生成 ICO 发票，并可经多个中间节点。
- 两种形态都允许 Procurement BU ≠ Requisitioning BU ≠ Receiving BU；差别仅在 Sold-to LE 是否与 Receiving BU 分离。
- 直发（supplier ship direct to receiving BU）两种形态都支持，物理直发不改变财务链路。

---

## 5. 对象关系图

```mermaid
graph TB
  LE1[Provider Legal Entity<br/>卖方 LE] -->|customer association| CR[Customer Register]
  LE2[Receiver Legal Entity<br/>买方 LE] -->|supplier association| SR[Supplier Register]

  FO[Financial Orchestration Flow] --> PR[Primary Route<br/>start BU → end BU]
  PR --> FR1[Financial Route 1]
  PR --> FR2[Financial Route 2<br/>中间节点]
  FR1 --> DAR[Documentation & Accounting Rules]
  FR1 --> TPR[Transfer Pricing Rule]
  FR1 --> TAX[Sell/Buy Side Tax Determinant]
  DAR --> TD[Trade Distributions]
  DAR --> ICO[Intercompany Invoices]
  ICO --> AR[AR Invoice<br/>selling BU]
  ICO --> AP[Mirror AP Invoice<br/>buying BU]
  AR --> |同发票号匹配| AP

  SO[Sales Order] --> SH[Shipment]
  REQ[Internal Requisition] --> ISO[Internal Sales Order / Transfer Order]
  TO[Transfer Order] --> SH
  SH --> FO
  ISO --> FO
  TO --> FO
```

---

## 6. 与本系统对照

| Fusion 对象 | 本系统现有对象 | 状态 |
|---|---|---|
| Legal Entity | `orgs` + `org_functions.function_type='legal_entity'` | ✅ 已有 |
| Profit Center BU | `org_functions.function_type='management_unit'` | ✅ 已有 |
| LE 的内部客户 / 供应商表示 | `parties.source='org'` + `org_party_mirror_service`（BU/LE 职能判据） | ✅ 已有 |
| 内部往来关系 | `party_relation.internal_mark='internal'`、`le_org_id`、`role ∈ {customer, vendor}` | ✅ 已有（关系层唯一真源） |
| 内部来源 | `sourcing_rule_line.source_type='internal_org'` + `internal_org_id` | ✅ 已有 |
| 同法人内部调拨 | `transfer_order` / `internal_transfer_delivery` / `transfer_shipment` | ✅ 已有 |
| 跨法人内部销售（ISO） | 设计上复用 `sales_order` + 收货 + 内部发票 | ⚠️ 有设计、无 ICO 单据链 |
| 集采分收（同法人 / 同一付款主体） | PO `purchase_org_id` ≠ 收货组织，但收货法人 = 采购法人（`receipt_service` L2978-2985 强校验） | ✅ 覆盖一步式 |
| 集采分收（跨法人 / 采购主体买断） | 收货法人 = 采购法人校验会直接拒绝 | ❌ 缺 ISO + ICO 链 |
| Financial Orchestration Flow / Primary Route / Financial Route | 无 | ❌ 缺 |
| Transfer Pricing Rule | 无（`requisition_line` 注释：成本 / 转移价由后续里程碑处理） | ❌ 缺 |
| ICO AR 发票 + 镜像 AP 发票 | 无自动镜像 | ❌ 缺 |
| ICO 匹配 / ICO 会计 / 抵销 | 无 | ❌ 缺 |
| Credit Memo 类型预配置 | 销售贷项 / 采购红字已有，但无「按路线预置」 | ⚠️ 部分 |

---

## 7. 落地建议（按依赖排序）

**P1（先把单据链打通）**
1. 单据加内部交易标识：`internal_trade`（inter / intra）、`provider_le_org_id`、`receiver_le_org_id`、`trade_route_id`；不复制 `internal_mark`，只引用关系层结论。
2. 跨法人 ISO：内部请购 → 自动生成卖方 `sales_order`（客户 = 买方 LE 的内部客户表示），收货后进入内部开票队列。
3. 最小转移价：成本 / PO 价 / SO 价三选一 + 加价率；无规则时 fail-closed 并提示配置。
4. 内部发票：AR 开票后自动生成买方 AP 草稿（同号），支持人工确认。

**P2（财务闭环）**
5. Financial Route 配置（AR 类型 / Credit Memo 类型 / 付款条件 / 双侧税determinant）。
6. ICO 发票匹配与差异处理（数量 / 金额 / 税额）。
7. ICO 会计科目对（应收 / 应付 / 抵销）与期末抵销报表。

---

## 8. 注意与边界

- **服务类内部交易**：与销售侧一致，无物流段，只走 `Intercompany Invoices`（关闭 Trade Distributions）；退货用 Credit Memo，不建退货单。
- 不要把 `internal_mark` 下沉成单据字段的第二真源（`customer_account.yaml` / `vendor_account.yaml` 已明确否决）。
- `transfer_order` 只覆盖同法人；跨法人必须走 ISO，不能降级为调拨（现有设计结论）。
- Fusion 的 FCCS「Intercompany」是合并抵销模块，与 ERP 的 ICO 交易不是同一层，落地时不要混为一谈。

---

## 9. 来源

- [Financial Orchestration Flows（26C）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faims/financial-orchestration-flows.html)
- [Internal Material Transfer Requisitions（25A）](http://docs.oracle.com/en/cloud/saas/procurement/25a/oaprc/internal-material-transfer-requisitions.html)
- [Transfer Pricing for Internal Material Transfers（23D）](https://docs.oracle.com/en/cloud/saas/procurement/23d/oaprc/transfer-pricing-for-internal-material-transfers.html)
- [Using Supply Chain Financial Orchestration（25C PDF）](https://docs.oracle.com/cd/G38197_01/trans/G34558-01/using-supply-chain-financial-orchestration.pdf)
- [Accounting Transfer Price](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faims/accounting-transfer-price.html)
- [Understanding Enterprise Structures（25C PDF）](https://docs.oracle.com/en/cloud/saas/applications-common/25c/faesc/understanding-enterprise-structures.pdf)
- [Oracle Advanced Global Intercompany System User's Guide（客户 / 供应商关联）](https://docs.oracle.com/cd/E18727-01/doc.121/e12794/T463896T463899.htm)
- [Match Payable Invoices to Receivable Invoices by Invoice Number（24D）](https://docs.oracle.com/en/cloud/saas/readiness/scm/24d/inv24d/24D-inventory-wn-f34497.htm)
