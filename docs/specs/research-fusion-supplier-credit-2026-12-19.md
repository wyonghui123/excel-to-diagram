# Oracle Fusion Cloud 供应商信用与供应商风险管理研究报告

> 研究对象：Oracle Fusion Cloud Procurement（Supplier Management / Supplier Qualification Management / Purchasing）与 Financials Payables 中与“供应商信用”相关的供应商准入、资格评估、风险/绩效评估、采购与发票暂挂、应付余额监控能力。
> 资料基准：Oracle 官方公开文档 25B/25C/26B/26C 为主，辅以 Oracle Procurement 产品页、Oracle SCM 26B/26C 发布资料与 Oracle SQM 数据表；未公开的数据库表结构与内部实现不做臆测。
> 说明：本文只整理可溯源的公开事实，并附对自建元数据驱动 ERP 的建模启示；“供应商信用”在 Fusion 中并非单一产品对象，需先区分**供应商风险/资格**、**应付信用控制**与**供应链金融额度**三类概念。

---

## 1. 结论先行

1. **Fusion 没有与“客户信用管理（Customer Credit Management）”对称的独立供应商信用模块**：公开的 Procurement / Payables 文档中不存在“Supplier Credit Profile、供应商信用额度、信用授权、信用案例文件夹、可用信用实时公式”这一整套对象；客户信用位于 Receivables + Order Management，而供应商侧能力分散在 Supplier Management、Supplier Qualification Management、Purchasing、Payables 与 Reports 中[cite:1][cite:3][cite:15]。
2. **供应商侧最接近“额度控制”的是应付侧的单据限额与暂挂，而非采购前授信**：Supplier Site 的 Invoicing 页可设置发票金额上限（invoice amount limit），Invoice Validation 发现发票金额超限会给发票打上 Amount hold；Supplier Site 还可以设置 All invoices、Hold Unmatched Invoices、Hold Unvalidated Invoices、Hold All Payments 等发票/付款暂挂[cite:2][cite:3]。
3. **采购侧的主控制是供应商/站点级暂挂与业务关系状态**：Supplier Site 在 Purchasing 页维护 hold controls（如 Hold All New Purchasing Documents 与 Hold Reason），在 Invoicing 页维护发票/付款 hold；Site 必须存在有效的 Site Assignment 才能创建采购订单或发票等交易[cite:2][cite:4][cite:19]。
4. **“供应商信用/资质”在 Fusion 中主要通过 Supplier Qualification Management（SQM）承接**：以 Qualification Area 为问题容器，组合为 Qualification Model / Initiative / Questionnaire，支持评分（权重合计 100）、knockout score、自动评分与结果区间（Outcome），并带有效期（Expiration Period）、到期提醒（Expiration Reminder）、到期自动再认证与响应自动再认证[cite:6][cite:7][cite:9]。
5. **供应商风险与绩效是“评估 + 证据 + 监控”而非“信用额度预占”**：Oracle Procurement 产品页把供应商数据（认证、财务指标）、记分卡/评估/激励、结构化风险评估（财务、合规、ESG、网络安全等）列为 Supplier Management 能力[cite:1]；26A 的 Supplier Qualification Workspace 进一步用智能体汇总资格覆盖、合规风险与不利结果，并给出合规/财务可行性/可持续/供应能力建议[cite:16]。
6. **准入阶段可接入第三方数据源做核验**：26B 支持在 Supplier Registration 中接入 Moody's 搜索与数据补全[cite:18]；26C 支持通过 Sovos TINCheck 在供应商入驻时校验税号注册信息[cite:17]。
7. **应付余额分析属于报表/监控，不是实时额度占用**：Payables 提供 Supplier Balance Aging Report、Payables Trial Balance Report 等预定义报表，用于查看未付发票账龄与按供应商/负债科目的余额；这不构成采购或发票提交时的信用额度预占[cite:15]。
8. **不要与供应链金融（SCF）额度混淆**：Oracle Banking Supply Chain Finance 有独立的 Limits Structure，额度实体可选 Buyer / Supplier / Product / Program 等；那是银行供应链金融产品，不是 Fusion ERP Procurement/Payables 的标准供应商信用对象[cite:20]。

对自建平台的直接启示：**如果我们要做“供应商信用”，应先定义业务语义**——是供应商准入/风险评级（对应 SQM + 风险属性）、还是采购/应付敞口限额（Fusion 核心没有现成对象，需要自建）、还是付款/发票控制（对应 Invoice amount limit + site holds）。三者对象、门禁点和数据来源不同，不能简单把客户信用模型镜像到供应商表上。

---

## 2. 概念边界：Fusion 中的三类“供应商信用”

| 语义 | 业务问题 | Fusion 对应载体 | 是否等于“信用额度” |
|---|---|---|---|
| 供应商资格 / 风险 / 绩效 | 这个供应商是否合规、财务是否稳健、能否持续供货？ | Supplier Qualification Management（Qualification Area / Model / Assessment / Round / Outcome）、Supplier Management 风险属性与绩效评估[cite:1][cite:6][cite:10] | 否，属于准入与持续监控，不是可用额度 |
| 应付信用控制（我方对供应商的付款/开票控制） | 是否允许继续下 PO、是否允许发票入账/付款？ | Supplier Site 级 Purchasing/Invoicing holds、Invoice Amount Limit、User-Defined Holds、Invoice/Payment holds[cite:2][cite:3][cite:12] | 部分近似，但落在发票验证与付款选择，不是 PO 提交前的授信占用 |
| 供应链金融额度 | 银行/保理/买方融资给供应商/买方的融资上限 | Oracle Banking Supply Chain Finance 的 Limits Structure（独立产品）[cite:20] | 是金融额度，但不属于 Fusion ERP 核心 |

> 结论：Fusion 核心 ERP 中没有一个“供应商信用档案 + 额度 + 信用授权”的统一对象；对标 Fusion 时应按上述三类拆分，而不是寻找不存在的“Supplier Credit Management”页面。

---

## 3. 供应商主数据与站点级控制

### 3.1 供应商与 Supplier Site 的关系

Supplier Site 表示采购业务单元（Procurement BU）与供应商之间的业务关系，站点上维护采购、收货、发票、付款等控制与条款；一个供应商可有多个站点，站点可在不同 Procurement BU 中创建[cite:2]。

Site 的常见页签与能力[cite:2]：
- **General**：额外标识（如客户在我方编号、替代站点名、税务报告标识）；
- **Purchasing**：采购条款、通信信息、self-billing、运费、hold controls；
- **Receiving**：超收/提前收货容差、收货路由等；
- **Invoicing**：发票币种、付款币种、发票相关 hold、匹配审批级别、付款条款、付款日期基础、第三方付款关系等；
- **Payments**：供应商银行账户、首选付款方式等；
- **Site Assignments**：哪些 Client BU 可使用该站点采购与开票；
- **Qualifications**：查看供应商的评估与资格结果（SQM 在站点侧的挂载点）。

**交易前提**：每个供应商站点必须有 active 的 Site Assignment，否则无法针对该站点创建采购订单或发票等交易；若站点分配不存在或失效，不能在该站点建交易[cite:2]。这相当于供应商侧最基础的“准入开关”。

### 3.2 供应商/站点级暂挂（Holds）

Fusion 在供应商站点上同时提供采购侧与应付侧的 hold 控制：

- 采购侧：Purchasing 页维护 **Hold All New Purchasing Documents**、Hold Reason 等；24C What's New 明确这些站点属性属于 Hold Controls Changed 审批属性可检测的变更项[cite:4][cite:19]。
- 应付侧：Invoicing 页维护发票与付款相关暂挂，包括：
  - **Invoice amount limit**：发票验证时，若发票金额超过站点指定上限，Invoice Validation 会置 **Amount hold**，可人工释放[cite:3]；
  - **All invoices**：阻止在 Payment Process Request 或 Quick Payment 中选择该站点付款（在 Supplier Sites on Payment Hold 区域可见），不可人工释放[cite:3]；
  - **Hold Unmatched Invoices**：未匹配到采购订单/收货/消耗对账时，Invoice Validation 置 **Matching required hold**，可人工释放[cite:3]；
  - **Hold Unvalidated Invoices**：启用后，对新创建发票在 Invoice Validation 放置 **Supplier hold**；此前已创建并验证的发票仍可支付[cite:3]；
  - **Hold All Payments**：不在发票上落 hold，但该站点发票不可被选入付款（满足验证/审批条件的发票可人工付款）[cite:3]。
- 在 U.S. Federal Financials 场景中，SAM 注册过期/删除会把站点的采购与发票暂挂属性置为 Yes，且官方说明站点级采购与付款暂挂在 **Configure Procurement Business Function 的 Enforce supplier hold 设置启用时**才生效[cite:5]。这说明 Fusion 的 hold 体系是**属性开关 + 业务功能参数 + 下游流程执行**的组合，而不是信用额度计算。

### 3.3 站点 hold 的建模特征

- **挂载层级**：hold 定义在 Supplier Site（按站点/业务单元），不是全集团统一信用档案；
- **执行点**：采购单/发票/付款各自读取站点属性，阻塞发生在具体业务节点；
- **无统一敞口计算**：公开文档未见把 PO 未收货、未开票、AP 未清等汇总后与 hold 阈值做实时比较的“供应商可用信用”公式；Invoice Amount Limit 是针对**单张发票金额**的阈值，不是累计敞口上限[cite:3]。
- **可审计性**：24C 将 Hold All New Purchasing Documents、Hold Reason、Hold All Invoices、Hold Unmatched Invoices、Hold Unvalidated Invoices、Payment Hold Reason 纳入审批检测的变更属性，适合做审批/审计触发条件[cite:4]。

---

## 4. 应付侧：发票金额上限、用户自定义 Hold 与余额报表

### 4.1 发票金额限制与用户自定义 Holds

- Supplier Site 的 Invoice amount limit 是站点级静态阈值；Invoice Validation 超限自动置 Amount hold，调整发票金额、修改站点上限或人工释放后可继续[cite:3]。
- 24D 起，Payables 支持 **User-Defined Holds on Payables Invoices**：Hold 评估发生在发票导入和验证阶段，覆盖电子发票、IDR、供应商门户等来源；系统按可配置规则集评估发票，命中则按规则结果放置 hold[cite:12][cite:13]。官方示例：对“未引用 PO 的发票”配置规则，规则条件为 `Unmatched invoice amount > 5000 USD` 且 `PO Matched = No`，命中后放置 `Amount Limit` 名称的 hold[cite:12]。
- 这意味着 Fusion 的应付控制是**规则驱动的发票级 hold**，可做金额/币种/业务单元/PO 匹配等条件，但仍不是“供应商信用额度预占/释放”对象。

### 4.2 发票类型与供应商贷项/借项

Fusion Payables 的发票类型包含[cite:14]：
- **Prepayment**：向供应商预付的款项，验证后初始状态为 Unpaid；
- **Credit memo**：供应商为已提供商品/服务出具的贷项；
- **Debit memo**：供应商未出贷项时由我方记录的借项；
- 以及标准发票、预扣税发票等。

供应商信用在应付单据层面表现为 Credit Memo / Debit Memo 与 Prepayment，而不是供应商信用额度；它们参与应付余额与核销，但公开文档未将其描述为可循环占用的“供应商信用额度”[cite:14]。

### 4.3 应付余额与账龄报表

Oracle Fusion Payables 预定义报表包括[cite:15]：
- **Supplier Balance Aging Report**：按账龄区间列出未付供应商发票；
- **Payables Trial Balance**：按供应商与负债科目列出未付/部分付款发票；
- **Payables Invoice Aging Report**、**Payables Invoice Register** 等；
这些属于事后/期间分析与对账工具，可用于监控供应商欠款集中度与逾期，但不作为下单前的实时授信检查。

### 4.4 为什么说 Fusion 核心没有“供应商信用额度”

综合 Procurement 与 Payables 公开文档：
- 没有 Supplier Credit Profile、Credit Limit、Credit Currency、Tolerance、Credit Authorization、Credit Case Folder 等对象；
- 供应商侧额度相关字段仅见站点级 **Invoice Amount Limit** 与 hold 属性，以及供应商发票/付款条款；
- 客户信用管理文档中的“可用信用 = 额度 − 未结余额 − 未结授权”公式只存在于 Receivables / Order Management 的客户信用场景，不适用于供应商[cite:3][cite:15]。
因此若业务希望“控制对单个供应商的总敞口”，需要自建供应商信用/敞口模型，而不是照搬 Fusion 的供应商配置。

---

## 5. 供应商资格管理（SQM）：Fusion 的“供应商信用/准入”核心

### 5.1 对象与流程

Oracle Supplier Qualification Management 是 Oracle Fusion Cloud Procurement 的组成部分，用于收集供应商信息、评估供应商资格与能力、监控业务政策合规性并保存支持性文档[cite:9]。

核心对象链：
1. **Question / Qualification Area**：Qualification Area 是问题容器，用于评估供应商某一方面的能力（例如 Financial Viability）；包含 Revision、Owner、Status（Draft/Active/Inactive/Archived）、Qualification Area Level（仅 Supplier Site 或 Supplier + Site）、Expiration Period、Attachments、Scoring、Outcomes 等属性[cite:6][cite:7]。
2. **Qualification Model**：一个或多个 Qualification Area 的容器，用于对供应商做综合评估（Assessment）；创建 Assessment Initiative 时选择一个 Qualification Model，系统用其中的问题生成问卷并发送给供应商与内部响应者[cite:10]。
3. **Initiative / Questionnaire**：资格征集/评估行动，向供应商及内部响应者发放问卷；问卷支持条件问题、多选等响应类型[cite:9][cite:10]。
4. **Qualification / Assessment 结果**：所有响应者提交后，由评估人审阅；若所有评估人批准，则为该 Qualification Area 创建 Qualification；Assessment 需先评完其下所有 Qualification 再评 Assessment[cite:6][cite:11]。
5. **Qualification Rule Set**：按供应商生命周期节点（如准入注册）决定加载哪些 Qualification Area 以动态生成问卷；规则集由一个或多个 Qualification Area 组成[cite:8]。

### 5.2 评分与结果判定

Qualification Area 启用 Scoring 后[cite:6][cite:7]：
- 必须至少有一个定义了评分的问题，且每个评分问题需设置 Weight；同一个 Qualification Area 内评分问题权重合计必须等于 100；
- 可设置 **Knockout score**：任何必答问题的响应未达到 knockout score，则该资格判定为不可接受结果；必须定义一个专门的 knockout outcome；
- 可定义多个 Outcome（如 Best / Acceptable / Unacceptable）；启用评分时需为每个 Outcome 指定 From Score / To Score 区间，总分落入区间即映射到对应 Outcome；
- 支持 **Automatic Evaluation**：按评分规则自动判定 Outcome；可配置对特定 Outcome 通知 Qualification Owner；
- 支持 **Information only**：该 Qualification Area 不产生结果、不影响资格结论（用于仅收集信息）。

### 5.3 有效期、提醒与自动再认证

- **Expiration Period**：在 Qualification Area 上设置资格有效期默认值，Qualification Owner 可按单个资格覆盖；自动评估时可用 Qualification Duration 从评估日推算资格结束日[cite:6][cite:7]。
- **Expiration Reminder**：默认到期前提醒天数（示例 30 天），到期前自动向资格负责人发提醒，以便及时续期/再认证[cite:7][cite:9]。
- **Automatic Requalification on expiration**：当前资格已过期或进入到期提醒期时，自动发起再认证，保持供应商资格持续有效[cite:6][cite:7]。
- **Automatic Requalification on new response**：有新的问卷响应时自动再认证，使有效资格基于最新信息[cite:6][cite:7]。
- 22B 起支持内部 Survey 类资格到期自动发起再认证，用于持续收集内部反馈[cite:7]。

### 5.4 共享与可见性

Qualification Area 支持 **Share Qualification with Supplier**，可选择向供应商披露 Summary（结果、起止日期）、Supplier response、Internal response 或 Note 等不同层级的信息；这适合做供应商门户中的“资格状态/信用资质透明化”[cite:6]。

### 5.5 与采购/应付的联动现状

- Supplier Site 的 Qualifications 页签可查看该供应商的评估与资格结果[cite:2]；
- 公开文档将 SQM 定位为“资格与合规管理 + 到期提醒/再认证”，但未显示其直接输出“可用信用额度”给 Purchasing/Payables 做额度占用；若我们要做“资格过期/不合格 → 自动暂停下单/付款”，需要自建门禁规则把资格状态连接到站点 hold/审批/采购订单校验。

---

## 6. 供应商绩效、风险与外部核验

### 6.1 Oracle Procurement 产品页披露的 Supplier Management 能力

Oracle Fusion Cloud Procurement 的 Supplier Management 能力包括[cite:1]：
- 供应商自助门户（collaboration、onboarding、transaction processing）；
- 集中管理供应商数据，包括认证（certifications）与财务指标（financial metrics）；
- 使用记分卡、评估与激励机制（scorecards, evaluations, incentives）跟踪和改进供应商绩效；
- 通过结构化评估评估供应商风险属性，减少业务中断；
- 监控并降低供应商在财务、合规、环境、社会、治理与网络安全等领域的风险。

> 公开实施文档中可直接核到的是 SQM 的问卷/资格/评估/评分模型与结果；产品页所述“scorecards/incentives”的具体对象、表单与 API 细节在本次检索到的公开文档中披露有限，实施前需用实际环境或实施指南再核。

### 6.2 26A Supplier Qualification Workspace（Agentic AI）

Oracle Fusion Cloud SCM 26A 引入 Supplier Qualification Workspace（Fusion Agentic Application）[cite:16]：
- 自动汇总战略供应商的合规问题、新兴风险与资格进度；
- 按供应商层级组织资格覆盖，对不利结果或缺失资格的供应商优先呈现；
- 给出覆盖合规、财务可行性、可持续性与供应能力的建议；
- 目标是让采购团队更早看到风险并更快行动，而不是替代人工审批或自动修改额度。

### 6.3 入驻阶段的外部数据核验

- **26B**：Supplier Registration 可接入 **Moody's** 作为第三方可信数据提供方，用于供应商档案搜索与数据补全/验证[cite:18]；
- **26C**：通过 **TINCheck by Sovos** 在供应商入驻时校验税号注册信息，提升合规性、降低欺诈与采购治理风险[cite:17]。
- 这说明 Fusion 的“供应商信用/风险”在准入阶段强调**外部财务/合规数据验证**，而非内部信用额度预占。

---

## 7. 对自建平台的建模启示

### 7.1 先定义业务蓝图（三选一或组合）

| 业务目标 | 建议对象域 | 门禁点 |
|---|---|---|
| 供应商准入/合规/风险评级 | 供应商信用/风险档案 + 资格问卷/评估/评分 + 文档/认证有效期 + 风险事件 | 供应商注册/准入、资格到期、采购订单提交/审批 |
| 控制对供应商的采购/应付敞口 | 供应商信用档案（额度/币种/容忍度/单笔上限/范围）+ 实时敞口派生 + 特批 | 采购订单提交/审批、发票验证、预付款申请、付款批次 |
| 控制发票/付款操作风险 | 供应商站点 hold/状态 + 发票级规则 hold + 付款阻断 | 发票导入/验证、付款选择/付款执行 |

> 建议不要只做“额度”而没有“资格/风险”，也不要只做“资格”却声称覆盖了采购额度；先把这三类对象的边界写进 spec。

### 7.2 建议对象拆分（逻辑模型，供后续 spec 裁剪）

| 对象 | 关键字段/职责 | 借鉴 Fusion 的点 |
|---|---|---|
| `supplier_credit_profile` / `supplier_risk_profile` | supplier/site/procurement_org 作用域、effective_from/to、credit_status/hold、risk_grade、credit_limit、single_po_limit、credit_currency、tolerance_pct、include_in_check、review_cycle、last/next_review_date、owner/analyst | 借鉴客户信用档案的 effective-dated 与作用域；Fusion 供应商侧仅站点级控制，作用域建议显式支持 supplier/site/采购组织 |
| `supplier_qualification_area` | 名称、revision、owner、status、适用层级（supplier/site/both）、expiration_period、expiration_reminder_days、auto_requalify_on_expiration/on_new_response、enable_scoring、knockout、share_level、info_only | 对齐 SQM Qualification Area[cite:6][cite:7] |
| `supplier_qualification_question` / `question_score` / `outcome` | 问题、权重（合计 100）、knockout_score、Outcome 及 From/To 分数区间、自动评估标记 | 对齐 SQM 评分/结果模型[cite:6] |
| `supplier_qualification_model` / `initiative` / `response` / `qualification` | Model 组合多个 Area；Initiative 发送问卷；响应收集（供应商/内部）；资格记录含 start/end、outcome、owner、automatic_requalify、revision | 对齐 Model/Assessment/Initiative 流程[cite:6][cite:10][cite:11] |
| `supplier_risk_assessment` / `supplier_performance_scorecard` | 结构化风险属性（财务/合规/ESG/网络安全等）、评估期间、评分/等级、证据附件、改进动作/激励 | 对齐产品页能力[cite:1]；具体字段需自建 |
| `supplier_external_validation` | 第三方数据源（如工商/税务/征信/财务数据）、核验结果、时间、有效期、证据 | 对齐 26B Moody's / 26C TINCheck 思路[cite:17][cite:18] |
| `supplier_credit_check_log` / `supplier_credit_release_request`（若做额度门禁） | 检查请求/决策/原因/快照/补算；特批申请与审批 | 可复用客户信用 P0 的检查日志/特批放行模式，但口径改为采购/应付敞口 |
| `supplier_hold` / 站点级状态 | hold 类型（采购/发票/付款/付款批次）、原因、范围、生效/释放时间、操作者、审批引用 | 对齐 Fusion 站点 holds 与 24C 变更检测[cite:2][cite:3][cite:4] |

### 7.3 如果要做“供应商信用额度”，建议的敞口口径（自建，不是 Fusion 现成）

Fusion 核心没有供应商可用信用公式；自建时应结合我方采购/应付事实源明确口径，例如（需按业务确认后写进 spec）：

```
供应商采购/应付敞口（折算到信用币种）
= 已提交/已批准未收货未开票 PO 承诺
+ 已收货未开票（GRIR / 供应商未开票台账）中尚未进入应付的部分
+ 已过账未付应付发票（含未到期/逾期，按方向带符号）
+ 未核销预付款（Prepayment）
− 供应商贷项（Credit Memo）已核销部分（按业务口径）
```

原则：
1. **事实源派生而非手工余额**：从 PO、收货、未开票/GRIR、AP 发票/付款计划、预付款实时或近实时派生；如落快照必须可重建、可对账；
2. **作用域**：明确按 supplier + procurement org/site 还是集团共享；Fusion 站点级控制提示我们至少支持站点/采购组织维度；
3. **门禁点**：采购订单提交/审批前检查额度；发票验证/预付款申请/付款批次可作为二道防线；与 Fusion “发票金额上限 → Amount hold” 对齐，但将单张发票阈值扩展为可配置规则；
4. **特批与暂挂分离**：额度超限走特批/放行请求；信用/风险暂挂（hold）走独立状态与原因，不能混为“额度=0”；
5. **资格/风险联动**：资格过期、风险评级降级、外部核验失败可自动或人工触发采购/发票/付款 hold，但需保留人工释放与审计轨迹（对齐 Fusion 站点 hold + 审批变更检测）。

### 7.4 与现有客户信用 P0 的关系

- 可复用的工程能力：effective-dated profile、检查日志、特批放行请求/审批回调、汇率折算、实时聚合 SQL、日志/诊断接口、守卫拦截器模式；
- **不能直接复制的业务假设**：
  - 客户信用公式是“订单未开票 + 发票未核销 + 逾期”，供应商侧敞口包含采购承诺、未开票收货/GRIR、预付款等，方向也不同（我方欠供应商 vs 客户欠我方）；
  - 客户信用有 Order Management 提交检查与 Credit Authorization 授权占用；Fusion 供应商侧没有对应“信用授权”对象，更多是站点 hold/发票金额限制/资格有效期；
  - 客户信用有 Credit Case Folder 与评分模型；供应商侧更接近 Qualification/Assessment/Performance Scorecard，需要独立的模板、评分与再认证流程；
  - 供应商风险强调外部数据核验（Moody's/TINCheck/征信等）与持续监控，而不是一次性授信。

### 7.5 优先级建议

- **P0**：供应商信用/风险档案（作用域、有效期、状态/hold、风险等级、复核周期）+ 资格到期/风险评级门禁（PO 提交/审批前校验）+ 站点级 hold 状态与审计；如需额度，先实现“单笔 PO/发票金额上限”与“站点/供应商 hold”这两类可控检查；
- **P1**：实时供应商敞口派生（PO 承诺 + GRIR/未开票 + AP + 预付款）+ 检查日志 + 特批放行；
- **P2**：SQM 完整问卷/评分/模型/再认证、绩效记分卡、第三方财务/税务数据核验、AI 风险摘要与建议（只建议不自动改额度/不自动解 hold）。

---

## 8. 资料缺口与版本说明

1. Fusion 公开文档主要描述业务对象语义、页面行为与流程，**供应商/应付相关内部表结构、索引、并发锁、REST 字段全集**未公开；本文逻辑模型是设计建议，不是 Oracle 内部表结构反推。
2. Oracle Procurement 产品页提到的“scorecards / evaluations / incentives / 风险属性”在本次检索到的公开实施文档中能直接核到的是 SQM 的 Qualification Area / Model / Assessment / 评分与结果；**绩效记分卡与激励的具体页面/对象/API 细节**公开资料不足，实施前需核实施指南或实际环境。
3. “Invoice amount limit”是 Supplier Site 发票金额阈值，官方文档明确其触发 Amount hold；但它**不是累计授信额度**，本文未将其表述为供应商可用信用。
4. “Hold All Invoices / Hold All Payments”等站点暂挂在公开文档中描述为站点级控制；在不同 Offering/国家本地化（如 U.S. Federal Financials 的 SAM）下，可能还受 `Enforce supplier hold` 等业务功能参数影响，实施前需确认所启用 Offering 与参数[cite:5]。
5. Oracle Banking Supply Chain Finance 的 Limits Structure 与 Fusion ERP 的供应商管理是不同产品线；如业务实际需要的是供应链金融/保理额度，应另行研究该产品而不是套用 Procurement/Payables 模型[cite:20]。
6. 版本：主要参考 25B/25C/26B/26C 文档与 24C/24D What's New；旧版 Oracle Supplier Management 11g 资料（如 RFI 绩效评估）仅作历史背景，未作为 Fusion 现网对象依据。

---

## 9. 来源

1. [Oracle Fusion Cloud Procurement — Supplier Management 能力（产品页）](https://www.oracle.com/erp/procurement/)
2. [Oracle Fusion Cloud Procurement 25C — Supplier Sites and Supplier Site Assignments](https://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/supplier-sites-and-supplier-site-assignments.html)
3. [Oracle Fusion Cloud Financials 25B — Payables: Types of Holds](https://docs.oracle.com/en/cloud/saas/financials/25b/fappp/types-of-holds.html)
4. [Oracle Fusion Cloud Procurement 24C What's New — Hold Controls Changed approval attribute](http://docs.oracle.com/en/cloud/saas/readiness/scm/24c/proc24c/24C-procurement-wn-f31814.htm)
5. [Oracle Fusion Cloud Financials 26B — U.S. Federal Financials: Run the Process to Update SAM Trading Partner Information](http://docs.oracle.com/en/cloud/saas/financials/26b/fauus/run-the-process-to-update-sam-trading-partner-information.html)
6. [Oracle Fusion Cloud Procurement 26B — Qualification Areas](https://docs.oracle.com/en/cloud/saas/procurement/26b/oaprc/qualification-areas.html)
7. [Oracle Fusion Cloud Procurement 25C — Create a Qualification Area](https://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/create-a-qualification-area.html)
8. [Oracle Fusion Cloud Procurement 26B — Oracle Supplier Qualification Rule Sets](https://docs.oracle.com/en/cloud/saas/procurement/26b/oaprc/supplier-qualification-rule-sets.html)
9. [Oracle Fusion Cloud Supplier Qualification Management 数据表（PDF）](https://www.oracle.com/europe/a/ocom/docs/applications/erp/oracle-supplier-qualification-management-cloud-ds.pdf)
10. [Oracle Fusion Cloud Procurement 26C — How You Use Qualification Models](https://docs.oracle.com/en/cloud/saas/procurement/26c/oapro/how-you-use-qualification-models.html)
11. [Oracle Fusion Cloud Procurement 24D — How Qualifications Are Evaluated](http://docs.oracle.com/en/cloud/saas/procurement/24d/oaprc/how-qualifications-are-evaluated.html)
12. [Oracle Fusion Cloud Financials 26B — How You Configure User-Defined Holds](http://docs.oracle.com/en/cloud/saas/financials/26b/fappp/how-you-configure-user-defined-holds.html)
13. [Oracle Fusion Cloud Financials 24D What's New — User-Defined Holds on Payables Invoices](http://docs.oracle.com/en/cloud/saas/readiness/erp/24d/fins24d/24D-fin-wn-f34439.htm)
14. [Oracle Fusion Cloud Financials 23C — Invoice Types](https://docs.oracle.com/en/cloud/saas/financials/23c/fappp/invoice-types.html)
15. [Oracle Fusion Cloud Financials 25B — Oracle Fusion Payables Predefined Reports](https://docs.oracle.com/en/cloud/saas/financials/25b/fappp/oracle-fusion-payables-predefined-reports.html)
16. [Oracle SCM Blog — Supplier Qualification, Meet Agentic AI](https://blogs.oracle.com/scm/supplier-qualification-meet-agentic-ai)
17. [Oracle SCM Blog — Oracle Fusion Cloud SCM 26C: Practical Innovation Across the Supply Chain（TINCheck by Sovos）](https://blogs.oracle.com/scm/oracle-fusion-cloud-scm-26c-practical-innovation-across-the-supply-chain)
18. [Oracle Fusion Cloud SCM 26B Spotlight（PDF，Moody's 供应商注册数据校验）](https://download.oracle.com/ocomdocs/global/apps_26B/scm/generic/spot/SCM_26B_Spotlight.pdf)
19. [Oracle Fusion Cloud Procurement 26D REST API — Get one supplier site（HoldAllInvoicesFlag / HoldAllNewPurchasingDocumentsFlag）](http://docs.oracle.com/en/cloud/saas/procurement/26d/fapra/op-suppliers-supplierid-child-sites-suppliersiteid-get.html)
20. [Oracle Banking Supply Chain Finance — Create Limits Structure](https://docs.cloud.oracle.com/en/industries/financial-services/banking-supply-chain-finance-cloud/14.8.0.0.0/sfcsc/create-limits-structure.html)
