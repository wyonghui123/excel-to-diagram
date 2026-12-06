# Oracle Fusion 劳动力管理研究报告
## —— WMS Workforce Management 与 HCM Workforce Management 双线对照

> 研究对象：Oracle Fusion Cloud 中两个同名但不同域的“劳动力管理”产品线：
> ① SCM/WMS 侧 **Oracle Workforce Management（WFM）**，部署在仓储/设施内，做活动计时、标准工时、生产率与人工成本；
> ② HCM 侧 **Oracle Fusion Cloud Workforce Management**，覆盖 Time and Labor、Workforce Scheduling、Workforce Labor Optimization、Absence Management、Workforce Health and Safety。
> 资料基准：Oracle 官方文档 26B/25B（WMS WFM User Guide）、Oracle HCM 26C Readiness、Oracle 官方数据手册（2024–2026）、Oracle 产品页。
> 说明：本文区分“官方文档事实”“官方产品资料表述”与“分析建议”；第 10 节集中列出资料缺口与不确定性。

---

## 1. 结论先行

1. **“Fusion 劳动力管理”不是一个产品**。Oracle 至少有三条相关产品线：早期 EBS/本地版 WMS 的 Labor Management、Cloud WMS 的 Workforce Management（WFM）、以及 HCM 的 Workforce Management 家族[cite:1][cite:18][cite:25]。
2. **WMS 侧 WFM 解决“效率”问题**：在设施内记录谁在什么时间做了什么活动、做了多少、相对标准工时完成了百分之多少、人工成本是多少[cite:1][cite:8][cite:9]。
3. **HCM 侧 Workforce Management 解决“合规与薪酬”问题**：把排班、工时、缺勤、休假与薪资、项目成本、总账连接起来，按复杂劳动规则计算工资与成本[cite:18][cite:20][cite:21]。
4. **WMS WFM 的活动模型是三分类**：WMS 活动（系统自动采集）、Non-WMS 活动（人工 Clock 采集，productive）、Ad hoc 活动（人工 Clock 采集，non-productive）。前两类必须配置目标（Goal），Ad hoc 不需要[cite:2][cite:3][cite:4][cite:5]。
5. **WMS 活动的数据管道是批处理**：WMS 移动事务写入 WMS Activity → 定时作业 `Run WMS WFM Interface` 抽取 → WMS Activity Track → Daily Activity Track[cite:7][cite:14]。
6. **HCM Time and Labor 的管道是规则链**：时间录入/设备导入 → time entry rules 校验 → calculation rules 计算 → time consumer 校验 → 转移至薪资/项目成本[cite:21]。
7. **两条线不应合并成一个域模型**：WMS WFM 的“活动事实”是运营效率数据；HCM 的“工时结果”是薪酬与成本数据。二者共享人员、组织、班次等主数据，但生命周期、粒度、审计要求不同。
8. **对本平台的启示**：现有 `task / task_event / measurement` 已具备“做了什么、做了多少”的骨架，缺的是**标准工时（Labor Standard）**、**出勤时钟**、**活动事实日汇总**与**统一指标口径**。应把标准工时做成可版本化、多维生效的配置对象，而不是硬编码在任务类型上。

---

## 2. 术语与套件边界

### 2.1 三条历史线索

| 线索 | 产品/文档 | 时间与形态 | 核心对象 |
|---|---|---|---|
| 本地版 WMS Labor Management | Oracle Warehouse Management User's Guide / Implementation Guide | 早期 EBS 系列，Labor Standards、Labor Planning、时间与动作研究[cite:25][cite:26] | 劳动标准（按工作单元定义 transaction/travel/idle 时间）、劳动计划 |
| Cloud WMS Workforce Management | Oracle Workforce Management Cloud WFM User Guide（25B/26B） | 当前 Fusion Cloud WMS 文档集内的独立指南[cite:1][cite:17] | Clock、Shift、Work Area Activity、Goal、WMS Activity Track、生产率报表 |
| HCM Workforce Management | Oracle Fusion Cloud HCM 产品家族 | 当前 Fusion Cloud HCM[cite:18][cite:19] | Time Card、Schedule、Absence Plan、Labor Demand、Payroll Time Consumer |

需要强调：早期 Labor Management 与当前 Cloud WFM 不是同一套表结构，但设计思想一脉相承——**先定义标准，再采集实际，最后比较差异**。早期文档明确：劳动标准可以为不同工作单元定义到很细的粒度，并包含事务时间、行走时间、空闲时间的期望值；也可以不做正式时间研究，直接用历史交易数据反推标准[cite:25][cite:26]。

### 2.2 两条“劳动力管理”的对照

| 维度 | WMS / SCM 侧 Workforce Management (WFM) | HCM 侧 Workforce Management |
|---|---|---|
| 产品归属 | Oracle Warehouse Management Cloud 文档集[cite:1] | Oracle Fusion Cloud HCM[cite:18] |
| 主要用户 | 设施经理、仓储主管、一线员工 | HR、运营负责人、排班经理、薪酬专员 |
| 核心问题 | 单位时间做了多少活、效率如何、人工成本多少 | 该排多少人、谁上班、工时是否合规、该付多少钱 |
| 时间粒度 | 秒级时间戳 + 日汇总 | 分钟级打卡 + 工时条目 + 薪资周期 |
| 数据来源 | WMS 移动事务、RF、外部系统、人工 Clock | 时间卡、日历、Web Clock、考勤设备、排班 |
| 主要输出 | 活动生产率、利用率、闲置时间、人工成本[cite:8][cite:9] | 已计算工时、薪资输入、项目/总账成本、缺勤余额[cite:20][cite:21] |
| 是否算薪 | 不算薪，只算效率与人工成本估算 | 核心能力之一，直接对接 Global Payroll 或第三方薪资[cite:19][cite:20] |

### 2.3 本文范围

本文以 **WMS 侧 WFM 为主线**（与仓库现有 WMS/任务/移动执行域最贴近），同时用第 6 节完整梳理 **HCM 侧 Workforce Management** 的对象与流程，并在第 7 节给出两条线的交接关系。这样既回答“fusion 劳动力管理是什么”，也避免把两套产品混为一谈。

---

## 3. WMS 侧：对象模型

### 3.1 组织结构

```text
Company
  └─ Facility（设施/仓库）
       ├─ Work Area（工作区域）
       │    └─ Work Area Activity（区域内的活动定义）
       │         └─ WMS Screens（WMS 画面映射）
       ├─ Team（班组）
       └─ User（员工：小时工资、默认班次、所属团队）
```

配置视图包括 User、Team、SKU Line / SKU Line Group、WFM Item Category、Work Area、Work Area Activity、Assigning Employees to Work Areas、Goals、Breaks、Shifts[cite:1]。其中 `Work Area Activity` 是活动定义的核心视图（模块 `WorkAreaActivityWFMView`），可以把一个 WMS 类型活动映射到一个或多个 WMS 画面[cite:3]。

### 3.2 活动三分类

| 类型 | 定义 | 采集方式 | 是否 productive | 是否必须有 Goal |
|---|---|---|---|---|
| WMS Activity | 使用 Oracle Cloud WMS 完成的活动[cite:2] | WMS 移动事务自动记录，定时作业接口到 WFM[cite:7] | 是 | 是[cite:4] |
| Non-WMS Activity | 在设施内完成、但不经过 WMS 的生产性活动[cite:2] | 员工在 WFM 中显式 Clock in/out[cite:6] | 是 | 是[cite:5] |
| Ad hoc Activity | 设备维护、计划会议、突发事件等[cite:2] | 员工在 WFM 中显式 Clock in/out[cite:6] | 否 | 否[cite:2] |

这个三分类是 WMS WFM 与 HCM Time and Labor 最大的模型差异：HCM 的工时条目按“工作/休假/缺勤”分类；WMS WFM 按“是否经过 WMS、是否生产性”分类。

### 3.3 标准与目标（Goals）

WMS WFM 不叫“劳动标准”，而叫“目标（Goal）”，但语义等价：**完成一个单位活动应花费多少时间**。

- **WMS 活动目标**：在 `Prod Goal Line Group` 视图配置。每个 WMS 活动在一年中的每个月至少需要一个目标；同一活动可按 SKU Line Group、UOM、Pre Pack、月份定义不同目标；支持批量创建；没有目标的活动仍会出现在报表中，但生产率显示 0[cite:4]。
- **Non-WMS 活动目标**：26B 起使用 `Employee Activity Goals` 视图（替代已废弃的 Prod Goal VAS 视图）。支持两类：
  - **默认目标**：只按 Handling Entity + UOM 定义，适用于任意年/月/Item Category（或 LPN Type），每个活动只能有一个；
  - **特定目标**：按 Year、Month、Handling Entity、UOM 定义，Item Category（或 LPN Type）可选；特定目标优先于默认目标[cite:5]。
- **季节性**：官方示例明确同一 SKU Line Group 在 Black Friday/Christmas 高峰可以设置更高目标[cite:4]。

### 3.4 计时与班次

- **设施 Clock**：员工上班先 Clock In 到 Facility，下班 Clock Out；休息（午餐/茶歇）也要 Clock In/Out 记录时长[cite:6]。
- **活动 Clock**：Non-WMS 与 Ad hoc 活动需显式 Clock 到对应活动；WMS 活动不需要显式 Clock，由 WMS 画面映射 + 起止时间戳自动计算[cite:6]。
- **26B 变化**：不再要求员工显式 Clock In 到 Work Area，Clock In 设施后即可直接开始活动；设施 Clock In/Clock Out 的间隔不能超过 24 小时[cite:6]。
- **班次**：Shifts 视图配置每个班次的开始/结束时间；User Master 可配置默认班次，但实际班次按“设施 Clock In 时间与各配置班次开始时间最接近”动态匹配；一旦确定，在该员工 Clock Out 设施前一直沿用该班次[cite:15]。
- **休息**：Breaks 视图为每类休息配置分钟数；员工 Clock 到休息，系统可比较实际休息时长与配置时长[cite:16]。

### 3.5 位置与行走时间

- 24D 引入员工位置追踪：位置可通过 WMS 移动画面扫描位置条码采集，也可由外部系统接口/POST 写入[cite:10]。
- `Process Employee Location Track` 作业校验位置记录：无效位置条码或经纬度缺失的记录标记为 Ignored；有效记录按 user、screen_name、equipment_type 分组，且组内不能夹有其他用户活动，再合并写入 `Employee Travel Time`[cite:11]。
- 行走时间字段包括：User、Screen Name、Mode of Travel、First/Last Tracked Timestamp、Travel Time、Number of Traveled Locations；只扫描 1 个位置时行走时间为 0[cite:11]。
- 最后一段连续记录要等 24 小时才会处理，以避免后续记录插入导致重复计算[cite:11]。

### 3.6 事实层与汇总层

| 层 | 对象 | 作用 |
|---|---|---|
| 原始事务 | WMS Activity | WMS 移动事务写入的活动记录，受设施参数 `WRITE_WMS_ACTIVITY_RECORDS` 控制[cite:7] |
| 接口汇总 | WMS Activity Track | `Run WMS WFM Interface` 抽取并合并后的活动轨迹[cite:7][cite:14] |
| 日汇总 | Daily Activity Track | 按日汇总的活动事实，供报表使用[cite:7][cite:14] |
| 位置事实 | Employee Location Track → Employee Travel Time → Daily Travel Time | 行走时间事实与日汇总[cite:11] |

这是一个典型的 **原始事件 → 接口汇总 → 日快照** 三层结构，而不是让报表直接扫原始事务。

---

## 4. WMS 侧：核心流程

### 4.1 一个班次的计时时序

```text
上班
  └─ Clock In Facility
       ├─ 开始 WMS 活动 → 系统按画面映射自动记录起止时间
       ├─ 开始 Non-WMS/Ad hoc 活动 → 手工 Clock In 活动
       ├─ 休息 → Clock In Break → Clock Out Break
       └─ 下班 → Clock Out Facility
```

WMS 活动的“自动”依赖两层映射：`Work Area Activity` 定义活动，`WMS Screens` 把活动与一个或多个 WMS 画面绑定[cite:3]。外部系统调用 WMS REST API 时，可通过 `screen_name`、`begin_ts`、`end_ts` 三个参数上报活动名称与起止时间[cite:7]。

### 4.2 WMS 活动采集

截至 24D，以下 WMS REST 事务可携带活动时间信息[cite:7]：

- `POST .../entity/iblpn/receive/`
- `POST .../entity/iblpn/modify_item_qty/`
- `POST .../entity/oblpn/create_from_iblpn/`
- `POST .../pick_pack/pick_confirm/`
- `POST .../replenishment/replenish_to_active/`
- `POST .../repack/pack_inventory/`
- `POST .../entity/iblpn/split_lpn_for_replen/`
- `POST .../entity/iblpn/composite_create/`
- `POST .../entity/location/update_active_inventory/`

WMS 移动事务与上述 REST 调用记录的内容都包含“耗时”和“作业量”（UOM、Qty、SKU Line Group），随后由 `Run WMS WFM Interface` 定时抽取[cite:7]。

### 4.3 非 WMS 与 Ad hoc 采集

- 26B 在 `Work Area Activity` 增加 `Capture Quantity During Clock Out` 标志：勾选后，员工在 RF 的 `User CICO` 画面退出 Non-WMS 活动时会被要求录入 Handling Attributes；不勾选则直接退出，主管可后续通过 Clock Record、Input Interface 或 REST 补录[cite:3]。
- Clock Record 支持编辑/删除；26B 新增创建能力，主管可为员工补录过去的 Clock In/Out。创建/编辑需要 `Track Record / Edit Records` 权限，删除需要 `Track Record / Delete Records` 权限，ADMINISTRATOR 默认拥有[cite:1]。

### 4.4 批处理作业

| 作业 | 作用 |
|---|---|
| `Run WMS WFM Interface` | WMS Activity → WMS Activity Track → Daily Activity Track；参数包括 Username、重处理错误记录天数（0–60，默认 7）、处理新记录天数（0–30）[cite:14] |
| `Process Employee Location Track` | 位置记录校验、合并、生成行走时间[cite:11] |
| `Purge WMS Activity Track` / `Purge WMS Activity` | 清理历史活动数据[cite:1] |
| `Clock Users Out of Facility` | 对不活跃用户执行自动 Clock Out[cite:1] |

官方建议：`Run WMS WFM Interface` 不要在生产高峰运行，以免影响系统性能；如必须运行，先在非生产环境评估，或按设施分批推进[cite:14]。

### 4.5 指标口径（官方公式）

WMS WFM 的报表口径是公开且明确的，可直接作为自建平台的口径基线[cite:8][cite:9]：

| 指标 | 公式 |
|---|---|
| 活动生产率（按活动/UOM/Pre Pack 分组） | `Productivity % = (Total Goal Time / Total Time) × 100` |
| 员工总活动时间 | `WMS Time + Non-WMS Time + Ad hoc Time` |
| 员工总设施时间 | 所选日期范围内 Clock In Facility 的总时长 |
| 员工总休息时间 | Clock In Break 的总时长 |
| 员工闲置时间 | `Total Facility Time − (Total Activity Time + Total Break Time)` |
| 员工生产率 | `(Total WMS Goal Time + Total Non-WMS Goal Time) / (Total WMS Time + Total Non-WMS Time) × 100` |
| 员工利用率 | `(Total WMS Time + Total Non-WMS Time) / Total Facility Time × 100` |
| 人工成本（活动/休息/闲置） | `(对应时长分钟数 / 60) × 员工小时工资` |

注意两个口径细节：
- **Ad hoc 时间计入分母的“总活动时间”，但不计入生产率分子与利用率分子**，因此 Ad hoc 越多，生产率与利用率越低。
- 人工成本是“估算”，用 User 视图的小时工资计算，不等于薪资系统的实发工资[cite:8][cite:9]。

### 4.6 报表与看板

- 旧的 Productivity Report 已废弃，替换为 `Activity Performance Metrics` 下的 Activity Report；可按 WMS / Non-WMS / Ad hoc 切换，并按活动、UOM、Pre Pack 分组，支持下钻到 Activity Per Employee、Activity Per Employee Per Handled Attribute[cite:8]。
- `Employee Performance Metrics` 下的 Employee Report 展示员工在 WMS、Non-WMS、Ad hoc 上的时间分布，以及总活动时间、总设施时间、总休息时间、闲置时间、生产率、利用率、活动/休息/闲置人工成本[cite:9]。
- Redwood Employee Dashboard 还包含 Travel Metrics、Break Metrics、Activity Performance Metrics、Employee Performance Metrics 与 Employee Timeline Metrics[cite:1]。

---

## 5. WMS 侧：配置与集成面

| 维度 | 公开可见能力 | 来源 |
|---|---|---|
| 设施参数 | `WRITE_WMS_ACTIVITY_RECORDS` 控制是否记录 WMS 活动；其他公司/设施参数见专章 | [cite:7][cite:1] |
| 主数据配置 | User、Team、SKU Line/Group、WFM Item Category、Work Area、Work Area Activity、Breaks、Shifts | [cite:1][cite:15][cite:16] |
| 目标配置 | `Prod Goal Line Group`（WMS）、`Employee Activity Goals`（Non-WMS，Redwood） | [cite:4][cite:5] |
| 输入接口 | SKU Lines、Line Group Goal、Clock、Work Area Activity、WAA Screen XREF、Employee Location Track、WFM Item Category | [cite:13] |
| REST API | 上述实体的 POST/GET；WMS 事务侧支持 `screen_name`/`begin_ts`/`end_ts` | [cite:12][cite:7] |
| 定时作业 | Run WMS WFM Interface、Process Employee Location Track、Purge、Clock Users Out | [cite:14][cite:1] |
| 配置迁移 | Configuration Migration Tool：导出/导入配置，支持跨设施/公司复制 | [cite:1] |
| 外部时钟 | 外部系统可写入 Clock 数据；也支持 Browser Clock 与 Mobile Clock 视图 | [cite:1][cite:13] |

**关键缺口（官方文档未说明）**：WMS WFM 生成的是活动与效率数据，公开指南没有描述它如何把工时结果传给 HCM Time and Labor 或 Global Payroll。若企业同时使用两套产品，人员、班次、工时结果的打通方式需要以实际集成文档/实施确认为准（见第 10 节）。

---

## 6. HCM 侧：对象模型与主线

### 6.1 产品家族

Oracle 官方把 HCM 侧 Workforce Management 定义为“面向 HR、业务与运营领导者的全球解决方案”，通过把人力预测与排班同 HR、休假、工时、薪资、健康与安全数据连接，自动化复杂劳动规则，并提供实时人力成本与生产率视图[cite:18]。产品家族包括[cite:19]：

| 产品 | 作用 |
|---|---|
| Absence Management | 缺勤类型、休假计划、应计、资格、补偿、捐赠、认证与余额 |
| Time and Labor | 规则化工时采集、校验、计算、审批与转移 |
| Workforce Scheduling | 班次计划、需求覆盖、合规、自助换班与任务管理 |
| Workforce Labor Optimization | 基于业务量的劳动力需求预测与优化排班 |
| Workforce Health and Safety | 健康与安全事件、合规与风险 |

2026 年的方向是 **Agentic Workforce Management**：Workforce Operations Command Center 代理与嵌入式助手监控异常、推荐动作并自动修复常规问题，领导层获得实时可见性[cite:19]。

### 6.2 Time and Labor

**处理链**（官方概述）[cite:21]：

```text
时间录入（Time Card / Calendar / Web Clock / 第三方设备）
  → 导入校验，创建或补全工时条目
  → Time Entry Rules 校验上报时间，产生异常由主管处理
  → Calculation Rules 计算工时
  → Time Consumer Validation 校验（薪资/项目成本等消费方）
  → Time Consumer Administrator 转移工时数据
```

**对象与能力**：
- 时间卡布局、模板与扩展；默认分配模板；与排班数据集成[cite:20]。
- 全部工时录入类型：punch、duration、exception、positive；支持员工与 contingent worker[cite:20]。
- Web Clock：基于位置的 geofencing 与/或 IP allowlisting；对时钟事件应用规则校验；自动 attestation 管理餐休/休息合规[cite:20]。
- 合规告警、attestation、迟到/早退/临时缺勤的违规积分[cite:20]。
- 多 assignment、多岗位、多工作地点、多成本中心的工时[cite:20]。
- 加班与 premium 规则、工会规则、全球规则；提交前可在线查看计算结果[cite:20]。
- 审批：支持多审批人、跨 assignment/项目/成本中心路由，可只对异常审批，支持汇总批量审批[cite:20]。
- 与 Absence Management、Workforce Scheduling、Projects、General Ledger 统一；与 Oracle Global Payroll 统一，也可连接第三方薪资[cite:20]。
- 嵌入式生成式 AI 助手，解释加班/premium 计算与政策[cite:20]。

### 6.3 Workforce Scheduling

官方数据手册的关键能力[cite:22]：
- 以 15/30/60 分钟为增量排班，满足需求、FTE 工时、人工预算与技能要求；拖拽调整并查看 FTE 与需求差异。
- 合规：认证要求、最小/最大工时、疲劳管理、资历公平、劳动法与工会规则。
- 为开放班次推荐 best-fit workers，可一键提供激励。
- 员工自助：选择偏好班次、释放班次、与合格同事换班、认领/竞标班次。
- 任务管理：员工到岗后知道要完成什么任务及优先级，提供上下文引导并实时跟踪完成情况。
- 员工排班情绪（scheduling sentiment）来自 Time and Labor，用于减少倦怠。
- 移动端与 HCM 应用一致的自助体验。

26C Readiness 还增加了 `Manage Workforce Schedules by Line Manager` 权限（`ORA_HTS_MANAGE_WORKFORCE_SCHEDULE_BY_LINE_MANAGER`），把排班管理下沉到直线经理[cite:27]。

### 6.4 Workforce Labor Optimization

官方定位：连接业务数据，预测劳动力需求并自动生成合规、及时、灵活的排班[cite:23]。
- 导入业务量数据（例如 Oracle Health 的患者数量与病情 acuity，或其他系统的业务量）。
- 定义与管理工作量计划（workload plan）。
- 按天、以 15/30/60 分钟区间计算与工作量计划和所需比率一致的人力需求[cite:23]。

这条线回答的是“**该排多少人**”，与 Workforce Scheduling 的“**怎么排班**”相邻但不同：Optimization 偏需求预测与优化，Scheduling 偏班次执行与员工自助。

### 6.5 Absence Management

对象链条[cite:24]：

| 对象 | 作用 |
|---|---|
| Absence Type / Reason / Category | 缺勤类型、原因、分类；决定显示、处理、审批与日期/时长规则 |
| Absence Plan | 定义应计与缺勤期间支付规则；每个缺勤类型至少关联一个计划 |
| Accrual Plan | 按频率累积额度，支持 accrual term、accrual band、上限、结余调整 |
| Qualification Plan | 按资格事件给予额度（如产假、共享育儿假），支持资格区间与重叠规则 |
| Compensatory Plan | 加班补偿时间及其过期规则 |
| Donation Plan | 员工之间捐赠 PTO 的规则与审批 |
| Eligibility Profile | 计划资格（雇佣类型、工时、服务年限等） |
| Rate Definition | 缺勤支付费率 |
| Element | 薪资元素，用于处理缺勤与应计 |
| Absence Certification | 缺勤证明要求、触发条件与处理动作 |

关键规则：
- 用某个计划排缺勤时，计划的计量单位必须与缺勤类型一致；不一致时可在缺勤类型上配置换算公式[cite:24]。
- 应计计划有 accrual term（日历年/周年/缺勤期间等）、accrual frequency、上限与 accrual band；资格计划有资格区间与重叠规则[cite:24]。
- 后台流程包括 Evaluate Absences、Evaluate Certification Updates、Update Accrual Plan Enrollments、Calculate Accruals and Balances、Withdraw Accruals and Balances、Generate Daily Breakdown of Absence Details[cite:24]。

### 6.6 端到端主线

```text
业务量/需求预测（Labor Optimization）
  → 排班（Scheduling：班次、合规、best-fit、自助换班）
  → 工时采集（Time and Labor：Time Card / Web Clock / 设备）
  → 规则计算（Time Entry Rules → Calculation Rules → Consumer Validation）
  → 审批（多审批人/异常审批）
  → 薪资与成本（Global Payroll / Projects / GL）
  → 缺勤与休假（Absence Management：应计、资格、认证、余额）
  → 合规与健康安全（Health and Safety、违规积分、attestation）
```

---

## 7. 两条线的交接与差异

### 7.1 交接点

| 交接对象 | WMS WFM 侧 | HCM 侧 | 现状 |
|---|---|---|---|
| 人员主数据 | User（含小时工资、默认班次、团队） | Worker / Assignment / Payroll Relationship | 需要主数据同步，公开文档未描述开箱集成 |
| 组织 | Company / Facility / Work Area / Team | Legal Employer / Department / Location / Cost Center | 两套组织视角不同，需要映射 |
| 班次 | WFM Shift（设施内班次） | Workforce Schedule / Shift | 语义相近但对象不同，不建议直接共用一张表 |
| 时间事件 | Clock In/Out、活动起止、休息 | Time Card、Web Clock、设备事件 | 粒度和审计要求不同 |
| 工时结果 | 活动时长、生产率、人工成本估算 | 可支付工时、premium、成本分配 | WMS 不算薪；HCM 才算薪 |
| 标准 | Goal（按活动/品类/UOM/月） | Labor Standard（用于需求预测） | 概念相通，但服务对象不同 |

### 7.2 关键差异

1. **目的不同**：WMS WFM 优化“作业效率”，HCM 优化“人力配置与合规支付”。
2. **事实不同**：WMS WFM 的活动事实天然带“作业量”（Qty/UOM/SKU Line Group），HCM 的工时条目天然带“支付属性”（earnings、premium、cost allocation）。
3. **审计不同**：WMS WFM 允许主管修改 Clock Record 以修正作业时间；HCM 的工时修改需要审批、attestation 与审计轨迹，因为它直接影响工资。
4. **报表不同**：WMS WFM 的生产率公式以 Goal Time 为分子；HCM 的劳动力成本分析以薪资结果与财务数据为准。

结论：**集成可以共享事实源，但不能共享状态机**。自建平台若同时做仓储执行与人力管理，应把“活动事实”和“薪酬工时”分成两个限界上下文，用事件/接口衔接。

---

## 8. 关键规则与状态（汇总）

| 对象 | 关键规则 | 状态/生命周期 | 来源 |
|---|---|---|---|
| Clock Record | 设施 Clock In 后才能活动；设施 Clock In/Out ≤24h；休息需 Clock In/Out | Clock In → Clock Out；可编辑/删除/补录 | [cite:6][cite:1] |
| Shift | 默认班次可配置；实际班次按 Clock In 时间与班次开始时间最接近匹配；确定后沿用至 Clock Out | 未开始 → 进行中 → 已结束 | [cite:15] |
| WMS Activity | 由画面映射自动采集；可经 REST 携带 screen_name/begin_ts/end_ts | 原始事务 → WMS Activity Track → Daily Activity Track | [cite:7][cite:14] |
| Goal（WMS） | 每个活动每月至少一个；按 SKU Line Group/UOM/Pre Pack/月生效；无目标则生产率 0 | 配置型对象，无运行状态 | [cite:4] |
| Goal（Non-WMS） | 默认目标 + 特定目标，特定优先；默认目标每个活动仅一个 | 配置型对象，无运行状态 | [cite:5] |
| Non-WMS Activity | 显式 Clock；26B 可要求 Clock Out 时录数量；主管可补录 | Clock In → Clock Out → 已汇总 | [cite:3][cite:6] |
| Ad hoc Activity | 显式 Clock；非生产性；不需要 Goal | Clock In → Clock Out → 已汇总 | [cite:2][cite:6] |
| Time Card（HCM） | 保存/提交时运行 time entry rules；异常由主管处理；计算后再做 consumer validation | 草稿 → 已提交 → 审批中 → 已批准 → 已转移 | [cite:21] |
| Absence（HCM） | 计划与缺勤类型单位需一致或配置换算；计划有应计/资格/补偿/捐赠类型 | 申请 → 审批 → 生效 → 结束/撤销 | [cite:24] |

> 说明：Oracle 公开用户指南没有给出完整的状态枚举与状态转换图；上表的状态为根据流程描述的归纳，落地时应以实际 REST 资源/页面为准（见第 10 节）。

---

## 9. 对自建平台的设计启示（分析）

以下为基于上述事实的分析，不是 Oracle 官方结论。

### 9.1 先定界：效率域与薪酬域分开

平台现有 `task / task_event / measurement` 已经能回答“做了什么、做了多少”，但没有回答“应该花多久、实际花了多久、人在不在岗”。建议明确两条限界上下文：

- **作业效率域（Labor Efficiency）**：活动定义、标准工时、出勤时钟、活动事实、生产率/利用率/成本快照；
- **人力薪酬域（Workforce & Pay）**：排班、工时卡、加班/津贴规则、缺勤、薪资接口。

前者服务仓储/现场主管，后者服务 HR/财务。不要把薪资规则塞进任务执行服务。

### 9.2 建议的对象拆分

| 对象 | 说明 | 与现有模型的关系 |
|---|---|---|
| `labor_activity` | 活动定义：编码、名称、类型（WMS/Non-WMS/Ad hoc）、所属工作区域、是否生产性 | 可作为任务类型/作业类型的上位分类 |
| `labor_standard` / `labor_goal` | 标准工时：activity × item category/SKU line group × UOM × pre-pack × 年月，支持默认值与特定值优先级 | 新增配置对象，不要硬编码到 task_type |
| `labor_time_event` | 时间事件：Clock In/Out、Break、活动起止、来源系统、幂等键、原始时间戳 | 与 task_event 并列，补足“出勤/活动时钟” |
| `labor_activity_fact` | 活动事实：user × activity × day × qty × uom × duration，由事件汇总 | 可由现有 measurement + task_event 汇总生成 |
| `labor_productivity_snapshot` | 日快照：goal time、actual time、productivity%、utilization%、idle、labor cost | 新增报表事实层 |
| `shift` / `schedule_assignment` | 班次与排班分配；支持默认班次与动态匹配 | 新增，Phase 2 再做 |
| `labor_cost_rate` | 人员小时成本，按生效日期版本化 | 新增；计算时快照，避免历史报表被改价 |

### 9.3 标准工时是最关键的配置对象

Oracle 的目标模型有三个值得直接借鉴的设计[cite:4][cite:5]：

1. **多维生效**：活动 × 品类/SKU 线组 × UOM × 包装形态 × 月份。不要只按“任务类型”给一个固定分钟数。
2. **默认值 + 特定值**：先有默认目标兜底，再用特定目标覆盖；特定优先。这样新品类不会因为没配标准而无法计算。
3. **允许季节性调整**：旺季/淡季可以不同标准；标准要能批量维护。

建议在自建平台增加 `effective_from/effective_to` 或 `year/month` 维度，并在计算时固化“当时使用的标准版本”，避免标准调整后历史生产率被重算。

### 9.4 采集策略：系统采集优先，人工只补例外

Oracle 的做法是：WMS 活动全部自动采集，Non-WMS/Ad hoc 才人工 Clock[cite:6][cite:7]。自建平台应遵循同一原则：

- 任务执行（扫码、确认、测量）自动产生活动事实；
- 只有系统无法感知的活动（会议、维护、等待）才允许人工登记；
- 人工登记必须有权限控制与审计（参考 Clock Record 的 Edit/Delete 权限分离[cite:1]）；
- 外部系统接入必须携带幂等键与 `begin_ts/end_ts`，避免重复计算[cite:7]。

### 9.5 指标口径必须固化在服务层

Oracle 公开了完整公式[cite:8][cite:9]。建议自建平台把这些公式做成单一实现，而不是每个报表各自计算：

- `productivity = goal_time / actual_time`
- `utilization = productive_time / facility_time`
- `idle = facility_time - activity_time - break_time`
- `labor_cost = minutes / 60 × hourly_rate`

同时明确两个业务口径：
- Ad hoc 是否计入利用率分母/分子；
- 人工成本用“标准费率”还是“实际薪资”，两者不能混用。

### 9.6 与薪酬的边界

WMS WFM 只算效率与人工成本估算，不生成工资[cite:8][cite:9]；HCM Time and Labor 才负责可支付工时、加班/premium 与薪资转移[cite:20][cite:21]。自建平台应：

- 作业效率域输出“工时结果事件”（user、date、minutes、activity、cost center）；
- 薪酬域消费该事件，应用加班/津贴/缺勤规则；
- 不在作业执行服务中实现工资计算。

### 9.7 排班能力可以后置

HCM 的排班能力（需求预测、15/30/60 分钟粒度、合规、best-fit、自助换班）完整但复杂[cite:22][cite:23]。对以 WMS 执行为主的平台，建议先做“班次 + 出勤”，把排班放到 Phase 2/3；等有了稳定的活动事实与需求数据，再做需求驱动的优化排班。

### 9.8 分阶段落地建议

| 阶段 | 范围 | 依赖 |
|---|---|---|
| P0 | 活动定义（三分类）+ 出勤 Clock + 活动起止采集 + 日汇总 | 用户/组织/工作区域、任务事件 |
| P1 | 标准工时（多维 + 默认/特定 + 版本化）+ 生产率/利用率/闲置/人工成本报表 | P0、品类/UOM 主数据 |
| P2 | 班次与排班、休息与合规规则、人工补录与审计 | P0、组织与权限 |
| P3 | 需求预测/优化排班、与薪酬/HR 的工时结果接口、Agent 异常监控 | P1/P2、薪酬域 |

---

## 10. 资料缺口与不确定性

1. **WMS WFM 与 HCM 的官方集成未公开**：WMS WFM 用户指南只描述设施内活动与效率，没有说明与 HCM Time and Labor / Global Payroll 的开箱集成方式；本文不推测存在预置连接器[cite:1][cite:7]。
2. **对象字段与状态机不完整**：公开用户指南按功能章节组织，未提供 WFM 的物理表、完整字段清单与状态枚举；REST API 指南（OWFRE）未逐字段核对。落地前应以实际 REST 资源与接口文件为准[cite:12]。
3. **授权与 SKU 边界未知**：公开文档未说明 WMS WFM 是否需要独立许可、是否包含在 WMS 订阅内；需以合同与 Oracle 授权说明确认。
4. **版本差异**：本文主要依据 26B/25B 文档；26A/26C 的增量（如 Redwood 指标、Clock Record 创建、Capture Quantity）部分来自 Readiness 与二手资料[cite:28]，需在生产环境验证。
5. **HCM 侧产品边界随版本变化**：Workforce Labor Optimization 与 Workforce Health and Safety 的详细对象模型未在本次资料中展开；本文只引用官方数据手册的能力描述[cite:19][cite:23]。
6. **量化基准缺失**：未获取可公开验证的实施周期、成本、采用率或效率提升数字；本文不提供此类数字。
7. **组织映射不确定**：WMS 的 Company/Facility/Work Area/Team 与 HCM 的 Legal Employer/Department/Location/Cost Center 之间没有公开的标准映射；需要项目级设计。

---

## 11. 参考来源

1. [Oracle Workforce Management Cloud WFM User Guide, Release 26B（目录与各章）](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/toc.htm)
2. [26B — Types of Activities](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/types-of-activities.html)
3. [26B — Work Area Activities](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/work-area-activities.html)
4. [26B — Goals for WMS Activities](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/goals-for-system-activities.html)
5. [26B — Goals for Non-WMS Activities](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/goals-for-vas-activities.html)
6. [26B — Clock Process](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/clock-in-and-out.html)
7. [26B — WMS Activity Data](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/wms-activity-data.html)
8. [26B — Activity Performance Metrics](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/activity-performance-metrics.html)
9. [26B — Employee Performance Metrics](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/employee-performance-metrics.html)
10. [26B — Employee Location Tracking](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/employee-location-tracking.html)
11. [26B — Employee Travel Time](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/employee-travel-time.html)
12. [26B — REST APIs](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/rest-apis.html)
13. [26B — Input Interfaces](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/input-interfaces.html)
14. [26B — Run WMS WFM Interface](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/run-wms-wfm-interface.html)
15. [26B — Shifts](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/shifts.html) / [Dynamic Assignment of Shifts](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/dynamic-assignment-of-shifts.html)
16. [26B — Breaks](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/breaks.html)
17. [Oracle Workforce Management Cloud WFM User Guide, Release 25B（PDF）](https://docs.oracle.com/en/cloud/saas/warehouse-management/25b/owmwf/wfm-user-guide.pdf)
18. [Oracle Fusion Cloud Workforce Management — 产品页](https://www.oracle.com/human-capital-management/workforce-management/)
19. [Oracle Fusion Cloud Workforce Management — Solution Overview（PDF）](https://www.oracle.com/a/ocom/docs/applications/hcm/oracle-workforce-management-solution-overview.pdf)
20. [Oracle Time and Labor — Datasheet（2026）](https://www.oracle.com/a/ocom/docs/applications/human-capital-management/time-and-labor-ds.pdf)
21. [Oracle Fusion Cloud HR — Implementing Time and Labor: Overview](https://docs.oracle.com/en/cloud/saas/human-resources/faitl/overview-of-implementing-time-and-labor.html)
22. [Oracle Workforce Scheduling — Datasheet](https://www.oracle.com/a/ocom/docs/applications/hcm/workforce-scheduling.pdf)
23. [Oracle Workforce Labor Optimization — Datasheet](https://www.oracle.com/anz/a/ocom/docs/applications/hcm/workforce-labor-optimization.pdf)
24. [Oracle Fusion Cloud HR — Implementing Absence Management 23D（PDF）](https://docs.oracle.com/en/cloud/saas/human-resources/23d/faiam/implementing-absence-management.pdf)
25. [Oracle Warehouse Management User's Guide — Labor Standards（跨版本参考）](https://docs.oracle.com/cd/E18727_01/doc.121/e13433/T211976T457707.htm)
26. [Oracle Warehouse Management Implementation Guide — Defining Labor Standards（跨版本参考）](https://docs.oracle.com/cd/E26401_01/doc.122/e48828/T210618T457750.htm)
27. [Oracle HCM 26C Readiness — Manage Workforce Schedules for Line Manager](http://docs.oracle.com/en/cloud/saas/readiness/hcm/26c/wosc-26c/26C-workforce-scheduling-wn-f49790.htm)
28. [nexinfo — Oracle Fusion Cloud Warehouse Workforce Management 26B: Redwood Metrics, Clock Records and Smarter Labor Visibility（二手资料）](https://nexinfo.com/resources/blog/oracle-fusion-cloud-warehouse-workforce-management-26b-redwood-metrics-clock-records-and-smarter-labor-visibility/)
29. [Oracle Workforce Management — 中文产品页](https://www.oracle.com/cn/human-capital-management/workforce-management/)