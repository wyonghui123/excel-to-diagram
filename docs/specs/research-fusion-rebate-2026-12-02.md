# Oracle Fusion 返利（Rebate）深度研究（2026-12-02）

> 目的：补齐平台在「事后返利 / 应计 / 索赔结算」方向的产品对标，为返利域立项提供事实依据。
> 范围：Oracle Fusion Cloud SCM —— Channel Revenue Management（Customer Channel Management / Supplier Channel Management / Deductions and Settlement），以及与 Order Management、Pricing、Receivables、Payables、GL/SLA 的接缝。
> 来源口径：只采用 `docs.oracle.com` 官方文档；官方未明确的条目标注「未找到官方来源」，不臆造。标注 **【确定】/【基本确定】** 区分证据强度。

---

## 0. 结论先行

1. **Fusion 的返利不在 Pricing 引擎里**，而在 **Channel Revenue Management**（Order Management offering 下的功能领域，EBS 时代对应 Oracle Trade Management）【确定】。Pricing 只提供 `charge definition + pricing basis` 的接缝，返利本身由独立域承载【确定】。
2. **返利 = 延迟折扣（accrual / bill-back）**，与 off-invoice 即时折扣是两条线：返利先应计、后索赔/结算；off-invoice 直接减发票金额【确定】。
3. 卖方向（给客户返利）有 **5 类计划**：Promotion / Volume / Annual Volume / Annual Co-op / Lump Sum【确定】；买方向（向供应商要返利）有 Supplier Rebate / Annual Rebate / Ship-and-Debit【确定】。
4. 生命周期固定 8 步：**计划类型 → 计划 → 交易导入 → 应计 → 手工调整 → 台账 → 索赔/结算 → 应计冲销入 GL**【确定】。
5. 两个关键算法：**Retrospective（追溯，按最高档回算全部合格销售）** vs **Stepped（阶梯，仅后续订单享更高档）**【确定】；档位按 Sales(%) 或 Quantity(金额/单位)，首档从 0 开始、档位连续断点【确定】。
6. 结算不是一个动作：促销类索赔冲应计；非促销类走 credit memo / write-off / chargeback / 应用已有贷项或预收款；最终由 **AutoInvoice 生成 AR 贷项、SLA 冲应计**【确定】。

---

## 1. 模块归属与返利边界

| 方向 | Fusion 产品 / 文档 | 能力 |
|---|---|---|
| 卖方向（给客户） | Using Customer Channel Management | 客户返利、Royalty、Lump sum、年度销量阶梯返利【确定】 |
| 买方向（向供应商） | Using Supplier Channel Management | 供应商返利、年度返利、Ship-and-Debit【确定】 |
| 索赔与扣款 | Using Deductions and Settlement | 促销/非促销索赔、贷项、核销、净额结算【确定】 |
| 配置与实现 | Implementing Channel Revenue Management | Program Type、Qualifier、Accrual Calculation、Pricing 接缝【确定】 |

### 1.1 三种激励形态必须分开

| 形态 | 生效时点 | 对发票价的影响 | 结算方式 |
|---|---|---|---|
| Off-invoice（on-invoice） | 开票时 | 直接减发票金额 | 无独立结算【确定】 |
| Accrual Offer（bill-back / rebate） | 开票后按期间累计 | 不改原发票价 | 先应计，后索赔/结算【确定】 |
| Lump Sum | 计划激活时一次性应计 | 不改发票价 | 直接支付/索赔【确定】 |

> 结论：**Off-invoice 属定价域；Accrual / Lump Sum 属返利域。** 把返利塞进定价引擎，会导致「应计、期间、索赔、结算」四类语义无处安放。

---

## 2. 卖方向：五类客户返利计划

| 计划类型 | 机制 | 计算法 | 应计/结算特征 |
|---|---|---|---|
| Customer Promotion | 按产品规则给 % 或单位金额；客户/账单/收货地等资格条件【确定】 | 不走向阶梯 | 按订单行/聚合生成应计，促销索赔冲应计【确定】 |
| Customer Volume | 按销售额或数量的阶梯返利【确定】 | **Retrospective / Stepped**【确定】 | 支持商品排除、全商品规则【确定】 |
| Customer Annual Volume | 跨订单累计年度销售额/数量，按期间回算【确定】 | 默认 **Retrospective**【确定】 | 可预审客户从更高档起步【确定】 |
| Customer Annual Co-op | 年度合作广告返利，按销售应计【确定】 | 不走销量阶梯 | 适用全部客户，按产品规则定义返利【确定】 |
| Customer Lump Sum | 事先约定的一笔金额，可绑定促销活动【确定】 | 不走向阶梯 | **计划激活时一次性应计**，可立即支付【确定】 |

### 2.1 计划类型（Program Type）是模板，不是硬编码枚举

Program Type 控制：日期上下文、可用 Qualifier、返利类型（Amount / Percent）、默认币种、默认计算法、默认档位类型、是否启用受益方【确定】。Program 创建时必选 Program Type，由其驱动后续行为【确定】。

---

## 3. 计算模型

### 3.1 Retrospective vs Stepped【确定】

| 计算法 | 语义 | 典型场景 |
|---|---|---|
| Retrospective | 达到最高档后，**全部合格销售按最高档回算** | 年度销量返利 |
| Stepped | **仅后续订单**享受更高档，之前订单不追溯 | 阶梯促销、Lump Sum 分段 |

### 3.2 档位（Tier）

- `Tiers By = Sales`：按销售额分档，返利为百分比【确定】。
- `Tiers By = Quantity`：按数量分档，返利为单位金额【确定】。
- **首档必须从 0 开始，档位连续断点**（上一档 To = 下一档 From）【确定】。
- 可定义多个档位；年度计划可预审客户从更高档起步【确定】。

### 3.3 产品规则（Product Rule）

- 资格维度：Item / Category / All Items；支持按 Item 或 Category 排除【确定】。
- 优先级：**Item > Category（层级最深） > All Items**【确定】。
- 同级多条规则命中时**随机取一条**；Category 同级取层级最深者【确定】。
- 商品目录/类别/类别-商品关联的日期有效性被忽略；**只有产品规则日期与交易日期比较**，未填则默认计划起止日期【确定】。
- `Include Volume Exclude Rebate`：商品计入档位达成，但不享受返利【确定】。

### 3.4 日期上下文与计价基准

- 日期上下文可选：Invoice Date、Actual Ship Date、Order Date、Requested Arrival Date、Requested Ship Date【确定】。
- 官方建议 Annual Volume / Annual Co-op 使用 **Invoice Date**【确定】。
- 应计基准可选 **Unit List Price / Unit Selling Price**；选择 Unit List Price 时，销售交易 CSV 必须提供 List Price；Unit Selling Price 必填【确定】。

---

## 4. 应计（Accrual）机制

### 4.1 数据来源

- CSV 导入销售订单/发票；或使用 **Load Transactions** 定时进程，从 Receivables / Order Management 加载**已开票销售订单**【确定】。
- 交易导入后形成批次（batch），校验后进入待处理状态【确定】。

### 4.2 应计进程（按计划类型分）

| 进程 | 适用计划 |
|---|---|
| Create Accruals for Channel Batch | Customer Promotion、Customer Volume【确定】 |
| Create Accruals for Volume Programs | Customer Annual Volume【确定】 |
| Create Accruals for Co-op Programs | Customer Annual Co-op【确定】 |

### 4.3 应计粒度与状态

- 应计记录可按订单行或聚合维度生成；聚合维度含 Program、Business Unit、Customer Account、Bill-To、Item、UOM、Currency、Period（阶梯计划含 Tier）【确定】。
- 合格行状态：`PENDING / ACCRUED / ERROR`（Lookup `ORA_CJM_ACCRUAL_STATUS`）【确定】。
- 供应商侧还区分 **potential accrual（潜在）与 earned accrual（已赚取）**，并可在 Program Checkbook / Supplier Checkbook 查看【确定】。
- 客户侧以 **Customer Checkbook / Program Checkbook** 查看已赚应计、可用余额，并可导出到 Excel 作为返利明细支撑【确定】。

### 4.4 手工调整（Manual Adjustment）

- 用于**补记遗漏应计、冲销错误应计、录入期初余额**，覆盖 customer rebate / lump sum / co-op 计划【确定】。
- 可通过 Programs 页面或 `Channel Customer Manual Adjustments` REST API 创建、更新、查看、删除；提交（Submit）后生成调整应计【确定】。

---

## 5. 索赔与结算（Claims & Settlement）

### 5.1 索赔来源

| 客户行为 | 索赔来源 |
|---|---|
| 短付且发票标记全额付清 | Deduction【确定】 |
| 超付预收款 | Overpayment【确定】 |
| 短付指定发票 | Invoice Deduction【确定】 |
| 超付指定发票 | Invoice Overpayment【确定】 |
| 手工创建 | Manual Claim【确定】 |
| Lockbox 自动识别 | Lockbox Integration【确定】 |

### 5.2 促销 vs 非促销

- **Promotional Claim**：针对返利/促销应计，结算时**冲减可用应计**【确定】。
- **Non-promotional Claim**：发票争议/短付，走贷项、核销、chargeback 等【确定】。
- 索赔流程：调查（Investigation）→ 解决（Resolution）→ 结算（Settlement）【确定】。

### 5.3 结算方式

| 结算方式 | 落点 |
|---|---|
| Credit Memo on Account | AR 贷项，应用到收款【确定】 |
| Credit Memo on Invoice | AR 贷项，应用到原发票【确定】 |
| Apply Existing Credit Memos / Overpayments | 复用已有贷项/预收款，索赔被预留防止重复应用【确定】 |
| Write-off Adjustment / Receipt Write-off | 尾差/坏账核销【确定】 |
| Chargeback | 关闭部分付款的原发票，剩余金额开 chargeback【确定】 |
| Custom Settlement Method | 如 AP Check，走 Payables【确定】 |

### 5.4 结算后的账务

- 结算定时进程在 Receivables 创建贷项，贷项行带税，由 **Fusion Tax** 或支持的税引擎计算【确定】。
- 贷项 on account 应用到收款，on invoice 应用到发票【确定】。
- 索赔关联的应计在 **GL 中冲销**；`Settle Customer Claims` 之后由 `Claims Settlement Fetcher` 关闭索赔【确定】。
- 可按 BU / 币种 / 年度 / Item / UOM / Customer / Program **分组应计行**再传 SLA（`Group Accruals for Claim Accounting`）【确定】。

### 5.5 净额与超额支付

- **Customer Trade Profile** 定义索赔净额结算（netting）与客户索赔原因映射【确定】。
- 启用 **Pay Over Earnings** 后，可按 Amount / Percentage / Until 阈值控制「未赚取金额的支付上限」【确定】。

---

## 6. 买方向：供应商返利

- 支持 Supplier Rebate、Annual Rebate、Ship-and-Debit【确定】。
- 应计触发事件可配：**Receiving Transaction（收货）** 或 **Supplier Invoice（供应商发票）**；通常以供应商开票时点计提【确定】。
- 审批通过的供应商索赔导入 **Payables**（Import Payables Invoices）形成应付发票，付款后运行 **Close Settled Claims** 关闭索赔【确定】。
- 供应商拒绝索赔行时，可创建**手工调整冲销应计**【确定】。
- 同样区分 potential / earned accrual，并在 Supplier Checkbook / Program Checkbook 查看【确定】。

---

## 7. 对象模型（分层）

| 层 | 对象 | 作用 |
|---|---|---|
| 配置层 | Program Type、Program、Product Rule、Volume Rule / Tier、Customer Qualifier、Beneficiary | 计划模板、资格、商品范围、阶梯、受益方 |
| 交易层 | 导入批次、Eligible Line、Accrual（PENDING/ACCRUED/ERROR）、Manual Adjustment | 从发票/订单行算应计；补漏、冲错、期初 |
| 结算层 | Claim、Claim Line、Resolution、Settlement Line、Customer Trade Profile | 促销/非促销索赔、贷项/核销/chargeback、净额结算与超额支付阈值 |
| 账本层 | Customer Checkbook、Program Checkbook、Supplier Checkbook | 按客户/计划/供应商看已赚应计、可用余额、明细导出 |

### 7.1 关键字段（从官方文档与 REST 资源归纳）

- Program：Business Unit、Program Type、Name、Promotion Code、Date Context、Start/End Date、Currency、Estimated Amount、Calculation Method、Group Accruals、Owner、Status【确定】。
- Tier：Name、Tiers By（Sales / Quantity）、From、To、Rebate % 或 Amount、UOM【确定】。
- Product Rule：Item / Category / All Items、Discount Type（Amount / Percent）、日期范围、Include Volume Exclude Rebate、排除项【确定】。
- Accrual：Program、Customer、Bill-To、Item、UOM、Currency、Period、Tier、Amount、Status、Type（Customer / Supplier）【基本确定】。
- Claim：Claim Source、Claim Type、Customer、Amount、Status、Owner、Resolution、Settlement Lines【确定】。
- Trade Profile：Profile Levels、Claim Reason Mappings、Netting、Pay Over Earnings 阈值【确定】。

### 7.2 公开 REST 资源（可作为对象命名的旁证）

`channelCustomerClaims`、`channelCustomerAvailableAccruals`、`channelManualAdjustments`、`customerTradeProfiles`【确定】。

---

## 8. 集成点

| 系统 | 集成内容 |
|---|---|
| Order Management | 订单/发票作为返利交易来源；Ship-and-Debit 在订单行生成 accrual offer【确定】 |
| Pricing | 提供 charge definition 与 pricing basis（Unit List Price / Unit Selling Price），不负责返利计算【确定】 |
| Receivables | AutoInvoice 生成贷项（on-account / on-invoice），应用收款/预收款，处理 lockbox 短付【确定】 |
| Payables | 买方向供应商索赔审批后导入 Payables 付款【确定】 |
| GL / SLA | 应计入账与索赔结算时冲销应计；支持按维度分组传 SLA【确定】 |
| Fusion Tax | 贷项行带税，由 Fusion Tax 或合作方税引擎计算【确定】 |
| BPM Workflow | 索赔审批【确定】 |
| REST API | Claims、Available Accruals、Manual Adjustments、Trade Profiles 等【确定】 |

---

## 9. 与本项目现状的差距

### 9.1 可复用的既有资产

- 定价域：`rate_type / rate_table / rate_record`、`key_schema`、`calc_procedure / pricing_result / pricing_step`，可承载「资格键 + 阶梯费率」的一半计算能力。
- 开票域：`customer_invoice` 已支持贷项、退货贷项、部分贷项、on-account（S8 Wave C），可直接作为返利结算的贷项出口。
- 单据流：`doc_flow` 可承载「返利结算 → 贷项」的单据关系。

### 9.2 缺口

| 缺口 | 说明 |
|---|---|
| 返利计划 | 无 Program / Program Type / Product Rule / Tier / Qualifier / Beneficiary |
| 应计台账 | 无 Accrual（维度、状态、期间、已赚/潜在）与幂等批量计提 |
| 手工调整 | 无 Manual Adjustment（补漏、冲错、期初） |
| 索赔结算 | 无 Claim / Resolution / Settlement，无法把返利兑现为贷项或付款 |
| 账本视图 | 无 Customer / Program Checkbook |
| 账务 | 无应计入账、结算冲销、SLA 事件 |
| 买方向 | 无供应商返利与 Payables 结算 |

### 9.3 与定价域的边界（建议写入规格）

- `pricing` 回答「这行价格怎么算」；`rebate` 回答「这段期间累计该返多少、何时兑现」。
- `off-invoice` 折扣走定价；`accrual / lump sum` 走返利。
- 返利结算复用 `customer_invoice` 贷项，但**返利本身不产生新的定价结果**。

---

## 10. 可落地建议（分三期）

### P1 应计闭环

- 对象：`rebate_program_type`、`rebate_program`、`rebate_product_rule`、`rebate_tier`、`rebate_qualifier`、`rebate_beneficiary`、`rebate_accrual`、`rebate_manual_adjustment`。
- 数据源：从**已开票订单行**批量导入（不做 CSV 自由格式，先复用发票数据）。
- 计算：支持 Retrospective / Stepped；档位连续断点；产品规则优先级 Item > Category > All Items。
- 护栏：批量计提幂等；保留「合格行 → 应计」追溯链；手工调整可补漏/冲错。
- 不做：索赔、结算、GL。

### P2 结算闭环

- 对象：`rebate_claim`、`rebate_claim_line`、`rebate_resolution`、`rebate_settlement`、`rebate_trade_profile`。
- 结算：促销索赔冲应计；复用 `customer_invoice` 贷项（on-account / on-invoice）与 `doc_flow`。
- 审批：接入现有审批/权限体系；支持部分结算、多次结算。
- 护栏：结算金额不得超过可用应计（可配 Pay Over Earnings）；贷项/退货发生时反冲应计。

### P3 买方向与账本

- 供应商返利：收货/供应商发票触发应计 → 索赔审批 → Payables 付款。
- Checkbook：Customer / Program / Supplier 三本账。
- 账务：应计入账、结算冲销、SLA 事件；多币种与税。

---

## 11. 待核实 / 边界

- Fusion 是否提供「返利预算/费用上限」的完整能力：官方文档提到 Estimated Amount 与 Co-op 预算，但预算控制的完整边界【未找到官方来源】。
- Customer Volume 与 Annual Volume 在「档位回算」上的差异细节，官方文档只给计算法定义与示例，未给完整算法伪码【基本确定】。
- 买方向 Ship-and-Debit 的订单行 accrual offer 生成细节【基本确定】。
- 本文不涉及 Royalty 的完整流程，仅确认其由 Customer Channel Management 承载【确定】。

---

## 来源

- [SCM Cloud Using Customer Channel Management 25C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faccm/using-customer-channel-management.pdf)
- [SCM Cloud Using Deductions and Settlement 25C](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauds/using-deductions-and-settlement.pdf)
- [SCM Cloud Implementing Channel Revenue Management 24A](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/facri/implementing-channel-revenue-management.pdf)
- [SCM Cloud Using Supplier Channel Management 25D](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/facru/using-supplier-channel-management.pdf)
- [Manage Program Types 25D](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25d/facri/manage-customer-program-types.html)
- [Create a Customer Volume Program 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faccm/create-customer-volume-program.html)
- [How Customer Programs Work 24C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24c/facri/how-customer-promotion-works.html)
- [Oracle Channel Revenue Management User Guide（Accrual / Off-invoice / Lump sum offer）](https://docs.oracle.com/cd/E18727_01/doc.121/e13590/T327028T327037.htm)
- [Resolve Promotional Claims 26C](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauds/resolve-promotional-claims.html)