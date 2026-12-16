# Spec：全渠道（Omnichannel / Unified Commerce）模块范围与对象契约（统一库存 · 门店履约 · 通退通换 · 会员 OneID · 结算归属）

> 状态：**评审稿 v0.8（2026-12-16：v0.8 单一事实与元数据模型驱动实现细化见 §11.6/§11.2/§7.8（`validate` 枚举迁移 `v588`、`rule_hit_log` 落库对齐 `is_matched/outcome`、`O-C4-T1..T5` 拆解与守卫断言）；v0.7 头部 OMS 研究回写见 §1.7.6/§2.4.3/§4.3/§4.5.1–4.5.2/§4.6.1/§5.2/§6.1–6.2/§6.6/§7.8/§11.5，对应 `R-OMNI-1/7/9/10` 与预留边界 `R-OMNI-2/3/5/6/8`；v0.6 B2C/B2B 通用化边界与收敛契约见 §1.7/§7.8/§11.5；v0.5 元数据模型驱动审视与实现方案/文件清单/迁移重排见 §11；v0.4 单一事实审视见 §1.6；v0.3 头部产品缺口补充；v0.2 跨文档对齐见 §1.5；待冻结 D-O1…D-O15 与 Q1–Q12 默认值）**。本文把 `research-omnichannel-retail-2026-12-15.md`（v0.1）的研究结论细化为可实施规格：对象字段级契约、状态机、规则/算法口径、权限与审计、API/事件契约、分期任务卡与测试门禁。
> 上游：`research-omnichannel-retail-2026-12-15.md`（全渠道研究）、`research-b2c-ecommerce-module-2026-12-15.md`（v0.2 §11 平台售卖收缩版）、`spec-oms-supply-chain-unified-architecture-2026-12-06.md`（v39：G1–G10 / T23–T30 / 单一事实）、`spec-retail-module-scope-2026-12-13.md`（v0.23：R1–R6 已落地、D-R15/D-R16/D-R98）、`spec-pii-permission-adaptation-2026-12-15.md`（PII/revealable 口径）、`spec-integration-module-2026-11-15.md`。
> 范围：只做**范围、对象契约、状态机、规则口径、分期任务卡**，不含实现代码；字段级以「对象契约表」表达（非 DDL，落地时按 DDL 规范转 YAML）。
> 迁移号占位（**已被 §11.2 分配表取代，以 §11.2 为准**）：仓库最新迁移 `v585`（O3 已落地，`v584` 为 task_kind 扩展前置）；本 spec 实现分配 O1=`v580`、O2 种子=`v582`、O3 种子=`v585`、O4=`v587`（B2C P0=`v581`、P1=`v583`、P2=`v586`，P0 必须早于 O4）。
> 跨 spec 依赖：`channel_shop` 由 `spec-b2c-ecommerce-module-scope-2026-12-15.md` P0 所有（`v581` 落地）；**全渠道 O4（平台会员绑定）必须晚于 B2C P0 建表**；B2C P1 依赖本 spec O1/O2（策略/ATP/规则引擎），B2C P2 依赖 O3/O5（售后策略/财务对账）。规则/ATP 的跨 spec 口径见 §1.5。

---

## 0. 实现契约摘要（实现期只读本节）

| # | 问题 | 冻结口径 |
|---|---|---|
| 0.1 | 全渠道是否新交易系统 | **否**。全渠道 = 策略配置 + 编排 + 读模型/投影，归属 `domain=omnichannel`（策略/规则/读模型）与 `domain=member`（会员子域）；不建 `omni_orders` / `omni_inventory` / `omni_member` 第二套事实表 |
| 0.2 | 交易事实归属 | 订单/退货/换货 = `sales_orders`（`channel='ecommerce'` / `document_category=return|exchange`）；POS 即时成交 = `retail_transactions`；库存 = `inventory_balance` / `inventory_transaction` / `inventory_reservation` / `inventory_lock` / `inventory_allocation_rules` / `inventory_quota_ledger`；履约 = `fulfillment_orders` / `fulfillment_order_lines` / `fulfillment_pickup(_lines)` / `deliveries` / `shipments` / `handling_units` |
| 0.3 | 新建表（本 spec 冻结） | O1：`location_fulfillment_profile`、`inventory_policy`、`order_processing_rule` + `rule_hit_log`（4 张）；O4：`member_account`、`member_identity`、`member_tier`、`member_growth_ledger`、`member_consent`、`member_merge_log`、`member_channel_capability`（7 张）；共 **11 张**。O5 结算/归属对象归财务域另立 spec（§2.7 只冻结输入口径） |
| 0.4 | 复用不建表 | `location`（已有 org_id/party_id/location_type/warehouse_role/calendar_id/geo/time_zone）、`fulfillment_source_profile`、`fulfillment_routing_rule`（≠ 本 spec 的 `order_processing_rule`，前者选工作流模板、后者做全渠道业务规则）、`inventory_reservation`（`demand_object_type` 已含 `stock_display`/`stock_safety`，`peg_type` 已含 soft/hard）、`inventory_lock`、`fulfillment_pickup(_lines)`、`cases`/`service_request`/`holds`/`task`/`approval`、`promotions*`、`party`/`party_addresses`、`audit_logs`、`integration_connection`/投递/staging/`task_runs` |
| 0.5 | 四层库存实现 | 不建库存流水新表：①实物在架 = `inventory_balance`；②展示/安全缓冲 = `inventory_reservation`（`demand_object_type=stock_display/stock_safety`，按 `inventory_policy` 生成/刷新）；③渠道配额 = `inventory_allocation_rules` + `inventory_quota_ledger`（G5）；④ATP = 只读计算服务（§4.1）。硬锁 = `inventory_reservation(peg_type='hard')`（提货/发货预占）+ `inventory_lock`（物理冻结）；软锁 = `inventory_reservation(peg_type='soft')`（未支付占用，TTL 释放） |
| 0.6 | ATP 口径 | `ATP(location,item) = max(0, on_hand_available − active_reservations − active_locks − safety_buffer − display_lock − channel_committed)`，逐项可解释（返回明细，§6.1）；**不足即拒绝，不静默超卖**；缓存版本号 `atp_version` 供 UI 展示 |
| 0.7 | 门店履约档案 | `location_fulfillment_profile` 1:1 挂 `location`（`location_id` 唯一）：是否可发货/自提/即时配送、截单时间、日产能与当前负载、安全库存/缓冲、默认发货仓/退货地址、停发/暂停、履约优先级、加盟/寄售排除；**产能/负载为运行期派生（只读）或读模型，不双写** |
| 0.8 | 路由规则 | `order_processing_rule(rule_type='route')`：硬过滤（能力开关/经营状态/停发/加盟排除/时段/距离）→ 5 维加权打分（时效、库存深度、成本、产能负载、拆合/赠品）→ 选中写入 `fulfillment_order_line.location_id` 与 `decision_key`；规则未命中按 `default_action`；**不得硬编码门店/平台/停发** |
| 0.9 | 门店作业 | 复用 `task`（`doc_ref_type='fulfillment_order_line'`/`fulfillment_pickup`，`task_kind=store_pick|store_pack|store_handover|pickup_verify|return_inspect|replenish`）+ `fulfillment_pickup(_lines)`；门店工作台 = 读模型（§6.3）；超时重派走 OMS 改派（`change_requests`/改派规则 `rule_type='redispatch'`） |
| 0.10 | BOPIS 可提口径 | 下单/选店校验**行级** ATP（整单在自提店满足或按行拆单/换店/调拨，遵循 Shopify「全单有货才可提」默认，可由规则 `allow_partial_pickup` 放开）；`fulfillment_pickup` 一次性核销码 + `fulfillment_pickup_lines` 部分提货 + `pickup_expires_at` 到期回收 |
| 0.11 | 通退通换 | 入口 = `cases`（`case_type` 新增按钮/类型：全渠道售后）+ `service_request`（需要派工/多组织）；策略 = `order_processing_rule(rule_type='after_sale')`；执行 = 线上原单走 `sales_orders(return)`、POS 原单走 `retail_returns`；**BORIS 优先**；换货 = 退货单 + 替换单（G7，`replacement_of_order_id`/`exchange_mode`），差价走 credit/debit memo |
| 0.12 | 退款路径 | 按原单类型与策略配置：线上原单 → 原支付渠道/平台退款；门店原单 → 门店收银原路/现金/授权退；跨渠道退款**不强行统一**，落 `refund_mode`/`refund_channel` 并审计；L1 支付/退款执行归财务域 |
| 0.13 | 会员 OneID | 新增 `domain=member`：以 `member_account` 为主，`member_identity` 归并（手机号规范化哈希 / unionid / openid / 会员卡号 / 平台会员号），`member_tier` 等级定义 + `member_growth_ledger` 单点积分成长账本（只追加）；平台权益按 `member_channel_capability` 矩阵拒绝/降级，**不承诺全渠道全权益通**；储值/礼品卡二期（独立负债账本，归财务） |
| 0.14 | 会员与业务表连接 | 订单/POS 只存 `member_ref`（= `member_account.member_no`，与零售 R-14 一致）；`customer_accounts` 仍是 B2B，不复用；归并/合并/解绑写 `member_merge_log` + `audit_logs` |
| 0.15 | 价格/促销 | 复用 `rate_table/rate_record/pricing_determination` 与 `promotions*`（`channel` 枚举扩展 `ecommerce`/`all` 语义按 domain-rule 完成）；平台外部优惠只在 `channel_order_ext`/`channel_after_sale` 记录与对账，不双写价格 |
| 0.16 | 结算/业绩归属 | 规则统一复用 `order_processing_rule(rule_type='settlement')` + `rule_hit_log`（**不另建 `settlement_rule` 表**）；计算/归属事实/凭证归财务域（O5）；零售日结 `store_day_closes` 只算门店钱箱/交易，**不混线上履约**；门店全渠道贡献走读模型 `store_performance_view`（只读投影） |
| 0.17 | 离线 POS | 先交付 retail T4（`v578`）；全渠道只定义仲裁规则：本地成交（`is_offline=1`, `occurred_at` 时间戳）优先于线上软锁；恢复后回传 → 若冲突则线上单改派/退款，差异进盘点调整 + `tasks` |
| 0.18 | 即时零售/O2O | O6 独立适配面（美团闪购/饿了么/京东秒达/淘宝闪购/抖音小时达 + 同城配送），复用 `channel_shop`/`channel_order_raw`/集成连接；不阻塞 O1–O5 |
| 0.19 | 加盟/寄售 | 默认不共享：`location_fulfillment_profile.share_policy='excluded'`（或 `location_party` 权属判定），只做展示/引流不参与 ATP/路由；共享需前置权属与内部结算协议 |
| 0.20 | 权限/PII | 新权限码：`location_fulfillment_profile:*`、`inventory_policy:*`、`order_processing_rule:*`、`member_account:*`/`member_identity:*`/`member_tier:*`/`member_growth_ledger:*`/`member_consent:*`；会员手机号等 PII 走 `semantics.pii` + revealable + `audit_logs`；跨店查单需数据范围+审计 |
| 0.21 | 读模型 | `omni_order_view`（`sales_orders`+`retail_transactions`+`channel_order_ext`+`cases`/售后+履约/退款投影）、`atp_view`、`store_fulfillment_task_view`、`store_performance_view`、KPI 指标；**只读、可重建、不双写事实** |
| 0.22 | 迁移与开关 | 新表按 `tenant_id` 隔离；配置表不自动挂菜单（`skip_auto_menu`）；功能开关按租户/门店配置在 `inventory_policy`/`location_fulfillment_profile` 的 `is_enabled`，不引入代码级 feature flag |
| 0.23 | 测试入口 | 统一 `python d:\filework\test.py --file <path>` / `--failed`（禁 pytest，L1）；每个期次附契约/状态机/门禁测试与 DoD（§8） |
| 0.24 | 分期 | O1 门店档案+共享库存/ATP（`v580`）→ O2 门店履约（种子 `v582`）→ O3 BORIS 售后（种子 `v585`，已落地）→ O4 会员 OneID+统一视图/客服（`v587`）→ O5 财务域结算（`v589+` 另排）→ O6 按业务触发；先 1 区域 + 1–2 直营门店试点 |
| 0.25 | 头部缺口补充（v0.3） | 不新增表：复用 `delivery_slot`（取货/路边自提时段容量）+ `carrier_capability`（承运商服务级别/能力）与 route 参数；新增流程/API/字段：承诺重算与短拣替代（§4.10）、BOPIS 附近门店/时段/curbside（§3.3/§6.1）、RMA/退货物流/取件（§3.4）、客服操作矩阵（§5.2）、会员归属门店 `home_location_id`（§2.5.1） |
| 0.26 | 元数据模型驱动实现（v0.5） | 以仓库 BO YAML+生成器为建表唯一真源；迁移分配见 §11.2（O1 v580 / O2 种子 v582 / O3 种子 v585 / O4 v587；B2C P0 v581 早于 O4）；11 个 BO 的 YAML 落点/枚举三处一致/部分唯一索引/只读字段/只追加触发器/权限/菜单入口（§11.3）；任务卡文件清单与验收见 §11.4；`channel_code` 为统一超集枚举（§11.3 M-O-1） |
| 0.27 | B2C/B2B 通用化边界与收敛（v0.6） | 全渠道=**策略/编排/读模型层**（统一订单执行层），B2B 直销、门店 POS、平台电商共用；本 spec 及 B2C 模块禁止自建审单/路由/发货落库/退货过账/退款/case 状态第二套执行路径，一律委托领域服务（§1.7）；红线 `O-GEN-1..8` + 守卫 `G-GEN-1..7`（`test_omni_ssot_guard.py`）；`delivery_restriction` 升级为共享配送限制配置；收敛任务卡 `O-C0–O-C3`（§7.8）与文件清单（§11.5）；**不新增表、不占迁移号**（`v586` P2、`v587` O4 不变）；`C0/C1` 先于 B2C P2 |
| 0.28 | 头部 OMS 研究回写（v0.7） | 回写 `R-OMNI-1/7/9/10`：新增 `rule_type='validate'` 预占前资格校验（§2.4.3/§4.6.1，动作 `allow_order/hold_for_validation/reject_order/require_approval`，只读账户快照字段，缺失 fail-closed）；`after_sale` 扩动作 `apply_return_fee/chargeback_deduction/early_refund_on_first_scan/assign_disposition` 与分段资格条件（§4.5.1）；客服代理下单/补偿预算/warranty/case 360（§4.5.2/§5.2）；路由 `dry_run` 与 `decision_cost_gap`/`excluded_best` 归因写入 `rule_hit_log.action_result`（§4.3/§6.2/§6.6）；边界预留 `R-OMNI-2/3/5/6/8`（§1.7.6，ATP `horizon_slices` 默认空、`allocation` 规则仅声明）；任务卡 `O-C4` 增量（§7.8/§11.5）；**仍不新增表**（`v586`/`v587` 不变；v0.8 更正：`validate` 枚举扩展需 `v588` 迁移，见 §0.29/§11.6） |
| 0.29 | 实现细化与元数据约束修正（v0.8） | 落地核对（基线截至 `v585`）：`order_processing_rules.rule_type`/`rule_hit_logs.rule_type` 有 DB CHECK、`order_processing_rule_type` 为 locked 枚举、代码白名单唯一真源为 `meta/core/omni_rules_dsl.py`；新增 `validate` 规则类型需 **1 个 DDL 迁移 `v588`**（重建两表 CHECK+索引+只追加触发器、枚举/`enum_values` 幂等种子；**不新增表**；`allocation` 暂不入枚举）；`rule_hit_logs` 无 `matched` 列，未命中跳过契约为 `is_matched=0, outcome='skipped', rule_id=0, rule_version=0`（复用 `uidx_rule_hit_trace` 幂等）；路由复用既有 `preview/decide` 扩展 `decide(order, lines, options=...)`；`O-C4` 拆为 `O-C4-T1..T5`（§11.6）；O5 顺延 `v589+` |

---

## 1. 定位、边界与单一事实源

### 1.1 定位

全渠道（Omnichannel）在本平台内是**跨域能力层**：

```
┌──────────────────────────── 读模型 / 工作台 / KPI（可重建，只读） ────────────────────────────┐
│ omni_order_view · atp_view · store_fulfillment_task_view · store_performance_view · 客服工作台          │
├──────────────────────────── 策略配置 + 编排（本 spec 新增） ─────────────────────────────────┤
│ location_fulfillment_profile · inventory_policy · order_processing_rule / rule_hit_log · member_*   │
│ 复用：fulfillment_orders/lines · fulfillment_pickup(_lines) · holds · change_requests · cases · task  │
├──────────────────────────── 事实层（各域既有对象，全渠道不复制） ────────────────────────────┤
│ sales_orders（含 return/exchange） · retail_transactions/retail_returns · inventory_* · deliveries   │
│ shipments · operations · party · promotions · audit_logs                                       │
└───────────────────────────────────────────────────────────────────────────────────────────────┘
```

核心原则（对应研究 D-O1…D-O15）：

1. **单一事实源（SSOT）**：同一业务事实只在一个对象落库；全渠道层只能配置策略、编排既有对象、聚合读取。
2. **策略配置化**：渠道/门店/品类/会员/时段/停发/加盟等差异全部落配置（含生效期与命中日志），服务层不得写死门店或平台分支。
3. **承诺可兑现**：ATP 承诺必须同时受「门店履约档案 + 产能 + 作业任务」约束；无产能或无作业闭环不得参与路由。
4. **例外进闭环**：超时、缺货、冲突、仲裁、对账差异一律落 `task`/`case`/`holds`/`approval` 并留 SLA，不静默丢弃。

### 1.2 禁止新建的第二套事实（红线）

| 禁止对象 | 应归属 |
|---|---|
| `omni_orders` / `omni_order_lines` | `sales_orders` / `sales_order_lines`（POS 即时单留 `retail_transactions`，统一用读模型） |
| `omni_inventory` / `channel_stock` 第二本库存 | `inventory_balance` / `inventory_reservation` / `inventory_lock` / `inventory_allocation_rules` / `inventory_quota_ledger` |
| `omni_member` 与订单/库存混写 | `member_*` 独立子域（`domain=member`），交易表只存 `member_ref` |
| `omni_return_orders` 新退货引擎 | `sales_orders(document_category=return|exchange)` + `retail_returns` |
| 全渠道结算流水账 | 财务域（L1 支付/退款/结算/总账）；本 spec 只出规则与读模型 |
| 全渠道通用规则表以外的 if-else 配置 | `order_processing_rule` + `inventory_policy` + `location_fulfillment_profile` |

### 1.3 归属矩阵（全渠道能力 → 事实对象）

| 能力 | 事实/执行对象（唯一真源） | 全渠道层职责 | 期次 |
|---|---|---|---|
| 门店履约能力/产能 | `location`（主数据）+ `location_fulfillment_profile`（配置）+ `task`（作业负载） | 维护档案、暴露路由过滤与产能读模型 | O1 |
| 一盘货 / ATP | `inventory_balance`、`inventory_reservation`、`inventory_lock`、`inventory_allocation_rules`、`inventory_quota_ledger`、`inventory_policy`（配置） | 计算 ATP、维护四层库存策略、刷新缓冲/展示锁、校准任务 | O1 |
| 全渠道订单 | `sales_orders`（`channel`/`order_source`/`source_order_no`）+ `channel_order_ext`（B2C spec）+ `retail_transactions`（POS） | 读模型 `omni_order_view`、异常任务、改址/拦截走既有 `change_requests`/`holds` | O2/O4 |
| 门店履约 | `fulfillment_orders` / `fulfillment_order_lines` / `fulfillment_pickup(_lines)` / `deliveries` / `shipments` / `handling_units` | 路由策略、门店作业任务、超时重派、承诺达成监控 | O2 |
| 通退通换 | `sales_orders(return/exchange)` / `retail_returns` / 库存回补/隔离 / 财务退款 | 售后入口 `cases`/`service_request`、`after_sale` 策略、验货任务、仲裁跟踪 | O3 |
| 会员 OneID/权益 | `party(person)` + `member_account/identity/tier/growth_ledger/consent/merge_log/channel_capability` | 会员子域自身即事实；平台绑定走官方接口 | O4 |
| 价格/促销 | `rate_table/rate_record/pricing_determination`、`promotions/promotion_rules/promotion_scopes` | 渠道/会员 scope 扩展、外部优惠记录口径 | O2/O4 |
| 结算/归属 | 规则=`order_processing_rule(rule_type='settlement')`（本 spec §2.4）；事实=财务域（O5 spec）：`store_performance_fact`、`store_commission_ledger`、`internal_settlement`；平台账单 `channel_settlement_bill(_line)` 归**电商域（B2C spec §2.9）所有**，财务只读消费 | 规则命中、读模型 `store_performance_view`；日结隔离 | O5 |
| 客服/治理 | `cases` / `service_request` / `task` / `approval` / `audit_logs` / `holds` | 全渠道 case_type、工作台读模型、权限/PII/审计 | O3/O4 |
| 离线/即时零售 | retail T4（`retail_transactions.is_offline`）+ 集成适配器（`channel_shop`/`channel_order_raw`） | 冲突仲裁规则、告警与补偿任务 | O6 |

### 1.4 明确不做（默认）

1. 不做自建商城前端/装修/CMS/推荐/客服 IM（延续 retail D-R15/D-R16 与 B2C 研究结论）。
2. 不建支付通道、不做资金清分/总账/开票执行（归财务域 L1）。
3. 不做即时零售、BISRO（门店买线上退）、储值/礼品卡、私域营销/券、预测补货/AI 路由（O6 按业务单独立项）。
4. 不在 `retail` P0 之外重做 POS 终端；不修改 `retail_transactions` 历史语义。
5. 不做「跨法人直接共享库存/直接跨店提货」（跨店提货走调拨交付两段，遵循 OMS V8）。

### 1.5 与 B2C 电商 spec 的边界、单一真源与依赖（2026-12-15 对齐）

两份 spec 共享同一事实层，**不是各自独立的系统**；保持两份文档（域与期次不同），通过以下单一真源与依赖约束整体执行：

| 交叉对象/能力 | 唯一所有者 | 另一侧用法 | 约定 |
|---|---|---|---|
| `channel_shop` / `channel_code` 枚举、`channel_inbound_event`、`channel_order_raw`、`channel_order_ext`、`channel_listing`、平台适配 SPI | **B2C spec**（P0–P1） | 全渠道 `order_processing_rule.shop_id`、`member_identity.shop_id`、会员能力矩阵 `channel_code` 只引用 | B2C spec 为字段/枚举唯一真源；全渠道不重复定义 |
| `order_processing_rule` / `rule_hit_log` 与 DSL | **本 spec**（§2.4/§4.6） | B2C 审单/拆合/赠品/路由/售后策略复用同一表与求值器；B2C §2.11 为平台字段/动作明细，已合并登记到本 spec §2.4.3/§4.3/§4.5/§4.6 | 白名单单一登记处 = 本 spec；新增动作先改本 spec + 契约测试；B2C 禁止另建规则表 |
| `inventory_policy` + ATP 公式 | **本 spec**（§2.3/§4.1） | B2C 通过 `omni_atp_service.query` 传 `listing_override`（`channel_listing.safety_stock_buffer`/`off_shelf_threshold`/`fixed_virtual`+审批），服务内一次算完 `platform_report_qty` 与下架阈值 | B2C 不重写 ATP 扣减公式；渠道配额仍用 `inventory_allocation_rules`/`inventory_quota_ledger` |
| 售后策略 / `cases` / BORIS / 执行 | **本 spec**（§3.4/§4.5/§2.5） | B2C `channel_after_sale` 只做平台镜像与平台动作；触发全渠道 `after_sale` 策略与统一售后入口；幂等键 `(shop_id, external_after_sale_no)` + `sales_order_id` | B2C 不建第二套退货执行；镜像 `completed` 必须由内部执行/平台结果驱动 |
| 会员 `member_*` / OneID / 能力矩阵 | **本 spec**（O4） | B2C 平台模式默认不启用（D-E15）；仅当 O4 立项时，用 `channel_order_ext.buyer_id` + 官方绑定作为身份来源 | B2C P0–P2 不依赖 `member_*`；O4 必须晚于 B2C P0 建表（`shop_id` 外键依赖） |
| `channel_settlement_bill(_line)` | **B2C spec**（§2.9） | 财务域/全渠道只读消费，用于平台佣金/退款对账与利润输入 | 本 spec 不建账单表；财务凭证/总账归财务域 |
| `delivery_restriction` | **B2C spec**（§2.7） | 全渠道门店发货/快递优选可引用同一停发/承运商不可用配置（若启用） | 不重复定义停发表；规则条件字段复用 |
| 门店履约档案 / 门店作业 / 门店业绩归属 | **本 spec**（O1–O5） | B2C 平台单可经 OMS 路由下发到门店并复用，但不在 B2C 建门店配置 | B2C 只提供平台单与回传；门店侧策略归本 spec |

**路线依赖（建议统一排期）**：B2C P0（平台接入/原始单/转 `sales_orders`，含 `channel_shop`）可独立先跑；共享底座（本 spec O1 策略/ATP + O2 规则引擎）需与 B2C P0 并行或前置，否则 B2C P1（审单/库存同步/停发）无法闭环；B2C P2 依赖本 spec O3（售后策略）与 O5（财务对账/账单确认）；本 spec O4（会员 OneID/平台绑定）排在 B2C P0 之后；O6 按业务触发。

### 1.6 单一事实审视（SSOT 审计，2026-12-15 v0.4）

本节记录跨两份 spec 与既有事实对象的 SSOT 审计结论与固化规则；原则：**一个业务事实只有一个真源；镜像/投影/缓存只读可重建；派生量不得反向成为真源**。

**审计发现与处置（F-O-1…F-O-8）**：

| # | 发现 | 风险 | 处置（v0.4） |
|---|---|---|---|
| F-O-1 | 结算/归属规则存在 `settlement_rule` 与 `order_processing_rule(rule_type='settlement')` 两套定义 | 双规则源、命中不可回溯 | **统一为 `order_processing_rule(settlement)` + `rule_hit_log`**；删除 `settlement_rule` 表；财务域只扩参数/计算（§2.7/§7.6） |
| F-O-2 | 展示锁/安全缓冲同时有档案默认值（`location_fulfillment_profile`）与策略参数（`inventory_policy`） | 覆盖关系不清导致重复扣减或漏扣 | 明确**回落链**：策略精确匹配 > 策略粗粒度（逐字段回落）> 档案默认值 > 0；合并在 `inventory_policy_service` 一次求值，仅按合并结果生成预占，不二次扣减（§2.3/§4.2） |
| F-O-3 | `inventory_policy`（配置）与 `inventory_reservation(stock_display/stock_safety)`（运行期占用）可能漂移 | 账面有缓冲、实际预占不符 → 超卖/少卖 | 真源：策略=配置、预占=运行期；增加**策略预占对账任务**（§4.2 刷新触发+每日全量），期望 vs 实际差异自动修正 + KPI 告警；ATP 只读预占不再读 policy 数值（§4.1） |
| F-O-4 | 会员手机号同时存于 `member_account.primary_phone`（明文）与 `member_identity`（hash） | 双写不一致导致归并错误 | `member_identity(phone/global)` = 绑定/唯一性真源；`member_account.primary_phone` = **唯一明文加密存储处**（PII revealable）；`primary_phone_hash` = **派生索引缓存**（只能由主身份同步写入，服务对账修复）；禁止其他表存明文手机号（§2.5.1/§2.5.2/§5.3） |
| F-O-5 | 派生/缓存字段与读模型（ATP、门店产能负载、会员余额/成长/等级、视图、KPI） | 被当事实写入或不同步 | 全部标记「投影/缓存/只读」：无写接口、只能由服务重算、可重建；真源矩阵见下；写权限仅服务账户/异步任务 |
| F-O-6 | 售后存在 `cases` 工作流状态、`channel_after_sale` 平台镜像、退货单/退款执行三种状态 | 状态互相覆盖、谁为准不清 | 执行事实=`sales_orders(return/exchange)`+库存+财务退款；`cases`=内部工作流；`channel_after_sale`=平台镜像（只读投影，由平台事件与执行回执推进）；三者禁止双向覆盖（B2C spec §2.12） |
| F-O-7 | `fulfillment_order_line.decision_key` 与 `rule_hit_log` 决策证据 | `decision_key` 被当作独立配置/真源 | `decision_key` 仅**指针**（指向 `rule_hit_log.rule_id/version`）；决策证据以 `rule_hit_log`（append-only）为准；改规则不影响历史决策 |
| F-O-8 | 退货地点存在规则动作、门店档案 `return_to_location_id`、B2C `channel_shop.default_return_location_id` 多处 | 退货路由不确定 | 优先级：`after_sale` 规则 `route_return_location` 命中 > 平台单 `channel_shop.default_return_location_id` / 门店单 `location_fulfillment_profile.return_to_location_id` > `location.address_id`/仓库；每次落命中日志与选择原因 |

**真源矩阵（必须遵守）**：

| 数据/字段 | 真源（唯一写入） | 投影/缓存（只读可重建） | 约束/对账 |
|---|---|---|---|
| 订单/退货/换货 | `sales_orders(_lines)` | `omni_order_view`、平台 `channel_after_sale` | 禁止其他表存订单数量账；投影可重建 |
| POS 即时交易 | `retail_transactions`/`retail_returns` | `omni_order_view`、门店日结既有表 | B2C 不写 POS 事实 |
| 实物库存 | `inventory_balance`/`inventory_transaction` | ATP 查询结果（不落表）、KPI | 所有出入库走库存域服务 |
| 锁定/预占 | `inventory_reservation`/`inventory_lock` | `reserved_breakdown`（查询返回） | 展示/安全预占由策略刷新 upsert + 每日对账（F-O-3） |
| 渠道配额占用 | `inventory_quota_ledger`（append-only）/`inventory_allocation_rules`（配置） | `quota.remaining` 查询计算 | 不得直接改 `used_qty` 作为真源（由 ledger 汇总/服务维护） |
| 门店履约配置 | `location_fulfillment_profile` + `inventory_policy` | 策略合并结果（不落表）、`store_capacity_view`（负载派生） | 参数合并单点（F-O-2）；当前负载不落表 |
| 规则配置/命中 | `order_processing_rule`（配置）+ `rule_hit_log`（证据 append-only） | `decision_key`（指针） | 命中日志不可改；规则变更只影响后续 |
| 会员身份 | `member_identity`（绑定/唯一性）+ `member_account`（账户/唯一明文手机号） | `primary_phone_hash`（派生索引） | 手机号写入仅经会员服务；对账修复派生索引 |
| 会员积分/成长/等级 | `member_growth_ledger`（append-only）+ `member_tier`（配置） | `member_account.points_balance/growth_total/tier_id`（缓存） | 只允许重算回写；并发非负校验在账本 |
| 售后执行/退款/结算 | `sales_orders(return/exchange)`+库存+财务域（退款/凭证） | `cases`（工作流）、`channel_after_sale`（平台镜像）、`store_performance_view` | 镜像/工作流不得覆盖执行事实；状态由事件驱动 |
| 门店全渠道业绩 | 财务域 `store_performance_fact`/`store_commission_ledger`（O5） | `store_performance_view`、KPI | `store_day_closes` 不含线上金额（测试断言） |
| 平台账单/结算 | B2C `channel_settlement_bill(_line)`（平台证据）+ 财务域账务 | 订单/SKU 利润（财务域计算） | 全渠道只读引用，不建第二套账单表 |

**禁止事项（守卫测试覆盖）**：①任何服务对投影/缓存/读模型表直接写入；②在订单/会员/库存事实表之外存第二份数量账或明文 PII；③在规则表外硬编码策略分支；④将平台镜像或 `rule_hit_log` 反写为业务事实；⑤绕过 `rule_hit_log` 解释决策。

### 1.7 B2C/B2B 通用化边界与收敛契约（v0.6）

> 口径来源：2026-12-16 B2C/B2B 能力通用化复盘（约七成能力为渠道无关，应下沉为统一订单执行层；真渠道专属仅在接入层）。与 B2C spec §2.13 互为镜像，冲突时以本节红线与守卫为准。

#### 1.7.1 分层与归属

| 层 | 职责 | 归属 |
|---|---|---|
| 渠道接入层 | 平台授权/报文/状态映射/原始单/货品映射/库存价格同步/面单取号/平台售后镜像/账单导入/隐私号与地址解密 | B2C spec（`channel_*`）+ 门店 POS（retail）+ B2B 直销入口 + O6 即时零售适配；**SIP 差异收敛在适配器** |
| 统一订单执行层 | 审单/拦截/拆合赠/预占释放/路由分配/取消改址拦截/发货落库/售后执行/库存过账/退款请求/case 状态 | **本 spec**：`omni_order_rule_service`、`omni_order_flow_service`、`omni_routing_service`、`omni_order_change_service`、`omni_after_sale_service`、`omni_atp_service` + 既有领域服务（`sales_order_return_actions`、`RetailReturnService`+`retail_return_posting`、`InventoryPostingService`、`SalesOrderRefundService`、`CaseService`） |
| 事实与配置真源 | `sales_orders(_lines)`、`retail_transactions`/`retail_returns`、`inventory_*`、`fulfillment_*`/`deliveries`/`shipments`、`cases`/`change_requests`/`holds`/`task`、`order_processing_rule`/`rule_hit_log`、`inventory_policy`、`location_fulfillment_profile`、`delivery_restriction`(共享配置) | 既有域 + 本 spec 11 表 + B2C 9 表；**执行层只编排，不写第二份事实** |

**判定标准**：每段逻辑先问“换一个渠道（B2B 直销单、门店 POS、平台电商、即时零售），这段逻辑还成立吗？”成立 ⇒ 属统一订单执行层（本 spec），不成立 ⇒ 属渠道接入层。

#### 1.7.2 通用化矩阵（摘要，细项见 B2C spec §2.13.2）

| 能力 | 通用化判定 | 落点（唯一入口） |
|---|---|---|
| 审单/风控挂起/拆合赠/预占释放 | 通用 | `omni_order_rule_service`（规则执行 + `rule_hit_log`） |
| 路由/寻源/改派/承运优选 | 通用 | `omni_routing_service.decide`（唯一路由入口） |
| 取消/改址/拦截 | 通用 | `change_requests` + `omni_order_change_service` |
| 发货落库（`deliveries`/`shipments`） | 通用 | `omni_order_flow_service` 单一 writer（渠道仅取号/回传/轨迹） |
| 售后策略/验货/回补/隔离/报损/换货 | 通用 | `omni_after_sale_service` 编排 → 委托领域服务执行 |
| 库存过账/预占/配额/ATP | 通用 | `InventoryPostingService`、ATP 四层库存（§4.1）、`omni_atp_service` |
| 退款请求（L1 执行） | 通用 | `SalesOrderRefundService`（`refund_port` 必须注入；无注入 fail-closed） |
| 售后/异常 case 状态机 | 通用 | `CaseService`（`audit_logs` 仅事件/审计） |
| 订单统一读模型 | 通用 | `omni_order_view`（含 B2C/渠道异常投影） |
| 取价/促销 | 通用 | `rate_table`/`rate_record`/`pricing_determination` + `promotions*` |
| 平台报文/映射/同步/回传 | 渠道专属 | B2C `channel_*` / 适配 SPI |

#### 1.7.3 红线（`O-GEN-1..O-GEN-8`）

| # | 红线 | 允许的替代 |
|---|---|---|
| O-GEN-1 | 依赖方向：`omni_*` 不得 import `channel_*`（`channel_rule_service` 等）；B2C 渠道服务可依赖 `omni_*` 薄门面，`omni_order_flow_service` 不得反向依赖 `channel_rule_service` | 审单/规则能力归位 `omni_order_rule_service`；`channel_rule_service` 保留薄兼容壳（无 SQL/无规则实现） |
| O-GEN-2 | 路由单一入口：禁止 `plan_fulfillment` first_fit / 读 `context.warehouse_stock` 自算路由；禁止旁路写 `fulfillment_order_line.location_id` | 一律 `omni_order_flow_service.intake_order → OmniRoutingService.decide → dispatch_after_route` |
| O-GEN-3 | 售后执行禁直写：`omni_after_sale_service` 不得直写 `sales_orders`/`retail_returns`/`inventory_balances`/`inventory_transactions`；`refund_port` 不得为可选路径；case 状态不得直写 `cases` | 委托 `sales_order_return_actions` / `RetailReturnService`+`retail_return_posting` / `InventoryPostingService` / `SalesOrderRefundService` / `CaseService`；`server.py` 注入 `refund_port`，失败 fail-closed |
| O-GEN-4 | 发货单一 writer：`deliveries`/`shipments` 仅 `omni_order_flow_service` 写入；`channel_waybill_service` 只做取号/回传/轨迹/隐私号 | 渠道回传经 flow 服务落库（幂等键 `(shop_id, shipment_no)` 保持） |
| O-GEN-5 | 取消/改址/拦截统一编排：渠道服务不得自行改址/取消订单状态或释放预占 | `change_requests` + `omni_order_change_service` |
| O-GEN-6 | 读模型单一：渠道异常/待办投影并入 `omni_order_view`，禁止长期保留 `channel_exception_service.orders` 独立 SQL 读源 | 兼容层委托 `omni_read_model_service`，只读、可重建 |
| O-GEN-7 | 价格单一：渠道库存/价格同步不得读测试注入 `internal_price` 或自建价表；取价走内部价表/统一取价 | `rate_table`/`rate_record`/`pricing_determination`（测试改为播种价表） |
| O-GEN-8 | 入口统一：B2B 原生销售单确认/审核（及 POS/其他渠道）必须挂接 `OmniOrderFlowService.intake_order(channel='b2b'|'pos'|'ecommerce')`，不得绕过审单/路由/事件 | 入口适配器薄层，渠道差异写入 `context`/规则参数 |

#### 1.7.4 `delivery_restriction` 共享配置升级

`delivery_restriction` 表与迁移 `v583` 仍归 B2C P1 创建（不重排）；归属语义升级为**共享配送限制配置**：`omni_routing_service` 硬过滤、B2B 审单/路由/改派、B2C `is_stop_ship_region` 读同一表。新增引用方须登记在守卫白名单，禁止另建停发表或代码内停发清单。

#### 1.7.5 守卫登记（`G-GEN-1..G-GEN-7`）

以下守卫加入 `meta/tests/omni/test_omni_ssot_guard.py`（细则见 B2C spec §2.13.5）：

| 守卫 | 断言 |
|---|---|
| `G-GEN-1` | AST import 扫描：`meta/services/omni_*.py` 禁止 import `channel_*` / `meta.services.channel_*` |
| `G-GEN-2` | 禁止对 `fulfillment_order_lines.location_id` 旁路 UPDATE（仅 `omni_routing_service` 白名单）；`plan_fulfillment` 不再含 first_fit/`warehouse_stock` |
| `G-GEN-3` | `omni_after_sale_service.py` 禁止直写 `sales_orders`/`retail_returns`/`inventory_balances`/`inventory_transactions`；`init_services` 必须注入 `refund_port`；case 状态经 `CaseService` |
| `G-GEN-4` | 写 `deliveries`/`shipments` 的模块集合快照（仅 `omni_order_flow_service` 新增写入），`channel_waybill_service` 禁 INSERT/UPDATE 该两表 |
| `G-GEN-5` | 取消/改址/拦截仅经 `change_requests`（渠道服务禁止直接 UPDATE `sales_orders.status='cancelled'`） |
| `G-GEN-6` | `channel_exception_service.orders` 委托 `omni_read_model_service`（无独立业务 SQL） |
| `G-GEN-7` | `channel_inventory_sync_service` 禁 `internal_price` 注入取价；取价调用统一取价服务/价表 |

#### 1.7.6 后续边界与预留（v0.7，对应 `R-OMNI-2/3/5/6/8`）

> 本节仅冻结边界与接口预留，**不进入本轮收敛任务卡、不占迁移号、不新增表**；实现归 O5/O6 或 B2B 独立立项。

| 能力 | 预留/边界 | 归属与约束 |
|---|---|---|
| 时间分段 ATP / 供应管道（`R-OMNI-2`） | §6.1 ATP 响应预留可选 `horizon_slices`（默认空数组）；`promise_date` 匹配时段为后续扩展 | 只读供应投影优先聚合既有采购/入库/调拨计划；若需独立供应事实表 → O6/B2B 立项（新 spec + 新迁移号）；**不得绕过 `omni_atp_service` 另写 ATP** |
| 客户层级优先分配/欠交批量再分配（`R-OMNI-3`） | §2.4.3 预留 `rule_type='allocation'` + `run_reallocation` 声明（dry-run/幂等/写 `rule_hit_log`）；优先级维度复用 `inventory_allocation_rules`（需核对现有 dimension） | 执行必须委托既有预占/锁服务，禁止直写 `inventory_reservation`；本期不实现 |
| B2B 合同结构（`R-OMNI-5`） | 订单侧仅预留只读 `contract_ref`/合同余额校验接口（由 B2B 领域服务提供，非本 spec 建表） | 单独立项（B2B 合同/协议 spec）；规则引擎不重算合同余额 |
| 外部履约网络（`R-OMNI-6`） | 外部节点复用 `location`（按 `location_type` 区分）+ `location_fulfillment_profile` 表达约束与共享策略；对接走 `integration_connection`；扣款对账为 O5 财务输入 | 外部节点同样受排他/权属约束（`share_policy='excluded'` 默认）；本 spec 不建供应商档案表 |
| 寻源时替代品（`R-OMNI-8`） | §4.3 注记扩展点（替代品关系由既有商品配置提供） | 本期不实现，不在 O2/P1 验收 |

---

## 2. 对象契约（字段级，非 DDL）

### 2.1 新建对象总览

| # | 对象 | 表名 | 归属域 | 类型 | 期次 | 唯一/幂等键 | 状态机 |
|---|---|---|---|---|---|---|---|
| 1 | `location_fulfillment_profile` | `location_fulfillment_profiles` | omnichannel | 配置（1:1 门店） | O1 `v580` | `(tenant_id, location_id)` 唯一 | `status: active / paused / disabled` |
| 2 | `inventory_policy` | `inventory_policies` | omnichannel | 配置（策略） | O1 `v580` | 无唯一；按优先级/作用域匹配 | `is_enabled`（无状态机） |
| 3 | `order_processing_rule` | `order_processing_rules` | omnichannel | 规则配置 | O1 `v580` | `(tenant_id, rule_key)` 唯一 | `is_enabled` + 生效窗口 |
| 4 | `rule_hit_log` | `rule_hit_logs` | omnichannel | 审计/证据（只追加） | O1 `v580`（O2 起写入） | `(tenant_id, trace_key, rule_id, rule_version)` 唯一 | 无（append-only） |
| 5 | `member_account` | `member_accounts` | member | 主数据 | O4 `v583` | `(tenant_id, member_no)` 唯一；`(tenant_id, party_id)` 唯一 | `active / merged / frozen / closed` |
| 6 | `member_identity` | `member_identities` | member | 主数据 | O4 `v583` | `(tenant_id, identity_type, identity_value_hash, channel)` 活跃唯一 | `active / unbound / replaced` |
| 7 | `member_tier` | `member_tiers` | member | 配置 | O4 `v583` | `(tenant_id, tier_code)` 唯一；`(tenant_id, rank)` 唯一 | `is_enabled` |
| 8 | `member_growth_ledger` | `member_growth_ledgers` | member | 流水（只追加） | O4 `v583` | `(tenant_id, biz_key)` 唯一 | 无（append-only） |
| 9 | `member_consent` | `member_consents` | member | 合规记录 | O4 `v583` | `(tenant_id, member_id, consent_type, channel)` 唯一（当前态） | `granted / revoked` |
| 10 | `member_merge_log` | `member_merge_logs` | member | 审计（只追加） | O4 `v583` | 无 | 无（append-only） |
| 11 | `member_channel_capability` | `member_channel_capabilities` | member | 配置（能力矩阵） | O4 `v583` | `(tenant_id, channel_code, capability)` 唯一 | `is_enabled` |

> 计数口径：O1=4 张（含 O2 才写入的 `rule_hit_log` 建表）；O2/O3 不新增表（复用 `fulfillment_pickup(_lines)`/`task`/`holds`/`cases`/`sales_orders`/`retail_returns`）；O4=7 张；O5 结算对象归财务域（§2.7）。**合计本 spec 新增 11 张表**。

### 2.2 `location_fulfillment_profile`（门店履约档案）

定位：`location` 的履约能力扩展配置，1:1；所有 ATP/路由/门店工作台/售后路由的**唯一能力开关来源**。不存库存数量、不存当前负载（均由库存域/读模型派生，§6.3）。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | 技术主键 |
| `tenant_id` | integer | 是 | — | 租户隔离 | |
| `location_id` | integer | 是 | — | FK `location.id`；`(tenant_id, location_id)` 唯一 | 门店/履约地点 |
| `org_id` | integer | 是 | — | FK `org.id`；守卫：必须等于 `location.org_id` | 数据权限/组织范围 |
| `ownership_type` | string(16) | 是 | `direct` | `direct` / `franchise` / `consignment` / `agency` | 直营/加盟/寄售/代销；加盟寄售受 `share_policy` 约束（D-O13） |
| `share_policy` | string(16) | 是 | `excluded` | `shared` / `excluded` / `display_only` | 是否参与全渠道共享库存/ATP/路由；`display_only` 仅引流不占库 |
| `status` | string(16) | 是 | `active` | `active` / `paused` / `disabled` | 非 `active` 不参与新单路由/可提校验 |
| `pause_reason` | string(200) | 否 | — | `status='paused'` 时必填 | 停发/暂停原因（如设备故障、装修、爆仓） |
| `ship_from_store_enabled` | boolean | 是 | `false` | — | 是否可作为门店发货（Ship-from-Store）节点 |
| `bopis_enabled` | boolean | 是 | `false` | — | 是否支持线上买门店自提 |
| `curbside_enabled` | boolean | 是 | `false` | — | 是否支持路边自提（O6 预留，`bopis_enabled=true` 才可开） |
| `instant_delivery_enabled` | boolean | 是 | `false` | — | 是否支持即时配送（O6 预留） |
| `return_center_enabled` | boolean | 是 | `false` | — | 是否可承接 BORIS 退货验货/回库 |
| `exchange_receive_enabled` | boolean | 是 | `false` | — | 是否可承接换货到店收件（O3 可选） |
| `cutoff_time` | time | 否 | 空=沿用 `location.calendar` | `HH:mm` | 当日门店发货截单时间；超过截单顺延当日+1 口径由路由规则计算 `promised_ship_date` |
| `handling_time_minutes` | integer | 是 | `60` | ≥0 | 标准备货/打包时长（分钟），路由算时效用 |
| `daily_capacity_qty` | integer | 否 | 空=不限 | ≥0；`0`=当前不接单 | 日履约产能（件数口径=履约行数量合计）；路由硬过滤与负载判断用 |
| `max_open_orders` | integer | 否 | 空=不限 | ≥1 | 同时在手履约单上限（按 `fulfillment_orders` 未完成单数计） |
| `default_display_lock_qty` | number(18,4) | 是 | `0` | ≥0 | 门店默认展示锁定数量（被 `inventory_policy` 更细作用域覆盖） |
| `default_safety_buffer_qty` | number(18,4) | 是 | `0` | ≥0 | 门店默认安全缓冲（同上） |
| `return_to_location_id` | integer | 否 | 空=本店 | FK `location.id` | BORIS 退货入库地点（默认本店；可指向同门店退货暂存虚拟位） |
| `return_address_id` | integer | 否 | 空=取 `location.address_id` | FK `address.id` | 门店退货收件地址（展示/面单用） |
| `default_carrier_id` | integer | 否 | 空 | FK `carrier.id` | 门店发货默认承运商（可被路由/履约单覆盖） |
| `priority` | integer | 是 | `100` | ≥0 | 路由打分的门店优先级（数值大者优先，可理解为人工加权） |
| `effective_from` | date | 是 | 当天 | — | 配置生效日 |
| `effective_to` | date | 否 | 空=长期 | ≥`effective_from` | 配置失效日 |
| `remark` | string(500) | 否 | — | — | 备注 |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | 审计字段 |

**索引**：`uidx_lfp_location (tenant_id, location_id)` 唯一；`idx_lfp_org_status (org_id, status)`；`idx_lfp_share (tenant_id, share_policy, status)`。

**状态迁移**（顶层 `transitions` 唯一真源）：

| 动作 | 从 | 到 | 守卫/说明 |
|---|---|---|---|
| `pause` | active | paused | 必填 `pause_reason`；暂停后新单不路由、不可选为自提店；在途履约单不自动取消（由 OMS 改派/人工处理） |
| `resume` | paused | active | 清空暂停态；需重新校验产能配置 |
| `disable` | active/paused | disabled | 停用后不可路由/不可自提/不可作退货中心；历史订单仍可完成 |
| `enable` | disabled | active | 需 `location.status='active'` |
| 编辑约束 | — | — | `status='disabled'` 仅允许 `enable`；生效期/产能/能力开关变更走审计；`share_policy` 从 `excluded` 改为 `shared` 需 `location_fulfillment_profile:update` + 审计 |

**守卫**：
- `G-LFP-1` `location.org_id = org_id`；`location.status` 必须为 `active`（否则拒绝启用）。
- `G-LFP-2` `share_policy='shared'` 且 `ownership_type in (franchise, consignment, agency)` → 拒绝（`OMNI_SHARE_OWNERSHIP_FORBIDDEN`），除非存在 `internal_settlement` 生效协议（O5 前一律拒绝）。
- `G-LFP-3` `curbside_enabled=true` 需 `bopis_enabled=true`；`instant_delivery_enabled=true` 需 `ship_from_store_enabled=true` 或独立即时能力（O6 校验）。
- `G-LFP-4` `daily_capacity_qty` 与 `max_open_orders` 不可同时为 0（视为不可履约，需改为 `paused`）。

### 2.3 `inventory_policy`（库存策略配置）

定位：四层库存解耦的**参数配置**（展示锁、安全缓冲、可售比例、同步缓冲/下架阈值、软锁 TTL、离线优先、配额引用）。**不存库存数量、不存配额占用流水**：运行期占用落 `inventory_reservation` / `inventory_lock` / `inventory_quota_ledger`（§4.1）。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | 技术主键 |
| `tenant_id` | integer | 是 | — | — | 租户隔离 |
| `policy_name` | string(100) | 是 | — | — | 策略名称 |
| `channel` | string(20) | 是 | `all` | `all` / `b2b` / `retail` / `ecommerce` | 适用渠道（与 `sales_order_channel` 同枚举语义） |
| `location_id` | integer | 否 | — | FK `location.id` | 指定门店（可空） |
| `location_group_id` | integer | 否 | — | FK `location_group.id` | 指定地点组（可空） |
| `item_id` | integer | 否 | — | FK `item.id` | 指定物料（可空） |
| `category_id` | integer | 否 | — | FK `item_group.id` | 指定品类（可空；与 `item_id` 互斥） |
| `priority` | integer | 是 | `100` | ≥0 | 匹配优先级（小者优先；同精度按 `id` 升序） |
| `valid_from` | date | 是 | 当天 | — | 生效日 |
| `valid_to` | date | 否 | 空=长期 | ≥`valid_from` | 失效日 |
| `is_enabled` | boolean | 是 | `true` | — | 是否启用 |
| `display_lock_qty` | number(18,4) | 否 | 空 | ≥0 | 展示锁定固定数量（实物在架但被展示/试穿占用） |
| `display_lock_ratio` | number(9,4) | 否 | 空 | 0–1 | 展示锁定占在架比例（与固定量取大，见 §4.2） |
| `safety_buffer_qty` | number(18,4) | 否 | 空 | ≥0 | 安全缓冲固定数量 |
| `safety_buffer_ratio` | number(9,4) | 否 | 空 | 0–1 | 安全缓冲占在架比例 |
| `safety_buffer_days` | number(9,4) | 否 | 空 | ≥0 | 动态安全缓冲：按近 N 日日均动销天数折算（§4.2） |
| `sellable_ratio` | number(9,4) | 否 | 空 | 0–1 | 可售比例（仅对可参与全渠道的门店/渠道生效；如门店库存只共享 30%） |
| `sync_buffer_qty` | number(18,4) | 否 | `0` | ≥0 | 渠道同步缓冲：上报平台可售 = `max(0, ATP − sync_buffer_qty)` |
| `off_shelf_threshold_qty` | number(18,4) | 否 | 空 | ≥0 | 同步阈值：可售跌破该值触发渠道下架/停售任务（空=不触发） |
| `soft_lock_ttl_minutes` | integer | 是 | `30` | 1–1440 | 软锁（下单未支付）TTL，到期由释放任务处理（`inventory_reservation.valid_to`） |
| `offline_priority` | boolean | 是 | `true` | — | 离线 POS 物理成交优先于线上软锁（§4.4） |
| `allocation_rule_id` | integer | 否 | 空 | FK `inventory_allocation_rules.id` | 关联的渠道配额规则（G5 真源）；本表不存配额上限 |
| `description` | string(500) | 否 | — | — | 说明 |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | 审计字段 |

**约束/索引**：
- 守卫 `G-IP-1`：`item_id` 与 `category_id` 不可同时填写；`location_id` 与 `location_group_id` 不可同时填写（互斥）。
- 守卫 `G-IP-2`：所有数值参数不可全为空；至少一个有效参数；比例字段 ∈ [0,1]。
- 守卫 `G-IP-3`：仅 `channel in (all, retail, ecommerce)` 允许配置门店维度；`b2b` 不允许 `location_id/location_group_id`。
- 索引：`idx_ip_scope (tenant_id, channel, item_id, category_id, location_id, location_group_id)`；`idx_ip_enabled_valid (tenant_id, is_enabled, valid_from, valid_to)`；`idx_ip_priority (priority, id)`。
- **匹配算法**（确定性，服务层单点实现）：筛选 `is_enabled` 且日期有效且作用域与目标 `(channel, location, item, category)` 兼容（空=通配，且地址维度必须与目标一致）→ 按 specificity 得分降序（`item_id` 命中 > `category_id` 命中 > 通配；`location_id` > `location_group_id` > 通配；精确 `channel` > `all`）→ 同分按 `priority ASC, id ASC` 取第一条。**参数逐字段回落**：更粗粒度策略仅补充未覆盖字段（不整条覆盖，避免"设了缓冲丢掉展示锁"）。

### 2.4 `order_processing_rule`（全渠道规则配置）与 `rule_hit_log`（命中证据）

定位：全渠道统一的**规则引擎配置载体**（审单/路由/拆合/D/O5 闭环/售后/超时重派/结算归属），应对「不能硬编码门店、平台、停发、售后规则」（研究 D-O15、B2C D-E16）。与既有 `fulfillment_routing_rule` 明确分工：
- `fulfillment_routing_rule`（V164，不变）：`item_type/procurement_type/delivery_mode/site_id → workflow_key`，只负责**选工作流模板**；
- `order_processing_rule`（本 spec）：按业务条件**判定动作**（拦截/挂起/选店/拆合/售后同意/重派/归属），结果写 `fulfillment_order_line` / `holds` / `task` / `rule_hit_log`，**不改订单行**。

#### 2.4.1 `order_processing_rule`

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | 技术主键 |
| `tenant_id` | integer | 是 | — | — | 租户隔离 |
| `rule_key` | string(64) | 是 | — | `(tenant_id, rule_key)` 唯一；大写字母数字下划线 | 规则业务键（如 `SFS_ROUTE_DEFAULT`、`BORIS_POLICY_DEFAULT`） |
| `name` | string(100) | 是 | — | — | 规则名称 |
| `rule_type` | string(24) | 是 | — | `review` / `route` / `split_merge` / `gift` / `after_sale` / `redispatch` / `settlement` / `member_earn` | 规则类型（对应 §4 各子节） |
| `channel` | string(20) | 是 | `all` | `all` / `b2b` / `retail` / `ecommerce` | 适用渠道 |
| `shop_id` | integer | 否 | — | FK `channel_shop`（B2C spec 建表后启用；当前可空） | 仅平台店铺维度规则 |
| `priority` | integer | 是 | `100` | ≥0 | 匹配顺序（小者优先） |
| `condition` | json | 是 | `{}` | DSL 见 §4.6；空对象=无条件命中（兜底） | 条件表达式 |
| `action` | json | 是 | — | DSL 见 §4.6；按 `rule_type` 校验动作白名单 | 动作与参数 |
| `stop_on_match` | boolean | 是 | `false` | — | 命中后是否停止匹配后续规则 |
| `valid_from` | datetime | 否 | 空=立即 | — | 生效时间 |
| `valid_to` | datetime | 否 | 空=长期 | >`valid_from` | 失效时间 |
| `is_enabled` | boolean | 是 | `true` | — | 启用开关 |
| `version` | integer | 是 | `1` | 每次修改 +1 | 乐观锁/命中留痕版本 |
| `description` | string(500) | 否 | — | — | 说明 |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | 审计字段 |

**校验**：
- `G-OPR-1` `condition` 字段必须在 `rule_type` 的字段白名单内（§4.6）；值类型匹配；禁止脚本/正则回溯炸弹（仅允许 `eq/ne/in/not_in/gt/gte/lt/lte/between/contains/prefix`）。
- `G-OPR-2` `action.type` 必须在 `rule_type` 的动作白名单内；`action.params` 按动作 schema 校验（§4.6）。
- `G-OPR-3` 同一 `rule_key` 修改必须写 `audit_logs` 并 `version+1`；生效窗口重叠允许（按优先级/stop_on_match 控制），但同一 `rule_type+channel+shop_id` 必须存在至少一条兜底规则（`condition={}` 且 `stop_on_match=true`），否则保存时告警不阻断（启动时校验）。
- 索引：`uidx_opr_key (tenant_id, rule_key)`；`idx_opr_match (tenant_id, rule_type, channel, is_enabled, priority)`。

#### 2.4.2 `rule_hit_log`（只追加）

| 字段 | 类型 | 必填 | 默认 | 约束 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `rule_id` | integer | 否 | — | 兜底/无命中为空 | 命中的规则 id |
| `rule_version` | integer | 否 | — | — | 命中时规则版本 |
| `rule_type` | string(24) | 是 | — | 同 `rule_type` | |
| `biz_object_type` | string(32) | 是 | — | `sales_order` / `fulfillment_order_line` / `case` / `sales_return` / `retail_return` | 业务对象类型（多态） |
| `biz_object_id` | integer | 是 | — | — | 业务对象 id |
| `biz_line_id` | integer | 否 | — | — | 行 id |
| `trace_key` | string(128) | 是 | — | 幂等：如 `fulfillment_order_line:88:route` / `case:12:after_sale` | 同一业务动作只记一次 |
| `matched` | boolean | 是 | `false` | — | 是否命中（false=评估未命中，用于解释链路） |
| `outcome` | string(16) | 是 | — | `applied` / `fallback` / `blocked` / `skipped` | 结果 |
| `action_result` | json | 否 | — | — | 动作执行结果摘要（选中的 location_id/拆单结果/挂起原因/拒绝码） |
| `decided_at` | datetime | 是 | now | — | 决策时间 |
| `created_at` | datetime | 是 | now | — | |

**约束**：append-only（禁 UPDATE/DELETE，触发器守卫）；唯一 `(tenant_id, trace_key, rule_id, rule_version)`（`rule_id` 为空时以 0 参与）；保留期 ≥ 180 天（归档策略 O6 再定）。

#### 2.4.3 规则类型 × 动作白名单（总表）

| `rule_type` | 典型动作 `action.type` | 结果落点 | 期次 |
|---|---|---|---|
| `review` | `hold_order` / `auto_confirm` / `reject_order` / `flag_risk` | `holds` / `sales_order.status` / `task` | B2C/O2 |
| `validate` | `allow_order` / `hold_for_validation` / `reject_order` / `require_approval`（预占前资格校验，`R-OMNI-1`；参数与条件白名单见 §4.6.1） | `holds` / `task` / `approval` / `rule_hit_log`（**不直写订单金额/状态事实**；`reject_order` 委托领域服务） | O-C4（v0.7） |
| `route` | `select_store` / `select_warehouse` / `split_by_location` / `ban_location` / `select_carrier`（B2C 快递优选，参数见 B2C spec §2.11）；`dry_run` 仅用于决策模拟（§6.2，不落库） | `fulfillment_order_line.location_id` / `decision_key` / `shipment.carrier` / `rule_hit_log.action_result`（含 `decision_cost_gap`） | O2/B2C P1 |
| `split_merge` | `split_order` / `merge_orders` / `hold_for_combine` | `fulfillment_orders/lines`（`parent_line_id`/`split_reason`） | O2 |
| `gift` | `add_gift_line` / `require_combined_ship` | 履约行/备注 | O2(可选) |
| `after_sale` | `allow_return` / `deny_return` / `route_return_location` / `refund_mode` / `require_inspection` / `allow_exchange` / `apply_return_fee` / `chargeback_deduction` / `early_refund_on_first_scan` / `assign_disposition`（`R-OMNI-7`，参数见 §4.5.1） | `cases` 处理结果 / `sales_orders(return)` / `retail_returns` / `fulfillment_pickup` / 过账（委托 `InventoryPostingService`） | O3 / O-C4（v0.7 增量） |
| `redispatch` | `reroute_order` / `re_allocate` / `substitute_item` / `reassign_carrier` / `cancel_and_refund`（短拣/替代/承诺重算见 §4.10）；`substitute_item` 可前移到路由候选阶段（`R-OMNI-8`，见 §4.3 注记） | `change_requests` / OMS 改派 / 履约行 / `task` | O2 |
| `allocation` | `run_reallocation`（仅预留声明，`R-OMNI-3`；支持 `dry_run=true`/幂等键/写 `rule_hit_log`+`task`，执行委托既有预占与锁服务，禁止直写 `inventory_reservation`） | 委托预占/锁服务；`rule_hit_log` / `task`（**本 spec 不实现，O5/O6 或 B2B 立项**） | 预留（O5/O6/B2B） |
| `settlement` | `attribute_performance` / `split_commission` / `internal_settle` | 财务域（O5，§2.7） | O5 |
| `member_earn` | `earn_points` / `earn_growth` / `tier_upgrade` | `member_growth_ledger` / `member_account`（§4.7） | O4 |

> 动作白名单与 `condition` 字段白名单以本节为唯一契约；实现新增动作必须先改本 spec 并补 `rule_type × action` 契约测试（§8）。B2C 平台模式扩展字段/动作明细见 `spec-b2c-ecommerce-module-scope-2026-12-15.md` §2.11，已并入本表与 §4.3/§4.5/§4.6 白名单（单一登记处 = 本 spec；B2C §2.11 为平台侧说明）。

### 2.5 会员子域对象（`domain=member`，O4）

边界：只做「身份 OneID + 等级/积分成长 + 同意合规 + 渠道能力矩阵」；**不做** B2B 客户（`customer_accounts` 保持独立）、营销自动化/券/储值（二期/外接）、地址簿（交易地址以订单快照/`party_addresses` 承载）。会员号码 `member_no` 作为全平台 `member_ref` 引用值（订单/POS 只存该值，不建物理外键）。

#### 2.5.1 `member_account`（会员账户）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `member_no` | string(32) | 是 | 服务生成 | `(tenant_id, member_no)` 唯一；`M` + 10 位序列/雪花 | 对外 `member_ref` |
| `party_id` | integer | 是 | — | FK `party.id`；`(tenant_id, party_id)` 唯一；`party.party_type='person'` | 个人身份底座 |
| `status` | string(16) | 是 | `active` | `active` / `merged` / `frozen` / `closed` | 状态机见下 |
| `merged_into_member_id` | integer | 否 | — | `status='merged'` 时必须非空；FK `member_account.id` | 被归并到的主账户 |
| `tier_id` | integer | 否 | — | FK `member_tier.id` | 当前等级（由成长账本计算/升降级任务写入） |
| `tier_valid_until` | datetime | 否 | — | — | 等级有效期（等级过期/降级任务用；空=长期） |
| `growth_total` | number(18,4) | 是 | `0` | 只读（派生 = Σ`growth_delta`） | 累计成长值 |
| `points_balance` | number(18,4) | 是 | `0` | 只读（派生 = Σ有效 `points_delta`，排除过期/冲正） | 可用积分余额 |
| `primary_phone` | string(32) | 否 | — | `semantics.pii`：`mask: last4`，`revealable: true`，`reveal_permission: member_account:sensitive_read` | 主手机号（明文加密存储，读面默认掩码） |
| `primary_phone_hash` | string(64) | 否 | — | 索引；服务计算（规范化后 SHA-256） | 归并查找键，不单独作为绑定事实（绑定事实在 `member_identity`） |
| `register_channel` | string(32) | 是 | — | `pos` / `web` / `miniprogram` / 平台渠道码 | 首次入会渠道 |
| `register_shop_id` | integer | 否 | — | FK `channel_shop.id`（平台店）或 `location.id`（门店，按 `register_channel` 口径） | 入会门店/店铺 |
| `home_location_id` | integer | 否 | — | FK `location.id` | 归属/服务门店（招募/服务归属，用于门店业绩归属与导购服务；可空=未指定；变更审计） |
| `register_at` | datetime | 是 | now | — | 入会时间 |
| `last_active_at` | datetime | 否 | — | — | 最近一次识别/消费时间（异步更新） |
| `remark` | string(500) | 否 | — | — | 备注 |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | |

**状态机**：

| 动作 | 从 | 到 | 守卫/说明 |
|---|---|---|---|
| `merge_into` | active | merged | 必须写 `member_merge_log(action='merge')`；目标账户必须 `active`；合并方积分/成长/身份全部迁移并留快照；不允许合并到自己/形成环；`merged_into_member_id` 必填 |
| `unmerge` | merged | active | 仅允许管理员权限 `member_account:update` + 审计；写 `member_merge_log(action='unmerge')`；按日志快照迁回身份/积分（积分不足则生成调整台账，不允许负余额） |
| `freeze` | active | frozen | 风控/纠纷冻结；冻结期间不可积分/绑身份，可查 |
| `unfreeze` | frozen | active | 审计 |
| `close` | active | closed | 需 `points_balance=0` 且无 `granted` 营销类 consent 或已全部撤回；注销后 `member_identity` 置 `unbound`、手机号掩码保留；禁止物理删除（合规留存） |
| 其他 | — | — | `closed` 终态；`merged` 不可再被合并/冻结 |

**守卫**：`G-MA-1` `party.party_type='person'`；`G-MA-2` 修改 `points_balance/growth_total` 仅允许服务账户写入（接口/导入均只读）+ 并发以账本重算为准；`G-MA-3` `primary_phone` 仅允许会员服务写入（**唯一明文加密存储处 + PII revealable**），变更必须同步 `member_identity(phone/global)` 与派生 `primary_phone_hash` 并写审计；绑定/唯一性真源=`member_identity`，`primary_phone_hash` 为派生索引缓存（对账修复，§1.6 F-O-4）。

**索引**：`uidx_ma_member_no (tenant_id, member_no)`；`uidx_ma_party (tenant_id, party_id)`；`idx_ma_phone_hash (tenant_id, primary_phone_hash)`；`idx_ma_status_merged (tenant_id, status, merged_into_member_id)`；`idx_ma_tier (tenant_id, tier_id)`。

#### 2.5.2 `member_identity`（会员渠道身份/归并键）

> 渠道码枚举统一为 `channel_code` **超集**（`global/pos/web/miniprogram` + 平台码 `taobao/tmall/jd/douyin/pdd/wechat_shop/xhs/kuaishou/dewu`，见 §11.3 M-O-1）；本表与 `member_channel_capability.channel_code` 复用该枚举，不另定义第二套取值；B2C `channel_shop.channel_code` 仅允许平台码子集（由 `G-CS-4` 守卫）。平台类身份的 `shop_id` 引用 `channel_shop.id`（建表依赖见 §11.2）。

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `member_id` | integer | 是 | — | FK `member_account.id`（仅 `active` 账户可绑定） | 所属会员 |
| `identity_type` | string(16) | 是 | — | `phone` / `unionid` / `openid` / `member_card` / `platform_member` | 身份类型 |
| `identity_value_hash` | string(64) | 是 | — | 服务计算：手机号按 E.164 规范化（去空格/横线，默认 `+86`）；其余去空白后 SHA-256 | 归并查找键 |
| `identity_value_mask` | string(64) | 是 | — | 手机号 `138****5678`；openid/unionid 前 4 后 4 | 展示用，不存明文 |
| `channel` | string(32) | 是 | `global` | `global`（手机号类）/ `pos` / `web` / `miniprogram` / `taobao` / `jd` / `douyin` / `wechat_shop` / `pdd` / `xhs` / `kuaishou` / `dewu` | 来源渠道；手机号归并用 `global` |
| `shop_id` | integer | 否 | — | FK `channel_shop.id`（平台身份必填） | 平台店铺 |
| `external_member_no` | string(64) | 否 | — | — | 平台会员号/实体卡号引用（非 PII） |
| `is_primary` | boolean | 是 | `false` | 同一 `member_id + identity_type + channel` 最多一条主身份（服务保障） | 主身份（展示/默认联系用） |
| `verified_at` | datetime | 否 | — | — | 校验时间（短信/平台 OAuth/门店核验） |
| `status` | string(16) | 是 | `active` | `active` / `unbound` / `replaced` | 状态机：`active → unbound`（解绑/注销）、`active → replaced`（换绑：旧值标记 replaced 并指向新记录） |
| `unbind_reason` | string(200) | 否 | — | `status != active` 时必填 | |
| `created_at` / `updated_at` | datetime | 审计 | — | `audit_aspect` | |

**约束/守卫**：
- 部分唯一索引 `uidx_mi_active_identity (tenant_id, identity_type, identity_value_hash, channel) WHERE status='active'`：**一个活跃身份只能绑定一个 active 会员**。
- 绑定时若命中他人 active 身份：① 若双方无冲突且策略允许 → 触发归并任务（`merge` 需权限/审批）；② 否则拒绝并返回 `MEMBER_IDENTITY_CONFLICT`（进 `task`），**禁止静默覆盖**。
- 平台类身份（`platform_member`/`openid`/`unionid`）写入前必须校验 `member_channel_capability(channel_code, 'identity_bind')` 为 `supported/limited` 且 `is_enabled`；`unsupported` 直接拒绝 `MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED`，不落库。
- 手机号明文只落 `member_account.primary_phone`；`member_identity` 不存明文；**绑定与唯一性真源=`member_identity`（`phone/channel='global'`）**，`member_account.primary_phone_hash` 仅为派生索引缓存（由主身份同步写入，对账任务可修复），禁止其他表/服务另存手机号明文或独立真相（§1.6 F-O-4）。
- **索引**：`idx_mi_member (tenant_id, member_id, status)`；`idx_mi_lookup (tenant_id, identity_type, identity_value_hash, channel)`。

#### 2.5.3 `member_tier`（等级定义配置）

| 字段 | 类型 | 必填 | 默认 | 约束 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `tier_code` | string(32) | 是 | — | `(tenant_id, tier_code)` 唯一 | 等级编码 |
| `name` | string(50) | 是 | — | — | 等级名 |
| `rank` | integer | 是 | — | ≥1；`(tenant_id, rank)` 唯一；数值越大等级越高 | 排序 |
| `min_growth` | number(18,4) | 是 | `0` | ≥0；同一租户 `rank` 升序时 `min_growth` 必须非递减 | 晋级门槛（累计成长值） |
| `validity_months` | integer | 否 | 空=永久 | ≥1 | 等级有效期（滚动月；用于到期复核/降级） |
| `downgrade_enabled` | boolean | 是 | `false` | — | 是否启用到期降级（默认不降，O4 先只升不降） |
| `benefits` | json | 否 | — | — | 权益展示清单（仅展示/查询，不驱动券/储值） |
| `is_enabled` | boolean | 是 | `true` | — | 启用开关 |
| `description` | string(500) | 否 | — | — | |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

约束：`G-MT-1` 修改 `min_growth` 不回算历史流水，只影响后续升级计算（需重算走显式任务）；`G-MT-2` 被引用的等级不可删除（`deletion_policy: restrict`）。

#### 2.5.4 `member_growth_ledger`（积分/成长单点账本，只追加）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `member_id` | integer | 是 | — | FK `member_account.id` | 账户 |
| `change_type` | string(16) | 是 | — | `earn` / `redeem` / `expire` / `adjust` / `reverse` | 变动类型 |
| `points_delta` | number(18,4) | 是 | `0` | 可正可负；`redeem`/`expire`/`reverse` 为负或 0 | 积分变动 |
| `growth_delta` | number(18,4) | 是 | `0` | 可正可负 | 成长值变动 |
| `biz_key` | string(128) | 是 | — | `(tenant_id, biz_key)` 唯一 | 幂等键：`order:{id}:earn` / `return:{id}:reverse` / `member:{id}:adjust:{seq}` |
| `source_doc_type` | string(32) | 是 | — | `sales_order` / `retail_transaction` / `sales_return` / `retail_return` / `manual` / `expire_job` | 来源类型 |
| `source_doc_id` | integer | 否 | — | — | 来源单据 id |
| `calc_basis` | json | 否 | — | — | 计算依据快照（金额、比例、规则版本，可空） |
| `occurred_at` | datetime | 是 | — | — | 业务发生时间（积分/成长归属口径） |
| `expires_at` | datetime | 否 | — | 仅 `earn` 可填 | 积分过期时间（空=不过期） |
| `status` | string(16) | 是 | `posted` | `posted` / `expired` / `reversed` | 状态（过期/冲正追加新流水并更新原流水状态） |
| `remark` | string(200) | 否 | — | — | |
| `created_at` | datetime | 是 | now | — | |

**约束**：
- append-only（触发器拦截 UPDATE 金额字段 / DELETE；仅允许服务层更新 `status` 为 `expired/reversed` 及追加反向流水）。
- `G-MGL-1` 写入前按 `biz_key` 幂等：已存在则直接返回原流水（重复回调不重复计分）。
- `G-MGL-2` 扣减/冲正不得使 `points_balance < 0`（并发加锁：`SELECT ... FOR UPDATE` 账户行或按 member_id 序号化）；不足则拒绝 `MEMBER_POINTS_INSUFFICIENT` 并进 `task`。
- `G-MGL-3` 账户 `status='merged'` 时禁止直接写新流水（应写合并后账户）；`closed/frozen` 同理拒绝（`expire_job` 除外）。
- 索引：`uidx_mgl_biz (tenant_id, biz_key)`；`idx_mgl_member_time (tenant_id, member_id, occurred_at)`；`idx_mgl_expire (tenant_id, status, expires_at)`（过期任务扫描）。
- 余额口径：`points_balance = Σ points_delta WHERE status='posted' AND (expires_at IS NULL OR expires_at > now)`；`growth_total = Σ growth_delta WHERE status='posted'`；派生缓存回写 `member_account`（重算服务可随时修复，真源=账本）。

#### 2.5.5 `member_consent`（同意/授权记录）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `member_id` | integer | 是 | — | FK `member_account.id` | 会员 |
| `consent_type` | string(32) | 是 | — | `privacy_policy` / `membership_terms` / `marketing_sms` / `marketing_push` / `marketing_email` / `platform_data_sharing` | 授权类型 |
| `channel` | string(32) | 是 | `global` | 同 `member_identity.channel` | 授权采集渠道 |
| `status` | string(16) | 是 | `granted` | `granted` / `revoked` | 当前态 |
| `policy_version` | string(32) | 是 | — | — | 协议版本 |
| `evidence_ref` | string(255) | 否 | — | — | 授权凭证引用（勾选记录/回执/工单号） |
| `granted_at` | datetime | 是 | now | — | 授权时间 |
| `revoked_at` | datetime | 否 | — | `status='revoked'` 时必填 | 撤回时间 |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**约束**：`(tenant_id, member_id, consent_type, channel)` 唯一（当前态表；每次变更写 `audit_logs` 保留历史，不新建流水表）；撤回后不得继续该类型的营销/平台数据同步（服务层门禁，违规记审计告警）；`platform_data_sharing` 撤回需同步停止平台会员同步任务。

#### 2.5.6 `member_merge_log`（合并/拆分/解绑审计，只追加）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `action` | string(16) | 是 | — | `merge` / `unmerge` / `unbind` | 动作 |
| `survivor_member_id` | integer | 是 | — | FK `member_account.id` | 保留账户（unbind 时=所属会员） |
| `merged_member_id` | integer | 否 | — | `merge/unmerge` 必填 | 被合并/迁出账户 |
| `identity_ids` | json | 否 | — | identity id 数组 | 涉及身份 |
| `reason` | string(200) | 是 | — | — | 原因 |
| `operator_id` | integer | 否 | — | — | 操作人 |
| `snapshot` | json | 否 | — | — | 操作前账户/身份/余额快照（unmerge 还原依据） |
| `occurred_at` | datetime | 是 | now | — | 发生时间 |
| `created_at` | datetime | 是 | now | — | |

append-only 守卫；`unmerge` 必须能找到对应 `merge` 快照。

#### 2.5.7 `member_channel_capability`（渠道能力矩阵，配置）

| 字段 | 类型 | 必填 | 默认 | 约束/枚举 | 说明 |
|---|---|---|---|---|---|
| `id` | integer | 是 | 自增 | PK | |
| `tenant_id` | integer | 是 | — | — | |
| `channel_code` | string(32) | 是 | — | 同上渠道枚举 | 平台/渠道 |
| `capability` | string(24) | 是 | — | `identity_bind` / `points_sync` / `tier_sync` / `coupon_sync` / `stored_value_sync` / `order_history_read` | 能力项 |
| `support_status` | string(16) | 是 | `unsupported` | `supported` / `limited` / `unsupported` | 能力状态 |
| `limitation_note` | string(255) | 否 | — | `limited/unsupported` 时建议填写 | 对外/客服用说明（如「平台不支持积分回传」） |
| `valid_from` | date | 是 | 当天 | — | 生效日 |
| `valid_to` | date | 否 | 空=长期 | — | 失效日 |
| `is_enabled` | boolean | 是 | `true` | — | 启用 |
| `created_at` / `updated_at` | datetime | 审计 | — | — | |

**约束**：`(tenant_id, channel_code, capability)` 唯一；默认种子：`unsupported`（未配置即拒绝平台侧该能力的承诺），`limited` 需说明原因；服务层在平台会员绑定/积分同步/等级同步前必须查询本矩阵（§4.7）。

### 2.6 既有对象复用契约（零新增列优先）

| 对象 | 使用字段 | 全渠道用法 | 需新增列？ |
|---|---|---|---|
| `location` | `id/org_id/party_id/location_type/warehouse_role/calendar_id/time_zone/latitude/longitude/address_id/status` | 门店主数据、营业日历、距离计算、退货地址回退 | 否 |
| `fulfillment_order` | `id/fulfillment_no/order_id/execution_channel/fulfillment_type/status/source_profile_key` | `execution_channel ∈ {ship, pickup}`；门店履约单复用，不新建 | 否 |
| `fulfillment_order_line` | `id/location_id/qty_requested/qty_allocated/qty_shipped/qty_fulfilled/status/promised_ship_date/promised_delivery_date/shipment_id/packing_unit_id/decision_key/decided_at` | 路由选店写 `location_id`；`decision_key` 记录路由决策键；超时重派走 OMS 改派（`split_reason`/`change_version`） | 否（如 OMS 实现缺 `decision_key/decided_at` 按 OMS spec 补齐） |
| `fulfillment_pickup` / `_lines` | `pickup_code/pickup_mode ∈ {in_store,curbside,locker}/pickup_location_id/authorized_pickup_name/phone/ready_at/pickup_expires_at/picked_up_at/status ∈ {pending,ready,completed,expired,cancelled}`；line `qty_picked/idempotency_key` | BOPIS 核销、部分提货、到期回收 | 否（PII 永久脱敏遵循 PII spec） |
| `inventory_reservation` | `demand_object_type ∈ {sales_order_line, fulfillment_line, stock_display, stock_safety, ...}/peg_type ∈ {soft,hard}/location_id/item_id/qty_reserved/qty_fulfilled/reservation_key/valid_from/valid_to/status` | 展示锁/安全缓冲 = `stock_display/stock_safety` 预占；软锁/硬锁 = `peg_type`；TTL = `valid_from/valid_to` | 否 |
| `inventory_lock` | `lock_code_id/org_id/item_id/location_id/qty/status ∈ {active,released,expired}/source_doc_type/id/reason` | 物理冻结（停售/质检/盘点/离线差异待查） | 否 |
| `inventory_allocation_rules` / `inventory_quota_ledger` | `channel/scope_level/scope_id/location_group_id/cap_qty/used_qty/priority/valid_from/valid_to`；ledger `rule_id/schedule_id/seq/qty/status/expires_at` | 渠道配额（G5 真源）；`inventory_policy.allocation_rule_id` 引用 | 否 |
| `sales_order` | `channel/order_source/source_order_no/refund_mode/refund_channel/exchange_mode/document_type_id→document_category` | 平台/自营订单、退货/换货；`replacement_of_order_id` 按 OMS G7 规划列 | 否 |
| `sales_order_line` | `reference_line_id/return_reason/credit_action/inventory_disposition/replacement_action/qty_authorized/line_type_id` | 退货原行回指、三轴处置、可退量 | 否 |
| `retail_transactions` | `channel/external_order_ref/member_ref/posting_state/occurred_at` | POS 即时单；离线标记按 retail T4（`v578`）实际字段 | 否 |
| `retail_returns` | `original_transaction_id/refund_tender_mode/return_type/status/is_offline/exchange_transaction_id` | POS 原单退货/换货；BORIS 选择链路的判定 | 否 |
| `promotions` / `promotion_rules` / `promotion_scopes` | `channel ∈ {all,pos,online_pickup,marketplace}` + 规则/scope | 渠道/会员促销 scope；平台外部优惠不写价 | 否（扩展枚举值按 domain-rule 流程） |
| `cases` | `case_type_id/case_no/source_object_type/source_object_id/channel/status/stage/owner_user_id/due_at/external_ref` | 全渠道售后入口/仲裁记录（新增 case_type 种子） | 否 |
| `task` | `type/status/doc_ref_type/doc_ref_id/due_at/sla/priority/origin_key` | 门店拣货/打包/交接/核销/验货/校准/重派任务 | 否 |
| `holds` / `change_requests` / `approval` | 既有契约 | 挂起释放、改址/改派、权限审批 | 否 |
| `party` / `party_addresses` | `party_type='person'` 等 | 会员身份底座与地址 | 否 |
| `delivery_slot` | `location_id/slot_date/start_time/end_time/capacity/reserved_qty/cutoff_at`（按实际 schema 字段对齐） | BOPIS/curbside/即时配送的取货/送达时段容量与预约（不新建时段表） | 否 |
| `carrier_capability` | `carrier_name/service_level/capability/effective_from/effective_to/status` 等 | 门店发货/快递优选的承运商服务级别、覆盖能力（冷链/大件/拦截/面单）、时效与成本评分输入 | 否（费率/成本估算可按 route action params 或既有运价配置，不私加列） |

> 原则：若实现中发现必须扩列（如 `fulfillment_order_line` 缺 OMS 已规划的 `decision_key/decided_at`），按所属对象 spec 变更流程补，不在本 spec 私加列。

### 2.7 O5 结算/归属对象边界（财务域另立 spec）

本 spec 只冻结**输入口径**与事件，不建账表：

| 对象（财务域规划） | 关键字段（草案） | 归属 | 输入事件/来源 |
|---|---|---|---|
| 结算/归属规则（不另建表） | 规则条件/动作统一复用 `order_processing_rule(rule_type='settlement')` + `rule_hit_log`（本 spec §2.4/§4.6）；财务域只扩展 `settlement` 动作参数/计算服务（platform_commission/performance_attribution/guide_commission/delivery_fee/subsidy_share/internal_settlement） | 规则配置=全渠道规则表；计算/账务=财务域（O5） | 规则命中经 `rule_hit_log` 传递；**不再存在第二套 `settlement_rule` 表** |
| `store_performance_fact` | `sales_order_id/sales_order_line_id/location_id/performance_type ∈ {ship_from_store, bopis, boris, retail} /amount/qty/period/rule_hit_id` | 财务域（O5） | 订单完成/退货完成事件；**只读投影**，不进 `store_day_closes` |
| `store_commission_ledger` | `employee_id/store_id/order_id/amount/rule_id/period/status` | 财务域（O5） | 导购/门店激励 |
| `internal_settlement` | `from_org_id/to_org_id/party_id/settlement_type ∈ {franchise, consignment, cross_entity}/amount/period/status/agreement_ref` | 财务域（O5） | 加盟/寄售/跨法人；D-O13 共享前置协议 |
| `channel_settlement_bill(_line)` | 见 `spec-b2c-ecommerce-module-scope-2026-12-15.md` §2.9：账单批次/店铺/账期/订单/退款/佣金/推广/补贴/达人佣金/技术服务费/对账状态 | **电商域（B2C spec 所有）**；财务域与全渠道只读消费（不重复建表） | 平台账单导入与匹配（B2C P2）；差异进 `task`；利润/凭证在财务域 |

**冻结边界**：
1. 零售日结 `store_day_closes` **只统计门店钱箱/POS 交易/门店退货**，不包含线上履约单金额；门店全渠道贡献只在 `store_performance_fact` / 读模型体现（D-O10）。
2. 结算计算必须引用 `rule_hit_log` 的规则版本，可回溯到订单行与规则快照。
3. 分账/清分/开票执行归 L1 财务支付域，全渠道层不写财务分录。

---

## 3. 状态机与关键旅程

### 3.1 状态机总表

| 对象 | 状态 | 迁移 | 真源 |
|---|---|---|---|
| `location_fulfillment_profile` | `active / paused / disabled` | §2.2 动作表（pause/resume/disable/enable） | 本表 `transitions` |
| `sales_order`（线上单/退货/换货） | 既有状态机 | 复用 OMS/sales spec；全渠道不新增状态 | `sales_orders` |
| `fulfillment_order_line` | 既有（pending→allocated→shipped→fulfilled 等） | 复用 OMS；门店发货在 `allocated` 后增加门店作业 task，不新增状态 | `fulfillment_order_lines` |
| `fulfillment_pickup` | `pending → ready → completed / expired / cancelled` | 复用既有；部分提货以 `fulfillment_pickup_lines.qty_picked` 表达，不新增状态 | `fulfillment_pickups` |
| 售后请求（`cases`） | 复用 `cases` 状态（opened/in_progress/resolved/closed 等） | 全渠道新增 `case_type` 种子：`omni_after_sale`（售后退货退款）、`omni_arbitration`（平台仲裁）、`omni_fulfillment_exception`（履约异常） | `cases` |
| `sales_return` / `retail_return` | 既有（零售 `retail_returns`：draft/submitted/approved/posted/reversed 等按 retail spec） | 复用，不新增链 | 各自事实表 |
| `order_processing_rule` | 无状态机（`is_enabled` + 生效窗口） | — | `order_processing_rules` |
| `member_account` | `active / merged / frozen / closed` | §2.5.1 | `member_accounts` |
| `member_identity` | `active / unbound / replaced` | §2.5.2 | `member_identities` |
| `member_consent` | `granted / revoked` | 可撤回；撤回写审计 | `member_consents` |

### 3.2 旅程 A：线上单门店发货（Ship-from-Store，O2）

**前置**：O1 已部署（`location_fulfillment_profile`、`inventory_policy`、ATP 服务）；平台/自营单已进入 `sales_orders(channel='ecommerce')`（B2C 适配器或自营下单）。

| 步 | 动作 | 对象/服务 | 幂等/失败处理 |
|---|---|---|---|
| A1 | 订单确认/支付成功 → 触发履约编排 | `sales_orders` → OMS 编排 | 已存在履约单则复用（幂等键：`sales_order_id`） |
| A2 | 审单规则 | `order_processing_rule(rule_type='review')` → `holds` / 自动确认 | 命中留 `rule_hit_log`；命中 hold 生成 task，人工释放走 `holds` 释放动作（遵循 OMS v37 挂起释放责任矩阵） |
| A3 | ATP 预占（支付前软锁/支付后硬锁） | `inventory_reservation`（`peg_type=soft/hard`，`reservation_key=order:{id}:line:{line_id}`） | 软锁按 `soft_lock_ttl_minutes` 过期释放；支付失败释放并关单 |
| A4 | 门店候选过滤（硬过滤） | `location_fulfillment_profile` + `inventory_policy` + `inventory_reservation` | 过滤项：`status='active'`、`share_policy='shared'`、`ship_from_store_enabled=true`、`ownership_type` 允许、截单/时段、`daily_capacity_qty`/`max_open_orders` 未超、非停发、可售 ATP ≥ 行需求 |
| A5 | 5 维打分选店 | `order_processing_rule(rule_type='route')`（§4.3） | 无候选 → `split_by_location` 或转仓库发货 + 告警 task；无规则命中 → 兜底默认仓；写 `rule_hit_log` |
| A6 | 生成门店作业 | OMS 建 `fulfillment_orders`/`lines`（`location_id=门店`、`execution_channel='ship'`）；生成 `task`：`store_pick` → `store_pack` → `store_handover` | 任务 `origin_key=fol:{id}:pick` 幂等；`doc_ref_type='fulfillment_order_line'` |
| A7 | 打包/交接、取号 | `shipments` / `deliveries` / `handling_units` / 电子面单（B2C 适配器） | 面单失败重试或手动录入单号；不允许跳过交接直接发货 |
| A8 | 发货回传、轨迹、签收 | 平台回传（B2C 适配器）；`deliveries` 签收 | 回传幂等键 `(shop_id, fulfillment_no, shipment_no)`；失败进 task 重试 |
| A9 | 承诺监控与超时重派 | 定时任务扫 `promised_ship_date`/`promised_delivery_date`；`order_processing_rule(rule_type='redispatch')` → OMS 改派/拆单 | 超时未交接/未揽收：生成 `task` 升级；重派换店需满足 ATP；换承运商写改派记录；不可重派则退单/退款并审计 |

**承诺口径**：`promised_ship_date = order_date + ceil((cutoff_time - order_time)>0 ? 0 : 1) + handling_time_minutes/1440`（简化：截单前当日可发、截单后次日，具体按门店日历；路由结果必须写 `promised_ship_date`，且 ≤ 渠道承诺 SLA，否则该店硬过滤）。

### 3.3 旅程 B：线上买门店自提（BOPIS，O2）

| 步 | 动作 | 对象/服务 | 规则/幂等 |
|---|---|---|---|
| B1 | 查询附近门店可提与时段 | `POST /api/omni/pickup/stores/query`：按收货地/定位返回距离、`pickup_atp`、门店能力（`bopis/curbside`）、可选取货时段（复用 `delivery_slot.capacity/reserved_qty/cutoff_at`） | 只读查询不占库存/时段；无能力/停用/加盟排除；可按距离排序与上限裁剪 |
| B1a | 下单选择自提门店与时段 | 选店 + 时段预约（`delivery_slot` 占用/释放；容量满则不可选）；整单/行级校验（§B1） | 时段占用幂等（下单/支付超时释放）；`curbside` 需 `curbside_enabled=true`；不可超卖/超时段容量 |
| B2 | 生成提货核销与预占 | `fulfillment_pickup`（`pickup_mode ∈ in_store/curbside/locker`、`pickup_code` 一次性、`authorized_pickup_name/phone`、`pickup_expires_at` = 备货完成 + 保留时长，默认 72h 可配）+ `inventory_reservation(peg_type='hard', demand_object_type='fulfillment_line')` | `pickup_code` 全局唯一且一次性；核销幂等键 `idempotency_key` |
| B3 | 门店备货上架任务 | `task(store_pick)` → `fulfillment_pickup.status='ready'`（可部分 ready 按行） | 备货超时 → task 升级/重派 |
| B4 | 到店核销/部分提货/路边自提 | `confirm_fulfillment_pickup` + `fulfillment_pickup_lines(qty_picked)`；`curbside`：顾客到达签到（`task_kind='curbside_checkin'`，含到达时间/车位/车辆标识最小化记录）→ 店员送达核销 | 部分提货后未提部分保持 pending/ready；核销需权限 `fulfillment_pickup:confirm`；受权提货人校验（PII 态不展示明文，掩码核对）；签到/核销幂等 |
| B5 | 到期未提回收 | 定时任务：`expire_fulfillment_pickup` → 释放预占 → 平台/订单侧按规则退款或退回可售 | 回收先于退款（遵循 OMS v35）；生成 `task` 通知顾客；加盟店不参与时不得选为自提店 |
| B6 | 跨店提货（可选） | 按 OMS 规则走「调拨交付 → 到店 → 提货」两段 | 不做跨法人直接提货（V8） |

### 3.4 旅程 C：线上买门店退（BORIS / 通退通换，O3）

| 步 | 动作 | 对象/服务 | 规则/幂等 |
|---|---|---|---|
| C1 | 发起售后 | 统一售后入口：`cases(case_type='omni_after_sale')`（来源：平台 `channel_after_sale` / 客服 / 门店 / 顾客） | 幂等键：`platform_after_sale_no` 或 `(order_id, line_id, request_seq)`；从平台同步时挂 `external_ref` |
| C1a | RMA/退货码、取件与寄回 | 生成 RMA 参考（统一用退货单号/售后 case 号，不另建 RMA 表）；支持门店送修/自行寄回/上门取件预约（复用 `delivery_slot`/承运商与逆向物流；平台取件/面单走 B2C 适配器 `get_return_label`）；登记退货物流单号与寄出时间，到店/到仓收货登记 | 退货物流单号/收货/举证材料存 `channel_after_sale`（平台侧）或 case/退货单证据；幂等键 `after_sale_case_id`；未登记寄出/无物流不进入验货完成；平台举证时限进 task |
| C2 | 原单定位与鉴权 | 按 `sales_order.source_order_no` / 手机号哈希 / 核销码查询；跨店查单需数据范围 + 审计 | PII 查看走 revealable + `sales_order:sensitive_read` |
| C3 | 售后策略判定 | `order_processing_rule(rule_type='after_sale')`：窗口、品类可退、拆封/质检、原路退/门店代收、是否允许换货/仅退款、平台时效与仲裁 SLA、是否需验货 | 命中写 `rule_hit_log`；拒绝返回明确码 `AFTER_SALE_WINDOW_EXPIRED` 等；平台单同时校验平台规则（不满足平台时效即拒绝/转平台仲裁） |
| C4 | 退货路径判定（BORIS） | 策略动作 `route_return_location`：门店可退（`return_center_enabled=true` 且 `share_policy='shared'`）或平台寄回/仓库 | 门店不可退 → 回落平台寄回；跨渠道退款方式按 `refund_mode/refund_channel` 配置 |
| C5 | 生成执行单 | 线上原单：`sales_orders(document_category='return', reference_line_id=原行)`；POS 原单：`retail_returns`；二者均按原单类型判定，**不混用** | 幂等：`(source_order_id, line_id, after_sale_case_id)` 唯一（服务幂等键） |
| C6 | 门店验货任务 | `task(return_inspect)` + `case` 记录验货结果（数量/残次/可售/待检） | 验货通过才允许回库；验货不通过 → 仲裁/退回 |
| C7 | 库存处置 | 可售回补 → 门店可用（`inventory_transaction` 入库 + 刷新展示锁/配额）；待检 → 隔离库位（`inventory_lock`/质量状态）；报损 → 调整 | 回补受 `inventory_policy` 约束，防止回补后立即被线上软锁误占 |
| C8 | 换货（可选） | `sales_orders(document_category='exchange', replacement_of_order_id=原单, exchange_mode ∈ advance/after_receipt)` + 新履约行 | 差额走 credit/debit memo；不新建换货引擎（D-O7） |
| C9 | 退款执行 | 财务 L1：线上原路退（平台/支付通道）/门店收银原路/现金/授权；`refund_mode ∈ original/offline/manual` | 退款幂等键：`after_sale_case_id + refund_seq`；失败重试与挂账进 task；跨渠道退款留审计 |
| C10 | 平台同步与仲裁 | 平台售后状态回传/映射（B2C `channel_after_sale`）；超时/拒收/争议走 `cases(case_type='omni_arbitration')` + `task` SLA 升级 | 平台时效倒计时可查询；超时升级责任人在 `cases.owner_user_id` |

### 3.5 旅程 D：会员 OneID 与跨渠道权益（O4）

| 步 | 动作 | 对象/服务 | 规则 |
|---|---|---|---|
| D1 | 触点识别/入会 | POS 手机号/会员码、自营商城登录、平台官方会员绑定 | 每个入口先查 `member_identity` 活跃记录 + `member_channel_capability(channel,'identity_bind')` |
| D2 | 归并判定 | 按优先级查找：① `phone` 哈希 → ② `unionid` → ③ `openid + shop_id` → ④ `member_card` / `platform_member + shop_id` | 命中唯一活跃会员 → 绑定；命中不同会员 → 进入合并审核流（写 `member_merge_log`）；无命中 → 新建（同手机号先建 `phone` 身份） |
| D3 | 合并 | `merge_into`：迁移身份、余额、成长、等级取高、consent 取严（营销类取交集或逐项确认） | 需 `member_account:update` + 审计；合并快照存 `member_merge_log.snapshot`；禁止环 |
| D4 | 积分/成长记账 | 业务事件（订单完成/退货冲正/POS 成交）→ 计算 → `member_growth_ledger(biz_key)` 幂等写入 | 规则见 §4.7；退货按原 `earn` 反向 `reverse`；未支付订单不计 |
| D5 | 等级计算 | 异步：`growth_total` 重算 → 命中 `member_tier` 最高 `min_growth` → 更新 `member_account.tier_id` | 只升不降（O4 默认 `downgrade_enabled=false`）；等级变动写审计 |
| D6 | 平台同步 | 仅对 `member_channel_capability` 为 `supported/limited` 的能力同步积分/等级/券；否则返回明确拒绝码 | `unsupported` 不重试、不静默；`limited` 按说明降级；同步任务幂等键 `(channel, member_id, capability, period)` |
| D7 | 同意/撤回 | 采集时写 `member_consent`；撤回置 `revoked` 并停同步 | 撤回后禁止营销触达；`platform_data_sharing` 撤回停止平台同步 |

### 3.6 旅程 E：即时零售/O2O（O6 预留，不阻塞 O1–O5）

- 平台商品上架/门店库存同步（含称重换算、`sync_buffer_qty`/`off_shelf_threshold_qty` 控制停售）→ 平台自动接单 → 门店库存硬锁 → 拣货任务（库位/路径，复用 `task` + 库位，若需拣货策略复用 WMS 拣货）→ 打包 → 呼叫同城配送（适配器）→ 核销/回写平台库存。
- 超时预警、改派、缺货部分退款/取消走 `order_processing_rule(rule_type='redispatch')` 与 `task`。
- 离线时本地成交优先，恢复后按 §4.4 仲裁并校准。

### 3.7 旅程 F：离线成交冲突仲裁（O6/O1 预留规则，retail T4 落地）

1. 门店离线成交（`is_offline=1`，携带 `device_id`/`local_seq`/`occurred_at`）恢复上传 → 按 `occurred_at` 排序回放。
2. 若某物料库存已被线上软锁预占：软锁可让位 → 释放线上软锁（线上单转重派/取消），物理成交优先（`inventory_policy.offline_priority=true`）；硬锁（已支付已下发）不可让位 → 该离线成交进入差异处理：`task` 告警 + 盘点差异/调整，不对线上硬锁强行覆盖。
3. 所有冲突写 `rule_hit_log(rule_type='redispatch' 或专用动作)` + 审计 + `task`，不允许静默丢弃离线成交。

---

## 4. 规则与算法

### 4.1 四层库存与 ATP 口径（O1 核心）

**四层对象映射**：

| 层 | 语义 | 落地对象/字段 | 谁维护 |
|---|---|---|---|
| L1 实物在架 | 门店实际可用在架数量 | `inventory_balance`（按 location/item/uom，可用段） | 库存域（采购/调拨/盘点/销售过账） |
| L2 展示锁定 + 安全缓冲 | 不可承诺的占用（陈列、试穿、安全线） | `inventory_reservation`（`demand_object_type='stock_display'/'stock_safety'`，`reservation_key` 按策略+门店+物料） | 全渠道策略同步任务按 `inventory_policy` 生成/刷新（§4.2） |
| L3 渠道配额 | 渠道可占用的上限与已占用 | `inventory_allocation_rules`（`channel/scope_level/scope_id/location_group_id/cap_qty/used_qty`）+ `inventory_quota_ledger`（只追加） | 库存域 G5 服务；`inventory_policy.allocation_rule_id` 引用 |
| L4 ATP 承诺 | 可向渠道/顾客承诺的数量 | 只读计算服务（§6.1），不落表 | 全渠道 ATP 服务 |

**公式（实现期唯一口径，顺序固定）**：

```
on_hand            = Σ inventory_balance.available(location, item, uom)
reserved_active    = Σ (qty_reserved − qty_fulfilled)
                     [inventory_reservation: location,item,uom
                       AND status IN (open, partially_fulfilled)
                       AND (valid_to IS NULL OR valid_to > now)]
                     # 含 stock_display / stock_safety / soft / hard 全部有效预占
locked_active      = Σ qty [inventory_lock: location,item,status='active'
                            AND (qty IS NULL → 该范围全部在架量)]
atp_base           = max(0, on_hand − reserved_active − locked_active)
atp_sellable       = floor(atp_base × COALESCE(policy.sellable_ratio, 1))
quota_remaining    = 若命中 allocation_rule(channel, location/item/category)
                     且 cap_qty IS NOT NULL → max(0, cap_qty − used_qty) 否则 ∞
atp_channel        = min(atp_sellable, quota_remaining)
atp_report_channel = max(0, atp_channel − COALESCE(policy.sync_buffer_qty, 0))   # 上报平台可售
```

**纪律（五条防超卖铁律，对应研究 §9）**：
1. **展示锁/安全缓冲必先落预占**（`stock_display/stock_safety`），ATP 计算只读预占，绝不再对 policy 数值二次扣减；策略同步任务失败告警，不允许"无缓冲裸奔"。
2. **下单即锁**：提交订单生成软锁（`peg_type='soft'`，`valid_to = now + soft_lock_ttl_minutes`）；支付/审核通过转硬锁（`peg_type='hard'`）；取消/超时释放；发货/核销完成核销（`qty_fulfilled`）。
3. **POS 实时扣减**：门店成交/退货回补走库存域既有过账，成交后立即触发受影响的政策预占刷新（策略同步任务按事件节流，默认 60s 合并刷新）。
4. **渠道配额独立**：平台同步/多平台售卖必须受 `inventory_allocation_rules` 约束；配额占用/释放只用 `inventory_quota_ledger` 追加。
5. **定期盘点校准**：盘点差异审批后走库存调整 + 策略预占重算（§4.9）；ATP 展示值每次返回 `as_of` 时间戳与 `atp_version`。

**可解释返回**（§6.1）：每层给数值与来源（`on_hand/reserved_breakdown/display/safety/locks/sellable_ratio/quota/sync_buffer`），任一仓/门店不足时返回 `reason` 枚举，不允许只返回 0。

**ATP 查询粒度**：`(tenant, channel, location, item, uom)`；批量最多 200 行；结果缓存 TTL ≤ 30s（可配置），缓存键含 `atp_version`；下单校验必须走**实时校验**（`realtime=true`，跳过缓存）。

**渠道 listing 级覆盖（与 B2C `channel_listing` 的单一计算口径）**：`omni_atp_service.query` 接受可选 `listing_override`（来自 `channel_listing` 的 `safety_stock_buffer` / `off_shelf_threshold` / `stock_sync_mode='fixed_virtual'` + `virtual_stock_qty` + 审批引用）并在服务内一次算完：

```
platform_report_qty = max(0, atp_report_channel − listing.safety_stock_buffer)   # 追加扣除（默认 0）
阈值下架判定阈值 = listing.off_shelf_threshold（非空优先） ?? inventory_policy.off_shelf_threshold_qty
若 listing.stock_sync_mode='fixed_virtual' 且审批有效（非预售/未审批拒绝 VIRTUAL_STOCK_NOT_ALLOWED）：
    platform_report_qty = min(platform_report_qty, listing.virtual_stock_qty)   # 仍需满足物理可售下限
```

B2C 服务不得自行重写 ATP 扣减公式，只透传 listing 覆盖参数并消费结果（`platform_report_qty` 与 `off_shelf` 判定）；展示锁/安全缓冲仍只由 `inventory_policy` + 预占生成（§4.2），不与 listing 缓冲混淆。

### 4.2 `inventory_policy` 匹配与缓冲刷新（O1）

1. **策略匹配**：按 §2.3 算法为目标 `(channel, location, item, category)` 合并出最终参数（逐字段回落）。
2. **展示锁计算**：
   - `display_lock = max(display_lock_qty(或空=0), ceil(display_lock_ratio × on_hand))`，若两者均为空则取 `location_fulfillment_profile.default_display_lock_qty`。
3. **安全缓冲计算**（动态优先，取最大）：
   - `safety_buffer = max(safety_buffer_qty(或0), ceil(safety_buffer_ratio × on_hand), ceil(safety_buffer_days × avg_daily_sales_7d))`；
   - `avg_daily_sales_7d` 取近 7 日该门店该物料有效出库（POS + 履约）日均，无历史 = 0；`safety_buffer_days` 为空视为 0。
   - 若无匹配策略且门店档案默认值为 0 → 不建预占（视为 0 缓冲，但保持告警指标可见）。
4. **刷新触发**：①策略创建/修改；②门店档案默认值修改；③库存余额变动超过阈值（事件驱动，60s 合并）；④每日定时（凌晨，处理动态天数）；⑤盘点/调整完成后；⑥离线同步完成后。
   - **策略预占对账（F-O-3，v0.4）**：每日全量 + 增量对账，按合并策略（§2.3 回落链）重算期望 `stock_display/stock_safety` 与现有有效预占对比；差异自动修正（upsert/释放）并记 KPI/告警 `INVENTORY_POLICY_DRIFT`；修正只走库存域预占服务，幂等；策略（配置）与预占（运行期）真源分离，ATP 只读预占。
5. **刷新实现约束**：
   - 按 `reservation_key` upsert：`display:{policy_id}:{location_id}:{item_id}:{uom_id}` / `safety:{policy_id}:{location_id}:{item_id}:{uom_id}`；
   - 预占数量增加/减少均写库存域预占服务（不直接 UPDATE 表）；数量为 0 时释放预占（`status='closed'` 或按既有释放动作）；
   - 幂等：同一 key 重复刷新结果一致；单次刷新批量 ≤ 1000 组，失败重试并记 `task`；
   - 通道约束：`share_policy != 'shared'` 的门店**不生成**全渠道展示锁/缓冲（门店自售不共享，避免误占门店自有可售）。
6. **渠道同步离散度监控**：记录 `atp_report_channel` 变化；当 `atp_report_channel < off_shelf_threshold_qty` 生成渠道下架/停售 `task`（平台适配器执行，B2C 侧）。

### 4.3 路由硬过滤与 5 维打分（O2）

**硬过滤（任一不满足即淘汰）**：
- `location_fulfillment_profile.status='active'`、`share_policy='shared'`、`effective_from ≤ today ≤ effective_to`（空=长期）；
- 能力开关按通道：发货需 `ship_from_store_enabled=true`；自提需 `bopis_enabled=true`；即时配送需 `instant_delivery_enabled=true`；
- `ownership_type` 若为 `franchise/consignment/agency` → 仅当 `share_policy='shared'` 且存在生效 `internal_settlement`（O5 前禁止共享，`G-LFP-2` 已拦截）；
- 经营日历：`location.calendar_id` 当日营业/可作业（非休息日/非盘点封闭时段）；
- 截单与承诺：`now ≤ cutoff_time` 才能当日发货；若订单要求 `need_by`，需 `now + handling_time_minutes + 运输时效 ≤ need_by`；
- 产能：`daily_capacity_qty`（当日已分配履约行数量 + 本单 ≤ 日产能）；`max_open_orders`（在手未完成单数 + 1 ≤ 上限）；已超 → 淘汰；
- 停发/暂停：`status='paused'` → 淘汰；`pause_reason` 不参与自动恢复；
- 停发区域/承运商不可用：若启用 `delivery_restriction`（B2C spec §2.7 所有），按收货地区/承运商过滤；无可用承运商 → 淘汰或转人工 `task`；
- ATP：目标门店该行 `atp_base ≥ 需求`（自提按行校验；发货同）；不允许以 0/负 ATP 选店；
- 距离：超出 `route` 规则 `max_distance_km`（即时配送/同城）淘汰。

**5 维打分（每维归一化到 0–100，加权求和；权重与参数在 `order_processing_rule.action.params`）**：

| 维度 | 计算口径 | 默认权重 |
|---|---|---|
| 时效 time | 基于距离/承运商时效估算的送达时长 + 备货时长，越短越高；可用 `max_delivery_minutes` 归一 | 0.30 |
| 库存深度 stock | `atp_base` 相对需求与安全线的余量（余量率越高越稳，避免选一个刚够的店） | 0.25 |
| 成本 cost | 门店发货估算成本（承运商费率 × 距离/重量 + 打包人耗），越低越高 | 0.20 |
| 产能负载 capacity | `1 − 当日已用/日产能`（无上限=1.0），越空闲越高 | 0.15 |
| 策略 strategy | 门店 `priority` 归一 + 拆合单/赠品/特殊品类偏好（如冷链门店） | 0.10 |

`score = Σ w_i × dim_i`；**tie-break**：分数降序 → 距离升序 → `location_id` 升序（确定性）。`location_fulfillment_profile.priority` 作为 strategy 维度输入，不单独绕过打分。

**结果落点**：`fulfillment_order_line.location_id`、`promised_ship_date`/`promised_delivery_date`、`decision_key`（=`rule:{rule_id}:v{version}:{loc_id}`）、`decided_at`，并写 `rule_hit_log(action_result={selected_location_id, score_breakdown, candidates})`。

**决策归因与 dry-run（v0.7，`R-OMNI-9`）**：
- `rule_hit_log.action_result` 统一追加（复用 JSON，无 DDL）：`candidates[]`（每个候选的 `location_id`、各维得分、`score`、`eligible`、`excluded_reasons[]`）、`excluded_best`（未选中的最高分候选）、`decision_cost_gap`（所选方案与 `excluded_best` 的估算成本差，含币种/成本基数说明）、`policy_reason`（如「成本非最低原因：时效/产能/停发/距离」）。
- `rule_hit_log` 仅追加；历史日志无该字段时读模型按缺失处理，不回填。
- 路由决策服务开放 `dry_run=true`（§6.2）：只读计算并返回候选/分数/排除原因，**不写履约行、不预占、不写 `rule_hit_log`**（或写标记 `dry_run` 的审计需单独开关，默认不写）；仿真不得触发任何副作用。

**寻源时替代品（预留注记，`R-OMNI-8`）**：路由硬过滤无解或库存不足时，允许在候选阶段带出可替代 SKU（来源为既有商品关系/替代品配置，不建表）；由 `route` 在**预占前**决定是否 `substitute_item`，仍走统一 `intake_order→...→dispatch_after_route` 链路并写 `rule_hit_log`。本期不实现，仅保留扩展点，不在 P1/O2 验收范围。

**无可行门店/超产能兜底**（按顺序）：
1. 若订单多行可拆 → `split_by_location` 按行拆分到多个门店（保留 `parent_line_id`/`split_reason`）；
2. 允许回落中心仓/区域仓（规则 `fallback_location_id` 可配）；
3. 仍无解 → `hold_order` + `task`（人工选店/取消），不静默失败；即时零售可回退平台取消/部分退款。

**超时重派（`rule_type='redispatch'`）**：
- 触发：`promised_ship_date` 前未完成交接/未揽收；自提 `pickup_expires_at` 到期；平台催发货。
- 动作：①优先同门店催办 + 升级 `task`；②允许改派其他门店/仓（需 ATP 过滤+重选，写 `change_requests`）；③换承运商；④无法履约则 `cancel_and_refund`（退款走财务）。
- 重派必须记录原/新 `location_id` 血缘与规则命中；不得修改原销售订单行。

**路由规则条件字段白名单（`rule_type='route'`）**：`channel`、`shop_id`、`item_id`、`category_id`、`order_amount`、`line_qty`、`need_by_hours`、`distance_km`、`location_id`、`location_group_id`、`ownership_type`、`is_instant`、`has_gift`、`has_cold_chain`、`pickup_mode`。
动作参数：`weights{time,stock,cost,capacity,strategy}`、`max_distance_km`、`fallback_location_id`、`allow_split`、`candidate_locations[]`（可空=全部）、`sla_ship_hours`。

### 4.4 锁生命周期与离线仲裁（O1/O6）

**生命周期表**：

| 阶段 | 动作 | 预占/锁定对象 | TTL/释放 |
|---|---|---|---|
| 下单提交 | 软锁 | `inventory_reservation(peg_type='soft', demand_object_type='sales_order_line', reservation_key='order:{id}:line:{lid}')` | `valid_to = now + soft_lock_ttl_minutes`；过期释放任务（每分钟扫）→ `status='expired'` + 通知/关单 |
| 支付/审核通过 | 转硬锁 | 释放软锁 + 建硬锁（`peg_type='hard'`, `demand_object_type='fulfillment_line'`, `reservation_key='fol:{id}'`） | 同一事务；幂等键 `order:{id}:line:{lid}:hard` |
| 发货/核销 | 消耗 | `qty_fulfilled` 递增（按发货/核销数量） | 履约行取消/部分取消 → 释放未消耗部分 |
| 取消/超时/拒单 | 释放 | `status='released'/'expired'` | 释放配额台账（追加负流水） |
| 退货回补 | 重新入账 | 库存域入库 + 重算预占 | 受 `inventory_policy` 刷新（展示锁/缓冲） |
| 盘点/冻结 | 物理锁 | `inventory_lock` | 审批/盘点完成后释放 |
| 离线差异 | 差异锁 | `inventory_lock`（来源 `source_doc_type='offline_conflict'`） | 差异处理完成后释放 |

**离线仲裁规则（`offline_priority=true`）**：
1. 排序键：`occurred_at`（设备时间需与服务器时间偏差校验；偏差 > 5 分钟标记异常但保留原始时间戳参与仲裁）；
2. 物理成交（离线 POS `is_offline=1`）**优先于线上软锁**：若软锁尚未转硬锁且可释放 → 自动释放该软锁，订单进入重派/取消流程，写 `rule_hit_log`；
3. 冲突对象是线上**硬锁**（已支付待发/待提）时：不自动覆盖；离线成交照常完成并上传，同时生成 `inventory_lock`（待查）+ `task`（冲突处理）+ 盘点校准；库存允许账面负数的口径由库存域决定，但 ATP 永不为负（`max(0, ...)`）；
4. 所有离线冲突事件进入 KPI「离线冲突数/超卖风险数」，必须闭环（处理人 + 结论）；
5. 幂等：离线交易以 `(tenant_id, store_id, device_id, local_seq)` 去重；重复上传返回已处理结果。

### 4.5 售后策略（`rule_type='after_sale'`，O3）

**条件字段白名单**：`channel`、`shop_id`、`order_source`、`days_since_delivered`、`days_since_order`、`category_id`、`item_id`、`item_tag`（如 `fresh/customized/non_returnable`）、`is_opened`、`is_quality_issue`、`order_fulfillment_type`（ship/pickup）、`member_tier_rank`、`buyer_tier`（客户/会员分级快照，`R-OMNI-7`）、`store_location_id`、`after_sale_type`（`refund_only/return_refund/exchange`）、`platform_arbitration_status`、`return_rate`（买家历史退货率 0–1 只读快照）、`return_count_90d`、`warranty_status`（`active/expired/none`）、`disposition_suggested`（验货建议处置，见 §4.5.1）。

**动作与参数**（可多条动作在同一 `action.params.actions[]` 中按序执行，或命中多条规则按优先级合并）：

| 动作 | 参数 | 说明 |
|---|---|---|
| `allow_return` | `window_days`、`require_inspection`（bool）、`allow_opened`（bool） | 允许退货/退款；窗口默认按渠道（平台单以平台规则与较严者为准） |
| `deny_return` | `reason_code` | 拒绝并返回明确码；写 `cases` 结论 |
| `route_return_location` | `scope ∈ {bopis, platform_return, warehouse}`、`fallback ∈ {platform_return, warehouse}`、`return_to_location_id` | BORIS 优先：门店可退且策略允许 → 门店；否则回落 |
| `refund_mode` | `mode ∈ {original, offline, manual}`、`tender_hint ∈ {cash, card_original, platform_original, store_credit}` | 退款路径；`original`=线上原支付渠道/平台退；`offline`=门店收银原路/现金；`manual`=人工审批退款 |
| `allow_exchange` | `exchange_mode ∈ {advance, after_receipt}`、`allow_diff_price`（bool） | 换货=退货+替换单（G7）；差价走 credit/debit memo |
| `require_platform_sync` | `sla_hours` | 平台单需回传/仲裁，超时生成升级 task |

**默认规则（迁移种子，可覆盖）**：
- `BORIS_POLICY_DEFAULT`（`channel='ecommerce'`，priority 100）：`allow_return(window_days=7, require_inspection=true)` + `route_return_location(scope='bopis', fallback='platform_return')` + `refund_mode(mode='original')` + `allow_exchange(exchange_mode='after_receipt')`，`stop_on_match=true`。
- `POS_RETURN_POLICY_DEFAULT`（`channel='retail'`）：沿用 `retail_returns` 既有规则，不在全渠道重定义（仅当涉及跨渠道换货时走 G7）。
- 兜底 `AFTER_SALE_FALLBACK`：`deny_return(reason_code='NO_POLICY')`（fail-closed），避免未配置即放行。

**执行纪律**：策略只决定「能不能退、退到哪、怎么退、要不要验货」；执行永远落既有退货/换货单、库存域、财务退款（D-O6/D-O7）；平台时效/仲裁进 `cases`/`task`；不伪造或改写平台原单状态。

#### 4.5.1 退货精细化动作与处置映射（v0.7，`R-OMNI-7`）

> 来源：Kibo 分段退货规则/退货窗口与数量上限/disposition/逐行退款/replace-and-refund/warranty；Manhattan 首扫即退与错退少退损坏 chargeback。全部复用 `rule_type='after_sale'` 与既有退货执行链，**不新增表**。

| 动作 | 参数 | 约束/守卫 | 委托执行 |
|---|---|---|---|
| `apply_return_fee` | `fee_type ∈ {restocking, return_shipping, manual}`、`amount` 或 `rate`、`cap_amount`、`waive_on ∈ {quality_issue, warranty, tier}` | 金额只能落退货单费用行/结算调整（财务域）；不得直接扣减退款事实之外的钱；须写 `rule_hit_log.action_result` 可解释 | `sales_orders(return)` 费用/退款协同（财务域） |
| `chargeback_deduction` | `reason ∈ {wrong_item, short_qty, damaged, late_return}`、`amount_rule`、`require_evidence`（bool） | 仅对已验收差异（验货结果）生效；必须带证据引用（`cases`/附件）；超阈值进 `approval`；**拒绝无证据自动扣款** | 财务域应收/扣款输入（O5），本 spec 不建扣款流水 |
| `early_refund_on_first_scan` | `max_amount`、`max_rate`、`require_risk_pass`（bool）、`sla_hours` | 承运商首扫事件触发；必须同时满足：金额/比例阈值内、风控规则通过（`return_rate`/黑名单/历史异常）、`approval` 阈值外转人工；未通过则退回「收货后退款」；全程写 `rule_hit_log` + 审计 | 财务 L1 退款请求（原路/平台退款）；承运商扫描事件来自 `task_runs`/集成投递 |
| `assign_disposition` | `disposition ∈ {restock, refurbish, quarantine, scrap, return_to_vendor}`、`target_location_id`（可选） | 仅决定**处置意图**，不直接写库存；实际过账必须调用 `InventoryPostingService`（过账类型映射：`restock→可用入库`、`refurbish/quarantine→隔离/待检`、`scrap→报废`、`return_to_vendor→退供`）；落 `cases` 处理结果 | `InventoryPostingService` + `retail_return_posting`（既有） |

- **资格窗口与数量上限**：用既有条件字段 `days_since_delivered`、`buyer_tier`、`item_tag`、`return_rate`、`return_count_90d`、`warranty_status` 组合表达（按客户/分段/产品差异化），不引入新字段表；窗口以渠道/平台更严者为准（平台单优先平台口径）。
- **warranty**：`warranty_status='active'` 时可由规则放开窗口/免除退货费/转 `assign_disposition(return_to_vendor)`；无账户级配置则按普通售后规则。
- **replace-and-refund / 换货同单**：沿用 `allow_exchange` + `exchange_mode`（§2.4/§4.5），同一次 `cases` 内完成退货与替换单关联（G7），不新增第三类单据。
- **fail-closed**：未配置/字段缺失时不自动放行 `early_refund_on_first_scan` 与 `chargeback_deduction`；`deny_return` 必须有 `reason_code`。

#### 4.5.2 客服执行动作与补偿治理（v0.7，`R-OMNI-10`）

> 来源：Radial 客服动作矩阵、Kibo 账户级 warranty 规则、Manhattan ActiveAgents 补发/延迟退款。复用 `cases`/`service_request`/`task`/`approval` 与 `omni_order_view`，**不新增表**。

| 客服动作 | 入口/委托 | 约束/审批 | 审计 |
|---|---|---|---|
| 代理下单（agent order） | 调用统一入口 `intake_order`，`source='agent'`、`operator_id` 必填 | 必须走与自助单相同的 `validate→review→...` 链路；禁止跳过 `validate`；代客价格只读价表，不改价 | `audit_logs` + `sales_orders.created_by` / `rule_hit_log` |
| 免费补发 / 补偿（appeasement / zero-cost reship） | 委托既有 reship 流程（B2C §3.5）/ 退款与信用入口 | 补偿上限（金额/次数/周期）放策略配置（复用审批阈值参数，JSON，不建表）；超上限必须 `approval`；黑名单/高退款率买家强制审批 | `cases` 处理记录 + `approval` + `audit_logs` |
| warranty 受理 | `rule_type='after_sale'`（`warranty_status`）+ `cases` | 账户级规则（如客户分段）由条件字段表达；不得绕过验货/风控 | `rule_hit_log` + `cases` |
| 跨渠道 case 360 | 读模型 `omni_order_view`（C-E-7 已并入口）聚合 `cases`/售后/履约/退款 | **只读**；动作必须回到对应领域服务 | 查敏感字段走 PII reveal 审计 |

**禁止**：客服不得直接改库存、改财务数据、改历史订单行金额；所有状态变化必须由领域服务执行并留痕。

### 4.6 规则 DSL（`condition` / `action` 统一契约）

**condition（JSON，仅声明式，禁止脚本）**：

```json
{
  "all": [
    {"field": "channel", "op": "eq", "value": "ecommerce"},
    {"field": "days_since_delivered", "op": "lte", "value": 7},
    {"field": "item_tag", "op": "not_in", "value": ["fresh", "customized"]}
  ],
  "any": [
    {"field": "category_id", "op": "in", "value": [101, 102]}
  ]
}
```

- 顶层允许键：`all` / `any` / `not`（可组合嵌套，最大深度 4，叶子总数 ≤ 50）；空 `{}` = 恒真（兜底规则）。
- 叶子：`{field, op, value}`；`op ∈ {eq, ne, in, not_in, gt, gte, lt, lte, between, contains, prefix}`；`between` 的 `value` 为 `[min,max]`；`contains` 仅对数组/字符串字段。
- `field` 必须在对应 `rule_type` 白名单内（§4.3 / §4.5 / §4.7 / §4.2）；未声明字段校验失败 `RULE_FIELD_NOT_ALLOWED`。
- 求值语义：缺失字段视为 `null`；`null` 参与比较除 `eq(null)`/`ne` 外均返回 false（fail-closed，不抛异常）。

**action（JSON）**：`{"type": "<动作>", "params": { ... }}`；多动作格式 `{"type":"batch","params":{"actions":[{...}, {...}]}}`（仅 `after_sale` 允许）。

**匹配与执行语义**：
1. 取 `is_enabled=true` 且 `valid_from ≤ now ≤ valid_to` 且 `rule_type/channel/shop_id` 匹配的规则，按 `priority ASC, id ASC` 排序；
2. 逐条求值 `condition`；命中则记录 `rule_hit_log(is_matched=1, outcome='applied')` 并执行动作；`stop_on_match=true` 则停止；否则继续（后命中规则可覆盖/追加，具体由动作执行器定义）；
3. 全部不命中 → 若存在兜底规则按兜底，否则记 `rule_hit_log(is_matched=0, outcome='blocked')` 并返回 `RULE_NO_MATCH`（fail-closed 的业务入口由各服务定义默认行为，见 §4.3/§4.5）；
4. 规则求值本身**只读**；动作副作用由各领域服务在同一事务/编排中执行，失败回滚且仍落 `rule_hit_log`（`outcome='blocked'` + `action_result.error`）；
5. 命中日志 `trace_key` 唯一，重放同一业务动作不重复写（幂等）。

#### 4.6.1 `validate` 规则契约（预占前资格校验，v0.7，`R-OMNI-1`）

> 来源：Manhattan 预占前校验（缺 PO/异常数量/账户限制/支付问题）、EPG 履约前校验、Acumatica 信用挂起/自动解锁/override、Kibo B2B 信用/付款条款/purchase limit、Shopify B2B 账期/信用/PO/审批角色。

**执行时机（统一链路，唯一入口）**：`intake_order` 落单 → **`validate`（本规则）** → `review` → 预占硬锁 → `split_merge`/`gift`/`route` → `dispatch_after_route` → 履约。`validate` 结论为 `hold_for_validation` / `reject_order` / `require_approval` 时**不得进入预占与路由**；`allow_order`（或未命中且无阻断规则）才继续。B2C 平台单同样经过本阶段（规则集可按 `channel='ecommerce'` 配置，默认无阻断规则）。

**只读快照字段白名单**（均由领域服务提供只读快照；规则引擎**不重算**信用/合同，缺失一律视为 `null`）：

| 字段 | 来源（只读委托） | 说明 |
|---|---|---|
| `channel` / `shop_id` / `order_source` | 订单上下文 | 渠道与店铺 |
| `customer_tier` / `customer_status` | `customer_accounts` | B2B 客户分级与账户状态（B2C 无账户时为空） |
| `credit_status` / `credit_available` / `credit_hold` | `customer_accounts` + 财务信用服务 | 仅只读判定；额度占用/释放由财务域执行 |
| `payment_terms` | `customer_accounts` | 如 `net30`/`prepaid` |
| `po_required` / `po_present` | 订单/客户配置 | B2B PO 必填校验 |
| `contract_price_status` | 合同/价格服务（若接入） | `ok/expired/missing`；未接入时恒为 `null` |
| `qty_rule_violation` | 商品/客户数量规则服务 | `none/moq/below_min/multiple_of/above_max/over_credit_limit` |
| `order_amount` / `line_qty` / `payment_status` / `risk_level` / `item_tag` | 订单上下文（与 review 共享） | 兼容 B2C 风控与金额校验 |

**动作与参数**：

| 动作 | 参数 | 结果落点 | 约束 |
|---|---|---|---|
| `allow_order` | — | `rule_hit_log` | 放行；不写订单事实 |
| `hold_for_validation` | `reason_code`、`hold_reason`、`sla_hours`（可选）、`required_evidence[]`（如 `po_number`/`credit_override`/`payment_proof`） | `holds`（`hold_type='validation'`）+ `task` | 必填 `reason_code`；同一订单重复触发按幂等键去重；补齐证据后由领域服务解除 hold 再回到 `validate` 重跑 |
| `reject_order` | `reason_code`、`message` | 委托领域服务（订单取消/关闭），`rule_hit_log` | 规则引擎不直接写订单状态；必须记录 `action_result` |
| `require_approval` | `approval_type`（如 `credit_override`/`po_exception`）、`approvers_role`、`sla_hours` | `approval` + `task` | 审批通过前保持 `hold`；超阈值自动升级 |

**fail-closed 与默认**：若租户未配置任何 `validate` 规则，视为「不校验直接放行」（保持既有 B2C 行为，写 `rule_hit_log(is_matched=0, outcome='skipped', rule_id=0, rule_version=0)`，`rule_id=0/rule_version=0` 复用 `uidx_rule_hit_trace(tenant_id, trace_key, rule_id, rule_version)` 保证重放幂等）；一旦存在匹配 `validate` 规则但求值缺字段/异常，返回 `RULE_FIELD_MISSING` 并按 `default_action`（缺省 `hold_for_validation`）处理，不静默放行。`validate` 动作只产生 `holds`/`task`/`approval`/日志，**不得直接改订单金额、库存、财务数据**。

**契约测试**：`rule_type='validate'` 的字段白名单枚举校验、动作白名单、委托调用断言（`holds`/`approval`/领域服务）、缺失字段 fail-closed、`validate` 阻断时不产生预占/路由、`rule_hit_log` 幂等。

### 4.7 会员 OneID / 积分等级规则（O4）

**身份规范化**：
- 手机号：去除空白/横线/括号；无国家码默认 `+86`；长度/格式校验失败拒绝（`MEMBER_PHONE_INVALID`）；哈希 = SHA-256(规范化串 + 租户盐)；掩码保留前 3 后 4。
- `unionid`/`openid`：去空白，按 `channel` 区分；哈希 = SHA-256(值 + 租户盐)；掩码前 4 后 4。
- `member_card`：卡号规范化（去空格、大写）；`platform_member`：平台会员号 + `shop_id` 组合唯一。
- **归并匹配顺序**（同一新触点）：`phone`(channel=global) → `unionid` → `openid+shop_id` → `platform_member+shop_id` / `member_card`；命中第一个唯一 active 会员即绑定；命中多个不同会员或已被他人绑定 → 进入合并审核（不自动合并，需 `member_account:update` 权限 + `member_merge_log`）。
- **合并优先级**：`member_no` 取保留账户；余额/成长=双方相加；等级取 `rank` 高者；`primary_phone` 取验证更晚/更可信者并审计；consent 对营销类按**取严**（任一方未授权则该类型不自动授权，需重新确认），`privacy_policy/membership_terms` 取最新版本。
- **不可合并场景**：目标/来源任一非 `active`；跨租户；合并会成环；一方存在未结清储值（O6 前不存在储值）；风控冻结。

**积分/成长规则（`rule_type='member_earn'`）**：
- 条件字段白名单：`channel`、`shop_id`、`order_source`、`member_tier_rank`、`category_id`、`item_tag`、`paid_amount`、`is_offline`。
- 动作 `earn_points(params:{rate, growth_rate, basis ∈ {paid_amount, net_amount}, event ∈ {order_completed, pos_posted}, exclude_shipping:bool})`：
  - `points = floor(basis × rate)`（`exclude_shipping=true` 时扣除运费后再算）；`growth = floor(basis × growth_rate)`；
  - 事件：线上单在履约完成/签收确认后计（`order_completed`）；POS 成交在过账成功后计（`pos_posted`）；退款/退货按原流水 `reverse` 反向扣回（不足则扣至 0 并记 adjust 说明）+ `task`；
  - 幂等键：线上 `sales_order:{id}:earn`（退货 `sales_return:{id}:reverse`）；POS `retail_transaction:{id}:earn`。
- 等级升级：账本写入后异步重算 `growth_total` → 取 `min_growth ≤ growth_total` 的最高 `rank` 等级 → 更新 `member_account.tier_id`（写审计）；`downgrade_enabled=true` 时才执行到期降级（检查 `tier_valid_until`）。
- 平台能力门禁：任何平台侧身份绑定/积分同步/等级同步前查 `member_channel_capability`；结果 `unsupported` → 拒绝并返回说明（不静默丢弃）；`limited` → 按 `limitation_note` 降级（仅内部记账、不承诺同步）。

### 4.8 价格/促销一致性（复用，不建表）

- **同一取价引擎**：`rate_table/rate_record/pricing_determination` 增加渠道因子与会员等级因子（因子配置复用既有取价流程，不新建价格表）；门店价沿用零售 R3 口径。
- **渠道差异价**：允许按渠道配置不同价表（平台价 ≠ 门店价），但**同一渠道内同商品同会员等级唯一**；价差展示与合规提示由前端/平台承载。
- **平台外部优惠**：平台活动（满减/券/达人券）计入 `channel_order_ext`/平台售后镜像的外部优惠金额字段，**不写回**内部价格/促销表；对账时作为平台费用/补贴项（O5）。
- **会员价**：通过等级因子/会员 scope 在取价时生效；门店 POS 取价需带上 `member_ref` 才能命中（R3 取价链路扩展点）。
- 促销排他/叠加：沿用 `promotions/promotion_rules/promotion_scopes` 既有规则；渠道 scope 枚举按 domain-rule 补齐（`all/pos/online_pickup/marketplace` → 按需新增 `ecommerce`），变更走枚举三处一致（seed + YAML + CHECK/无CHECK 口径）。

### 4.9 盘点校准（O1）

- 盘点（`inventory_count`）+ 差异审批（`approval`）→ 库存调整（`inventory_adjustment`）→ 触发 §4.2 策略预占刷新 → 若因此导致已承诺软锁不足：按优先级保留硬锁，释放/重派软锁，生成 `task` 告警（`INVENTORY_CALIBRATION_SHORTAGE`）。
- 盘点结果不影响零售日结（日结仍只算钱箱/交易）；校准记录进 KPI「库存准确率」。

### 4.10 承诺重算、门店短拣/替代与部分履约（O2 补充）

1. **承诺（Promise）与重算**：路由落 `promised_ship_date`/`promised_delivery_date`；当 ATP 变化（预占/锁/盘点/短拣）、门店停发/暂停、产能超限、承运商不可用/停发（`delivery_restriction`）或平台承诺变更时，重算受影响未发货履约行的承诺时间（`task_kind='promise_recalc'`，记原/新承诺与原因）；重算不修改已发货行；新承诺仍由 ATP + 产能 + 截单硬过滤校验，不满足则进入重派/拆单/取消流程。
2. **门店短拣/缺货上报**：门店备货时发现实际不可拣（破损/账实不符/被占用）→ 在任务上提交短拣（数量/原因/证据最小化），生成 `task_kind='store_short_pick'` 并触发 `redispatch` 规则动作：
   - `substitute_item`：经规则/人工确认可替代品（同 SKU 替代/等价品，需顾客/平台同意，差价按原单/规则处理；不私改销售订单数量，走换货/替换行）；
   - `re_allocate`：剩余未拣数量重选门店/仓（拆单，保留 `parent_line_id`/`split_reason`，仍受 ATP/产能/停发过滤）；
   - `cancel_and_refund`：无法履约部分按规则部分取消/退款（财务请求，幂等键 `order:{id}:line:{lid}:cancel`）；平台单需按平台规则回传。
   - 短拣不得静默关闭任务或伪造拣货完成；短拣率进入 KPI（备货准确率/短拣率）。
3. **部分发货/部分履约**：按行/按包裹部分履约（一单多包、部分提货、部分签收）复用 `fulfillment_order_lines`/`handling_units`/`shipments` 与 `sales_orders` 状态投影；未履约部分按规则保留 backorder（有承诺/窗口）或取消退款；部分履约不得重复预占（预占核销按实际履约数量）。
4. **替代/短拣审批**：高价值或平台限制替代/部分取消时走 `approval`；全部动作写 `rule_hit_log` 与审计。

---

## 5. 权限、PII、审计与数据范围

### 5.1 新增权限码（命名遵循 `<object>:<action>`；`member_account` 揭示码 `member_account:sensitive_read`）

| 对象 | 权限码 | 说明 |
|---|---|---|
| `location_fulfillment_profile` | `location_fulfillment_profile:read/create/update/delete` + 动作权限 `location_fulfillment_profile:pause/resume/disable/enable` | 删除受限（restrict，被引用时不可删）；`share_policy` 改 `shared` 建议仅管理员/运营 |
| `inventory_policy` | `inventory_policy:read/create/update/delete` | 策略变更需审计；`b2b` 渠道策略不开放门店配置 |
| `order_processing_rule` / `rule_hit_log` | `order_processing_rule:read/create/update/delete`；`rule_hit_log:read`（只读，无 delete/update） | 规则变更走审批可选（`approval`），至少审计 |
| `member_account` | `member_account:read/create/update/delete`（注销=update status=closed；物理删除不提供）+ `member_account:view_pii`/`member_account:sensitive_read`（揭示手机号） | 合并/拆分 `update` |
| `member_identity` | `member_identity:read/create/update`（解绑/换绑） | 不提供物理删除 |
| `member_tier` | `member_tier:read/create/update/delete` | 配置管理 |
| `member_growth_ledger` | `member_growth_ledger:read`（查询）；调整需 `member_growth_ledger:adjust`（高风险，需审批+审计） | 业务写入走服务，不暴露通用 create/update/delete |
| `member_consent` | `member_consent:read/create/update` | 撤回=update |
| `member_merge_log` | `member_merge_log:read` | 只读 |

### 5.2 角色 × 数据范围矩阵（建议默认，按租户可配）

| 角色 | 门店档案/策略 | 门店履约任务 | 查询订单/会员 | 售后/退款 | 数据范围 |
|---|---|---|---|---|---|
| 运营/全渠道管理员 | 读写 | 配置 | 跨店只读 | 规则配置 | 全租户 |
| 店长 (`store_manager`) | 只读本店（可申请暂停） | 本店全部任务/核销/验货 | 本店履约单 + 本店会员（脱敏） | 本店 BORIS 验货/受理 | 仅本店（`location_id`） |
| 店员 (`store_clerk`) | 不可见 | 本店指派给自己的任务 + 核销 | 仅任务关联订单最小字段（脱敏） | 不可退款 | 本店/本人 |
| 客服 (`cs_agent`) | 只读 | 只读 | 跨渠道查单（需 `sales_order:read` + 跨店权限）+ 会员脱敏 | 受理/推进 `cases`（退款需审批） | 按队列/授权跨店，每次跨店查单审计 |
| 财务 (`finance`) | 只读（结算参数） | 只读 | 只读 | 退款执行/对账（O5） | 全租户财务口径，不含会员 PII 明文 |

- **跨店查单**：默认拒绝；具备显式权限（如 `omni_order:cross_store_read`）才可查，每次写入 `audit_logs(action='cross_store_query', target_order_id, reason)`；地址/手机号仅在揭示权限下解密并单独审计。
- **加盟/寄售门店**：数据范围默认只看本店 POS 与自有任务；不可看其他门店/线上客户 PII。
- **客服操作能力矩阵（非只读工作台）**：客服在数据范围与权限内可执行（全部写审计，含前后值/原因/会话/工单号）：
  - 查单/查会员（脱敏）/查物流/查退款进度（跨店查单审计）；
  - 改地址/改约（限未发货/未备货完成阶段，遵循 OMS 改址三阶段门禁；门店自提改时段需 `delivery_slot` 容量校验）；
  - 取消订单（未发货可直接取消并释放预占；已发货走拦截/退货）；部分取消/仅退款/补发/换货发起（转 `cases`/售后流程）；
  - 退款/赔偿/优惠补偿需按金额阈值走 `approval`（阈值配置在规则/审批流，不写死代码）；超阈值无审批不得执行；
  - 平台售后同步单的举证材料补充（引用 `channel_after_sale` 协议，不绕过平台时限）；
  - 禁止：直接改价格/改库存数量/改已过账财务数据/删除审计；任何越权尝试记审计告警。
- **客服扩展动作（v0.7，`R-OMNI-10`，细化见 §4.5.2）**：
  - 代理下单：经统一 `intake_order` 入口（`source='agent'`、操作者必填），不得跳过 `validate`/`review`；
  - 补偿/免费补发预算上限：按金额/次数/周期配置在审批阈值参数（JSON），超限必须 `approval`，高退款率/黑名单买家强制审批；
  - warranty 受理：走 `rule_type='after_sale'` + `warranty_status` 条件（账户级规则由条件字段表达）；
  - 跨渠道 case 360：只读聚合 `omni_order_view`（含 `cases`/售后/履约/退款），操作仍需回到领域服务执行。

### 5.3 PII 与同意

| 字段 | 掩码/权限 | 说明 |
|---|---|---|
| `member_account.primary_phone` | `mask: last4`；`reveal_permission: member_account:sensitive_read`；`revealable: true` | 揭示需权限 + 用途码 + 原因，写 `access_audit_logs`（沿用 PII spec 的 reveal 接口） |
| `member_identity.identity_value_mask` | 只存掩码；不提供明文恢复接口 | 哈希不可逆 |
| `fulfillment_pickup.authorized_pickup_name/phone` | 沿用 PII spec：永久脱敏 `revealable: false` | 核销时以掩码 + 订单关联核对 |
| `sales_order.contact_name_text/contact_phone_text`、`ship_to_address_text` | 沿用 `order_contact:sensitive_read` | 门店发货/退货面单按需揭示并审计 |
| 平台 openid/unionid、地址密文 | 只存哈希/引用，不明文落日志 | B2C 平台适配器约束 |
| 同意门禁 | `member_consent` 检查 | 无 `marketing_*` 授权不得触达；`platform_data_sharing` 撤回即停平台同步 |

### 5.4 审计事件（写 `audit_logs`，不可关闭）

1. 门店档案：`share_policy` 变更、暂停/恢复/停用、产能变更；
2. 库存策略/规则：任何创建/修改/删除（含前后快照与 `rule_key/version`）；规则命中本身在 `rule_hit_log`；
3. 售后：受理/拒绝/验货结论/跨渠道退款（`refund_mode`/`refund_channel`）/仲裁结论/超时升级；
4. 会员：合并/拆分/解绑/注销、手机号揭示、`member_growth_ledger:adjust`、同意撤回；
5. 门店/客服：跨店查单、PII 揭示、门店任务越权尝试（失败也记）；
6. 离线冲突处理结论、盘点差异审批。

---

## 6. API / 服务契约与领域事件

> 所有业务端点遵循平台统一响应/错误/鉴权约定；写操作需 `Idempotency-Key` 头（或体字段 `idempotency_key`），重复请求返回首个结果；列表端点遵守数据范围过滤。以下为**契约要点**，路由路径以 OpenAPI 落地为准（新增端点需同步 OpenAPI 草稿与漂移测试）。

### 6.1 ATP 查询服务（O1）

`POST /api/omni/atp/query`（权限：`inventory_balance:read` 或 `inventory_policy:read`；门店角色仅本店）

请求：

```json
{
  "channel": "ecommerce",
  "realtime": true,
  "lines": [
    {"location_id": 12, "item_id": 341, "uom_id": 1, "qty": 1}
  ]
}
```

响应（每行）：

```json
{
  "location_id": 12,
  "item_id": 341,
  "uom_id": 1,
  "on_hand": 15,
  "reserved_active": 4,
  "reserved_breakdown": {"stock_display": 2, "stock_safety": 1, "soft": 1, "hard": 0},
  "locked_active": 0,
  "atp_base": 11,
  "sellable_ratio": 0.5,
  "atp_sellable": 5,
  "quota": {"rule_id": 7, "cap_qty": 10, "used_qty": 3, "remaining": 7},
  "sync_buffer_qty": 1,
  "atp_channel": 5,
  "atp_report_channel": 4,
  "eligible": true,
  "reason": null,
  "policy_ids": [3, 5],
  "as_of": "2026-12-15T10:00:00+08:00",
  "atp_version": "loc12:item341:1734...",
  "horizon_slices": []
}
```

- `horizon_slices`（v0.7 预留，`R-OMNI-2`）：默认空数组，仅表示「未启用时间分段供应」；后续启用时元素为 `{date, qty_available, source}`，由只读供应投影聚合（不改变本节 ATP 公式与锁语义）。本期不实现、不参与路由硬过滤。
- `reason` 枚举：`NO_BALANCE` / `BELOW_DISPLAY_LOCK` / `BELOW_SAFETY_BUFFER` / `LOCKED` / `QUOTA_EXHAUSTED` / `LOCATION_NOT_SHARED` / `LOCATION_INACTIVE` / `CAPABILITY_DISABLED`。
- 批量上限 200 行；`realtime=true` 跳过缓存且在下单事务内复核；查询不产生锁定。
- 配套：`POST /api/omni/atp/locks/confirm`（下单/支付回调内部服务调用）、`POST /api/omni/atp/refresh`（策略刷新任务内部接口，带 scope 与幂等键）。
- 服务：`omni_atp_service.query(...)` 单点实现（禁止在路由/售后/平台适配器内重复写公式）。

**取货门店查询与时段预约 API（O2，补充）**：

- `POST /api/omni/pickup/stores/query`（权限：`sales_order:read` 或自助场景公开只读带签名/限流）：入参 `{lat,lng | address/region_code, item_lines[], need_by?, pickup_mode}`；返回附近可提门店列表（距离、`pickup_atp`、能力开关、可选取货时段与剩余容量、停用状态）；**只读**，不占库存/不建预占；门店筛选复用 `location_fulfillment_profile`（`bopis_enabled/curbside_enabled/status/share_policy/ownership_type`）。
- `POST /api/omni/pickup/slots/reserve` / `POST /api/omni/pickup/slots/release`（内部/下单链路）：基于 `delivery_slot`（`capacity/reserved_qty/cutoff_at`）原子占用/释放时段；幂等键 `order:{id}:slot:{slot_id}`；容量满返回 `PICKUP_SLOT_FULL`；超时未支付/取消自动释放。
- `POST /api/omni/pickup/curbside/checkin`（顾客/店员，权限 `fulfillment_pickup:confirm` 或授权链接）：到达签到 → 生成/更新 `task_kind='curbside_checkin'` → 店员送达核销；仅记录最小必要信息（车位/车辆标识按 PII 口径短时保留）。

### 6.2 路由决策服务（O2）

- 内部服务：`omni_routing_service.decide(sales_order_id, options={preview, dry_run, force_location_id})` → 返回 `{plan: [{line_id, location_id, promised_ship_date, promised_delivery_date, score_breakdown, rule_id, rule_version, policy_reason}], split: bool, fallback: bool, hit_log_trace_key, candidates[], excluded_best, decision_cost_gap}`。
- 预览端点：`POST /api/omni/routing/preview`（权限 `order_processing_rule:read`；运营/客服用于解释"为什么选这家店"）；预览不落履约行、不写 `rule_hit_log`（`dry_run=true`）。
- **决策归因（v0.7，`R-OMNI-9`）**：`candidates[]` 返回每个候选的 `location_id`、各维得分、`score`、`eligible`、`excluded_reasons[]`；`excluded_best` 为未选中的最高分候选；`decision_cost_gap` 为所选与 `excluded_best` 的估算成本差（`{amount, currency, basis}`）。非预览执行时上述字段写入 `rule_hit_log.action_result`（只追加 JSON，无 DDL）；预览/dry-run 绝不写履约行、不预占、不写 `rule_hit_log`。
- 执行入口由 OMS 编排调用（建履约行前）：服务落 `location_id`/`decision_key`/`decided_at`/承诺日期，写 `rule_hit_log`；结果不修改 `sales_order_lines`。
- 超时重派：`POST /api/omni/fulfillment/redispatch`（内部/运营，权限 `order_processing_rule:update` 或任务执行权限）→ 生成 `change_requests` + 改派任务。

### 6.3 门店工作台读模型（O2）

- `GET /api/omni/store/workspace`（权限：`task:read` + 本店数据范围）：聚合本店待办任务（发货拣货/打包/交接、自提备货/核销、退货验货、校准/冲突）、待自提提货单、异常告警、当前产能负载（`store_capacity_view`：`daily_capacity_qty / today_assigned_qty / open_order_qty / max_open_orders / remaining_capacity / load_ratio`）。
- 任务执行复用既有 `task` 动作端点（完成/转派/升级），本 spec 只约定 `task_kind` 种子：`store_pick`、`store_pack`、`store_handover`、`pickup_verify`、`return_inspect`、`replenish`、`atp_calibrate`、`offline_conflict`、`channel_off_shelf`、`store_short_pick`、`promise_recalc`、`curbside_checkin`、`pickup_slot_release`。
- 自提核销复用 `fulfillment_pickup` 既有动作（`ready`/`confirm`/`expire`/`cancel`），核销请求必须带 `idempotency_key`；部分提货写 `fulfillment_pickup_lines.qty_picked`。
- 门店读模型**只读**：跨表组装 `fulfillment_order_lines` + `task` + `fulfillment_pickup` + 告警，不写任何事实表。

### 6.4 全渠道售后入口（O3）

- `POST /api/omni/after-sales`（权限：`case:create` + 订单读权限）：创建 `cases(case_type='omni_after_sale')` 并执行 `after_sale` 策略预判（返回可退/可换/路径/退款方式/需验货，不直接建退货单，除策略允许自动同意且参数 `auto_create=true`）。
- `GET /api/omni/after-sales/{case_id}`：请求详情、命中规则/版本、退货/换货单引用、验货结论、退款进度（引用财务退款单）、平台时效倒计时。
- `POST /api/omni/after-sales/{case_id}/inspect`（门店验货，权限 `case:update` + 本店数据范围）：记录数量/残次/可售/待检，生成/驱动 `return_inspect` task 完成，触发库存处置。
- `POST /api/omni/after-sales/{case_id}/approve` / `reject`（权限 + 金额阈值审批走 `approval`）：生成执行单（§3.4 C5）；`reject` 必填 `reason_code`。
- `POST /api/omni/after-sales/{case_id}/request-refund`：生成财务退款请求（幂等键 `case_id:refund_seq`，实际执行归 L1）；`refund_mode` 与 `refund_channel` 必填并留痕。
- 平台售后同步由 B2C 适配器写 `channel_after_sale` 并映射到本入口（`external_ref`），全渠道不重复实现平台接口。

### 6.5 会员服务（O4）

| 端点 | 权限 | 说明 |
|---|---|---|
| `POST /api/member/accounts` | `member_account:create` | 注册（`party` 同步创建 `person`；首个身份=手机号）；返回 `member_no` |
| `POST /api/member/identities/bind` | `member_identity:create` | 绑定渠道身份；先过能力矩阵与冲突检查；返回绑定结果/合并待办 |
| `POST /api/member/accounts/{id}/merge` | `member_account:update`（+ 审批建议） | 合并（写 `member_merge_log` + 迁移）；幂等键 `merge:{source_id}:{target_id}` |
| `POST /api/member/accounts/{id}/unmerge` | `member_account:update` | 拆分（按快照）；写 log + 审计 |
| `POST /api/member/accounts/{id}/unbind-identity` | `member_identity:update` | 解绑身份（需原因） |
| `POST /api/member/consents` | `member_consent:create/update` | 授权/撤回（`consent_type/channel/policy_version/evidence_ref`） |
| `POST /api/member/ledger/entries`（内部/审批） | `member_growth_ledger:adjust`（人工调整）；业务记账由服务内部调用 | 追加流水（按 `biz_key` 幂等）；返回余额/等级变化 |
| `GET /api/member/accounts/{id}` | `member_account:read`（手机号默认掩码） | 含等级、余额（由账本汇总）、身份数量、授权状态 |
| `POST /api/member/pii/reveal` | 复用 `person/pii/reveal` 接口 + `member_account:sensitive_read` | 揭示手机号需用途码 + 原因 + 审计（沿用 PII spec 接口） |

- 平台同步端点不直接暴露；由平台适配器任务调用 `member_sync_service.sync_capability(channel, capability, member_id)`，矩阵不支持时拒绝并返回 `MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED`。

### 6.6 统一视图与 KPI 读模型（O2/O4）

| 端点 | 权限 | 数据来源（只读投影） |
|---|---|---|
| `GET /api/omni/orders` | `omni_order:read`（门店角色仅本店关联） | `sales_orders`（含 return/exchange）+ `retail_transactions` + `channel_order_ext`（B2C）+ 履约/发货/自提 + 售后 `cases`/退货单 + 退款摘要 |
| `GET /api/omni/customers` | `member_account:read`（PII 掩码） | `party` + `member_account` + 订单聚合（「统一视图不做第二份事实」） |
| `GET /api/omni/kpi` | `omni_kpi:read` | 指标定义见下 |

字段（订单视图最小集）：`view_id`（来源+事实 id 复合键，文档 id 约定 `sales_order:{id}` / `retail_tx:{id}`）、`source_channel`、`source_type`（`platform_order/own_order/pos`）、`external_order_no`、`internal_order_no`、`fulfillment_status`、`after_sale_status`、`amounts{payable/paid/refunded}`、`fulfillment_locations[]`、`pickup{code_ready,expires_at}`、`member_ref`、`business_date`、`updated_at`。**视图不提供写接口**。

KPI（O4 首批，先可观测后优化，D-O15）：库存准确率、ATP 承诺达成率（按承诺日期）、超卖/负 ATP 告警数、线上单门店发货及时率、门店备货/交接时长 P50/P90、自提爽约率、核销时长、退货率、BORIS 占比、跨渠道退换率、换货转化率、售后时效/平台仲裁超时数、拆单/重派率、门店履约成本/单（O5 财务口径后补）、全渠道复购/会员渗透、**路由决策成本差 `decision_cost_gap`（v0.7，`R-OMNI-9`：所选方案相对未选中最高分候选的估算成本差，只读投影，数据来自 `rule_hit_log.action_result`，缺失记 0 并计覆盖率）**。异常指标自动生成 `task`（阈值配置在告警配置，不建新表；复用平台 task/告警机制）。

### 6.7 领域事件（异步，消费者可重试）

| 事件 | 触发 | 关键载荷 | 消费者 |
|---|---|---|---|
| `omni.atp.policy_refreshed` | 策略/库存变化刷新 | `{policy_id, location_id, item_ids[], refreshed_at}` | 库存预占同步、读模型 |
| `omni.routing.decided` | 路由完成 | `{sales_order_id, plan[], rule_id, rule_version}` | OMS 建行、`store_fulfillment_task_view` |
| `omni.store_task.created` | 门店任务生成 | `{task_id, task_kind, location_id, doc_ref}` | 门店工作台、通知 |
| `omni.fulfillment.timed_out` | 承诺超时 | `{fulfillment_line_id, promised_date, location_id, timeout_type}` | 重派规则、告警 |
| `omni.pickup.ready` / `omni.pickup.expired` | 自提备货完成/到期回收 | `{pickup_id, fulfillment_order_id, location_id, expires_at}` | 通知、退款/回补流程 |
| `omni.after_sale.requested` / `approved` / `inspected` / `refund_requested` | 售后链路 | `{case_id, sales_order_id, return_order_id?, refund_mode?}` | 库存域、财务域、平台回传 |
| `omni.after_sale.platform_overdue` | 平台售后时效将超/已超 | `{case_id, shop_id, external_after_sale_no, due_at}` | 升级 task |
| `omni.member.merged` / `omni.member.points_posted` | 会员合并/积分入账 | `{member_id, merged_member_id?, biz_key, points_delta, growth_delta}` | 平台同步、读模型 |
| `omni.offline.conflict_detected` | 离线成交冲突 | `{store_id, device_id, local_seq, transaction_id, conflict_type}` | 冲突 task、盘点校准 |

事件与 `rule_hit_log`/事实表一致；事件消费幂等键 = 事件自身 `event_id`（或业务键）；失败重试进 `task`，不丢事件。

### 6.8 关键错误码

| 错误码 | 触发 |
|---|---|
| `OMNI_LOCATION_PROFILE_MISSING` | 目标门店无履约档案/已停用 |
| `OMNI_SHARE_OWNERSHIP_FORBIDDEN` | 加盟/寄售门店尝试共享 |
| `OMNI_CAPABILITY_DISABLED` | 门店未开启对应能力 |
| `OMNI_ATP_INSUFFICIENT` | ATP 不足（附 `reason` 与分层明细） |
| `OMNI_CAPACITY_EXCEEDED` | 门店日产能/在手单上限已满 |
| `RULE_FIELD_NOT_ALLOWED` / `RULE_ACTION_NOT_ALLOWED` | 规则配置字段/动作不在白名单 |
| `RULE_NO_MATCH` | 无规则命中且无兜底 |
| `RULE_FIELD_MISSING` | `validate` 规则求值缺只读快照字段（v0.7，按 `default_action` 处理，不静默放行） |
| `VALIDATION_HOLD` / `VALIDATION_REJECTED` | 预占前资格校验挂起（`holds(hold_type='validation')`）/拒绝 |
| `AFTER_SALE_CHARGEBACK_NO_EVIDENCE` | `chargeback_deduction` 缺少验收证据/差异依据（v0.7） |
| `AFTER_SALE_EARLY_REFUND_BLOCKED` | 首扫即退未满足阈值/风控/审批（v0.7，回落收货后退款） |
| `QUOTA_EXHAUSTED` | 渠道配额耗尽（G5） |
| `AFTER_SALE_WINDOW_EXPIRED` / `AFTER_SALE_DENIED` | 售后策略拒绝 |
| `AFTER_SALE_PLATFORM_OVERDUE` | 平台时效已超，需转仲裁 |
| `MEMBER_IDENTITY_CONFLICT` | 身份已被其他会员绑定 |
| `MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED` | 渠道能力矩阵不支持 |
| `MEMBER_POINTS_INSUFFICIENT` | 积分不足（冲正/扣减） |
| `MEMBER_CONSENT_REQUIRED` | 缺同意/已撤回 |
| `PICKUP_CODE_INVALID` / `PICKUP_EXPIRED` | 核销码无效/已过期 |

---

## 7. 分期任务卡（O0–O6）

> 元数据模型驱动细化（YAML 落点、迁移重排、文件清单、契约测试）见 §11（v0.5），任务卡交付路径以 §11.4 为准。

> 每张任务卡含：依赖 / 交付 / 验收。任务卡编号 `O{期}-T{n}`，迁移编号为占位（开发前按最新迁移号重排）。**所有期次先继承既有门禁**（元数据 lint、枚举一致、权限同步、OpenAPI 漂移、测试入口 `python d:\filework\test.py --file ...`）。

### 7.1 O0 裁决与试点设计（无迁移）

| 任务卡 | 交付 | 验收 |
|---|---|---|
| `O0-T1` 决策冻结 | 裁决 D-O1…D-O15 与 Q1–Q12（采用 §9 默认值或记录覆盖项）；确认试点范围：1 区域 + 1–2 直营门店 + 1 履约旅程（SFS 或 BOPIS）+ 1 售后旅程（BORIS） | 决策表无"待定"；签字/记录存档于本 spec 评审记录；覆盖项同步回写 §9 |
| `O0-T2` 试点门店清单与基线 | 试点门店 `location` 清单与 `ownership_type`、营业日历、截单/产能初值；KPI 基线采样（近 4 周：库存准确率、履约时长、退货率、超卖/缺货、会员数） | 清单经门店/财务/平台负责人确认；基线写入试点文档；无加盟/寄售混入（或明确不共享） |
| `O0-T3` 平台能力矩阵初版 | 目标平台（淘宝/京东/抖音/微信小店等）官方会员/售后/发货能力调研落 `member_channel_capability` 种子草案 | 每平台每能力标 `supported/limited/unsupported` + 说明；无法兑现的权益有对外话术 |

### 7.2 O1 门店履约档案 + 共享库存/ATP（迁移 `v580`：4 表 + 枚举 + 权限 + 守卫）

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `O1-T1` 元数据与迁移 | O0 | `location_fulfillment_profile`、`inventory_policy`、`order_processing_rule`、`rule_hit_log` 的 YAML + 迁移（表/枚举/权限码/守卫）；配置表 `skip_auto_menu`；状态机 `transitions`（档案） | 元数据 lint/schema 同步测试通过；枚举三处一致；权限码自动派生；迁移可重复执行/可回滚策略明确 |
| `O1-T2` 策略匹配与刷新 | O1-T1 | `inventory_policy_service.resolve(scope)`（§2.3/§4.2）+ 刷新任务（事件/定时）+ 策略预占对账（F-O-3，期望 vs 实际差异修正与 `INVENTORY_POLICY_DRIFT` 告警）；按 `reservation_key` upsert `stock_display/stock_safety` 预占，支持释放；`share_policy != shared` 不生成 | 匹配优先级/回落可解释（返回命中策略链）；刷新/对账幂等；preview 验证缓冲不重复扣减；失败告警 task；漂移可在一次对账内收敛 |
| `O1-T3` ATP 服务与锁生命周期 | O1-T2 | `omni_atp_service.query/batch`（§4.1 唯一公式 + 分层明细）；`POST /api/omni/atp/query`；软→硬锁转换服务（下单软锁 TTL、支付转硬锁、取消/超时释放任务） | ATP 分层与公式单测；并发抢购 E2E 不超卖（软锁 TTL、硬锁不释放）；`atp_channel` ≤ 配额剩余；`realtime=true` 在下单事务内复核 |
| `O1-T4` 门店档案 API 与守卫 | O1-T1 | 档案 CRUD + `pause/resume/disable/enable` 动作端点/权限/审计；`G-LFP-1..4` 守卫；门店数据范围接入 | 加盟/寄售共享被拒（`OMNI_SHARE_OWNERSHIP_FORBIDDEN`）；停用门店不可路由/不可提；越权访问被拒并审计 |
| `O1-T5` 盘点校准与 KPI 埋点 | O1-T3 | 盘点差异审批后触发预占刷新与软锁重派 task；KPI 采集：库存准确率、负 ATP 告警、刷新延迟 | 盘点后 ATP 正确重算；软锁不足生成告警 task；KPI 端点返回数据口径可追溯 |
| `O1-T6` 门禁与测试 | O1-T1..T5 | 元数据/schema 测试、状态机测试、ATP 服务单测、锁生命周期测试、并发 E2E、架构守卫（禁止新库存/订单表、公式单点） | `python d:\filework\test.py --file <新增测试>` 全绿；`--failed` 无回归；新增表无第二套事实（架构测试断言表名白名单） |

**O1 硬验收**：线上线下并发抢购不超卖；展示锁/安全缓冲生效且可解释；软锁超时释放、硬锁释放仅经取消/退货；ATP 返回分层明细；停发/加盟排除生效。

### 7.3 O2 门店履约 Ship-from-Store + BOPIS（迁移 `v582`：规则引擎/任务种子，无新事实表）

> 外部依赖：B2C 平台订单适配器（`channel_order_raw → sales_orders`）与电子面单/发货回传（B2C 研究 P0/E3）；未就绪时以自营商单（`sales_orders(channel='ecommerce')` 直接建单）联调。

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `O2-T1` 规则引擎与 DSL | O1-T1 | `order_processing_rule` 求值器（§4.6：白名单/嵌套/优先级/`stop_on_match`/兜底/fail-closed）；动作执行器注册表；`rule_hit_log`（幂等/只追加）；规则 CRUD API + 解释查询 | 字段/动作白名单拒绝未声明项；同输入确定性选规则；命中日志可回溯规则版本；规则变更审计 |
| `O2-T2` 5 维路由服务 | O2-T1, O1-T3 | `omni_routing_service.decide`（§4.3：硬过滤 + 5 维打分 + tie-break + 拆单/仓回落 + 承诺日期）；写 `fulfillment_order_line.location_id/decision_key/decided_at`；`POST /api/omni/routing/preview`；接入 OMS 建履约行前调用 | 硬过滤逐项用例通过（能力/停发/加盟/截单/产能/距离/ATP）；打分与 tie-break 可复现；无可行门店走拆单/仓/挂起；不改订单行；preview 不落事实 |
| `O2-T3` 门店作业与自提核销 | O2-T2 | `task_kind` 种子（`store_pick/store_pack/store_handover/pickup_verify/store_short_pick/curbside_checkin`）与任务生成（`origin_key` 幂等）；`GET /api/omni/store/workspace` + `store_capacity_view`；BOPIS 附近门店查询/时段预约（复用 `delivery_slot`）/curbside 签到；自提核销/部分提货/到期回收接入 `fulfillment_pickup(_lines)` | 门店任务从生成→完成闭环；时段容量并发占用不超卖/取消释放；部分提货核销码一次性/幂等；到期未提先回收再退款路径触发；门店只读本店数据；工作台不写事实 |
| `O2-T4` 承诺重算/短拣替代与超时重派 | O2-T2, O2-T3 | 定时扫描 `promised_ship_date`/`pickup_expires_at` → `omni.fulfillment.timed_out` → `rule_type='redispatch'` 动作（催办/改派/换承运商/取消退款）；承诺重算（ATP/停发/产能/短拣触发）；门店短拣上报 → 替代/重派/部分取消退款（§4.10）；`change_requests` 接入；`task` 升级 SLA；承运商能力复用 `carrier_capability` | 超时生成事件与升级 task；改派换店/替代仍满足 ATP 与硬过滤并留血缘；短拣不静默关闭、不伪造完成；部分履约预占按实际核销不重复占用；`cancel_and_refund` 走财务请求；重派不修改销售订单行 |
| `O2-T5` 订单接入与回传联调 | O2-T2, B2C 适配器 | 自营/平台订单进入 `sales_orders` 后自动触发路由与任务；发货/自提完成回传平台（幂等）；退货地址/面单引用 `location_fulfillment_profile` | 平台单或自营单走通 SFS 与 BOPIS 全链路；回传重复/失败可重试不重复发货；`omni_order_view` 可查全链路状态 |
| `O2-T6` 门禁与测试 | O2-T1..T5 | 路由/规则单测（条件白名单、打分、兜底）、任务生成幂等测试、BOPIS E2E（备货→核销→部分提货→到期）、超时重派测试、权限/数据范围测试、架构守卫（禁硬编码门店/平台/停发） | 全绿；`--failed` 无回归；路由决策预览与落库一致；门店越权/跨店查询审计通过 |

**O2 硬验收**：试点门店线上单门店发货与自提全链路成功；承诺达成率/交接时长达标；超时自动告警/重派；库存预占与履约行一致；无规则硬编码分支（代码审查+守卫测试）。

### 7.4 O3 通退通换（BORIS 优先；数据迁移种子 `v584`/`v585`，无新事实表）

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `O3-T1` 售后入口与策略 | O2-T1 | `cases` 种子 `case_type ∈ {omni_after_sale, omni_arbitration, omni_fulfillment_exception}`；`POST/GET /api/omni/after-sales`；`after_sale` 规则种子（`BORIS_POLICY_DEFAULT` / `AFTER_SALE_FALLBACK`）；策略预判与拒绝码 | 窗口/品类/拆封/平台时效判定正确；无策略 fail-closed；平台单同步挂 `external_ref`；请求幂等 |
| `O3-T2` BORIS 门店验货与库存处置 | O3-T1 | `task(return_inspect)`；验货结果记录；生成 `sales_orders(return)`（线上原单）或 `retail_returns`（POS 原单）；回补受策略约束（刷新预占）；待检隔离（`inventory_lock`/质量状态）；报损调整；换货替换单（G7 `advance/after_receipt` + 差价 memo） | 线上原单→门店验货→回库/隔离/报损三类处置正确；两条退货链不混用；换货生成退货+替换单且库存/差价正确；回补后 ATP 不超卖 |
| `O3-T3` 退款路径与平台协同 | O3-T2, 财务 L1 接口 | 退款请求（`refund_mode/refund_channel`、幂等键 `case_id:refund_seq`）；门店收银原路/现金/授权 vs 线上原路；平台售后状态回传与时效倒计时；超时升级 `omni_arbitration` | 跨渠道退款按策略执行并可追溯；失败重试/挂账 task 可见；平台时效超时自动升级；审计齐全 |
| `O3-T4` 门禁与测试 | O3-T1..T3 | 售后策略单测、BORIS E2E（发起→验货→回补→退款→回传）、换货 E2E、权限/PII 审计测试、平台仲裁 SLA 测试 | 全绿；`--failed` 无回归；跨店查单/地址揭示审计可查 |

**O3 硬验收**：线上买门店退试点成功（原路退/门店代收/换货至少 1 种）；库存回补/隔离正确；平台时效与仲裁可追踪；权限/审计通过。

> **v0.6 收敛注**：O3 已落地实现中存在直写 `sales_orders`/`retail_returns`/`inventory_balances`/`inventory_transactions`、未注入 `refund_port`、case 状态直写 `cases` 的捷径；由收敛任务 `O-C1`（§7.8）替换为领域服务委托，行为与对外 API 不变、原 O3 测试保持通过。

### 7.5 O4 会员 OneID/权益 + 统一视图/客服（迁移 `v587`：7 表）

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `O4-T1` 会员元数据与能力矩阵 | O0-T3 | `member_account/identity/tier/growth_ledger/consent/merge_log/channel_capability` 的 YAML + 迁移 + 枚举 + 权限码；能力矩阵种子；等级默认配置（如 普通/银卡/金卡，可由运营改） | 元数据/枚举/权限测试通过；矩阵未配置默认 `unsupported`；账本表 append-only 触发器生效 |
| `O4-T2` OneID 身份归并与合并 | O4-T1 | 注册/绑定/解绑/换绑/合并/拆分的服务与 API（§6.5）；手机号规范化与哈希；冲突进合并审核；`member_merge_log` 快照；能力矩阵门禁 | 相同手机号不产生重复会员；冲突不静默覆盖；合并迁移余额/身份/等级且可 unmerge；平台 `unsupported` 拒绝码正确；全流程审计 |
| `O4-T3` 积分/成长账本与等级 | O4-T1, O4-T2 | `member_earn` 规则种子与执行；`member_growth_ledger` 幂等写入（`biz_key`）；退货/退款反向；积分过期任务；余额/成长重算；等级升级任务 | 重复回调不重复计分；并发扣减余额不为负；退款按原单反向；过期任务正确；等级只升不降（默认）；重算与缓存一致 |
| `O4-T4` 同意与 PII | O4-T2 | `member_consent` 采集/撤回；营销与平台同步门禁；手机号揭示走 PII reveal 接口 + 审计；导出/展示默认掩码 | 撤回后触达/同步被拒（`MEMBER_CONSENT_REQUIRED`）；揭示需权限+用途+审计；无明文落日志 |
| `O4-T5` 统一视图/客服/KPI | O2-T5, O3-T2, O4-T2 | `omni_order_view`（销售单+POS+平台扩展+履约+售后+退款摘要）、`GET /api/omni/orders|customers|kpi`；客服工作台读模型（复用 cases/task，只读+动作链接）；`store_performance_view` 基础版（不含结算金额） | 跨渠道查单字段完整且来源可追溯；POS/退货/换货均出现在视图正确状态；KPI 口径与数据一致；视图可重建、无写接口；跨店查询审计 |
| `O4-T6` 门禁与测试 | O4-T1..T5 | 会员归并/冲突/合并测试、积分幂等/并发/负余额测试、同意门禁测试、PII reveal 测试、视图契约与权限测试、架构守卫（订单不存会员明细、会员不复用 `customer_accounts`） | 全绿；`--failed` 无回归；平台能力矩阵拒绝/降级用例通过 |

**O4 硬验收**：手机号/unionid 归并正确可审计；门店与线上积分/等级一致；平台不可互通权益明确拒绝并有说明；客服可跨渠道查单（权限/审计）；KPI 可看。

### 7.6 O5 结算/业绩归属/对账（财务域立项，本 spec 跟踪边界）

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `O5-T1` 结算规则与归属投影 | O2, O3, O4-T5, 财务域 | 复用 `order_processing_rule(rule_type='settlement')` + `rule_hit_log`（不另建 `settlement_rule`）；财务域扩 `settlement` 动作参数与计算服务，建 `store_performance_fact/store_commission_ledger/internal_settlement`；门店履约/退货/导购业绩归属口径经财务确认 | 规则命中引用 `rule_hit_log` 可回溯；`store_day_closes` 不混入线上金额（测试断言）；门店/导购/渠道归属经财务确认 |
| `O5-T2` 平台佣金/账单对账与内部结算 | O5-T1, B2C `channel_settlement_bill` | 平台账单导入与订单/退款/佣金/补贴匹配；差异生成 task；加盟/寄售内部结算前置协议校验（`G-LFP-2`） | 试点期间平台账单差异闭环；差异任务可追踪；共享准入与协议校验通过；日结/总账隔离 |

### 7.7 O6 扩展（按业务单独立项，不阻塞 O1–O5）

| 方向 | 触发条件 | 关键契约 |
|---|---|---|
| 即时零售/O2O | 门店具备 30–60min 履约能力且选定平台+同城配送商 | 复用 `channel_shop/channel_order_raw`/集成连接 + `instant_delivery_enabled` + 配送商适配 SPI；称重换算；§3.6 |
| BISRO（门店买线上退） | 平台规则与支付路径确认 | 复用 `cases`/退货/退款；按平台能力矩阵限制 |
| 离线 POS 深化 | retail T4（`v578`）落地 | §4.4 仲裁规则 + 冲突 KPI + 补偿任务 |
| 储值/礼品卡 | 财务确认负债口径 | 独立 `stored_value_account/ledger`，不进 `member_*` 交易账 |
| 私域营销/券、BISRO、预测补货/AI 路由 | 有干净 KPI 数据后 | 复用促销引擎；预测输入 `atp_view`/KPI，不反向写事实 |

### 7.8 通用化收敛任务卡（O-C0–O-C4；无新表；`validate` 枚举需 `v588`；v0.6/v0.7/v0.8）

> 对应 §1.7 红线与 `G-GEN-1..7`；文件清单见 §11.5，任务拆解见 §11.6。**不新增表**（`v586` P2、`v587` O4 不变；`O-C0..O-C3` 不占迁移号，局部种子复用既有迁移幂等重放）；`O-C4` 的 `validate` 规则类型枚举扩展由 `v588` 承担（§11.2/§11.6）。顺序：`O-C0`、`O-C1` 先于 B2C P2（`v586`）；`O-C2`/`O-C3` 可与 O4（`v587`）并行；`O-C4` 在 `O-C1`/`O-C2` 之后、不阻塞 P2/O4（`v588` 可与 `O-C0` 并行开发）。

| 任务卡 | 依赖 | 交付 | 验收 |
|---|---|---|---|
| `O-C0` 审单归位与依赖方向 | — | 新增 `omni_order_rule_service.py`（承接审单/拦截/拆合赠/预占释放 + `rule_hit_log`）；`omni_order_flow_service` 改依赖它；`channel_rule_service` 降为薄兼容壳（无 SQL、委托 `omni_order_rule_service`）；`meta/server.py` 注入同步 | `G-GEN-1` 绿；既有 B2C 审单/拆合测试与 `/api/omni` 契约无回归；薄壳无直接 SQL |
| `O-C1` 售后执行委托与单一路由 | `O-C0`（可并行部分） | ①`omni_after_sale_service` 退货/换货执行改为委托 `sales_order_return_actions` / `RetailReturnService`+`retail_return_posting` / `InventoryPostingService` / `SalesOrderRefundService`；②`omni_after_sale_api.init_services` 与 `meta/server.py` 注入 `refund_port`（失败 fail-closed）；③case 状态迁移至 `CaseService`（`audit_logs` 仅事件/审计）；④`channel_rule_service.plan_fulfillment` 删除 first_fit/`warehouse_stock`，改为委托 `intake_order→OmniRoutingService.decide→dispatch_after_route` | `G-GEN-2/3` 绿；O3 全量测试（`test_omni_after_sale*.py`）通过；线上单/门店单/换货/退款/库存回补隔离断言不变；未注入 `refund_port` 时明确报错而非静默跳过 |
| `O-C2` 入口与写路径统一 | `O-C1` | ①`omni_order_flow_service` 为 `deliveries`/`shipments` 单一 writer，`channel_waybill_service` 仅取号/回传/轨迹/隐私号；②取消/改址/拦截统一 `change_requests` + `omni_order_change_service`（渠道停用直改订单状态）；③B2B 原生销售单确认/审核动作挂接 `intake_order(channel='b2b')`（POS 入口同） | `G-GEN-4/5` 绿；B2C 面单回传幂等 `(shop_id, shipment_no)` 测试通过；B2B 确认→审单→路由链 E2E 通过；渠道无直接取消状态写入 |
| `O-C3` 读模型/价格/守卫 | `O-C0` | ①`channel_exception_service.orders` 并入 `omni_order_view`（委托 `omni_read_model_service`，保留兼容字段）；②`channel_inventory_sync_service._resolve_price` 改读内部价表/统一取价，测试改为播种价表、移除 `internal_price` 注入；③`G-GEN-1..7` 入 `meta/tests/omni/test_omni_ssot_guard.py` 并接入 `--all` | `G-GEN-6/7` 绿；异常列表字段兼容；库存价格同步测试通过；守卫在 `--failed` 无回归 |
| `O-C4` 头部能力增量（v0.7；v0.8 拆为 `O-C4-T1..T5`，见 §11.6） | `O-C1`/`O-C2` | ①`validate` 规则类型与动作入白名单/枚举（`v588` 迁移 + `meta/core/omni_rules_dsl.py`），只读快照接口接入审单服务（`validate` 先于 `review`，阻断时不预占/路由；无规则写 `rule_hit_log(is_matched=0, outcome='skipped', rule_id=0, rule_version=0)`，幂等）；②`after_sale` 扩展动作 + 分段条件字段，`early_refund_on_first_scan` 仅首扫事件触发且受阈值/风控/审批约束，`assign_disposition` 委托 `InventoryPostingService`；③路由 `dry_run`/`force_location_id` 与决策归因字段写 `rule_hit_log.action_result` 与 KPI 只读投影 `decision_cost_gap`；④客服代理下单经 `intake_order(source='agent')`、补偿预算上限复用阈值审批参数；⑤新增守卫断言：`validate`/`after_sale` 新动作不直写事实表、无规则不校验默认不阻断、`horizon_slices` 空默认、`allocation` 不落实现 | 新增白名单/契约/失败关闭测试全绿；`G-GEN-1..7` 无回归；`test_omni_ssot_guard.py` 增新动作守卫断言；`O-C0..C3` 验收不回退；**无新增表；`validate` 枚举经 `v588` 迁移（重建 CHECK/索引/触发器直查 DB，`allocation` 未入枚举）** |

**收敛硬验收（全部）**：①`G-GEN-1..7` 全绿；②B2C P0/P1/O2/O3 既有测试无回归；③`omni_*` 无 `channel_*` import；④禁止直写事实表的文件均移除直写或登记白名单；⑤无新增表/迁移号。

---

## 8. 测试与门禁（DoD）

### 8.1 测试入口与命令

- 统一入口：`python d:\filework\test.py --file <测试文件>` / `--failed` / `--single`（**禁 pytest**，L1）；`--all` 有并发假失败需再 `--failed` 确认。
- 迁移/元数据门禁：按仓库既有门禁脚本执行（schema lint / 枚举一致 / 权限同步 / OpenAPI 漂移）；新增文档需 `git add` 后运行 `python scripts/gen_specs_index.py` 更新 `docs/specs/INDEX.md`。
- 测试落点建议（沿用既有目录约定）：`meta/tests/...`（元数据/服务/契约/架构），`tests/e2e/...`（浏览器 E2E，按需）。

### 8.2 必测类型（每个期次都要补齐对应项）

| 类型 | 内容 | 必过条件 |
|---|---|---|
| 元数据/迁移 | YAML 字段/枚举/索引/守卫/状态机可加载；迁移重复执行安全；配置表 `skip_auto_menu` | 元数据 lint 0 错误；权限码自动派生且默认不授权 |
| 枚举一致性 | 新增枚举 code 集合 = YAML = DB 枚举 seed（R1b 口径） | 一致 |
| 服务单测 | 策略匹配/ATP 公式/规则 DSL/积分账本/路由打分/售后判定（表驱动，覆盖默认+边界+拒绝码） | 分支覆盖关键判定，含 fail-closed 用例 |
| 状态机/守卫 | 档案 pause/resume/disable/enable；会员 merge/unmerge/freeze/close；禁非法迁移；守卫拒绝 | 非法迁移被拒并返回明确码 |
| 契约/遍历 | 新表声明权限/字段策略/PII/动作，元数据遍历测试自动覆盖；OpenAPI 与路由不漂移 | 契约测试全绿 |
| 权限/数据范围/PII | 店长本店、店员仅任务、客服跨店查单审计、加盟隔离；手机号揭示权限+审计；同意撤回门禁 | 越权 403 + 审计记录存在 |
| 幂等/并发 | 软锁 TTL 释放、支付转硬锁重复回调、路由重放、积分重复回调、核销码重复 | 重复请求不重复副作用；余额非负 |
| 架构守卫 | 禁止 `omni_orders/omni_inventory/omni_member` 类新表；禁止服务层硬编码门店/平台/停发；ATP 公式单点（无重复实现）；订单表无会员明细列；**SSOT 守卫（§1.6）**：投影/缓存/视图无写接口、禁止第二处明文手机号、`settlement_rule` 不存在（统一 `order_processing_rule(settlement)`）、`rule_hit_log` append-only、`decision_key` 仅指针 | 守卫测试通过；SSOT 真源矩阵逐项断言 |
| E2E | O1 并发抢购；O2 SFS/BOPIS 全链路+超时重派；O3 BORIS+换货；O4 归并+积分+视图权限 | 试点场景通过 |
| 回归 | 既有零售 R1–R6、OMS、退货、权限测试 | `--failed` 0 回归 |

### 8.3 每期 DoD（完成定义）

1. 本 spec 对应章节字段/状态/规则与实现一致（漂移则先改 spec 再改代码）；
2. 迁移/元数据/契约/权限/PII/架构守卫测试全绿，`test.py --failed` 无回归；
3. 新增端点写入 OpenAPI 草稿且漂移测试通过；
4. 权限码已 seed（`permission_sync_service` 派生）、审计事件落点验证；
5. 用 1 条真实/仿真门店数据演练验收场景并留存证据（日志/测试结果）；
6. 文档：spec 状态/CHANGELOG、`docs/TODOS.md` 对应条目更新，`gen_specs_index.py` 生成 INDEX；
7. 代码审查确认无第二套事实表、无硬编码规则、无明文 PII 落日志。

---

## 9. 待裁决问题 Q1–Q12 → spec 默认值与验收

| # | 问题 | spec 默认落地 | 生效开关/可改点 | 验收判据 |
|---|---|---|---|---|
| Q1 | 全渠道范围（平台单×门店角色） | 先做平台单 × 门店发货/自提/BORIS；自营商城/即时零售/会员按 O4/O6 推进 | 由期次与 `location_fulfillment_profile` 能力开关控制 | O2/O3 试点旅程跑通；未开启能力返回 `OMNI_CAPABILITY_DISABLED` |
| Q2 | 门店共享范围/直营加盟 | 直营试点默认 `share_policy='excluded'`，需显式改 `shared`；加盟/寄售共享被守卫拒绝 | 档案 `share_policy`/`ownership_type` | 加入共享才进 ATP/路由；加盟店不可共享（测试） |
| Q3 | 店铺履约旅程优先级/截单/产能 | 先 SFS 或 BOPIS 单旅程；`cutoff_time`/`handling_time_minutes`/`daily_capacity_qty` 落档案；默认 SFS 优先试点 | 档案配置 + `route` 规则 | 路由遵守截单/产能；超产能不选店 |
| Q4 | 即时零售是否一期 | 默认 O6（`instant_delivery_enabled=false`），不阻塞 O1–O5 | 档案开关 + 独立适配面 | 未立项时即时配送开关校验失败/不参与路由 |
| Q5 | BORIS 规则（品类/时限/退款/加盟/BISRO） | 直营试点、默认 `window_days=7`、需验货、原路退优先；BISRO/加盟售后 O6 | `after_sale` 规则种子可覆盖 | 默认规则可执行；拒绝码正确；加盟不承接 BORIS（`return_center_enabled` 控制） |
| Q6 | 会员 OneID 渠道/归并键/能力 | 手机号 + unionid（+ openid+shop_id / 会员卡）；自建轻量会员核心；储值 O6；能力矩阵默认 `unsupported` | `member_channel_capability` + `member_earn` 规则 | 归并/冲突/能力拒绝用例通过；对外说明取自 `limitation_note` |
| Q7 | 价格/促销一致性 | 允许渠道差异价（按价表/渠道因子），同渠道同商品同等级唯一；平台活动仅记录/对账；会员价按等级因子 | 价表/取价因子与促销 scope | 取价不双写；平台优惠只落外部字段；对账差异进任务（O5） |
| Q8 | 结算/业绩归属/分账 | 财务域主导（O5）；`order_processing_rule(settlement)` + `store_performance_fact` 投影；日结不混线上 | 财务域 `settlement` 动作参数/计算服务 + 内部结算协议 | 日结隔离测试通过；归属可回溯规则版本；加盟共享前台协议校验 |
| Q9 | 离线 POS | 需要；先 retail T4（`v578`）；仲裁规则 §4.4（物理成交优先于软锁，冲突进 task/盘点） | `inventory_policy.offline_priority`（默认 true） | 离线冲突用例：软锁让位、硬锁进 task；KPI 有冲突数 |
| Q10 | 数据权限 | 店长本店订单+任务+本店会员脱敏；跨店查单需显式权限+审计；PII revealable | 权限码 + 数据范围配置 | 越权拒绝与审计记录测试通过 |
| Q11 | 统一视图/客服 | 需要；读模型只读 + 复用 `cases/task` 闭环；SLA/升级走 `cases.due_at`/`task.sla` | 视图端点权限 + case_type 种子 | 跨渠道查单完整、来源可追溯、无写接口；KPI 可查询 |
| Q12 | 试点与 KPI | 1 区域 + 1–2 直营门店 + 1 履约旅程 + 1 售后旅程；KPI 先用 §6.6 基础集；达标（承诺达成率/超卖率/库存准确率/售后时效）后复制 | 试点名单与基线由 O0 输出 | KPI 基线/验收值签字确认；复制前指标达标评审 |

**决策冻结回写**：D-O1…D-O15 的研究结论在本 spec 已全部落为可执行契约（§0、§1、§4、§5）；评审如覆盖，需在本表登记覆盖项并同步修改对应章节与测试。

---

## 10. 风险、回滚与边界

1. **试点隔离**：O1–O4 功能按租户/门店维度开关（档案 `status`/`share_policy`/能力开关、策略 `is_enabled`、规则 `is_enabled` + 生效窗口）；未配置门店默认不参与，回滚只需停用档案/规则，不动历史事实。
2. **数据安全**：新表仅新增、不删除既有列；`member_growth_ledger`/`rule_hit_log`/`member_merge_log` 只追加；合并可 `unmerge`（按快照），注销不物理删除。
3. **规则误配**：规则修改走 `version+1` + 审计；兜底规则 fail-closed；`rule_hit_log` 支持回放解释；紧急可 `is_enabled=false`。
4. **ATP/预占性能**：批量上限 200、缓存 TTL ≤ 30s、刷新 60s 合并；实时下单校验在事务内完成；热点物料建议按 `atp_version` 缓存失效（实现期压测）。
5. **双源复发风险**：任何「顺手在订单/会员/库存表加展示字段」的改动需评审（架构守卫 + 代码审查）；门店当前负载、会员余额/成长缓存均可重算，真源分别是 `task`/`fulfillment_orders` 与 `member_growth_ledger`。
6. **外部依赖**：B2C 平台适配器（订单/发货回传/面单/售后）与财务 L1（支付/退款/结算）是跨模块依赖，O2/O3/O5 分别以自营单与财务请求接口解耦联调，不阻塞 O1。

---

## 11. 元数据模型驱动审视与实现方案（v0.5）

> 以仓库实际元模型与生成链为准（`meta/schemas/*.yaml` + `meta/core/schema_generator.py` + `meta/tools/{schema_lint,validate_ui_view_config,sync_schema,lint_metamodel}.py` + 迁移 `meta/migrations/vNNN__*.py`）。**建表唯一真源 = BO YAML 经生成器产出的 `meta/schemas/generated_schema.sql`；迁移 DDL 必须与之逐字一致；禁止手改 generated_schema.sql。**

### 11.1 仓库元模型硬约束（实现前核对）

1. 每个新 BO YAML 必备：`id/name/table_name/description/display_name_field/aspects: [audit_aspect]`、`semantics{meaning,category,business_key,aliases}`、`tenancy`、`org_scope`、`deletion_policy`、`audit`、`fields`（每字段含 `id/name/type/db_column/required|nullable/description/semantics/ui`，字符串给 `max_length`，枚举给 `enum_values{value,label,color,category,is_initial}`）、`ui_view_config`（`list/form/detail` 三态齐全、列不用裸 ID）、`relations`、`indexes`。有状态机的对象给 `document.state_field` + `transitions` + `rules(type: state_transition, action_ref)`；有守卫的对象写 `guards` 并在代码注册验证器。
2. **locked 枚举三处一致**：BO YAML `enum_values` ↔ 迁移 `NEW_ENUMS` 种子 ↔ DDL `CHECK`（由 YAML 生成）必须同值；扩展须走新迁移。
3. **唯一索引租户前缀**：`tenancy: tenant` 的对象，YAML `indexes` 中写业务列（**不写 `tenant_id`**），生成器自动补 `tenant_id` 前导（唯一约束/字段 `unique: true` 同理）。
4. **部分唯一索引**：用 `indexes: [{fields: [...], unique: true, type: partial, name: ..., condition: "status = 'active'"}]`（参考 `batch_selection_policy.yaml`）。
5. **只追加/证据表**：`rule_hit_log`、`member_growth_ledger`、`member_merge_log` 在迁移中建 `BEFORE UPDATE/DELETE` 触发器（保护金额/内容字段；仅允许服务更新必要状态字段），并配只读 `field_policies`；删除策略 `restrict`。
6. **权限**：标准 CRUD 走 `category_config`（`create_permission/update_permission/delete_permission`，与 `permissions` 表及 `sync_permission_codes` 一致）；自定义动作（`pause/resume/disable/enable/merge/unmerge/adjust/replay` 等）在 YAML 声明动作/权限并在迁移 `PERMISSION_SEED` 镜像（`code/name/resource_type`），按 code 判重幂等；`read` 沿用平台读取口径。
7. **迁移编号现状（2026-12-16 核对）**：实现已落到 `v585__omni_after_sale_seed.py`（O3）；`v584__omni_task_kind_extension.py` 为 O3 前置。B2C P2 顺延 `v586+`，本 spec O4 顺延 `v587`；**v0.8 新增 `v588` 承载 `O-C4` 的 `validate` 规则类型枚举扩展**，O5 从 `v589+` 另排；迁移分配见 §11.2（**取代文首占位**）。

### 11.2 迁移编号重排与依赖（跨两份 spec 统一）

| 迁移号 | 文件（占位命名） | 归属/期次 | 内容 | 依赖 |
|---|---|---|---|---|
| `v580` | `v580__omni_policy_metadata.py` | 本 spec O1 | 4 表 DDL（YAML 生成一致）+ 6 组枚举 + 权限 + 触发器 | — |
| `v581` | `v581__ecommerce_channel_metadata.py` | B2C P0 | 5 表 + 枚举（含 `channel_code` 超集）+ 权限 + 触发器 | —（早于 O4） |
| `v582` | `v582__omni_fulfillment_seed.py` | 本 spec O2 | 无新表：`task_kind` 种子、默认 `route/redispatch/review` 规则种子、门店工作台菜单/权限入口（显式播种并核对 DB） | v580, v581 |
| `v583` | `v583__ecommerce_delivery_restriction.py` | B2C P1 | 1 表 + 枚举 + 权限 | v581, v580, v582 |
| `v584` | `v584__omni_task_kind_extension.py` | 本 spec O3 前置 | 无新表：`task_kind` 扩展（`return_inspect`/`channel_after_sale_deadline`/`channel_arbitration`/`channel_order_exception`），供 O2/O3 复用 | v582 |
| `v585` | `v585__omni_after_sale_seed.py` | 本 spec O3 | 无新表：`case_type` 种子（`omni_after_sale`/`omni_arbitration`/`omni_fulfillment_exception`）、默认售后规则（`BORIS_POLICY_DEFAULT`/`AFTER_SALE_FALLBACK`）、权限入口 | v582, v583, v584 |
| `v586` | `v586__ecommerce_after_sale_settlement.py` | B2C P2（顺延） | 3 表 + 枚举 + 权限 | v581, v583, v585 |
| `v587` | `v587__omni_member_metadata.py` | 本 spec O4（顺延） | 7 表 + 枚举 + 权限 + 只追加触发器 + 会员入口菜单 | v581（`channel_shop`）, v580 |
| `v588` | `v588__omni_validate_rule_type.py` | 本 spec `O-C4`（v0.8 新增） | 无新表：重建 `order_processing_rules`/`rule_hit_logs` 放宽 `rule_type` CHECK 加 `validate`（保留既有数据、索引与只追加触发器）+ `order_processing_rule_type` 枚举/`enum_values` 幂等种子；YAML `order_processing_rule.yaml`/`rule_hit_log.yaml` 枚举同步 | v580 |
| `v589+` | 财务域 spec 另排 | 本 spec O5 | 财务域对象（非本 spec 建表） | v580–v588 |

> 原则：若开发顺序变化，按“依赖顺序连续重排”并同步本表；**B2C P0（`channel_shop`）必须早于本 spec O4**；O1/O2 是 B2C P1 的前置。
> v0.6 收敛说明：通用化收敛任务 `O-C0–O-C3`（§7.8）**不新增表、不占迁移号**，`v586`（B2C P2）与 `v587`（O4）保持不变；局部种子（case_type/默认售后规则/task_kind 补齐）复用既有迁移幂等重放。
> v0.8 更正：`O-C4` 引入新规则类型 `validate`，`order_processing_rules`/`rule_hit_logs` 的 `rule_type` CHECK 与 locked 枚举不可免 DDL，故新增 `v588`（**不新增表**；重建方式复刻 `v584` 的 `task_kind` 扩展模式）并顺延 O5 至 `v589+`；`allocation` 仅规范声明、不落枚举；`O-C4` 其余（动作/条件字段/归因/客服）均为 JSON DSL 白名单与代码变更，无 DDL。

### 11.3 本 spec 11 个 BO 的 YAML 元数据落点

| 对象 | YAML | tenancy / org_scope | state_field · transitions | 删除/只读 | UI/菜单 |
|---|---|---|---|---|---|
| `location_fulfillment_profile` | `location_fulfillment_profile.yaml` | `tenant` / `direct`（`field: org_id`） | `status`；`pause/resume/disable/enable`（4 条 rules） | `restrict`；`status=paused/disabled` 行 `field_policies` 只读 | `skip_auto_menu: true`；三态写全（list/form/detail） |
| `inventory_policy` | `inventory_policy.yaml` | `tenant` / `global` | 无状态机（`is_enabled` 普通布尔） | `restrict`；系统字段只读 | `skip_auto_menu: true`；三态 |
| `order_processing_rule` | `order_processing_rule.yaml` | `tenant` / `global` | 无状态机（`is_enabled` + 生效窗口） | `restrict`；`version` 服务写只读 | `skip_auto_menu: true`；三态 |
| `rule_hit_log` | `rule_hit_log.yaml` | `tenant` / `global` | 无状态机（只追加） | 触发器禁改删；全字段只读 | `skip_auto_menu: true`；三态（只读详情） |
| `member_account` | `member_account.yaml` | `tenant` / `global` | `status`；`merge_into/unmerge/freeze/unfreeze/close` | `restrict`（不物理删）；`points_balance/growth_total/tier_id/primary_phone_hash` 只读（服务写）+ `field_policies` | `skip_auto_menu: true`；三态 |
| `member_identity` | `member_identity.yaml` | `tenant` / `global` | `status`；`unbind/replace`（绑定由服务创建） | `restrict`；hash/mask 只读 | `skip_auto_menu: true`；三态 |
| `member_tier` | `member_tier.yaml` | `tenant` / `global` | 无状态机（`is_enabled`） | `restrict`；被引用禁删 | `skip_auto_menu: true`；三态 |
| `member_growth_ledger` | `member_growth_ledger.yaml` | `tenant` / `global` | 无状态机（只追加） | 触发器保护金额列；全字段 UI 只读 | `skip_auto_menu: true`；三态（只读） |
| `member_consent` | `member_consent.yaml` | `tenant` / `global` | `status`；`grant/revoke` | `restrict`；`revoked_at` 服务写只读 | `skip_auto_menu: true`；三态 |
| `member_merge_log` | `member_merge_log.yaml` | `tenant` / `global` | 无状态机（只追加） | 触发器禁改删；只读 | `skip_auto_menu: true`；三态（只读） |
| `member_channel_capability` | `member_channel_capability.yaml` | `tenant` / `global` | 无状态机（`is_enabled`） | `restrict` | `skip_auto_menu: true`；三态 |

**元数据修正（M-O）**：
- **M-O-1** `channel_code` 枚举纠正：定义为**统一超集**（`global`/`pos`/`web`/`miniprogram` + `taobao/tmall/jd/douyin/pdd/wechat_shop/xhs/kuaishou/dewu`），会员身份/能力矩阵复用；`channel_shop.channel_code` 由 B2C 守卫 `G-CS-4` 限定仅平台码子集。
- **M-O-2** `member_identity` 活跃唯一索引落 YAML 部分唯一：`fields: [identity_type, identity_value_hash, channel]`、`unique: true`、`type: partial`、`condition: "status = 'active'"`、`name: uidx_mi_active_identity`（不写 `tenant_id`）。
- **M-O-3** 其他唯一键在 YAML 中写业务列名（`[location_id]`、`[rule_key]`、`[member_no]`、`[party_id]`、`[tier_code]`、`[rank]`、`[channel_code, capability]` 等），由生成器补 `tenant_id`；与 §2 索引名统一映射。
- **M-O-4** 字段只读声明：派生/缓存/系统字段在 YAML 标 `semantics.readonly: true` + `ui.readonly` +（状态相关）`field_policies`；`member_account` 余额/成长/等级/手机号 hash 禁止 UI/CRUD 写入（仅会员服务写入）；`rule_hit_log`/`member_merge_log` 全部只读；`member_growth_ledger` 金额列只读。
- **M-O-5** 守卫登记：`G-LFP-1..4`、`G-IP-1..3`、`G-OPR-1..3`、`G-MA-1..3`、`G-MI-*`（含活跃唯一冲突）、`G-MT-1..2`、`G-MGL-1..3` 对应 YAML `guards`（`actions: [crud_create, crud_update]`）+ 服务验证器；跨表/跨对象校验放服务层并保留同名错误码，必须配契约测试。`delete` 对 config/主数据走 `deletion_policy: restrict`，只追加表禁删。
- **M-O-6** 字段类型：金额/数量用 `type: number`（按平台精度约束 + `constraints`），时间/日期用 `datetime`/`date`，`condition/action/action_result/benefits/calc_basis/identity_ids/snapshot` 用 `type: json`；关系字段用 `relations(reference, N:1, 可空)`（`location_id/org_id/item_id/category_id/member_id/merge target` 等）。
- **M-O-7** 菜单：11 个 BO 均 `skip_auto_menu: true`（配置/证据/账本/镜像，禁止自动生成 CRUD 菜单），YAML 仍写全 `ui_view_config` 三态；页面入口由读模型工作台承载（`门店履约工作台`/`全渠道会员与订单查询`），菜单/权限由迁移 `v582`/`v586` 显式播种并直查 DB 验证（不以 exit 0 为准）。
- **M-O-8** 审计：11 个 BO 都声明 `audit_aspect` 与 `audit`（配置对象记录 changed_only；只追加证据表以触发器为准、审计最小化）；`org_scope.field=org_id` 的仅 `location_fulfillment_profile`。

### 11.4 细化任务卡与文件清单（对应 §7）

| 任务卡 | 交付文件（建议路径，遵循仓库既有布局） | 迁移/元数据 | 验收补充 |
|---|---|---|---|
| `O1-T1` | `meta/schemas/{location_fulfillment_profile,inventory_policy,order_processing_rule,rule_hit_log}.yaml`；`meta/schemas/generated_schema.sql`（生成器产出）；`meta/migrations/v580__omni_policy_metadata.py`；`meta/tests/omni/test_omni_policy_metadata_contract.py` | v580：4 表 DDL 与生成 SQL 逐字一致；6 组 locked 枚举三处一致；权限种子；`rule_hit_log` 只追加触发器 | 元数据 lint/`validate_ui_view_config`/`sync_schema` 校验通过；YAML↔迁移↔generated 三处一致测试通过；迁移重复执行幂等/回滚脚本验证（直查 DB） |
| `O1-T2` | `meta/services/omni_policy_service.py`（resolve 回落链 + 刷新 + 预占对账 + drift KPI）；`meta/tests/omni/test_omni_policy_service.py` | 无新迁移 | 单元测试覆盖回落链/对账/幂等；`INVENTORY_POLICY_DRIFT` 告警落库可见 |
| `O1-T3` | `meta/services/omni_atp_service.py`（分层 ATP + `listing_override` 透传 + 软/硬锁转换/过期）；`meta/tests/omni/test_omni_atp_service.py`、并发 E2E | 无新迁移 | §6.1 响应字段完整；实时校验/并发不超卖；锁 TTL 释放；SSOT 只读预占断言 |
| `O1-T4` | `meta/services/omni_profile_service.py` + `meta/api` 路由（CRUD + pause/resume/disable/enable）；`meta/tests/omni/test_omni_profile_api.py` | — | 守卫 G-LFP-1..4、数据范围、审计；越权 403；加盟共享拒绝 |
| `O1-T5` | 盘点校准 hook（复用库存调整/审批）、`meta/tests/omni/test_omni_calibration.py` | — | 盘点后预占重算/软锁重派告警；KPI 口径 |
| `O1-T6` | 上述测试汇总；架构/SSOT 守卫测试（`meta/tests/omni/test_omni_ssot_guard.py`） | — | `python d:\filework\test.py --file <新增测试>` 全绿；`--failed` 无回归；无 `settlement_rule`/第二套事实表/明文 PII |
| `O2-T1` | `meta/services/omni_rule_engine.py`（DSL 求值/白名单/动作注册/`rule_hit_log`）；`meta/migrations/v582__omni_fulfillment_seed.py`；`meta/tests/omni/test_omni_rule_engine.py` | v582：task_kind/默认规则/菜单入口种子（无表） | 字段/动作白名单拒绝；确定性/兜底/日志幂等；种子可重放幂等并通过 DB 直查验证 |
| `O2-T2` | `meta/services/omni_routing_service.py`；API preview/decide；`meta/tests/omni/test_omni_routing_service.py` | — | 硬过滤逐项、5 维打分、tie-break、拆分/仓回落；写 `fulfillment_order_line` 契约断言 |
| `O2-T3` | `meta/services/omni_store_fulfillment_service.py`、`meta/services/omni_pickup_service.py`（时段 `delivery_slot`、curbside、部分提货、过期回收）；API store workspace/pickup stores/slots/checkin；测试 | — | 时段并发不超卖；核销幂等；只读工作台；task_kind 全量 |
| `O2-T4` | `meta/services/omni_promise_service.py`（承诺重算/短拣替代/超时重派）；测试 | — | §4.10 流程用例；同/跨店替代按 ATP 硬过滤；短拣不静默关闭 |
| `O2-T6` | 契约/权限/回归测试 | — | 全绿；`--failed` 无回归 |
| `O3-T1..T3` | `meta/services/omni_after_sale_service.py`、`meta/api/omni_after_sale_api.py`、`meta/migrations/v585__omni_after_sale_seed.py`（前置 `v584__omni_task_kind_extension.py`）；`meta/tests/omni/test_omni_after_sale*.py` | v584：task_kind 扩展；v585：case_type/默认售后规则种子（无表） | 种子幂等 DB 直查；策略/两条退货链/换货/退款幂等/审计；BORIS E2E |
| `O3-T4` | 契约/权限/PII 测试 | — | 全绿 |
| `O4-T1` | `meta/schemas/{member_account,member_identity,member_tier,member_growth_ledger,member_consent,member_merge_log,member_channel_capability}.yaml`；`generated_schema.sql`；`meta/migrations/v587__omni_member_metadata.py`；`meta/tests/omni/test_omni_member_metadata_contract.py` | v587：7 表 + 枚举 + 权限 + 只追加触发器（ledger/merge_log）+ 会员菜单入口 | 三处一致；部分唯一索引生效；触发器拒改金额；`channel_code` 复用统一枚举 |
| `O4-T2` | `meta/services/member_account_service.py`、`member_identity_service.py`；API `/api/member/*`；测试 | — | 归并/冲突/合并/拆分/解绑幂等；`channel_code` 能力矩阵门禁；审计 |
| `O4-T3` | `meta/services/member_growth_service.py`（`member_earn` 规则、ledger 幂等、反向、过期任务、重算缓存/等级）；测试 | — | 幂等/并发非负/重算修复；缓存只读（SSOT 断言） |
| `O4-T4` | `member_consent_service.py`、PII reveal 接入；测试 | — | 同意门禁/撤回；揭示权限+审计；无明文日志 |
| `O4-T5` | `omni_read_model_service.py`（`omni_order_view`/`api/omni/orders|customers|kpi`/store performance）；测试 | — | 投影只读可重建；跨店审计；KPI 口径 |
| `O4-T6` | 契约/SSOT/权限/回归测试 | — | 全绿；`--failed` 无回归 |

**落地顺序与验证**：每期按「YAML → 生成器更新 `generated_schema.sql` → 迁移（DDL 逐字一致/枚举三处/权限/触发器/种子）→ 服务/API → 测试」推进；每步后直查 DB/Read 验证（L5），迁移均提供 `verify()` 与回滚说明；测试统一 `python d:\filework\test.py --file <path>` / `--failed`（禁 pytest）。

### 11.5 通用化收敛文件清单（对应 §7.8；仅 `O-C4` 含 `v588` 枚举迁移，无新增表）

| 任务卡 | 主要文件 | 验收补充 |
|---|---|---|
| `O-C0` | 新增 `meta/services/omni_order_rule_service.py`；改 `meta/services/omni_order_flow_service.py`（改依赖）、`meta/services/channel_rule_service.py`（薄壳/无 SQL）、`meta/server.py`；测试 `meta/tests/omni/test_omni_order_rule_service.py`、`test_omni_ssot_guard.py`（`G-GEN-1`） | 归位后 B2C 审单/拆合/赠品/预占释放契约与 `rule_hit_log` 命中不变；薄壳委托可断言 |
| `O-C1` | 改 `meta/services/omni_after_sale_service.py`（委托 `sales_order_return_actions`/`RetailReturnService`+`retail_return_posting`/`InventoryPostingService`/`SalesOrderRefundService`/`CaseService`）、`meta/api/omni_after_sale_api.py`（注入 `refund_port`）、`meta/server.py`（`refund_port`）、`meta/services/channel_rule_service.py`（`plan_fulfillment` 委托 flow/routing）、`meta/services/omni_order_flow_service.py`；测试 `meta/tests/omni/test_omni_after_sale*.py` 补委托断言、`test_omni_ssot_guard.py`（`G-GEN-2/3`） | 直写对象断言为 0；`refund_port` 缺失明确报错；`plan_fulfillment` 经 `OmniRoutingService` 结果与路由审计一致 |
| `O-C2` | 改 `meta/services/omni_order_flow_service.py`（`deliveries`/`shipments` 单一 writer + B2B/POS 入口挂 `intake_order`）、`meta/services/channel_waybill_service.py`（仅取号/回传/轨迹/隐私号）、`meta/services/omni_order_change_service.py`（取消/改址/拦截统一 `change_requests`）、对应渠道取消/改址调用点、B2B 销售单确认/审核入口；测试 `meta/tests/omni/test_omni_order_flow*.py`、`test_omni_ssot_guard.py`（`G-GEN-4/5`） | 面单回传幂等保持；取消/改址均产生 `change_requests`；B2B 确认触发审单/路由事件 |
| `O-C3` | 改 `meta/services/channel_exception_service.py`（`orders` 委托 `omni_read_model_service`）、`meta/services/omni_read_model_service.py`（异常投影）、`meta/services/channel_inventory_sync_service.py`（`_resolve_price` 接入统一取价/价表）、`meta/tests/omni/test_omni_ssot_guard.py`（`G-GEN-1..7`），相关测试播种价表替代 `internal_price` | 异常列表字段兼容、只读可重建；价格测试无 `internal_price` 注入；守卫全绿 |
| `O-C4` | 改 `meta/services/omni_order_rule_service.py`（`validate` 先于 `review`、动作与只读快照、`is_matched/outcome` 落库）、`meta/services/omni_after_sale_service.py`（扩展动作委托 + 首扫/审批/处置映射）、`meta/services/omni_routing_service.py`（`decide(order, lines, options=...)`/`dry_run`/`force_location_id`/`candidates`/`excluded_best`/`decision_cost_gap`）、`meta/services/omni_order_flow_service.py`（`intake_order(source='agent')`/warranty 入口）、`meta/services/omni_read_model_service.py`（KPI `decision_cost_gap` 只读投影、case 360）、`meta/api/omni_*.py`（预览/校验错误码/权限）、`meta/core/omni_rules_dsl.py`（`RULE_TYPES`/`CONDITION_FIELDS`/`ACTION_WHITELIST`）、`meta/schemas/{order_processing_rule,rule_hit_log}.yaml`、`meta/migrations/v588__omni_validate_rule_type.py`、`meta/schemas/generated_schema.sql`；测试新增 `meta/tests/omni/test_omni_validate_rule.py`、`test_omni_after_sale_extensions.py`、`test_omni_routing_dry_run.py`、`test_omni_rule_type_contract.py`，并补 `test_omni_ssot_guard.py`（新动作委托/不直写断言） | 白名单/动作/委托/fail-closed 断言全绿；dry-run 零副作用；未配 validate 的 skip 日志幂等（`rule_id=0,rule_version=0`）；`v588` 重建后 CHECK/索引/触发器/数据直查 DB；`allocation` 未入枚举；`O-C0..C3` 无回归；无新增表 |

### 11.6 单一事实与元数据模型驱动实现细化（v0.8，对应 §7.8 与 v0.7 增量）

**基线（2026-12-16 核对仓库）**：已落地 `v580`–`v585`（4 张策略/规则表 + O2/O3 种子；已有 `omni_rule_engine.py`/`omni_routing_service.py`/`omni_after_sale_service.py`/`omni_order_flow_service.py`/`omni_atp_service.py`/`omni_read_model_service.py`）；未落地：`O-C0`–`O-C4`（收敛 + v0.7 增量）、B2C `C0`–`C4`、B2C P2（`v586`）、O4（`v587`）。`meta/services/omni_order_rule_service.py` 尚未存在（`O-C0` 新建）。

**元数据与 SSOT 约束核对（v0.7 回写落地修正）**：

| # | 约束/现状（仓库实测） | 对实现任务的约束 | 落点 |
|---|---|---|---|
| M-OC-1 | `order_processing_rules.rule_type` 与 `rule_hit_logs.rule_type` 均有 DB CHECK（8 值），`order_processing_rule_type` 为 locked 枚举（`v580`） | 新增 `validate` 必须 DDL：新增 `v588__omni_validate_rule_type.py`，按 `v584` 同模式重建两表放宽 CHECK（保留行数据、唯一索引、只追加触发器），同步 YAML `enum_values` 与枚举种子；`verify()` 直查 CHECK 文本/数据行数/触发器 | `v588`（§11.2）、`test_omni_rule_type_contract.py` |
| M-OC-2 | 代码白名单唯一真源 `meta/core/omni_rules_dsl.py`（`RULE_TYPES`/`CONDITION_FIELDS`/`ACTION_WHITELIST`；`B2B_FIELDS` 并入除 `member_earn` 外的规则类型） | `validate` 入 `RULE_TYPES`；`CONDITION_FIELDS['validate']` 显式登记 §4.6.1 全部快照字段（`credit_status` 等与 B2B 同名字段语义一致）；`ACTION_WHITELIST['validate']` 登记四动作；`after_sale` 增 5 条件字段 + 4 动作；动作/字段是 JSON DSL，**不加 YAML 枚举** | `meta/core/omni_rules_dsl.py`、DSL 契约测试 |
| M-OC-3 | `rule_hit_logs` 实际列为 `is_matched`（无 `matched`）、`outcome ∈ {applied,fallback,blocked,skipped}`、`action_result` 为 JSON；唯一索引 `uidx_rule_hit_trace(tenant_id, trace_key, rule_id, rule_version)` | 未命中跳过契约固定为 `trace_key='so:<order_id>:validate'`、`rule_type='validate'`、`rule_id=0`、`rule_version=0`、`is_matched=0`、`outcome='skipped'`（0/0 使唯一索引幂等，重复审单不重复写）；阻断/放行落 `blocked`/`applied`（兜底 `fallback`）；日志只追加 | `omni_order_rule_service`、`test_omni_validate_rule.py` |
| M-OC-4 | `omni_routing_service` 已有 `preview(order, lines)`（只读）与 `decide(order, lines)`（写决策列 + `rule_hit_log`） | `decide(order, lines, options=None)` 兼容旧签名；`options={preview, dry_run, force_location_id}`；`preview/dry_run` 不写 `rule_hit_log`/`fulfillment_order_line`/`decision_key`/任何库存表；归因写 `rule_hit_log.action_result`（JSON，无 DDL） | `omni_routing_service`、`test_omni_routing_dry_run.py` |
| M-OC-5 | 规则执行当前在 `channel_rule_service`（ecommerce）；B2B 入口待 `O-C2` 挂 `intake_order` | `validate` 只在 `omni_order_rule_service` 执行一次（`O-C0` 抽出）；`channel_rule_service` 仅薄壳；阻断返回前不得调用预占/路由/建履约行 | `omni_order_rule_service`、`G-GEN-1`/`G-GEN-8` |
| M-OC-6 | 售后执行事实只经领域服务（`O-C1` 委托后）；财务/库存不直写 | `after_sale` 新动作只在 `omni_after_sale_service` 执行：退货费/扣款影响 `SalesOrderRefundService`/`refund_port` 请求参数；`chargeback_deduction` 无证据拒绝（`AFTER_SALE_CHARGEBACK_NO_EVIDENCE`）；`early_refund_on_first_scan` 未过阈值/风控/审批回落收货后退款（`AFTER_SALE_EARLY_REFUND_BLOCKED`）；`assign_disposition` 只调 `InventoryPostingService` | `omni_after_sale_service`、`test_omni_after_sale_extensions.py` |

**`O-C4` 子任务拆解（文件/动作级）**：

| 子任务 | 依赖 | 交付 | 验收（命令/直查） |
|---|---|---|---|
| `O-C4-T1` 元数据与 DSL 白名单 | `v580` | `v588__omni_validate_rule_type.py`；`meta/schemas/{order_processing_rule,rule_hit_log}.yaml` 枚举同步 + `generated_schema.sql`；`meta/core/omni_rules_dsl.py`（`RULE_TYPES` 加 `validate`、`validate` 条件/动作、`after_sale` 扩字段/动作）；`meta/tests/omni/test_omni_rule_type_contract.py` | 三处一致（DSL/YAML/DDL CHECK/枚举种子）；迁移重复执行幂等、重建后旧数据行数/索引/触发器保留（直查 `sqlite_master`/`SELECT`）；`allocation` 不在枚举或 `RULE_TYPES`；未知字段/动作被 DSL 拒绝 |
| `O-C4-T2` `validate` 执行与审单顺序 | `O-C0`、`O-C4-T1` | `meta/services/omni_order_rule_service.py`：`validate_order(ctx)` + `run_order_rules` 固定顺序 `validate→review→…`；只读快照上下文构建；缺字段 fail-closed（`RULE_FIELD_MISSING`，无兜底策略 `default_action` 缺省 `hold_for_validation`）；无规则写 skip 幂等日志；`meta/api/omni_*.py` 错误码 `VALIDATION_HOLD`/`VALIDATION_REJECTED`；`meta/tests/omni/test_omni_validate_rule.py` | 四动作（`allow_order`/`hold_for_validation`/`reject_order`/`require_approval`）语义正确；阻断时无预占/锁/履约行/`decision_key`；`reject_order` 委托领域取消服务；平台单未配置规则时行为不变且仅 1 条 skip 日志 |
| `O-C4-T3` 售后扩展动作与处置映射 | `O-C1`、`O-C4-T1` | `meta/services/omni_after_sale_service.py`：注册 `apply_return_fee`/`chargeback_deduction`/`early_refund_on_first_scan`/`assign_disposition`；条件字段 `buyer_tier`/`return_rate`/`return_count_90d`/`warranty_status`/`disposition_suggested` 上下文；disposition→`InventoryPostingService` 映射（restock/refurbish/quarantine/scrap/return_to_vendor）；`meta/api/omni_after_sale_api.py`；`meta/tests/omni/test_omni_after_sale_extensions.py` | 分段资格/更严窗口生效；chargeback 无证据拒绝；首扫即退未过门槛回落且返回对应错误码；处置过账后直查 `inventory_transaction`/余额与 `rule_hit_log`；无直写事实表 |
| `O-C4-T4` 路由归因与 dry-run | `O-C1`、`O-C4-T1` | `meta/services/omni_routing_service.py`：`decide(order, lines, options=None)`；`candidates[]`（硬过滤失败原因/5 维分明细/总分/排名）、`excluded_best`、`decision_cost_gap`、`policy_reason`；`force_location_id`；归因写 `rule_hit_log.action_result`；`meta/services/omni_read_model_service.py` KPI `decision_cost_gap` 只读投影；`meta/api/omni_*.py`（预览/dry-run 参数与权限）；`meta/tests/omni/test_omni_routing_dry_run.py` | `preview/dry_run` 前后直查 `fulfillment_orders/lines`、`rule_hit_log`、`inventory_*` 行数与快照不变；无 `options` 的旧调用行为与决策一致；`force_location_id` 硬过滤不通过时报错不落库；KPI 字段只读、缺失历史不回填 |
| `O-C4-T5` 客服执行/守卫/回归 | `O-C4-T2`、`O-C4-T4`、`O-C2` | `meta/services/omni_order_flow_service.py`：`intake_order(source='agent', operator_id)`（权限/审计，走同一 `validate→review→route`）；补偿/免费补发预算上限复用审批阈值参数并写 `approval`/`audit_logs`（不建表）；`meta/services/omni_read_model_service.py` case 360 只读聚合；`meta/tests/omni/test_omni_agent_intake.py`、`meta/tests/omni/test_omni_ssot_guard.py`（`G-GEN-8..11`） | 代理下单/补偿超阈值走审批、审计可查；case 360 只读可重建；守卫断言全绿（`G-GEN-8..11` 见下）；`--failed` 无回归 |

**守卫断言增补（`meta/tests/omni/test_omni_ssot_guard.py`）**：
- `G-GEN-8`（validate 阻断路径）：阻断/挂起时订单无 `inventory_reservation`/`inventory_lock`、无 `fulfillment_order*`、无 `decision_key`；`reject_order` 不直写 `sales_orders` 状态。
- `G-GEN-9`（dry-run/preview 零副作用）：`decide(..., options={'dry_run': True})` 与 `preview()` 前后上述表行数/快照不变；`force_location_id` 越权或硬过滤不通过时拒绝。
- `G-GEN-10`（skip 幂等/只追加）：无 `validate` 规则重复审单仅 1 条 `is_matched=0/outcome='skipped'` 日志（`rule_id=0,rule_version=0`）；`rule_hit_log` 无 UPDATE/DELETE 路径。
- `G-GEN-11`（after_sale 委托/证据）：新动作无直写 `inventory_*`/财务字段；`chargeback_deduction`/`early_refund_on_first_scan` 缺少证据或审批时返回错误码不执行。
- 静态一致性：`horizon_slices` 默认空；`allocation` 未入 `RULE_TYPES`/YAML 枚举/v588 CHECK。

**实施顺序**：`v588`（可与 `O-C0` 并行）→ `O-C0`/B2C `C0` → `O-C1`/`C1` → `O-C2`/`C2` → `O-C3`/`C3` → `O-C4`/`C4` → B2C P2 `v586` → O4 `v587` → O5 `v589+`。每步验收：`python d:\filework\test.py --file <path>`（禁 pytest，L1）；迁移/种子直查 SQLite `sqlite_master`/`PRAGMA`/`SELECT`（L5）；`generated_schema.sql` 只由生成器产出，禁止手改。

---

## CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-15 | 由 `research-omnichannel-retail-2026-12-15.md`（v0.1）细化：冻结 11 张新表（`location_fulfillment_profile`、`inventory_policy`、`order_processing_rule`、`rule_hit_log` + 会员 7 表）、字段/索引/守卫/状态机、四层库存与 ATP 公式、5 维路由、锁生命周期与离线仲裁、售后策略与两条退货链、规则 DSL、会员 OneID/积分等级/能力矩阵、权限/PII/审计矩阵、API/事件/错误码、O0–O6 任务卡与门禁 DoD、Q1–Q12 默认值验收 |
| v0.2 | 2026-12-15 | 与 B2C 电商 spec 跨文档对齐：新增 §1.5 边界/单一真源/路线依赖；`channel_settlement_bill(_line)` 归属电商域（B2C spec 所有，本 spec 只读引用）；规则白名单登记处确认为本 spec 并并入 B2C 扩展（`route.select_carrier` 等）；ATP 服务统一接收 `listing_override` 计算 `platform_report_qty`/下架阈值；`channel_code` 枚举统一来源 B2C `channel_shop`；`delivery_restriction` 接入路由硬过滤；迁移依赖说明（O4 晚于 B2C P0） |
| v0.3 | 2026-12-15 | 头部产品缺口补充（`research-omnichannel-b2c-benchmark-gap-2026-12-15.md`）：新增 §4.10 承诺重算/门店短拣替代/部分履约；BOPIS 附近门店/时段/curbside（复用 `delivery_slot`）；§3.4 C1a RMA/退货物流/取件与举证；§2.6 复用 `carrier_capability`；§5.2 客服操作能力矩阵；§2.5.1 `member_account.home_location_id`；§6.1 取货门店查询与时段/curbside API；`task_kind` 与 O2 任务卡验收补充 |
| v0.4 | 2026-12-15 | 单一事实审视（§1.6）：修正结算规则双源（删除 `settlement_rule`，统一 `order_processing_rule(settlement)`）；明确策略与档案默认值回落链（F-O-2）与策略预占对账（F-O-3）；会员手机号真源/派生缓存（F-O-4）；投影/缓存/只读模型与真源矩阵、售后三态真源（F-O-5/6）；`decision_key` 仅指针（F-O-7）；退货地点优先级（F-O-8）；同步 O1-T2/测试/守卫 |
| v0.5 | 2026-12-15 | 元数据模型驱动审视与实现方案（§11）：以仓库 BO YAML+生成器为建表唯一真源；迁移重排（O1 `v580`/O2 种子 `v582`/O3 种子 `v584`/O4 `v586`，最新库 `v579`、`v578/v579` 已被 HCM 占用）；11 个 BO 的 YAML 落点/tenancy/org_scope/状态机/只读策略/三态 UI+`skip_auto_menu`；`channel_code` 超集枚举（M-O-1）；部分唯一索引/租户前缀规则（M-O-2/3）；只追加触发器、守卫登记、类型/JSON/关系（M-O-4..8）；O1–O4 任务卡文件清单与验收（§11.4） |
| v0.6 | 2026-12-16 | B2C/B2B 通用化边界与收敛契约：新增 §1.7（分层归属/通用化矩阵/红线 `O-GEN-1..8`/`delivery_restriction` 共享配置升级/守卫 `G-GEN-1..7`）；新增 §7.8 收敛任务卡 `O-C0–O-C3` 与 §11.5 文件清单；O3 硬验收后补直写收敛注；修正文首/§0.24/§0.26/§7.5 过期迁移号（O3 种子 `v585`、O4 `v587`，B2C P0 `v581`/P1 `v583`/P2 `v586`）；明确收敛不新增表、不占迁移号（`v586`/`v587` 不变） |
| v0.7 | 2026-12-16 | 头部 OMS 研究回写（[research-omni-b2b-b2c-unification-benchmark-2026-12-16.md](research-omni-b2b-b2c-unification-benchmark-2026-12-16.md)）：`R-OMNI-1` 预占前 `validate` 规则契约（§2.4.3/§4.6.1，只读账户/信用/PO 快照，fail-closed）；`R-OMNI-7` 退货精细化动作与 disposition 映射（§4.5.1）；`R-OMNI-10` 客服扩展动作/补偿预算/warranty/case 360（§4.5.2/§5.2）；`R-OMNI-9` 路由 `dry_run` 与 `decision_cost_gap`/`excluded_best` 归因（§4.3/§6.2/§6.6）；`R-OMNI-2/3/5/6/8` 边界与接口预留（§1.7.6、ATP `horizon_slices` 默认空、`allocation` 仅声明）；新增错误码与 `O-C4` 任务卡/文件清单；**不新增表、不占迁移号** |
| v0.8 | 2026-12-16 | 单一事实与元数据模型驱动实现细化（§11.6）：核对仓库实测后更正 `validate` 枚举约束——`order_processing_rules`/`rule_hit_logs` 的 `rule_type` CHECK 与 locked 枚举需 DDL，新增 `v588__omni_validate_rule_type.py`（重建 CHECK/索引/触发器 + 枚举种子，**不新增表**，O5 顺延 `v589+`；`allocation` 不入枚举）；`rule_hit_log` 跳过契约对齐实际列 `is_matched=0, outcome='skipped', rule_id=0, rule_version=0`（`uidx_rule_hit_trace` 幂等）；明确白名单唯一真源 `meta/core/omni_rules_dsl.py`、路由扩展签名 `decide(..., options=...)`；新增 M-OC-1..6 约束矩阵、`O-C4-T1..T5` 子任务与 `G-GEN-8..11` 守卫断言；修正 §7.3/§7.4 标题过期迁移号（`v581`→`v582`，补 `v584`/`v585`） |

## 上游与参考

- 研究：`docs/specs/research-omnichannel-retail-2026-12-15.md`（v0.1）、`docs/specs/research-b2c-ecommerce-module-2026-12-15.md`（v0.2 §11）
- 架构：`docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md`（v39：单一事实、G1–G10、T23–T30、BOPIS/BORIS/换货 G7/配额 G5）
- 零售：`docs/specs/spec-retail-module-scope-2026-12-13.md`（v0.23：R1–R6、D-R15/D-R16/D-R98、离线 T4 `v578`）
- 安全：`docs/specs/spec-pii-permission-adaptation-2026-12-15.md`（PII revealable/脱敏）
- 集成：`docs/specs/spec-integration-module-2026-11-15.md`
- 既有对象：`meta/schemas/location.yaml`、`fulfillment_order.yaml`、`fulfillment_order_line.yaml`、`fulfillment_pickup.yaml`、`fulfillment_pickup_line.yaml`、`fulfillment_source_profile.yaml`、`fulfillment_routing_rule.yaml`、`inventory_reservation.yaml`、`inventory_lock.yaml`、`inventory_allocation_rule.yaml`、`inventory_quota_ledger.yaml`、`sales_order.yaml`、`sales_order_line.yaml`、`retail_transactions.yaml`、`retail_returns.yaml`、`promotions.yaml`、`case.yaml`、`service_request.yaml`、`task.yaml`
