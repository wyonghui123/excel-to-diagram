# HCM B3 绩效与目标：Oracle Fusion Performance Management / Workday Talent Optimization 对标研究

> 日期：2026-12-15｜性质：**研究稿（对标 + 落点建议）**，不含 DDL / 接口签名
> 用途：为 HCM Phase B3「绩效与目标」的规格边界与最小对象模型提供依据
> 方法：厂商官方文档优先（标记【官方】），产品页/社区为旁证（【旁证】），检索不到的标【未验证】；访问日期均为 2026-12-15
> 上游：[HCM 路线图](roadmap-hcm-2026-12-10.md) B3 行（目标库、评估周期、评级、校准；依赖任职、岗位）、[Fusion vs Workday HCM 总览](research-oracle-fusion-vs-workday-hcm-2026-12-05.md)、[人员资质与技能规格](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md)
> 实现规格：[spec-hcm-performance-b3-2026-12-15.md](spec-hcm-performance-b3-2026-12-15.md)
> 头部产品扩展研究：[research-hcm-performance-leaders-2026-12-15.md](research-hcm-performance-leaders-2026-12-15.md)
> AI 原生组织趋势研究：[research-hcm-ai-native-performance-2026-12-15.md](research-hcm-ai-native-performance-2026-12-15.md)

---

## §0 结论先行

1. **共同主干 = 目标 + 评估周期/评估文档 + 评分量表 + 校准 + 持续反馈/Check-in**。两家都把「目标管理」与「正式评估」解耦：目标全年可维护，正式评估只是一次引用/快照。Oracle 用 **performance template → performance document**（模板驱动），Workday 用 **review category / review type / employee review template → employee review**（配置项拼装）。
2. **Oracle Fusion 的核心是「模板 + 流程流」**：performance template 组合文档类型、资格条件、角色、流程流（最多 9 个任务）、分区（section）、评分模型与计算规则；performance document 是「员工 × 评审周期」的实例，支持标准文档、随时（anytime）文档、Check-In 文档、All-in-One 评估 [1][2][3]。
3. **Workday 的核心是「四类评审 + 模板分区」**：员工评审分 Individual Development Plan、Disciplinary Action、Performance Improvement Plan、Performance Review 四类；review type 共享同一业务过程；模板可用 10 个交付 section、单模板最多 14 个 section、每个 section 只能用一次；只有主职（primary job）可生成评审 [24][27]。
4. **目标管理两家都强调「个人目标可对齐组织目标、可下发/级联、可量化进度与权重」**：Oracle 有目标库、目标计划（goal plan）、共享目标与 Align 能力；Workday 有 individual goals / organization goals、Cascade Goals、Goal Template、里程碑、Target/Actual/Min/Max、权重与 Pay for Performance（goal payout bands）[13][14][22]。
5. **校准（Calibration）两家的入口不同**：Oracle 校准发生在 **Talent Review 会议**内（box chart 支持 performance / potential / overall competencies / overall goals / impact of loss / risk of loss / talent score；26D 新增在绩效文档中 Send for Calibration，文档状态为 Precalibration / Locked for Calibration / Calibrated）[16][12]；Workday 是独立 **Calibration Program**（performance calibration 校一个评级，talent calibration 校 performance + potential；nBox 可配置、9-box 轴映射、cell limit、target box percentages、经理拖动 + 逐级 roll-up 到 controller、可隐藏员工）[23]。
6. **可见性都细到「角色 × 分区 × 评分/备注」**：Oracle 模板按角色配置 item/section 评分与备注是必需/可选（带警告）/不允许、是否向员工共享经理或参与者评分与备注、是否回写员工概要；Workday 用 domain/BP 安全组、Employee as Self（View All / View Completed Only）、模板隐藏 section、反馈匿名/机密/私密可见性 [5][27][25][31]。
7. **自研 B3 不建议一期就搬「任意模板设计器 + 任意公式」**。建议最小对象：统一 `goal`（组织/岗位/员工）、评估周期、评审模板/分区、员工评审、评分项/评分记录、评分量表、反馈、校准场次与校准结果；计算规则一期只做**加权平均 / 手动覆盖（附原因）**，Fast Formula、Band、任意问卷与九宫格后置。
8. **平台已有可复用资产**：`skills` / `person_skill` / `skill_requirement`（技能与 1–5 级）、`qualification_*`（资质证书，不与技能混用）、`position` / `assignment` / `employee`（评估对象与岗位）、`task`（任务与审批状态机）、`journey` / `journey_task`（IDP/PIP 类任务清单可参考）、`employee_data_scope`（本人/部门/层级范围）、`attachment_link`、`notification_*`、员工自助门户；**缺口**是绩效域全部对象（当前仓库无 goal / review_cycle / performance_review / calibration 等 schema）。
9. **主要缺口按闭环排序**：① 组织/岗位/员工统一目标与目标树；② 评估周期 + 模板 + 文档 + 多角色评分；③ 评分模型/计算与量表；④ 校准（绩效档位看板调整留痕）；⑤ 反馈；⑥ 绩效结果对下游（薪酬、继任、人才盘点）的只读消费契约。薪酬侧 Compensation 尚未建，B3 先冻结「已完成评审的结果查询契约」即可，不反推薪酬逻辑。
10. **建议一期边界**：目标管理（组织/岗位/员工统一目标、对齐、进度、权重）+ 年度/半年/试用期评估（自评、上级评、360 参与者、审批、确认、完成）+ 最小校准看板（绩效评级 3 档看板、调整留痕）+ 经理/员工/HR 权限三档 + 员工自助入口；**二期**再做：自定义模板设计器、任意计算规则、Touchpoints/检查点、匿名反馈与问卷库、九宫格潜力轴、人才盘点会议、人才池/继任、薪酬矩阵联动。
11. **需要拍板的点**：目标是否单独建 goal_plan（建议一期不建，以 owner + period 归属，目标周期与评估周期解耦）；评估表单可配置程度（建议 template/section 配置表，但 UI 一期只提供固定 section 类型）；胜任力是否复用 `skills`（建议复用，不新建 competency 表）；校准是否启用潜力轴（建议一期只做绩效档位看板，potential 轴字段预留）；评审中途调岗的经理归属（建议创建时快照 + HR 手工转移）。

---

## §1 本平台现状基线（代码核实）

| 能力 | 现状 | 依据 |
|---|---|---|
| 技能主数据 | 已有 `skill`（`skills`）：code 全局唯一、单父树 ≤3 级、启停与审计；定位为资源能力/工序要求的共同字典 | [skill.yaml](../../meta/schemas/skill.yaml) |
| 人员技能持有 | 已有 `person_skill`：`holder_party_id` 统一挂 party，`level` 整数 1–5，有效期/验证/复核口径与资质分表 | [person_skill.yaml](../../meta/schemas/person_skill.yaml) |
| 技能要求 | 已有 `skill_requirement`：作用域 job / position / assignment / org / project / external_engagement，`min_level` 1–5、是否强制、生效区间 | [skill_requirement.yaml](../../meta/schemas/skill_requirement.yaml) |
| 资质与证据 | 已有 `qualification_def` / `qualification_holding` / `qualification_requirement` / `qualification_verification` / `qualification_evidence`（证书/执照口径，与技能分表） | `meta/schemas/qualification_*.yaml` |
| 人员 / 任职 / 岗位 | 已有 `employee`、`assignment`、`position`；组织与成员投影、岗位权限集已有 | [employee.yaml](../../meta/schemas/employee.yaml)、[assignment.yaml](../../meta/schemas/assignment.yaml)、[position.yaml](../../meta/schemas/position.yaml) |
| 任务与审批 | 已有平台级 `task`：11 态任务状态机、`type` 含 approval/review、`executor_type`、优先级、截止；流程/审批动作可复用 | [task.yaml](../../meta/schemas/task.yaml) |
| 旅程任务 | 已有 `journey` / `journey_task`（任务编码、责任角色、截止日、状态、阻断标记），可承载 IDP/PIP 类清单 | [journey_task.yaml](../../meta/schemas/journey_task.yaml) |
| 数据范围 | 已有 `employee_data_scope` 模板（self / department / department_tree / organization） | [employee_data_scope.yaml](../../meta/schemas/employee_data_scope.yaml) |
| 附件 / 通知 | 已有 `attachment_link` 与消息中心/通知投递 | `meta/schemas/attachment_link.yaml`、`notification_delivery.yaml` |
| 员工自助 | 已有 `self_service_api.py`（目录、我的请求、福利、工资条等），可扩「我的绩效/目标/反馈」 | `meta/api/self_service_api.py` |
| 绩效与目标 | **无**：全仓无 goal / performance_review / review_cycle / rating_scale / calibration 等对象 | 全量 schema 检索 |

**判断**：B3 增量应集中在「目标 + 评估模板/文档 + 评分量表 + 校准 + 反馈」这一组绩效域对象；技能、任职、任务、审批、数据权限、附件、通知、自助入口全部复用，不重复造第二套主数据或工作流。

---

## §2 产品定位

### 2.1 Oracle Fusion Cloud HCM

- 属于 **Talent Management** 下的 **Performance Management**：核心是 performance documents（标准 / anytime / check-in / all-in-one / interim）与 performance templates；员工、经理、参与者可就目标与能力进行评级与评论；文档可面向员工、合同工、非员工创建【官方】[1]。
- 相邻能力同属 Talent Management：**Goal Management**（目标计划、目标库、评审周期）、**Check-In / Touchpoints**（检查点模板与检查点文档）、**Talent Review & Succession Management**（人才盘点会议、人才池、继任计划）、**Profiles / Enhanced Talent Profiles**（能力与人才档案）【官方】[13][18][16][21]。
- 产品间通过模板配置集成：绩效文档与 Profiles（专员/模型档案）、Goals（目标）、Talent Review、Compensation（校准期间锁定分区评分）双向衔接【官方】[2][16]。
- 流程配置强调「模板决定流程」：绩效模板包含文档类型、模板分区、流程流；流程流决定任务及顺序，HR 可为不同评估场景建立多个模板【官方】[2][3]。

### 2.2 Workday

- 能力归在 **Talent Optimization / Performance Enablement**：官方课程把绩效使能的构建块定义为 **Goals、Feedback、Development Items、Competencies**，这些能力可在任何时间录入，不必等待正式评审；也可自动带入正式评审事件【官方】[22]。
- 正式评审产品是 **Employee Reviews**，含 4 个评审类别（Individual Development Plan、Disciplinary Action、Performance Improvement Plan、Performance Review），每类有独立业务过程与模板；review type 在同一类别下共享业务过程，可通过条件规则控制步骤是否执行（如年度评审才有 HR 审批）【官方】[24]。
- 持续沟通有 **Feedback**（随时反馈、向本人/他人征求反馈、评审内征求反馈）与 **Check-Ins**（比正式评审/反馈更轻量的经理—员工沟通）【官方】[25][32]。
- 人才盘点与校准：**Talent Review**（人才评审业务过程、潜力评估、Talent Matrix 报告）与 **Calibration**（performance calibration / talent calibration，nBox 矩阵校准）【官方】[23][26]。

---

## §3 对象模型对照（官方可证实部分）

| 维度 | Oracle Fusion Performance Management | Workday Talent Optimization |
|---|---|---|
| 目标 | Goal：绩效目标 / 发展目标；归属目标计划（goal plan）与评审周期；可来自目标库、组织目标、共享、分配；含测量值、任务、目标结果（target outcomes）、权重等 | Goal：个人目标 / 组织目标；存于员工 goal plan；字段含类别、描述、截止日、里程碑、状态、完成日期、组织对齐、Target/Actual/Min/Max、Weight；goal template；可级联（cascade）[22] |
| 评估模板 | Performance Template：文档类型、资格条件（eligibility profile）、角色、流程流、分区及顺序、附加评级内容、文档周期；模板支持标准/anytime/check-in 等场景 [1][2] | Employee Review Template：review type 决定业务过程和发起入口；可选 10 个交付 section（可加租户自定义 section），单模板 ≤14 个、每个 section 仅一次；可配置评分、权重、期间、资格规则、结转/合并 [24] |
| 评估实例 | Performance Document：员工 × 周期的实例，含流程流任务与状态；标准/anytime/check-in/all-in-one/interim [1][2] | Employee Review：员工 × 评审事件实例；按业务过程步骤流转；仅主职可生成 [24][27] |
| 分区 / 评分项 | 模板分区（section）：Profile Content（能力）、Performance Goals、Development Goals、Overall Summary、Questionnaire 等；分区内可加内容项并逐项评级/评论 | 交付 section：Accomplishments、Career、Development Items、Feedback、Responsibilities、Competencies、Questions、Goals、Overall、Supporting Documents；可复制为租户 section 的 5 类 [24] |
| 评分模型 | Rating Model（Performance / Language / Proficiency 等）挂到分区；计算规则 Average / Sum / Band / Fast Formula；可设小数位、舍入、映射指标与方法 [6][20] | Rating Scale 可在不同 section 使用不同量表，总体计算时归一化；Proficiency Rating Scale 用于能力；N/A 不计入 [28] |
| 问卷 | Questionnaire Template + Question；可作为绩效模板分区，按参与者角色关联不同问卷；支持问卷评分设置 [2][4] | Question 库 + Question Tags；Feedback Template 是预置问题集；评审 Questions section 使用题库 [24][25] |
| 反馈 / Check-in | Participant Feedback（360）、Anytime Feedback、Feedback Templates；Check-In Document（Document 类）与 Touchpoints 检查点模板 [1][4][18] | Feedback（Give / Get on Self / Get on Worker / 评审内 Get Feedback）；Check-Ins（轻量、无业务流程）[25][32] |
| 校准 | Talent Review 会议内 box chart 校准；26D 支持绩效文档 Send for Calibration（Precalibration / Locked for Calibration / Calibrated）[16][12] | Calibration Program：nBox 报表 + 校准项目 + 校准业务过程；Performance Review 或 Talent Review 内可挂校准 [23] |
| 人才盘点 | Talent Review：会议模板、会议、评审人群、facilitator / participant / 观察者；box chart 维度含绩效、潜力、整体能力、整体目标、损失影响、流失风险、人才分；可关联人才池与继任计划 [16] | Talent Review：潜力评估（Achievable Levels / Loss Impact / Potential / Retention）、Talent Matrix 报告、Start Talent Review for Worker/Organization；Update My Talent Profile 步骤 [26][34] |

---

## §4 目标管理

### 4.1 Oracle Goal Management

- **目标计划（goal plan）是目标归属容器**：目标按评审周期进入员工 goal plan；目标是「绩效目标（performance goal）」与「发展目标（development goal）」两类口径，可带测量值、任务、目标结果；目标计划分配人只能在目标计划未被任何进行中的绩效文档引用时删除【官方】[13][2]。
- **目标来源多样**：目标库（library goals）、组织目标、他人共享的目标；员工在 Goals Center 的 Explore 页签找目标库目标、组织目标与共享目标【官方】[15]。
- **分配与对齐**：经理可给团队成员分配目标（需存在对应评审周期的目标计划，否则报错）；也可分配给非直接下属，但仅当 primary goal plan 生效时；Align 绩效目标需权限 `HRG_ALIGN_PERFORMANCE_GOALS_PRIV` 且他人已共享目标【官方】[14][15]。
- **评审周期**：Goal Management 与 Talent Management 共享评审周期，目标按周期归档，进入绩效文档的内容项【官方】[13]。
- **目标反馈**：经理可对团队成员目标请求反馈、提供反馈；目标可与发展目标、能力关联使用【官方】[13]。

### 4.2 Workday Goals

- **个人目标与组织目标分域配置**：`Maintain Goal Setup` 控制个人目标字段（类别、描述、截止日、里程碑、状态、完成日期、组织对齐、Target/Actual/Min/Max、Weight）；组织目标可配置默认私密、是否允许跨多级组织对齐（否则只能对齐上一级）、是否启用百分比完成与自动计算【官方】[22]。
- **目标级联（Cascade）**：可将目标复制下发给多个员工/人才池/组织（含 supervisory org 与 custom org），可限制被级联目标的编辑；被级联目标可编辑为更贴合个人岗位的版本；个人目标通过 Organization Alignment 字段关联组织目标【官方】[22]。
- **量化与状态**：可设 Target / Actual / Minimum / Maximum，单位由 `Maintain Goal Units` 维护（金额、百分比、数量等）；里程碑带截止日与状态；完成状态可租户自定义但必须映射到 Workday 内建的 4 个状态，用于跨评审结转【官方】[22]。
- **权重与薪酬联动**：目标可设数字权重并带入员工评审；Goals section 可配 Net Attainment 与 Goal Payout Band（Dual Slope / Single Slope / Target Only），并可处理负向目标（如成本下降）【官方】[22]。
- **评审期间与目标锁定**：可配置「锁定进行中评审关联的目标」（评审内仍可改）、是否可删除已关联评审的目标、评审内目标排序；支持 Load Content from Previous Review / Load Relevant Goals 将上期目标带入【官方】[22]。
- **关联人才标签**：可把目标关联到 Competencies、Development Items、Feedback（Talent Tags）【官方】[22]。

---

## §5 评估周期与流程

### 5.1 Oracle 流程流（Performance Process Flow）

- 一个流程流**最多 9 个任务**，部分任务带子任务；可选任务名与顺序；同一模板对应一种评估类型（年度、半年、项目评估等）；任务顺序除特定例外（Set Goals、Participant Feedback、Worker Self-Evaluation、Manager Evaluation）外须依次完成，即使连续任务由同一角色执行【官方】[3]。
- 主要任务与角色（官方表格口径）【官方】[3]：
  - **Set Goals**：员工和/或经理把能力、绩效目标、发展目标等要评级的内容加入文档；可用「共享」让其他角色复核新内容；可与 Participant Feedback 并发。
  - **Worker Self-Evaluation**：子任务 1「跟踪员工自我评估」（经理）、子任务 2「员工自我评估」（员工）；经理可跟踪变更，但在员工完成前不能查看员工提交的评级与备注。
  - **Manager Evaluation of Worker**：经理评估员工并可追加要评级内容；可配置完成后禁止再编辑。
  - **Participant Feedback**：经理和/或员工选参与者做 360 反馈（评级/备注/问卷），发送请求、加问题、跟踪状态；可与自评/上级评并发。
  - **First Approval / Second Approval**：经理提交给审批人；可配置「完成上一任务时自动提交审批」。
  - **Share Performance Document**：子任务 1 经理共享文档（可继续编辑或发布后不再编辑），子任务 2 员工确认；模板设置决定员工可见的经理评级与备注；HR 专员可在校准期间禁止经理共享，被锁定文档显示横幅。
  - **Confirm Review Meeting Held**：子任务 1 经理举行复核会谈并确认，子任务 2 员工确认会谈已举行。
  - **Provide Final Feedback**：子任务 1 员工最终反馈（可启用数字签名）、子任务 2 经理最终反馈；员工/经理只能各自填自己的子任务。
- **并发评估**：可配置员工自评与经理评估并发（两个任务在流程流中必须连续，中间可夹 Participant Feedback；须指定谁先完成；双方在提交前可互相不可见对方评级，第一个评估角色提交后另一角色可查看）【官方】[3]。
- **文档完成状态**：由流程流任务/子任务状态推导（有子任务的任务全部子任务完成才算 Completed）；HR 专员与经理可在任务未全部完成时强制把文档设为 Completed（如员工离职或拒绝确认）；可 Reopen 已完成、Restore 已取消、Transfer 到新经理（支持批量流程与 HCM Data Loader）【官方】[8][9][10][11]。
- **评估对象**：标准绩效文档由 HR 专员为组织创建；anytime 文档由 HR 专员/经理/员工按需创建（项目评估、绩效改进计划等）；另有 Check-In 文档、All-in-One 评估、interim evaluation、文档周期；资格由 eligibility profile + eligibility batch process 预先计算【官方】[1][2][3]。

### 5.2 Workday 评审流程

- **发起**：按评审类别对应不同业务过程与启动任务：Start Development Plan for Employee/Organization、Start My Development Plan；Start Performance Review for Employee/Organization、Start My Performance Review；Start Performance Improvement Plan for Employee；Start Disciplinary Action for Employee【官方】[27]。
- **业务过程步骤**（官方 Concept: The Employee Review Process）【官方】[27]：
  - **Set Content**：经理与员工讨论并增删改 Accomplishments、Career preferences、Competencies、Development items、Goals、Responsibilities；问题由模板定义、评审中不能改。
  - **Get Additional Reviewers**：征求并接收针对能力的评价，可加在 Start Performance Review / Start Development Plan。
  - **Get Feedback**：向 1 个或多个员工征求反馈；Feedback section 展示请求与收到的反馈；员工不能在评审内向自己征求反馈。
  - **Complete Self-Evaluation / Manager Evaluation**：增内容、看反馈、填评论、把目标链接到组织目标、逐项评分、给出 overall rating。
  - **View Review Details and Submit**：评审生效日 = 评审结束日期；可按 Employee as Self 安全组配置 View All（任何阶段可见）或 View Completed Only（结束后可见）；模板可对员工隐藏部分 section（Accomplishments、Overall、Questions、Responsibilities、Supporting Documents），但涉及员工的业务过程步骤会覆盖模板隐藏设置。
- **中途换经理**：可按「Manager for Majority of Event」安全组配置审批步骤路由——评审期内换经理时，若期初与期末经理不同，路由到期中多数时间段的经理；否则路由到评审期开始的经理【官方】[27]。
- **数据结转**：模板可配置 Carryover（从上一次结束日期早于本次开始日期的已完成评审带内容）与 Consolidate（合并本次期间内的评审）；二者都要求模板有起止日期；模板日期不会自动启动/结束评审，必须由启动任务发起、业务过程完成才结束【官方】[24]。
- **资格规则**：`Create Employee Review Rule` 用条件规则按岗位、地点、司龄等判定员工是否适用模板；模板的 Applied To 留空表示所有员工适用【官方】[24]。

---

## §6 表单、评分与计算

### 6.1 Oracle 绩效模板分区与处理角色

- 模板分区类型至少包括：**Profile Content（能力）**、**Performance Goals**、**Development Goals**、**Overall Summary**、**Questionnaire**；分区内可添加内容项，逐项评级/评论，也可有分区级人工评级与分区意见【官方】[2][5]。
- **角色处理规则**（模板分区级）【官方】[5]：
  - 必须把需要访问分区的角色都加入该分区（哪怕只是查看）。
  - 评分与备注对项/分区均可设为：可选且有警告、可选且无警告、必需、不允许；可按角色分别设置。
  - 可配置是否向员工共享经理或参与者在 Profile Content / Goals / Overall Summary 提供的评级与意见；可按参与者角色分别配置；员工与参与者的评级/备注始终对可访问文档的经理可见；参与者看不到经理/员工的评级与备注。
  - Profile Content 分区可配置是否用经理评分与新增内容更新员工概要，并可用实例限定词标记来源；Overall Summary 可配置是否更新并展示经理提供的总体绩效评级到人才概要。
- **评分量表与计算规则**：分区挂 Rating Model（如 Performance / Language / Proficiency Rating Model）；计算规则四选一：**Average、Sum、Band、Fast Formula**；Average/Sum/Band 下可给分区与项设权重；可配置小数位、舍入规则、映射指标与映射方法；Overall Summary 分区的计算规则决定最终计算总体评级【官方】[6][20][2]。
- **人工 vs 计算差异**：经理可对人工评级与计算评级的差异给出理由；可设评价意见的最小/最大字符数；可启用 Writing Assistant（AI 写作辅助）【官方】[2]。
- **问卷**：问卷模板与问题可复用、可翻译；问卷可作为绩效模板分区，按参与者角色绑定不同问卷；支持问卷评分设置【官方】[2][4]。

### 6.2 Workday 评审模板、评分与权重

- **模板分区**：交付 10 个 section，可创建租户自定义的 Accomplishments、Competencies、Responsibilities、Goals、Questions 分区；单模板 ≤14 个 section，无必填 section，每个交付/租户 section 在同一模板中只能用一次【官方】[24]。
- **评分范围**：可对 Accomplishments、Competencies、Goals、Questions、Responsibilities 的单个 item 或整个 section 评分；也可对整份评审给 overall rating；不同 section 可用不同 rating scale，计算总体时做归一化；N/A 的项不计入计算【官方】[28]。
- **权重**：可给 item 与 section 设权重；权重可要求「必须合计 100」或「无限制」；Goals 带入评审时可覆盖原目标权重，若模板要求目标权重合计 100 则需调整到 100；加权 section 改为 Not Applicable 时需把其他加权项调回合计 100【官方】[28]。
- **Overall rating 三种方式**：Manual Entry（员工/经理填值，最多 2 位小数，须落在量表范围内）、Calculated（系统计算）、Calculated with Overrides（系统计算但允许员工/经理覆盖）【官方】[29]。
- **总体计算两种口径**：Section Rating Precision（用 section 计算出的精确值而非映射值参与总体计算）与 Section Rating Using Item Averaging（忽略 section 聚合、直接按 item 加权/不加权平均，并把不同量表归一化到 Overall 量表）【官方】[24][30]。
- **隐藏与引导**：Guided Experience 可配置员工/经理各自帮助文本，并在 Accomplishments、Competencies、Goals、Questions 隐藏 section 评分与权重；模板级/分区级/字段级帮助文本可配置【官方】[24]。

---

## §7 能力、技能与人才档案

- **Oracle Profiles / Enhanced Talent Profiles**：人才档案有 person profile 与 model profile（岗位/模型档案）；rating model 用于给档案上的技能/素质打熟练度等级，也可给 model profile 设目标熟练度用于比对；绩效模板的 Profile Content 分区可带入 person profile 能力（或 model profile 能力），完成后可把经理评分与新增内容回写员工档案，并用实例限定词标识来源是绩效文档【官方】[2][5][21]。
- **Oracle 目标与能力分离**：目标由 Goal Management 维护，能力/素质由 Profiles 维护；绩效文档只是引用并评级；Talent Review 与 Profiles、Goals、Performance 三者集成【官方】[16]。
- **Workday Skills Cloud**：技能由机器学习维护的远端技能集合提供，用于构建任职资格要求与人才数据；Worker Profile 技能、Job Profile 技能与其他技能可用 1–5 proficiency scale 评估；Worker 可在 Talent Review 中更新技能与经历【官方】[35][26]。
- **Workday 评审内的能力**：Competencies section 支持评分与权重；反馈模板可开启 Skills in Feedback（技能背书或技能评分），一次最多请求 5 项技能、背书最多 100 项，结果展示在 Worker Profile 技能区、Feedback for Skills 报告与评审 Feedback section；Development Item 可链接到 competency、job profile 或 work experience【官方】[25][24][26]。
- **对本平台的直接含义**：`skills` + `person_skill`（1–5 级）+ `skill_requirement` 已具备「胜任力目录 + 人员等级 + 岗位要求」骨架；B3 只需在评审中对 `skill_id` 打分并可选回写 `person_skill.level`（需明确是否允许绩效覆盖技能持有等级——建议一期只存评审评分，不回写 `person_skill`，避免审计口径混淆）。

---

## §8 持续反馈与 Check-in

### 8.1 Oracle

- **Check-In 文档**：员工可在 Me > Career and Performance > Performance 的 Check-Ins 区新增，或通过 Quick Actions 创建；员工可为直属经理或矩阵经理创建（需相应权限）；创建时通常选评审周期、模板、检查点日期与名称；Touchpoints 检查点不需要评审周期与模板【官方】[1][18][19]。
- **模板类型**：Check-In Template 类型分为 Performance 与 Touchpoints；Touchpoints 需启用 profile option `ORA_HRE_ENABLE_TOUCHPOINTS`，若要在模板中配置问卷、技能、能力，需用 Redwood 版 Check-in Templates 任务并启用 `ORA_HRA_SETUP_REDWOOD_ENABLED`；模板可选「Use in team sync」；模板可建一次性或周期性检查点；新模板激活会停用旧模板，旧模板历史检查点仍可见并保留旧问卷【官方】[18][19]。
- **参与者反馈（360）**：`Manage Participant Feedback` 允许直线经理与员工以外的角色（同事、导师、客户、矩阵经理等）对文档内容项评级/评论或回答问卷；参与者角色由 HR 定义，可按角色配不同问卷；参与者不能增删文档内容，也不能看到员工、经理或其他参与者的评级/评论/问卷；反馈持续到经理锁定反馈过程或完成 Manager Evaluation 并提交文档为止【官方】[4]。
- **Anytime Feedback / Feedback Templates**：据 Using Performance Management 目录含 Anytime Feedback、Feedback Templates、Customize Feedback Pages 章节；本次检索未找到 Oracle 原生「匿名反馈」的官方说明【未验证】。

### 8.2 Workday

- **四种反馈方式**：Give Feedback（随时给任意员工）、Get Feedback on Self（向他人征求对自己的反馈）、Get Feedback on Worker（向他人征求对某员工的反馈，常由经理发起）、评审内 Get Feedback（Performance Review 业务过程步骤）【官方】[25]。
- **可见性模型**：反馈可为匿名、机密（仅具备机密反馈安全权限的人可见）、私密（经理不可见，用于鼓励坦诚）或共享给指定人；可在 `Maintain Feedback Setup` 禁用匿名/机密/私密/拒绝反馈，或把 Get Feedback 默认设为机密；修改设置只影响后续事件，不改历史反馈【官方】[25][31]。
- **其他机制**：Feedback Badges 可无限配置（使用中不可删除）；Feedback Template 预置问题集，可锁定模板禁止请求人改问题；问题库与 Question Tags；反馈可带到期日并允许提供者 Decline（附原因）；可配置问卷让接收者反馈「反馈是否有价值」；Anytime Feedback 提交后 1 小时内可编辑；一次给多接收人反馈会为每个接收人生成独立事件；可关联能力做 Talent Tags【官方】[25]。
- **Check-Ins**：定位为比正式评审/反馈更轻量、无需配置业务过程的经理—员工沟通；一次 check-in 仅 2 个参与者（创建者与接收者）；同一员工对同一参与者同一天只能创建 1 个 check-in；日期可过去或未来且可改；`My Notes` 为参与者私有、不进入报告；有 View Check-Ins / Check-Ins / Check-In Topics 报告，可将 check-ins 分析 worklet 嵌入 Performance Review 业务过程【官方】[32][33]。

---

## §9 校准、九宫格与人才盘点

### 9.1 Oracle：Talent Review 会议 + 绩效文档校准

- **人才盘点以会议为中心**：`Talent Review` 工作区创建/编辑/举行会议；参与角色为 facilitator（HR 专员或业务负责人）、participants（各级经理）、review population；会议模板由 HR 在 Setup and Maintenance 配置（评审人群规模、box-chart 矩阵选项、可见数据、参与者可执行动作、是否含人才池/继任计划）【官方】[16]。
- **会前准备**：reviewer 为直接/间接下属提交评审内容，维度含 Performance、Potential、Overall Competencies、Overall Goals、Impact of Loss、Risk of Loss、Talent Score；可授权下级经理提交其下属数据；可发催办与提交通知【官方】[16]。
- **会议中**：facilitator 在 dashboard 上校准评级，可切换 graph/table 视图；未提前评估的评审对象进入 Holding Area；可查看个人档案与薪酬、对比历史会议、对比员工与岗位、打开组织架构、加入人才池/继任计划、分配绩效/发展目标、分配任务、写会议/员工笔记、保存或提交冻结数据；提交后档案变化写回员工档案，并以 talent review ratings 标识区分绩效评估评级【官方】[16]。
- **与绩效文档打通（26D）**：绩效文档可在经理评估进行中使用 `Send for Calibration` 把选定评级送去 Talent Review 校准；校准期间经理评级与评论只读，文档状态显示 Precalibration / Locked for Calibration / Calibrated【官方】[12]。
- **会议笔记权限**：Redwood 会议操作中新建笔记可指定可见范围（who can see the note）【官方】[16]。

### 9.2 Workday：Calibration Program + Talent Review

- **两种校准**：performance calibration 只校准绩效评级（一个 rating）；talent calibration 同时校准绩效与潜力（两个 rating）；校准可作为 Performance Review 或 Talent Review 业务过程的一环【官方】[23]。
- **nBox 配置**：nBox report 可完全自定义（选择校准评级字段、员工展示、详情字段、搜索维度、钻取字段）；可用 6 个校准字段（Row/Column Section Rating、Default Performance Axis、Overall Performance Rating、Potential、Talent-Based Performance Rating）；9-box 必须为横纵轴各定义 3 个值，并映射到源评分；`Set Up nBox Report` 负责映射与盒标签/帮助文本【官方】[23]。
- **Calibration Program**：绑定 nBox 报表、cell limit（单格最多展示人数）、目标人群（规则或启动时选）、校准值映射、目标盒百分比、默认校准值；可选 `Allow update of Assess Potential during Calibration`（展示并允许填写 Retention、Achievable Levels、Loss Impact、Promotion Readiness 与评估备注，备注会带入下一次 Assess Potential）；可限制组织层级展示范围【官方】[23]。
- **校准流程**：经理收到 `Calibrate Team` 任务，拖拽员工到正确格子；提交后逐级 roll-up 到上级经理复核修改；最高层经理提交给 controller，controller 提交后校准结束；可勾选 Autocomplete First Participant 跳过一线经理直接从其上级开始；多级经理可看到直接与间接下属，但间接下属在经理未放置前灰色不可拖动；`Calibration Status` 支持 Complete on Behalf Of（拉取下属机构待办）、Send Back（退回一级）、Submit（所有下属提交后出现）；可 Hide Workers（被隐藏员工不计入格子合计，提交前必须 Unhide）【官方】[23]。
- **Talent Review / 潜力评估**：`Assess My Team's Potential` 评估 Achievable Levels、Loss Impact、Potential、Retention；Talent Matrix 报告用当前评审评级数据，交付的矩阵报告为静态（不可拖拽），另有可拖拽的校准 nBox；可手动填写 Talent Matrix Placement 替代 Potential 字段；`Start Talent Review for Worker / Organization` 发起，向对象分发 Update My Talent Profile 步骤【官方】[26][34]。

---

## §10 权限、隐私与可见性

| 关注点 | Oracle | Workday |
|---|---|---|
| 角色划分 | 员工、直线经理、矩阵经理、参与者（participant）、HR 专员、审批人、facilitator；模板分区可逐角色配置处理规则 [4][5][16] | 员工（Employee as Self）、经理、额外评审人、HR Partner、管理员、校准 controller、反馈提供者等；用安全组 + domain/BP 安全策略控制 [24][27][25] |
| 员工可见性 | 经理评分与备注是否共享给员工由模板与流程流控制；未共享前员工看不到经理评级；HR 可在校准期间禁止共享 [3][5] | Employee as Self 可配 View All（全阶段可见）或 View Completed Only（结束日期后可见）；模板可隐藏部分 section [27] |
| 参与者可见性 | 参与者不能看员工/经理/其他参与者评分与问卷；参与者不能增删内容；可配置员工是否看到参与者姓名与角色、是否看到参与者反馈 [4][5] | 评审内反馈按反馈可见性（匿名/机密/私密/共享）控制；机密反馈只有具备权限的安全组可见 [25][31] |
| 经理 / 矩阵经理 | 直线经理与矩阵经理可看员工与参与者问卷及参与者姓名（按模板配置）；矩阵经理通过 Manager Type 配置访问 [4][5] | 中途换经理按 Manager for Majority of Event 路由；经理可看下属的 check-ins 与 topics，但看不到私有 My Notes [27][32] |
| 校准可见性 | Talent Review 会议参与者与观察者区分；会议笔记可指定可见范围 [16] | 校准可 Hide Workers 防止下属看到自己/同伴位置；间接下属未放置前灰色不可操作；可限制组织层级视图 [23] |
| 数据范围 | HR 专员按角色/权限与数据角色访问绩效文档；可结合平台 `employee_data_scope` 映射 | domain security policies 可按组织、角色、评审类型细分；可先对经理开放反馈、后对员工开放 [25] |

---

## §11 与薪酬、继任、学习等下游的集成

- **Oracle**
  - **薪酬校准联动**：Implementing Performance Management 含「How You Prevent Changes to Section Ratings During Compensation Calibration」专题，说明绩效分区评分可在薪酬校准时锁定，防止薪酬会议中改动绩效结果【官方】[2]。
  - **人才盘点/继任**：Talent Review 会议可直接把评审对象加入 talent pool 或 succession plan，并可当场分配绩效/发展目标与任务【官方】[16]。
  - **档案回写**：绩效文档可把能力熟练度与总体评级回写 talent profile（可配实例限定词）【官方】[5][21]。
- **Workday**
  - **Pay for Performance**：员工总体绩效评级可用于 bonus、merit、stock 计算，但前提是存在一份已完成且日期落在薪酬事件处理期间内的 performance review；Compensation Matrix 可按绩效评级给目标；绩效评审类型也可驱动 pay for performance【官方】[24]。
  - **人才 / 职业发展**：Talent Review、Talent Matrix、潜在评估、Development Items、Talent Marketplace / Career Hub 等消费评审与技能数据；本次不展开 Talent Marketplace（不属 B3 范围）【官方】[26]。
- **学习（Learning）**：本次检索仅见 Workday Career Hub 与 Learning 内容同步的描述，未见 Oracle Learning 与绩效评分直连的官方细节【未验证】；B3 一期不设计学习联动。
- **薪酬/继任对 B3 的接口要求**：下游只读「已完成评审的绩效结果」（员工、周期、总体评级/校准后评级、完成日期、是否有效），不读评审过程数据；B3 需保证结果在周期关闭后不可变（或变更留痕）。

---

## §12 明确边界与限制（官方可证实）

**Oracle Fusion**
- 流程流最多 9 个任务；部分任务有子任务；非例外任务须顺序完成，同一角色连续执行也要逐个完成【3】。
- 参与者看不到经理/员工/其他参与者的评级与评论，也不能增删文档内容；参与者反馈持续到经理锁定或提交经理评估【4】。
- 分区的角色必须先加入分区才能访问（包括只读）；评分/备注可设必需、可选带警告、可选无警告、不允许；员工与参与者的评级/备注始终对可访问文档的经理可见【5】。
- 员工在经理共享文档前看不到经理评级；分享后不可再编辑的"发放"与可继续编辑的"共享"是两种动作；HR 可禁止校准期间共享【3】。
- 文档状态由任务/子任务推导；HR/经理可强制提前完成；已完成可重开、已取消可恢复、可转移给新经理【8】【9】【10】【11】。
- 目标计划存在进行中绩效文档时不能删除目标计划分配人；给团队分配目标要求对应评审周期有目标计划；对齐绩效目标需要权限与他人共享的目标【13】【14】【15】。
- Touchpoints 需启用 profile option；模板类型分 Performance / Touchpoints；新模板激活后旧模板停用但历史检查点仍保留旧问卷【18】【19】。
- 人才盘点会议中未提前评估的评审对象进入 Holding Area；会议提交后档案变化写回，并标识为 talent review ratings 以区别于绩效评估评级【16】。

**Workday**
- 评审只针对员工主职（primary job）生成【24】。
- 单模板最多 14 个 section；交付 section 与租户 section 在同一模板中各自只能用一次；无必填 section；问题由模板定义，评审中不能改；Career、Development Items、Feedback 不可设权重【24】【27】。
- 加权 section 的权重合计必须等于 100（若选择受限模式）或不限制；N/A 项排除计算；加权 section 改为 Not Applicable 需把其他项权重调回 100【28】。
- 总体评级 Manual Entry 最多 2 位小数且须在量表范围内；不同 section 量表在总体计算时归一化【28】【29】【30】。
- 评审不会在模板起止日期自动开始/结束，必须由启动任务发起且业务过程完成才结束；Carryover / Consolidate 依赖模板日期【24】。
- Check-In 固定 2 个参与者；同一员工对同一参与者同一天只能建 1 个 check-in；My Notes 私有、不进报告【32】【33】。
- Anytime Feedback 提交后 1 小时内可编辑；修改匿名/机密/私密设置只影响后续事件【25】【31】。
- 校准中：间接下属在经理未放置前不能拖动；Hide Workers 的员工不计入格子合计且提交前必须恢复；校准由 controller 提交结束；9-box 需每轴定义 3 个映射值【23】。
- Talent Matrix 交付报告是静态的，不能拖拽盒子；校准 nBox 才可拖拽；手动 Talent Matrix Placement 会替代 Potential 字段【26】【34】。

---

## §13 对自研 B3 的落点建议

### 13.1 平台对象映射（复用优先）

| 能力 | 落点 | 说明 |
|---|---|---|
| 目标 | 新建 `goal`（统一目标域，`owner_type = ORG / POSITION / EMPLOYEE`） | 企业/组织目标、部门目标、岗位/个人目标共用一张目标树：`owner_type` + `owner_id`（orgs / positions / employees），`parent_goal_id` 表达对齐链；与评估周期解耦，用 `period_start / period_end`；字段含类型（战略/运营/绩效/发展）、量化指标、Target/Actual、方向、进度、权重、状态、可见性、来源、级联来源 `source_goal_id`、锁定；目标库二期，一期不做 `goal_library_item` |
| 评估周期 | 新建 `performance_cycle` | 编码、名称、类型（年度/半年/季度/试用期/项目）、起止日期、模板、适用组织、状态；一个周期绑定一个评估模板（多模板映射后置） |
| 评估模板 | 新建 `performance_template` + `performance_template_section` | 模板：类型、量表、计算方式、自评/360/审批/员工确认开关、状态；分区：`section_type`（GOAL / COMPETENCY / SUMMARY）、权重、必填、可见性、排序；一期固定 section 类型，不做 UI 设计器 |
| 评分量表 | 新建平台共享 `rating_scale` + `rating_scale_level`（非 HCM 私有命名） | 级别数值 `score`、标签、描述、排序、`band_code`（LOW/MID/HIGH，校准看板分组）；默认 1–5 量表可种子化；供应商绩效后续可复用同一原语；不复用 `person_skill.level` 作为唯一量表 |
| 员工评审 | 新建 `performance_review` | 员工 + 周期 + 模板 + 经理快照（employee_id/assignment_id）+ 状态 + 总体计算分 + 校准后评级 + 完成时间；创建时对经理/岗位/组织做快照，支持 HR 转移 |
| 评审参与者 | 新建 `performance_review_participant` | 评审 × 参与者员工 × 角色（同事/导师/客户/矩阵经理），状态（请求/进行/完成/拒绝）；复用 `tasks` 发待办 |
| 评分项与评分记录 | 新建 `performance_review_item` + `performance_review_rating` | item：分区 × 引用（goal_id / skill_id / question）+ 权重；rating：rater_role（SELF / MANAGER / PARTICIPANT）+ rater + 分数 + 评论；便于区分自评/上级评/360 评分而非覆盖同一字段 |
| 反馈 / Check-in | 新建 `performance_feedback`；Check-in 一期不做独立表，放到二期 | 反馈含主体员工、提供者（一期不匿名，provider 必填）、是否关联评审、类型（ANYTIME / REQUESTED / REVIEW）、可见性（PUBLIC / MANAGER_ONLY / CONFIDENTIAL）、正文、到期日；一期先做经理/员工/请求反馈，匿名、Check-in 与问卷库后置 |
| 校准 | 新建 `calibration_session` + `calibration_placement` | 场次：周期、名称、范围组织、状态、`axis_mode`（一期 `PERFORMANCE`：按绩效评级 `band_code` 分 LOW/MID/HIGH 三档看板；`PERFORMANCE_POTENTIAL` 九宫格预留、二期启用）；placement：原评级、校准后评级、原因、操作人、时间；提交时回写 `performance_review.calibrated_level_id` 并保留原评级 |
| 结果消费 | 复用 `performance_review` 已完成只读查询（或后续加只读视图） | 下游按 employee + cycle 读 overall/calibrated rating 与 completed_at；不读过程评分与反馈；周期关闭后不可改或改则留痕 |
| 流程 / 审批 / 通知 / 附件 | 复用 `task`、`journey_task`（可选）、`notification_*`、`attachment_link` | 评审步骤（自评、上级评、参与者反馈、审批、确认）生成 `task`（type=review/approval），由任务状态驱动 review 状态；PIP/IDP 任务清单可复用 journey 模板；证明附件走 `attachment_link` |
| 权限范围 | 复用 `employee_data_scope` + 组织成员投影 + 角色权限码 | 员工=本人；经理=直接/间接下属；HR=组织范围；参与者=仅被邀请的评审；机密反馈/校准需单独权限码；接口按角色与 section 可见性裁剪字段 |
| 职业能力 | 复用 `skill` + `person_skill` + `skill_requirement` | 评审里的能力项引用 `skills.id`，评分存 `performance_review_rating`；是否回写 `person_skill.level` 建议一期不做，避免绩效评级与技能持有等级口径混淆 |

### 13.2 建议一期最小闭环（M1）

1. **周期与模板**：HR 建周期（年度/半年/试用期）与模板（固定 3 个 section：GOAL 目标 / COMPETENCY 能力 / SUMMARY 总体评语，配权重与量表），按组织/任职批量生成 `performance_review` 与任务。
2. **目标**：企业/组织/部门目标与员工目标统一在 `goal` 维护（含对齐父目标、Target/Actual、权重、截止日、进度、可见性）；HR/组织负责人可发布组织目标并向下级联，经理可给下属分配或级联复制；组织目标可独立运行，不必进入评估，评估时由 GOAL 分区按周期拉取员工目标快照。
3. **评估流程**：员工自评 → 经理评估 →（可选）360 参与者反馈 → 经理提交审批（按模板开关）→ 共享给员工确认 → 完成锁定；状态由 `task` 驱动，支持 HR 重开/取消/转移经理。
4. **评分**：item 与 section 评分、评论；总体分支持加权平均 / 手动覆盖（覆盖须填原因）；只有经理评级计入 overall，自评与 360 评级仅作参考；保留人工值与计算值差异记录。
5. **校准**：校准场次按绩效评级 3 档看板展示（一期 `axis_mode=PERFORMANCE`，按 `band_code` 分组；潜力轴/九宫格二期），支持改档、填写原因、提交冻结；HR/业务负责人可见，员工不可见；校准后评级写回评审并保留原值。
6. **可见性与自助**：员工仅见本人（未共享前看不到经理评分）；经理仅见下属；HR 按数据范围；参与者在自己的任务里评分且看不到其他人；员工自助门户增加「我的目标 / 我的绩效 / 我的反馈」。
7. **结果口径**：完成评审的结果可供下游只读查询（员工、周期、有效评级/校准后评级、完成日期）；为后续薪酬/继任/人才盘点预留。

### 13.3 明确不做（一期）与原因

- **自定义模板设计器 / 任意 section 组合 / 自定义问题库**：两家产品能力很强，但一期业务闭环只需要固定模板 + 可配 section 行数据；先跑通评估与校准，避免设计器拖慢上线。
- **Fast Formula / Band / Sum / 任意脚本计算**：Oracle 的 Fast Formula、Band 属高阶配置，一期加权平均/手动覆盖已足够；计算规则列留枚举扩展位。
- **匿名反馈、机密反馈复杂安全域、问卷评分**：先支持「请求反馈 + 公共/仅经理/机密」简单可见性，匿名与复杂安全策略放二期。
- **Touchpoints / 定期检查点、团队同步**：一期先做评审内反馈与简单 check-in（如需要），不建复杂模板调度。
- **Talent Review 会议 / 人才池 / 继任计划 / Talent Marketplace**：属人才盘点与继任域，B3 只交付校准；potential 轴字段预留，不做盘点会议与人才池。
- **薪酬矩阵 / 调薪联动**：Compensation 模块尚未建；B3 只冻结只读绩效结果，不反推薪酬。
- **AI 写作助手 / 技能云 / 自动目标推进**：非一期闭环必需；待目标与评审数据积累后再评估。

### 13.4 需拍板的设计决策（建议默认值）

| # | 决策点 | 选项 | 建议 |
|---|---|---|---|
| D1 | 是否单建 `goal_plan` | A 单建；B 以 owner + period 归属 | **B**：一期以 owner + `period_start/period_end` 归属，不绑评估周期；出现跨周期滚动/多计划再拆 |
| D2 | 评估表单可配置程度 | A 固定 3 section；B 模板 + section 配置表（无设计器 UI） | **B**：表结构支持多模板多分区，UI 只提供固定类型配置 |
| D3 | 总体评分算法 | A 仅加权平均；B 加权平均 + 手动覆盖；C 加 Band/Sum/Fast Formula | **B**：保留计算方式枚举，覆盖需原因；C 后置 |
| D4 | 胜任力是否新实体 | A 新建 competency；B 复用 `skills` + `person_skill` | **B**：用 `skills` 作目录，评审引用 `skill_id`，不新建重复主数据 |
| D5 | 校准是否含潜力轴 | A 只绩效档位；B 固定九宫格（绩效 × 潜力） | **A 一期只做绩效档位看板**，`axis_mode` 预留 `PERFORMANCE_POTENTIAL`；潜力评估放后续人才盘点 |
| D6 | 评审中调岗的经理归属 | A 创建时快照 + HR 手工转移；B 按期间多数时间自动判定 | **A**：实现简单可审计；B 待组织历史足够稳定后再做 |
| D7 | 绩效结果是否回写员工技能等级 | A 回写 `person_skill.level`；B 不回写，仅存评审评分 | **B**：避免技能持有与绩效评级口径混淆 |
| D8 | 反馈/Check-in 是否一期上线 | A 只做评审内 360；B 加 anytime 反馈；C 加 check-in | **B**：360 + 简单 anytime 反馈；check-in 可二期 |
| D9 | 校准结果写回方式 | A 覆盖原评级；B 另存 calibrated_rating 保留原值 | **B**：前后值 + 原因 + 操作人留痕 |
| D10 | 目标对齐粒度 | A 只允许对齐上级目标；B 可对齐任意共享/组织/岗位目标 | **B**：一期以 `parent_goal_id` 表达目标树，不做自动滚动联动 |

### 13.5 建议验收口径

- HR 可创建周期与模板，并批量生成员工评审；员工可维护本人目标并提交自评；经理可评分、提交审批；审批通过后共享给员工确认；完成后评审锁定，员工/经理/HR 各自看到正确内容。
- HR 可在组织树节点发布企业/部门目标并向下级联；员工/经理可维护个人目标并对齐组织目标；组织目标可独立运行，也可被评估按周期引用。
- 360 参与者只看到分配给自己的评审项且看不到员工/经理/其他参与者评分；机密反馈仅授权角色可见。
- 目标支持对齐、进度、权重；总体分按加权平均计算，手动覆盖须填原因并保留差异。
- 校准场次按绩效评级 3 档展示、调整并留痕，校准后评级与原始评级分列保存。
- 权限满足：员工仅本人、经理仅下属（含组织范围规则）、HR 按数据范围；评审中途转移经理有操作记录。

### 13.6 与供应商绩效的模型关系

- **同源不同域**：员工绩效与 [供应商绩效评估](spec-supplier-lifecycle-object-model-2026-12-03.md)（`supplier_performance_evaluation` / `supplier_performance_score`）共享「周期 → 指标/目标 → 权重 → 评分 → 汇总/等级 → 冻结 → 只读消费」骨架，但主体语义、数据来源、权限与下游动作不同。
- **共享原语**：`rating_scale` / `rating_scale_level`（含 `band_code`）、加权汇总计算与舍入、审批/任务状态机、附件/通知/审计快照、`finalized/已完成不可改` 规则。供应商侧后续可复用同一评分量表与权重校验逻辑。
- **各自领域对象**：HCM 保留 `goal` / `performance_review` / `calibration_*` / `performance_feedback`；供应商保留其 `supplier_performance_evaluation` + `supplier_performance_score` + 整改计划，不合并为 `subject_type` 多态单表。
- **口径差异**：员工绩效以多角色评价（自评/上级/360）、校准、发展为核心；供应商绩效以交易事实 KPI、模型版本、资格/寻源/合同动作为主，不参与员工的 9-box / 潜力评估。

---

## §14 一期 / 二期边界

| 能力 | 一期（B3 M1） | 二期（B3+ / 后续） |
|---|---|---|
| 目标 | 组织/部门/岗位/员工统一目标 CRUD、对齐树、进度、权重、级联复制、按周期带入评审 | 目标库运营、组织目标自动汇总、目标模板、里程碑提醒、自动进度计算、多上级对齐（`goal_alignment`） |
| 评估模板 | 固定 section 类型（GOAL/COMPETENCY/SUMMARY）+ 权重、量表配置 | 任意模板设计器、租户自定义 section、问题库与问卷评分、多角色差异化问卷 |
| 评估流程 | 标准评估流程（自评/上级评/360/审批/确认/完成），按任务驱动；批量生成；重开/转移 | 并发评估配置、任意审批链、All-in-One、interim evaluation、任意业绩文档类型 |
| 评分 | 评分量表 + 加权平均/手动覆盖（附原因） | Band / Sum / Fast Formula / 多量表归一化复杂规则、解释性理由强制、字符数与写作辅助 |
| 校准 | 绩效评级 3 档看板校准、调整留痕、冻结提交（`axis_mode=PERFORMANCE`） | 九宫格（绩效 × 潜力）、可配置 nBox、目标盒占比、逐级 roll-up 与 controller 流程、隐藏工位、潜力评估 |
| 反馈 / Check-in | 评审内 360 + 简单 anytime 反馈（公共/仅经理/机密） | 匿名/私密反馈、反馈模板与问题库、技能背书、Touchpoints 检查点与周期调度、check-in 分析 |
| 人才盘点 | 不做（`axis_mode` 预留 `PERFORMANCE_POTENTIAL`） | Talent Review 会议、人才池、继任计划、Talent Matrix 报告 |
| 下游集成 | 已完成评审结果只读查询 | 与薪酬矩阵/调薪联动、继任/学习/人才盘点消费、绩效结果历史快照 |
| 权限 | 员工/经理/HR/参与者四类 + section 可见性 + 机密权限码 | 细粒度 domain security、按组织层级视图限制、校准隐藏工位、跨角色字段脱敏 |

---

## §15 来源清单

> 均为官方文档（【官方】），访问日期 2026-12-15；PDF 链接为 Oracle 官方文档库（版本 24C/25A/25B/26D 视检索时可见版本），Workday 链接为 Workday 官方文档站（Admin Guide / Workday Education 课程手册，页面标注 Last Updated 2026-07-10 / 2026-10-16）。

### Oracle Fusion Cloud Talent Management / HCM

1. [Oracle Fusion Cloud Talent Management Using Performance Management（PDF，G34439-01，© 2025）](https://docs.oracle.com/en/cloud/saas/talent-management/faupm/using-performance-management.pdf)
2. [Oracle Fusion Cloud Talent Management Implementing Performance Management 25B（PDF，G26503-01）](https://docs.oracle.com/en/cloud/saas/talent-management/25b/faipm/implementing-performance-management.pdf)
3. [用于绩效流程流设置的选项（Using Performance Management 24C，中文版）](http://docs.oracle.com/zh-cn/cloud/saas/talent-management/24c/faupm/options-for-performance-process-flow-setup.html)
4. [Participant Feedback（Implementing Performance Management）](https://docs.oracle.com/en/cloud/saas/talent-management/faipm/participant-feedback.html)
5. [关于定义绩效模板部分的处理角色的准则（Using Performance Management 24C，中文版）](http://docs.oracle.com/zh-cn/cloud/saas/talent-management/24c/faupm/guidelines-for-defining-processing-roles-for-performance.html)
6. [Guidelines for Setting Up Calculated Ratings in Performance Templates and Sections（Implementing Performance Management）](https://docs.oracle.com/en/cloud/saas/talent-management/faipm/guidelines-for-setting-up-calculated-ratings-in-performance.html)
7. [How Performance Ratings Using the Average Method Are Calculated（Using Performance Management 25A）](https://docs.oracle.com/en/cloud/saas/talent-management/25a/faupm/how-performance-ratings-using-the-average-method-are-calculated.html)
8. [How Performance Document Completion Status Is Determined（Using Performance Management 24A）](http://docs.oracle.com/en/cloud/saas/talent-management/24a/faupm/how-performance-document-completion-status-is-determined.html)
9. [Complete Performance Documents（Using Performance Management）](http://docs.oracle.com/en/cloud/saas/talent-management/faupm/complete-performance-documents.html)
10. [Restore Performance Documents（Using Performance Management）](https://docs.oracle.com/en/cloud/saas/talent-management/faupm/restore-performance-documents.html)
11. [Mass Process Performance Document Reopen, Restore, and Transfer Actions（HCM 26D Readiness）](http://docs.oracle.com/en/cloud/saas/readiness/hcm/26d/tama-26d/26D-talent-mgmt-wn-f50982.htm)
12. [Calibrate Performance Document Ratings in Talent Review（HCM 26D Readiness）](http://docs.oracle.com/en/cloud/saas/readiness/hcm/26d/tama-26d/26D-talent-mgmt-wn-f51019.htm)
13. [Oracle Fusion Cloud Talent Management Using Goal Management（PDF，G34437-01，© 2025）](https://docs.oracle.com/en/cloud/saas/talent-management/faugm/using-goal-management.pdf)
14. [How You Assign Performance Goals（Using Goal Management）](http://docs.oracle.com/en/cloud/saas/talent-management/faugm/how-you-assign-performance-goals.html)
15. [Goals Center Questions and Answers（PDF）](https://docs.oracle.com/en/cloud/saas/talent-management/fagcq/goals-center-questions-and-answers.pdf)
16. [Oracle Fusion Cloud Talent Management Using Talent Review and Succession Management 24C（PDF，F97548-01）](https://docs.oracle.com/en/cloud/saas/talent-management/24c/fautr/using-talent-review-and-succession-management.pdf)
17. [Oracle Fusion Cloud Talent Management Implementing Talent Review and Succession Management 24A（PDF）](http://docs.oracle.com/en/cloud/saas/talent-management/24a/fatrs/implementing-talent-review-and-succession-management.pdf)
18. [How do I set up Touchpoints?（Oracle Talent Management 实施手册 PDF）](https://docs.oracle.com/cd/G44591_01/trans/G37993-01/how-do-i-set-up-touchpoints.pdf)
19. [How do I configure a Touchpoints check-in template?](http://docs.oracle.com/en/cloud/saas/talent-management/fatau/configure-a-touchpoints-check-in-template.html)
20. [How do I create performance template sections in the Redwood experience?（PDF）](https://docs.oracle.com/cd/G44591_01/trans/G36668-01/how-do-i-create-performance-template-sections-in-the-redwood-experience.pdf)
21. [Oracle Fusion Cloud Talent Management Using Enhanced Talent Profiles 25A（PDF）](https://docs.oracle.com/en/cloud/saas/talent-management/25a/fauep/using-enhanced-talent-profiles.pdf)
### Workday

22. [Workday Education — Talent for Administrators: Goals Management（Last Updated 2026-07-10）](https://doc.workday.com/workday-education/en-us/course-manuals/talent-for-administrators/goals-management.html)
23. [Workday Education — Talent for Administrators: Calibration（Last Updated 2026-07-10）](https://doc.workday.com/workday-education/en-us/course-manuals/talent-for-administrators/calibration.html)
24. [Workday Education — Talent for Administrators: Employee Review Template（Last Updated 2026-07-10）](https://doc.workday.com/workday-education/en-us/course-manuals/talent-for-administrators/employee-review-template.html)
25. [Workday Education — Talent for Administrators: Feedback Management（Last Updated 2026-07-10）](https://doc.workday.com/workday-education/en-us/course-manuals/talent-for-administrators/feedback-management.html)
26. [Workday Education — Talent for Administrators: Using the Talent Data and Career Development（Last Updated 2026-07-10）](https://doc.workday.com/workday-education/en-us/course-manuals/talent-for-administrators/using-the-talent-data-and-career-development.html)
27. [Workday Admin Guide — Concept: The Employee Review Process（Last Updated 2026-10-16）](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/employee-reviews/employee-review-process/thh1532439326282.html)
28. [Workday Admin Guide — Concept: Ratings and Weightings](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/employee-reviews/employee-review-ratings-and-weightings/aob1532430495846.html)
29. [Workday Admin Guide — Configure the Overall Section](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/employee-reviews/common-employee-review-setup/employee-review-templates/xll1553895415179.html)
30. [Workday Admin Guide — Example: Calculating the Overall Rating Using Item Averaging](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/employee-reviews/employee-review-ratings-and-weightings/qmk1540318824830.html)
31. [Workday Admin Guide — Concept: Anonymous Feedback](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/feedback/confidential-private-and-anonymous-feedback/rtr1631921621461.html)
32. [Workday Admin Guide — Setup Considerations: Check-Ins](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/check-ins/rgj1563998177612.html)
33. [Workday Admin Guide — Steps: Set Up Check-Ins](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/check-ins/xip1543428446685.html)
34. [Workday Admin Guide — Steps: Enable Manual Talent Matrix Placement](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/talent-matrix-reports/dan1370796649297.html)
35. [Workday Admin Guide — Setup Considerations: Skills Cloud](https://doc.workday.com/admin-guide/en-us/human-capital-management/skills-and-skills-cloud/skills-cloud/ilb1557158988004.html)
36. [Workday Education — Talent for Administrators: Employee Review Business Process Framework](https://doc.workday.com/workday-education/en-us/course-manuals/talent-for-administrators/employee-review-business-process-framework.html)
37. [Workday Admin Guide — Set Up Confidential, Private, and Anonymous Feedback Options](https://doc.workday.com/admin-guide/en-us/human-capital-management/talent/feedback/confidential-private-and-anonymous-feedback/ldq1632428867987.html)
38. [How do I configure performance process flows?（Oracle PDF，补充来源）](https://docs.oracle.com/en/cloud/saas/talent-management/fappf/how-do-i-configure-performance-process-flows.pdf)

> 正文引用编号与上表对应；§2–§12 中出现但未在本表列出的细节（如个别页面二级描述）均来自上述官方文档或其同站页面。

---

## §16 未验证 / 本次未覆盖

1. **Oracle 匿名反馈**：本次检索到的官方文档仅说明参与者姓名/角色可见性配置，未见原生「匿名反馈」开关的明确描述【未验证】。
2. **Oracle Learning 与绩效联动**：未检索 Oracle Learning 消费绩效结果的官方细节【未验证】。
3. **Workday 绩效评审与 Learning 直连细节**：仅见 Career Hub 与 Learning 内容同步描述，评分与课程/学习任务联动未验证【未验证】。
4. **Oracle Performance Management 计分细节（Band / Sum 示例与问卷评分公式）**：文档目录有对应章节，本次未逐页展开，公式细节留待写 spec 前按需复核【未验证】。
5. **Workday 校准与薪酬/奖金联动配置步骤**：仅核实「已完成评审日期落在薪酬事件期间内才可用于 bonus/merit/stock」与 Compensation Matrix 规则，具体配置路径未展开【未验证】。


---







