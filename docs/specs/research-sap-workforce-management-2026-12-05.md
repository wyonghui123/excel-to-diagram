# SAP 劳动力管理研究报告

> 研究日期：2026-12-05
> 研究对象：SAP 的劳动力管理（Workforce Management / Labor Management）产品族
> 配套阅读：[Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md)
> 口径说明：SAP 没有单一命名的"Workforce Management"产品，本文按**仓储效率域（EWM Labor Management）**与**人力工时域（SuccessFactors Time Management）**双线展开，并以 SuccessFactors Workforce Scheduling、SAP Fieldglass 作为排班与外部劳动力的补充。

---

## 引言

Oracle 侧的劳动力管理存在"WMS WFM"与"HCM Workforce Management"两条同名产品线；SAP 侧同样分裂，但分裂方式不同：

- **仓储侧**叫 **Labor Management（LM）**，是 SAP EWM（Extended Warehouse Management）的内嵌功能，不叫 WFM；
- **人力侧**由 **SAP SuccessFactors** 承载，拆成 Time Off、Time Sheet、Time Tracking 三个模块，统一在市场口径下称为 "Workforce Management"；
- **排班**在 2025 年下半年才作为独立产品 **SAP SuccessFactors Workforce Scheduling** 出现，聚焦制造/生产；
- **外部劳动力**由 **SAP Fieldglass**（VMS）承担，与 SuccessFactors 并列出现在 SAP 的 Workforce Management 页面中。

因此，"研究 SAP 劳动力管理"不能只查一个产品名。本报告先厘清边界，再分别拆解两条主线的对象模型、流程、规则与集成面，最后给出与 Oracle 的对照和对自建平台的启示。

---

## 1. 结论先行

1. **SAP 的劳动力管理是"两域四产品"结构**：EWM Labor Management（仓储效率）、SuccessFactors Time Off / Time Sheet / Time Tracking（工时与缺勤）、SuccessFactors Workforce Scheduling（制造排班）、SAP Fieldglass（外部劳动力）。四者不在一个套件内，也不共享同一事实模型。[cite:1][cite:2][cite:3][cite:5]

2. **EWM LM 与 Oracle WMS WFM 同层对标**：两者都以"仓库任务 + 标准工时 + 计划/实际工作量"为核心。差异在于，SAP 把标准工时做成了**可编程的 ELS（Engineered Labor Standards）**——工作步骤序列、条件、公式、BRFplus 规则；Oracle 则把 Goals 与指标公式做成相对固定的产品能力。[cite:6][cite:7][cite:9][cite:10]

3. **EWM LM 的"预处理 → 计划工作量 → 执行工作量"三阶段，比 Oracle 的"活动三分类"更适合做计划与执行的对账**。SAP 在仓库任务创建前就能估算工作量，创建时生成计划工时，完成后生成执行记录并解释偏差（资源速度、数量差异、计划外步骤）。这套结构建议自建平台直接借鉴。[cite:6]

4. **间接工时在 SAP 是一等公民**：通过 indirect labor task，员工可在 RF 或桌面自助登记清扫、会议等非任务性工作，支持批量上传，主管可更正。这弥补了"只靠系统事务采集"的盲区，也是 Oracle WMS WFM 的 Non-WMS / Ad hoc Activity 的对应物。[cite:6]

5. **SAP 明确把"直接 + 间接工时"与"实际出勤工时"对比，区分生产性与非生产性时间**；Deloitte 还指出可配置为"仅对电子记录工时计薪"。这是效率域向薪酬域越界的典型做法，自建平台应保持边界，不建议照搬。[cite:6]

6. **SuccessFactors 侧的组合是 Time Off + Time Sheet + Time Tracking**：Time Off 管缺勤与假期账户，Time Sheet 管工时表与审批，Time Tracking 管打卡、考勤、加班与津贴。Employee Central 是前置条件，Time Tracking 是公有云 SaaS，**不属于 S/4HANA 套件**。[cite:2][cite:4][cite:12]

7. **SAP HCM 侧真正的护城河是规则引擎**：国家/行业/公司/工会政策、加班阈值、休息间隔、取整、弹性工时，在录入点即时校验，并配合工时表确认（attestation）与批量审批中心。规则覆盖面比 Oracle 公开资料中的描述更细。[cite:1][cite:2]

8. **Workforce Scheduling 是 2025 年下半年新品，定位制造/生产**：需求驱动排班、技能/资质/可用性匹配、合规校验、实时出勤监控，并与 Digital Manufacturing、Time Tracking、Payroll 串联。它不是通用零售排班产品，成熟度与地区可用性仍需核实。[cite:3][cite:13]

9. **两条线在 SAP 内部并未开箱闭环**：EWM LM 的 performance document 可以送到 HR 模块，但 LM 本身不做薪资；SuccessFactors 也不消费仓库 ELS。跨线集成仍是项目级工作，这一点与 Oracle 的两线关系类似。[cite:6]

10. **对自建平台的可复用骨架是五段式**：活动事实 → 标准工时 → 计划/执行对账 → 合规规则 → 薪酬交接。优先级应是"先把活动与标准做对，再做考勤与规则，最后做排班与薪酬"，而不是反过来。[cite:6][cite:7]

---

## 2. 术语与产品边界

### 2.1 三条历史线索

| 线索 | 代表产品 | 域 | 起点 |
|---|---|---|---|
| 仓储 Labor Management | SAP EWM LM（早期 LES/EWM） | SCM / WMS | 2010 年代，2018 年已有成熟咨询实践 |
| 本地 HCM Time Management | SAP ERP HCM / S/4HANA HCM Time Management | HCM（on-prem） | R/3 时代延续，infotype + RPTIME00 |
| 云端 HCM Time Management | SuccessFactors Employee Central Time Off / Time Sheet / Time Tracking | HCM（SaaS） | 2010 年代后期起，持续迭代 |
| 制造排班 | SuccessFactors Workforce Scheduling | HCM（SaaS） | 2025 年下半年 |

### 2.2 产品对照

| 产品 | 解决的问题 | 是否算薪 | 部署形态 |
|---|---|---|---|
| SAP EWM Labor Management | 仓库工作量预测、资源计划、绩效与效率 | 否（仅估算人工成本） | EWM 内嵌（on-prem / private cloud） |
| SuccessFactors Time Off | 缺勤、假期、时间账户与应计 | 间接（供薪资源数据） | 公有云 SaaS |
| SuccessFactors Time Sheet | 工时表记录、审批、审计 | 间接 | 公有云 SaaS |
| SuccessFactors Time Tracking | 打卡、考勤、加班、津贴、合规校验 | 是（产出可支付工时） | 公有云 SaaS |
| SuccessFactors Workforce Scheduling | 需求驱动排班、技能匹配、合规 | 间接 | 公有云 SaaS（2025 新品） |
| SAP Fieldglass | 外部/合同工采购与管理（VMS） | 间接 | 公有云 SaaS |

### 2.3 本文范围

- **主线一**：SAP EWM Labor Management，覆盖对象模型、三阶段流程、ELS、间接工时、监控与绩效。
- **主线二**：SuccessFactors Time Management（Time Off / Time Sheet / Time Tracking），覆盖对象、规则、审批与薪资衔接。
- **补充**：Workforce Scheduling 与 Fieldglass 只做定位说明，不展开配置细节。
- **不覆盖**：SAP SuccessFactors Workforce Planning（战略性人力规划）、SAP Field Service Management 的派工调度、SAP TM 的运输资源计划。

---

## 3. EWM Labor Management 对象模型

### 3.1 基础对象

| 对象 | 作用 | 备注 |
|---|---|---|
| Warehouse Number | LM 的激活边界 | LM 按仓库号启用，未激活则不产生计划/执行工作量 [cite:7] |
| Activity Area | 作业区域（如轻货区、重货区） | 标准工时按区域差异化 [cite:6] |
| External Process Step | 外部流程步骤（如 PILM = Picking with LM） | 与仓库任务类型挂钩 [cite:7] |
| Warehouse Task / Warehouse Order | 作业任务与作业包 | LM 复用既有 WMS 对象，不另建任务模型 [cite:6] |
| Resource / Processor | 执行人或设备 | 需维护员工/资源数据 [cite:11] |
| Resource Type | 资源类型 | 含速度（speed）参数，会影响实际计划工时 [cite:6] |
| Shift | 班次 | 培训大纲包含班次创建与分配 [cite:11] |
| Queue | 队列 | WMS 既有对象，LM 间接使用 |

### 3.2 标准与事实对象

| 对象 | 作用 |
|---|---|
| ELS（Engineered Labor Standards） | 标准工时定义：工作步骤序列 + 条件 + 公式 |
| Work Step Sequence | 把一次拣选拆成行走、抓取、扫描、放置等步骤 |
| Condition | 决定某区域/某任务用哪套标准（如重量 ≥ 0）[cite:6] |
| Formula | 计算步骤时长或标准工时，支持自定义变量与单位 [cite:7] |
| BRFplus Rule | 以业务规则方式定义 ELS 计算逻辑 [cite:11] |
| Planned Duration | 单个任务/作业包的预计时长 |
| Planned Workload | 计划工作量（任务创建后生成） |
| Executed Workload | 执行工作量（完成后生成，含处理人、起止时间） |
| Performance Document | 绩效文档，可输出到 HR 模块 [cite:6] |
| Measurement Service | 监控指标服务，内置 + 自定义，无需开发 [cite:6] |

### 3.3 活动分类

SAP EWM LM 的活动分类比 Oracle 更简洁：

- **Direct Labor**：由仓库任务驱动的直接作业（收货、上架、拣选、包装、装车等）。
- **Indirect Labor**：不直接对应仓库任务的作业（清扫、会议、培训、盘点辅助等），通过 indirect labor task 登记。
- **Planning / Preprocessing**：尚未形成任务的预测工作量，只用于计划，不进入执行统计。

> 对照：Oracle 是 WMS Activity / Non-WMS Activity / Ad hoc Activity 三分类；SAP 是 direct / indirect / planning 三类，其中 planning 不是活动而是计划态。

### 3.4 对象关系

```
Warehouse Number
 └─ Activity Area
     └─ External Process Step
         └─ ELS (Work Step Sequence + Condition + Formula/BRFplus)
             ├─ Warehouse Task ──► Planned Workload ──► Planned Duration
             │                          │
             │                          ▼
             │                    Executed Workload ──► Performance Document
             │                          ▲
             └─ Indirect Labor Task ────┘
```

---

## 4. EWM Labor Management 核心流程

### 4.1 三阶段主链

SAP EWM LM 在官方与咨询口径下都强调三个阶段 [cite:6]：

1. **Preprocessing（预处理）**
   - 在仓库任务创建之前，基于入库预报、出库订单、循环盘点等估算未来工作量。
   - 结果只用于资源计划，不产生执行记录。
   - 对应"长期计划"与部分"短期计划"。

2. **Planned Workload（计划工作量）**
   - 仓库任务创建时触发，确定源/目标货位，按 activity area + external process step 找到 ELS。
   - 用工作步骤序列、条件、公式计算 planned duration。
   - 支持按区域、按小时/天查看未来工作量，用于分配资源与班次。
   - 可通过模拟事务（`/SCWM/PL`）预先计算某任务/某区域所需处理器数量。[cite:7]

3. **Executed Workload（执行工作量）**
   - 任务完成后生成，记录处理人、开始时间、结束时间、实际数量。
   - 与计划工时对比，得到效率与偏差。
   - 执行时的 planned duration 可能被修正，原因包括：资源类型速度、数量差异、计划外步骤。[cite:6]

### 4.2 标准工时（ELS）的计算方式

Deloitte 的描述最清晰：一次拣选不是"一个动作"，而是多个 work step 的组合；每个步骤在不同库区耗时不同，需要预先定义；再用条件与公式决定某区域、某任务用哪套标准。[cite:6]

具体实现有两条路径：

- **Work Step Sequence**：显式定义步骤顺序与每步时长，适合稳定、可观测的作业。
- **BRFplus**：用业务规则表达计算逻辑，适合条件复杂、需要业务人员维护的场景。[cite:11]

公式编辑器（`/SCWM/LM_FE`）支持自定义变量与单位。MDP Group 给出了三个典型用法 [cite:7]：

| 场景 | 公式示例 | 用途 |
|---|---|---|
| 计划 | `Weight / 2 + 5` | 按重量估算分钟数 |
| ELS | `A_WEIGHT / 2 + 5` | 作为直接 ELS 定义 |
| 处理器数量 | `A_PLDURA / 8` | 计划工时除以 8 小时，得到所需人数 |

条件通过 `/SCWM/LM_CE` 维护，可把公式绑定到特定 activity area + external process step 组合。[cite:7]

### 4.3 间接工时登记

- 员工可在 RF 设备或桌面端自助创建 indirect labor task，选择任务类型并填写工作内容与时长。
- 支持批量上传，例如团队会议统一登记。[cite:6]
- 任务完成后自动生成 executed workload，可与直接工时一起在 Warehouse Monitor 中评估。
- 主管可更正与实际不符的记录。[cite:6]

### 4.4 对账与绩效

- **对账对象**：planned workload vs executed workload。
- **偏差来源**：资源类型速度、数量差异、计划外步骤（Deloitte 明确列出）。[cite:6]
- **绩效输出**：performance document，可按员工/时间段生成，并可送到 HR 模块，避免二次录入。[cite:6]
- **生产性/非生产性**：直接 + 间接工时与出勤工时对比，识别时间损失。[cite:6]
- **计薪联动**：Deloitte 提到可配置为仅对电子记录的工时计薪。这是可选实践，不是产品默认。[cite:6]

### 4.5 监控与指标

SAP EWM 的监控入口是 **Warehouse Monitor**，LM 提供 [cite:6]：

- 预置 measurement service，例如已过账盘点凭证数量；
- 自定义 measurement service，无需开发即可定义 KPI（如某员工某时间段完成的作业包数量）；
- 按库区的活动趋势，观察生产率改进、执行时间波动、计划与实际偏差；
- 员工效率对比：一段时间内的实际时长 vs 基于 ELS 的计划工作量。

> **指标口径说明**：SAP 官方公开页面未像 Oracle 那样给出统一公式。以下为基于其对象关系的**推导口径**，落地前需在项目内确认：
>
> - 效率（Efficiency）= 计划（标准）工时 ÷ 实际工时 × 100%
> - 利用率（Utilization）=（直接工时 + 间接工时）÷ 出勤工时 × 100%
> - 非生产性时间 = 出勤工时 −（直接工时 + 间接工时）
> - 人工成本估算 = 实际工时（分钟）÷ 60 × 小时工资率

### 4.6 班次与考勤

培训大纲显示 EWM LM 的配置范围包含 [cite:11]：

- Processor（员工/资源）维护；
- Shift 创建与分配；
- Time and Attendance 维护，以及与考勤系统（time control systems）的集成；
- 距离与行走时间计算（Distance and Travel Time）。

但公开资料对"LM 是否内置打卡"语焉不详。合理判断是：EWM LM 以 RF 登录与任务执行为主要时间来源，复杂考勤依赖外部考勤系统或 HCM，具体边界需在系统内核实（见第 10 节）。

---

## 5. EWM LM 配置与集成面

### 5.1 配置主线

1. 在仓库号级别激活 Labor Management。[cite:7]
2. 维护 processor / employee 数据，建立资源与资源类型。[cite:11]
3. 定义 activity area、external process step，与仓库任务类型对应。
4. 配置 ELS：work step sequence 或 BRFplus；维护条件与公式。[cite:6][cite:11]
5. 配置班次与考勤集成。[cite:11]
6. 配置 measurement service 与 Warehouse Monitor 布局。[cite:6]
7. 配置 performance document 的输出与 HR 衔接。[cite:6]

### 5.2 关键事务与工具

| 事务/工具 | 用途 | 来源 |
|---|---|---|
| `/SCWM/LM_FE` | 公式编辑器 | [cite:7] |
| `/SCWM/LM_CE` | ELS 条件维护 | [cite:7] |
| `/SCWM/PL` | 计划与模拟，计算计划工时/处理器数 | [cite:7] |
| Warehouse Monitor | 执行工作量、效率、趋势监控 | [cite:6] |
| RF / ITS Mobile | 任务执行与间接工时登记 | [cite:6] |
| BRFplus | 规则化 ELS | [cite:11] |

### 5.3 集成面

- **WMS 内部**：warehouse task、warehouse order、activity area、resource、queue。
- **设备侧**：RF 手持终端；自动化设备不在 LM 范围。
- **HR 侧**：performance document 可输出至 HR 模块。[cite:6]
- **考勤侧**：与 time control systems 集成，具体接口未公开。[cite:11]
- **薪资侧**：LM 不做薪资；仅在管理实践上可用记录工时作为计薪依据。[cite:6]

---

## 6. SuccessFactors 侧对象模型与主线

### 6.1 产品拼图

| 层 | 产品 | 职责 |
|---|---|---|
| 核心人事 | Employee Central | Job Info、工作 schedules、假日日历、time profile |
| 缺勤 | Time Off | 请假、假期账户、应计、审批 |
| 工时表 | Time Sheet | 记录工时、项目/成本分配、审批、审计 |
| 考勤 | Time Tracking | 打卡、出勤、加班、津贴、合规校验 |
| 排班 | Workforce Scheduling | 需求驱动排班、技能匹配、合规 |
| 薪资 | EC Payroll / S/4HANA Payroll / 第三方 | 接收可支付工时 |
| 外部劳动力 | Fieldglass | 合同工/服务商的采购与管理 |

Employee Central 是 Time Tracking 的前置条件；Time Tracking 是公有云 SaaS，官方明确"不属于 S/4HANA 套件"。[cite:2]

### 6.2 Time Off（缺勤与假期账户）

核心对象与配置 [cite:12]：

- **Absence Type**：请假类型（年假、病假、事假等）。
- **Time Account Type**：假期账户类型，决定账户如何创建与结转。
- **Accrual Rule**：应计规则，计算每次过账给账户多少额度。
- **Accrual Frequency Period**：应计频率，支持每周、双周、每月、每月两次、每年、仅一次。[cite:12]
- **Holiday Calendar / Work Schedule / Time Profile**：基础日历与工时画像，挂在 Job Info 上。[cite:4][cite:14]
- **Workflow**：请假申请的审批路径。
- **Time Administrator Workbench**：集中查看时间账户、分析缺勤、编辑员工记录、处理告警。[cite:4]

业务链路：员工发起 → 校验（余额、资格、黑名单日期）→ 审批 → 过账到时间账户 → 供薪资/报表使用。

### 6.3 Time Sheet（工时表）

- 员工按天/周记录工时，可关联项目、成本中心、任务。
- 经理批量审批，异常集中处理。
- 2H 2025 新增 **Time Sheet Change Audit Report**：在工时表界面直接生成审计文档，显示所有变更、变更人与时间。[cite:13]

### 6.4 Time Tracking（考勤与打卡）

官方能力 [cite:2]：

- **记录方式**：桌面、移动端、clock terminal（打卡机）。
- **移动打卡 + 地理围栏（geofencing）**：只有在指定工作地点范围内才能打卡，2H 2025 提供。[cite:13]
- **规则引擎**：国家、行业、公司、工会政策；加班阈值、休息间隔、取整、弹性工时。
- **即时校验**：录入点即校验，不等月底。
- **Attestation**：员工确认工时表，形成可审计记录。
- **审批中心**：批量审批 + 异常提示。
- **分析**：缺勤率、人工成本、人头数，可按地点/业务单元/时间段筛选。
- **薪酬集成**：工时自动流入 SAP 或第三方薪资系统，加班、津贴、班次差异工资计算后进入发薪。
- **Time Assistant**：AI 代理自动填充工时、催办缺失提交、回答政策问题，覆盖 Web、移动端、Microsoft Teams。[cite:2]

处理链可概括为：

```
打卡/工时录入 → 规则校验（即时） → 时间评估（加班/津贴/取整）
→ 员工确认（attestation） → 经理审批 → 薪资/成本入账
```

2H 2025 还增强了缺勤侧：与美国 FMLA 服务商打通、自动扣减假期、期末自动支付剩余余额。[cite:13]

### 6.5 Workforce Scheduling（制造排班）

官方定位 [cite:3]：

- **需求驱动**：从"每个工作中心、每个班次需要多少具备何种技能的工人"出发，生成排班建议。
- **匹配维度**：技能、资质、认证、可用性。
- **合规校验**：内置工作时间规则校验。
- **实时监控**：缺勤、需求突增、换班时快速调整；出勤通过打卡与时间日志可见。
- **员工自助**：移动端管理班次、缺勤、工时；维护技能与认证。
- **计划周期**：周计划/月计划。
- **集成**：Time Tracking、Payroll、SAP Digital Manufacturing（人、机、料协同）。

它面向生产/制造，而不是零售门店的客流驱动排班；后者在 SAP 体系内更多依赖合作伙伴或行业方案。

### 6.6 S/4HANA 本地 HCM Time Management（对照线）

对仍在 on-prem 的客户，SAP 保留传统 Time Management：

- **Infotype**：0007 计划工作时间、0050 时间记录信息、2001 缺勤、2002 出勤、2004 可用性、2007 出勤配额、2011 时间事件（打卡）。[cite:15][cite:16]
- **Time Evaluation**：驱动 `RPTIME00`，标准 schema `TM00`，通过 personnel calculation rules（PCR）计算 overtime、津贴、时间工资类型。[cite:18]
- **输出**：time wage types → 薪资；时间余额 → 报表。
- **正/负时间管理**：负时间管理只记录偏差；正时间管理记录每次打卡（2011）。[cite:15]

这条线是 SuccessFactors Time Tracking 的"前身/并行方案"，两者并存策略需按客户情况设计（见第 10 节）。

### 6.7 规则与状态汇总（HCM 侧）

| 对象 | 关键状态/规则 |
|---|---|
| 请假申请 | 草稿 → 待审批 → 已批准 / 已拒绝 / 已取消 |
| 时间账户 | 创建 → 应计过账 → 扣减 → 结转/支付 |
| 工时表 | 录入 → 校验 → 员工确认 → 经理审批 → 锁定 |
| 考勤记录 | 打卡 → 配对 → 评估（加班/津贴）→ 薪资 |
| 排班 | 需求 → 建议 → 发布 → 换班/调整 → 执行 |

---

## 7. 两条线交接与 Oracle 对照

### 7.1 SAP 内部的交接点

- EWM LM → HR：performance document 可输出，用于绩效沟通与奖励。[cite:6]
- 考勤系统 → EWM LM：LM 配置包含与 time control systems 的集成。[cite:11]
- Workforce Scheduling → Time Tracking → Payroll：官方明确串联。[cite:3]
- Fieldglass → SuccessFactors：外部劳动力与正式员工在"total workforce management"下统一视图。[cite:1]

**没有开箱闭环的部分**：EWM LM 的效率数据不会自动进入 SuccessFactors 的工时/薪资；SuccessFactors 的排班也不会驱动 EWM 的任务分配。跨线仍需项目级集成。

### 7.2 与 Oracle 的横向对照

| 维度 | Oracle WMS WFM | SAP EWM LM | Oracle HCM WFM | SAP SuccessFactors |
|---|---|---|---|---|
| 定位 | 仓储活动效率与人工成本 | 仓储工作量计划与绩效 | 工时、缺勤、排班、薪酬 | 工时、缺勤、考勤、制造排班 |
| 活动分类 | WMS / Non-WMS / Ad hoc | Direct / Indirect / Planning | 时间条目类型 | 工时表条目 / 打卡记录 |
| 标准工时 | Goals（Prod Goal Line Group 等） | ELS（步骤序列 + 条件 + 公式 + BRFplus） | 无统一标准工时 | 无统一标准工时 |
| 计划/执行对账 | WMS Activity Track → Daily Track | Planned Workload → Executed Workload | 计划班次 vs 实际工时 | 排班 vs 打卡/工时表 |
| 打卡 | 内置 Clock In/Out、Break | RF 登录 + 外部考勤系统 | Time & Labor 时间录入 | Time Tracking 打卡 + 地理围栏 |
| 间接工时 | Non-WMS / Ad hoc Activity | Indirect Labor Task（自助 + 批量） | 时间条目类型 | Time Sheet 条目 |
| 排班 | 非核心 | 班次维护（能力边界待核实） | Workforce Scheduling（粒度/优化成熟） | Workforce Scheduling（2025 新品，制造聚焦） |
| 合规规则 | 较少公开 | 较少公开 | 时间录入/计算规则 | 规则引擎（加班/休息/取整/弹性） |
| 薪酬 | 不算薪 | 不算薪（可选计薪实践） | 转薪资/项目成本 | 原生薪资集成 |
| 报表 | 官方公开公式 | Warehouse Monitor + measurement service | 报表/分析 | 分析看板 + 审计报告 |
| 外部劳动力 | 无专属 | 无 | 合同工管理 | Fieldglass（VMS） |

### 7.3 关键差异判断

1. **标准工时的可编程性**：SAP 的 ELS 明显更灵活，适合工艺差异大、需要业务维护的仓库；Oracle 的 Goals 更产品化、口径更公开，落地更快。
2. **时间采集的来源**：Oracle WMS WFM 内置打卡；SAP EWM LM 更依赖 RF 与外部考勤，边界更模糊。
3. **HCM 规则深度**：SAP 的规则引擎与薪资集成更深，尤其在欧洲工会协议、制造业轮班场景；Oracle 的优势在排班优化（Workforce Labor Optimization）与全球化覆盖。
4. **产品成熟度**：SAP Workforce Scheduling 是新品，不宜假设其能力等同于 Oracle WLO 或专业 WFM 厂商（UKG、Kronos、Blue Yonder）。

---

## 8. 关键规则与状态汇总

### 8.1 EWM LM

| 规则/状态 | 说明 |
|---|---|
| LM 激活 | 按 warehouse number 启用；未激活不产生计划/执行工作量 [cite:7] |
| Planned → Executed | 任务完成即生成执行工作量；计划工时可能被修正 [cite:6] |
| 计划工时修正原因 | 资源类型速度、数量差异、计划外步骤 [cite:6] |
| 间接任务可更正 | 主管可修改与实际不符的登记 [cite:6] |
| 绩效文档 | 可按员工/周期生成，输出 HR [cite:6] |
| 计薪联动 | 可选配置，非默认 [cite:6] |

### 8.2 SuccessFactors

| 规则/状态 | 说明 |
|---|---|
| EC 前置 | Time Tracking 必须先实施 Employee Central [cite:2] |
| 应计频率 | 周/双周/月/每月两次/年/仅一次 [cite:12] |
| 即时校验 | 录入点校验政策，不等期末 [cite:2] |
| Attestation | 员工确认工时表，形成审计记录 [cite:2] |
| 地理围栏 | 仅在工作地点范围内可打卡（2H 2025）[cite:13] |
| 审计报告 | Time Sheet 变更全量留痕（2H 2025）[cite:13] |
| 排班合规 | 内置工作时间规则校验 [cite:3] |

---

## 9. 对自建平台的设计启示

### 9.1 五段式参考架构

```
① 活动事实层   task / task_event / measurement（已有）
      ↓
② 标准工时层   ELS：工序步骤 + 条件 + 公式（可解释优先）
      ↓
③ 对账层       planned_workload / executed_workload + 偏差原因码
      ↓
④ 合规规则层   加班阈值 / 休息间隔 / 取整 / 弹性工时 / 缺勤资格
      ↓
⑤ 薪酬交接层   时间评估结果 → earning codes → 薪资
```

### 9.2 活动事实层

- 复用现有 `task`、`task_event`、`measurement`，不另建一套工时事实表。
- 增加 **direct / indirect** 分类：direct 由任务完成事件自动生成；indirect 由员工自助登记（移动端/桌面），支持批量导入与主管更正。
- 每条事实至少记录：人员、活动类型、开始/结束、数量、来源（任务/自助/导入）、可更正标记。

### 9.3 标准工时层

- 先做**可解释的工序标准**：工序步骤、每步基准时长、区域/设备/重量等条件。
- 公式只暴露受控变量与四则运算，不做通用脚本引擎；SAP 的 BRFplus 能力很强，但自建平台早期引入会带来治理成本。
- 每个标准要有版本与生效日期，历史对账必须用当时版本。

### 9.4 计划/执行对账层

- 采用 SAP 的"双记录"结构：任务创建时落 planned_workload，完成时落 executed_workload。
- 偏差必须带**原因码**：资源速度、数量差异、计划外步骤、设备停机、数据错误。没有原因码的对账只会变成吵架工具。
- 预处理（任务创建前）只做计划，不进入绩效统计，避免"计划数被当成实际数"。

### 9.5 时间与考勤层

- 打卡事件独立建模：clock_event（人员、时间、地点、设备、方向）。
- 班次、缺勤、时间账户、应计规则可参考 SuccessFactors 的 Time Off 对象拆分。
- 规则引擎优先覆盖：加班阈值、休息间隔、取整、跨天班次、弹性工时。
- **不建议**用考勤工时倒推仓储效率，也不建议用仓储效率反推薪资。

### 9.6 排班层（P2 以后）

- 需求驱动：先有"每个工作中心/班次需要多少人、什么技能"，再生成班次建议。
- 匹配维度：技能、资质、认证、可用性、合规。
- 员工自助：换班、认领、请假联动。
- 制造场景可与设备/工单/产线节拍联动；零售场景则需客流预测，属于另一套模型。

### 9.7 薪酬交接层

- 明确边界：效率数据（标准工时、偏差）**不进入薪资**；只有时间评估结果（正常工时、加班、津贴、缺勤扣减）进入薪资。
- 输出契约：时间评估结果 → earning code + 金额/小时数 + 成本中心。
- 保留审计链：原始打卡 → 评估结果 → 薪资条目，三段可追溯。

### 9.8 分阶段建议

| 阶段 | 范围 | 验收标准 |
|---|---|---|
| P0 | direct/indirect 活动分类 + 工序标准 + 计划/执行双记录 | 任一任务可算出标准工时与实际工时，偏差有原因码 |
| P1 | 打卡、班次、缺勤、时间账户、即时校验 | 可产出可支付工时，规则校验可配置 |
| P2 | 需求驱动排班、技能/资质匹配、合规校验 | 排班建议可解释，换班可追溯 |
| P3 | 薪酬交接、审计报告、AI 助手 | 薪资条目可回溯到打卡与评估 |

### 9.9 反模式

- 用 ELS 公式直接算薪：标准工时是效率口径，不是法律工时。
- 只采系统事务、不采间接工时：利用率会虚高，员工会抵触。
- 计划/执行不分：把预处理估算混入绩效，导致标准失真。
- 无版本的标准工时：历史数据无法复算，审计过不了。
- 把排班当排产：两者约束不同，混用会导致合规与交付双输。

---

## 10. 资料缺口与不确定性

1. **SAP Help 正文未能直接抓取**：`help.sap.com` 为 JS 渲染，WebFetch 返回空内容；EWM LM 与 SuccessFactors 的字段名、状态机细节主要来自咨询白皮书、培训大纲与二手资料，落地前需在系统内核实。[cite:9][cite:10]
2. **EWM LM 与外部考勤系统的标准接口未公开**：培训大纲只提到"与 time control systems 集成"，未说明是 IDoc、RFC、API 还是文件。[cite:11]
3. **EWM LM 是否内置打卡不明确**：公开资料强调 RF 执行与外部考勤，未确认是否有原生 clock in/out。
4. **EWM LM 班次/排班能力边界不清**：培训大纲含 shift 配置，但官方产品页几乎不提排班。
5. **SuccessFactors Time Tracking 的定价与许可**：官方只说明最小订购量为 1 用户、按定价页执行，未给出具体价格。[cite:2]
6. **Workforce Scheduling 的 GA 范围与地区可用性**：2025 年下半年发布，公开资料以产品页与发布解读为主，缺少完整实施文档。[cite:3][cite:13]
7. **S/4HANA on-prem Time Management 与 SuccessFactors 的并存策略**：本文只做对象对照，未覆盖迁移路径与混合部署。
8. **二手来源的版本风险**：Deloitte 白皮书为 2018 年，EWM LM 后续版本可能有变化；培训大纲与博客可能滞后于最新 release。
9. **SAP 未公开统一的 LM 指标公式**：本报告第 4.5 节的公式为推导口径，不是官方定义。

---

## 11. 参考来源

1. SAP, "Workforce Management Software", https://www.sap.com/products/hcm/workforce-management.html
2. SAP, "SAP SuccessFactors Time Tracking", https://www.sap.com/products/hcm/employee-time-tracking-software.html
3. SAP, "SAP SuccessFactors Workforce Scheduling", https://www.sap.com/products/hcm/workforce-scheduling.html
4. SAP, "SAP SuccessFactors Employee Central – Features", https://www.sap.com/products/hcm/employee-central-hris/features.html
5. SAP, "SAP Extended Warehouse Management (EWM)", https://www.sap.com/products/scm/extended-warehouse-management.html
6. Deloitte, "Efficiently balance workload variability in your warehouse with Labour Management in SAP EWM", 2018, https://www.deloitte.com/content/dam/assets-zone2/be/en/docs/industries/tmt/2023/4139-labour-management-A4-brochure-2018-digital.pdf
7. MDP Group, "Formula Editor in SAP EWM", 2024-07, https://mdpgroup.com/en/blog/formula-editor-in-sap-ewm/
8. N2i Minds, "Labor Management Basics in SAP EWM", 2026-10, https://www.n2iminds.com/knowledge/sap-ewm/labor-management-basics/
9. SAP Help, "Labor Management", https://help.sap.com/docs/SAP_SUPPLY_CHAIN_MANAGEMENT/57574d15fa1d414792d74047b66c3e41/a4cacb53ad377114e10000000a174cb4.html
10. SAP Help, "Engineered Labor Standards", https://help.sap.com/docs/SAP_EXTENDED_WAREHOUSE_MANAGEMENT/3d97bec9bf1649099384bb8167df3cf2/d65b310b4e5e4cee9d3433e5e0c6ba3c.html
11. IT Solutionss, "Curso SAP EWM Labor Management", https://www.itsolutionss.com.br/cursos/curso-sap-ewm-labor-management-in-sap-extended-warehouse-management/
12. SAPinsider, "Using SuccessFactors Employee Central Time Off Functionality", https://sapinsider.org/using-successfactors-employee-central-time-off-functionality/
13. The World Management, "Time Management: Geofencing & Scheduling in SAP SuccessFactors | 2H 2025 Release Highlights", 2025-11, https://twm.com.sg/time-management-geofencing-scheduling-in-sap-successfactors-2h-2025-release-highlights/
14. SAP, "Time Management with Employee Central"（线上研讨会页）, https://events.sap.com/soldemoseries-202508-tme/en_us/home.html
15. Guruji Tech, "SAP Time Management Infotypes（含 IT2011 Time Events）", http://www.guttitech.com/phpfusion/articles.php?article_id=1102
16. SAP PRESS, "Time Management with SAP ERP HCM – Table of Contents", https://www.sap-press.com/time-management-with-sap-erp-hcm_3991/toc/2022
17. SuccessLabs Academy, "Curriculum Design – SAP SuccessFactors Time Tracking", https://www.successlabsacademy.com/courses/sa03-curriculum-design-sap-successfactors-time-tracking/
18. Ascendient Learning, "SAP – Time Evaluation with Clock Times（RPTIME00 / TM00）", https://www.ascendientlearning.com/it-training/sap/resource-planning-erp/human-capital/hcm-time-evaluation-w-clock-times-54912-detail.html