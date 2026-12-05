# Oracle Fusion Cloud 供应商生命周期管理研究报告

> 研究对象：Oracle Fusion Cloud Procurement 中的 Supplier Lifecycle Management（供应商生命周期管理）及其关联的 Supplier Registration、Supplier Qualification Management（SQM）、Supplier Portal、Supplier Performance / Risk 能力。
> 资料基准：Oracle 官方文档 24A–26A 版、Oracle 官方数据手册、Oracle SCM 官方博客（2026-08）。
> 说明：本文只陈述可溯源的公开事实，并在第 9 节显式标注资料缺口；未公开的内部表结构不做推测。

---

## 1. 结论先行

Oracle Fusion 的“供应商生命周期管理”不是单一页面或单一模块，而是一组围绕**供应商主数据 + 业务关系 + 资格认证 + 绩效/风险 + 门户协作**的连续流程：

1. **注册与准入**：外部自助注册或内部代注册，经查重与审批后生成供应商主档；供应商先以 `Prospective`（潜在供应商）身份存在，获得业务后才晋升为 `Spend Authorized`（可发生采购支出）[cite:1][cite:2]。
2. **资格认证**：以“问题库 → 资格领域 → 评分模型 → 资格计划/倡议 → 问卷应答 → 评估打分 → 结论 + 有效期”的链条运行，结论到期自动提醒并触发再认证；资格结论可直接用于寻源邀请名单过滤[cite:4][cite:5]。
3. **绩效与风险**：通过评估（Assessments）、评分卡、激励与风险属性（财务、合规、ESG、网络安全等）对供应商进行周期性评价，并可对不合格供应商执行采购暂停（Purchasing Hold）[cite:6][cite:8][cite:12]。
4. **门户协作**：供应商在门户自助维护档案、发起变更申请、参与问卷与谈判、协同协议与发票[cite:7][cite:15]。
5. **主数据模型**：供应商是**全局实体**，不属于某个业务单元；业务单元通过 `Site` 建立关系并施加交易控制，地址、联系人、银行账户、税务登记按供应商/地址/站点三级建模[cite:3]。

对自建平台的启示是：**把“注册单”“供应商主档”“业务关系”“资格结论”“绩效评估”拆成不同对象与状态机**，而不是用一张供应商表上的一个 `status` 字段承载全部生命周期语义。

---

## 2. 产品边界与能力组成

Oracle 官方资料中，“Supplier Lifecycle Management”作为能力集合出现，具体由以下部分构成：

| 能力块 | 主要载体 | 说明 |
|---|---|---|
| 供应商注册 | Supplier Registration（外部自助 / 内部代注册） | 采集企业信息、联系人、地址、银行账户、业务分类、产品服务、问卷与附件，进入审批[cite:1] |
| 供应商主数据 | Oracle Supplier Model | 全局供应商 + 地址 + 站点 + 联系人 + 银行/税务 + 分类 + 产品服务[cite:3] |
| 资格认证 | Supplier Qualification Management（SQM） | 问题库、资格领域、评分模型、资格计划、问卷、评估、结论与有效期[cite:5] |
| 绩效评估 | Supplier Assessments / Performance Evaluation | 内部干系人评价、评分卡、加权得分、结论锁定[cite:8][cite:9] |
| 风险与暂停 | 风险属性评估 + Purchasing Hold | 财务、合规、ESG、网络安全等维度；不合格可暂停采购[cite:6][cite:12] |
| 门户协作 | Supplier Portal | 档案自助维护、变更申请、协议协同、电子发票[cite:7] |

需要区分“产品能力”与“授权打包”：较早版本的 Oracle Supplier Management 文档明确，管理新供应商资格需要有效的 Supplier Lifecycle Management 许可[cite:17]。不同版本与云合同的授权边界可能变化，落地前应以当前合同与 Oracle 官方授权说明为准（见第 9 节）。

---

## 3. 生命周期主线

### 3.1 阶段模型

| 阶段 | 触发 | 关键动作 | 结果状态 |
|---|---|---|---|
| 发现与邀请 | 采购方邀请 / 供应商自荐 | 生成注册链接、发送邀请 | 注册草稿 |
| 注册提交 | 外部自助或内部代注册 | 填写企业信息、联系人、地址、银行、分类、产品服务、问卷、附件 | `Draft` / 已提交待审批 |
| 审批与查重 | 提交后进入审批流 | 名称、D-U-N-S、税号查重；审批人可编辑（银行账户除外） | `Pending Approval` → `Approved` / `Rejected` |
| 主档创建 | 审批通过 | 自动创建供应商记录；联系人用户账号进入身份系统开通 | `Prospective` |
| 资格认证 | 准入或周期性复评 | 发送资格问卷、回收应答、评估打分 | 资格结论 + 有效期 |
| 授标与晋升 | 谈判授标 / 手动晋升 | 潜在供应商获得业务前必须转为可支出供应商 | `Spend Authorized` |
| 交易执行 | 采购订单、发票 | 只有 Spend Authorized 可下单与开票 | 正常交易 |
| 绩效与风险 | 周期评估 / 风险事件 | 评分卡、评估、风险属性复核 | 结论、改进或暂停 |
| 变更 | 供应商或采购方发起 | 档案变更申请与审批 | 主档更新 |
| 退出/合并 | 停用、合并、终止 | 合并供应商、停用站点 | `Inactive` / 合并后失效 |

### 3.2 两个业务关系状态是生命周期主轴

Oracle 将供应商业务关系定义为两类[cite:2][cite:3]：

- **Prospective（潜在）**：可参与寻源谈判与供应商资格认证，但**不能**下单、开票；且该状态下站点档案（Site Profile）不可见。
- **Spend Authorized（可支出）**：可进行订购与开票，站点可见并带交易控制。

潜在供应商在谈判中被授标时，谈判会进入 “Award Completion in Progress”，系统向供应商经理发起可支出授权请求；只有授权完成后才能创建采购单据；若授权被拒，谈判状态回退[cite:2]。这意味着：**“能不能交易”是业务关系状态与站点交易控制的联合判定，不是合同或订单模块自行决定。**

---

## 4. 供应商主数据模型

Oracle 的供应商模型有几个关键设计[cite:3]：

1. **供应商是全局实体**，不创建在业务单元或其他组织上下文中。
2. **业务单元通过 Site 建立关系**：Site 承载该采购业务单元与供应商之间的交易控制；一个 Site 必须关联且仅关联一个地址，同一地址可对应多个 Site（常见于多个采购业务单元从同一供应商采购）。
3. **地址、站点、联系人、杂项信息四组属性**：
   - 地址：联系人、银行账户、税务登记、站点、DFF；
   - 站点：交易控制、银行账户、业务单元分配（Site Assignments）、DFF；
   - 联系人：联系地址、用户账号、DFF；
   - 杂项：银行账户、税务登记、产品与服务、业务分类、DFF。
4. **银行账户与税务登记可在三级维护**：供应商级、地址级、站点级。
5. **联系人与地址是多对多**：联系人关联地址后，隐式关联使用该地址的所有站点，形成“站点联系人”，采购单据可选择站点联系人。

注册单采集的档案范围与上述模型对应：企业信息、联系人及用户账号、地址、业务分类（如少数族裔、小企业等多元化认证）、银行账户（按国家布局呈现路由号/分行代码等）、产品与服务类别、问卷、附件、DFF[cite:1]。

---

## 5. 注册与准入流程

### 5.1 外部自助注册

- 采购方在“配置采购业务职能”页面获取两类注册 URL（潜在供应商 / 可支出供应商），URL 内含业务关系与邀请采购业务单元的加密值[cite:1]。
- 供应商在起始页输入邮箱获取一次性访问码，用于人机校验与邮箱真实性验证；可凭邮箱与访问码回到未完成的注册继续填写[cite:1]。
- 注册页依次采集：企业信息（国家为必填并驱动后续默认值与 UI 规则）、联系人、联系人用户账号、地址、业务分类、银行账户、产品与服务、问卷、附件；提交时进行完整性校验并返回注册请求号[cite:1]。

### 5.2 内部代注册

自助采购用户、供应商管理员可代供应商提交注册；品类经理在寻源谈判中可发起经典内部注册[cite:1]。

### 5.3 审批、查重与主档创建

- 审批由 Approval Management Service 路由；审批规则分别在“管理供应商注册审批 / 管理内部供应商注册审批”任务中维护[cite:1]。
- 审批过程中校验公司名称、D-U-N-S（如提供）与税号，防止重复供应商[cite:1]。
- 默认审批人为邀请采购业务单元下具有供应商管理员（潜在供应商）或供应商经理（可支出供应商）角色的采购代理；审批人可编辑注册内容，但**银行账户不可编辑**[cite:1]。
- 审批通过后自动创建供应商记录；联系人若申请用户账号，则向身份管理系统发起开通；潜在供应商批准后可用于寻源与资格活动；可支出供应商还需再走一轮可支出授权审批[cite:1]。
- 注册请求状态覆盖：`Draft`、`Pending Approval`、`Approved`、`Rejected`，以及主档创建失败时的 `Error`；失败可从“管理供应商注册请求”页查看错误详情、修复后重试[cite:1][cite:14]。
- 待审批请求可凭“重提供应商注册请求”权限重启审批，并记录重提原因到审批历史[cite:15]。

---

## 6. 资格认证（Supplier Qualification Management）

### 6.1 对象链条

SQM 的核心对象与流程为[cite:4][cite:5][cite:16]：

| 对象 | 作用 |
|---|---|
| 问题（Question） | 支持条件显示、多选等多种应答类型；可沉淀到问题库复用 |
| 资格领域（Qualification Area） | 将相关问题组织为可评分的领域（如财务稳健性、可持续性、合规） |
| 评分模型（Model） | 定义自动评分规则与权重 |
| 资格计划/倡议（Initiative） | 面向一批供应商或站点发起的资格活动，可同时包含资格与评估 |
| 问卷/调查（Questionnaire / Survey / RFI） | 向外部供应商或内部干系人收集信息 |
| 应答（Response） | 供应商或内部人员填写，采购方可接受或退回澄清/修正 |
| 资格（Qualification） | 评估后的结论：分数、结论、起止日期、到期提醒、是否共享给供应商 |

### 6.2 评估规则

- 接受应答后进入评估；评估人可修改供应商联系人、资格负责人、资格起止日期、到期提醒设置、结论、是否共享结论、是否自动再认证[cite:4]。
- 同一供应商、同一资格领域、同一采购业务单元下，资格起止日期不允许重叠[cite:4]。
- 自动评分题按评分模型计分，人工评分题由评估人录入；资格总分是各题得分之和，结论由总分映射得出[cite:4]。
- 命中“淘汰项（Knockout）”时，结论置为淘汰结论，分数自动取该结论对应的最低分；允许人工覆盖结论或淘汰判定，但系统记录覆盖人、时间与原因；**最终确定（Finalize）后分数与结论不可再改**[cite:4]。
- 资格有有效期；临近到期自动提醒并支持再认证；供应商或站点可分别获得资格结论[cite:5]。
- 资格结论可回用于寻源：在发起寻源事件时按资格结论控制可参与的供应商，降低风险[cite:5]。
- 采购工作台的 infolet 可展示前五大资格领域的供应商覆盖比例，用于监控资格推进[cite:16]。

### 6.3 与注册的联动

SQM 支持在注册过程中按供应商类型、国家、产品与服务等动态分配问题；注册问卷与后续资格问卷可以衔接，形成“准入即采集、认证再深化”的路径[cite:5]。

---

## 7. 绩效评估与风险

### 7.1 评估（Assessments）

较早的 Oracle Supplier Lifecycle Management 文档将评估描述为四类用途：供应商绩效评价、注册与预资格、以及通用的供应商画像/审计；评估生命周期包含发起、评估、关闭、评分、分数锁定与完成[cite:8]。绩效评价属于内部流程：采购方邀请与供应商有业务往来的各部门专家，对响应性、技术表现、质量控制、成本表现等维度打分，再汇总为综合绩效评价[cite:9]。

现代 Fusion 采购产品页将这部分能力表述为：通过**评分卡、评估与激励**跟踪并改进战略供应商绩效；通过包含**风险属性、监管认证、供应商能力**的结构化评估降低供应中断风险；风险监控覆盖财务、合规、环境、社会、治理与网络安全[cite:6]。

### 7.2 对象与接口证据

Fusion Procurement 的 REST 资源中存在 `supplierAssessments`：
- 评估包含计算得分 `AssessmentScore`、按资格加权的 `WeightedScore`、评估下的资格子资源；
- 提供“重算评估分数（recalculateScore）”动作；
- 门户侧存在 `assessmentsInSupplierPortal` 资源，说明评估可对供应商可见并参与应答[cite:13]。

### 7.3 风险处置与 AI 工作台

- 产品页明确风险监控维度与“结构化评估”路径[cite:6]。
- 2026-08 的 Oracle SCM 官方博客介绍“Supplier Qualification Workspace”这一 Fusion Agentic Application：
  - AI 汇总合规问题、新兴风险与资格进展，按供应商分层展示资格覆盖；
  - 支持自然语言追问（Ask Oracle）定位异常结论的供应商并解释风险；
  - 可将不合规供应商**置于采购暂停（purchasing hold）**，或针对缺失资格**新建资格计划**并准备问卷；
  - 可基于供应商上下文生成催办提醒[cite:12]。

这说明 Oracle 的方向是把“资格/风险信号 → 处置动作”做成闭环，而不是只做静态评分报表。

---

## 8. 门户协作与变更管理

Supplier Portal 的关键能力[cite:7][cite:15]：

- **档案自助管理**：供应商安全访问自身档案；对受变更控制的档案元素，供应商只能发起变更申请，由采购方审批后生效。
- **公司档案页（Redwood，25C）**：以标签页展示组织信息、地址、联系人、银行账户、业务分类、产品与服务；供应商通过 “Change Profile” 进入编辑并提交变更；银行账户维护沿用注册流程体验。
- **协议协同与变更单**：供应商可参与协议协作、变更单管理。
- **电子发票呈现**：供应商可提交/查看发票。
- **问卷与谈判**：潜在供应商可查看并回应谈判、参与资格计划[cite:2]。

从生命周期角度看，门户把“供应商侧”的注册、变更、资格应答、谈判与开票串成同一条外部协作通道。

---

## 9. 治理、配置与集成面

| 维度 | 公开可见能力 | 来源 |
|---|---|---|
| 审批 | Approval Management Service 路由注册、可支出授权、档案变更 | [cite:1] |
| 角色 | 供应商管理员、供应商经理、采购代理、品类经理 | [cite:1] |
| 查重 | 名称、D-U-N-S、税号；支持扩展税号查重 | [cite:1] |
| 页面配置 | 个人信息化、按国家驱动 UI 规则与银行布局、DFF | [cite:1] |
| 附件 | 企业信息、业务分类、银行账户支持证明文件；审批通知可带附件摘要 | [cite:1] |
| 地址服务 | 集成 Loqate 智能地址，覆盖 240+ 国家 | [cite:1] |
| 集成 | REST 资源（供应商评估、门户评估等）、采购业务对象抽取 | [cite:13] |
| 资格自动化 | 规则集与自动处理、自动化错误、外部问卷应答 | [cite:16] |

---

## 10. 对自建平台的设计启示（分析）

以下为基于上述事实的分析，不是 Oracle 官方结论。

### 10.1 对象拆分优先于状态堆叠

Oracle 把生命周期拆成多个对象：注册请求、供应商主档、站点关系、资格、评估、变更请求。单一 `supplier.status` 无法同时表达“注册到哪一步”“能否交易”“资格是否有效”“是否被暂停”。建议自建平台至少区分：

- `supplier`：全局主档（名称、税号、分类、产品服务）；
- `supplier_site`：供应商 × 业务单元的关系与交易控制；
- `supplier_registration_request`：注册单，独立状态机，审批通过后转换为供应商；
- `supplier_qualification`：资格结论 + 分数 + 有效期；
- `supplier_assessment`：周期性绩效/风险评估；
- `supplier_change_request`：档案变更申请。

### 10.2 “能否交易”应是守卫，而不是提示

Oracle 用 `Prospective / Spend Authorized` 加站点交易控制，在创建采购单据前强制校验[cite:2][cite:3]。自建平台应把该判断做成采购订单/发票创建前的硬门禁（类似合同发布门禁），并允许“采购暂停（Purchasing Hold）”作为独立于业务关系状态的临时阻断[cite:12]。

### 10.3 资格结论要“可覆盖、可追溯、会过期”

可借鉴的实现要点[cite:4][cite:5]：
- 分数由题目得分汇总，结论由分数映射，不直接手填结论；
- 淘汰项可强制结论，但允许有审计的覆盖；
- 最终确定后不可变，变更走再认证；
- 资格带有效期与到期提醒，到期即失效并触发复评；
- 同一领域同一业务单元的有效期不允许重叠，避免“双有效结论”。

### 10.4 评估与绩效不写回主档

绩效评估、风险属性是周期性事件的结果，应保存在评估对象中并以只读视图/看板呈现；主档只保留当前生效的摘要（如当前风险等级）与暂停标记，避免每次评分都改写主数据、破坏历史举证。

### 10.5 分阶段落地建议

| 阶段 | 范围 | 依赖 |
|---|---|---|
| P0 | 供应商主档 + 注册单 + 审批/查重 + 业务关系（潜在/可支出）+ 交易门禁 | 组织、权限、审批流、附件 |
| P1 | 资格领域/问题库/评分模型/资格计划/结论与有效期 + 寻源邀请过滤 | P0、问卷与门户应答 |
| P2 | 绩效评估/评分卡 + 采购暂停 + 风险属性 | P1、评估周期与看板 |
| P3 | 门户变更申请、协议协同、供应商侧 AI 辅助与催办 | P0–P2、门户与通知 |

---

## 11. 资料缺口与不确定性

1. **内部表结构不可得**：Oracle 未公开供应商主数据、资格、评估的物理表与字段级模型；公开信息主要来自用户指南、REST 资源与抽取视图，字段级设计需以实际 API/抽取元数据为准[cite:13]。
2. **授权边界随版本变化**：较早文档要求 Supplier Lifecycle Management 许可才能做新供应商资格[cite:17]；当前产品页把相关能力归入 Procurement 的 Supplier Management 叙述[cite:6]。具体 SKU 与授权需以当前合同确认，本文不做推断。
3. **现代绩效模块细节有限**：公开的 Fusion 文档对“评分卡/激励”的字段与流程细节披露较少；本文对绩效流程的描述部分依据较早版本的 Oracle Supplier Management 指南[cite:8][cite:9]，属于官方资料但版本较旧，标记为**跨版本参考**。
4. **AI 工作台为 2026 新能力**：博客发布于 2026-08-17，未披露可用区域、授权方式与完整功能边界[cite:12]。
5. **量化基准缺失**：未获取可公开验证的实施周期、成本或采用率数据，本文不提供此类数字。

---

## 12. 参考来源

1. [Oracle Fusion Cloud Procurement 26A — Supplier Registration Process](https://docs.oracle.com/en/cloud/saas/procurement/26a/oaprc/supplier-registration-process.html)
2. [Oracle Fusion Cloud Procurement 25C — Prospective Suppliers](https://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/prospective-suppliers.html)
3. [Oracle Fusion Cloud Procurement 24D — Oracle Supplier Model](http://docs.oracle.com/en/cloud/saas/procurement/24d/oaprc/oracle-supplier-model.html)
4. [Oracle Fusion Cloud Procurement 25A — How Qualifications Are Evaluated](https://docs.oracle.com/en/cloud/saas/procurement/25a/oaprc/how-qualifications-are-evaluated.html)
5. [Oracle Fusion Cloud Supplier Qualification Management — Data Sheet](https://www.oracle.com/a/ocom/docs/applications/scm/oracle-fusion-cloud-supplier-qualification-management-ds.pdf)
6. [Oracle Procurement Cloud — 产品页（Supplier Management 能力）](https://www.oracle.com/erp/procurement/)
7. [Oracle Supplier Portal Cloud — Data Sheet](https://www.oracle.com/assets/supplier-portal-cloud-ds-3013244.pdf)
8. [Oracle Supplier Management User's Guide — Overview of Assessments](https://docs.oracle.com/cd/E26401_01/doc.122/e48851/T553530T657325.htm)
9. [Oracle Supplier Management User's Guide — Overview of Supplier Performance Management](https://docs.oracle.com/cd/E26401_01/doc.122/e48851/T553530T553537.htm)
10. [Oracle Supplier Management Implementation and Administration Guide — Overview of Supplier Registration and Qualification Management](https://docs.oracle.com/cd/E26401_01/doc.122/e48850/T553628T553635.htm)
11. [Oracle Fusion Cloud Procurement 25C — Using Procurement（业务关系状态与注册流程）](https://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/using-procurement.pdf)
12. [Oracle SCM Blog — Supplier Qualification, Meet Agentic AI（2026-08-17）](https://blogs.oracle.com/scm/supplier-qualification-meet-agentic-ai)
13. [Oracle Fusion Cloud Procurement REST API — Supplier Assessments](http://docs.oracle.com/en/cloud/saas/procurement/26c/fapra/op-supplierassessments-get.html)
14. [Oracle Fusion Cloud Procurement 24A — Using Procurement（供应商创建失败与 Error 状态）](https://docs.oracle.com/en/cloud/saas/procurement/24a/oaprc/using-procurement.pdf)
15. [Oracle Fusion Cloud Procurement 25C — Redwood: Enable Suppliers to Manage Company Profile](http://docs.oracle.com/en/cloud/saas/readiness/scm/25c/proc25c/25C-procurement-wn-f38185.htm)
16. [Oracle Fusion Cloud Procurement 26A — Using Procurement（Supplier Qualifications 章节与 infolet）](https://docs.oracle.com/en/cloud/saas/procurement/26a/oaprc/using-procurement.pdf)
17. [Oracle Supplier Management User's Guide — Managing New Supplier Qualification（许可说明）](https://docs.oracle.com/cd/E26401_01/doc.122/e48851/T553530T553535.htm)