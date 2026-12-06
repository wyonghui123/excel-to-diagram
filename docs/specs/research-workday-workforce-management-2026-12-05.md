# Workday 劳动力管理（Workforce Management）研究报告

> 研究日期：2026-12-05
> 研究对象：Workday 的 Workforce Management 产品族（Time Tracking、Absence Management、Workforce Scheduling、Labor Optimization）
> 配套阅读：[Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md)、[SAP 劳动力管理研究报告](research-sap-workforce-management-2026-12-05.md)
> 口径说明：本文区分三类信息——**官方文档事实**（doc.workday.com）、**官方产品/新闻表述**（workday.com、investor.workday.com）、**分析判断**（作者基于三方对照得出）。Workday 定价、算法细节与部分区域合规定制未公开，统一在第 9 节列为资料缺口。

---

## 引言

Oracle 与 SAP 的劳动力管理都是"两域分裂"：仓储效率域（WMS WFM / EWM LM）与人力工时域（HCM WFM / SuccessFactors）各自独立，跨线集成靠项目级工作。

Workday 是三家之中**唯一把 Workforce Management 作为统一命名的产品线**的厂商：Time Tracking、Absence Management、Workforce Scheduling、Labor Optimization 四个产品，全部构建在同一个 HCM 数据模型与同一个 AI 平台上[cite:1][cite:10]。这带来两个直接后果：

- **优势**：时间、缺勤、排班、薪酬、人事共用一套 Worker / 组织 / 地点主数据，不需要跨系统对账；实时人工成本可以在不等待薪资接口的情况下看到[cite:5][cite:1]。
- **边界**：它的"劳动力"指**前线小时工与全球受薪员工的出勤、排班与工时合规**，不包含仓储作业标准工时（Labor Standards / ELS）、制造工序标准时间、外部合同工采购（VMS）。这三块恰好是 Oracle WMS WFM、SAP EWM LM、SAP Fieldglass 的地盘。

因此，本报告的重点不是"Workday 有没有 WFM"，而是：**当一个平台要做"人 × 时间 × 排班 × 合规 × 薪酬"的一体化时，Workday 的对象与规则是怎么切的，哪些可以借鉴，哪些不能照搬。**

---

## 1. 结论先行

1. **Workday WFM 是"四产品 + 两 Agent"的统一产品线**：Time Tracking、Absence Management、Workforce Scheduling、Labor Optimization，加上 Workforce Management Agent 与 Sana Concierge，全部落在 Workday HCM 之内[cite:1][cite:15][cite:16]。

2. **市场地位已进入第一梯队**：Workday 在 **2026 年 9 月 14 日发布的首届 Gartner Magic Quadrant for Workforce Management Technology** 中被评为 Leader[cite:10][cite:11][cite:12]；同时是 IDC MarketScape 2025「AI-Enabled WFM & Compliance」Leader，以及 Sapient Insights 2025–2026 企业级时间考勤/缺勤管理供应商满意度第一[cite:2][cite:3]。

3. **三家套件的分工不同**：Workday 解决"前线排班 + 工时合规 + 缺勤 + 薪酬衔接"；Oracle WMS WFM / SAP EWM LM 解决"仓内作业效率 + 标准工时"；Oracle HCM / SuccessFactors 解决"HR 侧工时与假期"。**Workday 不提供仓储 ELS，也不做作业标准工时测量**，这是明确的边界而非缺陷[cite:1][cite:6]。

4. **时间域的核心抽象是"上报时间块 → 计算时间块"**：Worker 上报 time block，Workday 按时间计算组生成 calculated time block（加班、津贴、班次差异、保证工时、覆盖费率等），Workday Payroll 或第三方薪资导入计算后的时间块；计算时间也可导出给 Scheduling 或外部系统[cite:6]。

5. **时间计算是一套"可版本化 + 有优先级"的规则引擎**：支持生效日期、动态日期范围、每日资格重算、多个生效日期快照、计算优先级顺序、临时中间结果、跨午夜/跨周切分、把 time-in-lieu 计入缺勤应计[cite:6]。这比 Oracle 公开资料中的固定公式更接近"规则平台"。

6. **考勤合规的颗粒度做到"分钟 + 罚金"**：取整采用 breakpoint 规则（上报时间 ≤ 断点向下取整，> 断点向上取整），时长与计算量保留 6 位小数[cite:13][cite:14]；支持用餐/休息规则与校验、错过的用餐/休息或临时改班产生的**工资罚金**、时间累加器、时间证明（attestation）、录入限制与校验[cite:6]。

7. **缺勤域是"计划 → 周期 → 应计 → 结转 → 资格"的账户体系**：Time Off Plan 跟踪余额，配合 period schedule、accrual、carryover 到期、资格规则；Leave Type 定义休假族、单位、是否按职位跟踪余额；LOA 支持级联休假、间歇性休假计入长假、假期之间不重叠[cite:8]。

8. **排班域是"需求预测 → 自动生成 → 合规校验 → 发布 → 开放班次/换班 → 实际对账"的闭环**：AI 需求预测可接入销售历史、客流、天气、本地事件等外部数据；支持 15 分钟粒度、集中批量生成/发布、开放班次板、换班/顶班、排班评分与实时经理看板[cite:2][cite:5][cite:7]。

9. **集成面以"原生 + 开放"为特征**：原生打通 HCM、Payroll、Absence、Time、Scheduling、Project/PSA 成本；同时支持第三方薪资、第三方排班导入、第三方日历、Microsoft Teams 内嵌操作、移动/网页/Kiosk 打卡与地理围栏[cite:3][cite:6][cite:5]。

10. **对自建平台最值得借鉴的四件事**：① 把"计算后时间块"做成独立事实层；② 规则对象全部带生效日期与优先级；③ 需求—排班—实际三层对账；④ 排班合规与工时合规分域治理。**不建议**把仓储标准工时塞进这套模型，那应归属作业执行/效率域。

---

## 2. 产品边界与拼图

### 2.1 四个产品

| 产品 | 解决的问题 | 关键能力 | 主要用户 |
|---|---|---|---|
| **Time Tracking** | 谁在什么时间工作、工时是否合规、该付多少 | 多端打卡、批量审批、异常检测、时间计算、累加器、审计、薪酬集成[cite:3][cite:6] | 一线员工、主管、薪酬专员 |
| **Absence Management** | 谁休了什么假、余额是否足够、资格是否满足 | 缺勤日历、应计、结转、资格校验、LOA、买卖假、报表[cite:4][cite:8] | 员工、HR、主管 |
| **Workforce Scheduling** | 每个班次需要谁、谁可以上、是否合规 | 需求预测、自动排班、开放班次、换班、移动偏好、实时看板[cite:2][cite:7] | 排班经理、运营负责人、一线员工 |
| **Labor Optimization** | 需求与排班的差距在哪、如何最优 | 按时间和资质定义劳动力需求、自动生成排班、需求 vs 排班差异分析[cite:9] | 运营负责人、劳动力规划 |

四个产品不是四个独立系统：Scheduling 消费 Time Tracking 的可用性与缺勤数据，Absence 消费排班日历做校验，Labor Optimization 消费需求预测与排班结果，Payroll 消费 Time Tracking 的计算时间块[cite:2][cite:6][cite:8]。

### 2.2 平台拼图

```text
Workday HCM（Worker / Position / Job / Location / Cost Center / Worktag）
   │
   ├─ Time Tracking ──→ Calculated Time Block ──→ Workday Payroll
   │        │                        └──────────→ 第三方薪资 / 外部系统
   │        ├─ Time Accumulator / Attestation / Validation
   │        └─ Project Time Entry（项目/PSA 成本）
   │
   ├─ Absence Management ──→ Time Off Plan / Accrual / Carryover / LOA
   │        └─ 与 Work Schedule Calendar、Scheduling Shift 校验
   │
   ├─ Workforce Scheduling ──→ Shift / Schedule / Open Shift / Swap
   │        ├─ 需求预测（销售、客流、天气、本地事件）
   │        └─ 合规校验（用餐休息、fair workweek、predictive scheduling）
   │
   ├─ Labor Optimization ──→ Labor Demand（按时间 + 资质）
   │
   └─ AI：Workforce Management Agent / Sana Concierge
```

### 2.3 明确不覆盖的边界

| 能力 | Workday 是否覆盖 | 归属产品 |
|---|---|---|
| 仓储作业标准工时（按 SKU/活动定义目标时间） | 否 | Oracle WMS WFM、SAP EWM LM |
| 制造工序标准时间与线平衡 | 否 | SAP Digital Manufacturing / 专业 MES |
| 外部合同工采购与结算（VMS） | 是，但为独立产品 Workday VNDLY（由收购 VNDLY 获得，不在本 WFM 四产品线内） | Workday VNDLY、SAP Fieldglass、Beeline 等 |
| 战略性人力规划（3–5 年） | 另有 Workday Workforce Planning，不属于本产品线 | Workday Adaptive Planning |
| 薪资计算引擎本身 | 是（Workday Payroll），但多数客户仍用第三方薪资 | Workday Payroll |
| 劳动力需求预测的算法细节 | 未公开 | — |

> 这张表的意义：如果自建平台的目标是"仓内效率 + 工时合规"双覆盖，那么 Workday 只能作为**工时/排班/缺勤**的参考，不能作为**标准工时**的参考；后者应回看 Oracle WMS WFM 的 Goals 与 SAP EWM LM 的 ELS。

---

## 3. 对象模型

### 3.1 时间域对象

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Time Block** | 一段被上报的工作时间（起止、时间类型、地点、项目/成本维度） | 可由排班生成、手工录入、设备打卡或接口导入[cite:6] |
| **Calculated Time Block** | 规则计算后生成的派生时间块（加班、津贴、班次差异、保证工时等） | 可被 Workday Payroll / 第三方薪资消费，也可导出给 Scheduling 或外部系统[cite:6] |
| **Time Calculation Group** | 一组时间计算规则的容器，按 Worker 资格生效 | 支持生效日期与多个生效日期快照[cite:6] |
| **Time Calculation** | 单条计算规则（条件 + 结果 + 优先级） | 支持动态日期范围、每日资格评估、临时结果、跨午夜/跨周[cite:6] |
| **Time Accumulator** | 按期间累计工时/加班/特殊工时，用于阈值判断与合规 | 与阈值规则配合，判断何时转为加班[cite:6] |
| **Time Entry Template** | 时间录入模板（默认数量、成本维度、生效日期） | 支持从排班生成、从上周自动填充[cite:6] |
| **Time Entry Validation / Restriction** | 录入校验与限制（提示、警告、阻止提交） | 支持分组校验与批量审批时定位问题[cite:6] |
| **Attendance / Point** | 出勤事件与出勤积分（迟到、早退、缺勤累计） | 可定义、跟踪并分配 points[cite:6] |
| **Period Schedule** | 期间日历（薪资周期、缺勤周期、计算周期） | 同时服务于时间计算与缺勤应计[cite:6][cite:8] |
| **Work Schedule Calendar** | 工作日程日历（常规/弹性工时、日/周起点） | 可批量分配、按规则自动分配、支持第三方排班导入[cite:6] |

**设计要点**：Workday 没有把"加班结果"直接写回原始 time block，而是生成新的 calculated time block。原始事实与派生事实分离，审计与重算都更干净[cite:6]。

### 3.2 缺勤域对象

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Time Off Plan** | 假期计划（年假、病假、PTO 等），跟踪余额 | 一个员工可同时属于多个 plan；支持按职位跟踪余额[cite:8] |
| **Period Schedule** | 应计/余额的计算周期 | 与 Plan Balance Period 配合确定余额区间[cite:8] |
| **Accrual** | 应计规则（按工时、按周期、按比例） | 支持工作变动/集体协议导致的差异应计与批量按比例分摊[cite:8] |
| **Carryover Limit** | 结转上限与到期规则 | 可定义结转余额何时过期，报表可看"面临作废的余额"[cite:8] |
| **Eligibility Rule** | 资格规则（按员工属性、组织、职位等） | 应计、time off、LOA 均可做资格评估[cite:8] |
| **Time Off Request** | 一次请假申请（可跨多个 plan、可跨午夜） | 支持开始/结束时间、理由、按职位录入[cite:8] |
| **Leave Type** | 休假类型（FMLA、jury duty 等） | 定义休假族、单位、资格/校验、是否跟踪余额、是否 position-based[cite:8] |
| **Leave of Absence (LOA)** | 长假实例（可级联多个 leave type） | 级联休假不重叠；每次申请至少 1 天；支持间歇性休假计入长假[cite:8] |
| **Related / Linked Absence** | 相似缺勤类型的分组与迁移 | 支持从一种 LOA/time off 迁移到另一种[cite:8] |

### 3.3 排班域对象

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Shift** | 一个班次（时间、地点、所需资质、员工） | 可由需求生成、模板生成或手工创建[cite:7] |
| **Schedule** | 一段时间内的班次集合 | 支持批量生成、批量发布、发布通知[cite:7] |
| **Shift Pattern** | 轮班模式（可多周轮转） | 支持个人轮班模式的自动更新[cite:7] |
| **Labor Demand** | 按时间与资质定义的劳动力需求 | 可与排班结果做逐日差异分析[cite:9] |
| **Open Shift** | 开放给合格员工认领的班次 | 开放班次板只展示员工有资格的班次[cite:5] |
| **Shift Preference** | 员工的时间/地点偏好、可顶班/换班意愿 | 移动端设置，自动排班时纳入[cite:2][cite:5] |
| **Schedule Score** | 排班质量的量化评分 | 衡量是否在覆盖需求的同时控制人工成本[cite:5] |

### 3.4 主体与组织对象

`Worker`（员工/合同工）、`Position`（岗位）、`Job`（职务）、`Location`（地点，支持地理围栏）、`Cost Center`、`Worktag`（成本/项目维度）、`Organization`（组织层级）。这些对象同时被 HCM、Payroll、Time、Absence、Scheduling 引用，是一体化的地基[cite:1][cite:6]。

### 3.5 对象关系要点

- **Worker 是唯一主体**：时间、缺勤、排班、薪酬、项目成本都挂在同一个 Worker 上，不存在"考勤系统的人"与"HR 系统的人"两套 ID[cite:1]。
- **Time Off Plan 与 Leave Type 是两层**：plan 管余额（账户），leave type 管法律/政策类型（事件）。一次 LOA 可以级联多个 leave type，但余额仍落在 plan 上[cite:8]。
- **Calculated Time Block 是时间域与薪酬域的唯一交接物**：下游只认计算后的时间块，不重新解释原始打卡[cite:6]。
- **Labor Demand 与 Shift 是"需求—供给"两方**：Labor Optimization 负责需求侧，Scheduling 负责供给侧，二者按时间与资质对齐[cite:7][cite:9]。

---

## 4. 核心流程

### 4.1 时间：打卡 → 校验 → 计算 → 审批 → 薪资

```text
排班生成 / 手工录入 / 设备打卡 / 接口导入
        ↓
Time Block（原始上报事实）
        ↓  时间录入校验、限制、地理围栏、防早到
Time Calculation Group（按资格匹配，生效日期 + 优先级）
        ↓  加班阈值、津贴、班次差异、保证工时、用餐休息罚金
Calculated Time Block（派生事实）
        ↓  批量审批 / 异常处理 / 时间证明
Workday Payroll 或第三方薪资（含成本覆盖、worktag、费率）
```

关键机制：

- **生成方式**：可从排班生成时间、从上周自动填充、桌面/平板/移动端记录起止、Kiosk 打卡；可阻止班次开始前的过早打卡，可在员工离开地点地理围栏时禁止用移动端记时[cite:6]。
- **审批**：支持单人/批量审批、批量录入、项目与非项目时间批量审批、审批时查看排班、自然语言交互审批[cite:6]。
- **异常处理**：AI 时间异常检测在薪资周期结束前提示差异；验证告警可在同一页面处理[cite:3]。
- **边界处理**：为已批准休假的员工生成时间块时自动排除；跨午夜与跨周切分由计算规则处理[cite:6]。

### 4.2 缺勤：申请 → 资格/余额校验 → 审批 → 扣减/应计

```text
员工发起 Time Off / LOA（可跨午夜、跨多个 plan、按职位）
        ↓
资格校验（Eligibility）+ 余额校验 + 排班/假日日历校验 + 阈值规则
        ↓
审批（可配置业务过程、动态生成可编辑文档）
        ↓
余额扣减 / 应计计提 / 结转更新
        ↓
报表（余额、负债、按比例、作废风险）+ 薪资衔接
```

关键机制：

- **自动调整**：工作变动或集体协议导致应计差异时，可批量按比例分摊；换班/换岗导致已批准假期失效时自动移除；离职时把选定 plan 余额清零[cite:8]。
- **员工自主**：支持买假（buy time off）与卖回部分应计（sell back）[cite:8]。
- **长假管理**：LOA 支持长时间缺勤、级联休假、从一种假迁移到另一种；间歇性 time off 可计入 LOA[cite:8]。
- **合规库**：提供全球法定信息与样例配置库，降低各国假期政策落地成本[cite:8]。

### 4.3 排班：预测 → 生成 → 校验 → 发布 → 换班 → 对账

```text
需求预测（销售历史、客流、天气、本地事件）
        ↓
Labor Demand（按时间 + 资质）
        ↓
Smart Schedule Generation（纳入可用性、偏好、技能、预算）
        ↓
合规校验（用餐休息、fair workweek、predictive scheduling、加班）
        ↓
排班评分（Schedule Score）→ 经理调整 → 发布（通知员工）
        ↓
执行期：开放班次板、换班、顶班、实时看板
        ↓
对账：计划 vs 实际工时、需求 vs 排班差异
```

关键机制：

- **集中排班**：可按组织批量生成劳动力需求、批量生成排班、批量发布[cite:7]。
- **动态排班**：静态班次与已有 time off / LOA 冲突时，按配置决定处理方式[cite:7]。
- **员工侧**：移动端设置偏好、认领开放班次、把班次让给他人、与合格同事换班；开放班次板只显示有资格的班次[cite:5][cite:7]。
- **经理侧**：实时看板查看总劳动力、处理当日时间异常、临时调整排班而无需重建整周[cite:2]。
- **量化**：Schedule Score 衡量排班在"覆盖需求"与"控制成本"之间的表现[cite:5]。

### 4.4 Agent 流程

- **Workforce Management Agent**：自动处理排班变更、时间跟踪、换班与基于需求的用工；按配置的规则应用公司政策、知识与组织数据，并路由审批。早期客户数据显示：排班变更管理时间最多减少 90%，流程自动化平均提升 65%，手工时间录入错误减少 75%[cite:10][cite:15]。
- **Sana Concierge**：对话式入口，承担政策问答与任务执行，降低一线员工使用门槛[cite:16]。

---

## 5. 规则与状态

### 5.1 取整与精度

Workday 的取整不是"四舍五入到最近刻度"，而是**断点（breakpoint）规则**：

- 每个 In/Out 时间取整到最近的取整标记；
- 上报时间 **≤ 断点** → 向下取整；**> 断点** → 向上取整[cite:13][cite:14]；
- 时间块时长与计算数量保留 **6 位小数**[cite:13]；
- 可选粒度包括不取整、3 分钟标记（1 分钟断点）、5 分钟标记（2 分钟断点）、6 分钟标记等[cite:14]。

> 这条规则对自建平台的启示：取整必须是**规则参数**（标记 + 断点），不能写成全局常量；否则跨地区、跨工会合同无法落地。

### 5.2 加班、津贴与工资政策

Time Tracking 的计算能力覆盖[cite:6]：

- 加班、假日工资、班次差异、保证工时，以及特定覆盖费率；
- 按阈值规则或"在排班之外记录时间"打加班标记；
- 在定义的参考期内跟踪工时/加班是否超阈值；
- 最低日工时/周工时、最低休息时间、法定假日工时；
- 控制"工作日/工作周从几点开始"；
- 支持计算的优先级顺序、临时中间结果、跨午夜与跨周切分；
- 把 time-in-lieu 计入缺勤应计。

### 5.3 用餐、休息与罚金

- 可配置用餐与休息规则、用餐与休息校验[cite:6]；
- 因错过用餐/休息，或未提前通知就改班，可向员工支付**工资罚金（pay penalties）**[cite:6]；
- 排班侧同步校验用餐/休息法与 fair workweek、predictive scheduling[cite:2]。

### 5.4 时间累加器与证明

- **Time Accumulator**：按期间累计，用于阈值与合规判断[cite:6]；
- **Time Attestation**：要求员工/经理确认工时真实性，形成可审计证据[cite:6]；
- **Auditing**：持续记录谁在何时改了哪条时间记录[cite:3][cite:6]；
- **Attendance / Point**：出勤事件可分配积分，用于缺勤管理政策[cite:6]。

### 5.5 排班合规

| 规则族 | 内容 | 落地方式 |
|---|---|---|
| 用餐/休息法 | 必须的用餐与休息时长、间隔 | 排班与打卡双向校验[cite:2][cite:6] |
| Fair workweek | 提前通知、班次间隔、额外班次补偿 | 排班生成时校验，违规提示[cite:2] |
| Predictive scheduling | 临时改班的通知期与补偿 | 改班时校验并计算罚金[cite:2][cite:6] |
| 加班 | 日/周阈值、排班外时间 | 时间计算与排班双向标记[cite:6] |

### 5.6 缺勤规则

- **应计与结转**：按周期/工时计提，结转有上限与到期日，报表可看"面临作废的余额"[cite:8]；
- **资格**：按员工属性、组织、职位评估应计、time off、LOA 资格[cite:8]；
- **按比例**：LOA 支持休假比例录入与按比例分摊[cite:8]；
- **长假约束**：级联休假不重叠，每次申请至少 1 天[cite:8]；
- **余额可见性**：可对特定用户隐藏 plan 余额[cite:8]；
- **终止处理**：离职业务过程可把选定 plan 余额清零[cite:8]。

### 5.7 状态机（建议抽象）

| 对象 | 状态序列 |
|---|---|
| Time Block | 草稿/上报 → 待校验 → 待审批 → 已批准 → 已计算 → 已送薪 |
| Time Off Request | 草稿 → 待审批 → 已批准 → 已扣减（可取消/更正） |
| Leave of Absence | 申请 → 资格校验 → 批准 → 进行中 → 返回/结束（可级联迁移） |
| Shift | 需求 → 草稿 → 已排 → 已发布 → 已认领/已换班 → 已完成/缺勤 |
| Schedule | 草稿 → 已生成 → 已校验 → 已发布 → 执行中 → 已对账 |

> 说明：上表是**基于官方能力描述的分析抽象**，不是 Workday 对外公布的枚举值；Workday 实际状态命名以租户配置与业务流程为准。

---

## 6. 集成面

| 集成方向 | 能力 | 说明 |
|---|---|---|
| **Workday Payroll** | 计算时间块直接送薪；成本覆盖、worktag、覆盖费率、按小时/天/单位计量；美国州/地方税需要上报地点 | 原生闭环[cite:6] |
| **第三方薪资** | 通过薪资接口发送/接收数据；支持第三方薪资厂商 | 常见于全球化企业[cite:6] |
| **项目 / PSA** | 按项目或项目计划任务录时；项目经理审批；计费/非计费标记；标准或全负荷项目成本 | 把工时变成项目成本[cite:6] |
| **HCM** | Worker、组织、地点、成本中心、岗位共用 | 一体化的前提[cite:1] |
| **Scheduling ↔ Time** | 排班生成时间、计划与实际对比、审批时查看排班 | 双向[cite:6][cite:7] |
| **Absence ↔ Scheduling** | 请假校验排班/假日日历；排班冲突按配置处理 | 双向[cite:7][cite:8] |
| **第三方排班** | 通过集成把外部排班导入 Workday | 迁移期常用[cite:6] |
| **第三方日历** | 缺勤日历集成 | 员工体验[cite:8] |
| **Microsoft Teams** | 在 Teams 内请假、打卡等快捷操作 | 把 WFM 嵌入工作流[cite:5] |
| **设备与打卡** | 移动、桌面、平板、Kiosk；地理围栏提醒与限制 | 覆盖无办公桌人群[cite:3][cite:6] |
| **外部数据（预测）** | 销售历史、客流、天气、本地事件 | 驱动需求预测[cite:5] |
| **批量接口** | 高容量 time off / LOA 上传与更正；时间与排班导入导出 | 大型组织必需[cite:6][cite:8] |

---

## 7. 与 Oracle / SAP 的对照

### 7.1 五条产品线横向对照

| 维度 | Workday WFM | Oracle WMS WFM | Oracle HCM WFM | SAP EWM LM | SAP SuccessFactors Time |
|---|---|---|---|---|---|
| 定位 | 前线排班 + 工时合规 + 缺勤 + 薪酬衔接 | 仓内活动效率与人工成本 | HR 侧工时、排班、缺勤、安全 | 仓内工作量预测与绩效 | 工时表、缺勤、考勤 |
| 标准工时 | 不提供 | Goals（按活动/SKU/月份） | 不提供 | ELS（工序 + 条件 + 公式 + BRFplus） | 不提供 |
| 活动分类 | 无（以 time block / shift 为中心） | WMS / Non-WMS / Ad hoc | 工作/休假/缺勤 | Direct / Indirect / Planning | 工作/休假/缺勤 |
| 时间粒度 | 分钟级打卡 + 15 分钟排班 | 秒级时间戳 + 日汇总 | 分钟级 + 薪资周期 | 任务级 + 日汇总 | 分钟级 + 薪资周期 |
| 排班优化 | AI 需求预测 + 自动排班 + 开放班次 + 评分 | 不提供 | Workforce Scheduling / Labor Optimization | 资源计划（非班次优化） | Workforce Scheduling（2025 新品） |
| 缺勤 | Time Off Plan + LOA + 应计/结转 | 不提供 | Absence Management | 不提供 | Time Off |
| 规则引擎 | 时间计算组（生效日期 + 优先级 + 快照） | 固定公式 + 目标 | 时间规则 + 排班规则 | ELS 可编程 | 国家/工会规则 + 校验 |
| 薪酬 | Workday Payroll / 第三方 | 仅人工成本估算 | Global Payroll / 第三方 | 仅人工成本估算 | 供薪资源数据 |
| 部署 | 公有云 SaaS | WMS Cloud | Fusion Cloud HCM | EWM 内嵌 | 公有云 SaaS |
| AI | 需求预测 + WFM Agent + Sana | 无公开 AI 能力 | AI 排班/预测 | 无公开 AI 能力 | Joule（跨套件） |

### 7.2 各自最强与最弱

- **Workday 最强**：时间—缺勤—排班—薪酬在同一数据模型内闭环，规则对象带生效日期与优先级，员工侧体验（移动、开放班次、换班）成熟，且已获首届 Gartner WFM MQ Leader[cite:1][cite:10]。
- **Workday 最弱**：没有仓储/制造的标准工时与作业测量；Labor Optimization 的算法细节不公开；对超复杂工会规则的国家本地化深度需逐国核实。
- **Oracle WMS WFM 最强**：活动三分类 + Goals + 公开指标公式，仓内效率口径清晰，可直接作为自建平台的指标基线。
- **SAP EWM LM 最强**：ELS 把标准工时做成可编程对象，"预处理 → 计划工作量 → 执行工作量"三阶段最适合计划/执行对账。
- **SAP SuccessFactors 最强**：规则覆盖面细（国家/行业/工会/取整/休息间隔），工时表确认与批量审批成熟；但 Time Tracking 不在 S/4HANA 套件内。

### 7.3 一句话选型

- 要**仓内效率**：Oracle WMS WFM 或 SAP EWM LM。
- 要**前线排班 + 工时合规 + 缺勤 + 薪酬一体化**：Workday WFM。
- 要**HR 侧工时表 + 全球假期政策**：SAP SuccessFactors Time / Oracle HCM WFM。
- 三者**不应互相替代**；跨域仍要主数据与接口层。

---

## 8. 对自建平台的设计启示

结合平台现有 `task / task_event / measurement` 骨架与《平台分层与作业执行层架构 Spec》，建议吸收以下六点，而不是照搬 Workday 全量模型。

### 8.1 借鉴：计算后事实独立成层

现有平台已有"任务事件"作为原始事实，但缺少"规则计算后的派生事实"。建议新增 `calculated_time_block` 或等价的派生层：

- 原始事件只记录"发生了什么"；
- 派生层记录"按哪条规则、算出多少加班/津贴/差异"；
- 下游（薪资、成本、报表）只读派生层，保证可重算、可审计。

这与 Oracle 的 Daily Activity Track、SAP 的 Executed Workload 是同一思想：**原始 → 派生 → 汇总**三层，而不是报表直扫原始表。

### 8.2 借鉴：规则对象全部带生效日期与优先级

Workday 的时间计算组支持生效日期、多个快照、优先级顺序、动态日期范围、每日资格重算[cite:6]。建议平台规则模型统一具备：

- `effective_from / effective_to`；
- `priority`（同一条时间可命中多条规则时的执行顺序）；
- `snapshot`（历史重算时可复现当时的规则版本）；
- `eligibility`（按人/组织/岗位/地点判定是否适用）。

这与平台已有的 `spec-rule-model-scope-2026-12-03.md` 分域契约可以直接对齐：**工时规则属于"时间域"，不要混进作业规则域**。

### 8.3 借鉴：需求—排班—实际三层对账

Workday 的 Labor Demand、Schedule、Time Block 形成天然三层[cite:7][cite:9]。建议平台在作业域增加：

| 层 | 平台对象 | 用途 |
|---|---|---|
| 需求 | `labor_demand`（时间 + 技能/资质 + 数量） | 预测需要多少人 |
| 计划 | `shift / schedule` | 实际排了谁 |
| 实际 | `task_event / time_block` | 真正干了多少 |

三层之间的差异（需求未覆盖、排班缺勤、计划外工时）应成为标准报表，而不是临时查询。

### 8.4 借鉴：工时合规与作业合规分域

- **工时合规**：取整、加班阈值、用餐休息、fair workweek、predictive scheduling、attestation；
- **作业合规**：工序步骤、质检、安全许可、设备资质。

两者规则类型不同、审计要求不同、责任人也不同（HR/薪酬 vs 运营/质量）。Workday 把它们放在 WFM 与 HCM 内，SAP 把作业合规放在 ELS/制造，说明**不应合并成一个规则引擎**。

### 8.5 借鉴：员工侧自助是一等需求

Workday 的移动偏好、开放班次板、换班、地理围栏打卡、Teams 内操作，说明一线员工不是"被排班的对象"，而是"参与排班的一方"[cite:5][cite:3]。平台若做派工/排班，应至少提供：

- 可用性/偏好申报；
- 班次认领与交换（带资格校验）；
- 移动端打卡与异常申诉；
- 排班发布通知与变更通知。

### 8.6 不照搬：不要把 WFM 做成标准工时引擎

Workday 明确不做仓储 ELS，这不是能力缺失，而是产品边界。平台如果既要做仓内效率又要做排班，应分成两个域：

- **效率域**：活动、标准工时、计划/执行工作量、生产率（参考 Oracle Goals / SAP ELS）；
- **劳动力域**：排班、工时、缺勤、合规、薪酬衔接（参考 Workday）。

两域共享 Worker / 组织 / 地点主数据，但不共享事实表。

### 8.7 与现有五段式架构的映射

| 五段式 | Workday 对应 | 平台落点 |
|---|---|---|
| 活动事实 | Time Block / Shift 执行 | `task_event` / `time_block` |
| 标准工时 | 无（Workday 不做） | 参考 Oracle Goals / SAP ELS |
| 计划/执行对账 | Labor Demand vs Schedule vs Actual | `labor_demand` / `shift` / `task_event` |
| 合规规则 | Time Calculation + Scheduling Compliance | 时间域规则引擎 |
| 薪酬交接 | Calculated Time Block → Payroll | `calculated_time_block` 导出 |

---

## 9. 资料缺口与不确定性

1. **标准工时缺口**：Workday 不提供仓储作业标准工时与作业测量，报告中所有"效率"相关内容均来自 Oracle/SAP 对照，不是 Workday 能力[cite:1][cite:6]。
2. **定价与许可**：Workday 未公开 WFM 各产品的定价、模块打包方式与最小用户数，无法做 TCO 对比。
3. **Labor Optimization 算法**：官方只描述"按时间与资质定义需求、自动生成排班、需求 vs 排班差异"，预测模型、优化目标函数、约束求解细节未公开[cite:9]。
4. **地区合规深度**：官方称覆盖多地点用餐休息、fair workweek、predictive scheduling，但具体到国家/州/城市的规则库覆盖度需在项目 POC 中验证[cite:2]。
5. **Agent 可用范围**：Workforce Management Agent 的 GA 范围、语言、地区、所需 SKU 未完全公开；新闻中的 90%/65%/75% 为早期客户数据，不是普遍承诺[cite:10][cite:15]。
6. **15 分钟粒度**：官方客户案例提到 15 分钟间隔排班，但该粒度是否为所有租户默认、是否可配置更细，需以实际配置为准[cite:1]。
7. **状态枚举**：本文第 5.7 节的状态机是分析抽象，不是 Workday 官方枚举；实际状态以租户业务流程配置为准。
8. **对照口径**：Oracle / SAP 侧结论来自其公开文档与本地已完成报告，未做 hands-on 配置验证；三方对比应视为"公开资料层面的对比"。

---

## 10. 参考来源

1. Workday, "Workforce Management Software" 产品页 — https://www.workday.com/en-us/products/workforce-management.html
2. Workday, "Scheduling & Labor Optimization Software" — https://www.workday.com/en-us/products/workforce-management/scheduling.html
3. Workday, "Time & Attendance Software" — https://www.workday.com/en-us/products/workforce-management/time.html
4. Workday, "Absence Management" 产品页 — https://www.workday.com/en-us/products/workforce-management/absence.html
5. Workday, "What is workforce management?" 主题页 — https://www.workday.com/en-us/topics/hr/workforce-management.html
6. Workday, "Reference: Time Tracking Capabilities"（Last Updated 2026-09-04）— https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--time-tracking.html
7. Workday, "Reference: Scheduling Capabilities"（Last Updated 2025-08-08）— https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--scheduling.html
8. Workday, "Reference: Absence Capabilities"（Last Updated 2026-09-18）— https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--reference--absence-capabilities.html
9. Workday, "Reference: Labor Optimization Capabilities" — https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--labor-optimization.html
10. Workday Investor Relations, "Workday Named a Leader in Inaugural 2026 Gartner Magic Quadrant for Workforce Management Technology"（2026-09-17）— https://investor.workday.com/news-and-events/press-releases/news-details/2026/Workday-Named-a-Leader-in-Inaugural-2026-Gartner-Magic-Quadrant-for-Workforce-Management-Technology/default.aspx
11. Gartner, "Magic Quadrant for Workforce Management (WFM) Technology"（Published 14 September 2026）— https://www.gartner.com/en/documents/8379681
12. Workday Blog, "Workday Recognized as a Leader in Inaugural 2026 Gartner Magic Quadrant for Workforce Management Technology" — https://blog.workday.com/en-us/2026-gartner-magic-quadrant-workforce-management.html
13. Workday Education, "In/Out Setup Components — Configure Rounding Options" — https://doc.workday.com/workday-education/en-us/course-manuals/time-tracking-for-administrators/in-out-setup-components.html
14. Workday, "Reference: Increments and Rounding for Time Entry" — https://doc.workday.com/admin-guide/en-us/human-capital-management/time-tracking/time-entry-setup/time-entry-setup-basics/hel1412961836698.html
15. Workday, "Workforce Management Agent" — https://www.workday.com/en-us/ai-agents/hr/workforce-management.html
16. Workday, "Sana Concierge" — https://www.workday.com/en-us/ai-agents/sana/concierge.html
17. 本地配套报告：Oracle Fusion 劳动力管理研究报告 — `research-fusion-workforce-management-2026-12-05.md`
18. 本地配套报告：SAP 劳动力管理研究报告 — `research-sap-workforce-management-2026-12-05.md`

---

*本文为公开资料研究，不构成选型建议。Workday 具体配置能力以实际租户与合同为准。*