# Oracle Fusion Cloud 客户关系管理（CRM）研究报告

> 研究对象：Oracle Fusion Cloud Customer Experience（CX）套件，包括 Sales、Service、Marketing、CPQ、Field Service、Unity Data Platform（CDP），以及 26C/26D 的 Agentic Applications 与 Fusion Claw。
> 资料基准：Oracle 官方文档 25D–26D、Oracle CX 官方博客（2026-08、2026-10）、Oracle 新闻稿（2026-04-09）、Oracle 产品页；少量 11g 文档仅作跨版本参考并在文中标注。
> 说明：本文区分"可溯源的官方事实"与"分析建议"，第 10 节为基于本项目现状的分析，第 11 节列出资料缺口。

---

## 1. 结论先行

1. **Fusion CRM 的产品名是 "Oracle Fusion Cloud Customer Experience（CX）"，不是 "Fusion CRM"**。官方定义是"帮助组织管理销售、服务与营销流程的 AI 驱动应用套件"[cite:3]。
2. **CX 由多条产品线组成**：Sales（含 CPQ、订阅与续约）、Service（含 Knowledge、Omnichannel、Field Service）、Marketing（Campaign、Segmentation、Responsys/Eloqua）、Unity Data Platform（CDP）[cite:3][cite:4][cite:12][cite:17][cite:18]。
3. **CRM 与 ERP 共享 Fusion 底座，但不是同一套对象**：客户身份以 Party 为锚；销售侧用 Sales Account（sell-to 实体），财务侧用 Customer Account（bill-to/ship-to），通过显式转换/关联衔接[cite:22][cite:23][cite:11]。
4. **销售主线是 Lead → Opportunity → Quote → Order → Subscription/Renewal**：线索可转化或退役；商机挂 Sales Account、联系人角色与收入行；报价经 CPQ 流入 Order Management、Project 与 Revenue Management[cite:10][cite:8][cite:20][cite:4]。
5. **区域与配额是销售治理的核心配置**：Territory 按维度匹配商机收入行并分配负责人/成员；Sales Team 与 Territory 成员共同决定账户访问级别[cite:7][cite:9]。
6. **服务主线是 Service Request → 解决/升级 → 知识沉淀**：服务请求有 Waiting 等状态，支持邮件、Digital Customer Service、REST/Import 多通道更新；知识文章可由服务请求一键生成[cite:14][cite:15][cite:16]。
7. **营销主线是 Campaign → Segment → 多渠道触达 → Lead 回流**：Campaign 与 Campaign Member 是标准对象；Responsys 负责邮件/移动/SMS/推送编排；Unity 提供统一画像与身份解析[cite:6][cite:17][cite:18]。
8. **2026 年的方向是 Agentic CRM**：2026-04 发布五个 CX Agentic Applications（Contract Compliance、Cross-Sell Program、Marketing Command Center、Sales Command Center、Service Manager Workspace）；26D 进一步引入 Fusion Claw 与 Territory Growth Plan、Quoting Experience、Service Execution Workspace 等[cite:3][cite:1]。
9. **对自建平台的启示**：若当前定位是 ERP 交易域，不应复制完整 CX；需要时以"轻量 CRM 最小集"（Account/Contact/Activity/Opportunity/Quote）复用现有 party/customer_account，报价之后的订单、价格、库存仍留在 ERP。

---

## 2. CRM 在 Fusion 中的定位与套件边界

Oracle 对 CX 的官方定义：提供一套 AI 驱动的应用，帮助组织管理**销售、服务与营销**流程，赢得业务、建立更强的客户关系并改善客户体验[cite:3]；Fusion Applications 总览也把销售、服务、营销列为 AI Agent 协作的端到端场景[cite:25]。产品页进一步把 CX 描述为从营销获客到销售（报价、订单、续约）再到服务（自助、坐席工作台、现场服务）的连续链路[cite:4][cite:17]。

| 产品线 | 主要能力 | 关键对象/能力 |
|---|---|---|
| Sales | 线索、商机、区域、配额、预测、销售团队、CPQ、订阅与续约、激励薪酬 | Lead、Opportunity、Sales Account、Contact、Territory、Quote、Subscription[cite:10][cite:8][cite:7][cite:5] |
| Service | 服务请求、知识、数字客户服务、全渠道、现场服务、服务物流 | Service Request、Knowledge Article、Work Order、Install Base[cite:14][cite:15][cite:16][cite:13] |
| Marketing | 活动、细分、邮件/移动编排、线索回流 | Campaign、Campaign Member、Segment、Responsys/Eloqua[cite:6][cite:17] |
| CPQ | 配置、定价、报价；与订单、项目、收入管理集成 | Quote、Product Configuration、Price[cite:5][cite:20] |
| Unity Data Platform | 身份解析、统一画像、受众与激活 | Unified Profile、Identity Resolution[cite:18][cite:24] |
| Agentic Applications | 跨销售/服务/营销的 Agent 与工作台 | Sales Command Center、Service Manager Workspace 等[cite:3] |

需要强调：**"CRM"不是单一数据库**。同一个客户在营销、销售、服务、财务中可能是不同对象视图；Fusion 用 Party 作为身份锚，用各域账户/角色对象承载业务关系。

---

## 3. 客户与关系对象模型

### 3.1 Party → Account → Contact

Fusion 的客户模型沿用 Trading Community Architecture（TCA）[cite:22]：

- **Party**：能与其他 party 建立业务关系的实体（组织或个人），独立于任何具体业务关系存在；
- **Customer Account**：party 与我方之间业务关系的属性集合，承载条款与条件；同一 party 可有多个账户；
- **Sales Account**：客户内部的一个特定 sell-to 实体，线索与商机挂在 Sales Account 上；每个 Sales Account 只有一个 sell-to 地址，通常由销售团队管理[cite:23]；
- **Contact**：代表 party 或账户沟通的人，可挂在账户级或站点级；
- **Relationship**：party 在另一 party 上下文中的角色（子公司、合作伙伴、员工、联系人等）。

### 3.2 销售账户与财务客户账户是两套视图

CX Sales 的 REST API 同时提供 `Convert a Prospect to an Account`、`Convert a buying customer into sales account`、`Get information about financial customers` 等用例[cite:11]。这说明：

- 潜在客户（Prospect）可以转为销售账户；
- 已有财务客户可以转为销售账户；
- 销售账户与财务客户账户之间不是自动同步，而是显式转换/关联。

因此集成设计里必须明确"以哪一侧为主数据源"，并约定转换触发条件与回写范围。

### 3.3 联系人角色与购买组

商机上的联系人可以标注角色、亲和度（affinity）与影响力（influence），并可指定一个主联系人[cite:8]。26C 进一步引入 Buying Group Definition Agent，持续识别与产品或采购动作相关的干系人[cite:2]。这说明 B2B 销售不是"一个联系人"，而是"购买组 + 角色"。

---

## 4. 销售域

### 4.1 主线流程

```text
Lead（线索）
  ├─ Retire（退役）
  └─ Convert → Opportunity（商机）
                  ├─ 关联 Sales Account / Contact / Sales Team
                  ├─ 收入行（Revenue Line）→ Territory 分配
                  ├─ Quote（CPQ：配置、定价、审批）
                  └─ Order（Order Management）→ 发票/收入 → Subscription/Renewal
```

### 4.2 线索

线索的生命周期在转化为商机或退役时结束；转化会基于线索信息创建商机，线索状态置为 Converted[cite:10]。转化时可按公司配置决定：转化人成为商机主销售团队成员、保留原线索上的客户引用、复制线索团队成员、按区域分配商机[cite:10]。

### 4.3 商机

商机可关联：

- **Sales Account**：交易客户；
- **Opportunity Owner**：创建人自动成为负责人并拥有完全访问权；
- **Contacts**：可指定角色、亲和度、影响力，且只有一个主联系人；
- **收入行**：按产品、数量、价格、日期拆分，是区域分配与预测的粒度[cite:8]。

### 4.4 区域、销售团队与访问控制

Territory 按维度（如产品、账户地址）匹配商机收入行；区域负责人可按配置成为商机团队的所有者或成员[cite:7]。Sales Account 的访问级别由 Sales Team 与 Territory 成员共同决定：内部区域所有者完全访问、内部区域成员可编辑、合作伙伴区域成员只读[cite:9]（跨版本参考）。

### 4.5 预测、配额与激励

Sales 产品线包含预测与配额管理；26D 的 Agentic Plan Builder for Incentive Compensation 支持从上传的激励计划生成初始配置，并在 26D 支持对既有计划做自然语言修改与多步变更建议[cite:1][cite:4]。

### 4.6 报价与订单

CPQ 负责配置、定价、报价；报价审批后可自动创建 Order Management 销售订单、Project 项目与预算，并调度到 Revenue Management[cite:20]。26D 的 Unified Sales Flow 进一步打通 Opportunity → Quote → Order：商机产品带入报价、合同条款进入提案、受支持的 quote-to-order 流程保留产品结构与谈定价格；订阅续约报价可从 Subscription Management 生成到 CPQ[cite:1]。

---

## 5. 服务域

### 5.1 服务请求

服务请求（Service Request）是服务域的核心工单对象，支持多渠道更新：客户邮件、Digital Customer Service 自助、坐席手工、REST 或 Import；坐席在需要客户补充信息时可把状态置为 Waiting[cite:14]。

### 5.2 知识管理

Knowledge Management 支持从服务请求生成知识文章草稿，坐席补充后发布；Redwood 体验下有独立的使用指南与 REST API[cite:15]。知识库是"解决一次、复用多次"的沉淀层，与工单状态机解耦。

### 5.3 全渠道与数字客户服务

Omnichannel / Digital Engagement Channels 提供聊天、实时看板、弹性伸缩与统一管理入口；Digital Customer Service 允许客户自助更新请求[cite:16][cite:14]。

### 5.4 现场服务

Field Service 处理需要上门的工作：工单可包含客户联系人、工作类型、地址等信息；Work Order 可来自安装、标准维护或维修请求[cite:13]。26D 的 Strategic Field Demand Planning 用 Fusion Claw 预测未来工作量、对比合格资源，并在缺口时评估调人、改排班、培训或外包等方案[cite:1]。

### 5.5 与资产/订阅的关系

服务侧以 Install Base（客户资产）为对象，资产状态 Active/Expired，通过结束日期退出；服务请求、维保与续约都挂在资产/订阅上下文上。该部分与《客户生命周期管理》报告第 6 节一致，此处不重复。

---

## 6. 营销域

### 6.1 活动与成员

Sales 实现参考中明确存在 **Sales Leads、Marketing Campaigns and Campaign Members、Marketing Cloud Data、Digital Profile and Interaction Data** 等可扩展对象[cite:6]。Campaign 与 Campaign Member 是营销到销售线索回流的标准载体。

### 6.2 细分与多渠道编排

Oracle Fusion Marketing 的定位是"从活动执行转向 Agentic 增长编排"：统一客户与企业数据、营销编排、AI Agent 与 Agentic 应用；Responsys 负责邮件、移动、SMS、推送等渠道，支持 AI 辅助细分、预测性定向、事件触发旅程与内容/优惠/时机优化[cite:17]。

### 6.3 Unity Data Platform（CDP）

Unity 统一客户、账户、购买组、行为、产品与交易数据，做身份解析（确定性/概率匹配、去重、提升规则、画像治理），形成 living profile；它不只统一营销数据，还拼接 ERP、财务、供应链数据[cite:18]。2026 年 Oracle 被 Gartner 评为 CDP 领导者，官方强调其"把行为信号与订单、续约、用量、服务历史结合"[cite:24]。

### 6.4 营销 Agentic 能力

Marketing Command Center 帮助营销团队基于统一企业信号识别收入机会、排序目标细分、启动下一个增长项目[cite:3]；26C/26D 进一步把营销活动上下文带入销售经理的优先事项视图[cite:2][cite:1]。

---

## 7. 端到端主线与跨域交接

### 7.1 Lead-to-Cash

```text
Marketing Campaign → Lead → Opportunity → Quote（CPQ）
  → Order（Order Management）→ Fulfillment/Billing → Revenue
  → Subscription → Renewal / Amendment / Termination
```

关键交接点：

| 交接 | 载体 | 风险 |
|---|---|---|
| 营销 → 销售 | Campaign Member / Lead | 线索重复、归属冲突 |
| 销售 → 报价 | Opportunity 产品行 → Quote | 产品/价格版本不一致 |
| 报价 → 订单 | CPQ Quote → Order Management | 配置与价格丢失、审批绕过 |
| 订单 → 收入 | Order → Revenue Management | 收入规则与订单条款不一致 |
| 订单 → 订阅 | Order → Subscription | 续约/修订/终止未闭环 |
| 销售/服务 → 客户主数据 | Sales Account / Customer Account | 双主数据、合并后引用断裂 |

### 7.2 Issue-to-Resolution

```text
客户渠道（邮件/聊天/自助）→ Service Request → 分派/升级
  → 知识推荐/文章沉淀 → 解决 →（现场服务 Work Order）→ 回访/改进
```

26D 的 Service Execution Workspace 把"自动化转人工"的上下文（为什么转人工、已发生什么、建议响应、相关知识）集中到坐席工作台；Service Health Check 则从服务请求、交互、知识与自动化结果中分析服务性能问题的根因[cite:1]。

---

## 8. Agentic CRM（2026）

### 8.1 五个 CX Agentic Applications（2026-04）

官方新闻稿列出五个应用[cite:3]：

1. **Contract Compliance Workspace**：语义分析合同，识别政策偏差与风险，提出下一步；
2. **Cross-Sell Program Workspace**：把被动营销转为持续扩展收入；
3. **Marketing Command Center**：基于统一信号排序细分与增长项目；
4. **Sales Command Center**：持续监控、风险分析与 next-best-action；
5. **Service Manager Workspace**：监控服务运营，暴露升级、客户风险与服务绩效。

这些应用运行在 Fusion 安全框架内，可自主推进常规工作、把例外与需要人判断的决策上浮；配套 Oracle AI Agent Studio 与 Agentic Applications Builder，支持可观测性、ROI 度量与安全控制[cite:3]。

### 8.2 26D 的增量

26D 被官方描述为"planned release"，重点是把 Agentic 体验扩展到增长、收入与留存[cite:1]；Oracle 的 26D roadmap 也确认 CX 新 Agent 覆盖续约报价、服务请求、高管简报与销售活动指导[cite:21]：

- **Account Territory Growth Plan（Fusion Claw）**：分析区域覆盖、销售打法、管道、购买组参与、产品空白、市场信号、续约与服务风险，产出排序后的增长计划与证据；
- **Sales Command Center 增强**：区域摘要与区域级优先事项，经理可在 Priority Actions 中直接启动 Fusion Claw 结果；
- **Sales Play Creation & Connected Context**：SharePoint 连接器把销售打法、行业、产品指导带入 Sales Orchestration；
- **Executive Briefing Document**：研究会话与情绪、公司新闻、产品足迹与续约、收入潜力、账户层级，生成可编辑的 PPT 简报；
- **Quoting Experience**：报价准备进入销售日常工作区；
- **Unified Sales Flow**：Opportunity → Quote → Order 贯通，续约报价从 Subscription Management 生成到 CPQ；
- **Service Execution Workspace / Service Health Check / Strategic Field Demand Planning**：服务上下文交接、根因改进、现场人力规划；
- **Agentic Plan Builder for Incentive Compensation**：自然语言修改激励计划配置。

### 8.3 26C 的信号底座

26C 已建立"客户信号 → 受治理动作"的模式：客户、产品、互动、服务、用量、商务六类信号；Marketing Command Center、Renewal/Cross-Sell Program Workspaces、Buying Group Definition Agent、Customer Insights Advisor、Sales Command Center Account Workspace[cite:2]。

---

## 9. 实施与集成面

| 维度 | 公开可见能力 | 来源 |
|---|---|---|
| 对象扩展 | Sales Lead、Campaign、Campaign Member、Marketing Cloud Data、Digital Profile 等可扩展 | [cite:6] |
| 区域配置 | Territory 维度匹配、收入行分配、区域成员访问级别 | [cite:7][cite:9] |
| 报价到订单 | CPQ → Order Management / Project / Revenue Management | [cite:20] |
| 订阅续约 | Subscription Management → CPQ 续约报价；修订/终止 | [cite:1] |
| 服务多渠道 | 邮件、Digital Customer Service、REST、Import 更新服务请求 | [cite:14] |
| 知识 | 从服务请求生成文章；Redwood 知识管理 REST API | [cite:15] |
| 全渠道 | 聊天、实时看板、弹性伸缩、统一管理 | [cite:16] |
| 现场服务 | 通用工单、客户/地址/工作类型；26D 人力需求规划 | [cite:13][cite:1] |
| 数据平台 | Unity 身份解析、画像治理、受众激活 | [cite:18][cite:24] |
| AI 治理 | 权限、审批层级、guardrails、可观测性、ROI 度量 | [cite:3] |

实施层面需要提前决策的点：

1. **主数据归属**：Party/Customer Account 由 ERP 还是 CX 维护？Sales Account 谁创建、何时转换？
2. **区域与配额模型**：按产品、行业、地域还是混合维度？区域调整是否影响历史商机归属？
3. **报价边界**：CPQ 管配置与定价，ERP 管价格表、折扣政策、库存与履约；两者必须有单一事实源。
4. **服务与资产的衔接**：服务请求是否必须关联 Install Base/订阅？ entitlement（服务权益）由合同还是订单驱动？
5. **AI 权限**：Agent 可自主执行到哪一步？哪些动作必须人工审批？审计与回滚如何做？

---

## 10. 对自建平台的设计启示（分析）

以下为基于本项目现状的分析，不是 Oracle 官方结论。本项目当前是 ERP 交易域：已有 `party`、`party_relation`、`customer_account`、`customer_sales_org`，以及订单、发票、寄售等交易对象；没有 CRM 域。

### 10.1 先判断"要不要 CRM"

CRM 的价值在"获客与销售过程管理"，ERP 的价值在"交易与履约"。如果当前业务线索来源单一、销售过程短、客户数量有限，**不需要复制 Fusion CX**；把客户主数据、报价、订单、服务请求做轻量闭环即可。若销售团队规模扩大、渠道多元、需要预测与区域治理，再引入 CRM 域。

### 10.2 若做轻量 CRM，最小对象集

| 能力 | 最小对象 | 复用/新建 | 说明 |
|---|---|---|---|
| 客户与联系人 | Account、Contact | 复用 `party` + `customer_account`，新增 contact 角色 | 不新建"客户表"；联系人挂 party/账户 |
| 销售过程 | Lead、Opportunity、Activity | 新建 | 商机挂 customer_account；活动记录拜访/电话/邮件 |
| 报价 | Quote、Quote Line | 新建（轻量） | 价格与折扣引用 ERP 价格表；审批流独立 |
| 服务 | Service Request | 新建 | 关联客户、订单、发票、资产；状态含 Waiting/Resolved/Closed |
| 知识 | Knowledge Article | 后置 | 有重复问题量再做 |
| 营销 | Campaign、Campaign Member | 后置/不建 | 自建营销自动化与 CDP 成本高，优先用外部工具 |

### 10.3 边界与原则

1. **客户主数据只认 party**：CRM 的 Account 是 party/关系视图，不允许另起一套客户编码；合并以 party 为准，合并后要修商机、报价、服务请求的引用。
2. **销售账户与财务账户分开**：sell-to（销售账户）与 bill-to/ship-to（财务账户/站点）语义不同；需要转换时用显式动作，不做隐式同步。
3. **报价不复制价格与库存逻辑**：CPQ 只做配置、报价版本与审批；价格表、折扣政策、可用量以 ERP 为准，下单时重新校验。
4. **线索/商机状态与订单状态解耦**：商机赢单生成订单，但订单取消不回写商机为"输单"；用关联关系而非状态联动。
5. **服务请求不替代工单/售后单**：服务请求是客户问题入口；若已有售后/退货/维修单，应关联而非重复建。
6. **AI 先做建议、后做执行**：Agent 输出 next-best-action 与证据，人工确认后再触发报价/订单/服务动作；权限与审计先行。

### 10.4 不建议的做法

- 不建议为了"CRM"把 Lead/Opportunity 塞进 `customer_account` 的扩展字段；
- 不建议自建营销自动化、CDP 或全渠道坐席台（投入大、与主业务协同弱）；
- 不建议让 CRM 直接持有价格、库存、信用额度的事实源；
- 不建议用物理删除处理线索/客户退出，保留状态与审计。

### 10.5 分阶段建议

| 阶段 | 范围 | 依赖 |
|---|---|---|
| P0 | 客户/联系人视图 + 活动记录 + 轻量商机 | 现有 party/customer_account |
| P1 | 报价单 + 审批 + 转订单 | P0、ERP 价格表与订单接口 |
| P2 | 服务请求 + 与订单/发票/资产关联 | P1、售后流程 |
| P3 | 区域/预测/知识库/客户 360 | P2、数据积累 |

---

## 11. 资料缺口与不确定性

1. **"Fusion CRM"不是官方产品名**：官方口径是 Oracle Fusion Cloud Customer Experience（CX）；本文按 CX 套件研究。
2. **26D 为 planned release**：官方博客明确使用 "planned release" 措辞，具体功能范围、可用时间与前提条件需以 Oracle release readiness 材料为准[cite:1]。
3. **Service 的 Entitlement / Service Contract 细节未逐页核验**：本文只覆盖服务请求、知识、全渠道、现场服务与资产，服务权益/合同的字段级模型未展开。
4. **许可与套件组合未公开逐项确认**：Sales/Service/Marketing/CPQ/Field Service/Unity 的打包与授权方式需以合同为准。
5. **Agentic Applications 的区域可用性、模型与数据边界未披露**：官方仅说明运行于 OCI、使用 LLM、在 Fusion 安全框架内运行[cite:3]。
6. **部分对象定义引用较早版本文档**：Sales Account[cite:23]、商机联系人角色[cite:8]、区域成员访问[cite:9]来自 11g 文档，当前版本 UI 与配置路径可能已变化。
7. **量化基准缺失**：未获取可公开验证的实施周期、成本、转化率提升等数字，本文不提供此类结论。
8. **营销产品线命名存在历史演进**：Responsys、Eloqua、Engagement Cloud 等名称在不同版本/资料中并存，本文按能力归类，不保证与当前 SKU 一一对应[cite:17][cite:19]。

---

## 12. 参考来源

1. [Oracle CX Blog — Oracle Fusion Cloud CX 26D: Connecting Customer Outcomes to Enterprise Execution（2026-10-20）](https://blogs.oracle.com/cx/oracle-fusion-cloud-cx-26d-connecting-customer-outcomes-to-enterprise-execution)
2. [Oracle CX Blog — Oracle Fusion Cloud CX 26C Innovation: Customer Signals Connect to Enterprise Execution（2026-08-07）](https://blogs.oracle.com/cx/oracle-fusion-cloud-cx-26c-innovation-customer-signals-connect-to-enterprise-execution)
3. [Oracle News — Oracle Introduces Fusion Agentic Applications for Customer Experience（2026-04-09）](https://www.oracle.com/it/news/announcement/oracle-introduces-fusion-agentic-applications-for-cx-2026-04-09/)
4. [Oracle Fusion Sales 产品页（AI-Driven Selling）](https://www.oracle.com/asean/cx/sales/)
5. [Oracle CPQ 产品页（中文）](https://www.oracle.com/cn/cx/sales/cpq/)
6. [Oracle Fusion Cloud Sales Automation Implementation Reference（对象扩展：Leads、Campaigns）](https://docs.oracle.com/cd/G11810_01/trans/F77853-18/implementation-reference.pdf)
7. [Oracle Fusion Cloud Sales Automation — How do I set up Sales Territories?](https://docs.oracle.com/en/cloud/saas/sales/fastr/how-do-i-set-up-sales-territories.pdf)
8. [Oracle Fusion Applications Sales Implementation Guide — Opportunity（跨版本参考）](http://docs.oracle.com/cd/E36909_01/fusionapps.1111/e20373/F439643AN52745.htm)
9. [Oracle Fusion Applications Sales Implementation Guide — Sales Account Territory Member Access（跨版本参考）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20373/F438882AN41247.htm)
10. [Oracle Fusion Cloud Sales — Lead Conversion](https://docs.oracle.com/en/cloud/saas/sales/fastg/lead-conversion.html)
11. [Oracle Fusion Cloud Sales REST API — Table of Contents（Accounts 用例）](http://docs.oracle.com/en/cloud/saas/sales/faaps/toc.htm)
12. [Oracle Fusion Service — Related Guides（文档入口）](http://docs.oracle.com/en/cloud/saas/fusion-service/farik/related-guides.html)
13. [Oracle Fusion Service — Implementing Fusion Field Service Work Orders](https://docs.oracle.com/en/cloud/saas/fusion-service/faffs/implementing-fusion-field-service-work-orders.pdf)
14. [Oracle Fusion Service — Using Service Center in the Classic User Experience](https://docs.oracle.com/en/cloud/saas/fusion-service/fauec/using-service-center-in-the-classic-user-experience.pdf)
15. [Oracle Fusion Service — Using Knowledge Management in the Redwood User Experience](https://docs.oracle.com/en/cloud/saas/fusion-service/faruk/using-knowledge-management-in-the-redwood-user-experience.pdf)
16. [Oracle Fusion Service — How do I set up Oracle Fusion Omnichannel Chat Service?](https://docs.oracle.com/cd/G38197_01/trans/G33391-02/how-do-i-set-up-oracle-fusion-omnichannel-chat-service.pdf)
17. [Oracle Fusion Marketing 产品页（Agentic Marketing）](https://www.oracle.com/cx/marketing/)
18. [Oracle Unity CDP 产品页（Identity Resolution）](https://www.oracle.com/cx/customer-data-platform/)
19. [Oracle Engagement Cloud Service Foundation（销售+服务组合，历史资料）](https://www.oracle.com/a/ocom/docs/oracle-engagement-cloud-service-foundation.pdf)
20. [Oracle ERP ACE Blog — Accelerate Your Revenue Process（Quote to Cash 集成）](https://blogs.oracle.com/erp-ace/accelerate-your-revenue-process)
21. [Oracle Fusion Insider — 26D Roadmaps: Fusion Claw and Agentic Apps](https://blogs.oracle.com/fusioninsider/roadmaps)
22. [Oracle Fusion Cloud Financials 25D — Customer and Party Structure](https://docs.oracle.com/en/cloud/saas/financials/25d/fairp/customer-and-party-structure.html)
23. [Oracle Fusion Applications Sales Implementation Guide — Sales Account（跨版本参考）](http://docs.oracle.com/cd/E29597_01/fusionapps.1111/e20373/F438882AN41247.htm)
24. [Oracle Named a Leader in the 2026 Gartner Magic Quadrant for Customer Data Platforms（2026-04-23）](https://www.oracle.com/news/announcement/oracle-named-a-leader-in-2026-gartner-magic-quadrant-for-customer-data-platform-2026-04-23/)
25. [Oracle Fusion Cloud Applications 总览（AI agents across sales, service, marketing）](https://www.oracle.com/uk/applications/)