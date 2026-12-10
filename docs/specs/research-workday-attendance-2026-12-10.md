# Workday 考勤深研：Time Tracking / Absence / Scheduling

> v1.0 · 2026-12-10 · 性质：**研究文档（非实现规格）**
> 状态：公开资料层面完成，未做租户 hands-on 验证
> 上游：
> - [Workday 劳动力管理研究报告](research-workday-workforce-management-2026-12-05.md)（产品族全景，本文是其考勤域的深挖）
> - [Oracle Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)（对照基线）
> - [HCM 后续模块路线图](roadmap-hcm-2026-12-10.md)（Phase A 考勤与假期）
> 范围：Workday Time Tracking、Absence Management / Time Off、Workforce Scheduling 的对象模型、规则链、薪资衔接与本地化。
> 非范围：Workday Payroll 计税算法、Labor Optimization 的预测算法与求解器、VNDLY 外部用工、定价与许可。
> 口径：区分「官方文档事实」「官方产品表述」「分析判断」；无法从公开资料确认的内容标注 **待核实**，并在 §9 汇总。

---

## 0. 结论先行

1. **Workday 的“考勤”是四个产品的组合**：Time Tracking（工时）、Absence Management（缺勤/假期）、Workforce Scheduling（排班）、Labor Optimization（需求预测）。四者共用 `Worker / Position / Job / Location / Cost Center / Worktag` 一套主数据，不存在考勤侧独立的人事 ID。
2. **时间域的核心抽象是“上报事实 → 计算事实”两层**：员工或设备产生 `Time Block`，规则引擎产出 `Calculated Time Block`（加班、津贴、班次差异、保证工时、覆盖费率）。**下游薪资只读计算后时间块，不重新解释原始打卡**。
3. **规则引擎按“组 + 生效日期 + 优先级”组织**：`Time Calculation Group` 承载一组 `Time Calculation`，按资格匹配到人；支持生效日期快照、计算优先级、动态日期范围、每日资格重算、跨午夜/跨周切分（day breaker / week breaker）。
4. **取整是参数化的断点规则**，不是四舍五入：例如 3 分钟标记配 1 分钟断点、5 分钟标记配 2 分钟断点；上报时间 ≤ 断点向下取整，> 断点向上取整；时长与计算量保留 6 位小数。
5. **缺勤域是“账户 + 事件”双层的账户体系**：`Time Off Plan` 是账户（余额、应计、结转），`Leave Type` 是法律/政策类型（FMLA、jury duty 等），`Time Off Request` 与 `Leave of Absence (LOA)` 是事件；一次 LOA 可级联多个 leave type，但余额仍落在 plan 上。
6. **缺勤到薪资是“自动生成”而非“集成”**：Workday 用 ACRC（Absence Component Related Calculations）把缺勤转成薪资计算输入；leave type 上配置 payroll effect；第三方薪资走 Payroll Interface / PECI，输出 `Time_Off_Earnings_and_Deductions`。
7. **排班是“需求—供给—合规”三方约束**：需求预测（销售历史、客流、交易量，官网另列天气与本地事件）→ Labor Demand → 自动排班 → 合规校验 → 发布 → 开放班次/换班 → 计划与实际对账；`Schedule Score` 用一致性、覆盖率、人力成本、偏好班次/周工时四个维度量化排班质量。
8. **中国本地化不能依赖 Workday Payroll**：Workday Payroll 官方覆盖 AU/CA/FR/UK/US，中国需第三方薪资连接器；China Employment Requirements 支持户口、人事档案、按累计工龄（Edit Service Dates）计算年假，可支撑年假梯度，但综合工时、法定节假日日历未见产品级本地化说明。
9. **与 Fusion 的最大差异在“事实分层”与“缺勤支付路径”**：Fusion 是三套对象模型（Absence / T&L / Scheduling）+ 缺勤计划上的支付转移开关；Workday 是同一 Worker 下的时间派生层 + ACRC 自动生成薪资输入。
10. **对本平台的启示**：先落 `absence_type / absence_plan / accrual / leave_ledger / absence_request` 与「考勤工时事实 + 计算事实」两层，复用既有 `shift` / `employee_shift_assignment`，把“计算后工时”作为薪资唯一交接物。

---

## 1. 产品边界与数据流

### 1.1 四个产品的分工

| 产品 | 回答的问题 | 核心对象 | 主要输出 |
|---|---|---|---|
| Time Tracking | 谁在什么时间工作、工时是否合规、该付多少 | time block / calculated time block / time calculation group / accumulator | 计算后工时、premium、异常与合规证据 |
| Absence Management | 谁休了什么假、余额是否足够、资格是否满足 | time off plan / leave type / accrual / request / LOA | 缺勤记录、余额、薪资输入（ACRC） |
| Workforce Scheduling | 每个班次需要谁、谁可以上、是否合规 | shift / schedule / open shift / swap / labor demand | 排班表、覆盖缺口、合规告警 |
| Labor Optimization | 该排多少人、需求与排班差在哪 | labor demand / 需求预测 | 按时间与资质的人力需求、差异分析 |

### 1.2 端到端数据流

```text
需求预测（销售历史 / 客流 / 交易量 / 天气 / 本地事件）
  → Labor Demand（按时间 + 资质）
  → Scheduling（班次、需求覆盖、合规、开放班次、换班）
  → Time Tracking 采集（Time worklet / Enter My Time / Kiosk / 外部考勤机）
  → Time Entry Validation / Restriction（校验与限制）
  → Time Calculation Group（生效日期 + 优先级 + 累加器）
  → Calculated Time Block（派生事实）
  → Workday Payroll / 第三方薪资 / 项目成本
  ↘ Absence（Request / LOA → 资格与余额校验 → 审批 → 扣减/应计 → ACRC → 薪资）
```

关键点：**排班是计划，Time Block 是实际上报，Calculated Time Block 是规则结果，缺勤是“不在岗”**。四者在薪资周期汇合，但任何一层都不能直接改写另一层的事实。

### 1.3 与相邻模块的边界

| 相邻能力 | 归属 | 与考勤的关系 |
|---|---|---|
| Worker / Position / Job / Location | HCM | 考勤记录的宿主与成本维度 |
| Work Schedule Calendar / Period Schedule | Time Tracking | 工作日模式、薪资周期、应计周期的共同输入 |
| Payroll | Workday Payroll | 计算后工时与 ACRC 的消费方 |
| Projects / PSA | Projects | 项目工时与项目成本的另一条消费链 |
| 仓储/制造标准工时 | **不在 Workday 范围** | 由 Oracle WMS WFM、SAP EWM LM 等覆盖 |

---

## 2. Time Tracking：对象模型与规则链

### 2.1 处理链

```text
录入（手工 / 排班生成 / 上周填充 / 设备打卡 / 接口导入）
  → Time Entry Validation（提示/警告/阻止）
  → Time Entry Restriction（录入限制：时间窗、地点、角色）
  → Time Calculation Group（按资格匹配，生效日期快照 + 优先级）
  → Calculated Time Block（可能拆分/生成多条，带计算标签）
  → 审批 / 异常处理 / Time Attestation
  → Payroll / 项目成本 / 排班 / 外部系统
```

### 2.2 核心对象

| 对象 | 含义 | 关键点 |
|---|---|---|
| **Time Block** | 一段被上报的工作时间（起止、时间类型、地点、成本维度） | 可由排班生成、手工录入、Kiosk/移动端打卡或接口导入 |
| **Calculated Time Block** | 规则计算后的派生时间块（加班、津贴、班次差异、保证工时等） | 薪资与成本的唯一交接物 |
| **Time Calculation Group** | 一组计算规则的容器，按资格匹配到 Worker | 支持生效日期与多个生效日期快照 |
| **Time Calculation** | 单条规则（条件 + 结果 + 优先级） | 支持动态日期范围、临时中间结果、跨午夜/跨周 |
| **Time Accumulator** | 按期间累计工时/加班/特殊工时 | 阈值判断与合规的基础 |
| **Time Entry Template** | 录入模板（默认数量、成本维度、生效日期） | 从排班生成、从上周填充 |
| **Time Entry Validation** | 录入校验（提示/警告/阻止提交） | 批量审批时可定位问题 |
| **Time Entry Restriction** | 录入限制（时间窗、地点、防早到等） | 与校验分离，限制是“不允许”，校验是“提示” |
| **Period Schedule** | 期间日历（薪资周期、计算周期） | 同时服务时间计算与缺勤应计 |
| **Work Schedule Calendar** | 工作日程日历（常规/弹性、日/周起点） | 可批量分配、按规则自动分配 |
| **Attendance / Point** | 出勤事件与出勤积分 | 迟到、早退、缺勤累计可用于缺勤政策 |

### 2.3 计算规则能力

官方能力页覆盖的计算场景：

| 规则族 | 内容 |
|---|---|
| 加班 | 日阈值、周阈值、参考期内累计阈值；按“排班外时间”打加班标记 |
| 倍率与差异 | 假日工资、班次差异、覆盖费率（override rate） |
| 保证工时 | guaranteed hours，按排班/合同保证最低支付 |
| 时间边界 | 工作日/工作周从几点开始；跨午夜、跨周自动切分 |
| 休息与用餐 | 用餐/休息规则与校验；错过用餐/休息可产生工资罚金 |
| 缺勤联动 | `time in lieu` 计入缺勤应计 |
| 重算 | 计算优先级、临时中间结果、每日资格重算、历史快照复现 |

> 分析判断：Workday 把“加班结果”写成新的 calculated time block，而不是回写原始 time block。好处是原始事实不可变、重算可审计；代价是数据量增加、需要明确“哪条派生块被下游消费”的追踪关系。

### 2.4 取整与精度

- 每个 In/Out 时间取整到最近取整标记；
- 上报时间 **≤ 断点 → 向下取整**，**> 断点 → 向上取整**；
- 常见组合：3 分钟标记（1 分钟断点）、5 分钟标记（2 分钟断点）、6 分钟标记等；
- 时间块时长与计算数量保留 **6 位小数**。

> 启示：取整必须做成规则参数（标记 + 断点），不能写成全局常量，否则跨地区、跨工会合同无法落地。

### 2.5 录入渠道与校验

| 渠道 | 说明 |
|---|---|
| Time worklet / Enter My Time | 桌面端打卡与录时 |
| 高容量录入网格 | HR/主管批量录入与批量审批 |
| Time Kiosk | iPad / Android 平板公共打卡终端 |
| 移动端 | 打卡、审批、查看排班；支持 geofencing |
| 外部考勤机 | 通过 web service 导入打卡事件 |

校验与合规能力：

- **Geofencing**：按排班地点设置地理围栏，官方建议半径 ≥100 米；可设“班次开始前 10 分钟”才允许打卡；
- **Attestation**：要求员工确认餐休/班次结束等事实，形成可审计证据；
- **防早到**：在班次开始前过长时间不允许打卡（可配置）；
- **审计**：记录谁在何时修改了哪条时间记录。

> **待核实**：Workday 侧是否支持 IP allowlisting 作为打卡限制手段——公开文档未找到，现有资料只确认 geofencing 与 SSO/条件访问。

### 2.6 审批与异常

- 支持单人/批量审批、按项目与非项目时间批量审批、审批时查看排班；
- 可配置“只审异常”，正常工时自动通过；
- AI 时间异常检测在薪资周期结束前提示差异，验证告警可在同一页面处理；
- 为已批准休假的员工生成时间块时自动排除。

### 2.7 状态机（分析抽象）

| 对象 | 状态序列 |
|---|---|
| Time Block | 草稿/上报 → 待校验 → 待审批 → 已批准 → 已计算 → 已送薪 |
| Calculated Time Block | 已生成 → 已审批 → 已消费（薪资/成本） → 已回执 |
| Time Off Request | 草稿 → 待审批 → 已批准 → 已扣减（可取消/更正） |
| Leave of Absence | 申请 → 资格校验 → 批准 → 进行中 → 返回/结束（可级联迁移） |
| Shift | 需求 → 草稿 → 已排 → 已发布 → 已认领/已换班 → 已完成/缺勤 |

> 上表是分析抽象，不是 Workday 官方枚举；实际状态以租户业务流程配置为准。

---

## 3. Absence Management / Time Off：对象模型

### 3.1 对象链

```text
Time Off Plan（账户：余额、应计、结转、资格）
      ├── Period Schedule / Balance Period（余额区间）
      ├── Accrual（按周期 / 按工时 / 按比例）
      ├── Carryover Limit（结转上限 + 到期日）
      └── Eligibility Rule（谁有资格）

Leave Type（法律/政策类型：FMLA、jury duty、病假、年假…）
      ├── 单位（天/小时）
      ├── 是否跟踪余额 / 是否 position-based
      ├── 资格与校验
      └── Payroll Effect（是否产生薪资影响）

Time Off Request（一次请假，可跨午夜、跨多个 plan）
Leave of Absence（长假实例，可级联多个 leave type）
Related / Linked Absence（相似类型分组与迁移）
```

### 3.2 三层拆分

| 层 | 对象 | 职责 |
|---|---|---|
| 账户层 | Time Off Plan | 余额、应计、结转、资格；一个员工可同时属于多个 plan |
| 政策层 | Leave Type | 休假族、单位、资格、是否带薪、是否按职位跟踪 |
| 事件层 | Request / LOA | 一次缺勤事实、审批、扣减/回冲 |

> 关键设计：**余额不是可写字段，而是账户层的事实派生结果**。这一点与 Fusion 的 balance 语义一致，但 Workday 把“法律类型”和“账户”明确拆成两层，更利于一个 LOA 级联多个 leave type。

### 3.3 应计与结转参数

| 参数 | 说明 | 常见配置 |
|---|---|---|
| Accrual | 应计规则 | 按周期、按工时、按比例 |
| Period Schedule | 应计/余额周期 | 月、半月、双周、薪资期 |
| Balance Period | 余额查询区间 | 当前、截至某薪资期 |
| Carryover Limit | 结转上限 | 上限 + 到期日；报表可看“面临作废的余额” |
| Eligibility | 资格规则 | 按员工属性、组织、职位、雇佣类型 |
| Proration | 入离职/工作变动折算 | 按比例分摊、批量调整 |
| Buy / Sell | 买假 / 卖回 | 员工自助，受规则与审批约束 |

### 3.4 长假（LOA）

- LOA 支持长时间缺勤、级联多个 leave type，级联休假之间不重叠；
- 每次 LOA 申请至少 1 天；
- 间歇性 time off 可计入 LOA；
- 支持从一种 LOA/time off 迁移到另一种（related / linked absence）；
- 换班/换岗导致已批准假期失效时可自动移除；
- 离职业务流程可把选定 plan 余额清零。

### 3.5 余额语义

- 余额 = 授予 + 应计 − 使用 − 过期 + 调整，是派生结果；
- 余额查询必须区分“截至当前”和“截至某薪资期”，否则会出现审批时够、发薪时不够的偏差；
- 可对特定用户隐藏 plan 余额；
- **待核实**：余额并发扣减的事务语义、跨 plan 抵扣顺序，公开文档未描述。

---

## 4. Workforce Scheduling

### 4.1 能力面

| 能力 | 说明 |
|---|---|
| 排班粒度 | 60 / 30 / 15 分钟增量 |
| 需求预测 | 销售历史、客流、交易量；官网另列天气、本地事件 |
| 自动排班 | 纳入可用性、偏好、技能/资质、预算 |
| 约束与合规 | 需求覆盖、FTE 工时、人工预算、用餐休息、fair workweek、predictive scheduling、加班 |
| 开放班次 | Open Shift Board，只向有资格的员工作展示 |
| 换班/顶班 | Shift Swap / Give Up Shift，带资格校验 |
| 员工偏好 | 时间/地点偏好、可顶班/换班意愿，移动端设置 |
| 排班评分 | Schedule Score：一致性、覆盖率、人力成本、偏好班次/周工时 |
| 批量操作 | 集中批量生成需求、批量生成排班、批量发布 |
| 实时看板 | 经理查看当日劳动力、处理时间异常、临时调整 |

### 4.2 与 Labor Optimization 的边界

- **Scheduling** 回答“怎么排班”：在给定需求下生成班次、处理换班与合规；
- **Labor Optimization** 回答“该排多少人”：导入业务量，按时间 + 资质生成人力需求，并与排班结果做差异分析；
- 自建平台应先做 Scheduling 的“班次 + 合规 + 换班”，需求预测放到后续阶段。

### 4.3 排班与工时的衔接

- 排班可生成 Time Block，员工只需确认或调整；
- 实际与计划的差异（迟到、早退、加班、缺勤）进入异常处理，不直接覆盖排班；
- 排班合规校验发生在“发布前”，工时合规校验发生在“提交后”，两者不能互相替代；
- 已批准休假的员工在生成时间块时自动排除。

---

## 5. 薪资与成本集成

### 5.1 工时侧

| 步骤 | 说明 |
|---|---|
| 生成计算事实 | Time Calculation Group 产出 Calculated Time Block |
| 审批 | 只有 Approved 的工时才能进入薪资 |
| 映射 | 计算块带时间类型/标签，映射为薪资输入（工资项） |
| 消费 | Workday Payroll、第三方薪资、项目/PSA 成本 |
| 回执 | 消费方返回成功/失败，失败进入错误处理 |
| 重算 | 规则快照支持历史重算与审计复现 |

### 5.2 缺勤侧

- 缺勤**不是**通过接口“推给”薪资，而是由 Workday 自动生成 **ACRC（Absence Component Related Calculations）** 作为薪资计算输入；
- `Leave Type` 上配置 **payroll effect**，决定是否带薪、影响哪些工资项；
- 第三方薪资通过 **Payroll Interface / PECI**（Payroll Effective Change Interface）输出 `<peci:Time_Off_Earnings_and_Deductions>`；
- 无薪假不产生支付，但仍影响出勤统计与考勤合规。

> 分析判断：ACRC 的意义是把“缺勤事实 → 薪资影响”的换算收口在 HCM 内部，薪资侧不重新解释休假规则。这一点比 Fusion 的“计划上勾选支付转移 + 绑定 absence element”更自动化，但可配置透明度更低。

### 5.3 成本维度

- 工时可按 `Worker / Position / Location / Cost Center / Worktag / Project` 拆分；
- 项目成本与薪资成本是两条消费链，同一小时可同时进入两者，但金额口径不同；
- 多任职、多岗位、多地点通过同一 Worker 下的不同 assignment/position 表达。

### 5.4 集成技术面

| 方式 | 用途 | 说明 |
|---|---|---|
| SOAP Web Services | 业务对象读写 | Workday 传统主力接口 |
| REST API | 轻量读写 | 覆盖部分资源，能力随版本扩展 |
| RaaS（Report-as-a-Service） | 报表数据输出 | 常用作批量导出 |
| WQL | 只读查询 | Workday Query Language，适合取数 |
| EIB / Studio | 批量导入与集成编排 | 大批量数据与定时任务 |
| Payroll Interface / PECI | 第三方薪资 | 缺勤与工时输出到外部薪资 |

---

## 6. 中国本地化配置要点

| 场景 | Workday 支持方式 | 注意 |
|---|---|---|
| 标准工时 | Work Schedule Calendar + 固定班次 | 基础配置 |
| 综合计算工时 | 以周期为计算窗口，按周期总工时判断加班 | **未见产品级本地化模板**，需配置实现 |
| 不定时工时 | 仅记录出勤，不按标准加班规则 | 需在工时制度层打标 |
| 法定节假日 | 日历 + 假日工资规则 | **待核实**：中国法定节假日日历是否预置 |
| 年假 5/10/15 天 | 按累计工龄（Edit Service Dates）+ accrual 分档 | 官方 China Employment Requirements 有相关说明 |
| 病假 | Leave Type + 资格 + 证明要求 | 病假工资口径由薪资侧决定 |
| 婚丧假 / 产假 | Leave Type（按事件/资格） | 与法定天数对齐 |
| 社保 / 个税 | **不在 Workday Payroll 覆盖范围** | Workday Payroll 仅 AU/CA/FR/UK/US，中国需第三方连接器 |
| 加班倍率 | 按工作日/休息日/法定节假日配置 | **待核实**：是否有开箱默认值 |

> 结论：Workday 在中国可作为“考勤与假期事实层 + 全球主数据”，但**不能作为中国薪资引擎**；落地时必须规划第三方薪资连接器与本地规则配置。

---

## 7. 与 Oracle Fusion 的差异对照

### 7.1 核心差异

| 维度 | Workday | Oracle Fusion | 差异要点 |
|---|---|---|---|
| 产品切分 | Time Tracking / Absence / Scheduling / Labor Optimization | Absence Management / Time and Labor / Workforce Scheduling | 都是多产品，但 Workday 共用一套 Worker 与时间派生层 |
| 时间事实 | Time Block → Calculated Time Block | Time Entry → Calculation Rules → 结果 | 两者都做“原始/派生”分离，Workday 的派生层更显式 |
| 规则组织 | Time Calculation Group + 生效快照 + 优先级 | Calculation Rules + 规则链 | Workday 更强调版本快照与优先级 |
| 取整 | breakpoint rounding，参数化 | 规则可配 | Workday 的断点语义更明确 |
| 缺勤建模 | Plan（账户）+ Leave Type（政策）+ Request/LOA | Absence Type + Plan + Balance | Workday 多一层 leave type，LOA 级联更强 |
| 余额 | 派生 + Balance Period | 派生 + 后台重算作业 | 语义接近 |
| 缺勤→薪资 | ACRC 自动生成 + payroll effect | 计划上支付转移开关 + absence element | Workday 更自动，Fusion 更显式 |
| 排班 | 需求预测 + 自动排班 + 开放班次 + 评分 | Scheduling + Labor Optimization | Workday 的 Schedule Score 更产品化 |
| 中国本地化 | 年假梯度可支撑；薪资不覆盖中国 | 无开箱模板，需配置；Global Payroll 可扩展 | 两者都不能直接当中国薪资引擎 |
| 接口风格 | SOAP 为主 + REST/RaaS/WQL/EIB | REST + HCM Extracts/HDL | Workday 的 SOAP 包袱更重 |

### 7.2 各自最强与最弱

- **Workday 最强**：时间派生层与 ACRC 把“工时/缺勤 → 薪资”收口得很干净；规则快照与优先级适合复杂工会合同；员工侧（Kiosk、geofencing、开放班次、换班）成熟。
- **Workday 最弱**：中国薪资不覆盖；综合工时/法定节假日无产品级本地化；SOAP 接口对自建集成不够友好；Labor Optimization 算法不公开。
- **Fusion 最强**：REST 资源面更现代；Absence Plan 的支付转移配置显式、易审计；Global Payroll 可扩展国家规则。
- **Fusion 最弱**：三套对象模型各自独立，跨域一致性依赖集成；排班产品化程度不如 Workday。

---

## 8. 对本平台的设计启示

### 8.1 对象拆分建议

```text
absence_type ──< absence_reason
      │
      ├── absence_plan ──< accrual_rule ──< accrual_band
      │        ├── eligibility_profile
      │        └── carryover_rule
      │
      ├── absence_request（申请/审批）
      │        └── absence_certification
      │
      └── leave_ledger（授予/消费/调整/过期事实）
               └── 余额 = 派生视图，不落可写汇总

attendance_time_block（考勤上报事实，独立于项目 time_entry）
      ├── time_entry_validation（校验）
      ├── calculated_time_block（加班/倍率/跨夜班/保证工时）
      └── payroll_input（消费方导出）
```

### 8.2 复用既有资产

| 已有对象 | 复用方式 |
|---|---|
| [shift.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shift.yaml) | 班次模板，不新建 |
| [calendar_shift.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/calendar_shift.yaml) | 日历班次，承接排班日历 |
| [employee_shift_assignment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/employee_shift_assignment.yaml) | 人员排班关系，补“开放班次/换班”子对象 |
| [time_entry.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/time_entry.yaml) | 保持项目成本口径，不与考勤工时合并 |
| [timesheet.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/timesheet.yaml) / [timesheet_line.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/timesheet_line.yaml) | 保持外部用工结算口径 |
| `person_document` | 病假证明、审批附件 |
| 审批流 / 事件总线 | 请假审批、状态变更外发 |

### 8.3 设计原则

1. **原始与派生分离**：考勤上报事实不可变，计算结果单独成层，下游只读计算结果。
2. **规则版本化**：所有工时/缺勤规则带 `effective_from / effective_to / priority / snapshot`，历史可复现。
3. **余额为派生**：`leave_ledger` 只记事实，余额读时计算，不落可写汇总列。
4. **口径隔离**：项目工时（`time_entry`）、外部用工（`timesheet`）、考勤工时（payroll input）三套语义不合并。
5. **单一入口**：请假、撤回、审批、调整都经同一个 service，禁止旁路写表。
6. **排班对象复用**：复用 `shift` / `calendar_shift` / `employee_shift_assignment`，不新建并列班次表。

### 8.4 Phase A 落地优先级（结合路线图）

| 顺序 | 内容 | 理由 |
|---|---|---|
| 1 | 假期类型 + 计划 + 应计/结转 + 余额 | 资产相邻、闭环价值最高 |
| 2 | 请假申请 + 审批 + 证明 | 直接接自助门户与审批流 |
| 3 | 考勤工时事实 + 校验 | 区别于项目工时，先做固定月薪员工 |
| 4 | 计算规则（加班/倍率/跨夜班） | 依赖工时事实与班次 |
| 5 | 计算后工时导出（薪资输入） | 先做导出契约，不自研薪税 |
| 6 | 排班增强（开放班次/换班/合规校验） | 依赖 `employee_shift_assignment` |

---

## 9. 未证实项与资料缺口

| # | 事项 | 状态 |
|---|---|---|
| 1 | 打卡的 IP allowlisting | **未找到官方来源**（只确认 geofencing 与 SSO/条件访问） |
| 2 | 中国综合工时、法定节假日日历的产品级本地化 | **未找到官方说明** |
| 3 | `Time_Tracking` / `Absence_Management` SOAP 服务名 | **中确信度**，官方 API 目录需登录，仅有第三方连接器文档佐证 |
| 4 | ACRC 的具体字段与计算口径 | 官方仅说明其作为薪资输入，字段未公开 |
| 5 | Schedule Score 的权重是否可配 | **待核实** |
| 6 | 余额并发扣减与跨 plan 抵扣顺序 | 公开文档未描述 |
| 7 | 15 分钟排班粒度是否为所有租户默认 | 官方客户案例提及，需以配置为准 |
| 8 | Workday Payroll 国家覆盖清单的版本时效 | 官方口径为 AU/CA/FR/UK/US，需按版本核实 |
| 9 | 外部考勤机 web service 的具体协议与字段 | **待核实** |
| 10 | 状态枚举 | 本文状态机为分析抽象，非官方枚举 |

---

## 10. 参考来源

1. Workday, "Reference: Time Tracking Capabilities"（Last Updated 2026-09-04）— https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--time-tracking.html
2. Workday, "Time Tracking Calculation Concepts" — https://doc.workday.com/admin-guide/en-us/human-capital-management/time-tracking/time-calculations/time-tracking-calculation-concepts/dan1370796803135.html
3. Workday, "Period Schedules" — https://doc.workday.com/admin-guide/en-us/human-capital-management/time-tracking/period-schedules/dan1370796796868.html
4. Workday, "Reference: Increments and Rounding for Time Entry" — https://doc.workday.com/admin-guide/en-us/human-capital-management/time-tracking/time-entry-setup/time-entry-setup-basics/hel1412961836698.html
5. Workday, "Time Tracking Basics" — https://doc.workday.com/admin-guide/en-us/human-capital-management/time-tracking/time-tracking-basics/dan1370797662471.html
6. Workday, "Set Up Workday Time Kiosk" — https://doc.workday.com/admin-guide/en-us/human-capital-management/time-tracking/time-kiosk/set-up-workday-time-kiosk.html
7. Workday Education, "Validations and Attestations" — https://doc.workday.com/workday-education/en-us/course-manuals/time-tracking-for-administrators/validations-and-attestations.html
8. Workday, "Reference: Absence Capabilities"（Last Updated 2026-09-18）— https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--reference--absence-capabilities.html
9. Workday, "Set Up Time Off" — https://doc.workday.com/admin-guide/en-us/human-capital-management/absence/time-off/set-up-time-off/dan1370797346658.html
10. Workday, "Buy and Sell Time Off" — https://doc.workday.com/admin-guide/en-us/human-capital-management/absence/buy-and-sell-time-off/two1680036531207.html
11. Workday, "Absence and Payroll" — https://doc.workday.com/admin-guide/en-us/human-capital-management/absence/gev1601980493355.html
12. Workday, "Reference: Scheduling Capabilities"（Last Updated 2025-08-08）— https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--scheduling.html
13. Workday, "Scheduling & Labor Optimization Software" — https://www.workday.com/en-us/products/workforce-management/scheduling.html
14. Workday, "Reference: Labor Optimization Capabilities" — https://doc.workday.com/admin-guide/en-us/workday-feature-descriptions/workday-workforce-management/future--labor-optimization.html
15. Workday, "China Employment Requirements" — https://doc.workday.com/admin-guide/en-us/human-capital-management/country-specific-information-and-reporting/china-employment-requirements/dan1370797431927.html
16. Workday, "Payroll Considerations" — https://doc.workday.com/admin-guide/en-us/payroll/payroll-considerations/dwn1595352231356.html
17. Workday, "SOAP API Reference" — https://community-content.workday.com/en-us/public/products/platform-and-product-extensions/soap-api-reference.html
18. Workday, "Workday Query Language (WQL)" — https://doc.workday.com/admin-guide/en-us/reporting-and-analytics/custom-reports-and-analytics/workday-query-language-wql-/srr1614364076622.html
19. Workday Investor Relations, "Workday Named a Leader in Inaugural 2026 Gartner Magic Quadrant for Workforce Management Technology"（2026-09-17）— https://investor.workday.com/news-and-events/press-releases/news-details/2026/Workday-Named-a-Leader-in-Inaugural-2026-Gartner-Magic-Quadrant-for-Workforce-Management-Technology/default.aspx
20. Workday, "Workforce Management Agent" — https://www.workday.com/en-us/ai-agents/hr/workforce-management.html
21. 本地配套：[Workday 劳动力管理研究报告](research-workday-workforce-management-2026-12-05.md)
22. 本地配套：[Oracle Fusion 考勤深研](research-fusion-attendance-2026-12-10.md)
23. 本地配套：[HCM 后续模块路线图](roadmap-hcm-2026-12-10.md)

---

*本文为公开资料研究，未做租户配置验证；Workday 具体能力以实际版本、SKU 与合同为准。*