# Salesforce 客户关系管理（CRM）研究报告

> 研究对象：Salesforce Customer 360 / Agentforce 平台，以及 Sales Cloud、Service Cloud、Revenue Cloud、Data 360 四条与客户和交易直接相关的产品线；重点回答"对象怎么建模、生命周期怎么走、状态与权限怎么卡"。
> 资料基准：Salesforce 官方产品页与新闻稿（2026-08-31 Winter '27 发布、2026-12-03 Agent Identity 发布）、developer.salesforce.com Object Reference（Winter '27 / API 68.0）、help.salesforce.com 与官方 PDF 实施指南（安全、共享、Territory、预测、重复数据管理）。
> 说明：本文区分"可溯源的官方事实"与"分析建议"；标准对象的字段值和 picklist 可被组织配置，文中枚举指平台预定义值；第 13 节列出资料缺口。

---

## 1. 结论先行

1. **Salesforce 已把自己定义为"Agentic Enterprise 的 AI CRM 平台"**，而不是一套销售软件：它把客户与业务数据统一起来，让 AI agent 和员工共享同一套业务上下文、规则与工作流，agent 在受治理的 CRM 数据上行动[cite:1]。
2. **"Salesforce CRM"是平台 + 套件**：Customer 360 是跨销售、营销、服务、商务与运营的产品套件概念[cite:3]；具体到交易域，主要是 Sales Cloud、Service Cloud、Revenue Cloud，加上提供上下文的 Data 360 和提供执行能力的 Agentforce[cite:4][cite:5][cite:6][cite:7][cite:8]。
3. **数据模型以 Account 为交易主体**：Account 既可代表组织，也可代表个人（个人账户）；线索转化时创建 Account + Contact，或 Account + Person Account，并可选创建 Opportunity[cite:13][cite:27]。
4. **线索转化是显式的一次性动作**：`IsConverted` 与 `ConvertedAccountId` / `ConvertedContactId` / `ConvertedOpportunityId` / `ConvertedDate` 把转化结果固化在 Lead 上；服务端通过受权限控制的 `convertLead` 完成[cite:14][cite:27]。
5. **商机状态机由阶段驱动**：`IsClosed` / `IsWon` 是只读字段，只能由 `StageName` 间接设置；`ExpectedRevenue = Amount × Probability`；`ForecastCategory` 由阶段隐含，但允许人工覆盖[cite:15]。
6. **报价 → 合同 → 订单是三段式对象，不是一张表**：Quote 挂 Opportunity，带 `Pricebook2Id`、`ExpirationDate` 与 `IsSyncing`；Contract 用 `ContractTerm`（月）+ `StartDate` 计算 `EndDate`，状态为 Draft / In Approval / Activated；Order 的 Account 与 Contract 仅在 `StatusCode = Draft` 时可改[cite:16][cite:17][cite:18]。
7. **客户资产与订阅是续约的事实载体**：Asset 挂 Account 或 Contact，记录 `InstallDate` 与数量；Revenue Cloud 在资产上做 amend / renew / cancel，并计算 ARR、NRR；`BillingPeriodItem` 把订阅账期传给发票行[cite:19][cite:6][cite:29]。
8. **数据质量与权限是两套独立治理**：匹配规则（最多 25 条活跃）+ 重复规则（创建/更新/upsert 时判定）负责"记录不重复"；OWD → 角色层级 → 共享规则 → 手动/团队/Apex 共享负责"记录谁能看"[cite:21][cite:22][cite:30][cite:23][cite:24]。
9. **2026 年的方向是"Agent 有身份、有记忆、可被治理地执行"**：Agent Identity 用 Scoped Access 限定每个 agent 能代表员工做什么，Agent Memory 让人与 agent 共享业务记忆；Winter '27 把 agent 从"回答一个问题"推进到"跑完一条工作流"[cite:10][cite:11]。
10. **对自建平台的启示**：不要复制 30+ 个标准对象；最小集是 Account / Contact / Activity / Opportunity / Quote / Case，复用现有 `party` 与 `customer_account`，报价之后的价格、库存、信用、订单、开票仍以 ERP 为单一事实源。

---

## 2. 术语与产品边界

Salesforce 对 CRM 的官方定义很朴素：把联系人、账户、商机、服务个案、营销活动等客户与潜在客户信息集中存储、跟踪与分析，让全公司在同一份数据上协作[cite:2]。Customer 360 则被描述为"深度统一的产品套件"，跨销售、营销、服务、商务与运营提供完整的客户视图[cite:3]。

| 层 | 产品 | 公开能力（摘要） | 与交易域的关系 |
|---|---|---|---|
| 销售 | Sales Cloud | 活动管理、线索管理、账户与商机管理、预测管理、管道管理、报表与仪表板[cite:4] | 交易推进与预测 |
| 服务 | Service Cloud | Case 管理、Service Console、Rep Assistant、Command Center、Knowledge、自助服务、Contact Center、Field Service[cite:5] | 售后交互与现场服务 |
| 收入 | Revenue Cloud | 统一产品目录与定价、配置器、报价、合同、订单编排、订阅与资产、计费、收入分析[cite:6] | 报价到收款 |
| 数据 | Data 360（原 Data Cloud） | 零拷贝接入、身份解析、统一画像、分群与激活、计算洞察[cite:7] | AI 与 360 视图的上下文底座 |
| AI | Agentforce | 构建、测试、部署、监控、编排 agent 的统一工作台[cite:8] | 在 Trust Layer 上执行动作[cite:9] |
| 平台 | Customer 360 / Platform | 共享对象模型、权限与共享、API、元数据[cite:3][cite:12] | 不是独立数据库，而是同一套底座 |

需要强调三点：

1. **它不是一个数据库**。同一客户在销售、服务、收入、数据四条线里可能是不同对象视图；Account 是交易主体，Data 360 的统一画像是跨系统身份缝合层[cite:13][cite:7]。
2. **Revenue Cloud 是 CPQ 的演进形态**。官方明确说 CPQ 不再是单点工具，而是收入管理的前端，连接合同、计费、用量、续约与 agent 工作流[cite:31]。
3. **Marketing Cloud 与 Commerce Cloud 也在 Customer 360 范围内**[cite:3]，但它们与 ERP 交易域耦合较弱，本文不展开对象细节。

---

## 3. 客户与交易对象模型

> 本节按"分层 → 关系 → 粒度 → 字段联动 → 上下游"五步拆解。标注"字段级"的结论已对照 Object Reference 的字段说明；标注"对象级"的只确认对象存在与父子方向，枚举值未逐项核验，实施前需复核。

### 3.1 五层对象分层

| 层 | 回答的问题 | 对象 | 终态/边界 |
|---|---|---|---|
| L0 配置层 | 卖什么、按什么价 | Product2、Pricebook2、PricebookEntry | 版本化，不随单笔交易变化[cite:12][cite:16] |
| L1 身份层 | 这个主体是谁 | Account、Contact、Person Account | 合并或停用，不物理删除[cite:13] |
| L2 线索层 | 值不值得跟进 | Lead、Activity | `IsConverted = true` 后退出销售流程[cite:14] |
| L3 交易意图层 | 这笔生意能不能成、值多少 | Opportunity、OpportunityLineItem、Quote、QuoteLineItem | Closed Won / Closed Lost；报价过期[cite:15][cite:16] |
| L4 契约履约层 | 承诺了什么、交付了什么 | Contract、Order、OrderItem、Asset、BillingPeriodItem | Contract/Order 到 Activated；Asset 终止[cite:17][cite:18][cite:19][cite:29] |
| L5 服务层 | 客户遇到什么问题 | Case | 关闭，不删除[cite:20] |

分层的目的是隔离状态机：**同一笔业务在 L2–L5 有四个不同的"结束"**（线索转化、商机赢单、合同激活、订单履约完成），任意两层共用一个 status 都会丢语义[cite:14][cite:15][cite:17][cite:18]。

### 3.2 全量对象关系图

```text
L0 配置
  Product2 ──< PricebookEntry >── Pricebook2
                     ▲
                     │ PricebookEntryId（报价行引用价格，不复制产品定义）
L2 线索
  Lead ──convertLead──┬──▶ Account（新建或合并到已有）
                      ├──▶ Contact（或直接生成 Person Account）
                      └──▶ Opportunity（可选，一次转化最多一条）

L1 身份
  Account ──< Contact                （Contact.AccountId 为主属主）
  Contact >──< Account               （AccountContactRelation，多对多 + 角色）
  Contact ──< Contact                （ReportsToId 汇报线）
  Account ──< Account                （ParentId 层级）

L3 交易意图
  Account ──< Opportunity ──< OpportunityLineItem
  Opportunity ──< Quote ──< QuoteLineItem
  Opportunity >──< Contact           （购买组/联系人角色，对象级）
  Quote ──▶ Opportunity              （IsSyncing 时与商机双向同步）

L4 契约履约
  Account ──< Contract ──< Order ──< OrderItem
  Account ──< Order                  （Order.AccountId 必填）
  Account ──< Asset；Contact ──< Asset（二者其一）
  Asset ──< BillingPeriodItem ──▶ 发票行

L5 服务
  Account ──< Case；Contact ──< Case
```

图中只画了已核验或标准对象清单可确认的关系；**Contract←Quote、Order→Asset 这两段在本次核验中没有找到标准外键**，见 3.6。

### 3.3 关系与基数

| 关系 | 载体/外键 | 基数 | 约束与事实 | 核验 |
|---|---|---|---|---|
| Account → Contact | `Contact.AccountId` | 1:N | 一个联系人只有一个主属主账户；额外账户走 AccountContactRelation | 字段级[cite:12] |
| Contact ↔ Account | `AccountContactRelation` | M:N | 同一联系人可服务多个账户并带角色，用于矩阵型客户 | 对象级[cite:12] |
| Contact → Contact | `ReportsToId` | 1:N | 汇报线，用于组织内联系人关系 | 字段级[cite:12] |
| Account → Account | `ParentId` | 1:N | 集团/子公司层级；支持 `merge()` 与 `undelete()` | 字段级[cite:13] |
| Account → Opportunity | `Opportunity.AccountId` | 1:N | 商机的交易主体 | 字段级[cite:15] |
| Opportunity → OpportunityLineItem | `OpportunityId` | 1:N | 商机产品行，是金额与预测的拆分粒度 | 对象级[cite:12] |
| Opportunity → Quote | `Quote.OpportunityId` | 1:N | 一个商机可有多版报价；`IsSyncing` 控制同步 | 字段级[cite:16] |
| Opportunity ↔ Contact | 联系人角色对象 | M:N | 购买组成员与角色；角色枚举未核验 | 对象级[cite:12] |
| Quote → QuoteLineItem | `QuoteLineItem.QuoteId` | 1:N | 行引用 `PricebookEntryId`，带 `SubscriptionTerm` | 字段级[cite:28] |
| Account → Contract | `Contract.AccountId` | 1:N | AccountId 必填；`ContractTerm` 以月计 | 字段级[cite:17] |
| Contract → Order | `Order.ContractId` | 1:N | 仅在 `StatusCode = Draft` 时可改 | 字段级[cite:18] |
| Account → Order | `Order.AccountId` | 1:N | 必填，仅在 Draft 时可改 | 字段级[cite:18] |
| Order → OrderItem | `OrderId` | 1:N | 订单行，履约与开票的载体 | 对象级[cite:12] |
| Account/Contact → Asset | `Asset.AccountId` 或 `Asset.ContactId` | 1:N | 二者其一；带 `InstallDate`、`CurrentQuantity` | 字段级[cite:19] |
| Account → Case | `Case.AccountId` | 1:N | 客户维度的问题单 | 字段级[cite:20] |
| Contact → Case | `Case.ContactId` | 1:N | 报障人维度，可与 Account 并存 | 字段级[cite:20] |
| Asset → BillingPeriodItem | 订阅上下文 | 1:N | 一个付款周期一条，传给发票行（API 55.0+） | 对象级[cite:29] |

### 3.4 对象粒度与键

| 对象 | 粒度 | 编号/主键 | 必填外键 | 只读/派生 | 核验 |
|---|---|---|---|---|---|
| Account | 一个交易主体（组织或个人） | `Id` | — | `OwnerId` 决定归属与共享 | 字段级[cite:13] |
| Contact | 一个可沟通的人 | `Id` | `AccountId`（主属主） | — | 字段级[cite:12] |
| Lead | 一个未确认身份的潜在客户 | `Id` | — | `IsConverted`、`Converted*Id`、`ConvertedDate` 转化后只读 | 字段级[cite:14] |
| Opportunity | 一笔待成交交易 | `Id`、`Amount` | `AccountId`、`CloseDate`、`StageName` | `IsClosed`、`IsWon`、`ExpectedRevenue` 只读 | 字段级[cite:15] |
| Quote | 一版报价 | `Id`、`QuoteNumber` | `OpportunityId`、`Pricebook2Id` | `IsSyncing` 由同步状态控制；`CalculationStatus` 异步 | 字段级[cite:16] |
| QuoteLineItem | 报价中的一行产品 | `Id` | `QuoteId`、`PricebookEntryId` | `SubscriptionTerm` 与 StartDate/EndDate 二选一 | 字段级[cite:28] |
| Contract | 一份协议 | `Id` | `AccountId` | `EndDate` 由 `StartDate + ContractTerm` 计算 | 字段级[cite:17] |
| Order | 一次履约承诺 | `Id`、`OrderNumber` | `AccountId`（`ContractId` 可选） | 激活后 Account/Contract 锁定 | 字段级[cite:18] |
| Asset | 客户现在拥有的一个物品/服务/权益 | `Id` | `AccountId` 或 `ContactId` | 续约与计费的锚点 | 字段级[cite:19] |
| Case | 一个客户问题 | `Id` | AccountId 或 ContactId（至少其一） | `IsClosed` 由 `Status` 控制 | 字段级[cite:20] |
| BillingPeriodItem | 订阅的一个付款周期 | `Id` | 订阅上下文 | 账期与发票行对应 | 对象级[cite:29] |

### 3.5 字段级联动逻辑

| 联动 | 规则 | 写入方 | 不能做什么 | 来源 |
|---|---|---|---|---|
| `ExpectedRevenue` | = `Amount × Probability` | 系统计算 | 不能手改；改金额或概率后自动重算 | [cite:15] |
| `IsClosed` / `IsWon` | 由 `StageName` 决定 | 阶段变更 | 不能直接写"赢单"绕过阶段 | [cite:15] |
| `ForecastCategory(Name)` | 阶段映射到预测类别，可人工覆盖 | 阶段/销售 | 覆盖必须留审计，否则预测失真 | [cite:15][cite:26] |
| `Lead.IsConverted` + `Converted*Id` | `convertLead` 一次性写入转化结果 | 转化动作 | 转化后不能再改线索归属 | [cite:14][cite:27] |
| `Contract.EndDate` | `StartDate + ContractTerm`（月） | 系统计算 | 不能手填结束日期覆盖条款 | [cite:17] |
| `Contract.Status` / `StatusCode` | Draft / In Approval / Activated | 审批流 | `In Approval` 需 API 60.0+ | [cite:17] |
| `Order.AccountId` / `ContractId` | 仅 `StatusCode = Draft` 可改 | 订单编辑 | 激活后改挂会导致履约与开票错位 | [cite:18] |
| `Quote.IsSyncing` | 报价与商机字段双向同步 | 同步开关 | 同步中手工改报价字段会被覆盖 | [cite:16] |
| `QuoteLineItem.SubscriptionTerm` | 与 StartDate/EndDate 二选一；同时给时以 EndDate 为准 | 报价录入 | 两个都填会产生订阅期二义 | [cite:28] |
| `Quote.CalculationStatus` | 定价/计税异步计算状态 | Revenue Cloud | 未完成时不能把报价金额当终值 | [cite:16] |
| `Case.IsClosed` | 每个 `Status` 隐含关闭与否 | 状态变更 | 不能直接写 `IsClosed` | [cite:20] |
| `Case.SlaStartDate` | 进入 entitlement 流程时写入 | 服务流程 | 不等于创建时间，不能用于统计首响 | [cite:20] |
| `Asset.CurrentQuantity` | 当前拥有数量 | 履约/修订 | 续约与计费应以它为准，不看订单行 | [cite:19] |

### 3.6 上下游数据流矩阵

| 上游 | 下游 | 衔接载体 | 触发 | 风险/缺口 |
|---|---|---|---|---|
| Lead | Account + Contact（+Opportunity） | `convertLead`；`Converted*Id` | 人工确认资格 | 一次性动作，重复转化会失败；先查重再转[cite:14][cite:27] |
| Opportunity | Quote | `Quote.OpportunityId` | 需要正式报价 | 多版报价必须定义"哪一版有效"[cite:16] |
| Quote | Contract | **未核验到标准外键** | 报价被接受 | 缺口：需确认用自定义字段还是流程关联[cite:17] |
| Contract | Order | `Order.ContractId` | 合同 Activated 后下单 | 仅 Draft 可改挂；激活后锁定[cite:18] |
| Order | Asset | **未核验到标准外键** | 履约完成 | 缺口：资产重复创建、数量不一致[cite:19] |
| Order/Asset | BillingPeriodItem → 发票行 | 订阅账期 | 订阅起租 | 账期与订阅期错位、漏期[cite:29] |
| Order/Asset | Case | `Case.AccountId` / `ContactId` | 客户报障 | 缺口：Case 未核验到 AssetId，难做"按资产"服务统计[cite:20] |
| Account 合并 | 所有子对象 | `merge()` | 数据治理 | 不可逆；外部系统保留的旧 Id 会失效[cite:13] |

### 3.7 关系设计的四条硬约束（分析）

1. **交易主体唯一**：Opportunity、Quote、Contract、Order 都挂 Account，不挂 Contact；个人业务才用 Person Account 把自然人变成 Account[cite:13][cite:27]。
2. **金额只有一个事实源**：商机金额在 Opportunity，报价总额由行计算，订单金额以履约/ERP 为准；三者不一致时以更下游为准，并留差异记录[cite:15][cite:16][cite:18]。
3. **状态只写在载体对象上**：销售进程写在 Opportunity，履约进程写在 Order，服务进程写在 Case；不要用合同状态反推订单状态[cite:15][cite:17][cite:18][cite:20]。
4. **"生成"动作必须留反向指针**：标准对象不保证下游指回上游（Quote→Contract、Order→Asset 均未核验到标准外键），所以转化/生成时要把 source id、时间、操作人写入审计或自定义字段[cite:14][cite:17][cite:19]。另外，Account 既可代表组织也可代表个人，开启个人账户后一个自然人直接是一条 Account[cite:13][cite:27]；Contact 也可通过 AccountContactRelation 服务多个账户[cite:12]。

---

## 4. 生命周期主线

以下阶段是基于公开对象能力重组的分析框架，不是 Salesforce 官方阶段模型；"终止/流失"不是标准对象状态，而是分析口径。

| 阶段 | 触发 | 关键动作/对象 | 结果状态 | 来源 |
|---|---|---|---|---|
| 1. 线索获取 | 市场活动、名单导入、渠道接入 | 创建 Lead，记录 `LeadSource`、`Rating` | 新线索 | [cite:14][cite:4] |
| 2. 线索培育 | 外呼、邮件、活动 | Activity 关联 Lead / Contact / Account / Opportunity，形成统一活动时间线 | 活跃线索 | [cite:4] |
| 3. 线索转化 | 资格确认 | `convertLead`：新建或合并 Account，创建 Contact 或 Person Account，可选创建 Opportunity | `IsConverted = true`，`Converted*Id` 固化 | [cite:27][cite:14] |
| 4. 商机建立 | 转化或直接创建 | Opportunity 挂 Account，填 `Amount`、`CloseDate`、`StageName` | Open | [cite:15] |
| 5. 商机推进 | 阶段变化、产品行拆分 | OpportunityLineItem、`StageName`、`Probability`、`ForecastCategory` | Open / Closed Won / Closed Lost | [cite:15] |
| 6. 报价 | 客户需要正式价格 | Quote + QuoteLineItem，`Pricebook2Id`、`ExpirationDate`、`IsSyncing` | 报价有效 / 过期 | [cite:16][cite:28] |
| 7. 合同 | 报价被接受 | Contract：Draft → In Approval → Activated；`ContractTerm + StartDate` 算 `EndDate` | Activated | [cite:17] |
| 8. 订单 | 合同生效或直接下单 | Order + OrderItem；`StatusCode = Draft` 时可改挂 Account/Contract | Activated | [cite:18] |
| 9. 履约/资产 | 交付完成 | 创建 Asset，记录 `InstallDate`、数量；可由订单或合同生成 | 在用资产 | [cite:19] |
| 10. 计费/订阅 | 订阅起租 | BillingPeriodItem 生成账期并传发票行；定价/计税异步计算 | 已计费 | [cite:29][cite:16] |
| 11. 服务 | 客户报障 | Case 挂 Account / Contact / Asset；`Status` 控制 `IsClosed`；进入 entitlement 流程时写 `SlaStartDate` | Open / Closed | [cite:20] |
| 12. 续约/扩展/终止 | 合同到期、用量变化、服务事件 | Revenue Cloud 在资产上 amend / renew / cancel；用 ARR、NRR 观察留存 | 续约 / 扩展 / 流失（分析口径） | [cite:6][cite:19] |

两个关键判断：

- **获取段与经营段是两套状态机**。Lead 的终态是 Converted；Opportunity 的终态是 Closed Won/Lost；Contract 的终态是 Activated 或到期；Order 的终态是 Activated 后的履约完成。它们不能共用一套 status[cite:14][cite:15][cite:17][cite:18]。
- **资产是"续约"的锚点，不是订单行**。订单行描述"这次买了什么"，Asset 描述"客户现在拥有什么"，续约、服务、账单都挂在资产或订阅上[cite:19][cite:6]。

### 4.1 获取段：Lead → Opportunity 分步

| # | 步骤 | 读 | 写 | 门禁/失败点 |
|---|---|---|---|---|
| 1 | 线索进入 | 渠道、名单 | Lead（`LeadSource`、`Rating`） | 重复规则命中则提示或阻止[cite:22][cite:30] |
| 2 | 培育 | Lead、Activity | Activity 时间线 | 无活动记录的线索不应进入转化[cite:4] |
| 3 | 资格判定 | 线索字段、历史活动 | `Rating` | 评级口径要统一，否则预测不可比[cite:14] |
| 4 | 转化 | Lead、匹配/重复规则 | Account、Contact、Opportunity、`IsConverted`、`Converted*Id` | 需 Convert Leads + 编辑 Lead 权限；不可逆[cite:27] |
| 5 | 建商机 | 转化结果 | `Amount`、`CloseDate`、`StageName`、产品行 | 金额与关闭日期必填；阶段决定概率[cite:15] |
| 6 | 推进阶段 | 当前阶段 | `StageName` → `Probability`、`IsClosed`、`IsWon`、`ForecastCategory` | 赢单必须填赢单原因；不能直写结果字段[cite:15] |

### 4.2 报价—合同—订单：分步与失败模式

| # | 步骤 | 输入 | 输出 | 关键校验 | 失败模式 |
|---|---|---|---|---|---|
| 1 | 建报价 | 有效商机、价格手册 | Quote（`Pricebook2Id`、`ExpirationDate`、`IsSyncing`） | 商机未关闭、价格手册匹配 | 报价挂错商机/价格手册[cite:16] |
| 2 | 加报价行 | `PricebookEntryId`、数量、订阅期 | QuoteLineItem（`SubscriptionTerm` 或 EndDate） | 订阅期二选一 | 同时填 EndDate 与 SubscriptionTerm 导致歧义[cite:28] |
| 3 | 定价/计税 | 报价行 | `CalculationStatus` | 计算完成才能提交 | 读到中间态金额[cite:16] |
| 4 | 生成合同 | 已接受报价 | Contract（`AccountId`、`ContractTerm`、`StartDate`） | 报价未过期；合同 Account 与报价一致 | 过期报价转合同[cite:17] |
| 5 | 合同审批 | Draft 合同 | In Approval → Activated | 审批人齐全 | 跳过审批直接激活[cite:17] |
| 6 | 下单 | Activated 合同 | Order（`AccountId`、`ContractId`、`EffectiveDate`） | 仅 Draft 可改挂 Account/Contract | 激活后改挂导致履约错位[cite:18] |
| 7 | 履约/建资产 | 订单行、交付结果 | Asset（`InstallDate`、`CurrentQuantity`） | 数量与订单行一致 | 重复建资产、数量漂移[cite:19] |
| 8 | 订阅计费 | 订阅起租 | BillingPeriodItem → 发票行 | 账期连续、无重叠 | 漏期/重叠[cite:29] |

### 4.3 履约—服务—续约：闭环

| # | 步骤 | 载体 | 动作 | 输出 |
|---|---|---|---|---|
| 1 | 客户报障 | Case | 挂 Account/Contact；`Status` 推进；进入 entitlement 写 `SlaStartDate` | 关闭或升级[cite:20] |
| 2 | 资产变更 | Asset | amend / renew / cancel | 新数量、新期限[cite:6][cite:19] |
| 3 | 续约报价 | Quote | 从续约场景生成报价，复用价格手册与订阅期 | 新合同[cite:6][cite:16] |
| 4 | 留存度量 | Asset/订阅 | 计算 ARR、NRR | 续约/扩展/流失口径[cite:6] |

---

## 5. 数据质量：匹配规则与重复规则

### 5.1 两层机制

| 机制 | 作用 | 关键事实 | 来源 |
|---|---|---|---|
| Matching Rule（匹配规则） | 定义"什么算重复" | 由字段组成方程；激活后自动生成匹配键并对存量记录建索引，提升匹配性能与候选质量 | [cite:22] |
| Duplicate Rule（重复规则） | 定义"发现重复后怎么办" | 在记录 create / update / upsert 时判定是否与已有记录重复；属于 Duplicate Management | [cite:30][cite:22] |
| 规则上限 | 控制复杂度 | 最多 25 条活跃匹配规则；匹配规则总数上限 100 条 | [cite:21] |

### 5.2 合并

Account 与 Lead 都支持 `merge()`；合并会保留一条幸存记录，并把子记录重新挂接[cite:13][cite:14]。这是不可逆的高风险操作，实施上应限定权限、要求审批并保留合并日志。

### 5.3 跨源身份解析是另一层

CRM 内的匹配规则解决"同一张表里不要有两条重复记录"；Data 360 的身份解析解决"同一个人在网站匿名行为、CRM 联系人、外部数据湖里是不是同一个人"。后者用用户自定义规则把匿名、结构化、实时数据关联到同一实体，并支持对 Snowflake、BigQuery 的零拷贝访问[cite:7][cite:3]。两者不能互相替代。

### 5.4 最小治理建议（分析）

1. 先定义 3–5 条匹配规则（名称 + 税号/统一社会信用代码 + 邮箱域名），不要一上来配几十条。
2. 重复规则分"提示"和"阻止"两档：新建走提示，批量导入走阻止 + 异常清单。
3. 合并权限只给数据管家角色，业务用户只能"发起合并申请"。
4. 转化 Lead 前先查重，避免"一个客户三个 Account"。

---

## 6. 状态机与交易门禁

| 对象 | 状态载体 | 预定义值 / 规则 | 门禁效果 | 来源 |
|---|---|---|---|---|
| Lead | `IsConverted` | false → true | 转化后只保留历史与 `Converted*Id`，不再参与销售流程 | [cite:14][cite:27] |
| Opportunity | `StageName` → `IsClosed` / `IsWon` | 关闭与赢单由阶段直接控制，字段只读 | 不能绕过阶段直接写"赢单" | [cite:15] |
| Opportunity | `ForecastCategory(Name)` | Pipeline / Best Case / Commit / Most Likely / Omitted / Closed；API 枚举中 Commit 对应 `Forecast` | 预测口径可覆盖，但必须留审计 | [cite:15] |
| Quote | `ExpirationDate` / `IsSyncing` | 过期即失效；同步报价随商机变化 | 报价有效性校验 | [cite:16] |
| Contract | `Status` / `StatusCode` | Draft / In Approval / Activated | 未 Activated 不能作为履约依据 | [cite:17] |
| Order | `StatusCode` | Draft 时才允许修改 Account 与 Contract | 激活后锁定关键关系 | [cite:18] |
| Case | `Status` → `IsClosed` | 每个预定义 Status 隐含一个 `IsClosed` 值，`IsClosed` 不能直接写 | 关闭动作必须走状态 | [cite:20] |
| Asset | 生命周期动作 | amend / renew / cancel（Revenue Cloud） | 续约与收入指标的计算基础 | [cite:6][cite:19] |
| BillingPeriodItem | 账期 | 每个付款周期一条，传给发票行 | 计费粒度与订阅期一致 | [cite:29] |

三个门禁设计要点（分析）：

1. **"赢单"不等于"可履约"**。Closed Won 只说明商机结束；合同是否生效、订单是否激活是另外两道门[cite:15][cite:17][cite:18]。
2. **"合同生效"不等于"订单激活"**。合同 Activated 表示条款生效，订单 Activated 表示履约开始；两者之间还应有信用、库存、价格重校验（这部分 Salesforce 交给 ERP / Revenue Cloud 编排）[cite:17][cite:18][cite:6]。
3. **"关闭"不等于"删除"**。Case、Contract、Opportunity 关闭后仍可查询；删除进回收站并可恢复，审计与统计不应依赖"是否存在"来判断业务结果[cite:20][cite:13]。

### 6.1 Lead 与 Opportunity 的迁移

| 对象 | 当前 | 事件 | 下一 | 写入 | 约束 |
|---|---|---|---|---|---|
| Lead | 未转化（`IsConverted = false`） | `convertLead` | 已转化（`IsConverted = true`） | `ConvertedAccountId`、`ConvertedContactId`、`ConvertedOpportunityId`、`ConvertedDate` | 一次性、不可逆；需 Convert Leads 权限[cite:14][cite:27] |
| Opportunity | 进行中 | 阶段推进 | 进行中 | `StageName`、`Probability` | 概率随阶段；可人工调但需统一口径[cite:15] |
| Opportunity | 进行中 | 阶段置为赢单 | Closed Won | `IsClosed = true`、`IsWon = true`（系统写入） | 结果字段只读，不能直写[cite:15] |
| Opportunity | 进行中 | 阶段置为输单 | Closed Lost | `IsClosed = true`、`IsWon = false`（系统写入） | 输单原因建议必填（分析建议）[cite:15] |

### 6.2 Contract 与 Order 的迁移

| 对象 | 当前 | 事件 | 下一 | 门禁 |
|---|---|---|---|---|
| Contract | Draft | 提交审批 | In Approval（`StatusCode = InApproval`，API 60.0+） | 审批人与条款完整[cite:17] |
| Contract | In Approval | 审批通过 | Activated | 审批完成前不得作为履约依据[cite:17] |
| Contract | Draft / In Approval | 驳回 | Draft | 保留驳回意见[cite:17] |
| Order | Draft | 提交/激活 | Activated | 激活前可改 Account/Contract；激活后锁定[cite:18] |
| Order | Activated | 履约完成 | 履约完成（分析口径，非标准状态） | 标准对象未核验到"已履约"枚举，需查资产/发票[cite:18][cite:19] |

### 6.3 Case 的迁移

| 当前 | 事件 | 下一 | 写入 | 约束 |
|---|---|---|---|---|
| 新建 | 受理 | 处理中 | `Status`；进入 entitlement 时写 `SlaStartDate` | 首响统计不能用创建时间[cite:20] |
| 处理中 | 升级 | 保持 Status | `IsEscalated = true` | 升级与状态是两个维度[cite:20] |
| 处理中 | 解决 | 已关闭 | `Status` → `IsClosed = true`（系统写入） | 不能直写 `IsClosed`[cite:20] |

### 6.4 四个"结束"不要混用（分析）

- **商机结束** = `IsClosed` / `IsWon`，只表示销售判断；
- **合同结束** = 到期或终止，表示条款失效；
- **订单结束** = 履约完成，表示交付完成；
- **资产结束** = 终止/取消，表示客户不再拥有。

四个时间点通常不同；判断"客户是否流失"应以资产与订阅为准，而不是商机输单[cite:15][cite:17][cite:18][cite:19]。

---

## 7. 权限与共享模型

### 7.1 两层访问控制

| 层级 | 控制什么 | 载体 | 来源 |
|---|---|---|---|
| 对象级 | 能不能看/改这类对象、这些字段 | Profile、Permission Set | [cite:24] |
| 记录级 | 能看/改哪些具体记录 | OWD、角色层级、共享规则、手动/团队/Apex 共享 | [cite:23][cite:24] |

### 7.2 记录级共享的四层

1. **Organization-Wide Defaults（OWD）**：每个对象的默认访问级别，官方建议先锁到最严，再用其他工具选择性放开[cite:23][cite:24]。
2. **角色层级（Role Hierarchy）**：上级自动获得下级所拥有或共享记录的同等访问权；该行为可对特定对象关闭[cite:23]。
3. **共享规则（Sharing Rules）**：分三类——基于记录所有者、基于字段条件、面向未认证 guest 用户；条件型共享规则每个对象上限 50 条（含 guest 规则）[cite:23]。
4. **手动共享、团队与 Apex 托管共享**：Account / Opportunity / Case Team 由所有者给成员赋权；手动共享默认在记录所有者变更时删除，除非开启"转移记录时保留手动共享"[cite:23]。

### 7.3 实施上最容易踩的坑

- **OWD 不是"上线后再调"的开关**。修改 OWD 会触发全量访问重算，组织越大耗时越长；应在数据模型定稿时一次定好[cite:23]。
- **角色层级不是组织架构图**。它只影响记录访问，不应按部门逐一复制；官方建议控制角色数量，避免层级过深[cite:23]。
- **Territory 不是权限**。Territory2 解决"这块业务归谁"，共享规则解决"这条记录谁能看"；两者混用会导致权限爆炸[cite:25]。

---

## 8. 销售治理与收入流程

### 8.1 Territory

Territory Management 2.0 的核心是 `Territory2`、`Territory2Type`、`Territory2Rule` 与成员关联。区域分配规则可以基于账户字段匹配；商机侧支持 Filter-Based Opportunity Territory Assignment：

- 商机是否分配区域，取决于其 Account 是否已从"活跃区域模型"获得区域；Account 没有区域，商机就没有区域[cite:25]。
- 当 Account 命中多个区域时，用 `Territory2Type` 上的 priority 决定商机归属；该 priority 在每个区域类型内必须唯一[cite:25]。
- Opportunity 上还有 `IsExcludedFromTerritory2Filter`，可把个别商机排除在自动分配之外[cite:15]。

### 8.2 Forecast

预测的标准类别有五个：Pipeline、Best Case、Commit、Omitted、Closed；Lightning 中可额外显示 Most Likely，管理员可重命名单类与累计类汇总[cite:26]。

- 类别由商机阶段映射而来，但允许销售覆盖；阶段与类别解耦，正是为了表达"阶段在哪"与"销售多有把握"的差异[cite:26][cite:15]。
- 预测类型支持 Revenue（按 Amount）、Quantity（按数量）、Product Family（按产品族）[cite:26]。
- Sales Cloud 的 Forecast Management 强调实时预测、按业务目标调整指标与共享"重点交易"视图[cite:4]。

### 8.3 Revenue Cloud：从报价到收入

Revenue Cloud 的公开能力可以概括为一条链[cite:6]：

```text
统一目录/定价 → 配置器（Constraint Builder）→ 报价 → 合同
  → 订单编排（拆履约单）→ 履约/计费/收入确认/佣金
  → 资产（amend / renew / cancel）→ 订阅指标（MRR / ARR / NRR）
```

关键点：

- **统一产品目录与定价引擎**：属性化目录，减少 SKU 膨胀，可与 PIM、PLM、ERP 集成[cite:6]。
- **订单编排**：把商业订单拆成技术履约订单，按编排计划响应变化，并触发下游履约、计佣、收入确认与计费[cite:6]。
- **资产生命周期**：在客户已拥有的产品、服务与权益上做修订、续约、取消，输出 ARR、NRR 等指标[cite:6]。
- **订阅管理**：实时查看 MRR、数量与资产级变化，识别流失风险与增购机会[cite:6]。

Winter '27 进一步把报价扩展到自助购买、合作伙伴与 AE 同屏协作，并支持续约包组装与收入管理 agent[cite:11]。

---

## 9. 服务域

Service Cloud 的对象核心仍是 Case：它挂 Account、Contact，可由 `Origin` 区分 Email / Phone / Web，`Priority` 表达紧急度，`IsEscalated` 标记升级，`SlaStartDate` 记录进入 entitlement 流程的时间[cite:20]。`Status` 直接控制 `IsClosed`，每个预定义状态隐含关闭与否[cite:20]。

产品能力分四块[cite:5]：

| 能力 | 说明 |
|---|---|
| 坐席工作台 | Service Console 汇总客户上下文、个案、会话与工具；Rep Assistant 提供动态分步计划与实时建议 |
| 运营监控 | Command Center 实时监控人与 agent 的会话、绩效、趋势与转人工 |
| 知识 | Enterprise Knowledge 由 Data 360 支撑，统一外部非结构化内容与第三方数据；Article Recommendations 按当前个案推荐；Self-Learning Knowledge 自动发现知识缺口并生成/更新文章 |
| 渠道与现场 | 自助服务、Contact Center（含 Omni-Channel）、Field Service |

Winter '27 的增量是"agent 跑完整服务流程"：Service Rep Assistant 支持动态计划，Agentic Contact Center 扩展到 30+ 国家，服务排班与计划可动态调整[cite:11]。

边界建议（分析）：Case 适合承载"客户问题与交互状态"，不适合承载退换货库存、维修成本、备件消耗；这些应留在 ERP / 售后系统，Case 只保存关联单号与结果[cite:20]。

---

## 10. AI 与 Agentic 能力

### 10.1 执行底座

Agentforce 官方定位是"AI agent 平台"：在一个工作台里完成 agent 的构建、测试、部署、监控与编排，支持低代码构建、测试用例生成、会话级调试与性能分析[cite:8]。

### 10.2 信任层

Einstein Trust Layer（现称 Agentforce Trust Layer）提供五项保护[cite:9]：

1. 以 CRM 数据做 grounding，降低幻觉；
2. 对敏感数据（如身份证号）做 masking；
3. 对模型输出做 toxicity detection；
4. 保留审计轨迹与反馈；
5. 与第三方模型供应商签零数据保留协议。

### 10.3 Agent 的身份与记忆（2026-12-03）

Salesforce 最新发布的两项基础设施能力，恰好补上了"agent 如何被治理"的缺口[cite:10]：

- **Agent Identity**：给每个 agent 独立身份，并用 **Scoped Access** 定义它能代表员工访问什么、执行什么；不再共用人的账号。
- **Agent Memory**：人与 agent 共享业务记忆，agent 可以在既有事实上持续累积，而不是每次从零开始。

官方给出的背景数字是：企业未来两年 agent 数量将增长 67%，但目前约一半 agent 运行在孤岛中[cite:10]。这与 ERP 侧"集成比模型更难"的判断一致。

### 10.4 Winter '27 的方向

Winter '27 的主题是"agent 跑完整工作流"，而不是一次只帮一个任务[cite:11]：

- 销售：Outbound Sales agent 自动拓客；合作伙伴 WhatsApp agent；
- 服务：Agentic Contact Center 覆盖 30+ 国家，CMDB 动态发现与对账，排班与计划动态调整；
- 收入：自助报价、合作伙伴报价、续约包组装；
- 商务：Agentic Commerce Search 官方称带来 13% 转化提升（厂商声明，未独立验证）[cite:11]。

### 10.5 治理建议（分析）

1. agent 用独立身份，按"最小权限 + 按动作授权"配置，而不是复用管理员账号[cite:10]。
2. 高风险动作（改价、放行信用、取消订单）必须"agent 建议、人审批"，并留下可回放的审计链[cite:9]。
3. grounding 数据要有新鲜度与权限继承：agent 能看到的数据，不能超过发起人本身能看的数据[cite:9][cite:23]。

---

## 11. 实施与集成面

| 维度 | 公开可见能力 | 来源 |
|---|---|---|
| 标准 API | REST / SOAP / Bulk；`convertLead` 为专用转化调用，需 Convert Leads 权限与 Lead 编辑权限 | [cite:27] |
| 重复规则控制 | REST 请求可用 `Sforce-Duplicate-Rule-Header` 指定重复规则（API 52.0+） | [cite:30] |
| 对象扩展 | 标准对象 + 自定义对象；Object Reference 覆盖字段、关系与支持调用 | [cite:12] |
| 数据接入 | Data 360 零拷贝访问 Snowflake / BigQuery；S3 连接器；MuleSoft 连接任意系统 | [cite:7][cite:3] |
| 身份解析 | 用户自定义规则把匿名、结构化、实时数据归一到同一人 | [cite:3] |
| 权限与共享 | OWD、角色层级、共享规则、团队、手动共享、Apex 托管共享 | [cite:23][cite:24] |
| 区域治理 | Territory2 模型、区域分配规则、区域类型优先级 | [cite:25] |
| 预测 | 五类预测类别、阶段映射、Revenue / Quantity / Product Family | [cite:26] |
| AI 执行 | Agentforce 构建/测试/部署/监控；Trust Layer；Agent Identity / Memory | [cite:8][cite:9][cite:10] |

实施前必须拍板的八个问题：

1. 客户主数据以 ERP 的 `party` 为准，还是以 Salesforce Account 为准？
2. 是否启用 Person Account？这会改变 Contact 与 Account 的转化路径[cite:27]。
3. 需要几个 Record Type / 销售流程？每个流程都会带来一套阶段与预测映射[cite:15][cite:26]。
4. OWD 定在哪一档？角色层级多深？[cite:23]
5. Territory 是按行业、地域还是产品划分？多区域命中时谁的优先级高？[cite:25]
6. 报价由 CRM 出还是 ERP 出？Pricebook 的价格从哪里同步？[cite:16][cite:6]
7. 合同与订单放在 CRM 还是 ERP？Revenue Cloud 的订单编排是否接管履约？[cite:6][cite:18]
8. agent 能执行哪些写操作？审批人是谁？审计留多久？[cite:10][cite:9]

---

## 12. 对自建平台的设计启示（分析）

以下为基于上述事实的分析，不是 Salesforce 官方结论。结合本项目现有对象（`party`、`party_relation`、`customer_account`、`customer_sales_org`）给出。

### 12.1 现状对齐

| 本项目现状 | Salesforce 对应概念 | 评价与差距 |
|---|---|---|
| `party` 全局身份锚 | Account（组织/个人）、Data 360 Unified Profile | 我方把"身份"与"交易主体"分开，方向更干净；Salesforce 把两者合并进 Account，靠 Person Account 与 Record Type 区分[cite:13][cite:7] |
| `party_relation` | AccountContactRelation、Account 层级 | 我方有角色关系，但缺"关系生效期"与"关系类型字典"的强约束[cite:12] |
| `customer_account` | Account + Contract | 我方账户承载商务关系，但没有合同期、合同状态与终止原因[cite:17] |
| `customer_sales_org` | Territory2 / 销售组织 | 我方是组织归属，不是"按规则自动分配 + 多区域优先级"的区域模型[cite:25] |
| 无 | Lead | 缺口：没有"未确认身份"的独立对象，线索会污染 `party`[cite:14] |
| 无 | Opportunity | 缺口：没有赢单/输单、金额、阶段与预测[cite:15] |
| 无 | Quote / QuoteLineItem | 缺口：没有报价版本、有效期、审批与价格快照[cite:16][cite:28] |
| 无 | Case | 缺口：没有客户问题单与 SLA[cite:20] |
| 无 | Activity | 缺口：没有统一的活动时间线[cite:4] |

### 12.2 最小对象集（P0）

| 对象 | 最小字段 | 复用 | 明确不做 |
|---|---|---|---|
| Account 视图 | 不新建表，由 `party` + `customer_account` 组合 | 现有主数据 | 不复制 Salesforce 的 Account 大宽表 |
| Contact | `party_id`、`account_id`、姓名、邮箱、电话、角色 | `party` + `party_relation` | 不做多重 Account 关联（先一对一） |
| Lead | `lead_id`、来源、公司、联系人、状态、负责人、`converted_party_id` | 独立新表 | 不挂到 `party` 上 |
| Opportunity | `opp_id`、`customer_account_id`、金额、币种、阶段、预计关闭日、负责人、赢输原因 | `customer_account` | 不做产品行拆分（第一阶段） |
| Quote | `quote_id`、`opp_id`、版本、有效期、状态、总金额 | 引用 ERP 价格表 | 不存价格事实，只存引用 + 快照 |
| Quote Item | `quote_id`、`product_id`、数量、单价快照、折扣、订阅期 | ERP 产品/价格 | 不做配置器 |
| Case | `case_id`、`customer_account_id`、订单号/资产号、状态、优先级、SLA 时间 | 关联 ERP 单据 | 不做知识库与全渠道 |

### 12.3 五条边界原则

1. **身份、关系、交易意图、履约承诺四层分离**。`party` 是身份，`customer_account` 是关系，`opportunity` 是交易意图，`order` 是履约承诺；任何一层都不能兼任另一层。
2. **转化是一次性事件**。Lead → `party` 要记录 `converted_party_id`、转化时间、操作人；转化后 Lead 只读，避免"线索改了、客户没改"[cite:14][cite:27]。
3. **阶段不等于订单状态**。`opportunity.stage` 只描述销售进程；订单状态由 ERP 订单状态机负责，禁止把"Closed Won"写成"已发货"[cite:15][cite:18]。
4. **报价不持有价格事实**。`quote_item` 存"产品引用 + 单价快照 + 有效期"；下单时以 ERP 价格重算，差异留痕，而不是直接拿报价金额开单[cite:16][cite:6]。
5. **关闭不等于删除**。Opportunity、Case、Contract 用 `closed_at` + `close_reason` 表达结束，不做物理删除；这样预测、服务与审计都能回看[cite:20][cite:17]。

### 12.4 不建议照搬的做法

- 不要一次复制 30+ 标准对象和 6 类预测口径；先做 1 套阶段 + 1 个金额 + 1 个赢输原因[cite:12][cite:15]。
- 不要把 Lead 塞进 `party`；否则身份表会被未验证数据污染[cite:14]。
- 不要让 CRM 维护库存、信用额度与价格；这些是 ERP 的事实源[cite:6]。
- 不要用角色名做权限判断；要用"数据归属 + 组织范围 + 共享规则"三要素[cite:23]。
- 不要给 agent 开超级权限；按 Scoped Access 最小授权，高风险动作走人工审批[cite:10][cite:9]。

### 12.5 优先级建议

| 级别 | 范围 | 完成标准 |
|---|---|---|
| P0 | Lead → Opportunity → Quote 最小闭环；转化事件；阶段字典 | 销售能在系统里从线索走到报价，且报价不污染 ERP 价格 |
| P1 | 客户 360 视图（party + account + 订单 + 服务记录）；活动时间线 | 一个客户页面能看完交易、服务与互动 |
| P2 | Case + SLA + 知识库关联 | 售后问题可登记、计时、关闭、复盘 |
| P3 | Territory + Forecast + agent 建议 | 区域可分配、预测可汇总、agent 只建议不执行 |

---

## 13. 资料缺口

1. **标准对象的 picklist 可被组织配置**。本文枚举的是平台预定义值（如 Contract 的 Draft / In Approval / Activated），不代表任何具体客户 org 的配置[cite:17][cite:20]。
2. **Revenue Cloud 的订阅与资产状态对象未完整核验**。`Subscription`、Asset State Period 等对象在 Revenue Cloud 独立开发者指南中；本文只核验了 `BillingPeriodItem` 与 Asset 的公共字段[cite:29][cite:19]。
3. **Entitlement / Milestone 的完整状态机未逐项核验**。本文只使用了 Case 的 `SlaStartDate` 字段语义[cite:20]。
4. **Agentforce 的模型供应商、区域可用性、计费单位未核验**。本文只陈述 Trust Layer 与 Agent Identity / Memory 的公开能力[cite:9][cite:10]。
5. **厂商声明未经独立验证**。Sales Cloud 的"30% more revenue"、Service Cloud 的"30% case deflection"、Winter '27 的"13% conversion lift"均为 Salesforce 官方页面表述，本文标注为厂商声明[cite:4][cite:5][cite:11]。
6. **价格未引用**。Salesforce 各产品公开起价随版本与合同变化，本文不作为事实陈述。
7. **未覆盖 Marketing Cloud、Commerce Cloud、MuleSoft 的详细对象模型**，仅按 Customer 360 的套件范围提及[cite:3]。

---

## 14. 参考来源

1. [What Does Salesforce Do?](https://www.salesforce.com/ap/blog/what-does-salesforce-do/) — Agentic Enterprise 与 AI CRM 定义
2. [CRM Software from Salesforce](https://www.salesforce.com/crm/) — CRM 的定义与集中式客户数据
3. [What is Customer 360?](https://www.salesforce.com/blog/what-exactly-is-salesforce-customer-360/) — Customer 360 套件范围
4. [Sales Cloud](https://www.salesforce.com/sales/cloud/) — 活动、线索、账户与商机、预测、管道
5. [Service Cloud](https://www.salesforce.com/service/cloud/) — Case、Console、Knowledge、Contact Center、Field Service
6. [Revenue Cloud](https://www.salesforce.com/sales/revenue-lifecycle-management/) — 目录、定价、配置、报价、合同、订单、资产、订阅、计费
7. [Data 360 (Formerly Data Cloud)](https://www.salesforce.com/data/) — 零拷贝、身份解析、统一画像、激活
8. [How Agentforce Works](https://www.salesforce.com/agentforce/how-it-works/) — agent 构建、测试、部署、监控、编排
9. [Trust Layer](https://developer.salesforce.com/docs/ai/agentforce/guide/trust.html) — grounding、masking、toxicity、审计、零保留
10. [Salesforce Gives AI Agents Their Own Identity and a Shared Understanding of the Business](https://www.salesforce.com/uk/news/stories/agent-identity-business-context/) — Agent Identity、Scoped Access、Agent Memory（2026-12-03）
11. [Top Innovations in the Winter '27 Release](https://www.salesforce.com/news/stories/winter-2027-product-release-announcement/) — Winter '27 产品能力（2026-08-31）
12. [Standard Objects](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_list.htm) — 标准对象清单与 AccountContactRelation
13. [Account](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_account.htm) — Account 定义、merge、undelete
14. [Lead](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_lead.htm) — Lead 定义、转化字段
15. [Opportunity](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_opportunity.htm) — 阶段、概率、预测类别、ExpectedRevenue、区域排除
16. [Quote](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_quote.htm) — 报价、商机同步、价格手册、有效期
17. [Contract](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_contract.htm) — 合同状态、期限、结束日期
18. [Order](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_order.htm) — 订单与账户/合同关系、StatusCode
19. [Asset](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_asset.htm) — 资产定义、安装日期、数量
20. [Case](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_case.htm) — Case 状态、关闭、升级、SLA 起始
21. [Things to Know Before You Customize Matching Rules](https://help.salesforce.com/s/articleView?id=sales.matching_rules_considerations.htm&language=en_US&type=5) — 匹配规则上限与注意事项
22. [Managing Duplicate Records in Salesforce](https://resources.docs.salesforce.com/198/13/en-us/sfdc/pdf/salesforce_data_quality_duplicate_prevention.pdf) — 匹配规则、匹配键与索引
23. [Platform Sharing Architecture](https://architect.salesforce.com/docs/architect/fundamentals/guide/platform-sharing-architecture.html) — OWD、角色层级、共享规则、团队、手动共享
24. [Salesforce Security Guide](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/salesforce_security_impl_guide.pdf) — 对象级与记录级安全
25. [Sales Territories Implementation Guide](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/salesforce_implementing_territory_mgmt2_guide.pdf) — Territory2 与商机区域分配
26. [Collaborative Forecasts Implementation Guide](https://resources.docs.salesforce.com/latest/latest/en-us/sfdc/pdf/forecasts.pdf) — 预测类别、映射与预测类型
27. [Converting Leads](https://developer.salesforce.com/docs/atlas.en-us.246.0.apexcode.meta/apexcode/langCon_apex_dml_examples_convertlead.htm) — convertLead 创建 Account/Contact/Opportunity 或 Person Account
28. [QuoteLineItem](https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/object_reference/sforce_api_objects_quotelineitem.htm) — 报价行与 SubscriptionTerm
29. [BillingPeriodItem](https://developer.salesforce.com/docs/atlas.en-us.260.0.object_reference.meta/object_reference/sforce_api_objects_billingperioditem.htm) — 订阅账期与发票行
30. [Duplicate Rule Header](https://developer.salesforce.com/docs/platform/api-rest/guide/headers-duplicaterules.html) — REST 请求中的重复规则控制（API 52.0+）
31. [What Is CPQ?](https://www.salesforce.com/sales/cpq/what-is-cpq/) — CPQ 向收入管理的演进