# Workday 组织间交易 / 集采分收研究

> **证据层**：本文只承载取证与对标，裁决与禁止项以
> [`spec-internal-trade-ssot-2026-11-19.md`](spec-internal-trade-ssot-2026-11-19.md) 为唯一真源。

> 版本 v1.0 · 2026-11-19 · 性质：对标研究（只读）
> 对照：`docs/specs/research-fusion-intercompany-2026-11-19.md`
> 结论先行：Fusion 是「供应链编排驱动」，Workday 是「**会计 / 发票驱动**」——没有 SCFO 式的 trade route 与转移价引擎，内部交易靠 **Company + Intercompany Profile + 两种内部发票模式** 落地。

---

## 0. 结论摘要

1. Workday 的组织主键是 **Company（法人）**，每家公司一套账、一个 tax ID；内部交易 = 一家公司替另一家公司发生业务。
2. 内部交易只有两种模式：**On Behalf Of**（代付/代办）与 **Direct Intercompany**（内部客户发票 ↔ 内部供应商发票）。
3. 两家公司要能交易，必须先在 **Company Intercompany Profile** 建立关系，且使用**同一 account set**。
4. 每笔 ICO 交易三步：**create → settle → record receipt**；Post 时自动生成 ICO worktag（Intercompany Affiliate）并自动匹配。
5. 没有 transfer pricing 规则引擎：转移价靠价目表 / 手工金额，合并抵销靠 Company + Intercompany Affiliate 两个 worktag。

---

## 1. 组织与账务模型

| 层 | Workday 对象 | 作用 |
|---|---|---|
| 法人 / 账套 | **Company** | 财务交易的第一组织维度；独立资产负债表 / 利润表；跨公司交易必须同 account set |
| 管理维度 | Business Unit、Cost Center、Location、Region、Project | 作为 worktag 挂在交易上，不承担开票主体 |
| 往来方 | Supplier、Customer | 内部公司可同时被登记为 Supplier（"Companies as Suppliers"）与 Customer |
| 内部标识 | **Intercompany Affiliate** worktag | 表示应收/应付的对手公司；只允许 Company Intercompany Profile 里配置过的对象 |

关键差异：Workday 里 **Business Unit 不是法人**，不能独立签约/开票；跨公司交易的主体始终是 Company。

---

## 2. 对象清单（Procure to Pay / Order to Cash）

| 环节 | Workday 对象 | 说明 |
|---|---|---|
| 需求 | Requisition | 可含货物 / 服务 / contingent labor |
| 采购 | Purchase Order | 记录 deliver-to、数量、价格；公司由 worktag 推导 |
| 收货 / 验收 | Receipt | 对 PO 确认收到货物或服务 |
| 应付 | Supplier Invoice | 可手工、可匹配 PO/Receipt；供应商可选「公司作为供应商」 |
| 应收 | Customer Invoice | 卖方公司开给内部客户 |
| 结算 | Settlement Run / Record Intercompany Receipt | 公司之间的现金或非现金结算 |
| 对账 | Intercompany Work Area、Transaction Matching | 自动 match ID + 抵销报表 |

---

## 3. 两种内部交易模式

### 3.1 On Behalf Of（代付 / 代办）

场景：A 公司统一付款，B 公司实际使用。

```
A 公司（initiating，发票头）
  Dr  ICO Receivable (Affiliate = B)      37,000
      Cr  AP - 外部供应商                              37,000
B 公司（receiving，发票行）
  Dr  费用 / 成本                          37,000
      Cr  ICO Payable (Affiliate = A)                    37,000
付款：A 公司 Dr AP / Cr Cash
结算：B 公司 Dr ICO Payable / Cr Cash（或非现金结算）
```

特点：**只有一方与外部供应商有真实发票**；另一方通过 ICO 应付确认成本。适合集团统一采购、统一付款。

### 3.2 Direct Intercompany（直接内部购销）

场景：A 公司卖货/服务给 B 公司。

- A 公司开 **Customer Invoice**（客户 = B）。
- B 公司记 **Supplier Invoice**，Supplier 选「Companies as Suppliers」，可关联 A 的客户发票。
- Customer Invoice Event 业务进程可配置**自动生成**对应供应商发票。
- 两张发票构成 mirror，可走 settlement run 净额结算。

特点：**双向都有真实单据**，是唯一能表达「内部销售 / 内部采购」的模式；但价格由价目表或手工决定，无 markup 引擎。

---

## 4. 集采分收：Workday 怎么覆盖

| 形态 | Workday 实现 | 是否产生 ICO | 备注 |
|---|---|---|---|
| 同公司集中采购、分散收货 | Requisition（任意成本中心）→ PO（ship-to 各地点）→ 各地点 Receipt | 否 | 只是 worktag / location 不同 |
| 跨公司集中付款（一步式） | **On Behalf Of**：采购公司付款，收货公司在发票行 | 是（ICO 应收/应付） | 类似 Fusion centralized procurement 的「采购方代付」变体 |
| 跨公司买断内销（两步式） | **Direct Intercompany**：卖方 Customer Invoice → 买方 Supplier Invoice | 是（双向发票 + 结算） | 类似 Fusion global procurement，但无自动转移价 |
| 集团代采 + 供应商直发 | PO 的 deliver-to 指向收货公司地点；付款仍可按 On Behalf Of 或 Direct 处理 | 视模式 | 物理直发不影响财务模式 |

结论：**集采分收在 Workday 里不是独立流程**，而是「组织维度组合 + 两种 ICO 模式」的组合结果；没有 Fusion 的 Primary Route / Financial Route 编排层。

---

## 5. 对象关系图

```mermaid
graph TB
  CO1[Company A<br/>法人/账套] -->|Intercompany Profile| CO2[Company B<br/>法人/账套]
  CO1 --> REQ[Requisition]
  REQ --> PO[Purchase Order<br/>ship-to / deliver-to]
  PO --> RCPT[Receipt]
  PO --> SI[Supplier Invoice]
  SI --> STL[Settlement Run]
  STL --> IR[Record ICO Receipt]

  CO1 --> CI[Customer Invoice<br/>客户=B]
  CI -->|Customer Invoice Event BP| SI2[Supplier Invoice<br/>Supplier=Company A]
  SI2 --> STL

  CI --> JE1[Journal: ICO Receivable]
  SI2 --> JE2[Journal: ICO Payable]
  JE1 -.match ID.-> JE2

  CO1 --> AFF[Intercompany Affiliate worktag]
  CO2 --> AFF
```

---

## 6. Fusion vs Workday vs 本系统

| 维度 | Fusion | Workday | 本系统现状 |
|---|---|---|---|
| 法人模型 | LE + BU（利润中心） | Company（=LE）+ 其他 worktag | `orgs` + `org_functions`（LE / management_unit） |
| 内部卖方/买方表示 | 每 LE 在对方客户/供应商册唯一绑定 | Company 可同时为 Supplier / Customer | `party.source='org'` + `party_relation.internal_mark` |
| 编排层 | Financial Orchestration Flow / Primary Route / Financial Route | **无**，只有 Intercompany Profile | **无** |
| 转移价 | Transfer Pricing Rule（成本/PO价/SO价+markup） | **无引擎**，价目表或手工 | 无（`requisition_line` 注释待补） |
| 内部发票 | 收货时点自动 AR + 镜像 AP | 手工或 BP 自动生成 Customer/Supplier Invoice | 红字/贷项已有，无 ICO 镜像 |
| 集采分收 | 一步式（无 ICO）/ 两步式（ICO + markup） | 同公司 / On Behalf Of / Direct Intercompany | 同法人已覆盖；跨法人被收货 LE 校验拦截 |
| 结算 / 抵销 | ICO 会计 + 期末抵销 | Settlement Run + match ID + worktag 抵销 | 无 |

**判断**：本系统当前结构（内部往来关系 + 销售/采购单据 + 发票）**更像 Workday 路线**，而不是 Fusion 路线；如果不想引入 SCFO 级编排，Workday 模式是更轻的落地参考。

---

## 7. 对本系统的启示

1. **不上编排层也能覆盖集采分收**：用「内部客户/供应商主数据 + 跨法人 ISO 发票 + ICO 结算」即可，前提是补 `deliver_to_org_id` 与放开收货法人校验。
2. **两种跨法人模式二选一或并存**：
   - 代付模式（On Behalf Of）：采购主体付款，收货主体确认 ICO 应付；适合集团统一资金。
   - 直接内部购销：卖方开内部销售发票，买方记内部采购发票；适合内部利润中心核算。
3. **转移价可以先简化为价目表 / 手工价**（Workday 水平），后续再补规则引擎（Fusion 水平）。
4. **对账必须成对**：内部应收与内部应付要有共同 match key（可用内部发票号），否则月末抵销做不动。

---

## 8. 来源

- [Workday Intercompany（Financial Accounting for Administrators）](https://doc.workday.com/workday-education/en-us/course-manuals/financial-accounting-for-administrators/intercompany.html)
- [Concept: Transaction Matching and Unmatching](https://doc.workday.com/admin-guide/en-us/financial-management/financial-accounting/period-and-year-close/period-close-management/transaction-matching-and-unmatching/concept--transaction-matching-and-unmatching.html)
- [Eliminations（Financial Consolidation）](https://doc.workday.com/workday-education/en-us/course-manuals/financial-consolidation-for-administrators/eliminations.html)
- [Overview of Procure to Pay](https://doc.workday.com/workday-education/en-us/course-manuals/procure-to-pay-for-administrators/overview-of-procure-to-pay.html)
- [Organizations and Hierarchies（Company 定义）](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html)
- [Workday Procurement Datasheet](https://www.workday.com/content/dam/web/uk/documents/datasheets/datasheet-workday-procurement.pdf)
