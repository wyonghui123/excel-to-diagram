# Oracle Fusion HCM 与 Workday HCM 深度分析
## —— 人员模型、组织模型与编制

> 研究日期：2026-12-05
> 研究对象：Oracle Fusion Cloud HCM 与 Workday HCM 的**地基三件套**：人员模型、组织模型、编制模型
> 配套阅读：[Oracle Fusion 与 Workday HCM 对比研究报告](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)、[入转调离对象与流程细化](research-hcm-object-model-hire-transfer-exit-2026-12-05.md)、[Oracle Fusion 劳动力管理研究报告](research-fusion-workforce-management-2026-12-05.md)、[Workday 劳动力管理研究报告](research-workday-workforce-management-2026-12-05.md)
> 口径说明：本文是上一篇对比报告的专题下钻。**官方文档事实**来自 docs.oracle.com 与 doc.workday.com；凡属作者推导的结论均标注"分析判断"。本文不重复薪酬、招聘、时间缺勤的完整流程，只在必要处引用。

---

## 引言

HCM 的功能可以配置，地基不能换。

人员模型决定"一个人在企业里能被表达成几种身份"；组织模型决定"企业结构如何被切分与授权"；编制决定"一个岗位能不能进人、进几个人、谁批准"。这三块一旦建模错误，后续的招聘、薪酬、报表、权限、集成全部要返工——而且返工成本随数据量指数上升。

Oracle 与 Workday 在这三块上的差异，不是"字段多一个少一个"，而是**第一等公民不同**：

- Oracle 把**雇佣关系（Work Relationship）**做成一等公民：自然人可以有多段雇佣关系，每段关系绑定一个法人，关系下再挂多个任职[cite:1][cite:2]。
- Workday 把**工作者（Worker）**做成一等公民：一个 Worker 一个主职位，兼任用 Additional Job 表达，法人是职位上的组织属性，而不是独立的关系对象[cite:17]。

本报告按"人员 → 组织 → 编制 → 三者耦合"展开，每个部分给出：结构对照、场景推演、常见坑、自建建议。

---

## 1. 结论先行

1. **两家的"人"不是同一个概念**：Oracle 的 Person 是自然人，Work Relationship 是雇佣事实，Assignment 是任职事实；Workday 的 Worker 同时承担身份与任职，Pre-hire 是入职前的过渡态[cite:1][cite:19]。

2. **跨法人是分水岭**：Oracle 用 Global Transfer"终止旧关系 + 新建关系"表达跨法人调动，历史天然分段[cite:3]；Workday 用不同 Company 下的职位/额外职位表达，Worker 记录不断开[cite:17]。前者利于雇佣历史审计，后者利于人员视图统一。

3. **组织模型是"多棵树 vs 一棵主树"**：Oracle 是法人 → 业务单元 → 部门的静态结构，汇报关系落在任职上[cite:10]；Workday 的监督型组织树就是主组织，重组必须走 Reorganization Event[cite:14]。

4. **编制的实现方式完全不同**：Oracle 是"职位级预算 + 校验服务"——Position 上有 FTE、最大在岗人数、招聘状态，并在招聘/入职/调动/Offer 环节校验[cite:7][cite:8]；Workday 是"模式选择 + 招聘限制"——先选 Position Management 或 Job Management，再在职位或组织层设限制[cite:13]。

5. **Workday 没有独立的编制字段**：Create Position 文档没有 Headcount 字段，常态是一个 Position 承载一名在岗者，靠"职位数量 + 招聘限制 + Available for Overlap"间接表达编制[cite:15]。这与 Oracle 的 FTE/headcount 数值化编制是两种思路。

6. **两家的编制都可被"合法绕过"**：Oracle 的 Allow Overlap 允许在已达上限时继续进人（仅警告）[cite:7]；Workday 的 Job Management 本身不设系统上限，只能靠报表看实际人数[cite:13]。**编制控制最终是治理问题，不是系统开关。**

7. **"人数"至少有四种口径**：自然人、雇佣关系、任职、在岗职位。两家的报表都能出这四种数，混用就会对不上账。自建平台必须先把口径写进指标字典。

8. **自建平台的最小地基是七张表 + 一个服务**：person、employment、assignment、position、position_budget、org_unit、org_hierarchy，加一个独立的编制校验服务。三层人员模型 + 职位级预算 + 独立汇报边，是两家设计中可组合出的最稳方案（分析判断）。

---

## 2. 人员模型

### 2.1 结构对照

```text
Oracle：
Person（自然人，全局唯一）
 └─ Work Relationship（雇佣关系，绑定 Legal Employer / 发薪法人）
     ├─ Assignment（主任职，必填）
     └─ Assignment（兼任，可选，独立职位/薪酬/工时/地点/经理）

Workday：
Worker（统一身份；Employee / Contingent Worker；入职前为 Pre-hire）
 ├─ Primary Job（唯一；绑定 Supervisory Organization / Position 或 Job）
 └─ Additional Job（可选；可跨监督组织、跨 Company、独立薪酬与工时）
```

关键点：

- Oracle 的一条 Work Relationship 至少一个 Assignment，且必须指定一个**主任职**；存在多条关系时，"总体主任职"取主要关系中的主任职。Pending Worker 与 Offer 类关系本身是 nonprimary，但其内部 Assignment 仍创建为 primary[cite:2]。
- 每个 Oracle Assignment 独立承载职位、薪酬、工资、经理、工时、地点，因此兼任可以完全不同于主任职[cite:2]。
- Workday 的 Additional Job 可以换监督组织、换薪酬率、换排班工时、换地点，但 Worker 只有一个 primary job[cite:17]。
- Workday 的 Contingent Worker 也可有多个 Job，转正式员工走 Convert to Employee：要求合同有效且无未来终止/入职，合同结束、按 Hire Date 生效[cite:18]。

### 2.2 不变量对照

| 不变量 | Oracle | Workday |
|---|---|---|
| 自然人唯一性 | Person 全局唯一 | Worker 全局唯一 |
| 雇佣关系数量 | 1:N，可多法人 | 无独立对象；多法人靠多 Company 职位 |
| 任职数量 | 1:N Assignment，必有一个 primary | 1 primary + N additional job |
| 法人绑定 | 关系级绑定 Legal Employer[cite:1] | 职位级携带 Company（缺省取监督组织）[cite:17] |
| 薪酬绑定 | 关系级发薪法人（PSU）[cite:12] | 职位级 Pay Group |
| 权限粒度 | Assignment-Level Security[cite:2] | Security Group + 角色 + 组织范围[cite:22] |
| 临时工 | Contingent Worker 是关系类型之一[cite:1] | Contingent Worker 是 Worker 类型，独立合同[cite:18] |
| 入职前状态 | Pending Worker（关系类型）[cite:1] | Pre-hire[cite:19] |
| 离职 | 终止关系及全部任职[cite:3] | Terminate 业务流程，可保留 former worker 记录 |
| 返聘 | 新建 Work Relationship | Rehire 业务流程，复用 Worker 记录 |

### 2.3 七个场景推演

| 场景 | Oracle 落法 | Workday 落法 | 主要风险 |
|---|---|---|---|
| **一人多法人**（集团两家公司同时任职） | 两条 Work Relationship，各自 Assignment；各自绑定发薪法人[cite:1][cite:2] | 同一 Worker 的 Additional Job 放在另一 Company 的职位上[cite:17] | Oracle 报表要按关系聚合；Workday 要防止"主职位归属"歧义 |
| **兼任 / 双线** | 同一关系下多 Assignment，各自经理与薪酬[cite:2] | Additional Job + Matrix Organization 虚线[cite:17] | 两家都要明确"哪条任职计入编制" |
| **全球调动** | Global Transfer：终止旧关系、新建关系[cite:3] | 换职位/换 Company，Worker 不断开；或结束旧职位新增职位（分析判断） | Oracle 历史分段清晰但需合并视图；Workday 连续性好但雇佣段不独立 |
| **临时工转正** | 结束 Contingent Worker 关系，新建 Employee 关系（分析判断，官方未单列转换流程） | Convert to Employee：合同结束 + Hire Date 入职[cite:18] | 工龄、福利资格、编制占用如何衔接 |
| **离职返聘** | 新建 Work Relationship，历史关系保留 | Rehire 业务流程，Worker 记录复用 | 司龄计算口径与 Do-Not-Rehire 标记 |
| **候选人 → 入职** | Offer 接受后创建三件套 | Pre-hire 先生成，Hire 流程转正[cite:19] | 入职前系统访问与数据可见性 |
| **借调 / 派驻** | 新增 Assignment 或新增关系（取决于是否换法人） | Additional Job（不换法人）或新职位 | 编制归属与成本分摊容易错 |

### 2.4 建模代价

**Oracle 三层模型**

- 收益：多法人、多关系、多任职原生支持；跨法人调动历史清晰；按任职授权天然支持矩阵管理[cite:2]。
- 代价：任何"全集团人数"报表都要先定义聚合层级；主任职概念需要在 UI 与接口中反复解释；关系切换（Global Transfer）会产生两条记录，外部系统对接要处理"同一人两段 ID"。

**Workday 两层模型**

- 收益：人员视图统一，一个 Worker 一条主线；兼任用 Additional Job 扩展，模型轻[cite:17]。
- 代价：跨法人雇佣没有独立对象，历史分段依赖职位与 Company 变更记录；编制与雇佣关系解耦，容易出现"人在编不在、编在人不在"的口径争议（分析判断）。

### 2.5 自建 schema 建议

| 表 | 关键字段 | 约束 |
|---|---|---|
| `person` | person_id、姓名、证件、出生日期 | 全局唯一，不承载雇佣状态 |
| `employment` | employment_id、person_id、legal_entity_id、start_date、end_date、status、is_primary | 同一 person 可有 N 条；同法人同期间不重叠 |
| `assignment` | assignment_id、employment_id、position_id、job_id、grade_id、location_id、manager_id、start_date、end_date、effective_seq、is_primary | 每条 employment 至少一条 primary |
| `position` | position_id、org_unit_id、job_id、grade_id、position_type（single/shared）、fte、headcount_limit、hiring_status | shared 时 headcount_limit ≥ 1 |
| `position_budget` | position_id、period、budgeted_fte、approved_flag | 按预算期版本化 |
| `org_unit` | org_unit_id、type（legal/bu/dept/cost_center/location）、parent_id、effective_from/to | 类型枚举固定 |
| `org_hierarchy` | ancestor_id、descendant_id、depth、hierarchy_type（legal/management/reporting） | 闭包表，支持多棵树 |

**两条硬约束**：

1. `assignment` 必须有 `effective_seq`——同一天多次变更靠序号排序，否则回溯失真（借鉴 Oracle Date Effectivity）[cite:11]。
2. 汇报关系单独成边（`assignment.manager_id` 或独立 `reporting_edge` 表），不要让"部门调整"顺带改人员主数据。

---

## 3. 组织模型

### 3.1 组织类型清单

| 组织类型 | Oracle | Workday | 说明 |
|---|---|---|---|
| 法人 / 发薪主体 | Legal Employer[cite:1] | Company[cite:14] | 决定雇佣与发薪 |
| 业务单元 | Business Unit[cite:10] | 无直接对应，常用 Company 下层级或自定义组织 | 管理核算边界 |
| 部门 | Department[cite:10] | 监督型组织（主组织）[cite:14] | **语义不同**：前者是静态架构，后者是汇报树 |
| 成本中心 | Cost Center（成本分配维度） | Cost Center[cite:14] | 都独立成层级 |
| 地点 | Location[cite:10] | Location[cite:14] | 物理地点 |
| 区域 | 自定义 | Region（职责区域，非工作地点）[cite:14] | Workday 明确区分区域与地点 |
| 矩阵 / 虚线 | 经理字段 + 自定义 | Matrix Organization[cite:14] | Workday 显式建模 |
| 薪酬组 | Payroll Relationship 的法人绑定[cite:12] | Pay Group[cite:13] | 发薪分组方式不同 |
| 共享引用数据 | Reference Data Set[cite:10] | 无直接对应 | Oracle 用集合隔离部门/职务/地点 |

### 3.2 三棵树

任何集团 HCM 都至少要维护三棵树：

| 树 | 回答的问题 | Oracle 落点 | Workday 落点 |
|---|---|---|---|
| **法律树** | 谁是雇主、谁发薪、谁承担合规 | Legal Employer + PSU[cite:1][cite:12] | Company[cite:14] |
| **管理树** | 预算、成本、编制归谁 | Business Unit → Department[cite:10] | 监督型组织 + Cost Center[cite:14] |
| **汇报树** | 谁向谁汇报、谁审批 | 任职上的经理字段[cite:2] | 监督型组织本身[cite:14] |

**关键差异**：Oracle 的汇报关系是"人身上的一条边"，组织调整与汇报调整可以分离；Workday 的汇报关系就是组织树，**改汇报往往意味着改组**，所以必须走 Reorganization Event 并统一生效日[cite:14]。

> 分析判断：对于"组织架构频繁调整、但人员汇报相对稳定"的企业，Oracle 的分离式建模更省事；对于"汇报关系就是管理抓手"的企业，Workday 的组织树更直观。

### 3.3 重组的两种语义

| 维度 | Oracle | Workday |
|---|---|---|
| 重组动作 | 调整部门层级、职位归属、任职 | Reorganization Event[cite:14] |
| 生效方式 | 生效日期 + 生效序号[cite:11] | 生效日 + 业务流程驱动[cite:20][cite:21] |
| 历史保留 | 时态记录，可回溯 | 组织事件与业务流程历史 |
| 人员移动 | Transfer / Global Transfer[cite:3] | Move Worker / Change Job 业务流程 |
| 风险 | 批量调整容易漏改任职 | 事件拆分不当会造成组织与人员不一致 |

### 3.4 矩阵与虚线汇报

- Oracle：经理字段只表达一条主汇报；虚线靠自定义关系或矩阵组织扩展，报表需自行拼接（分析判断）。
- Workday：Matrix Organization 显式建模，允许一个 Worker 同时属于多个矩阵组织，但不取代主管的最终权限[cite:14]。
- 自建建议：把汇报边建成"类型 + 权重"的独立表（primary / dotted / functional），避免把矩阵关系塞进人员主表。

### 3.5 组织与权限

| 维度 | Oracle | Workday |
|---|---|---|
| 权限载体 | 角色 + 授权 + 按任职的数据权限[cite:2] | Security Group（user / role / aggregation）[cite:22] |
| 组织隔离 | Reference Data Set[cite:10] | 组织范围 + 安全组聚合 |
| 经理可见范围 | 向自己汇报的 Assignment[cite:2] | 监督组织范围 + 矩阵角色 |
| 常见坑 | 跨法人数据默认不可见，报表需授权 | 安全组聚合规则变更会影响历史可见性 |

---

## 4. 编制

### 4.1 四种编制口径（先统一语言）

| 口径 | 定义 | Oracle 载体 | Workday 载体 |
|---|---|---|---|
| **预算编制** | 预算批准了多少 FTE | Position 的 FTE / 预算字段[cite:7] | Position 的 FTE（可选启用）/ 财务预算 |
| **已批准职位** | 已批准可招的职位数 | Position Hiring Status = Approved[cite:8] | Open + Approved Position[cite:16] |
| **在岗** | 实际占用编制的人 | Assignment 数（按职位聚合） | Position 上的在岗者[cite:15] |
| **可用** | 还能招几个 | Vacant FTE / 剩余 headcount[cite:8] | Open Position / Available for Overlap[cite:15] |

> **这四个数在任何系统里都不会自动相等**。预算编制是财务口径，已批准职位是 HR 口径，在岗是 payroll 口径，可用是招聘口径。自建平台必须分别建账，而不是用一个 `headcount` 字段打天下。

### 4.2 Oracle：职位级预算 + 校验服务

**职位侧的关键字段与规则**：

- **Position Type**：Single Incumbent 必须 FTE ≤ 1 且 headcount = 1；Shared 必须给 FTE，headcount ≥ 1，可多人在岗，上限由 headcount 表达[cite:7]。
- **Hiring Status**：官方文档可见 Approved / Proposed / Frozen 三个值；Offer 只认 Approved，排除 Proposed 与 Frozen。"Closed"未在职位招聘状态中找到，职位另有独立的 Active/Inactive 状态[cite:8]。
- **FTE / Headcount**：两者都是职位预算值，不是实际在岗数；FTE 用于空缺 FTE 校验，headcount 是最大在岗人数[cite:7][cite:9]。
- **Allow Overlap**：允许在已达上限时继续进人，仅告警不阻断[cite:7]。
- **Position Synchronization**：开启后，部门、职务、地点、职级、职务阶梯、经理、全职/兼职、常规/临时、任职类别、FTE 与工时、起止时间、试用期、工会/集体协议、映射弹性域等会从职位同步到任职；可配置哪些字段允许任职覆盖；职位侧为空的属性不同步[cite:4][cite:5][cite:6]。

**校验链**：

```text
Position（Approved，FTE/headcount 有余额）
   ↓ 校验
Requisition / Offer（只搜 Approved；提交与延长时校验；接受后不再拦截）[cite:8]
   ↓ 校验
Hire / Convert Pending Worker（同一套空缺校验）[cite:8]
   ↓ 校验
Transfer（内部调动也占用目标职位编制）[cite:8]

任一环节可被 Allow Overlap / 校验开关绕过 → 必须有报表兜底[cite:7]
```

### 4.3 Workday：模式选择 + 招聘限制

**两种模式必须先选**：

| 维度 | Position Management（PM） | Job Management（JM） |
|---|---|---|
| 编制载体 | 每个 Position 的 hiring restrictions[cite:13] | 监督组织层的 hiring restrictions[cite:13] |
| FTE | 可选启用（Position Restrictions 上的 Scheduled/Default Weekly Hours 与 FTE）[cite:13] | 不按职位管理 |
| 系统上限 | 由职位数量与限制表达 | **无系统 job 数量上限**，只能报表看实际人数[cite:13] |
| 招聘前提 | 必须有 open、approved 的 Position 才能 hire / promote / transfer[cite:16] | 按组织限制招聘 |
| 适用 | 编制严格、岗位可控 | 快速扩张、岗位灵活 |

**生命周期与规则**：

- 每个监督组织有且只有一个 staffing model；同一层级可混用 PM 与 JM；子组织继承、可改，但**一旦建了 Position 或设了 Hiring Restriction 就不能再改**[cite:13]。
- Create Position 文档没有独立 Headcount 字段；常态一个 Position 承载一名在岗者，只有 "Available for Overlap" 允许在任者未离职时并行补位[cite:15]。
- 关闭职位（Close Position）后永久不可用于 staffing，不能重开；有 open requisition 时不能关闭；临时停用应使用 Freeze；Close Date 是最后可 hire / move 的日期[cite:15]。
- 不能为 frozen / closed 的职位建 requisition；requisition 的 Recruiting Start Date 起职位才可用于面试 / pre-hire（须 Open、Availability Date 已到、非 overlap）[cite:16]。
- 一个 opening 只能对应一个 requisition（PM）[cite:16]。

### 4.4 校验链对照

| 环节 | Oracle | Workday（PM） | Workday（JM） |
|---|---|---|---|
| 需求创建 | 关联职位，校验招聘状态 | 必须 Open + Approved Position[cite:16] | 校验组织招聘限制 |
| Offer | 只搜 Approved 职位；提交/延长时校验[cite:8] | 职位可用且未超限 | 组织限制内 |
| 入职 | Hire / Convert 走空缺校验[cite:8] | 必须有 open approved position | 组织限制内 |
| 调动 | Transfer 占目标职位编制[cite:8] | Promote / Transfer 需 open position[cite:16] | 目标组织限制内 |
| 超编 | Allow Overlap 仅告警[cite:7] | Overlap 允许并行补位[cite:15] | 系统不限，靠报表 |

### 4.5 常见坑（两家共通）

1. **把预算编制当在岗数**：FTE 是预算值，不是人头数[cite:7]。
2. **共享职位不设上限**：Shared Position 不给 headcount，等于放弃控制[cite:7]。
3. **用 Overlap 解决所有超编**：告警会被忽略，最终无人看报表[cite:7][cite:15]。
4. **Position Synchronization 反向覆盖**：职位改字段会覆盖任职，未配置可覆盖项时人工调整会丢[cite:6]。
5. **JM 以为有上限**：Job Management 没有系统 job 数量上限[cite:13]。
6. **关闭职位想重开**：Workday 关闭不可逆，只能新建[cite:15]。
7. **中途切换 PM / JM**：建过职位或限制后不可切换[cite:13]。
8. **跨法人编制归属不清**：Oracle 按职位所在组织，Workday 按职位 Company；集团汇总前必须先定归属规则[cite:17]。

### 4.6 自建编制设计

**表结构**：

| 表 | 作用 | 关键点 |
|---|---|---|
| `position` | 岗位主数据 | type、fte、headcount_limit、hiring_status、org_unit_id |
| `position_budget` | 预算编制 | 按预算期版本化，区分 budgeted / approved |
| `occupancy` | 在岗占用 | assignment_id、position_id、start/end、占用 FTE |
| `headcount_ledger` | 编制流水 | 事件：create / approve / freeze / close / fill / vacate，可回溯 |
| `validation_rule` | 校验规则 | 环节（req/offer/hire/transfer）、阈值、阻断或告警 |

**事件设计**：

```text
position.created → position.approved → requisition.opened
→ offer.extended → occupancy.created（占用）→ occupancy.ended（释放）
position.frozen / position.closed（不可逆）→ 校验服务同步更新可用量
```

**三条原则**：

1. **占用与释放成对记账**，用流水而不是直接改余额，才能解释"为什么这个月少了 3 个编"。
2. **校验服务独立**，招聘、入职、调动都调用同一个服务，避免三处规则不一致。
3. **告警与阻断分离**：超编默认告警，只有预算硬约束才阻断；否则业务会绕过系统。

---

## 5. 三者耦合：场景 × 影响矩阵

| 场景 | 人员模型影响 | 组织模型影响 | 编制影响 |
|---|---|---|---|
| 一人多法人 | 需多雇佣关系或跨 Company 职位[cite:1][cite:17] | 法律树必须独立于管理树[cite:10][cite:14] | 编制归属按法人拆分 |
| 兼岗 | 多 Assignment / Additional Job[cite:2][cite:17] | 可能跨监督组织 | 占用多份编制或按比例分摊 |
| 全球调动 | 关系终止+新建（Oracle）[cite:3] | 法人、业务单元、地点同时变 | 释放原编制、占用新编制 |
| 临时工转正 | 关系类型切换 / Convert[cite:18] | 监督组织可能不变 | 临时工是否占编需先定义 |
| 组织重组 | 汇报边调整 | Reorg Event / 部门调整[cite:14] | 职位归属迁移，编制余额随之搬移 |
| 超编招聘 | 无 | 无 | 告警/阻断策略[cite:7][cite:13] |
| 共享岗位 | 多任职挂同一职位[cite:7] | 无 | headcount 上限必须显式设置 |

---

## 6. 选型与自建决策清单

1. 集团是否存在**同一人多法人同时任职**？是 → 优先三层人员模型。
2. 是否需要**按任职授权**（矩阵经理、跨部门兼任）？是 → 权限必须落到 Assignment。
3. 组织调整频率是否高于人员汇报调整频率？是 → 汇报边与组织树分离。
4. 编制是**预算驱动**还是**岗位驱动**？前者需要 position_budget，后者只需 headcount_limit。
5. 是否能接受"关闭职位不可逆"？不能 → 自建需设计 freeze / close 两态。
6. 招聘、入职、调动是否共用**同一套编制校验**？否 → 一定会出现口径冲突。
7. 是否需要**雇佣历史分段**（全球调动、返聘、临时工转正）？是 → 关系表必须有起止日期与序号。
8. 报表的"人数"默认口径是什么？必须先定义，再建指标。
9. 矩阵/虚线汇报是否要参与审批？要 → 汇报边需带类型与权重。
10. 是否允许超编？允许 → 必须配套超编报表与责任人，否则等于没有编制管理。

---

## 7. 结论

1. **Oracle 赢在"关系"，Workday 赢在"视图"**：多法人、多雇佣段、按任职授权，Oracle 的模型更硬；统一人员视图、轻量兼任、组织即汇报，Workday 的模型更顺（分析判断）。

2. **组织模型的差异本质是"汇报是不是组织"**：Oracle 说不是，Workday 说是。这句话决定了重组流程、权限范围与报表口径。

3. **编制不是字段，是账本**：预算、批准、在岗、可用四本账；两家都只提供了其中一部分，剩下要靠报表与治理补齐。

4. **两家的编制控制都可被绕过**：Allow Overlap、Job Management 无上限、校验开关——系统只能提示，不能替代预算纪律[cite:7][cite:13]。

5. **自建平台的最优组合**：三层人员模型 + 多棵树组织 + 闭包表汇报边 + 职位级预算 + 编制流水 + 独立校验服务。这套组合不是任何一家的原样复制，而是两家设计的最小公倍数（分析判断）。

---

## 8. 资料缺口

1. Oracle "Number of Incumbents Validation" 的完整开关组合与各环节拦截行为，公开文档分散，需在租户内验证[cite:8]。
2. Workday Position 的 FTE 启用方式与报表口径，官方文档未给出统一指标定义[cite:13]。
3. 两家"临时工是否占用编制"均无统一官方口径，取决于客户配置。
4. Oracle 共享职位（Shared Position）在薪酬与工时上的实际处理，文档描述有限[cite:7]。
5. Workday 跨法人多职位的薪酬与社保归属，需按国家逐项验证[cite:17]。

---

## 9. 参考来源

1. Oracle Docs, "Hire an Employee" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/hire-an-employee.html
2. Oracle Docs, "Assignments" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/assignments.html
3. Oracle Docs, "Transfer Actions" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/transfer-actions.html
4. Oracle Docs, "Position Synchronization" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/position-synchronization.html
5. Oracle Docs, "How Assignment Values Are Inherited from Position" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/how-assignment-values-are-inherited-from-position.html
6. Oracle Docs, "How Position Synchronization Impacts Assignments" — https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/how-position-synchronization-impacts-assignments.html
7. Oracle Docs, "Guidelines for Loading Positions" — https://docs.oracle.com/en/cloud/saas/human-resources/fahbo/guidelines-for-loading-positions.html
8. Oracle Docs, "Configure Job Offers to Respect Positions" — https://docs.oracle.com/en/cloud/saas/talent-management/faimh/configure-job-offers-to-respect-positions.html
9. Oracle Docs, "HR_ALL_POSITIONS_F" — http://docs.oracle.com/en/cloud/saas/human-resources/23a/oedmh/hrallpositionsf-5032.html
10. Oracle Docs, "Implementing Global Human Resources" — https://docs.oracle.com/en/cloud/saas/human-resources/25a/faigh/implementing-global-human-resources.pdf
11. Oracle Docs, "Using Common Features for HCM"（Date Effectivity）— https://docs.oracle.com/en/cloud/saas/human-resources/23d/faucf/using-common-features-for-hcm.pdf
12. Oracle Docs, "Administering Payroll for China"（Payroll Relationship / PSU）— https://docs.oracle.com/en/cloud/saas/human-resources/24b/faach/administering-payroll-for-china.pdf
13. Workday Docs, "Staffing Models" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/staffing-models.html
14. Workday Docs, "Organizations and Hierarchies" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/organizations-and-hierarchies.html
15. Workday Docs, "Maintain Positions" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/maintain-positions/vqu1652492621549.html
16. Workday Docs, "Job Requisitions" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/job-requisitions/dan1370797162029.html
17. Workday Docs, "Multiple Jobs" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/multiple-jobs/tzk1627353274931.html
18. Workday Docs, "Contingent Worker Staffing" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contingent-worker-staffing/dan1370797156671.html
19. Workday Docs, "Pre-hire Tracking" — https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/pre-hire-tracking/dan1370796748845.html
20. Workday Docs, "Prepare for Hire"（Effective Dating）— https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/prepare-for-hire.html
21. Workday Docs, "Business Process Framework" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/business-process-framework.html
22. Workday Docs, "Configurable Security Framework" — https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/configurable-security-framework.html

---

*本文为公开资料研究，不构成选型建议。编制开关、校验节点与本地化处理需在目标租户内逐项验证。*