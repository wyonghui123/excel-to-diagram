# 头部 OMS × B2C/B2B 通用化补充研究（方向验证与规格缺口）

> 状态：**研究稿 v0.1（2026-12-16，未冻结）**。承接 [spec-omnichannel-module-scope-2026-12-15.md](spec-omnichannel-module-scope-2026-12-15.md) v0.6 §1.7 与 [spec-b2c-ecommerce-module-scope-2026-12-15.md](spec-b2c-ecommerce-module-scope-2026-12-15.md) v0.6 §2.13 的「B2C/B2B 通用化 → 统一订单执行层」方向，对照头部 OMS/全渠道产品做一次能力缺口复盘。
> 上游：两份 spec v0.6；[research-omnichannel-b2c-benchmark-gap-2026-12-15.md](research-omnichannel-b2c-benchmark-gap-2026-12-15.md)（上一轮缺口研究，已回写 v0.3）；OMS 统一架构 v39。
> 方法：桌面研究（Gartner 2026 首届 DOM Magic Quadrant + 厂商官网/开发文档/帮助中心的公开能力描述），再按「v0.6 已有落点 → 真缺口 → 是否新表 → 建议期次」逐项核对。**不重复上一轮已回写的 12 项**（承诺重算/短拣替代、BOPIS 时段、RMA、承运商联动、揽收超时、发票、隐私号、客服矩阵、会员归属门店、预售、黑名单）。

## 0. 结论先行

1. **方向被头部产品验证**：2026-11 首届 Gartner DOM MQ 的五用例（B2B Wholesale/CPG、B2B Other、B2B+B2C、Unified Commerce、Ecommerce）与头部厂商共同点，正是本项目 v0.6 的三大方向——**渠道接入层与统一订单执行层分离**、**审单/路由/售后委托领域服务**、**在途/未来供应承诺与分配**。方向正确，不需要推翻。
2. **但「通用化」还停在执行层归一，缺的是执行层之上的「商业上下文 + 供应承诺 + 事前变更」三块**。头部产品在 B2B 与 B2C 统一时，靠的是：预占前资格校验（账户/信用/PO/合同）、时间分段 ATP 与客户层级优先分配、欠交再分配（backorder re-alloc/re-promise）。
3. **本轮识别 10 项值得补的缺口（R-OMNI-1..10）**，均为「规则类型/字段白名单/流程/读模型」级；**其中 8 项不新增表、不占迁移号**，2 项（时间分段供应视图、B2B 合同账本）建议作为 **O6/B2B 独立 spec** 的前置研究，不塞进 v0.6 收敛任务卡。
4. **不改变既有冻结**：收敛 `C0/C1/O-C0/O-C1` 先于 B2C P2 的顺序不变；迁移号 `v592`（B2C P2）、`v593`（O4）不变；红线 `O-GEN-1..8`、`G-GEN-1..7` 不变。
5. **不建议现在改 spec**：本稿只输出差距与建议落点；待确认优先级后再升级 v0.7（预计改动 = 全渠道 §2.4.3 动作白名单/§4.3/§4.6 字段白名单、B2C §2.11 条件字段、§6.6 读模型、§7.8 任务卡增量）。

## 1. 样本与研究口径

### 1.1 判断标准

- **Gartner 2026 DOM MQ（2026-11-12，首届，14 家厂商）**：五用例为 B2B（Wholesale/Distribution/CPG）、B2B（Other）、B2B+B2C、Unified Commerce、Ecommerce；Manhattan ActiveOrder 在五用例均为最高执行能力/最远愿景，Kibo、Blue Yonder 同列 Leader。说明「同一底座同时服务 B2B 与 B2C」已是头部主流命题。
- **选样**：国际——Manhattan ActiveOrder、Blue Yonder、Kibo、Salesforce Order Management、SAP OMF/OMSA/aATP、Fluent Commerce、Microsoft Dynamics 365 IOM、Oracle JD Edwards（对照）、Radial、EPG ONE、Acumatica（对照）；平台侧——Shopify B2B/Flow/OMS 集成模式；国内——吉客云、旺店通、聚水潭（分销版）。

### 1.2 头部共性提炼（与本项目方向对应）

| 共性能力 | 代表产品 | 与本项目 v0.6 关系 |
|---|---|---|
| 可配置订单流水线（事件-条件-动作） | Manhattan、D365 IOM、Fluent、Shopify Flow、EPG | ✅ 已有 `order_processing_rule` + `rule_hit_log`；缺「步骤级补偿/outbox 契约」 |
| 人工/规则混合例外处理 | Salesforce Process Exception、EPG、Manhattan | ✅ 已有 `task`/异常队列；缺「异常中心统一读模型」已由 `C-E-7` 收敛 |
| 履约前校验 | Manhattan、EPG、Acumatica、Kibo | ❌ 缺独立 `validate` 阶段与 B2B 账户字段（R-OMNI-1） |
| 客户层级/分段优先分配 | Manhattan Prioritized Allocation、Blue Yonder segmentation/fencing、SAP PAL/SuP | ❌ 仅渠道配额 `channel_committed`，无客户层级/需求优先级（R-OMNI-3） |
| 时间分段供应承诺 | Manhattan Promise（on-hand/in-transit/on-order/supplier）、SAP OMSA upcoming availability、Blue Yonder time-phased | ❌ ATP 仅在手可用量（R-OMNI-2） |
| 欠交批量再分配/重新承诺 | SAP aATP BOP、Blue Yonder rebalancer | ❌ 仅单行 `promise_recalc`（R-OMNI-3） |
| 履约前原子变更单 + 预览 | Salesforce Change Order Summary API（Preview/Submit） | ⚠️ 拆改赠在履约层、`change_requests` 仅取消/改址（R-OMNI-4） |
| B2B 合同结构（blanket/standing/call-off） | Blue Yonder、Kibo、JD Edwards | ❌ 无（R-OMNI-5，O6/B2B 独立 spec） |
| 外部履约网络（供应商/3PL/dropship） | Kibo、SAP OMF、Manhattan、Shopify | ❌ 路由仅自有仓/门店（R-OMNI-6） |
| 退货精细化（分段资格/disposition/warranty/首扫即退/chargeback） | Kibo、Manhattan、Radial | ⚠️ O3 已有 BORIS/验货/处置，缺资格窗口/分段规则/费用/扣款（R-OMNI-7） |
| 寻源时替代品承诺（ABC/bi-directional substitution） | SAP aATP、Blue Yonder | ❌ 仅短拣后替代（R-OMNI-8） |
| 仿真与决策成本归因 | Manhattan Postgame/Simulation、SAP DFO、Blue Yonder Simulation | ❌ 仅 `rule_hit_log` 与基础 KPI（R-OMNI-9） |
| 客服执行动作 + 补偿预算/warranty | Radial、Kibo、Manhattan | ⚠️ 已有操作矩阵与阈值审批，缺代理下单/warranty/跨渠道 case 360（R-OMNI-10） |
| AI/自然语言规则配置 | Manhattan ActiveAgents、Fluent AI agent、EPG | ⚠️ 仅作治理红线（必须走白名单+审批+仿真+版本） |

## 2. 头部产品能力矩阵

| 产品 | B2B/B2C 统一方式 | 订单接入与校验 | 库存/承诺/分配 | 履约网络 | 售后/退货 | 变更与客服 | 仿真/洞察/AI |
|---|---|---|---|---|---|---|---|
| **Manhattan ActiveOrder** | 单一订单编排底座覆盖 B2B/B2C/门店，五用例均 Leader | 可配置订单流水线（事件/动作/条件）；预占前校验（缺 PO、异常数量、账户限制、支付问题） | 承诺支持 on-hand/in-transit/on-order/supplier；按客户层级/分段重分配；Prioritized Allocation 为高优客户保留当前与未来库存 | 跨节点寻源；Fulfillment Simulation 解释「为何不是最低成本仓」 | Returns Orchestration：首扫退款/换货、错退少退损坏 chargeback | ActiveAgents 自然语言改规则；处理退货/补发/延迟退款 | Postgame Spotlight 成本归因；Simulation |
| **Blue Yonder OMS** | 原生 B2B 结构（standing order、blanket PO、forward-dated commitment、pre-season allocation、call-off） | 多入口捕获（EDI/门户/销售代表/API/非标）；contract-aware promising | 时间分段库存、segmentation & fencing、多层级账户/组织；Intelligent Rebalancer、ML 寻源、动态安全库存/缺货预测 | 自有+外部网络；Fulfillment Sourcing Simulation；disruption management | 批量 RMA | — | 仿真；composable 微服务 |
| **Kibo** | B2B 与 B2C 原生统一、可组合 OMS | B2B PO、信用额度、付款条款、purchase limit 规则；合同账本（取消恢复 blanket 余额并释放预占） | 自有仓/门店/供应商/3PL 节点；批次/序列号/安全库存；预售/订阅 | dropship 经 EDI/API 合规跟踪、减少 chargeback | 按状态/品相路由处置；按客户/分段自定义退货规则（防欺诈/合规）、可退窗口与数量上限；逐行退款；replace-and-refund 同单；warranty 账户级规则 | — | AI agents（订单/退货/路由/分析） |
| **Salesforce OMS** | OrderSummary → FulfillmentOrder 分组，DOM Routing Package 自动流 | 订单变更前可 Preview/Submit；Process Exception 人工兜底 | 按库位/配送方式/收件人分组生成履约对象并预占 | BOPIS、组合订单、Store Fulfillment | Exchange（RMA return + cart，EnsureFunds/EnsureRefunds） | Change Order Summary API：单请求改项/数量/价格/交付组/调整项/税；Preview 不落库预览财务影响；Submit 返回变更单号驱动 credit memo/支付；部分取消保留行并支持 cancel_fee/运费调整 | — |
| **SAP OMF + OMSA + S/4 aATP** | OMF 集中多渠道订单/履约/退货，分发到 ERP 或 dropship；OMSA 统一 availability | 订单拆分（仓/直发供应商）；寻源自提/最晚送达/成本 | OMSA availability 时间序列（含 upcoming）；初始可用量-预占-安全库存-上下文-寻源策略；aATP：需求优先级、PAL、SuP、BOP、替代品、ABC | dropship seller/3PL；release for delivery、supply assignment run | OMF 退货流程 | — | Dynamic Fulfillment Optimizer 模拟 |
| **Fluent Commerce** | Order Orchestration 为中心决策层，规则经 API 执行 | 按忠诚度/商品属性/订单大小定制规则 | 寻源决策中心 | 门店 Web App 多单批量 pick/pack/ship | — | AI agent 用自然语言解释/生成/优化寻源规则（人工确认后生效） | AI 解释影响因素 |
| **Dynamics 365 IOM** | 统一订单与履约视图 | Providers 跨平台事件驱动；可配置 Orchestration 流 | Inventory Visibility Service 实时库存可见 | 多 provider | — | — | — |
| **Shopify** | DTC 与 B2B 共用库存/订单/POS/路由 | B2B company accounts、多级 locations、客户/地点级 catalogs、quantity rules、net 7–90 账期、定金/部分付款、信用额度、PO 号、角色审批（purchaser/approver/admin） | 多地点库存；Flow 触发-条件-动作 | 外部 OMS 可承接结账后全生命周期（external orchestrator / hybrid / native 三种模式） | — | — | Flow 自动化 |
| **Radial / EPG / Acumatica / JDE（对照）** | — | EPG：履约前校验客户/SKU/地址/仓分配 + 规则优先级 + 例外管理；Acumatica：信用额度校验/挂起/自动解锁/人工 override；JDE：信用检查与挂起、blanket/release、drop/split shipment | Radial：全局库存/在途/ATP/安全库存/EDD | — | Radial：case management、returns | Radial：查询/改取消/appeasement/zero-cost reship/退款与信用 | EPG 自然语言生成规则 |
| **国内（吉客云/旺店通/聚水潭）** | 全渠道订单（线上+线下门店+经销商/分销） | 智能审单、异常拦截（地址/库存/黑名单）、上架阈值、平台价格监控、强制审核 | 智能拆合单（商品/仓库/物流/赠品/组合装/预售）；OMS+WMS 一体；分销结算/售后 | 一件代发、经销商门户阶梯报价、加盟多店 | 售后工单；分销结算 | 人工审核工作台 | 平台价格实时监控 |

## 3. 对 v0.6 方向验证

| v0.6 方向 | 头部对应事实 | 结论 |
|---|---|---|
| 渠道接入层（平台事实/映射/同步/回传）独立 | Shopify 明确 external OMS 承接结账后全生命周期；SAP OMF 把渠道订单汇聚后再分发；国内 ERP 以渠道对接数（700+）为护城河 | ✅ 成立；B2C 模块定位无需调整 |
| 统一订单执行层（规则+编排）跨 B2B/B2C/门店共用 | Manhattan 单底座五用例；Kibo 原生 B2B+B2C；Blue Yonder 原生 B2B 结构 + B2C | ✅ 成立；需补齐执行层之上的商业上下文与供应承诺 |
| 执行委托领域服务（单一事实源） | Salesforce 用统一订单/履约对象 + 变更单号串联下游财务；SAP OMSA 与 ERP 分工 | ✅ 成立；`C-E-1..9`/`O-C0..C3` 继续执行 |
| 不建第二套事实表 | 头部均以「统一库存/统一订单」为卖点，第二本账是明确反模式 | ✅ 坚持；本轮 8/10 缺口可零新增表落位 |

> 关键判断：头部产品的「B2B/B2C 通用」不等于把 B2C 字段搬给 B2B，而是**在统一执行层上挂场景上下文**（账户/合同/信用、客户层级/配额、承诺时间轴、变更单）。本项目 v0.6 已完成「执行层归一」，下一步应是**上下文与承诺模型扩展**，而不是继续加渠道功能。

## 4. 与 v0.6 spec 的差距清单（`R-OMNI-1..10`）

> 现状基线：全渠道 v0.6 §2.4.3（动作白名单）、§4.1（ATP 公式）、§4.3（路由 5 维）、§4.10（承诺重算/短拣）、§5.2（客服矩阵）、§6.6（读模型/KPI）；B2C v0.6 §2.11（条件字段）、§3.2（审单顺序）、§3.5（平台售后）、§2.13（收敛项）。

| 编号 | 缺口（头部证据） | v0.6 现状 | 判定 | 建议落点 | 期次/迁移 |
|---|---|---|---|---|---|
| `R-OMNI-1` | **预占前资格校验**：Manhattan 预占前校验缺 PO/异常数量/账户限制/支付；EPG 校验客户/SKU/地址/仓分配；Acumatica 信用挂起/自动解锁/override；Kibo B2B 信用/付款条款/purchase limit；Shopify B2B 账期/信用/PO/审批角色 | §2.4.3 无 `validate` 类型，review 动作仅 `hold_order/auto_confirm/reject_order/flag_risk`；B2C §2.11 条件无账户/信用/合同/PO 字段 | **真缺口**（通用化必备） | 全渠道 §2.4.3 增 `rule_type='validate'`（动作 `allow_order`/`hold_for_validation`/`reject_order`/`require_approval`，结果落 `holds`/`task`/`approval`）；§4.6 条件白名单加只读账户快照字段（`customer_tier`/`credit_status`/`credit_available`/`payment_terms`/`po_required`/`contract_price_status`/`qty_rule_violation`）；信用/合同判定委托 `customer_accounts`/财务领域只读接口，规则引擎不重算 | 与 O-C2 同批增量；无新表、不占迁移号（种子随既有幂等迁移重放）；v0.7 |
| `R-OMNI-2` | **时间分段 ATP / 供应管道**：Manhattan Promise 支持 on-hand/in-transit/on-order/supplier；SAP OMSA availability 时间序列（含 upcoming）；Blue Yonder time-phased、fencing | §4.1 公式只含 `on_hand_available` 扣减；无在途/在途订单/供应商时间切片 | **真缺口**（B2B/预售强需求） | 不改 ATP 公式单点；ATP 查询响应增可选 `horizon_slices`（默认空，读只读供应投影，聚合既有采购/入库/调拨计划，不建表）；`promise_date` 可按时段匹配；开关放 `inventory_policy` 扩展参数（JSON） | O6/B2B 独立立项前置；v0.7 只写边界与接口预留；不占迁移号 |
| `R-OMNI-3` | **客户层级/优先级分配 + 欠交批量再分配**：Manhattan Prioritized Allocation（为高优客户保留当前与未来库存、按客户层级/分段重分配）；SAP aATP 需求优先级/PAL/SuP/BOP；Blue Yonder segmentation/fencing、Intelligent Rebalancer | 只有渠道配额（`inventory_allocation_rules`/`inventory_quota_ledger`）+ 单行 `promise_recalc`/短拣；无客户层级/需求优先级，无批量再分配运行 | **真缺口**（B2B 大客户核心） | 复用 `inventory_allocation_rules` 维度表达优先级（核对现有 dimension 字段）；新增动作/类型：`rule_type='allocation'` 或 `redispatch` 增 `run_reallocation`（支持 dry-run、幂等、写 `rule_hit_log`+task）；再分配执行委托既有预占/锁服务，禁止直写 `inventory_reservation` | O5/O6 或 B2B 立项；v0.7 先冻结规则类型/动作占位与委托红线；无新表 |
| `R-OMNI-4` | **履约前变更单 + 预览**：Salesforce Change Order Summary API（Preview 不落库算财务影响；Submit 落库返回 `preFulfillmentChangeOrderId` 驱动 credit memo/支付；改项/数量/价格/交付组/调整项/税；部分取消保留行并支持 `cancel_fee`/运费调整） | 拆改赠只作用履约层（D-E18 不改销售订单行）；`change_requests` 仅取消/改址/拦截，无履约前更改行/数量/价格/费用与预览 | **真缺口**（客服/财务协同） | 维持 D-E18；Preview 定义为**只读计算**（不落库）；Submit 须委托既有领域动作 + 财务/开票/退款协同，承载优先复用 `change_requests`（类型扩展）否则用 `task`+`approval` 编排；若最终需独立变更单事实 → O6 立 spec 并占新迁移号 | O6/客服深化；v0.7 先冻结「Preview 只读、Submit 委托、禁改历史行」红线 |
| `R-OMNI-5` | **B2B 合同结构**：Blue Yonder standing order、blanket PO、forward-dated commitment、pre-season allocation、call-off；Kibo 取消恢复 blanket 余额并释放预占（contract ledger）；JD Edwards blanket/release | 完全缺 | **真缺口但属 B2B 商业域** | 单独立项（B2B 合同/协议 spec）；在执行层预留只读 `contract_ref` 与合同余额校验接口（由领域服务提供），不进入本轮通用化收敛 | 立项后排期；不在 v0.6/v0.7 实现，不占迁移号 |
| `R-OMNI-6` | **外部履约网络（供应商/3PL/dropship）**：Kibo dropship 节点 + EDI/API 合规跟踪减少 chargeback；SAP OMF 拆给 dropship 供应商；Shopify/Manhattan 多节点；国内一件代发 | 路由只覆盖自有仓/门店，加盟默认 `share_policy='excluded'`；无外部节点档案、外部接入、合规与扣款口径 | **真缺口**（B2B/分销前置） | 复用 `location`（扩展 `location_type` 外部节点）+ `location_fulfillment_profile` 表达能力与约束；EDI/API 走 `integration_connection`；扣款/对账作为 O5 财务域输入；在 §1.7 边界说明补「外部节点同样受排他/权属约束」 | O6/分销立项；无新表；v0.7 可在 §1.7 加一句边界说明 |
| `R-OMNI-7` | **退货精细化**：Kibo 按客户/分段自定义退货规则（防欺诈/合规）、按产品/分段设可退窗口与数量上限、按品相 disposition、逐行退款、replace-and-refund 同单、warranty 账户级规则；Manhattan 首扫即退/换 + 错退少退损坏 chargeback；Radial appeasement/zero-cost reship | O3 §3.4 有 RMA/验货/处置/换货/退款/平台仲裁；缺资格窗口按分段、退货费/扣款、首扫即退策略、warranty 规则、disposition→过账动作映射 | **真缺口**（已有策略载体，扩展即可） | 复用 `rule_type='after_sale'`：条件白名单增 `buyer_tier`/`return_rate`/`return_window_days`/`product_returnable`/`warranty_status`/`disposition_suggested`；动作增 `apply_return_fee`/`chargeback_deduction`/`early_refund_on_first_scan`（必须阈值+审批+风控）/`assign_disposition`（委托 `InventoryPostingService` 过账类型）；O3 已有入口不动 | O3/O5 增量；无新表；与 O-C1 同批扩展白名单 + 契约测试；v0.7 |
| `R-OMNI-8` | **寻源时替代品承诺（ABC）**：SAP aATP alternative-based confirmation、product substitution；Blue Yonder ML sourcing | 替代只在短拣/缺货后（§4.10 `substitute_item`） | **可选缺口**（依赖替代品主数据） | 路由硬过滤无解或库存不足时，ATP/路由候选允许带出可替代 SKU（由既有商品关系提供，不建表），由 route 动作 `substitute_item` 在预占前决定；仍走 `intake_order→decide→dispatch_after_route` 单一路径并写 `rule_hit_log` | O6/可选；v0.7 仅在 §4.3 写扩展点注记；无新表 |
| `R-OMNI-9` | **仿真与决策成本归因**：Manhattan Postgame Spotlight / Fulfillment Simulation（解释为何不是最低成本仓及成本影响）；SAP Dynamic Fulfillment Optimizer；Blue Yonder Simulation | 只有 `rule_hit_log` 与基础 KPI（§6.6），无 what-if 与成本归因 | **真缺口**（运营优化层，非闭环必需） | 读模型能力：`rule_hit_log.action_result` 补记「被排除的最高分候选 + 代价差」（复用 JSON，无 DDL）；§6.2 路由决策服务开放 dry-run（不落库、返回候选/分数/排除原因）；§6.6 KPI 增 `decision_cost_gap` 只读投影（复用投影，不建表） | O2/O4 读模型增量；无新表；v0.7 写只读契约 |
| `R-OMNI-10` | **客服执行动作与补偿治理**：Radial 客服查询/改取消/appeasement/zero-cost reship/退款与信用/case management；Kibo warranty 账户级规则；Manhattan ActiveAgents 补发/延迟退款 | §5.2 已有操作矩阵（查单/改址改约/取消/部分取消/仅退款/补发/换货/阈值审批）；B2C §3.5 有 reship；缺代理下单、补偿/免费补发预算上限、warranty 受理、跨渠道 case 360 | **中等缺口**（多数可复用） | 代理下单委托 `intake_order`（`source=agent`/操作者审计）；补偿预算上限复用审批阈值参数（policy JSON，不建表）；warranty 走 `after_sale` 规则 + 账户字段（见 `R-OMNI-7`）；case 360 并入 `omni_order_view`（`C-E-7` 已并入口） | O4 客服/读模型增量 + O-C2 入口统一；无新表；v0.7 写 §5.2 矩阵补充行 |

## 5. 已覆盖确认（不重复造）

- **规则引擎单点 + 可解释**：`order_processing_rule`/`rule_hit_log`（append-only、版本、trace_key、兜底规则校验）与头部「可配置流水线 + 命中日志」一致；本轮只扩类型/白名单，不建第二套规则表。
- **审单→预占→路由→履约顺序**：B2C §3.2 与 Omni §3.2/§4.3 已明确「审单挂起 → 预占硬锁 → 路由 → OMS」，与头部「validate → allocate → route/fulfill」阶段划分一致，`R-OMNI-1` 只是在最前插入 `validate` 阶段。
- **ATP 公式与四层库存**：`on_hand_available − active_reservations − active_locks − safety_buffer − display_lock − channel_committed` 与 SAP OMSA/Blue Yonder 的组成项一致（仅缺时间维度，见 `R-OMNI-2`）。
- **无解兜底链**：路由无解 → 拆单 → 回落仓 → 挂起，与 Salesforce Process Exception/EPG 例外管理、SAP 分发策略同构；异常统一进 `task` 已是现有红线。
- **售后与退货**：BORIS 优先、线上/门店两条退货链、平台镜像不反写事实、退款按原路策略化、换货=退货+替换单（G7），已覆盖头部主流流程；`R-OMNI-7` 只补规则与费用层。
- **发运与平台侧**：面单/发货唯一 writer（`C-E-5`）、停发共享配置、隐私号、发票、揽收超时（v0.3 已补）无需再研究。
- **AI 规则生成**：Manhattan/Fluent/EPG 的自然语言规则，本项目按治理红线处理——只允许生成草稿，必须经 `G-OPR-1/2` 白名单校验 + `version+1` + `audit_logs` + 审批 + 仿真，不直接生效。

## 6. 回写与优先级建议（如升级 v0.7）

| 顺序 | 内容 | 目标章节 | 是否新表/迁移 |
|---|---|---|---|
| 1 | `validate` 规则类型 + 账户/信用/PO/合同条件白名单 + 动作（`R-OMNI-1`） | 全渠道 §2.4.3/§4.6、B2C §2.11/§3.2；任务卡并入 `O-C2` 增量 | 否/否 |
| 2 | `after_sale` 条件/动作扩展（分段资格、退货费/扣款、首扫即退、disposition 映射）+ 客服矩阵补充（`R-OMNI-7`/`R-OMNI-10`） | 全渠道 §4.5/§5.2/§2.4.3、B2C §3.5；随 `O-C1` 增量 | 否/否 |
| 3 | 路由 dry-run 与 `decision_cost_gap` 只读归因（`R-OMNI-9`） | 全渠道 §6.2/§6.6、`rule_hit_log.action_result` 说明 | 否/否 |
| 4 | `allocation` 规则占位 + `run_reallocation`（dry-run/幂等）+ 委托红线（`R-OMNI-3`） | 全渠道 §2.4.3/§4.3 注记，标注 O5/O6 或 B2B 立项 | 否/否 |
| 5 | 时间分段 ATP 接口预留（`horizon_slices`）、外部履约节点边界、合同引用预留（`R-OMNI-2`/`R-OMNI-6`/`R-OMNI-5`） | 全渠道 §1.7 边界说明 + §6.1 响应注释；实现归 O6/B2B 独立 spec | 否/否（若要独立实体则另立项占号） |

**建议结论**：v0.7 只回写 1–3（纯白名单/流程/读模型，零表零迁移，风险最低）；4–5 仅写「边界 + 预留 + 立项指路」，避免把 B2B 商业域模型硬塞进本轮通用化收敛。顺序上仍保持 `C0/C1/O-C0/O-C1` 先于 B2C P2（`v592`）、O4（`v593`）不变。

## 7. 明确不做 / 后续另立项

1. 自营商城/购物车/结算/支付网关/平台会员券（B2C D-E15，不变）。
2. B2B 合同账本（blanket/standing/call-off/release，`R-OMNI-5`）与外部 dropship/3PL 网络（`R-OMNI-6`）：单独立项，不阻塞 O1–O4。
3. 时间分段 ATP 的完整供应管道建模与批量欠交再分配引擎（`R-OMNI-2`/`R-OMNI-3`）：先以只读投影/预留接口验证，再决定是否新表。
4. 仿真引擎产品化（what-if 工作台）与成本归因报表：O6/运营分析立项，本轮只留只读字段与 dry-run 接口。
5. AI/自然语言规则生成、订阅/租赁、跨境多币种：保持范围外；目录/多维定价等由相应域 spec 承接。
6. 编排步骤级补偿/durable 执行/outbox 一致性：作为架构守卫方向保留（现有审计+幂等+事件重试先满足），若后续引入需单独立项，不在本轮改表。

## 8. 来源

- Gartner 2026 首届 Magic Quadrant for Distributed Order Management（2026-11-12，五用例；Manhattan/Kibo/Blue Yonder 为 Leader）：https://www.manh.com/about-us/newsroom/press-releases/leader-gartner-magic-quadrant-distributed-order-management ；https://blueyonder.com/media/2026/blue-yonder-gartner-distributed-order-management
- Manhattan ActiveOrder / Returns Orchestration / Enterprise Promise & Fulfill：https://www.manh.com/solutions/omnichannel-software-solutions/order-management-system ；https://www.manh.com/solutions/omnichannel-software-solutions/order-management-system/returns-orchestration ；https://www.manh.com/solutions/b2b-commerce/optimized-inventory-performance-with-manhattan-enterprise-promise-fulfill
- Blue Yonder OMS / B2B OMS / 下一代 OMS：https://info.blueyonder.com/order-management-commerce ；https://blueyonder.com/blog/2026/btob-order-management-is-getting-a-long-overdue-rethink ；https://blueyonder.com/blog/2026/three-things-the-next-generation-of-oms-leaders-will-own
- Salesforce OMS（对象模型、Change Order Summary API、Exchange、DOM Routing Package、Process Exception）：https://developer.salesforce.com/docs/commerce/salesforce-order-management/guide/order-management-change-order-summary-api.html ；https://developer.salesforce.com/docs/commerce/salesforce-order-management/guide/order-management-exchanges-playbook.html ；https://developer.salesforce.com/docs/atlas.en-us.order_management_developer_guide.meta/order_management_developer_guide/order_management_objects_overview.htm ；https://resources.docs.salesforce.com/rel1/doc/en-us/static/pdf/DOMRoutingPackage.pdf
- SAP OMF / OMSA / S/4HANA aATP（PAL/SuP/BOP/ABC）：https://www.sap.cn/products/crm/order-management-system.html ；https://assets.dm.ux.sap.com/dataretail/pdfs/oms_dataeetail_sept_2024.pdf ；https://kps.com/insights/blog/2023/sap-omf/ ；https://s3.us-east-1.amazonaws.com/asugv5-assets/archive/events/Slides-for-S4-advanced-Available-to-Promise-aATP.pdf
- Kibo（B2B/B2C 统一、退货分段规则、warranty、contract ledger）：https://kibocommerce.com/ ；https://kibocommerce.com/platform/b2b-order-management/ ；https://kibocommerce.com/platform/order-management/ ；https://kibocommerce.com/press-events/kibo-product-innovations-reverse-logistics-b2b-agentic-commerce/ ；https://kibocommerce.com/blog/kibo-returns-management-logistics-architecture/
- Fluent Commerce / Dynamics 365 IOM / Shopify B2B 与 OMS 集成：https://docs.fluentcommerce.com/essential-knowledge/fluent-products-and-core-capabilities ；https://fluentcommerce.com/news/fluent-commerce-introduces-ai-agent-to-make-order-sourcing-logic-easier-to-understand-configure-and-optimize/ ；https://learn.microsoft.com/en-ca/dynamics365/intelligent-order-management/overview ；https://shopify.dev/docs/apps/build/orders-fulfillment/order-management-apps/enterprise-oms-integration ；https://help.shopify.com/en/manual/b2b/getting-started/features
- Radial / EPG ONE / Acumatica / JD Edwards：https://www.radial.com/files/Radial-Order-Management.pdf ；https://epg.com/gb/logistics-software/order-management-system/ ；https://www.acumatica.com/media/2017/06/Acumatica_Order-Management_Datasheet_200916.pdf ；https://www.oracle.com/a/ocom/docs/jde-world-sales-order-management-057338.pdf
- 国内：吉客云 https://www.jackyun.com/pages/newRetail.html 、https://m.jackyun.com/official/knowledgeArticleDetail_4663.html ；旺店通 https://m.wangdian.cn/seolist/1/ ；聚水潭分销版 https://www.jushuitan.com/solution/fenxiao.html




