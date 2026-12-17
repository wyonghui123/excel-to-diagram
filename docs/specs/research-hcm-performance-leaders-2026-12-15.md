# 绩效与目标管理头部产品扩展研究（SAP SuccessFactors / Lattice / Culture Amp / 15Five / Betterworks / Leapsome / 北森 / 飞书绩效）

> 日期：2026-12-15｜性质：**研究稿（扩展对标，验证与补强 B3 规格）**，不含 DDL / 接口签名
> 用途：在 Oracle Fusion / Workday 深研（[研究稿](research-hcm-performance-b3-2026-12-15.md)）与 [B3 实现规格](spec-hcm-performance-b3-2026-12-15.md) 基础上，补充头部专业厂商与国内头部产品的做法，校准我们的模型与优先级。
> 方法：官方帮助中心/产品文档与厂商官网优先；厂商营销页与客户案例标【厂商页/厂商文章】，仅作能力自述旁证；访问日期均为 2026-12-15。
> 范围：企业套件 1 家（SAP SuccessFactors）+ 国际持续绩效/OKR 专业厂商 5 家（Lattice、Culture Amp、15Five、Betterworks、Leapsome）+ 国内头部 2 家（北森、飞书绩效）；Oracle / Workday 已单独深研，不再重复。
> 非范围：定价、实施周期、客户满意度、合规认证；Cornerstone / UKG / 钉钉绩效等未深挖，列于 §10。

---

## §0 结论先行

1. **产品分三阵营，但对象骨架高度收敛**：① 企业 HCM 套件（SAP SuccessFactors、Oracle、Workday）：与技能档案、薪酬、人才盘点深度一体；② 国际专业厂商（Lattice、Culture Amp、15Five、Betterworks、Leapsome）：以「持续对话/Check-in + 目标/OKR + 评审 + 校准 + 1:1」体验和集成取胜；③ 国内头部（北森、飞书绩效）：强调「战略解码 + 多绩效模式合一 + 逐级校准 + 绩效面谈 + 与薪酬/晋升/盘点联动」。
2. **目标管理已是标配，且明确面向组织/团队/个人多层**：Leapsome 做 goal tree 与 company/team/individual goals；Culture Amp 2026 新增 cascading & weighted goals（进度自动汇总）；Betterworks 支持目标进度从 Jira/Asana/Salesforce/Google Sheets 自动同步；北森有 OGSMA 战略解码 + 目标全景地图；飞书明确「OKR 周期与绩效评估周期分离」。这直接验证我们「统一 `goal`（ORG/POSITION/EMPLOYEE）+ `parent_goal_id` 目标树 + 目标周期与评估周期解耦」的方向。
3. **评审形态从「固定自评+上级评」走向「可组合评审类型 + 模板/问题库」**：15Five 每个周期可任意组合 Self / Manager / Peer / Upward；北森支持 OKR / KPI / PBC / 项目制 / 双轨等 10+ 模式；飞书支持 KPI / PBC / OKR+绩效；Culture Amp 2026 新增试用期评审；Lattice 支持加权评分。**一期固定 section + 固定流程仍成立，但 schema 不应写死单一评估模式与评估人组合**（我们的 `section_type` 与 `rater_role` 枚举已留扩展位）。
4. **目标完成率 ≠ 绩效评级**：飞书客户案例明确采用「事后评估，围绕实际产出对组织的价值贡献而非预设目标完成率」；Culture Amp 主张把 evaluation 与 development feedback 分开；Lattice 校准只针对经理提交的评级。**我们「目标进度 `progress_pct` 独立事实 + 经理评级 + 校准后有效评级」的设计与头部一致**，不宜自动用目标完成度折算绩效分。
5. **校准的关键不是「改分按钮」，而是「双值 + 分组 + 校准阶段门禁」**：Lattice 校准组（participants / facilitators）、表格/盒子视图（可选 1–2 个校准问题、可只用一个轴）、拖动改档、预校准 vs 校准双值、批量接受经理评级、上下文面板（历史评审、笔记、标签）、结束校准阶段后才允许分享且员工只看到校准后结果、结果页可看前后对比；15Five 有 Calibrations + Talent Matrix + 锁定校准场次；飞书有自下而上逐级校准与异常提示；北森有校准排序与九宫格。**我们的 `calibration_placements`（原评级/校准后/原因）方向正确，但「校准组/参与者只读」「阶段结束门禁」「前后对比报表」「批量接受」值得进二期清单**。
6. **持续反馈/Check-in/1:1 是专业厂商的分水岭，且「评审参考面板」投入小、价值高**：15Five 把 High Fives、Wins & Challenges、历史 Check-in、历史评审、反馈、职业路径做成评审写作侧栏；Lattice 校准上下文面板展示历史评审包；Betterworks 把目标、对话、反馈、校准整合；Culture Amp 打通 360、目标与 1-on-1。**B3 一期不做 Check-in 是对的，但评审详情给经理返回「目标 + 自评 + 反馈 + 历史评审」只读参考束（reference bundle）成本低，建议作为 M1/M1.5 增项**。
7. **AI 已从「写作助手」走向「目标质量校验 + 评语生成 + 面谈支持 + 评估偏差提示」**：SAP 有 AI 洞察/写作/技能验证/情感分析/Joule/绩效准备智能体；15Five 有 AI 辅导洞察、Focus Briefs、AI-Assisted Reviews；Leapsome 有反馈草拟、多源总结、目标/OKR 建议；北森有 SMART 目标润色、四重目标校验、多源评语生成、面谈大纲/转写/质量分析；飞书有 360° 评估人「手松手紧」提示。**一期不做 AI 合理，但模型需保留结构化输入（目标、评分、评论、反馈）与审计轨迹；「360 松紧提示」可先用统计（评分均值/标准差/宽严系数）实现，不依赖大模型**。
8. **对 B3 的总体判断**：现有规格的主干（统一目标 + 周期/模板/评审 + 自评/上级/360 + 加权平均/手动覆盖 + 校准前后值 + 只读结果契约）与头部产品共识一致，不需要推翻；建议只在二期清单补充：校准组与参与者只读、前后对比报表、批量接受经理评级、评审参考束、私有经理评估（员工不可见字段）、目标自动进度集成、360 宽严提示、AI 辅助。
9. **不要照抄的点**：① 任意模板/问题库设计器（专业厂商强项，但 M1 成本高、收益滞后）；② 目标自动进度同步多系统（依赖外部连接器与治理）；③ 客户案例口径的「事后评估」不等于取消目标管理，飞书页面前后仍提供 OKR 管理；④ 厂商营销文中的 AI 效果（提效百分比、准确率）缺乏可复核口径，本稿未采纳为事实。

---

## §1 研究对象与证据等级

| 产品 | 阵营 | 主要取证来源 | 证据等级 |
|---|---|---|---|
| SAP SuccessFactors Performance & Goals | 企业 HCM 套件 | SAP 官网功能特性页、SAP Help「What's New」入口 | 厂商页（功能自述）+ 官方文档入口 |
| Lattice | 专业持续绩效 | Lattice Help Center：校准、盒子视图、校准组等（2026-09/10 更新） | **官方帮助文档（行为级）** |
| Culture Amp | 专业持续绩效 | Culture Amp 官网 Perform、2026 Q3 产品更新文章、产品服务计划 PDF | 厂商页/厂商文章 |
| 15Five | 专业持续绩效 | 15Five Help Center：Best-Self Review 功能总览（2026-11 更新） | **官方帮助文档（行为级）** |
| Betterworks | 专业 OKR/绩效 | Betterworks 官网产品页、Support 文章（Feedback NextGen） | 厂商页 + 官方支持文章 |
| Leapsome | 专业绩效/OKR | Leapsome 官网 Goals 产品页、Help Center 目标文章、llms.txt 能力摘要 | 厂商页 + 帮助中心 |
| 北森 Beisen | 国内一体化 HR SaaS | 北森官网绩效功能文章（2026-04/08） | 厂商文章（含自述市场数据，未作事实引用） |
| 飞书绩效 | 国内协同+绩效 | 飞书官网「飞书绩效」产品页、飞书 OKR+绩效一体化方案手册、飞书绩效操作手册 | 厂商页 + 官方手册 |

---

## §2 产品定位与能力地图

| 产品 | 定位/典型客户 | 目标管理 | 评审与评分 | 校准/人才盘点 | 持续反馈/1:1 | AI/集成亮点 |
|---|---|---|---|---|---|---|
| SAP SuccessFactors Performance & Goals | 中大型企业，SAP HCM 套件 | 战略目标管理、AI 生成/逐级分解目标、OKR、目标-绩效-薪酬联动、Joule 更新目标状态 | 技能导向评估、AI 写作支持、表单内技能验证、360 评价与情感分析、团队评分工具 | **校准**（绩效等级标准）、与人才/技能档案联动 | 持续指导与反馈（Joule / MS Teams）、活动与成果跟踪、AI 技能推断 | AI 绩效准备智能体、技能档案、与薪酬联动 |
| Lattice | 中大型成长型/科技企业 | 目标可带入评审（goals-enabled review template） | 评审周期、加权评分、题库、评审包（review packet） | **校准组 + 表格/盒子视图**、Talent Review 校准默认开启且不向员工展示分数 | 1:1、反馈、更新（May 2026 评审体验重构） | 评审与绩效管理一体化、校准规模化（列排序/分组过滤） |
| Culture Amp | 中大型企业（强于敬业度） | 目标（个人交付/个人发展/团队）、级联与加权目标、进度滚动汇总 | 自我反思、经理评、同级、向上、360 | **Calibrations**、Talent Review 工作流（第三方评述，官方页为主） | 360 反馈、1-on-1、持续反馈、公开表扬 | AI Coach、与敬业度调查联动 |
| 15Five | 中小企业到中型企业 | Objectives 贯穿 Check-in 与评审 | **周期可任意组合 Self/Manager/Peer/Upward**；问题模板；可选 Performance Ratings+（按公式+评分表从回答算评级）；可选能力评估、经理效能评估、**Private Manager Assessment（员工不可见）** | **Calibrations**（提交后按 Talent Matrix 校准）、**Talent Matrix 9-box**（绩效 × 潜力，来自校准后数据）、可 Hold/Lock 校准场次 | **每周 Check-in**、High Fives、Wins & Challenges；评审写作侧栏聚合 High Fives/Check-in/历史评审/反馈/职业路径 | AI 辅导洞察、Focus Briefs、AI-Assisted Reviews；结果不自动共享 |
| Betterworks | 中大型企业（OKR 起家） | OKR、目标对齐、对话与反馈、进度可从 Jira/Asana/Salesforce/Google Sheets 自动同步（厂商对比页） | 评审与反馈集成；Feedback NextGen：随时/请求反馈、360 反馈（年末）、向上反馈，模板分 Anytime/Scheduled | **Calibration**：连接目标、反馈、技能、历史做「现代校准」 | Conversations、1:1、反馈与认可 | 持续绩效使能、数据驱动校准、深度工作流集成 |
| Leapsome | 中型企业（一体化 People 平台） | 公司/团队/个人目标、Goal Tree 与依赖、自动化目标周期、Jira 联动、Goal Analytics、AI 目标建议 | 年度/360/试用期/项目制评审、模板、自动化、可定制能力框架、目标链接评审 | 评审与能力框架联动（校准细节本次未取官方页） | 反馈/评论、1:1、目标与评审打通 | Leapsome AI：反馈草稿、多源总结、OKR 建议 |
| 北森 Beisen | 国内中大型企业 | **OGSMA 战略解码**（目的-目标-策略-衡量标准-行动计划）、OKR/KPI/PBC/项目制/双轨 10+ 模式、目标全景地图、纵向穿透/横向协同、AI 目标润色与四重校验 | 多源评价（自评/同事环评/上级）、AI 评语生成、短板识别、多种算分规则、组织绩效与部门互评 | 校准排序、人才九宫格、360 环评、逐级校准 | 绩效面谈（AI 大纲/语音转写/结构化总结/质量分析/冲突库） | 与薪酬/晋升/盘点/PIP/培训联动，开放 API，对接 ERP/企微/钉钉/飞书 |
| 飞书绩效 | 国内中大型/先进团队 | 与飞书 OKR 打通；支持 KPI/PBC/OKR+绩效；OKR 周期与绩效周期按业务节奏分离（示例：季度 OKR + 半年绩效） | 自定义考核指标、重点工作总结；多种结果计算规则；360°（工作总结、OKR、自评、环评、文档/多维表格产出） | **自下而上逐级校准**、多维比较绝对产出、异常提示、盘点融入每次校准 | 深度打通飞书（任务催办、移动端、文档） | 360 评估人「手松手紧」提示、飞书生态 |

---

## §3 目标管理：头部产品的共识与差异

### 3.1 共识

1. **多层级主体 + 对齐树**：Leapsome 明确 company / team / individual 目标与 Goal Tree（含依赖关系）；Culture Amp 2026 Q3 新增「Cascading Goals」，目标进度自动向上汇总；北森「目标全景地图 + 纵向穿透 + 横向协同」；飞书与飞书 OKR 打通。对应我们 `goal.owner_type ∈ {ORG, POSITION, EMPLOYEE}` + `parent_goal_id`。
2. **目标周期独立于评估周期**：飞书 OKR+绩效方案手册明确「目标管理周期」按业务节奏设定（长期年度 + 短期双月/季度），「绩效评估周期」按业绩核算与激励周期设定（示例：季度 OKR + 半年绩效）；Leapsome 有自动化 goal cycles；我们的 `period_start/period_end` 解耦方案由此得到额外验证。
3. **目标类型区分绩效与发展**：Leapsome 区分 performance goal 与 development goal；Culture Amp 目标类型含 Individual Delivery / Individual Development / Group；对应我们 `goal_type` 的 `PERFORMANCE / DEVELOPMENT`（另有 `STRATEGIC / OPERATIONAL` 覆盖组织目标）。
4. **目标需可量化、可追踪**：Betterworks/Leapsome/Culture Amp 均有 Target/进度/权重；北森强调 SMART；对应我们 `metric/target/current/unit/progress_pct/weight`。
5. **目标与评审/薪酬联动，但不等于直接换算**：SAP 强调目标-绩效-薪酬三者联动；Leapsome/Culture Amp 把目标链接到评审；但飞书客户案例明确「事后评估看实际产出对组织价值贡献，而不是预设目标完成率」，说明目标进度是输入而非唯一分数。

### 3.2 差异与取舍

| 能力 | 头部做法 | 对 B3 的取舍 |
|---|---|---|
| AI 目标生成/拆解/SMART 校验 | SAP AI 生成并逐级分解目标；北森 AI 润色 + 四重校验；Leapsome AI 生成 OKR/Key Results | 二期：先保证目标字段结构化，未来接 AI 只做辅助建议与校验提示，不自动改目标 |
| 战略解码框架 | 北森 OGSMA（目的/目标/策略/衡量标准/行动计划）+ 战略地图；SAP 战略目标逐级分解 | 不在 B3 一期做战略管理；但 `goal.parent_goal_id` + `goal_type=STRATEGIC` 已能承载公司→部门目标，战略地图作为后续视图 |
| 目标自动进度 | Betterworks 从 Jira/Asana/Salesforce/Google Sheets 同步；Leapsome Jira 联动；Culture Amp 级联进度汇总 | M1 保持 `progress_pct` 手工单一事实（D21）；外部自动同步、子目标汇总进入二期，且需先定义汇总口径 |
| 目标多上级对齐/依赖 | Leapsome Goal Tree 展示依赖关系；北森横向协同 | 一期单亲 `parent_goal_id` 足够；多依赖关系二期评估 `goal_alignment` / 依赖表 |
| 多理论模式并存 | 北森 OKR/KPI/PBC/项目制/双轨 10+；飞书 KPI/PBC/OKR+绩效 | 我们 `goal_type` + `GOAL` 分区可承载 KPI/OKR 目标项；PBC 的「个人业务承诺」可作为目标模板/分类二期扩展，不需要新表 |
| 目标公开透明 | Leapsome Goal Tree 面向公司可视；北森目标全景地图 | 我们 `visibility ∈ {PRIVATE, ORG_TREE, COMPANY}` 已覆盖，二期补目标树可视化视图 |

---

## §4 评审周期、评审类型与评分

### 4.1 评审类型与周期配置

- **15Five**：一个 review cycle 由 participants、review types、timeline、question templates 组成；每个 cycle 至少 1 种评审类型，可任意组合 Self / Manager / Peer / Upward；周期可手工发起，也可通过 Lifecycle Reviews 自动运行；结果不会在周期结束时自动共享，需显式分享【官方文档】[15Five 功能总览]。
- **Culture Amp**：评审含自我反思、经理评价、同级反馈、向上反馈，以及 360 反馈；2026 Q3 新增试用期评审（probation reviews）、级联加权目标与 AI Coach 扩展【厂商文章】。
- **Leapsome**：支持年度评审、360 评审、试用期评审、项目制评审，模板、自动化、自定义能力框架【厂商页/能力摘要】。
- **北森**：支持 OKR/KPI/PBC/项目制/双轨等 10+ 绩效模式，可在同一系统为不同人群配置不同方案；绩效评价整合自评、同事环评、上级评价多源数据，支持多种算分规则【厂商文章】。
- **飞书绩效**：支持 KPI、PBC、OKR+绩效评估；360° 信息输入含工作总结、OKR、自评、360 环评，并可嵌入飞书文档/多维表格展示实际产出；支持多种结果计算规则【厂商页/操作手册】。

**对 B3 的验证**：M1 固定顺序「自评→经理→（可选）360→（可选）审批→共享→确认」覆盖主流闭环；但 `performance_review_participants.role_code` 已有 PEER / MENTOR / CUSTOMER / MATRIX_MANAGER，若二期要支持「向上评价」，只需扩枚举与权限，不需改表结构；评审类型（Review Type）模板级配置二期可加，不影响现有表。

### 4.2 表单、问题模板与算分

| 产品 | 表单/问题组织 | 评分/计算 |
|---|---|---|
| Lattice | 题库（Question Bank）+ 评审模板；支持加权评分（Weighted Scores） | 加权总分、校准评分、过往加权分排序（2026 更新） |
| 15Five | 问题模板（预置/自定义）+ 分区（如 Competency Assessment、Manager Effectiveness Assessment、Private Manager Assessment） | 可选 Performance Ratings+：需先配置 rating formula + rubric，依据评审回答计算绩效评级；也可只用普通评级/校准 |
| Culture Amp | 评审模板 + 360 问题 + 目标链接 | 目标可加权；校准 |
| Leapsome | 评审模板 + 可定制能力框架 | 目标链接评审；能力框架评分 |
| 北森 | 多源评价整合，自动生成结构化评语（工作表现/优势/待改进/成长建议） | 灵活算分；组织绩效与部门互评 |
| 飞书绩效 | 自定义考核指标、重点工作总结；360 内容源聚合 | 多种结果计算规则、一键导出 |
| SAP SuccessFactors | 技能导向评估表单、表单内技能验证、360 评价 | 技能/能力评分、团队评分工具、校准 |

**启示**：
1. 头部产品的「评分」比我们 M1 更灵活：**问题答案驱动评级（15Five Ratings+ formula、飞书多种计算规则、北森灵活算分）** 是进阶能力；M1 我们采用「经理对 item 选量表档 + 模板权重算总体分 + 手动覆盖」保持可解释与可测试，符合「先闭环后灵活」。
2. **员工不可见的经理专填区**（15Five Private Manager Assessment：晋升准备度、薪酬资格、未来导向问题）在头部产品有明确位置；我们的模板分区目前只有 `is_visible_to_employee`，可后续增加「经理私有分区/字段」或在 SUMMARY 上加 visibility=MANAGER_ONLY，为人才盘点铺路（二期）。
3. **评审参考信息**被 15Five 产品化（High Fives、Check-in、历史评审、反馈、职业路径侧栏）且 Lattice 在校准上下文面板展示历史评审包与笔记/标签；这提示「评审不是孤立表单，而是聚合视图」。

---

## §5 校准、九宫格与人才盘点

### 5.1 Lattice（行为级官方文档最清晰）

- **校准对象**：校准只针对经理提交的评级（ratings submitted by managers）；校准问题可包括能力/技能类 rating questions；步骤：经理模板加评分问题 → 评审周期加 Calibration（Talent reviews 默认含校准）→ 建校准组并分享数据给 participants/facilitators → 在表格或盒子视图改分（可 CSV 批量）→ 结束校准阶段 → 经理才能定稿并分享评审包【官方帮助】。
- **前后值与可见性**：若评级被校准，员工只看到校准后的评级，看不到校准前经理给的分；管理员在 Results 页可看校准前后对比；若未校准，员工看到经理提交的评分；Talent review 永远不向员工分享分数【官方帮助】。
- **队列/盒子视图**：可选最多 2 个校准问题作为 x/y 轴（也可一个轴选 None）；按预校准分自动落位；拖动改档后实时更新校准分；可自定义盒子标签；支持按经理/部门/标签/校准组/预校准/校准后评分/晋升提名筛选；上下文面板展示预校准/校准分、当前与历史评审包、笔记、标签；支持批量 Accept Manager Ratings；盒子视图人数超过 250 时，分布百分比仅基于视图内 250 人计算【官方帮助】。
- **权限**：super admin、calibration admin、group facilitator 可改分；group participants 只可见；Indirect/未分组不可见由校准组控制【官方帮助】。
- **校准规模**：2026 年 5 月产品更新增强了校准表格的列宽/排序/分组过滤、按 past weighted score 排序、组内分组名编辑【厂商文章】。

### 5.2 15Five

- 评审提交后，管理员可发起 **Calibrations**，在 **Talent Matrix（9-box）** 上按绩效与潜力两个维度校准；Talent Matrix 的绩效/潜力来自校准后的评审数据；校准场次可 Hold 与 Lock；可选 Performance Ratings+ 公式/评分表先算初始评级再校准【官方文档】。
- 另有可选能力评估、经理效能评估（MEI）、Private Manager Assessment（员工不可见，聚焦晋升准备度/薪酬资格）供盘点参考【官方文档】。

### 5.3 其他

- **Betterworks**：强调「现代校准」——把目标、反馈、技能与历史（实时信号）带进校准决策，而不是只在校准季用过期数据；支持校准（官网产品页/文章）【厂商页/文章】。
- **飞书绩效**：自下而上逐级校准，多维度比较绝对产出；校准中自动提示异常细节；人才盘点融入每一次评估与校准；360 评估人显示「手松手紧」提示以提升可信度【厂商页/方案手册】。
- **北森**：年度考核闭环含校准排序、面谈反馈、结果应用；绩效数据进入人才九宫格；AI 辅助评语与面谈【厂商文章】。
- **SAP SuccessFactors**：校准用于确定绩效等级标准、提升人才决策客观性与公平性；与技能档案、薪酬、人才盘点联动；AI 情感分析辅助 360 评价内容【厂商页】。
- **Culture Amp**：官方定位 Reviews & calibrations 并强调公平可信；校准会议为最佳实践（官方博客）【厂商页/博客】。

### 5.4 对 B3 校准设计的校准

| 头部做法 | 我们现状（spec v1.0） | 建议 |
|---|---|---|
| 预校准 vs 校准双值、管理员前后对比 | `original_level_id` / `calibrated_level_id` / `reason` 已具备；有效评级 `COALESCE`；员工只展示有效评级 | 已对齐；二期补「校准前后分布对比报表」接口/页面 |
| 校准组（范围）+ facilitator / participant 权限区分 | 已有 `scope_org_id` + `facilitator_user_id` + `calibration_session:manage/read` | 二期增加 `calibration_group` / 参与者只读角色；一期可用 scope_org_id + read 权限满足小范围 |
| 校准阶段门禁：未结束校准不能分享 | 我们允许 manager 提交后进入 `SHARED`，校准在旁路进行 | **值得评估**：M1 可在周期开启「需校准」标志时，将经理提交后置 `PENDING_CALIBRATION` 状态，校准场次提交后再放行 `SHARED`；或保持旁路但在共享前检查「最近校准场次状态」 |
| 批量接受经理评级、校准上下文笔记/标签 | 未做（placement 只有 reason） | 二期：`bulk_accept` 动作、placement 增 `notes` / `tags`（或复用平台备注/标签能力） |
| 360 宽严提示 | 未做 | 二期可先用统计实现：给每位评估人显示其均分相对同组/全体的偏离提示（不展示他人明细） |
| 9-box（绩效 × 潜力） | 一期仅绩效 3 档看板，`PERFORMANCE_POTENTIAL` 预留 | 维持一期范围；二期补潜力评估字段（可参考 15Five/飞书把潜力与晋升准备度分开） |

---

## §6 持续反馈、Check-in、1:1 与评审参考信息

- **15Five**：Check-in 是核心高频入口（每周），评审写作侧栏聚合 High Fives、Wins & Challenges、历史 Check-in、历史评审、反馈、职业路径；结果不自动共享，可显式分享；支持 Lifecycle Reviews 自动周期【官方文档】。
- **Lattice**：1:1、反馈、评审、校准一体；校准上下文面板可查看当前与历史评审包、笔记与标签【官方帮助】。
- **Culture Amp**：360 反馈、目标、1-on-1 与评审构成 Perform 套件；持续反馈与教练资源【厂商页】。
- **Betterworks**：Conversations、1:1、Feedback & Recognition、OKR 进度与工作系统集成【厂商页】。
- **Leapsome**：Goals + Reviews + Competencies + 1:1 + Feedback，目标评论/协作者反馈【厂商页】。
- **北森**：绩效面谈模块化（准备-执行-总结-复盘），AI 面谈大纲、冲突库、语音转写、结构化总结、质量分析；明确「双方知情同意、记录可随时删除」的隐私口径【厂商文章】；与 PIP、培训联动【厂商文章】。
- **飞书绩效**：360 环评处显示评估人宽严提示；深度集成飞书任务催办与移动端填写；OKR 文档与多维表格作为产出证据【厂商页】。

**对 B3 的建议**：
1. M1 保持评审内 360 + 简单 anytime 反馈（不匿名）即可，Check-in/1:1/高频打卡属独立产品线，不与 B3 一期抢范围。
2. **低成本高价值增项**：评审详情对经理/员工返回「参考束」（只读）：员工周期内目标快照、自评摘要、收到的公开反馈、上一周期已完成评审摘要（若有）；可直接复用现有表查询，无需新对象；对 HR/经理能省去手工拼信息。
3. 面谈/Check-in 记录、私密经理评估、讨论区等放在二期，且要设计隐私边界（参考北森的知情同意与可删除口径）。

---

## §7 AI 能力与集成趋势

| 产品 | AI 能力（厂商自述） | 集成/生态 |
|---|---|---|
| SAP SuccessFactors | AI 生成/拆解目标、Joule 更新目标状态、AI 写作支持、表单内技能验证、360 情感分析、AI 技能推断、绩效准备智能体 | Joule、Microsoft Teams、SAP 薪酬/技能档案/人才模块 |
| 15Five | AI 辅导洞察、Focus Briefs、AI-Assisted Reviews（基于评审/Check-in 数据） | 与 Check-in、High Fives、Talent Matrix 数据打通 |
| Leapsome | 反馈草拟/润色、多源输入总结、目标/OKR 与 Key Results 建议、经理支持问答 | Jira、Slack、Teams、HRIS（Personio/BambooHR 等） |
| Betterworks | 生成式 AI 辅助草拟/优化 OKR | Jira/Asana/Salesforce/Google Sheets 目标进度同步（厂商对比页） |
| 北森 | AI 目标润色（SMART）、四重目标校验、多源评语生成、短板识别、面谈大纲/语音转写/总结/质量分析 | 与薪酬/晋升/盘点/PIP/培训联动，开放 API，对接 ERP/企微/钉钉/飞书 |
| 飞书绩效 | 360 评估人「手松手紧」提示；与飞书文档/多维表格产出结合 | 飞书套件、飞书 OKR |
| Lattice / Culture Amp | Culture Amp：AI Coach（2026 扩展）；Lattice：评审与校准体验优化 | 评审/目标/反馈/1:1/敬业度一体 |

**判断**：
1. 头部 AI 集中在三类：**写作/总结**（评语、反馈、面谈总结）、**质量校验**（SMART、目标对齐、宽严提示）、**决策辅助**（绩效准备智能体、辅导洞察）。共同前提是**结构化数据 + 权限隔离**（AI 不能越权读取私密内容）。
2. M1 不做 AI 的决策保持不变；但规格中「评分、评论、反馈、目标、校准原因」都是结构化字段，已为后续 AI 与统计分析留好基础。
3. 若二期做 AI，优先顺序建议：评审参考聚合与评语草拟（低风险）→ 360/评分宽严统计提示（可规则/统计实现）→ 目标 SMART 校验（需人工确认，不自动改目标）→ 面谈记录与总结（涉及隐私与合规，放最后）。

---

## §8 对 B3 规格的影响与建议

### 8.1 已验证的设计（无需改动）

| B3 设计 | 头部印证 |
|---|---|
| 统一 `goal`（ORG/POSITION/EMPLOYEE）+ `parent_goal_id` | Leapsome Goal Tree、Culture Amp 级联目标、北森目标全景地图、飞书 OKR 一体 |
| 目标周期独立于评估周期 | 飞书方案手册明确双周期分离；Leapsome 自动目标周期 |
| 固定 section（GOAL/COMPETENCY/SUMMARY）+ 模板权重 | Lattice 题库/模板、15Five 问题模板、SAP 技能导向评估表单（复杂化非一期必需） |
| 只计经理评级，自评/360 不作总体分 | Lattice 校准只针对经理评级；15Five 多源评审但绩效评级由公式/规则决定 |
| 校准保留原评级/校准后评级/原因，员工只看有效评级 | Lattice 预校准 vs 校准、员工只看校准后、管理员看前后对比 |
| 反馈不匿名（一期）+ 可见性三档 | 15Five/Lattice 有匿名或私密反馈（进阶能力）；一期简化不违背主干 |
| 结果不自动共享、需员工确认 | 15Five 结果不自动共享、需显式分享；我们 `SHARED → COMPLETED` |

### 8.2 建议纳入 B3 二期（按性价比排序）

| 优先级 | 增项 | 说明 / 落点（不改变现有表语义） |
|---|---|---|
| P1 | **评审参考束（Reference Bundle）** | 复用查询：目标 items、自评评分/评论、公开反馈、上一周期已完成评审摘要；`GET /performance/reviews/{id}` 增加只读 `reference` 区块；权限随评审裁剪 |
| P1 | **校准前后对比报表** | 基于 `calibration_placements` 聚合：按组织/经理/档位展示预校准 vs 校准分布、改档率；无需新表 |
| P1 | **校准阶段门禁（可选开关）** | `performance_cycles` 增 `is_calibration_required`（或模板开关）：需校准时经理提交进入 `PENDING_CALIBRATION`，校准场次提交后才允许 `SHARED`；需同步改状态机与测试 |
| P2 | **校准组与参与者只读角色** | `calibration_sessions` 的 `scope_org_id` 升级为校准组（或新表 `calibration_groups` + `calibration_group_members`）；participants 只读、facilitators 可改；一期可先用 scope_org_id + read 权限 |
| P2 | **批量接受经理评级 / 校准笔记标签** | placement `bulk_accept` 动作；`notes` 复用平台备注或 placement 加字段；标签复用平台标签能力 |
| P2 | **360 宽严统计提示** | 统计评估人评分均值偏离（同组/全体），不暴露他人明细；可纯规则实现 |
| P2 | **Private Manager Assessment / 经理私有分区** | 模板 section 增 `visibility=MANAGER_ONLY`（或独立 section type PMA），用于晋升准备度/薪酬资格；为人才盘点准备 |
| P3 | **目标自动进度 / 多系统同步** | 需外部连接器与汇总口径；先定义子目标汇总与外部指标映射 |
| P3 | **多评估模式模板（OKR/KPI/PBC 组合、向上评价）** | 扩 `rater_role`/`role_code` 枚举与模板类型；不新建主表 |
| P3 | **AI 辅助** | 评语/反馈草拟、目标 SMART 校验、面谈总结；必须保留人工确认与数据权限边界 |

### 8.3 不建议引入（M1 及近期）

- 任意问题库/模板设计器、答案驱动评级公式（15Five Ratings+ / 飞书多算分规则）：先积累模板与评分数据，再评估是否值得配置复杂度。
- 多系统目标自动同步 / 目标依赖图（Betterworks / Leapsome）：一期以手工进度 + 单亲目标树保持可解释，避免集成与口径治理成本。
- 面谈录音/转写（北森）：涉及隐私合规与第三方能力，非 HCM B3 核心。
- 9-box 潜力轴与人才盘点会议：留二期，等 `calibration` 与评审数据稳定后再扩展 `axis_mode=PERFORMANCE_POTENTIAL`。

---

## §9 对产品后续演进的启示（简要）

1. **定位**：B3 先做「可审计、可配置有限、与 HCM 主数据一体」的绩效底座；差异化不在模板 designer，而在「目标树 + 评审闭环 + 校准留痕 + 与任职/技能/薪酬的只读契约」。
2. **体验**：评审页面应聚合上下文（目标、反馈、历史）而非孤立表单；校准页面应同时提供「表格 + 分组看板」两种视图与前后值对比。
3. **治理**：校准与分享的阶段门禁、员工只看校准后结果、机密数据分域，是头部产品在公平性与隐私上的共同底线。
4. **AI 路线**：先结构化、后统计、再 AI；不要在数据模型未稳定时引入不可解释的算分或黑箱建议。

---

## §10 来源清单与未验证项

### 10.1 来源（访问日期 2026-12-15）

**SAP SuccessFactors**
1. [SAP SuccessFactors Performance & Goals 功能特性（中文官网，厂商页）](https://www.sap.cn/products/hcm/performance-goals/features.html)
2. [SAP Help — Performance & Goals What's New 入口](https://help.sap.com/whats-new/8fcf4960eea24f78b1d7613da406a885?Application_Component=Performance%20%26%20Goals)

**Lattice（官方帮助中心）**
3. [Calibration in Review Cycles（Updated 2026-10-15）](https://help.lattice.com/en-us/articles/15178877-calibration-in-review-cycles)
4. [Calibrate Ratings Using the Box View（Updated 2026-09-01）](https://help.lattice.com/en-us/articles/15179275-calibrate-ratings-using-the-box-view)
5. [Calibrate Ratings in a Review Cycle](https://help.lattice.com/en-us/articles/15178977-calibrate-ratings-in-a-review-cycle)
6. [Evaluate Employees on Their Goals in a Review Cycle](https://help.lattice.com/en-us/articles/15179264-evaluate-employees-on-their-goals-in-a-review-cycle)
7. [Calibrate Ratings in a Talent Review](https://help.lattice.com/en-us/articles/15179106-calibrate-ratings-in-a-talent-review)
8. [Lattice May 2026 Product Updates（厂商文章）](https://lattice.com/blog/may-2026-product-updates)

**Culture Amp**
9. [Culture Amp — Perform / Continuous Feedback（厂商页）](https://www.cultureamp.com/platform/perform/employee-feedback-software)
10. [What's new in Perform: Connecting strategy with real results（2026 Q3，厂商文章）](https://www.cultureamp.com/blog/whats-new-perform-2026-q3)
11. [Culture Amp Enterprise Plan — Perform Only 产品服务计划（PDF，厂商资料）](https://cultureampcom-production-488117387746-files.s3.us-west-2.amazonaws.com/uploads/before-march-2-2025/Culture+Amp+-+Product+and+Services+Plan+-+Enterprise+-+Perform+Only.pdf)
12. [Culture Amp — 360° Feedback Platform（厂商页）](https://www.cultureamp.com/p/360-feedback-platform)

**15Five（官方帮助中心）**
13. [Performance Reviews (Best-Self Review®) — Feature Overview（Updated 2026-11-10）](https://success.15five.com/hc/en-us/articles/50988223708443-Performance-Reviews-Best-Self-Review-Feature-Overview)
14. [15Five for employees — feature overview](https://success.15five.com/hc/en-us/articles/50988567742747-15Five-for-employees-feature-overview)
15. [Write or edit a manager review](https://success.15five.com/hc/en-us/articles/360006576692-Write-or-edit-a-manager-review)

**Betterworks**
16. [Betterworks Performance Management Software（厂商页）](https://www.betterworks.com/product/performance-management-software/)
17. [Betterworks Goal Setting & OKR Software（厂商页）](https://www.betterworks.com/product/okr-software)
18. [Configuring & Managing Feedback (NextGen)（官方 Support）](https://support.betterworks.com/hc/en-us/articles/42450595929229-Configuring-Managing-Feedback-NextGen)
19. [Modern Calibration: How to Make People Decisions...（厂商文章）](https://www.betterworks.com/magazine/modern-calibration-how-to-make-people-decisions-that-are-faster-fairer-and-more-defensible)

**Leapsome**
20. [Leapsome — Goals and OKRs（厂商页）](https://www.leapsome.com/product/goals-and-okrs)
21. [Leapsome — Creating a new goal / OKR（官方帮助）](https://leapsome.zendesk.com/hc/en-us/articles/115003558313-Creating-a-new-goal-OKR)
22. [Leapsome 产品能力摘要（llms.txt，厂商站点）](https://www.leapsome.com/llms.txt)

**北森 Beisen**
23. [北森绩效管理系统功能详解：从目标到面谈的全链路能力（2026-08-07，厂商文章）](https://www.beisen.com/res/3065.html)
24. [年度考核季忙翻天？北森绩效管理帮你省时又省力（2026-04-24，厂商文章）](https://www.beisen.com/res/2477.html)

**飞书绩效**
25. [飞书绩效产品页（厂商页）](https://www.feishu.cn/product/performance?from=website_index)
26. [飞书「OKR + 绩效」一体化解决方案手册（PDF，厂商资料）](https://sf3-cn.feishucdn.com/obj/hera-cn/file/7002198078451089410/d3654881-21ea-4e58-98c5-5f62cd51f4d3/%E9%A3%9E%E4%B9%A6%E2%80%9COKR+%E7%BB%A9%E6%95%88%E2%80%9D%E4%B8%80%E4%BD%93%E5%8C%96%E8%A7%A3%E5%86%B3%E6%96%B9%E6%A1%88%E6%89%8B%E5%86%8C.pdf)
27. [飞书绩效操作手册（飞书云文档）](https://bytedance.larkoffice.com/docx/TmlRdu69vogYcAxwn2rcClkvnte)

### 10.2 未验证 / 本次未覆盖

1. **SAP SuccessFactors 后台配置细节**：本次仅取官网功能特性页与 What's New 入口，未逐篇检索 SAP Help Portal 的校准/9-box/连续绩效管理配置步骤；具体字段与限制需写 spec 前再复核【未验证】。
2. **Leapsome 校准能力细节**：官网 llms.txt 提到 Reviews/Calibration 概念但本次未取得校准官方帮助页，未将其校准细节纳入对比结论【未验证】。
3. **Betterworks 校准界面行为细节**：有产品页与校准文章，但校准配置/前后值/权限细节未取得官方支持文档，仅作能力方向旁证【未验证】。
4. **Culture Amp 校准产品行为**：官方产品页与产品计划提及 Calibrations，但本次未取得校准操作帮助文档（仅厂商博客/第三方评述），具体机制待复核【未验证】。
5. **未覆盖产品**：Cornerstone OnDemand、UKG、钉钉绩效、Moka People、薪人薪事等本次未深挖；Oracle Fusion 与 Workday 已在主研究稿覆盖，本稿未重复引用其细节。
6. **厂商营销数据**：北森文章中的客户规模、市场排名等自述未作为事实引用；飞书客户案例的「事后评估」仅为客户实践描述，不等同于产品缺省配置。
7. **AI 能力成熟度**：各厂商 AI 功能多为营销页自述，实际可用范围、加购条件、数据驻留与合规限制未验证。
