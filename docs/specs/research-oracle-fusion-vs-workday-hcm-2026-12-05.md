# Oracle Fusion Cloud HCM 与 Workday HCM 对比研究报告
## —— 核心 HR 对象模型、薪酬、时间缺勤与人才招聘的架构差异

> 研究日期：2026-12-05
> 研究对象：Oracle Fusion Cloud HCM 与 Workday HCM（核心人事、薪酬、时间与缺勤、招聘与人才）
> 配套阅读：[Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md)、[Workday 劳动力管理研究报告](research-workday-workforce-management-2026-12-05.md)、[SAP 劳动力管理研究报告](research-sap-workforce-management-2026-12-05.md)、[SAP Fieldglass 外部劳动力管理研究报告](research-sap-fieldglass-external-workforce-2026-12-05.md)、[人员模型、组织模型与编制深度分析](research-hcm-person-org-headcount-deep-dive-2026-12-05.md)
> 口径说明：本文区分**官方文档事实**（docs.oracle.com、doc.workday.com）、**官方产品/新闻表述**（oracle.com、workday.com）与**分析判断**（作者基于双方对象模型推导）。两家定价、许可打包与部分本地化细节未公开，统一在第 13 节列为资料缺口。本文不展开劳动力管理（WFM）细节，该部分见上述配套报告。

---

## 引言

Oracle Fusion Cloud HCM 与 Workday HCM 是同一梯队的两套云 HCM，功能清单高度重叠：核心人事、招聘、入职、绩效、继任、学习、薪酬、时间与缺勤、分析、AI，两家都有。2025 年 Gartner《Cloud HCM Suites for 1,000+ Employee Enterprises》魔力象限中，两家均为 Leader，且都宣称连续第 10 年入选[cite:29][cite:52]。

因此，真正决定选型与借鉴价值的不是"谁功能多"，而是**同一件事在两边被建模成什么**：

- **Oracle 的起点是"雇佣关系"**：一个自然人（Person）可以有多个雇佣关系（Work Relationship），每个雇佣关系下可以有多个任职（Assignment）。法人、业务单元、部门是静态组织结构，职位（Position）是可选的编制载体[cite:1][cite:2][cite:8]。
- **Workday 的起点是"工作者 + 监督型组织"**：一个 Worker 挂在唯一的主监督型组织下，通过 Position 或 Job 表达岗位；组织本身是一棵按汇报关系生长的树，重组是一次有生效日的组织事件[cite:30][cite:31][cite:34]。

这两种起点，会一路传导到编制校验、全球调动、薪酬发薪单元、时间审批、招聘需求、报表口径，甚至实施团队的配置习惯。

本报告按"对象模型 → 核心流程 → 人才 → 薪酬 → 时间缺勤 → 规则与扩展 → 对比总表 → 自建启示"展开，重点回答：**同一业务需求，两套系统各自怎么落，差异在哪，哪些设计值得自建平台借鉴。**

---

## 1. 结论先行

1. **两家的市场地位接近，架构哲学相反**：2025 Gartner Cloud HCM Suites（1000+ 员工企业）两家均为 Leader[cite:29][cite:52]；Oracle 走"套件 + 可配置 + 强本地化"路线，Workday 走"单一对象模型 + 统一平台 + 流程框架"路线。

2. **Oracle 的雇佣模型是三层，Workday 是两层**：Oracle 为 Person → Work Relationship → Assignment；Workday 为 Worker →（Position 或 Job）→ Assignment。前者天生支持"一人多法人、多雇佣关系、多任职"，后者用 Additional Job / 多 Position 表达兼任，不把"雇佣关系"做成独立对象[cite:1][cite:2][cite:30][cite:31]。

3. **组织模型差异最大**：Oracle 是"法人 → 业务单元 → 部门"的**静态结构**，汇报关系是职位/任职上的属性；Workday 的**监督型组织**就是主组织树，矩阵组织只做虚线，Company / Cost Center / Region / Location 各自独立[cite:8][cite:30]。做组织报表时，两家的"部门"含义并不等价。

4. **编制落地方式不同**：Oracle 把 FTE、最大人数（MAX_PERSONS）、招聘状态放在 Position 上，并可在 Offer 环节校验编制[cite:9][cite:10]；Workday 提供两种模式——Position Management 按职位逐个控编，Job Management 在监督组织层设招聘限制。**模式一旦选定，后续报表与流程都随之改变**[cite:31]。

5. **生效日期的实现深度不同**：Oracle 的 Date Effectivity 支持生效日期 + 生效序号（Effective Sequence），同一天多次变更可排序、可回溯；Workday 的 Effective Dating 与业务流程绑定，未来生效的变更由流程驱动[cite:6][cite:32]。前者更像"时态数据库"，后者更像"带生效日的审批流"。

6. **薪酬的发薪单元不同**：Oracle 以 Payroll Relationship（人员与发薪法人 PSU 的关系）为计算单元，Element + Element Entry + Fast Formula + Payroll Run 构成计算链，成本经 SLA 进总账[cite:11][cite:12][cite:13][cite:14]；Workday 以 Pay Group 聚合，Pay Component + Payroll Input + 计算与结算，成本按 worktag 直接进财务[cite:35][cite:37][cite:38]。

7. **本地化覆盖都靠"原生 + 伙伴"两层**：Oracle 原生引擎覆盖 60+ 国家，其余经 payroll interface 与伙伴覆盖 160+[cite:15]；Workday 原生覆盖 AU / CA / FR / IE / UK / US，其余经 Global Payroll Connect / Cloud Connect 与认证伙伴，官方口径 60+ 国家[cite:36][cite:46][cite:47]。**中国场景两家都必须做专项验证**。

8. **时间与缺勤都是"记录 → 计算 → 审批 → 交薪"**：Oracle Time and Labor 用时间卡 + 规则模板 + 实时校验计算，Absence 用缺勤类型 + 应计计划 + 资格计划[cite:16][cite:17][cite:18]；Workday 用 time block → calculated time block，Absence 用 Time Off Plan + LOA[cite:39][cite:40][cite:41]。排班在两家都不是核心 HCM 的一部分，而是独立模块/SKU[cite:19][cite:42]。

9. **人才侧各有侧重**：Oracle 的优势是"招聘 → 入职 Journey → 薪酬"的套件闭环[cite:20][cite:21][cite:24]；Workday 的优势是"技能本体（Skills Cloud）+ 人才编排（HiredScore）+ AI Agent"的产品化深度[cite:48][cite:54]。

10. **对自建平台最重要的一条**：先决定"人—雇佣关系—任职"三层还是"人—任职"两层。三层模型多出的不是一张表，而是"全球调动 = 结束旧关系 + 新建关系"、"一人多法人发薪"、"按任职授权"这一整套语义；两层模型更轻，但跨法人场景要靠补丁[cite:3][cite:2]。

---

## 2. 研究范围与口径

| 覆盖 | 不覆盖 |
|---|---|
| 核心 HR（人员、雇佣关系、任职、组织、职位、编制、生效日期、人员事件） | 劳动力管理（WFM）的排班算法与工时合规细节 → 见配套 WFM 报告 |
| 招聘、入职、绩效、目标、继任、学习、薪酬 | 外部劳动力 / VMS → 见 Fieldglass 报告 |
| 薪酬架构、本地化、成本归集、第三方薪酬 | 财务总账、供应链、项目组合的完整实现 |
| 时间与缺勤（工时表、缺勤、应计、排班定位） | 具体国家的税率与社保计算规则 |
| 规则引擎、安全、扩展、集成、分析、AI（简要） | 定价、许可打包、实施报价 |

> 说明：本报告以官方文档为主证据，产品页与新闻稿为辅；凡属作者推导的结论，均在文中标注"分析判断"。

---

## 3. 产品拼图对照

| 能力域 | Oracle Fusion Cloud HCM | Workday HCM |
|---|---|---|
| 核心人事 | Global HR / Core HR：Person、Work Relationship、Assignment、Date Effectivity[cite:1][cite:6] | Core HCM：Worker、Position/Job、Supervisory Organization、Business Process Framework[cite:30][cite:34] |
| 组织与编制 | Legal Entity → Business Unit → Department；Position 含 FTE/最大人数[cite:8][cite:9] | 监督型组织树；Position Management 或 Job Management 二选一[cite:31] |
| 招聘 | Oracle Recruiting Cloud：Requisition → Candidate → Offer[cite:20] | Recruiting：Job Requisition（含 Evergreen）→ Candidate → Offer[cite:43] |
| 入职 | Journeys + Checklist Template + Task Library[cite:21] | Onboarding 业务流程 + Onboarding Plan（含 pre-hire / contingent）[cite:44] |
| 绩效与继任 | Performance / Goals / Check-in；Talent Review / Succession[cite:22] | Performance / Goals / Check-ins；Talent Review / Succession[cite:48] |
| 学习 | Oracle Learning：Course / Offering / Learning Path[cite:23] | Workday Learning；Skills Cloud 技能本体[cite:48] |
| 薪酬 | Oracle Payroll：Payroll Relationship / Element / Fast Formula / Run / Costing[cite:11][cite:14] | Workday Payroll：Pay Group / Pay Component / Payroll Input / Settlement[cite:35][cite:37] |
| 时间与缺勤 | Oracle Time and Labor + Absence Management[cite:16][cite:18] | Time Tracking + Absence Management[cite:39][cite:40] |
| 排班 | Oracle Workforce Scheduling（独立模块）[cite:19] | Workday Scheduling（独立 SKU）[cite:42] |
| 分析 | OTBI / BI Publisher / Fusion HCM Analytics[cite:27] | Prism Analytics / 预建报表与看板[cite:49] |
| 扩展 | Sandbox / Page Composer / DFF-EFF / HCM Extracts / REST[cite:25][cite:26] | Workday Extend（低代码）/ EIB / Studio / REST-SOAP[cite:49] |
| AI | Fusion Agentic Applications for HR、AI Agent Studio[cite:28] | Workday Illuminate、HiredScore、Sana、ASOR[cite:50][cite:51][cite:53][cite:54] |

---

## 4. 核心 HR 对象模型

### 4.1 Oracle：Person → Work Relationship → Assignment

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Person** | 自然人 | 全局唯一；一个人可以同时是员工、临时工、非工作者[cite:1] |
| **Work Relationship** | 人与某个法人雇主（Legal Employer）之间的雇佣关系 | 类型含 Employee、Contingent Worker、Pending Worker、Nonworker；一个 Person 可有多条[cite:1] |
| **Assignment** | 雇佣关系下的具体任职 | 承载职位、职级、地点、经理、工时、薪酬；每条关系至少一个主任职；授权按任职粒度[cite:2] |
| **Legal Employer** | 发薪与雇佣的法律主体 | 全球调动会更换它，从而结束旧关系、新建关系[cite:3] |
| **Business Unit / Department** | 业务单元与部门 | 通过 reference data set 共享地点、部门、职务、职级[cite:8] |
| **Job / Position / Grade** | 职务 / 职位 / 职级 | Job 跨组织复用；Position 是 Job 在组织中的实例；职位同步默认关闭[cite:7] |

**三条关键语义**：

1. **调动（Transfer）只改 Assignment**，法人不变；**全球调动（Global Transfer）换法人**，旧 Work Relationship 终止、新关系创建[cite:3]。
2. **晋升（Promotion）**修改 Assignment 上的职级/职务/部门/职位，流程中含职位覆盖步骤[cite:5]。
3. **离职（Terminate）**结束 Work Relationship 及其全部 Assignment[cite:4]。

> 分析判断：这三条语义是三层模型的直接产物。它让"同一人在集团内两家法人同时任职"成为原生场景，也让"全球调动"在数据上表现为"两段雇佣历史"而不是一条记录改字段。

### 4.2 Workday：Worker + 两种人员配置模型

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Worker** | 统一工作者主体 | 分 Employee 与 Contingent Worker；入职前为 Pre-hire[cite:32] |
| **Position** | 职位实例 | Position Management 模式下每个职位有独立编制规则与限制[cite:31] |
| **Job** | 职务 | Job Management 模式下按监督组织统一设招聘限制，不限制可招数量[cite:31] |
| **Supervisory Organization** | 监督型组织 | HCM 主组织，构成汇报树，承载职位/职务与薪酬结构[cite:30] |
| **Matrix Organization** | 矩阵组织 | 虚线汇报，不取代主管的最终权限[cite:30] |
| **Company / Cost Center / Region / Location / Pay Group** | 法人、成本中心、职责区域、物理地点、薪酬组 | 各自独立成层级；Region 不是工作地点[cite:30] |
| **Worktag** | 财务维度 | 用于交易与报表的附加维度[cite:30] |
| **Business Process** | 业务流程 | 定义步骤、审批与路由，可按组织配置差异[cite:34] |
| **Security Group** | 安全组 | user-based / role-based / aggregation，授权载体[cite:33] |

**两种人员配置模型（必须先选）**：

- **Position Management**：每个职位单独定义编制与招聘限制，适合编制严格、岗位数量可控的组织；
- **Job Management**：对监督组织内所有 Job 统一设限制，不限制可招人数，适合快速扩张、岗位灵活的组织[cite:31]。

> 分析判断：Workday 把"编制"做成模式选择，而不是一个统一字段；Oracle 把"编制"收敛到 Position 的 FTE 与 MAX_PERSONS。前者更贴近"组织设计"，后者更贴近"岗位台账"。

### 4.3 组织模型对照

| 维度 | Oracle | Workday |
|---|---|---|
| 主组织 | 部门（Department），挂在业务单元下[cite:8] | 监督型组织（Supervisory Organization）[cite:30] |
| 法人 | Legal Employer，与 Work Relationship 绑定[cite:1] | Company，独立层级[cite:30] |
| 汇报关系 | 任职上的经理字段 + 部门层级 | 监督型组织树本身[cite:30] |
| 矩阵 | 靠经理字段与自定义 | Matrix Organization，显式建模[cite:30] |
| 重组 | 调整部门/职位/任职数据 | Reorganization Event，统一生效日并留痕[cite:30] |
| 成本维度 | 成本中心 + 自然账户 + 项目 | Worktag（成本中心/项目/基金等）[cite:30] |

### 4.4 变更机制对照

| 维度 | Oracle | Workday |
|---|---|---|
| 时间语义 | Date Effectivity：生效起止日期 + 生效序号 + 最新变更标记[cite:6] | Effective Dating：按生效日生效[cite:32] |
| 变更载体 | Action（Transfer / Promotion / Terminate 等）[cite:3][cite:4][cite:5] | Business Process（Change Job / Terminate / Move Worker 等）[cite:34] |
| 审批 | 事务审批 + 可配置工作流 | 业务流程步骤内建审批与路由[cite:34] |
| 同日多变更 | 用 Effective Sequence 排序[cite:6] | 由业务流程与生效日控制，同日多变更需拆分处理 |
| 追溯修改 | 支持回溯过去版本，可审计 | 支持生效日期回溯，审计走业务流程历史 |

> 分析判断：Oracle 的"同日多变更排序"在大型制造、轮班、兼岗场景很实用；Workday 的"变更即流程"在治理与审计上更直观。自建平台若两者都要，需要"时态表 + 流程实例"双轨，成本不低。

---

## 5. 核心 HR 流程

### 5.1 入职

```text
Oracle：
Requisition/Offer 接受 → 创建 Person + Work Relationship + Assignment
→ 校验 Legal Employer / Position / Grade / Location
→ Journeys 生成入职任务（入职前 / 当天 / 首周）
→ 薪酬 Element 分配 → 完成入职

Workday：
Offer 接受 → Pre-hire 记录 → Onboarding 业务流程
→ 分配 Supervisory Organization / Position 或 Job / Pay Group
→ Onboarding Plan 任务 → Hire 事件生效 → 转为 Employee
```

- Oracle 的入职以"三件套创建"为核心，Journey 是任务编排层[cite:1][cite:21]。
- Workday 以 Pre-hire 为过渡态，Hire 是业务流程的完成事件，Onboarding Plan 覆盖新员工、pre-hire、临时工与内部调动[cite:32][cite:44]。

### 5.2 调动、全球调动与晋升

| 场景 | Oracle | Workday |
|---|---|---|
| 部门内调动 | Transfer，改 Assignment | Change Job / Move Worker 业务流程 |
| 跨法人调动 | Global Transfer：终止旧 Work Relationship，新建关系[cite:3] | 以新 Company 的职位/额外职位表达；跨法人语义靠组织设计（分析判断） |
| 晋升 | Promotion，改职级/职务/部门/职位，含职位覆盖[cite:5] | Change Job（Promotion 原因码） |
| 兼岗 | 同一关系下多 Assignment[cite:2] | Additional Job / 多 Position |
| 薪酬联动 | 新 Assignment 上的 Element 调整 | 薪酬事件与 Compensation Review 联动[cite:45] |

### 5.3 离职

- Oracle：Terminate 结束 Work Relationship 与全部 Assignment，可配置离职检查清单与最终结算[cite:4]。
- Workday：Terminate 业务流程，含最后工作日、离职原因、离职访谈与资产回收任务；Contingent Worker 走独立的 End Contingent Worker 流程。

### 5.4 组织重组

- Oracle：调整部门层级、职位归属与任职，历史通过 Date Effectivity 保留[cite:6]。
- Workday：Reorganization Event 统一生效日，组织变动与人员移动分步执行，全程留痕[cite:30]。

---

## 6. 招聘与人才

### 6.1 招聘

| 环节 | Oracle Recruiting Cloud | Workday Recruiting |
|---|---|---|
| 需求 | Requisition，招聘官与用人经理协作[cite:20] | Job Requisition；支持 Evergreen 高频岗位[cite:43] |
| 候选人 | 候选人池、筛选、面试、评估 | 候选人池、面试、评估、人才社区 |
| Offer | Job Offer，含开始日期、岗位、薪资；接受后移交 HR[cite:20] | Offer Letter，审批后转 Hire |
| 编制校验 | 可按 Position 招聘状态与在岗人数校验[cite:10] | Position Management 下按职位限制；Job Management 下按组织限制[cite:31] |
| 转化 | 候选人接受 → 创建 Person/关系/任职 | Offer 接受 → Pre-hire → Hire 业务流程 |

**差异**：Oracle 的 Offer 与核心 HR 的"三件套创建"衔接更直接；Workday 的 Evergreen Requisition 更适合零售、医疗、制造的高频流动岗位，但 Evergreen 不能直接走到 Hire，必须转入正式需求[cite:43]。

### 6.2 入职、绩效、继任、学习

| 能力 | Oracle | Workday |
|---|---|---|
| 入职 | Journeys + Checklist + Task Library[cite:21] | Onboarding BP + Onboarding Plan[cite:44] |
| 目标与绩效 | Goals、Check-in、绩效评估[cite:22] | Goals、Check-ins、Performance Review |
| 继任 | Talent Review、Succession、人才池[cite:22] | Talent Review、Succession、人才池 |
| 学习 | Course / Offering / Learning Path[cite:23] | Workday Learning + Skills Cloud[cite:48] |
| 技能 | 技能与人才档案（套件内） | Skills Cloud 技能本体，官方称 12 万+ 技能[cite:48] |
| 薪酬周期 | Workforce Compensation：预算池、资格、审批[cite:24] | Merit / Bonus Plan + Compensation Review[cite:45] |

> 分析判断：Workday 在"技能"上把它做成了跨模块的公共资产（招聘、学习、继任、薪酬共用一套技能本体）；Oracle 的技能更多作为人才档案字段与匹配条件存在。若自建平台要做"技能驱动的人才市场"，Workday 的建模更值得参考。

---

## 7. 薪酬

### 7.1 架构对照

| 维度 | Oracle Payroll | Workday Payroll |
|---|---|---|
| 计算单元 | Payroll Relationship（人员 ↔ 发薪法人 PSU）[cite:11] | Pay Group（人员分组 + 计算规则）[cite:35] |
| 薪酬元素 | Element + Element Entry（周期/一次性）[cite:12] | Pay Component（Earning / Deduction）[cite:37] |
| 计算规则 | Fast Formula（需编译）[cite:13] | Calculation / Eligibility / Accumulation 规则 |
| 运行 | Payroll Run + 预检 + 回算 | Payroll Process + 预览 + 回算 |
| 成本归集 | 成本层级 + 优先级账户，经 SLA 生成日记账[cite:14] | 按 worktag 分配，直接进财务[cite:38] |
| 第三方薪酬 | Payroll Interface 输出 | Cloud Connect / Global Payroll Connect[cite:47] |
| 原生国家 | 60+[cite:15] | AU / CA / FR / IE / UK / US[cite:46] |
| 伙伴覆盖 | 160+（含全球薪酬伙伴）[cite:15] | 60+（含 Strada 代运营）[cite:36][cite:46] |

### 7.2 关键差异

1. **法人绑定方式**：Oracle 的 Payroll Relationship 强制"人—发薪法人"一一对应，跨法人任职天然拆成两条发薪关系[cite:11]；Workday 用 Pay Group 聚合，跨公司任职通过不同 Company 的职位与 Pay Group 处理。
2. **规则表达**：Oracle 的 Fast Formula 是完整表达式语言，适合复杂法定计算，但需要编译与专门技能[cite:13]；Workday 的规则更偏配置化，复杂场景依赖计算字段与流程组合。
3. **成本到财务**：Oracle 经 Subledger Accounting 生成日记账并分发到 Projects[cite:14]；Workday 与财务共用对象模型，成本分配直接落到 worktag[cite:38]。

> 分析判断：如果企业是多法人集团、发薪主体复杂，Oracle 的 Payroll Relationship 语义更"硬"；如果企业追求 HCM 与财务同平台、少对账，Workday 的一体化更顺。

---

## 8. 时间与缺勤

### 8.1 工时

| 维度 | Oracle Time and Labor | Workday Time Tracking |
|---|---|---|
| 录入 | 日历/矩阵时间卡、时间卡字段[cite:16] | Time Block（排班生成 / 手工 / 打卡 / 导入）[cite:39] |
| 计算 | 规则模板 + 实时规则引擎（校验、加班等）[cite:17] | Time Calculation 生成 Calculated Time Block[cite:39] |
| 审批 | 可按规则自动通过或转经理[cite:17] | 审批工作流 + 异常处理 |
| 下游 | Payroll / Project Costing[cite:16] | Workday Payroll 或第三方薪酬[cite:39] |
| 排班 | Oracle Workforce Scheduling（独立模块）[cite:19] | Workday Scheduling（独立 SKU）[cite:42] |

### 8.2 缺勤

| 维度 | Oracle Absence Management | Workday Absence |
|---|---|---|
| 缺勤类型 | Absence Type / Category[cite:18] | Time Off Plan / Leave Type[cite:40] |
| 应计 | Accrual Plan，可用 Fast Formula 处理复杂规则[cite:18] | Accrual、余额、上限、结转[cite:40] |
| 资格 | Qualification Plan + Eligibility Profile[cite:18] | Eligibility 规则 |
| 长假 | 缺勤计划覆盖 | LOA，保留雇佣状态与福利[cite:41] |
| 与排班 | 与 Workforce Scheduling 校验 | 与 Scheduling / Time Tracking 校验 |

> 分析判断：两家都把"时间事实"与"薪酬计算"分离，下游只消费计算后的结果；差别在 Oracle 把规则写进 Fast Formula，Workday 把规则写进计算配置。自建平台应优先保证"原始时间块 / 计算时间块"两层事实，再谈规则表达。

---

## 9. 规则、配置与安全

| 能力 | Oracle | Workday |
|---|---|---|
| 业务规则 | Fast Formula（薪酬/缺勤/时间）+ 事务规则 | Condition Rule、Calculation Field、Eligibility Rule |
| 审批 | 事务审批工作流，可按组织与金额配置 | Business Process Framework，步骤内建审批与路由[cite:34] |
| 安全 | 角色 + 授权 + 按任职的数据权限 | Security Group：user / role / aggregation[cite:33] |
| 页面扩展 | Sandbox + Page Composer + Redwood 的 Visual Builder Studio[cite:25] | Workday Extend 低代码应用[cite:49] |
| 字段扩展 | DFF / EFF / KFF（弹性域）[cite:25] | Custom Object / Custom Field |
| 数据导出 | HCM Extracts（XML/BI）+ REST API[cite:25][cite:26] | EIB / Studio / REST-SOAP / Prism[cite:49] |
| 分析 | OTBI + BI Publisher + Fusion HCM Analytics[cite:27] | Prism Analytics + 预建看板[cite:49] |
| AI | Fusion Agentic Applications for HR、AI Agent Studio[cite:28] | Illuminate、HiredScore、Sana、ASOR[cite:50][cite:51][cite:53][cite:54] |

**AI 侧的事实边界**：

- Oracle 于 2026-04 发布 8 个面向 HR 的 Agentic Applications[cite:28]；
- Workday 的 Illuminate 于 2025-09 扩展到 HR/Finance 专用 Agent，HiredScore 提供人才编排，ASOR 统一登记与治理所有 AI Agent，Sana 承担自助服务对话入口[cite:50][cite:51][cite:53][cite:54]。
- 两家的 Agent GA 范围、语言支持与计费方式均未完整公开，选型时应按场景逐项验证。

---

## 10. 数据、集成与分析

- **Oracle**：数据模型以 Date Effectivity 为核心，HCM Extracts 负责批量出数，REST API 负责实时集成，OTBI 继承 HCM 数据权限做实时分析，Fusion HCM Analytics 提供预建仓库型指标[cite:25][cite:26][cite:27]。
- **Workday**：同一平台内 HCM 与财务共享对象模型，Prism Analytics 可混合外部数据，Extend 让客户在平台内构建扩展应用，集成走 Studio / EIB / Cloud Connect / REST[cite:49]。
- **分析判断**：Oracle 的分析栈分层更明显（事务分析 vs 仓库分析），适合已有数据仓库体系的企业；Workday 的分析与扩展更"平台内闭环"，适合希望减少外部数据搬运的企业。

---

## 11. 十一维对照总表

| 维度 | Oracle Fusion Cloud HCM | Workday HCM | 选型提示 |
|---|---|---|---|
| 人员模型 | 三层：Person–关系–任职[cite:1][cite:2] | 两层：Worker–职位/职务 | 多法人集团优先 Oracle |
| 组织模型 | 法人→业务单元→部门[cite:8] | 监督型组织树[cite:30] | 重汇报治理优先 Workday |
| 编制 | Position 的 FTE/最大人数[cite:9] | Position 或 Job 两种模式[cite:31] | 先定模式再谈报表 |
| 生效日期 | 日期 + 生效序号[cite:6] | 生效日 + 业务流程[cite:32] | 同日多变更看 Oracle |
| 招聘 | Recruiting Cloud + Offer 校验[cite:10][cite:20] | Recruiting + Evergreen[cite:43] | 高频流动岗位看 Workday |
| 入职 | Journeys[cite:21] | Onboarding Plan[cite:44] | 体验差异大于功能差异 |
| 绩效/继任 | 套件内完整[cite:22] | 套件内完整 + 技能本体[cite:48] | 技能驱动看 Workday |
| 薪酬 | Payroll Relationship + Fast Formula[cite:11][cite:13] | Pay Group + Pay Component[cite:35][cite:37] | 复杂法定计算看 Oracle |
| 本地化 | 原生 60+ / 伙伴 160+[cite:15] | 原生 6 国 / 伙伴 60+[cite:36][cite:46] | 中国场景均需 POC |
| 时间缺勤 | OTL + Absence[cite:16][cite:18] | Time Tracking + Absence[cite:39][cite:40] | 均需补排班 SKU |
| 扩展与 AI | Sandbox / Extracts / Agentic Apps[cite:25][cite:28] | Extend / Prism / Illuminate / ASOR[cite:49][cite:50] | 平台化程度 Workday 更整 |

---

## 12. 对自建平台的设计启示

1. **先定人员模型层级**：推荐最小三层——Person（自然人）、Employment（雇佣关系，绑定法人）、Assignment（任职）。三层多出的成本主要在"变更语义"与"授权粒度"，但能原生支持一人多法人、兼岗与全球调动；两层模型适合单法人或简单集团[cite:1][cite:2][cite:3]。

2. **生效日期必须带序号**：只存生效起止日期不够，同一天多次变更需要生效序号排序，否则回溯与审计会失真。Oracle 的 Effective Sequence 是可直接借鉴的最小设计[cite:6]。

3. **组织要分三棵树**：法人树（法律/发薪）、业务单元树（管理核算）、汇报树（谁向谁汇报）。Oracle 把汇报放在任职上，Workday 把汇报做成组织树；自建平台建议"汇报关系独立成边"，避免重组时改人员主数据[cite:8][cite:30]。

4. **编制挂岗位，不挂部门**：FTE、最大人数、招聘状态放在 Position 上，Offer 环节回写校验；部门层只做汇总[cite:9][cite:10]。

5. **变更 = 事件 + 审批**：把 Transfer / Promotion / Terminate 做成事件类型，事件驱动数据变化，审批流独立配置；不要把审批写死在表单里[cite:3][cite:34]。

6. **薪酬与考勤分域，用"可支付工时"交接**：考勤产出计算后的时间块，薪酬只消费结果，不重新解释原始打卡；这条在两家都是事实标准[cite:17][cite:39]。

7. **人才域以技能为轴**：技能本体一旦建立，招聘匹配、学习推荐、继任、薪酬都能复用；否则每个模块各建一套标签，后期无法打通[cite:48]。

8. **平台能力按"规则 / 扩展 / 数据"三件套规划**：规则引擎（公式或条件规则）、字段与页面扩展、批量出数与 API，缺一件都会在实施期变成定制开发[cite:25][cite:26][cite:49]。

---

## 13. 资料缺口与不确定性

1. **定价与许可**：两家均未公开列表价；Workday 的 Scheduling 为独立 SKU，Oracle 的 Workforce Scheduling 打包方式未公开[cite:42][cite:19]。
2. **中国本地化深度**：Oracle 有中国薪酬文档，但社保、个税、劳务派遣合规的实际覆盖需 POC；Workday 中国薪酬主要依赖伙伴[cite:11][cite:36]。
3. **原生国家清单边界**：Oracle 的 60+ 与 Workday 的 6 国为官方口径，具体国家清单与版本差异需以合同为准[cite:15][cite:46]。
4. **Position Management 与 Job Management 的切换成本**：官方说明为二选一，但已有数据迁移与报表影响未公开[cite:31]。
5. **AI Agent 的 GA 范围**：Oracle 8 个 HR Agentic Apps 与 Workday Illuminate Agent 的具体可用国家、语言、计费未完整公开[cite:28][cite:53]。
6. **Fast Formula 与 Workday 计算规则的表达能力对比**：本文基于文档描述，未做同场景实现对比[cite:13]。
7. **实施工作量**：两家均依赖实施伙伴，公开资料无法给出可比的工时模型。
8. **分析师报告原文**：Gartner MQ 为付费报告，本文仅引用厂商新闻稿结论[cite:29][cite:52]。

---

## 14. 参考来源

### Oracle Fusion Cloud HCM

1. Oracle Docs, "Hire an Employee" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/hire-an-employee.html
2. Oracle Docs, "Assignments" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/assignments.html
3. Oracle Docs, "Transfer Actions" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/transfer-actions.html
4. Oracle Docs, "Terminations" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/terminations.html
5. Oracle Docs, "Example of a Worker Promotion with Position Change" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/example-of-a-worker-promotion-with-position-change-in-redwood.html
6. Oracle Docs, "Using Common Features for HCM"（Date Effectivity）— https://docs.oracle.com/en/cloud/saas/human-resources/23d/faucf/using-common-features-for-hcm.pdf
7. Oracle Docs, "Set Up Position Synchronization" — http://docs.oracle.com/en/cloud/saas/human-resources/faucf/set-up-position-synchronization.html
8. Oracle Docs, "Implementing Global Human Resources" — https://docs.oracle.com/en/cloud/saas/human-resources/25a/faigh/implementing-global-human-resources.pdf
9. Oracle Docs, "HR_ALL_POSITIONS_F" — http://docs.oracle.com/en/cloud/saas/human-resources/23a/oedmh/hrallpositionsf-5032.html
10. Oracle Docs, "Configure Job Offers to Respect Positions" — https://docs.oracle.com/en/cloud/saas/talent-management/faimh/configure-job-offers-to-respect-positions.html
11. Oracle Docs, "Administering Payroll for China" — https://docs.oracle.com/en/cloud/saas/human-resources/24b/faach/administering-payroll-for-china.pdf
12. Oracle Docs, "Administering Payroll for the United States" — https://docs.oracle.com/en/cloud/saas/human-resources/24c/faaus/administering-payroll-for-the-united-states.pdf
13. Oracle Docs, "Administering Fast Formulas" — https://docs.oracle.com/en/cloud/saas/human-resources/24b/oapff/administering-fast-formulas.pdf
14. Oracle Docs, "Administering Global Payroll Costing" — https://docs.oracle.com/en/cloud/saas/human-resources/faipc/administering-global-payroll-costing.pdf
15. Oracle, "Payroll" — https://www.oracle.com/human-capital-management/payroll/
16. Oracle Docs, "Implementing Time and Labor" — https://docs.oracle.com/en/cloud/saas/human-resources/24d/faitl/implementing-time-and-labor.pdf
17. Oracle Docs, "Time Validations, Calculations, and Processing with Time and Labor" — https://docs.oracle.com/en/cloud/saas/human-resources/faitp/how-do-i-implement-time-validations-calculations-and-processing-with-time-and-labor.pdf
18. Oracle Docs, "Implementing Absence Management" — https://docs.oracle.com/en/cloud/saas/human-resources/24b/faiam/implementing-absence-management.pdf
19. Oracle, "26B Time and Labor Readiness"（Workforce Scheduling）— http://docs.oracle.com/en/cloud/saas/readiness/hcm/26b/tila-26b/26B-time-labor-wn-t73538.htm
20. Oracle Docs, "Using Recruiting" — https://docs.oracle.com/en/cloud/saas/talent-management/24b/faush/using-recruiting.pdf
21. Oracle Docs, "How Do I Set Up an Onboarding Journey" — https://docs.oracle.com/en/cloud/saas/human-resources/fasoj/how-do-i-set-up-an-onboarding-journey.pdf
22. Oracle, "Oracle Fusion Cloud HCM Solution Overview" — https://www.oracle.com/a/ocom/docs/oracle-hcm-cloud-overview.pdf
23. Oracle Docs, "Using Learning" — https://docs.oracle.com/en/cloud/saas/talent-management/25b/fatul/using-learning.pdf
24. Oracle Docs, "Implementing Compensation" — https://docs.oracle.com/en/cloud/saas/human-resources/25b/faiwc/implementing-compensation.pdf
25. Oracle Docs, "HCM Extracts" — https://docs.oracle.com/en/cloud/saas/human-resources/fahex/hcm-extracts.pdf
26. Oracle Docs, "HCM Integrations" — https://docs.oracle.com/en/cloud/saas/human-resources/24d/faihm/hcm-integrations.pdf
27. Oracle Docs, "Administering Analytics and Reports for HCM" — https://docs.oracle.com/en/cloud/saas/human-resources/24b/fahca/administering-analytics-and-reports-for-hcm.pdf
28. Oracle, "Oracle Introduces Fusion Agentic Applications for HR"（2026-04-09）— https://www.oracle.com/news/announcement/oracle-introduces-fusion-agentic-applications-for-hr-2026-04-09/
29. Oracle, "Oracle Named a Leader in Gartner Magic Quadrant for Cloud HCM Suites for Tenth Year"（2025-09-16）— https://www.oracle.com/nz/news/announcement/oracle-named-leader-in-gartner-magic-quadrant-for-cloud-hcm-suites-for-tenth-year-2025-09-16/

### Workday HCM

30. Workday Docs, "Organizations and Hierarchies" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html
31. Workday Docs, "Staffing Models" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/staffing-models.html
32. Workday Docs, "Prepare for Hire"（Effective Dating）— https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/prepare-for-hire.html
33. Workday Docs, "Configurable Security Framework" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/configurable-security-framework.html
34. Workday Docs, "Business Process Framework" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/business-process-framework.html
35. Workday Docs, "Setup Considerations: Payroll" — https://doc.workday.com/admin-guide/en-us/payroll/payroll-considerations/upf1564581132600.html
36. Workday Docs, "Payroll Global Deployment" — https://doc.workday.com/admin-guide/en-us/payroll/payroll-considerations/dwn1595352231356.html
37. Workday Docs, "Earnings and Deductions" — https://doc.workday.com/workday-education/en-us/course-manuals/payroll-for-administrators/earnings-and-deductions.html
38. Workday Docs, "Allocation of Payroll Costs" — https://doc.workday.com/admin-guide/en-us/payroll/labor-costing/dan1370797201188.html
39. Workday Docs, "Time Tracking Calculations" — https://doc.workday.com/workday-education/en-us/course-manuals/time-tracking-for-administrators/time-tracking-calculations.html
40. Workday Docs, "Time Off Plans and Components" — https://doc.workday.com/workday-education/en-us/course-manuals/absence-for-administrators/time-off-plans-and-components.html
41. Workday Docs, "Leave of Absence" — https://doc.workday.com/workday-education/en-us/course-manuals/absence-for-administrators/leave-of-absence.html
42. Workday Docs, "Set Up Workday Scheduling" — https://doc.workday.com/admin-guide/en-us/human-capital-management/workday-scheduling/scheduling-basics-and-tenant-setup/qpm1621282705940.html
43. Workday Docs, "Evergreen Requisitions" — https://doc.workday.com/workday-education/en-us/course-manuals/recruiting-for-administrators/evergreen-requisitions.html
44. Workday Docs, "Onboarding Business Process Guidelines" — https://doc.workday.com/admin-guide/en-us/manage-workday/business-processes/business-processes-guidelines/onboarding-business-process-guidelines.html
45. Workday Docs, "Merit Plans" — https://doc.workday.com/workday-education/en-us/course-manuals/advanced-compensation-for-administrators/merit-plans.html
46. Workday, "Payroll" — https://www.workday.com/en-gb/products/payroll.html
47. Workday, "Cloud Connect for Third-Party Payroll" — https://www.workday.com/content/dam/web/en-us/documents/datasheets/datasheet-workday-cloud-connect-third-party-payroll.pdf
48. Workday, "Talent Management / Skills Cloud" — https://www.workday.com/en-gb/products/talent-management/overview.html
49. Workday, "Workday Extend" — https://www.workday.com/en-us/products/platform-product-extensions/app-development.html
50. Workday, "Agent System of Record" — https://www.workday.com/en-us/ai-platform/agent-system-of-record.html
51. Workday, "Sana Self-Service Agent" — https://www.workday.com/en-us/ai-agents/sana/self-service.html
52. Workday, "Workday Named a Leader in 2025 Gartner Magic Quadrant for Cloud HCM Suites for 1000+ Employee Enterprises for Tenth Consecutive Year"（2025-09-11）— https://investor.workday.com/news-and-events/press-releases/news-details/2025/Workday-Named-a-Leader-in-2025-Gartner-Magic-Quadrant-for-Cloud-HCM-Suites-for-1000-Employee-Enterprises-for-Tenth-Consecutive-Year-09-11-2025/default.aspx
53. Workday, "Workday Illuminate Expands with New AI Agents for HR, Finance, and Industry"（2025-09-16）— https://newsroom.workday.com/2025-09-16-Workday-Illuminate-TM-Expands-with-New-AI-Agents-for-HR,-Finance,-and-Industry
54. Workday Blog, "Workday Acquisition of HiredScore" — https://blog.workday.com/en-us/workday-acquisition-hiredscore-conversation-athena-karp.html

---

*本文为公开资料研究，不构成选型建议。两家的具体能力、定价、本地化覆盖与 AI 可用范围以实际合同、租户配置与实施评估为准。*