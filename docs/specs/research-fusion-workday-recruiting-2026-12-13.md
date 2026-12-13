# Fusion / Workday 招聘（Recruiting）对标研究

> 性质：**研究报告（非实现规格）** · 2026-12-13 · 服务于 B2
>
> 研究对象：Oracle Fusion Cloud Recruiting（Talent Management 套件）与 Workday Recruiting。
> 目的：为 HCM 路线图 Phase B2「招聘 ATS」确定对象模型、最小闭环边界与明确不做的范围。
> 资料基准：Oracle 帮助中心 25B 及无版本号最新页；Oracle 26A/26C Readiness 检索片段；Workday Education 课程手册（2026-07-10 更新）与 Workday Admin Guide；国内厂商官网/产品手册；《个人信息保护法》原文。
> 说明：全文区分「官方文档事实」「厂商自述」「本文分析建议」；版本不确定处集中标注在 §10。

---

## 1. 结论先行

1. **两家产品的骨架都是「需求单 + 申请单 + 阶段状态机」，不是「简历库」**。真正决定 ATS 能力上限的是阶段模型（Phase/State 或 Business Process 步骤）与阶段上的动作、守卫条件、原因码，而不是简历字段多少[cite:2][cite:22]。
2. **招聘需求（Requisition）在招聘域是独立单据，与职位（Position）/编制（Headcount）是「引用 + 快照」关系，不是强同步**。Oracle 明确：由职位创建的招聘需求会复制职位字段，但之后修改职位、职类或模板，**不会回写招聘需求**[cite:3]；Workday 在 position management 模式下，招聘需求是「申请新建职位，或往既有职位招人」的正式请求[cite:21]。
3. **招聘需求的「招聘人数」通常只是计划值，真正的编制消耗发生在录用环节**。Oracle 的 Number of Openings 默认取「职位编制 − 在职人数」，算出 0 或负数时回落为 1[cite:3]，说明它只是招录上限提示，不等同于占编。
4. **阶段模型的关键不是「有几步」，而是「可配置 + 有守卫 + 有动作」**。Oracle 的 Candidate Selection Process 由阶段（Phase）与状态（State）两层组成，Offer 与 HR 为强制阶段，HR 必须最后；Pipeline 类型流程不含 Offer/HR，因为不发生录用[cite:2]。
5. **Offer 是全流程唯一强审批节点**。两家都把 Offer 审批单独抽出来，且审批人看到的应是「候选人最终会看到的那份 Offer Letter」[cite:13]；Offer 接受后交接给 HR / 触发 Hire，而不是由招聘继续走完入职[cite:14][cite:22]。
6. **背景调查是「外部服务 + 状态回传」，不是自建流程**。Oracle 以 screening package 挂到招聘需求上，再由伙伴执行并把 11 种状态回传[cite:12]；Workday 把 Background Check 做成 Job Application 的一个可选子流程并靠 connector 对接[cite:21][cite:22]。
7. **人才池（Talent Pool / Candidate Pool）服务的是「未来需求」，与当前申请必须分离**。Workday 明确区分 Candidate（人）、Job Application（针对某职位或 evergreen 需求的申请）、Candidate Pool（分组蓄水）[cite:21][cite:25]，且一个人可同时有多个进行中的申请[cite:22]。
8. **对本平台的取舍**：B2 应做「记录型 ATS」，最小闭环 = 需求审批 → 发布（仅记录/只读职位页）→ 候选人/申请 → 面试 → Offer 审批 → 调用既有 `hire`；渠道直连、简历解析、AI 评分、背调机构对接全部不进 MVP。

---

## 2. 研究边界

- **只对标招聘域**：不覆盖薪酬测算、绩效、学习发展；Offer 里的薪资只作为字段与审批对象讨论，不涉及薪资引擎。
- **只对标「流程与对象」**：不讨论 UI 布局、移动端适配、具体表结构与接口签名。
- **两家产品的公共前提**：都假设已有职位/编制、组织、人员主数据，招聘是 HCM 的前置环节。本平台已具备 `position`、编制校验与 `employee_lifecycle_service.hire`，前提成立。
- **中国本地化只做简短对照**（§5），目的是论证「不自研简历解析、不直连渠道」的取舍依据，不是选型报告。

---

## 3. Oracle Fusion Recruiting 能力域拆解

### 3.1 招聘需求（Job Requisition）与 Position / Headcount 的关系

| 维度 | 官方行为 | 含义 |
|---|---|---|
| 需求类型（Requisition Type） | Standard（标准招聘）/ Pipeline（储备型）[cite:2] | Pipeline 走的是「先聚人、后匹配」，不产生录用 |
| 创建方式（Use） | 可基于 Position 创建，也可用空白表单或模板创建[cite:3] | 基于职位是主流路径 |
| 职位可选范围 | 默认只允许 Hiring Status = Approved 的职位；取消该选项后可选全部状态并给警告[cite:3] | 编制审批是招聘的前置闸门 |
| 招聘人数 | Number of Openings 默认 = 职位编制 − 当前在职人数；≤0 时回落为 1[cite:3] | 计划值，不是占编凭据 |
| 字段来源 | 职位、职类（Job）、模板、画像（Profile）依次兜底复制；招聘负责人、用人经理、候选人选拔流程可来自需求模板[cite:3] | 复制是单向快照 |
| 与职位同步 | **不同步**：修改职位/职类/模板/画像不会影响已建需求[cite:3] | 需求必须自持一份可审计的岗位快照 |
| 审批 | 需求走 BPM 审批；26B 有 Redwood 需求审批页的社区问题反馈[cite:17] | 审批是需求单的固有环节 |
| 特殊路径 | 「申请新职位」流程里可勾选 Requisition Details，**需求只在职位审批通过后才创建**[cite:4] | 需求不能先于编制存在 |

**结论**：Requisition 是招聘域的主单据，持有一份「岗位快照 + 招聘计划 + 流程选择」；Position/Headcount 只是它的来源与上限约束。编制占用应由录用（offer accepted / hire）驱动，而非需求创建驱动。

### 3.2 候选人选拔流程（Candidate Selection Process）

Oracle 用一套可配置框架描述候选人如何被推进、评估与淘汰[cite:2]：

- **两层结构**：阶段（Phase）包含状态（State）；阶段的最后两个状态固定为 `Rejected by Employer` 与 `Withdrawn by Candidate`，不可删除。
- **强制阶段**：Offer 与 HR 为必需阶段，HR 必须是最后一个阶段；Offer 阶段也强制存在。
- **Pipeline 流程**：不含 Offer 与 HR 阶段，因为不发生录用；用于储备型需求。
- **阶段属性**：可设为「必填（required）」——不经过就不得继续推进；也可设为「受限（restricted）」——用于在未确认申请阶段屏蔽部分用户。
- **动作（Actions）**：可挂在阶段事件或状态进入时，满足条件自动执行（可调用工作流代理）；同一事件多个动作可排序。
- **移动条件（Move Conditions）**：状态级守卫，可用预置条件或 Fast Formula，全部满足才允许移出；特权用户可忽略。
- **原因组（Reason Groups）**：淘汰/撤回时收集结构化原因。
- **上下文绑定**：同一流程可按地点、组织、职族、职能、招聘类型（recruiting type）配置默认适用，多个流程可同时 Active。
- **外部候选人延迟**：外部投递在初始阶段的动作会入队，由定时作业执行，确保申请单创建完成后再触发。

**启示**：这是「状态机 + 守卫 + 钩子 + 上下文路由」四件套。本平台 `transitions` 能表达状态与守卫，但缺「按招聘类型/组织选择流程」的上下文绑定，也缺「状态进入即触发动作」的钩子。

### 3.3 候选人、候选人池与人才社区

- **Candidate Profile（候选人档案）** 与 **Candidate Job Application（候选人申请）** 分离：申请是「某人对某个招聘需求的一次投递」，可被移动、淘汰、撤回；档案是人的长期信息[cite:1][cite:8]。
- **Prospect（潜在候选人）**：尚未投递但被记录的候选人，可与申请、需求关联[cite:1]。
- **候选人池（Candidate Pool）**：分私有（Private）与共享（Shared）两类；用于当前或未来职位的寻源与培育，可批量操作、可创建跟进任务、可停用[cite:5]。
- **人才社区池（Talent Community Pool）**：候选人主动登记兴趣（地点、职族），系统按池参数**自动**加入，**不可手工添加**[cite:6][cite:7]；支持从第三方（LinkedIn、Indeed）导入画像或上传简历[cite:6]。
- **相似候选人（Similar Candidates）**：基于一份候选人档案推荐最多 30 个相似人选，属于 AI 辅助寻源，部分国家可隐藏[cite:9]。
- **来源追踪（Source Tracking）**：区分 Source 与 Medium（如 `job requisition` / `candidate profile` / `manual add`），并生成 utm 参数，用于渠道效果分析[cite:8]。

**启示**：「人」与「申请」分离是硬结论；人才池是 P2 能力，先留出对象位即可。

### 3.4 面试与评估

- **面试是申请的子资源**：在申请的 Interviews 页签查看状态；完成后显示 Completed[cite:10]。
- **面试安排模板（Interview Schedule Template）**：管理员预置模板，招聘人员/用人经理按模板批量排期，减少重复录入；可配置面试时长[cite:11]。
- **自助排期**：可代表候选人排期，也可邀请候选人自选时间；排期、改期、取消都会通知面试官与候选人[cite:10]。
- **评估**：招聘需求上可挂评估包（assessment package），候选人可在投递阶段和/或选拔阶段完成；结果回传到需求/申请侧[cite:1][cite:2]。
- **26B 相关**：二手来源提到 Redwood 支持「创建面试排期模板」「创建需求时预筛问题」，以及按 AI 评分排序申请列表[cite:17][cite:18]（**版本与范围未逐页验证**）。

### 3.5 Offer 与 Offer Letter

- **Offer 内容**：拟入职日期、岗位任用（Job Assignment）、薪资及其他薪酬组成；候选人接受或拒绝[cite:14]。
- **Offer Letter**：基于模板生成，可调整；审批人收到的通知里可打开「候选人将看到的那份 Offer Letter」，且字段级权限可能屏蔽薪资等敏感值；附件区分候选人可见文档与内部文档[cite:13]。
- **审批**：提交后走审批流，审批人可批准/驳回；通过后才对外发出[cite:13]。
- **交接**：候选人接受 Offer 后，申请交由 HR 专员完成员工记录收尾[cite:14]，即进入 HR 阶段/录用流程。

### 3.6 背景调查与合规衔接

- **配置位置**：背调包（screening package）挂在**招聘需求**上（Screening Services 区），创建时有模板则自动带入，可在草稿或「尚无申请」的状态下修改[cite:12]。
- **执行方**：由背调伙伴执行，结果回传；也可在 Fusion 内直接选包[cite:12]。
- **状态集合**（11 种）：Canceled、Candidate Input Required、Complete、Completed - Pass、Completed - Fail、Completed - To Be Verified、Declined By Candidate、Error、Initiated、In Progress、Not Triggered[cite:12]。
- **关键限制**：伙伴不感知申请状态变化，候选人可能在申请已淘汰后仍完成评估，伙伴也可能继续回传结果[cite:12]——所以本地必须有「结果是否仍被采纳」的判断，不能盲信回传。
- **与本平台合规的衔接点**：背调结论应落为**合规检查（compliance check）的一种结果**，复用既有合规模块的结论、证据附件、审计；不要另建一套背调流程对象。

### 3.7 招聘管道分析

- **标准指标口径**（Oracle Analytics HCM - Talent Acquisition 主题域）[cite:15]：
  - Open Requisitions：期末处于 open 阶段的需求数；
  - Recruitment Pipeline：某时点各阶段（phase）的申请数量；
  - Offer Extended to Hire %：录用数 / 已发出 Offer 数；
  - Offers Diversity：Offer 的多样性分布。
- **需求级概览指标**（23A 起）：按阶段、来源、候选人类型分析申请分布（二手来源，未验证）[cite:17]。
- **OTBI 招聘主题域**：可分析招聘周期、需求老化（requisition aging）、开放人数、预算信息[cite:16]。

**启示**：MVP 只需三个口径——在招需求数、各阶段申请数（漏斗）、Offer→入职转化率；其余留 P2。

---

## 4. Workday Recruiting 能力域拆解

### 4.1 Job Requisition

- **定义随 staffing model 变化**：position management 下，招聘需求是「新建职位或往既有职位招人」的正式请求；job management 下则更灵活[cite:21]。
- **构成要素**：职位/职类画像、资质（含 competency）、问卷（可对选项赋正负分并汇总到候选人记录）、招聘流程步骤、审批[cite:24]。
- **审批**：招聘需求走业务过程（Business Process）审批，26B 起需求相关页面迁移到 Redwood 体验（二手来源，未验证）[cite:18]。
- **Evergreen Requisition（常青需求）**：面向高频、季节性、难招岗位，持续收简历；行为与普通需求一致，但候选人**不能进入 Employment Agreement 或 Hire 阶段**，必须先转到关联的普通招聘需求；Evergreen 与职位**没有任何关系**[cite:23]。

### 4.2 Candidate / Job Application / Evergreen

| 对象 | 定义 | 关键规则 |
|---|---|---|
| Candidate | 人（可含内部员工与外部候选人） | 可与多个申请关联；候选人池成员可跨池[cite:25] |
| Job Application | 「某人对某职位/常青需求的一次申请」 | 一个人可同时有多个进行中的申请；申请随需求展示需求编号/名称[cite:21][cite:22] |
| Evergreen Requisition | 持续蓄水的需求 | 可关联一个或多个普通需求；候选人可带全部数据与流程历史迁移；也可迁回[cite:23] |

- **迁移规则**：Evergreen → 普通需求后申请即与原需求脱钩，全部数据与历史随迁，并在 Activity Stream 留痕；被淘汰/撤回的候选人不可迁移[cite:23]。
- **合规报表**：Consolidated Candidate Pool Snapshot 用于 OFCCP 场景，把「决策时点仍可被考虑的常青候选人」与「普通需求上的候选人」合并成申请人池，再喂给 Candidate Flow 报表[cite:23]。

### 4.3 面试与 Scorecard

- **面试是 Job Application 的子流程**：Interview 子流程允许面试小组评分与评论；结束后可决定加面、推进或淘汰[cite:22]。
- **两种排期方式**：
  - Schedule Interview Team：单页排期，面试信息在工作外沟通；
  - Schedule Interview：多页（预日历/日历/提交），可配 Outlook 365 或 Google Calendar 集成，支持改期、会议室/地点、面试类型、视频会议链接；**不依赖日历集成也可用**；候选人可在 Candidate Home 查看面试日程[cite:22]。
- **自助排期**：候选人可自选时段；管理员维护自助日历类型与日历，并把日历分配到需求上[cite:22]。
- **Scorecard 的术语澄清**：Workday 官方课程手册使用 **Interview Feedback / Rating（面试反馈与评分）** 描述「面试官按维度打分并写评语、汇总到候选人记录」，并未把 `Scorecard` 作为标准对象名；业界（含第三方集成商）通称 scorecard[cite:21][cite:22]。本报告用「面试评价（Scorecard 语义）」表述，避免虚构对象名。
- **问卷评分**：需求上的问卷可对每个选项赋分（可正可负），完成问卷后总分显示在候选人记录上，并参与排名[cite:24][cite:30]。

### 4.4 Offer（含审批与电子签衔接）

- **Offer 是子流程**：Offer 与 Employment Agreement 分开配置；Offer 内可嵌「建议薪酬 / 一次性付款 / 股票授予」等子步骤，`Make Offer`（做出录用决定）作为完成步骤[cite:29]。
- **审批**：招聘人员提交 Offer 详情后路由给用人经理/薪酬审批人，审批通过后才生成 Offer Letter 文档任务[cite:29]。
- **Offer Letter**：审批完成后生成文档任务，招聘人员在发出前可复核与编辑模板产物[cite:29]。
- **电子签**：Workday 自带电子签，或集成 Adobe Acrobat Sign、DocuSign 捕获签名[cite:21]。
- **顺序可编排**：Job Application 是**动态**业务过程，Review 为起点、Ready for Hire 为终点，中间步骤顺序由租户配置，可线性也可多路径[cite:22]。

### 4.5 人才池（Candidate Pool / Talent Pool）

- **两类池**：动态池（按搜索条件持续自动纳人，上限 5 万）与静态池（手工加入，上限 2.5 万）；池可公开或私有，人可同时在多个池，池可含内部员工与外部候选人[cite:25][cite:26]。
- **寻源动作**：Find Candidates / My Candidates 报表支持加入池、比较、邀请投递、发消息，动作受域权限控制[cite:27]。
- **候选人网格**：可配置扁平网格，按招聘阶段筛选、排序、批量操作，不需要在页签间跳转[cite:28]。

### 4.6 Pre-hire 与入职衔接（Ready for Hire → Onboarding）

- **Ready for Hire 是终点步骤**，也是招聘与入职的分界；其动作包括：自动下架职位、收集最终问卷、**自动淘汰其余所有申请**[cite:22]。
- 进入该步骤会给指定角色发 My Tasks 待办；若只配置了 Initiation 步骤，招聘人员无需操作[cite:22]。
- **触发 staffing 业务过程**（依配置）：Hire、Contract Contingent Worker、Change Job、Convert Contingent Worker、Add Additional Job[cite:22]。
- **合规校验点**：在多数公开实施案例中，Ready for Hire 前还需核对背调结果与 Offer 阶段信息是否一致（二手共性做法，未逐份验证）。
- **启示**：Ready for Hire 本质是「调用 `hire` 之前的前置校验闸门」——正是本平台 B2 需要补的那一层（背调/资质/薪资一致性/重复入职校验）。

### 4.7 招聘报表

- 招聘侧报表覆盖：需求与申请状态、Source of Hire（录用来源）、淘汰原因分布（dispositioning）、候选人池快照、Candidate Flow（合规）、招聘周期[cite:21][cite:23]。
- 报表与 HCM 同库，天然可与在职人数、编制、组织口径对齐[cite:21]。

---

## 5. 中国本地化差异（简短）

| 维度 | 飞书招聘 / Moka / 北森 的常见做法 | 对本平台的含义 |
|---|---|---|
| 简历解析 | 飞书招聘强调「轻松解析复杂简历、高精度模糊查重」[cite:31]；北森称 AI 解析准确率 96.8%（厂商自述）并自动查重[cite:34] | 解析是重资产（版式多、语种多、长期维护），自研性价比低 |
| 渠道管理 | Moka 主打多渠道聚合、职位一站式发布、简历统一汇总[cite:32]；飞书招聘强调打通人事/OA[cite:31] | 渠道账号与发布 API 是另一条产品线，不属于 ATS 内核 |
| 面试日历 | Moka 提供面试日历、面试官组、自动提醒、面试反馈、面试官日历反向同步、扫码签到[cite:32][cite:33]；Workday 亦有自助排期日历[cite:22] | 日历/视频是体验差异点，但不是最小闭环的必需项 |
| 人才库 | 三家都做人才库分层运营与激活[cite:32][cite:34] | 与 Workday/Oracle 的 Pool 语义一致，属 P2 |
| 合规 | 简历属个人信息：处理需合法性基础（同意、或人力资源管理所必需、或法定义务）[cite:35]；同意须知情、自愿、明确[cite:35]；保存期限限于实现目的所必要的最短时间[cite:36]；委托处理须以合同约定目的、方式、范围与安全义务[cite:36] | 候选人数据必须带「授权来源/授权时间/保留到期日/删除动作」，且删除要可执行、可审计 |

**取舍依据**：国内厂商的竞争力集中在「渠道 + 解析 + 日历/视频」，这三项都需要长期运营与外部账号体系；本平台的差异化在「元数据驱动 + 与编制/任职/入职编排同库」。因此 B2 应把这三项留白，用字段与附件承接，把力气放在「需求—申请—Offer—hire」的闭环与审计上。

---

## 6. 对象模型对标表

### 6.1 对象映射

| 能力 | Oracle Fusion | Workday | 本平台拟建对象 | 必要性 |
|---|---|---|---|---|
| 招聘需求 | Job Requisition（Standard / Pipeline） | Job Requisition / Evergreen Requisition | `recruiting_requisition` | 必须 |
| 需求与职位/编制关系 | Use = Position；Number of Openings 取编制余额[cite:3] | Position（position management）[cite:21] | `position_id` + `openings`（引用不复制编制） | 必须 |
| 候选人（人） | Candidate Profile / Prospect | Candidate / Prospect | `candidate` | 必须 |
| 申请（一次投递） | Candidate Job Application | Job Application | `job_application` | 必须 |
| 阶段定义 | Candidate Selection Process（Phase/State） | Job Application BP + 子流程 | 阶段配置（MVP 可用固定枚举） | 必须（配置化 P1） |
| 阶段历史 | 申请阶段/状态 + 动作记录 | BP History / Activity Stream | `job_application_stage_history` | 必须 |
| 面试 | Candidate Interview + 排期模板 | Interview 子流程 + 排期 | `interview` | 必须 |
| 面试评价 | 评估包 / 问卷结果 | Interview Feedback（业界 scorecard） | `interview_feedback` | 必须（P1 可简化为评分+评语） |
| Offer | Job Offer + Offer Letter | Offer + Offer Letter | `offer`（+ 文档产物） | 必须 |
| Offer 审批 | BPM 审批 | Offer 业务过程审批 | 复用平台审批（`service_request`） | 必须 |
| 背景调查 | Screening Package + 伙伴 + 状态[cite:12] | Background Check 子流程 + connector | 复用 `compliance_check` 结论 + 报告附件 | P2 |
| 人才池 | Candidate Pool / Talent Community | Candidate Pool / Talent Pool | `talent_pool` + 成员关系 | P2 |
| 渠道来源 | Source / Medium + utm[cite:8] | Source of Hire | `source_channel` 字段（枚举 + 备注） | 必须（仅字段） |
| 招聘指标 | Open Reqs / Pipeline / Offer→Hire %[cite:15] | Recruiting 报表 | 报表视图（三口径） | P1 |

### 6.2 字段与关系：必须项 vs 后置项

| 对象 | 必须（MVP） | P1 | P2 以后 |
|---|---|---|---|
| `recruiting_requisition` | 需求编号、标题、关联职位（可空）、招聘人数、招聘类型、用人部门/地点、JD、招聘负责人、用人经理、状态、期望到岗日、审批单号 | 需求模板、Pipeline 类型、多渠道发布记录 | 预算/成本中心、多法人、多语言版本 |
| `candidate` | 姓名、手机、邮箱、来源渠道、简历附件、授权时间、保留到期日 | 查重键（手机/邮箱规范化）、教育/工作摘要、标签 | 人才社区画像、第三方画像导入、相似候选人 |
| `job_application` | 候选人、需求、当前阶段、阶段进入时间、结论（在流程/淘汰/撤回/已录用）、淘汰原因 | 阶段配置化、并行多申请视图、批量操作 | 迁移到其他需求/常青需求 |
| `interview` | 申请、轮次、面试官（员工）、开始时间、时长、方式、地点/链接、状态 | 面试小组、改期记录、自助排期 | 日历双向同步、视频会议集成 |
| `interview_feedback` | 面试、评分、评语、结论（通过/待定/淘汰） | 维度评分表、问卷评分汇总 | 面试官质量分析、AI 摘要 |
| `offer` | 申请、岗位、职级、薪资、入职日期、试用期、状态、版本号、审批单号 | Offer Letter 模板产物、失效日期、接受/拒绝原因 | 电子签对接、薪酬带宽校验 |
| 关系 | 候选人 1–N 申请；需求 1–N 申请；申请 1–N 面试；申请 1–1 有效 Offer；申请 1–N 阶段历史 | 候选人 ↔ 人才池多对多 | 常青需求 ↔ 普通需求多对多 |

**命名建议**：`recruiting_requisition` / `candidate` / `job_application` / `interview` / `offer` 五个对象即可承载闭环；`interview_feedback`、`job_application_stage_history` 作为从属表；`talent_pool` 留 P2 占位。

---

## 7. 与本平台的差距

**已具备（可直接复用）**

- 人员与任职主数据（`employee`、`assignment`）、组织/职位（`position`）、编制校验；
- 入职编排 `employee_lifecycle_service.hire` 与入职旅程（`journey`）；
- 通用审批与任务（`service_request` / 审批 / 待办）、文档（`person_document`）、审计日志、通知；
- 合规检查与资质技能链，可承接背调结论。

**缺口（B2 需补）**

1. **没有「未入职的人」这个实体**：`employee` 语义是已入职员工，候选人不能塞进员工表；
2. **没有申请与阶段历史**：平台 `transitions` 是为单据审批设计的线性流转，不适合「多轮、可回退、可并行、可跳过」的招聘阶段；
3. **没有面试与评价对象**：面试官是员工，候选人是外部主体，二者需要分离引用；
4. **没有 Offer 版本与审批快照**：Offer 金额/日期会多次调整，必须留版本，且审批看到的必须是与候选人收到的一致；
5. **没有候选人个人信息生命周期**：授权来源、保留到期、删除动作目前无载体（PIPL 要求）；
6. **没有招聘口径**：在招需求数、阶段漏斗、Offer→入职转化缺少统一视图。

---

## 8. B2 最小闭环建议

### 8.1 MVP 范围（7 步）

1. **需求**：HR/用人经理建招聘需求（关联职位可选、招聘人数、招聘类型、JD、期望到岗日），提交审批；审批通过置为「在招」。
2. **发布**：生成一条内部职位记录 + 只读职位页（可复制链接分享）；外部渠道由 HR 手工复制 JD 发布，**系统不接渠道账号**。
3. **候选人/申请**：HR 代录候选人（姓名、手机、邮箱、简历附件），选择需求生成申请；按手机/邮箱精确查重并提示重复。
4. **面试**：为申请安排 1..N 轮面试（面试官=在职员工、时间、方式、地点/链接），面试官提交评分+评语+结论；支持取消与改期记录。
5. **Offer**：从申请生成 Offer（岗位、职级、薪资、入职日期、试用期），每次调整升版本；提交审批，通过后标记「已发出」；记录接受/拒绝/过期。
6. **入职衔接**：Offer 接受后做前置校验（背调结论、资质、重复入职、编制），通过则调用 `employee_lifecycle_service.hire` 生成员工与任职，并触发 `journey`；回写需求已招人数、关闭其余申请。
7. **关闭**：招满/取消/超期关闭需求；未占用编制自动释放。

### 8.2 与既有对象的依赖

| 依赖对象 | 用途 | 方向 | 风险点 |
|---|---|---|---|
| `position` | 需求引用职位、展示编制余额 | 读 | 职位停用/撤编后需求悬挂 |
| 编制校验 | Offer 接受与 hire 前校验 | 读/调用 | 「需求预占」与「录用占用」口径冲突 |
| `service_request` / 审批 | 需求审批、Offer 审批 | 写/读 | 审批模板膨胀、审批人与招聘角色不一致 |
| `person_document` | 简历、Offer Letter、背调报告 | 写 | 候选人文档保留期限与删除 |
| `journey` | 入职旅程触发 | 触发 | 重复触发/幂等 |
| `employee_lifecycle_service.hire` | 生成员工与任职 | 调用 | 重复 hire、Offer 与 hire 参数不一致 |
| 任务/通知 | 面试待办、审批待办、Offer 到期提醒 | 写 | 待办风暴、面试官离职导致任务悬空 |

### 8.3 关键设计取舍

1. **候选人与员工分离**：`candidate` 独立存在，`hire` 时才落 `employee`/`assignment`，并保留 `candidate_id` 回链。好处是再入职、黑名单、招聘历史可追溯；代价是「同一个人」的合并需要人工确认（手机/邮箱可能变更）。
2. **招聘阶段不复用平台单据 `transitions`**：`job_application` 用独立「当前阶段 + 阶段历史」，只在**需求审批**与**Offer 审批**两个点接平台审批。理由：招聘阶段可回退、可并行多申请、可跳过、可由面试评价驱动，塞进线性审批机会在 P1 阶段失控。
3. **编制占用放在 Offer 接受 → hire，而不是需求创建**：需求只记「计划人数」并做软校验，避免需求一建就锁死编制；代价是可能出现「多个需求同时招、超编」——用 Offer 接受时的硬校验兜住。
4. **面试不新建日历引擎**：MVP 只存时间/面试官/地点/链接，复用平台任务与通知；日历/视频会议对接留 P2。理由：日历同步涉及外部账号与冲突检测，收益低于闭环本身。
5. **Offer 与 Offer Letter 分离**：Offer 是结构化数据（可版本化、可审批），Letter 是模板产物（走文档版本）。审批看的是「Letter 快照 + 关键字段」，避免审批后改金额。
6. **渠道只做来源字段**：`source_channel` 用枚举 + 备注，不建渠道账号、不做发布 API；来源统计精度靠人工维护，接受这一损失。

### 8.4 分期

| 阶段 | 内容 |
|---|---|
| P0（MVP） | 需求+审批、候选人/申请代录、阶段推进与历史、面试+评价、Offer+审批、hire 衔接、三个指标 |
| P1 | 一次性投递链接、Offer Letter 模板、查重与合并、阶段配置化、招聘漏斗报表、候选人数据保留到期提醒 |
| P2 | 人才池、背调结论接入、渠道 API、简历解析、AI 匹配评分、日历/视频集成、常青需求 |

---

## 9. 明确不做

1. **渠道直连**：不与猎聘/BOSS/51job/智联等做账号授权、职位发布、简历回收 API（与路线图 Q4 结论一致；Q4 若改为「要」，也应单独立项）。
2. **简历解析引擎**：不做 PDF/DOCX 结构化抽取、字段映射、模糊查重算法；简历只存附件 + 人工录入关键字段。
3. **AI 匹配评分**：不做自动打分与排序；若未来引入，必须先解决可解释性与合规审查（避免歧视性特征）。
4. **背调机构对接**：不接第三方背调 API；只在合规模块记录结论、报告附件与状态。
5. **候选人账号体系与外部门户**：MVP 不做候选人注册/登录/投递门户；如需要，用一次性链接收集信息。
6. **招聘营销（CRM）能力**：不做 campaign、landing page、人才培育邮件序列。
7. **电子签平台对接**：Offer 接受先用「状态 + 签回附件」，电子签留 P2。
8. **多法人/多语言/多币种招聘**：MVP 单法人、单语言、单币种。

---

## 10. 资料缺口与不确定性

| 项 | 状态 | 处理 |
|---|---|---|
| Oracle 26B 官方 What's New 全文 | 未取得 | 26B 特性（AI 评分排序、需求审批 Redwood、Offer AI 助手）仅来自二手来源[cite:17][cite:18]，**版本与范围未验证**，本文不作为结论依据 |
| Oracle 26C Readiness 页面 | 仅检索片段 | 需求默认值与校验规则增强[cite:19]，**未逐页验证** |
| Workday Offer / Employment Agreement 详细章节 | 需 Community 登录，仅取课程手册与中文帮助页 | 审批与电子签结论以公开页为准，**细节未验证** |
| Workday `Scorecard` | 官方课程手册用 Interview Feedback / Rating | 本文按「面试评价（scorecard 语义）」表述，**不虚构对象名** |
| 国内厂商解析准确率等数字 | 厂商自述 | 仅用于说明「解析是重资产」，不作性能基准 |
| PIPL 具体保留期限 | 法律只要求「最短必要」，无统一天数 | 需本平台自定保留策略（如招聘结束后 N 个月），并在文档中写明依据 |

---

## 11. 来源清单

**Oracle Fusion Recruiting**

1. [cite:1] Oracle Fusion Cloud Talent Management — Using Recruiting（25B PDF）: https://docs.oracle.com/en/cloud/saas/talent-management/25b/faush/using-recruiting.pdf
2. [cite:2] Create a Candidate Selection Process: http://docs.oracle.com/en/cloud/saas/talent-management/faimh/create-a-candidate-selection-process.html
3. [cite:3] Create a Job Requisition Based on a Position（25B）: https://docs.oracle.com/en/cloud/saas/talent-management/25b/faush/create-a-job-requisition-based-on-a-position.html
4. [cite:4] Create a Job Requisition When Requesting a New Position: http://docs.oracle.com/en/cloud/saas/talent-management/faush/create-a-job-requisition-when-requesting-a-new-position.html
5. [cite:5] Candidate Pool（24B）: https://docs.oracle.com/en/cloud/saas/talent-management/24b/faush/candidate-pool.html
6. [cite:6] Talent Community Pool: http://docs.oracle.com/en/cloud/saas/talent-management/faush/talent-community-pool.html
7. [cite:7] Create a Talent Community Pool: http://docs.oracle.com/en/cloud/saas/talent-management/faush/create-a-talent-community-pool.html
8. [cite:8] Candidate Source Tracking: http://docs.oracle.com/en/cloud/saas/talent-management/faush/candidate-source-tracking.html
9. [cite:9] Similar Candidates: http://docs.oracle.com/en/cloud/saas/talent-management/faush/similar-candidates.html
10. [cite:10] Candidate Interviews: http://docs.oracle.com/en/cloud/saas/talent-management/faush/candidate-interviews.html
11. [cite:11] Implementing Recruiting（24A PDF，面试排期模板/时长）: https://docs.oracle.com/en/cloud/saas/talent-management/24a/faimh/implementing-recruiting.pdf
12. [cite:12] Background Check: https://docs.oracle.com/en/cloud/saas/talent-management/faush/background-check.html
13. [cite:13] Approve a Job Offer: http://docs.oracle.com/en/cloud/saas/talent-management/faush/approve-a-job-offer.html
14. [cite:14] Using Recruiting（24A PDF，Job Offers 章）: https://docs.oracle.com/en/cloud/saas/talent-management/24a/faush/using-recruiting.pdf
15. [cite:15] Oracle Analytics — Recruiting KPIs（26R1）: http://docs.oracle.com/en/cloud/saas/analytics/26r1/fahia/recruiting-kpis.html
16. [cite:16] Oracle BI EE — Human Resources Recruiting Subject Area（PDF）: https://www.oracle.com/technetwork/middleware/bi/documentation/e-hcm-hr-recruit-2606438.pdf
17. [cite:17] Kovaion — Oracle Recruiting Cloud 26B: AI Rating Sort（二手）: https://www.kovaion.com/blog/oracle-recruiting-cloud-26b-ai-rating-sort-for-job-applications/
18. [cite:18] Quest Oracle Community — Recruiting Cloud 26B What's New（二手）: https://questoraclecommunity.org/events/webinars/607700-hcm-oracle-fusion-recruiting-cloud-26b-whats-new-features/
19. [cite:19] Oracle 26C Readiness — Redwood Defaulting/Validation in Create Job Requisition: http://docs.oracle.com/en/cloud/saas/readiness/hcm/26c/recr-26c/26C-recruiting-wn-f47363.htm
20. [cite:20] Oracle 26A Readiness — Relevance Search in Job Requisitions List: http://docs.oracle.com/en/cloud/saas/readiness/hcm/26a/recr-26a/26A-recruiting-wn-f42147.htm

**Workday Recruiting**

21. [cite:21] Introduction to Workday Recruiting（课程手册，2026-07-10）: https://doc.workday.com/workday-education/en-us/course-manuals/recruiting-for-administrators/introduction-to-workday-recruiting.html?toc=1
22. [cite:22] Recruiting Subprocesses（课程手册）: https://doc.workday.com/workday-education/en-us/course-manuals/recruiting-for-administrators/recruiting-subprocesses.html?toc=8
23. [cite:23] Evergreen Requisitions（课程手册）: https://doc.workday.com/workday-education/en-us/course-manuals/recruiting-for-administrators/evergreen-requisitions.html
24. [cite:24] Job Requisition Components（课程手册）: https://doc.workday.com/workday-education/en-us/course-manuals/recruiting-for-administrators/job-requisition-components.html
25. [cite:25] Prospects and Candidates（课程手册，候选池类型与上限）: https://doc.workday.com/workday-education/en-us/course-manuals/recruiting-for-administrators/prospects-and-candidates.html
26. [cite:26] Steps: Manage Candidate Pools（Admin Guide）: https://doc.workday.com/admin-guide/en-us/human-capital-management/recruiting/candidates/prospect-and-candidate-management/jai1401744977771.html
27. [cite:27] Concept: Find Candidates（Admin Guide）: https://doc.workday.com/admin-guide/en-us/human-capital-management/recruiting/candidates/prospect-and-candidate-management/pzt1495721762209.html
28. [cite:28] Improved Configurable Candidate Grid（Admin Guide）: https://doc.workday.com/admin-guide/en-us/human-capital-management/recruiting/candidates/prospect-and-candidate-management/concept--configurable-candidate-grid.html?toc=3.3.1.19
29. [cite:29] 步骤：配置录用业务流程（中文帮助）: https://doc.workday.com/admin-guide/zh-cn/human-capital-management/-1/-12/san1462472397084.html
30. [cite:30] Steps: Set Up Candidate Rating and Ranking（Admin Guide）: https://doc.workday.com/admin-guide/en-us/human-capital-management/recruiting/candidates/candidate-ranking/fan1676398276582.html

**中国本地化与合规**

31. [cite:31] 飞书招聘官网（简历解析、模糊查重、三合一面试工作台）: https://hire.feishu.cn/
32. [cite:32] Moka 招聘流程管理系统（渠道聚合、面试日历、面试反馈）: https://www.mokahr.com/features/pipeline
33. [cite:33] Moka 智能化招聘管理系统产品手册（PDF）: https://www.mokahr.com/pdf/2021-7-30Moka_ATS%E4%BA%A7%E5%93%81%E4%BB%8B%E7%BB%8D%E6%89%8B%E5%86%8C.pdf
34. [cite:34] 北森 — AI 招聘系统（简历解析/查重/人才库，厂商自述）: https://www.beisen.com/res/2311.html
35. [cite:35] 中华人民共和国个人信息保护法（中国人大网）: http://www.npc.gov.cn/npc/c2/c30834/202108/t20210820_313088.html
36. [cite:36] 光明网 — 实习结束后个人信息如何处理（保存期限「最短必要」解读）: https://politics.gmw.cn/2026-12/10/content_39146828.htm

> 共 36 条来源。所有 URL 于 2026-12-13 检索；标注「未验证」的条目仅作方向性参考，不作为 B2 范围决策依据。