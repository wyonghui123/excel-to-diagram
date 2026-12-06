# Oracle Fusion HCM 与 Workday HCM：入转调离的对象模型与流程细化

> 研究日期：2026-12-05
> 研究对象：Oracle Fusion Cloud HCM 与 Workday HCM 在**入职、转正、调动、离职**四条流程上的对象、关系、状态与编排
> 配套阅读：[Oracle Fusion 与 Workday HCM 对比研究报告](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)、[人员模型、组织模型与编制深度分析](research-hcm-person-org-headcount-deep-dive-2026-12-05.md)
> 口径说明：**官方文档事实**来自 docs.oracle.com 与 doc.workday.com；凡属作者推导的结论均标注"分析判断"。两家产品迭代快，动作名称与校验节点需在目标租户内复核。

---

## 引言

入转调离常被当成四张表单，实际上是**同一组对象上的四类状态迁移**。任何一条流程都要回答五个问题：

1. **迁移谁**——自然人、雇佣关系，还是某一条任职？
2. **依据什么**——劳动关系、职位空缺，还是编制余额？
3. **何时生效**——审批完成时，还是某个未来日期？
4. **谁来批**——直线经理、HR、法人主体，还是跨域会签？
5. **迁移后谁要跟着变**——薪酬、考勤、权限、编制、账号、资产？

Oracle 与 Workday 的差异，本质是**把"迁移"这件事放在了哪一层对象上**：

- Oracle 把迁移放在**关系（Work Relationship）**上：跨法人调动＝结束旧关系、新建新关系；转正只是任职上的一段日期；离职是关系的终止[cite:3][cite:5][cite:8]。
- Workday 把迁移放在**业务流程（Business Process）**上：入职是 Hire BP，调动是 Change Job BP，转正是 Manage Probation Period BP，离职是 Termination BP；对象随流程改写，事件可撤销、可更正[cite:17][cite:22][cite:20][cite:26]。

这句话是全文的纲。下面先给对象与关系，再逐条拆流程。

---

## 1. 结论先行

1. **对象层数决定流程写法**：Oracle 是 Person → Work Relationship → Assignment 三层，任何流程都必须声明"改哪一层"[cite:2][cite:3]；Workday 是 Worker → Primary Job（+ Additional Job）两层，流程直接改 Job[cite:31]。

2. **Oracle 的调动分四级，不是一种**：本地 Transfer 只改当前任职；Global Transfer 结束旧关系及全部任职、在新法人重建；Temporary Assignment 是任职级临时变更；Global Temporary Assignment 是关系级挂起＋另建关系[cite:4][cite:5][cite:6][cite:7]。

3. **Oracle 没有独立的"转正"业务流程**：试用期字段在 Assignment（也可由 Position 同步下推），正式动作是 Change Assignment 下的 Start/End Probation Period；结束后只记录动作与原因，未见改变任职/关系状态的官方说明[cite:11][cite:12][cite:16]。

4. **Workday 的试用期挂在 Job 上，且有独立业务流程**：Manage Probation Period 包含 Review 与 End 两个步骤，可自动派发评审任务，也可作为 Termination 的子流程自动结束[cite:19][cite:20][cite:21]。

5. **Workday 的离职是一张分区表单**：Reason / Notice Period / Details / Regrettable / Eligibility / Position Details / Attachments 七段，其中 Close Position 决定职位是否释放[cite:26]。

6. **生效时点两家都"不是审批完成时"**：Oracle 依赖生效日期＋生效序号，离职次日关系失效[cite:8]；Workday 在终止日当日 24:00 后生效，按职位时区计算[cite:26]。

7. **编制释放是流程的副作用，不是流程的目的**：Oracle 结束任职即释放职位占用；Workday 只有勾选 Close Position 才关职位，不勾选则次日回到 Open 可继续招聘[cite:9][cite:26]。

8. **权限回收必须由流程驱动**：Oracle 用 Review User Access 决定终止后是否保留访问[cite:8]；Workday 用安全组与 BP 步骤控制，离职后可 Correct/Reverse 修正[cite:26]。

9. **两家都把"入转调离"拆成"业务事件 + 下游子流程"**：Oracle 用 Journeys/Checklist 承载离场任务[cite:30]，Workday 用 BP 步骤与子流程承载薪酬、福利、职位动作[cite:27]。

10. **自建平台的最优解是"一套对象 + 一个流程引擎 + 一张事件表"**：对象只增不改，流程只写事件，下游只订阅事件（分析判断）。

---

## 2. 对象全景

### 2.1 Oracle：三层人员模型

```text
Person（自然人）
  │  1:N
  └── Work Relationship（雇佣关系，绑定 Legal Employer / 发薪 PSU / 关系类型）
        │  1:N（至少 1 条，且必须 1 条 primary）
        └── Assignment（任职：职位、职务、职级、地点、工时、薪酬、经理）
              ├── Position（职位）── Position Budget（FTE / headcount / hiring status）
              ├── Department / Business Unit / Legal Employer
              └── Manager（汇报关系落在任职上）
```

- **Person** 只描述"这个人"，不描述"他在哪家公司上班"。
- **Work Relationship** 才是雇佣事实：换法人＝换关系，历史天然分段[cite:3]。
- **Assignment** 是排班、薪酬、考勤、权限的实际载体；一个关系下可以有多条任职，但只能有一条 primary[cite:2]。

### 2.2 Workday：两层人员模型

```text
Worker（Employee | Contingent Worker | Pre-hire）
  ├── Primary Job（唯一）
  │     ├── Position（Position Management）或 Job（Job Management）
  │     ├── Supervisory Organization → 汇报树
  │     └── Company / Cost Center / Location / Pay Group
  └── Additional Job（0..N，可跨监督组织与 Company）
```

- **Worker 是唯一主体**，身份与任职合一；Pre-hire 是入职前的过渡态[cite:18]。
- **Primary Job 唯一**，兼任用 Additional Job 表达；法人是 Job 上的 Company 属性，不是独立关系对象[cite:31]。

### 2.3 概念映射

| 概念 | Oracle | Workday | 差异影响 |
|---|---|---|---|
| 自然人 | Person | Worker（含身份） | Oracle 可"有人无任职"；Workday 的 Worker 必有 Job |
| 雇佣关系 | Work Relationship | 无独立对象（Job 上的 Company） | 跨法人历史：Oracle 分段，Workday 连续[cite:3][cite:31] |
| 任职 | Assignment | Job（Primary / Additional） | Oracle 可多条任职共用关系；Workday 用多 Job |
| 职位 | Position（可共享） | Position（PM 模式） | 共享职位与 headcount 语义不同 |
| 编制 | Position 上的 FTE / headcount | Position 数量 + 招聘限制 | Oracle 数值化，Workday 模式化 |
| 流程载体 | 事务动作 + Journeys | Business Process（可撤销/更正） | Workday 流程即对象[cite:17][cite:30] |

---

## 3. 对象清单与关键字段

### 3.1 Oracle 对象

| 对象 | 主键/标识 | 时间字段 | 关键属性 | 状态 |
|---|---|---|---|---|
| Person | person_id | 出生/入职首日 | 姓名、证件、联系方式 | Active / Inactive |
| Work Relationship | work_relationship_id | Start / End Date、Effective Sequence | Legal Employer、关系类型、Primary 标记 | Active / Suspended / Terminated[cite:3] |
| Assignment | assignment_id | Effective Start/End、Effective Sequence | Position、Job、Grade、Location、FTE、Manager、试用期 | Active / Suspended / Ended[cite:2] |
| Position | position_id | Effective Start/End | 职位类型、FTE、Headcount、Hiring Status | Proposed / Approved / Frozen（另有 Active/Inactive） |
| Termination | termination_id | Notification / Termination / Last Work Day | Action、Reason、Recommended for Rehire、Review User Access | Submitted / Approved / Completed[cite:8] |
| Probation | assignment 上的属性 | Probation End Date、Length、UoM | 试用期长度与到期日 | 无独立状态，靠日期判断[cite:11] |

> Oracle 的所有业务对象都带 **Effective Start/End Date + Effective Sequence**；同一天多次变更靠序号排序，"最新变更"才是当前视图（详见配套的人员/组织/编制报告）。

### 3.2 Workday 对象

| 对象 | 主键/标识 | 时间字段 | 关键属性 | 状态 |
|---|---|---|---|---|
| Worker | worker_id | Hire Date、Termination Date | 类型（Employee / Contingent） | Pre-hire / Active / Terminated[cite:18] |
| Job | job_id | Start Date、End Date、Effective Date | Position、Sup Org、Company、Pay Rate、Probation | Active / Ended[cite:31] |
| Position | position_id | Effective Date、Earliest Hire Date | 职位状态、Available for Overlap、FTE | Open / Closed / Frozen[cite:29] |
| Probation Period | 挂在 Job 上 | Start / End / Review Date | 试用期长度、评审结果 | 进行中 / 已结束[cite:19] |
| Business Process Event | event_id | Effective Date、Completed Date | BP 类型、步骤、审批人 | In Progress / Completed / Rescinded / Corrected[cite:17] |

### 3.3 字段设计的三条共性

1. **时间双轨**：业务日期（生效日、离职日、最后工作日）与系统时间（提交、审批、完成）必须分开存，否则无法重算历史（分析判断）。
2. **动作 + 原因**：两家都把 Action/Reason 作为一等字段；Oracle 的 Termination Action/Reason 与 Workday 的 primary/secondary reason 都是报表与合规的入口[cite:8][cite:27]。
3. **主标识唯一**：Oracle 每个关系必须有一个 primary 任职[cite:2]；Workday 每个 Worker 只有一个 Primary Job[cite:31]。这条不变量一旦破坏，薪酬与报表必然错。

---

## 4. 关系与基数

| 关系 | 基数 | 约束 | 后果 |
|---|---|---|---|
| Person → Work Relationship | 1:N | 同一法人同一时间通常仅 1 条 active 关系 | 多法人并行需显式建模[cite:3] |
| Work Relationship → Assignment | 1:N | 至少 1 条，且恰有 1 条 primary | 多任职可共享关系，但薪酬/考勤按任职算[cite:2] |
| Assignment → Position | N:1 | 共享职位允许 N 人挂同一职位 | 职位 headcount 必须显式设置 |
| Assignment → Manager | N:1 | 经理本身也是任职 | 汇报关系随任职变更而变 |
| Worker → Primary Job | 1:1 | 唯一 | 兼任必须走 Additional Job[cite:31] |
| Worker → Additional Job | 1:N | 可跨 Company / Sup Org | 薪酬与工时按 Job 独立 |
| Job → Position | N:1（PM） | 必须为 open approved 才能进人 | 无职位不能 hire/promote/transfer[cite:29] |
| Probation → Assignment/Job | 1:1 | Oracle 在任职，Workday 在 Job | 转正的作用域不同[cite:11][cite:19] |

**五条不变量**（自建必须写进数据库约束或服务校验）：

1. 一个自然人同一时间在同一法人下最多一条生效中的雇佣关系。
2. 每条雇佣关系必须有一条 primary 任职，且只有一条。
3. 任职的生效区间不得重叠（同一任职内），跨任职可并行。
4. 职位的在岗人数不得超过 headcount（除非显式 Allow Overlap）。
5. 离职日期必须晚于或等于入职日期，且不早于最后工作日。

---

## 5. 状态机

### 5.1 自然人 / Worker

```text
[不存在] → 候选人/待定员工 → 在职 → 离职（历史保留）
                    ↘ 放弃入职（Pre-hire 撤销）
```

- Oracle：候选人先成为 **Pending Worker**，转换后才成为正式员工或临时工[cite:15]。
- Workday：Offer 接受后先建 **Pre-hire** 记录，Hire BP 完成后转为 Active Worker[cite:18]。

### 5.2 雇佣关系 / 雇佣状态

```text
Active ──(Global Transfer / 离职)──→ Terminated
  │
  ├──(Global Temporary Assignment)──→ Suspended（原关系挂起）
  └──(Temporary Assignment)──→ Active（任职级变更，关系不变）
```

Oracle 的关系状态是流程的直接产物；Workday 没有关系对象，对应的"雇佣状态"落在 Worker 与 Job 上（分析判断）。

### 5.3 任职 / Job

```text
[待生效] ──生效日到达──→ Active ──(End Assignment / Change Job)──→ Ended
                            │
                            └──(Temporary Assignment)──→ Suspended ──→ Active
```

- Oracle 的 Suspended 常用于临时指派与长假；Temporary Assignment 默认 **Suspended-Payroll Eligible**，即挂起但仍可发薪[cite:6]。
- Workday 的 Job 变更不改历史 Job，而是结束旧 Job 段、开启新 Job 段（分析判断，符合其生效日期模型）[cite:22]。

### 5.4 职位 / 编制

| 状态 | Oracle | Workday |
|---|---|---|
| 拟议 | Proposed | —（Create Position 即建） |
| 已批准 | Approved（可招聘） | Open |
| 冻结 | Frozen（暂停使用） | Frozen（临时停用） |
| 关闭 | Inactive | Closed（不可逆，有 open requisition 不能关）[cite:26] |

> Oracle 的 Hiring Status 与职位 Active/Inactive 是两个维度；Workday 的 Close 与 Freeze 是两种动作，前者永久、后者可恢复（分析判断）。

### 5.5 流程实例

```text
Draft → In Progress → Pending Approval → Approved → Completed（生效日到达）
                          │
                          ├→ Rejected → 可修改重提
                          └→ Withdrawn / Rescinded（Workday 支持撤销）
Completed → Corrected / Reversed（Workday 支持更正与反向）
```

Workday 的 BP 事件可 **Correct / Reverse**，这是它与 Oracle"更正日期 + 新增一条变更"最不一样的地方[cite:26]。

---

## 6. 四条流程总览

| 流程 | Oracle 对象操作 | Workday 业务流程 | 生效依据 | 编制动作 |
|---|---|---|---|---|
| 入职 | 建 Person + WR + primary Assignment（或 Convert Pending Worker）[cite:1][cite:15] | Hire BP（Pre-hire → Worker）[cite:17][cite:18] | 入职日期 | 占用职位/编制 |
| 转正 | 结束试用期（Assignment 属性）[cite:12] | Manage Probation Period（Review → End）[cite:20] | 试用期结束日 | 不变 |
| 调动 | Transfer / Global Transfer / Temporary Assignment[cite:4][cite:5][cite:6] | Change Job / Move Workers[cite:22][cite:24] | 调动生效日 | 释放原编、占用新编 |
| 离职 | Terminate WR（全部任职）或 End Assignment[cite:8][cite:9] | Terminate Employee / End Contingent Worker Contract[cite:26][cite:27] | 离职日次日（Oracle）/ 当日 24:00（Workday） | 释放或关闭职位 |

```text
时间轴（同一名员工的典型生命周期）
入职 ──────── 试用期 ──────── 转正 ──────── 调动 ──────── 离职
  │             │              │              │              │
占编          评审任务        结束试用        换编          释放/关职位
建账号        可延长/终止      记动作原因      改汇报/薪酬     停账号/清算
```

---

## 7. 入职细化

### 7.1 Oracle

**两条入口**：

1. **Hire an Employee**：直接为自然人创建 Work Relationship 与 primary Assignment[cite:1]。
2. **Convert Pending Worker**：招聘阶段先建待定员工，录用后转换；支持手工快速转换与定时批量自动转换（可配置转换条件）[cite:14][cite:15]。

**关键规则**：

- 待定员工本身已有一条非主要的工作关系，转换是"补全并转为正式"，不是"从零创建"[cite:15][cite:2]。
- Offer 被处理后状态变为 HR - Processed，招聘流程随之收口[cite:15]。
- 入职必须落到一个**已批准且有余额**的职位；职位同步会把部门、职务、地点、职级、经理、FTE、试用期等下推到任职，可配置覆盖项[cite:16]。
- 新建关系时若同一法人已有 active 关系，需要走"多关系"或先结束旧关系（分析判断，取决于企业配置）。

**入职要落的数据**（缺一不可）：Person、WR（法人/关系类型/起止）、Assignment（职位/职务/地点/工时/经理/薪酬）、试用期（起止/长度）、主任职标记。

### 7.2 Workday

**主路径**：Offer 接受 → 创建 Pre-hire → Hire BP 完成 → Worker 生效[cite:18][cite:17]。

**Hire BP 的作用**：编排步骤顺序、每步的安全组、审批与系统动作；它决定"谁在什么时候做什么"，而不是一张表单[cite:17]。

**两条分支**：

- **正式员工**：走 Hire，必须有 open approved Position（PM 模式）或满足组织招聘限制（JM 模式）[cite:29]。
- **合同工**：走 Contract Contingent Worker，可选择是否创建采购订单[cite:29]；合同工转正式员工走 Convert to Employee，先结束合同再入职[cite:28]。

**关键规则**：

- Pre-hire 阶段即可收集证件、银行账号、紧急联系人，但尚未产生薪酬与考勤[cite:18]。
- Hire 的生效日期可以与 Offer 日期不同，系统按生效日期生成 Job 段[cite:17]。
- JM 模式下无法单独开关职位，入职只校验组织层限制[cite:26][cite:29]。

### 7.3 对照与自建要点

| 维度 | Oracle | Workday |
|---|---|---|
| 招聘到入职的衔接 | Pending Worker → Convert[cite:15] | Pre-hire → Hire BP[cite:18] |
| 入职的原子单位 | WR + Assignment | Worker + Primary Job |
| 职位前置校验 | Approved + 余额[cite:16] | Open + Approved（PM）/ 组织限制（JM）[cite:29] |
| 批量入职 | 定时转换待定员工[cite:14] | 批量 Hire / 电子签批（分析判断） |

**自建要点**：入职流程的产物必须是"三条记录 + 一条事件"，而不是一个 `employee` 行。事件建议命名 `hr.employment.created`，payload 至少含 `person_id / employment_id / assignment_id / position_id / effective_date`。

---

## 8. 转正细化

### 8.1 Oracle：试用期是任职属性，转正是一个动作

- 字段：`ProbationPeriodEndDate`、`ProbationPeriodLength`、`UnitOfMeasure` 在 **Assignment** 上；Position 也带试用期，可通过 `EMPL_POS_SYNC` 下推到任职[cite:11][cite:16]。
- **没有独立的 Confirmation 业务流程**。正式动作是 Change Assignment 下的 **Start / End Probation Period**（动作代码 `EMPL_END_PROBATION`）[cite:12]。
- 结束试用期只写动作与原因，**未见改变任职或关系状态**；也就是说"转正"在数据上不是状态迁移，而是一次带原因的日期收口[cite:12]。
- **试用期不通过**没有专门流程：只能 End Assignment 或 Terminate Work Relationship，本质是"用离职表达不转正"[cite:9][cite:8]（分析判断）。
- 延长试用期＝改 `ProbationPeriodEndDate`，同样走 Change Assignment，留历史版本[cite:11]。

### 8.2 Workday：试用期在 Job 上，有独立 BP

- 试用期挂在 **Job** 层，Hire 与 Change Job 都可配置 `Add Probation Period` 步骤自动写入长度[cite:19]。
- 业务流程 **Manage Probation Period** 包含 **Review Probation Period** 与 **End Probation Period** 两个步骤；可从员工 Related Actions → Job Change 发起[cite:20]。
- Review 可配置评审日期，系统自动派发任务；`Change Job for Review Probation Period` 用于评审期内的岗位调整[cite:21]。
- 可作为 **Termination 的子流程**：当离职日落在试用期内，End Probation Period 步骤可自动完成[cite:20]。
- 评审不通过可使用 `Terminate for Review Probation Period` 发起终止[cite:21]。
- 试用期只记录结果，未见改变 Worker 状态或 Job 主数据的官方说明[cite:19][cite:20]。

### 8.3 对照与自建要点

| 维度 | Oracle | Workday |
|---|---|---|
| 挂载层 | Assignment（职位可下推）[cite:11] | Job[cite:19] |
| 是否有独立流程 | 无，Change Assignment 下的动作[cite:12] | 有，Manage Probation Period[cite:20] |
| 评审任务 | 无内建（可借 Journeys/Checklist） | 有，按 review date 自动派发[cite:21] |
| 不通过 | End Assignment / Terminate WR[cite:8][cite:9] | Terminate for Review Probation Period[cite:21] |

**自建建议**：把试用期做成**独立对象**（`probation`），挂 `assignment_id`，带 `start_date / end_date / review_date / outcome / extended_count`。这样既能保留 Oracle 的"任职级"语义，又能获得 Workday 的"独立流程"能力，且不污染任职状态机（分析判断）。

---

## 9. 调动细化

### 9.1 场景分类

| 场景 | 是否换法人 | 是否换关系 | 原任职 | 典型动作 |
|---|---|---|---|---|
| 本地平调 / 晋升 / 降级 | 否 | 否 | 改字段 | Oracle Transfer；Workday Change Job |
| 跨部门 / 跨业务单元 | 否 | 否 | 改部门 | Transfer / Change Job |
| 跨法人永久调动 | 是 | 是 | 结束 | Oracle Global Transfer[cite:5] |
| 兼岗 / 多职位 | 可能 | 否 | 新增任职 | Oracle 多 Assignment；Workday Additional Job[cite:2][cite:31] |
| 借调（有时限） | 可能 | 否（Oracle 可另建） | 挂起 | Oracle Temporary Assignment[cite:6] |
| 跨法人借调 | 是 | 是（挂起原关系） | 挂起 | Oracle Global Temporary Assignment[cite:7] |
| 批量组织迁移 | 可能 | 否 | 改组织 | Workday Move Workers[cite:24][cite:25] |

### 9.2 Oracle：四种调动，四条代码路径

1. **Transfer**：只改**当前任职**（部门、职位、地点、经理、职级、薪酬），关系不变；历史留版本[cite:4]。
2. **Global Transfer（永久）**：结束原 Work Relationship 及其**全部** Assignment，在新法人新建 WR + primary Assignment[cite:5]。
3. **Temporary Assignment**：在现有关系内做**有时限**的任职变更，原任职默认 **Suspended-Payroll Eligible**（挂起但可发薪）[cite:6]。
4. **Global Temporary Assignment**：挂起原关系，在新法人另建一条关系承载临时任职[cite:7]。

**关键含义**：

- 跨法人永久调动的"工龄连续性"要靠业务规则补，因为系统层面是新关系[cite:5]（分析判断）。
- 借调结束要有"回到原任职"的动作，不能只改日期，否则原任职一直挂起[cite:6]。
- 调动与编制强耦合：Transfer 会占用目标职位余额，Global Transfer 会释放原法人职位、占用新法人职位[cite:4][cite:5]。

### 9.3 Workday：单人 Change Job，批量 Move Workers

- **Change Job** 是 Hire 与 Termination 之间所有岗位变更的主流程，覆盖降级、平调、地点变更、晋升、跨经理与跨组织调动[cite:22]。
- **单人跨 Company** 也用 Change Job；**Reason** 区分 Promotion / Demotion / Transfer / Lateral Move / Data Change[cite:22]。
- **批量跨 Company** 用 **Move Workers (By Organization)**，可按 Company、Cost Center、Region、Supervisory 组织迁移，不强制走 Reorganization Event[cite:24]。
- **批量跨监督组织** 用 **Move Workers (Supervisory)**，只能在同一 staffing model 内移动；JM 组织只能移动已填充职位[cite:25]。
- **经理自助** 可用 Move Team；无权限时走 **Request Transfer** 由 HR 执行（分析判断，来自产品常见配置）。
- **薪酬变更** 在 Change Job 的 Compensation 段完成，受 domain security 分段控制——能改岗位不等于能改薪资（分析判断）[cite:22]。
- **晋升为管理者** 可在 Change Job 中配置 `Create Subordinate` 步骤，自动创建下属监督组织[cite:23]。

### 9.4 对照与自建要点

| 维度 | Oracle | Workday |
|---|---|---|
| 单人调动 | Transfer（任职级）[cite:4] | Change Job[cite:22] |
| 跨法人永久 | Global Transfer：终止 + 新建[cite:5] | Change Job 换 Company（Worker 连续）[cite:22] |
| 临时借调 | Temporary Assignment（挂起原任职）[cite:6] | 用 End Employment + 新 Job，或 Additional Job（分析判断） |
| 批量迁移 | 批量事务/HDL（分析判断） | Move Workers (By Organization / Supervisory)[cite:24][cite:25] |
| 组织重组 | 改部门 + 汇报 | Reorganization Event（统一生效日） |

**自建要点**：调动的核心不是"改字段"，而是**三段记账**——旧任职结束、新任职开始、编制占用转移。三者必须在同一事务里完成，否则会出现"人在新部门、编制还在旧部门"的脏数据。

---

## 10. 离职细化

### 10.1 离职类型

| 类型 | 触发 | 关键差异 |
|---|---|---|
| 主动离职 | 员工提交辞职 | 通知期、可再录用标记 |
| 被动离职 | 公司发起 | 原因、审批、法务合规 |
| 合同到期 | 合同工/固定期限 | 只结束合同，不走福利流程[cite:27] |
| 退休 | 员工申请 | 养老金与福利子流程 |
| 死亡/其他 | HR 代录 | 继承人、账户处理 |

### 10.2 Oracle：终止关系 vs 结束任职

- **Terminate Work Relationship**：结束该关系下**全部**任职，是真正的离职[cite:8]。
- **End Assignment**：只结束**指定任职**，用于兼岗减员，不构成离职[cite:9]。
- 关键字段：**Notification Date**（通知日）、**Termination Date**（终止日）、**Last Work Day**（最后工作日）、**Recommended for Rehire**（是否推荐再录用）、**Review User Access**（是否保留系统访问）[cite:8]。
- 生效：离职日**次日**关系与任职失效；权限按 Review User Access 回收[cite:8]。
- 流程联动：Journeys/Checklist（含离场旅程）随终止触发，承载资产归还、账号停用、访谈等任务[cite:30]。
- 清算：离职补偿、假期折算通过**非周期性元素**进入薪酬；跨法人场景另有 Last Standard Earnings Date / Final Close Date[cite:8]（分析判断，字段来自薪酬配置）。
- 终止动作可撤销/更正，系统保留历史版本（Oracle 用日期更正 + 重新提交，分析判断）[cite:10]。

### 10.3 Workday：分区表单 + 职位动作

**Terminate Employee 的七个分区**[cite:26]：

| 分区 | 关键字段 | 作用 |
|---|---|---|
| Reason | 主/次原因 | 报表与合规 |
| Notice Period | 通知期 | 计算最后工作日 |
| Details | Termination Date、Last Day of Work、Pay Through Date | 三个日期必须分开 |
| Regrettable | 是否遗憾流失 | 人才分析 |
| Eligibility | 再录用资格 | 与招聘联动 |
| Position Details | Close Position | 是否关职位 |
| Attachments | 附件 | 证明文件 |

- 生效：**终止日当日 24:00 后**，按职位所在时区计算[cite:26]。
- **Close Position**：勾选则关闭原组织职位；有 open requisition 时不能关闭；不勾选则次日职位变 Open，可继续招聘[cite:26]。
- JM 模式下不能单独开关职位[cite:26]。
- **End Contingent Worker Contract**：只含 Contract End Date / Reason / Last Day of Work / Close Position / Overlap，无福利与薪酬步骤[cite:27]。
- 支持 **Correct / Reverse**：录错可更正或反向，不必新建一条"反操作"[cite:26]。
- 离职可由员工提交辞职、经理发起、或遣散流程触发；需预配原因码[cite:27]。

### 10.4 对照与自建要点

| 维度 | Oracle | Workday |
|---|---|---|
| 离职的作用域 | WR（连带全部任职）或单条任职[cite:8][cite:9] | Worker（连带全部 Job）[cite:26] |
| 日期模型 | 通知日 / 终止日 / 最后工作日 | 终止日 / 最后工作日 / 薪资截止日 |
| 生效时点 | 次日[cite:8] | 当日 24:00[cite:26] |
| 职位处理 | 结束任职即释放 | 显式 Close Position[cite:26] |
| 纠错 | 日期更正 + 重提 | Correct / Reverse[cite:26] |
| 离场任务 | Journeys / Checklist[cite:30] | BP 子流程 + 任务 |

**自建要点**：离职是**跨域事件**，HR 只负责"关系结束"，剩下的账号、权限、资产、门禁、薪酬清算、编制释放必须由事件驱动，不能塞进离职表单。建议一个 `hr.employment.terminated` 事件 + N 个订阅者，各自幂等消费。

---

## 11. 对象 × 流程 影响矩阵

| 对象 | 入职 | 转正 | 调动 | 离职 |
|---|---|---|---|---|
| Person / Worker | 新建 | 不变 | 不变 | 保留 |
| Work Relationship / 雇佣状态 | 新建[cite:1] | 不变 | 跨法人重建[cite:5] | 终止[cite:8] |
| Assignment / Job | 新建 primary[cite:1] | 改试用期日期 | 改字段或新建段[cite:4] | 结束[cite:9] |
| Position | 占用 | 不变 | 释放 + 占用[cite:4] | 释放 / 关闭[cite:26] |
| 编制余额 | −1 | 不变 | 转移 | +1 |
| 薪酬 | 建薪酬记录 | 可能调薪 | 按新任职重算 | 清算 |
| 考勤/排班 | 建日历 | 不变 | 换班次规则 | 停止 |
| 权限/账号 | 开通 | 不变 | 按新任职授权[cite:13] | 回收[cite:8] |
| 试用期 | 写入 | 结束[cite:12][cite:20] | 可能重算 | 随离职关闭 |
| 流程实例 | Hire | Probation | Change Job | Termination |

> Oracle 的 **Assignment-Level Security** 意味着权限随任职走：调动后旧任职权限自动失效、新任职按新组织授权，不需要人工改角色[cite:13]。

---

## 12. 事件与接口契约

### 12.1 事件清单

| 事件 | 触发 | 关键 payload |
|---|---|---|
| `hr.person.created` | 建档 | person_id, name, id_type |
| `hr.employment.created` | 入职生效 | employment_id, legal_entity_id, effective_date |
| `hr.assignment.created` | 任职生效 | assignment_id, position_id, org_id, manager_id |
| `hr.probation.started` | 试用期开始 | assignment_id, start, end, review_date |
| `hr.probation.ended` | 转正 | assignment_id, outcome, effective_date |
| `hr.assignment.changed` | 调动 | assignment_id, old/new org/position/pay, reason |
| `hr.employment.terminated` | 离职生效 | employment_id, termination_date, last_work_day, rehire_flag |
| `hr.position.released` | 编制释放 | position_id, released_fte, effective_date |

### 12.2 三条契约规则

1. **事件带生效日期，不带"当前值"**：订阅方按 `effective_date` 自己决定何时应用，避免"审批即生效"的经典错误。
2. **事件带流程实例 ID 与幂等键**：`process_id + event_type + object_id + effective_date` 作为幂等键，防止重复消费导致重复开账号。
3. **顺序由版本号保证**：Oracle 用 Effective Sequence[cite:2]，Workday 用 BP 事件顺序[cite:17]；自建建议在事件里带 `sequence`，下游按序应用，乱序则暂存。

---

## 13. 自建实现要点

**在既有七张表（person / employment / assignment / position / position_budget / org_unit / org_hierarchy）之上补五张**：

| 表 | 作用 | 关键字段 |
|---|---|---|
| `probation` | 试用期独立对象 | assignment_id, start, end, review_date, outcome, extended_count |
| `process_instance` | 流程实例 | type, object_type, object_id, status, effective_date |
| `process_step` | 流程步骤 | instance_id, step_no, assignee, action, completed_at |
| `object_change_log` | 对象变更历史 | object_type, object_id, field, old, new, effective_date, sequence |
| `event_outbox` | 事件发件箱 | event_type, payload, status, retry_count, idempotency_key |

**编排原则**：

1. **对象与流程解耦**：流程只调用"对象服务"的 `create/change/end`，不直接写表。
2. **生效日期驱动**：所有 `change/end` 都接受 `effective_date + sequence`，当天多次变更按序号排序。
3. **离职拆两段**：`terminate` 负责对象收口，`offboarding` 负责清场任务（账号、资产、门禁），两段通过事件衔接。
4. **调动三段事务**：结束旧任职 → 新建/改任职 → 编制转移，同一事务提交。
5. **转正独立流程**：即使对象上只是日期，也要有流程实例与评审任务，否则无法审计"谁批准了转正"。

---

## 14. 常见坑

1. **把入职当"新建员工"**：只建 person 不建 employment/assignment，后面薪酬与权限无处挂。
2. **一张表承载多法人**：跨法人时用 `company_id` 字段硬塞，导致雇佣历史无法分段。
3. **转正做成改状态**：没有动作记录与生效日期，审计时说不清"哪天转的正"。
4. **试用期挂在人上**：兼岗时两条任职的试用期互相覆盖（应挂任职/职位）[cite:11][cite:19]。
5. **调动只改组织字段**：不释放旧编制、不占用新编制，编制账永远对不上[cite:4]。
6. **跨法人沿用同一关系**：社保、合同、工龄全部错位[cite:5]。
7. **借调当调动做**：原任职被结束，借调结束无岗可回[cite:6]。
8. **离职只改状态**：不结束任职、不释放职位、不停排班。
9. **生效时点用当天 00:00**：多算一天工资与考勤[cite:8][cite:26]。
10. **权限回收靠人工**：离职后账号仍在，是安全审计的高频问题[cite:8][cite:13]。
11. **审批完成即视为生效**：未来生效的调动提前改了下游数据[cite:17]。
12. **没有撤销/更正机制**：录错离职只能"再入职"，历史断裂[cite:26]。

---

## 15. 资料缺口

1. Oracle 试用期"不通过"的官方推荐处置路径，文档只给出 End Assignment / Terminate WR 两条路，缺少标准动作[cite:12]。
2. Oracle End Probation Period 是否会在某些配置下改写任职状态，公开文档未明确[cite:12]。
3. Workday Job Management 模式下的编制上限控制方式，官方仅说明"无系统 job 数量上限"，治理靠报表。
4. 两家在"临时工/合同工是否占用编制"上均无统一官方口径，取决于客户配置。
5. 跨法人调动后的薪酬、社保、工龄连续性与数据保留期，需按国家逐项验证[cite:5][cite:22]。
6. 两家公开 API 的事件语义（是否保证顺序、是否可重放）未在本文核对，需查 Integration 文档。

---

## 16. 人员信息模型（补充）

人员信息不是一个“员工档案”页面，而是五层。分层的目的不是好看，而是决定**字段归谁、变更走哪条流程、权限按什么粒度控制**。

| 层 | 承载对象 | 典型内容 | 归属规则 |
|---|---|---|---|
| **身份层** | `person` | 姓名（多语言/曾用名）、性别、出生日期、国籍、证件（身份证/护照/港澳台/外籍）、照片 | 跟人一辈子，不随雇佣变化 |
| **联系层** | `person_contact` | 现居/户籍/通讯地址、手机、邮箱、紧急联系人 | 可多值、可生效日期化 |
| **家庭层** | `dependent` | 家庭成员、受抚养人、婚姻状况 | 影响福利、个税、外派包 |
| **支付层** | `person_bank_account` | 银行、账户、币种、生效起止 | 必须有历史，不能覆盖 |
| **雇佣层** | `employment` | 法人、雇佣类型、入职日、试用期、工号、社保/公积金/个税身份、合同、司龄起算 | 换法人会变 |
| **任职层** | `assignment` | 组织、职位、职务、职级、地点、经理、工时、薪酬组、成本中心、编制占用 | 换岗位会变 |
| **资质与文档层** | 见第 17 节 | 学历、证书、执照、签证、工作许可、培训、背调 | 有有效期、需验证 |

### 16.1 两套文档模型要分开

Oracle 把人员文档拆成两类，这个拆法值得直接借鉴：

- **Document Records**：通用文档记录，文档类型可无限配置，存元数据（签发日、到期日、文档号）+ 附件，支持审批、审计、字段级安全[cite:37]。
- **Person Identification Info**：专用身份信息，类型固定为 Citizenship、Driver's Licenses、Passports、Visa and Permits，有本地化校验，但不支持附件[cite:37]。

**结论**：自建模型应同时保留“通用文档表”和“专用证件字段”。护照、签证、工作许可这类高频率、强合规、需要到期提醒的，走专用表；劳动合同、学历证明、背调报告、医疗证明等长尾材料，走通用文档表。不要把两者塞进一张 `attachment` 表。

### 16.2 资质档案的头部产品做法

- **Oracle Enhanced Talent Profiles** 的预置内容模板覆盖 Certification、Competency、Education、Language、Membership、Skill、Work History、Honor、Special Project、Career Preferences、Work Preferences/Requirements[cite:38]；并提供 Licenses and Certifications 的全量与增量抽取[cite:39]。
- **Workday** 把证书放在 Worker Profile 的 Career > Certifications，记录类型、发证机构、签发日、到期日，并提供 All Certifications 报表[cite:36]。
- **Dayforce** 的 Qualifications 页面分 Certifications 与 Skills 两个页签，过期或 7 天内到期会显示提示[cite:40]。
- **北森** 的员工档案与入转调离流程联动，合同到期提醒、电子签、AI 材料核验都已产品化[cite:41]；资质备案支持持续追踪并提醒到期时间[cite:42]。

### 16.3 五条落地规则

1. **证件与文档分离**：证件进专用表，材料进通用文档表。
2. **地址与银行多值化**：至少保留“现居/户籍/通讯”三类地址，银行账户按生效日期保留历史。
3. **敏感字段单独授权**：证件号、银行账号、婚姻、健康、生物识别独立加密与审计。
4. **人员合并流程**：重复 person 必须“识别—审核—合并—留痕”，合并后重新挂接 employment、assignment、资质与文档。
5. **码表统一**：国籍、民族、证件类型、学历、离职原因、雇佣类型全部走码表，禁止自由文本。

---

## 17. 资质与合规文档模型（补充）

资质不是一个字段，而是“**定义 → 要求 → 持有 → 证据 → 验证 → 到期**”的闭环。它是招聘、排班、派工、外派、外包准入的共同底座。

### 17.1 三层结构

| 层 | 表 | 关键字段 |
|---|---|---|
| **定义层** | `qualification_def` | 资质编码、类型（学历/职业资格/执业许可/技能认证/安全资质/语言）、发证机构、国家、有效期月数、续期规则、是否法定强制、等级模型 |
| **要求层** | `qualification_requirement` | 作用域（职务/职位/任职/组织/项目）、资质编码、强制/可选、最低等级、是否要求有效期内 |
| **持有层** | `qualification_holding` | 人员/外部人员、资质编码、证书编号、发证日、到期日、状态、证据、验证人、验证时间、来源 |

辅助表：

- `qualification_evidence`：证书扫描件、验证记录、续期记录；
- `qualification_verification`：验证方式（自报/HR 核验/发证机构/第三方）、验证结论、复核周期；
- `recertification_task`：到期前提醒、续期任务、未续期的阻断记录。

### 17.2 五个动作

```text
采集（自报/招聘/培训/接口）
  → 验证（HR 核验/发证机构/第三方背调）
  → 到期提醒与续期
  → 匹配与缺口（岗位要求 vs 人员持有）
  → 合规阻断或例外审批
```

| 动作 | 系统行为 | 关键设计 |
|---|---|---|
| **采集** | 员工/招聘/接口写入 | 允许自报，但必须标记来源与未验证 |
| **验证** | HR 或第三方核验 | 保留验证人、时间、结论、证据 |
| **到期** | 定时任务扫描 | 提前 90/60/30 天提醒，过期自动置为失效 |
| **匹配** | 岗位要求 vs 持有 | 输出“满足/缺口/即将过期”三态 |
| **阻断** | 排班、派工、上岗、外派 | 法定资质硬阻断，非强制软提示 |

### 17.3 两类资质必须分开

| 类型 | 例子 | 系统行为 |
|---|---|---|
| **法定强制** | 电工证、叉车证、驾驶证、执业医师、安全员、特种作业 | 到期即失效，**硬阻断**排班、派工、上岗；例外必须审批留痕 |
| **非强制** | PMP、语言等级、厂商认证 | 软提示，用于招聘筛选、人才盘点、项目派工 |

### 17.4 二次研究补上的关键点：资质要“验证”，不只是“记录”

医疗行业的 credentialing 做法给出了最严格的样板：

- **Primary Source Verification（PSV）**：不是看候选人上传的证书，而是向发证源头核验医学院、住院医师培训、专科 board certification、执业许可与处罚记录、DEA、NPI、ECFMG 等[cite:45]。
- **周期性复核**：HRSA 要求对临床人员（包括员工、个人承包商、志愿者）做初始与定期复核，例如每两年一次[cite:46]。
- **范围覆盖外部人员**：资质要求不只作用于正式员工，也作用于 individual contractors 与 volunteers[cite:46]。

**对我们的修正**：

1. `qualification_holding` 必须有 `verification_status`（未验证/验证中/已验证/验证失败）与 `verification_source`，不能只有“已上传”。
2. `qualification_def` 必须有 `reverification_cycle_months`，法定资质默认 12 或 24 个月复核。
3. 资质要求的作用域必须支持 `external_worker`，否则外包人员上岗合规无法闭环。

### 17.5 资质与技能要分开

- **证书**是“证明”：有发证机构、编号、有效期、可验证。
- **技能**是“能力”：有熟练度、可被推断、可来自岗位/项目/学习记录。

Workday Skills Cloud 是机器学习驱动的技能集合，可用于构建资质要求与人才数据，也可让员工给学习内容、岗位目录、弹性团队与项目打技能标签[cite:35]；ServiceNow 的技能档案支持熟练度维护[cite:43]。自建平台不必一开始就做技能图谱，但必须把 `skill` 与 `qualification` 分表，否则后续人才盘点与派工无法复用。

---

## 18. 外派与全球调派（补充）

### 18.1 头部产品的三种做法

| 产品 | 做法 | 关键事实 |
|---|---|---|
| **Workday** | 原生“国际和国内调派” | 为员工添加其他职务/职位或额外调派；跟踪调派类型与预计结束日期；启动调派时可**从派驻地的编制中排除该职位**；Workday Payroll 一次仅支持 1 个有效的国际调派职位；澳大利亚/法国/英国薪资不支持国际调派或多重职务，需要第二条工作记录或复制员工编号[cite:34] |
| **SAP SuccessFactors** | 全球派遣生成双雇佣记录 | 派遣时新增 `EmpEmployment` 并将 `assignmentClass` 设为 `GA`，同时新增 `User`；原 home 记录为 `ST`[cite:48] |
| **Oracle** | Global Temporary Assignment + 文档合规 | 用全局临时任职表达外派，护照/签证/工作许可走 Person Identification Info 或 Document Records，记录签发日与到期日[cite:37] |

### 18.2 三种外派形态与建模

| 形态 | 劳动关系 | 建议建模 | 现有模型 |
|---|---|---|---|
| **短期派驻/出差**（≤6–12 个月） | 不变，原法人发薪 | 同一 `employment` 下增加一条 `assignment`（类型=派驻），记录 host 组织、host 经理、起止、成本分摊 | 可覆盖，缺 `assignment_type` 与成本分摊 |
| **全球派遣/借调**（长期，无当地合同） | 名义不变，home 发薪 | 一条 `employment` + `global_assignment` 关联 home/host，挂派遣包 | 半覆盖，缺 home/host 关系与派遣包 |
| **本地化雇佣/永久调动**（当地签合同） | 变为 host 法人 | 两条 `employment`（home 结束、host 新建）+ `global_assignment` 关联两段 | 可覆盖，缺关联键，历史会断成两个人 |
| **外包/劳务派遣** | 在供应商 | 不进 `employment`，走外部劳动力域 | 不覆盖 |

### 18.3 外派必须补的对象

| 对象 | 作用 | 关键字段 |
|---|---|---|
| `global_assignment` | 派遣主记录 | 人员、home_employment_id、host_employment_id（可空）、host 法人、host 国家、类型（短期/长期/本地化）、起止、状态、是否保留 home 薪酬福利、编制处理方式 |
| `assignment_package` | 派遣包 | 住房、交通、子女教育、生活津贴、艰苦补贴、税负平衡、币种、发放频率 |
| `mobility_document` | 跨境合规 | 签证、工作许可、居留许可、类型、签发国、生效日、到期日、状态 |
| `cost_allocation` | 成本分摊 | home/host 分摊比例、成本中心、结算币种、结算周期 |
| `repatriation_plan` | 回国与本地化 | 回国日期、目标岗位、安置方式、竞业与保密延续 |

### 18.4 四条硬约束

1. **外派必须有 home/host 两侧**：`global_assignment` 至少关联一条 home employment；本地化时 host employment 才允许非空。
2. **编制处理方式必须显式**：`headcount_treatment` 取 `home_only / host_only / split / excluded`。Workday 的做法是启动调派时把派驻地的职位从编制中排除[cite:34]，这比“默认占用 host 编制”更不容易重复计数。
3. **税务与社保不在 HR 里算**：派遣包只存政策与金额，税负平衡（gross-up）与影子工资（shadow payroll）交给薪酬/税务引擎或专业系统[cite:44]。
4. **签证到期是独立事件**：`mobility_document.expiry_date` 触发续签任务；逾期未续签应阻断外派任职，而不是只发提醒。

> 全球 mobility 专业产品（Topia、Equus、INEO、KPMG LINK、Workia 等）普遍把“派遣类型、政策包、成本估算、税负平衡、影子工资、超政策审批”做成独立能力[cite:44][cite:49]。这说明外派不是“多一条任职”那么简单，而是一个独立的业务子域。

---

## 19. 外部劳动力与外包（补充）

### 19.1 头部产品的边界

- **Workday VNDLY** 是 Workday 的供应商管理系统（VMS），定位是“ contingent workforce system of record”，可与 Workday HCM 组合形成总劳动力视图；覆盖需求、SOW、外部人员入职、本地合规、开票与离场[cite:32]。
- **Worker Profile Management** 专门管理非计费外部人员（实习生、志愿者、学生等），提供唯一 Worker ID、地点、起止日期、状态与任职历史[cite:33]。
- **SAP Fieldglass** 的 CWM / Services Procurement / Worker Profile 三件套已在另一份报告中展开，结论一致：外部劳动力是独立域，不是员工模型的变种。
- **北森** 用“劳务人员管理”把非劳动关系用工纳入统一底座[cite:41]，但仍然是独立的人员类型与流程，不复用正式员工的薪酬与编制。

### 19.2 外部劳动力域的最小对象集

| 对象 | 作用 |
|---|---|
| `supplier` | 供应商、服务商、资质、绩效、合同 |
| `external_worker` | 外部人员主档：姓名、证件、供应商、Security ID、资质、再录用标记 |
| `engagement` | 用工需求或 SOW：范围、起止、地点、费率、付款方式 |
| `work_order` | 按人工时结算的工单 |
| `rate_card` | 费率卡与费率变更矩阵 |
| `timesheet` / `expense` | 工时与费用 |
| `invoice` | 自动开票、税额、对账 |
| `security_access` / `asset` | 门禁、系统权限、资产，离场回收 |
| `do_not_rehire` | 跨供应商、跨部门的禁用标记 |
| `external_qualification` | 外部人员资质持有，共用 `qualification_def` |

### 19.3 用工形态归属

| 形态 | 法律雇主 | 结算基础 | 模型归属 |
|---|---|---|---|
| 正式员工 | 本企业 | 薪酬 | `employment` |
| 合同工/劳务派遣 | 派遣公司 | 工时 | 外部劳动力域 + 编制外口径 |
| 独立顾问 | 个人/其公司 | 工时或按天 | 外部劳动力域 |
| 外包 SOW | 服务商 | 里程碑/交付物 | 外部劳动力域（SOW 子域） |
| 非计费外部人员（实习/志愿者/学生） | 多方 | 不结算 | Worker Profile |
| 实习/退休返聘（直接雇佣） | 本企业 | 补贴/劳务报酬 | `employment`（类型区分） |

### 19.4 三条桥与一条红线

1. **身份桥**：`external_worker.person_id` 可空关联 `person`，用于转正、返聘、黑名单比对；**不共用 employment**。
2. **资质桥**：`qualification_def` 共用一套定义，持有记录分别挂 `qualification_holding` 与 `external_qualification`。
3. **编制桥**：编制表增加 `worker_category`（内部/外部），外部用工单独口径统计，不占用内部 position 的 headcount，除非企业明确要求合并口径。
4. **红线**：任何 `external_worker` 不得拥有 `employment` 记录；转正时新建 employment 并保留关联。

### 19.5 二次研究补上的风险：用工分类

独立顾问与外包人员还存在“**雇员/承包商分类错误**”风险。市场上已出现专门的分类合规服务，做第三方尽职调查、按 ABC / economic realities / IRS 20-factor 等测试评估、保留审计轨迹，并在工作条件变化时触发复核[cite:47]。

**对我们的修正**：`external_worker` 增加 `classification_status`、`classification_basis`、`classification_review_date`、`classification_evidence`。这不是 HR 的行政字段，而是法务与税务风险字段；外包人员的工作内容、管理方式、时长发生变化时，应触发重新分类评估。

---

## 20. 覆盖度评估与修正

### 20.1 覆盖度矩阵

| 能力 | 现有模型 | 覆盖度 | 需要做什么 |
|---|---|---|---|
| 正式员工人员信息 | person/employment/assignment | 80% | 补 contact、bank、dependent、document 四张表 |
| 资质/证书/技能 | 无 | 10% | 新增定义、要求、持有、证据、验证五张表 |
| 短期派驻 | assignment 可多值 | 60% | 补 assignment_type、host 组织、成本分摊 |
| 全球派遣 | employment + assignment | 50% | 补 global_assignment、派遣包、签证、税务衔接 |
| 本地化调动 | 两条 employment | 70% | 补 home/host 关联键与司龄连续性 |
| 外包/劳务派遣 | 无 | 0% | 独立外部劳动力域 |
| 外包 SOW | 无 | 0% | 独立 SOW/里程碑/验收/开票子域 |
| 非计费外部人员 | 无 | 0% | Worker Profile 子域 |

### 20.2 P0 / P1 清单

**P0（不做后面会返工）**

| 组 | 新增表 |
|---|---|
| 人员扩展 | `person_contact`、`person_bank_account`、`person_document`、`dependent` |
| 资质 | `qualification_def`、`qualification_requirement`、`qualification_holding`、`qualification_evidence`、`qualification_verification` |
| 外派 | `global_assignment`、`assignment_package`、`mobility_document`、`cost_allocation` |
| 外包 | `supplier`、`external_worker`、`engagement`、`work_order`、`rate_card`、`timesheet`、`invoice` |

**P1（第二阶段）**

- `skill`、`person_skill`、`skill_requirement`：技能树与熟练度；
- `background_check`、`occupational_health`、`security_clearance`：合规子域；
- `repatriation_plan`、`tax_equalization_rule`：外派深化；
- `external_qualification`、`security_access`、`asset`、`do_not_rehire`：外包深化；
- `classification_review`：外部用工分类复核。

### 20.3 三条新不变量

1. **资质到期即失效**：法定资质过期，排班、派工、上岗接口必须拒绝，例外走审批。
2. **派遣必须有 home/host 两侧**：`global_assignment` 至少关联一条 home employment；本地化时 host employment 才允许非空。
3. **外部人员不进 employment**：`external_worker` 不得拥有 `employment` 记录；转正时新建 employment 并保留关联。

---

## 21. 二次研究：头部产品的补充与遗漏

### 21.1 这轮新查到的事实

| 产品/来源 | 新事实 | 对我们的修正 |
|---|---|---|
| **Workday VNDLY** | VMS 是外部劳动力 system of record，可与 HCM 组合成总劳动力视图；覆盖需求、SOW、入职、合规、开票、离场[cite:32]；Worker Profile 覆盖非计费人员，含唯一 ID、地点、起止、任职历史[cite:33] | 外包不是 HCM 的扩展，而是独立 VMS 域；需要“总劳动力视图”而不是“一张员工表” |
| **Workday 国际/国内调派** | 调派可做成其他职务/额外任职；跟踪调派类型与预计结束日；host 职位可从编制排除；同一薪资组只支持 1 个有效国际调派；部分国家薪资不支持多重职务[cite:34] | 外派模型必须有 `headcount_treatment`；不能假设“多任职”在所有国家都成立 |
| **Workday Skills Cloud** | 机器学习驱动的技能集合，可用于构建资质要求与人才数据[cite:35] | 技能与证书分表；技能需要分类体系与熟练度，不要用证书代替技能 |
| **Workday Learning** | 学习认证支持先修、等效、认证、过期与重训规则[cite:36] | 资质到期后的“重训/续证”应做成任务，而不是一条提醒 |
| **Oracle Document Records** | 通用文档记录：类型可配置、元数据+附件、审批/审计/字段级安全；Person Identification Info 固定为公民身份、驾照、护照、签证与许可[cite:37] | 通用文档与专用证件分表；签证/许可必须记录签发日与到期日 |
| **Oracle Enhanced Talent Profiles** | 预置认证、能力、学历、语言、会员、技能、工作经历等内容模板；提供执照与认证的全量/增量抽取[cite:39] | 资质模型要有“内容类型”概念，支持不同资质族的差异字段 |
| **SAP SuccessFactors** | 全球派遣新增 `EmpEmployment`（`assignmentClass=GA`）与新 `User`，home 为 `ST`[cite:48] | 跨法人外派可直接用“双雇佣记录”模型；需要 home/host 关联键与合并视图 |
| **Dayforce** | Qualifications 分 Certifications 与 Skills，过期/7 天内到期有提示[cite:40] | 到期提醒要分级（临近/过期），并与排班/派工联动 |
| **ServiceNow** | 技能档案支持熟练度维护与职业档案[cite:43] | 技能不是标签，必须有熟练度与证据 |
| **北森** | 员工档案与入转调离联动；合同到期提醒、电子签、AI 材料核验；劳务人员管理覆盖非劳动关系用工；任职资格定义岗位序列能力要求[cite:41] | 中国本地化要包含电子签、合同到期、劳务人员与资质备案 |
| **全球 mobility 专业产品** | 派遣类型、政策包、成本估算、税负平衡、影子工资、超政策审批是独立能力[cite:44][cite:49] | 外派不是“多一条任职”，需要独立子域与税务/薪酬接口 |
| **医疗 credentialing** | 资质要做 primary source verification；员工、个人承包商、志愿者都要周期性复核[cite:45][cite:46] | 资质验证要覆盖外部人员，并设置复核周期 |
| **用工分类合规** | 独立承包商分类有专门服务，按法律测试评估并保留审计轨迹[cite:47] | 外部人员增加分类状态、依据、复核日期与证据 |

### 21.2 八个遗漏补充

1. **资质验证**：从“上传证书”升级为“来源核验 + 复核周期 + 吊销检查”。
2. **资质覆盖外部人员**：承包商、志愿者、劳务人员同样要持证上岗。
3. **外派编制口径**：host 职位可排除编制，避免 home/host 重复计数。
4. **外派税务**：gross-up 与 shadow payroll 必须与薪酬/税务系统对接，HR 只存政策。
5. **技能与证书分离**：技能有分类、熟练度、证据与推断，证书有发证机构与有效期。
6. **外部劳动力独立主档**：VMS/Worker Profile 覆盖非计费人员，不能只建“合同工”一种类型。
7. **用工分类风险**：独立顾问与外包人员需要 classification review，而不是只签合同。
8. **学习认证联动**：证书到期触发重训/续证任务，与岗位资质要求联动。

### 21.3 六个方案修正

| # | 修正 | 原方案问题 | 建议 |
|---|---|---|---|
| 1 | 跨法人补“双雇佣（home/host）”模型 | 只有单 employment + assignment，跨法人历史会断 | 本地化/长期派遣用两条 employment + `global_assignment` 关联；借调用一条 employment + host assignment |
| 2 | 流程状态机补四态 | 只有草稿/审批/完成，缺少等待与失败 | 增加 `approved_waiting`、`processing`、`failed`、`reactivated`，并保留重试与回滚 |
| 3 | 新增 Journey 对象 | 只有流程实例，没有跨流程的入职/离职旅程 | `journey` + `journey_task`，承载跨部门任务（账号、资产、培训、知识转移） |
| 4 | 薪酬改“持续计算 + 期末锁定” | 只做月末快照，外派/补发场景对不上 | 持续计算、可模拟、期末锁定；HR 不计算，只提供事件与口径 |
| 5 | 编制校验点清单化 + 管控强度可配 | 只有一个“编制校验服务”，没有校验点 | 在招聘需求、Offer、入职、调动、外派、外包准入六个点配置 `block/warn/off` |
| 6 | 新增内部机会/Gig 对象 | 只有正式任职，无法表达内部人才市场 | `internal_opportunity` + `gig_assignment`，与技能/资质匹配 |

### 21.4 TBD 决策表

| # | 待定问题 | 建议决策 | 备选 | 理由 |
|---|---|---|---|---|
| T1 | 试用期不通过是否自动生成离职 | 生成离职草稿，不自动执行 | 自动终止 | 保留 HR 复核与协商空间 |
| T2 | 转正是否改任职状态 | 不改，使用 `probation.status` 独立 | 改 assignment.status | 避免任职状态机膨胀，便于兼岗 |
| T3 | Job Management 是否设硬上限 | 不设硬上限，用编制报表与预警 | 设硬上限 | 与 Workday JM 一致，避免组织调整被系统卡死 |
| T4 | 合同工是否占编制 | 双口径：内部编制 / 总劳动力 | 单一编制 | 财务、HR、采购口径不同，不能强合 |
| T5 | 跨法人司龄是否连续 | person 级 `service_start_date` + `employment_group_id` | 按 employment 计算 | 避免本地化调动后工龄清零 |
| T6 | 事件是否保证顺序 | outbox + 聚合版本号 + 幂等 + replay | 仅靠消息队列顺序 | 跨系统集成必须可重放 |
| T7 | 数据保留期 | 按对象配置保留矩阵 | 统一保留期 | 劳动法、税务、GDPR/PIPL 要求不同 |
| T8 | 是否自研薪酬引擎 | 不自研，接专业薪酬/税务引擎 | 自研 | 外派 gross-up、shadow payroll 复杂度高 |
| T9 | 中国本地化优先级 | 电子签、合同到期、社保公积金、劳务人员、资质备案优先 | 全球平均 | 中国市场是主战场，合规刚需 |
| T10 | 买还是建 | 买核心 HR，自建整合/治理/编排/分析 | 全自建 | 核心 HR 商品化程度高，差异化在治理与数据 |

---

## 22. 参考来源

1. Oracle Docs, "Hire an Employee" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/hire-an-employee.html
2. Oracle Docs, "Assignments" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/assignments.html
3. Oracle Docs, "Work Relationship" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/work-relationship.html
4. Oracle Docs, "Transfer Actions" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/transfer-actions.html
5. Oracle Docs, "Global Transfer Actions" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/global-transfer-actions.html
6. Oracle Docs, "Temporary Assignments" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/temporary-assignments.html
7. Oracle Docs, "Global Temporary Assignment" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/global-temporary-assignment.html
8. Oracle Docs, "Terminate Work Relationship" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/terminate-work-relationship.html
9. Oracle Docs, "End Assignment" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/end-assignment.html
10. Oracle Docs, "Terminations" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/terminations.html
11. Oracle Docs, "Probation Period" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/probation-period.html
12. Oracle Docs, "End Probation Period" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/end-probation-period.html
13. Oracle Docs, "Assignment-Level Security" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/assignment-level-security.html
14. Oracle Docs, "Automatic Conversion of Pending Workers" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/automatic-conversion-of-pending-workers.html
15. Oracle Docs, "How You Convert Pending Workers" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/how-you-convert-pending-workers.html
16. Oracle Docs, "Position Synchronization" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/position-synchronization.html
17. Workday Docs, "Hire Event Business Process Guidelines" — https://doc.workday.com/admin-guide/zh-cn/manage-workday/-4/-8/concept--hire-event-business-process-guidelines.html
18. Workday Docs, "Pre-hire Tracking" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/pre-hire-tracking/dan1370796748845.html
19. Workday Docs, "Concept: Probation Periods" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/xgz1525966549554.html
20. Workday Docs, "Steps: Manage Probation Periods" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/yvf1525956198322.html
21. Workday Docs, "Setup Considerations: Probation Periods" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/vzv1554715251004.html
22. Workday Docs, "Setup Considerations: Job Changes" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/change-job/new-change-job/efm1544471846616.html
23. Workday Docs, "Concept: Promoting Workers to Managers" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/change-job/new-change-job/deb1424295815270.html
24. Workday Docs, "Moving Workers by Organization" — https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/manage-organization-concepts/concept--moving-workers-by-organization.html
25. Workday Docs, "Move Workers in Supervisory Organizations" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/organization-assignments/dan1370797465624.html
26. Workday Docs, "Terminate Employees" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/hire-and-terminate/dan1370797153072.html
27. Workday Docs, "FAQ: Terminations" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/hire-and-terminate/bwz1497990098885.html
28. Workday Docs, "Convert Contingent Workers to Employees" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contingent-worker-staffing/dan1370797156671.html
29. Workday Docs, "Setup Considerations: Staffing" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/bgc1593184858973.html
30. Oracle Readiness, "Force Close Journeys for Specific Workers" — https://docs.oracle.com/en/cloud/saas/readiness/hcm/26d/hure-26d/26D-hr-wn-f50012.htm
31. Workday Docs, "Multiple Jobs" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/multiple-jobs/tzk1627353274931.html
32. Workday, "Workday VNDLY Datasheet" — https://www.workday.com/content/dam/web/en-us/documents/datasheets/workday-vndly-datasheet-vms.pdf
33. Workday, "Workday VNDLY Worker Profile Management" — https://www.workday.com/en-us/products/vndly-vms/worker-profile-management.html
34. Workday Docs, "Setup Considerations: International and Domestic Assignments" — https://doc.workday.com/admin-guide/zh-cn/human-capital-management/-2/-13/lzi1610980275739.html
35. Workday Docs, "Setup Considerations: Skills Cloud" — https://doc.workday.com/admin-guide/en-us/human-capital-management/skills-and-skills-cloud/skills-cloud/ilb1557158988004.html
36. Workday Education, "Learning Content Rules" — https://doc.workday.com/workday-education/en-us/course-manuals/learning-for-administrators/learning-content-rules.html
37. Oracle Docs, "Overview of Document Records" — https://docs.oracle.com/en/cloud/saas/human-resources/faigh/overview-of-document-records.html
38. Oracle Docs, "Using Enhanced Talent Profiles" — https://docs.oracle.com/en/cloud/saas/talent-management/25a/fauep/using-enhanced-talent-profiles.pdf
39. Oracle Docs, "Full File and Changes only Extract of Licenses and Certifications" — https://docs.oracle.com/en/cloud/saas/talent-management/fauep/full-file-and-changes-only-extract-of-licenses-and-certifications.html
40. Dayforce Help, "Review Your Training and Qualifications in Profile" — https://help.dayforce.com/r/documents/Dayforce-Learning-Guide/Review-Your-Training-and-Qualifications-in-Profile
41. 北森, "北森人事系统如何管理组织、员工与人事流程?" — https://www.beisen.com/res/3357.html
42. 北森官网, "合规管控人员资质" — https://www.beisen.com/
43. ServiceNow Docs, "Manage skills profile" — https://www.servicenow.com/docs/r/employee-service-management/talent-development-core/manage-skills-profile.html
44. INEO Mobility, "MoveTrack Global Compensation with Integrated Global Gross-Up and Shadow Payroll" — https://www.ineomobility.com/blog/ineo-expands-movetrack-global-compensation-capabilities-with-integrated-global-gross-up-across-100-countries/
45. American Medical Association, "AMA Initial and Reappointment Profiles" — https://www.ama-assn.org/practice-management/ama-credentialing-solutions/ama-initial-and-reappointment-profiles
46. HRSA, "Chapter 3: Clinical Staffing" — https://bphc.hrsa.gov/compliance/site-visits/site-visit-protocol/clinical-staffing
47. Independently.ai, "Global Independent Contractor Compliance" — https://independently.ai/
48. Microsoft Learn, "SAP SuccessFactors integration reference: global assignment" — https://learn.microsoft.com/en-gb/Entra/Identity/app-provisioning/sap-successfactors-integration-reference
49. xpath.global, "Assignment Planning" — https://xpath.global/assignment-planning

---

*本文为公开资料研究，不构成选型建议。动作名称、校验点与生效规则需在目标租户内逐项验证。*