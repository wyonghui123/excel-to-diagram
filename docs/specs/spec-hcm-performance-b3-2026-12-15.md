# HCM B3 绩效与目标（Performance & Goals）实现规格

> 版本：v1.2 · 2026-12-15｜性质：**实现规格（对象 / 权限 / 状态机 / 服务与验收）**
> 对标依据：[Oracle Fusion / Workday 绩效模块对标研究](research-hcm-performance-b3-2026-12-15.md)、[头部产品扩展研究](research-hcm-performance-leaders-2026-12-15.md)、[AI 原生组织趋势研究](research-hcm-ai-native-performance-2026-12-15.md)
> v1.1 细化：追加 D25–D38 实现裁决（不改变 D01–D24 与 13 张表结构）；新增 [§13 对象关系细化](#13-对象关系细化)、[§14 端到端流程细化](#14-端到端流程细化)、[§15 业务逻辑与判定算法](#15-业务逻辑与判定算法)、[§16 边界场景与错误码矩阵](#16-边界场景与错误码矩阵)。
> v1.2 落码口径：新增 [§17 单一事实与元数据模型驱动落码细化](#17-单一事实与元数据模型驱动落码细化)；审视结论与 D1–D16/S1–S8/M1–M10 见 [decision-hcm-performance-model-2026-12-15.md](decision-hcm-performance-model-2026-12-15.md)。
> 上游：[HCM 路线图](roadmap-hcm-2026-12-10.md) B3、[人员资质与技能](spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md)、[供应商生命周期对象模型](spec-supplier-lifecycle-object-model-2026-12-03.md)（仅确认评估原语复用边界）
> 定位：落地「组织/岗位/员工统一目标 + 员工绩效评审 + 评级校准 + 反馈」最小闭环（M1），复用平台 `skills`、`task`、`employee_data_scope`、附件/通知/审计、员工自助门户。
> 非范围：薪税计算、薪酬矩阵、继任/人才盘点会议、Learning、AI 写作助手、任意问卷/模板设计器、供应商绩效评估实现。

---

## §0 决策摘要（实现契约）

| # | 决策 | 结论 |
|---|---|---|
| D01 | 目标对象 | 统一 `goal`，`owner_type ∈ {ORG, POSITION, EMPLOYEE}`；**不建** `performance_goal` / `goal_plan`；企业级目标=根组织/法人节点（`owner_type=ORG`） |
| D02 | 目标周期 | 目标用 `period_start / period_end`，**不绑定** `performance_cycle`；评审按员工 + 周期日期 + 状态拉取目标快照 |
| D03 | 目标对齐 | 一期单亲树 `parent_goal_id`；禁止自引用/成环；多上级对齐 `goal_alignment` 二期 |
| D04 | 目标可见性与级联 | `visibility ∈ {PRIVATE, ORG_TREE, COMPANY}`；级联=`source_type=CASCADE` + `source_goal_id` 复制，**不联动更新** |
| D05 | 目标锁定 | 目标被评审项引用（生成评审 items 即锁定）后，锁定定义字段（标题/类型/目标值/权重/周期/归属/父目标）；仍可更新 `progress_pct/current_value/status` |
| D06 | 目标库 | 一期不做 `goal_library_item`；二期扩展 |
| D07 | 周期与模板 | 一个 `performance_cycle` 绑定一个 `performance_template`（`cycle.template_id`）；多模板映射二期 |
| D08 | 模板分区 | 固定 `section_type ∈ {GOAL, COMPETENCY, SUMMARY}`，每种最多 1 个；至少 1 个非 SUMMARY 分区 + 恰好 1 个 SUMMARY；问卷/题库二期 |
| D09 | 计分方式 | `calc_method ∈ {WEIGHTED_AVERAGE, MANUAL}`；**只计 MANAGER 评级**，SELF / PARTICIPANT 仅参考；SUM / Band / Fast Formula 二期 |
| D10 | 权重 | 模板启用时非 SUMMARY 分区权重合计=100（±0.01）；item 权重相对归一化（不要求合计 100），均须 >0 |
| D11 | 评级映射 | 总体分保留 2 位小数（四舍五入）→ 取 `rating_scale_levels.score` 最近档，等距取低档；同时存 `calculated_score / overall_score / rating_level_id` |
| D12 | 手动覆盖 | `performance_review:override_score` 权限；必填 `override_reason`；保留 `calculated_score`，覆盖写 `overall_score / rating_level_id` |
| D13 | 校准 | 一期 `axis_mode=PERFORMANCE`：按 `rating_scale_levels.band_code`（LOW/MID/HIGH）三档看板；`PERFORMANCE_POTENTIAL` 字段预留、打开时拒绝；提交写 `calibrated_level_id`，**不改** `rating_level_id`；有效评级=`COALESCE(calibrated_level_id, rating_level_id)` |
| D14 | 评审流程 | 固定 8 状态：`DRAFT → SELF_EVAL → MANAGER_EVAL → PARTICIPANT_FEEDBACK? → PENDING_APPROVAL? → SHARED → COMPLETED`；审批开关按模板；不建任意流程设计器 |
| D15 | 360 参与者 | 仅经理在 `MANAGER_EVAL` 阶段添加（`is_participant_enabled=1` 时）；参与者只看自己的项；不可增删 item |
| D16 | 反馈模型 | 一期**不匿名**，`provider_employee_id` 必填；`feedback_type ∈ {ANYTIME, REQUESTED, REVIEW}`；`visibility ∈ {PUBLIC, MANAGER_ONLY, CONFIDENTIAL}`；Check-in 二期 |
| D17 | 权限与范围 | 员工=本人、经理=直属/间接下属、HR=数据范围、参与者=仅被邀评审、校准=独立权限；实现复用 `employee_data_scope` 与组织成员投影 |
| D18 | 中途调岗 | 创建评审时快照 `manager_employee_id / assignment_id / org_id / position_id`；HR 用 `transfer_manager` 显式转移；不做多数时间自动判定 |
| D19 | 重开与取消 | 取消→`CANCELLED`；重开→`MANAGER_EVAL`（清 `completed_at`、清空 `calibrated_level_id`，保留 `calculated_score/overall_score/rating_level_id` 与 placement 历史，写审计）；均需原因 |
| D20 | 能力项 | 复用 `skills` / `skill_requirement`；按员工任职/岗位/组织匹配自动带入；**不回写** `person_skill.level` |
| D21 | 目标进度 | `progress_pct`（0–100，手工维护）是唯一进度事实；`current_value` 仅描述性实际值；不做自动进度公式 |
| D22 | 编号 | `GOAL`（目标）、`PR`（评审）、`CAL`（校准场次）三个号段；分别匹配 `^GOAL-[0-9]+$`、`^PR-[0-9]+$`、`^CAL-[0-9]+$` |
| D23 | 结果消费 | 下游只读 `COMPLETED` 评审：`employee_id, cycle_id, overall_score, effective_level_id, calibrated_level_id, rating_level_id, completed_at`；周期关闭后结果不可改（重开除外） |
| D24 | 迁移与测试 | 新建 13 表 → `v577__hcm_performance_metadata.py`；如需拆种子/菜单可加 `v578__hcm_performance_seed.py`；测试基线纳入 schema migration drift 检查 |
| D25 | 引用与删除 | 父对象被引用后一律 restrict（DTO 层 409）；子表不物理删，评审用 `CANCELLED`、目标用 `CANCELLED`、场次用 `CANCELLED`、参与者用 `DECLINED/CANCELLED` 表达失效 |
| D26 | 快照与弱引用 | `performance_reviews` 仅 `cycle_id/template_id/employee_id` 建 DB 外键；`assignment_id/org_id/position_id/manager_employee_id` 为**快照弱引用（无外键）**，创建时校验存在，之后只有 `manager_employee_id` 可经 `transfer_manager` 变更 |
| D27 | 任务幂等 | 同一评审 × 任务种类 × 责任人至多 1 条未完成任务；重复触发复用现有任务；关闭任务只改状态 + 原因，不删任务 |
| D28 | 参与者评分范围 | M1 不建 item 级分配子表：参与者可对所属评审的**全部 item** 评分/评论（仅见本人评分与 item 快照）；按项分配留二期（加 `performance_review_participant_items`） |
| D29 | 评审项增删 | 仅 `DRAFT/SELF_EVAL/MANAGER_EVAL` 且该评审**尚无任何 MANAGER 评分**时允许经理/HR 增删 item；删 item 同步删其 ratings；进入 `PARTICIPANT_FEEDBACK` 后 item 冻结 |
| D30 | 项权重 | `item.weight` 必填 >0（GOAL 默认取 `goal.weight` 或 1，COMPETENCY 默认 1）；不要求同分区合计 100，按 §6.2 归一化；0/负值 422 |
| D31 | 目标进度 | `progress_pct` 超界（<0 或 >100）直接 422（不静默 clamp）；`progress_direction` 只做展示/提示，不自动换算；`progress_pct=100` 不自动置 `ACHIEVED`，状态变更必须显式走 §5.1 允许转移 |
| D32 | 目标带入幂等 | GOAL 拉取条件同 §6.5；按 `(period_start, id)` 升序生成；已存在 `(review_id, section_id, 'GOAL', goal_id)` 跳过；同事务写 item 快照并置 `goals.is_locked=1` |
| D33 | 模板分区校验补充 | SUMMARY 分区 `weight` 必须为空/0；`is_required=1` 但 0 item 的分区提交时不阻塞（返回 warning）；同模板分区按 `(sort_order, id)` 排序，不要求 `sort_order` 唯一 |
| D34 | 评级映射边界 | 映射只在模板 `scale_id` 的量表档中取；量表至少 1 档才可激活模板；`overall_score` 超量表范围仍映射最近档；`MANUAL` 只传 `rating_level_id` 时 `overall_score=level.score`，只传 score 时映射 level |
| D35 | 覆盖与校准优先级 | 有效评级=`COALESCE(calibrated_level_id, rating_level_id)`；`overall_score` 始终是评分侧（含 override）；校准只改档不改分；校准已提交后 HR `override_score` 仍更新 `rating_level_id/overall_score`，但有效评级仍以校准值为准，需新校准场次或 `reopen` 才改变 |
| D36 | 同周期多校准场次 | 允许同周期多个场次（按 `scope_org_id`/时间）；`reviews.calibrated_level_id` 以**最近一次 `SUBMITTED` 场次**的回写为准，后提交覆盖先提交并留前后值审计；`SUBMITTED` 场次 placement 只读；`reopen` 不清 placement，只清 `reviews.calibrated_level_id` |
| D37 | 反馈发起权限 | `ANYTIME`：提供者本人可对任意同事（非本人）发起；`REQUESTED`：`subject` 本人或其经理/HR 发起；`REVIEW`：仅经理在 `MANAGER_EVAL` 阶段绑定本评审创建；`provider != subject` 恒成立；拒绝保留记录（`DECLINED`），不物理删 |
| D38 | 编号生成 | `GOAL/PR/CAL` 走平台 `number_sequences`，与业务插入同事务取号，冲突重试；允许事务回滚造成的号段空洞（不补号） |

---

## §1 范围与边界

### 1.1 本期交付（M1）

1. **统一目标管理**：企业/组织/部门目标（`owner_type=ORG`）、岗位目标（`POSITION`）、员工个人目标（`EMPLOYEE`）；目标树对齐、进度、权重、可见性、发布/取消、分配/级联复制。
2. **评估周期与模板**：周期创建/启动/关闭；模板与分区（GOAL/COMPETENCY/SUMMARY）、权重、量表、流程开关。
3. **员工评审**：按周期批量生成评审；自评 → 经理评估 →（可选）360 参与者反馈 →（可选）审批 → 共享员工确认 → 完成；重开/取消/转移经理。
4. **评分**：ITEM/SECTION 评级与评论；加权平均/手动覆盖；总体分映射评级档。
5. **校准**：按周期创建校准场次，绩效评级 3 档看板、改档留痕、提交回写。
6. **反馈**：评审关联反馈、随时反馈、请求反馈（不匿名，三档可见性）。
7. **权限与自助**：角色/数据范围裁剪；员工自助门户「我的目标 / 我的绩效 / 我的反馈」；经理团队视图。
8. **只读结果契约**：为薪酬/继任/人才盘点预留。

### 1.2 非范围（M1 明确不做）

- 任意模板设计器、租户自定义分区、问题库/问卷评分、多角色差异化问卷（D08）。
- SUM / Band / Fast Formula / 多量表归一化（D09）。
- 匿名/私密反馈详细安全域、反馈模板/问题库/技能背书、Check-in / Touchpoints（D16）。
- 九宫格潜力轴、Talent Review 会议、人才池、继任计划、Talent Matrix、人才盘点（D13）。
- 目标库运营、目标模板、目标自动汇总/自动进度、多上级对齐（D03/D06/D21）。
- 薪酬矩阵/调薪联动、Learning、AI 写作辅助。
- 供应商绩效评估（另属供应商域；共享原语边界见研究稿 §13.6）。

### 1.3 与供应商绩效的边界

- 共享：`rating_scale` / `rating_scale_level`、加权汇总纯函数与舍入、任务状态机、附件/通知/审计。
- 分离：`goal` / `performance_review` / `calibration_*` / `performance_feedback` 仅服务 HCM；供应商用其 `supplier_performance_evaluation` + `supplier_performance_score`，不建 `subject_type` 多态大表。

---

## §2 角色与术语

| 角色 | 判定 | 主要能力 |
|---|---|---|
| 员工（SELF） | 评审/目标 `employee_id` 本人 | 维护本人目标；查看本人评审；提交自评；确认共享评审；查看/发起本人反馈；查看本人已完成结果 |
| 经理（MANAGER） | 员工 `manager_employee_id` 及下级链（含间接下属） | 查看/分配/级联下属目标；经理评估；请求参与者反馈；提交审批；给反馈 |
| HR 专员 | `performance:*` 权限 + `employee_data_scope` 范围 | 管理周期/模板/评审/校准；批量生成；审批处理；取消/重开/转移；覆盖评分；查看机密反馈 |
| 审批人 | 评审 `PENDING_APPROVAL` 任务的 `executor_assignee` | 审批通过/退回 |
| 参与者 | `performance_review_participants` 记录本人 | 仅查看分配评审项并提交评级/评论；不可看他人 |
| 校准负责人 | `calibration_session:manage` 且为场次 `facilitator_user_id` 或 HR | 打开/调整/提交校准场次 |

术语：**有效评级（effective level）** = `COALESCE(review.calibrated_level_id, review.rating_level_id)`；**目标树** = 以 `parent_goal_id` 连接的 `goal` DAG 约束为树；**周期** = `performance_cycle`；**评审** = `performance_review`。

---

## §3 对象模型总览

### 3.1 新增表清单（13 张）

| # | 对象 | 表名 | 域 | 说明 |
|---|---|---|---|---|
| 1 | 评分量表 | `rating_scales` | 平台共享 | 量表主档（code/name/status） |
| 2 | 量表级别 | `rating_scale_levels` | 平台共享 | 级别数值、标签、`band_code`、排序 |
| 3 | 目标 | `goals` | HCM/平台目标域 | ORG/POSITION/EMPLOYEE 统一目标树 |
| 4 | 评估周期 | `performance_cycles` | HCM | 周期、时间、模板、组织范围、状态 |
| 5 | 评估模板 | `performance_templates` | HCM | 模板类型、量表、计算方式、流程开关 |
| 6 | 模板分区 | `performance_template_sections` | HCM | GOAL/COMPETENCY/SUMMARY、权重、可见性 |
| 7 | 员工评审 | `performance_reviews` | HCM | 员工×周期的评审实例与结果 |
| 8 | 评审参与者 | `performance_review_participants` | HCM | 360 参与者与角色 |
| 9 | 评审项 | `performance_review_items` | HCM | 目标/能力项快照与权重 |
| 10 | 评审评分 | `performance_review_ratings` | HCM | 自评/经理/参与者评级与评论 |
| 11 | 反馈 | `performance_feedbacks` | HCM | 随时/请求/评审反馈 |
| 12 | 校准场次 | `calibration_sessions` | HCM | 周期校准场次与轴模式 |
| 13 | 校准明细 | `calibration_placements` | HCM | 原评级/校准后评级/原因 |

通用约定：所有表含 `id` 自增主键 + 平台审计列（`created_at/created_by/updated_at/updated_by`，由标准 aspect 提供，下文不重复）；布尔统一 `integer 0/1`，字段用 `is_*`；字符串枚举存 `string` + `value_help`，服务层校验；所有表按 `org_id` 或归属关系接入 `org_scope`；删除采用状态/取消或平台既有口径，不做物理删除（模板/量表在引用后禁删）。

### 3.2 复用既有对象（不新建）

| 既有对象 | 用途 | 约束 |
|---|---|---|
| `orgs` | `goal.owner_type=ORG` 的 owner；组织范围 | 树结构节点（company/department/team 等），服务校验存在/启用 |
| `positions` / `employees` / `assignments` | 目标归属、评审对象、经理快照、能力匹配 | 评审创建时快照 `assignment_id/org_id/position_id/manager_employee_id` |
| `skills` / `skill_requirement` / `person_skill` | COMPETENCY 分区能力项与岗位要求 | 评审只读引用 `skills.id`；不回写 `person_skill` |
| `tasks` | 自评/经理评/参与者/审批/确认待办 | `type ∈ {review, approval}`；`executor_type=human`；`executor_assignee=user_id` |
| `employee_data_scope` / 组织成员投影 | 经理下属、HR 组织范围 | 查询/接口层裁剪，不复用第三方权限表 |
| `attachment_links` / `notification_*` / 审计/outbox | 附件、通知、事件 | 复用平台能力 |
| `self_service_api.py` | 员工自助入口 | 新增 `/api/v1/self/goals`、`/self/performance/*` 路由 |

### 3.3 关系图（文本）

```text
rating_scales 1─n rating_scale_levels
orgs/positions/employees ← goals (owner_type/owner_id) ─self─ parent_goal_id
performance_templates 1─n performance_template_sections
performance_cycles n─1 performance_templates
performance_cycles 1─n performance_reviews (employee snapshot)
performance_reviews 1─n performance_review_items n─1 template_sections
performance_review_items 1─n performance_review_ratings (SELF/MANAGER/PARTICIPANT)
performance_reviews 1─n performance_review_participants
performance_reviews 1─n performance_feedbacks (nullable)
performance_cycles 1─n calibration_sessions 1─n calibration_placements n─1 performance_reviews
goals ←(快照引用)─ performance_review_items (item_type=GOAL, ref_id=goals.id)
skills ←(引用)──── performance_review_items (item_type=COMPETENCY, ref_id=skills.id)
```

---

## §4 对象详细定义

### 4.1 `rating_scales` / `rating_scale_levels`（平台共享评分量表）

**rating_scales**

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| code | string(40) | 是 | 全局唯一；如 `SCALE_1_5` |
| name | string(120) | 是 | 量表名称 |
| description | text | 否 | 说明 |
| status | string(20) | 是 | `active / inactive`，默认 `active` |

**rating_scale_levels**

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| scale_id | integer | 是 | FK `rating_scales.id` |
| score | decimal(5,2) | 是 | 档位数值，同量表唯一（如 1.00–5.00） |
| label | string(64) | 是 | 档位标签（如"符合预期"） |
| description | text | 否 | 档位说明 |
| band_code | string(10) | 否 | `LOW / MID / HIGH`，校准看板分组；校准场次打开时校验所用档位均已配置 |
| sort_order | integer | 否 | 默认 0，升序展示 |

约束：唯一索引 `(scale_id, score)`、`(scale_id, sort_order)`；被模板引用后量表/级别禁止删除，仅允许改标签/说明（改 score 需无进行中评审）；种子 `SCALE_1_5`：1–2=LOW、3=MID、4–5=HIGH。

### 4.2 `goals`（统一目标）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| goal_no | string(32) | 是 | 唯一；序列 `GOAL`；格式 `GOAL-<n>` |
| title | string(200) | 是 | 目标标题 |
| description | text | 否 | 目标描述/成功标准 |
| goal_type | string(20) | 是 | `STRATEGIC / OPERATIONAL / PERFORMANCE / DEVELOPMENT`；服务按 owner_type 给默认（ORG→STRATEGIC，EMPLOYEE→PERFORMANCE） |
| owner_type | string(20) | 是 | `ORG / POSITION / EMPLOYEE` |
| owner_id | integer | 是 | 按 owner_type 校验 `orgs.id / positions.id / employees.id` 存在且启用；多态不建 DB 外键，服务校验 |
| org_id | integer | 否 | owner_type=ORG 时=owner_id；否则为归属组织快照（用于数据范围/查询） |
| parent_goal_id | integer | 否 | 自引用 FK `goals.id`；对齐父目标；禁止自引用与成环（服务向上追溯校验） |
| period_start | date | 是 | 目标周期开始 |
| period_end | date | 是 | 目标周期结束，必须 `>= period_start` |
| metric_name | string(120) | 否 | 指标名称，如"销售额" |
| target_value | decimal(18,4) | 否 | 目标值 |
| current_value | decimal(18,4) | 否 | 当前实际值（描述性，不自动算进度） |
| unit | string(32) | 否 | 单位，如"万元 / % / 单" |
| progress_direction | string(10) | 是 | `INCREASE / DECREASE`，默认 `INCREASE`（用于展示与说明） |
| progress_pct | decimal(5,2) | 是 | 0–100，默认 0；唯一进度事实，手工维护（D21） |
| weight | decimal(5,2) | 否 | 目标权重（>0；空视为 1），带入评审时作为 item 初始权重 |
| status | string(20) | 是 | `DRAFT / ACTIVE / AT_RISK / ACHIEVED / CANCELLED`，默认 `DRAFT` |
| visibility | string(20) | 是 | `PRIVATE / ORG_TREE / COMPANY`，默认 `PRIVATE`；ORG 目标默认 `ORG_TREE`（公司级可用 COMPANY） |
| source_type | string(20) | 是 | `SELF / MANAGER / ORG / CASCADE`，默认 `SELF` |
| source_goal_id | integer | 否 | 级联来源 `goals.id`；`source_type=CASCADE` 时必填 |
| is_locked | integer | 否 | 0/1，默认 0；被评审项引用（生成评审 item）后置 1（D05） |

索引：`(owner_type, owner_id, period_start, period_end)`、`(parent_goal_id)`、`(org_id, status)`、`(source_goal_id)`；唯一 `goal_no`。

规则：
- **权限**：员工可维护本人 `owner_type=EMPLOYEE` 目标；经理可为直接/间接下属创建/分配/级联目标；`goal:manage_org` 可维护 ORG/POSITION 目标；HR 在数据范围内可管理。
- **状态**：`DRAFT → ACTIVE`（publish）；`ACTIVE ↔ AT_RISK`；`ACTIVE/AT_RISK → ACHIEVED / CANCELLED`；`DRAFT → CANCELLED`；`CANCELLED` 不可恢复；进度更新不改变状态由调用方显式传状态。
- **锁定**：目标生成评审 item 后 `is_locked=1`；此时 `title/description/goal_type/owner_type/owner_id/parent_goal_id/period_start/period_end/metric_name/target_value/unit/weight` 禁止修改；仍可改 `progress_pct/current_value/status`。
- **级联**：`POST /api/v1/goals/{id}/cascade` 传入目标员工/岗位/组织列表（≤500），为每个目标创建 `source_type=CASCADE, source_goal_id=id, parent_goal_id` 默认为源目标（若源目标 owner 适用范围不冲突），返回 created/skipped；级联后源目标后续修改不自动同步。
- **可见性**：`PRIVATE` 仅 owner/owner 的经理链/HR；`ORG_TREE` 为归属组织子树内经理/HR 可见；`COMPANY` 全员可见（只读）；接口层过滤。

### 4.3 `performance_cycles`（评估周期）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| code | string(40) | 是 | 全局唯一，如 `2026-ANNUAL` |
| name | string(120) | 是 | 周期名称 |
| cycle_type | string(20) | 是 | `ANNUAL / SEMI_ANNUAL / QUARTERLY / PROBATION / PROJECT / CUSTOM` |
| template_id | integer | 是 | FK `performance_templates.id`；必须为 ACTIVE 才能启动 |
| period_start | date | 是 | 评估周期开始 |
| period_end | date | 是 | 评估周期结束，`>= period_start` |
| org_id | integer | 否 | 适用组织范围（组织子树），空=全公司；用于生成评审筛选 |
| status | string(20) | 是 | `DRAFT / ACTIVE / CLOSED / CANCELLED`，默认 `DRAFT` |
| description | text | 否 | 说明 |
| started_at | datetime | 否 | 启动时间 |
| closed_at | datetime | 否 | 关闭时间 |

索引：唯一 `code`；`(status)`、`(org_id)`。

规则：`DRAFT → ACTIVE`（启动，校验模板 ACTIVE + 分区权重）；`ACTIVE → CLOSED`（关闭要求该周期无非终态评审，即不存在 `DRAFT/SELF_EVAL/MANAGER_EVAL/PARTICIPANT_FEEDBACK/PENDING_APPROVAL/SHARED` 评审，否则返回计数错误）；`DRAFT/ACTIVE → CANCELLED`；`CLOSED` 后禁止生成新评审与修改结果（重开除外）。

### 4.4 `performance_templates` / `performance_template_sections`（评估模板与分区）

**performance_templates**

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| code | string(40) | 是 | 全局唯一 |
| name | string(120) | 是 | 模板名称 |
| description | text | 否 | 说明 |
| template_type | string(20) | 是 | `ANNUAL / SEMI_ANNUAL / QUARTERLY / PROBATION / PROJECT / CUSTOM` |
| scale_id | integer | 是 | FK `rating_scales.id`；整个模板统一量表（D09 简化） |
| calc_method | string(20) | 是 | `WEIGHTED_AVERAGE / MANUAL`，默认 `WEIGHTED_AVERAGE` |
| is_self_eval_enabled | integer | 是 | 0/1，默认 1；0 时创建评审跳过自评直接进入 `MANAGER_EVAL` |
| is_participant_enabled | integer | 是 | 0/1，默认 0；是否允许经理添加 360 参与者 |
| is_approval_required | integer | 是 | 0/1，默认 0；经理提交后是否走审批 |
| is_employee_ack_required | integer | 是 | 0/1，默认 1；共享后是否需员工确认才完成；0 时共享即 `COMPLETED` |
| status | string(20) | 是 | `DRAFT / ACTIVE / ARCHIVED`，默认 `DRAFT` |

索引：唯一 `code`；`(status)`。服务规则：`DRAFT → ACTIVE` 校验分区配置；`ACTIVE → ARCHIVED` 仅允许无进行中周期引用；被周期引用后禁止删除；模板修改仅允许在 `DRAFT`（ACTIVE 后复制新版本或直接禁止改关键计分字段）。

**performance_template_sections**

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| template_id | integer | 是 | FK `performance_templates.id` |
| section_type | string(20) | 是 | `GOAL / COMPETENCY / SUMMARY`；同模板每类最多 1 个 |
| name | string(120) | 是 | 展示名，默认 目标 / 能力 / 总体评语 |
| weight | decimal(5,2) | 否 | 分区权重；非 SUMMARY 必填 >0；SUMMARY 必须为空/0 |
| sort_order | integer | 否 | 默认 10 |
| is_required | integer | 是 | 0/1，默认 1；必填分区在经理/自评提交时校验已打分（分区无 item 时跳过） |
| is_visible_to_employee | integer | 是 | 0/1，默认 1；员工在共享后是否可见该分区（评分/评论） |
| description | text | 否 | 分区说明/帮助文本 |

约束：唯一 `(template_id, section_type)`；模板 `ACTIVE` 时校验：① 恰好 1 个 SUMMARY；② 至少 1 个 GOAL 或 COMPETENCY；③ `WEIGHTED_AVERAGE` 下非 SUMMARY 分区 `weight` 合计 = 100（±0.01）；④ 分区至少覆盖所有分区类型时按上述规则。

### 4.5 `performance_reviews`（员工评审）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| review_no | string(32) | 是 | 唯一；序列 `PR`；格式 `PR-<n>` |
| cycle_id | integer | 是 | FK `performance_cycles.id` |
| template_id | integer | 是 | FK `performance_templates.id`；生成时从 cycle.template_id 快照 |
| employee_id | integer | 是 | FK `employees.id`；评审对象 |
| assignment_id | integer | 否 | 任职快照（生成时员工主任职） |
| org_id | integer | 否 | 组织快照；用于 `org_scope` |
| position_id | integer | 否 | 岗位快照 |
| manager_employee_id | integer | 否 | 直属经理快照（`assignment.manager_employee_id` 优先，否则 `employee.manager_employee_id`）；可空，HR 可转移 |
| status | string(20) | 是 | `DRAFT / SELF_EVAL / MANAGER_EVAL / PARTICIPANT_FEEDBACK / PENDING_APPROVAL / SHARED / COMPLETED / CANCELLED`，默认 `DRAFT` |
| calculated_score | decimal(6,2) | 否 | 系统按规则算出的原始总分（2 位小数） |
| overall_score | decimal(6,2) | 否 | 有效总分（默认=calculated_score；手动覆盖后写此列） |
| rating_level_id | integer | 否 | FK `rating_scale_levels.id`；有效评级档（由 overall_score 映射或手动覆盖） |
| override_reason | text | 否 | 手动覆盖原因；存在覆盖时必填 |
| calibrated_level_id | integer | 否 | FK `rating_scale_levels.id`；校准提交后写入；不使用时不覆盖 `rating_level_id` |
| self_submitted_at | datetime | 否 | 自评提交时间 |
| manager_submitted_at | datetime | 否 | 经理评估提交时间（reopen 时清空，需重新提交） |
| shared_at | datetime | 否 | 共享给员工时间 |
| acknowledged_at | datetime | 否 | 员工确认时间（不需要确认时=shared_at） |
| completed_at | datetime | 否 | 完成时间 |
| cancelled_at | datetime | 否 | 取消时间 |
| cancel_reason | text | 否 | 取消/重开原因（重开保留最近一次原因） |

索引：唯一 `review_no`；`(cycle_id, employee_id, status)`、`(manager_employee_id, status)`、`(org_id, status)`、`(employee_id, cycle_id)`。
规则：
- **生成唯一性**：服务层保证同一 `(cycle_id, employee_id)` 至多一个非 `CANCELLED` 评审；重复生成跳过并计入 skipped。
- **经理缺失**：生成时若员工无经理，仍可创建 `DRAFT` 评审但记录生成告警；启动/流转前 HR 可通过 `transfer_manager` 指定经理。
- **结果字段**：`calculated_score/overall_score/rating_level_id` 在经理提交或手动覆盖时计算；`calibrated_level_id` 仅校准场次提交写入；下游有效评级=`COALESCE(calibrated_level_id, rating_level_id)`。
- **不可变**：`COMPLETED` 后评分/评论/结果只读；仅 HR 可 `reopen` 到 `MANAGER_EVAL` 或 `cancel` 记录原因。

### 4.6 `performance_review_participants`（评审参与者）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| review_id | integer | 是 | FK `performance_reviews.id` |
| participant_employee_id | integer | 是 | FK `employees.id`；参与者；不得等于评审对象员工 |
| role_code | string(20) | 是 | `PEER / MENTOR / CUSTOMER / MATRIX_MANAGER` |
| status | string(20) | 是 | `REQUESTED / IN_PROGRESS / SUBMITTED / DECLINED / CANCELLED`，默认 `REQUESTED` |
| requested_at | datetime | 否 | 请求时间 |
| due_at | datetime | 否 | 期望完成时间（展示/提醒） |
| submitted_at | datetime | 否 | 提交时间 |
| decline_reason | string(200) | 否 | 拒绝原因 |

唯一索引 `(review_id, participant_employee_id, role_code)`；同一人可在不同评审/角色重复出现。规则：仅模板 `is_participant_enabled=1` 且评审处于 `MANAGER_EVAL` 时可添加；参与者 `REQUESTED` 时生成任务；所有参与者进入 `SUBMITTED/DECLINED/CANCELLED` 后评审才可离开 `PARTICIPANT_FEEDBACK`。

### 4.7 `performance_review_items`（评审项）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| review_id | integer | 是 | FK `performance_reviews.id` |
| section_id | integer | 是 | FK `performance_template_sections.id`；须属于该评审模板且类型匹配 |
| item_type | string(20) | 是 | `GOAL / COMPETENCY` |
| ref_id | integer | 是 | `item_type=GOAL` → `goals.id`；`COMPETENCY` → `skills.id` |
| title_snapshot | string(200) | 是 | 目标标题/技能名称快照 |
| description_snapshot | text | 否 | 描述快照 |
| target_snapshot | decimal(18,4) | 否 | 目标值快照（仅 GOAL） |
| actual_snapshot | decimal(18,4) | 否 | 实际值快照（仅 GOAL） |
| unit_snapshot | string(32) | 否 | 单位快照（仅 GOAL） |
| weight | decimal(5,2) | 是 | 项权重，默认 1.00，必须 >0；带入时目标 `weight` 非空则用目标权重 |
| sort_order | integer | 否 | 默认 0 |

唯一索引 `(review_id, section_id, item_type, ref_id)`。规则：
- 生成评审/评审处于 `DRAFT/SELF_EVAL/MANAGER_EVAL` 时由服务构建：
  - GOAL 项：拉取该员工 `owner_type=EMPLOYEE, owner_id=employee_id`、`status IN (ACTIVE, AT_RISK, ACHIEVED)`、周期 `[period_start, period_end]` 与评估周期 `[cycle.period_start, cycle.period_end]` 有交集的目标；创建快照并置目标 `is_locked=1`。
  - COMPETENCY 项：`skill_requirement` 中作用域匹配员工 assignment/position/job/org 且生效日期覆盖周期开始日的 `skill_id` 去重；若模板启用 COMPETENCY 分区但无匹配，分区为空（提交时跳过）。
- 增删 item：仅 `DRAFT/SELF_EVAL/MANAGER_EVAL` 且该评审尚无任何 `MANAGER` 评分时允许经理/HR 增删（D29；已有评级项删除需先删评级或阻止，删 item 同步删其 ratings）；进入 `PARTICIPANT_FEEDBACK` 后冻结。
- 目标被锁定后仍可改进度/状态，但评审项快照不自动更新。

### 4.8 `performance_review_ratings`（评审评分）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| review_id | integer | 是 | FK `performance_reviews.id` |
| item_id | integer | 是 | FK `performance_review_items.id` |
| rater_role | string(20) | 是 | `SELF / MANAGER / PARTICIPANT` |
| rater_employee_id | integer | 是 | 评分人员工；SELF=评审员工、MANAGER=经理快照、PARTICIPANT=参与者员工 |
| participant_id | integer | 否 | FK `performance_review_participants.id`；PARTICIPANT 必填，其余为空 |
| rating_level_id | integer | 否 | FK `rating_scale_levels.id`；须属于评审模板 `scale_id`；经理提交时必填 |
| comment | text | 否 | 评论/评语 |
| rated_at | datetime | 否 | 评分时间 |

索引：`(item_id, rater_role, participant_id)`、`(review_id)`；服务按 `(item_id, rater_role, rater_employee_id, participant_id)` upsert。规则：
- 经理评分：`MANAGER_EVAL` 阶段经理对每个必填分区的每个 item 填 `rating_level_id`（可配 comment）；提交时校验完整。
- 自评：`SELF_EVAL` 阶段员工可对每项评分/评论，非强制；仅作对照展示。
- 参与者：可对所属评审的全部 item 评分/评论（D28；M1 不建 item 级分配子表），不能增删 item、不能看其他评分。
- 只有 `MANAGER` 评分进入 `calculated_score`（D09）。

### 4.9 `performance_feedbacks`（反馈）

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| subject_employee_id | integer | 是 | FK `employees.id`；反馈对象 |
| provider_employee_id | integer | 是 | FK `employees.id`；提供者；一期不匿名（D16）；不得等于 subject |
| review_id | integer | 否 | FK `performance_reviews.id`；评审内反馈时必填，且 subject=review.employee_id |
| feedback_type | string(20) | 是 | `ANYTIME / REQUESTED / REVIEW`：随时反馈直接 `SUBMITTED`；请求反馈先 `REQUESTED`；评审内反馈绑定 review |
| status | string(20) | 是 | `REQUESTED / SUBMITTED / DECLINED`；ANYTIME/REVIEW 创建即 SUBMITTED |
| visibility | string(20) | 是 | `PUBLIC / MANAGER_ONLY / CONFIDENTIAL`，默认 `PUBLIC` |
| body | text | 否 | 反馈正文；`SUBMITTED` 时必填（trim 非空） |
| requested_by_user_id | integer | 否 | 请求人（`REQUESTED`/评审请求时必填） |
| requested_at | datetime | 否 | 请求时间 |
| due_date | date | 否 | 请求反馈期望日期 |
| submitted_at | datetime | 否 | 提交时间 |
| decline_reason | string(200) | 否 | 拒绝原因 |

索引：`(subject_employee_id, status)`、`(provider_employee_id, status)`、`(review_id)`。可见性口径：
- `PUBLIC`：subject 本人、subject 的经理、HR（数据范围内）可见；
- `MANAGER_ONLY`：subject 的经理、HR 可见，subject 不可见；
- `CONFIDENTIAL`：仅 HR（数据范围 + `performance_feedback:read_confidential`）与提供者本人可见；
- 任何情况下参与者/其他普通员工不可见；`review_id` 关联的反馈，在评审共享时按可见性展示给经理（Feedback 展示区）。

### 4.10 `calibration_sessions` / `calibration_placements`（校准）

**calibration_sessions**

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| session_no | string(32) | 是 | 唯一；序列 `CAL`；格式 `CAL-<n>` |
| cycle_id | integer | 是 | FK `performance_cycles.id`；须为 ACTIVE |
| name | string(120) | 是 | 场次名称，如"2026 年度经理校准" |
| scope_org_id | integer | 否 | 参与校准的评审组织范围（组织子树）；空=全周期 |
| status | string(20) | 是 | `DRAFT / OPEN / SUBMITTED / CANCELLED`，默认 `DRAFT` |
| axis_mode | string(20) | 是 | `PERFORMANCE / PERFORMANCE_POTENTIAL`，默认 `PERFORMANCE`；打开时仅允许 `PERFORMANCE`（D13） |
| facilitator_user_id | integer | 否 | 校准负责人（默认创建人）；有 `calibration_session:manage` 时可操作 |
| note | text | 否 | 说明 |
| opened_at | datetime | 否 | 打开时间 |
| submitted_at | datetime | 否 | 提交时间 |

索引：唯一 `session_no`；`(cycle_id, status)`、`(scope_org_id)`。

**calibration_placements**

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| session_id | integer | 是 | FK `calibration_sessions.id` |
| review_id | integer | 是 | FK `performance_reviews.id`；同场次唯一 |
| employee_id | integer | 是 | 评审员工快照 |
| original_level_id | integer | 是 | FK `rating_scale_levels.id`；打开/同步时 `review.rating_level_id` 快照 |
| calibrated_level_id | integer | 否 | FK `rating_scale_levels.id`；空=未改档；须与模板量表一致 |
| reason | text | 否 | 改档原因；`calibrated_level_id` 非空且 `!= original_level_id` 时必填 |
| adjusted_at | datetime | 否 | 最近调整时间 |

唯一索引 `(session_id, review_id)`；索引 `(session_id, employee_id)`。

规则：
- `open`：场次 `DRAFT → OPEN`，仅当 `axis_mode=PERFORMANCE`；快照该周期内 `manager_submitted_at IS NOT NULL`、`completed_at IS NULL`、`status NOT IN (CANCELLED)` 的评审（按 `scope_org_id` 过滤）到 placement；创建时 `original_level_id = review.rating_level_id`，`calibrated_level_id=null`；所用 `rating_level_id` 必须有 `band_code`，否则报错提示补量表配置。
- `sync`（场次 OPEN）：重新扫描补入新达到条件的评审；不删除已有 placement。
- `update placement`：仅 OPEN 可改 `calibrated_level_id/reason`；只能对主任下限内、且评审未完成的 placement 修改；改档留 `adjusted_at` 与审计。
- `submit`（OPEN → SUBMITTED）：批量将 `placement.calibrated_level_id`（为空则回填 `original_level_id`）写入对应 `performance_reviews.calibrated_level_id`；评审已 `COMPLETED/CANCELLED` 或 `manager_submitted_at IS NULL`（已重开待重新提交）的跳过并在结果返回 skipped 列表；同一事务写审计/outbox。
- `cancel`：仅 DRAFT/OPEN 可取消，不回写；SUBMITTED 不可逆（需要重校只能新建场次）。
- 可见性：校准场次与 placement 仅 `calibration_session:read/manage` 与 HR 数据范围内可见；员工/经理不可见；校准不改变 `rating_level_id` 与经理已提交评分/评论。

---

## §5 状态机与流程

### 5.1 `goal.status`

```text
DRAFT ──publish──▶ ACTIVE ◀──▶ AT_RISK
  │                  │  │
  └──cancel──▶ CANCELLED ◀──┴──cancel
                     └──achieve──▶ ACHIEVED ──reopen?──▶ ACTIVE (服务允许 AT_RISK/ACTIVE 再次流转；ACHIEVED 可改回 ACTIVE 以支持纠错)
```

允许转移：`DRAFT→ACTIVE`（publish，同周期同 owner 允许）、`DRAFT→CANCELLED`、`ACTIVE↔AT_RISK`、`ACTIVE/AT_RISK→ACHIEVED`、`ACTIVE/AT_RISK/ACHIEVED→CANCELLED`、`ACHIEVED→ACTIVE`（纠错，需审计）。`CANCELLED` 终态；`is_locked` 只影响可编辑字段，不禁止状态/进度更新。

### 5.2 `performance_review.status`

| 动作 | from → to | 触发/权限 | 副作用 |
|---|---|---|---|
| generate | → `DRAFT` | HR `performance_review:create`（批量） | 快照员工/经理/组织/岗位；创建评审；生成 GOAL/COMPETENCY items（锁定目标）；不建任务 |
| start | `DRAFT → SELF_EVAL`（若禁用自评→`MANAGER_EVAL`） | HR/系统 `performance_review:start` | 生成自评任务（`tasks.type=review`, executor=员工 user_id）并通知 |
| submit_self_eval | `SELF_EVAL → MANAGER_EVAL` | 员工本人 + 任务/或 `performance_review:submit_self` | 写 `SELF` 评分；审计；创建经理评估任务 |
| submit_manager_eval | `MANAGER_EVAL → PARTICIPANT_FEEDBACK`（存在未完成参与者）或 → `PENDING_APPROVAL`（模板需审批）否则 → `SHARED` | 经理本人 | 校验必填 item 经理评分完整；计算 `calculated_score/overall_score/rating_level_id`；写 `manager_submitted_at`；创建后续任务/通知（需员工确认时创建确认任务；否则直接完成） |
| request_participant | `MANAGER_EVAL`（不改变状态） | 经理（模板 `is_participant_enabled=1`） | 创建参与者记录 + 任务；同一人同角色去重 |
| submit_participant_feedback | `PARTICIPANT_FEEDBACK`；当全部参与者终态后推进 | 参与者本人 | 写 `PARTICIPANT` 评分；推进到 `PENDING_APPROVAL`/`SHARED`（按模板审批开关） |
| approve / reject | `PENDING_APPROVAL → SHARED` / `→ MANAGER_EVAL` | 审批人任务或 `performance_review:approve` | approve 写审批结果；reject 退回经理评估并记录退回原因（任务重新创建） |
| share/complete | `SHARED → COMPLETED` | 员工确认（`acknowledge`，模板需确认）或员工确认关闭时系统直接完成 | 写 `shared_at/acknowledged_at/completed_at`；发完成事件 |
| cancel | 任意非终态 → `CANCELLED` | HR `performance_review:cancel` | 写 `cancel_reason/cancelled_at`；关闭/取消未完成任务 |
| reopen | `COMPLETED/CANCELLED → MANAGER_EVAL`（固定回到 MANAGER_EVAL） | HR `performance_review:reopen` | 清 `completed_at/shared_at/acknowledged_at/manager_submitted_at` 与 `calibrated_level_id`（保留 `calculated_score/overall_score/rating_level_id` 与 placement 历史）；写原因/审计；重建经理任务 |
| transfer_manager | 非终态（含 `DRAFT`）更新 `manager_employee_id` | HR `performance_review:transfer_manager` | 取消旧经理未完成任务，按当前状态给新经理创建任务；记录审计 |
| override_score | 非 `CANCELLED`，经理已提交后 | HR `performance_review:override_score` | 必填原因；更新 `overall_score/rating_level_id`，保留 `calculated_score`，写审计 |

约束：
- 每个流转使用 CAS（`WHERE status = from_status`）并写审计/outbox；任务完成是流转的唯一入口（除 HR 管理动作 cancel/reopen/transfer/override 外，避免双写）。
- `PARTICIPANT_FEEDBACK` 只要求参与者任务全部终态，不要求每位参与者都给分（可 DECLINED）。
- 若 `is_employee_ack_required=0`：经理提交（含审批通过/参与者完成）直接写 `shared_at/acknowledged_at/completed_at` 并置 `COMPLETED`。
- 若模板 `calc_method=MANUAL`（D8/D11/§15.4）：不产 `calculated_score`（恒为 NULL）；经理提交必须给 `overall_score` 或 `rating_level_id`（只给 level 时 `overall_score=level.score`；两者都传须满足 `|overall_score − level.score| < 0.005`，否则 422）；同一评审只能有一种计算方式（模板快照）。
- 参与者/员工评分不参与 overall 计算；自评/360 评分在共享后按 `is_visible_to_employee` 分区展示。

### 5.3 `calibration_session.status`

`DRAFT → OPEN`（open，快照 placements）→ `SUBMITTED`（submit，回写 calibrated_level_id）；`DRAFT/OPEN → CANCELLED`；`SUBMITTED` 终态。校验：`axis_mode=PERFORMANCE`；场次周期为 ACTIVE；提交前所有改档 placement 必须有 `reason`。

### 5.4 任务映射（复用 `tasks`）

| 场景 | task.type | executor | executor_assignee | 关联对象 |
|---|---|---|---|---|
| 员工自评 | `review` | human | 员工 `user_id` | 评审 no/对象类型 `performance_review`，`executor_resource_id` 放 employee_id 或其他业务关联（按平台任务关联约定） |
| 经理评估 | `review` | human | 经理 `user_id` | 同上 |
| 参与者反馈 | `review` | human | 参与者 `user_id` | 同上；每人一条 |
| 审批 | `approval` | human | 审批人 `user_id` | 复用平台审批回调；`approval.context_object.object_type=performance_review` |
| 员工确认 | `review` | human | 员工 `user_id` | 同上 |

任务标题格式约定：`绩效自评-<员工姓名>-<周期名称>`、`绩效上级评估-...`、`360 反馈-...`、`绩效审批-...`、`绩效确认-...`。任务关闭/取消随评审 `cancel/reopen/transfer` 同步处理。

---

## §6 评分与计算规则

### 6.1 输入口径

- 只有 `rater_role=MANAGER` 的 `performance_review_ratings` 参与计算；`SELF`、`PARTICIPANT` 不参与，仅作对照/展示。
- 每个 item 的有效分为 `rating_scale_levels.score`（按 `rating_level_id` 取）；`comment` 不参与计算。
- 只统计 `review.status` 处于 `MANAGER_EVAL` 及之后、且经理已提交的数据；managers 提交时一次性计算并写 `calculated_score / overall_score / rating_level_id`。

### 6.2 `WEIGHTED_AVERAGE`（默认）

1. **Section 分**：对分区 `s`（仅 `GOAL`/`COMPETENCY` 且存在至少 1 个已评 item）：
   - `section_score(s) = Σ(item_score_i × item_weight_i) / Σ(item_weight_i)`（`item_weight` 默认 1；内部保留 4 位小数）。
   - 无经理评分的 item 忽略；整个分区无已评 item 时该分区不参与总体（不视为 0 分）。
2. **Overall 分**：
   - `raw = Σ(section_score(s) × section.weight) / Σ(section.weight)`，仅对参与计算的分区求和并重新归一化。
   - `calculated_score = round_half_up(raw, 2)`。
   - `overall_score = calculated_score`（未覆盖时）。
3. **评级映射**：在模板 `scale_id` 的有效档位中取 `score` 与 `overall_score` 差绝对值最小者；等距时取较低档（`score` 较小）；无完全匹配也允许落最近档；写 `rating_level_id`。
4. **示例**：GOAL 分区权重 60（item 权重 30/70，经理分 4/3 → 3.30）；COMPETENCY 权重 40（item 1/1，经理分 5/2 → 3.50）；`raw = (3.30×60 + 3.50×40)/100 = 3.38` → 最近档 3.00（1–5 量表）。

### 6.3 `MANUAL`

- 不使用公式；经理在提交经理评估时手动选择 `rating_level_id` 或填写 `overall_score`（须在量表 min–max 内，2 位小数）→ 服务写入 `overall_score`、`rating_level_id`，`calculated_score` 为空。
- HR 仍可用 `override_score` 修正并留原因（与覆盖同口径）。

### 6.4 手动覆盖（`override_score`）

- 仅对 `MANAGER_EVAL` 之后且非 `CANCELLED` 的评审；权限 `performance_review:override_score`（HR）。
- 必填 `override_reason`；可传 `overall_score`（映射等级）或直接 `rating_level_id`；服务更新 `overall_score / rating_level_id`，**不改** `calculated_score`，写审计（前值/后值/原因/操作人）。
- 若评审已有 `calibrated_level_id`（校准已提交），有效评级仍以校准为准（`COALESCE`）；M1 不做覆盖校准结果，需走新校准场次/重开流程。

### 6.5 目标项带入与锁定

- 拉取条件：`owner_type=EMPLOYEE AND owner_id=review.employee_id AND status IN (ACTIVE, AT_RISK, ACHIEVED) AND period_start <= cycle.period_end AND period_end >= cycle.period_start`。
- 每个目标生成 1 个 `performance_review_items`（`item_type=GOAL, ref_id=goal.id`），快照 `title/description/target_value/current_value/unit`；`weight = COALESCE(goal.weight, 1)`。
- 生成后置 `goal.is_locked=1`；目标在评审期间仍可更新进度/状态但评审 item 快照不自动刷新（重新进入评审需重新生成 item，仅 `DRAFT/SELF_EVAL/MANAGER_EVAL` 允许）。
- 若模板无 GOAL 分区：仍可为员工维护目标，但不带入评审。

### 6.6 能力项带入

- 条件：`skill_requirement` 生效区间覆盖 `cycle.period_start`、状态启用，作用域命中员工 `assignment_id` / `position_id` / 岗位职务 / `org_id`（按现有 `skill_requirement` 表结构与生效优先级匹配）；按 `skill_id` 去重。
- 生成 `item_type=COMPETENCY, ref_id=skill_id` 快照技能名称/描述（可附 `min_level` 提示文本）；`weight` 默认 1。
- 不回写 `person_skill.level`（D20）；模板无 COMPETENCY 分区则跳过。

### 6.7 计算时机与守恒

- 经理提交（`submit_manager_eval`）时重算全部 section/overall；此后评分/评论不可编辑，直到 HR `reopen` 回到 `MANAGER_EVAL`；reopen 后重新提交重算。
- 校准不改 `calculated_score/overall_score/rating_level_id`，只写 `calibrated_level_id`；有效评级统一用 `COALESCE(calibrated_level_id, rating_level_id)`。
- 所有分数/评级写库前按 `decimal` 量化 2 位小数（HALF_UP）；空分区/空 item 不产生 0 分。

---

## §7 权限、可见性与数据范围

### 7.1 权限码（迁移播种，字典 CRUD 自动派生对象基础权限）

| 权限码 | 说明 |
|---|---|
| `goal:read` / `goal:create` / `goal:update` / `goal:delete` | 目标基础 CRUD（对象权限） |
| `goal:cascade` / `goal:manage_org` | 级联复制；维护 ORG/POSITION 目标（HR/授权管理者） |
| `performance_cycle:read` / `create` / `update` / `start` / `close` | 周期管理（HR） |
| `performance_template:read` / `create` / `update` | 模板管理（HR） |
| `performance_review:read` / `create` / `start` | 评审查询/生成/启动（HR） |
| `performance_review:submit_self` / `submit_manager` / `acknowledge` | 员工自评 / 经理评估 / 员工确认（同时校验本人或任务归属） |
| `performance_review:request_participant` | 经理请求 360 参与者 |
| `performance_review:approve` | 审批通过/退回（审批任务或权限） |
| `performance_review:cancel` / `reopen` / `transfer_manager` / `override_score` | HR 管理动作 |
| `performance_feedback:read` / `create` / `submit` / `decline` | 反馈基础操作 |
| `performance_feedback:read_confidential` | 查看 `CONFIDENTIAL` 反馈（HR） |
| `calibration_session:read` / `create` / `manage` | 校准场次查询/创建/打开/改档/提交 |
| `performance_result:read` | 读取已完成评审结果契约（下游/HR） |

> 任务驱动的动作（自评、经理评、参与者评、审批、确认）除权限外，必须校验当前用户是任务/记录责任人；HR 代办需显式管理权限并留审计。
> 声明口径（D15）：权限码一律单段 `{bo}:{action}`；基础 CRUD 由 BO 自动派生；上表自定义动作的唯一声明位置是 BO YAML 的 `seeds.permissions`，迁移只做镜像并由契约测试断言三处一致；子表（sections/items/ratings/participants/placements）不设独立权限码。

### 7.2 数据范围与序列化裁剪

| 角色 | 目标 | 评审 | 反馈 |
|---|---|---|---|
| 员工 | 本人目标 CRUD；`ORG_TREE`/`COMPANY` 只读 | 仅 `employee_id=本人`；`DRAFT/SELF_EVAL` 可见本人自评与项；**未 `SHARED` 前不返回经理评分/评论/总分/评级**；共享后仅返回 `is_visible_to_employee=1` 分区的经理评分/评论与有效评级 | 仅 `subject=本人` 且 `visibility=PUBLIC, status=SUBMITTED` 可见；可创建/请求本人反馈 |
| 经理 | 下属链（`manager_employee_id` 递归）目标读/分配/级联；`ORG_TREE`/`COMPANY` 只读 | 下属链评审核查/评估；不返回非下属评审（除非 HR 权限） | 下属 `subject` 且 `visibility IN (PUBLIC, MANAGER_ONLY)` 可见；可给反馈/请求反馈 |
| HR | 数据范围（`employee_data_scope` / `org_id` 子树）内全部目标 | 范围内全部评审；可管理生命周期/覆盖/重开/转移 | 范围内全部含 `CONFIDENTIAL`（需 `read_confidential`） |
| 审批人 | 不额外开放目标 | 仅审批任务关联评审的只读摘要（不含未共享给员工的字段越权） | 无 |
| 参与者 | 不可读目标 | 仅 `performance_review_participants` 记录本人 + 评审号/周期/对象姓名；返回本评审 items 与本人评分/评论（D28）；不返回经理/员工/其他参与者评分 | 无 |
| 校准负责人 | 必要时只读目标 | 仅 `calibration_session` 范围内评审的评级/结果字段（不暴露完整 360 内容） | 无 |

实现要求：所有列表/详情/导出走统一 `serialize_review_for(actor, review)` / `serialize_goal_for(actor, goal)`；禁止仅在 UI 隐藏；对象级通用 CRUD API 也需接入同一裁剪；测试必须覆盖越权直连 `GET /api/v1/performance/reviews/{id}` 返回 403/裁剪后的结构。

### 7.3 关键越权防线（必须测试）

1. 员工在 `SHARED` 前直连评审详情看不到 `overall_score/rating_level_id/calculated_score` 与经理评分，仅见本人自评。
2. 参与者直连评审详情看不到其他参与者/经理/员工评分，只能见本评审的 item 与本人评分/评论（D28）。
3. 非下属经理直连下属范围外评审返回 403。
4. 反馈 `CONFIDENTIAL` 对经理/员工不可见；无 `read_confidential` 的 HR 也不可见。
5. 校准 placement 对员工/普通经理不可见。
6. 模板/量表被引用后删除返回 409。

---

## §8 服务与接口契约

### 8.1 服务模块（`meta/services/`）

| 模块 | 关键函数（签名示意） | 职责 |
|---|---|---|
| `goal_service.py` | `create_goal(actor, data)`, `update_goal(actor, id, data)`, `publish_goal(actor, id)`, `cancel_goal(actor, id, reason)`, `cascade_goal(actor, source_id, targets)`, `update_progress(actor, id, progress_pct, current_value, status)`, `list_visible_goals(actor, filters)`, `goals_for_cycle(employee_id, cycle)` | 目标 CRUD/可见性/锁定/级联/对齐校验/成环校验 |
| `performance_admin_service.py` | `create_template/update_template/activate_template`, `create_cycle/start_cycle/generate_reviews(cycle_id)/close_cycle/cancel_cycle` | 模板、分区、周期与批量生成；生成幂等 |
| `performance_service.py` | `get_review_for(actor, id)`, `start_review`, `submit_self_eval`, `add_participant`, `submit_manager_eval`, `submit_participant_feedback`, `handle_approval`, `acknowledge`, `cancel_review`, `reopen_review`, `transfer_manager`, `override_score`, `get_results(cycle_id, employee_ids)` | 评审状态机、任务联动、评分汇总调用、结果契约 |
| `performance_score.py` | `compute_scores(template, sections, items, ratings) -> {scores, calculated_score, rating_level_id}`, `map_score_to_level(scale_id, score)` | 纯函数（无 IO），单测重点 |
| `performance_feedback_service.py` | `create_anytime`, `request_feedback`, `submit_feedback`, `decline_feedback`, `list_visible_feedbacks(actor, filters)` | 反馈与可见性 |
| `calibration_service.py` | `create_session`, `open_session`, `sync_session`, `update_placement`, `submit_session`, `cancel_session`, `list_placements` | 校准看板与回写 |

约束：服务层负责 CAS 状态流转、幂等（生成评审/同步校准）、审计与事件；API 层薄封装；`performance_score.py` 不访问 DB/网络（只接受 dict/对象）。

### 8.2 HTTP API（`/api/v1`，沿用平台响应包与鉴权）

| 资源 | 方法与路径 | 说明 |
|---|---|---|
| 目标 | `GET/POST /goals`；`GET/PUT/DELETE /goals/{id}`；`POST /goals/{id}/publish`、`/cancel`、`/cascade`、`/progress` | 列表/详情按 §7.2 裁剪；`delete` 仅 `DRAFT` 且未被引用（否则 `cancel`） |
| 模板 | `GET/POST /performance/templates`；`GET/PUT /performance/templates/{id}`；`GET/POST/PUT/DELETE /performance/templates/{id}/sections` | `activate` 走 `PUT` 或 `POST /{id}/activate`；分区配置增删改 |
| 周期 | `GET/POST /performance/cycles`；`GET/PUT /performance/cycles/{id}`；`POST /performance/cycles/{id}/start`、`/generate-reviews`、`/close`、`/cancel` | `generate-reviews` 返回 `{created, skipped, warnings}` |
| 评审 | `GET /performance/reviews`；`GET /performance/reviews/{id}`；`POST /performance/reviews/{id}/self-eval`、`/manager-eval`、`/participants`、`/participants/{pid}/feedback`、`/approve`、`/reject`、`/acknowledge`、`/cancel`、`/reopen`、`/transfer-manager`、`/override-score` | 所有动作返回更新后评审摘要；状态冲突 409 |
| 反馈 | `GET/POST /performance/feedbacks`；`POST /performance/feedbacks/{id}/submit`、`/decline` | 请求反馈创建 `REQUESTED`；提交/拒绝更新状态 |
| 校准 | `GET/POST /performance/calibration-sessions`；`GET /performance/calibration-sessions/{id}`；`POST /{id}/open`、`/sync`、`/submit`、`/cancel`；`PUT /performance/calibration-sessions/{id}/placements/{pid}` | `PUT placement` 传 `calibrated_level_id`、`reason` |
| 结果契约 | `GET /performance/results?cycle_id=&employee_id=` | 仅 `COMPLETED`；字段见 D23；权限 `performance_result:read` |
| 员工自助 | `GET/POST /self/goals`；`POST /self/goals/{id}/progress`；`GET /self/performance/reviews`；`GET /self/performance/reviews/{id}`；`POST /self/performance/reviews/{id}/self-eval`；`POST /self/performance/reviews/{id}/acknowledge`；`GET/POST /self/performance/feedbacks` | 路由挂在 `self_service_api.py`，仅本人主体 |

错误码约定（示例）：`PERF_TEMPLATE_WEIGHT_INVALID(422)`、`PERF_REVIEW_INVALID_STATE(409)`、`PERF_MANAGER_RATING_REQUIRED(422)`、`PERF_GOAL_LOCKED(409)`、`PERF_PARTICIPANT_SCOPE_DENIED(403)`、`PERF_CALIBRATION_AXIS_UNSUPPORTED(422)`、`PERF_CALIBRATION_SUBMITTED(409)`、`PERF_FEEDBACK_VISIBILITY_DENIED(403)`。

---

## §9 事件、通知与作业

### 9.1 outbox / 领域事件（供通知与集成消费）

| 事件 | 触发 | 关键载荷 |
|---|---|---|
| `performance.goal.published` | 目标 `DRAFT→ACTIVE` | `goal_id, owner_type, owner_id, period_start, period_end` |
| `performance.review.created` | 批量生成评审（可选汇总事件） | `cycle_id, created_count, skipped_count` |
| `performance.review.shared` | 评审进入 `SHARED` / 直接完成 | `review_id, employee_id, cycle_id, effective_level_id` |
| `performance.review.completed` | 评审进入 `COMPLETED` | `review_id, employee_id, cycle_id, overall_score, rating_level_id, calibrated_level_id` |
| `performance.feedback.requested` | 请求反馈创建 | `feedback_id, subject_employee_id, provider_employee_id, due_date` |
| `performance.calibration.submitted` | 校准场次提交并回写 | `session_id, cycle_id, updated_reviews, skipped_reviews` |

通知统一走平台 `notification_*` 能力，模板文案只做最少 5 类：待自评、待经理评估、待 360 反馈、待审批、待员工确认；不在 M1 建消息中心新对象。

### 9.2 作业

- M1 **不新增 cron 作业**；`generate_reviews` 与 `calibration sync` 为同步动作，支持分页/按组织分批调用（单次建议 ≤500 员工，幂等可重试）。
- 逾期提醒、周期自动关闭、目标进度提醒列为二期。

---

## §10 迁移、种子与界面入口

### 10.1 迁移

- `meta/migrations/v578__hcm_performance_metadata.py`：建 13 张表 + 索引 + 唯一约束 + 23 组 `perf_*` 枚举 + `GOAL/PR/CAL` 三个 `number_sequences` + 权限镜像 + 菜单（6 入口，反馈不设独立菜单）+ `performance_review` 审批元数据 + `SCALE_1_5` 参考量表种子（详见 §17.4）。
- `meta/migrations/v579__hcm_performance_seed.py`（可选，仅演示数据）：演示模板/周期；不存在也能正常使用。
- 编号说明：原稿写的 `v577` 已被 `v577__retail_member_index.py` 占用，落码前按决策稿 D1 复核最新号段；建表 DDL 必须与 `meta/schemas/generated_schema.sql` 逐字一致。
- 迁移必须幂等（按 code/name 存在性判断，重复执行不重复插入）；`meta/tests/test_schema_migration_drift.py` 纳入新 schema 文件与迁移一致性检查。

### 10.2 菜单与视图（最小）

| 菜单 | 角色 | 视图要点 |
|---|---|---|
| 目标管理 | HR/经理 | 目标树（按 owner_type/org）、状态/进度/对齐筛选；组织目标发布与级联入口 |
| 我的目标 | 员工 | 本人目标列表 + 进度更新 + 对齐父目标只读展示 |
| 绩效管理 · 周期与模板 | HR | 周期列表/启动/生成评审/关闭；模板与分区配置 |
| 绩效管理 · 评审 | HR/经理 | 评审列表（状态/经理/组织筛选）；详情按角色序列化裁剪；行动按钮按状态与权限显隐 |
| 绩效管理 · 校准 | HR/校准负责人 | 场次列表；打开后按 `band_code` 三列看板（LOW/MID/HIGH）；改档需填原因；提交确认弹窗 |
| 反馈（不设独立菜单，D14） | HR/经理/员工 | 收进评审详情 / 我的绩效页签；反馈列表与可见性标识；请求反馈与提交/拒绝 |
| 我的绩效 | 员工 | 评审详情（共享前无经理评分）；自评与被分配项；确认；反馈区 |

列表/看板沿用平台通用列表/看板能力与 [列表与看板视图规格](spec-list-views-board-calendar-2026-12-14.md) 口径；校准三列看板为筛选型列表/轻看板，不新建拖拽框架（M1 支持改档表单 + 分组看板展示；拖拽交互二期）。

---

## §11 验收标准与测试

### 11.1 验收口径（AC）

| # | 验收点 |
|---|---|
| AC1 | 目标支持 `ORG / POSITION / EMPLOYEE` 三类 owner；owner 不存在/停用报 `422`；`parent_goal_id` 成环或自引用被拒；级联复制产生独立目标并记录 `source_goal_id`，源目标修改不联动 |
| AC2 | 目标被评审引用后定义字段修改返回 `PERF_GOAL_LOCKED(409)`，但进度/状态仍可更新；仅 `DRAFT` 且未被引用可删除 |
| AC3 | 模板激活校验：恰好 1 个 SUMMARY、至少 1 个非 SUMMARY、权重合计 100（±0.01）、每种类型唯一；不满足拒绝 |
| AC4 | 周期启动→批量生成评审幂等；重复生成跳过；生成时快照经理/组织/岗位；GOAL/COMPETENCY items 正确带入（目标锁定、技能按匹配去重）；无经理员工产生 warning 而非崩溃 |
| AC5 | 标准流程：自评→经理评→360→审批→共享→确认→`COMPLETED`；每一步 CAS 防并发重复提交；禁用自评/免审批/免确认开关各自生效 |
| AC6 | 计算：加权平均按分区/项权重计算并重归一化空分区；2 位小数 HALF_UP；最近档映射（等距取低）；示例 3.38→3.00；`MANUAL` 手动输入；`override_score` 必填原因且保留 `calculated_score` |
| AC7 | 权限：§7.3 六条越权测试全部通过；员工共享前看不到经理评分；参与者看不到他人评分；机密反馈不可越权读取 |
| AC8 | 校准：打开仅快照经理已提交且未完成评审；改档必填原因；提交回写 `calibrated_level_id` 并保留 `rating_level_id`；有效评级 `COALESCE` 正确；已完成后跳过；取消不回写；`axis_mode=PERFORMANCE_POTENTIAL` 打开报 `PERF_CALIBRATION_AXIS_UNSUPPORTED` |
| AC9 | 反馈：随时/请求/评审三类创建、提交、拒绝；三档可见性按 §4.9 生效；`provider=subject` 拒绝 |
| AC10 | 管理动作：HR 取消、重开（回 `MANAGER_EVAL`，保留评分与原评级、清空 `calibrated_level_id`，placement 历史保留并重算）、转移经理（取消旧任务、新经理可处理）、周期关闭在存在非终态评审时被阻塞 |
| AC11 | 结果契约仅返回 `COMPLETED` 评审指定字段；员工自助接口仅返回本人数据；周期 `CLOSED` 后结果不可改 |
| AC12 | 迁移幂等 + schema migration drift 测试通过；对象权限与自定义动作权限播种齐全 |

### 11.2 测试基线（遵循 `python d:\filework\test.py` 唯一入口，禁止直接 pytest）

| 测试文件 | 覆盖 |
|---|---|
| `meta/tests/service/performance/test_goal_service.py` | owner 校验、树成环、锁定、级联、可见性、状态流转 |
| `meta/tests/service/performance/test_performance_admin_service.py` | 模板校验、周期状态、批量生成幂等、快照与 items |
| `meta/tests/service/performance/test_performance_service.py` | 评审状态机全流程、并发 CAS、审批/确认开关、取消/重开/转移/覆盖 |
| `meta/tests/service/performance/test_performance_score.py` | 纯函数：加权平均、空分区重归一、舍入、映射、MANUAL、示例 |
| `meta/tests/service/performance/test_performance_feedback_service.py` | 反馈三类、可见性裁剪、提交/拒绝 |
| `meta/tests/service/performance/test_calibration_service.py` | 打开快照、改档校验、提交回写、跳过完成、取消、轴模式限制 |
| `meta/tests/api/test_performance_api.py` | 接口路由、权限 403、序列化裁剪、自助接口主体隔离、错误码 |
| `meta/tests/test_schema_migration_drift.py`（既有） | 新 schema/迁移一致 |

---

## §12 风险与后续

1. **经理链递归性能**：经理下属范围按 `employees.manager_employee_id` 追溯；大组织需在查询层缓存/限制深度或复用组织成员投影，避免每次全表递归。M1 先按单层/递归查询实现并在测试中覆盖间接下属。
2. **周期关闭严格性**：M1 要求无非终态评审才可关闭；若业务需“强制关闭并保留未完成评审”，在二期评估 `force` 开关与审计。
3. **模板版本与历史评审**：ACTIVE 后禁止改关键计分字段；如业务要求变更模板，复制新模板 + 新周期，不复用历史周期模板 ID。
4. **校准时点**：M1 校准基于经理已提交、尚未完成的评审；若评审已被校准并在场次提交后又被 HR `reopen`，`reopen` 会清空 `calibrated_level_id`（`calibration_placements` 历史保留），重开后的评审需重新校准或按原 `rating_level_id` 生效；测试需覆盖 reopen 后有效评级回落与重新提交。`SUBMITTED` 场次不再回写已重开评审（提交时跳过已完成/已重开评审并返回 skipped）。
5. **二期扩展点**：`goal_alignment`（多上级对齐）、目标库 `goal_library_item`、CHECK_IN/匿名反馈、九宫格 `PERFORMANCE_POTENTIAL`、模板多分区/问题库、SUM/Band/Fast Formula，均在现有表基础上加表/加枚举，不迁移现有字段语义。

---

## §13 对象关系细化

> 本节把 §3.3 的文本关系图落成可实现的**关系契约**：谁引用谁、用外键还是弱引用、什么时候写入、删除/失效怎么处理。

### 13.1 关系总表

| # | 关系 | 父 → 子 | 基数 | 关联键 | 写入/校验 | 删除/失效策略 |
|---|---|---|---|---|---|---|
| R01 | 量表→级别 | `rating_scales` → `rating_scale_levels` | 1:n | `scale_id` FK | 量表配置时写入 | 被模板/评分引用后 restrict；级别可停用不可删 |
| R02 | 量表→模板 | `rating_scales` ← `performance_templates.scale_id` | 1:n | `scale_id` FK | 模板创建/激活校验 | 被模板引用 restrict |
| R03 | 模板→分区 | `performance_templates` → `performance_template_sections` | 1:n | `template_id` FK | 仅模板 `DRAFT` 可增删改 | 模板 ACTIVE 后分区冻结；被引用 restrict |
| R04 | 模板→周期 | `performance_templates` ← `performance_cycles.template_id` | 1:n | `template_id` FK | 周期创建校验模板存在；启动校验 ACTIVE | 被周期引用 restrict |
| R05 | 周期→评审 | `performance_cycles` → `performance_reviews` | 1:n | `cycle_id` FK | `generate_reviews` | 周期取消/关闭不删评审；评审用状态失效 |
| R06 | 员工→评审 | `employees` ← `performance_reviews.employee_id` | 1:n | `employee_id` FK | 生成评审 | 员工离职/停用不删评审（只读保留） |
| R07 | 模板→评审 | `performance_templates` ← `performance_reviews.template_id` | 1:n | `template_id` FK（快照） | 生成评审时从 `cycle.template_id` 复制 | 不可改 |
| R08 | 评审→参与者 | `performance_reviews` → `performance_review_participants` | 1:n | `review_id` FK；`participant_employee_id` FK | 经理在 `MANAGER_EVAL` 添加 | 评审取消→参与者 `CANCELLED`；记录保留 |
| R09 | 评审→评审项 | `performance_reviews` → `performance_review_items` | 1:n | `review_id` FK；`section_id` FK | 生成评审 / 早期增删 item | 仅早期阶段可删 item；冻结后只读 |
| R10 | 模板分区→评审项 | `performance_template_sections` ← `performance_review_items.section_id` | 1:n | `section_id` FK | 校验 section 属于 `review.template_id` 且类型匹配 | 分区被 item 引用 restrict |
| R11 | 评审项→评分 | `performance_review_items` → `performance_review_ratings` | 1:n | `item_id` FK；`review_id` 冗余 FK | 自评/经理评/参与者评 upsert | 删 item 时同步删其 ratings（仅早期阶段） |
| R12 | 参与者→评分 | `performance_review_participants` ← `ratings.participant_id` | 1:n | `participant_id` 可空 FK | `PARTICIPANT` 评分必填 | 参与者取消后其评分保留只读 |
| R13 | 量表级别→评分/评审/校准 | `rating_scale_levels` ← `ratings.rating_level_id`、`reviews.rating_level_id`、`reviews.calibrated_level_id`、`placements.original_level_id`、`placements.calibrated_level_id` | 1:n | 外键/弱引用 | 写入时校验属于同一 `scale_id` | 被引用 restrict |
| R14 | 目标→评审项 | `goals` ← `items.ref_id`（`item_type=GOAL`） | 1:n | 多态弱引用（无 FK） | 生成 item 快照；置 `goal.is_locked=1` | 目标不物理删（用 `CANCELLED`）；item 快照不随目标变 |
| R15 | 技能→评审项 | `skills` ← `items.ref_id`（`item_type=COMPETENCY`） | 1:n | 多态弱引用（无 FK） | 按 `skill_requirement` 匹配生成 | 技能被引用 restrict；不回写 `person_skill` |
| R16 | 目标自引用（树） | `goals` → `goals`（`parent_goal_id`） | 树 | 自引用 FK | 创建/对齐时校验 | 有子目标或级联来源时禁止删（用 cancel） |
| R17 | 目标级联复制 | `goals` → `goals`（`source_goal_id`） | 1:n | 自引用 FK | `cascade` 动作 | 源目标后续修改/取消**不联动** |
| R18 | 周期→校准场次 | `performance_cycles` → `calibration_sessions` | 1:n | `cycle_id` FK | 创建 DRAFT；`open` 要求周期 ACTIVE | 场次 `CANCELLED` 保留记录 |
| R19 | 场次→placement | `calibration_sessions` → `calibration_placements` | 1:n | `session_id` FK | `open`/`sync` 快照 | 场次取消保留 placement（只读） |
| R20 | 评审→placement | `performance_reviews` → `calibration_placements` | 1:n（跨场次） | `review_id` FK；唯一 `(session_id, review_id)` | `open`/`sync` | `reopen` 不清 placement 历史（D36） |
| R21 | 评审→反馈 | `performance_reviews` ← `performance_feedbacks.review_id` | 1:n（可空） | `review_id` 可空 FK | `REVIEW` 类型由经理绑定创建 | 评审取消不删反馈；读取时 `review` 非 `CANCELLED` 才展示 |
| R22 | 员工→反馈 | `employees` ← `feedbacks.subject_employee_id / provider_employee_id` | 1:n | FK | 创建反馈 | 员工停用只读保留 |

### 13.2 快照语义

> 原则：**跨对象进入评审/校准后一律快照，不追改**；需要刷新时走显式重生成或重开，不做隐式级联。

| 对象.字段 | 来源 | 写入时机 | 之后是否可变 | 说明 |
|---|---|---|---|---|
| `reviews.template_id` | `cycle.template_id` | generate | 否 | 模板后续归档不影响既有评审 |
| `reviews.assignment_id / org_id / position_id` | 员工主任职/组织/岗位 | generate | 否 | 调岗不自动改既有评审；新周期/新生成才取新值 |
| `reviews.manager_employee_id` | `assignment.manager_employee_id` 优先，否则 `employee.manager_employee_id` | generate | **仅 `transfer_manager`** | 经理缺失可空 + warning；转移经理需审计 |
| `items.title_snapshot / description_snapshot / target_snapshot / actual_snapshot / unit_snapshot` | `goals` / `skills` | generate / add item | 否（不自动刷新） | 目标进度更新不影响已生成快照；需刷新走删增 item（仅早期阶段） |
| `items.weight` | `goals.weight`（空则 1；COMPETENCY 默认 1） | generate / add item | 仅早期增删阶段可改 | 不追改目标后续权重 |
| `placements.original_level_id` | `reviews.rating_level_id` | `open` / `sync` | 否 | 场次内视为原评级 |
| `placements.employee_id` | `reviews.employee_id` | `open` | 否 | 冗余快照便于看板筛选 |
| `feedbacks.subject_employee_id / provider_employee_id` | 创建入参 | create | 否 | 不允许事后换对象 |
| `goals.source_type / source_goal_id` | 级联入参 | `cascade` | 否 | 复制关系只读留痕 |

### 13.3 唯一约束、索引与检查矩阵（迁移建表核对清单）

| 表 | 唯一约束 | 查询索引 | 服务层 CHECK / 不变量 |
|---|---|---|---|
| `rating_scales` | `uk_scales_code(code)` | `(status)` | 有评分引用时禁止停用/删；`code` 非空 |
| `rating_scale_levels` | `uk_levels_scale_score(scale_id, score)`、`uk_levels_scale_sort(scale_id, sort_order)` | `(scale_id)` | `band_code ∈ {LOW,MID,HIGH}` 或空；score 唯一；量表启用前至少 1 档 |
| `goals` | `uk_goals_no(goal_no)` | `(owner_type, owner_id, period_start, period_end)`、`(parent_goal_id)`、`(org_id, status)`、`(source_goal_id)` | `period_end >= period_start`；`0 <= progress_pct <= 100`；`weight > 0` 或空；`owner_type` 枚举；`parent_goal_id != id` |
| `performance_templates` | `uk_templates_code(code)` | `(status)` | `scale_id` 指向 ACTIVE 量表且量表有档；ACTIVE 后关键计分字段不可改 |
| `performance_template_sections` | `uk_sections_tpl_type(template_id, section_type)` | `(template_id)` | 非 SUMMARY `weight > 0`；SUMMARY `weight` 为空/0；每模板最多 1 个同类型 |
| `performance_cycles` | `uk_cycles_code(code)` | `(status)`、`(org_id)` | `period_end >= period_start`；启动时模板 ACTIVE + 分区权重校验 |
| `performance_reviews` | `uk_reviews_no(review_no)`；**部分唯一** `ux_reviews_cycle_emp_active(cycle_id, employee_id) WHERE status <> 'CANCELLED'` | `(cycle_id, status)`、`(manager_employee_id, status)`、`(org_id, status)`、`(employee_id, cycle_id)` | `manager_employee_id` 非空时校验为启用员工；`rating_level_id/calibrated_level_id` 属于模板量表；终态只读 |
| `performance_review_participants` | `uk_participants(review_id, participant_employee_id, role_code)` | `(participant_employee_id, status)`、`(review_id, status)` | `participant_employee_id != review.employee_id`；`role_code` 枚举 |
| `performance_review_items` | `uk_items(review_id, section_id, item_type, ref_id)` | `(review_id, section_id)`、`(item_type, ref_id)` | `weight > 0`；section 属于 `review.template_id`；`item_type` 与 section 类型匹配 |
| `performance_review_ratings` | **部分唯一** `ux_ratings_item_role_rater(item_id, rater_role, rater_employee_id) WHERE participant_id IS NULL`；**部分唯一** `ux_ratings_item_participant(item_id, participant_id) WHERE participant_id IS NOT NULL` | `(review_id)`、`(item_id)` | `PARTICIPANT` 必填 `participant_id` 且属本评审；`rating_level_id` 属于模板量表；`rater_employee_id` 与角色一致（SELF=员工、MANAGER=经理快照、PARTICIPANT=参与者） |
| `performance_feedbacks` | 无唯一（允许同一对员工多条随时反馈） | `(subject_employee_id, status)`、`(provider_employee_id, status)`、`(review_id)` | `provider != subject`；`SUBMITTED` 时 `body` 非空；`REVIEW` 必填 `review_id` 且 `subject = review.employee_id` |
| `calibration_sessions` | `uk_cal_sessions_no(session_no)` | `(cycle_id, status)`、`(scope_org_id)` | `axis_mode=PERFORMANCE`（打开时）；同周期多场次允许（D36） |
| `calibration_placements` | `uk_placements(session_id, review_id)` | `(session_id, employee_id)`、`(review_id)` | 改档必有 `reason`；`calibrated_level_id` 属于评审模板量表；仅 OPEN 可改 |

> 说明：SQLite 部分唯一索引（带 `WHERE`）可直接由迁移建；若迁移框架不支持，则退化为普通索引 + 服务层先查后写并在事务内校验，唯一性测试两种实现都需通过。rating 的两条部分唯一索引解决了 `participant_id IS NULL` 时 NULL 不参与唯一约束的问题。

### 13.4 与平台能力的关联口径

| 平台能力 | 关联方式 | 写入方 | 约束 |
|---|---|---|---|
| `tasks` | `doc_ref_type='performance_review'`、`doc_ref_id=str(review.id)`、`doc_ref=review.review_no`；`type='review'\|\|'approval'`；`task_kind ∈ {SELF_EVAL, MANAGER_EVAL, PARTICIPANT_FEEDBACK, EMPLOYEE_ACK, APPROVAL}`；`executor_assignee=user_id`（字符串）；上下文放 `inputs` JSON（`review_id/cycle_id/employee_id/participant_id`） | `performance_service` / `performance_admin_service`；审批走 `ApprovalTaskService.create_task(object_type='performance_review', record_id=review.id, ...)` | 不把 `employee_id` 塞进 `executor_resource_id`（其语义是资源主数据）；任务不建新表、不复用为业务主存储 |
| 审批元数据 | 注册 `performance_review` 的审批元数据（决策动作 `approve/reject`、`context_object.object_type='performance_review'`） | 迁移/种子 | 审批回调为 `approve/reject` 唯一写入口；同一评审审批在途判重由 `ApprovalTaskService` 按 `doc_ref_type/doc_ref_id` 负责 |
| `attachment_links` | `target_type ∈ {goal, performance_review, performance_feedback}`；`target_id` 为对应主键；`link_role` 如 `EVIDENCE`/`ATTACHMENT` | 各服务 | 读取时按所属对象权限裁剪；删除对象仅解除展示，附件本体走平台口径 |
| `notification_*` / outbox | 消费 §9.1 事件，同一事务写 outbox | 服务层 | 通知失败不回滚业务；重试由平台投递 |
| 审计 | 复用 `audit_aspect` + 业务级审计（状态流转/覆盖/校准改档/级联/转移经理） | 服务层 | 审计记录前值/后值/操作人/原因/时间 |
| `employee_data_scope` / 组织成员投影 | 经理链路按 `employees.manager_employee_id` 递归；HR 按 `org_id` 子树 | 查询层 | 只用同一裁剪函数，不复制第二套规则 |
| `skills` / `skill_requirement` / `person_skill` | 生成 COMPETENCY item 时只读查询 | `performance_admin_service` | 不回写 `person_skill.level`（D20） |
| `skills` / `orgs` / `positions` / `employees` / `assignments` | 目标归属、评审对象、快照源 | 各服务 | 写入时校验存在/启用；不建冗余主数据副本 |
| 编号 `number_sequences` | key：`GOAL`、`PR`、`CAL`；`goal_no='GOAL-<n>'`、`review_no='PR-<n>'`、`session_no='CAL-<n>'` | 服务层同事务取号 | 并发生成冲突重试；允许回滚空洞（D38） |

---

## §14 端到端流程细化

### 14.1 主链路总览

```text
[准备] 目标(ORG/POSITION/EMPLOYEE) 发布 · 模板激活 · 周期启动
          │
          ▼
[生成] generate_reviews(cycle, 组织范围) ──快照员工/经理/组织/岗位
          │                              ──带入 GOAL/COMPETENCY items（锁目标）
          ▼
[评审] DRAFT ─start─▶ SELF_EVAL ─submit_self─▶ MANAGER_EVAL ─submit_manager─▶
       ├─(is_participant_enabled) PARTICIPANT_FEEDBACK ─全部终态─▶
       ├─(is_approval_required) PENDING_APPROVAL ─approve─▶
       └─▶ SHARED ─(is_employee_ack_required? acknowledge : 自动)─▶ COMPLETED
          │
          ├─▶ [校准] calibration_session: DRAFT → OPEN →(调整)→ SUBMITTED ──回写 calibrated_level_id
          └─▶ [消费] /performance/results（仅 COMPLETED）
```

> 关键不变量：**先有评审、后校准、再消费**；校准只写 `calibrated_level_id`，不改经理评分与 `rating_level_id`。

### 14.2 目标流程（创建 → 发布 → 对齐 → 级联 → 进度）

| 步骤 | 前置校验 | 事务内动作 | 失败分支 |
|---|---|---|---|
| 创建目标 `POST /goals` | owner 存在且启用（ORG/POSITION/EMPLOYEE）；`period_end >= period_start`；`weight` 空或 >0；`parent_goal_id` 存在且可见｜同树 | 生成 `goal_no`；`status=DRAFT`；`is_locked=0`；写审计 | owner 无效 422；周期非法 422；父目标不存在/不可见 403/422 |
| 对齐（创建时或 `PUT /goals/{id}`） | 父目标 ≠ 自身；从新父向上追溯不得回到自身；父子 `owner_type` 不限，但父必须对操作者可见 | 更新 `parent_goal_id`；若 `is_locked=1` 拒绝（锁定字段） | 成环 422 `GOAL_CYCLE_DETECTED`；锁定 409 `PERF_GOAL_LOCKED` |
| 发布 `POST /goals/{id}/publish` | `DRAFT`；标题非空 | `DRAFT→ACTIVE`；写 `performance.goal.published` | 非 DRAFT 409 |
| 级联 `POST /goals/{id}/cascade` | 源目标 `ACTIVE/AT_RISK`；目标列表 ≤500 且去重；每个目标 owner 存在启用；操作者对源与目标 owner 均有写权限 | 逐目标创建 `source_type=CASCADE, source_goal_id=id, parent_goal_id=源.id`（若同级同周期），`status=DRAFT`；返回 `created/skipped(原因)`；源目标不变 | 单条失败不阻断其余（逐条事务或汇总返回）；`skipped` 记原因 |
| 进度 `POST /goals/{id}/progress` | 操作者为 owner 本人/上级经理/HR；`0 <= progress_pct <= 100`；`current_value/unit` 可空；若同时传 `status`，必须命中 §5.1 允许转移 | 更新 `progress_pct/current_value`（`is_locked` 不阻止）；写审计；`progress_pct` 超界 422 | 锁定字段被改 409；状态非法转移 409 |
| 取消 `POST /goals/{id}/cancel` | 非 `CANCELLED`；有级联子目标时允许取消（子目标不联动）；被评审引用时允许取消（item 快照保留） | `status=CANCELLED`；写原因/审计 | 已 `CANCELLED` 409 |

### 14.3 模板激活 → 周期启动 → 批量生成评审

**模板激活 `POST /performance/templates/{id}/activate`**（任一项不满足 422 `PERF_TEMPLATE_WEIGHT_INVALID` 或结构化明细）：
1. 状态为 `DRAFT`；`scale_id` 指向启用量表且量表至少 1 档；
2. 恰好 1 个 `SUMMARY` 分区；至少 1 个 `GOAL` 或 `COMPETENCY` 分区；每种 `section_type` 至多 1 个；
3. 若 `calc_method=WEIGHTED_AVERAGE`：非 SUMMARY 分区 `weight` 均 >0 且合计 = 100（±0.01）；SUMMARY `weight` 为空/0；
4. `template_type` 与流程开关为合法取值；
5. 通过后 `DRAFT→ACTIVE`，写审计。

**周期启动 `POST /performance/cycles/{id}/start`**：
1. 周期 `DRAFT`；`template_id` 指向 `ACTIVE` 模板；`period_end >= period_start`；
2. `DRAFT→ACTIVE`，写 `started_at`；写审计/事件。

**批量生成 `POST /performance/cycles/{id}/generate-reviews`**（同步、分页可重试、幂等）：

```text
candidates = 启用员工
             ∩ 存在覆盖 cycle.period_start 的生效任职(assignment)
             ∩ (cycle.org_id IS NULL OR 员工组织 ∈ cycle.org_id 子树)
             − 已存在非 CANCELLED 评审的 (cycle_id, employee_id)
for each emp in candidates (按 employee_id 升序):
    review = insert performance_reviews(
        review_no=取号('PR'), cycle_id, template_id=cycle.template_id,
        employee_id=emp.id, assignment_id/org_id/position_id/manager_employee_id=快照,
        status='DRAFT')
    若 manager_employee_id 为空 -> warnings.append({employee_id, 'NO_MANAGER'})
    build_review_items(review, cycle, template)   # 见 §6.5 / §6.6
return {created, skipped, warnings}
```

- 幂等：部分唯一索引 `ux_reviews_cycle_emp_active` 兜底并发；冲突即记为 `skipped(reason=EXISTS)`；
- `build_review_items` 只在评审生命周期内调用（生成/早期增删）；GOAL item 写入后立即置 `goals.is_locked=1`（同事务）；
- 单员工失败（如快照异常）记录 `skipped` + reason，不中断整批；每批建议 ≤500 人，由调用方分页。

### 14.4 评审主流程动作契约

> 约定：所有状态迁移用 `UPDATE ... WHERE id=? AND status=?`（CAS）并在**同一事务**写审计 + outbox；受影响 0 行返回 409 `PERF_REVIEW_INVALID_STATE`。

| 动作 | 前置 | 事务内步骤 | 任务/事件/通知 | 典型失败 |
|---|---|---|---|---|
| `generate` | 周期 `ACTIVE`；HR 权限 | 插入 review（`DRAFT`）+ 快照 + items；锁目标 | 不建任务；`performance.review.created`（汇总） | 周期非 ACTIVE 409；重复跳过 |
| `start` | 周期 `ACTIVE`；review `DRAFT` | 若 `is_self_eval_enabled=1` → `SELF_EVAL`，否则 → `MANAGER_EVAL`；写审计 | 建自评任务（或直接建经理任务）+ 通知 | 无经理且需经理任务 → 409 `PERF_MANAGER_MISSING`（先 `transfer_manager`） |
| `submit_self_eval` | review `SELF_EVAL`；操作者=员工本人或 HR 代办权限；任务归属校验 | upsert `SELF` ratings（可只填 comment）；`status→MANAGER_EVAL`；写 `self_submitted_at` | 关自评任务；建经理任务；关旧任务写原因 | 任务非本人 403；状态不符 409 |
| `request_participant`（M1 用 `add_participant`） | review `MANAGER_EVAL`；模板 `is_participant_enabled=1`；操作者=经理快照本人/HR；participant ≠ 评审员工；同一人同角色不重复 | 插入 participant（`REQUESTED`）；`requested_at`；不改 review 状态 | 建参与者任务 + 通知 | 模板未启用 422；重复 409/幂等返回已有 |
| `submit_participant_feedback` | 操作者=该 participant 本人；participant `IN (REQUESTED, IN_PROGRESS)`；review 处于 `PARTICIPANT_FEEDBACK`（或无状态任务时由经理提交后进入） | upsert `PARTICIPANT` ratings（`participant_id` 必填，D28）；participant → `SUBMITTED`；若全部参与者终态且 review 为 `PARTICIPANT_FEEDBACK` → 推进 `PENDING_APPROVAL` 或 `SHARED`（按审批开关） | 关参与者任务；审批任务/共享通知 | 越权 403；状态不符 409 |
| `decline_participant` | 同参与者本人；participant 非终态 | participant → `DECLINED`；写 `decline_reason`；若全部终态则推进 | 关任务 | 已终态 409 |
| `submit_manager_eval` | review `MANAGER_EVAL`；操作者=经理快照本人或 HR 代办权限；任务归属校验 | 校验必填分区 item 的 `MANAGER` 评分完整；计算分数（§6.2/6.3）；写 `calculated_score/overall_score/rating_level_id/manager_submitted_at`（`MANUAL` 写 `overall_score/rating_level_id`）；状态推进：有待处理 participant → `PARTICIPANT_FEEDBACK`；否则若 `is_approval_required` → `PENDING_APPROVAL`；否则若 `is_employee_ack_required` → `SHARED`（建确认任务）；否则直接 `SHARED+COMPLETED`（写 `shared_at/acknowledged_at/completed_at`） | 关经理任务；按分支建后续任务/审批任务；发事件（共享/完成） | 缺评分 422 `PERF_MANAGER_RATING_REQUIRED`；状态不符 409 |
| `approve` | review `PENDING_APPROVAL`；操作者=审批任务 `executor_assignee` 或 `performance_review:approve` | 写审批结果；状态 → `SHARED`（需员工确认则建确认任务；否则直接完成） | 关审批任务；共享通知 | 非审批人 403；状态不符 409 |
| `reject` | 同上 | 写退回原因（审计/审批记录）；状态 → `MANAGER_EVAL`；保留已提交评分与 `calculated_score`；**清空 `manager_submitted_at`**，待经理修订后重新提交 | 关审批任务；重建经理任务 | 无退回原因 422 |
| `acknowledge` | review `SHARED`；操作者=员工本人 | `acknowledged_at=now`、`completed_at=now`；`status→COMPLETED` | 关确认任务；发 `performance.review.completed` | 状态不符 409 |
| `cancel`（HR） | `DRAFT/SELF_EVAL/MANAGER_EVAL/PARTICIPANT_FEEDBACK/PENDING_APPROVAL/SHARED`（`COMPLETED` 需先 `reopen` 再 `cancel`） | 写 `cancel_reason/cancelled_at`；`status→CANCELLED` | 关闭/取消所有未完成任务；写审计 | 缺原因 422；`COMPLETED`/已取消 409 |
| `reopen`（HR） | review `COMPLETED` 或 `CANCELLED` | `status→MANAGER_EVAL`；清 `completed_at/shared_at/acknowledged_at/manager_submitted_at` 与 `calibrated_level_id`；保留 `calculated_score/overall_score/rating_level_id` 与 placement 历史；写原因/审计 | 重建经理任务；关闭旧任务 | 缺原因 422；非终态 409 |
| `transfer_manager`（HR） | review 非 `CANCELLED`；新经理为启用员工且 ≠ 原经理 | 更新 `manager_employee_id`；审计记录前后值 | 取消原经理未完成任务；按当前状态给新经理重建任务（`SELF_EVAL` 阶段仅当自评完成后才建经理任务） | 新经理无效 422；无变化幂等 |
| `override_score`（HR） | review 非 `CANCELLED` 且 `manager_submitted_at` 已有值 | 校验口径：必填 `override_reason`；传 `overall_score` 须在量表 min–max 内（2 位）；或直接传 `rating_level_id`（属模板量表）；若只传 level 则 `overall_score=level.score`；写 `overall_score/rating_level_id`（**不改 `calculated_score`**）；写审计（前值/后值/原因/操作人） | 不发独立事件；可选通知经理 | 缺原因 422；越界 422；无经理提交 409 |

### 14.5 360 参与者子流程（状态与任务）

```text
经理在 MANAGER_EVAL:
  add_participant → participant(REQUESTED) + task(360反馈)
参与者:
  submit → participant(SUBMITTED) + 写 PARTICIPANT ratings（该参与者对所有 item）
  decline → participant(DECLINED)
经理 submit_manager_eval 且存在 participant 未终态 → review → PARTICIPANT_FEEDBACK
每个参与者提交/拒绝后:
  若全部参与者 ∈ {SUBMITTED, DECLINED, CANCELLED}:
      review → PENDING_APPROVAL（需审批）| SHARED（免审批）
```

- 参与者不能增删 item、不能看其他评分；参与者在 `PARTICIPANT_FEEDBACK` 阶段提交的，按同一条推进规则检查；
- 经理在 `SELF_EVAL/MANAGER_EVAL` 可取消单个参与者（`CANCELLED`，写原因），取消后关闭其任务；已提交的保留只读；
- 评审被 `reopen` 到 `MANAGER_EVAL` 时：已 `SUBMITTED` 的参与者保留记录与评分，不再重新邀请；如需重新邀请由经理新增（同人同角色已存在则跳过）。

### 14.6 校准流程

| 步骤 | 前置 | 事务内动作 | 失败/说明 |
|---|---|---|---|
| `create_session` | 周期存在；`axis_mode=PERFORMANCE`（或先建 DRAFT） | 插入 `DRAFT` 场次；`session_no=取号('CAL')` | — |
| `open` | 场次 `DRAFT`；周期 `ACTIVE`；`axis_mode=PERFORMANCE`；操作者 `calibration_session:manage` 且为 facilitator/HR | `DRAFT→OPEN`；写 `opened_at`；扫描 `scope_org_id` 内 `manager_submitted_at IS NOT NULL AND completed_at IS NULL AND status <> 'CANCELLED'` 的评审，插入 placement（`original_level_id=review.rating_level_id`，`calibrated_level_id=null`）；校验每档有 `band_code` | `axis_mode=PERFORMANCE_POTENTIAL` → 422 `PERF_CALIBRATION_AXIS_UNSUPPORTED`；档位缺 `band_code` → 422；周期非 ACTIVE 409；重复 open 409 |
| `sync` | 场次 `OPEN` | 补入新满足条件的评审（已存在的不动、不删除） | 已 `SUBMITTED` 409 |
| `update_placement` | 场次 `OPEN`；placement 存在且评审未完成/未取消 | 更新 `calibrated_level_id/reason`；若 `calibrated_level_id` 非空且 `!= original_level_id`，`reason` 必填；写 `adjusted_at` + 审计 | 缺 reason 422；评分档不属于量表 422；场次只读 409 |
| `submit` | 场次 `OPEN`；所有改档 placement 均有 reason | 单事务内 `OPEN→SUBMITTED`，写 `submitted_at`；逐 placement 回写：目标评审仍满足 `manager_submitted_at IS NOT NULL AND completed_at IS NULL AND status <> 'CANCELLED'` 时，`reviews.calibrated_level_id = COALESCE(placement.calibrated_level_id, placement.original_level_id)`；不满足的记入 `skipped`；写审计（前后值）+ 事件 `performance.calibration.submitted` | 缺 reason 422；已提交 409；`skipped` 不报错 |
| `cancel` | 场次 `DRAFT/OPEN` | `→CANCELLED`；不回写；placement 保留只读 | 已 `SUBMITTED` 409 |
| 员工/经理可见性 | — | 任何角色（除校准权限/HR）不可见场次与 placement；校准不改经理评分、`rating_level_id`、`overall_score` | 越权 403 |

### 14.7 反馈流程

| 类型 | 发起 | 初始状态 | 可见性默认 | 变更 |
|---|---|---|---|---|
| `ANYTIME` | 提供者本人（`provider`）对同事（`subject`） | 创建即 `SUBMITTED`（`body` 必填） | `PUBLIC` | 可被 subject/经理/HR 按可见性读；无编辑/删除接口（M1） |
| `REQUESTED` | `subject` 本人、其经理或 HR | `REQUESTED`（生成一条任务/待办通知，如平台支持） | 发起时指定 | 提供者 `submit`（`SUBMITTED`，`body` 必填）或 `DECLINED`（须 `decline_reason`） |
| `REVIEW` | 经理在 `MANAGER_EVAL` 阶段绑定本评审 | `SUBMITTED` | 发起时指定 | 读取时与评审共享区展示（按可见性从高到低裁剪） |

### 14.8 任务联动与审批回调契约

| 时机 | 任务动作 | 幂等键 |
|---|---|---|
| `start` | 建 `SELF_EVAL` 或 `MANAGER_EVAL` 任务 | `(type='review', doc_ref_type='performance_review', doc_ref_id=review.id, task_kind, executor_assignee, status NOT IN terminal)` |
| `submit_self_eval` | 关 `SELF_EVAL`，建 `MANAGER_EVAL` | 同上 |
| `add_participant` | 建 `PARTICIPANT_FEEDBACK` 任务（按 participant 维度：`inputs.participant_id`） | 同上 + `inputs.participant_id` |
| `submit_manager_eval` → 需审批 | `ApprovalTaskService.create_task(object_type='performance_review', record_id=review.id)`；审批人由取人器解析（M1 默认取经理的上级；解析不到回落给 `performance_review:approve` 权限持有者/HR） | 平台按 `doc_ref_type + doc_ref_id` 判重 |
| `submit_manager_eval` → 需确认 / `approve` → 需确认 | 建 `EMPLOYEE_ACK` 任务 | 同任务幂等键 |
| `approve` / `reject` | 关审批任务；`reject` 重建 `MANAGER_EVAL` | 审批回调为唯一入口；重复回调幂等（状态已不是 `PENDING_APPROVAL` 直接返回当前状态） |
| `acknowledge` / 免确认完成 | 关确认任务（若有）；评审 `COMPLETED` | — |
| `cancel` / `reopen` / `transfer_manager` | 统一调用 `close_open_review_tasks(review_id, except_kinds=…)`：取消/关闭未完成任务，写关闭原因；按新状态重建需要的任务 | 任务状态 CAS；并发安全 |

---

## §15 业务逻辑与判定算法

### 15.1 目标树成环校验

```python
def assert_no_cycle(goal_id, new_parent_id):
    if new_parent_id is None:
        return
    if new_parent_id == goal_id:
        raise validation('PERF_GOAL_CYCLE_DETECTED', 422)
    cur = new_parent_id
    seen = set()
    while cur is not None:
        if cur == goal_id or cur in seen:
            raise validation('PERF_GOAL_CYCLE_DETECTED', 422)
        seen.add(cur)
        cur = fetch_parent_id(cur)   # SELECT parent_goal_id FROM goals WHERE id = ?
```

- 校验在写 `parent_goal_id` 前执行（创建与更新同一路径）；`parent_goal_id` 是自引用 FK，删除父目标时由服务层拦截（有子目标禁删）。
- 级联默认把新目标挂到源目标下（若源目标与目标同周期同 owner 类型），同样跑本校验（源目标树与目标无交集，不构成环）。

### 15.2 目标可见性判定（读）与可写判定

**读可见性**（`can_read_goal`，按以下顺序，命中即返回）：

| 顺序 | 条件 | 结果 |
|---|---|---|
| 1 | 操作者是 HR 且 `goal.org_id` 在 `employee_data_scope` 范围内（或 `goal:manage_org` 全局） | 可读 |
| 2 | 操作者是 owner 本人（`owner_type=EMPLOYEE` 且 `employee_id=owner_id`；或 `owner_type=POSITION/ORG` 的负责人） | 可读 |
| 3 | 操作者属于 owner 的经理链（owner 为 EMPLOYEE 时沿 `manager_employee_id` 向上）；owner 为 ORG/POSITION 时其归属组织负责人 | 可读（`PRIVATE` 也可见） |
| 4 | `visibility=COMPANY` | 可读（只读） |
| 5 | `visibility=ORG_TREE` 且操作者管理的组织与 `goal.org_id` 同子树 | 可读 |
| 6 | 其他 | 不可读（403 或列表过滤掉） |

**写权限**（`can_write_goal`）：

| owner_type | 谁可写 |
|---|---|
| `EMPLOYEE` | owner 本人（创建/维护本人目标）；owner 的经理链（创建/分配/级联/调权）；HR（范围内）；`goal:manage_org`（组织级管理） |
| `POSITION` / `ORG` | 仅 `goal:manage_org` 权限者与 HR（范围内） |
| 任何 | `is_locked=1` 时只有进度/状态可写（白名单见 15.3）；`CANCELLED` 一律不可写（除读取） |

- `visibility` 只影响读；写始终按上表。`PRIVATE` 目标对同级/上级其他经理不可见，但 HR 按数据范围可读。
- 列表查询把上述规则编译成 SQL 谓词（owner/经理链 EXISTS/子树范围）；详情接口对同一函数的结果负责，禁止 UI-only 隐藏。

### 15.3 目标锁定字段白名单

| 类别 | 字段 |
|---|---|
| **锁定后仍可改** | `progress_pct`、`current_value`、`status`（按 §5.1 允许转移） |
| **锁定后禁改**（返回 409 `PERF_GOAL_LOCKED`） | `title`、`description`、`goal_type`、`owner_type`、`owner_id`、`org_id`、`parent_goal_id`、`period_start`、`period_end`、`metric_name`、`target_value`、`unit`、`progress_direction`、`weight`、`visibility`、`source_type`、`source_goal_id` |
| **任何状态** | `goal_no`、`id`、`created_*` 不可改；`is_locked` 只由服务置位（生成 item 时置 1，不提供手动清零接口；如需解锁只能删评审 item 或取消评审，M1 不做解锁） |

### 15.4 评分计算边界规则（`performance_score.py` 必须覆盖）

| 场景 | 处理 |
|---|---|
| 某 item 无 `MANAGER` 评分 | 不进入该 section 的分母；必填校验在 `submit_manager_eval` 先行拦截（`PERF_MANAGER_RATING_REQUIRED`） |
| 某 section 全部 item 无 `MANAGER` 评分 | 该 section 不参与 overall，按参与 section 重新归一化；若没有任何参与 section → 422（兜底） |
| 同一 item 存在多条 `MANAGER` 评分（经理转移后新旧经理各一条） | **只取 `rater_employee_id = review.manager_employee_id` 的那条**；旧经理记录保留为历史，不参与计算 |
| `item.weight` | 必填 >0；`GOAL` 默认 `COALESCE(goal.weight, 1)`；`COMPETENCY` 默认 1；不要求同分区合计 100 |
| 中间精度与舍入 | section 分与 raw 中间保留 4 位小数；最终 `overall_score` / `calculated_score` 用 `ROUND_HALF_UP` 量化 2 位 |
| 评级映射 | `map_score_to_level(scale_id, overall_score)`：在 `rating_scale_levels` 中取 `|level.score − overall_score|` 最小者；等距取 `score` 较小者；超出量表范围仍取最近档 |
| 量表无档位 | 模板不可激活；运行时若量表被破坏 → 422 `PERF_SCALE_LEVEL_MISSING` |
| `MANUAL` 提交 | 允许只传 `rating_level_id`（→ `overall_score=level.score`）或只传 `overall_score`（→ 映射 `rating_level_id`）；两者都传时校验 `|overall_score − level.score| < 0.005`，否则 422；`calculated_score` 留空 |
| `override_score` | 规则同 `MANUAL` 的两参数校验；必填 `override_reason`；只在 `manager_submitted_at IS NOT NULL` 后允许；不改 `calculated_score` |
| 空评论 | `comment` 可空；`rating_level_id` 按必填分区/item 校验（见 §4.7/§7.2） |
| 已提交后修改评分 | `MANAGER_EVAL` 之外一律 409（CSV 只读）；只有 `reopen` 回到 `MANAGER_EVAL` 后重新可编辑，重新提交时重算覆盖 `calculated_score/overall_score/rating_level_id` |

### 15.5 有效评级决策表

| `rating_level_id`（经理分/覆盖） | `calibrated_level_id` | `overall_score` | `effective_level_id`（对外） | `calculated_score` | 说明 |
|---|---|---|---|---|---|
| A | NULL | X | A | X | 常规 |
| A | B | X | B | X | 校准已提交；分数不变 |
| C（override 后） | B | Y | B | 原值 | 校准优先于覆盖（D35）；覆盖记录保留在审计 |
| C（override 后） | NULL | Y | C | 原值 | `override_score` 生效 |
| A | NULL（reopen 清空） | X | A | 原值 | 重开后有效评级回落，经理重提后重算 |
| A | B（旧场次） | X | B | X | 直到重开或新场次提交覆盖 |

> 展示口径：员工/经理见 `effective_level_id`（前台叫"最终评级"），不暴露校准来源；`rating_level_id/calibrated_level_id/override_reason` 仅 HR/校准负责人可见。

### 15.6 评审详情字段级裁剪矩阵

图例：✅ 返回｜◐ 条件返回（见表后注）｜❌ 不返回（序列化层剔除，不依赖前端隐藏）

| 字段组 | 员工（共享前） | 员工（`SHARED/COMPLETED`） | 经理 | 参与者 | 审批人 | 校准负责人 | HR |
|---|---|---|---|---|---|---|---|
| 基本信息（编号/周期/员工/经理/状态/时间线） | ✅ | ✅ | ✅ | ◐（仅编号/周期/对象姓名/状态） | ✅ | ✅ | ✅ |
| items（快照/权重） | ✅ | ✅ | ✅ | ✅（D28） | ✅ | ✅（只读） | ✅ |
| `SELF` 评分/评论 | ✅ | ✅ | ✅ | ❌ | ✅ | ❌ | ✅ |
| `MANAGER` 评分/评论 | ❌ | ◐（仅 `is_visible_to_employee=1` 的分区） | ✅ | ❌ | ✅ | ❌ | ✅ |
| `PARTICIPANT` 评分/评论 | ❌ | ❌ | ✅（M1 经理可见） | ◐（仅本人） | ✅ | ❌ | ✅ |
| `calculated_score` | ❌ | ❌ | ✅ | ❌ | ✅ | ✅ | ✅ |
| `overall_score` / `rating_level_id` | ❌ | ◐（`overall_score` ✅；`rating_level_id` ❌） | ✅ | ❌ | ✅ | ✅ | ✅ |
| `calibrated_level_id` / 校准场次 | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ |
| `effective_level_id` | ❌ | ✅ | ◐（`COMPLETED` 后 ✅） | ❌ | ◐（`SHARED/COMPLETED` 后 ✅） | ✅ | ✅ |
| `override_reason` | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ |
| 反馈（`performance_feedbacks`） | ◐（subject=本人且 `PUBLIC`） | ◐ 同左 | ◐（下属且 `PUBLIC/MANAGER_ONLY`） | ❌ | ◐（仅 `PUBLIC`） | ❌ | ✅（`CONFIDENTIAL` 需 `read_confidential`） |
| 待办任务 | ◐（仅本人相关） | ◐ 同左 | ◐（经理任务） | ◐（本人任务） | ◐（审批任务） | ❌ | ✅（范围内） |
| 审计轨迹 | ❌ | ❌ | ❌ | ❌ | ❌ | ✅（校准相关） | ✅ |

- 注 1：员工在 `SHARED` 之前一律不返回任何 MANAGER/汇总/评级字段（含 `overall_score / rating_level_id / calculated_score / effective_level_id`）；`DRAFT/SELF_EVAL` 只返回本人自评与 items。
- 注 2：参与者只返回本评审的 items、本人评分/评论，不返回他人评分、汇总、评级、反馈。
- 注 3：审批人只返回评审摘要（items、自评、经理评分/评论、计算分/评级）；不返回 `CONFIDENTIAL/MANAGER_ONLY` 反馈与校准信息。
- 注 4：HR 的"范围内"= `employee_data_scope` + `org_id` 子树；范围外返回 403（不返回空对象）。

### 15.7 状态 CAS 与幂等

```sql
-- 评审状态迁移（每次流转一条 CAS）
UPDATE performance_reviews
   SET status = :to_status, updated_at = :now
 WHERE id = :id AND status = :from_status;
-- affected_rows != 1 -> raise 409 PERF_REVIEW_INVALID_STATE
```

- 目标、周期、模板、校准场次同模式；并发下由数据库行级写串行化保证只有一个成功。
- 幂等：
  - `generate_reviews`：以 `(cycle_id, employee_id)` 非 CANCELLED 部分唯一索引兜底；重复调用不重复建评审/不重复锁目标（已存在 item 跳过）；
  - `approval` 回调：若评审已不在 `PENDING_APPROVAL` 且已是目标下游状态，按当前状态返回 200（幂等重放）；否则 409；
  - `calibration submit`：CAS `OPEN→SUBMITTED` 成功者才执行回写，重复提交 409；
  - 任务创建：按 §14.8 幂等键先查后建，事务内建任务 + 业务写入。

### 15.8 数据一致性不变量（Invariants）

| # | 不变量 |
|---|---|
| I1 | 同一 `(cycle_id, employee_id)` 至多 1 条非 `CANCELLED` 评审 |
| I2 | `review.status=COMPLETED ⇒ completed_at IS NOT NULL AND manager_submitted_at IS NOT NULL AND rating_level_id IS NOT NULL` |
| I3 | `review.status IN (SHARED, COMPLETED) ⇒ shared_at IS NOT NULL` |
| I4 | `review.template_id = cycle.template_id`（生成时快照一致） |
| I5 | 存在 `item(item_type=GOAL, ref_id=g.id)` ⇒ `g.is_locked=1` |
| I6 | `items.section_id` 的 `template_id = review.template_id`，且 `item_type` 与 section 类型一致（GOAL→GOAL、COMPETENCY→COMPETENCY） |
| I7 | `ratings.rating_level_id` 属于 `template.scale_id`；`MANAGER` 行 `rater_employee_id ∈ {review.manager_employee_id, 历史经理}`；`PARTICIPANT` 行 `participant_id` 非空且属本评审 |
| I8 | `calculated_score` 只由 `submit_manager_eval`（首次/重提）写；`override_score`、校准、`transfer_manager` 均不改它 |
| I9 | `calibrated_level_id IS NOT NULL ⇒` 存在 `placement` 关联到已 `SUBMITTED` 场次或历史场次；`reopen` 清空 `calibrated_level_id` 但保留 placement |
| I10 | `placement.original_level_id = review.rating_level_id` 在 `open/sync` 快照时成立；`placement.calibrated_level_id` 空或属 `template.scale_id` |
| I11 | `feedback.provider_employee_id != subject_employee_id`；`feedback_type=REVIEW ⇒ review_id NOT NULL 且 subject=review.employee_id` |
| I12 | 每评审 × `task_kind` × `executor_assignee` 至多 1 条未完成任务（`tasks.status` 非终态） |

---

## §16 边界场景与错误码矩阵

| # | 场景 | 期望行为 | 错误码 / HTTP |
|---|---|---|---|
| E01 | 重复调用 `generate-reviews` | 已存在非 CANCELLED 评审跳过，不重复生成；返回 `skipped` | 200 + `skipped[]` |
| E02 | 生成时员工无经理 | 仍生成 `DRAFT` 评审，`manager_employee_id=NULL`，返回 `warnings[NO_MANAGER]` | 200 + `warnings` |
| E03 | 无经理评审执行 `start` 需进入经理评估 | 拒绝，要求先 `transfer_manager` 或补经理数据 | 409 `PERF_MANAGER_MISSING` |
| E04 | 生成时员工无任何目标 | 生成评审，GOAL 分区 0 item；提交时该分区跳过（warning） | 200（warning） |
| E05 | COMPETENCY 分区无匹配 `skill_requirement` | 分区为空，提交跳过；不报错 | 200（warning） |
| E06 | 目标周期与评估周期无交集 | 不带入评审 item；目标本身仍可维护 | — |
| E07 | `parent_goal_id` 成环/自引用 | 拒绝并保持原值 | 422 `PERF_GOAL_CYCLE_DETECTED` |
| E08 | `is_locked=1` 目标修改定义字段 | 拒绝 | 409 `PERF_GOAL_LOCKED` |
| E09 | `progress_pct` >100 或 <0 | 拒绝（不静默 clamp） | 422 |
| E10 | 级联目标列表有重复/含已取消目标/超 500 | 去重后逐条处理；超限拒绝；无效 owner 记 skipped | 422（超限/结构非法）；其余 200 + skipped |
| E11 | 模板激活权重合计 ≠100 或分区类型不合规 | 拒绝并返回明细 | 422 `PERF_TEMPLATE_WEIGHT_INVALID` |
| E12 | 模板 ACTIVE 后修改关键计分字段/分区 | 拒绝；需要新模板复制新版本 | 409 |
| E13 | 被周期引用的模板删除；被模板引用的量表删除 | 拒绝 | 409（引用 restrict） |
| E14 | 周期存在非终态评审时 `close` | 拒绝并返回阻塞计数 | 409 + `{blocking_count}` |
| E15 | 周期 `CLOSED` 后再 `generate-reviews` / 编辑评审 | 拒绝 | 409 |
| E16 | 员工自评由非本人且无管理权限调用 | 拒绝 | 403 |
| E17 | 经理评估缺必填分区/item 评分 | 拒绝，不推进 | 422 `PERF_MANAGER_RATING_REQUIRED` |
| E18 | 经理提交后员工在 `SHARED` 前直连评审详情 | 200 但序列化剔除经理评分/汇总/评级 | 200（裁剪后 JSON） |
| E19 | 参与者查看他人评分 / 非本评审 | 拒绝或裁剪为空 | 403 / 裁剪 |
| E20 | 参与者 = 评审对象本人；重复邀请同人同角色 | 拒绝 / 幂等返回已有 | 422 / 200 |
| E21 | 参与者拒绝后经理仍等其提交 | 全部终态判定把 `DECLINED` 视为终态，流程继续 | — |
| E22 | 审批人 `reject` 无原因 | 拒绝 | 422 |
| E23 | 审批回调重复（已 `SHARED`/`COMPLETED` 再收到 `approve`） | 幂等返回当前评审摘要 | 200 |
| E24 | 员工确认后（`COMPLETED`）再改评分 | 拒绝 | 409 |
| E25 | HR `reopen` 缺原因；对非终态 `reopen` | 拒绝 | 422 / 409 |
| E26 | `reopen` 后有效评级：原校准值被清、回落到 `rating_level_id` | 已按 §15.5 实现；placement 历史保留 | — |
| E27 | `override_score` 缺原因 / 越界 / 经理尚未提交 | 拒绝 | 422 / 422 / 409 |
| E28 | `transfer_manager` 后旧经理任务与评分 | 旧任务取消；旧经理评分保留为历史；计算只取当前经理评分；新经理可重评并重提 | — |
| E29 | 校准场次 `open` 时 `axis_mode=PERFORMANCE_POTENTIAL` | 拒绝 | 422 `PERF_CALIBRATION_AXIS_UNSUPPORTED` |
| E30 | 校准 `open` 时所用评级档缺 `band_code` | 拒绝并提示补量表配置 | 422 |
| E31 | 校准 `open` 时周期内经理尚未提交任何评审 | 允许打开，placements 为空；后续 `sync` 补入 | 200 |
| E32 | 校准 `submit` 时评审已 `COMPLETED/CANCELLED` 或已重开（`manager_submitted_at IS NULL`） | 跳过该 placement，返回 `skipped[]`；不报错 | 200 + `skipped` |
| E33 | 校准 `submit` 有改档缺 `reason` | 拒绝，场次保持 `OPEN` | 422 |
| E34 | 校准 `cancel` 已 `SUBMITTED` 场次 | 拒绝（需新场次） | 409 |
| E35 | 同周期第二个校准场次提交 | 允许；覆盖 `reviews.calibrated_level_id`（以最近提交为准）并留前后值审计 | 200 |
| E36 | 反馈 `provider=subject`；`REVIEW` 缺 `review_id`；`SUBMITTED` 无正文 | 拒绝 | 422 / 422 / 422 |
| E37 | 无 `read_confidential` 的 HR 读 `CONFIDENTIAL` 反馈 | 拒绝；列表过滤 | 403 |
| E38 | 并发两次 `submit_self_eval`（或任何迁移） | 仅一次成功，另一次 CAS 失败 | 一成功；另 409 `PERF_REVIEW_INVALID_STATE` |
| E39 | 并发 `generate_reviews` 命中同一员工 | 部分唯一索引兜底；失败方记 skipped(EXISTS) | 200 + `skipped` |
| E40 | 员工停用后其评审仍流转（经理评/审批） | 允许经理/HR 推进；员工侧任务不可操作时由 HR 代办（`submit_self`/`acknowledge` 管理权限 + 审计） | — |
| E41 | 删除 `DRAFT` 且未被任何评审引用、无子目标的目标 | 允许物理删（`DELETE /goals/{id}`）；其余一律 `cancel` | 204；否则 409 |
| E42 | 评审详情/列表越权直连（非本人、非下属、非 HR 范围） | 403；不得返回被裁剪对象（避免枚举） | 403 |

> 本矩阵即 §11 AC 的补充用例来源，建议在 `meta/tests/api/test_performance_api.py` 与各 service 测试中按编号落用例（至少覆盖 E01、E02、E08、E14、E17、E18、E22、E25、E27、E32、E33、E38、E42）。

---

## §17 单一事实与元数据模型驱动落码细化

> 依据：[decision-hcm-performance-model-2026-12-15.md](decision-hcm-performance-model-2026-12-15.md)（D1–D16 / S1–S8 / M1–M10）。本节只写「怎么落」：唯一写入口、YAML 声明口径、迁移步骤、服务骨架、契约测试。
> 唯一清单不重复维护：**枚举组（23 组 + `active_status` 复用）以决策稿 §3.1 为准；13 BO 的 `display_name_field` / 菜单 / `transitions` / 自定义权限以决策稿 §3.2 为准**；本节不复写这两张表，避免第二事实源。落码后 YAML `enums` + 迁移 `NEW_ENUMS` 成为最终机器事实，契约测试保证与清单一致。

### 17.1 单一事实唯一写入口表

| 事实 | 唯一写函数（模块） | 禁止 | 校验/不变量 |
|---|---|---|---|
| `goals.status` | `goal_service._transition_goal(actor, goal, action, reason=None)`（CAS） | 任何 `UPDATE ... SET status=`；CRUD/导入直写 | §5.1 允许转移；YAML `readonly_always` |
| `goals.progress_pct / current_value` | `goal_service.update_progress()`（0–100、超界 422） | 在定义字段更新里顺带写进度 | D31；不自动改 `status` |
| `goals.is_locked` | `performance_admin_service._lock_goals_for_items(review_id)`（生成/加 GOAL item 同事务） | 接口入参、CRUD、手动解锁 | I5：有 GOAL item ⇔ `is_locked=1`；无解锁接口 |
| `performance_templates.status` / `performance_cycles.status` / `calibration_sessions.status` / `performance_review_participants.status` / `performance_feedbacks.status` | 各自服务 `_transition_*()`（CAS + 审计 + 事件） | 直写、批处理 SQL 改状态 | YAML `transitions` + `readonly_always` |
| `performance_reviews.status` | `performance_service._transition_review(actor, review, action, **kw)`（CAS） | 其他模块；UI 传 status | §5.2 迁移表；受影响 0 行 → 409 `PERF_REVIEW_INVALID_STATE` |
| `performance_reviews.calculated_score / overall_score / rating_level_id` | `performance_service.finalize_review_scores(review, calc_method, manual_input=None)`（内部调用 `performance_score.compute_scores`） | 控制器、校准、转移经理、批量脚本直接写分 | D8/D11；`calculated_score` 只此一处写，`override/校准/transfer` 不改 |
| `performance_reviews.calibrated_level_id` | `calibration_service.submit_session()`（单事务回写） | 场次内改档时直接写评审；`update_placement` 不碰 reviews | D9/I9；值为最近一次 `SUBMITTED` 场次 placement 的 `COALESCE(calibrated, original)` |
| `calibration_placements.calibrated_level_id / reason` | `calibration_service.update_placement()`（仅 `OPEN` 场次、改档必填 reason） | 其它入口 | 场次 `SUBMITTED` 后只读 |
| `performance_review_items` 增删 | `performance_admin_service.add_item/remove_item`（早期阶段、无 MANAGER 评分） | 通用 CRUD 直插 | D29；section 属同模板；加 GOAL item 同事务调 `_lock_goals_for_items` |
| `performance_review_ratings` | 各评分动作内部 `upsert_rating()`（`submit_self_eval` / `submit_manager_eval` / `submit_participant_feedback`） | 通用 CRUD 直写 ratings | 部分唯一索引 + 角色与 `rater_employee_id` 一致校验 |
| 编号 `GOAL/PR/CAL` | `performance_admin_service.allocate_business_no(conn, key)`（`number_sequences` 同事务取号，冲突重试） | 代码内计数器、`MAX(no)+1`、日期拼号 | D10/D38；允许回滚空洞 |
| `tasks`（评审相关） | `performance_task_sync.sync_review_tasks(review)`（创建/幂等查重/关闭/重建） | 服务各处散写 tasks；任务状态反写 reviews | D5；幂等键见 §14.8；审批回调除外 |
| 有效评级（读） | `performance_score.effective_level(review)` 纯函数（COALESCE） | 建 `effective_level_id` 列或缓存表 | D7；序列化/结果契约/事件载荷现算 |
| 读裁剪 | `performance_service.serialize_review_for(actor, review)`、`goal_service.serialize_goal_for(actor, goal)`、`performance_feedback_service.serialize_feedback_for(actor, fb)` | 路由直接 `dict(row)` 返回；仅 UI 隐藏 | D12；§15.6 矩阵；通用 CRUD 不直出评审/反馈/校准 |

> 约定：所有 `_transition_*` 统一走 `apply_state` 风格的 CAS（`UPDATE ... WHERE id=? AND status=?`），事务内同时写审计与 outbox；事件载荷中的 `effective_level_id` 现算不落列。落码时若平台 `apply_state` 签名不匹配，保留「CAS + 审计 + 事件」三件套语义，不引入第二套状态写手。

### 17.2 YAML 声明口径（13 个 BO 共同约定）

- **文件**：`meta/schemas/goal.yaml`、`performance_cycle.yaml`、`performance_template.yaml`、`performance_template_section.yaml`、`performance_review.yaml`、`performance_review_participant.yaml`、`performance_review_item.yaml`、`performance_review_rating.yaml`、`performance_feedback.yaml`、`rating_scale.yaml`、`rating_scale_level.yaml`、`calibration_session.yaml`、`calibration_placement.yaml`（文件名/BO id 落码前对齐既有命名习惯）。
- **字段只读**：`status`（全部状态对象）、`goal_no`/`review_no`/`session_no`、`calculated_score`、`calibrated_level_id`、`is_locked`、`override_*`、时间戳类一律 `readonly_always`（由服务/动作写，CRUD 拒绝）。
- **多态字段**：`goals.owner_id`、`performance_review_items.ref_id` 不配单一 `value_help.target_bo`（M5）；YAML `description` 写明「按 `owner_type` / `item_type` 由服务解析」；服务提供 `resolve_owner_label()` / 使用 `title_snapshot` 展示。
- **`ui_view_config`**：13 对象全部写 `list`（`columns` 显式，禁裸 ID；至少 1 列非 ID 可读字段）/ `form.sections` / `detail.facets`；配置与明细对象 `skip_auto_menu: true`（并在 `category_config.auto_menu: false` 注明理由）。
- **`transitions`**：8 个状态对象的动作集合与 §5 / 决策稿 §3.2 一致；禁止在 YAML 里声明但服务未实现的「幽灵动作」（契约测试断言 `transitions` 动作集合 ⊆ 服务已注册动作表）。
- **权限**：自定义动作权限只写在 `seeds.permissions`（单段码）；`performance_result:read` 属路由权限，登记在路由元数据/种子并在契约测试里纳入集合断言。
- **枚举引用**：字段 `value_help`/枚举绑定引用的 `enum_type_id` 必须是 §3.1 的 `perf_*` 组或复用白名单 `active_status`。

### 17.3 服务模块落码骨架与调用关系

```text
goal_service.py
  ├─ create_goal / update_goal / publish_goal / cancel_goal / cascade_goal
  ├─ update_progress ──(显式 status 时)──▶ _transition_goal
  ├─ _transition_goal(actor, goal, action)   # 唯一写 goals.status
  ├─ assert_no_cycle / can_read_goal / can_write_goal / serialize_goal_for
  └─ 依赖: number_sequences 取号、audit、outbox

performance_admin_service.py
  ├─ create_template/update_template/activate_template（校验清单 §14.3）
  ├─ create_cycle/start_cycle/close_cycle/cancel_cycle
  ├─ generate_reviews → 建 review + 快照 + build_review_items → _lock_goals_for_items
  ├─ add_item / remove_item（D29 早期窗口）→ 必要时 _lock_goals_for_items
  └─ _lock_goals_for_items(review_id)        # 唯一写 goals.is_locked

performance_service.py
  ├─ start_review / submit_self_eval / add_participant / submit_manager_eval
  ├─ submit_participant_feedback / decline_participant
  ├─ handle_approval / acknowledge / cancel_review / reopen_review
  ├─ transfer_manager / override_score
  ├─ finalize_review_scores → performance_score.compute_scores   # 唯一写分数三件套
  ├─ _transition_review / _set_participant                       # 唯一状态写入口
  ├─ serialize_review_for / get_results（现算 effective_level）
  └─ 依赖: performance_task_sync、ApprovalTaskService、audit、outbox

performance_task_sync.py（新增薄模块，D5）
  ├─ sync_review_tasks(review) / close_open_review_tasks(review_id, except_kinds)
  └─ 唯一写 tasks：幂等键见 §14.8；审批任务走 ApprovalTaskService.create_task

performance_score.py（纯函数，无 IO）
  ├─ compute_scores(template, sections, items, ratings) -> {sections, raw, overall_score, calculated_score, rating_level_id}
  ├─ map_score_to_level(scale_levels, score)
  └─ effective_level(review_or_row)   # COALESCE(calibrated, rating)

performance_feedback_service.py
  ├─ create_anytime / request_feedback / submit_feedback / decline_feedback
  └─ list_visible_feedbacks / serialize_feedback_for（按 visibility 裁剪）

calibration_service.py
  ├─ create_session / open_session / sync_session / update_placement
  ├─ submit_session（唯一写 reviews.calibrated_level_id）
  └─ cancel_session / list_placements
```

约束：服务层不直接拼 HTTP 响应；控制器只做参数解析 + 调服务 + 包响应包；`performance_task_sync` 与 `performance_score` 不允许反向依赖 `performance_service`（避免环）。

### 17.4 迁移 `v578` / `v579` 落库清单与 verify

**v578__hcm_performance_metadata.py**（结构 + 元数据，一句 `ALLOW_RAW_SQL` 口径注释；幂等：表/索引 `IF NOT EXISTS`，枚举按 `(tenant_id, enum_type_id)` 判重，权限按 code 判重，序列按 code 判重，菜单按 code 判重）：

1. 13 张表 DDL（与 `meta/schemas/generated_schema.sql` **逐字一致**）+ 唯一约束/部分唯一索引 + 业务索引（§13.3）；
2. 23 组 `perf_*` 枚举（决策稿 §3.1），若 #23 不落则从清单移除；
3. 权限镜像：基础 CRUD 由 YAML 自动派生；本迁移把 YAML `seeds.permissions` 自定义动作 + `performance_result:read` 镜像进 `permissions`（不手写第二份集合——集合常量从 YAML/单一模块导入，或迁移内常量 + 契约测试对齐）；
4. 3 条 `number_sequences`：`GOAL` / `PR` / `CAL`（前缀格式 `GOAL-…` / `PR-…` / `CAL-…`）；
5. 参考量表种子 `SCALE_1_5`（1–5 档，`LOW`=1–2、`MID`=3、`HIGH`=4–5，标签与排序）；
6. 菜单（D14）：目标管理、我的目标、绩效管理·周期与模板、绩效管理·评审、绩效管理·校准（5 个管理端入口；我的绩效走自助路由）+ `menu_permissions` 绑定；不写 `tenant_menu`；配置对象 `skip_auto_menu`；
7. `performance_review` 审批元数据注册（`approve` / `reject`，取人器 M1：经理的上级 → 回落 `performance_review:approve` 持有者/HR）；
8. `verify(conn)` 断言：13 表存在、23 枚举组计数、3 序列存在、`SCALE_1_5` 5 档、自定义权限码齐全、菜单无孤儿 `menu_permissions`、审批元数据可查到；
9. 回滚：仅当 13 表全为空时删表/枚举/序列/菜单/权限（否则拒绝），与 B6 迁移口径一致。

**v579__hcm_performance_seed.py**（可选）：演示模板 + 周期 + 1 个量表现已由 v578 提供；本迁移只放演示用模板/周期（可不存在）；无回滚依赖时按 code 删演示行。

**分层登记（T2，独立小迁移或迁移外的基线文件变更）**：`meta/tests/layering_baseline.json` `prefix_registry` 增 `goal` / `performance` / `rating_scale` / `calibration`（`D10/L1/hcm/since: 2026-12-15`）；域 `D10.module_patterns` 与 `D10.schema_patterns` 增 `^(goal|performance|rating_scale|calibration)_`。

### 17.5 元数据契约测试断言（新增 `meta/tests/api/test_performance_metadata_contract.py`）

1. **YAML ↔ 迁移 ↔ 生成 SQL**：13 对象字段名集合与 `generated_schema.sql`、迁移 DDL 逐表一致（可复用 `test_schema_single_source` 同款 helper）；
2. **枚举**：YAML 引用枚举组 ⊆ `perf_*` ∪ `{active_status}`；且 = 迁移 `NEW_ENUMS` 键集合 = `enum_values` 中对应组值集合（逐组）；
3. **权限**：YAML `seeds.permissions` ∪ `{performance_result:read}` = 迁移权限镜像常量集合；且都出现在 `permissions` 表；全部单段 `{bo}:{action}`；
4. **状态机**：8 个状态对象 `transitions` 的 from/to 端点 ⊆ 枚举值集合；服务动作表覆盖 YAML 声明的每个 action；
5. **显示名**：13 对象的 `display_name_field ∈ fields` 且非空；
6. **UI 三态**：13 对象 `ui_view_config.list`（columns 非空且含非 `id` 列）、`form.sections`、`detail.facets` 非空；
7. **不变量**（service 测试）：I5 锁定等价；S5 的 `rating_level_id = map(overall_score)`（无 override 且非 MANUAL）；S6 投影可重算；S4 `effective_level` 不落列（可通过 `PRAGMA table_info(performance_reviews)` 断言无 `effective_level_id` 列）。

**出口判据（落码完成）**：§11.1 AC1–AC12 + §16 矩阵中标注用例 + 本契约测试 + `test_layering_contract.py` + `test_schema_migration_drift.py` 全绿；`python d:\filework\test.py` 唯一入口执行。

