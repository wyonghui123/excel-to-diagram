# 全渠道经营研究报告（统一库存 · 全渠道订单 · 门店履约 · 通退通换 · 会员 OneID · 结算与治理）

> 状态：**草案 v0.1（2026-12-15，研究稿，未冻结）**。本文从**全渠道（Omnichannel / Unified Commerce）**视角，跨零售门店（retail）、第三方电商平台（B2C）、自营商城、OMS/履约、库存、会员/CRM、财务与集成做一次横向研究，识别已有底座、能力缺口、头部产品做法、关键决策与分期建议。
> 上游：`spec-oms-supply-chain-unified-architecture-2026-12-06.md`（统一订单 / 履约 / 寻源 / 退货 / 自提 / BOPIS / BORIS / G1–G10 / T23–T30）、`spec-retail-module-scope-2026-12-13.md`（门店班次/库存/价促/POS 交易/退货/日结 R1–R6、D-R15 线上边界、R-14 `member_ref`）、`research-b2c-ecommerce-module-2026-12-15.md`（v0.1 通用 B2C + v0.2 平台售卖收缩）、`spec-integration-module-2026-11-15.md`、`spec-pii-permission-adaptation-2026-12-15.md`。
> 外部样本：Shopify（Unified Commerce / POS / Store Fulfillment / BOPIS）、Salesforce（Commerce + OMS + OCI）、Manhattan Active Omni、Oracle Retail（Xstore + OROMS）、Microsoft Dynamics 365 Commerce、OneStock（BORIS）、有赞（连锁八大通 / 全渠道会员通）、微盟、万里牛（门店线上线下库存同步）、旺店通/聚水潭/吉客云、美团闪购牵牛花 / 思迅聚合外卖、McKinsey / TU/e BOPS-BORS 研究。

## 0. 结论先行

1. **全渠道不是一个新交易系统，而是跨域能力层**：统一商品/价格、统一库存/ATP、全渠道订单/履约、通退通换、会员 OneID/权益、结算/业绩归属、统一数据/客服治理。**交易事实仍归各域**（`sales_orders` / `retail_transactions` / `inventory_*` / 退货单 / 财务），全渠道层只做「策略配置 + 编排 + 读模型」，**不建 `omni_orders` / `omni_inventory` / `omni_member` 第二套事实表**。
2. **平台已具备大量骨架，不是从零开始**：零售 R1–R6 已落地（班次/钱箱/POS 交易/门店促销/门店退货/日结）；OMS 统一架构已定 B2B/门店/电商三渠道对象统一、自提（`fulfillment_pickup` 已有表）、门店发货、BORIS（G8）、渠道配额（G5）、换货（G7）、G1–G10 与 T23–T30；库存侧已有 `inventory_reservation` / `inventory_lock` / `inventory_allocation_rules` / `inventory_quota_ledger`；服务侧已有 `cases` / `service_request` / `holds` / `tasks` / `approval`；集成侧有 `integration_connection` / 投递 / staging / `task_runs`。
3. **真正缺口集中在 8 块**：
   - ① 门店履约档案与产能（哪些店能发货/自提/即时配送、时段、日产能、安全缓冲、停发/暂停）；
   - ② ATP / 承诺与「一盘货」策略层（展示锁定/渠道配额/安全缓冲/软硬锁/离线 POS 优先/盘点校准，目前有表无策略服务）；
   - ③ 门店履约作业面（门店拣货/打包/交接/自提核销/部分提货/过期释放/超时重派，缺少门店端任务与工作台）；
   - ④ 通退通换的入口/策略与跨渠道退款路径（`retail_returns` 与销售退货 `sales_orders(return/exchange)` 两条链尚未统一编排，BORIS 无策略与验收入库路由）；
   - ⑤ 会员 OneID / 权益（没有 C 端会员域，`customer_accounts` 是 B2B；`member_ref` 只是占位；平台会员有严格能力边界）；
   - ⑥ 结算/业绩归属/分账（平台佣金、门店履约归属、导购、加盟/寄售内部结算、配送费/补贴分摊全缺，财务支付域也待建）；
   - ⑦ 离线 POS / 弱网与冲突仲裁（retail 离线能力 T4/`v578` 尚未实现）；
   - ⑧ 即时零售/O2O 平台与同城配送接入（美团闪购/饿了么/京东秒达/淘宝闪购/抖音小时达 + 美团跑腿/蜂鸟/达达/闪送/顺丰同城）与统一全渠道视图/KPI/客服工作台。
4. **头部产品的共识**：
   - Shopify：**一套系统共享库存、订单、客户**（unified commerce），POS/线上/多地点一体化；门店原生支持 BOPIS、curbside、local delivery、ship-from-store；BOPIS 要求购物车全部商品在自提店有货，否则先调拨；
   - Salesforce：Commerce + **OMS + OCI（统一库存与客户档案）**，线上/门店统一库存、门店作为履约中心；
   - Manhattan Active Omni：**ActiveOrder（订单+库存+交付承诺统一编排，ActiveAgents 在超时前自动重派） + ActiveStore（POS+门店库存+门店履约）**，Gartner DOM 领导者；
   - Oracle Retail：Xstore POS + **OROMS 作为订单主记录（验证、客服改单、多支付、税终算、RMA）**，60+ 全渠道旅程、智能订单路由可配置；
   - Dynamics 365 Commerce：线上/门店/呼叫中心一体化，Store Commerce + CSU，BOPIS、忠诚度/clienteling；2026 支持**跨法人内部订单自动生成与跨法人 DOM/门店履约**；
   - 国内：有赞「**连锁八大通**（商品/库存/订单/会员/储值/营销/数据/资产）」+ 全渠道会员通（手机号归并，明确平台能力边界与历史余额问题）；万里牛「**四层库存解耦 + 动态安全缓冲 + 软硬锁 + 离线 POS + 五维路由 + 三类门店履约 + 四类共享场景 + 五条防超卖铁律 + 分润/内部结算**」；微盟便利线上线下一体化；旺店通「一盘货」渠道配额/安全库存/智能调拨；即时零售聚合（美团牵牛花/思迅）打通接单、库存、收银与配送。
5. **一盘货的核心不是把门店库存直接加到线上可售**，而是：**四层库存解耦**（实物在架 → 展示/物理锁定 → 渠道专属配额 → ATP 可承诺）+ 动态安全缓冲 + 软锁/硬锁 + 离线 POS 本地成交优先（时间戳仲裁）+ 定期盘点校准 + 渠道同步缓冲/阈值下架。否则会出现「顾客试衣未买单、线上已秒杀扣库」的超卖死锁。
6. **门店履约必须「承诺 + 路由 + 作业」三件套**：只有 ATP/路由没有门店 pick/pack/核销/产能不能兑现承诺；路由要从 5 个维度评估（距离时效、库存深度与安全线、履约成本、门店打包产能/负载、拆合单/赠品等特殊策略），并支持超时重派/拆单兜底。
7. **售后要从「退货执行」升级为「全渠道售后经营」**：学术研究（TU/e）表明 **线上购买到店退货（BORS/BORIS）能显著提升换货率与留存收入**，且线上→门店的引导效果远高于门店→线上；但退款路径不同（线上原路/平台退 vs 门店现金/收银原路/授权/储值），必须策略化而不是强行合并退货表。
8. **会员 OneID 要尊重平台边界**：以官方渠道（淘宝/京东/抖音/微信小店/小红书/拼多多等）+ 手机号/unionid/会员卡号绑定归并，**不得抓取未授权平台数据**；平台权益互通按渠道能力矩阵（并非所有平台都开放积分/等级/券互通，历史余额与储值更受限）；单点账本（优先选 ERP/中台计算积分/等级，各渠道按同规则执行）。
9. **结算/业绩归属是组织落地关键**：谁引流、谁履约、谁拿业绩、门店/导购佣金、平台佣金/补贴/达人佣金/配送费、加盟/寄售内部结算，如果不在财务域与规则层解决，门店与平台团队没有动力推全渠道。**零售日结只算门店钱箱/交易，不混线上履约**；门店绩效/全渠道贡献用独立读模型/结算明细。
10. **建议切口（最小闭环）**：先做「**门店履约档案 + 共享库存/ATP + 线上单门店发货/自提 + BORIS 退货到店 + 统一视图/异常任务**」，选 1 个区域/1 批直营门店、1–2 个履约旅程和 1 个退货旅程试点；会员 OneID、结算/业绩归属、即时零售、BISRO/换货深化随后按业务价值推进。不要一期做「全渠道大中台大屏」。

## 1. 全渠道定义与边界

### 1.1 三个常混概念

| 概念 | 定义 | 关键判别 |
|---|---|---|
| 多渠道（Multichannel） | 同时经营多个渠道（门店、电商平台、小程序、电话），各渠道系统/库存/会员各自独立 | 渠道多，但数据不通 |
| 全渠道（Omnichannel） | 以消费者为中心，跨渠道共享商品/库存/订单/会员/权益/售后/履约，体验连续 | 跨渠道共享与互认 |
| 统一商务（Unified Commerce） | 全渠道的底层架构形态：**一套系统承载所有渠道的库存、订单、客户、支付/履约数据**，不做多渠道数据同步拼装 | 单一事实源 + 实时一致 |

本项目已有条件天然适合走 **Unified Commerce 底座 + 全渠道策略层**：平台本身就是统一对象模型（OMS 统一订单/履约/库存/退货/自提 + 零售 + 财务 + 平台治理），无需像 SaaS 那样把多个系统拼接起来；难点在执行层策略与组织流程。

### 1.2 平台内边界（建议）

| 层 | 归属 | 全渠道关系 |
|---|---|---|
| 交易事实 | `sales_orders`（B2B/电商/门店履约单/退货/换货）、`retail_transactions`（POS 即时成交）、`deliveries`/`fulfillment_*`、`inventory_*`、`retail_returns`、`credit_memo`/财务 | 全渠道不新建交易事实表；读模型可跨表聚合 |
| 渠道接入 | `channel_shop` / `channel_inbound_event` / `channel_order_raw` / `channel_order_ext`（B2C 研究） | 平台订单来源；与门店履约/退货对接 |
| 策略与规则 | 渠道/门店履约档案、库存策略（四层/缓冲/配额/锁）、审单/路由/售后/会员/结算规则 | 全渠道层核心新增物 |
| 编排与任务 | OMS 编排/寻源/拆合单/改派、`fulfillment_pickup`、`holds`、`change_requests`、`tasks`、`cases` | 全渠道承诺与例外闭环 |
| 会员与权益 | `party(person)` + 会员子域（`member_*`，范围待裁决） | 全渠道 OneID/积分/等级/储值/券 |
| 结算与归属 | 财务域（L1 支付/退款/结算待建） + 规则配置 + 结算明细 | 全渠道收益归属与对账 |
| 数据与治理 | 统一读模型/视图/指标、客服工作台、RBAC/数据范围/PII/审计 | 全渠道可视化与例外处理 |

## 2. 头部产品研究

### 2.1 国际：统一商务 / DOM / 门店一体化

| 产品 | 全渠道定位与能力 | 借鉴点 |
|---|---|---|
| **Shopify**（Unified Commerce / POS / Store Fulfillment） | 一套系统把线上与门店销售、**库存/订单/客户数据共享**；Omnichannel POS 多地点、跨店调拨、门店级报表、员工账号；门店原生支持 **BOPIS / curbside / local delivery / ship-from-store**；BOPIS 仅当购物车全部商品在自提店有货，否则用门店调拨补货；离线/多地点库存与退货在 POS 内闭环；与 Manhattan Active Omni 推出原生 App（订单/库存/支付/履约预置流） | 统一库存/订单/客户是底座；门店履约是原生流程不是外挂；**"仅当全单有货才允许自提"** 的 ATP 口径；与专业 OMS 互补组合 |
| **Salesforce**（Commerce + OMS + OCI） | Commerce Cloud 负责数字商务体验；**Order Management** 负责订单路由/履约/售后；**OCI（Omnichannel Inventory）统一库存**把门店与线上库存合并为一份（2026 GA：一个库存记录服务门店与 storefront，每笔销售/退货/调拨实时可见），门店成为履约中心；统一 B2C + POS 客户档案；SCAPI/MCP 开放接口 | **Commerce / OMS / 统一库存三层分工**；门店即履约中心；统一客户档案；实时库存事件驱动 |
| **Manhattan Active Omni** | Gartner DOM 领导者；**ActiveOrder**：订单、库存、交付承诺统一编排，**ActiveAgents** 在承诺时限前自动重派/找替代方案；**ActiveStore**：POS + 门店库存 + 门店履约在一个平台；企业承诺与履约（Enterprise Promise & Fulfill） | 承诺（Promise）是比订单/库存更高一层的编排对象；**超时前自动重派**；门店 POS 与履约同一工作台 |
| **Oracle Retail** | **Xstore POS + OROMS**：OROMS 是订单主记录（订单校验、客服改单、多支付编排、目的地税终算、缺货补发/延期、代发 PO、RMA）；提供 60+ 全渠道旅程与可配置订单编排/智能订单路由；门店实时库存（RFID/电子价签等开放接入）；门店与 DC 统一库存可见 | **订单主记录与 POS/电商前台分离**；多支付/税终算/RMA 归订单主记录；编排规则可配置而非编码；门店实时库存接入 |
| **Microsoft Dynamics 365 Commerce** | 线上商店/实体 POS/呼叫中心/第三方平台统一；Store Commerce + CSU；BOPIS、忠诚度/clienteling、渠道差异化定价、统一库存；2026 发布周期支持**跨法人仓库自动生成内部订单**、跨法人 DOM 规则/POS 门店履约可见与客户信息展示 | **全渠道含呼叫中心**；跨法人/多法人内部订单自动化；渠道差异化定价；门店端客户经营（clienteling） |
| **OneStock**（Unified Returns / BORIS） | 门店作为退货中心：店员用 Store App 校验订单与实物、验货后按规则退款/换货，实时更新库存；统一退货编排 | 门店退货作业需要 App + 验货 + 实时库存更新 + 规则驱动 |

### 2.2 国内：私域/门店 SaaS + 电商 ERP + 即时零售

| 产品 | 全渠道能力 | 借鉴点 |
|---|---|---|
| **有赞**（微商城/门店/连锁/全渠道） | **连锁八大通**：商品通、库存通、订单通、会员通、储值通、营销通、数据通、资产通；全渠道销售协同商品/库存/订单/会员/服务；**全渠道会员通/积分通**：通过手机号把淘宝/天猫/京东/抖音/微信小店/小红书/线下门店会员绑定归并，统一等级/积分；明确**平台能力边界**（部分平台不开放券/积分、历史余额需切换规则）；有赞支付分账；本地生活/即时零售（美团闪购/淘宝闪购/京东外卖等）；导购/连锁组织权限 | **会员 OneID 实操口径**（手机号做主键、平台边界矩阵、历史余额处理）；连锁八大通可作为模块清单；资产/结算独立 |
| **微盟** | 微商城/便利/零售/餐饮解决方案，线上线下一体化闭环（收银管理、库存、仓储配送、会员营销、财务）；便利行业案例：80+ 门店、30 万会员、年销 1.5 亿+ | 门店+线上闭环；行业化（商超/便利/生鲜）方案；收银/库存/会员/财务一体 |
| **万里牛**（门店线上线下库存同步） | **四层库存解耦**：物理在架 → 展示/物理锁定 → 渠道专属配额 → ATP；动态安全缓冲（按门店等级/动销/品类/时段）；**软锁**（下单占用 ATP，未支付可释放）与**硬锁**（支付/审核锁定物理库存）；**离线 POS 自治**（本地缓存价格/库存/会员，断网成交回传，冲突按时间戳仲裁、线下物理成交优先，线上单改派）；**五维门店微仓路由**（距离/时效、库存深度/安全线、履约成本、门店打包产能/负载、拆合单/赠品）；**三类门店履约**（门店快递发货、即时配送 30–60 分钟、自提核销）；**四类共享场景**（门店发货共享需留安全库存、O2O 即时用门店库存、BOPIS 部分共享+配额+锁+超时释放、加盟不直接共享需先结算）；**五条防超卖铁律**（门店安全库存、渠道可售比例、下单锁库、POS 实时扣减、定期盘点校准）；**分润/内部结算**（谁引流、谁履约、谁业绩） | 最完整的国内「一盘货 + 门店履约 + 防超卖 + 分润」操作手册；可直接映射为我们的策略与规则模型 |
| **旺店通 / 聚水潭 / 吉客云** | 多平台多店铺「**一盘货**」共享库存池；按店铺销售占比分配可售量、统一安全库存阈值；缺货智能调拨；多仓/门店库存统一；订单-仓储-售后-财务一体 | 配额按占比/安全线配置；跨店/跨仓调拨；一盘货与电商订单中台结合 |
| **即时零售聚合**（美团闪购牵牛花 / 思迅聚合外卖） | 牵牛花：一套系统管理美团/饿了么/京东到家/线下的商品、订单、库存 + 拣货库位 + 配送服务；思迅：接美团外卖/美团闪购/淘宝闪购/京东秒送/抖音，自动接单推收银，**线上单完成即扣本地库存，线下收银/盘点/退货回写平台库存**，生鲜按斤/克换算 | 即时零售独立适配面：接单→门店库存→收银/拣货→配送→回写平台；线下动作实时回写线上库存；称重换算 |
| **会员中台**（百胜 / 驿氪等） | 对接上百家平台/门店/私域/社交，OneID 身份识别与映射；全渠道会员体系（门店 POS/自营商城/平台/企微/导购/广告） | OneID 跨触点映射；平台、私域、门店各有边界；会员中台与交易中台分工 |

### 2.3 研究/分析机构结论

- **McKinsey（全渠道供应链）**：应建立**跨渠道库存池**；按需求预测、预测准确率、提前期与可靠性算法确定 DC/门店/伙伴的最优库存水位，并持续再优化跨渠道分配；消费者应看到实时库存可见性。
- **TU/e（BOPS / BORS 研究）**：线上购买到店退货（BORS）的到店旅程显著提升换货率与留存收入，尤其对历史价值较低客户；**线上→门店的引导效果显著高于门店→线上**；BOPS 促进品类探索与后续到店增量消费。
- **Shopify 全渠道物流 8 大挑战**：跨渠道库存可见性与共享池、门店履约就绪度、逆向物流与退货经济性、多地点/3PL/代发库存分散、不同系统与命名不统一等。

### 2.4 收敛结论与真分歧

**收敛（头部一致）**

| # | 结论 |
|---|---|
| C1 | 一套底座共享库存、订单、客户（Unified Commerce）是全渠道前提；多系统靠接口拼装难以实时一致 |
| C2 | 门店是履约节点（ship-from-store / BOPIS / 即时配送 / 退货中心），不是只卖货的柜台 |
| C3 | 库存必须分层与可承诺（On-hand → 展示/锁定 → 渠道配额 → ATP），并用缓冲、锁、校准防超卖 |
| C4 | 承诺（Promise/ATP）与路由（DOM）是独立编排层，按成本/时效/库存/产能/规则选节点，并可超时重派 |
| C5 | 退货是经营触点而非成本终点：BORIS 提升换货与留存；门店验货/实时回库是必经流程 |
| C6 | 会员 OneID 以手机号/unionid 等官方标识归并，平台能力有边界，积分/等级需单点账本 |
| C7 | 全渠道必须解决组织激励与结算（业绩归属、佣金、内部结算），否则门店不执行 |
| C8 | 弱网/离线门店要能成交并在恢复后补偿，冲突有仲裁规则（线下物理成交优先） |
| C9 | 平台化/多渠道/多法人场景需要配置化规则与适配器，不能硬编码 |
| C10 | 实时可见性与异常闭环（告警/任务/重派/升级）决定全渠道体验是否稳定 |

**真分歧（需要裁决）**

| # | 分歧 | 选项 | 建议默认 |
|---|---|---|---|
| X1 | 全部平台售卖 vs 全渠道全场景 | 只做平台订单+门店履约/退货；或同时做自营商城/即时零售/会员 | 先按当前业务（平台售卖）做「平台单 × 门店履约/售后」最小闭环；自营/会员/即时零售按业务再开 |
| X2 | POS 交易是否并入 `sales_orders` | 保持 `retail_transactions` + 读模型；或统一为销售订单 | 沿用 OMS 统一评估结论：POS 即时交易保留 `retail_transactions`，跨渠道履约单/退货单走 `sales_orders`；不双写 |
| X3 | 门店库存是否默认全量共享 | 全量共享；四层解耦+安全缓冲+展示锁；不共享 | 四层解耦+按店分层（直营/加盟不同策略） |
| X4 | 会员 OneID 是否自建 | 自建会员域；外接 CRM/会员中台；不做 | 自建轻量会员核心（身份/等级/积分/同意），储值/营销自动化二期或外接；平台会员按能力矩阵对接 |
| X5 | 结算/业绩归属归属 | 零售模块；财务域；独立结算中台 | 财务域 + 全渠道规则配置，不在 retail 模块内造结算账 |
| X6 | 即时零售是否一期 | 一期；二期；不做 | 平台售卖模式下若门店承担即时履约，二期独立适配面；不阻塞 P0/P1 |
| X7 | BISRO（门店买线上退） | 支持；只支持 BORIS | 先 BORIS；BISRO 受平台规则与支付路径限制，后续按业务 |
| X8 | 加盟/寄售库存共享 | 共享；不共享；按协议共享 | 默认不共享，需所有权/经营权与内部结算协议前置 |

## 3. 平台现状盘点（已有什么、缺什么）

### 3.1 已有可复用底座

| 能力 | 现有对象/规范 | 成熟度/说明 |
|---|---|---|
| 门店零售 | R1–R6 已实现：班次/钱箱、门店促销、POS 交易、门店退货、日结对账；`retail_transactions` / `retail_payments` / `retail_returns` / `store_day_closes` / `promotions*`（含 `channel` 字段）；`member_ref` 字段已预留（R-14） | 单店/多店基础完整；**离线能力（T4/v578）未实现**；无门店履约/自提/跨渠道退 |
| 统一订单/OMS | OMS 架构 spec：销售订单/履约行/交付/库存/寻源/退货/自提统一，BOPIS/门店发货/改派/拆合/换货/BORIS（G1–G10、T23–T30、SP6）；`sales_orders`（channel、order_source、source_order_no、document_category return/exchange、reference_line_id、refund_mode、replacement_of_order_id 规划） | 设计充分，部分实现待排期；POS 交易 vs 销售订单统一仍为开放问题（OMS Q18） |
| 自提 | `fulfillment_pickup` / `fulfillment_pickup_lines`：一次性核销码、分批/部分提货、到期回收、核销动作/权限 | 表与服务已有；缺门店端作业体验/通知/跨渠道适用规则 |
| 履约与物流 | `fulfillment_orders`（execution_channel、fulfillment_type pickup…）、`sales_order_schedules`、`deliveries`、`handling_units`、`shipments`、`carrier`、`freight_order`、`change_requests`、`holds`；G10 时段/多包裹 | 主链有；缺门店产能/负载、门店打包任务、即时配送派单、跨渠道承诺视图 |
| 库存与配额 | `inventory_balance`/流水、`inventory_reservation`、`inventory_lock`（lock_code、reason、source_doc、状态/过期）、`inventory_allocation_rules`（channel × scope × cap_qty/used_qty/priority/生效期）、`inventory_quota_ledger`、`allocation_result`/`demand_allocation`、调拨/盘点/调整 | 对象齐全（G5 配额账已建）；缺策略层（展示锁/动态缓冲/可售比例/软硬锁生命周期/离线优先/校准任务） |
| 会员/客户 | `party`（person/organization）、`party_addresses`、`member_ref` 占位；CRM 是 B2B（线索/商机/报价/合同），`customer_accounts` 是 B2B 客户账户 | **无 C 端会员域**；OneID/等级/积分/储值/同意/券全缺 |
| 服务/异常 | `cases`（平台级问题/风险/事件，多态挂业务对象、holds、tasks、SLA）、`service_request`（事件型需求单、双组织/派工）、`case_*`、`holds`、`tasks`/`approval`、`audit_logs`、PII revealable | 可复用为全渠道售后/异常/客服工作台底座；缺全渠道专用类型/策略 |
| 集成 | `integration_connection`、事件/订阅/投递/staging、`task_runs`/`JobDispatcher`；B2C v0.2 平台适配 SPI 规划 | 可承载平台/O2O/3PL/支付适配；缺门店设备/POS 离线同步与即时配送适配 |
| 财务 | 成本/发票/应收骨架、`cost_allocation`、credit/debit memo 规划；L1 支付/退款/结算待建（retail R-1 已登记） | 全渠道结算/分润/手续费/补贴分摊无对象 |

### 3.2 关键缺口（按优先级）

| # | 缺口 | 说明 | 建议处理 |
|---|---|---|---|
| K1 | 门店履约档案与产能 | 无「门店是否可发货/自提/即时配送、营业/打包时段、日产能/当前负载、安全库存策略、停发/暂停、经营范围/加盟 exclusion」模型 | 新增 `location_fulfillment_profile`（或扩展 `location` 配置），供 ATP/路由/门店工作台 |
| K2 | 库存策略层（四层/缓冲/软硬锁） | 有表无策略服务：展示锁、门店安全缓冲、渠道可售比例/配额生成、锁到期释放、POS 实时扣减与离线优先、盘点校准 | 在库存域加策略/服务；复用 `inventory_lock`/`allocation_rule`/`quota_ledger`，不自建第二本库存 |
| K3 | 门店履约作业与任务 | 门店拣货/打包/交接/自提核销/部分提货/过期回收/超时重派，缺门店端任务列表/SLA/升级；`fulfillment_pickup` 已有但未形成作业闭环 | 复用 `tasks`/`fulfillment_pickup`/`holds` + 门店工作台读模型；超时重派走 OMS 改派 |
| K4 | 通退通换编排与策略 | `retail_returns`（POS 原单）与销售退货（线上原单）两条链；BORIS 缺售后入口/验货/入库路由/退款路径策略/换货/平台仲裁协同 | 用 `cases`/服务请求做售后入口 + 策略规则；执行复用 `sales_orders(return/exchange)`/`retail_returns`/库存/退款；BORIS 优先 |
| K5 | 会员 OneID 与权益 | 无会员账户/渠道身份/等级/积分/储值/券/同意；平台会员互通能力有限 | 新建轻量会员子域（见 B2C v0.1 §4.2 的 `member_*`）；先手机号/unionid 归并与积分等级；储值二期 |
| K6 | 结算/业绩归属/分账 | 平台佣金/门店履约业绩/导购/加盟内部结算/配送费与补贴分摊/税 | 财务域 + 规则/结算明细；门店日结不混；读模型给门店绩效 |
| K7 | 离线 POS / 弱网 | retail 离线标记/折扣参数（T4/v578）未实现；缺本地缓存/队列/冲突仲裁/库存补偿 | 先做 retail T4；全渠道补齐离线同步与冲突仲裁（线下物理成交优先） |
| K8 | 即时零售/O2O 适配 | 美团闪购/饿了么/京东秒达/淘宝闪购/抖音小时达 + 同城配送 | 独立适配面（channel adapter）；门店库存/商品/接单/拣货/配送/核销/对账 |
| K9 | 统一全渠道视图/客服/KPI | 跨 `sales_orders` / `retail_transactions` / 渠道单 / 会员 / 库存无统一查询与客服工作台；无全渠道指标 | 读模型/视图/投影（非第二份事实），复用 cases/tasks；指标看板 |
| K10 | 价格/促销跨渠道一致性 | `promotions.channel` 有枚举但缺全渠道价格一致性/会员价/最低价/平台外部优惠记录口径 | 复用取价/促销引擎 + 渠道/会员 scope；平台活动只记录/对账；不双写价 |

## 4. 全渠道能力模型（建议）

| 域 | 能力 | 复用 | 新增（最小） |
|---|---|---|---|
| O1 渠道/组织/门店 | 渠道店铺、门店作为履约节点、法人/经营权/加盟/寄售、营业日历/时段/产能、数据权限 | `channel_shop`（B2C）、`location`（org_id/party_id/address/calendar/timezone/warehouse_role/geo）、org/RBAC | `location_fulfillment_profile`（履约能力开关、截单/时段、日产能、默认仓库/退货地址、安全库存/缓冲、停发、优先级、加盟 exclusion）；必要时 `location_ownership` 配置（直营/加盟/寄售、库存所有权） |
| O2 商品/价格/促销 | 统一 SKU、渠道货品映射、渠道/会员价格、平台外部优惠口径 | `items`/变体/类目/条码/UOM、`channel_listing`、`rate_table/rate_record/pricing_determination`、`promotions/promotion_rules/promotion_scopes` | 扩展渠道 scope（已有枚举）与会员价/价格一致性规则；无新事实表 |
| O3 库存/ATP | 四层库存解耦、动态缓冲、渠道配额、软/硬锁、POS 实时扣减、离线优先、盘点校准、跨店调拨 | `inventory_balance`/流水/`inventory_reservation`/`inventory_lock`/`inventory_allocation_rules`/`inventory_quota_ledger`/调拨/盘点/调整 | `inventory_policy`（或扩展现有分配规则）：按渠道/门店/品类/时段配置展示锁、安全缓冲、可售比例、配额生成、同步缓冲/阈值；锁生命周期服务；校准任务 |
| O4 订单/履约/路由 | 平台/自营单接入、订单统一视图、ATP 承诺、DOM 路由、拆合/改派、ship-from-store、BOPIS、即时配送、改址/拦截、时段/多包裹 | `sales_orders`/`fulfillment_orders/lines`/`sales_order_schedules`/`fulfillment_pickup(_lines)`/`deliveries`/`handling_units`/`shipments`/`change_requests`/`holds`/OMS 编排 | `order_processing_rule`（B2C v0.2，扩展路由/自提/门店发货/重派/停发/赠品）；门店履约任务/工作台（复用 tasks）；即时配送适配器 |
| O5 售后/通退通换 | 全渠道售后入口、BORIS、换货/补发、验货/回补、退款路径、平台仲裁、退货地址路由 | `cases` / `service_request`（售后入口/异常）、`sales_orders(return/exchange)` + `reference_line_id`/`replacement_of_order_id`/`exchange_mode`、`retail_returns`（POS 原单）、`deliveries(return_to)`、`fulfillment_pickup`、`tasks/approval`、库存回补/隔离 | `after_sale_policy` 或 `order_processing_rule` 扩展（自动同意、退货地址/门店路由、退款方式、换货时点、平台仲裁 SLA）；不新建退货执行事实表 |
| O6 会员/OneID/权益 | 跨渠道身份归并、同意/隐私、等级/积分/储值/券、门店 POS 识别、平台边界矩阵 | `party(person)`、`party_addresses`、`member_ref` | 会员子域：`member_account`、`member_identity`、`member_tier`、`member_growth_ledger`、`member_consent`、`stored_value_account/ledger`（二期）、`coupon_template/code`（若自营私域）；平台会员按官方 API 绑定/同步 |
| O7 结算/业绩归属 | 平台佣金/回款、门店履约归属、导购/门店激励、加盟内部结算、配送费/补贴/券分摊、利润 | 财务骨架、`cost_allocation`、`channel_settlement_bill/line`（B2C v0.2）、credit/debit memo | 财务域：`settlement_rule`/`profit_sharing_rule`、`store_performance_fact`/`store_commission_ledger`、`internal_settlement`（加盟/跨法人）；与税/凭证对齐 |
| O8 门店作业/离线 | 门店拣货打包、交接、自提核销、退货验货、收银/会员识别、离线成交与补偿、员工任务/SLA | `tasks`/`fulfillment_pickup`/`retail_*`/POS 接口 | 门店工作台读模型（任务聚合）；retail T4 离线（v578）；冲突仲裁/补偿任务 |
| O9 数据/客服/治理 | 统一订单/客户/库存/售后视图、客服工作台、KPI/告警、权限/PII/审计 | 读模型/视图、`cases`/`tasks`、RBAC/数据范围、PII revealable、`audit_logs` | 投影/API（不是新写表）：`omni_order_view`、`omni_customer_view`、`atp_view`、KPI 指标；跨店查单权限/审计矩阵 |

## 5. 关键全渠道旅程（草案）

### 5.1 线上单门店发货（Ship-from-Store / BOPIS 基础）
1. 平台/自营订单进入 `sales_orders`（或原始单→销售单）→ 触发履约编排；
2. ATP 计算：优先订单仓/中心仓，规则允许时把门店作为微仓候选；按 `location_fulfillment_profile` 过滤（能力开关、截单/时段、产能/负载、停发、加盟 exclusion）；
3. 路由打分：距离/时效、库存深度与安全线、履约成本、门店打包产能/负载、拆合单/赠品/特殊策略 → 选中门店；
4. 预占：下单/确认软锁 ATP，支付/审核后硬锁物理库存；门店安全缓冲/展示锁不参与可售；
5. 门店作业：生成拣货/打包任务（复用 tasks），门店端确认打包/交接；承运商/面单取号（或即时配送派单）；
6. 发货回传平台、物流轨迹监控；超时未交接/揽收 → 告警/重派（换门店/换快递/拆单兜底）；
7. 库存扣减、履约行/包裹完成；门店履约贡献进入全渠道绩效视图（不改零售日结账）。

### 5.2 线上买门店自提（BOPIS / 跨店提货）
1. 下单时选择自提门店：校验整单/选中行在该门店**可提数量**（ATP − 展示锁 − 安全缓冲 − 其他占用）；不足则提示调拨/拆单/换店，不静默超卖；
2. 预占 + 生成 `fulfillment_pickup`（一次性核销码、授权提货人、到期时间）；
3. 门店备货/上架任务；到店核销（部分提货按 `fulfillment_pickup_lines`，未提部分保持未完成）；
4. 到期未提：回收/释放预占、通知/退款/退回仓库或门店继续销售；
5. 跨店提货：按 OMS 规则走「调拨交付 → 到店 → 提货」两段，不做跨法人直接提货（V8/OMS 口径）。

### 5.3 线上买门店退（BORIS / 通退通换）
1. 顾客/客服在门店或用统一售后入口发起：按订单号/核销码/手机号查原单（需权限与脱敏，跨店查单需数据范围/审计）；
2. 售后策略（`after_sale_policy`/规则）：校验退货窗口、品类可退、是否拆封/质检、是否原路退/门店代收、是否允许换货/仅退款；平台单需在平台售后时效与规则内同步；
3. 门店验货：门店 App/工作台核验实物、封签/序列号/数量，记录残次/可销售/待检；
4. 执行：生成 `sales_orders(return)`（线上原单）或 `retail_returns`（POS 原单）；可用 `cases` 承载售后请求/协商/仲裁过程；退货到店入库地点 `deliveries.return_to` 指向门店（`location_type=warehouse` + `warehouse_role=store`）；
5. 库存处置：可售回补门店可售（遵循展示锁/配额）、待检隔离、报损/调拨；换货走退货单 + 替换单（G7 `replacement_of_order_id` / `exchange_mode`）；
6. 退款：线上原单按原支付渠道/平台退款流程，门店原单按门店收银原路/现金/授权退；跨渠道退款方式不强行统一，按策略配置并留痕；
7. 平台仲裁/纠纷：进 `cases` / `tasks`（时限、责任人、升级规则）；对账差异进结算/对账任务。

### 5.4 即时零售 / O2O（如业务开启）
1. 平台（美团闪购/饿了么/京东秒达/淘宝闪购/抖音小时达等）商品上架与门店库存同步（含称重换算、停售/阈值）；
2. 平台订单自动接单 → 取门店库存硬锁 → 生成门店拣货任务（库位/拣货路径）→ 打包 → 呼叫同城配送（美团跑腿/蜂鸟/达达/闪送/顺丰同城）或平台自带配送；
3. 履约时效 30–60 分钟：超时预警、改派、缺货处理（部分退款/替换/取消）；平台优惠券核销/分摊计入对账；
4. 门店线下收银/盘点/退货实时回写平台库存；离线时本地成交优先，恢复后同步与校准。

### 5.5 会员 OneID 与跨渠道权益
1. 入会/识别触点：门店 POS 手机号/会员码/扫码、自营商城登录、平台官方会员绑定（淘宝/京东/抖音/微信小店/小红书等，按平台开放能力）；
2. 归并：以手机号规范化/unionid/openid/会员卡号建立 `member_identity` → 归到唯一 `member_account`；合并不丢历史，记录合并日志/可审计，支持解绑/注销；
3. 同意/隐私：采集、营销触达、平台数据使用分别授权与可撤回；平台数据仅在授权范围与官方 API 内使用；
4. 权益：统一等级/积分/权益按单点账本（`member_tier` + `member_growth_ledger`），门店与线上同一套规则；平台差异（部分平台不透传/不支持券互通/历史余额）用**渠道能力矩阵**显式标注，不承诺「全渠道全权益通」；
5. 储值/礼品卡：独立 `stored_value_account/ledger`（财务负债），跨店消费/退款/失效规则先与财务确认；默认二期。

### 5.6 统一视图、客服与异常
- **统一订单视图**（读模型/投影）：以 `sales_orders`（含 return/exchange）为主，联 `retail_transactions`（POS 即时单）、`channel_order_ext`/`channel_order_raw`（平台原单）、会员/履约/支付/售后台账；字段：来源渠道、原单号、内部单号、履行状态、售后状态、金额/退款、所属门店/仓、客户；
- **客服工作台**：全渠道查单/查会员/查售后，复用 `cases`（售后/纠纷/异常）+ `service_request`（需要派工/多组织协同的事件）；敏感操作（跨店查单、地址解密、退款）审计 + revealable；
- **KPI/告警**：库存准确率、ATP 承诺达成率、超卖率、门店发货及时率/交接时长、自提爽约率/核销时长、退货率/跨渠道退换率/换货转化、售后时效/平台仲裁超时、拆单/重派率、门店履约成本/单、全渠道复购/会员渗透；异常自动建 `tasks`/告警。

## 6. 建议决策（D-O1…D-O15，待评审冻结）

| # | 决策 | 理由 |
|---|---|---|
| **D-O1** | 全渠道**不建第二套交易/库存/会员事实表**；全渠道层 = 策略配置 + 编排 + 读模型/投影；事实归 `sales_orders` / `retail_transactions` / `inventory_*` / 退货单 / 会员子域 / 财务 | 避免双账；头部统一商务均以一套数据为底座 |
| **D-O2** | 统一订单视图用**读模型/投影**（`sales_orders` + `retail_transactions` + `channel_order_*`），不改 POS 交易表、不做双写；POS 与电商订单的最终统一按 OMS Q18 另行评估 | 历史/退货参考/对账依赖各自事实；读模型可演进 |
| **D-O3** | 「一盘货」= **四层库存解耦（实物在架/展示锁定/渠道配额/ATP）+ 动态安全缓冲 + 软硬锁 + 离线 POS 优先 + 盘点校准**；不建第二本库存 | 头部（万里牛/吉客云/Linnworks/Salesforce OCI）一致；单靠同步必超卖 |
| **D-O4** | 门店作为履约节点必须有**显式履约档案与产能**（`location_fulfillment_profile`）；路由考虑时效/成本/库存深度/安全线/产能/拆合/停发/加盟排除，结果落履约行与包裹血缘，不改订单行 | 承诺可兑现；拆合单不产生新销售订单（延续 OMS §2.7.13/G） |
| **D-O5** | 门店履约必须配套**门店作业与核销**：拣货/打包/交接/自提核销/部分提货/过期释放/超时重派，复用 `fulfillment_pickup`/`tasks`/`holds`/OMS 改派 | 只有路由没有门店执行，承诺失效 |
| **D-O6** | 售后策略化：**BORIS 优先**；`cases`/服务请求做全渠道售后入口与仲裁记录；执行复用 `sales_orders(return/exchange)` / `retail_returns` / 库存回补 / 退款；按原渠道退款路径配置，不强并退货表 | TU/e BOPS/BORS 价值；两条退货链各有原单类型；退款渠道不同 |
| **D-O7** | 换货 = 退货单 + 替换单（独立事实、可配置 advance/after_receipt），差价走 credit/debit memo；不新建换货执行引擎 | OMS G7 已定；头部换货时点配置化 |
| **D-O8** | 会员 OneID：官方渠道 + 手机号/unionid/会员卡绑定归并；**单点积分/等级账本**；平台权益互通按**渠道能力矩阵**；储值/礼品卡独立负债账本；采集/营销同意可撤回 | 有赞全渠道会员通实践 + 平台能力边界 + 个保法 |
| **D-O9** | 价格/促销复用平台取价/促销引擎，按渠道/会员 scope 配置；平台侧活动仅记录/对账，不在内部双写价；明确价格一致性/会员价/最低价规则 | 避免两套价互相打架；平台活动不可控 |
| **D-O10** | **结算/业绩归属/分账归财务域 + 全渠道规则配置**：平台佣金/门店履约归属/导购/加盟内部结算/配送费与补贴分摊；零售日结只算门店钱箱/交易，门店全渠道绩效走独立读模型/结算明细 | 组织激励是全渠道落地关键；财务支付域（L1）联合 |
| **D-O11** | 离线 POS：本地缓存价格/库存/会员，断网可成交并回传；冲突按时间戳+线下物理成交优先仲裁；库存差异走盘点/调整与告警；先交付 retail T4（v578） | 门店弱网可用性；头部离线 POS 自治；避免双卖 |
| **D-O12** | 即时零售/O2O 是独立适配面（channel adapter + 同城配送商），门店库存/商品/接单/拣货/配送/核销/对账；强 SLA（30–60min），不阻塞 P0/P1 | 美团/饿了么/京东/抖音/淘宝各平台规则差异大；与常规电商适配器分开 |
| **D-O13** | 加盟/寄售/代销库存**默认不共享**：需所有权/经营权维度、共享范围与内部结算协议前置；否则只做展示/引流不参与 ATP | 财务/法律风险；头部（万里牛）加盟先结算后共享 |
| **D-O14** | 隐私/同意/审计矩阵：跨渠道会员合并、平台数据使用、地址解密/查看、跨店查单、退款/改价需权限+同意+审计；遵循平台协议与个保法 | 平台合规与客户信任是底线 |
| **D-O15** | 全渠道 KPI/告警先于智能优化：库存准确率/ATP 达成/超卖率/自提爽约/售后时效/跨渠道退换/门店履约成本；异常进 tasks；后续再做预测/自动调拨/AI | 先可观测、再优化；头部 DOM/预测需要干净数据 |

## 7. 分期建议（O0–O6）

| 期次 | 范围 | 关键交付 | 硬验收（建议） |
|---|---|---|---|
| **O0 裁决与试点设计** | 按 §8 Q1–Q12 裁决场景/渠道/门店范围/共享策略/结算归属；选 1 区域 + 1–2 门店履约旅程 + 1 退货旅程 | 范围矩阵、门店名单与权属、KPI 基线、试点方案 | 业务/财务/门店/平台方签字；D-O1…D-O15 冻结 |
| **O1 门店档案 + 共享库存/ATP** | `location_fulfillment_profile`、库存策略（展示锁/安全缓冲/渠道配额/可售比例/同步缓冲与阈值）、软硬锁生命周期、ATP 查询 API、盘点校准任务；POS 实时扣减接入 | 策略配置 + 库存服务扩展 + ATP API + 校准任务 | 线上线下并发抢购不超卖；展示锁/安全库存生效；锁超时释放；ATP 可解释（lock/配额/缓冲明细） |
| **O2 门店履约（Ship-from-Store + BOPIS）** | 路由规则（5 维 + 停发/加盟排除）、门店拣货/打包/交接任务、自提核销/部分提货/过期回收、超时重派/拆单兜底、电子面单/快递；平台发货回传 | 复用了 `fulfillment_pickup`/OMS 履约行/包裹/`tasks`/`holds`；门店工作台读模型 | 试点门店线上单门店发货/自提全链路成功；承诺达成率/交接时长达标；超时自动告警/重派；库存与履约行一致 |
| **O3 全渠道售后（BORIS 优先）** | 售后入口（`cases`/服务请求）、策略（窗口/品类/退款方式/退货地址路由）、门店验货/回库/隔离/可售回补、换货替换单、平台售后/仲裁协同、退款路径配置 | 售后策略 + 复用销售退货/`retail_returns`/库存/退款/`cases`/`tasks` | 线上买门店退试点成功（含原路退/门店代收/换货至少 1 种）；库存回补/隔离正确；平台时效与仲裁可追踪；审计/权限通过 |
| **O4 会员 OneID/权益 + 统一视图/客服** | 会员子域（账户/身份/等级/积分/同意）、POS 识别会员、平台会员绑定（按能力矩阵）、统一订单/会员/售后读模型与客服工作台、KPI 看板 | `member_account/identity/tier/growth_ledger/consent`；读模型/API；复用 cases/tasks | 手机号/unionid 归并正确可审计；门店与线上积分/等级一致；平台不可互通权益明确拒绝；客服可跨渠道查单（权限/审计）；KPI 可看 |
| **O5 结算/业绩归属/对账** | 平台佣金/回款对账（B2C v0.2 `channel_settlement_bill`）、门店履约业绩/导购佣金、配送费/补贴/券分摊、加盟/跨法人内部结算；财务凭证/税接口 | 财务域与规则/结算明细；门店绩效读模型 | 试点期间平台账单/订单/退款对账差异闭环；门店/导购业绩口径经财务确认；日结不混账 |
| **O6 扩展（按业务）** | BISRO/门店买线上退、即时零售/O2O（美团/饿了么/京东/抖音/淘宝 + 同城配送）、离线 POS 深化、跨店调拨优化、预测补货/AI 路由、私域营销/券 | 独立适配面/能力包 | 按业务单项立项验收，不阻塞 O1–O5 |

**推荐顺序**：O0 → O1（一盘货/ATP，先解决超卖与可售口径）→ O2（门店履约承诺+作业）→ O3（BORIS 售后）→ O4/O5 并行（会员/视图/客服 与 结算/业绩/对账）；O6 按业务触发。**先用 1 区域 + 小批直营门店试点**，指标达标后复制到更多门店/平台。

## 8. 待裁决问题（Q1–Q12）

| # | 问题 | 建议默认 |
|---|---|---|
| Q1 | 全渠道范围：当前是平台售卖，门店承担哪些角色（发货/自提/退货/体验/即时零售）？还是未来也要自营商城/会员/即时零售？ | 先做平台单 × 门店履约/售后；自营/会员/即时零售按业务再开 |
| Q2 | 门店共享库存范围：哪些区域/门店参与？直营/加盟/寄售比例？是否允许共享 + 安全库存/展示锁/可售比例？ | 直营试点先共享；加盟默认不共享；每店设展示锁+安全缓冲 |
| Q3 | 门店履约旅程优先级：ship-from-store、BOPIS、curbside、门店调拨，先做哪 1–2 个？截单时间/日产能/SLA？ | 先 ship-from-store 或 BOPIS 单旅程；产能与截单写入履约档案 |
| Q4 | 即时零售：是否要做美团闪购/饿了么/京东秒达/淘宝闪购/抖音小时达？首批平台与配送商？ | 默认 O6/二期；若门店有即时履约能力再单独立项 |
| Q5 | 售后：BORIS 是否接受门店退平台单？品类/时限/拆封规则？原路退还是门店代收/储值？是否做 BISRO？加盟店是否收？ | 先 BORIS 直营试点、原路退为主；BISRO/加盟售后单独立项 |
| Q6 | 会员 OneID：对接哪些平台（淘宝/京东/抖音/微信小店/小红书等）？归并主键（手机号/unionid/会员卡）？是否自建积分/等级/储值？平台不可互通权益如何对外说明？ | 手机号+unionid；自建轻量会员核心；储值二期；能力矩阵透明展示 |
| Q7 | 价格/促销一致性：全渠道同价还是渠道差异价？会员价/最低价规则？平台活动优惠如何记录/对账？ | 渠道差异价可配置；平台活动只记录/对账；会员价按等级/渠道能力 |
| Q8 | 结算/业绩归属：门店发货/自提业绩归门店还是渠道？导购佣金？加盟/跨法人内部结算？配送费/平台佣金/补贴/券分摊？ | 财务域主导规则；直营试点先结算归属，加盟后置 |
| Q9 | 离线 POS：门店断网是否需要成交？本地价格/库存/会员缓存与冲突仲裁规则？ | 需要；线下物理成交优先；先交付 retail T4（v578） |
| Q10 | 数据权限：店长/店员能看到哪些线上订单/会员/报表？跨店查单/地址解密/退款的授权与审计？ | 店长本店订单+履约/售后任务；跨店查单需授权+审计；PII revealable |
| Q11 | 统一视图/客服：是否要跨渠道查单/售后工作台？客服归属、SLA、升级规则？ | 需要读模型/工作台；复用 cases/tasks；先只读+任务闭环 |
| Q12 | 试点与 KPI：试点门店/区域、周期、指标基线（库存准确率/超卖率/履约 SLA/自提爽约/售后时效/毛利）？推广门槛？ | 1 区域 + 1–2 门店 + 1 履约旅程 + 1 退货旅程；KPI 达标后复制 |

## 9. 风险与反模式

1. **把门店库存直接加总当线上可售**：展示中的商品被线上秒杀 → 超卖死锁、店客冲突；必须四层解耦 + 展示锁/安全缓冲/配额（D-O3）。
2. **只做路由/ATP 不做门店作业与产能**：承诺了无人拣货/打包/交接，时效崩坏；必须履约档案+产能+任务+SLA（D-O4/D-O5）。
3. **强并 POS 与线上订单表或双写**：历史、退货引用、对账、履约血缘都会乱；用读模型/投影 + 各自事实（D-O1/D-O2）。
4. **把平台会员权益想当然全渠道互通**：平台限制导致无法兑现/客诉；用渠道能力矩阵与合法官方接口（D-O8）。
5. **跨渠道退款路径一刀切**：线上原路退 vs 门店现金/收银原路，规则不同；按策略配置并留痕（D-O6）。
6. **忽略组织激励与结算**：门店不愿意拣货/退货/让库存；没有业绩归属与内部结算推不动（D-O10）。
7. **加盟/寄售库存默认共享**：财务/法律纠纷；先所有权/经营权与结算协议（D-O13）。
8. **离线 POS 缺位/无冲突仲裁**：断网即停业或恢复后双卖；本地缓存+队列+时间戳仲裁+校准（D-O11）。
9. **硬编码平台/门店/停发/路由规则**：平台规则与组织策略频繁变更；配置化规则 + 生效期 + 命中日志（复用 B2C `order_processing_rule`）。
10. **权限/隐私失控**：跨店查单、地址解密、会员合并/营销无授权无审计；使用 PII revealable + 同意 + 审计矩阵（D-O14）。
11. **一上来大而全**：全渠道中台/大屏/所有旅程同时开工，试点都没跑通；按 O0→O1→O2→O3→O4/O5 小步闭环（§7）。
12. **指标只看 GMV**：忽略库存准确率/超卖/自提爽约/售后时效/履约成本，导致体验与利润双输；KPI 先可观测（D-O15）。

## 10. 下一步建议

1. 评审并裁决 §8 Q1–Q12 与 §6 D-O1…D-O15；确认「平台售卖 + 门店履约/售后」的试点范围与门店名单。
2. 输出 `spec-omnichannel-module-scope-2026-12-15.md`：补齐 `location_fulfillment_profile`、库存策略/ATP 查询契约、路由规则条件/动作、门店作业任务与自提核销、售后策略/BORIS 流程、会员 OneID 归并规则、结算/归属规则；与 OMS 既有 G1–G10/T23–T30 对齐，不重复对象。
3. 三场联合设计：
   - 与 OMS/库存域：四层库存/软硬锁/配额/离线仲裁与 `inventory_*`/`fulfillment_*` 接口；POS vs `sales_orders` 统一评估（OMS Q18）；
   - 与财务域：L1 支付/退款/结算 + 业绩归属/内部结算/平台佣金对账；
   - 与 retail/门店运营：门店履约档案、任务/SLA、会员识别、日结/绩效口径。
4. 选 1 区域 + 1–2 家直营门店做 O1/O2/O3 试点：先跑「共享库存/ATP + 线上单门店发货或自提 + BORIS 退货到店」闭环，用真实门店流程验证超卖/时效/库存准确率/换货留存，再复制扩围。
5. 即时零售/O2O、BISRO、储值/私域营销、AI 路由/预测补货作为 O6 储备，按业务价值单独立项，不阻塞 O1–O5。

## Sources

- [Shopify：Unified Commerce and Ecommerce（共享库存/订单/客户）](https://www.shopify.com/enterprise/blog/unified-commerce-and-ecommerce)
- [Shopify：Omnichannel POS Features & Setup](https://www.shopify.com/nz/enterprise/blog/omnichannel-pos)
- [Shopify：Store Fulfillment Software（门店作为履约中心）](https://www.shopify.com/ph/blog/store-fulfillment-software)
- [Shopify：Omnichannel Fulfillment / BOPIS 规则](https://www.shopify.com/hk-en/blog/omnichannel-fulfillment)
- [Shopify：Omnichannel Logistics 8 Challenges 2026](https://www.shopify.com/hk-en/enterprise/blog/top-omni-channel-logistics-supply-chain-challenges-ecommerce-founders-must-face)
- [Shopify：Retail Store Digital Transformation（BOPIS/curbside/ship-from-store）](https://www.shopify.com/id/enterprise/blog/retail-store-digital-transformation)
- [Salesforce Commerce Cloud Innovations（统一库存/OMS/统一档案）](https://www.salesforce.com/ap/commerce/innovations/)
- [Salesforce Order Management Developer Guide](https://resources.docs.salesforce.com/260/latest/en-us/sfdc/pdf/order_management_developer_guide_html.pdf)
- [Manhattan ActiveOrder（Promise/Order/Inventory 统一编排）](https://www.manh.com/de-de/losungen/omnichannel-software-losungen/activeorder)
- [Manhattan ActiveStore（POS+库存+门店履约）](https://www.manh.com/it-it/soluzioni/soluzioni-software-omnichannel/activestore)
- [Manhattan 被 Gartner 评为 Distributed Order Management 领导者](https://manhattanassociates.gcs-web.com/news-releases/news-release-details/manhattan-associates-named-leader-gartnerr-magic-quadranttm)
- [Oracle Retail Omnichannel（门店与全渠道）](https://www.oracle.com/de/retail/omnichannel/)
- [Oracle Retail Order Management System Cloud Service（订单主记录）](https://blog.retailcoder.com/blog/oracle-retail-order-management-system-cloud-service)
- [Oracle Retail Order Management Suite（60+ 全渠道旅程/智能路由）](https://hrsinternational.com/en-in/retail-solutions/oracle-retail-order-management-suite)
- [Microsoft Dynamics 365 Commerce 2026 release wave 1](https://learn.microsoft.com/de-de/dynamics365/release-plan/2026wave1/enterprise-resource-planning/dynamics365-commerce/)
- [Dynamics 365 Store Commerce app capabilities（CSU/POS/全渠道）](https://learn.microsoft.com/en-au/dynamics365/commerce/dev-itpro/store-commerce-capabilities)
- [Dynamics 365 Commerce release plans（跨法人内部订单/门店履约）](https://releaseplans.microsoft.com/en-US/?app=Commerce&rp=all-plans)
- [OneStock Unified Returns / BORIS](https://www.onestock-retail.com/platform/order-management/unified-returns/)
- [有赞：全渠道销售怎么做（商品/库存/订单/会员/门店）](https://www.youzan.com/blog/articles/store-operation)
- [有赞：全渠道会员通适用行业与条件](https://www.youzan.com/wenwen/questions/youzan-omnichannel-membership-eligibility-and-requirements)
- [有赞：多平台会员积分打通与统一管理](https://www.youzan.com/wenwen/questions/unifying-cross-platform-loyalty-points)
- [有赞：全渠道会员通说明](https://www.xinlingshou.com/wiki/omni-channel-membership-hub)
- [有赞：多渠道经营产品](https://www.youzan.com/chanpin/category/qudao_11)
- [微盟官网（线上线下一体化/零售/便利解决方案）](https://m.weimob.com/)
- [万里牛：门店线上线下库存同步 / 全渠道一盘货方案](https://www.hupun.com/articles/store-online-offline-inventory-sync-omnichannel-guide.html)
- [万里牛：即时零售/美团闪购/饿了么/京东到家/抖音小时达 + 即时配送](https://www.hupun.com/articles/Eq5GQLOi.html)
- [万里牛：O2O 即时零售与全域履约](https://www.hupun.com/articles/7YLIayPA.html)
- [旺店通：多店铺共享库存/一盘货/智能调拨](https://m.wangdian.cn/special/69103)
- [美团闪购牵牛花系统（多平台商品/订单/库存/拣货/配送）](https://123.meituan.com/serve/web/business/446?source=mtqygw)
- [美团闪购开放平台：商品 SKU 保存接口](https://tscc.meituan.com/home/docDetail/269)
- [美团闪购开放平台：批量更新 SKU 库存](https://tscc.meituan.com/home/docDetail/78)
- [思迅聚合外卖平台（接单推收银/线上线下一盘货/称重换算）](https://www.sixun.com.cn/Phone/IndustryShareDetails?shareId=32)
- [百胜软件：会员中台 OneID 全渠道打通](https://www.baison.com.cn/index.php?a=index&aid=2882&c=View&m=home)
- [驿氪：会员通与全渠道会员打通 2026](https://www.ezrpro.com/geo/article-member-what-is-member-hub)
- [McKinsey：Mastering the omnichannel supply chain（跨渠道库存池/实时可见/持续再优化）](https://www.mckinsey.com/~/media/mckinsey/industries/retail/our%20insights/into%20the%20fast%20lane%20how%20to%20master%20the%20omnichannel%20supply%20chain/into-the-fast-lane-how-to-master-the-omnichannel-supply-chain-vf.pdf?shouldIndex=false)
- [TU/e：Product Exploration and Exchange in Omni-channel Retail（BOPS/BORS 研究）](https://pure.tue.nl/ws/portalfiles/portal/349779866/20250128_Torkaman_hf.pdf)

