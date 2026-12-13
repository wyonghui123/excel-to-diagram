# B2 招聘 ATS 实现规格（HCM Recruiting）

> 日期：2026-12-13 ｜ 状态：草案（待 PM 评审） ｜ 范围来源：`docs/specs/research-fusion-workday-recruiting-2026-12-13.md` §8
> 模板：`docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md` ｜ 枚举/权限/迁移惯例：`spec-hcm-payroll-b1-2026-12-12.md` §2/§6
> 定位：`docs/specs/roadmap-hcm-2026-12-10.md` §5 Phase B（B2 = 招聘到入职闭环，不做渠道直连）
> 代码基线：`meta/schemas/*.yaml` + `meta/services/*.py` + `meta/migrations/`（最大 v557，下一个空闲 v558）
> 版本：**v1.1** ｜ 变更：v1.0（2026-12-13）首版；v1.1（2026-12-13）按竞品研究 §7 回填 9 条 P1（阶段语义/淘汰原因/受控回退/panel/Offer 版本/拒绝原因/需求类型/编制口径/再联系同意），对象 5→7。

## §0 结论先行

用 7 个新对象（`recruiting_requisition` / `candidate` / `job_application` / `interview` / `interview_participants` / `offer` / `offer_revisions`）+ 2 个新服务模块，把「需求审批 → 候选人 → 面试 → Offer 审批/接受 → `hire()`」串成一条链；不新建审批引擎、不新建编制账本、不做渠道/解析/评分/门户/电子签。

| # | 决策 | 落地方式（真实契约） | 依据 |
|---|---|---|---|
| D1 | 7 对象；`job_application` 不复用平台 `transitions` | `generic_api_mode: read_only`，无 `transitions`；阶段由 `move_application_stage()` 以 `stage` 列 CAS 推进 | 研究稿 §6.2 |
| D2 | 阶段留痕走 `change_events`，不建历史表 | `ChangeEventEmitter(ds, 'job_application').emit(id, 'stage_changed', {'stage': (old, new)})` → `ChangeNotificationService.publish_event`（fail-open） | `meta/core/change_event_emitter.py:26` |
| D3 | 需求软校验、Offer 接受硬校验 | `admission_check(..., checkpoint='requisition')` warn；接受前 `checkpoint='offer'` 显式 block；最终硬闸仍是 `hire()` 内 `checkpoint='onboarding'` | `headcount_check_service.py:291/395`；`employee_lifecycle_service.py:133` |
| D4 | 审批只接 2 点（需求、Offer），复用平台审批挂载 | BO 声明 `approval: {table, amount_fields}` + `ApprovalTaskService.create_task()` + `decision_effect.decide_and_apply()` | §1.3 |
| D5 | 渠道只留枚举 + 备注；简历只存附件 + 人工字段 | `candidate.source_channel` + `source_detail`；简历走 `attachment_service.upload_and_link()`，**不进** `person_documents` | `attachment_service.py:551` |
| D6 | 迁移 v558；权限码 `<bo>:<action>` | `v558__hcm_recruiting_b2.py`（`NEW_ENUMS` + `PERMISSION_SEED` 照抄 v548） | `v548__hcm_payroll_result_payslip.py:213/227` |
| D7 | 8 个里程碑，T7 才接 `hire()` | 见 §7（T8 = 需求类型与编制口径） | 本文 |
| D8 | 编制口径 = 在岗占用（`count_position_occupancy`）+ 在途 Offer（`ISSUED/ACCEPTED`）派生 | `admission_check` 的 `delta = count_inflight_offers(...) + 1`；`headcount_filled` 仍只在 `hire` 后 +1，不新增计数列 | 竞品研究 §7 B-08 |
| D9 | Offer 版本化 append-only | 改薪/改期/改入职日 → `offer_revisions` 新行 + `current_revision_no` +1 → 回 `PENDING_APPROVAL` 重审 | 竞品研究 §7 B-05 |

**不做**（§9.1）：渠道直连、简历解析、AI 匹配评分、背调机构 API、候选人门户/账号、招聘 CRM、电子签、Offer Letter 打印/套打、内推奖金/积分、多法人/多语言/多币种。

## §1 现状基线（全部经代码核实）

### 1.1 入职 `hire()` 契约

`meta/services/employee_lifecycle_service.py:103`

```python
def hire(data_source, *, person_id, org_unit_id, position_id, effective_date,
         legal_entity_id=None, employee_no=None, employment_type='full_time',
         probation_months=3, probation_review_date=None, request_id=None,
         process_instance_id=None, actor='system', reason_code='new_hire',
         tenant_id=None) -> Dict
```

| 项 | 事实 |
|---|---|
| 必填 | `person_id`、`org_unit_id`、`position_id`、`effective_date` |
| 返回键 | `employee_id / person_id / employment_id / assignment_id / probation_id / effective_date / journey_id / idempotent` |
| 幂等 | `begin_request(ds,'hire',request_id)` → `replay(claim)` → `finish_request(ds,claim,result)`（`employee_lifecycle_support.py`）；`request_id` 是对外幂等键 |
| 岗位前置 | `position.status='active'`（否则 `LifecycleError('position_inactive')`）、`hiring_status='open'`（否则 `position_not_open`） |
| 编制 | `resolve_position_capacity()` + `count_position_occupancy()` + `headcount_check(..., checkpoint='onboarding')`；超编 `LifecycleError('headcount_exceeded')` |
| 查重 | **无** person 级查重（同人二次入职不拦截）→ 招聘链路必须自己防重 |
| 副作用 | 写 `employees/employments/assignments/probations`，产出 `journey_id`，**不写** `position.hiring_status` |
| 调用方 | 仓库内**无**调用点（B2 是首个接线方，见 §9.3 D-5） |

> `LifecycleError` 定义于 `employee_lifecycle_support.py`，含 `code/message/detail`。

### 1.2 编制与岗位

| 事实 | 位置 |
|---|---|
| 岗位编制字段：`fte_capacity`、`headcount_limit`、`hiring_status`（`hcm_position_hiring_status`）、`status`（`hcm_position_status`）；**无** `occupied` 列，占用实时计算 | `meta/schemas/position.yaml` |
| `resolve_position_capacity(...) -> {position_id, as_of_date, capacity, fte_capacity, headcount_limit, source, allow_overlap}` | `headcount_check_service.py:175` |
| `count_position_occupancy(...) -> {position_id, as_of_date, occupied, assignment_ids}` | `headcount_check_service.py:203` |
| `headcount_check(ds, ..., checkpoint=, mode=) -> {'ok','mode','detail'}`；放行策略由 `EVENT_MODE_ENV` / `EVENT_CHECKPOINT_ENV` 控制 | `headcount_check_service.py:291` |
| `admission_check(ds, *, checkpoint, ...)`；`CHECKPOINTS` 已含 **`requisition` / `offer` / `onboarding`** | `headcount_check_service.py:395` |

> 结论：`requisition`/`offer` 检查点**已存在但无业务调用者**，B2 是第一个调用方，不需改编制服务。

### 1.3 审批（有无通用引擎）

| 能力 | 真实结论 |
|---|---|
| 通用审批引擎 | **有**，按 BO 挂载：YAML `approval: {table, amount_fields}` + `meta/core/approval_meta_loader.py`（`get_approval_meta` / `get_decision_actions` / `get_resubmit_field` / `get_approval_role_field`） |
| 任务创建 | `ApprovalTaskService.create_task(object_type, record_id, *, policy_snapshot=None, actor='', approver_selection=None) -> Optional[str]`；可由 `meta/core/rule_dispatcher.py` 按 transition rule 自动触发，也可手写（示例 `employee_self_service_service.py:1047`） |
| 决策落库 / API | `decision_effect.decide_and_apply(data_source, task_id, **kwargs)`；`POST /api/v1/tasks/<task_id>/decision`、`/assign`、`/claim`、`/release`、`GET .../actions` |
| `service_request` | 是**业务单据**（`service_requests`，`draft/submitted/approved/rejected/completed/cancelled`，`transitions` 在 `service_request.yaml:467`），不是审批引擎；用它承载招聘需求 = 一张需求两处存（§10 C-1），**不采用** |

**结论**：需求/Offer 各自声明 `approval` 块 + `transitions(submit/approve/reject/...)`，`create_task` 产生 `tasks(type=approval)`，`decide_and_apply` 落状态。不新建审批表、不复用 `service_requests`。

### 1.4 文档 / 打印 / 留痕 / 元数据键名

| 事实 | 位置 |
|---|---|
| 通用附件 = `attachments` + `attachment_links(target_type,target_id)`；上传 `attachment_service.upload_and_link(file_storage, target_type, target_id, *, link_role='supporting', category='other', display_name=None, description=None, is_primary=False, visibility='internal', user=None, tenant_id=None)` | `attachment_service.py:551` |
| `person_documents` 以 `person_id` 为 FK；**候选人不是 person** → 简历/Offer Letter 不得写入该表 | `meta/schemas/person_document.yaml` |
| `print_service.print_document(bo_code, type_code, doc_id, *, template_id, trigger, operator, engine, writer, job_run_id)`；`load_document(bo_code, doc_id) -> {values, meta, doc_no, doc_rev}` | `print_service.py` |
| **无** `document_profile` 表：文档六件套在 BO YAML `document:` 块；`document_number_service` 仅只读 `get_numbering_map()` / `resolve_document_numbering(object_type)` | `document_number_service.py:49/86` |
| `change_events` 含 `object_type/object_id/event_type/changed_fields` + 旧新快照 + `retention_until`；CRUD 路径由 `ChangeEventInterceptor` 自动写，**action handler 路径不自动写** → 显式 emit（fail-open） | `meta/schemas/change_event.yaml` |
| 元数据键名：`table_name` / `generic_api_mode`（`crud`/`read_only`/`disabled`）/ `transitions`（`- action / from[] / to`）/ `action_runtime.rules.<action>.handler: module:function` / `approval` / `attachment` / `document` / `ui_view_config` / `semantics` / `org_scope` / `version` | 既有 BO YAML |

### 1.5 迁移、命名与缺口

| 项 | 事实 |
|---|---|
| 现有最大迁移 | **v557**（目录实测）；本规格用 **v558**，以落地时目录为准（被占则顺延 v559） |
| 播种样式 | `NEW_ENUMS`（`enum_types` 插 `category='business', mutability='extensible'`）；`PERMISSION_SEED (('资源:动作','中文名'))` → `permissions(code,name,resource_type,action)`；参数用 `control_parameter_defs`，code 匹配 `^[a-z][a-z0-9_]*$`（v470 口径） |
| 命名冲突 | `candidate` / `interview` / `offer` / `job_application` / `recruiting_requisition`：schema 与表**均不存在**，`generated_schema.sql` 亦无 |
| 近似名 | `requisition.yaml` → `table_name: requisitions` 是**采购申请**；本次用 `recruiting_requisitions` 明确区分，不复用、不修改 |
| 缺口 | G-1 `hire()` 无 person 查重；G-2 招聘链路 0 调用点；G-3 `position.hiring_status` 无受控写入（岗位 YAML 无 transitions）；G-4 无 Offer Letter 模板/编号；G-5 候选人 PII 无保留字段先例 |

## §2 对象模型

### 2.1 关系

`recruiting_requisition 1─n job_application n─1 candidate`；`job_application 1─n interview`、`job_application 1─1 offer`；`interview 1─n interview_participants`（panel，一轮多面试官）；`offer 1─n offer_revisions`（append-only 修订）；`offer(accepted) → hire() → employee`；`position 1─n recruiting_requisition`（计划编制来源，可空）。

### 2.2 `recruiting_requisition`（招聘需求）

`table_name: recruiting_requisitions`；服务 `recruiting_service.py`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `requisition_no` | varchar(40) | 是 | 需求单号 `RQ-YYYYMM-####`（服务内生成，唯一） |
| `position_id` | integer | 否 | 关联 `positions`；空表示「新增岗位意向」 |
| `org_unit_id` | integer | 是 | 需求归属组织 |
| `job_title` | varchar(100) | 是 | 招聘职位名 |
| `headcount_planned` | integer | 是 | 计划人数（≥1；`POOL` 固定 1） |
| `requisition_type` | varchar(20) | 是 | `recruiting_requisition_type`：`NEW/REPLACEMENT/POOL`（默认 `NEW`）；`REPLACEMENT` 默认不占新增编制（§3.4） |
| `headcount_filled` | integer | 是 | 已入职人数（默认 0，仅 `hire` 成功 +1） |
| `employment_type` | varchar(20) | 是 | 复用既有 `employment_type` 口径（D-2，不新建） |
| `budgeted_fte` | real | 否 | 传 `headcount_check(budgeted_fte=...)` |
| `target_start_date` | date | 否 | 期望到岗（`POOL` 可空） |
| `priority` | varchar(10) | 否 | `HIGH/NORMAL/LOW`（CHECK，不进枚举） |
| `requester_id` / `reason` | integer / varchar(500) | 是 / 否 | 需求人 / 需求理由 |
| `status` | varchar(20) | 是 | `recruiting_requisition_status` |
| `closed_at` | datetime | 否 | 关闭/取消时间 |
| `version` | integer | 是 | 乐观锁（审批回写与编辑互斥） |

> `POOL`（虚拟职位/常青需求）：`headcount_planned=1`、`target_start_date` 可空、**不自动关闭**（只能 `close_requisition` 手动关闭）；仍走 `requisition` 检查点 warn，不阻断。

### 2.3 `candidate`（候选人）

`table_name: candidates`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `candidate_no` | integer / varchar(40) | 是 | 主键 / 候选人号 `CD-YYYYMM-####` |
| `name` | varchar(100) | 是 | 姓名 |
| `gender` / `birth_date` | varchar(10) / date | 否 | `M/F/UNKNOWN`（CHECK）/ 出生日期（PII 脱敏） |
| `phone` | varchar(40) | 是 | 手机（PII；查重键） |
| `email` | varchar(120) | 否 | 邮箱（PII） |
| `highest_education` / `current_company` / `current_title` / `years_experience` | varchar(40) / varchar(120) / varchar(100) / real | 否 | 简历人工摘录四字段（不解析简历） |
| `source_channel` | varchar(20) | 是 | `candidate_source_channel` |
| `source_detail` | varchar(200) | 否 | 渠道备注（招聘网站名/内推人姓名，纯文本） |
| `referrer_user_id` | integer | 否 | 内推人（`users.id`，可空）；仅 `source_channel='REFERRAL'` 使用，不做奖金/积分（D-6） |
| `resume_attachment_id` | integer | 否 | `attachments.id`（不建 FK，允许替换） |
| `consent_obtained_at` / `consent_reference` | datetime / varchar(200) | 否 | 收集授权时间 / 授权凭证说明（不建 consent 对象） |
| `consent_scope` | varchar(20) | 是 | `CURRENT_ONLY / FUTURE_OK`（CHECK，默认 `CURRENT_ONLY`）；目的限定 |
| `recontact_allowed` | integer | 是 | 0/1（默认 0）；为 1 时 `consent_reference` 必填（服务层校验，空则 422） |
| `opt_out_at` | datetime | 否 | 候选人撤回同意时间；非空即禁止任何再联系/入池动作 |
| `candidate_key_hash` | varchar(64) | 是 | `sha256(规范化手机号)`；purge 后保留供去重（§9.2） |
| `retention_until` | datetime | 是 | 保留到期 = 创建时间 + `hcm_recruiting_candidate_retention_months` |

> PIPL：`retention_until` 由服务计算，**不硬编码天数**；参数经 `read_parameter(ds, code, default=12)` 读取，缺失回退 12（fail-safe）；清理见 §9.2。
> 同意口径：`CURRENT_ONLY` 仅限本次应聘；只有 `FUTURE_OK` + `recontact_allowed=1` + `consent_reference` 非空才允许人才池检索/再联系；`opt_out_at` 置位后服务拒绝一切再联系。

### 2.4 `job_application`（应聘申请 / 阶段载体）

`table_name: job_applications`；`generic_api_mode: read_only`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `application_no` | integer / varchar(40) | 是 | 主键 / 申请号 `JA-YYYYMM-####` |
| `candidate_id` / `requisition_id` | integer | 是 | FK；同候选同需求的「活跃申请唯一」由**服务层守卫**（MySQL 无部分唯一索引，见 F-13） |
| `active_flag` | integer | 是 | 1 = 活跃（非终态）/ 0 = 已终态；终态置 0 后允许同候选同需求新建申请（B-03）；`0` 允许多条，**不加唯一约束** |
| `position_id` / `org_unit_id` | integer | 否 | 冗余自需求（`hire` 需要） |
| `stage` | varchar(20) | 是 | `job_application_stage`（**列名 `stage` 而非 `status`**） |
| `stage_entered_at` | datetime | 是 | 进入当前阶段时间（**仅阶段变更时写**；看板排序/SLA/停留时长唯一口径） |
| `updated_at` | datetime | 是 | 通用最后修改时间（字段编辑/备注等，不参与 SLA） |
| `stage_owner_id` | integer | 否 | 当前责任人 |
| `applied_at` / `closed_at` | datetime | 是 / 否 | 投递 / 终态时间 |
| `reject_reason_code` | varchar(30) | 否 | `application_reject_reason`；进入 `REJECTED` 必填 |
| `reject_reason_note` | varchar(500) | 否 | 备注；`reject_reason_code='OTHER'` 时必填（服务层校验，空则 422） |
| `version` | integer | 是 | CAS 版本（阶段推进用） |

**为什么不复用 `transitions`（结论与理由）**：① 平台 `transitions` 是「动作驱动状态机、`apply_state` 单点写 `status`」，而招聘阶段是看板移动（允许受控回退/长时间停留/并行），写成状态机会产生大量伪动作；② `test_status_write_boundary.py` 以 `status` 列名守卫，用 `stage` + 服务内 CAS 可合法避开却仍保持单写；③ 阶段留痕用 `change_events(stage_changed)` 足以审计，**不建 `job_application_stage_history`**（避免第三份真源）；后续「阶段停留时长」报表从 `stage_entered_at` + 事件派生视图，不建表。

> 时间语义：`stage_entered_at` 只在 `stage` 实际变化时更新（含 §3.5 的受控回退），普通编辑只刷 `updated_at`；报表/提醒禁止用 `updated_at` 算停留时长。淘汰原因由枚举 + 备注承载，可统计、可进 `change_events`（不写自由文本）。

### 2.5 `interview`（面试）

`table_name: interviews`；`generic_api_mode: read_only`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `application_id` | integer | 是 | 主键 / FK `job_applications.id` |
| `round_no` | integer | 是 | 轮次序号（同申请内 1..n 递增，**由应用层保证顺序**；不建唯一键，允许同轮多面试官） |
| `mode` | varchar(20) | 是 | `interview_mode`（VIDEO/ONSITE/PHONE） |
| `scheduled_start` / `scheduled_end` | datetime | 是 | 开始 / 结束（须 > 开始） |
| `interviewer_id` | integer | 是 | 主面试官（`users.id`），也是汇总评分归属人（panel 明细见 §2.5.1） |
| `status` | varchar(20) | 是 | `interview_status` |
| `score` / `recommendation` | integer / varchar(20) | 否 | 主面试官汇总结论：1–5 总分 / `STRONG_YES/YES/NO/STRONG_NO`（CHECK） |
| `feedback` / `submitted_at` | text / datetime | 否 | 主面试官汇总评语 / 汇总提交时间 |

> 归属结论：`interviews.score/recommendation/feedback/submitted_at` **保留为「主面试官汇总」**（不废弃）；每位面试官的个人评分/建议/评语落 `interview_participants`（§2.5.1），同一人的评分只存一处（主面试官本人若在 panel 内，其个人行与汇总行分开写，汇总由 `submit_interview_feedback` 单点提交）。

### 2.5.1 `interview_participants`（面试参与人 / panel）

`table_name: interview_participants`；`generic_api_mode: read_only`；子表（父 `interviews`），不单独出菜单。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `interview_id` | integer | 是 | 主键 / FK `interviews.id` |
| `interviewer_id` | integer | 是 | 面试官（`users.id`）；同一面试唯一 `(interview_id, interviewer_id)` |
| `role` | varchar(20) | 是 | `LEAD / PANEL / OBSERVER`（CHECK；`LEAD` 唯一且等于 `interviews.interviewer_id`） |
| `score` / `recommendation` | integer / varchar(20) | 否 | 个人评分 1–5 / `STRONG_YES/YES/NO/STRONG_NO`（CHECK） |
| `feedback` | text | 否 | 个人评语（仅招聘团队可见） |
| `submitted_at` | datetime | 否 | 提交时间；为空 = 待评 |

> 轮次约束：`(application_id, round_no)` **不再唯一**；`schedule_interview` 保证 `round_no` 连续（新轮 = 当前最大 + 1），同轮追加面试官只增 `interview_participants` 行；`submit_participant_feedback` 只写本人行，`interviews.status` 在全部参与者提交后由主面试官 `COMPLETED`。

### 2.6 `offer`（Offer）

`table_name: offers`；`generic_api_mode: read_only`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `offer_no` | integer / varchar(40) | 是 | 主键 / `OF-YYYYMM-####` |
| `application_id` | integer | 是 | FK，**唯一**（一申请一 Offer） |
| `candidate_id` | integer | 是 | 冗余（防重辅助） |
| `position_id` / `org_unit_id` | integer | 是 | `hire` 必填项 |
| `legal_entity_id` | integer | 否 | 单法人允许空（`hire` 可推导） |
| `employment_type` / `probation_months` | varchar(20) / integer | 是 | 传 `hire` |
| `proposed_start_date` | date | 是 | 传 `hire(effective_date=...)` |
| `base_salary` / `currency_id` | real / integer | 是 | 月薪 / `currencies.id`（本期单币种） |
| `status` | varchar(20) | 是 | `offer_status` |
| `current_revision_no` | integer | 是 | 当前修订号（首版 1；每次修订 +1，见 §2.6.1） |
| `expires_on` | date | 是 | 接受截止（过期置 EXPIRED） |
| `issued_at` / `responded_at` | datetime | 否 | 签发 / 回应 |
| `sent_at` / `viewed_at` | datetime | 否 | 发出 / 候选人查看（用于「发出→回应」时长） |
| `responded_via` | varchar(20) | 否 | `EMAIL / PHONE / OFFLINE / PORTAL_LINK`（CHECK；本期无门户，默认 `OFFLINE`） |
| `decline_reason_code` / `decline_reason_note` | varchar(30) / varchar(500) | 否 | `offer_decline_reason` / 备注（`OTHER` 必填） |
| `withdraw_reason_code` | varchar(30) | 否 | `offer_withdraw_reason`；`WITHDRAWN` 时必填 |
| `attachment_ref` | varchar(200) | 否 | Offer Letter 附件引用（`attachments.id` 或对象存储键；**不写** `person_documents`，见 §9.3 D-3） |
| `hire_employee_id` | integer | 否 | `hire()` 成功回填（防重复入职锚点，**唯一**） |
| `version` | integer | 是 | CAS |

### 2.6.1 `offer_revisions`（Offer 修订，append-only）

`table_name: offer_revisions`；`generic_api_mode: read_only`；子表（父 `offers`），只插入、不更新、不删除。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `offer_id` | integer | 是 | 主键 / FK `offers.id`；唯一 `(offer_id, revision_no)` |
| `revision_no` | integer | 是 | 修订号 1..n；1 = 首次签发前快照 |
| `snapshot_json` | text | 是 | 本版关键字段快照（`position_id/org_unit_id/employment_type/probation_months/proposed_start_date/base_salary/currency_id/expires_on`） |
| `change_reason` | varchar(500) | 是 | 改薪/改期/改入职日/改试用期等原因（必填） |
| `approval_instance_id` | varchar(64) | 否 | 本版审批实例（`tasks.id` 或外置审批引用）；未审批为 `NULL` |
| `created_at` | datetime | 是 | 快照生成时间（写入即定稿，不再修改） |

> 修订触发：`base_salary`、`proposed_start_date`、`probation_months`、`employment_type`、`position_id/org_unit_id` 任一变化 → 必须走 `revise_offer()`：写新修订 → `current_revision_no + 1` → `status` 回 `PENDING_APPROVAL` → `create_task('offer', id)` 重审，审批通过后才允许 `issue_offer`。
> 锁定窗口：`PENDING_APPROVAL` 期间禁止再次修订（409 `RECRUITING_OFFER_REVISION_LOCKED`），避免审批对象漂移。

### 2.7 元数据契约表

| BO | table_name | generic_api_mode | transitions | action_runtime | approval | attachment | ui_view_config | org_scope | document |
|---|---|---|---|---|---|---|---|---|---|
| `recruiting_requisition` | `recruiting_requisitions` | `read_only` | `submit/approve/reject/hold/resume/close/cancel` | `submit/hold/resume/close/cancel` → `recruiting_service:*_requisition_handler` | `{table: recruiting_requisitions, amount_fields: []}` | 关闭 | 列表（status 徽标 + 计划/入职进度） | `org_unit` | 不启用 |
| `candidate` | `candidates` | `crud` | 无 | 无 | 无 | **启用**（简历：`link_role='resume'`, `is_primary=true`） | 表单（PII 脱敏） | `org_unit` | 不启用 |
| `job_application` | `job_applications` | `read_only` | **无（刻意）** | 无（`move_stage`/`reject` 走服务 API） | 无 | 启用（可选） | 看板（按 `stage` 分列） | `org_unit` | 不启用 |
| `interview` | `interviews` | `read_only` | 无 | 无（`submit_feedback` 走服务 API） | 无 | 关闭 | 日历 + 列表 | `org_unit` | 不启用 |
| `offer` | `offers` | `read_only` | `submit/approve/reject/issue/accept/decline/expire/withdraw` | `issue/accept/decline/withdraw` → `offer_service:*_handler` | `{table: offers, amount_fields: []}` | 启用（Offer 附件/扫描件） | 列表 + 详情 | `org_unit` | 不启用（§9.3 D-4） |
| `interview_participants` | `interview_participants` | `read_only` | 无 | 无（`submit_participant_feedback` 走服务 API） | 无 | 关闭 | 子视图（父 `interviews`，`skip_auto_menu: true`） | `org_unit` | 不启用 |
| `offer_revisions` | `offer_revisions` | `read_only` | 无 | 无（修订由 `offer_service.revise_offer` 生成） | 无 | 关闭 | 子视图（父 `offers`，`skip_auto_menu: true`） | `org_unit` | 不启用 |

约定：`semantics` 必填 `number_field`（`requisition_no`/`candidate_no`/`application_no`/`offer_no`）、`title_field`、`status_field`（`job_application` 留空并声明 `stage_field: stage`）；`ui_view_config` 只声明字段顺序/分组。5 个父对象走自动菜单；两张子表 `skip_auto_menu: true` + 父引用（`interview_id` / `offer_id`）只在父详情 facets 内展示，不单独出菜单。

### 2.8 枚举清单（新增 10 个）

| # | 枚举 | 取值 | 必要性 |
|---|---|---|---|
| 1 | `recruiting_requisition_status`（新） | DRAFT / PENDING_APPROVAL / OPEN / ON_HOLD / CLOSED / CANCELLED | 需求生命周期 |
| 2 | `recruiting_requisition_type`（新） | NEW / REPLACEMENT / POOL | 需求类型（B-07；驱动编制口径） |
| 3 | `job_application_stage`（新） | APPLIED / SCREENING / INTERVIEW / OFFER / ACCEPTED / HIRED / REJECTED / WITHDRAWN | 阶段看板 |
| 4 | `application_reject_reason`（新） | SCREENING_FAILED / SKILL_MISMATCH / EXPERIENCE_MISMATCH / SALARY_MISMATCH / INTERVIEW_FAILED / COMPETING_OFFER / CANDIDATE_WITHDREW / OTHER | 淘汰原因可统计（B-02） |
| 5 | `interview_status`（新） | SCHEDULED / COMPLETED / CANCELLED / NO_SHOW | 面试状态 |
| 6 | `offer_status`（新） | DRAFT / PENDING_APPROVAL / ISSUED / ACCEPTED / DECLINED / EXPIRED / WITHDRAWN | Offer 状态 |
| 7 | `offer_decline_reason`（新） | SALARY_MISMATCH / LOCATION_MISMATCH / COMPETING_OFFER / START_DATE_CONFLICT / CANDIDATE_WITHDREW / OTHER | 候选人拒绝原因（B-06） |
| 8 | `offer_withdraw_reason`（新） | HEADCOUNT_REVOKED / BUDGET_CUT / POSITION_CLOSED / PROCESS_ERROR / OTHER | 企业撤回原因（B-06） |
| 9 | `candidate_source_channel`（新） | AGENCY / REFERRAL / JOB_BOARD / CAMPUS / WALK_IN / INTERNAL / OTHER | 渠道统计唯一维度 |
| 10 | `interview_mode`（新，D-1 已拍板保留新增） | VIDEO / ONSITE / PHONE | 面试安排 |

复用（不新增）：`hcm_position_status`、`hcm_position_hiring_status`（只读）、`employment_type`（D-2：招聘侧只读引用）、`currencies`、`persons`/`orgs`/`users`。`consent_scope`/`responded_via`/`role`/`recommendation`/`priority`/`gender`/`highest_education` 用 `VARCHAR + CHECK`，不进枚举表（避免枚举膨胀）。

> 总数：**新增 10 个枚举类型**（迁移 `NEW_ENUMS` 10 项）；`interview_mode` 落地前仍做一次 `grep meta/schemas/enum*` 防撞，若已存在等价枚举则改为复用（不新增第 11 个）。

## §3 服务契约

### 3.1 模块划分

| 模块 | 层 | 职责 |
|---|---|---|
| `meta/services/recruiting_service.py`（新） | D10 / L1 | 需求（含审批提交）、候选人、申请阶段、面试 + panel 参与人 |
| `meta/services/offer_service.py`（新） | D10 / L1 | Offer 签发/修订/审批/接受/拒绝/过期 + 调 `hire()` |
| `meta/services/employee_lifecycle_service.py`（改） | D10 / L1 | `hire()` **签名不变**，仅新增 `reason_code='recruiting_hire'` 调用方（T7） |

服务风格：模块级函数 + 显式 `data_source` + dataclass 结果，无隐式事务（沿用 HCM `*_service.py` 风格）。

### 3.2 函数契约

| 函数 | 签名要点 | 返回 | 幂等/事务 |
|---|---|---|---|
| `create_requisition` | `(ds, *, position_id=None, org_unit_id, job_title, headcount_planned, requester_id, employment_type, requisition_type='NEW', budgeted_fte=None, target_start_date=None, reason=None, tenant_id=None)` | `{requisition_id, requisition_no, status, capacity_warning}` | 单事务；号段事务内生成；`POOL` 固定 `headcount_planned=1` |
| `submit_requisition` | `(ds, requisition_id, *, actor, request_id=None)` | `{status='PENDING_APPROVAL', task_id}` | `create_task('recruiting_requisition', id)`；`request_id` 幂等 |
| `hold/resume/close/cancel_requisition` | `(ds, requisition_id, *, actor, reason=None)` | `{status}` | `version` CAS；`close` 校验 `headcount_filled>=headcount_planned` 或显式 `force`（`POOL` 只允许手动 close） |
| `register_candidate` | `(ds, *, name, phone, source_channel, email=None, resume_file=None, consent_reference=None, consent_scope='CURRENT_ONLY', recontact_allowed=0, ...)` | `{candidate_id, candidate_no, duplicate_of}` | 查重键 `(tenant_id, phone)`，命中返回 `duplicate_of` 不新建；同时写 `candidate_key_hash` |
| `create_application` | `(ds, *, candidate_id, requisition_id, actor)` | `{application_id, application_no, stage='APPLIED'}` | 服务层守卫「同候选同需求仅一条 `active_flag=1`」（同事务内重查）；需求须 `OPEN`；`stage_entered_at=now` |
| `move_application_stage` | `(ds, application_id, *, to_stage, actor, reason=None, expected_version=None)` | `{stage, version}` | `UPDATE ... SET stage=?, stage_entered_at=?, updated_at=?, version=version+1 WHERE id=? AND version=?`；受控回退见 §3.5；随后显式 emit `stage_changed` |
| `schedule_interview` | `(ds, *, application_id, round_no=None, mode, scheduled_start, scheduled_end, interviewer_id, participant_ids=None, actor)` | `{interview_id, round_no, status='SCHEDULED'}` | 轮次由应用层递增（`round_no` 省略 = 当前最大 + 1）；同轮追加面试官只增 `interview_participants`；时间重叠校验 |
| `submit_participant_feedback` | `(ds, interview_id, *, interviewer_id, score, recommendation, feedback, actor)` | `{participant_id, submitted_at}` | 只写本人行；非指派面试官 403 |
| `submit_interview_feedback` | `(ds, interview_id, *, score, recommendation, feedback, actor)` | `{status='COMPLETED', next_stage_hint}` | 仅主面试官（`LEAD`）；CAS/`apply_state`；显式写 `change_events` |
| `issue_offer` | `(ds, *, application_id, base_salary, currency_id, proposed_start_date, probation_months, expires_on, actor)` | `{offer_id, offer_no, current_revision_no=1, status='DRAFT', headcount_warning}` | 一申请一 Offer；同时写 `offer_revisions` 第 1 版；`admission_check(checkpoint='offer', mode='warn')` |
| `submit_offer` | `(ds, offer_id, *, actor)` | `{status='PENDING_APPROVAL', task_id}` | `create_task('offer', id)`；本版 `approval_instance_id` 回填 |
| `revise_offer` | `(ds, offer_id, *, changes, change_reason, actor)` | `{current_revision_no, status='PENDING_APPROVAL', task_id}` | 仅 `DRAFT/ISSUED/ACCEPTED` 可修订；`PENDING_APPROVAL` 锁 409 `RECRUITING_OFFER_REVISION_LOCKED`；写 `offer_revisions` + 重审 |
| `count_inflight_offers` | `(ds, *, position_id, as_of_date)` | `{position_id, inflight, offer_ids}` | 只读派生：`status IN ('ISSUED','ACCEPTED')` 未入职的 Offer 数（§3.4） |
| `accept_offer` | `(ds, offer_id, *, actor, request_id=None)` | `{status='ACCEPTED', employee_id, idempotent}` | ① `admission_check(checkpoint='offer')`（delta = 在途数 + 1）② CAS ACCEPTED ③ hire 前查重 ④ 调 `hire(request_id='offer:%s' % ukey)` ⑤ 回填 `hire_employee_id` |
| `decline_offer` / `withdraw_offer` / `expire_offers` | `(ds, offer_id, *, actor, reason_code, reason_note=None)` / `(ds, *, today, actor='system')` | `{status}` / `{expired_count}` | CAS；`decline` 必填 `decline_reason_code`、`withdraw` 必填 `withdraw_reason_code`；`OTHER` 必带 note；批处理幂等 |

### 3.3 与 `hire()` 接线（唯一写入口）

```python
hire(ds,
     person_id=person_id_of_candidate,     # T7 起由 register_candidate 建档 persons
     org_unit_id=offer.org_unit_id,
     position_id=offer.position_id,
     effective_date=offer.proposed_start_date,
     employment_type=offer.employment_type,
     probation_months=offer.probation_months,
     request_id='offer:%s' % offer['ukey'],   # 幂等：重复接受只会 replay
     actor=actor, reason_code='recruiting_hire')
```

约束：① 只有 `offer_service.accept_offer()` 可调 `hire()`（API 层禁止直调）；② 接受前 `stage` 必须 `OFFER`，接受后 `ACCEPTED`，`hire` 成功后 `HIRED`；③ `hire` 抛 `LifecycleError` 时 Offer 保持 `ISSUED`，不吞异常（§3.6）；④ 幂等与查重（D-5）：调 `hire()` 前先查 `job_applications.hired_employee_id`（**唯一索引**）与 `persons`/`employees` 的证件号 hash、邮箱，命中即抛 `RECRUITING_DUPLICATE_HIRE`（409），不产生第二份员工；同一 `request_id` 的 replay 视为幂等成功，非 replay 的重复一律 409。

### 3.4 编制校验矩阵

| 触发点 | 调用 | 检查点 | 默认模式 | 超编结果 |
|---|---|---|---|---|
| 需求创建/提交 | `admission_check(checkpoint='requisition', delta=headcount_planned)`；`REPLACEMENT` 且参数关闭时 `delta=0`；`POOL` 不计 | `requisition` | `warn` | 返回 `capacity_warning`，不阻断 |
| Offer 签发 | `admission_check(checkpoint='offer', delta=1)` | `offer` | `warn` | 审批页告警 |
| Offer 接受前置 | `admission_check(checkpoint='offer', delta=count_inflight_offers(...) + 1, mode='block')` | `offer` | `block` | `RECRUITING_HEADCOUNT_EXCEEDED`，不调 `hire` |
| 入职 | `hire()` 内部 `headcount_check(checkpoint='onboarding')` | `onboarding` | 既有策略 | `LifecycleError('headcount_exceeded')` |

口径（派生，不落计数列）：**占用 = 已入职 `filled` + 在途 Offer**。`filled` 取 `headcount_filled`（或已 `HIRED` 申请数），**仅在 `hire` 成功后 +1**；`在途` = `offer_status IN ('ISSUED','ACCEPTED')` 且 `hire_employee_id IS NULL` 的 Offer 数，由 `count_inflight_offers(ds, position_id=..., as_of_date=...)` 只读派生。基于占用一律由 `count_position_occupancy()` + 在途数计算；B2 **不新增占用表、不写 `position` 计数列、不新增预留列**。

`requisition_type` 口径：`NEW` 正常计入；`REPLACEMENT` 默认**不占新增编制**（需求检查点 `delta=0`），由参数 `hcm_recruiting_replacement_occupies_headcount`（`read_parameter(..., default=False)`，bool）切换为计入；`POOL` 恒不计入编制（虚拟需求，仅用于简历沉淀）。

### 3.5 阶段机（`job_application_stage`）

| from | 允许 to | 触发者 | 附加约束 |
|---|---|---|---|
| APPLIED | SCREENING / REJECTED / WITHDRAWN | HR | `REJECTED` 必填 `reject_reason_code` |
| SCREENING | INTERVIEW / REJECTED / WITHDRAWN | HR | 同上 |
| INTERVIEW | OFFER / REJECTED / WITHDRAWN / **SCREENING** | HR + 面试结论 | 回退需 `reason`；`interviews` 未 `COMPLETED` 不得进 `OFFER` |
| OFFER | ACCEPTED / REJECTED / WITHDRAWN / **INTERVIEW** | Offer 结果 | 回退前必须先 `withdraw_offer` 把同期 Offer 置 `WITHDRAWN`，否则 409 |
| ACCEPTED | HIRED / WITHDRAWN / **OFFER** | `hire()` 成功 / 候选人反悔 | 回退须 `hire_employee_id IS NULL`，并生成新 Offer 修订重审（§2.6.1） |
| HIRED | —（**终态，不可回退**） | — | 任何回退尝试 409 |
| REJECTED / WITHDRAWN | —（终态，**不复活**） | — | 终态置 `active_flag=0`；再激活 = 新建 `job_application` |

受控跨阶段回退（`INTERVIEW→SCREENING`、`OFFER→INTERVIEW`、`ACCEPTED→OFFER`，以及相邻上一阶段）：必须带 `reason`（非空）、写 `change_events(stage_changed, reason=...)`、重写 `stage_entered_at`（`updated_at` 同步刷新），并在同一事务内校验下游副作用（同期 Offer 状态、`hired_employee_id`）。终态 `HIRED` 不可回退；`REJECTED/WITHDRAWN` 不复活，再激活一律新建申请（旧记录保留审计）。

### 3.6 错误码与事务边界

| 错误码 | 场景 | HTTP |
|---|---|---|
| `RECRUITING_REQUISITION_NOT_OPEN` | 非 OPEN 需求下新建申请 | 409 |
| `RECRUITING_REQUISITION_HEADCOUNT_INVALID` | `headcount_planned < 1` | 422 |
| `RECRUITING_CANDIDATE_DUPLICATE` | 同租户同手机号已存在（含 `duplicate_of`） | 409 |
| `RECRUITING_APPLICATION_DUPLICATE` | 同候选同需求已存在活跃申请（`active_flag=1`） | 409 |
| `RECRUITING_STAGE_TRANSITION_INVALID` | 非法跳转 / 终态回退 | 409 |
| `RECRUITING_STAGE_VERSION_CONFLICT` | CAS 失败 | 409 |
| `RECRUITING_INTERVIEW_TIME_OVERLAP` | 面试官时间冲突 | 409 |
| `RECRUITING_OFFER_DUPLICATE` | 一申请多 Offer | 409 |
| `RECRUITING_OFFER_EXPIRED` | 超过 `expires_on` 接受 | 409 |
| `RECRUITING_HEADCOUNT_EXCEEDED` | `checkpoint='offer'` 阻断（含 `detail`） | 409 |
| `RECRUITING_HIRE_FAILED` | `hire()` 抛 `LifecycleError`（透传 `code`） | 422 |
| `RECRUITING_DUPLICATE_HIRE` | 同人已入职（`hired_employee_id` 唯一 / 证件号 hash / 邮箱命中） | 409 |
| `RECRUITING_REJECT_REASON_REQUIRED` | 进 `REJECTED` 缺 `reject_reason_code`，或 `OTHER` 缺 note | 422 |
| `RECRUITING_OFFER_REVISION_LOCKED` | `PENDING_APPROVAL` 期间再次修订 | 409 |
| `RECRUITING_CONSENT_REQUIRED` | `recontact_allowed=1` 但 `consent_reference` 为空，或再联系时 `opt_out_at` 非空 | 422 |

| 边界 | 规则 |
|---|---|
| 事务 A | `accept_offer` 的 CAS + `hire()` + 回填**同一 DB 事务**（`hire` 接受外部 `data_source`），失败整体回滚 |
| 事务 B/C | 阶段推进与显式 `change_events` 同事务（emitter fail-open）；审批决策由 `decide_and_apply` 自带事务，B2 服务不得二次 `commit()` |
| 事务 D | `revise_offer` 的「写 `offer_revisions` + `current_revision_no+1` + 置 `PENDING_APPROVAL` + `create_task`」同一事务；任一步失败整体回滚（旧版仍有效） |
| 禁止 | 不得直接 `UPDATE ... SET status =`（`test_status_write_boundary.py` 守卫） |

## §4 API 契约

| 能力 | 路径 | 说明 |
|---|---|---|
| 需求/候选人 CRUD | `/api/v1/data/<object_type>`（`generic_api_mode`） | `candidate` 全量 CRUD；`recruiting_requisition` 只读 |
| 看板/列表 | 同上 + `ui_view_config` | `job_applications` 按 `stage` 分组筛选 |
| 自定义动作 + 元数据 | `POST /api/v2/action/<action_id>`；`GET /api/v2/action/_schemas`、`/_openapi.json` | 阶段推进/面试反馈/Offer 动作；前端动态表单 |
| 审批任务 | `GET /api/v1/tasks`、`POST /api/v1/tasks/<id>/decision` | 需求/Offer 审批 |
| 附件上传 | `POST /api/v1/attachments` | 简历/Offer 扫描件，`target_type=candidate|offer` |

请求头：`X-Trace-Id`（bo_action 注入）、`Idempotency-Key` → 服务 `request_id`（需求提交、Offer 接受必须携带）。自助 API 本期不改。

## §5 权限 / 视图 / 自助

### 5.1 权限码（`resource_type` = BO 名）

需求：`recruiting_requisition:submit|hold|close|cancel`；候选人：`candidate:create|update`（+ T6 `candidate:purge`）；申请：`job_application:move_stage|reject`；面试：`interview:schedule|submit_feedback`（后者主面试官与参与者本人）；Offer：`offer:issue|submit|revise|accept|decline|withdraw`（`revise` 为本期新增）。

CRUD 四码由 `category_config` 派生，不手播；code 格式统一 `<bo>:<action>`。

### 5.2 数据可见性

| 角色 | 范围 |
|---|---|
| 招聘专员 | 本 `org_unit` 子树全部需求/申请 |
| 用人经理 | 本人需求 + 其下申请（`stage` 只读，可评价） |
| 面试官 | 仅被指派的 `interviews`（含 `interview_participants` 本人行）+ 对应申请摘要 |
| 候选人 | **无账号**（不做门户） |

`org_scope: org_unit`；跨组织由既有 `data_scope` 收敛，B2 不新增规则。

### 5.3 视图与自助

需求列表（`status` 徽标 + 计划/入职进度 + 预算告警）、申请看板（列 = `stage`，卡片手机号脱敏）、面试日历（按 `interviewer_id`）、Offer 列表（`status` + `expires_on` 倒计时 + 编制告警）。PII 默认掩码，揭示走既有 PII 揭示策略（`pii_reveal_*` 参数）。本期无候选人自助，`self_service_api.py` 不改。

## §6 迁移与播种

### 6.1 `v558__hcm_recruiting_b2.py`（以落地时目录为准）

| 步骤 | 内容 |
|---|---|
| 1 | 建表：`recruiting_requisitions` → `candidates` → `job_applications` → `interviews` → `interview_participants` → `offers` → `offer_revisions`（7 张；§2 全部新列随建表一次生成，不追加 `ALTER`；DDL 由 YAML 生成，与 `generated_schema.sql` 逐字一致） |
| 2 | 索引：`ux_candidate_phone(tenant_id, phone)`、`idx_job_application_active(candidate_id, requisition_id, active_flag)`（**非唯一**）、`idx_job_application_stage`、`idx_interview_application_round(application_id, round_no)`（**非唯一**）、`ux_interview_participant(interview_id, interviewer_id)`、`ux_offer_application(application_id)`、`ux_offer_hire_employee(hire_employee_id)`、`ux_offer_revision(offer_id, revision_no)`、`idx_recruiting_requisition_status`、`idx_interview_scheduled_start` |
| 3 | 枚举：§2.8 的 **10 个** `NEW_ENUMS`（已存在则 SKIP） |
| 4 | 权限：§5.1 的动作码 `PERMISSION_SEED`（需求 4 / 候选人 `purge` 1 / 申请 2 / 面试 2 / Offer 6 含 `offer:revise`，共 15 条；`permissions(code,name,resource_type,action)`） |
| 5 | 参数：`hcm_recruiting_candidate_retention_months`（int，默认 12）、`hcm_recruiting_offer_expire_days`（int，默认 14）、`hcm_recruiting_requisition_headcount_mode`（text，默认 `warn`）、`hcm_recruiting_replacement_occupies_headcount`（bool，默认 `false`） |
| 6 | 菜单：沿用自动菜单机制，`ui_view_config` 驱动，两张子表 `skip_auto_menu: true`，不手写菜单 SQL |
| 7 | 回滚：`offer_revisions → offers → interview_participants → interviews → job_applications → candidates → recruiting_requisitions`；删枚举值/类型、15 权限码、4 参数（仅当无取值） |

### 6.2 分层登记（`meta/tests/layering_baseline.json` → `prefix_registry`）

| prefix | domain | layer | owner | since |
|---|---|---|---|---|
| `recruiting` | D10 | L1 | hcm | 2026-12-13 |
| `recruiting_requisition` | D10 | L1 | hcm | 2026-12-13 |
| `candidate` | D10 | L1 | hcm | 2026-12-13 |
| `job_application` | D10 | L1 | hcm | 2026-12-13 |
| `interview` | D10 | L1 | hcm | 2026-12-13 |
| `interview_participant` | D10 | L1 | hcm | 2026-12-13 |
| `offer` | D10 | L1 | hcm | 2026-12-13 |
| `offer_revision` | D10 | L1 | hcm | 2026-12-13 |

依据：HCM 既有条目（`employee`/`headcount`/`payslip`/`payroll_result`）均为 `D10 / L1 / hcm`，B2 同域同层，无跨层例外。7 张表 = 7 个表级 prefix；`recruiting` 为服务前缀（`recruiting_service.py`），`offer_service.py` 归 `offer` 前缀。

### 6.3 种子数据（仅 dev/test）

1 个 `OPEN` 需求（`NEW`，指向既有测试岗位）、1 个 `POOL` 需求（验证不占编制）、3 个候选人（3 种渠道，含 1 个 `FUTURE_OK + recontact_allowed=1`）、2 个申请（`INTERVIEW` / `OFFER` 各 1）、1 场 3 人 panel 面试（`LEAD + 2 PANEL`）、1 个 `ISSUED` Offer（`current_revision_no=2`，含 1 条改薪修订）；走测试 fixture，不写死在迁移里。

## §7 里程碑（T1–T8）

| # | 范围 | 涉及文件 | 验收测试 | 守卫影响 |
|---|---|---|---|---|
| **T1** | 元数据 7 个 YAML + 4 参数 | `meta/schemas/{recruiting_requisition,candidate,job_application,interview,interview_participants,offer,offer_revisions}.yaml` | `meta/tests/service/recruiting/test_recruiting_schema_contracts.py` | schema enum 一致性（10 新枚举须播种）；tenant paths（7 表需 `tenant_id`）；子表 `skip_auto_menu`/`generic_api_mode: read_only` 校验；service style（YAML 无 Python） |
| **T2** | 迁移 v558（7 表/索引/10 枚举/15 权限/4 参数） | `meta/migrations/v558__hcm_recruiting_b2.py`、`meta/schemas/generated_schema.sql` | `meta/tests/migrations/test_v558_hcm_recruiting.py` | 迁移幂等矩阵；权限码与 §5.1 一致；新列（`stage_entered_at`/`reject_reason_code`/`active_flag`/`current_revision_no`）齐备 |
| **T3** | 需求（含 `requisition_type`）+ 候选人（含同意字段）+ 申请 + 阶段（含受控回退） | `meta/services/recruiting_service.py` | `.../recruiting/test_{requisition,candidate,job_application}_service.py` | status write boundary；`stage_entered_at` 仅阶段写；回退须 `reason` + `change_events`；layering（登记 7 个 prefix） |
| **T4** | 面试安排/panel 评价/主面试官汇总 | `recruiting_service.py`（interview + participant 段） | `.../recruiting/test_interview_service.py`、`test_interview_panel.py` | service style guard；`(application_id, round_no)` 非唯一；`LEAD` 唯一；不引入 `jobs` 表 |
| **T5** | Offer 服务（含 `revise_offer` + 修订快照）+ 2 个审批点 | `meta/services/offer_service.py`、`offer.yaml`/`recruiting_requisition.yaml` 的 `approval`+`transitions` | `.../recruiting/test_offer_service.py`、`test_offer_revision.py`、`test_recruiting_approval.py` | `get_approval_meta` 可解析两 BO；修订后回 `PENDING_APPROVAL` 并重审；task 类型 `approval` |
| **T6** | PIPL 清理（保留 `candidate_key_hash`）+ Offer 过期 + 报表口径 | `recruiting_service.py`（`purge_expired_candidates`）、`offer_service.py`（`expire_offers`）、`scripts/` 任务注册 | `.../recruiting/test_recruiting_retention.py`、`test_offer_expiry.py` | retention 参数缺失回退默认（不得无期限）；purge 后 hash 保留可去重；job 幂等 |
| **T7** | `accept_offer → hire()` 接线 + 查重 + 编制硬校验 | `offer_service.py`（接线 + `count_inflight_offers`）、`employee_lifecycle_service.py`（仅调用方） | `.../recruiting/test_offer_accept_to_hire.py`、`test_recruiting_headcount_integration.py` | 编制矩阵 4 行全覆盖（含在途口径）；`RECRUITING_DUPLICATE_HIRE`；`stage_changed` 事件；`hire` replay 幂等 |
| **T8** | 需求类型 + 编制口径参数化（`REPLACEMENT`/`POOL`） | `recruiting_service.py`（需求检查点 delta）、`scripts/parameters` 种子、报表查询 | `.../recruiting/test_requisition_type_headcount.py` | `POOL` 恒不占编制且只能手动关闭；`REPLACEMENT` 参数默认 `false`；`headcount_filled` 仍只 `hire` 后 +1 |

## §8 验收

| ID | 场景 | 断言 | 测试文件 |
|---|---|---|---|
| A-1 | 需求提交 | `DRAFT→PENDING_APPROVAL`，生成 1 条 `tasks(type=approval)` | `test_recruiting_approval.py` |
| A-2 | 需求审批通过 | `OPEN`，`headcount_planned` 不变 | 同上 |
| A-3 | 需求软校验超编 | `capacity_warning` 非空且创建成功 | `test_recruiting_headcount_integration.py` |
| A-4 | 重复候选人 / 重复投递 | `duplicate_of` 非空不建行；重复投递 409 `RECRUITING_APPLICATION_DUPLICATE` | `test_candidate_service.py` |
| A-5 | 非法阶段跳转 / 终态回退 | 跳阶段或 `HIRED` 回退 409 `RECRUITING_STAGE_TRANSITION_INVALID`；回退缺 `reason` 422 | `test_job_application_service.py` |
| A-6 | 阶段推进留痕 | `change_events` 有 `event_type='stage_changed'` 且 `changed_fields=['stage']`；`stage_entered_at` 被重写、`updated_at` 同步 | 同上 |
| A-7 | CAS 并发冲突 | 1 胜 1 败（409 `RECRUITING_STAGE_VERSION_CONFLICT`） | 同上 |
| A-8 | 面试时间冲突 | 409 `RECRUITING_INTERVIEW_TIME_OVERLAP` | `test_interview_service.py` |
| A-9 | 一申请一 Offer | 第二次签发 409 | `test_offer_service.py` |
| A-10 | Offer 超编阻断 | 409 `RECRUITING_HEADCOUNT_EXCEEDED`，`hire` 未被调用 | `test_recruiting_headcount_integration.py` |
| A-11 | Offer 接受→入职 | Employee 生成、`hire_employee_id` 回填、申请 `HIRED` | `test_offer_accept_to_hire.py` |
| A-12 | 重复接受 / `hire` 失败 | `idempotent=True` 员工不增；失败时 Offer 仍 `ISSUED` 无残留 | 同上 |
| A-13 | 保留到期 | `retention_until = created_at + 参数月数`，参数缺失回退 12 | `test_recruiting_retention.py` |
| A-14 | Offer 过期 | 过期后接受 409；批处理置 `EXPIRED` | `test_offer_expiry.py` |
| A-15 | 权限 | 无 `offer:accept` 返回 403；无 `offer:revise` 修订 403 | `test_offer_service.py` |
| A-16 | 迁移幂等 | 重复执行 v558 无重复行；7 表/10 枚举/15 权限齐备 | `test_v558_hcm_recruiting.py` |
| A-17 | 受控跨阶段回退 | `INTERVIEW→SCREENING`、`OFFER→INTERVIEW`、`ACCEPTED→OFFER` 均成功（带 `reason` + `change_events`），`stage_entered_at` 刷新；`OFFER→INTERVIEW` 未先 `withdraw` 同期 Offer 则 409；`HIRED`/`REJECTED`/`WITHDRAWN` 回退 409 | `test_job_application_service.py` |
| A-18 | 淘汰原因枚举 | `reject_reason_code='OTHER'` 缺 note → 422 `RECRUITING_REJECT_REASON_REQUIRED`；缺 code 进 `REJECTED` → 422；按 code 聚合统计 | `test_job_application_service.py` |
| A-19 | Offer 修订重审 | 改薪 → `current_revision_no=2`、新 `offer_revisions` 行、`status=PENDING_APPROVAL`、生成 1 条 `tasks(type=approval)`；旧修订行不可变；审批中再修订 409 `RECRUITING_OFFER_REVISION_LOCKED` | `test_offer_revision.py` |
| A-20 | Panel 多面试官 | 同轮 3 人（`LEAD + 2 PANEL`）可安排；各自只写本人行；全部提交后 `interviews.status=COMPLETED`；非指派面试官 403 | `test_interview_panel.py` |
| A-21 | 编制在途口径 | 已有 1 个 `ISSUED` 未入职 Offer 时，新 Offer 接受被 block（delta=在途+1）；入职后 `headcount_filled` +1 且在途 -1，总占用不变 | `test_recruiting_headcount_integration.py` |
| A-22 | 再联系同意 | `CURRENT_ONLY` 不入池；`FUTURE_OK + recontact_allowed=1` 且 `consent_reference` 非空才可再联系；`opt_out_at` 非空 → 422 `RECRUITING_CONSENT_REQUIRED` | `test_candidate_service.py` |
| A-23 | 重复入职 | 同候选第二次 `hire` → 409 `RECRUITING_DUPLICATE_HIRE`，`employees` 行数不变；同 `request_id` replay 幂等成功 | `test_offer_accept_to_hire.py` |
| A-24 | `POOL` / `REPLACEMENT` 编制 | `POOL` 需求 warn 不阻断、恒不占编制、只能手动关闭；`REPLACEMENT` 在参数 `false` 时需求检查点 `delta=0`，切 `true` 后计入 | `test_requisition_type_headcount.py` |

## §9 风险 / 决策

### 9.1 明确不做（越界即拒）

渠道直连（招聘网站/ATS API/RPA 抓取）、简历解析（OCR/LLM 抽取）、AI 匹配评分、背调机构 API、候选人门户/账号体系、招聘 CRM（候选人关系运营/邮件营销）、电子签、**Offer Letter 打印/套打（归 P2，见 D-4）**、内推奖金/积分、多法人/多语言/多币种。

### 9.2 PIPL 保留与删除

| 项 | 设计 |
|---|---|
| 保留期 | `hcm_recruiting_candidate_retention_months`（默认 12）；创建时算 `retention_until`，**代码不出现天数常量** |
| 到期动作 | `purge_expired_candidates(ds, today, actor='system')`：删除/匿名化 `candidates` PII（`phone/email/birth_date`）+ 解绑简历附件；保留申请统计骨架（`stage`/`applied_at`/`candidate_no` 哈希） |
| 去重锚点 | purge **保留 `candidate_key_hash`**（`sha256(规范化手机号)`）与 `consent_scope`/`opt_out_at`，仅用于同人再投递去重与「不再联系」判定；不保留明文 PII（§2.3） |
| 归属与附件 | 删除由 HR 管理员发起（`candidate:purge`，T6 补播），定时任务仅做到期提醒/执行；简历附件随 `retention_until` 解绑并物理删除；`change_events` 保留（审计） |

### 9.3 已拍板决策（D-1～D-8）

| # | 议题 | 拍板结论 | 理由 / 影响 |
|---|---|---|---|
| D-1 | `interview_mode` 是否复用既有枚举 | **保留新增枚举**（`VIDEO/ONSITE/PHONE`） | 避免字符串漂移；落地前仍 `grep meta/schemas/enum*`，若已存在等价枚举改为复用（不新增第 11 个）→ §2.8 / §6.1 |
| D-2 | `employment_type` 取值来源 | **复用既有枚举**，招聘侧只读引用 | 不新建、不改写；Offer 存既有 enum 值，`hire()` 直接透传 → §2.2 / §3.3 |
| D-3 | Offer Letter 是否进 `person_documents` | **不写**，存招聘侧 `offers.attachment_ref` | 候选人尚无 `person_id`（`register_candidate` 只建 `candidates`）；`person_documents` 以 person 为父，强写会产生假关联。入职后如需归档，由 `hire()` 回调补写 → §2.6 / C-7 |
| D-4 | Offer Letter 打印是否本期做 | **不做，归 P2** | 需模板变量白名单 + `document:` 六件套 + 打印编号；本期编号由服务生成，不启用 `document` → §9.1 / C-8 |
| D-5 | `hire()` 幂等与查重 | `job_applications.hired_employee_id` **唯一** + hire 前查重（证件号 hash / 邮箱），重复即 `RECRUITING_DUPLICATE_HIRE` 409 | 同 `request_id` replay 幂等成功；非 replay 的重复入职一律 409，不产生第二份员工 → §3.3 / §3.6 |
| D-6 | 内推人是否关联账号 | **可空关联** `users.user_id`（`candidates.referrer_user_id`，仅 `source_channel='REFERRAL'` 使用）；**不做**内推奖金/积分 | 渠道统计可归因到人；奖金属薪酬域，越界不做 → §2.3 |
| D-7 | 保留期是否硬编码 | **默认 12 个月，参数化**（`hcm_recruiting_candidate_retention_months`，经 `read_parameter` 读取） | 法务可改；缺失 fail-safe 回退 12，不得无期限 → §2.3 / §9.2 |
| D-8 | 面试待办是否新建对象 | **复用 `tasks`**，任务来源标 `recruiting`（并关联 `interview_id`） | 不新建 todo 表；面试官入口沿用既有任务列表 → §3.2 / T4 |

### 9.4 风险

| 风险 | 等级 | 缓解 |
|---|---|---|
| R-1 `hire()` 无 person 查重 → 重复入职 | 高 | `offer.ukey` 幂等 + `offers.application_id` 唯一 + hire 前查重（`hired_employee_id` 唯一 / 证件号 hash / 邮箱，D-5） |
| R-2 编制「软→硬」口径漂移 | 高 | 需求 warn、Offer 接受 block、入职 block，三处同一 `count_position_occupancy()` + `count_inflight_offers()` 在途口径（D-8） |
| R-3 绕过服务直改阶段/状态 | 中 | 7 BO 中 6 个 `read_only`（仅 `candidate` 可写）；`ui_view_config` 不给编辑入口 |
| R-4 PIPL 保留策略执行不到位 | 中 | 参数化 + 到期批处理 + A-13/A-14；purge 保留 `candidate_key_hash` 但无明文 PII |
| R-5 受控回退绕过下游副作用（Offer 未撤） | 中 | 回退同事务校验同期 Offer/`hired_employee_id`，`HIRED` 终态守卫（A-17） |
| R-6 修订未重审即签发 | 中 | `revise_offer` 强制回 `PENDING_APPROVAL` + `create_task`，审批中锁 409（A-19） |

## §10 单一事实审视报告 + 修正清单

### 10.1 冲突 / 双主人 / 状态唯一写入点

| # | 类型 | 事实 | 判定 |
|---|---|---|---|
| C-1 | 双主人（需求） | `service_requests` 与 `recruiting_requisitions` 都能承载「招聘需求」 | 冲突 → `service_requests` 不用于招聘需求 |
| C-2 | 双主人（岗位状态） | 需求 OPEN 想改 `position.hiring_status`；岗位 YAML 无 transitions | 冲突 → 招聘服务对 `positions` 只读 |
| C-3 | 双主人（编制） | `count_position_occupancy()` vs 需求 `headcount_filled` | 边界清晰：占用 = `count_position_occupancy()`（assignments，含已入职）+ 在途 Offer（`ISSUED/ACCEPTED` 未入职）派生；`headcount_filled` 仅展示、只 `hire` 后 +1 |
| C-4 | 状态唯一写入点 | `transitions`/`apply_state` 与服务 CAS 都可写 `status` | 冲突 → `read_only` + 仅 transition 写 |
| C-5 | 状态唯一写入点（阶段） | `stage` 非 `status`；守卫只守 `status` | 已规避 → `move_application_stage` 单点 CAS |
| C-6 | 留痕双写 | CRUD 自动 `change_events` vs handler 显式 emit | 可接受：handler 路径不自动写，显式 emit 不重复 |
| C-7 | 文档双主人 | `attachments`（候选人）vs `person_documents`（员工） | 冲突 → 候选人只用 `attachments`；Offer Letter 存 `offers.attachment_ref`（D-3） |
| C-8 | 编号双主人 | 服务生成编号 vs `document:` 六件套出号 | 本期不冲突（不启用 `document`）；打印归 P2（D-4） |
| C-9 | 审批双引擎 | `approval` 挂载 vs `service_requests` 自带审批 | 冲突 → 招聘域只用 `approval` 挂载 |
| C-10 | 计数真源 | `headcount_filled` 与 `stage=HIRED` 都可数 | 冲突 → 报表以 `job_applications` 为真源，`headcount_filled` 仅展示（仍只在 `hire` 后 +1） |
| C-11 | Offer 版本双写 | `offers` 当前值 vs `offer_revisions` 历史快照 | 边界清晰：`offers` 只存当前生效值，`offer_revisions` 只 append、不可变，单向由服务写入，不做双向同步 |

> 本次修订来源：竞品研究 `research-recruiting-head-vendors-2026-12-13.md` §7（B-01～B-09）；C-3/C-10 的编制口径随之改为「`filled` + 在途 Offer」。

### 10.2 修正清单

| ID | 修正 | 落地位置 |
|---|---|---|
| F-1 | 删除「用 `service_requests` 承载招聘需求」方案 | §1.3 / C-1 |
| F-2 | 招聘服务对 `positions` 只读；需求 OPEN 不改岗位 `hiring_status` | §3.2 / C-2 |
| F-3 | 7 个对象中 6 个 BO `read_only`（仅 `candidate` 可写）；`stage` 列避开 `status` 守卫，服务内 CAS 单写 | §2.4 / §2.7 |
| F-4 | `headcount_filled` 改为「`hire` 成功回调 +1」，报表口径统一取 `job_applications` | §3.2 / C-10 |
| F-5 | 简历/Offer 附件只走 `attachments` + `attachment_links`，不写 `person_documents` | §1.4 / C-7 |
| F-6 | 编号统一由服务生成（`RQ/CD/JA/OF-YYYYMM-####`），不启用 `document`；做打印再切六件套 | §2.7 / C-8 |
| F-7 | 审批只经 `ApprovalTaskService.create_task` + `decide_and_apply`，禁止服务直接改审批态 | §1.3 / C-9 |
| F-8 | 保留参数缺失时回退默认 12 个月（fail-safe，不得无期限） | §2.3 / §9.2 |
| F-9 | `stage_changed_at` 拆为 `stage_entered_at`（仅阶段写）+ `updated_at`（通用）；回退与跨阶段均重写 `stage_entered_at` | §2.4 / §3.5 / B-01 |
| F-10 | 淘汰原因枚举化：`reject_reason_code` + `reject_reason_note`（`OTHER` 必填），拒绝原因码统一走 `application_reject_reason` | §2.4 / §2.8 / B-02 |
| F-11 | Offer 版本化：`offer_revisions`（append-only）+ `offers.current_revision_no`；改薪/改期/改入职日必须新修订并回 `PENDING_APPROVAL` 重审 | §2.6 / §2.6.1 / B-05 |
| F-12 | 编制口径改为「在岗占用（`count_position_occupancy`）+ 在途 Offer（`ISSUED/ACCEPTED`）」派生；`headcount_filled` 仍只在 `hire` 后 +1；`REPLACEMENT` 由参数 `hcm_recruiting_replacement_occupies_headcount` 切换 | §3.4 / C-3 / B-08 |
| F-13 | 「同候选同需求仅一条活跃申请」改为**服务层守卫**，索引降级为非唯一 `idx_job_application_active`；MySQL 无部分唯一索引，`(candidate_id, requisition_id, active_flag)` 唯一会误伤多条已终态申请（`active_flag=0`） | §2.4 / §3.3 / §6 / B-03 |

> 审视结论：7 个对象中 6 个 `read_only`（仅 `candidate` 可写），无共享状态列；额外纪律只有三条——C-4（`status` 只能由 transition 写）、C-2（岗位状态只读）、C-11（修订只 append 不回写）。其余均为「只读引用 + 服务单写」。