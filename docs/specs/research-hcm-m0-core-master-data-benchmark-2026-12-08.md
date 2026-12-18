# HCM 基础主数据与入转调离：头部产品对标研究

> [EM-P1 边界注记 2026-12-18]（spec-masterdata-enterprise-followup-2026-12-18）：`org` vs `org_unit` 双轨边界、`skill` / `skill_requirement` owner 以本 spec S2/S6 裁定为准；不合并对象。

> v1.0 · 2026-12-08 · 性质：**研究报告（支撑 M0 决策）**
> 范围：Workday HCM、SAP SuccessFactors Employee Central、Oracle Fusion HCM、中国产品（北森、飞书 People、钉钉智能人事、金蝶 s-HR）、中端 SaaS（BambooHR、HiBob、Rippling）在组织/岗位/职级主数据、编制、入转调离、试用期与生效日上的建模方式；不覆盖薪酬计算、考勤排班、招聘全流程与商业定价。

---

## 1 研究范围与方法

**目标**：为 M0「基础主数据 + 入转调离」回答四个结构性问题——人员模型几层、编制锚在哪、跨法人调动怎么表达、试用期与生效日挂在哪。

**对照基线（本项目现状）**

| 领域 | 现状 |
|---|---|
| 人员 | party(person) → employees，薄雇佣一行=一段法人雇佣；status 仅 active/inactive/terminated；position、job_grade 为字符串 |
| 组织 | org（兼安全组织）+ org_legal_entity；无 HR 组织树/闭包表 |
| 编制 | headcount_check_service 六个校验点；容量由调用方传 budgeted_fte；无 position_budget |
| 流程 | process_instance 状态机 + journey/journey_task；缺 hire/transfer/terminate 业务命令与生命周期事件 |
| 计划新增 | org_unit 树、job_family/job_grade/position、employment/assignment 三层、probation、object_change_log、四命令 |

**方法**：官方文档优先（doc.workday.com、docs.oracle.com、SAP 官方与 SAP Press、厂商帮助中心），实施/培训材料仅用于补充操作细节。正文以 `[n]` 标注来源，来源见第 5 节；凡推断均标「分析判断」，检索不到的一律写「未检索到公开细节」。

---

## 2 产品逐一拆解

### 2.1 Workday HCM

一句话：Job Catalog 管「岗位模板」，Supervisory Organization 管「汇报树」，Position/Job 管「坑位」，Business Process 管「变更」。

> 逐项深入拆解（对象模型、Correct/Rescind、Position vs Job Management、BP 事件与权限）见[专项深挖报告第 3 节](research-hcm-m0-sap-workday-deep-dive-2026-12-08.md)。

| 维度 | 建模方式 |
|---|---|
| (a) 主数据与关系 | Job Family Group → Job Family → Job Profile；Job Profile 含 job code、management level、job classification、compensation grade、pay rate type 等，字段全部生效日管理[1][12]。Worker 必须落在某个 Supervisory Organization 的一条 Job 上，只能有一条 primary job，可在其他 Sup Org 追加 additional job[13][4]。Company、Cost Center、Region、Location 是独立 worktag/层级，不等于汇报组织[9]。 |
| (b) 调动 | 统一走 Change Job BP：Start 段填生效日、原因、经理、Sup Org、地点，再填薪酬与职位段；转岗/晋升/降职同一入口；晋升为管理者时可顺带新建 Sup Org；Position Management 下职位可随人移动[3][2]。Workday 没有「法人雇佣」独立对象，跨法人实务上是改 Job 上的 Company worktag（分析判断）。 |
| (c) 试用期 | Probation Period 是 Worker 维度对象（Staffing 域下），含类型、原因、起止日；Manage Probation Period BP 含 Review 步骤，规则可自动排评审日；离职 BP 有 "Review Probation Period" 触发动作，不直接改写 Job（分析判断）[5][6]。 |
| (d) 生效日与历史 | 所有 staffing 事件带 effective date，可为过去/现在/未来；更正日期不得早于前一事件、晚于后一事件；Job Profile 亦按生效日取「最近生效」版本；未来事件可 Rescind，需按生效日倒序撤销[10][11][12]。 |
| (e) 编制 | 未检索到独立「职位预算表」。Position Management 逐职位控制：可报开放/已填、给空缺职位挂成本中心/公司/区域、跟踪职位历史；Job Management 只在 Sup Org 层设招聘限制，无系统上限，只能报当前人数[2]；离职时勾选 Close Position 才会关闭并释放职位[8]。 |
| (f) 流程与集成 | 每个人员动作都是一个 BP（步骤可含审批、待办、子流程），事件带生效日、可 Correct/Rescind；招聘限制与 Job Family 可作为 BP 条件规则与资格规则输入[1][7][11]。 |

### 2.2 SAP SuccessFactors Employee Central

一句话：组织是一串 foundation object，岗位结构是另一串 MDF 对象，Position 才是可占用的「坑」。

> 逐项深入拆解（MDF 行版本、Position 控制、跨法人 Terminate+Rehire、Global Assignment、试用期规则、RBP）见[专项深挖报告第 2 节](research-hcm-m0-sap-workday-deep-dive-2026-12-08.md)。

| 维度 | 建模方式 |
|---|---|
| (a) 主数据与关系 | Legal Entity → Business Unit → Division → Department → Cost Center，Location 独立[17][18][19]。岗位结构常见为 Job Function → Job Family → Job Classification（岗位代码），均为生效日 MDF 对象[15][16]。Position 是可空缺/在岗/冻结/预建的具体节点，有独立 Reports To，可建职位层级并维护 FTE 与在岗人[25][14]。 |
| (b) 调动 | Transfer 事务改 Job Information（职位、组织、岗位代码、薪级），带生效日；同一人可有多段 Employment，终止可只针对其中一段[21]。跨法人/国际调动实务为「旧法人终止 + 新法人 Rehire with New Employment」，临时外派用 Global Assignment（实施文档口径）[24]。 |
| (c) 试用期 | 试用期是 Job Information 上的 Probation End Date 字段，靠 Business Rule / 工作流计算与延长，不是独立对象；评审多用表单流程实现[22][23]。 |
| (d) 生效日与历史 | MDF 全面生效日；查询用 asOfDate / fromDate；变更不覆盖，新增行并把上一行结束日设为新起始日前一天，当前行结束日为 9999；审计记录变更，但不保留「当时所知」的报表快照[20]。 |
| (e) 编制 | Position 携带 FTE、在岗人同步与职位层级，可维护「稳定编制区」（Stable Headcount Area）；未检索到独立预算表，编制以 Position 数 × FTE 表达[14][25]。 |
| (f) 流程与集成 | Hire / Rehire / Transfer / Termination 事务 + 工作流；事件可经 Intelligent Services / Integration Center 触发下游（实施文档案例）[22][24]。 |

### 2.3 Oracle Fusion HCM

一句话：三层人员模型 + 日期生效版本表 + 动作/原因，是三家国际厂商中语义最接近「数据库」的一套。

| 维度 | 建模方式 |
|---|---|
| (a) 主数据与关系 | Person → Work Relationship（绑定 Legal Employer、发薪主体）→ Employment Terms（三层模型）→ Assignment（职位、职务、职级、地点、经理、薪酬）[29][30]。每条记录含 Effective Start/End Date、Effective Sequence、Latest Change，同日多次变更可排序[35]。 |
| (b) 调动 | Transfer：只改当前 Assignment；Local and Global Transfer：不改法人=本地调动，改法人且选永久=全球调动，会结束全部 Assignment、结束旧 Work Relationship、在新法人新建 Work Relationship；Global Temporary Assignment（借调）：挂起原 Assignment 与发薪关系，不新建关系，需预先在新法人建好 WR 与主任职[26][27]。 |
| (c) 试用期 | 试用期挂在 Assignment：Start Probation / End Probation 属 Change Assignment 动作，写 Probation Period 与 Probation End Date 字段；无前序 Start Probation 时 End 动作不可用（Redwood 已放宽部分限制）[36][37]。 |
| (d) 生效日与历史 | 典型 date-track：生效日 + 生效序号 + 最新变更标记；动作/原因不可删除，只能设结束日期使其失效；终止 Assignment 需写 TerminateAssignmentFlag、TerminationDate 等字段[33][35][38]。 |
| (e) 编制 | 最强证据：Position Budget 同时管 FTE 与 Headcount；全局配置「Number of Incumbents Validation」控制是否强制；职位级 Allow Overlap 控制是否可超编；校验在 Position 与 Worker Assignment 两层执行，可警告或阻断[31][32]。 |
| (f) 流程与集成 | 一切变更抽象为「Action + Action Reason + 生效日」，离职与调动都是 Assignment/Work Relationship 上的动作；动作码可驱动下游（如 EMPL_END_PROBATION）[33][34][37]。 |

### 2.4 中国产品

#### 2.4.1 北森 Beisen

| 维度 | 建模方式 |
|---|---|
| (a) 主数据与关系 | 多维组织并行：行政架构、业务架构、成本中心、项目团队、虚拟组织；岗职务体系把岗位、职务、职级序列化，另有任职资格；编制规划、占用、缺口在系统内可查[39][40]。 |
| (b) 调动 | 入转调离一体化流程，调动函走电子签并留痕；跨法人/跨公司的表达未检索到公开细节。 |
| (c) 试用期 | 转正管理：预设试用期评估维度与标准，管理者在线考核，结果关联转正定级、调薪与培训[41]。 |
| (d) 生效日与历史 | 异动记录可查；生效日字段与历史版本机制未检索到公开细节。 |
| (e) 编制 | 支持集团总量强管控到业务单元弹性自管理；总部设总量，新增编制申请自动校验，超编预警甚至阻断；可按组织/岗位/职务维度看编制[39][42]。 |
| (f) 流程与集成 | 全场景电子签嵌入入职合同、续签、调动函、离职证明；离职证明自动生成、移动端一键申请[41]。 |

#### 2.4.2 飞书 People / 钉钉智能人事 / 金蝶 s-HR

| 维度 | 飞书 People | 钉钉智能人事 | 金蝶 s-HR |
|---|---|---|---|
| (a) 主数据与关系 | 组织页维护部门、职务、职级、序列、工作地点、公司[43] | 员工档案 + 组织；员工状态仅「正式/试用」两值，不可自定义[49] | 组织主数据 + 岗位 + 编制；组织可新设/变更/拆分/合并/封存[51][52] |
| (b) 调动 | 手动或员工申请，填调动类型、生效日期、调动后工作信息，生成异动记录[44] | 预置调岗审批，审批通过回写档案[48] | 调动区分公司内与公司间；可配置跨公司是否产生调整记录，组织/职位/员工产生相应记录[53] |
| (c) 试用期 | 手动确认或审批转正，按转正日期自动提醒[45] | 确认入职时填试用期并自动生成转正日期；未填则不生成并弹窗提醒[50] | 转正到期、合同到期、生日提醒[51] |
| (d) 生效日与历史 | 调动填生效日期，到期自动生效[44][45] | 审批通过即按单据更新档案；生效日机制未检索到公开细节 | 组织/岗位调整自动生成组织、岗位与任职历史[52][54] |
| (e) 编制 | 编制规划与招聘需求关联，提报时超编校验，可配置允许或禁止继续提报；Offer 前强弱管控[46][47] | 未检索到公开细节 | 组织/职位/用工关系多维编制表，可按月/年编制；上级汇总下级；编制控制线（上限）超限不允许[52] |
| (f) 流程与集成 | 审批流 + 人事异动记录，一键发起转正/调岗/离职[44][45] | 钉钉审批套件，表单字段从档案读取，审批通过回写档案[48] | 入转调离退业务流程 + 劳动合同事务管理[51] |

### 2.5 中端 SaaS：BambooHR / HiBob / Rippling

| 维度 | BambooHR | HiBob | Rippling |
|---|---|---|---|
| (a) 主数据与关系 | 单一 employee 记录 + Job Information / Employment Status / Compensation 等历史表；无 Position 对象，部门与地点是字段（未检索到职位/编制建模）[55][56] | Employee 字段 + Lifecycle 表；生命周期条目带生效日[57][58] | 员工档案 + 变更事件流；事件含入职、档案字段更新、计划变更、离职、日期变更[59] |
| (b) 调动 | 向 Job Information 表追加新行表达转岗/晋升，保留旧行[55][56] | 通过 Lifecycle/Flows 变更，按生效日生效[57] | 计划变更（scheduled worker change），区分保存日与生效日[59] |
| (c) 试用期 | 未检索到原生 probation 对象，通常用自定义字段/表 | 未检索到公开细节 | 未检索到公开细节 |
| (d) 生效日与历史 | 表级历史 + 审计轨迹（含 Employment Status Effective Date）[55][56] | 生命周期事件在生效日 00:00 触发，回溯查询按生效日[57] | 双时间戳：applied_on（保存/批准）与 effective_on（生效，可过去/未来），可拼完整时间线[59] |
| (e) 编制 | 未检索到 | 未检索到 | 未检索到 |
| (f) 流程与集成 | REST API 按表读写[55] | Webhook：employee.joined / left / activated / inactivated[58] | 变更事件 API，可用于审计与账号开通/回收对账[59] |

---

## 3 对标矩阵

| 产品 | 对象模型 | 调动 | 试用期 | 生效日 | 编制 | 流程 |
|---|---|---|---|---|---|---|
| Workday | Worker → Job（Position 可选）+ Job Catalog | Change Job BP；跨法人改 Company worktag | Worker 级 Probation 对象 + 独立 BP | 事件级 effective date，可未来/可撤销 | 无预算表；Position Management 逐职位或 Job Management 组织级限制 | BP 框架，审批/待办/子流程 |
| SAP SF EC | Legal Entity→BU→Division→Dept + Job Family/Classification + Position | Transfer 改 Job Information；跨法人终止+新 Employment | Job Information 上的试用期结束日字段 | MDF 全量生效日，不覆盖旧行 | Position 的 FTE/在岗人/职位层级 | 事务 + 工作流 + 事件集成 |
| Oracle Fusion | Person → Work Relationship → Terms → Assignment | 本地/全球调动/全球临时借调三分 | Assignment 上的 Start/End Probation 动作 | 生效日+序号+最新变更标记 | Position Budget：FTE + Headcount + 超编策略 | Action/Action Reason 驱动 |
| 北森 | 多维组织 + 岗职务职级 + 编制 | 入转调离流程，调动函电子签 | 转正考核关联定级/调薪 | 未检索到公开细节 | 集团总量强管控/弹性自管理，超编预警或阻断 | 流程 + 全场景电子签 |
| 飞书 People | 部门/职务/职级/序列/公司 | 手动或申请，生成异动记录 | 手动或审批转正 + 到期提醒 | 调动填生效日期，自动生效 | 编制规划与招聘需求联动，超编校验 | 审批流 + 异动记录 |
| 钉钉智能人事 | 档案 + 组织；状态仅正式/试用 | 预置调岗审批，通过回写档案 | 入职填试用期，自动生成转正日 | 未检索到公开细节 | 未检索到公开细节 | 钉钉审批套件 |
| 金蝶 s-HR | 组织 + 岗位 + 编制 + 任职历史 | 公司内/公司间调动，可配置是否留痕 | 转正到期提醒 | 组织/岗位变更自动生成历史 | 多维编制表 + 上级汇总 + 编制控制线 | 入转调离退业务流程 |
| BambooHR | 单员工记录 + 多张历史表，无 Position | 追加 Job Information 新行 | 未检索到原生对象 | 表级历史 + 审计轨迹 | 未检索到 | REST API |
| HiBob | 员工字段 + Lifecycle 表 | Lifecycle/Flows 变更 | 未检索到公开细节 | 生效日 00:00 触发事件 | 未检索到 | Webhook 生命周期事件 |
| Rippling | 员工档案 + 变更事件流 | scheduled worker change | 未检索到公开细节 | applied_on 与 effective_on 双时间戳 | 未检索到 | 变更事件 API |

---

## 4 关键结论

**1. 三层模型是必须的，但「三层」指 person → employment → assignment，不含 party 之外的第四层。**
结论：Oracle 用 Work Relationship 承载法人，SAP 用多段 Employment 承载法人，Workday 靠 Company worktag 省掉这一层，代价是跨法人没有独立雇佣段、历史与发薪口径要另打补丁[26][29][24]。
建议：M0 按计划落 employment（法人雇佣段）+ assignment（任职段）；employees 不再承担"雇佣事实"。

**2. 编制必须锚定 position，而不是 job，也不能只锚组织。**
结论：Oracle 的 Position Budget 同时校验 FTE 与 Headcount，并可配置警告或阻断[31][32]；SAP 的 Position 携带 FTE 与在岗人[25]；Workday 的 Position Management 才能报开放/已填职位[2]；飞书、北森、金蝶的编制也都落到岗位/职位维度[46][39][52]。
建议：新增 position_budget(position_id, period, budgeted_fte, budgeted_headcount, allow_overlap)；组织级 headcount 上限作为第二层软约束，不替代职位预算。

**3. 跨法人调动不是"改字段"，而是"结束一段雇佣 + 新开一段雇佣"。**
结论：Oracle 全球调动结束旧 Work Relationship 并新建[26]；SAP 国际调动为旧法人终止 + 新法人 Rehire with New Employment[24]；Workday 无独立雇佣对象，只能改 Company worktag（分析判断）。
建议：transfer 命令按 legal_entity 是否变化分流——同法人改 assignment；跨法人关闭旧 employment、新建 employment 并继承 person 与连续工龄；借调不关 employment，新增临时 assignment 并挂起原 assignment（对齐 Oracle Global Temporary Assignment[27]）。

**4. 试用期挂 assignment，不挂 employment。**
结论：Oracle 的 Start/End Probation 是 Change Assignment 动作，写的是 Assignment 上的试用期与结束日[36][37]；Workday 是 Worker 级独立对象 + 独立 BP[5][6]；SAP 只是 Job Information 的日期字段[22]。
建议：probation 落 assignment（支持多任职各自试用、调岗后重新试用）；employment 保留首次入职日与"是否已完成试用"的汇总标记，避免一个法人下多任职时口径打架。

**5. employees 应保留为只读投影，不能继续做写模型。**
结论：所有被测产品都只有一个"人"的写入口（Worker / Employment / Person），历史由生效日版本表承载；双写两套人员表必然产生口径漂移。
建议：employees 改为视图或物化投影，供现有安全组织、报表、外部接口读取；hire/transfer/terminate 只写 employment/assignment，再通过事件刷新投影。

**6. org_unit 应独立成树，法人是维度而非树节点。**
结论：Workday 把 Supervisory Organization 与 Company/Cost Center 分开[9]；SAP 的 Legal Entity 只是组织链第一段，岗位结构另成一套[17][19]；北森、飞书、金蝶都支持行政/业务等多维组织[40][43][52]。
建议：org_unit 只表达汇报与编制归属；legal_entity 作为 employment 的属性与独立主数据；现有 org 继续承担安全组织职责，通过映射表关联 org_unit，不做物理合并。

**7. 生效日要同时记"何时生效"和"何时录入"。**
结论：Oracle 用生效日 + 序号 + 最新变更标记[35]；Workday 允许未来生效并支持按生效日倒序撤销[11]；Rippling 明确区分 applied_on 与 effective_on[59]。
建议：所有主数据与任职记录统一 effective_start/effective_end + sequence；object_change_log 增加 applied_at 与 effective_on 两列，未来生效变更可撤销、可更正、可按任意时点回溯。

**8. 流程壳与业务命令要分离。**
结论：Workday 的 BP 是编排单元，事件才是数据变更载体[7][11]；Oracle 把一切收敛为 Action + Action Reason[33]；钉钉、飞书的审批通过后直接回写档案，缺少独立事件层[48][44]。
建议：process_instance 继续做审批壳；hire/transfer/confirm_probation/terminate 实现为幂等业务命令，命令内做校验与写入，成功后发生命周期事件（含 effective_on），下游订阅而非反查。

**9. 编制校验要分层，硬阻断放职位、软警告放组织。**
结论：Oracle 可按是否允许超编选择警告或阻断[31][32]；飞书支持"超编后允许/不允许继续提报"两档[46]；北森支持超编预警或阻断[42]。
建议：headcount_check_service 的六个校验点保留，但容量来源改为 position_budget；职位级超编默认硬阻断，组织级超编默认警告，策略按租户/组织可配。

**10. 职族、职级、岗位要拆开，别再把职级塞进字符串。**
结论：Workday 的 Job Family、Management Level、Compensation Grade 是三个独立维度[1]；SAP 的 Job Family/Classification 与 Pay Grade 分离[15]；国内产品普遍有职务、职级、序列多套口径[43][39]。
建议：M0 建 job_family（职族）、job_grade（职级）、position（岗位）三张表；position 引用 family 与 grade 区间；employees.position / job_grade 字符串字段降级为展示缓存。

**11. 中国本地化能力要在 M0 预留接口点。**
结论：北森、金蝶、钉钉、飞书都把电子签、在职/离职证明、转正提醒作为标配[41][51][48][45]。
建议：M0 不实现全部，但在流程命令与事件中预留 e_sign、certificate_request 两个下游扩展点，避免后续改表。

---

## 5 参考链接

| # | 来源 | # | 来源 |
|---|---|---|---|
| 1 | [Workday Job Profiles](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/job-profiles.html) | 31 | [Oracle Position Budgeting](https://docs.oracle.com/cd/G31366_01/trans/G29347-01/how-do-i-set-up-position-budgeting.pdf) |
| 2 | [Workday Staffing Models](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/staffing-models.html) | 32 | [Oracle Job Offers Respect Positions](https://docs.oracle.com/en/cloud/saas/talent-management/faimh/configure-job-offers-to-respect-positions.html) |
| 3 | [Workday Transfer/Promote/Change Job](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/change-job/legacy-change-job/dan1370796493378.html) | 33 | [Oracle Action Reason](https://docs.oracle.com/en/cloud/saas/human-resources/faigh/action-reason.html) |
| 4 | [Workday Add Additional Job](https://workday.uchicago.edu/sites/workday.uchicago.edu/files/uploads/Add%20Additional%20Job.pdf) | 34 | [Oracle Worker Termination Example](https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/example-of-a-worker-termination.html) |
| 5 | [Workday Concept: Probation Periods](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/xgz1525966549554.html) | 35 | [Oracle HDL Date-Effective Updates](https://docs.oracle.com/zh-cn/cloud/saas/human-resources/tutorial-hdl-date-effective-updates/index.html) |
| 6 | [Workday Manage Probation Period Reviews](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/lid1525960174916.html) | 36 | [Oracle Assignment Attributes by Change Assignment Action](https://docs.oracle.com/en/cloud/saas/human-resources/25a/fawhr/assignment-attributes-based-on-change-assignment-action.html) |
| 7 | [Workday Termination and BP Templates](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-supplemental-for-administrators/termination-and-business-process-templates.html) | 37 | [Oracle Action Type Codes](https://docs.oracle.com/en/cloud/saas/human-resources/faiau/action-type-codes-hcm-params.html) |
| 8 | [Workday Termination QRG](https://workday.uchicago.edu/sites/workday.uchicago.edu/files/uploads/Termination.pdf) | 38 | [Oracle Loading Assignment Changes](https://docs.oracle.com/en/cloud/saas/human-resources/23a/fahbo/example-of-loading-assignment-changes.html) |
| 9 | [Workday Organization Types and Subtypes](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/hyy1482338118782.html) | 39 | [北森：组织、员工与人事流程](https://www.beisen.com/res/3357.html) |
| 10 | [Workday Prepare for Hire](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/prepare-for-hire.html) | 40 | [北森人事云解决方案](https://www.beisen.com/special/240.html) |
| 11 | [Workday Advanced BP Configurations](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-supplemental-for-administrators/advanced-business-process-configurations.html) | 41 | [北森：入转调离与电子签](https://www.beisen.com/res/2583.html) |
| 12 | [Workday Job Profile Business Process](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/job-catalog/steps--set-up-job-profile-business-process.html) | 42 | [北森：集团管控编制](https://www.beisen.com/res/2582.html) |
| 13 | [Workday Managers and Supervisory Organizations](https://erp.umd.edu/training-resources/workday-learning-hubs/managers-workday) | 43 | [飞书：管理员使用人事管理模式](https://www.feishu.cn/hc/zh-CN/articles/492303220149-%E7%AE%A1%E7%90%86%E5%91%98%E4%BD%BF%E7%94%A8%E4%BA%BA%E4%BA%8B%E7%AE%A1%E7%90%86%E6%A8%A1%E5%BC%8F) |
| 14 | [SAP PRESS EC：Position Management](https://www.sappress.com/sap-successfactors-employee-central_5352/toc/4047) | 44 | [飞书人事标准版手册](https://www.feishu.cn/hc/zh-CN/articles/360049068032-%E9%A3%9E%E4%B9%A6%E4%BA%BA%E4%BA%8B%E6%A0%87%E5%87%86%E7%89%88%E7%AE%A1%E7%90%86%E5%91%98%E4%BD%BF%E7%94%A8%E6%89%8B%E5%86%8C) |
| 15 | [SAP SF Job Classification Setup](https://www.indexit.org/sap-successfactors-job-classification-setup-guide/) | 45 | [飞书：办理员工转正](https://www.feishu.cn/hc/zh-CN/articles/156533366637-%E5%A6%82%E4%BD%95%E5%8A%9E%E7%90%86%E5%91%98%E5%B7%A5%E8%BD%AC%E6%AD%A3) |
| 16 | [SAP SF Job Family](https://sap.gugulii.com/docs/sap-successfactors/sf-a02-07/) | 46 | [飞书招聘：编制超编校验](https://www.feishu.cn/hc/zh-CN/articles/726329177535-%E9%A3%9E%E4%B9%A6%E6%8B%9B%E8%81%98%E5%8A%9F%E8%83%BD%E6%9B%B4%E6%96%B0%E6%97%A5%E5%BF%97) |
| 17 | [SAP SF Division](https://sap.gugulii.com/docs/sap-successfactors/sf-a02-03/) | 47 | [飞书客户案例：正浩创新](https://www.feishu.cn/customers/PeopleEcoFlow) |
| 18 | [SAP SF Organization Structure](https://www.tutorialkart.com/successfactors-employee-central-organization-structure/) | 48 | [钉钉：人事审批设置](https://alidocs.dingtalk.com/i/p/Y7kmbokZp3pgGLq2/docs/ZK0RbznqyYaWdngpPA9gJ953mBE4AdDw) |
| 19 | [SAP EC 组织结构（Legal Entity/BU/Division/Dept）](https://activate-hr.de/successfactors/die-zentrale-organisationsstruktur-in-successfactors-employee-central/) | 49 | [钉钉：员工状态仅正式/试用](https://m.dingtalk.com/qidian/help-keyword-8615-2) |
| 20 | [SAP SF Effective Dating 说明](https://www.ibm.com/support/pages/webmethods-knowlegebase-querying-records-using-effective-date-query-way-cloudstreams-successfactors-odata-connector-1791413) | 50 | [钉钉：试用期与转正日期](https://alidocs.dingtalk.com/h5/d?biz_ver=10&dd_full_screen=true&dd_user_keyboard=false&dentryKey=n90yLVjVs0Kzn37l&docId=3BMqYybaWY9z6qwZ&docKey=3BMqYybaWY9z6qwZ&dontjump=true&dt_editor_toolbar=true&mainsiteOrigin=mainsite&showCommentPanel=false&type=d&utm_scene=team_space&workspaceId=rkoz3J4PWP51jG6L) |
| 21 | [SAP SF Hire/Rehire/Termination](https://open-exam-prep.com/study-guides/sap-sf-employee-central/employee-transactions-data-maintenance/hire-rehire-termination-no-show) | 51 | [金蝶 s-HR Cloud 核心人力](https://m.kingdee.com/products/shr_human.html) |
| 22 | [SAP SF 试用期延长实践](https://saptix.com/2026/04/29/automating-probation-extensions-after-sick-leave-i/) | 52 | [金蝶 s-HR 标准产品功能说明](https://portal-data-cn.obs.cn-north-4.myhuaweicloud.com/marketplace/public/app/attachment/20200408/447241b6-2a4e-479b-bd97-2339cd0b1574/2004080751581119.pdf) |
| 23 | [SAP SF 试用期表单指南](https://www.newcastle.edu.au/__data/assets/pdf_file/0006/436911/How-to-complete-the-Probation-Form-Employee-Quick-Guide.pdf) | 53 | [金蝶 s-HR 技术参数：公司内/公司间调动](http://www.e-jy.com.cn/ejyzx/eWebEditor/uploadfile/20190320161322881.pdf) |
| 24 | [SAP SF 国际调动：终止+新雇佣（实施文档）](https://www.scribd.com/document/989943309/SAP-SuccessFactors-Onboarding-Rehire-Process-2-2) | 54 | [金蝶 s-HR 组织/岗位调整历史](http://myidp.net/websiteMobile/managementRead.php?id=213) |
| 25 | [SAP SF Position](https://sap.gugulii.com/docs/sap-successfactors/sf-a02-10/) | 55 | [BambooHR Table Names & Fields](https://documentation.bamboohr.com/docs/table-name-fields) |
| 26 | [Oracle Transfer Actions](https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/transfer-actions.html) | 56 | [BambooHR Audit Trail](https://bamboohr.screenstepslive.com/m/53902/l/838612-audit-trail) |
| 27 | [Oracle Employee Transfers Overview](https://docs.oracle.com/en/cloud/saas/human-resources/25b/faaus/overview-of-employee-transfers-for-the-us.html) | 57 | [HiBob Employee Changes Events](https://apidocs.hibob.com/reference/employee-changes-events) |
| 28 | [Oracle Hire an Employee](https://docs.oracle.com/en/cloud/saas/human-resources/fawhr/hire-an-employee.html) | 58 | [HiBob Employee Data Webhooks](https://apidocs.hibob.com/reference/employee-data-webhooks) |
| 29 | [Oracle Payroll Employment Model](https://docs.oracle.com/cd/E36909_01/fusionapps.1111/e20379/F344194AN563E0.htm) | 59 | [Rippling Worker Changes API](https://developer.rippling.com/documentation/rest-api/guides/worker-changes.md) |
| 30 | [Oracle Employment Model（Terms/Assignment）](https://www.apps2fusion.com/old/oracle-fusion-online-training/fusion-applications/oracle-fusion-hcm/677-employment-model-in-oracle-fusion-hcm) |  |  |