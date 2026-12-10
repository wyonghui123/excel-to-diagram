# Oracle Fusion 考勤深研：Absence / Time & Labor / Scheduling

> 研究对象：Oracle Fusion Cloud HCM 的考勤相关产品族——Absence Management、Time and Labor、Workforce Scheduling（含 Workforce Labor Optimization 的边界）。
> 资料基准：Oracle Fusion Cloud HCM 官方文档 25B/26B/26C Readiness、Oracle Help Center 实施指南与产品数据手册。
> 说明：本文区分「官方文档事实」「官方产品表述」与「分析建议」；无法从公开文档确认的内容统一标注 **待核实**，并在 §10 汇总。

---

## 0. 结论先行

1. **Fusion 的“考勤”不是一个模块，而是三套对象模型**：Absence 管“休假额度与缺勤记录”，Time & Labor 管“工时采集与规则计算”，Scheduling 管“班次与需求覆盖”。三者通过 Worker / Assignment / Calendar 共享主数据，但状态机彼此独立。
2. **主数据链是 `Person → Employment → Assignment`**，考勤记录一律挂在 assignment 上，而不是 person。多任职、多岗位、多成本中心的工时因此可以并行存在。
3. **Absence 的核心是“计划 + 应计 + 余额”**：缺勤类型决定怎么请，计划决定给多少、怎么累积、能不能结转，余额是派生结果而不是可随手改的数字。
4. **Time & Labor 的核心是“规则链”**：录入 → entry rules 校验 → calculation rules 计算 → 消费方校验 → 转移。**没有经过规则链的工时不能支付**。
5. **Scheduling 的核心是“需求 × 合规 × 员工意愿”**：先有需求和合规约束，才有班次；员工自助换班是在约束内做匹配，不是自由改班。
6. **薪资集成靠两个开关**：工时侧通过 time consumer set 选择薪资/项目成本；假期侧通过缺勤计划上的支付转移开关绑定薪资元素。
7. **中国本地化没有开箱模板**：综合工时/不定时工时、法定节假日、年假梯度都需要配置实现；社保与个税属于 Payroll for China，不进入考勤规则。
8. **对本平台的启示**：不要复制 Fusion 的全部对象，先建 `absence_type / absence_plan / accrual / balance / absence_request` 与“考勤工时 + 规则结果”，并复用已有 `shift` / `employee_shift_assignment`。

---

## 1. 产品边界与数据流

### 1.1 三个产品的分工

| 产品 | 回答的问题 | 核心对象 | 主要输出 |
|---|---|---|---|
| Absence Management | 员工请什么假、还有多少额度、是否带薪 | absence type / plan / accrual / balance / request | 缺勤记录、余额、支付输入 |
| Time and Labor | 员工上了多少工时、算不算加班、能不能支付 | time card / time entry / rule / time consumer | 已计算工时、premium、成本分配 |
| Workforce Scheduling | 该排多少人、谁上哪个班、能否换班 | schedule / shift / labor demand / open shift | 排班表、覆盖缺口、合规告警 |

### 1.2 端到端数据流

```text
业务量 / 需求预测（Labor Optimization）
  → 排班（Scheduling：班次、需求覆盖、合规、自助换班）
  → 工时采集（Time Card / Web Clock / 考勤设备 / 日历）
  → 录入校验（Time Entry Rules）
  → 工时计算（Calculation Rules：加班、倍率、跨夜班）
  → 消费方校验（Time Consumer Validation：薪资 / 项目成本）
  → 转移（Transfer）
  → 薪资 / 成本 / 总账
  ↘ 缺勤（Absence：申请 → 审批 → 余额扣减 → 支付元素）
```

关键点：**排班是“计划”，工时是“实际”，缺勤是“不在岗”**。三者最终在薪资周期汇合，但任一方都不能直接改写另一方的事实。

### 1.3 与相邻模块的边界

| 相邻能力 | 归属 | 与考勤的关系 |
|---|---|---|
| 组织 / 职位 / 任职 | Core HR | 考勤记录的宿主 |
| 日历 / 公共假日 | Core HR / 日历 | 计算工作日、节假日倍率的输入 |
| 薪资元素 / 工资项 | Payroll | 考勤结果的消费方 |
| 项目成本 | Projects / Costing | 工时成本的另一消费方 |
| 健康与安全 | Workforce Health and Safety | 缺勤与工伤事件的关联，不改变考勤规则 |

---

## 2. Absence Management：对象模型

### 2.1 对象链

```text
Absence Type ──< Absence Reason
      │
      ├── Absence Plan（Accrual / Qualification / Compensatory / No Entitlement）
      │        ├── Eligibility Profile（谁有资格）
      │        ├── Accrual Term / Frequency / Ceiling / Carryover
      │        └── Accrual Band（按工龄 / 职级给不同额度）
      │
      ├── Absence Record（一次请假：起止、时长、状态）
      │        └── Absence Certification（证明要求与处理）
      │
      └── Balance（派生：授予 − 使用 − 过期 + 调整）
```

### 2.2 缺勤类型（Absence Type）

| 属性 | 作用 |
|---|---|
| 类型 / 原因 / 分类 | 决定显示、审批路由、是否计入额度 |
| 计量单位 | 天 / 小时；与计划单位不一致时需换算公式 |
| 日期与时长规则 | 是否允许半天、是否按工作日扣、是否允许跨期 |
| 是否带薪 | 决定是否产生支付元素 |
| 证明要求 | 何时触发 certification |

**官方规则**：用某个计划排缺勤时，计划的计量单位必须与缺勤类型一致；不一致时可在缺勤类型上配置换算公式。

### 2.3 计划类型

| 计划 | 适用场景 | 额度来源 |
|---|---|---|
| Accrual Plan | 年假、病假等按周期累积 | 按 frequency 周期性授予 |
| Qualification Plan | 产假、育儿假等按事件授予 | 满足资格事件时一次性给额 |
| Compensatory Plan | 加班调休 | 加班事实转换 |
| No Entitlement Plan | 无薪假、事假 | 不设额度，只记录 |
| Donation Plan | 员工互赠 PTO | 捐赠规则与审批 |

### 2.4 应计（Accrual）关键参数

| 参数 | 说明 | 常见配置 |
|---|---|---|
| Accrual Term | 累积周期 | 日历年 / 周年 / 缺勤期间 |
| Accrual Frequency | 授予频率 | 每月 / 每薪资期 / 每两周 |
| Ceiling | 余额上限 | 例如年假最多累计 20 天 |
| Carryover | 跨期结转 | 结转上限、失效日期 |
| Negative Balance | 是否允许负余额 | 允许预支或禁止 |
| Accrual Band | 分档授予 | 按工龄 5/10/15 天 |
| Proration | 入职/离职当年折算 | 按服务天数比例 |

### 2.5 余额（Balance）

- 余额不是一张手工维护的表，而是 **授予 + 消费 + 调整 + 过期** 的派生结果。
- 后台作业负责重算：`Calculate Accruals and Balances`、`Update Accrual Plan Enrollments`、`Withdraw Accruals and Balances`。
- 余额查询要区分“截至当前”和“截至某薪资期”，否则会出现审批时够、发薪时不够的偏差。

### 2.6 缺勤记录与证明

- 一条 absence record 表达“某 assignment 在某时间段不在岗”，状态通常为：草稿 → 已提交 → 已批准 → 已取消 / 已撤回。
- 证明（certification）是独立子对象：定义触发条件（如病假超过 3 天）、提交期限、处理动作（提醒 / 自动关闭 / 转人工）。
- 官方后台流程包括 `Evaluate Absences`、`Evaluate Certification Updates`、`Generate Daily Breakdown of Absence Details`。

---

## 3. Time & Labor：对象模型与规则链

### 3.1 处理链

```text
时间录入（Time Card / Calendar / Web Clock / 第三方设备 / 导入）
  → Time Entry Rules（格式、必填、重复、时间窗校验）
  → Calculation Rules（工时计算：正常 / 加班 / 倍率 / 跨夜班）
  → Time Consumer Validation（薪资 / 项目成本消费方校验）
  → Time Consumer Administrator（转移 / 重试 / 错误处理）
```

### 3.2 核心对象

| 对象 | 作用 |
|---|---|
| Work Schedule | 工作日模式、起止时间、休息 |
| Workday Definition | 一天从几点开始（跨夜班关键） |
| Time Card | 一个薪资周期的工时容器，按布局与模板呈现 |
| Time Entry | 一条工时事实（punch / duration / exception / positive） |
| Time Attribute | 工时属性（如夜班、危险作业、地点） |
| Time Consumer Set | 消费方集合（Global Payroll / Project Costing / PEX 等） |
| Time Category | 工时分类，用于规则与报表 |
| Payroll Time Type | 传给薪资的工时类型（正常/加班/休假） |

### 3.3 录入类型

| 类型 | 语义 | 典型场景 |
|---|---|---|
| Punch | 打卡上下班 | 一线员工、Web Clock |
| Duration | 直接填时长 | 办公室员工 |
| Exception | 只填异常（迟到/早退/缺卡） | 固定班制 |
| Positive | 只记录有工时的时间段 | 按项目/工单报工 |

支撑能力：员工与 contingent worker、多 assignment、多岗位、多地点、多成本中心。

### 3.4 加班与倍率

- 按日阈值、按周阈值分别判断，可叠加。
- 倍率按时间属性、节假日、休息日、夜班区分。
- 跨夜班依赖 **workday definition**：把“一天”定义为从某时开始，跨零点的班次才不会被拆成两天。
- 计算结果在提交前可在线预览，审批可只审异常。

### 3.5 Web Clock 与设备

- Web Clock 支持基于位置的 geofencing 和/或 IP allowlisting。
- 打卡事件同样走规则校验，不只是记录时间戳。
- 支持 attestation（如餐休/休息合规确认），以及迟到、早退、临时缺勤的违规积分。

### 3.6 审批

- 支持多审批人、按 assignment / 项目 / 成本中心路由。
- 可配置“只审异常”，正常工时自动通过。
- 支持汇总批量审批，减少主管操作量。

---

## 4. Workforce Scheduling

### 4.1 能力面

| 能力 | 说明 |
|---|---|
| 排班粒度 | 15 / 30 / 60 分钟增量 |
| 约束 | 需求覆盖、FTE 工时、人工预算、技能要求 |
| 合规 | 认证要求、最小/最大工时、疲劳管理、资历公平、劳动法/工会规则 |
| 开放班次 | 为缺口推荐 best-fit workers，可附激励 |
| 员工自助 | 偏好班次、释放班次、与合格同事换班、认领/竞标 |
| 任务管理 | 到岗后看到任务与优先级，实时跟踪完成 |
| 排班情绪 | 来自 Time and Labor 的 sentiment，用于减少倦怠 |

### 4.2 与 Labor Optimization 的边界

- **Scheduling** 回答“怎么排班”：在给定需求下生成班次、处理换班与合规。
- **Labor Optimization** 回答“该排多少人”：导入业务量（如患者数、订单量），按区间预测人力需求。
- 自建平台应先做 Scheduling 的“班次 + 合规 + 换班”，需求预测放到 Phase C。

### 4.3 排班与工时的衔接

- 排班是计划工时，Time Card 可默认带出排班时段，员工只需确认或调整。
- 实际与计划的差异（迟到、早退、加班）进入异常处理，不直接覆盖排班。
- 排班合规校验发生在“发布前”，工时合规校验发生在“提交后”，两者不能互相替代。

---

## 5. 与 Payroll / 成本的集成

### 5.1 工时侧

| 步骤 | 说明 |
|---|---|
| 选择消费方 | Time Consumer Set 指定 Global Payroll / Project Costing / PEX |
| 映射工时类型 | Payroll Time Type 把正常/加班/休假映射为工资项 |
| 校验 | Time Consumer Validation 检查必填属性、成本中心、项目 |
| 转移 | 只有 Approved 的工时才能转移；失败可重试 |
| 回执 | 消费方返回成功/失败，失败进入错误处理队列 |

### 5.2 假期侧

- 缺勤计划上勾选“Transfer absence payment information”，并绑定 absence element。
- 缺勤记录审批通过后，支付信息随薪资周期进入 Payroll。
- 无薪假不产生支付元素，但仍影响出勤与考勤统计。

### 5.3 成本分配

- 工时可按 assignment、项目、成本中心拆分。
- 项目成本与薪资成本是两条消费链，同一小时可以同时进入两者，但金额口径不同。
- **待核实**：Fusion 是否存在独立的 “payroll time definition” 对象；公开文档中更常见的是 payroll time type / time attribute 的组合。

---

## 6. 中国本地化配置要点

| 场景 | 配置方式 | 注意 |
|---|---|---|
| 标准工时 | 默认工作日历 + 固定班次 | 基础配置 |
| 综合计算工时 | 以周期（周/月/季/年）为 accrual/计算窗口，按周期总工时判断加班 | 无专用模板，需配置实现 |
| 不定时工时 | 不按标准加班规则计算，仅记录出勤 | 需在工时制度层打标 |
| 法定节假日 | Manage Calendar Events + 中国地理树 | 节假日倍率依赖时间属性 |
| 年假 5/10/15 天 | Accrual Band（按工龄）+ 单位换算 + 结转规则 | 入职当年按比例折算 |
| 病假 | Qualification / No Entitlement Plan + 证明要求 | 病假工资口径由薪资侧决定 |
| 婚丧假 / 产假 | Qualification Plan（按事件授予） | 与法定天数对齐 |
| 社保 / 个税 | Payroll for China | **不进入考勤规则** |
| 加班倍率 | 按工作日/休息日/法定节假日配置 | 预置值需按版本核实 |

**待核实**：中国法定节假日日历是否随版本预置、加班倍率是否有开箱默认值。

---

## 7. 实施陷阱

1. **把余额当可写字段**：直接改余额会导致与应计作业冲突；正确做法是写调整事实。
2. **忽略 workday definition**：跨夜班被拆成两天，加班与出勤统计全错。
3. **用排班代替工时**：排班是计划，不能直接支付；必须经过 Time Card 与规则链。
4. **计量单位不一致**：缺勤类型按天、计划按小时，未配换算会直接报错或算错。
5. **审批后才校验余额**：应在提交时预校验，避免审批通过却无法扣减。
6. **把法定节假日当普通休息日**：倍率与调休规则不同。
7. **工时转移前未审批**：未 Approved 的工时进入薪资会造成返工。
8. **多任职未区分 assignment**：同一人多岗位工时混在一起，成本无法归集。
9. **证明要求后置**：病假证明未在期限内提交，缺少自动关闭/提醒会留下脏数据。
10. **用考勤工时覆盖项目工时**：两套口径混用，项目成本失真。

---

## 8. REST 资源与集成面

> 以下资源名来自公开 REST 文档与实施经验，**部分未在官方文档中逐一确认**，接入前需在目标环境用 `/hcmRestApi/resources/latest/` 元数据核实。

| 资源 | 用途 | 确信度 |
|---|---|---|
| `absenceTypesLOV` | 缺勤类型列表 | 较高 |
| `absencePlansLOV` | 假期计划列表 | 较高 |
| `absences` | 缺勤记录 CRUD | 较高 |
| `planBalances` | 假期余额查询 | 较高 |
| `availabilityPatterns` | 可用性模式（排班偏好） | 中 |
| `timeCardsLOV` | 工时卡列表 | 中 |
| `timeEntries` | 工时条目 | 中 |
| `timeRecordGroups/{id}/child/timeRecords` | 工时记录组下的记录 | 中 |
| `timeAttributes` | 工时属性 | 中 |
| `payrollTimeTypes` | 薪资工时类型 | 中 |
| `workSchedules` | 工作日程 | **待核实** |
| `timeConsumers` | 消费方配置 | **待核实** |

集成建议：
- 写入类接口优先走“申请/记录”资源，不要直接改余额；
- 读取类接口用于对账，不作为规则计算依据；
- 大批量导入走批处理作业，避免逐条 REST 调用。

---

## 9. 对本平台的设计启示（分析建议）

### 9.1 对象拆分建议

```text
absence_type ──< absence_reason
      │
      ├── absence_plan ──< accrual_rule ──< accrual_band
      │        └── eligibility_profile
      │
      ├── absence_request（申请/审批）
      │        └── absence_certification
      │
      └── leave_ledger（授予/消费/调整/过期事实）
               └── 余额 = 派生视图，不落可写汇总

attendance_time_entry（考勤工时，独立于项目 time_entry）
      ├── time_entry_rule（校验）
      ├── calculation_result（加班/倍率/跨夜班）
      └── payroll_input（消费方导出）
```

### 9.2 复用既有资产

| 已有对象 | 复用方式 |
|---|---|
| `shift` / `calendar_shift` | 班次模板与日历班次，不新建 |
| `employee_shift_assignment` | 人员排班关系，补“开放班次/换班”子对象 |
| `time_entry` | 保持项目成本口径，不与考勤工时合并 |
| `timesheet` | 保持外部用工结算口径 |
| `person_document` | 病假证明、审批附件 |
| 审批流 / 事件总线 | 请假审批、状态变更外发 |

### 9.3 设计原则

1. **日期为权威、状态为派生**：余额、过期、有效状态读时计算，不写缓存状态列。
2. **事实与规则分离**：`leave_ledger` 只记事实，规则在服务层版本化配置。
3. **单一入口**：请假、撤回、审批、调整都经同一个 service，禁止旁路写表。
4. **口径隔离**：项目工时、外部用工工时、考勤工时三套表，不共享状态机。
5. **先做固定月薪员工**：小时工/计件工规则复杂，放到 Phase A 之后。

---

## 10. 未证实项与资料缺口

| # | 事项 | 状态 |
|---|---|---|
| 1 | 是否存在独立 “payroll time definition” 对象 | **未证实**（更可能是 payroll time type + time attribute） |
| 2 | `workSchedules` / `timeConsumers` REST 资源名 | **待核实** |
| 3 | 中国法定节假日日历是否预置 | **待核实** |
| 4 | 中国加班倍率是否有开箱默认值 | **待核实** |
| 5 | 综合工时/不定时工时是否有专用模板 | 倾向“无”，需配置 |
| 6 | Web Clock geofencing 的具体精度与合规要求 | 官方仅描述能力，未给数值 |
| 7 | Accrual Band 是否支持表达式（非枚举） | **待核实** |
| 8 | 余额并发扣减的事务语义 | 公开文档未描述 |

---

## 11. 参考来源

1. Oracle Fusion Cloud HCM — Absence Management, *Implementing Absence Management*（25B/26B），Oracle Help Center.
2. Oracle Fusion Cloud HCM — Time and Labor, *Implementing Time and Labor*（25B/26B），Oracle Help Center.
3. Oracle Fusion Cloud HCM — Workforce Scheduling, *Implementing Workforce Scheduling*，Oracle Help Center.
4. Oracle Fusion Cloud HCM — *Using Workforce Schedules*，Oracle Help Center.
5. Oracle Fusion Cloud HCM — *Oracle HCM Cloud REST API*，`/hcmRestApi/resources/latest/`。
6. Oracle HCM Cloud 26C Readiness（Workforce Scheduling 权限 `ORA_HTS_MANAGE_WORKFORCE_SCHEDULE_BY_LINE_MANAGER` 等）。
7. [Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md) §6（HCM 产品家族与对象链）。
8. [Oracle Fusion HCM 与 Workday HCM 对比研究](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)。