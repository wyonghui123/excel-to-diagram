# 全渠道 × B2C 电商头部产品补充研究（规格缺口复盘）

> 状态：**草案 v0.1（2026-12-15，研究稿，未冻结）**。在 [research-omnichannel-retail-2026-12-15.md](research-omnichannel-retail-2026-12-15.md) 与 [research-b2c-ecommerce-module-2026-12-15.md](research-b2c-ecommerce-module-2026-12-15.md)（v0.2 §11 平台售卖模式）基础上，对照两份已细化 spec（v0.2 对齐版）做一次「头部能力 → 规格覆盖」缺口复盘，识别遗漏项并回写补充。
> 上游：两份 spec（`spec-omnichannel-module-scope-2026-12-15.md` v0.2、`spec-b2c-ecommerce-module-scope-2026-12-15.md` v0.2）、OMS 统一架构 v39（G1–G10 / T23–T30）、零售 R1–R6、集成模块、PII 权限适配。
> 方法：桌面研究复盘（头部产品能力清单来自前两轮研究及其 Sources，本轮不重复抓取网页）；按「已有覆盖 / 真缺口 / 优先级 / 回写位置」逐项核对，不重复已落地对象。

## 0. 结论先行

1. **两份 spec 的主干已覆盖头部 80%+ 核心**：统一订单/库存/履约/退货事实、规则引擎、ATP/四层库存、门店履约/自提、BORIS/通退通换、平台接入分层（raw vs 销售单）、状态映射、面单/发货回传、平台售后镜像、平台账单对账、会员 OneID（可选）、权限/PII/审计。
2. **本轮识别 12 个值得补的缺口**（多为「流程/字段/接口」级，不需要新建第二套事实表）：
   - 承诺/部分履约/短拣替代（Manhattan ActiveOrder Promise、万里牛/快麦）；
   - BOPIS 时段/路边自提/附近门店可提查询（Shopify BOPIS/curbside、`delivery_slot` 已有未用）；
   - RMA/退货码、退货物流、上门取件、平台售后举证材料（OneStock、抖店售后）；
   - 门店短拣/缺货上报→替代/重派/部分履约；
   - 承运商服务/时效/覆盖复用（`carrier_capability` 已有，缺在路由/优选里显式引用）；
   - 揽收超时/虚假发货风险监控（微信 48h 发货、平台虚假发货罚则）；
   - 平台发票上传/状态回传（淘宝/京东/抖音发票上传，发票域协同）；
   - 平台隐私号/地址密文续期（拼多多/抖店/淘宝隐私号有时效）；
   - 客服操作能力矩阵（Oracle OROMS 客服改单、D365 clienteling，非只读工作台）；
   - 会员归属门店/招募门店与权益规则版本（导购/clienteling、业绩归属）；
   - 预售订单（定金/尾款/预售发货窗口、预售拆单；OMS G4、旺店通预售拆分）；
   - 平台/黑名单与异常买家拦截、卖家改价（低优先，规则条件/后续扩展）。
3. **本轮已回写**：高/中优先项（前 11 项）已补入两份 spec（v0.3），全部复用既有对象（`delivery_slot`、`carrier_capability`、`cases`/`task`、`sales_order_schedules`、发票域），**不新增表**；规格表数仍为全渠道 11 张 + B2C 9 张。
4. **仍保持范围外**：平台电商前端/购物车/支付网关/平台会员券、平台客服 IM/评价同步、跨境多币种/海外仓、B2B 分销/一件代发深度（P3/O6 另立）。

## 1. 头部能力 → 规格覆盖核对

| # | 能力 | 头部做法（代表） | v0.2 spec 现状 | 判定 | 回写（v0.3） |
|---|---|---|---|---|---|
| G1 | 履约承诺（Promise）与重算 | Manhattan ActiveOrder/Promise 统一承诺，超时前自动重派；Oracle 承诺日期/改派 | 有路由承诺日期、超时重派；缺「ATP/产能/停发变化→承诺重算 + 部分履约/拆单/缺货策略」 | **补** | 全渠道 §4.10、O2-T4 |
| G2 | BOPIS 时段 / curbside / 附近门店查询 | Shopify BOPIS/curbside/local delivery；`delivery_slot` 已有 capacity/reserved_qty/cutoff_at | 有行级可提/部分提货/到期回收；缺时段预约、附近门店可提查询与路边自提签到 | **补** | 全渠道 §3.3、§6.1、O2-T3 |
| G3 | RMA/退货码/逆向物流/平台举证 | OneStock BORIS 验货/实时回库；抖店售后举证/退货物流；聚水潭售后工单 | 有退货单/验货/换货；缺 RMA 码、上门取件/寄回物流单号、平台举证材料引用 | **补** | 全渠道 §3.4；B2C §2.8 字段 + SPI |
| G4 | 门店短拣/缺货上报/替代 | 万里牛/快麦/旺店通：缺货拆单、改派、替代、部分退款 | 有超时重派/拆单；缺门店短拣上报→替代/重派/部分履约/取消的显式流程 | **补** | 全渠道 §4.10、task_kind |
| G5 | 承运商服务/时效/费率/覆盖 | 万里牛快递优选、快麦物流调度、Linnworks 70+ 承运商；`carrier_capability` 已有 service_level/capability | 路由 5 维有成本/时效分，但无承运商能力数据引用；B2C 优选只提权重 | **补（复用）** | 全渠道 §2.6/§4.3、B2C §3.4；复用 `carrier_capability` + route params，不建新表 |
| G6 | 揽收超时/虚假发货/时效合规 | 微信小程序发货信息管理/48h；平台虚假发货监控（旺店通/聚水潭物流预警） | 有 `ship_deadline_at` 预警与回传；缺「已取号未揽收/轨迹未更新」风险任务与考核 | **补** | B2C §4.3 C6、task_kind/§6.3；全渠道发运引用 |
| G7 | 平台发票上传/回传 | 淘宝/京东/抖音发票上传；发票域 | 仅 `invoice_info` 快照/状态引用；缺开票后上传平台与状态回写流程 | **补** | B2C SPI/§6.1/§4.3；发票域协同，不建发票表 |
| G8 | 平台隐私号/密文续期 | 拼多多/抖店/淘宝隐私号有时效；打单/配送需有效隐私号 | 有地址解密与审计；缺隐私号到期提醒/续期能力 | **补** | B2C SPI `refresh_privacy_number`、§5.3、task_kind |
| G9 | 客服操作能力（非只读） | Oracle OROMS 客服改单/改址/多支付；D365 clienteling | 客服工作台定位「只读 + 任务闭环」；缺可执行动作清单与阈值/审批 | **补** | 全渠道 §5.2 操作矩阵 + 审计 |
| G10 | 会员归属门店/规则版本 | 有赞导购/会员归属、D365 clienteling；业绩归属需门店 | 会员有 register_shop_id；缺归属/服务门店与规则版本留痕（等级/积分规则快照已在 calc_basis，需明确） | **补（轻）** | 全渠道 §2.5.1 `home_location_id`、§4.7 |
| G11 | 预售（定金/尾款/预售拆分） | OMS G4 定金/开票计划；旺店通预售现货拆分；Shopify pre-order | 有 fixed_virtual 与拆单，但无预售标记/预售发货日/尾款/预售拆单条件 | **补（轻）** | B2C `channel_order_ext.is_pre_sale/pre_sale_ship_at`、§2.11 条件/§3.2 预售挂起释放 |
| G12 | 黑名单/异常买家拦截、卖家改价 | 旺店通/万里牛异常拦截、改价 | 审单规则可扩展；黑名单/改价无显式配置 | **范围外/可选** | 列入 P3 规则扩展（`condition` 预留 `buyer_risk_tag`，不改表） |

## 2. 已覆盖确认（不需要重复造）

- 统一事实与幂等：`sales_orders` 唯一订单头、raw staging 分层、`(tenant_id, order_source, source_order_no)` 幂等（D-E13）。
- 规则引擎：`order_processing_rule`/`rule_hit_log` 单一登记处、DSL 白名单、fail-closed、可解释日志（全渠道 §2.4/§4.6）。
- 库存防超卖：四层库存/ATP 公式、listing 覆盖参数、配额 G5、预留 TTL、阈值下架、虚拟库存审批（全渠道 §4.1–4.2；B2C §3.3）。
- 拆合单/包裹血缘：履约行/包裹层（D-E18）；换货=退货+替换单（G7）。
- 售后执行：BORIS 优先、两条退货链不混、退款路径策略化、平台镜像不反写执行事实（D-O6/D-E19）。
- 平台接入：授权/验签/地址解密/面单/发货回传/账单匹配差异任务（B2C §4/§6）。
- 治理：权限/数据范围/PII revealable/审计矩阵，原始报文留存策略（§5）。

## 3. 本轮回写明细（v0.3）

| 规格 | 补充内容 |
|---|---|
| 全渠道 spec | §4.10 承诺重算/部分履约/短拣替代流程；§3.3 BOPIS 时段/curbside/附近门店查询（复用 `delivery_slot`）；§3.4 RMA/退货物流/取件与逆向回收；§2.6 复用 `carrier_capability` + `delivery_slot`；§2.4.3 `redispatch` 补 `re_allocate`/`substitute_item`；§5.2 客服操作能力矩阵；§2.5.1 `member_account.home_location_id`；§6.1 取货门店查询/时段预约 API；O2 任务卡验收补充 |
| B2C 电商 spec | `channel_order_ext` 增 `is_pre_sale`/`pre_sale_ship_at`；`channel_after_sale` 增退货物流/收货/举证字段；SPI 增 `upload_invoice`/`refresh_privacy_number`/`submit_after_sale_evidence`/`get_return_label`；§3.3/§4.3 揽收超时/虚假发货风险；§3.4 复用 `carrier_capability` 做快递优选；§3.5 退货物流/举证回传与平台回写；§3.6 发票上传流程；task_kind/事件/验收补充 |

## 4. 仍属范围外 / 后续单独立项

1. 自营商城/购物车/支付网关/平台会员券/平台内容/客服 IM（B2C D-E15）。
2. 跨境全托管/半托管、多币种税、海外仓（B2C P3）。
3. 平台黑名单/卖家改价/平台活动报名（仅预留规则条件 `buyer_risk_tag`，按业务再开）。
4. 门店导购 clienteling 深化、会员券/储值（全渠道 O6/财务二期）。
5. 即时零售聚合/同城配送（全渠道 O6 独立适配面）。

## 5. 来源说明

头部产品能力清单沿用两份研究稿的 Sources（Shopify / Salesforce / Manhattan / Oracle / Microsoft Dynamics 365 / OneStock / 聚水潭 / 旺店通 / 万里牛 / 吉客云 / 快麦 / Linnworks / 平台开放平台文档等）；本轮为规格复盘，未引入新的外部结论。
