# SAP 组织间购销 / 内部交易研究

> **证据层**：本文只承载取证与对标，裁决与禁止项以
> [`spec-internal-trade-ssot-2026-11-19.md`](spec-internal-trade-ssot-2026-11-19.md) 为唯一真源。

> 版本 v1.0 · 2026-11-19 · 性质：对标研究（只读，不含代码改动）
> 对照：`research-fusion-intercompany-2026-11-19.md`（编排驱动）、`research-workday-intercompany-2026-11-19.md`（会计/发票驱动）
> 结论先行：SAP 走「**单据流 + 条件技术**」路线——跨公司代码交易必须有成对的 AR/AP（公司间发票 IV），价格由条件类型（PI01/IV01）决定；集采分收靠「集中采购组织」或「Central Procurement Hub」实现，前者不产生内部交易，后者只是流程集中。

---

## 0. 结论摘要

1. **法人 = Company Code（公司代码）**：一套独立资产负债表 / 损益表；Plant（工厂）是物流与估值主体，必须唯一隶属一个公司代码。
2. **Intracompany 与 Intercompany 的分界线就是公司代码**：跨工厂不跨公司代码 → 只有库存与成本转移，无 AR/AP；跨公司代码 → 必须产生成对的公司间应收 / 应付。
3. 跨公司代码的实物移动有两条标准路径：**跨公司 STO（UB）** 与 **公司间销售（供货工厂隶属另一公司代码）**；两者最终都落到 **公司间发票（billing type IV）**。
4. 转移价不是引擎而是**条件技术**：条件类型 `PI01`（公司间价格）决定 `IV01`（开票金额），可维护「标准成本 + 加价率」；期末用 **ICMR** 做 AR/AP 文档级匹配，用 **Group Reporting / 平行估值（UPA）** 剔除内部利润。
5. **集采分收**在 SAP 里有三种截然不同的落法，只有「跨公司代码买断内销」才产生 ICO（见 §4）。

---

## 1. 组织模型

| 层 | SAP 对象 | 作用 | 与内部交易的关系 |
|---|---|---|---|
| 集团 / 系统 | Client（集团客户端） | 数据与配置边界，跨公司共享主数据 | 合并口径的来源 |
| 法人 | **Company Code** | 独立记账主体，法定报表 | ICO 的双方就是两个公司代码 |
| 成本控制范围 | Controlling Area | 可跨公司代码，成本中心 / 利润中心核算 | 同公司代码内的利润中心交易在此核算 |
| 分部 | Business Area / Segment | 对外分部报告 | 不承担开票 |
| 责任中心 | Profit Center | 内部损益责任，管理口径 | 同公司代码内「内部购销」的载体 |
| 物流 / 估值 | **Plant** | 库存与估值主体（valuation area），隶属唯一公司代码 | 决定 PO 抬头公司代码；决定发货方 |
| 库位 | Storage Location | 工厂内库存地点 | 不参与法人判定 |
| 采购职能 | Purchasing Organization | 可跨公司代码服务多个工厂 | 「集中采购」的组织基础，本身不是法人 |

要点：
- **工厂决定公司代码**：采购订单抬头公司代码由收货工厂推导，所以「采购方付款、收货方收货」无法靠一张 PO 完成，必须走 STO / 公司间销售（§4）。
- 销售组织可服务隶书于另一公司代码的供货工厂，这正是「公司间销售」的成因。
- 与 Fusion 的差别：SAP 没有「利润中心 BU 之间自动开 ICO 发票」的编排，同公司代码内的利润中心交易只进 CO，不进 AR/AP。

---

## 2. 交易分类与单据链

### 2.1 同公司代码（Intracompany / 跨工厂）

| 场景 | 单据链 | 会计影响 |
|---|---|---|
| 一步式转移（301） | 物料凭证直接过账 | 库存地点变更，成本随物料转移；无发票 |
| 两步式转移（303 / 305） | 发货 → 在途库存 → 收货 | 在途库存科目挂账；无发票 |
| 同公司代码 STO（无交货） | STO 采购订单 → 收货 | 只有库存与成本，无 AR/AP |

### 2.2 跨公司代码（Intercompany）

| 路径 | 发起方 | 单据链 | 结算 |
|---|---|---|---|
| **跨公司 STO（UB）** | 收货方（需求工厂）下单 | STO（PO 抬头 = 收货方公司代码）→ 交货（NLCC）→ 发货过账 → 收货过账 → **公司间发票 IV** | 卖方公司代码：AR / 收入；买方公司代码：库存 / AP |
| **公司间销售** | 销售方接客户订单，供货工厂属另一公司代码 | 销售订单 → 从外部公司代码工厂交货 → 发货过账 → **公司间发票 IV** → 销售方对最终客户开票 | 供货公司代码记 COGS + 内部收入；销售公司代码记内部成本 + 外部收入 |

主数据前提（成对存在）：
- 收货公司在**供货公司代码**下建客户主数据（销售区域）；
- 供货工厂在**收货公司代码**下建供应商主数据；
- 物料主数据需在两个工厂 / 销售组织扩展。

---

## 3. 端到端流程

### 3.1 销售到开票（公司间销售）

| # | 步骤 | 产生对象 | 会计 |
|---|---|---|---|
| 1 | 销售公司（CC-A）接外部客户订单，供货工厂属 CC-B | Sales Order | — |
| 2 | 从 CC-B 工厂发货 | Delivery（NLCC 类） | CC-B 发货过账：COGS |
| 3 | CC-B 向 CC-A 开公司间发票 | Billing type **IV**（条件 IV01 参照 PI01） | CC-B：AR + 内部收入；CC-A：库存 / 内部成本 + AP |
| 4 | CC-A 向最终客户开票 | 客户发票 | CC-A：外部收入 |
| 5 | 期末匹配与抵销 | ICMR 任务 / 合并抵销 | 剔除法内未实现利润 |

价格链路：`PI01`（公司间价格，可基于标准成本 + 加价率）→ `IV01`（发票金额）→ 公司间发票；最终客户价 `PR00` 仅用于展示，不参与公司间结算。

### 3.2 采购到发票（含内部供应商）

| # | 步骤 | 说明 |
|---|---|---|
| 1 | 需求公司（CC-B）建 PO，供应商 = 关联公司（CC-A 在 CC-B 的供应商主数据） | 也可走跨公司 STO，等价于「内部采购」 |
| 2 | 供货方（CC-A）内部销售订单 / STO 供货 | 库存发货，记 COGS |
| 3 | 收货方收货（GR） | GR/IR 清账科目挂账 |
| 4 | 供货方开票（公司间发票 IV，或普通供应商发票） | CC-A：AR；CC-B：AP |
| 5 | 付款 / 内部结算（F110 或净额结算） | 银行流水可为零（净额） |

### 3.3 服务类内部交易

- 需求公司建**服务采购订单**（服务行 / 服务项目），供应商 = 关联公司；无库存移动，收货即服务验收。
- 供货公司侧用服务销售订单 + 公司间发票（服务行不产生交货单）。
- 无实物退货概念，反向用**贷项凭证（credit memo）**冲减。
- 这与本系统「服务退货不走退货单、红字贷项足够」的结论一致。

### 3.4 转移价与期末

| 机制 | 说明 |
|---|---|
| 条件类型 PI01 / IV01 | 公司间价格按「标准成本 + 加价率」或固定价维护，配置驱动，无规则引擎 |
| 物料分类账 / 实际成本 | 跨工厂实际成本回算，修正转移价差异 |
| 平行估值（UPA，S/4HANA 2022+） | legal / group / profit center 三视图同时记入 ACDOCA；group 视图剔除法内利润 |
| ICMR | 公司间 AR/AP 文档级匹配 + 异常处理，支持 local / group / hybrid close |
| Group Reporting | 合并层抵销分录 + 存货中内部利润抵销 |

---

## 4. 集采分收：三种落法

| 形态 | SAP 实现 | 是否产生 ICO | 关键点 |
|---|---|---|---|
| **集中采购组织（单系统）** | Central Purchasing Organization 服务多个工厂；PO 抬头公司代码 = 收货工厂所属公司代码 | **否** | 采购职能集中，法人不转移；发票直接开给收货公司 |
| **跨公司代码买断内销（两步式）** | 跨公司 STO / 公司间销售 → 公司间发票 IV | **是** | 供应方记收入，需求方记 AP；转移价走 PI01 |
| **Central Procurement Hub（多系统）** | 中央系统集中请购 / 集中合同 / 集中采购订单，下发到 connected system | **否** | 实际 PO、收货、供应商发票都在 connected system 本地执行（分散收货、分散开票） |

关键区分：
- **Central Procurement Hub 是「流程集中」而不是「法人转移」**：标准流程为「中央建集中合同 → 分发到后端系统 → 后端建 PO → 后端收货 → 后端做供应商发票 → （可选）贷项凭证」。这与 Fusion 的一步式集采（采购 BU 仅代办）同构。
- **采购方代付、收货方收货**不能靠单张 PO 实现（工厂决定公司代码）；SAP 的做法是走 STO / 公司间销售产生 ICO，或用付款方替代（payer）配置处理资金流。
- 供应商直发（ship direct to receiving plant）三种形态都支持，物理路径不改变财务链路。

---

## 5. 对象关系图

```mermaid
graph TB
  CC1[Company Code A<br/>法人/账套] -->|供货工厂| PL1[Plant A1<br/>valuation area]
  CC2[Company Code B<br/>法人/账套] -->|收货工厂| PL2[Plant B1]

  PL2 -->|STO 抬头在 CC-B| STO[Stock Transport Order<br/>UB]
  STO --> DLV[Delivery NLCC]
  DLV --> GI[Goods Issue<br/>CC-A: COGS]
  DLV --> GR[Goods Receipt<br/>CC-B: 库存]
  GI --> IV[Billing Type IV<br/>PI01 → IV01]
  IV --> AR[CC-A: AR + 内部收入]
  IV --> AP[CC-B: AP + 内部成本]

  AR -.ICMR match.-> AP
  AR --> ELIM[Group Reporting 抵销]
  AP --> ELIM

  HUB[Central Procurement Hub] -->|central contract / central PO| CONN[Connected System<br/>本地 PO + 收货 + 发票]
```

---

## 6. 三方对比：Fusion vs Workday vs SAP vs 本系统

| 维度 | Fusion | Workday | SAP | 本系统现状 |
|---|---|---|---|---|
| 法人主体 | Legal Entity | Company | **Company Code** | `orgs` + `org_functions`（legal_entity / management_unit） |
| 组织层级 | LE → BU（利润中心）→ 库存组织 | Company → BU / CC / Location（worktag） | Company Code → Plant（估值）→ 库位；Profit Center 独立维度 | org → 地点 / 仓库；无估值层 |
| 内部对手表示 | 每 LE 在对方客户 / 供应商册唯一绑定 | Company 可同时为 Supplier / Customer | 收货公司在供货方建客户主数据，供货工厂在收货方建供应商主数据 | `party.source='org'` + `party_relation.internal_mark` |
| 编排层 | Financial Orchestration Flow | 无（Intercompany Profile） | 无（单据流 + 条件技术） | 无 |
| 内部发票 | 收货时点自动 AR + 镜像 AP | Customer Invoice ↔ Supplier Invoice（可 BP 自动生成） | **Billing type IV**，条件 PI01/IV01 | 红字 / 贷项已有，无 ICO 镜像 |
| 转移价 | Transfer Pricing Rule + markup | 无引擎（价目表 / 手工） | **条件记录 + 加价率**（PI01） | 无 |
| 跨法人库存转移 | 编排驱动（Shipment / Procurement / Internal Transfer） | 无独立单据，靠 ICO 模式 | **跨公司 STO（UB）** | `transfer_order` 仅同法人 |
| 集采分收 | 一步式（无 ICO）/ 两步式（ICO + markup） | 同公司 / 代付 / 直接内部购销 | 集中采购组织 / 跨公司 STO / Central Procurement Hub | 同法人已覆盖；跨法人被收货法人校验拦截 |
| 对账抵销 | ICO 会计 + 期末抵销 | Settlement + match ID + worktag | **ICMR** + Group Reporting / UPA | 无 |

判断：
- **Fusion 独有编排层**，SAP / Workday 都没有；SAP 用「单据流 + 条件技术」达到同等效果。
- **本系统当前最接近 Workday 的无编排形态**，但 SAP 的「跨公司 STO + IV 发票」是更成熟、可逐位复刻的单据链参考。

---

## 7. 对本系统的启示

1. **跨法人交易的最小闭环 = 成对单据 + 一个 match key**：SAP 用 STO（或内部销售订单）→ 交货 → 公司间发票 → 自动对记 AR/AP；本系统若做跨法人，可复用现有「销售订单 + 交货 + 客户发票」链路，补一张镜像的采购侧发票（`source_invoice_id` 作为 match key）。
2. **集采分收先做「集中采购组织」形态即可**：采购组织与收货组织分离（本系统已有 `purchase_org_id` 与 `org_id`），PO 归属收货法人 → 不产生内部交易，风险最低；跨法人买断内销作为第二阶段。
3. **转移价按 SAP 条件技术落地**：价目表 / 手工价 + 可选加价率（PI01 思路），先不做规则引擎；把「内部价」做成行上快照字段，避免事后重算。
4. **收货法人校验要按模式分流**：跨公司 STO 场景下 PO 抬头与收货组织天然一致（收货方下单），当前 `RC_LEGAL_ENTITY_MISMATCH` 只在「集中采购组织跨法人代采」时误伤——应改为按采购组织职能分流，而不是一刀切放开放弃。
5. **服务类内部交易沿用现有结论**：服务无实物，内部结算走服务行 + 贷项，不建退货单。
6. **对账能力要尽早预留**：内部发票上保留 pair / match 字段，后续才能做 SAP 式 ICMR 的文档级匹配与月末抵销。

---

## 8. 来源

- [SAP S/4HANA for Central Procurement — Overview（SAP User Groups 资料）](https://assets.dm.ux.sap.com/webinars/sap-user-groups-k4u/pdfs/210914_sap_business_network_demand_driven_material_requirements_planning.pdf)
- [Best Practice Scenario: Central Purchase Contracts (2ME) — S/4HANA](https://bestpractices.scheer-nederland.com/bp-s4h-private/sourcing-procurement-scope-items/central-purchase-contracts-2me-s4h-2021/)
- [SAP Central Procurement（产品页）](http://global.sap.com/uk/products/spend-management/centralized-procurement.html)
- [Inter-Company Process in SAP: Setup, Impact & Governance（含 STO / IV / PI01）](https://bmcg.co/inter-company-process-in-sap-setup-impact-and-governance-including-sto/)
- [How To Start Using Stock Transport Orders（跨公司 STO 的客户 / 供应商主数据成对）](https://www.saptutorials.in/what-is-sap-stock-transport-order/)
- [Cater to Arm's Length Standards with Automated Intercompany Transfer Pricing Design — SAPinsider](https://sapinsider.org/cater-to-arms-length-standards-with-automated-intercompany-transfer-pricing-design/)
- [Introducing ICMR with SAP S/4HANA — SAP PRESS](https://www.sap-press.com/introducing-intercompany-matching-and-reconciliation-icmr-with-sap-s4hana_5939/)
- [Parallel Valuation in S/4HANA: Legal, Group, and Profit Center Views — ERPfixers](https://www.erpfixers.com/parallel-valuation-in-s/4hana-legal-group-and-profit-center-views-explained)
- [UPA and Transfer Price — MP's S/4HANA](https://mps4hana.com/2025/09/29/upa-and-transfer-price/)
