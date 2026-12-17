# Retail 模块构建分析（域分解 · 对象清单 · 分期）

> 状态：**草案 v0.23（2026-12-15，R5 退货细化与「单一事实源 × 元数据模型」复核见 §12.7.13（D-R80–D-R90；迁移定号 v573）；R6 已提交 `22f569eb`；R2 已提交 `ccaeec17`；R3 已提交 `4549836b`（v566 五表 / 7 枚举 / 3 权限码 / 门店价种子 + 3 服务 + 3 动作 + 3 守卫 + `GET /retail/prices`）；R3.1 已提交 `f288b8e2`（v567 二权限码 + `submit_approval` / `approve` / `reject`）；R4 已提交 `ffd4e464`（v568 四表 / 8 枚举 / 3 权限码 + 交易服务 / 过账适配 + 3 端点）；R6 细化至 §12.7.11 实现契约 + §12.7.12 单一事实源复核 / D-R58–D-R79，迁移号 v570）**。本文只做范围与建模分析，不含实现；v0.3 起细化到**对象字段、状态机与 POS 集成契约**；v0.4 商品主数据独立成 spec；v0.5 同步 `style_code` 款式聚合口径；v0.6 按平台实证校正 8 项（门店库存分段口径 / 税分类引用 / 门店价前置因子 / 对象计数 / 3 个薄对象不建表 / 迟到交易规则 / 域注册 / 会员预留标注）并新增 §12 实现方案；v0.7 按「单一事实源 × 元数据模型驱动」复核，回收 5 处双源字段并新增 D-R21 / D-R22；v0.8 将 `store_stock_policy` 并入控制参数（对象组 18 / 新建表 20）；v0.9 第二轮头部产品研究回填，新增 D-R23…D-R30（现金收支延后、门店角色约束、tender 分层、营业日默认值、跨店退货默认、溢短审批、促销裁决、离线收窄）；v0.10 按「单一事实源 × 元数据驱动」复核，新增 D-R31…D-R35（可营业判定/现金合计各一函数、动作守卫权限三件套、枚举三处一致、金额与派生字段只读、状态机单表）与 §12.7 审视清单。
> 上游：`docs/specs/research-fusion-salesforce-retail-2026-12-13.md`（Oracle / Salesforce）、`docs/specs/research-retail-head-products-2026-12-13.md`（SAP / D365 / Shopify / 中国连锁）、`docs/specs/research-retail-cn-head-products-2026-12-13.md`（国内头部深化）、[research-retail-head-products-r2-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-head-products-r2-2026-12-14.md)（现金 / 支付 / 营业日 / 离线 / 退货 / 溢短 / 促销裁决）、[research-retail-pos-transaction-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-pos-transaction-2026-12-14.md)（交易上传 / 交易号 / 当日作废 / 折扣分摊尾差 / 支付幂等）、[research-retail-day-close-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-day-close-2026-12-14.md)（日结边界 / 现金口径 / 差异审批 / 在途交易 / 外部渠道对账）。

## 0. 先更正上一轮的切口错误

上一份研究把「零售」当成**订单履约的一个场景**来对标（寻源、拆单、挂起、变更），所以结论全落在履约机制上。这是切口错位：

- **零售模块的重心不在履约**，而在「**门店 × 商品 × 价格促销 × POS 交易 × 门店库存作业**」这五件事。
- 履约（全渠道订单、自提、发货）只是零售模块的**一个入口**，而且我们平台已经有 `fulfillment_order` / `fulfillment_pickup` / 履约编排。
- 外部产品也印证这一点：Oracle Retail 的模块划分是 **RMS（商品）/ RPM（价格促销）/ RA（配货）/ SIM（门店库存作业）/ Xstore（POS）**；Salesforce 的零售侧是 **Commerce Cloud（数字商务）+ POS（移动优先、离线模式、BOPIS、clienteling）+ OMS**。**没有一家把「零售」等同于「履约」。**

因此上一份文档降级为「全渠道订单入口」子切片，本篇重新按**模块构建**分析。

---

## 1. 结论先行

1. 我们的零售模块应是**独立域（domain=retail）**，下设 6 个子领域：门店与班次 / 门店库存作业 / 价格与促销 / POS 交易 / 退货换货 / 日结对账。
2. **80% 的底座已存在**：`items`、`rate_table + pricing_determination`（价目表与取价）、`inventory_balance`（含 `stock_status` / `stock_segment_type` 维度）、`receipt` / `transfer_order` / `inventory_count` / `inventory_adjustment`（门店库存作业可直接复用）、`tasks`（差异闭环）、审批/审计/权限/维度。
3. **真正缺的是 4 类对象**：门店经营属性、POS 交易族、促销规则族、班次日结族。合计约 **22 个新对象**（含日清单、班次声明、条码子表），不新建执行引擎、不建第二套库存。
4. **另有 1 组跨域扩展**：`items` 需补「称重标识 / PLU / 一品多码」，`item_uom_conversion` 需补「销售包装层级」。这不是零售对象，但缺了它，生鲜与便利店业态**无法开单**（国内 3/5 家明确具备，见国内研究 N2–N4）。
5. **三轮研究（Oracle/Salesforce、SAP/D365/Shopify、国内 9 家）整体收敛**：共识 8 条、真分歧 3 条（已裁决）、差距 3 处——**差距在商品主数据与门店治理开关，不在架构**（见 §2.5）。
6. 最关键的三个建模决策：**POS 交易独立于 `sales_order`**；**门店库存零新表（可售 = `stock_status='unrestricted'` × `stock_segment_type='owned'`，不扩货权枚举）**；**促销=规则声明+纯函数求值+行级价格快照**。

---

## 2. 外部产品怎么切「零售模块」

| 产品线 | 模块构成 | 对我们最有借鉴价值的一块 |
|---|---|---|
| Oracle Retail（RMS 系） | RMS 商品与成本/收货/库存估值；**RPM 价格与促销**（常规调价 / 清仓 / 促销，含 buy-get、按 zone 定价）；**RA 配货与补货**；**SIM 门店库存作业**（收货、盘点、调整、调拨、退货、补货）；Xstore POS | **RPM 的「价格事件」模型**：调价/清仓/促销三类活动，各带审批与生效时间窗；以及 **SIM 把门店收货/盘点/调整/调拨当成同族作业** |
| Salesforce | Commerce Cloud（数字商务）+ **POS**（移动优先、**离线模式**、BOPIS、clienteling、2027-01 GA 的店员 Agent）+ OMS + OCI 库存 + Consumer Goods Cloud（门店拜访/陈列审计） | **POS 的离线优先与幂等**；**BOPIS 用同一套订单与库存**；**clienteling 把会员画像嵌进收银台** |
| Fusion SCM | Order Management / Inventory / Promising（供应链中台） | 不是零售模块；只借用「承诺口径」 |

> 读法：Oracle 给的是**完整的零售商品-价格-门店作业链路**，Salesforce 给的是**POS 与全渠道体验**。我们要建的是前者（后端记录与规则），体验层不在本期。

### 2.5 三轮研究的收敛与分歧（整体视角）

**收敛（8 条，三轮一致）**

| # | 共识 | Oracle / Fusion | SAP / D365 / Shopify | 国内 9 家 |
|---|---|---|---|---|
| G1 | 零售是**交易 + 位置 + 规则**，不是履约 | RMS / RPM / SIM 分模块 | 同左 | 收银 + 营采 + 损耗 |
| G2 | 门店就是库存位置，不建第二个地点实体 | SIM | Shopify 多地点 | 银豹 / 有赞 |
| G3 | 价格与促销**单点求值**，终端只落账 | RPM 价格事件 | SAP OPPS 单真源 | 收银自动匹配 |
| G4 | 交易与库存是两笔账，交易不可改只能冲正 | — | POS 审计 | 日结不改单 |
| G5 | 支付只登记，清结算在外部 | — | — | 聚合支付 + 分账在外 |
| G6 | 离线必须有幂等键且序号落盘 | — | Salesforce / D365 / Shopify | 银豹 / 思迅 / 烽林 |
| G7 | 调价与促销必须有时间窗 + 审批 | RPM Create→Approve→Execute | D365 定价优先级 | 调价单 / 售价调整 |
| G8 | 会员是独立域，交易只存标识 | OMS 引用会员 | Shopify 客户 | 有赞 / 微盟 |

**真分歧（3 条）与裁决**

| # | 分歧 | 两种做法 | 裁决 | 理由 |
|---|---|---|---|---|
| X1 | 店内能否发起履约 | Shopify：店内下单可从任意地点发货；Oracle：POS 只卖货 | **POS 不发起履约**（维持） | 已有 `fulfillment_order` 独立编排；POS 发起会形成第二条履约入口，库存预占双写 |
| X2 | 促销并发 | D365 三模式（含 Compound）；国内只说「自动匹配」，不公开并发规则 | **一期 exclusive，字段预留**（D-R5） | 无叠加用例；但不预留 `concurrency_mode`/`priority` 会污染已落快照 |
| X3 | 加盟治理 | 超盒算强管控 vs 美宜佳弱管控 | **三档开关**（D-R11） | 两极都是真实商业模型，不是配置偏好；硬编码任何一种都会丢掉另一半市场 |

**我们与头部的真实差距（不在架构）**

1. **商品主数据**：称重 / PLU / 一品多码 / 多包装，头部近乎标配，我们缺（§4.3）。
2. **门店治理开关**：价格三档、负库存、日清与临期，头部都是开关，我们是空白（D-R11–D-R13）。
3. **终端**：头部把 POS 前端与硬件做成独立产品线，我们不碰（D-R16）。
4. **我们的相对优势**：审批、审计、维度数据范围、成本核算、任务闭环——头部 SaaS 弱。这决定我们不应照抄「轻量 SaaS」形态，而应做**可被外部 POS 接入的规则与账务中台**。

---

## 3. 平台现状盘点（决定「建什么、复用什么」）

### 3.1 已经可以复用的

| 能力 | 现有对象/端口 | 复用方式 |
|---|---|---|
| 商品主数据 | `items` / `product` / `item_group` / `item_uom_conversion` | 直接引用 |
| 价目表与取价 | `rate_table` / `rate_record` / `pricing_determination` / `pricing_api` | 零售价 = 按门店/区域维度的价目表行；取价链路不改 |
| 税 | `tax_code` / `tax_rate` / `tax_classification` | 直接引用 |
| 库存与余额 | `inventory_balance`（唯一键含 `org_id, location_id, item_id, batch_id, stock_status, stock_segment_type, project_id…`） | **门店库存不建新表** |
| 库存作业 | `receipt` / `transfer_order` / `inventory_count` / `inventory_adjustment` / `inventory_issue` | 门店收货/调拨/盘点/调整直接复用 |
| 履约入口 | `sales_order` / `fulfillment_order` / `fulfillment_pickup` | BOPIS、门店发货走既有链路 |
| 人工闭环 | `tasks` + 状态机 + 认领（claim/direct）+ SLA + 收件箱 | 盘点差异、日结差异、退货审批 |
| 权限与数据范围 | `permission*` / `dimension_bindings` / `data_permission` | 按门店收窄 |
| 审计与审批 | `audit_log` / `approval_policy` / `change_request` | 调价、促销、盘点差异审批 |

### 3.2 真正缺的（按重要性）

| 缺口 | 说明 | 是否新建对象 |
|---|---|---|
| 门店经营属性 | 营业时间、门店类型（直营/加盟）、店长、收银台、门店状态 | 是（1:1 扩展表） |
| 班次与钱箱 | 收银员班次、备用金、现金盘点 | 是 |
| POS 交易 | 交易/行/支付/折扣，离线补传 | 是（交易族） |
| 价格与促销 | 门店价、促销活动、促销规则、适用范围 | 是（规则族） |
| 退货 | 引用原交易行的退货与退款 | 是（关联表） |
| 日结 | 日结单、支付对账、差异 | 是 |
| 会员/储值 | 会员、等级、储值/礼品卡 | **边界外（二期评估）** |

---

## 4. 建议的域分解与对象清单

### 4.1 子领域划分（domain=retail）

| 子领域 | 承担什么 | 期次 |
|---|---|---|
| 门店与班次 | 门店经营属性、营业日历、收银台、班次、钱箱 | R1 |
| 门店库存作业 | 收货、调拨、盘点、调整、门店可售口径 | R2 |
| 价格与促销 | 门店价、调价、清仓、促销、价格快照 | R3 |
| POS 交易 | 交易、行、支付、折扣、离线幂等 | R4 |
| 退货换货 | 引用原交易的退货与退款 | R5 |
| 日结对账 | 日结、支付对账、差异闭环 | R6 |

### 4.2 对象清单（18 个对象组：20 张本域新建表 + 1 张已落地跨域表 + 3 个只读投影）

> v0.6 / v0.8 实现层复核：原「22 个建表对象」中 #8/#9/#10 复用既有对象（不建表）；#20 `item_barcodes` 已由 item-master spec T2 落地（v552）。故本域实际新建 **17 组 / 20 张表**（#18/#19/#22 各含两张表）。v0.8：#6 `store_stock_policy` 并入控制参数（`retail.restock_lead_days` / `retail.auto_replenish`），不再建表 → 对象组 19→18、本域新建表 21→20。

| # | 对象 | 新建/扩展 | 关键点 | 期次 |
|---|---|---|---|---|
| 1 | `store_profile` | 新建（1:1 挂 `location`） | 门店类型（直营/加盟/联营）、**价格管控三档**、**负库存策略**、**营业日切点**、营业状态、店长、默认价目表/税区 | R1 |
| 2 | `store_calendar` | 新建 | 营业时段与例外（节假日/临时闭店） | R1 |
| 3 | `store_cash_register` | 新建 | 收银台与设备绑定 | R1 |
| 4 | `store_shift` | 新建 | 班次（收银员、收银台、开始/结束、**四态**、`business_date`） | R1 |
| 5 | `cash_drawer_session` | 新建 | 备用金、现金收支、差异 | R1 |
| 6 | `store_stock_policy` | **不建表**（并入控制参数） | 门店补货行为开关：`retail.restock_lead_days` / `retail.auto_replenish`（见 §4.4.11）；不承载可售口径（D-R21） | R2 |
| 7 | `store_receipt_note` | 新建（薄） | 门店收货确认与差异（挂 `receipt`） | R2 |
| 8 | `store_replenishment_request` | **不建表**（复用 `transfer_order`） | 门店要货：`transfer_order` 补 `source` + `replenishment_request_no` 两列（见 §4.4.13） | R2 |
| 9 | `retail_price` | **不建表**（复用 `rate_record` + 新增 `key_schema`） | 门店价 = 价目表行 `keys={location_id,item_id}`；新增 `factor_catalog` 的 `location` 因子 + `key_schema(code=store_item)`（见 D-R19 / §4.4.10） | R3 |
| 10 | `price_change_request` | 复用 `change_request` + 类型 | 调价/清仓审批 | R3 |
| 11 | `promotion` | 新建 | 活动头（时间窗、渠道、状态） | R3 |
| 12 | `promotion_rule` | 新建 | 规则（折扣/门槛/买赠/组合），**声明式** | R3 |
| 13 | `promotion_scope` | 新建 | 适用门店/商品/会员范围 | R3 |
| 14 | `retail_transaction` | 新建 | 交易头（门店、设备、班次、小票号、离线键） | R4 |
| 15 | `retail_transaction_line` | 新建 | 行（商品、数量、原价、成交价、快照） | R4 |
| 16 | `retail_payment` | 新建 | 支付行（方式、金额、外部参考号），**只登记** | R4 |
| 17 | `retail_transaction_discount` | 新建 | 折扣分摊到行（促销/手工/券） | R4 |
| 18 | `retail_return` / `retail_return_line` | 新建 | **有原单必须引用原交易行**；退款 = `retail_payments(direction='out')`（经 `retail_return_id` 归属退货单） | R5 |
| 19 | `store_day_close` / `_line` | 新建 | 日结与支付对账；差异 → `tasks` | R6 |
| 20 | `item_barcodes` | 新建（跨域子表，挂 `items`；字段级见 §4.3 独立 spec） | 一品多码：GTIN / 店内码 / PLU / 供应商码，共用一份库存；秤码不入表 | R2 |
| 21 | `store_shift_declaration` | 新建（挂 `store_shift`） | 起始金额声明、支付方式声明（可多次，盲关后可补录） | R1 |
| 22 | `store_stock_clearance` / `_line` | 新建 | 日清单：清零 + 报损 + 折价档位 | R3 |

只读投影（不建表）：门店可售量视图、小票视图、日结汇总视图——按现有「只读派生」惯例实现。

### 4.3 商品主数据扩展（跨域；字段级已独立成 spec）

> **字段级设计、迁移与分期已移到独立 spec**：[spec-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-item-master-data-2026-12-13.md)（研究：[research-item-master-data-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-item-master-data-2026-12-13.md)）。本节只保留零售侧的**引用约束**；`item_barcodes` 即对象清单第 20 项，其余为跨域扩展，不单独计入零售对象。

| 对象 | 现状 | 需要补 | 零售侧引用约束 |
|---|---|---|---|
| `items` | `base_uom` / `barcode`（单条码）/ `net_weight` / `gross_weight` | `is_weighted`（称重商品）、`near_expiry_days`（临期阈值）、`min_remaining_shelf_life_days`（收货剩余期）、`style_code`（同款聚合，M3） | 称重商品无 PLU 不能开单；临期阈值供 R3 折价/下架判定；R3「同款/同系列」促销按 `style_code` 聚合 |
| `item_barcodes` | 新建子表（单列 `barcode` 不够） | GTIN / 店内码 / PLU / 供应商码，`uom_id` 标包装层级 | 任一码命中即同一 `item_id`；多码共用一份 `inventory_balance`；秤码不入表 |
| `item_uom_conversions` | `(item_id, uom_id) → factor`，1 个 uom = factor 个 `base_uom` | `level_no`（包装层级）、`is_sales_uom`（可售单位） | 扫箱码按箱价成交、库存只按 `base_uom` 记账；拆零/组装走单据，不改 `factor` |
| `item_listings` | 新建 | 门店可售状态 + 有效期 + 禁售原因 | 无有效 listing ⇒ 拒新单；退货不受限；停售不动库存 |
| `item_structures`（`usage='sales'`） | 已有结构/BOM 与 `bundle_fulfillment_policy` | 组合商品口径（explode / pre_packed） | explode 过账必须带结构版本快照 |

> 边界：以上属**物料主数据域**，由 `items` 的签发冻结规则（`code/item_type/base_uom` 冻结，建议扩 `is_weighted`）与审批承接，零售模块只读不改。R2 三条硬验收（称重无 PLU 不能开单、一品多码共用库存、散/提/箱只按 `base_uom` 记账）分别由该 spec 的 I-06 / I-05 / I-11 承接。**款式（SPU）不建父行**：R3「同款/同系列」促销只按 `items.style_code` 聚合（该 spec I-29/I-30），不引入第二套商品层级。条码查询与扫码解析一律走 `item_barcodes`（`items.barcode` 是派生只读镜像，真源见该 spec I-35），零售侧不得读 `items.barcode` 做判定。

> v0.9 精度与换算方向（银豹 / 思迅公开样本，见 §11.4）：PLU 4–5 位且**可空**（按档口 / 秤配置）；重量小数 **3 位**、金额 **2 位**；`factor` 统一为「1 个 uom = factor 个 `base_uom`」，大包装价默认 `= 小单位价 × factor` 且可覆盖；称重商品数量可存 2 位，但金额按**实际重量**计算，不做「先舍入再乘」。

### 4.4 关键对象字段与状态机（字段级草案，非 DDL）

> 定位：本节是 **schema 设计的输入**，不是 DDL。命名沿用平台既有惯例（`snake_case`、外键 `*_id`、`status` 枚举、软删 `deleted_at`）；枚举写成 `{a,b,c}`。真正建表由 `meta/schemas/*.yaml` 生成并走迁移，本节只固定**字段语义与不变量**。
> 只列「会改变行为」的字段，通用字段（`id`/`created_at`/`updated_at`/`version`/`org_id`）不再重复。
> 4.4.10 / 4.4.11 / 4.4.13 为「复用 / 参数-不建表」落点说明；4.4.14–4.4.16 为 v0.6 追加的 3 张 R1 薄对象（补全 §4.2 清单的 20 张表）。

#### 4.4.1 `store_profile`（R1，1:1 挂 `location`）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `location_id` | FK | unique, not null | 校验该 location 的 `warehouse_role='store'`；一个门店最多一条 profile |
| `franchise_type` | enum | `{direct,franchise,joint}`，默认 `direct` | D-R14：模型支持三态，业务一期只跑直营 |
| `price_control_mode` | enum | `{central,store_editable,store_range}`，默认 `central` | D-R11；`store_range` 时下面两项至少填一项 |
| `min_margin_pct` | numeric(6,4) | 0–1，可空 | 门店改价毛利率下限 |
| `max_discount_pct` | numeric(6,4) | 0–1，可空 | 门店改价最大折扣 |
| `day_cutoff_time` | time | 默认 `00:00` | D-R17 营业日切点；早于切点提交的交易归前一营业日 |
| `manager_employee_id` | FK | 可空 | 店长（承接审批与任务认领） |
| `default_rate_table_id` / `default_tax_classification_id` | FK | 可空 | 门店缺省价目表与税务分类。**税分类只在门店为独立纳税主体时填**；税码求值仍归税域单点，retail 不自己算税（D-R19 / D-R21） |
| `status` | enum | `{active,suspended,closed}`，默认 `active` | 停业/关店 |

不变量：
1. 无 profile 的 `location` **不能开班次、不能建交易**（R1 验收③）。
2. `status ≠ active` 时：禁止开班次/建交易/门店收货；允许退货、查询与日结收尾。
3. `price_control_mode='store_range'` 且两项阈值均为空 → 视为配置不完整，门店改价**一律拒绝**（不是「不限」）。
4. 负库存策略**不落本表**：门店级开关读控制参数 `allow_negative_stock`（`inventory_guard_service` 已按 org / location 作用域解析），本表不得新增同义列（D-R21）。

#### 4.4.2 `store_shift`（R1）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` / `register_id` | FK | not null | 收银台来自 `store_cash_register` |
| `business_date` | date | not null | 开班时按 `day_cutoff_time` 冻结，后续不再变 |
| `shift_no` | text | unique(`store_id`,`business_date`,`register_id`,`shift_no`) | 门店当日第几班 |
| `opened_by_employee_id` / `opened_at` | FK / ts | not null | |
| `blind_closed_at` / `closed_at` | ts | 可空 | 盲关时间与关账时间分离 |
| `closed_by_employee_id` | FK | 可空 | 允许非开班人关账（交接场景） |
| `status` | enum | `{open,suspended,blind_closed,closed,voided}` | 四态 + 无交易作废 |

状态机：

```
            suspend                resume
  open ───────────────> suspended ─────────> open
   │  │                     │
   │  └── blind_close ──────┴──> blind_closed ── declare + close ──> closed
   │                                      │
   └────────── cancel（仅当无 posted 交易）─┴──────────────> voided
```

不变量：
1. 同一 `register_id` 同时刻**最多一个** `open|suspended` 班次（部分唯一索引）。`blind_closed` 已释放收银台，允许同台开新班。
2. `blind_closed → open` **禁止**；`closed → open` **禁止**；`closed` 是终态。
3. `blind_close` 前置：该班次 `posting_state='pending'` 的交易必须为 0（离线未补传不许关班时需显式强制，且写审计）。
4. 班次不落销售汇总字段：班次合计、支付合计由交易表**派生视图**给出（避免第二份账）。
5. 溢短只在 `closed` 时计算，且只算 `tender_type='cash'`（非现金差异属日结对账，不属钱箱）。

#### 4.4.3 `store_shift_declaration`（R1）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `shift_id` | FK | not null | |
| `type` | enum | `{start_amount,tender_declaration}` | 起始金额 / 支付方式声明 |
| `tender_type` | enum | `{cash,card,wechat,alipay,voucher,other}`，`start_amount` 恒为 `cash` | |
| `amount` | numeric(18,4) | ≥ 0 | 声明金额（不是系统计算值） |
| `declared_by_employee_id` / `declared_at` | FK / ts | not null | |
| `post_blind` | bool | 默认 `false` | 盲关后补录标记 |
| `note` | text | 可空 | 补录原因（`post_blind=true` 时必填） |

不变量：
1. `start_amount` 每班**恰好一次**，且必须早于该班首笔 `posted` 交易。
2. `tender_declaration` 可多次追加；**盲关后补录只追加、不覆盖**，`post_blind=true`。
3. 声明是**人工事实**，系统不得用计算值回填；溢短 = 声明合计 − 系统应收。
4. 起始金额的唯一事实源是本表：`cash_drawer_session.opening_float` 只能由 `start_amount` 派生回填，不得独立录入（D-R22）。

#### 4.4.4 `retail_transaction`（R4）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` / `register_id` / `shift_id` | FK | not null | |
| `business_date` | date | not null，提交时冻结 | 与班次一致；跨切点交易归前一营业日 |
| `receipt_no` | text | unique(`store_id`,`receipt_no`) | 对外小票号，由门店号 + 收银机号 + 序号构成 |
| `device_id` / `local_seq` | text / int | unique(`store_id`,`device_id`,`local_seq`) | D-R7 离线幂等键；`local_seq` 必须**落盘**（进程重启不回零） |
| `occurred_at` / `submitted_at` | ts | not null | 客户端发生时间 / 服务端接收时间；库存过账按 `occurred_at` 排序 |
| `channel` | enum | `{pos,online_pickup,marketplace}`，默认 `pos` | D-R15；后两值只作订单来源 |
| `external_order_ref` | text | 可空 | 线上单引用，非空时 `channel≠pos` |
| `currency` | text | not null | 单币种（门店币种） |
| `gross_amount` / `discount_amount` / `net_amount` / `tax_amount` | numeric(18,4) | ≥ 0 | 金额恒等式见下 |
| `rounding_amount` / `paid_amount` / `change_amount` | numeric(18,4) | | 抹零、实收、找零 |
| `member_ref` | text | 可空 | 只存会员标识，不建会员表（G8） |
| `status` | enum | `{draft,suspended,posted,voided}` | 业务状态 |
| `posting_state` | enum | `{pending,posted,failed}`，默认 `pending` | 库存/账务落地状态，与 `status` **正交** |
| `posting_error` | text | 可空 | `failed` 时必填，进任务池 |
| `reversal_of_transaction_id` | FK 自引用 | 可空 | 整单冲正指向原交易 |

金额恒等式（服务端入口校验，不满足直接 `VALIDATION`）：
`net_amount = gross_amount − discount_amount`；`paid_amount = net_amount + tax_amount + rounding_amount`；`change_amount = paid_amount − 应收`。

状态机：

```
draft ──挂单──> suspended ──恢复──> draft
draft ──提交──> posted
posted ──冲正──> voided（新建反向交易，原单不变）
draft|suspended ──本地作废──> voided（未过账，不产生库存与资金事实）
```

不变量：
1. `posted` 后**除 `status→voided` 外任何字段不可改**（含金额、行、支付）；冲正不改原单，落一张 `reversal_of_transaction_id` 的反向交易。
2. `status='posted'` 且 `posting_state='failed'` 是**合法组合**：交易是事实，库存未落地；必须进任务池重试，不得阻塞下一笔。
3. `posted` 与 `posting_state='pending'` 的组合只允许出现在离线补传途中，`blind_close` 前必须清空或在审计中说明。
4. 重复提交同一幂等键 → 返回**已存在的原交易**（HTTP 200），不新建、不重复扣库。

#### 4.4.5 `retail_transaction_line` / `retail_payment` / `retail_transaction_discount`（R4）

| 对象 | 关键字段 | 不变量 |
|---|---|---|
| `retail_transaction_line` | `transaction_id`、`line_no`、`item_id`、`barcode_used`、`uom_id`、`quantity`、`unit_price`（原价）、`line_gross`、`discount_allocated`、`line_net`、`tax_amount`、`price_source ∈ {rate_table,manual,promotion,clearance}`、`promotion_hits`(JSON `[{rule_id,rule_version,tier_index,amount}]`)、`manual_price_reason`、`approved_by` | `Σ discount_allocated = header.discount_amount`；`line_net = line_gross − discount_allocated`；`quantity > 0`（退货走 `retail_return_line`）；`price_source='manual'` 必须有原因 + 审批人 |
| `retail_payment` | `transaction_id`、`line_no`、`direction ∈ {in,out}`、`tender_type`、`amount`、`external_ref`、`status ∈ {registered,reversed}`、`authorized_at`、`captured_at`、`retail_return_id`（v573 增）、`original_payment_id`（可选回指） | `Σ direction='in'` = `paid_amount`；只登记不接网关（D-R6）；退款行 `direction='out'` 必须引用原支付行（`original_payment_id` 可选回指，可多次部分退）；`direction='out'` ⇔ `retail_return_id IS NOT NULL`（D-R82）；归属按方向分流（`in` 看交易、`out` 看退货单） |
| `retail_transaction_discount` | `transaction_id`、`line_no`、`source ∈ {promotion,manual,coupon,rounding}`、`rule_id`、`rule_version`、`amount` | 每笔折扣必须有 `source`；`source='promotion'` 必须有 `rule_id + rule_version`（可复算） |

> `price_source` 与 `promotion_hits` 是「**事后能复算出同样的价**」的唯一依据（D-R4）。快照只存 `rule_id/version/tier/amount`，不存整条规则（§9 风险 2）。

#### 4.4.6 `promotion` / `promotion_rule` / `promotion_scope`（R3）

| 对象 | 关键字段 | 说明 |
|---|---|---|
| `promotion` | `code`、`name`、`channel`、`status ∈ {draft,approved,active,expired,revoked}`、`valid_from/valid_to`、`approval_request_id` | 活动头；**审批通过 ≠ 生效**，还要在时间窗内 |
| `promotion_rule` | `promotion_id`、`type ∈ {amount_off,percent_off,buy_x_get_y,nth_discount,bundle_price,time_window_discount,member_price}`、`concurrency_mode ∈ {exclusive,best_price}`、`priority`（默认 100，小者优先）、`condition`(JSON)、`benefit`(JSON)、`version` | D-R5：字段预留 `best_price`，一期只实现 `exclusive` |
| `promotion_scope` | `promotion_id`、`scope_type ∈ {store,store_group,store_type,item,item_group,category,member_tier}`、`scope_ref` | 支持按门店类型收窄（D-R14 加盟场景） |

求值契约：
- 纯函数 `evaluate(cart, context) → hits[]`，无副作用、不写库。
- `condition` 只允许声明式表达（金额门槛 / 件数门槛 / 商品集合 / 时段 / 会员层级），**不允许脚本或表达式注入**。
- 同一行在 `exclusive` 下取 `priority` 最小的一条；同优先级按 `rule.version` 新者优先，仍相同则取金额最大，并记 `tier_index`。
- 命中结果同时写 `retail_transaction_line.promotion_hits` 与 `retail_transaction_discount`。

#### 4.4.7 `retail_return` / `retail_return_line`（R5）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` / `register_id` / `shift_id` / `business_date` | FK / date | not null | 退货发生门店 / 台 / 班次 / 营业日；**资金与库存归属本店**（跨店时 ≠ 原店，D-R85） |
| `original_store_id` | FK | 可空 | 原交易门店快照（`original_transaction_id` 非空时必填；`≠ store_id` 即跨店） |
| `return_no` | text | unique(`store_id`,`return_no`) | |
| `original_transaction_id` | FK | 可空 | 空 = 无原单退货，走例外通道 + **必须审批**（D-R8 / D-R80） |
| `return_type` | enum | `{customer,price_adjust,damage}` | 客退 / 差价补偿 / 报损退回 |
| `status` | enum | `{draft,pending_approval,approved,posted,rejected,reversed}` | 单表状态机（`retail_return_service.TRANSITIONS`）；`posted` 后不可改，只能冲正（`reversed`） |
| `refund_tender_mode` | enum | `{same_as_original,override}` | 退款方式；`override`（换渠道退款）需审批 + 权限（D-R82） |
| `refund_total` | numeric(18,4) | ≥ 0，`readonly_always` | = Σ 行 `line_refund_amount` = Σ 退款支付行金额（过账时断言三账相等，D-R88） |
| `retail_return_line.original_line_id` | FK | 可空 | 有原单时每行必填；无原单为空（行 `reason_code='no_receipt'`） |
| `retail_return_line.unit_price` | numeric(18,4) | 仅无原单必填 | 有原单行**不落价快照**（读原行 `unit_price`，交易不可改）；无原单按入参（受额度校验） |
| `retail_return_line.line_refund_amount` | numeric(18,4) | ≥ 0，`readonly_always` | 唯一计算规则：常规 = 原行净额 × 本次数量 / 原行数量，尾差随最后清空可退量的退货行结清；`price_adjust` = 差额；无原单 = 入参并受额度上限（D-R88） |
| `retail_return_line.reason_code` | enum | `{quality,wrong_item,no_receipt,cross_store,price_adjust,other}` | 行级原因；`no_receipt` / `cross_store` 强制审批 |
| `retail_return_line.tax_code_id` | FK | 可空，`readonly_always` | 税码快照：有原单取原行税码（跨店也按原店税码，D-R85）；无原单取本店 |
| `retail_return_line.tax_amount` | numeric(18,4) | ≥ 0，`readonly_always` | 按 `tax_code_id` 与行退款额计算 |
| `retail_return_line.loyalty_reversal_ref` | text | 可空 | 权益回退引用（会员域外部单号，只登记不计算，D-R88） |
| `retail_return_line.inventory_disposition` | enum | 复用 DB 枚举 `sales_order_line_inventory_disposition`（`{restock,scrap,repair,return_to_vendor,return_to_customer,none}`） | 处置意图（唯一）；回库落账结果读库存单据投影（D-R84） |
| ~~`retail_return_line.is_restock` / `return_stock_status`~~ | | **v0.23 不落列** | 前者与 `inventory_disposition='restock'` 同义；后者是库存落账结果，真源在库存单据 / 余额（D-R84）；`stock_segment='damaged'` 作废（D-R3 不新增段） |
| ~~`refund_payment_id`~~ | | **v0.23 不落列** | 退款是 1:N 支付行（`retail_payments(direction='out', retail_return_id)`），头单列表达不了混合 tender / 部分退；头也不落 `refund_tender_type`（真源 = 支付行 `tender_type`，D-R82） |
| `approval_request_id` | FK | 可空 | 审批单（`change_request` 唯一通道，D-R33；仅提交审批时写） |
| `reversal_of_return_id` | FK | 可空，unique | 冲正单引用原退货单（仅原单 `status='posted'` 可被冲正） |
| `is_offline` | bool | not null default false | 离线提交标记；`true` 一律 `pending_approval`（D-R86） |
| `exchange_transaction_id` | FK | 可空，unique | 换货关联的新交易（1:1，D-R83）；禁止负价商品行 |

> v0.23（R5 细化与复核，见 §12.7.13）：`refund_payment_id` / `is_restock` / `return_stock_status` 删除；研究 D-R82 提议的头 `refund_tender_type` **不落头**（真源 = 退款支付行 `tender_type`）；`refund_total` 与行 `line_refund_amount` / `tax_code_id` / `tax_amount` 标 `readonly_always`；两份 R0 骨架 YAML 须在 v573 迁移前同步此口径。

状态机：

```
draft ──> pending_approval ──> approved ──> posted ──> reversed（冲正单过账）
   │              └──> rejected
   └──> approved（免审批直通：同店、有原单、可退量足、原路退款、在期内、非离线）
```

不变量：
1. 可退量单一真源 = 只读投影 `v_retail_returnable_lines`（D-R81）；`Σ 已过账退货 quantity + 本次 ≤ 原行 quantity`，过账事务内二次校验，不存「已退量」列。
2. `refund_total ≤ 原行净额 − 已退净额`（`price_adjust` 按差额且 ≤ 剩余可退净额）；头 / 行 / 退款支付行三账相等。
3. `refund_tender_mode='same_as_original'` ⇒ 每条退款支付行 `tender_type` 与 `original_payment_id` 指向的原支付行一致，且每原支付行累计退款 ≤ 原支付金额；不一致只能 `override` + 审批 + 权限 `retail:override_return_tender`（D-R82）。
4. 跨店（`store_id ≠ original_store_id`）：原店 + 本店开关 `retail.return.cross_store` + 权限 `retail:return_cross_store` + 审计；**资金归本店班次、库存回本店、税务按原店税码**（D-R85）。
5. 退货计入**发生日**（`business_date`）与**本店**班次；不回写已日结 / 已关班原店；原店已日结时生成调整任务（D-R85）。
6. 处置意图只由行 `inventory_disposition` 表达；映射：`restock → 回库可售（unrestricted）`、`repair → 回库待检（inspection）`、`scrap / return_to_vendor → 不回可售（blocked）`、`return_to_customer / none → 不生成库存单据`；`receipts`（入库）/ `inventory_issues`（出库）是实际落账唯一事实（D-R84）。
7. 需审批集合（显式 7 条）：无原单 / 跨店 / `refund_tender_mode='override'` / 超期限或超额度 / 商品不可退 / `is_offline=true` / 无单退款 tender 越界（D-R80 / D-R85 / D-R86 / D-R87 / D-R89）。
8. 换货 = 退货单（净退）+ 新交易（购新）组合，`exchange_transaction_id` 1:1 关联；禁止负价商品行（D-R83）。

#### 4.4.8 `store_day_close` / `_line`（R6）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` / `business_date` | FK / date | unique 组合 | 一店一营业日一条 |
| `status` | enum | `{open,counting,balanced,diff_pending,closed}` | |
| `expected_by_tender` / `declared_by_tender` / `diff_by_tender` | JSON | **v0.21 起废弃**（v570 删除） | 逐 tender 快照下沉到 `store_day_close_lines`（D-R58） |
| `closed_by_employee_id` / `closed_at` / `note` | | | |

> v0.21 / v0.22（R6 实现契约与复核，见 §12.7.11 / §12.7.12）：头 `expected_by_tender` / `declared_by_tender` / `diff_by_tender` / `diff_total` 四列在 v570 迁移删除；`is_locked` 删除（`status='closed'` 即锁定）；`_line.status` 删除（由头 `status` + `diff_amount` 派生）；`_line.tender_type` 不写 `enum_values`（DB 枚举唯一真源）。

状态机：

```
open ──> counting（待补声明） ──> balanced ──> closed
  ├──────────────────────────> balanced（无差异）
  └──────────────────────────> diff_pending ──> balanced（调平）
                                             └──> closed（带差异关账，必须审批）
```

不变量：
1. `closed` 后该营业日的**已存在**交易、支付、班次行只读；迟到交易仍按 D-R20 / D-R48 入库，但不回写日结快照，只生成调整任务。
2. 差异只生成 `tasks` + 既有调整单据（`inventory_issue` / 冲正交易），**不修改交易**；R6 不新建凭证表、不生成总账分录（D-R62 / D-R64）。
3. `expected_by_tender` 必须能从支付行逐笔下钻复核（R6 验收④）；期望口径 = 支付行净额（`in − out`），现金不另加备用金（D-R60）。
4. 日结不等于财务关账：不复用财务期间语义（§9 风险 4）；外部渠道账单（微信 / 支付宝 T+1）不在本期（D-R62）。
5. `store_day_close_lines` 是**关账时点只读快照**：对外口径与下钻一律回 `retail_payments` / `retail_transactions` / `cash_drawer_sessions` / `store_shift_declarations` 聚合，禁止把快照当账务真源回读（D-R22 / D-R58）。
6. 现金声明是**缴款口径**：`Σ(closing_count − opening_float)`；与 R1 钱箱溢短是同一个数，日结不得再算一套现金溢短（D-R61）。
7. 关账前置：该营业日所有班次 `closed`、期望非零的 tender 均有声明、无 `posting_state ∈ {pending, failed}` 在途交易（D-R63 / D-R65）。
8. `closed` 为终态，不提供重开；纠错走次日冲正 / 退货 / 差异任务（D-R67）。

#### 4.4.9 `store_stock_clearance` / `_line`（R3，日清）

| 字段 | 约束 | 说明 |
|---|---|---|
| `store_id` / `business_date` / `cutoff_time` | not null | 日清基准 |
| `status ∈ {draft,approved,executed,cancelled}` | | 审批后才可执行 |
| `_line.item_id` / `batch_id` / `qty_before` / `qty_cleared` / `qty_damaged` | | 清零与报损分开记 |
| `_line.disposal_mode ∈ {discard,staff_meal,transfer}` | | 报损去向 |
| `_line.discount_tiers`(JSON `[{after_minutes,discount_pct}]`) | | 时段阶梯，如 19:00 起每 30 分钟降 10% |

不变量：
1. 折价**不写 `rate_table`**，而是生成本日 `time_window_discount` 促销实例；交易行 `price_source='clearance'` + `promotion_hits.tier_index`。
2. 执行后清零量必须走 `inventory_adjustment` 报损/转移，不得直接改余额（R2 验收）。
3. 日清只作用于当日必须卖完的货；**临期**（批次效期）走另一条链路，不混用（D-R13）。

#### 4.4.10 门店价（R3，**不建表**，D-R19）

| 落点 | 内容 | 说明 |
|---|---|---|
| `factor_catalog` | 新增 `location` 因子（`object_type='location'`，`field_id='location_id'`） | 让 `key_schema.key_fields` 能引用门店 |
| `key_schema` | 新增 `code='store_item'`，`key_fields=[location_id, item_id]` | 门店 × 商品；元素必须能在 `factor_catalog.field_id` 中解析 |
| `rate_table` | 复用 `type='standard'` + `owner_org_id`（销售组织） | 不加维度列 |
| `rate_record` | `keys={location_id,item_id}` + `uom_id` + 金额 + 生效窗 | 门店价真源 |
| `change_request` | 调价走既有审批 + 生效期 | 不建 `retail_price` |

不变量：
1. 门店价只走 `rate_table` / `rate_record` 取价链（含生效期与审批），retail 侧**不得**另存一份价。
2. `rate_record.keys` 必须与 `key_schema` 完全对齐；缺键 = 不命中，不允许缺省补全。
3. 区域价若确需 `store_group`，在同一 `factor_catalog` 另登记组因子 + 第二组 `key_schema`，不建第二套价表；本期不做。

#### 4.4.11 门店补货策略（R2，**不建表**，控制参数）

| 参数 | 作用域 | 默认 | 说明 |
|---|---|---|---|
| `retail.restock_lead_days` | org / location | 1 | 补货提前期（天） |
| `retail.auto_replenish` | org / location | `false` | 是否允许自动生成要货（落 `transfer_order.source='replenishment'`） |
| `inventory_allow_negative` | org / location | `false` | 既有参数，retail 只读不新造（`inventory_guard_service`） |

落点：按各 BO 的 `seeds.control_parameters` 声明 `{code, name, domain}`（`store_profiles.yaml`），由 seed 生成器幂等落 `control_parameter_defs`；门店差异用参数作用域（dims 带 `location_id`）表达，**不建门店策略表**。`control_parameter_defs.domain` 的 CHECK 不含 `retail`（sales/procurement/inventory/tolerance/platform/demand/billing/document/hcm），R2 不重建该表，两条参数落 `inventory` 域，`code` 保持 `retail.*` 命名。

不变量：
1. **不承载可售口径**：可售定义是平台常量 `stock_status='unrestricted' ∧ stock_segment_type='owned'`（D-R3），不得门店化；唯一函数 `retail_availability_service.available()` 供 `/retail/availability`、POS 行校验、要货建议共用。
2. **不新增** `stock_segment_type` 值；陈列/暂存拆分不在本期（D-R3）。
3. 参数只存**行为开关与阈值**，不存业务数据；变更落 `audit_log`（D-R18 同口径）。

#### 4.4.12 `store_receipt_note`（R2，薄）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `receipt_id` | FK | not null，unique | 一张收货单一条店侧确认 |
| `store_id` | FK | not null | |
| `received_by_employee_id` | FK | not null | 收货人 |
| `received_at` | datetime | not null | |
| `variance_qty` / `variance_amount` | numeric(18,4) | 默认 0 | 店侧差异（不写回 `receipt_line`） |
| `status` | enum | `{draft,confirmed,disputed}` | |
| `dispute_task_id` | FK | 可空 | 差异生成任务后回填 |

不变量：
1. 收货数量事实仍以 `receipt` / `receipt_line` 为准，本表**只存店侧确认与差异**，禁止双写数量。
2. 确认状态若有差异，必须生成 `tasks`（R2 验收③）。
3. `confirmed` 后不可改；更正走冲销 + 新确认单。

#### 4.4.13 门店要货（R2，**不建表**）

| 落点 | 内容 |
|---|---|
| `transfer_order` | 补 `source ∈ {manual,replenishment}`（默认 `manual`）+ `replenishment_request_no`（可空） |
| 状态 | 复用转单 `draft→submitted→approved→…`，不另起状态机 |
| 差异 | 要货量与实际配货量差异落 `transfer_order_line` 既有数量差，不新增列 |

不变量：
1. 要货不新起单据类型；审批、配货、收货链路全部复用 `transfer_order`。
2. `source='replenishment'` 只影响报表归集与自动生成入口，不改变单据语义。

#### 4.4.14 `store_calendar`（R1，薄）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` | FK | not null，与 `business_date` 联合唯一 | 挂 `location`（门店） |
| `business_date` | date | not null | 营业日（不是自然日，见 D-R17） |
| `open_time` / `close_time` | time | 可空 | 都空 = 24 小时营业；都填则 `open_time < close_time` |
| `status` | enum | `{open,closed,holiday}`，默认 `open` | `closed`=临时闭店；`holiday`=节假日 |
| `note` | text | 可空 | 闭店/节假日原因 |

不变量：
1. 营业日独立于自然日：`store_profile.day_cutoff_time` 决定交易归属的 `business_date`，本表只声明该日的营业时段与例外（D-R17）。
2. `status ∈ {closed,holiday}` 时 `shift_open` 拒绝建班次，除非带 `force=true` 并落审计（与 D-R18 手工开钱箱同口径）。
3. `(store_id, business_date)` 唯一：一天一条，不做时段多条。
4. 「今天能否开单」= `store_profile.status='active'` ∧ 本表当日 `status='open'`（无记录按 `open` 处理）；判定只在 `shift_open` 一处实现，不得在别处各算一遍（D-R21）。

#### 4.4.15 `store_cash_register`（R1，薄）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` | FK | not null | 挂 `location`（门店） |
| `code` | varchar(40) | not null，同店唯一 | 收银台编号（如 `POS-01`） |
| `device_id` | varchar(64) | 可空，`(store_id, device_id)` 唯一 | POS 设备标识；离线幂等键的组成（D-R7） |
| `status` | enum | `{active,inactive}`，默认 `active` | 停用不再被新班次引用 |
| `remark` | text | 可空 | |

不变量：
1. 停用只改 `status`，不删行：历史班次与交易仍需引用。
2. 同一收银台同一时刻只能有一个 `open` 状态的 `store_shift`（§4.4.2 不变量在本表侧的落点）。
3. `device_id` 是离线幂等键 (`store_id`,`device_id`,`local_seq`) 的一部分；未绑定设备的收银台不允许离线开单。

#### 4.4.16 `cash_drawer_session`（R1，薄）

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `store_id` / `shift_id` | FK | not null | `shift_id` 只允许关联 `open` 班次 |
| `opened_by_employee_id` / `opened_at` | FK / datetime | not null | 开钱箱人与时间 |
| `opening_float` | numeric(18,4) | not null，默认 0 | 备用金**派生快照**：由 `store_shift_declaration(type='start_amount')` 回填，不可独立录入（D-R22） |
| `closing_count` / `expected_cash` | numeric(18,4) | 可空（关账时填） | 实点现金 / 系统应有现金 |
| `status` | enum | `{open,closed}`，默认 `open` | |
| `forced_open` | bool | 默认 `false` | 非正常流程开箱 |
| `force_reason` | text | 可空，`forced_open=true` 时必填 | |

不变量：
1. 手工开钱箱（`forced_open=true`）必须写 `audit_log` 并填 `force_reason`（D-R18）。
2. 溢短（`closing_count - expected_cash`）只记录不调整账：差异进 `store_day_close._line` 与 `tasks`，与 D-R9 同口径。
3. `shift_id` 只能指向 `status='open'` 的班次；班次关闭后不得新开钱箱。

---

## 5. 关键建模决策（D-R1…D-R22）

| # | 决策 | 理由 |
|---|---|---|
| D-R1 | **门店不新建实体**：沿用 `location`，门店 = `location_type in ('site','warehouse')` + `warehouse_role='store'`（现有枚举），经营属性放 `store_profile`（1:1） | `location` 是账/地分离的事实源（`inventory_balance`、调拨、履约都引用它）；新建 `store` 表会制造第二个「地点」事实。**不建议**为此新增 `location_type='store'`——会牵动树规则与账务口径 |
| D-R2 | **POS 交易独立于 `sales_order`** | 即时结算、一笔交易多笔支付、含税口径、退货必须引用原交易、小票号与离线键、交易不可改只能冲正——这五条都与 `sales_order` 的可改、可拆、走履约链路的语义冲突 |
| D-R3 | **门店库存零新表**（v0.6 修订）：可售 = `stock_status='unrestricted'` 且 `stock_segment_type='owned'`；锁定 = `stock_status='blocked'`；**不扩 `stock_segment_type`** | `inventory_balance` 唯一键已含 `stock_status` 与 `stock_segment_type`；但后者枚举是**货权轴**（`owned` / `sales_order_line` / `supplier_consignment` / `customer_owned` / `supplier_custody` / `project_task`），且已被 `customer_consignment_service`、`inventory_reservation_service` 按值分支消费；「陈列/暂存」塞进去会污染语义。「可用/冻结」轴本来就有 `stock_status`，不需要新维度 |
| D-R4 | **促销 = 规则声明 + 纯函数求值 + 行级快照** | 三家的教训一致：促销逻辑一旦写成流程/代码分支就不可追溯。快照保证「事后复算得出同样的价」 |
| D-R5 | **修正 v0.2**：`promotion_rule` 预留 `concurrency_mode ∈ {exclusive, best_price}` + `priority`；一期只实现 `exclusive`（一行同时只命中一个促销），不做叠加与分摊 | 叠加需要「优先级 + 可否叠加 + 分摊」，无真实用例前是过度设计；但字段不预留，二期改模型就要动已落的交易快照（D365 三模式佐证） |
| D-R6 | **支付只登记不接网关**：`retail_payment` 存方式/金额/外部参考号，清结算在外部 | 支付网关涉及合规与资金，平台不该持有 |
| D-R7 | **离线幂等键** = (`store_id`, `device_id`, `local_seq`) 唯一 | Salesforce POS 的「离线模式」证明这是零售 POS 的硬需求；没有幂等键，补传必然重复扣库 |
| D-R8 | **修正 v0.2**：退货必须引用原交易行；**默认同店，跨店退货可配置且需权限**，退款行须与原支付行一一对应（v0.23 细化：`original_payment_id` 可回指，同一原支付行可被多次部分退，累计 ≤ 原支付金额，见 D-R82 / D-R85） | 防「无源退货」失真；但 Shopify 支持任意地点退换、国内多地政策鼓励「异地异店无理由退货」，一刀切禁止会变成死规则 |
| D-R9 | **日结差异不改交易**，只生成任务 + 调整凭证 | 与 P2「事件账为准」同源：已发生的交易是事实，差异是另一张凭证 |
| D-R10 | 数据范围复用**位置维度**；不新增 `store` 权限维度 | 现有维度体系已能按 `location` 收窄；新增维度会让权限矩阵翻倍 |
| D-R11 | **门店级价格管控模式**：`store_profile.price_control_mode ∈ {central, store_editable, store_range}`；`store_range` 需带 `min_margin` / `max_discount`；门店改价一律走 `change_request` 留痕 | 有赞「强管控 / 自定义价格 / 建议售价区间」三档 + 拉卡拉「改价开关 + 折扣上限」；美宜佳（弱管控）与超盒算（强管控）两极共存，硬编码必失败 |
| D-R12 | **门店负库存售卖走控制参数** `allow_negative_stock`（默认关闭，按 org / location 作用域解析）；**不落** `store_profile` / `store_stock_policy` 列（D-R21） | 银豹「0 库存销售管理」是国内默认可配项；写死「禁止负库存」会让新店与鲜食店无法营业。平台已有 `inventory_guard_service` 的参数解析，复用即单源 |
| D-R13 | **日清与临期分离**：日清 = 日清单据（清零 + 时段阶梯折价）；临期 = 批次效期 + 预警 + 折价；两者都落价格快照，**不引入算法** | 思迅「日清管当天必须卖完的货、临期管保质期内的货」双机制；钱大妈 19:00 起每半小时降一折；美团小象的临期算法属优化域 |
| D-R14 | **冻结 §10-Q1**：模型支持加盟（`franchise_type` 三态 + `price_control_mode` 三档 + `promotion_scope` 门店类型维度），**业务一期只做直营**，加盟结算（商品归属/毛利分成/账期）不做，单列 R7 评估 | 美宜佳（弱管控）与超盒算（强管控）两极都是真实商业模型，开关化才能同时覆盖；只建直营模型会让二期改门店属性、价格表维度、促销 scope、权限矩阵四处，且历史交易已落快照不可补算 |
| D-R15 | **冻结 §10-Q2**：线上**只作订单来源**。`retail_transaction` 增 `channel` + `external_order_ref`；线上单进既有 `sales_order` / `fulfillment_pickup`，不建购物车/详情页/内容/营销 | 国内 SaaS 的线上商城本质是私域营销产品，复杂度在装修、玩法、支付分账，与 6 子域几乎不重叠；我们已有订单与履约落点 |
| D-R16 | **冻结 §10-Q3**：**不自研 POS 前端**。交付 = 取价/建交易/离线补传三端点 + 幂等与审计规则；`store_cash_register` 只登记外部设备标识 | 海鼎/科脉/银豹把前端与硬件做成独立产品线；SAP 的切口正是「POS Data Transfer & Audit」；自研要背设备驱动、票据模板、离线库、多端更新四件事 |
| D-R17 | **营业日独立于自然日**：`store_profile.day_cutoff_time` 定义切点，交易**提交时冻结** `business_date`（唯一入口 `resolve_business_date(store, occurred_at)`）；班次、日结、门店库存作业全部按 `business_date` 归集 | 便利店/夜宵店的凌晨交易必须归前一营业日，否则日结永远对不平；`occurred_at` 只用于库存过账排序。**注：切点可配置已被美团结算时间（默认 00:00、建议设在闭店后）、银豹（初次日结默认 6:00）、思迅（营业日范围可配）、Square（账号级 start time）证实；默认值与门店画像见 D-R26** |
| D-R18 | **敏感操作审计清单**（落 `audit_log`，R4 硬验收）：手工改价、折扣超限、抹零、整单作废/冲正、手工开钱箱、挂单超时清理、无原单退货、跨店退货、盲关后补录声明、负库存售卖 | 防损是零售的真实成本项；国内 9 家中 7 家把「改价/作废/开钱箱」列为店长级权限；这些动作**不需要新对象**，但必须有「谁/何时/哪台设备/原值→新值」四要素 |
| D-R19 | **平台对象映射修正**：① 门店「税区」改为 `default_tax_classification_id`（平台无地域税区）；② 门店价**不新增价目表维度列**，而是往 `factor_catalog` 登记 `location` 因子 + 新建 `key_schema(code=store_item)`，价目行落既有 `rate_record.keys` | 实测：税只有 `tax_classification`（客户/供应商/物料**用途**轴）+ `tax_code` + `tax_rate`，无地域列；`rate_table` 只有 `owner_org_id`/`party_id`，没有 location 维度；现成 `key_schema` 只有 `[item_id]`、`[carrier_id,lane_id]`。走 factor/key_schema 能复用审批、生效期与价格快照；若给 `rate_table` 加维度列会分裂取价真源 |
| D-R20 | **迟到交易（离线补传）不回写已关班次**：交易按 `occurred_at` 归原 `business_date` 入账，但班次/日结**不重开**；班次已 `blind_closed/closed` 或日结已关时，入账后生成「日结后调整」凭证 + 待办任务（复用 D-R9 的差异口径），`/sync` 返回 200 + `settlement_posted=false` | 原 §6.1 把「班次已关」定为 400 `VALIDATION`（不可重试），与 D-R7「离线补传必须能入账」直接冲突。已发生交易是事实，不能被关账挡掉；差异必须另立凭证而不是回填历史 |
| D-R21 | **配置与口径只留一个落点**：① 负库存 → 控制参数 `allow_negative_stock`（不落 `store_profile` / `store_stock_policy` 列）；② 可售口径 = 平台常量 `unrestricted × owned` + `retail_availability_service` 唯一函数（不门店化）；③ 备用金事实源 = `store_shift_declaration(type='start_amount')`；④ `business_date` 唯一入口 `resolve_business_date(store, occurred_at)`，落盘即冻结；⑤ 条码真源 = `item_barcodes`；⑥ 门店补货/负库存策略走控制参数（不建 `store_stock_policy`） | 平台已有 `ControlParameterResolver` 解析 `PARAM_ALLOW_NEGATIVE`（`inventory_guard_service`），再在门店表写一列就是第二份开关；口径一旦门店化，日结、履约、可用量报表三处必然分叉；`items.barcode` 已是派生列（item-master I-35），双读必不一致 |
| D-R22 | **派生与快照不得当账**：① `cash_drawer_session.opening_float`、`store_day_close` 的 `*_by_tender` / `_line` 是关账时点**只读快照**，对外口径与凭证一律从 `retail_payment` 与声明表聚合；② `promotion_rule` 用 `rule_type` 枚举 + `params` JSON + `params_schema_version` + 求值器注册表，新增规则类型只注册、不改核心；③ POS 写端点必须复用 `action_executor` 的审计与只读剥离 | 双账最先在备用金、日结差异、促销复算三处暴露；规则类型若写成 `if rule_type == …` 分支，就把「元数据驱动」退化成「代码驱动」，二期加规则要改核心；绕过 `action_executor` 会丢掉 D-R18 要求的「谁/何时/哪台设备/原值→新值」四要素 |
| D-R23 | **现金收支明细（冻结前轮 open #1）**：R1 **不建表、不播种 `cash_movement_type`**；R4 与日结同批评估新增 `cash_drawer_movement`（本域第 21 张表，需单独批准）；**禁止复用 `retail_payment(direction='out')`**——`transaction_id` 必填且 direction 仅「收/退款」，把找零/存现/取现塞进支付会污染销售口径与退款一致性校验；R1 钱箱只记 `opening_float / closing_count / expected_cash` | Toast 把 Cash in/out、Payout、Cash drop、No sale 作为**独立于销售支付的现金分录**；D365 有 Float entry / Tender removal / Safe drop / Bank drop / Tender declaration，并支持安全柜配对流水。R1 验收（四态 + 盲关 + 现金盘点）不依赖现金流水，故延后；届时按 `tender_type` 同款做法新增 `locked` 枚举值即可，不改既有值 |
| D-R24 | **门店角色约束（冻结前轮 open #2）**：**不加 DB 触发器**；`location.warehouse_role='store'` 由门店域服务在创建/更新 profile 时断言；同时约定「`locations.warehouse_role` 变更必须走门店域服务」，服务须检查该地点是否已有 `store_profile` / 未关班次。升级条件：发现旁路写入（脚本/导入直接改 role）证据时，再补 `BEFORE INSERT ON store_profiles` + `BEFORE UPDATE OF warehouse_role ON locations` 双触发器 | SQLite 触发器只能抛 `IntegrityError` 文本、拿不到稳定错误码，且会拦截批量导入与测试造数；只加 INSERT 侧触发器仍可从 `locations` UPDATE 绕过，必须双触发器才闭环，成本大于收益 |
| D-R25 | **支付方式与可用性分层**：`tender_type` 唯一真源 = DB 枚举（`extensible`，门店新增需总部审核）；**不建门店支付方式表**，交易只存 `tender_type` 字符串；「某店/某台能用哪些方式、排序」属终端配置，不进入账务与对账口径 | D365 是「总部建方式 → 门店关联 → 收银台 payment profile 决定可用性」；Lightspeed 可自建并限定 outlet；Shopify 可加 custom method；Square SDK 为固定枚举。三者共同点：方式值域进账务，可用性只进前端 |
| D-R26 | **营业日切点默认值**：`store_profile.day_cutoff_time` 默认 `00:00`；夜场/24h 门店建议 `03:00`（闭店后）或 `06:00`；**禁止全局统一硬编码**，产品文案给出推荐值，交易提交时冻结 `business_date`（D-R17） | 美团结算时间默认 `00:00` 且建议设在闭店后；银豹初次日结默认从 6:00 起算（可改 0 点）；思迅可配「营业日范围」（示例 17:00–次日 16:59）；Square 为账号级 start time。切点无行业唯一值，按门店画像确认 |
| D-R27 | **跨店退货默认策略（细化 D-R8；v0.23 按 D-R85 修订）**：退货单存 `original_store_id`（原交易门店快照），**不另设 `stock_store_id` 列**——库存归属 = 退货门店 `store_id`（本店入库）；跨店需开关 `retail.return.cross_store` + 权限 `retail:return_cross_store` + 审计；退款入本店班次、税务按原行 `tax_code_id` 快照；不直接改原店库存 / 已日结快照（原店已日结 → 调整任务）；退款走原支付方式（`same_as_original`） | Shopify 默认 Restock at this location（可关）；D365 可任意门店退、return location 由 info/reason code 决定并可 block inventory；有赞「自动退回=按数量原路退回原仓库」（仓库口径）。国内「A 店买、B 店退」的门店归属无官方公开资料，故默认本店 + 跨店权限最不阻断业务 |
| D-R28 | **现金溢短阈值与审批**：`expected_cash / closing_count / diff` **只记录**；新增控制参数 `retail.cash_variance_threshold`（org / store 作用域，默认 20 元，可按门店等级 20/50/100）；现金差异绝对值超过阈值时要求店长审批 + `reason_code`，落 `audit_log` + `tasks`，**不自动调账、不回写交易**；日结前校验「全部班次已交班」 | Toast Over/Short Max 超阈值须经理批准才能关钱箱；D365 statement/closing 参数校验；Xstore 不平衡须选原因/备注；海鼎对账单审核后不可修改；客如云全部设备交班后才能关账 |
| D-R29 | **促销裁决与折扣分摊（细化 D-R5）**：一期 `concurrency_mode='exclusive'` + `priority`（小者先）；确定性 tie-breaker = `priority` → 折扣金额降序 → `rule_id` 字典序（同输入必得同结果）；二期 `best_price` 沿用同一全序。订单级折扣**必须按行拆分**落 `retail_transaction_discount`（`line_no` 必填，每行一条），分摊按行金额权重、尾差给金额最大行；**不新增分摊表** | D365 三件套（priority + exclusive/best price/compound）；SFCC 硬编码排序（exclusivity → rank → 类型 → 金额 → ID）；Oracle ORMS 平局按 priority + 字母序；Oracle AP 并列随机选一个（反例：不可对账）；Shopify `discount_allocations`；SAP OPP 交易级优惠按行摊 |
| D-R30 | **离线只做基础收银（细化 §6.1-5 / D-R20）**：离线白名单收窄为「缓存价快照成交 + 现金/预授权支付 + 引用本地已有交易的退货 + 盲关」；**离线不做促销新求值、不核销优惠券**；恢复后成交价即权威，不重算不补差；仅当服务端重算与成交价不一致时落 `source='adjustment'` 折扣行 + 待确认任务（阈值可配），禁止回改已成交金额；R4 必须跑「断网 → 改价 → 恢复」自测 | Shopify 离线禁用折扣码与退换货；Xstore 离线仅基础收银/退货且所有离线交易须审核后才可关店；D365 离线库只同步价格/折扣/配置、回传后过账。本轮未检索到任何厂商描述「恢复后按新价重算补差」 |
| D-R31 | **可营业判定与现金合计各留一个函数**：① `is_store_open(store_id, at)` 唯一判定（`store_profile.status` ∧ `store_calendar.status` ∧ `day_cutoff_time` 归属），开班（R1）与建交易（R4）共用；R2 `retail_availability_service` 只做商品可售，不重复查门店状态；② `cash_totals(shift_id)` / `day_totals(store_id, business_date)` 唯一现金聚合（备用金 + 现金收付净额 + 声明合计 + 差异），钱箱关箱（R1）与日结（R6）共用，`store_day_close.*` 只是关账时点快照。**禁止服务内各自 `SELECT SUM` 聚合** | 与 D-R21「口径只留一个落点」同源；当前实现已有偏差：`StoreShiftService.open_shift` 内嵌 `_calendar_status`、`CashDrawerService._expected_cash` 为私有聚合，R6 日结若自算就是第二份口径（见 §12.7.1 D-1/D-2） |
| D-R32 | **动作 / 守卫 / 权限三件套必须同时登记**：每个可写动作在 YAML 同时声明 `actions[]`（`action_ref` + `authorization.permission`）与 `guards[]`（`name` + `actions` + `params`），guard 实现注册进 `meta/core/guard_registry.py` 的 `GUARDS`；只写 Python 服务不登记 = 未完成（前端无按钮、权限不生效、审计缺 action 维度） | 平台 `declaration_gate` 与 `action_executor` 都以 YAML 声明为真源；寄存 `receipt.create_vendor_return`、`work_order` 的 `guards` 块是既有范式。R1 现在只有服务层，属半成品（§12.7.1 D-4） |
| D-R33 | **枚举三处一致**：唯一真源 = DB `enum_types`（v561 seed）；YAML `enum_values` 只供 UI 展示；DDL CHECK 只作最后防线。新增 R1b 测试 `test_retail_enum_consistency.py`：YAML code 集合 == seed 值集合 == CHECK 集合（`tender_type` 为 `extensible` 且无 CHECK，只校验前两者）。新增枚举只允许「seed 加值 + YAML 加展示项」同步改，禁止只改一处 | 当前 9 类枚举分散在三处：`store_profiles.yaml` 等 `enum_values`、`v561` seed、建表 CHECK；`schema_lint` LINT-2 只查「引用了 DB 枚举就必须播种」，不查 code 集合相等，漂移会静默放行 |
| D-R34 | **金额与派生字段只读**：交易头 `gross_amount / discount_amount / net_amount / tax_amount / rounding_amount / paid_amount / change_amount`，交易行 `line_gross / discount_allocated / line_net / tax_amount`，钱箱 `opening_float / expected_cash`，日结 `*_amount / *_by_tender / diff_*` 一律 `readonly_always`；计算归属：取价/促销 → `retail_pricing`，交易汇总 → `retail_transaction_service`，支付/找零 → `retail_payment` 聚合，现金 → `cash_totals`。POS payload 只允许数量、单价（手工改价需审批）、商品/条码/单位、支付明细 | 若金额字段可被 POS 写入，`action_executor` 不会剥离，金额恒等式与幂等重放都失去防线；当前交易头/行金额字段**尚未标只读**（§12.7.1 D-3），R4 落地前必须补 |
| D-R35 | **状态机只能有一张表**：每个状态机在服务模块内维护唯一 `TRANSITIONS` 映射 + 唯一 `_transition()`；guard、API、任务读同一张表；一期 4 个状态机——`store_shift.status`（已实现）、`retail_transaction.status`、`retail_transaction.posting_state`、`store_day_close.status`（退货状态并入交易终态，不另立机器）。禁止在端点/任务里写 `if status == ...` 分支 | `store_shift` 已按此实现（`_transition` + `ACTIVE_STATUSES`）；若 R4/R6 各自散写分支，同一非法流转会在三处给出不同错误码，前端也无法从元数据渲染可用动作 |

---

## 6. 与既有模块的接口（禁止新建执行引擎）

| 接口 | 方向 | 约束 |
|---|---|---|
| 库存 | POS 交易 → `inventory_issue`/`inventory_transaction` | 必须走既有过账服务，**不允许直接改 `inventory_balance`** |
| 价格 | POS/价签 → `pricing_api` | 促销求值结果作为「成交价」输入，不绕过定价服务 |
| 履约 | 门店发货/BOPIS → `fulfillment_order` / `fulfillment_pickup` | POS 不发起履约；履约不读写 POS 交易 |
| 任务 | 盘点差异、日结差异、退货审批 → `tasks` | 用 claim 策略 + SLA，不新建「异常池」 |
| 事件 | 全部动作 → `state_changed` + `changed_fields` | 不新增事件类型族 |
| 权限 | 收银员 / 店长 / 区域经理 | 用 `permission_set` + 位置维度，不硬编码角色名 |

### 6.1 POS 集成契约（对外唯一入口）

> D-R16 的落地物就是本节：平台只暴露下面这组端点，前端（外部 POS / 自助收银 / 移动收银 / 安卓秤）按契约对接，平台不提供任何界面。

> **端点清单真源（D-R96，v0.27）**：`meta/api/retail_api.py` 注册路由为唯一真源；
> 完整契约见 `docs/api/retail-pos-openapi-draft.yaml`，由 `meta/tests/api/test_retail_api_contract.py`
> 做路径 / 方法漂移门禁（漏登记或多写路径即失败）。

| 端点 | 方法 | 幂等键 | 用途 | 关键返回 |
|---|---|---|---|---|
| `/retail/availability` | GET | 无 | 门店可售量（只读投影，unrestricted + owned） | `items[].on_hand/reserved/available` |
| `/retail/stores/{id}` | GET | 无 | 门店经营属性 + 当前可营业判定 | `profile`、`store_open` |
| `/retail/prices` | GET | 无（纯读） | 门店取价 + 促销命中预览（`store_id` + `item_ids`，可选 `at`；原 `/price-eval` 草稿路径作废） | `items[].unit_price/price_source/promotion_hits` |
| `/retail/transactions` | POST | (`store_id`,`device_id`,`local_seq`) | 建交易；重复键返回**已存在的原交易**（200，非 409） | `transaction_id`、`receipt_no`、`posting_state` |
| `/retail/transactions` | GET | 无 | 按 `member_ref` 反查原单（R-14 只读，可选 `store_id` / `limit`） | `transactions[]` |
| `/retail/transactions/{id}` | GET | 无 | 读交易回执（头 + 行 + 支付 + 折扣） | 交易快照 |
| `/retail/transactions/{id}/sync` | POST | 逐条同键 | 迟到交易同步：推进过账状态、回执 `settlement_posted`，不改金额 | 交易回执 |
| `/retail/returns` | POST | (`store_id`,`device_id`,`local_seq`)，与交易共用序列空间 | 建退货单（V1–V11；免审直通 / 否则待审） | `return_id`、`status`、`approval_required`、`reasons`、`refund_total` |
| `/retail/returns/returnable-lines` | GET | 无 | 可退量投影（`store_id` / `transaction_no` / `original_line_ids`） | `sold_qty/returned_qty/returnable_qty/remaining_net/window_ok/price_adjust_window_ok` |
| `/retail/returns/{id}` | GET | 无 | 退货单快照（头 + 行 + 逐 tender 退款汇总） | 退货快照 |
| `/retail/returns/{id}/post` | POST | 同退货单幂等 | 过账：二次校验可退量 + 处置落账 + 退款支付行 | 过账结果 + `stock_doc_refs` |
| `/retail/returns/{id}/reverse` | POST | 同退货单幂等 | 冲正：新建冲正单并置原单 `reversed`（草稿库存单据 `cancelled`） | 冲正结果 |
| `/retail/day-close` | POST | (`store_id`,`business_date`) 幂等到单 | 取 / 建日结单并返回快照 | 日结快照 |
| `/retail/day-close/{id}` | GET | 无 | 读日结快照 + blockers + 迟到交易数 | 日结快照 |
| `/retail/day-close/{id}/reconcile` | POST | 幂等 | 重算期望 / 声明 / 差异（`closed` → 409） | 日结快照 |
| `/retail/day-close/{id}/close` | POST | 幂等 | 关账：前置守卫通过后置 `closed` + 差异任务 | 日结快照 |
| `/retail/day-close/{id}/payments` | GET | 无 | 按 `tender_type` 下钻支付行 / 交易 / 抹零 / 退款 | 下钻明细 |

**错误分类**（前端必须按类处理，不得一律重试）

| 类 | HTTP | 含义 | 前端动作 |
|---|---|---|---|
| `VALIDATION` | 400 | 金额恒等式不成立、商品不在门店范围、称重商品缺 PLU、**在线**交易落在已关班次 | 修正后重提，**不可重试同报文**；离线补传的迟到交易不在此列，按 D-R20 返回 200 + 调整凭证 |
| `CONFLICT` | 409 | 同幂等键但内容不一致、跨店退货未授权、价格快照版本过期 | 人工介入 / 重新取价 |
| `TRANSIENT` | 503 | 过账服务繁忙、DB 瞬时不可用 | 指数退避重试（同键安全） |
| `AUTH` | 401/403 | 权限或数据范围不足 | 提示店长授权 |

**约束（这些是契约的一部分，不是建议）**

1. **促销只在服务端求值**（D-R4 / SAP OPPS 单真源）：前端提交的是 `rule_id + rule_version + tier_index` 引用，**服务端重校验并自行计算金额**；不信任前端传来的折扣金额。
2. **前端不缓存价格作为成交依据**，只缓存「最近下发的价格快照包」（由 `/retail/price-eval` 批量模式生成，不新增端点）；联网时必须重取。
3. **离线动作白名单**：允许 开班次、开单、现金/已离线授权的支付登记、引用本地已有交易的退货、盲关；**不允许** 审批、日结关账、价格与促销维护、跨店退货、无原单退货（与 D365「按操作声明在线/离线可用性」同源）。
4. **过账时序**：库存过账按 `occurred_at` 排序，接收按 `submitted_at`；同秒冲突按 (`device_id`,`local_seq`) 定序。
5. **离线差额处理（设计推断，需自测）**：恢复后若服务端重算价与离线成交价不一致，**不修改已成交金额**，而是落一条 `adjustment` 折扣行并在任务池生成待确认项；差异超阈值（可配）转人工。**此条未在厂商公开文档中找到对应做法，属我们的设计推断，R4 必须先跑离线场景验证。**
6. **审计**：四个写端点每次调用都写 `audit_log`（`device_id` + 操作人 + `request_id`），敏感动作另按 D-R18 清单加记原值/新值。
7. **迟到交易（D-R20）**：离线补传成功但班次已 `blind_closed/closed` 或日结已关时，接口仍返 200（`settlement_posted=false`），系统在后台生成「日结后调整」凭证 + 待办任务；**禁止**把已关班次改回 open，也禁止把交易塞进 `day_close` 的历史汇总。

---

## 7. 分期与硬验收

| 期 | 内容 | 硬验收（不满足不算完成） |
|---|---|---|
| **R0** | 边界冻结：域/子领域/对象清单/不采纳清单定稿 | ① §10 三问按建议冻结为 D-R14 / D-R15 / D-R16；② 18 个对象组（20 张本域新建表；#20 `item_barcodes` 已落地、#6 走控制参数不建表）与 3 个只读投影、§8 不采纳清单逐条确认；③ §4.4 字段草案与状态机进入 schema 设计评审并通过；④ §6.1 端点清单与错误分类经外部 POS 厂商确认可达；⑤ **retail 域注册**（`layering_baseline` 的 `domains.order` + 子包映射）且 `unclassified_policy=fail` 不报错 |
| **R1** | 门店与班次（对象 1–5、21） | ① 门店可被 `inventory_balance`/调拨/履约引用且不新增地点表；② 营业时段可解析出「此刻是否营业」；③ 无门店不能开班次；④ 班次关闭必须有现金盘点；⑤ 班次四态 `open/suspended/blind_closed/closed` 可流转，盲关先释放收银台、后补声明；⑥ 「声明起始金额 / 支付方式声明 / 关账算溢短」是三个独立动作；⑦ 备用金定额在门店配置层，班次只能引用不能改写 |
| **R2** | 门店库存作业（对象 6–8、20，复用既有单据与参数） | ① 余额唯一键不变；② 门店收货/盘点/调拨全部走既有服务；③ 盘点差异过账必须生成 `tasks`（`origin_key=inventory_count:<id>`，差异凭证仍是差异调整单），不允许只调账不建任务；④ 可售量 = 余额 − 预占 − 锁定，口径只有一处；⑤ 称重商品无 PLU 不能开单；⑥ 一品多码共用一份库存；⑦ 散/提/箱三包装下余额与成本只按 `base_uom` 记账 |
| **R3** | 价格与促销（对象 9–13、22） | ① 同一行同一时刻只有一个生效价；② 促销命中结果必须写行级快照；③ 调价与促销生效走审批 + 时间窗，不靠后台作业「改价」；④ 促销下线后自动回落常规价；⑤ 时段阶梯折价按「经过分钟数」自动降档，并在交易行留下命中档位；⑥ 门店改价受 `price_control_mode` 约束（三档）并留痕 |
| **R4** | POS 交易（对象 14–17） | ① (`store_id`,`device_id`,`local_seq`) 唯一且重复补传不重复扣库；② 交易只可冲正/退货，不可改；③ 多笔支付合计 = 应收；④ 交易与 `sales_order` 无隐式耦合；⑤ 离线序号必须落盘（进程重启不回零）；⑥ 交易审计可追溯（谁、何时、哪台设备、哪条规则）；⑦ 迟到交易（班次已关 / 日结已过）仍返 200 且 `settlement_posted=false`，只生成日结后调整 + 待办，禁回改（D-R20 / D-R48） |
| **R5** | 退货换货（对象 18） | ① 有原单退货行必须引用原交易行；无原单走例外通道 + 审批（D-R80）；② 退款行 = `retail_payments(direction='out')` 1:N，`original_payment_id` 可回指原支付行，原路退款 tender 一致、override 必审批 + 权限（D-R82）；③ 跨店退货**默认拒绝、可配置开启且需权限 + 审计**，资金归本店班次 / 库存回本店 / 税务按原店税码（D-R85）；④ 可退量以 `v_retail_returnable_lines` 为准、不存已退量，头 / 行 / 支付行三账相等（D-R81 / D-R88）；⑤ 处置意图唯一走 `inventory_disposition`，回库复用 `receipts` / `inventory_issues` 且幂等（D-R84）；⑥ 换货 = 退货单 + 新交易 1:1，`refund_total` 只记净退（D-R83）；⑦ 已过账只可冲正（`reversal_of_return_id` / `reversed`）；⑧ `is_offline=true` 一律待审（默认 `retail.allow_offline_return=false`）；退货计入发生日、不回写已日结原店（D-R85 / D-R86） |
| **R6** | 日结对账（对象 19） | ① 差异只生成任务与既有调整单据，不改交易 / 支付 / 班次；② 关账后已存在交易 / 支付 / 班次只读（迟到交易不回写快照）；③ 日结期望合计与支付行净额逐 tender 对平（现金不含备用金）；④ 日结按支付方式归集，差异可下钻到支付行与具体交易；⑤ 抹零 / 退款差异可定位到单据；⑥ 全部班次 `closed` 且各有唯一已关箱记录 + 期望非零 tender 均有声明才能关账；⑦ `posting_state ∈ {pending, failed}` 在途交易阻断关账并产出任务；⑧ `close` 幂等、重复不重复建任务，`closed` 不重开；⑨ 日结现金差异 = Σ 钱箱溢短 − 迟到现金净额（`day_totals` 交叉断言）；⑩ 串账（`tender_mismatch`）可自动分类 |

> 会员/储值/礼品卡、线上商城前端、配货补货算法：**不在 R1–R6**，另立期次评估。

### 7.1 决策 → 期次映射（防「决策悬空」）

| 期次 | 必须落地的决策 | 不在本期落地但**字段/契约必须预留** |
|---|---|---|
| R0 | D-R14 / D-R15 / D-R16 冻结；D-R1 / D-R3 复核 | — |
| R1 | D-R11 价格管控三档；D-R17 营业日切点；D-R18 班次与钱箱相关审计项 | `franchise_type`（R1 建字段，R7 才用结算语义） |
| R2 | §4.3 商品主数据扩展（称重 / PLU / 一品多码 / 多包装层级）；D-R12 负库存策略 | `item_barcode` 的秤码类型（先建码型，不接秤） |
| R3 | D-R5 促销并发字段与 `exclusive` 实现；D-R13 日清与临期分离 | `concurrency_mode='best_price'`；`promotion_scope.member_tier` / `promotion_rule` 的 `member_price` / `retail_transaction.member_ref`（只建值，数据源待会员域）；`retail_price` 不建表，走 D-R19 的 factor/key_schema |
| R4 | D-R2 / D-R6 / D-R7；D-R18 交易侧审计项（改价、超限折扣、作废、抹零、开钱箱） | `channel='marketplace'`（只建值） |
| R5 | D-R8（默认同店、跨店可配 + 权限）；D-R18 退货侧审计项；D-R80–D-R90（无单例外 / 可退量投影 / 退款支付行 / 换货组合 / 处置意图 / 跨店三归属 / 离线收紧 / 商品可退 / 退款上限 / 期限价保 / 成本边界） | 线上单退货引用口径（R5 开工前定）；退款支付行失败重试状态、一退多新交易（二期） |
| R6 | D-R9（差异不改交易）；D-R58–D-R69（快照唯一落点 / 状态唯一 / 期望口径 / 声明口径 / 外部边界 / 班次边界 / 差异出口 / 在途阻断 / 差异审批 / 终态 / 幂等 / 下钻） | 渠道账单对账（R6.1 / R7）；`cash_drawer_movement`（D-R23，若 R6 评审通过再单列迁移） |

反向检查（每条决策都必须有唯一归属期）：D-R1→R0/R1，D-R2→R4，D-R3→R0/R2，D-R4→R3，D-R5→R3，D-R6→R4，D-R7→R4，D-R8→R5，D-R9→R6，D-R10→R1，D-R11→R1，D-R12→R2，D-R13→R3，D-R14→R0，D-R15→R0/R4，D-R16→R0/R4，D-R17→R1，D-R18→R1/R4/R5，D-R19→R0/R3，D-R20→R4/R6，D-R21→R1/R2/R4，D-R22→R1/R4/R6；D-R23–D-R35→R1/R3/R4/R6（见 §4.4 / §12.7）；D-R36–D-R41→R3；D-R42–D-R57→R4；D-R58–D-R69→R6；D-R70–D-R79→R6；D-R80–D-R90→R5。

---

## 8. 明确不做（连同理由）

| 不做 | 理由 |
|---|---|
| POS 硬件驱动、票据打印、钱箱硬件对接 | 属于终端工程，平台只到「交易与钱箱记录」 |
| 支付网关与清结算 | 合规与资金边界，只登记外部参考号 |
| 会员营销云 / 积分引擎 / 优惠券发行 | 营销域独立，零售一期只需「会员标识」字段预留 |
| 商品设计/PLM、供应商协同 | 属 `items` 与采购域，已有能力 |
| 配货与自动补货算法（RA 类） | 需要预测与网络优化，属供应链计划；一期只做「要货单」 |
| 离线多端冲突合并（同一单被两台设备改） | 零售 POS 天然「一单一次提交」，冲突合并是伪需求 |
| 门店级多币种结算 | 单币种 + 税区即可；多币种属财务域 |
| 电子秤价格下发 / 秤端价格表同步 | 秤是终端设备，价格权威在服务端；平台只提供取价端点，不下发设备价格表（D-R16） |
| 削价签 / 电子价签（ESL）打印与下发 | 属终端与硬件生态；平台只保证「同一时刻只有一个生效价」这一数据前提 |
| 联营分账 / 加盟资金结算 | 涉及资金合规与账期，属财务与结算域，单列 R7 评估（D-R14） |
| 分部位拆解（整猪 → 部位）与组合商品 BOM 拆分 | 属加工/拆解与物料转换，不是零售交易；如需要走 `item` 转换单据 |
| AI 秤图像识别（识别商品/数量） | 计算机视觉产品，与交易记录无关；只影响前端录入方式 |
| 远程值守 / 智能巡检 / 能耗监控 | 属门店运营 IoT，与 6 子域无交集（国内研究中的「合并表达」项） |

---

## 9. 风险与外部对标要点

1. **「门店不是仓库」的度**：门店有陈列/暂存/试穿/破损，若强行映射成仓库库位会产生大量伪库位。v0.6 口径只用 `stock_status`（可用/冻结）表达可售，**不扩 `stock_segment_type`、不引入门店库位树**；若后续确需「陈列区/后仓」物理拆分，另立 `storage_section` 维度并重新评估 `inventory_balance` 唯一键（见 D-R3）。
2. **价格快照的存储成本**：促销价必须快照，但快照会放大交易表；建议快照只存「成交价 + 命中规则 id + 规则版本」，不存整条规则。
3. **离线补传的顺序**：离线期间可能发生「先卖后盘」，补传后盘点结果会失真。建议离线交易带 `occurred_at`，库存过账按 `occurred_at` 排序而非接收时间。
4. **日结与财务期间**：日结不是财务关账，不要复用 `payroll_period`/财务期间语义，避免第二套关账口径。
5. **一品多码的盘点口径**：多码共用一份库存会让「按条码盘点」产生歧义，盘点与报损必须按物料而不是按条码，否则同一商品在两张单里被算两次。
6. **时段折价的跨档结账**：阶梯折价按行命中档位，同一笔交易的不同行可能落在不同档（跨档瞬间），快照必须按行记录档位而不是按单记录。

---

## 10. 三个问题的建议（v0.2 新增，确认后冻结为 D-R14…D-R16）

> 依据：国内 9 个样本（海鼎 / 多点 / 思迅 / 科脉 / 银豹 / 有赞 / 微盟 / 美宜佳 / 钱大妈）+ 海外 5 个样本。每条给「推荐 / 依据 / 不选的代价 / 对分期的影响」。

### Q1 业态范围：是否含加盟？

**推荐：业务只做直营连锁；模型必须支持加盟，但不做加盟结算。**

- 落地：`store_profile` 增 `franchise_type ∈ {direct, franchise, joint}` 与 `price_control_mode`（D-R11），不新增门店实体。
- 依据：国内两极都真实存在——美宜佳「三不做」让加盟商自主调商品结构与促销；超盒算反过来「定价权在总部、不许自发促销」。有赞把它做成「按门店开启自定义价格 + 建议售价区间」，拉卡拉做成「门店改价开关 + 折扣上限」。四家都是**开关**，没有一家用两套模型。
- 不选的代价：只建直营模型，二期接加盟要同时改门店属性、价格表维度、促销适用范围、权限矩阵四处，且交易行已落价格快照，历史无法补算。
- 分期影响：R1 增两个枚举字段（不新增对象）；R3 的 `promotion_scope` 增「门店类型 / 门店清单」维度；加盟结算（商品归属、毛利分成、账期）单列 R7，不做。
- 附加约束（美宜佳配货争议的教训）：总部下发的任何指令（价格、促销、订货上限）必须可配置、可审计、可关闭，且对门店可见。

### Q2 线上边界：只作订单来源，还是建商城前端？

**推荐：只作订单来源。**

- 落地：`retail_transaction` 增 `channel ∈ {pos, online_pickup, marketplace}` 与 `external_order_ref`；线上单进入既有 `sales_order` / `fulfillment_pickup`，零售模块只负责门店侧取货与落账，不建购物车、商品详情、内容与营销页。
- 依据：国内 SaaS 的线上商城（有赞/微盟/银豹小程序）本质是私域营销产品，复杂度在内容装修、营销玩法、支付与分账，与本模块 6 子域几乎不重叠；多点/海鼎也把线上视为渠道接入。我们已有 `sales_order` + `fulfillment_*` 正是订单来源的落点。
- 不选的代价：会把零售一期拖成电商平台，同时与营销域、支付域、内容域冲突，交付面成倍放大。
- 分期影响：R4 只加两个字段，不新增对象；R5 需在开工前定一条：线上来的退货引用「原交易行」还是「线上订单行」。
- 一个国内特有的线上规则提前记录：网单「称重退差」（按实际称重多退少补）属 R5 退款行规则，不是促销。

### Q3 终端边界：POS 前端自研，还是只做后端？

**推荐：只做后端 + 对外 POS 集成契约，不自研 POS 前端。**

- 落地：交付物 = 三个端点（取价/促销求值、建交易、离线补传）+ 幂等与审计规则；前端由外部 POS / 自助收银 / 移动收银 / 安卓秤对接；`store_cash_register` 只登记外部设备标识。
- 依据：海鼎（PC/自助/移动/AI 秤）、科脉（安卓收银机/平板/分拣秤）、银豹（云 POS）都把前端与硬件做成独立产品线；SAP 的切口正是「POS Data Transfer & Audit」——总部只接交易与审计，不碰终端。硬件驱动、票据模板、离线本地库是三条长期负担。
- 不选的代价：自研前端要背设备驱动、打印模板、离线数据库、多端更新四件事，任何一件都会拖住 R4。
- 分期影响：R4 验收从「有收银界面」改为「外部 POS 可完成一笔含促销、多支付、离线补传的交易」；R1 收银台改为登记设备；R6 日结仍由我方出（对账在服务端）。
- 一个前提：既然是外部前端，**促销求值必须由服务端返回**（SAP OPPS 单真源），前端不得自算促销，只能落账。

### 冻结建议

三问若按上确认，建议直接冻结为 **D-R14（模型支持加盟、业务只做直营、结算不做）/ D-R15（线上只作订单来源）/ D-R16（不自研 POS 前端）**，并按本节改写 R1–R6 验收口径。若 Q1 选「一期就含加盟」，则 R3 促销 scope 与 R1 价格管控必须先做，且 R7 结算同期插入，整体顺延。

---

## 11. 开放问题与下一步

### 11.1 研究缺口状态（v0.9：5 条收口 / 2 条部分收口）

| # | 缺口 | 状态 | 结论与落点 | 仍需验证 |
|---|---|---|---|---|
| 1 | SAP OPPS 多活动裁决细节 | 部分收口（中） | SAP Help 需登录，仅取得第三方计算流程（行级先算、交易级后算、sequence 全序、交易级按行摊）；可复制语义改用 D365 / SFCC / ORMS 的确定性全序 → **D-R29** | 二期做 `best_price` 前需 SAP 顾问确认 sequence 与比较对象 |
| 2 | D365 跨店退货权限与库存归属 | **已收口（高）** | 可任意门店退；return location 由 info/reason code 决定，可 block inventory → **D-R27** 默认本店入库 + 跨店权限 | 折价/报损的财务承担属业务政策 |
| 3 | 海鼎 / 多点数据模型字段 | 部分收口（中低） | 银豹 / 思迅高置信：PLU 5 位且可空、称重金额 2 位/重量 3 位、`factor=小单位数量/大单位`；海鼎仅第三方手册；多点无公开资料 → §4.3 按银豹/思迅定 | 多点 / 客如云仍缺 |
| 4 | 有赞「建议售价区间」粒度 | **已收口（高）** | SKU 级、空=不限、越界保存报错；一期维持门店级上下限（`min_margin_pct / max_discount_pct`），SKU 级区间留 R3 用 `rate_record` 键扩展，不建表 | — |
| 5 | 跨店退货库存归属与损耗承担 | **已收口（中高）** | Shopify 默认退货店 restock；有赞原路退回原仓库 → **D-R27** | 损耗承担需业务拍定 |
| 6 | 营业日切点厂商口径 | **已收口（高）** | 美团默认 00:00（建议闭店后）、银豹默认 6:00、思迅可配营业日范围、Square 账号级 → **D-R26** | 具体门店画像需业务确认 |
| 7 | 离线价格快照 + 恢复后差额 | 部分收口（中） | Shopify / Xstore 证明离线收窄 + 回传审核，无厂商描述「重算补差」→ **D-R30** 收窄白名单、成交价权威 | R4 必须自测「断网 → 改价 → 恢复」 |

### 11.2 待业务裁决（v0.9：给出建议默认值，确认后冻结）

1. **营业日切点**：建议默认 `00:00`；夜场 / 24h 门店设 `03:00`（闭店后）；不全局统一 → D-R26。
2. **跨店退货**：建议默认本店入库 + `retail.return.cross_store` 权限 + 本店→原店调拨差异 → D-R27。
3. **现金溢短阈值**：建议默认 20 元，按门店等级 20/50/100；超限店长审批 + `reason_code` → D-R28。
4. **负库存**：建议默认关闭；鲜食 / 日配按门店白名单参数开启（D-R12，不变）。
5. **离线促销**：建议离线不做促销求值、不核销优惠券 → D-R30。

### 11.3 下一步（R0 交付物）

1. **schema 骨架**：按 §4.4 的 16 节字段（含 4.4.10 / 4.4.11 / 4.4.13 三节「复用 / 参数-不建表」说明、4.4.14–4.4.16 三张 R1 薄表），在 `meta/schemas/` 起草 18 个对象组 / 20 张表的 YAML（先骨架 + 唯一键 + 枚举，不写迁移）。
2. **POS 契约**：把 §6.1 四个写端点整理成 OpenAPI 草稿，交 1–2 家外部 POS 厂商确认可达性。
3. **字段评审**：以 §4.4 的「不变量」逐条过评审，重点三条——交易 `posted` 不可变、班次 `blind_closed` 释放收银台、退货累计量约束。
4. **样本画像**：取 3 家直营门店（标准超市 / 便利店 / 生鲜）画「一天的业务流」，用来验证 R1–R6 的期次切分是否成立。
5. **域注册**：在 `meta/tests/layering_baseline.json` 的 `domains.order` 增 retail 域代码，并补 `subpackage_domains` 映射（现为 D01–D10 + X1/X3 + P01–P06，`unclassified_policy="fail"`）；同时登记菜单层级前缀、权限维度复用 `location`。**此项未完成时 R1 任何新模块都会分层检查失败。**

> R0 状态（v0.9）：上述 1–5 已落地（20 张表骨架、POS OpenAPI 草案、字段评审、三店画像、D11 域/层/前缀登记）；R1 迁移 `v560`/`v561` 与服务层已提交。

### 11.4 本轮（v0.9）研究结论

> 全文与来源：[research-retail-head-products-r2-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-head-products-r2-2026-12-14.md)

| 主题 | 新增证据（样本） | 对 spec 的修改 |
|---|---|---|
| 现金收支 | Toast 独立现金分录（Cash in/out、Payout、Cash drop）；D365 Float entry / Tender removal / Safe drop / Bank drop | D-R23：R1 不建表、不播种；R4 评估 `cash_drawer_movement`；禁止复用 `retail_payment` |
| 支付方式 | D365 总部建 → 门店关联 → 收银台 profile；Lightspeed 自建限 outlet；Square 固定枚举 | D-R25：值域进 DB 枚举，可用性不进账务，不建表 |
| 营业日切点 | 美团 00:00 可配（建议闭店后）；银豹默认 6:00；思迅营业日范围；Square 账号级 | D-R26：门店级配置，默认 00:00 / 夜场 03:00 |
| 离线 | Shopify 离线禁折扣码；Xstore 离线须审核后才可关店；D365 离线只同步配置 | D-R30：离线不做促销求值，成交价权威，不补差 |
| 跨店退货 | Shopify 默认退货店 restock；D365 return location 由 info/reason code 决定；有赞原路退回原仓库 | D-R27：默认本店入库 + 跨店权限 + 本店→原店调拨差异 |
| 现金溢短 | Toast 阈值 + 经理批准；D365 statement 校验；Xstore 必填原因；海鼎审核后不可改；客如云全设备交班才可关账 | D-R28：控制参数阈值 + 审批 + `reason_code`，只记录不调账 |
| 促销裁决 | D365 三模式；SFCC 硬编码排序；Oracle ORMS / AP；Shopify allocation；SAP OPP 按行摊；有赞/美团互斥表 | D-R29：`priority` + 确定性 tie-breaker；折扣按行分摊（复用 `line_no`） |
| 国内主数据 | 银豹 PLU 5 位、重量 3 位/金额 2 位；思迅多包装 `factor` 方向 | §4.3 字段粒度确认；SKU 级建议售价留 R3 |

> 诚实标注：SAP 原文、多点/客如云数据模型、「恢复后补差」三项仍无一手证据，见研究文档 §10，不当作已确认事实。

---

## 12. 实现方案（v0.6 新增）

### 12.1 批次与迁移清单

| 批次 | 迁移 | 表（本域新建） | 前置 |
|---|---|---|---|
| R0 | 无迁移 | — | §11.3 五项（域注册 / 骨架 YAML / POS 契约 / 字段评审 / 样本画像） |
| R1 | `v560` | `store_profile` / `store_calendar` / `store_cash_register` / `store_shift` / `store_shift_declaration` / `cash_drawer_session`（6） | 域注册完成；`location.warehouse_role='store'` |
| R1b | `v561` | —（仅枚举种子：`tender_type` 走 DB 枚举以便门店扩展；`shift_status` / `declaration_type` / 钱箱状态；`cash_movement_type` **不播种**，见 D-R23） | `v560` |
| R1.5 | 无迁移 | —（元数据登记：`is_store_open` / `cash_totals` 抽函数、`actions[]` / `guards[]` / 权限码、枚举一致性测试、`GET /stores/{id}` 契约测试） | R1 完成；§12.7.4 清单全绿 |
| R2 | `v565` | `store_receipt_notes`（1）+ `seeds.control_parameters` 两条（`retail.restock_lead_days` / `retail.auto_replenish`，幂等落 `control_parameter_defs`）+ `transfer_order` 扩 `source` / `replenishment_request_no` | `v560`；`inventory_balance` 投影可读 |
| R3 | `v566` | `promotion` / `promotion_rule` / `promotion_scope` / `store_stock_clearance` / `_line`（5）+ `meta/seeds/pricing.yaml` 增 factor 与 key_schema | `v565`；§12.4 取价链路验证通过 |
| R3.1 | `v567` | —（仅 2 个权限码：`retail:submit_promotion` / `retail:approve_promotion`；审批入口走 `approval_policy` + `tasks`，不建表） | `v566` |
| R4 | `v568` | `retail_transaction` / `_line` / `retail_payment` / `retail_transaction_discount`（4；YAML 与 `generated_schema.sql` 已声明，缺迁移） | `v561`（tender）；`v566`（促销快照）；库存过账服务 |
| R5 | `v575` | `retail_return` / `retail_return_line`（2）+ 4 个枚举种子（`retail_return_type` / `retail_return_status` / `retail_refund_tender_mode` / `retail_return_reason_code`）+ 8 个权限码 + 3 个参数（`retail.no_receipt_return_limit` / `retail.refund_tender_matrix` / `retail.allow_offline_return`）+ 2 个只读视图（`v_retail_returnable_lines` / `v_retail_return_payment_summary`）+ ALTER 3 表（`retail_payments` + `retail_return_id`、`items` + `is_returnable`、`store_profiles` + `return_window_days` / `price_adjust_window_days`） | `v568`（交易 / 支付）；`v570`（R6 日结，不改 R6） |
| R6 | `v570` | `store_day_close` / `_line`（2）+ 只读视图 `v_retail_transaction_late_settlement` / `v_retail_day_close_payment_detail` + 2 个枚举种子 + 3 个权限码 + `retail.cash_variance_threshold` 参数 | `v568` / `v575` |

合计 6+1+5+4+2+2 = **20 张表**，与 §4.2 口径一致。迁移号注意：`v558` 已被 HCM recruiting 占用、`v559` 已用于 schema lint 枚举种子；`v562`–`v564` 又被 HCM 招聘并行批次占用，故 R2 顺延为 `v565`、R3 为 `v566`；R3.1 审批入口收口占用 `v567`，R4–R6 顺延为 `v568`–`v570`（原 v567–v569）；再被占用则继续顺延并同步本表。R5 开工时 `v569` / `v571` 已被 HCM 批次占用、`v572` 已被工程变更迁移（`v572__engineering_change_auto_menu_cleanup.py`，`07011694`）占用，故 **R5 原定 `v573`**；开工时 `v573`（供应商谈判中标关闭）与 `v574`（HCM 自动化状态蛇形命名）亦被并行批次占用，R5 实际落 **`v575__retail_returns.py`**。

R6 另需 `seeds.control_parameters` 增 `retail.cash_variance_threshold`（默认 20，org / store 作用域，不建表，见 D-R28）；v570 同时播种 `store_day_close_status` / `store_day_close_diff_type` 两个枚举（v561 只播了 R1 枚举，别照抄「R1b 已播」的旧注释；`store_day_close_line_status` 随行 `status` 删除一并去掉）与 `retail:reconcile_day_close` / `retail:close_day` / `retail:approve_day_close_variance` 三个权限码。若 D-R23 在 R6 评审通过新增 `cash_drawer_movement`，则该表单独走一次迁移评审，本表的 20 张不变。

R5（`v575`，原定 `v573`）另需：`seeds.control_parameters` 增 `retail.no_receipt_return_limit`（默认 0 = 禁止无单退货）/ `retail.refund_tender_matrix`（JSON，退款方式允许集）/ `retail.allow_offline_return`（默认 false），并确认 D-R27 的 `retail.return.cross_store`（默认 false）已播种（未播则同批补）；4 个 locked 枚举（`retail_return_type` / `retail_return_status` / `retail_refund_tender_mode` / `retail_return_reason_code`；**不建** `retail_return_stock_status`，`return_stock_status` 已删）；8 个权限码（`retail:create_return` / `submit_return` / `approve_return` / `post_return` / `reverse_return` / `return_cross_store` / `override_return_tender` / `return_nonreturnable`）；两视图 `v_retail_returnable_lines`（原行 → 已退量 / 可退量 / 剩余净额 / 期限判定）与 `v_retail_return_payment_summary`（退货单 → tender / 金额汇总）；`ALTER` 三表（`retail_payments` 加 `retail_return_id` + 部分唯一约束 `(direction='out') = (retail_return_id IS NOT NULL)`、`items` 加 `is_returnable`、`store_profiles` 加 `return_window_days` / `price_adjust_window_days`），并同步对应 R1/R2/R4 YAML 与 `generated_schema.sql`。详见 §12.7.13。

### 12.2 schema 与平台门禁

每个 YAML 必须全绿（顺序执行，缺一不可）：

```
python -m meta.tools.sync_schema --check --against snapshot --tracked-only
python -m meta.tools.schema_lint --fail-on-stale
python tools/gen_tenant_tables.py --check --tracked-only
python tools/gen_uid_type_codes.py --check --tracked-only
python -m meta.tools.declaration_gate
python -m meta.tools.validate_ui_view_config
```

写法约束（本轮 22 处 lint 违规的教训）：
- 只读派生字段：`semantics.readonly_always: true`（仅 `ui.editable: false` 不满足 LINT-1）；
- 有 `enum_values` 的字段若引用 DB 枚举：必须 `value_help.source.type='enum'` + `enum_type_id`，且该枚举类型必须在同一批迁移里播种（LINT-2）；
- boolean 字段 id 用 `is_` / `has_` 前缀（LINT-6）；存量例外只能进 `schema_lint_baseline.json`，且该文件只减不增；
- 新表必须同时登记 `tenant_tables` 与 `uid_type_codes`，否则 `DataSource.insert` 抛 `UidError`；
- 同表同字段组合只能声明一条部分唯一索引（`where` 条件不参与去重）。

### 12.3 服务 / 端点 / 守卫落点

| 批次 | 服务 | 端点 | 守卫（`guard_registry`） |
|---|---|---|---|
| R1 | `store_shift_service.py`（开班 / 挂起 / 盲关 / 关账 / 三段声明） | `GET /api/v1/retail/stores/{id}`（读） | `shift_open`：无 profile / 非营业时段 / 同台双开 → 拒；`shift_close`：`pending_posting>0` 或现金盘点缺失 → 拒 |
| R2 | `retail_availability_service.py`（唯一可售口径）、`store_receipt_service.py`（薄） | `GET /api/v1/retail/availability?store_id=&item_ids=` | `retail_receipt_note_post`：收货单归属 / 已过账 / 差异必须挂任务 / `listing_required` / `transfer_linked`；可售量只读投影，禁止直写余额 |
| R3 | `promotion_service.py`（纯函数 `evaluate(rules, cart, at)`）、`meta/seeds/pricing.yaml` | 内部调用，无独立端点 | `promotion_publish`：生效窗重叠 / 同优先级互斥 → 拒 |
| R4 | `retail_transaction_service.py`（提交 / 幂等 / 金额恒等式 / 冲正）+ `retail_posting.py`（库存过账适配，薄） | `POST /api/v1/retail/transactions`、`POST /retail/transactions/{id}/sync`、`GET /api/v1/retail/transactions/{id}` | `retail_txn_submit`（原 `txn_post` 更名）：金额恒等式、称重 PLU、listing 有效、班次归属、幂等键 `(store,device,local_seq)`；`retail_txn_void`：仅 `posted` 可冲正、原单不改；过账幂等键 = `transaction_id`（`source_doc_type='retail_transaction'`） |
| R5 | `retail_return_service.py`（唯一行金额 / 审批判定 / 状态机）+ `retail_return_posting.py`（薄：验收货入库 `receipts` / 出库 `inventory_issues`，幂等键 `(source_doc_type='retail_return', source_doc_id, source_line_id)`） | `POST /api/v1/retail/returns`、`POST /api/v1/retail/returns/{id}/post`、`POST /api/v1/retail/returns/{id}/reverse`、`GET /api/v1/retail/returns/{id}`、`GET /api/v1/retail/returns/returnable-lines`（审批三动作走审批框架） | `retail_return_create`：可退量（读投影 + 事务内二次校验）、跨店策略 + 权限、原单状态、期限 / 额度、商品可退、退款矩阵、审批触发 7 条显式集合；`retail_return_post`：`approved_only`、三账相等、处置映射、回库幂等、原店已日结 → 调整任务；`retail_return_reverse`：`posted_only` + 冲正原因 |
| R6 | `store_day_close_service.py`（唯一期望 / 声明 / 差异函数；关账锁单 + 差异任务）+ 复用 `CashDrawerService.day_totals` / `StoreShiftService` 读事实 | `POST /api/v1/retail/day-close`、`POST /retail/day-close/{id}/reconcile`、`POST /retail/day-close/{id}/close`、`GET /retail/day-close/{id}`、`GET /retail/day-close/{id}/payments` | `retail_day_close_reconcile`：`closed` 不可再算；`retail_day_close`：`all_shifts_closed`、`tender_declared`、`no_in_transit_txn`、`tender_reconciled`、`variance_approved`（D-R63 / D-R65 / D-R66） |

全部端点落 `meta/api/retail_api.py`（§6.1 的 4 写 1 读）；写路径复用 `action_executor` 的审计与 `readonly_always` 剥离，不在 service 里重复实现。

> 动作、权限码与 guard 参数矩阵见 §12.7.3；本表只保留批次落点。R1 当前只有服务层，`actions[]` / `guards[]` 未声明，按 §12.7.5 的 R1.5 补齐。

### 12.4 取价链路改造（R3 前置，无建表）

1. `meta/seeds/pricing.yaml` 增 `factor_catalog: location` 与 `key_schema: store_item`（声明式幂等 upsert，**不写迁移**）；
2. 跑 seed，确认 `factor_catalog.field_id` 能被 `key_schema.key_fields` 解析；
3. 用 2 条 `rate_record`（门店价 / 全局价）验证命中优先级：门店 > 全局；缺键不命中；
4. 验证通过后 R3 的「门店价」验收才算可执行（`retail_price` 已改为不建表，见 D-R19）。

### 12.5 测试与验收

| 层 | 文件 | 命令 |
|---|---|---|
| 迁移 | `meta/tests/migrations/test_v560_store_foundation.py` 等（每批一个） | `python d:\filework\test.py --file meta/tests/migrations/test_v560_store_foundation.py` |
| 服务 | `meta/tests/service/retail/test_retail_store_services.py` / `test_retail_guards.py` / `test_retail_declarations.py` / `test_retail_enum_consistency.py` | 同上逐文件 |
| 契约 | `meta/tests/api/test_retail_api.py`（`GET /stores/{id}`；幂等 / 错误码 / 离线补传随 R4） | 同上 |
| E2E | 一笔完整销售（开班 → 交易 → 支付 → 盲关 → 日结） | `python d:\filework\test.py --file tests/e2e/...`（按既有 e2e 目录惯例） |

硬验收：R1 四态流转 + 同台互斥；R2 可售口径唯一函数；R3 生效窗唯一；R4 金额恒等式 + 幂等重放 0 重复过账；R5 可退量投影 + 三账相等 + 冲正（`v_retail_returnable_lines`，见 §12.7.13 I）；R6 日结差异不改交易。

### 12.6 风险与回滚

- 每个迁移照 `v555` 模板带 `migrate` / `verify` / `rollback`；「加列」与「数据回填」必须拆成两个迁移，回填失败可单独回滚；
- 表登记进 `tenant_tables` / `uid_type_codes` 后注册表只增；撤销表时保留注册项并标记 deprecated，不删条目；
- 域注册失败时先跑分层检查定位 `unclassified_policy="fail"` 命中的模块，再补 `subpackage_domains`；**禁止**把 policy 临时改成 ignore。

### 12.7 单一事实源 × 元数据驱动审视（v0.10 提出，v0.11 收口）

> 本节只做两件事：把「同一事实的第二份落点」找出来并指定唯一落点；把「已写代码但未登记元数据」的缺口列成可执行清单。依据：v0.10 对已提交 R1 代码与 20 张表 YAML 的逐项复核。

#### 12.7.1 当前实现偏差（已提交代码复核）

> R1.5 已修 D-1 / D-2 / D-4 / D-5 / D-7（实现位置见「修正动作」列）；D-3 属 R4 前置、D-6 属 R6，未动。

| # | 偏差 | 影响 | 修正动作 | 期次 |
|---|---|---|---|---|
| D-1 | `StoreShiftService.open_shift` 内嵌 `_calendar_status` 查询，未抽「门店可营业」判定 | R4 建交易会再写一遍 profile + calendar 判定，两处口径可漂移 | **已修**：`StoreProfileService.is_store_open(location_id, at, business_date=None)` 返回 verdict（`open/reason/profile_status/calendar_status/business_date/open_time/close_time`），`open_shift` 改为消费该 verdict；`require_active_profile` 收敛为同一判定的抛错包装（D-R31） | R1.5 ✅ |
| D-2 | `CashDrawerService._expected_cash` 为私有聚合，且 R6 日结将再次聚合支付 | 备用金与现金净额出现第二份算法，日结与钱箱对不上时无法定位 | **已修**：公开 `cash_totals(shift_id)` / `day_totals(store_id, business_date)`，`close_session` 与日结共用；`expected_cash` 改为 `derive_opening_float` 派生（不再读快照列）（D-R31） | R1.5 ✅ |
| D-3 | 交易头/行金额字段未标 `readonly_always`（`gross_amount`、`line_net`、`paid_amount` 等 11 个） | POS 可注入金额，金额恒等式与幂等重放失去防线 | R4 落地前逐字段补 `semantics.readonly_always: true`（D-R34） | R4 前置 |
| D-4 | R1 只有 Python 服务，`store_shifts` / `store_shift_declarations` / `cash_drawer_sessions` YAML 未声明 `actions[]` / `guards[]` | 前端无动作按钮、权限码不生效、审计缺 action 维度 | **已修**：三张 YAML 补 `actions[]`（9 个，权限码 `retail:*`）+ `action_runtime[]`（handler → `meta/services/retail_actions.py`）+ `guards[]`（5 个，实现见 §12.7.3 注）（D-R32） | R1.5 ✅ |
| D-5 | 9 类枚举分处 YAML `enum_values` / v561 seed / DDL CHECK，无一致性测试 | 只改一处的漂移会静默通过门禁 | **已修**：`meta/tests/service/retail/test_retail_enum_consistency.py`（8 个 locked 枚举三方一致 + `tender_type` 无 CHECK 例外）（D-R33） | R1.5 ✅ |
| D-6 | `store_day_close_service` 尚不存在；R6 若直接聚合交易/支付会绕过 `cash_totals` | 日结快照与钱箱/班次口径不一致 | R6 只允许调 `day_totals`，禁止自写 SUM | R6 |
| D-7 | R1 无 `GET /api/v1/retail/stores/{id}` 与 guard 集成测试 | POS 无法确认「今天能否开单」，服务层校验无法从 API 复用 | **已修**：`meta/api/retail_api.py`（可营业也返 200 + `store_open` verdict；无 profile → 404 `STORE_PROFILE_MISSING`）+ `meta/tests/api/test_retail_api.py` | R1.5 ✅ |

#### 12.7.2 单一事实源清单（SSOT）

| # | 事实 | 唯一落点 | 消费方 | 禁止 |
|---|---|---|---|---|
| 1 | 门店是否营业 | `StoreProfileService.is_store_open(store_id, at)`（profile.status ∧ calendar.status ∧ cutoff） | 开班、建交易、日结前置、`GET /stores/{id}` | 各服务自行查 `store_calendars` |
| 2 | 营业日 | `retail_common.resolve_business_date(moment, cutoff)`（`store_shift_service` 重导出同名入口） | 班次、交易、日结、报表 | 用 `occurred_at` 重新推营业日 |
| 3 | 备用金 | `store_shift_declarations(type='start_amount')` | `opening_float` 派生、关箱差异 | POS 直接写 `opening_float`（已拒绝） |
| 4 | 应收现金 | `CashDrawerService.cash_totals(shift_id)` / `day_totals(store_id, business_date)`（备用金 + 现金收付净额） | 关箱 `expected_cash`、日结 | 手填 `expected_cash`、另写 SUM |
| 5 | 实点现金 | `cash_drawer_sessions.closing_count` | 差异计算、审批阈值 | 把实点写回交易或支付 |
| 6 | 支付事实 | `retail_payments`（`tender_type` × `direction`） | 日结 `*_by_tender` 快照、对账 | 从交易头金额反推支付结构 |
| 7 | 折扣事实 | `retail_transaction_discounts`（含 `line_no` 行分摊） | 退款、开票、毛利归因 | 交易行再存一份「不可追溯」折扣 |
| 8 | 促销命中 | `promotion_id + rule_id + rule_version` 快照 | 复算、审计、客诉 | 用当前活动解释历史交易 |
| 9 | 可退量 | 只读投影 `v_retail_returnable_lines`（原行 + 已过账退货行） | R5 校验、查单 | 存「已退数量」列；前端自算可退 |
| 10 | 可售口径 | 平台常量 `unrestricted × owned` + `retail_availability_service` | 建交易、POS 查询 | 门店级覆盖列 |
| 11 | 负库存 | 控制参数 `allow_negative_stock` | 过账、守卫 | `store_profile` 列 |
| 12 | 营业日切点 | `store_profile.day_cutoff_time` | `resolve_business_date` | 代码硬编码 00:00/03:00 |
| 13 | 条码 | `item_barcodes` | 扫码、开单 | 读 `items.barcode` 判定 |
| 14 | 现金差异阈值 | 控制参数 `retail.cash_variance_threshold` | 关箱、日结审批 | 前端常量、门店表列 |
| 15 | 促销冲突 | `concurrency_mode` + `priority` + 确定性 tie-breaker | `promotion_service`（唯一求值器） | 前端排序、收银端二次裁决 |
| 16 | 收银设备标识 | `store_cash_registers.device_id` | 交易 `device_id`、审计 | 交易另存一套设备主数据 |
| 17 | 退款 tender 允许集 | 控制参数 `retail.refund_tender_matrix` | R5 守卫 / 服务（`resolve_refund_matrix`） | R5 代码硬编码 tender 白名单；另造退款 tender 枚举 |
| 18 | 无原单退货额度 | 控制参数 `retail.no_receipt_return_limit`（默认 0 = 禁止） | R5 守卫 / 服务 | 代码硬编码额度；默认放行无单 |
| 19 | 退货处置映射 | `retail_return_posting` 唯一映射 + 库存单据（`receipts` / `inventory_issues`） | 过账、下钻 | 行另存 `is_restock` / `return_stock_status` |
| 20 | 退货三归属（资金 / 库存 / 税务） | 资金 = `retail_payments(direction='out', retail_return_id)`；库存 = 退货门店库存单据；税务 = 行 `tax_code_id` 快照 | 现金、日结、税额 | 从原交易推断退货归属；退款回原店 / 原班次 / 原营业日 |

#### 12.7.3 动作 / 守卫 / 权限登记矩阵

> 命名约定：`action_ref = <对象>.<动作>`；`permission = retail:<显式动作>`（跨对象不重名：`retail:open_shift` / `retail:close_drawer`，不用裸 `retail:open`）。guard 名全局唯一。
>
> 实现位置：**`meta/core/retail_guards.py`**（不在 `meta/services/`）。原因：守卫名必须在 YAML 加载期就注册进 `guard_registry.GUARDS`（fail-closed 校验），而 core 层不得依赖 services（分层棘轮）；故守卫实现随 `guard_registry` 导入末尾注册，只复刻阻塞性事实（profile/register/status/force/声明存在性），营业日历与营业日换算仍只在服务层判定。R1.5 已落 **5 个 R1 守卫**、R2 已落 `retail_receipt_note_post`；R3–R6 的 4 个 guard 名随各自对象落地时补实现（先登记会用未实现守卫名 ⇒ 加载期报错）。
>
> 动作实现：`action_runtime[].handler` 统一指向 `meta/services/retail_actions.py`（薄转发层），端点走通用动作 API `POST /api/v2/action/<action_ref>`，不新增专用蓝图。

| 批次 | 对象 | 动作（action_ref） | guard | 关键参数 / 判定 |
|---|---|---|---|---|
| R1 | `store_shift` | `store_shift.open` / `suspend` / `resume` / `blind_close` / `close` / `void` | `retail_shift_open`、`retail_shift_close` | `profile_required`、`register_active`、`force_requires_reason`、`pending_posting_zero`、`cash_declared` |
| R1 | `store_shift_declaration` | `store_shift_declaration.add` | `retail_declaration_add` | `start_amount_once`、`before_first_posted`、`post_blind_requires_note` |
| R1 | `cash_drawer_session` | `cash_drawer_session.open` / `close` | `retail_drawer_open`、`retail_drawer_close` | `shift_open`、`force_requires_reason`、`closing_count_required`、`variance_threshold` |
| R2 | `store_receipt_note` | `store_receipt_note.post` | `retail_receipt_note_post` | `listing_required`、`transfer_linked` |
| R3 / R3.1 | `promotion` / `store_stock_clearance` | `promotion.submit_approval` / `promotion.approve` / `promotion.reject` / `promotion.publish` / `promotion.revoke`；`store_stock_clearance.apply` | `retail_promotion_publish`、`retail_clearance_apply` | 审批：`draft_only`、`policy_resolved`（未命中即免审批）、`window_valid`、`scope_min_one`；发布：`approved_only`、`window_overlap`、`priority_unique`；日清：`clearance_approved`、`qty_identity`、`tier_required` |
| R4 | `retail_transaction` | `retail_transaction.submit` / `post` / `void` | `retail_txn_submit`、`retail_txn_void` | `amount_identity`、`weighing_plu`、`listing_valid`、`shift_belongs`、`payment_sum`、`discount_sum`、`void_window`（当日未日结）；幂等键**不进守卫**（唯一索引权威，D-R54） |
| R5 | `retail_return` | `retail_return.create` / `submit_approval` / `approve` / `reject` / `post` / `reverse` | `retail_return_create`、`retail_return_post`、`retail_return_reverse`（审批三动作走审批框架，不另立 guard） | create：`returnable_qty`、`cross_store_permission`、`origin_status`、`return_window`、`item_returnable`、`refund_matrix`、`approval_required`（7 条显式集合）；post：`approved_only`、`three_way_tie`、`disposition_mapping`；reverse：`posted_only`、`reversal_unique` |
| R6 | `store_day_close` | `store_day_close.reconcile` / `close` | `retail_day_close_reconcile`、`retail_day_close` | `not_closed`（reconcile）；`all_shifts_closed`、`tender_declared`、`no_in_transit_txn`、`tender_reconciled`、`variance_approved`（close） |

#### 12.7.4 元数据登记检查表（每批验收都跑）

| 项 | R1–R3 现状 | 验收命令 / 文件 |
|---|---|---|
| schema YAML + 唯一键 + 索引 | 完成（R2 增 `transfer_order.source` / `replenishment_request_no`） | `python -m meta.tools.schema_lint --fail-on-stale` |
| 迁移 `migrate/verify/rollback` | 完成（v560/v561/v565；含 v560 六表 DDL 与快照逐字一致） | `test_v560_store_foundation.py` + `test_v565_store_inventory_works.py` |
| tenant_tables / uid_type_codes | 完成 | `python tools/gen_tenant_tables.py --check --tracked-only` 等两脚本 |
| 分层 / 前缀 / 菜单登记 | 完成（R2 两个新服务无新增越层边） | `meta/tests/test_layering_contract.py` |
| `actions[]` + `authorization.permission` | R1.5 完成 9 个；R2 完成 `store_receipt_note.post`（共 10 个，`retail:*`） | `python -m meta.tools.declaration_gate` + `test_retail_declarations.py` |
| `guards[]` + `GUARDS` 实现 | R1.5 完成 5 个；R2 完成 `retail_receipt_note_post` | `declaration_gate` + `meta/tests/service/retail/test_retail_guards.py` |
| 枚举三处一致 | R1.5 完成（8 locked + tender 例外）；R2 增 `transfer_order_source`（YAML / v565 seed / 扩列 CHECK） | `meta/tests/service/retail/test_retail_enum_consistency.py`（10 条） |
| 金额派生字段 `readonly_always` | R1 完成（`opening_float`）；R4 完成（D-R57：头 10 + 行 5） | `schema_lint` LINT-1 |
| 服务测试 | 完成（66 条：R1 19 + 守卫 21 + 登记 3 + 枚举 10 + 可售 6 + 收货 7） | `python d:\filework\test.py --file meta/tests/service/retail/` |
| API 路由 + guard 集成 | R1.5 完成 `GET /stores/{id}`；R2 完成 `GET /availability`（共 8 条契约） | `python d:\filework\test.py --file meta/tests/api/test_retail_api.py` |
| 权限码落库（`permissions` 行） | **R2 完成**：v565 播种 9 个 R1 码 + `retail:post_receipt_note`；「角色=权限集」，迁移不写 `permission_set_permissions`（见 §12.7.6 B） | `test_v565_store_inventory_works.py` |
| 盘点差异任务（R2 ③） | **完成**：`inventory_count_service.post` 在过账事务内建 `tasks`（`origin_key=inventory_count:<id>`，口径见 §12.7.6 A），返回 `variance_task_id` | `meta/tests/service/inventory/test_inventory_count_variance_task.py`（4 条） |
| R3 表 / 种子 / 枚举 | **完成**：v566 五表（DDL 与快照逐字一致）+ `meta/seeds/pricing.yaml` 补 `location` 因子 / `store_item` key_schema / `LK_STORE_ITEM` 序列 + 7 个枚举三处一致（§12.7.7 B） | `test_v566_pricing_promotion.py`（6 条）+ 枚举一致性 R3 段（8 条） |
| R5 表 / 种子 / 枚举 / 跨批 | **完成（v575，原定 v573；见 §12.7.13 D/E/F/I）**：两表 + 4 locked 枚举 + 8 权限码 + 4 参数（3 新增 + 补播 `retail.return.cross_store`）+ 2 视图 + ALTER 3 表（`retail_payments` / `items` / `store_profiles`）+ R1 `_cash_flow` / R6 `expected_totals` 按方向分流 | `test_v575_retail_returns.py` + `test_retail_return_service.py` + `test_retail_return_api.py` |
| R3 动作 / 守卫 / 权限 / 端点 | **完成**：`promotion.publish` / `promotion.revoke` / `store_stock_clearance.apply` + `retail_promotion_publish` / `retail_clearance_apply` + `retail_store_price_change`（三档改价约束，挂 `rate_record`）+ 3 个权限码 + `GET /api/v1/retail/prices` | `test_promotion_service.py` / `test_store_clearance_service.py` / `test_store_price.py` / `test_retail_prices_api.py` |

#### 12.7.5 修正顺序（R1.5，插在 R1 与 R2 之间）

1. **抽函数**：`is_store_open` + `cash_totals`，改 `open_shift` / `close_session` 调用；回归 19 条服务测试 —— ✅ 完成（19 条仍全绿，`resolve_business_date` 下沉 `retail_common` 并保留 `store_shift_service` 同名入口）；
2. **补只读**：R1 现有的 `opening_float` 已标；R4 前置清单登记到 §4.4 字段草案（D-R34）—— ✅ 已登记（交易头/行 11 字段，R4 落地时一并执行）；
3. **补登记**：`retail_guards.py` + 三张 R1 YAML 的 `actions[]` / `action_runtime[]` / `guards[]` + 权限码 —— ✅ 完成（守卫 5 个、动作 9 个，落点见 §12.7.3 注）；
4. **补测试**：枚举一致性（D-R33）、guard 单测、动作登记契约、`GET /stores/{id}` 契约 —— ✅ 完成（45 + 4 条）；
5. **跑六门禁**：§12.2 六条 + `test_layering_contract.py` + 租户 raw SQL 护栏 —— ✅ 六门禁全绿；`test_layering_contract.py` 残留 3 条 HEAD 既有越层（`fulfillment_*` / `work_order_fulfillment_actions`，与本域无关，未改基线）；租户路径 13 passed / 4 skipped；
6. R2 起每批按 §12.7.4 清单逐项打勾，缺一项不算完成。

#### 12.7.6 R2 收口细化：盘点差异任务 + 权限集口径（v0.13）

**A. 盘点差异 → 任务（R2 硬验收③）**

| 项 | 口径 |
|---|---|
| 落点 | `meta/services/inventory_count_service.py::post`（既有差异过账入口），在 `_post_once` 事务内、`_apply_transition` 之后派生；**不新建零售盘点服务、不写第二套调整** |
| 触发 | 过账成功且差异行非空（`diffs` 非空）→ 建 1 条 `tasks`；差异为 0 时该入口本就禁止过账（`INV_COUNT_NO_DIFF`），故无需特判 |
| 幂等键 | `origin_key = inventory_count:<count_id>`（与 `store_receipt_notes` 的 `retail_receipt_note:<note_id>` 同构；`ensure_task` 命中即复用） |
| 任务字段 | `type='story'`、`status='pending'`、`priority='P1'`、`executor_type='human'`、`assign_policy='claim'`、`doc_ref_type='inventory_count'`、`doc_ref_id=<count_id>`；`inputs` 落 `{count_id, count_no, location_id, variance_line_count, variance_qty, adjustment_no}`（盘点行无金额列，不派生金额） |
| 与账务关系 | 差异凭证仍是 `inventory_adjustments`（`source_doc_type='inventory_count'`）；任务只承载「原因复核 / 复盘 / 责任闭环」，**不得再生成调整单**，也不回写盘点行 |
| 更正 | 盘点更正（红冲差异调整单）后任务保留，由任务处理结果收口；不回写任务状态到盘点单 |
| 验收 | 新增 `meta/tests/service/inventory/test_inventory_count_variance_task.py`：① 有差异过账 → 恰好 1 条任务且 `origin_key` 命中；② 重复触发（并发/重试）不重复建；③ 差异为 0 / 未过账 → 不建任务；④ 更正红冲后任务仍存在 |

> 与 R2 收货侧的关系：`store_receipt_notes` 的差异任务已在 R2 落地（v0.12），两处都用 `ensure_task` + `origin_key`，是同一模式的两个落点，不抽公共抽象（输入与生命周期不同）。

**B. 权限落库与「角色 = 权限集」（v0.13 澄清）**

| 概念 | 平台实体 | 说明 |
|---|---|---|
| 角色 | `permission_sets` | UI 上的「角色」就是权限集，一行一个角色；`is_system=1` 为系统预置 |
| 角色 → 用户 | `user_permission_sets` / `org_permission_sets` | 直接授权与组织授权两条入口；鉴权时合并 |
| 角色 → 权限 | `permission_set_permissions` | `granted=1` 授予、`granted=0` 显式排除；**零售迁移不写本表** |
| 超级管理员 | 权限集含权限码 `*` | 鉴权按 `'*'` 通配，新播种的 `retail:*` 自动覆盖，无需逐条绑定 |

R2 落地口径（已按此实现）：

1. 迁移 `v565` 只播种 `permissions` 行（9 个 R1 动作码 + `retail:post_receipt_note`），`code` 全局唯一、`resource_type='retail'`；
2. **不自动创建业务权限集、不默认写 `permission_set_permissions`**：权限集是租户配置，写进迁移会把示例配置固化成数据；
3. 运营在权限集界面勾选 `retail:*` 授权（走既有 `permission_set_permissions` 全量替换接口，授权留痕）；
4. 若后续确需预置「零售店长 / 收银员」权限集，另立迁移：`permission_sets(code='retail_store_manager', is_system=1)` + `permission_set_permissions` 绑定，**不塞进 v565**；
5. 校验：`test_v565_store_inventory_works.py` 断言 10 个权限码存在；权限集绑定不在本域测试范围。

**C. 外部阻塞台账（不计入本域验收）**

- `declaration_gate` 因他人 HEAD 的 `notification_delivery.yaml:variant_access` 报错（工作区未改动该文件）；
- `test_layering_contract.py` 残留 3 条 HEAD 既有越层边（`fulfillment_*` / `work_order_fulfillment_actions`），R2 两个新服务无新增边。

#### 12.7.7 R3 审视：单一事实源 × 元数据模型（v0.15）

> 目标：R3（价格与促销）不引入第二套价格、第二套审批、第二个求值入口。以下逐项给出唯一事实源（SSOT）、落点与被禁止的写法。

**A. SSOT 裁定（新增 D-R36…D-R41）**

| 编号 | 唯一事实源 | 落点 | 被禁止 |
|---|---|---|---|
| D-R36 门店价 | 价目表 `rate_record`（`keys={location_id,item_id}`）+ `key_schema(code='store_item')` + `factor_catalog` 的 `location` 因子 | `meta/seeds/pricing.yaml` 幂等补种子；取价仍走 `pricing_determination` | 不建 `retail_price` 表；不在 `store_profile` / `items` 存门店价；不改取价引擎 |
| D-R37 唯一生效价 | `pricing_determination` 出基础价，促销只在其上叠加；求值唯一实现 `promotion_evaluator.evaluate(ctx)` **纯函数**（只读上下文、不写库），唯一调用入口 `promotion_service` | R3 新服务 `promotion_evaluator.py` + `promotion_service.py` | 终端 / POS 自算折扣；求值器内写库；一期启用 `best_price` 组合模式（`exclusive` 之外不启用） |
| D-R38 适用范围 | `promotion_scopes.scope_ref`（business_key 已含 `promotion_id, scope_type, scope_ref`） | `store_id` / `item_id` / `item_group_id` 仅回填派生列，服务单点写入 | 派生列可手填（必须 `readonly_always`）；同一 scope 写两种表示 |
| D-R39 审批 | `approval_policy` + `tasks(type='approval')`（调价 / 促销 / 清货执行共用；审批对象由 BO YAML `approval:` 段声明） | `promotion.submit_approval` 是**唯一提交入口**：命中策略建待办、未命中按平台口径免审批直接 `approved`；决策动作 `promotion.approve`（`framework_update` + `bo_status=approved`）/ `promotion.reject`（handler，活动保持 `draft`） | `change_request` 不承载促销（`promotions` 无 `revision_policy`，行变更白名单无从校验）；`promotions.approval_request_id` 只存编排标识、不驱动状态；促销自建审批表 |
| D-R40 清货价格 | `promotion` + `promotion_rule`（执行时按档位生成实例，时间窗 = 当日剩余时段） | `store_stock_clearance_lines.discount_tiers` 只是档位契约 | 把清货价写进 `rate_table`；给清货行加价格字段；清货执行时自算折后价 |
| D-R41 清货库存 | `inventory_adjustment`（`source_doc_type='store_stock_clearance'`） | 清货/报损只生成调整单；服务层校验 `qty_before = qty_cleared + qty_damaged` | 直接改 `inventory_balance`；回写清货行数量 |

> 与 R2 的衔接口径：可售量（SSOT #10）与价格（SSOT #11）互不引用——促销不读可售量、可售量不算促销；POS 行校验时先查可售再取价。

**B. 元数据登记清单（R3 必须齐，少一项不算完成）**

| 项 | 内容 |
|---|---|
| 新表（v566） | `promotions` / `promotion_rules` / `promotion_scopes` / `store_stock_clearances` / `store_stock_clearance_lines`（5 张；不建 `retail_price`） |
| 种子 | `meta/seeds/pricing.yaml` 增 `factor_catalog` 的 `location` 因子 + `key_schema(code='store_item')`（幂等）；不新增价目表结构 |
| 枚举（7 个） | `promotion_channel`、`promotion_status`、`promotion_rule_type`、`promotion_concurrency_mode`、`promotion_scope_type`、`store_stock_clearance_status`、`store_clearance_disposal_mode` → YAML `value_help` + v566 seed + DDL CHECK 三处一致，`test_retail_enum_consistency.py` 增 R3 段 |
| 动作 / 守卫 / 权限 | `promotion.publish`（`retail:publish_promotion`，守卫 `retail_promotion_publish`：审批已通过 / 时间窗合法 / scope 非空 / 同 scope+窗口 `priority` 唯一）；`promotion.revoke`（`retail:revoke_promotion`）；`store_stock_clearance.apply`（`retail:apply_clearance`，守卫 `retail_clearance_apply`：状态 approved / 数量勾稽 / 档位存在）——**§12.7.3 原表只列了 promotion，日清单三件套本次补齐** |
| 读端点 | `GET /api/v1/retail/prices?store_id=&item_ids=&at=`：取价 + 促销命中预览（只读，复用 `pricing_api` + evaluator，不新写取价） |
| 状态机 | `promotions` 5 态（draft/approved/active/expired/revoked）与 `store_stock_clearances` 4 态（draft/approved/executed/cancelled）各**单表** `_transition`；`active` 进入条件 = approved ∧ `at ∈ [valid_from, valid_to)`；过期按时间窗判定，不依赖后台作业 |
| 只读/派生 | `promotion_scopes.store_id/item_id/item_group_id`、`store_stock_clearance_lines.qty_before`、R4 行快照 `unit_price / line_gross / discount_allocated / line_net / price_source / promotion_hits` 一律 `readonly_always`（LINT-1） |
| 迁移测试 | `test_v566_pricing_promotion.py`：migrate/verify/rollback + 7 枚举 + 权限码 + factor/key_schema 幂等 |

> **R3.1 补审批入口（v567，2026-12-14）**：R3 落地后 `approved` 只能外部直写，缺「提交审批」一段，本次收口——
> ① `promotions.yaml` 增 `approval:` 段（`table / title_field / amount_fields: [] / approve_permission`），审批对象注册唯一真源；
> ② 动作三件套 `promotion.submit_approval`（`retail:submit_promotion`，时间窗 / scope 预检 + `resolve_submit_policy`）、`promotion.approve`（`retail:approve_promotion`，`require_status: [draft]` + `framework_update` + `bo_status: approved`，由决策链调用）、`promotion.reject`（同权限，handler，活动保持 `draft`）；
> ③ `v567` 播 2 个权限码；决策动作名由 `approval_meta_loader` 按 BO id 派生（`promotion.approve` / `.reject`），不写第二份映射；
> ④ **不新增「approved 只能经审批」写前守卫**：免审批与 `approval_enabled=false` 两条合法路径都没有审批单，守卫在写入口无法区分（复刻策略解析等于第二套口径），改由权限码 + 审计兜底；
> ⑤ 测试：`test_promotion_service.py` 增 8 条（免审批直落 / 命中策略保持 draft / scope / 窗口 / 幂等 / 终态拒 / 策略异常包装 / 驳回），`test_v567_retail_promotion_approval.py` 5 条。

**C. 服务落点（不越层）**

- `meta/services/promotion_evaluator.py`：纯函数求值（输入：门店/商品/数量/会员标识/时间；输出：`PriceQuote{unit_price, price_source, promotion_hits}`），无 DB 写、无框架依赖；
- `meta/services/promotion_service.py`：活动生命周期 + 审批联动 + 发布/撤销守卫对接；
- `meta/services/store_clearance_service.py`：日清执行——生成促销实例（D-R40）+ 调 `inventory_adjustment_service` 报损（D-R41）+ 回填执行状态；
- 门店价读写：复用 `rate_record` 的既有 CRUD + `change_request`，**不新增零售价格服务**。

**D. R3 验收映射**

| 验收（§7 R3） | 落点 | 测试 |
|---|---|---|
| 同一行同一时刻只有一个生效价 | evaluator `exclusive` + `priority` 唯一 | `test_promotion_evaluator.py` |
| 行级价格快照 | `PriceQuote` 契约（R4 落 `retail_transaction_lines` 快照字段） | `test_promotion_evaluator.py`（输出契约） |
| 调价/促销必须审批 + 时间窗 | `promotion_service` 状态机 + `change_request` | `test_promotion_service.py` |
| 门店价下线回落 | `rate_record` 门店价缺失 → 区域/基础价 | `test_store_price.py` |
| 日清阶梯折价 | 档位 → 促销实例 → 求值 | `test_store_clearance_service.py` |
| 三档改价约束 | `store_profile.price_control_mode`（central 拒绝门店价；store_range 校验 `min_margin_pct` / `max_discount_pct`） | `test_store_price.py` |

**E. 待裁决（R3 开篇时确认）**

1. 清货促销实例编码与失效点：建议 `CLEAR-<store_id>-<business_date>-<line_no>`，失效时间 = 营业日切点（复用 `resolve_business_date`），不新写换算；
2. `promotion_rules.version` 升级后，交易快照只存 `rule_id + version`，不存规则体；
3. `promotions.channel` 与 `retail_transactions.channel` 是否合并枚举：建议保持独立（前者是活动投放渠道，后者是交易渠道），只约束取值交集。

#### 12.7.8 R4 审视：POS 交易（单一事实源 × 元数据模型，v0.18）

> 目标：R4 不建第二套订单、不建第二个库存、不在终端自算金额。4 张表（4 个对象 YAML）**已声明且在 `generated_schema.sql` 中**（字段 / 索引 / 枚举 `value_help` 齐），本轮只补「迁移 + 动作 / 守卫 / 权限 + 服务 + 端点 + 测试」五件事。

**A. SSOT 裁定（新增 D-R42…D-R52）**

| 编号 | 唯一事实源 | 落点 | 被禁止 |
|---|---|---|---|
| D-R42 交易事实 | `retail_transactions`（+ `_lines` / `retail_payments` / `retail_transaction_discounts`）是零售销售事实的唯一记录 | R4 四表；`sales_order` 只在 `channel≠pos` 时作为订单来源引用 `external_order_ref` | 交易回写 `sales_order`；POS 发起履约（X1）；为零售另建订单表 |
| D-R43 库存过账 | 既有 `inventory_issue`（销售出库）/ `inventory_adjustment`（冲正 / 报损），`source_doc_type='retail_transaction'` + `source_doc_id=transaction_id` | `retail_posting.py`（薄适配）；过账幂等键 = `transaction_id` | 直改 `inventory_balance`；交易行自算余额；两套幂等键 |
| D-R44 金额恒等式 | 头 3 条：`net = gross − discount`、`paid = net + tax + rounding`、`change = paid − 应收`；行 2 条：`line_net = line_gross − discount_allocated`、`Σ discount_allocated = header.discount_amount` | `retail_transaction_service._assert_amounts`（唯一校验入口，提交前执行）；守卫 `retail_txn_submit` 只复刻**阻塞性事实** | 前端 / 终端算最终金额；DB 触发器；服务与守卫两套阈值 |
| D-R45 价格与促销快照 | R3 `PriceQuote` → 行 `unit_price` / `price_source` / `promotion_hits` + `retail_transaction_discounts`（`rule_id` / `rule_version` / `tier_index` / `amount`） | `PromotionService.evaluate_line` 只服务「POS 报价端点 `GET /retail/prices` + R4 提交」，R4 落账**只接受快照、不调用求值** | 交易侧重新求值或自算折扣；复制规则体；改价行不落 `manual_price_reason` + `approved_by_employee_id` |
| D-R46 幂等与离线序号 | 唯一索引 `(store_id, device_id, local_seq)`；命中即返回**已存在原交易**（HTTP 200） | `retail_transaction_service.submit`；序号由终端落盘并随单上传 | 服务端补号 / 重排；重复提交新建单；用 `receipt_no` 当唯一幂等键 |
| D-R47 支付只登记 | `retail_payments`（`Σ direction='in' = paid_amount`）；不接网关、不做清结算（D-R6） | R4 只写 `direction='in'`；`out`（退款）由 R5 产生，字段已预留（`retail_return_id` 经 v573 ALTER 增列，D-R82；归属按方向分流） | 接支付网关；支付行改金额；用支付行反推交易金额 |
| D-R48 迟到交易 | D-R20 口径落地：班次已关 / 日结已过仍 **200** + 回执 `settlement_posted=false`，生成日结后调整凭证 + `tasks` | 提交入口返回标记；`retail_posting.py` 不阻塞；R6 消费该标记 | 回改交易或日结快照；以 4xx 拒单；把晚到交易塞回原日结 |
| D-R49 状态机 | `status`（`draft/suspended/posted/voided`）单表 `_transition`；`posting_state`（`pending/posted/failed`）**正交**、只由过账适配写 | 服务层 + 守卫；`posted` 后除 `voided` 外全字段只读（声明式 `state_field_immutability` + 服务层复刻） | 双状态机；`posted` 后改金额 / 行 / 支付；用 `posting_state` 表达业务状态 |
| D-R50 作废边界 | 「作废 = 当日纠错，跨日只能退货」：`void` 仅当 `status='posted'` ∧ 该营业日未日结（无 `store_day_close` 或未关） | `retail_txn_void` 守卫 + 服务层复刻；跨日 → R5 `retail_return`（凭原单行，可退数量 ≤ 原行 − 已退） | 跨日 / 已日结作废；用 `void` 表达退货；改原单行数量（Oracle Post Void 仅当日，见研究报告 §3） |
| D-R51 尾差与支付幂等键 | 行分摊 `Truncate(比例 × 头折扣, 2)`，**尾差入最后一行**写 `source='rounding'`，保证 `Σ discount_allocated = header.discount_amount`；支付行复用既有 `retail_payments.external_ref`，在 `(tender_type, external_ref)` 上唯一（`external_ref` 为空不约束） | `_assert_amounts` + 索引补齐；R4 只登记但键先建 | 按件摊导致 ±1 分（Shopify 口径）；把「头金额」当可调项；用交易号当支付幂等键（D365 另设 `PaymentTransactionReferenceData`） |
| D-R52 关班在途交易 | 关班前「在途 / 未过账」必须可见：R6 校验存在 `posting_state ∈ {pending, failed}` 或未送达标记的交易 → 阻塞项 + `tasks` | R4 只保证 `posting_state` 与 `sync` 回执可查，不写关班逻辑 | R4 关班前自动重试过账；把在途交易当已结算（Xstore 未审阅离线单不得关店 / D365 关班校验未同步） |

**B. 元数据登记清单（R4 必须齐）**

| 项 | 内容 |
|---|---|
| 新表（v568） | 4 张已声明：`retail_transactions`（business_key `store_id+receipt_no`，唯一 `uq_retail_transaction_offline_key(store_id,device_id,local_seq)`）/ `retail_transaction_lines`（`transaction_id+line_no`）/ `retail_payments`（`transaction_id+line_no`）/ `retail_transaction_discounts`（`transaction_id+line_no+source`）；DDL 与 `generated_schema.sql` 逐字一致（迁移脚本照抄，不手写第二份）。**缺口**：`retail_transaction_discounts` 的 business_key 无对应唯一索引 → 需补 `uq_retail_transaction_discount_key(transaction_id,line_no,source)` |
| 枚举（8 个 locked） | `retail_channel`、`retail_transaction_status`、`retail_posting_state`、`retail_line_type`、`retail_price_source`、`retail_payment_direction`、`retail_payment_status`、`retail_discount_type` → v568 seed + YAML `value_help` + DDL CHECK 三处一致（D-R33）；`tender_type` 复用 v561（extensible，不生成 CHECK） |
| 只读 / 派生 | 头 `submitted_at / gross_amount / discount_amount / net_amount / tax_amount / rounding_amount / paid_amount / change_amount / posting_state / posting_error`，行 `line_gross / discount_allocated / line_net / tax_amount / promotion_hits` 标 `readonly_always`（LINT-1）——**当前 YAML 缺，R4 补齐** |
| 字段补齐（先改 YAML + 快照，再进 v568） | `retail_payments.external_ref` **已存在**，缺唯一索引：补 `uq_retail_payment_external_ref(tender_type, external_ref)`（`external_ref` 为空不约束，D-R51 支付幂等键，R4 只登记但键先建） |
| 动作 / 守卫 / 权限 | `retail_transaction.submit`（`retail:submit_transaction`，守卫 `retail_txn_submit`）/ `retail_transaction.post`（`retail:post_transaction`，过账与重试）/ `retail_transaction.void`（`retail:void_transaction`，守卫 `retail_txn_void`）——四张对象 YAML 的 `actions[]` / `action_runtime[]` / `guards[]` / `seeds.permissions` **当前全部缺失**，R4 一次补齐（D-R32 三件套） |
| 端点 | `POST /api/v1/retail/transactions`（提交 / 离线补传，幂等返回原单）、`POST /api/v1/retail/transactions/{id}/sync`（迟到交易回执与补传状态）、`GET /api/v1/retail/transactions/{id}`（重放 / 对账读回执） |
| 状态机 | `status` 4 态单表 `_transition`；`posting_state` 3 态正交；`posted` 后除冲正外全字段只读；`status='posted' ∧ posting_state='failed'` 是**合法组合**（交易是事实、库存未落地 → `tasks` 重试） |
| 迁移测试 | `test_v568_retail_transactions.py`：4 表 DDL 逐字 + 8 枚举 + 3 权限码 + migrate/verify/rollback + 幂等 |

**C. 服务落点（不越层）**

- `meta/services/retail_transaction_service.py`：`submit`（幂等键 → 头 / 行 / 支付 / 折扣落库 → `_assert_amounts` → `status='posted'` + `posting_state='pending'`）、`post`（调过账适配并写 `posting_state`）、`void`（新建 `reversal_of_transaction_id` 反向交易，原单只改 `status='voided'`）、`_assert_amounts`（唯一金额校验）；
- `meta/services/retail_posting.py`（薄适配）：调 `inventory_issue_service` / `inventory_adjustment_service`，幂等键 `(source_doc_type='retail_transaction', source_doc_id)`；失败只写 `posting_state='failed'` + `posting_error` + 建 `tasks`，**不回滚交易**；
- 取价与促销：只调 R3 `PromotionService.evaluate_line`（D-R45），不复制求值逻辑；
- `meta/api/retail_api.py`：3 端点；写路径复用 `action_executor`（审计 + `readonly_always` 剥离），不在 service 重复实现；
- 只读边界：不写 `rate_record`、不写 `sales_order`、不写 `inventory_balance`、不写日结快照（R6 属主）。

**D. R4 验收映射（§7 R4 ①–⑦）**

| 验收 | 落点 | 测试 |
|---|---|---|
| ① 唯一幂等键且重复补传不重复扣库 | 唯一索引 + `submit` 返回原单 + 过账幂等键 `transaction_id` | `test_retail_transaction_service.py::test_replay_returns_original_transaction` |
| ② 交易只可冲正 / 退货，不可改 | `_transition` + 守卫 `retail_txn_void` + `state_field_immutability` | `::test_posted_transaction_is_immutable` |
| ③ 多笔支付合计 = 应收 | `_assert_amounts`（`Σ in = paid_amount`） | `::test_payment_sum_equals_paid_amount` |
| ④ 与 `sales_order` 无隐式耦合 | 无外键、无服务调用 | `test_layering_contract.py`（R4 无新增越层边） |
| ⑤ 离线序号落盘 | 序号由终端上传 + 唯一键兜底 | `::test_local_seq_conflict_rejected` |
| ⑥ 审计可追溯 | 动作 `governance: audit` + `operated_by_employee_id` / `manual_price_reason` / `approved_by_employee_id` | `::test_manual_price_requires_reason_and_approver` |
| ⑦ 迟到交易 200 + `settlement_posted=false` | `submit` 回执 + `retail_posting.py` 不阻塞 + R6 消费 | `::test_late_transaction_after_shift_close` |

**E. 待裁决 → 已裁决（v0.19，依据 [research-retail-pos-transaction-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-pos-transaction-2026-12-14.md) §0 / §8）**

| # | 原问题 | 裁决 | 依据 |
|---|---|---|---|
| E1 | `submit` 与 `post` 是否对终端合并 | **对外一次提交、内部两段**：交易事实先落 `status='posted'`，库存投影走 `posting_state`；失败只落 `failed` + 待办，不回滚交易 | 报告 §1 / §6；D-R48 |
| E2 | `receipt_no` 生成方 | **终端生成** `<store_code>-<device_no>-<local_seq 补零>`；平台只校验同店唯一（`uq_retail_transaction_receipt`），不补号、不做跨店连续 | 报告 §2（D365 撞号教训、禁止离线顺序整数） |
| E3 | 未过账作废是否留行 | **留行**：`status='voided'` 保留头行、`posting_state` 不推进；**跨日或已日结不得作废** → 只能 R5 退货（新 D-R50） | 报告 §3（Xstore Post Void 仅当日） |
| E4 | 折扣分摊尾差 | **严格相等**：逐行 `Truncate(比例 × 头折扣, 2)`，尾差入最后一行并写 `source='rounding'`；测试断言 `Σ = header.discount_amount` | 报告 §4；D-R51 |
| E5 | `external_order_ref` 唯一性 | **只建值不加唯一**（货源在订单域）；但 `retail_payments.tender_ref` 在 `(store_id, tender_type, tender_ref)` 上唯一 | 报告 §5；D-R51 |

> 另新增 **D-R52**（关班须看见 `posting_state ∈ {pending, failed}` 的在途交易 → R6 阻塞项 + `tasks`，R4 只落标记）。

#### 12.7.9 R4 实现契约（API / 校验顺序 / 错误码 / 分摊算法）

**A. 端点与 DTO**

| 端点 | 方法 | 语义 |
|---|---|---|
| `/api/v1/retail/transactions` | POST | 提交 / 离线补传（幂等）；返回交易回执 |
| `/api/v1/retail/transactions/{id}/sync` | POST | 迟到交易同步：只更新 `settlement_posted` 与补传状态，不改金额 |
| `/api/v1/retail/transactions/{id}` | GET | 重放 / 对账读回执（含 `duplicate` 语义的原始单） |

```json
{
  "store_id": 12,
  "register_id": 3,
  "device_id": "POS-03",
  "shift_id": 8801,
  "local_seq": 1287,
  "receipt_no": "S012-POS03-00001287",
  "occurred_at": "2026-12-14 19:58:12",
  "business_date": "2026-12-14",
  "channel": "pos",
  "operated_by_employee_id": 771,
  "rounding_amount": "0.00",
  "lines": [
    {"line_no": 1, "item_id": 10021, "uom_id": 3, "barcode": "6901234567890",
     "quantity": "0.486", "unit_price": "19.90", "price_source": "store_price",
     "gross_amount": "9.67",
     "promotion_hits": [{"rule_id": 77, "rule_version": 3, "tier_index": 1, "amount": "1.00"}]}
  ],
  "discounts": [{"line_no": 1, "source": "promotion", "rule_id": 77,
                 "rule_version": 3, "amount": "1.00"}],
  "payments": [{"line_no": 1, "tender_type": "wechat", "amount": "8.67",
                "external_ref": "4200002198202612145812"}]
}
```

```json
{
  "success": true,
  "data": {
    "transaction_id": 50121,
    "receipt_no": "S012-POS03-00001287",
    "status": "posted",
    "posting_state": "pending",
    "settlement_posted": true,
    "duplicate": false,
    "amounts": {"gross": "9.67", "discount": "1.00", "net": "8.67",
                "tax": "0.00", "rounding": "0.00", "paid": "8.67", "change": "0.00"}
  },
  "message": "交易已落账，库存过账待执行"
}
```

| API 字段 | DB 落点 | 口径 |
|---|---|---|
| `store_id` / `device_id` / `local_seq` | 同名列 | **幂等键**，唯一索引 `uq_retail_transaction_offline_key` |
| `register_id` | `register_id` | R1 收银台（与 `device_id` 绑定）；未传时按设备绑定回填，缺绑定 → `RETAIL_TXN_REGISTER_REQUIRED` |
| `receipt_no` | `retail_transactions.receipt_no` | 终端生成，同店唯一；平台不补号 |
| `occurred_at` | `occurred_at` | 终端本地成交时刻，**不重算**；`submitted_at` 由服务端写（只读，用于度量离线时长） |
| `business_date` | `business_date` | 服务端按 `store_profile` 营业日切点推导；客户端值仅审计比对，不一致记 warning 不阻塞 |
| `unit_price` / `price_source` / `promotion_hits` | `retail_transaction_lines.*` | R3 `PriceQuote` 快照，**不重新求值**（D-R45） |
| `discounts[]` | `retail_transaction_discounts` | 行级分摊事实；尾差行 `source='rounding'` |
| `payments[].external_ref` | `retail_payments.external_ref` | 外部参考号（字段已存在），`(tender_type, external_ref)` 唯一（D-R51） |
| `settlement_posted` | 回执派生（不落列） | 班次已关 / 日结已过 → `false` + 日结后调整 + `tasks`（D-R48） |

**B. 校验顺序（fail-fast，V1 命中即返回，不进入后续校验）**

| # | 规则 | 错误码 |
|---|---|---|
| V1 | `(store_id, device_id, local_seq)` 命中既有交易 → 返回原单 `duplicate=true`（HTTP 200） | —（不是错误） |
| V2 | 门店可营业：**只调** `StoreProfileService.is_store_open(location_id, at)`（R1 唯一判定，不另写开关组合） | `RETAIL_TXN_STORE_CLOSED` |
| V3 | 班次归属：`shift.store_id = store_id` 且 `shift.status ∈ {open, suspended}`；已关 → **不阻塞**，标迟到交易 | `RETAIL_TXN_SHIFT_MISMATCH`（归属错才报） |
| V4 | 营业日推导：**只调** `retail_common.resolve_business_date(occurred_at, store_profile.day_cutoff_time)`；与客户端不一致只记 warning，不采信客户端值 | —（warning） |
| V5 | listing 有效（可售 + 有效期 + 非禁售）；退货不受限（R5） | `RETAIL_TXN_LISTING_INVALID` |
| V6 | 称重商品必须由条码 / PLU 命中 `item_barcodes`（`is_sales_uom`）；数量 3 位小数、金额 2 位 | `RETAIL_TXN_WEIGHTED_PLU_REQUIRED` / `RETAIL_TXN_PRECISION_INVALID` |
| V7 | 行恒等式：`line_gross ≈ unit_price × quantity`（截到分）、`line_net = line_gross − discount_allocated ≥ 0` | `RETAIL_TXN_AMOUNT_MISMATCH` |
| V8 | 头恒等式：`net = gross − discount`、`paid = net + tax + rounding`、`change = paid − net` | `RETAIL_TXN_AMOUNT_MISMATCH` |
| V9 | 支付合计：`Σ direction='in' = paid_amount`，找零只允许现金 | `RETAIL_TXN_PAYMENT_MISMATCH` |
| V10 | 手工改价必须带 `manual_price_reason` + `approved_by_employee_id` | `RETAIL_TXN_MANUAL_PRICE_UNAPPROVED` |
| V11 | 分摊合计：`Σ discounts.amount = header.discount_amount` 且与行 `discount_allocated` 汇总一致 | `RETAIL_TXN_DISCOUNT_SUM_MISMATCH` |
| V12 | 促销快照：`rule_id` 存在且 `rule_version ≤` 当前版本（不重算、不改价） | `RETAIL_TXN_PROMOTION_SNAPSHOT_STALE` |
| — | 作废窗口（D-R50）：跨日 / 已日结 → 引导退货 | `RETAIL_TXN_VOID_WINDOW_EXPIRED` |

**C. 折扣分摊算法（D-R51，服务层唯一实现）**

```python
def allocate(total, weights):
    """按行金额比例分摊头级折扣：逐行截断到分，尾差入最后一行。"""
    base, acc, out = sum(weights), Decimal("0"), []
    for index, weight in enumerate(weights):
        if index == len(weights) - 1:
            share = total - acc                    # 尾差入最后一行
        else:
            share = (total * weight / base).quantize(Decimal("0.01"), ROUND_DOWN)
            acc += share
        out.append(share)
    return out
```

约束：`weights` 用行 `line_gross`（不扣先行折扣）；舍入一律 `ROUND_DOWN`；尾差行写 `source='rounding'` 便于对账回溯；`Σ out == total` 由断言保证。

**D. 状态迁移（`status` × `posting_state`）**

| 事件 | 前置 `status` | 后置 `status` | 后置 `posting_state` | 副作用 |
|---|---|---|---|---|
| `submit`（幂等未命中） | — | `posted` | `pending` | 落头 / 行 / 支付 / 折扣 + V1–V12 |
| `submit`（幂等命中） | 任意 | 不变 | 不变 | 返回原单 `duplicate=true`，**不重复扣库** |
| `post` 成功 | `posted` | `posted` | `posted` | `inventory_issue` 过账（`source_doc_id=transaction_id`） |
| `post` 失败 | `posted` | `posted` | `failed` | `posting_error` + `tasks(origin_key='retail_transaction:<id>:post')`，可重试 |
| `void`（未日结） | `posted` | `voided` | 不变 | 新建反向交易 `reversal_of_transaction_id` + 库存冲正；原单只改状态 |
| `void`（跨日 / 已日结） | `posted` | 拒 | — | `RETAIL_TXN_VOID_WINDOW_EXPIRED` → R5 退货 |
| 迟到提交 | — | `posted` | `pending` | `settlement_posted=false` + 日结后调整 + `tasks` |

**E. 过账时序（幂等）**

1. `submit` → `posting_state='pending'`；
2. `post` 先按 `(source_doc_type='retail_transaction', source_doc_id)` 查 `inventory_issue`，已存在直接返回（幂等）；
3. 调 `inventory_issue_service` 按交易行生成出库（数量正数、方向出库，含 bom 展开）；
4. 成功 → `posted`；失败 → `failed` + `posting_error` + `tasks`；
5. 重试 = 重调 `retail_transaction.post`（不新建交易、不改金额）。

**F. R4 测试清单（按 B/D 逐条落）**

| 用例 | 覆盖 |
|---|---|
| `test_replay_returns_original_transaction` / `test_submit_does_not_double_issue` / `test_local_seq_conflict_rejected` | V1 / D-R46 |
| `test_store_closed_rejected` | V2 |
| `test_shift_mismatch_rejected` | V3 |
| `test_late_transaction_after_shift_close` | V3 / D-R48 |
| `test_listing_invalid_rejected` / `test_listing_inactive_ok_for_return` | V5 |
| `test_weighted_item_requires_barcode` / `test_quantity_scale_rejected` | V6 |
| `test_line_amount_identity` / `test_header_amount_identity` | V7 / V8 |
| `test_payment_sum_equals_paid_amount` | V9 |
| `test_manual_price_requires_reason_and_approver` | V10 |
| `test_discount_allocation_remainder_on_last_line` | V11 / D-R51 |
| `test_promotion_snapshot_not_reevaluated` | V12 / D-R45 |
| `test_void_same_day_creates_reversal` / `test_void_after_day_close_rejected` / `test_posted_transaction_is_immutable` | D-R50 |
| `test_posting_failure_keeps_transaction_posted` / `test_post_is_idempotent` | D-R43 / E |
| `test_pending_posting_visible_for_shift_close` | D-R52 |

#### 12.7.10 R4 复核：单一事实源 × 元数据模型（v0.20）

> 复核对象：§12.7.8 / §12.7.9 与四张 R4 对象 YAML 的实际声明（不是设计稿）。方法同 §12.7.7：**同一事实是否只在一个地方可写**、**同一判定是否只实现一次**、**元数据是否承载住了口径**。

**A. 复核结论（7 项，均已在本轮修正或落为裁定）**

| # | 问题（证据） | 性质 | 处理 |
|---|---|---|---|
| 1 | 折扣额在**三处可写**：`retail_transactions.discount_amount`、`retail_transaction_lines.discount_allocated`、`retail_transaction_discounts.amount`；V11 同时约束三者 → 可「三方各写一半」仍各自自洽 | 双源 | **D-R53**：明细为唯一真源，行 / 头为只读派生 |
| 2 | 幂等键在**三处判定**：`uq_retail_transaction_offline_key` 唯一索引、V1 服务层查询、§12.7.3 守卫 `idempotent_key` | 规则复制 | **D-R54**：守卫撤掉幂等判定，只留索引 + 服务层「查到即返回原单」 |
| 3 | `settlement_posted` 声明「回执派生不落列」，但 D-R48 要生成日结后调整、D-R52 要 R6 查在途 → **无载体可查** | 悬空引用 | **D-R55**：只读投影 `v_retail_transaction_late_settlement`，禁止加标记列 |
| 4 | `retail_transaction_discounts` 声明 `business_key: [transaction_id, line_no, source]`，但索引只有非唯一 `ix_retail_transaction_discount_line` | 元数据自相矛盾 | **D-R56**：business_key 必须有同名唯一索引（R4 补 `uq_retail_transaction_discount_key`） |
| 5 | 四张表 `semantics.readonly_always` **全为空**，而 §12.7.8 B 声称「11 个只读派生」 | 元数据未承载 | **D-R57**：R4 补头 10 + 行 5 个 `readonly_always`，与 D-R34 同口径 |
| 6 | `retail_payments.external_ref` 字段已存在，但 §12.7.8 此前写成「新增 `tender_ref`」；且该表无 `store_id`，唯一键不可能带店 | 事实错误 | 已改为 `uq_retail_payment_external_ref(tender_type, external_ref)`（空值不约束） |
| 7 | `retail_transactions.register_id` 有列但 DTO / 映射没有；支付 `status / authorized_at / captured_at` 未定写入方 | 契约漏项 | DTO 补 `register_id`；R4 **只写** `direction / amount / tender_type / external_ref`，三个支付状态列留空由外部接入方回写（不新增枚举值） |

**B. 新增裁定（D-R53…D-R57）**

| 编号 | 唯一真源 | 派生 / 只读 | 被禁止 |
|---|---|---|---|
| D-R53 折扣三层 | `retail_transaction_discounts`（`transaction_id + line_no + source` 唯一） | 行 `discount_allocated = Σ 本行明细`、头 `discount_amount = Σ 行`，均由服务层写入前计算、落库后只读 | 直接改行 / 头折扣额；三处各自校验；把 `source='rounding'` 当第二种真源 |
| D-R54 幂等判定 | DB 唯一索引 `uq_retail_transaction_offline_key` | 服务层「查到即返回原单 `duplicate=true`」 | 守卫再查一次；终端重试新建单；用 `receipt_no` 当幂等键 |
| D-R55 迟到结算可见性 | 事实 = 交易 `business_date` / `submitted_at` + `store_day_close.closed_at` | 只读投影 `v_retail_transaction_late_settlement`（`status='posted'` 且 `submitted_at > 日结 closed_at` 或 `business_date <` 已关日结日） | 在交易表加 `settlement_posted` / `late_flag` 列；R6 自己再算一套 |
| D-R56 business_key 即唯一键 | YAML `semantics.business_key` 必须对应同名唯一索引 | 迁移脚本照抄快照 | 声明 business_key 却只建普通索引；在服务层模拟唯一性 |
| D-R57 只读派生收敛 | 金额 / 时间戳 / 投影状态只由服务层或过账适配写 | 头 `submitted_at / gross_amount / discount_amount / net_amount / tax_amount / rounding_amount / paid_amount / change_amount / posting_state / posting_error`；行 `line_gross / discount_allocated / line_net / tax_amount / promotion_hits` | 终端直传最终金额；守卫重算金额；UI 可编辑派生列 |

**C. 已同步修正（v0.20）**

- §12.7.8 A：D-R45 措辞改为「`evaluate_line` 只服务报价端点 + 提交，落账不调用求值」；D-R51 改用既有 `external_ref`；
- §12.7.8 B：新表行补 `uq_retail_transaction_discount_key`；只读列表补 `submitted_at` 与行 `tax_amount`；字段补齐行改为「索引补齐」；
- §12.7.9 A：DTO 补 `register_id`、`payments[].external_ref`、`submitted_at` 服务端写入说明；
- §12.7.9 B：V2 写死 `StoreProfileService.is_store_open`、V4 写死 `retail_common.resolve_business_date`；
- §12.7.3：守卫判定去掉 `idempotent_key`（D-R54）。

**D. 复核后仍保留的「看似双写」（合法）**

| 现象 | 为什么不是双源 |
|---|---|
| `receipt_no` 与 `(store, device, local_seq)` 都唯一 | 前者是**可读凭证号**（终端生成、同店唯一），后者是**幂等键**（机器维度）；两者语义不同、互不推导（D-R46） |
| `posting_state` 与 `inventory_issue` 都存在 | `posting_state` 是投影（只由 `retail_posting` 写），重建依据是过账单据；D-R43 已限定「投影不反推业务状态」 |
| `status='posted'` 与 `posting_state='failed'` 并存 | 交易是事实、库存是投影，失败隔离是刻意设计（§12.7.8 D-R49） |

#### 12.7.11 R6 实现契约（日结对账，v0.21）

> 依据：第四轮研究 [research-retail-day-close-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-day-close-2026-12-14.md)；R0 骨架 `meta/schemas/store_day_closes.yaml` / `store_day_close_lines.yaml`（v570 前先按本节修正）；R1 `CashDrawerService.day_totals` / `StoreShiftService` 已落地；R4 `retail_payments` / `retail_transactions` 已落地。

**A. 待裁决与裁定（D-R58–D-R69）**

| 编号 | 唯一真源 | 派生 / 只读 | 被禁止 |
|---|---|---|---|
| D-R58 日结快照唯一落点 | `store_day_close_lines`（`store_day_close_id + tender_type` 唯一）是逐 tender 期望 / 声明 / 差异的唯一快照 | 头 `transaction_count / sales_net_amount / refund_amount / discount_amount` 为只读汇总，由服务层一次写入 | 头 `expected_by_tender / declared_by_tender / diff_by_tender / diff_total` 四列（v570 删除）；从快照回写支付 / 生成凭证 |
| D-R59 日结状态 | `store_day_close.status` 单表 `_transition`（D-R35） | 行状态由头 `status` + `diff_amount` / `diff_type` 派生，不落列 | `is_locked` 第二状态列（v570 删除）；行 `status` 列与 `store_day_close_line_status` 枚举（v0.22 删除）；端点 / 任务里散写 `if status == ...` |
| D-R60 期望口径 | `retail_payments`：`Σ direction='in' − Σ direction='out'`，join `retail_transactions.status='posted'` 与 `business_date` | 行 `expected_amount` 只读；现金期望不含备用金；`day_totals` 只做交叉断言 | 日结自写 `SUM(payments)`；把 `opening_float` 加进期望；按 `posting_state` 过滤交易 |
| D-R61 声明口径 | 现金 = `Σ(cash_drawer_sessions.closing_count − opening_float)`（仅 `status='closed'`，且每个 closed 班次**恰一条**钱箱记录）；非现金 = `Σ store_shift_declarations(type='tender_declaration')` | 行 `declared_amount` 只读快照；日结层不再录入；无已关箱 / 多箱记录阻断 | 日结二次录入声明；缺声明默认 0；在 R6 重算钱箱溢短 |
| D-R62 日结边界 | 门店营业日 tender 对账 + 关账锁定 | 财务过账、渠道账单、总账期间均在域外 | 生成总账分录；接微信 / 支付宝账单；复用财务期间语义 |
| D-R63 班次边界 | 班次 / 钱箱事实在 R1 | 日结只读汇总；关账前所有班次必须 `closed` | 日结改班次 / 钱箱；把 `blind_closed` 当完成；回写 `closing_count` |
| D-R64 差异出口 | `tasks`（`origin_key=store_day_close:<id>:variance:<tender>`）+ 既有 `inventory_issue` / 冲正交易 | 差异任务幂等；迟到交易沿用 R4 `retail_transaction:<id>:late_settlement` | 新建凭证表；改交易 / 支付 / 班次；重复建任务 |
| D-R65 在途阻断 | `retail_transactions.posting_state ∈ {pending, failed}` | 关账前置检查 + `tasks(origin_key='store_day_close:<id>:in_transit')` | 忽略在途交易；R6 代过账；提供 `force` 关账 |
| D-R66 差异审批 | 阈值（现金 `retail.cash_variance_threshold`，默认 20；非现金 0）+ 对应差异任务完成 | `diff_type` 单函数分类；只有超阈值 / 非现金差异阻塞关账 | 自动调账；只警告不建任务；现金与非现金两套阈值实现 |
| D-R67 关账终态 | `status='closed'` | 关账前可重复 `reconcile` | `reopen`；修改已关账快照；把「反结账」当成年结后能力 |
| D-R68 幂等与并发 | `(store_id, business_date)` 唯一 + 条件更新 `WHERE status != 'closed'` | `ensure` / `reconcile` / `close` 均幂等；重复 `close` 返回原快照 | 重复建日结单；重复建任务；并发双写 |
| D-R69 下钻与只读投影 | 支付行 / 交易行 / 钱箱会话 / 班次声明 | 视图 `v_retail_transaction_late_settlement`、`v_retail_day_close_payment_detail` | 从快照反推明细；在日结表冗余支付明细 |

现金口径必须写成一条可断言的等式（D-R60 / D-R61）：

```
expected_by_tender[cash] = Σ retail_payments(cash, in) − Σ retail_payments(cash, out)
declared_by_tender[cash] = Σ (cash_drawer_sessions.closing_count − opening_float)
diff_by_tender[cash]     = declared − expected
                         = Σ (closing_count − expected_cash)     # 与 R1 钱箱溢短同一个数
day_totals.expected_cash − opening_float == expected_by_tender[cash]
```

非现金：

```
declared_by_tender[t] = Σ store_shift_declarations(type='tender_declaration', tender_type=t)
                         WHERE shift.store_id = store AND shift.business_date = date
```

**B. 对象与元数据清单（v570）**

| 表 / 对象 | 变更 | 关键列 | 索引 |
|---|---|---|---|
| `store_day_closes` | **改**：删 `expected_by_tender` / `declared_by_tender` / `diff_by_tender` / `diff_total` / `is_locked`；保留 `status` / 四个头级汇总 / `closed_by_employee_id` / `closed_at` / `note` | `status` 唯一工作流状态；`diff_total` 改查询聚合 | `uq_store_day_close_store_date`、`ix_store_day_close_status` |
| `store_day_close_lines` | **改**：删 `status`；`expected_amount` / `declared_amount` / `diff_amount` / `diff_type` 全部只读；`tender_type` 不写 `enum_values`；行集合 = 期望 ∪ 声明 | `tender_type` 走 DB 枚举 `tender_type`（与 R1 同口径） | `uq_store_day_close_line_tender`、`ix_store_day_close_line_diff_type` |
| 枚举 | **v570 播种** 2 个：`store_day_close_status`(5) / `store_day_close_diff_type`(5)；`store_day_close_line_status` 随行 `status` 删除 | 与 YAML `enum_values`、DB CHECK 三处一致（D-R33） | `v561` 只播了 R1 枚举，**不能沿用旧注释** |
| 权限码 | **v570 播种** 3 个：`retail:reconcile_day_close` / `retail:close_day` / `retail:approve_day_close_variance` | `actions[].authorization.permission` 与迁移一致 | 迁移只播权限码，不绑权限集 |
| 控制参数 | `retail.cash_variance_threshold`（默认 20，org / store） | 现金差异审批阈值（D-R28） | 幂等落 `control_parameter_defs` |
| 只读视图 | `v_retail_transaction_late_settlement`（R4 欠账，D-R55）+ `v_retail_day_close_payment_detail`（日结 × tender × 支付行） | 视图不参与写路径 | 随 v570 建；定义变更须 DROP + CREATE |

`readonly_always` 清单：头 `transaction_count / sales_net_amount / refund_amount / discount_amount`；行 `expected_amount / declared_amount / diff_amount / diff_type`。`closed_by_employee_id / closed_at / note` 只由 `close` 动作写。

YAML 同步项（v570 前完成）：① 删除头三 JSON 列、`diff_total`、`is_locked`、行 `status`，并清理 `description` / `ui_view_config` 对它们的引用；② 行 `tender_type` 删除 `enum_values`，只保留 `value_help.source.enum`（DB 枚举唯一真源）；③ `store_day_closes.yaml` 增 `actions[]` / `action_runtime[]` / `guards[]`（`reconcile` / `close`）；④ 行 `declared_amount` / `diff_type` 标 `semantics.readonly_always: true`；⑤ 行 `note` 更名 `diff_reason`（或 description 写清「差异原因」，与头 `note` 区分）；⑥ `business_key` 与唯一索引同名（D-R56）；⑦ 顶部注释的迁移号改正为 v570。

**C. 服务落点与单一函数**

| 函数 | 职责 | 复用 / 禁止 |
|---|---|---|
| `StoreDayCloseService.ensure_day_close(store_id, business_date, actor)` | 幂等取 / 建 `open` 日结单 | 唯一键兜底；不重复建单 |
| `StoreDayCloseService.reconcile(day_close_id, actor)` | 计算期望 / 声明 / 差异，写行快照，推进 `counting` / `balanced` / `diff_pending` | 只调 `expected_totals` / `declared_totals` / `classify_diff` |
| `StoreDayCloseService.close(day_close_id, payload, actor)` | 守卫通过后置 `closed` + 写关账人 / 时间 + 差异任务 | 不改交易 / 支付 / 班次 |
| `StoreDayCloseService.expected_totals(store_id, business_date)` | 唯一期望口径：现金调 `CashDrawerService.day_totals().cash_net`，非现金查 `retail_payments` | 禁止另写现金 SUM（D-6）；`posting_state` 不参与 |
| `StoreDayCloseService.declared_totals(store_id, business_date)` | 唯一声明口径：现金 `closing_count − opening_float`，非现金班次声明 | 禁止日结层二次录入 |
| `StoreDayCloseService.classify_diff(lines)` | 唯一差异分类：`none / shortage / overage / tender_mismatch / other` | 串账判定：`Σ diff ≈ 0` 且 ≥2 个 tender 非零 |
| `StoreDayCloseService.variance_tasks(day_close)` | 按 `origin_key` 幂等 upsert 差异任务 | 不重复建任务 |
| `StoreDayCloseService.in_transit_transactions(store_id, business_date)` | 查 `posting_state ∈ {pending, failed}` | 只读 R4 事实 |
| `StoreDayCloseService.payment_detail(day_close_id, tender_type)` | 下钻支付行 + 交易 + 抹零 / 退款 | 从事实表查，不读快照 |

差异分类伪代码（唯一实现）：

```python
def classify(diff, total_diff, non_zero_count):
    if abs(diff) < Decimal("0.005"):
        return "none"
    if abs(total_diff) < Decimal("0.005") and non_zero_count >= 2:
        return "tender_mismatch"          # 串账：各 tender 有差异但合计为零
    return "shortage" if diff < 0 else "overage"
```

**D. 端点与 DTO**

| 端点 | 方法 | 语义 |
|---|---|---|
| `/api/v1/retail/day-close` | POST | 幂等取 / 建日结单并返回当前快照（`store_id` + `business_date`） |
| `/api/v1/retail/day-close/{id}/reconcile` | POST | 重算期望 / 声明 / 差异；`closed` 拒绝 |
| `/api/v1/retail/day-close/{id}/close` | POST | 守卫 + 关账锁单 + 差异任务；幂等 |
| `/api/v1/retail/day-close/{id}` | GET | 读日结快照 + blockers + 迟到交易数 |
| `/api/v1/retail/day-close/{id}/payments` | GET | 按 `tender_type` 下钻支付行 / 交易 / 抹零 / 退款 |

```json
{
  "store_id": 12,
  "business_date": "2026-12-14"
}
```

```json
{
  "success": true,
  "data": {
    "day_close_id": 301,
    "status": "diff_pending",
    "lines": [
      {"tender_type": "cash", "expected_amount": "4820.00",
       "declared_amount": "4800.00", "diff_amount": "-20.00",
       "diff_type": "shortage"}
    ],
    "blockers": {"open_shift_count": 0, "missing_drawer_shifts": [],
                 "missing_declarations": [],
                 "in_transit_transaction_count": 0},
    "late_transaction_count": 1
  }
}
```

```json
{
  "note": "现金短款 20 元，差异任务已审批",
  "closed_by_employee_id": 771
}
```

```json
{
  "success": true,
  "data": {
    "day_close_id": 301, "status": "closed",
    "closed_at": "2026-12-15 03:10:00",
    "duplicate": false,
    "variance_task_ids": ["TASK-20261215-0007"]
  }
}
```

| API 字段 | DB 落点 | 口径 |
|---|---|---|
| `lines[].expected_amount` | `store_day_close_lines.expected_amount` | 支付行净额快照，只读（D-R60） |
| `lines[].declared_amount` | `store_day_close_lines.declared_amount` | 钱箱缴款 / 班次声明聚合，只读（D-R61） |
| `lines[].diff_amount` / `diff_type` | 同名列 | `declared − expected`；分类单函数（D-R66） |
| `blockers.open_shift_count` | `store_shifts.status ∈ {open, suspended, blind_closed}` | 关账前置（D-R63） |
| `blockers.missing_drawer_shifts` | `store_shifts.closed` 但无 `cash_drawer_sessions.status='closed'` | 现金声明前置（D-R61） |
| `blockers.missing_declarations` | `store_shift_declarations` 缺失的 tender 列表 | 期望非零但无声明（D-R61） |
| `blockers.in_transit_transaction_count` | `retail_transactions.posting_state ∈ {pending, failed}` | 关账前置（D-R65） |
| `late_transaction_count` | `v_retail_transaction_late_settlement` | 只读投影（D-R55 / D-R69） |
| `duplicate` | `close` 命中已关账时置真 | 幂等回执（D-R68） |

**E. 校验顺序（fail-fast，命中即返回）**

| # | 规则 | 错误码 |
|---|---|---|
| V1 | 门店存在且 `warehouse_role='store'`；`business_date` 由服务端按 `day_cutoff_time` 解析，不接受客户端覆盖 | `RETAIL_DAY_CLOSE_INVALID` |
| V2 | `reconcile` 仅允许 `open / counting / diff_pending`；`closed` 直接拒绝 | `RETAIL_DAY_CLOSE_LOCKED` |
| V3 | 所有班次 `status='closed'`；`open / suspended / blind_closed` 均阻断 | `RETAIL_DAY_CLOSE_SHIFT_OPEN` |
| V4 | 期望非零的 tender 必须有声明（现金由 V4b 的钱箱记录保证；非现金由 `tender_declaration` 保证） | `RETAIL_DAY_CLOSE_DECLARATION_MISSING` |
| V4b | 每个 `closed` 班次必须恰有一条 `cash_drawer_sessions.status='closed'` 的钱箱记录（`closing_count` 非空）；0 条 → `MISSING`，多条 → `AMBIGUOUS` | `RETAIL_DAY_CLOSE_DRAWER_MISSING` / `RETAIL_DAY_CLOSE_DRAWER_AMBIGUOUS` |
| V5 | 无 `posting_state ∈ {pending, failed}` 在途交易；命中则建 / 更新 in-transit 任务 | `RETAIL_DAY_CLOSE_TXN_IN_TRANSIT` |
| V6 | 内部断言：`expected_by_tender` 合计 = 支付行净额合计；现金 = `day_totals.cash_net` | `RETAIL_DAY_CLOSE_EXPECTED_MISMATCH` |
| V7 | 现金声明 = `Σ(closing_count − opening_float)`；不得为负 | `RETAIL_DAY_CLOSE_DECLARED_MISMATCH` |
| V8 | 差异分类与行 `diff_amount` 重算一致；串账只在合计约零时成立 | `RETAIL_DAY_CLOSE_DIFF_INVALID` |
| V9 | 超阈值 / 非现金差异对应 `variance` 任务必须 `done` | `RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED` |
| V10 | `close` 已 `closed` → 返回原快照 `duplicate=true`；并发条件更新失败 → 重读返回 | —（不是错误） |

**F. 状态迁移与幂等**

| 事件 | 前置 `status` | 后置 `status` | 副作用 |
|---|---|---|---|
| `ensure_day_close` | — | `open` | 按唯一键取 / 建；不计算 |
| `reconcile`（无声明） | `open / counting / diff_pending` | `counting` | 写期望快照；等待补声明 |
| `reconcile`（差异全零） | `open / counting / diff_pending` | `balanced` | 写行快照；不建任务 |
| `reconcile`（有差异） | `open / counting / diff_pending` | `diff_pending` | 写行快照 + 幂等 upsert 差异任务 |
| `close`（守卫通过） | `balanced / diff_pending` | `closed` | 写 `closed_by` / `closed_at` / `note`；置锁；差异任务保留 |
| `close`（已关账） | `closed` | `closed` | 返回原快照 `duplicate=true`，不新建任务 |
| `reconcile`（已关账） | `closed` | 拒 | `RETAIL_DAY_CLOSE_LOCKED` |

约束：`closed` 后不提供 `reopen`；迟到交易仍可入库，但不回写快照，只保留 R4 的 `late_settlement` 任务（D-R20 / D-R48 / D-R67）。

**G. 验收映射与测试清单**

| §7 R6 验收 | 测试 | 断言 |
|---|---|---|
| ① 差异只生成任务与既有调整单据 | `test_day_close_variance_creates_tasks_without_touching_payments` | 任务数 = 差异 tender 数；支付 / 交易行金额不变 |
| ② 关账后只读 | `test_day_close_closed_is_terminal` / `test_day_close_reconcile_after_close_rejected` | `closed` 后 `reconcile` / 改金额均拒；已存在行不变 |
| ③ 期望与支付行逐 tender 对平 | `test_day_close_expected_equals_payment_sum_by_tender` | 每个 tender `expected == Σ payments` |
| ④ 按 tender 归集且可下钻 | `test_day_close_drilldown_by_tender` | 下钻返回的 `payment_id` 集合与聚合来源一致 |
| ⑤ 抹零 / 退款可定位 | `test_day_close_rounding_drilldown` / `test_day_close_refund_drilldown` | 返回 `rounding_amount != 0` 的交易与 `direction='out'` 支付行 |
| ⑥ 班次 / 声明前置 | `test_day_close_requires_all_shifts_closed` / `test_day_close_requires_drawer_session` / `test_day_close_requires_declaration` | 对应错误码；不产生 `closed` |
| ⑦ 在途过账阻断 | `test_day_close_blocks_pending_posting` | `RETAIL_DAY_CLOSE_TXN_IN_TRANSIT` + in-transit 任务 |
| ⑧ 幂等 / 不重开 | `test_day_close_close_is_idempotent` / `test_day_close_has_no_reopen` | 重复 `close` 返回原快照；无 reopen 端点 / 动作 |
| ⑨ 现金差异 = 钱箱溢短 | `test_day_close_cash_matches_drawer_variance` | `diff_cash == Σ(closing_count − expected_cash)` |
| ⑩ 串账分类 | `test_day_close_classifies_tender_mismatch` | 两个 tender 反号且合计约零 → `tender_mismatch` |
| v0.22 复核：tender 可扩展 | `test_day_close_tender_type_extensible` | 新增 DB 枚举 tender（如 `stored_value`）后日结行仍可落库、无 CHECK 失败 |
| v0.22 复核：迟到现金桥接 | `test_day_close_late_cash_bridge` | `day_diff == Σ stored_over_short − late_cash_net` |
| v0.22 复核：仅有声明的 tender | `test_day_close_declared_only_tender` | 期望 0 / 声明 > 0 的行存在且分类为 `overage` |
| v0.22 复核：`diff_total` 不落库 | `test_day_close_diff_total_is_computed` | 表无 `diff_total`；响应合计 = Σ 行 |

迁移 / 元数据测试：`meta/tests/migrations/test_v570_store_day_close.py`（两表 DDL 与快照逐字一致、`migrate / verify / rollback / 幂等`、3 枚举三处一致、3 权限码、参数幂等）；服务测试 `meta/tests/service/retail/test_store_day_close_service.py`；守卫 `test_retail_day_close_guards.py`；契约 `meta/tests/api/test_retail_day_close_api.py`。

**H. 与既有裁决的边界**

- D-6：现金合计只允许调 `day_totals`，R6 不自写 SUM；日结与关箱共用同一口径。
- D-R9：差异不改交易 / 支付 / 班次，只落任务与既有调整单据。
- D-R22：日结行是关账时点快照，不是账务真源；下钻一律回事实表。
- D-R28：现金阈值与审批沿用 `retail.cash_variance_threshold`，不另造参数。
- D-R48 / D-R55：迟到交易 200 + `settlement_posted=false`；R6 只消费 `v_retail_transaction_late_settlement`，不把迟到交易塞回快照。
- D-R52：R6 负责「关账前看见在途」；R4 只保证 `posting_state` 可查。
- D-R20：迟到交易是「新事实」，不是对已关账行的修改；`closed` 的只读约束只作用于已存在行。
- D-R35 / D-R57：单表状态机 + 只读派生字段，R6 不新增第二套状态机或可编辑派生列。
- D-R70 / D-R72 / D-R73：`tender_type` 值域只认 DB 枚举；行状态与头 `diff_total` 不落库，改查询派生。
- D-R76：R1 `expected_cash` 是关箱时点快照，R6 现金差异用实时支付行重算；二者用 `day_diff = Σ stored_over_short − late_cash_net` 桥接。
- D-R77：日结行集合 = 期望 tender ∪ 声明 tender，缺省 0；不允许只建期望 tender。
- R1.5 补充项：`cash_drawer_sessions` 允许多次开 / 关箱，但每次的 `opening_float` 都取班次 `start_amount`，多箱场景会重复扣备用金；R6 先用「每班次恰一条 closed 钱箱」阻断，若业务确需多箱，R1.5 改为「后一箱 `opening_float` = 前一箱 `closing_count`」后再放开。同步给 `cash_drawer_sessions.expected_cash` 补 `readonly_always`（D-R79）。

#### 12.7.12 R6 复核：单一事实源 × 元数据模型（v0.22）

> 复核对象：§12.7.11 与两份 R6 YAML（`store_day_closes.yaml` / `store_day_close_lines.yaml`），并交叉检查 R1 `cash_drawer_sessions` / `store_shift_declarations` 与 R4 `retail_payments`。方法同 §12.7.7 / §12.7.10：**同一事实是否只在一个地方可写**、**同一判定是否只实现一次**、**元数据是否承载住了口径**。

**A. 复核结论（10 项）**

| # | 问题（证据） | 性质 | 处理 |
|---|---|---|---|
| 1 | `store_day_close_lines.tender_type` 在 YAML 固化了 6 个 `enum_values`（cash / card / wechat / alipay / voucher / other）；R1 `store_shift_declarations.tender_type` 明确**不写** `enum_values`（其 YAML 注释：DB 枚举 `tender_type` 唯一真源且可扩，写 YAML 会生成 CHECK，门店新增支付方式就得改 DDL） | 同一值域两个真源，且 R6 截断 R1 的扩展性 | **D-R70**：R6 行 `tender_type` 与 R1 同口径，删 `enum_values`，只留 `value_help.source.enum` |
| 2 | `store_day_close_lines.declared_amount`（L161–174）、`diff_type`（L192–235）均无 `readonly_always`，UI 可编辑；与 §12.7.11 B「声明只来自 R1、分类由服务算」冲突 | 元数据未承载只读契约 | **D-R71**：两列补 `readonly_always`，只由 `declared_totals` / `classify_diff` 写 |
| 3 | `store_day_close_lines.status`（L237–274）是头 `status` + `diff_amount` 的派生，却作为独立枚举列存储；与 D-R35 / D-R59 的「单表状态机」冲突 | 第二状态机风险 | **D-R72**：删除行 `status` 列与 `store_day_close_line_status` 枚举；行状态由头状态 + `diff_type` 计算 |
| 4 | 头 `diff_total`（L255–269）与行 `diff_amount` 是同一事实的两份存储；行重算后头列可能漂移 | 派生值重复存储 | **D-R73**：删除 `diff_total`；头级合计由查询 `Σ diff_amount` 或视图返回 |
| 5 | 两份 YAML 顶部仍写「R6 / v560 待建」「枚举类型在 R1b v561 播种」（`store_day_closes.yaml` L1/L10；`store_day_close_lines.yaml` L1/L9）；事实是 R6 = v570，v561 未播日结枚举 | 元数据注释与事实不符 | **D-R74**：v570 前改正注释；注释中的迁移号 / 枚举播种位置必须与 §12.1 一致 |
| 6 | `store_day_closes.yaml` 无 `actions[]` / `action_runtime[]` / `guards[]`，而 §12.7.3 已声明 `store_day_close.reconcile` / `close` 与 `retail_day_close_reconcile` / `retail_day_close` | 元数据未承载动作契约 | **D-R75**：v570 前补齐三件套；guard 未实现前不得先写名（fail-closed） |
| 7 | R1 `cash_drawer_sessions.expected_cash` 是**关箱时点快照**（YAML L214–226），R6 现金期望用 `day_totals().cash_net` **实时聚合**；班次关箱后、日结前到达的迟到现金（D-R48 允许）会让两者差一笔 | 跨表双源 | **D-R76**：R6 用实时口径；`day_diff = Σ stored_over_short − late_cash_net`；区分「迟于班次」与「迟于日结」 |
| 8 | 日结行只按「期望 tender」生成，无法表达「期望 0、声明 > 0」的长款 tender；`expected_amount` / `declared_amount` 又都是 `required`、无 default | 行集合不完整 | **D-R77**：行集合 = 期望 ∪ 声明；缺省 0 由服务写，不给 DB default |
| 9 | 头 `note`（关账说明）与行 `note`（差异原因）同名不同义；「超阈值必须有原因」无法用字段级 `required` 表达 | 语义重叠 + 元数据表达力边界 | **D-R78**：行 `note` 更名 `diff_reason`；条件必填由服务层 V9 强制，YAML 注释写明 |
| 10 | `cash_drawer_sessions.expected_cash` 只由关箱服务写，但没有 `readonly_always`；`opening_float` 有 | R1 元数据缺口 | **D-R79**（R1.5）：补 `readonly_always`；`closing_count` 保持可写 |

**B. 新增裁定（D-R70–D-R79）**

| 编号 | 唯一真源 | 派生 / 只读 | 被禁止 |
|---|---|---|---|
| D-R70 支付方式值域 | DB 枚举 `tender_type`（可扩） | R6 行只保留 `value_help.source.enum` | 在 YAML 固化 6 个 `enum_values`；在 R6 另造 tender 枚举 |
| D-R71 行金额与分类只读 | `declared_totals` / `classify_diff` 的写入结果 | `declared_amount` / `diff_amount` / `diff_type` 落库后只读 | 手工改声明 / 差异类型；UI 编辑派生列 |
| D-R72 行状态不落库 | 头 `status` + 行 `diff_amount` / `diff_type` | 行状态由服务 / 视图计算 | 行 `status` 列；`store_day_close_line_status` 枚举；行级独立流转 |
| D-R73 头差异不落库 | 行 `diff_amount` | 头合计 = `Σ 行 diff_amount`（查询 / 视图） | 头 `diff_total` 列；头行两份差异合计 |
| D-R74 注释即契约 | §12.1 迁移清单 | YAML 顶部注释的迁移号 / 枚举位置随清单更新 | 注释写 v560 / v561 而实际是 v570 / v570；注释与事实不符 |
| D-R75 动作三件套 | `actions[]` + `action_runtime[]` + `guards[]` + 权限码同批登记 | `retail_day_close_reconcile` / `retail_day_close` | 只有服务没有动作；先写未实现的 guard 名 |
| D-R76 现金双源与迟到桥接 | R6 现金差异 = `Σ(closing_count − opening_float) − cash_net_live` | `day_diff = Σ stored_over_short − late_cash_net`；`expected_cash` 只作关箱快照 | 用 `expected_cash` 当账务真源；把迟到现金重复算进日结与调整 |
| D-R77 行集合并集 | 期望 tender ∪ 声明 tender | 缺省 0 由服务写；纯长款行 `expected=0`、`declared>0` | 只建期望 tender；缺声明默认 0 |
| D-R78 差异原因字段 | 行 `diff_reason`（人工原因） | `diff_type` 由服务分类；`note` 只作关账说明 | 头 / 行 `note` 混用；用 `note` 代替 `diff_reason` |
| D-R79 R1 现金快照只读 | `cash_drawer_sessions.closing_count`（实点） | `expected_cash` / `opening_float` 只读派生 | 手工改 `expected_cash`；用 `expected_cash` 反推支付行 |

**C. 已同步修正（v0.22）**

- §4.4.8：字段表删除 `diff_total`；说明头三 JSON + `diff_total` + `is_locked` + 行 `status` 在 v570 删除；`tender_type` 不写 `enum_values`。
- §12.7.11 A：D-R58 去 `diff_total`；D-R59 改为「行状态不落列」。
- §12.7.11 B：v570 枚举 3 → **2**；行删 `status`；`readonly_always` 清单去 `diff_total` / `status`；YAML 同步项补 tender 值域、`diff_reason`、注释改正。
- §12.7.11 D：响应去 `diff_total`（改由查询合计）。
- §12.7.11 G：补 4 条测试（tender 可扩、迟到现金桥接、仅有声明的 tender、`diff_total` 不落库）。
- §7 R6 ⑨：现金差异改为「Σ 钱箱溢短 − 迟到现金净额」。
- §12.1 R6：`2 个枚举种子`；说明 `store_day_close_line_status` 随行 `status` 删除。

**D. 复核后仍合法保留的「看似双写」**

| 现象 | 为什么不是双源 |
|---|---|
| 头 `transaction_count` / `sales_net_amount` / `refund_amount` / `discount_amount` 与交易 / 支付事实 | 它们是**关账时点快照**，只由日结服务一次写入，不回读、不参与账务；下钻仍回事实表（D-R22） |
| `closed_by_employee_id` / `closed_at` 与 `audit_log` 的操作人 / 时间 | 前者是业务事实（谁关的账），后者是审计流水；语义不同、互不推导 |
| 行 `expected_amount` 与 `retail_payments` 实时合计 | 快照与事实的分层：关账后快照冻结，下钻用事实；不得用快照回写支付 |
| 钱箱 `opening_float` 与班次 `start_amount` 声明 | `opening_float` 是派生快照（D-R22），R6 读快照；声明追加不影响已关箱记录 |
| `v_retail_transaction_late_settlement` 与回执 `settlement_posted` | 回执字段是派生响应；视图是唯一可查询载体；两者都不新增交易列（D-R55） |

**E. 两个层级的「迟到」必须分开**

| 层级 | 判定 | 对日结的影响 |
|---|---|---|
| 迟于班次 | 交易提交时班次已 `blind_closed/closed`，但营业日未日结 | **计入**日结期望（实时支付行）；钱箱溢短用 D-R76 桥接解释；R4 的 `late_settlement` 任务仍保留 |
| 迟于日结 | 交易提交时 `store_day_close.status='closed'` | **不计入**已冻结快照；只生成日结后调整任务 / 视图可见 |

> 这条区分同时修掉了「D-R48 说迟到交易一律不进日结」与「日结前到的交易应属于当日」的潜在冲突：D-R48 的「不回写」应理解为**不回写已关账快照**，不是「营业日未关也不计入」。

#### 12.7.13 R5 细化与复核：单一事实源 × 元数据模型（v0.23）

> **落地注（v0.24）**：本节契约原定迁移 `v573`，因 `v573` / `v574` 被并行批次占用，实际落 `v575__retail_returns.py`；下文提到的 `v573` 均指原定号。测试文件实为 `test_v575_retail_returns.py` / `test_retail_return_api.py`，服务文件为 `retail_return_service.py` + `retail_return_posting.py`。

> 复核对象：§4.4.7、两份 R0 骨架 YAML（`retail_returns.yaml` / `retail_return_lines.yaml`）；交叉核对 R1 `store_profiles` / `items`、R4 `retail_payments` / `retail_transactions` / `retail_posting.py`、R6 `store_day_close_service.py`（已提交 `22f569eb`）、`cash_drawer_service._cash_flow`，以及上游研究 [research-retail-returns-2026-12-15.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-returns-2026-12-15.md)。方法同 §12.7.7 / §12.7.10 / §12.7.12。

##### A. 复核结论（12 项问题）

| # | 问题（证据） | 性质 | 处理 |
|---|---|---|---|
| 1 | **退款归属跨 R1/R6 冲突**：R6 `expected_totals` / `refund_amount` / 下钻与 R1 `_cash_flow` 均按 `p JOIN retail_transactions t ON t.id = p.transaction_id` 取 `t.store_id / t.shift_id / t.business_date`；R5 若不改归属，跨日 / 跨班 / 跨店退款会落回原交易那天 / 那班 / 那店——改写已关账口径（违 D-R20）、今天钱箱少钱不扣、现金桥接断言（§7 R6 ⑨）失败 | 归属双源（跨批） | **D-R82 / D-R85**：`retail_payments` 增 `retail_return_id`（`out` 行必填），归属按方向分流；R1 `_cash_flow` 与 R6 三项查询同批修（F 节） |
| 2 | 头 `refund_payment_id` 单列表达不了 1:N（混合 tender、部分退），且与 R6 逐 tender 汇总 / R1 多支付行冲突 | 表达力 + 双源 | **D-R82**：删头列；退款支付行 1:N，经 `retail_return_id` 归属 |
| 3 | 研究 D-R82 提议头落 `refund_tender_type`，与退款支付行 `tender_type` 双源（单 tender 重复、多 tender 表达不了） | 双源 | **D-R82**：不落头；唯一真源 = `retail_payments.tender_type`（DB 枚举，D-R25 可扩）；头只留 `refund_tender_mode` |
| 4 | `retail_returns.yaml` 的 `refund_tender_mode.value_help` 指向 `enum_type_id: retail_refund_tender_type`（语义是 mode 不是 tender 类型，且 v561 未播种该枚举） | 枚举命名漂移 | **D-R82**：改名 `retail_refund_tender_mode`，v573 播种 4 个枚举 |
| 5 | `is_restock` + `return_stock_status` + §4.4.7 `stock_segment='damaged'` 三处表达同一「处置」事实；`damaged` 段违 D-R3（不扩段）；骨架 `return_stock_status` 两值漏 `inspection` | 三处双写 + 违裁决 | **D-R84**：三列全删；意图唯一落 `inventory_disposition`（复用 DB 枚举）；落账结果读库存单据（`receipts` / `inventory_issues`） |
| 6 | 有原单行仍可写行 `unit_price`（复制交易行 `unit_price`，交易不可改 → 纯双源） | 双源 | **D-R81**：有原单读原行（价 / 税码 / 净额）；仅无原单行 `unit_price` 必填 |
| 7 | 头 `refund_total` 与行 `line_refund_amount` / `tax_code_id` / `tax_amount` 均未标 `readonly_always`（R0 骨架全可写），违 D-R34 金额只读口径 | 可写派生 | **D-R88**：4 列补 `readonly_always`；计算函数唯一（`retail_return_service.compute_lines`） |
| 8 | 无原单退货现仅「必须审批（D-R8）」，无额度 / tender 限制载体；`items` 无 `is_returnable`、`store_profiles` 无期限与价保列 | 无元数据落点 | **D-R80 / D-R87 / D-R89**：参数 `retail.no_receipt_return_limit`；`items.is_returnable`；`store_profiles.return_window_days` / `price_adjust_window_days`（0 = 不限，兼容存量） |
| 9 | 可退量 §12.7.2 #9 写「唯一函数」但无载体；研究 D-R81 的 `v_retail_returnable_lines` 未列入 §12.1 / §12.3 清单 | 清单漏项 | **D-R81**：两视图写入 `v573` 清单；过账事务内二次校验；不存「已退量」列 |
| 10 | 换货无载体；研究提议 `exchange_ref`（text）无法约束 1:1 与交易一致性 | 无载体 | **D-R83**：`retail_returns.exchange_transaction_id`（FK，unique）1:1 指向 R4 新交易；禁止负价商品行 |
| 11 | 研究 D-R90 要求「引用原销售成本快照回冲成本」，但 `inventory_transactions` 无任何成本列、库存服务无成本域（扫描证实） | 无落点 | **D-R90 收窄**：R5 不落成本字段、不回冲成本；库存只回冲数量流；成本归成本域（后续以 `source_doc_type='retail_return'` 回引） |
| 12 | 状态机缺冲正口径（D-R35 曾写「退货状态并入交易终态」与审批前置冲突）；研究提议的 `approval_request_id` 是否落列未定；`offline` 布尔命名违 LINT-6；D-R27 权限写法 `retail.return.cross_store` 与 `retail:<显式动作>` 漂移；§12.1 仍写 `v569`（已被 HCM 占用） | 状态 / 命名 / 编号漂移 | 新增 `reversed` + `reversal_of_return_id`；`approval_request_id` 落列（与 `promotion` 同范式）；`is_offline`；权限 `retail:return_cross_store`（参数仍 `retail.return.cross_store`）；R5 定号 **`v573`** |

##### B. 新增裁定（D-R80–D-R90）

| 编号 | 唯一真源 | 派生 / 只读 | 禁止 |
|---|---|---|---|
| **D-R80** 无原单退货例外化 | `retail_returns.original_transaction_id IS NULL` + 参数 `retail.no_receipt_return_limit`（默认 0 = 禁止）+ 行 `reason_code='no_receipt'` | `status` 强制 `pending_approval`；无单退款 tender 允许集读 `retail.refund_tender_matrix`（默认 `no_receipt → [cash, stored_value]`） | 无单直通过账；代码硬编码额度；默认放行无单 |
| **D-R81** 可退量单一事实 | 只读投影 `v_retail_returnable_lines`（原行 `quantity` − Σ 已过账退货 `quantity`，含剩余净额 / 期限判定） | 过账事务内二次校验；有原单行读原行 `unit_price` / `tax_code_id` / 净额 | `retail_return_lines` 存「已退量」列；有原单行落 `unit_price` 快照；前端自算可退 |
| **D-R82** 退款 tender 唯一真源 | `retail_payments(direction='out', retail_return_id, original_payment_id, tender_type)`，1:N | 头 `refund_tender_mode`（`same_as_original` / `override`）只表达模式；`v_retail_return_payment_summary` 只读汇总；允许集 = `retail.refund_tender_matrix` | 头 `refund_payment_id`；头 `refund_tender_type`（**研究提议被收紧**）；代码硬编码 tender 白名单 |
| **D-R83** 换货组合化 | `retail_returns.exchange_transaction_id`（FK，unique）= 1:1 新交易 | 差价 = 新交易应收 − 退货净退；`refund_total` 只记净退 | 新建 `retail_exchange`；负价商品行；`exchange_ref` 文本引用 |
| **D-R84** 处置意图唯一 | 行 `inventory_disposition`（复用 DB 枚举 `sales_order_line_inventory_disposition`）+ 库存单据 `receipts` / `inventory_issues`（幂等键 `(source_doc_type='retail_return', source_doc_id, source_line_id)`） | 映射唯一在 `retail_return_posting`：`restock→unrestricted`、`repair→inspection`、`scrap/return_to_vendor→blocked`、`return_to_customer/none→不出单` | `is_restock`；`return_stock_status`；`stock_segment='damaged'`（D-R3） |
| **D-R85** 跨店三归属 | 资金 = 本店班次 + `retail_payments(direction='out', retail_return_id)`；库存 = 本店库存单据；税务 = 行 `tax_code_id` 快照（原店税码） | 跨店判定 `store_id ≠ original_store_id`；原店已日结 → 调整任务（不回写） | 从原交易推断退货归属；退款回原店 / 原班次 / 原营业日；直接写已冻结日结快照 |
| **D-R86** 离线收紧 | `retail_returns.is_offline`（bool）+ 参数 `retail.allow_offline_return`（默认 false） | `is_offline=true` 一律 `pending_approval`，不自动回库 / 不自动退款；开关关闭时直接拒 | 离线退货直通；布尔列命名 `offline`（LINT-6） |
| **D-R87** 商品级不可退 | `items.is_returnable`（默认 true，v573 ALTER） | 不可退进审批集合；例外需 `retail:return_nonreturnable` + 审计 | 行级另存「可退」标记；代码硬编码商品白名单 |
| **D-R88** 退款额上限与回退边界 | 原行 `line_net` 快照 − 已退净额；行 `line_refund_amount` 唯一由 `compute_lines` 算 | 头 `refund_total` / 行 `line_refund_amount` / `tax_code_id` / `tax_amount` 标 `readonly_always`；`loyalty_reversal_ref` 只登记不计算 | 按原价退；行复制原价 / 税码；R5 计算积分 / 券回退 |
| **D-R89** 期限与价保 | `store_profiles.return_window_days` / `price_adjust_window_days`（0 = 不限，v573 ALTER） | 超窗进审批集合；`price_adjust` 只退差额且必须引用原行 | 门店表另存「已过期」派生列；代码硬编码天数 |
| **D-R90** 成本回冲边界（**研究被收紧**） | 成本归成本域；库存单据以 `source_doc_type='retail_return'` 回引 | R5 只回冲数量流（`inventory_transactions` / 余额）；不落成本、不回冲成本 | R5 在退货行落 `unit_cost`；库存服务写成本域字段（`inventory_transactions` 无成本列） |

##### C. 已同步修正（v0.23）

- 文首状态行 → v0.23；§4.4.7 字段表全量重写（删 `refund_payment_id` / `is_restock` / `return_stock_status` / `refund_tender_type`；补 `original_store_id` / `approval_request_id` / `reversal_of_return_id` / `is_offline` / `exchange_transaction_id` / `inventory_disposition` / `loyalty_reversal_ref`；4 列 `readonly_always`；状态机 6 态 + 8 条不变量）。
- §4.2 对象表 #18 口径改为「有原单必须引用原交易行；退款 = `retail_payments(direction='out')`（经 `retail_return_id` 归属）」。
- §7 R5 硬验收扩为 ①–⑧（无单例外 / 退款 1:N 原路 / 跨店三归属 / 可退量投影与三账相等 / 处置映射 / 换货 1:1 / 冲正 / 离线待审 + 归属发生日）。
- §12.1 R5 行由 `v569` 改为 **`v573`**（`v569` / `v571` 被 HCM 占用、`v572` 被工程变更迁移占用），R6 行前置改 `v568` / `v573`，迁移号说明追加 R5 定号段落，并补 R5 详细种子 / 权限 / 视图 / ALTER 段落。
- §12.3 R5 行：服务 + `retail_return_posting` 幂等键 + 5 端点 + 3 守卫职责。
- §12.7.2 SSOT：`#9` 改为只读投影 `v_retail_returnable_lines`；新增 `#17` 退款 tender 允许集、`#18` 无原单额度、`#19` 退货处置映射、`#20` 退货三归属。
- §12.7.3 R5 行：6 动作（`create` / `submit_approval` / `approve` / `reject` / `post` / `reverse`）+ 3 守卫（`retail_return_create` / `retail_return_post` / `retail_return_reverse`）。

##### D. 对象与元数据清单（v573）

**表（2 张新建 + 3 表 ALTER）**

| 项 | 内容 |
|---|---|
| 新建表 | `retail_returns`（头，PK + `uk(store_id, return_no)` + `uq(exchange_transaction_id)` where not null + `uq(reversal_of_return_id)` where not null）、`retail_return_lines`（行，`uk(retail_return_id, line_no)` + 索引 `original_line_id` / `item_id`） |
| ALTER `retail_payments` | 增 `retail_return_id`（FK → `retail_returns.id`，可空）；部分唯一约束 `(direction='out') = (retail_return_id IS NOT NULL)`（`in` 行必无、`out` 行必有）；R4 YAML 与快照同步 |
| ALTER `items` | 增 `is_returnable`（boolean，not null default true）；R2 / 主数据 YAML 与快照同步 |
| ALTER `store_profiles` | 增 `return_window_days` / `price_adjust_window_days`（integer，not null default 0 = 不限）；R1 YAML 与快照同步 |
| 语义约束（服务 + 守卫 + 测试） | `original_transaction_id IS NOT NULL` ⇒ `original_store_id IS NOT NULL` 且每行 `original_line_id IS NOT NULL`；`original_transaction_id IS NULL` ⇒ 每行 `original_line_id IS NULL ∧ reason_code='no_receipt'`；`status='posted'` 终态只可冲正；`reversal_of_return_id` 指向的原单必须 `status='posted'` |

**枚举（4 个 locked，三处一致：YAML / v573 seed / CHECK）**

| 枚举 | 值 |
|---|---|
| `retail_return_type` | `customer` / `price_adjust` / `damage` |
| `retail_return_status` | `draft` / `pending_approval` / `approved` / `posted` / `rejected` / `reversed` |
| `retail_refund_tender_mode` | `same_as_original` / `override`（替代骨架 YAML 误写的 `retail_refund_tender_type`） |
| `retail_return_reason_code` | `quality` / `wrong_item` / `no_receipt` / `cross_store` / `price_adjust` / `other` |

> 不建 `retail_return_stock_status`（`return_stock_status` 已删）；`inventory_disposition` 复用 `sales_order_line_inventory_disposition`，`tender_type` 复用 R1 DB 枚举 `tender_type`（D-R25 可扩）。

**权限码（8 个，`retail:<显式动作>`）**

`retail:create_return` / `retail:submit_return` / `retail:approve_return` / `retail:post_return` / `retail:reverse_return` / `retail:return_cross_store` / `retail:override_return_tender` / `retail:return_nonreturnable`

**控制参数（3 新增 + 1 确认）**

| 参数 | 默认 | 作用域 | 用途 |
|---|---|---|---|
| `retail.no_receipt_return_limit` | `0` | org / store | 无原单退货金额上限；0 = 禁止无单 |
| `retail.refund_tender_matrix` | JSON（`no_receipt → [cash, stored_value]`，原路默认同 `tender_type`） | org / store | 退款 tender 允许集（`resolve_refund_matrix` 唯一读处） |
| `retail.allow_offline_return` | `false` | org / store | 离线退货总开关；`is_offline=true` 一律待审（D-R86） |
| `retail.return.cross_store` | `false`（D-R27，确认已播；未播则同批补） | org / store | 跨店退货开关；参数名与权限码 `retail:return_cross_store` 分离 |

**只读视图（2 个，不建表）**

| 视图 | 列口径 | 消费方 |
|---|---|---|
| `v_retail_returnable_lines` | 原交易行（`status='posted'`）+ Σ 已过账退货 `quantity` → 已退量 / 可退量 / 剩余净额 / 期限判定（`return_window_days`）；**不物化** | R5 创建校验、过账二次校验、`GET /returnable-lines` |
| `v_retail_return_payment_summary` | 退货单 → 逐 `tender_type` 退款金额汇总（仅 `direction='out'` 挂 `retail_return_id` 的行） | 头 `refund_total` 三账断言、日结下钻、读端点 |

**YAML 待改项（v573 迁移前必须同步，本次只改 spec）**

| 文件 | 必改 |
|---|---|
| `meta/schemas/retail_returns.yaml` | 删 `refund_payment_id`；`refund_tender_mode.enum_type_id` 改 `retail_refund_tender_mode`；补 `original_store_id`（复核）、`approval_request_id`、`reversal_of_return_id`、`is_offline`、`exchange_transaction_id`；`refund_total` 标 `semantics.readonly_always: true`；`status` 枚举补 `reversed`；补 `actions[]` / `action_runtime[]` / `guards[]`（6 动作、3 守卫、8 权限）；注释 `v564` → `v573` |
| `meta/schemas/retail_return_lines.yaml` | 删 `is_restock` / `return_stock_status`；补 `inventory_disposition`（`enum_type_id: sales_order_line_inventory_disposition`）、`loyalty_reversal_ref`；`line_refund_amount` / `tax_code_id` / `tax_amount` 标 `readonly_always`；`unit_price` 说明改「仅无原单必填」；注释同步 |
| `meta/schemas/retail_payments.yaml` / `items.yaml` / `store_profiles.yaml` | 各补 1 / 1 / 2 列（见上 ALTER）并重生 `generated_schema.sql`（`sync_schema --check` 绿） |

##### E. 服务落点与单一函数

| 模块 | 函数 / 常量 | 唯一职责（其它地方禁止重算） |
|---|---|---|
| `meta/services/retail_return_service.py` | `TRANSITIONS` | 单表状态机：`draft→pending_approval/approved`、`pending_approval→approved/rejected`、`approved→posted`、`posted→reversed`；唯一 `_transition()` |
| | `query_returnable_lines(store_id, original_txn_ids?)` | 读 `v_retail_returnable_lines`，输出可退量 / 剩余净额 / 期限判定 |
| | `compute_lines(...)` | 行退款额唯一计算：常规 = 原行净额 × 本次数量 / 原行数量（尾差随最后清空可退量的退货行结清）；`price_adjust` = 差额且 ≤ 剩余可退净额；无原单 = 入参且 ≤ `no_receipt_return_limit`；同函数算 `tax_amount` 与 `refund_total` |
| | `resolve_refund_matrix(store_id)` | 读 `retail.refund_tender_matrix` → 允许集；判定 `same_as_original` 是否成立 |
| | `needs_approval(return, lines, ctx)` | **显式 7 条集合**（无原单 / 跨店 / `override` / 超期限或超额度 / 商品不可退 / `is_offline=true` / 无单 tender 越界），返回 `{required, reasons[]}`；不散落在端点 |
| | `create_return` / `submit_approval` / `approve` / `reject` | 建单（调用 `compute_lines` + `needs_approval`，免审直通置 `approved`）、提交 / 审批（走审批框架回写 `approval_request_id`） |
| | `post_return` / `reverse_return` | 过账（事务内重算可退量 + 三账断言 + 调 posting + 状态 `posted`）；冲正（新单 `reversal_of_return_id`，原单 `reversed`） |
| `meta/services/retail_return_posting.py`（薄） | `post_disposition(return_line)` | 处置映射唯一实现：`restock→receipts` 入 `unrestricted`、`repair→receipts` 入 `inspection`、`scrap` / `return_to_vendor→inventory_issues`（回 `blocked` 视角出库）、`return_to_customer` / `none` 不出单；幂等键 `(source_doc_type='retail_return', source_doc_id, source_line_id)`；不写余额、不写成本（D-R90） |
| | `record_refund_payments(return, payments)` | 写 `retail_payments(direction='out', retail_return_id, original_payment_id, tender_type)`，1:N；不重复建支付表 |
| `meta/core/retail_guards.py` | `retail_return_create` / `retail_return_post` / `retail_return_reverse` | 只复刻阻塞性事实（见 §12.7.3 R5 行），与 §12.7.3 注同范式 |

##### F. 跨批契约修正（与 v573 同批落地）

| 批次 | 文件 | 必改（否则跨日 / 跨班 / 跨店退款归属错误） |
|---|---|---|
| R4 | `retail_payments` YAML + 快照 + 服务 | 增 `retail_return_id`；`direction='out'` 必填且归属退货单；支付行写入唯一入口区分 `in`（交易）与 `out`（退货） |
| R1 | `cash_drawer_service._cash_flow`（`day_totals` / `cash_totals`） | 归属按方向分流：`in` 走 `t.transaction_id → t.store_id / t.shift_id / t.business_date`，`out` 走 `r.retail_return_id → r.store_id / r.shift_id / r.business_date`（退款扣本店本班，不是原交易那天那班） |
| R6 | `store_day_close_service`（`expected_totals` / `refund_amount` / `v_retail_day_close_payment_detail` 下钻） | 同上按方向分流；`refund_amount` 取本店发生日 `direction='out'` 净额；下钻 `tender_mismatch` / 差异定位到退货单（`retail_return_id`），不得回落到原交易日期 |
| 测试 | R1 / R6 回归 | 新增 4 条跨批用例：跨日退款计入退款发生日、跨班退款扣退款班次钱箱、跨店退款入退款店日结、原店已日结时不改原店快照（只生成调整任务） |

##### G. 端点与 DTO（`meta/api/retail_api.py`）

| 端点 | 方法 | 请求要点 | 响应要点 |
|---|---|---|---|
| `/api/v1/retail/returns` | POST | `store_id` / `register_id` / `shift_id` / `original_transaction_id?` / `return_type` / `refund_tender_mode` / `is_offline` / `local_seq` / `exchange_transaction_id?` / `lines[{original_line_id?, item_id, uom_id, quantity, unit_price?, reason_code, inventory_disposition, loyalty_reversal_ref?}]` / `payments[{original_payment_id?, tender_type, amount}]` | `return_id` / `return_no` / `status`（`approved` 或 `pending_approval`）/ `approval_required` / `reasons[]` / `refund_total` / `returnable_lines` 快照 |
| `/api/v1/retail/returns/{id}/post` | POST | `id` + 幂等回放键（`store_id,device_id,local_seq` 同交易口径） | `status='posted'` / `refund_payment_ids[]` / `stock_doc_refs[]` / `adjustment_task_id?`（原店已日结） |
| `/api/v1/retail/returns/{id}/reverse` | POST | `reason`（必填）+ 幂等键 | 新单 `return_id` / 原单 `status='reversed'` |
| `/api/v1/retail/returns/{id}` | GET | `id` | 头 + 行 + `payments` 汇总（只读，来自 `v_retail_return_payment_summary`） |
| `/api/v1/retail/returns/returnable-lines` | GET | `store_id` + `original_line_ids[]` / `transaction_no` | 每行 `sold_qty` / `returned_qty` / `returnable_qty` / `remaining_net` / `window_ok` |

> 审批三动作（`submit_approval` / `approve` / `reject`）走通用动作 API `POST /api/v2/action/retail_return.*`（审批框架 + `tasks`，同 `promotion` 范式）；错误分类沿用 §6.1 四类，`VALIDATION` 含超退 / 三账不等 / 超额度 / 跨店未开开关，`CONFLICT` 含幂等键内容不一致 / 期限或状态冲突。

##### H. 校验顺序（V1–V12，`create_return` 与 `post_return` 共用）

1. **V1 上下文**：`store_id` / `register_id` / `shift_id` 归属一致，班次 `open`（或 `is_offline=true` 且开关开启），`business_date` = `resolve_business_date`（不读入参）。
2. **V2 幂等**：唯一索引 `(store_id, device_id, local_seq)` 权威，重复键内容一致返回原结果，不一致 `CONFLICT`。
3. **V3 原单**：`original_transaction_id` 非空 ⇒ 原交易 `status='posted'`，`original_store_id` 取原交易 `store_id` 快照；为空 ⇒ 无单通道（V10 额度 + tender）。
4. **V4 跨店**：`store_id ≠ original_store_id` ⇒ `retail.return.cross_store=true` ∧ 权限 `retail:return_cross_store` ∧ 审计，否则拒。
5. **V5 期限 / 价保**：读 `store_profiles.return_window_days` / `price_adjust_window_days`（0 = 不限），超窗进审批集合不直接拒。
6. **V6 商品可退**：`items.is_returnable=false` ⇒ 进审批集合（需 `retail:return_nonreturnable`）。
7. **V7 可退量**：读 `v_retail_returnable_lines`；`Σ 本次 + 已过账 ≤ 原行 quantity`；过账事务内**再算一次**（防并发超退）。
8. **V8 行金额 / 三账相等**：`compute_lines` 算 `line_refund_amount` / `tax_amount` / `refund_total`；断言 `refund_total = Σ 行 = Σ 退款支付行`，且 `≤ 原行净额 − 已退净额`。
9. **V9 退款矩阵**：`resolve_refund_matrix`；`same_as_original` 要求每条 `out` 行 `tender_type` 与原支付行一致且累计 ≤ 原支付金额；否则必须 `override` + 权限 `retail:override_return_tender`。
10. **V10 无单例外**：每行 `reason_code='no_receipt'`、无 `original_line_id`；金额 ≤ `retail.no_receipt_return_limit`（0 = 拒）；tender 在矩阵无单允许集内（默认 `cash` / `stored_value`）。
11. **V11 处置与审批**：`inventory_disposition` 合法（复用枚举）；`needs_approval` 7 条集合求值 → `pending_approval` 或免审 `approved`；`is_offline=true` 一律待审。
12. **V12 过账（仅 `post_return`）**：`approved_only`；写库存单据（V7 二次校验 + 幂等键）；写退款支付行（1:N）；状态 `posted`；原店已日结 ⇒ 生成调整任务，不回写原店快照；冲正走新单 + `reversal_of_return_id`。

##### I. 验收映射 / 测试清单

| 测试文件 | 用例 |
|---|---|
| `meta/tests/migrations/test_v575_retail_returns.py` | 两表 DDL 与快照逐字一致；4 枚举 locked 三处一致；8 权限码落 `permissions`；3 参数 + `retail.return.cross_store` 存在性；两视图可读；3 表 ALTER 幂等 / rollback / verify |
| 枚举三处一致（扩 `test_retail_enum_consistency.py`） | `retail_return_type` / `retail_return_status` / `retail_refund_tender_mode` / `retail_return_reason_code` |
| 守卫 / 动作登记 | 3 守卫已实现（`retail_return_create` / `post` / `reverse`）+ 6 动作 + 动作权限码绑定（`declaration_gate` 绿） |
| `test_retail_return_service.py` | 超退拒；三账相等断言；原路 tender 一致 + 累计 ≤ 原支付；override 需审批 + 权限；跨店三归属 + 原店已日结 → 调整任务；无单额度 0 拒 / 超限拒 / tender 限 `cash` / `stored_value`；`price_adjust` 只退差额；换货 1:1 + 禁负价行；冲正仅 `posted` + unique；`is_offline` 一律待审；处置映射 5 档；尾差随最后清空可退量行结清 |
| `test_retail_return_api.py` | 5 端点契约：创建返回 `approval_required` / `reasons`；重复幂等键返回原结果；`VALIDATION` / `CONFLICT` / `AUTH` 分类 |
| 跨批回归（R1 / R6） | F 节 4 条跨日 / 跨班 / 跨店 / 原店已日结用例；`cash_totals` 与 `day_totals` 在含 `out` 行时仍与现金桥接断言一致 |

##### J. 与既有裁决 / 研究的边界

- **延续**：D-R8（跨店默认同店入库 → 跨店开关 + 权限）、D-R18（敏感操作审计）、D-R20（迟到交易归发生日、不回写已日结）、D-R25（`tender_type` DB 枚举可扩）、D-R33（枚举三处一致）、D-R34（金额派生只读）、D-R35（状态机单表）、D-R47（支付只登记）、D-R50（跨日走退货）、D-R58–D-R79（R6 日结口径与现金双源桥接）。
- **修正**：D-R35 曾写「退货状态并入交易终态」→ 退回单独立 6 态状态机（`reversed` 冲正口径）；D-R8 的跨店「默认禁止」→ 开关 + 权限 + 审计（D-R85）。
- **相对研究收紧 4 处**：① D-R82 不落头 `refund_tender_type`、删头 `refund_payment_id`（真源 = 退款支付行）；② D-R84 删 `return_stock_status`（落账结果读库存单据，不落行）；③ D-R85 / D-R88 行 `tax_code_id` 直接复用为快照，不另建 `original_tax_code_id`；④ D-R90 成本回冲收窄为 R5 不做（平台无成本列 / 成本域缺失）。
- **仍开放（不擅自决）**：退款支付行失败重试状态（研究风险 6）；换货「一退多新单」（研究风险 3）；会员维度反查原单（研究风险 1）；税务红冲发票（研究风险 5）——均留二期评估，不阻塞 R5。

---

#### 12.7.14 R5 交付后审视：单一事实源 × 元数据写锚点（v0.25）

> 审视范围：R5（commit `9a781a4c`）处置过账 / 幂等 / 期限 / 退款状态 / 端点契约 / 实收检验 / 线上单口径；方法与 §12.7.7 / §12.7.10 / §12.7.12 相同。

**A. 实证问题（8 项，P0 4 / P1 2 / P2 2）**

| # | 问题 | 证据 | 性质 |
|---|---|---|---|
| A1 | 退货处置落账写入只读视图 | `receipt.yaml` / `receipt_line.yaml` 为 `object_type: view`（`write_anchor: purchase_receipt_delivery(_line)`），`receipts`/`receipt_lines` 视图仅含 `purchase_delivery/purchase_return/sales_return/internal_transfer(arrival)`（`generated_schema.sql` L8230-8300）；`retail_return_posting.py` L101-114 直接 `insert('receipts'/'receipt_lines')`、L202/L204 直接 `update(..., status='reversed')`，`inventory_issues` 也绕过 `InventoryIssueService`；单测在 `test_retail_return_service.py` L67/L72 自建物理 `receipts`/`receipt_lines` 表掩盖了视图不可写 | 绕过元数据写锚点 + 夹具与真实 schema 漂移（P0） |
| A2 | 目标库存状态只存在 remark 文本 | `retail_return_posting.py` L93-95 / L140 将 `disposition` 与 `stock_status=unrestricted/inspection/blocked` 拼进 `remark`；`delivery` / `delivery_line` 无结构化 `stock_status`，下游过账无法可靠消费 | 业务判定值塞备注，元数据未承载（P0） |
| A3 | 多行退货幂等按表头去重丢行 | `retail_return_posting.py` docstring L8-10 称键含 `source_line_id`，`_find_doc` L56-61 仅按 `(source_doc_type, source_doc_id)`；`post_disposition` 逐行调用 ⇒ 同处置第 2 行 `duplicate=True` 不再写行；且 `inventory_issue` 元数据是「同一业务单据一张出库单 + 多行」 | 文档与实现不一致，库存行丢失（P0） |
| A4 | 超窗判定两套实现两套时钟 | 视图 `v_retail_returnable_lines.window_ok` 用 `CAST(julianday('now') - julianday(t.business_date) AS INTEGER)`（v575 L342，UTC）；`create_return` V5 用本地 `date.today()`（`retail_return_service.py` L960-974）；列表投影与创建/审批可分歧；离线/回填按今天而非营业日 | 同一规则双实现 + 时区漂移（P0） |
| A5 | 退款行 `status='reversed'` 双语义 | `retail_payments.status` 枚举 `registered/reversed`；反冲由冲正退货单负额 `out` 行表达（`retail_return_service.py` L1178-1185）；R4/R5 无代码写 `retail_payments.status='reversed'`，视图 / 日结只按 `registered` 过滤 | 状态式 vs 补偿式并存，值域死分支（P1） |
| A6 | POS 端点四处真源互相漂移 | `retail_api.py` 路由 vs YAML `actions[].path` vs `docs/api/retail-pos-openapi-draft.yaml`（仍是 `/retail/price-eval`，缺 R5/R6 端点）vs spec §6.1 | 文档未由真源派生 / 无漂移门禁（P1） |
| A7 | 实收 / 检验的候选落点与既有真源冲突 | `receipt_line` 元数据已有 `qty_received` / `qty_rejected` / `rejection_reason_code` / `rejection_disposition`（映射 `delivery_lines.arrived_qty/rejected_qty/...`，`generated_schema.sql` L8280-8284）；R-2 若给 `retail_return_lines` 加列 → 与库存单据双写 | 跨对象双真源风险（P2，见 D-R97） |
| A8 | 会员反查 / 换货关系基数无载体 | `member_ref` 在 `retail_transactions.yaml` 声明且列入搜索字段，但 v568 无 `member_ref` 索引、无按会员查询端点；`exchange_transaction_id` 受 `uq_retail_return_exchange_txn` 唯一索引锁 1:1 | 元数据声明与查询能力 / 关系基数不匹配（P2） |

**B. 新增裁定**

- **D-R91 退货处置落账只走元数据写锚点 / 领域服务**：`restock/repair → ReceiptService`（写 `deliveries` + `delivery_lines`），`scrap/return_to_vendor → InventoryIssueService`；`retail_return` 作为合法 `source_doc_type` 在 `delivery.doc_type`（或 `sales_return` + `source_doc_type='retail_return'` 通道）与 `receipts/receipt_lines` 视图过滤中登记；反冲走服务红字 / 冲销，禁止直接改视图或绕过服务改原单 `status`。测试夹具必须来自迁移后的真实 schema（或由元数据生成），禁止自建与视图同名的物理表。
- **D-R92 处置目标结构化**：目标库存状态（`unrestricted/inspection/blocked`）必须落元数据字段（`delivery_lines` 或处置单结构化列），禁止写入 `remark`；退货行继续不落 `return_stock_status`（沿用 D-R84，读库存单据投影）。
- **D-R93 表头唯一 + 行级幂等**：库存单据表头按 `(source_doc_type, source_doc_id)` 至多一张，明细按 `source_line_id`（退货行 id）幂等；同处置合并同一单据多行，不同目标库存状态分行 / 分单；补多行退货过账用例（≥2 行同处置 + 混合处置）。
- **D-R94 期限判定单源**：`window_ok` 由唯一函数 / 同一 SQL 计算，入参 = 退货营业日（`business_date`）+ 门店时区 / 日切配置；列表投影与创建 / 审批共用同一结果；禁止 `julianday('now')` 与 `date.today()` 并存。
- **D-R95 退款反冲 = 补偿事实**：原 `out` 行保持 `registered`，反冲由冲正退货单的负额 `out` 行承载；`retail_payments.status='reversed'` 不作为实际状态（YAML 注释 / 枚举清理或明确保留）；退款执行状态（成功 / 失败 / 重试）不落 `retail_payments`，归 L1 支付域或 `tasks`（同步约束 R-1 / R-3）。
- **D-R96 路由真源与漂移门禁**：POS 端点唯一真源 = `retail_api.py` 注册路由；`docs/api/retail-pos-openapi-draft.yaml` 与 spec §6.1 由脚本校验（未实现路径、漏登记端点即失败），禁止手工维护多份清单。
- **D-R97 实收检验真源 = 库存单据**：实收 / 拒收 / 检验结果唯一落点 = `receipt_lines`（`delivery_lines.arrived_qty/rejected_qty/rejection_*`）；`retail_return_lines` 不新增实收 / 拒收列；如需两步，走 `receipts` 到货 / 检验流程，退货侧只读投影（修订 TODOS R-2）。
- **D-R98 线上单退货引用口径冻结**：门店已生成 `retail_transaction`（含 `channel='online_pickup'`）的退货只引用原交易行；未生成交易前的线上单退货走 `sales_order` 退货链（库存执行同属 `deliveries(doc_type='sales_return')`）；`retail_returns(_lines)` 不新增 `sales_order_line_id`，跨域以 `external_order_ref` 追溯（符合 D-R15 / D-R42 / D-R81）。
- **D-R99 一退多新单预留**：现行 1:1 由 `exchange_transaction_id` + `uq_retail_return_exchange_txn` 锁定；开放一对多必须新建关联表（每个新交易行最多被引用一次），禁止在头 / 行塞多值或 JSON。

**C. 待办同步**：`docs/TODOS.md` R-2 按 D-R97 修订；R-3 按 D-R95 / D-R98 归并；R-4 按 D-R96 改为漂移门禁；R-8 改元数据遍历式；新增 R-9…R-15（A1–A8 修复项）。

**D. 落地状态（v0.26，2026-12-15）**：R-9 / R-10 / R-11 / R-12 已修复——
- 新增 `meta/migrations/v576__retail_return_inventory_align.py`：`delivery_lines.target_stock_status`、`inventory_issue_lines.source_line_id / target_stock_status`；重建 `receipts` / `receipt_lines` 视图纳入 `doc_type='retail_return'` 并暴露 `target_stock_status`；重建 `v_retail_returnable_lines` 改用本地营业日（`day_cutoff_time`）并新增 `price_adjust_window_ok`；
- `meta/services/retail_return_posting.py`：回库写 `deliveries` + `delivery_lines`、报损写 `inventory_issues` + `inventory_issue_lines`（不再写只读视图）；目标库存状态落结构化列；表头唯一 + 明细按 `source_line_id` 行级幂等；冲正取消草稿单据（`cancelled`，原单保留），已过账单据拒绝直接改状态；
- `meta/services/retail_return_service.py` V5 直接读视图 `window_ok` / `price_adjust_window_ok`，删除本地 `date.today()` 重算；
- 元数据：`delivery_line.yaml` / `inventory_issue_line.yaml` 增字段，`receipt.yaml` / `receipt_line.yaml` 视图定义同步并重生 `generated_schema.sql`；
- 验证：`test_v576_retail_return_inventory_align.py`（2）、`test_retail_return_service.py`（30，含多行退货 / 行级幂等 / 冲正取消 / 窗口单源）全绿；R5 API 5、守卫 7、枚举一致 37、R6 日结 18 回归全绿；`sync_schema --check --against snapshot --tracked-only` / `declaration_gate` / `validate_ui_view_config` / `ruff E9` 均通过。

**E. 待办清理批（v0.27，2026-12-15）**：无需业务决策项全部完成——
- **R-4 路由契约**：重写 `docs/api/retail-pos-openapi-draft.yaml`（17 个操作 / 16 路径，含 R5 退货端点、R6 日结端点、会员反查 GET `/transactions`；作废旧 `/retail/price-eval`）；spec §6.1 端点表同步；新增 `meta/tests/api/test_retail_api_contract.py` 以 `retail_api.py` 为唯一真源做路径 × 方法漂移门禁（D-R96）；
- **R-5 服务级 E2E**：新增 `meta/tests/e2e/test_retail_full_flow_e2e.py` 走通「开班→声明/开箱→交易提交/过账→退货建单/过账→盲关→关箱→关门→日结 reconcile/close」；该用例暴露出 R6 日结与 R5 退货集成的 2 处 `float - Decimal` 混算（`store_day_close_service.expected_totals`、`_header_totals`），已改为 `_dec(...)` 统一后通过；
- **R-7 线上单断言**：`test_retail_return_service.py` 增加 `channel='online_pickup'` + `external_order_ref` 退货只引用原交易行、不落 `sales_order_line_id` 的断言；
- **R-8 声明契约**：`test_retail_declarations.py` 改为按元数据自动发现零售域 YAML（含 `cash_drawer_sessions.yaml`），自动断言 `actions[] == action_runtime[]`、handler / 通用动作可解析、权限 `retail:*`、guards 已注册；
- **R-13 退款状态**：`retail_payments.yaml` 的 `status` 注明仅写 `registered`，`reversed` 为预留值（D-R95 补偿式反冲不写本列）；
- **R-14 会员反查**：`retail_transactions.yaml` 增索引 `ix_retail_transaction_member(member_ref, business_date)` + 迁移 `v577__retail_member_index.py`；服务新增 `list_by_member`（先租户过滤后切片，避免 LIMIT 占位符与租户参数错位）；API 新增只读 `GET /api/v1/retail/transactions?member_ref=`（缺参 400）；新增 `test_v577_retail_member_index.py` 与 `test_retail_member_lookup_api.py`。

---

#### 12.7.15 零售逆向与异常处理细化（v0.28，R-16–R-23）

> 范围：R4 交易作废/冲正、R5 退货/退款/冲正/换货、R1 班次/钱箱、R2 收货/盘点差异、R6 日结/迟到/差异任务；对应 TODOS R-16…R-23。
> 方法：延续「单一事实源 × 元数据模型驱动」，先对标头部产品，再给裁定、流程与验收。

**A. 头部产品对标（2026-12-15 研究）**

1. **审计与权限**：Shopify POS 2026 上线 POS activity log，把高风险动作记到**具体员工 + 时间 + 设备 + 门店**：钱箱操作（open/add/remove/mid-session count）、手工折扣（整车/行）、交易作废（void）、退货与退款、客户资料访问、经理 override；POS 权限对退货换货、折扣、自定义销售、离线刷卡、超窗退货等支持 `允许 / 拒绝 / 需要批准（经理 PIN）` 三档。Square 的 Activity Log 跟踪 refunds/discounts/voided transactions；Lightspeed X-Series API 提供 `audit:read` scope；有赞云 POS 对退货、改价、反结账单独授权。→ **审计四要素 + 经理 override 留痕是头部标配**。
2. **退款失败不是二态**：Shopify 退款排障覆盖「失败/待处理」原因（超额、超退款期、chargeback/争议、银行不可入账、渠道报错），详情落订单时间线；Square Refunds API 定义 `PENDING / COMPLETED / FAILED / REJECTED`，失败后同一 payment 不允许再次退款、需改其他方式补偿；有赞销售退款单以「退款成功」消息对外通知。→ **退款义务事实与执行状态必须分层，失败要有任务/替代方式/对账出口**。
3. **离线是显式模式而非隐藏状态**：Shopify POS 离线功能明示白名单（部分功能不可用；恢复联网自动同步）；Square 离线刷卡单次离线会话最长 24h、72h 内必须上传，否则过期且资金收不到；离线支付在完成入账前不可取消/退款；D365 Store Commerce 支持 100+ 离线操作（本地 SQLite + 恢复同步）；有赞离线收银恢复后自动回传并支持抽查。→ **离线标记、白名单、时长/过期、同步后校验需在契约层显式定义**。
4. **作废与冲正边界**：Oracle Xstore Post Void 仅允许**当日**交易，作废重置 tender/till 统计但保留 void 记录；Lightspeed 作废销售回库存、需原因、不可撤销，已有退货的销售不可再作废；X-Series 的 voided return 不回库存、原销售也不能再作废；SAP 对已过账货物移动走 VL09 反向过账/取消单据，而非直接改原单状态。→ **当日作废 + 跨日退货/冲正双轨正确；已过账库存必须走领域红字/冲销，不能只靠取消草稿单**。
5. **审批与调整凭证**：Shopify 退货/退款可要求经理 PIN 批准；SAP 高级退货有校验与审批工作流、自动贷项凭证与 GL 过账；有赞日结强调现金差异要查因、保留交班/现金上交/异常说明。→ **审批任务要闭环；调整凭证/总账归财务域，零售输出结构化事实与任务**。
6. **重试与幂等**：Stripe 要求 POST 带幂等键、保留首响应至少 24h、同键同参重试安全；错误响应需可分类决定是否重试。→ **统一错误分类 + 幂等键保留窗口 + 仅 TRANSIENT 可自动重试**。

**B. 新增裁定 D-R100–D-R108**

- **D-R100 退货冲正原子性 / 幂等 / 已过账库存路径（R-16）**：
  ① `reverse_return` 的「原单→reversed + 新建冲正单 + 冲正过账」必须在**同一事务**内完成，任一步失败全部回滚（原单保持 `posted`，不产生半成品冲正单）；
  ② 冲正库存处置不得只支持取消草稿单：库存单据 `draft/submitted/approved` 经库存领域服务取消/关闭（留痕 `cancelled`）；已 `posted/issued`（含 receipt 已入库、issue 已出库）必须走库存领域**反向单据/红字冲销**（如反向收货/反向出库），禁止直接改状态；库存域不支持时以 `RetailError` 409 `RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED` 明确拒绝并给处理指引，**禁止原生 `ValueError` 外溢 500**；
  ③ `reverse` 必须幂等：已存在冲正单且 `posted` → 直接回执原结果；存在冲正单且 `approved`（上次失败未过账）→ 续过账而非报 `REVERSAL_CONFLICT`；仅存在未完成但无法续做时返回稳定冲突码；
  ④ 所有库存单据状态判定集中一个映射函数，测试覆盖 4 种单据状态。
- **D-R101 敏感动作审计四要素（R-17，衔接 D-R18/D-R22）**：
  所有敏感写动作在**业务事务内**写平台审计日志（同一连接/事务，业务失败不落审计），至少包含：**操作人 `actor_id`、发生时间、设备/门店（`device_id`/`register_id`/`store_id`）、对象与变更（`object_type/id`、`before→after` 或关键字段、`reason_code`/`approval_ref`/`operator_note`）**。覆盖清单：交易作废/冲正、退货建单/提交审批/批准/驳回/过账/冲正、手工改价与手工折扣、强制开箱、盲关后补录、无原单/跨店/超窗/override 退货、班次作废、日结关账/差异审批。POS API 走统一审计装饰器/服务，禁止绕过 `action_executor` 或服务层不写审计；新增只读审计查询（按对象/操作人/时间段）供排查。
- **D-R102 离线模式契约与离线价差（R-18，衔接 D-R20/D-R30）**：
  ① 交易头新增结构化 `is_offline`（及可选同步批次 `sync_batch_id`），由 POS 显式上报，禁止靠“班次已关/时间晚”推断；
  ② 离线白名单服务端硬校验：允许 开班/开单（现金、自定义手工支付、离线授权卡）/原单退货（原 tender、现金或已配置允许渠道）/盲关；**禁止** 跨店退货、无原单退货、价保退货、改价/改税、日结、审批类动作——白名单外返回 401/400 `OFFLINE_ACTION_FORBIDDEN`（R5 现 `is_offline` 待审需收紧为硬拒矩阵）；
  ③ 离线成交价权威、不改原单净额/支付行；恢复联网/同步时服务端重算参考价，差额绝对值 ≥ `retail.offline_price_diff_threshold`（默认 0.01）时写入 `retail_transaction_discounts` `source='adjustment'`（只读派生行）+ 任务 `retail_transaction:<id>:offline_price_diff`，供人工复核/补差；
  ④ 离线时长参数 `retail.offline_max_hours`（默认 24h）：超窗仍可按 D-R20 补传，但标 `late_settlement` + 任务并禁止再接离线卡单新授权（过期口径参考 Square 72h 硬过期）；离线支付授权/捕获状态归 L1 支付域（见 D-R107）。
- **D-R103 退货审批任务闭环（R-19）**：
  ① `create_return` 判定需审时，**同一事务**创建 `ApprovalTaskService` 审批任务（`origin_key='retail_return:<id>:approval'` 幂等），`pending_approval` 必须关联 `approval_task_id`；任务创建失败整单回滚；
  ② `submit_approval` 对已 `pending_approval` 幂等返回已有 `task_id`（不得早退 `None`）；
  ③ `approve/reject` 在同一事务更新退货状态 + 关闭/取消审批任务 + 写审计（D-R101），重复审批幂等；驳回保留原因且不可过账；
  ④ 审批中心/待办列表能看到全部待审退货，不再只有调用者手工查单。
- **D-R104 日结后调整凭证边界与任务契约（R-20，衔接 D-R62/D-R64/R-1）**：
  零售不新建总账凭证表、不生成会计分录（维持 D-R62/D-R64）；R4 迟到结算、R5 跨日/跨店冲正、R6 差异统一生成**结构化调整任务**，`inputs` 至少含 `adjustment_type`、`store_id`、`original_business_date`、`tender_type`、`amount`、`currency`、`source_doc_type/id`、`reason`、`requires_approval`、`finance_handoff_status`；由财务域凭证/调整单消费（联动 R-1）。未完成调整不阻塞已关日结，但进入未决清单，下一营业日/月结前必须关闭；本 spec 明确 D-R20 的“调整凭证”指财务域凭证，而非零售新建表。
- **D-R105 统一错误分类与响应契约（R-21）**：
  所有错误响应统一为 `{success:false, code, error_class, message, details, retryable}`，`error_class ∈ {VALIDATION, AUTH, NOT_FOUND, CONFLICT, TRANSIENT, INTERNAL}`；HTTP 映射：VALIDATION=400、AUTH=401/403、NOT_FOUND=404、CONFLICT=409、TRANSIENT=503、INTERNAL=500；仅 `TRANSIENT`/`retryable=true` 允许客户端自动退避重试；保留既有顶层 `code/message/details` 兼容（新增字段不破坏旧客户端）；服务层禁止裸异常外溢（统一异常转译 + 兜底 `INTERNAL` 带 trace_id）；每类至少一条契约测试。
- **D-R106 交易作废的库存草稿清理（R-22）**：
  `retail_posting.reverse_transaction` 对非 `issued` 出库单不得直接 `skipped=True`：`draft/submitted/approved` 经库存服务取消/作废并留痕；`issued` 走 `issue_service.reverse()`；任一失败 → 冲正交易 `posting_state='failed'` + `posting_error` + 任务 `retail_transaction:<reversal_id>:post`；作废回执返回 `stock_docs[{doc_type,doc_id,status}]`。测试覆盖 4 种出库单状态。
- **D-R107 退款执行状态分层（R-23，衔接 R-1 / D-R95）**：
  `retail_payments(direction='out')` 只表达**退款义务事实**（行 `status='registered'`，负额补偿冲正沿用 D-R95）；外部支付/卡退款的执行状态（`PENDING/COMPLETED/FAILED/REJECTED`、重试次数、失败原因）归 L1 支付域持有；零售只存只读投影/消费事件。执行失败时：① 生成任务 `retail_return:<id>:refund_failed`（含 `payment_id`/`tender_type`/`amount`/失败原因）；② 日结与对账投影暴露未决退款；③ 换其他 tender 重试必须 override 权限 + 审批 + 审计，不得删除/覆盖原 `out` 行；④ 现金退款即时交付仍按现金日结口径（D-R82）。L1 未落地前以人工补录任务闭环，禁止零售自建“退款成功/失败”主状态。
- **D-R108 幂等与重试统一规则（支撑 R-16/R-18/R-21）**：
  POST/PUT/PATCH 幂等键由客户端提供或按（`store_id`,`device_id`,`local_seq`）派生；服务端持久化首请求状态码 + 响应体并保留 ≥24h；同键同参返回首结果（200 重放），同键异参返回 409 `IDEMPOTENCY_KEY_REUSED`；仅 `TRANSIENT`/网络断开场景允许自动重试（同键同参、指数退避上限 24h）；业务冲突/校验失败不自动重试；过账失败任务重试必须走显式动作并写审计（D-R101）。

**C. 细化流程规范**

1. **退货冲正流程（R5）**：
   - 前置：原单 `status='posted'`；`reversal_of_return_id` 唯一（`uq_retail_return_reversal`）；
   - 步骤（单事务）：校验原单/是否已有冲正单（幂等分支）→ 建冲正单（行负数量/负金额、`business_date`=当前营业日、`is_offline=0` 或沿用原单离线属性、原 tender `out` 负行）→ 处置冲销（草稿单取消；已过账单走库存域反向单；不支持→409 回滚）→ 退款负行写入 → 更新原单 `reversed` + 冲正单 `posted` → 写审计（D-R101）→ 跨日/原店已日结 → 生成调整任务（D-R104）。
   - 失败：任一步抛错事务回滚；原单仍 `posted`；API 返回 D-R105 错误包；可安全重试。
2. **交易作废流程（R4）**：保持仅**当日且未日结**可 void（跨日/已日结引导走 R5，D-R50）；void 单事务：原单 CAS `posted→voided` + 建反向交易（支付行 `direction='out'` 挂 reversal 交易）+ 反向支付/折扣 + 库存草稿单取消或已 issued 反向（D-R106）+ 审计；库存反向失败：反向交易 `posting_state='failed'` + 任务，原单仍 voided（资金已冲），可通过任务重试库存，回执列 `stock_docs` 状态。
3. **离线/迟到流程（R4/R5/R6）**：
   - 离线端显式 `is_offline=1`，按白名单收单（D-R102）；同步 `/transactions/{id}/sync` 同键幂等逐条处理，单条失败不回滚整批（部分成功回执）；
   - 服务端判定迟到：班次已盲关/关或日结已关 → `settlement_posted=false` + 任务；不回写已关日结快照（D-R20/D-R67）；
   - 同步后价差 → `adjustment` 折扣行 + 复核任务（不改支付净额）；超 `offline_max_hours` → 标迟到并告警；
   - 退款失败/离线卡捕获失败归 L1，生成任务并进未决退款清单（D-R107）。
4. **审批流程（R5 与 R3.1 通用）**：建单/提交触发审批 → 同事务建 `ApprovalTaskService` 任务（D-R103）→ 授权人 `approve`/`reject`（同事务改状态 + 关任务 + 审计）；待审期间不得过账/落库存/退款；驳回为终态；审批结果可重放。
5. **日结后调整流程（R4/R5/R6 → 财务）**：调整任务统一 payload（D-R104）→ 财务域消费生成凭证/调整单 → 回写 `finance_handoff_status` → 任务关闭；零售不直接写总账、不改历史日结快照。
6. **错误与重试流程（API 通用）**：统一错误包（D-R105）→ 客户端按 `error_class` / `retryable` 决策；`TRANSIENT` 用同幂等键重试（≤24h，D-R108）；`CONFLICT` 拉取最新快照人工/流程处理；所有敏感动作失败/成功均留审计（成功+业务同事务，失败可按系统日志/安全审计另行记录）。

**D. 验收映射（落地时按此补测试）**

| 编号 | 关键验收用例 |
|---|---|
| R-16 | 冲正事务失败回滚（原单仍 posted、无半成品冲正单）；冲正草稿库存单取消成功；冲正库存单据已 posted/issued → 走库存反向或稳定 409 `RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED`（绝不 500）；`reverse` 重放已 posted 回执 / approved 续过账幂等；4 种库存单据状态映射 |
| R-17 | 每个敏感动作写一条审计（操作人/时间/设备门店/对象/前后值/原因）；失败事务不落审计；API 走统一审计入口覆盖清单 |
| R-18 | `is_offline` 显式标记；离线白名单外返回 `OFFLINE_ACTION_FORBIDDEN`；恢复同步价差落 `adjustment` 折扣行 + `offline_price_diff` 任务且不改净额/支付；超 `offline_max_hours` 标迟到；断网→改价→恢复 E2E |
| R-19 | `create_return` 需审同事务建 `retail_return:<id>:approval` 任务；`submit_approval` 返回 task_id；approve/reject 关任务 + 审计 + 幂等；任务创建失败整单回滚 |
| R-20 | 迟到/跨日调整任务 payload 含 D-R104 字段；财务回写 handoff 状态；无新增零售凭证表；历史日结快照未被改写 |
| R-21 | 6 类 `error_class` 至少各一条响应契约；HTTP/retryable 映射正确；未捕获异常统一 `INTERNAL` 无裸 500；旧字段兼容 |
| R-22 | 作废时出库单 draft/submitted/approved 均被取消留痕；issued 走反向；反向失败 → failed + `:<reversal>:post` 任务 + 回执 `stock_docs` |
| R-23 | `out` 行保持 registered 事实；L1 失败事件 → `retail_return:<id>:refund_failed` 任务 + 未决退款投影；换 tender 重试需权限/审批/审计且不删原行 |

**E. 实施顺序与迁移**

1. **P1 第一批**：R-16（冲正原子性/库存反向路径）、R-17（审计）、R-19（审批任务闭环）——不改表或仅补索引/参数，优先修 P1。
2. **P1 第二批**：R-18 离线（落地迁移 `v598`；原定 `v578` 为历史空档、永久不回填，迁移号取实施时 max+1，未合并会员分支占用 `v597` 故顺延至 `v598`）：`retail_transactions.is_offline`、`retail_transaction_discounts.affects_total`、`retail.offline_action_matrix` / `retail.offline_price_diff_threshold` / `retail.offline_max_hours` / `retail.require_idempotency_key`、离线价差 `adjustment` 行 + 同步任务；R-21 错误包统一（T5 未做）。
3. **P2 第三批**：R-22 作废库存草稿清理；R-20 调整任务 payload/handoff（随 R-1 财务域）；R-23 退款执行投影/任务（随 R-1 财务域接口落地）。
4. 迁移原则：不改历史日结快照与既有 `v576/v577`；新表/列只加不改语义；测试夹具沿用真实迁移 DDL。

**F. T4 / R-18 落地裁定与契约增补（2026-12-17，迁移 `v598`）**

1. **迁移号裁定**：`v578` 为历史空档且**永久不回填**；T4 实际迁移号 = 实施时主线最大编号 +1（当时主线最大 `v596`，未合并会员分支占 `v597`，故落 `v598__retail_offline_and_adjustment_flags.py`）。
2. **离线矩阵 JSON 键结构（纯白名单，唯一真源 `retail.offline_action_matrix`）**：`{"actions": [...], "tx_tenders": [...], "refund_tenders": [...]}`；未列入即拒（fail-closed）。默认种子：`actions=["tx_submit","return_original"]`、`tx_tenders=["cash","other","card"]`、`refund_tenders=["cash"]`。`actions` 取值 `tx_submit / price_override / manual_discount / return_original / return_cross_store / return_no_receipt / return_price_adjust / return_tender_override`；`tx_tenders` / `refund_tenders` 引用 DB 枚举 `tender_type`（不新造 code）。参数缺失或非法 JSON → 空矩阵全拒；单维度非 list / 含非字符串 → 该维度过滤为空。代码不内置第二份默认值（默认值唯一真源 = 迁移种子）。
3. **`retail.require_idempotency_key` 参数**：按 T4 ① 与其余 3 个离线参数一同种入 `control_parameter_defs`（`bool`，默认 `false`），本期仅定义不读取，消费方为 T6 通用幂等（D-R108）。
4. **索引字段**：`ix_retail_transaction_offline` 按 T4 原文 `(store_id, is_offline, business_date)`（非唯一索引，不加 tenant_id 前缀；唯一索引才带 tenant_id）。
5. **实现契约增补**：`retail_transactions.is_offline`（`INTEGER NOT NULL DEFAULT 0`）；`retail_transaction_discounts.affects_total`（`INTEGER NOT NULL DEFAULT 1`，派生调整行写 `0` + `line_no=0` + `source='adjustment'`），`_payable_discount_total()` 为唯一应付折扣合计过滤入口；客户端传入 `source='adjustment'` 直接拒 `RETAIL_TXN_DISCOUNT_SUM_MISMATCH`；唯一新增错误码 `OFFLINE_ACTION_FORBIDDEN`（HTTP 400），退货校验顺序「矩阵外 → 既有门禁 `RETAIL_RETURN_OFFLINE_FORBIDDEN` → 待审」；离线提交要求 `occurred_at`；同步时重算参考价，`abs(diff) >= threshold` 写派生行 + `tasks`（`task_kind='offline_conflict'`、`origin_key='retail_transaction:<id>:offline_price_diff'`）+ 审计 `offline_price_diff`，取价失败仅写任务与审计不写派生行；超 `offline_max_hours` 仍可补传，标 `late_settlement`、任务 `late_reason='offline_window_exceeded'`，含 `card` 支付时审计 `offline_late_settlement`（`card_capture_required=true`）；离线评估失败不回滚交易（告警 + `offline_evaluation_failed` 审计）；`GET /retail/stores/<id>` 响应增 `offline_policy`（`allow_offline_return` / `action_matrix` / `price_diff_threshold` / `offline_max_hours`）；`GET /retail/prices` 与离线取价共用 `retail_price_quote.quote_lines`。

---

#### 12.7.16 逆向/异常处理实现方案与任务（v0.29，SSOT × 元数据审视）

> 范围：把 §12.7.15 的 D-R100–D-R108 落成可实现的方案与任务（T1–T8）；本次只细化方案，不改代码。
> 审视基准：**一个事实只有一个真源；能复用平台元数据/服务的不新建；禁止第二份枚举/清单/映射**。

**A. 单一事实源审视结论（必须先改掉/避免的重复）**

| # | 主题 | 唯一真源（现状/计划） | 本次约束（禁止事项） |
|---|---|---|---|
| A1 | 错误分类 / HTTP | `meta/services/retail_common.py::RetailError` + 新增 `ERROR_CLASS_HTTP`（唯一映射表） | 删除 `retail_api._txn_status` / `_return_status` 两套端点级映射；所有路由只走一个 `_error_response()`；其他模块不得再定义 class→status 表 |
| A2 | 审计日志 | 平台 `audit_logs` + `meta.core.audit_service.write_business_audit()` / `AuditService.log()`；遵循 `.trae/rules/audit-compliance.md`（禁止直接 INSERT；审计失败不回滚业务，异步/独立事务 + 重试）；业务 YAML 的 `audit:` 声明仍为字段级真源 | 不新建 `retail_audit_logs` 表；四要素/前后值统一放 `extra_data`（键名固定：`actor_id/device_id/register_id/store_id/before/after/reason_code/approval_ref/trace_id`）；薄封装 `meta/services/retail_audit.py` 只做参数组装，不重写落库 |
| A3 | 幂等 / 重试 | 平台 **已有** `meta/core/idempotency.py`（`read_client_key/assert_key_sane/fingerprint_payload/check_client_key`）+ `task_idempotency` 表（`claim_idempotent/complete_idempotent/get_idempotent`，`scope='http'`）；业务自然键继续用 `(store_id, device_id, local_seq)` 与状态幂等 | 不新建 HTTP 幂等表；不另写第二套 key 解析；`Idempotency-Key` 与 `_idempotency_key` 兼容走平台头读取；灰度参数 `retail.require_idempotency_key` 默认 `false`（开启后缺键返回 400），首响应结果写入 `task_idempotency.result` 保留 ≥24h |
| A4 | 离线策略 | 交易字段 `retail_transactions.is_offline`（YAML + 迁移）+ 控制参数 `retail.offline_action_matrix`（JSON，白名单唯一清单）、`retail.offline_price_diff_threshold`、`retail.offline_max_hours`；`meta/services/retail_offline_policy.py` 唯一校验入口 | 白名单不得在 API/服务/OpenAPI 各写一份；现有 `is_offline` 仅 R5 有，R4 需补；存量行默认 `is_offline=0` |
| A5 | 离线价差折扣行 | `retail_transaction_discounts`（`source` 复用既有枚举 `retail_discount_type` 的 `adjustment`，不新增枚举）；**元数据缺口**：现 `_assert_amounts/_allocate_discounts` 对全部折扣行求和，补 `affects_total INTEGER NOT NULL DEFAULT 1`（YAML + 迁移） | 价差备忘行写 `affects_total=0`，不参与头/行/支付三账断言与应付合计；`_payable_discount_total()` 作为唯一过滤入口，禁止各查询自行 SUM 全部折扣行；任务 `origin_key='retail_transaction:<id>:offline_price_diff'` |
| A6 | 审批任务 | 平台 `tasks(type='approval')` + `retail_returns.yaml::approval`（已有 `approve_permission` 等）+ `ApprovalTaskService.create_task(object_type, record_id, actor=...)`；`retail_returns.approval_request_id` 继续存 `tasks.id`（不新增 `approval_task_id` 列） | 不新建审批表/不复制策略；需审建单与建任务同事务；在平台 `ApprovalTaskService` 补通用 `close_open_tasks(object_type, record_id, status, actor)`（决策动作直调 approve/reject 时兜底关闭），任务中心仍为唯一待办视图 |
| A7 | 库存冲正 | 库存域服务：`ReceiptService.cancel`（仅 `draft`）/`ReceiptService.reverse`（已 `posted` 红冲）、`InventoryIssueService.cancel`（`draft/submitted/approved`）/`reverse`（`issued` 红冲）；文档状态枚举仍以库存 YAML 为准 | `retail_return_posting` / `retail_posting` 禁止直接 `UPDATE deliveries/inventory_issues` 状态；集中 `classify_stock_doc(kind, status)` 单一映射函数；`ReceiptService.reverse` 需取号/事务嵌套特性须在 T1 验证 |
| A8 | 任务创建/载荷 | 平台 `tasks` + 抽公共 `meta/services/retail_tasks.py::ensure_task(origin_key, ...)`（现 R4/R5/R6 各自 `_ensure_task` 复制）；各任务 `inputs` 必填键集中定义（TASK_INPUT_CONTRACTS） | 不新建零售任务表；同 `origin_key` 只一条（`ensure_task` 幂等）；调整任务字段按 D-R104 固定 |
| A9 | 退款执行状态 | L1 支付域（当前未落地）；零售 `retail_payments(direction='out').status` 只写 `registered` 事实，支付执行状态不落本表 | 不在零售新增退款状态枚举/不建“退款成功失败”主表；以 `retail_return:<id>:refund_failed` 任务 + 只读投影过渡（D-R107） |
| A10 | 错误/审计/任务等元数据声明 | 优先复用既有 YAML：`retail_transactions.yaml`（新增 `is_offline` 字段）、`retail_transaction_discounts.yaml`（新增 `affects_total` 字段）；控制参数走既有 `control_parameter_defs/values`；无需新表/新对象 | 新字段需同步 `generated_schema.sql` 与迁移 `v598`（`v578` 永久空档，T4 迁移号取实施时 max+1）；不改 v575/v576/v577 历史迁移；不新增错误码/参数的第二份清单 |

**B. 实现任务分解（T1–T8，按实施批次排序）**

| 任务 | 对应 | 文件/改动范围 | 关键实现要点 | 验证（沿 test.py 唯一入口） |
|---|---|---|---|---|
| **T1**（已完成）退货冲正原子化 + 库存领域反向 | R-16 / D-R100 | `meta/services/retail_return_service.py`、`meta/services/retail_return_posting.py`、`meta/api/retail_api.py`；测试 `test_retail_return_service.py`、`test_retail_return_api.py` | ① `reverse_return` 建单/冲正过账合入同一 `transaction_scope`，错误整体回滚；② `reverse` 幂等分支：已有冲正单 `posted` 回执、`approved` 续过账、`reversed` 冲突稳定码；③ 库存单据走 `ReceiptService`/`InventoryIssueService`（先 `classify_stock_doc`，draft→cancel、posted/issued→reverse、cancelled/reversed→幂等、submitted/approved 接收单→409 `RETAIL_RETURN_STOCK_DOC_STATE_INVALID`）；④ `ReceiptService.reverse` 取号在事务外的问题：先预检+预取号/验证嵌套透传，禁止半提交；⑤ 原生 `ValueError` 全转 `RetailError`；⑥ 新增 409 码 `RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED` / `..._STATE_INVALID` | `test_retail_return_service.py` 新增：失败回滚断言（原单仍 posted、无冲正单）、4 种库存状态、重放幂等、续过账；`test_retail_return_api.py` 409 而非 500；R6 日结/E2E 回归 18+1 |
| **T2**（已完成）敏感动作审计四要素 | R-17 / D-R101 | 新增 `meta/services/retail_audit.py`（薄封装 `write_business_audit`）；改 `retail_return_service.py`、`retail_transaction_service.py`、`store_shift_service.py`、`cash_drawer_service.py`、`store_receipt_service.py`、`store_clearance_service.py`、`store_day_close_service.py`、`retail_api.py`；测试 `meta/tests/service/retail/test_retail_audit.py` | 覆盖清单见 D-R101；统一 `extra_data` 键（A2）；由服务层在业务成功后调用，不直接 INSERT；审计失败不影响业务（遵循规则，写失败日志+重试）；API 从请求上下文取 `device_id/register_id` 透传；审计读取复用平台审计查询接口（不新建表） | 逐敏感动作断言 `audit_logs` 行存在且 `actor_id/device_id/store_id/before/after/reason_code` 齐全；失败事务不落审计；用真实 `audit_logs` 迁移表做夹具 |
| **T3**（已完成）退货审批任务闭环 | R-19 / D-R103 | `meta/services/retail_return_service.py`（create_return/submit_approval/approve/reject）、`meta/services/approval_task_service.py`（新增 `close_open_tasks`）；测试新增 `meta/tests/service/retail/test_retail_return_approval.py` | ① `needs_approval` 命中：insert 后同事务 `create_task('retail_return', return_id, actor)`，写 `approval_request_id=task_id`；`None` 则抛错回滚；② 免审仍直通 `approved`；③ `submit_approval` 对 pending 幂等返回 `approval_request_id`；④ `approve/reject` 同事务状态 + `close_open_tasks(..., 'done'/'cancelled')` + 审计；⑤ 重复 approve/reject 幂等 | 新增用例：需审建单产生 tasks 行并写回 `approval_request_id`；任务中心能查到；approve/reject 后任务进入终态；重复调用幂等；回滚不留半态 |
| **T4**（已完成，迁移 `v598`）离线标记/白名单/价差 | R-18 / D-R102、D-R108 | 迁移 `meta/migrations/v598__retail_offline_and_adjustment_flags.py`（`v578` 永久空档，T4 迁移号取实施时 max+1）；YAML：`retail_transactions.yaml`（`is_offline` + 索引 `(store_id, is_offline, business_date)`）、`retail_transaction_discounts.yaml`（`affects_total`）；`generated_schema.sql` 重生；新增 `meta/services/retail_offline_policy.py`、`meta/services/retail_price_quote.py`；改 `retail_transaction_service.py`、`retail_return_service.py`、`retail_api.py`；测试 `test_v598_retail_offline.py`、`test_retail_offline_policy.py`、`test_retail_offline_transaction.py` 及离线/回归用例 | ① `v598` 仅加列/索引 + 4 个控制参数定义（`offline_action_matrix` 默认 JSON、`offline_price_diff_threshold=0.01`、`offline_max_hours=24`、`require_idempotency_key=false`）；② `retail_transactions.submit` 接收并落 `is_offline`；`sync` 对离线单重算价差，≥阈值时写 `affects_total=0` 的 `adjustment` 折扣行 + `offline_price_diff` 任务（不改净额/支付）；③ `retail_return_service` 离线请求按矩阵硬拒（跨店/无单/价保）；④ 超时 `offline_max_hours` 仍补传但标 `late_settlement` + 任务；⑤ `_payable_discount_total()` 唯一过滤入口（三账断言/汇总） | 迁移测试 3+（实际 6）；断网→改价→恢复：净额/支付不变 + adjustment 行 `affects_total=0` + 任务存在；白名单外返回 `OFFLINE_ACTION_FORBIDDEN`；`sync_schema --check --against snapshot --tracked-only` 通过 |
| **T5**（已完成）统一错误分类契约 | R-21 / D-R105 | `meta/services/retail_common.py`（`RetailError` 增 `error_class/retryable/to_dict`、`ERROR_CLASS_HTTP`）、`meta/api/retail_api.py` 单一 `_error_response` 替换两套映射；新增 `meta/tests/api/test_retail_error_contract.py` | 6 类 error_class + retryable；HTTP 映射集中一处；删除 `_txn_status/_return_status`；兜底 `INTERNAL` 500 带 `trace_id`，不泄漏 SQL/堆栈；保留顶层 `code/message/details` 兼容 | 6 类至少各一例断言 envelope/HTTP/retryable；未捕获异常走 INTERNAL；旧 API 测试全绿；`POST /returns/x/reverse` 不再 500 |
| **T6** 幂等键统一（平台复用） | D-R108 | 新增 `meta/api/retail_idempotency.py`（装饰器，复用 `meta.core.idempotency` + `task_idempotency.claim/complete/get`，`scope='http'`）；挂到 `retail_api.py` 写路由；测试 `meta/tests/api/test_retail_idempotency_api.py` | 读 `Idempotency-Key`（兼容参数 `_idempotency_key`）→ `assert_key_sane` + `fingerprint_payload` → `claim_idempotent`；同键同参重放存库首响应；同键异参 409 `IDEMPOTENCY_KEY_REUSED`；缺键时按参数 `retail.require_idempotency_key` 决定 400/业务自然键；仅 `TRANSIENT` 可重试的合同测试（客户端行为契约写入测试） | 同键同参两次仅执行一次业务（计数断言）；同键异参 409；缺键开关两种模式；无新增幂等表（复用 `task_idempotency`） |
| **T7**（已完成）交易作废库存草稿清理 | R-22 / D-R106 | `meta/services/retail_posting.py`、`meta/services/retail_transaction_service.py`；测试 `meta/tests/service/retail/test_retail_void_stock_cleanup.py` | `reverse_transaction` 不再对非 issued 直接 `skipped=True`：按 `InventoryIssueService.cancel`（draft/submitted/approved）/`reverse`（issued）走库存域；任一失败 → 冲正交易 `posting_state=failed` + `posting_error` + 任务；作废回执增 `stock_docs[]` | 4 种出库单状态各一例；反向失败落任务并可重试；作废接口回执结构断言 |
| **T8** 调整任务契约 + 退款失败投影 | R-20 / R-23 / D-R104、D-R107（随 R-1） | 新增/扩展 `meta/services/retail_tasks.py`（`ensure_task` + `TASK_INPUT_CONTRACTS`）；改 `retail_return_service`、`retail_transaction_service`、`store_day_close_service`；测试 `test_retail_tasks_contract.py` | ① 抽 `ensure_task` 统一 R4/R5/R6 任务创建；② 调整任务 payload 补齐 D-R104 字段（`finance_handoff_status`）；③ 预留 L1 失败事件入口 `record_refund_failure(return_id, payment_id, reason)` → 建 `retail_return:<id>:refund_failed` 任务，不写 `retail_payments.status` 新值；④ 日结/对账读取未决退款任务投影（只读查询） | 任务 payload 契约断言；`origin_key` 唯一；L1 stub 事件 → 任务 + 投影出现；不改历史日结快照；不新增零售状态枚举 |

**C. 实施批次与依赖**

1. **P1 第一批（T1 + T2 + T3）**：无新表、无新迁移（仅可选小索引）；T1 依赖 A7 库存服务能力验证，T2/T3 无前置；完成后跑 R5 服务/守卫/API + R6 18 + E2E + 全量门禁。
2. **P1 第二批（T4 + T5 + T6）**：T4 唯一新增迁移 `v598`（列/索引/参数；不动历史数据）；T5/T6 复用平台错误/幂等设施，无 schema。
3. **P2 第三批（T7 + T8）**：T7 无迁移；T8 中 R-20/R-23 需等 R-1 财务域接口约定，可先落任务契约与 stub 入口。
4. 每批单独提交；只暂存本批文件；不修改他人 worktree/迁移；迁移号落地前确认未被占用（T4 原定 `v578` 确认空档后永久不回填，按「max+1」顺延落 `v598` 并已记录）。

**D. 完成定义（每任务 DoD）**

- 代码：方案 A 表约束全部满足（无重复映射/清单/表）；错误/审计/任务/库存状态均有唯一入口。
- 测试：对应新增断言 + 既有 R1–R6 回归全绿（`python d:\filework\test.py --file <path>`，禁 pytest）；E2E 扩一条覆盖退货冲正失败回滚与成功路径。
- 门禁：`sync_schema --check --against snapshot --tracked-only`、`declaration_gate`、`validate_ui_view_config`、`ruff E9` 通过；spec §12.7.16 与 TODOS 状态同步更新。

---

## CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-13 | 初稿：域分解、19 个对象、D-R1…D-R10、R0–R6 分期、三问待裁决 |
| v0.2 | 2026-12-13 | ① D-R5 修正：预留 `concurrency_mode` + `priority`，一期只做 `exclusive`；② D-R8 修正：跨店退货由「默认禁止」改为「默认同店、跨店可配 + 权限」；③ R1 补班次四态与三段声明动作、备用金定额下沉门店配置；④ 新增 §4.3 商品主数据扩展（称重/PLU/一品多码/多包装层级）；⑤ 新增 D-R11 价格管控三档、D-R12 负库存策略、D-R13 日清与临期分离；⑥ R2/R3/R4/R5/R6 硬验收补项；⑦ §9 补 2 条风险；⑧ §10 由「待裁决」改为「带依据的建议 + 分期影响」，新增国内研究上游 |
| v0.3 | 2026-12-13 | ① 新增 §2.5 三轮研究整体收敛：共识 G1–G8、真分歧 X1–X3（已裁决）、与头部的差距判定（在商品主数据与门店治理开关，不在架构）；② 对象清单 19 → 22（新增 `item_barcode`、`store_shift_declaration`、`store_stock_clearance`）；③ 新增 §4.4 字段级草案与状态机（9 组对象，含 `store_shift` 四态流转、`retail_transaction` 业务状态与过账状态正交、退货累计量约束、日结差异不改交易）；④ 决策表 D-R1…D-R13 → D-R1…D-R18（新增 D-R14 加盟模型/直营业务、D-R15 线上只作订单来源、D-R16 不自研 POS 前端、D-R17 营业日独立于自然日、D-R18 敏感操作审计清单）；⑤ 新增 §6.1 POS 集成契约（四写端点 + 一读端点、四类错误、离线白名单、促销单真源约束）；⑥ 新增 §7.1 决策→期次映射与反向检查；⑦ R0 验收改为四条门禁；⑧ §8 追加 6 条不采纳；⑨ 新增 §11 开放问题（7 条未验证缺口 + 4 条待裁决 + R0 交付物） |
| v0.4 | 2026-12-13 | ① 商品主数据独立成 spec（`spec-item-master-data-2026-12-13.md`），§4.3 降为引用约束 + 指向；② 补 `item_listings`（门店可售）与 `item_structures(usage='sales')` 两条引用约束；③ `item_barcode` 统一为表名 `item_barcodes`，明确秤码不入表；④ 冻结集建议扩 `is_weighted`；⑤ 交易行快照追加 `uom_factor_snapshot` / 结构版本 / `is_weighted_snapshot`（由主数据 spec §6.3 提出） |
| v0.5 | 2026-12-13 | 同步主数据 spec v0.3：`items` 引用约束补 `style_code`（同款聚合，M3）；R3 按款促销只按 `style_code` 聚合，不建 SPU 父行；文首版本号补齐 v0.4 遗漏 |
| v0.6 | 2026-12-13 | 按平台实证校正 8 项：① D-R3 改为「可售 = `stock_status` × `stock_segment_type='owned'`」，不扩货权枚举（后者被 consignment / reservation 服务按值分支消费）；② 新增 D-R19：税区→`tax_classification`、门店价走 `factor_catalog(location)` + `key_schema(store_item)`，`retail_price` 与 `store_replenishment_request` 改为不建表；③ 新增 D-R20 迟到交易规则，修 §6.1「班次已关=400」与 D-R7 的冲突；④ 对象计数改 19 组 / 21 张本域新建表（#8/#9/#10 复用、#20 已落地）；⑤ §4.4 补 3 组薄对象字段草案 + 1 节门店价取价契约；⑥ R0 验收补域注册；⑦ §7.1 补会员维度预留；⑧ 新增 §12 实现方案（迁移 v560–v566、服务 / 端点 / 守卫 / 测试落点） |
| v0.7 | 2026-12-13 | 按「单一事实源 × 元数据模型驱动」复核，8 处收敛：① 删 `store_profile.allow_negative_stock` 与 `store_stock_policy.sellable_stock_status` / `sellable_segment_type` / `allow_negative_stock`——负库存回归控制参数、可售口径回归平台常量 + 唯一函数；② 新增 D-R21（参数 / 口径 / 备用金 / `business_date` / 条码各留一个落点）与 D-R22（派生快照不当账、促销求值器注册表、POS 端点复用 `action_executor` 审计）；③ `opening_float` 标派生快照，日结 `*_by_tender` / `_line` 标只读快照；④ `default_tax_classification_id` 限定为独立纳税主体；⑤ 「今天能否开单」判定单点（`store_profile.status` ∧ `store_calendar.status`）；⑥ 扫码走 `item_barcodes`（`items.barcode` 为派生镜像）；⑦ D-R12 / D-R17 同步改写；⑧ §4.2 第 6 项口径同步。表数不变（19 组 / 21 张） |
| v0.8 | 2026-12-13 | `store_stock_policy` **并入控制参数**：新增 `retail.restock_lead_days` / `retail.auto_replenish`（org / location 作用域，经 `seeds.control_parameters` 幂等落 `control_parameter_defs`），不建表；对象组 19→**18**、本域新建表 21→**20**，同步 §4.2 标题与注、§4.4 导语与 4.4.11、§7 R0 验收②与 R2 映射、§11.3、§12.1（R2 及合计）、D-R21 第⑥条 |
| v0.9 | 2026-12-14 | 第二轮头部产品研究回填（Toast / D365 / Xstore / Shopify / Square / Lightspeed / SFCC / Oracle / 美团 / 银豹 / 思迅 / 海鼎 / 有赞）：① 新增 D-R23 现金收支明细延后（R1 不建表，禁止复用 `retail_payment`）、D-R24 门店角色不加触发器、D-R25 tender 值域与可用性分层、D-R26 营业日切点默认值、D-R27 跨店退货默认本店入库、D-R28 现金溢短阈值与审批、D-R29 促销确定性裁决与按行分摊、D-R30 离线只做基础收银；② §11.1 缺口 5 收口 / 2 部分收口；§11.2 给出建议默认值；新增 §11.4 研究结论；③ D-R17 切点注记由「行业推断」改为厂商证据；④ §12.1 R1b 去掉 `cash_movement_type` 播种、R6 增 `retail.cash_variance_threshold`；⑤ 新增研究文档 `research-retail-head-products-r2-2026-12-14.md` |
| v0.10 | 2026-12-14 | 按「单一事实源 × 元数据模型驱动」复核已提交 R1 代码与 20 张表 YAML：① 新增 D-R31 可营业判定与现金合计各一函数（`is_store_open` / `cash_totals`）、D-R32 动作/守卫/权限三件套必须同时登记、D-R33 枚举三处一致（YAML / seed / CHECK）并补 drift 测试、D-R34 金额与派生字段 `readonly_always`（交易头/行 11 个字段）、D-R35 状态机单表 + 单 `_transition()`；② 新增 §12.7：7 条实现偏差（D-1…D-7）、16 条 SSOT 清单、8 组动作/guard/权限矩阵、元数据登记检查表、R1.5 修正顺序；③ §12.3 增动作矩阵指针；④ 明确 R1 现状为「服务层完成、元数据登记未完成」 |
| v0.11 | 2026-12-14 | R1.5 落地（偏差 D-1/D-2/D-4/D-5/D-7 收口）：① `StoreProfileService.is_store_open` 返回 verdict 并供 `open_shift` / 读端点共用；② `CashDrawerService.cash_totals(shift_id)` / `day_totals(store_id, business_date)` 公开，关箱改由声明派生 `expected_cash`；③ `resolve_business_date` / `parse_cutoff` / `date_key` 下沉 `retail_common`（`store_shift_service` 保留同名入口）；④ 新增 `meta/core/retail_guards.py`（5 个 R1 守卫，末尾随 `guard_registry` 注册）+ `meta/services/retail_actions.py`（9 个 handler）+ 三张 R1 YAML 的 `actions[]` / `action_runtime[]` / `guards[]`（权限码 `retail:<显式动作>`）；⑤ 新增 `GET /api/v1/retail/stores/{id}`（`meta/api/retail_api.py`，server/app_builder 双登记）；⑥ 新增 4 个测试文件共 49 条；六门禁 + 租户护栏全绿，剩余 3 条分层越层为 HEAD 既有 |
| v0.12 | 2026-12-14 | R2 落地（门店库存作业，复用既有单据与参数）：① 迁移顺延为 `v565`（v562–v564 被 HCM 招聘占用），R3–R6 顺延 `v566`–`v569`；② 新建 `store_receipt_notes`（1 表，`dispute_task_id` 改 VARCHAR(200) 对齐 `tasks.id`）；③ `transfer_orders` 扩 `source`（DB 枚举 `transfer_order_source`）+ `replenishment_request_no`；④ 新增 `retail_availability_service`（委托 `StockAvailabilityService`，唯一可售口径：`unrestricted × owned` − 活跃预留）+ `store_receipt_service`（差异→`tasks`，`origin_key` 幂等，不双写收货数量）；⑤ 新增守卫 `retail_receipt_note_post`、动作 `store_receipt_note.post`、端点 `GET /api/v1/retail/availability`；⑥ v565 播种 10 个 `retail:*` 权限码 + 2 个控制参数（`domain=inventory`，因 `control_parameter_defs.domain` CHECK 不含 retail）；⑦ 测试 65 + 5 + 8 条全绿，schema 五门禁绿（`declaration_gate` 因他人 HEAD 既有 `notification_delivery.yaml:variant_access` 报错，与本域无关） |
| v0.13 | 2026-12-14 | R2 收口审计：① 补 `meta/tests/migrations/test_v560_store_foundation.py`（v560 六表 DDL 与快照逐字一致 + v560/v561 migrate/verify/rollback/幂等，4 条）；② 枚举一致性补 `transfer_order_source`（YAML / v565 seed / 扩列 CHECK），枚举测试 10 条、零售服务 66 条全绿；③ 新增 §12.7.6：A 盘点差异→任务口径（落点 `inventory_count_service.post`、`origin_key=inventory_count:<id>`、差异凭证仍为调整单、验收 4 条）；B 权限落库口径澄清（角色=`permission_sets`、授权=`permission_set_permissions`、管理员靠 `*` 通配、迁移不写权限集绑定）；C 外部阻塞台账；④ §7 R2 ③ 与 §12.7.4 检查表同步（新增盘点差异任务行） |
| v0.14 | 2026-12-14 | R2 ③ 落地：`inventory_count_service.post` 在过账事务内、`_apply_transition` 之后按 `origin_key=inventory_count:<id>` 幂等派生差异 `tasks`（`type='story'`/`P1`/`human`/`claim`，`doc_ref_type='inventory_count'`，`inputs` 含 `variance_line_count`/`variance_qty`/`adjustment_no`），返回 `variance_task_id`；差异凭证仍为差异调整单，不回写盘点行；新增 `test_inventory_count_variance_task.py` 4 条（有差异建 1 条 / 幂等 / 零差异不建 / 更正保留），盘点 22 + 调整 17 + 冻结 7 条回归全绿；R2 硬验收七条闭合 |
| v0.15 | 2026-12-14 | R3 审视（单一事实源 × 元数据模型）：新增 §12.7.7 A SSOT 裁定 **D-R36–D-R41**（门店价唯一来源=价目表 + `store_item` key_schema；唯一生效价=evaluator 纯函数 + `exclusive`；范围唯一真源=`scope_ref`，回填列须 `readonly_always`；审批唯一通道=`change_request`；清货价格=促销实例、清货库存=调整单）；B 元数据登记清单（v566 五表、pricing 种子、7 枚举三处一致、3 动作 + 2 守卫 + 3 权限码、`GET /retail/prices`、单表状态机、迁移测试）；C 服务落点（`promotion_evaluator` / `promotion_service` / `store_clearance_service`，不新增价格服务）；D 验收映射；E 3 项待裁决；同步 §12.7.3 R3 行（补日清单三件套）与 §12.7.4 R3 行 |
| v0.16 | 2026-12-14 | R3 落地：① `v566__retail_pricing_promotion.py` 建 5 表（DDL 与 `generated_schema.sql` 逐字一致、26 条索引）+ 7 locked 枚举 + 3 权限码 + 幂等门店价种子（`factor_catalog(location)` / `key_schema(store_item)` / `lookup_sequence(LK_STORE_ITEM)`）；② `promotion_evaluator`（纯函数，范围=同维 OR / 跨维 AND）+ `promotion_service`（单表状态机 + 发布/撤销 + 上下文装配）+ `store_clearance_service`（按档位生成 `CLEAR-<store>-<date>-<line>` 促销实例 + 报损调整单草稿）；③ 守卫 `retail_promotion_publish` / `retail_clearance_apply` / `retail_store_price_change`（三档改价，挂 `rate_record.yaml`）+ 3 个动作 handler + `GET /api/v1/retail/prices`（门店价优先 / 缺失回落）；④ 派生列 `readonly_always`（`promotion_scopes` 三列、`store_stock_clearance_lines.qty_before`）；⑤ 测试 6 + 14 + 11 + 9 + 15 + 5 + 守卫 8 + 枚举 8 条，零售服务 133 条全绿；六门禁中 `validate_ui_view_config` 为他人 HEAD 既有失败（`offer.yaml:countdown`）、分层剩 3 条 HEAD 既有越层边 + 招聘域登记缺口 |
| v0.17 | 2026-12-14 | R3.1 审批入口收口：① `promotions.yaml` 增 `approval:` 段（`table` / `title_field` / `amount_fields: []` / `approve_permission`）+ 3 个动作（`submit_approval` / `approve` / `reject`）与 `action_runtime`（approve 走 `framework_update` + `require_status:[draft]` + `bo_status:approved`）；② `PromotionService.submit_approval` / `reject` + 时间窗 / scope 预检抽函数 `_ensure_window_and_scope`（提交与发布共用）；③ `v567__retail_promotion_approval.py` 播 `retail:submit_promotion` / `retail:approve_promotion`；④ D-R39 口径改写（审批 = `approval_policy` + `tasks`，`change_request` 不承载促销）；⑤ 测试 8 + 5 条，零售服务 141 条全绿；⑥ 迁移号顺延：R4–R6 = v568–v570 |
| v0.18 | 2026-12-14 | R4 细化（POS 交易，只写 spec）：新增 §12.7.8 A SSOT 裁定 **D-R42–D-R49**（交易事实 / 库存过账 / 金额恒等式 / 价格快照 / 幂等与离线序号 / 支付只登记 / 迟到交易 / 状态机正交）；B 元数据登记清单（v568 四表与快照逐字一致、8 个 locked 枚举三处一致、只读派生字段待补、动作 + 守卫 + 权限三件套全缺、3 端点、迁移测试）；C 服务落点（`retail_transaction_service` + `retail_posting` 薄适配，不写余额 / 订单 / 日结快照）；D 验收映射（§7 R4 ①–⑦ 每条落到测试）；E 5 项待裁决（submit/post 合并、`receipt_no` 生成方、未过账作废、折扣尾差、`external_order_ref` 唯一性）；§7 R4 补 ⑦ 迟到交易，§12.1 / §12.3 的 R4 行与迁移号同步为 v568 |
| v0.19 | 2026-12-14 | R4 实现方案细化（第三轮头部产品研究回填，只写 spec）：① 新增研究 [research-retail-pos-transaction-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-pos-transaction-2026-12-14.md)，7 条结论（离线补传=待确认凭证、禁离线顺序整数号、当日作废跨日退货、尾差入末行、支付独立幂等键、关班须见在途交易、离线时长是厂商策略）；② 新增 **D-R50 作废边界**（`void` 仅当日且未日结，跨日走 R5 退货）、**D-R51 尾差与支付幂等键**（`Truncate` + 尾差入末行 + `external_ref` 唯一）、**D-R52 关班在途交易**（R6 阻塞项）；③ §12.7.8 E 五项待裁决全部裁决；④ 新增 **§12.7.9 实现契约**：3 端点 + 请求 / 响应 DTO + API↔DB 字段映射、V1–V12 校验顺序与 10 个错误码、分摊伪代码、`status × posting_state` 迁移表、过账幂等时序、17 条测试清单；⑤ §12.7.8 B 记支付幂等键缺口（迁移前先改 YAML 与快照） |
| v0.20 | 2026-12-14 | 按「单一事实源 × 元数据模型驱动」复核 R4（§12.7.10）：① **7 项问题**——折扣额三层可写、幂等键三处判定、`settlement_posted` 无载体、business_key 无唯一索引、`readonly_always` 全缺、`external_ref` 误写为新增字段、`register_id` 与支付状态列无归属；② 新增裁定 **D-R53 折扣三层**（明细唯一真源，行 / 头只读派生）、**D-R54 幂等判定**（只留唯一索引 + 服务层）、**D-R55 迟到结算可见性**（只读投影，禁加标记列）、**D-R56 business_key 即唯一键**、**D-R57 只读派生收敛**（头 10 + 行 5）；③ 同步修正 §12.7.8 A/B、§12.7.9 A/B、§12.7.3（守卫去掉 `idempotent_key`）；④ 补「看似双写但合法」4 条说明（`receipt_no` vs 幂等键、`posting_state` vs 过账单据、`posted ∧ failed` 并存） |
| v0.21 | 2026-12-14 | R6 细化（第四轮头部产品研究回填，只写 spec）：① 新增研究 [research-retail-day-close-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-day-close-2026-12-14.md)，10 条结论（日结 ≠ 财务关账、全部班次关闭、钱箱口径 vs 营业款口径、在途阻断、阈值 + 原因 + 审批、外部渠道 T+1、反结账高风险、抹零 / 退款可定位、幂等）；② 新增 §12.7.11 A–H：**D-R58 快照唯一落点**（头三 JSON 列删除）、**D-R59 状态唯一**（删 `is_locked`，行 status 只读）、**D-R60 期望口径**（支付行净额，现金不含备用金）、**D-R61 声明口径**（现金 = `closing_count − opening_float`，与 R1 溢短同数）、**D-R62 日结边界**（不做财务 / 渠道对账）、**D-R63 班次边界**（全部 closed）、**D-R64 差异出口**（tasks + 既有单据，不建凭证表）、**D-R65 在途阻断**（pending / failed）、**D-R66 差异审批**（阈值 + 任务完成）、**D-R67 关账终态**（不 reopen）、**D-R68 幂等与并发**、**D-R69 下钻与只读投影**；③ 同步 §4.4.8 不变量、§7 R6 验收 ①–⑩、§7.1 R6 决策映射、§12.1 v570 清单（2 表 + 2 视图 + 3 枚举 + 3 权限码 + 1 参数）、§12.3 / §12.7.3 R6 行；④ 明确 v561 **未播**日结三枚举，v570 补播 |
| v0.22 | 2026-12-14 | 按「单一事实源 × 元数据模型驱动」复核 R6（§12.7.12）：① **10 项问题**——`tender_type` 硬编码 6 值截断 R1 扩展性、`declared_amount` / `diff_type` 未标只读、行 `status` 第二状态机、头 `diff_total` 重复存储、YAML 注释仍写 v560 / v561、`actions[]` / `guards[]` 缺失、R1 `expected_cash` 关箱快照与 R6 实时现金双源、行集合漏「仅有声明」tender、头行 `note` 语义重叠、`cash_drawer_sessions.expected_cash` 未标只读；② 新增裁定 **D-R70 支付方式值域**（DB 枚举唯一，删 YAML `enum_values`）、**D-R71 行金额/分类只读**、**D-R72 行状态不落库**、**D-R73 头差异不落库**（删 `diff_total`）、**D-R74 注释即契约**、**D-R75 动作三件套**、**D-R76 现金双源与迟到桥接**（`day_diff = Σ stored_over_short − late_cash_net`）、**D-R77 行集合并集**、**D-R78 差异原因字段**（`diff_reason`）、**D-R79 R1 现金快照只读**；③ 同步 §4.4.8、§7 R6 ⑨、§12.1（R6 枚举 3→2）、§12.7.11 A/B/D/G/H；④ 新增「两个层级的迟到」口径：迟于班次计入日结并用桥接解释，迟于日结才不回写快照 |
| v0.23 | 2026-12-15 | R5 退货细化与「单一事实源 × 元数据模型」复核（§12.7.13，上游研究 [research-retail-returns-2026-12-15.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-returns-2026-12-15.md)）：① **12 项问题**——退款归属跨 R1/R6 冲突（`retail_payments` 按原交易归属导致跨日 / 跨班 / 跨店退款写回原口径）、头 `refund_payment_id` 表达不了 1:N、头 `refund_tender_type` 与支付行双源、`retail_refund_tender_type` 枚举命名漂移、`is_restock` + `return_stock_status` + `damaged` 段三处双写、有原单行仍写 `unit_price`、4 列金额/税额未标只读、无单额度与商品可退 / 期限无载体、可退量视图未入清单、换货无 1:1 载体、D-R90 成本回冲无平台列、冲正 / 审批列 / `is_offline` / 权限命名 / `v569` 被占；② 新增裁定 **D-R80 无单退货例外化**、**D-R81 可退量投影 `v_retail_returnable_lines`**、**D-R82 退款 tender 唯一真源 = `retail_payments(direction='out', retail_return_id)`**、**D-R83 换货组合化**、**D-R84 处置意图唯一 = `inventory_disposition`**、**D-R85 跨店三归属**、**D-R86 离线收紧**、**D-R87 `items.is_returnable`**、**D-R88 退款额上限与 4 列只读**、**D-R89 期限 / 价保列**、**D-R90 成本回冲收窄（R5 不做）**；③ 迁移定号 **`v573`**（`v569` / `v571` 被 HCM 占用）：2 表 + 4 locked 枚举 + 8 权限码 + 3 参数 + 2 只读视图 + ALTER 3 表（`retail_payments` / `items` / `store_profiles`）；④ 同步 §4.4.7（字段全重写 + 6 态状态机 + 8 条不变量）、§4.2 #18、§7 R5 ①–⑧、§12.1 R5/R6、§12.3 R5、§12.7.2 #9 与新增 #17–#20、§12.7.3 R5；⑤ 明确跨批契约修正（F 节：R1 `_cash_flow` 与 R6 `expected_totals` / `refund_amount` / 下钻按方向分流同批修） |
| v0.24 | 2026-12-15 | R5 落地收口 + 零售主线审计：① R5 迁移实际落 `v575__retail_returns.py`（原定 v573，v573/v574 被并行批次占用），同步 §12.1 / §12.7.4 / §12.7.13 的迁移号与测试文件名（`test_v575_retail_returns.py` / `test_retail_return_api.py`）；② §12.7.4 的 R5 行改「完成」，`readonly_always` 行补 R4（D-R57）；③ 主线遗漏与二期项登记 `docs/TODOS.md` R-1…R-8（L1 支付域衔接、实收/检验、R5 二期 4 项、POS OpenAPI 同步、E2E、R6 多钱箱、线上单退货引用口径、R4–R6 声明契约测试） |
| v0.25 | 2026-12-15 | R5 交付后「单一事实源 × 元数据模型」复核（§12.7.14）：① **8 项实证问题**——处置过账写入只读视图 `receipts`/`receipt_lines`（夹具自建物理表假绿，`inventory_issues` 绕过服务且直接改 `reversed`）、目标库存状态仅编码在 `remark`、多行退货按表头幂等丢行（docstring 称含 `source_line_id` 实际 `_find_doc` 只按表头）、超窗判定双实现双时钟（视图 UTC `julianday('now')` vs 服务本地 `date.today()`）、`retail_payments.status='reversed'` 死枚举与负额补偿双语义、POS 端点四处真源漂移、实收检验候选列与 `receipt_lines` 双源、`member_ref` 无索引 / 换货 1:1 锁死；② 新增裁定 **D-R91 写锚点过账**、**D-R92 处置目标结构化**、**D-R93 表头唯一 + 行幂等**、**D-R94 期限单源**、**D-R95 退款补偿式反冲**、**D-R96 路由漂移门禁**、**D-R97 实收检验真源在 receipt_lines**、**D-R98 线上单退货引用冻结**、**D-R99 一退多新单预留**；③ 同步 `docs/TODOS.md` R-2/R-3/R-4/R-8 并新增 R-9…R-15 |
| v0.26 | 2026-12-15 | §12.7.14 落地（R-9 / R-10 / R-11 / R-12）：新增迁移 `v576__retail_return_inventory_align.py`（结构化 `target_stock_status` / `source_line_id`、`receipts`/`receipt_lines` 视图纳入 `retail_return`、可退视图改本地营业日 + `price_adjust_window_ok`）；`retail_return_posting` 改落 `deliveries`/`delivery_lines` 与 `inventory_issues`/`inventory_issue_lines` 并实现行级幂等 / 草稿冲正取消；服务 V5 改读视图窗口结果；测试 30+2 新增/回归、门禁全绿 |
| v0.27 | 2026-12-15 | §12.7.14 E 待办清理批（无需业务决策项）：R-4 OpenAPI 重写 + 路由漂移门禁测试；R-5 服务级全链路 E2E（并修复 R6 `store_day_close_service` 两处 `float/Decimal` 混算）；R-7 线上 pickup 退货断言；R-8 声明契约改元数据遍历式；R-13 `retail_payments.status='reversed'` 注明预留；R-14 `ix_retail_transaction_member`（v577 迁移）+ `list_by_member` + 只读 `GET /retail/transactions?member_ref=`；spec §6.1 端点表同步 17 个操作 |
| v0.28 | 2026-12-15 | 新增 §12.7.15 逆向与异常处理细化（R-16–R-23，衔接 TODOS 研究缺口）：① 头部对标（Shopify POS activity log/POS permissions/refund troubleshooting/offline；Square Activity Log/Refunds API 状态/offline 72h；Lightspeed void/audit scope；Oracle Xstore Post Void；SAP ARM 审批/贷项与 VL09 反向过账；有赞退货改价反结账授权/离线回传；Stripe 幂等键保留）；② 新增裁定 **D-R100 冲正原子性/幂等/已过账库存反向**、**D-R101 敏感动作审计四要素**、**D-R102 离线显式标记/白名单/价差 adjustment+任务/离线时长**、**D-R103 退货审批任务闭环**、**D-R104 调整凭证边界与任务 payload（D-R20 的“凭证”归财务域）**、**D-R105 统一 error_class + HTTP/retryable**、**D-R106 作废库存草稿单清理**、**D-R107 退款执行状态分层（L1）**、**D-R108 幂等键 24h 与重试规则**；③ 细化 6 条流程（退货冲正/交易作废/离线迟到/审批/日结调整/错误重试）与 R-16…R-23 验收映射、实施顺序（P1 先 R-16/R-17/R-19，R-18 预留 `v578`）；④ 追加逆向/异常处理头部产品 Sources |
| v0.29 | 2026-12-15 | 新增 §12.7.16 逆向/异常处理实现方案与任务（SSOT × 元数据审视）：A 单一事实源结论 10 项（错误映射单一入口、审计复用 `audit_logs`/`write_business_audit` 不直接 INSERT、幂等复用平台 `meta.core.idempotency` + `task_idempotency` 不建新表、离线白名单/价差参数单一真源、折扣表新增 `affects_total` 备忘标记避免污染三账、审批复用 `ApprovalTaskService`+`approval_request_id`、库存冲正只走 `ReceiptService`/`InventoryIssueService`、任务抽 `retail_tasks.ensure_task`、退款状态归 L1）；B 任务分解 **T1–T8**（文件范围/实现要点/测试验证）；C 三批实施顺序与依赖（P1 T1–T3 无迁移；T4 唯一迁移 `v578`；P2 T7–T8）；D 每任务 DoD 与测试/门禁 |
| v0.30 | 2026-12-15 | §12.7.16 **P1 第一批 T1/T2/T3 完成**：T1 `reverse_return` 单事务原子回滚 + 已有冲正单重放/续过账 + 库存领域反向（`ReceiptService.cancel` / `InventoryIssueService.cancel|reverse`，`posted/issued` 稳定 409 码，API 映射 409）；T2 新增 `retail_audit.log_retail_event` 薄封装（固定 `extra_data` 键，失败吞掉不回滚业务）接入退货/交易手工改价折扣与作废/强制开箱/盲关作废补录/日结/清货/收货差异；T3 `create_return` 同事务建审批任务（`origin_key=retail_return:<id>:approval`）回写 `approval_request_id=tasks.id`、`submit_approval` 幂等、`approve/reject` 同事务关任务、`ApprovalTaskService.close_open_tasks`；新增/扩展测试 `test_retail_audit.py`、`test_retail_return_approval.py`、`test_retail_return_service.py`（T1）、`test_retail_return_api.py`（409）、`test_retail_full_flow_e2e.py`（回滚+成功）；R1–R6 回归与四门禁全绿 |
| v0.31 | 2026-12-17 | §12.7.15 F / §12.7.16 **P1 第二批 T4（R-18 离线 POS）完成，迁移 `v598`**（`v578` 永久空档，不回填；会员未合并分支占 `v597` 故顺延）：① YAML 增 `retail_transactions.is_offline` + 索引 `(store_id, is_offline, business_date)`、`retail_transaction_discounts.affects_total`，`sync_schema` 重生；`v598` 两列 + 一索引 + 4 参数种子（矩阵 JSON / 阈值 `0.01` / 窗口 `24` / `retail.require_idempotency_key=false`）；② 新增 `retail_offline_policy.py`（纯白名单矩阵唯一入口，fail-closed，缺维度空集，默认值不内置）与 `retail_price_quote.py`（`quote_lines` 取价单一编排，`GET /prices` 同源）；③ 交易服务：离线落 `is_offline`、矩阵校验拒 `OFFLINE_ACTION_FORBIDDEN`（唯一新增错误码 400）、唯一键 IntegrityError 幂等回读、`_payable_discount_total()` 唯一合计入口 + 拒客户端 `source='adjustment'`、同步重算参考价 `≥ threshold` 写 `affects_total=0/line_no=0/source='adjustment'` 派生行 + `offline_conflict` 任务（`origin_key=retail_transaction:<id>:offline_price_diff`）+ `offline_price_diff` 审计（不改净额/支付；取价失败只记任务审计）、超 `offline_max_hours` 标迟到 + `offline_window_exceeded` 任务 + 卡支付 `offline_late_settlement` 审计、回执 `offline` 块；④ 退货 `assert_return` 矩阵前置（跨店/无原单/价保/override 退款 tender 白名单）；`GET /stores/<id>` 下发 `offline_policy`；⑤ 新增测试 `test_v598_retail_offline.py`（6）、`test_retail_offline_policy.py`（13）、`test_retail_offline_transaction.py`（10）及回归：交易服务 27、退货服务 34、取价 API 6、退货 API 7、门店价 15 全绿 |

---

## Sources

外部：
- [Oracle Retail Merchandising System / RA / SIM 模块说明（OCI 文档）](http://docs.oracle.com/en-us/iaas/Content/database-at-gcp/gcpoa-oracle-applications-oa-retail-merchandising-system.html)
- [Oracle Retail Price Management（RPM）能力说明](http://docs.oracle.com/cd/E76310_01/pdf/160/html/implementation_guide/MOM%20Applications.htm)
- [Oracle Retail Merchandising（官方产品页）](https://www.oracle.com/kr/retail/merchandising/)
- [RPM 价格事件生命周期：Create → Approve → Execute（第三方，中低置信度）](https://blog.retailcoder.com/blog/rpm-price-event-lifecycle-create-approve-execute)
- [Salesforce POS（官方产品页，离线模式）](https://www.salesforce.com/in/commerce/point-of-sale/)
- [Salesforce BOPIS（官方页）](https://www.salesforce.com/in/commerce/increase-conversion-with-pos/)
- [Salesforce Commerce Cloud Innovations（Dreamforce '26，店员 Agent GA 2027-01）](https://www.salesforce.com/ca/commerce/innovations/)
- [Salesforce Unified Retail Commerce（clienteling）](https://www.salesforce.com/commerce/unified-commerce/unified-retail-commerce/)
- [Toast 现金管理（Cash in/out、Payout、Cash drop、No sale）](https://doc.toasttab.com/doc/platformguide/adminCashDrawerPOSOperations.html)
- [D365 Commerce 现金管理（Float entry / Tender removal / Safe drop / Bank drop）](https://learn.microsoft.com/en-us/dynamics365/commerce/cash-mgmt)
- [D365 Commerce 班次与钱箱（Blind close 权限）](https://learn.microsoft.com/en-us/dynamics365/commerce/shift-drawer-management)
- [D365 Commerce 支付方式与收银台 payment profile](https://learn.microsoft.com/en-us/dynamics365/commerce/payment-methods)
- [Oracle Xstore 开闭店与 24/7 营业日](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/23.0/rpxmg/register-open-and-close.htm)
- [Shopify POS 离线功能（禁用折扣码 / 退换货）](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/selling-offline/offline-features)
- [Shopify 折扣组合规则](https://help.shopify.com/en/manual/discounts/discount-combinations)
- [D365 多折扣应用（Exclusive / Best price / Compound）](https://learn.microsoft.com/en-us/dynamics365/commerce/dev-itpro/Apply-multiple-retail-discounts)
- [Salesforce B2C 促销优先级规则](https://sfcclearning.com/infocenter/content/b2c_commerce/topics/promotions/b2c_promotion_priority_rules.php)
- [Oracle ORMS 促销处理与平局规则](https://docs.oracle.com/cd/E95327_01/oroms/pdf/5/cws_help/ks1020322.htm)
- [美团收银结算时间默认 00:00](https://rms.meituan.com/FAQ/FAQDetail/2326)
- [银豹初次日结默认 6:00](https://blog.pospal.cn/kb/484)
- [银豹称重精度（重量 3 位 / 金额 2 位）](https://blog.pospal.cn/kb/479)
- [思迅多包装换算（主商品单价 = 多单位零售价 ÷ 系数）](https://service.sixun.com.cn/KB/KBShareDetail.aspx?Faq_no=35202410140039)
- [有赞建议售价区间按 SKU 级](https://help.youzan.com/displaylist/detail_4_5-2-42750)
- [海鼎收银员对账单（审核后不可改）](https://docs.open.hydee.cn/h1/UserModuleOperationManual/7RetailCenter/CashiersStatement.html)
- [Oracle Xstore Store Open and Close（所有 register 关闭 / retail period）](http://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/25.0/rpxug/store-open-and-close.htm)
- [Oracle Xstore Register Open and Close（tender 清点 / 差异原因码）](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/24.0/rpxmo/register-open-and-close.htm)
- [D365 Commerce Financial reconciliation（阈值 / 在途离线交易）](https://learn.microsoft.com/en-us/dynamics365/commerce/fin-recon)
- [Shopify POS Cash tracking（float / expected / discrepancy）](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/cash-register-management/cash-tracking)
- [思迅班次对账与长短款](https://service.sixun.com.cn/KB/OnlineDocReading.aspx?ID=258)
- [微盟营业款对账（应缴 / 实缴 / 差异）](https://help.weimob.com/os/article/6585)
- [微信支付下载账单（T+1 / 三个月 / hash）](https://pay.wechatpay.cn/doc/v3/merchant/4013071218)

逆向 / 异常处理（v0.28 §12.7.15）：
- [Shopify POS activity log（高危动作 + 员工/时间/设备/门店，含 manager override）](https://changelog.shopify.com/posts/pos-activity-log)
- [Shopify Help Center | Activity log for Shopify POS](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/staff-management/pos-activity-log)
- [Shopify Help Center | Shopify POS permissions（允许/拒绝/需要经理批准）](https://help.shopify.com/en/manual/your-account/users/roles/permissions/pos-permissions)
- [Shopify Help Center | Troubleshooting failed or pending Shopify Payments refunds](https://help.shopify.com/en/manual/payments/shopify-payments/refunds-troubleshooting)
- [Shopify Help Center | Shopify POS offline features](https://help.shopify.com/en/manual/sell-in-person/shopify-pos/selling-offline/offline-features)
- [Square Developer | Refunds API（PENDING/COMPLETED/FAILED/REJECTED）](https://developer.squareup.com/reference/square/refunds-api)
- [Square Support Center | Process offline payments with Square（24h/72h）](https://www.square.com/help/ca/en/article/7777-process-card-payments-with-offline-mode)
- [Square Advanced Access | Activity Log（refunds/discounts/voided transactions）](https://squareup.com/us/en/staff/advanced-access?p=t)
- [Lightspeed Retail X-Series | Voiding sales using the sales history](https://x-series-support.lightspeedhq.com/hc/en-us/articles/25534112747291-Voiding-sales-using-the-sales-history)
- [Lightspeed Retail X-Series | What is a voided return?](https://x-series-support.lightspeedhq.com/hc/en-us/articles/25534147164187-What-is-a-voided-return)
- [Lightspeed X-Series API | OAuth Scopes（audit:read）](https://x-series-api.lightspeedhq.com/v2026.01/docs/scopes)
- [Oracle Retail Xstore | Post Void（仅当日、重置 tender/till）](https://docs.oracle.com/en/industries/retail/retail-xstore-point-of-service/21.0/rpxug/void.htm)
- [SAP S/4HANA | Reversal process for Goods Receipts（VL09 反向过账）](https://ganeshsapscm.com/2026/04/21/reversal-process-steps-for-different-type-of-goods-receipts-in-sap-s-4-hana/)
- [SAP Advanced Returns | 退货订单 + 替换订单 + 入库检验](https://fenginfo.com/3689.html)
- [Dynamics 365 Commerce | Offline POS functionality](https://learn.microsoft.com/fil-ph/dynamics365/commerce/dev-itpro/pos-offline-functionality)
- [Dynamics 365 Commerce | Store Commerce mobile offline support（100+ offline ops）](https://learn.microsoft.com/en-us/dynamics365/commerce/dev-itpro/store-commerce-mobile)
- [Stripe Documentation | Idempotent requests（保留首响应 ≥24h）](https://docs.stripe.com/api/idempotent_requests)
- [Stripe Documentation | Advanced error handling / retries](https://stripe.com/docs/error-low-level)
- [有赞 | 云 POS 数据安全（退货/改价/反结账单独授权 + 离线回传）](https://www.youzan.com/wenwen/questions/youzan-cloud-pos-data-security)
- [有赞新零售 | 门店收银系统操作流程：从开班到日结不乱账](https://www.xinlingshou.com/contents/articles/78972.html)

仓库内：
- [location.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/location.yaml)（`location_type` / `warehouse_role=store`）
- [inventory_balance.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/inventory_balance.yaml)（`stock_status` / `stock_segment_type` 唯一键）
- [items.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/items.yaml)（`base_uom` / `barcode` / `net_weight`，无 PLU）
- [item_uom_conversion.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/item_uom_conversion.yaml)（`(item_id, uom_id) → factor`）
- [pricing_determination.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/pricing_determination.yaml)（取价链路）
- [fulfillment_pickup.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/fulfillment_pickup.yaml)（BOPIS 入口）
- [research-retail-head-products-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-head-products-2026-12-13.md)（SAP / D365 / Shopify / 中国连锁）
- [research-retail-cn-head-products-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-cn-head-products-2026-12-13.md)（国内头部深化）
- [research-retail-head-products-r2-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-head-products-r2-2026-12-14.md)（第二轮：现金 / 支付 / 营业日 / 离线 / 退货 / 溢短 / 促销裁决）
- [research-retail-pos-transaction-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-pos-transaction-2026-12-14.md)（第三轮：交易上传 / 交易号 / 当日作废 / 折扣尾差 / 支付幂等）
- [research-retail-day-close-2026-12-14.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-day-close-2026-12-14.md)（第四轮：日结边界 / 现金口径 / 差异审批 / 在途交易 / 外部对账）
- [research-retail-returns-2026-12-15.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-returns-2026-12-15.md)（第五轮：原单 / 无单退货 / 可退量 / 退款渠道 / 换货 / 回库段 / 跨店 / 离线）