# SAP Ariba 供应商生命周期管理研究报告

> 研究对象：SAP Ariba 的 Supplier Lifecycle and Performance（SLP）、Supplier Risk，以及其与 SAP Business Network（原 Ariba Network）、Sourcing / Contracts、S/4HANA 的衔接。
> 资料基准：SAP 官方产品页与创新路线图、SAP Ariba 官方支持知识库/版本说明、SAP Business Network 注册指南，以及两份客户侧 SLP 实施指南（阿布扎比政府、Lupin）。
> 说明：本文只陈述可溯源的公开事实；客户实施指南属于“某企业配置后的流程”，不等同于所有 SLP 租户的默认行为。第 12 节显式标注资料缺口。

---

## 1. 结论先行

SAP Ariba 的供应商生命周期管理同样是“能力组合”，但其组织方式与 Oracle Fusion 有明显差异：

1. **以“流程项目（process project）”为主线**：供应商请求、注册、资格认证、首选供应商认定、绩效评估分别是可以独立配置模板、团队、任务、审批与状态的工作流实例，而不是供应商主档上的一个状态字段[cite:3][cite:7][cite:13]。
2. **注册与资格分离**：先完成注册问卷并获批成为注册供应商，再根据注册信息进入资格问卷/资格矩阵；资格结论还会影响后续 RFI/RFP/RFQ/招标邀请[cite:5][cite:12]。
3. **“首选供应商”是独立认定流程**：SLP 设置 Preferred Supplier Manager 角色与对应流程，用于把供应商认定为 preferred，而不是简单打标签[cite:3][cite:4][cite:5]。
4. **淘汰（Disqualification）是独立工作流**：有独立流程类型、独立状态与模板，可对某一资格矩阵下已合格的供应商发起淘汰，而不是直接改状态[cite:7]。
5. **绩效与风险分属两个产品面**：绩效由 SLP/SPM 的评分卡、KPI、干系人调研与阈值告警承载[cite:1][cite:6]；风险由 SAP Ariba Supplier Risk 承载，强调外部数据源、持续监控、风险敞口与问题/行动计划[cite:2]。
6. **网络身份是结构性差异**：供应商在 SAP Business Network 拥有可服务多个采购方的账号（ANID），SLP 在其上叠加采购方私有的注册/资格/绩效流程；这与 Fusion“采购方门户”模型不同[cite:18]。

对自建平台的直接启示：**把“供应商请求 → 注册 → 资格 → 首选认定 → 绩效 → 淘汰/停用”建成可配置的流程对象，并用“供应商档案 + 网络身份”作为共享底座**；不要用一张供应商表加若干布尔字段承载全部语义。

---

## 2. 产品边界与能力组成

| 能力块 | 主要载体 | 说明 |
|---|---|---|
| 供应商生命周期 | SAP Ariba SLP | 供应商请求、注册、资格/淘汰、首选供应商、绩效评估、供应商 360[cite:1][cite:3] |
| 供应商风险 | SAP Ariba Supplier Risk | 固有风险评估、控制评估、尽职调查、风险敞口、持续监控、问题与行动计划[cite:2] |
| 网络与门户 | SAP Business Network（原 Ariba Network） | 供应商标准账号、ANID、注册与问卷应答、交易协同[cite:18] |
| 寻源与合同 | SAP Ariba Sourcing / Contracts | 资格结论用于活动邀请；首选供应商影响采购导向[cite:1][cite:12] |
| 主数据与 ERP | SAP S/4HANA（Business Partner）+ MDI | 供应商/业务伙伴数据经 SAP Master Data Integration 复制到 Ariba 应用[cite:10] |

**授权边界**：SLP 相关能力出现在 SAP Ariba Strategic Sourcing Suite 的适用方案列表中[cite:7]；2025 年版本资源页也把 Supplier Management 功能标注为“同时随 SAP Ariba Strategic Sourcing Suite 提供”[cite:20]。具体 SKU 与合同范围需以客户授权为准，本文不做推断。

---

## 3. 生命周期主线

### 3.1 阶段模型（综合官方能力与客户实施）

| 阶段 | 触发 | 关键动作 | 结果 |
|---|---|---|---|
| 供应商请求 | 采购方内部发起，或供应商自请求 | 填写请求表：企业信息、联系方式、税号/执照、品类、预计支出等 | 请求单，进入审批 |
| 邀请注册 | 请求获批 | 系统向供应商联系人发出邀请，供应商在 Business Network 创建/登录账号 | 注册项目启动 |
| 注册 | 供应商收到邀请 | 填写注册问卷：公司、地址、联系人、财务/税务、银行、认证、附件 | 提交待审 |
| 注册审批 | 提交后 | 采购方审核/退回补充；可重开问卷 | `Registered` 或 `Denied`[cite:11] |
| 注册更新 | 信息变化 | 供应商修改注册表，采购方按需重开 | 档案更新 |
| 资格认证 | 注册完成或周期性复评 | 发放资格问卷，按资格矩阵评估、审批、形成结论 | 合格/不合格 + 有效期 |
| 首选供应商 | 业务需要 | 按流程认定 preferred supplier | 首选资格生效 |
| 绩效评估 | 周期/项目触发 | 评分卡、KPI、干系人调研、交易数据、阈值告警 | 绩效结论与改进行动 |
| 淘汰 | 已合格供应商不再满足要求 | 独立 Disqualification 流程，独立状态与审批 | 该矩阵下资格失效[cite:7] |
| 停用/重启 | 合作终止或恢复 | 通过 SM Administration 数据导入导出停用；恢复走重新激活 | 供应商不可用/恢复可用[cite:15] |

> 阿布扎比政府的 SLP 实施指南把注册相关流程拆成 7 个子流程：发起供应商请求、注册、更新注册、资格认证、识别首选供应商、停用、重启[cite:4]；Lupin 的实施手册则概括为“从入驻、资格、首选供应商管理到淘汰的一组链接流程”[cite:5]。两者可相互印证 SLP 的阶段划分，但具体审批节点是客户配置结果。

### 3.2 两条主线：流程项目 + 供应商档案

SLP 不是“一个供应商记录上的状态机”，而是两层结构：

- **流程层**：Request、Registration、Qualification、Preferred Supplier、SPM 等均为项目式流程，使用模板（Template）定义问卷、任务、审批、团队与状态；客户侧的模板包括 Request、Registration、Qualification、Modular Questionnaire 等[cite:3][cite:13]。
- **档案层**：供应商组织、联系人、地址、财务/税务、银行、认证、品类与多样性标签等构成供应商档案；Supplier 360 把这些信息与生命周期活动汇总到一个视图[cite:1][cite:8][cite:9]。

这意味着同一个供应商可以同时处于“注册已完成、某品类资格有效、另一品类资格待复评、绩效评估进行中”的并行状态。

---

## 4. 对象模型

| 对象 | 作用 | 关键属性/关系 |
|---|---|---|
| Supplier（供应商组织） | 全局供应商档案 | 名称、地址、联系人、财务/税务、银行、认证、品类、多样性标签[cite:1][cite:5][cite:9] |
| Supplier Contact / User | 供应商侧用户 | 与 Business Network 账号关联；可被邀请、授权、停用[cite:4][cite:18] |
| Supplier Request | 注册前的准入请求 | 请求原因、企业信息、品类、预计支出、发起人、审批链[cite:4] |
| Registration Project | 一次注册流程实例 | 注册问卷、附件、审批任务、状态（Invited / In Registration / Pending Approval / Registered / Denied）[cite:11] |
| Qualification Project | 一次资格认证流程实例 | 资格问卷、资格矩阵、评估人、结论、有效期、再认证[cite:7][cite:12] |
| Qualification Matrix | 资格的适用范围 | 按品类/矩阵维度区分；淘汰按矩阵发起[cite:7] |
| Preferred Supplier Designation | 首选供应商认定 | 认定流程、审批、生效范围[cite:3][cite:4] |
| Performance Project / Scorecard | 绩效评估 | 评分卡模板、KPI 库、权重、调研/交易数据、阈值、周期[cite:6] |
| Supplier 360 Profile | 汇总视图 | 档案 + 资格 + 绩效 + 风险 + 活动时间线[cite:1][cite:8] |
| Supplier Group / Tag | 分组与分类 | 多样性等分类标签；Business Network 侧供应商组可用于交易规则[cite:9][cite:16] |
| Risk Profile / Exposure / Issue | 风险管理 | 固有风险、控制评估、风险敞口、风险事件、问题与行动计划[cite:2] |

**设计要点**：Ariba 把“请求”“注册”“资格”“首选”“绩效”都建模为可复用模板驱动的流程对象；供应商档案只保存稳定事实，流程对象保存过程与结论。这一点与 Fusion 的“注册单 + 主档 + 资格 + 评估”拆分思路一致，但 Ariba 更强调模板化与项目工作台。

---

## 5. 供应商请求与注册

### 5.1 两种发起方式

- **供应商自请求（Self Request）**：供应商通过采购方提供的自助注册入口提交请求，适用于已具备一定资质、主动希望合作的供应商[cite:4]。
- **采购方内部发起（Entity/Internal Initiated）**：采购方代供应商创建请求，适用于供应商不熟悉网络、或采购方主动寻源获取的对象[cite:4][cite:5]。

请求获批后，系统自动向供应商联系人发出注册邀请；供应商在 SAP Business Network 创建账号或使用既有账号登录，进入注册问卷[cite:4][cite:5]。

### 5.2 网络账号与身份

- 供应商在 Business Network 完成标准账号注册：填写公司信息、设置公司档案（产品与服务），完成后获得 **ANID** 并告知采购方[cite:18]。
- 同一个供应商账号可以服务多个采购方；采购方侧的注册/资格流程是租户私有的，网络账号是跨租户身份[cite:18]。
- 这使得“供应商主数据”在 Ariba 体系中天然带有“网络实体 + 采购方关系”的双层语义。

### 5.3 注册问卷与状态链

供应商侧看到的注册问卷状态包括[cite:11]：

| 状态 | 含义 |
|---|---|
| `Invited` | 采购方已邀请，尚未开始填写 |
| `In Registration` | 正在填写，尚未提交 |
| `Pending Approval` | 已提交，等待采购方审批 |
| `Registered` | 采购方已批准 |
| `Denied` | 采购方拒绝 |

补充规则：问卷通常有提交期限；提交并被接受后，会在更长周期内重新开放供供应商更新；只有 Open 或 Pending Resubmit 状态可以提交/更新；Pending Approval 时需采购方批准或要求补充[cite:17]。

### 5.4 审批与档案创建

- 注册问卷由采购方按模板定义的审批链审核；模板可配置 Legal、Finance 等审批组参与[cite:3]。
- 审批通过后供应商标记为 Registered，进入后续资格认证；未通过则 Denied[cite:4][cite:11]。
- 注册信息可按需更新：供应商修改后重新提交，采购方按需重开注册表[cite:4][cite:17]。

### 5.5 与 ERP 的衔接

- 供应商数据可从 S/4HANA Cloud 通过 SAP Master Data Integration（MDI）自动复制到 Ariba 应用；此前需要手工导出 CSV 再导入 SLP[cite:10]。
- SLP 侧设置 **SM ERP Admin** 角色用于配置外部 ERP 集成，**SM Manual ERP Sync** 角色可手动同步新供应商[cite:3]。
- 这说明 Ariba 的定位是“供应商生命周期与绩效平台”，最终的业务伙伴主数据仍以 ERP 为重要锚点。

---

## 6. 资格认证、首选供应商与淘汰

### 6.1 资格问卷与资格矩阵

- 注册完成后，采购方可向供应商发放资格问卷（Qualification Questionnaire）；供应商在“Ariba Proposals and Questionnaires”工作台查看并应答[cite:5][cite:12]。
- 资格问卷由模板驱动：在 Supplier Qualification Template 中通过 Actions → Create → Survey 创建，并设置“问卷格式、是否必填”等规则[cite:13]。
- 资格按“矩阵（matrix）”维度管理；淘汰功能明确提到“对某一矩阵下已合格的供应商发起淘汰”，说明资格结论不是全局唯一，而是按适用范围成立[cite:7]。

### 6.2 有效期与再认证

- Supplier 360 的相关版本说明明确包含“资格到期与再认证（qualification expirations and requalifications）工作流增强”[cite:8]。
- 这意味着资格是有时效的结论，到期需要复评；复评可以复用模板与历史问卷，而不是重新建供应商。

### 6.3 首选供应商认定

- SLP 设置 **Preferred Supplier Manager** 用户组，负责“发起和管理首选供应商认定流程”[cite:3]。
- 客户实施指南把“识别首选供应商”列为注册之后的独立子流程[cite:4]；Lupin 也把 preferred supplier management 列为 SLP 的链接流程之一[cite:5]。
- 首选认定影响采购导向：产品页把“确保支出集中于首选供应商”列为主要优势[cite:1]。

### 6.4 淘汰（Disqualification）是独立流程

SAP 版本说明（SM-12984）明确[cite:7]：

- 新增“供应商生命周期淘汰（Disqualification）”，**有独立工作流与独立流程状态**；
- 用于终止已有的资格流程/资格结论；
- 需要启用 supplier management process project 能力；
- 管理员需定义淘汰流程类型、状态、并发布淘汰项目模板；
- 一个站点当前只能有一个淘汰流程类型，且**只支持对资格流程做淘汰**，不支持杂项流程。

这条事实对系统设计很关键：**“淘汰”不是把 qualification.status 改成 invalid，而是一次带审批与留痕的独立流程**。

### 6.5 资格对寻源的约束

- 官方支持文档说明：供应商要获得更多 RFI/RFP/RFQ/招标邀请，需要先完成注册问卷，再根据注册信息收到资格问卷并完成资格认证[cite:12]。
- 产品页也把“在寻源与合同授予决策中主动洞察供应商风险与合规”作为 SLP 的价值主张[cite:1]。
- 因此资格结论的直接作用是**寻源邀请与授标决策的过滤条件**，而不是采购订单的硬门禁（交易执行仍由 ERP/Business Network 的供应商启用与交易规则控制；见第 12 节资料缺口）。

---

## 7. 绩效管理（SPM）

### 7.1 评分卡与 KPI

Ariba Supplier Performance Management 的公开资料给出较完整的能力清单[cite:6]：

- 按供应商与品类创建一个或多个评分卡；
- 在评分卡模板上定义 KPI；
- KPI 与分区可存入库中复用；
- 可使用**调研数据或交易数据**填充 KPI；
- 可将遗留交易数据映射为 KPI 等级；
- 可为每个 KPI 设置“超出范围”阈值并触发告警；
- 支持干系人调研，问题可映射到评分卡 KPI，结果自动汇总并可按周期重复。

### 7.2 当前产品页的表述

SAP 当前产品页把绩效能力表述为[cite:1]：

- 按业务部门或地域定制评估范围；
- 通过详细评分卡对问题做透明加权评分，生成客观总分；
- 提供多家供应商的对比视图；
- AI 生成供应商档案与活动摘要、提取关键属性、监控证书与合同到期日。

### 7.3 运行方式

- 绩效活动按供应商/品类组织为项目或工作区，定义任务、文档、分析、团队成员与周期[cite:6]。
- 阈值外分数可自动生成行动项与告警；结果可与供应商协同[cite:6]。
- 供应商 360 报告汇总跨支出管理活动的供应商视图[cite:6][cite:8]。

> 版本说明：上述 SPM 能力清单来自 Ariba 时期的官方数据手册（2015），属于跨版本参考；当前产品页确认评分卡、加权评分、对比视图仍在售[cite:1]，但字段级细节未公开。

---

## 8. 供应商风险（SAP Ariba Supplier Risk）

SAP 官方产品页把风险管理分为三组能力[cite:2]：

### 8.1 评估（Assess）

- 根据供应商的**固有风险**开展智能控制评估；
- 基于供应商参与程度开展尽职调查，按供应商关系计算**风险敞口**；
- 从 **600,000+ 公共与私有数据源**筛选数据，确定需要重点关注的供应商。

### 8.2 缓解（Mitigate）

- 制定并执行问题管理与行动计划，与团队协作处置风险；
- 与寻源到付款流程互联，提高合规性；
- 识别供应链中可能存在强迫劳动的环节。

### 8.3 监控（Monitor）

- 自动跟踪 **200+ 风险事件**，接收个性化风险警报；
- 主动监控财务、运营、环境、社会、法规与法律风险；
- 跟踪特殊处理需求、纠正措施与政策例外。

### 8.4 集成面

- **Risk Exposure API**：输出供应商整体与品类风险敞口，供其他 Ariba 应用集成[cite:19]。
- 第三方风险数据：支持按风险类别导入外部合规数据，并在供应商 360 档案的风险类别页展示[cite:2]。
- 风险与 SLP 的关系：SLP 管“资格与绩效”，Supplier Risk 管“外部风险信号与处置”；两者通过供应商 360 视图与寻源流程衔接[cite:1][cite:2]。

---

## 9. 治理、模板与集成

| 维度 | 公开可见能力 | 来源 |
|---|---|---|
| 模板治理 | Template Creator 管理 Request/Registration/Qualification/Modular Questionnaire 模板；支持版本、发布、翻译 | [cite:3][cite:13] |
| 流程治理 | 流程项目类型、状态、模板；淘汰流程单独定义 | [cite:7] |
| 审批角色 | Legal、Finance 可参与表单/问卷审批；Supplier Request/Registration/Qualification/Preferred Supplier Manager 分工 | [cite:3] |
| 敏感数据 | Sensitive Data Access 组可查看被掩码的答案与附件 | [cite:3] |
| 通知与翻译 | Project Email Templates Administrator、Translator | [cite:3] |
| ERP 集成 | SM ERP Admin 配置集成；MDI 自动复制 S/4HANA Cloud 业务伙伴/供应商数据 | [cite:3][cite:10] |
| 网络分组 | Business Network 供应商组可配置交易规则（与 SLP 分类不同层） | [cite:16] |
| 分类标签 | Diversity 等供应商分类可在 SLP 打标并用于采购流程 | [cite:9] |
| API | Risk Exposure API 等 | [cite:19] |
| AI 路线 | Joule copilot；2026 Q1 计划增强 Supplier 360、绩效评估、行动计划与 AI 风险分析 | [cite:14] |

---

## 10. 与 Oracle Fusion 的对照

| 维度 | Oracle Fusion | SAP Ariba |
|---|---|---|
| 产品组合 | Procurement 内的 Supplier Management + SQM + Supplier Portal + Risk | SLP + Supplier Risk + SAP Business Network + Sourcing/Contracts |
| 核心建模 | 全局供应商 + Site（业务单元关系）+ 注册单 + 资格 + 评估 | 供应商档案 + 流程项目（Request/Registration/Qualification/Preferred/SPM）+ 网络账号 |
| 注册入口 | 采购方注册 URL；邮箱一次性访问码；内部代注册 | 供应商自请求或采购方内部发起；Business Network 账号 + 注册问卷[cite:4][cite:18] |
| 注册状态 | Draft / Pending Approval / Approved / Rejected / Error | Invited / In Registration / Pending Approval / Registered / Denied[cite:11] |
| 交易关系 | Prospective vs Spend Authorized；Site 交易控制；下单前硬校验 | 首选供应商引导支出；资格约束寻源邀请；交易执行依赖 ERP/网络启用（公开资料未显示 SLP 直接硬门禁）[cite:1][cite:12] |
| 资格模型 | 问题库、资格领域、评分模型、淘汰项、结论 + 有效期、Finalize 不可变 | 模板化资格问卷 + 资格矩阵 + 结论/有效期 + 再认证 + 独立淘汰流程[cite:7][cite:8][cite:13] |
| 资格范围 | 供应商 × 资格领域 × 采购业务单元；有效期不可重叠 | 按资格矩阵管理；淘汰按矩阵发起[cite:7] |
| 首选供应商 | 无独立“首选认定”对象（以资格/绩效结论表达） | 独立的 Preferred Supplier 认定流程与角色[cite:3][cite:4] |
| 绩效 | Assessments / 评分卡 / 加权总分 / REST 资源 | SPM 评分卡 + KPI 库 + 调研/交易数据 + 阈值告警 + 周期评估[cite:6] |
| 风险 | 风险属性、结构化评估、Purchasing Hold、AI 资格工作台 | 外部数据源、固有风险、控制评估、风险敞口、200+ 事件、问题/行动计划[cite:2] |
| 门户 | 采购方自有 Supplier Portal | 跨采购方的 Business Network 账号（ANID）[cite:18] |
| 主数据 | 全局供应商，Site 承载 BU 关系 | 供应商档案 + ERP Business Partner 经 MDI 复制[cite:10] |
| AI | 2026-08 Supplier Qualification Workspace（Agentic） | Joule + Supplier 360 AI 摘要；2026 Q1 计划 AI 风险管理[cite:14] |

**一句话差异**：Fusion 更像“供应商主数据 + 业务单元关系 + 资格/评估对象”的 ERP 延伸；Ariba 更像“流程项目 + 网络身份 + 外部风险数据”的采购网络平台。

---

## 11. 对自建平台的启示（分析）

以下为基于公开事实的分析，不是 SAP 官方结论。

### 11.1 流程对象化，而不是状态字段化

建议至少建立以下对象，且每个对象有独立状态机与模板版本：

- `supplier_request`：准入请求（内部发起/供应商自请求、理由、品类、预计支出、审批）；
- `supplier_registration`：注册流程实例（问卷、附件、审批、状态）；
- `supplier_qualification`：资格流程实例（矩阵、问卷、结论、有效期、再认证）；
- `supplier_preferred_designation`：首选认定流程；
- `supplier_disqualification`：淘汰流程（独立审批与留痕）；
- `supplier_performance_evaluation`：绩效评估（评分卡、KPI、调研、阈值）；
- `supplier_risk_case`：风险事件/问题/行动计划。

供应商主档只保留稳定事实与“当前生效摘要”，过程与历史留在流程对象中。

### 11.2 请求与主档分离

Ariba 的 Supplier Request 先于任何供应商主档存在，且区分“供应商自请求”和“采购方代发起”[cite:4][cite:5]。这能避免：

- 未审批就创建主档造成重复；
- 供应商自助入口被滥用；
- 无法追溯“为什么引入这家供应商”。

### 11.3 资格要“按矩阵 + 有有效期 + 可再认证 + 可淘汰”

- 资格结论必须带适用范围（品类/矩阵/业务单元），不能只有一个全局 `qualified` 布尔值[cite:7]；
- 有效期到期触发再认证，历史结论保留[cite:8]；
- 淘汰走独立流程，不允许直接把状态改成失效[cite:7]。

### 11.4 首选供应商是“认定”，不是标签

把 preferred 做成一个带审批、范围、生效期的认定流程，而不是供应商表上的 `is_preferred` 字段；这样能回答“谁认定的、依据是什么、何时失效”。

### 11.5 绩效与风险数据源要可插拔

- 绩效：评分卡模板 + KPI 库 + 数据源适配（调研、交易、手工），阈值触发行动项[cite:6]；
- 风险：外部数据源适配 + 风险类别 + 风险敞口 + 问题/行动计划[cite:2]；
- 两者都不应直接改写供应商主档，只输出“当前摘要”和可追溯的历史。

### 11.6 供应商身份分两层

- **平台内供应商实体**：租户私有的主档与关系；
- **网络身份**：跨租户的供应商账号（ANID 类），用于登录、问卷、交易协同[cite:18]。

自建平台即使不做跨租户网络，也建议把“登录身份”和“供应商主档”解耦，便于一个集团多租户/多业务单元复用。

### 11.7 分阶段落地建议

| 阶段 | 范围 | 依赖 |
|---|---|---|
| P0 | 供应商请求 + 注册问卷/模板 + 审批 + 供应商主档 + 门户身份 | 组织、权限、审批流、附件、通知 |
| P1 | 资格矩阵 + 资格问卷 + 有效期/再认证 + 淘汰流程 + 寻源邀请过滤 | P0、问卷模板引擎 |
| P2 | 首选供应商认定 + 绩效评分卡/KPI/调研/阈值告警 | P1、指标与数据源 |
| P3 | 供应商风险外部数据 + 风险敞口 + 问题/行动计划 + Supplier 360 + AI 摘要 | P0–P2、外部数据与 AI 能力 |

---

## 12. 资料缺口与不确定性

1. **字段级模型不可得**：SAP 未公开 SLP 的物理表结构与字段级 API 模型；公开信息主要是产品页、支持知识库、版本说明与客户实施指南。
2. **流程状态因租户配置而异**：SLP 的流程项目、模板、状态均可由客户配置；本文给出的状态链来自供应商侧注册问卷与客户实施指南，不能视为所有租户的统一状态机[cite:4][cite:11][cite:13]。
3. **资格评分/淘汰项细节未确认**：公开资料确认存在资格问卷、资格矩阵、有效期与再认证、独立淘汰流程，但未找到与 Fusion “评分模型 + 淘汰项 + Finalize 不可变”一一对应的公开字段级说明；本文不做等同推断[cite:7][cite:8]。
4. **交易门禁关系需验证**：公开资料显示资格影响寻源邀请[cite:12]、首选供应商引导支出[cite:1]，但未显示 SLP 资格状态直接阻断采购订单；实际门禁通常由 ERP 供应商主数据、Business Network 启用状态与交易规则共同决定。落地前需以客户系统集成为准。
5. **客户实施指南的局限**：阿布扎比政府与 Lupin 的文档是客户侧配置说明，能证明 SLP 可支持的流程形态，但不能代表 SAP 默认配置或全部行业实践[cite:4][cite:5]。
6. **绩效资料跨版本**：SPM 能力清单来自 2015 年 Ariba 数据手册，当前 SLP 产品页确认评分卡/加权评分/对比视图仍在售，但现代版本的字段与流程细节披露有限[cite:1][cite:6]。
7. **量化基准缺失**：未获取可公开验证的实施周期、成本、采用率数据，本文不提供此类数字。

---

## 13. 参考来源

1. [SAP Ariba Supplier Lifecycle and Performance — 产品页（SAP 中国）](https://www.sap.cn/products/spend-management/supplier-lifecycle.html)
2. [SAP Ariba Supplier Risk — 产品页（SAP 中国）](https://www.sap.cn/products/spend-management/supplier-risk.html)
3. [SAP Ariba Support — What are the user groups related to Supplier Lifecycle and Performance (SLP)?](https://support.ariba.com/Item/view/173203)
4. [Abu Dhabi Government — Supplier Registration Entity User Guide (SLP)](https://dct.gov.ae/DataFolder/AD%20Government%20Supplier%20Registration%20Entity%20User%20Guide%20.pdf)
5. [Lupin — SAP Ariba SLP Training Manual for India Suppliers](https://www.lupin.com/suppliers/lupin-slp-training-manual-for-india-suppliers-v1-0.pdf)
6. [Ariba Supplier Performance Management — 数据手册（Ariba, an SAP Company）](https://d3kex6ty6anzzh.cloudfront.net/uploads/4c/4cf9330e37c0c20fb6b1e783dc4404cd9bb1f527.pdf)
7. [SAP Ariba Release Update — Supplier discontinuation process（SM-12984）](https://support.ariba.com/item/view/203102)
8. [SAP Ariba Release Update — New supplier 360 profile（Q4 2019）](https://support.ariba.com/Item/view/184419_ar)
9. [SAP Ariba Release Update — Supplier classification based on diversity](https://support.ariba.com/item/view/195370_zh-tw)
10. [SAP Ariba Release Update — Supplier data integration with S/4HANA Cloud using MDI](https://support.ariba.com/item/view/200017_en)
11. [SAP Ariba Support — What is the status of the registration questionnaire?](https://support.ariba.com/item/view/KB0999344)
12. [SAP Ariba Support — How to get qualified as a supplier?](https://support.ariba.com/item/view/KB0404046)
13. [SAP Ariba Support — SLP: How to create a new/custom supplier qualification form?](https://support.ariba.com/Item/view/173020)
14. [SAP Spend Management — Innovations / Roadmap](https://global.sap.com/germany/products/spend-management/innovations.html)
15. [SAP Ariba Support — How do I deactivate a supplier in Ariba SLP?](https://support.ariba.com/item/view/187268)
16. [SAP Ariba Support — How do I configure specific transaction rules for a supplier?](https://support.ariba.com/item/view/191972)
17. [SAP Ariba Support — How do I submit / update my supplier registration questionnaire?](https://support.ariba.com/Item/view/KB0400853)
18. [SAP Business Network — Standard Account Registration Guide v3.7](https://support.ariba.com/item/download?item_id=217547&locale=ru)
19. [SAP Ariba Support — Risk Exposure API](https://support.ariba.com/item/view/194985_no)
20. [SAP Ariba Support — 2025 Release Resources: Supplier Management & Supplier Risk](https://support.ariba.com/item/view/212215)