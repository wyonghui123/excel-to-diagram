# SAP SuccessFactors EC 与 Workday HCM 深度拆解（M0 专项）

> v1.0 · 2026-12-08 · 性质：**专题研究报告（支撑 M0 规格决策）**
> 定位：在《基础主数据与入转调离头部产品对标》之上的**单产品深挖**，只研究两家企业级标杆——SAP SuccessFactors Employee Central（下称 SF EC）与 Workday HCM。
> 范围：对象模型与层级、生效日历史、职位与编制、入转调离流程、试用期、集成事件、权限扩展七条主线。
> 不在范围：薪酬计算与计税、考勤排班算法、招聘 ATS 细节、商业报价。
> 证据规则：官方文档（doc.workday.com、help.sap.com 生态、SAP PRESS）优先；社区/实施材料只补操作细节；推断一律标「分析判断」；检索不到写「未检索到公开细节」。正文 `[n]` 对应第 6 节来源。

---

## 0 一页速览：两家的根本分歧

| 问题 | SF EC 的答案 | Workday 的答案 | 对本项目含义 |
|---|---|---|---|
| 「人」怎么建模 | Person → 多段 Employment（每段一个 user-id）→ Job Information | Worker → 一条 primary Job（+ 可选 additional job） | 跨法人必须有独立雇佣段，SF 的做法更接近我们要的 `employment` |
| 组织是什么 | 一串 foundation object（Legal Entity/BU/Division/Dept/Cost Center），另有 Position 层级 | Supervisory Organization 是唯一强制的汇报组织，Company/Cost Center 只是 worktag | `org_unit` 只做汇报树，法人做维度 |
| 编制锚在哪 | Position（FTE / 在岗人 / 职位层级 / Stable Headcount Area） | Position Management 逐职位；预算在 Adaptive Planning，HCM 内无预算表 | `position_budget` 放在职位层是对的，但要允许「预算在外部」 |
| 跨法人调动 | 旧雇佣终止 + 新雇佣（Rehire with New Employment）；外派用 Global Assignment | 改 Job 上的 Company worktag，无独立雇佣对象 | 我们的 `transfer` 应按法人分叉，并与外派对象解耦 |
| 试用期 | Job Information 上的 `Probation End Date` 字段 + 业务规则 | 独立 Probation Period 对象 + 两个 BP | 独立对象更利于评审与延期，字段方案实现更省 |
| 生效日更正 | 新增 MDF 行、旧行结束日回退，不覆盖 | Correct / Rescind，且受前后事件夹逼 | 我们要 `effective_sequence` + 双时间戳 |

---

## 1 方法与边界

**四个待验证命题**（沿用上一份研究，但要求单产品级证据）：

1. 人员模型必须是 person → employment → assignment 三层吗？
2. 编制/预算究竟该锚 position、job 还是 org？
3. 跨法人调动在数据上到底改了什么？
4. 试用期与生效日历史该做成独立对象还是字段？

**证据分层**：L1 = 厂商官方管理员/开发者文档；L2 = 厂商官方课程手册与官方 PDF；L3 = 咨询/实施博客。结论只用 L1/L2 支撑，L3 仅用于确认「实际操作长什么样」。

**关键限定**：SF EC 与 Workday 都是多租户 SaaS，配置项差异极大（是否启用 Position Management、是否启用 Global Assignment、是否启用多重雇佣），本文描述的是**产品能力上限与默认语义**，不是某个客户的具体配置。

---

## 2 SAP SuccessFactors Employee Central

### 2.1 对象模型与层级

SF EC 的组织不是一棵树，而是**多套并行的 foundation object** 加**一套可占用的 Position 结构**。

| 层 | 对象 | 性质 | 说明 |
|---|---|---|---|
| 法人 | Legal Entity | foundation object，生效日 | 合同与发薪主体；一个员工可有多段 Employment 分别挂不同法人 |
| 业务单元 | Business Unit | foundation object，可多套 | 常按业务线/地区建，允许同一法人下多 BU |
| 分部 | Division | foundation object | 传统三段式组织（BU→Division→Department）中的中段 |
| 部门 | Department | foundation object，支持层级 | 真正承载「汇报组织」的通常是 Department 的父子链 |
| 成本中心 | Cost Center | foundation object | 财务维度，与 Department 多对多映射 |
| 地点 | Location | foundation object | 独立主数据，不挂在组织链上 |
| 职务族 | Job Function → Job Family | MDF 对象，生效日 | 两级；Job Function 是粗分类，Job Family 是招聘/薪酬常用粒度 |
| 岗位代码 | Job Classification | MDF 对象，生效日 | 对应外部市场岗位（如 Hay/ISCO），常与薪酬带宽绑定 |
| 职位 | Position | MDF 对象，生效日 | 真正可「空缺/在岗/冻结/预建」的坑，自带 Reports To 形成职位层级 |
| 雇佣 | Employment | 事务数据 | 一人可多段；每段有独立 user-id，可只终止其中一段 |
| 任职 | Job Information | 生效日事务数据 | 职位、组织、岗位代码、薪级、试用期结束日、汇报经理都在这里 |

**要点一：组织链与职位链是两套层级。** SF 的 Position 有独立 `Reports To`，可以配置「Position Hierarchy 主导」或「Reporting Hierarchy 主导」，前者意味着汇报关系由职位层级推导，后者由经理-下属推导；默认与实施最佳实践是 **Position Hierarchy 主导**[2]。这与 Workday 的 Sup Org 主导形成对照。

**要点二：Job Function/Family/Classification 是三个不同维度，不能合并。** Job Family 用于归类「做什么」，Job Classification 用于对外岗位映射，Pay Grade 用于薪酬区间；国内产品常把这三点压成一个「岗位」字段，这是后续薪酬带宽做不动的根因[3]。

**要点三：Position 与 Employment 是多对多，但同一时刻一个 Position 的 FTE 占用有上限。** 启用 position control 后，「该职位全部在岗人的 FTE 之和不得超过职位 FTE」，校验发生在四个时点：新员工入职、经理改派职位或改 FTE、职位或 FTE 在 History 中被修改、职位 FTE 值变更[5]。

### 2.2 生效日与历史：MDF 行版本模型

SF EC 的日期语义非常统一，值得直接照抄：

| 规则 | 细节 | 出处 |
|---|---|---|
| 全量生效日 | `jobInfo`、`compInfo`、`personalInfo`、`homeAddress` 等均为生效日对象；`personInfo`、`phoneInfo`、`emailInfo` 不是 | [1] |
| 行版本追加 | 新增一条生效记录时，**上一条的结束日被改写为「新起始日 - 1 天」**，新记录结束日为 `12/31/9999` | [1] |
| 不物理覆盖 | 历史行保留，通过结束日闭合；不存在「原地改值」 | [1] |
| 查询语义 | OData 默认 `asOfDate = 今天`；查历史用 `fromDate`/`toDate`，可一次拉 `1900-01-01` 到 `9999-12-31` 全量再比对 | [10] |
| 增量同步 | 依赖 `lastModifiedDateTime`、`startDate`、`endDate`、`latestTerminationDate` 判断变更窗口；**生效日对象的 lastModified 匹配是「段落级」的**，返回行可能落在窗口外 | [10][11] |

**这意味着什么（分析判断）**：SF 的「历史」是**行级有效区间**，不是「变更流水」。它能回答「某天这个人是什么状态」，但回答不了「这条记录是哪天被谁改的、改之前是什么」——审计要靠 Audit Trail 另存，且没有「当时所知」（bitemporal）视图[1][10]。

**对我们的直接映射**：`effective_start_date` / `effective_end_date` / `effective_sequence` 三列 + 「新增行、闭合旧行」的写法就是 SF 语义；但我们必须额外补 `object_change_log.applied_at`，否则复盘「为什么 3 月报表和 4 月报表对不上」时无据可查（规格 §3.8 已落）。

**一个易踩的坑**：`12/31/9999` 这类哨兵值不要写进业务代码做比较，应统一存 `NULL` 表示「无限远」，只在展示层渲染哨兵；否则日期运算（加减一天、区间合并）会溢出。

### 2.3 职位、编制与预算

| 机制 | 说明 | 证据 |
|---|---|---|
| Position 携带 FTE | 每个职位有 FTE / 标准工时，表示「这个坑预算了多少人力」；两个 0.5 FTE 职位合计消耗 1 个 headcount 但占两个坑位 | [3] |
| 在岗人同步 | Position 与 Job Information 双向同步（Synchronize Positions and Incumbents），改职位会在员工任职上留下生效日记录 | [4] |
| 职位层级 | Position 自带 Reports To，可维护职位树，用于「按职位看编制」而不是「按人看编制」 | [2][4] |
| Stable Headcount Area | 职位管理中用于划分「稳定编制区」的维护项，解决重组期间编制归属漂移的问题 | [4] |
| 隐式职位管理 | 不建 Position 也能用（Implicit Position Management），此时编制只能靠 Job Info 的组织+岗位聚合 | [4] |
| 预算 | **未检索到 EC 内独立的 position budget 实体**；编制以「Position 数 × FTE」表达，金额预算在 Finance/外部 | [3][4] |

**结论（分析判断）**：SF 的编制模型是「**职位容量 + 在岗人 FTE 占用**」的二维模型，**没有期间的预算版本**。它的强项是「职位是不是空的、超没超 FTE」，弱项是「今年这个职位预算几个人、允许不允许超、超了是警告还是阻断」——后者要靠业务规则在 Hire/Transfer 事务上自己写。

**对我们的映射**：规格 §3.9 的 `position_budget(position_id, period, budgeted_fte, budgeted_headcount, allow_overlap)` 已经比 SF 多走一步；但要注意 `allow_overlap` 是「职位级是否允许超编」，SF 没有这个开关，它只有 position control 的全局开关（启用则硬校验 FTE）[5]。因此我们的默认值建议：`allow_overlap = false`（即默认不允许超编），并在组织层保留软警告——这与 SF「启用 position control 即硬校验」的默认体验一致。

### 2.4 入职、调动、离职事务

| 事务 | 数据动作 | 关键细节 |
|---|---|---|
| Hire | 建 Person + Employment + 首条 Job Information | 支持「同时建职位」或「占用既有职位」；event reason 决定是否走工作流[7] |
| Rehire | 在既有 Person 上新增一段 Employment | 若「新雇佣开关」关闭，则沿用原 user-id 更新既有雇佣信息；开启则生成新 user-id（分析判断，依实施配置） |
| Internal Hire | 招聘内部录用直接写入未来生效日期的 Job Information 行 | 不走 Onboarding 流程，event reason 派生仍可触发审批[7] |
| Transfer | 在当前 Employment 上新增 Job Information 生效行（改职位/组织/岗位代码/薪级） | 不新建 Employment；生效日到达自动切换[7] |
| Termination | 结束 Employment（或其中一段） | 离职日期 + 原因必填；多段雇佣可只终止一段；有下属时出现「下属转移」区块[7] |
| Global Assignment | 保留 home 与 host 两套主数据 | 外派期间 home 记录继续保留福利/薪酬/家属数据，host 记录承载新任务信息[6] |

**跨法人的真实做法**：SF 没有「跨法人调动」这一个事务。实务是**旧法人 Termination + 新法人 Rehire with New Employment**，两笔事务、两个生效日，靠同一 Person 串起来（分析判断，各家实施文档口径一致）。这意味着：

- 工龄要显式延续（`service_start_date` 不能取新雇佣起始日）；
- 两笔事务之间若日期不连续，会出现「一天空窗」，编制与社保口径都会抖；
- 若要做「一次审批、两段写入」，必须在应用层包一层编排，产品本身不提供原子性。

**对我们的映射**：规格 C5「跨法人 = 结束旧 employment + 新建 employment」与 SF 实务完全一致；但 SF 的教训是**必须把「跨法人调动」做成一个业务命令而不是两次手工操作**，否则空窗与工龄断裂会反复发生——这一点我们已经做对（`transfer` 内部完成两段写入 + 继承工龄）。

**Global Assignment 的边界**：SF 的外派是「双记录并存 + home/host 同时对同一人有效」，本质是**多任职**而不是「一段任职改了地点」。我们的 `assignment_type = global/secondment` 正是这个语义；但要注意：SF 的 home 记录在人力口径上**仍然占用 home 职位的编制**，而 host 记录可能占用 host 职位——这会造成同一人双计编制。规格 R5「外派只写 assignment 与占用口径，不复制外派包数据」需要补一条：**外派期间编制占用必须指定唯一主计口径**（建议 home 主计，host 只计「在岗人数」不计 FTE），否则报表必爆。

### 2.5 试用期

SF 的试用期是**字段 + 规则**，不是对象：

| 项 | 实现 |
|---|---|
| 载体 | `Job Information` 上的 `Probation End Date` 日期字段 |
| 计算 | Business Rule 计算结束日（可按雇佣类型/国家/职级差异化） |
| 提醒 | 用 Alert / ISC 事件 + Business Rule 判断「试用期结束日是否在 N 天内」，条件可组合「日期已变、剩余 ≥ 1 个月、记录当前或未来生效」[9] |
| 延期 | 没有原生「延期」动作；实务是改 `Probation End Date` 并新增一行 Job Information，或另建表单流程 |
| 自动化 | 典型组合是 **Employee Time 事件 → Intelligent Services Center → Integration Center → Business Rule 计算新结束日 → 回写 Job Info**（如病假导致试用期顺延）[8] |

**结论（分析判断）**：SF 把试用期当「任职上的一个日期属性」，优点是实现极轻、天然跟随任职生效日；缺点是**没有试用期生命周期**——评审、延期次数、评审人、结论（通过/不通过）都无处安放，只能靠自定义对象或表单补齐。

**对我们的映射**：规格 C6 把 `probation` 做成挂 `assignment` 的独立表，比 SF 强，但要控制复杂度：**试用期不要做成独立聚合根，只做 assignment 的从属记录**（现状正确）。同时吸收 SF 的长处：`probation.end_date` 必须能被业务规则重算（延期即新 review 周期，规格已写 `extended_count`），并保留一条「试用期结束日变更」写进 `object_change_log`，否则「为什么这个人试用期变长了」查不到。

### 2.6 集成与事件

| 通道 | 能力 | 适配场景 |
|---|---|---|
| OData v2 | EC 主数据的主力 API；生效日对象用 `asOfDate` / `fromDate` / `toDate` 切片 | 全量/增量抽取到数仓或下游 |
| 增量语义 | 依赖 `lastModifiedDateTime`；生效日对象是「段级匹配」，一次变更可能带回整段历史行 | 对账式集成，避免只取变更行 |
| Intelligent Services（ISC） | 基于事件的集成编排（员工入职/离职/调动等业务事件） | 触发下游开户、发卡、算薪 |
| Integration Center（IC） | 低代码集成任务（定时/事件触发） | 文件/接口批量同步 |
| 事件通知 | 支持选定对象的事件通知（OData 之外） | 轻量 webhook 类场景[12] |

**关键教训**：SF 的生效日对象做增量同步非常容易错。`lastModifiedDateTime` 命中后返回的是**整段**而非单行，且返回行的有效区间可能不落在查询窗口内[10][11]。这意味着下游若用「按修改时间拉增量 → 直接 upsert」，会写出大量错误的历史行。

**对我们的映射**：事件 payload 必须带 `effective_on` + `effective_sequence` + `applied_at`，订阅方按「(entity_id, effective_on, sequence)」幂等 upsert；禁止只发「字段变了」的 diff 事件。规格 C7/C8 已覆盖，此处补一条实现约束：**事件重放必须幂等，且允许乱序到达**（Workday 的 BP Event API 也明确至少一次投递）。

### 2.7 权限与扩展

| 机制 | 说明 |
|---|---|
| RBP（Role-Based Permission） | 权限角色 × 权限组 × 目标人群三元组；支持**字段级** view/edit 权限[13][14] |
| Permission Group | 可按规则动态圈人（如「成本中心类型 = 共享服务」），也可固定名单；自定义 MDF 字段可作为圈人条件[13] |
| MDF 扩展 | 自定义对象/字段参与 RBP、业务规则、工作流、报表，不需要改代码 |
| 局限 | RBP 的字段级权限是按对象字段配的，**跨对象的数据可见性**（如「只能看自己部门的人」）要靠 permission group + 目标人群组合，复杂场景配置量很大（分析判断） |

---

## 3 Workday HCM

### 3.1 对象模型与层级

Workday 的组织模型比 SF 更「收敛」：只有一个强制的组织维度，其余都是维度标签。

| 层 | 对象 | 性质 | 说明 |
|---|---|---|---|
| 人 | Worker | 全局对象 | 一个 Worker = 一个人；可有多条 Job（primary + additional） |
| 汇报组织 | **Supervisory Organization（Sup Org）** | 强制、带层级 | 每个 Worker 必须落在一个 Sup Org 的 Job 上；经理不坐在自己管理的 Sup Org 内，而在其上一层[18] |
| 任职 | Job | 生效日事件流 | 承载 Sup Org、职位（或 Job Profile）、地点、FTE、经理；一条 primary |
| 岗位模板 | Job Profile | Job Catalog，生效日 | job code、management level、exempt/non-exempt、job classification、pay rate type[16] |
| 岗位分类 | Job Family Group → Job Family | Job Catalog，生效日 | 两级分类，可作为 BP 条件规则与薪酬规则的输入[16] |
| 职位 | Position | 可选（Position Management 才用） | 必须在 Sup Org 下先建、先审批，才能被占用 |
| 法人/成本 | Company、Cost Center、Region、Location | **worktag / 独立层级** | 不是汇报组织，可挂在 Job 或 Position 上，用于财务与报表切片 |

**要点一：Sup Org 承担了三件事——安全角色继承、BP 路由、汇报线可见性**[17]。它不是「部门主数据」，而更像「管理单元」；这也是为什么 Workday 允许一个 Worker 有多条 Job 挂在不同的 Sup Org 下（additional job）[15][18]。

**要点二：Workday 没有「法人雇佣段」对象。** Company 是 worktag，挂在 Job 或 Position 上。跨法人调动在数据上就是改 Job 的 Company 值（分析判断，官方文档未提供独立的雇佣段对象）。代价是：一个 Worker 在不同法人的历史雇佣段无法独立表达「这段雇佣的起止、合同类型、发薪主体」，只能从 Job 事件流里反推。

**要点三：Position 与 Job Profile 是两层「坑」的定义。** Job Profile 定义「这类岗位长什么样」，Position 定义「这个具体坑位」，Job 是「谁占了这个坑」。Position Management 启用时三者齐全；Job Management 时只有 Job Profile + Job（无 Position）。

### 3.2 生效日、更正与撤销

| 能力 | 规则 | 证据 |
|---|---|---|
| 生效日可过去/现在/未来 | 所有 staffing 事件都带 effective date；未来事件可预置 | [20] |
| 更正受前后夹逼 | 更正后的生效日**不得早于前一事件、不得晚于后一事件**；顺序必须保持 | [20][21] |
| 更正不联动 | Workday **不会**把更正自动传播到后续事件；有权限的人可以做「乱序更正」 | [20][21] |
| 例外 | `Change Organization Assignments for Worker` BP 是唯一会自动更新未来事件的例外 | [21] |
| 乱序插入 | 新 Change Job 体验支持在已完成事件之间插入职位/职位变更，但**只能插到空缺职位** | [22] |
| 撤销 | 乱序插入的撤销必须**从最晚生效日开始倒序**逐条撤销 | [22] |
| 系统事件 | Workday 自动生成的事件（数据转换/默认值）也可 drill down 并 rescind | [20] |

**这是全套研究里最值得抄的一条设计。** Workday 把「时间线」当成一等公民：事件是链表节点，任何修改都要保持顺序一致性；不允许你随便改中间某个节点导致后续节点语义失真。

**对我们的映射**：规格 C4 已有 `effective_sequence`，但补两条实现约束：
1. 写入时必须校验「新事件的生效日落在前一事件与后一事件之间」；
2. 更正历史事件**不自动传播**，由调用方显式决定是否重算后续（对齐 Workday 默认行为），并把「未传播」写进 `object_change_log.reason_code`，避免下游误以为数据已一致。

### 3.3 职位、编制与预算

Workday 有两种 staffing model，二选一，按 Sup Org 配置[15]：

| | Position Management | Job Management |
|---|---|---|
| 招聘前提 | 必须有**已开放、已审批**的职位 | 无职位概念，只受 Sup Org 招聘限制约束 |
| 控制粒度 | 逐职位 | 整个 Sup Org |
| 是否有系统上限 | 有（职位数即上限） | **无系统上限**，只报当前人数 |
| 离职后 | 职位可保留/关闭，可再招 | Job 随人消失，无法复用 |
| 可报内容 | 开放职位、已填职位、职位历史、空缺职位挂成本中心 | 仅当前 headcount |

**编制预算在哪里？** 不在 HCM。Workday 的 headcount plan、薪资、招聘节奏规划在 **Adaptive Planning（Workforce Planning）**，规划结果再「publish 回 HCM」[36]。HCM 内没有 `position_budget` 这类带期间与金额的实体。

**结论（分析判断）**：Workday 的哲学是「**HCM 管坑位与在岗，Planning 管钱**」。它把「编制」拆成两半：结构性编制（职位是否存在、是否开放）= HCM；财务性编制（几个人、多少钱、什么节奏）= Adaptive。这解释了为什么 HCM 里搜不到 position budget——不是能力缺失，是产品边界。

**对我们的映射**：这印证了规格 C3「编制锚定 position」+ §3.9 `position_budget` 的合理性，但提出一个现实约束——**如果客户已有财务预算系统，`position_budget` 应允许「外部来源」**。建议：`position_budget` 增加 `source`（`internal` / `external_finance`）与 `external_ref`，外部来源时 `budgeted_amount` 只读、由集成写入，校验仍走统一 `headcount_check`。

### 3.4 Hire / Change Job / Termination

| BP | 结构 | 关键点 |
|---|---|---|
| Hire | Start（日期/原因/组织/地点）→ 职位/薪酬 → 合同/试用期 → 审批 | 可同时建 Sup Org（招管理者时）[20] |
| Change Job | Start（生效日、原因、经理、Sup Org、地点）→ 职位/薪酬 → Review & Submit | 转岗/晋升/降职/改工时/改地点全部走同一入口；不同 `reason` 驱动不同子流程（如改工时触发 Propose Compensation）[27][28] |
| Termination | 终止日期 = 最后雇佣日（当日 24:00 生效）→ 原因 → 离职资格 → 审批 | 可配 notice period 规则自动算终止日；在途 BP 需复审/改派/取消；安全组与委派需复审[29] |
| 离职字段 | Termination Date、Last Day of Work、Pay Through Date、Eligible for Rehire | 四者常相同但语义不同；不合格再雇佣会路由到 Employee Relations 复审[30] |

**要点：BP 是编排壳，事件才是数据载体。** 每个 BP 完成后产生带生效日的业务事件，下游集成订阅事件而不是轮询表；BP 可在 Cancel/Rescind/Correct/Deny 时**触发不同编排**（例如 Hire 被撤销时调外部系统回收账号）[33]。

**跨法人实务（分析判断）**：Workday 没有「跨法人调动」事务，做法是在 Change Job 里改 Company worktag + 必要时改 Sup Org / 地点。这不会产生新的雇佣段，因此：
- 工龄天然延续（同一个 Worker）；
- 但「旧法人的雇佣结束日」没有对象承载，只能靠事件时间线推断；
- 发薪主体切换需要下游薪酬系统按 Company 分段计算。

**对我们的映射**：我们比 Workday 多一层 `employment`，跨法人可精确表达起止与继承关系，这是优势，不要为了「简化」退化成 Workday 的 worktag 模式。但可以借鉴其**BP 撤销联动**：`terminate` 被撤回时，应自动触发「恢复编制占用 + 回收离职清场任务」的补偿动作，而不是靠人工补救。

### 3.5 试用期

Workday 的试用期是**独立对象 + 两个 BP**：

| 组件 | 作用 |
|---|---|
| Probation Period（对象） | 挂 Worker，含类型、原因、起止日；可延长 |
| Probation Period Rule | 按国家/雇佣类型自动算试用期长度，并填充到 Hire / Change Job 的 Add Probation Period 步骤[26] |
| Manage Probation Period BP | 新增、编辑、**延长**试用期；initiating action 可配置[25] |
| Review Probation Period BP | 排定评审；规则可按「距离试用期结束 N 个月」自动算评审日（例：结束日 2018-09-30 + 1 个月 → 评审日 2018-08-30）[24] |
| Probation Period Outcome | 维护每个国家的可用结论与后续动作[24] |

**结论（分析判断）**：Workday 是三家国际厂商里试用期建模最完整的——独立对象、规则自动算长度与评审日、独立的「延期」与「评审」BP、按国家的结论集。SF 只有字段，Oracle 是 Assignment 上的动作。**但它挂在 Worker 而不是 Job 上**，这意味着一个人有多条 Job 时，试用期不区分任职——这恰恰是我们规格 C6「试用期挂 assignment」优于 Workday 的地方（支持调岗后重新试用）。

**对我们的映射**：`probation.reviewer_employee_id` + `review_date` 已在 §3.7；补两点：
1. 试用期长度应由规则计算（按 `employment_type` / 法人 / 职级），不要把天数写死在代码里；
2. 「延期」是新增一个 review 周期而不是改原记录（规格已用 `extended_count` + 新 review 周期表达），与 Workday 的 Manage Probation Period 一致。

### 3.6 集成与事件

| 通道 | 能力 | 备注 |
|---|---|---|
| RaaS | 把自定义报表暴露为 REST 端点，可作 EIB/Studio 的数据源 | 最常用的出站方式，按报表参数过滤[31] |
| Studio | 复杂集成编排（Eclipse 式开发） | 重集成 |
| Extend | 低代码应用平台，可建自定义 BP、编排、页面 | 事件驱动的主力[32] |
| BP Event API | 外部应用通过 OAuth2 + Workday-owned scope 订阅业务过程事件 | **不支持批量**[34] |
| 自定义通知 | 可按任意 BP 步骤或整体状态发通知，可延迟发送 | 到人不到系统[35] |
| Orchestration on status change | BP 在 Cancel/Rescind/Correct/Deny 时可启动不同编排 | 解决「撤销后下游不一致」[33] |

**关键设计**：Workday 的「事件」是**业务过程事件**而非「表变更事件」。下游收到的语义是「某人完成了一次调岗」，不是「job 表第 3 行变了」。这与 SF 的「OData 行变更 + ISC 业务事件」双轨不同。

**对我们的映射**：我们的 `employee.transferred / terminated / probation_confirmed` 事件正是「业务过程事件」语义，方向正确；但要注意 Workday 明确 **BP Event API 不支持批量**、且投递是至少一次（分析判断，社区口径），所以订阅侧必须按 `process_instance_id` 幂等。

### 3.7 权限与扩展

| 机制 | 说明 |
|---|---|
| Domain Security Policy | 按**安全域**授权（如 Staffing、Compensation），每个域内有 View/Modify/Approve/Correct/Rescind 等动作权限 |
| Security Group | 按角色/组织/规则圈人；组织型安全组可继承 Sup Org 层级 |
| Segmented Security | 同一域内按「哪些 Worker 的数据」再切分 |
| Extend 域 | Extend 应用、其业务对象、BP、编排均可被安全域保护[32] |

**对我们映射**：现有 `org` 继续做安全组织是合理的（对应 Workday Sup Org 的安全角色继承 + SF 的 Permission Group 目标人群），但**不要在 `org_unit` 上再做一套权限**——Workday 的经验是「安全域 + 组织型安全组」两件套，组织本身不携带权限规则。

---

## 4 两家横向对照

| 维度 | SAP SuccessFactors EC | Workday HCM | 差异本质 |
|---|---|---|---|
| 人员模型 | Person → 多段 Employment → Job Info | Worker → primary Job（+ additional Job） | SF 有独立法人雇佣段，Workday 没有 |
| 组织主维度 | Department 层级 + Position 层级（可配谁主导） | Supervisory Organization（强制、唯一） | SF 组织数据与职位数据双轨，Workday 收敛到一个管理单元 |
| 法人/成本 | Legal Entity / Cost Center 是 foundation object | Company / Cost Center 是 worktag | SF 把法人做成一等主数据，Workday 做成标签 |
| 岗位分类 | Job Function → Job Family + Job Classification + Pay Grade（三维） | Job Family Group → Job Family + Job Profile（含 management level、classification） | 都是多维，但 SF 把「对外岗位映射」单列 |
| 职位 | Position 强制可选（implicit/explicit），有独立 Reports To、FTE、在岗人 | Position 仅在 Position Management 模式下存在，必须先审批 | SF 职位更「数据化」，Workday 职位更「流程化」 |
| 编制 | Position FTE × 在岗人；无期间预算 | 职位数即上限；预算在 Adaptive Planning | 一个把编制留在 HCM，一个外推到 Planning |
| 跨法人调动 | 旧雇佣 Termination + 新雇佣 Rehire | 改 Job 上 Company worktag | 是否把「雇佣段」当对象 |
| 调动入口 | Transfer 事务（改 Job Info 生效行） | Change Job BP（Start → 职位/薪酬 → 审批） | 事务 vs 编排 |
| 离职 | Termination 事务；可只终止一段雇佣；有下属转移区块 | Termination BP；终止日/最后工作日/发薪至/再雇佣资格四字段 | SF 以「雇佣段」为单位，Workday 以「Worker 的任职」为单位 |
| 试用期 | Job Info 上的 Probation End Date 字段 + 规则 | 独立 Probation Period 对象 + Manage/Review 两个 BP | 字段 vs 对象 |
| 生效日更正 | 新增行、闭合旧行；无 Correct/Rescind 概念 | Correct / Rescind，受前后事件夹逼，乱序需倒序撤销 | 行版本 vs 事件链表 |
| 批量变更 | Mass Change / 导入模板 | EIB / Mass Action（分析判断） | 都靠工具，不靠 API 循环 |
| 集成 | OData v2 + ISC + Integration Center + 事件通知 | RaaS + Studio + Extend + BP Event API | 表/行语义 vs 业务过程语义 |
| 权限 | RBP（角色×组×目标人群，字段级） | Domain Security（域×动作）+ Security Group | 字段级 vs 动作级 |

---

## 5 对本项目 M0 的结论与落点

**1. `employment` 层必须保留，这是相对 Workday 的结构性优势。**
SF 用多段 Employment 承载法人雇佣，可独立表达起止、合同类型与发薪主体[1][7]；Workday 只能靠 Job 上的 Company worktag 推断（分析判断）。落点：维持规格 C2 三层模型，不回退成「Worker + 标签」。

**2. 跨法人调动必须是一个命令内的两段写入，不能是两次手工事务。**
SF 实务的「旧法人终止 + 新法人 Rehire」会产生空窗、工龄断裂与两条独立审批[7]。落点：维持 C5；`transfer` 在跨法人分支内原子完成「结束旧 employment + 新建 employment + 继承 `service_start_date`」，并在事件里带 `previous_employment_id`。

**3. 编制锚 position，但预算要允许来自外部财务系统。**
SF 的编制是「职位 FTE × 在岗人」且无期间预算[3][5]；Workday 干脆把 headcount plan 放进 Adaptive Planning，HCM 内无预算表[36]。落点：§3.9 `position_budget` 增加 `source`（`internal` / `external_finance`）与 `external_ref`，外部来源时金额只读、由集成写入，校验统一走 `headcount_check`。

**4. 职位控制要支持「必填 / 可选 / 无职位」三档运行模式。**
SF 有 implicit position management（不建职位也能用）[4]；Workday 分 Position Management 与 Job Management 两种 staffing model，且按 Sup Org 配置[15]。落点：`assignment.position_id` 保持可空（规格 §3.6 已如此），新增租户级 `position_mode`（`required` / `optional` / `disabled`），`disabled` 时编制校验降级为组织级软警告。

**5. 汇报关系的主源必须明确，不能双主。**
SF 可在 Position Hierarchy 与 Reporting Hierarchy 之间选主导，默认 Position 主导[2]；Workday 由 Sup Org 与经理关系唯一决定[18]。落点：我们选 **assignment.manager_employee_id 为主源**（对应 Reporting Hierarchy），`position.reports_to_position_id` 仅作职位树展示，不参与汇报线计算；在 §3.4 补一句口径说明。

**6. 生效日写入必须做「前后夹逼」校验，更正不自动传播。**
Workday 明确：更正后的日期不得早于前一事件、不得晚于后一事件；更正不会联动后续事件，乱序撤销必须从最晚生效日倒序[20][21][22]。落点：C4 补两条实现约束——写入时校验区间夹逼；更正不自动级联，需显式重算并记录 `reason_code`。

**7. 事件必须是「业务过程事件」，且撤销要有反向补偿。**
Workday 的 BP 在 Cancel/Rescind/Correct/Deny 时可启动不同编排以回收下游账号[33]；SF 的事件粒度偏「数据行变更」，下游易写错[10][11]。落点：C8 保持业务事件语义，`terminate`/`transfer` 需实现补偿动作（恢复编制占用、回收离职清场任务），并在事件中带 `process_instance_id` 供幂等。

**8. 增量集成禁止「按修改时间拉 diff 直接 upsert」。**
SF 生效日对象的 `lastModifiedDateTime` 命中会返回整段，返回行可能落在查询窗口外[10][11]。落点：对外接口提供「按 `(entity_id, effective_on, effective_sequence)` 幂等取全量区间」的能力，事件只做「提示去拉取」，不做「事件即真相」。

**9. 试用期做成 assignment 的从属对象，长度用规则算、延期用新周期。**
Workday 的 Probation Period 是 Worker 级独立对象，规则自动算长度与评审日[24][26]，但多任职不区分；SF 只是 Job Info 上的一个日期字段[9]。落点：维持 C6（挂 assignment），补「试用期长度由 `employment_type` / 法人 / 职级规则计算」与「延期 = 新 review 周期 + `extended_count`」，两者均写 `object_change_log`。

**10. 外派 / 借调必须指定唯一编制主计口径。**
SF 的 Global Assignment 保留 home 与 host 双记录且同时对同一人有效[6]，容易出现同一人双计编制。落点：R5 补一条——外派期间由 home 任职计 FTE，host 任职只计在岗人数不计 FTE；`assignment` 增加 `headcount_primary` 标记保证唯一。

**11. 哨兵日期用 NULL，不用 9999；「何时录入」必须独立成列。**
SF 用 `12/31/9999` 表示当前行[1]，对日期运算不友好；Workday 用事件链表 + 更正时间解决「当时所知」问题[20][21]。落点：`effective_end_date = NULL` 表示无限远，展示层再渲染；`object_change_log.applied_at` 保留（规格 §3.8 已落），并新增一条查询约定：任何「历史某天的人数」必须按 `effective_on` 查，不得按 `created_at` 查。

**12. 权限不要在 `org_unit` 上重做一套，沿用现有 `org` 的安全职责。**
Workday 是「安全域 × 动作 + 组织型安全组」，SF 是「RBP 角色 × 组 × 目标人群，字段级」[13][14][32]；两家都让组织只提供「圈人范围」，不携带权限规则。落点：维持研究结论 6（`org` 继续做安全组织，映射到 `org_unit`），`org_unit` 只加 `manager_employee_id` 供流程路由，不加权限字段。

---

## 6 参考来源

| # | 来源 | # | 来源 |
|---|---|---|---|
| 1 | [SF Person/Employment 对象与生效日（12/31/9999）](https://open-exam-prep.com/study-guides/sap-sf-employee-central/employee-data-structures/person-employment-objects-identifiers) | 20 | [Workday Prepare for Hire（更正夹逼/撤销）](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/prepare-for-hire.html) |
| 2 | [SF Position Management Settings（层级主导）](https://open-exam-prep.com/study-guides/sap-sf-employee-central/position-management-setup/position-management-settings) | 21 | [Workday Concept: Out of Order Correction](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/staffing-history/dan1370797155171.html) |
| 3 | [SF Position（FTE/标准工时）](https://sap.gugulii.com/docs/sap-successfactors/sf-a02-10/) | 22 | [Workday Concept: Out of Order Insertions](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/staffing-history/concept--out-of-order-insertions-for-job-changes.html) |
| 4 | [SAP PRESS EC 目录（Position Management / Stable Headcount Area）](https://www.sap-press.com/sap-successfactors-employee-central_5352/toc/4047) | 23 | [Workday Correct Staffing Events](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/staffing-history/dan1370797155761.html) |
| 5 | [SF Position 控制：在岗 FTE 不得超过职位 FTE](https://uploads.teachablecdn.com/attachments/A82PtBBwSOe0CdrGAMT0_Setting+Up+Position+Management+Settings+and+Position+Features.pdf) | 24 | [Workday Manage Probation Period Reviews](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/lid1525960174916.html) |
| 6 | [SAPinsider: Global Assignment in EC](https://sapinsider.org/global-assignment-of-employees-in-successfactors-employee-central/) | 25 | [Workday Setup Considerations: Probation Periods](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/vzv1554715251004.html) |
| 7 | [SF Hire / Rehire / Termination（可只终止一段雇佣）](https://open-exam-prep.com/study-guides/sap-sf-employee-central/employee-transactions-data-maintenance/hire-rehire-termination-no-show) | 26 | [Workday Concept: Probation Periods（规则填充 Hire/Change Job）](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/contracts-and-agreements/probation-periods/xgz1525966549554.html) |
| 8 | [Saptix: 试用期延期自动化（ISC + IC + BR）](https://saptix.com/2026/04/29/automating-probation-extensions-after-sick-leave-i/) | 27 | [Workday Transfer, Promote, or Change Job](https://doc.workday.com/admin-guide/en-us/human-capital-management/staffing/change-job/legacy-change-job/dan1370796493378.html) |
| 9 | [SAPinsider: EC Alert 与 Probation End Date 业务规则](https://sapinsider.org/alerts-in-employee-central-for-user-notifications-extended-to-custom-mdf-objects-and-processes/) | 28 | [Workday Change Job QRG（reason 列表）](https://workday.uchicago.edu/sites/workday.uchicago.edu/files/uploads/QRG_Change%20Job_4.pdf) |
| 10 | [SF OData 生效日查询语义（asOfDate/fromDate）](https://www.flowstate.inc/en-gb/docs/integrations/sap-successfactors/) | 29 | [Workday Termination and BP Templates](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-supplemental-for-administrators/termination-and-business-process-templates.html) |
| 11 | [Microsoft Entra: SF 增量同步时间戳字段](https://learn.microsoft.com/bs-latn-ba/Entra/identity/app-provisioning/sap-successfactors-integration-reference) | 30 | [Workday Termination（Last Day of Work / 再雇佣资格）](https://it.tamus.edu/workdayservices/training/job_aid/termination-involuntary-tamu/) |
| 12 | [SF 集成方式总览（OData/REST/SOAP/事件通知）](https://www.lonti.com/integrations/sap-successfactors) | 31 | [Workday Integrations（RaaS）](https://doc.workday.com/workday-education/en-us/course-manuals/security-for-administrators/integrations.html) |
| 13 | [SF Permission Group 与 RBP](https://sap.gugulii.com/docs/sap-successfactors/sf-a03-01/) | 32 | [Workday Developer Glossary（Security Domains / Extend）](https://developer.workday.com/documentation/dlx1529688880052) |
| 14 | [SF Security Permissions（字段级 RBP）](https://www.yash.com/blog/security-permissions-in-successfactors/) | 33 | [Workday：BP 状态变化触发编排（Cancel/Rescind/Correct/Deny）](https://doc.workday.com/admin-guide/en-us/manage-workday/business-processes/customize-business-processes/trigger-orchestrations-on-business-process-status-.html) |
| 15 | [Workday Staffing Models（Position vs Job Management）](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-for-administrators/staffing-models.html) | 34 | [Workday Extend: Business Process Event API](https://doc.workday.com/workday-education/en-us/course-manuals/workday-extend-model-components-and-orchestrations/business-processes.html?toc=7) |
| 16 | [Workday Job Profiles 组成](https://workdaytrainings.com/workday-hcm-supervisory-orgs-and-staffing-models/) | 35 | [Workday Create Custom Notifications](https://doc.workday.com/admin-guide/en-us/manage-workday/business-processes/business-process-notifications/dan1370797382653.html) |
| 17 | [Workday Sup Org 架构（安全继承/BP 路由/汇报线）](https://samawds.com/insightblog/advanced-position-management-architecture-in-workday-hcm-supervisory-organizations-vs-job-profiles/) | 36 | [Workday Adaptive Workforce Planning（headcount 规划在 HCM 之外）](https://www.workday.com/en-us/products/adaptive-planning/workforce-planning/overview.html) |
| 18 | [Workday 经理与 Supervisory Organization](https://erp.umd.edu/training-resources/workday-learning-hubs/managers-workday) | 37 | [Workday Position Management 学习指南](https://open-exam-prep.com/study-guides/workday-pro-hcm-core/staffing-models/position-management) |
| 19 | [Workday 组织类型（Company/Cost Center worktag）—沿用对标研究 #9](https://doc.workday.com/admin-guide/en-us/manage-workday/organizations/hyy1482338118782.html) | 38 | [SF 组织与职位结构（Legal Entity/BU/Division/Dept）](https://activate-hr.de/successfactors/die-zentrale-organisationsstruktur-in-successfactors-employee-central/) |