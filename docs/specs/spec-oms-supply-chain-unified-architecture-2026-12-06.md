# 全渠道供应链对象统一架构（OMS / 零售 / 电商）

> 状态：**评审稿 v39（2026-12-08 修订：v3 单一事实、v4 逆向与拒收、v5 SAP 二次深入、v6 横向对照、v7 承诺层折叠评估、v8 风险登记册、v9 双模式核查、v10 生成时机实证、v11 C3 期初快照、v12 C3.1 修双算与幂等、v13 C4 删期初与代数，执行行窄作用域，五次核查加固、v14 双客户形态副作用审查与 14 场景推演、v15 更正 OMS 侧副作用 O1–O4、v16 七家十二维综合对比与定位、v17 ATP 规划影响评估与 P4 承诺变更规则、v18 承诺与路由的分工/回路/边界、v19 承诺与路由分档 L0–L3、v20 B2C 压力推演与单一事实漏洞审计 T1–T6、v21 B1–B3 架构调整方案、v22 头部高并发工程范式（异步建行/预留 TTL/分组批量）、v23 合单为事实层缺口（订单↔包裹 M:N）、v24 B2C 场景全量扫描 G1–G10、v25 G1/G2 调整、v26 定稿 G1 展开在订单行父子层（复用 parent_line_id）、v27 缺口依赖分层与独立项细化、v28 头部产品对照（五项范式验证 + 四处升级：G5 原子配额 / G9 箱归属 / G10 时段实体 / G4 定金归开票计划）、v29 相关缺口细化（G3 闸门顺序 / G4 日期必填冲突 / G5 配额账 / G7 换货单链 / G8 门店判定）、v30 全局一致性修订（退货/换货归一销售订单、预留零新增列 TTL、箱归属归一 handling_unit、净增量唯一清单、V1–V8 结案）、v31 单一事实规约复审（库存总账/交付累计/承诺日期/状态投影/退款进度口径统一）、v32 退款 L1 契约与 v464/v465 同批方案、v33 元数据模型驱动审视（对象现状核查、漂移纠正、迁移编号更正）与 M0–M5/T01–T22 实施任务分解、v34 门店零售履约场景全量扫描 R01–R20，补 3 组提货字段与 5 条规则缺口、v35 头部产品门店履约能力对照（Manhattan/Fluent/Oracle），补到期未取“回库先于退款”顺序与备货优先级、v36 头部产品电商履约对照（Shopify/Salesforce/IBM/Fluent/Adobe），补组合品成品优先与三级发运模式、预授权窗口、改址三阶段门禁、v37 缺口方案细化匹配核查（组合品三值策略与确认时点、挂起释放责任矩阵、在途虚拟仓、改址阶段谓词、合箱复用 HU 状态、时段零新增列）、v38 Q19 与外部依赖头部产品研究（组合品策略按 item 分层默认、缺件部分履约/整包等待、承运商拦截 capability、合箱面单边界）、v39 门店×电商单一事实与元数据驱动审视（漂移 D1–D7 修正、共用事实/策略参数分离、T23–T30 细化任务））**
> 日期：2026-12-06（初稿） / 2026-12-07（v2 三层锚点与开票计划、v3 单一事实与元数据、v4 逆向与拒收、v5 二次深入、v6 横向研究）
> 范围：订单、交付、库存、履约、寻源、退货、自提在 **B2B / 零售门店 / 电商 B2C** 三种场景下的对象统一与分叉
> 上游研究：本会话对 SAP、Oracle（Fusion OM / Retail OMS）、Salesforce OMS、Microsoft Dynamics 365、NetSuite、Manhattan Active、Shopify 的公开资料调研（2026-12）
> 代码依据：
> - `meta/schemas/sales_order.yaml`、`sales_order_line.yaml`、`delivery.yaml`、`fulfillment_order.yaml`、`inventory_balance.yaml`、`inventory_transaction.yaml`、`inventory_reservation.yaml`、`location.yaml`、`pricing_determination.yaml`
> - `meta/services/stock_availability_service.py`、`inventory_reservation_service.py`、`wave_allocation_service.py`、`shipment_service.py`、`fulfillment_routing_service.py`、`sales_order_fulfillment_service.py`、`sales_order_return_actions.py`
> - `docs/specs/spec-sales-return-order-2026-11-19.md`、`spec-demand-pegging-*.md`、`spec-unified-delivery-*.md`、`spec-wms-domain-model-*.md`

---

## 0. 实现契约摘要（实现期只读本节）

| # | 问题 | 结论 |
|---|---|---|
| 0.1 | B2B / 零售 / 电商是否各建一套订单、交付、库存 | **否**。统一事实层，差异在策略层 |
| 0.2 | 统一的判定标准 | 是否产生**同一种业务事实**（库存减少、货物移动、退货入库）；是则必须统一 |
| 0.3 | 订单主对象 | `sales_orders` 统一，新增 `channel` / `order_source`；单据性质用已有 `document_type_id` → `type_definitions.document_category`，**不新增 `order_type` 列** |
| 0.4 | 交付主对象 | `deliveries` 统一（已有 `doc_type`：销售/采购/退货/调拨），不建第二套发运单 |
| 0.5 | 库存主对象 | `inventory_balances` + `inventory_transactions` + `inventory_reservations` 统一，按渠道只改口径参数 |
| 0.6 | 履约主对象 | `fulfillment_orders` 升级为履约单头；`fulfillment_order_lines` **YAML 与表已存在**（`meta/schemas/fulfillment_order_line.yaml`、`generated_schema.sql`），本轮只补 `schedule_line_id` / `allocated_available_qty` 与索引，**不重建表**（v33 纠正） |
| 0.7 | 可用量口径 | `available = on_hand − 未过期预留 − 安全库存 − 冻结`；在途默认不计，按场景开关 |
| 0.8 | 寻源 | 新增“履约寻源决策”层，与 `fulfillment_routing_service`（工作流模板选择）解耦 |
| 0.9 | 退货 | **复用 `sales_orders`**：`document_category=return`（换货 `exchange`）+ `sales_order_lines.reference_line_id` 回指原行；两轴状态派生、三轴处置见 §6.6 |
| 0.10 | 自提 | `fulfillment_type=pickup` + 提货核销，不新建订单类型 |
| 0.11 | 差异表达 | 用 `channel × document_category × fulfillment_type × refund_mode` 四维配置矩阵，不用 nullable 字段堆叠 |
| 0.12 | 行业共识 | SAP 为“同一内核 + 单据类型配置 + 独立前台”；Oracle/Salesforce/D365/NetSuite/Manhattan/Shopify 均为统一事实层 |
| 0.13 | 实施顺序 | M0 元数据骨架 → M1 履约执行层 → M2 编排闸门 → M3 承诺与开票 → M4 逆向/门店 → M5 收尾；任务 T01–T30 见 §9.2。`fulfillment_order_lines` 为**已存在待补列**；`sales_order_billing_plan` 为**待建** |
| 0.14 | 退货状态 | 逆向物流（`reverse_status`）与退款（`refund_status`）分两轴；可退量含在途退货占用 |
| 0.15 | 退货处置 | 拆 `credit_action` / `inventory_disposition` / `replacement_action` 三个正交字段，不建组合枚举 |
| 0.16 | 执行锚点 | **销售实物执行 = `fulfillment_order_line`**；计划行只是承诺。服务执行 = `work_order`，采购收货执行 = `receipt_line`（视图），均不复用履约行 |
| 0.17 | 三层直接关系 | `sales_order_line` 1→N `sales_order_schedule`(承诺) 1→N `fulfillment_order_line`(执行) 1→N `delivery_line`(物理)；`delivery` 1→N `delivery_line` |
| 0.18 | 交付真源方向 | “哪条履约行发了多少”唯一真源 = `delivery_line.fulfillment_line_id`（**待建列**，`delivery_line.yaml` 当前无此字段；v471 可空新增 + 部分索引）；履约行 `shipment_id` 降级为“最近一次”展示缓存 |
| 0.19 | 开票计划 | 从 `sales_order_schedules(schedule_kind='billing')` 拆出为新对象 `sales_order_billing_plan`，**挂订单行**，纳入本轮（v472，历史代号 v465），与 v471（历史代号 v464）同批发布（§9.1） |

**一句话**：供应链**事实**只有一套，渠道差异用配置与扩展表表达；当前缺的是履约行、寻源决策、RMA 与可用量口径，而不是重建对象体系。

---

## 1. 研究范围与非目标

**范围**
- 三种渠道：B2B（合同/销售单）、零售门店（POS/自提/门店发货）、电商 B2C（网站/小程序/第三方平台）。
- 对象：销售订单、履约单、交付/发运、库存（余额/流水/预留）、寻源、退货、自提、价格快照。
- 结论形态：对象统一矩阵、目标架构、复用/扩展/新建清单、实施阶段与验收标准。

**非目标**
- 不设计电商前台页面、支付网关、营销系统。
- 不设计财务总账、税务申报、收入确认（沿用现有 L1/L2 财务边界）。
- 不评估是否采购 Oracle/Salesforce/SAP 产品（结论见 §2：只借模型，不接产品）。
- 不涉及 WMS 内部作业算法（波次、拣货路径已有实现）。

---

## 2. 行业研究综述

### 2.1 各厂商的统一方式

| 厂商 | 统一对象 | 差异表达 | 分离层 | 可借鉴 | 不建议照搬 |
|---|---|---|---|---|---|
| **SAP S/4HANA** | 销售凭证 + 交货单 + 物料凭证/库存 | 单据类型（OR/RE）、项目类别（TAN）、计划行类别、交货类型（LF/LR） | SAP Commerce Cloud 前台、CAR（零售 POS 数据）、OMS on BTP | 配置矩阵表达差异；POS 高频数据外置但库存事实回内核 | 单据类型 × 项目类别组合爆炸，配置过重 |
| **Oracle Fusion + Retail** | Fusion OM 通用订单编排；Retail OMS 行业层 | 订单类型、履约组织、寻源规则 | CX Commerce 前台；Retail 套件与 Fusion ERP 分层 | 通用 OM + 行业层叠加；Order Orchestration 按实时库存选址 | 套件重、实施周期长、许可按模块 |
| **Salesforce OMS** | `OrderSummary` / `FulfillmentOrder` / `ReturnOrder` | 订单摘要承载变更；履约单按地点/方式/收货人分组 | Commerce Cloud 前台 | 履约单分组口径；退货单独立对象；变更单聚合到订单摘要 | SaaS 依赖强、按订单量计费 |
| **Dynamics 365** | Commerce 与 SCM 共用销售订单/库存 | 销售订单类型、履约方式；DOM 统一选址 | Commerce Scale Unit/POS；跨法人用内部交易单 | DOM 规则化选址；跨法人通过内部采购/销售单 | 跨法人模型复杂度高 |
| **NetSuite** | 销售订单 + Item Fulfillment + 库存一套 | 订单类型、履行方式 | SuiteCommerce + POS（同库） | 前台与 ERP 同源，天然单库存账本 | 单账本在多法人/多币种下扩展受限 |
| **Manhattan Active** | ActiveOrder 统一订单/库存/承诺 | 履约规则、渠道策略 | ERP-agnostic，覆盖在 ERP 之上 | 承诺（Promise）与寻源一体化；门店与仓统一库存视图 | 不提供交易/财务内核，需与 ERP 配套 |
| **Shopify** | 一套 order/inventory/location，线上/POS/B2B 共用 | 市场/公司/地点维度 | 独立 B2B 店可分离库存 | 单一库存账本；门店即库存地点；全渠道路由 | 独立 B2B 店默认分离，需 ERP 同步，不适合作为统一事实源 |
| **Adobe Commerce** | 订单 + MSI 多源库存；B2B 模块共用订单模型 | 来源/库存源/公司账户 | 与 ERP 分离，需集成 | 多源库存（MSI）模型 | 与 ERP 双写，库存一致性成本高 |
| **IBM Sterling OMS** | 订单中枢 + 履约行 + 库存节点 | 参与方/角色、pipeline 状态、ship-complete | 寻源/出库/逆向多套 pipeline | 节点组与网络级预留；评分卡寻源；逆向履约一等公民 | 组织角色与状态机过重 |
| **Fluent Commerce** | Order → Item → Fulfilment | Sourcing Profile、履约选项 | 事件驱动 Workflow 引擎 | 声明式寻源策略与审计；拒绝履约行 | 规则代码化，治理成本高 |
| **中国电商 OMS（聚水潭/旺店通）** | 平台订单 + 系统订单 + 库存 | 平台状态映射、拆合单血缘、店铺锁库 | 平台专线（奇门/方舟）+ 开放平台 | 幂等键含店铺；多口径可用量；售后类型细分 | 私有枚举与魔法字段；平台状态当内部状态 |

### 2.2 三条行业结论

1. **事实层统一是共识**：没有一家头部产品为 B2B/零售/电商各建一套库存与交付事实。
2. **差异有两种表达**：SAP 用配置矩阵；Salesforce 用“订单摘要 + 变更单”；Oracle 用行业层叠加。三者都不复制库存。
3. **分离发生在应用层**：前台（Commerce）、承诺/编排（OMS）、分析（CAR/数仓）可以独立，但订单与库存的主数据必须唯一。

### 2.3 对我方的取舍

- 借 SAP 的**配置矩阵**（四维），不借其配置复杂度。
- 借 Salesforce 的**履约单分组口径**与**退货单据化**（退货拥有独立单据语义，但复用 `sales_orders` 载体，不单独建表，见 §0.9）。
- 借 Manhattan/NetSuite 的**单一库存账本 + 门店即地点**。
- 不接任何外部 OMS 产品：会形成双库存事实源，违背“事实唯一”原则。

### 2.4 Oracle Fusion 与 Dynamics 365 深入对照（阶段 A 输入）

#### 2.4.1 Oracle Fusion 的关键机制

| 机制 | 做法 | 对我们的含义 |
|---|---|---|
| **订单行 → 履约行** | 提交后把销售订单行转换为履约行，**一个订单行可转成多个履约行** | 证明 `fulfillment_order_lines` 是必需对象，不是可选项 |
| **编排过程** | 每个履约行分配一个 orchestration process，执行排程、预留库存、发运等任务 | 履约状态应按“行”监控；我们可用工作流承载，不必一行一流程实例 |
| **订单类型驱动** | `order type` / `order line type` 决定分配哪个编排过程 | 订单类型是配置入口，不是新表 |
| **排程与寻源** | 编排过程按订单管理员配置的供应商/仓库决定供货地点；复杂供给走 Supply Chain Orchestration（制造/采购/调拨/直运） | 寻源规则应与执行流程解耦（对应 SP3） |
| **预留** | 预留到子库存/货位；受批次控制与物料状态约束；物料状态为 “Disallows Sales Order Pick” 时不可拣 | 我们的“冻结/质检状态”应直接阻断可售，而不只是提示 |
| **ATP** | ATP 规则可按组织/子库存/物料配置；ATP = 现有量 + 供应 − 需求 | 可用量必须可配置口径，不能写死一个 SQL |

#### 2.4.2 Dynamics 365 的关键机制

| 机制 | 做法 | 对我们的含义 |
|---|---|---|
| **销售订单类型** | `Order type` 五个值：Journal（草稿）、Subscription（订阅）、Sales order、Return order、Item requirements | 只借 “标准/退货” 两类；Journal 用草稿状态表达；Subscription/Item requirements 暂不做 |
| **退货单** | 退货单自动分配 RMA 号；区分**物理退货**与**仅信用（credit only）**；公司间退货自动生成内部采购/销售退货链 | 我们的退货单（`sales_orders`，`document_category=return`）需加 `refund_mode`（physical / credit_only）；公司间退货暂不做 |
| **渠道库与总部库分离** | 渠道数据库独立，通过 CDX 同步；POS 交易先落渠道库，再经 P-0001 + 同步订单生成总部销售订单 | 前台可独立，但事实必须回主库；同步失败要有重试与错误队列（SP9） |
| **渠道侧确认号** | 总部订单生成前，POS 用确认号回查订单 | 幂等键要在“订单落主库前”就存在，不能等主键生成 |
| **POS 客户订单** | 支持自提、异地提货、送货；异步单据框架把库存单据从 POS 提交到总部 | 自提是履约方式，不是订单类型（对应 SP6） |
| **DOM** | 跨法人评估履约地点，必要时生成公司间采购/销售订单 | 寻源决策要保留“决策依据”；跨法人暂不做 |

#### 2.4.3 对阶段 A（SP0 / SP4）的直接输入

**SP0 配置与契约**
1. 字典最小集：`channel`（b2b / retail / ecommerce）、`document_category`（已有 standard / rush / return / credit_memo / debit_memo，新增 exchange）、`fulfillment_type`（delivery / pickup / ship_from_store）、`refund_mode`（physical / credit_only：是否物理收货）、`refund_channel`（original_payment / store_credit / none：退款去向，与 `refund_mode` 正交）。**不设独立 `order_type` 列**——单据性质走 `type_definitions.document_category`，自提是 `fulfillment_type` 而非订单类型。
2. 配置矩阵校验：只允许合法组合（如 `document_category=return|exchange` 才允许 `refund_mode` 非空；`fulfillment_type=pickup` 才允许提货核销）。
3. 幂等键：`tenant + order_source + source_order_no` 唯一；渠道确认号在订单落主库前即可查询。
4. 订单类型不照搬五个值：Journal 用草稿状态、Subscription 与 Item requirements 暂不纳入。
5. 迁移脚手架与 feature flag 必须支持“新增字段可空、存量不受影响”。

**SP4 库存可用量**
1. 可用量公式：`on_hand + inbound(可选) − 未过期预留 − safety_stock − frozen`。
2. `frozen` 与质量状态联动：质检冻结/待检状态直接阻断可售（对标 Oracle 的 “Disallows Sales Order Pick”）。
3. 预留粒度：地点/批次；规则配置粒度：`item × location`，需要时再加 segment。
4. 所有渠道调用同一可用量 API，禁止渠道各自拼 SQL。

#### 2.4.4 不建议照搬

- **Oracle 一行一编排实例**：我们按履约单/波次驱动即可，避免流程实例爆炸。
- **Dynamics 五类订单类型**：Subscription、Item requirements 超出当前范围，纳入会造成状态机分叉。
- **渠道独立事实库**：我们只做接入暂存与幂等，不做渠道侧库存/订单账本。
- **跨法人内部交易链**：当前单法人模型下不引入，避免复杂度。

### 2.5 Oracle Fusion 与 Dynamics 365 深入对照（阶段 B：SP1 / SP2 / SP3）

> 阶段 A 关注“订单行如何产生、可用量如何定义”；阶段 B 关注“订单从哪个口进、怎么拆成履约行、凭什么地点和多长时间承诺”。
> 本节只取与 SP1（订单统一入口）、SP2（履约行与拆单）、SP3（寻源与承诺）直接相关的机制。

#### 2.5.1 Oracle Fusion 的承诺与拆单机制

| 机制 | 做法 | 对我们的含义 |
|---|---|---|
| **两套规则对象分离** | **ATP 规则**挂 `item / organization / category`，管“能承诺多少”；**sourcing rule** 挂在 **assignment set** 上，管“从哪承诺” | SP3 必须拆成“承诺量规则”和“寻源规则”两个配置对象，不能塞进一张规则表 |
| **ATP 规则内含拆分阈值** | ATP 规则可定义**最小拆分数量（minimum split quantity）**：需求超过阈值但某仓不足时，先承诺该仓的最小量，再继续找下一个来源 | 拆单不是“有就全给、没有就不给”，而是可配置部分承诺；阈值是 SP3 的配置项 |
| **履约行拆分（fulfillment line split）** | 提交后按仓库可供量把一条订单行拆成多条履约行（例：需求 50，Denver 有 30、Seattle 有 40 → 拆 30 + 20） | 拆单发生在“订单行 → 履约行”这一步，拆的是履约行，不改销售订单行数量 |
| **拆分受编排过程约束** | 每个履约行独立分配 orchestration process（schedule → reserve → ship），状态按行推进 | 履约状态、预留、发运都挂在履约行上；订单行只保留业务意图 |
| **变更走 change order** | 履约过程中改数量/地点要走 **change order** 流程；**已发货的行不可修改**，只能走退货/新单 | SP2 必须定义“可改窗口”：未发货可改、已发货只能退补；不能允许直接 UPDATE 已履约行 |
| **REST API 支持拆分/更新** | 提供 REST 接口直接更新或拆分履约行，供外部系统补做拆单 | 我们对外接口也应把“拆行”作为显式动作暴露，而不是让调用方自己建多条履约单 |

**要点**：Oracle 的拆单 = “ATP 规则给阈值 + sourcing 给来源 + 系统按可供量拆履约行 + 变更走 change order”。销售订单行本身不被撕碎。

#### 2.5.2 Dynamics 365 的承诺与寻源机制

| 机制 | 做法 | 对我们的含义 |
|---|---|---|
| **交付日期控制四法** | `Sales lead time`（固定提前期）/ `ATP`（可承诺量）/ `ATP + 出库余量` / `CTP`（可承诺产能），按订单类型或物料配置 | 承诺方法必须可配置，且允许不同渠道/物料用不同方法（SP3 配置入口） |
| **ATP 口径** | ATP = 未承诺库存 + 提前期 + 计划入库 − 计划出库 | 与 SP4 的“交易可用量”不同：Dynamics 的 ATP 已含计划供应，属于“承诺视角”；我们阶段 B 先只用交易可用量，计划量留给 SP10 |
| **最早发货/收货日** | 按选定方法 + 运输天数倒推，算出最早发货日与最早收货日 | 承诺输出不能只给“有/无”，要给“最早可发/最早可到”两个日期 |
| **CTP** | 由 Planning Optimization 计算产能可承诺量，适用于制造件 | 阶段 B 不做 CTP；仅保留“承诺方法可扩展”的接口形状 |
| **DOM 履约组** | `fulfillment group` 定义候选仓/店集合；成本因子含运费、操作费、公司间调拨费 | SP3 的候选地点是“组”而不是全网扫描；评分因子可配置，先只用运费+距离 |
| **DOM 分派结果** | 输出 **完全分派 / 部分分派 / 未分派**，并给出“是否拆行、拆出几条履约行” | 拆单与寻源是同一个决策的输出：一次决策同时决定“从哪、拆不拆、拆几条” |
| **跨法人履约** | 候选地点跨法人时，自动生成公司间采购/销售订单 | 阶段 B 不引入；候选组先限制在同一法人内 |

**要点**：Dynamics 的拆单 = “承诺方法算出日期 + DOM 在履约组内评分 + 输出部分/完全分派与拆行结果”。拆单是寻源决策的副产物，不是独立步骤。

#### 2.5.3 两家对比与对 SP1 / SP2 / SP3 的输入

| 维度 | Oracle Fusion | Dynamics 365 | 我们的取舍 |
|---|---|---|---|
| 承诺量来源 | ATP 规则（item/org/category） | ATP / CTP / lead time 四选一 | 规则挂 `item × location`，方法可配置，先只实现 ATP |
| 寻源配置 | sourcing rule + assignment set | fulfillment group + 成本因子 | 用“寻源组 + 评分因子”，组内候选地点 |
| 拆单触发 | ATP 最小拆分数量 + 可供量 | DOM 部分分派结果 | 一条订单行可拆多条履约行，阈值可配 |
| 拆单对象 | 拆履约行，不动订单行 | 拆履约行，输出拆行数 | 同：拆履约行，订单行保留原数量 |
| 变更边界 | change order，已发货不可改 | 发货后走退货/新单 | 定义可改窗口，已发货只退补 |
| 日期输出 | 承诺日期 | 最早发货日 + 最早收货日 | 两个日期都输出 |
| 跨法人 | Supply Chain Orchestration | 自动生成公司间单据 | 阶段 B 不做 |

**对 SP1（订单统一入口）的输入**
1. 入口只做“接收 + 校验 + 幂等 + 落统一订单”，不做拆单与寻源。
2. 幂等键 `tenant + order_source + source_order_no` 在落库前即可查询（沿用 §2.4.3）。
3. 入口需保留 `source_order_no` 与渠道确认号，供渠道侧回查。

**对 SP2（履约行与拆单）的输入**
1. 启用**已存在**的 `fulfillment_order_lines`（本轮补 `schedule_line_id` / `allocated_available_qty`），一条订单行对应 1..N 条履约行。
2. 拆单结果必须记录：拆分原因（库存不足 / 多地点 / 部分承诺）、原订单行号、拆出数量。
3. 变更边界：未发货可改（走 change 流程并留痕）；已发货不可改，只能退货或新建补单。
4. 拆行是显式动作，提供接口/服务方法，不允许调用方直接插多条履约单绕过校验。

**对 SP3（寻源与承诺）的输入**
1. 配置对象拆两个：**承诺规则**（`item × location` 的可用量口径与最小拆分阈值）与**寻源规则**（寻源组 + 评分因子 + 候选地点）。
2. 寻源输出三态：完全分派 / 部分分派 / 未分派；部分分派时给出拆行建议。
3. 承诺输出两个日期：最早发货日、最早收货日（按运输天数倒推）。
4. 阶段 B 承诺量只取 SP4 交易可用量；计划供应（inbound/未来桶）留到 SP10 接入。

#### 2.5.4 不建议照搬

- **Oracle 的 assignment set 全量模型**：我们只有单法人、少量地点，用“寻源组”即可，不引入 assignment set 的多层优先级体系。
- **Dynamics 的 CTP**：依赖产能计划引擎，超出阶段 B 范围。
- **Dynamics 的 ATP 含计划出入**：会让“交易承诺”与“计划”混层，违背 §6.3.1 的两层可用量边界；计划量只经 SP10 以只读接口进入。
- **跨法人自动生成公司间单据**：单法人模型下无意义。
- **发货后仍允许改履约行**：会造成库存与交付对不上；统一为“已发货只退补”。

### 2.6 订单履约执行深入对照（SP2 / SP5 / SP6 / SP8）

> 本节只研究“订单进入履约之后怎么执行”：流程与状态、挂起、部分履约、发运/交付、变更取消、退货、异常。
> **ATP / 可承诺量按用户决定作为独立专题后续单独立项**，本节不展开。

#### 2.6.1 Oracle Fusion 的履约执行机制

| 机制 | 具体做法 | 对我们的含义 |
|---|---|---|
| **编排过程三层** | 编排过程 = 流程定义 → 流程实例 → 任务实例；任务类型含 Schedule / Reservation / Shipment / Invoice / Return，步骤可串行、条件分支后 Merge 汇合 | SP2：建“流程模板—实例—任务”三层事实，任务可插拔；不做一行一重型流程 |
| **流程分配** | 按订单行属性（常按 Order Line Type）选编排过程，规则有 Elsewhere 兜底；修订后不可换流程 | SP1/SP6：按渠道 + 行类型选执行模板，自提/门店发货是模板差异 |
| **履约行状态** | Not Started → Scheduled → Shipped → Awaiting Billing → Billed → Closed；另有 Awaiting Shipping、Canceled | SP2：状态 + 时间戳入事实层，只追加不覆盖 |
| **状态汇总** | 订单行 Open / Partial / Closed / Canceled 由履约行汇总；订单头取“推进最远”的履约行状态 | SP1/SP2：头/行状态做派生投影，不单独写 |
| **Hold** | 分 Generic（任一步骤）、Service（指定任务）、System（如信用检查）；作用域为订单头/行/任务，拆分行继承；释放需原因，取消流程自动释放 | SP2/SP8：hold 是独立事实（来源/原因/作用域），不塞进订单状态机 |
| **拆单** | 按仓库、替代料、日期自动拆；手工拆需先 unschedule；拆出履约行独立推进，流程状态按拆分优先级取最高 | SP2：拆行保留父子与原行引用，拆分后独立推进 |
| **变更/取消** | 修订生成新版本；change order 用补偿模式取消/重跑已执行步骤；已接账单不可改行；整行取消 qty=0，部分取消把 ordered qty 设为已发量 | SP1/SP2：版本链 + 补偿事件，禁止原地更新 |
| **发运与交付** | shipment 按 ship-from/to 分组、可跨订单，Open → Confirmed → Closed；packing unit 可多层（item→箱→托盘）；Ship Confirm 生成装箱单/BOL/发票，同时更新库存与订单并转 Awaiting Billing | SP2/SP6：发运确认是执行事实边界，发运、装箱、库存流水、履约事件共用同一事务号 |
| **退货履约** | 基于已履约/关闭原单或 unreferenced return；类型含取消项、仅退款、退款并退货，提交后不可改；RMA 自动建收货，收货→检验→合格上架/不合格维修报废→贷项 | SP5：退货复用逆向履约行，处置与退款是独立事件 |
| **异常与恢复** | 未分配流程、流程未启动、任务失败、调用下游失败；按订单 → 流程 → 任务逐级恢复；另有 Assign Lines to Process、Recover Errors | SP8：异常事实含错误码/重试次数/恢复轨迹；区分可恢复错误与业务异常 |
| **集成通道** | REST Order Hub（拆行/改排程）、Shipment Transaction Requests、FBDI 导入订单、OIC 适配器 | SP1/SP2/SP5/SP6：REST + 批量双通道，回传闭环 |

**要点**：Oracle 的履约 = “流程模板驱动任务 + 履约行状态为事实 + hold 独立 + 发运确认一次落齐 + 变更走版本补偿”。

#### 2.6.2 Dynamics 365 的履约执行机制

| 机制 | 具体做法 | 对我们的含义 |
|---|---|---|
| **双状态轴** | 订单头 `Status`（Open / Delivered / Invoiced / Canceled）与单据 `Document status`（Confirmation / Picking list / Packing slip / Invoice）并行，不互相推导 | SP2：履约行状态机必须独立于订单头状态，禁止单状态轴 |
| **门店行状态** | Pending / Accepted / Picking / Picked / Packed / Partially invoiced / Invoiced / Rejected；POS→HQ 会把 Picking 折叠为“Order processing”、Packed 折叠为 Delivered | SP2/SP6：部分数量状态必须落行级，且保留原始状态 |
| **总部履约流** | 确认 → 拣货单（不扣库存）→ 装箱单（扣库存）→ 发票；WMS 路径为 Release to warehouse → Wave/Work → 发运确认 → 后台装箱单过账（两级） | SP2/SP8：库存扣减时点做成策略参数；发运确认 ≠ 过账完成 |
| **门店与 POS** | 统一履约工作区按 All / Store pickup / Ship from store 过滤；操作 Accept / Pick / Pack / Ship / Pick up / Reject；未接受前 HQ 可改派 | SP6：门店操作抽象为不可变命令流；改派需在接单前 |
| **自提（BOPIS）** | 整单载入交易，选中行全量提货、其他行数量置 0，收款并开票；部分提货持续显示未完成；提错只能退货 | SP6：自提需要“可提数量”+ 提货核销记录 |
| **门店发货** | 订单头/行指定门店仓库；Ship 直接开票、不收款；ship-to-store 表示到其他门店自提 | SP6：门店侧把打包/发运/开票折叠成一个动作，事实层必须拆开 |
| **异步框架与 CDX** | 异步单据框架只覆盖门店库存单据（入库/出库/盘点/调整/移库）；订单靠 Synchronize orders 作业，状态 Succeeded/Failed，失败写 Order error details | SP8：订单同步错误要有明细与按单重试；不复用库存单据框架做订单总线 |
| **Hold** | 自定义 hold code，可配“是否移除库存预留”；挂订单头或行；Clear hold / Clear and submit / Clear and modify；`Do not process` 阻断放行；欺诈/信用自动 hold 需手动释放 | SP8：hold 是“阻断执行”标记，不与状态机耦合；释放留操作人/原因/影响范围 |
| **取消/部分履约/拆分** | POS 仅支持整单取消；仅未拣未包可 Reject；可多次 Pick/Pack/Ship；部分发运后订单头仍 Open，装箱单按站点或地址拆多张；DOM 输出完全/部分/未分派 + 是否拆行 + DOM status，拒绝行可重派 | SP1/SP2：取消能力按渠道声明；拆单是分派结果，不是新订单；头与履约进度解耦 |
| **退货** | POS 可按 Receipt/Order/Channel reference/Invoice 搜索，`Available to return` 控可退量；支持无收据退货；HQ 退货单（RMA）→ 检验 → 处置 → 装箱单/贷项；处置枚举 Credit / Credit only / Scrap / Replace and credit / Replace and scrap / Return to customer | SP5：可退数量、原因、退款策略三项必备；处置建模为枚举 |
| **过账与异常** | 对账单按 Started/Marked/Calculated 分步推进，单张失败可回退重试且不阻断其他；WMS 装箱单后台状态 None/Queued/Error | SP8：过账是分步可重试状态机；区分“业务完成”与“账务完成” |

**要点**：Dynamics 的履约 = “头状态/单据状态/行状态三轴并行 + 单据驱动 + 部分履约保持头 Open + hold 阻断执行 + 退货处置枚举”。

#### 2.6.3 两家对比与对 SP2 / SP5 / SP6 / SP8 的输入

| 维度 | Oracle Fusion | Dynamics 365 | 我们的取舍 |
|---|---|---|---|
| 状态模型 | 履约行状态为主，头/行派生 | 头状态 + 单据状态 + 行状态三轴 | 履约行状态为事实，头/行派生；单据状态独立轴 |
| 流程驱动 | 编排过程三层（定义/实例/任务） | 单据流 + HQ/POS 履约工作区 | 轻量流程模板 + 任务实例，不做重型排程引擎 |
| 挂起 | 绑定步骤/服务的 hold | 独立 hold code + Do not process | 独立 hold 事实 + 作用域，不进状态机 |
| 发运边界 | Ship Confirm 一次落齐发运/装箱/库存/事件 | 发运确认与后台过账分两级 | 发运确认与账务过账分离，两者都留状态 |
| 部分履约 | 拆履约行独立推进 | 订单头保持 Open，行级数量推进 | 订单头与履约进度解耦，行级有已发/欠量 |
| 变更 | 版本 + 补偿重跑 | 可改单、拒绝后重派 | 版本链 + 补偿事件；已发运/已开票只退补 |
| 退货 | 反向销售订单 + RMA 单一链路 | RMA 与负行销售订单双轨 | 统一退货单 + 处置枚举，不做双轨 |
| 异常 | 订单→流程→任务逐级恢复 | 单据后状态可重试、错误明细 | 异常事实（错误码/重试/报文）+ 分步重试 |

**对 SP2（履约行与拆单）的输入**
1. 履约行状态机固定值 + 每个状态的时间戳；订单头/行状态为派生投影，不单独写。
2. 流程模板采用“定义—实例—任务”三层，按渠道 + 行类型选择；任务类型最小集：排程、预留、发运、开票、退货。
3. Hold 独立事实：`hold_code`、来源（人工/规则/系统）、原因、作用域（头/行/任务/包裹组）、释放人/时间。
4. 部分履约：行级维护 `ordered / fulfilled / shipped / backordered / canceled` 数量，订单头不因部分发运关闭。
5. 变更边界：版本链 + 补偿事件；已发运/已开票不可原地修改。

**对 SP5（退货与逆向）的输入**
1. 统一退货单 + RMA，复用逆向履约行；来源支持“原单引用”与“无单退货”。
2. 退货类型最小集：取消项 / 仅退款 / 退款并退货；叠加 `physical` vs `credit_only`（沿用 §2.4.3）。
3. 处置不建组合枚举：拆 `credit_action`（credit / no_credit）、`inventory_disposition`（restock / scrap / repair / return_to_vendor / return_to_customer / none）、`replacement_action`（none / replace）三个正交字段；Dynamics 的 6 个处置码是其组合投影（§6.6.5）。
4. 可退数量计算、退货原因码、退款策略三项独立配置；退货单可设置有效期。

**对 SP6（全渠道履约体验）的输入**
1. 门店履约命令流：`accept / pick / pack / ship / pickup / reject`，未接单前允许改派。
2. 自提需要“可提数量”+ 提货核销记录；部分提货保持未完成，不做整单核销。
3. 门店发货与开票解耦，不照搬 Dynamics 的“Ship 即开票”折叠。
4. 包裹/装箱：`handling_units` 支持多层（商品→箱→托盘），包裹与运单号绑定到履约行。

**对 SP8（异常与可观测）的输入**
1. 异常事实：错误码、来源步骤、重试次数、原始报文；区分“可恢复错误”与“业务异常”。
2. 恢复轨迹：按履约单 → 任务逐级重试；单张失败不阻断其他单据。
3. 两级状态可观测：发运确认与账务过账分别有状态与时间戳。
4. 指标从履约行状态时间戳计算：履约时效、拆单率、部分履约率、退货率、异常重试率。

#### 2.6.4 不建议照搬

- **Oracle 的可配置状态规则 + sequence 大引擎**：我们用固定状态 + 派生投影即可。
- **Oracle 的 compensation pattern 全套**：简化为领域事件 + 幂等重放。
- **Oracle 的 lead time / jeopardy 排程计划引擎**：超出当前范围。
- **Dynamics 渠道库 + CDX + Async Service 边缘复制拓扑**：统一事实层不需要。
- **Dynamics 把 POS 行状态折叠映射（Packed→Delivered、Ship→Invoiced）**：会丢失语义，禁止。
- **RMA 与负行销售订单双轨并存**：会造成对账口径分裂。
- **把对账单、收据模板、info code 纳入事实层主模型**：属于零售财务/收据个性化层。

#### 2.6.5 退货执行细化：Oracle Fusion vs Dynamics 365

> 本节把 §2.6.1 / §2.6.2 中“退货履约”一行展开，只取 SP5 需要的字段与规则；不涉及退款结算（L1）、客服工单。
> 来源：Oracle Fusion《Return Sales Orders》《Receive Returned Items》、Oracle Retail OMS《Managing Returns》《Return Order Line》、Dynamics 365《销售退货》。

**A. 可退量口径：必须扣减“在途退货”**

| 厂商 | 做法 | 结论 |
|---|---|---|
| Oracle Fusion | 可退量 = 原订单行数量 − **所有历史退货数量**；已发起但未完成的退货同样占用，不能重复发起（文档示例：10 − 6 − 1 = 3） | 占用发生在“退货行创建/批准”，不是“收货后” |
| Dynamics 365 | 用“查找销售订单”建退货行，校验不超过已开票售出数量；RMA 头有 Deadline（创建日 + 有效期），过期不可退 | 可退量还受时间窗约束 |

→ 我们的口径：`qty_returnable = qty_shipped − Σ(非取消/非拒绝退货行的 qty_authorized)`；`valid_until` 由 SP0 配置的有效期生成。**不能只用 `qty_received` 扣减**，否则并发退货会超退。

**B. 退货单形态**

| 维度 | Oracle Fusion | Dynamics 365 |
|---|---|---|
| 单据 | 退货销售订单（引用原单） | RMA = `order_type=Return order` 的销售订单 |
| 无原单 | 支持 unreferenced return（账单类/无发货项） | 支持，行可手工录入或引用原销售订单行 |
| 拆行 | 不允许手工拆；Receiving 回传实收量后由系统拆成“实收行 + 未到行” | 到达登记/检验可拆，拆到达行必须同步拆退货行并生成新批次 |
| 可退前提 | 原订单行已 fulfilled/closed；物料在 PIM 标记可退；配置物料必须整件退 | 行引用原发票/销售行，校验不超已售数量 |

→ 我们的口径：单一退货单据（`sales_orders(document_category=return)`，`source_order_id` 可空）；**拆行由“实收量”驱动，系统执行，禁止用户手工拆**；可退前提校验放在服务层。

**C. 退货动作与处置：两套枚举必须正交拆解**

- Oracle 的 Return Type 只有三值：`Cancel the Item`（未发运，取消）/ `Return for Credit`（只退款、不收货）/ `Return for Credit and Return Item`（退款并退货）。
- Dynamics 的处置码有六个：`Credit only` / `Credit` / `Replace and credit` / `Replace and scrap` / `Return to customer` / `Scrap`，每个处置码绑定一个内置处置动作，并决定财务影响、库存去向、是否发替换。
- 两者维度不同：Oracle 描述“退什么、退不退钱”，Dynamics 描述“钱怎么处理、货怎么处理、是否换货”。直接合并会得到 6×3 的组合枚举，必然发散。

→ 我们的口径（详见 §6.6.5）：拆成三字段——`credit_action`、`inventory_disposition`、`replacement_action`。Dynamics 六码 = 三字段的组合投影；Oracle 三 Type = `refund_mode` + 是否进入收货路径的投影。

**D. 收货、检验与处置时点**

| 环节 | Oracle Fusion | Dynamics 365 | 我们的取舍 |
|---|---|---|---|
| 收货 | Return Receipt 任务跟踪“待收货”；Receiving 实收后回传并拆行 | 到达登记 → 可选检验单 → 装箱单过账才真正改库存 | 收货只登记数量，不改库存 |
| 检验 | 退货行进入收货流程，可配置检验 | 检验/隔离中不可指定或修改处置码；检验完成才定处置 | 检验要求由物料 / `return_eligibility_rules` 派生（不建 `inspection_required` 列）+ 隔离库位；检验前不锁处置 |
| 处置 | 收货后按处置执行（回库/报废等） | 处置码在到达/检验时赋值；装箱单过账执行 | 处置执行单独过账，生成退货交付单 + 库存流水 |
| 部分数量 | 实收 6 / 应收 10 → 拆成 6 与 4 两行，4 行 pending | 部分退货按“退货行”判定；未齐可暂存等待或部分过账 | 部分收货必拆行，不覆盖原行；未到部分可等、可取消、可过期 |

**E. 原因码、费用与有效期**

- Dynamics：原因码用户自定义、可分组、可随时修改；原因码可自动带费用（挂头），处置码可自动带费用（挂行）；负费用表示退款加项；原因码变更不会删除已生成费用。
- Oracle Retail：Return Reason 与 Exchange Reason 二选一或混用；处置码有系统默认值。

→ 我们的口径：`reason_code` / `reason_group` / `return_valid_days` / `restocking_fee_rule` 全部进 SP0 配置，代码不写死枚举；退货行落 `return_reason`，费用并入 `gross_amount` / `net_amount` 快照计算（不建独立 `charge_amount` 列）；**变更原因码不隐式改费用，必须显式重算**（避免 Dynamics 那种隐式副作用）。

**F. 换货时点**

- Dynamics 两种：**提前换货**（先发替换单，后收回退货；之后不能再选 replace 处置）与**按处置码换货**（生成装箱单时创建替换销售订单）。替换单是独立销售订单，可改可删。
- Oracle：退货行与替换行同属退货/换货流程，替换物料可不同于原物料。

→ 我们的口径：`exchange_mode = advance | after_receipt` 配置化；替换单是独立 `sales_orders(document_category=exchange)`，用 `replacement_of_order_id` 引用退货单、`exchange_mode` 标记时点；同一退货行只允许一种时点，切换需取消重建。

**G. 退款与单据关闭**

- Dynamics：仅退款流程“创建退货单 → 直接生成贷项 → 关闭”，不经过收货；实物退货需装箱单 + 发票（可跳过装箱单但相应动作延到开票时执行）。
- Oracle：退货订单有独立的 Invoice 任务，收货与开票两条任务线并行推进。

→ 我们的口径：退款不建独立单据，`refund_status` 只反映进度；金额由退货行 `gross_amount` / `net_amount` 负号快照汇总派生；贷项**不落 `credit_note_id`**，由退货行 `reference_line_id` + L1 贷项反查；`credit_only` 允许 `authorized → closed` 无收货关闭。

**H. 对 SP5 的输入（汇总）**

1. 两轴状态：`reverse_status`（逆向物流）+ `refund_status`（财务），禁止单状态混载。
2. 可退量含在途占用，`qty_authorized` 即占用，取消/过期/全拒释放。
3. 处置三字段正交，不建组合枚举，不扩 `disposition` 单字段。
4. 部分收货由系统拆行；检验/隔离决定处置，收货本身不改库存。
5. 换货时点配置化，替换单是独立事实。
6. 原因码、费用规则、有效期全部配置在 SP0。
7. 贷项不落 `credit_note_id`，由退货行 `reference_line_id` + L1 贷项反查；退款不建独立单。

**不建议照搬**：Dynamics 把 RMA 建成“负行销售订单”会污染订单金额口径（我们复用销售订单，但用 `document_category` 分离方向、行数量保持为正）；Oracle 把整行数量送 Receiving 再回传拆行（我们直接按实收量拆）；Dynamics 的 6 个处置码 + 费用自动叠加（我们用正交字段 + 显式重算）。

### 2.7 第一、二部分综合结论与术语对齐

> 本节不是新研究，而是把 §2.4（阶段 A）、§2.5（阶段 B 入口/拆单/寻源）、§2.6（履约执行）三节做一次横向核对，确保口径一致、术语不漂移。

#### 2.7.1 统一 vs 分叉：对象归属总表

| 层 | 对象 | 归属 | 说明 |
|---|---|---|---|
| 事实层（统一） | 销售订单头/行、履约单/行、交付/发运、库存余额/流水、预留、退货单、价格快照 | 统一 | 所有渠道共用同一套表与口径 |
| 策略层（分叉） | 渠道、订单类型/行类型、承诺规则、寻源组、履约流程模板、促销、支付、退货规则、异常策略 | 配置 | 差异用配置表达，不建第二套事实表 |

#### 2.7.2 机制 → 子项目映射

| 机制 | Oracle Fusion | Dynamics 365 | 落地子项目 |
|---|---|---|---|
| 订单多入口 | Order Import / FBDI / REST | 渠道库 + Synchronize orders | SP1 |
| 订单行 → 履约行 | orchestration process | sales order line → fulfillment | SP2 |
| 拆单 | fulfillment line split | DOM `Split` + 部分分派 | SP2 / SP3 |
| 承诺 | ATP rule + 最小拆分数量 | 交付日期控制四法 | SP3（ATP 算法独立专题） |
| 寻源 | sourcing rule / assignment set | fulfillment group + 成本因子 | SP3 |
| 预留 | reservation task | inventory reservation | SP4 |
| 发运/交付 | shipment + packing unit + ship confirm | picking / packing / ship | SP6 |
| 退货 | return order + RMA | RMA + 负行销售订单 | SP5 |
| 挂起/异常 | holds + exceptions | hold codes + order errors | SP8 |
| 计划供应 | GOP / SCP | Planning Optimization / CTP | SP10（触发后） |

#### 2.7.3 术语统一（避免同词异义）

| 术语 | 本 spec 定义 | 禁止混用 |
|---|---|---|
| 订单行 | 客户业务意图，承载价格与原始数量 | 不承载执行状态 |
| 计划行 | `sales_order_schedule`，订单行下的**承诺层**（日期、数量、地点） | 不承载 allocated / picking / shipped |
| 履约行 | 可独立分配/发运/核销的最小执行单位 | 不等于包裹，也不等于计划行 |
| 交付行 | `delivery_line`，物理移动事实的最小行 | 不等于履约行；一条履约行可对应多条交付行 |
| 开票计划 | 行级金额分摊计划（里程碑 / 比例），挂订单行 | 不等于发票，也不等于应收期次 |
| 分配/预占 | 锁定库存数量（写预留） | 与“分派”区分 |
| 分派 | 选择从哪个地点履约 | 不等于预留 |
| 承诺 | 对客户的数量与日期应答 | 不等于预留 |
| 拆单 | 订单行 → 多条履约行 | 不产生新销售订单 |
| 欠量 | 未承诺/待补数量 | 不等于取消 |
| 挂起 | 阻断执行事件的标记 | 不改变状态机状态 |
| 处置 | 退货商品的去向 | 不等于退款 |

#### 2.7.4 交叉核对结论

- **一致点**：两家都“拆履约行不改订单行”；都把 hold 独立于状态；都区分物理退货与仅退款。已固化为 §6.2 字段契约（§6.2 不变量 3、F 表、状态机守卫）。
- **差异点 1**：Oracle 发运确认一次落齐库存与单据，Dynamics 发运确认与后台过账分两级。→ §6.2 用 `shipped_at` 与账务过账状态分开记录，两者都能表达。
- **差异点 2**：Dynamics 部分发运后订单头仍 `Open`，Oracle 头状态取推进最远的履约行。→ §6.2 采用“头状态派生规则”，不单独写头状态，两种口径可映射。
- **边界确认**：ATP/CTP 公式、DOM 评分算法、跨法人内部单据均不在第一部分（阶段 A）与第二部分落地；SP3 只定义配置形状与输出，SP10 独立立项。
- **发现的缺口（列入各子项目待细化项）**：
  1. ~~SP2 尚未定义“履约行 ↔ 包裹/运单”的多对多约束~~（**v2 已定**：由 `delivery_line.fulfillment_line_id` 承载，1 履约行 : N 交付行；包裹用 `handling_units`，`packing_unit_id` 仅保留为“最近一次装箱”的单值缓存）。
  2. SP5 尚未定义“退货行 → 原履约行”的引用规则与部分退货分摊。
  3. SP8 尚未定义异常码字典与两级过账状态枚举。
  4. SP0 尚未定义承诺规则、寻源组、履约流程模板三类配置对象的最小字段。

#### 2.7.5 对 §13 子项目规划的修订建议

- **SP0**：新增三类配置对象——承诺规则（`item × location` + 最小拆分阈值）、寻源组（候选地点 + 评分因子）、履约流程模板（任务序列）。
- **SP2**：出口标准新增“行级数量不变式 + 状态机 + hold 作用域 + 头状态派生”四项验收。
- **SP3**：出口标准新增“三态分派结果 + 双日期输出”；ATP/CTP 算法单独立项，不阻塞 SP3。
- **SP5**：出口标准新增“处置枚举 + 可退数量口径 + 部分退货分摊”。
- **SP8**：出口标准新增“异常事实（错误码/重试/报文）+ 发运与过账两级状态”。

#### 2.7.6 执行锚点：ERP 两层 vs OMS 三层（选型依据）

| 形态 | 代表产品 | 链路 | 承诺与执行是否分层 |
|---|---|---|---|
| ERP 两层 | SAP | SO item → schedule line → outbound delivery item → warehouse task | 否（schedule line 兼作执行队列） |
| ERP 两层 | Dynamics 365 | SO line → delivery schedule → warehouse work / packing slip | 否 |
| ERP 两层 | NetSuite | SO line → item fulfillment | 否 |
| OMS 三层 | Oracle Fusion OM | order line → **fulfillment line**（`DOO_FULFILL_LINES_ALL`）→ shipment line | 部分（承诺量在订单行，调度属性在履约行；无独立计划行） |
| OMS 三层 | Salesforce OMS | OrderItem → **FulfillmentOrder / FulfillmentOrderLineItem** → Shipment / ShipmentItem | 是 |
| OMS 三层 | Shopify | Order line item → **FulfillmentOrderLineItem** → Fulfillment | 是 |
| OMS 三层 | Fluent / Manhattan | order → **fulfilment line** → shipment / consignment | 是 |

**结论**

1. SAP 不需要独立履约行的前提有二：它的 schedule line 是**纯交货语义**的执行队列；且没有跨订单履约单头。我方的 `sales_order_schedules` 同时承载 `delivery / billing / service` 三种 kind，不能直接复用为执行队列。
2. 我方已有 `fulfillment_orders` 跨订单分组头，属于 OMS 形态。退回 ERP 两层会丢失行级执行粒度（拆行、欠量、取消、多仓并发）。
3. 因此固定三层：**计划行 = 承诺、履约行 = 执行、交付行 = 物理**。二次深入（逐维度对照、硬场景穿透、量化代价、反方论点与边界条件）见 §2.7.7。

**计划行不能作为执行锚点的四条结构性理由**

| # | 理由 | 证据 |
|---|---|---|
| 1 | 父级是 `sales_order`，行级层级被压平，无法作为“行下可拆子行”的父 | `hierarchy.parent_field: order_id`，经 `line_id` 指向订单行 |
| 2 | 只有一个数量字段，无 allocated / shipped / backordered / cancelled | 仅 `promised_qty` |
| 3 | 状态只有四态，无 picking / packed / shipped | `planned / confirmed / completed / cancelled` |
| 4 | 三种 kind 混用，加执行状态会污染开票与服务链路 | `schedule_kind = delivery / billing / service` |

#### 2.7.7 二次深入：履约单/行 vs SAP 计划行模式（优缺点、代价与边界）

##### 2.7.7.1 先校准“SAP 模式”到底是什么

SAP SD 的相关实体是：销售订单头 `VBAK` → 行 `VBAP` → **计划行 `VBEP`** → 外向交付单 `LIKP/LIPS` → 发票 `VBRK/VBRP`。**SAP 没有“履约单/履约行”实体**，但这不等于它没有执行层，而是把执行层拆散在三处：

| 执行职能 | SAP 落点 | 是否持久化对象 |
|---|---|---|
| 承诺数量/日期 | 计划行 `VBEP` 的 confirmed qty / confirmed date（ATP 结果） | 是 |
| 分配与拆单决策 | Delivery Due List（VL10）+ Delivery Split（按 plant / route / shipping point / 重量体积 / 日期） | **否，只留交付单结果与日志** |
| 欠量重分配 | S/4HANA Backorder Processing（BOP）+ confirmation strategy | **否，批处理作业结果** |
| 仓内执行 | WM / EWM 波次、拣货任务、处理单元 | 是（物流域对象） |
| 交付物理事实 | 交付单行 `LIPS` | 是 |

**核心洞察**：SAP 把“分配决策”藏在批处理结果里，交付单只是结果；OMS 把“分配决策”提升为一等公民（履约行）。所以两种模式的真正差异不是“有没有执行层”，而是：

> **分配/拆单/改派这个决策，是持久化、可追溯、可重派的实体（履约行），还是批处理的一次性副作用（SAP 交付单 + 日志）。**

补充校准：SAP 自己在全渠道产品线里也补了这一层——BTP 的 Order Management Foundation 有 Fulfillment 实体，Commerce Cloud 用 consignment 作履约单元。**这说明“ERP 两层在纯发货场景够用，在跨渠道编排场景不够用”是行业共识，不是我们的臆断。**

##### 2.7.7.2 逐维度对照

| # | 维度 | SAP（计划行 + 交付单） | 我方（计划行 + 履约行 + 交付行） | 差异性质 |
|---|---|---|---|---|
| 1 | 分配决策落点 | 批处理结果，无行对象 | 履约行，带拆单原因 / 寻源依据 | **我方核心优势** |
| 2 | 对象与语义 | 少一层，计划行兼执行队列 | 多一层，承诺/执行/物理分离 | SAP 简洁，我方清晰 |
| 3 | 拆单 / 部分履约 | Delivery Split 按 plant/route/重量；拆分原因只进日志 | 一个计划行 → N 履约行，行级拆单原因可查 | 我方可追溯 |
| 4 | 欠量 / backorder | BOP 异步重分配，过程在作业日志 | 履约行逐行状态推进，事件可订阅 | 我方实时可观测 |
| 5 | 多仓并发 | ATP 在计划行，跨仓竞争靠批处理串行 | 履约行即分配单元，可按行加锁/预留 | 我方并发语义更清晰 |
| 6 | 改单 / 取消 | 已建交付后改单要 delivery block / reject reason / 反向流程 | 履约行独立取消/重派，订单行不动 | 我方更灵活 |
| 7 | 中间状态 | allocated/picking 散在 WM/EWM，无统一履约进度 | 一套履约状态机回卷订单头/行 | 我方统一 |
| 8 | 跨渠道（BOPIS/门店发/直发） | 经典 SD 不适配，要 OMF/Commerce 补 | 单模型覆盖 | 我方原生 |
| 9 | 退货 | 退货交付 + 贷项，与正向对象不对称 | 退货单独立，交付复用 `deliveries` | 我方对称 |
| 10 | 服务 / 订阅 | 走 item category / CS，不走交付 | 走 `work_order`，不走履约行 | 双方都需分域 |
| 11 | 数据量 | 计划行 + 交付行 | 再多一层履约行（约 +50% 行数） | **我方成本** |
| 12 | 写入与锁 | 交付 due list 批量写，实时性差但锁冲突少 | 多一次创建 + 状态推进，需唯一写入口 + 乐观锁 | **我方成本** |
| 13 | 查询深度 | 订单→计划→交付→物流，4 跳 | 多 1 跳（履约行），报表需预聚合 | **我方成本** |
| 14 | 实施 / 认知 | 对象少但配置深（item category / schedule line category / delivery type / route） | 对象多但语义直白，需守三层守恒 | 各自成本 |
| 15 | 演进 / 耦合 | 动履约要改 SD 核心配置 | 履约层可独立演进（寻源/拆单/门店） | 我方解耦 |
| 16 | 迁移 | 无迁移问题（本来就是两层） | 需回填履约行 + 双读比对 | **我方成本** |

##### 2.7.7.3 四类硬场景穿透（SAP 的真实做法与盲区）

| 场景 | SAP 做法 | 盲区 / 代价 | 我方对应 |
|---|---|---|---|
| 拆单 | 多条计划行 + Delivery Split（plant/route/重量/日期） | 拆单“为什么这么拆”只在日志，无法按决策回放 | 履约行 + `split_reason` + 寻源依据 |
| 欠量 | BOP 异步重分配 + backorder 保留 | 重分配过程不可逐单追踪；依赖作业调度 | 履约行状态机 + 事件 + 欠量转新行 |
| 取消 | 行 reject reason + 交付 block | 不能取消“某一次分配”，只能整行/整单处理 | 单条履约行取消，其余不受影响 |
| 多仓并发 | 计划行 ATP + plant 确定 | 跨仓竞争在批处理里排队，超时后才暴露 | 履约行级预留/锁，冲突即时可见 |

结论：SAP 的四类场景**能跑通**，但都退化成“批处理 + 日志 + 人工对账”。这正是我们此前判断“扩展 delivery 加状态不够”的实证——不是 SAP 做得不对，而是它的目标函数是“少对象、强配置”，不是“行级可编排”。

##### 2.7.7.4 量化代价（估算，用于判断“值不值”）

以 1 万单/日、3 行/单、1.2 计划行/行、1.3 履约行/计划行为例：

| 项 | SAP 两层 | 我方三层 | 增量 |
|---|---|---|---|
| 计划行/日 | 3.6 万 | 3.6 万 | 0 |
| 履约行/日 | 0 | 4.7 万 | +4.7 万行 |
| 交付行/日 | 约 4.2 万 | 约 4.2 万 | 0 |
| 日新增行数 | 约 7.8 万 | 约 12.5 万 | **+60%** |
| 每履约行写入次数（创建 + 3~5 次状态） | — | 4~6 次 | 约 +20 万次写/日 |
| 典型查询跳数 | 4 | 5 | +1 跳（可用读模型抵消） |

判断：**行数 +60%、写入 +1 个数量级内的放大，对 1 万单/日量级可接受**（分表/分区 + 闭环归档后可控）；真正需要防的是“状态同步失败”而不是“存储不够”。

##### 2.7.7.5 反方最强论点与本方回应

**反方（Steelman SAP）**：大多数订单的计划行与履约行是 1:1，履约行只是把计划行复制一遍，多一层对象 = 多一层状态同步、多一套 bug 面；SAP 用交付单就完成了执行，OMS 的三层是过度建模。

**回应**：
1. 1:1 时确实“看起来多余”，但**模型的价值体现在 1:N 的尾部**（拆单、重派、部分取消、多仓并发）；按 1:1 设计会在尾部退化为“多建单据 + 人工对账”（本 spec §2.7.6 已论证）。
2. 履约行不是为了复制计划行，而是承载**计划行不能承载的东西**：分配结果、拆单原因、执行状态、重派历史、行级锁。
3. 成本可用工程手段压住：按需创建、闭环归档、读模型合并、唯一写入口 + 三层守恒自动校验（见下）。

##### 2.7.7.6 我方代价与护栏（必须同时落地，否则三层是负债）

| 代价 | 护栏 |
|---|---|
| 行数与写入放大 | 履约行按 `order_date` 分区；闭环 N 天后归档；简单直发单不额外拆行 |
| 三层数量对不上 | 三层守恒自动校验（§10 DoD 第 9 条），迁移期双读比对 |
| 状态同步失败 | 唯一写入口 + 事件驱动投影（SSOT-03/04），禁止跨层直写 |
| 查询变深 | 订单/报表走预聚合读模型，不实时 5 跳 join |
| 多一套对象要维护 | 复用现有 `fulfillment_orders` 头，不新建平行体系；履约行字段最小集 |
| 认知成本 | 术语固定：计划行=承诺、履约行=执行、交付行=物理；新人只读 §2.7.3 + §6.2 I |

##### 2.7.7.7 结论：选择取决于边界条件，不是优劣

| 条件 | 更适合 SAP 两层 | 更适合 OMS 三层 |
|---|---|---|
| 渠道 | 单一渠道 / 以发货为中心 | 多渠道、门店、自提、平台接入 |
| 履约前决策 | 少（有货就发） | 多（寻源、拆单、改派、拆合单） |
| 可观测要求 | 交付单状态够用 | 需要行级履约进度与重派历史 |
| 实时性 | 分钟级批处理可接受 | 秒级分配/取消 |
| 团队与存量 | 深度 SAP 体系 | 已有 `fulfillment_orders` 头与履约动作 |
| 量级 | 超大单量、极简履约 | 中大规模、复杂履约 |

**我方结论不变：三层。** 依据是渠道与履约前决策的复杂度，而不是“OMS 更先进”。同时保留两个逃生口：

1. **按需建行**：简单直发场景一计划行对一履约行的，不额外拆行、不增加状态分支。
2. **重新评估触发点**：若上线后履约行与计划行长期 ≥ 95% 为 1:1，且拆单/重派/门店履约占比 < 5%，可在下一个大版本评估“履约行降级为计划行的可选扩展”，但**不在此之前改动**——避免在尾部场景未验证前过早优化。

##### 2.7.7.8 Oracle 对照：同构在哪、不同在哪

**同构（我们照的是这部分）**

1. 执行锚点是**履约行**：Oracle Fusion OM 用 `DOO_FULFILL_LINES_ALL`，一条订单行可拆成多条 fulfillment line（Split Fulfillment Line），履约行再生成 shipment request / delivery detail。
2. 拆分是**行级决策**而非整单动作：官方示例即“订单行 50，Denver 仓 30 + Seattle 仓 40 → 拆成多条分别履约”。
3. 物理事实留在发运/交付行，履约行只管“分给谁、分多少、什么状态”。

以上三点与 `fulfillment_order_line` 的角色、拆分语义、`delivery_line` 物理层一一对应。

**不同（不能照抄的部分）**

| # | Oracle Fusion OM | 我方 | 影响 |
|---|---|---|---|
| 1 | 无独立“承诺层”对象；承诺量在订单行，调度属性（requested/schedule ship date）在履约行 | 计划行 `sales_order_schedules` 独立存在，且承载 `delivery / billing / service` 三种 kind | 我们比 Oracle 多一段显式承诺层；好处是多 kind 共存、承诺可审计，代价是三层守恒多校验一段 |
| 2 | 履约行直接挂订单行，**无跨订单履约单头**；分组靠 Shipment / Shipment Set / Wave | `fulfillment_orders` 是跨订单分组头 | 我们的头承担“拣货批次 / 门店汇总”，Oracle 放在发运与波次域；需防止头变成第二写入口 |
| 3 | 拆分对象是 fulfillment line（另有 Split Line 跨仓拆分） | 拆分对象是计划行 → 生成多条履约行 | 语义等价；但“拆分前量在计划行、拆分后量在履约行”，守恒必须强制 |
| 4 | 计划与执行同属 OM，语义单一 | 计划行同时服务开票/服务 | v465 开票计划拆分正是解除 kind 混用，向 Oracle 的单一语义对象靠拢 |

**结论：执行模型同构，承诺层不同构。** 准确表述不是“我们等于 Oracle”，而是：

> **Oracle = 订单行 + 履约行 + 发运行（无独立计划行）；我方 = 订单行 + 计划行 + 履约行 + 交付行（4 段、执行上仍是 3 层）。**

我们采纳的是 Oracle 的**履约行 + 发运行**执行模型，再叠加自己既有的计划行承诺层；这也是 §2.7.6 把 Oracle 归为“三层”需要加注的原因。

##### 2.7.7.9 三方对照：Oracle / SAP / 我方

**一句话定位（先看“承诺”和“执行”谁被显式建模）**

| 模型 | 承诺层 | 执行层 | 一句话 |
|---|---|---|---|
| SAP | **显式**（计划行 `VBEP`） | **隐式**（交付单 + 批处理结果） | 承诺清楚、分配决策不落对象 |
| Oracle | **隐式**（订单行 + 履约行调度属性） | **显式**（履约行 `DOO_FULFILL_LINES_ALL`） | 执行单元清楚、承诺没有独立对象 |
| 我方 | **显式**（`sales_order_schedules`） | **显式**（`fulfillment_order_lines`）+ 物理层（`delivery_lines`） | 两段都显式，可编排性最强、成本最高 |

**维度对照**

| # | 维度 | Oracle Fusion OM | SAP SD / S4 | 我方 |
|---|---|---|---|---|
| 1 | 对象链 | 订单行 → 履约行 → 发运行 | 订单行 → 计划行 → 交付行 | 订单行 → 计划行 → 履约行 → 交付行 |
| 2 | 拆分决策落点 | 履约行（Split Fulfillment Line / Split Line） | 计划行 + 交付拆分（结果在交付单，原因在日志） | 计划行拆成履约行（带拆单原因） |
| 3 | 履约头 / 分组 | 无履约头；靠 Shipment / Shipment Set / Wave | 无；靠交付单 + 装运点 / 路线 | 有 `fulfillment_orders` 跨单分组头 |
| 4 | 承诺可审计 | 弱（调度属性可被覆盖） | 强（计划行 confirmed qty/date） | 强（计划行） |
| 5 | 行级执行可观测 | 强（履约行状态） | 弱（中间态散在 WM/EWM + 批处理） | 强（履约行状态机） |
| 6 | 多仓拆分 / 并发 | 强（履约行级拆分 + GOP 调度） | 中（ATP + 交付拆分，批处理排队） | 中（履约行为分配单元，缺 ATP/寻源引擎） |
| 7 | 改单 / 取消 | 中（履约行可拆可改，受 OM 约束） | 弱（已建交付后要 block / 反向流程） | 强（履约行独立取消/重派） |
| 8 | 多渠道（BOPIS/门店/直发） | 中（OM + Inventory/Shipping，需集成） | 弱（经典 SD；需 OMF / Commerce 补） | 强（单模型，履约头承接门店批次） |
| 9 | 退货 | 较强（退货单 + 退货行 + 收货） | 强（退货交付 + 贷项，但与正向不对称） | 强（退货单独立，交付复用 `deliveries`） |
| 10 | 服务 / 非实物 | 中（服务走 OM 行类型 / 订阅，另域） | 强（item category + CS） | 中（走 `work_order`，链路未接线） |
| 11 | 采购侧对称 | 中（采购独立链路，不共用履约行） | 强（MM 收货 + 发票校验，最成熟） | 中（复用 `deliveries`/`receipt`，在途/提货未建模） |
| 12 | 数据量 / 复杂度 | 中高（多一层履约行） | 低（少一层） | 高（4 段 + 多 kind 历史包袱） |
| 13 | 实时性 | 强（在线履约行推进） | 弱（交付 due list 批处理） | 强（自研，可事件驱动） |
| 14 | 成熟度 / 生态 | 强（GOP、Shipping、ISV、报表） | 极强（财务/物流/合规一体化） | 弱（自研，规模与边界未验证） |
| 15 | 落地 / 迁移成本 | 高（许可 + 实施 + 定制难） | 高（配置深、顾问依赖） | 低（存量复用，无许可） |

**各自最强 / 最弱**

| 模型 | 最强 | 最弱 |
|---|---|---|
| Oracle | 履约行拆分 + 全局承诺（GOP）+ 发运集成，是三者中“执行编排”最完整的 | 没有独立承诺层，承诺与执行语义混在订单行/履约行；重、贵、定制难 |
| SAP | 承诺（计划行）与财务/物流一体化，超大单量稳定，合规与成本核算最成熟 | 分配/拆单/欠量重分配都是批处理副作用，无行级决策对象；跨渠道弱 |
| 我方 | 承诺、执行、物理三段全显式；销售/采购/服务/逆向共用一套事实骨架；改单取消最灵活 | 缺 ATP/寻源/波次引擎；在途/提货、采购退货授权等有缺口；成熟度与规模未验证 |

**结论与取舍**

1. **我们不是“另一个 Oracle”，也不是“简化 SAP”**：对象数与 Oracle 同构（都显式建模执行），但比 Oracle 多一层显式承诺；比 SAP 多一层执行对象。
2. **可借鉴**：Oracle 的履约行拆分语义与状态对外契约；SAP 的交付 due list + BOP 作为**兜底批处理**（我们缺这个“批处理兜底”，全部实时推进，异常时没有降级通道）。
3. **必须补的短板**（与 §6.10 / §6.11 / §12 一致）：ATP/寻源规则、履约头写入边界（防第二写入口）、采购在途与提货、服务工单接线、规模压测与归档策略。
4. **不追的部分**：Oracle 的 GOP 级调度引擎与 SAP 的财务成本核算，本 spec 不做，靠集成边界划清。

##### 2.7.7.10 横向：其他头部 OMS / ERP 的履约层建模

| 产品 | 承诺层 | 执行层（分配单元） | 物理层 | 拆分 / 改派 | 退货 | 与我们最像的点 |
|---|---|---|---|---|---|---|
| **Salesforce OMS** | `OrderSummary / OrderItemSummary`（聚合视图，非独立承诺对象） | `FulfillmentOrder`（按 **location + delivery method + recipient** 分组）+ `FulfillmentOrderLineItem` | `Shipment / ShipmentItem` | 按地点自动建多个 FO；未履约可行级改派 | `ReturnOrder / ReturnOrderLineItem` | **组头 + 行**双层执行，与我们 `fulfillment_orders` + line 同构 |
| **Shopify** | `Order / LineItem`（承诺弱） | `FulfillmentOrder`（每个 location 一个）+ line item（带 `assigned_location`） | `Fulfillment` | 结账按库存自动拆 FO；已履约行不可改派，未履约可 move | `Return / Refund` | 按地点拆分 + 行级数量（`remaining_quantity`） |
| **IBM Sterling OMS** | `Order / OrderLine` | **`Order Release`**（按 ship node 拆，可 split/改派） | `Shipment / ShipmentLine` | Release 级拆分、改派；DOM 输出分派结果 | Return Order | **与我们同构度最高**：Release 就是“履约行”，且是 DOM 核心对象 |
| **Fluent OMS** | `Order / OrderItem` | `Fulfillment`（location + delivery type）+ `Fulfillment Item` | `Article`（包裹） | 部分履约；行上有 `requested / available / filled / rejectedQty` | Return | **行上四量**（含 rejectedQty）与我们 `qty_requested/qty_shipped` + 拒收口径一致 |
| **Dynamics 365** | 销售订单 + **delivery schedule**（多批次承诺） | 无独立履约行；Commerce POS 的 order fulfillment 只是门店作业台 | `Shipment / Load / 仓库作业` | 部分履约、门店自提、POS 接单/发货 | Return Order | 与 SAP 同类的“两层 ERP + 门店作业台” |
| **NetSuite** | 销售订单（commitment） | 无履约行 | `Item Fulfillment` | 部分履约；无寻源/改派对象 | RMA + Item Receipt | 纯两层：订单 → 发货 |

**六条结论**

1. **分界线是“是否做跨渠道寻源/拆单”**：SAP / D365 / NetSuite 不做行级寻源，因此两层够用；Salesforce / Shopify / Sterling / Fluent 做寻源与拆单，因此都有独立执行对象。**没有例外。**
2. **执行对象有两种形态**：① 行级执行行（Sterling Release、Oracle FL），挂在订单行下；② 组级履约单 + 行（Salesforce FO、Shopify FO、Fluent Fulfillment），按地点/交付方式/收件人分组。**我方是②，不是自创**。
3. **承诺层只有 ERP 显式建**（SAP 计划行、D365 delivery schedule）；OMS 产品普遍不建独立承诺对象。我方保留计划行是“ERP 承诺 + OMS 执行”的混合形态，属于三者中唯一双显式，需靠守恒校验兜住成本。
4. **改派规则业界一致**：Shopify 明确“已履约行不可改派、未履约可 move”；Sterling Release 可 split；Salesforce 可重建 FO。我方“未接单/未发运可改派、`rejected` 后重派新行”已覆盖（§6.2/§6.9 状态机），无缺口。
5. **退货全部独立成单**：Salesforce `ReturnOrder`、Shopify `Return`、NetSuite RMA、Sterling Return——**没有任何产品把退货塞进正向履约行**，佐证 §6.12 的逆向独立建模。
6. **可借鉴的两点**：
   - Fluent 的 `available_qty`（分配时点的可供量快照）：我方向导源结果只有 `qty_requested`，缺“当时该仓可供多少”的快照，事后无法解释为何只分这么多 → 建议 v464 补 `allocated_available_qty`（只读快照，非事实）。
   - Salesforce/Shopify/Fluent 的履约单分组键统一为 **location + delivery method + recipient**；我方 `fulfillment_orders` 只写了“跨订单分组头”，**分组键未定义** → 建议在 §6.2 明确为同一组键，否则同一门店同一收件人会产生多个头，拆合单不可控。

**不追**：Manhattan 的 AI 寻源/承诺引擎（能力层，靠集成）；Shopify 的 checkout 级库存拆分（我们不在下单时锁仓，走分配时拆分）。

##### 2.7.7.11 承诺层能否不建“孙表”：Fusion 的做法与两种方案

**Fusion 的答案：不建承诺孙表，履约行即承诺粒度**

1. Fusion 没有原生的“订单行计划行”表。`DOO_ORDER_LINES_V` 里的 `SOURCE_SCHEDULE_ID / SOURCE_SCHEDULE_NUMBER` 是**外部来源系统的排程号**（导入/集成用），不是 Fusion 自己的承诺子表。
2. Promising / Scheduling 直接把订单行拆成多条 fulfillment line：跨仓拆、跨日期拆。官方示例：订单行 100 台，3/1 可供 80、3/10 可供 40 → **拆成两条履约行**，日期与数量就是履约行的属性。
3. “调度”是 orchestration 里的 Schedule task（Scheduled / Not Scheduled），是任务状态，不是持久化对象。

即：**Oracle 用“履约行即承诺粒度”替代了计划行孙表**，我们链路上的“计划行”在 Fusion 里不存在。

**方案 A：折叠（Fusion 式）** —— `订单行 → 履约行 → 交付行`

| 项 | 内容 |
|---|---|
| 承诺属性落点 | 履约行：`promised_qty / promised_date / location` + 执行状态 |
| 前置条件 1 | 履约行必须在**订单确认/调度时**创建，不能等首次分配，否则“已承诺未分配”无处存 |
| 前置条件 2 | 履约行需有“未分配”状态段（unallocated/planned），与 allocated 区分 |
| 前置条件 3 | 开票计划已由 v465 拆出；服务 kind 需独立锚点，否则服务也要建履约行 |
| 迁移 | 现有计划行 1:1 映射为履约行（保留 id），`delivery_line.schedule_id` 改指履约行 |
| 收益 | 少一张表、少一层 join、承诺=执行粒度一致、与 Fusion 同构 |
| 代价 | 行数提前膨胀、承诺语义绑定执行对象、服务/开票要彻底剥离、迁移与回归面大 |

**方案 B：保留（现状）** —— `订单行 → 计划行 → 履约行 → 交付行`

| 项 | 内容 |
|---|---|
| 收益 | 承诺可独立于执行存在（未分配也能承诺多日期/多批次）、服务与开票可共用、迁移小 |
| 代价 | 4 段、守恒多校验一层、与 Fusion 不同构 |

**关键对照**

| 问题 | 方案 A（折叠） | 方案 B（保留） |
|---|---|---|
| 已承诺、未分配时，承诺存哪 | 履约行（需先建行 + unallocated 状态） | 计划行（天然支持） |
| 承诺粒度 ≠ 执行粒度时 | 只能靠多条履约行表达 | 计划行承诺、履约行执行，可不同 |
| 行数膨胀时点 | 订单确认时 | 首次分配时 |
| 服务 / 开票 | 必须先独立 | 可共用（v465 正在拆） |
| 与 Oracle 一致性 | 同构 | 多一层 |
| 迁移与回归面 | 大 | 小 |

**结论：v464 不折叠，列为 v466 候选。** 三个理由：

1. 服务 kind 尚未拆完（§12 第 6 条），现在删计划行会把服务履约逼进履约行；
2. “已承诺未分配”是真实业务态（客户确认日期、ATP 结果、多批次承诺），折叠后要靠履约行 `unallocated` 状态硬扛，**等于把计划行换个名字**，没有真正简化；
3. 迁移与回归面（订单确认、ATP、开票、服务）大于当前收益。

**v466 触发条件**（全部满足才折叠）：服务与开票彻底独立；履约行“确认即建”的行数与性能压测通过；`unallocated` 状态机经业务验证；迁移双读比对无差异。

##### 2.7.7.12 谁与我们同构：没有单一同构者，我们是“SAP 承诺 + OMS 执行”的混合

**逐层找最像的产品**

| 我方层 | 职能 | 最像的产品与对象 | 同构度 |
|---|---|---|---|
| 订单行 | 商业条款（价格/折扣/客户） | 全体 | 高 |
| 计划行 | 承诺量 / 日期 / 多批次 | SAP `VBEP` 计划行；D365 delivery schedule | 高（仅 ERP 有） |
| 履约头 | 按 `location + delivery_method + recipient` 分组 | Salesforce `FulfillmentOrder`；Shopify `FulfillmentOrder` | 高 |
| 履约行 | 分派 / 拆分 / 改派单元 | IBM Sterling `Order Release`；Oracle `DOO_FULFILL_LINES_ALL` | 高 |
| 交付行 | 实发 / 实收物理事实 | 全体（`LIPS` / `ShipmentItem` / `Item Fulfillment`） | 高 |

**结论**

1. **没有任何一家同时具备“计划行 + 履约行”**：ERP 有承诺、无执行行（SAP / D365 / NetSuite）；OMS 有执行行、无承诺行（Oracle / Salesforce / Shopify / Sterling / Fluent）。我们的 4 段模型是独一份。
2. **整体形状最接近：IBM Sterling OMS**。`Order Line → Order Release → Shipment Line` 与“计划行之后”的链路完全一致，只差显式承诺层；它的 `Release` 就是我们的履约行。
3. **“履约头 + 行”最接近：Salesforce OMS**。`FulfillmentOrder` 按 location + delivery method + recipient 分组，正是 `fulfillment_orders` 应采用的分组键。
4. **“承诺层”最接近：SAP SD**。`VBEP` 的多日期/多数量承诺，就是 `sales_order_schedules(schedule_kind='delivery')` 的原型。
5. 因此我们是**四段拼装**：SAP 的承诺 + Salesforce 的组头 + Sterling 的执行行 + 全行业的交付行。不是“抄错”，而是同时要“ERP 级承诺”和“OMS 级编排”，单一产品覆盖不了。

**如果要对外解释一句话**：*“我们的履约模型 = SAP 的计划行承诺 + Sterling 的 Release 执行 + Salesforce 的履约分组，再加统一的物理交付层。”*

#### 2.7.8 风险登记册（模型选型与落地）

> 结论先行：**最大的风险不是“选错模型”，而是模型内的唯一写入口与三层守恒没有被工程化。** 模型可以靠护栏活，护栏缺失会立刻变成负债。

| # | 风险 | 触发条件 | 影响 | 概率 | 护栏 |
|---|---|---|---|---|---|
| R1 | **数量多源漂移**：履约行有 6 个 `qty_*`（requested/allocated/shipped/fulfilled/cancelled/backordered），交付行还有 `shipped_qty` 聚合 | 任一写入路径绕过唯一入口；重试/补数据 | 超发、少发、对账不平 | 高 | 每个 `qty_*` 单一事件写者（SSOT-03）；`qty_shipped` 仅缓存且同事务重算；日对账任务 |
| R2 | **交付行反向 FK 空值语义失控**（方案 C 下 `fulfillment_line_id` 长期可空） | 计划行已建履约行后，新交付行漏挂 `fulfillment_line_id`，或误把 ERP 直发单填入 | 履约行发货量为 0、数量双算 | 中 | 不加 NOT NULL，改为部分索引 + 锁门巡检（计划行有履约行则新交付行必须挂行）+ `CHECK (fulfillment_line_id IS NULL OR doc_type IN ('sales_delivery','sales_return'))` |
| R3 | **多套状态投影乱序**：订单行/计划行/履约行/交付行/订单头 | 事件乱序、重复消费 | 状态回退、已发货显示待发货 | 中高 | 事件带单调 `seq`；消费幂等；状态只前进（逆向走显式动作） |
| R4 | **履约头分组键未固化** | 同门店同收件人产生多个头 | 拆合单失控、拣货批次碎 | 高 | 固化 `location + delivery_method + recipient` + 唯一约束 |
| R5 | **跨单头的组织/权限冲突** | 不同销售组织的行进同一头 | 行被权限过滤隐藏或越权可见 | 中 | 头不承载权限过滤，`org_scope` 以订单行为准；跨组织禁止同头 |
| R6 | **回填规则不全** | 若日后对存量补建履约行 | 履约行与交付行错配 | 中（按 §2.7.9.1 方案 C 不做全量回填，风险降级） | 仅按业务触发补建 + dry-run + 双读比对 + 先加列不删列 |
| R7 | **v465 保留 id 与 sequence 冲突** | 新表自增从 1 开始 | 发票行串到别的开票计划 | 中 | `setval` 到 `max(old_id)+1`；迁移脚本显式校验 |
| R8 | **模型独特性带来的认知风险** | 无同构产品可参照；新人/外包按各自经验理解 | 实现偏差、review 失效、交付周期长 | 高 | 术语表 + 决策记录 + 示例订单全链路 walkthrough + 禁止新增第 5 段 |
| R9 | **行数与查询放大** | 大促 10 倍峰值；报表 5 跳 join | P95 超时、写放大 | 中 | 读模型/物化视图 + 分区 + 归档；压测门槛进 DoD |
| R10 | **采购行误挂 `fulfillment_line_id`** | 同一 `delivery_lines` 表复用 | 采购交付被当成销售履约 | 中 | `CHECK (fulfillment_line_id IS NULL OR doc_type IN ('sales_delivery','sales_return'))` |
| R11 | **三类拒收字段互写** | `receipt_line.qty_rejected` / `delivery_line.rejected_qty` / 退货行 `qty_rejected`（派生）同名 | 库存与货权错账 | 中 | 所有权矩阵 + 按 `doc_type` 的 SQL 约束 + 单一写入口 |
| R12 | **退货不回冲已发运量导致双算** | 报表既算发货又算退货净额 | 收入/成本虚高 | 中高 | 报表强制区分 gross/net：net = shipped − returned（按聚合） |
| R13 | **欠量/backorder 语义悬空** | `qty_backordered` 有字段无状态机 | 欠量退化成人工台账 | 中 | 明确 backorder 触发、重派、关闭规则；异常队列 |
| R14 | **战略风险：95% 1:1 时四段是纯负债** | 业务以直发为主，拆单/重派 <5% | 长期维护成本高于收益 | 中 | 监控 1:1 比例与拆单率；设 v466 降级评估门槛（§2.7.7.7） |

**现在必须补的三项（其余进 SP2/压测）**

1. **R1 + R2**：v464 落地时必须同时给出“每个 `qty_*` 的唯一事件写者表 + `_refresh_schedule_delivery` 为唯一聚合入口 + 锁门巡检 SQL + 按 `doc_type` 的 `CHECK`”，否则模型第一天就漂。
2. **R4 + R5**：`fulfillment_orders` 的分组键与组织归属先定死，再写服务；这两个不是实现细节，是数据契约。
3. **R6 + R7**：两个迁移脚本各自 dry-run + 双读比对通过后才允许提交，禁止“先上线再补数据”。

**可以接受的风险**：R8 的认知成本（靠文档与术语控制）、R14 的战略不确定性（靠指标监控，不提前优化）。**不可接受**：R1/R2/R6 任一失守——它们直接破坏“数量守恒”这条模型的生命线。

##### 2.7.8.1 无解项与接受声明（护栏解决不了的部分）

> 上面 14 条里，**只有一半能靠工程护栏真正消除**。以下是无解或只能缓解的项，必须显式接受，否则会在评审中被反复重提。

| # | 无解项 | 为什么无解 | 只能做什么 |
|---|---|---|---|
| U1 | **认知与人才成本**（R8） | 没有同构产品可参照，无外部经验、无社区答案、招聘与外包都要重新培训 | 术语表 + 决策记录 + 示例订单全链路 walkthrough；把成本计入交付排期 |
| U2 | **战略锁定**（R14） | 即使日后发现 95% 是 1:1 直发，折叠/删层要改数据、接口、报表，降级成本 > 收益，基本不可逆 | 监控 1:1 比例与拆单率；按 §2.7.7.11 的 v466 触发条件评估 |
| U3 | **写放大与 join 成本**（R9） | 模型固有：约 +60% 行数、+20 万次写/日（1 万单/日例）、报表多一层 join | 读模型 / 分区 / 归档；压测只能确认水位，不能消除成本 |
| U4 | **最终一致窗口**（R3） | 多单据跨服务，不是单库事务；乱序可防，窗口不可消除 | 缩短窗口、事件 seq + 幂等；向用户显式暴露中间态 |
| U5 | **存量脏数据**（R1 残余） | 对账只能发现不一致，历史修复需要业务判定（哪条是事实） | `repair_strategy` + 人工确认清单；不承诺一次清零 |
| U6 | **口径扩散到第三方**（R12） | WMS / 财务 / BI 不受我们约束，会各算各的 | 接口契约写明 gross / net；报表层强制口径 |
| U7 | **承诺 vs 实际的裁决** | 承诺（计划行）与实际（履约行）冲突时谁对，是业务规则不是技术问题 | 业务裁决规则 + 承诺变更历史；模型不自动判定 |
| U8 | **外部系统映射层** | WMS/TMS/ERP 按 Release / Shipment / Schedule 建模，四段模型必须翻译 | 永久翻译层 + 契约测试；把映射缺陷当长期已知项 |
| U9 | **冗余层长期并存** | v466 若不折叠，计划行与履约行上的分配快照（`allocated_available_qty`）会长期并存 | 明确唯一对外口径，禁止下游混用两套 |
| U10 | **跨单头的单据边界模糊**（R5） | 头天然跨订单，多商家/平台场景无法同头，是结构性限制 | 禁止跨组织同头；平台多商家场景按商家拆头 |

**模型的固有缺点（不是风险，是长期代价）**

1. 每次需求都要先判断“落在哪一层”，需求分析比两层模型慢；
2. 三层守恒校验器、投影器、映射层是**永久性代码资产**，要长期维护；
3. 测试组合膨胀（5 套状态 × 3 层数量），回归成本高于两层；
4. 报表与对账需要长期治理，口径一旦松动就会各算各的；
5. 实施与上线周期更长，v464/v465 两步迁移各占一段窗口。

**接受声明**

- 以上 U1–U10 **不作为 v464 的阻塞项**，但必须写进交付说明，让业务与运维知情；
- U2 / U3 / U4 挂监控指标与退出条件；U5 / U6 / U9 写进运维手册；U1 / U7 / U8 / U10 写进开发规约与接口契约；
- 若 U2 的指标显示“履约行与计划行长期 ≥95% 为 1:1 且拆单/重派 <5%”，按 §2.7.7.11 启动 v466 折叠评估，而不是继续加层。

#### 2.7.9 双模式兼容：ERP 直发模式 vs OMS 编排模式（提案，待确认）

> 复核结论：业界确实是**两种履约模式**（ERP 两层 / OMS 三层），我方此前把销售实物**全部**压成三层，属于“单一模式假设”。改为**模式可选**后，可同时兼容两种口径，并显著降低 v464 回填风险。

**两种模式**

| 模式 | 链路 | 交付行挂载 | 适用 |
|---|---|---|---|
| `erp_direct`（ERP 直发） | 订单行 → 计划行 → 交付行 | `delivery_line.schedule_id` | 1:1 直发、单仓、无需拆单/改派；与 SAP/D365 口径一致 |
| `oms_orchestrated`（OMS 编排） | 订单行 → 计划行 → 履约行 → 交付行 | `delivery_line.fulfillment_line_id`（+ `schedule_id` 可空） | 多仓拆分、欠量重派、门店自提、跨渠道编排 |

> ⚠️ 下表的“`schedule_id` 可空”与“模式枚举”已被 **§2.7.9.1 方案 C** 推翻：`schedule_id` 恒必填、不设模式字段。表格保留仅作决策留痕。

**模式判定与硬约束**

1. 模式是**订单行级**属性（`sales_order_line.fulfillment_mode`，新增枚举）；同一订单可一行直发、一行编排。
2. **同一计划行内禁止混用**：要么其交付行全部直挂计划行（ERP 模式），要么全部经履约行（OMS 模式）。跨表一致性由服务层校验 + 定时巡检兜底。
3. **单向升级**：`erp_direct → oms_orchestrated` 允许（升级动作 = 为该订单行补履约行并回填 `fulfillment_line_id`）；反向不允许（履约行可能已拆/已改派，回退会丢决策历史）。
4. 交付行约束：`CHECK (fulfillment_line_id IS NOT NULL OR schedule_id IS NOT NULL)`；采购行仍走 `schedule_id` 且 `fulfillment_line_id` 必空（见 §2.7.8 R10）。
5. 守恒公式分模式：
   - ERP 模式：计划行 `promised_qty` ≥ Σ `delivery_line.shipped_qty`（按 `schedule_id`）；
   - OMS 模式：计划行 `promised_qty` ≥ Σ 履约行 `qty_requested`；履约行 `qty_shipped` = Σ `delivery_line.shipped_qty`（按 `fulfillment_line_id`）。
6. 聚合真源不变：**物理事实永远是 `delivery_line`**；聚合键 = `fulfillment_line_id ?? schedule_id`（按模式取值）。

**收益**

- 存量与 1:1 直发单**零改造**，不必为它们强行建履约行（缓解 U2 / U3 / R6）；
- 与集团 ERP（SAP / D365）口径直接对齐，集成时不需要翻译履约行；
- OMS 能力按需启用，v464 回填范围从“全部存量”缩到“OMS 模式订单”；
- 未来若全量走 OMS，可再评估收口为单一模式（并入 v466 讨论）。

**代价（必须一起接受）**

- 两套口径长期并存（放大 U9）：所有聚合服务、报表、对账必须按模式分支，**漏一处就错**；
- 模式升级是一次数据迁移动作（补行 + 回填 FK），需要工具与审计留痕；
- 同一客户可能同时存在两种模式的订单，运营/客服理解成本上升；
- 必须有**模式治理规则**（谁决定模式、渠道默认值、能否人工改），否则会退化成“随手建履约行”的混乱；
- 跨表一致性无法用单条 `CHECK` 表达，只能服务层 + 巡检，校验器复杂度上升。

**建议（待确认）**

> ⚠️ 本节 1–5 的“模式枚举”方案已被 **§2.7.9.1 方案 C** 取代；保留原文仅作决策留痕。以下条款不再执行。

1. 采纳“模式可选 + 单向升级 + 计划行内禁止混用”；
2. 默认值按渠道/订单类型配置：默认 `erp_direct`；门店自提、多仓、需拆单/改派、跨渠道编排 → `oms_orchestrated`；
3. **v464 改为只对 OMS 模式订单建履约行**，ERP 模式订单的交付行保持 `schedule_id` 挂载、不回填 `fulfillment_line_id`；
4. 提供统一读模型 `v_sales_fulfillment_progress`（按模式归一），禁止下游各自写分支；
5. 模式占比纳入监控：若 `oms_orchestrated` 长期 <5%，说明三层收益不足，应并入 v466 一起评估。

##### 2.7.9.1 深入核查后的修正：现行就是 ERP 直发，双模式真正该怎么做

**核查结论一：现在的生产路径 100% 是 ERP 直发模式**

| 证据 | 位置 | 含义 |
|---|---|---|
| `shipment_lines.schedule_id` 存在 | `meta/schemas/shipment_line.yaml#L125-L128` | 发运行直接挂计划行 |
| `delivered_qty` 唯一写入口按 `schedule_id` 聚合 `Σ shipment_lines.qty` | `meta/services/shipment_service.py#L1115-L1169` | 承诺层直接汇总物理事实，中间没有履约行 |
| `sales_order_line` 无任何模式字段 | `meta/schemas/sales_order_line.yaml` | 不存在模式概念，也没人需要选 |
| `fulfillment_type` 是 delivery/pickup/onsite/remote | `meta/schemas/fulfillment_order.yaml#L197` | 这是**交付方式**，不是履约模式，禁止混用 |

所以三层（履约行）**从未在写入路径上生效**。v464 不是“给全量加一层”，而是“加一个可选层”。

**核查结论二：§2.7.9 原方案有两个错误**

1. **`schedule_id` 不该可空。** 原文写“`fulfillment_line_id`（+ `schedule_id` 可空）”，会让 OMS 模式下交付行失去计划行维度，导致：所有按计划行的报表/对账失效、聚合键必须写成 `COALESCE(fulfillment_line_id, schedule_id)`（SQL 无法用单一索引优化）、两套口径彻底分叉。
2. **不该用人工维护的 `fulfillment_mode` 枚举。** 一旦有枚举，就要回答“谁决定模式、渠道默认值、能否人工改、改错怎么回滚”——治理成本高于收益（对应 U10 的结构性问题）。

**修正后的方案 C（推荐；触发点已按 §2.7.9.2 修正为“订单确认时路由判定”= C2，而非“首次拆单”）**

| 规则 | 内容 |
|---|---|
| R1 | **`delivery_line.schedule_id` 永远必填**（销售与采购一致），`fulfillment_line_id` 可选 |
| R2 | 履约行**按业务动作按需创建**：拆单、改派、多仓分配、欠量重派、门店自提、跨渠道编排时创建；1:1 直发永不创建 |
| R3 | **计划行级锁门**：某计划行一旦存在履约行，其后续新建交付行必须挂 `fulfillment_line_id`（存量已挂计划行的历史交付不回填） |
| R4 | 不新增 `fulfillment_mode` 字段；“模式”= `EXISTS(fulfillment_order_lines WHERE schedule_line_id=?)` 的派生结果，仅供展示与统计 |
| R5 | 聚合键固定为 `schedule_id`（永远可用）；履约行维度的 `qty_shipped` 为二级聚合，按 `fulfillment_line_id` |
| R6 | 索引：`delivery_lines(schedule_id)` 主用，`delivery_lines(fulfillment_line_id)` 部分索引 `WHERE fulfillment_line_id IS NOT NULL` |

**方案 A（模式枚举）与方案 C（按需生成）对比**

| 维度 | 方案 A：`fulfillment_mode` 枚举 | 方案 C：按需生成 + 派生标识 |
|---|---|---|
| 是否需要人工选模式 | 是 | **否** |
| 模式治理规则 | 必须制定（谁改、默认值、审计） | **不需要** |
| 升级动作 | 一次迁移（补行 + 回填 FK） | 建行即升级，无需迁移 |
| 报表/聚合分支 | 按模式分支，漏一处就错 | **零分支**（schedule 恒可用） |
| 混合态风险 | 低 | 中（需 R3 锁门约束） |
| 与现行代码兼容 | 需改造 `_refresh_schedule_delivery` | **不改造，只加二级聚合** |
| 与 Oracle/Salesforce 一致性 | 低（它们没有模式枚举） | 高（履约行按需拆出） |

**结论：推翻 §2.7.9 的枚举方案，改为方案 C。** 三条理由：

1. **零分支**：`schedule_id` 恒存在，所有存量聚合、报表、对账、守恒校验器**一行不用改**，OMS 模式只是多一个可选维度；
2. **零治理**：没有枚举就没有“谁选模式”的问题，也不会出现“订单行选了 OMS 但其实没拆单”这种空转；
3. **风险面更小**：R2（FK 可空失控）降级为“可空 + 部分索引”，R6（全量回填）消失，R1（多源漂移）不增加。

**方案 C 引入的新风险（R15）与对策**

| 风险 | 说明 | 对策 |
|---|---|---|
| R15 历史交付不挂履约行 | 计划行中途启用履约行后，此前交付行 `fulfillment_line_id` 为空，履约行显示“已发 0” | R3 明确“历史不回填”；履约行 `qty_shipped` 展示时按 `schedule_id` 兜底并标注“含启用前交付”；报表以计划行为准 |
| R16 计划行内混合态 | 同一计划行下部分交付挂行、部分不挂 | R3 锁门：有履约行后新交付必须挂行；巡检 SQL 检出违例；历史存量白名单 |
| R17 履约行拆分后原行归属 | 拆行后原交付行仍指旧履约行 | 拆分动作只作用于“未发运部分”；已发运部分的履约行不可拆，必须新行 |

**对 v471（历史代号 v464）的最终影响**

- v471 只做三件事：为**已存在**的 `fulfillment_order_lines` 补 `schedule_line_id`（另补 `allocated_available_qty`，见 §2.9.8，不重建表）、`delivery_lines` 加 `fulfillment_line_id`（**可空，不加 NOT NULL**）、建部分索引；
- **不做全量回填**，不做模式字段，不改 `_refresh_schedule_delivery`；
- 新增二级聚合（履约行 `qty_shipped`）与巡检 SQL（R3 锁门违例）；
- §9 迁移步骤与 §10 DoD 按本方案收敛，§12 第 15 条改判为“采纳方案 C”。

##### 2.7.9.2 头部产品对“执行行何时生成”的实际做法（方案 C 的反证与修正）

**核查：五家头部产品，没有一家把执行行做成“可选的”**

| 产品 | 执行对象 | 生成时机 | 原文依据 |
|---|---|---|---|
| Oracle Fusion | Fulfillment Line | **订单提交流程中，每条订单行都被转成履约行**（默认 1:1，跨仓/跨日期再拆） | “Order Management transforms each order line into a fulfillment line” |
| Shopify | Fulfillment Order | **下单后由后台 routing worker 自动生成**，按地点一个或多个；**不允许手工创建** | “Shopify creates fulfillment orders automatically when an order is created. It is not possible to manually create fulfillment orders.” |
| Salesforce OMS | FulfillmentOrder | 路由步骤中按 **location + delivery method + recipient** 分组自动生成；托管订单由 Apex/Connect API/flow 创建并置 `Allocated` | Routing Step 1 创建 fulfillment orders；API 创建时同步生成行 |
| SAP | Delivery（物理）/ 无编排行 | 计划行 `VBEP` 恒存在；**交付单按 due list 按需生成** | 见 §2.7.7 |
| NetSuite / D365 | Item Fulfillment / Shipment（物理） | 按需生成；无编排行 | 纯两层 |

**结论一：方案 C 在“编排行”层面是业界孤例。**
Oracle/Shopify/Salesforce 都是**订单激活（提交/路由）时就建执行行**，不是等到第一次拆单才建。原因正是我们登记过的 R15/R16：中途建行会让此前已发运的交付行失去归属、并产生同计划行内混合态。它们宁可建一批“暂时 1:1 的空履约行”，也不接受混合态。

**结论二：真正的“按需”只发生在物理层。**
SAP 交付单、NetSuite Item Fulfillment、D365 Shipment 都是“要发货才建”。所以业界实际是**两层按需（物理）+ 一层恒建（编排）**，不是三层全部按需。

**结论三：方案 C 必须改触发点——从“首次拆单”提前到“订单确认路由”。**
否则就是拿业界明确规避的混合态去换行数，属于用错代价。

**修正后的两个变体**

| 变体 | 触发 | 优点 | 缺点 |
|---|---|---|---|
| C1 纯按需（原方案 C） | 首次拆单/改派/自提时才建行 | 行数最省 | **混合态 R15/R16、历史交付孤儿、无同行参照**；不推荐 |
| **C2 确认时路由（推荐）** | 订单确认时按规则判定：命中编排条件即建行（含 1:1），否则永不建 | 无混合态；与 Oracle/Shopify/Salesforce 一致；`schedule_id` 恒必填仍成立 | 需要一个“确认时路由判定”钩子；命中单仍有一层空行成本 |

**C2 的判定规则（替代人工模式枚举，仍不引入 `fulfillment_mode` 字段）**

订单确认时对每个订单行求值，**任一命中即建履约行**：

1. 该订单行有 >1 条 `delivery` 计划行（多批次承诺）；
2. 交付方式 ≠ 标准配送（`pickup` / `onsite` / `remote`）；
3. 需要跨仓/跨库位分配（分配结果命中 >1 个 location）；
4. 渠道属于编排白名单（电商、门店、跨渠道）；
5. 客户要求分批发运或部分取消。

全部不命中 → **ERP 直发**，不建行，`delivered_qty` 仍由 `_refresh_schedule_delivery` 按 `schedule_id` 聚合（零改造）。

**与方案 A（人工模式枚举）的关键差异**：模式不是人选的，是**规则算出来的**；因此没有“谁改模式”的治理问题，规则本身可配置、可审计、可回放。

**对 v471（历史代号 v464）的影响（无变化，仍是加列不加约束）**

- v471 仅为**已存在**的 `fulfillment_order_lines` 补可空列 + 部分索引 + 锁门巡检（**不建表**）；
- C2 的路由钩子属于**订单确认链路改造**，落在 SP2，不在 v471；
- 在钩子上线前，行为等同“全部 ERP 直发”，安全；
- §12 第 15 条改判为“采纳 C2，触发点在订单确认，不在首次拆单”。

##### 2.7.9.3 二次核查：C2 只降低了混合态频率，没有消除它（修正为 C3）

**实证一：头部产品对执行对象只有 split / merge / move，没有 create-after-the-fact**

| 产品 | 运行期拆分方式 | 原文 |
|---|---|---|
| Shopify | 部分履约时**把原履约单拆成两张**，不是新建 | “Shopify splits the original fulfillment order into two: one with the submitted items and another with the remaining unsubmitted items.” |
| Oracle | 发运行支持 split action，原行减量、新行复制 | “Splits a shipment line. When splitting a shipment line, a new line is created... and the quantity in the original line is reduced.” |
| Salesforce | FulfillmentOrderLineItem 建单时随头生成，运行期做 move/split | 托管订单创建履约单时同步生成行 |

即：**执行对象先存在，之后只变形不新增**。这正是它们能避免“历史事实无归属”的原因。

**实证二：拆单决策确实会发生在确认之后**
Shopify 官方场景：某商品缺货 → 把它拆出去单独发。这说明“确认时判定 1:1”是**预测**，不是保证。

**由此得出 C2 的缺陷**
C2 把建行提前到确认，只是把混合态概率从 100% 降到“确认后发生拆分的那部分”，**并没有消除**。确认后才拆的单，仍然要在**中途建行**——这是业界没有的操作，R15（此前已发运量无处归属）与 R16（同计划行混合态）原样存在。

**C3（最终建议）：C2 触发点 + 建行即“期初快照”，不回填 FK**

| 规则 | 内容 |
|---|---|
| K1 | 建行时机 = **首次编排决策发生的那一刻**（确认时命中路由规则，或确认后的拆单/改派/部分取消/自提）。二者同一套逻辑，不区分“提前”与“中途” |
| K2 | 建行时**不迁移、不回填**任何历史 `delivery_line`；改为在履约行写 `opening_shipped_qty` = 建行时该计划行 `delivered_qty` 的快照 |
| K3 | 履约行累计发运 = `opening_shipped_qty + Σ(该行下 delivery_line.shipped_qty)`；对外语义连续，历史交付零改动 |
| K4 | 建行是**一次性原子动作**：同一计划行由 `schedule_line_id` 唯一保护，并发下重复触发只成功一次（`UNIQUE(schedule_line_id) WHERE status <> 'cancelled'` 或计划行级 `orchestration_started_at` 条件更新） |
| K5 | 建行后锁门：该计划行新交付必须挂 `fulfillment_line_id`；历史交付按 K2 白名单（`created_at < orchestration_started_at`） |
| K6 | 计划行 `orchestration_started_at` 落库（可空），作为“直发/编排”的**唯一派生标识**，替代模式枚举 |

**为什么 K2/K3 比“回填 FK”更好**

| 方案 | 历史交付 | 履约行显示 | 风险 |
|---|---|---|---|
| 回填 `fulfillment_line_id` | 改历史行 | 正确 | 改存量、不可回滚、错配（原 R6） |
| 不回填 + 兜底展示 | 不改 | 0，靠展示层解释 | 语义含糊，报表与履约行不一致（原 R15） |
| **K2 期初快照** | **不改** | **正确** | 只需一个新字段；与会计“期初余额 + 本期发生”同构 |

**与方案的最终取舍**

- 不采用“全量恒建”（Oracle/Shopify 式）：它们没有计划行锚点，必须恒建；我们有锚点，恒建等于为 1:1 场景白白多一层行。
- 不采用原 C2（确认时判定、中途另建）：它没解决混合态。
- **采用 C3**：锚点保证“无行时账仍然对”，期初快照保证“有行时账也连续”，锁门保证“变形态唯一”。

**对 v464 的影响（新增 3 项）**

1. `fulfillment_order_lines` 增 `opening_shipped_qty`（默认 0，只读，建行时快照）；
2. `sales_order_schedules` 增 `orchestration_started_at`（可空，落库，仅作派生标识与锁门边界）；
3. 唯一约束：`UNIQUE(schedule_line_id) WHERE status <> 'cancelled'`（或等价的条件更新保护）；
4. 其余不变：`fulfillment_line_id` 仍可空、仍不全量回填、仍不改 `_refresh_schedule_delivery`。

**§12 第 15 条改判为采纳 C3。**

##### 2.7.9.4 三次核查：C3 自身有一个会“双算”的缺陷（修正为 C3.1）

**缺陷：`opening_shipped_qty` 不能无条件快照**

K2 原文写“建行时写 `opening_shipped_qty` = 该计划行 `delivered_qty` 快照”。这在**拆分行**上是错的：

| 场景 | 计划行已发 | 建行动作 | 按 K2 会给 | 正确应为 | 后果 |
|---|---|---|---|---|---|
| 首行（首次编排） | 40 | 建 A | 40 | 40 | 正确 |
| A 已发 20 后再拆出 B | 60（40 历史 + A 的 20） | 建 B | **60** | **0** | A(20) + B(60) = 80 > 计划行 60 → **双算 20** |

原因：拆分行承接的是“**尚未分配的剩余量**”，历史与已分配量都已经属于**其他有效履约行**，不能再做一次期初。

**修正后的通用规则（C3.1）**

```
opening_shipped_qty = max(0, 计划行.delivered_qty − Σ(其他 active 履约行.qty_shipped))
```

| 建行类型 | opening | 说明 |
|---|---|---|
| 首行（无其他 active 行） | = 计划行已发量 | 历史交付全部归它 |
| 拆分行（已有 active 行） | 0（公式自动得出） | 剩余量不含历史 |
| 重开行（原行全部取消后再建） | = 计划行已发量 | 取消行的发运不计入分母，历史重新归位 |

**配套：`qty_requested` 的建行规则**

- 首行 / 重开行：`qty_requested = promised_qty − opening_shipped_qty − Σ(其他 active 行.qty_requested)`；
- 拆分行：只承接拆出部分，`qty_requested` = 拆出量；
- 计划行后续增量（客户加量）：**不允许改已有行的 opening**，只能新增行或追加行的 `qty_requested`，并把增量纳入守恒。

**新发现 2：`opening_shipped_qty` 是“永不重算”的快照，必须与对账任务隔离**

现有对账/派生字段修复任务（`repair_strategy: recompute`）会把缓存字段刷成当前值。若把 `opening_shipped_qty` 当派生量重算，它会随着 `delivered_qty` 增长而变大 → **与已挂行交付重复计算**。

对策：字段声明为 `derived: false`（快照语义，非派生），只允许建行时写一次；对账任务白名单排除；DDL 注释写明“历史快照，禁止重算”。登记为 **R18**。

**新发现 3：由此得到一条可自动化的对账恒等式**

```
计划行.delivered_qty
  = Σ(active 履约行.opening_shipped_qty)
  + Σ(delivery_lines.shipped_qty WHERE fulfillment_line_id IS NOT NULL AND 属于该计划行)
```

该等式**同时覆盖“直发期”与“编排期”**，可作为 §10 DoD 的自动化校验项；不等即为错账，可定位到具体计划行。

**新发现 4：双 FK 必须跨表一致，否则可挂错行**

OMS 模式下交付行同时有 `schedule_id` 与 `fulfillment_line_id`，跨表一致性无法用单条 CHECK 表达：

- 服务层强校验：`fulfillment_line.schedule_line_id == delivery_line.schedule_id`，不一致拒绝（`FULFILLMENT_SCHEDULE_MISMATCH`）；
- 巡检 SQL：JOIN 检出不一致行（含采购误挂，与 R10 合并监控）。

**新发现 5：重开场景让“唯一约束”必须是条件唯一**

若用 `UNIQUE(schedule_line_id)`（无条件），行全部取消后就永远无法重开。正确写法是**部分唯一索引**：

```sql
CREATE UNIQUE INDEX uq_fol_active_schedule
  ON fulfillment_order_lines(schedule_line_id)
  WHERE status NOT IN ('cancelled','closed');
```

若业务允许“同一计划行并行多条 active 行”（拆单后本就应该并行），则该唯一索引**不能存在**——此时并发保护改为**计划行级条件更新**（`orchestration_started_at` 首次写入用 `WHERE orchestration_started_at IS NULL` 的原子更新）。

> 结论：**拆单必然产生同一计划行下多条 active 行，所以不能加“单活跃行”唯一索引；并发去重只能靠计划行级条件更新 + 建行幂等键（如 `(schedule_line_id, generation_no)`）。** 这也是上一版 K4 写错的地方。

**C3.1 最终规则集（替代 C3 的 K1–K6）**

| 规则 | 内容 |
|---|---|
| M1 | 建行时机 = 首次编排决策（确认路由，或确认后的拆单/改派/部分取消/自提） |
| M2 | `opening_shipped_qty = max(0, delivered_qty − Σ其他 active 行.qty_shipped)`；首行/重开行得全量，拆分行得 0 |
| M3 | `opening_shipped_qty` 为一次性快照，不参与任何 recompute（R18） |
| M4 | 建行幂等键 `(schedule_line_id, generation_no)`；首个 `generation_no=0`，重开递增；并发由计划行级 `WHERE orchestration_started_at IS NULL` 条件更新保护 |
| M5 | 不加“单活跃行”唯一索引（拆单需要多活跃行）；`orchestration_started_at` 仅记录首次，不随重开变化 |
| M6 | 锁门：`created_at > orchestration_started_at` 的新交付必须挂 `fulfillment_line_id`，且跨表校验 `fulfillment_line.schedule_line_id == delivery_line.schedule_id` |
| M7 | 对账恒等式（新发现 3）纳入 DoD 自动化校验 |

**对 v464 的影响（相对 C3 再 +2 项）**

1. `fulfillment_order_lines` 增 `opening_shipped_qty`（快照、只读、不重算）与 `generation_no`（默认 0）；
2. `sales_order_schedules` 增 `orchestration_started_at`（可空，仅首次写）；
3. **不加** `UNIQUE(schedule_line_id)`；改为 `UNIQUE(schedule_line_id, generation_no)` + 计划行条件更新；
4. 新增跨表一致性校验与对账恒等式校验（SP2）；
5. 其余不变：`fulfillment_line_id` 可空、不全量回填、不改 `_refresh_schedule_delivery`。

##### 2.7.9.5 四次核查：头部产品根本不把“期初”放在执行行上（定稿 C4，删两个字段）

**实证一：Shopify 取消履约后，是“为取消的条目新建一张履约单”**

> “After cancelling a fulfillment, a new fulfillment order is created consisting of the line items from the cancelled fulfillment.”
> “When you cancel a fulfillment, the system creates new fulfillment orders for the cancelled items so they can be fulfilled again.”
> “If a fulfillment order was entirely fulfilled, then it automatically closes.”

关键点：新履约单**只覆盖被取消的那部分数量**，不包含此前已发运部分，也**没有“期初已发”字段**。

**实证二：Oracle 把“剩余量”留在行级操作上，不搬历史**

> “Cancel Remaining Quantity… cancel the quantity that Order Management hasn't shipped.”
> “You can't revise the part of the line that Order Management already fulfilled, but you can cancel the remaining quantity that it hasn't fulfilled.”

已履约部分不可改，剩余量单独取消；已履约部分不会作为“期初”注入任何新行。

**实证三：累计量放在父级汇总对象，不放在执行行**

Salesforce 的累计与终态在 `OrderItemSummary` 上，用数量公式派生：

> `FULFILLED — (Quantity > 0) & ((QuantityOrdered - QuantityCancelled) <= QuantityFulfilled)`
> `CANCELED — (Quantity = 0) & (QuantityCancelled > 0) & (QuantityReturned = 0)`

`FulfillmentOrderLineItem` 只持有**自己作用域内**的数量；跨行的累计由 Summary 承担。

**由实证推出的结论：C3.1 的 `opening_shipped_qty` 是多余的，且是我们自己造出来的问题**

| 我方对象 | 对应头部产品 | 累计量归属 |
|---|---|---|
| `sales_order_schedules`（父） | `OrderItemSummary` / 订单行 | **累计在这里**（`delivered_qty` 已存在） |
| `fulfillment_order_lines`（执行行） | `FulfillmentOrderLineItem` / 新 FulfillmentOrder | **只持自己作用域** |

我们已有父级累计（`delivered_qty` 由 `_refresh_schedule_delivery` 按 `schedule_id` 聚合全部交付行），所以执行行**不需要期初快照**：

- 执行行 `qty_shipped` = Σ(挂在该行下的交付行 `shipped_qty`)，建行即为 0；
- 计划行 `delivered_qty` = Σ(该计划行全部交付行 `shipped_qty`)，**已有逻辑，一行不改**；
- 两条口径天然不互相污染，也就不存在“双算”。

**C4 规则集（替代 C3.1 的 M1–M7）**

| 规则 | 内容 |
|---|---|
| N1 | 建行时机 = 首次编排决策（确认路由，或确认后拆单/改派/部分取消/自提） |
| N2 | 执行行作用域**只含本次决策分到的量**：`qty_requested` = 决策分配量；已发运历史**不进执行行** |
| N3 | 执行行 `qty_shipped` 只按挂在其下的交付行聚合，**无期初字段**；`opening_shipped_qty` 取消 |
| N4 | 计划行 `delivered_qty` 保持现有语义（按 `schedule_id` 聚合全部交付行），不按履约行聚合 |
| N5 | **取消 `generation_no`**：重开 = 为剩余量新建一张作用域行，靠 `decided_at` 与状态区分，不需要“代数” |
| N6 | 幂等键 = `(schedule_line_id, decision_key)`，`decision_key` = 触发该决策的事件标识（拆单请求 id / 路由结果 id / 改派指令 id），重放不会重复建行 |
| N7 | 锁门：`orchestration_started_at` 之后的新交付必须挂 `fulfillment_line_id`；跨表校验 `fulfillment_line.schedule_line_id == delivery_line.schedule_id` |
| N8 | 状态派生而非独立存储：`fulfilled` 判定用 `qty_requested − qty_cancelled ≤ qty_shipped`；`cancelled` 用 `qty_requested > 0 且全部取消`（照抄 Salesforce Summary 公式，避免状态与数量不一致） |

**两条守恒/对账公式（替代 C3.1 那条带 opening 的公式）**

```
① 计划行.delivered_qty = Σ(delivery_line.shipped_qty WHERE schedule_id = 该计划行)   -- 现有逻辑，不改
② 计划行.promised_qty  ≥ 建行前已发量 + Σ(active 执行行.qty_requested)              -- 预防超分
```

②中的“建行前已发量”仅在**建行时校验**用，由当次 `delivered_qty` 计算得出，**不落库**。

**为什么 C4 比 C3.1 更好（不是简化偏好，是消除了一整类风险）**

| 项 | C3.1 | C4 |
|---|---|---|
| `opening_shipped_qty` | 有 | **无** |
| R18（快照被重算） | 有 | **消失** |
| 拆分行双算 | 靠公式修正 | **结构上不可能** |
| `generation_no` | 有 | **无** |
| 重开语义 | 代数递增 | 新建作用域行（与 Shopify 一致） |
| 幂等 | 靠唯一索引 | 靠 `decision_key`（更准，可回放） |
| 对账公式 | 含 opening，跨两期 | 单条按 schedule 聚合，与现状一致 |
| 迁移/回填 | 无 | **仍然无** |

**对 v464 的最终影响（v15 修正：比 v12 少 2 个字段、多 1 个预留 FK）**

| 表 | 新增 | 不新增 |
|---|---|---|
| `fulfillment_order_lines` | `schedule_line_id`（必填 FK）、`decision_key`（幂等，unique with schedule_line_id）、`decided_at`；`qty_shipped` 语义改为**物化缓存**（见 §2.7.9.8 O1） | ~~`opening_shipped_qty`~~、~~`generation_no`~~ |
| `delivery_lines` | `fulfillment_line_id`（可空）+ 部分索引 | — |
| `sales_order_schedules` | `orchestration_started_at`（可空，仅首次写） | — |
| `inventory_reservations` | 复用已有 `demand_object_type` + `demand_object_id` + `demand_line_id` 挂载（`demand_object_type` 增枚举值 `sales_order_schedule` / `fulfillment_line`，属数据配置非新增列；见 §2.7.9.8 O2） | ~~`fulfillment_line_id` 新列~~ |

**§12 第 15 条改判为采纳 C4。**

##### 2.7.9.6 五次核查：拆分/部分履行时五家一律“搬量建新行”，SAP 连开方式量都不落表（C4 加固，零字段改动）

上一节只验证了“取消”与“累计归属”。本节专门核查**拆分、部分履行、取消剩余、重开**四种增量动作，看是否有任何一家在原执行行上写“期初已发”。

**实证一：Shopify 拆分 = 把数量“搬进”新履约单（不是改原行）**

> `fulfillmentOrderSplit` — “Splits FulfillmentOrder objects by **moving the specified LineItem objects and quantities into a new fulfillment order**.”
> “If the original fulfillment order can't be split due to its current state, then the mutation **creates a replacement fulfillment order** instead.”
> “When requesting partial fulfillment, Shopify **splits the original fulfillment order into two**: one with the submitted items and another with the remaining unsubmitted items.”

即：拆分/部分履行都产生**新的作用域行（新单）**，原单只保留自己那部分；`remainingFulfillmentOrder` 仅在原地点确有剩余条目时返回，状态 `OPEN`。**没有任何“期初已发”字段。**

**实证二：Salesforce 的 `OriginalQuantity` 是“本行最初分到的量”，不是历史已发**

> `FulfillmentOrderLineItem.Quantity` = “Current quantity … equal to the **original quantity minus any canceled quantity**.”
> `OrderItemSummary.QuantityFulfilled` — “Fulfilled quantity … **This quantity can no longer be canceled**.”
> `OrderItemSummary.QuantityOrdered` — 含“最初下单量 + 后续追加量”。

对应关系：我方 `qty_requested` ↔ `OriginalQuantity`（作用域原始量），`qty_cancelled` ↔ 已取消量，跨行累计 ↔ `OrderItemSummary`。执行行**从建行起已发量就是 0**，累计只在父级。

**实证三：Oracle 拣货不足量时也是“拆行”，差额另建一行**

> 拣货确认数量小于请求量时，“pick confirm **splits the delivery line**: 原行保留已确认量（Staged / Pick Confirmed），**新行数量为请求量与确认量之差**，状态 Backorder。”
> “You can't revise the part of the line that Order Management already fulfilled, but you can **cancel the remaining quantity** that it hasn't fulfilled.”

物理层同样是“差量建新行”，不在一行里同时记“已发”和“剩余”。

**实证四：SAP 的开方式量（offene Menge）是算出来的，不落表**

> `VBEP` 计划行主键 = `VBELN + POSNR + ETENR`（销售凭证 + 行 + 计划行号），交货单按 due list 从计划行生成。
> 实务口径：开方式量由“订单量 − 已交量”**实时计算，不存表**（SAP 社区一致口径）。

这正是 C4 的“累计归父级、执行行只持作用域”的 SAP 版本；也解释了为什么 `delivery_line.schedule_id` 必须恒必填——物理行必须指回承诺行才能算出 open qty。

**五家增量动作横向对照**

| 动作 | SAP | Oracle | Salesforce | Shopify | 我方 C4 |
|---|---|---|---|---|---|
| 部分履行 | 交货单按计划行部分交付，open 由计算得出 | 拆交付行，差额 Backorder 新行 | 新 FulfillmentOrder / 行，`OriginalQuantity` 留原行 | 拆成两张履约单 | **新建作用域行**，`qty_requested` = 本次分配量 |
| 拆分 | 新交货单，不改订单行 | REST split，生成新行 | 新 FO + 新行 | `fulfillmentOrderSplit` 搬量 | 同上 |
| 取消剩余 | 拒绝/删除未交计划行 | Cancel Remaining Quantity | 取消量写 Summary，行数量减少 | 取消后为取消条目**新建**履约单 | 执行行 `qty_cancelled` 累加，超 `qty_requested − qty_shipped` 拒绝 |
| 重开 | 新建计划行/新交货 | 新拆分行 | 新 FO | 新建履约单 | **新建作用域行**（N5） |
| 期初已发字段 | 无（计算） | 无 | 无 | 无 | **无** |

**结论：C4 与五家头部产品同构，字段零改动。只新增两条实现注意**

| 编号 | 注意点 | 依据 |
|---|---|---|
| I1 | `qty_requested` 语义固定为“本次作用域最初分到的量”（对应 SF `OriginalQuantity`）；`qty_cancelled` 只能在 `qty_requested − qty_shipped` 内累加，已发部分不可取消 | SF：“QuantityFulfilled … can no longer be canceled”；Oracle：“已履约部分不可改” |
| I2 | 拆分/部分取消/重开一律“新建作用域行 + 原行保留自身作用域”，**禁止原地改 `qty_requested`**，否则 `decision_key` 幂等与审计链失效 | Shopify：split 是 move into a new FO；Oracle：拆行不改原行 |

> 证据来源：Shopify `fulfillmentOrderSplit`（shopify.dev）、Shopify “Build fulfillment solutions”、Salesforce `OrderItemSummary` / `FulfillmentOrderLineItem` 对象参考、Oracle “Cancel Sales Orders”、Oracle Shipping Execution “pick confirm splits the delivery line”、SAP `VBEP` 表结构。

##### 2.7.9.7 面向“只有 ERP”与“ERP+OMS 并存”两类客户：C4 副作用审查 + 14 场景推演

**一、头部产品按客户形态分三档，C4 正好是三档的公共子集**

| 客户形态 | 代表产品 | 承诺层 | 执行行 | C4 对应行为 |
|---|---|---|---|---|
| **只有 ERP**（不建独立 OMS） | NetSuite、D365 SCM、SAP（未上 OMS） | 有（计划行 / 交期行 / delivery schedule） | **不单设**，交货单行即执行锚点 | 不产生独立分配结果 → **不建执行行**，写路径与现状 100% 一致 |
| **ERP + OMS 并存**（同厂或套装） | Oracle Fusion（OM 内嵌）、SAP + OMS on BTP、D365 + Commerce | 有 | 有（Fusion fulfillment line） | 决策发生在确认/排程 → 按决策建行 |
| **只有 OMS**（无 ERP 内核） | Salesforce OMS、Manhattan、Sterling、Fluent | 弱（Summary 即承诺） | **必有**（FulfillmentOrder） | 所有订单都建行，因为它没有 ERP 交货单可依赖 |

结论：C4 不是“选一种模式”，而是**按是否产生分配结果自动落档**——ERP-only 客户永不触发、OMS 客户按需触发、并存客户部分触发。这正是三档产品行为的公共子集。

**二、副作用审查（可解法 vs 只能接受）**

| # | 潜在副作用 | 触发条件 | 严重度 | 处置 |
|---|---|---|---|---|
| X1 | 锁门巡检误报：存量交付行 `schedule_id` 为空 | 历史手工交付 / 无计划行 | 中 | 巡检只纳入 `doc_type='sales_delivery'` **且**创建时间晚于 `orchestration_started_at` 的行；存量列豁免清单 |
| X2 | 中途启用编排：锁门前已发的量不在任何执行行 | 先 ERP 直发一部分，再拆单/改派 | **高** | 执行行状态只表达“本作用域”；**整行完成度一律看 `sales_order_schedules.delivered_qty`**，禁止用执行行求和判断已发齐 |
| X3 | 并发拆单超分 | 两个请求同读 `delivered_qty` 后各自建行 | **高** | 建行事务内对计划行 `SELECT … FOR UPDATE`，校验公式 ② 在同一事务完成 |
| X4 | 采购/调拨误挂销售执行行 | `delivery_lines` 销售/采购/调拨共用 | 中 | `doc_type` CHECK + 服务层校验；非销售交付 `fulfillment_line_id` 必须为空 |
| X5 | 报表按履约行求和得到“少发” | 含 X2 场景的订单 | 中 | 报表口径改为 `delivered_qty / promised_qty`；履约行只用于“待发/在途”视图 |
| X6 | 退货不回冲 `qty_shipped` | 退货/拒收 | 中 | 退货走退货单（`sales_orders`）+ 反向交货，执行行数量不变；重发 = 新作用域行 |
| X7 | 状态投影分叉（订单/行/交付三套状态） | 常态 | 中 | 保留三轴，但对外只暴露派生状态（N8 公式） |
| X8 | 全取消后重开 | 取消后又恢复 | 低 | 新建作用域行（N5），`qty_cancelled` 不回收 |
| X9 | 判断“这单要不要编排”依赖人 | 无模式字段 | 中 | 用“是否产生分配结果”机器判定，不引入配置模式 |
| X10 | 多一次 JOIN 与一行写入 | 所有编排单 | 低 | 按需建行，ERP-only 零开销 |

**只能接受的固有代价（无解法）**：① 同一订单存在两条路径，认知成本；② 一旦锁门不建议回退为纯 ERP 直发（否则巡检与报表口径要再改一次）；③ 编排单比直发单多一跳 JOIN。

**三、14 场景推演**

| # | 场景 | 路径 | 建执行行 | 关键校验 / 落点 | 结论 |
|---|---|---|---|---|---|
| S1 | 标准单、单仓全发 | ERP 直发 | 否 | `delivery_line.schedule_id` | 与现状完全一致 |
| S2 | 确认时按仓拆 60+40 | OMS | 是 ×2 | 公式 ②；`decision_key=route:*` | 正常 |
| S3 | 确认后改派换仓 | OMS | 是（新行，原行取消/关闭） | 原行 `qty_cancelled ≤ requested − shipped` | 正常 |
| S4 | 发 20 后取消剩余 40 | OMS | 否（若已有行则全取消） | `delivered=20`；`cancelled=40` | 不新建，直接取消 |
| S5 | 发齐 60 后申请补发 10 | 变更单 | 是（新行 10） | 先改 `promised_qty → 70`，再校验 ② | 走变更，不是“重开” |
| S6 | 取消 40 后重开 40 | OMS | 是（新行 40） | ② 用 `delivered_qty` 现值 | 正常 |
| S7 | 先 ERP 直发 20，再拆 40+40 | 混合 | 是 ×2 | ②：100 ≥ 20 + 80 ✓ | **执行行 `qty_shipped` 不含那 20；完成度看 `delivered_qty`（X2）** |
| S8 | 并发两次同单拆 100 | OMS | 只建一次 | 唯一键 + 行锁 | 幂等，无超分 |
| S9 | 整单退货 | 逆向 | 否 | 退货行挂原交付行 | 执行行不变 |
| S10 | 部分拒收 5 后重发 | 逆向 + 新决策 | 是（新行 5） | 拒收落退货单/异常；重发新作用域 | 正常 |
| S11 | 自提改送货 | OMS | 是（新行，原行取消） | 交付方式变更 = 新决策 | 正常 |
| S12 | 采购收货复用 `delivery_lines` | 采购 | 否 | `fulfillment_line_id` 必须空 | `doc_type` 约束兜底 |
| S13 | 全取消不发货 | — | 否（或建后全取消） | `qty_cancelled = qty_requested` | 计划行 `cancelled` |
| S14 | 退货后换货重发 | 逆向 + 新 | 是（新行） | 独立 `decision_key` | 正常 |

**四、结论与需补的 3 条实现规则**

- **对“只有 ERP”客户：零副作用**。不触发决策 = 不建行 = 现有 `shipment_service` / `_refresh_schedule_delivery` 一行不改，也不产生新巡检项。
- **对“ERP+OMS 并存”客户：唯一实质副作用是 S7（中途启用）**，且是口径问题而非结构问题。需补三条：
  - **P1**：执行行数量只表达“作用域”；任何“整行已完成/已发齐”的判断必须用 `sales_order_schedules.delivered_qty`，并写入 `sales_order_fulfillment_service` 的双读比对与报表口径。
  - **P2**：建行事务内对计划行加行锁 + 校验公式 ②，防并发超分。
  - **P3**：锁门巡检纳入条件 = `doc_type='sales_delivery'` 且交付行创建时间晚于 `orchestration_started_at`；存量、采购、调拨豁免。
- **总判断**：C4 在两类客户形态下均无结构性副作用；`delivery_line.schedule_id` 字段层面仍不强制 `NOT NULL`（存量兼容），**语义上**对“锁门后的销售交付”恒必填，由部分索引 + 巡检保证。

##### 2.7.9.8 更正：OMS 侧**有**副作用——纯 OMS 产品把“剩余量”做成一等可查询字段

上一节说“只有 ERP 零副作用”，但“OMS 侧是否零副作用”需要单独回答。重新核查纯 OMS 产品的字段设计后，结论要更正：**OMS 侧没有结构副作用，但有实实在在的运行/查询副作用**。

**实证：纯 OMS 把“还剩多少要发”放在执行行上，且可过滤**

| 产品 | 执行行上的数量字段 | 性质 |
|---|---|---|
| **Shopify** | `FulfillmentOrderLineItem.totalQuantity` / `remainingQuantity`；REST 对应 `quantity` / `fulfillable_quantity`（“units remaining to be fulfilled”） | 字段暴露、可过滤；社区口径为**递减计数器**，只有实际生成 fulfillment 才减，请求履约不减 |
| **Salesforce** | `FulfillmentOrderLineItem.OriginalQuantity` / `Quantity`（= 原始量 − 已取消量）；累计已履行在 `OrderItemSummary`，可直接过滤 | 执行行持有本行数量，Summary 持有累计 |
| **Manhattan / Sterling** | Order Release 行持有 released / allocated 数量，预留绑定在 release 上 | 执行行即分配与预留的载体 |
| **SKU.io 类 OMS** | 每行区分 fulfilled / submitted（在途未发）/ externally fulfilled | 在途量是行级可查询字段 |

对照 SAP（纯 ERP）：offene Menge 由“订单量 − 已交量”现算、不落表。**分水岭很清楚**：
- ERP 面向凭证与过账，允许 open qty 现算；
- OMS 面向“还有多少、分给谁、在途多少”，必须可索引、可过滤、可被路由与仓库列表直接消费。

C4 目前是 SAP 形状（全部派生），所以对 OMS 客户会产生以下 4 个副作用。

**OMS 侧副作用与处置**

| # | 副作用 | 表现 | 严重度 | 处置 |
|---|---|---|---|---|
| O1 | “待发量”不可索引 | 路由/波次/仓库列表需 `qty_requested − qty_cancelled − Σdelivery_line` 现算，无法走索引过滤，列表随数据量变慢 | **高** | `fulfillment_order_lines.qty_shipped` **物化为缓存列**：由 ship confirm 单一入口增量维护，提供重算脚本与巡检对账；`delivery_line` 仍是唯一真源，缓存可随时重建 |
| O2 | 预留未挂执行行 | 拆单/改派/取消后，计划行级预留不随行转移，可能出现“行已取消但库存仍被占” | **高** | 复用 `inventory_reservations.demand_object_type`（增枚举 `sales_order_schedule` / `fulfillment_line`）+ `demand_object_id` + `demand_line_id`，不新增列；ATP 期挂计划行、建执行行后切换；取消/拆分时按行释放或转移；迁移期以“计划行预留 + 行 `qty_allocated` 之和 ≤ 预留”兜底 |
| O3 | 物理事实强依赖 delivery | 纯 OMS 部署（外部 WMS/3PL 回传发货）若只更新执行行，`qty_shipped` 恒为 0、状态不推进 | 中 | ship confirm 必须原子创建/关联 `delivery` + `delivery_line`；外部回传走同一入口；**禁止直接写执行行 `qty_shipped`** |
| O4 | 在途量无行级表达 | 已释放/已备货未发运的量只能靠联表 + 状态过滤 | 低 | 用 `delivery.status ∈ released/staged` 派生；不新增字段，列表走视图 |

**不成立的担心（澄清）**：纯 OMS 场景下不存在 S7（中途启用）——所有订单都走编排，执行行作用域 = 订单行作用域，`qty_shipped` 从 0 开始累计，状态派生无歧义。S7 是**混合模式专有**问题。

**对 C4 的最小修正（不改对象结构，只加一个缓存列 + 一个 FK）**

- C4 的“数量只表达作用域、累计归父级”保持不变；
- `qty_shipped` 由“纯派生”改为“**物化派生**”（可重建缓存），满足 OMS 的过滤需求；
- 预留通过已有 `demand_object_type` / `demand_object_id` / `demand_line_id` 挂到计划行或执行行（枚举值增补，非新增列），让分配、取消、释放三者同源；
- 其余字段与 N1–N8 不变。

##### 2.7.9.9 综合对比：我方方向 vs 七家头部产品（C4 定稿视图）

**一句话定位**：SAP 的承诺层 + Oracle/Sterling 的执行行 + Salesforce/Shopify 的作用域拆分 + 一套统一物理交付层 = **四段拼装**。市场上没有单一产品同时具备这四段。

**1. 十二维对照**

| 维度 | SAP | Oracle Fusion | Salesforce | Shopify | Manhattan/Sterling | NetSuite/D365 | 我方 C4 |
|---|---|---|---|---|---|---|---|
| 承诺层 | 计划行 `VBEP` | 排程属性挂订单行 | `OrderItemSummary` | 订单行 | Order Release | 交期行 | **独立计划行（四态、可 billing）** |
| 执行行 | 无（交货行即执行） | 有 fulfillment line | 有 FulfillmentOrder | 有 FulfillmentOrder | 有 Release | 无 | **有，按需生成** |
| 生成时机 | 建交货时 | 提交即建 | 激活即建 | 下单后自动建 | 释放即建 | 建交货时 | **首次编排决策** |
| 行数量语义 | 交货行量 | 行量（可拆） | original / canceled | total / remaining | released / allocated | 交货行量 | `qty_requested`（本作用域） |
| 剩余量 | 现算 | 现算 | 行 + Summary | **字段** | **字段** | 现算 | **物化缓存（O1）** |
| 累计归属 | 计划行 | 履约行 | Summary | 订单行 | Release 汇总 | 订单行 | **计划行 `delivered_qty`** |
| 拆分 | 新交货单 | 拆履行 | 新 FO | 搬量新建 FO | 新 Release | 新交货 | **新建作用域行** |
| 取消剩余 | 拒交/删计划行 | Cancel Remaining | 行取消 + Summary | 为取消条目新建 FO | 行取消 + 释放 | 行取消 | `qty_cancelled` + 释放预留（O2） |
| 预留绑定 | 计划行/库存 | 子库存 | 可履约量 | 库存项/地点 | **Release 行** | 库存 | 计划行 → 执行行（O2 补） |
| 物理事实 | 交货单 | 发运 | Shipment | Fulfillment | Shipment | Item Fulfillment | **`delivery_line`（唯一）** |
| 逆向 | 退货交货 | 退货行 | ReturnOrder | 退货/换货 | 逆向 pipeline | RMA/贷项 | 退货单（`sales_orders`）+ 反向交付 |
| 采购/调拨 | 同一交货 | 同 | 不覆盖 | 不覆盖 | 部分 | 同 | **复用 `delivery_lines`（doc_type）** |

**2. 相对强项（对照后的真实空位）**

1. **三层同时存在且职责单一**：七家里只有 Oracle 接近，但它的排程属性挂在订单行上，没有独立承诺行；无法像我们这样把 billing 计划、确认日期、承诺量独立演进。
2. **一套物理层服务四类单据**：销售 / 采购 / 退货 / 调拨共用 `deliveries`；纯 OMS 产品普遍缺采购与调拨，ERP 产品缺执行行。
3. **按需建行是唯一同时覆盖两类客户的设计**：SAP 永远没有执行行，Shopify/Salesforce 永远有；只有 C4 能在同一模型里两种都成立。
4. **逆向落点唯一**：退货不回冲执行行，重发即新作用域行，结构上不可能双算。

**3. 相对短板（必须承认）**

| 短板 | 对标 | 补齐动作 |
|---|---|---|
| 剩余量不可过滤 | Shopify/Salesforce 字段化 | O1 物化缓存（已定） |
| 预留粒度不到执行行 | Sterling Release 级预留 | O2 用 `demand_object_type` 挂执行行（枚举值增补，非新增列；已定） |
| 无 ATP/CTP 与寻源评分卡 | Oracle ATP 规则 / D365 DOM / Sterling 评分卡 | SP3 做规则版，不做 CTP |
| 无变更单（change order） | Salesforce OrderSummary / Oracle change order | 暂用“取消 + 新行”过渡，列 P1 |
| 编排流程实例 | Oracle 一行一编排过程 | 不照搬，走工作流/波次 |
| 单据类型矩阵成熟度 | SAP | 四维矩阵够用，不追平 |

**4. 风险—收益总账**

- **收益**：一次建模覆盖“只有 ERP”“ERP+OMS”“只有 OMS”三类客户；对象不重建，写路径可渐进升级。
- **代价**：混合期多一层执行行与两处（`qty_shipped` 缓存、预留 FK）需要巡检；OMS 侧多两个字段级补丁。
- **不可逆点**：锁门后不建议回退纯直发；`decision_key` 成为幂等键后，事件源需长期稳定。

**5. 结论**：方向不落后于任何一家，且覆盖它们的并集；差距不在对象模型，而在两块工程能力——**数量字段可用性（O1/O2）** 与 **承诺能力（ATP/寻源/变更单）**。推进顺序：P0（v464 + O1/O2）→ P1（变更单、路由规则）→ P2（ATP 与寻源评分）。

##### 2.7.9.10 后续规划 ATP 是否影响 C4 决策：骨架不变，承诺层加厚 + 供应侧前置

**先回答**：**不影响 C4 的对象骨架**，但会改变三件事——承诺层字段、预留的两级语义、以及“采购在途本轮不建模”这条排期结论。

**一、为什么骨架不受影响（关键区分）**

ATP 回答的是“**能承诺多少、什么时候**”，编排决策回答的是“**从哪发、拆不拆、分几行**”。前者发生在承诺层（计划行），后者才产生执行行。

| 问题 | 所属层 | 是否产生执行行 |
|---|---|---|
| ATP/CTP 算可承诺量 | 承诺层 | **否** |
| 确认交期、拆成多条带日期的承诺 | 承诺层（1:N 计划行） | **否** |
| 分仓、改派、拆单、部分取消 | 执行层 | **是** |

所以：执行行仍按“首次编排决策”生成、累计仍归计划行、`decision_key` 仍与 ATP 无关、`delivery_line` 仍是物理真源。**N1–N8 一条不改。**

**二、会变化的四处**

| # | 变化 | 说明 | 对现有决策的影响 |
|---|---|---|---|
| A1 | 计划行增加“承诺来源与版本” | `promise_source`（atp / ctp / manual）、`atp_rule_id`、`promise_version`、`promised_at` | 纯新增列，不改结构 |
| A2 | 一条需求裂成多条带日期的承诺 | SAP `VBEP` 天然多计划行；我方已是 1:N `sales_order_schedules` | **已有结构天然支持**，执行行挂具体 `schedule_line_id` 不变 |
| A3 | 预留分两级 | `soft`（ATP 占用，未锁库存）→ `hard`（释放/拣货，锁库存） | O2 的预留挂载仍成立：复用已有 `demand_object_type` + `demand_object_id` + `demand_line_id`（ATP 期挂 `sales_order_schedule`，建执行行后切 `fulfillment_line`，仅加枚举值）；**分级载体是已有 `peg_type`(soft/hard)，不新增 `reservation_type` 列**（详见 §2.7.9 校准 2） |
| A4 | 供应侧进入关键路径 | ATP-2 需要“在途可用量”（采购在途、调拨在途、计划入库） | **§6.10 的“采购在途本轮不建模”需要改判**：至少要有在途可用量视图 |

**三、对既有结论的影响判定**

| 既有决策 | ATP 后 |
|---|---|
| C4 执行行按需建、窄作用域 | **不变** |
| 累计归计划行 `delivered_qty` | **不变** |
| 幂等键 `(schedule_line_id, decision_key)` | **不变**（ATP 不是编排事件） |
| 部分索引 + 锁门巡检 | **不变** |
| O1 `qty_shipped` 物化 | **不变**，ATP 不写执行行 |
| O2 预留挂执行行 | **部分调整**：用已有 `demand_object_type` 挂载（增枚举 `sales_order_schedule` / `fulfillment_line`），FK 语义不变；分级/到期用已有 `peg_type` / `valid_to`，零新增列 |
| 守恒公式 ② | **加前置**：`Σ active 行.qty_requested ≤ 当前 promised_qty`；承诺被 ATP 下调时必须先取消/缩减执行行（见 P4） |
| §6.10 采购在途“不建模” | **改判为 P1 前置**（ATP-2 起必需） |
| 阶段顺序 P0→P1→P2 | ATP 由 P2 前移，与“变更单/路由规则”同批（P1.5） |

**四、新增一条规则 P4（承诺变更）**

> `promised_qty` 只能通过变更单修改，且必须校验 `new_promised ≥ delivered_qty + Σ(active 执行行.qty_requested)`；不满足时先取消/缩减执行行并释放预留，禁止直接 UPDATE。

没有 P4，ATP 重算一旦下调承诺，就会与已建执行行形成“超承诺”，公式 ② 只能事后告警，无法阻止。

**五、ATP 深度分档，避免过度设计**

| 档位 | 内容 | 对 C4 的影响 | 建议 |
|---|---|---|---|
| ATP-1 | 交易可用量（现有 SP4：在手 − 预留 − 安全库存 − 冻结） | 无结构影响 | **先落地**，与 C4 同期 |
| ATP-2 | 含计划供应、分仓阈值、承诺日期倒推（Oracle/D365 级） | 需 A1–A4 与供应侧视图 | 独立里程碑，P1.5 |
| ATP-3 | CTP / 多级 ATP / 产能承诺 | 需制造与产能模型 | **不做**，只留接口 |

**六、一个反向收益**

ATP 是“承诺层不能折叠”的最强论据：若按 v7 评估把计划行折叠进订单行，ATP 的“按日期多段承诺 + 承诺版本”会被迫重新拆出来。**C4 保留独立承诺层，等于提前为 ATP 留好了位置。**

**结论**：ATP 不改 C4 骨架；真正要提前做的只有两件小事——预留分级/到期复用已有 `peg_type` / `valid_to`（**零新增列**，见 §2.7.9 校准 2）、`§6.10 采购在途` 从“缺口记录”提升为 P1 前置。其余（承诺版本字段、ATP 规则表）在 ATP 里程碑内增量添加即可。

##### 2.7.9.11 承诺与履约路由的关系：两次决策、一个回路、三条边界

**一、分工**

| | 承诺层（计划行） | 路由层（寻源/编排） |
|---|---|---|
| 回答 | 给**多少**、**什么时候** | 从**哪**发、发多少、拆不拆 |
| 输入 | 需求 + ATP | 承诺 + 候选地点 + 规则/成本 |
| 输出 | `promised_qty` / `promised_date` / `promise_source` | 分配结果 → 执行行（`qty_requested` + `decision_key`） |
| 落点 | `sales_order_schedules` | `fulfillment_order_lines` |

一句话：**承诺定“量与时间”，路由定“地点与行”**。二者是上下游，但不是单向瀑布。

**二、一个回路**

```
确认 → 承诺(ATP) → 路由 → 有分配结果才建执行行 → 预留/波次 → 交付
                     ↓ 部分失败
                回到承诺（部分承诺/拆期/取消）→ 再路由
```

- 路由结果是承诺的**可行性证明**；不满足时必须回写承诺，而不是硬建行。
- 承诺变更（客户改单、ATP 重算）→ P4 校验 → 取消/缩减执行行 → 重路由。

**三、三条边界**

1. **路由不得超承诺**：`Σ active 行.qty_requested ≤ promised_qty`（公式 ②）；超发必须走变更单。
2. **承诺不得锁定地点**：承诺只给量与日期；“从哪个仓/店发”属路由决策。允许记录“承诺基于哪个节点计算”（provenance，仅审计与重算），但不得锁定——改地点必须重算日期并走 P4（细化见 §2.7.9.12）。
3. **路由失败不得静默**：无可用源时必须回退承诺层（延期/降量/取消），禁止建 0 量行或跳过执行行蒙混过关。

**四、锁门的含义**

`orchestration_started_at` 标记**路由开始**，不是承诺完成。它保护的是“路由决策一旦发生，执行行与交付行必须成对”，与承诺计算无关。

**五、头部对照**

| 产品 | 承诺 | 路由 | 二者关系 |
|---|---|---|---|
| **Oracle Fusion** | ATP 规则（item/org/category） | sourcing rule + assignment set | **两个独立配置对象**（与我方同构） |
| **Dynamics 365** | ATP / lead time 四法 | DOM 履约组评分 → 完全/部分/未分派 | 路由结果**直接降级承诺**（回路最明显） |
| **SAP** | 计划行 `VBEP` | due list 按需生成交货 | 路由不产生独立执行行 |
| **Shopify** | 弱（无交期承诺） | routing 自动建 FO | 只有路由，没有承诺层 |
| **Salesforce** | Summary 量 | FO 按 location/method/recipient 分组 | 承诺在 Summary，路由在分组 |

**结论**：我方与 Oracle 同构（承诺/路由两套规则对象分离），并借 D365 的“路由反馈承诺”回路。这也是 ATP 落地不改 C4 骨架的原因——ATP 只动承诺侧，路由侧只受“不得超承诺”一条约束。

##### 2.7.9.12 承诺与路由是否“一体化”：规则分离，决策可分档一体（结论修正）

**先纠正一个容易混淆的点**：“一体化”有两个不同含义，混在一起就答不清。

| 含义 | 判断 | 依据 |
|---|---|---|
| **规则对象**是否合并成一张表 | **不应合并** | Oracle 的 `Order Promising Rules` 下仍是三类独立规则：ATP Rules / Allocation Rules / Sourcing Rules，“how they work together” |
| **决策过程**是否一次完成 | **可以合并，且按渠道分档** | Oracle 在一个 promising 框架内协同三类规则；D365 DOM 一次优化同时产出地点 + 数量 + 日期 + 成本 |

所以正确答案不是“是/否”，而是：**规则分离，决策按渠道决定是否一体化**。我上一节说“两次决策”只对 L1（分离档）成立，需要补上分档。

**一、四个耦合档**

| 档 | 承诺来源 | 是否同时选地点 | 代表 | 适用 |
|---|---|---|---|---|
| **L0** | 无承诺 | 只有路由 | Shopify | 无交期承诺的电商 |
| **L1** | 库存池/ATP 给量+日期 | 否，后续再路由 | SAP（计划行 + due list） | B2B 合同、长交期、批量确认 |
| **L2** | 路由评估的**最优选项**给出日期 | 是（地点+日期+成本一次产出） | D365 DOM、Manhattan Promise | B2C 电商、门店发货、时效是卖点 |
| **L3** | 承诺字段直接写在执行行上 | 是，且不可分离 | 无主流产品 | **不采用**：会丢计划行的 billing/改期独立演进 |

我方现状：**规则层 L1（ATP 与 sourcing 分离），决策层可按渠道升到 L2**。C4 的 schema 已经支持 L2——承诺在计划行、路由输出在执行行，两者可以在同一次事务内写入。

**二、L2 时承诺与执行行的写入顺序（关键）**

```
确认 → 路由评估（候选节点 × 可供量 × 运输时效 × 成本）
      ├─ 单节点可满足 → 只写 promised_qty / promised_date（provenance=该节点），不建执行行（L1 行为）
      └─ 多节点/需拆分 → 同一次写入：promised_date + N 条执行行（decision_key = promise:<决策id>）
```

也就是说：**“承诺一体化”不等于“一定建执行行”**，而是“若承诺必须依赖具体节点，就在同一次决策里把执行行建出来”。这不违反 C4 的 N1（首次编排决策）——此时首次决策恰好发生在确认环节。

**三、对上一节边界 #2 的细化**

承诺可以记录 `promised_from_location_id` 作为 **provenance（审计与重算依据）**，但不得锁定：后续改派/换仓必须重算承诺日期并走 P4。Oracle 的 sourcing rule 结果、D365 的 fulfillment option 都会留下这类依据，否则承诺不可复现。

**四、两种选择的代价（按渠道取舍，不做全局统一）**

| | L1 分离 | L2 一体 |
|---|---|---|
| 承诺精度 | 中（有量、有日期，但地点未定） | 高（日期基于真实节点与时效） |
| 确认性能 | 快（一次 ATP 查询） | 慢（每次确认跑候选评估） |
| 后续失败率 | 高（发货时才发现无货/无运力） | 低（承诺时已选节点） |
| 可复现性 | 好（承诺与路由解耦） | 需 `decision_key` + 证据快照才能复现 |
| 适用 | B2B 合同、MTO、长交期 | B2C、门店发货、当日/次日达 |

**五、结论**

1. 承诺与路由**不是天然一体，也不是必须分离**：规则对象保持分离（与 Oracle 同构），决策过程按渠道分档。
2. 我方默认 **L1**（与现行 ERP 直发一致），**B2C/门店发货渠道可开 L2**；C4 的字段与幂等键已能承载，不需要新增对象。
3. L2 开启时，承诺与执行行必须在同一事务内写入，并记录 `promised_from_location_id` + `decision_key` 作为证据；`Σ qty_requested ≤ promised_qty` 仍由公式 ② 与 P4 约束。
4. 唯一需要业务拍板的仍是渠道白名单（哪些渠道走 L2），这与 C2 待确认的 5 条路由规则是同一件事。

### 2.7.10 B2C 大量订单与履约场景的压力推演（B1–B8）

> 前提：B2C 渠道走 L2（确认即路由），因此**几乎每单都建执行行**。三层结构在 B2C 不是“可选成本”，而是固定写放大。

| # | 风险 | 机理 | 等级 | 缓解 |
|---|---|---|---|---|
| **B1** | 写放大 | 1 个 5 行订单 ≈ 5 计划行 + 5 执行行 + N 交付行 + 库存流水 + 预留，20–40 行写入；大促峰值可达数千万行/小时 | 高 | 窄表 + 批量插入；执行行与交付行同事务批量写；按时间分区 + 冷热归档；非关键投影异步 |
| **B2** | 热点 SKU 行争用 | 预留/扣减集中在爆款 `inventory_balances` 单行，形成串行队列 | 高 | 预留分桶（按 location + bucket）；原子条件扣减；售罄后短路返回，不再打 DB |
| **B3** | 超卖（TOCTOU） | 先算 `available` 再插预留，两步之间被并发穿透 | 高 | 单条 `UPDATE ... SET reserved = reserved + ? WHERE on_hand − reserved − safety ≥ ?`，影响行数 0 即失败；禁止“先查后写” |
| **B4** | 长事务 | L2 在确认事务内跑候选评估（地点×成本×时效），锁持有时间变长 | 中 | 评估在事务外完成，事务内只做条件写 + 版本校验，冲突重试 |
| **B5** | 拆单爆炸 | 多仓/多批次/多效期拆分 → N 执行行 → N 个包裹，运费与体验恶化 | 中 | 拆单上限（每单 ≤ K 行）；成本阈值（借 D365 成本因子）；超限回退部分承诺 |
| **B6** | 状态投影延迟 | 前端要秒级“部分发货”，但状态由数量派生 + 事件驱动 | 中 | 交付确认同事务更新订单级投影；详情页走读模型，不实时 join 四层 |
| **B7** | 退货率放大 | B2C 退货率 10–30%，可退量需穿透正向交付 + 在途退货 + 历史退货 | 中 | 可退量物化/视图 + 索引；退货不占用执行行（§6.12 已定），避免行数继续膨胀 |
| **B8** | 承诺时区与截止时间缺失 | “当日达/次日达”依赖 cutoff 与仓时区，当前无字段 | 中 | 计划行补 `promised_tz`、`cutoff_at`；承诺日期统一按仓时区计算 |

**结论**：B2C 的主要压力不在对象模型，而在 **B1/B2/B3 三处写入路径**。这三处必须在 v464 之外单独立项（分区、预留分桶、原子扣减），否则对象再正确也扛不住峰值。

#### 2.7.10.1 B3 超卖：用“一条 SQL 判可用”取代“先查后写”

这是三项里唯一**不需要改表**、必须在 v464 就生效的。现行风险来自应用层 `available = on_hand − reserved − safety` 计算后另起一条 INSERT，两步之间被并发穿透。

```sql
-- 预留写入口：判可用与占用在同一条语句内完成
UPDATE inventory_balances
   SET reserved_qty = reserved_qty + :qty,
       updated_at   = :now
 WHERE tenant_id = :tenant
   AND item_id = :item
   AND location_id = :loc
   AND on_hand_qty - reserved_qty - safety_stock_qty - frozen_qty >= :qty;
-- 影响行数 = 0 ⇒ 抛 OUT_OF_STOCK，禁止回退为“再查一次然后插入”
```

配套三条纪律：

1. **预留插入带幂等键**：`ON CONFLICT (tenant_id, reservation_key) DO NOTHING`（`reservation_key` 唯一索引已存在），重试不产生第二条预留。
2. **多 SKU 按 `(location_id, item_id)` 排序后依次占用**，避免交叉死锁；失败则按已占用清单逆序补偿释放。
3. **释放幂等**：以预留状态机为准（`active → released/reversed`），`WHERE status='active'` 保护，重复释放影响行数为 0 属正常结果。

> 禁止方案：`SELECT ... FOR UPDATE` + 应用层扣减。它把并发正确性押在事务隔离级别上，且热点行锁持有时间随业务变长，正是 B2 的成因。

#### 2.7.10.2 B2 热点行：分桶（常态）+ 波次预分配池（峰值）

两条路径按峰值形态选择，都只做**加法**，不动现有对象语义：

**方案 A：余额分桶（常态高并发）**

```sql
CREATE TABLE inventory_balance_buckets (
  tenant_id    TEXT    NOT NULL,
  item_id      TEXT    NOT NULL,
  location_id  TEXT    NOT NULL,
  bucket_no    SMALLINT NOT NULL,          -- 0..N-1，N 初值 8
  on_hand_qty  NUMERIC NOT NULL DEFAULT 0,
  reserved_qty NUMERIC NOT NULL DEFAULT 0,
  PRIMARY KEY (tenant_id, item_id, location_id, bucket_no)
);
```

- 写入：`bucket_no = hash(order_line_id) % N`，每个请求只打一个桶（争用降为 1/N）。
- 读可用量：`SUM(on_hand − reserved − safety) OVER buckets`，N=8 时是一次小范围聚合，可加 1 秒缓存。
- 迁移：现有 `inventory_balances` 保留为**汇总视图**；桶表为并发扣减的**缓存层**（可按总账重算）；`inventory_transactions` 仍是不变的总账与唯一真源。

**方案 B：波次预分配池（秒杀/大促峰值）**

```sql
-- 开波时扣一次总量，波内分配不再碰余额行
UPDATE inventory_balances SET reserved_qty = reserved_qty + :block_qty
 WHERE ... AND available >= :block_qty;

INSERT INTO allocation_pools (tenant_id, wave_id, item_id, location_id,
                              qty_total, qty_used)
VALUES (...);
-- 波内每单只做：UPDATE allocation_pools SET qty_used = qty_used + :qty
--                WHERE wave_id = :w AND qty_used + :qty <= qty_total;
```

- 争用从“每单一次”降为“每波一次 + 池行自增”；池行仍可用子批次再分片。
- 波次结束把 `qty_total − qty_used` 退回余额，形成闭环。
- 秒杀类可加“售罄短路”：售罄后置标记位，请求直接拒绝，不再打 DB。

> 判据：先测量再启用。单 SKU 预留 TPS 或行锁等待 P99 超过阈值时才开分桶；未达阈值走原表，避免过早引入一致性复杂度。两条路径都要求“桶/池只是**占用载体**，物理事实仍在 `inventory_transactions`”。

#### 2.7.10.3 B1 写放大：四个减量的架构动作

| # | 动作 | 做法 | 减量来源 |
|---|---|---|---|
| 1 | **波次级批量过账** | 新增 `ship_confirm_batch(wave_id, deliveries[])`，一次事务完成 N 单的状态推进与交付量回写（`WHERE delivery_id IN (...)`），复用同一领域服务 | 每单 1 次事务/1 次 round-trip → 每波 1 次 |
| 2 | **事务外异步投影** | 订单级状态、搜索索引、通知走 `outbox` 表，由批量消费者提交；主事务只写事实 | 事务内非事实行数 → 0 |
| 3 | **按时间分区 + 冷热归档** | `delivery_lines`、`fulfillment_order_lines`、`inventory_transactions` 按月分区；热区 90 天，冷区只读 | 单表体量、索引深度 |
| 4 | **订单履约读模型** | `order_fulfillment_view`（订单级：已发/未发/状态/包裹数），交付确认同事务 upsert；详情页与列表只读此表 | 四层 JOIN → 单表读 |

**不采用的两个“省行”方案**：

- **合并执行行与交付行**：两者生命周期不同（执行行承载决策与取消，交付行承载物理与签收），合并会让“计划内未发”无处表达，等于退回 SAP 两层。
- **事件溯源替代事实表**：B2C 查询要按状态/时间过滤，事件流无法直接支撑；且运维与重放成本远高于分区。

**落地顺序**（与 v464 解耦）：

| 阶段 | 内容 | 是否改表 |
|---|---|---|
| 随 v464 | B3 原子扣减、预留幂等键（`reservation_key` 已存在）、`delivery_lines.fulfillment_line_id` / `schedule_id` 部分索引 | 否（仅 SQL 与索引） |
| P0.5 | 波次批量过账、`outbox`、订单履约读模型 | 加 2 张辅助表 |
| P1 | 余额分桶或预分配池、按月分区与归档 | 加桶/池表 + 分区 DDL |

**验证门槛**（压测断言，不靠感觉）：

1. 同一 SKU 1,000 并发抢占 100 件：`成功数 = 100`、`reserved_qty = 100`、无负可用量。
2. 同一回调重放 10 次：预留数 = 1、交付量不增、`delivered_qty` 不变。
3. 波次 500 单批量过账：事务数 = 1，耗时随单数近似线性且无锁超时。

### 2.7.11 单一事实审计：7 个可写落点与 6 个漏洞（T1–T6）

**一、数量到底存在几处**

| 落点 | 角色 | 是否可写 |
|---|---|---|
| `sales_order_schedules.promised_qty` | 承诺量 | 可写（变更单 / P4） |
| `sales_order_schedules.delivered_qty` | **派生缓存** | 仅 `_refresh_schedule_delivery` |
| `fulfillment_order_lines.qty_requested / qty_shipped` | 作用域量 / **物化缓存** | 仅首次决策与 ship confirm |
| `delivery_lines.shipped_qty` | **唯一物理真源**（另有 `planned_qty` / `arrived_qty` / `posted_qty` / `rejected_qty` 分语义） | 仅交付单服务 |
| `inventory_balances.on_hand / reserved` | **派生缓存** | 仅库存过账 + 原子扣减 |
| `inventory_transactions.qty` | **库存唯一真源** | 仅过账服务 |
| 退货/拒收数量 | 逆向事实 | 仅逆向服务（不回写正向） |

**原则**：每张表只有一个写入口；派生列必须可全量重算。这条在 DB 层无法强制，只能靠服务分层 + 守卫评审。

**二、审计出的 6 个漏洞**

| # | 漏洞 | 证据 | 处置 |
|---|---|---|---|
| **T1** | **退货行可能抬高 `delivered_qty`** | `shipment_lines` 视图**包含** `doc_type='sales_return'`（`source_doc_type <> 'sales_return'`）；而 `_refresh_schedule_delivery` 的求和只按 `schedule_id + status`，**没有 doc_type 过滤** | **待验证的结构漏洞**：若退货行带 `schedule_id` 且为正数，`delivered_qty` 会被重复计入。修复：求和子查询加 `doc_type='sales_delivery'`（或改为直查 `delivery_lines` + 抬头过滤），并补一条“发 10 退 10 后 delivered 仍为 10”的对账测试 |
| **T2** | 孤儿交付行 | `delivery_lines.schedule_id` 与 `fulfillment_line_id` 均可空；销售交付行两者皆空时，货已发出但不计入任何承诺 | 巡检 SQL：`doc_type='sales_delivery' AND schedule_id IS NULL AND created_at > 锁门时间`；新数据用服务层强校验 |
| **T3** | 跨域误挂 | 采购/调拨行共用 `delivery_lines`，仅靠服务层避免带 `schedule_id` | DB 加 `CHECK`：`doc_type IN ('sales_delivery','sales_return') OR schedule_id IS NULL` |
| **T4** | 余额与流水双写丢更新 | `inventory_balances` 是聚合缓存，并发 `read-modify-write` 会丢更新 | 一律原子 SQL（`SET on_hand = on_hand + ?`）+ 版本列；每日从 `inventory_transactions` 重算对账 |
| **T5** | 幽灵预留 | 流程中断导致预留未释放，可用量虚低 | 预留加 TTL + 释放幂等 + 巡检；释放条件用状态机而非“尽力而为” |
| **T6** | 外部映射漂移 | 平台 SKU/仓编码映射表可改，历史订单引用“当前映射”导致口径漂移 | 订单落库时快照外部编码；映射表只服务新单 |

**三、一个需要明确的口径（不是漏洞但易错）**

`delivered_qty` 是**毛发量**（含后续被退货的部分）。因此“可发量 = promised − delivered”在退货后仍然正确（退货不重发），但**净销售/净履约报表必须另算**（减退货），不能直接拿 `delivered_qty` 当净额。

**结论**：对象层的单一事实成立；真正的漏洞集中在**派生列的写入口纪律**与**跨域共用表的过滤条件**。优先级：T1（先写测试验证）> T3/T2（约束）> T4/T5（并发与残留）> T6（快照）。

### 2.7.12 头部产品在高并发履约上的工程范式（细化并部分修正 §2.7.10.3）

> 前几节解决“对象怎么建”，本节回答“B2C 峰值下怎么跑”。结论先行：**三家头部不靠更重的对象模型，而靠三件工程件——异步建执行行、预留 TTL、分组批量过账。**

#### 2.7.12.1 六家做法对照

| 厂商 | 执行行何时建 | 建行方式 | 预留有效期 | 批量能力 | 并发写控制 |
|---|---|---|---|---|---|
| **Shopify** | 订单创建后，**后台 worker 跑完 order routing 才建**；且**不允许手工创建** | 自动，异步 | **10–15 分钟**（checkout 占用，未支付自动释放） | 批量履约最多 250 单/批，后台异步跑 | 库存按 location 原子扣减 |
| **Salesforce** | `OrderSummaryCreatedEvent` 触发 Flow/Apex 建 `FulfillmentOrder`，初始 `Draft → Allocated` | 事件驱动，可 Bulk API 2.0 | 由 OMS 预留策略控制 | Bulk API 2.0 批量建单与建行 | **对象级锁**：两个作业并发写同一订单，后到者抛 stale-data，靠幂等标志重试 |
| **SAP** | 计划行不存在时就绪，交货单由 **VL10 / VL10BATCH 后台作业**按到期清单批量创建 | 批量作业 | 无（交期驱动） | 按 shipping point + route + ship-to **组合合单**；条件不同则拆单 | 后台批处理 + 交货单独立对象 |
| **Oracle** | 提交后生成履约行，编排过程的采购/预留/发运任务是**异步任务** | 异步任务链 | 预留可配置 | 计划进程批处理 | 编排任务串行 |
| **Manhattan** | 波次规划时批量分配 | 波次级批量 | 分配有效期 | 波次批量分配/释放 | 节点级预留 |
| **我方（现状）** | L2 在**确认事务内同步**建行 | 同步 | 有 `valid_to` 但无 soft/hard 分级、无按分钟自动释放作业 | 单笔过账 | 行锁 |

#### 2.7.12.2 五个校准（对前文方案的修正）

**校准 1：L2 的执行行应异步创建，不塞进确认事务。**

Shopify 的原文是“订单创建后由后台 worker 完成路由，然后创建一个或多个履约单”；Salesforce 也是事件触发建 FO。这说明**“承诺即时可见、执行行秒级后到”是行业常态**，而我们原方案把路由评估 + 建行放在确认事务里，正好制造 B4（长事务）。

调整为：

```
确认事务：写承诺（promised_qty/date） + 写 outbox 事件（decision_key = event_id）
          → 立即返回 202 / orchestration_status=pending
worker：消费 outbox → 路由评估 → 建执行行（幂等键 = event_id）
```

- 不新增状态字段：`orchestration_started_at IS NULL` 且承诺已确认 = pending，可直接派生。
- 所有“剩余量”查询**必须以计划行为准**，不得假设执行行已存在（与 P1 口径一致）。
- 建行延迟目标：P99 < 5s；超时进补偿扫描队列。

**校准 2：预留必须有 TTL —— 载体是已有 `valid_to`，不新增列。**

Shopify 的 checkout 预留在 10–15 分钟内自动释放；我们需要同样的“到期自动释放”，但**不需要新增 `expires_at`**：`inventory_reservations` 已有 `valid_to`（`inventory_reservation.yaml` L412），且 `expire_reservations()` 已按 `valid_to` 批处理。落地口径（与 §2.7.15.2、§2.7.16.3 一致）：

| 需求 | 载体（已存在） | 用法 |
|---|---|---|
| 到期时间 | `valid_to` | `soft` 预留 = `now + 15min`；`hard` 预留 = `NULL`（永久）或不早于承诺交期 |
| 软/硬分级 | `peg_type`（hard / soft，L344） | 写入时区分；扫描作业只回收 `peg_type=soft` 且 `valid_to < now` 的行 |
| 幂等键 | `reservation_key`（唯一索引 L529） | 同一来源重复投递只落一行 |

- 不新增 `expires_at` / `reservation_type` / 额外过期索引；`expire_reservations()` 保持“按 `valid_to` 删/置 cancelled”的现有语义，仅补 `peg_type=soft` 过滤。
- 与 §2.7.9.10 的 A3 合并结论：**预留零新增列**（原 `reservation_type` 方案作废，改用 `peg_type`）。

**校准 3：批量过账按“分组键”批，不是按波次一刀切。**

SAP 的 collective processing 是按 `shipping point + route + ship-to` 组合；条件不同则拆单。对应我们的接口形状应改为：

```
ship_confirm_batch(group_key, deliveries[])
-- group_key = (ship_from_location_id, carrier_id, ship_to_party_id)
```

同组一次事务，跨组分开；避免大波次单事务锁范围过大，也避免把不同承运商混在一个事务里。

**校准 4：订单级投影要乐观并发 + 幂等重试，不要行锁。**

Salesforce 的对象级锁经验：两个作业写同一订单的不同字段也会失败，靠幂等标志重试。我们的 `order_fulfillment_view` upsert 与交付确认并发时同理：加 `version` 列，`WHERE version = :expected`，失败重试，不升级为行锁（否则把 B1 的吞吐问题搬回 B4）。

**校准 5：合单不是功能缺口，是事实层缺口 —— 见 §2.7.13（判断已修正）。**

#### 2.7.12.3 落地清单（可直接转任务）

| 项 | 内容 | 阶段 |
|---|---|---|
| 1 | `inventory_reservations` **不加列**：`expire_reservations` 改用已有 `valid_to`（TTL）+ `peg_type`(soft/hard) + `reservation_key` 唯一索引（三者均已存在）；v464 只补计划行 `promise_type` | v464 |
| 2 | 确认路径改“写承诺 + outbox”，返回 202；新增 `orchestration_worker` | P0.5 |
| 3 | `ship_confirm_batch(group_key, deliveries[])`，替代逐单过账 | P0.5 |
| 4 | `order_fulfillment_view` 带 `version` 乐观并发 | P0.5 |
| 5 | 定时作业：`expire_reservations`、`rebuild_qty_shipped`、`reconcile_delivered_qty`（T1 对账） | P0.5 |
| 6 | 余额分桶 / 波次池、按月分区 | P1 |
| 7 | 同客户多单合单交付 | §12 待办 |

**结论**：三家头部的证据一致——高并发下它们**没有加对象，只加了工程件**：异步建行（Shopify/SF）、预留 TTL（Shopify）、分组批处理（SAP）。我们的四段模型不需要因此改动；TTL 用已有 `valid_to` 承载，v464 的净新增只有计划行 `promise_type`，预留表**零新增列**。

### 2.7.13 合单不是功能缺口，是事实层缺口（订单 ↔ 包裹 M:N）

> 结论先行：合单是 B2C 的**高频重点场景**，且比“缺一个合并按钮”严重——它暴露出我方 `deliveries.order_id` 单值假设与行业“订单 ↔ 包裹多对多”模型冲突。**表结构必须在 v464 预留，规则可放 P1。**

#### 2.7.13.1 三种“合单”必须分开

| 语义 | 做法 | 是否影响订单/支付/发票 | 代表 |
|---|---|---|---|
| **A. 订单合并** | 两张订单并成一张 | 影响（支付、优惠券、发票归属） | 极少采用，通常禁止 |
| **B. 合单发货** | 多张订单的货装进同一包裹/同一运单 | **不影响**，单证仍分开 | 聚水潭、管易云、SAP collective delivery |
| **C. 平台合单承接** | 平台侧已合单，回传一个运单号给多笔订单 | 不影响 | 淘宝“子订单多包裹”、ISV 回传包裹成分 |

我们只做 **B 与 C**；A 不做。

#### 2.7.13.2 实证：这不是边缘场景

- **聚水潭**支持四种合单方式：手动合并、智能合单规则自动合并、售后单反向触发、API 外部合并；目标明确写着“同一买家多单共用一个快递单号、减少物流成本、提升打包效率、避免客户收到多个包裹”。
- **淘宝开放平台**对 ISV 的要求是“子订单拆成多个包裹后回传包裹信息及**包裹对应成分**”——平台侧模型就是**订单 → 包裹多对多**，包裹携带成分（订单行）。
- **SAP** 的 collective delivery 明确可“把多张销售订单合成一张交货”。
- **通用物流数据模型**是 `1 Order → N Fulfillments → N Packages → N Labels`，且**运单号属于包裹，不属于订单**。

#### 2.7.13.3 我方模型的三处假设与冲突

| 假设 | 现状 | 冲突 |
|---|---|---|
| 一张交货单只服务一张订单 | `deliveries.order_id` 单值 | 合单时无处安放第二张订单 |
| 一张交货单 = 一个包裹 | `waybill_no` / `tracking_no` 在抬头 | 一票多箱（大件）无法表达（另记，见 §2.7.13.7） |
| 行归属哪张订单 | **`delivery_lines.order_line_id` 已存在** | ✅ 可作为真源，这是唯一能救的地方 |

好消息：数量账不受影响。`delivery_lines.schedule_id` 按行挂各自计划行，`_refresh_schedule_delivery` 按 `schedule_id` 聚合，合单后每条行仍归属原计划行，**`delivered_qty` 依旧正确**。

#### 2.7.13.4 最小结构调整（v471 只做这一步；`order_id` 已可空）

```sql
-- 语义改为“主订单（可选，仅用于展示与兼容）”，归属真源 = 行上的 order_line_id
-- 注：deliveries.order_id 现状已为 nullable（delivery.yaml），无需 ALTER；v471 仅做校验放宽与索引

-- 成员订单由行反查
SELECT DISTINCT ol.order_id
  FROM delivery_lines dl
  JOIN sales_order_lines ol ON ol.id = dl.order_line_id
 WHERE dl.delivery_id = :delivery_id;
```

配套三条约束：

1. **物理一致性**：同一 `delivery` 内所有行 `ship_from_location_id` 必须相同（同仓/同店才可能同包）。
2. **服务层放宽**：`shipment_service.create_shipment` 现在要求“所有行属于抬头订单”，需改为“允许跨订单，但每行必须解析出唯一 `order_line_id`”。
3. **幂等键**：承接平台合单时以 `(tenant, platform, waybill_no)` 去重，重复回传不新建包裹。

#### 2.7.13.5 合单规则（P1，不做进 v464）

可合并需同时满足：

- 同 tenant、同 `ship_from_location_id`、同 `ship_to`（收货人 + 地址 + 电话一致）；
- 同承运商与物流产品、同一时间窗（建议 ≤ 24h）、同温层、同增值服务（保价/签收要求一致）；
- 均已确认且未发货、无未付尾款、非跨境/非保税（监管账册不可混）；
- 单包裹订单数上限（建议 ≤ 20）与件数/体积/重量上限；
- 禁合：不同物流产品、不同温层、任一单已部分发货、含不可混装品类。

运费分摊按行金额/重量/体积规则计算，挂 P1 的 `delivery_order_links(delivery_id, order_id, freight_share)`；v464 不做金额分摊。

#### 2.7.13.6 逆向与财务影响

- **退货**：按行 `order_line_id` 回原订单，不受抬头影响；合单退货只拆出该订单的行。
- **整包拒收**：按行拆回各订单，各自生成拒收/退货事实（补进 §6.12）。
- **签收凭证**：一张包裹一张签收，但凭证需能反查到多个订单（按行展开）。
- **库存过账**：按行过账，天然正确；**发票**仍按订单开，物理合单不改变单证归属。

#### 2.7.13.7 另一个洞（本轮不做，单独记录）

`waybill_no` 挂在交货单抬头，等于“一交货单 = 一包裹”。跨境/大件“一票多箱”需要在抬头下挂箱级记录。**结论（v29/v30 定稿）：不建 `delivery_packages` 新表**——箱已有实体 `handling_units`，只需补 `handling_units.delivery_id`（箱归属交货单）与 `handling_unit_items.delivery_line_id`（箱内容明细），即“一票多箱”的最小事实表达，随 §2.7.16.3 净增量清单同批落地；箱级回传规则列 §12 待办。

#### 2.7.13.8 分期与判断修正

| 阶段 | 内容 |
|---|---|
| **v471**（历史代号 v464） | `deliveries.order_id` **已可空**（`delivery.yaml` 现状即 nullable，无需改）；仅做行归属校验放宽、`delivery_lines.order_line_id` 加索引 |
| **P1** | 合单规则、平台合单承接接口、运费分摊、整包拒收分摊 |
| **P2** | 一票多箱规则（箱级回传；事实层用 `handling_units` + `handling_unit_items`，不建 `delivery_packages`） |

**判断修正**：上一节写的“合单记录不做”是错的。正确结论是——**结构现在预留（成本极低，仅一次 ALTER + 校验放宽），规则放 P1**。若等到有需求再改，存量交货单抬头都要迁移，且合单事实无法追溯。

### 2.7.14 B2C 场景全量扫描：10 个遗漏（G1–G10）

> 按“是否影响数量账 / 是否影响完成度判定 / 是否只是缺字段”排序。G1 是唯一的结构性项（展开层级）；G2–G5 是配置闸门；其余是缺字段或缺对象。

| # | 场景 | 现模型 | 缺口性质 | 等级 |
|---|---|---|---|---|
| **G1** | **组合品/捆绑履约** | `item_structure_explode_service` 只放行 production 用途、且无业务调用方；订单行父子字段（`parent_line_id`/`component_no`）已存在但未接 BOM | 展开点错（应在**订单行父子层**） | 高 |
| **G2** | **虚拟/服务行**（充值、服务、备注行） | 开关 `type_definitions.delivery_relevant` 已存在且完成度已尊重，缺的是**数据配置 + 编排闸门** | 编排上线后若不判，服务行会卡完成度 | 中（V1 已闭环） |
| **G3** | **风控挂起（hold）** | 通用挂起表 `holds`（`rule_hold.yaml`）已存在（`object_type`+`record_id`+`rule_key`，active=`released_at IS NULL`），未接编排闸门 | 缺的是“编排前置判定”，不是字段 | 高 |
| **G4** | **预售/定金** | 无 `promise_type`；预留虽有 `valid_to`，但无 soft/hard 分级与到期释放动作 | 定金单预留无法跨 15–30 天；尾款支付无触发点 | 高 |
| **G5** | **渠道库存配额** | 可用量只有物理口径 | 大促缺“线上/门店/B2B 各留多少”的控制层 | 高 |
| G6 | 发货后改地址/拦截 | 通用 `change_requests` 已存在（`target_object_type`/`reason_code`/`status`），未接交付域 | 只需把 `target_object_type='delivery'` 接上，不建新对象 | 中 |
| G7 | 换货 | `document_type` 类别枚举只有 `return`，**无 `exchange`**；也无“换货单→新履约”关联 | 需补枚举值 + `sales_orders.replacement_of_order_id` | 中 |
| G8 | 退货到店（BORIS）/ 缺货补发 | 退货 = `sales_orders`（`document_type_id` → `document_category=return`），`deliveries.return_to` 已有；未限制退货入库地点类型 | 缺地点类型校验，不缺对象 | 中 |
| G9 | 一票多箱 | 抬头 `waybill_no`/`tracking_no` 已有，`handling_unit` + `delivery_line.hu_no` 已有；缺箱级回传 | 只在 `handling_units` 补 `tracking_no`，不建包裹表 | 中 |
| G10 | 大件预约配送时段 | 交付无时间窗字段 | 家具/家电类无法承诺时段 | 低 |

#### 2.7.14.1 G1 组合品：展开在「订单行（父子）」（v26 定稿）

**为什么不是计划行，也不是执行行**

- **计划行不行**：`sales_order_schedule.yaml` L12 / L301 明示「数量只有一个量 `promised_qty`，**单位 = 订单行 `uom_id`**」；在计划行另放成分 item/uom 会直接破坏这条既有契约。而 `delivered_qty` 与超交判定都按计划行整行聚合（`shipment_service.py` L1139–1142 `SUM(qty)`、L1505–1506 `remaining = promised − delivered`），多成分共行必然单位混合。
- **执行行不行**：N 条成分执行行共用组合品的 1 条计划行，同样污染上述两处 `SUM(qty)`，超交与自动 `completed` 同时失真；要修就得把两个唯一写入口改成 BOM 感知换算，违反 R-SF-05「禁止增量算术」。
- **订单行可以，而且结构已存在**：`sales_order_line.yaml` L911 `parent_line_id`（原文“上级订单行（只有展开出的子行有值）”）、L983 `component_no`（“配置实例内的组件路径键，同一父行内唯一”）、L15–16“层级只用 `parent_line_id` 表达，`line_no` 仍纯数字”。配置定价已在用（`configuration_price_service` 的 `component_no` = root/键）。**不需要新增任何层级列**。

**修正后的方案**

| 项 | 做法 |
|---|---|
| 展开位置 | 首次编排（订单确认后）：组合品**父行** → 按 `usage='sales'` 生效 BOM 生成**子订单行**（`item_id`=成分，`qty`=套数×用量，`parent_line_id`=父行 id，`component_no`=组件键） |
| 父行 | `qty` 仍是套数；价格、开票、退货、销量口径都在父行 |
| 子行 | `billing_relevance='none'`（字段见 L1250）+ 金额 0，避免收入/税额双计；`line_no` 仍纯数字 |
| 计划行 | 每条子行各自建 `schedule_kind='delivery'` 计划行，单位 = 子行 `uom_id` → **R-SCH-3、公式 ①②、R-DN-1 全部零改动、零单位换算** |
| 完成度 | 父行存在 active 子行时派生为 `not_applicable`，不进分子分母（`sales_order_fulfillment_service._line_status` 加一条判定） |
| 可用量 | 组合品层 = `min(floor(成分可用 / 用量))`，只在查询层聚合，不落库存 |
| 展示 | 父行交付进度 = 子行聚合；不建“套”级计划行，避免多一条永不完成的行 |
| 阶段 | P0 展开 + 父行 not_applicable；v464 **零新增层级列** |

**需要同步的 5 条约束**

1. **不双计**：子行 `billing_relevance='none'` + 金额 0；促销、税额、报表按“父行有子行则只算父行”聚合。
2. **父行不进完成度分母**（新增判定），否则订单永远 `partial`。
3. **BOM 组件可为服务**（`item_structure.yaml` L13 R11/R16）→ 该子行行类型 `delivery_relevant=false`，不建计划行（与 G2 同一闸门，按子行行类型判）。
4. **行数膨胀**：行数 = 订单行 × 成分数，1 万单/日场景要按成分行数做容量断言。
5. **退货**：B2C 按父行整退、逆向展开到子行核算；子行不单独对外退，避免销量双计。

**前置能力缺口**

- `item_structure_explode_service.explode_item` 当前 `usage != 'production'` 直接返回空集合（L125–145），而 `meta/schemas/item_structure.yaml` L128 写“销售用途已接入订单展开”——**文档与实现不一致**；该服务全库无业务调用方（仅 `engineering_change_service` 复用其日期函数 `_covers`）。
- 放开 `usage='sales'`（结构行本就允许存 sales，见 yaml L136），以 `explode_item(item_id, usage='sales', qty=套数)` 为唯一入口，`total_qty` 直接作为子行 `qty`，编排层不重写数量公式。

**实施顺序**：P0 放开 sales usage → 确认后展开子行（父行置 `not_applicable`）→ 子行建计划行 → P0.5 套数视图派生 → P1 `substitutes` / `fixed_qty` 边界。

#### 2.7.14.2 G2 虚拟/服务行：开关已存在，缺的是数据与编排闸门（v25 修正）

**核查结论（V1 已闭环）**

- 开关已存在：`type_definitions.delivery_relevant`（`meta/schemas/line_type.yaml` L143–147，等价 SAP TVAP-LFREL），读取时 `COALESCE(...,1)` 默认真。
- 完成度已尊重它：`sales_order_fulfillment_service._line_status`（L254–256）无交付计划行时，`delivery_relevant=false → not_applicable`；`_order_status`（L271–285）只统计 fulfilled / not_started / partial，`not_applicable` 天然不进分子分母。
- 建单已拦截：`sales_order_guard_service` R-SCH-16（L117、L2021–2028）禁止对 `delivery_relevant=false` 的行建 delivery 计划行。
- **现网无风险**：全库无生产代码自动生成 delivery 计划行（只自动生成 billing，`sales_order_guard_interceptor` L341–367），delivery 计划行一直靠子表手工录入。G2 是编排上线后的**前摄闸门**，不是现网 bug。

**修正后的调整（比 v24 更小）**

1. **不加** `sales_order_lines.fulfillment_required`——与 `delivery_relevant` 重复，v464 净增少 1 列。
2. 数据配置：service / text / freight / misc 行类型置 `delivery_relevant=false`；material / free_of_charge 保持 true（赠品仍要发货）。
3. 编排闸门：worker 建计划行/执行行前复用同一判定；把 `sales_order_guard_service._load_line_schedule_context`（L2128–2139）的取值抽成 core 单点（如 `meta/core/line_type_policy.py`），避免第二份 SQL。
4. 执行行服务加不变式：`FulfillmentOrderLineService.create_lines` 对 `delivery_relevant=false` 的行拒绝（该服务目前无生产调用方，零迁移成本）。
5. 历史巡检：列出 `type=service/text` 却存在 `schedule_kind='delivery'` 计划行的订单，人工确认后 cancel 计划行（不动 `delivered_qty` 口径）。
6. 行级覆盖（同行类型部分要发）留 P2，现在不加。

#### 2.7.14.3 G3 风控挂起：在编排前置一道闸

**v29 已修订**：撤销 `sales_orders.hold_status`，复用通用 `holds`（`object_type` + `record_id` + `rule_key`，active = `released_at IS NULL`），零新增主干列。worker 取事件时按行判 hold：命中则不建执行行、不预留；hold 只拦动作，**不改** `delivered_qty` 与完成度口径；**禁止 hold 期间直接取消订单**（会丢真实订单）。判定顺序与行级作用域见 §2.7.17.1。

#### 2.7.14.4 G4 预售/定金：TTL 与触发点都要变

**v28/v29 已修订**：计划行加 `promise_type`（stock / preorder / backorder，仅承诺语义）；定金/尾款**归开票计划**（§0.19、§6.9），不放在承诺层。预留截止复用已有 `valid_to`（**不新增 `expires_at`**）；尾款支付事件写 outbox 触发编排；**未付尾款禁与现货合单**（§2.7.13.5）。`promised_date` 当前 `required:true` 与“预售日期未知”冲突，需放宽为可空（§2.7.17.2）。

#### 2.7.14.5 G5 渠道配额：在可用量之上加一层“配额”

**v29 已升级**（静态 `cap_qty` 在并发下必超卖）：

- 规则表 `inventory_allocation_rules` 扩为 `scope_level`（channel / category / item）+ `scope_id` + `priority` + `cap_qty` + 生效窗口；**越具体越优先**（item > category > channel，同分比 `priority`）。
- 新增 `inventory_quota_ledger`（`rule_id` / `period_key` / `used_qty` / `cap_qty`），占用走原子条件扣减 `UPDATE ... SET used_qty = used_qty + n WHERE used_qty + n <= cap_qty`；promise 时扣，取消/超时释放。
- `available_for_sale(channel) = min(物理可用, 选定规则配额剩余)`；只读聚合，不落库存余额。
- 与 B3 原子扣减、预留 TTL 同一批实现（同一套条件扣减范式）。详见 §2.7.17.3。

#### 2.7.14.6 其余四项（P1/P2，简述）

- **G6 改地址/拦截**：不修改已发交付行；复用 `change_requests`（`target_object_type='delivery'` + `reason_code`），补 `external_ref_no` / `external_status` 两个回执字段；**不新增 `cutoff_at`**（窗口判定实时读 `delivery_slots` / `calendar_shift`，v39 D4）。承运商回执与截止见 §2.7.16.1。
- **G7 换货**：退货单（`sales_orders`，`document_category=return`）行带 `replacement_action`；替换单为 `sales_orders(document_category=exchange)`，头 `replacement_of_order_id` 指回退货单，退货单头 `exchange_mode`（advance / after_receipt）；差价走已有 `credit_memo` / `debit_memo`。
- **G8 BORIS**：退货复用销售订单 + `deliveries(doc_type='sales_return')`；入库地点取 `deliveries.return_to`（可门店），门店判定 = `location_type='warehouse' + warehouse_role='store'`；原行引用 `sales_order_lines.reference_line_id`（已存在）。**跨店提货（同法人，下单店≠提货店）不属于 BORIS，须走“调拨交付 → 到店 → 提货”两段（§2.7.19.3）；跨法人仍不做（V8）。**
- **G10 预约时段**：新增 `delivery_slots`（location / window_start / window_end / capacity / reserved_qty / cutoff_at）+ `deliveries.delivery_slot_id`；`delivery_window_start/end` 仅作下单快照冗余。

#### 2.7.14.7 对 v464 的净增量（v27 收敛；**v28 已修订，以 §2.7.16.3 为准**）

**v30 定稿**：唯一净增量清单见 §2.7.16.3（v30 增补：`sales_order_schedules.promised_date` 放宽为可空、`sales_order_lines` 增 `credit_action`/`inventory_disposition`/`replacement_action` 三列、`sales_orders.source_order_id`/`refund_mode` 可空列、`document_category` 增 `exchange`；`reference_line_id` 已存在无需新增）。v26 拟增的 `hold_status`、预留三列、`delivery_window_start/end`（升级为 `delivery_slots`）均已撤销/升级。R-SCH-3、公式 ①②、R-DN-1 均不变。

**总结**（v26 定稿）：B2C 真正的结构性漏洞只有一个——**组合品展开**，且落点是**订单行父子层**（字段已存在，只差 BOM 展开接线）；G2 服务行是**配置 + 闸门问题**（`delivery_relevant` 与完成度聚合都已就绪，现网无自动建计划行路径）。其余八项是缺字段或缺辅助对象。这也解释了为什么“头部产品的对象数量并不比我们多”：它们把这些差异放在**展开、配额、挂起、预售**四个配置层，而不是新增主干对象。

### 2.7.15 其余缺口的依赖分层与独立项细化（v27）

> 结论：G1/G2 是结构项（已定稿）；**G3/G4/G5 与 G7/G8 强耦合**于编排/承诺链与逆向链，必须随主链一起设计；**G6/G9/G10 相互独立**，可单独立项、单独排期。核查还发现 G3/G4/G6/G9 在 v24 的“新增对象/新增列”假设大部分可以撤销——四项都能挂在既有通用对象上。

#### 2.7.15.1 依赖分层矩阵

| 层 | 缺口 | 为什么在这一层 | 前置依赖 | 能否独立交付 |
|---|---|---|---|---|
| **A 编排/承诺链** | G3 风控挂起 | 必须在“建计划行 / 建执行行 / 占预留”之前判定 | 编排 worker（G1/G2 同一入口） | 否 |
| A | G4 预售/定金 | 改预留有效期与尾款触发点，与编排同一事务边界 | G3 闸门、预留 TTL | 否 |
| A | G5 渠道配额 | 只改 `available_qty(channel)` 单一聚合点，但口径须与承诺一致 | 可用量 API 单点（SP4） | 部分（规则表可先建） |
| **B 逆向链** | G7 换货 | 换货 = 退货 + 新履约，需要“替换单”关联与销量口径 | 退货链（`sales_orders` + `document_category=return`） | 否 |
| B | G8 BORIS | 依赖退货入库地点校验与货权规则 | 同 G7 | 否 |
| **C 独立** | G6 在途改址/拦截 | 只写 `change_requests`，不碰数量账 | 无（仅需 delivery 存在） | **是** |
| C | G9 一票多箱 | 只在箱级补归属与回传字段（`handling_units.delivery_id/tracking_no/carrier_name` + `handling_unit_items.delivery_line_id`），抬头与数量账不变 | 无（`handling_unit` + `delivery_line.hu_no` 已存在） | **是** |
| C | G10 预约时段 | 只给交付单加时间窗，承诺/执行链路零改动 | 无 | **是** |

**分层判据**：是否改变**数量账或完成度口径**。改变 ⇒ A/B（必须与主链同批设计、同批回归）；不改变 ⇒ C（可独立排期、独立验证、独立回滚）。

#### 2.7.15.2 四项假设纠错（撤销新增对象/新增列）

| 缺口 | 原假设（v24） | 核查事实 | 修正 |
|---|---|---|---|
| **G3** | 新增 `sales_orders.hold_status` + `hold_reason` | 已有通用挂起表 `holds`（`rule_hold.yaml`）：`object_type` + `record_id` + `rule_key`，唯一索引 `uq_holds_active` 只在 `released_at IS NULL` 时生效；文件头 L4 明示“单据侧不落 hold_state 冗余列”，释放 = 写 `released_by`/`released_at` 不删行（历史可追溯） | **零新增列**。以 `object_type='sales_order'` + `rule_key`（如 `credit_check` / `fraud_review`）挂起，编排闸门只查“是否存在 active hold”。**V2 已结案**：`object_type` 为自由文本，v464 起约定覆盖 `sales_order` / `sales_order_line` / `sales_order_schedule` / `delivery` |
| **G4** | 预留新增 `expires_at` / `reservation_type` / `idempotency_key` | `inventory_reservation.yaml` 已有 `valid_from`(L403) / `valid_to`(L412，注释“过期批处理依据”)、`peg_type`(hard/soft, L344)、`reservation_key`(唯一索引 L529)；`expire_reservations()`(L630) 已按 `valid_to` 批处理 | **预留零新增列**。`valid_to` = 尾款截止；`peg_type=soft` 表定金占位；`reservation_key` 作幂等键。唯一新增是计划行 `promise_type`（stock/preorder/backorder） |
| **G6** | 新增 `delivery_change_request` 对象 | 已有通用 `change_requests`：`target_object_type` / `target_object_id` / `target_revision_no` / `reason_code` / `summary` / `status` / `applied_revision_no`，审批通过后经统一写漏斗生效 | **不建新对象**。`target_object_type='delivery'`，指令类型落 `reason_code`（reroute / intercept / return_to_sender）；只有需要独立查询承运商回执号时才加 `external_ref_no`（可选） |
| **G9** | 新增 `delivery_packages` 表 | 已有 `handling_unit`（HU/LPN：`handling_units` / `handling_unit_items` / `hu_transactions`），`delivery_line` 已有 `hu_no` / `hu_type`(L363/L372)；抬头 `deliveries.waybill_no` / `tracking_no` 已有 | **不建新表**。**V3 已结案（结论翻转为“必须归属”）**：`handling_units` 补 `delivery_id`（可空）+ `tracking_no` / `carrier_name`，一行跨多箱用 `handling_unit_items.delivery_line_id`；`delivery_line.hu_no` 降为“主箱”展示；`deliveries.waybill_no` 语义收敛为“主运单号” |

#### 2.7.15.3 独立项细化（G6 / G9 / G10）

**G6 在途改址 / 拦截（P1，零新表）**

| 项 | 约定 |
|---|---|
| 写入对象 | `change_requests`，`target_object_type='delivery'`，`target_object_id=deliveries.id`，`target_revision_no` 记录受理时的单据版本 |
| 指令类型 | `reason_code` ∈ reroute / intercept / return_to_sender（配置值，不加枚举列） |
| 状态流 | submitted → approved → applied / failed；`applied_revision_no` 回写生效版本 |
| 数量账影响 | **零**。不写 `inventory_transactions`、不改 `delivery_line.shipped_qty`、不改 `delivered_qty` |
| 承运商回执 | 有独立回执号时写 `external_ref_no`（可选列）；无则写 `summary`，不阻断 |
| 禁止项 | 已 shipped 的交付行禁止直接 UPDATE 地址/数量（与 §2.5.1 change order 口径一致）；拦截后若需退货，走逆向链而不是本地改数 |
| 验收 | 一张既有表 + 一条状态流，交付单零新增指令字段 |

**G9 一票多箱（P1，零新表）**

| 项 | 约定 |
|---|---|
| 箱模型 | 箱 = `handling_units`（HU/LPN）；箱内明细 = `handling_unit_items` |
| 交付↔箱 | `delivery_line.hu_no` 是“该行货在某箱”的分配；一票多箱 = 1 `delivery` + N `handling_unit` + 按箱拆分的 `delivery_line` |
| 箱级回传 | `handling_units.tracking_no` / `carrier_name`（可空）；抬头 `waybill_no` = 主运单，`tracking_no` 保留兼容 |
| 对账 | 箱级件数/重量汇总须等于抬头汇总；不一致只告警，不阻断开单 |
| 箱归属（**V3 已结案**） | `handling_units.delivery_id`（可空外键）必加；一行跨多箱再经 `handling_unit_items.delivery_line_id` 表达 |
| 验收 | 零新表；箱级轨迹可查询；抬头 `waybill_no` 语义唯一 |

**G10 大件预约时段（P2，独立）**

| 项 | 约定 |
|---|---|
| 字段 | `deliveries.delivery_window_start` / `delivery_window_end`（可空） |
| 与月台预约的区别 | `transport_appointment` 是**仓库月台**预约（不产账、不建任务、不改单据状态），不能承载“面向收货人的到家时段”；两者不许复用 |
| 生效范围 | 由配置控制（大件类目 / `delivery_mode=home_delivery`），不新增枚举列、不改 `delivery` 状态机 |
| 承诺链影响 | 只作为承诺输出的一部分展示；不参与 `promised_qty` 计算、不改 `delivered_qty` |
| 验收 | 2 个可空列，承诺/执行/对账公式零改动 |

#### 2.7.15.4 强耦合三项的接口约定（G3 / G4 / G5）

1. **G3 闸门位置**：worker 取到编排事件后、创建计划行/执行行之前判定。存在 active hold ⇒ 不建行、预留保持 `soft` 并延长 `valid_to`；hold 释放 ⇒ 事件重新入队；判定为拒绝 ⇒ 走取消。**禁止 hold 期间直接取消订单**（会丢真实订单）。
2. **G4 触发点**：尾款支付事件写 outbox 后触发编排；`promise_type=preorder` 的 soft 预留 `valid_to` = 尾款截止；未付尾款禁与现货合单（§2.7.13.5）。`backorder` 用同一枚举表达缺货待补，不新增状态。
3. **G5 接入点唯一**：只在 `available_qty(channel)` 内做 `min(物理可用, 配额剩余)`，只读聚合、不落库存；禁止渠道各自拼 SQL（与 §2.4.3 SP4 一致）。
4. **同批回归**：三项都改“能否建行/能占多少”，必须与 G1/G2 编排闸门共用同一套回归（建行数、预留量、完成度三组断言）。

#### 2.7.15.5 v464 净增量再收敛（v27；**v28 修订见 §2.7.16.3**）

**新增可空列（5 组）**

| 列 | 归属缺口 | 说明 |
|---|---|---|
| `sales_order_schedules.promise_type` | G4 | stock / preorder / backorder |
| `sales_orders.replacement_of_order_id` | G7 | 换货替换单指向原单；来源标记 `replacement` 不计二次销量 |
| `delivery_slots` 新表 + `deliveries.delivery_slot_id` | G10 | 时段容量实体化（`delivery_window_*` 仅快照，见 §2.7.16.3） |
| `handling_units.delivery_id` / `tracking_no` / `carrier_name` | G9 | 箱归属 + 箱级回传 |
| ~~`deliveries.order_id` 改可空~~ | 合单 v23 | **已可空**（现状即 nullable），无需迁移；仅需行归属校验放宽 |
| `change_requests.external_ref_no`（可选） | G6 | 仅当需要独立查询承运商回执号 |

**撤销的假设**：`sales_orders.hold_status`（复用 `holds`）、预留 `expires_at` / `reservation_type` / `idempotency_key`（复用 `valid_to` / `peg_type` / `reservation_key`）、`delivery_packages` 新表（复用 `handling_unit`）。

**零新增主干列**：G1 组合品（`parent_line_id` / `component_no` / `billing_relevance` 已有）、G2 服务行（`delivery_relevant` 已有）、G3 风控、G8 BORIS（`deliveries.return_to` 已有）。

**v30 结案**：V2（`rule_hold.object_type` 是自由文本 string，可直接取 `sales_order` / `sales_order_line` / `sales_order_schedule` / `delivery`）、V3（`handling_unit` **必须**加 `delivery_id`，一行跨箱再经 `handling_unit_items.delivery_line_id`）均已确认，见 §2.7.18。

### 2.7.16 头部产品对照：G3–G10 的八种范式（v28）

> 调研对象：SAP SD 交货冻结、Oracle Fusion OM Holds / ATP 规则、IBM Sterling hold type、Salesforce OMS Exchanges、Shopify Deferred Purchase Options / Fulfillment、Manhattan 渠道 protection level、Oracle LPN 与 Xstore Returns、Nash Delivery Windows。
> 只记录**会改变我们结论**的点。总判断：**五项范式验证了 v27 的复用结论（G1/G2/G3/G6/G8），四处需要升级或归位（G4 定金、G5 配额、G9 箱归属、G10 时段）**。四段模型、公式 ①②、R-DN-1 不受影响。

#### 2.7.16.1 逐项对照

| 缺口 | 头部范式 | 我们的做法 | 结论 |
|---|---|---|---|
| **G3** 风控挂起 | SAP 交货冻结是**单据上的 block 字段**，可落订单头/行/计划行；Oracle/IBM 用**独立 hold 表 + hold type**，按单据配类型 | 复用 `holds`（`object_type`+`record_id`+`rule_key`，active=`released_at IS NULL`） | **成立**（Oracle/IBM 范式，优于 SAP 字段式：可多规则并存、历史可追溯）。补两点：① `object_type` 取值须覆盖 `sales_order` / `sales_order_line` / `sales_order_schedule` / `delivery`；② **行级挂起必须让建行判定与完成度判定都按行生效**，不能只判头 |
| **G4** 预售/定金 | Shopify 把预售拆成 `billingPolicy`（收款节奏：定金/尾款/发货时扣款）与 `deliveryPolicy`（履约时间未知），挂商品变体/订单行 | 计划行加 `promise_type`，定金靠它 + 预留 TTL | **需归位**：定金是**收款节奏**问题，不是承诺语义。定金/尾款走 §0.19 的 `sales_order_billing_plan`（v465，deposit / balance 两个 milestone）；`promise_type` 只表达 stock / preorder / backorder。零新增列，但 **v465 开票计划范围必须含定金/尾款** |
| **G5** 渠道配额 | Manhattan `protection level`（渠道/品牌/区域/客群，可按品类/单品覆盖）；Oracle ATP 规则按物料→物料组织→组织/品类，**越具体越优先** | 静态 `cap_qty` + `available = min(物理可用, 配额剩余)` | **需升级**：静态上限在并发下必超卖，且无层级覆盖。规则表加 `scope_level`（channel/category/item）+ `priority`（具体优先）；新增 `inventory_quota_ledger` 做**原子占用/释放**（`UPDATE ... WHERE used_qty + n <= cap_qty`），promise 时扣、取消/超时释放 |
| **G6** 发货后改址/拦截 | Oracle 只在**未发货**时接受 ship-to 变更并保留原/新地址；发货后只能走**承运商拦截**（UPS Delivery Intercept，须派送前） | 复用 `change_requests`（`target_object_type='delivery'`+`reason_code`） | **成立**，补两个回执字段：`external_ref_no`（承运商请求号）、`external_status`（pending/success/failed）；`cutoff_at` 不落本表（v39 D4：拦截截止实时读 `delivery_slots.cutoff_at` / `calendar_shift`，避免双源）。`applied` 前禁止直改原地址；失败必须回退 |
| **G7** 换货 | Salesforce 用 `ReturnOrder` + exchange order，支持**非等价换货**；SAP ARM 支持未收货先发（先发后收，第三方资料未验证） | `sales_orders.replacement_of_order_id` + `document_type` 增 `exchange` | **方向对但不够**：补 `exchange_mode`（advance / after_receipt）。差价用已有 `credit_memo` / `debit_memo` 结算，**零新增对象**；`exchange` 需在 `type_definitions` 增 `document_category='exchange'` 枚举值 + 一条单据类型数据 |
| **G8** 退货到店 | Xstore 凭 Web Order ID 查原单、记录 Dropoff 门店；OMS 退货单带退款方式与处置 | 复用退货单，只校验入库地点类型 | **不充分**：还需①原单/原行引用（`sales_orders.source_order_id` + 已存在 `sales_order_lines.reference_line_id`）；②退款去向 `refund_channel` 与退货形态 `refund_mode`；③可售/残损处置走 `inventory_transactions`；④盲退（无原单）策略配置。入库地点复用 `deliveries.return_to` |
| **G9** 一票多箱 | Oracle **LPN 必须分配给 delivery** 才能装车；SAP HU 挂交货单；Shopify 一个 fulfillment 可有多个 tracking，但**无 package 对象** | 复用 `handling_unit` + `delivery_line.hu_no`，箱级加 `tracking_no` | **v27 的 V3 结论翻转为“必须”**：箱必须有交付归属 → `handling_units.delivery_id`（可空）；一行跨多箱用 `handling_unit_items.delivery_line_id` 关联，`delivery_line.hu_no` 降为“主箱”展示。**仍不建 delivery_packages 表** |
| **G10** 大件时段 | Nash 的 delivery window = 地点 + 起止 + `maximumCapacity`，可预占；SAP DAS 按时段容量排程 | 交付单加 `delivery_window_start/end` | **需实体化**：两列无法表达容量与抢占 → 新增 `delivery_slots`（location / window_start / window_end / capacity / reserved_qty / cutoff_at），交付单加 `delivery_slot_id`；`delivery_window_start/end` 仅作下单快照冗余 |

#### 2.7.16.2 三类结论

1. **被验证（零改动）**：G3 独立 hold 表、G6 通用 change_requests、G8 复用销售订单（退货类型）+ `deliveries.return_to`、G1 订单行父子展开、G2 `delivery_relevant`。
2. **被归位**：G4 的定金从“承诺层”移到“开票计划层”（v465 范围扩大），`promise_type` 保留但只做承诺语义。
3. **被升级（v27 低估）**：G5 需要原子配额账、G9 需要箱→交付外键、G10 需要时段实体、G6 需要外部回执字段、G7 需要换货模式与差价结算。

#### 2.7.16.3 修订后的 v464 净增量（唯一清单；覆盖 §2.7.14.7 与 §2.7.15.5，v30 增补）

| 变更 | 归属 | 说明 |
|---|---|---|
| `sales_order_schedules.promise_type` | G4 | stock / preorder / backorder（仅承诺语义） |
| `sales_order_schedules.promised_date` 放宽为可空 | G4 | 预售/日期未定；当前 `required:true` 是硬冲突 |
| `sales_orders.replacement_of_order_id` + `exchange_mode` | G7 | 换货关联 + 先发后收/先收后发 |
| `sales_orders.source_order_id` + `refund_mode`（均可空） | G8 | 退货/换货单指回原订单；physical / credit_only |
| `sales_orders.refund_channel`（可空） | G8 | 退款去向 original_payment / store_credit / none；与 `refund_mode`（是否物理收货）正交 |
| `sales_order_lines.qty_authorized` + `credit_action` / `inventory_disposition` / `replacement_action` | G8 | 批准量（授权后只读）+ 三轴正交；处置实际执行落 `inventory_transactions` |
| `type_definitions`：`document_category` 增枚举值 `exchange` + 一条 exchange 单据类型数据 | G7 | 数据配置，非新增列；`sales_orders.document_type_id` 指向该行 |
| `change_requests.external_ref_no` / `external_status` | G6 | 承运商回执；截止时点读 `delivery_slots.cutoff_at`（v39 D4，不加列） |
| `handling_units.delivery_id` / `tracking_no` / `carrier_name`；`handling_unit_items.delivery_line_id` | G9 | 箱归属 + 箱级回传 + 行箱关联 |
| `item_structure.bundle_fulfillment_policy` / `bundle_ship_mode`（可空，默认 `explode_only` / `ship_independent`） | G1 | 成品优先/展开策略 + 三级发运模式；存量不变 |
| `delivery_slots` 新表 + `deliveries.delivery_slot_id` | G10 | 容量/已占/截止；`delivery_window_start/end` 保留为快照 |
| `inventory_allocation_rules`（`scope_level` / `priority`）+ `inventory_quota_ledger` 新表 | G5 | 层级配额 + 原子占用/释放 |
| `inventory_reservations.demand_object_type` 增枚举 `sales_order_schedule` / `fulfillment_line` | O2 | 数据配置，非新增列；预留挂载从计划行切换到执行行（`demand_object_id` / `demand_line_id` 已存在） |
| ~~`deliveries.order_id` 改可空~~ | 合单 v23 | **已可空**（现状即 nullable），无需迁移；仅需行归属校验放宽 |
| （已结案）退货行 `reference_line_id` | G8 | 已存在，无需新增；`return_reason` 亦已存在 |

**仍然撤销**：`sales_orders.hold_status`、预留 `expires_at`/`reservation_type`/`idempotency_key`、`delivery_packages` 新表、`delivery_change_request` 新对象、`return_orders` / `return_order_lines` / `return_line_dispositions` 三张退货表（v30 归一销售订单）。
**零新增列**：G2 服务行、G3 风控、G8 入库地点（复用 `deliveries.return_to`）；G1 由“零新增列”改为 2 个配置列（v37 修正）。

> **边界说明**：本清单只覆盖 G 系列缺口对 **v464** 的净增列。`channel` / `order_source` 属 SP0 字典字段（§0.3）；`sales_order_billing_plan` 属 **v465**（§6.9）；退货单/行**零新表**（v30 归一 `sales_orders` + `sales_order_lines`）。

#### 2.7.16.4 阶段与同批关系

- **P1（随编排/逆向链）**：G3 闸门（含行级作用域）、G4 定金归开票计划、G5 配额账、G7 换货模式、G8 退货到店引用与处置。
- **P2（独立）**：G1 组合品策略列、G6 外部回执字段、G9 箱归属、G10 时段实体。
- **同批建议**：`inventory_quota_ledger` 与 B3 原子扣减、预留 TTL 同一批实现（同一套 `UPDATE ... WHERE` 条件扣减范式），避免两种并发范式并存。

### 2.7.17 相关缺口（G3/G4/G5 + G7/G8）细化方案（v29）

> **为什么不能独立**：这五项共享三样东西——① 同一个编排 worker 的**判定顺序**（hold → 配额 → 预留 → 建行）；② **同一事务边界**（任一失败必须整单回退，不能只回退一半）；③ **同一组回归断言**（建行数、占用量、完成度）。拆开做会出现“先上配额后上 hold ⇒ 被挂起订单仍占配额”这类顺序缺陷，所以按“一个批次、四个里程碑”交付。

#### 2.7.17.1 G3 闸门：对象、顺序、权限

| 项 | 结论（代码已核实） |
|---|---|
| 现有能力 | `RuleHoldService` 已有 `apply` / `release` / `is_held` / `active_holds`；active 由 `released_at IS NULL` 派生；`apply` 幂等靠部分唯一索引；**现消费方只有库存盘点与案例 GRC，销售编排路径零消费** ⇒ 工作是“接闸门”，不是“建表” |
| object_type 取值 | `sales_order`（头级，拦全部行）/ `sales_order_line`（行级，只拦该行）/ `sales_order_schedule`（计划行级，预留用）/ `delivery`（发运前） |
| rule_key 取值 | `credit_check`、`fraud_review`、`ar_overdue`、`payment_pending`、`exchange_credit`、`compliance` |
| 判定顺序 | 头级 active hold ⇒ 直接不建行；再判行级 ⇒ 只跳过该行；再判 `sales_order_schedule` 级 ⇒ 不占预留。**顺序不可交换**（头级优先，避免行级漏判） |
| 完成度口径 | **澄清 v28**：hold **只拦截动作**（建行/预留/发运/开票），**不改变** `delivered_qty` 与完成度公式；行级 hold 只影响该行的“可推进性”展示，不影响分母 |
| 释放权限 | `released_by` 必填；`credit_check` 需 AR 角色、`fraud_review` 需风控角色、`payment_pending` 允许支付回调自动释放 |
| 与取消 | hold 期间**禁止取消订单**（会丢真实订单）；先 release 或标记 rejected 再取消 |
| 观测 | 按 `rule_key` 的 active 数、挂起时长 P95、自动释放率；超时未释放升级为 case |
| 验收 | ① 头级 hold 时 worker 不产生计划行/执行行；② 行级 hold 只少建该行；③ 并发重复 apply 只有 1 条 active；④ release 后重新入队可正常建行且不重复 |

#### 2.7.17.2 G4 预售/定金：先解决日期必填冲突

| 项 | 结论（代码已核实） |
|---|---|
| **硬冲突** | `sales_order_schedules.promised_date` 当前 **`required: true`**（`sales_order_schedule.yaml` L281–L285）。预售“交货日期未知”无法表达 ⇒ 必须先允许空（`required: false`），并同步放宽依赖它的守卫，而不是塞一个远未来日期 |
| 定金落点 | 定金/尾款不进承诺层：`sales_order_billing_plan`（v465，**文件尚未创建**）+ milestone（deposit / balance / on_shipment），比例、到期日、触发事件 |
| 现网线索 | 计划行已带 `billing_amount` / `billed_amount`（L722 索引），说明计费字段暂寄在计划行；拆对象时需迁移这两列，不能双写 |
| 预留 | `valid_to` = 尾款截止 + 宽限；到期由既有 `expire_reservations()` 释放；`promise_type=preorder` 保持，行状态按既有枚举流转（**V4 已结案**：无 `expired`，到期用 `cancelled`） |
| 尾款未付 | **不新增闸门**：到发运时点若未付清，`apply(rule_key='payment_pending')`，复用一个 G3 闸门 |
| 与合单 | preorder 行禁入合单（§2.7.13.5），因为库存未定 |
| 验收 | ① 定金订单可建行且 `promised_date` 为空；② 到期未付 ⇒ 预留释放、计划行终止、定金退款可发起；③ 付尾款 ⇒ soft→hard 且发运不再被 `payment_pending` 拦；④ 被释放订单不产生执行行 |

#### 2.7.17.3 G5 配额：层级解析 + 原子账

**解析算法**：按 specificity 打分（item=3 > category=2 > channel=1），同分取 `priority` 小者；无命中规则 = 不限额。**只在** `available_qty(channel)` 内做 `min(物理可用, cap − used)`，不落库存、不动预留。

| 对象 | 关键列 |
|---|---|
| `inventory_allocation_rules` | `channel`、`scope_level`、`scope_id`、`location_group_id`(可空)、`cap_qty`、`used_qty`、`priority`、`valid_from/to` |
| `inventory_quota_ledger` | `rule_id`、`schedule_id`、`qty`、`status`(active/released/consumed)、`expires_at`；唯一键 `(rule_id, schedule_id)` 保幂等 |

**原子占用**：`UPDATE ... SET used_qty = used_qty + :n WHERE id = :id AND used_qty + :n <= cap_qty`，`rowcount = 0` 即拒绝；同事务写 ledger。释放路径：订单取消 / 计划行终止 / 超时 / 退货入库后回补。**对账恒等式**：`rules.used_qty = Σ ledger.qty(status='active')`，每日巡检。

**与预留不双扣**：配额是**渠道维度**的抽象上限，预留是**地点维度**的物理占用；配额占用不改变可用量、不产生 `inventory_transactions`。

**验收**：① N 个并发 promise 成功数 = `floor(cap/qty)`，无超卖；② 取消后 `used_qty` 精确回补；③ 同一 `(rule, schedule)` 重复占不重复加；④ 恒等式巡检恒为 0 差。

#### 2.7.17.4 G7 换货：两张单、一条链

| 项 | 约定 |
|---|---|
| 单据链 | 换货单（`sales_orders` + `document_category=exchange`，引用原单/原行）→ 替换单（`sales_orders` + `replacement_of_order_id=换货单 id`）。原行引用已有 `reference_line_id`（退货服务 L198），不必新增 |
| 模式 | `exchange_mode`：`after_receipt`（默认，收到退货再发）/ `advance`（先发后收，需 `exchange_credit` 挂起或押金） |
| 状态流 | 换货单 draft → submitted → approved → received → closed；替换单走标准订单流程，但 `after_receipt` 下**收到退货事件才建执行行** |
| 结算 | 替换单**照常计价**（保留价格与税）；原退货单出 `credit_memo`、替换单出 `debit_memo`，净额 = 差价。**不改 `billing_relevance`，不建新单据类型**（`credit_memo`/`debit_memo` 枚举已有） |
| 销量口径 | **唯一判定** = `replacement_of_order_id IS NOT NULL` ⇒ 报表排除，不新增 `order_type` 枚举 |
| 失败补偿 | `advance` 发出后退货超期未到 ⇒ 自动 `apply(rule_key='exchange_credit')` + 生成 case（复用案例中心） |
| 验收 | ① 换货单不产生二次销量/收入；② advance 模式先发可追溯；③ 差价净额为 0 时两张 memo 对冲；④ 退货超期自动挂起并出 case |

#### 2.7.17.5 G8 退货到店：判定的是 warehouse_role，不是 location_type

| 项 | 结论（代码已核实） |
|---|---|
| **关键事实** | `locations.location_type` 枚举只有 `site / warehouse / zone / bin / transit / supplier_site`，**没有 `store`**；门店 = `location_type='warehouse'` + `warehouse_role='store'`（`location.yaml` L451/L462）⇒ v28 的“校验地点类型”具体化为**校验 role** |
| 原行引用 | 已有 `reference_line_id`（`build_return_line_data` L198），不需要新增 `source_line_id` ⇒ §2.7.16.3 的待复核项可关闭 |
| 默认入库地点 | `_resolve_plant_location`（L142–152）取原计划行的 `plant_location_id`；BORIS 需允许显式传门店，且先校验 `warehouse_role='store'`，否则拒绝 |
| 处置 | 三轴：`credit_action` / `inventory_disposition`(sellable/damaged/quarantine) / `replacement_action`；结果落 `inventory_transactions`，地点=门店，可售入门店可用量 |
| 退款 | `refund_channel`：original_payment / store_credit / none（与 `refund_mode` 正交：后者决定是否物理收货）；盲退（无原单）默认拒绝，policy 允许时只给 store_credit |
| 跨法人 | P2 不做；先拒绝跨法人门店 |
| 验收 | ① 非 store 地点被拒；② 退货入库后门店可用量增加；③ 残损不进可售；④ 盲退按 policy 拒绝或只发 store_credit |

#### 2.7.17.6 交付里程碑与门禁

| 里程碑 | 内容 | 门禁断言 |
|---|---|---|
| **M1 结构** | v464 列 + `inventory_allocation_rules` / `inventory_quota_ledger` + `promised_date` 放宽 + `type_definitions` 增 `document_category='exchange'` | 迁移可空、存量不受影响；schema drift 零差 |
| **M2 编排闸门** | hold → 配额 → 预留 → 建行，单事务；幂等键 `decision_key` | 并发/顺序/幂等三组；配额恒等式 |
| **M3 预售定金** | billing plan milestone + TTL + 支付事件 | 定金全链路 + 到期释放 + 尾款闸门 |
| **M4 换货/BORIS** | 换货单链 + 门店处置 | 销量/收入/库存三口径回归 |

**顺序不可调**：M2 必须在 M3/M4 之前，否则预售与换货会绕过闸门直接建行。

#### 2.7.17.7 新增待确认（V4–V8）

- **V4** `sales_order_schedules.status` 枚举是否含 `expired`（否则预售到期用 `cancelled`）。
- **V5** `sales_order_billing_plan` 是否与 v464/v465 同批落地（**已结案**：纳入 v472，与 v471 同批，见 §9.1/§9.2）。
- **V6** 配额是否需要 `location_group_id` 维度（当前设计可空，先不做）。
- **V7** 替换单是否需要独立 `order_type`（结论：不需要，用 `replacement_of_order_id` 判定）。
- **V8** BORIS 是否允许跨法人门店（结论：P2 不做，先拒绝）。

### 2.7.18 全局一致性修订（v30）与 V1–V8 结案

> 本节是本轮“前后关联检查”的登记表：把旧版本（v26–v29）在正文残留的结论一次性对齐到 v30，避免同一文档出现双口径。
> **净增量唯一清单 = §2.7.16.3**；本节不重复列字段，只登记“改了什么、依据是什么”。

#### 2.7.18.1 修订登记

| # | 位置 | 旧结论（v26–v29 残留） | v30 结论 | 依据（代码事实 / 决策） |
|---|---|---|---|---|
| A1 | §0.3 / §0.9 / §2.4.3 / §6.1 | 新增 `order_type` 列承载 standard / return / exchange | 不新增列；用 `document_type_id → type_definitions.document_category`（新增 `exchange` 枚举） | `sales_order.yaml` 无 `order_type`；`type_definition.yaml` 已有 `document_category` |
| A2 | §6.6 整章 | `return_orders` / `return_order_lines` / `return_line_dispositions` 三张新表 | 全部撤销；退货 = `sales_orders(return)`，行 = `sales_order_lines`（`reference_line_id` + `return_reason`） | `sales_order_return_actions.py` 现有实现即此模型 |
| A3 | §2.9.5 / §2.9.2 / §6.5 | `return_order` / `return_order_line` / `fulfillment_line_holds` 列为“新建对象” | 标注撤销；hold 复用 `holds` | `rule_hold_service.py` active = `released_at IS NULL` |
| A4 | §2.9.2 / §6.6.2 / §6.6.3 | 退货头/行存 `reverse_status`、`refund_status`、`credit_amount`、`qty_*` 多列 | 头两轴派生；行只增 `qty_authorized` + 三处置列；数量由计划行/交付行/库存流水派生，金额用 `gross_amount`/`net_amount` 负号快照 | `sales_order.yaml` / `sales_order_line.yaml` 无这些列 |
| A5 | §2.6 / §6.6 | 贷项落 `credit_note_id` 指针列 | 不落指针；`reference_line_id` + L1 贷项反查 | 避免与 L1 形成双真源 |
| A6 | §2.7.14.3 / §6.5 | 独立 `fulfillment_line_holds` + `hold_status` | 复用 `holds`；hold 只拦动作，不改行状态 | v29 G3 |
| A7 | §0.19 / §6.9 / §2.9.2 / §8 / §9 | `sales_order_billing_plans`（复数表名） | 统一单数 `sales_order_billing_plan` | 命名对齐存量对象 |
| A8 | 全文 | `sales_order_schedules(kind=…)` | 统一 `schedule_kind=…` | `sales_order_schedule.yaml` 实际列名为 `schedule_kind` |
| A9 | §2.6 | 我们口径写 `credit_amount` / `charge_amount` / `inspection_required` 列 | 行金额并入 `gross_amount`/`net_amount`；费用不建列；检验要求由 `return_eligibility_rules` 派生 | 避免与 v464 增列重复 |
| A10 | §2.7.9 校准 2 / §2.7.9.10 A3 / §2.7.12.3 / §2.7.15.2 | 预留新增 `expires_at` / `reservation_type` / `idempotency_key` 三列 + 过期索引 | **预留零新增列**：`valid_to` 作 TTL、`peg_type`(soft/hard) 分级、`reservation_key` 作幂等键；`expire_reservations()` 仅补 `peg_type=soft` 过滤 | `inventory_reservation.yaml` 已有 L344/L412/L529；唯一新增为计划行 `promise_type` |
| A11 | §2.7.13.7 / §2.7.13.8 | 一票多箱需建 `delivery_packages` 子对象 | **不建新表**：`handling_units.delivery_id` + `handling_unit_items.delivery_line_id` 表达箱归属与成分 | v29 G9；`handling_unit` 已有 HU/LPN 事实 |
| A12 | §2.7.9.5–.8 / §2.7.9.10 / §2.9 / §6.6 | 预留新增 `fulfillment_line_id` 挂执行行；§2.9 又写 `source_type`/`source_id` | 统一复用已有 `demand_object_type` + `demand_object_id` + `demand_line_id`，**仅增枚举值** `sales_order_schedule` / `fulfillment_line` | `inventory_reservation.yaml` L170–L217 已有该三列；零新增列、零新字段名 |
| A13 | §2.4.3 / §2.7.17.5 | `refund_mode` 同时承载“是否物理收货”（physical/credit_only）与“退款去向”（original_payment/store_credit/none） | 拆为两个正交字段：`refund_mode`（是否物理收货）+ `refund_channel`（退款去向） | 一列两义会导致配置矩阵组合爆炸 |

#### 2.7.18.2 V1–V8 结案

| 编号 | 问题 | 结论 | 落点 |
|---|---|---|---|
| V1 | 服务行是否进履约完成度 | **已闭环**：`type_definitions.delivery_relevant` 已存在，配置 + 编排闸门即可 | §2.7.14.2 |
| V2 | `rule_hold.object_type` 是否够用 | **结案**：自由文本 string，可直接取 `sales_order` / `sales_order_line` / `sales_order_schedule` / `delivery` | §2.7.17.1 |
| V3 | 箱是否必须归属交付单 | **结案**：`handling_units` 必加 `delivery_id`；一行跨箱由 `handling_unit_items.delivery_line_id` 表达 | §2.7.15.3 |
| V4 | 计划行是否有 `expired` 状态 | **结案**：无；预售到期用 `cancelled`，不扩枚举 | `sales_order_schedule.yaml` status 枚举 |
| V5 | `sales_order_billing_plan` 落地批次 | **已闭环（v32 §9.1）**：纳入 v472，与 v471 同批发布，G4 定金不再降级 | §6.9 / §9.1 / §9.2 |
| V6 | 配额是否加 `location_group_id` | **决定**：本轮不加，设计保留可空扩展点 | §2.7.17.3 |
| V7 | 替换单是否独立 `order_type` | **决定**：不需要；`document_category=exchange` + `replacement_of_order_id` 判定 | §6.6.7 |
| V8 | BORIS 是否允许跨法人门店 | **决定**：P2 不做，先拒绝并返回配置错误 | §6.6.8 |

#### 2.7.18.3 剩余风险（v30 收口时）

1. ~~**V5 是唯一未关闭的结构性风险**~~ **已于 v32 关闭**：`sales_order_billing_plan` 纳入 v472，与 v471 同批（§9.1）；仅在取消同批时才会回退为“到期不释放”。
2. 三处置列与 `qty_authorized` 属 v471（历史代号 v464）增列，必须与 `document_category=exchange` 同一次迁移发布，否则出现“类型存在、列不存在”。
3. §6.6.3 的派生数量依赖退货交付行 `order_line_id` 回指；该列已存在于 `delivery_line.yaml`，迁移无需新增。

### 2.7.19 门店零售履约场景全量扫描（v34）

> 视角：客户旅程（下单 → 备货 → 提货/发货 → 逆向）× 门店库存口径（可售与新鲜度）。
> 结论先行：**对象层只缺 `fulfillment_pickups` 的 3 组字段**；跨店提货、截单/容量、拒单改派、陈列与新鲜度口径均为**规则缺口**，用既有对象表达，**不为门店新增订单/库存/交付主干对象**。

#### 2.7.19.1 场景矩阵（R01–R20）

| 编号 | 场景 | 现状 | 判定 |
|---|---|---|---|
| R01 | POS 即时销售（walk-in 收银） | 无 `channel` / `order_source`（v471 补）；`fulfillment_type` 在履约单头 | ⚠ 边界未声明（§12 Q1） |
| R02 | 客户留货/挂单（hold、layaway） | `inventory_reservations` + `valid_to` TTL | ✅ 规则：`demand_object_type=hold`，不建对象 |
| R03 | 代客/员工下单（assisted selling） | `order_source`（v471） | ✅ 枚举 + 审计，不建对象 |
| R04 | BOPIS 自提（含部分提货、超时释放） | §6.7 已定义 | ✅ |
| R05 | 车内取货 / 智能柜（curbside、locker） | 提货点固定为门店 | ✳ 缺 `pickup_mode` / `pickup_location_id` |
| R06 | 他人代提 | 仅有 `pickup_contact_*`（联系人，非授权人） | ✳ 缺授权人姓名/手机（核销双因子） |
| R07 | 跨店提货（同法人，下单店≠提货店） | 只定义单店备货提货 | ✳ 缺两段链路规则（调拨交付 + 提货核销） |
| R08 | 门店发货（ship-from-store） | §6.7 已定义 | ✅ |
| R09 | 门店最后一公里（门店自送 / 同城即时配） | `deliveries.carrier_name` / `tracking_no` 可用 | ⚠ 规则：允许空承运商 + 自送标记，不建承运商对象 |
| R10 | 当日达 / BOPIS 截单时间 | `locations.calendar_id` → `calendar_shift`（7 位掩码 + `capacity_factor`） | ⚠ 规则：cutoff 派生，不建列 |
| R11 | 门店日容量 / 爆单限流 | `inventory_quota_ledger`（G5） | ⚠ 规则：维度可空=全店，不建表 |
| R12 | 门店暂停接单 / 闭店 / 临时停业 | `locations.status` | ⚠ 规则：路由跳过 + 已接单改派 |
| R13 | 门店拒单超时自动改派 | `reject` 动作已存在 | ⚠ 规则：`accept_deadline` + 超时改派，不建字段 |
| R14 | 陈列/样品、安全库存、盘点差异 | `inventory_balances` 仅 `qty_on_hand` / `qty_reserved` | ⚠ 口径：冻结预留 + 参数，**不新增列** |
| R15 | 门店库存新鲜度（stale，防超卖） | 无 | ⚠ 参数：`max_staleness_minutes`，超时降级可售 0 |
| R16 | 线上下单到店退货（BORIS） | §6.6 + G8（`deliveries.return_to`） | ✅（跨店退货同策略） |
| R17 | 无原单退货（blind return） | §2.6.4 / §6.6 策略位 | ✅ 规则分支 + 限额 |
| R18 | 同店即时换货（一退一卖） | `document_category=exchange` + `replacement_of_order_id` | ⚠ 规则：两单关联、先换后检 |
| R19 | 提货时部分拒收 / 验货不合格 | 行级部分提货 + 剩余取消 | ✅ 规则：拒收转退货单 |
| R20 | 门店收货补货（DC→门店） | 采购/调拨域 | ⛔ 非订单履约，不纳入 |

#### 2.7.19.2 对象缺口（进 v471 YAML）

`fulfillment_pickups` 增 3 组字段：

| 字段 | 类型 | 约束/默认 | 用途 |
|---|---|---|---|
| `pickup_mode` | enum | `in_store`（默认）/ `curbside` / `locker` | 提货形态 |
| `pickup_location_id` | integer，可空 | FK `locations`；`pickup_mode≠in_store` 时必填 | 提货点（门店子库位/停车区/柜机），空=门店主地址 |
| `authorized_pickup_name` / `authorized_pickup_phone` | string，可空 | 两者同空或同非空（guard） | 代提授权 |

核销守卫（服务层）：`pickup_code` 必填、一次性；代提时姓名/手机齐全，手机后四位参与校验（双因子）；核销成功写 `picked_up_at` 与 `pickup_operator_id`，重复核销按幂等键拒绝。

#### 2.7.19.3 规则缺口（写入服务/闸门，不改对象）

1. **跨店提货两段式（R07）**：① 生成 `deliveries(doc_type=internal_transfer)` 调拨至提货店；② 到店入库后以新 `reservation_key`（`{demand}:{line}:{location}:{seq}`）重建预留，旧预留置 `released` 并保留审计行（v39 D2：`uq_reservation_key` 唯一索引不允许复用原 key）；③ `pickup` 只核销第二段。约束：调拨出库即释放原店预留，同一 demand 行同时最多一个 `active` 预留（服务守卫；DB 部分唯一索引待 M5 存量多活清零后再加），**禁止两地同时预留**；跨法人不做（V8）。
2. **截单与容量（R10/R11）**：`cutoff = calendar_shift 结束时间 − 处理 SLA`；日容量写 `inventory_quota_ledger(location_id, business_date)`，维度留空即全店。承诺层只读派生结果，不新增字段。
3. **暂停接单与拒单改派（R12/R13）**：`locations.status≠active` 时路由跳过；`accept_deadline = 承诺时间 − store_accept_sla`，超时自动 `reject(reason=timeout)`；仅未拣货行可改派。
4. **门店 ATS 口径（R14/R15）**：陈列/样品/安全库存用冻结预留表达（v39 D6：`demand_object_type` 枚举 `stock_display` / `stock_safety` / `quality_hold`，`demand_object_id` 指 item、`location_id` 定门店；不新增 reason 列），**不给 `inventory_balances` 加列**；查询参数 `max_staleness_minutes`，库存快照超时返回可售 0（宁可少卖不超卖）。
5. **同店换货（R18）**：允许“一退一卖”两张单在门店前端原子提交，OMS 只校验 `replacement_of_order_id` 关联与 `qty_authorized`；不建“换货单”新对象、不做 POS 事务代理。

#### 2.7.19.4 明确不做（P2 边界）

- 加盟/联营门店货权（多货主，超出单法人模型）。
- 离线 POS 与离线核销同步协议（幂等键已留扩展位）。
- 跨法人 BORIS（V8 已定）。
- 门店补货收货链（采购/调拨域）。

#### 2.7.19.5 对本文档的修订落点

| 落点 | 变更 |
|---|---|
| §6.7 提货字段表 | 增 `pickup_mode` / `pickup_location_id` / `authorized_*`（已改） |
| §9.2 T10 | 验收补 curbside/locker 提货点、代提双因子（已改） |
| §9.2 T20 | 验收补跨店提货两段式、门店能力（截单/暂停/改派）（已改） |
| §9.2 T21 | 门店 E2E 增加 R05 / R07 / R18（已改） |
| §2.7.16 G8 | 注明“跨店提货 ≠ 跨法人”（已改） |
| §6.7 超时未提 / 备货排序 | 改为“宽限期 → 回库可售 → 退款”，并补 `pickup_expires_at` 升序（v35 §2.7.20 U2/U3） |
| §9.2 T20 / M5 | T20 验收补到期未取顺序与备货排序；M5 增门店履约健康度观测（v35） |
| §12 | 新增 Q1：POS 即时销售是否纳入 OMS 履约链 |

### 2.7.20 头部产品门店履约能力对照（v35）

> 检查对象：Manhattan ActiveStore、Fluent Commerce、Oracle Retail Order Broker；与 §2.8 的 IBM Sterling / Fluent / 中国电商 OMS 互补，本节只取**门店履约**机制。
> 目的：验证 §2.7.19 的 R01–R20 清单与头部产品能力是否一致，并识别必须在规则层补齐的处理顺序。

#### 2.7.20.1 能力 × 产品对照

| 能力 | Manhattan ActiveStore | Fluent Commerce | Oracle Retail Order Broker | 我方落点 | 结论 |
|---|---|---|---|---|---|
| 门店提货（BOPIS/BORIS） | BOPIS、BORIS、reserve pickup | 履约类型 `CC_PFS`（门店拣货）/ `CC_PFDC`（仓拣货到店） | 同店提货 / 异地店提货 | `fulfillment_type=pickup` + `fulfillment_pickups` | 已覆盖（R01/R07） |
| 路边 / 自提柜提货 | curbside pickup | 提货点维度 | 提货门店 | `pickup_mode` + `pickup_location_id`（v34） | 已补齐（R05） |
| 代提 | 授权提货人 | 提货联系人 | — | `authorized_pickup_*` + 双因子核销（v34） | 已补齐（R06） |
| 跨店提货 | ship-to-store pickup | `CC_PFS` + 转运/调拨 | **ship-for-pickup**（仓/店发到客户选定门店） | 两段式 `internal_transfer` → `pickup`（v34） | 已收敛（R07），见 U1 |
| 门店发货 | ship-from-store | 履约类型区分门店/仓 | 路由选店或仓 | `fulfillment_type=ship_from_store` | 已覆盖 |
| 门店库存可见性 / ATS | 门店库存准确性、fulfillment health | position / ATS 两级汇总 | 实时库存选址 | `max_staleness_minutes` + 超时可售 0 兜底（v34） | 已覆盖（R15） |
| 拒单 / 超时改派 | rejection rates 监控 | System Rejected Fulfilment | M34 可绕过预留直接派单 | `accept_deadline` + `reject(reason=timeout)` + 仅未拣货行改派 | 已覆盖（R13） |
| 截单与日容量 | 门店产能 / 时段 | 履约日历 | 路由窗口 | `calendar_shift` 截单 + `inventory_quota_ledger` 日容量（v34） | 已覆盖（R10/R11） |
| 暂停接单 | 门店可用性开关 | 位置 INACTIVE | 门店停用 | `locations.status≠active` 路由跳过（v34） | 已覆盖（R12） |
| **到期未取处理** | 提货到期回收 | **按 `pickup_expires_at` 升序组织 wave；到期未取 → 老化阈值 → 回收进门店铺可售库存** | 提货超时取消 | 原文档仅“到期取消 → 释放预留 → 退款” | **需补顺序**（U2） |
| 备货优先级 | 订单 / 批次拣货 | 到期升序 wave | 路由优先级 | 未显式声明 | **需补**（U3） |
| 门店履约健康度 | fulfillment health、拒单率 | 履约审计 | 路由结果统计 | 未声明 | **M5 观测项**（U3） |
| 柜台退货 / 换货 | 门店退货 | 柜台退货模块 | — | 复用 `sales_orders` + `replacement_of_order_id`（v34） | 已覆盖（R18） |

#### 2.7.20.2 五条机制结论

1. **能力面一致**：R01–R20 的每一项在头部产品中都能找到对应机制，未发现我们漏掉的**主干对象**；差异集中在“处理顺序、优先级、观测指标”这类规则层。
2. **跨店提货是两段物理移动**：Oracle 称 ship-for-pickup，Fluent 用 `CC_PFS`（店内拣）+ 转运表达；两者都先产生一次库存移动再核销提货。与 v34 的“调拨 → 到店 → 核销”一致，**禁止两地同时预留**。
3. **到期未取的顺序是“先回库、后退款”**：Fluent 明确把未取件按老化阈值**回收进门店可售库存**，而非直接作废。回库让库存先恢复可售，退款按支付契约异步执行；原表述把“释放预留 → 退款”写得过近，需补宽限期与回库动作（U2）。
4. **备货顺序由承诺到期时间决定**：Fluent 按 `pickup_expires_at` 升序组织 wave，避免临期订单压在队尾；我方须在波次/备货排序中显式声明该键（U3）。
5. **履约健康度是运营指标，不是对象**：Manhattan 的 fulfillment health / 拒单率属于观测层，落指标与看板，不新增表（U3）。

#### 2.7.20.3 三处升级

| 编号 | 升级 | 依据 | 落点 |
|---|---|---|---|
| **U1** | 跨店提货统一表述为“ship-for-pickup 两段式”：前段固定 `deliveries(doc_type=internal_transfer)`，后段才是 `pickup` 核销；`fulfillment_type` 仍为 `pickup`，不为跨店单设类型 | Oracle ship-for-pickup；Fluent `CC_PFS` | §2.7.19.3 第 1 条（已一致，补术语对齐） |
| **U2** | 到期未提顺序改为：`pickup_expires_at` 到期 → 宽限期 `pickup_grace_days`（SP0 配置）→ 取消未提行 → 已拣入提货暂存的**反向入库回可售（sellable）** → 触发退款（L1 异步，§6.6.4） | Fluent 老化回收可售库存 | §6.7 超时未提条目（本次改） |
| **U3** | ① 波次/备货按 `pickup_expires_at` **升序**（临期优先），同到期按承诺时间；② 门店履约健康度（拒单率/超时率/未取率/备货时长）作为 **M5 观测项**，不建对象、不阻断上线 | Fluent 到期升序；Manhattan fulfillment health | §6.7 新增条目；§9.2 T20 验收；§9.2 M5 观测 |

#### 2.7.20.4 不照搬项

- **离线 POS 与离线核销同步**：幂等键已留扩展位，P2 不做。
- **RFID / 硬件盘点**：门店库存准确性靠周期盘点与快照新鲜度，不引入硬件依赖。
- **加盟 / 联营多货主**：超出单法人模型（与 §2.7.19.4 一致）。
- **履约健康度计分卡强制化**：只做指标观测，不做准入门槛，避免门店因评分被系统锁死。

### 2.7.21 头部产品电商履约能力对照（v36）

> 检查对象：Shopify、Salesforce Order Management、IBM Sterling OMS、Fluent Commerce、Adobe Commerce（MSI）、Manhattan Active Order。
> 目的：验证 §2.7.14 的 G1–G10 在 **B2C 电商**场景是否仍有缺口；与 §2.7.20（门店）互补，不重复提货/门店内容。

#### 2.7.21.1 能力 × 产品对照

| 缺口 | Shopify | Salesforce OMS | IBM Sterling | Fluent Commerce | Adobe Commerce | 我方结论 |
|---|---|---|---|---|---|---|
| **G1 组合品** | 组合品由应用托管；订单提交后不可加量/新增 | 仅按“地点+方式+收件人”分组，组合品不单独建模 | Bundle 三种模式：Ship Independent / Ship Together / Deliver Together | **成品库存优先，耗尽才拆成分** | `Ship Bundle Items` = Together / Separately；Together 必须同源 | **需补**：成品优先 + 发运模式（U4） |
| **G2 虚拟/服务行** | 数字商品不产生履约 | `FulfillmentOrder` 只含实物行 | 服务行走独立履约/工单 | 服务项不进履约工作流 | Virtual 不扣库存、不发货；无实物时不显示配送 | 已对齐，补“纯虚拟单零交付”闸门（U5） |
| **G3 风控挂起** | fraud analysis → hold / cancel；可 Hold fulfillment | 履约前取消/改单，变更聚合到订单摘要 | 信用/风控检查是 pipeline 一步 | 工作流状态含 `Check Fraud`，在履约前 | 支付/风控前置 | 已对齐，补原因分类与释放责任（U6） |
| **G4 预售/定金** | 原生 pre-order + Hold fulfillment | `PaymentAuthorization` 授权→捕获，支持部分捕获 | preorder/backorder 走不同 pipeline | pre-order 独立工作流，HOLD 状态向**虚拟地点**预留；**预授权仅 5–7 天** | 无原生定金 | **需补**：预授权窗口 + 虚拟地点占位（U7） |
| **G5 渠道配额** | 多 location，无渠道配额 | 靠 location/规则，无显式配额对象 | allocation rule / node group | sourcing profile + max split | 按 source 分配 | 已对齐，无需新对象 |
| **G6 改址/拦截** | 未履约直接改；已出面单作废重建；已交接只能承运商拦截 | Change Shipping Address / Change Order Summary（履约前） | change order 管线，已发运走 return/intercept | Order Revision | 履约前可改 | **需补**：三阶段门禁（U8） |
| **G7 换货** | 原生换货（Plus）/应用；门店即时换 | exchange order creation（尺码/颜色） | 门店建替换单，可复价原单 | Returns & Exchanges 模块 | RMA 换货 | 已对齐（memo 差价），补资格校验 |
| **G8 BORIS** | POS 统一栈，任意渠道退货 | BORIS 走 DOM | 门店盲退 + 退货政策校验 | 门店退货/换货 | 较弱 | 已对齐（§2.7.17.5） |
| **G9 一票多箱** | split / **merge fulfillment**；结账显示预计包裹数 | FulfillmentOrder 可按包裹拆 | 一单多 shipment/package + ship-complete 约束 | partial fulfillment + re-sourcing | 部分发货 | 已对齐，补合箱与分运粒度（U9） |
| **G10 预约时段** | 原生无时段，靠应用（容量/截单/准备时间/黑名单） | delivery group 无时段 | 安装/大件预约 | delivery options | 无 | 方向正确，补准备时间与黑名单（U10） |

#### 2.7.21.2 七条机制结论

1. **对象数量不增加**：六家头部产品同样只有 order / fulfillment / return / inventory 四类主干；差异全在“展开策略、发运模式、挂起、配额、时段”配置层。§2.7.14 的结论成立，v36 仍为**零新增主干对象**。
2. **组合品有两种库存形态**：Fluent 明确“成品库存优先，耗尽才拆成分”；Adobe 用 `Ship Bundle Items`、IBM 用三种 Ship Mode 表达“能否分开发”。我方 G1 只写了“展开成分”，缺“成品优先”与“发运约束”。
3. **履约前挂起是标准步骤，不是异常**：Shopify / Fluent 都把 fraud check 作为工作流状态；挂起只阻断履约动作，不阻断支付与订单存在。G3 方向正确，需补原因分类与释放责任。
4. **预售的瓶颈是支付授权窗口，不是预留**：Fluent 明示预授权仅 5–7 天，延迟发货必须在履约时重新授权，或改用“定金 + 尾款”。G4 只写了预留 TTL，需补捕获时点规则。
5. **改址不是改字段，是按履约阶段分流**：未拣货=直接改；已出面单=作废重建；已交接=承运商拦截。G6 只写了 `cutoff_at`，需补阶段判定。
6. **多箱的难点是“合”不是“拆”**：Shopify 支持 merge fulfillment，IBM 区分 ship together / deliver together；G9 只写了箱归属，需补合箱重打面单与分运策略。
7. **时段是容量 + 截单 + 准备时间三件套**：Shopify 应用生态普遍提供 slot capacity / cutoff / prep time / blackout；我方 `delivery_slots` 已有容量与截单，缺准备时间与黑名单。

#### 2.7.21.3 七处升级（U4–U10）

| 编号 | 升级 | 依据 | 落点 |
|---|---|---|---|
| **U4** | **组合品双策略**：① `item_structure` 头增 `bundle_fulfillment_policy`（存量 `explode_only` 默认、新建 B2C 建议 `pre_packed_or_explode`、礼盒/成套 `pre_packed_or_backorder`，见 §2.7.21.8）与 `bundle_ship_mode`（`ship_independent` 默认 / `ship_together` / `deliver_together`），两列入 §2.7.16.3 净增量；② **判定时点固定在订单确认**：按寻源候选的投影 ATP 判定，成品足够则父行按普通可库存行履约（不建子行），否则按策略一次性全展开或整行 backorder，**履约中不二次展开**；③ `ship_together` 强制同源、`deliver_together` 要求合流点，由 `fulfillment_routing_service` 在拆行前校验；④ 逆向按实际发运形态：有子行则整退父行并逆向展开，成品发运则整件回库；⑤ 订单提交后组合品行不可加量/新增 | Fluent 成品优先；Adobe Together/Separately；IBM 三种 Ship Mode；Shopify 编辑限制 | §2.7.14.1；§2.7.16.3；T15；§12 Q19 |
| **U5** | **纯虚拟单零交付**：全部行 `delivery_relevant=false` ⇒ 不建履约单/交付单；订单履约状态落现有 `_order_status` 的 `not_applicable`（已是终态，不改 `completed`），开票状态独立推进；混合单只为实物行建组；虚拟行退货走开票冲销，不走交付逆向 | Salesforce 只含实物行；Adobe 无实物不显示配送 | §2.7.14.2；T11 |
| **U6** | **挂起释放责任矩阵**：沿用 §2.7.17.1 已定的 6 个 `rule_key`（`credit_check` / `fraud_review` / `ar_overdue` / `payment_pending` / `exchange_credit` / `compliance`），不另立枚举；`fraud_review`、`compliance` 仅人工或规则引擎可释放，`payment_pending` 由支付事件自动释放，`ar_overdue` 由收款核销自动释放，`exchange_credit` 由换货授信释放；挂起期允许取消/改单，禁止建执行行与拣货 | Shopify fraud hold；Fluent `Check Fraud` 状态 | §2.7.17.1；T11 |
| **U7** | **预授权窗口 + 在途虚拟仓**：① 承诺日 − 下单日 > 渠道授权有效期（默认 7 天）⇒ 必须拆“定金 + 尾款”，落 `sales_order_billing_plan.milestone`（deposit / balance），禁止单次授权跨期；② 虚拟占位用现有 `location.is_virtual=true`（在途虚拟仓）承载，`inventory_reservations.location_id` 可空，到货转 hard 并改绑实物 location；③ 捕获由 milestone 触发，不在履约完成时一次性捕获；④ 未付尾款沿用 G3 `payment_pending` 闸门 | Fluent 预授权 5–7 天 + 虚拟地点预留；Salesforce PaymentAuthorization | §2.7.17.2；§6.9；T04；T12/T13 |
| **U8** | **改址三阶段门禁**：阶段谓词 A=`handling_units.tracking_no IS NULL`；B=`tracking_no` 有值且 `shipped_at IS NULL`；C=`handling_units.shipped_at` 非空或 `deliveries.status=shipped`。A 直接改并重校地址/税费/运费；B 先 hold，源箱 `hu_status=voided`+`voided_at`，旧面单号存入 `change_requests.external_ref_no`，新地址重建后 release；C 只允许 `intercept`/`reroute` 写 `external_status`，禁本地改地址与数量 | Shopify 三段路径；Salesforce pre-fulfillment 边界 | §2.7.15.3 G6；T17 |
| **U9** | **合箱与分运粒度**：① 仅同 `delivery` 可合箱：源 HU 置 `voided`+`voided_at`，新建 HU，`handling_unit_items.hu_id` 重挂，`tracking_no` 换新面单；用 `parent_hu_id` 保留来源，不新增列；② 交付单级 `ship_complete` 与组合品级 `ship_together`/`deliver_together` 分层配置，路由时校验，禁止同一履约行混用；③ `expected_package_count` = 该交付单 open/sealed HU 计数，只读投影不落列 | Shopify merge fulfillment / 预计包裹数；IBM ship/deliver together | §2.7.15.3 G9；T07；§6.7 |
| **U10** | **时段零新增列**：黑名单用 `delivery_slots.capacity=0` 表达；准备时间由生成任务按 location/品类配置计算后写入 `cutoff_at`（`window_start − cutoff_at` 即准备+截单窗口），不在 slot 行加 `lead_time_minutes`；容量扣减沿用条件 UPDATE；承诺即占容量，超容拒绝；大件安装时段仍与仓库月台 `transport_appointment` 分离 | Shopify 应用生态（容量/截单/准备时间/黑名单）；Manhattan appointment | §2.7.15.3 G10；T08 |

#### 2.7.21.4 已对齐、无需变更

- **G5**：Manhattan Available to Commerce、Adobe 库存预留（append-only + 补偿）与我们的“规则表 + 原子配额账”同构；`channel` 维度已在 `inventory_allocation_rules`。
- **G7**：Shopify / Salesforce / IBM 都用“退货单 + 替换单”表达换货，差价用 memo；与 §2.7.17.4 一致。IBM 的“复价原单”不采纳（会改历史收入），继续用 credit/debit memo。
- **G8**：Shopify POS 统一栈、IBM 盲退策略与 §2.7.17.5 一致；盲退默认拒绝 + policy 允许时仅 store_credit。

#### 2.7.21.5 不照搬项

- **Shopify 组合品提交后完全不可编辑**：我们允许“取消重下”，不实现行内加量。
- **IBM 复价原单**：不改历史订单金额，只用 memo 表达差价。
- **Adobe SSA 源算法与优先级打分**：已有寻源决策层，不引入第二套算法。
- **Fluent 规则代码化工作流**：保持配置 + 服务，不让业务写代码。
- **Shopify 时段靠应用生态**：我们把容量/截单/准备时间做成内核表，前台只做选择器。

#### 2.7.21.6 修订落点

| 落点 | 修订 |
|---|---|
| §2.7.14.1 / G1 | 补成品优先与三级发运模式（U4） |
| §2.7.14.2 / G2 | 补纯虚拟单零交付闸门（U5） |
| §2.7.17.1 / G3 | 补挂起原因分类与释放责任（U6） |
| §2.7.17.2 / G4 | 补预授权窗口与虚拟地点占位（U7） |
| §2.7.15.3 G6 | 补三阶段门禁与面单作废（U8） |
| §2.7.15.3 G9 | 补合箱与分运策略粒度（U9） |
| §2.7.15.3 G10 | 补准备时间与黑名单（U10） |
| §9.2 T04/T07/T08/T11/T15/T17 | 验收补上述规则 |
| §12 | Q19（v38 已定，依据 §2.7.21.8） |

#### 2.7.21.7 细化匹配核查

> 结论：G1–G10 均已落到“**字段 / 状态 / 服务 / 验收**”四要素，不存在只写原则、无落点的新增项。v36 初稿中 4 处与存量设计不一致的地方已在本节纠正：U4 判定时点、U6 `rule_key` 重复定义、U7 虚拟地点载体、U10 多余字段。

| 缺口 | 现有细化（v24–v35） | v36/v37 补充 | 服务与验收 | 剩余待定 |
|---|---|---|---|---|
| **G1** | §2.7.14.1 父子行 + `parent_line_id`/`component_no` + BOM `usage=sales` | U4：三值策略、**订单确认时点判定**、`ship_mode` 三级、逆向按实际发运形态 | `fulfillment_routing_service` 拆行前校验；T15 | Q19 已定（§2.7.21.8）：分层默认 + item 级配置 |
| **G2** | §2.7.14.2 `delivery_relevant` + 行状态 `not_applicable` | U5：零交付路径、订单状态落 `not_applicable`、虚拟行退货走开票冲销 | `_order_status` 已支持；T11 | 无 |
| **G3** | §2.7.17.1 六个 `rule_key`、闸门顺序、行级作用域 | U6：释放责任矩阵，**不新增枚举** | `rule_hold` 服务；T11 | 释放角色复用 RBAC，不新增 |
| **G4** | §2.7.17.2 `promise_type`、`valid_to`、尾款 outbox、日期放宽 | U7：授权窗口、`location.is_virtual` 在途仓、milestone 捕获 | `billing_plan` + 编排；T04/T12 | 各渠道授权有效期配置字典 |
| **G5** | §2.7.17.3 规则表 + 原子配额账 | 无需变更（Manhattan/Adobe 验证同构） | 原子账；T14 | 无 |
| **G6** | §2.7.15.3 G6 `external_ref_no`/`external_status`（v39 去 `cutoff_at`） | U8：三阶段谓词（`tracking_no` / `shipped_at`）、面单作废留痕 | `change_request`；T17 | 承运商拦截差异已量化（§2.7.21.8 D），按 capability 配置 |
| **G7** | §2.7.17.4 `replacement_of_order_id`、`exchange_mode`、memo 差价 | 无需变更（三家产品验证同构） | T18 | 无 |
| **G8** | §2.7.17.5 `return_to`、门店判定、盲退 policy | 无需变更 | T18/T20 | 无 |
| **G9** | §2.7.15.3 G9 `handling_units.delivery_id`/`tracking_no` + 行箱关联 | U9：合箱复用 `hu_status=voided`/`parent_hu_id`，不新增列；分运两级配置 | `handling_unit_service`；T07 | 合箱窗口与面单边界已定（§2.7.21.8 E） |
| **G10** | §2.7.15.3 G10 `delivery_slots`（容量/已占/截止） | U10：黑名单=capacity 0、准备时间并入 `cutoff_at`，**零新增列** | `delivery_slot_service`；T08 | slot 生成任务归 M5 运维 |

**净增量修正**：U4 的两列已补入 §2.7.16.3；U10 撤销原拟的 `lead_time_minutes`/`is_blackout`，`delivery_slots` 维持 v34 的三列设计。

#### 2.7.21.8 Q19 与外部依赖的头部产品研究（v38）

> 结论：Q19 的三个问题在头部产品中都有稳定答案，且策略全部落在**商品/组合品维度**，没有一家把组合品发运策略做成渠道级开关；两个外部依赖（承运商拦截、合箱）的边界也已明确，**不需要改对象模型**，只需补齐能力配置与状态回执。

**A. Q19-1：组合品默认策略**

| 产品 | 机制 | 默认/约束 | 启示 |
|---|---|---|---|
| **Adobe Commerce** | `Ship Bundle Items` = `Together` / `Separately`，配置在**组合品商品**上 | 选 `Together` 时所有子件必须**同一库存源**；官方文档未标默认值，原生实现 `shipment_type` 默认 `0=Together`（实施前按目标版本确认） | 默认“整包同源”，拆解是显式选择 |
| **IBM Sterling** | 每个 bundle item 配 `Ship Independent` / `Ship Together` / `Deliver Together` | 社区实现文档称未配置时默认 `Ship Together(01)`（官方文档只定义模式，未标默认）；`Ship Together` 要求**全部子件可用才发运**，且只有该模式展示父级可用量 | 默认“整包等待”，整包模式才有父级 ATP |
| **Shopify** | 原生 bundle 无独立库存，可售量 = `min(子件)` | 不能对 bundle 开启“缺货继续卖”；售后缺件可人工拆单部分履约 | 售前整包防超卖，拆单是例外处理 |
| **Fluent** | 先取成品库存，耗尽再拆子件；支持部分履约、跨节点 re-source、不可履约行转 rejected | 成品库存与子件库存同时可见 | 成品优先 + 可拆解 = B2C 最优体验 |
| **Salesforce OMS** | 无组合品发运策略对象；`FulfillmentOrder` 只按“地点+方式+收件人”分组 | 组合品策略属于商品/CPQ 层 | 策略放商品主数据，履约层只负责分组 |
| **Manhattan** | 25.4 引入 dynamic merge routing 做合并 | 合并是路由决策 | 合并是能力，不是订单类型 |

**建议（可直接拍板）**

1. **配置载体固定在 `item_structure`（商品/BOM 头）**，不设渠道级全局开关；渠道只在下单时提供“默认模板”，落到具体商品后可覆盖。否则同一 SKU 跨渠道的 ATP、承诺、退货口径会漂移，违背单一事实。
2. **默认值分层**：
   - 存量商品：`explode_only` + `ship_independent`（无成品库存与包装数据，避免凭空承诺整包）。
   - 新建 B2C 标品/组合：`pre_packed_or_explode` + `ship_independent`（对齐 Fluent 成品优先 + Shopify 可拆单）。
   - 礼盒/成套/安装类：`pre_packed_or_backorder` + `ship_together`（对齐 IBM / Adobe 整包语义）。
3. 判定时点保持**订单确认**（v37 已定）；默认值只影响“确认时能否拆、是否等齐”，不影响履约中再展开。

**B. Q19-2：缺货处理**

| 产品 | 缺件时行为 | 启示 |
|---|---|---|
| **IBM Ship Together** | 全子件可用才发运；缺件即整包等待/backorder，不部分发 | 整包语义 = 整行 backorder |
| **Adobe Together** | 同源约束下缺件无法齐套，只能整包等待或改 `Separately`（改配置/换源） | 拆解是配置决策，不是履约中临时行为 |
| **Shopify** | 售前 `min(子件)` 防超卖；售后缺件可人工拆单部分履约 | 部分履约是例外，需人工介入 |
| **Fluent** | 支持拆单、部分履约、re-source；不可履约行转 rejected，不阻塞其余行 | 可拆则拆，余量另处理 |

**建议**

- B2C 默认“**可拆则拆、不可拆则整行 backorder**”：`pre_packed_or_explode` 下缺成品 → 展开子件；子件也不足 → 按 `ship_independent` 部分履约，余量 backorder。
- 礼盒/成套 `ship_together`：**整行 backorder**，不部分发，避免半套交付。
- `pre_packed_or_backorder` 仅用于“拆解成本高/包装不可逆”类目；缺货时整行 backorder，不做子件替代。
- 部分履约必须拆 `fulfillment_order_line` 的 `qty_requested`，余量保留在原计划行；不得改历史承诺日期（沿用 P4 规则）。

**C. Q19-3：作用域按商品还是渠道**

结论：**按商品/组合品配置，不按渠道**。证据：Adobe 配在 bundle 商品属性；IBM 配在 bundle item；Shopify 由商品结构决定；Salesforce 把策略留在商品/CPQ 层，OM 只按地点/方式/收件人分组。渠道只允许“默认模板 + 展示口径”（如结账是否显示预计包裹数），不得成为行为分叉源。若业务坚持渠道差异，用 `item_structure` 的 `item × channel` 覆盖表，默认关闭；理由同上：避免同一 SKU 跨渠道口径漂移。

**D. 外部依赖 1：发货后改址/拦截**

| 承运商 | 能力 | 约束 | 计费 |
|---|---|---|---|
| **UPS** | Delivery Intercept：改址 / 退回 / 改期 | 必须在**派送前**请求；由寄件人发起 | 各类请求均可能收费，**仅成功才收费**（官方） |
| **USPS** | Package Intercept | 仅境内；可能补邮资 | 约 $19.45/件（2026 公开价），成功才收费 |
| **FedEx** | 收件人可通过 Delivery Manager 改派/暂存；寄件人侧拦截依赖合同/API | 视服务等级 | 视合同 |
| **通用** | Ground 多可拦截；经济类服务常不可；UPS Mail Innovations **不可拦截** | 拦截由寄件人发起 | 失败不计费/按合同 |

**落地**

- `change_requests` 三阶段（v37）不变；C 阶段只写 `external_ref_no` / `external_status`，状态机 `requested → accepted → completed / rejected / expired`。
- 费用按“成功才计费”入账；失败回退 `return_to_sender` + 重发，不对客户承诺“一定能改址”。
- 承运商能力差异落配置表（carrier × service × capability），下单/改址时校验并给前台明确文案，不把 UPS 能力当通用能力。

**E. 外部依赖 2：合箱/合并**

| 产品 | 机制 | 约束 |
|---|---|---|
| **IBM** | 订单属性 `Ship Complete`；调度规则 `ship order from single ship node` / `ship line from single ship node` | 整单/整行齐套才发，跨节点不合并 |
| **Manhattan** | 25.4 dynamic merge routing | 合并是路由决策，受节点与截单约束 |
| **Shopify** | 支持 split / merge fulfillment | 已生成面单或已交接后不可合并 |
| **Adobe / IBM** | 合箱通常要求同仓、同交付日、未生成最终面单 | 面单/manifest 是硬边界 |

**落地**

- 合并窗口 = `cutoff_at` 之前且 `tracking_no IS NULL`；已 `sealed/shipped` 的 HU 不允许合并（v37 U9 已有 `hu_status`）。
- 同一 `delivery` 内合箱复用 `hu_status=voided` + 新建 HU + `parent_hu_id`；跨 `delivery` 合并需先并单/并交付，不在 G9 范围。
- 承运商面单/manifest 是外部约束：合并必须在面单生成前完成；已交接只能走拦截/退回重发。
- 不新增“合并单”对象；合并是 `handling_unit` 状态迁移 + 交付单投影。

**F. Q19 决策建议**

| 决策项 | 建议 | 依据 | 配置载体 | 验收 |
|---|---|---|---|---|
| 存量默认 | `explode_only` + `ship_independent` | 无成品库存数据 | `item_structure` | T15 存量回归行为不变 |
| 新建 B2C 默认 | `pre_packed_or_explode` + `ship_independent` | Fluent / Shopify | `item_structure` | 成品优先用例 |
| 礼盒/成套 | `pre_packed_or_backorder` + `ship_together` | IBM / Adobe | `item_structure` | 缺件整包等待用例 |
| 缺件处理 | 可拆则部分履约、余量 backorder；`ship_together` 整行 backorder | Fluent / IBM | `item_structure` + 履约拆行 | 部分履约、整包等待各一例 |
| 作用域 | item 级；渠道仅默认模板 | Adobe / IBM / Salesforce | `item_structure`（`item × channel` 覆盖默认关闭） | 同 SKU 跨渠道一致 |
| 拦截 | 仅 C 阶段，异步回执，成功计费 | UPS / USPS | `change_requests` + carrier capability | 成功/失败/超时三例 |
| 合箱 | `cutoff_at` 前且未出面单 | IBM / Manhattan / Shopify | `handling_unit` + `delivery` | 合箱前后 HU 状态用例 |

> 来源（2026-12 检索）：Adobe Commerce Bundle product；IBM Sterling Configured items / Scheduling rules / Ship Complete；Fluent Bundled Product Handling / Partial Fulfillments and Re-Sourcing；Shopify Bundles inventory / Request partial fulfillment / Editing customer details；UPS Delivery Intercept；USPS Package Intercept 2026 费用；Manhattan 25.4 release notes；Salesforce Order Management Standard Objects。

#### 2.7.21.9 门店×电商场景的单一事实与元数据驱动审视（v39）

> 判据：§2.9.1 五条（唯一 SoR / 无存储冗余 / 派生只读 / 状态单轴 / 配置与事实分离）+ §2.9.8（YAML 唯一真源、`guards:`、`transitions:`、默认值声明）。核查时间 2026-12-08，核查对象为 R01–R20 / G1–G10 的落点与 v471 净增量。
> 结论：门店与电商**没有新增事实类别**，全部可映射到既有事实表；但发现 **7 处漂移/冲突（D1–D7）**：2 处引用了不存在的字段（D1/D6）、1 处规则不可实现（D2）、1 处事件承载不足（D3）、1 处双源（D4）、1 处三处可写（D5）、1 处净增量漏登记（D7）。

**A. 共用事实 × 策略参数矩阵**

| 事实类别 | 门店（R） | 电商（G） | 唯一事实源（SoR） | 策略参数（配置载体） |
|---|---|---|---|---|
| 库存与可售量 | R14/R15 | G5 | `inventory_transactions` → `inventory_balances`（缓存） | `availability_caliber`、`max_staleness_minutes` |
| 预留 / 配额 | R10/R11/R14 | G5 | `inventory_reservations` + `inventory_quota_ledger` | `inventory_allocation_rules` |
| 履约执行 | R01–R19 | G1/G2/G8 | `fulfillment_order_lines` | `item_structure` 组合品策略 |
| 交付 / 箱 | R07/R16 | G3/G9/G10 | `delivery_lines` + `handling_units` | `delivery_slots`、`carrier_capability` |
| 提货 | R01–R07/R19 | G8 | `fulfillment_pickups` + `fulfillment_pickup_lines` | `pickup_grace_days`、`pickup_mode` |
| 改址 / 拦截 | R12/R13 | G6 | `change_requests` + `handling_units` | `carrier_capability` |
| 退货 / 换货 | R18/R19 | G7/G8 | `sales_orders(return / exchange)` + 退货行 | `return_eligibility_rules`、`refund_mode` |
| 组合品展开 | — | G1/G2 | `sales_order_lines(parent_line_id)` | `item_structure.bundle_*` |
| 承诺 / 时段 | R10/R11 | G10 | `sales_order_schedules` + `delivery_slots` | `promise_type`、`calendar_shift` |

**结论**：同一 SKU 的库存、预留、交付行、箱、退货在门店与电商只走一套表；渠道差异只在“阈值 / 顺序 / 能力开关”，不落事实列。

**B. 漂移与冲突（D1–D7）**

| # | 漂移 / 冲突 | 证据 | 修正 | 落点 | 迁移 |
|---|---|---|---|---|---|
| **D1** | 文档引用 `fulfillment_order_lines.qty_picked_up`，实际 YAML 只有 `qty_fulfilled` | §2.9.2、§6.7 原文 vs `meta/schemas/fulfillment_order_line.yaml` | 提货行级已提量**复用 `qty_fulfilled`**；`fulfillment_type=pickup` 时只由核销事件写，`delivery` 时只由签收写，按履约方式互斥（同一行不会两条路径都走），不构成双写 | §2.9.2 / §6.7 | 无（文档纠正） |
| **D2** | R07“按原 `reservation_key` 重建预留”不可实现 | `uq_reservation_key` 唯一索引 + 释放需保留审计行 | 调拨出库时旧预留置 `released`（保留行与 key）；到店入库后以新 key `{demand}:{line}:{location}:{seq}` 重建。同一 demand 行同时最多一个 `active` 由**服务守卫**保证；DB 部分唯一索引待 M5 存量多活清零后再加（避免 v471 失败） | §2.7.19.3 R07 | v471（服务）/ M5（索引） |
| **D3** | `fulfillment_pickups` 1:1 头 + 单 `picked_up_at` 无法承载“分两次提 60/40” | §6.7、T10 | 头保留 1:1（授权 / 取件码 / 到期 / 首次核销时间=投影）；新增明细 `fulfillment_pickup_lines`（每行每次一条：`qty_picked` / `picked_at` / `operator_id` / `idempotency_key`）；`qty_fulfilled = Σ qty_picked`；头 `completed` 由行派生 | §6.7 / §2.9.2 / T10 | v471（新表） |
| **D4** | `change_requests.cutoff_at` 与 `delivery_slots.cutoff_at`（及 `calendar_shift` 截单）形成双源 | §2.7.15.3 G6、§2.7.21.8 D | **不新增 `change_requests.cutoff_at`**；窗口判定实时读 `delivery_slot_id → cutoff_at`；需留痕写 `summary` / `annotations` 快照且不参与判定。保留 `external_ref_no` / `external_status`（回执事实） | §2.7.15.3 / §9.2.3 | v471（2 列） |
| **D5** | `deliveries.tracking_no`、`delivery_line.hu_no`、`handling_units.tracking_no` 三处可写 | §2.7.16 G9 / v30 箱归属 | 唯一可写 = `handling_units.tracking_no`；`deliveries.tracking_no` 仅“单箱未拆箱”时由发运服务投影写入，多箱必须 NULL；`delivery_line.hu_no` 降为只读投影（SoR = `handling_unit_items.delivery_line_id`） | §2.9.2 / T07 / SSOT-01 | 无（守卫） |
| **D6** | R14 用“原因码 `display` / `safety`”表达门店冻结，但 `inventory_reservations` 无 reason 列（仅 `remark`），不可查询不可守卫 | §2.7.19.3 R14 vs `inventory_reservation.yaml` | 扩展 `demand_object_type` 枚举 `stock_display` / `stock_safety` / `quality_hold`，`demand_object_id` 指 item（配合 `location_id`），**零新增列**；ATS 统一扣减 | §2.7.19.3 R14 | v471（枚举 + 种子） |
| **D7** | v471 净增量漏登记 `item_structure` 2 列、`change_requests` 2 列、`carrier_capability` / `fulfillment_pickup_lines` 两张新表 | §2.7.15.3 / §2.7.21.8 已定 vs §9.2.3 | 补入 §9.2.3；`bundle_*` 列用 DDL 默认（`explode_only` / `ship_independent`），存量随默认值生效、**不做数据回填**；B2C 分层默认由 `item_category` 建档模板赋值 | §9.2.3 | v471 |

**C. 单一写入路径守卫**

| 表 / 字段 | 唯一写服务 | 只读投影 | 守卫断言 |
|---|---|---|---|
| `fulfillment_order_lines.qty_fulfilled` | 收货签收 / 提货核销（按 `fulfillment_type` 互斥） | 订单页进度 | 其它事件执行后字段不变（SSOT-03） |
| `fulfillment_pickup_lines` | 提货核销服务 | — | 幂等键唯一；`Σ qty_picked ≤` 行可提量 |
| `inventory_reservations` | 预留服务 | 可售量 / 已占用 | 同 demand 行 `active ≤ 1`（服务守卫） |
| `inventory_quota_ledger` | 配额服务 | 日容量占用 | 仅 INSERT，禁 UPDATE / DELETE |
| `handling_units.tracking_no` | 发运服务 | 履约行物流信息（只存 FK） | 其它服务写被拒 |
| `deliveries.tracking_no` / `delivery_line.hu_no` | 发运服务（仅投影） | 交付单 / 行展示 | 多箱时 `deliveries.tracking_no IS NULL` |
| `delivery_lines.shipped_qty` | 交付确认服务 | 交付进度 | 单次确认只累加一次 |
| `sales_order_billing_plan.billed_amount` | 发票过账后重算 | 开票计划 | 手工写被拒（SSOT-11） |

**D. 元数据驱动落点（YAML 唯一真源）**

| 对象 | 增量 | guards / transitions | 默认与兼容 | 迁移 |
|---|---|---|---|---|
| `item_structure` | `bundle_fulfillment_policy`（`explode_only` / `pre_packed_or_explode` / `pre_packed_or_backorder`）、`bundle_ship_mode`（`ship_independent` / `ship_together`） | `ship_together ⇒ policy ≠ explode_only` | DDL 默认 `explode_only` / `ship_independent`；新建 B2C 组合由建档模板写 `pre_packed_or_explode`；存量零回填 | v471 |
| `fulfillment_pickups`（新） | 1:1 头 + `pickup_mode` / `pickup_location_id` / `authorized_*` / `ready_at` / `pickup_expires_at` | `confirm_pickup`（`qty ≤` 可提、幂等）、`expire`（宽限 → 回库 → 退款） | 头 `picked_up_at` 只读（首提时间） | v471 |
| `fulfillment_pickup_lines`（新） | `fulfillment_pickup_id` / `fulfillment_line_id` / `seq` / `qty_picked` / `picked_at` / `operator_id` / `idempotency_key` | 唯一 `(pickup_id, line_id, seq)` + `idempotency_key` | 只 INSERT；冲销走反向行，不改历史 | v471 |
| `change_requests` | `external_ref_no` / `external_status`（均可空）；**不加 `cutoff_at`** | `requested → accepted → completed / rejected / expired`；`external_*` 只由回执写 | 无回执留空，不阻断主流程 | v471 |
| `delivery_slots`（新） | location / window_start / window_end / capacity / reserved_qty / cutoff_at | `reserved_qty ≤ capacity`；reserve / release | 黑名单 = capacity 0 | v471 |
| `carrier_capability`（新，配置） | carrier / service_level / capability / effective_from / effective_to / status | 业务只读引用 | 缺配置视为**不可拦截**（显式失败，不兜底） | v471（**2026-12-18 TM 主数据 followup 校准（MD-T3）**：增补 `carrier_id` 业务键，`carrier_name` 仅为名称快照；读取路径按 `carrier_id` 命中并保留 legacy 名称回退） |
| `inventory_reservations` | `demand_object_type` 增 `stock_display` / `stock_safety` / `quality_hold` | 冻结预留不计可售 | 零新增列 | v471 |
| `handling_units` / `handling_unit_items` | `delivery_id` / `tracking_no` / `carrier_name` / `delivery_line_id` | 同交付校验；`sealed/shipped` 禁合并 | 运单唯一写 `handling_units` | v471 |

**E. 漂移 → 任务映射**

D1 → T23（字段纠正）/ T30（契约断言）；D2 → T24；D3 → T23；D4 → T29；D5 → T28；D6 → T25；D7 → T26 / T27。任务明细见 §9.2.2 T23–T30。

### 2.8 其他头部产品的补充研究（第一部分 / 第二部分）

> 检查对象：IBM Sterling OMS、Fluent Commerce、中国电商 OMS（聚水潭 / 旺店通）。
> 只记录 Oracle/Dynamics 未覆盖或表达更优的机制，避免与 §2.4–§2.6 重复。结论：**有补充，集中在库存节点组与两级 ATS、拆单上限与拒绝履约行、寻源评分审计、平台接入与售后类型四块。**

#### 2.8.1 IBM Sterling OMS（企业级 OMS 参考）

| 机制 | 具体做法 | 对我们的含义 |
|---|---|---|
| **ATP/ATS 日桶** | ATP = 指定日期区间总供应 − 总需求；可用量图拆 supply / demand / shortage / availability | SP4：按日桶计算，短缺单独成指标 |
| **库存节点与节点组** | 节点可自持库存，也可仅指向所属 inventory node；distribution group 聚合节点并支持网络级预留 | SP4：节点 → 库存节点外键 + 节点组维度 |
| **安全库存维度** | 按 item、item+node、item+delivery method 配置，覆盖在手与未来 | SP4：安全库存维度化，不全局一刀切 |
| **预留生命周期** | Reserved / Draft Order Reserved 占量；Unscheduled 自动取消节点预留 | SP4：预留带节点/节点组粒度与释放事件 |
| **参与方模型** | Enterprise / Seller / Buyer / Carrier / Hub / Node；Buyer 须挂主 Enterprise，继承其库存与目录合并规则 | SP0：参与方-角色关联；SP6：B2B 租户边界 |
| **三套 pipeline** | 订单履约、出库 shipment、逆向物流各自独立状态机 | SP2/SP5/SP6：订单、发运、退货状态机分离 |
| **拆单与 ship-complete** | 一行只由单节点履约；部分欠量拆成两行另选节点；Ship Complete 分“行/订单”两级，支持 ship-together 约束 | SP2：一行单节点 + 欠量拆行 + 装运约束 |
| **寻源评分** | scheduling rules 按节点优先级、距离、交付日期、运单数、成本加权评分 | SP3：可解释评分卡 |
| **失败原因枚举** | Schedule failure reason 有 20+ 枚举 | SP8：承诺/排程失败码字典 |
| **退货 RFO** | 退货开票退款后生成 RFO，逆向履约走独立 pipeline | SP5：逆向履约一等公民，不依附正向单 |

**要点**：Sterling 最大补充是“库存节点组 + 网络级预留 + 一行单节点 + 装运约束 + 逆向独立 pipeline”。

#### 2.8.2 Fluent Commerce（现代 DOM）

| 机制 | 具体做法 | 对我们的含义 |
|---|---|---|
| **Position → Virtual Position** | 库存位置（节点 × SKU）→ 虚拟位置（网络内加 buffer）→ Virtual Catalog；ATS 由 position 计算 | SP4：事实层存 position，ATS 是派生视图 |
| **Base / Aggregate 两级** | Base = 单位置；Aggregate = 全网位置求和 | SP4：节点/网络两级汇总 |
| **Controls** | 按 SKU、品类、位置设 buffer、安全库存、排除，可将位置置 INACTIVE | SP4：buffer/exclusion 独立规则表 |
| **订单与履约分离** | Order → Item → Fulfilment；Fulfilment 本质是“库存移动计划” | SP1/SP2：订单与履约天然分离 |
| **寻源四层配置** | Sourcing Profile → Strategy（优先级/兜底）→ Condition（门槛）→ Criterion（评分或 -1 排除） | SP3：与“统一事实 + 分叉策略”同构 |
| **寻源审计** | 分配后按剩余需求重算位置评分；写 Sourcing Audit；deterministic ref 防并发重复 | SP3/SP8：可解释 + 幂等 |
| **拆单上限与拒绝行** | 超过 Maximum Split 停止；未满足项生成 System Rejected Fulfilment 指向拒绝位置 | SP2/SP8：拆单上限 + 拒绝履约行一等公民 |
| **履约与承运** | Pick/Pack → FULFILLED；Dispatch → AWAITING_COURIER_COLLECTION；consignment 聚合承运 | SP6：承运交接独立状态 |
| **退货履约** | Return Order workflow 跨订单流；CreateReturnFulfilment 生成退货履约并回写可退数量 | SP5：退货单 → 退货履约行 |
| **配置框架** | Event → Trigger → Ruleset → Rule → Action；status 可配置；Settings 按 account/retailer 作用域 | SP0：事件-规则-动作 + 配置作用域 |

**要点**：Fluent 最大补充是“position/ATS 两级汇总 + 寻源四层配置 + 拆单上限 + 拒绝履约行”。

#### 2.8.3 中国电商 OMS（聚水潭 / 旺店通）

| 机制 | 具体做法 | 对我们的含义 |
|---|---|---|
| **平台专线接入** | 淘系走奇门、拼多多走方舟、自有商城走开放平台；部分平台不回传收件人信息 | SP1：按平台分通道 + 隐私字段；SP0：契约区分 `source_channel` |
| **幂等键含店铺** | 聚水潭 `shop_id + so_id`；旺店通 `tid + oid`；同一线上单号跨店算两单 | SP1：幂等键必须含店铺，不能只用平台单号 |
| **平台状态与内部状态分离** | 平台状态回传；ERP 另有 WaitPay → WaitConfirm → Delivering → Sent 等内部状态 | SP1：`source_status` / `internal_status` 双字段 |
| **组合装 / BOM** | 聚水潭 `sku_type=combine` + 原组合装回溯；旺店通组合装独立档案 | SP2：组合装展开 + 原 SKU 双视图 |
| **赠品** | 常见做法是“0 元 + `is_gift` 标记” | SP1/SP2：赠品行一等公民，不用 0 元魔法 |
| **拆合单血缘** | `is_split` / `merge_so_id` / `link_o_id`；拆后 tid 同、oid 不同；同买家短时多单先入“待合并” | SP2：显式父子履约行，不用魔法字段 |
| **平台发货限制** | 子单发货平台常整单变已发货；多包裹往往只能回传一个物流号 | SP6：平台能力矩阵 + 降级策略 |
| **多口径可用量** | 实物 − 订单占有 + 虚拟库存 + 采购在途 + 销退；另有店铺锁定数、仓库待发数 | SP4：可用量口径可配置，不写死单一公式 |
| **预售与防超卖** | 预售编码自动标记；审核占库存、取消释放；共享/独占由店铺锁库控制 | SP4：预售批次 + 预留生命周期 |
| **售后类型细分** | 仅退款 / 退货退款 / 退款不退货 / 换货 / 补款；换货可在审核后或退货完成后生成新单 | SP5：售后类型分离 + 换货生成时点 |
| **退货质检** | 退回先质检，再决定回补可售或报废 | SP5：质检后回补，不直接入可售 |
| **异常与考核** | 转异常 API / 异常标签；平台超时发货考核驱动预警 | SP8：异常队列 + 超时预警 |

**要点**：中国电商 OMS 最大补充是“平台专线与幂等键 + 拆合单显式血缘 + 多口径可用量 + 售后类型细分”。

#### 2.8.4 净新增结论（建议直接补进设计）

1. **SP0**：配置对象需带作用域（account / retailer / shop）；新增参与方-角色关联与原因码字典（取消/修改/库存/排程失败）。
2. **SP1**：幂等键含店铺；`source_status` 与 `internal_status` 分离；平台专线与隐私字段能力矩阵；赠品行一等公民；组合装 BOM 展开与原 SKU 双视图。
3. **SP2**：一条订单行对应多条履约行，但**每条履约行只由一个节点履约**；欠量可拆行另选节点；新增拆单上限（Maximum Split）与“拒绝履约行”记录；ship-complete 支持行/订单两级 + ship-together 约束。
4. **SP3**：寻源采用可解释评分卡（优先级、距离、交付日期、运单数、成本加权）；每次分配写审计；分配后按剩余需求重算；失败写排程失败原因码。
5. **SP4**：区分“库存位置（position）”与“虚拟位置（ATS 视图）”；支持单节点与网络两级汇总；buffer / 安全库存 / 排除作为独立规则；可用量口径可配置（实物、订单占有、虚拟、在途、销退、锁库）。
6. **SP5**：逆向履约独立状态机；售后类型细分（仅退款 / 退货退款 / 退款不退货 / 换货 / 补款）；换货新单可在审核后或退货完成后生成；退回先质检再决定回补。
7. **SP6**：出库 shipment 独立 pipeline；承运交接单独状态；平台部分发货能力矩阵与降级（多包裹仅一个物流号）。
8. **SP8**：异常原因码字典（排程失败、拒绝履约、平台超时）；异常队列 + 超时预警；寻源审计与幂等引用。

#### 2.8.5 不建议照搬

- **IBM**：7 类组织角色与主 Enterprise 继承；三套 pipeline 数十状态；节点“自持/指向”双模式；海量 reason code。
- **Fluent**：核心逻辑写进 workflow rules（调试与版本治理成本高）；多层 Virtual Catalog / Control Group；deterministic ref 绑死 `order + choice + index`。
- **中国电商 OMS**：`is_split` / `merge_so_id` 等魔法字段；用“0 元 + 标记”表达赠品；把平台状态直接当内部状态；依赖发货接口扣库存；厂商私有枚举（113、位掩码）；退货直接回补可售。

#### 2.8.6 退货与逆向专项补充（Salesforce / SAP ARM / Manhattan / Shopify）

> 承接 §2.6.5，只记录第二批产品在退货/逆向上“Oracle/Dynamics 未覆盖或表达更优”的机制。
> 结论：净新增集中在**退货资格规则集、处置按数量拆分、退货金额的调整与税、跨渠道退货地点、补偿与退款路由分离**五块。

| 产品 | 机制 | 具体做法 | 对我们的含义 |
|---|---|---|---|
| Salesforce OM | 退货单独立状态 | `ReturnOrder` 状态 Draft / Submitted / Approved / Canceled / Closed，与订单状态无关 | 退货头状态独立，不借用订单状态（已符合） |
| Salesforce OM | 行级原因与补偿 | `ReturnOrderLineItem`：QuantityExpected、ReasonForReturn（Damaged / Defective / Duplicate Order / Wrong Item / Wrong Quantity / Not Satisfied / Outdated / Other）、Processing Plan、Repayment Method（Replace / Refund / Credit / Return） | 补偿方式按行决定；原因码固定 8 值只作参考，不硬编码 |
| Salesforce OM | 收货后处理并锁行 | 检验后“处理”行 → 生成 change order + 退款/贷项；处理即行只读 | 处置过账后行终态只读（已符合） |
| Salesforce OM | 金额 = 行调整 + 税 | `ReturnOrderItemAdjustment` / `ReturnOrderItemTax`，退货金额不等于单价 × 数量 | 退货行 `gross_amount` / `net_amount` 必须由“退货价 + 调整 + 税”快照计算，明细归 L1 |
| SAP S/4HANA | Lean vs ARM | Lean = 退货单 + 收货 + 贷项；ARM 增加检验、按检验结果的后续物流活动、退款判定（含免费补发） | SP5 走 ARM 口径：检验结果驱动处置与补偿 |
| SAP S/4HANA | 部分数量不同去向 | 同一退货行可按数量拆分：部分回库、部分维修、部分退供应商、部分报废 | 处置必须按“行 × 处置 × 数量”记录，单值枚举不够 |
| SAP S/4HANA | 三类退货同框架 | 客户退货、供应商退货、库存转储退货共用后续活动框架 | `return_type` 区分来源，处置执行共用一套 |
| Manhattan | BORIS / BISRO | 线上下单门店退、门店下单线上退；任一渠道可收退货，货落在哪就在哪可售 | 退货地点下沉到行，允许 ≠ 原发运地点 |
| Manhattan | 补偿与退款路由 | 无小票退货、跨渠道换货；退款可原路或店铺积分；服务补救一次动作完成退款/换货/重下单 | 补偿方式与退款路由分开；退款路由归支付/L1 |
| Shopify | 退货资格规则 | 退货窗口从“送达日”起算；按商品/政策排除；仅已履约商品可退；支持自助退货 | 窗口起算点是 `delivered_at`，不是创建时间；资格是规则集 |
| Shopify | 行级 restocking fee | `ReturnRestockingFee`（金额 + 标题）挂在退货行；支持换货；检验后退款 | 手续费是行级事实，不是头级一个总额 |

**净新增结论（建议补进设计）**

1. **退货资格是规则集，不是单一截止时间**：窗口起算点 = 送达日；叠加“仅已发货/已履约、非最终销售、非拆件”等排除项；规则放 SP0，行上算 `returnable_until`。
2. **处置必须按数量拆分记录**：SAP ARM 支持同一行部分回库、部分维修、部分退供应商、部分报废；单值 `inventory_disposition` 只能做“计划默认”，执行事实要落“行 × 处置 × 数量 × 落地库位 × 过账引用”子表。
3. **退货金额是组合值**：退货单价 + 行级调整 + 税（Salesforce）；退货行 `gross_amount` / `net_amount` 由服务负号快照，调整/税明细归 L1 贷项，SP5 不建金额明细表。
4. **退货地点下沉到行**：跨渠道退货允许任一可收门店/仓，回补到落地地点；不强制等于原发运地点（Manhattan BORIS/BISRO）。
5. **补偿方式 ≠ 退款路由**：补偿是退款/换货/店铺积分；路由是原路/店铺积分/人工，归支付域与 L1；SP5 只发退款请求并记录 `refund_status`。

**不建议照搬**

- Salesforce 固定 8 值原因码：我们配置化。
- SAP ARM 的多种后续活动单据（退货采购单、维修单等）：我们只用处置执行子表 + 现有单据类型，不新增一层单据。
- Manhattan / Shopify 把退款路由写进退货单：支付职责，不混入逆向物流事实。
- Shopify 固定退货规则 UI：我们配置化，不写死窗口/排除条件。

### 2.9 单一事实规范审视（Single Source of Truth）

> 判定标准：一个事实只能有一个权威来源；其他地方要么引用，要么派生只读；不得双写、不得同义多字段、不得用状态字段承载标记。

#### 2.9.1 五条判定标准

| # | 标准 | 含义 | 违反信号 |
|---|---|---|---|
| 1 | **唯一来源（SoR）** | 每个事实有且只有一个可写表/服务 | 两个表都能改同一数量 |
| 2 | **无存储冗余** | 可计算的量默认不落库；**物化缓存是唯一例外**（须登记唯一重算路径 + 对账任务，见 SSOT-06） | `qty_open` 之类被存成字段；未登记的派生列 |
| 3 | **派生只读** | 头状态、可用量视图、可退数量由事实派生 | 订单头状态被手工 UPDATE |
| 4 | **状态单轴** | hold / 异常是独立标记，不并入状态枚举 | `status = 'on_hold'` |
| 5 | **配置与事实分离** | 口径、阈值、优先级属于策略层配置 | 可用量公式写死在渠道代码 |

#### 2.9.2 事实所有权矩阵

| 事实 | 唯一权威来源 | 派生视图（只读） | 禁止的第二来源 |
|---|---|---|---|
| 订单原始数量/价格 | `sales_order_lines`（价格快照见 SP7）；退货/换货行同表（`document_category=return|exchange`），销售净量汇总必须按 `document_category` 过滤或按符号合计 | 履约汇总 | 履约行回写订单行数量；对全表直接 SUM 当销售净量 |
| 承诺数量 / 日期 / 地点 | `sales_order_schedules`（`schedule_kind='delivery'`）唯一写 `promised_qty` / `promised_date` / `plant_location_id` | 订单页承诺 | 履约行回写承诺量 |
| 履约进度数量 | `fulfillment_order_lines` | 订单页进度 | 订单行另存已发/欠量 |
| 交付累计已发量 | 物理事实 = `delivery_lines.shipped_qty`（按 `fulfillment_line_id ?? schedule_id` 聚合）；缓存：SP2 前 `sales_order_schedules.delivered_qty`（v160 迁移新增、`shipment_service` 唯一写；YAML/SQL 未声明，schema drift 待补），SP2 后 `fulfillment_order_lines.qty_shipped`（schedule 降只读投影） | 交付进度视图 | 两个服务各自累加；任一缓存被当第二事实源 |
| 订单头 / 履约头状态 | 履约行派生，经 `apply_projection` 落投影缓存（§6.2 H） | 查询视图 | 业务服务直接 `UPDATE ... status` |
| 库存余额 | 数量总账 = `inventory_transactions`（库存唯一真源）；`inventory_balances` 为聚合缓存（原子扣减 + 每日重算对账，T4）；未来分桶表同为缓存 | 可用量 ATS/ATP | 履约行存库存快照；balances 与流水各自独立维护 |
| 预留 | `inventory_reservations` | 已占用量 | 履约行存 `reservation_id` |
| 挂起 | 通用 `holds`（`object_type` + `record_id` + `rule_key`，active = `released_at IS NULL`） | 挂起中列表 | `status = 'on_hold'` |
| 发运 / 包裹 | `deliveries` + `delivery_line`（物理 SoR）；**“哪条履约行发了多少”的唯一真源 = `delivery_line.fulfillment_line_id`**；包裹/容器为 `handling_units`；`shipments` 仅为只读兼容视图（`write_anchor=shipment_delivery`） | 履约行物流信息（只存 FK） | 履约行用 `shipment_id` 当数量真源；重复存 `tracking_no`；另建发运事实表 |
| 开票计划 | 新对象 `sales_order_billing_plan`（挂订单行，v465）；`customer_invoice_schedules` 仍只存过账后的应收分期 | 订单详情“开票计划”区块 | `sales_order_schedules(schedule_kind='billing')` 继续承载金额；发票侧另存开票计划 |
| 提货核销 | 事件事实 = `fulfillment_pickups`（1:1 头：授权 / 取件码 / 到期）+ `fulfillment_pickup_lines`（按行按次核销明细，唯一幂等键）；`fulfillment_order_lines.qty_fulfilled` 为派生缓存（`Σ qty_picked`），仅由核销事件写 | 自提进度 | 头级一次性核销字段；核销事件与数量字段各自维护；另建 `qty_picked_up` 列 |
| 退货可退量 | 原履约行 `qty_shipped − 非取消退货行 qty_authorized` 派生（含在途占用，§6.6.4）；SP2 前以 `sales_order_schedules.delivered_qty` 代替 `qty_shipped`（双模式同 SSOT-04） | 售后页可退数量 | 退货行存可退余额（应为派生） |
| 退货两轴状态 | 由退货行派生（§6.6.1） | 退货单列表 | 头状态手工改 |
| 退货处置执行 | `inventory_transactions`（按 `sales_order_line_id` 聚合，处置=流水类型） | 退货行处置汇总 | 行上多个 `qty_*` 处置列 |
| 退货金额 | 退货行 `sales_order_lines.gross_amount` / `net_amount`（授权时负号快照：单价 + 调整 + 税） | 退款/贷项展示 | 每次退款按当前价重算；另存 `credit_amount` 列 |
| 退款进度 | L1 贷项/退款事实（支付域，外部 SoR）；`refund_status` 仅派生缓存 | 退货单退款进度 | 退货单另存退款流水或退款金额 |
| 对客承诺日期/数量/地点 | 订单行级承诺 = `sales_order_schedules.promised_date / promised_qty / plant_location_id`（`schedule_kind='delivery'`，SP3 唯一写者）；拆行后执行级承诺 = 履约行 `promised_ship_date / promised_delivery_date`，属**同一次承诺决策的粒度快照**（同源写入，不得独立编辑） | 订单页承诺；履约行排程参考 | 两处独立改承诺；履约行回写计划行承诺量；订单头另存承诺日期 |
| 计划可用量 | SP10 计划版本（只读） | future ATP 视图 | 写回库存余额或预留 |
| 采购收货累计量 | `delivery_lines.arrived_qty`（按 `schedule_id` 聚合，物理事实） | `purchase_order_schedules.received_qty` / `rejected_qty`（只读缓存） | `receipt_service` 与其它服务各自累加；在计划行另存“已发/在途” |
| 采购在途 / 提货方式 | **本轮不建模**（缺口见 §6.10；规划 ATP-2 时改判为 P1 前置，见 §2.7.9.10 A4）；运输段唯一权威为 `transport_handovers` | 未来在途视图（只读） | 在 `deliveries` 上并行加伪状态字段冒充“在途” |
| 服务执行进度 | `work_orders` + `work_order_operations`（状态与报工） | 服务计划行完成度视图 | `sales_order_schedules(schedule_kind='service')` 另存已执行量 |
| 开票已开金额 | `customer_invoice_lines`（过账后的金额事实，经 `schedule_id` 挂开票计划） | `sales_order_billing_plan.billed_amount`（只读投影） | 计划侧与发票侧各自累加；发票行回写计划金额 |

#### 2.9.3 审视发现与处理

| # | 发现 | 风险 | 处理 | 状态 |
|---|---|---|---|---|
| 1 | `location_id` 与潜在 `fulfillment_node_id` 会双写 | 同一地点两个来源 | 只保留 `location_id`，新增单节点约束 | 已修 |
| 2 | `rejected` 曾并入 `cancelled` | 无法区分“可重派”与“业务取消” | 独立终态 + `reject_reason` + 头 `exception` | 已修 |
| 3 | `qty_fulfilled` 与 `qty_shipped` 并存 | 可能被同时手工改 | 保留双字段，`qty_fulfilled` 仅由签收/提货事件写入 | 已明确 |
| 4 | 订单头状态可能被直接更新 | 与履约行不一致 | 头状态只由 `apply_projection` 写入投影缓存（可重算、幂等），无业务服务直写（SSOT-02） | 已符合 |
| 5 | 配送/包裹信息可能落在履约行 | 与 shipment 双写 | 履约行只存 FK，运单号归 `handling_units` | 已符合 |
| 6 | 平台状态可能被当内部状态 | 语义折叠 | `source_status` 只读 + `internal_status` 可写 | 已明确 |
| 7 | 可用量口径可能散落各渠道 | 多渠道口径漂移 | 统一 `stock_availability_service` + SP0 配置 `availability_caliber` | 已修 |
| 8 | 计划可用量可能回写余额 | 交易/计划混层 | SP10 只读接口，不回写 | 已符合 |
| 9 | `qty_open` 若落库 | 与四项数量冲突 | 保持派生不落库 | 已符合 |
| 10 | 退货可退量若落库 | 与退货行冲突 | 派生计算，不存余额；`qty_authorized` 即占用（§6.6.4） | 已细化 |
| 11 | 包裹实装数量与履约行数量可能不等 | 短装/多装被掩盖 | 包裹数量为独立事实（`handling_units`），差异记异常 | 待 SP6 细化 |
| 12 | `shipments` 视图与 `deliveries` 物理表看似两个发运来源 | 误把视图当写入源 | 明确 `shipments` 只读视图 + `write_anchor`，SoR 为 `deliveries`/`delivery_line` | 已修（与现有代码一致） |
| 13 | 交付累计量可能两处累加（`sales_order_schedules` 与履约行） | 重复计数或漏计 | SP2 迁移期单一写入规则，完成后 schedule 降为投影（§2.9.7 SSOT-04） | 新增 |
| 14 | 契约中的 `packing_units` 实际不存在 | 引用错表 | 统一为 `handling_units`，履约行只存 FK | 已修（命名） |
| 15 | `qty_fulfilled` 可能被多个事件写 | 数量跳变、对账困难 | 事件→字段单写映射（§2.9.7 SSOT-03）：仅签收/POD 或提货核销写 | 已明确 |
| 16 | 退货行金额快照被误当作可重算派生 | 促销/税变更导致历史金额漂移 | 定义为授权时定价快照落 `gross_amount` / `net_amount`，明细归 L1 | 已明确 |
| 17 | 退货头两轴状态可能被直接写 | 与退货行不一致 | 头状态只派生（§6.6.1） | 已符合 |
| 18 | 采购收货累计可能在 `receipt_service` 与 `delivery_lines` 两处累加 | 与销售侧 SSOT-04 同类，重复计数 | 物理事实 = `delivery_lines.arrived_qty`；计划行 `received_qty` 仅为缓存，只由过账后重算写（SSOT-12） | 新增 |
| 19 | 开票计划 `billed_amount` 与发票行可能双写 | 已开金额漂移、超额开票 | 金额事实 = `customer_invoice_lines`；`billed_amount` 只读投影（SSOT-11） | 新增 |
| 20 | 服务计划行可能另存“已执行量” | 与工单报工双份进度 | 执行事实 = `work_orders` / `work_order_operations`；计划行只做完成度视图（SSOT-13） | 新增 |
| 21 | 文档引用 `fulfillment_order_lines.qty_picked_up`，YAML 实际只有 `qty_fulfilled` | 按字段名写代码会直接失败；提货量无落点 | 提货已提量复用 `qty_fulfilled`，由核销事件写（与签收按 `fulfillment_type` 互斥） | 已修（v39 D1） |
| 22 | `fulfillment_pickups` 1:1 + 单 `picked_up_at` 无法承载多次部分提货 | 第二次核销覆盖或丢失 | 新增 `fulfillment_pickup_lines` 明细（按行按次）；头字段降为投影 | 已修（v39 D3） |
| 23 | `change_requests.cutoff_at` 与 `delivery_slots.cutoff_at` 双源 | 改期后窗口判定不一致 | 删除前者，实时读时段截止；保留回执字段 | 已修（v39 D4） |

#### 2.9.4 字段与命名规范

- 数量统一 `qty_*`；时间统一 `*_at`；外键统一 `*_id`；来源统一 `source_*`。
- 同一语义只允许一个字段名：禁止 `qty_ordered` 与 `qty_requested` 这类同义词并存。
- 状态枚举固定；新增状态必须走 spec 变更，不允许代码里加隐式状态。
- 派生字段命名 `*_view` / `*_derived`，或直接查询计算，不落业务表。

#### 2.9.5 落地校验

- **服务层**：数量不变式、状态守卫在写入前强校验。
- **数据库**：唯一约束 `(fulfillment_order_id, fulfillment_line_no)`；关键外键非空约束。
- **契约测试**：为每个事实写“唯一来源”断言（例如订单行数量不被履约流程修改）。
- **评审清单**：新增字段先回答“它是不是已有事实的派生？”。

#### 2.9.6 审视结论

- **已符合**：订单头状态派生、预留 1:N、hold 独立、计划量只读、`qty_open` 不落库。
- **本次已修**：`location_id` 单节点约束、`rejected` 独立状态、可用量口径配置化、SP0 配置补齐（`max_split` / `availability_caliber`）、发运事实收敛到 `deliveries`（`shipments` 为视图）、包裹统一命名 `handling_units`。
- **本轮已细化**：退货可退量与在途占用（§6.6.4）、退货两轴状态与正交处置（§6.6.1 / §6.6.5）、`qty_fulfilled` 事件单写、退货金额快照口径（§6.6.7）。
- **v3 复核新增**：采购收货累计（SSOT-12）、开票已开金额（SSOT-11）、服务执行进度（SSOT-13）三类“看起来可存、实为缓存”的量已入矩阵；元数据现状改为实测基线（存量有声明、增量待补齐），并补 `sales_order_billing_plan` 的 YAML/MD-09。
- **v31 单一事实复审**：库存总账归 `inventory_transactions`（balances/分桶表为缓存）、交付累计归 `delivery_lines.shipped_qty`、对客承诺只落计划行（履约行日期为执行排程）、头状态统一为“投影缓存”、提货核销事件归 `fulfillment_pickups`、补“退款进度”外部 SoR 行；删除旧列名 `delivery_lines.qty` 与旧表名 `packing_unit`。
- **v32 闭环两处外部依赖**：退款进度 → L1 契约（§6.6.9：事实清单 / 事件 / 映射 / 对账 / 验收）；V5 → v464+v465 同批发布编排（§9.1：依赖图 / 切换序列 / 回滚 / 门禁）。
- **v33 元数据模型驱动审视**：核实 `fulfillment_order_lines` 已存在（只补列，不建表）、`deliveries.order_id` 已可空（移除迁移项）；纠正 `validations:` 旧写法为 `guards:`；发现迁移号 v464/v465 已被 PII 迁移占用，实际改为 **v471/v472**；新增 T01–T22 任务分解（§9.2）。
- **v39 门店×电商审视**：R01–R20 / G1–G10 无新增事实类别，差异全部归配置；纠正 7 处漂移 D1–D7（`qty_picked_up`→`qty_fulfilled`、R07 新 key 重建、提货明细事件化、去 `change_requests.cutoff_at` 双源、运单单写投影、门店冻结改枚举、净增量补登记），新增 T23–T30（§2.7.21.9 / §9.2）。
- **待细化**：包裹实装数量与履约行差异（SP6）、交付累计量迁移切换（SP2）、异常码字典（SP8）。

#### 2.9.7 单一事实落地实现方案（任务分解）

**落地分层**：契约层（schema 约束）→ 写入层（唯一写服务）→ 派生层（只读视图/投影）→ 守卫层（契约测试 + 架构守卫 + 对账）。四层缺一不可：只有“约定”没有守卫，双写会在第一次赶工时复发。

| 任务 | 内容 | 落点（现有代码/对象） | 验收断言（可测） | 所属 |
|---|---|---|---|---|
| **SSOT-01** | 表→允许写入服务白名单：非白名单服务写表即失败 | `meta/tests/architecture/`（扩展现有跨域写表守卫） | 故意从非法服务写 `inventory_balances` / 退货行 `sales_order_lines` 时测试变红 | SP0 |
| **SSOT-02** | 状态统一走投影：订单头/履约头/退货头/交付头状态经 `apply_projection` + `status_reducers` 写入 | `meta/core/status_projection.py`、`meta/services/status_reducers.py` | 全仓无业务服务直接 `UPDATE ... status`；投影幂等（重复执行结果不变） | SP0 → SP2/SP5 接入 |
| **SSOT-03** | 数量事件→字段单写映射：每个 `qty_*` 只允许一个事件写 | `fulfillment_order_lines`、退货行 `sales_order_lines`、`delivery_line` | 契约测试逐字段断言：其它事件执行后该字段不变 | SP2（退货部分 SP5） |
| **SSOT-04** | 交付累计量单一写入：SP2 前 `sales_order_schedules.delivered_qty` 唯一写；SP2 后按 `delivery_line.fulfillment_line_id` 聚合写履约行，schedule 转只读投影；双模式下聚合键 = `fulfillment_line_id ?? schedule_id`（见 §2.7.9） | `shipment_service`、`sales_order_schedules`、`fulfillment_order_lines`、`delivery_line` | 一次交付确认只累加一次；部分发运（60 + 40）累计正确；切换后旧字段冻结，回填前后账实一致 | SP2 |
| **SSOT-05** | 只读视图复用 `shipments` 模式（`object_type: view` + `write_anchor`）：订单头状态、可退量、处置汇总 | `shipments` 现有实现为模板 | 视图不可直接写；写请求必达唯一服务入口 | SP2 / SP5 |
| **SSOT-06** | 派生量不落库清单 + “时点快照”例外登记 | schema 评审；清单纳入 §2.9.2 | `qty_open` / `qty_returnable` / 退款进度不建列；快照类（退货行 `gross_amount` / `net_amount`、价格、地址、承诺日期）必须注明“授权时快照” | SP0 |
| **SSOT-07** | 口径配置外置：可用量口径、拆单阈值、退货窗口/资格、提货超时 | SP0 配置（`availability_caliber` / `max_split` / `return_eligibility_rules` / `pickup_hold_days`） | 配置缺失时调用直接失败，不允许代码兜底默认值 | SP0 |
| **SSOT-08** | 双写对账任务：视图 vs 物理表、schedule vs 履约行、可退量 vs 已授权合计 | 异常队列（SP8）+ 定时任务 | 人为制造 1 条差异能在对账报表中检出并进异常队列 | SP8（SP2/SP5 提供基准） |
| **SSOT-09** | 迁移与回填：存量订单/计划行/交付单回填履约行与退货授权，幂等可重跑 | 迁移脚手架（SP0） | 回填两次结果一致；回填后旧字段只读 | SP2 / SP5 |
| **SSOT-10** | 字段评审清单固化：新增字段先答五问（已有事实？可派生？谁唯一写？由哪个事件写？迁移影响？） | spec 模板 + CR 检查 | 新 schema PR 未填五问不允许合并 | SP0 起长期 |
| **SSOT-11** | 开票计划单写：`billed_amount` 只由发票过账后重算，唯一金额事实为 `customer_invoice_lines`；计划侧禁止接受外部写入 | `sales_order_billing_plan`、`customer_invoice/` 过账入口 | 同一计划行重复过账不重复累计；手工改 `billed_amount` 被拒；计划合计与发票合计恒等 | v472 |
| **SSOT-12** | 采购收货累计单写：物理事实 = `delivery_lines.arrived_qty`（按 `schedule_id` 聚合）；`purchase_order_schedules.received_qty` / `rejected_qty` 只由收货过账后重算 | `receipt_service`（过账入口）、`delivery_lines`、`purchase_order_schedules` | 一次过账只累加一次；60 + 40 分批收货累计正确；两处重算结果恒等 | SP2（与 SSOT-04 对称） |
| **SSOT-13** | 服务执行进度单写：执行事实 = `work_orders` / `work_order_operations`；`schedule_kind=service` 不落“已执行量”，只提供完成度视图 | `work_execution_service`、服务计划行 | 计划行无可写执行量字段；工单报工后完成度由视图反映 | SP4 / 服务履约 SP |

**执行顺序（与 §13 对齐）**

1. **阶段 A（SP0/SP4）**：SSOT-01/02/06/07 先落基座；SSOT-03 先出映射草案（不写代码）。
2. **SP2**：SSOT-03/04/05 全量落地，SSOT-09 做存量回填。
3. **SP5**：复用 SSOT-02/03/05 处理退货两轴、可退量、处置汇总；SSOT-03 扩退货事件。
4. **SP6**：补包裹实装数量（`handling_units`）与履约行差异，接入 SSOT-08 对账。
5. **SP8/SP9**：对账与异常队列成型；渠道 adapter 只能调用唯一服务入口（SSOT-01 守卫覆盖）。
6. **v471/v472（本轮已排期；历史代号 v464/v465）**：v471 为**已存在的** `fulfillment_order_lines` 补 `schedule_line_id` / `allocated_available_qty`，并加 `delivery_line.fulfillment_line_id`；v472 开票计划拆分时同步落 SSOT-11（`billed_amount` 投影），SSOT-12 与 SSOT-04 在采购侧对称落地；SSOT-13 后置到服务履约接线 SP。

**明确不做**：不引入 CDC/消息总线做多写同步；不建第二套库存/订单事实表；不以“定时修数”代替唯一写入口。

#### 2.9.8 元数据模型驱动审视（v33 实证：对象现状 × 落点 × 漂移纠正）

> 依据：`.trae/rules/meta-model-schema-sync.md`（YAML 唯一真相源）、`docs/specs/spec-bo-metadata-single-source-2026-11-11.md`（R1–R8 / E1–E9 / 四集合门禁）、`docs/architecture/02-yaml-conventions-v2.md`。
> **v33 实证链路**：`meta/schemas/*.yaml` → `meta/schemas/generated_schema.sql` → `meta/migrations/v*.py` → `guards` / 钩子；核查时间 2026-12-08。

**三条核查结论**

1. **履约行不是“待建对象”**：`meta/schemas/fulfillment_order_line.yaml` 已存在，`generated_schema.sql` 已建 `fulfillment_order_lines`（数量六件套、`status` 12 值、`promised_ship_date/promised_delivery_date`、`split_reason`、`shipment_id`、`packing_unit_id` 均在）。落地动作是 **ALTER 补列 + 补索引**，不是 CREATE TABLE。
2. **真正的结构缺口收缩为 3 个**：`fulfillment_order_lines.schedule_line_id`（履约→承诺锚点）、`delivery_lines.fulfillment_line_id`（交付真源）、`sales_order_billing_plan`（开票计划）。其余为字段/枚举/新表增量。
3. **迁移编号必须更正**：`meta/migrations/` 中 `v464` / `v465` 已被 PII 迁移占用（`v464__access_audit_log`、`v465__pii_reveal_request`，当前最大 `v470`）。本方案实际取 **v471 / v472**；历史章节中的 v464/v465 一律按下表映射阅读。

| 方案代号 | 实际迁移号 | 性质 | 用途 |
|---|---|---|---|
| v464 | **v471** | 纯增量，零回填 | 可空列 + 新表 + 索引 + 枚举种子 |
| v465 | **v472** | 有数据搬迁 | `sales_order_billing_plan` 拆分与读写切换 |
| v466+ | **v473+** | 后续 | 按仓库号段顺延，禁止复用 |

**2.9.8.1 对象现状（YAML × generated_schema.sql）**

| 对象 | YAML | 生成 SQL | 现状结论 | 本轮动作 |
|---|---|---|---|---|
| `fulfillment_order` | 有 | 有 | 头骨架存在；缺状态机/动作声明收敛 | 补 `transitions` / `actions` |
| `fulfillment_order_line` | 有 | 有（L2888-2935） | 字段/枚举/索引大体齐全；**无** `schedule_line_id`、**无** `allocated_available_qty` | ALTER 补 2 列 + 索引 |
| `delivery` | 有 | 有 | `order_id` **已可空**（`delivery.yaml:235`），无需改 | 不改 |
| `delivery_line` | 有 | 有 | 有 `schedule_id` / `order_line_id` / `shipped_qty`；**无** `fulfillment_line_id` | ALTER 补 1 列 + 部分索引 |
| `handling_unit` | 有 | 有 | **无** `delivery_id` / `tracking_no` / `carrier_name`（仅 `source_doc_type/source_doc_id`） | ALTER 补 3 列 |
| `handling_unit_item` | 有 | 有 | **无** `delivery_line_id` | ALTER 补 1 列 |
| `sales_order` | 有 | 有 | **无** `channel` / `order_source` / `source_order_no` / `source_order_id` / `refund_mode` / `refund_channel` / `exchange_mode` | ALTER 补 7 列（除 `source_order_no` 外均可空） |
| `sales_order_line` | 有 | 有 | 已有 `reference_line_id` / `return_reason`；**无** `qty_authorized` / `credit_action` / `inventory_disposition` / `replacement_action` | ALTER 补 4 列 |
| `sales_order_schedule` | 有 | 有 | `promised_date` 当前 `required: true`；status 仅 `planned/confirmed/completed/cancelled`；**无** `promise_type` | 增 `promise_type` + 放宽日期 |
| `inventory_reservation` | 有 | 有 | 已有 `valid_to` / `peg_type` / `demand_object_type` / `demand_object_id` / `demand_line_id`；`reservation_key` 唯一键存在 | **零新增列** |
| `inventory_transaction` | 有 | 有 | 已有 `sales_order_line_id`（L308），处置流水可回指退货行 | **零新增列** |
| `change_request` | 有 | 有 | 已有 `target_object_type/id`、`revision_no`、`change_set_id`、`applied_at` 等；**无** `external_ref_no` / `external_status` | ALTER 补 2 列（v39 去 `cutoff_at`） |
| `item_structure` | 有 | 有 | **无** `bundle_fulfillment_policy` / `bundle_ship_mode` | ALTER 补 2 列（DDL 默认） |
| `delivery_slot` | 无 | 无 | 待建 | 新建 YAML + 表 |
| `fulfillment_pickup` | 无 | 无 | 待建（头 1:1） | 新建 YAML + 表 |
| `fulfillment_pickup_line` | 无 | 无 | 待建（核销明细，v39 D3） | 新建 YAML + 表 |
| `carrier_capability` | 无 | 无 | 待建（配置对象，v39） | 新建 YAML + 表 |
| `sales_order_billing_plan` | 无 | 无 | 待建（v472） | 新建 YAML + 表 + 搬迁 |
| `inventory_allocation_rule` / `inventory_quota_ledger` | 无 | 无 | 待建/扩展 | 新建或扩展 |

> 漂移纠正：① v32 及更早称 `fulfillment_order_lines`“待建/最大结构缺口” → 已存在，改为补列；② “`deliveries.order_id` 需改可空” → 已可空，移除该迁移项；③ `sales_order_schedules.delivered_qty` 为 v160 迁移新增但 YAML/SQL 未声明 → 在 v471 补声明（漂移收口，见 §6.12.5）；④ 跨字段校验一律用 `guards:`，`validations:` 顶层已废弃，不得再新增。

**2.9.8.2 变更项 × 元数据落点矩阵**

| 变更项 | YAML 落点 | 元模型表达方式 | 生成/迁移 | 守卫与备注 |
|---|---|---|---|---|
| `document_category=exchange` | `type_definition.yaml` 枚举 + 种子数据 | `enum_values` | v471 种子 + `message_catalog` 补键 | 字典校验；`return/exchange` 才允许退货字段 |
| 渠道/来源 | `sales_order.yaml`：`channel`（b2b/retail/ecommerce）、`order_source`、`source_order_no`、`source_order_id` | 字段 + 枚举 + 自引用 FK | v471 ADD COLUMN；部分唯一索引 `(tenant_id, order_source, source_order_no) WHERE source_order_no IS NOT NULL` | `guards:`：电商/门店来源必须带 `source_order_no`；`source_order_id` 仅退货/换货可填 |
| 退货/换货头 | `sales_order.yaml`：`refund_mode`、`refund_channel`、`exchange_mode`（均可空） | 字段 + 枚举 | v471 | `guards:`：仅 `document_category in (return,exchange)` 可非空；`credit_only` 禁止物理收货 |
| 退货行 | `sales_order_line.yaml`：`qty_authorized`、`credit_action`、`inventory_disposition`、`replacement_action` | 字段 + 枚举 | v471 | `field_policies`：批准/终态只读；`guards:`：`qty_authorized <= 可退量` |
| 承诺 | `sales_order_schedule.yaml`：`promise_type`（firm/indicative），`promised_date` `required: false` | 字段 + 枚举 | v471；SQLite 放宽非空需重建表，按“新表 + copy”执行 | `guards:`：`schedule_kind=delivery` 时 `promised_date` 必填 |
| 履约行锚点 | `fulfillment_order_line.yaml`：`schedule_line_id`（FK `sales_order_schedules`）、`allocated_available_qty` | 字段 + FK + 索引 | v471 两列均可空；唯一性沿用 `(fulfillment_order_id, fulfillment_line_no)` | 不回填；新行必须带 `schedule_line_id` |
| 交付真源 | `delivery_line.yaml`：`fulfillment_line_id` | 字段 + FK | v471 可空 + 部分索引 | SSOT 唯一真源；挂载排他（`schedule_id` 与 `fulfillment_line_id` 二选一） |
| 箱归属 | `handling_unit.yaml`：`delivery_id`、`tracking_no`、`carrier_name`；`handling_unit_item.yaml`：`delivery_line_id` | 字段 + FK | v471 | `guards:`：`delivery_line` 必须属于同一 `delivery`；箱必须归属交付 |
| 开票计划 | 新建 `sales_order_billing_plan.yaml`：`numbering`、`billing_status transitions`、`computed billing_amount`、`derived billed_amount` | 全量声明 | v472 建表 + copy + 兼容视图 | MD-09；`billed_amount` 只读投影 |
| 时段 | 新建 `delivery_slot.yaml`：容量/已占/窗口 | 字段 | v471 | 容量扣减服务守卫 |
| 配额 | 扩展 `inventory_allocation_rule.yaml`；新建 `inventory_quota_ledger.yaml` | 字段 + 枚举 | v471 | 追加式：DB 触发器 + 唯一 seq；原子扣减服务 |
| 提货核销 | 新建 `fulfillment_pickup.yaml`（头 1:1）+ `fulfillment_pickup_line.yaml`（按行按次明细）：`pickup_code numbering` + 核销状态 | 字段 + `numbering` + `transitions` | v471 | 核销动作过 `actions` 审计；明细唯一 `(pickup_id, line_id, seq)` + `idempotency_key` |
| 预留 TTL | 无 YAML 变更（`valid_to` / `peg_type` / `reservation_key` 已有）；`demand_object_type` 增 `stock_display` / `stock_safety` / `quality_hold` | 枚举扩展 | v471 种子 | 仅补 `peg_type=soft` 过滤；冻结不计可售 |
| 变更窗口 | `change_request.yaml`：`external_ref_no` / `external_status`（可空；无 `cutoff_at`） | 字段 + `transitions` | v471 | G6；窗口实时读 `delivery_slots`，服务守卫判可改阶段 |
| 组合品策略 | `item_structure.yaml`：`bundle_fulfillment_policy` / `bundle_ship_mode` | 字段 + 枚举 + `guards:` | v471 ADD COLUMN（DDL 默认 `explode_only` / `ship_independent`） | `guards:`：`ship_together ⇒ policy ≠ explode_only`；零回填 |
| 承运商能力 | 新建 `carrier_capability.yaml`：carrier / service_level / capability / 有效期 | 字段 + 枚举（配置对象） | v471 | 只读引用；缺配置视为不可拦截 |

**元模型表达方式**：`guards:` 承载跨字段/跨状态校验（`validations:` 顶层已废弃）；`transitions:` 是状态机唯一真源；`actions:` 承载业务动作；`field_policies` 承载状态相关只读；`computed` / `derived` 承载派生只读；`aspects` 承载横切（审计）；`document.line_object` 绑定头行关系；`numbering` 承载取号。

**现状基线（2026-12-07 实测 `meta/schemas/*.yaml`）**：`transitions` 103 处、`action_runtime` 32 处、`field_policies` 27 处、`numbering` 21 处、`relations` 302 处、`view_definition` 17 处。声明机制已存在且在存量对象上被使用；问题不是“平台没有能力”，而是**本 spec 新增对象与新增列尚未全部声明**。因此判据是“存量已覆盖、增量补齐”，不能写成“全仓空转/未声明”。

**合规矩阵**

| 维度 | 规范要求（单一来源） | 本 spec 新增对象现状 | 判定 | 必须补的声明 / 约束 |
|---|---|---|---|---|
| 形状 / DDL | YAML 唯一源，`sync_schema` diff → dry-run → execute | 存量对象已有 YAML/SQL；本轮增量 = 6 个新对象/表 + 24 处补列（v471） | 部分覆盖 | 先改 YAML 再 `--generate`；禁手写建表/加列迁移 |
| 单据六件套 | `document.{number_field,business_date_field,state_field}` | 履约头已有；退货复用 `sales_orders`，document 块已存在 | 已覆盖 | 退货类型只需补 `number_sequence_id` 指向 |
| 枚举 | `enum_values`（`label/color/category/is_initial`） | 两轴/处置/提货状态散在正文 | 缺失 | 全量枚举声明，禁 Python 字面量 |
| 状态机 | `transitions` + `rules`（`action_ref/state_field/from_states/to_state/triggers/ui_hints`） | 履约行已有 `transitions`；退货两轴仍为派生；新对象待声明（存量已用 103 处） | 部分覆盖 | 每个**主状态机**一个 transitions 块；退货两轴不落状态列 |
| 状态 × 字段 | `field_policies` | 新增对象未声明（存量 27 处，运行时强制度由 MD-04 验证） | 缺失 | 授权后、过账后、终态只读策略 |
| 动作 | `action_runtime`（`action_ref/handler/permission/governance/idempotent/input/output`） | 履约行已有 `field_policies`/`relations`；`split` / `reject` / 核销动作待声明（存量已用 32 处） | 部分覆盖 | 见下方动作矩阵 |
| 权限 | R3 单一声明源 + R2 单段码 + R6 四集合 CI | 未声明 | 缺失 | `authorization.permissions` 权威，动作只引用 |
| 关系 / 值帮助 | `relations` + `value_help` + relation_types 注册表 | 未声明 | 缺失 | 行→头、处置→行、核销→履约行 |
| 视图对象 | `object_type: view` + `write_anchor`（`shipments` 模式） | 派生视图未定 | 部分覆盖 | 可退量/处置汇总/状态视图一律 view |
| 取号 | `numbering` 声明 | 退货单号复用 `sales_orders` 既有取号（`order_no`）；`pickup_code` 未声明 | 部分覆盖 | `pickup_code` 走 E6 统一取号，禁服务内拼号 |
| 精度 | 统一 `rounding`，金额/数量精度显式 | 退货行 `gross_amount` / `net_amount` 与数量精度未定 | 缺失 | 复用 E5 精度单源 |
| 子表 / 行号 | `ui_view_config.child_object` + 行唯一键 | 履约行已有 `unique(fulfillment_order_id, fulfillment_line_no)`；其余新对象待补 | 部分覆盖 | 行对象全部加组合唯一索引 |

**对象声明清单（YAML 要点）**

| 对象 | YAML | 必须声明 | 特别约束 |
|---|---|---|---|
| `fulfillment_order`（改造） | `fulfillment_order.yaml` | 保留现有 document/aspects；`ui_view_config` 增 `child_object: fulfillment_order_line`；`action_runtime`: split / cancel | 拆行不修改订单行数量 |
| `fulfillment_order_line`（**已存在，补列**） | `fulfillment_order_line.yaml` | 补 `schedule_line_id`（FK 承诺行）、`allocated_available_qty`；沿用现有 `unique(fulfillment_order_id, fulfillment_line_no)` 与终态 `field_policies` | 不建 `document` 块（非单据）；**不重建表** |
| `sales_order_billing_plan`（新，**v472**） | `sales_order_billing_plan.yaml` | 父关系 `order_line_id`、`plan_no` 取号、`billing_basis` / `billing_percent` / `billing_fixed_amount` 互斥、`billing_status` transitions、`billed_amount` 只读 | `id` 保留原 `sales_order_schedules.id`（发票行 `schedule_id` 不改值）；不挂计划行/履约行；与发票行 1:N |
| ~~`return_order`~~ | — | **v30 撤销**：退货复用 `sales_orders`（`document_category=return`），不建独立退货单对象；逆向/退款状态派生 | 头状态不落列 |
| ~~`return_order_line`~~ | — | **v30 撤销**：退货行复用 `sales_order_lines`（`reference_line_id` + `return_reason`）；**v471** 仅加 `qty_authorized` + 三处置列 | 授权后 `qty_authorized` 只读 |
| ~~`return_line_dispositions`~~ | — | **v30 撤销**：处置执行复用 `inventory_transactions`（`sales_order_line_id` 回指退货行） | 只追加，更正靠反向过账 |
| `fulfillment_pickups`（新） | `fulfillment_pickup.yaml` | 1:1（`unique(fulfillment_order_id)`）、`pickup_code` 取号、`picked_up_at` 只读 | 核销动作幂等键 = `pickup_code` |
| `delivery_slots`（新） | `delivery_slot.yaml` | 窗口字段 + 容量/已占 + `unique(tenant_id, location_id, slot_date, slot_code)` | 容量扣减服务守卫；不建第二套预约表 |
| `inventory_allocation_rules`（扩展）/ `inventory_quota_ledger`（新） | 两份 YAML | 规则优先级/阈值；账本 `unique(tenant_id, rule_id, seq)` + 只追加 | 账本更正靠反向分录，禁止 UPDATE |
| 既有对象补列 | `sales_order.yaml` / `sales_order_line.yaml` / `sales_order_schedule.yaml` / `delivery_line.yaml` / `handling_unit*.yaml` | 见 §2.9.8.1 的 12 处补列；每个新列必须带 `description` 与 `semantics` | **禁止**只改迁移不改 YAML |
| ~~`fulfillment_line_holds`~~ | — | **v29 撤销**：复用 `holds` 表（`object_type` 自由文本），只拦动作 | 不写 `status='on_hold'` |
| 派生视图 ×3 | view 声明 | `object_type: view` + `write_anchor` | 可退量、处置汇总、订单状态；禁止建物理派生表 |

**动作与权限矩阵**（编码遵循 R2 单段 `{bo}:{action}`，声明遵循 R3）

| action_ref | permission | governance | idempotent | 关键校验 |
|---|---|---|---|---|
| `fulfillment_order.split` | `fulfillment_order:split` | audit | 否 | 拆分数量 = 原行未履约量，留拆分原因 |
| `fulfillment_line.hold` / `release` | `fulfillment_order:update` | audit | 是 | 走 hold 表，不改履约行状态 |
| `fulfillment_order.verify_pickup` | `fulfillment_order:pickup` | audit | 是 | 幂等键 `pickup_code`；行级核销 |
| `sales_order.create_return` | `sales_order:create_return` | audit | 否 | 并发不超退；批准即占用可退量（现有 action，v30 不改名） |
| `sales_order.receive_return` | `sales_order:receive_return` | audit | 否 | 收货不直接改库存余额 |
| `sales_order.inspect_return` | `sales_order:inspect_return` | audit | 否 | 检验结果驱动拆行/处置 |
| `sales_order.post_return_disposition` | `sales_order:dispose_return` | audit | 是 | 每次过账唯一 `inventory_txn_id` |
| `sales_order.request_refund` | `sales_order:refund` | audit | 是 | 只发请求，路由归支付/L1 |
| `sales_order.cancel_return` | `sales_order:cancel_return` | audit | 否 | 释放未收货行的可退量占用 |

> 约束：动作必须显式声明，**禁止依赖 canonical 回退**（F9 根因）；在 E1 落地前，`action_runtime.permission` 与 `authorization.permissions` 必须一致，由 CI 四集合校验拦截分歧。

**元数据门禁任务（MD-01 ~ MD-11）**

| 任务 | 内容 | 落点 | 验收 | 所属 |
|---|---|---|---|---|
| **MD-01** | YAML 先行：对象/视图 YAML 评审通过后才写服务 | `meta/schemas/` | 无 YAML 声明的对象不允许提交服务代码 | SP0 |
| **MD-02** | DDL 单源：YAML diff → dry-run → execute | `sync_schema` 流程（E2） | 迁移脚本由 diff 生成；无手写建表 | SP0 |
| **MD-03** | 状态机单源：`transitions`/`rules` 唯一，服务层禁转移表 | YAML + 状态服务（E4） | 删除/禁止 Python 转移常量；非法转移被拦 | SP0 → SP2/SP5 |
| **MD-04** | `field_policies` 启用：授权后/过账后/终态只读 | 新对象 YAML | 越权改已授权数量或已过账处置被拒 | SP5 |
| **MD-05** | 权限声明闭环：权威声明 + 动作引用 + 四集合 CI | E1/E7/E9 门禁 | `引用集−声明集/入库集` 为空，否则 exit 1 | SP0 起长期 |
| **MD-06** | 动作运行时入链：`registry.call` 过审计/组织范围/字段策略/事件 | `bo_action_registry`（D3 修复） | 退货动作与通用 CRUD 合规性等价 | SP0 |
| **MD-07** | 精度与取号：退货行金额快照（`gross_amount` / `net_amount`）用 `rounding`；退货单号沿用 `sales_orders` 既有取号（`order_no`），`pickup_code` 用 `numbering` | E5/E6 | 金额误差可复现为 0；取号不重复 | SP5 / SP6 |
| **MD-08** | 视图禁令：派生只做 `object_type: view` + `write_anchor` | `shipments` 为模板 | 视图不可写；无物理派生表 | SP5 |
| **MD-09** | 开票计划对象 YAML 先行：`numbering` / `rounding` / `billing_status` transitions / `field_policies` 一次声明；`billed_amount` 标注只读投影 | `meta/schemas/sales_order_billing_plan.yaml` | YAML 评审通过前不写 `billing_plan_service`；`billed_amount` 无手写 UPDATE | **v472** |
| **MD-10** | Schema 漂移零容忍：`sync_schema --check --against snapshot` 与 `--against db` 同时绿才允许合并；`sales_order_schedules.delivered_qty` 等存量漂移随 v471 补声明 | `meta/schemas/generated_schema.sql` + `meta/architecture.db` | 两处 check 均 exit 0；快照无未声明差异 | SP0 起长期 |
| **MD-11** | 迁移编号唯一：提交前核对 `meta/migrations/` 最大号；禁止复用已占用号段 | `meta/migrations/` | 本方案固定 **v471 / v472**；后续从 v473 起顺延 | SP0 |

**2.9.8.3 生成物与守卫链（每个任务的固定验收顺序）**

| 顺序 | 命令 | 作用 | 失败处理 |
|---|---|---|---|
| 1 | `python -m meta.tools.sync_schema --generate` | 由 YAML 重生成 `generated_schema.sql` | YAML 语法/引用错误就地修 |
| 2 | `python -m meta.tools.sync_schema --check --against snapshot --tracked-only` | 校验快照与 YAML 一致（CI 门禁） | 禁止提交；先 `--generate` |
| 3 | `python -m meta.tools.sync_schema --check --against db --local meta/architecture.db` | 校验真实库与生成物一致 | 跑迁移或修 YAML |
| 4 | `python tools/gen_tenant_tables.py --check --tracked-only` | 新表必须纳入租户建表清单 | 补租户表声明 |
| 5 | `python -m meta.core.message_catalog --check` | 枚举/错误码消息目录完整 | 补 `meta/messages/*.yaml` |
| 6 | `python -m meta.tools.declaration_gate` | 对象/字段/动作声明门禁 | 补声明，禁止 canonical 回退 |
| 7 | `python -m meta.tools.validate_ui_view_config` | 视图配置合法 | 修 `ui_view_config` |
| 8 | `python d:\filework\test.py --all` → 失败再 `--failed` | 唯一测试入口（禁 pytest，L1） | 按 `fix_tasks.json` 修复 |

> 提交前钩子另有 `specs-index`：首次失败是正常的（需重生成 `docs/specs/INDEX.md`），`git add docs/specs/INDEX.md` 后重跑同一命令即可。

**与 SSOT 任务的关系**：§2.9.7 管“事实写入与派生”，本节管“声明与门禁”。新增对象两条线都要过——缺 YAML 声明不得写服务，缺 SSOT 守卫不得宣称完成。验收顺序固定为：YAML 评审 → diff dry-run → 服务实现 → 契约测试 → CI 四集合 + SSOT 守卫。采购侧（§6.10）与服务侧（§6.11）本轮**不新增对象**（复用 `deliveries` / `receipt_line` 视图 / `work_orders`），因此没有 YAML 新增缺口，但必须遵守 SSOT-12 / SSOT-13，且不得为“看起来支持在途”而给 `deliveries` 增加并行状态列。

---

## 3. 统一 / 分叉判定原则

**三问判定法**

1. 这个对象是否承载“货物或资金的真实移动”？是 → 必须统一（订单、交付、库存、退货）。
2. 这个差异是否只影响“流程步骤/规则”？是 → 用配置或策略表达，不新建对象（拆单、寻源、促销、支付）。
3. 这个差异是否会产生“第二份事实”？会 → 禁止（例如为电商单独建库存表）。

**结论**

| 类别 | 对象 | 判定 |
|---|---|---|
| 统一事实 | 订单头/行、交付单、库存余额/流水/预留、退货单、价格快照 | 一套 |
| 统一 + 扩展 | 履约单（头统一，行新增）、客户/伙伴（party 统一） | 一套 + 扩展 |
| 策略分叉 | 渠道、订单类型、承诺方式、拆单、寻源、促销、支付、退货规则 | 配置/策略 |
| 独立应用 | 电商前台、OMS 编排、分析与报表 | 可独立部署，但事实回主库 |

---

## 4. 现有对象统一矩阵

| 对象 | 现有实现 | 复用判断 | 缺口 |
|---|---|---|---|
| 销售订单 | `sales_orders` + `sales_order_lines` | 直接复用 | 缺 `channel` / `order_source`（单据性质已有 `document_type_id`） |
| 订单履约状态 | `sales_order_fulfillment_service` 聚合 | 直接复用 | 无 |
| 履约单头 | `fulfillment_orders`（客户/站点/交付方式） | 骨架复用 | 无行子对象、无数量 |
| 履约行 | 无（需求在 `wave_line` / 预留） | **新建** | `fulfillment_order_lines` |
| 订单拆分 | 无独立决策服务 | **新建策略** | 行级拆分与数量分配 |
| 寻源/选址 | `fulfillment_routing_service` 仅选工作流模板 | 扩展 | 未按库存可用性/距离/成本选址 |
| 交付/发运 | `deliveries`（`doc_type` 统一） | 直接复用 | 箱归属：`handling_units.delivery_id`（v28 已定，加可空外键） |
| 库存余额 | `inventory_balances` | 直接复用 | 缺安全库存/冻结字段口径 |
| 库存流水 | `inventory_transactions` + 过账服务 | 直接复用 | 无 |
| 库存预留 | `inventory_reservations`（`peg_type` 硬/软、`valid_to` TTL、状态机） | 高度复用 | 到期释放任务已存在（`expire_reservations`），仅补 `peg_type=soft` 过滤 |
| 可用量/ATP | `stock_availability_service` | 扩展 | 未扣安全库存/冻结；在途默认不计 |
| 波次/拣货 | `wave_allocation_service`（FEFO/FIFO 等） | 直接复用 | 无 |
| 发运/签收 | `shipment_service` + `deliveries` | 直接复用 | 无 |
| 退货 | 销售退走订单 + `sales_return` 交付单 | **复用销售订单**（不建 RMA 表） | `document_category=return/exchange` + `reference_line_id` + 三处置列 |
| 自提 | `fulfillment_type=pickup` + `site_id` | 扩展 | 提货单/核销码/门店备货 |
| 价格/促销 | `pricing_determinations` + 行内折扣 | 扩展 | 促销主数据与价格快照 |
| 客户/伙伴 | `parties` + `party_relations` | 直接复用 | B2C 消费者用 `party_type=person` |

---

## 5. 目标架构

```text
┌──────────────── 渠道前台（可独立） ────────────────┐
│  B2B 销售单 / 门店 POS / 电商网站·小程序·平台      │
└───────────────────────┬────────────────────────────┘
                        │ 统一订单入口（幂等键 + 来源号）
┌───────────────────────▼────────────────────────────┐
│ 订单层：sales_orders / sales_order_lines            │
│  channel · document_category · order_source · 价格快照 │
└───────────────────────┬────────────────────────────┘
                        │ 拆单 / 承诺
┌───────────────────────▼────────────────────────────┐
│ 履约决策层（OMS 语义）                              │
│  fulfillment_orders（头：客户/地点/方式/收货人）    │
│  fulfillment_order_lines（行：订单行/物料/数量）    │
│  sourcing decision（可用量·距离·成本·单点优先）     │
└──────────┬────────────────────────────┬────────────┘
           │ 分配                        │ 例外
┌──────────▼──────────┐        ┌────────▼─────────┐
│ 库存层（唯一账本）   │        │ 异常队列          │
│ balances / ledger   │        │ 短拣·拒单·超时    │
│ reservations(TTL)   │        └──────────────────┘
│ 可用量口径          │
└──────────┬──────────┘
           │ 波次/拣货/打包
┌──────────▼────────────────────────────────────────┐
│ 执行层：wave / tasks → deliveries（发运/收货）      │
└──────────┬────────────────────────────────────────┘
           │ 逆向
┌──────────▼────────────────────────────────────────┐
│ 逆向层：sales_orders(return/exchange) · 退货行       │
│  → deliveries(doc_type=sales_return) → 库存流水     │
└───────────────────────────────────────────────────┘
```

**架构约束**
- 库存只有一套账本；任何渠道不得直写余额，只能通过库存流水。
- 订单事实只有一个入口；前台订单必须先落 `sales_orders`（或渠道暂存后转换），不得直接生成交付单。
- 履约单只做分组与状态，执行仍由工作流驱动。
- 退货必须有退货/换货**订单**（`sales_orders`，`document_category=return/exchange`）；交付单只是逆向执行载体。

---

## 6. 对象细化

### 6.1 `sales_orders` 扩展

| 字段 | 类型 | 说明 |
|---|---|---|
| `channel` | enum | `b2b` / `retail` / `ecommerce`（新增列） |
| `order_source` | string? | 来源系统/平台（网站、POS、第三方平台）（新增列） |
| `source_order_no` | string? | 外部订单号，配合租户内唯一索引做幂等（新增列） |
| `price_snapshot` | json? | 下单时价格/促销快照（B2C 必填，B2B 可选，SP7） |

> 不新增 `order_type` 列：单据性质复用已有 `document_type_id` → `type_definitions.document_category`（standard / return / exchange…）；自提是 `fulfillment_type=pickup`。不新增 `sales_order_b2c` 表；差异字段可空，由 `document_category` + 服务校验约束。

### 6.2 `fulfillment_orders` + `fulfillment_order_lines`（已存在，补列）

**头（复用现有）**：`customer_account_id`、`site_id`（履约地点）、`fulfillment_type`（delivery/pickup/ship_from_store）、`delivery_mode`、`status`。

**行（`fulfillment_order_lines` 已存在，本轮补 `schedule_line_id` / `allocated_available_qty`；SP2 字段契约）**

> 定位：履约行是“可独立分配、发运、核销”的最小执行单位。一条销售订单行可拆成 1..N 条履约行；拆单只拆履约行，**不修改销售订单行数量**。

**A. 标识与关联**

| 字段 | 类型 | 必填 | 约束 / 默认 | 说明 |
|---|---|---|---|---|
| `id` | integer | 是 | PK | 技术主键 |
| `fulfillment_order_id` | integer | 是 | FK → `fulfillment_orders.id` | 所属履约单 |
| `fulfillment_line_no` | string(40) | 是 | 同履约单内唯一 | 行号，如 `FO-202612-0001-01` |
| `order_line_id` | integer | 是 | FK → `sales_order_lines.id` | 来源销售订单行 |
| `schedule_line_id` | integer | 否（SP2 后必填） | FK → `sales_order_schedules.id`（`schedule_kind='delivery'`） | 来源**承诺计划行**；迁移期为空，回填后收紧为必填 |
| `parent_line_id` | integer | 否 | 自引用 FK | 拆出父履约行（首拆为空） |
| `split_seq` | integer | 是 | 默认 1 | 同一订单行下的拆出序号 |
| `change_version` | integer | 是 | 默认 1 | 变更版本号；变更生成新版本行 |
| `superseded_by_line_id` | integer | 否 | 自引用 FK | 被哪条新版本行取代（终态行只读） |

**B. 物料与地点**

| 字段 | 类型 | 必填 | 约束 / 默认 | 说明 |
|---|---|---|---|---|
| `item_id` | integer | 是 | FK | 物料 |
| `uom_id` | integer | 是 | FK | 单位 |
| `location_id` | integer | 否 | 软分配时为空 | 分配地点/仓库；**即履约节点**，不另建 `node_id` |
| `lot_id` | integer | 否 | 批次管理物料必填 | 批次/序列号维度 |

> **单节点约束**：一条履约行只能有一个非空 `location_id`。需要多地点履约时必须拆成多条履约行（拆单），不得在一行内放多个地点，也不得新增 `fulfillment_node_id` 与 `location_id` 双写。

**C. 数量（核心不变式）**

| 字段 | 类型 | 必填 | 约束 / 默认 | 说明 |
|---|---|---|---|---|
| `qty_requested` | numeric(18,4) | 是 | > 0 | 本履约行需求量（拆单后） |
| `qty_allocated` | numeric(18,4) | 是 | 默认 0，≤ `qty_requested` | 已预留数量 |
| `qty_shipped` | numeric(18,4) | 是 | 默认 0，≤ `qty_allocated`（负卖配置可放宽） | 已发运数量 |
| `qty_fulfilled` | numeric(18,4) | 是 | 默认 0，≤ `qty_shipped` | 已完成数量（送货=签收，自提=提货） |
| `qty_cancelled` | numeric(18,4) | 是 | 默认 0 | 已取消数量 |
| `qty_backordered` | numeric(18,4) | 是 | 默认 0 | 欠量/待补数量 |
| `qty_open` | — | 派生 | 不落库 | `qty_requested − qty_fulfilled − qty_cancelled − qty_backordered` |

**数量不变式（服务层强校验）**
1. `qty_requested = qty_fulfilled + qty_cancelled + qty_backordered + qty_open`
2. `qty_allocated ≤ qty_requested`；`qty_fulfilled ≤ qty_shipped ≤ qty_allocated`（负卖开启时仅放宽 `qty_shipped`）
3. 同一订单行下所有**当前版本**履约行的 `qty_requested` 之和 = 原订单行数量
4. 已发运/已开票的履约行禁止减少 `qty_requested`，只能走退货或补单

**D. 状态与时间戳**

`status` 枚举（只追加时间戳，不覆盖历史）：

`pending` → `allocated` → `released` → `picking` → `packed` → `shipped` → `delivered`
自提分支：`packed` → `picked_up`
拒绝分支：`pending` / `allocated` → `rejected`（寻源拒绝或节点拒单，可重派）
终态：`fulfilled` / `cancelled` / `rejected`；部分完成用 `partially_fulfilled` 标记（不替代终态判定）。

> `rejected` 与 `cancelled` 语义不同：`rejected` = 地点/分派拒绝，原履约行终止但允许按父行重派生成新履约行；`cancelled` = 业务取消，不再重派。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `status` | string(24) | 是 | 默认 `pending`；状态机见下 |
| `allocated_at` / `shipped_at` / `delivered_at` / `picked_up_at` / `cancelled_at` / `rejected_at` | datetime | 否 | 对应状态首次进入时间 |
| `short_reason` | string(200) | 否 | 短拣/缺货原因 |
| `reject_reason` | string(200) | 否 | 寻源拒绝/节点拒单原因（`rejected` 时必填） |
| `status_reason` | string(200) | 否 | 最近一次状态变更原因 |

**状态迁移与守卫**

| 当前 | 事件 | 目标 | 守卫条件 |
|---|---|---|---|
| `pending` | allocate | `allocated` | 可用量足够；无生效 hold |
| `allocated` | release | `released` | 已生成拣货任务 |
| `released` | pick | `picking` | 拣货开始 |
| `picking` | pack | `packed` | 拣货数量 = `qty_allocated` |
| `packed` | ship | `shipped` | 发运确认成功，库存已扣减 |
| `shipped` | deliver | `delivered` | 签收确认 |
| `packed` | pickup | `picked_up` | 自提核销成功 |
| 任一执行态 | partial | `partially_fulfilled` | `0 < qty_fulfilled < qty_requested` |
| 任一执行态 | complete | `fulfilled` | `qty_fulfilled + qty_cancelled = qty_requested` |
| 任一非终态 | cancel | `cancelled` | 仅未发运部分可取消；已发运走退货 |
| `pending` / `allocated` | reject | `rejected` | 寻源拒绝或节点拒单；记录 `reject_reason` |
| 终态 | 任意修改 | — | 禁止，只能新建版本行 |

**E. 承诺、拆分与交付**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `promised_ship_date` | date | 否 | SP3 输出的最早发货日 |
| `promised_delivery_date` | date | 否 | SP3 输出的最早收货日 |
| `split_reason` | string(32) | 否 | `insufficient_inventory` / `multi_location` / `partial_promise` / `customer_request` / `channel_rule` |
| `shipment_id` | integer | 否 | **仅“最近一次发运”展示缓存**（指向交付单）；多批发运的数量真源是 `delivery_line.fulfillment_line_id`，禁止据此反算已发量 |
| `packing_unit_id` | integer | 否 | 包裹/装箱单元（FK） |

**F. 关联事实（不在本表存字段）**

| 关联 | 方式 | 说明 |
|---|---|---|
| 预留 | **复用已有** `demand_object_type='fulfillment_line'` + `demand_object_id` + `demand_line_id`（枚举值新增，非新增列） | 1:N，不在履约行存 `reservation_id` |
| 挂起 | **复用 `holds`**（v29 撤销独立 hold 表） | `hold_code`、来源、原因、作用域、释放人/时间；只拦动作，不改履约行状态 |
| 履约事件 | `task_events` / 审计日志 | 状态迁移、数量变更、拆分、释放 hold |
| 退货引用 | 退货行引用 `fulfillment_line_id` | 支持按履约行计算可退数量 |

**G. 索引与唯一约束**

- 唯一：`(fulfillment_order_id, fulfillment_line_no)`
- 普通索引：`order_line_id`、`status`、`location_id`、`shipment_id`、`parent_line_id`

**H. 头状态派生规则（不单独写头状态）**

- 全部履约行 `cancelled` → 头 `cancelled`
- 全部履约行 `fulfilled` → 头 `completed`
- 存在 `rejected` 且无其他活跃行 → 头 `exception`（待重派或转欠量）
- 任一履约行 `partially_fulfilled` → 头 `in_progress`（部分履约）
- 其余有执行中行 → 头 `in_progress`；无执行中行 → 头 `planned`

> 以上契约同时兼容 §2.6 的两家差异：发运确认与账务过账分开记时间戳（Dynamics 两级），订单头状态由履约行派生（Oracle 取最远行的口径可映射到同一规则）。

**I. 三层基数与交付行反向引用（v464 落地，仅适用于销售实物履约；按 §2.7.9.1 方案 C：仅对“已生成履约行”的计划行生效，`delivery_line.schedule_id` 恒必填，`fulfillment_line_id` 可空）**

```
sales_order_line        1 ── N  sales_order_schedule (delivery)     承诺
sales_order_schedule    1 ── N  fulfillment_order_line              执行
fulfillment_order       1 ── N  fulfillment_order_line
fulfillment_order_line  1 ── N  delivery_line                       物理
delivery                1 ── N  delivery_line
```

数量守恒：

```
订单行 qty           = Σ 计划行 promised_qty
计划行 promised_qty  ≥ Σ 履约行 qty_requested        （差额 = 未分配 / 欠量）
履约行 qty_shipped   = Σ 交付行 shipped_qty          （按 fulfillment_line_id 聚合）
```

落地约束：

- `delivery_line` 新增 `fulfillment_line_id`（可空，FK → `fulfillment_order_lines.id`）。1 履约行 : N 交付行；部分发运（如 60 + 40）用两条交付行表达。
- `fulfillment_order_line.shipment_id` 只保留“最近一次发运”语义，**禁止作为数量真源**；已发量一律按 `SUM(delivery_line.shipped_qty) WHERE fulfillment_line_id = ?` 聚合。
- `delivery_line.order_line_id` 保留（用于订单维度追溯），不替代 `fulfillment_line_id`。
- 写入矩阵：`promised_*` 只由订单变更写；`qty_allocated / qty_cancelled / qty_backordered` 只由履约行服务写；`delivery_line.shipped_qty` 只由交付过账写。禁止跨层回写。

### 6.3 可用量口径

```text
available = on_hand
          − Σ(未过期 open/partially_fulfilled 的 qty_reserved − qty_fulfilled)
          − safety_stock
          − frozen_qty
```

- `inbound` 默认不计入；需要“可承诺在途”时由调用方显式开启。
- 安全库存与冻结按 `item × location × segment` 配置，不按渠道建表。
- 口径实现收敛到 `stock_availability_service`，所有渠道调用同一函数。
- 口径本身（是否含在途/虚拟/销退、预留扣减范围）由 SP0 配置 `availability_caliber` 决定；服务只读配置，不硬编码，也不允许渠道各写一套。

#### 6.3.1 交易可用量 vs 计划可用量（SP4 / SP10）

| 维度 | 交易可用量（SP4） | 计划可用量（SP10 / SCP） |
|---|---|---|
| 回答的问题 | 现在这一单能不能承诺 | 未来某周/某仓能供多少 |
| 数据 | 余额、预留、冻结、安全库存、在途开关 | 预测、在途、计划订单、产能、多级 BOM |
| 时效 | 实时 | 批次（小时/天） |
| 时间形态 | 当前时点 | 时间桶 |
| 权威性 | 订单承诺唯一依据 | 计划建议，不直接承诺 |
| 写入 | 写预留 | 写计划版本，不回写余额 |

- **边界**：SCP 不得改写库存余额；ATP 不得内嵌预测逻辑；计划可用量只能作为 ATP 的可选输入（开关 + 版本 + 置信度）。
- **现有基础**：`inventory_reservation_service` 已有 `available_on_hand()` / `atp()` / `expire_reservations()`；SP4 是补齐口径，不是从零新建。
- **SP10 触发条件（任意 2 条）**：采购提前期 > 补货周期；多仓 DRP；S&OP/产能约束；CTP/多级 BOM 承诺；预测准确率纳入考核。
- **接口约定**：交易侧返回 `available_now + available_future[]`；计划侧发布 `planned_supply(item, location, bucket, qty, confidence, version)`。

### 6.4 预留生命周期

- 硬分配：钉 `location/batch`；软分配：只占数量。
- 必须带 `valid_to`（TTL），到期自动释放并写审计。
- 状态：`open → partially_fulfilled → fulfilled`；异常分支 `expired` / `cancelled`。
- 发运过账时核销预留，禁止重复扣减。

### 6.5 寻源决策（新增服务）

输入：履约行、候选地点、实时可用量、运输成本/时效、渠道优先级。
规则优先级：
1. 单点满足整单优先；
2. 可用量充足优先；
3. 距离/时效最优；
4. 成本最优；
5. 拆单仅在收益大于新增运费与体验损失时发生。

输出：履约行 → 地点/数量分配，写预留，不直接写库存余额。

### 6.6 退货与换货（RMA，复用销售订单）

> **v30 归一**：退货/换货**不建独立单据对象**，复用 `sales_orders` + `sales_order_lines`。单据性质走已有 `document_type_id` → `type_definitions.document_category`（已有 `return`，新增 `exchange`）；行用 `reference_line_id` 回指原行（已存在）、`return_reason` 记原因（已存在）。旧模型 `return_orders` / `return_order_lines` / `return_line_dispositions` 撤销。
> 依据 §2.6.5、§2.7.17.4/.5，以及代码 `meta/services/sales_order_return_actions.py`（`create_sales_return_handler` / `build_return_line_data`）。

#### 6.6.0 对象映射（v30）

| 概念 | 落点 | 状态 |
|---|---|---|
| 退货单头 | `sales_orders`（`document_category='return'`） | 已实现（`sales_order.create_return`） |
| 换货替换单 | `sales_orders`（`document_category='exchange'`） | 待建（枚举值 + 可空列，§2.7.16.3） |
| 退货/换货行 | `sales_order_lines` | 已实现（`reference_line_id` / `return_reason`） |
| 申请数量 | `sales_order_lines.qty` | 已实现 |
| 批准数量 | `sales_order_lines.qty_authorized` | 待建（v464，可空） |
| 承诺/计划 | `sales_order_schedules(schedule_kind='delivery')`（退货方向） | 已实现 |
| 收货事实 | `deliveries(doc_type='sales_return')` + `delivery_lines.arrived_qty` | 已实现 |
| 处置事实 | `inventory_transactions`（`sales_order_line_id` 回指退货行） | 已实现 |
| 退款事实 | L1 贷项（`customer_invoice`，`document_category=credit_memo`） | 已实现 |
| RMA 号 | 复用 `sales_orders.order_no`（前缀 `RT-`） | 不新增 `return_no` |

#### 6.6.1 两条状态轴（派生，不落库）

| 轴 | 字段 | 值域 | 说明 |
|---|---|---|---|
| 逆向物流 | `reverse_status` | `draft` → `authorized` → `in_transit` → `received` → `inspected` → `disposed` → `closed`；旁路 `cancelled` / `rejected` | 行级推进，头级派生 |
| 财务退款 | `refund_status` | `none` / `pending` / `partial` / `refunded` / `rejected` | 由 L1 贷项/退款事实驱动（契约见 §6.6.9），不由收货状态推导 |

- 两轴都**派生**：`reverse_status` 由退货计划行 → 退货交付 → `arrived_qty` → 处置流水聚合；`refund_status` 由贷项/退款事实聚合。头状态只派生，不落 `sales_orders` 列（与 §2.9.2 一致）。
- 头 `reverse_status` = 活跃行的最慢进度；全部 `closed` → `closed`；存在 `rejected` 且无活跃行 → `exception`。
- `refund_mode=credit_only`（存 `sales_orders.refund_mode`，可空）允许 `authorized → closed`，不经过 `received / inspected / disposed`。
- 行 `rejected`（检验/审核不通过）≠ `cancelled`（主动撤销）：前者保留原因与证据，后者只释放占用；两者都用行 `status` 表达。

#### 6.6.2 退货单头字段 → `sales_orders` 映射

| 概念字段 | 落点 | 说明 |
|---|---|---|
| RMA 号 | `sales_orders.order_no` | `RT-<yyyyMM>-<seq>`，生成后不可改 |
| 单据性质 | `document_type_id` → `document_category` | `return`（已有）/ `exchange`（新增枚举值） |
| 来源渠道 | `channel` | `b2b` / `retail` / `ecommerce`（新增列，v464） |
| 原销售订单 | `source_order_id`（新增可空列） | 空 = 无单退货 |
| 退货形态 | `refund_mode`（新增可空列） | `physical`（收货后退款）/ `credit_only`（仅退款不收货） |
| 逆向状态 | 派生，不落列 | 见 §6.6.1 |
| 退款状态 | 派生，不落列 | 由贷项驱动 |
| 贷项引用 | 不落列 | L1 贷项经 `reference_line_id` + 行金额反查 |
| 换货时点 | `exchange_mode`（新增可空列） | `advance`（先发后收）/ `after_receipt`（先收后发） |

#### 6.6.3 退货行（复用 `sales_order_lines`，不建 `return_order_lines`）

**已存在、直接复用**：`order_id`（指向退货销售订单）、`line_no`、`qty`（此处语义 = 申请退货量 `qty_requested`）、`item_id` / `uom_id`、`reference_line_id`（回指原销售行，`sales_order_line.yaml` 已有）、`return_reason`（已有）、`plant_location_id`（退货收货点，`sales_order_return_actions._resolve_plant_location` 已在用）、`parent_line_id`（拆行血缘，已有）。

**v464 增补（可空，仅退货/换货行使用）**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `qty_authorized` | decimal(18,4) 可空 | 批准数量，≤ 可退量；**批准即占用** |
| `credit_action` | string(16) 可空 | `credit` / `no_credit`；与头 `refund_mode` 共同决定是否开贷项 |
| `inventory_disposition` | string(32) 可空 | 处置**计划**默认值：`restock` / `scrap` / `repair` / `return_to_vendor` / `return_to_customer`；实际执行不落本列（§6.6.5） |
| `replacement_action` | string(16) 可空 | `none` / `replace` |

**派生、不落列**：

| 语义 | 派生方式 |
|---|---|
| `qty_in_transit` / `qty_received` | 退货交付单 `delivery_lines`（`doc_type=sales_return`，按 `order_line_id` 关联）聚合 |
| `qty_accepted` / `qty_rejected` | 同上：`arrived_qty` 为实收，`rejected_qty` 为检验拒收 |
| `returnable_until` | `delivered_at + return_window_days`（SP0 `return_eligibility_rules`），由只读视图计算 |
| 行金额（原 `credit_amount`） | `gross_amount` / `net_amount` 授权时负号快照（单价 + 调整 + 税），由金额服务计算 |
| 行两轴状态 | 由退货头 + 交付/贷项派生（§6.6.1） |
| 拆行血缘 | `parent_line_id` + `line_no`，不新增 `superseded_by_line_id` |

> 约束：`qty_authorized` 授权后只读（`field_policies` 终态策略）；`reference_line_id` 在退货行必填、标准行必须为空（服务层校验）。

#### 6.6.4 可退量与占用

```text
qty_returnable(order_line) =
    qty_shipped(order_line)                 -- SP2 前: sales_order_schedules.delivered_qty
                                            --   （v160 迁移新增，ship confirm 唯一写者；YAML 未声明，属存量 schema drift）
                                            -- SP2 后: fulfillment_order_lines.qty_shipped（物化缓存）
  − Σ qty_authorized(退货行 = sales_order_lines，status <> 'cancelled')
    -- 行状态枚举只有 open / closed / cancelled（sales_order_line.yaml L1157）
    -- “全拒/超期关闭”的释放 = 服务层把 qty_authorized 清零并留调整痕迹，行置 closed
```

- 占用发生在**创建/批准退货行**，不是收货后；否则并发退货会超退（Oracle 口径）。
- 校验 `qty_authorized ≤ qty_returnable`，违反直接拒绝，不做“自动截断”。
- 取消退货行、超期关闭、检验全拒，均释放占用。
- 已开票未发货的取消项：`refund_mode=credit_only`，走 `authorized → closed`，不进入收货。
- `qty_returnable` 是派生值，不落库；售后页面用只读视图计算。
- 资格校验 = `returnable_until` 未过期 + 原行已发货/已履约 + 非最终销售/非不可退拆件；规则集由 SP0 `return_eligibility_rules` 配置，窗口从 `delivered_at` 起算（Shopify 口径）。

**数量不变式**
1. `qty_received ≤ qty_authorized`（超出必须先追加授权）。
2. `qty_accepted + qty_rejected = qty_received`。
3. 处置流水数量合计 ≤ `qty_accepted`（§6.6.5）。
4. 行 `status=closed` 后数量只读。

#### 6.6.5 处置模型：三个正交字段

不建 `disposition` 组合枚举（Dynamics 六码会与退货类型、退款方式相乘）。字段语义见 §6.6.3，组合映射如下：

| 业务形态 | `credit_action` | `inventory_disposition` | `replacement_action` | 对应 Dynamics |
|---|---|---|---|---|
| 仅退款不收货 | credit | none | none | Credit only |
| 退款并回库 | credit | restock | none | Credit |
| 换货并回库 | credit | restock | replace | Replace and credit |
| 换货并报废 | credit | scrap | replace | Replace and scrap |
| 原样退回客户 | no_credit | return_to_customer | none | Return to customer |
| 退款并报废 | credit | scrap | none | Scrap |

- `inventory_disposition=none` 只允许 `credit_only` 或尚未收货；实物退货在收货后必须落具体去向。
- `replacement_action=replace` 必须带 `exchange_mode`（`advance` / `after_receipt`）并生成替换单（`document_category=exchange`）。
- 新增业务形态只允许新增字段值组合，禁止扩组合枚举。

**实际处置不建子表**：每次过账写一条 `inventory_transactions`（`transaction_type` = 回库/报废/维修/退供应商/退客户，`sales_order_line_id` 回指退货行，`qty` = 本次数量），同一退货行可多条、可分批。

- 不变式：同一退货行处置流水 `qty` 合计 ≤ `qty_accepted`，且按处置类型分组后仍成立。
- 每次过账必须经库存过账服务生成流水；已过账流水只读，更正靠反向过账 + 新增流水，不 UPDATE 原行。
- 行上 `inventory_disposition` 只作计划/默认值；“部分回库 + 部分报废 + 部分返修”由多条流水表达，汇总视图按 `transaction_type` 聚合。

#### 6.6.6 收货、检验与部分到货

1. 收货只写 `delivery_lines.arrived_qty`，不改库存；库存动作在处置过账时发生。
2. 实收 < 授权：**不拆销售行**，保留行 `qty_authorized` 不变；未到量继续等待、取消或到期关闭（可再开一张退货交付单）。拆行是交付行粒度，不是销售行粒度。
3. 需检验（SP0 `return_inspection_rules` 判定）时，收货入隔离库位（`delivery_lines.location_id`），`inventory_disposition` 暂空，检验完成才过账；隔离期间禁止改处置。
4. 处置过账按行执行：`restock` 入可用库存、`scrap` 入报废、`repair` 入维修仓、`return_to_vendor` 触发供应商退货、`return_to_customer` 净零。
5. 未齐数量不允许“先关闭再补退”，只能保留行或新开退货单。

#### 6.6.7 换货与贷项

- 换货 = 一张退货单（`document_category=return`，行 `replacement_action=replace`）+ 一张替换单（`document_category=exchange`）。替换单头 `replacement_of_order_id` 指回退货单；退货单头 `exchange_mode`（`advance` 先发后收 / `after_receipt` 先收后发）决定发货时点，二者互斥。
- 已按 `advance` 发出后，不得再改 `after_receipt`；切换需取消退货行重建。
- 退款不建独立单据：`refund_status` 只是派生进度，金额由退货行负号金额汇总；贷项由 L1 生成，经 `reference_line_id` + 行金额反查（不再需要 `credit_note_id` 指针列）。
- 退货金额 = 退货单价快照 + 行级调整（促销折让/退货手续费/运费退补）+ 税快照（Salesforce `ReturnOrderItemAdjustment` 口径）；`gross_amount` / `net_amount` 在授权时冻结。运费/手续费另开 `freight` 行，不新增 `charge_amount` 列。
- 补偿方式与退款路由分离：即时补偿、优惠券、原路退回互不冲突；`refund_route`（原卡/余额/线下）归支付域与 L1，SP5 只发退款请求，不持有路由规则。
- 部分退款按行计算；`refund_status=partial` 必须能追溯到具体行。

#### 6.6.8 与交付、库存的接线

- 退货物流复用 `deliveries(doc_type='sales_return')`，交付行经 `order_line_id` / `schedule_id` 挂退货单行（字段已存在）；不新建退货库存表。
- 库存回补/报废统一走库存过账服务（唯一写入口），退货服务不得直接写余额。
- 退货占用**不写** `inventory_reservations`：它占用的是“可退量”，不是可售库存，避免污染可用量口径。
- 跨渠道退货（BORIS/BISRO）：入库地点取 `deliveries.return_to`，可为任一可收退货的门店/仓，不要求等于原发运地点；门店判定 = `location_type='warehouse' + warehouse_role='store'`（§2.7.17.5）；库存回补记到实际落地地点。
- 无单退货用渠道售后单号做幂等：外部单号落 `sales_orders.source_order_no`（与订单同列、由 `order_source` 区分来源），唯一键 `tenant + order_source + source_order_no`（v464 新增列）。

#### 6.6.9 退款进度 × L1 支付域契约（SP5 前置）

**边界**：OMS 持有“该退多少、退哪几行”；L1（支付/财务域）持有“贷项是否过账、退款是否成功、走哪条支付路由”。OMS 不建退款流水、不存支付凭证、不落 `refund_status` 列——该字段为**读时派生**（60s 只读缓存），避免第二事实源。

**外部事实（L1 侧，唯一 SoR）**

| 事实 | 必需字段 | 说明 |
|---|---|---|
| 贷项 `credit_note` | id、状态（draft/posted/void）、金额、币种、过账时间 | 仅 `posted` 计入退款金额事实 |
| 贷项行 | `source_document_type='sales_order_line'` + `source_document_id`、金额 | 反查退货行的**契约键**；OMS 不新增 `credit_note_id` 指针列 |
| 退款执行 `refund_execution` | id、贷项行 id、金额、状态（requested/processing/succeeded/failed）、`external_ref`、`error_code`、更新时间 | 成功/失败的唯一事实；重试由 L1 幂等负责 |

**接口与事件（形态二选一，SP5 与 L1 对齐后锁定）**

| 方向 | 名称 | 载荷 | 幂等键 |
|---|---|---|---|
| OMS → L1 | 退款请求 | `return_order_id`、`return_line_id`、金额、币种、`refund_seq`、授权额度依据 | `tenant + return_order_id + return_line_id + refund_seq` |
| L1 → OMS | `credit.posted` / `refund.succeeded` / `refund.failed` | 贷项 id、贷项行 id、金额、`external_ref`、`error_code` | `external_ref + event_type`（重复投递忽略） |

- 同步 API 兜底：事件缺失时按 `return_order_id` 主动查询 L1；T+1 未回调必须查询，T+3 仍失败进异常队列。
- 请求额度上限 = 行 `qty_authorized × 授权时单价快照`，超出直接拒绝；`replacement_action=replace` 的行 `credit_action=none`，不产生退款请求。
- 支付路由（原卡/余额/线下）与补偿形式（即时/优惠券）由支付域决定，OMS 不回传、不存储。

**`refund_status` 派生映射（行级优先，头级聚合）**

| 条件（按行） | 行 `refund_status` |
|---|---|
| 无贷项 | `none` |
| 仅有 draft 贷项，或 posted 后执行中 | `pending` |
| Σ 成功金额 < Σ posted 贷项金额（容差 0.01） | `partial` |
| Σ 成功金额 = Σ posted 贷项金额 | `refunded` |
| 整笔失败且 L1 标记不可重试 | `rejected` |

- 头级聚合：全部 `none` → `none`；全部 `refunded` → `refunded`；全 `rejected` → `rejected`；有 `partial` → `partial`；其余未完成 → `pending`。
- 轴间隔离：`refund_status` 变化**不得**修改 `reverse_status`，不得触发库存回补/报废（两者正交，§6.6.1）。

**对账与验收（SP5 Gate）**

1. 每日三方对账：退货行应退（行金额汇总）= L1 posted 贷项金额 = L1 成功退款金额（±0.01/币种），差异进异常队列并告警。
2. 端到端用例：全额退款、部分退款、失败后重试成功、`credit_only` 不收货直退，各 1 条。
3. 守卫：OMS 禁止写支付状态/退款金额列；L1 禁止回写退货行金额；两域只经 `source_document_id` 关联。
4. 数据留存：OMS 不建退款事件账本；如需审计摘要，落 `annotations`（只读），不建第二账。

### 6.7 自提（BOPIS）

- `fulfillment_type=pickup`，`site_id` 指向门店；门店库存就是 `inventory_balances` 的一个 location，不建门店库存表。
- 履约行已提量复用 `fulfillment_order_lines.qty_fulfilled`（**不新增 `qty_picked_up` 列**；`fulfillment_type=pickup` 时只由提货核销事件写，与签收路径按履约方式互斥）；**禁止只做头级一次性核销**（Dynamics POS 整单折叠口径不采用，见 §2.6.4）。
- 提货扩展表 `fulfillment_pickups`（1:1 履约单）：`pickup_code`（一次性核销码）、`pickup_contact_name` / `pickup_contact_phone`、`pickup_mode`（`in_store` / `curbside` / `locker`）、`pickup_location_id`（提货点，空=门店主地址）、`authorized_pickup_name` / `authorized_pickup_phone`（代提授权）、`ready_at`、`pickup_expires_at`、`picked_up_at`（首次核销时间，只读投影）、`pickup_operator_id`（v34 补 3 组字段，§2.7.19）；核销明细 `fulfillment_pickup_lines`（N 行，按行按次，v39 D3）。
- 部分提货按行核销：每次核销插入 `fulfillment_pickup_lines` 明细行，行级 `qty_fulfilled = Σ qty_picked`；已提行 `fulfilled`，未提行保持 `packed`；全部行核销后头才 `completed`。部分提货不得把未提行数量置 0。
- 超时未提（v35 对齐 Fluent 老化回收）：`pickup_expires_at` 到期 → 进入宽限期 `pickup_grace_days`（SP0 配置）→ 宽限结束仍未核销，取消未提行 → **已拣货入提货暂存的先反向入库回可售（`sellable`），未拣货的直接释放预留** → 再触发退款/原路退回（L1 异步，§6.6.4）。回库先于退款，保证库存可再售；不允许无限期占用库存。
- **备货优先级**：波次/备货按 `pickup_expires_at` **升序**组织（临期优先），同到期按承诺时间排序；不得按下单时间 FIFO，避免临期单压在队尾（v35，对齐 Fluent 到期升序 wave）。
- 核销只写履约行与提货记录；库存余额减少由库存过账完成（消耗预留并出库），不在履约行直接改余额。
- 门店发货（ship-from-store）复用同一履约行，仅 `fulfillment_type=ship_from_store`，不建第二套门店单据。

### 6.8 价格快照

- 下单时把价格、折扣、促销来源写入 `sales_order_lines` 或 `price_snapshot`。
- B2B 合同价、零售门店价、B2C 促销价走不同定价策略，但落同一价格明细结构。

### 6.9 开票计划（billing plan）从计划行拆出

**现状**：`sales_order_schedules(schedule_kind='billing')` 实际是**开票计划**，不是发票。把计划层与单据层混在同一对象，是项目已承认的语义债（见 `spec-sales-order-billing-object-model-2026-11-07.md`）。本轮拆出。

**新对象 `sales_order_billing_plan`（挂订单行）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 迁移时**保留原 `sales_order_schedules.id`** |
| `order_line_id` | integer | 是 | FK → `sales_order_lines.id`（父级是行，不是订单） |
| `plan_no` | integer | 是 | 行内期次号，`(order_line_id, plan_no)` 唯一 |
| `milestone_code` | string(64) | 否 | 里程碑口径的节点编码 |
| `billing_basis` | string(32) | 是 | `percent` / `fixed_amount`，决定金额来源 |
| `billing_percent` | number(18,4) | 否 | 与 `billing_fixed_amount` 互斥 |
| `billing_fixed_amount` | number | 否 | 固定金额期次 |
| `billing_amount` | number | 否 | 派生：`percent × 行净额` 或固定额；落库仅供查询 |
| `due_date` | date | 是 | 计划开票日 |
| `billing_status` | string(16) | 是 | `planned / billed / cancelled` |
| `billed_amount` | number | 是 | 已开票金额，由发票过账回写 |

开票来源仍由订单行 `billing_relevance` 二选一：`delivery → shipment_line_id`（`shipments` 是 `deliveries` 的只读兼容视图，`shipment_line_id` 即 `delivery_lines.id`，不构成第二真源）、`plan → sales_order_billing_plan.id`。`customer_invoice_schedules` 是发票过账后的应收分期，**保持不动**。

**为什么不挂计划行 / 履约行**

| 维度 | 计划行 | 履约行 | 订单行（选定） |
|---|---|---|---|
| 口径 | 按数量分摊 | 按执行数量分摊 | 按**行净额比例**，与 R-INV 系列一致 |
| 生命周期 | 随变更反复调整 | 随执行不断拆并 | 确认时一次性生成，基本不变 |
| 权限 | 供应链 / 仓储 | 供应链 / 仓储 | 金额字段，财务管控 |

挂计划行会导致“改交期误触发开票重算”；挂履约行会导致“拆行时金额被重复分摊”。

**迁移（v465，保留 id）**

1. 建表 `sales_order_billing_plan`。
2. 把 `sales_order_schedules WHERE schedule_kind='billing'` 全量复制，`id` 原值带入，`line_id → order_line_id`。
3. `customer_invoice_line.schedule_id` **不改值**，通过同 id 穿透到新表；`lookup_mixin._load_source_schedule` 改为先查新表。
4. `sales_order_schedules` 收缩为 `delivery / service` 两种 kind；billing 专属字段在 SP2 后删除（service 本轮暂留）。
5. 迁移脚本必须幂等：按 id upsert，重复执行不产生重复行。

**服务改造点**

| 文件 | 改动 |
|---|---|
| `billing_plan_service.py` | `_load_billing_schedules` → `_load_billing_plans`，读写新表 |
| `customer_invoice/lookup_mixin.py` | `_load_source_schedule` / `_require_billing_schedule` 切新表，校验改为“计划行存在” |
| `guard_mixin.py` / `line_build_mixin.py` | R-SCH-11..15 迁到开票计划表 |
| `sales_order_fulfillment_service.py` | 确认删除对 `schedule_kind='billing'` 的隐式依赖 |
### 6.10 采购履约（复用 delivery，不建收货表）

**结论：`receipt` 是 `deliveries` 的采购视图面，`receipt_line` 是 `delivery_lines` 的视图面；物理事实仍只有一套。**

| 层 | 采购对象 | 说明 |
|---|---|---|
| 承诺 | `purchase_order_schedule`（`schedule_kind=delivery/service`） | `promised_qty`；`received_qty`/`rejected_qty` 为收货过账回写缓存 |
| 执行 | `receipt_line`（视图，写锚 `purchase_receipt_delivery_line`） | 承担收货执行行：收货量、拒收量、拒收处置、上架库位 |
| 物理 | `deliveries` + `delivery_lines`（doc_type=purchase_delivery / purchase_return） | 采购交付与退货共用；`receipt` 头是 `FROM deliveries` 的过滤视图，同时覆盖 `sales_return` 与 `internal_transfer(arrival)` |
| 质检 | `inspection` / `inspection_line` | `source_doc_type=receiving` |

**挂载链已存在**：`delivery_lines.schedule_id` 直接指向 `purchase_order_schedules`，`receipt_line` 视图暴露该列。因此不需要 `purchase_schedule_line_id`，也不需要第二个收货对象。

**与销售侧的对称关系**

| 域 | 承诺行 | 执行单元 | 物理事实 | 挂载列 |
|---|---|---|---|---|
| 销售实物 | `sales_order_schedule(delivery)` | `fulfillment_order_line` | `delivery_line` | `fulfillment_line_id`（v464 新增） |
| 采购实物 | `purchase_order_schedule(delivery)` | `receipt_line`（视图） | `delivery_line` | `schedule_id`（已有） |

**采购侧不需要 `fulfillment_order_line` 的理由**：拆行、分配、拣货、打包发生在供应商侧；我方只有收货、质检、入库、拒收。`receipt_line` 已覆盖这些执行事实。若未来做 VMI、供应商协同、多仓分收的“预先分配”，再单独评估采购执行行，不在本轮范围。

**提货与在途（现状：有零件，无完整链路）**

| 能力 | 现状 | 结论 |
|---|---|---|
| 提货方式 | `purchase_order.incoterm_code` + `deliveries.dispatch_source`（self/counterparty） | `dispatch_source` 仅建列、无业务写入；无 pickup / 送货 / 三方物流枚举 |
| 在途状态 | 采购交付默认流程 `arrived → posted`，**无 `shipped` 段**；`asn_required` 因无 shipped 被置 0 | 无法区分“已发未到”与“未发” |
| 在途库存 | `transit_mode`（none/memo/inventory）仅调拨与销售写入 | 采购无写入者，采购在途库存不成立 |
| 在途量 | 只能派生：计划量 − 净收量 | `purchase_order_schedule.received_qty` 为收货回写缓存 |
| ASN | 仅 `deliveries.asn_no` 单号，`supplier_delivery_no → asn_no` 映射 | 无独立 ASN 对象，无法承载分批发货明细 |
| 运输事实 | `transport_handovers`（车牌/司机/承运商/封条/起止时间） | `doc_ref_type=shipment/delivery/transfer_order`，采购销售共用，这是唯一权威 |
| 物权转移 | `title_transfer_point`：pickup / departure / arrival / acceptance | 仅内部购销 ISO 消费（按发货量或收货量开票）；外部采购不消费，收货固定写 `arrival` |

**与销售自提的差异**：销售自提走 `fulfillment_order.fulfillment_type=pickup` → `packed → picked_up`，不建 delivery、不写 `qty_shipped`；采购没有 pickup 履约字段，收货统一落 `purchase_delivery / inbound / arrival`。两者共用 `deliveries` 表与状态机，但入口与语义不同。

**缺口（本轮只记录，不实现）**

1. 采购在途不可见：无 `shipped` 段、`transit_mode` 无写入，无法做在途库存与在途金额。
2. 提货方式未建模：EXW / FCA 自提与供应商送货无字段可落，`dispatch_source` 有列无写入。
3. ASN 只有单号，无供应商发货通知单据，分批发货明细无处承载。
4. 物权转移不服务外部采购：`incoterm_code` 与 `title_transfer_point` 未联动，在途归属无法按贸易条款判定。

**若要补，最小方案（后续 SP）**：采购交付启用 `shipped` 里程碑并允许 `transit_mode=inventory|memo`；`purchase_order` 增 `pickup_method`（supplier_delivery / self_pickup / third_party）或复用 `dispatch_source` 并补写入；建立 incoterm → `title_transfer_point` 映射；ASN 视供应商协同需求再评估是否升级为单据。

**采购退货**：`purchase_order(document_category=return)` + `purchase_return` 交付（`direction=outbound`），复用同一 `receipt` 视图；不建独立退货单。完整链路、拒收衔接与数量回冲口径见 **§6.12.2**。

**风险记录**：`delivery_ledger.yaml` 的 `doc_type` 枚举缺 `purchase_return`，与 `delivery.yaml` 不一致，需单独修正。

### 6.11 服务履约（销售侧 / 采购侧）

**结论：服务履约的执行锚点是 `work_order` 或验收匹配，不是 `fulfillment_order_line`。**

**销售服务链**

```
sales_order_line(service_duration)
  → sales_order_schedule(schedule_kind=service, promised_qty, service_visit_no)
  → work_order(order_type=service/repair/install/maintenance)
  → task(service_visit / acceptance)
  → equipment_installation / commission_result
```

- 工单与生产工单同表 `work_orders`；`_create_service` 要求 `schedule_id`，并生成 SLA。
- 服务不参与履约行的数量派生：开票量 = `promised_qty × 单价`；服务确认不写 `qty_confirmed`。
- **缺口 1**：`work_order.dispatch` 调用链存在于 `fulfillment_action_registrations.py`，但 `meta/api` 与 `src` 无调用点，目前仅测试/E2E 触发——服务订单确认后不会自动开工单。
- **缺口 2**：`acceptance` 任务当前只支持 `equipment_installation`；`doc_ref=delivery` 会报 `TASK_ACCEPTANCE_TARGET_UNSUPPORTED`。
- 里程碑没有独立对象，= `sales_order_schedule(schedule_kind='billing') + milestone_code`；`billing_plan_service` 对 `milestone` 不自动生成开票计划，需人工维护。

**采购服务链**

```
purchase_order_line(line_type=service, service_start/end)
  → purchase_order_schedule(schedule_kind=service)
  → 收货（非库存处理，receipt_line）
  → 3-way / 2-way match
  → 费用化（expense_account_code）
```

- 服务采购**不走 `work_order`**；委外（subcontract）是生产工序委外，挂 `work_order_operations`，与销售服务工单隔离。
- **缺口 3**：`service_acceptance_required` 只是布尔开关，验收结论无对象可落；后续需扩展 `acceptance` 的 `doc_ref` 支持 `purchase_order_line`，或新建服务验收对象。

**五域全景**

| 域 | 承诺行 | 执行单元 | 事实落点 | 现状 |
|---|---|---|---|---|
| 销售实物 | `sales_order_schedule(delivery)` | `fulfillment_order_line` | `delivery_line` | v464 建设中 |
| 销售服务 | `sales_order_schedule(service)` | `work_order(service)` | `task(service_visit/acceptance)` + `equipment_installation` | 链路已有，缺 API 接线 |
| 采购实物 | `purchase_order_schedule(delivery)` | `receipt_line`（视图） | `delivery_line(purchase_delivery)` + `inspection` | 已通 |
| 采购服务 | `purchase_order_schedule(service)` | 验收匹配（待建） | 3-way / 2-way match + 费用化 | 缺验收落点 |
| 生产/委外 | 销售计划行或独立需求 | `work_order(production)` | 报工 / 入库 | 已有 |

共同抽象只有一层：**承诺行 → 执行单元 → 事实**。执行单元分域落地，不建万能执行表。

### 6.12 逆向与拒收异常闭环（销售退货 / 采购退货 / 三类拒收）

**结论：逆向只有两个事实入口——销售退货单（§6.6）与采购退货交付（复用 `receipt` 视图）；拒收是逆向的触发点，不是独立单据；短拣 / 拒单 / 超时 / 超收 / 短收只走状态 + 原因码 + 异常队列，不建单。**

#### 6.12.1 逆向全景

| 逆向类型 | 触发 | 单据 / 事实 | 执行载体 | 库存影响 | 金额影响 | 现状 |
|---|---|---|---|---|---|---|
| 销售退货 | 客户申请 / 签收拒收 | `sales_orders(document_category=return)` + 退货行 `sales_order_lines`（`reference_line_id`，§6.6） | `deliveries(doc_type=sales_return, source_doc_type=sales_return)`，经 `receipt` 视图收货 | 检验后按处置：restock 回可用 / scrap / repair / return_to_vendor / return_to_customer | 退货行 `gross_amount` / `net_amount` 负号快照；贷项由 L1 生成 | §6.6 已覆盖 |
| 采购退货 | 来货拒收 / 入库后不合格 / 质量退货 | `purchase_order(document_category=return)` | `deliveries(doc_type=purchase_return, direction=outbound)`；`delivery_lines.schedule_id` 回指原采购计划行 | 出库扣减（在库 / 隔离 / 待退区） | 应付 debit note 冲减（归应付域） | 本轮只记录，见 6.12.2 |
| 换货 | 销售退货处置 `replace` | `sales_orders(document_category=exchange, replacement_of_order_id)` | 正常销售履约 | 替换发出；退回按退货处置 | 退货贷项 + 新单应收 | §6.6.7 已覆盖 |
| 红冲 | 错单 / 重复收货 / 重复退货 | 红字单据（`document_category=red`，`reversal_of_id`） | 红字收货 / 红字退货交付 | 反向过账 | 贷项反向 | 复用既有红冲机制 |

#### 6.12.2 采购退货链路（补齐 §6.10 的一句话）

1. **单据形态**：不建独立采购退货单。头 = `purchase_orders(document_category=return)`；执行 = `deliveries(doc_type=purchase_return, direction=outbound)`；沿用 `receipt` 视图展示与过账（写锚 `purchase_receipt_delivery`）。
2. **行挂载**：`delivery_lines.schedule_id` 指向原采购计划行（而非退货 PO 行），保证“退的是哪次承诺”可追溯；计划行**不新增** `returned_qty` 缓存，退货量按 `delivery_lines` 聚合派生。
3. **触发衔接**：收货拒收 `rejection_disposition='return_to_supplier'` 时**必须生成采购退货出库**（否则货权 / 库存悬空）；`scrap` / `rework` / `concession` 不生成退货。
4. **数量口径**：退货出库**不回冲** `received_qty` / `rejected_qty`（货确实到过）；只有红字收货才回冲。净收 = `received_qty − rejected_qty`，与 R-RC-5 一致。
5. **金额口径**：退货不产生应付；冲减由应付侧 debit note / 贷项完成，3-way match 用“已收 − 已退”净额。本 spec 只要求退货数量与贷项引用可追溯。
6. **流水风险**：`delivery_ledger` 的 `doc_type` CASE 目前把 `purchase_return` 归到 `purchase_delivery`，退货在流水里不可区分；修枚举 + CASE 映射列为 SP2 前置项（§6.10 已记录）。

#### 6.12.3 三类拒收对照（同一个词，三个判定点）

| 拒收类型 | 判定点 | 数量落点 | 处置字段 | 库存动作 | 后续单据 |
|---|---|---|---|---|---|
| 供应商来货拒收 | 收货过账 | `receipt_line.qty_rejected`（=`delivery_lines.rejected_qty`）；`qty_received = accepted + rejected` | `rejection_reason_code` + `rejection_disposition` ∈ `return_to_supplier` / `concession` / `scrap` / `rework` | 不入可用；进隔离 / 待退 / 报废区 | `return_to_supplier` → 采购退货出库 |
| 客户签收拒收 | 交付确认 | `delivery_line.rejected_qty`（同一物理列，销售语义为“客户拒收”） | 必须生成退货单，拒收原因写退货行 | 已出库：退回经 `sales_return` 收货；未出库：直接解预留 | 销售退货单（+ 可选换货） |
| 退货检验拒收 | 退货收货检验 | 退货行（`sales_order_lines`）按 `delivery_lines.rejected_qty` 聚合；`qty_accepted + qty_rejected = qty_received` | 处置写 `inventory_transactions`（`sales_order_line_id` 回指退货行）：`scrap` / `repair` / `return_to_customer` / `return_to_vendor` | 检验期在隔离库位，处置过账才动库存 | 不生成新单据；`return_to_vendor` 触发供应商退货 |

规则：
- 三处 `qty_rejected` 同名不同域，**禁止互相回写**；每处只由本域过账事件写（SSOT-03）。
- 客户拒收不允许只改订单 / 交付状态了事：必须落 `delivery_line.rejected_qty` 并生成退货单，否则可退量与库存对不上。
- 退货处置 `return_to_vendor` 落地需要 `deliveries.source_doc_type` 支持退货单来源；当前枚举不含，见 6.12.5 缺口 2。

#### 6.12.4 异常流程矩阵

| 异常 | 触发点 | 落点 | 处置 | 是否建单 |
|---|---|---|---|---|
| 超收 | 收货过账 | 计划行重算 + 容差参数 `receipt_over_tolerance_percent`（R-RC-5） | 容差内接受；超容差拒收或改单 | 否 |
| 短收 | 收货过账 / 到期 | 计划行 `promised_qty − received_qty` | 延期、拆批、短关闭（R-RC-17） | 否 |
| 短拣 | 拣货 | `fulfillment_order_lines.short_reason` + `partially_fulfilled` | 补发、退款、欠量转新履约行 | 否 |
| 拒单 / 拒绝履约 | 寻源 / 节点 | 履约行 `rejected` + `reject_reason` + 头 `exception` | 重派新履约行（不是取消） | 否 |
| 超时 | 承诺 / 发运 / SLA | 异常队列 + 超时预警（SP8） | 升级、改派、补偿 | 否 |
| 红冲 | 错单 / 重复 | 红字单据（`reversal_of_id`） | 反向过账，不 UPDATE 原单 | 是（红字单） |
| 客户拒收 | 交付确认 | `delivery_line.rejected_qty` | 生成退货单 | 是（退货单） |
| 来货拒收 | 收货过账 | `qty_rejected` + disposition | `return_to_supplier` 时生成采购退货 | 是（采购退货） |

原则：**只有“产生逆向物流或金额反转”的异常才建单；其余异常一律状态 + 原因码 + 异常队列**，避免异常单据爆炸。

#### 6.12.5 待补缺口（本轮只记录）

1. 采购退货无供应商退货授权（RMA）单号字段；暂用 `reason_code` + 备注，后续评估 `supplier_return_auth_no`。
2. `return_to_vendor` 处置落地缺少“销售退货 → 供应商退货”的自动建单链（`deliveries.doc_type` 已含 `purchase_return`，但 `source_doc_type` 需新增 `sales_return` 语义），当前只能“先入库，再走独立采购退货”。
3. `delivery_ledger.doc_type` 缺 `purchase_return`（§6.10 已记录），退货在库存流水中被误归为采购入库。
4. 应付 debit note 与采购退货的引用字段归应付域，本 spec 不建。
5. 销售交付确认动作目前只展示签收数量，需补“拒收数量”输入并联动退货单（SP2 前端接线）。
6. `sales_order_schedules.delivered_qty` 由 `v160__shipment_foundation.py` 迁移新增并被 ship confirm 使用，但 `sales_order_schedule.yaml` 与 `generated_schema.sql` 均未声明（存量 schema drift），须在 **v471（历史代号 v464）** 同批补声明（对应 §9.2 T02），否则 lint/迁移对比会漏检。

---

## 7. 复用 / 扩展 / 新建清单

### P0（必须先做）

1. 为**已存在**的 `fulfillment_order_lines` 补 `schedule_line_id` / `allocated_available_qty` 与索引，打通“订单行 → 计划行 → 履约行 → 预留 → 交付行”。
2. 可用量口径补齐安全库存/冻结，统一到 `stock_availability_service`。
3. 预留过期自动释放任务与审计。
4. 横切（贯穿 P0–P2）：单一事实守卫与状态投影接入（§2.9.7 SSOT-01/02）；元数据声明先行（§2.9.8 MD-01/02/05），无 YAML 声明不写服务代码。

### P1（决策与逆向）

4. 新增寻源决策服务（地点/数量分配），与工作流模板选择解耦。
5. 退货复用 `sales_orders`（`document_category=return`）+ `sales_order_lines`（`reference_line_id`），迁移现有退货动作；不新建退货表。
6. 订单增加 `channel` / `order_source` / `source_order_no`；单据性质走 `document_category`，**不新增 `order_type`**。

### P2（体验与对账）

7. 自提核销、门店备货状态。
8. 包裹/物流单号维度。
9. 价格快照与促销主数据。
10. 统一异常队列（短拣、拒单、超时）。

---

## 8. 与现有代码的映射

| 能力 | 现有文件 | 处理方式 |
|---|---|---|
| 销售订单 | `meta/schemas/sales_order.yaml` | 加字段，不改状态机骨架 |
| 履约单 | `meta/schemas/fulfillment_order.yaml` | 保留头；行对象已存在，本轮补列 |
| 计划行 | `meta/schemas/sales_order_schedule.yaml` | 收缩为 `delivery / service`；退回纯承诺层，不承载执行状态 |
| 履约行 | `meta/schemas/fulfillment_order_line.yaml`（**已存在**） | 补 `schedule_line_id` / `allocated_available_qty`（§2.9.8）；`shipment_id` 降级为展示缓存 |
| 开票计划 | 新建 `meta/schemas/sales_order_billing_plan.yaml` | 挂订单行；**v472** 迁移**保留原 id** |
| 履约路由 | `meta/services/fulfillment_routing_service.py` | 保留模板选择；新增寻源服务 |
| 库存余额/流水 | `meta/schemas/inventory_balance.yaml`、`inventory_transaction.yaml` | 不动 |
| 预留 | `meta/schemas/inventory_reservation.yaml`、`inventory_reservation_service.py` | 补过期任务，口径复用 |
| 可用量 | `meta/services/stock_availability_service.py` | 扩展安全库存/冻结 |
| 波次分配 | `meta/services/wave_allocation_service.py` | 不动 |
| 交付/发运 | `meta/schemas/delivery.yaml`、`shipment_service.py` | `delivery.yaml` 的 `order_id` 已可空，不动；`delivery_line.yaml` 增 `fulfillment_line_id`；箱归属列见 `handling_unit*.yaml` |
| 退货 | `sales_order_return_actions.py` | **不改载体**：继续写 `sales_orders` + `sales_order_lines`；**v471** 仅补 `qty_authorized` / `credit_action` / `inventory_disposition` / `replacement_action` 四列，并新增退货生命周期动作（receive / inspect / post_disposition / cancel） |
| 履约状态回卷 | `sales_order_fulfillment_service.py` | SP2 改为按履约行数量聚合；迁移期计划行状态与履约行数量双读比对 |
| 开票服务 | `billing_plan_service.py`、`customer_invoice/lookup_mixin.py` | 切 `sales_order_billing_plan`；来源校验由 `schedule_kind='billing'` 改为计划行存在 |
| 采购履约 | `receipt.yaml` / `receipt_line.yaml`（视图）+ `delivery_lines.schedule_id` | **不动**；仅补口径，本轮不扩实现 |
| 服务履约 | `work_order_service.py`、`fulfillment_action_registrations.py` | 已有链路；补 API 调用点与采购服务验收（后续 SP） |

---

## 9. 迁移与兼容

> **v33 编号更正**：下文的 `v464` / `v465` 是**方案代号**；仓库 `meta/migrations/` 中这两个号已被 PII 迁移占用（`v464__access_audit_log`、`v465__pii_reveal_request`，当前最大 `v470`）。落地固定使用 **v471 / v472**；§9.1 的 S0–S4 与 §9.2 任务表均按实际号书写，历史引用一律按 §2.9.8 映射表阅读。

- 所有新增字段可空，存量 B2B 单据不受影响。
- 新表由 YAML diff 生成迁移并先 dry-run（禁手写 DDL，§2.9.8 MD-02）；不改现有表主键与状态枚举。
- 新增对象的枚举、状态机、动作、权限必须先于服务代码声明（§2.9.8），否则不允许合入。
- 状态迁移继续以 YAML `transitions:` 为唯一真源。
- 旧退货入口保留一个版本，内部统一写 `sales_orders(document_category=return)`，避免前端同时改。
- 不启用双写；同一事实只允许一个写入路径。

**本轮两步迁移（分开提交）**

- **v471（历史代号 v464；履约执行层落库，按 §2.7.9.1 方案 C）**：① **ALTER** `fulfillment_order_lines` 补 `schedule_line_id`（FK 承诺行）与 `allocated_available_qty`（**表已存在，不重建**）；② `delivery_lines` 增 `fulfillment_line_id`，**可空、不加 NOT NULL**；③ 建部分索引 `delivery_lines(fulfillment_line_id) WHERE fulfillment_line_id IS NOT NULL`；④ **不做全量回填**、不加 `fulfillment_mode`、不改 `_refresh_schedule_delivery`；⑤ 新增巡检 SQL：计划行已存在履约行时，其后续新建交付行必须挂 `fulfillment_line_id`（存量历史白名单）。
- **采购侧不新增挂载列**：`delivery_lines.schedule_id` 已挂采购计划行；销售侧新增 `fulfillment_line_id` 后，两域各自单一挂载，不双写。
- **v472（历史代号 v465；开票计划拆分）**：建 `sales_order_billing_plan`；按 id 原值复制 `sales_order_schedules(schedule_kind='billing')`；`customer_invoice_line.schedule_id` 不改值；`sales_order_schedules` 收缩为 `delivery / service`。
- 每一步都要有 dry-run 输出（行数 + 金额合计对账）与回滚脚本；两步不得合并为一个 commit。

### 9.1 v471 / v472（历史代号 v464 / v465）同批落地方案（V5 结项）

**V5 结项：`sales_order_billing_plan` 与 v471/v472 同批发布**

**为什么必须同批**：v471 给计划行加 `promise_type`，把 `sales_order_schedules` 收紧为“承诺事实”；v472 要把其中 `schedule_kind='billing'` 的行整体搬出。v472 单独发布，v471 之后新写的 billing 计划行会落回已收缩的模型；v471 单独发布，billing 行继续占用承诺表、`promise_type` 语义被污染。只有同窗口，“计划行只剩 delivery/service”才能一次成立。

| 步骤 | 内容 | 依赖 | 可单独回滚 |
|---|---|---|---|
| S0 | v471 窗口内**先建空表** `sales_order_billing_plan`（仅 DDL，flag `oms_split_billing=off`） | — | 是（删空表） |
| S1 | v471：履约行补列、`promise_type`、渠道/退货/换货列、`handling_units`、`delivery_slots` 等净增量（§2.7.16.3） | S0 | 是 |
| S2 | v472：按 id 原值 copy billing 行 → 新表；`setval(max(id)+1)`；`customer_invoice_line.schedule_id` 不改值 | S1 全绿 | 是（旧行保留） |
| S3 | 切换读写：新代码只读新表；旧代码经只读兼容视图 `sales_order_schedules_billing_compat` 过渡一个版本 | S2 对账通过 | 是（flag off） |
| S4 | 观察 24h 后清理：`sales_order_schedules` 中 billing 行归零、兼容视图下线 | S3 稳定 | 否（清理前须备份） |

**S2/S3 切换序列**
1. dry-run：行数、金额合计、被发票引用计数三方对账，全部相等才继续。
2. 冻结 billing 计划行写入（停写标志，不用长事务锁）。
3. copy → 校验（id / 金额 / 引用计数）→ 切读写 → 解冻。
4. 兼容视图只读、禁止写入，上线后一个版本移除。

**回滚**
- S2 失败：清空新表即可重跑；`schedules` 未删、`customer_invoice_line` 未改。
- S3 失败：`oms_split_billing=off` 即回旧读写路径；新表保留但只读。
- S4 之后回滚：备份 + 反向脚本，须单独演练，不纳入首发窗口。

**门禁与验收**
1. `customer_invoice_line.schedule_id` 解析率 100%，新旧两路逐行一致。
2. 新写入的 billing 行在 `sales_order_schedules` 为 0；`sales_order_billing_plan.billed_amount` 重算 = 发票行聚合（DoD 11）。
3. v471 与 v472 的回归必须在**同一次**测试批次通过（`python d:\filework\test.py --all`；假失败用 `--failed` 串行确认）。
4. 禁止：v472 单独发布；两步合并为一个 commit（保留分步回滚能力）；在 v472 中加入 v471 未声明的列。

### 9.2 实施方案与任务分解（M0–M5 / T01–T30）

> 本节是编码期的唯一任务清单。原则：① YAML 先行，服务代码不得先于声明；② 迁移由 `sync_schema` diff 生成，禁手写 DDL；③ 新列全部可空、零回填；④ 每个里程碑以 `python d:\filework\test.py --all` + `--failed` 收口；⑤ `generated_schema.sql` 只生成不手改。

#### 9.2.1 里程碑

| 里程碑 | 目标 | 迁移 | 出口判据 |
|---|---|---|---|
| **M0 元数据骨架** | 全部增量声明就位：枚举、字段、新表、guards、transitions/actions | v471（仅 DDL） | 七道守卫全绿（§2.9.8.3）；无运行时代码 |
| **M1 履约执行层** | 履约行挂承诺行、交付行挂履约行、三层数量对账 | v471 | 计划行→履约行→交付行对账零差异；双读比对通过 |
| **M2 编排闸门** | 异步建行、预留 TTL、原子配额、寻源决策、变更窗口、锁门 | — | 并发压测无超分；§2.7.8 R1/R2/R3/R10/R11 自动化通过 |
| **M3 承诺与开票** | `promise_type` 生效、开票计划拆分 | v472 | 发票行解析率 100%；`schedules` 无新增 billing 行 |
| **M4 逆向与门店** | 退货/换货、退款 L1 契约、箱归属、自提、时段 | — | 退货/换货/自提 E2E 全绿；退款三方对账零差异 |
| **M5 收尾** | 兼容视图下线、枚举收窄、门店履约健康度观测（拒单率/超时率/未取率/备货时长，仅看板）、文档与 DoD 取证 | v473 | DoD 1–14 全绿；`--failed` 串行确认 |

#### 9.2.2 任务清单

| ID | 任务 | 类型 | 落点 | 依赖 | 验收 | 迁移 |
|---|---|---|---|---|---|---|
| **T01** | 字典冻结：`document_category` 增 `exchange`；`channel` / `order_source` / `refund_mode` / `refund_channel` / `exchange_mode` 枚举定稿 | YAML + 种子 | `type_definition.yaml`、`sales_order.yaml` | — | 枚举被 `message_catalog --check` 覆盖；无裸字符串 | v471 |
| **T02** | `sales_orders` 渠道/来源/退货/换货 7 列 + `guards:`（来源号必填、退货字段限定、换货互换约束） | YAML | `sales_order.yaml` | T01 | 非法组合被 guard 拦截；部分唯一索引生效 | v471 |
| **T03** | `sales_order_lines` 补 `qty_authorized` + 三处置列 + 终态 `field_policies` | YAML | `sales_order_line.yaml` | T01 | 超退被拒；批准后只读 | v471 |
| **T04** | 承诺层：`promise_type`；`promised_date` 放宽可空；补声明 `delivered_qty`（漂移收口） | YAML + 表重建 | `sales_order_schedule.yaml` | T01 | delivery 行缺日期被拒；billing 不受影响；preorder 跨授权窗口须拆定金+尾款 | v471 |
| **T05** | 履约行补 `schedule_line_id` + `allocated_available_qty` + 索引（**不重建表**） | YAML + ALTER | `fulfillment_order_line.yaml` | T04 | 新行必挂承诺行；唯一键不冲突 | v471 |
| **T06** | 交付行补 `fulfillment_line_id` + 部分索引 + 挂载排他守卫 | YAML + ALTER | `delivery_line.yaml` | T05 | `schedule_id` / `fulfillment_line_id` 二选一被强制 | v471 |
| **T07** | 箱归属：`handling_units` 3 列 + `handling_unit_items.delivery_line_id` + 同交付校验 | YAML + ALTER | `handling_unit*.yaml` | T06 | 跨交付挂箱被拒；同交付箱可合并并重打面单 | v471 |
| **T08** | 时段：`delivery_slots` 建表 + 容量扣减服务守卫 | YAML + 新表 | `delivery_slot.yaml` | T01 | 超额预约被拒；并发不超卖；slot 含准备时间与黑名单 | v471 |
| **T09** | 配额：`inventory_allocation_rules` 扩展 + `inventory_quota_ledger` 追加账本 + 触发器 | YAML + 新表 + DB | 两份 YAML | T01 | 账本不可 UPDATE；seq 唯一 | v471 |
| **T10** | 提货：`fulfillment_pickups` 建表（含 `pickup_mode` / `pickup_location_id` / 代提授权两列）+ `pickup_code` 取号 + 核销 transitions | YAML + 新表 | `fulfillment_pickup.yaml` | T01 | 幂等核销；重复核销被拒；curbside/智能柜提货点可为空门店地址；代提双因子缺失被拒 | v471 |
| **T11** | 履约单状态机/动作收敛：`split` / `reject` / `hold` / `release` | YAML | `fulfillment_order.yaml`、`fulfillment_order_line.yaml` | T05 | 非法转移被拦；动作过审计；fraud/compliance hold 仅人工或规则可释放 | — |
| **T12** | 开票计划：`sales_order_billing_plan.yaml` + 空表（flag off） | YAML + 新表 | `sales_order_billing_plan.yaml` | T04 | YAML 评审通过；空表可删可回滚 | v471 S0 |
| **T13** | 开票搬迁：copy → 对账 → 切读写 → 兼容视图 | 迁移 + 服务 | `sales_order_billing_plan`、`billing_plan_service` | T12、S1 全绿 | `schedule_id` 解析 100%；`billed_amount` 重算恒等 | v472 |
| **T14** | 预留适配：零新增列，按 `demand_object_*` 挂载；TTL 过期任务 | 服务 | `inventory_reservation_service.py` | T05 | 过期自动释放；幂等键不重复 | — |
| **T15** | 异步建行/拆行：`(schedule_line_id, decision_key)` 幂等；建行行锁防超分 | 服务 | `sales_order_fulfillment_service.py` | T14 | 重放不重复建行；并发不超分；组合品确认时点判定、履约中不二次展开 | — |
| **T16** | 寻源决策层：规则求值 + 决策依据留痕，与工作流模板解耦 | 服务 | 新 sourcing service | T15 | 单点/拆单可解释；决策可审计 | — |
| **T17** | 变更窗口：复用 `change_requests`，已发货行禁改 | 服务 | `change_request` 接线 | T06 | 已发货修改被拒；变更单可追溯；已出面单须作废后重建 | — |
| **T18** | 退款 L1 契约：请求 API + 结果事件 + 三方对账任务（§6.6.9） | API + 事件 + 任务 | `refund_status` 投影 | T03、T19 | T+1/T+3 内收敛；对账零差异 | — |
| **T19** | 退货生命周期：`receive` / `inspect` / `post_disposition` / `cancel` 四动作 + 三轴过账 | 服务 | `sales_order_return_actions.py` | T03 | 部分回库/部分报废可表达；流水唯一 | — |
| **T20** | 自提核销 + 门店 role 判定（G8）+ 跨店提货两段式 + 门店能力（截单/暂停/拒单改派）+ 到期未取回收 | 服务 | pickup 动作接线 | T10 | 门店角色越权被拒；跨店提货走“调拨交付 → 到店 → 提货”两段；闭店/超截单被拒；拒单超时自动改派；到期未取按“宽限期 → 回可售 → 退款”顺序执行；备货波次按 `pickup_expires_at` 升序 | — |
| **T21** | 测试：每个里程碑的单元 / 契约 / E2E；退货、换货、自提、开票四条主链；门店补 R05（curbside/代提）、R07（跨店提货）、R18（同店换货） | 测试 | `tests/` | 各里程碑 | `test.py --all` 后 `--failed` 补齐 | — |
| **T22** | 门禁与取证：七道守卫 + 迁移演练 + 回滚脚本 + DoD 证据 | CI/发布 | §2.9.8.3 | 全部 | 双 check 绿；回滚演练通过 | — |
| **T23** | 提货核销事件化：`fulfillment_pickup_lines` 新表 + 幂等键 + `qty_fulfilled` 派生（替代文档中的 `qty_picked_up`） | YAML + 新表 + 服务 | `fulfillment_pickup.yaml` / `pickup_service` | T10 | 两次部分提货 60+40 后 `qty_fulfilled=100`；重复核销被拒；头 `picked_up_at` 只读 | v471 |
| **T24** | 跨店提货预留重建：旧预留释放留痕 + 新 `reservation_key` + 同 demand 单活守卫 | 服务 + 守卫 | `inventory_reservation_service.py` | T14、T20 | 调拨出库后原店 ATS 回升；同 demand 无两条 `active`；`uq_reservation_key` 不冲突 | v471（索引 M5） |
| **T25** | 门店冻结口径：`demand_object_type` 增 `stock_display` / `stock_safety` / `quality_hold`，ATS 统一扣减 | YAML + 种子 | `inventory_reservation.yaml`、`stock_availability_service` | T01 | 陈列/安全冻结计入可用量；无新增列；快照超时可售 0 | v471 |
| **T26** | 组合品策略落 YAML：2 列 + DDL 默认 + 建档模板分层默认 | YAML + 种子 | `item_structure.yaml` | T01、T15 | 存量行为不变（`explode_only`）；新建 B2C 成品优先；`ship_together` 整包等待 | v471 |
| **T27** | 承运商能力配置：`carrier_capability` 新表 + 拦截校验 + 成功计费 | YAML + 新表 + 服务 | `carrier_capability.yaml`、T17 接线 | T01、T17 | 不可拦截服务被拒；缺配置显式失败；失败不计费 | v471 |
| **T28** | 合箱与运单投影：`cutoff_at` 实时读时段、唯一写 `handling_units.tracking_no`、多箱 `deliveries.tracking_no` 必空 | 服务 + 守卫 | `shipment_service`、`handling_unit*` | T07、T08 | 已出运单禁合并；多箱抬头运单为空；`delivery_line.hu_no` 不可直接写 | — |
| **T29** | 改址窗口去双源：不新增 `change_requests.cutoff_at`，阶段谓词 + 回执字段 | YAML + 服务 | `change_request.yaml`、T17 | T17 | 全仓无第二 cutoff 列；未拣货 / 已出面单 / 已交接三阶段判定正确 | v471（2 列） |
| **T30** | 守卫与契约补齐：表→服务白名单扩展（pickup_lines / handling_units / deliveries 投影）、SSOT-03 逐字段断言 | 测试 | `meta/tests/architecture/`、契约测试 | T22、SSOT-01/03 | 非法服务写投影字段变红；提货/交付数量断言通过 | — |

#### 9.2.3 迁移归属（严格按实际号）

**v471（纯增量，零回填）**

1. `type_definition.yaml`：`document_category` 增 `exchange` + 种子。
2. `sales_order.yaml`：`channel` / `order_source` / `source_order_no` / `source_order_id` / `refund_mode` / `refund_channel` / `exchange_mode`。
3. `sales_order_line.yaml`：`qty_authorized` / `credit_action` / `inventory_disposition` / `replacement_action`。
4. `sales_order_schedule.yaml`：`promise_type`；`promised_date` 放宽（新表 + copy）；补声明 `delivered_qty`。
5. `fulfillment_order_line.yaml`：`schedule_line_id` / `allocated_available_qty`（ALTER）。
6. `delivery_line.yaml`：`fulfillment_line_id`（ALTER + 部分索引）。
7. `handling_unit.yaml` / `handling_unit_item.yaml`：`delivery_id` / `tracking_no` / `carrier_name` / `delivery_line_id`。
8. 新表：`delivery_slots`、`fulfillment_pickups`、`fulfillment_pickup_lines`、`inventory_quota_ledger`、`carrier_capability`；扩展 `inventory_allocation_rules`；`deliveries.delivery_slot_id`（ALTER）。
9. `sales_order_billing_plan.yaml`：**仅建空表**（S0，flag off）。
10. `item_structure.yaml`：`bundle_fulfillment_policy` / `bundle_ship_mode`（DDL 默认 `explode_only` / `ship_independent`，零回填；分层默认由 `item_category` 建档模板赋值）。
11. `change_request.yaml`：`external_ref_no` / `external_status`（可空；**不含 `cutoff_at`**，v39 D4）。
12. 新表：`fulfillment_pickup_lines`（核销明细，随 `fulfillment_pickups` 同批）、`carrier_capability`（配置）。
13. `inventory_reservations.demand_object_type` 枚举扩展 `stock_display` / `stock_safety` / `quality_hold`（数据配置，零新增列）。

**v472（有数据搬迁）**

1. copy billing 行 → `sales_order_billing_plan`（保留 id）→ 对账 → 切读写。
2. 建只读兼容视图 `sales_order_schedules_billing_compat`。
3. **不**在本步收窄 `schedule_kind` 枚举（SQLite 需重建表；放 v473 清理）。

**v473（收尾，M5）**

1. `sales_order_schedules` 的 billing 行归零后收窄枚举为 `delivery/service`。
2. 兼容视图下线；备份与回滚脚本归档。

#### 9.2.4 关键路径与并行

- **关键路径**：T01 → T02/T03/T04 → T05/T06 → **v471 执行** → T14/T15 → T23/T24 → T16/T17 → T18/T19 → T22。
- **可并行**：T07/T08/T09/T10 在 T01 后并行；T25/T26/T27/T29 在 T01 后并行；T28 依赖 T07/T08；T24 依赖 T14/T20；T30 随 T22 收口；T21 随里程碑滚动。
- **文件级互斥**：同一 YAML 同时只允许一个任务修改；`generated_schema.sql` 只允许 `--generate` 写；迁移文件按号段预占（T12 占 v471 S0，T13 占 v472，M5 占 v473）。

#### 9.2.5 回归与发布门禁

1. 每个任务：单元测试 + `sync_schema --check --against snapshot`。
2. 每个里程碑：`python d:\filework\test.py --all`；有失败再 `--failed` 串行确认（L1，禁 pytest）。
3. 发布：v471 与 v472 同一窗口；`oms_split_billing` 开关；S2 对账（行数/金额/引用计数）全等才切换。
4. 回滚：S2 清空新表；S3 关 flag；S4 之后仅备份恢复。
5. 提交：`git commit --only <path>`；禁止 `git stash`、禁止手改生成物、禁止新增 `validations:`。

---

## 10. 验收标准（DoD）

1. 同一 SKU 在 B2B 订单、门店自提、电商订单中扣减的是同一套库存余额与流水。
2. 一个订单行可拆成多个履约行，分别在不同地点履约，状态可回卷到订单。
3. 可用量查询在扣减安全库存/冻结后，不出现超卖；预留过期能自动释放。
4. 寻源能在“单点满足”和“拆单”之间按规则决策，并留下决策依据。
5. B2B 退货、B2C 退货、换货都落到同一退货单据模型（`sales_orders(document_category=return|exchange)` + 退货行），并能驱动退货交付与库存回补。
6. 自提订单可核销，核销后库存与订单状态一致。
7. 所有新增对象具备审计、幂等键与状态机，无裸写库存余额。
8. 单一事实守卫通过：表→写服务白名单无违规、状态全部经投影、每个 `qty_*` 只有一个写入事件、派生量未落库；双写对账零差异（§2.9.7）。
9. 三层数量守恒（**条件成立**：仅对存在履约行的计划行）：订单行 qty = Σ 计划行 `promised_qty`（无条件成立）；计划行 `promised_qty` ≥ Σ 履约行 `qty_requested`；履约行 `qty_shipped` = Σ 交付行 `shipped_qty`（按 `fulfillment_line_id`）。无履约行的计划行按 `schedule_id` 聚合 `shipped_qty`，两条路径互斥且不得同时为真。
10. 开票计划拆分后，`customer_invoice_line.schedule_id` 不改值即可解析到 `sales_order_billing_plan`；按计划开票用例全绿；`sales_order_schedules` 不再产生 billing 行；v472 与 v471 同一发布窗口（§9.1），单独发布视为验收失败。
11. 缓存字段唯一重算：`sales_order_billing_plan.billed_amount` 与 `purchase_order_schedules.received_qty/rejected_qty` 只能由各自唯一入口重算，手工写入被拒，重算结果与物理事实恒等（SSOT-11 / SSOT-12）。
12. 逆向与拒收闭环：三类拒收各有唯一数量落点且互不回写；客户拒收必须生成退货单；来货拒收 `return_to_supplier` 必须生成采购退货出库；采购退货不新建 `returned_qty` 缓存，且出库不回冲 `received_qty`（仅红字收货回冲）。
13. 风险护栏可验证：§2.7.8 的 R1/R2/R3/R10/R11 均有自动化校验（数量对账任务、`qty_*` 唯一写者单测、锁门巡检 SQL、部分索引、事件 seq 幂等测试、按 `doc_type` 的挂载 CHECK），不依赖人工巡检。
14. 元数据闭环（v33，v39 扩至 T30）：§9.2 的 T01–T30 全部完成；所有新增列/表均在 YAML 声明并由 `sync_schema --generate` 产出；`--check --against snapshot` 与 `--against db` 双绿；`message_catalog` / `gen_tenant_tables` / `declaration_gate` / `validate_ui_view_config` 全绿；迁移编号与仓库现有号段无冲突（v471/v472）。

---

## 11. 风险与反模式

| 风险/反模式 | 后果 | 规避 |
|---|---|---|
| 为电商单独建库存表 | 双账本、超卖、对账失败 | 统一库存内核，渠道只改口径参数 |
| 把渠道差异做成大量 nullable 字段 | 表膨胀、状态机分叉 | 四维配置矩阵 + 扩展表 |
| 履约单没有行 | 无法拆单/部分发货 | 先做 `fulfillment_order_lines` |
| 寻源与工作流模板混在一起 | 规则不可解释、难调优 | 决策层与执行层解耦 |
| 退货只做“反向发货” | 无 RMA、无法统计退货率 | 退货用单据承载：`sales_orders(document_category=return)` + 退货行（`reference_line_id`） |
| 可退量用“已收货”扣减 | 并发退货超退 | 用 `qty_authorized` 在批准时占用（§6.6.4） |
| 退货单只用一个 `status` | 物流与退款进度互相卡死 | 两轴状态（§6.6.1） |
| 退货处置用单值枚举 + 多个数量列 | 部分回库/部分报废无法表达 | 三轴处置（`credit_action`/`inventory_disposition`/`replacement_action`）+ 执行写 `inventory_transactions`（§6.6.5） |
| 多渠道各自写订单 | 订单事实分裂 | 统一订单入口 + 来源号幂等 |

---

## 12. 待决策项

1. 电商前台订单是否先落“渠道暂存表”再转 `sales_orders`，还是直接落主表？
2. 安全库存的配置粒度：`item × location` 还是 `item × location × segment`？
3. 拆单经济性阈值（运费/时效/体验）由谁配置、是否按渠道不同？
4. 退货单与退款单是否合并？（**已定**：不合并，退款是退货头派生 `refund_status` 轴 + 贷项经 `reference_line_id` 反查，见 §6.6.1 / §6.6.5）
5. 包裹维度是否 P2 必做，还是等物流对接时再建？（**已定**：不建 `delivery_packages`；`handling_units.delivery_id` / `handling_unit_items.delivery_line_id` 随 **v471**，箱级回传规则 P2，见 §2.7.13.7）
6. `sales_order_schedules(schedule_kind='service')` 是否本轮一并并入履约行？（**暂定**：本轮保留，等 B6 服务工单接线后再评估）
7. 采购是否需要“执行行”（多仓分收 / VMI / 供应商协同）？（**暂定**：本轮不做，`receipt_line` 已覆盖收货执行）
8. SP5 退款接口形态：同步请求 + 事件回调，还是纯事件总线？（**暂定**：请求走同步 API、结果走事件，契约见 §6.6.9）
8. 服务采购验收落在哪：扩展 `acceptance` 的 `doc_ref` 支持 `purchase_order_line`，还是新建服务验收对象？
9. 销售服务工单自动接线（`work_order.dispatch` 在 api/src 无调用点）放在哪个 SP？
10. 采购在途与提货方式是否本轮建模？（**暂定**：不建模；若需要，最小方案见 §6.10）
11. 采购退货的供应商 RMA 单号与 debit note 归属？（**暂定**：RMA 不建字段，用原因码 + 备注；贷项归应付域；`return_to_vendor` 暂走“先入库再退”，见 §6.12.5）
12. 履约单分组键是否固定为 `location + delivery_method + recipient`？（**暂定**：是，与 Salesforce/Shopify/Fluent 对齐，避免同一门店同一收件人产生多个头，见 §2.7.7.10）
13. 履约行是否补 `allocated_available_qty` 分配时可供量只读快照？（**暂定**：是，**v471** 增加，用于解释“为何只分这么多”，见 §2.7.7.10）
14. 承诺层是否在 **v473** 折叠进履约行（Fusion 式，删计划行）？（**暂定**：不折叠，**v471** 保留计划行；触发条件见 §2.7.7.11）
15. 是否采纳双模式兼容（`erp_direct` / `oms_orchestrated`，见 §2.7.9）？（**已改判五次**：① 不用人工模式枚举；② 不“首次拆单才建行”；③ 采纳 C3 期初快照；④ 采纳 §2.7.9.4 的 C3.1；⑤ **采纳 §2.7.9.5 的 C4（定稿）**——**无** `opening_shipped_qty`、**无** `generation_no`；执行行只持本作用域 `qty_requested`/`qty_shipped`，累计归父级计划行 `delivered_qty`；幂等键 `(schedule_line_id, decision_key)`；`delivery_line.schedule_id` 恒必填、`fulfillment_line_id` 可空；`orchestration_started_at` 仅作锁门边界；跨表一致性校验保留；副作用审查与 S1–S14 场景推演见 §2.7.9.7，补 P1（整行完成度看 `delivered_qty`）/P2（建行行锁防超分）/P3（锁门巡检纳入条件））
16. 迁移编号冲突：历史章节的 v464/v465 已被 PII 迁移占用，实际固定为 **v471/v472**（**已定**，v33，见 §2.9.8/§9）。
17. 实施任务以哪份清单为准：§9.2 的 **M0–M5 / T01–T30**（**已定**，v33 定 T01–T22，v39 追加 T23–T30）；编码期不再另起计划文档，避免双真源。
18. **Q1（v34）**：POS 即时销售（walk-in）是否纳入 OMS 履约链？（**建议**：不纳入——只记 `inventory_transactions` + POS 单据；OMS 仅承接“有承诺/需履约”的门店订单。若为统一渠道统计而纳入，则建 `sales_orders(channel=retail)` 且确认即完成。影响 GMV 与履约率分母口径，需业务拍板；不阻塞 M0–M3，M4 前定。）
19. **Q19（v36 提出，v38 已定）**：组合品策略已由 §2.7.21.8 的头部产品研究定档——存量 `explode_only`；新建 B2C 标品/组合 `pre_packed_or_explode`；礼盒/成套/安装类 `pre_packed_or_backorder` + `ship_together`。缺件处理：可拆模式部分履约、余量 backorder；`ship_together` 整行 backorder。作用域固定 `item_structure`（item 级），渠道只提供默认模板，不设渠道级开关（`item × channel` 覆盖默认关闭）。

---

## 13. 子项目规划（宏观）

### 13.1 规划原则

1. **先事实、后决策、再体验**：库存与订单事实稳定后，才做寻源、自提、前台接入。
2. **配置先行**：四维配置矩阵（`channel × document_category × fulfillment_type × refund_mode`）未冻结，后续子项目不开工。
3. **一个子项目只改一类事实**：禁止跨子项目双写库存或订单。
4. **每个子项目独立可验收**：有明确的出口标准，不依赖“大爆炸”上线。
5. **渠道接入最后做**：前台只做体验，事实必须回主库。

### 13.2 子项目总览

| 编号 | 子项目 | 目标 | 主要交付 | 依赖 | 优先级 |
|---|---|---|---|---|---|
| **SP0** | 配置与契约基座 | 冻结四维配置与统一契约 | 字典/校验、幂等键规则、审计字段、迁移脚手架、feature flag、拆单上限 `max_split`、可用量口径 `availability_caliber` | 无 | P0 |
| **SP1** | 订单统一入口 | 所有渠道订单落同一 `sales_orders` | 字段扩展、渠道适配器接口、来源号幂等、订单变更边界 | SP0 | P0 |
| **SP2** | 履约行与拆单 | 订单行可拆到多个履约行/地点 | `fulfillment_order_lines`、拆分接口、部分履约、状态回卷 | SP1 | P0 |
| **SP3** | 寻源与承诺 | 按可用量与规则选地点并承诺 | Sourcing Service、规则优先级、拆单经济性、决策日志、ATP | SP2、SP4 | P1 |
| **SP4** | 库存可用量口径 | 统一可用量公式与预留生命周期 | 安全库存/冻结、在途开关、TTL 自动释放、统一 API | SP0 | P0 |
| **SP5** | 退货与逆向 | 统一 RMA，覆盖 B2B/B2C/换货 | 复用 `sales_orders(document_category=return/exchange)` + 退货行（两轴派生状态、可退量占用、处置写 `inventory_transactions`、退货资格规则）、贷项/换货引用、复用退货交付单 | SP1、SP4 | P1 |
| **SP6** | 全渠道履约体验 | 自提、门店发货、包裹追溯 | 行级提货核销、超时释放、门店备货、ship-from-store、包裹/物流号 | SP2、SP4 | P2 |
| **SP7** | 价格与促销快照 | 历史订单价格可复现 | 快照结构、定价策略接口、促销主数据最小集 | SP1 | P2 |
| **SP8** | 异常与运营可观测 | 异常可查可重试，指标可看 | 异常队列、决策日志、超卖率/拆单率/履约时效/退货率 | SP2、SP3、SP5 | P2 |
| **SP9** | 渠道前台接入 | 前台只做体验，事实回主库 | 电商/POS/第三方平台 adapter、契约测试、失败重试队列 | SP1、SP3 | P2 |
| **SP10** | 供应计划与计划可用量（SCP） | 未来时间桶的预计可供量 | 预测/MRP/DRP、计划供应、future ATP 接口 | SP4、SP3 | 触发后立项 |

### 13.3 阶段与依赖

```text
阶段 A（基座）      SP0 ──┬──> SP1 ──> SP2 ──> SP3
                         └──> SP4 ──┘        │
阶段 B（逆向/体验）                          ├──> SP5
                                            └──> SP6
阶段 C（支撑/接入）   SP1 ──> SP7
                      SP2/SP3/SP5 ──> SP8
                      SP1/SP3 ──> SP9
```

- **阶段 A**：SP0 与 SP4 可并行；SP1 依赖 SP0；SP2 依赖 SP1；SP3 依赖 SP2 + SP4。
- **阶段 B**：SP5、SP6 可并行，均依赖阶段 A 的履约与库存能力。
- **阶段 C**：SP7 只依赖 SP1，可与阶段 B 并行；SP8 最后做；SP9 放最后，避免前台倒逼内核。
- **阶段 D（按触发）**：SP10 供应计划在命中触发条件后立项，只消费 SP4/SP3 的事实，不回写库存。

### 13.4 各子项目边界与出口标准

**SP0 配置与契约基座**
- 范围：四维字典、幂等键与来源号规则、审计字段、迁移脚手架、开关。
- 不做：业务逻辑、UI。
- 出口：配置矩阵评审通过；存量单据不受影响；非法组合被校验拦截；单一事实四层守卫（写服务白名单、状态投影、派生清单、配置外置）可用；新增对象 YAML 声明完整（六件套/枚举/状态机/动作/权限/视图），元数据校验器与四集合 CI 通过。

**SP1 订单统一入口**
- 范围：订单字段扩展、B2B/POS/电商适配器接口、重复提交幂等、取消/改量边界。
- 不做：履约拆分、寻源。
- 出口：同一外部单号重复提交不产生重复订单；三渠道样例单可落库。

**SP2 履约行与拆单**
- 范围：履约行对象（含 `schedule_line_id`）、拆分规则接口、部分履约、订单状态回卷、与预留接线。
- 不做：寻源算法、自提核销。
- 出口：一单多地 E2E；拆单后订单状态正确；取消未履约行可释放预留；交付累计量单一写入（按 `delivery_line.fulfillment_line_id` 聚合，schedule 转投影）；部分发运（60 + 40）可追溯；数量事件单写契约测试通过。

**SP3 寻源与承诺**
- 范围：地点/数量分配、单点优先、拆单经济性、ATP 承诺、决策日志。
- 不做：运输路径优化、动态定价。
- 出口：单点优先生效；拆单有决策依据；超卖为 0。

**SP4 库存可用量口径**
- 范围：安全库存/冻结、在途开关、预留 TTL 自动释放、统一可用量 API。
- 不做：新建库存表、WMS 作业算法。
- 出口：所有渠道调用同一 API；过期释放有审计；账实一致回归通过。

**SP5 退货与逆向**
- 范围：退货单/行、三类退货、可退量占用、两轴状态、正交处置、换货与贷项引用、退货交付与库存回补、退货率指标。
- 不做：客服工单系统、售后审批流配置平台、退款结算（沿用 L1 贷项）。
- 出口：B2B 退、B2C 退、换货三类闭环；并发退货不超退（可退量含在途占用）；部分收货可拆行且处置/回补正确；`credit_only` 无收货可关闭；可退量/处置汇总/两轴状态均为只读派生，无第二来源。

**SP6 全渠道履约体验**
- 范围：行级提货核销、超时未提释放与退款、门店备货、ship-from-store、包裹/物流单号。
- 不做：门店 POS 收银、门店排班。
- 出口：行级核销后订单与库存一致；部分提货不整单完成；超时未提释放预留；包裹可追溯；包裹实装数量（`handling_units`）与履约行差异可对账检出。

**SP7 价格与促销快照**
- 范围：价格快照结构、合同价/门店价/促销策略接口、促销主数据最小集。
- 不做：完整促销引擎、优惠券平台。
- 出口：任一历史订单可还原价格构成。

**SP8 异常与运营可观测**
- 范围：异常队列、决策日志、超卖率/拆单率/履约时效/退货率/幂等拦截指标。
- 不做：完整 BI 平台、数仓。
- 出口：异常可查询可重试；核心指标可看图。

**SP9 渠道前台接入**
- 范围：电商/POS/第三方平台适配器、契约测试、失败重试与对账。
- 不做：自建商城前台。
- 出口：三渠道契约测试通过；重复单/失败单可对账。

**SP10 供应计划与计划可用量（SCP，触发后立项）**
- 范围：预测、MRP/DRP、计划供应、future ATP 接口、计划版本。
- 不做：回写库存余额、替代交易 ATP、跨法人内部交易链。
- 出口：计划可用量可按时间桶查询；计划版本可追溯；不影响现货 ATP 口径。

### 13.5 决策门（Gate）

| Gate | 条件 | 不通过的处理 |
|---|---|---|
| **G0** | 四维配置矩阵冻结，非法组合可拦截 | 不进入 SP1 |
| **G1** | 统一订单入口上线，重复订单率为 0 | 不进入 SP2 |
| **G2** | 履约行与拆单 E2E 通过（一单多地） | 不进入 SP3 |
| **G3** | 可用量口径上线，0 超卖，过期预留自动释放 | 不进入 SP3/SP5 |
| **G4** | 寻源单点优先生效且有决策日志 | 不进入 SP6/SP9 |
| **G5** | 三类退货闭环，库存回补正确 | 不进入 SP8 验收 |
| **G6** | 全渠道对账一致（库存唯一账本） | 不宣称全渠道就绪 |

### 13.6 度量指标

| 指标 | 定义 | 目标 |
|---|---|---|
| 超卖率 | 超卖订单行 / 总订单行 | 0 |
| 重复订单率 | 幂等拦截后的重复单 / 总单 | 0 |
| 拆单率 | 拆成 2 个以上履约行的订单 / 总订单 | 可解释、可配置 |
| 履约时效 | 下单到发货/核销的时长分布 | 按渠道设阈值 |
| 退货处理时长 | 退货申请到回补/退款完成 | 按渠道设阈值 |
| 账实差异 | 库存余额与流水推算值差异 | 0 |

### 13.7 子项目细化模板

每个子项目单独一份 spec，命名 `spec-oms-<sp>-<topic>-<yyyy-mm-dd>.md`，固定章节：

1. 目标与非目标
2. 对象/字段/状态机（`transitions` 为唯一真源）
3. 服务与 API 契约（幂等、错误码、权限）
4. 迁移与兼容（存量数据、开关、回滚）
5. 测试策略（单测/集成/E2E，入口 `python d:\filework\test.py`）
6. DoD（可观测、可回滚、可审计）
7. 风险与待决策

### 13.8 建议的细化顺序

`SP0 → SP4 → SP1 → SP2 → SP3 → SP5 → SP6 → SP7 → SP8 → SP9 → SP10（触发后）`

理由：先冻结配置与可用量口径，再打通订单与履约；逆向与体验建立在履约行之上；支撑与前台接入最后做，避免返工。

---

## 14. 参考来源

- [SAP S/4HANA SD 交货类型与项目类别](https://open-exam-prep.com/study-guides/sap-s4hana-sd/shipping-outbound-delivery/outbound-delivery-documents)
- [SAP Customer Activity Repository（零售 POS/库存）](https://www.sap.cn/products/crm/customer-activity-repository.html)
- [SAP Retail / CAR / POS 集成实践](https://rginsys.com/industries/sap-for-retail)
- [SAP Commerce Cloud 订单复制到 S/4HANA](https://easihub.com/community/t/integrating-sap-commerce-cloud-with-s-4hana-for-orders-and-stock/22882)
- [SAP 集成异步模式（订单/库存/发货）](https://docs.aws.amazon.com/de_de/sap/latest/general/rise-commerce-cloud.html)
- [Oracle Retail Order Management Suite 26.2](http://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/26.2.401.0/index.html)
- [Oracle Order Management Implementation Manual：ATP](http://docs.oracle.com/cd/E26401_01/doc.122/e48842/T373258T377249.htm)
- [Salesforce FulfillmentOrder](https://developer.salesforce.com/docs/atlas.en-us.228.0.order_management_developer_guide.meta/order_management_developer_guide/sforce_api_objects_fulfillmentorder.htm)
- [Salesforce OrderSummary](https://developer.salesforce.com/docs/atlas.en-us.254.0.object_reference.meta/object_reference/sforce_api_objects_ordersummary.htm)
- [Salesforce ReturnOrder](https://developer.salesforce.com/docs/atlas.en-us.262.0.object_reference.meta/object_reference/sforce_api_objects_returnorder.htm)
- [Dynamics 365 Commerce 门店订单履约](https://learn.microsoft.com/en-us/dynamics365/commerce/order-fulfillment-overview)
- [Dynamics 365 Commerce 客户订单/POS](https://learn.microsoft.com/zh-cn/dynamics365/commerce/customer-orders-overview)
- [Dynamics 365 DOM 跨法人履约](https://learn.microsoft.com/bs-latn-ba/dynamics365/commerce/dom-cross-legal-entity-fulfillment)
- [NetSuite 履行库存](http://docs.oracle.com/en/cloud/saas/netsuite/ns-online-help/section_N2281951.html)
- [NetSuite Retail Edition](https://www.netsuite.com/portal/assets/pdf/brochure-retail.pdf)
- [NetSuite Distributed Order Management](https://www.netsuite.co.uk/portal/uk/products/ecommerce/products/order-management.shtml)
- [Manhattan ActiveOrder](https://www.manh.com/en-in/our-solutions/omnichannel-software-solutions/activeorder)
- [Manhattan ActiveStore](https://www.manh.com/solutions/omnichannel-software-solutions/activestore)
- [Shopify 统一商务（单一订单/库存账本）](https://www.shopify.com/blog/unified-commerce)
- [Shopify B2B 共享/独立库存](https://www.shopify.com/au/enterprise/blog/b2b-on-shopify)
- [Oracle Fusion Cloud Order Promising（ATP 规则 / 寻源 / 最小拆分）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24a/fascp/using-order-promising.pdf)
- [Oracle Order Promising 指南（legacy PDF）](https://docs.oracle.com/cd/G31366_01/trans/G26575-01/using-order-promising.pdf)
- [Oracle Fusion Order Management：Fulfillment Line Splits](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/fauom/fulfillment-line-splits.html)
- [Oracle Fusion Order Management：REST API 更新与拆分履约行](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faiom/use-rest-api-to-update-and-split-fulfillment-lines.html)
- [Oracle Fusion Order Management：履约变更管理（change order）](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/overview-of-managing-change-that-occurs-during-order-fulfillment.html)
- [Dynamics 365：交付日期控制方法（Sales lead time / ATP / CTP）](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/delivery-dates-available-promise-calculations)
- [Dynamics 365：使用 CTP 计算交付日期](https://learn.microsoft.com/en-us/dynamics365/supply-chain/master-planning/planning-optimization/calculate-delivery-dates-using-ctp)
- [Dynamics 365 Commerce：DOM 运行与结果](https://learn.microsoft.com/en-us/dynamics365/commerce/dom-runs-results)
- [Dynamics 365 Commerce：DOM 跨法人履约](https://learn.microsoft.com/en-us/dynamics365/commerce/dom-cross-legal-entity-fulfillment)
- [Oracle Fusion：Order Management 状态总览](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25b/fauom/order-management-statuses.html)
- [Oracle Fusion：编排过程步骤设置](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26a/faiom/guidelines-for-setting-up-orchestration-process-steps.html)
- [Oracle Fusion：Fulfillment Tasks](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23b/faiom/fulfillment-tasks.html)
- [Oracle Fusion：编排过程分配](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faiom/guidelines-for-assigning-orchestration-processes.html)
- [Oracle Fusion：销售订单挂起（Hold）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26d/fauom/sales-order-hold.html)
- [Oracle Fusion：Shipments](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/famlo/shipments.html)
- [Oracle Fusion：Pack Shipments](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/famlo/pack-shipments.html)
- [Oracle Fusion：退货销售订单](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/return-sales-orders.html)
- [Oracle Fusion：RMA（退货授权）](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/famlo/return-material-authorization.html)
- [Oracle Fusion：销售订单错误修复](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/fauom/fix-errors-in-sales-orders.html)
- [Dynamics 365 Commerce：订单履约总览](https://learn.microsoft.com/en-us/dynamics365/commerce/order-fulfillment-overview)
- [Dynamics 365 Commerce：POS 履约设置](https://learn.microsoft.com/en-us/dynamics365/commerce/Order-fulfillment-POS-setup)
- [Dynamics 365 Commerce：订单挂起](https://learn.microsoft.com/en-us/dynamics365/commerce/work-with-order-holds)
- [Dynamics 365 Commerce：POS 退货](https://learn.microsoft.com/en-us/dynamics365/commerce/pos-returns)
- [Dynamics 365 Supply Chain：退货处置方式](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/specify-how-to-dispose-of-returned-items)
- [Dynamics 365 Supply Chain：销售退货流程（RMA/处置码/费用）](https://learn.microsoft.com/zh-cn/dynamics365/supply-chain/sales-marketing/sales-returns)
- [Oracle Retail OMS：退货管理（原因码/处置）](http://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/24.1.101.0/romtg/c_managing_returns.htm)
- [Oracle Retail OMS：退货订单行（原因/处置/仓库）](http://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/24.1.101.0/rommh/returnOrderLine.htm)
- [Oracle Fusion：接收退回物料](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/fauom/receive-returned-items.html)
- [Salesforce：ReturnOrder 对象](https://developer.salesforce.com/docs/atlas.en-us.262.0.object_reference.meta/object_reference/sforce_api_objects_returnorder.htm)
- [Salesforce：ReturnOrderLineItem（原因/补偿方式）](https://developer.salesforce.com/docs/atlas.en-us.262.0.object_reference.meta/object_reference/sforce_api_objects_returnorderlineitem.htm)
- [Salesforce：ReturnOrderItemAdjustment（行级调整）](https://developer.salesforce.com/docs/atlas.en-us.246.0.object_reference.meta/object_reference/sforce_api_objects_returnorderitemadjustment.htm)
- [SAP S/4HANA：Advanced Returns Management](https://www.sappress.com/introducing-advanced-returns-management-with-sap-s4hana_5908/)
- [Shopify：退货与取消规则](https://help.shopify.com/en/manual/fulfillment/managing-orders/returns/return-rules)
- [Shopify：ReturnRestockingFee](https://shopify.dev/docs/api/customer/2026-10/objects/ReturnRestockingFee)
- [Manhattan：逆向物流与 BORIS/BISRO](https://www.manh.com/our-insights/resources/articles/reverse-logistics-ultimate-guide)
- [Dynamics 365 Commerce：异步单据框架](https://learn.microsoft.com/en-us/dynamics365/commerce/async-document-framework)
- [Dynamics 365 Supply Chain：非 WMS 发运销售订单](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/tasks/ship-sales-orders-without-warehousing)
- [Dynamics 365 Commerce：DOM 处理](https://learn.microsoft.com/en-us/dynamics365/commerce/dom-processing)
- [IBM Sterling OMS：订单履约 pipeline](https://www.ibm.com/docs/en/order-management-sw/10.0?topic=pipelines-order-fulfillment-pipeline)
- [IBM Sterling OMS：出库 shipment pipeline](https://www.ibm.com/docs/en/order-management-sw/10.0?topic=shipments-outbound-shipment-pipeline)

**内部规范（本文引用）**

- `.trae/rules/meta-model-schema-sync.md`（YAML 唯一真相源与 DDL 派生）
- `docs/specs/spec-bo-metadata-single-source-2026-11-11.md`（R1–R8 / E1–E9 / 四集合门禁）
- [IBM Sterling OMS：sourcing / scheduling rules](https://www.ibm.com/docs/en/order-management-sw/10.0?topic=sourcing-scheduling-rules)
- [IBM Sterling OMS：组织角色与参与方关联](https://www.ibm.com/docs/en/order-management-sw/10.0?topic=organization-organizations-roles-participant-associations)
- [IBM Sterling OMS：逆向物流 pipeline](https://www.ibm.com/docs/en/order-management-sw/10.0?topic=overview-reverse-logistics-pipeline)
- [IBM Sterling：ATP 计算公式](https://www.ibm.com/support/pages/formula-used-atp-calculation)
- [Fluent Commerce：领域模型](https://docs.fluentcommerce.com/by-type/knowledge_tracks/foundations/domain-model-entities)
- [Fluent Commerce：销售渠道可用量管理](https://docs.fluentcommerce.com/by-type/sales-channel-availability-management)
- [Fluent Commerce：Sourcing Criteria 工作方式](https://docs.fluentcommerce.com/by-type/knowledge_tracks/all-about-responsive-sourcing/how-sourcing-criteria-work)
- [Fluent Commerce：部分履约与寻源配置](https://docs.fluentcommerce.com/building-blocks/createpartialfulfilmentwithsourcingprofile)
- [Fluent Commerce：拒绝履约](https://docs.fluentcommerce.com/building-blocks/createrejectedfulfilment)
- [聚水潭开放平台：订单上传](https://openweb.jushuitan.com/dev-doc?docType=4&docId=18)
- [聚水潭开放平台：库存查询](https://openweb.jushuitan.com/dev-doc?docType=3&docId=15)
- [聚水潭开放平台：售后上传](https://open.jushuitan.com/document/2176.html)
- [旺店通开放平台：API 总表](https://open.wangdian.cn/open/apidoc)
- [旺店通开放平台：创建原始订单](https://open.wangdian.cn/open/apidoc/doc?path=trade_push.php)
- [旺店通开放平台：库存查询](https://open.wangdian.cn/open/apidoc/doc?path=stock_query.php)
- [旺店通开放平台：退换管理](https://open.wangdian.cn/open/apidoc/doc?path=refund_query.php)