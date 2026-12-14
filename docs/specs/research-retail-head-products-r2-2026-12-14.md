# 零售 POS 头部产品研究（第二轮）：现金 / 支付 / 营业日 / 离线 / 退货 / 溢短 / 促销裁决

> 日期：2026-12-14 ｜ 服务于 [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) v0.9
> 目的：只回答 §11 的 7 条未验证缺口 + 促销裁决，不重复前两轮的域分解与国内产品综述。
> 置信度口径：**高** = 厂商官方文档原文；**中** = 官方帮助中心/开发者文档可推；**低** = 第三方资料或推断。文中「【推】」= 本人推断，非厂商文档。

---

## 0. 结论先行（8 条可落地结论）

| # | 结论 | 置信度 | spec 落点 |
|---|---|---|---|
| 1 | 现金收支（存入/取出/安全存款/找零）在头部产品中是**独立于销售支付的现金分录**，不应塞进支付表 | 高 | D-R23：R1 不建表，R4 与日结同批评估 `cash_drawer_movement` |
| 2 | 支付方式可扩展，但「门店可用哪些方式」属**前端/收银台配置**，账务只存 `tender_type` 字符串 | 高 | D-R25：不建门店支付方式表 |
| 3 | 营业日切点是**可配置项**，不是行业唯一值：SaaS 默认 00:00，国内部分产品默认 6:00，均建议设在闭店后 | 高 | D-R26：默认 00:00，夜场 03:00，按门店画像确认 |
| 4 | 离线交易**只做基础收银**：Shopify 离线禁用折扣码，Xstore 离线交易须审核后才可关店；没有厂商文档支持「恢复后重算补差」 | 高（限制）/中（差额） | D-R30：离线不做促销求值，成交价即权威 |
| 5 | 跨店退货**默认回退货门店入库**（Shopify），原店信息保留；D365 用 info/reason code 决定退货地点并可 block inventory | 高 | D-R27：默认本店 + 跨店权限 + 本店→原店调拨差异 |
| 6 | 现金溢短是**阈值 + 审批/原因**，不是自动调账：Toast 超阈值需经理批准，Xstore 必填原因，海鼎审核后不可改 | 高 | D-R28：`retail.cash_variance_threshold` + 审批，只记录 |
| 7 | 多促销裁决靠**确定性全序**：D365「优先级 → exclusive/best price/compound」，SFCC「exclusivity → rank → 类型 → 金额 → ID」，Oracle ORMS 平局按 priority + 字母序 | 高（D365/SFCC）/中（Oracle） | D-R29：priority → 折扣额降序 → rule_id 字典序 |
| 8 | 订单级折扣**必须按行分摊**（Shopify `discount_allocations`、SFCC prorate、SAP OPP 按行摊） | 高 | D-R29：分摊落 `retail_transaction_discount.line_no`，不新增表 |

---

## 1. 钱箱与现金收支

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Toast | 现金分录与销售支付分离，类型含 Cash in / Cash out / Payout / Tip out / Cash drop / No sale；盲关由权限隐藏应有金额 | https://doc.toasttab.com/doc/platformguide/adminCashDrawerPOSOperations.html ｜ https://support.toasttab.com/en/article/Assigning-Multiple-Cash-Drawers-To-One-Employee | 高 |
| D365 Commerce | Float entry、Tender removal、Safe drop、Bank drop、Tender declaration 均为独立 POS 操作；安全柜用专用 register，两笔分录可自动配对或手工对账；另有 Blind close 权限 | https://learn.microsoft.com/en-us/dynamics365/commerce/cash-mgmt ｜ https://learn.microsoft.com/en-us/dynamics365/commerce/shift-drawer-management | 高 |
| Oracle Xstore | 允许配置不显示 over/short；营业结束时按配置提示/锁 register | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmg/register-open-and-close.htm | 高 |
| Lightspeed X-Series | 取现拆成 Cash out / Petty cash out / Petty cash in，开闭店有独立流程 | https://x-series-support.lightspeedhq.com/hc/en-us/articles/25534185400347-Opening-and-closing-a-register | 高 |
| Square | 未见盲关配置的公开说明 | — | 低【推】 |

**结论**：`opening_float / closing_count / expected_cash` 只够「关箱对账」，不足以表达班中现金进出；一旦有找零、缴存、备用金调整，就必须有独立分录。但 R1 不做现金流水也能通过「四态 + 盲关 + 现金盘点」验收，故 **R1 不建表、不播种**，R4 与日结一起定（避免为单点超 20 表边界）。

---

## 2. 支付方式可扩展性

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 | 支付方式在总部建 → 按 store 关联 → 收银台 payment profile 决定可用性与排序 | https://learn.microsoft.com/en-us/dynamics365/commerce/payment-methods ｜ https://learn.microsoft.com/en-us/dynamics365/commerce/payment-profile-registers | 高 |
| Lightspeed | Settings > Payment types 可自建，可限定 outlet | https://x-series-support.lightspeedhq.com/hc/en-us/articles/360000371336-Manual-Non-Integrated-Payment-Type-Setup | 高 |
| Shopify | Admin 可添加 custom payment method | https://help.shopify.com/en/manual/sell-in-person/getting-started/setup-payment-method/enable-payments | 高 |
| Square | POS SDK tender 为固定枚举（Cash / Other 等） | https://developer.squareup.com/docs/sdk/point-of-sale/ios | 中 |

**结论**：可扩展性分两层——「值域」（哪些 tender 存在）与「可用性」（某店/某台能用哪些、排序）。前者用 DB 枚举（`tender_type`，extensible）即可；后者属于终端配置，不进入账务口径，**不建门店支付方式表**。

---

## 3. 营业日切点（business date / cutoff）

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| 美团收银 | 结算时间 `clearingTime` 默认 `00:00:00`，跨自然日门店建议设在闭店后（如 2 点闭店设 3 点） | https://rms.meituan.com/FAQ/FAQDetail/2326 ｜ https://developer.meituan.com/docs/api/rms-pos-api-v1-poi-configs-business-query | 高 |
| 银豹 | 初次日结默认从**当天 6:00** 起算（不足 6 点前推 8 小时），可改为 0 点；交班与日结分离 | https://blog.pospal.cn/kb/484 ｜ https://blog.pospal.cn/kb/2181 | 高 |
| 思迅 | 销售设置含「营业日范围」（示例 17:00–次日 16:59）；班次内次日交易按班次日期记账 | https://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=41202604160053 | 高 |
| Square | Reporting Day start time 为账号级设置，对所有 location 生效 | https://squareup.com/help/us/en/article/6594-end-of-day-reporting-with-square-for-restaurants | 高 |
| Xstore | 24/7 场景用 retail period + 结束前提示（可配）+ 宽限，逾期锁 register | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmo/24-7-trading-environment.htm | 高 |

**结论**：切点没有行业唯一值，是门店级配置；`store_profile.day_cutoff_time` 默认 `00:00`，夜场建议 `03:00`（闭店后），需业务按门店画像确认。交易提交时冻结 `business_date` 的设计与厂商一致。

---

## 4. 离线模式与价差

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Shopify POS | 离线不可用退货/换货/优惠码；离线仅基础售卖 | https://help.shopify.com/en/manual/sell-in-person/shopify-pos/selling-offline/offline-features | 高 |
| Oracle Xstore | 离线仅基础收银/退货，价格可手输；**所有离线交易须审核通过才能关店** | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxmo/offline-transactions.htm | 高 |
| D365 | 离线库同步价格/折扣/配置，离线交易回传后过账 | https://learn.microsoft.com/en-us/dynamics365/commerce/dev-itpro/pos-offline-functionality | 高 |
| 重算补差 | **未找到任何厂商文档描述「恢复后按新价重算并补差额」** | — | 中（缺口） |

**结论**：头部产品的共同做法是「离线收窄能力 + 回传过账 + 事后审核」，而不是恢复后重算。我们应把离线白名单进一步收窄（不做促销求值、不核销券），成交价即权威；仅在服务端重算与成交价不一致时落 `adjustment` 折扣行 + 待确认任务，不改已成交金额。

---

## 5. 跨店退货

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Shopify POS | 默认 Restock at this location（退货店），可关闭；3PL 只能回原地点 | https://help.shopify.com/en/manual/sell-in-person/shopify-pos/order-management/complete-refund-orders | 高 |
| D365 | 可任意门店退；return location 由 info code / reason code 决定，可 block inventory | https://learn.microsoft.com/en-us/dynamics365/commerce/pos-returns ｜ https://learn.microsoft.com/en-us/dynamics365/commerce/sell-return-outside-assortments | 高 |
| Square | 跨店退货限 Plus/Premium 套餐 | https://squareup.com/help/us/en/article/6752-retail-point-of-sale-cross-location-returns | 高 |
| 有赞 | 门店/网点退货入库可设「自动退回 / 手动处理 / 不做退回」；自动退回=按数量退回原仓库 | https://help.youzan.com/displaylist/detail_4_5-1-68108 | 中高（仓库口径，未点明跨店） |
| A 店买、B 店退的门店归属规则 | 国内产品未找到官方公开资料 | — | — |

**结论**：默认「退货店入库 + 保留原店 + 跨店权限」与 Shopify 一致，且不阻断国内「异店退」政策；本店与 SKU 归属店不一致时用内部调拨/结算差异消化，不直接改原店库存。

---

## 6. 现金溢短（over/short）

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| Toast | Closeout Over/Short Max：超阈值须经理批准才能关钱箱；另有仅提示的 Warning 档 | https://doc.toasttab.com/doc/platformguide/platformDeprecatedCashManagement.html | 高 |
| D365 | statement/closing 参数校验，开启后关班即返回校验结果 | https://learn.microsoft.com/en-us/dynamics365/commerce/cash-mgmt | 高 |
| Xstore | 不平衡时须选原因/备注才能接受 | https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmg/register-open-and-close.htm | 高 |
| 海鼎 | 对账单状态「审核/未审核」，**审核后不可修改**；长款公式含备用金与预留备用金 | https://docs.open.hydee.cn/h1/UserModuleOperationManual/7RetailCenter/CashiersStatement.html | 中 |
| 客如云 | 交班录入备用金，逐支付方式核对，系统算差额；全部设备交班后才能关账 | https://imgw.keruyun.net/uploads/75692669f7482e4670d1f184a42a8595.pdf | 中 |

**结论**：阈值 + 审批 + 原因码三件套是共性；差异**只记录**，不自动调账。建议阈值走控制参数 `retail.cash_variance_threshold`（默认 20 元，可按门店等级 20/50/100），超限进审批 + `reason_code`，并落 `audit_log` / `tasks`。

---

## 7. 多促销冲突裁决

| 产品 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| D365 | 三件套：pricing priority + discount concurrency mode（Exclusive / Best price / Compound）+ 全局 concurrency model；同优先级先评估 Exclusive，命中后该行不再接受任何折扣 | https://learn.microsoft.com/en-us/dynamics365/commerce/retail-discounts-overview ｜ https://learn.microsoft.com/en-us/dynamics365/commerce/dev-itpro/Apply-multiple-retail-discounts | 高 |
| Salesforce B2C | 硬编码排序：exclusivity 类别 → rank（小者先；无 rank 最低）→ 折扣类型 → 金额 → ID 字母序；官方明说「不总是最优惠」；订单折扣按行 prorate | https://sfcclearning.com/infocenter/content/b2c_commerce/topics/promotions/b2c_promotion_priority_rules.php ｜ https://sfcclearning.com/infocenter/content/b2c_commerce/topics/promotions/b2c_promotion_compatibility.php | 高 |
| Oracle Advanced Pricing | incompatibility resolve code：Precedence（最小号）或 Best Price（折扣额最大）；**并列时官方称随机选一个** | https://docs.oracle.com/cd/E18727_01/doc.121/e13428/T327893T327908.htm | 高 |
| Oracle ORMS | Best Way 层级：手工券 > 指定客户 > 客户价格组 > 最大节省；BOGO 平局按 priority 再按字母序 | https://docs.oracle.com/cd/E95327_01/oroms/pdf/5/cws_help/ks1020322.htm | 中高 |
| Shopify | product → order → shipping 固定顺序；订单折扣按行比例分摊，分摊策略可配 | https://help.shopify.com/en/manual/discounts/discount-combinations ｜ https://shopify.dev/docs/api/functions/reference/discounts-allocator | 高 |
| SAP OPP | 行级先算、交易级后算并按 sequence 全序执行；交易级优惠按比例摊到相关行 | https://www.ososoft.de/blog/calculation-service-sap-opps-berechnung-des-effektiven-preises | 中（非官方） |
| 有赞 | 插件对级叠加需双方允许，官方维护「叠加互斥表」；计算顺序：会员/限时 > 打包一口价 > 满减送 > 第二件半价 > 券 | https://help.youzan.com/displaylist/detail_4_4-2-49295 | 中 |
| 美团收银 | 可配同享/互斥；同档仅 1 个满减、1 个满送；单品顺序 会员价 > 特价 > 满送 | https://rms.meituan.com/FAQ/retailPos/FAQDetail/3166 | 中 |

**结论**：
1. 一期只需 `concurrency_mode`（exclusive）+ `priority`；`exclusive` 用枚举值表达，**不加独立布尔**，避免非法组合；
2. tie-breaker 必须确定：`priority`（小者胜）→ 折扣金额降序 → `rule_id` 字典序；**不能像 Oracle AP 那样并列随机**，否则同输入两次结果不同、无法对账；
3. 订单级折扣按行分摊是必须项，落 `retail_transaction_discount.line_no`（该字段已存在且必填），尾差给金额最大行，不新增分摊表。

---

## 8. 国内：主数据精度 / 价格管控 / 交班

| 主题 | 事实 | 来源 | 置信度 |
|---|---|---|---|
| 银豹 PLU/条码 | 自编码 7 位；秤码 PLU 默认 5 位（大华秤可 4 位）；生鲜码可配门店前缀；13/18 位预包装码 | https://blog.pospal.cn/kb/28632 | 高 |
| 银豹 精度 | 称重数量存 2 位小数但金额按实际重量算；秤参数金额 2 位、重量 3 位 | https://blog.pospal.cn/kb/479 | 高 |
| 思迅 多包装 | 大包装条码=主码+序号；主商品单价=多单位零售价÷系数；销售 A 扣减小件库存 | https://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=35202410140039 ｜ https://blog.pospal.cn/kb/846 | 中高 |
| 有赞 建议售价 | 区间**按 SKU（规格）级**；空=不限；门店价越界保存报错（不自动改价） | https://help.youzan.com/displaylist/detail_4_5-2-42750 | 高 |
| 海鼎 价格组 | 价格维度为「零售价格组」，调价单按价格组批量执行；权限含变价权、高于标价销售、最低折率 | https://docs.open.hydee.cn/h1/UserModuleOperationManual/3PriceCenter/AdjustThePriceList.html | 中 |
| 银豹 改价 | 按员工角色管控（单品/整单改价开关 + 最低折扣）；商品有固价/时价 | https://pospal.cn/webHelp/html/_Employee_Role.html | 中高 |
| 海鼎 交班 | 长款=实缴−备用金+预留备用金−帐面；对账审核后不可修改 | https://docs.open.hydee.cn/h1/UserModuleOperationManual/7RetailCenter/CashiersStatement.html | 中 |
| 多点/客如云 字段 | 未找到数据模型级公开资料 | — | — |

**结论**：我们的字段粒度按银豹/思迅高置信样本定（PLU 可空、重量精度 3 位、`factor = 小单位数量 / 大单位`）；价格管控维持门店级上下限（现有 `min_margin_pct/max_discount_pct`），**SKU 级建议售价区间**属定价域扩展，一期不建表，R3 用 `rate_record` 键扩展评估。

---

## 9. 对 spec 的回填清单

| spec 位置 | 修改 | 依据 |
|---|---|---|
| §5 决策表 | 新增 D-R23…D-R30 | 本文 §1–§8 |
| §11.1 缺口 | 7 条里 5 条收口、2 条部分收口（SAP 原文、离线补差） | 本文各节置信度 |
| §11.2 待裁决 | 给出建议默认值（切点 00:00 / 跨店本店入库 / 溢短 20 元 / 负库存关闭） | §3、§5、§6 |
| §11.4 新增 | 本轮结论摘要与验证方式 | 全文 |
| §12.1 | R6 增 `retail.cash_variance_threshold` 控制参数（不建表） | §6 |
| §4.3 引用约束 | 明确 PLU 可空、重量 3 位、factor 方向 | §8 |

---

## 10. 未验证缺口（不当作已确认）

1. **SAP OPP 的 conflict 语义**：SAP Help 正文需登录，本轮仅有第三方计算流程描述（中置信）；若二期做 `best_price`，仍需 SAP 顾问确认 sequence 与「最优价」的比较对象。
2. **D365 与 Shopify 在「跨店退货的财务承担」**：公开文档只给库存地点与 block inventory，未给折价/报损由哪家店承担；属于业务政策，不是产品能力。
3. **「恢复后重算补差」**：全部样本均未描述，我们的 `adjustment` 方案仍是设计推断，R4 必须跑「断网 → 改价 → 恢复」自测。
4. **多点 / 客如云的数据模型级字段**：无公开资料，§4.3 的精度结论以银豹/思迅为准。
5. **现金流水表结构**：Toast/D365 证明「独立现金分录」是方向，但其类型全集与对账配对规则未完整公开；R4 建表前需再用 1 家真实客户样例校验。
