# 电商 / Commerce 售后服务与客服深度研究：Shopify · Adobe Commerce · Oracle Commerce · Salesforce · 抖店/千牛 · Zendesk/Gorgias

> 日期：2026-12-17
> 服务于：[spec-b2c-ecommerce-module-scope-2026-12-15.md](spec-b2c-ecommerce-module-scope-2026-12-15.md)（domain=ecommerce 售后镜像与平台协同）、[spec-omnichannel-module-scope-2026-12-15.md](spec-omnichannel-module-scope-2026-12-15.md)（§0.11 通退通换 / §5 客服与治理 / §5.2 客服操作矩阵）、[spec-shared-service-center-object-model-2026-10-31.md](spec-shared-service-center-object-model-2026-10-31.md)（case / task / SLA / 知识）
> 目的：盘清 commerce（DTC 电商与平台电商）的**售后执行**与**客服工作台**两条线的对象、状态、规则与接缝，对照本项目既有 `case` / `case_message` / `HelpdeskService` / `KbArticleService` / `omni_after_sale_service` / `channel_after_sale` / 退货与退款底座，给出差距清单与分期建议。
> 范围：Shopify（含 Admin / Return Rules / Customer Accounts API / Return Processing）、Adobe Commerce（RMA / Credit Memo）、Oracle Retail Digital Commerce（Agent Console Process Returns / OMS 集成）、Salesforce B2C Commerce + Order Management + Service Cloud（Entitlement / Omni-Channel / Knowledge / Escalation）、Gorgias、Zendesk（含 Shopify 集成）、抖店（售后工作台 / 仲裁 / 飞鸽）、千牛（售后服务平台）。**不含**：自研 IM 引擎、CDP、平台电商商家后台全部营销功能、跨境多币种税。
> 置信度口径：**高** = 厂商官方文档原文；**中** = 官方帮助中心 / 开发者文档可推；**低** = 第三方资料或推断。文中「【推】」= 本文推断，非厂商文档原文。

---

## 0. 结论先行

| # | 结论 | 置信度 | 本项目落点 |
|---|---|---|---|
| 1 | Commerce 售后在主流平台是**同一套对象模型的三条路径**：退款（仅退款 / 未发货取消）/ 退货退款 / 换货（+ 补发）；统一挂在「订单行 + 可退量 + 退货原因 + 处理方式（Resolution）」上 | 高 | `channel_after_sale.after_sale_type ∈ refund_only/return_refund/exchange/reship` 已对齐 |
| 2 | 退货是**两段式**：授权（Authorization / Return Request / RMA）→ 退货物流 → **仓库收货验货（Disposition）** → 退款 / 换货 / 贷项。**退款以实物收回为前提**（除仅退款与未发货取消） | 高 | 已有 `returning → refunding` 队列；缺「授权 → 退货物流 / 面单 → 验货 disposition → 退款」的显式子状态与字段 |
| 3 | **Disposition reason 决定库存是否回补**：Accepted 回库；Rejected / Rejected With Refund / Rejected Without Refund 均**不回库**，但可退款 | 高 | `order_processing_rule.after_sale.assign_disposition` 已有动作码；缺 reason 字典与「退货入不回库」的强约束沉淀 |
| 4 | **可退性前置校验**：订单须 Fulfilled；行可退量 = 已发 − 已退；不可退商品（non-shippable / assetable / 附加项与主品不可拆分）不可单独退；可配置父项含不可退子项 ⇒ 父子都不可退 | 高 | 缺「可退性判定」独立查询（`available_return_qty` / 不可退原因码）；应落到 `omni_after_sale_service` 预判 |
| 5 | **退货规则（Return Rules）** 与 **取消规则（Cancellation Rules）** 分离：前者作用于已履约商品，后者作用于未发货订单；下单时自动应用，展示预估退款，可配置**退货手续费（restocking fee）** | 高 | `order_processing_rule(rule_type='after_sale')` 已有 `allow_return / apply_return_fee / early_refund_on_first_scan`；缺「取消规则」与「预估退款计算」读接口 |
| 6 | **退款执行权在资金侧，不在客服侧**：Salesforce 明确退款由 SOM 处理（B2C Commerce / Storefront 不退款）；Oracle 明确只有 Agent Supervisor 权限才能调价 / 发起退款；Shopify `return processing` 取代旧 `refund` mutation | 高 | 与既有 `SalesOrderRefundService` + `guarantee L1` 一致；客服工作台只做「发起 / 申请」，不直接改金额 |
| 7 | 平台商家的**售后工作台**是一条统一队列：按「售后类型 × 审核节点 × 时限」筛选，批量同意 / 拒绝 / 协商 / 举证 / 仲裁；超时未处理自动流转（抖店 36 小时） | 高 | `channel_after_sale` + `task` 已有；缺筛选读模型与「批量动作」语义；前端无 UI（TODOS G-07 / G-10） |
| 8 | **协商与仲裁是一等公民**：拒绝会被自动转入协商 / 举证 / 平台仲裁；理由填错可经协商工具邀请买家修改原因、金额、类型；争议处理有总则与举证上传入口 | 高 | `channel_after_sale.arbitration_status` + `platform_deadline_at` 已有；缺「协商记录 / 举证材料」对象与任务化 |
| 9 | **客服工单的定位 = 入口 + 协同 + 留痕**，不是第二套执行引擎。Zendesk / Gorgias / 飞鸽都是「工单内嵌订单侧栏 + 委托动作（退款 / 取消 / 改单 / 代申售后）」，执行与事实回到交易 / 财务系统 | 高 | `case` 工作流 + `case_message` + `HelpdeskService` 已具备；缺「工单内看单 / 看售后单」读模型与委托动作清单（全渠道 §5.2 待补） |
| 10 | **客服内核已有工程底座**：`HelpdeskService`（建单 / 消息 / 首响 / 认领 / 分派 / 升级 / 解决 / 关闭 / 重开 / CSAT / SLA 扫描）是域无关内核，由 `case_type.config` 驱动；`case_message`（PUBLIC / INTERNAL）、`case.csat_*`、`first_response_due_at`、`scan_sla` 已实现；自助门户 `/self/help` 及 HelpCenter 前端已存在 | 高 | 复用它开 `domain=ecommerce` / `domain=omni` 的 `case_type` 即可，不建 `service_ticket` / `cs_ticket` |
| 11 | **知识库已工程化且为 AI 就绪**：`kb_article` + `kb_article_feedback` + `KbArticleService` 已具备生命周期 / 检索前置可见性（sensitivity 过滤）/ 反馈事件 / 关联；一期不做 AI 生成与向量检索 | 高 | 复用 `kb_article` 做售后政策 / 退换规则 / 话术模板；缺「政策 → 售后规则」的引用关系 |
| 12 | **本项目「不做自建客服 IM」的决策需要区分两层**：不做实时 IM 引擎（WebSocket 会话 / 排队 / 路由 / 机器人）——不变；但**客服工作台（后台 BO）与工单内委托动作**属于范围，且目前缺失（无前端 UI、无动作委托、`C-E-4` 的 case 状态仍写 `audit_logs`） | 中（口径建议） | 见 §6 口径：`case_message` 异步线程 + 外部渠道会话接入（`channel_inbound_event` `platform_message`）即可满足「客服接管平台咨询」 |
| 13 | 全渠道/电商客服的**动作矩阵**应只做「只读 + 委托 + 审批」：看单 / 看售后 / 代申售后 / 发起退款请求 / 改址改期申请 / 补发 / 发券（走权益或平台券接口）/ 上传举证；金额、库存、履约事实一律委托领域服务并留审计 | 中（呼应 G9） | 全渠道 §5.2 补操作矩阵与阈值 / 审批；`omni_after_sale_service` + `CaseService` 注入 |
| 14 | 落地顺序：**P0 数据与规则契约**（可退性查询 / disposition reason / 协商与举证 / 取消规则）→ **P1 客服工作台（后台 BO，只读 + 委托 + 时限任务 + 知识挂接）** → **P2 AI 辅助（知识问答 / 草稿，带引用与审批）与平台会话接入** | 推 | §6 分期 |

---

## 1. 能力地图：commerce 的「售后」与「客服」是两条线、一个接缝

| 线 | 回答的问题 | 主对象 | 典型职业 | 事实真源 |
|---|---|---|---|---|
| **售后执行** | 这单能不能退 / 退多少 / 货收回没有 / 钱怎么退 | Return Request / RMA / Return / ReturnOrder；WMS 收货与 disposition；Credit Memo / 退款单 | 仓库 / 售后专员 / 客服主管（授权） | 退货单 + 库存 + 财务退款 |
| **客服工作台** | 顾客在哪问 / 谁接 / 多久首响 / 查得到单吗 / 能不能代客发起 | Ticket / Case / Conversation；Message；SLA / Macro / CSAT；知识文章 | 客服坐席 / 组长 | 工单 + 会话 + 动作审计 |
| **接缝** | 客服在工单里做的动作怎么落到交易 / 财务 | 工单侧栏看单 + 委托动作（退款 / 取消 / 改单 / 代申售后 / 举证）+ 回执回写 | — | **只有执行侧写事实，工单只记录「已发起 / 回执引名」** |

> 读法：Fusion 的售后是「服务域」（SR → WO → RMA），commerce 的售后是「交易域」（订单 → 退货单 → 退款 / 贷项），客服在海外以 Service Cloud / Zendesk / Gorgias 承载、在国内以飞鸽 / 千牛承载。**两条线不能合成一张表，靠 case 与委托动作缝合**【高】。

---

## 2. Commerce 售后：对象、状态与规则

### 2.1 主流平台对照

| 维度 | Shopify | Adobe Commerce (Magento) | Oracle Retail Digital Commerce | Salesforce B2C + SOM | 抖店 / 抖音电商 |
|---|---|---|---|---|---|
| 售后入口 | 后台建退货 / 顾客订单状态页自助退货与取消 | 后台代客建 Return Request；RMA 授予客户退换货 | 顾客 storefront 自助退货（默认开启）+ Agent Console | Storefront（PWA Kit 3.19+ 注册用户）+ SCAPI | 抖店后台 / APP「售后工作台」；买家申请 |
| 单据 | Return / Refund / Exchange（三动作） | RMA + Credit Memo（退款凭证） | Return Request（唯一 return ID）+ Return History（可带外部 RMA 号） | ReturnCase / ReturnCaseItem（B2C 侧）→ SOM Return Order（执行侧） | 售后单（按类型与审核节点） |
| 状态机 | 申请 → 授权 / 退货指引 → 收货验货 → 退款 / 换货 | Pending / Authorized / Partially Authorized / Denied / Return Received / Return Partially Received / Approved / Rejected / Processed and Closed / Closed | 建请求 → 收货确认 / approve → 退款（单 / 多支付） | 请求 → SOM `create-return-order` → 实物退回 → 关闭 return order → `EnsureRefunds` → credit memo | 待商家处理 / 协商 / 仲裁 / 完成；发货后退款 36h 时限 |
| 字段要点 | Return Rules 下单时自动应用；预估退款；可收退货手续费 | Return Reason（Wrong Color / Wrong Size / Out of Service / Other）、Item Condition（Unopened / Opened / Damaged）、Resolution（Exchange / Refund / Store Credit） | Return Reason、Quantity（≤ 可退量）、多地址选地址、Calculate 估退款；税含在价内 | 原因来自 SOM（不硬编码）；行 / 数量；退款由 SOM 处理 | 售后类型、审核节点、协商 / 举证 |
| 库存 | 验货后 restock | 收货后可退回库存 | **Disposition reason 决定**：Accepted 回库；Rejected / Rejected With Refund / Rejected Without Refund 不回库 | SOM 处理 | 换货申请自动扣减库存；修改 / 状态变更同步扣减或回补 |
| 权限 | 后台操作员角色 | 后台角色 / 权限 | **仅 Agent Supervisor 可调价 / 发起退款**；自动退款 vs 手工退款 | 退款由 SOM 权限控制 | 商家 / 子账号 |

### 2.2 Shopify：Return / Refund / Exchange 三动作 + 规则前置

- 后台可对订单发起 **Refund / Return / Exchange**；后台建退货后可发退货指引、验货后再退款；未发货订单可直接取消【高】。
- **退货规则（Return Rules）** 作用于已履约商品，**取消规则（Cancellation Rules）** 作用于未发货订单；下单时自动应用，**展示预估退款**，可配置**退货手续费**【高】。
- 自助退货与取消可在客户订单状态页开启；**Customer Accounts API** 已支持查询退货、自助退货请求与行级退货资格【高】；开发者侧 `return processing` mutation 取代旧 `refund` mutation，支持 exchange line items 与 webhooks【高】。
- 来源：[Returns and exchanges](https://help.shopify.com/en/manual/fulfillment/managing-orders/returns)、[Return rules](https://help.shopify.com/en/manual/fulfillment/managing-orders/returns/return-rules)、[Customer Accounts API returns](https://shopify.dev/changelog/returns-now-supported-in-customer-accounts-api)、[Migrate to return processing](https://shopify.dev/docs/apps/build/orders-fulfillment/returns-apps/migrate-to-return-processing)。

### 2.3 Adobe Commerce：RMA + Credit Memo

- **RMA** 允许顾客退换货并退款；适用于简单 / 分组 / 可配置 / 捆绑商品，**虚拟 / 可下载 / 礼品卡不可**；需在后台启用 RMA 配置【高】。
- RMA 状态覆盖「**授权（全 / 部分）→ 收货（全 / 部分）→ 批准 / 拒绝 → 已处理并关闭 / 已关闭 / 已拒绝 / 已拒绝**」完整链；授权后可创建退货发运【高】。
- 后台**代客建 Return Request** 需录：Return Reason、Item Condition、Resolution（换货 / 退款 / 商店余额）【高】。
- 退款以 **Credit Memo（销退折让单）** 为财务凭证【高】。
- 来源：[Returns](https://experienceleague.adobe.com/zh-hans/docs/commerce-admin/stores-sales/order-management/returns/returns)、[Credit memos](https://experienceleague.adobe.com/zh-hant/docs/commerce-admin/stores-sales/order-management/credit-memos/credit-memos)。

### 2.4 Oracle Retail Digital Commerce：Agent Console Process Returns

- 顾客与坐席均可发起退货；**只有含 Agent Supervisor 权限的角色**才能做退款金额调整与发起退款【高】。
- 系统区分**自动退款**（如信用卡原路）与**手工退款**（现金、第三方礼品卡）；当部分退货的应退金额大于应扣金额时，必须走手工退款【高】。
- 顾客自助退货默认在 storefront 开启：可退商品 → 订单历史 → 选行 / 数量 / 原因 → 提交 → 显示**唯一 return ID** 并发退货邮件指引【高】。
- **可退性**：订单须为 `Fulfilled`；数量 ≤ 可退量；多地址订单须选地址；`Calculate` 估退款（**税含在价内**，可改税但不影响退款额）；调 refund 方法金额时触发 `refundBalance` 接口给建议值（需人工复核）【高】。
- **不可退**：non-shippable 或 assetable 商品不可退；父项可配置但含不可退子项（service）时**父子都不可退**；**附加项（add-on，如延保 / 刻字）不可与主商品拆分退货**【高】。
- **Disposition reason**：仓库收货并在 Acknowledge Receipts 页标注；`Accepted` 回库；`Rejected` / `Rejected With Refund` / `Rejected Without Refund` 均不回库。原因字典经 Admin API `createReason` 维护【高】。
- **Return History** 展示历次退货请求号、外部 RMA 号与追踪号（若接入外部退货校验系统）、时间、数量、退款金额 / 状态 / 动作【高】。
- 与 OMS 集成：`Return Request Validation` webhook 判定行可退性并决定是否展示 Return 按钮；Store REST API 提供 Return Requests 端点【高】。
- 来源：[Process returns](https://docs.oracle.com/en/industries/retail/retail-digital-commerce-cloud-service/latest/agent/process-returns.htm)、[Integrate with an order management system](https://docs.oracle.com/en/industries/retail/retail-digital-commerce-cloud-service/latest/ccdev/integrate-order-management-system.htm)。

### 2.5 Salesforce B2C Commerce + Order Management：授权在商务侧，退款在 SOM

- **B2C Commerce 侧**：`dw.order.Return` 是实物退货，含 1..n `ReturnItem`，关联一个 `ReturnCase` 与 `ReturnCaseItem`；状态 `NEW` / `COMPLETED`，`COMPLETED` 是退款前置【高】。
- **Storefront（PWA Kit 3.16+ / 3.19+）**：注册顾客可管理 SOM 订单（Track Shipment / Cancel Order / Return Items）；未履约订单可**整单取消**（要求每行可取消）；履约后退货弹层选行 / 数量 / 原因（原因来自 SOM，不硬编码）；提交后订单徽标反映部分 / 退货进度【高】。
- **退款由 SOM 处理**，B2C Commerce / PWA Kit 不退款；退货退款**只在实物退回后自动发生**：shopper 请求退货 → `create-return-order` 在 SOM 建 return order → 实物退回后手动在 SOM UI 或 API 关闭 return order → close 触发 `EnsureRefunds` 调 PSP → 生成 credit memo；取消单同样自动退款【高】。
- SCAPI 端点：`returnOmsOrder` / `cancelOmsOrder`；订单数据字段 `omsData`【高】。
- **ReturnOrder** 对象由 Field Service / Order Management 启用，语义覆盖退货、维修、技师车尾库存回库、供应商退回等【高】。
- 来源：[dw.order.Return](https://developer.salesforce.com/docs/commerce/b2c-commerce/references/b2c-script-api/dw.order.Return.html)、[Order management](https://developer.salesforce.com/docs/commerce/commerce-api/guide/order-mgmt.html)、[ReturnOrder](https://developer.salesforce.com/docs/atlas.en-us.262.0.object_reference.meta/object_reference/sforce_api_objects_returnorder.htm)。

### 2.6 抖店 / 千牛：国内平台电商的售后工作台

- 售后单在【抖店后台 - 售后 - 售后工作台】或【抖店 APP - 售后 - 售后管理 - 待商家处理】处理；可按**售后类型**与**审核节点**筛选，支持快捷筛选与**批量同意**，可按订单号 / 售后单号 / 物流单号 / 收货人 / 手机号过滤【高】。
- **时限刚性**：拒绝买家退货申请须在消费者申请后 **36 小时内**处理，拒绝会自动发起协商；已发货退款同样 36 小时时限，可选直接退款 / 协商修改售后 / 快递拦截并退款 / 同意拒签后退款 / 拒绝退款（原路自动退款）【高】。
- **协商**：售后理由填错可经协商工具邀请消费者修改原因 / 金额 / 类型，经飞鸽或平台提示通知；仲裁协商期可协商或上传举证；平台争议处理有总则、举证与仲裁【高】。
- **换货规则**：换货申请**自动扣减库存**，修改或状态变更同步扣减 / 回补库存；预售换货有发货时效要求【高】。
- 来源：[售后工作台](https://school.jinritemai.com/doudian/web/knowledge/kJVAfrRK2Brd)、[售后工作台操作说明](https://school.jinritemai.com/doudian/wap/article/101785)、[拒绝买家退货申请](https://school.jinritemai.com/doudian/web/knowledge/kJVAgQbEFxg9)、[已发货退款](https://school.jinritemai.com/doudian/web/knowledge/kJNWhHtsdJzU)、[售后争议处理总则](https://school.jinritemai.com/doudian/wap/articlev0/101834)、[仲裁中的订单](https://school.jinritemai.com/doudian/web/knowledge/kHc6agRpABJu)、[售后理由填错](https://school.jinritemai.com/doudian/wap/knowledge/kJVAfQuCxX2y)、[换货规则修订](https://school.jinritemai.com/doudian/wap/articlev0/aJpYcVKDZ2Qm)。
- 千牛开放平台文档：**千牛售后服务平台**由退款处理、任务管理、智能报表、售后设置 / 自动化退款四大模块组成，已与千牛客户端客户服务平台打通【中】；千牛分流按分流帐号、分组亮灯检测【中】。来源：[千牛售后服务平台](https://open.alitrip.com/docs/doc.htm?docType=1&articleId=105730)、[千牛分流](https://jaq-doc.alibaba.com/docs/doc.htm?treeId=1&articleId=103486)。

### 2.7 共性提炼（可直接做规则）

1. **可退性预判**：订单状态（Fulfilled / Partially Fulfilled）+ 行可退量 + 品类可退 + 附加项绑定 + 时间窗口；不通过时给**明确拒绝码**（对齐全渠道 `AFTER_SALE_WINDOW_EXPIRED`）。
2. **退货三段**：授权（给退货号 / 面单 / 指引）→ 收货（收货确认 + disposition reason）→ 退款 / 换货（单 / 多支付；原路 / 离线 / 手工）；库存只在 `Accepted` 回补。
3. **取消与退货分治**：未发货走取消（整单 / 行，自动退款），已发货走退货。
4. **金额口径**：退款金额 = 行实付分摊 − 已退 − 手续费（可配）+ 税处理；需**预估接口**供顾客与客服在前端展示，且执行侧为唯一真值。
5. **时限与仲裁**：平台售后带 `platform_deadline_at` 与 `arbitration_status`；超时自动流转进 `task`，协商 / 举证 / 仲裁各有状态与材料。

---

## 3. 客服工作台 / 全渠道接待 / 知识 / SLO

### 3.1 海外三件套

| 平台 | 工单 / 会话承载 | 工单内看单与动作 | 路由 / 队列 | 知识 | SLO / 质量 | 关键点 |
|---|---|---|---|---|---|---|
| **Salesforce Service Cloud** | Case / Work Order / Case Line | 自定义 Console 布局与动作（经 Flow / API 调订单与退款） | **Omni-Channel**：Service Channel 把 case / lead / SOS / 自定义对象变成 work item，从队列实时路由；路由模型 Least Active / Most Available；支持 email / phone / social / community / chat | Knowledge：文章库、内部 / 外部渠道发布、可从 case / work order 经生成式 AI 起草、相似文章检查 | **Entitlement** 判客户是否有资格获得支持；**Entitlement Process** = 里程碑时间线；**Milestone**（First Response / Resolution Time）+ 超时 / 完成触发动作（邮件告警 / 改字段 / 升级）；**Service Contract** 覆盖保修 / 订阅 / 维护并限定产品；Case Escalation Rules | 「资格（Entitlement）+ 承诺（Milestone）+ 路由（Omni-Channel）+ 知识」四件套，是唯一把售后资格与工单 SLA 统一建模的厂商 |
| **Zendesk** | Ticket + 多渠收件箱 | 工单编辑器侧栏 **Shopify app** 直接查看订单并**直接退款**（未履约 / 部分 / 已履约均可退） | 组 / 队列 / 触发器 | Guide（帮助中心） | SLA 政策（响应 / 解决目标、指标与达标 / 违约徽章、日程）；Macro 宏 = 坐席快捷动作；CSAT 问卷 / 评分 | 「工单即工作台」：不离开工单完成退款 / 换货 / 查商品 |
| **Gorgias** | 电商专用 Helpdesk ticket，统一 inbox（email / chat / SMS / Instagram / Messenger / WhatsApp） | **工单侧栏**看订单 / 客户 / 商品；工单内**创建 / 复制 / 编辑 / 退款 / 取消订单**、发折扣码；AI Agent 可执行 tracking / returns / refunds / cancellations / order edits / subscriptions 动作 | 规则 / 自动化 | 基于店铺数据 / 政策 / 语调的政策知识 | resolution / CSAT / revenue 统计；AI 规则 | 电商场景最深：政策 + 订单 + 动作都在票据内 |

来源：[Service Cloud Entitlements 指南 (PDF)](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/salesforce_entitlements_implementation_guide.pdf)、[Omni-Channel Presence 管理员指南 (PDF)](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/service_presence_administrators.pdf)、[Knowledge](https://help.salesforce.com/s/articleView?id=knowledge_whatis&language=en_US)、[Case Escalation](https://developer.salesforce.com/files/accessibility/service_lex/service_lex_case_manage/index.html)、[Zendesk SLA / Macro / CSAT](https://support.zendesk.com/hc/zh-cn/sections/4405298896282-衡量成功)、[Zendesk Shopify 整合](https://support.zendesk.com/hc/zh-cn/articles/4408837984026-在-Support-和-Chat-中使用Shopify整合)、[Zendesk Agent Workspace 用例](https://developer.zendesk.com/documentation/apps/build-an-app/empowering-support-agents-to-resolve-customer-complaints/)、[Gorgias 电商 Shopify](https://www.gorgias.com/ecommerce/shopify)、[Gorgias Shopify Helpdesk](https://apps.shopify.com/helpdesk)、[Gorgias LLM Info](https://www.gorgias.com/llm-info)。

### 3.2 国内：飞鸽与千牛

- **飞鸽（抖音电商）**：会话区支持星标 / 拉黑举报 / **转接客服** / 关闭会话；转接对象含在线 / 小休客服与分组，按**饱和程度排序**；会话右侧工作台对应订单可**代客申售后**（填信息提交）；客服 Agent（火山引擎飞鸽版）覆盖售前 / 售中 / 售后，支持商家级定制【中（官方学习中心）/ 中（云文档）】。来源：[飞鸽客服系统使用说明](https://school.jinritemai.com/doudian/web/articlev0/aJQJpwL4w2GA)、[代客申售后](https://school.jinritemai.com/doudian/web/knowledge/kJX5Ra6aoCJz)、[火山引擎客服 Agent 飞鸽版](https://www.volcengine.com/docs/85800/1731186)。
- **千牛（淘宝 / 天猫）**：客户服务平台（接待、分流、转接、亮灯）与**售后服务平台**（退款处理、任务管理、智能报表、售后设置 / 自动化退款）打通【中】。

### 3.3 客服能力五段（用于对照本项目底座）

| 段 | 能力 | 海外标杆 | 国内标杆 | 我方现状 |
|---|---|---|---|---|
| ① 受理 | 建单、渠道、分类、优先级、请求人 | Case / Ticket | 飞鸽会话 → 工单；千牛接待 | ✅ `case` + `case_type(config)` + `case.channel` + `HelpdeskService.open_ticket` |
| ② 会话 | 消息线程、内外可见性、首响 | Case Feed / Email / Chat | 飞鸽实时会话（排队 / 转接 / 饱和排序） | 🟡 `case_message(PUBLIC/INTERNAL)` + 首响时间戳 + `scan_sla`；**无实时 IM / 排队 / 转接**（D-B6-10 明确一期不做） |
| ③ 路由与分派 | 队列、认领、指派、升级 | Omni-Channel（channel → queue → agent，Least Active / Most Available） | 飞鸽转接 / 分组 / 饱和排序；千牛分流亮灯 | 🟡 `HelpdeskService.claim / assign / escalate`（手工 + 规则），**无实时在线路由与饱和模型** |
| ④ 知识 | 文章库、分类映射、反馈、关联 | Knowledge（AI 起草、相似文章） | 飞鸽知识库（第三方描述，低） | ✅ `kb_article` + `kb_article_feedback` + `KbArticleService`（sensitivity 前置过滤；AI 就绪字段；一期不做 AI 生成） |
| ⑤ 质量 | 首响 / 解决 SLA、CSAT、宏、统计 | Milestone + 告警 / 升级动作；Zendesk SLA + Macro + CSAT | 千牛智能报表；飞鸽统计 | 🟡 `case.due_at / first_response_due_at` + `scan_sla` + `csat_*`；`sla_milestone`（服务域）存在但未与 case 统一；**无 Macro 模板库 UI、无坐席统计报表** |
| ⑥ 工作台动作 | 工单内侧栏看单 + 委托动作 | Zendesk Shopify app / Gorgias 侧栏 | 飞鸽代申售后；千牛售后平台 | ❌ 无 `case` ↔ 订单 / 售后单读模型；无委托动作（`C-E-4` 仍写 `audit_logs`）；无前端售后工作台（TODOS G-07） |

---

## 4. 客服 ↔ 售后执行的接缝原则

1. **只有执行侧写事实**（沿用 B2C `G-CA-3` / 全渠道 `O-GEN-3`）：工单 / 售后 case 只能「申请、引用、回执」，不得直写订单状态、退款金额、库存。
2. **工单内看单是读模型**：`omni_order_view` + `channel_after_sale` + 退货单 / 退款记录投影到工单详情侧栏（只读、可重建、按 PII 脱敏）。
3. **动作分三类**：
   - **不需审批的委托动作**：代客发起退货申请 / 代客发起仅退款（进入 `omni_after_sale_service` 的预判与幂等键）；
   - **需审批的委托动作**：调价 / 超阈退款 / 手工退款（对齐 Oracle「仅 Agent Supervisor 调价 / 发起退款」→ 我方 `approval` / `tasks(type=approval)`）；
   - **仅记录动作**：协商、备注、举证上传、关闭 / 重开（写 `case` / `case_message` / `case_action` + `audit_logs`）。
4. **时限与平台规则进任务**：`channel_after_sale.platform_deadline_at` 与 `arbitration_status` 生成 `task`（含首响 / 处理截止），超时升级；超时未处理不伪造完成（`F-E-7`）。
5. **统一 case 类型**：平台售后来源 `case_type='omni_after_sale'`（已有）；客服咨询 / 投诉 / 催发货 / 改址走 `case_type.domain='ecommerce'` 或 `'omni'` 新类型（按 `case_type.config` 配 SLA / 关闭 / CSAT / 知识分类映射）。`C-E-4` 要求把 `after_sale_*` 的 `audit_logs` 状态投影迁到 `CaseService`，保留事件投影。

---

## 5. 与本项目对照

### 5.1 已有底座（可直接复用，勿重造）

| 能力 | 位置 | 复用方式 |
|---|---|---|
| 工单内核（建单 / 消息 / 首响 / 认领 / 分派 / 升级 / 解决 / 关闭 / 重开 / CSAT / SLA 扫描） | `meta/services/helpdesk.py`（B6-T2，域无关） | 新建 `case_type`（`domain=ecommerce` / `omni`，`config` 配 `allowed_actions / first_response_hours / close_after_days / reopen_days / csat_enabled / close_codes / kb_category / reply_templates / work_calendar`）即可复用；不建 `service_ticket` |
| 工单消息线程 | `case_message`（PUBLIC / INTERNAL） | 客服回复 / 内部备注；前端 `CaseMessageTimeline.vue` 已有 |
| 知识库与反馈 | `meta/services/kb_article_service.py`、`kb_article`、`kb_article_feedback` | 售后政策 / 退换规则 / 话术；`sensitivity` 检索前置过滤；AI 就绪字段已有 |
| 自助门户 | `/api/v1/self/help/*`、`HelpCenterView.vue` / `MyHelpCasesView.vue` / `HelpCaseDetailView.vue` | 通用自助帮助中心；顾客 / 员工可提交与查看公开消息 |
| 售后入口与执行编排 | `meta/services/omni_after_sale_service.py`、`case_executors/omni_after_sale.py`、`omni_after_sale_api.py` | 统一入口、`after_sale` 策略、执行单委托、退款端口注入 |
| 平台售后镜像 | `channel_after_sale`（v592，P2）、`channel_after_sale_service.py` / `_sync.py` / `_common.py` / `_bridge.py` | 只读镜像 + 幂等键 `(tenant_id, shop_id, external_after_sale_no)`；不变量 `G-CA-3` |
| 平台事件 | `channel_inbound_event`（`after_sale_push` / `refund_push` / `platform_message` 等）、`channel_order_raw` | 售后 / 退款 / 平台消息全部走适配器事件流 |
| 规则 | `order_processing_rule(rule_type='after_sale')` + `rule_hit_log` | 已有动作码：`allow_return / deny_return / route_return_location / refund_mode / require_inspection / allow_exchange / apply_return_fee / chargeback_deduction / early_refund_on_first_scan / assign_disposition` |
| 售后执行 | `sales_orders(return/exchange)`、`retail_returns`、`InventoryPostingService`、`SalesOrderRefundService` | 事实真源；按 `G-CA-3` / `O-GEN-3` 委托 |
| 任务与审批 | `tasks`、`approval`、`holds`、`audit_logs` | 时限 / 仲裁 / 升级 / 超阈退款审批 |
| 服务域类似物 | `sla_milestone`、`sla_coverage`、`service_event` | 可参考 Milestone 建模；**不直接混用**到 commerce 工单（口径不同，见 §7 Q5） |

### 5.2 缺口清单

| # | 缺口 | 现状 | 影响 | 建议优先级 |
|---|---|---|---|---|
| F-C1 | **可退性预判查询**（订单 Fulfilled / 行可退量 / 品类不可退 / 附加项绑定 / 时间窗 / 不可退原因码） | 无独立接口；规则散在 `after_sale` 动作 | 顾客自助、客服代申、平台镜像三处都会重复判断或漏判 | P0 |
| F-C2 | **退货子状态与 disposition reason** | `channel_after_sale.status` 只有粗粒度；缺 `authorized / in_transit / received / inspected / disposition` 与原因字典 | 库存回补与退款前置关系不可审计（Accepted vs Rejected With Refund） | P0 |
| F-C3 | **协商 / 举证 / 仲裁材料对象** | 仅 `arbitration_status` 字段 + `task` | 无法留痕「谁在何时提交了什么证据、协商改了什么」 | P0（平台场景） |
| F-C4 | **取消规则**（未发货整单 / 行取消、自动退款） | `after_sale` 规则只覆盖退货；`sales_orders` 取消语义未与售后规则统一 | 未发货取消与订单改址 / 改期混在 `order_processing_rule` 其他类型 | P1 |
| F-C5 | **预估退款读接口**（行实付分摊 − 已退 − 手续费 + 税） | 无 | 客服与顾客看不到「大概退多少」，执行时才发现不一致 | P1 |
| F-C6 | **客服工作台（后台 BO）**：工单队列（按类型 / 节点 / 时限）、工单详情侧栏读订单 / 售后单 / 退货物流、动作按钮（委托 + 审批 + 记录） | 无此页面（TODOS G-07；`case` 仅通用列表）；`C-E-4` case 状态仍写 `audit_logs` | 客服无法在一个界面回答「这单到哪了 / 能不能退 / 谁在管时限」 | P1 |
| F-C7 | **委托动作清单与阈值 / 审批**（全渠道 §5.2 操作矩阵） | benchmark 研究 G9 已标「缺可执行动作清单与阈值 / 审批」 | 客服要么不能动、要么绕过执行侧改数据 | P1 |
| F-C8 | **时限任务化**：`platform_deadline_at` / `platform_message` → `task`（36h 处理、首响、仲裁截止） | `task` 已有，但平台消息仅落 `channel_inbound_event`；缺自动建任务与升级 | 平台因超时判责、自动退款 | P1 |
| F-C9 | **case_type 域枚举与种子**：`case_type.domain` 需含 `ecommerce` / `omni` 的咨询 / 投诉 / 催发货 / 改址 / 售后咨询类型 | `case_types` 已有 `omni_after_sale`；其余未种 | 无法开单即按规则带 SLA / 关闭 / CSAT / 知识分类 | P1 |
| F-C10 | **工单 ↔ 售后 / 订单关联**：`case_link` 关联 `channel_after_sale` / `sales_orders` / `retail_returns` / `kb_article` | `case_link` 存在，未接 | 工单详情看不到来源单与执行单 | P1 |
| F-C11 | **坐席侧统计**（首响达标率、解决时长、CSAT 分布、按类型 / 店铺 / 坐席） | 无 | 无法管理客服质量 | P2 |
| F-C12 | **回复模板（Macro）/ 快捷动作** | `case_type.config.reply_templates` 已预留字段，未使用 | 客服重复手打 | P2 |
| F-C13 | **在线路由 / 排队 / 转接 / 饱和排序** | 明确不做实时 IM（D-B6-10 / D-E15 / D-R15） | 若接入平台客服（飞鸽 / 千牛）需外部通道 | P2 / 待裁决 Q1 |
| F-C14 | **AI 客服（知识问答 / 草稿 / 自动分类 / 退款建议）** | 知识库 AI 就绪（D-B6-16），一期不做 AI | 留字段与 contract，二期再做 | P2 / 待裁决 Q2 |
| F-C15 | **评价 / 口碑同步** | TODOS G-10 P2 | 与客服质量联动 | P2 |
| F-C16 | **entitlement（权益）** | 仅 `sla_coverage`；Fusion 研究已列 S11 | 电商场景优先度低（保修归服务域） | P2 / 可不动 |

---

## 6. 口径建议与分期

### 6.1 关于「不做客服 IM」的细化口径（建议写回全渠道 / 电商 spec）

- **不做**：自建实时 IM 引擎（WebSocket 会话、排队、在线状态、路由、机器人对话）、自建商家聊天入口。
- **做**：`case` + `case_message` 的**异步工单线程**（PUBLIC / INTERNAL）；平台咨询经 `channel_inbound_event(platform_message)` 落 `channel_message` 类镜像后可转为 case；工单内**只读看单 + 委托动作**；`/self/help` 顾客 / 员工自助提交。
- 这样「客服」能力闭环，但不与 D-E15 / D-R15 / D-B6-10 冲突。

### 6.2 分期

| 期 | 目标 | 内容 | 验收要点 |
|---|---|---|---|
| **P0 规则与数据契约** | 让「能不能退 / 退多少 / 货回不回库」可判定、可审计 | F-C1 可退性查询 + 拒绝码；F-C2 退货子状态 + disposition reason 字典；F-C3 协商 / 举证对象；`channel_after_sale` 字段补齐（幂等）；`omni_after_sale_service` 预判统一出口 | 直接查 DB 验证；拒绝码可枚举；`G-CA-3` 不破 |
| **P1 客服工作台** | 客服在一个页面完成「看单 → 判断 → 委托 → 留痕」 | F-C6 后台 BO 工单队列 + 详情侧栏读模型；F-C7 动作矩阵 + 阈值 / 审批；F-C8 时限任务；F-C9 case_type 种子；F-C10 `case_link`；F-C4 取消规则；F-C5 预估退款接口；`C-E-4` 迁 `CaseService` | 工单动作只产生委托 / 回执，不直写事实表；`audit_logs` 留痕 |
| **P2 质量与 AI** | 可度量、可辅助 | F-C11 坐席统计；F-C12 模板；F-C13 / F-C14 / F-C15 按 Q1 / Q2 裁决 | 指标只读可重建；AI 带引用与审批 |

---

## 7. 待裁决问题

| # | 问题 | 选项 / 建议 |
|---|---|---|
| Q1 | 平台客服通道（飞鸽 / 千牛）是否接入 | 建议 **P2 再决**：先做平台售后事件（已做）与 `platform_message` 落库 + 转 case 的最小路径，不做双向会话发送 |
| Q2 | 一期是否做 AI 客服 / 知识问答 | 建议跟随 D-B6-16：知识库先做政策对象，AI 二期做「草稿 + 引用 + 人工确认」 |
| Q3 | 固定「客服工作台」为独立 BO 菜单，还是 `case` 通用详情页加分区 | 建议独立只读视图（读模型），写操作仍走 `case` / 委托 API，避免两套 UI 状态 |
| Q4 | 「客服工单」与「售后 case（omni_after_sale）」是否合流 | 建议分类型、共内核：售后来客咨询用 `case_type` 区分，来源 `channel_after_sale` 的售后单仍以 `omni_after_sale` 为入口 |
| Q5 | 是否把 `sla_milestone` 用于客服工单 | 建议不混用：commerce 工单沿用 `case.due_at / first_response_due_at` + `HelpdeskService.scan_sla`；`sla_milestone` 保留服务域 |
| Q6 | 调价 / 手工退款审批阈值 | 建议按角色（对齐 Oracle Agent Supervisor）+ 金额比例双层阈值，走 `approval` / `tasks(type=approval)`；阈值参数化不硬编码 |
| Q7 | 退货面单 / 取件能力 | 复用全渠道 §0.25 v0.3 的 RMA / 退货物流 / 取件范围，不在 commerce 再造 |
| Q8 | 是否补齐 `entitlement`（保修 / 服务合同）到电商 | 建议归 Fusion 售后研究 S11，commerce 不单独立项 |

---

## 8. 官方来源与置信度

| # | 来源 | 链接 | 置信度 |
|---|---|---|---|
| 1 | Oracle Retail Digital Commerce — Process returns（Agent Console） | https://docs.oracle.com/en/industries/retail/retail-digital-commerce-cloud-service/latest/agent/process-returns.htm | 高 |
| 2 | Oracle Retail Digital Commerce — Integrate with an order management system | https://docs.oracle.com/en/industries/retail/retail-digital-commerce-cloud-service/latest/ccdev/integrate-order-management-system.htm | 高 |
| 3 | Adobe Commerce — Returns（RMA 状态 / 字段 / 代客建单） | https://experienceleague.adobe.com/zh-hans/docs/commerce-admin/stores-sales/order-management/returns/returns | 高 |
| 4 | Adobe Commerce — Credit memos | https://experienceleague.adobe.com/zh-hant/docs/commerce-admin/stores-sales/order-management/credit-memos/credit-memos | 高 |
| 5 | Shopify Help — Returns and exchanges | https://help.shopify.com/en/manual/fulfillment/managing-orders/returns | 高 |
| 6 | Shopify Help — Return rules | https://help.shopify.com/en/manual/fulfillment/managing-orders/returns/return-rules | 高 |
| 7 | Shopify Developers — Returns in Customer Accounts API | https://shopify.dev/changelog/returns-now-supported-in-customer-accounts-api | 高 |
| 8 | Shopify Developers — Migrate to return processing | https://shopify.dev/docs/apps/build/orders-fulfillment/returns-apps/migrate-to-return-processing | 高 |
| 9 | Salesforce B2C Commerce — dw.order.Return | https://developer.salesforce.com/docs/commerce/b2c-commerce/references/b2c-script-api/dw.order.Return.html | 高 |
| 10 | Salesforce — Order management（SOM 退货 / 取消 / 退款） | https://developer.salesforce.com/docs/commerce/commerce-api/guide/order-mgmt.html | 高 |
| 11 | Salesforce — ReturnOrder 对象 | https://developer.salesforce.com/docs/atlas.en-us.262.0.object_reference.meta/object_reference/sforce_api_objects_returnorder.htm | 高 |
| 12 | Salesforce — Entitlements Implementation Guide (PDF) | https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/salesforce_entitlements_implementation_guide.pdf | 高 |
| 13 | Salesforce — Omni-Channel Presence 管理员指南 (PDF) | https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/service_presence_administrators.pdf | 高 |
| 14 | Salesforce Help — What is Knowledge | https://help.salesforce.com/s/articleView?id=knowledge_whatis&language=en_US | 高 |
| 15 | Salesforce — Case Escalation | https://developer.salesforce.com/files/accessibility/service_lex/service_lex_case_manage/index.html | 高 |
| 16 | Gorgias — Ecommerce for Shopify | https://www.gorgias.com/ecommerce/shopify | 中 |
| 17 | Gorgias — Shopify Helpdesk app | https://apps.shopify.com/helpdesk | 中 |
| 18 | Gorgias — LLM Info | https://www.gorgias.com/llm-info | 中 |
| 19 | Zendesk Help — SLA / Macro / CSAT | https://support.zendesk.com/hc/zh-cn/sections/4405298896282-衡量成功 | 高 |
| 20 | Zendesk Help — Shopify 整合 | https://support.zendesk.com/hc/zh-cn/articles/4408837984026-在-Support-和-Chat-中使用Shopify整合 | 高 |
| 21 | Zendesk Developers — Agent Workspace 用例 | https://developer.zendesk.com/documentation/apps/build-an-app/empowering-support-agents-to-resolve-customer-complaints/ | 中 |
| 22 | 抖店 — 售后工作台 | https://school.jinritemai.com/doudian/web/knowledge/kJVAfrRK2Brd | 高 |
| 23 | 抖店 — 售后工作台操作说明 | https://school.jinritemai.com/doudian/wap/article/101785 | 高 |
| 24 | 抖店 — 拒绝买家退货申请（36h） | https://school.jinritemai.com/doudian/web/knowledge/kJVAgQbEFxg9 | 高 |
| 25 | 抖店 — 已发货退款（36h） | https://school.jinritemai.com/doudian/web/knowledge/kJNWhHtsdJzU | 高 |
| 26 | 抖店 — 售后争议处理总则 | https://school.jinritemai.com/doudian/wap/articlev0/101834 | 高 |
| 27 | 抖店 — 仲裁中的订单 | https://school.jinritemai.com/doudian/web/knowledge/kHc6agRpABJu | 高 |
| 28 | 抖店 — 售后理由填错（协商工具） | https://school.jinritemai.com/doudian/wap/knowledge/kJVAfQuCxX2y | 高 |
| 29 | 抖店 — 换货规则修订（库存联动） | https://school.jinritemai.com/doudian/wap/articlev0/aJpYcVKDZ2Qm | 高 |
| 30 | 抖店 — 飞鸽客服系统使用说明 | https://school.jinritemai.com/doudian/web/articlev0/aJQJpwL4w2GA | 高 |
| 31 | 抖店 — 飞鸽代客申售后 | https://school.jinritemai.com/doudian/web/knowledge/kJX5Ra6aoCJz | 高 |
| 32 | 火山引擎 — 客服 Agent 飞鸽版 | https://www.volcengine.com/docs/85800/1731186 | 中 |
| 33 | 千牛 — 售后服务平台（开放平台文档） | https://open.alitrip.com/docs/doc.htm?docType=1&articleId=105730 | 中 |
| 34 | 千牛 — 分流 | https://jaq-doc.alibaba.com/docs/doc.htm?treeId=1&articleId=103486 | 中 |

> 说明：① 海外平台（Oracle / Adobe / Shopify / Salesforce）的售后对象、状态、权限均来自官方开发者或管理员文档，标「高」；Gorgias 与 Zendesk 的集成能力来自其帮助中心 / 应用商店介绍页，标「中」。② 国内平台以抖店（抖音电商学习中心）官方文档为主，属「高」；千牛来自开放平台文档，标「中」；火山引擎为第三方云文档，标「中」。③ 本项目现状均取自仓库内 `docs/specs/` 与 `meta/services` / `meta/schemas` 实证（`helpdesk.py`、`kb_article_service.py`、`case_message.yaml`、`channel_after_sale.yaml`、`omni_after_sale_service.py`、`src/views/self/HelpCenterView.vue` 等）。④ 延伸阅读：[research-retail-returns-2026-12-15.md](research-retail-returns-2026-12-15.md)、[research-fusion-after-sales-service-2026-12-17.md](research-fusion-after-sales-service-2026-12-17.md)、[research-omnichannel-b2c-benchmark-gap-2026-12-15.md](research-omnichannel-b2c-benchmark-gap-2026-12-15.md)。
