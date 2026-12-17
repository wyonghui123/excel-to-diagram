# Spec：B2C 电商模块范围与对象契约（平台售卖模式 · 渠道接入 · 审单规则 · 库存同步 · 售后与业财对账）

> 状态：**评审稿 v0.8（2026-12-16：v0.8 单一事实与元数据模型驱动实现细化见 §11.6/§11.2/§7.5/§7.1–7.2（`C4-T1..T3` 拆解、依赖全渠道 `v594`、迁移号修正）；v0.7 头部 OMS 研究回写见 §2.11/§3.2/§3.5/§7.5/§11.5，对应 `R-OMNI-1/7/10` 平台侧接入与 `R-OMNI-9` 归因字段透传；v0.6 B2C/B2B 通用化审视与收敛契约见 §2.13/§7.5/§11.5；v0.5 元数据模型驱动审视与实现方案/迁移重排/文件清单见 §11；v0.4 单一事实审视见 §2.12；v0.3 头部产品缺口补充；v0.2 跨文档对齐见 §1.2/§3.3/§3.5；待冻结 D-E13…D-E20 与 Q1–Q10 默认值）**。本文把 `research-b2c-ecommerce-module-2026-12-15.md`（v0.2 §11「全部在第三方电商平台售卖」收缩方案）细化为可实施规格：对象字段级契约、状态/状态映射、渠道适配 SPI、规则/库存同步/售后/对账口径、权限 PII 审计、API/事件/错误码、分期任务卡与测试门禁。
> 上游：`research-b2c-ecommerce-module-2026-12-15.md`（v0.2 §11 为准；v0.1 通用自营 B2C 仅作对照与未来自营立项参考）、`spec-omnichannel-module-scope-2026-12-15.md`（v0.1：全渠道策略层；**`order_processing_rule`/`rule_hit_log`/`inventory_policy` 归其所有，本 spec 复用不重建**）、`spec-oms-supply-chain-unified-architecture-2026-12-06.md`（v39：G1–G10、T23–T30、单一事实）、`spec-integration-module-2026-11-15.md`、`spec-pii-permission-adaptation-2026-12-15.md`。
> 范围口径：**全部交易发生在第三方电商平台**（淘宝天猫/京东/抖音/拼多多/微信小店/小红书/快手/得物等），不做自营商城前端/购物车/结算/支付网关/平台会员/平台券（D-E15）。本模块 ≈「多平台订单中台 / 电商 ERP 接入层」。
> 迁移号占位（**已被 §11.2 分配表取代，以 §11.2 为准**）：仓库最新迁移 `v591`（O3 已落地，`v590` 为 O3 前置）；本 spec 实现分配 P0=`v587`、P1=`v589`、P2=`v592`（全渠道 O1=`v586`、O2 种子=`v588`、O3 种子=`v591`、O4=`v593`；本 spec P0 必须早于全渠道 O4）。
> 跨 spec 依赖（与全渠道 spec §1.5 对齐）：`channel_shop` 由本 spec P0 建表，**全渠道 O4（平台会员绑定）必须晚于本 spec P0**；本 spec P1 依赖全渠道 O1/O2（策略/ATP/规则引擎），P2 依赖全渠道 O3/O5（售后策略/财务对账）；规则白名单单一登记处在全渠道 spec，ATP 公式由全渠道 `omni_atp_service` 单点计算（本 spec 只传 listing 覆盖参数）。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 问题 | 冻结口径 |
|---|---|---|
| 0.1 | 模块定位 | 独立 `domain=ecommerce`（渠道交易域）：渠道店铺接入 + 原始单落档 + 状态映射 + 订单转 `sales_orders` + 渠道货品映射/库存价格同步 + 审单/拆合/售后/对账协同；**不建第二套订单/库存/履约/退货/审批/审计** |
| 0.2 | 事实归属 | 订单/退货/换货 = `sales_orders`（`channel='ecommerce'`、`order_source=平台码`、`source_order_no=平台单号`，唯一键 `(tenant_id, order_source, source_order_no)`）；库存/预占/配额 = `inventory_*`；履约/发货/面单 = `fulfillment_*` / `deliveries` / `shipments` / `carrier` / `freight_order`；售后执行 = `sales_orders(return/exchange)` + 库存回补 + 财务 L1 退款；规则 = 全渠道 `order_processing_rule` / `rule_hit_log` |
| 0.3 | 新建表（本 spec 冻结，共 9 张） | P0：`channel_shop`、`channel_inbound_event`、`channel_order_raw`、`channel_order_ext`、`channel_listing`（5 张）；P1：`delivery_restriction`（1 张）；P2：`channel_after_sale`、`channel_settlement_bill`、`channel_settlement_line`（3 张） |
| 0.4 | 复用不建表 | 订单/退货/换货 `sales_orders(_lines)`；商家赚取/退回的款项由平台结算（**无支付意图/尝试/回调表**）；`sales_order_discount` 不入本模式（平台优惠只镜像到 `channel_order_ext`）；库存/配额/ATP 复用全渠道 `inventory_policy` + `omni_atp_service`；规则引擎复用全渠道 `order_processing_rule`/`rule_hit_log`（§2.7 扩展白名单）；履约/面单/轨迹复用 `fulfillment_orders/lines`、`deliveries`、`shipments`、`carrier`、`freight_order`、`handling_unit`、`delivery_slots`、`change_requests`、`holds`；集成复用 `integration_connection`/投递/staging/`task_runs`；治理复用 `task`/`approval`/`audit_logs`/RBAC/PII |
| 0.5 | 原始单分层 | 平台原始单/退款单落 `channel_order_raw`（staging/证据，**按 `raw_payload_version` 版本追加、旧版本只读**，可重放映射），**数量账/履约账只在 `sales_orders`**；raw 不直接驱动库存/财务（D-E13、§2.12 F-E-1） |
| 0.6 | 状态分离 | 平台状态与内部状态分离，映射配置在 `channel_shop.status_mapping`（JSON，带版本）；映射目标仅允许内部事件白名单 `confirm/cancel/close/ship/complete/ignore`；未知状态**不猜测**，挂起进异常队列 + `task`（D-E14） |
| 0.7 | 幂等与去重 | 平台推送/回调先落 `channel_inbound_event`，唯一 `(tenant_id, shop_id, external_event_id)`；订单转销售单幂等键 `(tenant_id, order_source, source_order_no)`；状态映射重放不重复建单/不重复预占；乱序按 platform `occurred_at` 排序，旧事件标 `ignored` 留痕 |
| 0.8 | 订单接入链路 | 推送/轮询 → `channel_inbound_event` 去重 → 拉单/解析 → `channel_order_raw` 落档（`parse_status`）→ 商品映射校验（`channel_listing`）→ 地址解密/脱敏（PII 权限+审计）→ `sales_orders(channel='ecommerce')`+`channel_order_ext` → 库存预占（软/硬锁走全渠道 ATP 锁服务）→ 交 OMS 履约；任一校验失败进 `tasks` 异常队列，不丢单 |
| 0.9 | 审单/拦截/拆合单 | 复用 `order_processing_rule`：`review`（审单/拦截/风控挂起）→ `holds`；`split_merge`（拆仓/合单/预售拆）→ 输出/改 `fulfillment_orders/lines`（血缘 `parent_line_id`/`split_reason`），**不改销售订单行、不建合并订单**（D-E18）；`gift` 赠品匹配；`route` 指定仓/快递优选；`after_sale` 售后策略；`redispatch` 超时/改派；命中写 `rule_hit_log` |
| 0.10 | 库存同步/防超卖 | 不建第二本库存：可售上报 = 全渠道 ATP（`atp_report_channel`：on_hand − 预占 − 锁 − 展示锁/缓冲 − 配额约束 − `sync_buffer_qty`），再扣 `channel_listing.safety_stock_buffer`；`off_shelf_threshold` 触发渠道下架/停售任务；全店共享池 + 默认缓冲 + 阈值下架 + 配额（G5）+ 预留 TTL（D-E17）；`virtual_stock` 默认关闭（仅预售类目+审批可用） |
| 0.11 | 电子面单与发货回传 | 复用 `shipments`/`carrier`/`handling_unit`；面单取号/打印/发货回传经平台适配 SPI，外部 `waybill_no/external_ref` 登记在 `shipments`；回传幂等键 `(shop_id, shipment_no)`；发货时限（如微信 48h）超时预警进 `task` |
| 0.12 | 售后闭环 | `channel_after_sale` 只镜像平台售后；入口统一复用全渠道 `after_sale` 策略与 `cases`；执行复用 `sales_orders(return/exchange)`、库存回补/隔离、财务 L1 退款请求、平台退款/仲裁 API；平台时限/仲裁进 `task`；**不建第二套退货执行引擎**（D-E19） |
| 0.13 | 业财对账 | P2 与财务联合：`channel_settlement_bill(_line)` 导入平台账单/结算单，按订单/退款/费用行匹配 `sales_orders`/`sales_order_lines`/退款，差异生成 `task`；订单/SKU 利润口径经财务确认；本模块不生成凭证/总账分录（D-E20） |
| 0.14 | 平台适配 SPI | 自研适配 SPI（授权/订单/售后/物流面单/发货回传/商品库存价格/账单/地址解密/回调验签），一平台一适配包；业务逻辑不得写 `if platform == ...` 分支；限流/重试/退避/死信复用 `task_runs`/集成投递（D-E16、风险 §4） |
| 0.15 | 明确不做 | 自营商城/购物车/结算/支付网关/平台会员/平台券/装修/内容/评价/客服 IM/推荐搜索/跨境多币种（P3 另议）/第二套商品 SKU 模型（D-E15；§1.4） |
| 0.16 | 权限/PII | 新权限码按对象 `channel_*`/`delivery_restriction`/`channel_after_sale`/`channel_settlement_*`；店铺级数据范围（用户→店铺授权）；收件人 PII 走 `sales_order` 既有掩码 + `order_contact:sensitive_read` 揭示与审计；平台密文/隐私号仅通过平台解密 API 获取且只在履约必要范围使用；原始报文加密/脱敏留存（默认 180 天可配）；明文不落日志 |
| 0.17 | 读模型/异常 | `GET /api/ecommerce/exceptions`（异常/待办队列）、`GET /api/ecommerce/orders`（`sales_orders`+`channel_order_ext`+履约/售后投影，只读）；异常自动建 `task`（映射缺失、解密失败、未知状态、状态映射冲突、库存同步失败、面单失败、超时、对账差异） |
| 0.18 | 分期 | P0 单平台纵向打通（`v587` 5 表 + 适配 SPI 1 个平台 + 原始单/映射/转单/失败任务）→ P1 审单/拆合/库存同步/面单回传/停发/快递优选（`v589` 1 表 + 复用全渠道规则与策略）→ P2 售后闭环+平台账单对账+订单/SKU 利润（`v592` 3 表，财务联合）→ P3 多平台复制/奇门 3PL/跨境/私域（按业务） |
| 0.19 | 测试入口 | `python d:\filework\test.py --file <path>` / `--failed`（禁 pytest，L1）；门禁含元数据/枚举/权限/契约/幂等/重放/乱序/PII/架构守卫/E2E（§8） |
| 0.20 | 头部缺口补充（v0.3） | 不新增表：`channel_order_ext` 增 `is_pre_sale/pre_sale_ship_at`、`channel_after_sale` 增退货物流/收货/举证字段；SPI 增发票上传/隐私号续期/售后举证/退货面单；快递优选复用全渠道 `carrier_capability`；补揽收超时/虚假发货风险任务与预售挂起释放（§2.4/§2.8/§3.4/§3.5/§3.7/§4.3/§6） |
| 0.21 | 元数据模型驱动实现（v0.5） | 建表唯一真源=BO YAML+生成器；迁移分配 P0 `v587` / P1 `v589` / P2 `v592`（§11.2）；9 个 BO 的 YAML 落点/23 组 locked 枚举/唯一索引与只读字段/只追加触发器/菜单入口（§11.3）；任务卡文件清单与验收见 §11.4；`channel_code` 为共享超集枚举、`channel_shop` 仅平台码子集（`G-CS-4`） |
| 0.22 | B2C/B2B 通用化收敛（v0.6） | 本模块=**渠道接入层**（平台事实/映射/同步/回传）；审单/路由/取消/发货落库/售后执行/库存过账/退款/case 状态一律委托全渠道与领域服务，禁止直写事实表；收敛项 `C-E-1..C-E-9` 与守卫 `G-GEN-1..7` 见 §2.13；任务卡 §7.5、文件清单 §11.5；`C0/C1` 先于 P2（`v592`）；**不新增表、不占迁移号**（`v592` P2、`v593` O4 不变）；`delivery_restriction` 升级为共享配送限制配置 |
| 0.23 | 头部 OMS 研究回写（v0.7） | 平台侧接入与白名单扩展（规则契约唯一登记处仍为全渠道 §4.6.1/§4.5.1）：`validate` 预占前校验纳入审单顺序（§2.11/§3.2，先于 `review`，平台单默认无阻断规则）；`after_sale` 扩动作/条件用于平台售后（分段资格、退货费/扣款、首扫即退、disposition 映射，§2.11/§3.5）；客服代理下单与补偿预算/warranty/case 360 引用全渠道 §4.5.2；`R-OMNI-9` 决策归因通过路由服务透传只读字段；**不新增表**（v0.8 更正：`validate` 枚举扩展依赖全渠道 `v594` 迁移，见 §0.24/§11.6） |
| 0.24 | 实现细化与元数据约束修正（v0.8） | 基线核对：P0 `v587`（5 表）/P1 `v589`（1 表）已落地，P2 `v592`、O4 `v593` 待实施；本模块无新枚举/无 DDL，`validate` 规则类型枚举由全渠道 `v594` 承担；平台审单跳过记录对齐实际列 `rule_hit_log(is_matched=0, outcome='skipped', rule_id=0, rule_version=0)`（`uidx_rule_hit_trace` 幂等）；`C4-T1` 拆为 `C4-T1..T3`（§11.6）；修正 §7.1/§7.2 标题过期迁移号（`v590`/`v591` → `v587`/`v589`）；`after_sale` 扩展/路由归因仅在 `channel_*` 薄壳透传、执行委托全渠道 |

---

## 1. 定位、边界与单一事实源

### 1.1 定位（平台售卖模式）

```
┌──────────────────────── 读模型 / 异常工作台 / 对账（只读投影 + tasks） ────────────────────────┐
│ /api/ecommerce/orders · /api/ecommerce/exceptions · 对账差异 · 指标（漏单/重复/自动审单率）        │
├──────────────────────── 渠道接入层（本 spec 新增） ────────────────────────────────────────────┤
│ channel_shop · channel_inbound_event · channel_order_raw · channel_order_ext · channel_listing  │
│ channel_after_sale · delivery_restriction · channel_settlement_bill(_line) · 平台适配 SPI        │
├──────────────────────── 策略/编排（复用全渠道 O1/O2/O3） ─────────────────────────────────────┤
│ order_processing_rule/rule_hit_log · inventory_policy + omni_atp_service · after_sale 策略 · cases/task │
├──────────────────────── 事实层（既有对象，唯一定义） ─────────────────────────────────────────┤
│ sales_orders(return/exchange) · inventory_* · fulfillment_* · deliveries/shipments/handling_units │
│ integration_connection/投递/task_runs · audit_logs                                               │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

核心原则：

1. **平台只读、内部唯一事实**：平台是交易发生地与报文来源；内部销售订单、库存、履约、退货、财务只认平台既有事实对象，raw 仅作证据/队列。
2. **适配层隔离平台差异**：平台认证、报文、状态、地址密文、面单、售后时限差异全部收敛在适配 SPI 与配置，业务规则只在 `order_processing_rule`。
3. **单平台纵向闭环优先**：P0 只打通 1 个主销平台（授权→拉单/推送→映射→转单→预占→OMS→发货回传→售后→账单），再横向复制（P3）。
4. **异常不静默**：映射缺失、未知状态、解密失败、同步失败、超时、对账差异一律进 `task`/异常队列并带 SLA。

### 1.2 与全渠道（Omnichannel）spec 的衔接

| 能力 | 归属 | 本模块用法 |
|---|---|---|
| `order_processing_rule` / `rule_hit_log` | 全渠道 spec §2.4/§4.6（**唯一登记处**） | **复用**；本 spec §2.11 为平台模式字段/动作明细，已并入全渠道 spec §2.4.3/§4.3/§4.5/§4.6 白名单；新增动作先改全渠道 spec + 契约测试，本模块不另建规则表 |
| `inventory_policy` / `omni_atp_service` | 全渠道 spec §2.3/§4.1（**ATP 公式唯一实现**） | **复用**；查询时透传 `listing_override`（`channel_listing.safety_stock_buffer`/`off_shelf_threshold`/`fixed_virtual`+审批）由 ATP 服务一次算出 `platform_report_qty` 与下架阈值；本模块不重写扣减公式、不建第二本库存 |
| `location_fulfillment_profile` | 全渠道 spec §2.2 | **复用**；多仓/门店发货/自提通过 `channel_shop.default_location_id`、`channel_listing` 与履约路由选择，不在本模块建门店档案 |
| 售后策略 / `cases` / BORIS | 全渠道 spec §3.4/§4.5 | **复用**；`channel_after_sale` 作为平台售后镜像来源，经契约触发全渠道售后入口/策略/执行（§3.5）；本模块不建第二套退货执行 |
| 会员子域 `member_*` | 全渠道 spec §2.5 | **本模式不启用**（D-E15；平台拥有买家与平台营销；私域会员另立 CRM 项目）；仅 O4 立项时可用 `channel_order_ext.buyer_id` 做官方绑定来源，O4 晚于本 spec P0 |
| `channel_shop` / `channel_code` 枚举 | **本 spec 所有** | 全渠道 spec 只引用 `channel_shop.id` 与同一 `channel_code` 枚举（`order_processing_rule.shop_id`、会员身份/能力矩阵），以本 spec 字段为准 |
| `channel_settlement_bill(_line)` | **本 spec 所有**（§2.9） | 财务域/全渠道只读消费做对账/利润输入；本模块不建凭证/总账分录 |
| `delivery_restriction` | **本 spec 建表（`v589`）；契约=共享配送限制配置**（§2.7/§2.13） | 停发区域/承运商不可用**唯一真源**：全渠道路由硬过滤（`omni_routing_service`）、B2B 审单/路由/改派、本模块 `is_stop_ship_region` 均读同一表；各方不得另建停发配置 |
| 统一订单执行层（审单/拆改赠/预占释放/路由/取消/发货落库/售后执行/库存过账/退款/case 状态） | 全渠道 spec §1.7（O2/O3）+ 既有领域服务（`sales_order_return_actions`、`RetailReturnService`、`retail_return_posting`、`InventoryPostingService`、`SalesOrderRefundService`、`CaseService`） | **只编排与回传，执行一律委托**；禁止直写事实表，禁止在本模块重写路由/退货/过账/退款（§2.13；守卫 `G-GEN-1..7`） |

### 1.3 复用/不建红线

| 禁止对象 | 应归属 |
|---|---|
| `ecommerce_orders` / `ecommerce_order_lines` | `sales_orders` / `sales_order_lines`（`channel='ecommerce'`、`order_source`、`source_order_no`） |
| 第二套库存/可售量/渠道库存表 | `inventory_balance` / `inventory_reservation` / `inventory_lock` / `inventory_allocation_rules` / `inventory_quota_ledger` + 全渠道 `inventory_policy` |
| 第二套履约/寻源/发货/面单引擎 | `fulfillment_orders/lines`、`deliveries`、`shipments`、`carrier`、`freight_order`、`handling_unit`、OMS 编排 |
| 第二套退货/换货执行引擎 | `sales_orders(document_category=return/exchange)` + `reference_line_id` + `replacement_of_order_id` + 库存回补 + 财务退款 |
| 第二套促销/价格/商品 SKU 模型 | `promotions*`、`rate_table/rate_record/pricing_determination`、`items`/变体/类目/属性/条码 |
| 第二套审批/任务/审计/集成连接 | `task`、`approval`、`audit_logs`、`integration_connection`/投递/staging/`task_runs` |
| 第二套审单/履约计划/路由分配实现（`channel_rule_service.plan_fulfillment` 自算 first_fit、直写 `fulfillment_order_lines`） | 统一订单执行层 `omni_order_flow_service` + `omni_routing_service`（`intake_order→decide→dispatch_after_route` 单一入口）；`channel_rule_service` 仅薄兼容壳（无 SQL、仅转发） |
| 直写事实表（`deliveries`/`shipments`/`fulfillment_*`/`sales_orders(return/exchange)`/`retail_returns`/`inventory_balances`/`inventory_transactions`/退款状态/`cases` 状态） | 领域服务：统一发货落库服务、`sales_order_return_actions`、`RetailReturnService`、`InventoryPostingService`、`SalesOrderRefundService`、`CaseService` |
| 渠道取价真源（`listing.platform_price`/ratio/测试注入 `internal_price`） | 内部价格真源 `rate_table`/`rate_record`/`pricing_determination`（经统一取价服务）；平台价仅镜像 |
| 购物车/结算会话/支付意图/尝试/回调/平台会员/平台券/储值 | 平台承载；仅当未来立项自营前台或私域 CRM 时另行 spec（v0.1 研究保留作对照） |

### 1.4 明确不做（默认）

1. 不做自营商城前端/装修/CMS/购物车/结算/在线支付网关（平台收款结算，内部只做账单/结算/退款状态同步；D-E15）。
2. 不做平台会员/积分/储值/平台券/评价/内容/客服 IM；不做平台商品刊登/自动上新（跨境另议）。
3. 不做第二套 WMS/仓储作业；不做多币种/跨境税务/海外仓（P3 另议）。
4. 不自研全平台 SDK 全覆盖（先 1 个主销平台适配包，再按业务复制）。
5. 不走第三方 SaaS 整体替代内部中台（默认自研适配 SPI；若选奇门/第三方集成，仅作为连接器实现 SPI，不改事实归属）。

---

## 2. 对象契约（字段级，非 DDL）

### 2.1 新建对象总览（9 张）

| # | 对象 | 表名 | 类型 | 期次/迁移占位 | 唯一/幂等键 | 状态字段/状态机 |
|---|---|---|---|---|---|---|
| 1 | `channel_shop` | `channel_shops` | 主数据/配置 | P0 `v587` | `(tenant_id, channel_code, external_shop_id)` 唯一 | `status: draft / active / expired / disabled` |
| 2 | `channel_inbound_event` | `channel_inbound_events` | 收件箱（薄） | P0 `v587` | `(tenant_id, shop_id, external_event_id)` 唯一 | `status: received / processing / processed / failed / ignored` |
| 3 | `channel_order_raw` | `channel_order_raws` | staging/证据（版本追加） | P0 `v587` | `(tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)` 唯一 | `parse_status: received / parsed / mapped / rejected / ignored / superseded` |
| 4 | `channel_order_ext` | `channel_order_exts` | 扩展（1:1） | P0 `v587` | `sales_order_id` 唯一；`(tenant_id, shop_id, external_order_no)` 唯一 | 无自有状态机（外部状态镜像） |
| 5 | `channel_listing` | `channel_listings` | 映射/同步配置 | P0 `v587`（映射）/P1 同步策略 | `(tenant_id, shop_id, item_id)` 唯一 | `publish_status: draft/listed/delisted/rejected/blocked`；`sync_status: pending/synced/failed/blocked` |
| 6 | `delivery_restriction` | `delivery_restrictions` | 配置 | P1 `v589` | 无唯一；按作用域/生效期匹配 | `status: active / cancelled` |
| 7 | `channel_after_sale` | `channel_after_sales` | 平台售后镜像 | P2 `v592` | `(tenant_id, shop_id, external_after_sale_no)` 唯一 | `status: received/processing/approved/returning/refunding/completed/rejected/closed` |
| 8 | `channel_settlement_bill` | `channel_settlement_bills` | 账单批次（财务联合） | P2 `v592` | `(tenant_id, shop_id, bill_no)` 唯一 | `status: imported / matching / matched / difference / confirmed` |
| 9 | `channel_settlement_line` | `channel_settlement_lines` | 账单明细（财务联合） | P2 `v592` | 无唯一（同批次同键可多行，以 `line_no` 区分） | `match_status: unmatched / matched / difference / ignored` |

> 复用（不建表）：全渠道 `order_processing_rule` / `rule_hit_log` / `inventory_policy`；`sales_orders(_lines)`、`inventory_*`、`fulfillment_*`、`shipments`/`carrier`/`freight_order`、`task`/`approval`/`audit_logs`、`integration_connection`/投递/`task_runs`。微信小店/平台优惠、发票只做扩展字段/引用，不建金额明细新表。

### 2.2 `channel_shop`（渠道店铺与授权）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | 技术主键（全渠道 spec 引用 `shop_id`） |
| `tenant_id` | integer | 是 | — | — | 租户隔离 |
| `channel_code` | string(32) | 是 | — | 平台码子集：`taobao` / `tmall` / `jd` / `douyin` / `pdd` / `wechat_shop` / `xhs` / `kuaishou` / `dewu`（统一枚举 `channel_code` 为共享超集，另含 `global/pos/web/miniprogram` 供全渠道会员使用；本字段由守卫 `G-CS-4` 限定仅平台码，见 §11.3 M-E-1） | 平台渠道编码 |
| `shop_name` | string(100) | 是 | — | — | 店铺名称 |
| `external_shop_id` | string(64) | 是 | — | `(tenant_id, channel_code, external_shop_id)` 唯一 | 平台侧店铺 ID |
| `auth_type` | string(20) | 是 | `self_developed` | `self_developed`（自研开放平台应用）/ `isv`（服务商授权） | 接入资质形态 |
| `connection_id` | integer | 否 | — | FK `integration_connection.id`；`status='active'` 时必填 | 复用集成连接（endpoint/凭据引用/签名容忍/重试参数） |
| `token_expires_at` | datetime | 否 | — | — | 平台授权 token 过期时间（续期任务据此提醒/刷新；平台不暴露过期则空） |
| `token_refreshed_at` | datetime | 否 | — | — | 最近刷新时间 |
| `auth_token_ref` | string(255) | 否 | — | 只存引用（密钥托管标识），不存明文 token | 凭据引用 |
| `default_location_id` | integer | 否 | — | FK `location.id`；`status='active'` 时必填 | 默认发货仓/履约点（多仓/门店由路由规则与履约单决定） |
| `default_return_location_id` | integer | 否 | — | FK `location.id` | 默认退货收货仓（BORIS/平台寄回路由可覆盖） |
| `return_address_id` | integer | 否 | — | FK `address.id` | 默认退货收件地址（面单/平台售后回填） |
| `waybill_account_ref` | string(128) | 否 | — | — | 平台电子面单账号引用（凭据/店铺面单账号） |
| `settlement_account_ref` | string(128) | 否 | — | — | 平台结算账户外部引用（财务对账用） |
| `status` | string(16) | 是 | `draft` | `draft` / `active` / `expired` / `disabled` | 状态机见下 |
| `status_mapping` | json | 否 | `{}` | 结构见 §3.1；目标内部事件白名单校验 | 平台状态→内部事件映射配置（带 `_version` 字段，改一次 +1） |
| `sync_config` | json | 否 | `{}` | `pull_interval_sec` / `backfill_days` / `batch_size` / `retry_max` / `dead_letter_threshold` | 同步任务参数（缺省用系统默认） |
| `remark` | string(500) | 否 | — | — | 备注 |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | 审计字段 |

**状态机（顶层 `transitions`）**：

| 动作 | 从 | 到 | 守卫/说明 |
|---|---|---|---|
| `activate` | draft / disabled | active | 必填 `connection_id`、`default_location_id`；`channel_code` 适配器已注册（否则 `CHANNEL_ADAPTER_NOT_FOUND`）；授权未过期（`token_expires_at` 空或 > now）；写审计 |
| `auth_expire` | active | expired | `token_expires_at` 到期未续期（定时任务触发）；禁止拉单/接单/推送库存；历史订单/售后仍可处理 |
| `ren_authorize` → `activate` | expired | active | 重新授权成功（`token_expires_at` 更新）后恢复 |
| `disable` | draft/active/expired | disabled | 停用店铺；停止所有同步任务；历史单据保留 |

**守卫/约束**：
- `G-CS-1` `status='active'` 必须存在对应 `channel_code` 适配器且 `connection_id` 有效（集成连接 `enabled=true`）。
- `G-CS-2` `status_mapping` 的键为外部状态原值，值对象 `{internal_event, active, remark}`；`internal_event ∈ {confirm, cancel, close, ship, complete, ignore}`；非白名单值拒绝保存 `CHANNEL_STATUS_MAPPING_INVALID`；修改 `status_mapping` 走审计（含前后快照与版本）。
- `G-CS-3` `channel_code` 变更禁止（需新建店铺）；`external_shop_id` 不可复用。
- `G-CS-4`（元数据 v0.5）`channel_code` 仅允许平台码子集（`taobao/tmall/jd/douyin/pdd/wechat_shop/xhs/kuaishou/dewu`）；`global/pos/web/miniprogram` 为会员侧共享超集值，写入 `channel_shop` 时拒绝 `CHANNEL_CODE_NOT_PLATFORM`。
- 索引：`uidx_cs_shop (tenant_id, channel_code, external_shop_id)`；`idx_cs_status (tenant_id, status)`；`idx_cs_connection (connection_id)`。

### 2.3 `channel_inbound_event`（平台推送/回调收件箱，薄表）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `shop_id` | integer | 是 | — | FK `channel_shop.id` | 来源店铺 |
| `event_type` | string(32) | 是 | — | `order_push` / `order_update` / `after_sale_push` / `refund_push` / `waybill_push` / `shipment_push` / `platform_message` / `auth_event` | 归一化事件类型（适配器产出） |
| `external_event_id` | string(128) | 是 | — | `(tenant_id, shop_id, external_event_id)` 唯一 | 平台事件 ID / 推送 ID（无则用 `payload_hash + occurred_at` 组成，适配器负责） |
| `payload_hash` | string(64) | 是 | — | SHA-256(原始 payload) | 去重/校验 |
| `payload` | json | 是 | — | 加密/脱敏标注；含收件人信息的字段按 PII 策略脱敏后落库或存密文引用 | 归一化或原始收件内容（留存期见 §5.3） |
| `occurred_at` | datetime | 否 | — | — | 平台事件发生时间（乱序判定基准；缺失取接收时间） |
| `status` | string(16) | 是 | `received` | `received` / `processing` / `processed` / `failed` / `ignored` | 状态机：`received → processing → processed/failed/ignored`；`failed → processing` 重试；`received` 超时未消费告警 |
| `retry_count` | integer | 是 | `0` | ≥0 | 重试次数 |
| `error_message` | string(500) | 否 | — | — | 最近失败原因 |
| `received_at` | datetime | 是 | now | — | 接收时间 |
| `processed_at` | datetime | 否 | — | — | 处理完成时间 |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**状态机**：`receive`（创建）→ `process`（认领，CAS `received→processing`）→ `complete`（processed）| `ignore`（ignored，重复/过期/未知事件）| `fail`（failed，记错误）；`retry`（failed→processing，`retry_count+1`）；超过 `dead_letter_threshold` 不再自动重试 → 生成高优 `task`（死信告警），人工可 `replay`。
**幂等/乱序**：重复 `external_event_id` 直接返回既有记录结果（不重复处理）；同一订单多条事件按 `occurred_at` 升序消费，若事件时间早于该订单已处理的最后时间 → `ignored` 并留痕（不覆盖新状态）；未知 `event_type` 落 `received` 后转 `failed` + `task`，不静默丢弃。
**索引**：`uidx_cie_event (tenant_id, shop_id, external_event_id)`；`idx_cie_status (tenant_id, status, received_at)`；`idx_cie_type (tenant_id, event_type)`。

### 2.4 `channel_order_raw`（平台原始单/退款单 staging 与证据）

定位：**只作证据与队列**，不参与数量账/履约/财务（D-E13）；支持重放映射（平台报文变化/映射修复后可重跑）。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `shop_id` | integer | 是 | — | FK `channel_shop.id` | 来源店铺 |
| `raw_type` | string(16) | 是 | `order` | `order` / `refund` | 原始类型：平台订单 / 平台退款单（退款单落同表，`external_order_no` 存平台退款单号或 `external_order_no` 字段含义由类型约定） |
| `external_order_no` | string(64) | 是 | — | 与 `raw_payload_version` 组成 `(tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)` 唯一 | 平台单号（订单号或退款单号） |
| `external_status` | string(64) | 否 | — | — | 平台原始状态（原值，不翻译） |
| `raw_payload` | json | 是 | — | 加密/脱敏；收件人字段可存密文引用并附脱敏快照；**写入后不可修改**（新版本追加新行） | 平台原始报文（该版本完整证据） |
| `raw_payload_hash` | string(64) | 是 | — | — | 该版本报文哈希（判断平台是否更新/去重） |
| `raw_payload_version` | integer | 是 | `1` | 同一原单从 1 递增；新报文变化时新增一行 `+1`，旧行置 `superseded` 只读 | 报文版本 |
| `parse_status` | string(16) | 是 | `received` | `received` / `parsed` / `mapped` / `rejected` / `ignored` / `superseded`（旧版本被新版本取代，只读，不参与映射） | 处理状态机（仅最新版本可流转） |
| `sales_order_id` | integer | 否 | — | FK `sales_orders.id`；`parse_status='mapped'` 时必填 | 映射后的内部销售单 |
| `error_code` | string(64) | 否 | — | 如 `ITEM_MAPPING_MISSING` / `ADDRESS_DECRYPT_FAILED` / `STATUS_UNKNOWN` | 失败原因码 |
| `error_message` | string(500) | 否 | — | — | 失败详情（不含明文 PII） |
| `retry_count` | integer | 是 | `0` | ≥0 | 解析/映射重试次数 |
| `fetch_batch_no` | string(64) | 否 | — | — | 拉取批次号（轮询任务） |
| `fetched_at` | datetime | 是 | now | — | 拉取/接收时间 |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**状态机（版本化追加，单一事实审视 F-E-1）**：`receive`（received）→ `parse`（parsed）→ `map`（映射成功→mapped + 回填 `sales_order_id`）；解析/映射失败 → `rejected`（`error_code/message`、`retry_count+1`，进异常 `task`）；平台取消单/无需处理（如已取消/测试单按规则）→ `ignored`；`remap`（最新版本 `rejected/parsed → parsed → mapped`，重放不重复建单，按销售单幂等键复用已有 `sales_order_id`）；已 `mapped` 的原始单收到平台更新（报文变化）时：**新增版本行**（`raw_payload_version+1`、`raw_payload_hash` 变化；旧版本置 `superseded` 只读证据），新版本不直接改 `sales_orders` 数量账，允许按状态映射触发内部变更事件（`confirm/ship/cancel/close/complete`）或改址 `change_requests`，数量差异/新增行走人工 `task`（D-E13）；映射服务只读取该原单最新版本（`MAX(raw_payload_version)`）。
**约束/索引**：`uidx_cor_key (tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)`；`idx_cor_latest (tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)`（取最新版本）；`idx_cor_parse (tenant_id, parse_status, fetched_at)`；`idx_cor_sales_order (sales_order_id)`；`idx_cor_batch (fetch_batch_no)`；raw 版本行禁止物理删除/内容修改（≥留存期后归档），仅允许 `rejected/parsed → parsed/mapped` 与旧版本置 `superseded`。

### 2.5 `channel_order_ext`（渠道订单扩展，1:1 挂 `sales_orders`）

定位：`sales_orders` 的渠道镜像扩展（平台状态、买家/留言、承诺/时限、平台费用摘要、发票/密文引用），**不存数量账、不存内部金额真源**（金额以销售单为真源；平台字段作摘要/证据引用）。

| 字段 | 类型 | 必填 | 默认 | 约束 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `sales_order_id` | integer | 是 | — | FK `sales_orders.id`；`(tenant_id, sales_order_id)` 唯一 | 内部销售单 |
| `shop_id` | integer | 是 | — | FK `channel_shop.id` | 店铺 |
| `external_order_no` | string(64) | 是 | — | `(tenant_id, shop_id, external_order_no)` 唯一；应与 `sales_orders.source_order_no` 一致 | 平台单号（幂等键组成） |
| `raw_order_id` | integer | 否 | — | FK `channel_order_raw.id` | 最近一次映射的原始单 |
| `external_status` | string(64) | 否 | — | — | 平台当前状态（原值镜像，便于客服/对账） |
| `external_status_updated_at` | datetime | 否 | — | — | 平台状态时间 |
| `buyer_id` | string(64) | 否 | — | 平台买家标识（脱敏/哈希或平台 token，不存敏感明文） | 买家标识 |
| `buyer_nickname` | string(100) | 否 | — | `semantics.pii`：`mask: name` 或按平台脱敏、`revealable: false` | 买家昵称（掩码/脱敏展示） |
| `buyer_message` | string(500) | 否 | — | — | 买家留言（备注类；不得写日志原文含 PII） |
| `seller_flag` | string(32) | 否 | — | 平台旗帜/标记（如 绿旗/红旗/急） | 店铺标记 |
| `remark` | string(500) | 否 | — | — | 内部备注 |
| `promised_ship_at` | datetime | 否 | — | — | 平台承诺发货时间 |
| `is_pre_sale` | boolean | 是 | `false` | — | 是否预售单（定金/尾款/预售发货窗口；审单挂起到 `pre_sale_ship_at` 前释放，按 OMS 发货计划/拆单；预售拆单走 `split_merge`） |
| `pre_sale_ship_at` | datetime | 否 | — | `is_pre_sale=true` 时建议填写（平台预售发货时间）；缺失则按 `promised_ship_at`/规则估算并记 task | 预售最早可发货时间 |
| `ship_deadline_at` | datetime | 否 | — | 如微信 48h/平台发货时限 | 平台发货截止时间（超时预警基准） |
| `platform_discount_amount` | number(18,4) | 否 | — | ≥0 | 平台优惠合计（摘要/对账用，不写内部促销表） |
| `platform_commission_amount` | number(18,4) | 否 | — | 可负 | 平台佣金摘要（若平台单接口提供；P2 以账单为准） |
| `platform_fee_summary` | json | 否 | — | 佣金/推广/运费险/补贴/技术服务费等摘要 | 平台费用摘要 |
| `invoice_info` | json | 否 | — | `{title, tax_no, type, status, ref}`（抬头快照/发票状态引用，不含附件二进制） | 发票信息（开票明细归发票域） |
| `address_cipher_ref` | string(255) | 否 | — | 平台地址密文/隐私号引用（不存明文；明文仅履约必要范围短时使用） | 解密引用 |
| `receiver_name_mask` | string(50) | 否 | — | 掩码 | 收件人姓名掩码（明文快照在 `sales_orders` 且受 PII 控制） |
| `receiver_phone_mask` | string(32) | 否 | — | 掩码 | 收件人电话掩码 |
| `receiver_address_mask` | string(255) | 否 | — | 掩码 | 收件地址掩码 |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**守卫/约束**：
- `G-COE-1` `sales_order.channel='ecommerce'`、`order_source` 与 `channel_shop` 对应、`source_order_no = external_order_no`（服务校验，缺一拒绝映射）。
- `G-COE-2` `buyer_nickname` / 收件人掩码字段遵循 PII 规范，禁止写入明文；`invoice_info` 税号等按需掩码。
- `G-COE-3`（SSOT，§2.12）`channel_order_ext` 的平台状态/平台费用/掩码/发票引用均为**镜像/投影**：禁止回写 `sales_orders` 数量金额、禁止作为财务/发票真源；内部状态变更只由 `sales_orders`/履约/售后执行事实驱动；`buyer_id` 仅平台买家标识镜像，不是会员身份（`member_identity` 仅在 O4 官方绑定时建立关系）。
- 索引：`uidx_coe_order (tenant_id, sales_order_id)`；`uidx_coe_ext (tenant_id, shop_id, external_order_no)`；`idx_coe_deadline (tenant_id, ship_deadline_at)`（超时扫描）；`idx_coe_shop_status (tenant_id, shop_id, external_status)`。

### 2.6 `channel_listing`（渠道货品映射与同步配置）

定位：主数据 `items` 的「渠道镜像 + 映射 + 同步策略」；**不是第二套商品/库存**（D-E9）。平台字段/价格/库存回执仅作镜像与同步依据。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `shop_id` | integer | 是 | — | FK `channel_shop.id` | 店铺 |
| `item_id` | integer | 是 | — | FK `items.id`；`(tenant_id, shop_id, item_id)` 唯一 | 内部 SKU |
| `uom_id` | integer | 否 | 空=物料默认 | FK `uom.id` | 销售单位（平台按件/克等换算时填） |
| `external_spu_id` | string(64) | 否 | — | — | 平台 SPU/商品 ID |
| `external_sku_id` | string(64) | 是 | — | 平台 SKU ID；同一 `shop_id` 下唯一（索引） | 平台 SKU 映射键 |
| `platform_title` | string(200) | 否 | — | — | 平台标题镜像（只读镜像，不回写 `items.name`） |
| `platform_price` | number(18,4) | 否 | — | ≥0 | 平台当前售价镜像（非内部价格真源） |
| `platform_category_ref` | string(128) | 否 | — | — | 平台类目引用（映射/报表用） |
| `platform_images` | json | 否 | — | 图片 URL 列表镜像 | 仅镜像（用于核对，不建内容库） |
| `publish_status` | string(16) | 是 | `draft` | `draft` / `listed` / `delisted` / `rejected` / `blocked` | 平台发布状态（镜像/同步结果） |
| `mapping_status` | string(16) | 是 | `mapped` | `mapped` / `conflict` / `disabled` | 映射可用性；映射只允许一行内部 SKU ↔ 一外部 SKU（冲突标记 `conflict` 并阻断同步） |
| `price_sync_mode` | string(20) | 是 | `manual` | `manual` / `follow_rate_table` / `ratio` | 价格同步方式（默认人工；`follow_rate_table` 取内部价表；`ratio` 用 `price_ratio` 乘数） |
| `price_ratio` | number(9,4) | 否 | — | >0–10；`price_sync_mode='ratio'` 时必填 | 渠道价系数（仅同步用，非定价真源） |
| `stock_sync_mode` | string(20) | 是 | `shared_atp` | `shared_atp` / `manual` / `fixed_virtual` | 库存同步方式；`fixed_virtual` 仅预售类目+审批可用（§4.3） |
| `virtual_stock_qty` | number(18,4) | 是 | `0` | ≥0；仅 `fixed_virtual` 生效 | 虚拟库存固定上限（默认 0=关闭） |
| `fixed_virtual_approval_id` | integer | 否 | — | FK `approval.id`；`stock_sync_mode='fixed_virtual'` 时必填且须为已批准 | 虚拟库存启用审批引用（防绕过） |
| `stock_sync_enabled` | boolean | 是 | `true` | — | 是否推送库存 |
| `safety_stock_buffer` | number(18,4) | 是 | `0` | ≥0 | 本 SKU 渠道级额外缓冲（叠加在全渠道 `inventory_policy` 之后） |
| `off_shelf_threshold` | number(18,4) | 否 | 空=不触发 | ≥0 | 可售跌破该值触发平台下架/停售任务 |
| `sync_status` | string(16) | 是 | `pending` | `pending` / `synced` / `failed` / `blocked` | 最近一次同步结果（映射冲突/不支持时 `blocked`） |
| `last_synced_price` | number(18,4) | 否 | — | — | 最近一次成功推送价格（回执） |
| `last_synced_qty` | number(18,4) | 否 | — | — | 最近一次成功推送数量（回执） |
| `last_sync_at` | datetime | 否 | — | — | 最近同步时间 |
| `last_error` | string(500) | 否 | — | — | 最近同步错误（脱敏） |
| `remark` | string(500) | 否 | — | — | |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**守卫/索引**：
- `G-CL-1` `mapping_status='disabled'` 或 `publish_status in (delisted, blocked)` 时不参与订单映射自动通过（`ITEM_MAPPING_MISSING`/`LISTING_NOT_ACTIVE` 进 task）。
- `G-CL-2` `stock_sync_mode='fixed_virtual'` 需 `items` 标记为预售/虚拟类目且 `fixed_virtual_approval_id` 指向已批准 `approval` + 审计；否则拒绝 `VIRTUAL_STOCK_NOT_ALLOWED`。
- `G-CL-3`（SSOT，§2.12）`channel_listing` 是 SKU 渠道映射的**唯一真源**；`platform_title/platform_price/platform_images/last_synced_price/last_synced_qty` 仅镜像/回执投影，不写回 `items`/内部价表/库存；同步失败/差异只进 `sync_status`/`last_error` 与 `task`，不得反向改内部真源。
- 索引：`uidx_cl_item (tenant_id, shop_id, item_id)`；`uidx_cl_sku (tenant_id, shop_id, external_sku_id)`；`idx_cl_sync (tenant_id, sync_status, last_sync_at)`；`idx_cl_mapping (tenant_id, shop_id, mapping_status)`。

### 2.7 `delivery_restriction`（停发区域/承运商不可用配置，P1）

定位：配置表，供审单/快递优选/平台发货判断；不存订单状态，不替代规则引擎。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `name` | string(100) | 是 | — | — | 名称（如「新疆临时停发」） |
| `restriction_type` | string(20) | 是 | `stop_ship` | `stop_ship` / `delay_ship` / `carrier_unavailable` | 停发 / 延迟 / 承运商不可用 |
| `region_code` | string(32) | 否 | — | 国家行政区划码（省/市/区）或邮编 | 区域范围（与 `region_level` 配套）；空=不限区域 |
| `region_level` | string(16) | 否 | — | `province` / `city` / `district` / `zip` | 区域层级 |
| `region_name` | string(100) | 否 | — | — | 区域名称（展示/匹配辅助） |
| `carrier_id` | integer | 否 | — | FK `carrier.id` | 限定承运商（空=不限）；`carrier_unavailable` 必填 |
| `service_code` | string(32) | 否 | — | 承运商服务/产品码（如标快/特惠） | 承运服务 |
| `valid_from` | datetime | 是 | now | — | 生效开始 |
| `valid_to` | datetime | 否 | 空=长期 | >`valid_from` | 生效结束 |
| `reason` | string(200) | 是 | — | — | 原因（天气/疫情/平台规则/承运商停运） |
| `status` | string(16) | 是 | `active` | `active` / `cancelled` | 状态机：`active → cancelled`（动作 `cancel`）；`cancelled` 终态（新建替代） |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | |

**约束**：
- `G-DR-1` `region_code` 与 `carrier_id` 至少填一项；`restriction_type='carrier_unavailable'` 时 `carrier_id` 必填。
- `G-DR-2` `region_code` 变更/取消走审计；停发配置修改后需触发在途重算/告警任务（不自动取消已发货单）。
- 索引：`idx_dr_region (tenant_id, region_code, status, valid_from, valid_to)`；`idx_dr_carrier (tenant_id, carrier_id, status)`。
- **使用方**：`route` 规则条件字段 `receiver_region_code`/`carrier_id` 可引用；命中停发时动作：审单 `hold_order`（转异常/换承运商/通知客户）或快递优选跳过不可用承运商；平台侧停发区域同步由适配器（P3 可选）执行。

### 2.8 `channel_after_sale`（平台售后镜像，P2）

定位：平台售后单的**镜像与入口来源**（状态映射 + 时限/仲裁 + 内部执行单引用）；执行事实在 `sales_orders(return/exchange)`、库存回补、财务退款；本表不反写内部执行事实（D-E19）。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `shop_id` | integer | 是 | — | FK `channel_shop.id` | 店铺 |
| `external_after_sale_no` | string(64) | 是 | — | `(tenant_id, shop_id, external_after_sale_no)` 唯一 | 平台售后单号（幂等键） |
| `sales_order_id` | integer | 否 | — | FK `sales_orders.id`（原始订单已映射时必填） | 关联内部销售单 |
| `external_order_no` | string(64) | 是 | — | — | 平台原订单号（查单/对账） |
| `after_sale_type` | string(20) | 是 | — | `refund_only` / `return_refund` / `exchange` / `reship` | 售后类型（平台原值归一） |
| `status` | string(16) | 是 | `received` | `received` / `processing` / `approved` / `returning` / `refunding` / `completed` / `rejected` / `closed` | 内部映射后的售后阶段（镜像状态；平台原始状态存 `external_status`） |
| `external_status` | string(64) | 否 | — | — | 平台原始状态 |
| `reason_code` | string(32) | 否 | — | — | 原因码（归一/原值） |
| `reason_text` | string(200) | 否 | — | — | 原因说明 |
| `applied_amount` | number(18,4) | 否 | — | ≥0 | 申请退款金额 |
| `actual_refund_amount` | number(18,4) | 否 | — | ≥0 | 实际退款金额（平台/财务回执后写入） |
| `items_mapping` | json | 否 | — | 平台售后行数组：`{external_sku_id, item_id, qty, amount, sales_order_line_id}` | 行映射（映射缺失进 task） |
| `platform_deadline_at` | datetime | 否 | — | — | 平台要求处理/举证时限 |
| `arbitration_status` | string(20) | 是 | `none` | `none` / `buyer_requested` / `platform_intervened` / `decided` | 平台仲裁状态（镜像） |
| `internal_return_order_id` | integer | 否 | — | FK `sales_orders.id`（退货单）；生成后回填引用 | 内部退货单引用（只读回填） |
| `internal_exchange_order_id` | integer | 否 | — | FK `sales_orders.id`（换货替换单）；生成后回填 | 内部换货替换单引用 |
| `refund_request_ref` | string(128) | 否 | — | 财务 L1 退款请求号/平台退款单号引用 | 退款执行引用（不存退款流水） |
| `logistics_intercept_status` | string(16) | 是 | `none` | `none` / `requested` / `succeeded` / `failed` | 退款拦截物流状态（调用拦截结果） |
| `return_tracking_no` | string(64) | 否 | — | — | 退货/寄回物流单号（平台填写或适配器回传；与内部退货单 `deliveries`/`shipments` 引用对齐） |
| `return_shipped_at` | datetime | 否 | — | — | 买家寄出时间（用于平台时效/验货 SLA） |
| `return_received_at` | datetime | 否 | — | — | 仓库/门店收货时间（收货登记，驱动验货/退款） |
| `platform_evidence_refs` | json | 否 | — | 举证材料引用数组（图片/凭证/开箱视频等平台素材 ID 或对象存储引用；不存二进制） | 平台售后举证（上传/查询走适配器，受平台时限；审计） |
| `raw_payload_ref` | integer | 否 | — | FK `channel_order_raw.id`（raw_type='refund' 或售后原始单） | 原始报文引用 |
| `last_synced_at` | datetime | 否 | — | — | 最近平台同步时间 |
| `remark` | string(500) | 否 | — | — | |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**状态机（镜像侧；驱动源自平台事件与内部执行回执，不独立编造）**：
`receive`（received）→ `process`（processing）→ `approve`（approved）→ `start_return`（returning，需寄回）→ `start_refund`（refunding）→ `complete`（completed）；分支：`reject`（rejected）、`close`（closed，撤销售后/超时关闭）。所有迁移必须基于平台事件或内部执行结果（退货单/退款请求），禁止无依据跳转；未知平台状态不猜测，挂起 + `task`。

**守卫/索引**：
- `G-CA-1` 镜像不反写内部执行事实：内部执行状态以 `internal_return_order_id`/`internal_exchange_order_id`/`refund_request_ref` 指向对象为准；仅当对应对象完成才允许 `completed`。
- `G-CA-2` `items_mapping` 中 `item_id` 为空时生成映射缺失 `task`，阻断自动退款，允许人工补齐；`actual_refund_amount` 不得超过原始订单行可退金额（服务校验，差异进仲裁 task）。
- `G-CA-3`（SSOT，§2.12）售后执行/退款真源=`sales_orders(return/exchange)` + 库存回补 + 财务退款记录；`channel_after_sale` 的 `status/actual_refund_amount/refund_request_ref/internal_*_order_id` 均为只读镜像/引用（由执行回执与平台事件推进）；`items_mapping` 仅为平台行映射快照，解析商品以 `channel_listing` 为准，禁止以镜像金额反写销售/财务事实。
- 索引：`uidx_cas_no (tenant_id, shop_id, external_after_sale_no)`；`idx_cas_order (tenant_id, sales_order_id)`；`idx_cas_status (tenant_id, status, platform_deadline_at)`；`idx_cas_arbitration (tenant_id, arbitration_status)`。

### 2.9 `channel_settlement_bill` / `channel_settlement_line`（平台账单/结算单，P2，财务联合）

定位：平台账单批次与明细导入、匹配与差异任务；**表归属电商域（本 spec，唯一所有者）；财务域/全渠道只读消费**，不重复建表；**不生成凭证/总账/资金流水**（财务域负责）；利润口径（成本/佣金/推广/退款摊销）由财务域基于本表与成本数据计算。

#### 2.9.1 `channel_settlement_bill`（账单批次）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `shop_id` | integer | 是 | — | FK `channel_shop.id` | 店铺 |
| `bill_no` | string(64) | 是 | — | `(tenant_id, shop_id, bill_no)` 唯一 | 平台账单号/批次号 |
| `bill_type` | string(20) | 是 | `settlement` | `settlement`（结算单）/ `commission` / `promotion` / `refund` / `other` | 账单类型 |
| `period_start` | date | 否 | — | — | 账期开始 |
| `period_end` | date | 否 | — | — | 账期结束 |
| `currency_code` | string(8) | 是 | `CNY` | ISO 币种 | 账单币种（默认单币种，P3 多币种另议） |
| `total_amount` | number(18,4) | 是 | `0` | 可正可负 | 账单结算净额（平台口径） |
| `fee_amount` | number(18,4) | 否 | — | ≥0 | 费用合计（佣金/推广/技术服务等） |
| `refund_amount` | number(18,4) | 否 | — | ≥0 | 退款合计 |
| `subsidy_amount` | number(18,4) | 否 | — | ≥0 | 平台补贴合计 |
| `source_file_ref` | string(255) | 否 | — | 文件存储引用（不存二进制） | 原始账单文件引用 |
| `source_file_hash` | string(64) | 否 | — | — | 文件哈希（去重/防重复导入） |
| `import_batch_no` | string(64) | 是 | 生成 | — | 导入批次号 |
| `status` | string(16) | 是 | `imported` | `imported` / `matching` / `matched` / `difference` / `confirmed` | 对账状态机 |
| `line_count` | integer | 是 | `0` | ≥0 | 明细行数（导入后汇总） |
| `difference_count` | integer | 是 | `0` | ≥0 | 差异行数（匹配后汇总） |
| `matched_at` | datetime | 否 | — | — | 匹配完成时间 |
| `confirmed_at` | datetime | 否 | — | — | 财务确认时间（P2 财务联合；确认后只读） |
| `remark` | string(500) | 否 | — | — | |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**状态机**：`import`（imported）→ `start_match`（matching）→ `match_done`（matched 无差异 / difference 有差异）→ `confirm`（confirmed，财务权限，确认后批次只读）；`difference` 允许重跑匹配（`matching`）；`confirm` 后如需修正 → 走冲正/新建批次（不原地改）。

#### 2.9.2 `channel_settlement_line`（账单明细）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `bill_id` | integer | 是 | — | FK `channel_settlement_bill.id` | 账单批次 |
| `line_no` | integer | 是 | — | ≥1；同一 `bill_id` 内唯一（服务保证）+ `(bill_id, line_no)` 唯一索引 | 行号 |
| `line_type` | string(24) | 是 | — | `order_income` / `commission` / `promotion_fee` / `slot_fee` / `shipping_insurance` / `influencer_commission` / `subsidy` / `technical_service_fee` / `refund` / `other` | 费用/收入类型 |
| `external_order_no` | string(64) | 否 | — | — | 关联平台订单号 |
| `external_after_sale_no` | string(64) | 否 | — | — | 关联平台售后单号 |
| `external_sku_id` | string(64) | 否 | — | — | 平台 SKU（行级匹配用） |
| `qty` | number(18,4) | 否 | — | — | 数量（如适用） |
| `amount` | number(18,4) | 是 | — | 有符号：收入为正、费用/退款为负（按平台账单口径归一，归一说明记 `raw_json`） | 金额 |
| `occurred_at` | datetime | 否 | — | — | 平台账务发生时间 |
| `sales_order_id` | integer | 否 | — | FK `sales_orders.id` | 匹配到的内部销售单（匹配回填） |
| `sales_order_line_id` | integer | 否 | — | FK `sales_order_lines.id` | 匹配到的内部订单行（SKU 级） |
| `item_id` | integer | 否 | — | FK `items.id` | 内部 SKU（映射回填） |
| `match_status` | string(16) | 是 | `unmatched` | `unmatched` / `matched` / `difference` / `ignored` | 匹配状态 |
| `diff_reason` | string(200) | 否 | — | 如 `NO_ORDER` / `AMOUNT_MISMATCH` / `REFUND_MISMATCH` / `DUPLICATE_LINE` / `TYPE_UNKNOWN` | 差异原因 |
| `task_id` | integer | 否 | — | FK `task.id` | 差异任务引用（每条差异生成/关联 task） |
| `raw_json` | json | 否 | — | 平台原始行（脱敏） | 证据 |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**匹配规则（P2，财务联合口径）**：
1. 订单收入行按 `external_order_no` 匹配 `channel_order_ext.external_order_no` → `sales_orders`；SKU 行再按 `external_sku_id` 匹配 `channel_order_ext`/`channel_order_raw` 行或 `channel_listing` → `sales_order_lines`/`item_id`；
2. 费用行（佣金/推广/坑位/运费险/达人佣金/技术服务费）按 `external_order_no`（可空）归集到订单/店铺；无订单号归店铺级费用，不进订单利润但进店铺对账；
3. 退款行按 `external_after_sale_no` 匹配 `channel_after_sale` → 内部退货单/退款引用；
4. 差异判定：单号不存在/金额不符/重复行/类型未知/平台已退款但内部无售后 → `difference` + 生成 `task`（SLA、责任人）；
5. 无差异后批次 `matched`，财务确认 `confirmed`；确认后只读，修正走新批次 + 冲正任务；
6. 索引：`uidx_csl_line (bill_id, line_no)`；`idx_csl_order (tenant_id, external_order_no)`；`idx_csl_sales_order (sales_order_id)`；`idx_csl_match (tenant_id, match_status)`。

### 2.10 既有对象复用契约（零新增列优先）

| 对象 | 使用字段 | B2C 用法 | 需新增列？ |
|---|---|---|---|
| `sales_orders` | `channel='ecommerce'`、`order_source`、`source_order_no`、`source_order_id`、`document_type_id→document_category`、`refund_mode`/`refund_channel`、`exchange_mode`、`replacement_of_order_id`、`ship_to_address_text`/`contact_name_text`/`contact_phone_text`、金额字段、`fulfillment_status` | 所有平台订单/退货/换货唯一事实；幂等键 `(tenant_id, order_source, source_order_no)`；平台优惠/佣金不写内部金额字段（摘要进 `channel_order_ext`） | 否（`replacement_of_order_id` 按 OMS G7 规划列） |
| `sales_order_lines` | `item_id`、`uom_id`、`qty`、`unit_price`、`net_amount`、`discount_amount`、`tax_amount`、`reference_line_id`、`credit_action`/`inventory_disposition`/`replacement_action`、`qty_authorized` | 订单行/退货原行回指/三轴处置；退换货执行 | 否 |
| `items` / `item_groups` / `item_barcodes` / `item_uom_conversion` | 主数据字段 | 只读引用；渠道差异落 `channel_listing`，不回写主数据（D-E9） | 否 |
| `pricing_determination` / `rate_table` / `rate_record` | 取价结果 | 仅在 `price_sync_mode='follow_rate_table'` 时取内部价用于平台调价同步；不建渠道价格真源 | 否 |
| `promotions` / `promotion_rules` / `promotion_scopes` | 既有促销引擎 | 平台模式默认不参与平台优惠计算；平台优惠仅镜像到 `channel_order_ext` 供对账；如未来需内部活动仅作参考 | 否（如需渠道 scope 按 domain-rule 流程） |
| `inventory_balance` / `inventory_reservation` / `inventory_lock` / `inventory_allocation_rules` / `inventory_quota_ledger` | 既有字段 | 订单预占/释放/扣减、渠道配额（G5）；可售上报经全渠道 `omni_atp_service`（§4.3） | 否 |
| `inventory_policy`（全渠道） | 既有字段 | `sync_buffer_qty`、`off_shelf_threshold_qty`、`soft_lock_ttl_minutes`；全局策略与 `channel_listing` 级覆盖叠加（§4.3） | 否 |
| `fulfillment_orders` / `fulfillment_order_lines` | `execution_channel`、`fulfillment_type`、`location_id`、`qty_*`、`status`、`decision_key`、`promised_ship_date`/`promised_delivery_date`、`shipment_id`、`packing_unit_id` | 审核通过后由 OMS 建履约单/行；拆合单落履约行/包裹血缘，不改订单行（D-E18） | 否 |
| `deliveries` / `shipments` / `delivery_line` / `shipment_line` / `handling_unit` / `carrier` / `freight_order` | `shipments.carrier_name`/`tracking_no`/`waybill_no`/`external_system`/`external_ref`/`status`、`delivery_line.fulfillment_line_id` | 发货/面单号/外部单号登记；轨迹查询由适配器写入运输节点或 `external_ref` 引用；面单回执号写 `waybill_no` | 否（如面单模板/打印次数需登记走 `shipments.remark` 或扩展 `external_ref`，不私加列） |
| `change_requests` | 既有字段 | 改地址/拦截/取消申请（平台改址按阶段门禁走 OMS 改址流程） | 否 |
| `holds` | 既有字段 | 审单/风控/异常挂起（`review` 动作产出）；释放责任按 OMS 口径 | 否 |
| `task` / `approval` / `audit_logs` | `task_kind`/`doc_ref_type`/`doc_ref_id`/`due_at`/`sla`/`origin_key` | 异常队列、审核、差异、超时升级（`task_kind` 种子见 §6.3）、虚拟库存审批、规则变更审批/审计 | 否 |
| `integration_connection` / 投递 / `import_staging_rows` / `task_runs` | 既有字段 | 平台连接（endpoint/auth_type/secret_ref/signature_tolerance_seconds/retry_max）；同步任务运行/重试/死信 | 否 |
| `party` / `addresses` | 既有字段 | 收件地址快照/退货地址引用（不建买家会员主数据） | 否 |
| `rate_table`/发票域（`customer_invoice` 等） | 既有字段 | 发票抬头快照在 `channel_order_ext.invoice_info`；开票执行归发票域 | 否 |

> 原则：实现中若确需扩列，按所属对象 spec 变更流程补，不在本 spec 私加；`sales_order_discount`（v0.1 自营用）在平台模式下不建表。

### 2.11 规则引擎扩展契约（复用全渠道 `order_processing_rule` / `rule_hit_log`）

对象/字段/DSL/幂等日志以全渠道 spec §2.4/§4.6 为唯一契约；本 spec 记录平台售卖模式下的 **`rule_type` 映射** 与 **B2C 专用条件字段/动作参数明细**。**2026-12-15 对齐后：权威白名单已合并登记到全渠道 spec §2.4.3/§4.3/§4.5/§4.6（含 `route.select_carrier` 等动作），本表仅作平台侧说明，不构成第二登记处**；后续新增字段/动作必须改全渠道 spec 白名单并补 `rule_type × action` 契约测试，禁止只改代码。

| B2C 规则诉求 | 复用的 `rule_type` | B2C 条件字段（追加白名单） | 动作 `action.type` / 参数 | 结果落点 |
|---|---|---|---|---|
| 预占前资格校验（v0.7，`R-OMNI-1`） | `validate` | 同 `review` 字段 + 只读快照（平台单多数为空）：`customer_tier`、`customer_status`、`credit_status`、`credit_available`、`credit_hold`、`payment_terms`、`po_required`、`po_present`、`contract_price_status`、`qty_rule_violation`；平台单无账户时这些字段为 `null`（规则不得假设必有值） | `allow_order` / `hold_for_validation{reason_code, required_evidence[]}` / `reject_order{reason_code}` / `require_approval{approval_type}`（契约与 fail-closed 见全渠道 §4.6.1） | `holds(hold_type='validation')` + `task` / `approval` / `rule_hit_log`；**阻断时不预占/不路由** |
| 审单/自动确认/拦截/风险 | `review` | `channel`、`shop_id`、`external_status`、`receiver_province_code`/`receiver_city_code`（脱敏地区码）、`is_stop_ship_region`（由 `delivery_restriction` 计算）、`order_amount`、`line_qty`、`item_tag`、`has_buyer_message`、`seller_flag`、`promised_ship_hours`、`is_pre_sale`、`risk_level`、`payment_status`（平台单为 `paid`）、`buyer_history_orders`（可空） | `auto_confirm` / `hold_order{reason_code, task_kind}` / `reject_order{reason_code}` / `flag_risk{level}` | `sales_orders` 确认/取消；`holds`；`task`（异常队列） |
| 拆/合单 | `split_merge` | 同上 + `warehouse_id`（可用库存仓）、`has_multiple_warehouse_stock`、`is_pre_sale`、`buyer_id_hash`（短时多单合并） | `split_order{mode ∈ never/first_fit/split_by_location, by:[item_tag/warehouse]} ` / `merge_orders{window_minutes, require_same_receiver_mask}` / `hold_for_combine` | `fulfillment_orders/lines`（`parent_line_id`/`split_reason`/`split_seq`）；`shipments`/`handling_unit`；**不改订单行** |
| 赠品/搭配 | `gift` | 同 `review` 字段 + `order_amount`、`category_id` | `add_gift_line{gift_item_id, qty, condition_ref}` / `require_combined_ship` | 履约行/包裹（赠品行标识），不新建销售订单 |
| 指定仓/门店/快递优选 | `route` | 同 `review` + `warehouse_id`/`location_id`、`carrier_id`、`is_stop_ship_region`、`distance_km`、`need_by_hours`、`item_tag`、`carrier_service_pref`（复用 `carrier_capability` 服务级别/能力/覆盖/生效期做加权匹配） | `select_warehouse{weights, candidate_locations, allow_split, fallback_location_id}` / `select_carrier{weights(cost/time/coverage/capability), candidate_carriers, exclude_carrier_ids, require_capabilities[]}` | `fulfillment_order_line.location_id`/`shipment.carrier_name`（+`carrier_id` 若复用 `external_ref`/配置映射）；`rule_hit_log` |
| 超时/改派/发货时限 | `redispatch` | `promised_ship_hours`、`ship_deadline_at`、`platform_channel`（如 `wechat_shop` 48h） | `reroute_order` / `reassign_carrier` / `cancel_and_refund` | `change_requests`；OMS 改派；`task` |
| 售后自动策略 | `after_sale` | 同全渠道 §4.5/§4.5.1 + `shop_id`、`external_order_no`、`platform_arbitration_status`、`is_logistics_intercepted`、`refund_amount`、`buyer_tier`、`return_rate`、`return_count_90d`、`warranty_status`、`disposition_suggested` | `allow_return` / `deny_return` / `route_return_location` / `refund_mode` / `require_inspection` / `allow_exchange` / `apply_return_fee` / `chargeback_deduction` / `early_refund_on_first_scan` / `assign_disposition`（参数/约束见全渠道 §4.5.1） | `channel_after_sale` 状态推进；内部退货/换货单；退款请求；费用/过账委托领域服务 |
| 对账归属（可选） | `settlement` | 同全渠道（O5） | `attribute_performance` / `split_commission` | 财务域（O5） |

**约束**：
- B2C 不得新增独立规则表或硬编码 if-else（`if channel_code == 'taobao'` 只允许出现在适配器包内部，且只做报文解析/能力差异，不承载业务策略）；违反由架构守卫扫描。
- 平台状态变化触发的内部事件仅白名单 `confirm/cancel/close/ship/complete/ignore`，在 `channel_shop.status_mapping` 配置；`rule_type='review'` 等策略动作引用该事件执行结果，禁止未知状态猜测写入。

### 2.12 单一事实审视（SSOT 审计，2026-12-15 v0.4）

与全渠道 spec §1.6 对齐：**平台接入层只做「平台事实的证据/镜像 + 映射/同步编排」；业务事实一律归既有事实对象**；镜像/投影/缓存只读可重建，不反向成为真源。

**审计发现与处置（F-E-1…F-E-8）**：

| # | 发现 | 风险 | 处置（v0.4） |
|---|---|---|---|
| F-E-1 | `channel_order_raw` 原设计单行覆盖 payload（版本号+1 但旧报文丢失） | 证据不可追溯、映射/对账争议无原始版本 | 改为**版本追加**：唯一键含 `raw_payload_version`，新报文新增行、旧行置 `superseded` 只读；映射/重映射只读最新版本（§2.4/§4.1 A3） |
| F-E-2 | `channel_inbound_event.payload` 与 `channel_order_raw.raw_payload` 都可能存完整原始数据 | 双份 PII 证据、来源混淆 | 事件表仅作**去重/信封证据**（最小化 payload/脱敏/加密），业务映射只读 `channel_order_raw`（完整快照）；两者留存/清理分别任务化；不得从事件 payload 直接建单 |
| F-E-3 | `channel_order_ext` 存平台状态/金额摘要/掩码/发票引用，易被当内部真源 | 双写/覆盖内部订单状态与金额 | 明确镜像/投影属性（`G-COE-3`）：内部状态=`sales_orders`，内部金额=`sales_orders`/财务，发票=`invoice_info` 仅引用发票域，掩码为派生展示；禁止回写 |
| F-E-4 | `buyer_id` 与全渠道会员 `member_identity` 可能双写同一平台买家 | 两个「会员真源」 | `buyer_id` 只是平台交易镜像；会员真实身份仅由全渠道 O4 在 `member_identity` 经官方绑定建立；B2C 不维护会员、不双写；如需关联走只读引用/事件 |
| F-E-5 | 商品映射同时出现在 `channel_listing`、`channel_after_sale.items_mapping`、raw 解析行 | 映射冲突/口径不一 | **`channel_listing` 为 SKU 映射唯一真源**；售后/原单解析中的 SKU 仅为历史快照证据，回填时必须校验映射表；冲突进 `task`/`mapping_status='conflict'`，不以快照反写映射 |
| F-E-6 | 平台费用摘要（ext）与 `channel_settlement_line`（账单）与财务账 | 佣金/费用多源不一致 | ext 平台费用为**下单时摘要快照**；平台费用/退款真源以 `channel_settlement_line`（平台账单证据）+ 财务域账务为准；对账差异生成 `task`（`SETTLEMENT_LINE_DIFF`），不覆盖历史摘要、不回写内部订单金额 |
| F-E-7 | `channel_after_sale.actual_refund_amount/status` 与财务退款/退货单 | 镜像与执行冲突 | 执行真源=销售退货/换货单+库存+财务退款；镜像字段只读回填（`G-CA-3`）；仅当执行完成+平台完成才 `completed`；差异进 `task`/仲裁，不伪造完成 |
| F-E-8 | `channel_listing.platform_price/last_synced_*` 与内部价表/库存 | 平台镜像污染内部价/库存 | 平台价/同步回执仅镜像；内部价=`rate_table/rate_record/pricing_determination`，库存=`inventory_*`+全渠道 ATP；同步单向（内部→平台）+ 回执，冲突人工/任务处理 |

**真源矩阵（B2C 侧写入约束）**：

| 数据/字段 | 真源（唯一写入） | 只读镜像/投影/证据 | 约束/对账 |
|---|---|---|---|
| 平台原始订单/退款单 | `channel_order_raw`（按版本 append-only） | `channel_order_ext` 摘要、异常队列视图 | 旧版本只读；映射只读最新；留存到期归档审计 |
| 平台推送/回调 | `channel_inbound_event`（去重/信封证据） | 消费 worker 读取后转 raw/业务 | 不直接建单；重复事件幂等 |
| 内部订单/金额/退货/换货 | `sales_orders(_lines)` | `channel_order_ext`（平台镜像字段）、`GET /api/ecommerce/orders` 读模型 | 禁止 ext/raw 写数量账 |
| SKU 渠道映射 | `channel_listing` | `items_mapping`/raw 解析快照（历史证据） | 映射冲突进 task；不回写主数据 |
| 库存/可售/配额 | `inventory_*` + 全渠道 `inventory_policy`/ATP | `channel_listing.last_synced_qty`（回执）、平台侧数量 | 同步单向+回执；差异任务 |
| 价格 | `rate_table/rate_record/pricing_determination` | `channel_listing.platform_price/last_synced_price` | 平台镜像只读；不回写内部价 |
| 买家身份 | 平台（外部）；如启用 O4 → 全渠道 `member_identity` | `channel_order_ext.buyer_id`（交易镜像） | B2C 不建会员身份/不双写 |
| 售后执行/退款 | `sales_orders(return/exchange)`+库存+财务域 | `channel_after_sale`（平台镜像/引用）、`cases` 工作流 | 镜像不覆盖执行；金额以财务/退货单为准 |
| 平台费用/账单 | `channel_settlement_bill(_line)`（平台证据）+ 财务账务 | `channel_order_ext.platform_*`（下单快照）、利润计算（财务域） | 差异进 task；账单确认后只读 |
| 发票 | 发票域 | `channel_order_ext.invoice_info`（状态/引用快照） | 上传平台结果回写镜像；不建发票表 |
| 店铺/授权/状态映射 | `channel_shop`（配置） | `token_expires_at` 等运行提示 | 凭据只存引用；映射变更版本+审计 |
| 规则配置/命中 | 全渠道 `order_processing_rule`/`rule_hit_log` | —（B2C 不建规则存储） | 白名单单一登记处；命中日志 append-only |

**禁止事项（守卫测试覆盖）**：①覆盖/修改已写入的 raw 版本行；②用 `channel_inbound_event.payload` 直接建单/驱动资金；③写 `channel_order_ext` 平台字段回内部订单/财务真源；④B2C 自建会员身份/价格/库存/规则/账单之外的平行表；⑤镜像状态跳过执行事实直接完成；⑥在适配器层外硬编码平台策略分支。

### 2.13 B2C/B2B 通用化收敛契约（v0.6）

> 目标：把 B2C 已实现的渠道无关能力归位到「统一订单执行层」，B2B 直销单、门店 POS、平台电商共用同一套审单/路由/履约/售后/库存/退款；B2C 模块只保留渠道接入与平台回传。判定标准：**“换一个渠道（B2B 直销单、门店 POS、平台电商、即时零售），这段逻辑还成立吗？”** 成立 → 下沉统一层；只跟某平台 API/字段/状态/时效相关 → 留渠道层。全渠道侧同口径见全渠道 spec §1.7。

#### 2.13.1 分层边界与归属

```
渠道接入层（本 spec，B2C/电商专属；O6 即时零售复用同一底座）
  channel_shop · channel_inbound_event · channel_order_raw · channel_order_ext · channel_listing
  channel_adapter_registry(SPI) · 平台状态映射 · channel_after_sale(平台售后镜像) · channel_settlement_bill(_line)
        │ 只负责：外部事实接入、幂等、映射、同步、平台回传/举证
        ▼
统一订单执行层（全渠道 spec O2/O3 + 既有领域服务，B2B 与 B2C 共用）
  审单/拆改赠/预占与挂起释放(omni_order_rule_store) → 路由与履约(omni_order_flow + omni_routing + pickup + store)
  → 取消/改址/拦截(change_requests + DeliveryChangeService) → 发货落库(单一发货服务)
  → 售后入口(omni_after_sale: 策略/预判/编排) → 执行委托领域服务
  → 库存过账(InventoryPostingService) / 退货单(sales_order_return_actions) / 零售退货(RetailReturnService)
  → 退款(财务 L1 SalesOrderRefundService) / 结算(O5)
        │
        ▼
事实与配置真源：sales_orders / fulfillment_* / deliveries / inventory_* / cases / tasks / audit_logs
                location_fulfillment_profile / inventory_policy / delivery_restriction / order_processing_rules
```

#### 2.13.2 通用化矩阵（B2C 能力 → 归属判定）

| B2C 现有能力 | 现行落点 | 判定 | 目标落点 |
|---|---|---|---|
| 规则引擎（审单/路由/重派/售后） | 全渠道 `omni_policy_service` + `rule_hit_logs` | ✅ 已通用 | 维持；B2C 只传上下文（`channel/shop_id/biz_object_*`） |
| ATP/四层库存计算/渠道库存上报 | `omni_atp_service` + `channel_inventory_sync_service` | ✅ 公式已通用；取价待收敛 | 上报编排留渠道层；取价接内部价表（`C-E-8`） |
| 门店履约档案/库存策略 | `omni_profile_service` / `omni_policy_service` | ✅ 已通用 | 维持 |
| 停发区域/承运商限制 `delivery_restriction` | `channel_*` 建表（`v589`），`omni_routing_service` 已消费 | ✅ 已是准通用 | 契约升级为**共享配送限制配置**（表/迁移不动，B2B 审单/路由同样读） |
| 审单/拆合单/赠品/预占与挂起释放 | `channel_rule_service` | ⚠️ 应下沉通用 | 上移 `omni_order_rule_service`；`channel_rule_service` 仅薄兼容壳（`C-E-1`） |
| 履约计划/拆仓分配 `plan_fulfillment` | `channel_rule_service` | ❌ 二套路径 | 改为委托 `intake_order→route→dispatch`；删 first_fit/`warehouse_stock`（`C-E-2`） |
| 取消/改址/拦截/缺货协同 | `channel_order_change_service` | 🟡 编排可通用、入口应统一 | 统一 `change_requests` + 改派域；本模块只做平台事件适配/回传/幂等（`C-E-6`） |
| 电子面单/多包裹/轨迹/隐私号 | `channel_waybill_service` | 🟡 拆两层 | 取号/回传/轨迹/隐私号留渠道层；`deliveries/shipments` 落库收敛单一 writer（`C-E-5`） |
| 售后统一入口/策略/验货/退款/平台协同 | `omni_after_sale_service` | 🟡 入口策略通用、执行层必须改委托 | 执行全部委托领域服务（`C-E-3`）；case 状态走 `CaseService`（`C-E-4`） |
| 店铺/授权/原始单/货品映射/订单扩展 | `channel_*` | ✅ 渠道集成底座（不只 B2C） | 维持，归渠道集成域；O6/O4/O5 复用同一底座 |
| 平台状态映射/平台售后镜像/平台账单（P2） | spec §3.1/§3.5/§3.6 | ✅ 渠道专属 | 维持；只记录+对账，不回写内部事实（P2 设计前置约束见 §3.5/§7.3） |
| 读模型/异常队列 | `channel_exception_service.orders` + `omni_order_view` | ⚠️ 应统一 | 并入 `omni_order_view`，异常统一 `tasks`/异常中心（`C-E-7`） |

#### 2.13.3 收敛项清单（现状证据 → 风险 → 处置）

| 编号 | 现状（v0.6 审计证据） | 风险 | 处置与验收 |
|---|---|---|---|
| `C-E-1` | 审单/预占释放落在 `channel_rule_service.py`（`review_order` / `release_order_locks` / `release_hold`），而全渠道 `omni_order_flow_service.py` 反向 import 它 | 依赖方向错位：B2C 改字段/语义会直接伤 B2B；模块归属与 domain 不符 | 抽出 `omni_order_rule_service.py` 承接；`omni_order_flow` 改依赖新模块；`channel_rule_service` 保留同名薄壳（无 SQL、仅转发、标注 deprecated）；守卫 `G-GEN-1` |
| `C-E-2` | `plan_fulfillment` 用传入 `context.warehouse_stock` 自算 first_fit 并直插 `fulfillment_order_lines`，绕过 `location_fulfillment_profile`/`inventory_policy`/ATP/5 维打分，与 `intake_order` 并行 | 二套路由：可能绕过停发/产能/ATP，承诺失真或超卖；计划与路由结果不一致 | 改为门面委托 `OmniOrderFlowService.intake_order→OmniRoutingService.decide→dispatch_after_route`；删除自有分配与 `warehouse_stock` 依赖；路由结果可回溯 `rule_hit_log`/`decision_key` |
| `C-E-3` | O3 `__create_return_order`/`__create_retail_return`/`__post_inbound` 直写 `sales_orders(return)`、`retail_returns`、`inventory_balances`/`inventory_transactions`；`refund_port` 在 `server.py` 未注入，退款停在 `pending_l1` | 第二套退货/过账/退款写法：绕过 B2B 退货 BO 动作（价格复制 R-RET-11、金额重算、退货量守卫）、`RetailReturnService` 校验与 `InventoryPostingService` 过账校验；财务 L1 未闭环（假完成） | 分别委托 `sales_order_return_actions`（线上原单）/`RetailReturnService`+`retail_return_posting`（POS 原单）/`InventoryPostingService`（过账）/`SalesOrderRefundService`（并补 `server.py` 注入 `refund_port`）；守卫 `G-GEN-2`；验收含金额/守卫一致、L1 真实回执、重复请求幂等 |
| `C-E-4` | O3 的 case 状态/快照全部写 `audit_logs`（`after_sale_*`/`omni.after_sale.*`），`case_types` 已种但未驱动 `CaseService` 状态机/动作链 | 第二套 case 状态机：`cases.status`、`case_actions` 与 `audit_logs` 快照可能不一致，跨端工作流看不到 | case 状态与动作迁 `CaseService`（`case_types` 驱动 stages/allowed_action_codes）；`audit_logs` 仅事件/审计载荷；GET 聚合改读 `cases`+动作链，保留事件投影兼容 |
| `C-E-5` | `channel_waybill_service` 自己 INSERT/UPDATE `deliveries`，`omni_order_flow_service` 也写 `deliveries` | `deliveries`/`shipments` 双 writer：状态/包裹号/签收口径可能打架 | 唯一发货落库服务承担全部写入；`channel_waybill_service` 只做平台取号/打印/回传/轨迹/隐私号；架构扫描断言单 writer |
| `C-E-6` | `channel_order_change_service.cancel_order` 自行写状态机+holds+走 `ChannelRuleService.release_order_locks`，与 OMS `change_requests`/改派域并行（改址/缺货已复用共享服务） | 取消/拦截双轨：库存释放与履约/退款时序可能不一致，B2B 取消能力无法复用 | 平台取消/改址事件统一转 `change_requests` + 订单生命周期/改派服务；本模块保留平台事件映射、回传与幂等；守卫 `G-GEN-5` |
| `C-E-7` | B2C 订单读模型在 `channel_exception_service.orders`，全渠道为 `omni_order_view`；异常任务部分直写 `tasks` | 两套读模型/异常筛选口径，权限/数据范围不一致 | 订单投影并入 `omni_order_view`；异常统一 `tasks` + 异常中心读模型；旧 API 保留兼容壳并标 deprecated |
| `C-E-8` | `channel_inventory_sync_service._resolve_price` 用 `listing.platform_price`/ratio；`internal_price` 仅测试注入，未接内部价表 | 渠道/B2B 两套价格口径；测试参数可绕过真实取价 | 取价接统一取价/`rate_table`/`rate_record`/`pricing_determination`；移除 `internal_price` 测试注入路径；`platform_price` 仅镜像 |
| `C-E-9` | 统一入口 `OmniOrderFlowService.intake_order` 只经 `/api/omni` 暴露；B2B 原生销售单确认/审核动作未挂接（B2B 默认审单/路由/重派规则已种） | B2C 走规则引擎/B2B 仍走旧路径：双轨审单、规则命中不可见、无法统一指标 | B2B 原生确认/审核动作调用 `intake_order(channel='b2b')`；校验默认规则命中并可回溯 `rule_hit_log`；未命中 fail-closed 进异常 task |

#### 2.13.4 执行层委托契约（本模块禁止直写）

| 动作 | 必须调用 | 禁止直写对象 |
|---|---|---|
| 退货单/换货单（线上原单） | `sales_order_return_actions`（BO 动作 + 金额/价格复制/守卫） | `sales_orders`、`sales_order_lines` 直接插入/改金额 |
| 门店原单退货（POS） | `RetailReturnService` + `retail_return_posting` | `retail_returns` 直接插入 |
| 验货回补/隔离/报损 | `InventoryPostingService` | `inventory_balances`/`inventory_transactions` 直接改/插 |
| 退款请求/执行 | `SalesOrderRefundService`（财务 L1，`refund_port` 必须接线） | 自行改退款状态制造完成假象 |
| case 状态/动作 | `CaseService`（`case_types` 驱动） | 仅以 `audit_logs` 快照充当状态真源 |
| 履约计划/路由 | `OmniOrderFlowService.intake_order` + `OmniRoutingService` | 自算分配/直写 `fulfillment_orders(l)ines` |
| 取消/改址/拦截 | `change_requests` + `DeliveryChangeService`/改派服务 | 自写取消状态机/holds/释放预占 |
| 发货/包裹/轨迹落库 | 统一发货落库服务 | 自写 `deliveries`/`shipments` |
| 价格/改价 | 统一取价/价表真源 | 以 `listing.platform_price` 驱动内部结算 |

#### 2.13.5 架构与 SSOT 守卫（`G-GEN-1..7`，测试覆盖）

1. `G-GEN-1` 依赖方向：`omni_*` 不得 import `channel_*`；渠道无关能力只归统一执行层；`channel_rule_service` 兼容壳无 SQL/分支逻辑且标注 deprecated。
2. `G-GEN-2` 禁止直写事实表：本模块服务/适配器不得 INSERT/UPDATE `deliveries`/`shipments`/`sales_orders(return/exchange)`/`retail_returns`/`inventory_balances`/`inventory_transactions`/退款状态/case 状态。
3. `G-GEN-3` 路由单一入口：仅 `intake_order→decide→dispatch_after_route` 一条路由/履约计划路径；禁止 second first_fit 分配。
4. `G-GEN-4` 发货单一 writer：`deliveries`/`shipments` 全库唯一写入方。
5. `G-GEN-5` 取消/改址单一编排：`change_requests`/改派为唯一事实入口。
6. `G-GEN-6` 读模型单一：全渠道订单读模型唯一为 `omni_order_view`；渠道层只做平台镜像投影。
7. `G-GEN-7` 价格单一：内部结算只读内部价表/统一取价结果；平台价仅镜像；禁止测试参数替代取价真源。

> P2 前置约束（与 §3.5/§7.3 一致）：`channel_after_sale` 只做**平台售后镜像 + SPI 举证**，统一售后策略/验货/执行永远由 O3 承接；`channel_settlement_bill(_line)` 只进财务域对账/利润输入，不在 B2C 侧建第二套账务或利润算法。

---

## 3. 状态映射与关键规则

### 3.1 平台状态 → 内部事件映射（`channel_shop.status_mapping`）

结构（JSON）：

```json
{
  "_version": 1,
  "map": {
    "WAIT_BUYER_PAY": {"internal_event": "ignore", "active": true, "remark": "未付款单仅落 raw，不建销售单"},
    "WAIT_SELLER_SEND_GOODS": {"internal_event": "confirm", "active": true, "remark": "已付款待发货 → 确认订单并进入履约"},
    "SELLER_SEND_GOODS": {"internal_event": "confirm", "active": true, "remark": "部分发货场景保持/幂等"},
    "SELLER_SENT_GOODS": {"internal_event": "ship", "active": true, "remark": "已发货 → 回写物流/履约"},
    "TRADE_SUCCESS": {"internal_event": "complete", "active": true, "remark": "交易成功 → 签收/完成"},
    "TRADE_BUYER_SIGNED": {"internal_event": "complete", "active": true, "remark": "已签收"},
    "TRADE_CLOSED": {"internal_event": "cancel", "active": true, "remark": "已关闭 → 取消订单并释放预占"},
    "TRADE_CLOSED_BY_TAOBAO": {"internal_event": "cancel", "active": true, "remark": "平台关闭"}
  }
}
```

规则：
1. `internal_event` 白名单：`confirm`（确认/进入履约）、`ship`（已发货回写）、`complete`（完成/签收）、`cancel`（取消并释放）、`close`（关闭已完成/无需处理）、`ignore`（仅留档不驱动）。
2. **未命中映射或 `active=false`**：不猜测；事件转 `failed` + 异常 `task`（`STATUS_UNMAPPED`），并保留 raw/证据；人工补映射后可 `replay`。
3. **幂等/乱序**：映射执行按订单幂等（状态机只允许向前或同态返回成功）；同一销售单收到更早 `occurred_at` 的事件 → `ignored` 留痕；重复事件返回已有结果。
4. **映射变更**：`_version+1`、审计前后快照；不影响已落 `sales_orders` 的历史状态与快照；变更后重放 raw 需显式 `remap`（不自动重跑）。
5. **平台特有硬约束**：如微信小店发货信息管理（支付后资金冻结，须上传发货信息并在确认收货后结算）作为适配器能力标记（`capabilities.shipment_notify_required=true`），由发货回传任务保证；平台 48h 发货时限写入 `channel_order_ext.ship_deadline_at` 并进入超时监控。

### 3.2 审单/拦截/拆合单处理顺序（确定性）

1. 订单映射成功后先落 `sales_orders`（初始状态按销售域契约，`channel='ecommerce'`）并写 `channel_order_ext`；
2. **`validate` 预占前资格校验（v0.7，`R-OMNI-1`，全渠道 §4.6.1）**：按 `priority ASC, id ASC` 评估 `validate` 规则（只读账户/信用/PO 快照；平台单无账户字段为 `null`，不得假设必有值）：
   - 平台售卖默认（租户未配置任何 `validate` 规则）→ 不阻断，写 `rule_hit_log(is_matched=0, outcome='skipped', rule_id=0, rule_version=0)` 后进入下一步；
   - `allow_order` → 继续；
   - `hold_for_validation` → 写 `holds(hold_type='validation')` + `task`（`reason_code`/`required_evidence[]`），补齐证据并由领域服务解除后重跑 `validate`；
   - `require_approval` → 写 `approval` + `task`，审批通过前保持挂起；
   - `reject_order` → 委托领域服务取消/关闭订单（本模块不直写状态），回传平台（适配器）；
   - **凡 `validate` 阻断时不得进入预占与路由**；匹配到 `validate` 规则但求值缺字段/异常 → `RULE_FIELD_MISSING`，按 `default_action`（缺省 `hold_for_validation`）处理，不静默放行；
3. 评估 `review` 规则（按 `priority ASC, id ASC`，`stop_on_match`）：
   - `reject_order` → 取消订单/不履约，回传平台（适配器），释放预占；
   - `hold_order` → 写 `holds`（原因/责任人/SLA）+ `task`（异常队列），释放责任遵循 OMS 挂起口径；人工释放后再进下一步；
   - `auto_confirm` / 默认通过 → 确认订单（触发库存硬锁/预占）；
4. 预占（全渠道 ATP 锁服务）：支付已成功的平台单直接硬锁；若 ATP 不足 → `ATP_INSUFFICIENT` 挂起 task（可选自动调拨/拆单/取消退款，按规则配置）；
5. 评估 `split_merge`/`gift`/`route` 规则：生成 `fulfillment_orders/lines`（选仓/选店）与拆合单血缘；合单只改履约组织（`handling_unit`/`shipments` 包裹层），**不新建销售订单、不改订单行**（D-E18）；路由调用 `omni_routing_service`（`R-OMNI-9` 的 `candidates`/`excluded_best`/`decision_cost_gap` 由路由服务返回并写 `rule_hit_log.action_result`，本模块不自行计算分数）；
6. 交 OMS 履约；后续发货/签收/取消事件走状态映射更新 `sales_orders` 履约状态与库存/财务事实。

**预售单（`channel_order_ext.is_pre_sale=true`）**：审单不得直接释放为可发；按 `pre_sale_ship_at` 与 OMS 发货计划（`sales_order_schedules`/backorder）在预售窗口释放履约，或按规则拆分现货/预售行（`split_merge`，履约行血缘）；定金/尾款/平台支付状态镜像不重复收款；预售缺货/延期按规则挂起或取消退款；平台预售规则（最晚发货时间、定金不退等）以平台侧为准并在 `channel_after_sale` 处理售后。

**前置条件缺失**：商品映射缺失（`ITEM_MAPPING_MISSING`）、地址解密失败（`ADDRESS_DECRYPT_FAILED`）、未知状态（`STATUS_UNMAPPED`）、库存不足（`ATP_INSUFFICIENT`）一律进异常 `task`（带 `raw_id`/`sales_order_id`/原因码），不得跳过或伪造字段。

### 3.3 库存/价格同步与防超卖口径（P1）

**同步对象**：`channel_listing`（平台 SKU ↔ 内部 SKU）；同步只做「镜像投影 + 回执」，不是第二本库存账（D-E17）。

**可售上报公式（唯一口径，复用全渠道 ATP 服务）**：

```
# 唯一计算在 omni_atp_service（全渠道 spec §4.1），本模块只传 listing_override：
res = omni_atp_service.query(
    channel='ecommerce', location, item,
    listing_override={
        'safety_stock_buffer': channel_listing.safety_stock_buffer,
        'off_shelf_threshold': channel_listing.off_shelf_threshold,
        'stock_sync_mode': channel_listing.stock_sync_mode,
        'virtual_stock_qty': channel_listing.virtual_stock_qty,
        'fixed_virtual_approval_id': channel_listing.fixed_virtual_approval_id
    })
platform_report_qty = res.platform_report_qty   # = max(0, atp_report_channel − safety_stock_buffer)，再按审批 virtual 上限封顶
off_shelf_threshold = res.effective_off_shelf_threshold  # listing 优先，否则 inventory_policy.off_shelf_threshold_qty
否则（stock_sync_mode='manual'）不自动推送，仅人工触发
```

- **阈值下架**：`platform_report_qty < off_shelf_threshold`（由 ATP 服务返回的有效阈值）→ 生成 `task(channel_off_shelf)`，适配器执行平台下架/停售；回补后可按阈值自动恢复上架（由任务/适配器能力决定，不静默）。
- **推送时机**：库存变动事件（订单预占/扣减/取消/退货回补/盘点调整/调拨）+ 定时对账（默认 5–10 分钟增量，全量按日）；同一 SKU 合并防抖；批量推送（适配器批量接口/限流退避）。
- **冲突与失败**：平台返回错误/限流 → `sync_status='failed'`、`last_error` 记录、重试（退避，最大次数进死信 task）；平台价格/库存回读不一致 → 差异 task，不自动强制覆盖（人工/审批）。
- **超卖防线**：①账户级共享库存池（`inventory_*` 唯一）；②预留原子扣减（下单软/硬锁，TTL）；③缓冲（全局 `inventory_policy.sync_buffer_qty` + listing `safety_stock_buffer`）；④阈值下架；⑤大促渠道配额（`inventory_allocation_rules` + `inventory_quota_ledger`，P1）；⑥同步延迟监控告警（最后成功同步时间）。
- **价格同步**：`price_sync_mode='manual'`（默认仅镜像）；`follow_rate_table` 取内部取价结果（渠道因子/价表）；`ratio` 按 `price_ratio`；变更写 `last_synced_price` 回执；冲突不覆盖内部价（价格真源在内部价表/平台后台，按策略单向推送）。

### 3.4 停发/快递优选（P1）

- 审单/路由前由服务查询 `delivery_restriction`（按收货地区码、承运商、当前时间有效）得出 `is_stop_ship_region`、`blocked_carrier_ids` 作为规则条件字段；
- `route`（快递优选）：硬排除被停用/不可用承运商，再复用 `carrier_capability`（`carrier_name/service_level/capability/effective_from/to/status`，全渠道 spec §2.6）+ `carrier` 基础信息 + 路线/重量/成本参数，按配置权重（成本/时效/覆盖/能力匹配如冷链/大件/拦截/电子面单）打分选承运商与产品；无可用承运商 → 不自动发货，生成 `task`（人工选择/换仓/延迟/取消）；面单取号失败重试，连续失败升级；
- 停发区域不自动取消已发货订单；仅影响新单审单与选快递；`stop_ship` 可选配置为 `hold_order` 或 `cancel_and_refund`（规则动作，默认 `hold_order`）。

### 3.5 售后策略与执行口径（P2）

- 平台售后事件 → `channel_inbound_event` → 适配器写/更新 `channel_after_sale`（按 `external_after_sale_no` 幂等）→ 触发全渠道 `after_sale` 策略（§2.11）：
  - `refund_only`：策略校验（金额阈值/窗口/是否已发货）→ 小额自动同意（`auto_approve` 参数/阈值在规则 action params）→ 调用平台退款 API 或内部退款请求（财务 L1）→ 回写 `refund_request_ref`/`actual_refund_amount`；
  - `return_refund`：策略给出退货地址路由（默认 `channel_shop.default_return_location_id` 或就近仓/委外仓，按规则）→ 生成 `sales_orders(return)`（线上原单）→ 库存回补/验货/隔离（复用全渠道/OMS）→ 确认收货后退款（平台 API/财务请求）→ `completed`；
  - `exchange`：退货单 + 替换单（G7：`replacement_of_order_id`、`exchange_mode`），差价走 credit/debit memo；
  - `reship`（补发）：以换货/新履约行方式处理（不重复收款，走 OMS 履约与库存扣减）；策略是否允许按规则配置。
- **退款拦截物流**：已发货未签收且平台支持拦截时，`logistics_intercept_status` 记录 `requested/succeeded/failed`；失败则走退货回收/拒收流程；拦截请求幂等、结果回写；
- **平台时限/仲裁**：`platform_deadline_at` 超时前提醒、超时后生成高优 `task`（`omni_arbitration`/`case_type='omni_arbitration'`）；仲裁结果写 `arbitration_status` 与审计；
- **不变量**：`channel_after_sale` 只是镜像；金额/库存/退款/换货事实均在 `sales_orders`、`inventory_*`、财务；镜像 `completed` 必须由内部执行完成（退货单/退款请求/平台退款结果）驱动。
- **退货物流、收货登记与举证**：平台售后退货单号/寄出时间/收货时间落 `channel_after_sale`（`return_tracking_no/return_shipped_at/return_received_at`），并与内部退货单 `deliveries/shipments` 引用对齐；平台要求上传举证材料时，经适配器 `submit_after_sale_evidence` 上传并保存 `platform_evidence_refs`（不存二进制；受平台时限，超时进 `channel_after_sale_deadline` task）；上门取件/退货面单经适配器 `get_return_label`（能力不支持则提示用户自行寄回并登记单号）；未登记寄出/无物流不进入验货完成；退货入库/验货仍复用全渠道 BORIS 流程。
- **售后精细化扩展（v0.7，`R-OMNI-7`，动作契约见全渠道 §4.5.1）**：
  - 平台售后入口不变（`channel_after_sale` 镜像 + `cases(case_type='omni_after_sale')` 统一入口）；策略动作由全渠道 `after_sale` 规则执行，本模块只提供平台字段与事件、执行平台 API；
  - **可退窗口/数量上限**：平台规则与内部策略取**更严者**；条件字段用 `days_since_delivered`、`buyer_tier`、`item_tag`、`return_rate`、`return_count_90d`、`warranty_status`、`disposition_suggested`（只读快照）；
  - **退货费/扣款**：`apply_return_fee`、`chargeback_deduction` 需有验货/平台举证证据（`platform_evidence_refs`），无证据拒绝（`AFTER_SALE_CHARGEBACK_NO_EVIDENCE`）；超阈值进 `approval`；资金动作委托财务域，本模块不建费用/扣款流水；
  - **首扫即退**：`early_refund_on_first_scan` 仅由承运商首扫事件/平台状态触发，必须满足 `max_amount`/`max_rate`/`require_risk_pass`，不满足回落「收货后退款」（`AFTER_SALE_EARLY_REFUND_BLOCKED`）；退款仍执行原路/平台退款 API；
  - **处置映射**：`assign_disposition` 只表达处置意图（`restock/refurbish/quarantine/scrap/return_to_vendor`），由全渠道委托 `InventoryPostingService` 过账，本模块不直接回补库存；
  - **warranty**：平台支持保修/质保类售后时，`warranty_status` 由只读快照提供（无数据为 `none`），规则可放开窗口/免退货费；`replace-and-refund` 仍走退货单 + 替换单（G7），不新增单据类型。
- **PII**：售后原因/描述可能含客户信息，展示与导出遵循 PII 掩码；不得写日志明文。
- **与全渠道售后入口的契约衔接**：`channel_after_sale` 为来源镜像；全渠道 `cases(case_type='omni_after_sale')` 的 `source_object_type='channel_after_sale'`、`source_object_id=channel_after_sale.id`、`external_ref=(shop_id:external_after_sale_no)`；统一幂等键 `(shop_id, external_after_sale_no)`（平台侧）与 `sales_return:{id}:refund:{seq}`（执行侧退款）；事件 `channel.after_sale.synced` 由全渠道售后服务消费并驱动策略判定（`rule_type='after_sale'`），本模块不重复实现售后策略。

### 3.6 平台账单对账与利润口径（P2，财务联合）

- 导入：适配器（或文件导入）生成 `channel_settlement_bill` + `channel_settlement_line`；重复账单按 `(shop_id, bill_no)` / `source_file_hash` 幂等；字段归一说明写 `raw_json`。
- 匹配（§2.9.2）：`matching` → `matched` / `difference`；每条差异生成 `task`（含账单行、原因、责任人、SLA）；允许人工标注 `ignored`（有原因+审计）或修复后重跑匹配（仅未确认批次）。
- 财务确认：`confirmed` 后只读；后续修正走新批次+冲正任务；凭证/总账/税务由财务域生成，本模块只提供账单事实与匹配结果。
- 利润口径（财务确认后计算，不落本模块新表）：订单/SKU 利润 = 订单收入 − 商品成本 − 平台佣金 − 推广费（分摊） − 退款摊销 − 物流/面单成本（如有）；口径文档由财务域输出，本 spec 只要求 `sales_order_id`/`sales_order_line_id`/`item_id` 可关联。

### 3.7 发票上传、隐私号续期与合规时效（P1/P2 补充）

- **平台发票上传（与发票域协同）**：发票域按订单/售后完成开票后（不新建发票表，复用发票域对象与 `channel_order_ext.invoice_info` 快照/状态引用），生成 `task(channel_invoice_upload)` → 适配器 `upload_invoice(shop, invoice_ref, sales_order_id)`（能力声明 `invoice_upload`；不支持则仅登记/线下处理并记录说明）→ 回写 `invoice_info.status/ref`、`uploaded_at`；幂等键 `(shop_id, external_order_no, invoice_no)`；失败重试/进 task；发票红冲/作废按平台能力走重传。
- **平台隐私号/地址密文续期**：平台隐私号/地址密文有有效期（`privacy_number_expires_at` 可由适配器事件/查询回填 `channel_order_ext` 备注或扩展字段，不新增表字段以适配器 DTO 返回为准）；临期/过期前生成 `task(channel_privacy_number_expiry)`；打单/配送前校验有效，过期则调用适配器 `refresh_privacy_number`（能力不支持则引导人工在平台续期并记录）；隐私号明文不落日志、不长期保存（刷新后按 PII 口径处理）。
- **揽收超时/虚假发货风险**：面单已取号但超过配置时限未揽收/轨迹无更新，或 `ship_deadline_at` 临近/超时 → 生成 `task(channel_collection_overdue)` / `task(channel_false_shipment_risk)` 并预警；回传/揽收成功后关闭；考核指标（虚假发货风险数、揽收超时率、48h 发货达成率）进 KPI。

---

## 4. 关键旅程

### 4.1 旅程 A：平台订单接入（推送 + 轮询，P0）

| 步 | 动作 | 对象/服务 | 幂等/失败处理 |
|---|---|---|---|
| A1 | 平台推送回调 | `POST /api/ecommerce/inbound/{channel_code}/{shop_key}`（适配器验签、归一化）→ 写 `channel_inbound_event` | 唯一 `(shop_id, external_event_id)`；重复直接返回 200 已受理；验签失败拒绝并审计；接口快速返回，异步消费 |
| A2 | 轮询补偿 | 定时任务（`sync_config.pull_interval_sec`/`backfill_days`）按游标拉单/售后/退款 → 写 `channel_inbound_event` 或直接写 raw（批量） | 游标/批次幂等（`fetch_batch_no`）；平台限流退避；轮询与推送并发时按 raw 唯一键去重 |
| A3 | 拉取订单详情并落 raw | 适配器 `fetch_order_detail` → `channel_order_raw`（`raw_type='order'`，`parse_status='received'`；每次报文变化新增版本行） | 唯一 `(shop_id, raw_type, external_order_no, raw_payload_version)`；新版本追加 + 旧版本 `superseded` 只读；映射只读最新版本；不改数量账 |
| A4 | 商品映射校验 | 校验 `items`/`channel_listing`（`mapping_status`/`publish_status`） | 缺映射/停用/冲突 → `parse_status='rejected'`、`error_code='ITEM_MAPPING_MISSING'` → 异常 `task`（人工补映射后 `remap`） |
| A5 | 地址解密/脱敏 | 适配器 `decrypt_address`（PII 权限+用途+审计），生成订单地址快照；`channel_order_ext` 存密文引用与掩码 | 解密失败 → `rejected` + `ADDRESS_DECRYPT_FAILED` task；明文只在履约必要范围使用，不落日志 |
| A6 | 转内部销售单 | 映射服务校验幂等键 `(tenant_id, order_source, source_order_no)`：不存在则创建 `sales_orders(channel='ecommerce', order_source=渠道码/店铺键, source_order_no=平台单号)` + 行；存在则复用并更新 ext | 重复推送不重复建单；数量/金额以 raw/平台单为准写入一次；映射成功 `parse_status='mapped'`、回填 `sales_order_id` |
| A7 | 写扩展 | 创建/更新 `channel_order_ext`（`shop_id/external_order_no/external_status/promised_ship_at/ship_deadline_at/...`） | `sales_order_id` 唯一；状态镜像更新不覆盖内部执行状态 |
| A8 | 状态映射推进 | 按 `status_mapping` 将 `external_status` 转内部事件（confirm/cancel/close/ship/complete），复用销售域动作 | 未知状态 → `failed` + `STATUS_UNMAPPED` task；乱序旧事件 `ignored`；重放按订单幂等 |
| A9 | 入库与后续 | 文档/订单进入审单（§3.2）；取消/关闭释放预占；未支付单（`WAIT_BUYER_PAY` 等）默认只落 raw 不建单（映射 `ignore`），避免未付款占库存 | 失败/异常总览见 `GET /api/ecommerce/exceptions` |

### 4.2 旅程 B：审单/拦截/拆合单/赠品/路由（P1）

1. 订单确认后，按 `review` → 预占 → `split_merge`/`gift`/`route` 顺序评估（§3.2）；
2. 规则命中写 `rule_hit_log`（`trace_key` 如 `sales_order:{id}:review`）；`hold_order` 写 `holds` + `task`（异常队列，含原因码与 SLA）；
3. 拆单：按仓/品类/预售拆分 `fulfillment_orders/lines`（`split_reason`/`parent_line_id`）；合单：同一买家短时多单合并到同一 `handling_unit`/`shipment` 包裹，或合并生成履约批次（不建新销售订单、不改订单行）；
4. 赠品：生成赠品履约行/包裹（`is_gift` 标识可用订单行类型/备注），不重复计价、不新建销售单；
5. 路由：`route` 规则选仓/选承运商；停发区域/承运商不可用由 `delivery_restriction` 过滤；无可选仓/承运商 → `hold_order`/task，不静默发货；
6. 所有动作均不改订单数量账（除取消/退款等显式销售动作）；失败回滚并记 `rule_hit_log(outcome='blocked')`。

### 4.3 旅程 C：库存/价格同步与电子面单/发货回传（P1）

| 步 | 动作 | 对象/服务 | 幂等/失败处理 |
|---|---|---|---|
| C1 | 库存变化事件/定时触发 | 订单预占/扣减/取消/退货回补/盘点调整 → 生成同步任务 | 合并防抖（同 SKU 窗口内合并）；任务 `run_key` 幂等 |
| C2 | 计算平台可售 | `omni_atp_service.query(channel='ecommerce', ..., listing_override={...})` → 返回 `platform_report_qty` 与有效下架阈值（服务内一次算完，§3.3） | 同步只读库存事实，不建第二本库存、不重写公式；`sync_status` 更新 |
| C3 | 阈值下架判断 | `platform_report_qty < off_shelf_threshold` → `task(channel_off_shelf)` → 适配器下架/停售 | 下架失败重试/告警；恢复上架不静默（走任务或明确策略） |
| C4 | 推送库存/价格 | 适配器 `update_stock`/`update_price`（批量、限流退避、幂等键含 `shop_id+sku+version`） | 失败 `sync_status='failed'` + `last_error`，退避重试，超次数死信 task；平台回读不一致 → 差异 task |
| C5 | 打单/取号 | 路由选定承运商后，适配器 `create_waybill`（面单账号来自 `channel_shop.waybill_account_ref`）→ 回执 `waybill_no`/`external_ref` 写 `shipments`/`deliveries`；打印次数/模板引用记备注或引用 | 取号失败重试/换承运商（若规则允许）；重复取号幂等（同 `shipment_id` 不重复生成面单） |
| C6 | 发货回传与合规监控 | 交接完成（`shipments` 出库/交接）→ 适配器 `notify_shipment`（含一单多包：每个 `handling_unit`/包裹一个 `shipment` 回传）→ 回写 `channel_order_ext.external_status`；面单取号后监控揽收与轨迹 | 幂等键 `(shop_id, shipment_no)`；失败重试进 task；微信小店等需上传发货信息的能力由适配器标记保证；超 `ship_deadline_at` 前预警/超时升级；已取号超时未揽收/轨迹停滞 → `channel_collection_overdue` / `channel_false_shipment_risk` task 与考核（§3.7） |
| C7 | 轨迹/签收 | 适配器 `get_logistics_track` 定时拉取 → 运输节点/签收状态登记（引用 `shipments.external_ref` 或写标准轨迹，不建新表）→ `complete` 状态映射 | 轨迹异常（超时未更新/退回/拒收）生成 `task`；签收完成触发销售完成（按映射） |

### 4.4 旅程 D：平台售后闭环（P2）

| 步 | 动作 | 对象/服务 | 幂等/失败处理 |
|---|---|---|---|
| D1 | 售后事件接入 | 推送/轮询 → `channel_inbound_event` → 适配器拉取售后详情 → `channel_order_raw(raw_type='refund')` + `channel_after_sale`（按平台售后单号幂等） | 重复事件不重复建售后镜像；状态镜像只向前；平台状态未知挂起 task |
| D2 | 关联原单与行映射 | 按 `external_order_no` 找 `channel_order_ext`/`sales_orders`；校验 `items_mapping` | 原单找不到/映射缺失 → 差异/异常 task；金额超可退 → task |
| D3 | 售后策略与执行 | 全渠道 `after_sale` 规则（§2.11、§3.5）：自动同意/拒绝/退货地址/退款方式/验货/换货；执行生成 `sales_orders(return/exchange)` 或仅退款请求 | `external_after_sale_no` 幂等；重复回调返回已有执行单；策略拒绝需带码并回传平台/客服 |
| D4 | 退货收货与库存 | 按退货地址路由入库；仓库/门店验货；可售回补/待检隔离/报损（复用库存域）；`internal_return_order_id` 回填 | 退货单幂等；库存回补遵循 `inventory_policy`（刷新 ATP）；验货失败走仲裁 |
| D5 | 退款/拦截/换货补发 | 仅退款/退货退款：调用平台退款 API 或财务 L1 退款请求，回写 `refund_request_ref`/`actual_refund_amount`；已发货拦截 `logistics_intercept_status`；换货/补发生成替换单/履约行 | 幂等键 `after_sale_case_id/sales_order:{id}:refund:{seq}`；失败重试/挂 task；不重复退款 |
| D6 | 平台时限/仲裁 | 监控 `platform_deadline_at`；超时/买家申请平台介入 → `omni_arbitration` case + task 升级；仲裁结果写 `arbitration_status` + 审计 | 时限提醒/升级可见；不静默关闭；强制执行结果留证 |
| D7 | 完成 | 内部执行完成 + 平台状态完成 → `channel_after_sale.status='completed'` | 镜像完成必须由执行事实驱动（`G-CA-1`） |

### 4.5 旅程 E：平台账单导入与对账（P2）

1. 定时/手工触发账单拉取（适配器 `list_settlement_bills`/`download_bill_detail`）或文件导入 → `channel_settlement_bill` + `channel_settlement_line`（`(shop_id, bill_no)`/文件哈希幂等）；
2. 启动匹配（`matching`）：按 §2.9.2 匹配订单/售后/费用；差异行 `match_status='difference'` + `diff_reason` + `task_id`；
3. 人工处理差异任务（补单/标注 ignored 带原因/修复映射）→ 重跑匹配（仅未确认批次）；
4. 无差异/差异闭环 → 批次 `matched` → 财务确认 `confirmed`（权限 `channel_settlement_bill:confirm`，确认后只读）；
5. 利润/凭证/总账由财务域基于账单事实与成本数据生成；本模块不写财务分录。

### 4.6 数据保留与性能

- 同步一律异步（集成投递/`task_runs`/队列），禁止请求内同步逐单调用平台 API；批量分页 + 增量 + 游标 + 退避重试 + 死信；单平台峰值目标写入 O0 基线，P0 压测验证。
- raw/event/payload 留存默认 180 天（可配，`channel_shop.sync_config` 或租户配置）；到期归档/清理任务需审计；PII 密文按平台协议与个保法最小化留存。

---

## 5. 权限、PII、审计与数据范围

### 5.1 新增权限码

| 对象 | 权限码 | 说明 |
|---|---|---|
| `channel_shop` | `channel_shop:read/create/update/delete` + 动作 `channel_shop:activate/disable` | 删除仅允许草稿且无引用（restrict）；token/凭据不可读明文 |
| `channel_inbound_event` | `channel_inbound_event:read/replay` | 只读 + 重放（重放需权限且审计） |
| `channel_order_raw` | `channel_order_raw:read/remap` | 只读证据 + 重新映射（审计） |
| `channel_order_ext` | `channel_order_ext:read/update` | 只允许更新备注/旗帜等非执行字段（执行状态由服务写） |
| `channel_listing` | `channel_listing:read/create/update/delete` + 动作 `channel_listing:sync` | 映射维护与手工同步触发 |
| `delivery_restriction` | `delivery_restriction:read/create/update/cancel` | 停发配置 |
| `channel_after_sale` | `channel_after_sale:read/update` + 动作 `channel_after_sale:sync/handle` | 镜像只读为主；人工处理/同步触发 |
| `channel_settlement_bill` / `_line` | `channel_settlement_bill:read/import/match/confirm`；`channel_settlement_line:read` | `confirm` 仅财务角色 |
| 复用 | `sales_order:*`、`task:*`、`case:*`、`inventory_*`、`order_processing_rule:*`、`fulfillment_pickup:*` 等 | 沿用各自权限；B2C 不新造订单权限码 |

### 5.2 角色 × 数据范围（建议默认）

| 角色 | 店铺/接入配置 | 订单/异常 | 售后 | 账单对账 | 数据范围 |
|---|---|---|---|---|---|
| 电商运营 | 读写店铺/映射/规则 | 读/处理异常/重映射 | 读/处理（非退款执行） | 只读 | 被授权店铺（`shop_scope`） |
| 平台接入管理员 | 读写店铺/授权/连接 | 读/重放事件 | 只读 | 不可见 | 被授权店铺 |
| 客服 | 只读 | 只读订单/会员化掩码 | 受理/推进 case | 不可见 | 按店铺/队列 |
| 财务 | 只读店铺/账单配置 | 读订单金额（不含 PII 明文） | 读售后/退款引用 | 导入/匹配/确认 | 全租户财务口径 |
| 仓配 | 只读映射/停发 | 读履约相关异常 | 读退货 | 不可见 | 关联仓库 |
| 管理员 | 全部（授权/停发/规则走审批或审计） | 全部 | 全部 | 全部 | 全租户 |

- 店铺数据范围：用户通过角色/授权关联 `shop_id` 集合过滤所有列表与详情；跨店铺查询默认拒绝（除非显式全店权限），跨店查看写审计。
- 加盟/第三方代运营店铺如接入：仅授权店铺内数据；不共享其他店铺/内部成本（P3 如有）。

### 5.3 PII 与平台合规

| 数据 | 处理 | 权限/审计 |
|---|---|---|
| 收件人姓名/电话/地址 | 订单快照落 `sales_orders`（受既有 PII 掩码）；`channel_order_ext` 只存掩码与密文引用；揭示走 `order_contact:sensitive_read` + 用途码 + 原因，写 `access_audit_logs` | 每次揭示审计；导出默认排除明文 |
| 平台地址密文/隐私号 | 仅通过适配器 `decrypt_address` 在履约必要环节（打单/配送/客服核单）解密；结果短时使用不放宽存储；禁止明文落日志 | 解密调用审计；适配器日志脱敏（手机号/地址/姓名） |
| 买家标识/昵称 | 标识用哈希/token；昵称掩码 `revealable:false` | 读面掩码 |
| 原始报文 `raw_payload` / `payload` | 加密/脱敏存储；含 PII 字段脱敏或密文引用；留存期默认 180 天可配；到期归档清理审计 | 读取需 `channel_order_raw:read`/`channel_inbound_event:read`；禁止明文导出到日志 |
| 面单/物流信息 | 面单号/运单号/轨迹可查；收件地址不重复展示明文 | 按订单权限 |
| 平台隐私号/地址密文 | 按有效期使用与续期（`refresh_privacy_number`）；临期/过期任务提醒；续期后旧明文不长期留存、不落日志；续期失败返回 `PRIVACY_NUMBER_EXPIRED` | 仅履约必要环节；调用审计 |
| 售后举证材料/退货物流 | `platform_evidence_refs` 存引用（不存二进制），`return_tracking_no` 为物流单号（可展示）；客服/售后处理权限控制 | 按售后权限；删除/归档审计 |
| 平台凭据 | `channel_shop.auth_token_ref`/`integration_connection.secret_ref` 仅引用；日志/接口不回显 | 仅接入管理员 |

### 5.4 审计事件（写 `audit_logs`）

1. 店铺：创建/激活/停用/授权续期/状态映射变更（前后快照+version）/`sync_config` 变更；
2. 接入：事件重放（`replay`）、原始单重映射（`remap`）、地址解密调用、密文/原始报文导出/清理；
3. 映射：`channel_listing` 映射变更、`fixed_virtual` 审批、同步失败人工干预；
4. 规则：`order_processing_rule` 变更（由全渠道规则审计统一，B2C 侧额外记店铺规则绑定）；`rule_hit_log` 证据；
5. 售后：人工处理/拒绝/审批、退款请求、拦截请求、仲裁结论、镜像状态手工修正（如允许）；
6. 停发：`delivery_restriction` 创建/取消；
7. 对账：账单导入、匹配重跑、差异忽略（带原因）、财务确认。

---

## 6. 平台适配 SPI、内部 API 与领域事件

### 6.1 平台适配 SPI（一平台一适配包，业务层不写平台分支）

接口方法（P0 骨架；P1/P2 增量；不支持的方法由 `capabilities()` 声明并在调用前校验）：

| 分组 | 方法（逻辑签名） | 说明 |
|---|---|---|
| 能力声明 | `capabilities() -> {order_pull, order_push, address_decrypt, waybill, shipment_notify, stock_update, price_update, after_sale_pull, after_sale_action, logistics_track, settlement_bill, shipment_info_upload, invoice_upload, privacy_number_refresh, after_sale_evidence, return_label}` | 每项 `supported/limited/unsupported` + 限制说明；`channel_listing`/同步任务/发票/售后据此跳过/拒绝，不静默失败 |
| 授权 | `build_authorize_url(state)` / `exchange_token(code)` / `refresh_token(shop)` / `revoke(shop)` | token 只写 `integration_connection`/凭据托管引用；刷新任务更新 `token_expires_at`、`token_refreshed_at` |
| 回调 | `verify_signature(headers, raw_body)` / `normalize_event(payload) -> {event_type, external_event_id, occurred_at, external_order_no?, ...}` | 验签失败拒绝并审计；归一化事件写 `channel_inbound_event`；平台原始 body 留 hash |
| 订单 | `fetch_orders(shop, cursor/since, page)` / `fetch_order_detail(shop, external_order_no)` | 返回平台原始结构（适配后统一 DTO）；分页/增量/限流信号 |
| 地址 | `decrypt_address(shop, cipher_ref, purpose)` | 必须带用途与调用上下文（用于审计）；仅返回履约必要字段；异常归一 |
| 物流 | `create_waybill(shop, shipment_dto)` / `notify_shipment(shop, shipment_dto, waybill_ref)` / `print_waybill(shop, waybill_ref, template?)` / `get_logistics_track(shop, tracking_no)` | 面单取号/打印模板/发货回传/轨迹；一单多包按每个包裹调用；幂等键由 `shop_id + shipment_no` 组成 |
| 商品/库存/价格 | `update_stock(shop, [{external_sku_id, qty, version}])` / `update_price(shop, [{external_sku_id, price, version}])`（可选 `push_listing`） | 批量限流退避；返回逐 SKU 结果；版本号防乱序覆盖 |
| 售后 | `fetch_after_sales(shop, since, cursor)` / `get_after_sale(shop, external_after_sale_no)` / `approve_after_sale(shop, ...)` / `reject_after_sale(shop, ...)` / `confirm_return_receipt(shop, ...)` / `refund(shop, ...)` / `intercept_logistics(shop, ...)` / `get_return_label(shop, after_sale_ref)` / `submit_after_sale_evidence(shop, after_sale_ref, files[])` | 平台规则/时效/仲裁字段透传；退货面单/举证按 `capabilities`；动作幂等键：平台售后单号 + 动作类型 |
| 合规与票据 | `upload_invoice(shop, invoice_ref, sales_order_id)` / `refresh_privacy_number(shop, order_or_waybill_ref)`（能力不支持返回 `CHANNEL_CAPABILITY_UNSUPPORTED`） | 发票上传与状态回写 `channel_order_ext.invoice_info`；隐私号临期/过期续期（§3.7）；不列明文手机号/地址到日志 |
| 账单 | `list_settlement_bills(shop, period)` / `download_bill_detail(shop, bill_no)` | P2；文件/流写入文件引用 + hash，解析为 `channel_settlement_line` |
| 消息 | `parse_message(shop, raw)`（若平台仅支持消息队列/奇门等） | 归一为入站事件；适配器不直接执行业务 |

**SPI 契约纪律**：
1. 适配器返回统一 DTO/错误结构，不暴露平台 SDK 对象给业务层；业务层只调用 SPI 门面（`channel_adapter_registry.get(channel_code)`）。
2. 平台限流/重试/退避/死信由统一调用包装层处理（基于 `integration_connection` 参数与 `task_runs`），适配器只返回可重试标记；禁止在适配器内 sleep 重试。
3. 平台字段新增/变更：适配器解析失败 → 入站事件/raw 标 `rejected/failed` + `task`，不破坏已有映射；先补映射/适配器再 `replay/remap`。
4. 平台专属规则（如淘宝订单数据需聚石塔/RDS 推送、抖店服务商认证、奇门标准、微信发货信息管理）写入适配器 `capabilities` 与部署说明，不在业务服务判断。
5. 签名/验签/证书/密钥轮换复用 `integration_connection`（`signature_tolerance_seconds`、`credential_rotation_days`、`secret_ref`）。

### 6.2 内部 API（契约要点；路径以 OpenAPI 落地为准，新增端点同步 OpenAPI 与漂移测试）

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET/POST/PUT /api/ecommerce/channel-shops`；`POST /api/ecommerce/channel-shops/{id}/activate|disable` | `channel_shop:*` | 店铺 CRUD 与状态动作；创建后可走授权流程（P0 首平台可先配置 token 引用） |
| `POST /api/ecommerce/shops/{id}/sync/{resource}` | `channel_shop:update` 或对应对象权限 | 手工触发同步（`orders`/`listings`/`stock`/`after-sales`/`bills`）；`Idempotency-Key` |
| `POST /api/ecommerce/inbound/{channel_code}/{shop_key}` | 平台签名验签（无用户权限；白名单来源校验） | 平台回调入口；快速入队返回 200；验签失败 401/403 并审计；不支持平台返回 404 |
| `GET /api/ecommerce/inbound-events`；`POST /api/ecommerce/inbound-events/{id}/replay` | `channel_inbound_event:read/replay` | 收件箱查询/重放 |
| `GET /api/ecommerce/order-raw`；`POST /api/ecommerce/order-raw/{id}/remap` | `channel_order_raw:read/remap` | 原始单查询/重映射（幂等） |
| `GET /api/ecommerce/channel-listings`；`POST/PUT/DELETE`；`POST /api/ecommerce/channel-listings/{id}/sync` | `channel_listing:*` | 映射维护与手工同步 |
| `GET /api/ecommerce/orders` | `sales_order:read` + 店铺范围 | 只读投影：`sales_orders`+`channel_order_ext`+履约/物流/售后摘要（不写事实） |
| `GET /api/ecommerce/exceptions` | `task:read` + 店铺范围 | 异常队列（映射缺失/解密失败/未知状态/同步失败/超时/差异），支持按类型/店铺/SLA 过滤 |
| `GET/PUT /api/ecommerce/after-sales`；`GET /api/ecommerce/after-sales/{id}` | `channel_after_sale:read/update` | 镜像查询/处理；动作链接走全渠道售后入口或平台动作 |
| `POST /api/ecommerce/after-sales/{id}/sync` | `channel_after_sale:sync` | 拉取最新平台状态（幂等） |
| `GET /api/ecommerce/settlement-bills`；`POST /api/ecommerce/settlement-bills/import`；`POST /api/ecommerce/settlement-bills/{id}/match`；`POST /api/ecommerce/settlement-bills/{id}/confirm` | `channel_settlement_bill:*`（`confirm` 财务） | 账单导入/匹配/确认 |
| `GET/POST/PUT /api/ecommerce/delivery-restrictions`；`POST /api/ecommerce/delivery-restrictions/{id}/cancel` | `delivery_restriction:*` | 停发配置 |

- 写操作统一 `Idempotency-Key`；列表遵守店铺数据范围；响应不返回明文 PII/平台凭据。
- 服务分层：`channel_adapter_registry`（SPI 实现）→ `channel_ingest_service`（入站/轮询/重试）→ `channel_order_map_service`（raw→sales_order+ext，幂等）→ `channel_inventory_sync_service`（调用全渠道 ATP/库存）→ `channel_waybill_service`（面单/回传/轨迹）→ `channel_after_sale_service`（镜像/策略/执行）→ `channel_settlement_service`（账单/匹配）。禁止控制器内写业务规则。

### 6.3 领域事件与任务类型种子

| 事件 | 触发 | 关键载荷 | 消费者 |
|---|---|---|---|
| `channel.inbound.received` | 入站事件落库 | `{shop_id, event_id, event_type, external_event_id}` | 入站处理 worker |
| `channel.order.raw_updated` | raw 新建/报文版本变化 | `{raw_id, shop_id, raw_type, external_order_no, version}` | 映射服务 |
| `channel.order.mapped` / `channel.order.map_rejected` | 转单成功/失败 | `{raw_id, sales_order_id?, error_code?}` | 异常队列、审单 |
| `channel.order.status_changed` | 状态映射事件执行 | `{sales_order_id, external_status, internal_event}` | OMS/库存/通知 |
| `channel.stock.synced` / `channel.stock.sync_failed` | 库存推送回执 | `{shop_id, listing_id, qty, error?}` | 读模型、告警 |
| `channel.waybill.created` | 面单取号成功 | `{shipment_id, waybill_no, carrier}` | 打单/履约 |
| `channel.shipment.notified` / `channel.shipment.notify_failed` | 发货回传平台 | `{shipment_id, shop_id, error?}` | 履约状态、超时监控 |
| `channel.after_sale.synced` / `channel.after_sale.overdue` | 售后同步/时限超时 | `{after_sale_id, sales_order_id, status, deadline_at}` | 全渠道售后/仲裁 task |
| `channel.collection.overdue` / `channel.false_shipment.risk` | 揽收超时/虚假发货风险 | `{shipment_id, shop_id, waybill_no, deadline_at, risk_type}` | 履约/运营 task、考核 |
| `channel.invoice.uploaded` / `channel.privacy_number.expiring` | 发票上传完成/隐私号临期 | `{shop_id, sales_order_id?, expires_at?}` | 票据登记/续期 task |
| `channel.bill.imported` / `channel.bill.diff_detected` | 账单导入/匹配完成 | `{bill_id, difference_count}` | 财务对账、task |
| `channel.auth.expiring` | token 临期/过期 | `{shop_id, channel_code, expires_at}` | 提醒/刷新任务 |

`task_kind` 种子（复用平台 `task`）：`channel_map_missing`、`channel_status_unmapped`、`channel_address_decrypt_failed`、`channel_order_exception`、`channel_stock_sync_failed`、`channel_off_shelf`、`channel_waybill_failed`、`channel_ship_overdue`、`channel_collection_overdue`、`channel_false_shipment_risk`、`channel_invoice_upload`、`channel_privacy_number_expiry`、`channel_pre_sale_due`、`channel_after_sale_deadline`、`channel_arbitration`、`channel_settlement_diff`、`channel_auth_expiry`。任务 `doc_ref_type/doc_ref_id` 指向对应 raw/listing/after_sale/bill/shop，`origin_key` 保证同对象同类型异常不重复建任务（可配置合并）。

### 6.4 关键错误码

| 错误码 | 触发 |
|---|---|
| `CHANNEL_ADAPTER_NOT_FOUND` | 渠道未注册适配器 / 激活店铺 |
| `CHANNEL_SHOP_INACTIVE` / `CHANNEL_AUTH_EXPIRED` | 店铺停用/授权过期仍调用同步或接单 |
| `CHANNEL_SIGNATURE_INVALID` | 回调验签失败 |
| `CHANNEL_CAPABILITY_UNSUPPORTED` | 适配器不支持该能力（如无面单/无账单） |
| `CHANNEL_STATUS_MAPPING_INVALID` | 状态映射值非法/目标事件不在白名单 |
| `STATUS_UNMAPPED` | 平台状态未配置映射（进异常任务） |
| `ITEM_MAPPING_MISSING` / `LISTING_NOT_ACTIVE` / `SKU_MAPPING_CONFLICT` | 商品映射缺失/下架/冲突 |
| `ADDRESS_DECRYPT_FAILED` | 平台地址解密失败/权限不足 |
| `DUPLICATE_EXTERNAL_ORDER`（幂等命中非错误） | 重复推送返回既有 `sales_order_id` |
| `ATP_INSUFFICIENT` | 预占不足（附全渠道分层明细与 reason） |
| `VIRTUAL_STOCK_NOT_ALLOWED` | 未审批/非预售类目启用虚拟库存 |
| `WAYBILL_CREATE_FAILED` / `SHIPMENT_NOTIFY_FAILED` | 面单/发货回传失败（进重试/任务） |
| `AFTER_SALE_MAPPING_MISSING` / `AFTER_SALE_AMOUNT_EXCEEDED` | 售后行映射缺失/退款超可退 |
| `AFTER_SALE_PLATFORM_OVERDUE` | 平台售后时限已超 |
| `SETTLEMENT_BILL_DUPLICATE` | 重复导入同账单/文件哈希 |
| `INVOICE_UPLOAD_FAILED` | 发票上传平台失败（重试/任务） |
| `PRIVACY_NUMBER_EXPIRED` | 隐私号过期且续期不支持/失败 |
| `AFTER_SALE_EVIDENCE_REQUIRED` | 平台售后需要举证材料但未上传/超时 |
| `SETTLEMENT_LINE_DIFF` | 对账差异（明细行级，附 `diff_reason`） |

---

## 7. 分期任务卡（P0–P3）

> 元数据模型驱动细化（YAML 落点、迁移重排、文件清单、契约测试）见 §11（v0.5），任务卡交付路径以 §11.4 为准；B2C/B2B 通用化收敛任务卡见 §7.5（文件清单 §11.5），**`C0/C1` 先于 P2（`v592`）**，不新增表/不占迁移号（v0.8 更正：`C4` 的 `validate` 规则类型枚举扩展依赖全渠道 `v594` 迁移，见 §11.6）。

> 任务卡编号 `P{期}-T{n}`；迁移为占位（开发前按最新号重排）；所有期次继承既有门禁（元数据/枚举/权限/契约/OpenAPI 漂移/测试入口 `python d:\filework\test.py --file ...`）。

### 7.1 P0 接入底座（单平台纵向打通；迁移 `v587`：5 表 + 枚举 + 权限 + 守卫）

**前置输入（O0/P0-0）**：选定 1 个主销平台与试点店铺、平台资质/应用形态（自研/服务商）、是否云上托管（如淘宝聚石塔）、首个仓库/承运商组合、峰值 QPS/单量基线；平台沙箱/测试店铺可用。

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `P0-T1` 元数据与迁移 | P0-0 | `channel_shop`、`channel_inbound_event`、`channel_order_raw`、`channel_order_ext`、`channel_listing` 的 YAML + 迁移（表/枚举/权限码/守卫/状态机）；`skip_auto_menu` 按配置表口径；`channel_code` 枚举与全渠道共享 | 元数据 lint/schema 同步/枚举三处一致/权限派生通过；迁移可重复执行；`sales_orders` 幂等复用不新建订单表（架构测试） |
| `P0-T2` 店铺授权与适配 SPI 骨架 | P0-T1 | `channel_shop` CRUD + `activate/disable` 动作 + 审计；`channel_adapter_registry` + SPI 接口定义 + 首平台适配包（授权/验签/订单 DTO/地址解密接口）；token 临期提醒/刷新任务 | 未注册适配器无法激活；授权过期店铺禁止同步（`CHANNEL_AUTH_EXPIRED`）；token 仅存引用；验签失败审计 |
| `P0-T3` 入站事件与拉单落档 | P0-T2 | 回调入口（验签→`channel_inbound_event`→快速 200）；轮询任务（游标/批次）；消费 worker（CAS 认领/重试/死信→task）；raw 版本追加落档（`channel_order_raw`：新报文新增版本行、旧行 `superseded` 只读，§2.12 F-E-1） | 重复推送/重放不重复落档（唯一键含版本）；乱序旧事件 `ignored`；旧版本不可修改且不参与映射；失败重试退避与死信任务；未知事件/未签名拒绝并审计；峰值压测达标 |
| `P0-T4` 映射与转单（核心） | P0-T3 | `channel_order_map_service`：商品映射校验（`channel_listing`）、地址解密/脱敏（PII 审计）、`sales_orders` 建单（幂等键 `order_source+source_order_no`）+ 行 + `channel_order_ext`；失败 `rejected` + 异常 task；`remap` 支持 | 平台单→`sales_orders(channel='ecommerce')` 幂等（重复回放不重单）；缺映射/解密失败/未知状态均进异常任务并留 raw；地址明文不落日志；`channel_order_ext` 1:1 一致；订单号/金额/行数量正确 |
| `P0-T5` 映射维护、异常队列与读模型 | P0-T1..T4 | `channel_listing` 映射 CRUD/冲突检测；`GET /api/ecommerce/exceptions` 与 `GET /api/ecommerce/orders`（只读投影）；`channel_shop.status_mapping` 校验/版本/审计；OpenAPI 草稿同步 | 异常队列可按类型/店铺/SLA 过滤并闭环；映射冲突阻断并告警；读模型字段来自事实表可追溯、无写接口；跨店铺访问被拒并审计 |
| `P0-T6` 门禁与测试 | P0-T1..T5 | 元数据/枚举/权限/契约测试；幂等/重放/乱序/版本更新用例；PII 掩码与解密审计用例；状态映射白名单/未知状态用例；架构守卫（禁第二套订单/库存表、禁业务层平台 if-else、禁明文 PII 日志）；沙箱/测试店铺端到端（授权→拉单→raw→sales_order→ext） | 新增测试全绿；`test.py --failed` 无回归；幂等/乱序/失败路径证据；架构守卫通过 |

**P0 硬验收（对应研究 §11.5）**：不丢单/不重单（幂等）；重放/乱序/重复推送安全；状态映射可配置；映射缺失/解密失败转异常任务；敏感操作审计；1 个平台纵向打通到 `sales_orders` + 扩展可查。

### 7.2 P1 审单/库存同步/履约协同（迁移 `v589`：1 表 `delivery_restriction` + 规则/任务种子）

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `P1-T1` 规则接入与审单/拆合 | P0-T4, 全渠道规则引擎（O2-T1） | 复用全渠道已登记白名单（§2.4.3/§4.3/§4.6 含 B2C 扩展，见 §2.11）与求值器；种子规则（自动确认/异常挂起/默认拆仓/赠品/停发挂起）；结果落 `holds`/`fulfillment_orders/lines`/`task`；命中写 `rule_hit_log` | 自动审单率可统计；拦截/挂起/释放按规则；拆合单只改履约行/包裹并保留血缘（不改订单行、不建合并订单）；规则未命中 fail-closed 进异常；无平台分支硬编码 |
| `P1-T2` 库存/价格同步与防超卖 | P0-T5, 全渠道 ATP/策略（O1） | 复用 `omni_atp_service` 计算 `atp_report_channel`；`channel_listing` 级 `safety_stock_buffer`/`off_shelf_threshold`/`fixed_virtual`（审批）；同步任务（事件+定时、合并防抖、批量、退避、死信）；回执写 `last_synced_*`/`sync_status`；阈值下架 task | 并发下单/取消/退货回补下平台可售与 ATP 一致（不超卖）；缓冲/阈值生效；同步失败可重试/告警；虚拟库存未审批被拒；不建第二本库存（架构测试） |
| `P1-T3` 停发与快递优选 | P1-T1 | `delivery_restriction` CRUD/cancel + 匹配服务；`route` 规则条件字段 `is_stop_ship_region`/`carrier_id`；快递优选权重与无可用承运商兜底 task | 停发区域/承运商不可用被正确过滤（不自动发货）；规则变更/停发变更审计；命中日志可解释 |
| `P1-T4` 电子面单与发货回传/轨迹 | P0-T2, P0-T4, OMS 发货能力 | 面单取号/打印/回执登记（`shipments` `waybill_no/external_ref`）；一单多包发货回传（幂等键 `shop_id+shipment_no`）；发货时限（`ship_deadline_at`/平台 48h）预警与超时 task；轨迹拉取/异常（退回/拒收/停滞）task | 面单取号失败重试/换承运商（规则允许）；重复回传不重复发货；超时前预警/超时升级；微信等需上传发货信息能力按 `capabilities` 强制；轨迹异常进 task |
| `P1-T5` 取消/改址/拦截协同 | P1-T1 | 平台取消/买家取消事件→订单取消+释放预占+回传；平台改址→`change_requests` 三阶段门禁（复用 OMS）；缺货/无法履约→规则动作/退款请求；异常 task | 取消释放预占（库存回归+刷新预占）；改址阶段门禁正确；取消/拦截幂等；失败可见/可重试 |
| `P1-T6` 门禁与测试 | P1-T1..T5 | 规则/拆分/合并单测；库存同步并发演练（超卖演练）；面单/回传幂等测试；停发/快递优选测试；超时预警测试；架构守卫与回归 | 全绿；`--failed` 无回归；并发扣减/释放不超卖证据；自动审单率指标可查 |

> v0.3 补充能力落点（不新增表）：①P1-T4 验收补「揽收超时/虚假发货风险 task、轨迹异常、隐私号临期/续期（若平台支持）」；②P1-T1/P1-T2 验收补「预售单按 `pre_sale_ship_at` 挂起释放/拆单、`carrier_capability` 快递优选（P1-T3）」；③P2-T2 验收补「退货物流/收货登记/举证上传、退货面单（`get_return_label`）」；④P2-T4 验收补「发票域开票→适配器 `upload_invoice`→`channel_order_ext.invoice_info` 回写与失败任务」。

### 7.3 P2 售后闭环与业财对账（迁移 `v592`：3 表 `channel_after_sale`、`channel_settlement_bill(_line)`）

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `P2-T1` 平台售后镜像接入 | P0-T4, P1-T1 | 售后事件/轮询→`channel_order_raw(raw_type='refund')`+`channel_after_sale`（幂等/状态映射/仲裁状态/时限）；关联原单与行映射；镜像状态机与守卫 | 重复售后事件不重复建镜像；状态只向前；未知状态/映射缺失/金额超可退进异常 task；平台时限超时升级；镜像不反写内部执行事实 |
| `P2-T2` 售后策略与执行闭环 | P2-T1, 全渠道售后策略（O3） | 复用 `after_sale` 规则（自动同意阈值/拒绝/退货地址路由/验货/换货/补发）；生成 `sales_orders(return/exchange)` + 库存回补/隔离/报损 + 退款请求/平台退款 API + 拦截物流状态；完成由执行事实驱动 | 仅退款/退货退款/换货/补发全链路（至少各 1 个用例）；自动/人工阈值正确；退款/拦截幂等、不重复退；库存回补刷新 ATP；平台仲裁/时限可追踪；权限审计通过 |
| `P2-T3` 平台账单导入与匹配 | P0-T2, P2-T2 | `channel_settlement_bill(_line)` 导入（接口/文件，幂等去重）；匹配服务（§2.9.2 订单/SKU/售后/费用）；差异行生成 task；重跑匹配仅未确认；财务确认 `confirmed` | 重复导入幂等；订单/SKU/售后/费用匹配正确；差异有 `diff_reason` 与 task 闭环；确认后只读/修正走新批次；权限仅财务确认 |
| `P2-T4` 利润/凭证接口（财务域） | P2-T3, 财务域 | 提供账单/订单/成本关联数据与利润口径输入；凭证/总账/税务由财务域生成（接口契约、不建本模块财务表） | 利润口径经财务确认签字；订单/SKU 维度金额与账单/事实一致；不产生第二份财务流水（架构测试） |
| `P2-T5` 门禁与测试 | P2-T1..T4 | 售后状态机/幂等/超可退测试；退款/拦截幂等；账单匹配/差异/确认测试；权限/审计/PII 测试；回归 | 全绿；`--failed` 无回归；对账差异闭环证据；财务确认流权限正确 |

### 7.4 P3 扩展（按业务单独立项）

| 方向 | 触发条件 | 契约 |
|---|---|---|
| 多平台复制 | P0–P2 单平台纵向闭环通过 | 每加一个平台仅新增适配包 + `channel_shop` 配置 + 状态映射/规则配置；不影响既有平台（适配包隔离/契约测试矩阵） |
| 3PL/云仓/奇门 | 有无仓/委外仓需求 | 复用 `integration_connection` + 奇门连接器实现 SPI；库存/履约仍归 OMS/库存域 |
| 跨境/全托管/多币种税 | 业务立项 | 另行 spec；不改变本 spec 平台模式核心对象 |
| 自营商城/私域会员/平台刊登 | 业务明确且单独立项 | 另立 spec（参考 v0.1 研究），不拖回本模块 |
| 平台客服/评价同步（如抖店飞鸽） | 业务立项 | 复用 `cases`/`integration_connection`，不建客服 IM |

### 7.5 通用化收敛任务卡（C0–C4；无新表；`validate` 枚举依赖全渠道 `v594`；v0.6/v0.7/v0.8）

> 目标：把渠道无关能力归位到统一订单执行层，消除二套路径与直写事实表（§2.13）。**顺序约束**：`C0/C1` 先于本 spec P2（`v592`），避免平台售后镜像/账单在二套路径上继续扩展；`C2/C3` 可与全渠道 O4（`v593`）并行；`C4`（v0.7 头部 OMS 研究回写增量：平台侧 `validate`/`after_sale` 扩展/归因透传/客服代理下单接入）在 `C1/C2` 之后、不阻塞 P2/O4。不新增表、不改迁移号；兼容壳保留至少 1 期并标注 deprecated。

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `C0-T1` 审单/预占释放归位与依赖纠偏 | O2-T1、P1-T1 | 新建 `meta/services/omni_order_rule_service.py`（承接 `review_order`、拆/改/赠品、`release_order_locks`/`release_hold`）；`channel_rule_service.py` 保留同名方法薄壳（仅转发、无 SQL）；`omni_order_flow_service.py` 改为依赖新服务（消除 `omni_* → channel_*` 反向依赖） | 现有 ecommerce/omni 测试全绿；守卫 `G-GEN-1` 通过（`omni_*` 不 import `channel_*`）；兼容壳无 SQL/无分支逻辑；调用方行为不变 |
| `C1-T1` 售后执行委托领域服务 | O3-T2/T3、C0-T1 | `omni_after_sale_service` 改造：线上退换货委托 `sales_order_return_actions`（BO 动作/金额重算/守卫）；POS 退货委托 `RetailReturnService` + `retail_return_posting`；验货回补/隔离/报损委托 `InventoryPostingService`；退款接 `SalesOrderRefundService`（`server.py` 注入 `refund_port`，禁止留空）；case 状态走 `CaseService`（`audit_logs` 仅事件/审计） | 退货单金额/取号/守卫与 BO 动作一致；零售退货走 `RetailReturnService`；库存流水仅 `InventoryPostingService` 写；退款请求在 L1 有真实回执；重复请求幂等；无直写事实表（守卫 `G-GEN-2`） |
| `C1-T2` 履约计划并入单一路由 | C0-T1、O2-T2/T5 | `channel_rule_service.plan_fulfillment` 改为门面：委托 `OmniOrderFlowService.intake_order → OmniRoutingService.decide → dispatch_after_route`；删除自算 first_fit 分配与 `context.warehouse_stock` 依赖 | 路由结果与 `omni_routing_service` 一致（含 ATP/停发/产能/profile）；停发/无库存场景不生成履约行；`decision_key` 可回溯 `rule_hit_log`；守卫 `G-GEN-3` |
| `C1-T3` 发货/面单落库单一 writer | P1-T4、O2-T5 | `channel_waybill_service` 只做平台取号/打印/回传/轨迹/隐私号；`deliveries`/`shipments` 落库统一委托发货落库服务（`omni_order_flow_service.report_shipment` 或领域发货服务） | 全库仅一处写 `deliveries`/`shipments`（架构扫描）；一单多包/重复回传幂等；轨迹/异常任务不受影响 |
| `C1-T4` 取消/改址/拦截统一编排 | P1-T5、O2-T4 | `channel_order_change_service` 改为薄适配：平台取消/改址事件转 `change_requests` + 统一改派/订单生命周期服务；本模块只保留平台回传、幂等与事件映射 | 平台取消→`change_requests` 闭环→释放预占；三阶段门禁由 OMS 域判定；重复事件幂等；守卫 `G-GEN-5` |
| `C2-T1` B2B 原生入口挂接统一 intake | C0-T1、O2-T5 | B2B 销售单确认/审核动作调用 `OmniOrderFlowService.intake_order(channel='b2b')`；校验默认审单/路由/重派规则命中；渠道与 B2B 共用 `review/route/redispatch` 规则 | B2B 销售单与平台单走同一审单→路由→履约链路；规则命中写 `rule_hit_log`；未命中 fail-closed 进异常 task；既有 B2B 确认行为兼容 |
| `C2-T2` 端到端回归 | C1-T1..T4、C2-T1 | 统一回归：平台单/B2B 单/POS 售后全链路 E2E；幂等/并发/回传测试 | 全绿；`test.py --failed` 无回归；B2B 与 B2C 同一能力结果一致 |
| `C3-T1` 读模型与异常中心统一 | O4-T5、P0-T5 | B2C 订单投影（`channel_exception_service.orders`）并入 `omni_order_view`；异常队列统一 `tasks`/异常中心读模型；旧路由保留兼容壳 | 读模型字段来源可追溯、只读可重建；无第二份订单读模型查询；跨店/权限/审计通过 |
| `C3-T2` 取价接内部真源 | P1-T2、C1-T2 | `channel_inventory_sync_service._resolve_price` 接统一取价/`rate_table`/`rate_record`/`pricing_determination`；移除测试注入 `internal_price` 路径；`platform_price` 仅镜像 | `follow_rate_table` 模式取价与内部价一致；无测试参数绕过；平台价不回写内部价 |
| `C3-T3` 通用化门禁与守卫 | C0..C3 | `G-GEN-1..7` 架构/SSOT 守卫入 `meta/tests/omni/test_omni_ssot_guard.py` + 回归 | 全绿；`--failed` 无回归；兼容壳标记 deprecated 且有下线计划 |
| `C4-T1` 平台审单 `validate` 接入（v0.7/v0.8，`R-OMNI-1`） | C1-T2、C2-T1、全渠道 `O-C4-T1/T2` | 平台审单经 `channel_rule_service` 薄壳调用 `omni_order_rule_service.run_order_rules`（固定顺序 `validate→review`，`validate` 先于 `review`）；快照上下文补平台字段（`channel/shop_id/order_source/order_amount/line_qty/payment_status/risk_level/item_tag` 等）；平台单默认未配规则：不阻断、写 `rule_hit_log(is_matched=0, outcome='skipped', rule_id=0, rule_version=0)`（幂等）；阻断时不预占/不路由/不建履约行；错误码映射 `RULE_FIELD_MISSING`/`VALIDATION_HOLD`/`VALIDATION_REJECTED` | 现有 ecommerce/omni 测试全绿；`validate` 先于 `review` 且仅执行一次；平台单默认行为不变（仅 1 条 skip 留痕）；阻断单无预占/无履约行；错误码契约；无新表、本模块无 DDL（依赖全渠道 `v594`）；`G-GEN-2`/`G-GEN-8` 通过 |
| `C4-T2` 平台售后透传与路由归因（v0.7/v0.8，`R-OMNI-7/9`） | `P2`（`v592`）、全渠道 `O-C4-T3/T4` | 平台售后镜像（`channel_after_sale`/`channel_after_sale_service`，P2 建表后）只透传全渠道 `after_sale` 扩展条件/动作（`apply_return_fee`/`chargeback_deduction`/`early_refund_on_first_scan`/`assign_disposition`），策略与执行均委托全渠道、镜像不反写；错误码透传 `AFTER_SALE_CHARGEBACK_NO_EVIDENCE`/`AFTER_SALE_EARLY_REFUND_BLOCKED`；`channel_rule_service.plan_fulfillment` 透传路由归因 `candidates[]`/`excluded_best`/`decision_cost_gap`/`policy_reason` | 平台售后不改写内部退货/库存/退款事实；错误码与归因字段契约与全渠道一致；dry-run/preview 不落库；无新表、本模块无 DDL（`v592`/`v593` 不变） |
| `C4-T3` 客服代理下单/补偿/warranty/case 360 与守卫回归（v0.7/v0.8，`R-OMNI-10`） | C2-T1、全渠道 `O-C4-T5` | 平台异常单/客服工作台入口引用 `intake_order(source='agent', operator_id)` 并补权限/审计；补偿/免费补发预算上限复用审批阈值参数；warranty 走 `after_sale` + `warranty_status`；case 360 读全渠道只读聚合 `omni_order_view`；补 `test_omni_ssot_guard.py` 断言与 ecommerce 回归 | 代理入口权限/审计可查；补偿超阈值走审批（不建表）；case 360 只读可重建；`test.py --failed` 无回归；无新表 |

**收敛硬验收**：`omni_*` 无 `channel_*` 依赖；全库无直写 `deliveries`/`shipments`/退货单/零售退货/库存流水/退款状态；履约/路由/售后/取消/发货/价格均有单一入口；B2B 与 B2C 在同一执行层跑通。

---

## 8. 测试与门禁（DoD）

### 8.1 入口与命令

- `python d:\filework\test.py --file <测试文件>` / `--failed` / `--single`（禁 pytest，L1）；`--all` 有并发假失败需再 `--failed` 确认。
- 门禁脚本：schema lint / 枚举一致 / 权限同步 / OpenAPI 漂移；文档变更后运行 `python scripts/gen_specs_index.py` 更新 `docs/specs/INDEX.md`。
- 测试落点沿用既有目录约定（`meta/tests/...`、E2E 按需）。

### 8.2 必测类型

| 类型 | 内容 | 必过条件 |
|---|---|---|
| 元数据/迁移 | YAML 字段/枚举/索引/守卫/状态机可加载；迁移重复执行安全；配置表 `skip_auto_menu` | lint 0 错误；权限码自动派生默认不授权 |
| 枚举一致性 | 新增枚举三处一致（YAML/DB seed/CHECK 口径） | 一致 |
| 幂等/重放/乱序 | 重复入站事件、重复平台推送、重复 `remap`、重复发货回传、重复账单导入；乱序旧事件 `ignored`；raw 版本追加（旧版本 `superseded` 只读）；映射只读最新版本 | 不重单/不重复预占/不重复发货/不重复退款；幂等返回原结果；旧事件/旧版本留痕不可改 |
| 状态映射 | 白名单校验；未映射/未知状态不猜测→异常 task；映射版本变更审计；重放不自动改历史 | 非法映射拒绝 `CHANNEL_STATUS_MAPPING_INVALID`；未知状态进 task |
| 适配器隔离 | 适配 SPI 契约测试（统一 DTO/错误/能力声明）；多平台（含 mock 适配器）共用业务服务；架构守卫扫描业务层平台分支 | 新增平台仅增适配包；业务层无 `if channel_code ==` 策略分支 |
| 规则/拆分/合并 | 审单/挂起/拦截/拆仓/合单/赠品/停发/快递优选表驱动测试；`rule_hit_log` 可回溯；不改订单行 | 关键动作与拒绝/兜底用例通过；血缘可查 |
| 库存/防超卖 | 全渠道 ATP 口径一致性；listing 缓冲/阈值/虚拟审批；并发下单/取消/退货回补；同步失败重试/死信 | 不超卖（`platform_report_qty` 与 ATP 一致）；未审批虚拟库存拒绝；无第二本库存表 |
| 面单/发货/轨迹 | 取号/回传/一单多包/幂等/超时预警/轨迹异常 task；揽收超时/虚假发货风险任务；隐私号临期/续期（能力不支持降级）；承运商能力优选（`carrier_capability`） | 重复回传不重复发货；超时/揽收/虚假发货升级可见；无能力不静默失败；优选结果可解释 |
| 售后闭环 | 仅退款/退货退款/换货/补发；超可退拒绝；自动/人工阈值；平台时限/仲裁；镜像不反写事实；退货物流/收货登记/举证上传/退货面单 | 全链路通过；退款/拦截幂等；完成由执行事实驱动；举证/退货物流缺失不进入验货完成；超时进 task |
| 预售/发票 | 预售单按 `pre_sale_ship_at` 挂起释放/拆单（不重复收款）；发票域开票→适配器上传→`invoice_info` 回写/失败重试（能力不支持降级登记） | 预售不提前释放履约；发票上传幂等/失败可追踪；不新建发票/预售表 |
| 对账 | 导入去重；订单/SKU/售后/费用匹配；差异任务；确认后只读 | 差异有原因+闭环；权限仅财务确认 |
| 权限/数据范围/PII | 店铺授权范围；跨店拒绝+审计；地址解密权限+审计；掩码读面；原始报文脱敏/留存；凭据不回显 | 越权 403；每次揭示/解密/重放/重映射有审计；明文不落日志 |
| SSOT 守卫（§2.12） | raw 版本行 append-only/旧版本只读；映射只读最新；`channel_inbound_event.payload` 不直接建单；ext 镜像字段不回写订单/财务/发票/库存；`buyer_id` 不生成 `member_identity`；`items_mapping` 不回写 `channel_listing`；费用摘要/账单/财务差异进 task；投影/视图只读 | 架构/契约测试逐项断言；写入越权/镜像污染用例被拒 |
| 回归 | 既有销售/库存/OMS/零售/全渠道测试 | `--failed` 0 回归 |

### 8.3 每期 DoD

1. 本 spec 对应章节与实现一致（漂移先改 spec）；
2. 迁移/元数据/契约/权限/PII/架构守卫测试全绿，`--failed` 无回归；
3. 新增端点/SPI 写入 OpenAPI 草稿与漂移测试；
4. 权限码 seed、审计事件落点验证；
5. 用沙箱/测试店铺跑通该期端到端场景并留存证据；
6. 文档：spec 状态/CHANGELOG、`docs/TODOS.md` 更新、`gen_specs_index.py` 生成 INDEX；
7. 代码审查确认无第二套事实表、无平台硬编码策略、无明文 PII/凭据落日志。

---

## 9. 待裁决问题 Q1–Q10 → spec 默认值与验收

| # | 问题 | spec 默认落地 | 生效开关/可改点 | 验收判据 |
|---|---|---|---|---|
| Q1 | 首批平台/店铺/峰值 | 先 1 个主销平台纵向打通；O0/P0-0 记录店铺清单与 QPS/日单量基线；同步异步批量+压测 | `channel_shop.channel_code` + 适配包 + `sync_config` | 单平台 P0 闭环；重复/乱序/失败用例通过；压测达基线 |
| Q2 | 资质/托管/奇门 | 自研应用（`auth_type='self_developed'`）；按平台要求托管（如淘宝聚石塔）；仓配 3PL 走奇门实现 SPI（P3） | `auth_type` + `connection_id`（集成连接） | 平台沙箱/测试店铺授权与回调验签通过；资质清单核对签字 |
| Q3 | 库存池/缓冲/配额/超卖 | 全店共享池（`inventory_*` 唯一）+ 默认缓冲（`inventory_policy.sync_buffer_qty` + listing `safety_stock_buffer`）+ 阈值下架（`off_shelf_threshold`）+ 配额（`inventory_allocation_rules`，P1）+ 预留 TTL；不允许有货超卖；虚拟库存默认关闭（仅预售+审批） | `inventory_policy`、`channel_listing` 参数、`fixed_virtual` 审批 | 并发演练不超卖；缓冲/阈值生效；未审批虚拟库存拒绝 |
| Q4 | 履约范围/面单/停发/优选 | 先自有仓 + 1–2 承运商面单；多仓路由/门店/3PL 经履约路由与适配器按需；停发与快递优选 P1 | `channel_shop.default_location_id`、`delivery_restriction`、`route` 规则 | P1 停发/优选用例通过；面单取号/回传闭环 |
| Q5 | 售后策略/拦截/仲裁 | 小额自动同意（规则参数阈值）+ 高风险人工；退货地址按规则路由（默认店退货仓/就近仓）；退款拦截 P2（能力支持才启用）；换货/补发复用 G7/履约；平台仲裁进 `case`+`task` | `after_sale` 规则参数、`capabilities` | 仅退款/退货退款/换货/补发用例通过；仲裁/超时升级可见 |
| Q6 | 对账深度/利润/凭证 | P2 先订单/SKU 利润输入 + 对账差异任务；凭证/总账与财务域联合，不本模块建账表 | 财务域口径 + `channel_settlement_bill` 确认 | 差异闭环；利润口径财务签字；无第二份财务流水 |
| Q7 | 会员/客服/评价/内容 | 默认完全不做（D-E15）；平台会员/券不落库；私域需求另立 CRM 项目 | 范围外 | 不出现会员/券/支付/购物车表（架构测试白名单） |
| Q8 | 商品/价格/刊登 | 只做映射 + 库存/价格同步（`price_sync_mode` 默认 `manual`）；不自动刊登（跨境另议） | `channel_listing` 同步策略 | 渠道字段不回写 `items`（测试）；价格冲突人工处理 |
| Q9 | 跨境/多币种税 | 默认国内平台单币种（`CNY`）；跨境/全托管/多币种 P3 另立 | 范围外 | 不建多币种税表；币种字段默认 CNY |
| Q10 | PII/原始报文留存 | 地址仅解密到履约必要范围+审计；原始报文加密/脱敏，默认留存 180 天可配，清理审计；不落明文日志 | `sync_config`/租户留存配置、PII 权限 | 解密审计、掩码读面、留存清理任务测试通过 |

**决策冻结回写**：D-E13…D-E20 已全部落为契约（§0、§1、§2、§3、§4）；评审覆盖项需在本表登记并同步修改对应章节与测试。

---

## 10. 风险、回滚与边界

1. **平台状态/报文变化**：映射配置化 + 未知状态挂起 + raw 可重放；回滚通过停用店铺（`disabled`）或映射版本回退（`remap`），不改已落 `sales_orders` 事实。
2. **原始单与系统单混用**：raw 只证据/队列，数量账只 `sales_orders`（架构守卫 + 代码审查）；平台改单/取消只经状态映射或人工 task，不直接覆盖数量。
3. **超卖风险**：复用全渠道 ATP 唯一公式 + 预留 TTL + 缓冲 + 阈值下架 + 配额；同步延迟监控（最后成功同步时间）告警；虚拟库存默认关闭且需审批。
4. **同步雪崩/限流**：强制异步队列 + 批量 + 增量 + 退避 + 死信；禁止请求内逐单调平台；压测峰值写基线。
5. **PII/凭据泄露**：明文不落日志、导出排除；密文/引用存储；地址解密仅必要环节并审计；凭据仅引用不回显；留存期到期清理可审计。
6. **规则误配**：规则在共享 `order_processing_rule` 中版本化+审计+兜底 fail-closed；`rule_hit_log` 可回放解释；紧急 `is_enabled=false`。
7. **外部依赖**：OMS 履约/库存域、全渠道规则/ATP/售后策略、财务 L1/对账域为跨模块依赖；P0 以平台单→销售单→履约/预占（可先走 stub/既有能力）解耦，P1/P2 按依赖就绪推进，不阻塞 P0。
8. **范围回潮**：坚持 D-E15 收缩范围；自营商城/会员/支付/券/内容需另立项目，避免拖垮平台接入主线。

---

## 11. 元数据模型驱动审视与实现方案（v0.5）

> 与全渠道 spec §11 同源：建表唯一真源 = BO YAML 经 `meta/core/schema_generator.py` 产出的 `meta/schemas/generated_schema.sql`；迁移 DDL 与之逐字一致；禁止手改 generated_schema.sql。工具：`meta/tools/{schema_lint,validate_ui_view_config,sync_schema,lint_metamodel}.py`、`scripts/sync_permission_codes.py`；测试入口 `python d:\filework\test.py --file <path>`。

### 11.1 仓库元模型硬约束（实现前核对）

1. 每个新 BO YAML 必备字段（同全渠道 §11.1）：`tenancy`、`org_scope`、`deletion_policy`、`audit`、`aspects`、`semantics`、`fields`（含 `enum_values{value,label,color,category,is_initial}`、`max_length`、`constraints`、`semantics.readonly`、`ui`）、`ui_view_config` 三态（list/form/detail，列不裸 ID）、`relations`、`indexes`；状态机对象写 `document.state_field` + `transitions` + `rules(action_ref)`；守卫写 `guards` 并在服务/验证器登记。
2. **locked 枚举三处一致**：YAML `enum_values` ↔ 迁移 `NEW_ENUMS` 种子 ↔ DDL CHECK 同值。
3. **唯一索引省略 `tenant_id`**（生成器自动补前导）；多列唯一通过 `indexes(unique: true)`；部分唯一用 `type: partial` + `condition`。
4. **只追加/证据保护**：`channel_order_raw` 报文列不可改（触发器禁止 UPDATE `raw_payload/raw_payload_hash/raw_payload_version/external_order_no/raw_type/shop_id` 及 DELETE）；`channel_inbound_event.payload` 写入后只读（仅 `status/retry_count/error_message/processed_at` 可服务更新）；权限按 `category_config` + 迁移 `PERMISSION_SEED` 双落，幂等判重。
5. **迁移编号现状**：仓库最新 `v579`（`v578/v579` 已被 HCM 占用）；原占位（P0 v590/P1 v591/P2 v592）与全渠道占位冲突且 O4 依赖 `channel_shop` 顺序不符，按 §11.2 重排（**取代文首占位**）。

### 11.2 迁移编号重排（取代文首占位；跨两份 spec 一致）

| 迁移号 | 文件（占位命名） | 期次 | 内容 | 依赖 |
|---|---|---|---|---|
| `v587` | `v587__ecommerce_channel_metadata.py` | P0 | 5 表 DDL（YAML 生成一致）+ 12 组枚举 + 权限 + raw/event 只读触发器 | —（必须早于全渠道 O4） |
| `v589` | `v589__ecommerce_delivery_restriction.py` | P1 | 1 表 + 3 组枚举 + 权限 | v587, 全渠道 v586/v588 |
| `v592` | `v592__ecommerce_after_sale_settlement.py` | P2（顺延） | 3 表 + 8 组枚举 + 权限 + 触发器/索引 | v587, v589, 全渠道 v590/v591 |
| 全渠道侧 | `v586/v588/v591/v593/v594` | O1/O2/O3/O4/O-C4 | 见全渠道 spec §11.2（O3=v591，O4=v593，`validate` 枚举扩展=v594） | O4 依赖本 spec P0 v587 |

> 通用化收敛（§7.5）**不新增表、不占迁移号**：`v592` 仍为 P2、`v593` 仍为全渠道 O4；若收敛任务需要局部种子调整，复用既有迁移幂等重放，不另开重载迁移。
> v0.8 例外：`C4-T1` 的 `validate` 规则类型枚举扩展由全渠道 `v594` 承担（重建 `order_processing_rules`/`rule_hit_logs` CHECK + 枚举种子，不新增表）；本模块无 DDL，`C4-T2` 依赖 P2 `v592` 建表。

### 11.3 本 spec 9 个 BO 的 YAML 元数据落点

| 对象 | YAML | tenancy / org_scope | state_field · transitions | 删除/只读 | UI/菜单 |
|---|---|---|---|---|---|
| `channel_shop` | `channel_shop.yaml` | `tenant` / `global` | `status`；`activate/auth_expire/ren_authorize/disable` | `restrict`；`token_*`/`connection_id` 审计字段服务写 | `skip_auto_menu: true`；三态 |
| `channel_inbound_event` | `channel_inbound_event.yaml` | `tenant` / `global` | 无（服务驱动 status） | `restrict`；payload/hash/event id 写入后只读 | `skip_auto_menu: true`；三态（只读） |
| `channel_order_raw` | `channel_order_raw.yaml` | `tenant` / `global` | 无（服务驱动 parse_status） | 触发器禁改报文核心列/禁删；旧版本 `superseded` 只读 | `skip_auto_menu: true`；三态（只读） |
| `channel_order_ext` | `channel_order_ext.yaml` | `tenant` / `global` | 无（镜像字段） | `restrict`；仅 `seller_flag/remark` 可人工改，其余镜像只读 | `skip_auto_menu: true`；三态 |
| `channel_listing` | `channel_listing.yaml` | `tenant` / `global` | 无（`publish_status/sync_status` 镜像/同步状态，服务驱动） | `restrict`；`last_synced_*/last_error/sync_status` 只读 | `skip_auto_menu: true`；三态 |
| `delivery_restriction` | `delivery_restriction.yaml` | `tenant` / `global` | `status`；`cancel`（active→cancelled） | `restrict`；`region_code` 变更审计 | `skip_auto_menu: true`；三态 |
| `channel_after_sale` | `channel_after_sale.yaml` | `tenant` / `global` | 无（平台镜像状态，服务/事件驱动） | `restrict`；镜像状态、内部单引用、退款引用、物流/举证字段只读 | `skip_auto_menu: true`；三态 |
| `channel_settlement_bill` | `channel_settlement_bill.yaml` | `tenant` / `global` | `status`；`confirm`（matched/difference→confirmed，财务权限；匹配由服务驱动） | `restrict`；确认后整体只读（`field_policies`） | `skip_auto_menu: true`；三态 |
| `channel_settlement_line` | `channel_settlement_line.yaml` | `tenant` / `global` | 无（`match_status` 服务驱动） | `restrict`；匹配回填字段只读 | `skip_auto_menu: true`；三态（只读） |

**元数据修正（M-E）**：
- **M-E-1** `channel_code` 为**共享超集枚举**（`global/pos/web/miniprogram` + `taobao/tmall/jd/douyin/pdd/wechat_shop/xhs/kuaishou/dewu`）；本 spec `channel_shop.channel_code` 只允许平台码子集，新增守卫 `G-CS-4`（非平台码拒绝 `CHANNEL_CODE_NOT_PLATFORM`）；全渠道会员身份/能力矩阵复用同一枚举。
- **M-E-2** 唯一/索引（YAML 省略 `tenant_id`）：`channel_order_raw` 唯一 `[shop_id, raw_type, external_order_no, raw_payload_version]`（生成器补 tenant 前导）；`channel_order_ext` 唯一 `[sales_order_id]` 与 `[shop_id, external_order_no]`；`channel_listing` 唯一 `[shop_id, item_id]` 与 `[shop_id, external_sku_id]`；`delivery_restriction` 普通索引 `[region_code, status, valid_from, valid_to]`、`[carrier_id, status]`；`channel_after_sale` 唯一 `[shop_id, external_after_sale_no]`；`channel_settlement_bill` 唯一 `[shop_id, bill_no]`；`channel_settlement_line` 唯一 `[bill_id, line_no]`；名称与 §2 一致。
- **M-E-3** 只读/派生字段：`channel_order_raw`（payload/hash/version/报文字段触发器保护，旧版本 `superseded` 全字段只读）、`channel_inbound_event`（payload 只读）、`channel_order_ext`（除 `seller_flag/remark` 外镜像字段 readonly + `field_policies`）、`channel_listing`（`last_synced_*`/`last_error`/`sync_status` 服务写只读）、`channel_after_sale`（镜像/引用/金额/物流/举证只读）、`channel_settlement_bill/line`（金额/状态/匹配回填只读，确认后整体只读）均标 `semantics.readonly: true` + `ui.readonly`。
- **M-E-4** 状态字段策略：仅**动作/人工驱动**的对象写 `document.state_field + transitions + rules`（`channel_shop`、`delivery_restriction`、`channel_settlement_bill.confirm`）；平台镜像/管道状态（`channel_inbound_event.status`、`channel_order_raw.parse_status`、`channel_listing.publish_status/sync_status`、`channel_after_sale.status`、`channel_settlement_line.match_status`）作为普通 enum 字段 + 只读，不暴露 UI 非法迁移，由服务/事件驱动并写审计。
- **M-E-5** 守卫登记：`G-CS-1..4`、`G-COE-1..3`、`G-CL-1..3`、`G-CA-1..3`、`G-DR-1..2` 分别落 YAML `guards`（可元数据表达的，如状态映射白名单/必填）与服务验证器（跨表：`sales_order` 幂等、能力矩阵、可退金额等）；`channel_shop.status_mapping` 结构与目标事件白名单在服务/验证器校验并配测试；店铺级数据范围由服务过滤（不使用 `org_scope`）。
- **M-E-6** 枚举清单（locked，三处一致）：P0 12 组（`channel_code`、`channel_shop_status`、`channel_auth_type`、`channel_inbound_event_type`、`channel_inbound_event_status`、`channel_order_raw_type`、`channel_order_raw_parse_status`、`channel_listing_publish_status`、`channel_listing_mapping_status`、`channel_listing_price_sync_mode`、`channel_listing_stock_sync_mode`、`channel_listing_sync_status`）；P1 3 组（`delivery_restriction_type`、`delivery_region_level`、`delivery_restriction_status`）；P2 8 组（`channel_after_sale_type`、`channel_after_sale_status`、`channel_arbitration_status`、`channel_intercept_status`、`settlement_bill_type`、`settlement_bill_status`、`settlement_line_type`、`settlement_line_match_status`）。
- **M-E-7** 字段类型/关系：金额数量 `type: number` + `constraints`；`status_mapping/sync_config/raw_payload/payload/platform_fee_summary/invoice_info/items_mapping/platform_evidence_refs/arbitration.../raw_json` 用 `type: json`；时间用 `datetime`、日期用 `date`；`shop_id/sales_order_id/sales_order_line_id/item_id/bill_id/task_id/connection_id/carrier_id/default_location_id` 等声明 `relations(reference,N:1,可空)`；字符串按 §2 `max_length`。
- **M-E-8** 菜单/UI：9 个 BO 均 `skip_auto_menu: true`（配置/镜像/证据/账单，禁止自动生成 CRUD 菜单），YAML 必须写全 `ui_view_config` 三态；入口由 2 个读模型页面承载（`电商渠道接入异常台`、`平台售后与对账`），菜单/权限由迁移 `v587`/`v592` 显式播种并直查 DB 核对（不以 exit 0 为准）。
- **M-E-9** SSOT 触发器/约束在迁移中实现并在契约测试断言：raw 版本行 append-only；event payload 只读；ext 仅 `seller_flag/remark` 可人工改；bill `confirmed` 后只读；`channel_settlement_line` 唯一 `(bill_id, line_no)`；外键删除 `restrict`。

### 11.4 细化任务卡与文件清单（对应 §7）

| 任务卡 | 交付文件（建议路径，遵循仓库既有布局） | 迁移/元数据 | 验收补充 |
|---|---|---|---|
| `P0-T1` | `meta/schemas/{channel_shop,channel_inbound_event,channel_order_raw,channel_order_ext,channel_listing}.yaml`；`generated_schema.sql`；`meta/migrations/v587__ecommerce_channel_metadata.py`；`meta/tests/ecommerce/test_ecommerce_channel_metadata_contract.py` | v587：5 表 + 12 枚举 + 权限 + raw/event 触发器 | lint/`validate_ui_view_config`/`sync_schema` 通过；三处一致；部分/复合唯一索引断言；触发器拒改 raw 版本/拒删；迁移幂等与回滚（直查 DB） |
| `P0-T2` | `meta/services/channel_adapter_registry.py` + `meta/services/channel_adapters/<首个平台>.py`（授权/验签/DTO/地址解密接口）；`channel_shop_service.py`；token 临期/刷新任务；API `/api/ecommerce/channel-shops*`；测试 | 复用 `channel_shop` | 未注册适配器/过期店铺拒绝；凭据仅引用；验签失败审计；激活/停用审计 |
| `P0-T3` | `meta/services/channel_ingest_service.py`（回调入口/轮询/worker CAS/重试/死信 task）；`channel_order_raw` 版本追加服务；API `inbound`/`inbound-events`/`order-raw`；测试 | 无新表 | 重复/重放/乱序/版本追加不重单；旧版本 `superseded` 只读；死信 task；压测基线 |
| `P0-T4` | `meta/services/channel_order_map_service.py`（映射校验/地址解密 PII 审计/转 `sales_orders`+`channel_order_ext`/异常 task/remap）；测试 | — | 幂等键 `(order_source, source_order_no)`；缺映射/解密失败/未知状态进 task；ext 镜像不回写；PII 无明文日志 |
| `P0-T5` | `channel_listing_service.py` + API；`channel_exception_service.py` / 读模型 `/orders`、`/exceptions`；`status_mapping` 校验/版本/审计；OpenAPI 同步；测试 | — | 异常队列闭环；映射冲突阻断；读模型只读可溯源；跨店拒绝+审计 |
| `P0-T6` | 契约/幂等/SSOT/架构守卫/E2E 测试 | — | `test.py --file` 全绿；`--failed` 无回归 |
| `P1-T1` | 规则接入适配（调用全渠道 `omni_rule_engine`，B2C 白名单种子）；`channel_rule_service.py`；测试 | `v589` 之前：规则种子在 `v589` 同批或随全渠道 `v588` | 自动审单/挂起/拆合/赠品用例；命中日志回溯；无平台 if-else |
| `P1-T2` | `meta/services/channel_inventory_sync_service.py`（调 `omni_atp_service` 透传 `listing_override`、合并防抖、批量重试、阈值下架 task、价格同步）；测试 | — | 不重写 ATP 公式；不超卖；同步失败/死信/回执断言 |
| `P1-T3` | `delivery_restriction_service.py` + API；`meta/migrations/v589__ecommerce_delivery_restriction.py`；规则条件字段接入；测试 | v589：1 表 + 3 枚举 + 权限 | 停发/承运商不可用过滤；候选为空兜底 task；审计 |
| `P1-T4` | `channel_waybill_service.py`（取号/打印/发货回传/一单多包/轨迹/揽收超时/虚假发货/隐私号续期）；测试 | — | 幂等/重试/超时升级；能力不支持降级；合规风险任务 |
| `P1-T5` | 取消/改址/拦截协同（`change_requests` 接入、释放预占、回传）；测试 | — | 改址阶段门禁；取消幂等；释放预占回归 |
| `P1-T6` | 契约/权限/PII/并发/回归测试 | — | 全绿；`--failed` 无回归 |
| `P2-T1` | `meta/schemas/channel_after_sale.yaml` 等 3 YAML；`generated_schema.sql`；`meta/migrations/v592__ecommerce_after_sale_settlement.py`；`channel_after_sale_service.py`（镜像/同步/SPI 举证/退货面单）；`test_ecommerce_settlement_metadata_contract.py` | v592：3 表 + 8 枚举 + 权限 | 三处一致；镜像状态只读；触发器/唯一键；重复事件幂等 |
| `P2-T2` | 售后执行桥接（触发全渠道 `after_sale` 策略/执行/退款请求；不重复实现）；测试 | — | 仅退款/退货退款/换货/补发用例；镜像不反写执行事实；超时仲裁任务 |
| `P2-T3` | `channel_settlement_service.py`（导入/匹配/差异 task/确认只读）；API；测试 | — | 重复导入幂等；订单/SKU/售后/费用匹配；差异有原因+task；财务确认权限 |
| `P2-T4` | 财务域利润/凭证接口输入（只读查询/事件；不建财务表）；`channel_invoice` 上传流程（发票域→SPI→`invoice_info` 回写）；测试 | — | 利润输入口径财务确认；发票上传幂等/失败 task；不进第二份财务流水 |
| `P2-T5` | 契约/权限/SSOT/回归测试 | — | 全绿；`--failed` 无回归 |

**落地顺序与验证**：每期按「YAML → 生成器刷新 `generated_schema.sql` → 迁移（DDL 逐字一致/枚举三处/权限/触发器/种子）→ 服务/适配器/API → 测试」推进；迁移提供 `verify()` 与回滚说明，改完直查 DB/Read 验证（L5）；测试统一 `python d:\filework\test.py --file <path>` / `--failed`（禁 pytest）。

### 11.5 通用化收敛文件清单（对应 §7.5；本模块无 DDL；`C4` 依赖全渠道 `v594`）

| 任务卡 | 主要文件 | 迁移/元数据 | 验收补充 |
|---|---|---|---|
| `C0-T1` | `meta/services/omni_order_rule_service.py`（新）；`meta/services/channel_rule_service.py`（薄壳）；`meta/services/omni_order_flow_service.py`（改依赖）；`meta/tests/omni/test_omni_ssot_guard.py`（`G-GEN-1`） | 无 | 依赖方向扫描；兼容壳行为回归；调用方零改动 |
| `C1-T1` | `meta/services/omni_after_sale_service.py`、`meta/api/omni_after_sale_api.py`、`meta/server.py`（注入 `refund_port`）；`meta/tests/omni/test_omni_after_sale_service.py` + ecommerce 回归 | 无（如 BO 动作缺退货单价规则按需在既有迁移幂等补充） | 金额/守卫/幂等/退款 L1 回执直查 DB；case 走 `CaseService`；无直写事实表 |
| `C1-T2` | `meta/services/channel_rule_service.py`（`plan_fulfillment` 门面）、`meta/services/omni_order_flow_service.py`、`meta/services/omni_routing_service.py`；相关测试 | 无 | 路由/停发/ATP/`decision_key` 一致；无 first_fit 分配残留 |
| `C1-T3` | `meta/services/channel_waybill_service.py`（瘦身）、统一发货落库服务（`omni_order_flow_service` 或领域服务）；相关测试 | 无 | 单 writer 扫描；一单多包/重复回传幂等 |
| `C1-T4` | `meta/services/channel_order_change_service.py`、`change_requests` 接入；相关测试 | 无 | 取消/改址门禁与幂等；预占释放时序直查 DB |
| `C2-T1` | B2B 销售单确认/审核动作处理器、`meta/services/omni_order_flow_service.py`；测试 | 无（复用既有 B2B 默认规则种子） | B2B 与平台单同链路；规则命中写 `rule_hit_log`；未命中 fail-closed |
| `C2-T2` | E2E/回归用例（平台单、B2B 单、POS 售后） | 无 | 全绿；`--failed` 无回归 |
| `C3-T1` | `meta/services/channel_exception_service.py`（投影收口）、`omni_read_model_service.py`；测试 | 无 | 只读/可重建；旧路由兼容壳 |
| `C3-T2` | `meta/services/channel_inventory_sync_service.py`；取价接入；测试 | 无 | 取价与内部价表一致；无 `internal_price` 测试注入 |
| `C3-T3` | `meta/tests/omni/test_omni_ssot_guard.py`（`G-GEN-1..7`）、回归 | 无 | 全绿；`--failed` 无回归 |
| `C4-T1` | `meta/services/channel_rule_service.py`（审单薄壳 `validate` 顺序接入）、`meta/services/omni_order_rule_service.py`（共享 `validate` 执行与错误码，全渠道所有）、`meta/api/omni_*.py`（错误码/权限）；测试 `meta/tests/omni/test_omni_validate_rule.py`、ecommerce 审单回归、`meta/tests/omni/test_omni_ssot_guard.py`（`G-GEN-8`） | 依赖全渠道 `v594`（`validate` 枚举）；本模块无 DDL | 阻断无预占/无履约行；平台单默认 skip 幂等留痕；错误码契约 |
| `C4-T2` | `meta/services/channel_rule_service.py`（`plan_fulfillment` 归因透传）、`meta/services/channel_after_sale_service.py`（P2 建表后：镜像透传/错误码映射，不反写）、`meta/api/omni_*.py`（预览/只读投影）；测试 `meta/tests/omni/test_omni_after_sale_extensions.py`、`test_omni_routing_dry_run.py`、ecommerce 售后回归 | 依赖 P2 `v592` 建表与全渠道 `v594`；本模块无新增 DDL | 镜像不反写；错误码与归因字段契约一致；dry-run/preview 不落库 |
| `C4-T3` | 平台异常单/客服入口（`meta/services/channel_exception_service.py` 薄入口或 `meta/api/ecommerce/*`）、`meta/services/omni_order_flow_service.py`（`intake_order(source='agent')`）、`meta/services/omni_read_model_service.py`（case 360）；测试 `meta/tests/omni/test_omni_agent_intake.py`、`meta/tests/omni/test_omni_ssot_guard.py`、ecommerce 回归 | 无 | 权限/审计可查；补偿超阈值走审批；case 360 只读可重建；`--failed` 无回归 |

### 11.6 单一事实与元数据模型驱动实现细化（v0.8，对应 §7.5 与 v0.7 增量）

**基线（2026-12-16 核对仓库）**：已落地 P0 `v587`（`channel_shop`/`channel_inbound_event`/`channel_order_raw`/`channel_order_ext`/`channel_listing` 5 表）与 P1 `v589`（`delivery_restriction`），全渠道 O1–O3（`v586`/`v588`/`v590`/`v591`）已落地；未落地：P2 `v592`（`channel_after_sale`/`channel_settlement_bill(_line)` 3 表）、全渠道 O4 `v593`、收敛 `C0`–`C4` 与 `O-C0`–`O-C4`。`channel_after_sale_service.py` 尚未存在（`C4-T2` 随 P2 建表落地）。

**元数据与 SSOT 约束核对**：

| # | 约束/现状（仓库实测） | 实现要求 | 落点 |
|---|---|---|---|
| M-C-1 | 平台侧无新枚举/新表；`validate` 规则类型枚举与 CHECK 属全渠道 `order_processing_rules`/`rule_hit_logs` | 本模块**无 DDL**；`C4-T1` 依赖全渠道 `v594` 先落地，再接入规则类型；`allocation` 不落枚举 | `C4-T1`、全渠道 `v594` |
| M-C-2 | `rule_hit_logs` 实际列为 `is_matched`（无 `matched`）、`outcome` 含 `skipped`、唯一索引 `uidx_rule_hit_trace(tenant_id, trace_key, rule_id, rule_version)` | 平台单未配 `validate` 时的日志统一写 `is_matched=0, outcome='skipped', rule_id=0, rule_version=0, trace_key='so:<order_id>:validate'`（0/0 幂等，重复审单不重复写）；阻断/放行写 `blocked`/`applied`；平台不另写规则日志表 | `channel_rule_service`、`omni_order_rule_service` |
| M-C-3 | 规则/路由/售后执行服务属全渠道（`O-C0`/`O-C1` 后单一入口）；本模块只做平台适配与薄壳 | `channel_rule_service` 不复制 `validate`/`review` 逻辑；`channel_after_sale_service` 只做平台镜像→全渠道调用与错误码映射，不直写 `sales_orders`/`inventory_*`/退款状态；`plan_fulfillment` 只透传归因字段 | `channel_rule_service`、`channel_after_sale_service` |
| M-C-4 | P2 建表（`channel_after_sale`/`channel_settlement_*`）未落地；YAML 9 个 BO 已定义（§11.3） | `C4-T2` 的售后透传必须晚于 `v592` 建表；不因 v0.7 增字段（条件/动作均为 JSON 规则 DSL，不入 `channel_after_sale` 列）；账单/结算不涉及 v0.7 | `v592`、`channel_after_sale.yaml`（不变） |
| M-C-5 | 取价/库存/发货/取消执行委托领域服务（`C0`–`C3`） | `C4` 不得绕过统一执行层（如平台单补偿/改价不得直写订单金额）；代理下单走 `intake_order(source='agent')` 同一链路与权限/审计 | `omni_order_flow_service`、`G-GEN-2/5` |

**`C4` 子任务拆解（文件/动作级）**：

| 子任务 | 依赖 | 交付 | 验收（命令/直查） |
|---|---|---|---|
| `C4-T1` 平台审单 `validate` 接入 | 全渠道 `v594`、`O-C4-T2`、`C1-T2`、`C2-T1` | `channel_rule_service` 薄壳改为调用 `omni_order_rule_service.run_order_rules`；审单上下文补平台快照字段（`channel/shop_id/order_source/order_amount/line_qty/payment_status/risk_level/item_tag` 等）；未配规则写 skip 幂等日志；阻断返回前不调用预占/路由/建履约行；`meta/api/omni_*.py` 错误码映射 | 直查 `rule_hit_logs`：平台单默认 1 条 `is_matched=0/outcome='skipped'/rule_id=0/rule_version=0`；阻断时 `inventory_reservation`/`inventory_lock`/`fulfillment_orders` 无新增；`validate` 先于 `review` 仅一次；ecommerce 审单回归全绿 |
| `C4-T2` 平台售后透传与路由归因 | `v592`、全渠道 `O-C4-T3/T4` | `channel_after_sale_service`（P2 新建）：平台售后落镜像后调用全渠道 `after_sale` 策略与执行，透传 `apply_return_fee`/`chargeback_deduction`/`early_refund_on_first_scan`/`assign_disposition` 结果与错误码；`channel_rule_service.plan_fulfillment` 透传 `candidates[]`/`excluded_best`/`decision_cost_gap`/`policy_reason`（只读） | 镜像表只读状态/引用，内部退货/库存/退款变化只经全渠道委托服务（直查 `inventory_transaction`/`sales_orders` 血缘）；错误码契约；dry-run/preview 前后 DB 快照不变；`v592` 回滚安全 |
| `C4-T3` 客服代理下单/补偿/warranty/case 360 与守卫 | `C2-T1`、全渠道 `O-C4-T5` | 平台异常单/客服入口接 `intake_order(source='agent', operator_id)` 权限与审计；补偿/免费补发预算上限复用审批阈值参数（`approval`/`audit_logs`，不建表）；warranty 走 `after_sale`+`warranty_status`；case 360 只读聚合 `omni_order_view`；`test_omni_ssot_guard.py` 增 `G-GEN-2`/`G-GEN-8`/`G-GEN-11` 平台断言与 `test_omni_agent_intake.py` | 无权限拒绝/有权限审计可查；超阈值生成审批；case 360 可重建只读；守卫全绿；`python d:\filework\test.py --failed` 无回归 |

**实施顺序**：`v594`（全渠道）→ `O-C0`/`C0` → `O-C1`/`C1` → `O-C2`/`C2` → `O-C3`/`C3` → `C4-T1`（依赖 `v594` 与 `O-C4-T2`，可先于 P2）→ `C4-T2`（依赖 `v592` 与 `O-C4-T3/T4`）→ `C4-T3`（依赖 `v594`/`C2-T1`/`O-C4-T5`）→ 全渠道 O4 `v593` 可并行。每步验收：`python d:\filework\test.py --file <path>`（禁 pytest，L1）；DB 直查（L5）；`generated_schema.sql` 只由生成器产出；本模块不新增表/不新增迁移号（`v592`/`v593` 不变）。

---

## CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-15 | 由 `research-b2c-ecommerce-module-2026-12-15.md`（v0.2 §11 平台售卖模式）细化：冻结 9 张新表（`channel_shop`、`channel_inbound_event`、`channel_order_raw`、`channel_order_ext`、`channel_listing`、`delivery_restriction`、`channel_after_sale`、`channel_settlement_bill`、`channel_settlement_line`）、字段/索引/守卫/状态机、状态映射与事件白名单、规则扩展契约（复用全渠道 `order_processing_rule`/`rule_hit_log`）、库存同步防超卖公式、停发/面单/发货回传、售后闭环、账单对账、适配 SPI、API/事件/错误码、权限/PII/审计、P0–P3 任务卡与门禁 DoD、Q1–Q10 默认验收 |
| v0.2 | 2026-12-15 | 与全渠道 spec 跨文档对齐：§1.2 明确单一所有者（规则白名单归全渠道、`channel_settlement_bill`/`channel_shop`/`delivery_restriction` 归本 spec）；§3.3 ATP 改为透传 `listing_override` 由 `omni_atp_service` 一次计算（新增 `fixed_virtual_approval_id`）；§3.5 增加与全渠道售后入口/`cases`/幂等键/事件契约衔接；迁移依赖（O4 晚于 P0、P1/P2 依赖 O1/O2/O3/O5）；CHANGELOG 记录 |
| v0.3 | 2026-12-15 | 头部产品缺口补充（`research-omnichannel-b2c-benchmark-gap-2026-12-15.md`）：`channel_order_ext` 增 `is_pre_sale/pre_sale_ship_at`；`channel_after_sale` 增 `return_tracking_no/return_shipped_at/return_received_at/platform_evidence_refs`；§3.2 预售单处理；§3.4 复用 `carrier_capability` 快递优选；§3.5 退货物流/收货/举证；新增 §3.7 发票上传/隐私号续期/揽收超时与虚假发货风险；§4.3 C6 合规监控；SPI 增 `get_return_label`/`submit_after_sale_evidence`/`upload_invoice`/`refresh_privacy_number`；task_kind/事件/错误码/验收/测试补充 |

| v0.4 | 2026-12-15 | 单一事实审视（§2.12）：`channel_order_raw` 改版本追加（唯一键含 `raw_payload_version`，旧版本 `superseded` 只读；F-E-1）；事件 payload 与 raw 边界（F-E-2）；ext 镜像/投影与真源矩阵（F-E-3/4/6）；`buyer_id`≠会员身份（F-E-4）；`channel_listing` 为映射真源（F-E-5）；售后镜像不反写执行/财务（F-E-7）；平台价/同步回执不污染内部价/库存（F-E-8）；新增守卫 `G-COE-3/G-CL-3/G-CA-3`、SSOT 测试与验收 |
| v0.5 | 2026-12-15 | 元数据模型驱动审视与实现方案（§11）：迁移重排（P0 `v587`/P1 `v589`/P2 `v591`；最新库 `v579`、`v578/v579` 已被 HCM 占用）；9 个 BO 的 YAML 落点/tenancy/org_scope/状态机策略/三态 UI+`skip_auto_menu`；`channel_code` 共享超集+平台子集守卫 `G-CS-4`（M-E-1）；唯一索引/只读字段/只追加触发器/23 组 locked 枚举/JSON/关系（M-E-2..9）；P0–P2 任务卡文件清单与验收（§11.4） |
| v0.6 | 2026-12-16 | B2C/B2B 通用化审视与收敛契约（§2.13）：明确本模块=渠道接入层、执行层委托统一订单执行层；`delivery_restriction` 升级为共享配送限制配置；新增通用化矩阵与 9 项收敛项 `C-E-1..C-E-9`（审单/预占归位、履约计划并入单一路由、售后执行委托退货/零售退货/库存过账/退款/case 服务、发货单一 writer、取消改址统一 `change_requests`、读模型统一、取价接内部真源、B2B 入口挂接 `intake_order`）；新增守卫 `G-GEN-1..7`；新增 §7.5 收敛任务卡 `C0–C3` 与 §11.5 文件清单；不新增表/不占迁移号（`v592` P2、`v593` O4 不变）；同步修正 §0.18/§0.21 过期迁移号 |
| v0.7 | 2026-12-16 | 头部 OMS 研究回写（`research-omni-b2b-b2c-unification-benchmark-2026-12-16.md`）：平台侧接入 `validate` 预占前校验（§2.11/§3.2，先于 `review`，平台单默认无阻断规则）；`after_sale` 精细化扩展字段/动作（§2.11/§3.5：分段资格、退货费/扣款证据、首扫即退、disposition 映射委托过账、warranty，规则契约唯一登记处仍为全渠道 §4.6.1/§4.5.1）；客服代理下单/补偿预算/warranty/case 360 引用全渠道 §4.5.2；路由归因字段透传（`candidates[]`/`excluded_best`/`decision_cost_gap`）；新增 §7.5 `C4-T1` 任务卡与 §11.5 文件清单；不新增表、不占迁移号（`v592`/`v593` 不变） |
| v0.8 | 2026-12-16 | 单一事实与元数据模型驱动实现细化（§11.6）：核对仓库基线（P0 `v587`/P1 `v589` 已落地，P2 `v592` 未落地）；更正 `validate` 枚举约束——本模块无 DDL，依赖全渠道 `v594`（`order_processing_rules`/`rule_hit_logs` CHECK 重建）；`rule_hit_log` 跳过契约对齐实际列 `is_matched=0, outcome='skipped', rule_id=0, rule_version=0`（`uidx_rule_hit_trace` 幂等）；`C4` 拆为 `C4-T1..T3`（§7.5/§11.5/§11.6）并新增 M-C-1..5 约束矩阵；修正 §7.1/§7.2 标题过期迁移号（`v590`/`v591` → `v587`/`v589`） |

## 上游与参考

- 研究：`docs/specs/research-b2c-ecommerce-module-2026-12-15.md`（v0.2 §11 为准；v0.1 作未来自营对照）
- 全渠道：`docs/specs/spec-omnichannel-module-scope-2026-12-15.md`（v0.1：`order_processing_rule`/`rule_hit_log`、`inventory_policy`、ATP、售后策略、`cases`/`task`）
- 架构：`docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md`（v39：单一事实、G1–G10、T23–T30、拆合单/换货 G7/配额 G5）
- 集成：`docs/specs/spec-integration-module-2026-11-15.md`；安全：`docs/specs/spec-pii-permission-adaptation-2026-12-15.md`
- 既有对象：`meta/schemas/sales_order.yaml`、`sales_order_line.yaml`、`channel_*`（本 spec 新建）、`inventory_*`、`fulfillment_order.yaml`、`fulfillment_order_line.yaml`、`shipment.yaml`、`carrier.yaml`、`freight_order.yaml`、`change_request.yaml`、`integration_connection.yaml`、`task_run.yaml`、`task.yaml`、`promotions.yaml`、`case.yaml`
