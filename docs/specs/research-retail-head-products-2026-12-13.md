# 零售头部产品研究（二）：SAP · Dynamics 365 · Shopify · 中国连锁

> 状态：**研究 v1.0（2026-12-13）**。承接 [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md)（零售模块草案 v0.1）与 [research-fusion-salesforce-retail-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-salesforce-retail-2026-12-13.md)（Oracle / Salesforce）。
> 目的：把「零售模块该建什么」放到更宽的样本里校验，重点看**定价促销机制、班次钱箱、跨店退货、离线、门店独立库存**五个我们已下过判断的点，逐个检验草案的 D-R 决策是否需要修正。
> 方法：官方文档与官方产品页为主；中国厂商部分因官方文档稀缺，以官方产品页/帮助中心为主，第三方渠道文章仅作补充并标注置信度。

---

## 1. 结论总表

| # | 结论 | 对草案的影响 | 置信度 |
|---|---|---|---|
| C1 | 四家都确认：**门店是独立库存位置，且门店可独立维护「销售库存 + 上下架」**，总部统筹商品与价格 | 支撑 D-R1 / D-R3，**不修正** | 高 |
| C2 | SAP 在 2608 把 **OPPS 做成所有渠道（含门店内销售订单）促销的唯一真源**，门店开单实时调用求值 | 支撑 D-R4「促销求值唯一入口」，并应显式写入「POS 端不得自算促销」 | 中高 |
| C3 | D365 的折扣不是「简单互斥」，而是 **Exclusive / Best price / Compounded 三模式 + 定价优先级 + 两种复合控制参数** | **D-R5 需修正**：一期只实现互斥，但字段必须预留 `concurrency_mode` + `priority` | 高 |
| C4 | D365 班次有 **open / suspended / blind-closed / closed 四态**，且「声明金额（Declare start amount / Tender declaration）」是独立动作；Close shift 才算溢短 | **R1 需补**：钱箱状态机与「声明-盘点-关账」三段分离 | 高 |
| C5 | Shopify 支持**任意地点退货与换货**并自动回库存；D365 亦支持跨店退货 | **D-R8 需修正**：跨店退货由「默认禁止」改为「可配置，默认同店，跨店需权限」 | 高 |
| C6 | Shopify / D365 / 国内 SaaS 都把**离线开单**作为标准能力 | 支撑 D-R7（离线幂等键），并应补「离线交易按 `occurred_at` 过账」 | 高 |
| C7 | 国内连锁（海鼎、微盟、有赞）的硬需求集中在：**生鲜称重 / 多包装规格 / 组合促销 / 效期临期 / 自助收银+人脸支付** | **新增 gap**：我们的 `items` 只有 `net_weight/gross_weight`，**无 PLU / 称重商品标识 / 多包装规格**；`batches.expiry_date` 可支撑临期 | 中 / 高 |
| C8 | SAP 的定价是 **condition technique**（条件表 + 计算方案 + 存取序列），零售价只是其中一类条件 | 我们的 `rate_table + rate_record + pricing_determination` 已是「条件表 + 确定规则」的等价物，**不需要照搬全套** | 中高 |
| C9 | 微盟/有赞把「智能补货 / 需求预测」做成卖点，SAP 有 UDF 统一需求预测 | **维持不做**（属供应链计划，非零售交易域） | 高 |
| C10 | 四家都有「交易审计」概念（SAP 有 POS Data Transfer & Audit；D365 有 POS 操作审计） | 支撑「交易不可改、只能冲正」；建议把审计作为 R4 硬验收 | 高 |
| C11 | 无一家把「会员/储值」与「POS 交易」绑成同一事务；会员都是独立域，交易只引用会员标识 | 支撑把会员划出 R1–R6 | 中高 |
| C12 | 四家都没有为「门店陈列」建独立库存表，均用**同一库存实体 + 状态/分段**表达 | 支撑 D-R3（用 `stock_segment_type`，不建门店库存表） | 高 |

---

## 2. SAP S/4HANA Retail + CAR

### 2.1 模块构成

| 模块 | 管什么 |
|---|---|
| S/4HANA Retail（含 Fashion） | 商品主数据与 **article hierarchy**、采购与收货、库存估值、门店补货 |
| **CAR（Customer Activity Repository）** | 跨渠道销售与 POS 数据的统一底座，是零售分析的单一事实源 |
| CAR 内子模块 | **OAA**（全渠道商品可用量）、**OPP/OPPS**（全渠道促销定价）、**UDF**（统一需求预测）、Merchandise Planning |
| POS 集成 | **POS Data Transfer & Audit（POSDTA）**：POS 销售数据传输与审计 |

### 2.2 两条对我们最有价值的设计

1. **促销单一真源**：2608 起 OPPS 覆盖所有渠道，**门店内销售订单（Manage In-Store Sales Orders）也实时调用 OPPS 校验资格并套用促销**。含义是：POS 端不做促销计算，只做「取价 + 落账」。（第三方博客转述，中高置信度）
2. **定价 = 条件技术**：价格由「条件表 + 计算方案 + 存取序列」共同决定，常规价/促销价/清仓价都是条件类型。这解释了为什么 SAP 能做到「同一商品在同一时刻只有一个生效价」——不是靠互斥开关，而是靠**确定规则唯一命中**。

> 对比我们：`pricing_determination` 的「score 排序 + 首个命中即停」与 SAP 的存取序列是同一思想，**我们已具备骨架**；缺的是「促销作为一层独立条件」以及「优先级」。

---

## 3. Microsoft Dynamics 365 Commerce

### 3.1 折扣并发（本次研究最重要的一条）

D365 明确区分**三种并发模式**：

| 模式 | 语义 |
|---|---|
| **Exclusive** | 应用后阻止同一行上其他所有折扣；多个 Exclusive 之间竞争「最优价」 |
| **Best price** | 同优先级内取最优价，可与更高优先级的折扣复合 |
| **Compounded** | 允许叠加 |

再加**定价优先级（pricing priority）**与两个全局参数：

- 「同优先级内 best price + compound，**跨优先级不复合**」
- 「同优先级内仅 best price，**跨优先级总是复合**」

**判断**：我们草案的「一期只做互斥」方向正确（避免过早引入叠加），但**字段必须预留**，否则二期改模型要动交易快照。建议：`promotion_rule.concurrency_mode ∈ {exclusive, best_price}` + `priority`，一期只实现 `exclusive`。

### 3.2 班次与钱箱

D365 的班次状态：`open` / `suspended`（可恢复）/ **`blind-closed`（不可恢复，但可后补声明与关账）** / `closed`。

三个动作彼此独立：
1. **声明起始金额**（Declare start amount）
2. **支付方式声明**（Tender declaration）
3. **关账**（Close shift：计算班次合计与溢短）

**判断**：这比草案里的「班次 + 现金盘点」两段更细。盲关（blind close）的价值是**先释放收银台、后补对账**——连锁门店高峰期这是刚需。建议 R1 补：`store_shift` 四态 + `cash_declaration` 记录，`cash_drawer_session` 承担盘点与溢短。

### 3.3 POS 在线/离线

D365 把 POS 操作按「在线 / 离线」分别定义可用性（部分操作离线不可用）。这对我们的启示不是照搬操作清单，而是：**离线能力必须按动作白名单声明**，而不是「离线全可用」。

---

## 4. Shopify POS（SaaS 一档的代表）

| 能力 | 事实 | 对我们的含义 |
|---|---|---|
| 离线模式 | 断网可继续收银，恢复后同步 | 支撑 D-R7 |
| 多地点库存 | 同一处维护「收货 / 调拨 / 调整」三件套 | 与我们复用 `receipt` / `transfer_order` / `inventory_adjustment` 完全对应，**零新表**成立 |
| 退货换货 | **任意地点**收退货/换货，库存自动更新 | **D-R8 需修正**（跨店可配） |
| 店内发货 | 店内下单可从任意地点发货，税与运费当场计算 | 与我们「POS 不发起履约」有冲突 → 见 §7 裁决 |

> 读法：Shopify 证明「零售交易 + 库存 + 退货」可以用一套位置模型打通；但它**没有** B2B 合同价、审批、成本核算——这正是我们平台存量能力的优势区。

---

## 5. 中国连锁与 SaaS（海鼎 / 微盟 / 有赞）

| 厂商 | 关键能力 | 与我们零售模块的关系 |
|---|---|---|
| **海鼎 HDPOS / HDWMS / HDCRM** | 生鲜**称重**、散称食品、**促销组合**、**多包装规格**、PC/自助/移动收银、人脸支付；服务永辉、华润万家等连锁 | 暴露我们最大的商品主数据缺口：**无 PLU / 称重标识 / 多包装** |
| **微盟智慧门店** | 线上线下库存一体、**效期精准管控（临期损耗）**、智能补货、组合促销、全渠道商品一键上架 | 效期我们已有 `batches.expiry_date`；组合促销对应促销规则族；智能补货维持不做 |
| **有赞连锁** | 云店「千店千面」、**总部统筹商品/价格/库存**、**门店独立维护销售库存与上下架**、收银 + 进销存 + IoT | 直接支撑 D-R1（门店独立可售）与 D-R10（按门店收窄权限） |
| **有赞新零售** | 会员、储值、积分、私域运营 | 会员属独立域，交易只引用标识 → 支撑 C11 |

> 中国业态的差异是**真实的**，不是「本地化偏好」：称重商品没有 SKU 级条码（靠 PLU），多包装（箱/提/散）影响取价与库存单位，这两条不解决，门店收银场景根本跑不通。

---

## 6. 五维度横向对照

| 维度 | SAP | D365 | Shopify | 中国连锁 | 我们（草案） |
|---|---|---|---|---|---|
| 定价规则 | 条件技术（条件表 + 计算方案） | 价格调整 + 定价优先级 | 价格表 + 自动折扣 | 门店价 + 促销组合 | `rate_table` + `pricing_determination`（骨架已有） |
| 促销并发 | 由 OPPS 单真源求值 | Exclusive / Best price / Compounded | 自动折扣（简单叠加规则） | 组合促销（买赠/门槛/组合价） | **仅互斥**（字段需预留） |
| 班次钱箱 | 班次 + 现金盘点 | 四态班次 + 声明 + 关账 | 班次 + 现金管理 | 交接班 + 钱箱 | 两段（**需补齐**） |
| 跨店退货 | 支持 | 支持 | **支持任意地点** | 常见支持 | **默认禁止**（需改为可配） |
| 离线 | POS 端离线事务 | 在线/离线操作分别配置 | 离线模式 | 弱网补传 | 幂等键（已有决策） |
| 门店库存 | 同一库存实体 | 渠道 + 门店库存 | 多地点库存 | 门店销售库存 | `inventory_balance` + `stock_segment_type` |
| 称重/多包装 | 支持（零售商品模型） | 支持（单位/变体） | 变体（variant） | **刚需** | **缺** |

---

## 7. 对草案的裁决回填（D-R 逐条）

| 决策 | 结论 | 说明 |
|---|---|---|
| D-R1 门店复用 `location` | **保留** | 四家都印证「门店 = 库存位置」，新建实体反而制造第二事实 |
| D-R2 POS 交易独立于 `sales_order` | **保留** | D365/Shopify 的 POS 交易同样是独立实体，与订单只做引用 |
| D-R3 门店库存零新表 | **保留** | Shopify 的 receive/send/adjust 与我们既有单据一一对应 |
| D-R4 促销规则 + 纯函数 + 快照 | **保留并加强** | SAP 的 OPPS 单真源证明：促销求值必须唯一入口，**POS 端禁止自算** |
| D-R5 一期仅互斥 | **修正** | 字段预留 `concurrency_mode` + `priority`；一期只实现 `exclusive` |
| D-R6 支付只登记 | **保留** | 四家都不把清结算放进零售核心 |
| D-R7 离线幂等键 | **保留并补充** | 补「离线交易按 `occurred_at` 过账」与「离线动作白名单」 |
| D-R8 跨店退货默认禁止 | **修正** | 改为「默认同店、跨店可配且需权限、必须引用原交易行」 |
| D-R9 日结差异不改交易 | **保留** | 与 D365「盲关后补声明」同源：事实与对账分离 |
| D-R10 复用位置维度 | **保留** | 有赞的「总部统筹 + 门店独立」正是按门店收窄数据范围 |

**新增两条建议（补进 R1/R2）**

1. **R1 补班次三态与声明动作**：`open → blind_closed → closed`（+ `suspended` 可选），声明金额与支付方式声明独立记录；关账才算溢短。
2. **R2 补称重商品与多包装**：`items` 增「是否称重 / PLU / 多包装换算（散-提-箱）」，否则生鲜与便利店业态无法开单。这是本次研究发现的**最大功能缺口**。

---

## 8. 明确不采纳

| 不采纳 | 理由 |
|---|---|
| SAP 的条件技术全套（条件表/计算方案/存取序列/条件类型） | 我们的 `rate_table + pricing_determination` 已等价覆盖；全套会引入第二套定价语言 |
| D365 的 Compounded 复合折扣（一期） | 无真实叠加用例；字段预留即可，实现留到有需求 |
| SAP UDF 需求预测 / Merchandise Planning | 供应链计划域，与零售交易域解耦 |
| 智能补货算法（微盟/有赞卖点） | 同上；一期只做「要货单」 |
| 自助收银 / 人脸支付 / IoT 硬件 | 终端与合规工程，平台只提供交易与钱箱 API |
| 「离线全可用」 | D365 明确按操作白名单；全可用会破坏库存与价格一致性 |
| 会员储值并入 POS 事务 | 四家均为独立域；并入会产生资金与营销两套事实 |

---

## 9. 缺口（未验证 / 待裁决）

1. **SAP OPPS 的促销冲突解决细节**（多活动命中时如何裁决）未检索到公开说明；只知是单一真源。
2. **D365 的「跨店退货」是否需要额外权限与库存归属规则**未检索到官方细则。
3. **海鼎等国产 POS 的数据模型**（PLU 与条码、称重精度、多包装换算方向）以渠道文章为主，**置信度中**，若要落地需要真实客户样例。
4. **我们有赞/微盟的「门店独立价格」**：是否允许门店改价、改价审批链路，未检索到官方说明。
5. **离线交易的时间排序对盘点的影响**：四家都只说「恢复后同步」，未见「按 occurred_at 重放」的公开说明；这是我们的设计推断，需自测验证。

---

## 10. 结论

1. 这一轮**没有推翻**零售模块草案的骨架（门店 = 位置、POS 独立、库存零新表、促销单真源），但**修正了两条**（D-R5 预留并发字段、D-R8 跨店退货可配），**补了两项**（班次三态与声明、称重与多包装）。
2. 最值得警惕的不是架构，而是**商品主数据的中国业态适配**：称重 / PLU / 多包装，是四家里三家都具备、而我们缺的硬能力。
3. 最值得照搬的一条是 SAP 的**促销单一真源**：促销只在服务端求值一次并写快照，POS 端只落账——这与我们「单一事实源」的既有原则完全同源。

---

## Sources

- [SAP Customer Activity Repository（官方产品页）](https://www.sap.cn/products/crm/customer-activity-repository.html)
- [SAP CAR 模块与能力（retailsolutions AG）](https://www.retailsolutions.ch/focus-areas/omnichannel-customer-centricity/sap-customer-activity-repository)
- [SAP Promotion Management / Omnichannel Promotion Pricing 概览（SAP 网络研讨会 PDF）](https://assets.dm.ux.sap.com/webinars/za-sap-picknpay-virtual-strategy-session/pdfs/day_3_session_3_targeted_promotions_and_personalization_omni_channel_price_and_promotion.pdf)
- [SAP S/4HANA Cloud 2608 零售新特性：OPPS 成为促销单一真源（第三方博客，中高）](https://saptix.com/2026/08/14/whats-new-in-retail-fashion-and-vertical-business-for-sap-s-4hana-cloud-2608/)
- [SAP Retail 功能概览（含 POS Data Transfer & Audit，第三方培训页）](https://www.ecom-group.com/sap-training-courses/sap-retail-overview-of-functions-in-sap-s-4hana-retail-s4irt/)
- [D365 Commerce — Retail discounts（并发模式）](https://learn.microsoft.com/en-us/dynamics365/commerce/retail-discounts-overview)
- [D365 Commerce — Apply multiple retail discounts](https://learn.microsoft.com/en-us/dynamics365/commerce/dev-itpro/Apply-multiple-retail-discounts)
- [D365 Commerce — Pricing settings（复合控制参数）](https://learn.microsoft.com/en-nz/dynamics365/commerce/price-settings)
- [D365 Commerce — Shift and cash drawer management（四态班次 / 盲关）](https://learn.microsoft.com/fil-ph/dynamics365/commerce/shift-drawer-management)
- [D365 Commerce — Online and offline POS operations](https://learn.microsoft.com/fil-ph/dynamics365/commerce/pos-operations)
- [Shopify POS for enterprise（离线模式 / 任意地点退换货）](https://www.shopify.com/ie/solutions/retail/enterprise)
- [Shopify POS 功能（多地点库存 / 收货 / 调拨 / 调整）](https://www.shopify.com/ie/pos/features)
- [有赞连锁解决方案（千店千面 / 总部统筹 / 门店独立库存）](https://www.youzan.com/intro/liansuo)
- [有赞新零售（会员 / 储值 / 积分）](https://www.youzan.com/intro/lingshou)
- [有赞本地生活专业版功能清单（门店独立维护销售库存与上下架）](https://help.youzan.com/displaylist/detail_53_53-2-287018)
- [微盟智慧门店 / 智能 POS（库存一体、效期管控、组合促销）](http://m.weimob.com.cn/zhmd)
- [海鼎 HDPOS 等产品能力（第三方渠道文章，中置信度）](https://nw50109394.b2b168.com/s323456086.html)