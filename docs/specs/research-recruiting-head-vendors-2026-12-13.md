# 招聘（ATS）头部产品竞品研究：Fusion / Workday 之外

- 日期：2026-12-13｜用途：支撑 `spec-hcm-recruiting-b2-2026-12-13.md` 修订
- 输入：`research-fusion-workday-recruiting-2026-12-13.md`（仅引用其 §0/§6/§8/§9，不重复拆解）、`spec-hcm-recruiting-b2-2026-12-13.md`
- 方法：厂商官方帮助中心 / 开发者文档优先（A 级），产品页与宣传册次之（B 级），集成方与第三方综述仅作旁证（C 级）；拿不到的标「未验证」，不编造功能名
- 性质：只写文档，不含 DDL、不含接口签名，不修改既有文件

## §0 结论先行

1. **阶段不是状态机，而是「可配置阶段 + 事件自动化」。** Greenhouse 是 Job → Interview Plan（Stage）＋ Stage Transition Rules；Lever 是「Lead/Applicant/Interview + Archive」统一管道＋ Archive Reasons；Ashby 是 Interview Plan 四段＋活动/条件活动，且官方明确「不能创建自动改阶段的规则」[18][21]。共同点：阶段定义是配置数据，淘汰原因是一等公民，动作挂在「进入阶段」上。
2. **阶段 SLA 必须可计算。** Lever 直接把「各阶段停留时长」作为跨部门对比指标[10]；Ashby 用 Scheduled Agents 每天捞「在同一阶段停留过久」的候选人[24]；Greenhouse 报表按阶段看存量[7]。我们只有 `stage_changed_at`，语义是「最后修改」而不是「进入」，无法直接做 SLA。
3. **淘汰原因决定漏斗能不能用。** Lever 的 Archive 按 archive reasons 分段，`Hired` 固定存在且「非 Hired 即淘汰」[10][12][13]；Greenhouse 点 Reject 必须走 rejection workflow（选原因、答自定义问题、决定是否发拒信）[1]。我们的 `reject_reason` 是 200 字文本，只能看不能统计。
4. **面试评分字段我们并不缺。** B2 的 `interviews` 已有 `score`、`recommendation`、`feedback`、`submitted_at`[B2 §2.5]，与 Greenhouse Scorecard 的「评分 + Key Takeaways + 总体建议」同构[3][4]。真正缺的是「一轮多面试官（panel）」与「面试计划/面试包」——`round_no` 同申请唯一 + 单 `interviewer_id` 表达不了小组面试。
5. **Offer 的核心是版本与审批链，不是一张表。** Lever 在 Offer 阶段生成 Offer 并走审批链（含自定义审批人），报表直接统计「Offer 创建与修订后的平均审批时长」[14][15]；Ashby 的审批按步骤/范围配置，并支持字段变化后重审[19]；SmartRecruiters 强调移动审批、自动路由与催办[31]。B2「一申请一 Offer + 单行 CAS」只能覆盖最后一版，谈判过程不可审计。
6. **需求与编制的差距在「口径」，不在「计数」。** SAP 把 Job Requisition 作为独立对象并走审批[27][30]；飞书招聘把「需求类型（新增/替换）+ 编制规划超编校验（允许/不允许继续提报）」做成配置项[39]；Moka 用「HC 管理」把职位与 HC 关联[35]。`headcount_planned/filled` 够算「还差几人」，不够区分「新增 vs 替换」，也没有「招满自动关闭」策略。
7. **人才池在海外是独立付费模块，在国内是标配但强调「激活」。** Greenhouse CRM 用 prospect pools + stages 管理潜在候选人[6]；Lever 以 nurture campaign 归因到面试与入职[17]；飞书招聘人才库主打 AI 标签与激活[38]。我们的 `candidate 1─n job_application` 已具备池的骨架，P1 只差「可检索 + 再联系同意」，运营能力应放 P2。
8. **开放性 = API + Webhook，渠道发布是独立分发层。** Greenhouse 在 Dev Center 配 Web Hooks（Job Created / Candidate Hired / Rejected 等事件）[9]；Ashby 权限表含 `webhook.*`、`approvalDefinition.update`、`updateStage`[26]；Lever 有 developer API，创建归档机会必须带 archive reason[13]；SAP 走 Integration Suite 与 Adobe 等伙伴电子签[27][28]。「不做渠道直连」可以成立，但必须补「批量导入 + 出站 Webhook」，否则集成只能靠人。
9. **国内验收必问项集中在四件事：渠道聚合、面试日历、需求走 OA/IM 审批、超编校验。** 这四件都可以用「枚举 + 记录 + 展示」轻量满足；真正不能轻量的是电子签与背调（合规与资质问题），应继续放在「不做」清单并给出替代路径。
10. **最不认同 B2 的两点：** ① 一申请一 Offer、单行覆盖写，Offer 谈判与撤回没有版本审计；② 阶段机只允许「回上一阶段」，真实招聘存在「面试后回到筛选」「Offer 后回到面试」「跨阶段直推」，硬限制会迫使业务绕开系统。

## §1 研究边界与可信度

| 项 | 说明 |
|---|---|
| 覆盖 | SAP SuccessFactors Recruiting；Greenhouse、Lever、Ashby（重点），SmartRecruiters / Workable / iCIMS（定位级）；飞书招聘、Moka、北森 |
| 仅引用 | Oracle Fusion、Workday：见 `research-fusion-workday-recruiting-2026-12-13.md`，本报告不重复对象拆解 |
| A 级来源 | 厂商帮助中心文章、开发者文档（可复核到段落） |
| B 级来源 | 厂商产品页、宣传册、产品更新公告 |
| C 级来源 | 集成方文档、第三方综述（仅用于旁证，不作功能定性唯一依据）|
| 未验证 | SAP 字段级对象模型（help.sap.com 动态渲染抓取失败）；Greenhouse/Lever 的 headcount 字段；Ashby 人才池与评分卡细节；iCIMS 工作流细节 |
| 不覆盖 | 定价、市场份额、实施方法论、Cornerstone/UKG |

> 阅读约定：正文 `[n]` 对应 §10 来源编号；标「未验证」的句子不得被下游规格当作事实引用。

## §2 企业级套件：SAP SuccessFactors Recruiting

### 2.1 定位与模块边界

SAP 的招聘能力覆盖 Recruiting（需求、候选人、Offer）与招聘营销（雇主品牌/人才社区）等模块，并与 Onboarding 衔接[28][30]。通行对象链是 **Job Requisition → Job Posting → Candidate → Application → Interview → Offer**（对象名为通行口径，SAP 官方字段级文档未抓到，标「未验证」）[27][30]。

### 2.2 可验证的流程（以 Adobe 集成文档为例）

集成方文档给出了一条与 SAP 集成的端到端样例：创建并发布职位需求（Recruiter/Admin）→ 候选人投递 → 招聘官审阅申请 → 把候选人 Move 到 Offer → 选择国家/语言/模板生成 Offer Letter → 跟踪候选人回应与签署状态[27]。这条链路说明两件事：

- **需求与 Offer 是两个独立审批闸口**，Offer Letter 是「模板 + 国家/语言变体」的文档产物，不是一段富文本；
- 签署由外部电子签完成（Adobe Acrobat Sign），ATS 只保存状态与文档，不自己做签章[27]。

### 2.3 需求与编制

SAP PRESS 的目录显示其实现教材把「Requisition」「Candidates」「Offer Approval / Offer Letters」分章，并单独有 Recruiting Configuration Workbooks[30]，说明需求表单与 Offer 审批是**独立的配置单元**，而不是硬编码流程。是否原生区分「新增/替换」编制、是否有 `headcount_planned/filled` 双计数：**未验证**。

### 2.4 面试与 Offer

- 面试位于申请之后、Offer 之前（对象层级未验证）；教材将 Offer Approval 单列[30]，说明 Offer 审批是其独立配置能力，串行/并行细节**未验证**（Fusion 的串行链可作对照，但不可移植为 SAP 事实）。
- 电子签为伙伴能力[27]，与国内厂商「自带电子签」的产品化程度不同。

### 2.5 开放性

SAP 的集成面是集成平台 + 伙伴生态（电子签、背调、职位分发，具体组件未验证），核心产品不承诺「开箱直连所有招聘网站」；这与我们的「不做渠道直连」判断同向：**渠道分发是生态问题，不是 ATS 核心对象问题**[27][28]。

### 2.6 对我们的启示

1. 需求（Requisition）值得独立成对象并挂审批——B2 已这样做，方向正确。
2. Offer Letter 若要做，应按「模板 + 变量白名单 + 文档归档」设计，而不是拼接字符串；B2 把打印列为 Q-4「默认不做」是合理的，但需在验收话术上明确「Offer 以附件为准」。
3. 不要把「SAP 有 Recruiting Marketing」误读为「ATS 必须带人才社区」——它是独立产品线[28]。

## §3 ATS 专业厂商

### 3.1 Greenhouse：Job–Stage–Pipeline + 规则化转段

**模型**：每个 Job 有一条 Interview Plan（阶段序列），Application Review 是系统自动加在每个 Job 的第一阶段，招聘官在此阶段逐份 Advance 或 Reject[1]。Advance 触发「转段规则」，Reject 触发拒信工作流（必选拒绝原因、可答自定义问题、可发/排拒信）[1]。

**Stage Transition Rules 是「进入阶段时做什么」，不是「自动改阶段」**，可配置的动作包括：发可用时间收集、候选人自助排期、Calendly 自助、发笔试/合作方笔试、发候选人邮件、发招聘团队邮件、发表单、发电子签、发身份核验[2]。这正是「阶段 = 事件锚点」的典型实现。

**淘汰与漏斗**：拒绝原因 + 自定义拒绝问题进入 Offer details report 等报表[1][7]；「Current pipeline per job」按阶段看每个 Job 的候选人分布[7]。阶段停留时长报表存在与否：**未验证**（本次只抓到「各阶段人数」）。

**需求与编制**：报告按 Requisition ID 汇总[7]，但 Job 是否带 planned/filled 计数：**未验证**。可确认的是「一个 Job 可持续产生多个 Hired 申请」，因为申请与候选人分离、Offer 报表按候选人/申请维度统计[7]。

**面试**：Interview Kit 绑定阶段，Scorecard 至少含 Key Take-Aways、Private Notes、Notes for Other Interviewers 三个文本区[3]；评分维度按「资质/人际/技术」组织（厂商术语页）[4]；总体建议为四档（Definitely Not / No / Yes / Strong Yes，第三方实操文，C 级）[47]。

**Offer**：支持把 Offer 审批外置——在 Greenhouse 建一个只填入职日期的占位 Offer，再用 Webhook 把事件推给 HRIS，由外部系统完成审批并回写 Hired[5]。这是「Offer 审批可外置」的重要设计，值得我们借鉴为 `approval_instance_id` 外置引用（站内原生审批链细节未验证）。

**开放性与人才池**：Dev Center 提供 Web Hooks，常见事件含 Job Created、Candidate Hired、Candidate Rejected[9]；CRM 是独立能力，用 prospect pools + stages 组织潜在候选人[6]。

**2026 年变化**：9 月 release notes 明确「候选人被转移到另一个 Job 时也会触发转段规则」（此前不触发）[8]——说明「跨 Job 移动」是真实高频场景，我们的「同候选同需求唯一」需要为「转需求」留出路。

### 3.2 Lever：统一管道 + Archive Reasons

**模型**：一条统一管道分 Lead / Applicant / Interview 三节，另有 Archive；Archive 按 archive reasons 分段，作为「为什么这条机会被停用」的记录[10]。**Opportunity = 候选人对某个岗位的一次考虑**，Candidate Profile 全局唯一、可关联多个 Opportunity[11]。这条「人—机会」分离与 B2 的 `candidate 1─n job_application` 完全同构，可直接互证。

**淘汰原因**：archive reasons 可在 Settings 自定义排序/改名，`Hired` 不可删除；除 Hired 外所有原因都等价于「淘汰」[12][13]。实施指南要求 archive reason 的命名要能直接回答「为什么真的放弃这个人」，因为它会被用于从 Archive 重新 sourcing[16]。→ 淘汰原因是**可运营资产**，不是备注。

**阶段 SLA**：管道文章明确以「time spent in stage」做跨部门/地点对比[10]；Offers 仪表盘给出「Offer 创建与修订后的平均审批时长」[15]——即 Lever 把「阶段时长」和「审批时长」都产品化。

**面试**：每个阶段可挂不同的 interview kit 与集成[10]；Visual Insights 有「Interviews completed」「Feedback submitted」指标[15]。评分卡字段细节：**未验证**。

**Offer**：只有机会进入 Offer 阶段才出现 Create Offer；填写后进入审批步骤，审批链可含自定义审批人（需指定具体人）[14]。修订版 Offer 同样走审批并可被统计[15]。

**人才池/再激活**：Lever CRM 的 nurture campaign 归因到点击、回复、面试与入职[17]；Archive 本身就是再 sourcing 的来源[16]。

**开放性**：有 developer API；创建「已归档机会」时必须指定 archive reason，否则只传 `archivedAt` 会被忽略[13]。Webhook 事件存在（第三方自动化以「Lever 阶段变化」为触发器，C 级）[48]。

### 3.3 Ashby：Interview Plan + 活动自动化（而非阶段自动化）

**模型**：Interview Plan 是 Job 的必填配置，分 Lead（New Lead/Reached Out/Replied 三段不可删）、Application Review（不可定制）、Active（自定义面试段）、Offer（可配置背调/推荐人/Offer 提交等子阶段）[18]。候选人在 Offer 段有明确的活动状态：Needs Offer → Needs Offer Approval → Waiting on Offer Acceptance → Candidate Accepted Offer[20]。

**自动化的边界非常值得注意**：Ashby 官方明确「不能创建自动改变候选人阶段的自动化」；自动化只做「在进入阶段时生成活动」（如自动发排期链接/可用时间链接）[21]。条件活动则按条件决定是否生成活动[22]；Sequences 只自动推进 Lead 段（New Lead → Reached Out → Replied）并在「不感兴趣」时归档[23]。→ **阶段推进必须由人决定，系统只负责把该做的事生成出来**，这与 Greenhouse 的转段规则同构。

**SLA 的替代解法**：Scheduled Agents 可每天「捞出在同一阶段停留过久的候选人」，还可做管道健康检查、来源效果月报[24]。这是「不建 SLA 表也能做 SLA」的路径，但前提是能按「进入阶段时间」排序。

**面试**：面试活动挂在阶段上，可在进入阶段时自动发预约/可用时间链接[21]；Offer 段可自动发 NDA 等电子签文档（非 Offer 文档）[25]。评分卡字段：**未验证**。

**Offer 审批**：审批流程 = 一个或多个步骤，每步有审批人与范围；字段变更可触发重审（re-approval）；支持邮件/Slack 审批；也支持外部系统通过 API 驱动审批链（`approvalDefinition.update`）[19][26]。

**开放性**：开发者权限表含 `webhook.create/update/delete`、`approval.*`、`updateStage` 等[26]，说明其 API 面覆盖「读、改阶段、审批、Webhook」四类。

### 3.4 SmartRecruiters / Workable / iCIMS：定位与可借鉴点

| 产品 | 定位（可验证） | 可借鉴 | 可信度 |
|---|---|---|---|
| SmartRecruiters | 强调 Offer 实时审批：移动端审批、自动路由、跟踪并催办审批人[31]；第三方综述称其 requisition→offer 可配置[49] | Offer 审批的「催办/时效」产品化 | B（审批）/C（流程） |
| Workable | 一站式招聘+HR：200+ 职位板同步发布、AI 候选人推荐、API 访问[33]；Hiring Plan 中 requisition 可提交给干系人审批（approve/reject）[34] | 需求审批 + 职位分发解耦；小团队「轻审批」 | B |
| iCIMS | 第三方综述称其 requisition 工作流可配置、审批集中化[50] | 仅作旁证，不据此设计 | C（未验证） |

> 结论：专业 ATS 的分水岭不在「有没有看板」，而在 ①阶段是否可配置、②淘汰原因是否结构化、③Offer 是否有审批链与版本、④是否开放 API/Webhook。前三条决定数据质量，第四条决定集成成本。

## §4 国内产品：需求—简历—面试—Offer—入职的连贯性

### 4.1 飞书招聘（Lark Hire）

| 环节 | 可验证做法 | 来源 |
|---|---|---|
| 需求审批 | 客户用「飞书审批」配置「招聘需求」审批流，HR 一键发起、审批人手机端完成 | [41] |
| 超编校验 | 管理员在编制规划中设置「提报招聘需求时做超编校验」，可选「超编后允许继续提报 / 不允许继续提报」，并可按需求类型（新增、替换）区分 | [39] |
| 需求看板 | 招需仪表盘展示需求达成率、总需求数、剩余需求数、Offer 数、入职数，并按 HRBP 自动鉴权 | [42] |
| 渠道 | 多渠道职位发布与刷新、多渠道多邮箱简历导入、渠道集中管理、简历查重、全员内推 | [36][37] |
| 简历 | AI 解析、AI 查重、按条件自动过滤（厂商口径） | [36][37] |
| 面试 | 三合一面试工作台、视频面试、AI 推荐面试题、实时语音转文字、结构化评价、AI 面试总结/速记 | [36][37] |
| 流程配置 | 可在招聘流程中插入笔试阶段，支持按阶段批量设置 | [40] |
| 人才库 | AI 标签、组合筛选、高级搜索、备注并 @ 同事协作激活 | [38] |

**值得注意的两个「非标准」设计**：

1. **虚拟职位**：统一设一个官网虚拟职位集中收简历，再按细分岗位需求分配；简历超时未评估会自动回收并重新分配[43]。这比「常青需求（evergreen）」更贴近国内校招/批量招聘的真实诉求。
2. **超编校验是「可配置阻断」而不是硬阻断**：默认可以「超编也允许提报」，由企业选择是否阻断[39]。这与 B2 「需求 warn / Offer 接受 block」的分层策略方向一致，但国内产品把「选择权」交给配置，而不是写死在代码里。

### 4.2 Moka

- **需求与编制**：职位与 HC 关联（HC 管理），明确用人规范[35]。
- **渠道**：多招聘渠道整体发布与刷新、渠道账号授权多人协作、多渠道简历聚合[35]。
- **简历**：自动筛选、精准解析、自动/自定义标签[35]。
- **面试**：面试日历统筹多场次，可设面试官组，支持集体面试/视频面试，提醒自动触发，面试反馈回收[35]。
- **Offer**：自定义模板、**审批流携带候选人信息与面试评价**、可批量设置 Offer 密码与有效期[35]。
- **集成**：与 eHR、OA 高度兼容；支持笔试、测试、背调[35]。

> 最值得抄的一条是「**Offer 审批携带候选人信息**」：审批人不需要跳出审批单就能看到简历摘要与面评。B2 的审批只挂 `{table: offers}`，审批页能否带出申请/面评摘要需要在 §2.7 明确。

### 4.3 北森（Beisen）

- **一体化底座**：招聘与人事、薪酬、绩效、测评同源，招测一体[43][45]。
- **需求**：需求管理打通编制，一键发布职位广告[43]。
- **筛选**：AI 助手按学历、经历、项目、技能给出匹配度评分与排序（厂商口径）[44][45]。
- **面试与 Offer**：面试协同、业务协同；Offer 智能生成、电子签、Offer 到入职无缝衔接[43][44]。
- **入职衔接**：候选人接受 Offer 后自动创建待入职档案，触发 IT 账号、行政工位、业务导师协同[46]。

> 北森的真正壁垒是「招聘 → 入职 → 人事」同库同流程[45][46]；B2 的 `offer(accepted) → hire()` 是同一思路的轻量版，方向正确，差距在「入职前协同任务」（工位/账号/导师）——应明确列为不做，避免被拿去对标。

## §5 横向对比

| 产品 | 阶段模型 | 需求 / 编制 | 面试 | Offer | 人才池 | 开放性 |
|---|---|---|---|---|---|---|
| SAP SF | Requisition→Posting→Candidate→Application→Offer，可配置工作流[27][30] | Requisition 为独立配置对象；编制字段未验证 | 位于申请之后、Offer 之前（层级未验证） | 审批 + 模板化 Offer Letter（国家/语言）+ 伙伴电子签[27][30] | 招聘营销为独立模块[28] | 集成平台 + 伙伴生态（组件未验证）[27] |
| Greenhouse | Job→Interview Plan（Stage），首段 Application Review 自动加；转段规则[1][2] | 报告按 Requisition ID；planned/filled 未验证[7] | Interview Kit + Scorecard（含总体建议四档）[3][4][47] | 审批可外置 HRIS（占位 Offer + Webhook 回写）[5] | CRM：prospect pools + stages[6] | Dev Center Web Hooks + Harvest API[9] |
| Lever | 统一管道 Lead/Applicant/Interview + Archive（按原因分段）[10] | Posting/机会模型；编制字段未验证 | 每段可挂不同 interview kit；有完成/反馈指标[10][15] | Offer 阶段生成 → 审批链（可自定义审批人）→ 修订再审批[14][15] | CRM nurture + Archive 再 sourcing[16][17] | Developer API；归档必填原因[13] |
| Ashby | Interview Plan 四段（Lead/Review/Active/Offer）；活动与条件活动[18][20][22] | Job/Openings；编制字段未验证 | 进入阶段自动发排期/可用时间链接[21] | 多步审批 + 范围 + 字段变更重审 + API 驱动[19][26] | 未验证 | Webhook + approval + updateStage 权限[26] |
| SmartRecruiters | 可配置招聘步骤（C 级）[49] | requisition→offer 可配置（C 级） | 结构化评估（C 级） | 实时审批：移动端、自动路由、催办[31] | 未验证 | API/市场（未验证） |
| Workable | 职位→阶段（标准 ATS） | Hiring Plan 中 requisition 可提交审批[34] | 面试工具包（未验证细节） | Offer 管理（未验证细节） | 候选人数据库[33] | 职位 widget + API[33] |
| 飞书招聘 | 招聘流程可配置，可插入笔试阶段[40] | 需求审批 + 编制规划超编校验（允许/不允许）+ 需求类型[39][41] | 三合一工作台、AI 出题、语音转写、结构化评价[36][37] | Offer 管理（细节未验证） | AI 标签人才库[38] | 飞书审批/日历/IM 原生[41][42] |
| Moka | 初筛→用人部门筛选→面试→Offer→入职[35] | 职位关联 HC[35] | 面试日历、面试官组、集体/视频面试、反馈[35] | 模板 + 审批携带候选人信息 + 密码/有效期[35] | 企业人才库[35] | 与 eHR/OA 兼容[35] |
| 北森 | 全流程可配置（需求→广告→筛选→面试→Offer→入职）[43] | 需求打通编制[43] | 面试协同、招测一体[43][45] | 智能生成 + 电子签 + 入职衔接[44][46] | 人才库（未验证细节） | 一体化 HCM；外部 API 未验证 |

## §6 八个问题的直接回答

### Q1 阶段模型：三家各自怎么解「回退/并行/淘汰/SLA」

| 能力 | Greenhouse | Lever | Ashby | 可抄性判断 |
|---|---|---|---|---|
| 可回退 | 阶段由人 Advance；转段规则只挂动作[1][2] | 机会可在管道内移动；归档后可按原因再 sourcing[10][16] | 阶段由人移动，官方明确无「自动改阶段」[21] | **抄「人决定推进、系统只生成动作」**；不抄「终态不可回退」 |
| 并行 | 一个 Job 一条阶段序列，无并行段 | 三条 section 并行存在（Lead/Applicant/Interview），但同一机会只在一个 stage[10] | Offer 段可有多个子阶段（背调/推荐人/Offer 提交）[18] | 并行只应存在于「Offer 前置任务」，不需要并行管道 |
| 淘汰原因 | Reject 强制原因 + 自定义问题[1] | Archive 按原因分段，Hired 固定、非 Hired 即淘汰[10][12][13] | 归档状态（Activity Statuses 有明确枚举）[20] | **淘汰原因必须枚举化 + 可自定义排序** |
| 阶段 SLA | 报表按阶段看存量（时长未验证）[7] | time in stage 作为对比指标[10] | Scheduled Agents 每日捞「停留过久」[24] | **需 `stage_entered_at` + 可配置 SLA 小时数**；不建历史表也能做 |

结论：B2 的「独立 `stage` 列 + `change_events`」方向正确，但需要补三件：`stage_entered_at`、`reject_reason_code` 枚举、阶段级 SLA 参数（用于看板标红与提醒，不一定要落表）。

### Q2 需求与编制：一个需求招多人 / 常青需求 / 变更审批

- **一个需求招多人**：四家都以「Job/Requisition 1─n Application」承载，Hired 是申请终态而不是需求终态[1][10][18]；Lever 的 Hired 归档原因固定存在[12]。B2 的 `headcount_planned/filled` + 多申请模型够用。
- **常青需求**：没有厂商以此命名。可验证的近似做法是飞书招聘「虚拟职位」——统一收简历再按细分岗位分配，超时未评估自动回收[43]。B2 可用「`requisition_type=POOL` + 不设 target_start_date + 手动关闭」轻量表达。
- **变更与审批**：SAP 把 Requisition 作为独立配置对象，流程样例含创建与发布职位需求（审批细节未验证）[27][30]；Workable 的 requisition 可提交干系人审批[34]；飞书把「新增/替换 + 是否允许超编提报」做成配置[39]。B2 已有需求审批，但缺「需求类型」与「招满关闭策略」。
- **真正的风险不是计数，是在途 Offer**：`headcount_filled` 只在 `hire()` 后 +1[B2 §2.2]，而 Offer 已签发/已接受尚未入职的人不占数。3 个编制发 5 个 Offer 时，B2 的 Offer 接受前置校验会全部放行。应把「ISSUED/ACCEPTED 的 Offer」计入占用（派生计算，不新增计数列）。

### Q3 面试：评分卡最小集与我们真正缺的字段

- **最小集**（Greenhouse 可验证）：评分项（按资质/人际/技术组织）+ Key Take-Aways/证据 + 总体建议四档 + 提交时间 + 面试官[3][4][47]。国内厂商另外强调「结构化评价 + AI 总结」[36][37]。
- **B2 现状**：`score`、`recommendation`、`feedback`、`submitted_at` 都有[B2 §2.5]，**不缺**。
- **真正缺**：①一轮多面试官（panel）——`round_no` 同申请唯一 + 单 `interviewer_id` 使「3 人面 1 轮」只能拆成 3 个假轮次；②面试计划/面试包（哪一轮面什么、多久、谁面）；③地点/会议链接/取消原因；④面试官负载视图（同一时间冲突）。

### Q4 Offer：版本、审批链、接受/拒绝原因、撤回

| 能力 | 主流做法 | B2 现状 | 差距 |
|---|---|---|---|
| 版本 | Lever 对「创建与修订」分别统计审批时长[15]；Ashby 字段变更可重审[19] | 一申请一 Offer、单行 CAS[B2 §2.6] | 谈判过程不可审计，改薪即覆盖 |
| 审批链 | Lever 审批链可含自定义审批人[14]；Ashby 多步 + 范围 + API 驱动[19][26]；SmartRecruiters 自动路由 + 催办[31] | 通用 approval 引擎，`amount_fields: []`[B2 §2.7] | 缺「审批实例 ID」与「审批中锁定」 |
| 接受/拒绝原因 | Greenhouse Offer details report 含拒绝原因[7] | `decline_reason` 自由文本 | 不可统计 |
| 撤回 | Lever 有修订与审批；撤回原因未验证 | 有 `WITHDRAWN` 状态、无原因码 | 缺 `withdraw_reason_code` |
| 触达 | 未见统一口径 | 无 `sent_at/viewed_at` | 无法算「发出→回应」时长 |

### Q5 人才池 / 再激活：P1 还是 P2

- **P1 必须有的只是「骨架 + 合规」**：候选人在库内可检索、同一候选人可跨需求复用（B2 的 `candidate 1─n job_application` 已满足）、重复投递拦截（已有 `RECRUITING_CANDIDATE_DUPLICATE`）、再联系同意与退出。
- **P2 才是运营**：标签体系、分池、邮件序列、来源归因（Greenhouse prospect pools[6]、Lever nurture 归因[17]、飞书 AI 标签[38]）。
- **PIPL 冲突点**：①目的限定——为「本次应聘」收集的简历，不能默认用于「未来机会」，再联系需单独同意；②保留期——`retention_until` 默认 12 个月[B2 §2.3]会把池子清空，运营价值与合规天然对立；③删除权——人才池标签多为推断数据，需可解释、可删除；④审计留存——`change_events` 不应保留简历原文。

### Q6 开放性与集成：支撑「不做渠道直连」

- **四类开放面**：Webhook（Greenhouse Dev Center[9]、Ashby `webhook.*`[26]）、业务 API（Lever developer API[13]、Ashby `updateStage`[26]）、审批外置（Ashby `approvalDefinition.update`[19][26]、Greenhouse 占位 Offer + HRIS[5]）、生态集成（SAP 的 Adobe 电子签[27]、Workable 200+ 职位板[33]）。
- **渠道发布是独立分发层**：Workable 把「一次提交到 200+ 职位板」当卖点[33]，飞书/Moka 把「多渠道发布/刷新/账号授权」做成独立模块[35][37]，SAP 交给生态[28]。这说明渠道聚合不是 ATS 的核心对象能力。
- **结论**：「不做渠道 API 直连」成立，但必须提供 ①简历批量导入（CSV/邮箱转发）②手工渠道登记（枚举 + 渠道明细）③出站 Webhook（申请创建/阶段变更/Offer 结果），否则集成只能靠人抄。

### Q7 国内差异：哪些是「验收必问」但可轻量满足

| 验收问题 | 国内做法 | 我们的轻量满足 | 结论 |
|---|---|---|---|
| 渠道管理与效果 | 多渠道发布、账号授权、渠道报表[35][37] | `source_channel` 枚举 + `source_detail` + 渠道转化率报表 | 可满足（不做 API） |
| 需求审批走 OA/IM | 飞书审批一键发起[41] | 既有 approval 引擎 + 待办 | 可满足 |
| 超编校验 | 需求提报时校验，可配允许/不允许，区分新增/替换[39] | 三校验点[B2 §3.4] + 需求类型 + 在途 Offer | 需补口径才可满足 |
| 面试日历 | 面试日历、面试官组、提醒[35] | `scheduled_start/end` + 面试官 + ICS 导出 | 可满足（不做双向同步） |
| Offer 电子签 | 北森/Moka 内置电子签[35][44] | 附件 + 线下签署 + 回传扫描件 | **不可轻量满足**，继续不做 |
| AI 筛选 | 匹配度评分与排序[44][45] | 人工筛选 | **不做**（合规优先） |
| 背调 | Moka/北森对接背调[35][43] | 线下背调 + 附件 | **不做** |

### Q8 对 B2 的修订建议

见 §7；共 14 条建议（P1 必改 9 条、P2 可后置 5 条），另列 3 条「不采纳」。

## §7 对 B2 规格的修订建议

| # | 章节 | 建议（可执行） | 优先级 | 依据 |
|---|---|---|---|---|
| B-01 | §2.4 | 把 `stage_changed_at` 语义拆为 `stage_entered_at`（仅阶段变更时写，用于看板排序/SLA/停留时长）+ 通用 `updated_at`；报表与提醒只读前者 | P1 | Lever time in stage[10]；Ashby 停留过久巡检[24] |
| B-02 | §2.4 / §2.8 | `reject_reason` 改为 `reject_reason_code`（枚举：SCREENING_FAILED / SKILL_MISMATCH / EXPERIENCE_MISMATCH / SALARY_MISMATCH / INTERVIEW_FAILED / COMPETING_OFFER / CANDIDATE_WITHDREW / OTHER）+ `reject_reason_note`；`OTHER` 时 note 必填 | P1 | Greenhouse 强制原因[1]；Lever archive reasons[10][12] |
| B-03 | §3.5 | 放开受控跨阶段移动：允许 INTERVIEW→SCREENING、OFFER→INTERVIEW、ACCEPTED→OFFER，必须带 `reason` 并写 `change_events`；HIRED 终态不可回退；REJECTED/WITHDRAWN 不复活，重新激活生成新 `job_application` | P1 | Lever 归档后再 sourcing[16]；Ashby 阶段由人移动[21] |
| B-04 | §2.5 | 支持一轮多面试官：新增 `interview_participants`（interview_id, interviewer_id, role, score, recommendation, feedback, submitted_at），或至少把唯一键改为 `(application_id, round_no, interviewer_id)` 并取消 `round_no` 同申请唯一 | P1 | Greenhouse Scorecard 按面试官提交[3]；Moka 面试官组[35] |
| B-05 | §2.6 | Offer 增 `current_revision_no` + append-only `offer_revisions`（offer_id, revision_no, snapshot_json, change_reason, approval_instance_id, created_at）；改薪/改期/改入职日必须生成修订并重审 | P1 | Lever 修订再审批与审批时长[15]；Ashby 字段变更重审[19] |
| B-06 | §2.6 / §2.8 | `decline_reason` 改 `decline_reason_code` + note；新增 `withdraw_reason_code`、`sent_at`、`viewed_at`、`responded_via` | P1 | Greenhouse Offer 拒绝原因报表[7]；Lever Offer 仪表盘[15] |
| B-07 | §2.2 / §2.8 | 新增 `requisition_type`（NEW / REPLACEMENT / POOL）；POOL 允许 `headcount_planned=1` 且不设 `target_start_date`，手动关闭 | P1 | 飞书按新增/替换做超编校验[39]；虚拟职位[43] |
| B-08 | §3.4 | 编制校验的 `delta` 改为「已入职 `filled` + 在途 Offer（ISSUED/ACCEPTED）」派生值；不改 `headcount_filled` 的 +1 语义；REPLACEMENT 默认不占新增编制（参数可切） | P1 | 飞书超编校验口径[39]；B2 现有 filled 仅 hire 后 +1[B2 §2.2] |
| B-09 | §2.3 / §9.2 | 新增 `recontact_allowed`、`consent_scope`（CURRENT_ONLY / FUTURE_OK）、`opt_out_at`；`recontact_allowed=true` 时 `consent_reference` 必填；purge 时保留 `candidate_key_hash` 供去重 | P1 | PIPL 目的限定与单独同意（见 §8）；人才库再激活[17][38] |
| B-10 | §2.5 / §5.3 | 补面试计划与日历：`stage_at_schedule`、`duration_minutes`、`location`/`meeting_url`、`cancel_reason`；提供 ICS 导出与「同面试官时间重叠」校验，不做双向日历同步 | P2 | Moka 面试日历/面试官组[35]；飞书面试工作台[37] |
| B-11 | §2.7 | 需求/Offer 审批页增加只读上下文（候选人摘要、最近一轮面评、编制占用），审批 `amount_fields` 保持为空 | P2 | Moka「Offer 审批携带候选人信息」[35] |
| B-12 | §2.2 | 新增 `close_policy`（AUTO_ON_FILLED / MANUAL）与 `closed_reason`；AUTO 时由服务在 `filled == planned` 后关闭并写 `closed_at` | P2 | 飞书需求达成看板[42]；SAP 需求生命周期[30] |
| B-13 | §2.3 | 渠道仍用枚举，但补 `source_channel_account`（渠道账号/站点，纯文本）与 `source_job_ref`（渠道职位 ID，纯文本）；不建渠道对象、不做 API 直连 | P2 | Moka 渠道账号授权[35]；Workable 职位分发[33] |
| B-14 | §8 | 验收补六个漏斗指标：阶段转化率、阶段平均停留、淘汰原因 Top N、Offer 接受率、Offer 审批时长、Time-to-Offer；均由 `change_events` + `stage_entered_at` 派生 | P2 | Lever Visual Insights[15]；Greenhouse 报表[7] |
| N-01 | §2.4 | **不采纳**独立 `job_application_stage_history` 表：保持 `change_events` 单一真源 + `stage_entered_at` 冗余列 | — | 与 B2 反第三份真源一致；事件可派生 |
| N-02 | §3.5 | **不采纳**「条件满足自动改阶段」：只允许「进入阶段触发提醒/任务/邮件」，推进仍由人操作 | — | Ashby 官方不支持自动改阶段[21]；Greenhouse 规则只挂动作[2] |
| N-03 | §2.6 | **不采纳** Offer 密码与候选人门户：无门户则密码无保护对象；以「附件 + `expires_on` + 撤回」替代 | — | Moka 密码的前提是候选人查看页[35] |

## §8 风险与合规

### 8.1 PIPL（个人信息保护法）

| 风险点 | 具体表现 | 建议 |
|---|---|---|
| 目的限定 | 为「本次应聘」收集的简历被默认为「未来机会」可用；`consent_reference` 当前可空[B2 §2.3] | B-09：`consent_scope` + `recontact_allowed`，再联系需单独同意 |
| 保留期与人才池冲突 | 默认 12 个月保留[B2 §2.3]会清空人才池；延长保留又缺合法性基础 | 保留期按「目的」分档：本次流程 12 个月、池内候选人在同意有效期内；到期前提醒续期 |
| 删除权 vs 审计 | `purge_expired_candidates` 删除 PII 但保留 `change_events`[B2 §9.2]；事件里可能含面评与备注 | 事件只保留 ID/枚举/时间；面评正文随候选人删除或匿名化 |
| 敏感信息 | 简历常含身份证、婚育、健康、照片 | 解析与展示最小化；B2 已「不解析简历」，应坚持；附件访问按角色授权 |
| 面试评价 | 面评是对自然人的评价，属个人信息；面试官可能写入主观判断 | 面评仅招聘团队可见；候选人行使查阅权时需可导出（合规口径待法务确认） |
| 跨境 | 本报告未覆盖；若未来做海外版需单独评估 | 维持单区域部署 |

> 法规原文未逐条核验（见 §9），上述为设计口径而非法律意见。

### 8.2 AI 筛选的歧视与解释风险

- 国内头部厂商均以「AI 匹配度评分/排序」为卖点[29][44][45]，Workable 亦提供 AI 候选人推荐[33]。这类能力会引入：性别/年龄/地域/婚育/健康等受保护特征的代理变量、训练数据偏差、无法解释的排序。
- 《个人信息保护法》对自动化决策有「透明性与拒绝仅靠自动化决策」的要求，《互联网信息服务算法推荐管理规定》《生成式人工智能服务管理暂行办法》对算法解释与备案另有要求（条文未逐条核验）。
- **B2 的选择是正确的**：§9.1 明确不做 AI 匹配评分与简历解析。本报告建议在对外材料中把这一点写成「**人工筛选 + 可审计原因码**」，而不是「我们还没有 AI」——前者是合规卖点，后者是能力缺口。
- 若未来要做，最低门槛：①只做「规则过滤」（硬性条件，可解释）；②保留人工复核与拒绝通道；③记录筛选规则版本与命中原因；④做偏差自检。

### 8.3 电子签与背调

- 电子签涉及《电子签名法》「可靠电子签名」要件（身份核验、专有控制、篡改可发现），不是「上传 PDF 就算签」；国内厂商内置电子签[35][44]是产品+资质组合，B2 短期不具备。
- 背调涉及单独授权与第三方资质，Moka/北森以对接方式提供[35][43]。
- 结论：两项继续列入 §9.1「不做」，但需在验收话术中给出替代路径（附件回传、线下背调报告归档），避免被理解为「漏做」。

### 8.4 其他

- **权限**：面试官可见候选人 PII，需字段级脱敏（B2 已有）；`job_application` / `interview` / `offer` 均 `read_only`，写入口收敛在服务，降低越权改阶段风险[B2 §2.7]。
- **并发**：Offer 审批与需求审批回写用 `version` 乐观锁[B2 §2.2/§2.6]，与 Ashby「审批中锁定」同思路[19]。

## §9 资料缺口（未验证清单）

| # | 缺口 | 影响 | 建议核实方式 |
|---|---|---|---|
| G-1 | SAP 字段级对象模型、headcount 字段、需求类型 | §2 只能到流程级 | 采购 SAP 官方 Implementing Recruiting 文档或 Partner 账号 |
| G-2 | Greenhouse/Lever 是否原生有 planned/filled 与 evergreen | Q2 的「够不够用」只能给设计判断 | 官方 demo 或试用环境 |
| G-3 | Greenhouse 是否有「阶段停留时长」标准报表 | Q1 的 SLA 结论只依赖 Lever/Ashby | 报表文档或试用 |
| G-4 | Ashby 人才池、评分卡、Offer 版本 UI 细节 | 可能低估其人才池能力 | Ashby 官方帮助站其余条目 |
| G-5 | iCIMS 第一方工作流文档 | 仅作旁证，未进入建议依据 | iCIMS 官方帮助中心 |
| G-6 | 国内厂商淘汰原因模型与开放 API | 渠道/原因码建议基于通用实践 | 厂商 API 文档或实施顾问 |
| G-7 | 飞书超编校验的完整规则（需求类型分支细节） | B-07/B-08 的参数命名需再确认 | 飞书帮助中心该条目全文 |
| G-8 | 法规条文原文（PIPL 自动化决策条款、算法规定） | §8 只能给口径 | 国家法律法规数据库逐条核对 |

## §10 来源清单

> 可信度：A = 厂商官方帮助/开发者文档；B = 厂商产品页/宣传册/更新公告；C = 集成方或第三方综述（仅旁证）。标注「未验证」的内容不得直接引用为事实。

1. [A] Greenhouse Support — Application review stage：https://support.greenhouse.io/hc/en-us/articles/4401963991707-Application-review-stage
2. [A] Greenhouse Support — Stage transition rules overview：https://support.greenhouse.io/hc/en-us/articles/360053129752
3. [A] Greenhouse Support — Interviewer guide: How to use interview kits：https://support.greenhouse.io/hc/en-us/articles/115002226826-Interviewer-guide-How-to-use-interview-kits
4. [B] Greenhouse — What is an interview scorecard：https://www.greenhouse.com/resources/glossary/what-is-an-interview-scorecard
5. [A] Greenhouse Support — Use approvals in Greenhouse Recruiting with an HRIS：https://support.greenhouse.io/hc/en-us/articles/4405333836955-Use-approvals-in-Greenhouse-Recruiting-with-an-HRIS
6. [A] Greenhouse Support — CRM overview：https://support.greenhouse.io/hc/en-us/articles/360022793612-CRM-overview
7. [A] Greenhouse Support — Which report should I use：https://support.greenhouse.io/hc/en-us/articles/8837686136987-Which-report-should-I-use
8. [A] Greenhouse Support — Release Notes: September 2026：https://support.greenhouse.io/hc/en-us/articles/56448809129755-Release-Notes-September-2026
9. [A] Greenhouse Support — Gem integration（Dev Center Web Hooks）：https://support.greenhouse.io/hc/en-us/articles/360030684351-Gem-integration
10. [A] Lever Help — Understanding the structure of your candidate pipeline：https://help.lever.co/hc/en-us/articles/4412241543949
11. [A] Lever Help — Candidate profiles vs opportunities：https://help.lever.co/hc/en-us/articles/20087320573469-Understanding-the-difference-between-candidate-profiles-and-opportunities
12. [A] Lever Support — Archiving opportunities：https://lever-old.zendesk.com/hc/en-us/articles/204502125-Archiving-opportunities
13. [A] Lever Developer — Support（archive reasons / Hired）：https://hire.lever.co/developer/support
14. [A] Lever Help — Requesting offer approval：https://help.lever.co/hc/en-us/articles/20087357611549-Requesting-offer-approval
15. [A] Lever Help — Visual Insights: Offers dashboard：https://help.lever.co/hc/en-us/articles/20087364515229-Visual-Insights-Offers-dashboard
16. [A] Lever Help — Self Guided Implementation Plan（archive reasons）：https://help.lever.co/hc/en-us/articles/13144306179341-Self-Guided-Implementation-Plan
17. [B] Lever — Recruitment analytics / nurture 归因：https://www.lever.co/solutions/recruitment-analytics-software
18. [A] Ashby — Interview Plans：https://docs.ashbyhq.com/interview-plans
19. [A] Ashby — Offer Approvals：https://docs.ashbyhq.com/offer-approvals
20. [A] Ashby — Understanding Candidate Activity Statuses：https://docs.ashbyhq.com/understanding-candidate-activity-statuses
21. [A] Ashby — Automated Activities（不支持自动改阶段）：https://docs.ashbyhq.com/automated-activities
22. [A] Ashby — Conditional Activities：https://docs.ashbyhq.com/conditional-activities
23. [A] Ashby — Sequences：https://docs.ashbyhq.com/sequences
24. [B] Ashby — Scheduled Agents（阶段停留巡检）：https://www.ashbyhq.com/product-updates/scheduled-agents
25. [B] Ashby — Automated E-Sign Sends：https://www.ashbyhq.com/product-updates/automated-esig-sends
26. [A] Ashby Developer — Authentication / 权限表：https://developers.ashbyhq.com/docs/authentication
27. [B] Adobe Acrobat Sign for SAP SuccessFactors Recruiting（端到端流程）：https://helpx.adobe.com/sign/web/integrations/sap-successfactors/recruiting.html
28. [B] SAP SuccessFactors Recruiting 宣传册（中文 PDF）：https://d.dam.sap.com/x/4b4h92s/88975_SB_77829_enUS_zhCN.pdf
29. [B] SAP — SuccessFactors Recruiting, Applicant Screening：https://www.sap.com/products/hcm/successfactors-recruiting-applicant-screening.html
30. [B] SAP PRESS — SAP SuccessFactors Recruiting and Onboarding（目录）：https://www.sap-press.com/sap-successfactors-recruiting-and-onboarding_4290/toc/2482
31. [B] SmartRecruiters — Offer Management：https://www.smartrecruiters.com/recruiting-software/offer-management/
32. [C] SmartRecruiters 产品概览（背景阅读，未在正文单独引用）：https://smartrecruiters.software.informer.com/
33. [B] Workable — Features：https://www.workable.com/features
34. [B] Workable — Hiring Plan 指南（requisition 审批）：https://go.workable.com/hubfs/help_center_support/super_admin_getting_started_w_hiring_plan.pdf
35. [B] Moka — 招聘流程管理：https://www.mokahr.com/features/pipeline
36. [B] 飞书招聘 — 产品页：https://www.feishu.cn/paid/hire-new
37. [B] 飞书招聘 — 招聘流程管理：https://hire.feishu.cn/feature/rp
38. [B] 飞书招聘 — 人才库运营：https://hire.feishu.cn/feature/tp
39. [B] 飞书招聘 — 功能更新日志（超编校验）：https://www.feishu.cn/hc/zh-CN/articles/726329177535
40. [B] 飞书招聘 — 管理员及 HR 笔试操作手册：https://www.feishu.cn/hc/zh-CN/articles/070150189240
41. [B] 飞书招聘 — 客户案例 安必平（需求审批）：https://hire.feishu.cn/customers/lbp
42. [B] 飞书People — 客户案例 创客工场（招需仪表盘）：https://larkoffice.com/customers/makeblock
43. [B] 北森 — 招聘管理系统：https://www.beisen.com/product/recruitment/
44. [B] 北森 — AI 招聘系统（Offer 电子签/入职衔接）：https://www.beisen.com/res/2311.html
45. [B] 北森 — 一体化 HCM 全生命周期：https://www.beisen.com/res/2518.html
46. [B] 北森 — 入职协同（待入职档案/IT/行政/导师）：https://www.beisen.com/res/2602.html
47. [C] Hirezen — After the interview（Greenhouse 总体建议四档）：https://www.hirezen.io/interviews/after-the-interview
48. [C] ClickRuntime — Lever stage-change alert（Lever 阶段事件）：https://clickruntime.com/templates/stage-change-alert
49. [C] Statpit — Hiring process software 2026（SmartRecruiters requisition→offer）：https://statpit.com/best/hiring-process-software/
50. [C] Gaugius — Staff recruitment software（iCIMS 审批集中化，未验证）：https://gaugius.com/best/staff-recruitment-software/