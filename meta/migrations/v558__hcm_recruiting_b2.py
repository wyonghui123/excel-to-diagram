# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 建表/枚举/权限/参数/编号播种迁移按平台既有口径直写 DDL 与播种表。
"""v558 —— HCM 招聘 ATS（B2）：7 张表 + 12 条业务索引 + 10 枚举 + 21 权限
+ 4 控制参数 + 4 编号序列。

依据:
  docs/specs/spec-hcm-recruiting-b2-2026-12-13.md §2（对象模型）/ §2.8（枚举）/
  §5.1（权限）/ §6.1（迁移与播种）/ §12.1（v1.3 十列增量）

口径:
  · 7 张表 DDL 与 meta/schemas/generated_schema.sql **逐字一致**（单一来源 =
    BO YAML + 生成器），建表顺序 = 真实外键依赖：
    recruiting_requisitions → candidates → job_applications → interviews
    → interview_participants → offers → offer_revisions；
  · 索引单一来源 = 各 BO YAML `indexes:`（生成器自动补 tenant_id 前缀、
    `idx_<table>_tenant` 与 `ux_<table>_uid`），迁移只镜像不另行定义；
    12 条业务索引见 §6.1 步 2；
  · 状态机目标状态只来自 BO YAML transitions；job_application 无 transitions
    （stage 由服务层 CAS 推进）；
  · job_applications.stage_entered_at / applied_at、interviews.scheduled_start
    等时间列语义由服务层守，迁移只落列；
  · candidates 只存 phone 明文查重键 + email_key_hash / id_card_hash，
    不落明文证件号（PIPL）；offers 不落 approval_instance_id（审批实例
    记录在 offer_revisions.approval_instance_id）；
  · headcount_filled / stage_history / approval_instance_id 均不落列。

幂等: CREATE TABLE / INDEX IF NOT EXISTS；枚举按 (enum_type_id, code) 判重；
      权限按 code 判重；参数按 (tenant_id, code) 判重；序列按 code 判重。
回滚: 子表先删（offer_revisions → offers → interview_participants → interviews
      → job_applications → candidates → recruiting_requisitions）+ 删本迁移
      枚举值与枚举类型 + 21 权限码 + 4 参数 + 4 序列（仅当无引用行）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v558__hcm_recruiting_b2'

TENANT_ID = 1

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'
PARAM_TABLE = 'control_parameter_defs'
SEQUENCE_TABLE = 'number_sequences'

TABLE_REQUISITION = 'recruiting_requisitions'
TABLE_CANDIDATE = 'candidates'
TABLE_APPLICATION = 'job_applications'
TABLE_INTERVIEW = 'interviews'
TABLE_PARTICIPANT = 'interview_participants'
TABLE_OFFER = 'offers'
TABLE_OFFER_REVISION = 'offer_revisions'

#: 建表顺序（真实外键依赖）：需求 → 候选人 → 申请 → 面试 → 参与人 → Offer → 修订
TABLE_ORDER = (
    TABLE_REQUISITION,
    TABLE_CANDIDATE,
    TABLE_APPLICATION,
    TABLE_INTERVIEW,
    TABLE_PARTICIPANT,
    TABLE_OFFER,
    TABLE_OFFER_REVISION,
)

#: DDL 与 meta/schemas/generated_schema.sql 逐字一致（YAML: recruiting_requisition.yaml）
TABLE_REQUISITION_SQL = """CREATE TABLE IF NOT EXISTS recruiting_requisitions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    requisition_no VARCHAR(40) NOT NULL,
    position_id INTEGER,
    org_unit_id INTEGER NOT NULL,
    job_title VARCHAR(100) NOT NULL,
    headcount_planned INTEGER NOT NULL DEFAULT 1,
    requisition_type VARCHAR(20) NOT NULL DEFAULT 'NEW' CHECK (requisition_type IN ('NEW', 'REPLACEMENT', 'POOL')),
    employment_type VARCHAR(20) NOT NULL DEFAULT 'full_time' CHECK (employment_type IN ('full_time', 'part_time', 'intern', 'contractor', 'dispatch')),
    budgeted_fte REAL,
    target_start_date DATETIME,
    priority VARCHAR(10) CHECK (priority IN ('HIGH', 'NORMAL', 'LOW')),
    requester_id INTEGER NOT NULL,
    reason VARCHAR(500),
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'PENDING_APPROVAL', 'OPEN', 'ON_HOLD', 'CLOSED', 'CANCELLED')),
    closed_at DATETIME,
    version INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, requisition_no),
    FOREIGN KEY (position_id) REFERENCES position(id),
    FOREIGN KEY (org_unit_id) REFERENCES orgs(id),
    FOREIGN KEY (requester_id) REFERENCES users(id)
)"""

#: DDL 与快照一致（YAML: candidate.yaml）
TABLE_CANDIDATE_SQL = """CREATE TABLE IF NOT EXISTS candidates (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_no VARCHAR(40) NOT NULL,
    name VARCHAR(100) NOT NULL,
    gender VARCHAR(10) CHECK (gender IN ('M', 'F', 'UNKNOWN')),
    birth_date DATETIME,
    phone VARCHAR(40) NOT NULL,
    email VARCHAR(120),
    highest_education VARCHAR(40),
    current_company VARCHAR(120),
    current_title VARCHAR(100),
    years_experience REAL,
    source_channel VARCHAR(20) NOT NULL CHECK (source_channel IN ('AGENCY', 'REFERRAL', 'JOB_BOARD', 'CAMPUS', 'WALK_IN', 'INTERNAL', 'OTHER')),
    source_detail VARCHAR(200),
    referrer_user_id INTEGER,
    consent_obtained_at DATETIME,
    consent_reference VARCHAR(200),
    consent_scope VARCHAR(20) NOT NULL DEFAULT 'CURRENT_ONLY' CHECK (consent_scope IN ('CURRENT_ONLY', 'FUTURE_OK')),
    recontact_allowed INTEGER NOT NULL DEFAULT 0,
    opt_out_at DATETIME,
    candidate_key_hash VARCHAR(64) NOT NULL,
    retention_until DATETIME NOT NULL,
    email_key_hash VARCHAR(64),
    id_card_hash VARCHAR(64),
    duplicate_of_candidate_id INTEGER,
    anonymized_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, candidate_no),
    FOREIGN KEY (referrer_user_id) REFERENCES users(id),
    FOREIGN KEY (duplicate_of_candidate_id) REFERENCES candidates(id)
)"""

#: DDL 与快照一致（YAML: job_application.yaml）
TABLE_APPLICATION_SQL = """CREATE TABLE IF NOT EXISTS job_applications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_no VARCHAR(40) NOT NULL,
    candidate_id INTEGER NOT NULL,
    requisition_id INTEGER NOT NULL,
    position_id INTEGER,
    org_unit_id INTEGER,
    stage VARCHAR(20) NOT NULL DEFAULT 'APPLIED' CHECK (stage IN ('APPLIED', 'SCREENING', 'INTERVIEW', 'OFFER', 'ACCEPTED', 'HIRED', 'REJECTED', 'WITHDRAWN')),
    stage_entered_at DATETIME NOT NULL,
    stage_owner_id INTEGER,
    applied_at DATETIME NOT NULL,
    closed_at DATETIME,
    reject_reason_code VARCHAR(30) CHECK (reject_reason_code IN ('SCREENING_FAILED', 'SKILL_MISMATCH', 'EXPERIENCE_MISMATCH', 'SALARY_MISMATCH', 'INTERVIEW_FAILED', 'COMPETING_OFFER', 'CANDIDATE_WITHDREW', 'OTHER')),
    reject_reason_note VARCHAR(500),
    attempt_no INTEGER NOT NULL DEFAULT 1,
    batch_code VARCHAR(40),
    version INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, application_no),
    FOREIGN KEY (candidate_id) REFERENCES candidates(id),
    FOREIGN KEY (requisition_id) REFERENCES recruiting_requisitions(id),
    FOREIGN KEY (position_id) REFERENCES position(id),
    FOREIGN KEY (org_unit_id) REFERENCES orgs(id),
    FOREIGN KEY (stage_owner_id) REFERENCES users(id)
)"""

#: DDL 与快照一致（YAML: interview.yaml）
TABLE_INTERVIEW_SQL = """CREATE TABLE IF NOT EXISTS interviews (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL,
    org_unit_id INTEGER NOT NULL,
    round_no INTEGER NOT NULL,
    mode VARCHAR(20) NOT NULL DEFAULT 'ONSITE' CHECK (mode IN ('VIDEO', 'ONSITE', 'PHONE')),
    scheduled_start DATETIME NOT NULL,
    scheduled_end DATETIME NOT NULL,
    interviewer_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'SCHEDULED' CHECK (status IN ('SCHEDULED', 'COMPLETED', 'CANCELLED', 'NO_SHOW')),
    score INTEGER,
    recommendation VARCHAR(20) CHECK (recommendation IN ('STRONG_YES', 'YES', 'NO', 'STRONG_NO')),
    feedback TEXT,
    submitted_at DATETIME,
    location VARCHAR(200),
    cancel_reason_code VARCHAR(30) CHECK (cancel_reason_code IN ('CANDIDATE_REQUEST', 'INTERVIEWER_UNAVAILABLE', 'SCHEDULE_CONFLICT', 'POSITION_CHANGED', 'OTHER')),
    reschedule_count INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (application_id) REFERENCES job_applications(id),
    FOREIGN KEY (org_unit_id) REFERENCES orgs(id),
    FOREIGN KEY (interviewer_id) REFERENCES users(id)
)"""

#: DDL 与快照一致（YAML: interview_participants.yaml）
TABLE_PARTICIPANT_SQL = """CREATE TABLE IF NOT EXISTS interview_participants (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    interview_id INTEGER NOT NULL,
    interviewer_id INTEGER NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'PANEL' CHECK (role IN ('PANEL', 'OBSERVER')),
    score INTEGER,
    recommendation VARCHAR(20) CHECK (recommendation IN ('STRONG_YES', 'YES', 'NO', 'STRONG_NO')),
    feedback TEXT,
    submitted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (interview_id) REFERENCES interviews(id),
    FOREIGN KEY (interviewer_id) REFERENCES users(id)
)"""

#: DDL 与快照一致（YAML: offer.yaml）
TABLE_OFFER_SQL = """CREATE TABLE IF NOT EXISTS offers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_no VARCHAR(40) NOT NULL,
    application_id INTEGER NOT NULL,
    candidate_id INTEGER NOT NULL,
    position_id INTEGER NOT NULL,
    org_unit_id INTEGER NOT NULL,
    legal_entity_id INTEGER,
    employment_type VARCHAR(20) NOT NULL DEFAULT 'full_time' CHECK (employment_type IN ('full_time', 'part_time', 'intern', 'contractor', 'dispatch')),
    probation_months INTEGER NOT NULL DEFAULT 3,
    proposed_start_date DATETIME NOT NULL,
    base_salary REAL NOT NULL,
    currency_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'PENDING_APPROVAL', 'ISSUED', 'ACCEPTED', 'DECLINED', 'EXPIRED', 'WITHDRAWN')),
    current_revision_no INTEGER NOT NULL DEFAULT 1,
    expires_on DATETIME NOT NULL,
    template_code VARCHAR(40),
    issued_at DATETIME,
    responded_at DATETIME,
    responded_via VARCHAR(20) DEFAULT 'OFFLINE' CHECK (responded_via IN ('EMAIL', 'PHONE', 'OFFLINE')),
    decline_reason_code VARCHAR(30) CHECK (decline_reason_code IN ('SALARY_MISMATCH', 'LOCATION_MISMATCH', 'COMPETING_OFFER', 'START_DATE_CONFLICT', 'CANDIDATE_WITHDREW', 'OTHER')),
    decline_reason_note VARCHAR(500),
    withdraw_reason_code VARCHAR(30) CHECK (withdraw_reason_code IN ('HEADCOUNT_REVOKED', 'BUDGET_CUT', 'POSITION_CLOSED', 'PROCESS_ERROR', 'OTHER')),
    hire_employee_id INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, offer_no),
    FOREIGN KEY (application_id) REFERENCES job_applications(id),
    FOREIGN KEY (candidate_id) REFERENCES candidates(id),
    FOREIGN KEY (position_id) REFERENCES position(id),
    FOREIGN KEY (org_unit_id) REFERENCES orgs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (hire_employee_id) REFERENCES employees(id)
)"""

#: DDL 与快照一致（YAML: offer_revisions.yaml）
TABLE_OFFER_REVISION_SQL = """CREATE TABLE IF NOT EXISTS offer_revisions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id INTEGER NOT NULL,
    revision_no INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    change_reason VARCHAR(500) NOT NULL,
    approval_instance_id VARCHAR(64),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (offer_id) REFERENCES offers(id)
)"""

INDEX_SQLS = {
    TABLE_REQUISITION: (
        'CREATE INDEX IF NOT EXISTS idx_recruiting_requisitions_position_id '
        'ON recruiting_requisitions(position_id)',
        'CREATE INDEX IF NOT EXISTS idx_recruiting_requisition_status '
        'ON recruiting_requisitions(status)',
        'CREATE INDEX IF NOT EXISTS idx_recruiting_requisitions_created_at '
        'ON recruiting_requisitions(created_at)',
        'CREATE INDEX IF NOT EXISTS idx_recruiting_requisitions_tenant '
        'ON recruiting_requisitions(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_recruiting_requisitions_uid '
        'ON recruiting_requisitions(uid)',
    ),
    TABLE_CANDIDATE: (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_candidate_phone '
        'ON candidates(tenant_id, phone)',
        'CREATE INDEX IF NOT EXISTS idx_candidates_created_at ON candidates(created_at)',
        'CREATE INDEX IF NOT EXISTS idx_candidates_tenant ON candidates(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_candidates_uid ON candidates(uid)',
    ),
    TABLE_APPLICATION: (
        'CREATE INDEX IF NOT EXISTS idx_job_applications_candidate_id '
        'ON job_applications(candidate_id)',
        'CREATE INDEX IF NOT EXISTS idx_job_applications_position_id '
        'ON job_applications(position_id)',
        'CREATE INDEX IF NOT EXISTS idx_job_application_active '
        'ON job_applications(candidate_id, requisition_id, stage)',
        'CREATE INDEX IF NOT EXISTS idx_job_application_stage '
        'ON job_applications(stage)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_job_application_attempt '
        'ON job_applications(tenant_id, candidate_id, requisition_id, attempt_no)',
        'CREATE INDEX IF NOT EXISTS idx_job_application_batch '
        'ON job_applications(batch_code)',
        'CREATE INDEX IF NOT EXISTS idx_job_applications_applied_at '
        'ON job_applications(applied_at)',
        'CREATE INDEX IF NOT EXISTS idx_job_applications_tenant '
        'ON job_applications(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_job_applications_uid '
        'ON job_applications(uid)',
    ),
    TABLE_INTERVIEW: (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_interview_application_round '
        'ON interviews(tenant_id, application_id, round_no)',
        'CREATE INDEX IF NOT EXISTS idx_interview_scheduled_start '
        'ON interviews(scheduled_start)',
        'CREATE INDEX IF NOT EXISTS idx_interviews_tenant ON interviews(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_interviews_uid ON interviews(uid)',
    ),
    TABLE_PARTICIPANT: (
        'CREATE INDEX IF NOT EXISTS idx_interview_participants_interview_id '
        'ON interview_participants(interview_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_interview_participant '
        'ON interview_participants(tenant_id, interview_id, interviewer_id)',
        'CREATE INDEX IF NOT EXISTS idx_interview_participants_id '
        'ON interview_participants(id)',
        'CREATE INDEX IF NOT EXISTS idx_interview_participants_tenant '
        'ON interview_participants(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_interview_participants_uid '
        'ON interview_participants(uid)',
    ),
    TABLE_OFFER: (
        'CREATE INDEX IF NOT EXISTS idx_offers_candidate_id ON offers(candidate_id)',
        'CREATE INDEX IF NOT EXISTS idx_offers_position_id ON offers(position_id)',
        'CREATE INDEX IF NOT EXISTS idx_offers_currency_id ON offers(currency_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_application '
        'ON offers(tenant_id, application_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_hire_employee '
        'ON offers(tenant_id, hire_employee_id)',
        'CREATE INDEX IF NOT EXISTS idx_offers_created_at ON offers(created_at)',
        'CREATE INDEX IF NOT EXISTS idx_offers_tenant ON offers(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_offers_uid ON offers(uid)',
    ),
    TABLE_OFFER_REVISION: (
        'CREATE INDEX IF NOT EXISTS idx_offer_revisions_offer_id '
        'ON offer_revisions(offer_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_revision '
        'ON offer_revisions(tenant_id, offer_id, revision_no)',
        'CREATE INDEX IF NOT EXISTS idx_offer_revisions_tenant '
        'ON offer_revisions(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_revisions_uid '
        'ON offer_revisions(uid)',
    ),
}

#: 12 条业务索引（生成器自动补的 idx_<table>_tenant / ux_<table>_uid 不计入）
BUSINESS_INDEXES = (
    'ux_candidate_phone',
    'idx_recruiting_requisition_status',
    'idx_job_application_active',
    'idx_job_application_stage',
    'ux_job_application_attempt',
    'idx_job_application_batch',
    'ux_interview_application_round',
    'idx_interview_scheduled_start',
    'ux_interview_participant',
    'ux_offer_application',
    'ux_offer_hire_employee',
    'ux_offer_revision',
)

#: 校验列（含 v1.3 十列增量与状态机关键列；无 headcount_filled / active_flag）
REQUIRED_COLUMNS = {
    TABLE_REQUISITION: (
        'requisition_no', 'position_id', 'org_unit_id', 'job_title',
        'headcount_planned', 'requisition_type', 'employment_type',
        'budgeted_fte', 'target_start_date', 'priority', 'requester_id',
        'reason', 'status', 'closed_at', 'version',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_CANDIDATE: (
        'candidate_no', 'name', 'gender', 'birth_date', 'phone', 'email',
        'highest_education', 'current_company', 'current_title',
        'years_experience', 'source_channel', 'source_detail',
        'referrer_user_id', 'consent_obtained_at', 'consent_reference',
        'consent_scope', 'recontact_allowed', 'opt_out_at',
        'candidate_key_hash', 'retention_until',
        'email_key_hash', 'id_card_hash', 'duplicate_of_candidate_id',
        'anonymized_at',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_APPLICATION: (
        'application_no', 'candidate_id', 'requisition_id', 'position_id',
        'org_unit_id', 'stage', 'stage_entered_at', 'stage_owner_id',
        'applied_at', 'closed_at', 'reject_reason_code', 'reject_reason_note',
        'attempt_no', 'batch_code', 'version',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_INTERVIEW: (
        'application_id', 'org_unit_id', 'round_no', 'mode',
        'scheduled_start', 'scheduled_end', 'interviewer_id', 'status',
        'score', 'recommendation', 'feedback', 'submitted_at',
        'location', 'cancel_reason_code', 'reschedule_count',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_PARTICIPANT: (
        'interview_id', 'interviewer_id', 'role', 'score', 'recommendation',
        'feedback', 'submitted_at',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_OFFER: (
        'offer_no', 'application_id', 'candidate_id', 'position_id',
        'org_unit_id', 'legal_entity_id', 'employment_type',
        'probation_months', 'proposed_start_date', 'base_salary',
        'currency_id', 'status', 'current_revision_no', 'expires_on',
        'template_code', 'issued_at', 'responded_at', 'responded_via',
        'decline_reason_code', 'decline_reason_note', 'withdraw_reason_code',
        'hire_employee_id', 'version',
        'created_at', 'updated_at', 'tenant_id', 'uid',
    ),
    TABLE_OFFER_REVISION: (
        'offer_id', 'revision_no', 'snapshot_json', 'change_reason',
        'approval_instance_id', 'created_at', 'tenant_id', 'uid',
    ),
}

REQUIRED_INDEXES = {
    TABLE_REQUISITION: ('idx_recruiting_requisition_status',),
    TABLE_CANDIDATE: ('ux_candidate_phone',),
    TABLE_APPLICATION: (
        'idx_job_application_active',
        'idx_job_application_stage',
        'ux_job_application_attempt',
        'idx_job_application_batch',
    ),
    TABLE_INTERVIEW: (
        'ux_interview_application_round',
        'idx_interview_scheduled_start',
    ),
    TABLE_PARTICIPANT: ('ux_interview_participant',),
    TABLE_OFFER: ('ux_offer_application', 'ux_offer_hire_employee'),
    TABLE_OFFER_REVISION: ('ux_offer_revision',),
}

#: 新增枚举类型: (enum_type_id, 中文名, ((code, 中文名, name_en), ...))
#: §2.8 共 10 个；consent_scope / responded_via / role / recommendation /
#: priority / gender 用 VARCHAR + CHECK，不进枚举表（避免枚举膨胀）。
NEW_ENUMS = (
    ('recruiting_requisition_status', '招聘需求状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('PENDING_APPROVAL', '待审批', 'PENDING_APPROVAL'),
        ('OPEN', '招聘中', 'OPEN'),
        ('ON_HOLD', '暂停', 'ON_HOLD'),
        ('CLOSED', '已关闭', 'CLOSED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('recruiting_requisition_type', '招聘需求类型', (
        ('NEW', '新增编制', 'NEW'),
        ('REPLACEMENT', '替补编制', 'REPLACEMENT'),
        ('POOL', '人才池储备', 'POOL'),
    )),
    ('job_application_stage', '求职申请阶段', (
        ('APPLIED', '已投递', 'APPLIED'),
        ('SCREENING', '筛选中', 'SCREENING'),
        ('INTERVIEW', '面试中', 'INTERVIEW'),
        ('OFFER', 'Offer 中', 'OFFER'),
        ('ACCEPTED', '已接受', 'ACCEPTED'),
        ('HIRED', '已入职', 'HIRED'),
        ('REJECTED', '已淘汰', 'REJECTED'),
        ('WITHDRAWN', '已撤回', 'WITHDRAWN'),
    )),
    ('application_reject_reason', '申请淘汰原因', (
        ('SCREENING_FAILED', '筛选未通过', 'SCREENING_FAILED'),
        ('SKILL_MISMATCH', '技能不匹配', 'SKILL_MISMATCH'),
        ('EXPERIENCE_MISMATCH', '经验不匹配', 'EXPERIENCE_MISMATCH'),
        ('SALARY_MISMATCH', '薪资不匹配', 'SALARY_MISMATCH'),
        ('INTERVIEW_FAILED', '面试未通过', 'INTERVIEW_FAILED'),
        ('COMPETING_OFFER', '接受其他 Offer', 'COMPETING_OFFER'),
        ('CANDIDATE_WITHDREW', '候选人放弃', 'CANDIDATE_WITHDREW'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('interview_status', '面试状态', (
        ('SCHEDULED', '已安排', 'SCHEDULED'),
        ('COMPLETED', '已完成', 'COMPLETED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
        ('NO_SHOW', '未出席', 'NO_SHOW'),
    )),
    ('offer_status', 'Offer 状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('PENDING_APPROVAL', '待审批', 'PENDING_APPROVAL'),
        ('ISSUED', '已签发', 'ISSUED'),
        ('ACCEPTED', '已接受', 'ACCEPTED'),
        ('DECLINED', '已拒绝', 'DECLINED'),
        ('EXPIRED', '已过期', 'EXPIRED'),
        ('WITHDRAWN', '已撤回', 'WITHDRAWN'),
    )),
    ('offer_decline_reason', 'Offer 拒绝原因', (
        ('SALARY_MISMATCH', '薪资不匹配', 'SALARY_MISMATCH'),
        ('LOCATION_MISMATCH', '工作地点不匹配', 'LOCATION_MISMATCH'),
        ('COMPETING_OFFER', '接受其他 Offer', 'COMPETING_OFFER'),
        ('START_DATE_CONFLICT', '入职日期冲突', 'START_DATE_CONFLICT'),
        ('CANDIDATE_WITHDREW', '候选人放弃', 'CANDIDATE_WITHDREW'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('offer_withdraw_reason', 'Offer 撤回原因', (
        ('HEADCOUNT_REVOKED', '编制取消', 'HEADCOUNT_REVOKED'),
        ('BUDGET_CUT', '预算削减', 'BUDGET_CUT'),
        ('POSITION_CLOSED', '岗位关闭', 'POSITION_CLOSED'),
        ('PROCESS_ERROR', '流程错误', 'PROCESS_ERROR'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('candidate_source_channel', '候选人来源渠道', (
        ('AGENCY', '猎头', 'AGENCY'),
        ('REFERRAL', '内推', 'REFERRAL'),
        ('JOB_BOARD', '招聘网站', 'JOB_BOARD'),
        ('CAMPUS', '校园招聘', 'CAMPUS'),
        ('WALK_IN', '现场投递', 'WALK_IN'),
        ('INTERNAL', '内部推荐', 'INTERNAL'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('interview_mode', '面试方式', (
        ('VIDEO', '视频面试', 'VIDEO'),
        ('ONSITE', '现场面试', 'ONSITE'),
        ('PHONE', '电话面试', 'PHONE'),
    )),
)

#: 动作权限码 21 条（§5.1；CRUD 四码由 category_config 派生，resource_type = BO 名）
#: (code, 中文名, resource_type)
PERMISSION_SEED = (
    ('recruiting_requisition:submit', '提交招聘需求', 'recruiting_requisition'),
    ('recruiting_requisition:hold', '暂停招聘需求', 'recruiting_requisition'),
    ('recruiting_requisition:resume', '恢复招聘需求', 'recruiting_requisition'),
    ('recruiting_requisition:close', '关闭招聘需求', 'recruiting_requisition'),
    ('recruiting_requisition:cancel', '取消招聘需求', 'recruiting_requisition'),
    ('recruiting_requisition:approve', '审批招聘需求', 'recruiting_requisition'),
    ('recruiting_requisition:reject', '驳回招聘需求', 'recruiting_requisition'),
    ('candidate:purge', '清理过期候选人', 'candidate'),
    ('job_application:move_stage', '推进申请阶段', 'job_application'),
    ('job_application:reject', '淘汰求职申请', 'job_application'),
    ('interview:schedule', '安排面试', 'interview'),
    ('interview:submit_feedback', '提交面试反馈', 'interview'),
    ('interview:close', '关闭面试', 'interview'),
    ('offer:issue', '签发 Offer', 'offer'),
    ('offer:submit', '提交 Offer 审批', 'offer'),
    ('offer:revise', '修订 Offer', 'offer'),
    ('offer:accept', '登记 Offer 接受', 'offer'),
    ('offer:decline', '登记 Offer 拒绝', 'offer'),
    ('offer:withdraw', '撤回 Offer', 'offer'),
    ('offer:approve', '审批 Offer', 'offer'),
    ('offer:reject', '驳回 Offer', 'offer'),
)

#: 控制参数: (code, 中文名, domain, value_type, default_value, description)
PARAMS = (
    ('hcm_recruiting_candidate_retention_months', '候选人保留月数', 'hcm', 'int', '12',
     '候选人默认保留期（月）；PIPL 口径，缺失时回退 12，不得无期限'),
    ('hcm_recruiting_offer_expire_days', 'Offer 有效天数', 'hcm', 'int', '14',
     'Offer 默认有效期（天）；expires_on 缺省口径'),
    ('hcm_recruiting_replacement_occupies_headcount', '替补需求占用编制', 'hcm', 'bool',
     'false', '替补（REPLACEMENT）需求是否占用岗位编制；false = 不占'),
    ('hcm_recruiting_stage_sla_days', '阶段停留 SLA 天数', 'hcm', 'int', '7',
     '申请各阶段统一停留阈值（天），用于 aging 报表；per-stage 差异化留 B2.5'),
)

#: 编号序列: (code, name, pattern, date_field, start_value, on_exhaust, description)
SEQUENCES = (
    ('RQ', '招聘需求编号', 'RQ-{DATE:yyyymm}-{SEQ:4}', 'created_at', 1,
     'error', '招聘需求取号：RQ-年月-4 位流水，按月复位'),
    ('CD', '候选人编号', 'CD-{DATE:yyyymm}-{SEQ:4}', 'created_at', 1,
     'error', '候选人取号：CD-年月-4 位流水，按月复位'),
    ('JA', '求职申请编号', 'JA-{DATE:yyyymm}-{SEQ:4}', 'applied_at', 1,
     'error', '求职申请取号：JA-年月-4 位流水，按月复位（投递日期）'),
    ('OF', 'Offer 编号', 'OF-{DATE:yyyymm}-{SEQ:4}', 'issued_at', 1,
     'error', 'Offer 取号：OF-年月-4 位流水，按月复位（签发日期）'),
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _column_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]


def _index_names(conn, table):
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("{0}")'.format(table)).fetchall()]


def _do_enums(conn):
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (enum_type_id,)).fetchone():
            print('  - [SKIP] enum_type %s' % enum_type_id)
        else:
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "datetime('now'))" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)

        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "datetime('now'))" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] %s 不存在' % PERMISSION_TABLE)
        return
    columns = set(_column_names(conn, PERMISSION_TABLE))
    insert_cols = [c for c in ('code', 'name', 'resource_type', 'action')
                   if c in columns]
    for code, name, resource_type in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s' % code)
            continue
        values = []
        for column in insert_cols:
            if column == 'code':
                values.append(code)
            elif column == 'name':
                values.append(name)
            elif column == 'resource_type':
                values.append(resource_type)
            else:
                values.append(code.split(':', 1)[1])
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (
                PERMISSION_TABLE, ', '.join(insert_cols),
                ', '.join('?' * len(insert_cols))), values)
        print('  + INSERT 权限 %s' % code)


def _do_params(conn):
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] %s 不存在' % PARAM_TABLE)
        return
    for code, name, domain, value_type, default_value, description in PARAMS:
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
            (TENANT_ID, code)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, domain=?, value_type=?, default_value=?, '
                "status='active', description=? WHERE id=?" % PARAM_TABLE,
                (name, domain, value_type, default_value, description, row[0]))
            print('  - [SKIP] 参数 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, default_value, status, '
            'description, tenant_id, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))" % PARAM_TABLE,
            (code, name, domain, value_type, default_value, description, TENANT_ID))
        print('  + INSERT 参数 %s' % code)


def _sequence_id(conn, code):
    row = conn.execute('SELECT id FROM %s WHERE code=?' % SEQUENCE_TABLE,
                       (code,)).fetchone()
    return row[0] if row else None


def _do_sequences(conn):
    if not _has_table(conn, SEQUENCE_TABLE):
        print('  - [SKIP] %s 不存在' % SEQUENCE_TABLE)
        return
    for code, name, pattern, date_field, start_value, on_exhaust, desc in SEQUENCES:
        if _sequence_id(conn, code):
            conn.execute(
                'UPDATE %s SET name = ?, pattern = ?, date_field = ?, '
                'start_value = ?, on_exhaust = ?, status = ?, description = ? '
                'WHERE code = ?' % SEQUENCE_TABLE,
                (name, pattern, date_field, start_value, on_exhaust,
                 'active', desc, code))
            print('  - [SKIP] 序列 %s 已存在（已对齐定义）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, pattern, scope_fields, date_field, '
            ' start_value, on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))"
            % SEQUENCE_TABLE,
            (code, name, pattern, date_field, start_value, on_exhaust, desc))
        print('  + INSERT 序列 %s' % code)


def _create_tables(conn):
    """建表 + 索引；顺序固定 = TABLE_ORDER（真实外键依赖）。"""
    ddl_by_table = {
        TABLE_REQUISITION: TABLE_REQUISITION_SQL,
        TABLE_CANDIDATE: TABLE_CANDIDATE_SQL,
        TABLE_APPLICATION: TABLE_APPLICATION_SQL,
        TABLE_INTERVIEW: TABLE_INTERVIEW_SQL,
        TABLE_PARTICIPANT: TABLE_PARTICIPANT_SQL,
        TABLE_OFFER: TABLE_OFFER_SQL,
        TABLE_OFFER_REVISION: TABLE_OFFER_REVISION_SQL,
    }
    for table in TABLE_ORDER:
        conn.execute(ddl_by_table[table])
        for sql in INDEX_SQLS[table]:
            conn.execute(sql)
        print('  + CREATE TABLE %s（含 %d 条索引）'
              % (table, len(INDEX_SQLS[table])))


def migrate_conn(conn):
    """在已打开连接上建表 + 播种（内存库 / 测试用；事务由调用方控制）。"""
    _create_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_params(conn)
    _do_sequences(conn)
    return True


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v558] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v558] 开始: 招聘 ATS 7 表 + 10 枚举 + 21 权限 + 4 参数 + 4 序列')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v558] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v558 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not any(_has_table(conn, t) for t in TABLE_ORDER):
            print('[v558 verify] [SKIP] 7 张表均不存在（新库走快照建表）')
            return True

        problems = []
        for table in TABLE_ORDER:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            columns = set(_column_names(conn, table))
            missing = [c for c in REQUIRED_COLUMNS[table] if c not in columns]
            if missing:
                problems.append('%s 缺列: %s' % (table, ', '.join(missing)))
            indexes = set(_index_names(conn, table))
            miss_idx = [i for i in REQUIRED_INDEXES[table] if i not in indexes]
            if miss_idx:
                problems.append('%s 缺索引: %s' % (table, ', '.join(miss_idx)))

        if _has_table(conn, ENUM_VALUE_TABLE) and _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                    (enum_type_id,)).fetchone():
                    problems.append('缺枚举类型: %s' % enum_type_id)
                    continue
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,)).fetchall()}
                miss = [v[0] for v in values if v[0] not in codes]
                if miss:
                    problems.append('枚举 %s 缺值: %s' % (enum_type_id, ', '.join(miss)))

        if _has_table(conn, PERMISSION_TABLE):
            for code, _name, _resource_type in PERMISSION_SEED:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                                    (code,)).fetchone():
                    problems.append('缺权限: %s' % code)

        if _has_table(conn, PARAM_TABLE):
            for code, *_rest in PARAMS:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                        (TENANT_ID, code)).fetchone():
                    problems.append('缺参数: %s' % code)

        if _has_table(conn, SEQUENCE_TABLE):
            for code, *_rest in SEQUENCES:
                if not _sequence_id(conn, code):
                    problems.append('缺编号序列: %s' % code)

        if problems:
            print('[v558 verify] FAIL:\n  - ' + '\n  - '.join(problems))
            return False
        print('[v558 verify] OK')
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v558 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        # 子表先删：offer_revisions → offers → interview_participants → interviews
        # → job_applications → candidates → recruiting_requisitions
        for table in reversed(TABLE_ORDER):
            if _has_table(conn, table):
                conn.execute('DROP TABLE "%s"' % table)
                print('  - DROP TABLE %s' % table)
            else:
                print('  - [SKIP] %s 不存在' % table)

        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                for code, _label, _en in values:
                    conn.execute(
                        'DELETE FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE, (enum_type_id, code))
                print('  - DELETE enum_values %s' % enum_type_id)
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
                print('  - DELETE enum_type %s' % enum_type_id)

        if _has_table(conn, PERMISSION_TABLE):
            codes = [code for code, _name, _resource_type in PERMISSION_SEED]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM %s WHERE code IN (%s)'
                         % (PERMISSION_TABLE, placeholders), codes)
            print('  - DELETE 权限 %d 条' % len(codes))

        if _has_table(conn, PARAM_TABLE):
            codes = [code for code, *_rest in PARAMS]
            placeholders = ', '.join('?' for _ in codes)
            conn.execute('DELETE FROM %s WHERE tenant_id=? AND code IN (%s)'
                         % (PARAM_TABLE, placeholders), [TENANT_ID] + codes)
            print('  - DELETE 参数 %d 条' % len(codes))

        if _has_table(conn, SEQUENCE_TABLE):
            for code, *_rest in SEQUENCES:
                seq_id = _sequence_id(conn, code)
                if not seq_id:
                    continue
                conn.execute('DELETE FROM %s WHERE id=?' % SEQUENCE_TABLE, (seq_id,))
                print('  - DELETE 序列 %s' % code)

        conn.commit()
        print('[v558 rollback] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()