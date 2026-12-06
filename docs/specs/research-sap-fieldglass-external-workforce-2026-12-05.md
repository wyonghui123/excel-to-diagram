# SAP Fieldglass 外部劳动力管理研究报告
## —— 劳动力外包（VMS / 服务采购 / SOW）的产品边界、对象模型与落地启示

> 研究日期：2026-12-05
> 研究对象：SAP Fieldglass 外部劳动力管理产品族（Contingent Workforce Management、Services Procurement、Worker Profile Management）
> 配套阅读：[Workday 劳动力管理研究报告](research-workday-workforce-management-2026-12-05.md)、[SAP 劳动力管理研究报告](research-sap-workforce-management-2026-12-05.md)、[Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md)
> 口径说明：本文区分**官方产品事实**（sap.com 产品页、SAP 官方能力清单）、**分析师/二手来源**（Ardent Partners 等）与**分析判断**。Fieldglass 的定价、算法与部分本地化细节未公开，统一在第 10 节列为资料缺口。

---

## 引言

"劳动力外包"在企业管理里不是一个对象，而是四种完全不同的用工形态：

| 形态 | 典型场景 | 结算方式 | SAP 对应产品 |
|---|---|---|---|
| 劳务派遣 / 临时用工 | 产线补员、仓储旺季、门店临时工 | 按工时 | Fieldglass **Contingent Workforce Management** |
| 独立顾问 / 自由职业者 | IT 顾问、设计、专家 | 按工时或按天 | CWM + Candidate Portal / Talent Pool |
| 项目外包 / SOW | 咨询项目、营销服务、设备检修、BPO、工厂停机检修 | 固定价、里程碑、T&M | Fieldglass **Services Procurement** |
| 非 Payroll 零散外部人员 | 只进门禁、不填工时、不签 SOW 的访客型外部人员 | 不结算，只做身份与安全 | Fieldglass **Worker Profile Management** |

SAP 的答案是：**用一套 VMS（Vendor Management System）覆盖前三种，再用 Worker Profile 兜住第四种**。三者共用同一套供应商、Worker、费率、审批、开票与合规模块，而不是四个独立系统[cite:1][cite:6]。

这与 Workday 的 WFM 形成清晰分工：Workday 管"内部员工的排班、工时、缺勤、薪酬"；Fieldglass 管"外部劳动力的寻源、合同、工时、开票、离场"。两者通过 Total Workforce Management 拼成"总劳动力视图"[cite:2][cite:12]。

---

## 1. 结论先行

1. **Fieldglass 的本质是 VMS，不是 HR 系统**：它管理的是企业与外部供应商之间的"用工交易"——需求、候选人、工单、工时、发票、离场，而不是员工档案与薪酬计算[cite:1][cite:3]。

2. **产品是三件套**：Contingent Workforce Management（按工时/按人）、Services Procurement（按 SOW/里程碑/交付物）、Worker Profile Management（非 Payroll 外部人员台账），三者同属一个云平台[cite:1][cite:6]。

3. **覆盖 180+ 国家、21 种语言**，内置本地雇佣规则与税率表；这是它相对多数区域型 VMS 的核心壁垒[cite:1][cite:3]。

4. **市场地位**：SAP Fieldglass 被 Ardent Partners 2025 VMS Technology Advisor 评为 Market Leader，并获"AI 创新 Elite Performer"；SAP 整体在 2025 Gartner Source-to-Pay Suites MQ 中为 Leader（后者是套件口径，不是 VMS 单品口径）[cite:9][cite:10]。

5. **CWM 的流程是"需求 → 招聘 → 工单 → 工时 → 发票 → 离场"**：岗位发布支持费率卡、费率变更矩阵、分层供应商分发、多元供应商要求；候选人侧支持简历排序、横向对比、自动入职、背景调查、DocuSign[cite:3][cite:6]。

6. **Services Procurement 的流程是"招标/直采 → SOW → 里程碑/交付物 → 服务确认 → 开票 → PMO 治理"**：支持固定价、里程碑、T&M 三类付款结构，支持 Master SOW、服务条目确认（service entry sheet）与采购订单层级[cite:4][cite:6]。

7. **审批是"按单据 + 多级 + 金额 + 任期"的**：需求、工单、工单延期、工时表、发票各自可配审批流；任期条件用于防共同雇佣（co-employment）风险，这是 Fieldglass 区别于普通采购系统的重要设计[cite:6]。

8. **财务闭环是"工时表 → 自动发票 → 应付"**：已批准的工时表可按规则自动转发票，发票数据可直接进入 AP；开票周期（周/月）可配置[cite:6]。

9. **Worker Profile 是"第四类外部人员"的补丁**：给不进 VMS 工单、不填工时的人一个主数据与安全身份（Master Worker ID + Security ID），跟踪资质、培训、门禁、资产与"不再录用"标记[cite:5]。

10. **对自建平台最有价值的三点**：① 供应商双边门户 + 单据级审批；② 费率卡/费率变更矩阵作为独立规则对象；③ 工时/交付确认 → 发票的自动结算链。**不要**把外部用工塞进员工 HR 模型，也不要把 SOW 外包塞进工序委外模型。

---

## 2. 概念边界：Fieldglass 管什么、不管什么

### 2.1 三个产品的分工

| 产品 | 管谁 | 结算基础 | 核心单据 | 典型行业 |
|---|---|---|---|---|
| **Contingent Workforce Management** | 派遣工、临时工、合同工、独立顾问 | 工时（小时/天） | 需求（Requisition）、工单（Work Order）、工时表、发票 | 制造、零售、仓储、银行后台 |
| **Services Procurement** | 服务商、项目团队、BPO、 offshore 团队 | 固定价 / 里程碑 / T&M | SOW、SOW Bid、里程碑、交付物、服务条目确认、发票 | 咨询、营销、IT、检修、工程 |
| **Worker Profile Management** | 不挂工单/SOW 的非 Payroll 人员 | 不结算 | Worker Profile、Security ID、资质/培训/资产记录 | 园区、工厂、数据中心、访客型外部人员 |

### 2.2 与相邻产品的边界

| 能力 | Fieldglass | 相邻产品 |
|---|---|---|
| 内部员工排班/工时/缺勤 | 不做 | SAP SuccessFactors Time Tracking / Time Off |
| 内部员工薪酬计算 | 不做 | SAP SuccessFactors Employee Central Payroll / SAP HCM Payroll |
| 供应商主数据与采购订单 | 可集成，不替代 | SAP S/4HANA、SAP Ariba |
| 服务合同与法务条款 | 管理 SOW 条款与付款特征，不替代 CLM | SAP Ariba Contracts / S/4HANA |
| 发票与应付 | 生成/校验发票，付款在 ERP | SAP S/4HANA Finance、Ariba Invoice Management |
| 生产工序委外/外协加工 | 不做 | SAP S/4HANA 委外加工、工序外协 |
| 总劳动力视图 | 提供外部侧数据 | SAP SuccessFactors + Fieldglass 的 Total Workforce Management |

> 这条边界非常重要：**Fieldglass 是"人的外包交易平台"，不是"生产外包执行系统"**。工序委外看的是物料、工序、质量与加工费；Fieldglass 看的是人、工时、费率与服务交付。

### 2.3 "劳动力外包"与"劳务派遣"的区别

- **劳务派遣**：供应商是与员工签劳动合同的雇主，企业按工时付费，承担共同雇佣风险；Fieldglass 用任期审批、费率卡、工时表、供应商评分来管控。
- **业务外包（SOW）**：供应商交付的是"结果"，企业按里程碑/交付物付费；Fieldglass 用 SOW、交付物验收、服务条目确认来管控。
- **独立顾问**：介于两者之间，按工时或按天计费，但需要资质、保密、合规审查；Fieldglass 用 Candidate Portal、Talent Pool、Worker Profile 管控。

三者的共同点是：**都不是企业内部员工，都不能进内部 HR 的薪酬与排班模型**。这正是 Fieldglass 存在的理由。

---

## 3. 产品拼图与套件关系

```text
SAP SuccessFactors（内部员工）
   │  Employee Central / Time Tracking / Time Off
   │
   ├── Total Workforce Management（总劳动力视图）
   │
SAP Fieldglass（外部劳动力）
   ├── Contingent Workforce Management
   │     需求 → 候选人 → 工单 → 工时/费用 → 发票 → 离场
   ├── Services Procurement
   │     SOW Bid / 直采 → SOW → 里程碑/交付物 → 服务确认 → 发票
   └── Worker Profile Management
   │     Master Worker ID / Security ID / 资质 / 培训 / 资产
   │
   ├── 横向能力：Global Pay Engine、Invoicing、Time & Expense、
   │            Analytics/Visualizer、PMO Dashboard、Mobile、Active Guidance
   │
   └── 集成：SAP S/4HANA、SAP Ariba、SAP SuccessFactors、DocuSign、
            非 SAP ERP、API、Digital Partner Network
```

关键关系：

- **Fieldglass 不替代 SuccessFactors**：内部员工仍在 SuccessFactors；Fieldglass 只补外部侧[cite:2][cite:12]。
- **Fieldglass 不替代 Ariba/S/4HANA**：它把外部用工的"需求—工单—工时—发票"结构化，然后把采购订单、供应商、发票、付款推给 ERP[cite:3][cite:4]。
- **Total Workforce Management 是"视图"不是"合并"**：两边数据模型不合并，通过集成做统一查询与合规口径[cite:2]。

---

## 4. 对象模型

### 4.1 Contingent Workforce 域

| 对象 | 含义 | 关键字段/能力 |
|---|---|---|
| **Requisition / Job Posting** | 用工需求与岗位发布 | 职位、起止日期、地点、成本中心、技能/等级/经验、证书、费率卡[cite:6] |
| **Rate Card** | 合同费率卡 | 按岗位/地区/供应商约束计费费率[cite:6] |
| **Rate Change Matrix** | 费率变更矩阵 | 预定义未来费率变化（薪酬公平法规、任期折扣）[cite:6] |
| **Distribution List** | 供应商分发列表 | 按层级（tier 1/2/3）、按时间或提交数量放开、按地点/单元定向、多元供应商要求[cite:6] |
| **Candidate / Submission** | 供应商提交的候选人 | 简历、证书、评分、排名、历史雇主标记[cite:6] |
| **Work Order** | 用工工单（合同） | 费率、起止、成本中心、地点、审批、延期[cite:6] |
| **Timesheet** | 工时表 | 工时、加班、费用、审批、自动开票[cite:3][cite:6] |
| **Expense Sheet** | 费用表 | 差旅、津贴、可计费/不可计费[cite:3][cite:6] |
| **Invoice** | 发票 | 形式发票、自动开票、开票规则、税额[cite:6] |
| **Worker** | 外部工作人员 | Master Worker ID、Security ID、资质、培训、资产、再录用资格[cite:5] |

### 4.2 Services Procurement 域

| 对象 | 含义 | 关键字段/能力 |
|---|---|---|
| **SOW Bid** | 服务招标 | 标准模板、类别化条款、供应商短名单、并排比价、内部协作[cite:6] |
| **Statement of Work (SOW)** | 工作说明书 | 范围、交付物、里程碑、付款特征、条款、起止[cite:4][cite:6] |
| **Master SOW** | 主 SOW | 框架协议，下挂多个项目/工作包[cite:6] |
| **Milestone** | 里程碑 | 付款节点、验收条件[cite:4] |
| **Deliverable** | 交付物 | 验收标准、质量记录[cite:4] |
| **Service Entry Sheet** | 服务条目确认 | 按实际服务确认工作量/金额，作为开票依据[cite:4] |
| **Purchase Order Hierarchy** | 采购订单层级 | SOW/项目与 PO 的对应关系[cite:4] |
| **Supplier / Service Provider** | 服务商 | 资质、绩效、合同、费率[cite:4] |
| **PMO Dashboard** | 项目治理看板 | 多 SOW、多供应商、预算/进度/风险[cite:4][cite:6] |

### 4.3 Worker Profile 域

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Worker Profile** | 外部人员标准档案 | 联系方式、工作历史、资质、培训、资产访问[cite:5] |
| **Master Worker ID** | 跨工单/跨部门的主身份 | 同一个人在不同项目/供应商下保持同一身份[cite:5] |
| **Security ID** | 安全身份 | 门禁、系统访问、离场回收[cite:5] |
| **Certification / Training** | 资质与培训 | 到期提醒、供应商维护、合规证据[cite:5] |
| **Asset** | 资产 | 笔记本、门禁卡、工牌，离场回收[cite:5] |
| **Do-Not-Rehire Flag** | 不再录用标记 | 跨经理、跨部门生效[cite:5] |

### 4.4 横切对象

| 对象 | 作用 |
|---|---|
| **Approval Workflow** | 按单据类型配置多级审批、金额阈值、部门、任期条件[cite:6] |
| **Global Pay Engine** | 费率、税费、币种、本地规则的统一计算底座（官方能力清单列为横切能力）[cite:6] |
| **Invoicing Rules** | 开票周期、自动开票、形式发票、税额[cite:6] |
| **Analytics / Visualizer** | 实时报表、可配置看板、跨模块数据[cite:6] |
| **Decision Wizard / Active Guidance** | 引导式决策与配置，降低管理员操作门槛[cite:6] |
| **Integration / API** | 与 S/4HANA、Ariba、SuccessFactors、DocuSign、非 SAP ERP 对接[cite:3][cite:4] |

---

## 5. 核心流程

### 5.1 Contingent Workforce：需求 → 招聘 → 工单 → 工时 → 发票 → 离场

```text
用工需求（Requisition / Job Posting）
   ├─ 岗位信息：职位、起止、地点、成本中心
   ├─ 资格要求：技能、等级、经验、证书
   ├─ 费率卡 / 费率变更矩阵
   └─ 审批（多级、金额、部门、任期）
        ↓
供应商分发（分层 tier 1/2/3；按时间或提交数量放开；按地点定向）
        ↓
供应商提交候选人（简历、证书、评分）
        ↓
候选人评审（ML 简历排序、潜在候选人、并排对比、短名单、面试、反馈）
        ↓
录用与入职（背景调查、Security ID、资产、DocuSign）
        ↓
Work Order（工单：费率、起止、成本中心、审批）
        ↓
Timesheet / Expense（工时、加班、费用、审批）
        ↓
Invoice（已批准工时表自动转发票；开票规则；税额）
        ↓
AP / ERP 付款
        ↓
绩效评估 → 离场 / 再录用资格
```

关键机制：

- **需求复用**：新岗位可从模板或历史岗位创建，减少重复配置[cite:6]。
- **候选人排序**：机器学习按简历与岗位要求的匹配度排序；系统会提示"潜在候选人"（同 job code 的历史人员），并做并排对比[cite:6]。
- **批量用工**：Auto-Engage / Auto-Register 可让大批同技能工人从"提交"直接跳到"注册/入职"，适合工业与生产场景[cite:6]。
- **入职任务**：背景调查、药品检测、资产申请、安全徽章、保密协议等可作为任务清单分派给经理/供应商/工人，并跟踪完成情况[cite:6]。
- **历史与合规**：历史用工数据用于再录用评估，但不无限期保留（GDPR）[cite:6]。

### 5.2 Services Procurement：招标/直采 → SOW → 交付 → 确认 → 开票

```text
服务需求
   ├─ 竞争性：SOW Bid（多家合格供应商）
   └─ 单一来源：直接创建 SOW
        ↓
SOW Bid
   ├─ 按服务类别预置模板、条款、术语、付款特征
   ├─ 类别化优先供应商名单
   ├─ 内部协作（发标前统一口径）
   └─ 供应商响应并排比价（成本、时间线、人员计划）
        ↓
授标 → 自动生成 SOW（条款、付款特征、里程碑）
        ↓
执行
   ├─ 里程碑 / 交付物跟踪
   ├─ Service Entry Sheet（服务条目确认）
   ├─ Time Processing（按合同费率自动计时计费）
   └─ PO 层级对应
        ↓
验收 → 开票 → 付款
        ↓
PMO Dashboard（多 SOW、预算、进度、风险）
```

关键机制：

- **两类寻源**：SOW Bid 用于运营型竞争寻源；单源项目可直接建 SOW。两条路径由采购策略决定[cite:6]。
- **类别化配置**：营销服务、维护服务等可按类别设置模板、规则、术语与工作流，避免"一套流程打天下"[cite:6]。
- **Master SOW**：框架型主 SOW 下挂多个项目/工作包，适合长期服务商[cite:6]。
- **服务确认**：Service Entry Sheet 是"干了多少、值多少钱"的确认单据，是 SOW 开票的依据[cite:4]。
- **治理**：PMO Dashboard 汇总多项目、多供应商的预算、进度与风险[cite:4][cite:6]。

### 5.3 Worker Profile：登记 → 身份 → 合规 → 离场

```text
批量上传 / 供应商维护 / 管理员录入
        ↓
Worker Profile（标准档案）
        ↓
Master Worker ID + Security ID
        ↓
入职任务（背景调查、安全培训、资质、门禁、资产）
        ↓
在场期间（资质到期提醒、培训进度、访问权限）
        ↓
离场（回收资产、关闭门禁/系统权限）
        ↓
Do-Not-Rehire 标记（跨经理/跨部门）
```

关键机制：

- **覆盖"系统外"的人**：即使没有工单、没有工时表、没有 SOW，也能有标准档案[cite:5]。
- **身份贯通**：Master Worker ID 跟人走，Security ID 跟访问走；同一个人换供应商/换项目仍是同一身份[cite:5]。
- **可独立部署**：Worker Profile 是独立云应用，无前置条件，可与本地/云端系统集成[cite:5]。

### 5.4 财务结算：工时/服务确认 → 发票 → 应付

- **自动开票**：已批准的工时表可按规则自动转为发票，发票数据可直接下载到 AP 系统处理付款[cite:6]。
- **开票规则**：可按周、按月或自定义周期；开票规则高度可配置[cite:6]。
- **形式发票**：CWM 支持与合同条款一致的形式发票（pro forma invoice）[cite:3]。
- **税率与币种**：由 Global Pay Engine 与本地化税率表支撑（官方能力清单列为横切能力）[cite:6]。
- **SOW 侧**：按里程碑/交付物/服务条目确认开票，而不是按工时表[cite:4]。

---

## 6. 规则与状态

### 6.1 审批规则

| 规则维度 | 说明 |
|---|---|
| 单据类型 | 需求、工单、工单延期、工时表、发票各自独立审批流[cite:6] |
| 多级授权 | 支持多级审批与金额阈值[cite:6] |
| 组织维度 | 可跨部门/职能配置审批人[cite:6] |
| 任期条件 | 用工时长触发额外审批，用于控制共同雇佣风险[cite:6] |
| 供应商侧 | 供应商提交、变更、开票也可纳入审批链[cite:6] |

### 6.2 费率规则

- **费率卡（Rate Card）**：合同费率必须在岗位发布与工单中执行，防止供应商报高价[cite:6]。
- **费率变更矩阵（Rate Change Matrix）**：预定义未来费率变化，例如薪酬公平法规导致的调整、随任期递减的折扣[cite:6]。
- **动态费率**：官方称可处理复杂费率场景（动态查找、生效排期），用于精准财务规划[cite:1]。
- **按任务变薪**：CWM 支持"按任务变化费率"的复杂场景[cite:3]。

### 6.3 供应商分发规则

- **分层分发**：tier 1 优先，tier 2/3 在 tier 1 超时或提交不足后放开[cite:6]。
- **触发条件**：按时间（给 tier 1 X 小时）或按提交数量（要求 X 份提交）[cite:6]。
- **定向**：分发列表可绑定地点/单元，把岗位推给最合适的供应商[cite:6]。
- **多元供应商**：可允许、建议或强制每个需求包含多元供应商，按岗位/单元/劳动类别配置[cite:6]。
- **数字伙伴网络**：通过预置集成接入外部招聘/人才平台[cite:6]。

### 6.4 合规规则

| 风险 | Fieldglass 的控制点 |
|---|---|
| 共同雇佣（co-employment） | 任期条件审批、工单时长控制、供应商合同约束[cite:6] |
| 用工分类（employee vs contractor） | 改进的用工分类与资格管理[cite:3] |
| 安全与访问 | Security ID、背景调查、门禁与系统访问限制、资产回收[cite:3][cite:5] |
| 本地劳动法/税务 | 180+ 国家本地化雇佣规则与税率表[cite:1][cite:3] |
| 数据保留 | 历史用工数据按 GDPR 等要求限制保留期[cite:6] |
| 服务商安全合规 | SOW 执行期间的安全与安保政策合规、人员链式追踪[cite:4] |

### 6.5 SOW 付款规则

- **固定价（Fixed Price）**：按整体交付付款；
- **里程碑（Milestone）**：按里程碑验收付款；
- **T&M**：按工时/服务条目付款；
- 三种结构可在同一平台管理，并由 SOW 的付款特征字段驱动[cite:6]。

### 6.6 状态机（分析抽象）

| 对象 | 状态序列 |
|---|---|
| Requisition | 草稿 → 待审批 → 已发布 → 寻源中 → 已选人 → 关闭/取消 |
| Work Order | 草稿 → 待审批 → 生效 → 延期待批 → 已结束 → 已关闭 |
| Timesheet | 草稿 → 已提交 → 已批准/已驳回 → 已开票 |
| Invoice | 形式发票 → 已提交 → 已批准 → 已付款 → 已对账 |
| SOW | 草稿 → 招标中 → 已授标 → 执行中 → 验收中 → 已关闭 |
| Worker Profile | 已登记 → 入职中 → 在场 → 离场中 → 已离场（可标记不再录用） |

> 说明：上表是**基于官方能力描述的分析抽象**，不是 SAP 公布的枚举值；实际状态以租户配置与业务流程为准。

---

## 7. 集成面

| 集成方向 | 能力 | 说明 |
|---|---|---|
| **SAP S/4HANA** | 供应商、采购订单、发票、付款、成本中心 | 原生集成，减少中间件[cite:3][cite:4] |
| **SAP Ariba** | 寻源、合同、供应商管理、发票 | 与 Fieldglass 组成 source-to-pay 闭环[cite:3][cite:10] |
| **SAP SuccessFactors** | 员工主数据、Total Workforce 视图 | 内部 + 外部统一视图[cite:2][cite:3] |
| **DocuSign** | 合同、NDA、道德确认、利益冲突披露 | 入职流程内签署[cite:3][cite:6] |
| **非 SAP ERP** | 通过 API/集成工具对接 | 官方称支持 SAP 与非 SAP ERP[cite:1][cite:4] |
| **AP / 财务系统** | 发票数据下载/推送 | 自动开票后进入 AP[cite:6] |
| **人才平台** | Digital Partner Network、FMS 工具、人才池 | 扩展寻源渠道[cite:6] |
| **移动端** | 审批、工时、任务 | 经理与工人移动操作[cite:6] |
| **分析** | Visualizer、PMO Dashboard、实时报表 | 跨模块数据[cite:6] |

---

## 8. 与 Workday VNDLY / Oracle / 自建方案的对照

### 8.1 三家外部劳动力产品对照

| 维度 | SAP Fieldglass | Workday VNDLY | Oracle |
|---|---|---|---|
| 产品形态 | 独立 VMS，三产品（CWM / Services Procurement / Worker Profile）[cite:1] | 独立 VMS，可配 Workday HCM[cite:7][cite:8] | 无同等级独立 VMS；以 Fusion Procurement 的 Services Procurement + HCM 合同工为主 |
| 外部用工对象 | 派遣、合同工、独立顾问、服务商、非 Payroll 人员[cite:1] | 延伸劳动力、SOW、worker profile[cite:8] | 采购侧服务商 + HCM 侧 contingent worker |
| SOW | SOW Bid、Master SOW、里程碑、交付物、服务条目确认[cite:4][cite:6] | 支持 SOW 需求[cite:8] | 服务采购与项目合同 |
| Worker Profile | 独立应用，覆盖无工单人员[cite:5] | 提供 worker profile 能力[cite:8] | 依赖 HCM/供应商主数据 |
| 费率 | 费率卡 + 费率变更矩阵 + 动态费率[cite:1][cite:6] | 费率管理与开票[cite:8] | 采购合同费率 |
| 开票 | 工时表自动开票、开票规则、形式发票[cite:6] | 开票与费率管理[cite:8] | Ariba/ERP 开票 |
| 合规 | 180+ 国家、21 语言、本地雇佣规则与税率[cite:1] | 全球覆盖，依赖 Workday 合规能力 | 依赖 Oracle/本地化 |
| 集成 | S/4HANA、Ariba、SuccessFactors、DocuSign、非 SAP ERP[cite:3][cite:4] | Workday HCM + 第三方[cite:7] | Fusion ERP/HCM 原生 |
| 市场认知 | Ardent Partners VMS Market Leader[cite:9][cite:10] | 定位"行业领先 VMS"[cite:7] | 非 VMS 单品领导者 |

> 纠偏说明：上一份《Workday 劳动力管理研究报告》把"外部合同工采购与结算（VMS）"标为 Workday 的"部分"能力。准确表述应为：**Workday 通过收购 VNDLY 提供独立 VMS（Workday VNDLY），与 Workday HCM 搭配**；它不在 WFM 四产品线内，但属于 Workday 的外部劳动力拼图[cite:7][cite:8]。

### 8.2 与"自建平台"的对照

| 维度 | Fieldglass | 自建平台可复用域 |
|---|---|---|
| 供应商 | 供应商注册、分层、评分、合同 | 已有供应商生命周期、战略合同 |
| 需求 | Requisition / Job Posting | 采购申请、用工申请 |
| 合同 | Work Order / SOW | 合同域、工序委外 |
| 执行 | Timesheet / Service Entry Sheet | 工时、任务、服务确认 |
| 结算 | Invoice / AP | 发票、应付、成本 |
| 身份 | Master Worker ID / Security ID | 人员主数据、门禁（若有） |
| 合规 | 任期、分类、税率、本地化 | 规则引擎、审计 |

结论：**Fieldglass 的每个对象在自建平台都能找到落点，但"外部用工"必须作为独立域建模**，不能直接复用员工 HR 或生产委外。

---

## 9. 对自建平台的设计启示

### 9.1 双边门户 + 单据链

Fieldglass 的本质是"买方—供应商—工人"三边协同，且每个环节都有单据（Requisition、Work Order、Timesheet、Invoice、SOW、Service Entry Sheet）[cite:6]。自建平台若要做劳务外包，应优先建：

- 供应商门户（接需求、提候选人、报工时、开票）；
- 工人门户（完善档案、签文件、填工时、看排班）；
- 内部审批台（按单据、金额、任期路由）。

这比"先做一个外包人员花名册"更接近真实业务。

### 9.2 费率卡与费率变更矩阵独立建模

费率不是一个字段，而是**带生效日期、按岗位/地区/供应商/任务维度的规则对象**，还需要"未来变更矩阵"来处理薪酬公平法规与任期折扣[cite:6]。建议对象：

```text
rate_card(供应商, 岗位/技能, 地区, 生效区间, 币种, 费率)
rate_change_matrix(触发条件, 生效日期, 变更幅度/新费率)
```

这与平台已有的"战略合同层"和"规则模型分域"可以直接对齐。

### 9.3 工时/服务确认 → 发票的自动结算链

Fieldglass 把"已批准工时表"直接转成发票，并允许配置开票周期[cite:6]。自建平台可复用现有发票/应付域，增加两类结算源：

- **工时型**：工时表审批通过 → 生成形式发票 → 应付；
- **交付型**：服务条目确认/里程碑验收 → 生成发票 → 应付。

关键是**结算源单据可追溯**：每张发票都能回到工时表或服务确认单。

### 9.4 Master Worker ID + Security ID 的双身份

外部人员的特点是"跨供应商、跨项目、跨门禁系统流动"。Fieldglass 用 Master Worker ID 保证同一个人只有一条主档案，用 Security ID 管理门禁/系统访问，并支持"不再录用"标记[cite:5]。自建平台若涉及园区/工厂场景，应把"人员身份"与"访问权限"分开建模。

### 9.5 供应商分层与评分

分层分发（tier 1/2/3）、按时间或提交量放开、多元供应商要求，是 Fieldglass 控制寻源质量的核心机制[cite:6]。平台可复用供应商生命周期中的绩效评分，增加：

- 供应商层级（tier）；
- 分发规则（时间/数量触发）；
- 类别偏好（按服务类别维护优先名单）；
- 多样性与合规标记。

### 9.6 与现有域的映射建议

| Fieldglass 对象 | 平台现有域 | 建议 |
|---|---|---|
| Supplier | 供应商生命周期 | 增加"外部用工供应商"类型与层级 |
| Requisition | 采购申请 | 增加"用工需求"子类型（岗位、技能、费率卡） |
| Work Order | 战略合同 / 采购订单 | 增加"用工工单"（按工时结算） |
| SOW | 战略合同 / 工序委外 | **新增"服务 SOW"**，不要复用工序委外 |
| Timesheet | 任务/工时（待建） | 新增工时表与审批 |
| Service Entry Sheet | 服务确认（待建） | 新增交付物/服务确认 |
| Invoice | 发票/应付 | 增加工时型与交付型两类结算源 |
| Worker Profile | 人员主数据 | 新增"外部人员档案 + Security ID" |

### 9.7 不要照搬的三件事

1. **不要把外部用工放进员工 HR 模型**：员工有排班、假期、薪酬；外部人员有供应商、工单、费率、发票。两者共享"人"的身份，但不共享生命周期。
2. **不要把 SOW 外包塞进工序委外**：工序委外管物料、工序、质量、加工费；SOW 管范围、交付物、里程碑、服务确认。
3. **不要一开始就做全量 180 国合规**：先把一个国家的税率、合同、开票跑通，再按国家扩展；Fieldglass 的本地化是长期积累，不是单点功能。

---

## 10. 资料缺口与不确定性

1. **定价**：官方仅说明"按需定价，支持年度订阅与用量计费，规模越大单价越低"，未公开列表价与模块打包方式[cite:1]。
2. **算法与 AI**：简历排序、潜在候选人、费率动态查找的具体算法未公开；Joule/Contingent Workforce Assistant 的 GA 范围与语言支持需逐项核实[cite:3][cite:6]。
3. **Global Pay Engine 细节**：官方能力清单列出该能力，但税率计算、币种换算、国家覆盖的具体规则未公开[cite:6]。
4. **中国本地化**：Fieldglass 的 180+ 国家覆盖是否包含中国增值税发票、劳务派遣合规、数据驻留，需在项目 POC 中验证；公开资料未给出中国专属说明。
5. **180+ 国家的实际深度**：官方口径是"本地化雇佣规则与税率表"，但各国深度不一，不能等同于"每国都能直接上线"[cite:1][cite:3]。
6. **MSP 模式**：Fieldglass 支持 MSP 运营（候选人评审中出现 MSP 角色），但 MSP 的计费、治理与系统边界未在公开资料中展开[cite:6]。
7. **S/4HANA 集成对象**：官方称原生集成，但具体接口、对象映射、实施工作量需参考 SAP Help/实施文档，本文未做 hands-on 验证[cite:3][cite:4]。
8. **分析师报告原文**：Ardent Partners VMS Technology Advisor 与 Gartner MQ 均为付费报告，本文仅引用公开摘要与厂商转述，未获取完整评分细节[cite:9][cite:10]。
9. **竞品对比口径**：Workday VNDLY 与 Oracle 的对比基于公开产品页，未做同场景配置对比；结论应视为"公开资料层面的定位差异"[cite:7][cite:8]。

---

## 11. 参考来源

1. SAP, "What is SAP Fieldglass?" — https://www.sap.com/products/spend-management/about-fieldglass.html
2. SAP, "External Workforce and Services" — https://www.sap.com/products/spend-management/external-workforce-and-services.html
3. SAP, "SAP Fieldglass Contingent Workforce Management" — https://www.sap.com/products/hcm/contingent-workforce-management.html
4. SAP, "SAP Fieldglass Services Procurement" — https://www.sap.com/products/spend-management/services-procurement.html
5. SAP, "SAP Fieldglass Worker Profile Management" — https://www.sap.com/products/hcm/worker-profile-management.html
6. SAP, "SAP Fieldglass Application Capabilities Overview"（G-Cloud 14 服务说明文档，2022）— https://assets.applytosupply.digitalmarketplace.service.gov.uk/g-cloud-14/documents/92801/673399395080957-service-definition-document-2022-05-05-1538.pdf
7. Workday, "Workday VNDLY Vendor Management System" — https://www.workday.com/en-us/products/vndly-vms/overview.html
8. Workday, "Workday VNDLY" 数据表 — https://www.workday.com/content/dam/web/uk/documents/datasheets/workday-vndly-datasheet.pdf
9. SAVIC, "SAP Fieldglass AI 2026: Joule & Skills Matching"（转述 Ardent Partners 2025 VMS Technology Advisor）— https://www.savictech.com/insights/sap-fieldglass-ai-joule-external-workforce-skills-2026/
10. SAP UK, "SAP Fieldglass Services Procurement"（含 Gartner S2P 2025 与 Ardent VMS 徽章说明）— http://global.sap.com/uk/products/spend-management/services-procurement.html
11. SAP 中国, "支出管理 | 外部劳动力和服务" — https://www.sap.cn/products/spend-management/external-workforce-and-services.html
12. 本地配套报告：Workday 劳动力管理研究报告 — `research-workday-workforce-management-2026-12-05.md`
13. 本地配套报告：SAP 劳动力管理研究报告 — `research-sap-workforce-management-2026-12-05.md`
14. 本地配套报告：Oracle Fusion 劳动力管理研究报告 — `research-fusion-workforce-management-2026-12-05.md`

---

*本文为公开资料研究，不构成选型建议。Fieldglass 的具体能力、定价与本地化覆盖以实际合同、租户配置与实施评估为准。*