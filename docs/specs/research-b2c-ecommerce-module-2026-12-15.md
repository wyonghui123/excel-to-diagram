# B2C 电商模块研究（领域分解 · 对象清单 · 分期建议）

> 状态：**草案 v0.2（2026-12-15，研究稿，未冻结）**。v0.1 覆盖「自营 + 平台」通用 B2C；**v0.2 新增 §11 场景收窄：若全部在第三方电商平台售卖，模块收缩为「平台电商订单中台 / 电商 ERP 接入层」**，对象与分期以 §11 为准，§1–§10 保留作对照。本文只做模块范围与建模研究，不含实现；后续评审通过后再细化为 `spec-b2c-ecommerce-module-scope-*.md`。
> 上游：`spec-oms-supply-chain-unified-architecture-2026-12-06.md`（全渠道订单 / 履约 / 退货的 B2C 场景与 T23–T30）、`spec-retail-module-scope-2026-12-13.md`（D-R15 线上边界、D-R98 线上单退货口径）、`spec-item-master-data-2026-12-13.md`（SKU/变体/类目/属性底座）、`spec-integration-module-2026-11-15.md`（连接 / 映射 / staging / 投递）、`spec-pii-permission-adaptation-2026-12-15.md`（收件人 PII 脱敏与 revealable）。
> 外部样本：Shopify、Salesforce B2C Commerce（SFRA / OCI）、Adobe Commerce、commercetools / BigCommerce、有赞 / 微盟 / SHOPLINE、淘宝 / 京东 / 抖音 / 拼多多开放平台、微信小程序发货信息管理服务。

## 0. 结论先行

1. **B2C 电商模块是独立的「渠道交易域」（建议 `domain=ecommerce`），不是零售模块的购物车插件，也不是 OMS 的履约子系统。** 它管「渠道 × 店铺 × 商品/渠道货品 × 购物车/结算 × 计价促销 × 在线支付编排 × 渠道订单接入 × 会员/忠诚度（范围待裁决）」，订单/库存/履约/退货/财务事实继续复用平台既有对象。
2. **平台底座已比预期完整**：`sales_orders` 已有 `channel='ecommerce'` 与 `(tenant_id, order_source, source_order_no)` 唯一幂等键（v471）；商品主数据已有 `items`（SKU）/变体/类目树/属性值/条码/换算（item-master spec）；价格已有 `rate_table/rate_record/pricing_determination`；促销已有 `promotions/promotion_rules/promotion_scopes`（含 `channel` 与 7 种规则类型、`member_tier` 占位，但仅门店排他、行级求值）；集成模块已有 `integration_connection` / `change_events` / `notification_deliveries` / `import_staging_rows` / `task_runs`。
3. **真正缺口 7 类（核心约 15–18 张新表；会员另计 5–6 张）**：渠道店铺与授权、渠道货品发布/映射、购物车与结算、**优惠券与订单级促销分摊**（不是新建第二套引擎，而是扩展现有促销引擎）、渠道订单扩展与外部售后同步、**在线支付/退款编排（与财务 L1 联合）**、**B2C 会员/积分/储值（与 B2B CRM 分离）**；内容装修/评价/客服/推荐/直播等列为可选或外部。
4. **本期切口建议：先做「B2C 交易中台 + 渠道接入 API」**，默认不做自研商城装修/页面搭建前端、不做支付通道与清结算、不做推荐/搜索算法与客服 IM、不建第二套订单/库存/履约/审批/任务/审计。前端（H5/小程序/App）可由外部团队或独立项目对接 Storefront API；若确需自研，单列为终端/前端项目（延续零售 D-R16 的「终端不自研」纪律）。
5. **单一事实源硬约束（建议冻结为 D-E1…D-E12）**：
   - **D-E1** 订单唯一真源是 `sales_orders`（`channel='ecommerce'`），不建 `ecommerce_orders` 第二套交易头；渠道原始报文/外部售后/外部结算只作镜像或证据表。
   - **D-E2** 外部订单幂等键沿用 `(tenant_id, order_source, source_order_no)`；渠道回调/推送统一进事件收件箱（唯一键去重），乱序/重试/重复推送必须可重放且不重复下单。
   - **D-E3** 价格/促销**服务端单点求值**：购物车预览、结算、下单三处同一引擎；订单行落「成交价 + 命中规则 id/版本 + 折扣分摊明细」快照，前端不得自算价。
   - **D-E4** 购物车不占库存、不落应收；购物车是可丢弃草稿，`checkout_session` 有 TTL；**提交订单才预占库存**，超时未支付释放（复用库存域预占/需求，不建第二套可售量）。
   - **D-E5** 金额分解统一 `subtotal / discount_total / shipping_total / tax_total / payable_total / paid_total / refunded_total`，尾差入末行；折扣/券/积分/运费按行分摊并落明细，不允许「金额差即折扣」。
   - **D-E6** 支付只做**编排与登记**：B2C 生成支付意图/尝试并处理回调幂等，不持有资金、不做清分；退款/结算/对账归财务 L1 支付域（零售 R-1 已登记同一缺口，需联合设计）。
   - **D-E7** 库存唯一真源是 `inventory_balance` / 库存域作业；B2C 不维护「渠道可售库存」第二本账；渠道库存同步只是库存变动量的下游投影，防超卖靠预占/扣减原子性。
   - **D-E8** 会员/忠诚度独立子域：`party(person)` 可作身份底座，但**不复用 `customer_accounts`（B2B 客户）**；B2C 订单只存 `member_ref`（与零售 R-14 一致）；积分/储值必须是流水账（ledger），不得直接改余额。
   - **D-E9** 渠道货品是主数据的「渠道镜像」：`items` 是唯一商品/库存/成本口径，渠道标题/图片/渠道价/发布状态落 `channel_listing`，渠道字段不得反向成为主数据真源；映射缺失阻断同步并进 `tasks`。
   - **D-E10** 收件人姓名/手机/地址属 PII：订单落地址快照；解密/查看走 PII 权限 + revealable + 审计；平台隐私号/密文不允许明文落日志。
   - **D-E11** 促销引擎不建两套：扩展既有 `promotions/promotion_rules/promotion_scopes`（补渠道 scope 值、券核销、购物车/订单级求值与分摊、叠加/优先级），若零售与 B2C 冲突则由平台「定价促销域」统一承接，禁止另建 `ecommerce_promotions`。
   - **D-E12** 售后/退款复用 `sales_order` 退货链 + OMS 退货/库存冲正 + L1 退款；B2C 只做外部售后镜像（`channel_after_sale`）与自助售后入口，不建第二套退货执行引擎。

## 1. 切口与边界

### 1.1 为什么不能切成「零售 + 购物车」

- 零售模块 D-R15 已冻结：**门店侧把线上当作订单来源**，不做购物车/详情/内容/营销；零售 6 子域（门店班次 / 门店库存 / 门店价促 / POS 交易 / 退货 / 日结）几乎不覆盖电商交易。
- 外部产品也把「数字商务」与「门店零售 / OMS」分产品线：Oracle 是 RMS/RPM/RA/SIM/Xstore；Salesforce 是 **Commerce Cloud（数字商务 前端+商务引擎）+ OMS（独立履约）+ OCI（统一库存）**；Shopify 是 Online Store / Checkout / Payments / Markets / Fulfillment / Returns / POS 多个产品面，但共享商品、客户、订单与库存记录。
- 因此 B2C 电商模块的切口是 **渠道体验的商务引擎 + 渠道接入**，而不是再建订单/库存/履约引擎。

### 1.2 平台内边界（建议）

| 相邻模块 | 归属 | B2C 模块关系 |
|---|---|---|
| 销售/订单（sales） | `sales_orders` / `sales_order_lines` / 退货单 / 换货单 | B2C 下单写入 `sales_orders(channel='ecommerce')`；不建第二套订单/行 |
| OMS / 履约 | `fulfillment_order` / `fulfillment_pickup` / 寻源拆单 / 发货 / `shipments` | 支付/审单后交给 OMS 履约；B2C 不自己拆单/寻源/发货 |
| 库存（inventory） | `inventory_balance` / 预占 / 入库 / 出库 / 调拨 / 盘点 / 退货回库 | 下单预占、取消释放、退货回库全部走库存域服务 |
| 商品主数据（item） | `items` / 变体 / `item_groups` / `item_attribute_values` / `item_barcodes` | 只读引用；渠道发布与渠道字段落 `channel_listing` |
| 定价（pricing） | `rate_table` / `rate_record` / `pricing_determination` | 复用取价；可加渠道/会员等级因子 |
| 促销（promotion） | `promotions` / `promotion_rules` / `promotion_scopes` | 复用并扩展（券/订单级/分摊/叠加），不建第二套 |
| 集成（integration） | `integration_connection` / 事件/订阅/投递 / staging / `task_runs` | 第三方平台适配器与同步运行面复用 |
| 财务 / 支付（L1，待建） | 支付、退款执行、结算、总账、发票 | B2C 只登记支付意图/回调与引用；资金清分/退款执行/开票归财务域 |
| 零售（retail） | 门店 POS、门店库存、门店促销、门店日结 | 线上单自提/门店发货通过 `sales_order` + `fulfillment_pickup` 衔接；BOPIS/即时零售不新建执行链 |
| CRM（B2B） | 线索/商机/报价/合同/工单 | 与 B2C 会员不同；可共享 `party` 与 `case`（客服工单可选） |
| 平台治理 | `tasks` / `approval` / `audit_logs` / RBAC / 数据权限 / PII | 售后审核、异常单、对账差异走平台 tasks/approval；敏感动作走 `write_business_audit` |

### 1.3 明确默认不做（见 §8）

前端商城装修/页面搭建、支付通道与清结算、推荐/搜索算法、客服 IM、物流 TMS、自建内容 CMS、分销/直播/社区团购等营销玩法（二期按业务触发）。

## 2. 头部产品怎么切「B2C 电商模块」

| 产品线 | 模块构成 | 对我们最有借鉴价值的一块 |
|---|---|---|
| Shopify | Online Store（主题/页面/多市场）、Checkout（Checkout Blocks / Functions / 支付扩展）、Payments（Shop Pay / 分期 / Global-e）、Markets、Discounts、Fulfillment/Shipping、Returns、Customer accounts、B2B、POS、Sidekick AI；2026 强调 checkout 可扩展、多渠道商品数据映射、多源商品集合 | **购物车/结算与支付/履约解耦**；**渠道级商品数据映射**（同一主商品面向不同销售渠道映射字段）；Functions 式可插拔规则而非改内核 |
| Salesforce B2C Commerce（SFRA / PWA Kit） | Catalog/Category/Search/Einstein、Cart/Checkout（访客+注册、多地址、保存支付/地址、Apple Pay）、Account/订单历史/愿望单/评价/忠诚度插件/GDPR 同意与导出删除、ISPU/BOPIS；Business Manager；SCAPI；**Salesforce Order Management + OCI 统一库存** | **B2C Commerce + OMS + OCI 三件套**：商务引擎管购物体验，订单/寻源/售后交给 OMS，库存跨渠道一份；**GDPR/同意/隐私**、**BOPIS/门店发货** 用同一订单与库存；2026 开放 catalog/cart/checkout/merchant API 给 Agent/MCP |
| Adobe Commerce | Catalog（可配置/组合/虚拟/可下载）、**Cart Price Rules + Catalog Price Rules + Coupon Codes**、Checkout（访客、Instant Purchase 两步结算、多地址）、MSI 多源库存、Page Builder、客户分群、B2B 公司账户、Storefront drop-ins（Apple Pay/Google Pay/PayPal、支付服务 4.x）、AI 搜索/推荐/CDP、2026 购物车自选赠品/免费礼品 | **促销双引擎**：目录价规则（商品页/列表价）+ 购物车价规则（含券码、使用次数、客户分组、时间窗）；**券码独立于规则并可批量导出/追踪**；Instant Purchase 用已存支付/地址 |
| commercetools / BigCommerce（MACH / Composable） | API-first 模块化：catalog、cart、checkout、search、pricing、promotions、subscriptions；headless Next.js storefront；多 storefront（品牌/区域/客群）；Marketplace/Omnichannel | **Composable 边界**：每个能力独立 API、可替换；**多 storefront** 共享后端；headless 前端与商务引擎彻底解耦 |
| 有赞微商城（国内私域 SaaS 参照） | 工作台、多渠道（店铺装修/微页面/微信·支付宝·小红书·快手小程序/App 开店）、内容、商品（实物/虚拟/电子卡券/分组/限购/起售/定时上架）、订单（订单管理/售后维权/批量退款/评价/发货/即时配送/分销订单）、资产（账户/对账/分账）、营销、客户（CRM/会员等级/积分/储值/权益卡/人群）、数据、设置、分销员、消息；2026 忠诚度：等级（消费/成长值/储值）、积分、权益礼包（积分/券/折扣/包邮） | **国内私域电商模块全集**：把「店铺—商品—交易—履约—营销—会员—资产—数据」拆成后台菜单；**会员等级/积分/储值/券/权益**是独立运营面；**对账/分账/资产**独立 |
| 微盟 / SHOPLINE / 店匠 | 微盟：微商城（多用户商城/品牌 B2C/直播商城/分销商城），全渠道私域；SHOPLINE：跨境独立站，2026 接入 Accio Work / ChatGPT / Claude 等 AI 渠道承接流量 | 多渠道开店 + 直播/分销等营销场景；**AI Agent 渠道入口**（把对话式 UI 当新流量渠道） |
| 平台电商（淘宝/天猫/京东/抖音/拼多多/微信小店） | 订单列表/详情（轮询或 RDS 推送）、商品/库存/价格、发货与物流、**电子面单**（菜鸟/无界/多多/抖音/字节面单）、售后列表/处理、退款、地址修改/加解密/脱敏、发票上传、合单校验、风控上报、账单 | **渠道接入面**：订单同步、售后同步、发货/电子面单、地址隐私、发票、对账是独立能力；**奇门全渠道派单**（接单/拒单/发货/退款实时通知）；**微信小程序发货信息管理**：支付后资金冻结，发货信息上传 + 确认收货后才结算，48h 未发货提醒 |
| 支付编排（Stripe / Adyen / 微信支付 / 支付宝） | Payment Intent / Payment Attempt、退款、争议（Dispute/Chargeback）、Webhooks、Payout、风控 Radar、市场分账（destination/direct charge） | **支付意图与支付尝试分离、回调幂等、争议/拒付流程、资金结算归支付域**；B2C 只编排不持牌 |

### 2.5 收敛、真分歧与我们的现实差距

**收敛（多家一致）**

| # | 共识 | 代表 |
|---|---|---|
| B1 | 商品/类目/属性/搜索是商品侧，订单/履约/售后是交易履约侧，会员/权益是忠诚度侧，三块边界清晰 | SFCC / Adobe / 有赞 / commercetools |
| B2 | 价格与促销服务端单点求值，前端只展示；规则+条件+权益+适用范围可配置 | Adobe 双规则 / Salesforce Promotion / SAP / 有赞营销 |
| B3 | 购物车与订单分离；结算有 TTL；提交订单落快照；支付与订单状态分开 | Shopify / SFCC / Adobe / 有赞 |
| B4 | 渠道订单接入必须有外部单号幂等键、映射、重试、状态机映射、异常挂起 | 淘宝/京东/抖音/拼多多 / 微信小店 |
| B5 | 会员等级/积分/储值/券是运营面，订单只引用会员标识；储值/积分是账本 | 有赞 CRM 忠诚度 / SFCC 插件 |
| B6 | 全渠道共享一份库存（门店=仓，BOPIS/门店发货），OMS 统一寻源履约 | Salesforce OCI + OMS；Shopify multi-location；有赞门店 |
| B7 | 支付通道、清结算、拒付/风控在外部或支付域；商务引擎只登记与编排 | Stripe / Adyen / Shopify Payments / 国内聚合支付 |
| B8 | 国内平台强合规：发货信息管理（资金冻结）、电子面单、发票、地址加解密/隐私号、平台售后时效 | 微信小程序 / 抖音 / 淘宝 / 拼多多 |

**真分歧（需要裁决，见 §7）**

| # | 分歧 | 两种做法 | 我们的建议默认 |
|---|---|---|---|
| X1 | 前端商城自建 vs 只做商务中台 | 自建装修/页面/主题（Shopify/有赞）；headless API 交给前端（commercetools/大客户自建） | **先做商务中台 + Storefront API，不做装修/前端**；若业务必须「一键开店」再立项前端 |
| X2 | 会员/忠诚度归属 B2C 还是 CRM | SFCC Shopify 内建/插件；国内有赞把 CRM/会员作为独立运营域 | **独立会员子域（轻量核心：身份/等级/积分/地址/同意）**，储值/营销自动化/SCRM 二期或外接 |
| X3 | 促销引擎共用 vs 电商独立 | Adobe catalog + cart 双引擎但同属商务；国内平台营销中台 | **共用平台促销引擎**（零售 + B2C），硬币面是券/订单级/叠加/分摊能力，不建第二套表 |
| X4 | 支付自建 vs 适配器 | 平台自建支付（Shopify Payments/微信支付）；或只对接第三方 | **不自建资金通道**，做支付编排适配器；退款/清结算与 L1 财务联合 |
| X5 | 商品主数据是否建电商 PIM/独立商品中心 | Shopify/有赞商品独立于 ERP；大企业用 PIM + ERP | **复用平台 items 主数据**；渠道文案/图片/渠道价/发布状态放 `channel_listing`；不自建 PIM |
| X6 | 履约是否 B2C 自建 | Salesforce 独立 OMS；有赞自建发货/即时配送 | **复用平台 OMS/履约**；B2C 只做发货单/面单适配与状态回传 |

**我们与头部的真实差距（不在架构）**

1. **支付/退款/结算域缺位**：平台无 L1 支付事实（只有 `retail_payments` 门店登记），B2C 无法闭环在线支付与退款；先做适配器并在财务域补 L1，是 P0 前置。
2. **促销引擎只有门店排他行级求值**：`promotions` 虽有 channel 字段（all/pos/online_pickup/marketplace）与 7 种规则类型，但 `concurrency_mode` 只有 exclusive 落地、无券、无购物车/订单级叠加、无分摊明细、无包邮/会员价完整链路。
3. **无会员/忠诚度域**：`customer_accounts` 是 B2B（税类/账期/贸易条款）；`party` 可承载个人身份，但缺会员账户、渠道身份（openid/unionid/手机号）、等级、积分/储值流水、地址簿。
4. **渠道接入缺适配器层**：集成模块已有连接/映射/staging/投递/异步任务，但没有电商平台（淘宝/京东/抖音/拼多多/微信小店）适配 SPI 与订单/售后/面单/账单同步模型。
5. **销售订单缺电商金额细节**：无显式运费字段（现有 `header_surcharge_amount` 语义是附加费不等于运费）、无折扣归因明细、无实收/已退金额投影；需与销售/财务域共同扩展。
6. **我们的相对优势**：审批、审计、维度权限/PII、成本核算、库存/履约/退货一体化、任务闭环——应做「可被多渠道/多前端复用的商务中台」，而非轻量开店 SaaS。

## 3. 平台现状盘点（建什么、复用什么）

### 3.1 可直接复用（不重复造轮子）

| 能力 | 现有对象/服务 | B2C 用法 |
|---|---|---|
| 订单主模型 | `sales_orders` / `sales_order_lines`（v471：`channel`、`order_source`、`source_order_no` 唯一、`refund_mode/refund_channel`） | 所有自营/平台订单统一落这里；不建第二套订单头 |
| 退货/换货 | 销售退货单、OMS 退货、`deliveries` 退货链、库存反向 | 线上售后执行复用 |
| 商品主数据 | `items`（SKU）/变体（model+option）/ `item_groups` 类目树 / `item_attribute_values` / `item_barcodes` / `item_uom_conversion` / `item_structures` | 只读引用；渠道发布另表 |
| 定价 | `rate_table` / `rate_record` / `pricing_determination` | 复用取价；可加渠道/会员等级因子（`factor_catalog`） |
| 促销 | `promotions`（已有 `channel`、时间窗、审批/发布/撤销）/ `promotion_rules`（7 种类型 + condition/benefit JSON + priority）/ `promotion_scopes`（store/item/item_group/category/member_tier 等） | 扩展券/订单级/分摊/叠加，不建第二套 |
| 库存 | `inventory_balance` / 预占 / 入库 / 出库 / 调拨 / 盘点 / 调整 / `inventory_lock` | 下单预占、支付/取消/退货走库存域 |
| 履约与物流 | `fulfillment_order` / `fulfillment_pickup` / `deliveries` / `shipments` / `carrier*` / `freight_order` / `transport_handover` / `delivery_slot` | 履约、发货、承运商、电子面单外部号登记 |
| 主体与地址 | `party`（person/organization）、`party_addresses` / `addresses`、`party_relation`、`party_attribute_values` | 个人身份底座与地址簿（可扩会员表） |
| 集成能力 | `integration_connection`（连接/方向/签名容忍/密钥轮换）、`change_events` / `change_subscriptions` / `notification_deliveries`、`import_staging_rows`、`task_runs` / `JobDispatcher`、`doc_flow` 映射三钩子 | 渠道连接、回调接收、同步任务、批量导入、重试投递 |
| 人工闭环/治理 | `tasks` / 认领 / SLA、`approval_policy`、`audit_logs` + `write_business_audit`、RBAC / 数据权限 / 字段 PII / revealable | 异常订单、售后审核、对账差异、敏感操作审计 |
| 财务骨架 | `customer_invoice` / 应收期次 / 税务编码 | 开票与应收引用；退款/清结算待 L1 |
| 消息/通知 | `notification_*` / `message_occurrences` | 订单/售后/发货通知渠道（短信/站内/微信模板消息由适配器） |

### 3.2 真正缺的（按重要性）

| 缺口 | 说明 | 新建/扩展 |
|---|---|---|
| 支付/退款编排 | 平台无在线支付意图、支付尝试、回调去重、退款执行 | 新建（或随 L1 支付域统一建，B2C 消费 port） |
| 渠道店铺与授权 | 平台店铺（渠道编码、外部 ID、授权/token 引用、发货仓/门店映射、结算账户引用） | 新建 `channel_shop` + `channel_shop_location` |
| 渠道货品 | 渠道发布状态、外部 SPU/SKU、渠道价/库存同步策略、渠道标题/图片覆盖 | 新建 `channel_listing`（复用 items/item_xref 不建第二商品） |
| 购物车/结算 | 匿名/登录购物车、合并、结算会话、地址/运费/券/发票选择、幂等与 TTL | 新建 `shopping_cart(_line)` + `checkout_session` |
| 优惠券与订单级促销 | 券模板/券码实例、领取/核销/限领/有效期、购物车/订单级求值与分摊、运费促销、叠加优先级 | 扩展 `promotions` 规则族 + 新建 `coupon_template` / `coupon_code` / `sales_order_discount` |
| 渠道订单扩展 | 外部状态/买家信息/留言/承诺发货时间/发票/原始快照/平台费用 | 新建 `channel_order_ext`（1:1 挂 `sales_orders`） |
| 渠道售后/对账 | 外部售后单同步与状态映射；平台账单/结算导入对账 | 新建 `channel_after_sale`；对账/账单 P2 与财务联合 |
| 回调收件箱 | 外部 webhook/推送事件幂等、重试、死信 | 新建薄表 `channel_inbound_event`（或复用 staging，见 §7） |
| 会员/忠诚度 | 会员账户、渠道身份（openid/unionid/手机号）、等级/成长值、积分/储值流水、地址簿/同意 | 新建 5–6 张（范围待裁决） |
| 销售订单金额细节 | 运费、折扣归因明细、实收/已退金额读模型 | 扩销售域（字段/明细表），不新建电商订单表 |

## 4. 建议的域分解与对象清单

### 4.1 子领域划分（建议 `domain=ecommerce`）

| 子领域 | 承担什么 | 建议期次 |
|---|---|---|
| E1 渠道与店铺 | 渠道/店铺注册、平台店铺授权、发货仓/自提门店映射、渠道事件收件箱、渠道接入配置 | E1（自营） / E3（第三方） |
| E2 商品与渠道货品 | 渠道发布、外部 SKU 映射、渠道价/库存同步策略、渠道内容覆盖（复用 item 主数据） | E1 |
| E3 计价与促销 | 复用取价；扩展促销渠道/券/订单级/分摊/叠加；价格快照 | E1（基础） / E2（券/叠加） |
| E4 购物车与结算 | 购物车、合并、结算会话、地址/运费/券/发票选择、TTL 与幂等 | E1 |
| E5 订单与支付编排 | 下单到 `sales_orders`、渠道订单扩展、支付意图/尝试/回调、取消；复用 OMS 履约 | E1（自营） / E3（平台） |
| E6 售后与渠道同步 | 售后申请、外部售后镜像与状态映射、退货/退款执行复用 | E2/E3 |
| E7 会员与忠诚度 | 会员账户/身份/等级/积分流水/地址/同意；储值与权益（二期，财务协同） | E2（核心） / E4（储值） |
| E8 内容与互动（可选） | 装修/页面、评价问答、愿望单、客服 IM、搜索推荐、直播/分销 | E5 或外部 |
| E9 对账与结算（财务协同） | 平台账单导入、支付/退款/订单对账、渠道费用、结算差异任务 | E4（与 L1 联合） |

> 边界提醒：E3 的促销引擎与零售共用；E5 的订单/支付事实与销售/财务共用；E6 的退货执行与 OMS/库存共用；E7 不与 B2B CRM 共用客户账户；E8 默认不做。

### 4.2 对象清单（核心新建约 15–18 张；会员另计 5–6 张；多数既有对象复用）

| # | 对象 | 新建/扩展/复用 | 关键点 | 期次 |
|---|---|---|---|---|
| 1 | `channel_shop` | 新建 | 渠道店铺：`channel_code`（web/miniprogram/wechat_shop/taobao/jd/douyin/pdd/xiaohongshu…）、`shop_name`、`external_shop_id`、`connection_id`（复用集成连接）、授权引用/token 过期、状态、默认币种/时区、结算账户外部引用、状态映射配置 | E1/E3 |
| 2 | `channel_shop_location` | 新建（薄） | 店铺发货仓/自提门店映射：`shop_id`、`location_id`、优先级、是否默认、履约范围（ship_from_store/BOPIS/即时配送） | E1/E3 |
| 3 | `channel_inbound_event` | 新建（薄） | 渠道推送/回调收件箱：`shop_id`、`event_type`、`external_event_id`、`payload_hash`、`payload`、`status(received/processing/processed/failed/ignored)`、重试次数、错误、处理时间；唯一 `(shop_id, external_event_id)` | E1/E3 |
| 4 | `channel_listing` | 新建 | 渠道货品发布：`shop_id`、`item_id`、`external_spu_id`、`external_sku_id`、`publish_status`（draft/listed/delisted/rejected/blocked）、渠道价/同步策略、渠道类目、标题/副标题/图片覆盖 JSON、`sync_status`/`last_sync_at`/`error`；唯一 `(shop_id, item_id)` | E1/E3 |
| 5 | `coupon_template` | 新建 | 券模板：绑定 `promotion_id`（复用规则与权益）、发券方式（固定码/批量码/领取）、总量/每人限领、有效期、适用渠道、叠加策略、状态 | E2 |
| 6 | `coupon_code` | 新建 | 券码/券实例：`code`（唯一）、`template_id`、`member_ref`（公开码可空）、状态（issued/claimed/used/expired/voided）、领取/使用订单、使用时间；有效期可覆盖模板 | E2 |
| 7 | `sales_order_discount` | 扩展销售域（新建明细表） | 订单/行折扣归因：`sales_order_id`、`line_id`（可空=订单级）、`source`（promotion/coupon/member/manual/shipping/rounding）、`rule_id`、`rule_version`、`coupon_code_id`、`amount`、分摊方法；与 `sales_order_lines.discount_amount` 一致性由服务保证 | E2（基础可先只落头/行金额+规则快照） |
| 8 | `shopping_cart` | 新建 | 购物车：`shop_id`、`member_ref` 或 `guest_token`/`device_id`、币种、状态（active/converted/merged/abandoned）、过期时间、最近活动时间、来源 | E1 |
| 9 | `shopping_cart_line` | 新建 | 购物车行：`cart_id`、`item_id`、`uom_id`、数量、是否选中、加购价快照（仅展示，不作价）、唯一键防重复行 | E1 |
| 10 | `checkout_session` | 新建 | 结算会话：`cart_id`、token、状态（created/confirmed/paid/expired/cancelled）、收货地址快照、配送方式/运费预估、券选择、发票信息、金额快照、幂等键、过期时间、`sales_order_id`、`payment_intent_id` | E1 |
| 11 | `channel_order_ext` | 新建（1:1） | 渠道订单扩展：`sales_order_id` 唯一、`shop_id`、外部状态/原始状态、买家标识/昵称、买家留言、承诺发货时间、平台费用、发票信息、地址密文引用、原始报文引用 | E1/E3 |
| 12 | `payment_intent` | 新建（或 L1 承接） | 支付意图：业务类型/业务 id、店铺、渠道、金额/币种、状态（created/pending/requires_action/paid/failed/cancelled/expired/refunding/refunded）、幂等键、外部交易号、过期/支付时间、渠道返回摘要 | E1（与 L1 联合） |
| 13 | `payment_attempt` | 新建（或 L1 承接） | 支付尝试：`intent_id`、网关/支付方式、请求号、状态、外部流水号、错误码、回调时间；与 intent 1:N，幂等键唯一 | E1（与 L1 联合） |
| 14 | `payment_notify_event` | 新建（或复用收件箱） | 支付/退款回调事件：渠道、外部事件 id、验签结果、解析摘要、处理状态；唯一幂等、重放安全 | E1（与 L1 联合） |
| 15 | `channel_after_sale` | 新建 | 外部售后镜像：`shop_id`、`external_after_sale_no`（唯一）、`sales_order_id`、类型（refund_only/return_refund/exchange）、状态、原因、金额、商品映射、平台时限/仲裁状态、关联平台退货单/退款 | E3 |
| 16 | `channel_settlement_bill` / `_line` | 新建（P2，财务联合） | 平台账单/结算明细导入与对账：账单批次、平台订单号/金额/佣金/补贴/退款、对账状态、差异任务 | E4 |
| 17 | `member_account` | 新建（会员子域） | 会员主账户：`member_no`、`party_id`（可空）、状态、等级、成长值、注册来源/店铺、最近登录；**不复用 `customer_accounts`** | E2 |
| 18 | `member_identity` | 新建（会员子域） | 渠道身份：`member_id`、`identity_type`（phone/email/wechat_openid/unionid/alipay/device）、标识值（规范化+哈希/加密）、渠道店铺、绑定/解绑时间；唯一 `(type, value)` | E2 |
| 19 | `member_tier` | 新建（会员子域） | 等级定义与权益门槛（消费/成长值/储值条件、有效期/保级规则、折扣/积分倍数/包邮等），可作为配置表或平台参数化配置 | E2 |
| 20 | `member_growth_ledger` | 新建（会员子域） | 成长值/积分流水账：`member_id`、类型（earn/redeem/expire/adjust）、变更值、变更后余额、来源（订单/签到/任务/手工）、业务引用、发生时间；禁止直接改余额 | E2 |
| 21 | `stored_value_account` / `stored_value_ledger` | 新建（E4/财务） | 储值账户与流水（充值/消费/退款/赠送/提现/调整）；资金负债属性，需财务域确认与对账；默认二期 | E4（可选） |

**不复用/不新建清单**：
- 不建 `ecommerce_orders` / `ecommerce_order_lines`（用 `sales_orders` + `sales_order_lines`）；
- 不建第二套库存/可售量表（用 `inventory_balance` + 预占）；
- 不建第二套履约/寻源/发货引擎（用 OMS/履约）；
- 不建第二套促销引擎（扩展 `promotions*`；如与零售隔离困难，则收归平台定价促销域，同一套表）；
- 不建第二套商品/SKU 模型（用 `items` / 变体 / 类目 / 属性）；
- 不建第二套审批/任务/审计（用平台 `tasks` / `approval` / `audit_logs`）。

### 4.3 关键状态机（草案）

**购物车 `shopping_cart.status`**：`active → converted | merged | abandoned`；`active → expired`（TTL 任务扫描）；已 converted 的购物车只读，不能回退；登录合并用同 member 的 active cart，行合并规则（同 item/uom 合并数量、否则迁行）。

**结算会话 `checkout_session.status`**：`created → confirmed → paid | cancelled | expired`；`confirmed` 成功提交订单后才转 `paid`（由支付结果驱动）或 `cancelled`（超时/主动取消）；重复提交按幂等键返回原单；过期后释放库存预占并置 `expired`。

**支付意图 `payment_intent.status`**：`created → pending → requires_action → paid | failed | cancelled | expired`；已支付后 `paid → refunding → refunded`（退款金额可部分，状态按累计退款判定，退款执行与状态归 L1 支付域）。支付回调必须幂等，乱序回调只允许「向前」状态推进或记录待处理。

**渠道订单 `channel_order_ext` 同步**：以 `sales_orders` 状态为准；外部状态用配置映射表映射为内部状态 + `raw_status` 留痕；未知状态写入 `channel_inbound_event` 挂起并建 `tasks`（不静默丢弃）。

**售后 `channel_after_sale.status`**：`received → processing → approved → returning → refunding → completed | rejected | closed`；平台可介入/仲裁状态实时同步，内部执行状态以销售退货单/库存/退款单为准，镜像表不反写执行事实。

**渠道店铺 `channel_shop.status`**：`draft → active → expired | disabled`；授权过期任务提醒；停用后禁止同步/接单，但历史订单与售后仍可处理。

**会员 `member_account.status`**：`active → frozen → closed`；冻结不可下单/领券但可查询；关闭需满足无余额/无欠款（储值场景）并保留流水。

### 4.4 关键链路（草案）

1. **自营下单（H5/小程序/App）**：浏览渠道商品（`channel_listing` + `items` + 价格/促销预览）→ 加购（`shopping_cart`）→ 结算（`checkout_session`：地址/运费/券/发票，服务端重算价）→ 创建 `payment_intent` 并调支付渠道 → 支付回调（幂等）→ 事务内生成 `sales_orders(channel='ecommerce', order_source, source_order_no)` + 行/折扣快照（`sales_order_discount`）→ 库存预占 → 交 OMS 履约（寻源/发货/自提）；超时未支付：关闭支付意图 + 取消订单 + 释放预占 + 回补券码。
2. **第三方平台订单接入**：平台推送/轮询 → `channel_inbound_event` 去重 → 拉取订单详情 → 商品映射校验（`channel_listing`/`item_xref`）→ 地址脱敏解析（PII 权限/审计）→ 复用 `sales_orders` 建单（`channel='ecommerce'`、`order_source=平台`、`source_order_no=平台单号`）→ `channel_order_ext` 存镜像 → 预占库存 → OMS 履约 → 发货回传平台（含电子面单取号/打印）→ 平台账单对账。
3. **取消/缺货/拦截**：平台取消/买家取消/超时未支付/缺货 → 走订单取消/库存释放/退款意图（L1）→ 回传外部状态；异常进 `tasks`。
4. **售后/退货退款**：买家申请（自营入口或平台同步 `channel_after_sale`）→ 审核（复用审批/规则）→ 生成销售退货单（或平台退货单）→ 回退检验/回库（复用 OMS/库存）→ 退款申请（L1 执行，原路退回/信用/储值）→ 回写售后状态；平台介入/仲裁按状态映射同步。
5. **促销核销**：活动/券命中 → 行级优惠计算与分摊 → 下单锁定券码（`coupon_code.status=used` + 写订单折扣明细）→ 取消/退款按规则退券（可配置：过期/已用退回策略）→ 并发控制（券码唯一状态 CAS + 限领/限用计数）。
6. **渠道商品/库存同步**：主数据变更（items/价格/库存变动事件）→ 生成渠道同步任务（出站）→ 通过集成连接投递 → `channel_listing.sync_status` 更新；冲突/拒绝进入任务；库存同步只做增量/对账，不做 B2C 第二本库存账。

### 4.5 建议的金额与折扣模型

- 订单头（`sales_orders` 既有或扩展）：`gross_amount`（商品原价合计）、`header_discount_amount`（整单优惠合计）、`header_surcharge_amount`（附加费，建议明确不等于运费或新增 `shipping_amount` 字段待销售域确认）、`net_amount`（商品净额）、`tax_amount`、`total_amount`（应付合计 = 净额 + 运费 + 税 - 优惠口径需与财务确认含税价模式）。
- 订单行：`unit_price`（成交价快照）、`quantity`、`discount_amount`（行折扣合计）、`tax_amount`。
- `sales_order_discount`：逐条优惠归因与分摊；支付行/退款行由 L1 支付域或订单支付投影承担，不在 B2C 重复。
- **含税/不含税口径**：国内 B2C 标价通常含税（价税合一），平台现有税率/税分类需在结算时拆税或按含税价开票；这是 B2C 结算规则必须冻结的一项（见 §7 Q8）。
- **尾差**：所有分摊按行顺序计算，尾差入最后一行（与零售 R4 R-51 同一纪律）；折扣/券/积分/运费分摊都适用。

## 5. 关键建模决策（建议 D-E1…D-E12，待评审冻结）

| # | 决策 | 理由 | 不选的代价 |
|---|---|---|---|
| D-E1 | **订单唯一真源 = `sales_orders`（`channel='ecommerce'`）**；不建电商订单表 | 平台已有渠道字段 + 外部单号幂等键（v471），OMS/退货/财务都围绕它 | 双订单账、退货无法引用原单、报表对不上 |
| D-E2 | **渠道订单幂等键沿用 `(tenant_id, order_source, source_order_no)`**；外部回调进收件箱去重 | 平台唯一索引已存在；平台推送会重试/乱序 | 重复下单/重复发货 |
| D-E3 | **价格/促销服务端单点求值 + 下单快照（成交价 + 规则版本 + 分摊）** | 头部一致；防止前端改价/活动变更影响历史单 | 历史订单无法解释、退款金额算错 |
| D-E4 | **购物车不占库存；提交订单才预占；超时释放** | 购物车可长期存在，预占会占死库存；头部的 checkout TTL 同理 | 库存被大量购物车占用；或下单超卖 |
| D-E5 | **金额分解统一 + 折扣归因明细（`sales_order_discount`）+ 尾差末行** | 促销/券/分摊/退款需要可解释；财务对账依赖 | 用金额差凑折扣，无法审计/退款分摊 |
| D-E6 | **支付只登记/编排，退款与清结算归 L1 财务域** | 不自建资金通道/合规；零售 R-1 同一缺口，需联合 | 资金双账、合规风险、每家渠道重写 |
| D-E7 | **库存与履约复用平台 OMS/库存域**；B2C 不建可售量/寻源 | Salesforce/Shopify 用统一库存+OMS；零售 D-R15 同口径 | 两本库存、超卖、履约分裂 |
| D-E8 | **会员独立子域；订单只存 `member_ref`；积分/储值走流水账** | B2B CRM/客户账户不可混用；财务负债需流水 | 会员与 B2B 客户混表、余额不可审计 |
| D-E9 | **渠道货品是主数据镜像**；渠道标题/图片/价格/发布状态在 `channel_listing` | 主数据单一真源；渠道差异不应污染 items | 第二套 SKU/库存、主数据被渠道反向覆盖 |
| D-E10 | **收件人 PII 脱敏 + 权限 revealable + 审计；订单落地址快照** | 国内隐私号/平台密文与个保法要求；平台已有 PII 适配 spec | 明文泄露、跨权限越权 |
| D-E11 | **促销引擎只有一套**：扩展 `promotions*` 承载渠道/券/订单级；不建 `ecommerce_promotions` | 头部是规则引擎 + 适用范围，不是按渠道复制引擎；避免零售/B2C 同商品不同价冲突 | 两套促销互相打架、重复建设 |
| D-E12 | **售后执行复用销售退货链 + OMS 退货/库存；B2C 只做外部售后镜像/入口** | 退货涉及库存/退款/财务一条链，不能复制 | 两套退货状态与库存冲正 |

## 6. 分期建议（以「最小闭环」切，不按菜单切）

| 期次 | 范围 | 交付（对象/能力） | 硬验收（建议） |
|---|---|---|---|
| E0 前置裁决 | 边界/支付/会员/促销归属/销售订单扩展/前端 | 评审文档 + D-E1…D-E12 冻结 + 接口契约 | 所有 Q1–Q10 有裁决；L1 支付联合契约确认 |
| E1 自营交易最小闭环 | 渠道店铺（自营 web/小程序）+ 渠道货品 + 购物车/结算 + 基础价格/促销（复用）+ 下单到 sales_order + 支付适配（或 stub）+ 库存预占 + OMS 履约入口 | `channel_shop`、`channel_shop_location`、`channel_listing`、`shopping_cart(_line)`、`checkout_session`、`channel_order_ext`、支付最小三表/适配；`sales_order_discount`（基础）；Storefront API | 游客/会员从加购到支付成功走通；服务端算价+快照可解释；重复提交幂等；超时释放库存；取消回补券；审计/权限/数据范围通过；E2E 用例 |
| E2 营销与会员核心 | 券模板/券码、订单级促销分摊、会员账户/身份/等级/积分流水/地址/同意；评价/收藏可选 | `coupon_template`、`coupon_code`、`sales_order_discount`（完整）、`member_account`、`member_identity`、`member_tier`、`member_growth_ledger` | 领券/用券/退券全链路；限领/并发不超发；会员等级与权益在算价生效；隐私同意与地址脱敏可验证 |
| E3 第三方平台接入 | 渠道店铺授权、订单/售后同步、商品映射、发货回传/电子面单、异常任务 | `channel_inbound_event`、`channel_order_ext`（平台字段）、`channel_after_sale`、平台适配 SPI（订单/物流/售后/商品/库存）；复用集成连接/投递/任务 | 至少 1 个平台（按业务选择）订单拉取/推送幂等、地址脱敏、发货回传、售后同步、异常可重试；对账样例通过 |
| E4 售后/财务协同与进阶 | L1 退款执行/对账、平台账单、储值、发票适配、闪购配额/限购、多币种/跨境（按需） | `channel_settlement_bill(_line)`、`stored_value_*`、促销配额、发票/退款适配 | 退款失败/重试可见；账单与订单/支付对账差异有任务；储值账实一致 |
| E5 私域与体验扩展（可选） | 装修/CMS、评价问答、客服 IM、搜索推荐、直播/分销、AI Agent 入口 | 外部接入或独立项目 | 按业务单独验收，不阻塞 E1–E4 |

**推荐顺序**：E0 → E1（自营最小闭环，先把订单/支付/库存/履约/促销快照跑通）→ E2（券+会员）或 E3（平台接入）按业务优先级并行评估；E4 与财务域绑定；E8/E5 一律不阻塞主线。

## 7. 待裁决问题（转 spec 前必须回答）

| # | 问题 | 建议默认 | 影响 |
|---|---|---|---|
| Q1 | 自研商城前端（装修/页搭建/主题）做不做？ | **不做**，只做商务中台 + Storefront API；前端由外部/独立项目 | 决定 E1 验收是 API 契约还是前端页面；决定是否新增前端工作量 |
| Q2 | 支付/清结算：等 L1 还是先适配？首批支付渠道（微信小程序支付/支付宝/H5/银联/跨境外卡/PayPal/Stripe）？ | 先建最小支付适配（意图/尝试/回调），由财务域统一支付与退款；首批随自营前端选 1–2 个 | 决定支付三表归属、退款/对账责任边界 |
| Q3 | 会员/储值归属：B2C 内建还是外接 CRM？一期做积分/等级/储值到什么程度？ | **内建会员核心（账户/身份/等级/积分/地址/同意）**；储值/SCRM/营销自动化二期或外接 | 决定 E2 对象、财务负债与合规 |
| Q4 | 渠道优先级：先自营商城还是先接第三方平台？首批平台选哪家（微信小店/淘宝天猫/京东/抖音/拼多多/小红书）？ | 先自营最小闭环（可控），再按销量/渠道选 1 个第三方 | 决定 E1/E3 顺序与适配器投入 |
| Q5 | 促销引擎是否抽为平台共用（零售 + B2C 同一套）？一期玩法：满减/折扣/券/包邮/买赠/会员价/限购/叠加规则？ | **共用**；一期支持满减/折扣/券/会员价/运费规则；叠加与分摊先做「单活动排他 + 券可叠」的明确规则 | 影响零售 R3 表结构与促销求值接口、订单折扣明细 |
| Q6 | 商品主数据：渠道类目/属性/图片/内容是否需要在平台内维护？`item_listings` 是否扩渠道？ | `items` 主数据只补必要渠道映射；渠道内容/图片/类目映射放 `channel_listing` 或对接 PIM；不扩 `item_listings` 语义 | 决定商品域改动与 PIM 边界 |
| Q7 | 履约：是否支持全渠道发货/门店发货/BOPIS/即时配送？ | 复用 OMS/retail 自提能力，B2C 只传履约指令与回传状态；策略按配置 | 决定库存预占/寻源/门店协同范围 |
| Q8 | 含税/发票：标价含税还是不含税？电子发票由谁开（财务/第三方）？ | 国内 C 端默认含税价；发票归发票域，B2C 存抬头快照与状态引用 | 决定订单金额/税拆分与开票接口 |
| Q9 | 第三方平台接入方式：自研适配器 vs 第三方集成服务（奇门/聚水潭/旺店通等）？ | 平台内建适配 SPI + 首批自研（或复用集成模块），不整体依赖第三方 SaaS | 决定 E3 工程量与数据归属 |
| Q10 | 内容/评价/客服/搜索推荐/直播分销是否一期需要？ | 不做，留接口/事件钩子 | 防止范围膨胀 |

## 8. 明确不做（连同理由）

| 不做 | 理由 |
|---|---|
| 自研商城装修/页面搭建/主题市场 | 属前端体验工程，与商务中台解耦；Shopify/有赞把它做成独立产品线，我们应提供 API |
| 支付通道/资金清结算/跨境结汇 | 持牌与合规边界，归支付/财务域（零售 D-R6 / R-1 同）；B2C 只登记与编排 |
| 推荐/搜索排序算法、广告投放、CDP/SCRM | 需数据与算法团队，外接或二期；基础商品检索先复用平台查询能力 |
| 客服 IM/工单坐席系统 | 复用平台 `case` / 外部客服；B2C 只关联订单与售后 |
| 自建物流/TMS/末端派送 | 复用 `carrier/shipment/freight_order` 与第三方物流；只做电子面单/轨迹适配 |
| 自建第二套商品/SKU/库存/订单/履约/审批/任务/审计 | 违反 SSOT；头部也强调统一库存、订单与记录 |
| 直播/短视频/社区团购/分销员结算等重营销玩法 | 运营玩法变化快，应由营销域/外部 SaaS；一期只留券与活动扩展点 |
| 多币种/跨境税务/海外仓 | 按需单独立项；默认单币种 + 国内税制，避免过早复杂化 |
| 自研全平台开放平台 SDK 全覆盖 | 先做优先级平台适配器 + 统一 SPI，长尾由第三方集成承接 |

## 9. 风险与落地注意

1. **支付/退款是最大外部依赖**：没有 L1 支付域，B2C 只能做假闭环或自建临时账；建议 E0 就把「支付意图/退款/对账」契约与财务域签字，B2C 表只做适配与登记，避免重蹈零售 R-1 的双账风险。
2. **促销表跨域**：`promotions` 当前带 retail 域语义（门店 scope/审批动作前缀），B2C 复用时需要确认域/权限/审批流归属；建议抽为平台级「定价促销」能力或明确共用边界，配额/并发/叠加规则要在写入订单快照前冻结，否则历史订单不可重算。
3. **订单金额与税口径**：`sales_orders` 现有 `header_surcharge_amount` 不等同运费，含税价拆分与退款分摊必须和财务统一；不要用「差异塞附加费」的方式绕过。
4. **外部平台合规与时效**：微信小程序发货信息管理（支付资金冻结、发货信息上传与结算事件）、平台售后时效/仲裁、地址隐私号与解密、电子面单、发票上传等都是硬门槛，接入前需平台资质与沙箱验证；平台回调不可靠，必须有重试、幂等、死信与人工任务。
5. **并发与库存**：大促/秒杀需要活动配额/限购与库存预占的原子控制；购物车不占库存，提交订单的预占/释放要有超时扫描与告警，避免「下单未支付长期占用」或超卖。
6. **会员/储值合规**：储值属预收款/负债，需财务口径与退款/失效规则；积分有效期、撤回、跨店结算规则要提前定义；PII 同意、注销、导出删除（参照 GDPR/个保法）从 E2 起纳入。
7. **不要过早做重前端/重营销**：先跑通「商品→购物车→结算→支付→订单→履约→售后→对账」账实一致，再扩展内容与运营玩法；否则复杂度会拖垮主线。

## 10. 下一步建议

1. 先评审本稿 §7 Q1–Q10（尤其 Q1 前端边界、Q2 支付 L1、Q3 会员归属、Q5 促销共用），冻结 D-E1…D-E12。
2. 基于裁决输出 `spec-b2c-ecommerce-module-scope-2026-12-15.md`：字段级对象契约、状态机、领域事件、Storefront API 与渠道适配 SPI 契约、权限/审计/PII 矩阵、E1 任务卡与迁移编号。
3. E1 开工前做两件联合设计：与财务域确认 L1 支付/退款/对账最小接口；与销售域确认订单金额字段（运费/折扣明细/含税口径）与 `sales_order_discount` 归属。
4. 选 1 个自营前端形态（H5 或微信小程序）作为 E1 验收前端；平台侧只提供 API 与测试桩，不绑定具体前端框架。

## 11. 场景收窄：全部在第三方电商平台售卖（v0.2）

> 前提：**不自营商城/小程序，所有交易发生在淘宝天猫、京东、抖音、拼多多、微信小店、小红书、快手、得物等第三方平台**。消费者身份、购物车、结算、支付、平台优惠券/活动、内容与客服都由平台承载；商家侧只做「多平台店铺经营中台 / 电商 ERP 接入层」。
> 与 OMS 大 spec 的关系：`spec-oms-supply-chain-unified-architecture-2026-12-06.md` 已研究 B2C 场景 G1–G10、中国电商 OMS（聚水潭/旺店通）、T23–T30 与平台履约对照；本节不重复其订单/履约模型，只研究**平台接入层的产品形态、对象缺口、分期与裁决**。

### 11.1 切口变化（相对 v0.1 砍掉什么、留下什么）

| v0.1 通用 B2C 能力 | 全部平台售卖时 | 说明 |
|---|---|---|
| 店铺装修/CMS/页面搭建 | **砍掉** | 平台承载 |
| 购物车/结算/前台 API | **砍掉** | 平台承载；不需要 `shopping_cart` / `checkout_session` |
| 在线支付网关/支付意图/回调 | **砍掉** | 平台收款并结算给商家；只做平台账单/结算与退款状态同步（退款动作调平台 API） |
| 平台优惠券/会员/积分/储值 | **砍掉（默认）** | 平台拥有买家与平台营销；如做私域会员另立 CRM 项目 |
| 渠道店铺与授权 | **保留并强化** | 多平台多店铺 OAuth/服务商授权、token 续期、店铺-仓库/退货地址映射 |
| 渠道订单接入 | **保留并升级为核心** | 平台订单拉取/推送、原始单 staging、幂等、地址解密/隐私号、状态映射 |
| 渠道货品映射/库存同步 | **保留并强化** | 平台 SKU ↔ 内部 item/SKU 映射、渠道价格/库存同步、缓冲/阈值下架/防超卖 |
| 审单/拆合单/路由/拦截 | **新增为一等公民** | 头部电商 ERP 的核心竞争力（规则引擎 + 异常队列 + 批量处理） |
| 履约/仓储/电子面单 | **复用 OMS 并扩展平台面单/发货回传/轨迹** | 平台面单取号、快递优选/停发区域、发货回传、超时/虚假发货预警 |
| 售后（退货/换货/补发/退款） | **保留并升级** | 平台售后单聚合 + 策略引擎 + 内部退货/换货/入库/退款闭环 + 平台仲裁时效 |
| 业财对账/利润 | **新增为一等公民** | 平台账单/佣金/推广/补贴/退款/达人佣金 → 订单/SKU 利润与财务凭证 |
| 商品刊登/内容/评价/客服 | **默认砍掉/外部** | 国内平台商品上架在平台后台；ERP 多数只做映射/库存价格同步（跨境 ERP 才常做刊登） |

**一句话结论**：全部在平台售卖时，B2C 模块 ≈「多平台订单中台（接入 + 规则 + 库存同步 + 履约/售后协同 + 业财对账）」，新建表从 v0.1 的 15–18 张收缩到 **6–9 张核心表**，其余复用 `sales_orders` / OMS / 库存 / 退货 / 财务 / 集成 / tasks。

### 11.2 头部产品研究（平台电商经营中台 / 电商 ERP / 多渠道 OMS）

#### A. 国内电商 ERP / 订单中台（最贴近「全平台售卖」场景）

| 产品 | 定位与产品矩阵 | 关键能力（对本模块有直接借鉴） |
|---|---|---|
| **聚水潭** | SaaS ERP + 分销版 + 胜途跨境 + 聚货通 + 聚胜算 + **聚工单（售后工单）** + 聚财快/聚核账（财务/合规） | 对接 400+ 电商平台；**多平台订单统一汇聚**、集中审核、合并/拆分、打快递单、一键发货；多平台多店铺库存同步防超卖、库存盘点/调拨/虚拟库存/仓位/PDA 无纸化；分销全链路；财务自动化核算、利润/对账；开放平台提供订单查询/取消/拆分、库存查询/盘点/虚拟库存、售后/异常单/标签接口。订单状态即分层：待付款/待审核/待财审/被合并/被拆分/异常/等外仓/已发货/取消 |
| **旺店通（慧策）** | 电商 ERP（订单 + WMS + 售后 + 物流 + 财务） | 多平台/多店铺订单自动抓取、**智能审核 + 异常订单拦截**、**自动拆分/合并**（同买家短时多单合并、多仓拆单、预售现货拆分）、批量打单/电子面单、日峰值 300 万单；库存多仓/货位/SKU、在库/在途/占用/可售统一、预警/补货/批次效期/SN/盘点；售后覆盖退货/换货/退款并与订单流程打通；物流轨迹批量查询与异常预警；开放平台含「原始订单 / 原始退款单 / 退货入库单 / 换货 / 物流同步回写」接口 |
| **万里牛（湖畔网络）** | 国内 + 跨境电商 ERP（九大模块） | 200+/300+ 平台（淘宝天猫/京东/抖店/拼多多/小红书/微盟/得物等）；订单中枢：零漏单同步、超百种自动订单策略、自动审单/拆合单/异常拦截/赠品匹配/**停发区域自动打标**/快递智能优选；库存四类（实际/可用/在途/虚拟）；WMS/PDA/波次；售后工单；采购协同；分销；商品刊登；业财一体与多店铺自动对账（佣金/推广/手续费/坑位费/退款），订单/SKU 利润；跨境全托管/半托管 |
| **管易云 / 吉客云** | 电商 ERP（金蝶/吉客云生态） | 八大板块：OMS/WMS/SRM/DRM/FMS/CRM/BI/OA；对接 815 家国内 & 跨境平台；**在途/在库/占用三类库存统一池**（订单占用、发货转在途/释放、退货入库回补）；自动对账（平台回款/佣金/推广费/退款/达人佣金）差异标红；2026-12 售后 V2.59：三方委外仓退换补发收货后自动创建物流单、退款自动拦截物流策略支持发起线下拦截 |
| **快麦 ERP** | 大卖家电商一体化 | 全渠道订单中枢 + 智能审单中枢（自动拆合单、赠品搭赠、70% 订单自动秒审、峰值 2 万单/分钟）+ 智慧物流调度（多仓多快递按成本时效路由、备注特殊需求解析、订单变更实时重配）+ 仓储智能中枢（共享/独享/虚拟仓） |
| **跨境电商 ERP**（领星 / 妙手 / 马帮 / 万里牛跨境） | 跨境多平台/多仓 | 多平台订单汇入同一工作台（拆合单/改地址/批量审核/合单打单扣库存）；安全库存/可售/在途/海外仓/国内仓统一视图；**订单级/SKU 级利润**（佣金、FBA/头程尾程、广告、退款逐单摊销）；全托管/半托管、海外仓/3PL、物流比价；领星/妙手/马帮均为跨境多平台代表 |

#### B. 海外多渠道 OMS / 平台连接器

| 产品 | 关键能力 | 借鉴点 |
|---|---|---|
| **Linnworks** | 600+ 销售渠道、70+ 承运商双向集成；**中心库存单一记录**，每笔销售立即扣减并向所有渠道推送；**渠道库存缓冲（stock buffers）、阈值自动下架（listing suppression）、低库存告警**；订单拆仓三种模式（Never split / First fit / Split last）、规则引擎与 AI 自动化 | 防超卖三板斧（缓冲 / 阈值下架 / 告警）+ 拆单模式可配置；规则引擎覆盖库存/订单/发货/售后 |
| **ChannelAdvisor（Rithum）** | 聚合 marketplace / 店铺 / 代发订单到统一视图，打标/导出/跟踪；商品刊登、库存、价格优化、广告、履约；RithumIQ AI 自动化 | 多渠道订单统一工作台 + 刊登/库存/广告一体；订单履约与营销同台 |
| **Shopify Marketplace Connect / M2E** | Shopify 与 Amazon/eBay/Walmart/Target Plus/Etsy 等同步 listing/订单/库存；M2E 扩展 TikTok Shop/Shein/Temu | 平台连接器产品化；即使不自营前端，也可把平台订单汇入统一后台 |
| **Salesforce Order Management + B2C Commerce** | B2C Commerce 把订单（New/Open，可延迟以做 fraud check）发到 OMS，按频率/批量同步并每 5 分钟轮询；OMS 负责路由、履约、售后；OCI 统一库存 | 平台订单 → 中台/OMS 异步批量 + 轮询补偿；风控挂起后再进履约；统一库存 |
| **Acumatica / NetSuite 的 Shopify 连接器** | 平台订单/退货/退款/换货同步到 ERP 财务，退货退款进入应收/财务系统 | 平台售后与财务对账打通；退货退款是财务事实而非仅状态 |

#### C. 平台侧官方接入标准（我们作为「被对接方」的硬约束）

| 平台 | 接入方式与关键约束（2026） |
|---|---|
| **淘宝/天猫** | 淘宝开放平台 OAuth；订单获取支持轮询/增量与 **RDS 订单数据推送（需聚石塔托管/云 RDS，部分订单接口仅云上可调）**；**奇门标准接口**对接 WMS/ERP/3PL（派单/接单/拒单/发货/退款实时通知）；菜鸟电子面单；平台消息订阅、令牌定期刷新、限流 |
| **京东** | 京东开放平台（宙斯/沧海标准接口 + 数据推送）；不同业务线接口权限不同；无界电子面单；订单/库存/物流/售后单；物流同步与回写 |
| **抖音电商（抖店）** | 抖店开放平台 OAuth，服务商需平台认证资质；订单列表/详情/审核/合单校验/取消/改地址/备注、售后列表/处理、物流发货（含一单多包）、字节电子面单取号、账单、发票、地址加解密/脱敏、风控上报、会员/店铺装修等大量 API |
| **拼多多** | 开放平台 OAuth；ERP 订单列表/售后列表/出库单列表等对接接口；多多电子面单；地址隐私/解密；平台消息推送/轮询 |
| **微信小店 / 小程序** | 微信小店交易/发货/电子面单/运费模板；**小程序发货信息管理服务**：支付后资金冻结，发货后上传发货信息、确认收货后结算；48h 未发货提醒、结算事件消息；发货时效为平台运营规范硬约束 |
| **小红书/快手/得物等** | 各自开放平台/服务商体系、订单/售后/物流/面单/账单接口；接入模式与上述类似，按优先级逐个适配 |

### 11.3 头部产品的 10 条共性结论（全部平台售卖场景）

| # | 结论 | 证据/代表 | 对我们的含义 |
|---|---|---|---|
| C1 | **核心是「订单收口 + 规则引擎 + 库存共享 + 履约售后 + 对账」，不是前端** | 聚水潭/旺店通/万里牛/吉客云/快麦；Linnworks/ChannelAdvisor | v0.2 砍掉前端/购物车/支付/平台营销，聚焦中台与接入 |
| C2 | **原始平台订单与内部销售订单分层**：平台状态 ≠ 内部状态 | 聚水潭订单状态含 WaitPay/WaitConfirm/Question/Merged/Split/Sent/Cancelled；旺店通 API 有「原始订单 / 原始退款单 / 退货入库单」 | 新增 `channel_order_raw` staging + 状态映射配置；数量账只在 `sales_orders` |
| C3 | **审单/拆合单/拦截是规则引擎，不是硬编码** | 旺店通智能审核+异常拦截+自动拆合；万里牛超百种订单策略/近 20 种审单维度；快麦 70% 自动秒审、2 万单/分钟；Linnworks 拆单三模式 | 新增 `order_processing_rule`（规则类型/优先级/条件/动作/生效窗口），结果落 OMS 履约行/holds/tasks |
| C4 | **共享库存池 + 多口径 + 渠道缓冲/阈值下架是防超卖生命线** | 吉客云在途/在库/占用池；万里牛实际/可用/在途/虚拟；Linnworks buffers/suppression/低库存告警；OMS G5 `inventory_quota_ledger` | 复用库存域 + OMS 配额/可用量；新增渠道库存同步策略（buffer/阈值/虚拟/分仓），不建第二本库存 |
| C5 | **拆合单落在履约行/包裹层，不改销售订单行** | OMS spec §2.7.13 合单=订单↔包裹 M:N；§2.7.14 G1 组合品展开在订单行父子；旺店通/聚水潭状态含 Merged/Split | 拆合单输出 `fulfillment_orders/lines` + 血缘，不建「合并订单」新单 |
| C6 | **售后是一等公民且与实物/资金闭环** | 聚水潭聚工单；旺店通退货换货退款打通；吉客云 2026-12 委外仓退换补发自动建物流单、退款自动拦截物流；万里牛售后工单；Shopify/Acumatica 退货退款进财务 | `channel_after_sale` 镜像 + 策略 + 复用销售退货/换货/入库/退款；平台时效/仲裁进 tasks |
| C7 | **电子面单/快递路由/物流异常与平台合规绑定** | 菜鸟/无界/多多/字节/微信小店面单；万里牛停发区域打标+快递优选降级；微信 48h 发货与资金冻结 | 复用 `carrier/shipment/handling_unit`；新增面单/发货回传适配与停发区域/快递优选规则；超时告警 |
| C8 | **业财对账是电商 ERP 差异化能力** | 聚水潭聚财快/聚核账、吉客云 FMS 自动对账、万里牛业财一体、领星按订单/SKU 利润；用友/畅捷通预设平台结算 API + 支付网关自动凭证 | 平台账单/佣金/推广/坑位/运费险/达人佣金/退款 → 订单/SKU 利润 + 对账差异 tasks；与财务域协同，不自己造资金账 |
| C9 | **平台接入是重集成工程，受平台合规/架构约束** | 淘宝 RDS 推送需聚石塔；奇门标准；抖店服务商认证；OAuth 限流/token 刷新；地址加密/隐私号 | 统一渠道适配 SPI + 收件箱/重试/死信/对账校准；先做 1 个平台验证，再复制 |
| C10 | **规模与稳定性是准入线** | 旺店通日峰值 300w 单、快麦 2 万单/分钟、金蝶星辰 3.78w 单/秒下载、妙手 99.95% SLA；Linnworks 库存同步 <10 分钟 | 异步队列 + 批量分页/增量 + 幂等 + 重试/死信 + 指标（漏单/重复/延迟/自动审单率）；不做同步逐单串行 |


### 11.4 平台模式下的模块边界与对象清单（收缩版）

**边界**：只做「平台店铺经营中台 + 平台适配 SPI + 平台售后/对账协同」。消费者体验、支付、平台营销、会员、内容全部归平台；仓储/采购/库存作业复用平台既有域；订单履约复用 OMS（含 G1–G10、T23–T30 能力规划）；财务总账/应收归财务域。

**新增对象（核心 6–9 张）**

| # | 对象 | 新建/复用 | 关键字段/职责 | 期次 |
|---|---|---|---|---|
| 1 | `channel_shop` | 新建 | 渠道编码（taobao/tmall/jd/douyin/pdd/wechat_shop/xhs/kuaishou/dewu…）、店铺名、`external_shop_id`、授权类型（自研/服务商）、`connection_id`（复用集成连接）、token 过期/刷新状态、默认仓库/退货地址、面单账号引用、结算账户引用、状态、配置 JSON | P0 |
| 2 | `channel_inbound_event` | 新建（薄） | 平台推送/回调收件箱：`shop_id`、`event_type`、`external_event_id`、`payload_hash`、原始 payload、处理状态/重试/错误/时间；唯一 `(shop_id, external_event_id)`；乱序/重放安全 | P0 |
| 3 | `channel_order_raw` | 新建（平台原始单 staging） | 平台原始订单/退款单落档：`shop_id`、平台单号、平台状态/原始状态、原始报文、解析状态（received/parsed/mapped/rejected/ignored）、关联 `sales_order_id`、报错、重试次数、拉取批次/时间；**只作证据与队列，不作数量账**；唯一 `(shop_id, external_order_no)`（退款单另表/另类型键） | P0 |
| 4 | `channel_order_ext` | 新建（1:1 挂 `sales_orders`） | 渠道扩展：`sales_order_id` 唯一、`shop_id`、`external_order_no`、外部状态/原始状态、买家标识/昵称、买家留言/备注/旗帜、承诺发货时间、平台优惠/佣金/费用摘要、发票信息、地址密文/隐私号引用、原始报文引用 | P0 |
| 5 | `channel_listing` | 新建（渠道货品映射与同步配置） | 平台 SKU ↔ 内部 item/SKU 映射：`shop_id`、`item_id`、`uom_id`、`external_spu_id`、`external_sku_id`、平台标题/价格镜像、`price_sync_policy`、`stock_sync_policy`、`safety_stock_buffer`、`off_shelf_threshold`、`virtual_stock_qty`、映射/同步状态、错误；唯一 `(shop_id, item_id)` | P0（映射）/ P1（同步策略） |
| 6 | `order_processing_rule` | 新建（规则配置） | 统一规则表：`rule_type`（audit/intercept/split/merge/warehouse_route/courier_prefer/gift/after_sale_auto）、作用域（tenant/shop/channel）、优先级、条件 JSON（收货区域/停发/金额/商品/买家/备注/预售/库存/风险/时效）、动作 JSON（转异常/挂起/拆仓/合单/指定仓/赠品/自动同意/路由退货地址）、生效窗口、状态、命中日志引用；只做配置，不开新事实账 | P1 |
| 7 | `channel_after_sale` | 新建 | 平台售后镜像：`shop_id`、`external_after_sale_no`（唯一）、`channel_order_ext`/`sales_order_id`、售后类型（refund_only/return_refund/exchange/reship）、平台状态、原因、申请金额/实退、商品行映射、平台时限/仲裁状态、内部退货/换货单引用、退款/物流拦截状态 | P2 |
| 8 | `delivery_restriction` | 新建（可选，或规则条件+配置） | 停发区域/临时停发：地区码（省/市/区/邮编）、承运商/服务、生效窗口、原因、状态；供审单/快递优选/平台同步判断 | P1 |
| 9 | `channel_settlement_bill` / `channel_settlement_line` | 新建（财务联合） | 平台账单/结算单导入：账单批次、店铺、账期、订单/退款/佣金/推广/坑位/运费险/达人佣金/补贴/技术服务费明细、对账状态、差异原因、关联订单/退货；差异生成 `tasks` | P2（与财务域联合） |

**复用（不新建）**：`sales_orders`（`channel='ecommerce'`、`order_source=平台`、`source_order_no=平台单号`）、`sales_order_lines`、`document_category=return/exchange`、`reference_line_id`、`refund_mode`、`replacement_of_order_id`；`fulfillment_orders/lines`、`sales_order_schedules`、`deliveries`、`handling_units`、`shipments`、`carrier`、`freight_order`、`change_requests`（改址/拦截）、`holds`（风控/异常挂起 G3）、`delivery_slots`、`inventory_allocation_rules` + `inventory_quota_ledger`（G5）；库存/仓储/采购/商品主数据/集成连接/任务/审批/审计/PII 全部复用平台既有对象。

**不改/不建**：不建购物车/结算/支付意图/会员/券（v0.1 的 #5/#6/#8–#10/#17–#21 在平台模式下移出本期）；不建第二套订单/库存/履约/退货/审批/审计；平台商品刊登/内容/评价/客服默认不做（跨境刊登另议）。

### 11.5 平台模式分期建议

| 期次 | 范围 | 关键交付 | 硬验收（建议） |
|---|---|---|---|
| **P0 接入底座（单平台纵向打通）** | 渠道店铺授权 + 原始单收件/落档 + 商品 SKU 映射 + 订单同步转 `sales_orders` + 地址 PII 解密/脱敏 + 错误/重试任务 | `channel_shop`、`channel_inbound_event`、`channel_order_raw`、`channel_order_ext`、`channel_listing`（映射）、平台适配 SPI 骨架（1 个平台） | 不丢单/不重单（幂等）；重放/乱序/重复推送安全；状态映射可配置；映射缺失/解密失败转异常任务；敏感操作审计 |
| **P1 审单/库存同步/履约协同** | 审单/拦截/拆合单/赠品/路由规则 + 库存同步策略（共享池/缓冲/阈值下架/配额/虚拟）+ 电子面单取号打印 + 发货回传 + 停发区域 + 快递优选 + 物流轨迹/超时预警 | `order_processing_rule`、`delivery_restriction`、库存同步策略扩展；复用 OMS 履约行/包裹/holds/change_requests | 自动审单率指标；拆合单不产生新销售订单且有血缘；超卖演练通过（并发扣减/释放）；面单/发货回传幂等；48h/超时预警 |
| **P2 售后闭环与业财对账** | 平台售后池 + 自动售后策略 + 退货地址路由/退货入库/验收/换货补发/退款拦截 + 平台账单导入与对账差异 + 订单/SKU 利润（成本/佣金/推广/退款摊销） | `channel_after_sale`、`channel_settlement_bill/line`；复用 `sales_orders(return/exchange)`、退货入库、财务/成本 | 仅退款/退货退款/换货/补发全链路；平台时限/仲裁可追踪；对账差异有任务闭环；利润口径经财务确认 |
| **P3 扩展（按业务选择）** | 多平台复制（每加一个平台仅增适配器与规则配置）、多仓/门店发货/3PL/云仓/奇门、跨境全托管/半托管、多币种税、会员/私域/客服/评价 | 平台适配器包、奇门连接器、跨境适配 | 新平台接入不影响既有平台；SLA/峰值指标达标 |

**推荐顺序**：P0 只选 **1 个主销平台** 纵向打通（订单→`sales_orders`→OMS 履约→发货回传→售后同步→账单对账完整闭环），验证适配 SPI 与规则模型后再横向复制 P1/P2；避免一开始铺 6 个平台但每个都半成品。

### 11.6 平台模式关键决策（D-E13…D-E20，建议冻结）

| # | 决策 | 理由 |
|---|---|---|
| **D-E13** | 平台原始单落 `channel_order_raw`（staging/证据），**数量账/履约账只在 `sales_orders`**；原始单可重放映射但不直接驱动库存/财务 | 回应 OMS 开放问题 #1；头部（聚水潭/旺店通）均区分原始单与系统单；便于平台报文变化/重映射/审计 |
| **D-E14** | **平台状态与内部状态分离**，映射配置化；未知状态不得猜测写入，进异常队列/`tasks` | OMS spec §2.8 反模式「平台状态当内部状态」；平台状态新增/变更不破坏内部状态机 |
| **D-E15** | 平台模式**不做购物车/结算/支付网关/平台会员/平台券**；收款由平台完成，内部只做账单/结算/退款状态与财务对账 | 支付/资金在平台侧；避免与平台双账；B2C 模块体量骤降 |
| **D-E16** | **审单/拦截/拆合单/赠品/路由/售后策略统一进 `order_processing_rule`**，禁止散落 if-else；命中日志可审计；规则变更走审批/审计 | 头部竞品核心能力是规则引擎；可解释、可回放、可复制到新平台 |
| **D-E17** | 防超卖靠**共享库存池 + 渠道同步策略（缓冲/阈值下架/配额/虚拟/分仓）+ 预留 TTL**；渠道库存同步不是第二本账 | 头部一致（吉客云/万里牛/Linnworks）；OMS G5 配额账本已有设计 |
| **D-E18** | 拆合单落**履约行/包裹层**并保留血缘，不建「合并订单」新销售订单 | 延续 OMS §2.7.13（订单↔包裹 M:N）与 §2.7.14（拆行不改订单行） |
| **D-E19** | 售后池 `channel_after_sale` 只镜像平台；执行走销售退货/换货 + 退货入库 + 退款/拦截 + 库存回补；平台时效/仲裁进 tasks | 头部售后与实物/资金闭环；避免第二套退货执行状态 |
| **D-E20** | **对账是一等公民**：平台账单/佣金/推广/坑位/运费险/达人佣金/补贴/退款按订单/SKU 匹配，差异进 tasks，利润口径财务确认 | 头部差异化（聚水潭聚财快/吉客云 FMS/万里牛业财/领星利润）；我们财务/成本底座可形成优势 |

### 11.7 平台模式待裁决问题（替代 v0.1 Q1–Q10）

| # | 问题 | 建议默认 |
|---|---|---|
| Q1 | 首批平台/店铺：先接哪 1 个平台纵向打通？总店铺数、单量峰值/日？ | 先 1 个主销平台跑通闭环，再复制；写清下载/审单/发货/售后 QPS 峰值 |
| Q2 | 接入资质：自研开放平台应用还是平台服务商 ISV？淘宝订单数据是否接受聚石塔/RDS 推送？云仓/3PL 是否走奇门？ | 自研应用 + 按平台要求托管（淘宝聚石塔）；仓储/3PL 统一奇门标准 |
| Q3 | 库存策略：共享库存池范围（全店共享/分仓/虚拟仓）、渠道缓冲库存、阈值自动下架、配额（大促渠道配额）、超卖容忍度 | 全店共享池 + 默认缓冲 + 阈值下架；配额 P1；不允许有货超卖（预留原子扣减） |
| Q4 | 履约范围：自有仓/多仓/门店发货/3PL/云仓/海外仓；电子面单接入哪些平台/承运商；是否做快递优选/停发区域 | 先自有仓 + 1–2 承运商面单；P1 加多仓路由/快递优选/停发区域；门店/海外按需 |
| Q5 | 售后策略：自动同意仅退款阈值、退货地址路由（就近仓/委外仓）、退款拦截物流（线上/线下）、换货补发、平台仲裁处理人 | 小额自动同意 + 高风险人工；退货地址按区域/库存路由；退款拦截 P2；平台仲裁进 tasks |
| Q6 | 业财对账深度：平台账单字段范围（佣金/推广/坑位/运费险/达人佣金/补贴）、是否要订单/SKU 利润、是否自动生成凭证/对接现有财务 | P2 先订单/SKU 利润 + 对账差异任务；凭证/总账与财务域联合 |
| Q7 | 平台会员/客服/评价/内容：完全不做，还是同步平台评价/客服会话（如抖店飞鸽）？ | 默认完全不做；如有私域需求另立 CRM/SCRM 项目 |
| Q8 | 商品与价格：平台后台维护商品，内部只做 SKU 映射与库存/价格同步？是否需自动刊登？ | 默认只做映射 + 库存/价格同步；刊登仅跨境/特定平台按需 |
| Q9 | 是否包含跨境/全托管/半托管/多币种税？ | 默认国内平台单币种；跨境单独立项 |
| Q10 | 平台订单数据留存与 PII：地址解密/隐私号如何授权、日志脱敏、原始报文保留期限？ | 地址仅解密到履约必要范围 + 审计；原始报文加密/脱敏并设留存期；遵循平台协议与个保法 |

### 11.8 平台模式的风险与反模式

1. **把平台状态当内部状态**：平台状态字段频繁变更/新增，直接映射进内部状态机会导致审单/售后/履约分支失控；必须 D-E14 配置映射 + 未知状态挂起。
2. **原始单与系统单混用**：平台重复推送/改地址/拆合单/退款都会修改平台单；若直接改 `sales_orders` 会把证据与执行事实混在一起；必须 D-E13 分层。
3. **库存同步延迟导致超卖**：平台库存更新有分钟级延迟且大促并发高；仅靠「同步库存」必超卖；必须「预留原子扣减 + 缓冲 + 阈值下架 + 配额」。
4. **同步逐单串行/同步调用平台 API**：大促会雪崩、触发限流；必须异步队列（复用 `task_runs`/集成投递）+ 批量 + 增量 + 退避重试 + 死信告警。
5. **售后只同步状态不闭环实物与资金**：会退错货/重复退/库存不回补；必须 `channel_after_sale` 与内部退货/入库/退款/拦截打通（D-E19）。
6. **规则硬编码**：平台规则/活动/停发/时效一周一变，硬编码会拖死版本；必须规则表 + 生效窗口 + 命中日志（D-E16）。
7. **忽略平台合规与资质**：淘宝订单数据需聚石塔/RDS、抖店服务商认证、微信小程序发货信息与资金冻结、地址解密权限与隐私号；P0 就要核对平台准入清单，否则接入到一半被卡。
8. **对账靠手工**：平台账单/佣金/退款/达人佣金字段多、差异多；不上对账差异任务和利润口径，财务月结无法交付（D-E20）。
9. **一上来全平台铺开**：平台适配差异大，先单平台纵向闭环再复制，避免「每个平台都能拉单但都不能发货/售后/对账」。
10. **范围回潮**：平台模式最容易又想做自营商城/会员/支付；若没有明确业务需求，坚持 v0.2 收缩范围，避免拖垮主线。

### 11.9 下一步（平台模式）

1. 先评审并裁决 §11.7 Q1–Q10 与 §11.6 D-E13…D-E20；确认「全部平台售卖」是否长期定位（还是未来仍会自营）。
2. 在 `spec-b2c-ecommerce-module-scope-2026-12-15.md` 中按 §11.4 输出字段级契约、平台适配 SPI（授权/订单/商品/库存/物流/售后/账单）、状态映射表、规则引擎条件/动作 DSL、P0 单平台任务卡与迁移编号。
3. 与 OMS/库存/售后/财务域对齐三件事：`channel_order_raw → sales_orders` 转换边界（回应 OMS Q1）、`inventory_allocation_rules/quota` 与渠道同步策略的接口、平台账单与财务对账/利润口径。
4. 选定首个平台与首个仓库/承运商组合做 P0 纵向闭环；用真实沙箱/测试店铺验证授权、订单拉取/推送、地址解密、电子面单、发货回传、售后同步、账单下载全链路，再横向复制。

## Sources

- [Shopify Checkout customization (2026)](https://www.shopify.com/enterprise/blog/customize-shopify-checkout)
- [Shopify Apps in checkout (extensions / Functions / Payments)](https://shopify.dev/docs/apps/build/checkout/index)
- [Shopify Editions Fall 2026（渠道商品映射 / 多源集合）](https://www.shopify.com/uk/editions/fall2026)
- [What Is Shopify and How Does It Work](https://www.shopify.com/blog/what-is-shopify)
- [Salesforce B2C Commerce SFRA Feature List](https://developer.salesforce.com/docs/commerce/commerce-api/guide/sfra-feature-list.html)
- [Salesforce Commerce Cloud Innovations (Dreamforce '26)](https://www.salesforce.com/ap/commerce/innovations/)
- [Salesforce Order Management Developer Guide (Spring '26)](https://resources.docs.salesforce.com/260/latest/en-us/sfdc/pdf/order_management_developer_guide_html.pdf)
- [Adobe Commerce Cart Price Rules](https://experienceleague.adobe.com/en/docs/commerce-admin/marketing/promotions/cart-rules/price-rules-cart)
- [Adobe Commerce Coupon Codes](https://experienceleague.adobe.com/en/docs/commerce-admin/marketing/promotions/cart-rules/price-rules-cart-coupon)
- [Adobe Commerce Storefront September 2026 suite](https://commerce-docs.github.io/microsite-commerce-storefront/releases/2026-09/)
- [commercetools Composable Commerce](https://commercetools.com/composable-commerce)
- [BigCommerce Top Ecommerce Trends 2026](https://www.bigcommerce.com/articles/ecommerce/ecommerce-trends/)
- [BigCommerce Product / Composable Commerce](https://www.bigcommerce.com/product/)
- [有赞微商城后台功能目录](https://www.youzan.com/doc/micro-mall/workspace-map)
- [有赞私域商城核心功能](https://www.youzan.com/wenwen/questions/youzan-store-features)
- [有赞 2026 微商城电商基础版功能清单](https://help.youzan.com/displaylist/detail_4_4-2-255977)
- [有赞会员体系/等级权益](https://www.youzan.com/wenwen/questions/wechat-membership-club)
- [有赞会员积分与储值体系](https://www.youzan.com/wenwen/questions/youzan-store-loyalty-points-stored-value)
- [微盟微商城](http://www.weimob.com/marketing/wmwsc)
- [微盟业务体系](http://group.weimob.com.cn/system#4)
- [SHOPLINE 2026 Q2 跨境与 AI 渠道（36Kr）](https://36kr.com/p/3957644118326665)
- [抖店开放平台订单 API 文档](https://op.jinritemai.com/docs/api-docs/15/2918)
- [抖店开放平台电子面单 / 取号](https://op.jinritemai.com/docs/api-docs/16/1339)
- [抖店开放平台物流发货 API](https://op.jinritemai.com/docs/api-docs/16/1631)
- [抖店开放平台售后退款 API](https://op.jinritemai.com/docs/api-docs/17/1295)
- [淘宝开放平台交易订单流程文档](https://developer.alibaba.com/docs/doc.htm?articleId=118848&docType=1&treeId=1)
- [阿里全渠道开放服务商白皮书（奇门派单流程）](https://img.alicdn.com/top/i1/TB1T_PkNXXXXXbHXVXXAeRbFXXX.pdf)
- [拼多多开放平台 ERP 订单/售后/出库接口](https://open.pinduoduo.com/application/document/announcement?id=350)
- [微信小程序发货信息管理服务](https://developers.weixin.qq.com/miniprogram/dev/platform-capabilities/business-capabilities/order-shipping/order-shipping.html)
- [微信交易类小程序运营规范（发货时效）](https://developers.weixin.qq.com/minigame/product/jiaoyilei/yunyingguifan.html)
- [微信小店交易/发货指南](https://developers.weixin.qq.com/doc/store/shop/guide/trade/order.md)
- [Stripe Payments Features（风控 / 争议）](https://stripe.com/payments/features)
- [Adyen Disputes API / Webhooks](https://www.adyen.com/the-latest/manage-twint-disputes-directly-in-adyen)
- [聚水潭官网（SaaS ERP + 产品矩阵）](https://www.jushuitan.com/)
- [聚水潭开放平台文档（订单/库存/售后接口）](https://openweb.jushuitan.com/doc?docId=113)
- [聚水潭开放平台订单状态与接口](https://openweb.jushuitan.com/dev-doc?docType=44&docId=1109)
- [旺店通官网 / 产品能力](https://gwcdn.wangdian.cn/erp/)
- [旺店通：订单自动抓取/智能审核/拆合单](https://m.wangdian.cn/special/69574)
- [旺店通：大促峰值订单处理/自动拆合](https://m.wangdian.cn/special/70977)
- [旺店通：售后退货换货闭环](https://m.wangdian.cn/special/70985/)
- [旺店通开放平台 API（原始订单/退款单/退货入库/换货）](https://open.wangdian.cn/Y/open/apidoc)
- [万里牛：电商ERP 九大模块](https://www.hupun.com/articles/ecommerce-erp-management-modules.html)
- [万里牛：全渠道订单中枢/停发区域/快递优选](https://www.hupun.com/articles/AWI1o3qU.html)
- [万里牛：前沿电商ERP功能（售后/库存四类/业财）](https://www.hupun.com/product/erp/index.html)
- [万里牛：平台接入授权链路（淘宝奇门/京东沧海/抖店）](https://www.hupun.com/articles/ecommerce-erp-tmall-jd-douyin-integration.html)
- [万里牛：电商售后与逆向退换货](https://www.hupun.com/articles/ecommerce-order-after-sales-and-reverse-fulfillment.html)
- [吉客云：电商ERP 八大板块与统一库存池](https://m.jackyun.com/onlineERP.html)
- [吉客云：多渠道库存与业财对账 2026](https://m.jackyun.com/official/knowledgeArticleDetail_4144.html)
- [吉客云：2026-12-06 售后模块升级（退款拦截/委外仓）](https://m.jackyun.com/official/noticeDetail_2629076312560038400.html?topic=1)
- [快麦ERP 产品功能（审单/物流调度/库存中枢）](https://erp.kuaimai.com/products.html)
- [领星ERP（跨境多平台/安全库存/订单级利润）](https://lingxpc.com.cn/)
- [妙手ERP（跨境多平台订单中枢）](https://miaos123.com.cn/)
- [Linnworks 多渠道库存与防超卖](https://www.linnworks.com/solutions/inventory-management/)
- [Linnworks 自动化规则/拆单模式/库存同步](https://www.linnworks.com/blog/what-can-linnworks-automate/)
- [Linnworks Features（600+渠道/70+承运商）](https://www.linnworks.com/features/)
- [ChannelAdvisor（Rithum）订单管理能力](https://content.edgar-online.com/ExternalLink/EDGAR/0001169652-22-000007.html?hash=4fbad3684d0f9d2b695f02a7f16fad74ffb4370296d9310a868ff8e74b6982f8)
- [Shopify 电商集成与 Marketplace Connect 2026](https://www.shopify.com/blog/ecommerce-integration)
- [淘宝开放平台：订单数据推送 RDS 要求](https://developer.alibaba.com/docs/doc.htm?treeId=796&articleId=101587&docType=1)
- [京东数据推送接入指引](https://yd-doc.jdcloud.com/docs/tools/datapush/readme.html)
- [巨量/抖音开放平台订单接口文档](https://op.jinritemai.com/docs/api-docs/15/2918)
- [抖店开放平台电子面单/取号](https://op.jinritemai.com/docs/api-docs/16/1339)
- [抖店开放平台物流发货 API](https://op.jinritemai.com/docs/api-docs/16/1631)
- [抖店开放平台售后退款 API](https://op.jinritemai.com/docs/api-docs/17/1295)
- [拼多多开放平台 ERP 订单/售后/出库接口](https://open.pinduoduo.com/application/document/announcement?id=350)
- [微信小程序发货信息管理服务](https://developers.weixin.qq.com/miniprogram/dev/platform-capabilities/business-capabilities/order-shipping/order-shipping.html)
- [微信小店交易/发货指南](https://developers.weixin.qq.com/doc/store/shop/guide/trade/order.md)


