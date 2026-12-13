# B2 招聘 ATS 实现规格（HCM Recruiting）

> 日期：2026-12-13 ｜ 状态：草案（待 PM 评审） ｜ 范围来源：`docs/specs/research-fusion-workday-recruiting-2026-12-13.md` §8
> 模板：`docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md` ｜ 枚举/权限/迁移惯例：`spec-hcm-payroll-b1-2026-12-12.md` §2/§6
> 定位：`docs/specs/roadmap-hcm-2026-12-10.md` §5 Phase B（B2 = 招聘到入职闭环，不做渠道直连）
> 代码基线：`meta/schemas/*.yaml` + `meta/services/*.py` + `meta/migrations/`（最大 v557，下一个空闲 v558）

## §0 结论先行

用 5 个新对象（`recruiting_requisition` / `candidate` / `job_application` / `interview` / `offer`）+ 2 个新服务模块，把「需求审批 → 候选人 → 面试 → Offer 审批/接受 → `hire()`」串成一条链；不新建审批引擎、不新建编制账本、不做渠道/解析/评分/门户/电子签。

| # | 决策 | 落地方式（真实契约） | 依据 |
|---|---|---|---|
| D1 | 5 对象；`job_application` 不复用平台 `transitions` | `generic_api_mode: read_only`，无 `transitions`；阶段由 `move_application_stage()` 以 `stage` 列 CAS 推进 | 研究稿 §6.2 |
| D2 | 阶段留痕走 `change_events`，不建历史表 | `ChangeEventEmitter(ds, 'job_application').emit(id, 'stage_changed', {'stage': (old, new)})` → `ChangeNotificationService.publish_event`（fail-open） | `meta/core/change_event_emitter.py:26` |
| D3 | 需求软校验、Offer 接受硬校验 | `admission_check(..., checkpoint='requisition')` warn；接受前 `checkpoint='offer'` 显式 block；最终硬闸仍是 `hire()` 内 `checkpoint='onboarding'` | `headcount_check_service.py:291/395`；`employee_lifecycle_service.py:133` |
| D4 | 审批只接 2 点（需求、Offer），复用平台审批挂载 | BO 声明 `approval: {table, amount_fields}` + `ApprovalTaskService.create_task()` + `decision_effect.decide_and_apply()` | §1.3 |
| D5 | 渠道只留枚举 + 备注；简历只存附件 + 人工字段 | `candidate.source_channel` + `source_detail`；简历走 `attachment_service.upload_and_link()`，**不进** `person_documents` | `attachment_service.py:551` |
| D6 | 迁移 v558；权限码 `<bo>:<action>` | `v558__hcm_recruiting_b2.py`（`NEW_ENUMS` + `PERMISSION_SEED` 照抄 v548） | `v548__hcm_payroll_result_payslip.py:213/227` |
| D7 | 7 个里程碑，T7 才接 `hire()` | 见 §7 | 本文 |

**不做**（§9.1）：渠道直连、简历解析、AI 匹配评分、背调机构 API、候选人门户/账号、招聘 CRM、电子签、多法人/多语言/多币种。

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
| 调用方 | 仓库内**无**调用点（B2 是首个接线方，见 §9.3 Q-5） |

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

`recruiting_requisition 1─n job_application n─1 candidate`；`job_application 1─n interview`、`1─1 offer`；`offer(accepted) → hire() → employee`；`position 1─n recruiting_requisition`（计划编制来源，可空）。

### 2.2 `recruiting_requisition`（招聘需求）

`table_name: recruiting_requisitions`；服务 `recruiting_service.py`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | 主键 |
| `requisition_no` | varchar(40) | 是 | 需求单号 `RQ-YYYYMM-####`（服务内生成，唯一） |
| `position_id` | integer | 否 | 关联 `positions`；空表示「新增岗位意向」 |
| `org_unit_id` | integer | 是 | 需求归属组织 |
| `job_title` | varchar(100) | 是 | 招聘职位名 |
| `headcount_planned` | integer | 是 | 计划人数（≥1） |
| `headcount_filled` | integer | 是 | 已入职人数（默认 0，仅 `hire` 成功 +1） |
| `employment_type` | varchar(20) | 是 | 复用既有 `employment_type` 口径 |
| `budgeted_fte` | real | 否 | 传 `headcount_check(budgeted_fte=...)` |
| `target_start_date` | date | 否 | 期望到岗 |
| `priority` | varchar(10) | 否 | `HIGH/NORMAL/LOW`（CHECK，不进枚举） |
| `requester_id` / `reason` | integer / varchar(500) | 是 / 否 | 需求人 / 需求理由 |
| `status` | varchar(20) | 是 | `recruiting_requisition_status` |
| `closed_at` | datetime | 否 | 关闭/取消时间 |
| `version` | integer | 是 | 乐观锁（审批回写与编辑互斥） |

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
| `resume_attachment_id` | integer | 否 | `attachments.id`（不建 FK，允许替换） |
| `consent_obtained_at` / `consent_reference` | datetime / varchar(200) | 否 | 收集授权时间 / 授权凭证说明（不建 consent 对象） |
| `retention_until` | datetime | 是 | 保留到期 = 创建时间 + `hcm_recruiting_candidate_retention_months` |

> PIPL：`retention_until` 由服务计算，**不硬编码天数**；参数经 `read_parameter(ds, code, default=12)` 读取，缺失回退 12（fail-safe）；清理见 §9.2。

### 2.4 `job_application`（应聘申请 / 阶段载体）

`table_name: job_applications`；`generic_api_mode: read_only`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `application_no` | integer / varchar(40) | 是 | 主键 / 申请号 `JA-YYYYMM-####` |
| `candidate_id` / `requisition_id` | integer | 是 | FK，唯一组合 `(candidate_id, requisition_id)` |
| `position_id` / `org_unit_id` | integer | 否 | 冗余自需求（`hire` 需要） |
| `stage` | varchar(20) | 是 | `job_application_stage`（**列名 `stage` 而非 `status`**） |
| `stage_changed_at` / `stage_owner_id` | datetime / integer | 是 / 否 | 阶段更新时间 / 当前责任人 |
| `applied_at` / `closed_at` | datetime | 是 / 否 | 投递 / 终态时间 |
| `reject_reason` | varchar(200) | 否 | 淘汰原因（文本，不建枚举） |
| `version` | integer | 是 | CAS 版本（阶段推进用） |

**为什么不复用 `transitions`（结论与理由）**：① 平台 `transitions` 是「动作驱动状态机、`apply_state` 单点写 `status`」，而招聘阶段是看板移动（允许回退/长时间停留/并行），写成状态机会产生大量伪动作；② `test_status_write_boundary.py` 以 `status` 列名守卫，用 `stage` + 服务内 CAS 可合法避开却仍保持单写；③ 阶段留痕用 `change_events(stage_changed)` 足以审计，**不建 `job_application_stage_history`**（避免第三份真源）；后续「阶段停留时长」报表从事件派生视图，不建表。

### 2.5 `interview`（面试）

`table_name: interviews`；`generic_api_mode: read_only`。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` / `application_id` | integer | 是 | 主键 / FK `job_applications.id` |
| `round_no` | integer | 是 | 轮次（同申请内唯一） |
| `mode` | varchar(20) | 是 | `interview_mode`（VIDEO/ONSITE/PHONE） |
| `scheduled_start` / `scheduled_end` | datetime | 是 | 开始 / 结束（须 > 开始） |
| `interviewer_id` | integer | 是 | 面试官（`users.id`） |
| `status` | varchar(20) | 是 | `interview_status` |
| `score` / `recommendation` | integer / varchar(20) | 否 | 1–5 总分 / `STRONG_YES/YES/NO/STRONG_NO`（CHECK） |
| `feedback` / `submitted_at` | text / datetime | 否 | 评语 / 提交时间 |

> MVP 取舍：研究稿 §6.2 的 `interview_feedback` 简化为「一轮一面试官一张评分」，落 `interviews`；P1 再拆子表（不预留字段）。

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
| `expires_on` | date | 是 | 接受截止（过期置 EXPIRED） |
| `issued_at` / `responded_at` | datetime | 否 | 签发 / 回应 |
| `decline_reason` | varchar(200) | 否 | 拒绝原因（文本） |
| `hire_employee_id` | integer | 否 | `hire()` 成功回填（防重复入职锚点） |
| `version` | integer | 是 | CAS |

### 2.7 元数据契约表

| BO | table_name | generic_api_mode | transitions | action_runtime | approval | attachment | ui_view_config | org_scope | document |
|---|---|---|---|---|---|---|---|---|---|
| `recruiting_requisition` | `recruiting_requisitions` | `read_only` | `submit/approve/reject/hold/resume/close/cancel` | `submit/hold/resume/close/cancel` → `recruiting_service:*_requisition_handler` | `{table: recruiting_requisitions, amount_fields: []}` | 关闭 | 列表（status 徽标 + 计划/入职进度） | `org_unit` | 不启用 |
| `candidate` | `candidates` | `crud` | 无 | 无 | 无 | **启用**（简历：`link_role='resume'`, `is_primary=true`） | 表单（PII 脱敏） | `org_unit` | 不启用 |
| `job_application` | `job_applications` | `read_only` | **无（刻意）** | 无（`move_stage`/`reject` 走服务 API） | 无 | 启用（可选） | 看板（按 `stage` 分列） | `org_unit` | 不启用 |
| `interview` | `interviews` | `read_only` | 无 | 无（`submit_feedback` 走服务 API） | 无 | 关闭 | 日历 + 列表 | `org_unit` | 不启用 |
| `offer` | `offers` | `read_only` | `submit/approve/reject/issue/accept/decline/expire/withdraw` | `issue/accept/decline/withdraw` → `offer_service:*_handler` | `{table: offers, amount_fields: []}` | 启用（Offer 附件/扫描件） | 列表 + 详情 | `org_unit` | 不启用（§9.3 Q-4） |

约定：`semantics` 必填 `number_field`（`requisition_no`/`candidate_no`/`application_no`/`offer_no`）、`title_field`、`status_field`（`job_application` 留空并声明 `stage_field: stage`）；`ui_view_config` 只声明字段顺序/分组。

### 2.8 枚举清单（只新增必要项）

| 枚举 | 取值 | 必要性 |
|---|---|---|
| `recruiting_requisition_status`（新） | DRAFT / PENDING_APPROVAL / OPEN / ON_HOLD / CLOSED / CANCELLED | 需求生命周期 |
| `job_application_stage`（新） | APPLIED / SCREENING / INTERVIEW / OFFER / ACCEPTED / HIRED / REJECTED / WITHDRAWN | 阶段看板 |
| `interview_status`（新） | SCHEDULED / COMPLETED / CANCELLED / NO_SHOW | 面试状态 |
| `offer_status`（新） | DRAFT / PENDING_APPROVAL / ISSUED / ACCEPTED / DECLINED / EXPIRED / WITHDRAWN | Offer 状态 |
| `candidate_source_channel`（新） | AGENCY / REFERRAL / JOB_BOARD / CAMPUS / WALK_IN / INTERNAL / OTHER | 渠道统计唯一维度 |
| `interview_mode`（新，落地前先 grep 复用） | VIDEO / ONSITE / PHONE | 面试安排 |

复用（不新增）：`hcm_position_status`、`hcm_position_hiring_status`（只读）、`employment_type`、`currencies`、`persons`/`orgs`/`users`。`priority`/`gender`/`recommendation`/`highest_education` 用 `VARCHAR + CHECK`，不进枚举表（避免枚举膨胀）。

## §3 服务契约

### 3.1 模块划分

| 模块 | 层 | 职责 |
|---|---|---|
| `meta/services/recruiting_service.py`（新） | D10 / L1 | 需求（含审批提交）、候选人、申请阶段、面试 |
| `meta/services/offer_service.py`（新） | D10 / L1 | Offer 签发/审批/接受/拒绝/过期 + 调 `hire()` |
| `meta/services/employee_lifecycle_service.py`（改） | D10 / L1 | `hire()` **签名不变**，仅新增 `reason_code='recruiting_hire'` 调用方（T7） |

服务风格：模块级函数 + 显式 `data_source` + dataclass 结果，无隐式事务（沿用 HCM `*_service.py` 风格）。

### 3.2 函数契约

| 函数 | 签名要点 | 返回 | 幂等/事务 |
|---|---|---|---|
| `create_requisition` | `(ds, *, position_id=None, org_unit_id, job_title, headcount_planned, requester_id, employment_type, budgeted_fte=None, target_start_date=None, reason=None, tenant_id=None)` | `{requisition_id, requisition_no, status, capacity_warning}` | 单事务；号段事务内生成 |
| `submit_requisition` | `(ds, requisition_id, *, actor, request_id=None)` | `{status='PENDING_APPROVAL', task_id}` | `create_task('recruiting_requisition', id)`；`request_id` 幂等 |
| `hold/resume/close/cancel_requisition` | `(ds, requisition_id, *, actor, reason=None)` | `{status}` | `version` CAS；`close` 校验 `headcount_filled>=headcount_planned` 或显式 `force` |
| `register_candidate` | `(ds, *, name, phone, source_channel, email=None, resume_file=None, consent_reference=None, ...)` | `{candidate_id, candidate_no, duplicate_of}` | 查重键 `(tenant_id, phone)`，命中返回 `duplicate_of` 不新建 |
| `create_application` | `(ds, *, candidate_id, requisition_id, actor)` | `{application_id, application_no, stage='APPLIED'}` | 唯一 `(candidate_id, requisition_id)`；需求须 `OPEN` |
| `move_application_stage` | `(ds, application_id, *, to_stage, actor, reason=None, expected_version=None)` | `{stage, version}` | `UPDATE ... SET stage=?, stage_changed_at=?, version=version+1 WHERE id=? AND version=?`；随后显式 emit `stage_changed` |
| `schedule_interview` | `(ds, *, application_id, round_no, mode, scheduled_start, scheduled_end, interviewer_id, actor)` | `{interview_id, status='SCHEDULED'}` | 唯一 `(application_id, round_no)`；时间重叠校验 |
| `submit_interview_feedback` | `(ds, interview_id, *, score, recommendation, feedback, actor)` | `{status='COMPLETED', next_stage_hint}` | CAS/`apply_state`；显式写 `change_events` |
| `issue_offer` | `(ds, *, application_id, base_salary, currency_id, proposed_start_date, probation_months, expires_on, actor)` | `{offer_id, offer_no, status='DRAFT', headcount_warning}` | 一申请一 Offer；`admission_check(checkpoint='offer', mode='warn')` |
| `submit_offer` | `(ds, offer_id, *, actor)` | `{status='PENDING_APPROVAL', task_id}` | `create_task('offer', id)` |
| `accept_offer` | `(ds, offer_id, *, actor, request_id=None)` | `{status='ACCEPTED', employee_id, idempotent}` | ① `admission_check(checkpoint='offer')` ② CAS ACCEPTED ③ 调 `hire(request_id='offer:%s' % ukey)` ④ 回填 `hire_employee_id` |
| `decline_offer` / `withdraw_offer` / `expire_offers` | `(ds, offer_id, *, actor, reason=None)` / `(ds, *, today, actor='system')` | `{status}` / `{expired_count}` | CAS；批处理幂等 |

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

约束：① 只有 `offer_service.accept_offer()` 可调 `hire()`（API 层禁止直调）；② 接受前 `stage` 必须 `OFFER`，接受后 `ACCEPTED`，`hire` 成功后 `HIRED`；③ `hire` 抛 `LifecycleError` 时 Offer 保持 `ISSUED`，不吞异常（§3.6）。

### 3.4 编制校验矩阵

| 触发点 | 调用 | 检查点 | 默认模式 | 超编结果 |
|---|---|---|---|---|
| 需求创建/提交 | `admission_check(checkpoint='requisition', delta=headcount_planned)` | `requisition` | `warn` | 返回 `capacity_warning`，不阻断 |
| Offer 签发 | `admission_check(checkpoint='offer', delta=1)` | `offer` | `warn` | 审批页告警 |
| Offer 接受前置 | 同上（显式 `mode='block'`） | `offer` | `block` | `RECRUITING_HEADCOUNT_EXCEEDED`，不调 `hire` |
| 入职 | `hire()` 内部 `headcount_check(checkpoint='onboarding')` | `onboarding` | 既有策略 | `LifecycleError('headcount_exceeded')` |

单一计算源：占用一律由 `count_position_occupancy()` 计算；B2 不新增占用表、不写 `position` 计数列。

### 3.5 阶段机（`job_application_stage`）

| from | 允许 to | 触发者 |
|---|---|---|
| APPLIED | SCREENING / REJECTED / WITHDRAWN | HR |
| SCREENING | INTERVIEW / REJECTED / WITHDRAWN | HR |
| INTERVIEW | OFFER / REJECTED / WITHDRAWN | HR + 面试结论 |
| OFFER | ACCEPTED / REJECTED / WITHDRAWN | Offer 结果 |
| ACCEPTED | HIRED / WITHDRAWN | `hire()` 成功 / 候选人反悔 |
| HIRED / REJECTED / WITHDRAWN | —（终态，不可回退） | — |

回退（仅 `SCREENING/INTERVIEW/OFFER/ACCEPTED → 上一阶段`）必须带 `reason`，写入 `change_events`。

### 3.6 错误码与事务边界

| 错误码 | 场景 | HTTP |
|---|---|---|
| `RECRUITING_REQUISITION_NOT_OPEN` | 非 OPEN 需求下新建申请 | 409 |
| `RECRUITING_REQUISITION_HEADCOUNT_INVALID` | `headcount_planned < 1` | 422 |
| `RECRUITING_CANDIDATE_DUPLICATE` | 同租户同手机号已存在（含 `duplicate_of`） | 409 |
| `RECRUITING_APPLICATION_DUPLICATE` | 同候选同需求重复投递 | 409 |
| `RECRUITING_STAGE_TRANSITION_INVALID` | 非法跳转 / 终态回退 | 409 |
| `RECRUITING_STAGE_VERSION_CONFLICT` | CAS 失败 | 409 |
| `RECRUITING_INTERVIEW_TIME_OVERLAP` | 面试官时间冲突 | 409 |
| `RECRUITING_OFFER_DUPLICATE` | 一申请多 Offer | 409 |
| `RECRUITING_OFFER_EXPIRED` | 超过 `expires_on` 接受 | 409 |
| `RECRUITING_HEADCOUNT_EXCEEDED` | `checkpoint='offer'` 阻断（含 `detail`） | 409 |
| `RECRUITING_HIRE_FAILED` | `hire()` 抛 `LifecycleError`（透传 `code`） | 422 |

| 边界 | 规则 |
|---|---|
| 事务 A | `accept_offer` 的 CAS + `hire()` + 回填**同一 DB 事务**（`hire` 接受外部 `data_source`），失败整体回滚 |
| 事务 B/C | 阶段推进与显式 `change_events` 同事务（emitter fail-open）；审批决策由 `decide_and_apply` 自带事务，B2 服务不得二次 `commit()` |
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

需求：`recruiting_requisition:submit|hold|close|cancel`；候选人：`candidate:create|update`（+ T6 `candidate:purge`）；申请：`job_application:move_stage|reject`；面试：`interview:schedule|submit_feedback`（后者仅面试官本人）；Offer：`offer:issue|submit|accept|decline|withdraw`。

CRUD 四码由 `category_config` 派生，不手播；code 格式统一 `<bo>:<action>`。

### 5.2 数据可见性

| 角色 | 范围 |
|---|---|
| 招聘专员 | 本 `org_unit` 子树全部需求/申请 |
| 用人经理 | 本人需求 + 其下申请（`stage` 只读，可评价） |
| 面试官 | 仅被指派的 `interviews` + 对应申请摘要 |
| 候选人 | **无账号**（不做门户） |

`org_scope: org_unit`；跨组织由既有 `data_scope` 收敛，B2 不新增规则。

### 5.3 视图与自助

需求列表（`status` 徽标 + 计划/入职进度 + 预算告警）、申请看板（列 = `stage`，卡片手机号脱敏）、面试日历（按 `interviewer_id`）、Offer 列表（`status` + `expires_on` 倒计时 + 编制告警）。PII 默认掩码，揭示走既有 PII 揭示策略（`pii_reveal_*` 参数）。本期无候选人自助，`self_service_api.py` 不改。

## §6 迁移与播种

### 6.1 `v558__hcm_recruiting_b2.py`（以落地时目录为准）

| 步骤 | 内容 |
|---|---|
| 1 | 建表：`recruiting_requisitions` → `candidates` → `job_applications` → `interviews` → `offers`（DDL 由 YAML 生成，与 `generated_schema.sql` 逐字一致） |
| 2 | 索引：`ux_candidate_phone(tenant_id, phone)`、`ux_job_application_candidate_requisition`、`ux_interview_application_round`、`ux_offer_application`、`idx_recruiting_requisition_status`、`idx_job_application_stage`、`idx_interview_scheduled_start` |
| 3 | 枚举：§2.8 的 6 个 `NEW_ENUMS`（已存在则 SKIP） |
| 4 | 权限：§5.1 的 11 个 `PERMISSION_SEED`（`permissions(code,name,resource_type,action)`） |
| 5 | 参数：`hcm_recruiting_candidate_retention_months`（int，默认 12）、`hcm_recruiting_offer_expire_days`（int，默认 14）、`hcm_recruiting_requisition_headcount_mode`（text，默认 `warn`） |
| 6 | 菜单：沿用自动菜单机制，`ui_view_config` 驱动，不手写菜单 SQL |
| 7 | 回滚：`offers → interviews → job_applications → candidates → recruiting_requisitions`；删枚举值/类型、11 权限码、3 参数（仅当无取值） |

### 6.2 分层登记（`meta/tests/layering_baseline.json` → `prefix_registry`）

| prefix | domain | layer | owner | since |
|---|---|---|---|---|
| `recruiting` | D10 | L1 | hcm | 2026-12-13 |
| `recruiting_requisition` | D10 | L1 | hcm | 2026-12-13 |
| `candidate` | D10 | L1 | hcm | 2026-12-13 |
| `job_application` | D10 | L1 | hcm | 2026-12-13 |
| `interview` | D10 | L1 | hcm | 2026-12-13 |
| `offer` | D10 | L1 | hcm | 2026-12-13 |

依据：HCM 既有条目（`employee`/`headcount`/`payslip`/`payroll_result`）均为 `D10 / L1 / hcm`，B2 同域同层，无跨层例外。

### 6.3 种子数据（仅 dev/test）

1 个 `OPEN` 需求（指向既有测试岗位）、3 个候选人（3 种渠道）、2 个申请（`INTERVIEW` / `OFFER` 各 1）、1 个 `ISSUED` Offer；走测试 fixture，不写死在迁移里。

## §7 里程碑（T1–T7）

| # | 范围 | 涉及文件 | 验收测试 | 守卫影响 |
|---|---|---|---|---|
| **T1** | 元数据 5 个 YAML + 3 参数 | `meta/schemas/{recruiting_requisition,candidate,job_application,interview,offer}.yaml` | `meta/tests/service/recruiting/test_recruiting_schema_contracts.py` | schema enum 一致性（6 新枚举须播种）；tenant paths（5 表需 `tenant_id`）；service style（YAML 无 Python） |
| **T2** | 迁移 v558（建表/索引/枚举/权限/参数） | `meta/migrations/v558__hcm_recruiting_b2.py`、`meta/schemas/generated_schema.sql` | `meta/tests/migrations/test_v558_hcm_recruiting.py` | 迁移幂等矩阵；权限码与 §5.1 一致 |
| **T3** | 需求 + 候选人 + 申请 + 阶段 | `meta/services/recruiting_service.py` | `.../recruiting/test_{requisition,candidate,job_application}_service.py` | status write boundary；layering（登记 4 个 prefix） |
| **T4** | 面试安排/评价 | `recruiting_service.py`（interview 段） | `.../recruiting/test_interview_service.py` | service style guard；不引入 `jobs` 表 |
| **T5** | Offer 服务 + 2 个审批点 | `meta/services/offer_service.py`、`offer.yaml`/`recruiting_requisition.yaml` 的 `approval`+`transitions` | `.../recruiting/test_offer_service.py`、`test_recruiting_approval.py` | `get_approval_meta` 可解析两 BO；task 类型 `approval` |
| **T6** | PIPL 清理 + Offer 过期 + 报表口径 | `recruiting_service.py`（`purge_expired_candidates`）、`offer_service.py`（`expire_offers`）、`scripts/` 任务注册 | `.../recruiting/test_recruiting_retention.py`、`test_offer_expiry.py` | retention 参数缺失回退默认（不得无期限）；job 幂等 |
| **T7** | `accept_offer → hire()` 接线 + 编制硬校验 | `offer_service.py`（接线）、`employee_lifecycle_service.py`（仅调用方） | `.../recruiting/test_offer_accept_to_hire.py`、`test_recruiting_headcount_integration.py` | 编制矩阵 4 行全覆盖；`stage_changed` 事件；`hire` replay 幂等 |

## §8 验收

| ID | 场景 | 断言 | 测试文件 |
|---|---|---|---|
| A-1 | 需求提交 | `DRAFT→PENDING_APPROVAL`，生成 1 条 `tasks(type=approval)` | `test_recruiting_approval.py` |
| A-2 | 需求审批通过 | `OPEN`，`headcount_planned` 不变 | 同上 |
| A-3 | 需求软校验超编 | `capacity_warning` 非空且创建成功 | `test_recruiting_headcount_integration.py` |
| A-4 | 重复候选人 / 重复投递 | `duplicate_of` 非空不建行；重复投递 409 `RECRUITING_APPLICATION_DUPLICATE` | `test_candidate_service.py` |
| A-5 | 非法阶段跳转 / 终态回退 | 409 `RECRUITING_STAGE_TRANSITION_INVALID` | `test_job_application_service.py` |
| A-6 | 阶段推进留痕 | `change_events` 有 `event_type='stage_changed'` 且 `changed_fields=['stage']` | 同上 |
| A-7 | CAS 并发冲突 | 1 胜 1 败（409 `RECRUITING_STAGE_VERSION_CONFLICT`） | 同上 |
| A-8 | 面试时间冲突 | 409 `RECRUITING_INTERVIEW_TIME_OVERLAP` | `test_interview_service.py` |
| A-9 | 一申请一 Offer | 第二次签发 409 | `test_offer_service.py` |
| A-10 | Offer 超编阻断 | 409 `RECRUITING_HEADCOUNT_EXCEEDED`，`hire` 未被调用 | `test_recruiting_headcount_integration.py` |
| A-11 | Offer 接受→入职 | Employee 生成、`hire_employee_id` 回填、申请 `HIRED` | `test_offer_accept_to_hire.py` |
| A-12 | 重复接受 / `hire` 失败 | `idempotent=True` 员工不增；失败时 Offer 仍 `ISSUED` 无残留 | 同上 |
| A-13 | 保留到期 | `retention_until = created_at + 参数月数`，参数缺失回退 12 | `test_recruiting_retention.py` |
| A-14 | Offer 过期 | 过期后接受 409；批处理置 `EXPIRED` | `test_offer_expiry.py` |
| A-15 | 权限 | 无 `offer:accept` 返回 403 | `test_offer_service.py` |
| A-16 | 迁移幂等 | 重复执行 v558 无重复行 | `test_v558_hcm_recruiting.py` |

## §9 风险 / 待确认

### 9.1 明确不做（越界即拒）

渠道直连（招聘网站/ATS API/RPA 抓取）、简历解析（OCR/LLM 抽取）、AI 匹配评分、背调机构 API、候选人门户/账号体系、招聘 CRM（候选人关系运营/邮件营销）、电子签、多法人/多语言/多币种。

### 9.2 PIPL 保留与删除

| 项 | 设计 |
|---|---|
| 保留期 | `hcm_recruiting_candidate_retention_months`（默认 12）；创建时算 `retention_until`，**代码不出现天数常量** |
| 到期动作 | `purge_expired_candidates(ds, today, actor='system')`：删除/匿名化 `candidates` PII（`phone/email/birth_date`）+ 解绑简历附件；保留申请统计骨架（`stage`/`applied_at`/`candidate_no` 哈希） |
| 归属与附件 | 删除由 HR 管理员发起（`candidate:purge`，T6 补播），定时任务仅做到期提醒/执行；简历附件随 `retention_until` 解绑并物理删除；`change_events` 保留（审计） |

### 9.3 待确认（代码核实不到 / 需 PM 决策）

| # | 待确认 | 影响 |
|---|---|---|
| Q-1 | `interview_mode` 是否已有等价枚举（落地前 grep `meta/schemas/enum*` 与 `v49x`） | 决定新增第 6 个枚举或复用 |
| Q-2 | `employment_type` 的 enum_type 与取值 | Offer→`hire` 字段映射 |
| Q-3 | 是否允许 Offer Letter 进 `person_documents`（当前无 person 行） | 若归档需 `hire` 后补写 |
| Q-4 | Offer Letter 打印是否本期做（模板变量白名单 + `document:` 六件套 + 打印编号） | 默认**不做**；若做需新增 `document` 块与模板 |
| Q-5 | `hire()` 首个调用方的幂等键规范（`offer.ukey` vs 外部 `request_id`） | 与既有外部集成可能冲突 |
| Q-6 | 内推人是否关联 `users.id`（当前仅 `source_detail` 文本） | 渠道统计精度 |
| Q-7 | 保留期默认 12 个月是否经 HR/法务确认 | PIPL 合规口径 |
| Q-8 | 面试待办是否复用 `tasks(type=interview)`（本期仅 `interviews`） | 面试官入口 |

### 9.4 风险

| 风险 | 等级 | 缓解 |
|---|---|---|
| R-1 `hire()` 无 person 查重 → 重复入职 | 高 | `offer.ukey` 幂等 + `offers.application_id` 唯一 + 前置 `stage != HIRED` |
| R-2 编制「软→硬」口径漂移 | 高 | 需求 warn、Offer 接受 block、入职 block，三处同一 `count_position_occupancy()` |
| R-3 绕过服务直改阶段/状态 | 中 | 5 BO 中 4 个 `read_only`；`ui_view_config` 不给编辑入口 |
| R-4 PIPL 保留策略执行不到位 | 中 | 参数化 + 到期批处理 + A-13/A-14 |

## §10 单一事实审视报告 + 修正清单

### 10.1 冲突 / 双主人 / 状态唯一写入点

| # | 类型 | 事实 | 判定 |
|---|---|---|---|
| C-1 | 双主人（需求） | `service_requests` 与 `recruiting_requisitions` 都能承载「招聘需求」 | 冲突 → `service_requests` 不用于招聘需求 |
| C-2 | 双主人（岗位状态） | 需求 OPEN 想改 `position.hiring_status`；岗位 YAML 无 transitions | 冲突 → 招聘服务对 `positions` 只读 |
| C-3 | 双主人（编制） | `count_position_occupancy()` vs 需求 `headcount_filled` | 边界清晰：占用只算 `assignments`，`headcount_filled` 只算 `hire` 回调 |
| C-4 | 状态唯一写入点 | `transitions`/`apply_state` 与服务 CAS 都可写 `status` | 冲突 → `read_only` + 仅 transition 写 |
| C-5 | 状态唯一写入点（阶段） | `stage` 非 `status`；守卫只守 `status` | 已规避 → `move_application_stage` 单点 CAS |
| C-6 | 留痕双写 | CRUD 自动 `change_events` vs handler 显式 emit | 可接受：handler 路径不自动写，显式 emit 不重复 |
| C-7 | 文档双主人 | `attachments`（候选人）vs `person_documents`（员工） | 冲突 → 候选人只用 `attachments` |
| C-8 | 编号双主人 | 服务生成编号 vs `document:` 六件套出号 | 本期不冲突（不启用 `document`）；若做打印需切换（Q-4） |
| C-9 | 审批双引擎 | `approval` 挂载 vs `service_requests` 自带审批 | 冲突 → 招聘域只用 `approval` 挂载 |
| C-10 | 计数真源 | `headcount_filled` 与 `stage=HIRED` 都可数 | 冲突 → 报表以 `job_applications` 为真源，`headcount_filled` 仅展示 |

### 10.2 修正清单

| ID | 修正 | 落地位置 |
|---|---|---|
| F-1 | 删除「用 `service_requests` 承载招聘需求」方案 | §1.3 / C-1 |
| F-2 | 招聘服务对 `positions` 只读；需求 OPEN 不改岗位 `hiring_status` | §3.2 / C-2 |
| F-3 | 4 个 BO `read_only`；`stage` 列避开 `status` 守卫，服务内 CAS 单写 | §2.4 / §2.7 |
| F-4 | `headcount_filled` 改为「`hire` 成功回调 +1」，报表口径统一取 `job_applications` | §3.2 / C-10 |
| F-5 | 简历/Offer 附件只走 `attachments` + `attachment_links`，不写 `person_documents` | §1.4 / C-7 |
| F-6 | 编号统一由服务生成（`RQ/CD/JA/OF-YYYYMM-####`），不启用 `document`；做打印再切六件套 | §2.7 / C-8 |
| F-7 | 审批只经 `ApprovalTaskService.create_task` + `decide_and_apply`，禁止服务直接改审批态 | §1.3 / C-9 |
| F-8 | 保留参数缺失时回退默认 12 个月（fail-safe，不得无期限） | §2.3 / §9.2 |

> 审视结论：5 个对象无共享状态列；额外纪律只有两条——C-4（`status` 只能由 transition 写）与 C-2（岗位状态只读）。其余均为「只读引用 + 服务单写」。