-- 自动生成的 Schema
-- 生成时间: 2026-12-30 23:10:20.420156

-- 应计规则: 假期应计规则（频率、授予量、基数、工龄分档、折算、年度上限）
CREATE TABLE IF NOT EXISTS absence_accrual_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(128) NOT NULL,
    frequency VARCHAR(16) NOT NULL CHECK (frequency IN ('MONTHLY', 'SEMI_MONTHLY', 'BIWEEKLY', 'PAYROLL_PERIOD', 'YEARLY')),
    amount REAL NOT NULL DEFAULT 0,
    basis VARCHAR(16) NOT NULL CHECK (basis IN ('FIXED', 'TENURE_BAND', 'SERVICE_DAYS', 'ATTENDANCE')),
    tenure_source VARCHAR(16) NOT NULL DEFAULT 'SENIORITY' CHECK (tenure_source IN ('SENIORITY', 'WORK_YEARS')),
    tenure_bands TEXT,
    proration VARCHAR(16) NOT NULL DEFAULT 'NONE' CHECK (proration IN ('NONE', 'BY_SERVICE_DAYS', 'BY_CALENDAR_DAYS')),
    rounding VARCHAR(16) NOT NULL DEFAULT 'NONE' CHECK (rounding IN ('NONE', 'HALF_DAY', 'FULL_DAY')),
    max_per_year REAL,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 请假证明: 请假证明材料要求与提交状态
CREATE TABLE IF NOT EXISTS absence_certifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    is_required INTEGER NOT NULL DEFAULT 1,
    due_date DATETIME,
    document_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'SUBMITTED', 'OVERDUE', 'WAIVED')),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (request_id) REFERENCES absence_requests(id),
    FOREIGN KEY (document_id) REFERENCES person_documents(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 假期资格条件: 假期计划适用人群条件（组织范围、司龄天数、周工时、性别限制、有效期）
CREATE TABLE IF NOT EXISTS absence_eligibility_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    org_id INTEGER,
    min_service_days INTEGER,
    max_service_days INTEGER,
    min_weekly_hours REAL,
    max_weekly_hours REAL,
    gender_limit VARCHAR(16) NOT NULL DEFAULT 'ANY' CHECK (gender_limit IN ('ANY', 'MALE', 'FEMALE')),
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 假期台账: 假期事实台账（只追加；余额由累计流水派生）
CREATE TABLE IF NOT EXISTS absence_ledgers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    plan_id INTEGER NOT NULL,
    event_type VARCHAR(16) NOT NULL CHECK (event_type IN ('GRANT', 'USE', 'ADJUST', 'EXPIRE', 'ENCASH', 'REVERSE')),
    quantity REAL NOT NULL,
    unit VARCHAR(16) NOT NULL CHECK (unit IN ('DAY', 'HOUR')),
    effective_date DATETIME NOT NULL,
    expire_date DATETIME,
    source_type VARCHAR(16) NOT NULL CHECK (source_type IN ('ACCRUAL_JOB', 'REQUEST', 'OVERTIME', 'MANUAL', 'MIGRATION')),
    source_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL DEFAULT 0,
    remark VARCHAR(200),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (plan_id) REFERENCES absence_plans(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 假期计划: 假期账户配置（应计规则、余额上限、结转、负余额、资格范围、有效期）
CREATE TABLE IF NOT EXISTS absence_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    absence_type_id INTEGER NOT NULL,
    plan_kind VARCHAR(32) NOT NULL DEFAULT 'STANDARD' CHECK (plan_kind IN ('STANDARD', 'QUALIFICATION', 'DONATION', 'COMPENSATORY')),
    accrual_term VARCHAR(32) NOT NULL DEFAULT 'CALENDAR_YEAR' CHECK (accrual_term IN ('CALENDAR_YEAR', 'ANNIVERSARY', 'PLAN_YEAR', 'FIXED')),
    plan_year_start_month INTEGER,
    accrual_rule_id INTEGER,
    ceiling REAL,
    carryover_limit REAL,
    carryover_expire_month INTEGER,
    negative_limit REAL NOT NULL DEFAULT 0,
    eligibility_profile_id INTEGER,
    eligibility_scope TEXT,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (absence_type_id) REFERENCES absence_types(id),
    FOREIGN KEY (accrual_rule_id) REFERENCES absence_accrual_rules(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 请假原因: 请假原因字典（按假期类型归类的二级原因，供请假申请选择）
CREATE TABLE IF NOT EXISTS absence_reasons (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    absence_type_id INTEGER,
    sort_order INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (absence_type_id) REFERENCES absence_types(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 请假申请: 请假申请单（明细按日拆分，总量为明细汇总）
CREATE TABLE IF NOT EXISTS absence_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    absence_type_id INTEGER NOT NULL,
    plan_id INTEGER,
    start_at DATETIME NOT NULL,
    end_at DATETIME NOT NULL,
    total_quantity REAL NOT NULL,
    unit VARCHAR(16) NOT NULL CHECK (unit IN ('DAY', 'HOUR')),
    reason_id INTEGER,
    reason VARCHAR(500),
    approver_id INTEGER,
    approved_at DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (absence_type_id) REFERENCES absence_types(id),
    FOREIGN KEY (plan_id) REFERENCES absence_plans(id),
    FOREIGN KEY (reason_id) REFERENCES absence_reasons(id),
    FOREIGN KEY (approver_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 请假按日明细: 请假申请的按日明细（逐日数量与日期类型）
CREATE TABLE IF NOT EXISTS absence_request_days (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    quantity REAL NOT NULL,
    day_type VARCHAR(16) NOT NULL CHECK (day_type IN ('WORKDAY', 'REST', 'HOLIDAY', 'MAKEUP_WORKDAY')),
    is_holiday INTEGER NOT NULL DEFAULT 0,
    schedule_id INTEGER,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (request_id) REFERENCES absence_requests(id),
    FOREIGN KEY (schedule_id) REFERENCES attendance_schedules(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 假期类型: 假期类型字典（单位、带薪、证明、单次上限、薪资影响、性别限制）
CREATE TABLE IF NOT EXISTS absence_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY' CHECK (unit IN ('DAY', 'HOUR')),
    is_paid INTEGER NOT NULL DEFAULT 1,
    is_certification_required INTEGER NOT NULL DEFAULT 0,
    certification_due_days INTEGER NOT NULL DEFAULT 0,
    max_days_per_request REAL,
    min_unit REAL NOT NULL DEFAULT 0.5,
    payroll_effect VARCHAR(16) NOT NULL DEFAULT 'NONE' CHECK (payroll_effect IN ('NONE', 'PAY', 'DEDUCT')),
    gender_limit VARCHAR(16) NOT NULL DEFAULT 'ANY' CHECK (gender_limit IN ('ANY', 'MALE', 'FEMALE')),
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 活动: 客户/供应商活动（拜访、电话、邮件、会议等）
CREATE TABLE IF NOT EXISTS activities (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_no VARCHAR(32) NOT NULL,
    activity_type VARCHAR(20) NOT NULL,
    subject VARCHAR(200) NOT NULL,
    content TEXT,
    scheduled_at DATETIME,
    occurred_at DATETIME,
    duration_min INTEGER,
    direction VARCHAR(20),
    result VARCHAR(200),
    next_step TEXT,
    lead_id INTEGER,
    opportunity_id INTEGER,
    contact_id INTEGER,
    account_id INTEGER,
    case_id INTEGER,
    owner_user_id INTEGER,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'planned',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, activity_no),
    FOREIGN KEY (lead_id) REFERENCES crm_leads(id),
    FOREIGN KEY (opportunity_id) REFERENCES crm_opportunities(id),
    FOREIGN KEY (contact_id) REFERENCES contacts(id),
    FOREIGN KEY (account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (case_id) REFERENCES cases(id),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 地址: 结构化地址库（支持对象）：国家 / 省 / 市 / 区 / 街道 / 门牌 / 邮编分列 + 格式化全文；只被引用，不承载用途 / 角色
CREATE TABLE IF NOT EXISTS addresses (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL,
    country_id INTEGER NOT NULL,
    province_id INTEGER,
    city_id INTEGER,
    district_id INTEGER,
    street VARCHAR(200),
    street_number VARCHAR(50),
    postal_code VARCHAR(20),
    formatted_address TEXT NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (country_id) REFERENCES regions(id),
    FOREIGN KEY (province_id) REFERENCES regions(id),
    FOREIGN KEY (city_id) REFERENCES regions(id),
    FOREIGN KEY (district_id) REFERENCES regions(id)
)

-- 追溯调整: 追溯调整——对既有定价结果的补差 / 追溯改价 / 手工覆盖
CREATE TABLE IF NOT EXISTS adjustments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_result_id INTEGER,
    adjustment_type VARCHAR(200) NOT NULL DEFAULT 'subsequent_debit' CHECK (adjustment_type IN ('subsequent_debit', 'subsequent_credit', 'retro_price_change', 'rebate_settlement', 'delta_accrual', 'provisional_settlement', 'override')),
    delta_amount REAL NOT NULL DEFAULT 0,
    effective_period VARCHAR(50),
    posted_flag INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (original_result_id) REFERENCES calc_results(id)
)

-- 告警事件: 平台统一告警事实（告警类型/严重级别/处理状态与确认/解决闭环；幂等键去重）
CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_key VARCHAR(200) NOT NULL,
    alert_type VARCHAR(60) NOT NULL CHECK (alert_type IN ('atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick', 'promise_recalc', 'pickup_slot_release', 'channel_map_missing', 'channel_status_unmapped', 'channel_address_decrypt_failed', 'channel_order_exception', 'channel_stock_sync_failed', 'channel_waybill_failed', 'channel_ship_overdue', 'channel_collection_overdue', 'channel_false_shipment_risk', 'channel_invoice_upload', 'channel_privacy_number_expiry', 'channel_presale_due', 'channel_after_sale_deadline', 'channel_arbitration', 'channel_settlement_diff', 'channel_auth_expiry', 'after_sale_deadline', 'after_sale_arbitration')),
    severity VARCHAR(16) NOT NULL DEFAULT 'minor' CHECK (severity IN ('critical', 'major', 'minor', 'info')),
    status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved', 'ignored', 'expired')),
    biz_type VARCHAR(60),
    biz_id VARCHAR(64),
    source VARCHAR(40) NOT NULL DEFAULT 'service',
    title VARCHAR(200) NOT NULL,
    summary TEXT,
    payload TEXT,
    occurrences INTEGER NOT NULL DEFAULT 1,
    reopen_count INTEGER NOT NULL DEFAULT 0,
    first_seen_at DATETIME,
    last_seen_at DATETIME,
    acknowledged_by VARCHAR(100),
    acknowledged_at DATETIME,
    resolved_by VARCHAR(100),
    resolved_at DATETIME,
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, alert_key)
)

-- 告警类型配置: 告警类型声明式配置（默认严重级/需人工处理/受理角色/通知优先级/启停）
CREATE TABLE IF NOT EXISTS alert_type_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_type VARCHAR(60) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'minor',
    is_action_required INTEGER NOT NULL DEFAULT 1,
    assignee_role VARCHAR(40),
    task_priority VARCHAR(8) NOT NULL DEFAULT 'P2',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, alert_type)
)

-- 分摊结果: 分摊结果留痕——头记待摊总额、行记各行摊得额，含来源单据与分摊规则
CREATE TABLE IF NOT EXISTS allocation_results (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    document_type VARCHAR(50) NOT NULL,
    document_id INTEGER NOT NULL,
    document_line_id INTEGER,
    parent_id INTEGER NOT NULL,
    level VARCHAR(200) NOT NULL CHECK (level IN ('header', 'line')),
    sequence INTEGER NOT NULL DEFAULT 0,
    amount REAL NOT NULL,
    net_amount REAL NOT NULL,
    currency VARCHAR(10) DEFAULT 'CNY',
    sign VARCHAR(200) NOT NULL DEFAULT '+' CHECK (sign IN ('+', '-')),
    allocation_rule_id INTEGER NOT NULL,
    allocation_basis VARCHAR(200) NOT NULL CHECK (allocation_basis IN ('equal', 'value', 'quantity', 'weight', 'volume', 'manual')),
    allocation_basis_field VARCHAR(100),
    group_by VARCHAR(100),
    rounding VARCHAR(20) CHECK (rounding IN ('none', 'round', 'ceil', 'floor', 'half_up', 'half_even', 'toward_zero', 'away_from_zero')),
    floor_value REAL,
    origin VARCHAR(200) NOT NULL DEFAULT 'unplanned' CHECK (origin IN ('planned', 'unplanned')),
    charge_source VARCHAR(50),
    source_document_type VARCHAR(50),
    source_document_id INTEGER,
    target VARCHAR(20) CHECK (target IN ('cost', 'expense')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'invalid')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (allocation_rule_id) REFERENCES allocation_rules(id)
)

-- 分摊规则: 分摊规则——把一个金额按配置基数摊到多行（1→N）
CREATE TABLE IF NOT EXISTS allocation_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    basis VARCHAR(200) NOT NULL DEFAULT 'equal' CHECK (basis IN ('equal', 'value', 'quantity', 'weight', 'volume', 'manual')),
    manual_factor REAL,
    group_by VARCHAR(100),
    rounding VARCHAR(20) CHECK (rounding IN ('none', 'round', 'ceil', 'floor', 'half_up', 'half_even', 'toward_zero', 'away_from_zero')),
    floor REAL,
    target VARCHAR(200) NOT NULL DEFAULT 'cost' CHECK (target IN ('cost', 'expense')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 备注信息: 为架构对象添加的业务备注信息，支持一个对象关联多条备注。
CREATE TABLE IF NOT EXISTS annotations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_type VARCHAR(200) NOT NULL,
    target_id INTEGER NOT NULL,
    category VARCHAR(200) NOT NULL,
    content TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 设备财务关联: 设备与外部固定资产系统的映射（I23）
CREATE TABLE IF NOT EXISTS asset_financial_links (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    equipment_id INTEGER NOT NULL,
    legal_entity_org_id INTEGER NOT NULL,
    external_system VARCHAR(40) NOT NULL,
    external_asset_id VARCHAR(64) NOT NULL,
    external_asset_name VARCHAR(200),
    link_type VARCHAR(12) NOT NULL DEFAULT 'REFERENCE' CHECK (link_type IN ('SYNC', 'REFERENCE')),
    sync_enabled INTEGER NOT NULL DEFAULT 0,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    note VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id)
)

-- 资产作业任务: 资产作业（移动/安装/拆卸/保管人变更/退役）的任务事实（1:1 扩展 task）
CREATE TABLE IF NOT EXISTS asset_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id VARCHAR(200) NOT NULL,
    equipment_id INTEGER NOT NULL,
    asset_action VARCHAR(20) NOT NULL CHECK (asset_action IN ('move', 'install', 'uninstall', 'custodian_change', 'retire')),
    from_location_id INTEGER,
    to_location_id INTEGER,
    from_custodian VARCHAR(200),
    to_custodian VARCHAR(200),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, task_id)
)

-- 任职: 员工在岗位 / 组织上的任职记录（HCM），支持一手多岗与生效区间
CREATE TABLE IF NOT EXISTS assignment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employment_id INTEGER NOT NULL,
    position_id INTEGER,
    org_unit_id INTEGER NOT NULL,
    manager_employee_id INTEGER,
    location_id INTEGER,
    fte REAL DEFAULT 1.0,
    assignment_type VARCHAR(32) NOT NULL DEFAULT 'primary' CHECK (assignment_type IN ('primary', 'secondary', 'secondment', 'global')),
    is_primary INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'active', 'ended')),
    probation_status VARCHAR(16) NOT NULL DEFAULT 'none' CHECK (probation_status IN ('none', 'pending', 'passed', 'extended', 'failed')),
    source VARCHAR(16) NOT NULL DEFAULT 'hire' CHECK (source IN ('hire', 'transfer', 'mobility', 'backfill', 'migration')),
    legacy_position_title VARCHAR(200),
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    effective_sequence INTEGER DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 派工队列: 通用共享服务中心派工队列（技能 / 容量 / 派工策略 / 认领超时 / 可用性日历）
CREATE TABLE IF NOT EXISTS assignment_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    provider_org_id INTEGER NOT NULL,
    assign_policy VARCHAR(24) NOT NULL DEFAULT 'claim' CHECK (assign_policy IN ('direct', 'claim', 'round_robin', 'skill_based', 'capacity_skill', 'ai_routed')),
    required_skills TEXT,
    capacity INTEGER,
    max_open_per_assignee INTEGER,
    work_calendar_code VARCHAR(50),
    claim_timeout_seconds INTEGER NOT NULL DEFAULT 300,
    active INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (provider_org_id) REFERENCES orgs(id)
)

-- 派遣包: 外派派遣包明细（按组成项与生效期登记金额、币种、频率与应税标记）
CREATE TABLE IF NOT EXISTS assignment_packages (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    global_assignment_id INTEGER NOT NULL,
    component_code VARCHAR(32) NOT NULL CHECK (component_code IN ('housing', 'transport', 'education', 'cola', 'hardship', 'relocation', 'home_leave')),
    amount REAL NOT NULL DEFAULT 0,
    currency_code VARCHAR(3) NOT NULL,
    frequency VARCHAR(16) NOT NULL DEFAULT 'monthly' CHECK (frequency IN ('monthly', 'one_time', 'annual')),
    is_taxable INTEGER DEFAULT 0,
    effective_start DATETIME NOT NULL,
    effective_end DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 任职临时授权: 带到期日的任职临时授权（代理 / 项目授权）：在派生席位权限之外，按 assignment 追加权限集，不物化为组织成员。到期由解析器按 expires_at > as_of 实时判定。 依据：docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M3-2b（Q13）。
CREATE TABLE IF NOT EXISTS assignment_permission_grant (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    permission_set_id INTEGER NOT NULL,
    expires_at DATETIME NOT NULL,
    reason VARCHAR(512) NOT NULL,
    approved_by VARCHAR(64) NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 附件: 平台级附件内容，1 行 = 1 个不可变文件；业务对象经 attachment_links 多态挂接。
CREATE TABLE IF NOT EXISTS attachments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_file_name VARCHAR(200) NOT NULL,
    display_name VARCHAR(200),
    mime_type VARCHAR(200) NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 VARCHAR(200) NOT NULL,
    storage_backend VARCHAR(200) NOT NULL DEFAULT 'fs',
    storage_key VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL DEFAULT 'other',
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    scan_status VARCHAR(200) NOT NULL DEFAULT 'unchecked',
    supersedes_id INTEGER,
    uploaded_by VARCHAR(200) NOT NULL,
    uploaded_at DATETIME NOT NULL,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 附件抽取记录: 附件内容抽取结果（1 行 = 1 次抽取；派生数据，仅服务附件详情抽屉）
CREATE TABLE IF NOT EXISTS attachment_extractions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL,
    attachment_sha256 VARCHAR(64) NOT NULL,
    doc_type VARCHAR(40) NOT NULL DEFAULT 'vendor_invoice',
    engine VARCHAR(40) NOT NULL,
    engine_version VARCHAR(80) NOT NULL,
    channel VARCHAR(20) NOT NULL,
    doc_subtype VARCHAR(40),
    jurisdiction VARCHAR(20) NOT NULL DEFAULT 'CN',
    document_standard VARCHAR(40),
    invoice_identity VARCHAR(80),
    status VARCHAR(20) NOT NULL DEFAULT 'queued',
    disposition VARCHAR(20) NOT NULL DEFAULT 'pending',
    disposition_reason VARCHAR(60),
    buyer_org_id INTEGER,
    verify_status VARCHAR(20) NOT NULL DEFAULT 'unverified',
    verify_result_json TEXT,
    verified_at DATETIME,
    verify_channel VARCHAR(20),
    deduction_status VARCHAR(20) NOT NULL DEFAULT 'none',
    used_by_type VARCHAR(40),
    used_by_id INTEGER,
    page_count INTEGER,
    confidence_avg REAL,
    warnings_json TEXT,
    raw_json TEXT,
    error_code VARCHAR(60),
    error_msg TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER,
    draft_target_type VARCHAR(40),
    draft_target_id INTEGER,
    draft_created_at DATETIME,
    requested_by VARCHAR(200),
    started_at DATETIME,
    finished_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 附件抽取字段: 附件抽取字段级结果（含行项目、置信度、歧义标记与人工修正留痕）
CREATE TABLE IF NOT EXISTS attachment_extraction_fields (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id INTEGER NOT NULL,
    field_key VARCHAR(80) NOT NULL,
    line_no INTEGER NOT NULL DEFAULT 0,
    field_value TEXT,
    value_type VARCHAR(20),
    confidence REAL,
    is_inferred INTEGER NOT NULL DEFAULT 0,
    is_ambiguous INTEGER NOT NULL DEFAULT 0,
    page_no INTEGER,
    bbox_x REAL,
    bbox_y REAL,
    bbox_w REAL,
    bbox_h REAL,
    corrected_by VARCHAR(200),
    corrected_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 附件关联: 附件与任意业务对象的多态链接（链接角色 / 顺序 / 主文件 / 可见性）。
CREATE TABLE IF NOT EXISTS attachment_links (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL,
    target_type VARCHAR(200) NOT NULL,
    target_id VARCHAR(200) NOT NULL,
    link_role VARCHAR(200) NOT NULL DEFAULT 'supporting',
    seq INTEGER NOT NULL DEFAULT 10,
    is_primary INTEGER NOT NULL DEFAULT 0,
    visibility VARCHAR(200) NOT NULL DEFAULT 'internal',
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 日考勤结果: 员工单日考勤结果（打卡首末、工时指标、结果状态、计算版本）
CREATE TABLE IF NOT EXISTS attendance_daily_results (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    group_id INTEGER NOT NULL,
    schedule_id INTEGER,
    first_in_at DATETIME,
    last_out_at DATETIME,
    worked_minutes INTEGER NOT NULL DEFAULT 0,
    late_minutes INTEGER NOT NULL DEFAULT 0,
    early_leave_minutes INTEGER NOT NULL DEFAULT 0,
    absent_minutes INTEGER NOT NULL DEFAULT 0,
    ot_minutes INTEGER NOT NULL DEFAULT 0,
    leave_minutes INTEGER NOT NULL DEFAULT 0,
    calc_version INTEGER NOT NULL DEFAULT 0,
    calc_at DATETIME,
    org_id INTEGER,
    result_status VARCHAR(16) NOT NULL CHECK (result_status IN ('NORMAL', 'LATE', 'EARLY', 'ABSENT', 'MISSING_PUNCH', 'LEAVE', 'HOLIDAY', 'REST', 'FIELD')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (schedule_id) REFERENCES attendance_schedules(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 考勤异常申诉: 考勤异常（迟到 / 早退）申诉单（审批通过后当日该类异常整类免罚并重算日结果）
CREATE TABLE IF NOT EXISTS attendance_exception_appeals (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    exception_type VARCHAR(16) NOT NULL CHECK (exception_type IN ('LATE', 'EARLY')),
    group_id INTEGER,
    reason VARCHAR(500) NOT NULL,
    evidence_document_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'cancelled')),
    approver_id INTEGER,
    decided_at DATETIME,
    decision_note VARCHAR(500),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (approver_id) REFERENCES employees(id),
    FOREIGN KEY (evidence_document_id) REFERENCES person_documents(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 考勤组: 员工考勤组（类型、工时制度、默认班次、日历与打卡规则绑定）
CREATE TABLE IF NOT EXISTS attendance_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    group_type VARCHAR(16) NOT NULL DEFAULT 'FIXED' CHECK (group_type IN ('FIXED', 'ROSTER', 'FREE', 'FIELD')),
    work_time_system_id INTEGER NOT NULL,
    default_shift_id INTEGER,
    calendar_id INTEGER,
    work_location_id INTEGER,
    punch_rule_id INTEGER,
    approval_policy_id INTEGER,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (work_time_system_id) REFERENCES attendance_work_time_systems(id),
    FOREIGN KEY (default_shift_id) REFERENCES shifts(id),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id),
    FOREIGN KEY (punch_rule_id) REFERENCES attendance_punch_rules(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 考勤组成员: 考勤组适用范围（员工 / 组织 / 岗位 / 标签，含生效区间）
CREATE TABLE IF NOT EXISTS attendance_group_members (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    employee_id INTEGER,
    scope_type VARCHAR(16) NOT NULL DEFAULT 'EMPLOYEE' CHECK (scope_type IN ('EMPLOYEE', 'ORG', 'POSITION', 'TAG')),
    scope_id INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 补签申请: 缺卡补签申请单（审批通过后落人工打卡并重算日结果）
CREATE TABLE IF NOT EXISTS attendance_makeup_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    punch_type VARCHAR(16) NOT NULL CHECK (punch_type IN ('IN', 'OUT')),
    requested_punch_time DATETIME NOT NULL,
    group_id INTEGER,
    duration_minutes INTEGER NOT NULL DEFAULT 0,
    reason VARCHAR(500),
    evidence_document_id INTEGER,
    punch_record_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'cancelled')),
    approver_id INTEGER,
    decided_at DATETIME,
    decision_note VARCHAR(500),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (approver_id) REFERENCES employees(id),
    FOREIGN KEY (evidence_document_id) REFERENCES person_documents(id),
    FOREIGN KEY (punch_record_id) REFERENCES attendance_punch_records(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 薪资输入批次: 考勤薪资输入批次（周期、考勤组、版本、导出状态）
CREATE TABLE IF NOT EXISTS attendance_payroll_inputs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    group_id INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    exported_at DATETIME,
    exported_by INTEGER,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('DRAFT', 'READY', 'EXPORTED')),
    remark VARCHAR(2000),
    warning_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 薪资输入明细: 薪资输入明细行（员工、薪资项、数量、单位、固定金额）
CREATE TABLE IF NOT EXISTS attendance_payroll_input_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    item_code VARCHAR(32) NOT NULL CHECK (item_code IN ('ATT_WORK_MINUTES', 'ATT_OT_WEEKDAY', 'ATT_OT_REST_DAY', 'ATT_OT_HOLIDAY', 'ATT_NIGHT_SHIFT_ALLOWANCE', 'ATT_SHIFT_ALLOWANCE', 'ATT_FULL_ATTENDANCE', 'LEAVE_PAID_DAYS', 'LEAVE_UNPAID_DAYS', 'LATE_DEDUCTION', 'ATT_PIECE_RATE_AMOUNT', 'ATT_PIECE_OT_PREMIUM', 'ATT_PIECE_RATE_RETRO', 'BENEFIT_EE_PRE_TAX', 'BENEFIT_EE_POST_TAX', 'BENEFIT_ER_COST', 'BENEFIT_TAX_QUALIFIED')),
    quantity REAL NOT NULL DEFAULT 0,
    unit VARCHAR(16) NOT NULL CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')),
    amount REAL,
    source_type VARCHAR(32),
    source_id INTEGER,
    time_entry_code_id INTEGER,
    project_id INTEGER,
    social_insurance_city VARCHAR(40),
    payroll_profile_code VARCHAR(40),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES attendance_payroll_inputs(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 考勤周期汇总: 考勤周期关账快照（出勤天数、工时、异常次数、调休与加班上限预警）
CREATE TABLE IF NOT EXISTS attendance_period_summaries (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    period_type VARCHAR(16) NOT NULL DEFAULT 'MONTHLY' CHECK (period_type IN ('MONTHLY', 'PAYROLL_PERIOD', 'CUSTOM')),
    scheduled_days INTEGER NOT NULL DEFAULT 0,
    attended_days INTEGER NOT NULL DEFAULT 0,
    worked_minutes INTEGER NOT NULL DEFAULT 0,
    ot_minutes INTEGER NOT NULL DEFAULT 0,
    late_count INTEGER NOT NULL DEFAULT 0,
    early_count INTEGER NOT NULL DEFAULT 0,
    absent_days INTEGER NOT NULL DEFAULT 0,
    leave_days REAL NOT NULL DEFAULT 0,
    comp_time_earned INTEGER NOT NULL DEFAULT 0,
    comp_time_used INTEGER NOT NULL DEFAULT 0,
    is_ot_cap_exceeded INTEGER NOT NULL DEFAULT 0,
    closed_at DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('OPEN', 'CLOSED', 'EXPORTED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 打卡记录: 员工原始打卡流水（只追加，含定位 / 设备 / 离线同步信息）
CREATE TABLE IF NOT EXISTS attendance_punch_records (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    punch_time DATETIME NOT NULL,
    punch_type VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN' CHECK (punch_type IN ('IN', 'OUT', 'UNKNOWN')),
    method VARCHAR(16) NOT NULL DEFAULT 'MANUAL' CHECK (method IN ('GPS', 'WIFI', 'BLE', 'FACE', 'DEVICE', 'REMOTE', 'MANUAL')),
    group_id INTEGER,
    work_location_id INTEGER,
    location_lat REAL,
    location_lng REAL,
    wifi_bssid VARCHAR(64),
    device_id VARCHAR(64),
    device_fingerprint VARCHAR(128),
    ip_address VARCHAR(64),
    is_mock_location INTEGER NOT NULL DEFAULT 0,
    source VARCHAR(16) NOT NULL DEFAULT 'API' CHECK (source IN ('APP', 'KIOSK', 'DEVICE', 'API', 'MANUAL')),
    external_id VARCHAR(128),
    client_uuid VARCHAR(64),
    is_offline INTEGER NOT NULL DEFAULT 0,
    synced_at DATETIME,
    photo_document_id INTEGER,
    consent_id INTEGER,
    raw_payload TEXT,
    origin_type VARCHAR(32),
    origin_id INTEGER,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('VALID', 'INVALID', 'DUPLICATE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (photo_document_id) REFERENCES person_documents(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 打卡规则: 打卡方式、接受窗口、取整、宽限与补签限额配置
CREATE TABLE IF NOT EXISTS attendance_punch_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    methods TEXT NOT NULL,
    gps_radius_m INTEGER NOT NULL DEFAULT 100,
    wifi_bssids TEXT,
    device_ids TEXT,
    allow_before_minutes INTEGER NOT NULL DEFAULT 0,
    allow_after_minutes INTEGER NOT NULL DEFAULT 0,
    is_face_required INTEGER NOT NULL DEFAULT 0,
    is_face_consent_required INTEGER NOT NULL DEFAULT 1,
    rounding_mark_minutes INTEGER NOT NULL DEFAULT 0,
    rounding_break_minutes INTEGER NOT NULL DEFAULT 0,
    is_round_to_schedule INTEGER NOT NULL DEFAULT 0,
    late_grace_minutes INTEGER NOT NULL DEFAULT 0,
    early_grace_minutes INTEGER NOT NULL DEFAULT 0,
    makeup_max_days_after INTEGER NOT NULL DEFAULT 3,
    makeup_max_times_per_month INTEGER NOT NULL DEFAULT 3,
    makeup_max_minutes INTEGER NOT NULL DEFAULT 0,
    makeup_escalate_after INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 日排班: 员工逐日排班（班次、循环模式、计划时段与状态）
CREATE TABLE IF NOT EXISTS attendance_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    group_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    pattern_id INTEGER,
    planned_start DATETIME,
    planned_end DATETIME,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    source VARCHAR(16) NOT NULL DEFAULT 'PATTERN' CHECK (source IN ('PATTERN', 'MANUAL', 'TEMPLATE', 'IMPORT', 'SWAP')),
    published_at DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'PUBLISHED', 'CANCELLED', 'COMPLETED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (shift_id) REFERENCES shifts(id),
    FOREIGN KEY (pattern_id) REFERENCES attendance_shift_patterns(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 轮班模式: 考勤组轮班模式（循环天数、每日班次编排、生效区间）
CREATE TABLE IF NOT EXISTS attendance_shift_patterns (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    cycle_days INTEGER NOT NULL,
    anchor_date DATETIME NOT NULL,
    pattern_json TEXT NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (group_id) REFERENCES attendance_groups(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 换班申请: 换班 / 开放班次申请单（审批通过后改写排班并标记 source=SWAP）
CREATE TABLE IF NOT EXISTS attendance_shift_swaps (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_type VARCHAR(16) NOT NULL DEFAULT 'SWAP' CHECK (request_type IN ('SWAP', 'OPEN')),
    requester_employee_id INTEGER NOT NULL,
    target_employee_id INTEGER,
    work_date DATETIME NOT NULL,
    shift_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    source_schedule_id INTEGER NOT NULL,
    target_schedule_id INTEGER,
    reason VARCHAR(500),
    status VARCHAR(16) NOT NULL CHECK (status IN ('draft', 'pending_peer', 'pending_approval', 'applied', 'rejected', 'cancelled')),
    peer_confirmed_at DATETIME,
    approver_id INTEGER,
    approved_at DATETIME,
    applied_at DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (requester_employee_id) REFERENCES employees(id),
    FOREIGN KEY (target_employee_id) REFERENCES employees(id),
    FOREIGN KEY (source_schedule_id) REFERENCES attendance_schedules(id),
    FOREIGN KEY (target_schedule_id) REFERENCES attendance_schedules(id),
    FOREIGN KEY (shift_id) REFERENCES shifts(id),
    FOREIGN KEY (approver_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 工时制度: 工时制度（类型、周期、标准工时、加班阈值倍率与上限、津贴规则）
CREATE TABLE IF NOT EXISTS attendance_work_time_systems (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    system_type VARCHAR(16) NOT NULL DEFAULT 'STANDARD' CHECK (system_type IN ('STANDARD', 'COMPREHENSIVE', 'NON_FIXED', 'FLEXIBLE', 'FIELD')),
    cycle_type VARCHAR(16) NOT NULL DEFAULT 'DAY' CHECK (cycle_type IN ('DAY', 'WEEK', 'MONTH', 'QUARTER', 'YEAR')),
    day_start_time VARCHAR(5) NOT NULL DEFAULT '00:00',
    standard_daily_minutes INTEGER NOT NULL DEFAULT 480,
    standard_weekly_minutes INTEGER NOT NULL DEFAULT 2400,
    ot_daily_threshold_minutes INTEGER NOT NULL DEFAULT 0,
    ot_weekly_threshold_minutes INTEGER NOT NULL DEFAULT 0,
    ot_rates TEXT NOT NULL,
    ot_cap_minutes_per_day INTEGER NOT NULL DEFAULT 0,
    ot_cap_minutes_per_week INTEGER NOT NULL DEFAULT 0,
    ot_cap_minutes_per_month INTEGER NOT NULL DEFAULT 0,
    ot_cap_minutes_per_quarter INTEGER NOT NULL DEFAULT 0,
    min_rest_minutes INTEGER NOT NULL DEFAULT 660,
    max_weekly_minutes INTEGER NOT NULL DEFAULT 0,
    allowance_rules TEXT,
    approval_no VARCHAR(64),
    approval_valid_to DATETIME,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 属性定义: 属性字典定义层——租户级/平台级可扩展属性的类型、值域与使用分级
CREATE TABLE IF NOT EXISTS attribute_definitions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 0,
    code VARCHAR(60) NOT NULL,
    name VARCHAR(100) NOT NULL,
    data_type VARCHAR(20) NOT NULL DEFAULT 'string' CHECK (data_type IN ('string', 'number', 'integer', 'boolean', 'date', 'datetime')),
    usage_class VARCHAR(20) NOT NULL DEFAULT 'descriptive' CHECK (usage_class IN ('descriptive', 'analytic', 'indexed', 'computed', 'referential', 'stateful', 'secured')),
    value_domain_type VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (value_domain_type IN ('none', 'list', 'table', 'range')),
    value_domain_ref VARCHAR(200),
    multi_value_flag INTEGER NOT NULL DEFAULT 0,
    uom_code VARCHAR(30),
    is_configurable INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'deprecated')),
    revision INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    origin VARCHAR(20) NOT NULL DEFAULT 'tenant',
    source_package_code VARCHAR(128) NOT NULL DEFAULT '',
    source_package_version VARCHAR(40) NOT NULL DEFAULT '',
    created_at DATETIME
)

-- 属性适用范围: 属性适用范围——属性作用于哪些对象或物料分类，以及是否必填
CREATE TABLE IF NOT EXISTS attribute_scopes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 0,
    attribute_id INTEGER NOT NULL,
    attribute_code VARCHAR(60) NOT NULL DEFAULT '',
    scope_type VARCHAR(20) NOT NULL DEFAULT 'object' CHECK (scope_type IN ('object', 'item_group')),
    scope_ref VARCHAR(120) NOT NULL,
    required_flag INTEGER NOT NULL DEFAULT 0,
    seq INTEGER NOT NULL DEFAULT 10,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    origin VARCHAR(20) NOT NULL DEFAULT 'tenant',
    source_package_code VARCHAR(128) NOT NULL DEFAULT '',
    source_package_version VARCHAR(40) NOT NULL DEFAULT '',
    created_at DATETIME,
    FOREIGN KEY (attribute_id) REFERENCES attribute_definitions(id)
)

-- 审计日志: 审计日志记录所有业务对象的变更历史，包括创建、更新、删除操作
CREATE TABLE IF NOT EXISTS audit_logs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    log_category VARCHAR(200) NOT NULL DEFAULT 'business',
    log_level VARCHAR(200) NOT NULL DEFAULT 'INFO',
    object_type VARCHAR(200) NOT NULL,
    object_id INTEGER NOT NULL,
    parent_object_type VARCHAR(200),
    parent_object_id INTEGER,
    action VARCHAR(200) NOT NULL,
    field_name VARCHAR(200),
    old_value TEXT,
    new_value TEXT,
    user_id INTEGER,
    user_name VARCHAR(200),
    ip_address VARCHAR(200),
    user_agent VARCHAR(200),
    created_at DATETIME NOT NULL DEFAULT 'NOW()',
    extra_data TEXT,
    trace_id VARCHAR(200),
    transaction_id VARCHAR(200),
    change_set_id VARCHAR(200),
    reason_code VARCHAR(200),
    status VARCHAR(200) DEFAULT 'written',
    status_entered_at DATETIME,
    retry_count INTEGER DEFAULT 0,
    error_message TEXT,
    agent_id VARCHAR(200),
    agent_session_id VARCHAR(200),
    tool_call_id VARCHAR(200),
    agent_reasoning TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 自动化任务: 设备可执行指令（7 态，task_no 为对外幂等键）
CREATE TABLE IF NOT EXISTS automation_tasks (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_no VARCHAR(32) NOT NULL,
    task_type VARCHAR(20) NOT NULL DEFAULT 'MOVE' CHECK (task_type IN ('MOVE', 'RETRIEVE', 'STORE', 'SORT', 'CHARGE', 'PROCESS', 'OTHER')),
    equipment_id INTEGER,
    external_system VARCHAR(40) CHECK (external_system IN ('WCS', 'MES', 'PLC', 'WMS', 'OTHER')),
    external_ref VARCHAR(64),
    status VARCHAR(16) NOT NULL DEFAULT 'created' CHECK (status IN ('created', 'dispatched', 'accepted', 'in_progress', 'completed', 'failed', 'cancelled')),
    payload TEXT,
    is_retryable INTEGER NOT NULL DEFAULT 0,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    fail_reason_code VARCHAR(30),
    dispatched_at DATETIME,
    accepted_at DATETIME,
    started_at DATETIME,
    completed_at DATETIME,
    source_ref VARCHAR(64),
    note VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, task_no),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id)
)

-- 背景调查: 背景调查报告与结论（事实记录）
CREATE TABLE IF NOT EXISTS background_checks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    compliance_code VARCHAR(64) NOT NULL,
    provider VARCHAR(128),
    status VARCHAR(16) DEFAULT 'requested' CHECK (status IN ('requested', 'in_progress', 'completed', 'cancelled')),
    result VARCHAR(16) CHECK (result IN ('pass', 'conditional', 'fail')),
    conditions VARCHAR(512),
    requested_at DATETIME,
    completed_at DATETIME,
    valid_until DATETIME,
    document_id INTEGER,
    process_instance_id INTEGER,
    remark VARCHAR(512),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 批次: 批次主数据——最小批次身份、生命周期、质量状态与单父亲来源
CREATE TABLE IF NOT EXISTS batches (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no VARCHAR(60) NOT NULL,
    item_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    qty_uom_id INTEGER NOT NULL,
    parent_batch_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'in_process', 'closed')),
    quality_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted' CHECK (quality_status IN ('unrestricted', 'inspection', 'blocked')),
    source VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (source IN ('production', 'purchase', 'manual', 'adjustment')),
    produced_at DATETIME,
    expiry_date DATETIME,
    potency_pct REAL,
    grade_code VARCHAR(20),
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (qty_uom_id) REFERENCES uoms(id),
    FOREIGN KEY (parent_batch_id) REFERENCES batches(id)
)

-- 批次特性值: 批次特性值——按属性字典定义承载的类型化值（一行一列非空，多值用 seq 区分）
CREATE TABLE IF NOT EXISTS batch_attribute_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 0,
    batch_id INTEGER NOT NULL,
    attribute_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    value_text TEXT,
    value_number REAL,
    value_boolean INTEGER,
    value_date DATETIME,
    value_datetime DATETIME,
    description TEXT,
    created_at DATETIME,
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (attribute_id) REFERENCES attribute_definitions(id)
)

-- 批次选择策略: 批次选择策略——按范围与优先级声明批次挑选规则，由 select_batches 执行
CREATE TABLE IF NOT EXISTS batch_selection_policies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    scope_type VARCHAR(20) NOT NULL CHECK (scope_type IN ('item', 'item_group', 'org')),
    scope_ref VARCHAR(60) NOT NULL,
    rule_json TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 福利缴费: 福利缴费过账行（员工 / 雇主金额 + 过账与作废状态机）
CREATE TABLE IF NOT EXISTS benefit_contributions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enrollment_id INTEGER NOT NULL,
    payroll_period_id INTEGER NOT NULL,
    employee_amount REAL NOT NULL DEFAULT 0,
    employer_amount REAL NOT NULL DEFAULT 0,
    currency_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'POSTED', 'VOID')),
    payroll_batch_id INTEGER,
    input_line_id INTEGER,
    generated_at DATETIME,
    void_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (enrollment_id) REFERENCES benefit_enrollments(id),
    FOREIGN KEY (payroll_period_id) REFERENCES payroll_periods(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (input_line_id) REFERENCES attendance_payroll_input_lines(id)
)

-- 福利保额规则: 福利保额规则（按计划 / 选项 / 生效期版本化的保障额度）
CREATE TABLE IF NOT EXISTS benefit_coverage_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    option_id INTEGER,
    coverage_basis VARCHAR(32) NOT NULL DEFAULT 'FLAT' CHECK (coverage_basis IN ('FLAT', 'MULTIPLE_OF_SALARY', 'MANUAL')),
    flat_amount REAL,
    salary_multiple REAL,
    min_amount REAL,
    max_amount REAL,
    rounding_mode VARCHAR(16) NOT NULL DEFAULT 'HALF_UP' CHECK (rounding_mode IN ('NONE', 'HALF_UP', 'FLOOR', 'CEIL')),
    rounding_unit REAL NOT NULL DEFAULT 0.01,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (plan_id) REFERENCES benefit_plans(id),
    FOREIGN KEY (option_id) REFERENCES benefit_options(id)
)

-- 福利资格条件行: 福利资格条件行（判据字段 + 操作符 + 取值）
CREATE TABLE IF NOT EXISTS benefit_eligibility_criteria (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL,
    field_code VARCHAR(32) NOT NULL CHECK (field_code IN ('EMPLOYMENT_TYPE', 'JOB_GRADE', 'LEGAL_ENTITY', 'SERVICE_YEARS', 'AGE', 'BASE_AMOUNT', 'SOCIAL_INSURANCE_CITY', 'PAY_FREQUENCY')),
    operator VARCHAR(16) NOT NULL DEFAULT 'EQ' CHECK (operator IN ('EQ', 'NE', 'GT', 'GE', 'LT', 'LE', 'IN', 'BETWEEN')),
    value_text VARCHAR(200),
    value_number REAL,
    value_to REAL,
    is_negated INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (profile_id) REFERENCES benefit_eligibility_profiles(id)
)

-- 福利资格档案: 福利资格档案（组级或计划级资格规则头，二选一）
CREATE TABLE IF NOT EXISTS benefit_eligibility_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    benefit_group_id INTEGER,
    benefit_plan_id INTEGER,
    combine_logic VARCHAR(16) NOT NULL DEFAULT 'ALL' CHECK (combine_logic IN ('ALL', 'ANY')),
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (benefit_group_id) REFERENCES benefit_groups(id),
    FOREIGN KEY (benefit_plan_id) REFERENCES benefit_plans(id)
)

-- 参保记录: 员工福利参保记录（冻结薪资口径与计算结果，含参保状态机）
CREATE TABLE IF NOT EXISTS benefit_enrollments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    employment_id INTEGER NOT NULL,
    payroll_profile_id INTEGER NOT NULL,
    benefit_group_id INTEGER NOT NULL,
    plan_id INTEGER NOT NULL,
    option_id INTEGER,
    plan_year_id INTEGER,
    coverage_tier VARCHAR(16) NOT NULL DEFAULT 'EE' CHECK (coverage_tier IN ('EE', 'EE_SP', 'EE_CH', 'FAMILY')),
    deduction_start_period_id INTEGER,
    deduction_end_period_id INTEGER,
    coverage_amount REAL,
    employee_contribution REAL,
    employer_contribution REAL,
    currency_id INTEGER,
    calc_snapshot_json TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'ACTIVE', 'ENDED', 'REJECTED', 'CANCELLED', 'WAIVED')),
    source VARCHAR(16) NOT NULL DEFAULT 'ADMIN' CHECK (source IN ('SELF_SERVICE', 'ADMIN', 'AUTO_ENROLL')),
    window_id INTEGER,
    eoi_status VARCHAR(16) NOT NULL DEFAULT 'NOT_REQUIRED' CHECK (eoi_status IN ('NOT_REQUIRED', 'PENDING', 'APPROVED', 'REJECTED')),
    billing_required INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    change_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (employment_id) REFERENCES employment(id),
    FOREIGN KEY (payroll_profile_id) REFERENCES employee_payroll_profiles(id),
    FOREIGN KEY (benefit_group_id) REFERENCES benefit_groups(id),
    FOREIGN KEY (plan_id) REFERENCES benefit_plans(id),
    FOREIGN KEY (option_id) REFERENCES benefit_options(id),
    FOREIGN KEY (plan_year_id) REFERENCES benefit_plan_years(id),
    FOREIGN KEY (deduction_start_period_id) REFERENCES payroll_periods(id),
    FOREIGN KEY (deduction_end_period_id) REFERENCES payroll_periods(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (window_id) REFERENCES benefit_enrollment_windows(id)
)

-- 参保家属: 参保家属关联（只存 FK，不复制家属 PII）
CREATE TABLE IF NOT EXISTS benefit_enrollment_dependents (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enrollment_id INTEGER NOT NULL,
    dependent_id INTEGER NOT NULL,
    coverage_from DATETIME NOT NULL,
    coverage_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (enrollment_id) REFERENCES benefit_enrollments(id),
    FOREIGN KEY (dependent_id) REFERENCES dependents(id)
)

-- 参保窗口: 福利参保窗口（时间段 + 类型 + 开放/关闭状态机）
CREATE TABLE IF NOT EXISTS benefit_enrollment_windows (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    window_type VARCHAR(32) NOT NULL DEFAULT 'OPEN_ENROLLMENT' CHECK (window_type IN ('NEW_HIRE', 'OPEN_ENROLLMENT', 'EVENT')),
    benefit_group_id INTEGER,
    starts_at DATETIME NOT NULL,
    ends_at DATETIME NOT NULL,
    allow_changes INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'PLANNED' CHECK (status IN ('PLANNED', 'OPEN', 'CLOSED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (benefit_group_id) REFERENCES benefit_groups(id)
)

-- 福利组: 福利组（组织范围 + 等待期 + 薪资口径缺省值）
CREATE TABLE IF NOT EXISTS benefit_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    legal_entity_id INTEGER,
    waiting_period_value INTEGER NOT NULL DEFAULT 0,
    waiting_period_unit VARCHAR(16) NOT NULL DEFAULT 'DAY' CHECK (waiting_period_unit IN ('DAY', 'WEEK', 'MONTH', 'YEAR')),
    waiting_start_rule VARCHAR(32) NOT NULL DEFAULT 'HIRE_DATE' CHECK (waiting_start_rule IN ('HIRE_DATE', 'PERIOD_START', 'FIRST_OF_MONTH')),
    pay_basis VARCHAR(32) NOT NULL DEFAULT 'BASE_SALARY' CHECK (pay_basis IN ('BASE_SALARY', 'FIXED_AMOUNT', 'CUSTOM')),
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 福利选项: 福利选项（覆盖对象字典）
CREATE TABLE IF NOT EXISTS benefit_options (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    coverage_target VARCHAR(32) NOT NULL DEFAULT 'EMPLOYEE' CHECK (coverage_target IN ('EMPLOYEE', 'EMPLOYEE_SPOUSE', 'EMPLOYEE_CHILD', 'FAMILY', 'CUSTOM')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 福利计划: 福利计划（福利类型 + 工资项引用 + 参保规则开关）
CREATE TABLE IF NOT EXISTS benefit_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    program_id INTEGER,
    benefit_type VARCHAR(32) NOT NULL DEFAULT 'INSURANCE' CHECK (benefit_type IN ('INSURANCE', 'ALLOWANCE', 'REIMBURSEMENT', 'PENSION', 'SAVINGS', 'OTHER')),
    contribution_item_code VARCHAR(32) NOT NULL DEFAULT 'BENEFIT_EE_PRE_TAX' CHECK (contribution_item_code IN ('BENEFIT_EE_PRE_TAX', 'BENEFIT_EE_POST_TAX', 'BENEFIT_ER_COST', 'BENEFIT_TAX_QUALIFIED')),
    requires_employee_contribution INTEGER NOT NULL DEFAULT 1,
    allows_dependent INTEGER NOT NULL DEFAULT 0,
    is_mandatory INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (program_id) REFERENCES benefit_programs(id)
)

-- 计划选项关联: 福利计划与福利选项的关联（含缺省选项标记）
CREATE TABLE IF NOT EXISTS benefit_plan_options (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    option_id INTEGER NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (plan_id) REFERENCES benefit_plans(id),
    FOREIGN KEY (option_id) REFERENCES benefit_options(id)
)

-- 福利保障年度: 福利保障年度（保障期起止 + 年度锚点）
CREATE TABLE IF NOT EXISTS benefit_plan_years (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    legal_entity_id INTEGER,
    start_date DATETIME NOT NULL,
    end_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 福利计划集: 福利计划集（计划分组容器 + 有效期）
CREATE TABLE IF NOT EXISTS benefit_programs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    legal_entity_id INTEGER,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 福利费率: 福利费率（按计划 / 选项 / 生效期版本化的缴费规则）
CREATE TABLE IF NOT EXISTS benefit_rates (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    option_id INTEGER,
    calc_method VARCHAR(32) NOT NULL DEFAULT 'FLAT' CHECK (calc_method IN ('FLAT', 'PERCENT_OF_SALARY', 'COMPOSITE', 'MANUAL')),
    flat_amount REAL,
    percent_rate REAL,
    employer_share_percent REAL NOT NULL DEFAULT 0,
    min_amount REAL,
    max_amount REAL,
    rounding_mode VARCHAR(16) NOT NULL DEFAULT 'HALF_UP' CHECK (rounding_mode IN ('NONE', 'HALF_UP', 'FLOOR', 'CEIL')),
    rounding_unit REAL NOT NULL DEFAULT 0.01,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (plan_id) REFERENCES benefit_plans(id),
    FOREIGN KEY (option_id) REFERENCES benefit_options(id)
)

-- 定价明细: 定价明细（步骤明细）——逐步骤回放，支持逐层小计与可解释
CREATE TABLE IF NOT EXISTS calc_details (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    element_type VARCHAR(50) NOT NULL,
    price_element_code VARCHAR(50),
    rate_type_code VARCHAR(50),
    label VARCHAR(200),
    unit_price REAL,
    extended_amount REAL NOT NULL DEFAULT 0,
    running_net_amount REAL NOT NULL DEFAULT 0,
    rollup_flag INTEGER NOT NULL DEFAULT 0,
    skip_running_price INTEGER NOT NULL DEFAULT 0,
    subtotal_key VARCHAR(50),
    base_level VARCHAR(10) CHECK (base_level IN ('header', 'line')),
    base_source VARCHAR(20) CHECK (base_source IN ('pricing_quantity', 'scaled_quantity', 'activity_quantity', 'value', 'weight', 'volume', 'energy', 'hours', 'attribute', 'formula')),
    base_step VARCHAR(50),
    rolling INTEGER NOT NULL DEFAULT 0,
    base_value REAL,
    skipped INTEGER NOT NULL DEFAULT 0,
    skip_reason VARCHAR(50) CHECK (skip_reason IN ('condition_false')),
    hit_ids TEXT,
    skipped_candidates TEXT,
    factor_snapshot TEXT,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 定价过程: 定价过程（业务别名：定价计算过程）——可配置的有序计算序列
CREATE TABLE IF NOT EXISTS calc_procedures (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    procedure_type VARCHAR(200) NOT NULL DEFAULT 'pricing' CHECK (procedure_type IN ('pricing', 'costing', 'emission')),
    result_semantic VARCHAR(200) NOT NULL DEFAULT 'price' CHECK (result_semantic IN ('price', 'cost', 'emission', 'tax', 'hours', 'quantity')),
    currency VARCHAR(3),
    subtotal_keys TEXT,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 定价过程步骤: 定价过程步骤 —— calc_procedure 的一条有序计算步骤
CREATE TABLE IF NOT EXISTS calc_procedure_steps (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    calc_procedure_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    element_type VARCHAR(50) NOT NULL CHECK (element_type IN ('list_price', 'tier', 'attribute', 'formula', 'quality_premium', 'manual', 'round', 'aggregate', 'derived', 'track')),
    rate_type_id INTEGER,
    condition INTEGER,
    params TEXT,
    rolling INTEGER NOT NULL DEFAULT 0,
    base_step VARCHAR(50),
    subtotal_key VARCHAR(50),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 定价结果: 定价结果（结果行）——挂业务单据的定价结论
CREATE TABLE IF NOT EXISTS calc_results (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(100) NOT NULL,
    document_type VARCHAR(50) NOT NULL,
    document_id INTEGER NOT NULL,
    document_line_id INTEGER,
    level VARCHAR(200) NOT NULL DEFAULT 'header' CHECK (level IN ('header', 'line')),
    process_code VARCHAR(50) NOT NULL,
    result_semantic VARCHAR(200) NOT NULL DEFAULT 'price' CHECK (result_semantic IN ('price', 'cost', 'emission', 'tax', 'hours', 'quantity')),
    rate_type_code VARCHAR(50),
    element_type VARCHAR(50),
    base_level VARCHAR(200) NOT NULL DEFAULT 'line' CHECK (base_level IN ('header', 'line')),
    base_source VARCHAR(200) NOT NULL DEFAULT 'pricing_quantity' CHECK (base_source IN ('pricing_quantity', 'scaled_quantity', 'activity_quantity', 'value', 'weight', 'volume', 'energy', 'hours', 'attribute', 'formula')),
    base_step VARCHAR(50),
    rolling INTEGER NOT NULL DEFAULT 0,
    base_formula TEXT,
    rate REAL,
    base REAL,
    amount REAL NOT NULL DEFAULT 0,
    net_amount REAL,
    currency VARCHAR(3) NOT NULL,
    sign VARCHAR(200) NOT NULL DEFAULT '+' CHECK (sign IN ('+', '-')),
    sequence INTEGER NOT NULL DEFAULT 0,
    origin VARCHAR(200) NOT NULL DEFAULT 'planned' CHECK (origin IN ('planned', 'unplanned')),
    rate_source VARCHAR(200) NOT NULL DEFAULT 'rate_record' CHECK (rate_source IN ('rate_record', 'external_quote', 'formula')),
    pricing_period_id INTEGER,
    external_rate_source_id INTEGER,
    fact_snapshot TEXT,
    price_mode VARCHAR(200) NOT NULL DEFAULT 'carry' CHECK (price_mode IN ('carry', 'recompute_amount', 'repricing')),
    freeze_policy VARCHAR(20) CHECK (freeze_policy IN ('recompute', 'freeze')),
    reprice_trigger VARCHAR(30) CHECK (reprice_trigger IN ('manual', 'on_copy', 'on_ship_confirm', 'on_invoice', 'scheduled', 'on_quality_result', 'on_pricing_period_end')),
    qty_basis VARCHAR(30) CHECK (qty_basis IN ('order_qty', 'delivered_qty', 'goods_issued_qty', 'billed_to_date_qty', 'dry_weight', 'net_dry_weight', 'assayed_content')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'invalid')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (external_rate_source_id) REFERENCES external_rate_sources(id),
    FOREIGN KEY (pricing_period_id) REFERENCES pricing_periods(id)
)

-- 作业日历: 作业日历字典（周工作日模式 + 地区归属；例外日子对象 calendar_days）
CREATE TABLE IF NOT EXISTS calendars (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL,
    name VARCHAR(100) NOT NULL,
    parent_calendar_id INTEGER,
    country_id INTEGER,
    day_mask_mon INTEGER NOT NULL DEFAULT 1,
    day_mask_tue INTEGER NOT NULL DEFAULT 1,
    day_mask_wed INTEGER NOT NULL DEFAULT 1,
    day_mask_thu INTEGER NOT NULL DEFAULT 1,
    day_mask_fri INTEGER NOT NULL DEFAULT 1,
    day_mask_sat INTEGER NOT NULL DEFAULT 0,
    day_mask_sun INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_calendar_id) REFERENCES calendars(id),
    FOREIGN KEY (country_id) REFERENCES regions(id)
)

-- 日历例外日: 日历例外日（holiday 非工作日 / workday 强制工作日；无记录即标准）
CREATE TABLE IF NOT EXISTS calendar_days (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    calendar_id INTEGER NOT NULL,
    date DATETIME NOT NULL,
    day_type VARCHAR(200) NOT NULL CHECK (day_type IN ('statutory_holiday', 'holiday', 'workday')),
    ot_rate REAL,
    note VARCHAR(200),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id)
)

-- 日历班次: 日历 × 星期 × 班次 × 产能系数（班次挂日历，全部资源类型同构）
CREATE TABLE IF NOT EXISTS calendar_shifts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    calendar_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    day_mask_mon INTEGER NOT NULL DEFAULT 1,
    day_mask_tue INTEGER NOT NULL DEFAULT 1,
    day_mask_wed INTEGER NOT NULL DEFAULT 1,
    day_mask_thu INTEGER NOT NULL DEFAULT 1,
    day_mask_fri INTEGER NOT NULL DEFAULT 1,
    day_mask_sat INTEGER NOT NULL DEFAULT 1,
    day_mask_sun INTEGER NOT NULL DEFAULT 1,
    seq INTEGER NOT NULL DEFAULT 1,
    capacity_factor REAL NOT NULL DEFAULT 1.0,
    valid_from DATETIME,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id),
    FOREIGN KEY (shift_id) REFERENCES shifts(id)
)

-- 校准明细: 校准明细（原评级 / 校准后评级 / 原因）
CREATE TABLE IF NOT EXISTS calibration_placements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    review_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    original_level_id INTEGER NOT NULL,
    calibrated_level_id INTEGER,
    reason TEXT,
    adjusted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (session_id) REFERENCES calibration_sessions(id),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id)
)

-- 校准场次: 绩效校准场次（周期 + 组织范围 + 状态 + 轴模式）
CREATE TABLE IF NOT EXISTS calibration_sessions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_no VARCHAR(32) NOT NULL,
    cycle_id INTEGER NOT NULL,
    name VARCHAR(120) NOT NULL,
    scope_org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'OPEN', 'SUBMITTED', 'CANCELLED')),
    axis_mode VARCHAR(20) NOT NULL DEFAULT 'PERFORMANCE' CHECK (axis_mode IN ('PERFORMANCE', 'PERFORMANCE_POTENTIAL')),
    facilitator_user_id INTEGER,
    note TEXT,
    opened_at DATETIME,
    submitted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (cycle_id) REFERENCES performance_cycles(id)
)

-- 候选人: 候选人主档（PII 查重键 + 同意/保留期 + 重复标记，不存明文证件号）
CREATE TABLE IF NOT EXISTS candidates (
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
)

-- 承运商: 承运商档案（关联 party 身份，一承运商一条）
CREATE TABLE IF NOT EXISTS carriers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60),
    default_currency_id INTEGER,
    time_zone VARCHAR(40),
    network_ref VARCHAR(60),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (default_currency_id) REFERENCES currencies(id)
)

-- 承运商能力: 承运商 × 服务等级的能力配置（缺配置视为不可拦截）
CREATE TABLE IF NOT EXISTS carrier_capability (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier_id INTEGER,
    carrier_name VARCHAR(80),
    service_level VARCHAR(40) NOT NULL,
    capability VARCHAR(40) NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)

-- 承运商外部编码: 承运商外部编码（SCAC / DOT / EDI / 其他）
CREATE TABLE IF NOT EXISTS carrier_external_codes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier_id INTEGER NOT NULL,
    code_type VARCHAR(200) NOT NULL CHECK (code_type IN ('scac', 'dot', 'edi', 'other')),
    code_value VARCHAR(30) NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)

-- 承运商资质: 承运商资质与合规文件（有效期/状态）
CREATE TABLE IF NOT EXISTS carrier_qualifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier_id INTEGER NOT NULL,
    qualification_type VARCHAR(30) NOT NULL CHECK (qualification_type IN ('insurance', 'business_license', 'hazmat', 'iso', 'gdp', 'other')),
    cert_no VARCHAR(80),
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'revoked')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)

-- 承运商运输方式: 承运商可提供的运输方式（多对多）
CREATE TABLE IF NOT EXISTS carrier_transport_modes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    carrier_id INTEGER NOT NULL,
    transport_mode_id INTEGER NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (carrier_id) REFERENCES carriers(id),
    FOREIGN KEY (transport_mode_id) REFERENCES transport_modes(id)
)

-- 案例: 平台级案例头（问题 / 风险 / 事件 → 责任方 → 处置 → 闭环）
CREATE TABLE IF NOT EXISTS cases (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_no VARCHAR(40) NOT NULL,
    case_type_id INTEGER NOT NULL,
    case_type_code VARCHAR(40) NOT NULL,
    source_object_type VARCHAR(60) NOT NULL,
    source_object_id VARCHAR(64) NOT NULL,
    source_doc_no VARCHAR(40),
    channel VARCHAR(16) CHECK (channel IN ('PORTAL', 'AGENT', 'IMPORT', 'API')),
    title VARCHAR(200) NOT NULL,
    description TEXT,
    reason_code VARCHAR(40),
    reason_text TEXT,
    severity VARCHAR(20) NOT NULL DEFAULT 'minor' CHECK (severity IN ('minor', 'major', 'critical')),
    confidential INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'open', 'in_progress', 'resolved', 'closed', 'cancelled')),
    stage VARCHAR(40) NOT NULL DEFAULT 'triage',
    liability_party_type VARCHAR(20) CHECK (liability_party_type IN ('supplier', 'customer', 'carrier', 'internal', 'insurer', 'none')),
    liability_party_id INTEGER,
    owner_user_id VARCHAR(64),
    org_id INTEGER,
    currency VARCHAR(10),
    total_qty REAL DEFAULT 0,
    total_amount REAL DEFAULT 0,
    detected_at DATETIME NOT NULL,
    opened_at DATETIME NOT NULL,
    opened_by VARCHAR(64) NOT NULL,
    due_at DATETIME,
    first_response_due_at DATETIME,
    first_responded_at DATETIME,
    resolved_at DATETIME,
    resolved_by VARCHAR(64),
    closed_at DATETIME,
    closed_by VARCHAR(64),
    close_code VARCHAR(40) CHECK (close_code IN ('resolved_no_action', 'accepted', 'repaired', 'scrapped', 'returned', 'other', 'answered', 'transferred', 'no_response', 'resolved', 'compensated', 'escalated', 'submitted', 'guided', 'refused', 'completed', 'cancelled', 'arbitrated')),
    resolution_note TEXT,
    root_cause TEXT,
    containment_summary TEXT,
    reopen_count INTEGER NOT NULL DEFAULT 0,
    csat_score INTEGER,
    csat_comment TEXT,
    csat_submitted_at DATETIME,
    parent_case_id INTEGER,
    external_ref VARCHAR(100),
    doc_version INTEGER NOT NULL DEFAULT 1,
    remark VARCHAR(200),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 案例处置动作: 案例处置 / 措施动作（提出 → 审批 → 执行 → 完成）
CREATE TABLE IF NOT EXISTS case_actions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL,
    case_line_id INTEGER,
    dedupe_key VARCHAR(160) NOT NULL,
    action_code VARCHAR(40) NOT NULL,
    action_group VARCHAR(30) NOT NULL DEFAULT 'disposition' CHECK (action_group IN ('disposition', 'containment', 'corrective', 'preventive', 'verification', 'other')),
    seq_no INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed', 'approval_pending', 'approved', 'rejected', 'executing', 'executed', 'failed', 'cancelled')),
    qty REAL,
    amount REAL,
    currency VARCHAR(10),
    liability_party_type VARCHAR(20) CHECK (liability_party_type IN ('supplier', 'customer', 'carrier', 'internal', 'insurer', 'none')),
    liability_party_id INTEGER,
    reason_code VARCHAR(40),
    batch_key VARCHAR(100) NOT NULL DEFAULT '',
    approval_required INTEGER NOT NULL DEFAULT 0,
    approval_task_id VARCHAR(64),
    decided_by VARCHAR(64),
    decided_at DATETIME,
    executed_by VARCHAR(64),
    executed_at DATETIME,
    executor_key VARCHAR(60),
    external_ref VARCHAR(100),
    result TEXT,
    due_at DATETIME,
    remark VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 通用举证: 通用举证元数据（多态挂接 case 或业务单据，append-only）
CREATE TABLE IF NOT EXISTS case_evidence (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER,
    subject_type VARCHAR(32) CHECK (subject_type IN ('case', 'channel_after_sale', 'rma_order', 'work_order', 'sales_order', 'customer_invoice')),
    subject_id INTEGER,
    scene VARCHAR(32) NOT NULL,
    evidence_type VARCHAR(32) NOT NULL,
    content TEXT,
    submitted_by_type VARCHAR(16) NOT NULL DEFAULT 'AGENT' CHECK (submitted_by_type IN ('CUSTOMER', 'AGENT', 'PLATFORM', 'SUPPLIER')),
    submitted_by_id INTEGER,
    submitted_at DATETIME,
    result VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (result IN ('PENDING', 'ACCEPTED', 'REJECTED')),
    result_by INTEGER,
    result_at DATETIME,
    remark VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 案例影响行: 案例受影响行（物料/批次/数量/金额/缺陷）
CREATE TABLE IF NOT EXISTS case_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    source_line_type VARCHAR(60),
    source_line_id VARCHAR(64),
    item_id INTEGER,
    uom_id INTEGER,
    qty_affected REAL NOT NULL DEFAULT 0,
    qty_dispositioned REAL NOT NULL DEFAULT 0,
    amount REAL,
    currency VARCHAR(10),
    lot_no VARCHAR(60),
    serial_no VARCHAR(100),
    hu_no VARCHAR(60),
    location_id INTEGER,
    defect_code VARCHAR(40),
    defect_text TEXT,
    batch_key VARCHAR(100) NOT NULL DEFAULT '',
    remark VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 案例关联单据: 案例与对方单据 / 财务凭证 / 索赔 / 库存事务的关联
CREATE TABLE IF NOT EXISTS case_links (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL,
    relation VARCHAR(30) NOT NULL CHECK (relation IN ('counterparty_document', 'finance_document', 'claim', 'inventory_txn', 'service_request', 'work_order', 'knowledge_article', 'sales_order', 'channel_after_sale', 'refund_record', 'other')),
    object_type VARCHAR(60) NOT NULL,
    object_id VARCHAR(64) NOT NULL,
    direction VARCHAR(10) CHECK (direction IN ('in', 'out')),
    remark VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 工单消息: 工单消息（员工可见回复 / 内部备注分域）
CREATE TABLE IF NOT EXISTS case_messages (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL,
    visibility VARCHAR(16) NOT NULL DEFAULT 'PUBLIC' CHECK (visibility IN ('PUBLIC', 'INTERNAL')),
    direction VARCHAR(16) NOT NULL DEFAULT 'EMPLOYEE' CHECK (direction IN ('EMPLOYEE', 'AGENT', 'SYSTEM')),
    body TEXT NOT NULL,
    author_user_id VARCHAR(64),
    author_name VARCHAR(120),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 案例类型: Case 类型配置（来源对象、允许动作、责任方、审批判定、时限与枚举）
CREATE TABLE IF NOT EXISTS case_types (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(100) NOT NULL,
    domain VARCHAR(30) NOT NULL DEFAULT 'generic' CHECK (domain IN ('quality', 'delivery', 'service', 'audit', 'compliance', 'maintenance', 'hr', 'ecommerce', 'omni', 'generic')),
    source_object_types TEXT NOT NULL,
    default_severity VARCHAR(20) NOT NULL DEFAULT 'minor' CHECK (default_severity IN ('minor', 'major', 'critical')),
    stages TEXT NOT NULL,
    reason_enum_type_id VARCHAR(64),
    defect_enum_type_id VARCHAR(64),
    allowed_action_codes TEXT NOT NULL,
    default_action_by_reason TEXT,
    liability_mode VARCHAR(20) NOT NULL DEFAULT 'optional' CHECK (liability_mode IN ('none', 'optional', 'required')),
    liability_party_types TEXT,
    approval_action_codes TEXT,
    approval_rules TEXT,
    due_days INTEGER,
    action_due_days INTEGER,
    verification_days INTEGER,
    close_requires_verification INTEGER NOT NULL DEFAULT 0,
    allow_close_with_open_order INTEGER NOT NULL DEFAULT 0,
    close_evidence_required INTEGER NOT NULL DEFAULT 0,
    is_close_code_required INTEGER NOT NULL DEFAULT 0,
    workflow_key VARCHAR(80),
    workflow_version INTEGER,
    number_sequence_id INTEGER,
    config TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 钱箱会话: 钱箱会话（开箱、备用金派生快照、实点与应有现金、差异）
CREATE TABLE IF NOT EXISTS cash_drawer_sessions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    opened_by_employee_id INTEGER NOT NULL,
    opened_at DATETIME NOT NULL,
    opening_float REAL NOT NULL DEFAULT 0,
    closing_count REAL,
    expected_cash REAL,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    is_forced_open INTEGER NOT NULL DEFAULT 0,
    force_reason TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (opened_by_employee_id) REFERENCES employees(id)
)

-- 变更事件: 变更事件记录所有业务对象的变更事件，支持事件驱动架构和通知分发
CREATE TABLE IF NOT EXISTS change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type VARCHAR(200) NOT NULL,
    object_id INTEGER NOT NULL,
    event_type VARCHAR(200) NOT NULL,
    changed_fields TEXT,
    old_values TEXT,
    new_values TEXT,
    payload TEXT,
    channels TEXT,
    status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'delivered', 'failed')),
    status_entered_at DATETIME,
    retry_count INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT 'NOW()',
    delivered_at DATETIME,
    retention_until DATETIME,
    audit_log_id INTEGER,
    origin_instance_code VARCHAR(8),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (audit_log_id) REFERENCES audit_logs(id)
)

-- 变更申请: 通用单据内容变更申请（审批通过后经统一写漏斗生效）
CREATE TABLE IF NOT EXISTS change_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_object_type VARCHAR(60) NOT NULL,
    target_object_id VARCHAR(64) NOT NULL,
    target_revision_no INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'applied', 'failed', 'closed', 'cancelled')),
    reason_code VARCHAR(40),
    summary TEXT,
    submitted_by VARCHAR(60),
    submitted_at DATETIME,
    approved_by VARCHAR(60),
    approved_at DATETIME,
    applied_at DATETIME,
    applied_revision_no INTEGER,
    fail_reason VARCHAR(200),
    change_set_id VARCHAR(40),
    external_ref_no VARCHAR(64),
    external_status VARCHAR(20) CHECK (external_status IN ('requested', 'accepted', 'completed', 'rejected', 'expired')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 变更申请行: 变更申请明细（一行 = 目标对象的一个字段变更）
CREATE TABLE IF NOT EXISTS change_request_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    change_request_id INTEGER NOT NULL,
    line_key VARCHAR(64),
    field_name VARCHAR(60) NOT NULL,
    old_value TEXT,
    new_value TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 变更订阅: 变更订阅配置，支持用户订阅特定对象类型的变更事件
CREATE TABLE IF NOT EXISTS change_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    object_type VARCHAR(200) NOT NULL,
    event_types TEXT,
    channel VARCHAR(200) NOT NULL DEFAULT 'in_app',
    filter_condition TEXT,
    webhook_url VARCHAR(200),
    webhook_secret VARCHAR(200),
    connection_id INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN ('1', '0')),
    action_required INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT 'NOW()',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (connection_id) REFERENCES integration_connection(id)
)

-- 平台售后单镜像: 平台售后单只读镜像与内部退货/换货/退款引用，执行委托全渠道售后
CREATE TABLE IF NOT EXISTS channel_after_sales (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL,
    external_after_sale_no VARCHAR(64) NOT NULL,
    sales_order_id INTEGER,
    external_order_no VARCHAR(64) NOT NULL,
    after_sale_type VARCHAR(20) NOT NULL CHECK (after_sale_type IN ('refund_only', 'return_refund', 'exchange', 'reship')),
    status VARCHAR(16) NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'processing', 'approved', 'returning', 'refunding', 'completed', 'rejected', 'closed')),
    external_status VARCHAR(64),
    reason_code VARCHAR(32),
    reason_text VARCHAR(200),
    applied_amount REAL,
    actual_refund_amount REAL,
    items_mapping TEXT,
    platform_deadline_at DATETIME,
    arbitration_status VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (arbitration_status IN ('none', 'buyer_requested', 'platform_intervened', 'decided')),
    internal_return_order_id INTEGER,
    internal_exchange_order_id INTEGER,
    linked_case_id INTEGER,
    linked_return_order_id INTEGER,
    refund_request_ref VARCHAR(128),
    logistics_intercept_status VARCHAR(16) NOT NULL DEFAULT 'none' CHECK (logistics_intercept_status IN ('none', 'requested', 'succeeded', 'failed')),
    return_tracking_no VARCHAR(64),
    return_shipped_at DATETIME,
    return_received_at DATETIME,
    platform_evidence_refs TEXT,
    raw_payload_ref INTEGER,
    last_synced_at DATETIME,
    remark VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id),
    FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (internal_return_order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (internal_exchange_order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (linked_case_id) REFERENCES cases(id),
    FOREIGN KEY (linked_return_order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (raw_payload_ref) REFERENCES channel_order_raws(id)
)

-- 渠道入站事件: 平台推送/回调收件箱（去重与信封证据；不直接建单）
CREATE TABLE IF NOT EXISTS channel_inbound_events (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL,
    event_type VARCHAR(32) NOT NULL CHECK (event_type IN ('order_push', 'order_update', 'order_cancel_push', 'after_sale_push', 'refund_push', 'waybill_push', 'shipment_push', 'platform_message', 'auth_event')),
    external_event_id VARCHAR(128) NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    payload TEXT NOT NULL,
    occurred_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'processing', 'processed', 'failed', 'ignored')),
    retry_count INTEGER NOT NULL DEFAULT 0,
    error_message VARCHAR(500),
    received_at DATETIME NOT NULL,
    processed_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
)

-- 渠道货品映射: 内部 SKU 与平台 SKU 映射、价格/库存同步模式与回执镜像
CREATE TABLE IF NOT EXISTS channel_listings (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER,
    external_spu_id VARCHAR(64),
    external_sku_id VARCHAR(64) NOT NULL,
    platform_title VARCHAR(200),
    platform_price REAL,
    platform_category_ref VARCHAR(128),
    platform_images TEXT,
    publish_status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (publish_status IN ('draft', 'listed', 'delisted', 'rejected', 'blocked')),
    mapping_status VARCHAR(16) NOT NULL DEFAULT 'mapped' CHECK (mapping_status IN ('mapped', 'conflict', 'disabled')),
    price_sync_mode VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (price_sync_mode IN ('manual', 'follow_rate_table', 'ratio')),
    price_ratio REAL,
    stock_sync_mode VARCHAR(20) NOT NULL DEFAULT 'shared_atp' CHECK (stock_sync_mode IN ('shared_atp', 'manual', 'fixed_virtual')),
    virtual_stock_qty REAL NOT NULL DEFAULT 0,
    fixed_virtual_approval_id INTEGER,
    is_stock_sync_enabled INTEGER NOT NULL DEFAULT 1,
    safety_stock_buffer REAL NOT NULL DEFAULT 0,
    off_shelf_threshold REAL,
    sync_status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('pending', 'synced', 'failed', 'blocked')),
    last_synced_price REAL,
    last_synced_qty REAL,
    last_sync_at DATETIME,
    last_error VARCHAR(500),
    remark VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 渠道订单扩展: 销售单的渠道镜像扩展（平台状态/买家留言/承诺时限/平台费用/发票与密文引用），不存数量账
CREATE TABLE IF NOT EXISTS channel_order_exts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sales_order_id INTEGER NOT NULL,
    shop_id INTEGER NOT NULL,
    external_order_no VARCHAR(64) NOT NULL,
    raw_order_id INTEGER,
    external_status VARCHAR(64),
    external_status_updated_at DATETIME,
    buyer_id VARCHAR(64),
    buyer_nickname VARCHAR(100),
    buyer_message VARCHAR(500),
    seller_flag VARCHAR(32),
    remark VARCHAR(500),
    promised_ship_at DATETIME,
    is_pre_sale INTEGER NOT NULL DEFAULT 0,
    pre_sale_ship_at DATETIME,
    ship_deadline_at DATETIME,
    platform_discount_amount REAL,
    platform_commission_amount REAL,
    platform_fee_summary TEXT,
    invoice_info TEXT,
    address_cipher_ref VARCHAR(255),
    receiver_name_mask VARCHAR(50),
    receiver_phone_mask VARCHAR(32),
    receiver_address_mask VARCHAR(255),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
)

-- 渠道原始单: 平台原始订单/退款单 staging 与证据（按 raw_payload_version 追加，旧版本只读）
CREATE TABLE IF NOT EXISTS channel_order_raws (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL,
    raw_type VARCHAR(16) NOT NULL DEFAULT 'order' CHECK (raw_type IN ('order', 'refund')),
    external_order_no VARCHAR(64) NOT NULL,
    external_status VARCHAR(64),
    raw_payload TEXT NOT NULL,
    raw_payload_hash VARCHAR(64) NOT NULL,
    raw_payload_version INTEGER NOT NULL DEFAULT 1,
    parse_status VARCHAR(16) NOT NULL DEFAULT 'received' CHECK (parse_status IN ('received', 'parsed', 'mapped', 'rejected', 'ignored', 'superseded')),
    sales_order_id INTEGER,
    error_code VARCHAR(64),
    error_message VARCHAR(500),
    retry_count INTEGER NOT NULL DEFAULT 0,
    fetch_batch_no VARCHAR(64),
    fetched_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
)

-- 平台结算账单: 平台结算单/对账单导入、匹配与财务确认（确认后只读，不生成凭证）
CREATE TABLE IF NOT EXISTS channel_settlement_bills (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id INTEGER NOT NULL,
    bill_no VARCHAR(64) NOT NULL,
    bill_type VARCHAR(20) NOT NULL DEFAULT 'settlement' CHECK (bill_type IN ('settlement', 'commission', 'promotion', 'refund', 'other')),
    period_start DATETIME,
    period_end DATETIME,
    currency_code VARCHAR(8) NOT NULL DEFAULT 'CNY',
    total_amount REAL NOT NULL DEFAULT 0,
    fee_amount REAL,
    refund_amount REAL,
    subsidy_amount REAL,
    source_file_ref VARCHAR(255),
    source_file_hash VARCHAR(64),
    import_batch_no VARCHAR(64) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'imported' CHECK (status IN ('imported', 'matching', 'matched', 'difference', 'confirmed')),
    line_count INTEGER NOT NULL DEFAULT 0,
    difference_count INTEGER NOT NULL DEFAULT 0,
    matched_at DATETIME,
    confirmed_at DATETIME,
    remark VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
)

-- 平台结算账单行: 平台账单明细行与内部订单/SKU/售后的匹配结果（只读）
CREATE TABLE IF NOT EXISTS channel_settlement_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bill_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type VARCHAR(24) NOT NULL CHECK (line_type IN ('order_income', 'commission', 'promotion_fee', 'slot_fee', 'shipping_insurance', 'influencer_commission', 'subsidy', 'technical_service_fee', 'refund', 'other')),
    external_order_no VARCHAR(64),
    external_after_sale_no VARCHAR(64),
    external_sku_id VARCHAR(64),
    qty REAL,
    amount REAL NOT NULL,
    occurred_at DATETIME,
    sales_order_id INTEGER,
    sales_order_line_id INTEGER,
    item_id INTEGER,
    match_status VARCHAR(16) NOT NULL DEFAULT 'unmatched' CHECK (match_status IN ('unmatched', 'matched', 'difference', 'ignored')),
    diff_reason VARCHAR(200),
    task_id VARCHAR(40),
    raw_json TEXT,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (bill_id) REFERENCES channel_settlement_bills(id),
    FOREIGN KEY (sales_order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (sales_order_line_id) REFERENCES sales_order_lines(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (task_id) REFERENCES tasks(id)
)

-- 渠道店铺: 平台店铺接入、授权凭据引用、状态映射与同步配置
CREATE TABLE IF NOT EXISTS channel_shops (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_code VARCHAR(32) NOT NULL CHECK (channel_code IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
    shop_name VARCHAR(100) NOT NULL,
    external_shop_id VARCHAR(64) NOT NULL,
    auth_type VARCHAR(20) NOT NULL DEFAULT 'self_developed' CHECK (auth_type IN ('self_developed', 'isv')),
    connection_id INTEGER,
    token_expires_at DATETIME,
    token_refreshed_at DATETIME,
    auth_token_ref VARCHAR(255),
    default_location_id INTEGER,
    default_return_location_id INTEGER,
    return_address_id INTEGER,
    waybill_account_ref VARCHAR(128),
    settlement_account_ref VARCHAR(128),
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'expired', 'disabled')),
    status_mapping TEXT,
    sync_config TEXT,
    remark VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (default_location_id) REFERENCES locations(id),
    FOREIGN KEY (default_return_location_id) REFERENCES locations(id),
    FOREIGN KEY (return_address_id) REFERENCES addresses(id),
    FOREIGN KEY (connection_id) REFERENCES integration_connection(id)
)

-- 用工分类复核: 外部人员用工法律定性复核记录（触发原因、结论、复核人与证据）
CREATE TABLE IF NOT EXISTS classification_reviews (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_no VARCHAR(64) NOT NULL,
    external_worker_id INTEGER NOT NULL,
    trigger_type VARCHAR(24) NOT NULL DEFAULT 'new_engagement' CHECK (trigger_type IN ('new_engagement', 'renewal', 'condition_change', 'random_audit', 'complaint', 'regulatory')),
    review_date DATETIME NOT NULL,
    reviewer_party_id INTEGER NOT NULL,
    result VARCHAR(16) NOT NULL CHECK (result IN ('contractor', 'employee_like', 'undetermined')),
    evidence_ref VARCHAR(512),
    conclusion TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, review_no)
)

-- 分级方案: 评估结果分级方案：分值分档 / 累计占比 / 矩阵象限
CREATE TABLE IF NOT EXISTS classification_schemes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    strategy VARCHAR(30) NOT NULL CHECK (strategy IN ('score_band', 'cumulative_share', 'matrix')),
    rules TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 跨实例身份别名: 外部身份 / 合并别名到本地 uid 的解析表（单跳，禁止链式）
CREATE TABLE IF NOT EXISTS collab_identity_alias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_type VARCHAR(20) NOT NULL CHECK (alias_type IN ('uid_alias', 'external_ref')),
    scope VARCHAR(64) NOT NULL DEFAULT 'local',
    alias_value VARCHAR(200) NOT NULL,
    alias_normalized VARCHAR(200) NOT NULL,
    uid VARCHAR(40),
    object_type VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    reason VARCHAR(200),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 跨实例入站暂存: 连接策略 action=hold 时暂存的入站原始报文（人工重放/丢弃/过期）
CREATE TABLE IF NOT EXISTS collab_inbound_hold (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id INTEGER,
    peer_message_id VARCHAR(128),
    uid VARCHAR(40),
    object_type VARCHAR(64),
    doc_version INTEGER DEFAULT 0,
    payload TEXT,
    payload_hash VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'holding' CHECK (status IN ('holding', 'replayed', 'discarded', 'expired')),
    reason VARCHAR(200),
    received_at DATETIME,
    expires_at DATETIME,
    replayed_at DATETIME,
    last_error TEXT,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 合规定义: 合规类型码表：背景调查 / 职业健康危害因素 / 安全作业许可
CREATE TABLE IF NOT EXISTS compliance_defs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    compliance_type VARCHAR(16) NOT NULL CHECK (compliance_type IN ('background', 'health_factor', 'permit')),
    default_validity_months INTEGER,
    is_evidence_required INTEGER DEFAULT 0,
    is_legally_required INTEGER DEFAULT 0,
    status VARCHAR(16) DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(512),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 合规要求: 合规要求（按作用域挂载，可随时间变化）
CREATE TABLE IF NOT EXISTS compliance_requirements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    compliance_code VARCHAR(64) NOT NULL,
    scope_type VARCHAR(16) NOT NULL CHECK (scope_type IN ('position', 'assignment', 'org_unit', 'site', 'project')),
    scope_id INTEGER NOT NULL,
    is_mandatory INTEGER DEFAULT 1,
    is_restriction_allowed INTEGER DEFAULT 0,
    is_conditional_allowed INTEGER DEFAULT 1,
    is_valid_required INTEGER DEFAULT 1,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    effective_sequence INTEGER DEFAULT 1,
    reason_code VARCHAR(32),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 调休台账: 调休额度流水（只追加；正负号表达方向；状态读时派生）
CREATE TABLE IF NOT EXISTS comp_time_ledgers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    event_type VARCHAR(16) NOT NULL CHECK (event_type IN ('EARN', 'USE', 'EXPIRE', 'ADJUST', 'REVERSE')),
    minutes INTEGER NOT NULL,
    effective_date DATETIME NOT NULL,
    expire_date DATETIME,
    source_type VARCHAR(16) NOT NULL CHECK (source_type IN ('OVERTIME', 'REQUEST', 'JOB', 'MANUAL')),
    source_id INTEGER NOT NULL,
    remark VARCHAR(200),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 配置实例: 配置实例头（模型版本 / 状态 / hash / 求解上下文）
CREATE TABLE IF NOT EXISTS configurations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_item_id INTEGER NOT NULL,
    structure_id INTEGER NOT NULL,
    project_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'solved', 'invalid', 'frozen', 'superseded')),
    config_hash VARCHAR(64),
    revision INTEGER NOT NULL DEFAULT 1,
    reused_from_id INTEGER,
    match_policy_used VARCHAR(200) NOT NULL DEFAULT 'no' CHECK (match_policy_used IN ('no', 'one_time_standard', 'one_time_user_defined')),
    source_level VARCHAR(200) NOT NULL DEFAULT 'L2' CHECK (source_level IN ('L0', 'L1', 'L2', 'L3')),
    context_json TEXT,
    validation_result_json TEXT,
    solved_at DATETIME,
    frozen_at DATETIME,
    variant_item_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (model_item_id) REFERENCES items(id),
    FOREIGN KEY (structure_id) REFERENCES item_structures(id),
    FOREIGN KEY (reused_from_id) REFERENCES configurations(id),
    FOREIGN KEY (variant_item_id) REFERENCES items(id)
)

-- 配置组件: 一次配置展开出的组件（键 / 来源行 / 用量 / 来源规则）
CREATE TABLE IF NOT EXISTS configuration_components (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    configuration_id INTEGER NOT NULL,
    component_key VARCHAR(80) NOT NULL,
    structure_line_id INTEGER NOT NULL,
    component_item_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    uom_code VARCHAR(20) NOT NULL,
    parent_component_key VARCHAR(80),
    selection_source VARCHAR(200) NOT NULL DEFAULT 'auto' CHECK (selection_source IN ('auto', 'user', 'rule')),
    source_rule_id INTEGER,
    child_configuration_id INTEGER,
    substitute_for_key VARCHAR(80),
    seq INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (configuration_id) REFERENCES configurations(id),
    FOREIGN KEY (structure_line_id) REFERENCES item_structure_lines(id),
    FOREIGN KEY (component_item_id) REFERENCES items(id),
    FOREIGN KEY (source_rule_id) REFERENCES config_rules(id),
    FOREIGN KEY (child_configuration_id) REFERENCES configurations(id)
)

-- 配置特征值: 一次配置求解的特征取值（按属性定义的数据类型填充对应值列）
CREATE TABLE IF NOT EXISTS configuration_values (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    configuration_id INTEGER NOT NULL,
    attribute_code VARCHAR(60) NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    value_text VARCHAR(255),
    value_number REAL,
    value_boolean INTEGER,
    source VARCHAR(200) NOT NULL DEFAULT 'user' CHECK (source IN ('user', 'default', 'rule', 'derived')),
    source_rule_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (configuration_id) REFERENCES configurations(id),
    FOREIGN KEY (source_rule_id) REFERENCES config_rules(id)
)

-- 配置规则: 模型版本的配置规则头（类型 / 严重度 / 优先级 / 解释文案）
CREATE TABLE IF NOT EXISTS config_rules (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    structure_id INTEGER NOT NULL,
    code VARCHAR(40),
    rule_type VARCHAR(200) NOT NULL CHECK (rule_type IN ('require', 'bind', 'exclude', 'negate', 'default', 'condition')),
    severity VARCHAR(200) NOT NULL DEFAULT 'blocking' CHECK (severity IN ('blocking', 'warning')),
    priority INTEGER NOT NULL DEFAULT 100,
    message VARCHAR(255) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (structure_id) REFERENCES item_structures(id)
)

-- 配置规则条件项: 规则的条件项（if / then，目标 + 算子 + 取值）
CREATE TABLE IF NOT EXISTS config_rule_terms (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    clause VARCHAR(200) NOT NULL CHECK (clause IN ('if', 'then')),
    target_type VARCHAR(200) NOT NULL CHECK (target_type IN ('structure_line', 'option_class', 'characteristic')),
    target_line_id INTEGER,
    target_class_item_id INTEGER,
    attribute_code VARCHAR(60),
    operator VARCHAR(200) NOT NULL CHECK (operator IN ('selected', 'not_selected', 'equals', 'not_equals', 'in', 'qty_ge', 'qty_le', 'qty_between', 'enabled', 'disabled')),
    value_text VARCHAR(255),
    value_number REAL,
    value_number_to REAL,
    value_list TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (rule_id) REFERENCES config_rules(id),
    FOREIGN KEY (target_line_id) REFERENCES item_structure_lines(id),
    FOREIGN KEY (target_class_item_id) REFERENCES items(id)
)

-- 供应商寄售消耗: 供应商寄售消耗（事件级；确认时转移所有权并快照价格）
CREATE TABLE IF NOT EXISTS consignment_consumptions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consumption_no VARCHAR(30) NOT NULL,
    org_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    consumption_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'reversed')),
    source_doc_type VARCHAR(40),
    source_doc_id INTEGER,
    idempotency_key VARCHAR(120) NOT NULL,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id)
)

-- 供应商寄售消耗行: 供应商寄售消耗行（数量 / 库存定位 / 目标 / 价格快照）
CREATE TABLE IF NOT EXISTS consignment_consumption_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consignment_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    lot_no VARCHAR(60),
    serial_no VARCHAR(60),
    location_id INTEGER NOT NULL,
    target_type VARCHAR(30) NOT NULL,
    target_ref_id INTEGER,
    unit_price REAL NOT NULL DEFAULT 0,
    price_source VARCHAR(20),
    price_ref_id INTEGER,
    amount REAL NOT NULL DEFAULT 0,
    transaction_out_id INTEGER,
    transaction_in_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (consignment_id) REFERENCES consignment_consumptions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 供应商寄售结算: 供应商寄售结算单（期间级；兼作消耗建议 / 发票唯一锚点）
CREATE TABLE IF NOT EXISTS consignment_settlements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    settlement_no VARCHAR(30) NOT NULL,
    org_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    currency_id INTEGER,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    frequency VARCHAR(20) NOT NULL DEFAULT 'monthly',
    total_qty REAL NOT NULL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'issued', 'closed', 'reversed')),
    issued_at DATETIME,
    supplier_confirmed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id)
)

-- 供应商寄售结算行: 供应商寄售结算行（引用消耗行，1:1；不复制数量与金额）
CREATE TABLE IF NOT EXISTS consignment_settlement_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    settlement_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    consumption_line_id INTEGER NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (settlement_id) REFERENCES consignment_settlements(id),
    FOREIGN KEY (consumption_line_id) REFERENCES consignment_consumption_lines(id)
)

-- 联系人: 客商联系人档案（客户 / 供应商共用）
CREATE TABLE IF NOT EXISTS contacts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_no VARCHAR(32) NOT NULL,
    party_relation_id INTEGER NOT NULL,
    party_id INTEGER,
    name VARCHAR(100) NOT NULL,
    title VARCHAR(100),
    department VARCHAR(100),
    decision_role VARCHAR(20) CHECK (decision_role IN ('economic', 'technical', 'user', 'coach')),
    is_primary INTEGER NOT NULL DEFAULT 0,
    mobile VARCHAR(32),
    email VARCHAR(200),
    owner_user_id INTEGER,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, contact_no),
    FOREIGN KEY (party_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 容器类型: 物理容器规格模板（类别 / 尺寸 / 自重 / 承重 / 容积）
CREATE TABLE IF NOT EXISTS container_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    category VARCHAR(200) NOT NULL DEFAULT 'carton' CHECK (category IN ('pallet', 'carton', 'bin', 'container', 'other')),
    length REAL,
    width REAL,
    height REAL,
    dimension_uom_id INTEGER,
    tare_weight REAL,
    weight_uom_id INTEGER,
    max_weight REAL,
    volume REAL,
    volume_uom_id INTEGER,
    stackable INTEGER NOT NULL DEFAULT 1,
    is_reusable INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 战略合同: 战略合同主档（文本 / 条款 / 版本 / 签署 / 归档）
CREATE TABLE IF NOT EXISTS contracts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no VARCHAR(40) NOT NULL,
    title VARCHAR(240) NOT NULL,
    contract_type_id INTEGER NOT NULL,
    counterparty_type VARCHAR(20) NOT NULL,
    customer_id INTEGER,
    supplier_id INTEGER,
    counterparty_name VARCHAR(200),
    org_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    currency_id INTEGER NOT NULL,
    amount REAL DEFAULT 0,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(24) NOT NULL DEFAULT 'draft',
    current_version_id INTEGER,
    source_template_version_id INTEGER,
    previous_contract_id INTEGER,
    source_system VARCHAR(40),
    external_ref VARCHAR(80),
    is_signature_required INTEGER NOT NULL DEFAULT 1,
    archived_at DATETIME,
    terminated_at DATETIME,
    terminated_reason VARCHAR(400),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_type_id) REFERENCES contract_types(id),
    FOREIGN KEY (customer_id) REFERENCES parties(id),
    FOREIGN KEY (supplier_id) REFERENCES parties(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (owner_id) REFERENCES users(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 合同条款: 合同条款库（按 clause_code + version_no 版本化）
CREATE TABLE IF NOT EXISTS contract_clauses (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clause_code VARCHAR(40) NOT NULL,
    title VARCHAR(200) NOT NULL,
    category_code VARCHAR(40),
    body_text TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    is_mandatory INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 合同条款规则: 合同条款触发规则（租户级：平台种子 tenant 0 + 租户覆盖 tenant N）
CREATE TABLE IF NOT EXISTS contract_clause_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_key TEXT NOT NULL,
    contract_type_id INTEGER,
    when_json TEXT NOT NULL,
    required_clause_codes_json TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'draft')),
    version TEXT,
    effective_from DATETIME,
    effective_to DATETIME,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (contract_type_id) REFERENCES contract_types(id)
)

-- 合同条款快照: 合同版本内条款快照（发布时复制，只读）
CREATE TABLE IF NOT EXISTS contract_clause_snapshots (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    clause_id INTEGER NOT NULL,
    clause_code VARCHAR(40) NOT NULL,
    clause_version_no INTEGER NOT NULL,
    title VARCHAR(200) NOT NULL,
    body_text TEXT NOT NULL,
    is_mandatory INTEGER NOT NULL DEFAULT 0,
    deviation_level VARCHAR(12) NOT NULL DEFAULT 'none',
    text_hash VARCHAR(64) NOT NULL,
    accepted_by INTEGER,
    accepted_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (version_id) REFERENCES contract_versions(id),
    FOREIGN KEY (clause_id) REFERENCES contract_clauses(id)
)

-- 合同运营关联: 战略合同与运营对象的挂接关系
CREATE TABLE IF NOT EXISTS contract_links (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    target_bo VARCHAR(40) NOT NULL,
    target_id INTEGER NOT NULL,
    link_role VARCHAR(24) NOT NULL DEFAULT 'execution',
    synced_version_id INTEGER,
    sync_status VARCHAR(20) NOT NULL DEFAULT 'pending',
    sync_error VARCHAR(400),
    sync_attempts INTEGER NOT NULL DEFAULT 0,
    last_synced_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id),
    FOREIGN KEY (synced_version_id) REFERENCES contract_versions(id)
)

-- 合同义务: 战略合同义务/里程碑（P2，按类型开关）
CREATE TABLE IF NOT EXISTS contract_obligations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    obligation_type VARCHAR(24) NOT NULL,
    title VARCHAR(240) NOT NULL,
    due_date DATETIME NOT NULL,
    amount REAL,
    responsible_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    source_snapshot_id INTEGER,
    completed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id),
    FOREIGN KEY (source_snapshot_id) REFERENCES contract_clause_snapshots(id)
)

-- 合同修订: 战略合同修订单（四类分流）
CREATE TABLE IF NOT EXISTS contract_revisions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    revision_type VARCHAR(24) NOT NULL,
    from_version_id INTEGER,
    to_version_id INTEGER,
    payload_json TEXT,
    reason VARCHAR(400) NOT NULL,
    effective_date DATETIME NOT NULL,
    requested_by INTEGER NOT NULL,
    approved_by INTEGER,
    approved_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    applied_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id)
)

-- 合同模板: 战略合同模板头（版本见 contract_template_version）
CREATE TABLE IF NOT EXISTS contract_templates (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    contract_type_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    current_version_id INTEGER,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (contract_type_id) REFERENCES contract_types(id)
)

-- 模板条款: 合同模板版本包含的条款（引用条款库的指定版本）
CREATE TABLE IF NOT EXISTS contract_template_clauses (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_version_id INTEGER NOT NULL,
    clause_id INTEGER NOT NULL,
    clause_version_no INTEGER,
    is_required INTEGER NOT NULL DEFAULT 0,
    sort_no INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (template_version_id) REFERENCES contract_template_versions(id),
    FOREIGN KEY (clause_id) REFERENCES contract_clauses(id)
)

-- 合同模板版本: 战略合同模板版本（正文附件 + 条款清单）
CREATE TABLE IF NOT EXISTS contract_template_versions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    attachment_id INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    published_at DATETIME,
    published_by INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (template_id) REFERENCES contract_templates(id),
    FOREIGN KEY (attachment_id) REFERENCES attachments(id)
)

-- 战略合同类型: 战略合同类型（配置对象）：承载释放/签署/续约/义务等行为默认值，创建合同时下沉。
CREATE TABLE IF NOT EXISTS contract_types (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    category VARCHAR(20) NOT NULL DEFAULT 'sales',
    is_allow_release INTEGER NOT NULL DEFAULT 0,
    is_signature_required INTEGER NOT NULL DEFAULT 1,
    default_template_id INTEGER,
    approval_route_id INTEGER,
    number_sequence_id INTEGER,
    required_clause_codes TEXT DEFAULT '[]',
    renewal_remind_days INTEGER NOT NULL DEFAULT 60,
    is_auto_renew INTEGER NOT NULL DEFAULT 0,
    renewal_term_months INTEGER DEFAULT 12,
    is_obligation_enabled INTEGER NOT NULL DEFAULT 0,
    retention_years INTEGER NOT NULL DEFAULT 10,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 合同版本: 战略合同版本（发布后不可变）
CREATE TABLE IF NOT EXISTS contract_versions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    revision_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    main_attachment_id INTEGER NOT NULL,
    content_hash VARCHAR(64) NOT NULL,
    rule_snapshot TEXT,
    change_summary VARCHAR(400),
    published_at DATETIME,
    published_by INTEGER,
    signed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES contracts(id),
    FOREIGN KEY (main_attachment_id) REFERENCES attachments(id)
)

-- 控制参数定义: 控制参数定义（参数名字典，含值类型与兜底默认值）
CREATE TABLE IF NOT EXISTS control_parameter_defs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(60) NOT NULL,
    name VARCHAR(100) NOT NULL,
    domain VARCHAR(200) NOT NULL DEFAULT 'sales' CHECK (domain IN ('sales', 'procurement', 'inventory', 'tolerance', 'platform', 'demand', 'billing', 'document', 'hcm', 'finance')),
    value_type VARCHAR(200) NOT NULL DEFAULT 'string' CHECK (value_type IN ('bool', 'enum', 'int', 'decimal', 'number', 'string', 'ref')),
    enum_type_id VARCHAR(200),
    target_bo VARCHAR(60),
    tolerance_direction VARCHAR(20) CHECK (tolerance_direction IN ('over', 'under', 'both')),
    tolerance_basis VARCHAR(20) CHECK (tolerance_basis IN ('percent', 'absolute')),
    default_value TEXT,
    description TEXT,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (enum_type_id) REFERENCES enum_types(id)
)

-- 控制参数取值: 控制参数取值（按组织 / 单据类型 / 行类型 / 物料组的维度组合给出参数值）
CREATE TABLE IF NOT EXISTS control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER NOT NULL,
    org_id INTEGER,
    document_type_id INTEGER,
    line_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER NOT NULL DEFAULT 100,
    value TEXT NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'draft')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (control_parameter_id) REFERENCES control_parameter_defs(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id)
)

-- 外派成本分摊: 外派成本承担方与分摊比例（只存 host 比例，home = 100 − host；SS6）
CREATE TABLE IF NOT EXISTS cost_allocations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    global_assignment_id INTEGER NOT NULL,
    cost_bearer VARCHAR(16) NOT NULL DEFAULT 'home' CHECK (cost_bearer IN ('home', 'host', 'shared')),
    host_share_pct REAL,
    home_cost_center_id INTEGER,
    host_cost_center_id INTEGER,
    settlement_currency VARCHAR(3),
    settlement_cycle VARCHAR(16),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 销售线索: 销售线索（未转化的潜在客户）
CREATE TABLE IF NOT EXISTS crm_leads (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_no VARCHAR(32) NOT NULL,
    name VARCHAR(200) NOT NULL,
    contact_name VARCHAR(100),
    mobile VARCHAR(32),
    email VARCHAR(200),
    source VARCHAR(20) NOT NULL CHECK (source IN ('web', 'phone', 'referral', 'exhibition', 'partner', 'advertisement', 'other')),
    industry VARCHAR(100),
    region VARCHAR(100),
    estimated_amount REAL,
    currency_id INTEGER,
    owner_user_id INTEGER,
    pool_status VARCHAR(20) NOT NULL DEFAULT 'private' CHECK (pool_status IN ('private', 'public')),
    next_follow_at DATETIME,
    last_activity_at DATETIME,
    converted_account_id INTEGER,
    converted_contact_id INTEGER,
    converted_opportunity_id INTEGER,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'new',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, lead_no),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (converted_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (converted_contact_id) REFERENCES contacts(id),
    FOREIGN KEY (converted_opportunity_id) REFERENCES crm_opportunities(id)
)

-- 商机: 销售商机
CREATE TABLE IF NOT EXISTS crm_opportunities (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opp_no VARCHAR(32) NOT NULL,
    name VARCHAR(200) NOT NULL,
    account_id INTEGER NOT NULL,
    primary_contact_id INTEGER,
    stage VARCHAR(20) NOT NULL DEFAULT 'qualify',
    amount REAL,
    currency_id INTEGER,
    probability INTEGER,
    expected_close_date DATETIME,
    actual_close_date DATETIME,
    source_lead_id INTEGER,
    owner_user_id INTEGER NOT NULL,
    org_id INTEGER,
    sales_org_id INTEGER,
    salesperson_id INTEGER,
    competitor VARCHAR(200),
    win_reason TEXT,
    loss_reason TEXT,
    forecast_category VARCHAR(20) CHECK (forecast_category IN ('pipeline', 'best_case', 'commit', 'omitted')),
    close_reason TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'open',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, opp_no),
    FOREIGN KEY (account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (primary_contact_id) REFERENCES contacts(id),
    FOREIGN KEY (source_lead_id) REFERENCES crm_leads(id),
    FOREIGN KEY (owner_user_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id)
)

-- 商机行: 商机产品/服务明细行
CREATE TABLE IF NOT EXISTS crm_opportunity_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    product_id INTEGER,
    item_name_text VARCHAR(200),
    quantity REAL NOT NULL,
    uom_id INTEGER,
    unit_price REAL NOT NULL,
    discount_rate REAL DEFAULT 0,
    amount REAL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (opportunity_id) REFERENCES crm_opportunities(id)
)

-- 客服工作台案例: 只读查询投影：客服工作台案例列表与详情（来源 cases + case_links + channel_after_sales + 客户脱敏）
CREATE VIEW IF NOT EXISTS cs_case_view AS SELECT
  b.id AS id,
  b.id AS case_id,
  b.case_no AS case_no,
  b.case_type_code AS case_type_code,
  b.domain AS domain,
  b.channel AS channel,
  b.status AS status,
  b.priority AS priority,
  b.shop_id AS shop_id,
  b.assignee AS assignee,
  b.first_response_due_at AS first_response_due_at,
  CASE WHEN b.first_response_due_at IS NOT NULL
        AND b.first_responded_at IS NULL
        AND b.status NOT IN ('resolved', 'closed', 'cancelled')
        AND datetime(b.first_response_due_at) < datetime('now')
       THEN 1 ELSE 0 END AS first_response_breached,
  b.due_at AS due_at,
  CASE WHEN b.due_at IS NOT NULL
        AND b.status NOT IN ('resolved', 'closed', 'cancelled')
        AND datetime(b.due_at) < datetime('now')
       THEN 1 ELSE 0 END AS due_breached,
  b.platform_deadline_at AS platform_deadline_at,
  CASE WHEN b.platform_deadline_at IS NOT NULL
        AND b.status NOT IN ('resolved', 'closed', 'cancelled')
        AND datetime(b.platform_deadline_at) < datetime('now')
       THEN 1 ELSE 0 END AS platform_deadline_breached,
  CASE WHEN (
        (b.first_response_due_at IS NOT NULL
         AND b.first_responded_at IS NULL
         AND datetime(b.first_response_due_at) < datetime('now'))
        OR (b.due_at IS NOT NULL
            AND datetime(b.due_at) < datetime('now'))
        OR (b.platform_deadline_at IS NOT NULL
            AND datetime(b.platform_deadline_at) < datetime('now'))
       )
       AND b.status NOT IN ('resolved', 'closed', 'cancelled')
       THEN 1 ELSE 0 END AS sla_breached,
  b.csat_score AS csat_score,
  b.customer_id AS customer_id,
  b.customer_name AS customer_name,
  b.order_no AS order_no,
  b.order_status AS order_status,
  b.after_sale_type AS after_sale_type,
  b.after_sale_status AS after_sale_status,
  b.arbitration_status AS arbitration_status,
  b.updated_at AS updated_at,
  b.after_sale_no AS after_sale_no,
  b.customer_phone_last4 AS customer_phone_last4,
  b.refund_ref AS refund_ref,
  b.org_id AS org_id,
  b.tenant_id AS tenant_id
FROM (
  SELECT
    k.id AS id,
    k.case_no AS case_no,
    k.case_type_code AS case_type_code,
    k.domain AS domain,
    k.channel AS channel,
    k.status AS status,
    k.severity AS priority,
    COALESCE(
      cas.shop_id,
      (SELECT coe.shop_id FROM channel_order_exts coe
       WHERE coe.tenant_id = k.tenant_id
         AND coe.sales_order_id = k.order_id
       ORDER BY coe.id LIMIT 1)
    ) AS shop_id,
    k.owner_user_id AS assignee,
    k.first_response_due_at AS first_response_due_at,
    k.first_responded_at AS first_responded_at,
    k.due_at AS due_at,
    k.csat_score AS csat_score,
    cas.platform_deadline_at AS platform_deadline_at,
    cas.after_sale_type AS after_sale_type,
    cas.status AS after_sale_status,
    COALESCE(cas.arbitration_status, 'none') AS arbitration_status,
    cas.external_after_sale_no AS after_sale_no,
    COALESCE(
      cas.refund_request_ref,
      (SELECT cl.object_id FROM case_links cl
       WHERE cl.tenant_id = k.tenant_id AND cl.case_id = k.id
         AND cl.relation = 'refund_record'
       ORDER BY cl.id LIMIT 1)
    ) AS refund_ref,
    COALESCE(so.customer_account_id, so.contact_party_id) AS customer_id,
    CASE
      WHEN COALESCE(NULLIF(trim(so.contact_name_text), ''),
                    NULLIF(trim(p.name), '')) IS NULL THEN NULL
      WHEN length(COALESCE(NULLIF(trim(so.contact_name_text), ''),
                           NULLIF(trim(p.name), ''))) <= 1 THEN '**'
      ELSE substr(COALESCE(NULLIF(trim(so.contact_name_text), ''),
                           NULLIF(trim(p.name), '')), 1, 1) || '**'
    END AS customer_name,
    COALESCE(so.order_no, k.source_doc_no) AS order_no,
    so.status AS order_status,
    CASE
      WHEN so.contact_phone_text IS NULL
           OR trim(so.contact_phone_text) = '' THEN NULL
      WHEN length(replace(replace(trim(so.contact_phone_text), ' ', ''), '-', '')) < 4
        THEN NULL
      ELSE substr(replace(replace(trim(so.contact_phone_text), ' ', ''), '-', ''), -4)
    END AS customer_phone_last4,
    k.org_id AS org_id,
    k.updated_at AS updated_at,
    k.tenant_id AS tenant_id
  FROM (
    SELECT
      c.id AS id,
      c.case_no AS case_no,
      c.case_type_code AS case_type_code,
      ct.domain AS domain,
      c.channel AS channel,
      c.status AS status,
      c.severity AS severity,
      c.owner_user_id AS owner_user_id,
      c.first_response_due_at AS first_response_due_at,
      c.first_responded_at AS first_responded_at,
      c.due_at AS due_at,
      c.csat_score AS csat_score,
      c.source_doc_no AS source_doc_no,
      c.org_id AS org_id,
      c.updated_at AS updated_at,
      c.tenant_id AS tenant_id,
      COALESCE(
        CASE WHEN c.source_object_type = 'sales_order'
             THEN NULLIF(CAST(c.source_object_id AS INTEGER), 0) END,
        (SELECT CAST(cl.object_id AS INTEGER) FROM case_links cl
         WHERE cl.tenant_id = c.tenant_id AND cl.case_id = c.id
           AND cl.relation = 'sales_order'
         ORDER BY cl.id LIMIT 1)
      ) AS order_id,
      (SELECT cas2.id FROM channel_after_sales cas2
       WHERE cas2.tenant_id = c.tenant_id
         AND (
           cas2.linked_case_id = c.id
           OR EXISTS (
             SELECT 1 FROM case_links cl2
             WHERE cl2.tenant_id = c.tenant_id AND cl2.case_id = c.id
               AND cl2.relation = 'channel_after_sale'
               AND cl2.object_id = CAST(cas2.id AS TEXT)
           )
           OR (
             c.source_object_type = 'sales_order'
             AND cas2.sales_order_id = NULLIF(CAST(c.source_object_id AS INTEGER), 0)
             AND c.external_ref IS NOT NULL
             AND cas2.external_after_sale_no = c.external_ref
           )
         )
       ORDER BY cas2.id DESC
       LIMIT 1) AS channel_after_sale_id
    FROM cases c
    LEFT JOIN case_types ct ON ct.id = c.case_type_id
  ) k
  LEFT JOIN sales_orders so ON so.id = k.order_id
  LEFT JOIN parties p ON p.id = so.contact_party_id
  LEFT JOIN channel_after_sales cas ON cas.id = k.channel_after_sale_id
) b


-- 累计用量: 累计用量——费率记录跨单据累计已用量（合同量用满失效）
CREATE TABLE IF NOT EXISTS cumulative_usages (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rate_record_id INTEGER NOT NULL,
    usage_group_id INTEGER,
    used_amount REAL NOT NULL DEFAULT 0,
    used_quantity REAL NOT NULL DEFAULT 0,
    used_documents INTEGER NOT NULL DEFAULT 0,
    last_used_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (rate_record_id) REFERENCES rate_records(id),
    FOREIGN KEY (usage_group_id) REFERENCES usage_groups(id)
)

-- 币种: 币种主数据（ISO 4217 字典；单据流金额字段的币种载体）
CREATE TABLE IF NOT EXISTS currencies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(3) NOT NULL,
    name VARCHAR(50) NOT NULL,
    name_en VARCHAR(64),
    decimal_places INTEGER NOT NULL DEFAULT 2,
    symbol VARCHAR(8),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 汇率: 汇率（单向存储：1 个源币种 = rate 个目标币种，自生效日起）
CREATE TABLE IF NOT EXISTS currency_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    currency_id INTEGER NOT NULL,
    to_currency_id INTEGER NOT NULL,
    rate_type VARCHAR(200) NOT NULL DEFAULT 'spot' CHECK (rate_type IN ('spot', 'corporate', 'user', 'fixed')),
    valid_from DATETIME NOT NULL,
    rate REAL NOT NULL,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (to_currency_id) REFERENCES currencies(id)
)

-- 客户档案: 客户档案（我方与某 party 的客户关系侧商务属性；挂在 party_relation(role='customer') 之上 1:1）
CREATE TABLE IF NOT EXISTS customer_accounts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    relation_id INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    tax_classification_id INTEGER,
    default_payment_term_id INTEGER,
    default_incoterm_code VARCHAR(10),
    default_rate_table_id INTEGER,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, relation_id),
    FOREIGN KEY (tax_classification_id) REFERENCES tax_classifications(id),
    FOREIGN KEY (default_payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (default_rate_table_id) REFERENCES rate_tables(id)
)

-- 客户寄售消耗单: 客户寄售消耗单（客户现场库存消耗确认 / 冲销）
CREATE TABLE IF NOT EXISTS customer_consignment_consumptions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consumption_no VARCHAR(40) NOT NULL,
    org_id INTEGER NOT NULL,
    customer_account_id INTEGER NOT NULL,
    site_id INTEGER NOT NULL,
    consumption_date DATETIME NOT NULL,
    period_start DATETIME,
    period_end DATETIME,
    source_type VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (source_type IN ('manual', 'delivery_match', 'import')),
    source_ref VARCHAR(120),
    idempotency_key VARCHAR(120),
    total_qty REAL NOT NULL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'reversed')),
    confirmed_at DATETIME,
    confirmed_by INTEGER,
    reversed_at DATETIME,
    reversed_by INTEGER,
    reverse_reason TEXT,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (site_id) REFERENCES customer_consignment_sites(id)
)

-- 客户寄售消耗行: 客户寄售消耗行（数量 / 批次 / 价格快照 / 金额）
CREATE TABLE IF NOT EXISTS customer_consignment_consumption_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    consumption_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    lot_no VARCHAR(60),
    batch_id INTEGER,
    unit_price REAL NOT NULL DEFAULT 0,
    price_source VARCHAR(20) CHECK (price_source IN ('rate_record', 'price_list', 'contract', 'manual')),
    price_ref_id INTEGER,
    amount REAL NOT NULL DEFAULT 0,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (consumption_id) REFERENCES customer_consignment_consumptions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 客户寄售地点: 客户寄售地点（客户现场库存位置映射；locations 表结构不变）
CREATE TABLE IF NOT EXISTS customer_consignment_sites (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    org_id INTEGER NOT NULL,
    customer_account_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN ('1', '0')),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 信用检查记录: 客户信用检查快照（只追加：规则命中、敞口明细、决策与执行模式）
CREATE TABLE IF NOT EXISTS customer_credit_check_logs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_no VARCHAR(64) NOT NULL,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    profile_id INTEGER,
    profile_scope VARCHAR(16) NOT NULL CHECK (profile_scope IN ('SALES_ORG', 'GLOBAL', 'NONE')),
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('sales_order', 'customer_invoice')),
    source_doc_id INTEGER NOT NULL,
    source_fingerprint VARCHAR(128) NOT NULL,
    check_stage VARCHAR(32) NOT NULL CHECK (check_stage IN ('order_submit', 'order_confirm', 'invoice_post', 'simulate')),
    as_of_date DATETIME NOT NULL,
    decision VARCHAR(24) NOT NULL CHECK (decision IN ('pass', 'warn', 'block', 'require_approval', 'released')),
    reason_code VARCHAR(40) CHECK (reason_code IN ('FROZEN', 'EXEMPT', 'NO_PROFILE', 'CREDIT_LIMIT_EXCEEDED', 'SINGLE_ORDER_LIMIT_EXCEEDED', 'OVERDUE_DAYS', 'CURRENCY_RATE_MISSING', 'RELEASED')),
    enforcement_mode VARCHAR(16) NOT NULL CHECK (enforcement_mode IN ('off', 'shadow', 'enforce')),
    is_action_allowed INTEGER NOT NULL,
    credit_currency_id INTEGER,
    credit_limit_snapshot REAL,
    tolerance_pct_snapshot REAL,
    effective_limit_base REAL,
    current_exposure_base REAL,
    projected_exposure_base REAL,
    projected_available_credit_base REAL,
    doc_amount_base REAL,
    overdue_days_max REAL,
    overdue_amount_base REAL,
    rule_results_json TEXT NOT NULL,
    exposure_detail_json TEXT NOT NULL,
    release_request_id INTEGER,
    operator_id INTEGER,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, check_no),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (profile_id) REFERENCES customer_credit_profiles(id)
)

-- 客户信用档案: 客户信用档案（额度 / 币种 / 容忍度 / 单笔限额 / 逾期阈值 / 控制强度 / 信用状态 / 作用域）
CREATE TABLE IF NOT EXISTS customer_credit_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    scope_key VARCHAR(64) NOT NULL,
    credit_status VARCHAR(20) NOT NULL DEFAULT 'normal' CHECK (credit_status IN ('normal', 'frozen', 'exempt')),
    credit_currency_id INTEGER NOT NULL,
    credit_limit REAL NOT NULL DEFAULT 0,
    tolerance_pct REAL NOT NULL DEFAULT 0,
    single_order_limit REAL,
    overdue_days_threshold REAL,
    control_strength VARCHAR(20) NOT NULL DEFAULT 'block' CHECK (control_strength IN ('warn', 'special_approval', 'block')),
    description TEXT,
    next_review_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (credit_currency_id) REFERENCES currencies(id)
)

-- 客户信用特批: 客户信用特批申请（超限例外放行、审批任务回写、一次性消费）
CREATE TABLE IF NOT EXISTS customer_credit_release_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no VARCHAR(64) NOT NULL,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('sales_order', 'customer_invoice')),
    source_doc_id INTEGER NOT NULL,
    source_fingerprint VARCHAR(128) NOT NULL,
    check_log_id INTEGER NOT NULL,
    requested_amount_base REAL,
    projected_exposure_base REAL,
    reason TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'cancelled', 'consumed')),
    approval_task_id VARCHAR(64),
    approver_id INTEGER,
    approved_at DATETIME,
    reject_reason TEXT,
    valid_until DATETIME,
    consumed_at DATETIME,
    consumed_by_action VARCHAR(32) CHECK (consumed_by_action IN ('order_confirm', 'invoice_post')),
    snapshot_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, request_no),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (check_log_id) REFERENCES customer_credit_check_logs(id)
)

-- 销售发票: 销售发票头（行见 customer_invoice_line，期次见 customer_invoice_schedule）
CREATE TABLE IF NOT EXISTS customer_invoices (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL,
    document_category VARCHAR(20) NOT NULL DEFAULT 'invoice' CHECK (document_category IN ('invoice', 'credit_memo', 'debit_memo', 'cancellation')),
    direction INTEGER NOT NULL DEFAULT 1,
    invoice_date DATETIME NOT NULL,
    posting_date DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'posted', 'cancelled', 'reversed')),
    customer_account_id INTEGER NOT NULL,
    bill_to_account_id INTEGER,
    payer_account_id INTEGER,
    bill_to_address_text VARCHAR(512),
    tax_registration_no VARCHAR(64),
    currency_id INTEGER NOT NULL,
    exchange_rate REAL,
    exchange_rate_type VARCHAR(20),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(16),
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    billing_pricing_mode VARCHAR(48) NOT NULL DEFAULT 'copy_frozen_redetermine_tax' CHECK (billing_pricing_mode IN ('copy_frozen', 'copy_scale_update', 'copy_reprice_all', 'copy_manual_reprice_rest', 'copy_frozen_redetermine_tax', 'legacy')),
    pricing_date DATETIME,
    rounding_diff REAL NOT NULL DEFAULT 0,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    org_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    project_id INTEGER,
    reversal_of_invoice_id INTEGER,
    reversal_reason VARCHAR(256),
    remark VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (customer_account_id) REFERENCES parties(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (reversal_of_invoice_id) REFERENCES customer_invoices(id)
)

-- 销售发票行: 销售发票行（来源：发货行 / 订单行 / 手工）
CREATE TABLE IF NOT EXISTS customer_invoice_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type_id INTEGER NOT NULL,
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('shipment', 'sales_order', 'manual', 'billing_schedule', 'service_confirmation', 'return_shipment', 'consignment_consumption')),
    source_doc_id INTEGER,
    source_line_id INTEGER,
    shipment_line_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    description VARCHAR(512) NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    billing_basis VARCHAR(16) NOT NULL DEFAULT 'quantity' CHECK (billing_basis IN ('quantity', 'percent', 'amount')),
    unit_price REAL NOT NULL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_code_id INTEGER NOT NULL,
    tax_rate_percent REAL NOT NULL,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    project_id INTEGER,
    project_task_id INTEGER,
    billing_percent REAL,
    billing_base_amount REAL,
    price_source VARCHAR(16) NOT NULL DEFAULT 'order' CHECK (price_source IN ('order', 'pricing', 'manual')),
    order_unit_price REAL,
    price_change_reason VARCHAR(256),
    price_change_approved_by VARCHAR(64),
    price_diff_amount REAL DEFAULT 0,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    calc_result_id INTEGER,
    source_rate_record_id INTEGER,
    price_trace TEXT,
    price_override_reason_code VARCHAR(64) CHECK (price_override_reason_code IN ('promotion', 'contract', 'compensation', 'freight_adjust', 'other')),
    original_invoice_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (invoice_id) REFERENCES customer_invoices(id),
    FOREIGN KEY (schedule_id) REFERENCES sales_order_schedules(id),
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id)
)

-- 应收期次: 销售发票应收期次（过账时按付款条件生成，只读）
CREATE TABLE IF NOT EXISTS customer_invoice_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    schedule_no INTEGER NOT NULL,
    payment_term_line_id INTEGER,
    ratio_percent REAL NOT NULL,
    due_date DATETIME NOT NULL,
    amount REAL NOT NULL,
    amount_applied REAL NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'partial', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (invoice_id) REFERENCES customer_invoices(id),
    FOREIGN KEY (payment_term_line_id) REFERENCES payment_term_lines(id)
)

-- 客户销售员分配: 客户与销售员的分配关系（可按销售组织区分，可设主销售员）
CREATE TABLE IF NOT EXISTS customer_salesperson_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    salesperson_id INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id)
)

-- 客户销售组织: 客户在特定销售组织下的商务条件差异（覆盖账户级默认值）
CREATE TABLE IF NOT EXISTS customer_sales_orgs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL,
    tax_classification_id INTEGER,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(10),
    currency_id INTEGER,
    rate_table_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (tax_classification_id) REFERENCES tax_classifications(id),
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (rate_table_id) REFERENCES rate_tables(id)
)

-- 危险品信息: 物料危险品属性：UN 编号 / 危险类别 / 包装类别 / 隔离组
CREATE TABLE IF NOT EXISTS dangerous_goods (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    un_no VARCHAR(10),
    hazard_class VARCHAR(20) NOT NULL,
    packing_group VARCHAR(10),
    segregation_group VARCHAR(20) NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, item_id),
    FOREIGN KEY (item_id) REFERENCES items(id)
)

-- 数据权限: 控制用户对特定资源实例的访问权限
CREATE TABLE IF NOT EXISTS data_permissions (
    user_id INTEGER NOT NULL,
    resource_type VARCHAR(200) NOT NULL,
    resource_id INTEGER NOT NULL,
    permission_level VARCHAR(200) NOT NULL,
    inherit_to_children INTEGER DEFAULT 1,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 命名决策定义: 可复用的命名决策（键 + 值域 + 显式来源 + 显式依赖）
CREATE TABLE IF NOT EXISTS decision_definitions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key VARCHAR(120) NOT NULL,
    name VARCHAR(120) NOT NULL,
    source_kind VARCHAR(24) NOT NULL,
    source_table_code VARCHAR(64),
    source_object_id VARCHAR(64),
    source_rule_type VARCHAR(40),
    source_rule_key_prefix VARCHAR(120),
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    version VARCHAR(40),
    effective_from DATETIME,
    effective_to DATETIME,
    owner VARCHAR(100),
    previous_ids TEXT,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 命名决策依赖: 命名决策之间的显式依赖（DAG 边）
CREATE TABLE IF NOT EXISTS decision_dependencies (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER NOT NULL,
    depends_on_key VARCHAR(120) NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (decision_id) REFERENCES decision_definitions(id)
)

-- 决策表: 通用决策表头（对象 / 决策类型 / 命中策略 / 生效窗口）
CREATE TABLE IF NOT EXISTS decision_tables (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(120) NOT NULL,
    object_id VARCHAR(64) NOT NULL,
    decision_type VARCHAR(40) NOT NULL,
    hit_policy VARCHAR(16) NOT NULL DEFAULT 'first',
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    version VARCHAR(40),
    effective_from DATETIME,
    effective_to DATETIME,
    previous_ids TEXT,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 决策表行: 决策表的一行（条件 AST + typed output）
CREATE TABLE IF NOT EXISTS decision_table_entries (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    table_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    condition_json TEXT NOT NULL,
    output_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME,
    effective_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (table_id) REFERENCES decision_tables(id)
)

-- 决策变体: 决策表/命名决策的上下文定制变体（作用域 + 生效窗口 + 优先级路由）
CREATE TABLE IF NOT EXISTS decision_variants (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(120) NOT NULL,
    target_type VARCHAR(32) NOT NULL,
    base_key VARCHAR(64) NOT NULL,
    variant_key VARCHAR(64) NOT NULL,
    scope_org_id VARCHAR(64),
    scope_document_type VARCHAR(64),
    scope_role_code VARCHAR(64),
    priority INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    version VARCHAR(40),
    previous_ids TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 交付单: 统一交付头（出站 / 入站 / 内部调拨）
CREATE TABLE IF NOT EXISTS deliveries (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_no VARCHAR(40) NOT NULL,
    doc_type VARCHAR(32) NOT NULL,
    direction VARCHAR(10) NOT NULL,
    document_type_id INTEGER,
    document_category VARCHAR(20) DEFAULT 'standard',
    source VARCHAR(20) DEFAULT 'order',
    staged_at DATETIME,
    inventory_org_id INTEGER,
    return_to VARCHAR(20),
    order_id INTEGER,
    order_no VARCHAR(40),
    from_party_id INTEGER,
    from_location_id INTEGER,
    supplier_site_id INTEGER,
    to_party_id INTEGER,
    to_location_id INTEGER,
    to_address_text VARCHAR(200),
    carrier_id INTEGER,
    carrier_name VARCHAR(80),
    tracking_no VARCHAR(80),
    waybill_no VARCHAR(40),
    asn_no VARCHAR(40),
    title_transfer_point VARCHAR(16) NOT NULL DEFAULT 'departure',
    planned_date DATETIME,
    delivery_slot_id INTEGER,
    shipped_at DATETIME,
    arrived_at DATETIME,
    posted_at DATETIME,
    posted_out_at DATETIME,
    posted_in_at DATETIME,
    pod_ref VARCHAR(200),
    pod_received_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'released', 'shipped', 'arrived', 'posted', 'closed', 'reversed', 'cancelled')),
    org_id INTEGER,
    purchase_org_id INTEGER,
    project_id INTEGER,
    source_doc_type VARCHAR(32),
    source_doc_id INTEGER,
    source_doc_no VARCHAR(40),
    reversal_of_id INTEGER,
    reversed_at DATETIME,
    reversal_reason VARCHAR(200),
    reason_code VARCHAR(32),
    received_by VARCHAR(40),
    linked_delivery_id INTEGER,
    released_at DATETIME,
    closed_at DATETIME,
    cancelled_at DATETIME,
    doc_version INTEGER NOT NULL DEFAULT 0,
    dispatch_source VARCHAR(20),
    shipped_by VARCHAR(40),
    transit_mode VARCHAR(16) NOT NULL DEFAULT 'none',
    transit_location_id INTEGER,
    transit_org_id INTEGER,
    chargeable_weight REAL,
    trip_count INTEGER,
    estimated_freight_amount REAL,
    reopen_of_id INTEGER,
    external_system VARCHAR(40),
    external_ref VARCHAR(80),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, delivery_no),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)

-- 交付台账: 只读统一交付台账：出站交货 / 入站收货 / 内部调拨三方向行级投影
CREATE VIEW IF NOT EXISTS v_delivery_line_unified AS SELECT
  h.tenant_id                                     AS tenant_id,
  'shipment' || ':' || CAST(l.id AS TEXT)         AS id,
  'shipment'                                      AS source_object,
  l.id                                            AS source_line_id,
  l.delivery_id                                   AS source_doc_id,
  h.delivery_no                                   AS delivery_no,
  CASE WHEN COALESCE(h.document_category, 'standard') = 'return'
       THEN 'sales_return' ELSE 'sales_delivery' END AS doc_type,
  CASE WHEN COALESCE(h.document_category, 'standard') = 'return'
       THEN 'inbound' ELSE 'outbound' END         AS direction,
  CASE h.status WHEN 'staged' THEN 'released'
                WHEN 'delivered' THEN 'arrived'
                ELSE h.status END                 AS header_status,
  NULL                                            AS line_no,
  l.schedule_id                                   AS schedule_id,
  l.order_line_id                                 AS order_line_id,
  l.item_id                                       AS item_id,
  l.uom_id                                        AS uom_id,
  l.qty                                           AS planned_qty,
  CASE WHEN h.status IN ('shipped', 'delivered', 'closed')
       THEN l.qty END                             AS shipped_qty,
  CASE WHEN h.status IN ('delivered', 'closed')
       THEN l.qty END                             AS arrived_qty,
  CASE WHEN h.status IN ('shipped', 'delivered', 'closed')
       THEN l.qty END                             AS posted_qty,
  NULL                                            AS rejected_qty,
  NULL                                            AS rejection_reason_code,
  NULL                                            AS rejection_disposition,
  l.lot_no                                        AS lot_no,
  l.serial_no                                     AS serial_no,
  l.hu_no                                         AS hu_no,
  l.hu_type                                       AS hu_type,
  NULL                                            AS putaway_location_id,
  NULL                                            AS reversal_of_line_id,
  l.status                                        AS status,
  l.created_at                                    AS created_at,
  l.updated_at                                    AS updated_at
FROM shipment_lines l
JOIN shipments h ON h.id = l.delivery_id
UNION ALL
SELECT
  h.tenant_id                                     AS tenant_id,
  'receipt' || ':' || CAST(l.id AS TEXT)          AS id,
  'receipt'                                       AS source_object,
  l.id                                            AS source_line_id,
  l.receipt_id                                    AS source_doc_id,
  h.receipt_no                                    AS delivery_no,
  CASE WHEN h.source_doc_type = 'sales_return' THEN 'sales_return'
       WHEN h.source_doc_type = 'transfer_order' THEN 'internal_transfer'
       ELSE 'purchase_delivery' END               AS doc_type,
  CASE WHEN h.source_doc_type IN ('transfer_order', 'work_order', 'intercompany')
       THEN 'internal' ELSE 'inbound' END         AS direction,
  h.status                                        AS header_status,
  l.line_no                                       AS line_no,
  l.schedule_id                                   AS schedule_id,
  l.order_line_id                                 AS order_line_id,
  l.item_id                                       AS item_id,
  l.uom_id                                        AS uom_id,
  l.qty_received                                  AS planned_qty,
  NULL                                            AS shipped_qty,
  l.qty_received                                  AS arrived_qty,
  CASE WHEN h.status = 'posted'
       THEN l.qty_received - COALESCE(l.qty_rejected, 0) END AS posted_qty,
  COALESCE(l.qty_rejected, 0)                     AS rejected_qty,
  l.rejection_reason_code                         AS rejection_reason_code,
  l.rejection_disposition                         AS rejection_disposition,
  l.lot_no                                        AS lot_no,
  l.serial_no                                     AS serial_no,
  l.hu_no                                         AS hu_no,
  l.hu_type                                       AS hu_type,
  l.putaway_location_id                           AS putaway_location_id,
  l.reversal_of_line_id                           AS reversal_of_line_id,
  l.status                                        AS status,
  l.created_at                                    AS created_at,
  l.updated_at                                    AS updated_at
FROM receipt_lines l
JOIN receipts h ON h.id = l.receipt_id
UNION ALL
SELECT
  h.tenant_id                                      AS tenant_id,
  'transfer_shipment' || ':' || CAST(l.id AS TEXT) AS id,
  'transfer_shipment'                             AS source_object,
  l.id                                            AS source_line_id,
  l.transfer_shipment_id                          AS source_doc_id,
  h.shipment_no                                   AS delivery_no,
  'internal_transfer'                             AS doc_type,
  'internal'                                      AS direction,
  h.status                                        AS header_status,
  CAST(l.line_no AS TEXT)                         AS line_no,
  NULL                                            AS schedule_id,
  l.transfer_order_line_id                        AS order_line_id,
  ol.item_id                                      AS item_id,
  ol.uom_id                                       AS uom_id,
  l.qty                                           AS planned_qty,
  CASE WHEN h.status = 'posted' THEN l.qty END    AS shipped_qty,
  NULL                                            AS arrived_qty,
  CASE WHEN h.status = 'posted' THEN l.qty END    AS posted_qty,
  NULL                                            AS rejected_qty,
  NULL                                            AS rejection_reason_code,
  NULL                                            AS rejection_disposition,
  NULL                                            AS lot_no,
  NULL                                            AS serial_no,
  NULL                                            AS hu_no,
  NULL                                            AS hu_type,
  NULL                                            AS putaway_location_id,
  NULL                                            AS reversal_of_line_id,
  h.status                                        AS status,
  l.created_at                                    AS created_at,
  l.updated_at                                    AS updated_at
FROM transfer_shipment_lines l
JOIN transfer_shipments h ON h.id = l.transfer_shipment_id
LEFT JOIN transfer_order_lines ol ON ol.id = l.transfer_order_line_id


-- 交付行: 统一交付行（挂载到 delivery）
CREATE TABLE IF NOT EXISTS delivery_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    schedule_id INTEGER,
    order_line_id INTEGER,
    charge_basis VARCHAR(20) NOT NULL DEFAULT 'INVENTORY' CHECK (charge_basis IN ('INVENTORY', 'ASSET', 'EXPENSE')),
    asset_category_code VARCHAR(40),
    capitalization_flag INTEGER NOT NULL DEFAULT 0,
    asset_card_status VARCHAR(20) NOT NULL DEFAULT 'PENDING' CHECK (asset_card_status IN ('PENDING', 'CREATED', 'SKIPPED', 'FAILED')),
    order_id INTEGER,
    project_task_id INTEGER,
    source_line_id INTEGER,
    billed_qty REAL,
    item_id INTEGER,
    uom_id INTEGER,
    planned_qty REAL NOT NULL DEFAULT 0,
    shipped_qty REAL,
    arrived_qty REAL,
    posted_qty REAL,
    rejected_qty REAL,
    accepted_amount REAL,
    rejection_reason_code VARCHAR(32),
    rejection_disposition VARCHAR(32),
    work_order_operation_id INTEGER,
    defect_type VARCHAR(20) NOT NULL DEFAULT 'good' CHECK (defect_type IN ('good', 'process_defect', 'material_defect')),
    variance_reason VARCHAR(200),
    lot_no VARCHAR(60),
    serial_no VARCHAR(60),
    hu_no VARCHAR(60),
    hu_type VARCHAR(32),
    putaway_location_id INTEGER,
    reversal_of_line_id INTEGER,
    target_stock_status VARCHAR(20),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    remark TEXT,
    fulfillment_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (delivery_id) REFERENCES deliveries(id)
)

-- 停发与承运商不可用配置: 停发区域、延迟发货与承运商不可用配置，供审单/路由/快递优选过滤
CREATE TABLE IF NOT EXISTS delivery_restrictions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(100) NOT NULL,
    restriction_type VARCHAR(20) NOT NULL DEFAULT 'stop_ship' CHECK (restriction_type IN ('stop_ship', 'delay_ship', 'carrier_unavailable')),
    region_code VARCHAR(32),
    region_level VARCHAR(16) CHECK (region_level IN ('province', 'city', 'district', 'zip')),
    region_name VARCHAR(100),
    carrier_id INTEGER,
    service_code VARCHAR(32),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    reason VARCHAR(200) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id)
)

-- 配送时段: 门店/配送中心的预约时段与容量（黑名单 = capacity 0）
CREATE TABLE IF NOT EXISTS delivery_slots (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER NOT NULL,
    window_start DATETIME NOT NULL,
    window_end DATETIME NOT NULL,
    capacity INTEGER NOT NULL DEFAULT 0,
    reserved_qty INTEGER NOT NULL DEFAULT 0,
    cutoff_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 需求分配: 需求分配行（需求行与执行行之间的数量分配与成本归属）
CREATE TABLE IF NOT EXISTS demand_allocations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    demand_bo VARCHAR(40) NOT NULL CHECK (demand_bo IN ('requisition', 'service_request', 'sales_order_schedule', 'project_task')),
    demand_id INTEGER NOT NULL,
    demand_line_id INTEGER NOT NULL,
    demand_line_no VARCHAR(10),
    demand_need_date DATETIME,
    project_id INTEGER,
    project_task_id INTEGER,
    target_bo VARCHAR(40) NOT NULL CHECK (target_bo IN ('purchase_order', 'receipt', 'transfer_order', 'work_order', 'sales_order', 'inventory_issue')),
    target_id INTEGER NOT NULL,
    target_line_id INTEGER NOT NULL,
    target_schedule_id INTEGER,
    qty REAL NOT NULL,
    uom_id INTEGER,
    allocated_amount REAL,
    cost_center_id INTEGER,
    expense_account_code VARCHAR(32),
    asset_category_code VARCHAR(20),
    charge_basis VARCHAR(20) NOT NULL DEFAULT 'inventory' CHECK (charge_basis IN ('inventory', 'project', 'expense', 'asset')),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'reversed')),
    reversed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 统一追溯图谱: 只读统一追溯面：执行层取 doc_flow_edges，计划层取 demand_trace_links
CREATE VIEW IF NOT EXISTS v_demand_trace_graph AS SELECT
  'execution' AS layer,
  'E:' || e.id AS id,
  e.rule_id AS relation,
  e.source_bo AS source_object_type,
  e.source_id AS source_object_id,
  COALESCE(e.source_item, '') AS source_line_id,
  e.target_bo AS target_object_type,
  e.target_id AS target_object_id,
  COALESCE(e.target_item, '') AS target_line_id,
  e.quantity AS qty,
  CASE
    WHEN e.rule_id IN ('shipment_line_to_return_in_txn',
                       'receipt_line_to_return_out_txn')
      THEN CASE WHEN e.quantity_sign = 'red' THEN e.quantity ELSE -e.quantity END
    ELSE CASE WHEN e.quantity_sign = 'red' THEN -e.quantity ELSE e.quantity END
  END AS signed_qty,
  e.status AS status,
  NULL AS peg_type,
  NULL AS plan_version,
  NULL AS valid_from,
  NULL AS valid_to,
  e.derived_at AS occurred_at,
  e.tenant_id AS tenant_id
FROM doc_flow_edges e
UNION ALL
SELECT
  'plan' AS layer,
  'T:' || CAST(t.id AS TEXT) AS id,
  t.trace_type AS relation,
  t.supply_object_type AS source_object_type,
  CAST(t.supply_object_id AS TEXT) AS source_object_id,
  COALESCE(NULLIF(CAST(t.supply_line_id AS TEXT), '0'), '') AS source_line_id,
  t.demand_object_type AS target_object_type,
  CAST(t.demand_object_id AS TEXT) AS target_object_id,
  COALESCE(NULLIF(CAST(t.demand_line_id AS TEXT), '0'), '') AS target_line_id,
  t.allocated_qty AS qty,
  CASE WHEN t.valid_to IS NULL THEN t.allocated_qty ELSE 0 END AS signed_qty,
  CASE WHEN t.valid_to IS NULL THEN 'active' ELSE 'expired' END AS status,
  t.peg_type AS peg_type,
  t.plan_version AS plan_version,
  t.valid_from AS valid_from,
  t.valid_to AS valid_to,
  t.computed_at AS occurred_at,
  t.tenant_id AS tenant_id
FROM demand_trace_links t


-- 需求线索: 跨单据的供应—需求链（预留 / 钉住 / 分配）
CREATE TABLE IF NOT EXISTS demand_trace_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supply_object_type VARCHAR(30) NOT NULL,
    supply_object_id INTEGER NOT NULL,
    supply_line_id INTEGER NOT NULL DEFAULT 0,
    demand_object_type VARCHAR(30) NOT NULL CHECK (demand_object_type IN ('sales_order_line', 'project_task', 'work_order', 'service_order', 'forecast')),
    demand_object_id INTEGER NOT NULL,
    demand_line_id INTEGER NOT NULL DEFAULT 0,
    trace_type VARCHAR(20) NOT NULL DEFAULT 'allocation' CHECK (trace_type IN ('reservation', 'pegging', 'allocation')),
    peg_type VARCHAR(10) NOT NULL DEFAULT 'soft' CHECK (peg_type IN ('hard', 'soft')),
    allocated_qty REAL NOT NULL DEFAULT 0,
    plan_version VARCHAR(40),
    valid_from DATETIME,
    valid_to DATETIME,
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    source_line_id INTEGER,
    remark VARCHAR(255),
    computed_at DATETIME,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 家庭成员: 自然人家庭成员（受抚养人）记录
CREATE TABLE IF NOT EXISTS dependents (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    dependent_person_id INTEGER,
    full_name VARCHAR(200) NOT NULL,
    relationship_code VARCHAR(32),
    birth_date DATETIME,
    gender_code VARCHAR(16),
    nationality_code VARCHAR(3),
    is_tax_dependent INTEGER DEFAULT 0,
    is_benefit_eligible INTEGER DEFAULT 0,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 设备入站事件: 设备入站事件回执与拒收留痕（幂等键 connection_id + event_id）
CREATE TABLE IF NOT EXISTS device_events (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id VARCHAR(64) NOT NULL,
    connection_id INTEGER NOT NULL,
    mapping_id INTEGER,
    event_type VARCHAR(24) NOT NULL CHECK (event_type IN ('DOWNTIME_START', 'DOWNTIME_END', 'MEASUREMENT', 'TASK_EVENT')),
    equipment_id INTEGER,
    occurred_at DATETIME NOT NULL,
    quality_code VARCHAR(16) CHECK (quality_code IN ('GOOD', 'BAD', 'UNCERTAIN')),
    payload TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'APPLIED' CHECK (status IN ('APPLIED', 'REJECTED')),
    error_code VARCHAR(40),
    target_object VARCHAR(40) CHECK (target_object IN ('equipment_downtime', 'measurement_record', 'automation_task')),
    target_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 设备信号映射: 外部点位/主题（tag）到设备、测量点、工位的映射（设备集成层）
CREATE TABLE IF NOT EXISTS device_signal_mappings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id INTEGER NOT NULL,
    tag VARCHAR(200) NOT NULL,
    tag_kind VARCHAR(20) NOT NULL DEFAULT 'MEASUREMENT' CHECK (tag_kind IN ('MEASUREMENT', 'DOWNTIME')),
    equipment_id INTEGER,
    measuring_point_id INTEGER,
    resource_id INTEGER,
    uom_id INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    note VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (connection_id) REFERENCES integration_connection(id),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id)
)

-- 产品组: 产品组（SAP division 语义的扁平受控值集；非物料分类 item_group）
CREATE TABLE IF NOT EXISTS divisions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(100) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 单据容器关系: 单据行与包装容器的关系清单——收货 / 发运 / 调拨统一登记
CREATE TABLE IF NOT EXISTS document_hu_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type VARCHAR(30) NOT NULL,
    doc_id INTEGER NOT NULL,
    line_id INTEGER,
    hu_id INTEGER NOT NULL,
    direction VARCHAR(10) NOT NULL CHECK (direction IN ('in', 'out')),
    link_type VARCHAR(20) NOT NULL CHECK (link_type IN ('planned', 'packed', 'shipped')),
    tentative INTEGER DEFAULT 0,
    qty REAL,
    org_id INTEGER,
    remark VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (hu_id) REFERENCES handling_units(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 单据容器关联: 只读：容器与收货单 / 发货单 / 调拨单的关系投影
CREATE VIEW IF NOT EXISTS document_hu_link_view AS SELECT
  l.id AS id,
  l.hu_id AS hu_id,
  h.hu_no AS hu_no,
  h.status AS hu_status,
  h.hu_type AS hu_type,
  l.doc_type AS doc_type,
  l.doc_id AS doc_id,
  COALESCE(r.receipt_no, s.delivery_no, t.transfer_order_no) AS doc_no,
  COALESCE(r.status, s.status, t.status) AS doc_status,
  COALESCE(r.receipt_date, s.actual_ship_date, s.planned_ship_date,
           t.transfer_date) AS doc_date,
  l.line_id AS line_id,
  COALESCE(CAST(rl.line_no AS TEXT), CAST(tl.line_no AS TEXT),
           CAST(l.line_id AS TEXT)) AS line_no,
  l.direction AS direction,
  l.link_type AS link_type,
  l.tentative AS tentative,
  l.qty AS qty,
  l.org_id AS org_id,
  l.created_at AS created_at,
  l.tenant_id AS tenant_id
FROM document_hu_links l
LEFT JOIN handling_units h ON h.id = l.hu_id
LEFT JOIN receipts r ON l.doc_type = 'receipt' AND r.id = l.doc_id
LEFT JOIN receipt_lines rl ON l.doc_type = 'receipt' AND rl.id = l.line_id
LEFT JOIN shipments s ON l.doc_type = 'shipment' AND s.id = l.doc_id
LEFT JOIN transfer_orders t ON l.doc_type = 'transfer_order' AND t.id = l.doc_id
LEFT JOIN transfer_order_lines tl
       ON l.doc_type = 'transfer_order' AND tl.id = l.line_id


-- 单据序列号关系: 单据与序列号的对象清单——收货 / 发运 / 调拨 / 工单等统一登记
CREATE TABLE IF NOT EXISTS document_serial_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type VARCHAR(30) NOT NULL,
    doc_id INTEGER NOT NULL,
    line_id INTEGER NOT NULL,
    serial_id INTEGER NOT NULL,
    direction VARCHAR(10) NOT NULL CHECK (direction IN ('in', 'out')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (serial_id) REFERENCES serial_numbers(id)
)

-- 单据类型（只读）: 单据类型（type_definitions 的 header 切片，只读）
CREATE VIEW IF NOT EXISTS document_types AS SELECT id, code, name,
       document_category AS category,
       default_type_id AS default_line_type_id,
       number_sequence_id,
       status, description, created_at, scope_bo,
       milestone_flow, asn_required, pod_required, rejection_enabled,
       carrier_required, putaway_required,
       tenant_id
FROM type_definitions
WHERE level = 'header'


-- 不再录用名单: 人员 / 外部人员的不再录用登记（原因、适用范围、复核日期与状态）
CREATE TABLE IF NOT EXISTS do_not_rehires (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_no VARCHAR(64) NOT NULL,
    person_id INTEGER,
    external_worker_id INTEGER,
    reason_code VARCHAR(32) NOT NULL CHECK (reason_code IN ('performance', 'misconduct', 'safety_violation', 'compliance', 'contract_breach', 'other')),
    reason_detail TEXT,
    scope VARCHAR(16) NOT NULL DEFAULT 'group' CHECK (scope IN ('group', 'legal_entity', 'site', 'supplier', 'engagement')),
    scope_ref VARCHAR(128),
    review_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released', 'expired')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, record_no)
)

-- 员工: 员工薄主数据——person_profile 之上的雇佣关系（组织/地点/岗位/在职区间）
CREATE TABLE IF NOT EXISTS employees (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_no VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    person_profile_id INTEGER NOT NULL,
    user_id INTEGER,
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    position VARCHAR(200),
    position_id INTEGER,
    job_grade VARCHAR(200),
    employment_type VARCHAR(200) NOT NULL DEFAULT 'full_time' CHECK (employment_type IN ('full_time', 'part_time', 'contractor', 'intern', 'dispatched')),
    supplier_party_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'terminated')),
    hire_date DATETIME NOT NULL,
    work_start_date DATETIME,
    termination_date DATETIME,
    manager_employee_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (person_profile_id) REFERENCES person_profiles(id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (manager_employee_id) REFERENCES employees(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id)
)

-- 员工数据权限范围: 员工数据权限范围模板，支持本人/部门/层级三种范围
CREATE TABLE IF NOT EXISTS employee_data_scopes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    condition_template VARCHAR(200) NOT NULL,
    description VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 员工薪资关系: 员工薪资关系（生效区间版本：薪资频率、金额/时薪、参保城市、发薪账户、导出方案）
CREATE TABLE IF NOT EXISTS employee_payroll_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    employment_id INTEGER,
    pay_frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY' CHECK (pay_frequency IN ('MONTHLY', 'SEMI_MONTHLY', 'BIWEEKLY', 'WEEKLY', 'HOURLY')),
    currency_id INTEGER NOT NULL,
    base_amount REAL,
    hourly_rate REAL,
    social_insurance_city_id INTEGER,
    payroll_export_profile_id INTEGER,
    bank_account_id INTEGER,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    change_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (employment_id) REFERENCES employment(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (social_insurance_city_id) REFERENCES social_insurance_cities(id),
    FOREIGN KEY (payroll_export_profile_id) REFERENCES payroll_export_profiles(id),
    FOREIGN KEY (bank_account_id) REFERENCES person_bank_accounts(id)
)

-- 员工排班: 员工排班（员工 × 班次 × 星期掩码 × 生效区间 × 工作中心）
CREATE TABLE IF NOT EXISTS employee_shift_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    day_mask_mon INTEGER NOT NULL DEFAULT 1,
    day_mask_tue INTEGER NOT NULL DEFAULT 1,
    day_mask_wed INTEGER NOT NULL DEFAULT 1,
    day_mask_thu INTEGER NOT NULL DEFAULT 1,
    day_mask_fri INTEGER NOT NULL DEFAULT 1,
    day_mask_sat INTEGER NOT NULL DEFAULT 1,
    day_mask_sun INTEGER NOT NULL DEFAULT 1,
    seq INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    resource_group_id INTEGER,
    note VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (shift_id) REFERENCES shifts(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id)
)

-- 雇佣关系: 员工与法人主体的雇佣关系（HCM），任职（assignments）的上级
CREATE TABLE IF NOT EXISTS employment (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    employee_id INTEGER,
    legal_entity_id INTEGER NOT NULL,
    employment_type VARCHAR(32) NOT NULL CHECK (employment_type IN ('full_time', 'part_time', 'intern', 'fixed_term')),
    service_start_date DATETIME NOT NULL,
    service_end_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'active', 'ended')),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 用工需求: 外部用工需求 / SOW（供应商、范围、预算、计费模式与状态）
CREATE TABLE IF NOT EXISTS engagements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_party_id INTEGER NOT NULL,
    engagement_type VARCHAR(16) NOT NULL CHECK (engagement_type IN ('staff_aug', 'sow', 'milestone')),
    title VARCHAR(200) NOT NULL,
    description TEXT,
    start_date DATETIME NOT NULL,
    end_date DATETIME,
    location_id INTEGER,
    budget_amount REAL,
    currency_code VARCHAR(3),
    billing_model VARCHAR(16) NOT NULL DEFAULT 'time_material' CHECK (billing_model IN ('time_material', 'fixed_fee', 'milestone')),
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'active', 'completed', 'terminated')),
    headcount_limit INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 工程变更单: 工程 BOM 差异评审与生效（工程变更单头）
CREATE TABLE IF NOT EXISTS engineering_changes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    change_no VARCHAR(40) NOT NULL,
    title VARCHAR(120) NOT NULL,
    change_type VARCHAR(20) NOT NULL DEFAULT 'revise' CHECK (change_type IN ('new', 'revise', 'obsolete')),
    project_id INTEGER,
    reason TEXT,
    effective_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'approved', 'applied', 'rejected', 'cancelled')),
    applied_at DATETIME,
    applied_by VARCHAR(40),
    submitted_at DATETIME,
    approved_at DATETIME,
    approved_by VARCHAR(40),
    baseline_hash VARCHAR(64),
    baseline_at DATETIME,
    is_auto_apply INTEGER DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, change_no)
)

-- 工程变更明细: 工程变更单明细行（add / modify / remove）
CREATE TABLE IF NOT EXISTS engineering_change_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    change_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type VARCHAR(20) NOT NULL CHECK (line_type IN ('add', 'modify', 'remove')),
    target_structure_id INTEGER NOT NULL,
    source_structure_id INTEGER,
    source_structure_line_id INTEGER,
    structure_line_id INTEGER,
    component_item_id INTEGER NOT NULL,
    operation_seq INTEGER,
    substitute_group_code VARCHAR(40),
    match_key VARCHAR(120),
    target_revision VARCHAR(200),
    source_revision VARCHAR(200),
    old_qty_per REAL,
    new_qty_per REAL,
    old_fixed_qty REAL,
    new_fixed_qty REAL,
    old_optional_flag INTEGER,
    new_optional_flag INTEGER,
    old_valid_to DATETIME,
    new_valid_to DATETIME,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 枚举类型: 枚举类型定义，支持系统枚举和业务枚举的分层管理，支持多维枚举值。
CREATE TABLE IF NOT EXISTS enum_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id VARCHAR(200) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL CHECK (category IN ('system', 'business')),
    mutability VARCHAR(200) NOT NULL CHECK (mutability IN ('fullEditable', 'extensible', 'locked')),
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME,
    updated_at TEXT
)

-- 枚举值: 枚举类型的具体值项，支持多维枚举值和层级枚举。
CREATE TABLE IF NOT EXISTS enum_values (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id VARCHAR(200) NOT NULL,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    name_en VARCHAR(200),
    dimensions TEXT,
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1 CHECK (is_active IN ('1', '0')),
    is_system INTEGER DEFAULT 0 CHECK (is_system IN ('1', '0')),
    parent_code VARCHAR(200),
    metadata TEXT,
    created_at DATETIME,
    updated_at TEXT
)

-- 设备: 设备主数据——可安装、可维护、可退役的物理资产（生产设备/设施/车辆/工装/IT/仪表）
CREATE TABLE IF NOT EXISTS equipment (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_no VARCHAR(32) NOT NULL,
    name VARCHAR(200) NOT NULL,
    asset_class VARCHAR(200) NOT NULL CHECK (asset_class IN ('PRODUCTION', 'FACILITY', 'VEHICLE', 'TOOL', 'IT', 'METER')),
    equipment_kind VARCHAR(24) CHECK (equipment_kind IN ('CONVEYOR', 'ASRS', 'SHUTTLE', 'SORTER', 'LIFT', 'AGV_AMR', 'AUTOSTORE', 'ROBOT', 'INSPECTION', 'PACKAGING', 'OTHER')),
    criticality VARCHAR(2) CHECK (criticality IN ('A', 'B', 'C')),
    lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (lifecycle_status IN ('DRAFT', 'IN_STOCK', 'INSTALLED', 'IN_SERVICE', 'RETIRED', 'SCRAPPED')),
    operational_status VARCHAR(16) CHECK (operational_status IN ('RUNNING', 'IDLE', 'SETUP', 'DOWN', 'MAINTENANCE', 'OFFLINE')),
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    parent_equipment_id INTEGER,
    item_id INTEGER,
    serial_number_id INTEGER,
    source_type VARCHAR(20) NOT NULL DEFAULT 'MANUAL' CHECK (source_type IN ('RECEIPT', 'INVENTORY_ISSUE', 'MANUAL')),
    source_receipt_line_id INTEGER,
    source_inventory_txn_id INTEGER,
    supplier_party_id INTEGER,
    quantity REAL NOT NULL DEFAULT 1,
    unit_cost REAL NOT NULL DEFAULT 0,
    acquisition_cost REAL NOT NULL DEFAULT 0,
    currency VARCHAR(10) DEFAULT 'CNY',
    low_value_flag INTEGER NOT NULL DEFAULT 0,
    capitalization_status VARCHAR(20) NOT NULL DEFAULT 'NOT_CAPITALIZED' CHECK (capitalization_status IN ('NOT_CAPITALIZED', 'PENDING_REVIEW', 'CAPITALIZED', 'REVERSED')),
    capitalized_cost REAL,
    capitalization_date DATETIME,
    card_seq INTEGER NOT NULL DEFAULT 1,
    retirement_ref VARCHAR(64),
    retired_at DATETIME,
    resource_id INTEGER,
    manufacturer VARCHAR(200),
    model_no VARCHAR(100),
    serial_no_text VARCHAR(100),
    manufacture_date DATETIME,
    commission_date DATETIME,
    warranty_start DATETIME,
    warranty_end DATETIME,
    service_start DATETIME,
    service_end DATETIME,
    retirement_date DATETIME,
    retirement_reason VARCHAR(200),
    calibration_due_at DATETIME,
    calibration_status VARCHAR(20) CHECK (calibration_status IN ('not_required', 'valid', 'due_soon', 'overdue')),
    life_limit INTEGER,
    life_uom_id INTEGER,
    life_warn_pct REAL DEFAULT 80,
    life_used INTEGER DEFAULT 0,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, equipment_no),
    UNIQUE (tenant_id, serial_number_id),
    UNIQUE (tenant_id, resource_id)
)

-- 设备装配行: 设备实际装配行（装配位置、组件、数量、序列与有效期）
CREATE TABLE IF NOT EXISTS equipment_bom_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL,
    position_no VARCHAR(20) NOT NULL,
    item_id INTEGER NOT NULL,
    qty REAL NOT NULL DEFAULT 1,
    uom_id INTEGER,
    serial_number_id INTEGER,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    source VARCHAR(20) NOT NULL DEFAULT 'MANUAL' CHECK (source IN ('ITEM_STRUCTURE', 'MANUAL')),
    source_structure_line_id INTEGER,
    deviation_reason VARCHAR(200),
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'REPLACED', 'REMOVED')),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 设备校准记录: 设备/仪器校准记录（校准结论、证书与下次到期日）
CREATE TABLE IF NOT EXISTS equipment_calibrations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    calibration_no VARCHAR(32) NOT NULL,
    equipment_id INTEGER NOT NULL,
    calibration_spec_id INTEGER,
    calibrated_at DATETIME NOT NULL,
    next_due_at DATETIME NOT NULL,
    result VARCHAR(10) NOT NULL CHECK (result IN ('pass', 'fail', 'limited')),
    certificate_no VARCHAR(64),
    agency VARCHAR(120),
    standard_ref VARCHAR(120),
    method VARCHAR(120),
    performed_by VARCHAR(120),
    environment VARCHAR(120),
    status VARCHAR(10) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'void')),
    evidence_ref VARCHAR(128),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, calibration_no),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id),
    FOREIGN KEY (calibration_spec_id) REFERENCES equipment_calibration_specs(id)
)

-- 设备校准规格: 设备/仪器校准规格与周期主数据（校准对象、周期、标准与方法默认值）
CREATE TABLE IF NOT EXISTS equipment_calibration_specs (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    spec_no VARCHAR(32) NOT NULL,
    equipment_id INTEGER,
    equipment_kind VARCHAR(64) CHECK (equipment_kind IN ('CONVEYOR', 'ASRS', 'SHUTTLE', 'SORTER', 'LIFT', 'AGV_AMR', 'AUTOSTORE', 'ROBOT', 'INSPECTION', 'PACKAGING', 'OTHER')),
    cycle_value INTEGER NOT NULL,
    cycle_unit VARCHAR(10) NOT NULL CHECK (cycle_unit IN ('day', 'week', 'month', 'year')),
    first_due_days INTEGER,
    standard_ref VARCHAR(120),
    method VARCHAR(120),
    tolerance VARCHAR(120),
    is_required INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(10) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, spec_no),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id)
)

-- 设备停机: 设备停机台账——设备不可用区间（end_at 为空 = 进行中）
CREATE TABLE IF NOT EXISTS equipment_downtimes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    downtime_no VARCHAR(32) NOT NULL,
    equipment_id INTEGER NOT NULL,
    start_at DATETIME NOT NULL,
    end_at DATETIME,
    downtime_type VARCHAR(20) NOT NULL DEFAULT 'unplanned' CHECK (downtime_type IN ('unplanned', 'changeover', 'planned')),
    reason_code_id INTEGER,
    reason_code VARCHAR(30),
    reason_name VARCHAR(100),
    source VARCHAR(16) NOT NULL DEFAULT 'MANUAL' CHECK (source IN ('MANUAL', 'WORK_ORDER', 'IOT')),
    work_order_id INTEGER,
    comment VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, downtime_no)
)

-- 设备安装使用期: 设备安装使用期——设备在某位置的占用区间（active = 未拆卸）
CREATE TABLE IF NOT EXISTS equipment_installations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    equipment_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    installed_at DATETIME NOT NULL,
    dismantled_at DATETIME,
    installed_by INTEGER,
    dismantled_by INTEGER,
    reason_code VARCHAR(32),
    work_order_id INTEGER,
    source_type VARCHAR(20) NOT NULL DEFAULT 'MANUAL' CHECK (source_type IN ('MANUAL', 'TRANSFER', 'PURCHASE', 'REPAIR')),
    commissioned_at DATETIME,
    commission_result VARCHAR(20) CHECK (commission_result IN ('PASS', 'CONDITIONAL', 'FAIL')),
    commission_note TEXT,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 评估动作: 评估结果驱动的业务动作（建议、审批、执行与回滚留痕）
CREATE TABLE IF NOT EXISTS evaluation_actions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL,
    action_code VARCHAR(50) NOT NULL,
    target_type VARCHAR(20) NOT NULL CHECK (target_type IN ('supplier', 'customer', 'item')),
    supplier_relation_id INTEGER,
    vendor_category_id INTEGER,
    customer_relation_id INTEGER,
    item_id INTEGER,
    payload TEXT,
    mode VARCHAR(20) NOT NULL DEFAULT 'recommend' CHECK (mode IN ('recommend', 'blocking')),
    status VARCHAR(20) NOT NULL DEFAULT 'suggested' CHECK (status IN ('suggested', 'approved', 'executed', 'failed', 'rejected', 'expired')),
    idempotency_key VARCHAR(100) NOT NULL,
    executed_by INTEGER,
    executed_at DATETIME,
    before_snapshot TEXT,
    after_snapshot TEXT,
    rollback_ref VARCHAR(100),
    error_message TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, idempotency_key)
)

-- 评估调整: 评估结果的人工调整记录（原值/新值、原因、审批与有效期）
CREATE TABLE IF NOT EXISTS evaluation_adjustments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL,
    target_field VARCHAR(30) NOT NULL CHECK (target_field IN ('total_score', 'grade', 'classification', 'indicator_score')),
    indicator_id INTEGER,
    original_value VARCHAR(200) NOT NULL,
    adjusted_value VARCHAR(200) NOT NULL,
    reason_code VARCHAR(50) NOT NULL,
    reason TEXT NOT NULL,
    expires_at DATETIME,
    approved_by INTEGER,
    approved_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 评估指标: 评估模板下的指标定义（权重、取数器、缺失策略、否决规则）
CREATE TABLE IF NOT EXISTS evaluation_indicators (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    dimension VARCHAR(30) NOT NULL,
    weight REAL NOT NULL,
    direction VARCHAR(20) NOT NULL DEFAULT 'higher_better' CHECK (direction IN ('higher_better', 'lower_better')),
    metric_type VARCHAR(20) NOT NULL DEFAULT 'quantitative' CHECK (metric_type IN ('quantitative', 'qualitative', 'gate')),
    provider_code VARCHAR(100),
    source_params TEXT,
    score_min REAL,
    score_target REAL,
    score_max REAL,
    missing_policy VARCHAR(30) NOT NULL DEFAULT 'exclude_renormalize' CHECK (missing_policy IN ('exclude_renormalize', 'zero', 'fail', 'manual')),
    veto_scope VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (veto_scope IN ('none', 'indicator', 'dimension', 'overall')),
    veto_threshold REAL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 评估计划: 绩效评估计划：固化模板版本、评估范围与统计周期
CREATE TABLE IF NOT EXISTS evaluation_plans (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    template_id INTEGER NOT NULL,
    template_version INTEGER NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    scope_type VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (scope_type IN ('all', 'category', 'segment', 'selected')),
    scope_filter TEXT,
    period_type VARCHAR(20) NOT NULL DEFAULT 'quarter' CHECK (period_type IN ('month', 'quarter', 'year', 'custom')),
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'running', 'scoring', 'reviewing', 'approved', 'closed', 'cancelled')),
    owner_employee_id INTEGER,
    reviewer_employee_id INTEGER,
    run_at DATETIME,
    closed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 评估对象: 评估计划下的单个被评估对象行
CREATE TABLE IF NOT EXISTS evaluation_plan_subjects (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    supplier_relation_id INTEGER,
    customer_relation_id INTEGER,
    item_id INTEGER,
    subject_snapshot TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'scoring', 'reviewing', 'done', 'skipped')),
    skip_reason VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 评估结果: 评估对象的汇总结果（总分、等级、分类、计算版本）
CREATE TABLE IF NOT EXISTS evaluation_results (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_subject_id INTEGER NOT NULL,
    total_score REAL NOT NULL,
    grade VARCHAR(30),
    classification TEXT,
    grade_scheme_id INTEGER,
    as_of DATETIME NOT NULL,
    calc_version VARCHAR(50) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'superseded')),
    confirmed_by INTEGER,
    confirmed_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 评估评分: 评估对象逐指标评分（原始值、归一化分、权重快照与加权分）
CREATE TABLE IF NOT EXISTS evaluation_scores (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_subject_id INTEGER NOT NULL,
    indicator_id INTEGER NOT NULL,
    raw_value REAL,
    normalized_score REAL,
    weight_snapshot REAL NOT NULL,
    weighted_score REAL,
    value_source VARCHAR(20) NOT NULL DEFAULT 'auto' CHECK (value_source IN ('auto', 'manual', 'adjusted')),
    as_of DATETIME NOT NULL,
    quality_flag VARCHAR(20) NOT NULL DEFAULT 'ok' CHECK (quality_flag IN ('ok', 'estimated', 'missing', 'out_of_range')),
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    source_doc_no VARCHAR(64),
    evaluator_id INTEGER,
    evaluated_at DATETIME,
    comment VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 评估模板: 通用绩效评估模板：评估维度、指标权重、取数策略与分级方案
CREATE TABLE IF NOT EXISTS evaluation_templates (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    object_type VARCHAR(20) NOT NULL CHECK (object_type IN ('supplier', 'customer', 'item')),
    category_id INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    effective_from DATETIME,
    effective_to DATETIME,
    scoring_policy TEXT,
    grade_scheme_id INTEGER,
    owner_employee_id INTEGER,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 排斥组: 排斥组——同组内多候选命中时的消解规则（多候选取优）
CREATE TABLE IF NOT EXISTS exclusion_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    members TEXT NOT NULL,
    resolution VARCHAR(200) NOT NULL DEFAULT 'first_in_sequence' CHECK (resolution IN ('first_in_sequence', 'keep_highest')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 现金预支: 员工现金预支主单（审批、支付、核销余额派生）
CREATE TABLE IF NOT EXISTS expense_advances (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    advance_no VARCHAR(40) NOT NULL,
    document_type_id INTEGER,
    employee_id INTEGER NOT NULL,
    request_id INTEGER,
    org_id INTEGER NOT NULL,
    amount REAL NOT NULL,
    currency_id INTEGER NOT NULL,
    purpose TEXT,
    expected_settlement_date DATETIME,
    status VARCHAR(24) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'pending_approval', 'approved', 'rejected', 'paid', 'partially_settled', 'settled', 'cancelled')),
    settled_amount REAL NOT NULL DEFAULT 0,
    outstanding_amount REAL NOT NULL DEFAULT 0,
    paid_at DATETIME,
    approval_task_id INTEGER,
    payment_id INTEGER,
    version INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, advance_no),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (request_id) REFERENCES expense_requests(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 预支核销: 预支核销关联（预支 ↔ 报销单）
CREATE TABLE IF NOT EXISTS expense_advance_applications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    advance_id INTEGER NOT NULL,
    claim_id INTEGER NOT NULL,
    applied_amount REAL NOT NULL DEFAULT 0,
    currency_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'applied' CHECK (status IN ('applied', 'reversed', 'cancelled')),
    applied_at DATETIME,
    note VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (advance_id) REFERENCES expense_advances(id),
    FOREIGN KEY (claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 费用预算: 费用预算定义（组织/项目/类别/期间/币种/额度；用量动态派生不落库）
CREATE TABLE IF NOT EXISTS expense_budgets (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    budget_code VARCHAR(32) NOT NULL,
    name VARCHAR(120) NOT NULL,
    budget_type VARCHAR(24) NOT NULL DEFAULT 'global' CHECK (budget_type IN ('global', 'legal_entity', 'org', 'project', 'category')),
    legal_entity_id INTEGER,
    org_id INTEGER,
    project_id INTEGER,
    category_id INTEGER,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    currency_id INTEGER NOT NULL,
    budget_amount REAL NOT NULL DEFAULT 0,
    warning_threshold_pct REAL NOT NULL DEFAULT 80,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'closed')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, budget_code),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (category_id) REFERENCES expense_categories(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 公司卡流水: 公司卡消费流水（幂等导入、匹配、认领、争议）
CREATE TABLE IF NOT EXISTS expense_card_transactions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id INTEGER,
    provider VARCHAR(24) NOT NULL DEFAULT 'other' CHECK (provider IN ('amex', 'visa', 'mastercard', 'other')),
    transaction_ref VARCHAR(128) NOT NULL,
    transaction_date DATETIME NOT NULL,
    posting_date DATETIME,
    merchant_name VARCHAR(160),
    original_amount REAL NOT NULL,
    original_currency_id INTEGER NOT NULL,
    description VARCHAR(255),
    status VARCHAR(16) NOT NULL DEFAULT 'imported' CHECK (status IN ('imported', 'matched', 'claimed', 'ignored', 'disputed', 'reversed')),
    matched_claim_id INTEGER,
    matched_line_id INTEGER,
    receipt_attachment_id INTEGER,
    raw_payload TEXT,
    imported_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (card_id) REFERENCES expense_corporate_cards(id),
    FOREIGN KEY (original_currency_id) REFERENCES currencies(id),
    FOREIGN KEY (matched_claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (matched_line_id) REFERENCES expense_claim_lines(id)
)

-- 费用类别: 费用类别主数据（政策匹配、票据要求与会计映射的基础字典）
CREATE TABLE IF NOT EXISTS expense_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(100) NOT NULL,
    category_group VARCHAR(24) NOT NULL DEFAULT 'other' CHECK (category_group IN ('travel', 'lodging', 'meal', 'transport', 'office', 'entertainment', 'other')),
    parent_id INTEGER,
    receipt_required INTEGER NOT NULL DEFAULT 0,
    allow_personal_expense INTEGER NOT NULL DEFAULT 0,
    is_prepaid INTEGER NOT NULL DEFAULT 0,
    is_mileage INTEGER NOT NULL DEFAULT 0,
    is_per_diem INTEGER NOT NULL DEFAULT 0,
    default_account_code VARCHAR(64),
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES expense_categories(id)
)

-- 费用报销单: 员工费用报销单聚合根（表头、冻结政策快照、派生汇总、审批/审计/付款状态）
CREATE TABLE IF NOT EXISTS expense_claims (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_no VARCHAR(40) NOT NULL,
    title VARCHAR(160),
    requester_employee_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    provider_org_id INTEGER,
    catalog_item_id INTEGER,
    request_id INTEGER,
    currency_id INTEGER NOT NULL,
    policy_id INTEGER,
    policy_snapshot TEXT,
    business_purpose TEXT,
    source VARCHAR(16) NOT NULL DEFAULT 'self' CHECK (source IN ('self', 'proxy', 'agent', 'import')),
    status VARCHAR(24) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'pending_approval', 'audit_pending', 'approved', 'ready_for_payment', 'paid', 'closed', 'returned', 'rejected', 'withdrawn', 'cancelled')),
    approval_status VARCHAR(16) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected', 'withdrawn')),
    audit_status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (audit_status IN ('pending', 'in_review', 'completed', 'waived')),
    total_claimed_amount REAL NOT NULL DEFAULT 0,
    total_approved_amount REAL NOT NULL DEFAULT 0,
    total_short_paid_amount REAL NOT NULL DEFAULT 0,
    employee_payable_amount REAL NOT NULL DEFAULT 0,
    card_issuer_payable_amount REAL NOT NULL DEFAULT 0,
    corporate_paid_amount REAL NOT NULL DEFAULT 0,
    advance_applied_amount REAL NOT NULL DEFAULT 0,
    net_payable_amount REAL NOT NULL DEFAULT 0,
    total_paid_amount REAL NOT NULL DEFAULT 0,
    audit_required INTEGER NOT NULL DEFAULT 0,
    submitted_at DATETIME,
    approved_at DATETIME,
    paid_at DATETIME,
    closed_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, claim_no),
    FOREIGN KEY (requester_employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (request_id) REFERENCES expense_requests(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (policy_id) REFERENCES expense_policies(id)
)

-- 费用分摊: 报销明细行的费用分摊（组织 / 项目 / 任务 / 成本 / 科目占位）
CREATE TABLE IF NOT EXISTS expense_claim_allocations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL,
    line_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    allocation_type VARCHAR(16) NOT NULL DEFAULT 'org' CHECK (allocation_type IN ('org', 'project', 'internal', 'other')),
    org_id INTEGER,
    project_id INTEGER,
    project_task_id INTEGER,
    cost_center_code VARCHAR(64),
    account_code VARCHAR(64),
    allocated_amount REAL NOT NULL DEFAULT 0,
    note VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (line_id) REFERENCES expense_claim_lines(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (project_task_id) REFERENCES project_tasks(id)
)

-- 费用报销明细: 报销单费用明细行（原币/折算、票据、政策投影、可付金额）
CREATE TABLE IF NOT EXISTS expense_claim_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    expense_category_id INTEGER NOT NULL,
    expense_date DATETIME NOT NULL,
    description VARCHAR(255),
    merchant_name VARCHAR(160),
    original_amount REAL NOT NULL,
    original_currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1,
    claim_amount REAL NOT NULL DEFAULT 0,
    approved_amount REAL,
    short_paid_amount REAL,
    quantity REAL,
    unit VARCHAR(16),
    unit_rate REAL,
    funding_source VARCHAR(24) NOT NULL CHECK (funding_source IN ('employee_personal', 'corporate_card', 'corporate_paid')),
    source_type VARCHAR(24) NOT NULL DEFAULT 'manual' CHECK (source_type IN ('manual', 'card', 'travel_order', 'corporate_payment', 'agent', 'import')),
    source_id VARCHAR(128),
    is_personal_expense INTEGER NOT NULL DEFAULT 0,
    is_prepaid INTEGER NOT NULL DEFAULT 0,
    receipt_required INTEGER NOT NULL DEFAULT 0,
    receipt_waived INTEGER NOT NULL DEFAULT 0,
    receipt_status VARCHAR(16) NOT NULL DEFAULT 'missing' CHECK (receipt_status IN ('missing', 'attached', 'verified', 'waived')),
    receipt_attachment_id INTEGER,
    purpose VARCHAR(255),
    project_id INTEGER,
    project_task_id INTEGER,
    corporate_card_transaction_id INTEGER,
    policy_status VARCHAR(16) NOT NULL DEFAULT 'unchecked' CHECK (policy_status IN ('unchecked', 'compliant', 'warning', 'violation', 'waived')),
    policy_snapshot TEXT,
    line_status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (line_status IN ('active', 'adjusted', 'returned', 'short_paid', 'rejected')),
    itemization_parent_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (expense_category_id) REFERENCES expense_categories(id),
    FOREIGN KEY (original_currency_id) REFERENCES currencies(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (project_task_id) REFERENCES project_tasks(id),
    FOREIGN KEY (receipt_attachment_id) REFERENCES attachments(id)
)

-- 合规发现: 合规与审计发现（警告/阻断/少付/转审计）及其处理结果
CREATE TABLE IF NOT EXISTS expense_compliance_findings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id INTEGER NOT NULL,
    line_id INTEGER NOT NULL DEFAULT 0,
    policy_id INTEGER,
    policy_rule_id INTEGER NOT NULL DEFAULT 0,
    finding_type VARCHAR(32) NOT NULL CHECK (finding_type IN ('receipt_missing', 'receipt_invalid', 'policy_limit', 'category_not_allowed', 'duplicate_suspected', 'fx_missing', 'request_missing', 'allocation_invalid', 'card_mismatch', 'budget_exceeded', 'invoice_duplicate', 'invoice_verification_failed', 'location_mismatch', 'itinerary_mismatch', 'time_conflict', 'merchant_risk', 'other')),
    finding_code VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'warn' CHECK (severity IN ('warn', 'block', 'short_pay', 'audit')),
    message VARCHAR(500) NOT NULL,
    source VARCHAR(16) NOT NULL DEFAULT 'rule' CHECK (source IN ('rule', 'ai', 'human', 'third_party')),
    status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'waived', 'resolved', 'rejected')),
    suggested_action VARCHAR(24) NOT NULL DEFAULT 'none' CHECK (suggested_action IN ('none', 'warn', 'waive_receipt', 'adjust_amount', 'short_pay', 'return', 'reject')),
    suggested_amount REAL,
    evidence TEXT,
    confidence REAL,
    rule_version VARCHAR(64),
    resolved_by VARCHAR(128),
    resolved_at DATETIME,
    resolution_note TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (policy_id) REFERENCES expense_policies(id),
    FOREIGN KEY (policy_rule_id) REFERENCES expense_policy_rules(id)
)

-- 公司卡: 公司卡账户主数据（脱敏卡号、持卡员工、法人）
CREATE TABLE IF NOT EXISTS expense_corporate_cards (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_ref VARCHAR(64) NOT NULL,
    card_last4 VARCHAR(4),
    cardholder_employee_id INTEGER,
    legal_entity_id INTEGER,
    provider VARCHAR(24) NOT NULL DEFAULT 'other' CHECK (provider IN ('amex', 'visa', 'mastercard', 'other')),
    currency_id INTEGER,
    credit_limit REAL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'closed')),
    note TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, card_ref),
    FOREIGN KEY (cardholder_employee_id) REFERENCES employees(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 票据查验记录: 票据验真/查重/归档结果（第三方发票服务适配器落库）
CREATE TABLE IF NOT EXISTS expense_document_verifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL,
    claim_id INTEGER,
    line_id INTEGER,
    document_type VARCHAR(24) NOT NULL DEFAULT 'receipt' CHECK (document_type IN ('vat_invoice', 'e_invoice', 'itinerary', 'train_ticket', 'receipt', 'other')),
    invoice_code VARCHAR(32),
    invoice_no VARCHAR(32),
    invoice_date DATETIME,
    amount REAL,
    currency_id INTEGER,
    document_fingerprint VARCHAR(128),
    verification_type VARCHAR(24) NOT NULL CHECK (verification_type IN ('authenticity', 'duplicate', 'archive')),
    provider VARCHAR(32) NOT NULL DEFAULT 'manual',
    result VARCHAR(16) NOT NULL CHECK (result IN ('passed', 'failed', 'unknown')),
    result_json TEXT,
    verified_at DATETIME,
    note TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (line_id) REFERENCES expense_claim_lines(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 报销付款: 报销付款指令与回执（员工 / 发卡行两类收款方）
CREATE TABLE IF NOT EXISTS expense_payments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payment_no VARCHAR(40) NOT NULL,
    claim_id INTEGER,
    provider_org_id INTEGER,
    catalog_item_id INTEGER,
    payee_type VARCHAR(16) NOT NULL CHECK (payee_type IN ('employee', 'card_issuer')),
    payee_employee_id INTEGER,
    card_issuer_party_id INTEGER,
    payment_amount REAL NOT NULL DEFAULT 0,
    currency_id INTEGER NOT NULL,
    advance_applied_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'exported', 'paid', 'failed', 'cancelled')),
    export_batch_no VARCHAR(64),
    exported_at DATETIME,
    paid_at DATETIME,
    payment_reference VARCHAR(128),
    bank_account_snapshot TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, payment_no),
    FOREIGN KEY (claim_id) REFERENCES expense_claims(id),
    FOREIGN KEY (payee_employee_id) REFERENCES employees(id),
    FOREIGN KEY (card_issuer_party_id) REFERENCES parties(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 费用政策: 费用政策头（按 scope + 生效期匹配，规则由 expense_policy_rule 承载）
CREATE TABLE IF NOT EXISTS expense_policies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(120) NOT NULL,
    scope_type VARCHAR(24) NOT NULL DEFAULT 'global' CHECK (scope_type IN ('global', 'legal_entity', 'org', 'position')),
    scope_id INTEGER,
    org_id INTEGER,
    position_id INTEGER,
    currency_id INTEGER,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'retired')),
    audit_required INTEGER NOT NULL DEFAULT 0,
    receipt_threshold_amount REAL,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (position_id) REFERENCES position(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 费用政策规则: 费用政策规则子表（限额、票据、等级、严重度与扩展参数）
CREATE TABLE IF NOT EXISTS expense_policy_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    rule_code VARCHAR(48) NOT NULL,
    rule_type VARCHAR(32) NOT NULL CHECK (rule_type IN ('limit_per_item', 'limit_per_day', 'limit_per_trip', 'limit_per_month', 'receipt_required', 'duplicate_check', 'allow_personal_expense', 'require_request', 'min_advance_age', 'max_amount_total', 'budget_check', 'invoice_verification', 'cross_scene_check', 'auto_approve', 'audit_sampling_rate')),
    expense_category_id INTEGER,
    limit_amount REAL,
    limit_unit VARCHAR(16) CHECK (limit_unit IN ('item', 'day', 'trip', 'month', 'total')),
    currency_id INTEGER,
    severity VARCHAR(16) NOT NULL DEFAULT 'warn' CHECK (severity IN ('warn', 'block', 'short_pay', 'audit')),
    params TEXT,
    priority INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (policy_id) REFERENCES expense_policies(id),
    FOREIGN KEY (expense_category_id) REFERENCES expense_categories(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 事前申请: 事前申请/差旅授权（预审批与关联报销）
CREATE TABLE IF NOT EXISTS expense_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no VARCHAR(40) NOT NULL,
    document_type_id INTEGER,
    title VARCHAR(200) NOT NULL,
    purpose TEXT,
    destination VARCHAR(160),
    start_date DATETIME,
    end_date DATETIME,
    estimated_amount REAL NOT NULL DEFAULT 0,
    currency_id INTEGER NOT NULL,
    requester_employee_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    project_id INTEGER,
    cost_owner_org_id INTEGER,
    status VARCHAR(24) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'pending_approval', 'approved', 'rejected', 'withdrawn', 'closed', 'cancelled')),
    policy_snapshot TEXT,
    check_result TEXT,
    approval_task_id INTEGER,
    submitted_at DATETIME,
    approved_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, request_no),
    FOREIGN KEY (requester_employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (project_id) REFERENCES projects(id)
)

-- 外部价格源: 外部价格源——外部行情 / 指数取价来源定义
CREATE TABLE IF NOT EXISTS external_rate_sources (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    source VARCHAR(200) NOT NULL DEFAULT 'index' CHECK (source IN ('platts', 'lme', 'ice', 'index', 'custom')),
    quote_code VARCHAR(50),
    calendar_id INTEGER,
    fallback_rule VARCHAR(200),
    override_rate REAL,
    override_valid_from DATETIME,
    override_valid_to DATETIME,
    override_reason VARCHAR(200),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id)
)

-- 外部人员: 外部劳动力人员（供应商派驻 / 独立承包商；身份锚 party(person)，无 employment 结构）
CREATE TABLE IF NOT EXISTS external_workers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_party_id INTEGER NOT NULL,
    person_id INTEGER NOT NULL,
    user_id INTEGER,
    external_worker_no VARCHAR(64) NOT NULL,
    gender_code VARCHAR(16),
    birth_date DATETIME,
    worker_category VARCHAR(16) NOT NULL DEFAULT 'contractor' CHECK (worker_category IN ('contractor', 'consultant', 'intern', 'volunteer', 'student', 'seasonal')),
    engagement_id INTEGER,
    work_location_id INTEGER,
    start_date DATETIME NOT NULL,
    end_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'onboarding' CHECK (status IN ('onboarding', 'active', 'offboarding', 'inactive', 'blocked')),
    classification_status VARCHAR(16) NOT NULL DEFAULT 'pending_review' CHECK (classification_status IN ('pending_review', 'contractor', 'employee_like', 'reclassified')),
    classification_basis VARCHAR(32) CHECK (classification_basis IN ('abc', 'economic_realities', 'irs_20_factor', 'local_law')),
    classification_review_date DATETIME,
    classification_evidence_ref VARCHAR(512),
    is_do_not_rehire INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, external_worker_no)
)

-- 外部人员资产领用: 外部人员领用与归还企业资产的记录（设备引用、领用/归还时间、状态）
CREATE TABLE IF NOT EXISTS external_worker_assets (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_no VARCHAR(64) NOT NULL,
    external_worker_id INTEGER NOT NULL,
    equipment_id INTEGER NOT NULL,
    issued_at DATETIME NOT NULL,
    returned_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'assigned' CHECK (status IN ('assigned', 'returned', 'lost', 'damaged', 'written_off')),
    notes TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, issue_no)
)

-- 外部用工结算单: 外部用工结算单（供应商账单对账：期间、金额、工时关联、匹配与付款状态）
CREATE TABLE IF NOT EXISTS external_worker_invoices (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no VARCHAR(64) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    engagement_id INTEGER,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    amount REAL NOT NULL,
    tax_amount REAL DEFAULT 0,
    currency_code VARCHAR(3) NOT NULL,
    match_status VARCHAR(16) NOT NULL DEFAULT 'unmatched' CHECK (match_status IN ('unmatched', 'matched', 'variance', 'approved')),
    variance_reason_code VARCHAR(32),
    payment_status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (payment_status IN ('pending', 'scheduled', 'paid', 'disputed')),
    source_timesheet_ids TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 外部派工单: 对外部人员的派工（需求、人员、在岗期间、费率卡与周工时上限）
CREATE TABLE IF NOT EXISTS external_work_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    engagement_id INTEGER NOT NULL,
    work_order_no VARCHAR(64) NOT NULL,
    external_worker_id INTEGER NOT NULL,
    start_date DATETIME NOT NULL,
    end_date DATETIME,
    rate_card_id INTEGER,
    max_hours_per_week REAL,
    status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'active', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, work_order_no)
)

-- 因子目录: 定价因子目录（业务别名：字段目录）——哪些字段可当定价因子、事实源分类、是否影响价格
CREATE TABLE IF NOT EXISTS factor_catalogs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type VARCHAR(50) NOT NULL,
    field_id VARCHAR(50) NOT NULL,
    source_type VARCHAR(200) NOT NULL DEFAULT 'master' CHECK (source_type IN ('static', 'master', 'quality', 'measurement', 'market')),
    is_price_relevant INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 过滤变体: 用户保存的过滤条件组合，支持个人和共享变体
CREATE TABLE IF NOT EXISTS filter_variants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(200) NOT NULL,
    object_type VARCHAR(200) NOT NULL,
    filters TEXT NOT NULL,
    user_id INTEGER,
    is_shared INTEGER DEFAULT 0,
    is_default INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 运费结算单: 运费结算单（承运商计费 / 发票匹配锚点）
CREATE TABLE IF NOT EXISTS freight_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    freight_no VARCHAR(40) NOT NULL,
    org_id INTEGER,
    carrier_id INTEGER,
    carrier_party_id INTEGER,
    carrier_name VARCHAR(120),
    delivery_id INTEGER,
    currency_id INTEGER,
    freight_date DATETIME,
    chargeable_weight REAL,
    trip_count INTEGER,
    total_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'rated', 'invoiced', 'closed')),
    rated_at DATETIME,
    invoiced_at DATETIME,
    closed_at DATETIME,
    remark VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, freight_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (delivery_id) REFERENCES deliveries(id),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id),
    FOREIGN KEY (carrier_party_id) REFERENCES parties(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 运费结算行: 运费结算行（费率快照 + 发票匹配键）
CREATE TABLE IF NOT EXISTS freight_order_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    freight_order_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    rate_record_id INTEGER,
    rate_snapshot VARCHAR(500),
    description VARCHAR(200),
    qty REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL DEFAULT 0,
    amount REAL NOT NULL DEFAULT 0,
    match_key VARCHAR(80),
    matched_invoice_line_id INTEGER,
    matched_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (freight_order_id) REFERENCES freight_orders(id),
    FOREIGN KEY (rate_record_id) REFERENCES rate_records(id)
)

-- 履约单: 履约业务分组单据（按客户 / 站点 / 交付方式分组；执行由 workflow_run 驱动）
CREATE TABLE IF NOT EXISTS fulfillment_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_no VARCHAR(32) NOT NULL,
    order_id INTEGER NOT NULL,
    customer_account_id INTEGER,
    site_id INTEGER,
    project_id INTEGER,
    source_object_type VARCHAR(200) CHECK (source_object_type IN ('sales_order', 'transfer_order', 'sales_return', 'service_order')),
    source_object_id INTEGER,
    execution_channel VARCHAR(200) CHECK (execution_channel IN ('ship', 'pickup', 'receipt', 'acceptance', 'onsite', 'remote')),
    direction VARCHAR(200) CHECK (direction IN ('outbound', 'inbound')),
    source_profile_key VARCHAR(80),
    fulfillment_type VARCHAR(200) NOT NULL DEFAULT 'delivery' CHECK (fulfillment_type IN ('delivery', 'pickup', 'onsite', 'remote')),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'planned', 'in_progress', 'completed', 'exception', 'cancelled')),
    fulfillment_derived_at DATETIME,
    workflow_run_id VARCHAR(200),
    planned_date DATETIME,
    notes VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, fulfillment_no),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id)
)

-- 履约行: 履约行（可独立分配 / 发运 / 核销的最小执行单位）
CREATE TABLE IF NOT EXISTS fulfillment_order_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    fulfillment_line_no VARCHAR(40) NOT NULL,
    order_line_id INTEGER NOT NULL,
    source_line_object_type VARCHAR(200) CHECK (source_line_object_type IN ('sales_order_line', 'transfer_order_line', 'sales_return_line', 'service_order_line')),
    source_line_id INTEGER,
    parent_line_id INTEGER,
    split_seq INTEGER NOT NULL DEFAULT 1,
    change_version INTEGER NOT NULL DEFAULT 1,
    superseded_by_line_id INTEGER,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    location_id INTEGER,
    lot_id INTEGER,
    qty_requested REAL NOT NULL,
    qty_allocated REAL NOT NULL DEFAULT 0,
    qty_shipped REAL NOT NULL DEFAULT 0,
    qty_fulfilled REAL NOT NULL DEFAULT 0,
    open_qty_at_build REAL,
    qty_cancelled REAL NOT NULL DEFAULT 0,
    qty_backordered REAL NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'allocated', 'released', 'picking', 'packed', 'shipped', 'delivered', 'picked_up', 'partially_fulfilled', 'fulfilled', 'cancelled', 'rejected')),
    allocated_at DATETIME,
    shipped_at DATETIME,
    delivered_at DATETIME,
    picked_up_at DATETIME,
    cancelled_at DATETIME,
    rejected_at DATETIME,
    short_reason VARCHAR(200),
    reject_reason VARCHAR(200),
    status_reason VARCHAR(200),
    promised_ship_date DATETIME,
    promised_delivery_date DATETIME,
    split_reason VARCHAR(32) CHECK (split_reason IN ('insufficient_inventory', 'multi_location', 'partial_promise', 'customer_request', 'channel_rule')),
    shipment_id INTEGER,
    packing_unit_id INTEGER,
    schedule_line_id INTEGER,
    allocated_available_qty REAL,
    decision_key VARCHAR(120),
    decided_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (fulfillment_order_id) REFERENCES fulfillment_orders(id),
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id),
    FOREIGN KEY (parent_line_id) REFERENCES fulfillment_order_lines(id),
    FOREIGN KEY (superseded_by_line_id) REFERENCES fulfillment_order_lines(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (packing_unit_id) REFERENCES handling_units(id)
)

-- 提货单: 履约单 1:1 提货头（一次性提货码 + 授权代提 + 提货时段）
CREATE TABLE IF NOT EXISTS fulfillment_pickups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER NOT NULL,
    pickup_code VARCHAR(40) NOT NULL,
    pickup_mode VARCHAR(20) NOT NULL DEFAULT 'in_store' CHECK (pickup_mode IN ('in_store', 'curbside', 'locker')),
    pickup_location_id INTEGER,
    authorized_pickup_name VARCHAR(60),
    authorized_pickup_phone VARCHAR(30),
    ready_at DATETIME,
    pickup_expires_at DATETIME,
    picked_up_at DATETIME,
    pickup_operator_id VARCHAR(60),
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'completed', 'expired', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, pickup_code),
    FOREIGN KEY (fulfillment_order_id) REFERENCES fulfillment_orders(id),
    FOREIGN KEY (pickup_location_id) REFERENCES locations(id)
)

-- 提货核销明细: 提货核销流水（多次部分提货逐行插入）
CREATE TABLE IF NOT EXISTS fulfillment_pickup_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_pickup_id INTEGER NOT NULL,
    fulfillment_line_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    qty_picked REAL NOT NULL,
    picked_at DATETIME NOT NULL,
    operator_id VARCHAR(60),
    idempotency_key VARCHAR(80) NOT NULL,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, idempotency_key),
    FOREIGN KEY (fulfillment_pickup_id) REFERENCES fulfillment_pickups(id),
    FOREIGN KEY (fulfillment_line_id) REFERENCES fulfillment_order_lines(id)
)

-- 履约路由规则: 履约路由判定策略（匹配键 → workflow_key，按 priority 优先）
CREATE TABLE IF NOT EXISTS fulfillment_routing_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    priority INTEGER NOT NULL DEFAULT 100,
    item_type VARCHAR(20) CHECK (item_type IN ('goods', 'service')),
    procurement_type VARCHAR(20) CHECK (procurement_type IN ('make', 'buy', 'stock', 'service')),
    delivery_mode VARCHAR(20) CHECK (delivery_mode IN ('delivery', 'pickup', 'onsite', 'remote')),
    site_id INTEGER,
    workflow_key VARCHAR(64) NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    remark VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 履约来源配置: 履约来源注册表（允许通道 / 敞口查询 / 回写 / 完成口径）
CREATE TABLE IF NOT EXISTS fulfillment_source_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_key VARCHAR(64) NOT NULL,
    source_object_type VARCHAR(32) NOT NULL CHECK (source_object_type IN ('sales_order', 'transfer_order', 'sales_return', 'service_order')),
    source_line_object_type VARCHAR(32) NOT NULL CHECK (source_line_object_type IN ('sales_order_line', 'transfer_order_line', 'sales_return_line', 'service_order_line')),
    allowed_channels TEXT NOT NULL,
    default_direction VARCHAR(16) NOT NULL DEFAULT 'outbound' CHECK (default_direction IN ('outbound', 'inbound')),
    open_qty_action VARCHAR(120),
    validate_action VARCHAR(120),
    writeback_action VARCHAR(120),
    completion_basis VARCHAR(32) NOT NULL DEFAULT 'fulfilled_qty' CHECK (completion_basis IN ('fulfilled_qty', 'delivered_qty', 'accepted_qty')),
    acceptance_source VARCHAR(32) NOT NULL DEFAULT 'none' CHECK (acceptance_source IN ('none', 'customer_signoff', 'receipt', 'milestone')),
    service_settlement_mode VARCHAR(32) CHECK (service_settlement_mode IN ('per_visit', 'work_hours', 'milestone', 'amount')),
    enabled INTEGER NOT NULL DEFAULT 1,
    description VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, profile_key)
)

-- Gig 承接: 内部机会承接记录（承接人、状态、匹配快照与起止日期）
CREATE TABLE IF NOT EXISTS gig_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_no VARCHAR(64) NOT NULL,
    opportunity_id INTEGER NOT NULL,
    assignee_party_id INTEGER NOT NULL,
    assignee_ref_id INTEGER,
    match_score INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'cancelled')),
    start_date DATETIME,
    end_date DATETIME,
    completed_at DATETIME,
    cancelled_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, assignment_no)
)

-- 外派主记录: 全球外派主记录（短期派驻 / 长期派遣 / 本地化 / 通勤；关联 home/host 两段雇佣）
CREATE TABLE IF NOT EXISTS global_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    home_employment_id INTEGER NOT NULL,
    host_employment_id INTEGER,
    assignment_type VARCHAR(16) NOT NULL CHECK (assignment_type IN ('short_term', 'long_term', 'localization', 'commuter')),
    host_legal_entity_id INTEGER NOT NULL,
    host_country VARCHAR(3) NOT NULL,
    host_org_id INTEGER,
    host_position_id INTEGER,
    start_date DATETIME NOT NULL,
    expected_end_date DATETIME,
    actual_end_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending_approval', 'approved', 'pending_start', 'active', 'pending_return', 'completed', 'rejected', 'cancelled', 'failed', 'extended')),
    headcount_treatment VARCHAR(16) NOT NULL DEFAULT 'home_only' CHECK (headcount_treatment IN ('home_only', 'host_only', 'split', 'excluded')),
    is_keep_home_payroll INTEGER DEFAULT 1,
    currency_code VARCHAR(3),
    policy_ref VARCHAR(128),
    is_tax_equalization INTEGER DEFAULT 0,
    is_shadow_payroll INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 目标: 统一目标（组织/岗位/员工目标树 + 进度 + 可见性）
CREATE TABLE IF NOT EXISTS goals (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_no VARCHAR(32) NOT NULL,
    title VARCHAR(200) NOT NULL,
    description TEXT,
    goal_type VARCHAR(20) NOT NULL CHECK (goal_type IN ('STRATEGIC', 'OPERATIONAL', 'PERFORMANCE', 'DEVELOPMENT')),
    owner_type VARCHAR(20) NOT NULL CHECK (owner_type IN ('ORG', 'POSITION', 'EMPLOYEE')),
    owner_id INTEGER NOT NULL,
    org_id INTEGER,
    parent_goal_id INTEGER,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    metric_name VARCHAR(120),
    target_value REAL,
    current_value REAL,
    unit VARCHAR(32),
    progress_direction VARCHAR(10) NOT NULL DEFAULT 'INCREASE' CHECK (progress_direction IN ('INCREASE', 'DECREASE')),
    progress_pct REAL NOT NULL DEFAULT 0,
    weight REAL,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'AT_RISK', 'ACHIEVED', 'CANCELLED')),
    visibility VARCHAR(20) NOT NULL DEFAULT 'PRIVATE' CHECK (visibility IN ('PRIVATE', 'ORG_TREE', 'COMPANY')),
    source_type VARCHAR(20) NOT NULL DEFAULT 'SELF' CHECK (source_type IN ('SELF', 'MANAGER', 'ORG', 'CASCADE')),
    source_goal_id INTEGER,
    is_locked INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (parent_goal_id) REFERENCES goals(id)
)

-- GR/IR 期间暂估明细: GR/IR 期间暂估明细（视图快照，不二次取数）
CREATE TABLE IF NOT EXISTS grir_accrual_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    source_object VARCHAR(64) NOT NULL,
    source_line_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty_snapshot REAL NOT NULL,
    price_snapshot REAL,
    amount_snapshot REAL NOT NULL,
    posting_date DATETIME,
    accrual_account_id INTEGER,
    reversed_by_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- GR/IR 期间暂估批次: GR/IR 期间暂估批次（收货未开票；期末计提 / 次期红冲）
CREATE TABLE IF NOT EXISTS grir_accrual_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_no VARCHAR(64) NOT NULL,
    period_code VARCHAR(7) NOT NULL,
    org_id INTEGER NOT NULL,
    currency_code VARCHAR(8) NOT NULL,
    as_of DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL,
    posted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 用户组数据权限: 用户组的数据访问权限
CREATE TABLE IF NOT EXISTS group_data_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    resource_type VARCHAR(200) NOT NULL,
    resource_id INTEGER NOT NULL,
    permission_level VARCHAR(200) NOT NULL,
    inherit_to_children INTEGER DEFAULT 1,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 包装容器: 包装容器（HU/LPN）——托盘、箱、料箱的当前状态与内容归属
CREATE TABLE IF NOT EXISTS handling_units (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hu_no VARCHAR(40) NOT NULL,
    hu_type VARCHAR(20) NOT NULL DEFAULT 'carton' CHECK (hu_type IN ('pallet', 'carton', 'bin', 'container', 'other')),
    container_type_id INTEGER,
    packaging_item_id INTEGER,
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    parent_hu_id INTEGER,
    root_hu_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('planned', 'open', 'sealed', 'in_transit', 'shipped', 'void')),
    is_reusable INTEGER DEFAULT 0,
    cycle_no INTEGER DEFAULT 1,
    sealed_at DATETIME,
    shipped_at DATETIME,
    voided_at DATETIME,
    gross_weight REAL,
    tare_weight REAL,
    net_weight REAL,
    volume REAL,
    uom_id INTEGER,
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    remark VARCHAR(255),
    delivery_id INTEGER,
    tracking_no VARCHAR(64),
    carrier_name VARCHAR(80),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (packaging_item_id) REFERENCES items(id),
    FOREIGN KEY (container_type_id) REFERENCES container_types(id),
    FOREIGN KEY (parent_hu_id) REFERENCES handling_units(id)
)

-- 包装容器内容: 容器内容投影——装了什么（物料 / 包装物 / 子容器）
CREATE TABLE IF NOT EXISTS handling_unit_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hu_id INTEGER NOT NULL,
    content_type VARCHAR(20) NOT NULL DEFAULT 'material' CHECK (content_type IN ('material', 'packaging', 'hu')),
    item_id INTEGER,
    batch_id INTEGER,
    serial_id INTEGER,
    child_hu_id INTEGER,
    qty REAL NOT NULL DEFAULT 0,
    uom_id INTEGER,
    delivery_line_id INTEGER,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (hu_id) REFERENCES handling_units(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (serial_id) REFERENCES serial_numbers(id),
    FOREIGN KEY (child_hu_id) REFERENCES handling_units(id)
)

-- 包装容器事件: 容器事件账——建箱 / 装箱 / 拆箱 / 移库 / 合并 / 拆分 / 密封 / 发运 / 反冲
CREATE TABLE IF NOT EXISTS hu_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hu_id INTEGER NOT NULL,
    txn_type VARCHAR(20) NOT NULL CHECK (txn_type IN ('create', 'pack', 'unpack', 'move', 'consolidate', 'split', 'seal', 'unseal', 'ship', 'reverse', 'reuse', 'void')),
    serial_id INTEGER,
    child_hu_id INTEGER,
    from_hu_id INTEGER,
    to_hu_id INTEGER,
    from_location_id INTEGER,
    to_location_id INTEGER,
    doc_type VARCHAR(30),
    doc_id VARCHAR(200),
    line_id INTEGER,
    txn_at DATETIME NOT NULL,
    remark VARCHAR(255),
    created_at DATETIME,
    reversal_of_hu_transaction_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (hu_id) REFERENCES handling_units(id),
    FOREIGN KEY (serial_id) REFERENCES serial_numbers(id),
    FOREIGN KEY (child_hu_id) REFERENCES handling_units(id)
)

-- 导入暂存行: 批量导入的原始行与行级校验结果（批次 = task_runs 一行；只读账本）
CREATE TABLE IF NOT EXISTS import_staging_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_run_id INTEGER,
    batch_no VARCHAR(200) NOT NULL,
    object_type VARCHAR(200) NOT NULL,
    row_no INTEGER NOT NULL,
    raw_payload TEXT NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'pending',
    error_field VARCHAR(200),
    error_code VARCHAR(200),
    error_message TEXT,
    target_record_id INTEGER,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 国际贸易术语: 国际贸易术语（Incoterms）字典——风险转移点与买卖双方责任划分
CREATE TABLE IF NOT EXISTS incoterms (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(3) NOT NULL,
    name VARCHAR(50) NOT NULL,
    name_en VARCHAR(80) NOT NULL,
    edition VARCHAR(10) NOT NULL DEFAULT '2020' CHECK (edition IN ('2020', '2010')),
    transport_mode VARCHAR(30) NOT NULL CHECK (transport_mode IN ('any_mode', 'sea_and_inland')),
    risk_transfer_point VARCHAR(30) NOT NULL CHECK (risk_transfer_point IN ('seller_premises', 'carrier', 'alongside_ship', 'on_board', 'destination_ready', 'destination_unloaded')),
    export_clearance_by VARCHAR(10) NOT NULL CHECK (export_clearance_by IN ('seller', 'buyer')),
    import_clearance_by VARCHAR(10) NOT NULL CHECK (import_clearance_by IN ('seller', 'buyer')),
    main_carriage_by VARCHAR(10) NOT NULL CHECK (main_carriage_by IN ('seller', 'buyer')),
    unloading_by VARCHAR(10) NOT NULL CHECK (unloading_by IN ('seller', 'buyer')),
    insurance_cover VARCHAR(20) NOT NULL CHECK (insurance_cover IN ('none', 'icc_c', 'icc_a')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME
)

-- 检验单: 检验单头（一次检验事件与判定）
CREATE TABLE IF NOT EXISTS inspections (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_no VARCHAR(30) NOT NULL,
    inspection_type VARCHAR(20) NOT NULL CHECK (inspection_type IN ('receiving', 'inventory', 'production')),
    source_doc_type VARCHAR(30) NOT NULL CHECK (source_doc_type IN ('receipt', 'delivery', 'inventory', 'manual', 'production')),
    source_doc_id INTEGER,
    source_line_id INTEGER,
    source_doc_no VARCHAR(60),
    source_key VARCHAR(80) NOT NULL,
    org_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER,
    serial_id INTEGER,
    uom_id INTEGER,
    lot_qty REAL NOT NULL,
    quality_status_before VARCHAR(20) NOT NULL CHECK (quality_status_before IN ('unrestricted', 'inspection', 'blocked')),
    scope_type VARCHAR(20) NOT NULL CHECK (scope_type IN ('batch', 'serial_set', 'receipt_line')),
    active_scope_key VARCHAR(120),
    sampling_method VARCHAR(20) NOT NULL DEFAULT 'full' CHECK (sampling_method IN ('full', 'fixed', 'percentage', 'aql')),
    sample_size REAL NOT NULL,
    sample_qty_per_unit REAL NOT NULL DEFAULT 1,
    sampling_standard_code VARCHAR(32),
    sampling_standard_edition VARCHAR(32),
    inspection_level VARCHAR(16) CHECK (inspection_level IN ('I', 'II', 'III', 'S1', 'S2', 'S3', 'S4')),
    aql REAL,
    sample_size_code VARCHAR(8),
    accept_number INTEGER,
    reject_number INTEGER,
    sample_uom INTEGER,
    serial_disposition_mode VARCHAR(10) NOT NULL DEFAULT 'lot' CHECK (serial_disposition_mode IN ('lot', 'unit')),
    plan_id INTEGER,
    plan_version INTEGER,
    plan_priority INTEGER,
    plan_specificity_rank INTEGER,
    matched_reason VARCHAR(40) CHECK (matched_reason IN ('item_supplier_site', 'item_supplier', 'item', 'item_category', 'no_plan')),
    policy_value VARCHAR(20) CHECK (policy_value IN ('block', 'warn', 'skip')),
    instrument_id INTEGER,
    equipment_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'accepted', 'rejected', 'cancelled')),
    result VARCHAR(10) CHECK (result IN ('pass', 'fail')),
    disposition VARCHAR(20) CHECK (disposition IN ('accept', 'use_as_is', 'rework', 'scrap', 'return', 'pending_mrb')),
    disposition_note TEXT,
    inspection_date DATETIME,
    started_at DATETIME,
    ended_at DATETIME,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, inspection_no),
    UNIQUE (tenant_id, source_key),
    UNIQUE (tenant_id, active_scope_key),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (sample_uom) REFERENCES uoms(id),
    FOREIGN KEY (plan_id) REFERENCES inspection_plans(id),
    FOREIGN KEY (instrument_id) REFERENCES equipment(id),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id)
)

-- 检验项: 检验项主数据（数据类型 / 目标值 / 规格上下限 / 单位）
CREATE TABLE IF NOT EXISTS inspection_characteristics (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(120) NOT NULL,
    data_type VARCHAR(10) NOT NULL CHECK (data_type IN ('numeric', 'text', 'boolean', 'date')),
    uom_id INTEGER,
    target_value VARCHAR(80),
    lower_limit REAL,
    upper_limit REAL,
    precision INTEGER DEFAULT 3,
    is_required INTEGER NOT NULL DEFAULT 1,
    severity VARCHAR(10) NOT NULL DEFAULT 'major' CHECK (severity IN ('critical', 'major', 'minor')),
    status VARCHAR(10) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 检验行: 检验行（检验项结果与单项判定）
CREATE TABLE IF NOT EXISTS inspection_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inspection_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    sample_no INTEGER NOT NULL DEFAULT 1,
    characteristic_id INTEGER NOT NULL,
    characteristic_code VARCHAR(30) NOT NULL,
    characteristic_name VARCHAR(120) NOT NULL,
    data_type VARCHAR(10) NOT NULL CHECK (data_type IN ('numeric', 'text', 'boolean', 'date')),
    severity VARCHAR(10) NOT NULL CHECK (severity IN ('critical', 'major', 'minor')),
    is_required INTEGER NOT NULL DEFAULT 1,
    target_value VARCHAR(80),
    lower_limit REAL,
    upper_limit REAL,
    uom_id INTEGER,
    result_value VARCHAR(200),
    result_note TEXT,
    result_state VARCHAR(10) CHECK (result_state IN ('pass', 'fail')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (inspection_id) REFERENCES inspections(id),
    FOREIGN KEY (characteristic_id) REFERENCES inspection_characteristics(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 检验计划: 检验计划头（适用范围 + 优先级 + 检验项清单）
CREATE TABLE IF NOT EXISTS inspection_plans (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_no VARCHAR(30) NOT NULL,
    name VARCHAR(160) NOT NULL,
    inspection_type VARCHAR(20) NOT NULL CHECK (inspection_type IN ('receiving', 'inventory', 'production')),
    org_id INTEGER NOT NULL,
    item_id INTEGER,
    item_category_id INTEGER,
    equipment_id INTEGER,
    instrument_id INTEGER,
    supplier_id INTEGER,
    supplier_site_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'on_hold', 'obsolete')),
    approved_scope_key VARCHAR(200),
    approved_at DATETIME,
    approved_by INTEGER,
    note TEXT,
    sampling_method VARCHAR(20) CHECK (sampling_method IN ('full', 'fixed', 'percentage', 'aql')),
    sample_size INTEGER,
    sample_qty_per_unit REAL,
    sampling_percentage REAL,
    sampling_standard_code VARCHAR(32),
    sampling_standard_edition VARCHAR(32),
    inspection_level VARCHAR(16) CHECK (inspection_level IN ('I', 'II', 'III', 'S1', 'S2', 'S3', 'S4')),
    aql REAL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, plan_no),
    UNIQUE (tenant_id, approved_scope_key),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (supplier_id) REFERENCES parties(id),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id),
    FOREIGN KEY (instrument_id) REFERENCES equipment(id),
    FOREIGN KEY (item_category_id) REFERENCES item_groups(id),
    FOREIGN KEY (supplier_site_id) REFERENCES locations(id)
)

-- 检验计划行: 检验计划行（检验项 + 覆盖值）
CREATE TABLE IF NOT EXISTS inspection_plan_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    work_definition_id INTEGER,
    operation_id INTEGER,
    characteristic_id INTEGER NOT NULL,
    target_value VARCHAR(80),
    lower_limit REAL,
    upper_limit REAL,
    uom_id INTEGER,
    is_required INTEGER,
    note TEXT,
    sampling_method VARCHAR(20) CHECK (sampling_method IN ('full', 'fixed', 'percentage', 'aql')),
    sample_size INTEGER,
    sample_qty_per_unit REAL,
    sampling_percentage REAL,
    sampling_standard_code VARCHAR(32),
    sampling_standard_edition VARCHAR(32),
    inspection_level VARCHAR(16) CHECK (inspection_level IN ('I', 'II', 'III', 'S1', 'S2', 'S3', 'S4')),
    aql REAL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (plan_id) REFERENCES inspection_plans(id),
    FOREIGN KEY (characteristic_id) REFERENCES inspection_characteristics(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 集成连接: 外部系统连接配置（渠道 / 方向 / 端点 / 认证引用；密钥只存引用不存明文）
CREATE TABLE IF NOT EXISTS integration_connection (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    channel_type VARCHAR(200) NOT NULL,
    direction VARCHAR(200) NOT NULL DEFAULT 'outbound',
    signature_tolerance_seconds INTEGER DEFAULT 300,
    credential_rotation_days INTEGER DEFAULT 90,
    mapping_ref VARCHAR(100),
    mapping_version VARCHAR(64),
    peer_instance_code VARCHAR(8),
    exchange_scope TEXT,
    inbound_policy TEXT,
    endpoint VARCHAR(500) NOT NULL,
    auth_type VARCHAR(200) NOT NULL DEFAULT 'none',
    secret_ref VARCHAR(500),
    header_template TEXT,
    timeout_ms INTEGER NOT NULL DEFAULT 15000,
    retry_max INTEGER NOT NULL DEFAULT 5,
    enabled INTEGER NOT NULL DEFAULT 1,
    owner_user_id INTEGER,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 内部机会: 内部机会发布（内部岗位 / Gig / 项目，含技能与资质要求、名额与状态）
CREATE TABLE IF NOT EXISTS internal_opportunities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_no VARCHAR(64) NOT NULL,
    title VARCHAR(300) NOT NULL,
    opportunity_type VARCHAR(16) NOT NULL DEFAULT 'gig' CHECK (opportunity_type IN ('internal_job', 'gig', 'project')),
    owner_party_id INTEGER NOT NULL,
    required_skills TEXT,
    required_qualifications TEXT,
    slots INTEGER NOT NULL DEFAULT 1,
    start_date DATETIME,
    end_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'closed')),
    published_at DATETIME,
    closed_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, opportunity_no)
)

-- 面试: 面试轮次（主面试官汇总评分 + 改期计数 + 取消原因）
CREATE TABLE IF NOT EXISTS interviews (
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
)

-- 面试官参与: 面试轮次的参与面试官明细（panel / observer 个人评分与建议）
CREATE TABLE IF NOT EXISTS interview_participants (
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
)

-- 库存调整单: 库存调整单头（数量调整 / 报废 / 状态变更 / 盘点差异）
CREATE TABLE IF NOT EXISTS inventory_adjustments (
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    adjustment_no VARCHAR(50) NOT NULL,
    adjustment_type VARCHAR(30) NOT NULL CHECK (adjustment_type IN ('qty_increase', 'qty_decrease', 'scrap', 'status_transfer', 'count_difference', 'opening')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'released', 'posted', 'reversed', 'cancelled')),
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    reason_code VARCHAR(30) CHECK (reason_code IN ('physical_gain', 'physical_loss', 'scrap', 'quality_reject', 'correction', 'opening', 'count_difference')),
    reason_text VARCHAR(200),
    posting_date DATETIME NOT NULL,
    source_count_id INTEGER,
    reversal_of_adjustment_id INTEGER,
    created_by VARCHAR(200),
    created_at DATETIME,
    posted_by VARCHAR(200),
    posted_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, adjustment_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (source_count_id) REFERENCES inventory_counts(id),
    FOREIGN KEY (reversal_of_adjustment_id) REFERENCES inventory_adjustments(id)
)

-- 库存调整行: 库存调整单行
CREATE TABLE IF NOT EXISTS inventory_adjustment_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    adjustment_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    location_id INTEGER,
    batch_id INTEGER,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    serial_no VARCHAR(200),
    from_stock_status VARCHAR(20) CHECK (from_stock_status IN ('unrestricted', 'inspection', 'blocked')),
    to_stock_status VARCHAR(20) CHECK (to_stock_status IN ('unrestricted', 'inspection', 'blocked')),
    cost_center_id INTEGER,
    expense_account_code VARCHAR(40),
    source_count_line_id INTEGER,
    remark VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (adjustment_id) REFERENCES inventory_adjustments(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 库存分配规则: 渠道/品类/物料粒度的库存配额规则（原子配额，缺配置视为不限量）
CREATE TABLE IF NOT EXISTS inventory_allocation_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel VARCHAR(20) NOT NULL CHECK (channel IN ('b2b', 'retail', 'ecommerce')),
    scope_level VARCHAR(20) NOT NULL CHECK (scope_level IN ('item', 'category', 'channel')),
    scope_id INTEGER,
    location_group_id INTEGER,
    cap_qty REAL,
    used_qty REAL NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 100,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 库存余额: 库存余额投影——按组织/库位/物料/批次/状态维护在手数量
CREATE TABLE IF NOT EXISTS inventory_balances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER NOT NULL DEFAULT 0,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted' CHECK (stock_status IN ('unrestricted', 'inspection', 'blocked')),
    qty_on_hand REAL NOT NULL DEFAULT 0,
    qty_reserved REAL NOT NULL DEFAULT 0,
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned' CHECK (stock_segment_type IN ('owned', 'project_task', 'sales_order_line', 'supplier_consignment', 'customer_owned', 'supplier_custody')),
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0,
    custodian_party_id INTEGER NOT NULL DEFAULT 0,
    first_received_date DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id)
)

-- 库存盘点单: 库存盘点单头（账面快照 / 实盘录入 / 差异过账）
CREATE TABLE IF NOT EXISTS inventory_counts (
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    count_no VARCHAR(50) NOT NULL,
    count_type VARCHAR(20) NOT NULL DEFAULT 'physical' CHECK (count_type IN ('physical', 'cycle')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'counting', 'submitted', 'approved', 'posted', 'cancelled')),
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    stocking_type VARCHAR(20) CHECK (stocking_type IN ('standard', 'transit', 'qc_hold', 'receiving', 'line_side', 'service_van', 'returns')),
    snapshot_at DATETIME,
    posting_block INTEGER NOT NULL DEFAULT 0,
    tolerance_qty_pct REAL NOT NULL DEFAULT 0,
    tolerance_qty_abs REAL NOT NULL DEFAULT 0,
    generated_adjustment_id INTEGER,
    approved_by VARCHAR(200),
    approved_at DATETIME,
    posted_at DATETIME,
    remark VARCHAR(200),
    created_by VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, count_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (generated_adjustment_id) REFERENCES inventory_adjustments(id)
)

-- 库存盘点行: 库存盘点单行（快照 + 实盘 + 差异）
CREATE TABLE IF NOT EXISTS inventory_count_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    count_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    batch_id INTEGER,
    uom_id INTEGER NOT NULL,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted' CHECK (stock_status IN ('unrestricted', 'inspection', 'blocked')),
    snapshot_qty REAL NOT NULL DEFAULT 0,
    counted_qty REAL,
    variance_qty REAL,
    serial_no VARCHAR(200),
    variance_reason VARCHAR(200),
    source_balance_id INTEGER,
    remark VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (count_id) REFERENCES inventory_counts(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 领料出库单: 领料出库单头（出库行见 inventory_issue_line）
CREATE TABLE IF NOT EXISTS inventory_issues (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_no VARCHAR(40) NOT NULL,
    issue_date DATETIME NOT NULL,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    issue_type VARCHAR(30) NOT NULL CHECK (issue_type IN ('production_issue', 'asset_issue', 'expense_issue', 'project_issue', 'other_issue', 'subcontract_issue')),
    source_doc_type VARCHAR(40),
    source_doc_id INTEGER,
    requested_by VARCHAR(80),
    approved_by VARCHAR(80),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'issued', 'closed', 'cancelled', 'reversed')),
    closed_at DATETIME,
    reversal_of_issue_id INTEGER,
    version INTEGER NOT NULL DEFAULT 0,
    remark VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, issue_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (reversal_of_issue_id) REFERENCES inventory_issues(id)
)

-- 领料出库行: 领料出库单行
CREATE TABLE IF NOT EXISTS inventory_issue_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inventory_issue_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    from_location_id INTEGER,
    to_location_id INTEGER,
    work_order_operation_id INTEGER,
    component_id INTEGER,
    batch_id INTEGER,
    unit_cost REAL,
    source_line_id INTEGER,
    target_stock_status VARCHAR(20),
    charge_basis VARCHAR(20) NOT NULL DEFAULT 'inventory' CHECK (charge_basis IN ('inventory', 'project', 'expense', 'asset')),
    asset_category_code VARCHAR(60),
    project_id INTEGER,
    project_task_id INTEGER,
    cost_center_id INTEGER,
    line_status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (line_status IN ('draft', 'issued', 'reversed')),
    issued_qty REAL NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (inventory_issue_id) REFERENCES inventory_issues(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (from_location_id) REFERENCES locations(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id)
)

-- 库存锁定: 库存锁定记录（按物料/批次/库位/容器/序列号生效）
CREATE TABLE IF NOT EXISTS inventory_locks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lock_code_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    item_id INTEGER,
    batch_id INTEGER,
    location_id INTEGER,
    hu_id INTEGER,
    serial_id INTEGER,
    qty REAL,
    reason VARCHAR(200) NOT NULL,
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released', 'expired')),
    locked_at DATETIME,
    released_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (lock_code_id) REFERENCES lock_codes(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (hu_id) REFERENCES handling_units(id),
    FOREIGN KEY (serial_id) REFERENCES serial_numbers(id)
)

-- 库存策略配置: 展示锁/安全缓冲/可售比例/同步缓冲/软锁 TTL/离线优先 等库存策略参数
CREATE TABLE IF NOT EXISTS inventory_policies (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_name VARCHAR(100) NOT NULL,
    channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'b2b', 'retail', 'ecommerce')),
    location_id INTEGER,
    location_group_id INTEGER,
    item_id INTEGER,
    category_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    display_lock_qty REAL,
    display_lock_ratio REAL,
    safety_buffer_qty REAL,
    safety_buffer_ratio REAL,
    safety_buffer_days REAL,
    sellable_ratio REAL,
    sync_buffer_qty REAL NOT NULL DEFAULT 0,
    off_shelf_threshold_qty REAL,
    soft_lock_ttl_minutes INTEGER NOT NULL DEFAULT 30,
    is_offline_priority INTEGER NOT NULL DEFAULT 1,
    allocation_rule_id INTEGER,
    description VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (category_id) REFERENCES item_groups(id),
    FOREIGN KEY (allocation_rule_id) REFERENCES inventory_allocation_rules(id)
)

-- 库存配额台账: 配额占用/释放流水（只追加，seq 在规则内唯一）
CREATE TABLE IF NOT EXISTS inventory_quota_ledger (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    schedule_id INTEGER,
    seq INTEGER NOT NULL,
    qty REAL NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released', 'consumed')),
    expires_at DATETIME,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 库存预留: 库存预留与 ATP 占用（需求节点 × 库存段 × 硬软钉）
CREATE TABLE IF NOT EXISTS inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_no VARCHAR(32) NOT NULL,
    org_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    demand_object_type VARCHAR(30) NOT NULL CHECK (demand_object_type IN ('sales_order_line', 'project_task', 'work_order', 'service_order', 'forecast', 'sales_order_schedule', 'fulfillment_line', 'stock_display', 'stock_safety', 'quality_hold')),
    demand_object_id INTEGER NOT NULL,
    demand_line_id INTEGER NOT NULL DEFAULT 0,
    location_id INTEGER,
    batch_id INTEGER,
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned' CHECK (stock_segment_type IN ('owned', 'project_task', 'sales_order_line', 'supplier_consignment', 'customer_owned')),
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0,
    qty_reserved REAL NOT NULL,
    qty_fulfilled REAL NOT NULL DEFAULT 0,
    peg_type VARCHAR(10) NOT NULL DEFAULT 'soft' CHECK (peg_type IN ('hard', 'soft')),
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'partially_fulfilled', 'fulfilled', 'closed', 'cancelled', 'expired')),
    valid_from DATETIME,
    valid_to DATETIME,
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    source_line_id INTEGER,
    reservation_key VARCHAR(200) NOT NULL,
    remark VARCHAR(255),
    created_by VARCHAR(200),
    created_at DATETIME,
    updated_by VARCHAR(200),
    updated_at DATETIME,
    wave_line_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, reservation_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id)
)

-- 库存事务: 追加式库存数量事件账——所有库存变化的唯一真相
CREATE TABLE IF NOT EXISTS inventory_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_no VARCHAR(30) NOT NULL,
    transaction_type_id INTEGER NOT NULL,
    transaction_date DATETIME NOT NULL,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    base_qty REAL NOT NULL,
    direction VARCHAR(10) NOT NULL CHECK (direction IN ('in', 'out')),
    batch_id INTEGER,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted' CHECK (stock_status IN ('unrestricted', 'inspection', 'blocked')),
    stock_segment_type VARCHAR(20) NOT NULL DEFAULT 'owned' CHECK (stock_segment_type IN ('owned', 'project_task', 'sales_order_line', 'supplier_consignment', 'customer_owned', 'supplier_custody')),
    project_id INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    sales_order_line_id INTEGER NOT NULL DEFAULT 0,
    owner_party_id INTEGER NOT NULL DEFAULT 0,
    custodian_party_id INTEGER NOT NULL DEFAULT 0,
    source_doc_type VARCHAR(50) NOT NULL,
    source_doc_id VARCHAR(200) NOT NULL,
    source_line_id VARCHAR(200) NOT NULL,
    source_event_key VARCHAR(200) NOT NULL,
    transfer_group_id VARCHAR(64),
    reversal_of_transaction_id INTEGER,
    remark VARCHAR(255),
    created_by VARCHAR(200),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, transaction_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (reversal_of_transaction_id) REFERENCES inventory_transactions(id)
)

-- 物料: 物料主数据（foundation 物料锚）
CREATE TABLE IF NOT EXISTS items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    spec VARCHAR(120),
    description TEXT,
    item_type VARCHAR(200) NOT NULL DEFAULT 'goods' CHECK (item_type IN ('goods', 'service')),
    inspection_required INTEGER NOT NULL DEFAULT 0,
    billing_method_default VARCHAR(30) CHECK (billing_method_default IN ('fixed_price', 'time_and_material', 'milestone')),
    required_resource_type VARCHAR(30) CHECK (required_resource_type IN ('technician', 'engineer', 'consultant')),
    standard_duration REAL,
    duration_type VARCHAR(10) CHECK (duration_type IN ('hour', 'day', 'week')),
    is_field_service INTEGER DEFAULT 0,
    structure_role VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (structure_role IN ('none', 'model', 'option_class')),
    config_match_policy VARCHAR(30) NOT NULL DEFAULT 'no' CHECK (config_match_policy IN ('no', 'one_time_standard', 'one_time_user_defined')),
    config_materialize_policy VARCHAR(20) NOT NULL DEFAULT 'off' CHECK (config_materialize_policy IN ('off', 'manual', 'auto')),
    variant_of_item_id INTEGER,
    variant_config_hash VARCHAR(64),
    item_group_id INTEGER NOT NULL,
    tax_classification_id INTEGER,
    base_uom INTEGER NOT NULL,
    sales_uom INTEGER,
    purchase_uom_id INTEGER,
    min_order_qty REAL,
    order_multiple REAL,
    is_weighted INTEGER NOT NULL DEFAULT 0,
    net_weight REAL,
    gross_weight REAL,
    serial_tracked INTEGER DEFAULT 0,
    require_on_receipt INTEGER DEFAULT 0,
    require_on_issue INTEGER DEFAULT 0,
    batch_tracked INTEGER NOT NULL DEFAULT 0,
    shelf_life_days INTEGER,
    near_expiry_days INTEGER,
    min_remaining_shelf_life_days INTEGER,
    is_returnable INTEGER NOT NULL DEFAULT 1,
    storage_condition_id INTEGER,
    abc_class VARCHAR(200) CHECK (abc_class IN ('A', 'B', 'C')),
    volume REAL,
    so_segment_enabled INTEGER NOT NULL DEFAULT 0,
    consignment_enabled INTEGER NOT NULL DEFAULT 0,
    hard_peg_default INTEGER NOT NULL DEFAULT 0,
    valuation_relevant INTEGER NOT NULL DEFAULT 1,
    allow_unordered_receipt INTEGER NOT NULL DEFAULT 0,
    asset_managed INTEGER NOT NULL DEFAULT 0,
    asset_category_code VARCHAR(40),
    requires_installation INTEGER NOT NULL DEFAULT 0,
    maintainable INTEGER NOT NULL DEFAULT 0,
    barcode VARCHAR(30),
    style_code VARCHAR(40),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'frozen', 'inactive')),
    revision_no INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id),
    FOREIGN KEY (base_uom) REFERENCES uoms(id),
    FOREIGN KEY (sales_uom) REFERENCES uoms(id),
    FOREIGN KEY (tax_classification_id) REFERENCES tax_classifications(id),
    FOREIGN KEY (storage_condition_id) REFERENCES storage_conditions(id)
)

-- 物料分层参数值: 物料分层参数值（L0/L2 因子列 + 类型化值列 value_text/number/boolean，hybrid 参数；2026-10-07：L1 职能域层砍除 + 值列形态收口）
CREATE TABLE IF NOT EXISTS item_attribute_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    attribute_id INTEGER,
    attr_code VARCHAR(60) NOT NULL,
    org_id INTEGER,
    value_text TEXT,
    value_number REAL,
    value_boolean INTEGER,
    value_date DATETIME,
    value_datetime DATETIME,
    description TEXT,
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (attribute_id) REFERENCES attribute_definitions(id)
)

-- 商品条码: 商品条码（GTIN / 店内码 / PLU / 供应商码；1:N，非库存维度）
CREATE TABLE IF NOT EXISTS item_barcodes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    barcode VARCHAR(30) NOT NULL,
    barcode_type VARCHAR(20) NOT NULL DEFAULT 'gtin' CHECK (barcode_type IN ('gtin', 'internal', 'plu', 'supplier')),
    uom_id INTEGER,
    location_id INTEGER,
    is_primary INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 物料组: 物料组（树形分类对象，被物料引用）
CREATE TABLE IF NOT EXISTS item_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    default_charge_basis VARCHAR(200) NOT NULL DEFAULT 'INVENTORY' CHECK (default_charge_basis IN ('INVENTORY', 'ASSET', 'EXPENSE')),
    default_asset_category_code VARCHAR(40),
    parent_id INTEGER,
    supplier_category_id INTEGER,
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES item_groups(id)
)

-- 物料组属性模板: 物料组（类目）级属性模板（必填 / 默认值 / 排序；沿父类目继承）
CREATE TABLE IF NOT EXISTS item_group_attributes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_group_id INTEGER NOT NULL,
    item_group_code VARCHAR(64) NOT NULL DEFAULT '',
    attribute_code VARCHAR(60) NOT NULL,
    is_required INTEGER NOT NULL DEFAULT 0,
    default_value_text TEXT,
    display_order INTEGER NOT NULL DEFAULT 100,
    origin VARCHAR(20) NOT NULL DEFAULT 'tenant',
    source_package_code VARCHAR(128) NOT NULL DEFAULT '',
    source_package_version VARCHAR(40) NOT NULL DEFAULT '',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id)
)

-- 商品门店可售: 商品门店可售范围（可售 / 停售 / 禁售；不承载价格与库存）
CREATE TABLE IF NOT EXISTS item_listings (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'listed' CHECK (status IN ('listed', 'delisted', 'blocked')),
    valid_from DATETIME,
    valid_to DATETIME,
    source VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'rule')),
    block_reason TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 物料结构: 物料结构头（一版结构；行见 item_structure_line）
CREATE TABLE IF NOT EXISTS item_structures (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    usage VARCHAR(200) NOT NULL DEFAULT 'production' CHECK (usage IN ('production', 'engineering', 'sales', 'costing')),
    alternative_no INTEGER NOT NULL DEFAULT 1,
    revision VARCHAR(20) NOT NULL,
    base_qty REAL NOT NULL DEFAULT 1,
    base_uom_id INTEGER NOT NULL,
    min_select INTEGER,
    max_select INTEGER,
    bundle_fulfillment_policy VARCHAR(30) NOT NULL DEFAULT 'explode_only' CHECK (bundle_fulfillment_policy IN ('explode_only', 'pre_packed_or_explode', 'pre_packed_or_backorder')),
    bundle_ship_mode VARCHAR(20) NOT NULL DEFAULT 'ship_independent' CHECK (bundle_ship_mode IN ('ship_independent', 'ship_together')),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (base_uom_id) REFERENCES uoms(id)
)

-- 模型特征声明: 模型版本声明使用的可配置特征（编码 / 必填 / 默认值 / 展示顺序）
CREATE TABLE IF NOT EXISTS item_structure_attributes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    structure_id INTEGER NOT NULL,
    attribute_code VARCHAR(60) NOT NULL,
    required_flag INTEGER NOT NULL DEFAULT 0,
    default_value_text VARCHAR(255),
    seq INTEGER NOT NULL DEFAULT 1,
    ui_widget VARCHAR(30) CHECK (ui_widget IN ('select', 'radio', 'number', 'switch', 'date')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (structure_id) REFERENCES item_structures(id)
)

-- 物料结构行: 物料结构行（组件 / 用量 / 可选性 / 有效期）
CREATE TABLE IF NOT EXISTS item_structure_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    structure_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    component_item_id INTEGER NOT NULL,
    qty_per REAL,
    fixed_qty REAL,
    scrap_rate REAL NOT NULL DEFAULT 0,
    optional_flag INTEGER NOT NULL DEFAULT 0,
    default_flag INTEGER NOT NULL DEFAULT 0,
    default_qty REAL,
    min_qty REAL,
    max_qty REAL,
    valid_from DATETIME,
    valid_to DATETIME,
    operation_seq INTEGER,
    phantom_flag INTEGER NOT NULL DEFAULT 0,
    substitute_group_code VARCHAR(40),
    included_in_base_price INTEGER NOT NULL DEFAULT 0,
    bom_price REAL,
    note VARCHAR(255),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (structure_id) REFERENCES item_structures(id),
    FOREIGN KEY (component_item_id) REFERENCES items(id)
)

-- 物料结构行生效性: 结构行的非日期生效区间（序列号 / 制造商序列号 / 块 / 批次 / 变型）
CREATE TABLE IF NOT EXISTS item_structure_line_effectivities (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    line_id INTEGER NOT NULL,
    effectivity_type VARCHAR(30) NOT NULL CHECK (effectivity_type IN ('serial', 'msn', 'block', 'lot', 'variant')),
    range_from VARCHAR(60) NOT NULL,
    range_to VARCHAR(60),
    variant_expr TEXT,
    seq INTEGER NOT NULL DEFAULT 1,
    note VARCHAR(255),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (line_id) REFERENCES item_structure_lines(id)
)

-- 物料单位换算: 物料单位换算（基本单位与其它单位的换算率）
CREATE TABLE IF NOT EXISTS item_uom_conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    factor REAL NOT NULL,
    level_no INTEGER NOT NULL DEFAULT 1,
    is_sales_uom INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 物料外部标识: 物料外部标识交叉引用（客户/供应商/制造商件号配对）
CREATE TABLE IF NOT EXISTS item_xrefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL,
    partner_type VARCHAR(200) NOT NULL CHECK (partner_type IN ('customer', 'vendor', 'manufacturer')),
    partner_id INTEGER NOT NULL,
    part_no VARCHAR(60) NOT NULL,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (item_id) REFERENCES items(id)
)

-- 求职申请: 候选人对招聘需求的求职申请（阶段看板，CAS 推进，无 transitions）
CREATE TABLE IF NOT EXISTS job_applications (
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
)

-- 职务族: 职务族主数据（岗位分类维度）
CREATE TABLE IF NOT EXISTS job_family (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 职级: 职级主数据（岗位分级维度，level 提供排序）
CREATE TABLE IF NOT EXISTS job_grade (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    level INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 人员旅程: 跨部门任务容器（入职/离职/调动/外派旅程，含负责人、状态与截止日）
CREATE TABLE IF NOT EXISTS journeys (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    journey_no VARCHAR(64) NOT NULL,
    process_instance_id INTEGER NOT NULL,
    journey_type VARCHAR(16) NOT NULL DEFAULT 'onboarding' CHECK (journey_type IN ('onboarding', 'offboarding', 'transfer', 'mobility')),
    subject_party_id INTEGER NOT NULL,
    owner_party_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_progress', 'on_hold', 'completed', 'cancelled')),
    due_date DATETIME NOT NULL,
    completed_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, journey_no)
)

-- 旅程任务: 旅程下的流程清单项（非执行任务，不挂执行器/工序；任务编码、责任角色、截止日、状态与阻断标记）
CREATE TABLE IF NOT EXISTS journey_tasks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    journey_id INTEGER NOT NULL,
    task_code VARCHAR(64) NOT NULL,
    task_name VARCHAR(200) NOT NULL,
    assignee_role VARCHAR(64) NOT NULL,
    due_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'in_progress', 'completed', 'blocked', 'skipped', 'cancelled')),
    is_blocking INTEGER DEFAULT 0,
    completed_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 旅程模板项: 旅程清单生成模板项（旅程类型 + 任务编码 + 责任角色 + 到期天数 + 阻断标记）
CREATE TABLE IF NOT EXISTS journey_template_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    journey_type VARCHAR(20) NOT NULL CHECK (journey_type IN ('onboarding', 'offboarding', 'transfer', 'mobility')),
    task_code VARCHAR(64) NOT NULL CHECK (task_code IN ('account_provision', 'asset_issue', 'asset_return', 'access_revoke', 'training', 'knowledge_transfer', 'settlement', 'qualification_archive', 'other')),
    assignee_role VARCHAR(40),
    due_days INTEGER,
    is_blocking INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 10,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 知识文章: 知识文章（政策/操作知识，含敏感级/版本/复核/过期与反馈事件）
CREATE TABLE IF NOT EXISTS kb_articles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_no VARCHAR(32) NOT NULL,
    title VARCHAR(200) NOT NULL,
    summary VARCHAR(300) NOT NULL,
    body TEXT,
    category_code VARCHAR(40) CHECK (category_code IN ('POLICY', 'BENEFITS', 'PAYROLL', 'ATTENDANCE', 'TRAINING', 'AFTER_SALE', 'CUSTOMER_SERVICE', 'OTHER')),
    sensitivity VARCHAR(16) NOT NULL DEFAULT 'INTERNAL' CHECK (sensitivity IN ('PUBLIC', 'INTERNAL', 'HR_ONLY', 'CONFIDENTIAL')),
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'in_review', 'published', 'archived')),
    version INTEGER NOT NULL DEFAULT 1,
    content_hash VARCHAR(64),
    owner_user_id VARCHAR(64),
    published_at DATETIME,
    expires_at DATETIME,
    last_reviewed_at DATETIME,
    reviewed_by VARCHAR(64),
    ai_generated INTEGER NOT NULL DEFAULT 0,
    view_count INTEGER NOT NULL DEFAULT 0,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, article_no)
)

-- 知识文章反馈: 知识文章反馈事件（有用/无用 + 原因码 + 搜索词原文 + 来源）
CREATE TABLE IF NOT EXISTS kb_article_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    helpful INTEGER NOT NULL,
    reason_code VARCHAR(32) CHECK (reason_code IN ('OUTDATED', 'NOT_APPLICABLE', 'UNCLEAR', 'NOT_FOUND', 'OTHER')),
    query_text VARCHAR(300),
    source VARCHAR(16) NOT NULL DEFAULT 'ARTICLE' CHECK (source IN ('SEARCH', 'ARTICLE', 'CASE')),
    user_id VARCHAR(64),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 匹配键表: 匹配键表（业务别名：条件表）——用哪些因子的组合做键
CREATE TABLE IF NOT EXISTS key_schemas (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) UNIQUE NOT NULL,
    name VARCHAR(100) NOT NULL,
    key_fields TEXT NOT NULL,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME
)

-- 行类型（只读）: 行类型（type_definitions 的 line 切片，只读）
CREATE VIEW IF NOT EXISTS line_types AS SELECT id, code, name,
       line_category AS category,
       COALESCE(delivery_relevant, 1) AS delivery_relevant,
       status, description, created_at, scope_bo,
       tenant_id
FROM type_definitions
WHERE level = 'line'


-- 销售行类型确定: 销售行类型确定（单据类型 + 物料组 → 行类型）
CREATE TABLE IF NOT EXISTS line_type_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_type_id INTEGER NOT NULL,
    item_group_id INTEGER,
    specificity_rank INTEGER NOT NULL DEFAULT 100,
    line_type_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive', 'draft')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id)
)

-- 位置: 位置主数据（统一自引用树：site / warehouse / zone / bin）
CREATE TABLE IF NOT EXISTS locations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    location_type VARCHAR(200) NOT NULL CHECK (location_type IN ('site', 'warehouse', 'zone', 'bin', 'supplier_site', 'transit')),
    stocking_type VARCHAR(20) NOT NULL DEFAULT 'standard' CHECK (stocking_type IN ('standard', 'transit', 'qc_hold', 'receiving', 'line_side', 'service_van', 'returns')),
    object_level INTEGER,
    is_virtual INTEGER NOT NULL DEFAULT 0,
    serials_allowed INTEGER NOT NULL DEFAULT 0,
    org_id INTEGER,
    party_id INTEGER,
    parent_id INTEGER,
    location_class_id INTEGER,
    pick_sequence INTEGER,
    check_digit VARCHAR(2),
    warehouse_role VARCHAR(200) CHECK (warehouse_role IN ('plant', 'storage', 'dc', 'store')),
    address_id INTEGER,
    calendar_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    latitude REAL,
    longitude REAL,
    geo_precision VARCHAR(200) CHECK (geo_precision IN ('rooftop', 'street', 'postal', 'city', 'region')),
    time_zone VARCHAR(40),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES locations(id),
    FOREIGN KEY (address_id) REFERENCES addresses(id),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id),
    FOREIGN KEY (location_class_id) REFERENCES location_classes(id),
    FOREIGN KEY (party_id) REFERENCES parties(id)
)

-- 库位分类: 库位行为与物理能力分类模板（可存/可拣/可收/可发/容量/混存）
CREATE TABLE IF NOT EXISTS location_classes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    org_id INTEGER,
    is_storable INTEGER NOT NULL DEFAULT 1,
    is_pickable INTEGER NOT NULL DEFAULT 0,
    is_receiving INTEGER NOT NULL DEFAULT 0,
    is_staging INTEGER NOT NULL DEFAULT 0,
    hu_policy VARCHAR(200) NOT NULL DEFAULT 'optional' CHECK (hu_policy IN ('optional', 'required', 'forbidden')),
    allow_negative INTEGER NOT NULL DEFAULT 0,
    allow_mixed_item INTEGER NOT NULL DEFAULT 0,
    allow_mixed_batch INTEGER NOT NULL DEFAULT 0,
    allow_mixed_status INTEGER NOT NULL DEFAULT 0,
    prevent_multiple_owners INTEGER NOT NULL DEFAULT 0,
    allow_mixed_org INTEGER NOT NULL DEFAULT 0,
    cycle_count_enabled INTEGER NOT NULL DEFAULT 1,
    max_hu_count INTEGER,
    max_qty REAL,
    max_qty_uom_id INTEGER,
    max_weight REAL,
    weight_uom_id INTEGER,
    storage_uom_id INTEGER,
    volumetric_method VARCHAR(200) NOT NULL DEFAULT 'fixed_volume' CHECK (volumetric_method IN ('dimensions', 'fixed_volume')),
    usable_height REAL,
    usable_width REAL,
    usable_depth REAL,
    usable_volume REAL,
    pick_sequence INTEGER,
    stocking_role VARCHAR(200) NOT NULL DEFAULT 'storage' CHECK (stocking_role IN ('storage', 'line_side', 'consignment', 'quarantine')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    storage_condition_id INTEGER,
    is_capacity_override INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 库位分类容器限制: 库位分类允许的容器类型（空 = 不限制）
CREATE TABLE IF NOT EXISTS location_class_container_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_class_id INTEGER NOT NULL,
    container_type_id INTEGER NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (location_class_id) REFERENCES location_classes(id),
    FOREIGN KEY (container_type_id) REFERENCES container_types(id)
)

-- 库位编码格式: 库位编码分段格式（校验既有编码 / 预览生成候选）
CREATE TABLE IF NOT EXISTS location_formats (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    warehouse_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (warehouse_id) REFERENCES locations(id)
)

-- 编码格式段: 库位编码格式的有序片段定义
CREATE TABLE IF NOT EXISTS location_format_segments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    format_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    label VARCHAR(30) NOT NULL,
    length INTEGER NOT NULL,
    separator VARCHAR(1),
    pad_char VARCHAR(1) NOT NULL DEFAULT '0',
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (format_id) REFERENCES location_formats(id)
)

-- 门店履约档案: 门店/仓的履约能力、共享库存策略、截单时间与产能配置
CREATE TABLE IF NOT EXISTS location_fulfillment_profiles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    ownership_type VARCHAR(16) NOT NULL DEFAULT 'direct' CHECK (ownership_type IN ('direct', 'franchise', 'consignment', 'agency')),
    share_policy VARCHAR(16) NOT NULL DEFAULT 'excluded' CHECK (share_policy IN ('shared', 'excluded', 'display_only')),
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'disabled')),
    pause_reason VARCHAR(200),
    is_ship_from_store_enabled INTEGER NOT NULL DEFAULT 0,
    is_bopis_enabled INTEGER NOT NULL DEFAULT 0,
    is_curbside_enabled INTEGER NOT NULL DEFAULT 0,
    is_instant_delivery_enabled INTEGER NOT NULL DEFAULT 0,
    is_return_center_enabled INTEGER NOT NULL DEFAULT 0,
    is_exchange_receive_enabled INTEGER NOT NULL DEFAULT 0,
    cutoff_time VARCHAR(8),
    handling_time_minutes INTEGER NOT NULL DEFAULT 60,
    daily_capacity_qty INTEGER,
    max_open_orders INTEGER,
    default_display_lock_qty REAL NOT NULL DEFAULT 0,
    default_safety_buffer_qty REAL NOT NULL DEFAULT 0,
    return_to_location_id INTEGER,
    return_address_id INTEGER,
    default_carrier_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    remark VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (return_to_location_id) REFERENCES locations(id),
    FOREIGN KEY (return_address_id) REFERENCES addresses(id),
    FOREIGN KEY (default_carrier_id) REFERENCES carriers(id)
)

-- 锁定代码: 库存锁定策略（原因 / 允许范围 / 分流程阻断）
CREATE TABLE IF NOT EXISTS lock_codes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    scope_level VARCHAR(200) NOT NULL DEFAULT 'item' CHECK (scope_level IN ('org', 'warehouse', 'location', 'hu', 'item', 'batch')),
    block_planning INTEGER NOT NULL DEFAULT 0,
    block_reservation INTEGER NOT NULL DEFAULT 0,
    block_pick INTEGER NOT NULL DEFAULT 0,
    block_ship INTEGER NOT NULL DEFAULT 0,
    block_receipt INTEGER NOT NULL DEFAULT 0,
    block_count INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 查找序列: 查找序列（业务别名：存取序列）——有序查表列表，定义查表次序与所用键
CREATE TABLE IF NOT EXISTS lookup_sequences (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    steps TEXT NOT NULL,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 测量观测: 测量观测——一次读数事实（数值/文本/计数器逻辑值），支持冲销
CREATE TABLE IF NOT EXISTS measurement_records (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_type VARCHAR(20) NOT NULL CHECK (subject_type IN ('EQUIPMENT', 'LOCATION', 'ITEM', 'LOT', 'SUPPLIER', 'ORDER', 'WORK_ORDER', 'RESOURCE')),
    subject_id INTEGER NOT NULL,
    measuring_point_id INTEGER,
    characteristic_id INTEGER,
    process_instruction_id INTEGER,
    spec_min_value VARCHAR(200),
    spec_max_value VARCHAR(200),
    value_num REAL,
    value_text VARCHAR(200),
    uom_id INTEGER,
    observed_at DATETIME NOT NULL,
    source VARCHAR(20) NOT NULL DEFAULT 'MANUAL' CHECK (source IN ('MANUAL', 'IOT', 'INSPECTION', 'WORK_ORDER', 'API')),
    source_ref VARCHAR(64),
    is_rollover INTEGER NOT NULL DEFAULT 0,
    logical_value REAL,
    is_reversed INTEGER NOT NULL DEFAULT 0,
    reversal_of_id INTEGER,
    entered_by VARCHAR(200),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (process_instruction_id) REFERENCES process_instructions(id)
)

-- 测量点: 测量点——设备/位置上的可观测维度（测量值或计数器）
CREATE TABLE IF NOT EXISTS measuring_points (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type VARCHAR(16) NOT NULL CHECK (object_type IN ('EQUIPMENT', 'LOCATION')),
    object_id INTEGER NOT NULL,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(16) NOT NULL CHECK (category IN ('MEASUREMENT', 'COUNTER')),
    characteristic_id INTEGER,
    unit_id INTEGER NOT NULL,
    direction VARCHAR(8) NOT NULL DEFAULT 'ASC' CHECK (direction IN ('ASC', 'DESC')),
    lower_limit REAL,
    upper_limit REAL,
    rollover_value REAL,
    decimal_places INTEGER NOT NULL DEFAULT 2,
    is_mandatory INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    last_reading_at DATETIME,
    last_logical_value REAL,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 会员账户: 全渠道会员主账户（OneID），以 party 为个人身份底座，订单/POS 只存 member_ref=member_no
CREATE TABLE IF NOT EXISTS member_accounts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_no VARCHAR(32) NOT NULL,
    party_id INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'merged', 'frozen', 'closed')),
    merged_into_member_id INTEGER,
    tier_id INTEGER,
    tier_valid_until DATETIME,
    growth_total REAL NOT NULL DEFAULT 0,
    points_balance REAL NOT NULL DEFAULT 0,
    primary_phone VARCHAR(32),
    primary_phone_hash VARCHAR(64),
    register_channel VARCHAR(32) NOT NULL CHECK (register_channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
    register_shop_id INTEGER,
    home_location_id INTEGER,
    register_at DATETIME NOT NULL,
    last_active_at DATETIME,
    remark VARCHAR(500),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (merged_into_member_id) REFERENCES member_accounts(id),
    FOREIGN KEY (tier_id) REFERENCES member_tiers(id),
    FOREIGN KEY (home_location_id) REFERENCES locations(id)
)

-- 会员归属留痕: 会员门店/员工归属事件留痕（只追加；bind/rebind/release）
CREATE TABLE IF NOT EXISTS member_attributions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL,
    action VARCHAR(16) NOT NULL CHECK (action IN ('bind', 'rebind', 'release')),
    shop_id INTEGER NOT NULL,
    staff_ref VARCHAR(100),
    channel VARCHAR(32) NOT NULL DEFAULT 'global' CHECK (channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('member_register', 'pos_transaction', 'manual')),
    source_doc_id VARCHAR(64),
    reason VARCHAR(200),
    biz_key VARCHAR(128) NOT NULL,
    occurred_at DATETIME NOT NULL,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (member_id) REFERENCES member_accounts(id),
    FOREIGN KEY (shop_id) REFERENCES locations(id)
)

-- 会员渠道能力矩阵: 平台权益能力矩阵（未配置默认 unsupported，不承诺全渠道全权益通）
CREATE TABLE IF NOT EXISTS member_channel_capabilities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_code VARCHAR(32) NOT NULL CHECK (channel_code IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
    capability VARCHAR(24) NOT NULL CHECK (capability IN ('identity_bind', 'points_sync', 'tier_sync', 'coupon_sync', 'stored_value_sync', 'order_history_read')),
    support_status VARCHAR(16) NOT NULL DEFAULT 'unsupported' CHECK (support_status IN ('supported', 'limited', 'unsupported')),
    limitation_note VARCHAR(255),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 会员同意授权: 会员同意/授权当前态表（每次变更写 audit_logs）
CREATE TABLE IF NOT EXISTS member_consents (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL,
    consent_type VARCHAR(32) NOT NULL CHECK (consent_type IN ('privacy_policy', 'membership_terms', 'marketing_sms', 'marketing_push', 'marketing_email', 'platform_data_sharing')),
    channel VARCHAR(32) NOT NULL DEFAULT 'global' CHECK (channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
    status VARCHAR(16) NOT NULL DEFAULT 'granted' CHECK (status IN ('granted', 'revoked')),
    policy_version VARCHAR(32) NOT NULL,
    evidence_ref VARCHAR(255),
    granted_at DATETIME NOT NULL,
    revoked_at DATETIME,
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (member_id) REFERENCES member_accounts(id)
)

-- 会员积分成长账本: 会员积分/成长单点账本（只追加；余额与成长累计派生自账本）
CREATE TABLE IF NOT EXISTS member_growth_ledgers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL,
    change_type VARCHAR(16) NOT NULL CHECK (change_type IN ('earn', 'redeem', 'expire', 'adjust', 'reverse')),
    points_delta REAL NOT NULL DEFAULT 0,
    growth_delta REAL NOT NULL DEFAULT 0,
    biz_key VARCHAR(128) NOT NULL,
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN ('sales_order', 'retail_transaction', 'sales_return', 'retail_return', 'manual', 'expire_job')),
    source_doc_id INTEGER,
    calc_basis TEXT,
    occurred_at DATETIME NOT NULL,
    expires_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'posted' CHECK (status IN ('posted', 'expired', 'reversed')),
    remark VARCHAR(200),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (member_id) REFERENCES member_accounts(id)
)

-- 会员渠道身份: 会员渠道身份/归并键（唯一性真源），不存明文，仅存哈希与掩码
CREATE TABLE IF NOT EXISTS member_identities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL,
    identity_type VARCHAR(16) NOT NULL CHECK (identity_type IN ('phone', 'unionid', 'openid', 'member_card', 'platform_member')),
    identity_value_hash VARCHAR(64) NOT NULL,
    identity_value_mask VARCHAR(64) NOT NULL,
    channel VARCHAR(32) NOT NULL DEFAULT 'global' CHECK (channel IN ('global', 'pos', 'web', 'miniprogram', 'taobao', 'tmall', 'jd', 'douyin', 'pdd', 'wechat_shop', 'xhs', 'kuaishou', 'dewu')),
    shop_id INTEGER,
    external_member_no VARCHAR(64),
    is_primary INTEGER NOT NULL DEFAULT 0,
    verified_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'unbound', 'replaced')),
    unbind_reason VARCHAR(200),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (member_id) REFERENCES member_accounts(id),
    FOREIGN KEY (shop_id) REFERENCES channel_shops(id)
)

-- 会员合并日志: 会员合并/拆分/解绑审计日志（只追加；unmerge 还原依据）
CREATE TABLE IF NOT EXISTS member_merge_logs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action VARCHAR(16) NOT NULL CHECK (action IN ('merge', 'unmerge', 'unbind')),
    survivor_member_id INTEGER NOT NULL,
    merged_member_id INTEGER,
    identity_ids TEXT,
    reason VARCHAR(200) NOT NULL,
    operator_id INTEGER,
    snapshot TEXT,
    occurred_at DATETIME NOT NULL,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (survivor_member_id) REFERENCES member_accounts(id),
    FOREIGN KEY (merged_member_id) REFERENCES member_accounts(id)
)

-- 会员等级配置: 会员等级定义（rank/min_growth/有效期/权益展示），默认只升不降
CREATE TABLE IF NOT EXISTS member_tiers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tier_code VARCHAR(32) NOT NULL,
    name VARCHAR(50) NOT NULL,
    rank INTEGER NOT NULL,
    min_growth REAL NOT NULL DEFAULT 0,
    validity_months INTEGER,
    downgrade_enabled INTEGER NOT NULL DEFAULT 0,
    benefits TEXT,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    description VARCHAR(500),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 菜单: 系统菜单配置，由BO元数据驱动。
菜单 = 通用页面组件 × 对象(s) + config

设计原则：
1. 菜单与BO通过 bo_bindings 声明关联
2. required_permissions 从 bo_bindings 自动推导
3. 支持 SAP PFCG 风格的菜单-权限联动

CREATE TABLE IF NOT EXISTS menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code VARCHAR(200) UNIQUE NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(500),
    page_type VARCHAR(200) NOT NULL DEFAULT 'object_list' CHECK (page_type IN ('object_list', 'object_detail', 'multi_object_hub', 'custom_page', 'dashboard', 'report', 'rule_center', 'worklist', '')),
    object_types TEXT,
    primary_object_type VARCHAR(100),
    bo_bindings TEXT,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    data_permission_hint TEXT,
    page_config TEXT,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    color VARCHAR(50),
    description VARCHAR(500),
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    show_in_sidebar INTEGER DEFAULT 1,
    auto_generated INTEGER DEFAULT 0
)

-- 菜单权限: 菜单访问权限配置，控制用户可见的菜单项
CREATE TABLE IF NOT EXISTS menu_permissions (
    menu_code VARCHAR(200) UNIQUE NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200) NOT NULL,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    data_permission_hint TEXT,
    created_at DATETIME,
    updated_at DATETIME
)

-- 消息历史: 校验/规则/导入/动作产生的消息历史（E/W/I/S，按事务追溯）
CREATE TABLE IF NOT EXISTS message_occurrences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id VARCHAR(100) NOT NULL,
    message_code VARCHAR(40) NOT NULL,
    message_type VARCHAR(1) NOT NULL CHECK (message_type IN ('E', 'W', 'I', 'S')),
    message_kind VARCHAR(20) NOT NULL DEFAULT 'feedback',
    disposition VARCHAR(20) NOT NULL DEFAULT 'info',
    error_code VARCHAR(40),
    text TEXT NOT NULL,
    params_json TEXT,
    object_type VARCHAR(100),
    object_id INTEGER,
    field_id VARCHAR(100),
    user_id INTEGER,
    source VARCHAR(20) NOT NULL,
    event_id INTEGER,
    audit_log_id INTEGER,
    acknowledged_at DATETIME,
    resolved_at DATETIME,
    expires_at DATETIME,
    dedupe_key VARCHAR(200),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 外派文书: 外派行政文书（派遣函 / 任职函 / 完税证明 / 许可回执；不含签证与许可证件本身）
CREATE TABLE IF NOT EXISTS mobility_documents (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    global_assignment_id INTEGER NOT NULL,
    doc_type VARCHAR(16) NOT NULL CHECK (doc_type IN ('secondment_letter', 'assignment_letter', 'tax_clearance', 'permit_receipt')),
    country_code VARCHAR(3),
    doc_no VARCHAR(128),
    issue_date DATETIME,
    expiry_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'valid', 'expiring', 'expired', 'rejected')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 通知投递: 变更事件的通知投递事实（每 事件×订阅×通道 一行，含重试状态机）
CREATE TABLE IF NOT EXISTS notification_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type VARCHAR(20) NOT NULL DEFAULT 'event' CHECK (source_type IN ('event', 'message')),
    source_id INTEGER,
    event_id INTEGER,
    message_occurrence_id INTEGER,
    subscription_id INTEGER,
    recipient_key VARCHAR(120) NOT NULL,
    rule_id VARCHAR(120),
    user_id INTEGER,
    connection_id INTEGER,
    channel VARCHAR(20) NOT NULL CHECK (channel IN ('in_app', 'webhook', 'im', 'email', 'sms')),
    target VARCHAR(500),
    target_type VARCHAR(200),
    direction VARCHAR(200),
    status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sending', 'delivered', 'failed', 'dead', 'skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_retry_at DATETIME,
    delivered_at DATETIME,
    message_id VARCHAR(64),
    payload_hash VARCHAR(64),
    business_state VARCHAR(20) DEFAULT 'none' CHECK (business_state IN ('none', 'accepted', 'disputed', 'rejected', 'in_progress')),
    receipt_type VARCHAR(20) DEFAULT 'none' CHECK (receipt_type IN ('none', 'transport', 'business', 'signed')),
    receipt_payload TEXT,
    signed INTEGER DEFAULT 0,
    received_at DATETIME,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (event_id) REFERENCES change_events(id),
    FOREIGN KEY (message_occurrence_id) REFERENCES message_occurrences(id),
    FOREIGN KEY (subscription_id) REFERENCES change_subscriptions(id),
    FOREIGN KEY (connection_id) REFERENCES integration_connection(id)
)

-- 编号序列: 单据编号规则（pattern 单一真源；当前值存平台 _sequences）
CREATE TABLE IF NOT EXISTS number_sequences (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(50) NOT NULL,
    pattern VARCHAR(80) NOT NULL,
    scope_fields TEXT,
    date_field VARCHAR(30) DEFAULT 'order_date',
    start_value INTEGER NOT NULL DEFAULT 1,
    on_exhaust VARCHAR(200) NOT NULL DEFAULT 'error' CHECK (on_exhaust IN ('error', 'extend')),
    preview VARCHAR(40),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 对象变更日志: HCM 对象字段级变更留痕（创建 / 修改 / 结束 / 更正），双时间戳
CREATE TABLE IF NOT EXISTS object_change_log (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type VARCHAR(32) NOT NULL CHECK (entity_type IN ('employment', 'assignment', 'position', 'org_unit', 'probation')),
    entity_id INTEGER NOT NULL,
    change_type VARCHAR(16) NOT NULL CHECK (change_type IN ('create', 'update', 'end', 'correct')),
    field_name VARCHAR(64),
    before_value TEXT,
    after_value TEXT,
    effective_date DATETIME NOT NULL,
    effective_sequence INTEGER NOT NULL DEFAULT 1,
    applied_at DATETIME NOT NULL,
    actor VARCHAR(64) NOT NULL,
    reason_code VARCHAR(32),
    process_instance_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 职业健康检查: 职业健康检查头（含准入结论）
CREATE TABLE IF NOT EXISTS occupational_health_exams (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    exam_type VARCHAR(16) NOT NULL CHECK (exam_type IN ('pre_employment', 'periodic', 'post_transfer', 'exit')),
    exam_date DATETIME NOT NULL,
    valid_until DATETIME NOT NULL,
    fitness VARCHAR(24) NOT NULL CHECK (fitness IN ('fit', 'fit_with_restriction', 'unfit')),
    restriction_note VARCHAR(256),
    institution VARCHAR(128),
    is_occupational_disease INTEGER DEFAULT 0,
    document_id INTEGER,
    process_instance_id INTEGER,
    remark VARCHAR(512),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 职业健康检查危害因素: 职业健康检查的暴露危害因素行
CREATE TABLE IF NOT EXISTS occupational_health_exam_factors (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exam_id INTEGER NOT NULL,
    factor_code VARCHAR(64) NOT NULL,
    result VARCHAR(16),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- Offer: 录用通知（Offer 审批/签发/接受/拒绝/过期/撤回 + 修订版本链）
CREATE TABLE IF NOT EXISTS offers (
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
)

-- Offer 修订: Offer 版本快照（append-only，审批以该快照为准）
CREATE TABLE IF NOT EXISTS offer_revisions (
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
)

-- 工序资源要求: 工序的资源要求（组/资源 + 角色 + 数量 + 技能等级 + 提前期）
CREATE TABLE IF NOT EXISTS operation_resource_requirements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id INTEGER NOT NULL,
    resource_group_id INTEGER,
    resource_id INTEGER,
    role VARCHAR(200) NOT NULL DEFAULT 'labor' CHECK (role IN ('machine', 'labor', 'tool', 'vehicle', 'external')),
    qty REAL NOT NULL DEFAULT 1,
    usage_per_unit REAL,
    usage_uom_id INTEGER,
    required_skill_id INTEGER,
    min_level INTEGER,
    is_primary INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 1,
    lead_time_days INTEGER,
    substitute_group VARCHAR(40),
    replacement_group VARCHAR(40),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (operation_id) REFERENCES work_definition_operations(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (required_skill_id) REFERENCES skills(id),
    FOREIGN KEY (usage_uom_id) REFERENCES uoms(id)
)

-- 全渠道规则配置: 审单/路由/拆合/赠品/售后/超时重派/结算归属/会员成长 规则配置（condition/action DSL）
CREATE TABLE IF NOT EXISTS order_processing_rules (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_key VARCHAR(64) NOT NULL,
    name VARCHAR(100) NOT NULL,
    rule_type VARCHAR(24) NOT NULL CHECK (rule_type IN ('review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch', 'settlement', 'member_earn', 'validate')),
    channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'b2b', 'retail', 'ecommerce')),
    shop_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    condition TEXT NOT NULL,
    action TEXT NOT NULL,
    is_stop_on_match INTEGER NOT NULL DEFAULT 0,
    valid_from DATETIME,
    valid_to DATETIME,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    description VARCHAR(500),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 组织: 组织（Org），用于组织用户和实现委托管理
CREATE TABLE IF NOT EXISTS orgs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(100) NOT NULL,
    code VARCHAR(50) NOT NULL,
    org_kind VARCHAR(32) NOT NULL DEFAULT 'operating_unit' CHECK (org_kind IN ('legal_entity', 'operating_unit', 'team', 'hcm_org')),
    org_subtype VARCHAR(32) NOT NULL DEFAULT 'department' CHECK (org_subtype IN ('company', 'division', 'department', 'business_unit', 'other', 'team')),
    org_type VARCHAR(200) NOT NULL DEFAULT 'department' CHECK (org_type IN ('department', 'team', 'division', 'company')),
    org_scope VARCHAR(200) DEFAULT 'internal',
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    parent_id INTEGER,
    manager_id INTEGER,
    description VARCHAR(500),
    default_inventory_location_id INTEGER,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES orgs(id)
)

-- 组织调整单: 组织调整单头（生效版本与组织调整唯一入口）
CREATE TABLE IF NOT EXISTS org_adjustments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    adjustment_no VARCHAR(40) NOT NULL,
    title VARCHAR(200) NOT NULL,
    effective_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'published', 'cancelled')),
    scope_entities VARCHAR(16) NOT NULL DEFAULT 'org' CHECK (scope_entities IN ('org', 'org_unit', 'mixed')),
    reason TEXT,
    compensates_adjustment_id INTEGER,
    retry_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_attempt_at DATETIME,
    submitted_by INTEGER,
    submitted_at DATETIME,
    approved_by INTEGER,
    approved_at DATETIME,
    published_by INTEGER,
    published_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, adjustment_no),
    FOREIGN KEY (compensates_adjustment_id) REFERENCES org_adjustments(id)
)

-- 组织调整单明细: 组织调整单明细（调整项类型/目标/前后快照/应用结果）
CREATE TABLE IF NOT EXISTS org_adjustment_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    adjustment_id INTEGER NOT NULL,
    item_type VARCHAR(32) NOT NULL CHECK (item_type IN ('create_org', 'update_org', 'deactivate_org', 'activate_org', 'move_parent', 'change_manager', 'change_subtype', 'publish_hierarchy')),
    target_entity VARCHAR(16) NOT NULL CHECK (target_entity IN ('org', 'org_unit')),
    target_id INTEGER,
    payload_json TEXT,
    before_json TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'applied', 'failed', 'skipped')),
    error_message TEXT,
    applied_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (adjustment_id) REFERENCES org_adjustments(id)
)

-- 组织数据权限: 组织的数据访问权限
CREATE TABLE IF NOT EXISTS org_data_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    resource_type VARCHAR(200) NOT NULL,
    resource_id INTEGER NOT NULL,
    permission_level VARCHAR(200) NOT NULL,
    inherit_to_children INTEGER DEFAULT 1,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 组织历史版本: 组织实体历史版本（append-only；生效区间半开且不重叠）
CREATE TABLE IF NOT EXISTS org_entity_versions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_entity VARCHAR(16) NOT NULL CHECK (org_entity IN ('org', 'org_unit')),
    org_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    adjustment_id INTEGER,
    adjustment_item_id INTEGER,
    code VARCHAR(64),
    name VARCHAR(200),
    org_kind VARCHAR(32),
    org_subtype VARCHAR(32),
    parent_id INTEGER,
    status VARCHAR(16),
    manager_ref INTEGER,
    attributes_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (adjustment_id) REFERENCES org_adjustments(id)
)

-- 组织职能: 组织职能映射（一个 org 可兼具多个职能；唯一写入方 org_function_service）
CREATE TABLE IF NOT EXISTS org_functions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    function_type VARCHAR(50) NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME,
    effective_to DATETIME
)

-- 人事组织层级: 人事组织祖先-后代闭包关系，按生效日保留组织重组历史
CREATE TABLE IF NOT EXISTS org_hierarchy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ancestor_id INTEGER NOT NULL,
    descendant_id INTEGER NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    effective_sequence INTEGER DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 组织层级闭包: 组织层级祖先-后代闭包缓存（仅 OrgHierarchyService 发布事务重建）
CREATE TABLE IF NOT EXISTS org_hierarchy_closures (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hierarchy_id INTEGER NOT NULL,
    version_id INTEGER NOT NULL,
    ancestor_entity VARCHAR(16) NOT NULL CHECK (ancestor_entity IN ('org', 'org_unit')),
    ancestor_id INTEGER NOT NULL,
    descendant_entity VARCHAR(16) NOT NULL CHECK (descendant_entity IN ('org', 'org_unit')),
    descendant_id INTEGER NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (version_id) REFERENCES org_hierarchy_versions(id)
)

-- 组织层级定义: 组织层级定义（按 purpose 管理的层级树配置）
CREATE TABLE IF NOT EXISTS org_hierarchy_defs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    purpose VARCHAR(32) NOT NULL CHECK (purpose IN ('security', 'management', 'reporting', 'procurement', 'establishment')),
    scope_entity VARCHAR(16) NOT NULL CHECK (scope_entity IN ('org', 'org_unit')),
    is_default INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (created_by) REFERENCES users(id)
)

-- 组织层级节点: 组织层级版本节点（同版本单父、无环、depth<=10；仅 OrgHierarchyService 写）
CREATE TABLE IF NOT EXISTS org_hierarchy_nodes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hierarchy_id INTEGER NOT NULL,
    version_id INTEGER NOT NULL,
    org_entity VARCHAR(16) NOT NULL CHECK (org_entity IN ('org', 'org_unit')),
    org_id INTEGER NOT NULL,
    parent_org_id INTEGER,
    tree_order INTEGER NOT NULL DEFAULT 0,
    is_root INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (hierarchy_id) REFERENCES org_hierarchy_defs(id),
    FOREIGN KEY (version_id) REFERENCES org_hierarchy_versions(id)
)

-- 组织层级版本: 组织层级版本（草稿/已发布/已归档；半开生效区间）
CREATE TABLE IF NOT EXISTS org_hierarchy_versions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hierarchy_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
    published_at DATETIME,
    published_by INTEGER,
    change_note VARCHAR(500),
    adjustment_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (hierarchy_id) REFERENCES org_hierarchy_defs(id)
)

-- 法人主体: 法人主体面：恒取 org_kind='legal_entity' 的 org（候选集口径由视图 SQL 结构强制）
CREATE VIEW IF NOT EXISTS org_legal_entity AS SELECT o.id, o.code, o.name, o.org_type, o.parent_id, o.manager_id, o.status,
       o.tenant_id AS tenant_id
FROM orgs o
WHERE o.org_kind = 'legal_entity'


-- 组织成员: 组织成员关系（原 user_group_member.yaml, Plan A 迁移）
CREATE TABLE IF NOT EXISTS org_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    source VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (source IN ('derived', 'manual', 'exception')),
    source_assignment_id INTEGER,
    effective_from DATETIME,
    effective_to DATETIME,
    access_mode VARCHAR(20) NOT NULL DEFAULT 'write' CHECK (access_mode IN ('read', 'write')),
    is_manager INTEGER DEFAULT 0,
    joined_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 组织角色分派: 组织角色分派（组织负责人/管理角色；区间生效）
CREATE TABLE IF NOT EXISTS org_role_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_entity VARCHAR(16) NOT NULL CHECK (org_entity IN ('org', 'org_unit')),
    org_id INTEGER NOT NULL,
    role_code VARCHAR(32) NOT NULL CHECK (role_code IN ('manager')),
    assignee_type VARCHAR(16) NOT NULL CHECK (assignee_type IN ('employee', 'user')),
    assignee_id INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 销售组织: 销售组织面：恒取具备 sales 职能的 org（候选集口径由视图 SQL 结构强制）
CREATE VIEW IF NOT EXISTS org_sales_org AS SELECT o.id, o.code, o.name, o.org_type, o.status,
       o.tenant_id AS tenant_id
FROM orgs o
WHERE EXISTS (
  SELECT 1 FROM org_functions f
  WHERE f.org_id = o.id AND f.function_type = 'sales'
)


-- 人事组织: 人事组织（HCM 主数据），通过 security_org_id 映射到安全组织 orgs
CREATE TABLE IF NOT EXISTS org_unit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    org_type VARCHAR(32) NOT NULL CHECK (org_type IN ('company', 'business_unit', 'division', 'department', 'team')),
    parent_id INTEGER,
    legal_entity_id INTEGER,
    manager_employee_id INTEGER,
    security_org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 加班认定记录: 加班认定结果（认定分钟数、倍率快照、补偿方式、来源与状态）
CREATE TABLE IF NOT EXISTS overtime_records (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    request_id INTEGER,
    approved_minutes INTEGER NOT NULL DEFAULT 0,
    ot_type VARCHAR(16) NOT NULL CHECK (ot_type IN ('WEEKDAY', 'REST_DAY', 'HOLIDAY')),
    rate REAL NOT NULL,
    comp_type VARCHAR(16) NOT NULL CHECK (comp_type IN ('PAY', 'COMP_TIME')),
    source VARCHAR(16) NOT NULL DEFAULT 'AUTO' CHECK (source IN ('REQUEST', 'AUTO')),
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'CONFIRMED' CHECK (status IN ('CONFIRMED', 'REVERSED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (request_id) REFERENCES overtime_requests(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 加班申请: 加班申请单（日期、申请时长、加班类型、事由、补偿方式、审批状态）
CREATE TABLE IF NOT EXISTS overtime_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    planned_minutes INTEGER NOT NULL,
    ot_type VARCHAR(16) NOT NULL CHECK (ot_type IN ('WEEKDAY', 'REST_DAY', 'HOLIDAY')),
    comp_type VARCHAR(16) NOT NULL DEFAULT 'PAY' CHECK (comp_type IN ('PAY', 'COMP_TIME')),
    reason VARCHAR(500),
    org_id INTEGER,
    status VARCHAR(16) NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 包装规格: 包装层级规格模板（层级×数量×容器）
CREATE TABLE IF NOT EXISTS pack_specs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    item_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    mixing_constraint TEXT,
    remark VARCHAR(255),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 包装规格层级行: 包装层级行（层级×数量×容器类型）
CREATE TABLE IF NOT EXISTS pack_spec_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pack_spec_id INTEGER NOT NULL,
    level INTEGER NOT NULL,
    parent_level INTEGER,
    container_type_id INTEGER,
    uom_id INTEGER NOT NULL,
    qty_per_parent REAL NOT NULL,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (container_type_id) REFERENCES container_types(id)
)

-- 身份主体: 身份锚（party）：组织 / 个人的统一身份记录；org 记录经 source='org' 进入本轴（1:1）
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'organization' CHECK (party_type IN ('organization', 'person')),
    source VARCHAR(30),
    org_id INTEGER,
    service_start_date DATETIME,
    merged_into_party_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 往来单位地址: 往来单位在特定地址角色下引用的地址（收货 / 收票 / 售达）
CREATE TABLE IF NOT EXISTS party_addresses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    address_id INTEGER NOT NULL,
    role VARCHAR(200) NOT NULL CHECK (role IN ('sold_to', 'ship_to', 'bill_to')),
    is_default INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (address_id) REFERENCES addresses(id)
)

-- 身份档案（对外）: 对外档案面：恒排除 source='org' 的内部组织表示（口径由视图 SQL 结构强制）
CREATE VIEW IF NOT EXISTS party_archive AS SELECT id, code, name, party_type, source, org_id, status,
       tenant_id AS tenant_id
FROM parties
WHERE COALESCE(source, '') <> 'org'


-- 业务伙伴属性值: 业务伙伴属性值——描述性/分析性属性的类型化值列（一行一列非空，多值用 seq 区分）
CREATE TABLE IF NOT EXISTS party_attribute_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 0,
    party_id INTEGER NOT NULL,
    attribute_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    value_text TEXT,
    value_number REAL,
    value_boolean INTEGER,
    value_date DATETIME,
    value_datetime DATETIME,
    description TEXT,
    created_at DATETIME,
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (attribute_id) REFERENCES attribute_definitions(id)
)

-- 业务伙伴组: 业务伙伴组（树形分类对象，被业务伙伴关系引用；role_scope 标注客户/供应商适用范围）
CREATE TABLE IF NOT EXISTS party_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    role_scope VARCHAR(30) NOT NULL CHECK (role_scope IN ('customer', 'vendor', 'both')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    parent_id INTEGER,
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES party_groups(id)
)

-- 内部治理台账: 内部治理台账面：取 source='org' 且该 org 当前具备我方主体职能（法人 / 管理单元）的内部组织表示（经 org 维度范围注入过滤）
CREATE VIEW IF NOT EXISTS party_internal AS SELECT p.id, p.code, p.name, p.party_type, p.source, p.org_id, p.status,
       p.tenant_id AS tenant_id
FROM parties p
WHERE p.source = 'org'
  AND EXISTS (
    SELECT 1 FROM orgs o
    WHERE o.id = p.org_id
      AND (
        o.org_kind IN ('legal_entity')
        OR o.org_subtype IN ('business_unit')
        OR EXISTS (
          SELECT 1 FROM org_functions f
          WHERE f.org_id = p.org_id
            AND f.function_type IN ('management_unit')
        )
      )
  )


-- 业务伙伴关系: 客户 / 供应商关系实例（party₁ 我方 — party₂ 对手；单表 + role，一实例一角色）
CREATE TABLE IF NOT EXISTS party_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party1_id INTEGER NOT NULL,
    party2_id INTEGER NOT NULL,
    role VARCHAR(30) NOT NULL CHECK (role IN ('customer', 'vendor')),
    internal_mark VARCHAR(30) NOT NULL CHECK (internal_mark IN ('internal', 'external')),
    le_org_id INTEGER,
    group_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    lifecycle_stage VARCHAR(20) CHECK (lifecycle_stage IN ('registered', 'prospective', 'temporary', 'qualified', 'suspended', 'blacklisted', 'exited')),
    lifecycle_changed_at DATETIME,
    lifecycle_changed_by VARCHAR(64),
    lifecycle_reason TEXT,
    lifecycle_reason_code VARCHAR(40),
    temporary_valid_from DATETIME,
    temporary_valid_to DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (party1_id) REFERENCES parties(id),
    FOREIGN KEY (party2_id) REFERENCES parties(id),
    FOREIGN KEY (le_org_id) REFERENCES orgs(id),
    FOREIGN KEY (group_id) REFERENCES party_groups(id)
)

-- 税务登记: 业务伙伴税务登记号（按国家 + 税种，至多一个主号）
CREATE TABLE IF NOT EXISTS party_tax_registrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    country_id INTEGER NOT NULL,
    tax_type VARCHAR(200) NOT NULL CHECK (tax_type IN ('vat', 'gst', 'sales_tax', 'excise', 'customs_duty', 'other')),
    registration_number VARCHAR(60) NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (country_id) REFERENCES regions(id)
)

-- 付款条件: 付款条件（账期规则头：基准日 + 截止日顺延；分期与折扣见行）
CREATE TABLE IF NOT EXISTS payment_terms (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(100) NOT NULL,
    basis_date_rule VARCHAR(200) NOT NULL DEFAULT 'invoice_date' CHECK (basis_date_rule IN ('invoice_date', 'delivery_date', 'order_date', 'month_end')),
    cutoff_day INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 付款条件分期: 付款条件分期行（百分比 / 月偏移 / 固定日 / 天偏移 / 现金折扣）
CREATE TABLE IF NOT EXISTS payment_term_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payment_term_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    percentage REAL NOT NULL DEFAULT 100,
    offset_months INTEGER NOT NULL DEFAULT 0,
    fixed_day_of_month INTEGER,
    offset_days INTEGER NOT NULL DEFAULT 0,
    discount_percent REAL,
    discount_days INTEGER,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id)
)

-- 薪资导出方案: 薪资导出方案（目标系统列映射、缺省币种、文件格式与小数位）
CREATE TABLE IF NOT EXISTS payroll_export_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    target_system VARCHAR(32) NOT NULL DEFAULT 'GENERIC_CSV' CHECK (target_system IN ('GENERIC_CSV', 'SAP_HCM', 'WORKDAY', 'YONYOU', 'KINGDEE')),
    currency_id INTEGER,
    file_format VARCHAR(16) NOT NULL DEFAULT 'CSV' CHECK (file_format IN ('CSV', 'XLSX', 'JSON')),
    column_mapping_json TEXT NOT NULL,
    quantity_decimal_places INTEGER NOT NULL DEFAULT 4,
    amount_decimal_places INTEGER NOT NULL DEFAULT 2,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (currency_id) REFERENCES currencies(id)
)

-- 工资项: 工资项字典（外部系统外码 + 考勤输入项映射 + 金额口径分类）
CREATE TABLE IF NOT EXISTS payroll_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(16) NOT NULL DEFAULT 'EARNING' CHECK (category IN ('EARNING', 'DEDUCTION', 'EMPLOYER_COST', 'STATISTIC')),
    source_item_code VARCHAR(64),
    unit VARCHAR(16) CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')),
    calc_type VARCHAR(16) NOT NULL DEFAULT 'INPUT' CHECK (calc_type IN ('FIXED', 'INPUT', 'COMPUTED')),
    is_taxable INTEGER NOT NULL DEFAULT 1,
    is_si_base INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 100,
    is_pre_tax INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 薪资周期: 薪资周期（发薪周期区间、发薪日与锁定/导出状态机）
CREATE TABLE IF NOT EXISTS payroll_periods (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_code VARCHAR(40) NOT NULL,
    pay_frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY' CHECK (pay_frequency IN ('MONTHLY', 'SEMI_MONTHLY', 'BIWEEKLY', 'WEEKLY', 'HOURLY')),
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    pay_date DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'LOCKED', 'EXPORTED', 'CLOSED')),
    closed_at DATETIME,
    exported_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 薪资结果批次: 外部薪资系统结果回传批次（对账、发布与撤销的状态机头）
CREATE TABLE IF NOT EXISTS payroll_result_batches (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    payroll_period_id INTEGER NOT NULL,
    source_system VARCHAR(20) NOT NULL CHECK (source_system IN ('GENERIC_CSV', 'SAP_HCM', 'WORKDAY', 'YONYOU', 'KINGDEE')),
    source_batch_no VARCHAR(64) NOT NULL,
    attendance_payroll_input_id INTEGER,
    currency_id INTEGER NOT NULL,
    employee_count INTEGER NOT NULL DEFAULT 0,
    gross_total REAL NOT NULL DEFAULT 0,
    deduction_total REAL NOT NULL DEFAULT 0,
    net_total REAL NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'IMPORTED' CHECK (status IN ('IMPORTED', 'RECONCILED', 'PUBLISHED', 'REVOKED')),
    reconcile_summary_json TEXT,
    override_reason VARCHAR(200),
    source_file_hash VARCHAR(64),
    imported_at DATETIME NOT NULL,
    published_at DATETIME,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (payroll_period_id) REFERENCES payroll_periods(id),
    FOREIGN KEY (attendance_payroll_input_id) REFERENCES attendance_payroll_inputs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 薪资结果明细: 薪资结果批次的工资项明细（外部口径快照，金额唯一源）
CREATE TABLE IF NOT EXISTS payroll_result_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    employee_no VARCHAR(40) NOT NULL,
    item_code VARCHAR(64) NOT NULL,
    item_name VARCHAR(200) NOT NULL,
    category VARCHAR(20) NOT NULL CHECK (category IN ('EARNING', 'DEDUCTION', 'EMPLOYER_COST', 'STATISTIC')),
    quantity REAL,
    unit VARCHAR(16) CHECK (unit IN ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')),
    amount REAL NOT NULL,
    currency VARCHAR(3) NOT NULL,
    cost_center_code VARCHAR(64),
    source_line_no INTEGER,
    payslip_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES payroll_result_batches(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (payslip_id) REFERENCES payslips(id)
)

-- 工资条: 员工工资条发布快照（周期/币种/三额快照，批次状态投影）
CREATE TABLE IF NOT EXISTS payslips (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    period_code VARCHAR(40) NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    currency VARCHAR(3) NOT NULL,
    gross_amount REAL NOT NULL DEFAULT 0,
    deduction_amount REAL NOT NULL DEFAULT 0,
    net_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'PUBLISHED' CHECK (status IN ('PUBLISHED', 'REVOKED')),
    published_at DATETIME NOT NULL,
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES payroll_result_batches(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 评估周期: 绩效评估周期（时间范围/模板/组织范围/状态）
CREATE TABLE IF NOT EXISTS performance_cycles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    cycle_type VARCHAR(20) NOT NULL CHECK (cycle_type IN ('ANNUAL', 'SEMI_ANNUAL', 'QUARTERLY', 'PROBATION', 'PROJECT', 'CUSTOM')),
    template_id INTEGER NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'CLOSED', 'CANCELLED')),
    description TEXT,
    started_at DATETIME,
    closed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (template_id) REFERENCES performance_templates(id)
)

-- 绩效反馈: 绩效反馈（随时/请求/评审内，三档可见性）
CREATE TABLE IF NOT EXISTS performance_feedbacks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_employee_id INTEGER NOT NULL,
    provider_employee_id INTEGER NOT NULL,
    review_id INTEGER,
    feedback_type VARCHAR(20) NOT NULL CHECK (feedback_type IN ('ANYTIME', 'REQUESTED', 'REVIEW')),
    status VARCHAR(20) NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'SUBMITTED', 'DECLINED')),
    visibility VARCHAR(20) NOT NULL DEFAULT 'PUBLIC' CHECK (visibility IN ('PUBLIC', 'MANAGER_ONLY', 'CONFIDENTIAL')),
    body TEXT,
    requested_by_user_id INTEGER,
    requested_at DATETIME,
    due_date DATETIME,
    submitted_at DATETIME,
    decline_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id)
)

-- 绩效评审: 员工绩效评审（8 状态流程 + 分数/评级/校准投影）
CREATE TABLE IF NOT EXISTS performance_reviews (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_no VARCHAR(32) NOT NULL,
    cycle_id INTEGER NOT NULL,
    template_id INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    assignment_id INTEGER,
    org_id INTEGER,
    position_id INTEGER,
    manager_employee_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK', 'PENDING_APPROVAL', 'SHARED', 'COMPLETED', 'CANCELLED')),
    calculated_score REAL,
    overall_score REAL,
    rating_level_id INTEGER,
    override_reason TEXT,
    calibrated_level_id INTEGER,
    self_submitted_at DATETIME,
    manager_submitted_at DATETIME,
    shared_at DATETIME,
    acknowledged_at DATETIME,
    completed_at DATETIME,
    cancelled_at DATETIME,
    cancel_reason TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (cycle_id) REFERENCES performance_cycles(id),
    FOREIGN KEY (template_id) REFERENCES performance_templates(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id)
)

-- 评审项: 评审项（目标/能力快照 + 权重）
CREATE TABLE IF NOT EXISTS performance_review_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id INTEGER NOT NULL,
    section_id INTEGER NOT NULL,
    item_type VARCHAR(20) NOT NULL CHECK (item_type IN ('GOAL', 'COMPETENCY')),
    ref_id INTEGER NOT NULL,
    title_snapshot VARCHAR(200) NOT NULL,
    description_snapshot TEXT,
    target_snapshot REAL,
    actual_snapshot REAL,
    unit_snapshot VARCHAR(32),
    weight REAL NOT NULL DEFAULT 1.0,
    sort_order INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id),
    FOREIGN KEY (section_id) REFERENCES performance_template_sections(id)
)

-- 评审参与者: 评审 360 参与者（角色 + 状态 + 拒绝原因）
CREATE TABLE IF NOT EXISTS performance_review_participants (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id INTEGER NOT NULL,
    participant_employee_id INTEGER NOT NULL,
    role_code VARCHAR(20) NOT NULL CHECK (role_code IN ('PEER', 'MENTOR', 'CUSTOMER', 'MATRIX_MANAGER')),
    status VARCHAR(20) NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED', 'IN_PROGRESS', 'SUBMITTED', 'DECLINED', 'CANCELLED')),
    requested_at DATETIME,
    due_at DATETIME,
    submitted_at DATETIME,
    decline_reason VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id)
)

-- 评审评分: 评审项评分（角色 + 评级档 + 评论）
CREATE TABLE IF NOT EXISTS performance_review_ratings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    rater_role VARCHAR(20) NOT NULL CHECK (rater_role IN ('SELF', 'MANAGER', 'PARTICIPANT')),
    rater_employee_id INTEGER NOT NULL,
    participant_id INTEGER,
    rating_level_id INTEGER,
    comment TEXT,
    rated_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (review_id) REFERENCES performance_reviews(id),
    FOREIGN KEY (item_id) REFERENCES performance_review_items(id)
)

-- 评估模板: 绩效评估模板（量表 + 计分方式 + 流程开关）
CREATE TABLE IF NOT EXISTS performance_templates (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    description TEXT,
    template_type VARCHAR(20) NOT NULL CHECK (template_type IN ('ANNUAL', 'SEMI_ANNUAL', 'QUARTERLY', 'PROBATION', 'PROJECT', 'CUSTOM')),
    scale_id INTEGER NOT NULL,
    calc_method VARCHAR(20) NOT NULL DEFAULT 'WEIGHTED_AVERAGE' CHECK (calc_method IN ('WEIGHTED_AVERAGE', 'MANUAL')),
    is_self_eval_enabled INTEGER NOT NULL DEFAULT 1,
    is_participant_enabled INTEGER NOT NULL DEFAULT 0,
    is_approval_required INTEGER NOT NULL DEFAULT 0,
    is_employee_ack_required INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'ARCHIVED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (scale_id) REFERENCES rating_scales(id)
)

-- 模板分区: 绩效模板分区（目标/能力/总体评语 + 权重）
CREATE TABLE IF NOT EXISTS performance_template_sections (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    section_type VARCHAR(20) NOT NULL CHECK (section_type IN ('GOAL', 'COMPETENCY', 'SUMMARY')),
    name VARCHAR(120) NOT NULL,
    weight REAL,
    sort_order INTEGER DEFAULT 10,
    is_required INTEGER NOT NULL DEFAULT 1,
    is_visible_to_employee INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (template_id) REFERENCES performance_templates(id)
)

-- 功能权限: 系统功能权限定义，控制用户对资源的操作能力
CREATE TABLE IF NOT EXISTS permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    resource_type VARCHAR(200),
    action VARCHAR(200),
    description TEXT,
    resource_id INTEGER,
    scope VARCHAR(200) DEFAULT 'all'
)

-- 权限包: 预定义的权限组合包，支持一键分配功能权限+数据权限+菜单权限
CREATE TABLE IF NOT EXISTS permission_bundles (
    bundle_code VARCHAR(200) UNIQUE NOT NULL,
    bundle_name VARCHAR(200) NOT NULL,
    description TEXT,
    menu_permissions TEXT,
    function_permissions TEXT,
    data_permission_template TEXT,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME
)

-- 权限资源: 权限资源 (view over permissions table)
CREATE TABLE IF NOT EXISTS permissions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(100),
    name VARCHAR(200),
    description VARCHAR(500),
    resource_type VARCHAR(100),
    created_at DATETIME,
    updated_at DATETIME
)

-- 权限资源继承: 权限资源继承规则 (view over data_permission_rules)
CREATE TABLE IF NOT EXISTS data_permission_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_id INTEGER,
    resource_type VARCHAR(100),
    resource_id INTEGER,
    rule_type VARCHAR(50),
    created_at DATETIME,
    updated_at DATETIME
)

-- 条件权限规则: 基于条件的动态权限规则，支持维度过滤和条件匹配
CREATE TABLE IF NOT EXISTS permission_rules (
    permission_set_id INTEGER NOT NULL,
    resource_type VARCHAR(200) NOT NULL,
    condition TEXT NOT NULL,
    permission_level VARCHAR(200) NOT NULL DEFAULT 'read',
    is_denied INTEGER DEFAULT 0,
    inherit_to_children INTEGER DEFAULT 1,
    propagate_to_parents INTEGER DEFAULT 1,
    analysis_mode VARCHAR(200),
    created_at DATETIME,
    created_by INTEGER,
    updated_at DATETIME
)

-- 权限集: 权限集，用于基于权限集的访问控制（PBAC）
CREATE TABLE IF NOT EXISTS permission_sets (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    is_active INTEGER DEFAULT 1 CHECK (is_active IN ('1', '0')),
    is_system INTEGER DEFAULT 0 CHECK (is_system IN ('1', '0')),
    created_at DATETIME,
    user_count INTEGER,
    menu_count INTEGER,
    permission_count INTEGER,
    data_perm_count INTEGER
)

-- 权限集数据权限: 权限集级别的数据访问权限配置，控制权限集可访问的资源实例范围
CREATE TABLE IF NOT EXISTS permission_set_data_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    resource_type VARCHAR(200) NOT NULL,
    resource_id INTEGER NOT NULL,
    permission_level VARCHAR(200) DEFAULT 'read',
    inherit_to_children INTEGER DEFAULT 1,
    created_at DATETIME,
    created_by INTEGER
)

-- 权限集维度范围: 权限集的管理维度范围声明，是权限推导的入口。
CREATE TABLE IF NOT EXISTS permission_set_dimension_scopes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    dimension_code VARCHAR(100) NOT NULL,
    dimension_values TEXT NOT NULL,
    inherit_children INTEGER DEFAULT 1,
    scope_mode VARCHAR(200) DEFAULT 'include' CHECK (scope_mode IN ('include', 'exclude', 'all'))
)

-- 权限集维度范围 (复数视图): 权限集维度范围列表视图 (alias of permission_set_dimension_scope)
CREATE TABLE IF NOT EXISTS permission_set_dimension_scopes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER,
    dimension_code VARCHAR(100),
    dimension_values TEXT,
    inherit_children INTEGER DEFAULT 1,
    scope_mode VARCHAR(200) DEFAULT 'include',
    created_at DATETIME,
    updated_at DATETIME
)

-- 权限集权限: 权限集与权限的多对多关联
CREATE TABLE IF NOT EXISTS permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL,
    granted INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME
)

-- 银行账户: 自然人银行账户（加密存储；多值 + 生效区间）
CREATE TABLE IF NOT EXISTS person_bank_accounts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    bank_country VARCHAR(3) NOT NULL,
    bank_name VARCHAR(200) NOT NULL,
    account_no_encrypted TEXT NOT NULL,
    account_no_hash VARCHAR(64) NOT NULL,
    account_no_last4 VARCHAR(8),
    routing_no VARCHAR(64),
    iban TEXT,
    iban_last4 VARCHAR(8),
    swift VARCHAR(64),
    currency_code VARCHAR(3) NOT NULL,
    account_purpose VARCHAR(16) DEFAULT 'salary' CHECK (account_purpose IN ('salary', 'reimbursement', 'allowance')),
    is_primary INTEGER DEFAULT 0,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, account_no_hash)
)

-- 档案变更明细: 员工档案变更申请的字段级明细（对象 / 字段 / 新值 / 并发令牌）
CREATE TABLE IF NOT EXISTS person_change_request_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_line_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    target_object VARCHAR(32) NOT NULL CHECK (target_object IN ('person_profile', 'person_contact', 'dependent')),
    target_id INTEGER,
    change_action VARCHAR(16) NOT NULL CHECK (change_action IN ('create', 'update')),
    field_name VARCHAR(64),
    new_value TEXT,
    base_version INTEGER,
    apply_status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (apply_status IN ('pending', 'applied', 'failed')),
    applied_at DATETIME,
    remark VARCHAR(256),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (request_line_id) REFERENCES service_request_lines(id)
)

-- 联系方式: 自然人联系方式（多值 + 生效区间；PII 载体）
CREATE TABLE IF NOT EXISTS person_contacts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    contact_type VARCHAR(32) NOT NULL CHECK (contact_type IN ('mobile', 'email', 'current_address', 'registered_address', 'mailing_address', 'emergency_phone')),
    value VARCHAR(512) NOT NULL,
    country_code VARCHAR(3),
    is_primary INTEGER DEFAULT 0,
    is_verified INTEGER DEFAULT 0,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 人员文档: 自然人通用证明性文书（可配置类型 + 附件引用）
CREATE TABLE IF NOT EXISTS person_documents (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    document_type_code VARCHAR(64) NOT NULL,
    document_no VARCHAR(128),
    issue_date DATETIME,
    expiry_date DATETIME,
    issuing_authority VARCHAR(200),
    document_ref VARCHAR(512) NOT NULL,
    status VARCHAR(16) DEFAULT 'active' CHECK (status IN ('draft', 'active', 'expired', 'revoked')),
    approval_instance_id INTEGER,
    is_sensitive INTEGER DEFAULT 0,
    verify_code VARCHAR(32),
    template_code VARCHAR(64),
    source_request_id INTEGER,
    issued_for_purpose VARCHAR(64),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, source_request_id)
)

-- 人员文档类型: 人员文档类型注册表（编号前缀 / 有效期 / 模板 / 分类 / 自助可用性）
CREATE TABLE IF NOT EXISTS person_document_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(100) NOT NULL,
    category VARCHAR(32) NOT NULL DEFAULT 'certificate' CHECK (category IN ('certificate', 'contract', 'other')),
    number_prefix VARCHAR(16) NOT NULL,
    validity_months INTEGER,
    template_code VARCHAR(64) NOT NULL,
    is_self_service INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 人员证件: 自然人专用证件（加密存储 + 到期管理）
CREATE TABLE IF NOT EXISTS person_identifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL,
    id_type VARCHAR(32) NOT NULL CHECK (id_type IN ('national_id', 'passport', 'driver_license', 'work_permit', 'residence_permit', 'visa')),
    id_number_encrypted TEXT NOT NULL,
    id_number_hash VARCHAR(64) NOT NULL,
    id_number_last4 VARCHAR(8),
    issuing_country VARCHAR(3) NOT NULL,
    issue_date DATETIME NOT NULL,
    expiry_date DATETIME,
    issue_place VARCHAR(200),
    is_multi_entry INTEGER DEFAULT 0,
    status VARCHAR(16) DEFAULT 'active' CHECK (status IN ('active', 'expired', 'revoked', 'lost')),
    verified_at DATETIME,
    verified_by INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, id_number_hash)
)

-- 个人档案: person 私有档案（PII 专属载体）：party_type='person' 的 1:1 扩展档案；独立权限域
CREATE TABLE IF NOT EXISTS person_profiles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(32),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, party_id)
)

-- 人员技能持有: 人员技能持有记录（统一挂 party；含等级、有效期、验证与复核口径）
CREATE TABLE IF NOT EXISTS person_skills (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    declared_level INTEGER,
    level_source VARCHAR(20) NOT NULL DEFAULT 'self_declared' CHECK (level_source IN ('self_declared', 'evidence_computed', 'hr_adjusted', 'migrated')),
    acquired_date DATETIME NOT NULL,
    expiry_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'unverified' CHECK (status IN ('unverified', 'valid', 'expiring', 'expired', 'revoked', 'suspended')),
    verification_status VARCHAR(16) NOT NULL DEFAULT 'not_verified' CHECK (verification_status IN ('not_verified', 'pending', 'verified', 'failed')),
    verification_source VARCHAR(16) CHECK (verification_source IN ('self', 'hr', 'issuer', 'third_party')),
    verified_at DATETIME,
    verified_by INTEGER,
    next_review_date DATETIME,
    source VARCHAR(16) NOT NULL DEFAULT 'self_report' CHECK (source IN ('self_report', 'recruiting', 'training', 'interface', 'migration')),
    evidence_ref VARCHAR(512),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 人员技能证据: 人员技能结构化证据（类型/等级/权重/状态）
CREATE TABLE IF NOT EXISTS person_skill_evidences (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_skill_id INTEGER NOT NULL,
    holder_party_id INTEGER NOT NULL,
    evidence_type VARCHAR(24) NOT NULL CHECK (evidence_type IN ('certificate', 'assessment', 'course', 'project', 'work_history', 'endorsement_manager', 'endorsement_peer', 'other')),
    title VARCHAR(200) NOT NULL,
    issuer VARCHAR(200),
    evidence_date DATETIME NOT NULL,
    evidence_level INTEGER NOT NULL,
    weight REAL NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected', 'expired')),
    source_system VARCHAR(32),
    source_ref VARCHAR(128),
    file_ref VARCHAR(512),
    verified_by INTEGER,
    verified_at DATETIME,
    reject_reason VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 计件记录: 计件产量事实（单价快照 + 服务端计算金额；期间计件工资率读时派生）
CREATE TABLE IF NOT EXISTS piece_rate_records (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    org_id INTEGER,
    item_id INTEGER,
    process_code VARCHAR(64),
    work_order_id INTEGER,
    work_order_operation_id INTEGER,
    time_entry_id INTEGER,
    source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL' CHECK (source_type IN ('MES', 'WORK_REPORT', 'MANUAL')),
    origin_key VARCHAR(120) NOT NULL,
    good_qty REAL NOT NULL,
    defect_qty REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL,
    amount REAL NOT NULL,
    price_origin VARCHAR(16) NOT NULL DEFAULT 'INPUT' CHECK (price_origin IN ('RULE', 'INPUT')),
    rule_id INTEGER,
    rule_version INTEGER,
    rule_snapshot_json TEXT,
    minutes INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'CONFIRMED', 'REVERSED')),
    reversal_of_id INTEGER,
    retro_of_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (employee_id) REFERENCES employees(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id),
    FOREIGN KEY (work_order_operation_id) REFERENCES work_order_operations(id),
    FOREIGN KEY (time_entry_id) REFERENCES time_entries(id)
)

-- 计件单价规则: 计件单价规则（工序优先 > 物料，组织优先，有效期不覆盖即不命中；阶梯按件分段计价）
CREATE TABLE IF NOT EXISTS piece_rate_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(128) NOT NULL,
    work_definition_operation_id INTEGER,
    item_id INTEGER,
    process_code VARCHAR(64),
    base_price REAL NOT NULL,
    tier_mode VARCHAR(16) NOT NULL DEFAULT 'NONE' CHECK (tier_mode IN ('NONE', 'MARGINAL')),
    priority INTEGER NOT NULL DEFAULT 100,
    version INTEGER NOT NULL DEFAULT 1,
    effective_from DATETIME,
    effective_to DATETIME,
    org_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'ARCHIVED')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_definition_operation_id) REFERENCES work_definition_operations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 计件单价阶梯: 计件规则的阶梯分段（仅 MARGINAL 模式生效；超出分段按 factor 乘算）
CREATE TABLE IF NOT EXISTS piece_rate_rule_tiers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    from_qty REAL NOT NULL,
    factor REAL NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (rule_id) REFERENCES piece_rate_rules(id)
)

-- 计件稽核预警: 计件稽核预警（批次快照的库内副本：最低工资 / 产量突增 / 重复工序 / 规则歧义 / 工序偏差）
CREATE TABLE IF NOT EXISTS piece_rate_warnings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    batch_id INTEGER,
    employee_id INTEGER,
    work_date DATETIME,
    code VARCHAR(64) NOT NULL CHECK (code IN ('PIECE_RATE_BELOW_MIN_WAGE', 'PIECE_QTY_SPIKE', 'PIECE_DUP_PROCESS', 'PIECE_RULE_AMBIGUOUS', 'PIECE_QTY_MISMATCH_OPERATION')),
    severity VARCHAR(16) NOT NULL DEFAULT 'WARN' CHECK (severity IN ('WARN', 'BLOCK')),
    actual_value REAL,
    threshold_value REAL,
    detail_json TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (batch_id) REFERENCES attendance_payroll_inputs(id),
    FOREIGN KEY (employee_id) REFERENCES employees(id)
)

-- 岗位: 岗位主数据（HCM），任职与权限集绑定的锚点
CREATE TABLE IF NOT EXISTS position (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    title VARCHAR(200) NOT NULL,
    org_unit_id INTEGER NOT NULL,
    reports_to_position_id INTEGER,
    job_family_code VARCHAR(64),
    job_grade_code VARCHAR(64),
    location_id INTEGER,
    fte_capacity REAL NOT NULL DEFAULT 1.0,
    headcount_limit INTEGER NOT NULL DEFAULT 1,
    hiring_status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (hiring_status IN ('open', 'frozen', 'closed')),
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 岗位汇报线: 岗位汇报线边（直属/矩阵/项目；区间生效只追加与结束区间）
CREATE TABLE IF NOT EXISTS position_hierarchy_edges (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hierarchy_type_code VARCHAR(32) NOT NULL CHECK (hierarchy_type_code IN ('reports_to', 'matrix', 'project')),
    position_id INTEGER NOT NULL,
    reports_to_position_id INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (position_id) REFERENCES position(id),
    FOREIGN KEY (reports_to_position_id) REFERENCES position(id)
)

-- 岗位权限集绑定: 岗位与权限集的多对多绑定（席位即权限来源）
CREATE TABLE IF NOT EXISTS position_permission_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id INTEGER NOT NULL,
    permission_set_id INTEGER NOT NULL,
    created_at DATETIME,
    created_by INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 定价确定规则: 定价确定规则——按销售组织 / 单据类型 / 基准日决定价目表、定价过程与查找序列
CREATE TABLE IF NOT EXISTS pricing_determinations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(100) NOT NULL,
    sales_org_id INTEGER,
    order_type_id INTEGER,
    rate_table_id INTEGER,
    calc_procedure_id INTEGER NOT NULL,
    lookup_sequence_id INTEGER,
    currency VARCHAR(3),
    seq INTEGER NOT NULL DEFAULT 100,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (order_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (rate_table_id) REFERENCES rate_tables(id),
    FOREIGN KEY (calc_procedure_id) REFERENCES calc_procedures(id),
    FOREIGN KEY (lookup_sequence_id) REFERENCES lookup_sequences(id)
)

-- 计价期: 计价期——按单据日期或固定区间取均价的期间定义
CREATE TABLE IF NOT EXISTS pricing_periods (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    period_type VARCHAR(200) NOT NULL DEFAULT 'shipment_date' CHECK (period_type IN ('shipment_date', 'receipt_date', 'invoice_date', 'fixed_range')),
    start_offset INTEGER NOT NULL DEFAULT 0,
    end_offset INTEGER NOT NULL DEFAULT 0,
    average_basis VARCHAR(200) NOT NULL DEFAULT 'average' CHECK (average_basis IN ('close', 'average', 'first', 'last')),
    rounding VARCHAR(20) CHECK (rounding IN ('none', 'round', 'ceil', 'floor', 'half_up', 'half_even', 'toward_zero', 'away_from_zero')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 打印绑定: 单据类型 × 作用域 × 条件 → 模板（默认 + 优先级；不引入规则引擎）
CREATE TABLE IF NOT EXISTS print_bindings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bo_code VARCHAR(200) NOT NULL,
    type_code VARCHAR(200) NOT NULL DEFAULT '',
    scope_type VARCHAR(200) DEFAULT 'system',
    scope_id VARCHAR(200),
    condition_json TEXT NOT NULL DEFAULT '{}',
    priority INTEGER NOT NULL DEFAULT 100,
    template_id INTEGER NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 打印记录: 一次打印 = 一条记录 + 一个归档附件；重打 = 新记录指向同一附件
CREATE TABLE IF NOT EXISTS print_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bo_code VARCHAR(200) NOT NULL,
    type_code VARCHAR(200) NOT NULL DEFAULT '',
    doc_id VARCHAR(200) NOT NULL,
    doc_no VARCHAR(200),
    doc_rev VARCHAR(200),
    template_id INTEGER NOT NULL,
    template_version INTEGER NOT NULL,
    trigger VARCHAR(200) NOT NULL,
    is_formal INTEGER NOT NULL DEFAULT 0,
    is_reprint INTEGER NOT NULL DEFAULT 0,
    print_seq INTEGER NOT NULL DEFAULT 0,
    watermark VARCHAR(200) NOT NULL DEFAULT 'NONE',
    attachment_id INTEGER,
    payload_hash VARCHAR(200),
    job_run_id VARCHAR(200),
    status VARCHAR(200) NOT NULL,
    error_code VARCHAR(200),
    error_message TEXT,
    operator_id VARCHAR(200) NOT NULL,
    operator_name VARCHAR(200) NOT NULL,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 打印模板: 单据打印模板版本（HTML+CSS 资源；变量白名单发布时冻结；发布后只读）
CREATE TABLE IF NOT EXISTS print_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bo_code VARCHAR(200) NOT NULL,
    type_code VARCHAR(200) NOT NULL DEFAULT '',
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    version INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL,
    html TEXT NOT NULL,
    css TEXT DEFAULT '',
    variables_json TEXT NOT NULL,
    paper_size VARCHAR(200) DEFAULT 'A4',
    orientation VARCHAR(200) DEFAULT 'portrait',
    margin_top REAL DEFAULT 10,
    margin_right REAL DEFAULT 10,
    margin_bottom REAL DEFAULT 10,
    margin_left REAL DEFAULT 10,
    scope_type VARCHAR(200) DEFAULT 'system',
    scope_id VARCHAR(200),
    effective_from VARCHAR(200),
    effective_to VARCHAR(200),
    created_by VARCHAR(200) NOT NULL,
    created_at DATETIME NOT NULL,
    published_at DATETIME,
    archived_at DATETIME,
    field_set VARCHAR(200) NOT NULL DEFAULT '',
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 试用期: 任职试用期记录（评审 / 延期 / 不通过），挂 assignment
CREATE TABLE IF NOT EXISTS probation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    start_date DATETIME NOT NULL,
    review_date DATETIME NOT NULL,
    end_date DATETIME,
    outcome VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (outcome IN ('pending', 'passed', 'extended', 'failed')),
    extended_count INTEGER NOT NULL DEFAULT 0,
    reviewer_employee_id INTEGER,
    process_instance_id INTEGER,
    remark VARCHAR(512),
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    effective_sequence INTEGER DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 业务流程实例: 业务可见的流程实例（审批、待生效、执行、失败恢复的业务状态机）
CREATE TABLE IF NOT EXISTS process_instances (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    process_no VARCHAR(64) NOT NULL,
    process_type VARCHAR(24) NOT NULL DEFAULT 'onboarding' CHECK (process_type IN ('onboarding', 'offboarding', 'transfer', 'mobility', 'external_onboarding', 'external_offboarding', 'other')),
    title VARCHAR(200) NOT NULL,
    subject_party_id INTEGER,
    state VARCHAR(24) NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'in_progress', 'pending_approval', 'approved', 'approved_waiting', 'processing', 'failed', 'completed', 'rejected', 'withdrawn', 'reactivated', 'corrected', 'reversed')),
    effective_date DATETIME,
    failed_step VARCHAR(128),
    is_retryable INTEGER DEFAULT 0,
    state_changed_at DATETIME,
    completed_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, process_no)
)

-- 过程指令: 工序的过程指令（文本指令 / 结构化操作参数，单表双形态）
CREATE TABLE IF NOT EXISTS process_instructions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    instruction_kind VARCHAR(40) NOT NULL DEFAULT 'text' CHECK (instruction_kind IN ('text', 'parameter')),
    title VARCHAR(128),
    content TEXT,
    parameter_code VARCHAR(40),
    parameter_name VARCHAR(128),
    data_type VARCHAR(40) CHECK (data_type IN ('numeric', 'text', 'boolean', 'date')),
    uom_id INTEGER,
    target_value VARCHAR(200),
    min_value VARCHAR(200),
    max_value VARCHAR(200),
    direction VARCHAR(40) CHECK (direction IN ('set', 'collect')),
    resource_id INTEGER,
    is_required INTEGER NOT NULL DEFAULT 0,
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (operation_id) REFERENCES work_definition_operations(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (resource_id) REFERENCES resources(id)
)

-- 生产任务事实: 生产工序任务的报工头（三量 / 报废原因 / 处置 / 资源与检验回链）
CREATE TABLE IF NOT EXISTS production_tasks (
    task_id VARCHAR(200) NOT NULL,
    operation_id INTEGER NOT NULL,
    batch_policy VARCHAR(30) NOT NULL DEFAULT 'own_each' CHECK (batch_policy IN ('own_each', 'same_number_as_primary', 'none')),
    scrap_reason_code VARCHAR(40),
    disposition VARCHAR(20) CHECK (disposition IN ('scrap', 'rework', 'reverse_to_ready')),
    resource_id INTEGER,
    resource_group_id INTEGER,
    inspection_id INTEGER,
    source_task_id VARCHAR(200),
    qty_good REAL NOT NULL DEFAULT 0,
    qty_rejected REAL NOT NULL DEFAULT 0,
    qty_scrapped REAL NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, task_id)
)

-- 生产报工明细: 按产出行记录的三量明细（合格 / 返工 / 报废）与批次
CREATE TABLE IF NOT EXISTS production_task_outputs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id VARCHAR(200) NOT NULL,
    output_line_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    batch_id INTEGER,
    qty_good REAL NOT NULL DEFAULT 0,
    qty_rejected REAL NOT NULL DEFAULT 0,
    qty_scrapped REAL NOT NULL DEFAULT 0,
    scrap_reason_code VARCHAR(40),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 生产版本: 生产版本——物料 + 工厂 ↔ BOM + 工艺路线 + 有效期 + 批量区间 + 优先级
CREATE TABLE IF NOT EXISTS production_versions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(60) NOT NULL,
    item_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    bom_id INTEGER,
    work_definition_id INTEGER NOT NULL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    lot_min REAL NOT NULL DEFAULT 0,
    lot_max REAL,
    priority INTEGER NOT NULL DEFAULT 1,
    locked INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'obsolete')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (bom_id) REFERENCES item_structures(id),
    FOREIGN KEY (work_definition_id) REFERENCES work_definitions(id)
)

-- 项目: 项目（商务层归集对象；挂载销售订单 / 订单行 / 计划行）
CREATE TABLE IF NOT EXISTS projects (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_no VARCHAR(30) NOT NULL,
    name VARCHAR(200) NOT NULL,
    project_type_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive', 'pending_close', 'closed', 'cancelled')),
    org_id INTEGER NOT NULL,
    customer_account_id INTEGER,
    manager_user_id INTEGER,
    start_date DATETIME,
    end_date DATETIME,
    budget_amount REAL,
    design_mode VARCHAR(200) NOT NULL DEFAULT 'standard' CHECK (design_mode IN ('standard', 'engineered')),
    currency_id INTEGER,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, project_no),
    FOREIGN KEY (project_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (manager_user_id) REFERENCES users(id)
)

-- 项目结构基线: 项目结构基线指针（项目 × 物料 × 用途 × 替代号 → 结构版本 + 哈希）
CREATE TABLE IF NOT EXISTS project_structure_baselines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    usage VARCHAR(200) NOT NULL DEFAULT 'production',
    alternative_no INTEGER NOT NULL DEFAULT 1,
    structure_id INTEGER NOT NULL DEFAULT 0,
    baseline_hash VARCHAR(64) NOT NULL,
    captured_at DATETIME NOT NULL,
    note VARCHAR(255),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (item_id) REFERENCES items(id)
)

-- 项目活动: 项目活动（计划层 WBS 节点；只产需求不产动作）
CREATE TABLE IF NOT EXISTS project_tasks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    parent_task_id INTEGER,
    task_no VARCHAR(30) NOT NULL,
    name VARCHAR(200) NOT NULL,
    task_type VARCHAR(200) NOT NULL DEFAULT 'activity' CHECK (task_type IN ('phase', 'work_package', 'activity')),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'planned', 'in_progress', 'done', 'cancelled')),
    planned_start DATETIME,
    planned_end DATETIME,
    percent_complete REAL DEFAULT 0,
    owner_user_id INTEGER,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (parent_task_id) REFERENCES project_tasks(id)
)

-- 项目活动依赖: 项目活动依赖边（FS / SS / FF / SF + lag）
CREATE TABLE IF NOT EXISTS project_task_dependencies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    predecessor_task_id INTEGER NOT NULL,
    successor_task_id INTEGER NOT NULL,
    dependency_type VARCHAR(200) NOT NULL DEFAULT 'FS' CHECK (dependency_type IN ('FS', 'SS', 'FF', 'SF')),
    lag_minutes INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (predecessor_task_id) REFERENCES project_tasks(id),
    FOREIGN KEY (successor_task_id) REFERENCES project_tasks(id)
)

-- 促销活动: 促销活动头（编码、名称、渠道、时间窗、状态、审批单引用）
CREATE TABLE IF NOT EXISTS promotions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(200) NOT NULL,
    channel VARCHAR(20) NOT NULL DEFAULT 'all' CHECK (channel IN ('all', 'pos', 'online_pickup', 'marketplace')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'active', 'expired', 'revoked')),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME NOT NULL,
    approval_request_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (approval_request_id) REFERENCES process_instances(id)
)

-- 促销规则: 促销规则（规则类型、并发模式、优先级、门槛/优惠 JSON、参数契约版本、规则版本）
CREATE TABLE IF NOT EXISTS promotion_rules (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type VARCHAR(30) NOT NULL CHECK (type IN ('amount_off', 'percent_off', 'buy_x_get_y', 'nth_discount', 'bundle_price', 'time_window_discount', 'member_price')),
    concurrency_mode VARCHAR(20) NOT NULL DEFAULT 'exclusive' CHECK (concurrency_mode IN ('exclusive', 'best_price')),
    priority INTEGER NOT NULL DEFAULT 100,
    condition TEXT,
    benefit TEXT NOT NULL,
    params_schema_version VARCHAR(20) NOT NULL DEFAULT 'v1',
    version INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 促销规则绑定: 促销活动 × 促销规则绑定（优先级、启停状态）
CREATE TABLE IF NOT EXISTS promotion_rule_bindings (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    promotion_id INTEGER NOT NULL,
    promotion_rule_id INTEGER NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (promotion_id) REFERENCES promotions(id)
)

-- 促销适用范围: 促销适用范围（范围类型 + 引用值；门店 / 商品 / 商品组外键为解析落地列）
CREATE TABLE IF NOT EXISTS promotion_scopes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    promotion_id INTEGER NOT NULL,
    scope_type VARCHAR(20) NOT NULL CHECK (scope_type IN ('store', 'store_group', 'store_type', 'item', 'item_group', 'category', 'member_tier')),
    scope_ref VARCHAR(64) NOT NULL,
    store_id INTEGER,
    item_id INTEGER,
    item_group_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (promotion_id) REFERENCES promotions(id),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id)
)

-- 采购合同: 采购合同头（承诺单据；行见 purchase_contract_line）
CREATE TABLE IF NOT EXISTS purchase_contracts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no VARCHAR(30) NOT NULL,
    contract_title VARCHAR(200),
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    supplier_site_id INTEGER,
    purchase_org_id INTEGER NOT NULL,
    purchase_legal_entity_id INTEGER,
    org_id INTEGER NOT NULL,
    project_id INTEGER,
    document_type_id INTEGER NOT NULL,
    contract_date DATETIME NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME NOT NULL,
    currency_id INTEGER NOT NULL,
    exchange_rate REAL,
    exchange_rate_type VARCHAR(20),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(10),
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    amount_limit REAL,
    min_release_amount REAL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'closed', 'terminated')),
    approved_by INTEGER,
    approved_at DATETIME,
    approval_status VARCHAR(20) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    over_release_mode VARCHAR(10) NOT NULL DEFAULT 'warn' CHECK (over_release_mode IN ('warn', 'block')),
    is_frozen INTEGER NOT NULL DEFAULT 0,
    terminated_reason VARCHAR(200),
    reopen_reason VARCHAR(200),
    previous_contract_id INTEGER,
    source_negotiation_id INTEGER,
    remark VARCHAR(500),
    version INTEGER NOT NULL DEFAULT 0,
    strategic_contract_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id),
    FOREIGN KEY (supplier_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (previous_contract_id) REFERENCES purchase_contracts(id),
    FOREIGN KEY (strategic_contract_id) REFERENCES contracts(id)
)

-- 采购合同行: 采购合同行（承诺量 / 价格 / 有效期的载体）
CREATE TABLE IF NOT EXISTS purchase_contract_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    description VARCHAR(200),
    uom_id INTEGER NOT NULL,
    measure VARCHAR(200) NOT NULL DEFAULT 'quantity' CHECK (measure IN ('quantity', 'value')),
    contract_qty REAL NOT NULL,
    contract_amount REAL DEFAULT 0,
    min_release_qty REAL DEFAULT 0,
    unit_price REAL,
    price_source VARCHAR(20) CHECK (price_source IN ('manual', 'agreement', 'quotation', 'rate_table', 'last_po', 'standard_cost')),
    rate_table_id INTEGER,
    source_response_line_id INTEGER,
    tax_code_id INTEGER,
    tax_rate_percent REAL,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    line_from DATETIME,
    line_to DATETIME,
    service_start_date DATETIME,
    service_end_date DATETIME,
    service_acceptance_required INTEGER NOT NULL DEFAULT 1,
    billing_method VARCHAR(30) CHECK (billing_method IN ('fixed_price', 'time_and_material', 'milestone')),
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    remark VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (contract_id) REFERENCES purchase_contracts(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (rate_table_id) REFERENCES rate_tables(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)

-- 采购合同期次计划: 采购合同期次计划（承诺区间 / 期次量或期次比例 / 里程碑类型）
CREATE TABLE IF NOT EXISTS purchase_contract_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_line_id INTEGER NOT NULL,
    period_from DATETIME NOT NULL,
    period_to DATETIME,
    planned_qty REAL,
    ratio_percent REAL,
    milestone_type VARCHAR(200),
    status VARCHAR(200) NOT NULL DEFAULT 'planned',
    invoice_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (contract_line_id) REFERENCES purchase_contract_lines(id)
)

-- 采购订单: 采购订单头（行见 purchase_order_line）
CREATE TABLE IF NOT EXISTS purchase_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no VARCHAR(30) NOT NULL,
    order_date DATETIME NOT NULL,
    project_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'confirmed', 'closed', 'cancelled')),
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    supplier_site_id INTEGER,
    supplier_reference_no VARCHAR(40),
    contact_party_id INTEGER,
    contact_name_text VARCHAR(80),
    contact_phone_text VARCHAR(40),
    org_id INTEGER NOT NULL,
    purchase_org_id INTEGER NOT NULL,
    purchase_legal_entity_id INTEGER,
    division_code VARCHAR(20),
    deliver_to_location_id INTEGER,
    currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1,
    exchange_rate_type VARCHAR(200) NOT NULL DEFAULT 'spot' CHECK (exchange_rate_type IN ('spot', 'corporate', 'user', 'fixed')),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(10),
    requested_date DATETIME,
    confirmed_date DATETIME,
    price_date DATETIME,
    header_discount_percent REAL NOT NULL DEFAULT 0,
    header_surcharge_percent REAL NOT NULL DEFAULT 0,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    approval_status VARCHAR(20) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected', 'withdrawn')),
    fulfillment_status VARCHAR(20) CHECK (fulfillment_status IN ('open', 'partially_received', 'received', 'closed')),
    fulfillment_derived_at DATETIME,
    description TEXT,
    contract_id INTEGER,
    origin_purchase_order_id INTEGER,
    origin_delivery_id INTEGER,
    return_reason TEXT,
    revision_no INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, order_no),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id),
    FOREIGN KEY (supplier_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (purchase_org_id) REFERENCES orgs(id),
    FOREIGN KEY (deliver_to_location_id) REFERENCES locations(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (contract_id) REFERENCES purchase_contracts(id)
)

-- 采购订单行: 采购订单行（物料 / 服务 / 资产 / 费用 / 委外行）
CREATE TABLE IF NOT EXISTS purchase_order_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    supplier_item_code VARCHAR(40),
    description VARCHAR(300),
    qty REAL NOT NULL,
    uom_id INTEGER,
    unit_price REAL,
    net_amount REAL NOT NULL DEFAULT 0,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    tax_code_id INTEGER,
    tax_base_amount REAL NOT NULL DEFAULT 0,
    tax_rate_percent REAL,
    tax_amount REAL NOT NULL DEFAULT 0,
    tax_recoverable INTEGER NOT NULL DEFAULT 1,
    non_recoverable_tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    requested_date DATETIME,
    deliver_to_location_id INTEGER,
    service_start_date DATETIME,
    service_end_date DATETIME,
    subcontract_fee_basis VARCHAR(20) CHECK (subcontract_fee_basis IN ('per_unit', 'per_batch')),
    component_issue_required INTEGER NOT NULL DEFAULT 0,
    subcontract_scope VARCHAR(20) CHECK (subcontract_scope IN ('whole_order', 'operation')),
    work_order_operation_id INTEGER,
    rework_responsibility VARCHAR(20) CHECK (rework_responsibility IN ('supplier', 'internal', 'customer')),
    asset_category_code VARCHAR(20),
    capitalization_flag INTEGER,
    capitalization_date DATETIME,
    service_acceptance_required INTEGER NOT NULL DEFAULT 1,
    service_value_limit REAL,
    service_progress_basis VARCHAR(200) NOT NULL DEFAULT 'qty' CHECK (service_progress_basis IN ('qty', 'amount', 'percent')),
    expense_account_code VARCHAR(32),
    cost_center_id INTEGER,
    price_source VARCHAR(20) CHECK (price_source IN ('manual', 'agreement', 'quotation', 'rate_table', 'last_po', 'standard_cost')),
    price_trace TEXT,
    source_quotation_line_id INTEGER,
    sourcing_rule_line_id INTEGER,
    pricing_mode VARCHAR(30) NOT NULL DEFAULT 'standalone' CHECK (pricing_mode IN ('standalone', 'bundle_price', 'component_price', 'base_plus_option')),
    contract_line_id INTEGER,
    parent_line_id INTEGER,
    component_no VARCHAR(20),
    configuration_id INTEGER,
    source_structure_id INTEGER,
    source_structure_line_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    fulfillment_status VARCHAR(20) CHECK (fulfillment_status IN ('open', 'partially_received', 'received', 'closed')),
    fulfillment_derived_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_id) REFERENCES purchase_orders(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id),
    FOREIGN KEY (deliver_to_location_id) REFERENCES locations(id),
    FOREIGN KEY (parent_line_id) REFERENCES purchase_order_lines(id),
    FOREIGN KEY (configuration_id) REFERENCES configurations(id),
    FOREIGN KEY (source_structure_id) REFERENCES item_structures(id),
    FOREIGN KEY (source_structure_line_id) REFERENCES item_structure_lines(id),
    FOREIGN KEY (contract_line_id) REFERENCES purchase_contract_lines(id),
    FOREIGN KEY (work_order_operation_id) REFERENCES work_order_operations(id)
)

-- 到货计划行: 采购订单到货计划行（承诺到货日 / 承诺量，一行多批次）
CREATE TABLE IF NOT EXISTS purchase_order_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    line_id INTEGER NOT NULL,
    schedule_no INTEGER NOT NULL,
    schedule_kind VARCHAR(20) NOT NULL DEFAULT 'delivery' CHECK (schedule_kind IN ('delivery', 'service')),
    deliver_to_location_id INTEGER,
    promised_date DATETIME NOT NULL,
    promised_qty REAL,
    promised_amount REAL,
    promised_percent REAL,
    status VARCHAR(20) NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'confirmed', 'completed', 'cancelled')),
    received_qty REAL,
    rejected_qty REAL DEFAULT 0,
    returned_qty REAL DEFAULT 0,
    completion_source VARCHAR(20) CHECK (completion_source IN ('receipt', 'manual', 'short_close')),
    completion_prev_status VARCHAR(20) CHECK (completion_prev_status IN ('planned', 'confirmed')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_id) REFERENCES purchase_orders(id),
    FOREIGN KEY (line_id) REFERENCES purchase_order_lines(id),
    FOREIGN KEY (deliver_to_location_id) REFERENCES locations(id)
)

-- 采购定价确定规则: 采购定价确定规则——按采购组织 / 单据类型 / 供应商 / 基准日决定采购价目表
CREATE TABLE IF NOT EXISTS purchase_pricing_determinations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    purchase_org_id INTEGER,
    document_type_id INTEGER,
    supplier_party_id INTEGER,
    base_date_from DATETIME,
    base_date_to DATETIME,
    seq INTEGER NOT NULL DEFAULT 10,
    rate_table_id INTEGER,
    agreement_scope VARCHAR(200) NOT NULL DEFAULT 'local',
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (purchase_org_id) REFERENCES orgs(id),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id),
    FOREIGN KEY (rate_table_id) REFERENCES rate_tables(id)
)

-- 资质品类: 供应商资质范围品类（参考主数据）
CREATE TABLE IF NOT EXISTS qualification_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 资质定义: 资质目录（定义层）：教育 / 执业许可 / 认证 / 安全 / 语言 / 技能证书
CREATE TABLE IF NOT EXISTS qualification_defs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    skill_id INTEGER,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(32) NOT NULL CHECK (category IN ('education', 'professional_license', 'certification', 'safety', 'language', 'skill_cert')),
    issuing_authority VARCHAR(200),
    country_code VARCHAR(3),
    validity_months INTEGER,
    reverification_cycle_months INTEGER,
    renewal_rule VARCHAR(32) DEFAULT 'none' CHECK (renewal_rule IN ('none', 'exam', 'training', 'ceu', 'employer_attest')),
    is_legally_required INTEGER DEFAULT 0,
    level_model TEXT,
    status VARCHAR(16) DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 资质证据: 资质持有记录的证据附件
CREATE TABLE IF NOT EXISTS qualification_evidences (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holding_id INTEGER NOT NULL,
    evidence_type VARCHAR(16) NOT NULL CHECK (evidence_type IN ('certificate_scan', 'verification_letter', 'exam_result', 'attendance')),
    document_ref VARCHAR(512) NOT NULL,
    captured_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 资质持有: 资质持有记录（统一挂 party；含验证与复核口径）
CREATE TABLE IF NOT EXISTS qualification_holdings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    holder_ref_id INTEGER,
    qualification_code VARCHAR(64) NOT NULL,
    certificate_no VARCHAR(128),
    level VARCHAR(32),
    issue_date DATETIME NOT NULL,
    expiry_date DATETIME,
    status VARCHAR(16) DEFAULT 'unverified' CHECK (status IN ('unverified', 'valid', 'expiring', 'expired', 'revoked', 'suspended')),
    verification_status VARCHAR(16) DEFAULT 'not_verified' CHECK (verification_status IN ('not_verified', 'pending', 'verified', 'failed')),
    verification_source VARCHAR(16) CHECK (verification_source IN ('self', 'hr', 'issuer', 'third_party')),
    verified_at DATETIME,
    verified_by INTEGER,
    next_review_date DATETIME,
    source VARCHAR(16) DEFAULT 'self_report' CHECK (source IN ('self_report', 'recruiting', 'training', 'interface', 'migration')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 资质要求: 资质要求（按作用域挂载，可随时间变化）
CREATE TABLE IF NOT EXISTS qualification_requirements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qualification_code VARCHAR(64) NOT NULL,
    scope_type VARCHAR(16) NOT NULL CHECK (scope_type IN ('job', 'position', 'assignment', 'org', 'project', 'external_engagement')),
    scope_id INTEGER NOT NULL,
    is_mandatory INTEGER DEFAULT 1,
    min_level VARCHAR(32),
    is_require_valid INTEGER DEFAULT 1,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 资质核验: 资质持有记录的核验流水
CREATE TABLE IF NOT EXISTS qualification_verifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holding_id INTEGER NOT NULL,
    method VARCHAR(16) NOT NULL CHECK (method IN ('self', 'hr', 'issuer', 'third_party')),
    result VARCHAR(16) NOT NULL CHECK (result IN ('pass', 'fail', 'inconclusive')),
    verifier_org VARCHAR(200),
    verified_at DATETIME NOT NULL,
    evidence_ref VARCHAR(512),
    notes TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 费率卡: 供应商费率卡（按供应商与有效期维护岗位费率，供派工与工时结算引用）
CREATE TABLE IF NOT EXISTS rate_cards (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rate_card_code VARCHAR(64) NOT NULL,
    rate_card_name VARCHAR(200) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    currency_code VARCHAR(3) NOT NULL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    description TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'expired', 'retired')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, rate_card_code)
)

-- 费率卡明细: 费率卡岗位费率行（岗位、技能等级、单价、费率单位与加班系数）
CREATE TABLE IF NOT EXISTS rate_card_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rate_card_id INTEGER NOT NULL,
    job_role VARCHAR(128) NOT NULL,
    skill_level VARCHAR(64),
    rate_amount REAL NOT NULL,
    rate_unit VARCHAR(16) NOT NULL DEFAULT 'hour' CHECK (rate_unit IN ('hour', 'day', 'milestone')),
    ot_multiplier REAL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 费率记录: 费率记录（业务别名：价目行 · 条件记录）——键组合下的费率值
CREATE TABLE IF NOT EXISTS rate_records (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(100) NOT NULL,
    rate_table_id INTEGER NOT NULL,
    key_schema_id INTEGER NOT NULL,
    keys TEXT NOT NULL,
    rate_type_id INTEGER NOT NULL,
    rate REAL,
    value REAL,
    valid_from DATETIME,
    valid_to DATETIME,
    currency VARCHAR(3),
    rate_unit VARCHAR(20),
    rate_qty REAL,
    scale TEXT,
    scale_semantic VARCHAR(20) CHECK (scale_semantic IN ('total', 'incremental')),
    scale_divisor VARCHAR(50),
    qty_from REAL,
    qty_to REAL,
    ship_to_location_id INTEGER,
    source_response_line_id INTEGER,
    exclude_bo VARCHAR(50),
    hit_policy VARCHAR(200) NOT NULL DEFAULT 'exclusive' CHECK (hit_policy IN ('exclusive', 'additive')),
    allocation_weight REAL,
    distribution_basis VARCHAR(32) NOT NULL DEFAULT 'none' CHECK (distribution_basis IN ('none', 'quantity', 'net_amount', 'weight', 'volume', 'amount')),
    priority INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 费率表: 费率表（业务别名：价目表）——费率记录的容器
CREATE TABLE IF NOT EXISTS rate_tables (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    type VARCHAR(30) CHECK (type IN ('standard', 'contract', 'promotion', 'quotation', 'quote', 'agreement', 'bpa', 'subcontract')),
    currency VARCHAR(3) NOT NULL,
    owner_org_id INTEGER,
    party_id INTEGER,
    scope_bo VARCHAR(200) NOT NULL DEFAULT 'sales_order',
    supplier_party_id INTEGER,
    source_negotiation_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code),
    FOREIGN KEY (party_id) REFERENCES parties(id)
)

-- 费率类型: 费率类型（业务别名：条件类型，配置对象）——决定一条费率怎么算
CREATE TABLE IF NOT EXISTS rate_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    rate_class VARCHAR(200) NOT NULL CHECK (rate_class IN ('price', 'discount_surcharge', 'tax', 'freight', 'statistical')),
    calc_type VARCHAR(200) NOT NULL DEFAULT 'percent' CHECK (calc_type IN ('percent', 'fixed', 'quantity', 'formula')),
    rate_source VARCHAR(200) NOT NULL DEFAULT 'rate_record' CHECK (rate_source IN ('rate_record', 'external_quote', 'formula')),
    sign VARCHAR(200) NOT NULL DEFAULT '+' CHECK (sign IN ('+', '-')),
    rounding VARCHAR(20) CHECK (rounding IN ('none', 'round', 'ceil', 'floor', 'half_up', 'half_even', 'toward_zero', 'away_from_zero')),
    numeric_field VARCHAR(50),
    display_scale VARCHAR(10),
    exclusion_group_id INTEGER,
    manual_allowed INTEGER NOT NULL DEFAULT 0,
    mandatory INTEGER NOT NULL DEFAULT 0,
    statistical INTEGER NOT NULL DEFAULT 0,
    lower_limit REAL,
    upper_limit REAL,
    lookup_sequence_id INTEGER,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 评分量表: 评分量表主档（code/name/status）
CREATE TABLE IF NOT EXISTS rating_scales (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    description TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 量表级别: 评分量表级别档位（数值/标签/校准分组）
CREATE TABLE IF NOT EXISTS rating_scale_levels (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scale_id INTEGER NOT NULL,
    score REAL NOT NULL,
    label VARCHAR(64) NOT NULL,
    description TEXT,
    band_code VARCHAR(10) CHECK (band_code IN ('LOW', 'MID', 'HIGH')),
    sort_order INTEGER DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (scale_id) REFERENCES rating_scales(id)
)

-- 原因码: 全局原因码字典（生产 / 质量 / 仓储 / 运输）
CREATE TABLE IF NOT EXISTS reason_codes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope VARCHAR(20) NOT NULL CHECK (scope IN ('production', 'quality', 'wms', 'transport', 'common', 'equipment', 'automation_task')),
    code VARCHAR(30) NOT NULL,
    name VARCHAR(100) NOT NULL,
    category VARCHAR(30) CHECK (category IN ('scrap', 'reject', 'deviation', 'downtime', 'exception')),
    description VARCHAR(255),
    is_active INTEGER NOT NULL DEFAULT 1,
    is_system INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER,
    created_at DATETIME,
    updated_at DATETIME
)

-- Rebate Accrual: 返利应计台账：已发生未兑现的返利余额；posted 仅表示计入余额台账，不代表总账过账。
CREATE TABLE IF NOT EXISTS rebate_accrual (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period VARCHAR(16) NOT NULL,
    accrual_type VARCHAR(16) NOT NULL CHECK (accrual_type IN ('periodic', 'delta', 'manual', 'initial', 'reversal')),
    amount REAL NOT NULL,
    currency VARCHAR(8) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'posted', 'reversed', 'cancelled')),
    posted_at DATETIME,
    reversed_at DATETIME,
    gl_batch_id VARCHAR(64),
    reversal_of_accrual_id INTEGER,
    calendar_id INTEGER,
    settlement_id INTEGER,
    fact_hash VARCHAR(64) NOT NULL,
    manual_reason TEXT,
    manual_by VARCHAR(64),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id),
    FOREIGN KEY (settlement_id) REFERENCES rebate_settlement(id)
)

-- Rebate Accrual Calendar: 返利应计日历：按合同 accrual_frequency 生成期间行；计提任务按 execution_date 挑单（TBD-11）。
CREATE TABLE IF NOT EXISTS rebate_accrual_calendars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period_code VARCHAR(16) NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'accrued', 'skipped', 'error')),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id)
)

-- Rebate Condition: 返利条件：合同下的结算/应计条件，复用 rate_type 与 rate_record（含 scale[]），不重复声明计算类型与阶梯算法。
CREATE TABLE IF NOT EXISTS rebate_condition (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    role VARCHAR(16) NOT NULL CHECK (role IN ('settlement', 'accrual')),
    rate_type_id INTEGER NOT NULL,
    rate_record_id INTEGER NOT NULL,
    estimate_rate REAL,
    estimate_type VARCHAR(16) CHECK (estimate_type IN ('percent', 'amount', 'none')),
    tax_inclusive INTEGER NOT NULL DEFAULT 0,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id),
    FOREIGN KEY (rate_type_id) REFERENCES rate_types(id),
    FOREIGN KEY (rate_record_id) REFERENCES rate_records(id)
)

-- Rebate Contract: 返利合同（计划对象 / 主数据）：承载返给谁、按什么量、按什么价、何时结；不挂 doc_flow、不参与单据链。
CREATE TABLE IF NOT EXISTS rebate_contract (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    contract_type_id INTEGER NOT NULL,
    direction VARCHAR(16) NOT NULL CHECK (direction IN ('customer', 'supplier')),
    name VARCHAR(200) NOT NULL,
    partner_id INTEGER NOT NULL,
    currency VARCHAR(8) NOT NULL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME NOT NULL,
    settlement_basis VARCHAR(24) NOT NULL CHECK (settlement_basis IN ('invoice_date', 'actual_ship_date', 'order_date', 'requested_ship_date')),
    accrual_basis VARCHAR(24) NOT NULL CHECK (accrual_basis IN ('invoice_date', 'receipt_date', 'actual_ship_date', 'order_date')),
    accrual_frequency VARCHAR(16) NOT NULL CHECK (accrual_frequency IN ('day', 'week', 'month', 'quarter', 'year')),
    tier_mode VARCHAR(16) NOT NULL CHECK (tier_mode IN ('whole_band', 'progressive')),
    achievement_mode VARCHAR(16) NOT NULL CHECK (achievement_mode IN ('retrospective', 'incremental')),
    partial_mode VARCHAR(16) NOT NULL CHECK (partial_mode IN ('cumulative', 'separate')),
    settlement_method VARCHAR(16) NOT NULL CHECK (settlement_method IN ('credit_note', 'ap_offset', 'cash')),
    rounding_mode VARCHAR(16) NOT NULL CHECK (rounding_mode IN ('half_up', 'half_even', 'down')),
    rounding_scale INTEGER NOT NULL DEFAULT 2,
    approval_required INTEGER NOT NULL DEFAULT 0,
    conversion_date_type VARCHAR(24) NOT NULL DEFAULT 'document_date' CHECK (conversion_date_type IN ('document_date', 'posting_date', 'settlement_date', 'fixed')),
    fixed_rate REAL,
    tax_inclusive INTEGER NOT NULL DEFAULT 0,
    tax_code_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'released', 'locked', 'closed', 'expired', 'cancelled')),
    version INTEGER NOT NULL DEFAULT 1,
    parent_version_id INTEGER,
    approved_at DATETIME,
    released_at DATETIME,
    closed_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_type_id) REFERENCES rebate_contract_type(id),
    FOREIGN KEY (partner_id) REFERENCES customer_accounts(id)
)

-- Rebate Contract Type: 返利合同类型（配置对象）：承载默认口径、默认算法、兑现方式与审批阈值；仅在创建合同时下沉，运行时不回读。
CREATE TABLE IF NOT EXISTS rebate_contract_type (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(128) NOT NULL,
    description TEXT,
    direction VARCHAR(16) NOT NULL CHECK (direction IN ('customer', 'supplier')),
    default_conversion_date_type VARCHAR(24) NOT NULL DEFAULT 'document_date' CHECK (default_conversion_date_type IN ('document_date', 'posting_date', 'settlement_date', 'fixed')),
    default_fixed_rate REAL,
    default_tax_code_id INTEGER,
    default_settlement_basis VARCHAR(24) NOT NULL CHECK (default_settlement_basis IN ('invoice_date', 'actual_ship_date', 'order_date', 'requested_ship_date')),
    default_accrual_basis VARCHAR(24) NOT NULL CHECK (default_accrual_basis IN ('invoice_date', 'receipt_date', 'actual_ship_date', 'order_date')),
    default_accrual_frequency VARCHAR(16) NOT NULL CHECK (default_accrual_frequency IN ('day', 'week', 'month', 'quarter', 'year')),
    default_tier_mode VARCHAR(16) NOT NULL CHECK (default_tier_mode IN ('whole_band', 'progressive')),
    default_partial_mode VARCHAR(16) NOT NULL CHECK (default_partial_mode IN ('cumulative', 'separate')),
    default_settlement_method VARCHAR(16) NOT NULL CHECK (default_settlement_method IN ('credit_note', 'ap_offset', 'cash')),
    default_rounding_mode VARCHAR(16) NOT NULL CHECK (default_rounding_mode IN ('half_up', 'half_even', 'down')),
    default_rounding_scale INTEGER NOT NULL DEFAULT 2,
    allow_negative_rebate INTEGER NOT NULL DEFAULT 1,
    allow_clawback INTEGER NOT NULL DEFAULT 0,
    approval_required INTEGER NOT NULL DEFAULT 0,
    approval_threshold REAL,
    number_sequence_id INTEGER,
    calendar_template TEXT,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- Rebate Eligibility: 返利资格：合同下的业务量匹配规则，按 key_schema 复用键表匹配伙伴/商品/区域等维度。
CREATE TABLE IF NOT EXISTS rebate_eligibility (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    match_level VARCHAR(16) NOT NULL CHECK (match_level IN ('item', 'category', 'all')),
    key_schema_id INTEGER,
    match_values TEXT,
    include_exclude VARCHAR(16) NOT NULL DEFAULT 'include' CHECK (include_exclude IN ('include', 'exclude')),
    amount_basis VARCHAR(24) NOT NULL CHECK (amount_basis IN ('net_value', 'list_value', 'quantity', 'weight', 'volume')),
    uom VARCHAR(16),
    uom_factor REAL,
    date_basis_override VARCHAR(24) CHECK (date_basis_override IN ('invoice_date', 'receipt_date', 'actual_ship_date', 'order_date', 'requested_ship_date')),
    priority INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id),
    FOREIGN KEY (key_schema_id) REFERENCES key_schemas(id)
)

-- Rebate Settlement: 返利结算单（单据）：独立成单、独立计算，不产出 pricing_result；过账经 doc_effect 生成贷项，不新建凭证表。
CREATE TABLE IF NOT EXISTS rebate_settlement (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    contract_id INTEGER NOT NULL,
    calendar_id INTEGER,
    settlement_type VARCHAR(16) NOT NULL CHECK (settlement_type IN ('partial', 'final', 'delta')),
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    contract_version INTEGER NOT NULL,
    settlement_method VARCHAR(16) NOT NULL DEFAULT 'credit_note' CHECK (settlement_method IN ('credit_note', 'ap_offset', 'cash')),
    approval_required INTEGER NOT NULL DEFAULT 0,
    approval_status VARCHAR(16) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    approval_policy_code VARCHAR(64),
    approval_snapshot TEXT,
    rejected_by VARCHAR(64),
    fulfillment_doc_type VARCHAR(40),
    fulfillment_doc_id INTEGER,
    rejected_at DATETIME,
    reject_reason VARCHAR(500),
    tax_inclusive INTEGER NOT NULL DEFAULT 0,
    settlement_rate REAL,
    rate_date DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'calculated', 'approved', 'posted', 'closed', 'reversed', 'cancelled')),
    gross_amount REAL,
    previously_settled REAL,
    accrual_reversed REAL,
    net_amount REAL,
    tax_amount REAL,
    currency VARCHAR(8) NOT NULL,
    snapshot_id INTEGER,
    calc_result_id INTEGER,
    reference_settlement_id INTEGER,
    credit_invoice_id INTEGER,
    attempt INTEGER DEFAULT 1,
    approved_by VARCHAR(64),
    approved_at DATETIME,
    posted_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id),
    FOREIGN KEY (calendar_id) REFERENCES rebate_settlement_calendar(id),
    FOREIGN KEY (credit_invoice_id) REFERENCES customer_invoices(id)
)

-- Rebate Settlement Calendar: 返利结算日历：按合同声明的结算节奏（部分/最终/差额）生成行；批处理按 execution_date 挑单。
CREATE TABLE IF NOT EXISTS rebate_settlement_calendar (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    settlement_type VARCHAR(16) NOT NULL CHECK (settlement_type IN ('delta_accrual', 'partial', 'final', 'delta')),
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    reference_date_type VARCHAR(16) NOT NULL DEFAULT 'none' CHECK (reference_date_type IN ('none', 'final', 'delta')),
    reference_date DATETIME,
    execution_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'settled', 'skipped', 'error')),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id)
)

-- Rebate Settlement Line: 返利结算单行：按商品/档位拆分的金额明细；行金额为唯一真源，快照 detail_json 仅审计证据。
CREATE TABLE IF NOT EXISTS rebate_settlement_line (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    settlement_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER,
    category_id INTEGER,
    rate_record_id INTEGER,
    tier_from REAL,
    tier_to REAL,
    volume_amount REAL,
    volume_qty REAL,
    rate REAL,
    amount REAL NOT NULL,
    tax_amount REAL,
    tax_code_id INTEGER,
    tax_rate_percent REAL,
    tax_source VARCHAR(24) CHECK (tax_source IN ('invoice_line', 'contract', 'manual')),
    basis TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (settlement_id) REFERENCES rebate_settlement(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (category_id) REFERENCES item_groups(id),
    FOREIGN KEY (rate_record_id) REFERENCES rate_records(id)
)

-- Rebate Settlement Run: 返利结算运行（过程对象）：按 execution_date 挑日历行、检查或正式运行、失败重试；异步执行由 action_runtime 声明。
CREATE TABLE IF NOT EXISTS rebate_settlement_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_no VARCHAR(64) NOT NULL,
    execution_date DATETIME NOT NULL,
    contract_id INTEGER,
    settlement_type VARCHAR(16) CHECK (settlement_type IN ('partial', 'final', 'delta')),
    status VARCHAR(16) NOT NULL DEFAULT 'created' CHECK (status IN ('created', 'posted', 'failed')),
    total_count INTEGER,
    success_count INTEGER,
    skipped_count INTEGER,
    error_count INTEGER,
    result_json TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    started_at DATETIME,
    finished_at DATETIME,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, run_no),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id)
)

-- Rebate Volume Snapshot: 返利业务量快照（只读）：结算时冻结业务量与配置证据；结算单经 snapshot_id 单向引用，本表不反向持有结算单。
CREATE TABLE IF NOT EXISTS rebate_volume_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    contract_version INTEGER NOT NULL,
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    amount_basis VARCHAR(24) NOT NULL CHECK (amount_basis IN ('net_value', 'list_value', 'quantity', 'weight', 'volume')),
    total_volume REAL NOT NULL,
    total_qty REAL,
    currency VARCHAR(8) NOT NULL,
    uom VARCHAR(16),
    accrual_basis VARCHAR(24) NOT NULL CHECK (accrual_basis IN ('invoice_date', 'receipt_date', 'actual_ship_date', 'order_date')),
    settlement_basis VARCHAR(24) NOT NULL CHECK (settlement_basis IN ('invoice_date', 'actual_ship_date', 'order_date', 'requested_ship_date')),
    exchange_rate REAL,
    rate_source VARCHAR(40),
    rate_date DATETIME,
    fact_count INTEGER,
    detail_json TEXT,
    config_hash VARCHAR(64),
    computed_at DATETIME NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    created_by VARCHAR(64),
    updated_by VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (contract_id) REFERENCES rebate_contract(id)
)

-- 收货单: 收货单头（收货行见 receipt_line）
CREATE VIEW IF NOT EXISTS receipts AS SELECT d.id,
       d.delivery_no AS receipt_no,
       d.document_type_id,
       d.planned_date AS receipt_date,
       d.arrived_at AS actual_arrival_date,
       d.source_doc_type,
       d.source_doc_id,
       d.source_doc_no,
       CASE WHEN d.source_doc_type = 'unordered'
            THEN d.from_party_id END AS received_from_party_id,
       d.reason_code,
       CASE WHEN COALESCE(d.source_doc_type, '') <> 'unordered'
            THEN d.from_party_id END AS supplier_party_id,
       d.asn_no AS supplier_delivery_no,
       d.supplier_site_id,
       d.org_id,
       d.purchase_org_id,
       d.inventory_org_id,
       d.to_location_id AS deliver_to_location_id,
       d.project_id,
       d.received_by,
       d.status,
       d.reversal_of_id AS reversal_of_receipt_id,
       COALESCE(d.return_to, 'supplier') AS return_to,
       d.reversed_at,
       d.remark,
       d.created_at,
       d.updated_at,
       d.tenant_id
FROM deliveries d
WHERE (d.doc_type IN ('purchase_delivery', 'purchase_return', 'retail_return')
       OR (d.doc_type = 'sales_return' AND d.source_doc_type = 'sales_return')
       OR (d.doc_type = 'internal_transfer'
           AND d.title_transfer_point = 'arrival'))


-- 收货行: 收货单行（挂载到货计划行）
CREATE VIEW IF NOT EXISTS receipt_lines AS SELECT l.id,
       l.delivery_id AS receipt_id,
       CAST(l.line_no AS TEXT) AS line_no,
       l.schedule_id,
       l.source_line_id,
       l.order_id,
       l.order_line_id,
       l.charge_basis,
       l.asset_category_code,
       l.capitalization_flag,
       l.asset_card_status,
       l.item_id,
       l.project_task_id,
       l.uom_id,
       COALESCE(l.arrived_qty, 0) AS qty_received,
       COALESCE(l.rejected_qty, 0) AS qty_rejected,
       l.accepted_amount AS accepted_amount,
       l.rejection_reason_code,
       l.rejection_disposition,
       l.work_order_operation_id,
       l.defect_type,
       l.lot_no,
       l.serial_no,
       l.hu_no,
       l.hu_type,
       l.putaway_location_id,
       l.target_stock_status,
       l.status,
       l.reversal_of_line_id,
       l.created_at,
       l.updated_at,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT d.id FROM deliveries d
    WHERE (d.doc_type IN ('purchase_delivery', 'purchase_return', 'retail_return')
           OR (d.doc_type = 'sales_return' AND d.source_doc_type = 'sales_return')
           OR (d.doc_type = 'internal_transfer'
               AND d.title_transfer_point = 'arrival')))


-- 资重复审任务: 资质到期前的提醒 / 续期 / 重训 / 阻断任务
CREATE TABLE IF NOT EXISTS recertification_tasks (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holding_id INTEGER NOT NULL,
    due_date DATETIME NOT NULL,
    task_type VARCHAR(16) NOT NULL CHECK (task_type IN ('remind', 'renew', 'retrain', 'block')),
    status VARCHAR(16) DEFAULT 'open' CHECK (status IN ('open', 'in_progress', 'done', 'waived', 'escalated')),
    assignee_id INTEGER,
    completed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 招聘需求: 招聘需求单（编制申请、审批、开放、冻结与关闭）
CREATE TABLE IF NOT EXISTS recruiting_requisitions (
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
)

-- 行政区划: 行政区划字典（国/省/市/区四级，单表自引用树；address 四 FK 的引用目标）
CREATE TABLE IF NOT EXISTS regions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) UNIQUE NOT NULL,
    name VARCHAR(100) NOT NULL,
    parent_id INTEGER,
    level VARCHAR(200) NOT NULL CHECK (level IN ('country', 'province', 'city', 'district')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    FOREIGN KEY (parent_id) REFERENCES regions(id)
)

-- 回国计划: 外派结束的回国安置计划（计划回国日 / 目标职位 / 安置模式 / 竞业与保密到期日）
CREATE TABLE IF NOT EXISTS repatriation_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    global_assignment_id INTEGER NOT NULL,
    planned_return_date DATETIME,
    target_position_id INTEGER,
    placement_mode VARCHAR(16) NOT NULL DEFAULT 'same_position' CHECK (placement_mode IN ('same_position', 'new_position', 'localize', 'exit')),
    non_compete_end_date DATETIME,
    confidentiality_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 采购申请: 采购申请头（承诺型需求单；行见 requisition_line）
CREATE TABLE IF NOT EXISTS requisitions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    requisition_no VARCHAR(40),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'closed', 'cancelled')),
    priority VARCHAR(20) NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    requester_org_id INTEGER NOT NULL,
    deliver_to_org_id INTEGER NOT NULL,
    deliver_to_location_id INTEGER,
    need_date DATETIME NOT NULL,
    requested_by_party_id INTEGER,
    description TEXT,
    closed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, requisition_no),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (requester_org_id) REFERENCES orgs(id),
    FOREIGN KEY (deliver_to_org_id) REFERENCES orgs(id),
    FOREIGN KEY (deliver_to_location_id) REFERENCES locations(id),
    FOREIGN KEY (requested_by_party_id) REFERENCES parties(id)
)

-- 采购申请行: 采购申请行（实物 / 服务需求项）
CREATE TABLE IF NOT EXISTS requisition_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    requisition_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type VARCHAR(20) NOT NULL DEFAULT 'goods' CHECK (line_type IN ('goods', 'service')),
    expected_charge_basis VARCHAR(20) NOT NULL DEFAULT 'INVENTORY' CHECK (expected_charge_basis IN ('INVENTORY', 'ASSET', 'EXPENSE')),
    estimated_amount REAL NOT NULL DEFAULT 0,
    asset_category_code VARCHAR(40),
    item_id INTEGER,
    description VARCHAR(300),
    qty REAL NOT NULL,
    uom_id INTEGER,
    need_date DATETIME,
    deliver_to_location_id INTEGER,
    cost_center_id INTEGER,
    requested_source_org_id INTEGER,
    resolved_source_org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (requisition_id) REFERENCES requisitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (deliver_to_location_id) REFERENCES locations(id),
    FOREIGN KEY (requested_source_org_id) REFERENCES orgs(id),
    FOREIGN KEY (resolved_source_org_id) REFERENCES orgs(id)
)

-- 资源: 资源主数据——可被占用、调度、消耗的主体（人/设备/车辆/工具/场地/站点/外协）
CREATE TABLE IF NOT EXISTS resources (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    resource_kind VARCHAR(200) NOT NULL DEFAULT 'person' CHECK (resource_kind IN ('person', 'machine', 'vehicle', 'tool', 'facility', 'site', 'external')),
    resource_role VARCHAR(64),
    org_id INTEGER,
    location_id INTEGER,
    cost_center_id INTEGER,
    party_id INTEGER,
    external_worker_id INTEGER,
    person_ref INTEGER,
    transport_equipment_group_id INTEGER,
    capacity_uom_id INTEGER,
    capacity_per_day REAL,
    capacity_units REAL NOT NULL DEFAULT 1,
    utilization_pct REAL NOT NULL DEFAULT 100,
    calendar_id INTEGER,
    timezone VARCHAR(64),
    is_active INTEGER NOT NULL DEFAULT 1,
    valid_from DATETIME,
    valid_to DATETIME,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (person_ref) REFERENCES person_profiles(id),
    FOREIGN KEY (capacity_uom_id) REFERENCES uoms(id),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id),
    FOREIGN KEY (transport_equipment_group_id) REFERENCES transport_equipment_groups(id)
)

-- 资源分配: 作业步骤的资源分配（资源 + 计划时间窗 + 计划量 + 状态 + 来源）
CREATE TABLE IF NOT EXISTS resource_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_operation_id INTEGER NOT NULL,
    resource_id INTEGER NOT NULL,
    planned_start DATETIME,
    planned_end DATETIME,
    planned_qty REAL,
    status VARCHAR(200) NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'confirmed', 'in_progress', 'completed', 'canceled')),
    source VARCHAR(200) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'auto')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_operation_id) REFERENCES work_order_operations(id),
    FOREIGN KEY (resource_id) REFERENCES resources(id)
)

-- 资源可用性例外: 资源可用性例外（资源 + 绝对时间窗 + 例外类型 + 来源）
CREATE TABLE IF NOT EXISTS resource_availabilities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id INTEGER NOT NULL,
    availability_type VARCHAR(200) NOT NULL DEFAULT 'unavailable' CHECK (availability_type IN ('available', 'unavailable', 'overtime')),
    start_at DATETIME NOT NULL,
    end_at DATETIME NOT NULL,
    reason VARCHAR(200),
    source VARCHAR(200) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'hr', 'maintenance', 'other')),
    org_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 资源能力: 非人员资源技能持有（等级 / 有效期 / 认证 / 核实信息）；人员技能见 person_skills
CREATE TABLE IF NOT EXISTS resource_capabilities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id INTEGER NOT NULL,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    certification_ref VARCHAR(100),
    verified_by VARCHAR(100),
    verified_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (skill_id) REFERENCES skills(id)
)

-- 资源产能: 资源/资源组的多口径产能（类别 + 单位 + 日产能 + 单元数 + 利用率 + 有效期）
CREATE TABLE IF NOT EXISTS resource_capacities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id INTEGER,
    resource_group_id INTEGER,
    capacity_category VARCHAR(200) NOT NULL DEFAULT 'labor_hours' CHECK (capacity_category IN ('labor_hours', 'machine_hours', 'tool_count', 'vehicle_weight', 'vehicle_volume', 'facility_capacity')),
    capacity_uom_id INTEGER,
    capacity_per_day REAL,
    capacity_units REAL NOT NULL DEFAULT 1,
    utilization_pct REAL NOT NULL DEFAULT 100,
    is_available_24h INTEGER NOT NULL DEFAULT 0,
    efficiency_pct REAL DEFAULT 100,
    hours_per_day REAL,
    valid_from DATETIME,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (capacity_uom_id) REFERENCES uoms(id)
)

-- 资源组: 资源聚合对象——工作中心 / 服务班组 / 资源池 / 车队 / 场地组，支持多层级产能聚合
CREATE TABLE IF NOT EXISTS resource_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    group_kind VARCHAR(200) NOT NULL DEFAULT 'work_center' CHECK (group_kind IN ('work_center', 'crew', 'pool', 'fleet', 'site_group', 'station', 'work_unit')),
    work_center_kind VARCHAR(24) CHECK (work_center_kind IN ('process_cell', 'production_unit', 'production_line', 'storage_zone')),
    org_id INTEGER,
    org_unit_id INTEGER,
    location_id INTEGER,
    calendar_id INTEGER,
    cost_center_id INTEGER,
    capacity_aggregation VARCHAR(200) NOT NULL DEFAULT 'sum' CHECK (capacity_aggregation IN ('sum', 'max', 'bottleneck')),
    membership_mode VARCHAR(200) NOT NULL DEFAULT 'members' CHECK (membership_mode IN ('members', 'children')),
    parent_group_id INTEGER,
    is_bottleneck INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    valid_from DATETIME,
    valid_to DATETIME,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (org_unit_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id)
)

-- 资源组成员: 资源组与资源的成员关系（可设角色、优先级、分配比例与数量）
CREATE TABLE IF NOT EXISTS resource_group_members (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    resource_id INTEGER NOT NULL,
    role VARCHAR(64),
    priority INTEGER DEFAULT 0,
    allocation_pct REAL NOT NULL DEFAULT 100,
    quantity REAL NOT NULL DEFAULT 1,
    valid_from DATETIME,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (resource_id) REFERENCES resources(id)
)

-- 资源费率: 资源/资源组的费率（用途、基准、有效期、组织/地点/币种/单位）
CREATE TABLE IF NOT EXISTS resource_rates (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id INTEGER,
    resource_group_id INTEGER,
    rate_purpose VARCHAR(200) NOT NULL DEFAULT 'cost' CHECK (rate_purpose IN ('cost', 'billing', 'overtime', 'setup')),
    rate_basis VARCHAR(200) NOT NULL DEFAULT 'per_hour' CHECK (rate_basis IN ('per_hour', 'per_use', 'per_unit', 'per_km', 'per_kg')),
    org_id INTEGER,
    location_id INTEGER,
    currency_id INTEGER,
    rate REAL NOT NULL,
    rate_uom_id INTEGER,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    priority INTEGER NOT NULL DEFAULT 0,
    rate_source VARCHAR(200) NOT NULL DEFAULT 'internal' CHECK (rate_source IN ('internal', 'external_contract', 'standard')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (rate_uom_id) REFERENCES uoms(id)
)

-- 资源区域分配: 资源/资源组的服务区域覆盖（区域 + 覆盖级别 + 生效区间）
CREATE TABLE IF NOT EXISTS resource_territory_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    resource_id INTEGER,
    resource_group_id INTEGER,
    territory_id INTEGER NOT NULL,
    coverage_level VARCHAR(200) NOT NULL DEFAULT 'primary' CHECK (coverage_level IN ('primary', 'backup')),
    effective_from DATETIME,
    effective_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (territory_id) REFERENCES territories(id)
)

-- POS 支付行: POS 支付行（交易、行号、收/退款方向、支付方式、金额、外部参考号与状态）
CREATE TABLE IF NOT EXISTS retail_payments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER,
    line_no INTEGER NOT NULL,
    direction VARCHAR(20) NOT NULL DEFAULT 'in' CHECK (direction IN ('in', 'out')),
    tender_type VARCHAR(20) NOT NULL,
    amount REAL NOT NULL,
    external_ref VARCHAR(128),
    status VARCHAR(20) NOT NULL DEFAULT 'registered' CHECK (status IN ('registered', 'reversed')),
    authorized_at DATETIME,
    captured_at DATETIME,
    original_payment_id INTEGER,
    retail_return_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (original_payment_id) REFERENCES retail_payments(id),
    FOREIGN KEY (retail_return_id) REFERENCES retail_returns(id)
)

-- POS 退货单: POS 退货单（原交易、原门店、营业日、退款合计、退货类型、状态与退款方式）
CREATE TABLE IF NOT EXISTS retail_returns (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    original_store_id INTEGER,
    register_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    return_no VARCHAR(40) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    local_seq INTEGER NOT NULL,
    original_transaction_id INTEGER,
    return_type VARCHAR(20) NOT NULL DEFAULT 'customer' CHECK (return_type IN ('customer', 'price_adjust', 'damage')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending_approval', 'approved', 'posted', 'rejected', 'reversed')),
    refund_tender_mode VARCHAR(20) NOT NULL DEFAULT 'same_as_original' CHECK (refund_tender_mode IN ('same_as_original', 'override')),
    refund_total REAL NOT NULL DEFAULT 0,
    approval_request_id INTEGER,
    exchange_transaction_id INTEGER,
    reversal_of_return_id INTEGER,
    is_offline INTEGER NOT NULL DEFAULT 0,
    occurred_at DATETIME NOT NULL,
    submitted_at DATETIME NOT NULL,
    operated_by_employee_id INTEGER NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (original_store_id) REFERENCES locations(id),
    FOREIGN KEY (register_id) REFERENCES store_cash_registers(id),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (original_transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (operated_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (approval_request_id) REFERENCES process_instances(id),
    FOREIGN KEY (exchange_transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (reversal_of_return_id) REFERENCES retail_returns(id)
)

-- POS 退货行: POS 退货行（原交易行、商品、数量、退款金额、原因与库存处置）
CREATE TABLE IF NOT EXISTS retail_return_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    retail_return_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    original_line_id INTEGER,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL,
    line_refund_amount REAL NOT NULL,
    tax_code_id INTEGER,
    tax_amount REAL NOT NULL DEFAULT 0,
    reason_code VARCHAR(30) NOT NULL DEFAULT 'other' CHECK (reason_code IN ('quality', 'wrong_item', 'no_receipt', 'cross_store', 'price_adjust', 'other')),
    inventory_disposition VARCHAR(30) NOT NULL DEFAULT 'restock' CHECK (inventory_disposition IN ('restock', 'repair', 'scrap', 'return_to_vendor', 'return_to_customer', 'none')),
    loyalty_reversal_ref VARCHAR(100),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (retail_return_id) REFERENCES retail_returns(id),
    FOREIGN KEY (original_line_id) REFERENCES retail_transaction_lines(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)

-- POS 交易: POS 交易（门店、收银台、班次、营业日、小票号、离线幂等键、金额与过账状态）
CREATE TABLE IF NOT EXISTS retail_transactions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    register_id INTEGER NOT NULL,
    shift_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    receipt_no VARCHAR(40) NOT NULL,
    device_id VARCHAR(64) NOT NULL,
    local_seq INTEGER NOT NULL,
    is_offline INTEGER NOT NULL DEFAULT 0,
    occurred_at DATETIME NOT NULL,
    submitted_at DATETIME NOT NULL,
    channel VARCHAR(20) NOT NULL DEFAULT 'pos' CHECK (channel IN ('pos', 'online_pickup', 'marketplace')),
    external_order_ref VARCHAR(64),
    currency VARCHAR(3) NOT NULL DEFAULT 'CNY',
    gross_amount REAL NOT NULL,
    discount_amount REAL NOT NULL DEFAULT 0,
    net_amount REAL NOT NULL,
    tax_amount REAL NOT NULL DEFAULT 0,
    rounding_amount REAL NOT NULL DEFAULT 0,
    paid_amount REAL NOT NULL,
    change_amount REAL NOT NULL DEFAULT 0,
    member_ref VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'suspended', 'posted', 'voided')),
    posting_state VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (posting_state IN ('pending', 'posted', 'failed')),
    posting_error TEXT,
    operated_by_employee_id INTEGER NOT NULL,
    reversal_of_transaction_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (register_id) REFERENCES store_cash_registers(id),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (operated_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (reversal_of_transaction_id) REFERENCES retail_transactions(id)
)

-- POS 交易折扣: POS 交易折扣（折扣类型、金额、分摊行、促销引用与审批人）
CREATE TABLE IF NOT EXISTS retail_transaction_discounts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    source VARCHAR(20) NOT NULL CHECK (source IN ('promotion', 'manual', 'coupon', 'rounding', 'adjustment')),
    affects_total INTEGER NOT NULL DEFAULT 1,
    amount REAL NOT NULL,
    promotion_id INTEGER,
    rule_id VARCHAR(64),
    rule_version INTEGER,
    tier_index INTEGER,
    approved_by_employee_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (promotion_id) REFERENCES promotions(id),
    FOREIGN KEY (approved_by_employee_id) REFERENCES employees(id)
)

-- POS 交易行: POS 交易行（商品、条码、数量、原价、成交价、行金额、税码与价格快照）
CREATE TABLE IF NOT EXISTS retail_transaction_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type VARCHAR(20) NOT NULL DEFAULT 'item' CHECK (line_type IN ('item', 'service', 'fee', 'deposit')),
    item_id INTEGER NOT NULL,
    barcode_used VARCHAR(64),
    uom_id INTEGER NOT NULL,
    quantity REAL NOT NULL,
    unit_price REAL NOT NULL,
    line_gross REAL NOT NULL,
    discount_allocated REAL NOT NULL DEFAULT 0,
    line_net REAL NOT NULL,
    tax_code_id INTEGER,
    tax_amount REAL NOT NULL DEFAULT 0,
    price_source VARCHAR(20) NOT NULL DEFAULT 'rate_table' CHECK (price_source IN ('rate_table', 'manual', 'promotion', 'clearance')),
    promotion_hits TEXT,
    manual_price_reason TEXT,
    approved_by_employee_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transaction_id) REFERENCES retail_transactions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id),
    FOREIGN KEY (approved_by_employee_id) REFERENCES employees(id)
)

-- 自定义字段: 规则事实目录的自定义字段元数据（对象级、租户隔离）
CREATE TABLE IF NOT EXISTS rule_custom_fields (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_id VARCHAR(64) NOT NULL,
    field_id VARCHAR(64) NOT NULL,
    label VARCHAR(120),
    description TEXT,
    data_type VARCHAR(32) NOT NULL DEFAULT 'string',
    nullable INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    previous_ids TEXT,
    storage_column VARCHAR(64),
    permission_scope VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 规则命中日志: 规则评估与命中证据（只追加，供解释链路与审计追溯）
CREATE TABLE IF NOT EXISTS rule_hit_logs (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER,
    rule_version INTEGER,
    rule_type VARCHAR(24) NOT NULL CHECK (rule_type IN ('review', 'route', 'split_merge', 'gift', 'after_sale', 'redispatch', 'settlement', 'member_earn', 'validate')),
    biz_object_type VARCHAR(32) NOT NULL,
    biz_object_id INTEGER NOT NULL,
    biz_line_id INTEGER,
    trace_key VARCHAR(128) NOT NULL,
    is_matched INTEGER NOT NULL DEFAULT 0,
    outcome VARCHAR(16) NOT NULL CHECK (outcome IN ('applied', 'fallback', 'blocked', 'skipped')),
    action_result TEXT,
    decided_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 规则挂起: 规则命中后的挂起明细；部分唯一索引保证同一对象同一规则只有一条 active 行
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type VARCHAR(200) NOT NULL,
    record_id INTEGER NOT NULL,
    rule_key VARCHAR(200) NOT NULL,
    code VARCHAR(200),
    reason TEXT,
    applied_by VARCHAR(200),
    applied_at DATETIME NOT NULL,
    released_by VARCHAR(200),
    released_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 规则判定轨迹: 规则判定轨迹记录各守卫的判定结果与输入快照，支撑规则命中追溯
CREATE TABLE IF NOT EXISTS rule_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id VARCHAR(64) NOT NULL,
    rule_key VARCHAR(120) NOT NULL,
    violation_code VARCHAR(60),
    object_type VARCHAR(60) NOT NULL,
    object_id INTEGER,
    decision VARCHAR(200) NOT NULL CHECK (decision IN ('allow', 'block', 'override', 'skip')),
    parameter_code VARCHAR(80),
    parameter_value VARCHAR(200),
    inputs_json TEXT,
    message VARCHAR(500),
    actor VARCHAR(64),
    created_at DATETIME NOT NULL DEFAULT 'NOW()',
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 安全作业许可: 安全作业许可（场站 / 组织 / 岗位范围，日期驱动状态）
CREATE TABLE IF NOT EXISTS safety_permits (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    holder_party_id INTEGER NOT NULL,
    compliance_code VARCHAR(64) NOT NULL,
    permit_no VARCHAR(64),
    scope_type VARCHAR(16) NOT NULL CHECK (scope_type IN ('site', 'org_unit', 'position')),
    scope_id INTEGER NOT NULL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME NOT NULL,
    revoked_at DATETIME,
    revoked_reason VARCHAR(256),
    suspended_at DATETIME,
    resumed_at DATETIME,
    document_id INTEGER,
    process_instance_id INTEGER,
    remark VARCHAR(512),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 销售员: 销售员字典——编码、姓名及可选的人员 / 账号绑定
CREATE TABLE IF NOT EXISTS salespersons (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(100) NOT NULL,
    party_id INTEGER,
    user_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
)

-- 销售员区域分配: 销售员与区域的分配关系（按生效日期区分，可设主区域）
CREATE TABLE IF NOT EXISTS salesperson_territory_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    salesperson_id INTEGER NOT NULL,
    territory_id INTEGER NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME,
    is_primary INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id),
    FOREIGN KEY (territory_id) REFERENCES territories(id)
)

-- 销售合同: 销售合同头（承诺单据；行见 sales_contract_line）
CREATE TABLE IF NOT EXISTS sales_contracts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_no VARCHAR(30) NOT NULL,
    contract_title VARCHAR(200),
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    document_type_id INTEGER NOT NULL,
    contract_date DATETIME NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME NOT NULL,
    currency_id INTEGER NOT NULL,
    exchange_rate REAL,
    exchange_rate_type VARCHAR(20),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'closed', 'terminated')),
    approved_by INTEGER,
    approved_at DATETIME,
    approval_status VARCHAR(20) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    terminated_reason VARCHAR(200),
    previous_contract_id INTEGER,
    remark VARCHAR(500),
    strategic_contract_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (previous_contract_id) REFERENCES sales_contracts(id),
    FOREIGN KEY (strategic_contract_id) REFERENCES contracts(id)
)

-- 销售合同行: 销售合同行（承诺量 / 价格 / 有效期的载体）
CREATE TABLE IF NOT EXISTS sales_contract_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    description VARCHAR(200),
    uom_id INTEGER NOT NULL,
    measure VARCHAR(200) NOT NULL DEFAULT 'quantity' CHECK (measure IN ('quantity', 'value')),
    contract_qty REAL NOT NULL,
    contract_amount REAL DEFAULT 0,
    min_release_qty REAL DEFAULT 0,
    unit_price REAL,
    tax_code_id INTEGER,
    tax_rate_percent REAL,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    line_from DATETIME,
    line_to DATETIME,
    service_start_date DATETIME,
    service_end_date DATETIME,
    billing_method VARCHAR(30) CHECK (billing_method IN ('fixed_price', 'time_and_material', 'milestone')),
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    remark VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (contract_id) REFERENCES sales_contracts(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)

-- 合同期次计划: 销售合同期次计划（承诺区间 / 期次量或期次比例）
CREATE TABLE IF NOT EXISTS sales_contract_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    contract_line_id INTEGER NOT NULL,
    period_from DATETIME NOT NULL,
    period_to DATETIME NOT NULL,
    planned_qty REAL,
    ratio_percent REAL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (contract_line_id) REFERENCES sales_contract_lines(id)
)

-- 销售订单: 销售订单头（行见 sales_order_line）
CREATE TABLE IF NOT EXISTS sales_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL,
    order_date DATETIME NOT NULL,
    project_id INTEGER,
    contract_id INTEGER,
    quote_id INTEGER,
    source_purchase_order_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'confirmed', 'closed', 'cancelled')),
    approval_status VARCHAR(20) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected', 'withdrawn')),
    reject_reason TEXT,
    customer_account_id INTEGER NOT NULL,
    bill_to_account_id INTEGER,
    payer_account_id INTEGER,
    ship_to_party_id INTEGER,
    ship_to_address_id INTEGER,
    bill_to_address_id INTEGER,
    ship_to_address_text TEXT,
    bill_to_address_text TEXT,
    contact_party_id INTEGER,
    contact_name_text VARCHAR(200),
    contact_phone_text VARCHAR(32),
    salesperson_id INTEGER,
    territory_id INTEGER,
    org_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL,
    division_code VARCHAR(10),
    currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1,
    exchange_rate_type VARCHAR(200) NOT NULL DEFAULT 'spot' CHECK (exchange_rate_type IN ('spot', 'corporate', 'user', 'fixed')),
    exchange_rate_date DATETIME,
    header_discount_percent REAL,
    header_surcharge_percent REAL,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(10),
    customer_po_no VARCHAR(50),
    requested_date DATETIME,
    confirmed_date DATETIME,
    price_date DATETIME,
    pricing_status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (pricing_status IN ('pending', 'determined', 'manual', 'failed')),
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    fulfillment_status VARCHAR(20) NOT NULL DEFAULT 'not_started' CHECK (fulfillment_status IN ('not_applicable', 'not_started', 'partial', 'fulfilled', 'voided')),
    fulfillment_derived_at DATETIME,
    billing_status VARCHAR(16) NOT NULL DEFAULT 'none' CHECK (billing_status IN ('none', 'partial', 'full')),
    billing_derived_at DATETIME,
    revision_no INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 0,
    channel VARCHAR(20) CHECK (channel IN ('b2b', 'retail', 'ecommerce')),
    order_source VARCHAR(40),
    source_order_no VARCHAR(64),
    source_order_id INTEGER,
    refund_mode VARCHAR(20) CHECK (refund_mode IN ('physical', 'credit_only')),
    refund_channel VARCHAR(30) CHECK (refund_channel IN ('original_payment', 'store_credit', 'none')),
    exchange_mode VARCHAR(20) CHECK (exchange_mode IN ('advance', 'after_receipt')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (bill_to_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (payer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (ship_to_party_id) REFERENCES parties(id),
    FOREIGN KEY (ship_to_address_id) REFERENCES addresses(id),
    FOREIGN KEY (bill_to_address_id) REFERENCES addresses(id),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id),
    FOREIGN KEY (territory_id) REFERENCES territories(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (price_list_id) REFERENCES rate_tables(id),
    FOREIGN KEY (pricing_procedure_id) REFERENCES calc_procedures(id),
    FOREIGN KEY (contract_id) REFERENCES sales_contracts(id),
    FOREIGN KEY (quote_id) REFERENCES sales_quotations(id)
)

-- 开票计划: 销售订单行开票计划（按行净额比例或固定金额分期；billed_amount 只读投影）
CREATE TABLE IF NOT EXISTS sales_order_billing_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_line_id INTEGER NOT NULL,
    plan_no INTEGER NOT NULL,
    milestone_code VARCHAR(64),
    billing_basis VARCHAR(32) NOT NULL DEFAULT 'percent' CHECK (billing_basis IN ('percent', 'fixed_amount')),
    acceptance_gate VARCHAR(32) NOT NULL DEFAULT 'none' CHECK (acceptance_gate IN ('none', 'plan_line_completed', 'accepted_qty')),
    billing_qty REAL,
    billing_percent REAL,
    billing_fixed_amount REAL,
    billing_amount REAL,
    due_date DATETIME NOT NULL,
    billing_status VARCHAR(16) NOT NULL DEFAULT 'planned' CHECK (billing_status IN ('planned', 'billed', 'cancelled')),
    billed_amount REAL NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id)
)

-- 销售订单行: 销售订单行（物料 / 服务 / 文本 / 免费 / 退货行）
CREATE TABLE IF NOT EXISTS sales_order_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    source_purchase_order_line_id INTEGER,
    contract_line_id INTEGER,
    quote_line_id INTEGER,
    project_id INTEGER,
    project_task_id INTEGER DEFAULT 0,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    customer_item_code VARCHAR(60),
    description VARCHAR(200),
    qty REAL NOT NULL,
    uom_id INTEGER NOT NULL,
    unit_price REAL,
    net_amount REAL,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    ship_to_address_text VARCHAR(512),
    bill_to_address_text VARCHAR(512),
    tax_code_id INTEGER,
    tax_base_amount REAL,
    tax_rate_percent REAL,
    tax_amount REAL,
    gross_amount REAL,
    requested_date DATETIME,
    plant_location_id INTEGER,
    service_start_date DATETIME,
    service_end_date DATETIME,
    billing_method VARCHAR(30) CHECK (billing_method IN ('fixed_price', 'time_and_material', 'milestone')),
    required_resource_type VARCHAR(30) CHECK (required_resource_type IN ('technician', 'engineer', 'consultant')),
    service_duration REAL,
    duration_type VARCHAR(10) CHECK (duration_type IN ('hour', 'day', 'week')),
    configuration_id INTEGER,
    parent_line_id INTEGER,
    reference_line_id INTEGER,
    return_reason VARCHAR(200),
    component_no VARCHAR(200),
    pricing_mode VARCHAR(30) NOT NULL DEFAULT 'standalone' CHECK (pricing_mode IN ('standalone', 'bundle_price', 'component_price', 'base_plus_option')),
    price_source VARCHAR(20) CHECK (price_source IN ('rate_table', 'manual', 'internal_po')),
    price_trace TEXT,
    discount_percent REAL,
    discount_amount REAL,
    config_snapshot TEXT,
    config_snapshot_version VARCHAR(32),
    price_snapshot TEXT,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    fulfillment_status VARCHAR(20) NOT NULL DEFAULT 'not_started' CHECK (fulfillment_status IN ('not_applicable', 'not_started', 'partial', 'fulfilled')),
    fulfillment_derived_at DATETIME,
    billing_relevance VARCHAR(16) NOT NULL DEFAULT 'delivery' CHECK (billing_relevance IN ('delivery', 'plan')),
    billing_period_count INTEGER,
    billing_interval_months INTEGER DEFAULT 1,
    billing_anchor_date DATETIME,
    billing_lead_days INTEGER DEFAULT 0,
    billing_proration VARCHAR(8) DEFAULT 'none' CHECK (billing_proration IN ('none', 'daily')),
    billed_qty REAL NOT NULL DEFAULT 0,
    billed_amount REAL NOT NULL DEFAULT 0,
    qty_authorized REAL,
    credit_action VARCHAR(20) CHECK (credit_action IN ('credit', 'no_credit')),
    inventory_disposition VARCHAR(30) CHECK (inventory_disposition IN ('restock', 'scrap', 'repair', 'return_to_vendor', 'return_to_customer', 'none')),
    replacement_action VARCHAR(20) CHECK (replacement_action IN ('replace', 'none')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id),
    FOREIGN KEY (plant_location_id) REFERENCES locations(id),
    FOREIGN KEY (parent_line_id) REFERENCES sales_order_lines(id),
    FOREIGN KEY (reference_line_id) REFERENCES sales_order_lines(id),
    FOREIGN KEY (configuration_id) REFERENCES configurations(id),
    FOREIGN KEY (contract_line_id) REFERENCES sales_contract_lines(id),
    FOREIGN KEY (quote_line_id) REFERENCES sales_quotation_lines(id)
)

-- 订单计划行: 销售订单计划行（承诺交期 / 承诺量，一行多批次）
CREATE TABLE IF NOT EXISTS sales_order_schedules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    project_id INTEGER,
    line_id INTEGER NOT NULL,
    plant_location_id INTEGER,
    schedule_no INTEGER NOT NULL,
    schedule_kind VARCHAR(20) NOT NULL CHECK (schedule_kind IN ('delivery', 'billing', 'service')),
    promise_type VARCHAR(20) CHECK (promise_type IN ('stock', 'preorder', 'backorder')),
    promised_date DATETIME,
    promised_qty REAL,
    delivered_qty REAL NOT NULL DEFAULT 0,
    accepted_qty REAL,
    accepted_at DATETIME,
    accepted_by INTEGER,
    acceptance_evidence_ref VARCHAR(255),
    billing_percent REAL,
    billing_fixed_amount REAL,
    billed_amount REAL NOT NULL DEFAULT 0,
    billing_status VARCHAR(16) NOT NULL DEFAULT 'none' CHECK (billing_status IN ('none', 'partial', 'full', 'cancelled')),
    milestone_code VARCHAR(64),
    service_visit_no INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'confirmed', 'completed', 'cancelled')),
    orchestration_started_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (line_id) REFERENCES sales_order_lines(id),
    FOREIGN KEY (plant_location_id) REFERENCES locations(id)
)

-- 销售报价单: 销售报价单头（行见 sales_quotation_line）
CREATE TABLE IF NOT EXISTS sales_quotations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL,
    quote_date DATETIME NOT NULL,
    valid_from DATETIME,
    valid_to DATETIME NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'accepted', 'rejected', 'expired', 'revised', 'cancelled')),
    approval_status VARCHAR(200) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected', 'withdrawn')),
    reject_reason TEXT,
    order_probability INTEGER,
    customer_account_id INTEGER NOT NULL,
    contact_party_id INTEGER,
    salesperson_id INTEGER,
    territory_id INTEGER,
    org_id INTEGER NOT NULL,
    sales_org_id INTEGER NOT NULL,
    division_code VARCHAR(10),
    currency_id INTEGER NOT NULL,
    exchange_rate REAL NOT NULL DEFAULT 1,
    exchange_rate_type VARCHAR(20) CHECK (exchange_rate_type IN ('spot', 'corporate', 'user', 'fixed')),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    incoterm_code VARCHAR(10),
    project_id INTEGER,
    customer_reference_no VARCHAR(40),
    opportunity_id INTEGER,
    source_inquiry_no VARCHAR(40),
    price_date DATETIME,
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    pricing_status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (pricing_status IN ('pending', 'determined', 'manual', 'failed')),
    header_discount_percent REAL,
    header_surcharge_percent REAL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    revision_no INTEGER NOT NULL DEFAULT 1,
    revised_from_id INTEGER,
    revised_at DATETIME,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (contact_party_id) REFERENCES parties(id),
    FOREIGN KEY (salesperson_id) REFERENCES salespersons(id),
    FOREIGN KEY (territory_id) REFERENCES territories(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (sales_org_id) REFERENCES orgs(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (price_list_id) REFERENCES rate_tables(id),
    FOREIGN KEY (pricing_procedure_id) REFERENCES calc_procedures(id),
    FOREIGN KEY (revised_from_id) REFERENCES sales_quotations(id)
)

-- 销售报价转化记录: 报价转订单的转化事实（权威源）
CREATE TABLE IF NOT EXISTS sales_quotation_conversions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL,
    order_id INTEGER NOT NULL,
    price_mode VARCHAR(32) NOT NULL DEFAULT 'carry' CHECK (price_mode IN ('carry', 'recompute_amount', 'repricing')),
    converted_at DATETIME,
    converted_by INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, order_id),
    FOREIGN KEY (quote_id) REFERENCES sales_quotations(id),
    FOREIGN KEY (order_id) REFERENCES sales_orders(id)
)

-- 销售报价单行: 销售报价单行（物料 / 服务 / 文本行）
CREATE TABLE IF NOT EXISTS sales_quotation_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER,
    description VARCHAR(500),
    qty REAL NOT NULL,
    uom_id INTEGER NOT NULL,
    unit_price REAL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_code_id INTEGER,
    tax_base_amount REAL,
    tax_rate_percent REAL,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    requested_date DATETIME,
    plant_location_id INTEGER,
    service_start_date DATETIME,
    service_end_date DATETIME,
    configuration_id INTEGER,
    parent_line_id INTEGER,
    price_transfer_mode VARCHAR(200) DEFAULT 'carry' CHECK (price_transfer_mode IN ('carry', 'recompute_amount', 'repricing')),
    price_source VARCHAR(200) CHECK (price_source IN ('rate_table', 'manual')),
    discount_percent REAL,
    discount_amount REAL,
    is_price_override INTEGER DEFAULT 0,
    config_snapshot TEXT,
    config_snapshot_version VARCHAR(32),
    price_snapshot TEXT,
    source_equipment_id INTEGER,
    order_probability INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    reject_reason TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (quote_id) REFERENCES sales_quotations(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id),
    FOREIGN KEY (parent_line_id) REFERENCES sales_quotation_lines(id),
    FOREIGN KEY (source_equipment_id) REFERENCES equipment(id)
)

-- AQL 抽样方案: AQL 抽样标准表行（标准/版本/检验水平/AQL/批量区间 → 码字、样本量、Ac/Re）
CREATE TABLE IF NOT EXISTS sampling_plans (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    standard_code VARCHAR(32) NOT NULL,
    standard_edition VARCHAR(32) NOT NULL,
    inspection_level VARCHAR(16) NOT NULL CHECK (inspection_level IN ('I', 'II', 'III', 'S1', 'S2', 'S3', 'S4')),
    aql REAL NOT NULL,
    lot_qty_min INTEGER NOT NULL,
    lot_qty_max INTEGER,
    sample_size_code VARCHAR(8),
    sample_size INTEGER NOT NULL,
    accept_number INTEGER NOT NULL,
    reject_number INTEGER NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 门禁与权限: 外部人员门禁 / 系统 / 网络权限的授予与回收记录
CREATE TABLE IF NOT EXISTS security_accesses (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    access_no VARCHAR(64) NOT NULL,
    external_worker_id INTEGER NOT NULL,
    access_type VARCHAR(16) NOT NULL DEFAULT 'site' CHECK (access_type IN ('site', 'building', 'system', 'network', 'badge', 'key', 'other')),
    access_ref VARCHAR(128),
    granted_at DATETIME NOT NULL,
    revoked_at DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'active', 'suspended', 'revoked', 'expired')),
    notes TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, access_no)
)

-- 安全成员例外: 显式成员例外：在派生投影之外，手工把某个用户加入某个安全组织（orgs.id）。 只作为 M2 成员投影的第二权威来源，不替代 HCM 任职关系；行有效期由 expires_at 控制。 依据：docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7（Q11 M1-2a）。
CREATE TABLE IF NOT EXISTS security_member_exception (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    reason VARCHAR(512) NOT NULL,
    expires_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 自助申请载荷: 员工自助申请的表单载荷与履约产物引用
CREATE TABLE IF NOT EXISTS self_service_request_payloads (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_line_id INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1,
    result_ref VARCHAR(64),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, request_line_id),
    FOREIGN KEY (request_line_id) REFERENCES service_request_lines(id)
)

-- 序列号: 序列号主档——按号识别的最小库存单位，当前状态是事件账的投影
CREATE TABLE IF NOT EXISTS serial_numbers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    serial_no VARCHAR(64) NOT NULL,
    uii VARCHAR(64),
    revision VARCHAR(20),
    item_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
    batch_id INTEGER,
    current_location_id INTEGER,
    usage_status VARCHAR(20) NOT NULL DEFAULT 'defined' CHECK (usage_status IN ('defined', 'in_stores', 'in_transit', 'issued', 'shipped', 'consumed', 'returned', 'scrapped')),
    quality_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted' CHECK (quality_status IN ('unrestricted', 'inspection', 'blocked')),
    shipped_at DATETIME,
    scrapped_at DATETIME,
    parent_serial_id INTEGER,
    relation_type VARCHAR(20) CHECK (relation_type IN ('assembly', 'packaging', 'transfer')),
    parent_item_id INTEGER,
    source_type VARCHAR(20) NOT NULL CHECK (source_type IN ('received', 'produced', 'opening', 'issue_created')),
    source_doc_type VARCHAR(50),
    source_doc_id INTEGER,
    received_at DATETIME,
    produced_at DATETIME,
    remark VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id),
    FOREIGN KEY (current_location_id) REFERENCES locations(id),
    FOREIGN KEY (parent_serial_id) REFERENCES serial_numbers(id),
    FOREIGN KEY (parent_item_id) REFERENCES items(id)
)

-- 序列号事件: 序列号事件账——建档 / 收货 / 发运 / 状态变更的唯一真相
CREATE TABLE IF NOT EXISTS serial_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    serial_id INTEGER NOT NULL,
    inventory_transaction_id INTEGER,
    txn_type VARCHAR(20) NOT NULL CHECK (txn_type IN ('create', 'receive', 'issue', 'transfer_out', 'transfer_in', 'ship', 'return', 'adjust', 'status_change', 'scrap')),
    txn_date DATETIME NOT NULL,
    org_from_id INTEGER,
    org_to_id INTEGER,
    location_from_id INTEGER,
    location_to_id INTEGER,
    batch_from_id INTEGER,
    batch_to_id INTEGER,
    usage_from VARCHAR(20),
    usage_to VARCHAR(20),
    quality_from VARCHAR(20),
    quality_to VARCHAR(20),
    doc_type VARCHAR(30),
    doc_id VARCHAR(200),
    line_id INTEGER,
    remark VARCHAR(255),
    created_by VARCHAR(200),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (serial_id) REFERENCES serial_numbers(id),
    FOREIGN KEY (inventory_transaction_id) REFERENCES inventory_transactions(id),
    FOREIGN KEY (org_from_id) REFERENCES orgs(id),
    FOREIGN KEY (org_to_id) REFERENCES orgs(id),
    FOREIGN KEY (location_from_id) REFERENCES locations(id),
    FOREIGN KEY (location_to_id) REFERENCES locations(id),
    FOREIGN KEY (batch_from_id) REFERENCES batches(id),
    FOREIGN KEY (batch_to_id) REFERENCES batches(id)
)

-- 服务目录项: 服务目录项——服务台可申请清单（分类 / 默认承接组织 / 审批策略）
CREATE TABLE IF NOT EXISTS service_catalog_items (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    default_priority VARCHAR(20) NOT NULL DEFAULT 'medium' CHECK (default_priority IN ('low', 'medium', 'high', 'urgent')),
    default_provider_org_id INTEGER,
    requires_approval INTEGER NOT NULL DEFAULT 0,
    approval_policy TEXT,
    payload_schema TEXT,
    request_mode VARCHAR(24) NOT NULL DEFAULT 'service_request' CHECK (request_mode IN ('service_request', 'business_document')),
    request_kind VARCHAR(16) NOT NULL DEFAULT 'service' CHECK (request_kind IN ('service', 'inquiry', 'exception')),
    source_object_type VARCHAR(80),
    default_queue_id INTEGER,
    sla_policy TEXT,
    workflow_code VARCHAR(80),
    related_snapshot_fields TEXT,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (default_provider_org_id) REFERENCES orgs(id)
)

-- 服务事件: 服务事件流（只追加，驱动 SLA 里程碑）
CREATE TABLE IF NOT EXISTS service_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    subject_type VARCHAR(40),
    subject_id VARCHAR(200),
    outcome_reason_code VARCHAR(64),
    manual_intervention INTEGER,
    touchless INTEGER,
    idempotency_key VARCHAR(160),
    event_type VARCHAR(32) NOT NULL CHECK (event_type IN ('create', 'accept', 'start', 'hold', 'resume', 'resolve', 'close', 'cancel', 'sla_trace', 'open', 'escalate', 'qa_result', 'rectified', 'auto_resolve', 'wo.material_shortage', 'permit_bypassed', 'wo.budget_warn')),
    occurred_at DATETIME NOT NULL,
    actor VARCHAR(100),
    payload TEXT,
    note VARCHAR(500),
    dedupe_key VARCHAR(128),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id)
)

-- 共享服务质检计划: 共享服务中心质检抽检计划（抽样方式 / 质检模式 / 质检点 / 整改时效）
CREATE TABLE IF NOT EXISTS service_quality_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    catalog_item_id INTEGER NOT NULL,
    provider_org_id INTEGER NOT NULL,
    sample_method VARCHAR(24) NOT NULL DEFAULT 'random' CHECK (sample_method IN ('random', 'risk_stratified', 'llm_risk')),
    sample_ratio REAL,
    sample_size INTEGER,
    inspection_mode VARCHAR(16) NOT NULL DEFAULT 'manual' CHECK (inspection_mode IN ('manual', 'auto', 'hybrid')),
    checklist TEXT,
    rectification_hours INTEGER NOT NULL DEFAULT 24,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (catalog_item_id) REFERENCES service_catalog_items(id),
    FOREIGN KEY (provider_org_id) REFERENCES orgs(id)
)

-- 服务请求: 服务请求头（事件型需求单；行见 service_request_line）
CREATE TABLE IF NOT EXISTS service_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no VARCHAR(40),
    title VARCHAR(200) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'completed', 'closed', 'cancelled')),
    priority VARCHAR(20) NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    requester_org_id INTEGER NOT NULL,
    provider_org_id INTEGER NOT NULL,
    requester_party_id INTEGER,
    need_date DATETIME,
    related_source_type VARCHAR(80),
    related_source_id INTEGER,
    description TEXT,
    closed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, request_no),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (requester_org_id) REFERENCES orgs(id),
    FOREIGN KEY (provider_org_id) REFERENCES orgs(id),
    FOREIGN KEY (requester_party_id) REFERENCES parties(id)
)

-- 服务请求行: 服务请求行（服务 / 实物请求项）
CREATE TABLE IF NOT EXISTS service_request_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    line_no VARCHAR(6) NOT NULL,
    line_type VARCHAR(20) NOT NULL DEFAULT 'service' CHECK (line_type IN ('service', 'goods')),
    catalog_item_id INTEGER,
    item_id INTEGER,
    description VARCHAR(300),
    qty REAL,
    uom_id INTEGER,
    need_date DATETIME,
    deliver_to_location_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (request_id) REFERENCES service_requests(id),
    FOREIGN KEY (catalog_item_id) REFERENCES service_catalog_items(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (deliver_to_location_id) REFERENCES locations(id)
)

-- 班次: 班次时段模板（开始/结束时间、跨天标记、休息扣减、班次类型）
CREATE TABLE IF NOT EXISTS shifts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    start_time VARCHAR(5) NOT NULL,
    end_time VARCHAR(5) NOT NULL,
    crosses_midnight INTEGER NOT NULL DEFAULT 0,
    break_minutes INTEGER NOT NULL DEFAULT 0,
    shift_type VARCHAR(200) NOT NULL DEFAULT 'regular' CHECK (shift_type IN ('regular', 'overtime', 'standby')),
    org_id INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    valid_from DATETIME,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 交货单: 交货单头（交货行见 shipment_line）
CREATE VIEW IF NOT EXISTS shipments AS SELECT d.id,
       d.delivery_no,
       d.document_type_id,
       d.order_id,
       d.project_id,
       d.from_location_id AS ship_from_location_id,
       d.to_party_id AS ship_to_party_id,
       d.to_address_text AS ship_to_address_text,
       d.carrier_id,
       d.carrier_name,
       d.tracking_no,
       d.waybill_no,
       d.planned_date AS planned_ship_date,
       d.shipped_at AS actual_ship_date,
       d.arrived_at AS actual_arrival_date,
       d.pod_ref AS signature_ref,
       CASE d.status
            WHEN 'released' THEN
                 CASE WHEN d.staged_at IS NOT NULL THEN 'staged' ELSE 'released' END
            WHEN 'arrived' THEN 'delivered'
            ELSE d.status END AS status,
       d.source,
       CASE WHEN (COALESCE(NULLIF((SELECT td.document_category
                                   FROM type_definitions td
                                   WHERE td.id = d.document_type_id), ''),
                           d.document_category, 'standard')) = 'return'
            THEN 'return' ELSE 'standard' END AS document_category,
       d.reversed_at,
       d.reversal_reason,
       d.remark,
       d.external_system,
       d.external_ref,
       d.created_at,
       d.updated_at,
       d.tenant_id
FROM deliveries d
WHERE d.doc_type = 'sales_delivery'
   OR (d.doc_type = 'sales_return'
       AND COALESCE(d.source_doc_type, '') <> 'sales_return')


-- 交货行: 交货单行（挂载计划行）
CREATE VIEW IF NOT EXISTS shipment_lines AS SELECT l.id,
       l.delivery_id,
       l.schedule_id,
       l.order_line_id,
       l.fulfillment_line_id,
       l.item_id,
       l.uom_id,
       l.planned_qty AS qty,
       l.shipped_qty,
       l.lot_no,
       l.serial_no,
       l.status,
       l.created_at,
       l.updated_at,
       l.project_task_id,
       l.hu_no,
       l.hu_type,
       l.billed_qty,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT id FROM deliveries
     WHERE doc_type = 'sales_delivery'
        OR (doc_type = 'sales_return'
            AND COALESCE(source_doc_type, '') <> 'sales_return'))


-- 签署文件: 签署文件版本与哈希（字节真源为 attachments）
CREATE TABLE IF NOT EXISTS signature_documents (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL DEFAULT 1,
    source_attachment_id INTEGER NOT NULL,
    file_name VARCHAR(300) NOT NULL,
    mime_type VARCHAR(100),
    sha256_before VARCHAR(64),
    sha256_after VARCHAR(64),
    signed_attachment_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    page_count INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 签署事件: 签署事件流（唯一事实源，append-only）
CREATE TABLE IF NOT EXISTS signature_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    task_id INTEGER,
    provider_id INTEGER,
    event_type VARCHAR(40) NOT NULL,
    provider_event_id VARCHAR(128),
    source VARCHAR(20) NOT NULL DEFAULT 'platform',
    occurred_at DATETIME NOT NULL,
    payload_json TEXT,
    payload_hash VARCHAR(64),
    prev_hash VARCHAR(64),
    event_hash VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 签署证据包: 签署证据包（异步生成、独立存储、可离线校验）
CREATE TABLE IF NOT EXISTS signature_evidence_bundles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    attachment_id INTEGER,
    manifest_json TEXT,
    sha256 VARCHAR(64),
    generated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 签署参与方: 签署请求的参与方（谁签、什么角色、认证等级）
CREATE TABLE IF NOT EXISTS signature_participants (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    role VARCHAR(20) NOT NULL,
    party_type VARCHAR(20) NOT NULL,
    party_ref_id INTEGER,
    display_name VARCHAR(100) NOT NULL,
    email VARCHAR(200),
    mobile VARCHAR(40),
    auth_level VARCHAR(20) NOT NULL DEFAULT 'none',
    order_no INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 签署服务商: 租户级电子签署服务商配置（1 行 = 1 个已启用厂商实例）
CREATE TABLE IF NOT EXISTS signature_providers (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(100) NOT NULL,
    adapter VARCHAR(60) NOT NULL,
    endpoint VARCHAR(300),
    credential_ref VARCHAR(200),
    capabilities_json TEXT,
    compliance_json TEXT,
    region VARCHAR(20) NOT NULL DEFAULT 'CN',
    deployment VARCHAR(20) NOT NULL DEFAULT 'cloud',
    is_active INTEGER NOT NULL DEFAULT 1,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 签署请求: 业务单据的签署编排对象（1 行 = 1 次签署请求）
CREATE TABLE IF NOT EXISTS signature_requests (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_no VARCHAR(32) NOT NULL,
    scene VARCHAR(60) NOT NULL,
    origin VARCHAR(20) NOT NULL DEFAULT 'platform',
    business_object_type VARCHAR(60) NOT NULL,
    business_object_id INTEGER NOT NULL,
    provider_id INTEGER,
    provider_request_id VARCHAR(128),
    subject VARCHAR(200) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    auth_level_required VARCHAR(20) NOT NULL DEFAULT 'none',
    expires_at DATETIME,
    submitted_at DATETIME,
    completed_at DATETIME,
    idempotency_key VARCHAR(64),
    requested_by VARCHAR(80),
    remark VARCHAR(500),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 签署任务: 签署任务（1 行 = 1 参与方对 1 个文件的一次动作）
CREATE TABLE IF NOT EXISTS signature_tasks (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    participant_id INTEGER NOT NULL,
    document_id INTEGER NOT NULL,
    action VARCHAR(20) NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    provider_task_id VARCHAR(128),
    access_token_hash VARCHAR(64),
    token_expires_at DATETIME,
    sent_at DATETIME,
    viewed_at DATETIME,
    signed_at DATETIME,
    declined_at DATETIME,
    decline_reason VARCHAR(200),
    sign_ip VARCHAR(64),
    sign_user_agent VARCHAR(300),
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 技能: 技能主数据——平台通用技能目录（人员技能持有 person_skills / 资源能力 resource_capability / 工序要求 / HCM 技能要求的共同字典）
CREATE TABLE IF NOT EXISTS skills (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    category VARCHAR(200) NOT NULL DEFAULT 'trade' CHECK (category IN ('trade', 'certification', 'language', 'soft')),
    parent_id INTEGER,
    requires_certification INTEGER NOT NULL DEFAULT 0,
    default_validity_months INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    skill_type VARCHAR(16) NOT NULL DEFAULT 'specialist' CHECK (skill_type IN ('specialist', 'capability', 'technology', 'knowledge')),
    steward_party_id INTEGER,
    review_cycle_months INTEGER,
    merged_into_skill_id INTEGER,
    deprecated_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES skills(id)
)

-- 技能别名: 技能别名/同义词（搜索与合并用）
CREATE TABLE IF NOT EXISTS skill_aliases (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    alias VARCHAR(128) NOT NULL,
    normalized_alias VARCHAR(128) NOT NULL,
    locale VARCHAR(16),
    source VARCHAR(16) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'import', 'ai')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 技能外部映射: 技能与外部税则编码的映射
CREATE TABLE IF NOT EXISTS skill_external_mappings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    taxonomy VARCHAR(16) NOT NULL CHECK (taxonomy IN ('lightcast', 'esco', 'onet', 'custom')),
    external_code VARCHAR(64) NOT NULL,
    external_name VARCHAR(200),
    confidence REAL,
    mapped_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 技能等级描述: 技能级 1–5 等级描述
CREATE TABLE IF NOT EXISTS skill_proficiency_levels (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    level INTEGER NOT NULL,
    label VARCHAR(40) NOT NULL,
    description TEXT,
    behavior_indicators TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 技能关系: 技能间关系（先修/相关/相邻/替代）
CREATE TABLE IF NOT EXISTS skill_relations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_skill_id INTEGER NOT NULL,
    to_skill_id INTEGER NOT NULL,
    relation_type VARCHAR(16) NOT NULL CHECK (relation_type IN ('prerequisite', 'related', 'adjacent', 'alternative')),
    strength REAL,
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 技能要求: 按作用域声明的技能要求（技能、最低等级、是否强制、生效区间）
CREATE TABLE IF NOT EXISTS skill_requirements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id INTEGER NOT NULL,
    scope_type VARCHAR(16) NOT NULL CHECK (scope_type IN ('job', 'position', 'assignment', 'org', 'project', 'external_engagement')),
    scope_id INTEGER NOT NULL,
    min_level INTEGER,
    is_mandatory INTEGER DEFAULT 1,
    is_require_valid INTEGER DEFAULT 1,
    is_critical INTEGER NOT NULL DEFAULT 0,
    effective_start_date DATETIME NOT NULL,
    effective_end_date DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- SLA 覆盖: SLA 覆盖模板（生效区间 / 组织 / 业务日历）
CREATE TABLE IF NOT EXISTS sla_coverages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(100) NOT NULL,
    org_id INTEGER,
    calendar_id INTEGER,
    start_date DATETIME,
    end_date DATETIME,
    active INTEGER NOT NULL DEFAULT 1,
    labor_coverage_percent REAL DEFAULT 100,
    parts_coverage_percent REAL DEFAULT 100,
    freight_coverage_percent REAL DEFAULT 100,
    coverage_limit_amount REAL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id)
)

-- SLA 覆盖规则: SLA 覆盖规则（严重度 / 渠道条件 + 首响与解决阈值）
CREATE TABLE IF NOT EXISTS sla_coverage_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    coverage_id INTEGER NOT NULL,
    severity VARCHAR(20) NOT NULL CHECK (severity IN ('critical', 'high', 'medium', 'low')),
    channel VARCHAR(20) CHECK (channel IN ('phone', 'email', 'web', 'onsite')),
    first_response_minutes INTEGER NOT NULL,
    first_response_warn_minutes INTEGER,
    resolution_minutes INTEGER NOT NULL,
    resolution_warn_minutes INTEGER,
    seq INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (coverage_id) REFERENCES sla_coverages(id)
)

-- SLA 里程碑: SLA 里程碑（首响 / 解决计时实例）
CREATE TABLE IF NOT EXISTS sla_milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER,
    subject_type VARCHAR(40),
    subject_id VARCHAR(200),
    agreement_level VARCHAR(8) NOT NULL DEFAULT 'SLA' CHECK (agreement_level IN ('SLA', 'OLA', 'UC')),
    project_id INTEGER,
    milestone_type VARCHAR(20) NOT NULL CHECK (milestone_type IN ('first_response', 'resolution')),
    state VARCHAR(200) NOT NULL DEFAULT 'Pending' CHECK (state IN ('Pending', 'Running', 'Paused', 'Warned', 'Met', 'Breached')),
    due_at DATETIME,
    warn_at DATETIME,
    started_at DATETIME,
    paused_total_minutes INTEGER NOT NULL DEFAULT 0,
    completed_at DATETIME,
    warned_at DATETIME,
    breached_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id)
)

-- 参保城市: 参保城市字典（城市编码 + 社保参考参数：最低工资、基数上下限）
CREATE TABLE IF NOT EXISTS social_insurance_cities (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    province VARCHAR(60),
    min_wage_amount REAL,
    si_base_lower REAL,
    si_base_upper REAL,
    effective_from DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 供应方式策略: 供应方式策略——物料组/物料在目标组织上的自制、采购或调拨基线
CREATE TABLE IF NOT EXISTS sourcing_mode_policies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_group_id INTEGER NOT NULL,
    item_id INTEGER,
    org_id INTEGER NOT NULL,
    mode VARCHAR(20) NOT NULL CHECK (mode IN ('make', 'buy', 'transfer')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (item_group_id) REFERENCES item_groups(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 供应来源规则: 供应来源规则——需求组织与物料到库存组织/仓库/供应商的路由规则
CREATE TABLE IF NOT EXISTS sourcing_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    rule_usage VARCHAR(200) NOT NULL DEFAULT 'all' CHECK (rule_usage IN ('fulfillment', 'purchasing', 'all')),
    effectivity_start DATETIME NOT NULL,
    effectivity_end DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 供应来源规则分配: 供应来源规则作用域分配——规则在全局/物料组/物料范围的生效声明
CREATE TABLE IF NOT EXISTS sourcing_rule_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    scope_type VARCHAR(20) NOT NULL CHECK (scope_type IN ('global', 'item_group', 'item')),
    scope_ref_id INTEGER,
    dest_org_id INTEGER,
    dest_location_id INTEGER,
    specificity_rank INTEGER DEFAULT 60,
    seq INTEGER NOT NULL DEFAULT 1,
    effectivity_start DATETIME NOT NULL,
    effectivity_end DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (rule_id) REFERENCES sourcing_rules(id),
    FOREIGN KEY (dest_org_id) REFERENCES orgs(id),
    FOREIGN KEY (dest_location_id) REFERENCES locations(id)
)

-- 供应来源行: 供应来源行——规则下的一条来源候选（组织/位置/供应商/生产）
CREATE TABLE IF NOT EXISTS sourcing_rule_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    source_type VARCHAR(30) NOT NULL CHECK (source_type IN ('internal_org', 'internal_location', 'supplier', 'production')),
    source_org_id INTEGER,
    source_location_id INTEGER,
    supplier_party_id INTEGER,
    rank INTEGER NOT NULL DEFAULT 1,
    allocation_pct REAL NOT NULL DEFAULT 100,
    blocked INTEGER NOT NULL DEFAULT 0,
    fixed INTEGER NOT NULL DEFAULT 0,
    effectivity_start DATETIME NOT NULL,
    effectivity_end DATETIME,
    note VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (rule_id) REFERENCES sourcing_rules(id),
    FOREIGN KEY (source_org_id) REFERENCES orgs(id),
    FOREIGN KEY (source_location_id) REFERENCES locations(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id)
)

-- 库位用途库存段策略: 库位用途（stocking_type）× 库存段（stock_segment_type）是否允许存放
CREATE TABLE IF NOT EXISTS stock_segment_stocking_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stocking_type VARCHAR(20) NOT NULL CHECK (stocking_type IN ('standard', 'transit', 'qc_hold', 'receiving', 'line_side', 'service_van', 'returns')),
    stock_segment_type VARCHAR(32) NOT NULL CHECK (stock_segment_type IN ('owned', 'project_task', 'sales_order_line', 'supplier_consignment', 'supplier_custody', 'customer_owned')),
    allowed INTEGER NOT NULL DEFAULT 1,
    remark VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME
)

-- 存储条件: 仓储温区与湿度条件模板
CREATE TABLE IF NOT EXISTS storage_conditions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    temp_min REAL,
    temp_max REAL,
    humidity_max REAL,
    is_temp_controlled INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 门店营业日历: 门店营业日历（营业日时段、临时闭店与节假日例外）
CREATE TABLE IF NOT EXISTS store_calendars (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    open_time VARCHAR(8),
    close_time VARCHAR(8),
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'holiday')),
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id)
)

-- 门店收银台: 门店收银台（编号、POS 设备绑定、启停状态）
CREATE TABLE IF NOT EXISTS store_cash_registers (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    code VARCHAR(40) NOT NULL,
    device_id VARCHAR(64),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    remark TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id)
)

-- 门店日结: 门店日结（门店、营业日、四个头级汇总、关账人/关账时间）
CREATE TABLE IF NOT EXISTS store_day_closes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'counting', 'balanced', 'diff_pending', 'closed')),
    transaction_count INTEGER NOT NULL,
    sales_net_amount REAL NOT NULL,
    refund_amount REAL NOT NULL,
    discount_amount REAL NOT NULL,
    closed_by_employee_id INTEGER,
    closed_at DATETIME,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (closed_by_employee_id) REFERENCES employees(id)
)

-- 门店日结行: 门店日结行（按支付方式的系统应收、声明实收与差异）
CREATE TABLE IF NOT EXISTS store_day_close_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_day_close_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    tender_type VARCHAR(20) NOT NULL,
    expected_amount REAL NOT NULL,
    declared_amount REAL NOT NULL,
    diff_amount REAL,
    diff_type VARCHAR(20) NOT NULL DEFAULT 'none' CHECK (diff_type IN ('none', 'shortage', 'overage', 'tender_mismatch', 'other')),
    diff_reason TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_day_close_id) REFERENCES store_day_closes(id)
)

-- 门店经营属性: 门店经营属性（1:1 挂 location；价格管控、营业日切点、门店状态）
CREATE TABLE IF NOT EXISTS store_profiles (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    location_id INTEGER NOT NULL,
    franchise_type VARCHAR(20) NOT NULL DEFAULT 'direct' CHECK (franchise_type IN ('direct', 'franchise', 'joint')),
    price_control_mode VARCHAR(20) NOT NULL DEFAULT 'central' CHECK (price_control_mode IN ('central', 'store_editable', 'store_range')),
    min_margin_pct REAL,
    max_discount_pct REAL,
    day_cutoff_time VARCHAR(8) NOT NULL DEFAULT '00:00',
    manager_employee_id INTEGER,
    default_rate_table_id INTEGER,
    default_tax_classification_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended', 'closed')),
    return_window_days INTEGER NOT NULL DEFAULT 0,
    price_adjust_window_days INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, location_id),
    FOREIGN KEY (location_id) REFERENCES locations(id),
    FOREIGN KEY (manager_employee_id) REFERENCES employees(id),
    FOREIGN KEY (default_rate_table_id) REFERENCES rate_tables(id),
    FOREIGN KEY (default_tax_classification_id) REFERENCES tax_classifications(id)
)

-- 门店收货确认: 门店收货确认（收货单、门店、收货人、差异数量/金额、确认状态、差异处理任务）
CREATE TABLE IF NOT EXISTS store_receipt_notes (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id INTEGER NOT NULL,
    store_id INTEGER NOT NULL,
    received_by_employee_id INTEGER NOT NULL,
    received_at DATETIME NOT NULL,
    variance_qty REAL NOT NULL DEFAULT 0,
    variance_amount REAL NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'confirmed', 'disputed')),
    dispute_task_id VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (received_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (dispute_task_id) REFERENCES tasks(id)
)

-- 收银班次: 收银班次（门店、收银台、收银员、营业日、开班/盲关/关账）
CREATE TABLE IF NOT EXISTS store_shifts (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    register_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    shift_no VARCHAR(20) NOT NULL,
    opened_by_employee_id INTEGER NOT NULL,
    opened_at DATETIME NOT NULL,
    blind_closed_at DATETIME,
    closed_at DATETIME,
    closed_by_employee_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'suspended', 'blind_closed', 'closed', 'voided')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id),
    FOREIGN KEY (register_id) REFERENCES store_cash_registers(id),
    FOREIGN KEY (opened_by_employee_id) REFERENCES employees(id),
    FOREIGN KEY (closed_by_employee_id) REFERENCES employees(id)
)

-- 班次金额声明: 班次金额声明（起始金额 / 支付方式声明；盲关后可补录）
CREATE TABLE IF NOT EXISTS store_shift_declarations (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id INTEGER NOT NULL,
    type VARCHAR(30) NOT NULL CHECK (type IN ('start_amount', 'tender_declaration')),
    tender_type VARCHAR(20) NOT NULL,
    amount REAL NOT NULL,
    declared_by_employee_id INTEGER NOT NULL,
    declared_at DATETIME NOT NULL,
    is_post_blind INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (shift_id) REFERENCES store_shifts(id),
    FOREIGN KEY (declared_by_employee_id) REFERENCES employees(id)
)

-- 门店日清单: 门店日清单（门店、营业日、日清基准时刻、状态；明细见 store_stock_clearance_line）
CREATE TABLE IF NOT EXISTS store_stock_clearances (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id INTEGER NOT NULL,
    business_date DATETIME NOT NULL,
    cutoff_time VARCHAR(8) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'executed', 'cancelled')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_id) REFERENCES locations(id)
)

-- 日清行: 日清行（商品、批次、清零前数量、清零数量、报损数量、废弃方式、折价档位）
CREATE TABLE IF NOT EXISTS store_stock_clearance_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    store_stock_clearance_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    batch_id INTEGER,
    qty_before REAL NOT NULL,
    qty_cleared REAL NOT NULL DEFAULT 0,
    qty_damaged REAL NOT NULL DEFAULT 0,
    disposal_mode VARCHAR(20) CHECK (disposal_mode IN ('discard', 'staff_meal', 'transfer')),
    discount_tiers TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (store_stock_clearance_id) REFERENCES store_stock_clearances(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (batch_id) REFERENCES batches(id)
)

-- 供应商黑名单: 供应商黑名单（party 级，支持集团/法人范围与到期释放）。
CREATE TABLE IF NOT EXISTS supplier_blacklists (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    scope VARCHAR(20) NOT NULL DEFAULT 'group' CHECK (scope IN ('group', 'legal_entity')),
    le_org_id INTEGER,
    reason_code VARCHAR(40),
    reason TEXT NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released', 'expired')),
    blacklisted_by VARCHAR(64),
    blacklisted_at DATETIME,
    released_by VARCHAR(64),
    released_at DATETIME,
    release_reason TEXT,
    origin_relation_id INTEGER,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (le_org_id) REFERENCES orgs(id)
)

-- 采购品类: 采购品类树（独立主数据，被 ASL / 物料组映射 / 品类策略引用）
CREATE TABLE IF NOT EXISTS supplier_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    parent_id INTEGER,
    path VARCHAR(500) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    category_type VARCHAR(200) NOT NULL CHECK (category_type IN ('direct', 'indirect', 'service', 'capex')),
    is_contract_required INTEGER NOT NULL DEFAULT 0,
    is_temporary_vendor_allowed INTEGER NOT NULL DEFAULT 1,
    category_manager_employee_id INTEGER,
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES supplier_categories(id)
)

-- 供应商资质证书: 供应商资质证书：类型、证书号、有效期与有效状态。
CREATE TABLE IF NOT EXISTS supplier_qualifications (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_relation_id INTEGER NOT NULL,
    qualification_type_id INTEGER NOT NULL,
    cert_no VARCHAR(100),
    valid_from DATETIME,
    valid_to DATETIME,
    attachment_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'valid' CHECK (status IN ('valid', 'expiring', 'expired')),
    verified_by VARCHAR(64),
    verified_at DATETIME,
    remark TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (party_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (qualification_type_id) REFERENCES supplier_qualification_types(id)
)

-- 供应商问卷答案: 供应商问卷单题答案
CREATE TABLE IF NOT EXISTS supplier_form_answer (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_id INTEGER NOT NULL,
    question_code VARCHAR(64) NOT NULL,
    answer_text TEXT,
    answer_number REAL,
    answer_date DATETIME,
    answer_json TEXT,
    attachment_id INTEGER,
    score REAL,
    is_knockout INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (response_id) REFERENCES supplier_form_response(id),
    FOREIGN KEY (attachment_id) REFERENCES attachments(id)
)

-- 供应商问卷应答: 供应商问卷应答（一次填报实例）
CREATE TABLE IF NOT EXISTS supplier_form_response (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_no VARCHAR(40) NOT NULL,
    process_id INTEGER NOT NULL,
    template_version_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'returned', 'accepted', 'rejected')),
    revision_no INTEGER NOT NULL DEFAULT 1,
    total_score REAL,
    submitted_at DATETIME,
    accepted_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, response_no),
    FOREIGN KEY (process_id) REFERENCES supplier_lifecycle_process(id),
    FOREIGN KEY (template_version_id) REFERENCES supplier_form_template_version(id)
)

-- 供应商表单模板: 供应商注册/资格/变更/绩效问卷模板
CREATE TABLE IF NOT EXISTS supplier_form_template (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_code VARCHAR(40) NOT NULL,
    template_type VARCHAR(200) NOT NULL CHECK (template_type IN ('registration', 'qualification', 'change', 'performance_survey')),
    name VARCHAR(120) NOT NULL,
    description TEXT,
    category_id INTEGER,
    country_code VARCHAR(2),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'retired')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, template_code)
)

-- 供应商表单模板版本: 供应商表单模板版本（题目 / 评分规则）
CREATE TABLE IF NOT EXISTS supplier_form_template_version (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    version_no INTEGER NOT NULL,
    schema_json TEXT NOT NULL,
    scoring_mode VARCHAR(200) NOT NULL DEFAULT 'none' CHECK (scoring_mode IN ('none', 'sum', 'weighted')),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'retired')),
    published_at DATETIME,
    published_by VARCHAR(80),
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (template_id) REFERENCES supplier_form_template(id)
)

-- 供应商物料信息: 供应商-物料采购信息记录（采购单位 / 提前期 / 起订量 / 采购倍数 / 默认采购价目表 / 有效期）
CREATE TABLE IF NOT EXISTS supplier_item_infos (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    supplier_account_id INTEGER,
    item_id INTEGER NOT NULL,
    purchase_org_id INTEGER,
    purchase_uom_id INTEGER,
    lead_time_days INTEGER,
    min_order_qty REAL,
    order_multiple REAL,
    rate_table_id INTEGER,
    valid_from DATETIME,
    valid_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 供应商生命周期流程: 供应商生命周期流程聚合根（请求/注册/资格/首选/淘汰/变更共用单根）
CREATE TABLE IF NOT EXISTS supplier_lifecycle_process (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    process_no VARCHAR(40) NOT NULL,
    document_type_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'invited', 'in_progress', 'submitted', 'in_review', 'approved', 'rejected', 'completed', 'cancelled', 'expired')),
    subject_party_id INTEGER,
    relation_id INTEGER,
    vendor_account_id INTEGER,
    category_id INTEGER,
    org_id INTEGER NOT NULL,
    site_id INTEGER,
    parent_process_id INTEGER,
    source VARCHAR(200) NOT NULL DEFAULT 'internal' CHECK (source IN ('internal', 'supplier_self', 'import', 'system')),
    owner_user_id INTEGER,
    reason TEXT,
    reason_code VARCHAR(200) CHECK (reason_code IN ('quality', 'compliance', 'risk', 'fraud', 'performance', 'supplier_exit', 'other')),
    change_type VARCHAR(200) CHECK (change_type IN ('contact', 'address', 'bank', 'tax', 'legal_name', 'category_add', 'category_remove', 'reactivate')),
    decision VARCHAR(200) NOT NULL DEFAULT 'none' CHECK (decision IN ('none', 'registered', 'qualified', 'conditionally_qualified', 'not_qualified', 'preferred', 'disqualified', 'approved', 'rejected')),
    decision_note TEXT,
    conditions TEXT,
    valid_from DATETIME,
    valid_to DATETIME,
    approval_status VARCHAR(200) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    submitted_at DATETIME,
    decided_at DATETIME,
    closed_at DATETIME,
    error_log TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, process_no)
)

-- 供应商谈判: 供应商寻源谈判（询价 / 信息征询）
CREATE TABLE IF NOT EXISTS supplier_negotiations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_no VARCHAR(200) NOT NULL,
    title VARCHAR(200) NOT NULL,
    negotiation_type VARCHAR(200) NOT NULL DEFAULT 'rfq' CHECK (negotiation_type IN ('rfq', 'rfi')),
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'bidding_closed', 'evaluating', 'awarded', 'cancelled')),
    purchase_org_id INTEGER NOT NULL,
    buyer_user_id INTEGER NOT NULL,
    currency_id INTEGER,
    due_at DATETIME NOT NULL,
    published_at DATETIME,
    closed_at DATETIME,
    awarded_at DATETIME,
    visibility_mode VARCHAR(200) NOT NULL DEFAULT 'sealed' CHECK (visibility_mode IN ('open', 'blind', 'sealed')),
    allow_late_response INTEGER DEFAULT 0,
    allow_over_award INTEGER DEFAULT 0,
    allow_multi_currency INTEGER DEFAULT 0,
    award_outcome VARCHAR(200) NOT NULL DEFAULT 'po' CHECK (award_outcome IN ('po', 'price_only', 'contract')),
    requisition_id INTEGER,
    parent_negotiation_id INTEGER,
    revision_no INTEGER DEFAULT 1,
    style_code VARCHAR(200),
    approval_status VARCHAR(200) DEFAULT 'none' CHECK (approval_status IN ('none', 'pending', 'approved', 'rejected')),
    default_payment_term_id INTEGER,
    incoterm_code VARCHAR(200),
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, negotiation_no),
    FOREIGN KEY (purchase_org_id) REFERENCES orgs(id),
    FOREIGN KEY (buyer_user_id) REFERENCES users(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (requisition_id) REFERENCES requisitions(id),
    FOREIGN KEY (parent_negotiation_id) REFERENCES supplier_negotiations(id)
)

-- 供应商谈判需求行: 供应商询价谈判需求行（物料 / 服务）
CREATE TABLE IF NOT EXISTS supplier_negotiation_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type VARCHAR(200) NOT NULL DEFAULT 'goods' CHECK (line_type IN ('goods', 'service')),
    item_id INTEGER,
    description VARCHAR(500) NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    need_date DATETIME,
    lot_code VARCHAR(32),
    target_price REAL,
    requisition_line_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'cancelled')),
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (negotiation_id) REFERENCES supplier_negotiations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (requisition_line_id) REFERENCES requisition_lines(id)
)

-- 谈判受邀供应商: 询价谈判受邀供应商（邀请状态 / 邀请来源）
CREATE TABLE IF NOT EXISTS supplier_negotiation_suppliers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    vendor_account_id INTEGER,
    invitation_status VARCHAR(200) NOT NULL DEFAULT 'invited' CHECK (invitation_status IN ('invited', 'declined', 'withdrawn')),
    invited_at DATETIME,
    invitation_source VARCHAR(200) NOT NULL DEFAULT 'manual' CHECK (invitation_source IN ('manual', 'sourcing_rule')),
    sourcing_rule_line_id INTEGER,
    decline_reason VARCHAR(200),
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (negotiation_id) REFERENCES supplier_negotiations(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id),
    FOREIGN KEY (vendor_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (sourcing_rule_line_id) REFERENCES sourcing_rule_lines(id)
)

-- 供应商准入单: 供应商准入/再准入审批单
CREATE TABLE IF NOT EXISTS supplier_onboardings (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    onboarding_no VARCHAR(40) NOT NULL,
    apply_date DATETIME,
    party_relation_id INTEGER NOT NULL,
    party_id INTEGER NOT NULL,
    onboarding_type VARCHAR(20) NOT NULL DEFAULT 'initial' CHECK (onboarding_type IN ('initial', 'change', 'readmit')),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'rejected')),
    submitted_at DATETIME,
    submitted_by VARCHAR(64),
    approved_at DATETIME,
    approved_by VARCHAR(64),
    rejected_at DATETIME,
    rejected_by VARCHAR(64),
    reject_reason TEXT,
    remark TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, onboarding_no),
    FOREIGN KEY (party_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (party_id) REFERENCES parties(id)
)

-- 供应商流程参与人: 供应商生命周期流程参与人（联系人 / 评审 / 负责人 / 观察者）
CREATE TABLE IF NOT EXISTS supplier_process_participant (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    process_id INTEGER NOT NULL,
    party_id INTEGER NOT NULL,
    user_id INTEGER,
    role VARCHAR(200) NOT NULL DEFAULT 'observer' CHECK (role IN ('supplier_contact', 'reviewer', 'owner', 'observer')),
    is_primary INTEGER NOT NULL DEFAULT 0,
    notified_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (process_id) REFERENCES supplier_lifecycle_process(id),
    FOREIGN KEY (party_id) REFERENCES parties(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
)

-- 供应商资格: 供应商资格结论投影（按 scope 的有效 / 历史资格）
CREATE TABLE IF NOT EXISTS supplier_qualification (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qualification_no VARCHAR(40) NOT NULL,
    relation_id INTEGER NOT NULL,
    vendor_account_id INTEGER,
    category_id INTEGER,
    org_id INTEGER,
    site_id INTEGER,
    decision VARCHAR(200) NOT NULL CHECK (decision IN ('qualified', 'conditionally_qualified', 'not_qualified')),
    score REAL,
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired', 'revoked', 'superseded')),
    source_process_id INTEGER,
    evidence_ref VARCHAR(128),
    next_review_at DATETIME,
    revoked_by_process_id INTEGER,
    conditions TEXT,
    revoked_at DATETIME,
    revoked_reason TEXT,
    superseded_by_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, qualification_no),
    FOREIGN KEY (relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (vendor_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 供应商资质类型: 供应商资质类型配置：准入强制标记、有效期月数、到期提醒天数、附件要求。
CREATE TABLE IF NOT EXISTS supplier_qualification_types (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    is_required_for_qualify INTEGER NOT NULL DEFAULT 1,
    validity_months INTEGER,
    reminder_days INTEGER NOT NULL DEFAULT 30,
    is_attachment_required INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 供应商报价: 供应商报价（按轮次修订；授标真源在报价行）
CREATE TABLE IF NOT EXISTS supplier_responses (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_no VARCHAR(64) NOT NULL,
    negotiation_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    revision_no INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(200) NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'shortlisted', 'awarded', 'partially_awarded', 'lost', 'disqualified', 'withdrawn', 'expired')),
    submitted_at DATETIME,
    currency_id INTEGER,
    fx_rate REAL,
    incoterm_code VARCHAR(16),
    payment_term_id INTEGER,
    valid_from DATETIME,
    valid_to DATETIME,
    awarded_at DATETIME,
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, response_no),
    FOREIGN KEY (negotiation_id) REFERENCES supplier_negotiations(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (payment_term_id) REFERENCES payment_terms(id)
)

-- 供应商报价行: 供应商报价行（阶梯价分段 + 行级授标真源）
CREATE TABLE IF NOT EXISTS supplier_response_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_id INTEGER NOT NULL,
    negotiation_line_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    unit_price REAL NOT NULL DEFAULT 0,
    qty_from REAL,
    qty_to REAL,
    uom_id INTEGER,
    lead_time_days INTEGER,
    moq REAL,
    valid_from DATETIME,
    valid_to DATETIME,
    tax_code_id INTEGER,
    award_status VARCHAR(200) NOT NULL DEFAULT 'none' CHECK (award_status IN ('none', 'awarded', 'rejected')),
    awarded_qty REAL NOT NULL DEFAULT 0,
    award_reason VARCHAR(200),
    awarded_at DATETIME,
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (response_id) REFERENCES supplier_responses(id),
    FOREIGN KEY (negotiation_line_id) REFERENCES supplier_negotiation_lines(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)

-- 未开票台账分析: 只读：供应商待开票台账的分析口径投影（零余量行已过滤，含桶与账龄）
CREATE VIEW IF NOT EXISTS v_supplier_uninvoiced_open_line AS SELECT
    l.id                                          AS id,
    l.source_object                               AS source_object,
    l.source_line_id                              AS source_line_id,
    l.source_doc_id                               AS source_doc_id,
    l.source_doc_no                               AS source_doc_no,
    l.match_mode                                  AS match_mode,
    l.basis                                       AS basis,
    l.pool                                        AS pool,
    l.supplier_account_id                         AS supplier_account_id,
    l.supplier_party_id                           AS supplier_party_id,
    l.item_id                                     AS item_id,
    l.uom_id                                      AS uom_id,
    l.order_id                                    AS order_id,
    l.order_line_id                               AS order_line_id,
    l.schedule_id                                 AS schedule_id,
    l.base_qty                                    AS base_qty,
    l.consumed_qty                                AS consumed_qty,
    l.open_qty                                    AS open_qty,
    l.draft_qty                                   AS draft_qty,
    l.valuation_price                             AS valuation_price,
    l.price_source                                AS price_source,
    l.currency_code                               AS currency_code,
    l.exchange_rate                               AS exchange_rate,
    l.posting_date                                AS posting_date,
    l.accrual_eligible                            AS accrual_eligible,
    l.open_amount                                 AS open_amount,
    l.anchor_status                               AS anchor_status,
    l.promised_date                               AS promised_date,
    l.tenant_id                                   AS org_id,
    COALESCE(po_s.tenant_id, rl.tenant_id, sl.tenant_id,
             csl.tenant_id)                       AS tenant_id,
    CASE
        WHEN l.open_qty < -0.000001 THEN 'invoiced_unreceived'
        WHEN l.basis = 'po' THEN 'ordered_unreceived'
        ELSE 'uninvoiced_receipt'
    END                                           AS bucket,
    CASE
        WHEN COALESCE(l.posting_date, l.promised_date) IS NULL THEN NULL
        ELSE CAST(MAX(0, julianday(date('now', 'localtime'))
                          - julianday(COALESCE(l.posting_date, l.promised_date)))
                  AS INTEGER)
    END                                           AS aging_days,
    CASE
        WHEN COALESCE(l.posting_date, l.promised_date) IS NULL
            THEN 'UNASSIGNED'
        WHEN MAX(0, julianday(date('now', 'localtime'))
                  - julianday(COALESCE(l.posting_date, l.promised_date))) <= 30
            THEN '0-30'
        WHEN MAX(0, julianday(date('now', 'localtime'))
                  - julianday(COALESCE(l.posting_date, l.promised_date))) <= 60
            THEN '31-60'
        WHEN MAX(0, julianday(date('now', 'localtime'))
                  - julianday(COALESCE(l.posting_date, l.promised_date))) <= 90
            THEN '61-90'
        ELSE '90+'
    END                                           AS aging_bucket
FROM v_supplier_uninvoiced_line l
LEFT JOIN purchase_order_schedules po_s
       ON l.source_object = 'purchase_order_schedule'
      AND po_s.id = l.source_line_id
LEFT JOIN receipt_lines rl
       ON l.source_object = 'receipt_line'
      AND rl.id = l.source_line_id
LEFT JOIN shipment_lines sl
       ON l.source_object = 'shipment_line'
      AND sl.id = l.source_line_id
LEFT JOIN consignment_settlement_lines csl
       ON l.source_object = 'consignment_settlement_line'
      AND csl.id = l.source_line_id
WHERE ABS(l.open_qty) > 0.000001


-- 任务: 统一任务实例（11 态唯一状态列；executor 为维度；对业务对象仅弱引用）
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(200) PRIMARY KEY,
    code VARCHAR(200),
    title VARCHAR(200) NOT NULL,
    description TEXT,
    type VARCHAR(200) NOT NULL DEFAULT 'story',
    status VARCHAR(200) NOT NULL DEFAULT 'pending',
    priority VARCHAR(200) DEFAULT 'P2',
    app_id VARCHAR(200),
    executor_type VARCHAR(200) NOT NULL,
    executor_assignee VARCHAR(200),
    executor_resource_id INTEGER,
    executor_candidates TEXT,
    assign_policy VARCHAR(200) DEFAULT 'direct',
    executor_config TEXT,
    executor_fallback TEXT,
    claim_timeout_seconds INTEGER DEFAULT 300,
    timeout_seconds INTEGER,
    retry_policy TEXT,
    due_at DATETIME,
    sla TEXT,
    parent_task_id VARCHAR(200),
    workflow_run_id VARCHAR(200),
    workflow_node_id VARCHAR(200),
    deps TEXT,
    inputs TEXT,
    inputs_schema TEXT,
    outputs TEXT,
    outputs_schema TEXT,
    acceptance TEXT,
    attempt INTEGER DEFAULT 1,
    trace_id VARCHAR(200),
    agent_session_id VARCHAR(200),
    doc_ref VARCHAR(200),
    doc_ref_type VARCHAR(200),
    doc_ref_id VARCHAR(200),
    line_refs TEXT,
    stage_no INTEGER DEFAULT 1,
    task_kind VARCHAR(40) CHECK (task_kind IN ('wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage', 'wms_pack', 'production_operation', 'vas_operation', 'wms_inspection', 'wms_count', 'acceptance', 'data_collection', 'service_visit', 'asset_operation', 'store_pick', 'store_pack', 'store_handover', 'pickup_verify', 'return_inspect', 'replenish', 'curbside_checkin', 'performance_self_eval', 'performance_manager_eval', 'performance_participant_feedback', 'performance_ack', 'performance_approval', 'service_review', 'quality_inspection', 'rectification')),
    queue_id INTEGER,
    group_id INTEGER,
    group_seq INTEGER,
    origin_key VARCHAR(120),
    created_by VARCHAR(200),
    created_at DATETIME,
    started_at DATETIME,
    finished_at DATETIME,
    fail_reason VARCHAR(200),
    meta TEXT,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 任务依赖: 执行层任务依赖边（FS/SS/FF/SF + lag）；P2 物化 FS 到 tasks.deps
CREATE TABLE IF NOT EXISTS task_dependencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    predecessor_task_id VARCHAR(200) NOT NULL,
    successor_task_id VARCHAR(200) NOT NULL,
    dependency_type VARCHAR(10) NOT NULL DEFAULT 'FS' CHECK (dependency_type IN ('FS', 'SS', 'FF', 'SF')),
    lag_minutes INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 任务事件: 任务生命周期事件账（append-only，不可删；≈ OCED 底座；兼 hold/release）
CREATE TABLE IF NOT EXISTS task_events (
    id VARCHAR(200) PRIMARY KEY,
    task_id VARCHAR(200) NOT NULL,
    workflow_run_id VARCHAR(200),
    event_type VARCHAR(200) NOT NULL DEFAULT 'status_changed',
    from_status VARCHAR(200),
    to_status VARCHAR(200),
    actor VARCHAR(200),
    actor_kind VARCHAR(200),
    reason VARCHAR(200),
    payload TEXT,
    doc_ref VARCHAR(200),
    line_refs TEXT,
    agent_session_id VARCHAR(200),
    trace_id VARCHAR(200),
    occurred_at DATETIME NOT NULL,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 作业异常: 作业执行异常（短拣/破损/错料/空位/数量不符/容器不符）
CREATE TABLE IF NOT EXISTS task_exceptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id VARCHAR(200) NOT NULL,
    seq INTEGER NOT NULL,
    exception_type VARCHAR(30) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'open',
    expected_qty REAL,
    actual_qty REAL,
    reason_code VARCHAR(40),
    resolution VARCHAR(30),
    case_id INTEGER,
    resolved_by VARCHAR(200),
    resolved_at DATETIME,
    attachment_ref VARCHAR(255),
    note VARCHAR(255),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 派工包: 任务分组与派工单元（不产账、不存进度）
CREATE TABLE IF NOT EXISTS task_groups (
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_no VARCHAR(30) NOT NULL,
    group_type VARCHAR(30) NOT NULL CHECK (group_type IN ('warehouse_order', 'pick_batch', 'count_batch', 'production_dispatch', 'vas_batch', 'transport_trip', 'load_batch')),
    title VARCHAR(100),
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'released', 'assigned', 'in_progress', 'closed', 'cancelled')),
    priority INTEGER,
    work_area_id INTEGER,
    executor_type VARCHAR(20) CHECK (executor_type IN ('user', 'team', 'device')),
    executor_assignee VARCHAR(200),
    executor_candidates VARCHAR(500),
    executor_resource_id INTEGER,
    planned_start_at DATETIME,
    released_at DATETIME,
    closed_at DATETIME,
    parent_group_id INTEGER,
    org_id INTEGER NOT NULL,
    doc_ref_type VARCHAR(50),
    doc_ref_id INTEGER,
    remark VARCHAR(255),
    created_by VARCHAR(200),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, group_no)
)

-- 作业类型配置: 作业动作行为配置（是否需要 WT / 事务模式 / 允许来源）
CREATE TABLE IF NOT EXISTS task_kind_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind VARCHAR(40) NOT NULL,
    label VARCHAR(50) NOT NULL,
    category VARCHAR(20) NOT NULL,
    is_warehouse_task_required INTEGER NOT NULL DEFAULT 0,
    transaction_profile VARCHAR(30) NOT NULL,
    stock_mode VARCHAR(10) NOT NULL DEFAULT 'any',
    allowed_doc_ref_types VARCHAR(200),
    allowed_group_types VARCHAR(200),
    result_profile VARCHAR(30) NOT NULL DEFAULT 'none',
    is_mobile_enabled INTEGER NOT NULL DEFAULT 0,
    mobile_profile VARCHAR(40) NOT NULL DEFAULT 'none',
    is_offline_allowed INTEGER NOT NULL DEFAULT 0,
    offline_ttl_minutes INTEGER NOT NULL DEFAULT 4320,
    phase VARCHAR(10) NOT NULL DEFAULT 'P1',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, kind)
)

-- 后台任务执行记录: 后台作业每次执行尝试的账本（claim/lease/结果/重试，只读）
CREATE TABLE IF NOT EXISTS task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key VARCHAR(200) NOT NULL,
    job_id INTEGER NOT NULL,
    trigger_id INTEGER,
    task_id VARCHAR(200),
    status VARCHAR(200) NOT NULL,
    params TEXT,
    progress TEXT,
    attempt INTEGER,
    max_attempts INTEGER,
    scheduled_for REAL,
    claimed_at REAL,
    started_at REAL,
    finished_at REAL,
    lease_until REAL,
    worker_id VARCHAR(200),
    duration_ms INTEGER,
    result TEXT,
    error VARCHAR(200),
    next_retry_at REAL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, run_key)
)

-- 任务模板节点: Workflow 静态节点定义（定义层无状态；Run 启动时按版本克隆为 Task）
CREATE TABLE IF NOT EXISTS task_templates (
    id VARCHAR(200) PRIMARY KEY,
    workflow_id VARCHAR(200) NOT NULL,
    workflow_version INTEGER NOT NULL,
    node_id VARCHAR(200) NOT NULL,
    step_number INTEGER,
    parent_step_number INTEGER,
    group_name VARCHAR(200),
    title VARCHAR(200) NOT NULL,
    description TEXT,
    type VARCHAR(200) NOT NULL DEFAULT 'story',
    priority VARCHAR(200) DEFAULT 'P2',
    executor_type VARCHAR(200) NOT NULL,
    executor_assignee VARCHAR(200),
    executor_candidates TEXT,
    assign_policy VARCHAR(200) DEFAULT 'direct',
    executor_config TEXT,
    executor_fallback TEXT,
    claim_timeout_seconds INTEGER DEFAULT 300,
    timeout_seconds INTEGER,
    retry_policy TEXT,
    inputs_schema TEXT,
    outputs_schema TEXT,
    acceptance TEXT,
    sla TEXT,
    meta TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 任务执行记录: 任务执行记录 / 审计日志（append-only，不可删；每次迁移与事件配对）
CREATE TABLE IF NOT EXISTS task_worklogs (
    id VARCHAR(200) PRIMARY KEY,
    task_id VARCHAR(200) NOT NULL,
    workflow_run_id VARCHAR(200),
    event_id VARCHAR(200),
    entry_type VARCHAR(200) NOT NULL DEFAULT 'transition',
    actor VARCHAR(200),
    actor_kind VARCHAR(200),
    summary VARCHAR(200),
    detail TEXT,
    inputs_hash VARCHAR(200),
    outputs_hash VARCHAR(200),
    progress_pct INTEGER,
    doc_ref VARCHAR(200),
    trace_id VARCHAR(200),
    occurred_at DATETIME NOT NULL,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 税务分类: 税务分类字典（按客户 / 供应商 / 物料用途轴归组，决定默认税码）
CREATE TABLE IF NOT EXISTS tax_classifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(100) NOT NULL,
    applicable_to VARCHAR(200) NOT NULL CHECK (applicable_to IN ('customer', 'supplier', 'item')),
    country_id INTEGER,
    description TEXT,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (country_id) REFERENCES regions(id)
)

-- 税码: 税码字典（税种 / 方向 / 税务处理方式 / 税率取数方式 / 舍入方式）
CREATE TABLE IF NOT EXISTS tax_codes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(100) NOT NULL,
    country_id INTEGER,
    tax_type VARCHAR(200) NOT NULL CHECK (tax_type IN ('vat', 'gst', 'sales_tax', 'excise', 'customs_duty', 'other', 'none')),
    direction VARCHAR(200) NOT NULL DEFAULT 'both' CHECK (direction IN ('sales', 'purchase', 'both')),
    tax_treatment VARCHAR(200) NOT NULL DEFAULT 'standard' CHECK (tax_treatment IN ('standard', 'zero_rated', 'exempt', 'out_of_scope')),
    rate_source VARCHAR(200) NOT NULL DEFAULT 'internal' CHECK (rate_source IN ('internal', 'external')),
    rounding VARCHAR(200) NOT NULL DEFAULT 'round' CHECK (rounding IN ('none', 'round', 'ceil', 'floor', 'half_up', 'half_even', 'toward_zero', 'away_from_zero')),
    exemption_reason TEXT,
    external_tax_system VARCHAR(60),
    description TEXT,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (country_id) REFERENCES regions(id)
)

-- 税率: 税率（税码的生效期切片，半开区间 [effective_from, effective_to)）
CREATE TABLE IF NOT EXISTS tax_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tax_code_id INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    rate_percent REAL NOT NULL,
    is_provisional INTEGER NOT NULL DEFAULT 0,
    legal_basis VARCHAR(120),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (tax_code_id) REFERENCES tax_codes(id)
)

-- 租户: 租户（隔离容器）——平台层 / 本企业 / 客户租户
CREATE TABLE IF NOT EXISTS tenants (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    global_id VARCHAR(26) UNIQUE NOT NULL,
    code VARCHAR(60) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    tenant_type VARCHAR(20) NOT NULL CHECK (tenant_type IN ('platform', 'self', 'customer', 'partner')),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('provisioning', 'active', 'inactive', 'suspended', 'closed')),
    environment VARCHAR(20) NOT NULL DEFAULT 'production',
    region VARCHAR(30) NOT NULL DEFAULT 'cn-east',
    allowed_regions VARCHAR(200) NOT NULL DEFAULT 'cn-east',
    parent_tenant_id INTEGER,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME
)

-- 销售区域: 销售区域树——按 parent_id 自引用分层，表达客户与订单的责任归属
CREATE TABLE IF NOT EXISTS territories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(128) NOT NULL,
    parent_id INTEGER,
    level INTEGER,
    owner_org_id INTEGER,
    territory_type VARCHAR(200) NOT NULL DEFAULT 'geographic' CHECK (territory_type IN ('geographic', 'industry', 'account', 'channel')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (parent_id) REFERENCES territories(id),
    FOREIGN KEY (owner_org_id) REFERENCES orgs(id)
)

-- 客户区域分配: 客户与销售区域的分配关系（按生效日期区分，可设主区域与优先级）
CREATE TABLE IF NOT EXISTS territory_account_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_account_id INTEGER NOT NULL,
    territory_id INTEGER NOT NULL,
    effective_from DATETIME,
    effective_to DATETIME,
    is_primary INTEGER NOT NULL DEFAULT 0,
    priority INTEGER,
    assignment_source VARCHAR(16) NOT NULL DEFAULT 'manual' CHECK (assignment_source IN ('manual', 'rule', 'import')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (territory_id) REFERENCES territories(id)
)

-- 测试对象: 用于测试的临时对象
CREATE TABLE IF NOT EXISTS test_objects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(200) NOT NULL,
    code VARCHAR(200) UNIQUE NOT NULL,
    price REAL,
    active INTEGER DEFAULT 1,
    description TEXT
)

-- 测试表: 用于简单事务测试的表
CREATE TABLE IF NOT EXISTS test_table (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(200) NOT NULL,
    status VARCHAR(200) DEFAULT 'pending'
)

-- 工时单: 外部人员工时单（按派工与结算周期汇总工时，含审批与开票状态）
CREATE TABLE IF NOT EXISTS timesheets (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timesheet_no VARCHAR(64) NOT NULL,
    external_work_order_id INTEGER NOT NULL,
    period_start DATETIME NOT NULL,
    period_end DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'invoiced')),
    total_hours REAL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, timesheet_no)
)

-- 工时明细: 工时单逐日明细（工作日期、正常/加班工时、任务说明与审批人）
CREATE TABLE IF NOT EXISTS timesheet_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timesheet_id INTEGER NOT NULL,
    work_date DATETIME NOT NULL,
    hours REAL NOT NULL DEFAULT 0,
    ot_hours REAL DEFAULT 0,
    labor_type VARCHAR(200) NOT NULL DEFAULT 'work' CHECK (labor_type IN ('work', 'travel', 'standby', 'training')),
    time_entry_id INTEGER,
    task_desc TEXT,
    approver_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 工时记录: 实际工时记录（资源 × 日期 × 分钟 + 任务/作业步骤锚点）
CREATE TABLE IF NOT EXISTS time_entries (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_date DATETIME NOT NULL,
    resource_id INTEGER NOT NULL,
    minutes INTEGER NOT NULL,
    project_task_id INTEGER,
    work_order_id INTEGER,
    work_order_operation_id INTEGER,
    resource_assignment_id INTEGER,
    entry_type VARCHAR(200) NOT NULL DEFAULT 'manual' CHECK (entry_type IN ('manual', 'timer', 'import')),
    billable INTEGER NOT NULL DEFAULT 1,
    labor_type VARCHAR(200) NOT NULL DEFAULT 'work' CHECK (labor_type IN ('work', 'travel', 'standby', 'training')),
    rate_id INTEGER,
    rate_amount REAL,
    ot_multiplier REAL,
    cost_amount REAL,
    source_system VARCHAR(20) CHECK (source_system IN ('erp', 'hcm', 'hcm_device', 'device', 'supplier')),
    origin_key VARCHAR(120),
    started_at DATETIME,
    ended_at DATETIME,
    ot_minutes INTEGER,
    approval_status VARCHAR(20) CHECK (approval_status IN ('not_submitted', 'submitted', 'approved', 'rejected', 'cancelled', 'expired')),
    approval_ref VARCHAR(120),
    note VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (resource_id) REFERENCES resources(id),
    FOREIGN KEY (project_task_id) REFERENCES project_tasks(id),
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id),
    FOREIGN KEY (work_order_operation_id) REFERENCES work_order_operations(id),
    FOREIGN KEY (resource_assignment_id) REFERENCES resource_assignments(id)
)

-- 时间录入码: 时间录入码字典（类别、计量单位、有效期、状态）
CREATE TABLE IF NOT EXISTS time_entry_codes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    category VARCHAR(16) NOT NULL DEFAULT 'WORK' CHECK (category IN ('WORK', 'OVERTIME', 'ABSENCE', 'MANUAL')),
    unit VARCHAR(16) NOT NULL DEFAULT 'HOUR' CHECK (unit IN ('DAY', 'HOUR', 'MINUTE')),
    org_id INTEGER,
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 调拨单: 调拨单头（行见 transfer_order_line）
CREATE TABLE IF NOT EXISTS transfer_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_order_no VARCHAR(30) NOT NULL,
    transfer_date DATETIME NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'released', 'closed', 'cancelled', 'reversed')),
    approval_status VARCHAR(20) NOT NULL DEFAULT 'not_required' CHECK (approval_status IN ('not_required', 'pending', 'approved', 'rejected')),
    fulfillment_status VARCHAR(30) CHECK (fulfillment_status IN ('open', 'partially_shipped', 'shipped', 'partially_received', 'received')),
    from_org_id INTEGER NOT NULL,
    to_org_id INTEGER NOT NULL,
    legal_entity_id INTEGER NOT NULL,
    from_location_id INTEGER,
    to_location_id INTEGER,
    project_id INTEGER,
    actual_ship_date DATETIME,
    carrier_name VARCHAR(100),
    waybill_no VARCHAR(50),
    remark TEXT,
    source VARCHAR(20) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'replenishment')),
    replenishment_request_no VARCHAR(40),
    reversal_of_transfer_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, transfer_order_no),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (from_org_id) REFERENCES orgs(id),
    FOREIGN KEY (to_org_id) REFERENCES orgs(id),
    FOREIGN KEY (legal_entity_id) REFERENCES orgs(id),
    FOREIGN KEY (from_location_id) REFERENCES locations(id),
    FOREIGN KEY (to_location_id) REFERENCES locations(id),
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (reversal_of_transfer_id) REFERENCES transfer_orders(id)
)

-- 调拨单行: 调拨单行（本波仅标准物料行 TRF_GOODS）
CREATE TABLE IF NOT EXISTS transfer_order_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transfer_order_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    serial_no VARCHAR(200),
    hu_no VARCHAR(40),
    hu_type VARCHAR(20) CHECK (hu_type IN ('pallet', 'carton', 'bin', 'container', 'other')),
    qty_shipped REAL NOT NULL DEFAULT 0,
    qty_received REAL NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed', 'cancelled')),
    fulfillment_status VARCHAR(30) CHECK (fulfillment_status IN ('open', 'partially_shipped', 'shipped', 'partially_received', 'received')),
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (transfer_order_id) REFERENCES transfer_orders(id),
    FOREIGN KEY (line_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 调拨发货单: 调拨发货单头（行见 transfer_shipment_line）
CREATE VIEW IF NOT EXISTS transfer_shipments AS SELECT id,
       delivery_no AS shipment_no,
       order_id AS transfer_order_id,
       COALESCE(shipped_at, planned_date) AS ship_date,
       carrier_id,
       carrier_name,
       waybill_no,
       status,
       remark,
       created_at,
       updated_at,
       tenant_id
FROM deliveries
WHERE doc_type = 'internal_transfer'
  AND title_transfer_point = 'departure'


-- 调拨发货行: 调拨发货单行（挂载到调拨行）
CREATE VIEW IF NOT EXISTS transfer_shipment_lines AS SELECT l.id,
       l.delivery_id AS transfer_shipment_id,
       l.line_no,
       l.order_line_id AS transfer_order_line_id,
       l.planned_qty AS qty,
       l.remark,
       l.created_at,
       l.updated_at,
       l.tenant_id
FROM delivery_lines l
WHERE l.delivery_id IN (
    SELECT id FROM deliveries
    WHERE doc_type = 'internal_transfer'
      AND title_transfer_point = 'departure')


-- 月台预约: 月台门与时段预约（P2；不产账、不建任务、不改单据状态）
CREATE TABLE IF NOT EXISTS transport_appointments (
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    appointment_no VARCHAR(30) NOT NULL,
    doc_ref_type VARCHAR(50) NOT NULL,
    doc_ref_id INTEGER NOT NULL,
    handover_type VARCHAR(20) NOT NULL,
    dock_resource_id INTEGER,
    scheduled_start_at DATETIME NOT NULL,
    scheduled_end_at DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'requested',
    checked_in_at DATETIME,
    completed_at DATETIME,
    cancelled_reason VARCHAR(255),
    org_id INTEGER NOT NULL,
    note VARCHAR(255),
    created_by VARCHAR(200),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, appointment_no),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (dock_resource_id) REFERENCES resources(id)
)

-- 运输设备组: 运输设备组（设备规格与容量约束主数据）
CREATE TABLE IF NOT EXISTS transport_equipment_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    transport_mode_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    max_weight REAL,
    weight_uom_id INTEGER,
    max_volume REAL,
    volume_uom_id INTEGER,
    usable_length REAL,
    usable_width REAL,
    usable_height REAL,
    length_uom_id INTEGER,
    is_temp_controlled INTEGER NOT NULL DEFAULT 0,
    temp_min REAL,
    temp_max REAL,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (transport_mode_id) REFERENCES transport_modes(id),
    FOREIGN KEY (weight_uom_id) REFERENCES uoms(id),
    FOREIGN KEY (volume_uom_id) REFERENCES uoms(id),
    FOREIGN KEY (length_uom_id) REFERENCES uoms(id)
)

-- 月台交接: 装卸/回空的月台活动事实记录（不产账、不建任务）
CREATE TABLE IF NOT EXISTS transport_handovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_ref_type VARCHAR(50) NOT NULL,
    doc_ref_id INTEGER NOT NULL,
    handover_type VARCHAR(20) NOT NULL,
    seq INTEGER NOT NULL,
    appointment_id INTEGER,
    actual_dock_resource_id INTEGER,
    actual_carrier_id INTEGER,
    actual_carrier_party_id INTEGER,
    actual_vehicle_resource_id INTEGER,
    actual_trailer_resource_id INTEGER,
    actual_driver_resource_id INTEGER,
    plate_no VARCHAR(20),
    driver_name VARCHAR(80),
    seal_no VARCHAR(40),
    actual_start_at DATETIME NOT NULL,
    actual_end_at DATETIME,
    handover_by VARCHAR(200),
    signature_ref VARCHAR(255),
    attachment_ref VARCHAR(255),
    discrepancy_code VARCHAR(40),
    note VARCHAR(255),
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (actual_carrier_id) REFERENCES carriers(id),
    FOREIGN KEY (appointment_id) REFERENCES transport_appointments(id),
    FOREIGN KEY (actual_dock_resource_id) REFERENCES resources(id),
    FOREIGN KEY (actual_carrier_party_id) REFERENCES parties(id),
    FOREIGN KEY (actual_vehicle_resource_id) REFERENCES resources(id),
    FOREIGN KEY (actual_trailer_resource_id) REFERENCES resources(id),
    FOREIGN KEY (actual_driver_resource_id) REFERENCES resources(id)
)

-- 运输线路: 运输线路（层级 + 编码端点，按运输方式区分）
CREATE TABLE IF NOT EXISTS transport_lanes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30),
    from_level VARCHAR(200) NOT NULL CHECK (from_level IN ('location', 'postal3', 'postal5', 'city', 'state', 'country', 'zone')),
    from_code VARCHAR(40) NOT NULL,
    to_level VARCHAR(200) NOT NULL CHECK (to_level IN ('location', 'postal3', 'postal5', 'city', 'state', 'country', 'zone')),
    to_code VARCHAR(40) NOT NULL,
    transport_mode_id INTEGER NOT NULL,
    distance_km REAL,
    distance_source VARCHAR(200) CHECK (distance_source IN ('lookup', 'estimate', 'external', 'manual')),
    service_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    valid_from DATETIME,
    valid_to DATETIME,
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (transport_mode_id) REFERENCES transport_modes(id),
    FOREIGN KEY (service_id) REFERENCES transport_services(id)
)

-- 运输方式: 运输方式配置（TL / LTL / 包裹 / 铁路 / 航空 / 海运）
CREATE TABLE IF NOT EXISTS transport_modes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL,
    name VARCHAR(60) NOT NULL,
    mode_group VARCHAR(200) NOT NULL CHECK (mode_group IN ('truck', 'rail', 'air', 'ocean', 'parcel', 'intermodal')),
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 时效服务: 运输时效档（在途时长、截单时间、取件日历）
CREATE TABLE IF NOT EXISTS transport_services (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    transport_mode_id INTEGER NOT NULL,
    carrier_id INTEGER,
    transit_days INTEGER NOT NULL DEFAULT 0,
    transit_hours INTEGER,
    cutoff_time VARCHAR(5),
    calendar_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (transport_mode_id) REFERENCES transport_modes(id),
    FOREIGN KEY (carrier_id) REFERENCES carriers(id),
    FOREIGN KEY (calendar_id) REFERENCES calendars(id)
)

-- 运输区域: 运输区域（邮编簇/区域簇/库位簇/自定义，lane 端点 zone 编码来源）
CREATE TABLE IF NOT EXISTS transport_zones (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    zone_type VARCHAR(20) NOT NULL DEFAULT 'custom' CHECK (zone_type IN ('postal_cluster', 'region_cluster', 'location_cluster', 'custom')),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 运输区域成员: 运输区域成员（区域包含的端点层级 + 编码）
CREATE TABLE IF NOT EXISTS transport_zone_members (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    zone_id INTEGER NOT NULL,
    member_level VARCHAR(20) NOT NULL CHECK (member_level IN ('location', 'postal3', 'postal5', 'city', 'state', 'country')),
    member_code VARCHAR(80) NOT NULL,
    note VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (zone_id) REFERENCES transport_zones(id)
)

-- 类型字典: 类型字典（单据类型 / 行类型的统一载体，按 scope_bo + level 判别）
CREATE TABLE IF NOT EXISTS type_definitions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(50) NOT NULL,
    scope_bo VARCHAR(40) NOT NULL,
    level VARCHAR(200) NOT NULL CHECK (level IN ('header', 'line')),
    document_category VARCHAR(200) DEFAULT 'standard' CHECK (document_category IN ('standard', 'rush', 'return', 'exchange', 'credit_memo', 'debit_memo', 'consignment', 'loan', 'prepayment', 'invoice', 'cancellation')),
    document_role VARCHAR(32),
    direction INTEGER NOT NULL DEFAULT 1,
    reversal_type_id INTEGER,
    is_default INTEGER NOT NULL DEFAULT 0,
    default_type_id INTEGER,
    number_sequence_id INTEGER,
    line_category VARCHAR(200) DEFAULT 'material' CHECK (line_category IN ('material', 'service', 'return', 'free_of_charge', 'text', 'freight', 'misc', 'asset', 'expense', 'subcontract')),
    delivery_relevant INTEGER NOT NULL DEFAULT 1,
    milestone_flow TEXT,
    asn_required INTEGER DEFAULT 0,
    pod_required INTEGER DEFAULT 0,
    rejection_enabled INTEGER DEFAULT 0,
    carrier_required INTEGER DEFAULT 0,
    putaway_required INTEGER DEFAULT 0,
    transit_mode VARCHAR(200) DEFAULT 'none' CHECK (transit_mode IN ('none', 'memo', 'inventory')),
    transit_location_id INTEGER,
    transit_org_id INTEGER,
    transit_overdue_days INTEGER,
    tolerance_qty REAL DEFAULT 0,
    tolerance_pct REAL DEFAULT 0,
    backorder_policy VARCHAR(200) DEFAULT 'ask' CHECK (backorder_policy IN ('ask', 'create', 'close')),
    claim_window_days INTEGER DEFAULT 30,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    uid TEXT(40),
    FOREIGN KEY (default_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (number_sequence_id) REFERENCES number_sequences(id),
    FOREIGN KEY (reversal_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (transit_org_id) REFERENCES orgs(id)
)

-- 计量单位: 计量单位主数据（基础最小集）
CREATE TABLE IF NOT EXISTS uoms (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL,
    name VARCHAR(50) NOT NULL,
    uom_group_id INTEGER NOT NULL,
    decimal_places INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (uom_group_id) REFERENCES uom_groups(id)
)

-- 计量单位组换算: 计量单位组换算（组内单位与组基本单位的标准换算率）
CREATE TABLE IF NOT EXISTS uom_conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uom_group_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    factor REAL NOT NULL,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (uom_group_id) REFERENCES uom_groups(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 计量单位组: 计量单位组（类层主对象，定义组内换算基准）
CREATE TABLE IF NOT EXISTS uom_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(20) NOT NULL,
    name VARCHAR(50) NOT NULL,
    base_uom_id INTEGER,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (base_uom_id) REFERENCES uoms(id)
)

-- 条件更新组: 条件更新组（累计用量组）——累计用量的上限配置
CREATE TABLE IF NOT EXISTS usage_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(100) NOT NULL,
    max_amount REAL,
    max_quantity REAL,
    max_documents INTEGER,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 用户: 系统用户，支持本地认证和SSO集成
CREATE TABLE IF NOT EXISTS users (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username VARCHAR(200) NOT NULL,
    email VARCHAR(200) NOT NULL,
    party_id INTEGER,
    primary_org_id INTEGER,
    password_hash VARCHAR(200),
    display_name VARCHAR(200) NOT NULL,
    status VARCHAR(200) DEFAULT 'active',
    sso_provider VARCHAR(200),
    sso_user_id VARCHAR(200),
    must_change_password INTEGER DEFAULT 0,
    password_history VARCHAR(200) DEFAULT '[]',
    last_login_at DATETIME,
    created_at DATETIME,
    locale VARCHAR(200) DEFAULT 'zh-CN' CHECK (locale IN ('zh-CN', 'en-US', 'en-GB')),
    timezone VARCHAR(200) DEFAULT 'Asia/Shanghai',
    date_style VARCHAR(200) DEFAULT 'medium' CHECK (date_style IN ('full', 'long', 'medium', 'short')),
    time_style VARCHAR(200) DEFAULT 'short' CHECK (time_style IN ('full', 'long', 'medium', 'short')),
    hour_cycle INTEGER DEFAULT 24 CHECK (hour_cycle IN ('12', '24')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT,
    UNIQUE (tenant_id, username)
)

-- 供应商档案: 供应商档案（我方与某 party 的供应商关系侧商务属性；挂在 party_relation(role='vendor') 之上 1:1）
CREATE TABLE IF NOT EXISTS vendor_accounts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    relation_id INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    supplier_type VARCHAR(16) CHECK (supplier_type IN ('staffing_agency', 'consulting', 'sow_vendor', 'individual')),
    performance_score REAL,
    tax_classification_id INTEGER,
    default_payment_term_id INTEGER,
    default_outsourcing_location_id INTEGER,
    invoice_match_mode VARCHAR(20) CHECK (invoice_match_mode IN ('po_based', 'gr_based', 'shipment_based', 'consignment_based')),
    invoice_price_tolerance_override REAL,
    invoice_qty_tolerance_override REAL,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, relation_id),
    FOREIGN KEY (tax_classification_id) REFERENCES tax_classifications(id),
    FOREIGN KEY (default_payment_term_id) REFERENCES payment_terms(id),
    FOREIGN KEY (default_outsourcing_location_id) REFERENCES locations(id)
)

-- 供应商品类授权: 供应商 × 采购品类的带状态授权关系（ASL，唯一授权真源）
CREATE TABLE IF NOT EXISTS vendor_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_relation_id INTEGER NOT NULL,
    supplier_category_id INTEGER NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'suspended', 'expired', 'revoked', 'rejected')),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    source VARCHAR(200) NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'sourcing', 'qualification', 'temporary_grant', 'import')),
    is_preferred INTEGER NOT NULL DEFAULT 0,
    status_reason VARCHAR(500),
    approved_by INTEGER,
    approved_at DATETIME,
    remark VARCHAR(500),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (vendor_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (supplier_category_id) REFERENCES supplier_categories(id)
)

-- 供应商品类授权事件: 单据提交时的供应商品类授权结论（append-only 历史真源）
CREATE TABLE IF NOT EXISTS vendor_category_authorization_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vendor_relation_id INTEGER NOT NULL,
    supplier_category_id INTEGER,
    asl_id INTEGER,
    decision VARCHAR(200) NOT NULL CHECK (decision IN ('allow', 'deny')),
    reason_code VARCHAR(64),
    gate_mode VARCHAR(200) NOT NULL CHECK (gate_mode IN ('off', 'warn', 'enforce')),
    as_of DATETIME NOT NULL,
    document_type VARCHAR(40) NOT NULL,
    document_id INTEGER,
    document_no VARCHAR(64),
    document_line_id INTEGER,
    item_id INTEGER,
    org_id INTEGER,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 采购发票: 采购发票头（供应商来票 / 贷项 / 借项 / 取消单）
CREATE TABLE IF NOT EXISTS vendor_invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no VARCHAR(30) NOT NULL,
    document_type_id INTEGER NOT NULL,
    document_category VARCHAR(20) NOT NULL DEFAULT 'invoice' CHECK (document_category IN ('invoice', 'prepayment', 'credit_memo', 'debit_memo', 'cancellation', 'adjustment')),
    direction INTEGER NOT NULL DEFAULT 1 CHECK (direction IN ('1', '-1')),
    invoice_date DATETIME NOT NULL,
    received_date DATETIME,
    posting_date DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted', 'posted', 'cancelled', 'reversed')),
    match_status VARCHAR(20) NOT NULL DEFAULT 'unmatched' CHECK (match_status IN ('unmatched', 'matched', 'exception', 'overridden')),
    match_mode VARCHAR(20) NOT NULL DEFAULT 'po_based' CHECK (match_mode IN ('po_based', 'gr_based', 'shipment_based', 'consignment_based')),
    supplier_account_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    supplier_site_text VARCHAR(512),
    supplier_tax_no VARCHAR(64),
    currency_id INTEGER NOT NULL,
    exchange_rate REAL,
    exchange_rate_type VARCHAR(20),
    exchange_rate_date DATETIME,
    payment_term_id INTEGER,
    purchase_org_id INTEGER,
    org_id INTEGER NOT NULL,
    supplier_invoice_no VARCHAR(60),
    contract_id INTEGER,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    rounding_diff REAL DEFAULT 0,
    supplier_gross_amount REAL,
    match_pricing_mode VARCHAR(20) NOT NULL DEFAULT 'po_price' CHECK (match_pricing_mode IN ('po_price', 'receipt_price', 'manual')),
    match_exception_reason VARCHAR(200) CHECK (match_exception_reason IN ('price_over_tolerance', 'price_under_tolerance', 'qty_over_receipt_tolerance', 'qty_over_order_tolerance', 'no_receipt', 'VI_NO_RECEIPT', 'manual_pricing_required', 'receipt_price_mode', 'price_source_inconsistent', 'VI_TAX_MISMATCH', 'VI_PO_TAX_MISMATCH', 'VI_FREIGHT_OVER_TOLERANCE', 'VI_CHARGE_EXHAUSTED', 'VI_CHARGE_UNANCHORED')),
    exception_owner_id INTEGER,
    exception_disposition VARCHAR(30) CHECK (exception_disposition IN ('return_to_supplier', 'price_adjust', 'partial_accept', 'hold')),
    match_matched_at DATETIME,
    match_matched_by VARCHAR(200),
    settlement_mode VARCHAR(20) NOT NULL DEFAULT 'supplier_invoice' CHECK (settlement_mode IN ('supplier_invoice', 'ers')),
    reversal_of_invoice_id INTEGER,
    reversal_reason VARCHAR(256),
    adjustment_of_invoice_id INTEGER,
    adjustment_direction VARCHAR(10) CHECK (adjustment_direction IN ('increase', 'decrease')),
    adjustment_reason VARCHAR(256),
    remark TEXT,
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_at DATETIME,
    updated_by VARCHAR(200),
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (supplier_account_id) REFERENCES vendor_accounts(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id),
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (purchase_org_id) REFERENCES orgs(id),
    FOREIGN KEY (reversal_of_invoice_id) REFERENCES vendor_invoices(id),
    FOREIGN KEY (adjustment_of_invoice_id) REFERENCES vendor_invoices(id),
    FOREIGN KEY (contract_id) REFERENCES purchase_contracts(id)
)

-- 采购发票行: 采购发票行（来源：采购订单计划行 / 收货行 / 原发票行 / 退货行 / 手工）
CREATE TABLE IF NOT EXISTS vendor_invoice_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    schedule_id INTEGER,
    contract_line_id INTEGER,
    contract_schedule_id INTEGER,
    order_line_id INTEGER,
    receipt_line_id INTEGER,
    shipment_line_id INTEGER,
    invoice_line_id INTEGER,
    return_line_id INTEGER,
    consignment_settlement_line_id INTEGER,
    freight_match_key VARCHAR(64),
    item_id INTEGER,
    item_group_id INTEGER,
    line_type_id INTEGER,
    description VARCHAR(500),
    qty REAL NOT NULL DEFAULT 0,
    uom_id INTEGER,
    unit_price REAL NOT NULL DEFAULT 0,
    price_includes_tax INTEGER NOT NULL DEFAULT 0,
    tax_rate_percent REAL,
    net_amount REAL NOT NULL DEFAULT 0,
    tax_amount REAL NOT NULL DEFAULT 0,
    gross_amount REAL NOT NULL DEFAULT 0,
    allocated_charge_amount REAL NOT NULL DEFAULT 0,
    po_unit_price REAL,
    price_source VARCHAR(20) CHECK (price_source IN ('po', 'manual', 'adjustment')),
    price_trace TEXT,
    price_diff_amount REAL,
    price_diff_percent REAL,
    qty_over_receipt REAL,
    match_status VARCHAR(20) NOT NULL DEFAULT 'unmatched' CHECK (match_status IN ('unmatched', 'matched', 'exception', 'overridden', 'no_receipt')),
    match_exception_reason VARCHAR(200),
    override_reason VARCHAR(200),
    overridden_by VARCHAR(200),
    overridden_at DATETIME,
    tax_code_id INTEGER,
    currency_id INTEGER,
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_at DATETIME,
    updated_by VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (invoice_id) REFERENCES vendor_invoices(id),
    FOREIGN KEY (schedule_id) REFERENCES purchase_order_schedules(id),
    FOREIGN KEY (contract_line_id) REFERENCES purchase_contract_lines(id),
    FOREIGN KEY (contract_schedule_id) REFERENCES purchase_contract_schedules(id),
    FOREIGN KEY (invoice_line_id) REFERENCES vendor_invoice_lines(id)
)

-- 应付期次: 采购发票应付期次（过账时按付款条件生成，只读）
CREATE TABLE IF NOT EXISTS vendor_invoice_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    schedule_no INTEGER NOT NULL,
    payment_term_line_id INTEGER,
    ratio_percent REAL NOT NULL,
    due_date DATETIME NOT NULL,
    amount REAL NOT NULL,
    amount_applied REAL NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'partial', 'closed', 'cancelled')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (invoice_id) REFERENCES vendor_invoices(id),
    FOREIGN KEY (payment_term_line_id) REFERENCES payment_term_lines(id)
)

-- 供应商地点: 供应商地点绑定（关系 × 地点 + 生效期；site 主数据在 locations）
CREATE TABLE IF NOT EXISTS vendor_sites (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_relation_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    site_type VARCHAR(20) CHECK (site_type IN ('factory', 'warehouse', 'office', 'receiving')),
    valid_from DATETIME NOT NULL,
    valid_to DATETIME,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    contact_name VARCHAR(100),
    contact_phone VARCHAR(50),
    contact_email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (party_relation_id) REFERENCES party_relations(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 仓储任务物理事实: 移动类任务的源/目标/物料/数量/HU 物理事实（1:1 扩展 task）
CREATE TABLE IF NOT EXISTS warehouse_tasks (
    task_id VARCHAR(200) NOT NULL,
    work_area_id INTEGER,
    from_location_id INTEGER NOT NULL,
    to_location_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    base_qty REAL NOT NULL,
    batch_id INTEGER,
    stock_status VARCHAR(20) NOT NULL DEFAULT 'unrestricted',
    hu_id INTEGER,
    reservation_id INTEGER,
    wave_id INTEGER,
    wave_line_id INTEGER,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, task_id)
)

-- 波次: 需求分批与分配入口（不产账）
CREATE TABLE IF NOT EXISTS waves (
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wave_no VARCHAR(30) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    strategy_sequence_id INTEGER,
    planned_start_at DATETIME,
    released_at DATETIME,
    closed_at DATETIME,
    org_id INTEGER NOT NULL,
    wave_template_id INTEGER,
    allocation_mode VARCHAR(20) NOT NULL DEFAULT 'fefo' CHECK (allocation_mode IN ('fefo', 'fifo', 'lifo', 'lefo', 'qty_desc', 'qty_asc', 'location_seq')),
    is_prefer_full_hu INTEGER NOT NULL DEFAULT 0,
    is_clear_location INTEGER NOT NULL DEFAULT 0,
    min_remaining_shelf_life_days INTEGER,
    task_split_rule_json TEXT,
    remark VARCHAR(255),
    created_by VARCHAR(200),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, wave_no)
)

-- 波次需求行: 波次需求行（只存需求，不存分配量）
CREATE TABLE IF NOT EXISTS wave_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    wave_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    demand_object_type VARCHAR(50) NOT NULL,
    demand_object_id INTEGER NOT NULL,
    demand_line_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    qty_requested REAL NOT NULL,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 波次模板: 波次选单/分配/切任务配置模板（复用执行段快照到 wave）
CREATE TABLE IF NOT EXISTS wave_templates (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    org_id INTEGER NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'inactive')),
    selection_rule_json TEXT,
    allocation_mode VARCHAR(20) NOT NULL DEFAULT 'fefo' CHECK (allocation_mode IN ('fefo', 'fifo', 'lifo', 'lefo', 'qty_desc', 'qty_asc', 'location_seq')),
    is_prefer_full_hu INTEGER NOT NULL DEFAULT 0,
    is_clear_location INTEGER NOT NULL DEFAULT 0,
    min_remaining_shelf_life_days INTEGER,
    task_split_rule_json TEXT,
    remark VARCHAR(255),
    created_at DATETIME NOT NULL,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)

-- 工作流定义: 编排定义层（版本化；定义层无状态——节点/边只描述主干与分支块）
CREATE TABLE IF NOT EXISTS workflows (
    id VARCHAR(200) PRIMARY KEY,
    workflow_key VARCHAR(200) NOT NULL,
    version INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    owner VARCHAR(200),
    trigger_kind VARCHAR(200) DEFAULT 'manual',
    trigger_expr VARCHAR(200),
    edges TEXT,
    sla TEXT,
    meta TEXT,
    created_by VARCHAR(200),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 工作流运行实例: 编排实例层（无独立状态列；进度由子任务状态派生聚合）
CREATE TABLE IF NOT EXISTS workflow_runs (
    id VARCHAR(200) PRIMARY KEY,
    workflow_id VARCHAR(200) NOT NULL,
    workflow_key VARCHAR(200),
    workflow_version INTEGER NOT NULL,
    name VARCHAR(200),
    trigger_kind VARCHAR(200),
    idempotency_key VARCHAR(200),
    definition_snapshot TEXT,
    variables TEXT,
    inputs TEXT,
    outputs TEXT,
    created_by VARCHAR(200),
    created_at DATETIME,
    started_at DATETIME,
    finished_at DATETIME,
    meta TEXT,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)

-- 作业区: 仓内作业区（按作业动作聚合库位；不承载库存结构）
CREATE TABLE IF NOT EXISTS work_areas (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL,
    name VARCHAR(60) NOT NULL,
    warehouse_id INTEGER NOT NULL,
    area_type VARCHAR(200) NOT NULL CHECK (area_type IN ('pick', 'putaway', 'replenish', 'count', 'quarantine', 'line_side', 'vas', 'staging')),
    priority INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(200) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (warehouse_id) REFERENCES locations(id)
)

-- 作业区成员库位: 作业区与库位的成员关系（多对多；同仓校验）
CREATE TABLE IF NOT EXISTS work_area_locations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_area_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_area_id) REFERENCES work_areas(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)

-- 作业区工作中心: 作业区与工作中心的成员关系（多对多；叶子节点 + 同仓校验）
CREATE TABLE IF NOT EXISTS work_area_resource_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_area_id INTEGER NOT NULL,
    resource_group_id INTEGER NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_area_id) REFERENCES work_areas(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id)
)

-- 作业定义: 标准作业定义——工艺路线（routing）/ 服务模板（service_template）
CREATE TABLE IF NOT EXISTS work_definitions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    definition_kind VARCHAR(200) NOT NULL DEFAULT 'routing' CHECK (definition_kind IN ('routing', 'recipe', 'service_template', 'maintenance', 'standard_operation')),
    item_id INTEGER,
    revision VARCHAR(20) NOT NULL DEFAULT 'A',
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'obsolete')),
    org_id INTEGER,
    description TEXT,
    base_qty REAL,
    base_uom_id INTEGER,
    batch_qty REAL,
    batch_policy VARCHAR(30) NOT NULL DEFAULT 'own_each' CHECK (batch_policy IN ('own_each', 'same_number_as_primary', 'none')),
    valid_from DATETIME,
    valid_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (base_uom_id) REFERENCES uoms(id)
)

-- 任务清单备件需求: 作业定义的备件需求（按工序或整单）
CREATE TABLE IF NOT EXISTS work_definition_item_requirements (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL,
    operation_seq INTEGER,
    item_id INTEGER NOT NULL,
    qty_per REAL NOT NULL,
    uom_id INTEGER NOT NULL,
    is_optional INTEGER NOT NULL DEFAULT 0,
    is_adhoc INTEGER NOT NULL DEFAULT 0,
    substitute_group VARCHAR(30),
    supply_type VARCHAR(20) DEFAULT 'push' CHECK (supply_type IN ('push', 'pull')),
    flushing_principle VARCHAR(30) CHECK (flushing_principle IN ('manual', 'start', 'finish', 'available_at_location')),
    note VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (definition_id) REFERENCES work_definitions(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (uom_id) REFERENCES uoms(id)
)

-- 作业定义工序: 作业定义下的工序（顺序、工时、产量倍数、资源组）
CREATE TABLE IF NOT EXISTS work_definition_operations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    sequence_id INTEGER,
    operation_name VARCHAR(128) NOT NULL,
    resource_group_id INTEGER,
    setup_minutes INTEGER NOT NULL DEFAULT 0,
    teardown_minutes INTEGER NOT NULL DEFAULT 0,
    run_minutes INTEGER NOT NULL DEFAULT 0,
    queue_minutes INTEGER NOT NULL DEFAULT 0,
    move_minutes INTEGER NOT NULL DEFAULT 0,
    travel_minutes INTEGER NOT NULL DEFAULT 0,
    qty_per REAL NOT NULL DEFAULT 1,
    source_standard_operation_id INTEGER,
    is_referenced INTEGER NOT NULL DEFAULT 0,
    is_count_point INTEGER NOT NULL DEFAULT 1,
    is_auto_transact INTEGER NOT NULL DEFAULT 0,
    is_outside_processing INTEGER NOT NULL DEFAULT 0,
    default_subcontractor_party_id INTEGER,
    min_queue_minutes REAL,
    max_queue_minutes REAL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'obsolete')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (definition_id) REFERENCES work_definitions(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (sequence_id) REFERENCES work_definition_sequences(id),
    FOREIGN KEY (default_subcontractor_party_id) REFERENCES parties(id)
)

-- 工序产出: 工序的产出清单（主产品 / 联产品 / 副产品）
CREATE TABLE IF NOT EXISTS work_definition_operation_outputs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id INTEGER NOT NULL,
    output_type VARCHAR(40) NOT NULL DEFAULT 'product' CHECK (output_type IN ('product', 'co_product', 'by_product')),
    item_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    qty_uom_id INTEGER,
    is_primary INTEGER NOT NULL DEFAULT 0,
    cost_allocation_pct REAL,
    description VARCHAR(255),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (operation_id) REFERENCES work_definition_operations(id),
    FOREIGN KEY (item_id) REFERENCES items(id),
    FOREIGN KEY (qty_uom_id) REFERENCES uoms(id)
)

-- 作业定义序列: 作业定义下的路线序列（标准 / 整条替代），供工序按序列归组
CREATE TABLE IF NOT EXISTS work_definition_sequences (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id INTEGER NOT NULL,
    seq_no INTEGER NOT NULL,
    seq_type VARCHAR(200) NOT NULL DEFAULT 'std' CHECK (seq_type IN ('std', 'parallel', 'alternative')),
    description VARCHAR(255),
    branch_operation_seq INTEGER,
    return_operation_seq INTEGER,
    lot_min REAL,
    lot_max REAL,
    priority INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (definition_id) REFERENCES work_definitions(id)
)

-- 服务工单: 服务工单头（SLA 里程碑见 sla_milestone，服务事件见 service_event）
CREATE TABLE IF NOT EXISTS work_orders (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_no VARCHAR(32) NOT NULL,
    order_type VARCHAR(200) NOT NULL DEFAULT 'service' CHECK (order_type IN ('service', 'production', 'repair', 'install', 'maintenance')),
    schedule_id INTEGER,
    source_demand_type VARCHAR(40) CHECK (source_demand_type IN ('sales_order_schedule', 'sales_order_line', 'project_task', 'manual', 'rework')),
    source_demand_id INTEGER,
    order_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    planned_qty REAL,
    project_id INTEGER,
    project_task_id INTEGER,
    customer_account_id INTEGER,
    severity VARCHAR(20) CHECK (severity IN ('critical', 'high', 'medium', 'low')),
    channel VARCHAR(20) CHECK (channel IN ('phone', 'email', 'web', 'onsite')),
    status VARCHAR(200) NOT NULL DEFAULT 'New' CHECK (status IN ('New', 'In Progress', 'Waiting', 'Resolved', 'Closed', 'Cancelled')),
    execution_mode VARCHAR(200) NOT NULL DEFAULT 'internal' CHECK (execution_mode IN ('internal', 'supplier', 'mixed')),
    outsourced_party_id INTEGER,
    coverage_id INTEGER,
    asset_ref VARCHAR(200),
    equipment_id INTEGER,
    source_case_id INTEGER,
    work_plan_id INTEGER,
    work_plan_line_id INTEGER,
    forecast_id INTEGER,
    released_at DATETIME,
    released_by INTEGER,
    technically_completed_at DATETIME,
    failure_required INTEGER NOT NULL DEFAULT 0,
    reopen_count INTEGER NOT NULL DEFAULT 0,
    cost_finalized_at DATETIME,
    finalized_by VARCHAR(60),
    teco_override_reason VARCHAR(200),
    failure_code VARCHAR(60),
    opened_at DATETIME,
    first_response_at DATETIME,
    resolved_at DATETIME,
    closed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    is_permit_required INTEGER NOT NULL DEFAULT 0,
    release_override_reason VARCHAR(200),
    budget_amount REAL,
    budget_currency VARCHAR(8),
    budget_override_task_id VARCHAR(64),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, work_order_no),
    FOREIGN KEY (document_type_id) REFERENCES type_definitions(id),
    FOREIGN KEY (schedule_id) REFERENCES sales_order_schedules(id),
    FOREIGN KEY (order_id) REFERENCES sales_orders(id),
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (coverage_id) REFERENCES sla_coverages(id),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id),
    FOREIGN KEY (source_case_id) REFERENCES cases(id),
    FOREIGN KEY (work_plan_id) REFERENCES work_plans(id),
    FOREIGN KEY (work_plan_line_id) REFERENCES work_plan_lines(id),
    FOREIGN KEY (forecast_id) REFERENCES work_plan_forecasts(id)
)

-- 工单组件: 生产工单投料明细（按 BOM 展开生成）
CREATE TABLE IF NOT EXISTS work_order_components (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    structure_id INTEGER,
    structure_line_id INTEGER,
    component_item_id INTEGER NOT NULL,
    line_no INTEGER,
    qty_per REAL,
    fixed_qty REAL,
    scrap_rate REAL,
    qty_required REAL,
    qty_issued REAL NOT NULL DEFAULT 0,
    qty_returned REAL NOT NULL DEFAULT 0,
    qty_issued_opening REAL NOT NULL DEFAULT 0,
    operation_seq INTEGER,
    qty_consumed REAL NOT NULL DEFAULT 0,
    deviation_reason VARCHAR(200),
    issue_unit_cost REAL,
    issue_cost_amount REAL NOT NULL DEFAULT 0,
    over_issue_task_id VARCHAR(64),
    optional_flag INTEGER NOT NULL DEFAULT 0,
    project_task_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id),
    FOREIGN KEY (component_item_id) REFERENCES items(id)
)

-- 工单成本: 只读：工单直接成本汇总（物料实际 + 外协实际 + 人工工时）
CREATE VIEW IF NOT EXISTS work_order_cost AS SELECT
  wo.id AS id,
  wo.id AS work_order_id,
  wo.work_order_no AS work_order_no,
  wo.order_type AS order_type,
  wo.status AS status,
  wo.equipment_id AS equipment_id,
  COALESCE(m.material_actual_amount, 0) AS material_actual_amount,
  COALESCE(t.labor_minutes, 0) AS labor_minutes,
  COALESCE(t.labor_cost_amount, 0) AS labor_actual_amount,
  COALESCE(o.outsourced_actual_amount, 0) AS outsourced_actual_amount,
  0 AS overhead_allocated,
  COALESCE(m.material_actual_amount, 0)
    + COALESCE(t.labor_cost_amount, 0)
    + COALESCE(o.outsourced_actual_amount, 0) AS total_actual_amount,
  CASE WHEN wo.cost_finalized_at IS NOT NULL THEN 'finalized' ELSE 'draft' END
    AS cost_status,
  COALESCE(wo.cost_finalized_at, datetime('now')) AS as_of,
  wo.cost_finalized_at AS cost_finalized_at,
  s.total_actual_amount AS finalized_total_amount,
  s.covered_actual_amount AS finalized_covered_amount,
  s.billable_actual_amount AS finalized_billable_amount,
  s.finalized_at AS finalized_at,
  s.id AS snapshot_id,
  wo.tenant_id AS tenant_id
FROM work_orders wo
LEFT JOIN (
    SELECT work_order_id,
           SUM(COALESCE(issue_cost_amount, 0)) AS material_actual_amount
    FROM work_order_components
    GROUP BY work_order_id
) m ON m.work_order_id = wo.id
LEFT JOIN (
    SELECT work_order_id,
           SUM(COALESCE(minutes, 0)) AS labor_minutes,
           SUM(COALESCE(cost_amount, 0)) AS labor_cost_amount
    FROM time_entries
    WHERE work_order_id IS NOT NULL
    GROUP BY work_order_id
) t ON t.work_order_id = wo.id
LEFT JOIN (
    SELECT wop.work_order_id AS work_order_id,
           SUM(COALESCE(vil.net_amount, 0)) AS outsourced_actual_amount
    FROM vendor_invoice_lines vil
    LEFT JOIN receipt_lines rl ON rl.id = vil.receipt_line_id
    JOIN purchase_order_lines pol
      ON pol.id = COALESCE(vil.order_line_id, rl.order_line_id)
    JOIN work_order_operations wop
      ON wop.id = pol.work_order_operation_id
    JOIN type_definitions td ON td.id = pol.line_type_id
    WHERE td.scope_bo = 'purchase_order'
      AND td.level = 'line'
      AND td.line_category = 'subcontract'
    GROUP BY wop.work_order_id
) o ON o.work_order_id = wo.id
LEFT JOIN work_order_cost_snapshot s
  ON s.id = (
      SELECT s2.id FROM work_order_cost_snapshot s2
      WHERE s2.work_order_id = wo.id
      ORDER BY s2.id DESC
      LIMIT 1
  )


-- 工单成本终算快照: 只读：工单终算时冻结的直接成本金额（物料 + 人工 + 外协 + 间接）
CREATE TABLE IF NOT EXISTS work_order_cost_snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    material_actual_amount REAL NOT NULL,
    labor_actual_amount REAL NOT NULL,
    outsourced_actual_amount REAL NOT NULL,
    overhead_actual_amount REAL NOT NULL,
    total_actual_amount REAL NOT NULL,
    coverage_id INTEGER,
    covered_labor_amount REAL DEFAULT 0,
    covered_parts_amount REAL DEFAULT 0,
    covered_actual_amount REAL DEFAULT 0,
    billable_actual_amount REAL DEFAULT 0,
    source_hash VARCHAR(200) NOT NULL,
    finalized_at DATETIME NOT NULL,
    finalized_by VARCHAR(200),
    tenant_id INTEGER,
    created_at DATETIME
)

-- 工单设备: 工单覆盖的设备清单（主设备唯一；工序默认继承主设备）
CREATE TABLE IF NOT EXISTS work_order_equipments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    equipment_id INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    sequence INTEGER NOT NULL DEFAULT 1,
    note VARCHAR(500),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id),
    FOREIGN KEY (equipment_id) REFERENCES equipment(id)
)

-- 作业步骤: 工单内部作业步骤（生产工序 / 上门服务步骤统一命名；多次上门 / 多道处置）
CREATE TABLE IF NOT EXISTS work_order_operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    resource_group_id INTEGER,
    operation_name VARCHAR(100) NOT NULL,
    setup_minutes REAL,
    run_minutes REAL,
    teardown_minutes INTEGER DEFAULT 0,
    count_point INTEGER NOT NULL DEFAULT 0,
    control_key VARCHAR(16),
    planned_duration_minutes INTEGER,
    qty_confirmed REAL NOT NULL DEFAULT 0,
    required_skill_id INTEGER,
    required_skill VARCHAR(100),
    work_definition_id INTEGER,
    work_definition_operation_id INTEGER,
    is_outside_processing INTEGER NOT NULL DEFAULT 0,
    planned_subcontractor_party_id INTEGER,
    qty_subcontracted REAL NOT NULL DEFAULT 0,
    qty_sent REAL NOT NULL DEFAULT 0,
    status VARCHAR(200) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'cancelled')),
    work_definition_revision INTEGER,
    min_queue_minutes REAL,
    max_queue_minutes REAL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id),
    FOREIGN KEY (resource_group_id) REFERENCES resource_groups(id),
    FOREIGN KEY (required_skill_id) REFERENCES skills(id),
    FOREIGN KEY (planned_subcontractor_party_id) REFERENCES parties(id)
)

-- 工作许可: 工单作业许可（类型取 PERMIT_TYPE 字典码值，有效期决定是否有效）
CREATE TABLE IF NOT EXISTS work_order_permits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_order_id INTEGER NOT NULL,
    permit_no VARCHAR(32) NOT NULL,
    permit_type VARCHAR(40) NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'requested', 'approved', 'issued', 'returned', 'closed', 'cancelled')),
    valid_from DATETIME,
    valid_to DATETIME,
    issued_by VARCHAR(60),
    issued_at DATETIME,
    returned_by VARCHAR(60),
    returned_at DATETIME,
    isolation_ref VARCHAR(100),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, permit_no),
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id)
)

-- 作业计划: 作业计划头——维修/点检/检测/质检/盘点/校准的通用排程壳
CREATE TABLE IF NOT EXISTS work_plans (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_no VARCHAR(32) NOT NULL,
    name VARCHAR(200) NOT NULL,
    plan_type VARCHAR(200) NOT NULL CHECK (plan_type IN ('MAINTENANCE', 'INSPECTION', 'CONDITION_MONITORING', 'QUALITY', 'STOCKTAKE', 'CALIBRATION', 'OTHER')),
    org_id INTEGER NOT NULL,
    owner_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE', 'INACTIVE')),
    start_date DATETIME NOT NULL,
    end_date DATETIME,
    calendar_id INTEGER,
    schedule_type VARCHAR(12) NOT NULL DEFAULT 'CALENDAR' CHECK (schedule_type IN ('CALENDAR', 'METER', 'MIXED', 'EVENT')),
    lead_time_days INTEGER NOT NULL DEFAULT 0,
    call_horizon_pct INTEGER NOT NULL DEFAULT 100,
    horizon_days INTEGER NOT NULL DEFAULT 30,
    catch_up_policy VARCHAR(12) NOT NULL DEFAULT 'SKIP' CHECK (catch_up_policy IN ('SKIP', 'ONCE', 'ACCUMULATE')),
    auto_release INTEGER NOT NULL DEFAULT 1,
    program_id INTEGER,
    revision INTEGER NOT NULL DEFAULT 1,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, plan_no)
)

-- 到期预测: 作业计划行到期预测（计划转工单的幂等入口）
CREATE TABLE IF NOT EXISTS work_plan_forecasts (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    work_plan_line_id INTEGER NOT NULL,
    due_at DATETIME NOT NULL,
    due_reading REAL,
    forecast_type VARCHAR(16) NOT NULL CHECK (forecast_type IN ('CALENDAR', 'METER', 'SEASON', 'MANUAL')),
    status VARCHAR(16) NOT NULL DEFAULT 'PLANNED' CHECK (status IN ('PLANNED', 'CONVERTED', 'SKIPPED', 'CANCELLED')),
    work_order_id INTEGER,
    generated_at DATETIME NOT NULL,
    window_start DATETIME,
    window_end DATETIME,
    is_extended INTEGER NOT NULL DEFAULT 0,
    extended_due_at DATETIME,
    note VARCHAR(500),
    org_id INTEGER NOT NULL,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, work_order_id),
    FOREIGN KEY (work_plan_line_id) REFERENCES work_plan_lines(id),
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id),
    FOREIGN KEY (org_id) REFERENCES orgs(id)
)

-- 作业计划行: 作业计划行——作业内容与周期/计量器调度参数
CREATE TABLE IF NOT EXISTS work_plan_lines (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    content_type VARCHAR(20) NOT NULL DEFAULT 'WORK_DEFINITION' CHECK (content_type IN ('WORK_DEFINITION', 'INSPECTION_PLAN', 'MANUAL')),
    work_definition_id INTEGER,
    inspection_plan_id INTEGER,
    description VARCHAR(500),
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    pm_type VARCHAR(10) NOT NULL DEFAULT 'FIXED' CHECK (pm_type IN ('FIXED', 'FLOATING')),
    cycle_type VARCHAR(12) NOT NULL DEFAULT 'CALENDAR' CHECK (cycle_type IN ('CALENDAR', 'METER', 'MIXED')),
    interval_days INTEGER,
    interval_reading REAL,
    meter_point_id INTEGER,
    start_date DATETIME,
    lead_time_days INTEGER NOT NULL DEFAULT 0,
    season_start VARCHAR(5),
    season_end VARCHAR(5),
    extend_days INTEGER NOT NULL DEFAULT 0,
    bypass_until DATETIME,
    last_done_at DATETIME,
    last_done_reading REAL,
    parent_line_id INTEGER,
    sequence_no INTEGER NOT NULL DEFAULT 1,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 作业计划覆盖对象: 作业计划的覆盖对象（设备/位置/物料/供应商等多态）
CREATE TABLE IF NOT EXISTS work_plan_targets (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    target_type VARCHAR(20) NOT NULL CHECK (target_type IN ('EQUIPMENT', 'LOCATION', 'ITEM', 'ITEM_CATEGORY', 'SUPPLIER', 'ORG', 'OTHER')),
    target_id INTEGER NOT NULL,
    include_children INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)

-- 产品线: 产品线是业务系统的顶层分类，代表一个独立的产品或产品系列，非可售物品，物品见 item。一个产品线可以包含多个版本。
CREATE TABLE IF NOT EXISTS products (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(200) NOT NULL,
    code VARCHAR(200) NOT NULL,
    description TEXT,
    visibility VARCHAR(200) NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'public')),
    owner_id INTEGER,
    is_active INTEGER DEFAULT 1 CHECK (is_active IN ('1', '0')),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)

-- 产品版本: 产品版本是产品线的软件版本，如 v1.0、2024-Q4 等。每个版本包含独立的领域模型数据。
CREATE TABLE IF NOT EXISTS versions (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    visibility VARCHAR(200) DEFAULT 'draft',
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    is_current INTEGER DEFAULT 0 CHECK (is_current IN ('1', '0')),
    owner_id INTEGER
)

-- 领域: 领域是业务领域的顶层分类，代表一个业务领域。领域下包含多个子领域。
CREATE TABLE IF NOT EXISTS domains (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT
)

-- 子领域: 子领域是从属于领域的二级业务分类。
CREATE TABLE IF NOT EXISTS sub_domains (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    domain_id INTEGER,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    created_at DATETIME
)

-- 服务模块: 服务模块是从属于子领域的三级业务分类。
CREATE TABLE IF NOT EXISTS service_modules (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    domain_id INTEGER,
    sub_domain_id INTEGER NOT NULL,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT
)

-- 业务对象: 业务对象是领域模型的核心实体，代表业务领域中的重要的事物或概念。业务对象之间可以有各种关系。
CREATE TABLE IF NOT EXISTS business_objects (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    domain_id INTEGER,
    sub_domain_id INTEGER,
    service_module_id INTEGER,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT
)

-- 业务关系: 业务关系描述业务对象之间的关联关系，如依赖、调用、数据流转等。
CREATE TABLE IF NOT EXISTS relationships (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL,
    source_domain_id INTEGER,
    source_sub_domain_id INTEGER,
    source_service_module_id INTEGER,
    target_domain_id INTEGER,
    target_sub_domain_id INTEGER,
    target_service_module_id INTEGER,
    source_bo_id INTEGER NOT NULL,
    target_bo_id INTEGER NOT NULL,
    source_code VARCHAR(200),
    target_code VARCHAR(200),
    code VARCHAR(200),
    relation_code VARCHAR(200) DEFAULT '',
    relation_type VARCHAR(200),
    relation_direction VARCHAR(200),
    relation_desc TEXT,
    FOREIGN KEY (source_bo_id) REFERENCES business_objects(id),
    FOREIGN KEY (target_bo_id) REFERENCES business_objects(id)
)

-- Indexes for 应计规则
CREATE INDEX IF NOT EXISTS idx_absence_accrual_rules_org_id ON absence_accrual_rules(org_id)
CREATE INDEX IF NOT EXISTS idx_absence_accrual_rules_frequency ON absence_accrual_rules(frequency)
CREATE INDEX IF NOT EXISTS idx_absence_accrual_rules_basis ON absence_accrual_rules(basis)
CREATE INDEX IF NOT EXISTS idx_absence_accrual_rules_name ON absence_accrual_rules(name)
CREATE INDEX IF NOT EXISTS idx_absence_accrual_rules_tenant ON absence_accrual_rules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_accrual_rules_uid ON absence_accrual_rules(uid)

-- Indexes for 请假证明
CREATE INDEX IF NOT EXISTS idx_absence_certifications_org_id ON absence_certifications(org_id)
CREATE INDEX IF NOT EXISTS idx_absence_certifications_request ON absence_certifications(request_id)
CREATE INDEX IF NOT EXISTS idx_absence_certifications_status ON absence_certifications(status)
CREATE INDEX IF NOT EXISTS idx_absence_certifications_due_date ON absence_certifications(due_date)
CREATE INDEX IF NOT EXISTS idx_absence_certifications_tenant ON absence_certifications(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_certifications_uid ON absence_certifications(uid)

-- Indexes for 假期资格条件
CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_eligibility_profiles_code ON absence_eligibility_profiles(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_absence_eligibility_profiles_status ON absence_eligibility_profiles(status)
CREATE INDEX IF NOT EXISTS idx_absence_eligibility_profiles_name ON absence_eligibility_profiles(name)
CREATE INDEX IF NOT EXISTS idx_absence_eligibility_profiles_tenant ON absence_eligibility_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_eligibility_profiles_uid ON absence_eligibility_profiles(uid)

-- Indexes for 假期台账
CREATE INDEX IF NOT EXISTS idx_absence_ledgers_employee_id ON absence_ledgers(employee_id)
CREATE INDEX IF NOT EXISTS idx_absence_ledgers_org_id ON absence_ledgers(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_ledgers_source_event ON absence_ledgers(tenant_id, source_type, source_id, event_type, employee_id, plan_id, effective_date, batch_id)
CREATE INDEX IF NOT EXISTS idx_absence_ledgers_batch ON absence_ledgers(batch_id)
CREATE INDEX IF NOT EXISTS idx_absence_ledgers_employee_plan ON absence_ledgers(employee_id, plan_id, effective_date)
CREATE INDEX IF NOT EXISTS idx_absence_ledgers_effective_date ON absence_ledgers(effective_date)
CREATE INDEX IF NOT EXISTS idx_absence_ledgers_tenant ON absence_ledgers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_ledgers_uid ON absence_ledgers(uid)

-- Indexes for 假期计划
CREATE INDEX IF NOT EXISTS idx_absence_plans_org_id ON absence_plans(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_plans_code ON absence_plans(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_absence_plans_type ON absence_plans(absence_type_id)
CREATE INDEX IF NOT EXISTS idx_absence_plans_eligibility_profile ON absence_plans(eligibility_profile_id)
CREATE INDEX IF NOT EXISTS idx_absence_plans_name ON absence_plans(name)
CREATE INDEX IF NOT EXISTS idx_absence_plans_tenant ON absence_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_plans_uid ON absence_plans(uid)

-- Indexes for 请假原因
CREATE INDEX IF NOT EXISTS idx_absence_reasons_absence_type_id ON absence_reasons(absence_type_id)
CREATE INDEX IF NOT EXISTS idx_absence_reasons_org_id ON absence_reasons(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_reasons_code ON absence_reasons(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_absence_reasons_type ON absence_reasons(absence_type_id, sort_order)
CREATE INDEX IF NOT EXISTS idx_absence_reasons_name ON absence_reasons(name)
CREATE INDEX IF NOT EXISTS idx_absence_reasons_tenant ON absence_reasons(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_reasons_uid ON absence_reasons(uid)

-- Indexes for 请假申请
CREATE INDEX IF NOT EXISTS idx_absence_requests_absence_type_id ON absence_requests(absence_type_id)
CREATE INDEX IF NOT EXISTS idx_absence_requests_org_id ON absence_requests(org_id)
CREATE INDEX IF NOT EXISTS idx_absence_requests_employee ON absence_requests(employee_id)
CREATE INDEX IF NOT EXISTS idx_absence_requests_status ON absence_requests(status)
CREATE INDEX IF NOT EXISTS idx_absence_requests_start_at ON absence_requests(start_at)
CREATE INDEX IF NOT EXISTS idx_absence_requests_reason ON absence_requests(reason_id)
CREATE INDEX IF NOT EXISTS idx_absence_requests_tenant ON absence_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_requests_uid ON absence_requests(uid)

-- Indexes for 请假按日明细
CREATE INDEX IF NOT EXISTS idx_absence_request_days_org_id ON absence_request_days(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_request_days_request_date ON absence_request_days(tenant_id, request_id, work_date)
CREATE INDEX IF NOT EXISTS idx_absence_request_days_work_date ON absence_request_days(work_date)
CREATE INDEX IF NOT EXISTS idx_absence_request_days_schedule ON absence_request_days(schedule_id)
CREATE INDEX IF NOT EXISTS idx_absence_request_days_tenant ON absence_request_days(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_request_days_uid ON absence_request_days(uid)

-- Indexes for 假期类型
CREATE INDEX IF NOT EXISTS idx_absence_types_org_id ON absence_types(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_absence_types_code ON absence_types(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_absence_types_status ON absence_types(status)
CREATE INDEX IF NOT EXISTS idx_absence_types_name ON absence_types(name)
CREATE INDEX IF NOT EXISTS idx_absence_types_tenant ON absence_types(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_absence_types_uid ON absence_types(uid)

-- Indexes for 活动
CREATE INDEX IF NOT EXISTS idx_activities_contact_id ON activities(contact_id)
CREATE INDEX IF NOT EXISTS idx_activities_case_id ON activities(case_id)
CREATE INDEX IF NOT EXISTS idx_activities_org_id ON activities(org_id)
CREATE INDEX IF NOT EXISTS idx_activities_activity_no ON activities(activity_no)
CREATE INDEX IF NOT EXISTS idx_activities_tenant ON activities(tenant_id)

-- Indexes for 地址
CREATE UNIQUE INDEX IF NOT EXISTS idx_address_code ON addresses(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_address_postal_code ON addresses(postal_code)
CREATE INDEX IF NOT EXISTS idx_address_status ON addresses(status)
CREATE INDEX IF NOT EXISTS idx_addresses_formatted_address ON addresses(formatted_address)
CREATE INDEX IF NOT EXISTS idx_addresses_tenant ON addresses(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_addresses_uid ON addresses(uid)

-- Indexes for 追溯调整
CREATE INDEX IF NOT EXISTS idx_adjustment_original_result ON adjustments(original_result_id)
CREATE INDEX IF NOT EXISTS idx_adjustment_type ON adjustments(adjustment_type)
CREATE INDEX IF NOT EXISTS idx_adjustments_created_at ON adjustments(created_at)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_adjustments_original_result_id_adjustment_type ON adjustments(tenant_id, original_result_id, adjustment_type)
CREATE INDEX IF NOT EXISTS idx_adjustments_tenant ON adjustments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_adjustments_uid ON adjustments(uid)

-- Indexes for 告警事件
CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_events_key ON alert_events(tenant_id, alert_key)
CREATE INDEX IF NOT EXISTS idx_alert_events_type_status ON alert_events(alert_type, status)
CREATE INDEX IF NOT EXISTS idx_alert_events_biz ON alert_events(biz_type, biz_id)
CREATE INDEX IF NOT EXISTS idx_alert_events_severity ON alert_events(severity, status)
CREATE INDEX IF NOT EXISTS idx_alert_events_tenant ON alert_events(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_alert_events_uid ON alert_events(uid)

-- Indexes for 告警类型配置
CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_type_profiles_type ON alert_type_profiles(tenant_id, alert_type)
CREATE INDEX IF NOT EXISTS idx_alert_type_profiles_severity ON alert_type_profiles(severity, is_enabled)
CREATE INDEX IF NOT EXISTS idx_alert_type_profiles_tenant ON alert_type_profiles(tenant_id)

-- Indexes for 分摊结果
CREATE UNIQUE INDEX IF NOT EXISTS idx_allocation_result_code ON allocation_results(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_allocation_result_host ON allocation_results(document_type, document_id)
CREATE INDEX IF NOT EXISTS idx_allocation_result_parent ON allocation_results(parent_id)
CREATE INDEX IF NOT EXISTS idx_allocation_result_rule ON allocation_results(allocation_rule_id)
CREATE INDEX IF NOT EXISTS idx_allocation_results_created_at ON allocation_results(created_at)
CREATE INDEX IF NOT EXISTS idx_allocation_results_tenant ON allocation_results(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_allocation_results_uid ON allocation_results(uid)

-- Indexes for 分摊规则
CREATE UNIQUE INDEX IF NOT EXISTS idx_allocation_rule_code ON allocation_rules(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_allocation_rules_name ON allocation_rules(name)
CREATE INDEX IF NOT EXISTS idx_allocation_rules_tenant ON allocation_rules(tenant_id)

-- Indexes for 备注信息
CREATE INDEX IF NOT EXISTS idx_annotations_target_type ON annotations(target_type)
CREATE INDEX IF NOT EXISTS idx_annotations_tenant ON annotations(tenant_id)

-- Indexes for 设备财务关联
CREATE INDEX IF NOT EXISTS idx_asset_financial_links_equipment_id ON asset_financial_links(equipment_id)
CREATE INDEX IF NOT EXISTS idx_asset_financial_links_org_id ON asset_financial_links(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_afl ON asset_financial_links(tenant_id, equipment_id, external_system, external_asset_id, valid_from)
CREATE INDEX IF NOT EXISTS ix_afl_external ON asset_financial_links(external_system, external_asset_id)
CREATE INDEX IF NOT EXISTS idx_asset_financial_links_tenant ON asset_financial_links(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_asset_financial_links_uid ON asset_financial_links(uid)

-- Indexes for 资产作业任务
CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_tasks_task ON asset_tasks(tenant_id, task_id)
CREATE INDEX IF NOT EXISTS idx_asset_tasks_equipment ON asset_tasks(equipment_id)
CREATE INDEX IF NOT EXISTS idx_asset_tasks_to_location ON asset_tasks(to_location_id)
CREATE INDEX IF NOT EXISTS idx_asset_tasks_tenant ON asset_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_asset_tasks_uid ON asset_tasks(uid)

-- Indexes for 任职
CREATE INDEX IF NOT EXISTS idx_assignment_employment_id ON assignment(employment_id)
CREATE INDEX IF NOT EXISTS idx_assignment_org_unit_id ON assignment(org_unit_id)
CREATE INDEX IF NOT EXISTS idx_assignment_location_id ON assignment(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_assignment_employment_start ON assignment(tenant_id, employment_id, effective_start_date)
CREATE INDEX IF NOT EXISTS idx_assignment_position ON assignment(position_id)
CREATE INDEX IF NOT EXISTS idx_assignment_org_status ON assignment(org_unit_id, status)
CREATE INDEX IF NOT EXISTS idx_assignment_employment_status ON assignment(employment_id, status)
CREATE INDEX IF NOT EXISTS idx_assignment_tenant ON assignment(tenant_id)

-- Indexes for 派工队列
CREATE UNIQUE INDEX IF NOT EXISTS uidx_assignment_group_code ON assignment_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_assignment_group_provider ON assignment_groups(provider_org_id)
CREATE INDEX IF NOT EXISTS idx_assignment_groups_name ON assignment_groups(name)
CREATE INDEX IF NOT EXISTS idx_assignment_groups_tenant ON assignment_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_assignment_groups_uid ON assignment_groups(uid)

-- Indexes for 派遣包
CREATE UNIQUE INDEX IF NOT EXISTS uq_assignment_package ON assignment_packages(tenant_id, global_assignment_id, component_code, effective_start)
CREATE INDEX IF NOT EXISTS idx_assignment_package_assignment ON assignment_packages(global_assignment_id)
CREATE INDEX IF NOT EXISTS idx_assignment_packages_tenant ON assignment_packages(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_assignment_packages_uid ON assignment_packages(uid)

-- Indexes for 任职临时授权
CREATE INDEX IF NOT EXISTS idx_assignment_permission_grant_assignment_set ON assignment_permission_grant(assignment_id, permission_set_id)
CREATE INDEX IF NOT EXISTS idx_assignment_permission_grant_expires_at ON assignment_permission_grant(expires_at)
CREATE INDEX IF NOT EXISTS idx_assignment_permission_grant_tenant ON assignment_permission_grant(tenant_id)

-- Indexes for 附件
CREATE INDEX IF NOT EXISTS idx_attachments_tenant ON attachments(tenant_id)

-- Indexes for 附件抽取记录
CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_dedup ON attachment_extractions(tenant_id, attachment_sha256, doc_type, engine, engine_version) WHERE status IN ('queued','running','succeeded')
CREATE INDEX IF NOT EXISTS ix_extraction_attachment ON attachment_extractions(attachment_id, created_at)
CREATE INDEX IF NOT EXISTS ix_extraction_queue ON attachment_extractions(status, created_at)
CREATE INDEX IF NOT EXISTS ix_extraction_identity ON attachment_extractions(invoice_identity)
CREATE INDEX IF NOT EXISTS ix_extraction_disposition ON attachment_extractions(disposition, created_at)
CREATE INDEX IF NOT EXISTS idx_attachment_extractions_tenant ON attachment_extractions(tenant_id)

-- Indexes for 附件抽取字段
CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_field ON attachment_extraction_fields(tenant_id, extraction_id, field_key, line_no)
CREATE INDEX IF NOT EXISTS ix_extraction_field_key ON attachment_extraction_fields(field_key)
CREATE INDEX IF NOT EXISTS idx_attachment_extraction_fields_tenant ON attachment_extraction_fields(tenant_id)

-- Indexes for 附件关联
CREATE INDEX IF NOT EXISTS idx_attachment_links_target_type ON attachment_links(target_type)
CREATE INDEX IF NOT EXISTS idx_attachment_links_target_id ON attachment_links(target_id)
CREATE INDEX IF NOT EXISTS idx_attachment_links_tenant ON attachment_links(tenant_id)

-- Indexes for 日考勤结果
CREATE INDEX IF NOT EXISTS idx_attendance_daily_results_employee_id ON attendance_daily_results(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_daily_results_org_id ON attendance_daily_results(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_daily_result_employee_date ON attendance_daily_results(tenant_id, employee_id, work_date)
CREATE INDEX IF NOT EXISTS idx_attendance_daily_result_work_date ON attendance_daily_results(work_date, group_id)
CREATE INDEX IF NOT EXISTS idx_attendance_daily_result_status ON attendance_daily_results(result_status)
CREATE INDEX IF NOT EXISTS idx_attendance_daily_results_tenant ON attendance_daily_results(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_daily_results_uid ON attendance_daily_results(uid)

-- Indexes for 考勤异常申诉
CREATE INDEX IF NOT EXISTS idx_attendance_exception_appeals_org_id ON attendance_exception_appeals(org_id)
CREATE INDEX IF NOT EXISTS idx_attendance_exception_appeals_employee ON attendance_exception_appeals(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_exception_appeals_status ON attendance_exception_appeals(status)
CREATE INDEX IF NOT EXISTS idx_attendance_exception_appeals_work_date ON attendance_exception_appeals(work_date)
CREATE INDEX IF NOT EXISTS idx_attendance_exception_appeals_tenant ON attendance_exception_appeals(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_exception_appeals_uid ON attendance_exception_appeals(uid)

-- Indexes for 考勤组
CREATE INDEX IF NOT EXISTS idx_attendance_groups_calendar_id ON attendance_groups(calendar_id)
CREATE INDEX IF NOT EXISTS idx_attendance_groups_org_id ON attendance_groups(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_group_code ON attendance_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_attendance_group_type ON attendance_groups(group_type)
CREATE INDEX IF NOT EXISTS idx_attendance_group_status ON attendance_groups(status)
CREATE INDEX IF NOT EXISTS idx_attendance_groups_name ON attendance_groups(name)
CREATE INDEX IF NOT EXISTS idx_attendance_groups_tenant ON attendance_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_groups_uid ON attendance_groups(uid)

-- Indexes for 考勤组成员
CREATE INDEX IF NOT EXISTS idx_attendance_group_members_org_id ON attendance_group_members(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_group_member_scope ON attendance_group_members(tenant_id, group_id, scope_type, scope_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_attendance_group_member_employee ON attendance_group_members(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_group_member_effective_from ON attendance_group_members(effective_from)
CREATE INDEX IF NOT EXISTS idx_attendance_group_members_tenant ON attendance_group_members(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_group_members_uid ON attendance_group_members(uid)

-- Indexes for 补签申请
CREATE INDEX IF NOT EXISTS idx_attendance_makeup_requests_org_id ON attendance_makeup_requests(org_id)
CREATE INDEX IF NOT EXISTS idx_attendance_makeup_requests_employee ON attendance_makeup_requests(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_makeup_requests_status ON attendance_makeup_requests(status)
CREATE INDEX IF NOT EXISTS idx_attendance_makeup_requests_work_date ON attendance_makeup_requests(work_date)
CREATE INDEX IF NOT EXISTS idx_attendance_makeup_requests_tenant ON attendance_makeup_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_makeup_requests_uid ON attendance_makeup_requests(uid)

-- Indexes for 薪资输入批次
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_inputs_org_id ON attendance_payroll_inputs(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_payroll_input_version ON attendance_payroll_inputs(tenant_id, period_start, period_end, group_id, version)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_status ON attendance_payroll_inputs(status)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_period ON attendance_payroll_inputs(period_start)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_inputs_tenant ON attendance_payroll_inputs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_payroll_inputs_uid ON attendance_payroll_inputs(uid)

-- Indexes for 薪资输入明细
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_lines_employee_id ON attendance_payroll_input_lines(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_lines_org_id ON attendance_payroll_input_lines(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_payroll_input_line_item ON attendance_payroll_input_lines(tenant_id, batch_id, employee_id, item_code)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_line_employee ON attendance_payroll_input_lines(batch_id, employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_line_item ON attendance_payroll_input_lines(item_code)
CREATE INDEX IF NOT EXISTS idx_attendance_payroll_input_lines_tenant ON attendance_payroll_input_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_payroll_input_lines_uid ON attendance_payroll_input_lines(uid)

-- Indexes for 考勤周期汇总
CREATE INDEX IF NOT EXISTS idx_attendance_period_summaries_employee_id ON attendance_period_summaries(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_period_summaries_org_id ON attendance_period_summaries(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_period_summary_period ON attendance_period_summaries(tenant_id, employee_id, period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_attendance_period_summary_period ON attendance_period_summaries(period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_attendance_period_summary_status ON attendance_period_summaries(status)
CREATE INDEX IF NOT EXISTS idx_attendance_period_summaries_tenant ON attendance_period_summaries(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_period_summaries_uid ON attendance_period_summaries(uid)

-- Indexes for 打卡记录
CREATE INDEX IF NOT EXISTS idx_attendance_punch_records_employee_id ON attendance_punch_records(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_records_org_id ON attendance_punch_records(org_id)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_record_employee_time ON attendance_punch_records(employee_id, punch_time)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_punch_record_source_external ON attendance_punch_records(tenant_id, source, external_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_punch_record_client_uuid ON attendance_punch_records(tenant_id, client_uuid)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_punch_record_origin ON attendance_punch_records(tenant_id, origin_type, origin_id)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_record_punch_time ON attendance_punch_records(punch_time)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_records_tenant ON attendance_punch_records(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_punch_records_uid ON attendance_punch_records(uid)

-- Indexes for 打卡规则
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_punch_rule_code ON attendance_punch_rules(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_rule_org ON attendance_punch_rules(org_id)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_rule_status ON attendance_punch_rules(status)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_rules_name ON attendance_punch_rules(name)
CREATE INDEX IF NOT EXISTS idx_attendance_punch_rules_tenant ON attendance_punch_rules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_punch_rules_uid ON attendance_punch_rules(uid)

-- Indexes for 日排班
CREATE INDEX IF NOT EXISTS idx_attendance_schedules_shift_id ON attendance_schedules(shift_id)
CREATE INDEX IF NOT EXISTS idx_attendance_schedules_org_id ON attendance_schedules(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_schedule_employee_date_seq ON attendance_schedules(tenant_id, employee_id, work_date, seq)
CREATE INDEX IF NOT EXISTS idx_attendance_schedule_date_group ON attendance_schedules(work_date, group_id)
CREATE INDEX IF NOT EXISTS idx_attendance_schedule_employee ON attendance_schedules(employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_schedules_tenant ON attendance_schedules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_schedules_uid ON attendance_schedules(uid)

-- Indexes for 轮班模式
CREATE INDEX IF NOT EXISTS idx_attendance_shift_patterns_org_id ON attendance_shift_patterns(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_shift_pattern_group_code ON attendance_shift_patterns(tenant_id, group_id, code)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_pattern_group ON attendance_shift_patterns(group_id)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_pattern_status ON attendance_shift_patterns(status)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_patterns_name ON attendance_shift_patterns(name)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_attendance_shift_patterns_anchor_date ON attendance_shift_patterns(tenant_id, anchor_date)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_patterns_tenant ON attendance_shift_patterns(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_shift_patterns_uid ON attendance_shift_patterns(uid)

-- Indexes for 换班申请
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_shift_id ON attendance_shift_swaps(shift_id)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_org_id ON attendance_shift_swaps(org_id)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_requester ON attendance_shift_swaps(requester_employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_target ON attendance_shift_swaps(target_employee_id)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_source_schedule ON attendance_shift_swaps(source_schedule_id)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_status ON attendance_shift_swaps(status)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_work_date ON attendance_shift_swaps(work_date)
CREATE INDEX IF NOT EXISTS idx_attendance_shift_swaps_tenant ON attendance_shift_swaps(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_shift_swaps_uid ON attendance_shift_swaps(uid)

-- Indexes for 工时制度
CREATE INDEX IF NOT EXISTS idx_attendance_work_time_systems_org_id ON attendance_work_time_systems(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_attendance_work_time_system_code ON attendance_work_time_systems(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_attendance_work_time_system_type ON attendance_work_time_systems(system_type)
CREATE INDEX IF NOT EXISTS idx_attendance_work_time_systems_name ON attendance_work_time_systems(name)
CREATE INDEX IF NOT EXISTS idx_attendance_work_time_systems_tenant ON attendance_work_time_systems(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_attendance_work_time_systems_uid ON attendance_work_time_systems(uid)

-- Indexes for 属性定义
CREATE UNIQUE INDEX IF NOT EXISTS idx_attribute_definition_tenant_code ON attribute_definitions(tenant_id, code, origin, source_package_code)
CREATE INDEX IF NOT EXISTS idx_attribute_definition_tenant_status ON attribute_definitions(tenant_id, status)
CREATE INDEX IF NOT EXISTS idx_attribute_definitions_name ON attribute_definitions(name)

-- Indexes for 属性适用范围
CREATE UNIQUE INDEX IF NOT EXISTS idx_attribute_scope_tenant_attr_scope ON attribute_scopes(tenant_id, attribute_id, scope_type, scope_ref, origin, source_package_code)
CREATE INDEX IF NOT EXISTS idx_attribute_scope_lookup ON attribute_scopes(tenant_id, scope_type, scope_ref)

-- Indexes for 审计日志
CREATE INDEX IF NOT EXISTS idx_audit_category ON audit_logs(log_category)
CREATE INDEX IF NOT EXISTS idx_audit_category_action_time ON audit_logs(log_category, action, created_at)
CREATE INDEX IF NOT EXISTS idx_audit_level ON audit_logs(log_level)
CREATE INDEX IF NOT EXISTS idx_audit_object ON audit_logs(object_type, object_id)
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(user_id)
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_logs(created_at)
CREATE INDEX IF NOT EXISTS idx_audit_trace ON audit_logs(trace_id)
CREATE INDEX IF NOT EXISTS idx_audit_txn ON audit_logs(transaction_id)
CREATE INDEX IF NOT EXISTS idx_audit_change_set ON audit_logs(change_set_id)
CREATE INDEX IF NOT EXISTS idx_audit_status ON audit_logs(status)
CREATE INDEX IF NOT EXISTS idx_audit_tool_call ON audit_logs(tool_call_id)
CREATE INDEX IF NOT EXISTS idx_audit_parent ON audit_logs(parent_object_type, parent_object_id)
CREATE INDEX IF NOT EXISTS idx_audit_logs_tenant ON audit_logs(tenant_id)

-- Indexes for 自动化任务
CREATE INDEX IF NOT EXISTS idx_automation_tasks_equipment_id ON automation_tasks(equipment_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_automation_task_no ON automation_tasks(tenant_id, task_no)
CREATE UNIQUE INDEX IF NOT EXISTS uk_automation_task_external ON automation_tasks(tenant_id, external_system, external_ref)
CREATE INDEX IF NOT EXISTS ix_automation_task_status_created ON automation_tasks(status, created_at)
CREATE INDEX IF NOT EXISTS ix_automation_task_equipment_status ON automation_tasks(equipment_id, status)
CREATE INDEX IF NOT EXISTS ix_automation_task_source_ref ON automation_tasks(source_ref)
CREATE INDEX IF NOT EXISTS idx_automation_tasks_tenant ON automation_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_automation_tasks_uid ON automation_tasks(uid)

-- Indexes for 背景调查
CREATE UNIQUE INDEX IF NOT EXISTS uk_background_check_holder_code_requested ON background_checks(tenant_id, holder_party_id, compliance_code, requested_at)
CREATE INDEX IF NOT EXISTS idx_background_check_holder_code_status ON background_checks(holder_party_id, compliance_code, status)
CREATE INDEX IF NOT EXISTS idx_background_check_status_valid ON background_checks(status, valid_until)
CREATE INDEX IF NOT EXISTS idx_background_checks_tenant ON background_checks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_background_checks_uid ON background_checks(uid)

-- Indexes for 批次
CREATE UNIQUE INDEX IF NOT EXISTS uq_batch_item_org_no ON batches(tenant_id, item_id, org_id, batch_no)
CREATE INDEX IF NOT EXISTS idx_batch_item ON batches(item_id)
CREATE INDEX IF NOT EXISTS idx_batch_org ON batches(org_id)
CREATE INDEX IF NOT EXISTS idx_batch_status ON batches(status)
CREATE INDEX IF NOT EXISTS idx_batch_quality_status ON batches(quality_status)
CREATE INDEX IF NOT EXISTS idx_batch_parent ON batches(parent_batch_id)
CREATE INDEX IF NOT EXISTS idx_batch_produced_at ON batches(produced_at)
CREATE INDEX IF NOT EXISTS idx_batches_grade ON batches(item_id, grade_code)
CREATE INDEX IF NOT EXISTS idx_batches_tenant ON batches(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_batches_uid ON batches(uid)

-- Indexes for 批次特性值
CREATE INDEX IF NOT EXISTS idx_batch_attribute_values_batch_id ON batch_attribute_values(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_batch_attr_value ON batch_attribute_values(tenant_id, batch_id, attribute_id, seq)
CREATE INDEX IF NOT EXISTS idx_batch_attr_value_attr ON batch_attribute_values(attribute_id)
CREATE INDEX IF NOT EXISTS idx_batch_attr_value_batch ON batch_attribute_values(tenant_id, batch_id)

-- Indexes for 批次选择策略
CREATE UNIQUE INDEX IF NOT EXISTS uq_batch_selection_policy_code ON batch_selection_policies(tenant_id, code)
CREATE UNIQUE INDEX IF NOT EXISTS uq_batch_selection_policy_scope_priority ON batch_selection_policies(tenant_id, scope_type, scope_ref, priority) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_batch_selection_policy_scope ON batch_selection_policies(scope_type, scope_ref)
CREATE INDEX IF NOT EXISTS idx_batch_selection_policies_name ON batch_selection_policies(name)
CREATE INDEX IF NOT EXISTS idx_batch_selection_policies_tenant ON batch_selection_policies(tenant_id)

-- Indexes for 福利缴费
CREATE INDEX IF NOT EXISTS idx_benefit_contributions_currency_id ON benefit_contributions(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_contribution_enrollment_period ON benefit_contributions(tenant_id, enrollment_id, payroll_period_id)
CREATE INDEX IF NOT EXISTS idx_benefit_contribution_period ON benefit_contributions(payroll_period_id)
CREATE INDEX IF NOT EXISTS idx_benefit_contributions_tenant ON benefit_contributions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_contributions_uid ON benefit_contributions(uid)

-- Indexes for 福利保额规则
CREATE INDEX IF NOT EXISTS idx_benefit_coverage_rule_plan ON benefit_coverage_rules(plan_id, option_id)
CREATE INDEX IF NOT EXISTS idx_benefit_coverage_rules_effective_from ON benefit_coverage_rules(effective_from)
CREATE INDEX IF NOT EXISTS idx_benefit_coverage_rules_tenant ON benefit_coverage_rules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_coverage_rules_uid ON benefit_coverage_rules(uid)

-- Indexes for 福利资格条件行
CREATE INDEX IF NOT EXISTS idx_benefit_criterion_profile ON benefit_eligibility_criteria(profile_id, sort_order)
CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_criteria_tenant ON benefit_eligibility_criteria(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_eligibility_criteria_uid ON benefit_eligibility_criteria(uid)

-- Indexes for 福利资格档案
CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_benefit_group_id ON benefit_eligibility_profiles(benefit_group_id)
CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_benefit_plan_id ON benefit_eligibility_profiles(benefit_plan_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_eligibility_profile_code ON benefit_eligibility_profiles(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profile_status ON benefit_eligibility_profiles(status)
CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_name ON benefit_eligibility_profiles(name)
CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_tenant ON benefit_eligibility_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_eligibility_profiles_uid ON benefit_eligibility_profiles(uid)

-- Indexes for 参保记录
CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_employee_id ON benefit_enrollments(employee_id)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_employment_id ON benefit_enrollments(employment_id)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_benefit_group_id ON benefit_enrollments(benefit_group_id)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_currency_id ON benefit_enrollments(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_version ON benefit_enrollments(tenant_id, employee_id, plan_id, option_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_employee ON benefit_enrollments(employee_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_status ON benefit_enrollments(status)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_tenant ON benefit_enrollments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollments_uid ON benefit_enrollments(uid)

-- Indexes for 参保家属
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependents_dependent_id ON benefit_enrollment_dependents(dependent_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_dependent_pair ON benefit_enrollment_dependents(tenant_id, enrollment_id, dependent_id)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependent_enrollment ON benefit_enrollment_dependents(enrollment_id)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependents_coverage_from ON benefit_enrollment_dependents(coverage_from)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependents_tenant ON benefit_enrollment_dependents(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_dependents_uid ON benefit_enrollment_dependents(uid)

-- Indexes for 参保窗口
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_benefit_group_id ON benefit_enrollment_windows(benefit_group_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_window_code ON benefit_enrollment_windows(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_window_status ON benefit_enrollment_windows(status)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_name ON benefit_enrollment_windows(name)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_starts_at ON benefit_enrollment_windows(starts_at)
CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_tenant ON benefit_enrollment_windows(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_windows_uid ON benefit_enrollment_windows(uid)

-- Indexes for 福利组
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_group_code ON benefit_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_group_status ON benefit_groups(status)
CREATE INDEX IF NOT EXISTS idx_benefit_groups_name ON benefit_groups(name)
CREATE INDEX IF NOT EXISTS idx_benefit_groups_tenant ON benefit_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_groups_uid ON benefit_groups(uid)

-- Indexes for 福利选项
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_option_code ON benefit_options(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_option_status ON benefit_options(status)
CREATE INDEX IF NOT EXISTS idx_benefit_options_name ON benefit_options(name)
CREATE INDEX IF NOT EXISTS idx_benefit_options_sort_order ON benefit_options(sort_order)
CREATE INDEX IF NOT EXISTS idx_benefit_options_tenant ON benefit_options(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_options_uid ON benefit_options(uid)

-- Indexes for 福利计划
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_code ON benefit_plans(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_program ON benefit_plans(program_id)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_status ON benefit_plans(status)
CREATE INDEX IF NOT EXISTS idx_benefit_plans_name ON benefit_plans(name)
CREATE INDEX IF NOT EXISTS idx_benefit_plans_sort_order ON benefit_plans(sort_order)
CREATE INDEX IF NOT EXISTS idx_benefit_plans_tenant ON benefit_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plans_uid ON benefit_plans(uid)

-- Indexes for 计划选项关联
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_option_pair ON benefit_plan_options(tenant_id, plan_id, option_id)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_option_plan ON benefit_plan_options(plan_id)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_options_sort_order ON benefit_plan_options(sort_order)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_options_tenant ON benefit_plan_options(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_options_uid ON benefit_plan_options(uid)

-- Indexes for 福利保障年度
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_year_code ON benefit_plan_years(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_year_status ON benefit_plan_years(status)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_years_name ON benefit_plan_years(name)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_years_start_date ON benefit_plan_years(start_date)
CREATE INDEX IF NOT EXISTS idx_benefit_plan_years_tenant ON benefit_plan_years(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_years_uid ON benefit_plan_years(uid)

-- Indexes for 福利计划集
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_program_code ON benefit_programs(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_benefit_program_status ON benefit_programs(status)
CREATE INDEX IF NOT EXISTS idx_benefit_programs_name ON benefit_programs(name)
CREATE INDEX IF NOT EXISTS idx_benefit_programs_tenant ON benefit_programs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_programs_uid ON benefit_programs(uid)

-- Indexes for 福利费率
CREATE INDEX IF NOT EXISTS idx_benefit_rate_plan ON benefit_rates(plan_id, option_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_benefit_rate_status ON benefit_rates(status)
CREATE INDEX IF NOT EXISTS idx_benefit_rates_tenant ON benefit_rates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_rates_uid ON benefit_rates(uid)

-- Indexes for 定价明细
CREATE INDEX IF NOT EXISTS idx_calc_detail_result_seq ON calc_details(result_id, seq)
CREATE INDEX IF NOT EXISTS idx_calc_detail_element ON calc_details(element_type)
CREATE INDEX IF NOT EXISTS idx_calc_detail_skipped ON calc_details(skipped)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_calc_details_result_id_seq ON calc_details(tenant_id, result_id, seq)
CREATE INDEX IF NOT EXISTS idx_calc_details_tenant ON calc_details(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calc_details_uid ON calc_details(uid)

-- Indexes for 定价过程
CREATE UNIQUE INDEX IF NOT EXISTS idx_calc_procedure_code ON calc_procedures(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_calc_procedure_type ON calc_procedures(procedure_type)
CREATE INDEX IF NOT EXISTS idx_calc_procedure_semantic ON calc_procedures(result_semantic)
CREATE INDEX IF NOT EXISTS idx_calc_procedures_name ON calc_procedures(name)
CREATE INDEX IF NOT EXISTS idx_calc_procedures_tenant ON calc_procedures(tenant_id)

-- Indexes for 定价过程步骤
CREATE INDEX IF NOT EXISTS idx_calc_procedure_step_proc_seq ON calc_procedure_steps(calc_procedure_id, seq)
CREATE INDEX IF NOT EXISTS idx_calc_procedure_step_element ON calc_procedure_steps(element_type)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_calc_procedure_steps_calc_procedure_id_seq ON calc_procedure_steps(tenant_id, calc_procedure_id, seq)
CREATE INDEX IF NOT EXISTS idx_calc_procedure_steps_tenant ON calc_procedure_steps(tenant_id)

-- Indexes for 定价结果
CREATE INDEX IF NOT EXISTS idx_calc_results_external_rate_source_id ON calc_results(external_rate_source_id)
CREATE INDEX IF NOT EXISTS idx_calc_results_pricing_period_id ON calc_results(pricing_period_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_calc_result_code ON calc_results(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_calc_result_doc ON calc_results(document_type, document_id, document_line_id)
CREATE INDEX IF NOT EXISTS idx_calc_result_process ON calc_results(process_code)
CREATE INDEX IF NOT EXISTS idx_calc_result_status ON calc_results(status)
CREATE INDEX IF NOT EXISTS idx_calc_results_sequence ON calc_results(sequence)
CREATE INDEX IF NOT EXISTS idx_calc_results_tenant ON calc_results(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calc_results_uid ON calc_results(uid)

-- Indexes for 作业日历
CREATE UNIQUE INDEX IF NOT EXISTS idx_calendar_code ON calendars(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_calendar_parent_id ON calendars(parent_calendar_id)
CREATE INDEX IF NOT EXISTS idx_calendar_country_id ON calendars(country_id)
CREATE INDEX IF NOT EXISTS idx_calendar_status ON calendars(status)
CREATE INDEX IF NOT EXISTS idx_calendars_name ON calendars(name)
CREATE INDEX IF NOT EXISTS idx_calendars_tenant ON calendars(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calendars_uid ON calendars(uid)

-- Indexes for 日历例外日
CREATE INDEX IF NOT EXISTS idx_calendar_days_calendar_id ON calendar_days(calendar_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_calendar_day_unique ON calendar_days(tenant_id, calendar_id, date)
CREATE INDEX IF NOT EXISTS idx_calendar_day_date ON calendar_days(date)
CREATE INDEX IF NOT EXISTS idx_calendar_day_type ON calendar_days(day_type)
CREATE INDEX IF NOT EXISTS idx_calendar_days_tenant ON calendar_days(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calendar_days_uid ON calendar_days(uid)

-- Indexes for 日历班次
CREATE INDEX IF NOT EXISTS idx_calendar_shift_calendar ON calendar_shifts(calendar_id)
CREATE INDEX IF NOT EXISTS idx_calendar_shift_shift ON calendar_shifts(shift_id)
CREATE INDEX IF NOT EXISTS idx_calendar_shift_validity ON calendar_shifts(valid_from)
CREATE INDEX IF NOT EXISTS idx_calendar_shifts_seq ON calendar_shifts(seq)
CREATE INDEX IF NOT EXISTS idx_calendar_shifts_tenant ON calendar_shifts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calendar_shifts_uid ON calendar_shifts(uid)

-- Indexes for 校准明细
CREATE UNIQUE INDEX IF NOT EXISTS ux_calibration_placement_session_review ON calibration_placements(tenant_id, session_id, review_id)
CREATE INDEX IF NOT EXISTS idx_calibration_placement_session_emp ON calibration_placements(session_id, employee_id)
CREATE INDEX IF NOT EXISTS idx_calibration_placements_id ON calibration_placements(id)
CREATE INDEX IF NOT EXISTS idx_calibration_placements_tenant ON calibration_placements(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calibration_placements_uid ON calibration_placements(uid)

-- Indexes for 校准场次
CREATE UNIQUE INDEX IF NOT EXISTS ux_calibration_session_no ON calibration_sessions(tenant_id, session_no)
CREATE INDEX IF NOT EXISTS idx_calibration_session_cycle_status ON calibration_sessions(cycle_id, status)
CREATE INDEX IF NOT EXISTS idx_calibration_session_org ON calibration_sessions(scope_org_id)
CREATE INDEX IF NOT EXISTS idx_calibration_sessions_tenant ON calibration_sessions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_calibration_sessions_uid ON calibration_sessions(uid)

-- Indexes for 候选人
CREATE UNIQUE INDEX IF NOT EXISTS ux_candidate_phone ON candidates(tenant_id, phone)
CREATE INDEX IF NOT EXISTS idx_candidates_created_at ON candidates(created_at)
CREATE INDEX IF NOT EXISTS idx_candidates_tenant ON candidates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_candidates_uid ON candidates(uid)

-- Indexes for 承运商
CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_party ON carriers(tenant_id, party_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_code ON carriers(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_carriers_status ON carriers(status)
CREATE INDEX IF NOT EXISTS idx_carriers_network ON carriers(network_ref)
CREATE INDEX IF NOT EXISTS idx_carriers_tenant ON carriers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_carriers_uid ON carriers(uid)

-- Indexes for 承运商能力
CREATE INDEX IF NOT EXISTS idx_carrier_capability_carrier_id ON carrier_capability(carrier_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_capability_carrier ON carrier_capability(tenant_id, carrier_id, service_level, capability, effective_from)
CREATE INDEX IF NOT EXISTS idx_carrier_capability_name ON carrier_capability(carrier_name, service_level)
CREATE INDEX IF NOT EXISTS idx_carrier_capability_window ON carrier_capability(status, effective_from, effective_to)
CREATE INDEX IF NOT EXISTS idx_carrier_capability_tenant ON carrier_capability(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_carrier_capability_uid ON carrier_capability(uid)

-- Indexes for 承运商外部编码
CREATE INDEX IF NOT EXISTS idx_carrier_external_codes_carrier_id ON carrier_external_codes(carrier_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_external_code ON carrier_external_codes(tenant_id, carrier_id, code_type, code_value)
CREATE INDEX IF NOT EXISTS idx_cec_code_value ON carrier_external_codes(code_value)
CREATE INDEX IF NOT EXISTS idx_carrier_external_codes_tenant ON carrier_external_codes(tenant_id)

-- Indexes for 承运商资质
CREATE INDEX IF NOT EXISTS idx_cq_carrier ON carrier_qualifications(carrier_id)
CREATE INDEX IF NOT EXISTS idx_cq_lookup ON carrier_qualifications(carrier_id, qualification_type, status, valid_to)
CREATE UNIQUE INDEX IF NOT EXISTS uq_cq_cert ON carrier_qualifications(tenant_id, carrier_id, qualification_type, cert_no)
CREATE INDEX IF NOT EXISTS idx_carrier_qualifications_tenant ON carrier_qualifications(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_carrier_qualifications_uid ON carrier_qualifications(uid)

-- Indexes for 承运商运输方式
CREATE INDEX IF NOT EXISTS idx_carrier_transport_modes_carrier_id ON carrier_transport_modes(carrier_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_carrier_transport_mode ON carrier_transport_modes(tenant_id, carrier_id, transport_mode_id)
CREATE INDEX IF NOT EXISTS idx_ctm_mode ON carrier_transport_modes(transport_mode_id)
CREATE INDEX IF NOT EXISTS idx_carrier_transport_modes_tenant ON carrier_transport_modes(tenant_id)

-- Indexes for 案例
CREATE UNIQUE INDEX IF NOT EXISTS uq_cases_no ON cases(tenant_id, case_no)
CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(status, case_type_code)
CREATE INDEX IF NOT EXISTS idx_cases_source ON cases(source_object_type, source_object_id)
CREATE INDEX IF NOT EXISTS idx_cases_due ON cases(due_at, status)
CREATE INDEX IF NOT EXISTS idx_cases_first_response ON cases(status, first_response_due_at)
CREATE INDEX IF NOT EXISTS idx_cases_parent ON cases(parent_case_id)
CREATE INDEX IF NOT EXISTS idx_cases_tenant ON cases(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_cases_uid ON cases(uid)

-- Indexes for 案例处置动作
CREATE INDEX IF NOT EXISTS idx_case_actions_dedupe ON case_actions(dedupe_key)
CREATE INDEX IF NOT EXISTS idx_case_actions_case ON case_actions(case_id, status)
CREATE INDEX IF NOT EXISTS idx_case_actions_task ON case_actions(approval_task_id)
CREATE INDEX IF NOT EXISTS idx_case_actions_tenant ON case_actions(tenant_id)

-- Indexes for 通用举证
CREATE INDEX IF NOT EXISTS idx_case_evidence_case ON case_evidence(case_id)
CREATE INDEX IF NOT EXISTS idx_case_evidence_subject_scene ON case_evidence(subject_type, subject_id, scene)
CREATE INDEX IF NOT EXISTS idx_case_evidence_submitted_at ON case_evidence(submitted_at)
CREATE INDEX IF NOT EXISTS idx_case_evidence_tenant ON case_evidence(tenant_id)

-- Indexes for 案例影响行
CREATE INDEX IF NOT EXISTS idx_case_lines_location_id ON case_lines(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_case_lines_no ON case_lines(tenant_id, case_id, line_no)
CREATE INDEX IF NOT EXISTS idx_case_lines_source ON case_lines(source_line_type, source_line_id)
CREATE INDEX IF NOT EXISTS idx_case_lines_tenant ON case_lines(tenant_id)

-- Indexes for 案例关联单据
CREATE UNIQUE INDEX IF NOT EXISTS uq_case_links ON case_links(tenant_id, case_id, relation, object_type, object_id)
CREATE INDEX IF NOT EXISTS idx_case_links_target ON case_links(object_type, object_id)
CREATE INDEX IF NOT EXISTS idx_case_links_tenant ON case_links(tenant_id)

-- Indexes for 工单消息
CREATE INDEX IF NOT EXISTS idx_case_messages_case ON case_messages(case_id, created_at)
CREATE INDEX IF NOT EXISTS idx_case_messages_tenant ON case_messages(tenant_id)

-- Indexes for 案例类型
CREATE UNIQUE INDEX IF NOT EXISTS uq_case_types_code ON case_types(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_case_types_name ON case_types(name)
CREATE INDEX IF NOT EXISTS idx_case_types_tenant ON case_types(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_case_types_uid ON case_types(uid)

-- Indexes for 钱箱会话
CREATE UNIQUE INDEX IF NOT EXISTS uq_cash_drawer_session_open_shift ON cash_drawer_sessions(tenant_id, shift_id) WHERE status = 'open'
CREATE INDEX IF NOT EXISTS ix_cash_drawer_session_shift_status ON cash_drawer_sessions(shift_id, status)
CREATE INDEX IF NOT EXISTS idx_cash_drawer_sessions_opened_at ON cash_drawer_sessions(opened_at)
CREATE INDEX IF NOT EXISTS idx_cash_drawer_sessions_tenant ON cash_drawer_sessions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_cash_drawer_sessions_uid ON cash_drawer_sessions(uid)

-- Indexes for 变更事件
CREATE INDEX IF NOT EXISTS idx_change_events_object_type ON change_events(object_type)
CREATE INDEX IF NOT EXISTS idx_change_events_object_id ON change_events(object_id)
CREATE INDEX IF NOT EXISTS idx_change_events_status ON change_events(status)
CREATE INDEX IF NOT EXISTS idx_change_events_created_at ON change_events(created_at)
CREATE INDEX IF NOT EXISTS idx_change_events_audit_log ON change_events(audit_log_id)
CREATE INDEX IF NOT EXISTS idx_change_events_retention_until ON change_events(retention_until)
CREATE INDEX IF NOT EXISTS idx_change_events_type_created ON change_events(object_type, created_at)
CREATE INDEX IF NOT EXISTS idx_change_events_status_created ON change_events(status, created_at)
CREATE INDEX IF NOT EXISTS idx_change_events_tenant ON change_events(tenant_id)

-- Indexes for 变更申请
CREATE INDEX IF NOT EXISTS idx_cr_target ON change_requests(target_object_type, target_object_id, status)
CREATE INDEX IF NOT EXISTS idx_cr_status ON change_requests(status)
CREATE INDEX IF NOT EXISTS idx_change_requests_tenant ON change_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_change_requests_uid ON change_requests(uid)

-- Indexes for 变更申请行
CREATE UNIQUE INDEX IF NOT EXISTS uq_crl_cr_line_field ON change_request_lines(tenant_id, change_request_id, line_key, field_name)
CREATE INDEX IF NOT EXISTS idx_change_request_lines_tenant ON change_request_lines(tenant_id)

-- Indexes for 变更订阅
CREATE INDEX IF NOT EXISTS idx_change_subscriptions_user_id ON change_subscriptions(user_id)
CREATE INDEX IF NOT EXISTS idx_change_subscriptions_object_type ON change_subscriptions(object_type)
CREATE INDEX IF NOT EXISTS idx_change_subscriptions_enabled ON change_subscriptions(enabled)
CREATE INDEX IF NOT EXISTS idx_change_subscriptions_connection_id ON change_subscriptions(connection_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_change_subscriptions_user_object_channel ON change_subscriptions(tenant_id, user_id, object_type, channel)
CREATE INDEX IF NOT EXISTS idx_change_subscriptions_tenant ON change_subscriptions(tenant_id)

-- Indexes for 平台售后单镜像
CREATE UNIQUE INDEX IF NOT EXISTS uidx_cas_no ON channel_after_sales(tenant_id, shop_id, external_after_sale_no)
CREATE INDEX IF NOT EXISTS idx_cas_order ON channel_after_sales(sales_order_id)
CREATE INDEX IF NOT EXISTS idx_cas_status ON channel_after_sales(status, platform_deadline_at)
CREATE INDEX IF NOT EXISTS idx_cas_arbitration ON channel_after_sales(arbitration_status)
CREATE INDEX IF NOT EXISTS idx_channel_after_sales_tenant ON channel_after_sales(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_after_sales_uid ON channel_after_sales(uid)

-- Indexes for 渠道入站事件
CREATE UNIQUE INDEX IF NOT EXISTS uidx_cie_event ON channel_inbound_events(tenant_id, shop_id, external_event_id)
CREATE INDEX IF NOT EXISTS idx_cie_status ON channel_inbound_events(status, received_at)
CREATE INDEX IF NOT EXISTS idx_cie_type ON channel_inbound_events(event_type)
CREATE INDEX IF NOT EXISTS idx_channel_inbound_events_tenant ON channel_inbound_events(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_inbound_events_uid ON channel_inbound_events(uid)

-- Indexes for 渠道货品映射
CREATE INDEX IF NOT EXISTS idx_channel_listings_item_id ON channel_listings(item_id)
CREATE INDEX IF NOT EXISTS idx_channel_listings_uom_id ON channel_listings(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_cl_item ON channel_listings(tenant_id, shop_id, item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_cl_sku ON channel_listings(tenant_id, shop_id, external_sku_id)
CREATE INDEX IF NOT EXISTS idx_cl_sync ON channel_listings(sync_status, last_sync_at)
CREATE INDEX IF NOT EXISTS idx_cl_mapping ON channel_listings(shop_id, mapping_status)
CREATE INDEX IF NOT EXISTS idx_channel_listings_tenant ON channel_listings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_listings_uid ON channel_listings(uid)

-- Indexes for 渠道订单扩展
CREATE UNIQUE INDEX IF NOT EXISTS uidx_coe_order ON channel_order_exts(tenant_id, sales_order_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_coe_ext ON channel_order_exts(tenant_id, shop_id, external_order_no)
CREATE INDEX IF NOT EXISTS idx_coe_deadline ON channel_order_exts(ship_deadline_at)
CREATE INDEX IF NOT EXISTS idx_coe_shop_status ON channel_order_exts(shop_id, external_status)
CREATE INDEX IF NOT EXISTS idx_channel_order_exts_tenant ON channel_order_exts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_order_exts_uid ON channel_order_exts(uid)

-- Indexes for 渠道原始单
CREATE UNIQUE INDEX IF NOT EXISTS uidx_cor_key ON channel_order_raws(tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)
CREATE INDEX IF NOT EXISTS idx_cor_latest ON channel_order_raws(raw_type, shop_id, external_order_no, raw_payload_version)
CREATE INDEX IF NOT EXISTS idx_cor_parse ON channel_order_raws(parse_status, fetched_at)
CREATE INDEX IF NOT EXISTS idx_cor_sales_order ON channel_order_raws(sales_order_id)
CREATE INDEX IF NOT EXISTS idx_cor_batch ON channel_order_raws(fetch_batch_no)
CREATE INDEX IF NOT EXISTS idx_channel_order_raws_tenant ON channel_order_raws(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_order_raws_uid ON channel_order_raws(uid)

-- Indexes for 平台结算账单
CREATE UNIQUE INDEX IF NOT EXISTS uidx_csb_no ON channel_settlement_bills(tenant_id, shop_id, bill_no)
CREATE INDEX IF NOT EXISTS idx_csb_period ON channel_settlement_bills(period_start, period_end, status)
CREATE INDEX IF NOT EXISTS idx_csb_status ON channel_settlement_bills(status)
CREATE INDEX IF NOT EXISTS idx_channel_settlement_bills_tenant ON channel_settlement_bills(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_settlement_bills_uid ON channel_settlement_bills(uid)

-- Indexes for 平台结算账单行
CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_sales_order_line_id ON channel_settlement_lines(sales_order_line_id)
CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_item_id ON channel_settlement_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_task_id ON channel_settlement_lines(task_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_csl_line ON channel_settlement_lines(tenant_id, bill_id, line_no)
CREATE INDEX IF NOT EXISTS idx_csl_order ON channel_settlement_lines(external_order_no)
CREATE INDEX IF NOT EXISTS idx_csl_sales_order ON channel_settlement_lines(sales_order_id)
CREATE INDEX IF NOT EXISTS idx_csl_match ON channel_settlement_lines(match_status)
CREATE INDEX IF NOT EXISTS idx_channel_settlement_lines_tenant ON channel_settlement_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_settlement_lines_uid ON channel_settlement_lines(uid)

-- Indexes for 渠道店铺
CREATE UNIQUE INDEX IF NOT EXISTS uidx_cs_shop ON channel_shops(tenant_id, channel_code, external_shop_id)
CREATE INDEX IF NOT EXISTS idx_cs_status ON channel_shops(status)
CREATE INDEX IF NOT EXISTS idx_cs_connection ON channel_shops(connection_id)
CREATE INDEX IF NOT EXISTS idx_channel_shops_tenant ON channel_shops(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_channel_shops_uid ON channel_shops(uid)

-- Indexes for 用工分类复核
CREATE UNIQUE INDEX IF NOT EXISTS uq_classification_review_no ON classification_reviews(tenant_id, review_no)
CREATE INDEX IF NOT EXISTS idx_classification_review_worker ON classification_reviews(external_worker_id)
CREATE INDEX IF NOT EXISTS idx_classification_review_date ON classification_reviews(review_date)
CREATE INDEX IF NOT EXISTS idx_classification_review_worker_date ON classification_reviews(external_worker_id, review_date)
CREATE INDEX IF NOT EXISTS idx_classification_reviews_tenant ON classification_reviews(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_classification_reviews_uid ON classification_reviews(uid)

-- Indexes for 分级方案
CREATE INDEX IF NOT EXISTS idx_class_scheme_object_status ON classification_schemes(object_type, status)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_classification_schemes_code ON classification_schemes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_classification_schemes_tenant ON classification_schemes(tenant_id)

-- Indexes for 跨实例身份别名
CREATE UNIQUE INDEX IF NOT EXISTS uq_identity_alias ON collab_identity_alias(tenant_id, alias_type, scope, alias_normalized)
CREATE INDEX IF NOT EXISTS idx_identity_alias_uid ON collab_identity_alias(uid)
CREATE INDEX IF NOT EXISTS idx_identity_alias_uid_status ON collab_identity_alias(uid, alias_type, status)
CREATE INDEX IF NOT EXISTS idx_collab_identity_alias_tenant ON collab_identity_alias(tenant_id)

-- Indexes for 跨实例入站暂存
CREATE UNIQUE INDEX IF NOT EXISTS uq_inbound_hold_message ON collab_inbound_hold(tenant_id, connection_id, peer_message_id)
CREATE INDEX IF NOT EXISTS idx_inbound_hold_expiry ON collab_inbound_hold(status, expires_at)
CREATE INDEX IF NOT EXISTS idx_inbound_hold_uid_version ON collab_inbound_hold(uid, doc_version)
CREATE INDEX IF NOT EXISTS idx_collab_inbound_hold_id ON collab_inbound_hold(id)
CREATE INDEX IF NOT EXISTS idx_collab_inbound_hold_tenant ON collab_inbound_hold(tenant_id)

-- Indexes for 合规定义
CREATE INDEX IF NOT EXISTS idx_compliance_def_type ON compliance_defs(compliance_type)
CREATE INDEX IF NOT EXISTS idx_compliance_def_status ON compliance_defs(status)
CREATE INDEX IF NOT EXISTS idx_compliance_defs_name ON compliance_defs(name)
CREATE INDEX IF NOT EXISTS idx_compliance_defs_tenant ON compliance_defs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_compliance_defs_uid ON compliance_defs(uid)

-- Indexes for 合规要求
CREATE UNIQUE INDEX IF NOT EXISTS uk_compliance_requirement_scope ON compliance_requirements(tenant_id, compliance_code, scope_type, scope_id, effective_start_date)
CREATE INDEX IF NOT EXISTS idx_compliance_requirement_scope ON compliance_requirements(scope_type, scope_id)
CREATE INDEX IF NOT EXISTS idx_compliance_requirements_tenant ON compliance_requirements(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_compliance_requirements_uid ON compliance_requirements(uid)

-- Indexes for 调休台账
CREATE INDEX IF NOT EXISTS idx_comp_time_ledgers_employee_id ON comp_time_ledgers(employee_id)
CREATE INDEX IF NOT EXISTS idx_comp_time_ledgers_org_id ON comp_time_ledgers(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_comp_time_ledger_source_event ON comp_time_ledgers(tenant_id, source_type, source_id, event_type, employee_id, expire_date)
CREATE INDEX IF NOT EXISTS idx_comp_time_ledger_employee_expire ON comp_time_ledgers(employee_id, expire_date)
CREATE INDEX IF NOT EXISTS idx_comp_time_ledger_effective_date ON comp_time_ledgers(effective_date)
CREATE INDEX IF NOT EXISTS idx_comp_time_ledgers_tenant ON comp_time_ledgers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_comp_time_ledgers_uid ON comp_time_ledgers(uid)

-- Indexes for 配置实例
CREATE INDEX IF NOT EXISTS idx_configuration_structure_hash ON configurations(structure_id, config_hash)
CREATE INDEX IF NOT EXISTS idx_configuration_model_status ON configurations(model_item_id, status)
CREATE INDEX IF NOT EXISTS idx_configuration_project_status ON configurations(project_id, status)
CREATE INDEX IF NOT EXISTS idx_configurations_solved_at ON configurations(solved_at)
CREATE INDEX IF NOT EXISTS idx_configurations_tenant ON configurations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_configurations_uid ON configurations(uid)

-- Indexes for 配置组件
CREATE INDEX IF NOT EXISTS idx_configuration_components_configuration_id ON configuration_components(configuration_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_configuration_component_key ON configuration_components(tenant_id, configuration_id, component_key)
CREATE INDEX IF NOT EXISTS idx_configuration_component_line ON configuration_components(structure_line_id)
CREATE INDEX IF NOT EXISTS idx_configuration_component_item ON configuration_components(component_item_id)
CREATE INDEX IF NOT EXISTS idx_configuration_components_component_key ON configuration_components(component_key)
CREATE INDEX IF NOT EXISTS idx_configuration_components_seq ON configuration_components(seq)
CREATE INDEX IF NOT EXISTS idx_configuration_components_tenant ON configuration_components(tenant_id)

-- Indexes for 配置特征值
CREATE INDEX IF NOT EXISTS idx_configuration_values_configuration_id ON configuration_values(configuration_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_configuration_value_code ON configuration_values(tenant_id, configuration_id, attribute_code, seq)
CREATE INDEX IF NOT EXISTS idx_configuration_value_attribute ON configuration_values(attribute_code)
CREATE INDEX IF NOT EXISTS idx_configuration_values_tenant ON configuration_values(tenant_id)

-- Indexes for 配置规则
CREATE INDEX IF NOT EXISTS idx_config_rule_structure_status ON config_rules(structure_id, status)
CREATE INDEX IF NOT EXISTS idx_config_rule_structure_priority ON config_rules(structure_id, priority)
CREATE INDEX IF NOT EXISTS idx_config_rules_tenant ON config_rules(tenant_id)

-- Indexes for 配置规则条件项
CREATE UNIQUE INDEX IF NOT EXISTS uidx_config_rule_term_seq ON config_rule_terms(tenant_id, rule_id, seq)
CREATE INDEX IF NOT EXISTS idx_config_rule_term_line ON config_rule_terms(target_line_id)
CREATE INDEX IF NOT EXISTS idx_config_rule_term_attribute ON config_rule_terms(attribute_code)
CREATE INDEX IF NOT EXISTS idx_config_rule_terms_tenant ON config_rule_terms(tenant_id)

-- Indexes for 供应商寄售消耗
CREATE INDEX IF NOT EXISTS idx_consignment_consumptions_org_id ON consignment_consumptions(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_consumption_no ON consignment_consumptions(tenant_id, consumption_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_consumption_idem ON consignment_consumptions(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_supplier_date ON consignment_consumptions(supplier_party_id, consumption_date)
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_source ON consignment_consumptions(source_doc_type, source_doc_id)
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_org_status ON consignment_consumptions(org_id, status)
CREATE INDEX IF NOT EXISTS idx_consignment_consumptions_tenant ON consignment_consumptions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_consignment_consumptions_uid ON consignment_consumptions(uid)

-- Indexes for 供应商寄售消耗行
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_lines_uom_id ON consignment_consumption_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_consumption_line_no ON consignment_consumption_lines(tenant_id, consignment_id, line_no)
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_line_item ON consignment_consumption_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_line_location ON consignment_consumption_lines(location_id)
CREATE INDEX IF NOT EXISTS idx_consignment_consumption_lines_tenant ON consignment_consumption_lines(tenant_id)

-- Indexes for 供应商寄售结算
CREATE INDEX IF NOT EXISTS idx_consignment_settlements_org_id ON consignment_settlements(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_no ON consignment_settlements(tenant_id, settlement_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_period ON consignment_settlements(tenant_id, supplier_party_id, period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_consignment_settlement_org_status ON consignment_settlements(org_id, status)
CREATE INDEX IF NOT EXISTS idx_consignment_settlements_tenant ON consignment_settlements(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_consignment_settlements_uid ON consignment_settlements(uid)

-- Indexes for 供应商寄售结算行
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_line_no ON consignment_settlement_lines(tenant_id, settlement_id, line_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_line_consumption ON consignment_settlement_lines(tenant_id, consumption_line_id)
CREATE INDEX IF NOT EXISTS idx_consignment_settlement_lines_tenant ON consignment_settlement_lines(tenant_id)

-- Indexes for 联系人
CREATE INDEX IF NOT EXISTS idx_contacts_party_relation_id ON contacts(party_relation_id)
CREATE INDEX IF NOT EXISTS idx_contacts_party_id ON contacts(party_id)
CREATE INDEX IF NOT EXISTS idx_contacts_org_id ON contacts(org_id)
CREATE INDEX IF NOT EXISTS idx_contacts_contact_no ON contacts(contact_no)
CREATE INDEX IF NOT EXISTS idx_contacts_tenant ON contacts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contacts_uid ON contacts(uid)

-- Indexes for 容器类型
CREATE UNIQUE INDEX IF NOT EXISTS idx_container_type_code ON container_types(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_container_type_category ON container_types(category, status)
CREATE INDEX IF NOT EXISTS idx_container_types_name ON container_types(name)
CREATE INDEX IF NOT EXISTS idx_container_types_tenant ON container_types(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_container_types_uid ON container_types(uid)

-- Indexes for 战略合同
CREATE INDEX IF NOT EXISTS idx_contracts_org_id ON contracts(org_id)
CREATE INDEX IF NOT EXISTS idx_contracts_currency_id ON contracts(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_no ON contracts(tenant_id, contract_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_external_ref ON contracts(tenant_id, source_system, external_ref) WHERE external_ref is not null
CREATE INDEX IF NOT EXISTS idx_contracts_type ON contracts(contract_type_id)
CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status)
CREATE INDEX IF NOT EXISTS idx_contracts_effective_to ON contracts(effective_to)
CREATE INDEX IF NOT EXISTS idx_contracts_customer ON contracts(customer_id)
CREATE INDEX IF NOT EXISTS idx_contracts_supplier ON contracts(supplier_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_contracts_previous ON contracts(tenant_id, previous_contract_id) WHERE previous_contract_id is not null
CREATE INDEX IF NOT EXISTS idx_contracts_tenant ON contracts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contracts_uid ON contracts(uid)

-- Indexes for 合同条款
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_clause ON contract_clauses(tenant_id, clause_code, version_no)
CREATE INDEX IF NOT EXISTS idx_contract_clauses_status ON contract_clauses(status)
CREATE INDEX IF NOT EXISTS idx_contract_clauses_category ON contract_clauses(category_code)
CREATE INDEX IF NOT EXISTS idx_contract_clauses_tenant ON contract_clauses(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_clauses_uid ON contract_clauses(uid)

-- Indexes for 合同条款规则
CREATE INDEX IF NOT EXISTS idx_contract_clause_rules_contract_type_id ON contract_clause_rules(contract_type_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_clause_rule_active ON contract_clause_rules(tenant_id, rule_key) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_contract_clause_rule_lookup ON contract_clause_rules(contract_type_id, enabled, status)
CREATE INDEX IF NOT EXISTS idx_contract_clause_rules_priority ON contract_clause_rules(priority)
CREATE INDEX IF NOT EXISTS idx_contract_clause_rules_tenant ON contract_clause_rules(tenant_id)

-- Indexes for 合同条款快照
CREATE UNIQUE INDEX IF NOT EXISTS uq_clause_snapshot ON contract_clause_snapshots(tenant_id, version_id, clause_code)
CREATE INDEX IF NOT EXISTS idx_contract_clause_snapshots_clause ON contract_clause_snapshots(clause_id)
CREATE INDEX IF NOT EXISTS idx_contract_clause_snapshots_tenant ON contract_clause_snapshots(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_clause_snapshots_uid ON contract_clause_snapshots(uid)

-- Indexes for 合同运营关联
CREATE INDEX IF NOT EXISTS idx_contract_links_contract_id ON contract_links(contract_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_link ON contract_links(tenant_id, contract_id, target_bo, target_id)
CREATE INDEX IF NOT EXISTS idx_contract_links_target ON contract_links(target_bo, target_id)
CREATE INDEX IF NOT EXISTS idx_contract_links_sync_status ON contract_links(sync_status)
CREATE INDEX IF NOT EXISTS idx_contract_links_tenant ON contract_links(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_links_uid ON contract_links(uid)

-- Indexes for 合同义务
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_obligations_key ON contract_obligations(tenant_id, contract_id, obligation_type, due_date)
CREATE INDEX IF NOT EXISTS idx_contract_obligations_contract ON contract_obligations(contract_id)
CREATE INDEX IF NOT EXISTS idx_contract_obligations_due ON contract_obligations(status, due_date)
CREATE INDEX IF NOT EXISTS idx_contract_obligations_type ON contract_obligations(obligation_type)
CREATE INDEX IF NOT EXISTS idx_contract_obligations_tenant ON contract_obligations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_obligations_uid ON contract_obligations(uid)

-- Indexes for 合同修订
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_revisions_key ON contract_revisions(tenant_id, contract_id, revision_type, effective_date)
CREATE INDEX IF NOT EXISTS idx_contract_revisions_contract ON contract_revisions(contract_id)
CREATE INDEX IF NOT EXISTS idx_contract_revisions_status ON contract_revisions(status)
CREATE INDEX IF NOT EXISTS idx_contract_revisions_type ON contract_revisions(revision_type)
CREATE INDEX IF NOT EXISTS idx_contract_revisions_tenant ON contract_revisions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_revisions_uid ON contract_revisions(uid)

-- Indexes for 合同模板
CREATE INDEX IF NOT EXISTS idx_contract_templates_type ON contract_templates(contract_type_id)
CREATE INDEX IF NOT EXISTS idx_contract_templates_status ON contract_templates(status)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_contract_templates_code ON contract_templates(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_contract_templates_tenant ON contract_templates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_templates_uid ON contract_templates(uid)

-- Indexes for 模板条款
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_template_clause ON contract_template_clauses(tenant_id, template_version_id, clause_id)
CREATE INDEX IF NOT EXISTS idx_contract_template_clauses_sort ON contract_template_clauses(template_version_id, sort_no)
CREATE INDEX IF NOT EXISTS idx_contract_template_clauses_tenant ON contract_template_clauses(tenant_id)

-- Indexes for 合同模板版本
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_template_version ON contract_template_versions(tenant_id, template_id, version_no)
CREATE INDEX IF NOT EXISTS idx_contract_template_versions_attachment ON contract_template_versions(attachment_id)
CREATE INDEX IF NOT EXISTS idx_contract_template_versions_status ON contract_template_versions(status)
CREATE INDEX IF NOT EXISTS idx_contract_template_versions_tenant ON contract_template_versions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_template_versions_uid ON contract_template_versions(uid)

-- Indexes for 战略合同类型
CREATE INDEX IF NOT EXISTS idx_contract_types_category ON contract_types(category)
CREATE INDEX IF NOT EXISTS idx_contract_types_status ON contract_types(status)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_contract_types_code ON contract_types(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_contract_types_tenant ON contract_types(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_types_uid ON contract_types(uid)

-- Indexes for 合同版本
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_version ON contract_versions(tenant_id, contract_id, version_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_contract_version_published ON contract_versions(tenant_id, contract_id) WHERE status = 'published'
CREATE INDEX IF NOT EXISTS idx_contract_versions_status ON contract_versions(status)
CREATE INDEX IF NOT EXISTS idx_contract_versions_tenant ON contract_versions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_contract_versions_uid ON contract_versions(uid)

-- Indexes for 控制参数定义
CREATE INDEX IF NOT EXISTS idx_control_parameter_defs_enum_type_id ON control_parameter_defs(enum_type_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_control_parameter_def_code ON control_parameter_defs(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_control_parameter_def_domain ON control_parameter_defs(domain)
CREATE INDEX IF NOT EXISTS idx_control_parameter_defs_name ON control_parameter_defs(name)
CREATE INDEX IF NOT EXISTS idx_control_parameter_defs_tenant ON control_parameter_defs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_control_parameter_defs_uid ON control_parameter_defs(uid)

-- Indexes for 控制参数取值
CREATE INDEX IF NOT EXISTS idx_control_parameter_values_org_id ON control_parameter_values(org_id)
CREATE INDEX IF NOT EXISTS idx_control_parameter_values_item_group_id ON control_parameter_values(item_group_id)
CREATE INDEX IF NOT EXISTS idx_control_parameter_value_param ON control_parameter_values(control_parameter_id)
CREATE INDEX IF NOT EXISTS idx_control_parameter_value_rank ON control_parameter_values(control_parameter_id, specificity_rank)
CREATE INDEX IF NOT EXISTS idx_control_parameter_values_tenant ON control_parameter_values(tenant_id)

-- Indexes for 外派成本分摊
CREATE INDEX IF NOT EXISTS idx_cost_allocation_assignment ON cost_allocations(global_assignment_id)
CREATE INDEX IF NOT EXISTS idx_cost_allocation_bearer ON cost_allocations(cost_bearer)
CREATE INDEX IF NOT EXISTS idx_cost_allocations_tenant ON cost_allocations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_cost_allocations_uid ON cost_allocations(uid)

-- Indexes for 销售线索
CREATE INDEX IF NOT EXISTS idx_crm_leads_org_id ON crm_leads(org_id)
CREATE INDEX IF NOT EXISTS idx_crm_leads_lead_no ON crm_leads(lead_no)
CREATE INDEX IF NOT EXISTS idx_crm_leads_tenant ON crm_leads(tenant_id)

-- Indexes for 商机
CREATE INDEX IF NOT EXISTS idx_crm_opportunities_org_id ON crm_opportunities(org_id)
CREATE INDEX IF NOT EXISTS idx_crm_opportunities_salesperson_id ON crm_opportunities(salesperson_id)
CREATE INDEX IF NOT EXISTS idx_crm_opportunities_opp_no ON crm_opportunities(opp_no)
CREATE INDEX IF NOT EXISTS idx_crm_opportunities_tenant ON crm_opportunities(tenant_id)

-- Indexes for 商机行
CREATE INDEX IF NOT EXISTS idx_crm_opportunity_lines_tenant ON crm_opportunity_lines(tenant_id)

-- Indexes for 累计用量
CREATE UNIQUE INDEX IF NOT EXISTS idx_cumulative_usage_rate_record ON cumulative_usages(tenant_id, rate_record_id)
CREATE INDEX IF NOT EXISTS idx_cumulative_usage_group ON cumulative_usages(usage_group_id)
CREATE INDEX IF NOT EXISTS idx_cumulative_usages_tenant ON cumulative_usages(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_cumulative_usages_uid ON cumulative_usages(uid)

-- Indexes for 币种
CREATE UNIQUE INDEX IF NOT EXISTS idx_currency_code ON currencies(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_currencies_name ON currencies(name)
CREATE INDEX IF NOT EXISTS idx_currencies_tenant ON currencies(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_currencies_uid ON currencies(uid)

-- Indexes for 汇率
CREATE UNIQUE INDEX IF NOT EXISTS idx_currency_rate_key ON currency_rates(tenant_id, rate_type, currency_id, to_currency_id, valid_from)
CREATE INDEX IF NOT EXISTS idx_currency_rate_from ON currency_rates(currency_id)
CREATE INDEX IF NOT EXISTS idx_currency_rate_to ON currency_rates(to_currency_id)
CREATE INDEX IF NOT EXISTS idx_currency_rates_tenant ON currency_rates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_currency_rates_uid ON currency_rates(uid)

-- Indexes for 客户档案
CREATE INDEX IF NOT EXISTS idx_customer_accounts_tax_classification_id ON customer_accounts(tax_classification_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_customer_account_relation_unique ON customer_accounts(tenant_id, relation_id)
CREATE INDEX IF NOT EXISTS idx_customer_accounts_name ON customer_accounts(name)
CREATE INDEX IF NOT EXISTS idx_customer_accounts_tenant ON customer_accounts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_accounts_uid ON customer_accounts(uid)

-- Indexes for 客户寄售消耗单
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumptions_org_id ON customer_consignment_consumptions(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_consumption_no ON customer_consignment_consumptions(tenant_id, consumption_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_consumption_idem ON customer_consignment_consumptions(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_org_status ON customer_consignment_consumptions(org_id, status)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_customer ON customer_consignment_consumptions(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_site ON customer_consignment_consumptions(site_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_date ON customer_consignment_consumptions(consumption_date)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumptions_tenant ON customer_consignment_consumptions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_consignment_consumptions_uid ON customer_consignment_consumptions(uid)

-- Indexes for 客户寄售消耗行
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_consumption_line_no ON customer_consignment_consumption_lines(tenant_id, consumption_id, line_no)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_line_item ON customer_consignment_consumption_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_line_uom ON customer_consignment_consumption_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_line_header ON customer_consignment_consumption_lines(consumption_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_lines_tenant ON customer_consignment_consumption_lines(tenant_id)

-- Indexes for 客户寄售地点
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_site_scope ON customer_consignment_sites(tenant_id, org_id, customer_account_id, location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_site_location ON customer_consignment_sites(tenant_id, location_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_site_org ON customer_consignment_sites(org_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_site_customer ON customer_consignment_sites(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_sites_code ON customer_consignment_sites(code)
CREATE INDEX IF NOT EXISTS idx_customer_consignment_sites_tenant ON customer_consignment_sites(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_consignment_sites_uid ON customer_consignment_sites(uid)

-- Indexes for 信用检查记录
CREATE INDEX IF NOT EXISTS idx_customer_credit_check_logs_customer_account_id ON customer_credit_check_logs(customer_account_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_credit_check_no ON customer_credit_check_logs(tenant_id, check_no)
CREATE INDEX IF NOT EXISTS idx_customer_credit_check_customer ON customer_credit_check_logs(customer_account_id, created_at)
CREATE INDEX IF NOT EXISTS idx_customer_credit_check_source ON customer_credit_check_logs(source_doc_type, source_doc_id, created_at)
CREATE INDEX IF NOT EXISTS idx_customer_credit_check_decision ON customer_credit_check_logs(decision, created_at)
CREATE INDEX IF NOT EXISTS idx_customer_credit_check_profile ON customer_credit_check_logs(profile_id)
CREATE INDEX IF NOT EXISTS idx_customer_credit_check_logs_tenant ON customer_credit_check_logs(tenant_id)

-- Indexes for 客户信用档案
CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_customer_account_id ON customer_credit_profiles(customer_account_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_credit_profile_scope ON customer_credit_profiles(tenant_id, customer_account_id, scope_key)
CREATE INDEX IF NOT EXISTS idx_customer_credit_profile_org_status ON customer_credit_profiles(sales_org_id, credit_status)
CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_id ON customer_credit_profiles(id)
CREATE INDEX IF NOT EXISTS idx_customer_credit_profiles_tenant ON customer_credit_profiles(tenant_id)

-- Indexes for 客户信用特批
CREATE INDEX IF NOT EXISTS idx_customer_credit_release_requests_customer_account_id ON customer_credit_release_requests(customer_account_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_credit_release_no ON customer_credit_release_requests(tenant_id, request_no)
CREATE INDEX IF NOT EXISTS idx_customer_credit_release_source ON customer_credit_release_requests(source_doc_type, source_doc_id, status)
CREATE INDEX IF NOT EXISTS idx_customer_credit_release_customer ON customer_credit_release_requests(customer_account_id, created_at)
CREATE INDEX IF NOT EXISTS idx_customer_credit_release_requests_tenant ON customer_credit_release_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_credit_release_requests_uid ON customer_credit_release_requests(uid)

-- Indexes for 销售发票
CREATE INDEX IF NOT EXISTS idx_customer_invoices_currency_id ON customer_invoices(currency_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoices_org_id ON customer_invoices(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_no ON customer_invoices(tenant_id, invoice_no)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_status_date ON customer_invoices(status, invoice_date)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_customer_status ON customer_invoices(customer_account_id, status)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_document_type ON customer_invoices(document_type_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_reversal_of ON customer_invoices(tenant_id, reversal_of_invoice_id) WHERE reversal_of_invoice_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_customer_invoice_project ON customer_invoices(project_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoices_tenant ON customer_invoices(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_invoices_uid ON customer_invoices(uid)

-- Indexes for 销售发票行
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_line_no ON customer_invoice_lines(tenant_id, invoice_id, line_no)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_invoice ON customer_invoice_lines(invoice_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_shipment ON customer_invoice_lines(shipment_line_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_schedule ON customer_invoice_lines(schedule_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_order ON customer_invoice_lines(order_line_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_lines_tenant ON customer_invoice_lines(tenant_id)

-- Indexes for 应收期次
CREATE INDEX IF NOT EXISTS idx_customer_invoice_schedules_payment_term_line_id ON customer_invoice_schedules(payment_term_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_schedule_no ON customer_invoice_schedules(tenant_id, invoice_id, schedule_no)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_schedule_invoice ON customer_invoice_schedules(invoice_id)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_schedule_status_due ON customer_invoice_schedules(status, due_date)
CREATE INDEX IF NOT EXISTS idx_customer_invoice_schedules_tenant ON customer_invoice_schedules(tenant_id)

-- Indexes for 客户销售员分配
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_salesperson_assign ON customer_salesperson_assignments(tenant_id, customer_account_id, sales_org_id, salesperson_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_salesperson_primary ON customer_salesperson_assignments(tenant_id, customer_account_id, sales_org_id) WHERE is_primary = 1 AND status = 'active'
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_salesperson_primary_all_org ON customer_salesperson_assignments(tenant_id, customer_account_id) WHERE sales_org_id IS NULL AND is_primary = 1 AND status = 'active'
CREATE INDEX IF NOT EXISTS idx_customer_salesperson_salesperson ON customer_salesperson_assignments(salesperson_id)
CREATE INDEX IF NOT EXISTS idx_customer_salesperson_assignments_tenant ON customer_salesperson_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_salesperson_assignments_uid ON customer_salesperson_assignments(uid)

-- Indexes for 客户销售组织
CREATE INDEX IF NOT EXISTS idx_customer_sales_orgs_customer_account_id ON customer_sales_orgs(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_customer_sales_orgs_tax_classification_id ON customer_sales_orgs(tax_classification_id)
CREATE INDEX IF NOT EXISTS idx_customer_sales_orgs_payment_term_id ON customer_sales_orgs(payment_term_id)
CREATE INDEX IF NOT EXISTS idx_customer_sales_orgs_currency_id ON customer_sales_orgs(currency_id)
CREATE INDEX IF NOT EXISTS idx_customer_sales_orgs_rate_table_id ON customer_sales_orgs(rate_table_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_sales_org_account_org ON customer_sales_orgs(tenant_id, customer_account_id, sales_org_id)
CREATE INDEX IF NOT EXISTS idx_customer_sales_org_org ON customer_sales_orgs(sales_org_id)
CREATE INDEX IF NOT EXISTS idx_customer_sales_orgs_tenant ON customer_sales_orgs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_customer_sales_orgs_uid ON customer_sales_orgs(uid)

-- Indexes for 危险品信息
CREATE UNIQUE INDEX IF NOT EXISTS ux_dangerous_goods_item ON dangerous_goods(tenant_id, item_id)
CREATE INDEX IF NOT EXISTS idx_dangerous_goods_hazard_class ON dangerous_goods(hazard_class)
CREATE INDEX IF NOT EXISTS idx_dangerous_goods_tenant ON dangerous_goods(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_dangerous_goods_uid ON dangerous_goods(uid)

-- Indexes for 数据权限
CREATE INDEX IF NOT EXISTS idx_data_permissions_tenant ON data_permissions(tenant_id)

-- Indexes for 命名决策定义
CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_definition_active ON decision_definitions(tenant_id, key) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_decision_definition_table ON decision_definitions(source_table_code)
CREATE INDEX IF NOT EXISTS idx_decision_definition_rule_set ON decision_definitions(source_object_id, source_rule_type)
CREATE INDEX IF NOT EXISTS idx_decision_definitions_tenant ON decision_definitions(tenant_id)

-- Indexes for 命名决策依赖
CREATE UNIQUE INDEX IF NOT EXISTS uidx_decision_dependency_pair ON decision_dependencies(tenant_id, decision_id, depends_on_key)
CREATE INDEX IF NOT EXISTS idx_decision_dependency_reverse ON decision_dependencies(depends_on_key)
CREATE INDEX IF NOT EXISTS idx_decision_dependencies_seq ON decision_dependencies(seq)
CREATE INDEX IF NOT EXISTS idx_decision_dependencies_tenant ON decision_dependencies(tenant_id)

-- Indexes for 决策表
CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_table_active ON decision_tables(tenant_id, code) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_decision_table_lookup ON decision_tables(object_id, decision_type, status)
CREATE INDEX IF NOT EXISTS idx_decision_tables_tenant ON decision_tables(tenant_id)

-- Indexes for 决策表行
CREATE UNIQUE INDEX IF NOT EXISTS uidx_decision_table_entry_seq ON decision_table_entries(tenant_id, table_id, seq)
CREATE INDEX IF NOT EXISTS idx_decision_table_entry_table ON decision_table_entries(table_id)
CREATE INDEX IF NOT EXISTS idx_decision_table_entries_tenant ON decision_table_entries(tenant_id)

-- Indexes for 决策变体
CREATE UNIQUE INDEX IF NOT EXISTS uq_decision_variant_active ON decision_variants(tenant_id, code) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_decision_variant_lookup ON decision_variants(target_type, base_key, status)
CREATE INDEX IF NOT EXISTS idx_decision_variants_tenant ON decision_variants(tenant_id)

-- Indexes for 交付单
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_no ON deliveries(tenant_id, delivery_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_reversal_of ON deliveries(tenant_id, reversal_of_id) WHERE reversal_of_id IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_deliveries_external_ref ON deliveries(tenant_id, external_system, external_ref) WHERE external_system IS NOT NULL AND external_ref IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_delivery_type_status ON deliveries(doc_type, status)
CREATE INDEX IF NOT EXISTS idx_delivery_order ON deliveries(order_id)
CREATE INDEX IF NOT EXISTS idx_delivery_planned_date ON deliveries(planned_date)
CREATE INDEX IF NOT EXISTS idx_delivery_carrier ON deliveries(carrier_id)
CREATE INDEX IF NOT EXISTS idx_deliveries_tenant ON deliveries(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_deliveries_uid ON deliveries(uid)

-- Indexes for 交付行
CREATE INDEX IF NOT EXISTS idx_delivery_line_delivery ON delivery_lines(delivery_id)
CREATE INDEX IF NOT EXISTS idx_delivery_line_order_line ON delivery_lines(order_line_id)
CREATE INDEX IF NOT EXISTS idx_delivery_line_wo_operation ON delivery_lines(work_order_operation_id)
CREATE INDEX IF NOT EXISTS idx_delivery_line_fulfillment ON delivery_lines(fulfillment_line_id) WHERE fulfillment_line_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_delivery_lines_tenant ON delivery_lines(tenant_id)

-- Indexes for 停发与承运商不可用配置
CREATE INDEX IF NOT EXISTS idx_delivery_restrictions_carrier_id ON delivery_restrictions(carrier_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_restriction_key ON delivery_restrictions(tenant_id, name, restriction_type, valid_from)
CREATE INDEX IF NOT EXISTS idx_dr_region ON delivery_restrictions(region_code, status, valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_dr_carrier ON delivery_restrictions(carrier_id, status)
CREATE INDEX IF NOT EXISTS idx_delivery_restrictions_tenant ON delivery_restrictions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_delivery_restrictions_uid ON delivery_restrictions(uid)

-- Indexes for 配送时段
CREATE INDEX IF NOT EXISTS idx_delivery_slots_location_id ON delivery_slots(location_id)
CREATE INDEX IF NOT EXISTS idx_delivery_slots_location_window ON delivery_slots(location_id, window_start)
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_slots_window ON delivery_slots(tenant_id, location_id, window_start, window_end)
CREATE INDEX IF NOT EXISTS idx_delivery_slots_tenant ON delivery_slots(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_delivery_slots_uid ON delivery_slots(uid)

-- Indexes for 需求分配
CREATE INDEX IF NOT EXISTS idx_demand_allocations_project_id ON demand_allocations(project_id)
CREATE INDEX IF NOT EXISTS idx_demand_allocations_uom_id ON demand_allocations(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_demand_alloc_target ON demand_allocations(tenant_id, demand_bo, demand_line_id, target_bo, target_line_id) WHERE target_schedule_id IS NULL
CREATE UNIQUE INDEX IF NOT EXISTS uidx_demand_alloc_target_schedule ON demand_allocations(tenant_id, demand_bo, demand_line_id, target_bo, target_line_id, target_schedule_id) WHERE target_schedule_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_demand_alloc_target_line ON demand_allocations(target_bo, target_line_id)
CREATE INDEX IF NOT EXISTS idx_demand_alloc_target_schedule ON demand_allocations(target_bo, target_schedule_id)
CREATE INDEX IF NOT EXISTS idx_demand_alloc_demand ON demand_allocations(demand_bo, demand_id)
CREATE INDEX IF NOT EXISTS idx_demand_alloc_project ON demand_allocations(project_id, project_task_id)
CREATE INDEX IF NOT EXISTS idx_demand_alloc_cost ON demand_allocations(cost_center_id, expense_account_code)
CREATE INDEX IF NOT EXISTS idx_demand_allocations_demand_need_date ON demand_allocations(demand_need_date)
CREATE INDEX IF NOT EXISTS idx_demand_allocations_tenant ON demand_allocations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_demand_allocations_uid ON demand_allocations(uid)

-- Indexes for 需求线索
CREATE UNIQUE INDEX IF NOT EXISTS uq_trace_link ON demand_trace_links(tenant_id, supply_object_type, supply_object_id, supply_line_id, demand_object_type, demand_object_id, demand_line_id, trace_type)
CREATE INDEX IF NOT EXISTS idx_trace_supply ON demand_trace_links(supply_object_type, supply_object_id, supply_line_id)
CREATE INDEX IF NOT EXISTS idx_trace_demand ON demand_trace_links(demand_object_type, demand_object_id, demand_line_id)
CREATE INDEX IF NOT EXISTS idx_demand_trace_links_created_at ON demand_trace_links(created_at)
CREATE INDEX IF NOT EXISTS idx_demand_trace_links_tenant ON demand_trace_links(tenant_id)

-- Indexes for 家庭成员
CREATE INDEX IF NOT EXISTS idx_dependent_person ON dependents(person_id)
CREATE INDEX IF NOT EXISTS idx_dependent_dependent_person ON dependents(dependent_person_id)
CREATE INDEX IF NOT EXISTS idx_dependents_tenant ON dependents(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_dependents_uid ON dependents(uid)

-- Indexes for 设备入站事件
CREATE UNIQUE INDEX IF NOT EXISTS uk_device_event_connection_event ON device_events(tenant_id, connection_id, event_id)
CREATE INDEX IF NOT EXISTS ix_device_event_equipment_time ON device_events(equipment_id, occurred_at)
CREATE INDEX IF NOT EXISTS ix_device_event_status_time ON device_events(status, occurred_at)
CREATE INDEX IF NOT EXISTS idx_device_events_tenant ON device_events(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_device_events_uid ON device_events(uid)

-- Indexes for 设备信号映射
CREATE UNIQUE INDEX IF NOT EXISTS uk_device_signal_connection_tag ON device_signal_mappings(tenant_id, connection_id, tag)
CREATE INDEX IF NOT EXISTS ix_device_signal_equipment ON device_signal_mappings(equipment_id)
CREATE INDEX IF NOT EXISTS ix_device_signal_active ON device_signal_mappings(is_active)
CREATE INDEX IF NOT EXISTS idx_device_signal_mappings_tenant ON device_signal_mappings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_device_signal_mappings_uid ON device_signal_mappings(uid)

-- Indexes for 产品组
CREATE UNIQUE INDEX IF NOT EXISTS uidx_division_code ON divisions(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_division_status ON divisions(status)
CREATE INDEX IF NOT EXISTS idx_divisions_name ON divisions(name)
CREATE INDEX IF NOT EXISTS idx_divisions_tenant ON divisions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_divisions_uid ON divisions(uid)

-- Indexes for 单据容器关系
CREATE INDEX IF NOT EXISTS idx_document_hu_links_org_id ON document_hu_links(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_document_hu_link ON document_hu_links(tenant_id, doc_type, doc_id, COALESCE(line_id, 0), hu_id, direction)
CREATE INDEX IF NOT EXISTS idx_document_hu_doc ON document_hu_links(doc_type, doc_id)
CREATE INDEX IF NOT EXISTS idx_document_hu_hu ON document_hu_links(hu_id, direction)
CREATE INDEX IF NOT EXISTS idx_document_hu_line ON document_hu_links(line_id)
CREATE INDEX IF NOT EXISTS idx_document_hu_links_tenant ON document_hu_links(tenant_id)

-- Indexes for 单据序列号关系
CREATE UNIQUE INDEX IF NOT EXISTS uq_document_serial_link ON document_serial_links(tenant_id, doc_type, line_id, serial_id)
CREATE INDEX IF NOT EXISTS idx_document_serial_doc ON document_serial_links(doc_type, doc_id)
CREATE INDEX IF NOT EXISTS idx_document_serial_serial ON document_serial_links(serial_id)
CREATE INDEX IF NOT EXISTS idx_document_serial_links_id ON document_serial_links(id)
CREATE INDEX IF NOT EXISTS idx_document_serial_links_tenant ON document_serial_links(tenant_id)

-- Indexes for 不再录用名单
CREATE UNIQUE INDEX IF NOT EXISTS uq_do_not_rehire_record_no ON do_not_rehires(tenant_id, record_no)
CREATE INDEX IF NOT EXISTS idx_do_not_rehire_person ON do_not_rehires(person_id)
CREATE INDEX IF NOT EXISTS idx_do_not_rehire_worker ON do_not_rehires(external_worker_id)
CREATE INDEX IF NOT EXISTS idx_do_not_rehire_status ON do_not_rehires(status)
CREATE INDEX IF NOT EXISTS idx_do_not_rehire_review_date ON do_not_rehires(review_date)
CREATE INDEX IF NOT EXISTS idx_do_not_rehires_tenant ON do_not_rehires(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_do_not_rehires_uid ON do_not_rehires(uid)

-- Indexes for 员工
CREATE INDEX IF NOT EXISTS idx_employees_user_id ON employees(user_id)
CREATE INDEX IF NOT EXISTS idx_employees_location_id ON employees(location_id)
CREATE INDEX IF NOT EXISTS idx_employees_position_id ON employees(position_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_employee_active_org_no ON employees(tenant_id, org_id, employee_no) WHERE status = 'active'
CREATE UNIQUE INDEX IF NOT EXISTS uq_employee_active_person ON employees(tenant_id, person_profile_id) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_employee_org ON employees(org_id)
CREATE INDEX IF NOT EXISTS idx_employee_status ON employees(status)
CREATE INDEX IF NOT EXISTS idx_employees_name ON employees(name)
CREATE INDEX IF NOT EXISTS idx_employees_hire_date ON employees(hire_date)
CREATE INDEX IF NOT EXISTS idx_employees_tenant ON employees(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_employees_uid ON employees(uid)

-- Indexes for 员工数据权限范围
CREATE UNIQUE INDEX IF NOT EXISTS idx_emp_scope_code ON employee_data_scopes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_employee_data_scopes_tenant ON employee_data_scopes(tenant_id)

-- Indexes for 员工薪资关系
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_employee_id ON employee_payroll_profiles(employee_id)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_employment_id ON employee_payroll_profiles(employment_id)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_currency_id ON employee_payroll_profiles(currency_id)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_social_insurance_city_id ON employee_payroll_profiles(social_insurance_city_id)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_payroll_export_profile_id ON employee_payroll_profiles(payroll_export_profile_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_employee_payroll_profile_employee_from ON employee_payroll_profiles(tenant_id, employee_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profile_employee ON employee_payroll_profiles(employee_id, effective_from, effective_to)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profile_status ON employee_payroll_profiles(status)
CREATE INDEX IF NOT EXISTS idx_employee_payroll_profiles_tenant ON employee_payroll_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_employee_payroll_profiles_uid ON employee_payroll_profiles(uid)

-- Indexes for 员工排班
CREATE INDEX IF NOT EXISTS idx_employee_shift_assignments_resource_group_id ON employee_shift_assignments(resource_group_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_employee_shift_assignment ON employee_shift_assignments(tenant_id, employee_id, shift_id, seq, effective_from)
CREATE INDEX IF NOT EXISTS idx_employee_shift_assignment_employee ON employee_shift_assignments(employee_id)
CREATE INDEX IF NOT EXISTS idx_employee_shift_assignment_shift ON employee_shift_assignments(shift_id)
CREATE INDEX IF NOT EXISTS idx_employee_shift_assignments_tenant ON employee_shift_assignments(tenant_id)

-- Indexes for 雇佣关系
CREATE INDEX IF NOT EXISTS idx_employment_person ON employment(person_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_employment_employee ON employment(tenant_id, employee_id)
CREATE INDEX IF NOT EXISTS idx_employment_status ON employment(status)
CREATE INDEX IF NOT EXISTS idx_employment_tenant ON employment(tenant_id)

-- Indexes for 用工需求
CREATE INDEX IF NOT EXISTS idx_engagements_location_id ON engagements(location_id)
CREATE INDEX IF NOT EXISTS idx_engagement_supplier ON engagements(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_engagement_status ON engagements(status)
CREATE INDEX IF NOT EXISTS idx_engagement_start ON engagements(start_date)
CREATE INDEX IF NOT EXISTS idx_engagement_supplier_status ON engagements(supplier_party_id, status)
CREATE INDEX IF NOT EXISTS idx_engagements_tenant ON engagements(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_engagements_uid ON engagements(uid)

-- Indexes for 工程变更单
CREATE UNIQUE INDEX IF NOT EXISTS uq_ec_change_no ON engineering_changes(tenant_id, change_no)
CREATE INDEX IF NOT EXISTS idx_ec_status ON engineering_changes(status)
CREATE INDEX IF NOT EXISTS idx_ec_project ON engineering_changes(project_id)
CREATE INDEX IF NOT EXISTS idx_engineering_changes_tenant ON engineering_changes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_engineering_changes_uid ON engineering_changes(uid)

-- Indexes for 工程变更明细
CREATE UNIQUE INDEX IF NOT EXISTS uq_ecl_change_line ON engineering_change_lines(tenant_id, change_id, line_no)
CREATE INDEX IF NOT EXISTS idx_ecl_change ON engineering_change_lines(change_id)
CREATE INDEX IF NOT EXISTS idx_ecl_component ON engineering_change_lines(component_item_id)
CREATE INDEX IF NOT EXISTS idx_ecl_target ON engineering_change_lines(target_structure_id)
CREATE INDEX IF NOT EXISTS idx_engineering_change_lines_tenant ON engineering_change_lines(tenant_id)

-- Indexes for 枚举类型
CREATE INDEX IF NOT EXISTS idx_enum_types_name ON enum_types(name)
CREATE INDEX IF NOT EXISTS idx_enum_types_category ON enum_types(category)

-- Indexes for 枚举值
CREATE UNIQUE INDEX IF NOT EXISTS uidx_enum_values_type_code ON enum_values(enum_type_id, code)
CREATE INDEX IF NOT EXISTS idx_enum_values_enum_type_id ON enum_values(enum_type_id)
CREATE INDEX IF NOT EXISTS idx_enum_values_name ON enum_values(name)

-- Indexes for 设备
CREATE INDEX IF NOT EXISTS idx_equipment_org_id ON equipment(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_no ON equipment(tenant_id, equipment_no)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_serial ON equipment(tenant_id, serial_number_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_resource ON equipment(tenant_id, resource_id)
CREATE INDEX IF NOT EXISTS ix_equipment_org_status ON equipment(org_id, lifecycle_status)
CREATE INDEX IF NOT EXISTS ix_equipment_parent ON equipment(parent_equipment_id)
CREATE INDEX IF NOT EXISTS ix_equipment_location ON equipment(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_receipt_card ON equipment(tenant_id, source_receipt_line_id, card_seq)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_issue_card ON equipment(tenant_id, source_inventory_txn_id, card_seq)
CREATE INDEX IF NOT EXISTS idx_equipment_calibration_due ON equipment(calibration_due_at)
CREATE INDEX IF NOT EXISTS idx_equipment_name ON equipment(name)
CREATE INDEX IF NOT EXISTS idx_equipment_tenant ON equipment(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_equipment_uid ON equipment(uid)

-- Indexes for 设备装配行
CREATE UNIQUE INDEX IF NOT EXISTS uk_bom_pos ON equipment_bom_lines(tenant_id, equipment_id, position_no, valid_from)
CREATE INDEX IF NOT EXISTS ix_bom_item ON equipment_bom_lines(item_id)
CREATE INDEX IF NOT EXISTS ix_bom_serial ON equipment_bom_lines(serial_number_id)
CREATE INDEX IF NOT EXISTS idx_equipment_bom_lines_tenant ON equipment_bom_lines(tenant_id)

-- Indexes for 设备校准记录
CREATE INDEX IF NOT EXISTS idx_equipment_calibrations_equipment_id ON equipment_calibrations(equipment_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_equipment_calibration_no ON equipment_calibrations(tenant_id, calibration_no)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_calibration_equip_date ON equipment_calibrations(tenant_id, equipment_id, calibrated_at)
CREATE INDEX IF NOT EXISTS ix_equipment_calibration_equip_status_due ON equipment_calibrations(equipment_id, status, next_due_at)
CREATE INDEX IF NOT EXISTS ix_equipment_calibration_spec ON equipment_calibrations(calibration_spec_id)
CREATE INDEX IF NOT EXISTS idx_equipment_calibrations_tenant ON equipment_calibrations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_equipment_calibrations_uid ON equipment_calibrations(uid)

-- Indexes for 设备校准规格
CREATE INDEX IF NOT EXISTS idx_equipment_calibration_specs_equipment_id ON equipment_calibration_specs(equipment_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_equipment_calibration_spec_no ON equipment_calibration_specs(tenant_id, spec_no)
CREATE INDEX IF NOT EXISTS ix_equipment_calibration_spec_equipment_status ON equipment_calibration_specs(equipment_id, status)
CREATE INDEX IF NOT EXISTS ix_equipment_calibration_spec_kind_status ON equipment_calibration_specs(equipment_kind, status)
CREATE INDEX IF NOT EXISTS idx_equipment_calibration_specs_tenant ON equipment_calibration_specs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_equipment_calibration_specs_uid ON equipment_calibration_specs(uid)

-- Indexes for 设备停机
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_downtime_no ON equipment_downtimes(tenant_id, downtime_no)
CREATE INDEX IF NOT EXISTS ix_equipment_downtime_equip_start ON equipment_downtimes(equipment_id, start_at)
CREATE INDEX IF NOT EXISTS ix_equipment_downtime_equip_end ON equipment_downtimes(equipment_id, end_at)
CREATE INDEX IF NOT EXISTS ix_equipment_downtime_type_start ON equipment_downtimes(downtime_type, start_at)
CREATE UNIQUE INDEX IF NOT EXISTS uk_equipment_downtime_open ON equipment_downtimes(tenant_id, equipment_id) WHERE end_at IS NULL
CREATE INDEX IF NOT EXISTS idx_equipment_downtimes_tenant ON equipment_downtimes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_equipment_downtimes_uid ON equipment_downtimes(uid)

-- Indexes for 设备安装使用期
CREATE INDEX IF NOT EXISTS idx_equipment_installations_location_id ON equipment_installations(location_id)
CREATE INDEX IF NOT EXISTS ix_install_location ON equipment_installations(location_id, dismantled_at)
CREATE INDEX IF NOT EXISTS ix_install_period ON equipment_installations(equipment_id, installed_at, dismantled_at)
CREATE UNIQUE INDEX IF NOT EXISTS uk_install_active ON equipment_installations(tenant_id, equipment_id) WHERE dismantled_at IS NULL
CREATE INDEX IF NOT EXISTS idx_equipment_installations_tenant ON equipment_installations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_equipment_installations_uid ON equipment_installations(uid)

-- Indexes for 评估动作
CREATE INDEX IF NOT EXISTS idx_eval_action_result_status ON evaluation_actions(result_id, status)
CREATE INDEX IF NOT EXISTS idx_eval_action_supplier ON evaluation_actions(supplier_relation_id)
CREATE INDEX IF NOT EXISTS idx_eval_action_customer ON evaluation_actions(customer_relation_id)
CREATE INDEX IF NOT EXISTS idx_eval_action_item ON evaluation_actions(item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_actions_idempotency_key ON evaluation_actions(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS idx_evaluation_actions_tenant ON evaluation_actions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_actions_uid ON evaluation_actions(uid)

-- Indexes for 评估调整
CREATE INDEX IF NOT EXISTS idx_eval_adj_result_status ON evaluation_adjustments(result_id, status)
CREATE INDEX IF NOT EXISTS idx_eval_adj_indicator ON evaluation_adjustments(indicator_id)
CREATE INDEX IF NOT EXISTS idx_evaluation_adjustments_tenant ON evaluation_adjustments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_adjustments_uid ON evaluation_adjustments(uid)

-- Indexes for 评估指标
CREATE INDEX IF NOT EXISTS idx_eval_ind_template ON evaluation_indicators(template_id, sort_order)
CREATE INDEX IF NOT EXISTS idx_eval_ind_dimension ON evaluation_indicators(dimension)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_indicators_template_id_code ON evaluation_indicators(tenant_id, template_id, code)
CREATE INDEX IF NOT EXISTS idx_evaluation_indicators_tenant ON evaluation_indicators(tenant_id)

-- Indexes for 评估计划
CREATE INDEX IF NOT EXISTS idx_eval_plan_template ON evaluation_plans(template_id)
CREATE INDEX IF NOT EXISTS idx_eval_plan_period ON evaluation_plans(period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_eval_plan_status ON evaluation_plans(status)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_plans_code ON evaluation_plans(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_evaluation_plans_tenant ON evaluation_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_plans_uid ON evaluation_plans(uid)

-- Indexes for 评估对象
CREATE INDEX IF NOT EXISTS idx_eval_subject_plan_status ON evaluation_plan_subjects(plan_id, status)
CREATE INDEX IF NOT EXISTS idx_eval_subject_supplier ON evaluation_plan_subjects(supplier_relation_id)
CREATE INDEX IF NOT EXISTS idx_eval_subject_customer ON evaluation_plan_subjects(customer_relation_id)
CREATE INDEX IF NOT EXISTS idx_eval_subject_item ON evaluation_plan_subjects(item_id)
CREATE INDEX IF NOT EXISTS idx_evaluation_plan_subjects_tenant ON evaluation_plan_subjects(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_plan_subjects_uid ON evaluation_plan_subjects(uid)

-- Indexes for 评估结果
CREATE INDEX IF NOT EXISTS idx_eval_result_status ON evaluation_results(status)
CREATE INDEX IF NOT EXISTS idx_eval_result_grade ON evaluation_results(grade)
CREATE INDEX IF NOT EXISTS idx_evaluation_results_as_of ON evaluation_results(as_of)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_results_plan_subject_id ON evaluation_results(tenant_id, plan_subject_id)
CREATE INDEX IF NOT EXISTS idx_evaluation_results_tenant ON evaluation_results(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_results_uid ON evaluation_results(uid)

-- Indexes for 评估评分
CREATE INDEX IF NOT EXISTS idx_eval_score_subject ON evaluation_scores(plan_subject_id, indicator_id)
CREATE INDEX IF NOT EXISTS idx_eval_score_indicator ON evaluation_scores(indicator_id)
CREATE INDEX IF NOT EXISTS idx_evaluation_scores_tenant ON evaluation_scores(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_scores_uid ON evaluation_scores(uid)

-- Indexes for 评估模板
CREATE INDEX IF NOT EXISTS idx_eval_tpl_object_status ON evaluation_templates(object_type, status)
CREATE INDEX IF NOT EXISTS idx_eval_tpl_category ON evaluation_templates(category_id)
CREATE INDEX IF NOT EXISTS idx_evaluation_templates_code ON evaluation_templates(code)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_evaluation_templates_code ON evaluation_templates(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_evaluation_templates_tenant ON evaluation_templates(tenant_id)

-- Indexes for 排斥组
CREATE UNIQUE INDEX IF NOT EXISTS idx_exclusion_group_code ON exclusion_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_exclusion_groups_name ON exclusion_groups(name)
CREATE INDEX IF NOT EXISTS idx_exclusion_groups_tenant ON exclusion_groups(tenant_id)

-- Indexes for 现金预支
CREATE INDEX IF NOT EXISTS idx_expense_advances_employee_id ON expense_advances(employee_id)
CREATE INDEX IF NOT EXISTS idx_expense_advances_currency_id ON expense_advances(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_advance_no ON expense_advances(tenant_id, advance_no)
CREATE INDEX IF NOT EXISTS idx_expense_advance_employee_status ON expense_advances(employee_id, status)
CREATE INDEX IF NOT EXISTS idx_expense_advance_status ON expense_advances(status)
CREATE INDEX IF NOT EXISTS idx_expense_advance_org ON expense_advances(org_id)
CREATE INDEX IF NOT EXISTS idx_expense_advances_id ON expense_advances(id)
CREATE INDEX IF NOT EXISTS idx_expense_advances_tenant ON expense_advances(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_advances_uid ON expense_advances(uid)

-- Indexes for 预支核销
CREATE INDEX IF NOT EXISTS idx_expense_advance_applications_currency_id ON expense_advance_applications(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_advance_application ON expense_advance_applications(tenant_id, advance_id, claim_id)
CREATE INDEX IF NOT EXISTS idx_expense_advance_application_claim ON expense_advance_applications(claim_id)
CREATE INDEX IF NOT EXISTS idx_expense_advance_application_advance ON expense_advance_applications(advance_id)
CREATE INDEX IF NOT EXISTS idx_expense_advance_applications_id ON expense_advance_applications(id)
CREATE INDEX IF NOT EXISTS idx_expense_advance_applications_tenant ON expense_advance_applications(tenant_id)

-- Indexes for 费用预算
CREATE INDEX IF NOT EXISTS idx_expense_budgets_org_id ON expense_budgets(org_id)
CREATE INDEX IF NOT EXISTS idx_expense_budgets_project_id ON expense_budgets(project_id)
CREATE INDEX IF NOT EXISTS idx_expense_budgets_currency_id ON expense_budgets(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_budget_code ON expense_budgets(tenant_id, budget_code)
CREATE INDEX IF NOT EXISTS idx_expense_budget_status_period ON expense_budgets(status, period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_expense_budget_scope ON expense_budgets(budget_type, legal_entity_id, org_id, project_id, category_id)
CREATE INDEX IF NOT EXISTS idx_expense_budgets_id ON expense_budgets(id)
CREATE INDEX IF NOT EXISTS idx_expense_budgets_tenant ON expense_budgets(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_budgets_uid ON expense_budgets(uid)

-- Indexes for 公司卡流水
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_card_txn_ref ON expense_card_transactions(tenant_id, provider, transaction_ref)
CREATE INDEX IF NOT EXISTS idx_expense_card_txn_card_status ON expense_card_transactions(card_id, status)
CREATE INDEX IF NOT EXISTS idx_expense_card_txn_claim ON expense_card_transactions(matched_claim_id)
CREATE INDEX IF NOT EXISTS idx_expense_card_transactions_id ON expense_card_transactions(id)
CREATE INDEX IF NOT EXISTS idx_expense_card_transactions_tenant ON expense_card_transactions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_card_transactions_uid ON expense_card_transactions(uid)

-- Indexes for 费用类别
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_category_code ON expense_categories(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_expense_category_parent ON expense_categories(parent_id)
CREATE INDEX IF NOT EXISTS idx_expense_category_group ON expense_categories(category_group)
CREATE INDEX IF NOT EXISTS idx_expense_category_status ON expense_categories(status)
CREATE INDEX IF NOT EXISTS idx_expense_categories_name ON expense_categories(name)
CREATE INDEX IF NOT EXISTS idx_expense_categories_sort_order ON expense_categories(sort_order)
CREATE INDEX IF NOT EXISTS idx_expense_categories_tenant ON expense_categories(tenant_id)

-- Indexes for 费用报销单
CREATE INDEX IF NOT EXISTS idx_expense_claims_currency_id ON expense_claims(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_claim_no ON expense_claims(tenant_id, claim_no)
CREATE INDEX IF NOT EXISTS idx_expense_claim_requester_status ON expense_claims(requester_employee_id, status)
CREATE INDEX IF NOT EXISTS idx_expense_claim_status_submitted ON expense_claims(status, submitted_at)
CREATE INDEX IF NOT EXISTS idx_expense_claim_org ON expense_claims(org_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_provider_org ON expense_claims(provider_org_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_catalog_item ON expense_claims(catalog_item_id)
CREATE INDEX IF NOT EXISTS idx_expense_claims_id ON expense_claims(id)
CREATE INDEX IF NOT EXISTS idx_expense_claims_tenant ON expense_claims(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_claims_uid ON expense_claims(uid)

-- Indexes for 费用分摊
CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_org_id ON expense_claim_allocations(org_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_project_id ON expense_claim_allocations(project_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_project_task_id ON expense_claim_allocations(project_task_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_claim_allocation_seq ON expense_claim_allocations(tenant_id, line_id, seq)
CREATE INDEX IF NOT EXISTS idx_expense_claim_allocation_claim ON expense_claim_allocations(claim_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_allocation_line ON expense_claim_allocations(line_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_tenant ON expense_claim_allocations(tenant_id)

-- Indexes for 费用报销明细
CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_project_id ON expense_claim_lines(project_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_project_task_id ON expense_claim_lines(project_task_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_claim_line_no ON expense_claim_lines(tenant_id, claim_id, line_no)
CREATE INDEX IF NOT EXISTS idx_expense_claim_line_claim ON expense_claim_lines(claim_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_line_card_txn ON expense_claim_lines(corporate_card_transaction_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_line_category ON expense_claim_lines(expense_category_id)
CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_description ON expense_claim_lines(description)
CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_tenant ON expense_claim_lines(tenant_id)

-- Indexes for 合规发现
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_finding_idem ON expense_compliance_findings(tenant_id, claim_id, line_id, policy_rule_id, finding_code)
CREATE INDEX IF NOT EXISTS idx_expense_finding_claim_status ON expense_compliance_findings(claim_id, status)
CREATE INDEX IF NOT EXISTS idx_expense_finding_severity_status ON expense_compliance_findings(severity, status)
CREATE INDEX IF NOT EXISTS idx_expense_compliance_findings_message ON expense_compliance_findings(message)
CREATE INDEX IF NOT EXISTS idx_expense_compliance_findings_id ON expense_compliance_findings(id)
CREATE INDEX IF NOT EXISTS idx_expense_compliance_findings_tenant ON expense_compliance_findings(tenant_id)

-- Indexes for 公司卡
CREATE INDEX IF NOT EXISTS idx_expense_corporate_cards_currency_id ON expense_corporate_cards(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_corporate_card_ref ON expense_corporate_cards(tenant_id, card_ref)
CREATE INDEX IF NOT EXISTS idx_expense_card_holder ON expense_corporate_cards(cardholder_employee_id)
CREATE INDEX IF NOT EXISTS idx_expense_card_status ON expense_corporate_cards(status)
CREATE INDEX IF NOT EXISTS idx_expense_corporate_cards_id ON expense_corporate_cards(id)
CREATE INDEX IF NOT EXISTS idx_expense_corporate_cards_tenant ON expense_corporate_cards(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_corporate_cards_uid ON expense_corporate_cards(uid)

-- Indexes for 票据查验记录
CREATE INDEX IF NOT EXISTS idx_expense_document_verifications_currency_id ON expense_document_verifications(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_doc_verification_idem ON expense_document_verifications(tenant_id, attachment_id, verification_type, provider)
CREATE INDEX IF NOT EXISTS idx_expense_doc_verification_fingerprint ON expense_document_verifications(document_fingerprint, result)
CREATE INDEX IF NOT EXISTS idx_expense_document_verifications_id ON expense_document_verifications(id)
CREATE INDEX IF NOT EXISTS idx_expense_document_verifications_tenant ON expense_document_verifications(tenant_id)

-- Indexes for 报销付款
CREATE INDEX IF NOT EXISTS idx_expense_payments_currency_id ON expense_payments(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_payment_no ON expense_payments(tenant_id, payment_no)
CREATE INDEX IF NOT EXISTS idx_expense_payment_claim_payee ON expense_payments(claim_id, payee_type, status)
CREATE INDEX IF NOT EXISTS idx_expense_payment_status ON expense_payments(status)
CREATE INDEX IF NOT EXISTS idx_expense_payment_batch ON expense_payments(export_batch_no)
CREATE INDEX IF NOT EXISTS idx_expense_payment_provider_org ON expense_payments(provider_org_id)
CREATE INDEX IF NOT EXISTS idx_expense_payment_catalog_item ON expense_payments(catalog_item_id)
CREATE INDEX IF NOT EXISTS idx_expense_payments_id ON expense_payments(id)
CREATE INDEX IF NOT EXISTS idx_expense_payments_tenant ON expense_payments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_payments_uid ON expense_payments(uid)

-- Indexes for 费用政策
CREATE INDEX IF NOT EXISTS idx_expense_policies_org_id ON expense_policies(org_id)
CREATE INDEX IF NOT EXISTS idx_expense_policies_position_id ON expense_policies(position_id)
CREATE INDEX IF NOT EXISTS idx_expense_policies_currency_id ON expense_policies(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_policy_code ON expense_policies(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_expense_policy_status_effective ON expense_policies(status, effective_from)
CREATE INDEX IF NOT EXISTS idx_expense_policy_scope ON expense_policies(scope_type, scope_id)
CREATE INDEX IF NOT EXISTS idx_expense_policies_name ON expense_policies(name)
CREATE INDEX IF NOT EXISTS idx_expense_policies_tenant ON expense_policies(tenant_id)

-- Indexes for 费用政策规则
CREATE INDEX IF NOT EXISTS idx_expense_policy_rules_currency_id ON expense_policy_rules(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_policy_rule_code ON expense_policy_rules(tenant_id, policy_id, rule_code)
CREATE INDEX IF NOT EXISTS idx_expense_policy_rule_policy_status ON expense_policy_rules(policy_id, status)
CREATE INDEX IF NOT EXISTS idx_expense_policy_rule_category ON expense_policy_rules(expense_category_id)
CREATE INDEX IF NOT EXISTS idx_expense_policy_rules_priority ON expense_policy_rules(priority)
CREATE INDEX IF NOT EXISTS idx_expense_policy_rules_tenant ON expense_policy_rules(tenant_id)

-- Indexes for 事前申请
CREATE INDEX IF NOT EXISTS idx_expense_requests_currency_id ON expense_requests(currency_id)
CREATE INDEX IF NOT EXISTS idx_expense_requests_project_id ON expense_requests(project_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_request_no ON expense_requests(tenant_id, request_no)
CREATE INDEX IF NOT EXISTS idx_expense_request_requester_status ON expense_requests(requester_employee_id, status)
CREATE INDEX IF NOT EXISTS idx_expense_request_status_submitted ON expense_requests(status, submitted_at)
CREATE INDEX IF NOT EXISTS idx_expense_request_org ON expense_requests(org_id)
CREATE INDEX IF NOT EXISTS idx_expense_requests_id ON expense_requests(id)
CREATE INDEX IF NOT EXISTS idx_expense_requests_tenant ON expense_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_requests_uid ON expense_requests(uid)

-- Indexes for 外部价格源
CREATE UNIQUE INDEX IF NOT EXISTS idx_external_rate_source_code ON external_rate_sources(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_external_rate_source_calendar ON external_rate_sources(calendar_id)
CREATE INDEX IF NOT EXISTS idx_external_rate_sources_name ON external_rate_sources(name)
CREATE INDEX IF NOT EXISTS idx_external_rate_sources_tenant ON external_rate_sources(tenant_id)

-- Indexes for 外部人员
CREATE INDEX IF NOT EXISTS idx_external_workers_user_id ON external_workers(user_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_external_worker_no ON external_workers(tenant_id, external_worker_no)
CREATE INDEX IF NOT EXISTS idx_external_worker_supplier ON external_workers(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_external_worker_person ON external_workers(person_id)
CREATE INDEX IF NOT EXISTS idx_external_worker_engagement ON external_workers(engagement_id)
CREATE INDEX IF NOT EXISTS idx_external_worker_status ON external_workers(status)
CREATE INDEX IF NOT EXISTS idx_external_workers_start_date ON external_workers(start_date)
CREATE INDEX IF NOT EXISTS idx_external_workers_tenant ON external_workers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_external_workers_uid ON external_workers(uid)

-- Indexes for 外部人员资产领用
CREATE UNIQUE INDEX IF NOT EXISTS uq_ext_worker_asset_issue_no ON external_worker_assets(tenant_id, issue_no)
CREATE INDEX IF NOT EXISTS idx_ext_worker_asset_worker ON external_worker_assets(external_worker_id)
CREATE INDEX IF NOT EXISTS idx_ext_worker_asset_equipment ON external_worker_assets(equipment_id)
CREATE INDEX IF NOT EXISTS idx_ext_worker_asset_status ON external_worker_assets(status)
CREATE INDEX IF NOT EXISTS idx_ext_worker_asset_worker_status ON external_worker_assets(external_worker_id, status)
CREATE INDEX IF NOT EXISTS idx_external_worker_assets_tenant ON external_worker_assets(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_external_worker_assets_uid ON external_worker_assets(uid)

-- Indexes for 外部用工结算单
CREATE UNIQUE INDEX IF NOT EXISTS uq_ewi_supplier_invoice ON external_worker_invoices(tenant_id, supplier_party_id, invoice_no)
CREATE INDEX IF NOT EXISTS idx_ewi_supplier ON external_worker_invoices(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_ewi_engagement ON external_worker_invoices(engagement_id)
CREATE INDEX IF NOT EXISTS idx_ewi_match_status ON external_worker_invoices(match_status)
CREATE INDEX IF NOT EXISTS idx_ewi_payment_status ON external_worker_invoices(payment_status)
CREATE INDEX IF NOT EXISTS idx_ewi_period ON external_worker_invoices(period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_external_worker_invoices_tenant ON external_worker_invoices(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_external_worker_invoices_uid ON external_worker_invoices(uid)

-- Indexes for 外部派工单
CREATE INDEX IF NOT EXISTS idx_ext_work_order_engagement ON external_work_orders(engagement_id)
CREATE INDEX IF NOT EXISTS idx_ext_work_order_worker ON external_work_orders(external_worker_id)
CREATE INDEX IF NOT EXISTS idx_ext_work_order_rate_card ON external_work_orders(rate_card_id)
CREATE INDEX IF NOT EXISTS idx_ext_work_order_status ON external_work_orders(status)
CREATE INDEX IF NOT EXISTS idx_ext_work_order_worker_status ON external_work_orders(external_worker_id, status)
CREATE INDEX IF NOT EXISTS idx_external_work_orders_tenant ON external_work_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_external_work_orders_uid ON external_work_orders(uid)

-- Indexes for 因子目录
CREATE UNIQUE INDEX IF NOT EXISTS idx_factor_catalog_obj_field ON factor_catalogs(tenant_id, object_type, field_id)
CREATE INDEX IF NOT EXISTS idx_factor_catalog_source ON factor_catalogs(source_type)
CREATE INDEX IF NOT EXISTS idx_factor_catalog_price_rel ON factor_catalogs(is_price_relevant)
CREATE INDEX IF NOT EXISTS idx_factor_catalogs_tenant ON factor_catalogs(tenant_id)

-- Indexes for 过滤变体
CREATE INDEX IF NOT EXISTS idx_filter_variants_user_object ON filter_variants(user_id, object_type)
CREATE INDEX IF NOT EXISTS idx_filter_variants_shared ON filter_variants(is_shared, object_type)
CREATE INDEX IF NOT EXISTS idx_filter_variants_name ON filter_variants(name)
CREATE INDEX IF NOT EXISTS idx_filter_variants_tenant ON filter_variants(tenant_id)

-- Indexes for 运费结算单
CREATE INDEX IF NOT EXISTS idx_freight_orders_org_id ON freight_orders(org_id)
CREATE INDEX IF NOT EXISTS idx_freight_orders_currency_id ON freight_orders(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_freight_order_no ON freight_orders(tenant_id, freight_no)
CREATE INDEX IF NOT EXISTS idx_freight_order_org_status ON freight_orders(org_id, status)
CREATE INDEX IF NOT EXISTS idx_freight_order_delivery ON freight_orders(delivery_id)
CREATE INDEX IF NOT EXISTS idx_freight_order_carrier ON freight_orders(carrier_id)
CREATE INDEX IF NOT EXISTS idx_freight_orders_tenant ON freight_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_freight_orders_uid ON freight_orders(uid)

-- Indexes for 运费结算行
CREATE INDEX IF NOT EXISTS idx_freight_order_lines_freight_order_id ON freight_order_lines(freight_order_id)
CREATE INDEX IF NOT EXISTS idx_freight_order_lines_rate_record_id ON freight_order_lines(rate_record_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_freight_order_line_no ON freight_order_lines(tenant_id, freight_order_id, line_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_freight_order_line_match_key ON freight_order_lines(tenant_id, match_key)
CREATE INDEX IF NOT EXISTS idx_freight_order_lines_tenant ON freight_order_lines(tenant_id)

-- Indexes for 履约单
CREATE INDEX IF NOT EXISTS idx_fulfillment_orders_customer_account_id ON fulfillment_orders(customer_account_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_no ON fulfillment_orders(tenant_id, fulfillment_no)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_order ON fulfillment_orders(order_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_status ON fulfillment_orders(status)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_document_type ON fulfillment_orders(document_type_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_project ON fulfillment_orders(project_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_source ON fulfillment_orders(source_object_type, source_object_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_fulfillment_order_source_channel ON fulfillment_orders(tenant_id, source_object_type, source_object_id, execution_channel) WHERE source_object_type IS NOT NULL AND source_object_id IS NOT NULL AND execution_channel IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_fulfillment_orders_tenant ON fulfillment_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_fulfillment_orders_uid ON fulfillment_orders(uid)

-- Indexes for 履约行
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_lines_fulfillment_order_id ON fulfillment_order_lines(fulfillment_order_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_lines_item_id ON fulfillment_order_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_lines_uom_id ON fulfillment_order_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_fulfillment_order_line_no ON fulfillment_order_lines(tenant_id, fulfillment_order_id, fulfillment_line_no)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_order_line ON fulfillment_order_lines(order_line_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_source ON fulfillment_order_lines(source_line_object_type, source_line_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_status ON fulfillment_order_lines(status)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_location ON fulfillment_order_lines(location_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_shipment ON fulfillment_order_lines(shipment_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_parent ON fulfillment_order_lines(parent_line_id)
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_line_schedule ON fulfillment_order_lines(schedule_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_fulfillment_order_line_decision ON fulfillment_order_lines(tenant_id, schedule_line_id, decision_key) WHERE schedule_line_id IS NOT NULL AND decision_key IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_fulfillment_order_lines_tenant ON fulfillment_order_lines(tenant_id)

-- Indexes for 提货单
CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickups_order ON fulfillment_pickups(tenant_id, fulfillment_order_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickups_code ON fulfillment_pickups(tenant_id, pickup_code)
CREATE INDEX IF NOT EXISTS idx_fulfillment_pickups_expiry ON fulfillment_pickups(status, pickup_expires_at)
CREATE INDEX IF NOT EXISTS idx_fulfillment_pickups_tenant ON fulfillment_pickups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_fulfillment_pickups_uid ON fulfillment_pickups(uid)

-- Indexes for 提货核销明细
CREATE INDEX IF NOT EXISTS idx_fulfillment_pickup_lines_fulfillment_pickup_id ON fulfillment_pickup_lines(fulfillment_pickup_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickup_lines_seq ON fulfillment_pickup_lines(tenant_id, fulfillment_pickup_id, fulfillment_line_id, seq)
CREATE UNIQUE INDEX IF NOT EXISTS uq_fulfillment_pickup_lines_idem ON fulfillment_pickup_lines(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS idx_fulfillment_pickup_lines_picked_at ON fulfillment_pickup_lines(picked_at)
CREATE INDEX IF NOT EXISTS idx_fulfillment_pickup_lines_tenant ON fulfillment_pickup_lines(tenant_id)

-- Indexes for 履约路由规则
CREATE INDEX IF NOT EXISTS idx_fulfillment_routing_lookup ON fulfillment_routing_rules(enabled, priority)
CREATE INDEX IF NOT EXISTS idx_fulfillment_routing_workflow ON fulfillment_routing_rules(workflow_key)
CREATE INDEX IF NOT EXISTS idx_fulfillment_routing_rules_tenant ON fulfillment_routing_rules(tenant_id)

-- Indexes for 履约来源配置
CREATE UNIQUE INDEX IF NOT EXISTS uidx_fulfillment_source_profile_key ON fulfillment_source_profiles(tenant_id, profile_key)
CREATE INDEX IF NOT EXISTS idx_fulfillment_source_profile_type ON fulfillment_source_profiles(source_object_type, enabled)
CREATE INDEX IF NOT EXISTS idx_fulfillment_source_profiles_tenant ON fulfillment_source_profiles(tenant_id)

-- Indexes for Gig 承接
CREATE UNIQUE INDEX IF NOT EXISTS uq_gig_assignment_no ON gig_assignments(tenant_id, assignment_no)
CREATE INDEX IF NOT EXISTS idx_gig_assignment_opportunity_status ON gig_assignments(opportunity_id, status)
CREATE INDEX IF NOT EXISTS idx_gig_assignment_assignee ON gig_assignments(assignee_party_id)
CREATE INDEX IF NOT EXISTS idx_gig_assignment_pair ON gig_assignments(opportunity_id, assignee_party_id)
CREATE INDEX IF NOT EXISTS idx_gig_assignments_tenant ON gig_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_gig_assignments_uid ON gig_assignments(uid)

-- Indexes for 外派主记录
CREATE INDEX IF NOT EXISTS idx_global_assignment_person_status ON global_assignments(person_id, status)
CREATE INDEX IF NOT EXISTS idx_global_assignment_person ON global_assignments(person_id)
CREATE INDEX IF NOT EXISTS idx_global_assignment_status ON global_assignments(status)
CREATE INDEX IF NOT EXISTS idx_global_assignment_host_le ON global_assignments(host_legal_entity_id)
CREATE INDEX IF NOT EXISTS idx_global_assignment_start ON global_assignments(start_date)
CREATE INDEX IF NOT EXISTS idx_global_assignments_tenant ON global_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_global_assignments_uid ON global_assignments(uid)

-- Indexes for 目标
CREATE UNIQUE INDEX IF NOT EXISTS ux_goal_no ON goals(tenant_id, goal_no)
CREATE INDEX IF NOT EXISTS idx_goal_owner_period ON goals(owner_type, owner_id, period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_goal_parent ON goals(parent_goal_id)
CREATE INDEX IF NOT EXISTS idx_goal_org_status ON goals(org_id, status)
CREATE INDEX IF NOT EXISTS idx_goal_source ON goals(source_goal_id)
CREATE INDEX IF NOT EXISTS idx_goals_tenant ON goals(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_goals_uid ON goals(uid)

-- Indexes for GR/IR 期间暂估明细
CREATE UNIQUE INDEX IF NOT EXISTS uq_grir_accrual_lines_key ON grir_accrual_lines(tenant_id, run_id, line_no)
CREATE INDEX IF NOT EXISTS idx_grir_accrual_line_run ON grir_accrual_lines(run_id)
CREATE INDEX IF NOT EXISTS idx_grir_accrual_line_reversed_by ON grir_accrual_lines(reversed_by_line_id)
CREATE INDEX IF NOT EXISTS idx_grir_accrual_lines_tenant ON grir_accrual_lines(tenant_id)

-- Indexes for GR/IR 期间暂估批次
CREATE INDEX IF NOT EXISTS idx_grir_accrual_runs_org_id ON grir_accrual_runs(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_grir_accrual_run_no ON grir_accrual_runs(tenant_id, run_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_grir_accrual_run_period ON grir_accrual_runs(tenant_id, period_code, org_id, currency_code)
CREATE INDEX IF NOT EXISTS idx_grir_accrual_run_status ON grir_accrual_runs(status)
CREATE INDEX IF NOT EXISTS idx_grir_accrual_runs_tenant ON grir_accrual_runs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_grir_accrual_runs_uid ON grir_accrual_runs(uid)

-- Indexes for 用户组数据权限
CREATE UNIQUE INDEX IF NOT EXISTS idx_group_data_perm_unique ON group_data_permissions(tenant_id, group_id, resource_type, resource_id)
CREATE INDEX IF NOT EXISTS idx_group_data_perm_group ON group_data_permissions(group_id)
CREATE INDEX IF NOT EXISTS idx_group_data_permissions_tenant ON group_data_permissions(tenant_id)

-- Indexes for 包装容器
CREATE INDEX IF NOT EXISTS idx_handling_units_org_id ON handling_units(org_id)
CREATE INDEX IF NOT EXISTS idx_handling_units_container_type_id ON handling_units(container_type_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_hu_no ON handling_units(tenant_id, org_id, hu_no)
CREATE INDEX IF NOT EXISTS idx_hu_parent ON handling_units(parent_hu_id)
CREATE INDEX IF NOT EXISTS idx_hu_root ON handling_units(root_hu_id)
CREATE INDEX IF NOT EXISTS idx_hu_location ON handling_units(location_id)
CREATE INDEX IF NOT EXISTS idx_hu_status ON handling_units(status)
CREATE INDEX IF NOT EXISTS idx_handling_units_id ON handling_units(id)
CREATE INDEX IF NOT EXISTS idx_handling_units_tenant ON handling_units(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_handling_units_uid ON handling_units(uid)

-- Indexes for 包装容器内容
CREATE INDEX IF NOT EXISTS idx_handling_unit_items_item_id ON handling_unit_items(item_id)
CREATE INDEX IF NOT EXISTS idx_handling_unit_items_batch_id ON handling_unit_items(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_hu_serial ON handling_unit_items(tenant_id, hu_id, serial_id) WHERE serial_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_hu_item_delivery_line ON handling_unit_items(delivery_line_id) WHERE delivery_line_id IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_serial_in_hu ON handling_unit_items(tenant_id, serial_id) WHERE serial_id IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_hu_child ON handling_unit_items(tenant_id, hu_id, child_hu_id) WHERE child_hu_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_hu_item_item ON handling_unit_items(item_id, batch_id)
CREATE INDEX IF NOT EXISTS idx_handling_unit_items_id ON handling_unit_items(id)
CREATE INDEX IF NOT EXISTS idx_handling_unit_items_tenant ON handling_unit_items(tenant_id)

-- Indexes for 包装容器事件
CREATE INDEX IF NOT EXISTS idx_hu_tx_hu_at ON hu_transactions(hu_id, txn_at)
CREATE INDEX IF NOT EXISTS idx_hu_tx_serial_at ON hu_transactions(serial_id, txn_at)
CREATE INDEX IF NOT EXISTS idx_hu_tx_doc ON hu_transactions(doc_type, doc_id)
CREATE INDEX IF NOT EXISTS idx_hu_transactions_id ON hu_transactions(id)
CREATE INDEX IF NOT EXISTS idx_hu_transactions_tenant ON hu_transactions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_hu_transactions_uid ON hu_transactions(uid)

-- Indexes for 导入暂存行
CREATE UNIQUE INDEX IF NOT EXISTS uq_import_staging_row ON import_staging_rows(tenant_id, batch_no, object_type, row_no)
CREATE INDEX IF NOT EXISTS idx_import_staging_batch ON import_staging_rows(batch_no, status)
CREATE INDEX IF NOT EXISTS idx_import_staging_rows_tenant ON import_staging_rows(tenant_id)

-- Indexes for 国际贸易术语
CREATE UNIQUE INDEX IF NOT EXISTS idx_incoterm_code_edition ON incoterms(code, edition)
CREATE INDEX IF NOT EXISTS idx_incoterms_name ON incoterms(name)

-- Indexes for 检验单
CREATE INDEX IF NOT EXISTS idx_inspections_org_id ON inspections(org_id)
CREATE INDEX IF NOT EXISTS idx_inspections_uom_id ON inspections(uom_id)
CREATE INDEX IF NOT EXISTS idx_inspections_equipment_id ON inspections(equipment_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_no ON inspections(tenant_id, inspection_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_source_key ON inspections(tenant_id, source_key)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_active_scope ON inspections(tenant_id, active_scope_key)
CREATE INDEX IF NOT EXISTS idx_inspection_org_status ON inspections(org_id, status)
CREATE INDEX IF NOT EXISTS idx_inspection_batch ON inspections(batch_id)
CREATE INDEX IF NOT EXISTS idx_inspection_serial ON inspections(serial_id)
CREATE INDEX IF NOT EXISTS idx_inspection_item ON inspections(item_id)
CREATE INDEX IF NOT EXISTS idx_inspection_plan ON inspections(plan_id)
CREATE INDEX IF NOT EXISTS idx_inspections_tenant ON inspections(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inspections_uid ON inspections(uid)

-- Indexes for 检验项
CREATE INDEX IF NOT EXISTS idx_inspection_characteristics_uom_id ON inspection_characteristics(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_characteristic_code ON inspection_characteristics(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_inspection_characteristic_status ON inspection_characteristics(status)
CREATE INDEX IF NOT EXISTS idx_inspection_characteristic_data_type ON inspection_characteristics(data_type)
CREATE INDEX IF NOT EXISTS idx_inspection_characteristics_name ON inspection_characteristics(name)
CREATE INDEX IF NOT EXISTS idx_inspection_characteristics_tenant ON inspection_characteristics(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inspection_characteristics_uid ON inspection_characteristics(uid)

-- Indexes for 检验行
CREATE INDEX IF NOT EXISTS idx_inspection_lines_inspection_id ON inspection_lines(inspection_id)
CREATE INDEX IF NOT EXISTS idx_inspection_lines_uom_id ON inspection_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_line_sample_characteristic ON inspection_lines(tenant_id, inspection_id, sample_no, characteristic_id)
CREATE INDEX IF NOT EXISTS idx_inspection_line_characteristic ON inspection_lines(characteristic_id)
CREATE INDEX IF NOT EXISTS idx_inspection_lines_tenant ON inspection_lines(tenant_id)

-- Indexes for 检验计划
CREATE INDEX IF NOT EXISTS idx_inspection_plans_org_id ON inspection_plans(org_id)
CREATE INDEX IF NOT EXISTS idx_inspection_plans_item_id ON inspection_plans(item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_plan_no ON inspection_plans(tenant_id, plan_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_plan_approved_scope ON inspection_plans(tenant_id, approved_scope_key)
CREATE INDEX IF NOT EXISTS idx_inspection_plan_org_item_status ON inspection_plans(org_id, item_id, status)
CREATE INDEX IF NOT EXISTS idx_inspection_plan_org_category_status ON inspection_plans(org_id, item_category_id, status)
CREATE INDEX IF NOT EXISTS ix_inspection_plans_equipment ON inspection_plans(equipment_id)
CREATE INDEX IF NOT EXISTS ix_inspection_plans_instrument ON inspection_plans(instrument_id)
CREATE INDEX IF NOT EXISTS idx_inspection_plans_tenant ON inspection_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inspection_plans_uid ON inspection_plans(uid)

-- Indexes for 检验计划行
CREATE INDEX IF NOT EXISTS idx_inspection_plan_lines_uom_id ON inspection_plan_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_plan_line_no ON inspection_plan_lines(tenant_id, plan_id, line_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inspection_plan_line_characteristic ON inspection_plan_lines(tenant_id, plan_id, characteristic_id)
CREATE INDEX IF NOT EXISTS idx_inspection_plan_line_characteristic ON inspection_plan_lines(characteristic_id)
CREATE INDEX IF NOT EXISTS idx_inspection_plan_line_definition_op ON inspection_plan_lines(work_definition_id, operation_id)
CREATE INDEX IF NOT EXISTS idx_inspection_plan_lines_tenant ON inspection_plan_lines(tenant_id)

-- Indexes for 集成连接
CREATE UNIQUE INDEX IF NOT EXISTS uq_integration_connection_code ON integration_connection(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_integration_connection_channel ON integration_connection(channel_type, enabled)
CREATE UNIQUE INDEX IF NOT EXISTS uq_integration_connection_peer ON integration_connection(tenant_id, peer_instance_code) WHERE peer_instance_code IS NOT NULL AND enabled = 1
CREATE INDEX IF NOT EXISTS idx_integration_connection_updated_at ON integration_connection(updated_at)
CREATE INDEX IF NOT EXISTS idx_integration_connection_tenant ON integration_connection(tenant_id)

-- Indexes for 内部机会
CREATE UNIQUE INDEX IF NOT EXISTS uq_internal_opportunity_no ON internal_opportunities(tenant_id, opportunity_no)
CREATE INDEX IF NOT EXISTS idx_internal_opportunity_owner ON internal_opportunities(owner_party_id)
CREATE INDEX IF NOT EXISTS idx_internal_opportunity_type ON internal_opportunities(opportunity_type)
CREATE INDEX IF NOT EXISTS idx_internal_opportunity_status ON internal_opportunities(status)
CREATE INDEX IF NOT EXISTS idx_internal_opportunities_title ON internal_opportunities(title)
CREATE INDEX IF NOT EXISTS idx_internal_opportunities_tenant ON internal_opportunities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_internal_opportunities_uid ON internal_opportunities(uid)

-- Indexes for 面试
CREATE UNIQUE INDEX IF NOT EXISTS ux_interview_application_round ON interviews(tenant_id, application_id, round_no)
CREATE INDEX IF NOT EXISTS idx_interview_scheduled_start ON interviews(scheduled_start)
CREATE INDEX IF NOT EXISTS idx_interviews_tenant ON interviews(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_interviews_uid ON interviews(uid)

-- Indexes for 面试官参与
CREATE INDEX IF NOT EXISTS idx_interview_participants_interview_id ON interview_participants(interview_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_interview_participant ON interview_participants(tenant_id, interview_id, interviewer_id)
CREATE INDEX IF NOT EXISTS idx_interview_participants_id ON interview_participants(id)
CREATE INDEX IF NOT EXISTS idx_interview_participants_tenant ON interview_participants(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_interview_participants_uid ON interview_participants(uid)

-- Indexes for 库存调整单
CREATE INDEX IF NOT EXISTS idx_inventory_adjustments_org_id ON inventory_adjustments(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustments_location_id ON inventory_adjustments(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_adj_no ON inventory_adjustments(tenant_id, adjustment_no)
CREATE INDEX IF NOT EXISTS idx_inv_adj_org_status ON inventory_adjustments(org_id, status)
CREATE INDEX IF NOT EXISTS idx_inv_adj_source_count ON inventory_adjustments(source_count_id)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustments_posting_date ON inventory_adjustments(posting_date)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustments_tenant ON inventory_adjustments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_adjustments_uid ON inventory_adjustments(uid)

-- Indexes for 库存调整行
CREATE INDEX IF NOT EXISTS idx_inventory_adjustment_lines_item_id ON inventory_adjustment_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustment_lines_location_id ON inventory_adjustment_lines(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustment_lines_batch_id ON inventory_adjustment_lines(batch_id)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustment_lines_uom_id ON inventory_adjustment_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_inventory_adjustment_lines_tenant ON inventory_adjustment_lines(tenant_id)

-- Indexes for 库存分配规则
CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rule_scope ON inventory_allocation_rules(channel, scope_level, scope_id)
CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rule_location_group ON inventory_allocation_rules(location_group_id) WHERE location_group_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rules_priority ON inventory_allocation_rules(priority)
CREATE INDEX IF NOT EXISTS idx_inventory_allocation_rules_tenant ON inventory_allocation_rules(tenant_id)

-- Indexes for 库存余额
CREATE INDEX IF NOT EXISTS idx_inventory_balances_org_id ON inventory_balances(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_balances_location_id ON inventory_balances(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_balances_item_id ON inventory_balances(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_balances_batch_id ON inventory_balances(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_balance_segment ON inventory_balances(tenant_id, org_id, location_id, item_id, batch_id, stock_status, stock_segment_type, project_id, project_task_id, sales_order_line_id, owner_party_id, custodian_party_id)
CREATE INDEX IF NOT EXISTS idx_inv_balance_org_item ON inventory_balances(org_id, item_id, stock_status)
CREATE INDEX IF NOT EXISTS idx_inv_balance_custodian ON inventory_balances(stock_segment_type, custodian_party_id)
CREATE INDEX IF NOT EXISTS idx_inventory_balances_updated_at ON inventory_balances(updated_at)
CREATE INDEX IF NOT EXISTS idx_inventory_balances_tenant ON inventory_balances(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_balances_uid ON inventory_balances(uid)

-- Indexes for 库存盘点单
CREATE INDEX IF NOT EXISTS idx_inventory_counts_org_id ON inventory_counts(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_counts_location_id ON inventory_counts(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_count_no ON inventory_counts(tenant_id, count_no)
CREATE INDEX IF NOT EXISTS idx_inv_count_org_status ON inventory_counts(org_id, status)
CREATE INDEX IF NOT EXISTS idx_inv_count_block ON inventory_counts(org_id, location_id, status, posting_block)
CREATE INDEX IF NOT EXISTS idx_inventory_counts_tenant ON inventory_counts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_counts_uid ON inventory_counts(uid)

-- Indexes for 库存盘点行
CREATE INDEX IF NOT EXISTS idx_inventory_count_lines_item_id ON inventory_count_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_count_lines_location_id ON inventory_count_lines(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_count_lines_batch_id ON inventory_count_lines(batch_id)
CREATE INDEX IF NOT EXISTS idx_inventory_count_lines_uom_id ON inventory_count_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_inventory_count_lines_tenant ON inventory_count_lines(tenant_id)

-- Indexes for 领料出库单
CREATE INDEX IF NOT EXISTS idx_inventory_issues_org_id ON inventory_issues(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_issues_location_id ON inventory_issues(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_inventory_issue_no ON inventory_issues(tenant_id, issue_no)
CREATE UNIQUE INDEX IF NOT EXISTS uk_inventory_issue_source ON inventory_issues(tenant_id, source_doc_type, source_doc_id)
CREATE INDEX IF NOT EXISTS idx_inventory_issue_status ON inventory_issues(status)
CREATE INDEX IF NOT EXISTS idx_inventory_issues_issue_date ON inventory_issues(issue_date)
CREATE INDEX IF NOT EXISTS idx_inventory_issues_tenant ON inventory_issues(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_issues_uid ON inventory_issues(uid)

-- Indexes for 领料出库行
CREATE INDEX IF NOT EXISTS idx_inventory_issue_lines_item_id ON inventory_issue_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_issue_lines_uom_id ON inventory_issue_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_inventory_issue_lines_batch_id ON inventory_issue_lines(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_inventory_issue_line ON inventory_issue_lines(tenant_id, inventory_issue_id, line_no)
CREATE INDEX IF NOT EXISTS idx_inventory_issue_line_issue ON inventory_issue_lines(inventory_issue_id)
CREATE INDEX IF NOT EXISTS idx_inventory_issue_line_wo_operation ON inventory_issue_lines(work_order_operation_id)
CREATE INDEX IF NOT EXISTS idx_inventory_issue_lines_tenant ON inventory_issue_lines(tenant_id)

-- Indexes for 库存锁定
CREATE INDEX IF NOT EXISTS idx_inventory_locks_lock_code_id ON inventory_locks(lock_code_id)
CREATE INDEX IF NOT EXISTS idx_inventory_locks_org_id ON inventory_locks(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_locks_item_id ON inventory_locks(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_locks_batch_id ON inventory_locks(batch_id)
CREATE INDEX IF NOT EXISTS idx_inventory_locks_location_id ON inventory_locks(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_lock_item ON inventory_locks(org_id, item_id, status)
CREATE INDEX IF NOT EXISTS idx_inventory_lock_batch ON inventory_locks(batch_id, status)
CREATE INDEX IF NOT EXISTS idx_inventory_lock_location ON inventory_locks(location_id, status)
CREATE INDEX IF NOT EXISTS idx_inventory_lock_hu ON inventory_locks(hu_id, status)
CREATE INDEX IF NOT EXISTS idx_inventory_locks_tenant ON inventory_locks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_locks_uid ON inventory_locks(uid)

-- Indexes for 库存策略配置
CREATE INDEX IF NOT EXISTS idx_inventory_policies_location_id ON inventory_policies(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_policies_item_id ON inventory_policies(item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_policy_name ON inventory_policies(tenant_id, policy_name)
CREATE INDEX IF NOT EXISTS idx_ip_scope ON inventory_policies(channel, item_id, category_id, location_id, location_group_id)
CREATE INDEX IF NOT EXISTS idx_ip_enabled_valid ON inventory_policies(is_enabled, valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_ip_priority ON inventory_policies(priority, id)
CREATE INDEX IF NOT EXISTS idx_inventory_policies_tenant ON inventory_policies(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_policies_uid ON inventory_policies(uid)

-- Indexes for 库存配额台账
CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_quota_ledger_seq ON inventory_quota_ledger(tenant_id, rule_id, seq)
CREATE INDEX IF NOT EXISTS idx_inventory_quota_ledger_schedule ON inventory_quota_ledger(rule_id, schedule_id)
CREATE INDEX IF NOT EXISTS idx_inventory_quota_ledger_tenant ON inventory_quota_ledger(tenant_id)

-- Indexes for 库存预留
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_org_id ON inventory_reservations(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_item_id ON inventory_reservations(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_uom_id ON inventory_reservations(uom_id)
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_location_id ON inventory_reservations(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_batch_id ON inventory_reservations(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_reservation_key ON inventory_reservations(tenant_id, reservation_key)
CREATE INDEX IF NOT EXISTS idx_reservation_demand ON inventory_reservations(demand_object_type, demand_object_id, demand_line_id)
CREATE INDEX IF NOT EXISTS idx_reservation_segment ON inventory_reservations(org_id, item_id, stock_segment_type, project_task_id, sales_order_line_id, owner_party_id, status)
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_created_at ON inventory_reservations(created_at)
CREATE INDEX IF NOT EXISTS idx_inventory_reservations_tenant ON inventory_reservations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_reservations_uid ON inventory_reservations(uid)

-- Indexes for 库存事务
CREATE INDEX IF NOT EXISTS idx_inventory_transactions_org_id ON inventory_transactions(org_id)
CREATE INDEX IF NOT EXISTS idx_inventory_transactions_location_id ON inventory_transactions(location_id)
CREATE INDEX IF NOT EXISTS idx_inventory_transactions_item_id ON inventory_transactions(item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_transactions_uom_id ON inventory_transactions(uom_id)
CREATE INDEX IF NOT EXISTS idx_inventory_transactions_batch_id ON inventory_transactions(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_tx_source_line ON inventory_transactions(tenant_id, source_event_key, source_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_tx_reversal ON inventory_transactions(tenant_id, reversal_of_transaction_id)
CREATE INDEX IF NOT EXISTS idx_inv_tx_org_item_date ON inventory_transactions(org_id, item_id, transaction_date)
CREATE INDEX IF NOT EXISTS idx_inv_tx_segment ON inventory_transactions(org_id, item_id, stock_segment_type, project_task_id, sales_order_line_id, owner_party_id)
CREATE INDEX IF NOT EXISTS idx_inv_tx_source_doc ON inventory_transactions(source_doc_type, source_doc_id)
CREATE INDEX IF NOT EXISTS idx_inv_tx_location ON inventory_transactions(org_id, location_id, item_id)
CREATE INDEX IF NOT EXISTS idx_inventory_transactions_tenant ON inventory_transactions(tenant_id)

-- Indexes for 物料
CREATE INDEX IF NOT EXISTS idx_items_storage_condition_id ON items(storage_condition_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_item_code ON items(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_item_group ON items(item_group_id)
CREATE INDEX IF NOT EXISTS idx_item_type ON items(item_type)
CREATE INDEX IF NOT EXISTS idx_item_status ON items(status)
CREATE INDEX IF NOT EXISTS idx_item_base_uom ON items(base_uom)
CREATE INDEX IF NOT EXISTS idx_item_sales_uom ON items(sales_uom)
CREATE INDEX IF NOT EXISTS idx_item_tax_classification ON items(tax_classification_id)
CREATE INDEX IF NOT EXISTS idx_item_style_code ON items(style_code)
CREATE INDEX IF NOT EXISTS idx_items_name ON items(name)
CREATE INDEX IF NOT EXISTS idx_items_tenant ON items(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_items_uid ON items(uid)

-- Indexes for 物料分层参数值
CREATE INDEX IF NOT EXISTS idx_item_attribute_values_item_id ON item_attribute_values(item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_item_attr_l0 ON item_attribute_values(item_id, attr_code) WHERE org_id IS NULL
CREATE UNIQUE INDEX IF NOT EXISTS uidx_item_attr_l2 ON item_attribute_values(item_id, attr_code, org_id) WHERE org_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_item_attr_org ON item_attribute_values(org_id)

-- Indexes for 商品条码
CREATE INDEX IF NOT EXISTS idx_item_barcodes_location_id ON item_barcodes(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_item_barcode_global ON item_barcodes(tenant_id, barcode) WHERE location_id IS NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_item_barcode_store ON item_barcodes(tenant_id, location_id, barcode) WHERE location_id IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_item_barcode_primary ON item_barcodes(tenant_id, item_id) WHERE is_primary = 1
CREATE INDEX IF NOT EXISTS idx_item_barcode_uom ON item_barcodes(uom_id)
CREATE INDEX IF NOT EXISTS idx_item_barcodes_id ON item_barcodes(id)
CREATE INDEX IF NOT EXISTS idx_item_barcodes_tenant ON item_barcodes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_barcodes_uid ON item_barcodes(uid)

-- Indexes for 物料组
CREATE UNIQUE INDEX IF NOT EXISTS idx_item_group_code ON item_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_item_group_parent ON item_groups(parent_id)
CREATE INDEX IF NOT EXISTS idx_item_group_status ON item_groups(status)
CREATE INDEX IF NOT EXISTS idx_item_group_supplier_category ON item_groups(supplier_category_id)
CREATE INDEX IF NOT EXISTS idx_item_groups_name ON item_groups(name)
CREATE INDEX IF NOT EXISTS idx_item_groups_tenant ON item_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_groups_uid ON item_groups(uid)

-- Indexes for 物料组属性模板
CREATE INDEX IF NOT EXISTS idx_item_group_attributes_item_group_id ON item_group_attributes(item_group_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_item_group_attribute ON item_group_attributes(tenant_id, item_group_id, attribute_code, origin, source_package_code)
CREATE INDEX IF NOT EXISTS idx_item_group_attribute_code ON item_group_attributes(attribute_code)
CREATE INDEX IF NOT EXISTS idx_item_group_attributes_display_order ON item_group_attributes(display_order)
CREATE INDEX IF NOT EXISTS idx_item_group_attributes_tenant ON item_group_attributes(tenant_id)

-- Indexes for 商品门店可售
CREATE INDEX IF NOT EXISTS idx_item_listings_location_id ON item_listings(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_item_listing_scope ON item_listings(tenant_id, item_id, location_id)
CREATE INDEX IF NOT EXISTS idx_item_listing_location_status ON item_listings(location_id, status)
CREATE INDEX IF NOT EXISTS idx_item_listing_item ON item_listings(item_id)
CREATE INDEX IF NOT EXISTS idx_item_listings_id ON item_listings(id)
CREATE INDEX IF NOT EXISTS idx_item_listings_tenant ON item_listings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_listings_uid ON item_listings(uid)

-- Indexes for 物料结构
CREATE INDEX IF NOT EXISTS idx_item_structures_item_id ON item_structures(item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_item_structure_version ON item_structures(tenant_id, item_id, usage, alternative_no, revision)
CREATE INDEX IF NOT EXISTS idx_item_structure_item_status ON item_structures(item_id, usage, status)
CREATE INDEX IF NOT EXISTS idx_item_structures_tenant ON item_structures(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_structures_uid ON item_structures(uid)

-- Indexes for 模型特征声明
CREATE UNIQUE INDEX IF NOT EXISTS uidx_item_structure_attribute_code ON item_structure_attributes(tenant_id, structure_id, attribute_code)
CREATE INDEX IF NOT EXISTS idx_item_structure_attribute_ref ON item_structure_attributes(attribute_code)
CREATE INDEX IF NOT EXISTS idx_item_structure_attributes_seq ON item_structure_attributes(seq)
CREATE INDEX IF NOT EXISTS idx_item_structure_attributes_tenant ON item_structure_attributes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_structure_attributes_uid ON item_structure_attributes(uid)

-- Indexes for 物料结构行
CREATE UNIQUE INDEX IF NOT EXISTS uidx_item_structure_line_no ON item_structure_lines(tenant_id, structure_id, line_no)
CREATE INDEX IF NOT EXISTS idx_item_structure_line_component ON item_structure_lines(component_item_id)
CREATE INDEX IF NOT EXISTS idx_item_structure_lines_tenant ON item_structure_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_structure_lines_uid ON item_structure_lines(uid)

-- Indexes for 物料结构行生效性
CREATE INDEX IF NOT EXISTS idx_item_structure_line_effectivity_range ON item_structure_line_effectivities(line_id, effectivity_type, range_from)
CREATE INDEX IF NOT EXISTS idx_item_structure_line_effectivities_seq ON item_structure_line_effectivities(seq)
CREATE INDEX IF NOT EXISTS idx_item_structure_line_effectivities_tenant ON item_structure_line_effectivities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_structure_line_effectivities_uid ON item_structure_line_effectivities(uid)

-- Indexes for 物料单位换算
CREATE UNIQUE INDEX IF NOT EXISTS idx_item_uom_conv_unique ON item_uom_conversions(tenant_id, item_id, uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_item_uom_conv_level_unique ON item_uom_conversions(tenant_id, item_id, level_no)
CREATE INDEX IF NOT EXISTS idx_item_uom_conv_item ON item_uom_conversions(item_id)
CREATE INDEX IF NOT EXISTS idx_item_uom_conv_uom ON item_uom_conversions(uom_id)
CREATE INDEX IF NOT EXISTS idx_item_uom_conversions_tenant ON item_uom_conversions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_item_uom_conversions_uid ON item_uom_conversions(uid)

-- Indexes for 物料外部标识
CREATE UNIQUE INDEX IF NOT EXISTS idx_item_xref_unique ON item_xrefs(tenant_id, item_id, partner_type, partner_id)
CREATE INDEX IF NOT EXISTS idx_item_xref_item ON item_xrefs(item_id)
CREATE INDEX IF NOT EXISTS idx_item_xref_partner ON item_xrefs(partner_type, partner_id)
CREATE INDEX IF NOT EXISTS idx_item_xref_part_no ON item_xrefs(part_no)
CREATE INDEX IF NOT EXISTS idx_item_xrefs_tenant ON item_xrefs(tenant_id)

-- Indexes for 求职申请
CREATE INDEX IF NOT EXISTS idx_job_applications_candidate_id ON job_applications(candidate_id)
CREATE INDEX IF NOT EXISTS idx_job_applications_position_id ON job_applications(position_id)
CREATE INDEX IF NOT EXISTS idx_job_application_active ON job_applications(candidate_id, requisition_id, stage)
CREATE INDEX IF NOT EXISTS idx_job_application_stage ON job_applications(stage)
CREATE UNIQUE INDEX IF NOT EXISTS ux_job_application_attempt ON job_applications(tenant_id, candidate_id, requisition_id, attempt_no)
CREATE INDEX IF NOT EXISTS idx_job_application_batch ON job_applications(batch_code)
CREATE INDEX IF NOT EXISTS idx_job_applications_applied_at ON job_applications(applied_at)
CREATE INDEX IF NOT EXISTS idx_job_applications_tenant ON job_applications(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_job_applications_uid ON job_applications(uid)

-- Indexes for 职务族
CREATE UNIQUE INDEX IF NOT EXISTS idx_job_family_code ON job_family(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_job_family_status ON job_family(status)
CREATE INDEX IF NOT EXISTS idx_job_family_tenant ON job_family(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_job_family_uid ON job_family(uid)

-- Indexes for 职级
CREATE UNIQUE INDEX IF NOT EXISTS idx_job_grade_code ON job_grade(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_job_grade_level ON job_grade(level)
CREATE INDEX IF NOT EXISTS idx_job_grade_status ON job_grade(status)
CREATE INDEX IF NOT EXISTS idx_job_grade_tenant ON job_grade(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_job_grade_uid ON job_grade(uid)

-- Indexes for 人员旅程
CREATE UNIQUE INDEX IF NOT EXISTS uq_journey_no ON journeys(tenant_id, journey_no)
CREATE INDEX IF NOT EXISTS idx_journey_process ON journeys(process_instance_id)
CREATE INDEX IF NOT EXISTS idx_journey_subject ON journeys(subject_party_id)
CREATE INDEX IF NOT EXISTS idx_journey_owner ON journeys(owner_party_id)
CREATE INDEX IF NOT EXISTS idx_journey_status ON journeys(status)
CREATE INDEX IF NOT EXISTS idx_journey_due_date ON journeys(due_date)
CREATE INDEX IF NOT EXISTS idx_journeys_tenant ON journeys(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_journeys_uid ON journeys(uid)

-- Indexes for 旅程任务
CREATE INDEX IF NOT EXISTS idx_journey_task_journey ON journey_tasks(journey_id)
CREATE INDEX IF NOT EXISTS idx_journey_task_status ON journey_tasks(status)
CREATE INDEX IF NOT EXISTS idx_journey_task_journey_code ON journey_tasks(journey_id, task_code)
CREATE INDEX IF NOT EXISTS idx_journey_task_due_date ON journey_tasks(due_date)
CREATE INDEX IF NOT EXISTS idx_journey_tasks_tenant ON journey_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_journey_tasks_uid ON journey_tasks(uid)

-- Indexes for 旅程模板项
CREATE UNIQUE INDEX IF NOT EXISTS uq_journey_template_item ON journey_template_items(tenant_id, journey_type, task_code)
CREATE INDEX IF NOT EXISTS idx_journey_template_type ON journey_template_items(journey_type, is_enabled, sort_order)
CREATE INDEX IF NOT EXISTS idx_journey_template_items_tenant ON journey_template_items(tenant_id)

-- Indexes for 知识文章
CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_articles_no ON kb_articles(tenant_id, article_no)
CREATE INDEX IF NOT EXISTS idx_kb_articles_status_category ON kb_articles(status, category_code, updated_at)
CREATE INDEX IF NOT EXISTS idx_kb_articles_expires ON kb_articles(expires_at)
CREATE INDEX IF NOT EXISTS idx_kb_articles_tenant ON kb_articles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_kb_articles_uid ON kb_articles(uid)

-- Indexes for 知识文章反馈
CREATE INDEX IF NOT EXISTS idx_kb_article_feedback_article ON kb_article_feedback(article_id, created_at)
CREATE INDEX IF NOT EXISTS idx_kb_article_feedback_tenant ON kb_article_feedback(tenant_id)

-- Indexes for 匹配键表
CREATE UNIQUE INDEX IF NOT EXISTS idx_key_schema_code ON key_schemas(code)
CREATE INDEX IF NOT EXISTS idx_key_schemas_name ON key_schemas(name)

-- Indexes for 销售行类型确定
CREATE INDEX IF NOT EXISTS idx_line_type_assignments_item_group_id ON line_type_assignments(item_group_id)
CREATE INDEX IF NOT EXISTS idx_line_type_assignment_doc_type ON line_type_assignments(document_type_id)
CREATE INDEX IF NOT EXISTS idx_line_type_assignment_rank ON line_type_assignments(document_type_id, specificity_rank)
CREATE INDEX IF NOT EXISTS idx_line_type_assignments_tenant ON line_type_assignments(tenant_id)

-- Indexes for 位置
CREATE INDEX IF NOT EXISTS idx_locations_address_id ON locations(address_id)
CREATE INDEX IF NOT EXISTS idx_locations_calendar_id ON locations(calendar_id)
CREATE INDEX IF NOT EXISTS idx_locations_org_id ON locations(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_location_code ON locations(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_location_parent ON locations(parent_id)
CREATE INDEX IF NOT EXISTS idx_location_type ON locations(location_type)
CREATE INDEX IF NOT EXISTS idx_location_stocking_type ON locations(stocking_type)
CREATE INDEX IF NOT EXISTS idx_location_status ON locations(status)
CREATE INDEX IF NOT EXISTS idx_locations_class ON locations(location_class_id)
CREATE INDEX IF NOT EXISTS idx_location_warehouse_role ON locations(warehouse_role, status)
CREATE INDEX IF NOT EXISTS idx_location_party ON locations(party_id)
CREATE INDEX IF NOT EXISTS idx_locations_name ON locations(name)
CREATE INDEX IF NOT EXISTS idx_locations_tenant ON locations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_locations_uid ON locations(uid)

-- Indexes for 库位分类
CREATE INDEX IF NOT EXISTS idx_location_classes_org_id ON location_classes(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_location_class_code ON location_classes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_location_class_status ON location_classes(status)
CREATE INDEX IF NOT EXISTS idx_location_class_pickable ON location_classes(is_pickable, status)
CREATE INDEX IF NOT EXISTS idx_location_class_stocking_role ON location_classes(stocking_role, status)
CREATE INDEX IF NOT EXISTS idx_location_classes_name ON location_classes(name)
CREATE INDEX IF NOT EXISTS idx_location_classes_tenant ON location_classes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_location_classes_uid ON location_classes(uid)

-- Indexes for 库位分类容器限制
CREATE INDEX IF NOT EXISTS idx_location_class_container_types_location_class_id ON location_class_container_types(location_class_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_location_class_container_type ON location_class_container_types(tenant_id, location_class_id, container_type_id)
CREATE INDEX IF NOT EXISTS idx_lcct_container_type ON location_class_container_types(container_type_id)
CREATE INDEX IF NOT EXISTS idx_location_class_container_types_tenant ON location_class_container_types(tenant_id)

-- Indexes for 库位编码格式
CREATE UNIQUE INDEX IF NOT EXISTS idx_location_format_code ON location_formats(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_location_format_warehouse ON location_formats(warehouse_id, status)
CREATE INDEX IF NOT EXISTS idx_location_formats_name ON location_formats(name)
CREATE INDEX IF NOT EXISTS idx_location_formats_tenant ON location_formats(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_location_formats_uid ON location_formats(uid)

-- Indexes for 编码格式段
CREATE UNIQUE INDEX IF NOT EXISTS uq_location_format_segment_seq ON location_format_segments(tenant_id, format_id, seq)
CREATE INDEX IF NOT EXISTS idx_location_format_segments_tenant ON location_format_segments(tenant_id)

-- Indexes for 门店履约档案
CREATE INDEX IF NOT EXISTS idx_location_fulfillment_profiles_org_id ON location_fulfillment_profiles(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_lfp_location ON location_fulfillment_profiles(tenant_id, location_id)
CREATE INDEX IF NOT EXISTS idx_lfp_org_status ON location_fulfillment_profiles(org_id, status)
CREATE INDEX IF NOT EXISTS idx_lfp_share ON location_fulfillment_profiles(share_policy, status)
CREATE INDEX IF NOT EXISTS idx_location_fulfillment_profiles_tenant ON location_fulfillment_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_location_fulfillment_profiles_uid ON location_fulfillment_profiles(uid)

-- Indexes for 锁定代码
CREATE UNIQUE INDEX IF NOT EXISTS idx_lock_code_code ON lock_codes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_lock_code_scope ON lock_codes(scope_level, status)
CREATE INDEX IF NOT EXISTS idx_lock_codes_name ON lock_codes(name)
CREATE INDEX IF NOT EXISTS idx_lock_codes_tenant ON lock_codes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_lock_codes_uid ON lock_codes(uid)

-- Indexes for 查找序列
CREATE UNIQUE INDEX IF NOT EXISTS idx_lookup_sequence_code ON lookup_sequences(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_lookup_sequences_name ON lookup_sequences(name)
CREATE INDEX IF NOT EXISTS idx_lookup_sequences_tenant ON lookup_sequences(tenant_id)

-- Indexes for 测量观测
CREATE INDEX IF NOT EXISTS idx_measurement_records_process_instruction_id ON measurement_records(process_instruction_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_mr_obs ON measurement_records(tenant_id, subject_type, subject_id, measuring_point_id, characteristic_id, observed_at, source_ref)
CREATE INDEX IF NOT EXISTS ix_mr_subject ON measurement_records(subject_type, subject_id, observed_at)
CREATE INDEX IF NOT EXISTS ix_mr_point ON measurement_records(measuring_point_id, observed_at)
CREATE INDEX IF NOT EXISTS idx_measurement_records_tenant ON measurement_records(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_measurement_records_uid ON measurement_records(uid)

-- Indexes for 测量点
CREATE UNIQUE INDEX IF NOT EXISTS uk_mp_code ON measuring_points(tenant_id, object_type, object_id, code)
CREATE INDEX IF NOT EXISTS ix_mp_object ON measuring_points(object_type, object_id)
CREATE INDEX IF NOT EXISTS idx_measuring_points_name ON measuring_points(name)
CREATE INDEX IF NOT EXISTS idx_measuring_points_tenant ON measuring_points(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_measuring_points_uid ON measuring_points(uid)

-- Indexes for 会员账户
CREATE UNIQUE INDEX IF NOT EXISTS uidx_ma_member_no ON member_accounts(tenant_id, member_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_ma_party ON member_accounts(tenant_id, party_id)
CREATE INDEX IF NOT EXISTS idx_ma_phone_hash ON member_accounts(primary_phone_hash)
CREATE INDEX IF NOT EXISTS idx_ma_status_merged ON member_accounts(status, merged_into_member_id)
CREATE INDEX IF NOT EXISTS idx_ma_tier ON member_accounts(tier_id)
CREATE INDEX IF NOT EXISTS idx_member_accounts_id ON member_accounts(id)
CREATE INDEX IF NOT EXISTS idx_member_accounts_tenant ON member_accounts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_accounts_uid ON member_accounts(uid)

-- Indexes for 会员归属留痕
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mattr_biz ON member_attributions(tenant_id, biz_key)
CREATE INDEX IF NOT EXISTS idx_mattr_member_latest ON member_attributions(tenant_id, member_id, id DESC)
CREATE INDEX IF NOT EXISTS idx_mattr_shop_action ON member_attributions(tenant_id, shop_id, action)
CREATE INDEX IF NOT EXISTS idx_member_attributions_tenant ON member_attributions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_attributions_uid ON member_attributions(uid)

-- Indexes for 会员渠道能力矩阵
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mcc_channel_capability ON member_channel_capabilities(tenant_id, channel_code, capability)
CREATE INDEX IF NOT EXISTS idx_member_channel_capabilities_id ON member_channel_capabilities(id)
CREATE INDEX IF NOT EXISTS idx_member_channel_capabilities_tenant ON member_channel_capabilities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_channel_capabilities_uid ON member_channel_capabilities(uid)

-- Indexes for 会员同意授权
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mc_member_type_channel ON member_consents(tenant_id, member_id, consent_type, channel)
CREATE INDEX IF NOT EXISTS idx_mc_member_status ON member_consents(member_id, status)
CREATE INDEX IF NOT EXISTS idx_member_consents_id ON member_consents(id)
CREATE INDEX IF NOT EXISTS idx_member_consents_tenant ON member_consents(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_consents_uid ON member_consents(uid)

-- Indexes for 会员积分成长账本
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mgl_biz ON member_growth_ledgers(tenant_id, biz_key)
CREATE INDEX IF NOT EXISTS idx_mgl_member_time ON member_growth_ledgers(member_id, occurred_at)
CREATE INDEX IF NOT EXISTS idx_mgl_expire ON member_growth_ledgers(status, expires_at)
CREATE INDEX IF NOT EXISTS idx_member_growth_ledgers_id ON member_growth_ledgers(id)
CREATE INDEX IF NOT EXISTS idx_member_growth_ledgers_tenant ON member_growth_ledgers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_growth_ledgers_uid ON member_growth_ledgers(uid)

-- Indexes for 会员渠道身份
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mi_active_identity ON member_identities(tenant_id, identity_type, identity_value_hash, channel) WHERE status = 'active'
CREATE INDEX IF NOT EXISTS idx_mi_member ON member_identities(member_id, status)
CREATE INDEX IF NOT EXISTS idx_member_identities_id ON member_identities(id)
CREATE INDEX IF NOT EXISTS idx_member_identities_tenant ON member_identities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_identities_uid ON member_identities(uid)

-- Indexes for 会员合并日志
CREATE INDEX IF NOT EXISTS idx_mml_survivor_time ON member_merge_logs(survivor_member_id, occurred_at)
CREATE INDEX IF NOT EXISTS idx_mml_merged ON member_merge_logs(merged_member_id)
CREATE INDEX IF NOT EXISTS idx_member_merge_logs_id ON member_merge_logs(id)
CREATE INDEX IF NOT EXISTS idx_member_merge_logs_tenant ON member_merge_logs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_merge_logs_uid ON member_merge_logs(uid)

-- Indexes for 会员等级配置
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mt_tier_code ON member_tiers(tenant_id, tier_code)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_mt_rank ON member_tiers(tenant_id, rank)
CREATE INDEX IF NOT EXISTS idx_mt_enabled_rank ON member_tiers(is_enabled, rank)
CREATE INDEX IF NOT EXISTS idx_member_tiers_tenant ON member_tiers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_member_tiers_uid ON member_tiers(uid)

-- Indexes for 消息历史
CREATE INDEX IF NOT EXISTS idx_occurrence_transaction ON message_occurrences(transaction_id)
CREATE INDEX IF NOT EXISTS idx_occurrence_dedupe ON message_occurrences(dedupe_key)
CREATE INDEX IF NOT EXISTS idx_occurrence_code_time ON message_occurrences(message_code, created_at)
CREATE INDEX IF NOT EXISTS idx_occurrence_expires ON message_occurrences(expires_at)
CREATE INDEX IF NOT EXISTS idx_message_occurrences_tenant ON message_occurrences(tenant_id)

-- Indexes for 外派文书
CREATE INDEX IF NOT EXISTS idx_mobility_document_assignment ON mobility_documents(global_assignment_id)
CREATE INDEX IF NOT EXISTS idx_mobility_document_type ON mobility_documents(global_assignment_id, doc_type)
CREATE INDEX IF NOT EXISTS idx_mobility_document_expiry ON mobility_documents(expiry_date)
CREATE INDEX IF NOT EXISTS idx_mobility_documents_tenant ON mobility_documents(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_mobility_documents_uid ON mobility_documents(uid)

-- Indexes for 通知投递
CREATE INDEX IF NOT EXISTS idx_notification_deliveries_message_occurrence_id ON notification_deliveries(message_occurrence_id)
CREATE INDEX IF NOT EXISTS idx_delivery_status_retry ON notification_deliveries(status, next_retry_at)
CREATE INDEX IF NOT EXISTS idx_delivery_event ON notification_deliveries(event_id)
CREATE INDEX IF NOT EXISTS idx_delivery_source ON notification_deliveries(source_type, source_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_message ON notification_deliveries(tenant_id, message_id) WHERE message_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_delivery_business_state ON notification_deliveries(business_state)
CREATE INDEX IF NOT EXISTS idx_notification_deliveries_id ON notification_deliveries(id)
CREATE INDEX IF NOT EXISTS idx_notification_deliveries_tenant ON notification_deliveries(tenant_id)

-- Indexes for 编号序列
CREATE UNIQUE INDEX IF NOT EXISTS idx_number_sequence_code ON number_sequences(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_number_sequences_name ON number_sequences(name)
CREATE INDEX IF NOT EXISTS idx_number_sequences_tenant ON number_sequences(tenant_id)

-- Indexes for 对象变更日志
CREATE INDEX IF NOT EXISTS idx_change_log_entity ON object_change_log(entity_type, entity_id, effective_date, effective_sequence)
CREATE INDEX IF NOT EXISTS idx_change_log_applied_at ON object_change_log(applied_at)
CREATE INDEX IF NOT EXISTS idx_change_log_actor ON object_change_log(actor)
CREATE INDEX IF NOT EXISTS idx_object_change_log_tenant ON object_change_log(tenant_id)

-- Indexes for 职业健康检查
CREATE UNIQUE INDEX IF NOT EXISTS uk_occupational_health_exam_holder_type_date ON occupational_health_exams(tenant_id, holder_party_id, exam_type, exam_date)
CREATE INDEX IF NOT EXISTS idx_occupational_health_exam_holder_fitness ON occupational_health_exams(holder_party_id, fitness, valid_until)
CREATE INDEX IF NOT EXISTS idx_occupational_health_exam_valid ON occupational_health_exams(valid_until)
CREATE INDEX IF NOT EXISTS idx_occupational_health_exams_tenant ON occupational_health_exams(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_occupational_health_exams_uid ON occupational_health_exams(uid)

-- Indexes for 职业健康检查危害因素
CREATE UNIQUE INDEX IF NOT EXISTS uk_occupational_health_factor_exam_code ON occupational_health_exam_factors(tenant_id, exam_id, factor_code)
CREATE INDEX IF NOT EXISTS idx_occupational_health_factor_code ON occupational_health_exam_factors(factor_code)
CREATE INDEX IF NOT EXISTS idx_occupational_health_exam_factors_tenant ON occupational_health_exam_factors(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_occupational_health_exam_factors_uid ON occupational_health_exam_factors(uid)

-- Indexes for Offer
CREATE INDEX IF NOT EXISTS idx_offers_candidate_id ON offers(candidate_id)
CREATE INDEX IF NOT EXISTS idx_offers_position_id ON offers(position_id)
CREATE INDEX IF NOT EXISTS idx_offers_currency_id ON offers(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_application ON offers(tenant_id, application_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_hire_employee ON offers(tenant_id, hire_employee_id)
CREATE INDEX IF NOT EXISTS idx_offers_created_at ON offers(created_at)
CREATE INDEX IF NOT EXISTS idx_offers_tenant ON offers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_offers_uid ON offers(uid)

-- Indexes for Offer 修订
CREATE INDEX IF NOT EXISTS idx_offer_revisions_offer_id ON offer_revisions(offer_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_revision ON offer_revisions(tenant_id, offer_id, revision_no)
CREATE INDEX IF NOT EXISTS idx_offer_revisions_tenant ON offer_revisions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_offer_revisions_uid ON offer_revisions(uid)

-- Indexes for 工序资源要求
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirement_operation ON operation_resource_requirements(operation_id)
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirement_group ON operation_resource_requirements(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirement_resource ON operation_resource_requirements(resource_id)
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirement_skill ON operation_resource_requirements(required_skill_id)
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirement_substitute ON operation_resource_requirements(operation_id, substitute_group)
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirements_priority ON operation_resource_requirements(priority)
CREATE INDEX IF NOT EXISTS idx_operation_resource_requirements_tenant ON operation_resource_requirements(tenant_id)

-- Indexes for 全渠道规则配置
CREATE UNIQUE INDEX IF NOT EXISTS uidx_opr_key ON order_processing_rules(tenant_id, rule_key)
CREATE INDEX IF NOT EXISTS idx_opr_match ON order_processing_rules(rule_type, channel, is_enabled, priority)
CREATE INDEX IF NOT EXISTS idx_order_processing_rules_tenant ON order_processing_rules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_order_processing_rules_uid ON order_processing_rules(uid)

-- Indexes for 组织
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_code ON orgs(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_org_parent ON orgs(parent_id)
CREATE INDEX IF NOT EXISTS idx_org_type ON orgs(org_type)
CREATE INDEX IF NOT EXISTS idx_org_classification ON orgs(org_kind, org_subtype, status)
CREATE INDEX IF NOT EXISTS idx_org_status ON orgs(status)
CREATE INDEX IF NOT EXISTS idx_orgs_name ON orgs(name)
CREATE INDEX IF NOT EXISTS idx_orgs_tenant ON orgs(tenant_id)

-- Indexes for 组织调整单
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_adjustment_no ON org_adjustments(tenant_id, adjustment_no)
CREATE INDEX IF NOT EXISTS idx_org_adjustment_due ON org_adjustments(status, effective_date)
CREATE INDEX IF NOT EXISTS idx_org_adjustment_compensates ON org_adjustments(compensates_adjustment_id)
CREATE INDEX IF NOT EXISTS idx_org_adjustments_tenant ON org_adjustments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_adjustments_uid ON org_adjustments(uid)

-- Indexes for 组织调整单明细
CREATE INDEX IF NOT EXISTS idx_org_adjustment_item_parent ON org_adjustment_items(adjustment_id)
CREATE INDEX IF NOT EXISTS idx_org_adjustment_item_status ON org_adjustment_items(adjustment_id, status)
CREATE INDEX IF NOT EXISTS idx_org_adjustment_items_tenant ON org_adjustment_items(tenant_id)

-- Indexes for 组织数据权限
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_data_perm_unique ON org_data_permissions(tenant_id, org_id, resource_type, resource_id)
CREATE INDEX IF NOT EXISTS idx_org_data_perm_org ON org_data_permissions(org_id)
CREATE INDEX IF NOT EXISTS idx_org_data_permissions_tenant ON org_data_permissions(tenant_id)

-- Indexes for 组织历史版本
CREATE INDEX IF NOT EXISTS idx_org_entity_versions_org_id ON org_entity_versions(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_entity_version_unique ON org_entity_versions(tenant_id, org_entity, org_id, version_no)
CREATE INDEX IF NOT EXISTS idx_org_entity_version_effective ON org_entity_versions(org_entity, org_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_org_entity_version_adjustment ON org_entity_versions(adjustment_id)
CREATE INDEX IF NOT EXISTS idx_org_entity_versions_tenant ON org_entity_versions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_entity_versions_uid ON org_entity_versions(uid)

-- Indexes for 组织职能
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_functions_org_type ON org_functions(org_id, function_type)
CREATE INDEX IF NOT EXISTS idx_org_functions_org ON org_functions(org_id)
CREATE INDEX IF NOT EXISTS idx_org_functions_type ON org_functions(function_type)

-- Indexes for 人事组织层级
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_ancestor_descendant ON org_hierarchy(tenant_id, ancestor_id, descendant_id, effective_start_date)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_descendant_depth ON org_hierarchy(descendant_id, depth)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_effective_end ON org_hierarchy(effective_end_date)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_tenant ON org_hierarchy(tenant_id)

-- Indexes for 组织层级闭包
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_closure_unique ON org_hierarchy_closures(tenant_id, version_id, ancestor_entity, ancestor_id, descendant_entity, descendant_id)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_closure_ancestor ON org_hierarchy_closures(version_id, ancestor_entity, ancestor_id, depth)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_closure_descendant ON org_hierarchy_closures(version_id, descendant_entity, descendant_id, depth)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_closures_tenant ON org_hierarchy_closures(tenant_id)

-- Indexes for 组织层级定义
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_def_code ON org_hierarchy_defs(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_def_default ON org_hierarchy_defs(purpose, is_default, status)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_def_purpose ON org_hierarchy_defs(purpose, status)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_defs_name ON org_hierarchy_defs(name)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_defs_tenant ON org_hierarchy_defs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_hierarchy_defs_uid ON org_hierarchy_defs(uid)

-- Indexes for 组织层级节点
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_nodes_org_id ON org_hierarchy_nodes(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_node_unique ON org_hierarchy_nodes(tenant_id, version_id, org_entity, org_id)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_node_parent ON org_hierarchy_nodes(version_id, parent_org_id)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_node_hierarchy ON org_hierarchy_nodes(hierarchy_id, version_id)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_nodes_tenant ON org_hierarchy_nodes(tenant_id)

-- Indexes for 组织层级版本
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_version_no ON org_hierarchy_versions(tenant_id, hierarchy_id, version_no)
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_hierarchy_version_from ON org_hierarchy_versions(tenant_id, hierarchy_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_version_status ON org_hierarchy_versions(hierarchy_id, status)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_version_effective ON org_hierarchy_versions(status, effective_from, effective_to)
CREATE INDEX IF NOT EXISTS idx_org_hierarchy_versions_tenant ON org_hierarchy_versions(tenant_id)

-- Indexes for 组织成员
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_member_unique ON org_members(tenant_id, user_id, org_id, source)
CREATE INDEX IF NOT EXISTS idx_org_member_org ON org_members(org_id)
CREATE INDEX IF NOT EXISTS idx_org_member_user ON org_members(user_id)
CREATE INDEX IF NOT EXISTS idx_org_members_tenant ON org_members(tenant_id)

-- Indexes for 组织角色分派
CREATE INDEX IF NOT EXISTS idx_org_role_assignments_org_id ON org_role_assignments(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_role_assignment_unique ON org_role_assignments(tenant_id, org_entity, org_id, role_code, effective_from)
CREATE INDEX IF NOT EXISTS idx_org_role_assignment_primary ON org_role_assignments(org_entity, org_id, role_code, is_primary, status)
CREATE INDEX IF NOT EXISTS idx_org_role_assignment_assignee ON org_role_assignments(assignee_type, assignee_id)
CREATE INDEX IF NOT EXISTS idx_org_role_assignments_tenant ON org_role_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_role_assignments_uid ON org_role_assignments(uid)

-- Indexes for 人事组织
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_unit_code ON org_unit(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_org_unit_parent ON org_unit(parent_id)
CREATE INDEX IF NOT EXISTS idx_org_unit_legal ON org_unit(legal_entity_id)
CREATE INDEX IF NOT EXISTS idx_org_unit_security_org ON org_unit(security_org_id)
CREATE INDEX IF NOT EXISTS idx_org_unit_status ON org_unit(status)
CREATE INDEX IF NOT EXISTS idx_org_unit_tenant ON org_unit(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_unit_uid ON org_unit(uid)

-- Indexes for 加班认定记录
CREATE INDEX IF NOT EXISTS idx_overtime_records_employee_id ON overtime_records(employee_id)
CREATE INDEX IF NOT EXISTS idx_overtime_records_org_id ON overtime_records(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_overtime_record_source ON overtime_records(tenant_id, employee_id, work_date, source, request_id)
CREATE INDEX IF NOT EXISTS idx_overtime_record_employee_date ON overtime_records(employee_id, work_date)
CREATE INDEX IF NOT EXISTS idx_overtime_record_request ON overtime_records(request_id)
CREATE INDEX IF NOT EXISTS idx_overtime_records_tenant ON overtime_records(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_overtime_records_uid ON overtime_records(uid)

-- Indexes for 加班申请
CREATE INDEX IF NOT EXISTS idx_overtime_requests_org_id ON overtime_requests(org_id)
CREATE INDEX IF NOT EXISTS idx_overtime_request_employee ON overtime_requests(employee_id)
CREATE INDEX IF NOT EXISTS idx_overtime_request_work_date ON overtime_requests(work_date)
CREATE INDEX IF NOT EXISTS idx_overtime_request_status ON overtime_requests(status)
CREATE INDEX IF NOT EXISTS idx_overtime_requests_tenant ON overtime_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_overtime_requests_uid ON overtime_requests(uid)

-- Indexes for 包装规格
CREATE UNIQUE INDEX IF NOT EXISTS uq_pack_specs_code ON pack_specs(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_pack_specs_item_status ON pack_specs(item_id, status)
CREATE INDEX IF NOT EXISTS idx_pack_specs_name ON pack_specs(name)
CREATE INDEX IF NOT EXISTS idx_pack_specs_tenant ON pack_specs(tenant_id)

-- Indexes for 包装规格层级行
CREATE UNIQUE INDEX IF NOT EXISTS uq_pack_spec_lines_level ON pack_spec_lines(tenant_id, pack_spec_id, level)
CREATE INDEX IF NOT EXISTS idx_pack_spec_lines_container ON pack_spec_lines(container_type_id)
CREATE INDEX IF NOT EXISTS idx_pack_spec_lines_tenant ON pack_spec_lines(tenant_id)

-- Indexes for 身份主体
CREATE UNIQUE INDEX IF NOT EXISTS idx_party_org_unique ON parties(tenant_id, org_id) WHERE source = 'org'
CREATE INDEX IF NOT EXISTS idx_party_source ON parties(source)
CREATE INDEX IF NOT EXISTS idx_party_status ON parties(status)
CREATE INDEX IF NOT EXISTS idx_parties_name ON parties(name)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_parties_code ON parties(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_parties_tenant ON parties(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_parties_uid ON parties(uid)

-- Indexes for 往来单位地址
CREATE INDEX IF NOT EXISTS idx_party_addresses_party_id ON party_addresses(party_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_party_address_party_addr_role ON party_addresses(tenant_id, party_id, address_id, role)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_party_address_default ON party_addresses(tenant_id, party_id, role) WHERE is_default = 1 AND status = 'active'
CREATE INDEX IF NOT EXISTS idx_party_address_address ON party_addresses(address_id)
CREATE INDEX IF NOT EXISTS idx_party_address_status ON party_addresses(status)
CREATE INDEX IF NOT EXISTS idx_party_addresses_tenant ON party_addresses(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_party_addresses_uid ON party_addresses(uid)

-- Indexes for 业务伙伴属性值
CREATE INDEX IF NOT EXISTS idx_party_attribute_values_party_id ON party_attribute_values(party_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_party_attr_value ON party_attribute_values(tenant_id, party_id, attribute_id, seq)
CREATE INDEX IF NOT EXISTS idx_party_attr_value_attr ON party_attribute_values(attribute_id)

-- Indexes for 业务伙伴组
CREATE UNIQUE INDEX IF NOT EXISTS idx_party_group_code ON party_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_party_group_parent ON party_groups(parent_id)
CREATE INDEX IF NOT EXISTS idx_party_group_status ON party_groups(status)
CREATE INDEX IF NOT EXISTS idx_party_groups_name ON party_groups(name)
CREATE INDEX IF NOT EXISTS idx_party_groups_tenant ON party_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_party_groups_uid ON party_groups(uid)

-- Indexes for 业务伙伴关系
CREATE UNIQUE INDEX IF NOT EXISTS idx_party_relation_unique ON party_relations(tenant_id, party1_id, party2_id, role, le_org_id) WHERE le_org_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_party_relation_party1 ON party_relations(party1_id)
CREATE INDEX IF NOT EXISTS idx_party_relation_party2 ON party_relations(party2_id)
CREATE INDEX IF NOT EXISTS idx_party_relation_le_org_id ON party_relations(le_org_id)
CREATE INDEX IF NOT EXISTS idx_party_relation_group_id ON party_relations(group_id)
CREATE INDEX IF NOT EXISTS idx_party_relation_status ON party_relations(status)
CREATE INDEX IF NOT EXISTS idx_party_relation_role_lifecycle ON party_relations(role, lifecycle_stage)
CREATE INDEX IF NOT EXISTS idx_party_relation_stage_temporary_to ON party_relations(lifecycle_stage, temporary_valid_to)
CREATE INDEX IF NOT EXISTS idx_party_relations_tenant ON party_relations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_party_relations_uid ON party_relations(uid)

-- Indexes for 税务登记
CREATE UNIQUE INDEX IF NOT EXISTS idx_party_tax_reg_unique ON party_tax_registrations(tenant_id, party_id, country_id, tax_type, registration_number)
CREATE INDEX IF NOT EXISTS idx_party_tax_reg_party ON party_tax_registrations(party_id)
CREATE INDEX IF NOT EXISTS idx_party_tax_registrations_is_primary ON party_tax_registrations(is_primary)
CREATE INDEX IF NOT EXISTS idx_party_tax_registrations_tenant ON party_tax_registrations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_party_tax_registrations_uid ON party_tax_registrations(uid)

-- Indexes for 付款条件
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_term_code ON payment_terms(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_payment_terms_name ON payment_terms(name)
CREATE INDEX IF NOT EXISTS idx_payment_terms_tenant ON payment_terms(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payment_terms_uid ON payment_terms(uid)

-- Indexes for 付款条件分期
CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_term_line_seq ON payment_term_lines(tenant_id, payment_term_id, seq)
CREATE INDEX IF NOT EXISTS idx_payment_term_line_term ON payment_term_lines(payment_term_id)
CREATE INDEX IF NOT EXISTS idx_payment_term_lines_tenant ON payment_term_lines(tenant_id)

-- Indexes for 薪资导出方案
CREATE INDEX IF NOT EXISTS idx_payroll_export_profiles_currency_id ON payroll_export_profiles(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_export_profile_code ON payroll_export_profiles(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_payroll_export_profile_status ON payroll_export_profiles(status)
CREATE INDEX IF NOT EXISTS idx_payroll_export_profile_target ON payroll_export_profiles(target_system)
CREATE INDEX IF NOT EXISTS idx_payroll_export_profiles_name ON payroll_export_profiles(name)
CREATE INDEX IF NOT EXISTS idx_payroll_export_profiles_tenant ON payroll_export_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_export_profiles_uid ON payroll_export_profiles(uid)

-- Indexes for 工资项
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_item_code ON payroll_items(tenant_id, code)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_item_source ON payroll_items(tenant_id, source_item_code)
CREATE INDEX IF NOT EXISTS idx_payroll_item_category ON payroll_items(category, status)
CREATE INDEX IF NOT EXISTS idx_payroll_items_name ON payroll_items(name)
CREATE INDEX IF NOT EXISTS idx_payroll_items_sort_order ON payroll_items(sort_order)
CREATE INDEX IF NOT EXISTS idx_payroll_items_tenant ON payroll_items(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_items_uid ON payroll_items(uid)

-- Indexes for 薪资周期
CREATE INDEX IF NOT EXISTS idx_payroll_periods_org_id ON payroll_periods(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_period_code ON payroll_periods(tenant_id, period_code)
CREATE INDEX IF NOT EXISTS idx_payroll_period_window ON payroll_periods(period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_payroll_period_status ON payroll_periods(status)
CREATE INDEX IF NOT EXISTS idx_payroll_periods_tenant ON payroll_periods(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_periods_uid ON payroll_periods(uid)

-- Indexes for 薪资结果批次
CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_payroll_period_id ON payroll_result_batches(payroll_period_id)
CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_attendance_payroll_input_id ON payroll_result_batches(attendance_payroll_input_id)
CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_currency_id ON payroll_result_batches(currency_id)
CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_org_id ON payroll_result_batches(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_batch_code ON payroll_result_batches(tenant_id, code)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_batch_source ON payroll_result_batches(tenant_id, source_system, source_batch_no)
CREATE INDEX IF NOT EXISTS idx_payroll_result_batch_period ON payroll_result_batches(payroll_period_id, status)
CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_imported_at ON payroll_result_batches(imported_at)
CREATE INDEX IF NOT EXISTS idx_payroll_result_batches_tenant ON payroll_result_batches(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_batches_uid ON payroll_result_batches(uid)

-- Indexes for 薪资结果明细
CREATE INDEX IF NOT EXISTS idx_payroll_result_lines_employee_id ON payroll_result_lines(employee_id)
CREATE INDEX IF NOT EXISTS idx_payroll_result_line_batch ON payroll_result_lines(batch_id, employee_id)
CREATE INDEX IF NOT EXISTS idx_payroll_result_line_payslip ON payroll_result_lines(payslip_id)
CREATE INDEX IF NOT EXISTS idx_payroll_result_lines_employee_no ON payroll_result_lines(employee_no)
CREATE INDEX IF NOT EXISTS idx_payroll_result_lines_tenant ON payroll_result_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payroll_result_lines_uid ON payroll_result_lines(uid)

-- Indexes for 工资条
CREATE INDEX IF NOT EXISTS idx_payslips_employee_id ON payslips(employee_id)
CREATE INDEX IF NOT EXISTS idx_payslips_org_id ON payslips(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payslip_batch_employee ON payslips(tenant_id, batch_id, employee_id)
CREATE INDEX IF NOT EXISTS idx_payslips_published_at ON payslips(published_at)
CREATE INDEX IF NOT EXISTS idx_payslips_tenant ON payslips(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_payslips_uid ON payslips(uid)

-- Indexes for 评估周期
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_cycle_code ON performance_cycles(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_performance_cycle_status ON performance_cycles(status)
CREATE INDEX IF NOT EXISTS idx_performance_cycle_org ON performance_cycles(org_id)
CREATE INDEX IF NOT EXISTS idx_performance_cycles_name ON performance_cycles(name)
CREATE INDEX IF NOT EXISTS idx_performance_cycles_period_start ON performance_cycles(period_start)
CREATE INDEX IF NOT EXISTS idx_performance_cycles_tenant ON performance_cycles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_cycles_uid ON performance_cycles(uid)

-- Indexes for 绩效反馈
CREATE INDEX IF NOT EXISTS idx_performance_feedback_subject_status ON performance_feedbacks(subject_employee_id, status)
CREATE INDEX IF NOT EXISTS idx_performance_feedback_provider_status ON performance_feedbacks(provider_employee_id, status)
CREATE INDEX IF NOT EXISTS idx_performance_feedback_review ON performance_feedbacks(review_id)
CREATE INDEX IF NOT EXISTS idx_performance_feedbacks_id ON performance_feedbacks(id)
CREATE INDEX IF NOT EXISTS idx_performance_feedbacks_tenant ON performance_feedbacks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_feedbacks_uid ON performance_feedbacks(uid)

-- Indexes for 绩效评审
CREATE INDEX IF NOT EXISTS idx_performance_reviews_employee_id ON performance_reviews(employee_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_no ON performance_reviews(tenant_id, review_no)
CREATE INDEX IF NOT EXISTS idx_performance_review_cycle_emp_status ON performance_reviews(cycle_id, employee_id, status)
CREATE INDEX IF NOT EXISTS idx_performance_review_manager_status ON performance_reviews(manager_employee_id, status)
CREATE INDEX IF NOT EXISTS idx_performance_review_org_status ON performance_reviews(org_id, status)
CREATE INDEX IF NOT EXISTS idx_performance_review_emp_cycle ON performance_reviews(employee_id, cycle_id)
CREATE INDEX IF NOT EXISTS idx_performance_reviews_tenant ON performance_reviews(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_reviews_uid ON performance_reviews(uid)

-- Indexes for 评审项
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_item_ref ON performance_review_items(tenant_id, review_id, section_id, item_type, ref_id)
CREATE INDEX IF NOT EXISTS idx_performance_review_item_review ON performance_review_items(review_id)
CREATE INDEX IF NOT EXISTS idx_performance_review_item_section ON performance_review_items(section_id)
CREATE INDEX IF NOT EXISTS idx_performance_review_items_sort_order ON performance_review_items(sort_order)
CREATE INDEX IF NOT EXISTS idx_performance_review_items_tenant ON performance_review_items(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_items_uid ON performance_review_items(uid)

-- Indexes for 评审参与者
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_participant_role ON performance_review_participants(tenant_id, review_id, participant_employee_id, role_code)
CREATE INDEX IF NOT EXISTS idx_performance_review_participant_review ON performance_review_participants(review_id)
CREATE INDEX IF NOT EXISTS idx_performance_review_participants_id ON performance_review_participants(id)
CREATE INDEX IF NOT EXISTS idx_performance_review_participants_tenant ON performance_review_participants(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_participants_uid ON performance_review_participants(uid)

-- Indexes for 评审评分
CREATE INDEX IF NOT EXISTS idx_performance_review_rating_item_role ON performance_review_ratings(item_id, rater_role, participant_id)
CREATE INDEX IF NOT EXISTS idx_performance_review_rating_review ON performance_review_ratings(review_id)
CREATE INDEX IF NOT EXISTS idx_performance_review_ratings_id ON performance_review_ratings(id)
CREATE INDEX IF NOT EXISTS idx_performance_review_ratings_tenant ON performance_review_ratings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_review_ratings_uid ON performance_review_ratings(uid)

-- Indexes for 评估模板
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_template_code ON performance_templates(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_performance_template_status ON performance_templates(status)
CREATE INDEX IF NOT EXISTS idx_performance_templates_name ON performance_templates(name)
CREATE INDEX IF NOT EXISTS idx_performance_templates_tenant ON performance_templates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_templates_uid ON performance_templates(uid)

-- Indexes for 模板分区
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_template_section_type ON performance_template_sections(tenant_id, template_id, section_type)
CREATE INDEX IF NOT EXISTS idx_performance_template_sections_section_type ON performance_template_sections(section_type)
CREATE INDEX IF NOT EXISTS idx_performance_template_sections_sort_order ON performance_template_sections(sort_order)
CREATE INDEX IF NOT EXISTS idx_performance_template_sections_tenant ON performance_template_sections(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_performance_template_sections_uid ON performance_template_sections(uid)

-- Indexes for 权限集
CREATE UNIQUE INDEX IF NOT EXISTS idx_permission_set_code ON permission_sets(code)

-- Indexes for 权限集数据权限
CREATE UNIQUE INDEX IF NOT EXISTS uq_ps_data_permission_scope ON permission_set_data_permissions(permission_set_id, resource_type, resource_id)

-- Indexes for 权限集维度范围
CREATE UNIQUE INDEX IF NOT EXISTS uq_ps_dimension_scope ON permission_set_dimension_scopes(permission_set_id, dimension_code)

-- Indexes for 权限集权限
CREATE INDEX IF NOT EXISTS idx_permission_set_permissions_permission_set_id ON permission_set_permissions(permission_set_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_permission_set_permission_unique ON permission_set_permissions(permission_set_id, permission_id)

-- Indexes for 银行账户
CREATE UNIQUE INDEX IF NOT EXISTS uk_person_bank_account_no_hash ON person_bank_accounts(tenant_id, account_no_hash)
CREATE INDEX IF NOT EXISTS idx_person_bank_account_person ON person_bank_accounts(person_id)
CREATE INDEX IF NOT EXISTS idx_person_bank_accounts_tenant ON person_bank_accounts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_bank_accounts_uid ON person_bank_accounts(uid)

-- Indexes for 档案变更明细
CREATE INDEX IF NOT EXISTS idx_person_change_request_lines_request_line_id ON person_change_request_lines(request_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_person_change_request_line_seq ON person_change_request_lines(tenant_id, request_line_id, seq)
CREATE INDEX IF NOT EXISTS idx_person_change_request_line_apply_status ON person_change_request_lines(request_line_id, apply_status)
CREATE INDEX IF NOT EXISTS idx_person_change_request_lines_tenant ON person_change_request_lines(tenant_id)

-- Indexes for 联系方式
CREATE INDEX IF NOT EXISTS idx_person_contact_person ON person_contacts(person_id)
CREATE INDEX IF NOT EXISTS idx_person_contact_type ON person_contacts(person_id, contact_type)
CREATE INDEX IF NOT EXISTS idx_person_contacts_tenant ON person_contacts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_contacts_uid ON person_contacts(uid)

-- Indexes for 人员文档
CREATE INDEX IF NOT EXISTS idx_person_document_person ON person_documents(person_id)
CREATE INDEX IF NOT EXISTS idx_person_document_expiry ON person_documents(expiry_date)
CREATE UNIQUE INDEX IF NOT EXISTS uk_person_document_verify_code ON person_documents(tenant_id, verify_code)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_person_document_source_request ON person_documents(tenant_id, source_request_id)
CREATE INDEX IF NOT EXISTS idx_person_documents_tenant ON person_documents(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_documents_uid ON person_documents(uid)

-- Indexes for 人员文档类型
CREATE UNIQUE INDEX IF NOT EXISTS uidx_person_document_type_code ON person_document_types(tenant_id, code)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_person_document_type_number_prefix ON person_document_types(tenant_id, number_prefix)
CREATE INDEX IF NOT EXISTS idx_person_document_type_status ON person_document_types(status)
CREATE INDEX IF NOT EXISTS idx_person_document_types_name ON person_document_types(name)
CREATE INDEX IF NOT EXISTS idx_person_document_types_tenant ON person_document_types(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_document_types_uid ON person_document_types(uid)

-- Indexes for 人员证件
CREATE UNIQUE INDEX IF NOT EXISTS uk_person_identification_no_hash ON person_identifications(tenant_id, id_number_hash)
CREATE INDEX IF NOT EXISTS idx_person_identification_person ON person_identifications(person_id)
CREATE INDEX IF NOT EXISTS idx_person_identification_expiry ON person_identifications(expiry_date)
CREATE INDEX IF NOT EXISTS idx_person_identifications_tenant ON person_identifications(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_identifications_uid ON person_identifications(uid)

-- Indexes for 个人档案
CREATE UNIQUE INDEX IF NOT EXISTS idx_person_profile_party_unique ON person_profiles(tenant_id, party_id)
CREATE INDEX IF NOT EXISTS idx_person_profiles_tenant ON person_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_profiles_uid ON person_profiles(uid)

-- Indexes for 人员技能持有
CREATE INDEX IF NOT EXISTS idx_person_skill_holder_status ON person_skills(holder_party_id, status)
CREATE INDEX IF NOT EXISTS idx_person_skill_skill ON person_skills(skill_id)
CREATE INDEX IF NOT EXISTS idx_person_skill_expiry ON person_skills(expiry_date)
CREATE UNIQUE INDEX IF NOT EXISTS uk_person_skill_holder_skill_acquired ON person_skills(tenant_id, holder_party_id, skill_id, acquired_date)
CREATE INDEX IF NOT EXISTS idx_person_skills_tenant ON person_skills(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_skills_uid ON person_skills(uid)

-- Indexes for 人员技能证据
CREATE INDEX IF NOT EXISTS idx_person_skill_evidence_ps_status ON person_skill_evidences(person_skill_id, status)
CREATE INDEX IF NOT EXISTS idx_person_skill_evidence_holder ON person_skill_evidences(holder_party_id)
CREATE INDEX IF NOT EXISTS idx_person_skill_evidences_title ON person_skill_evidences(title)
CREATE INDEX IF NOT EXISTS idx_person_skill_evidences_id ON person_skill_evidences(id)
CREATE INDEX IF NOT EXISTS idx_person_skill_evidences_tenant ON person_skill_evidences(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_person_skill_evidences_uid ON person_skill_evidences(uid)

-- Indexes for 计件记录
CREATE INDEX IF NOT EXISTS idx_piece_rate_records_employee_id ON piece_rate_records(employee_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_records_org_id ON piece_rate_records(org_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_records_item_id ON piece_rate_records(item_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_records_work_order_operation_id ON piece_rate_records(work_order_operation_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_records_time_entry_id ON piece_rate_records(time_entry_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_piece_rate_origin ON piece_rate_records(tenant_id, origin_key)
CREATE INDEX IF NOT EXISTS idx_piece_rate_employee_date ON piece_rate_records(employee_id, work_date)
CREATE INDEX IF NOT EXISTS idx_piece_rate_work_order ON piece_rate_records(work_order_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_records_tenant ON piece_rate_records(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_piece_rate_records_uid ON piece_rate_records(uid)

-- Indexes for 计件单价规则
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_work_definition_operation_id ON piece_rate_rules(work_definition_operation_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_item_id ON piece_rate_rules(item_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_org_id ON piece_rate_rules(org_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_operation ON piece_rate_rules(work_definition_operation_id, status)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_item ON piece_rate_rules(item_id, status)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_org ON piece_rate_rules(org_id, status)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_name ON piece_rate_rules(name)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_priority ON piece_rate_rules(priority)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rules_tenant ON piece_rate_rules(tenant_id)

-- Indexes for 计件单价阶梯
CREATE UNIQUE INDEX IF NOT EXISTS uq_piece_rate_rule_tier_rule_from ON piece_rate_rule_tiers(tenant_id, rule_id, from_qty)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rule_tiers_rule_sort ON piece_rate_rule_tiers(rule_id, sort_order)
CREATE INDEX IF NOT EXISTS idx_piece_rate_rule_tiers_tenant ON piece_rate_rule_tiers(tenant_id)

-- Indexes for 计件稽核预警
CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_employee_id ON piece_rate_warnings(employee_id)
CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_batch_code ON piece_rate_warnings(batch_id, code)
CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_employee_date ON piece_rate_warnings(employee_id, work_date)
CREATE INDEX IF NOT EXISTS idx_piece_rate_warnings_tenant ON piece_rate_warnings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_piece_rate_warnings_uid ON piece_rate_warnings(uid)

-- Indexes for 岗位
CREATE INDEX IF NOT EXISTS idx_position_location_id ON position(location_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_position_code ON position(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_position_org_unit ON position(org_unit_id)
CREATE INDEX IF NOT EXISTS idx_position_reports_to ON position(reports_to_position_id)
CREATE INDEX IF NOT EXISTS idx_position_status ON position(status)
CREATE INDEX IF NOT EXISTS idx_position_tenant ON position(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_position_uid ON position(uid)

-- Indexes for 岗位汇报线
CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edges_position_id ON position_hierarchy_edges(position_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_position_hierarchy_edge_unique ON position_hierarchy_edges(tenant_id, position_id, hierarchy_type_code, effective_from)
CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edge_parent ON position_hierarchy_edges(reports_to_position_id)
CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edge_type ON position_hierarchy_edges(hierarchy_type_code, effective_from)
CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edges_tenant ON position_hierarchy_edges(tenant_id)

-- Indexes for 岗位权限集绑定
CREATE UNIQUE INDEX IF NOT EXISTS idx_position_permission_set_unique ON position_permission_sets(tenant_id, position_id, permission_set_id)
CREATE INDEX IF NOT EXISTS idx_position_permission_sets_tenant ON position_permission_sets(tenant_id)

-- Indexes for 定价确定规则
CREATE INDEX IF NOT EXISTS idx_pricing_determinations_rate_table_id ON pricing_determinations(rate_table_id)
CREATE INDEX IF NOT EXISTS idx_pricing_determinations_calc_procedure_id ON pricing_determinations(calc_procedure_id)
CREATE INDEX IF NOT EXISTS idx_pricing_determinations_lookup_sequence_id ON pricing_determinations(lookup_sequence_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_pd_code ON pricing_determinations(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_pd_lookup ON pricing_determinations(sales_org_id, order_type_id, status, seq)
CREATE UNIQUE INDEX IF NOT EXISTS uq_pd_dimension ON pricing_determinations(tenant_id, COALESCE(sales_org_id, 0), COALESCE(order_type_id, 0), COALESCE(valid_from, '')) WHERE 1 = 1
CREATE INDEX IF NOT EXISTS idx_pricing_determinations_name ON pricing_determinations(name)
CREATE INDEX IF NOT EXISTS idx_pricing_determinations_tenant ON pricing_determinations(tenant_id)

-- Indexes for 计价期
CREATE UNIQUE INDEX IF NOT EXISTS idx_pricing_period_code ON pricing_periods(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_pricing_periods_name ON pricing_periods(name)
CREATE INDEX IF NOT EXISTS idx_pricing_periods_tenant ON pricing_periods(tenant_id)

-- Indexes for 打印绑定
CREATE INDEX IF NOT EXISTS idx_print_bindings_lookup ON print_bindings(bo_code, type_code, is_active, priority)
CREATE INDEX IF NOT EXISTS idx_print_bindings_tenant ON print_bindings(tenant_id)

-- Indexes for 打印记录
CREATE INDEX IF NOT EXISTS idx_print_runs_doc ON print_runs(bo_code, doc_id, created_at)
CREATE INDEX IF NOT EXISTS idx_print_runs_job ON print_runs(job_run_id)
CREATE INDEX IF NOT EXISTS idx_print_runs_tenant ON print_runs(tenant_id)

-- Indexes for 打印模板
CREATE UNIQUE INDEX IF NOT EXISTS uq_print_template_version ON print_templates(tenant_id, bo_code, type_code, code, version)
CREATE INDEX IF NOT EXISTS idx_print_templates_bo_status ON print_templates(bo_code, status)
CREATE INDEX IF NOT EXISTS idx_print_templates_tenant ON print_templates(tenant_id)

-- Indexes for 试用期
CREATE UNIQUE INDEX IF NOT EXISTS idx_probation_assignment_start ON probation(tenant_id, assignment_id, effective_start_date)
CREATE INDEX IF NOT EXISTS idx_probation_outcome ON probation(outcome)
CREATE INDEX IF NOT EXISTS idx_probation_review_date ON probation(review_date)
CREATE INDEX IF NOT EXISTS idx_probation_tenant ON probation(tenant_id)

-- Indexes for 业务流程实例
CREATE UNIQUE INDEX IF NOT EXISTS uq_process_instance_no ON process_instances(tenant_id, process_no)
CREATE INDEX IF NOT EXISTS idx_process_instance_state ON process_instances(state)
CREATE INDEX IF NOT EXISTS idx_process_instance_type ON process_instances(process_type)
CREATE INDEX IF NOT EXISTS idx_process_instance_subject ON process_instances(subject_party_id)
CREATE INDEX IF NOT EXISTS idx_process_instances_tenant ON process_instances(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_process_instances_uid ON process_instances(uid)

-- Indexes for 过程指令
CREATE INDEX IF NOT EXISTS idx_process_instructions_uom_id ON process_instructions(uom_id)
CREATE INDEX IF NOT EXISTS idx_process_instructions_resource_id ON process_instructions(resource_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_process_instruction_seq ON process_instructions(tenant_id, operation_id, seq)
CREATE UNIQUE INDEX IF NOT EXISTS uq_process_instruction_parameter ON process_instructions(tenant_id, operation_id, parameter_code) WHERE parameter_code IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_process_instruction_operation ON process_instructions(operation_id)
CREATE INDEX IF NOT EXISTS idx_process_instruction_kind ON process_instructions(instruction_kind)
CREATE INDEX IF NOT EXISTS idx_process_instructions_title ON process_instructions(title)
CREATE INDEX IF NOT EXISTS idx_process_instructions_tenant ON process_instructions(tenant_id)

-- Indexes for 生产任务事实
CREATE UNIQUE INDEX IF NOT EXISTS uq_production_tasks_task ON production_tasks(tenant_id, task_id)
CREATE INDEX IF NOT EXISTS idx_production_tasks_operation ON production_tasks(operation_id)
CREATE INDEX IF NOT EXISTS idx_production_tasks_resource_group ON production_tasks(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_production_tasks_tenant ON production_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_production_tasks_uid ON production_tasks(uid)

-- Indexes for 生产报工明细
CREATE UNIQUE INDEX IF NOT EXISTS uq_production_task_outputs_line ON production_task_outputs(tenant_id, task_id, output_line_id)
CREATE INDEX IF NOT EXISTS idx_production_task_outputs_task ON production_task_outputs(task_id)
CREATE INDEX IF NOT EXISTS idx_production_task_outputs_line ON production_task_outputs(output_line_id)
CREATE INDEX IF NOT EXISTS idx_production_task_outputs_tenant ON production_task_outputs(tenant_id)

-- Indexes for 生产版本
CREATE INDEX IF NOT EXISTS idx_production_versions_item_id ON production_versions(item_id)
CREATE INDEX IF NOT EXISTS idx_production_versions_org_id ON production_versions(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_production_version_code ON production_versions(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_production_version_item_org ON production_versions(item_id, org_id)
CREATE INDEX IF NOT EXISTS idx_production_version_work_definition ON production_versions(work_definition_id)
CREATE INDEX IF NOT EXISTS idx_production_version_bom ON production_versions(bom_id)
CREATE INDEX IF NOT EXISTS idx_production_version_status ON production_versions(status)
CREATE INDEX IF NOT EXISTS idx_production_versions_tenant ON production_versions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_production_versions_uid ON production_versions(uid)

-- Indexes for 项目
CREATE INDEX IF NOT EXISTS idx_projects_org_id ON projects(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_project_no ON projects(tenant_id, project_no)
CREATE INDEX IF NOT EXISTS idx_project_type ON projects(project_type_id)
CREATE INDEX IF NOT EXISTS idx_project_org_status ON projects(org_id, status)
CREATE INDEX IF NOT EXISTS idx_project_customer ON projects(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_project_manager ON projects(manager_user_id)
CREATE INDEX IF NOT EXISTS idx_projects_name ON projects(name)
CREATE INDEX IF NOT EXISTS idx_projects_tenant ON projects(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_projects_uid ON projects(uid)

-- Indexes for 项目结构基线
CREATE INDEX IF NOT EXISTS idx_project_structure_baselines_project_id ON project_structure_baselines(project_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_project_structure_baseline ON project_structure_baselines(tenant_id, project_id, item_id, usage, alternative_no)
CREATE INDEX IF NOT EXISTS idx_project_structure_baseline_item ON project_structure_baselines(item_id)
CREATE INDEX IF NOT EXISTS idx_project_structure_baselines_captured_at ON project_structure_baselines(captured_at)
CREATE INDEX IF NOT EXISTS idx_project_structure_baselines_tenant ON project_structure_baselines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_project_structure_baselines_uid ON project_structure_baselines(uid)

-- Indexes for 项目活动
CREATE INDEX IF NOT EXISTS idx_project_tasks_project_id ON project_tasks(project_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_project_task_no ON project_tasks(tenant_id, project_id, task_no)
CREATE INDEX IF NOT EXISTS idx_project_task_project_status ON project_tasks(project_id, status)
CREATE INDEX IF NOT EXISTS idx_project_task_parent ON project_tasks(parent_task_id)
CREATE INDEX IF NOT EXISTS idx_project_task_owner ON project_tasks(owner_user_id)
CREATE INDEX IF NOT EXISTS idx_project_tasks_name ON project_tasks(name)
CREATE INDEX IF NOT EXISTS idx_project_tasks_tenant ON project_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_project_tasks_uid ON project_tasks(uid)

-- Indexes for 项目活动依赖
CREATE UNIQUE INDEX IF NOT EXISTS uidx_ptd_edge ON project_task_dependencies(tenant_id, predecessor_task_id, successor_task_id, dependency_type)
CREATE INDEX IF NOT EXISTS idx_ptd_successor ON project_task_dependencies(successor_task_id)
CREATE INDEX IF NOT EXISTS idx_project_task_dependencies_tenant ON project_task_dependencies(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_project_task_dependencies_uid ON project_task_dependencies(uid)

-- Indexes for 促销活动
CREATE UNIQUE INDEX IF NOT EXISTS uq_promotions_code ON promotions(tenant_id, code)
CREATE INDEX IF NOT EXISTS ix_promotions_status_window ON promotions(status, valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_promotions_tenant ON promotions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_promotions_uid ON promotions(uid)

-- Indexes for 促销规则
CREATE INDEX IF NOT EXISTS ix_promotion_rules_type ON promotion_rules(type)
CREATE INDEX IF NOT EXISTS idx_promotion_rules_priority ON promotion_rules(priority)
CREATE INDEX IF NOT EXISTS idx_promotion_rules_tenant ON promotion_rules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_promotion_rules_uid ON promotion_rules(uid)

-- Indexes for 促销规则绑定
CREATE INDEX IF NOT EXISTS idx_promotion_rule_bindings_promotion_id ON promotion_rule_bindings(promotion_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_promotion_rule_bindings_binding ON promotion_rule_bindings(tenant_id, promotion_id, promotion_rule_id)
CREATE INDEX IF NOT EXISTS ix_promotion_rule_bindings_rule ON promotion_rule_bindings(promotion_rule_id)
CREATE INDEX IF NOT EXISTS ix_promotion_rule_bindings_promotion_priority ON promotion_rule_bindings(promotion_id, priority)
CREATE INDEX IF NOT EXISTS idx_promotion_rule_bindings_tenant ON promotion_rule_bindings(tenant_id)

-- Indexes for 促销适用范围
CREATE INDEX IF NOT EXISTS idx_promotion_scopes_promotion_id ON promotion_scopes(promotion_id)
CREATE INDEX IF NOT EXISTS idx_promotion_scopes_item_id ON promotion_scopes(item_id)
CREATE INDEX IF NOT EXISTS idx_promotion_scopes_item_group_id ON promotion_scopes(item_group_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_promotion_scopes_scope ON promotion_scopes(tenant_id, promotion_id, scope_type, scope_ref)
CREATE INDEX IF NOT EXISTS ix_promotion_scopes_store_promotion ON promotion_scopes(store_id, promotion_id)
CREATE INDEX IF NOT EXISTS idx_promotion_scopes_tenant ON promotion_scopes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_promotion_scopes_uid ON promotion_scopes(uid)

-- Indexes for 采购合同
CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_contract_no ON purchase_contracts(tenant_id, contract_no)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_supplier ON purchase_contracts(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_org ON purchase_contracts(purchase_org_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_status ON purchase_contracts(status)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_previous ON purchase_contracts(previous_contract_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_strategic ON purchase_contracts(strategic_contract_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contracts_contract_date ON purchase_contracts(contract_date)
CREATE INDEX IF NOT EXISTS idx_purchase_contracts_tenant ON purchase_contracts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_purchase_contracts_uid ON purchase_contracts(uid)

-- Indexes for 采购合同行
CREATE INDEX IF NOT EXISTS idx_purchase_contract_lines_uom_id ON purchase_contract_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_lines_tax_code_id ON purchase_contract_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_contract_line_no ON purchase_contract_lines(tenant_id, contract_id, line_no)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_line_contract ON purchase_contract_lines(contract_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_line_item ON purchase_contract_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_line_rate_table ON purchase_contract_lines(rate_table_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_lines_tenant ON purchase_contract_lines(tenant_id)

-- Indexes for 采购合同期次计划
CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_contract_schedule_period ON purchase_contract_schedules(tenant_id, contract_line_id, period_from)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_schedule_line ON purchase_contract_schedules(contract_line_id)
CREATE INDEX IF NOT EXISTS idx_purchase_contract_schedules_tenant ON purchase_contract_schedules(tenant_id)

-- Indexes for 采购订单
CREATE INDEX IF NOT EXISTS idx_purchase_orders_org_id ON purchase_orders(org_id)
CREATE INDEX IF NOT EXISTS idx_purchase_orders_currency_id ON purchase_orders(currency_id)
CREATE INDEX IF NOT EXISTS idx_purchase_orders_payment_term_id ON purchase_orders(payment_term_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_purchase_order_no ON purchase_orders(tenant_id, order_no)
CREATE INDEX IF NOT EXISTS idx_purchase_order_supplier_date ON purchase_orders(supplier_party_id, order_date)
CREATE INDEX IF NOT EXISTS idx_purchase_order_purchase_org_date ON purchase_orders(purchase_org_id, order_date)
CREATE INDEX IF NOT EXISTS idx_purchase_order_status ON purchase_orders(status)
CREATE INDEX IF NOT EXISTS idx_purchase_order_approval_status ON purchase_orders(approval_status)
CREATE INDEX IF NOT EXISTS idx_purchase_order_document_type ON purchase_orders(document_type_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_project ON purchase_orders(project_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_contract ON purchase_orders(contract_id)
CREATE INDEX IF NOT EXISTS idx_purchase_orders_tenant ON purchase_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_purchase_orders_uid ON purchase_orders(uid)

-- Indexes for 采购订单行
CREATE INDEX IF NOT EXISTS idx_purchase_order_lines_uom_id ON purchase_order_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_lines_tax_code_id ON purchase_order_lines(tax_code_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_lines_configuration_id ON purchase_order_lines(configuration_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_purchase_order_line_no ON purchase_order_lines(tenant_id, order_id, line_no)
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_item ON purchase_order_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_order_status ON purchase_order_lines(order_id, status)
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_sourcing ON purchase_order_lines(sourcing_rule_line_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_parent ON purchase_order_lines(parent_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_purchase_order_line_component ON purchase_order_lines(tenant_id, parent_line_id, component_no) WHERE parent_line_id IS NOT NULL AND component_no IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_source_structure ON purchase_order_lines(source_structure_line_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_contract ON purchase_order_lines(contract_line_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_line_wo_operation ON purchase_order_lines(work_order_operation_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_lines_tenant ON purchase_order_lines(tenant_id)

-- Indexes for 到货计划行
CREATE UNIQUE INDEX IF NOT EXISTS uidx_po_schedule_line_kind_no ON purchase_order_schedules(tenant_id, line_id, schedule_kind, schedule_no)
CREATE INDEX IF NOT EXISTS idx_po_schedule_order ON purchase_order_schedules(order_id)
CREATE INDEX IF NOT EXISTS idx_po_schedule_line ON purchase_order_schedules(line_id)
CREATE INDEX IF NOT EXISTS idx_po_schedule_promised_date ON purchase_order_schedules(promised_date)
CREATE INDEX IF NOT EXISTS idx_po_schedule_location ON purchase_order_schedules(deliver_to_location_id)
CREATE INDEX IF NOT EXISTS idx_purchase_order_schedules_tenant ON purchase_order_schedules(tenant_id)

-- Indexes for 采购定价确定规则
CREATE INDEX IF NOT EXISTS idx_purchase_pricing_determinations_rate_table_id ON purchase_pricing_determinations(rate_table_id)
CREATE INDEX IF NOT EXISTS idx_purchase_pricing_determinations_name ON purchase_pricing_determinations(name)
CREATE INDEX IF NOT EXISTS idx_purchase_pricing_determinations_seq ON purchase_pricing_determinations(seq)

-- Indexes for 资质品类
CREATE UNIQUE INDEX IF NOT EXISTS uq_qualification_category_code ON qualification_categories(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_qualification_category_status ON qualification_categories(status)
CREATE INDEX IF NOT EXISTS idx_qualification_categories_name ON qualification_categories(name)
CREATE INDEX IF NOT EXISTS idx_qualification_categories_sort_order ON qualification_categories(sort_order)
CREATE INDEX IF NOT EXISTS idx_qualification_categories_tenant ON qualification_categories(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_categories_uid ON qualification_categories(uid)

-- Indexes for 资质定义
CREATE INDEX IF NOT EXISTS idx_qualification_def_status ON qualification_defs(status)
CREATE INDEX IF NOT EXISTS idx_qualification_def_skill ON qualification_defs(skill_id)
CREATE INDEX IF NOT EXISTS idx_qualification_defs_name ON qualification_defs(name)
CREATE INDEX IF NOT EXISTS idx_qualification_defs_code ON qualification_defs(code)
CREATE INDEX IF NOT EXISTS idx_qualification_defs_tenant ON qualification_defs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_defs_uid ON qualification_defs(uid)

-- Indexes for 资质证据
CREATE INDEX IF NOT EXISTS idx_qualification_evidence_holding ON qualification_evidences(holding_id)
CREATE INDEX IF NOT EXISTS idx_qualification_evidences_tenant ON qualification_evidences(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_evidences_uid ON qualification_evidences(uid)

-- Indexes for 资质持有
CREATE INDEX IF NOT EXISTS idx_qh_holder_status ON qualification_holdings(holder_party_id, status)
CREATE INDEX IF NOT EXISTS idx_qh_expiry ON qualification_holdings(expiry_date)
CREATE UNIQUE INDEX IF NOT EXISTS uk_qh_holder_qual_issue ON qualification_holdings(tenant_id, holder_party_id, qualification_code, issue_date)
CREATE INDEX IF NOT EXISTS idx_qualification_holdings_tenant ON qualification_holdings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_holdings_uid ON qualification_holdings(uid)

-- Indexes for 资质要求
CREATE UNIQUE INDEX IF NOT EXISTS uk_qualification_requirement_scope ON qualification_requirements(tenant_id, qualification_code, scope_type, scope_id, effective_start_date)
CREATE INDEX IF NOT EXISTS idx_qualification_requirement_scope ON qualification_requirements(scope_type, scope_id)
CREATE INDEX IF NOT EXISTS idx_qualification_requirements_tenant ON qualification_requirements(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_requirements_uid ON qualification_requirements(uid)

-- Indexes for 资质核验
CREATE INDEX IF NOT EXISTS idx_qualification_verification_holding ON qualification_verifications(holding_id)
CREATE INDEX IF NOT EXISTS idx_qualification_verifications_tenant ON qualification_verifications(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_qualification_verifications_uid ON qualification_verifications(uid)

-- Indexes for 费率卡
CREATE INDEX IF NOT EXISTS idx_rate_card_supplier ON rate_cards(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_rate_card_status ON rate_cards(status)
CREATE INDEX IF NOT EXISTS idx_rate_card_supplier_valid ON rate_cards(supplier_party_id, valid_from)
CREATE UNIQUE INDEX IF NOT EXISTS uq_rate_card_code ON rate_cards(tenant_id, rate_card_code)
CREATE INDEX IF NOT EXISTS idx_rate_cards_tenant ON rate_cards(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rate_cards_uid ON rate_cards(uid)

-- Indexes for 费率卡明细
CREATE INDEX IF NOT EXISTS idx_rate_card_line_card ON rate_card_lines(rate_card_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_rate_card_line_role ON rate_card_lines(tenant_id, rate_card_id, job_role, skill_level)
CREATE INDEX IF NOT EXISTS idx_rate_card_lines_tenant ON rate_card_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rate_card_lines_uid ON rate_card_lines(uid)

-- Indexes for 费率记录
CREATE UNIQUE INDEX IF NOT EXISTS idx_rate_record_code ON rate_records(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_rate_record_table ON rate_records(rate_table_id)
CREATE INDEX IF NOT EXISTS idx_rate_record_schema ON rate_records(key_schema_id)
CREATE INDEX IF NOT EXISTS idx_rate_record_type ON rate_records(rate_type_id)
CREATE INDEX IF NOT EXISTS idx_rate_record_lookup ON rate_records(rate_table_id, key_schema_id, priority)
CREATE INDEX IF NOT EXISTS idx_rate_record_status ON rate_records(status)
CREATE INDEX IF NOT EXISTS idx_rate_records_tenant ON rate_records(tenant_id)

-- Indexes for 费率表
CREATE UNIQUE INDEX IF NOT EXISTS idx_rate_table_code ON rate_tables(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_rate_table_status ON rate_tables(status)
CREATE INDEX IF NOT EXISTS idx_rate_table_currency ON rate_tables(currency)
CREATE INDEX IF NOT EXISTS idx_rate_table_party ON rate_tables(party_id)
CREATE INDEX IF NOT EXISTS idx_rate_tables_name ON rate_tables(name)
CREATE INDEX IF NOT EXISTS idx_rate_tables_tenant ON rate_tables(tenant_id)

-- Indexes for 费率类型
CREATE UNIQUE INDEX IF NOT EXISTS idx_rate_type_code ON rate_types(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_rate_type_class ON rate_types(rate_class)
CREATE INDEX IF NOT EXISTS idx_rate_types_name ON rate_types(name)
CREATE INDEX IF NOT EXISTS idx_rate_types_tenant ON rate_types(tenant_id)

-- Indexes for 评分量表
CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_code ON rating_scales(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_rating_scale_status ON rating_scales(status)
CREATE INDEX IF NOT EXISTS idx_rating_scales_name ON rating_scales(name)
CREATE INDEX IF NOT EXISTS idx_rating_scales_tenant ON rating_scales(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scales_uid ON rating_scales(uid)

-- Indexes for 量表级别
CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_level_score ON rating_scale_levels(tenant_id, scale_id, score)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_level_sort ON rating_scale_levels(tenant_id, scale_id, sort_order)
CREATE INDEX IF NOT EXISTS idx_rating_scale_levels_label ON rating_scale_levels(label)
CREATE INDEX IF NOT EXISTS idx_rating_scale_levels_tenant ON rating_scale_levels(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rating_scale_levels_uid ON rating_scale_levels(uid)

-- Indexes for 原因码
CREATE UNIQUE INDEX IF NOT EXISTS uidx_reason_codes_scope_code ON reason_codes(scope, code)
CREATE INDEX IF NOT EXISTS idx_reason_codes_scope_category ON reason_codes(scope, category, is_active)
CREATE INDEX IF NOT EXISTS idx_reason_codes_name ON reason_codes(name)
CREATE INDEX IF NOT EXISTS idx_reason_codes_sort_order ON reason_codes(sort_order)

-- Indexes for Rebate Accrual
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_accrual_idempotent ON rebate_accrual(tenant_id, contract_id, period, accrual_type, contract_version)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_contract_status ON rebate_accrual(contract_id, status)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendar ON rebate_accrual(calendar_id)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_settlement ON rebate_accrual(settlement_id)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_fact_hash ON rebate_accrual(fact_hash)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_reversal_of ON rebate_accrual(reversal_of_accrual_id)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_tenant ON rebate_accrual(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_accrual_uid ON rebate_accrual(uid)

-- Indexes for Rebate Accrual Calendar
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_accrual_calendar_contract_period ON rebate_accrual_calendars(tenant_id, contract_id, period_code)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendar_status_exec ON rebate_accrual_calendars(status, execution_date)
CREATE INDEX IF NOT EXISTS idx_rebate_accrual_calendars_tenant ON rebate_accrual_calendars(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_accrual_calendars_uid ON rebate_accrual_calendars(uid)

-- Indexes for Rebate Condition
CREATE INDEX IF NOT EXISTS idx_rebate_condition_rate_type_id ON rebate_condition(rate_type_id)
CREATE INDEX IF NOT EXISTS idx_rebate_condition_contract_role ON rebate_condition(contract_id, role)
CREATE INDEX IF NOT EXISTS idx_rebate_condition_rate_record ON rebate_condition(rate_record_id)
CREATE INDEX IF NOT EXISTS idx_rebate_condition_status ON rebate_condition(status)
CREATE INDEX IF NOT EXISTS idx_rebate_condition_tenant ON rebate_condition(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_condition_uid ON rebate_condition(uid)

-- Indexes for Rebate Contract
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_contract_code_version ON rebate_contract(tenant_id, code, version)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_type_status ON rebate_contract(contract_type_id, status)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_partner_status ON rebate_contract(partner_id, status)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_validity ON rebate_contract(valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_parent_version ON rebate_contract(parent_version_id)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_tenant ON rebate_contract(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_contract_uid ON rebate_contract(uid)

-- Indexes for Rebate Contract Type
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_contract_type_code ON rebate_contract_type(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_type_direction ON rebate_contract_type(direction)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_type_status ON rebate_contract_type(status)
CREATE INDEX IF NOT EXISTS idx_rebate_contract_type_tenant ON rebate_contract_type(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_contract_type_uid ON rebate_contract_type(uid)

-- Indexes for Rebate Eligibility
CREATE INDEX IF NOT EXISTS idx_rebate_eligibility_key_schema_id ON rebate_eligibility(key_schema_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_eligibility_contract_seq ON rebate_eligibility(tenant_id, contract_id, seq)
CREATE INDEX IF NOT EXISTS idx_rebate_eligibility_contract_status ON rebate_eligibility(contract_id, status)
CREATE INDEX IF NOT EXISTS idx_rebate_eligibility_match ON rebate_eligibility(match_level, key_schema_id)
CREATE INDEX IF NOT EXISTS idx_rebate_eligibility_tenant ON rebate_eligibility(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_eligibility_uid ON rebate_eligibility(uid)

-- Indexes for Rebate Settlement
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_settlement_code ON rebate_settlement(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_contract_status ON rebate_settlement(contract_id, status)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_calendar ON rebate_settlement(calendar_id)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_snapshot ON rebate_settlement(snapshot_id)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_credit_invoice ON rebate_settlement(credit_invoice_id)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_tenant ON rebate_settlement(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_settlement_uid ON rebate_settlement(uid)

-- Indexes for Rebate Settlement Calendar
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_calendar_contract_seq ON rebate_settlement_calendar(tenant_id, contract_id, seq)
CREATE INDEX IF NOT EXISTS idx_rebate_calendar_status_exec ON rebate_settlement_calendar(status, execution_date)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_calendar_tenant ON rebate_settlement_calendar(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_settlement_calendar_uid ON rebate_settlement_calendar(uid)

-- Indexes for Rebate Settlement Line
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_line_rate_record_id ON rebate_settlement_line(rate_record_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_settlement_line_no ON rebate_settlement_line(tenant_id, settlement_id, line_no)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_line_item ON rebate_settlement_line(item_id)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_line_category ON rebate_settlement_line(category_id)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_line_tenant ON rebate_settlement_line(tenant_id)

-- Indexes for Rebate Settlement Run
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rebate_settlement_run_no ON rebate_settlement_run(tenant_id, run_no)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_run_exec_status ON rebate_settlement_run(execution_date, status)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_run_contract ON rebate_settlement_run(contract_id)
CREATE INDEX IF NOT EXISTS idx_rebate_settlement_run_tenant ON rebate_settlement_run(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_settlement_run_uid ON rebate_settlement_run(uid)

-- Indexes for Rebate Volume Snapshot
CREATE INDEX IF NOT EXISTS idx_rebate_snapshot_contract_period ON rebate_volume_snapshot(contract_id, contract_version, period_from, period_to)
CREATE INDEX IF NOT EXISTS idx_rebate_snapshot_computed_at ON rebate_volume_snapshot(computed_at)
CREATE INDEX IF NOT EXISTS idx_rebate_volume_snapshot_tenant ON rebate_volume_snapshot(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rebate_volume_snapshot_uid ON rebate_volume_snapshot(uid)

-- Indexes for 资重复审任务
CREATE INDEX IF NOT EXISTS idx_recertification_task_status_due ON recertification_tasks(status, due_date)
CREATE INDEX IF NOT EXISTS idx_recertification_task_holding ON recertification_tasks(holding_id)
CREATE INDEX IF NOT EXISTS idx_recertification_tasks_tenant ON recertification_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_recertification_tasks_uid ON recertification_tasks(uid)

-- Indexes for 招聘需求
CREATE INDEX IF NOT EXISTS idx_recruiting_requisitions_position_id ON recruiting_requisitions(position_id)
CREATE INDEX IF NOT EXISTS idx_recruiting_requisition_status ON recruiting_requisitions(status)
CREATE INDEX IF NOT EXISTS idx_recruiting_requisitions_created_at ON recruiting_requisitions(created_at)
CREATE INDEX IF NOT EXISTS idx_recruiting_requisitions_tenant ON recruiting_requisitions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_recruiting_requisitions_uid ON recruiting_requisitions(uid)

-- Indexes for 行政区划
CREATE UNIQUE INDEX IF NOT EXISTS idx_region_code ON regions(code)
CREATE INDEX IF NOT EXISTS idx_region_parent_id ON regions(parent_id)
CREATE INDEX IF NOT EXISTS idx_region_level ON regions(level)
CREATE INDEX IF NOT EXISTS idx_region_status ON regions(status)
CREATE INDEX IF NOT EXISTS idx_regions_name ON regions(name)

-- Indexes for 回国计划
CREATE INDEX IF NOT EXISTS idx_repatriation_plan_assignment ON repatriation_plans(global_assignment_id)
CREATE INDEX IF NOT EXISTS idx_repatriation_plan_return_date ON repatriation_plans(planned_return_date)
CREATE INDEX IF NOT EXISTS idx_repatriation_plans_tenant ON repatriation_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_repatriation_plans_uid ON repatriation_plans(uid)

-- Indexes for 采购申请
CREATE UNIQUE INDEX IF NOT EXISTS uidx_requisition_no ON requisitions(tenant_id, requisition_no)
CREATE INDEX IF NOT EXISTS idx_requisition_document_type ON requisitions(document_type_id)
CREATE INDEX IF NOT EXISTS idx_requisition_status_requester ON requisitions(status, requester_org_id)
CREATE INDEX IF NOT EXISTS idx_requisition_deliver_need_date ON requisitions(deliver_to_org_id, need_date)
CREATE INDEX IF NOT EXISTS idx_requisitions_tenant ON requisitions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_requisitions_uid ON requisitions(uid)

-- Indexes for 采购申请行
CREATE INDEX IF NOT EXISTS idx_requisition_lines_requisition_id ON requisition_lines(requisition_id)
CREATE INDEX IF NOT EXISTS idx_requisition_lines_uom_id ON requisition_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_requisition_line_no ON requisition_lines(tenant_id, requisition_id, line_no)
CREATE INDEX IF NOT EXISTS idx_requisition_line_item ON requisition_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_requisition_line_requisition_status ON requisition_lines(requisition_id, status)
CREATE INDEX IF NOT EXISTS idx_requisition_line_requested_source ON requisition_lines(requested_source_org_id)
CREATE INDEX IF NOT EXISTS idx_requisition_line_resolved_source ON requisition_lines(resolved_source_org_id)
CREATE INDEX IF NOT EXISTS idx_requisition_line_cost_center ON requisition_lines(cost_center_id)
CREATE INDEX IF NOT EXISTS idx_requisition_lines_tenant ON requisition_lines(tenant_id)

-- Indexes for 资源
CREATE INDEX IF NOT EXISTS idx_resources_calendar_id ON resources(calendar_id)
CREATE INDEX IF NOT EXISTS idx_resources_external_worker_id ON resources(external_worker_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_code ON resources(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_resource_kind ON resources(resource_kind)
CREATE INDEX IF NOT EXISTS idx_resource_org ON resources(org_id)
CREATE INDEX IF NOT EXISTS idx_resource_location ON resources(location_id)
CREATE INDEX IF NOT EXISTS idx_resource_party ON resources(party_id)
CREATE INDEX IF NOT EXISTS idx_resource_person ON resources(person_ref)
CREATE INDEX IF NOT EXISTS idx_resource_active ON resources(is_active)
CREATE INDEX IF NOT EXISTS idx_resource_equipment_group ON resources(transport_equipment_group_id)
CREATE INDEX IF NOT EXISTS idx_resources_name ON resources(name)
CREATE INDEX IF NOT EXISTS idx_resources_tenant ON resources(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resources_uid ON resources(uid)

-- Indexes for 资源分配
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_assignment ON resource_assignments(tenant_id, work_order_operation_id, resource_id, planned_start)
CREATE INDEX IF NOT EXISTS idx_resource_assignment_resource ON resource_assignments(resource_id)
CREATE INDEX IF NOT EXISTS idx_resource_assignment_operation ON resource_assignments(work_order_operation_id)
CREATE INDEX IF NOT EXISTS idx_resource_assignments_tenant ON resource_assignments(tenant_id)

-- Indexes for 资源可用性例外
CREATE INDEX IF NOT EXISTS idx_resource_availabilities_org_id ON resource_availabilities(org_id)
CREATE INDEX IF NOT EXISTS idx_resource_availability_resource ON resource_availabilities(resource_id)
CREATE INDEX IF NOT EXISTS idx_resource_availability_window ON resource_availabilities(start_at)
CREATE INDEX IF NOT EXISTS idx_resource_availabilities_tenant ON resource_availabilities(tenant_id)

-- Indexes for 资源能力
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_capability ON resource_capabilities(tenant_id, resource_id, skill_id, valid_from)
CREATE INDEX IF NOT EXISTS idx_resource_capability_resource ON resource_capabilities(resource_id)
CREATE INDEX IF NOT EXISTS idx_resource_capability_skill ON resource_capabilities(skill_id)
CREATE INDEX IF NOT EXISTS idx_resource_capabilities_tenant ON resource_capabilities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resource_capabilities_uid ON resource_capabilities(uid)

-- Indexes for 资源产能
CREATE INDEX IF NOT EXISTS idx_resource_capacities_resource_id ON resource_capacities(resource_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_capacity ON resource_capacities(tenant_id, resource_id, resource_group_id, capacity_category, valid_from)
CREATE INDEX IF NOT EXISTS idx_resource_capacity_group ON resource_capacities(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_resource_capacity_uom ON resource_capacities(capacity_uom_id)
CREATE INDEX IF NOT EXISTS idx_resource_capacity_validity ON resource_capacities(valid_from)
CREATE INDEX IF NOT EXISTS idx_resource_capacities_tenant ON resource_capacities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resource_capacities_uid ON resource_capacities(uid)

-- Indexes for 资源组
CREATE INDEX IF NOT EXISTS idx_resource_groups_location_id ON resource_groups(location_id)
CREATE INDEX IF NOT EXISTS idx_resource_groups_calendar_id ON resource_groups(calendar_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_group_code ON resource_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_resource_group_parent ON resource_groups(parent_group_id)
CREATE INDEX IF NOT EXISTS idx_resource_group_org ON resource_groups(org_id)
CREATE INDEX IF NOT EXISTS idx_resource_group_kind ON resource_groups(group_kind)
CREATE INDEX IF NOT EXISTS idx_resource_group_active ON resource_groups(is_active)
CREATE INDEX IF NOT EXISTS idx_resource_groups_name ON resource_groups(name)
CREATE INDEX IF NOT EXISTS idx_resource_groups_tenant ON resource_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resource_groups_uid ON resource_groups(uid)

-- Indexes for 资源组成员
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_group_member ON resource_group_members(tenant_id, group_id, resource_id)
CREATE INDEX IF NOT EXISTS idx_resource_group_member_resource ON resource_group_members(resource_id)
CREATE INDEX IF NOT EXISTS idx_resource_group_member_group ON resource_group_members(group_id)
CREATE INDEX IF NOT EXISTS idx_resource_group_members_priority ON resource_group_members(priority)
CREATE INDEX IF NOT EXISTS idx_resource_group_members_tenant ON resource_group_members(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resource_group_members_uid ON resource_group_members(uid)

-- Indexes for 资源费率
CREATE INDEX IF NOT EXISTS idx_resource_rates_resource_id ON resource_rates(resource_id)
CREATE INDEX IF NOT EXISTS idx_resource_rates_resource_group_id ON resource_rates(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_resource_rates_location_id ON resource_rates(location_id)
CREATE INDEX IF NOT EXISTS idx_resource_rates_currency_id ON resource_rates(currency_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_rate_resource ON resource_rates(tenant_id, resource_id, rate_purpose, valid_from)
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_rate_group ON resource_rates(tenant_id, resource_group_id, rate_purpose, valid_from)
CREATE INDEX IF NOT EXISTS idx_resource_rate_purpose ON resource_rates(rate_purpose)
CREATE INDEX IF NOT EXISTS idx_resource_rate_org ON resource_rates(org_id)
CREATE INDEX IF NOT EXISTS idx_resource_rate_validity ON resource_rates(valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_resource_rates_tenant ON resource_rates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resource_rates_uid ON resource_rates(uid)

-- Indexes for 资源区域分配
CREATE INDEX IF NOT EXISTS idx_resource_territory_assignments_resource_id ON resource_territory_assignments(resource_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_resource_territory_assignment ON resource_territory_assignments(tenant_id, resource_id, resource_group_id, territory_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_resource_territory_assignment_group ON resource_territory_assignments(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_resource_territory_assignment_territory ON resource_territory_assignments(territory_id)
CREATE INDEX IF NOT EXISTS idx_resource_territory_assignments_tenant ON resource_territory_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_resource_territory_assignments_uid ON resource_territory_assignments(uid)

-- Indexes for POS 支付行
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_payment_external_ref ON retail_payments(tenant_id, tender_type, external_ref) WHERE external_ref IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_payment_line_no ON retail_payments(tenant_id, transaction_id, line_no)
CREATE INDEX IF NOT EXISTS ix_retail_payment_transaction_direction ON retail_payments(transaction_id, direction)
CREATE INDEX IF NOT EXISTS ix_retail_payment_tender ON retail_payments(tender_type)
CREATE INDEX IF NOT EXISTS ix_retail_payment_original ON retail_payments(original_payment_id)
CREATE INDEX IF NOT EXISTS ix_retail_payment_retail_return ON retail_payments(retail_return_id)
CREATE INDEX IF NOT EXISTS idx_retail_payments_tenant ON retail_payments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_payments_uid ON retail_payments(uid)

-- Indexes for POS 退货单
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_no ON retail_returns(tenant_id, store_id, return_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_offline_key ON retail_returns(tenant_id, store_id, device_id, local_seq)
CREATE INDEX IF NOT EXISTS ix_retail_return_original_transaction ON retail_returns(original_transaction_id)
CREATE INDEX IF NOT EXISTS ix_retail_return_store_date ON retail_returns(store_id, business_date)
CREATE INDEX IF NOT EXISTS ix_retail_return_status ON retail_returns(status)
CREATE INDEX IF NOT EXISTS ix_retail_return_original_store ON retail_returns(original_store_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_exchange_txn ON retail_returns(tenant_id, exchange_transaction_id) WHERE exchange_transaction_id IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_reversal_of ON retail_returns(tenant_id, reversal_of_return_id) WHERE reversal_of_return_id IS NOT NULL
CREATE INDEX IF NOT EXISTS ix_retail_return_approval_request ON retail_returns(approval_request_id)
CREATE INDEX IF NOT EXISTS idx_retail_returns_occurred_at ON retail_returns(occurred_at)
CREATE INDEX IF NOT EXISTS idx_retail_returns_tenant ON retail_returns(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_returns_uid ON retail_returns(uid)

-- Indexes for POS 退货行
CREATE INDEX IF NOT EXISTS idx_retail_return_lines_retail_return_id ON retail_return_lines(retail_return_id)
CREATE INDEX IF NOT EXISTS idx_retail_return_lines_uom_id ON retail_return_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_retail_return_lines_tax_code_id ON retail_return_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_return_line_no ON retail_return_lines(tenant_id, retail_return_id, line_no)
CREATE INDEX IF NOT EXISTS ix_retail_return_line_original ON retail_return_lines(original_line_id)
CREATE INDEX IF NOT EXISTS ix_retail_return_line_item ON retail_return_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_retail_return_lines_tenant ON retail_return_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_return_lines_uid ON retail_return_lines(uid)

-- Indexes for POS 交易
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_receipt ON retail_transactions(tenant_id, store_id, receipt_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_offline_key ON retail_transactions(tenant_id, store_id, device_id, local_seq)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_store_date ON retail_transactions(store_id, business_date)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_offline ON retail_transactions(store_id, is_offline, business_date)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_shift ON retail_transactions(shift_id)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_status ON retail_transactions(status)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_posting ON retail_transactions(posting_state)
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_reversal ON retail_transactions(tenant_id, reversal_of_transaction_id) WHERE reversal_of_transaction_id IS NOT NULL
CREATE INDEX IF NOT EXISTS ix_retail_transaction_occurred ON retail_transactions(occurred_at)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_member ON retail_transactions(member_ref, business_date)
CREATE INDEX IF NOT EXISTS idx_retail_transactions_tenant ON retail_transactions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_transactions_uid ON retail_transactions(uid)

-- Indexes for POS 交易折扣
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_discount_key ON retail_transaction_discounts(tenant_id, transaction_id, line_no, source)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_discount_line ON retail_transaction_discounts(transaction_id, line_no)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_discount_promotion ON retail_transaction_discounts(promotion_id)
CREATE INDEX IF NOT EXISTS idx_retail_transaction_discounts_tenant ON retail_transaction_discounts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_transaction_discounts_uid ON retail_transaction_discounts(uid)

-- Indexes for POS 交易行
CREATE INDEX IF NOT EXISTS idx_retail_transaction_lines_uom_id ON retail_transaction_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_retail_transaction_lines_tax_code_id ON retail_transaction_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_retail_transaction_line_no ON retail_transaction_lines(tenant_id, transaction_id, line_no)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_line_transaction ON retail_transaction_lines(transaction_id)
CREATE INDEX IF NOT EXISTS ix_retail_transaction_line_item ON retail_transaction_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_retail_transaction_lines_tenant ON retail_transaction_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_retail_transaction_lines_uid ON retail_transaction_lines(uid)

-- Indexes for 自定义字段
CREATE UNIQUE INDEX IF NOT EXISTS uq_rule_custom_field_object_field ON rule_custom_fields(tenant_id, object_id, field_id)
CREATE INDEX IF NOT EXISTS idx_rule_custom_field_lookup ON rule_custom_fields(object_id, status)
CREATE INDEX IF NOT EXISTS idx_rule_custom_fields_tenant ON rule_custom_fields(tenant_id)

-- Indexes for 规则命中日志
CREATE UNIQUE INDEX IF NOT EXISTS uidx_rule_hit_trace ON rule_hit_logs(tenant_id, trace_key, rule_id, rule_version)
CREATE INDEX IF NOT EXISTS idx_rule_hit_biz ON rule_hit_logs(biz_object_type, biz_object_id)
CREATE INDEX IF NOT EXISTS idx_rule_hit_type_time ON rule_hit_logs(rule_type, decided_at)
CREATE INDEX IF NOT EXISTS idx_rule_hit_logs_id ON rule_hit_logs(id)
CREATE INDEX IF NOT EXISTS idx_rule_hit_logs_tenant ON rule_hit_logs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_rule_hit_logs_uid ON rule_hit_logs(uid)

-- Indexes for 规则挂起
CREATE INDEX IF NOT EXISTS idx_holds_active ON holds(object_type, record_id) WHERE released_at IS NULL
CREATE UNIQUE INDEX IF NOT EXISTS uq_holds_active ON holds(tenant_id, object_type, record_id, rule_key) WHERE released_at IS NULL
CREATE INDEX IF NOT EXISTS idx_holds_tenant ON holds(tenant_id)

-- Indexes for 规则判定轨迹
CREATE INDEX IF NOT EXISTS idx_rule_traces_rule_created ON rule_traces(rule_key, created_at)
CREATE INDEX IF NOT EXISTS idx_rule_traces_object ON rule_traces(object_type, object_id)
CREATE INDEX IF NOT EXISTS idx_rule_traces_trace_id ON rule_traces(trace_id)
CREATE INDEX IF NOT EXISTS idx_rule_traces_tenant ON rule_traces(tenant_id)

-- Indexes for 安全作业许可
CREATE UNIQUE INDEX IF NOT EXISTS uk_safety_permit_holder_code_scope_from ON safety_permits(tenant_id, holder_party_id, compliance_code, scope_type, scope_id, valid_from)
CREATE INDEX IF NOT EXISTS idx_safety_permit_holder_code ON safety_permits(holder_party_id, compliance_code)
CREATE INDEX IF NOT EXISTS idx_safety_permit_scope ON safety_permits(scope_type, scope_id)
CREATE INDEX IF NOT EXISTS idx_safety_permit_valid_to ON safety_permits(valid_to)
CREATE INDEX IF NOT EXISTS idx_safety_permits_tenant ON safety_permits(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_safety_permits_uid ON safety_permits(uid)

-- Indexes for 销售员
CREATE INDEX IF NOT EXISTS idx_salespersons_party_id ON salespersons(party_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_salesperson_code ON salespersons(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_salesperson_user ON salespersons(user_id)
CREATE INDEX IF NOT EXISTS idx_salespersons_name ON salespersons(name)
CREATE INDEX IF NOT EXISTS idx_salespersons_tenant ON salespersons(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_salespersons_uid ON salespersons(uid)

-- Indexes for 销售员区域分配
CREATE INDEX IF NOT EXISTS idx_salesperson_territory_assignments_salesperson_id ON salesperson_territory_assignments(salesperson_id)
CREATE INDEX IF NOT EXISTS idx_salesperson_territory_assignments_territory_id ON salesperson_territory_assignments(territory_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sta_triple ON salesperson_territory_assignments(tenant_id, salesperson_id, territory_id, effective_from)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sta_primary ON salesperson_territory_assignments(tenant_id, salesperson_id, effective_from) WHERE is_primary = 1
CREATE INDEX IF NOT EXISTS idx_salesperson_territory_assignments_tenant ON salesperson_territory_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_salesperson_territory_assignments_uid ON salesperson_territory_assignments(uid)

-- Indexes for 销售合同
CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_contract_no ON sales_contracts(tenant_id, contract_no)
CREATE INDEX IF NOT EXISTS idx_sales_contract_customer ON sales_contracts(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_sales_contract_status ON sales_contracts(status)
CREATE INDEX IF NOT EXISTS idx_sales_contract_previous ON sales_contracts(previous_contract_id)
CREATE INDEX IF NOT EXISTS idx_sales_contract_strategic ON sales_contracts(strategic_contract_id)
CREATE INDEX IF NOT EXISTS idx_sales_contracts_contract_date ON sales_contracts(contract_date)
CREATE INDEX IF NOT EXISTS idx_sales_contracts_tenant ON sales_contracts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sales_contracts_uid ON sales_contracts(uid)

-- Indexes for 销售合同行
CREATE INDEX IF NOT EXISTS idx_sales_contract_lines_uom_id ON sales_contract_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_sales_contract_lines_tax_code_id ON sales_contract_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_contract_line_no ON sales_contract_lines(tenant_id, contract_id, line_no)
CREATE INDEX IF NOT EXISTS idx_sales_contract_line_contract ON sales_contract_lines(contract_id)
CREATE INDEX IF NOT EXISTS idx_sales_contract_line_item ON sales_contract_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_sales_contract_lines_tenant ON sales_contract_lines(tenant_id)

-- Indexes for 合同期次计划
CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_contract_schedule_period ON sales_contract_schedules(tenant_id, contract_line_id, period_from)
CREATE INDEX IF NOT EXISTS idx_sales_contract_schedule_line ON sales_contract_schedules(contract_line_id)
CREATE INDEX IF NOT EXISTS idx_sales_contract_schedules_tenant ON sales_contract_schedules(tenant_id)

-- Indexes for 销售订单
CREATE INDEX IF NOT EXISTS idx_sales_orders_customer_account_id ON sales_orders(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_sales_orders_salesperson_id ON sales_orders(salesperson_id)
CREATE INDEX IF NOT EXISTS idx_sales_orders_org_id ON sales_orders(org_id)
CREATE INDEX IF NOT EXISTS idx_sales_orders_currency_id ON sales_orders(currency_id)
CREATE INDEX IF NOT EXISTS idx_sales_orders_payment_term_id ON sales_orders(payment_term_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_no ON sales_orders(tenant_id, order_no)
CREATE INDEX IF NOT EXISTS idx_sales_order_customer_date ON sales_orders(customer_account_id, order_date)
CREATE INDEX IF NOT EXISTS idx_sales_order_sales_org_date ON sales_orders(sales_org_id, order_date)
CREATE INDEX IF NOT EXISTS idx_sales_order_status ON sales_orders(status)
CREATE INDEX IF NOT EXISTS idx_sales_order_document_type ON sales_orders(document_type_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_territory ON sales_orders(territory_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_project ON sales_orders(project_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_contract ON sales_orders(contract_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_source_po ON sales_orders(tenant_id, source_purchase_order_id) WHERE source_purchase_order_id IS NOT NULL
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_source_no ON sales_orders(tenant_id, order_source, source_order_no) WHERE source_order_no IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_sales_orders_tenant ON sales_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sales_orders_uid ON sales_orders(uid)

-- Indexes for 开票计划
CREATE UNIQUE INDEX IF NOT EXISTS uq_sales_order_billing_plans_line_no ON sales_order_billing_plans(tenant_id, order_line_id, plan_no)
CREATE INDEX IF NOT EXISTS idx_sales_order_billing_plans_status_due ON sales_order_billing_plans(billing_status, due_date)
CREATE INDEX IF NOT EXISTS idx_sales_order_billing_plans_tenant ON sales_order_billing_plans(tenant_id)

-- Indexes for 销售订单行
CREATE INDEX IF NOT EXISTS idx_sales_order_lines_uom_id ON sales_order_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_lines_tax_code_id ON sales_order_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_line_no ON sales_order_lines(tenant_id, order_id, line_no)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_item ON sales_order_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_order_status ON sales_order_lines(order_id, status)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_parent ON sales_order_lines(parent_line_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_reference ON sales_order_lines(reference_line_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_configuration ON sales_order_lines(configuration_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_line_component ON sales_order_lines(tenant_id, parent_line_id, component_no)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_project ON sales_order_lines(project_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_line_contract ON sales_order_lines(contract_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_line_source_po_line ON sales_order_lines(tenant_id, source_purchase_order_line_id) WHERE source_purchase_order_line_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_sales_order_lines_tenant ON sales_order_lines(tenant_id)

-- Indexes for 订单计划行
CREATE UNIQUE INDEX IF NOT EXISTS uq_schedule_line_kind_no ON sales_order_schedules(tenant_id, line_id, schedule_kind, schedule_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_schedule_service_visit ON sales_order_schedules(tenant_id, line_id, service_visit_no) WHERE schedule_kind = 'service' AND service_visit_no IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_schedule_order ON sales_order_schedules(order_id)
CREATE INDEX IF NOT EXISTS idx_schedule_line ON sales_order_schedules(line_id)
CREATE INDEX IF NOT EXISTS idx_schedule_project ON sales_order_schedules(project_id)
CREATE INDEX IF NOT EXISTS idx_sales_order_schedules_tenant ON sales_order_schedules(tenant_id)

-- Indexes for 销售报价单
CREATE INDEX IF NOT EXISTS idx_sales_quotations_customer_account_id ON sales_quotations(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotations_salesperson_id ON sales_quotations(salesperson_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotations_org_id ON sales_quotations(org_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotations_currency_id ON sales_quotations(currency_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotations_payment_term_id ON sales_quotations(payment_term_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_no ON sales_quotations(tenant_id, quote_no)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_customer_date ON sales_quotations(customer_account_id, quote_date)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_sales_org_date ON sales_quotations(sales_org_id, quote_date)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_status ON sales_quotations(status)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_document_type ON sales_quotations(document_type_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_territory ON sales_quotations(territory_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_project ON sales_quotations(project_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_revised_from ON sales_quotations(tenant_id, revised_from_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotations_tenant ON sales_quotations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sales_quotations_uid ON sales_quotations(uid)

-- Indexes for 销售报价转化记录
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_conversion_order ON sales_quotation_conversions(tenant_id, order_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_conversion_quote ON sales_quotation_conversions(quote_id, converted_at)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_conversions_tenant ON sales_quotation_conversions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sales_quotation_conversions_uid ON sales_quotation_conversions(uid)

-- Indexes for 销售报价单行
CREATE INDEX IF NOT EXISTS idx_sales_quotation_lines_uom_id ON sales_quotation_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_lines_tax_code_id ON sales_quotation_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_quotation_line_no ON sales_quotation_lines(tenant_id, quote_id, line_no)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_item ON sales_quotation_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_quote_status ON sales_quotation_lines(quote_id, status)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_parent ON sales_quotation_lines(parent_line_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_configuration ON sales_quotation_lines(configuration_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_source_equipment ON sales_quotation_lines(source_equipment_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_line_type ON sales_quotation_lines(line_type_id)
CREATE INDEX IF NOT EXISTS idx_sales_quotation_lines_tenant ON sales_quotation_lines(tenant_id)

-- Indexes for AQL 抽样方案
CREATE UNIQUE INDEX IF NOT EXISTS uq_sampling_plan_interval ON sampling_plans(tenant_id, standard_code, standard_edition, inspection_level, aql, lot_qty_min)
CREATE INDEX IF NOT EXISTS ix_sampling_plan_lookup ON sampling_plans(standard_code, standard_edition, inspection_level, aql, status)
CREATE INDEX IF NOT EXISTS idx_sampling_plans_tenant ON sampling_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sampling_plans_uid ON sampling_plans(uid)

-- Indexes for 门禁与权限
CREATE UNIQUE INDEX IF NOT EXISTS uq_security_access_no ON security_accesses(tenant_id, access_no)
CREATE INDEX IF NOT EXISTS idx_security_access_worker ON security_accesses(external_worker_id)
CREATE INDEX IF NOT EXISTS idx_security_access_status ON security_accesses(status)
CREATE INDEX IF NOT EXISTS idx_security_access_worker_status ON security_accesses(external_worker_id, status)
CREATE INDEX IF NOT EXISTS idx_security_accesses_tenant ON security_accesses(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_security_accesses_uid ON security_accesses(uid)

-- Indexes for 安全成员例外
CREATE INDEX IF NOT EXISTS idx_security_member_exception_user_org ON security_member_exception(user_id, org_id)
CREATE INDEX IF NOT EXISTS idx_security_member_exception_expires_at ON security_member_exception(expires_at)
CREATE INDEX IF NOT EXISTS idx_security_member_exception_tenant ON security_member_exception(tenant_id)

-- Indexes for 自助申请载荷
CREATE UNIQUE INDEX IF NOT EXISTS uidx_self_service_request_payload_line ON self_service_request_payloads(tenant_id, request_line_id)
CREATE INDEX IF NOT EXISTS idx_self_service_request_payloads_tenant ON self_service_request_payloads(tenant_id)

-- Indexes for 序列号
CREATE INDEX IF NOT EXISTS idx_serial_numbers_item_id ON serial_numbers(item_id)
CREATE INDEX IF NOT EXISTS idx_serial_numbers_org_id ON serial_numbers(org_id)
CREATE INDEX IF NOT EXISTS idx_serial_numbers_batch_id ON serial_numbers(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_serial_number ON serial_numbers(tenant_id, item_id, org_id, serial_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_serial_uii ON serial_numbers(tenant_id, uii) WHERE uii IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_serial_org_item ON serial_numbers(org_id, item_id)
CREATE INDEX IF NOT EXISTS idx_serial_parent ON serial_numbers(parent_serial_id)
CREATE INDEX IF NOT EXISTS idx_serial_status ON serial_numbers(usage_status)
CREATE INDEX IF NOT EXISTS idx_serial_numbers_tenant ON serial_numbers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_serial_numbers_uid ON serial_numbers(uid)

-- Indexes for 序列号事件
CREATE INDEX IF NOT EXISTS idx_serial_tx_serial_date ON serial_transactions(serial_id, txn_date)
CREATE INDEX IF NOT EXISTS idx_serial_tx_inv_tx ON serial_transactions(inventory_transaction_id)
CREATE INDEX IF NOT EXISTS idx_serial_tx_doc ON serial_transactions(doc_type, doc_id)
CREATE INDEX IF NOT EXISTS idx_serial_transactions_tenant ON serial_transactions(tenant_id)

-- Indexes for 服务目录项
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_catalog_item_code ON service_catalog_items(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_service_catalog_item_status ON service_catalog_items(status)
CREATE INDEX IF NOT EXISTS idx_service_catalog_item_provider ON service_catalog_items(default_provider_org_id)
CREATE INDEX IF NOT EXISTS idx_service_catalog_item_queue ON service_catalog_items(default_queue_id)
CREATE INDEX IF NOT EXISTS idx_service_catalog_item_mode_kind ON service_catalog_items(request_mode, request_kind)
CREATE INDEX IF NOT EXISTS idx_service_catalog_items_name ON service_catalog_items(name)
CREATE INDEX IF NOT EXISTS idx_service_catalog_items_tenant ON service_catalog_items(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_service_catalog_items_uid ON service_catalog_items(uid)

-- Indexes for 服务事件
CREATE INDEX IF NOT EXISTS idx_service_events_work_order_id ON service_events(work_order_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_event_dedupe ON service_events(tenant_id, dedupe_key)
CREATE INDEX IF NOT EXISTS idx_service_event_work_order ON service_events(work_order_id, occurred_at)
CREATE INDEX IF NOT EXISTS idx_service_event_subject ON service_events(subject_type, subject_id, occurred_at)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_event_idempotency ON service_events(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS idx_service_events_tenant ON service_events(tenant_id)

-- Indexes for 共享服务质检计划
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_quality_plan_code ON service_quality_plans(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_service_quality_plan_catalog ON service_quality_plans(catalog_item_id)
CREATE INDEX IF NOT EXISTS idx_service_quality_plan_provider ON service_quality_plans(provider_org_id)
CREATE INDEX IF NOT EXISTS idx_service_quality_plans_name ON service_quality_plans(name)
CREATE INDEX IF NOT EXISTS idx_service_quality_plans_tenant ON service_quality_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_service_quality_plans_uid ON service_quality_plans(uid)

-- Indexes for 服务请求
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_request_no ON service_requests(tenant_id, request_no)
CREATE INDEX IF NOT EXISTS idx_service_request_status_requester ON service_requests(status, requester_org_id)
CREATE INDEX IF NOT EXISTS idx_service_request_provider_status ON service_requests(provider_org_id, status)
CREATE INDEX IF NOT EXISTS idx_service_request_need_date ON service_requests(need_date)
CREATE INDEX IF NOT EXISTS idx_service_request_document_type ON service_requests(document_type_id)
CREATE INDEX IF NOT EXISTS idx_service_request_related_source ON service_requests(related_source_type, related_source_id)
CREATE INDEX IF NOT EXISTS idx_service_requests_title ON service_requests(title)
CREATE INDEX IF NOT EXISTS idx_service_requests_tenant ON service_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_service_requests_uid ON service_requests(uid)

-- Indexes for 服务请求行
CREATE INDEX IF NOT EXISTS idx_service_request_lines_uom_id ON service_request_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_request_line_no ON service_request_lines(tenant_id, request_id, line_no)
CREATE INDEX IF NOT EXISTS idx_service_request_line_catalog ON service_request_lines(catalog_item_id)
CREATE INDEX IF NOT EXISTS idx_service_request_line_item ON service_request_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_service_request_line_request_status ON service_request_lines(request_id, status)
CREATE INDEX IF NOT EXISTS idx_service_request_lines_tenant ON service_request_lines(tenant_id)

-- Indexes for 班次
CREATE UNIQUE INDEX IF NOT EXISTS uq_shift_code ON shifts(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_shift_org ON shifts(org_id)
CREATE INDEX IF NOT EXISTS idx_shift_validity ON shifts(valid_from)
CREATE INDEX IF NOT EXISTS idx_shifts_name ON shifts(name)
CREATE INDEX IF NOT EXISTS idx_shifts_tenant ON shifts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_shifts_uid ON shifts(uid)

-- Indexes for 签署文件
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_document ON signature_documents(tenant_id, request_id, source_attachment_id, version_no)
CREATE INDEX IF NOT EXISTS ix_signature_document_source ON signature_documents(source_attachment_id)
CREATE INDEX IF NOT EXISTS idx_signature_documents_tenant ON signature_documents(tenant_id)

-- Indexes for 签署事件
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_event_provider ON signature_events(tenant_id, provider_id, provider_event_id)
CREATE INDEX IF NOT EXISTS ix_signature_event_request ON signature_events(request_id, id)
CREATE INDEX IF NOT EXISTS ix_signature_event_type ON signature_events(event_type, occurred_at)
CREATE INDEX IF NOT EXISTS idx_signature_events_tenant ON signature_events(tenant_id)

-- Indexes for 签署证据包
CREATE INDEX IF NOT EXISTS ix_signature_evidence_request ON signature_evidence_bundles(request_id, created_at)
CREATE INDEX IF NOT EXISTS ix_signature_evidence_status ON signature_evidence_bundles(status, created_at)
CREATE INDEX IF NOT EXISTS idx_signature_evidence_bundles_tenant ON signature_evidence_bundles(tenant_id)

-- Indexes for 签署参与方
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_participant_role_email ON signature_participants(tenant_id, request_id, role, email)
CREATE INDEX IF NOT EXISTS ix_signature_participant_order ON signature_participants(request_id, order_no)
CREATE INDEX IF NOT EXISTS idx_signature_participants_tenant ON signature_participants(tenant_id)

-- Indexes for 签署服务商
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_provider_code ON signature_providers(tenant_id, code)
CREATE INDEX IF NOT EXISTS ix_signature_provider_active ON signature_providers(is_active)
CREATE INDEX IF NOT EXISTS idx_signature_providers_tenant ON signature_providers(tenant_id)

-- Indexes for 签署请求
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_request_no ON signature_requests(tenant_id, request_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_provider_request ON signature_requests(tenant_id, provider_id, provider_request_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_idempotency ON signature_requests(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS ix_signature_request_bo ON signature_requests(business_object_type, business_object_id)
CREATE INDEX IF NOT EXISTS ix_signature_request_status ON signature_requests(status, created_at)
CREATE INDEX IF NOT EXISTS idx_signature_requests_tenant ON signature_requests(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_signature_requests_uid ON signature_requests(uid)

-- Indexes for 签署任务
CREATE UNIQUE INDEX IF NOT EXISTS uq_signature_task ON signature_tasks(tenant_id, request_id, participant_id, document_id, action)
CREATE INDEX IF NOT EXISTS ix_signature_task_seq ON signature_tasks(request_id, seq)
CREATE INDEX IF NOT EXISTS ix_signature_task_status ON signature_tasks(status, created_at)
CREATE INDEX IF NOT EXISTS idx_signature_tasks_tenant ON signature_tasks(tenant_id)

-- Indexes for 技能
CREATE UNIQUE INDEX IF NOT EXISTS uq_skill_code ON skills(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_skill_parent ON skills(parent_id)
CREATE INDEX IF NOT EXISTS idx_skill_category ON skills(category)
CREATE INDEX IF NOT EXISTS idx_skill_status ON skills(status)
CREATE INDEX IF NOT EXISTS idx_skills_name ON skills(name)
CREATE INDEX IF NOT EXISTS idx_skills_tenant ON skills(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_skills_uid ON skills(uid)

-- Indexes for 技能别名
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_alias_skill_norm ON skill_aliases(tenant_id, skill_id, normalized_alias)
CREATE INDEX IF NOT EXISTS idx_skill_alias_norm ON skill_aliases(normalized_alias)
CREATE INDEX IF NOT EXISTS idx_skill_aliases_id ON skill_aliases(id)
CREATE INDEX IF NOT EXISTS idx_skill_aliases_tenant ON skill_aliases(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_aliases_uid ON skill_aliases(uid)

-- Indexes for 技能外部映射
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_ext_map ON skill_external_mappings(tenant_id, skill_id, taxonomy, external_code)
CREATE INDEX IF NOT EXISTS idx_skill_external_mappings_external_name ON skill_external_mappings(external_name)
CREATE INDEX IF NOT EXISTS idx_skill_external_mappings_id ON skill_external_mappings(id)
CREATE INDEX IF NOT EXISTS idx_skill_external_mappings_tenant ON skill_external_mappings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_external_mappings_uid ON skill_external_mappings(uid)

-- Indexes for 技能等级描述
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_proficiency_skill_level ON skill_proficiency_levels(tenant_id, skill_id, level)
CREATE INDEX IF NOT EXISTS idx_skill_proficiency_levels_label ON skill_proficiency_levels(label)
CREATE INDEX IF NOT EXISTS idx_skill_proficiency_levels_tenant ON skill_proficiency_levels(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_proficiency_levels_uid ON skill_proficiency_levels(uid)

-- Indexes for 技能关系
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_relation_pair ON skill_relations(tenant_id, from_skill_id, to_skill_id, relation_type)
CREATE INDEX IF NOT EXISTS idx_skill_relation_from ON skill_relations(from_skill_id)
CREATE INDEX IF NOT EXISTS idx_skill_relation_to ON skill_relations(to_skill_id)
CREATE INDEX IF NOT EXISTS idx_skill_relations_id ON skill_relations(id)
CREATE INDEX IF NOT EXISTS idx_skill_relations_tenant ON skill_relations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_relations_uid ON skill_relations(uid)

-- Indexes for 技能要求
CREATE INDEX IF NOT EXISTS idx_skill_requirement_skill ON skill_requirements(skill_id)
CREATE INDEX IF NOT EXISTS idx_skill_requirement_scope ON skill_requirements(scope_type, scope_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_skill_requirement_scope ON skill_requirements(tenant_id, skill_id, scope_type, scope_id, effective_start_date)
CREATE INDEX IF NOT EXISTS idx_skill_requirements_tenant ON skill_requirements(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_skill_requirements_uid ON skill_requirements(uid)

-- Indexes for SLA 覆盖
CREATE INDEX IF NOT EXISTS idx_sla_coverages_calendar_id ON sla_coverages(calendar_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sla_coverage_name ON sla_coverages(tenant_id, name)
CREATE INDEX IF NOT EXISTS idx_sla_coverage_org ON sla_coverages(org_id)
CREATE INDEX IF NOT EXISTS idx_sla_coverage_active ON sla_coverages(active)
CREATE INDEX IF NOT EXISTS idx_sla_coverages_tenant ON sla_coverages(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sla_coverages_uid ON sla_coverages(uid)

-- Indexes for SLA 覆盖规则
CREATE INDEX IF NOT EXISTS idx_sla_coverage_rule_coverage ON sla_coverage_rules(coverage_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sla_coverage_rule ON sla_coverage_rules(tenant_id, coverage_id, severity, channel)
CREATE INDEX IF NOT EXISTS idx_sla_coverage_rules_seq ON sla_coverage_rules(seq)
CREATE INDEX IF NOT EXISTS idx_sla_coverage_rules_tenant ON sla_coverage_rules(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sla_coverage_rules_uid ON sla_coverage_rules(uid)

-- Indexes for SLA 里程碑
CREATE INDEX IF NOT EXISTS idx_sla_milestone_work_order ON sla_milestones(work_order_id)
CREATE INDEX IF NOT EXISTS idx_sla_milestone_project ON sla_milestones(project_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sla_milestone ON sla_milestones(tenant_id, work_order_id, milestone_type)
CREATE UNIQUE INDEX IF NOT EXISTS uq_sla_milestone_subject ON sla_milestones(tenant_id, subject_type, subject_id, milestone_type, agreement_level)
CREATE INDEX IF NOT EXISTS idx_sla_milestone_subject ON sla_milestones(subject_type, subject_id)
CREATE INDEX IF NOT EXISTS idx_sla_milestones_due_at ON sla_milestones(due_at)
CREATE INDEX IF NOT EXISTS idx_sla_milestones_tenant ON sla_milestones(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_sla_milestones_uid ON sla_milestones(uid)

-- Indexes for 参保城市
CREATE UNIQUE INDEX IF NOT EXISTS ux_social_insurance_city_code_effective ON social_insurance_cities(tenant_id, code, effective_from)
CREATE INDEX IF NOT EXISTS idx_social_insurance_city_status ON social_insurance_cities(status)
CREATE INDEX IF NOT EXISTS idx_social_insurance_cities_name ON social_insurance_cities(name)
CREATE INDEX IF NOT EXISTS idx_social_insurance_cities_tenant ON social_insurance_cities(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_social_insurance_cities_uid ON social_insurance_cities(uid)

-- Indexes for 供应方式策略
CREATE INDEX IF NOT EXISTS idx_sourcing_mode_policies_item_group_id ON sourcing_mode_policies(item_group_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_mode_policies_item_id ON sourcing_mode_policies(item_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_mode_key ON sourcing_mode_policies(item_group_id, item_id, org_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_mode_org ON sourcing_mode_policies(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sourcing_mode_policies_item_group_id_item_id_org_id ON sourcing_mode_policies(tenant_id, item_group_id, item_id, org_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_mode_policies_tenant ON sourcing_mode_policies(tenant_id)

-- Indexes for 供应来源规则
CREATE UNIQUE INDEX IF NOT EXISTS idx_sourcing_rule_code ON sourcing_rules(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_sourcing_rule_status_usage ON sourcing_rules(status, rule_usage)
CREATE INDEX IF NOT EXISTS idx_sourcing_rules_name ON sourcing_rules(name)
CREATE INDEX IF NOT EXISTS idx_sourcing_rules_tenant ON sourcing_rules(tenant_id)

-- Indexes for 供应来源规则分配
CREATE INDEX IF NOT EXISTS idx_sourcing_assign_rule ON sourcing_rule_assignments(rule_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_assign_scope ON sourcing_rule_assignments(scope_type, scope_ref_id, dest_org_id, dest_location_id, status)
CREATE INDEX IF NOT EXISTS idx_sourcing_assign_rank ON sourcing_rule_assignments(specificity_rank, seq)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sourcing_rule_assignments_rule_id_scope_type_scope_ref_id_dest_org_id ON sourcing_rule_assignments(tenant_id, rule_id, scope_type, scope_ref_id, dest_org_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_rule_assignments_tenant ON sourcing_rule_assignments(tenant_id)

-- Indexes for 供应来源行
CREATE UNIQUE INDEX IF NOT EXISTS idx_sourcing_line_rule_seq ON sourcing_rule_lines(tenant_id, rule_id, seq)
CREATE INDEX IF NOT EXISTS idx_sourcing_line_rule_rank ON sourcing_rule_lines(rule_id, rank, seq)
CREATE INDEX IF NOT EXISTS idx_sourcing_line_rule_type ON sourcing_rule_lines(rule_id, source_type)
CREATE INDEX IF NOT EXISTS idx_sourcing_line_source_org ON sourcing_rule_lines(source_org_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_line_supplier ON sourcing_rule_lines(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_sourcing_rule_lines_tenant ON sourcing_rule_lines(tenant_id)

-- Indexes for 库位用途库存段策略
CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_segment_stocking_policy ON stock_segment_stocking_policies(stocking_type, stock_segment_type)
CREATE INDEX IF NOT EXISTS idx_stock_segment_stocking_policy_type ON stock_segment_stocking_policies(stocking_type)

-- Indexes for 存储条件
CREATE UNIQUE INDEX IF NOT EXISTS idx_storage_condition_code ON storage_conditions(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_storage_condition_status ON storage_conditions(status)
CREATE INDEX IF NOT EXISTS idx_storage_conditions_name ON storage_conditions(name)
CREATE INDEX IF NOT EXISTS idx_storage_conditions_tenant ON storage_conditions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_storage_conditions_uid ON storage_conditions(uid)

-- Indexes for 门店营业日历
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_calendar_store_date ON store_calendars(tenant_id, store_id, business_date)
CREATE INDEX IF NOT EXISTS idx_store_calendars_tenant ON store_calendars(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_calendars_uid ON store_calendars(uid)

-- Indexes for 门店收银台
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_cash_register_code ON store_cash_registers(tenant_id, store_id, code)
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_cash_register_device ON store_cash_registers(tenant_id, store_id, device_id)
CREATE INDEX IF NOT EXISTS idx_store_cash_registers_tenant ON store_cash_registers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_cash_registers_uid ON store_cash_registers(uid)

-- Indexes for 门店日结
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_day_close_store_date ON store_day_closes(tenant_id, store_id, business_date)
CREATE INDEX IF NOT EXISTS ix_store_day_close_status ON store_day_closes(status)
CREATE INDEX IF NOT EXISTS idx_store_day_closes_tenant ON store_day_closes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_day_closes_uid ON store_day_closes(uid)

-- Indexes for 门店日结行
CREATE INDEX IF NOT EXISTS idx_store_day_close_lines_store_day_close_id ON store_day_close_lines(store_day_close_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_day_close_line_tender ON store_day_close_lines(tenant_id, store_day_close_id, tender_type)
CREATE INDEX IF NOT EXISTS ix_store_day_close_line_diff_type ON store_day_close_lines(diff_type)
CREATE INDEX IF NOT EXISTS idx_store_day_close_lines_line_no ON store_day_close_lines(line_no)
CREATE INDEX IF NOT EXISTS idx_store_day_close_lines_tenant ON store_day_close_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_day_close_lines_uid ON store_day_close_lines(uid)

-- Indexes for 门店经营属性
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_profile_location ON store_profiles(tenant_id, location_id)
CREATE INDEX IF NOT EXISTS idx_store_profiles_id ON store_profiles(id)
CREATE INDEX IF NOT EXISTS idx_store_profiles_tenant ON store_profiles(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_profiles_uid ON store_profiles(uid)

-- Indexes for 门店收货确认
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_receipt_notes_receipt ON store_receipt_notes(tenant_id, receipt_id)
CREATE INDEX IF NOT EXISTS ix_store_receipt_notes_store_status ON store_receipt_notes(store_id, status)
CREATE INDEX IF NOT EXISTS idx_store_receipt_notes_received_at ON store_receipt_notes(received_at)
CREATE INDEX IF NOT EXISTS idx_store_receipt_notes_tenant ON store_receipt_notes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_receipt_notes_uid ON store_receipt_notes(uid)

-- Indexes for 收银班次
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_shift_no ON store_shifts(tenant_id, store_id, business_date, register_id, shift_no)
CREATE INDEX IF NOT EXISTS ix_store_shift_register_status ON store_shifts(register_id, status)
CREATE INDEX IF NOT EXISTS idx_store_shifts_opened_at ON store_shifts(opened_at)
CREATE INDEX IF NOT EXISTS idx_store_shifts_tenant ON store_shifts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_shifts_uid ON store_shifts(uid)

-- Indexes for 班次金额声明
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_shift_declaration_start_amount ON store_shift_declarations(tenant_id, shift_id) WHERE type = 'start_amount'
CREATE INDEX IF NOT EXISTS ix_store_shift_declaration_shift_type ON store_shift_declarations(shift_id, type)
CREATE INDEX IF NOT EXISTS idx_store_shift_declarations_declared_at ON store_shift_declarations(declared_at)
CREATE INDEX IF NOT EXISTS idx_store_shift_declarations_tenant ON store_shift_declarations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_shift_declarations_uid ON store_shift_declarations(uid)

-- Indexes for 门店日清单
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_stock_clearances_store_date ON store_stock_clearances(tenant_id, store_id, business_date)
CREATE INDEX IF NOT EXISTS ix_store_stock_clearances_status_date ON store_stock_clearances(status, business_date)
CREATE INDEX IF NOT EXISTS idx_store_stock_clearances_tenant ON store_stock_clearances(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_stock_clearances_uid ON store_stock_clearances(uid)

-- Indexes for 日清行
CREATE INDEX IF NOT EXISTS idx_store_stock_clearance_lines_store_stock_clearance_id ON store_stock_clearance_lines(store_stock_clearance_id)
CREATE INDEX IF NOT EXISTS idx_store_stock_clearance_lines_batch_id ON store_stock_clearance_lines(batch_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_store_stock_clearance_lines_line ON store_stock_clearance_lines(tenant_id, store_stock_clearance_id, line_no)
CREATE INDEX IF NOT EXISTS ix_store_stock_clearance_lines_item ON store_stock_clearance_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_store_stock_clearance_lines_tenant ON store_stock_clearance_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_store_stock_clearance_lines_uid ON store_stock_clearance_lines(uid)

-- Indexes for 供应商黑名单
CREATE INDEX IF NOT EXISTS idx_supplier_blacklists_party_id ON supplier_blacklists(party_id)
CREATE INDEX IF NOT EXISTS idx_supplier_blacklist_party_status ON supplier_blacklists(party_id, status)
CREATE INDEX IF NOT EXISTS idx_supplier_blacklist_status_effective_to ON supplier_blacklists(status, effective_to)
CREATE INDEX IF NOT EXISTS idx_supplier_blacklist_scope_org ON supplier_blacklists(scope, le_org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_blacklists_party_id_scope ON supplier_blacklists(tenant_id, party_id, scope)
CREATE INDEX IF NOT EXISTS idx_supplier_blacklists_tenant ON supplier_blacklists(tenant_id)

-- Indexes for 采购品类
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_category_code ON supplier_categories(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_supplier_category_parent ON supplier_categories(parent_id)
CREATE INDEX IF NOT EXISTS idx_supplier_category_status_type ON supplier_categories(status, category_type)
CREATE INDEX IF NOT EXISTS idx_supplier_category_path ON supplier_categories(path)
CREATE INDEX IF NOT EXISTS idx_supplier_categories_name ON supplier_categories(name)
CREATE INDEX IF NOT EXISTS idx_supplier_categories_tenant ON supplier_categories(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_categories_uid ON supplier_categories(uid)

-- Indexes for 供应商资质证书
CREATE INDEX IF NOT EXISTS idx_supplier_qualifications_party_relation_id ON supplier_qualifications(party_relation_id)
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_relation_type ON supplier_qualifications(party_relation_id, qualification_type_id)
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_status_valid_to ON supplier_qualifications(status, valid_to)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_qualifications_party_relation_id_qualification_type_id ON supplier_qualifications(tenant_id, party_relation_id, qualification_type_id)
CREATE INDEX IF NOT EXISTS idx_supplier_qualifications_tenant ON supplier_qualifications(tenant_id)

-- Indexes for 供应商问卷答案
CREATE INDEX IF NOT EXISTS idx_supplier_form_answer_attachment_id ON supplier_form_answer(attachment_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_form_answer_question ON supplier_form_answer(response_id, question_code)
CREATE INDEX IF NOT EXISTS idx_supplier_form_answer_response ON supplier_form_answer(response_id)

-- Indexes for 供应商问卷应答
CREATE INDEX IF NOT EXISTS idx_supplier_form_response_process_id ON supplier_form_response(process_id)
CREATE INDEX IF NOT EXISTS idx_supplier_form_response_process_status ON supplier_form_response(process_id, status)
CREATE INDEX IF NOT EXISTS idx_supplier_form_response_version ON supplier_form_response(template_version_id)
CREATE INDEX IF NOT EXISTS idx_supplier_form_response_submitted_at ON supplier_form_response(submitted_at)
CREATE INDEX IF NOT EXISTS idx_supplier_form_response_tenant ON supplier_form_response(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_form_response_uid ON supplier_form_response(uid)

-- Indexes for 供应商表单模板
CREATE INDEX IF NOT EXISTS idx_supplier_form_template_type_status ON supplier_form_template(template_type, status)
CREATE INDEX IF NOT EXISTS idx_supplier_form_template_category ON supplier_form_template(category_id)
CREATE INDEX IF NOT EXISTS idx_supplier_form_template_name ON supplier_form_template(name)
CREATE INDEX IF NOT EXISTS idx_supplier_form_template_id ON supplier_form_template(id)
CREATE INDEX IF NOT EXISTS idx_supplier_form_template_tenant ON supplier_form_template(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_form_template_uid ON supplier_form_template(uid)

-- Indexes for 供应商表单模板版本
CREATE INDEX IF NOT EXISTS idx_supplier_form_template_version_template_id ON supplier_form_template_version(template_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_form_template_version ON supplier_form_template_version(template_id, version_no)
CREATE INDEX IF NOT EXISTS idx_supplier_form_version_template_status ON supplier_form_template_version(template_id, status)

-- Indexes for 供应商物料信息
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_item_infos_code ON supplier_item_infos(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_supplier_item ON supplier_item_infos(supplier_party_id, item_id)
CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_item ON supplier_item_infos(item_id)
CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_status ON supplier_item_infos(status)
CREATE INDEX IF NOT EXISTS idx_supplier_item_infos_tenant ON supplier_item_infos(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_item_infos_uid ON supplier_item_infos(uid)

-- Indexes for 供应商生命周期流程
CREATE UNIQUE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_process_no ON supplier_lifecycle_process(tenant_id, process_no)
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_status_document_type_id ON supplier_lifecycle_process(status, document_type_id)
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_relation_id_created_at ON supplier_lifecycle_process(relation_id, created_at)
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_subject_party_id ON supplier_lifecycle_process(subject_party_id)
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_category_id_org_id_status ON supplier_lifecycle_process(category_id, org_id, status)
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_owner_user_id_status ON supplier_lifecycle_process(owner_user_id, status)
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_parent_process_id ON supplier_lifecycle_process(parent_process_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_process_inflight_scope ON supplier_lifecycle_process(tenant_id, relation_id, document_type_id, COALESCE(change_type, ''), category_id, COALESCE(org_id, 0), COALESCE(site_id, 0)) WHERE status NOT IN ('completed','rejected','cancelled')
CREATE INDEX IF NOT EXISTS idx_supplier_lifecycle_process_tenant ON supplier_lifecycle_process(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_lifecycle_process_uid ON supplier_lifecycle_process(uid)

-- Indexes for 供应商谈判
CREATE INDEX IF NOT EXISTS idx_supplier_negotiations_currency_id ON supplier_negotiations(currency_id)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiations_requisition_id ON supplier_negotiations(requisition_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_negotiation_no ON supplier_negotiations(tenant_id, negotiation_no)
CREATE INDEX IF NOT EXISTS idx_sn_status_due ON supplier_negotiations(status, due_at)
CREATE INDEX IF NOT EXISTS idx_sn_parent ON supplier_negotiations(parent_negotiation_id)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiations_tenant ON supplier_negotiations(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_negotiations_uid ON supplier_negotiations(uid)

-- Indexes for 供应商谈判需求行
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_lines_item_id ON supplier_negotiation_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_lines_uom_id ON supplier_negotiation_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_negotiation_line_no ON supplier_negotiation_lines(tenant_id, negotiation_id, line_no)
CREATE INDEX IF NOT EXISTS idx_snl_negotiation ON supplier_negotiation_lines(negotiation_id)
CREATE INDEX IF NOT EXISTS idx_snl_req_line ON supplier_negotiation_lines(requisition_line_id)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_lines_tenant ON supplier_negotiation_lines(tenant_id)

-- Indexes for 谈判受邀供应商
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_suppliers_vendor_account_id ON supplier_negotiation_suppliers(vendor_account_id)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_suppliers_sourcing_rule_line_id ON supplier_negotiation_suppliers(sourcing_rule_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_negotiation_supplier ON supplier_negotiation_suppliers(tenant_id, negotiation_id, supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_sns_negotiation ON supplier_negotiation_suppliers(negotiation_id)
CREATE INDEX IF NOT EXISTS idx_sns_supplier ON supplier_negotiation_suppliers(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_suppliers_invited_at ON supplier_negotiation_suppliers(invited_at)
CREATE INDEX IF NOT EXISTS idx_supplier_negotiation_suppliers_tenant ON supplier_negotiation_suppliers(tenant_id)

-- Indexes for 供应商准入单
CREATE INDEX IF NOT EXISTS idx_supplier_onboardings_party_relation_id ON supplier_onboardings(party_relation_id)
CREATE INDEX IF NOT EXISTS idx_supplier_onboardings_party_id ON supplier_onboardings(party_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_onboarding_no ON supplier_onboardings(tenant_id, onboarding_no)
CREATE INDEX IF NOT EXISTS idx_supplier_onboarding_relation_status ON supplier_onboardings(party_relation_id, status)
CREATE INDEX IF NOT EXISTS idx_supplier_onboarding_party_status ON supplier_onboardings(party_id, status)
CREATE INDEX IF NOT EXISTS idx_supplier_onboardings_tenant ON supplier_onboardings(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_onboardings_uid ON supplier_onboardings(uid)

-- Indexes for 供应商流程参与人
CREATE INDEX IF NOT EXISTS idx_supplier_process_participant_user_id ON supplier_process_participant(user_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_process_participant ON supplier_process_participant(tenant_id, process_id, party_id, role)
CREATE INDEX IF NOT EXISTS idx_supplier_participant_process ON supplier_process_participant(process_id)
CREATE INDEX IF NOT EXISTS idx_supplier_participant_party ON supplier_process_participant(party_id)
CREATE INDEX IF NOT EXISTS idx_supplier_process_participant_id ON supplier_process_participant(id)
CREATE INDEX IF NOT EXISTS idx_supplier_process_participant_tenant ON supplier_process_participant(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_process_participant_uid ON supplier_process_participant(uid)

-- Indexes for 供应商资格
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_vendor_account_id ON supplier_qualification(vendor_account_id)
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_org_id ON supplier_qualification(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_supplier_qualification_scope_start ON supplier_qualification(tenant_id, relation_id, COALESCE(category_id, 0), COALESCE(org_id, 0), COALESCE(site_id, 0), valid_from) WHERE status IN ('active','expired')
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_scope ON supplier_qualification(relation_id, category_id, org_id, site_id, valid_from)
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_review ON supplier_qualification(status, next_review_at)
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_tenant ON supplier_qualification(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_qualification_uid ON supplier_qualification(uid)

-- Indexes for 供应商资质类型
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_type_status ON supplier_qualification_types(status)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_qualification_types_code ON supplier_qualification_types(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_supplier_qualification_types_tenant ON supplier_qualification_types(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_qualification_types_uid ON supplier_qualification_types(uid)

-- Indexes for 供应商报价
CREATE INDEX IF NOT EXISTS idx_supplier_responses_currency_id ON supplier_responses(currency_id)
CREATE INDEX IF NOT EXISTS idx_supplier_responses_payment_term_id ON supplier_responses(payment_term_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_response_no ON supplier_responses(tenant_id, response_no)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_response_revision ON supplier_responses(tenant_id, negotiation_id, supplier_party_id, revision_no)
CREATE INDEX IF NOT EXISTS idx_sr_negotiation ON supplier_responses(negotiation_id, status)
CREATE INDEX IF NOT EXISTS idx_sr_supplier ON supplier_responses(supplier_party_id)
CREATE INDEX IF NOT EXISTS idx_supplier_responses_tenant ON supplier_responses(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_supplier_responses_uid ON supplier_responses(uid)

-- Indexes for 供应商报价行
CREATE INDEX IF NOT EXISTS idx_supplier_response_lines_uom_id ON supplier_response_lines(uom_id)
CREATE INDEX IF NOT EXISTS idx_supplier_response_lines_tax_code_id ON supplier_response_lines(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_supplier_response_line_tier ON supplier_response_lines(tenant_id, response_id, negotiation_line_id, qty_from)
CREATE INDEX IF NOT EXISTS idx_srl_response ON supplier_response_lines(response_id)
CREATE INDEX IF NOT EXISTS idx_srl_neg_line ON supplier_response_lines(negotiation_line_id)
CREATE INDEX IF NOT EXISTS idx_supplier_response_lines_tenant ON supplier_response_lines(tenant_id)

-- Indexes for 任务
CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_code ON tasks(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, priority)
CREATE INDEX IF NOT EXISTS idx_tasks_inbox ON tasks(app_id, status)
CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(executor_type, executor_assignee, status)
CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(workflow_run_id)
CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id)
CREATE INDEX IF NOT EXISTS idx_tasks_doc ON tasks(doc_ref)
CREATE INDEX IF NOT EXISTS idx_tasks_approval_ref ON tasks(doc_ref_type, doc_ref_id, status)
CREATE INDEX IF NOT EXISTS idx_tasks_kind_status ON tasks(task_kind, status)
CREATE INDEX IF NOT EXISTS idx_tasks_group_seq ON tasks(group_id, group_seq)
CREATE INDEX IF NOT EXISTS idx_tasks_queue_status ON tasks(queue_id, status)
CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_origin_key ON tasks(tenant_id, origin_key)
CREATE INDEX IF NOT EXISTS idx_tasks_tenant ON tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_uid ON tasks(uid)

-- Indexes for 任务依赖
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_dependencies_edge ON task_dependencies(tenant_id, predecessor_task_id, successor_task_id)
CREATE INDEX IF NOT EXISTS idx_task_dependencies_successor ON task_dependencies(successor_task_id)
CREATE INDEX IF NOT EXISTS idx_task_dependencies_tenant ON task_dependencies(tenant_id)

-- Indexes for 任务事件
CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, occurred_at)
CREATE INDEX IF NOT EXISTS idx_task_events_run ON task_events(workflow_run_id)
CREATE INDEX IF NOT EXISTS idx_task_events_type ON task_events(event_type, occurred_at)
CREATE INDEX IF NOT EXISTS idx_task_events_doc ON task_events(doc_ref)
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_events_confirm ON task_events(tenant_id, task_id, event_type, doc_ref) WHERE doc_ref IS NOT NULL AND event_type IN ('confirm', 'production_report')
CREATE INDEX IF NOT EXISTS idx_task_events_trace ON task_events(trace_id)
CREATE INDEX IF NOT EXISTS idx_task_events_tenant ON task_events(tenant_id)

-- Indexes for 作业异常
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_exceptions_task_seq ON task_exceptions(tenant_id, task_id, seq)
CREATE INDEX IF NOT EXISTS idx_task_exceptions_type_status ON task_exceptions(exception_type, status)
CREATE INDEX IF NOT EXISTS idx_task_exceptions_case ON task_exceptions(case_id)
CREATE INDEX IF NOT EXISTS idx_task_exceptions_tenant ON task_exceptions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_task_exceptions_uid ON task_exceptions(uid)

-- Indexes for 派工包
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_groups_no ON task_groups(tenant_id, group_no)
CREATE INDEX IF NOT EXISTS idx_task_groups_type_status ON task_groups(group_type, status)
CREATE INDEX IF NOT EXISTS idx_task_groups_area_status ON task_groups(work_area_id, status)
CREATE INDEX IF NOT EXISTS idx_task_groups_assignee ON task_groups(executor_assignee, status)
CREATE INDEX IF NOT EXISTS idx_task_groups_parent ON task_groups(parent_group_id)
CREATE INDEX IF NOT EXISTS idx_task_groups_tenant ON task_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_task_groups_uid ON task_groups(uid)

-- Indexes for 作业类型配置
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_kind_profiles_kind ON task_kind_profiles(tenant_id, kind)
CREATE INDEX IF NOT EXISTS idx_task_kind_profiles_category ON task_kind_profiles(category, is_enabled)
CREATE INDEX IF NOT EXISTS idx_task_kind_profiles_tenant ON task_kind_profiles(tenant_id)

-- Indexes for 后台任务执行记录
CREATE INDEX IF NOT EXISTS idx_task_runs_created_at ON task_runs(created_at)
CREATE INDEX IF NOT EXISTS idx_task_runs_tenant ON task_runs(tenant_id)

-- Indexes for 任务模板节点
CREATE UNIQUE INDEX IF NOT EXISTS uq_task_template_node ON task_templates(tenant_id, workflow_id, workflow_version, node_id)
CREATE INDEX IF NOT EXISTS idx_task_template_wf ON task_templates(workflow_id, workflow_version)
CREATE INDEX IF NOT EXISTS idx_task_templates_tenant ON task_templates(tenant_id)

-- Indexes for 任务执行记录
CREATE INDEX IF NOT EXISTS idx_task_worklogs_task ON task_worklogs(task_id, occurred_at)
CREATE INDEX IF NOT EXISTS idx_task_worklogs_run ON task_worklogs(workflow_run_id)
CREATE INDEX IF NOT EXISTS idx_task_worklogs_event ON task_worklogs(event_id)
CREATE INDEX IF NOT EXISTS idx_task_worklogs_tenant ON task_worklogs(tenant_id)

-- Indexes for 税务分类
CREATE UNIQUE INDEX IF NOT EXISTS idx_tax_classification_code_applicable ON tax_classifications(tenant_id, code, applicable_to)
CREATE INDEX IF NOT EXISTS idx_tax_classification_status ON tax_classifications(status)
CREATE INDEX IF NOT EXISTS idx_tax_classifications_name ON tax_classifications(name)
CREATE INDEX IF NOT EXISTS idx_tax_classifications_tenant ON tax_classifications(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_tax_classifications_uid ON tax_classifications(uid)

-- Indexes for 税码
CREATE UNIQUE INDEX IF NOT EXISTS idx_tax_code_code ON tax_codes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_tax_code_country ON tax_codes(country_id)
CREATE INDEX IF NOT EXISTS idx_tax_code_status ON tax_codes(status)
CREATE INDEX IF NOT EXISTS idx_tax_codes_name ON tax_codes(name)
CREATE INDEX IF NOT EXISTS idx_tax_codes_tenant ON tax_codes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_tax_codes_uid ON tax_codes(uid)

-- Indexes for 税率
CREATE INDEX IF NOT EXISTS idx_tax_rates_tax_code_id ON tax_rates(tax_code_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_tax_rate_code_from ON tax_rates(tenant_id, tax_code_id, effective_from)
CREATE INDEX IF NOT EXISTS idx_tax_rate_code_window ON tax_rates(tax_code_id, effective_from, effective_to)
CREATE INDEX IF NOT EXISTS idx_tax_rates_tenant ON tax_rates(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_tax_rates_uid ON tax_rates(uid)

-- Indexes for 租户
CREATE UNIQUE INDEX IF NOT EXISTS uk_tenants_code ON tenants(code)
CREATE UNIQUE INDEX IF NOT EXISTS uk_tenants_global_id ON tenants(global_id)
CREATE INDEX IF NOT EXISTS idx_tenants_type_status ON tenants(tenant_type, status)
CREATE INDEX IF NOT EXISTS idx_tenants_name ON tenants(name)
CREATE INDEX IF NOT EXISTS idx_tenants_id ON tenants(id)

-- Indexes for 销售区域
CREATE UNIQUE INDEX IF NOT EXISTS uq_territory_code ON territories(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_territory_parent ON territories(parent_id)
CREATE INDEX IF NOT EXISTS idx_territory_owner_org ON territories(owner_org_id)
CREATE INDEX IF NOT EXISTS idx_territory_status ON territories(status)
CREATE INDEX IF NOT EXISTS idx_territories_name ON territories(name)
CREATE INDEX IF NOT EXISTS idx_territories_tenant ON territories(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_territories_uid ON territories(uid)

-- Indexes for 客户区域分配
CREATE UNIQUE INDEX IF NOT EXISTS uq_taa_triple ON territory_account_assignments(tenant_id, customer_account_id, territory_id, effective_from)
CREATE UNIQUE INDEX IF NOT EXISTS uq_taa_primary ON territory_account_assignments(tenant_id, customer_account_id, effective_from) WHERE is_primary = 1
CREATE INDEX IF NOT EXISTS idx_taa_territory ON territory_account_assignments(territory_id)
CREATE INDEX IF NOT EXISTS idx_taa_customer ON territory_account_assignments(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_territory_account_assignments_tenant ON territory_account_assignments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_territory_account_assignments_uid ON territory_account_assignments(uid)

-- Indexes for 测试对象
CREATE INDEX IF NOT EXISTS idx_test_objects_name ON test_objects(name)

-- Indexes for 测试表
CREATE INDEX IF NOT EXISTS idx_test_table_name ON test_table(name)

-- Indexes for 工时单
CREATE INDEX IF NOT EXISTS idx_timesheet_ext_work_order ON timesheets(external_work_order_id)
CREATE INDEX IF NOT EXISTS idx_timesheet_status ON timesheets(status)
CREATE INDEX IF NOT EXISTS idx_timesheet_period ON timesheets(period_start, period_end)
CREATE UNIQUE INDEX IF NOT EXISTS uq_timesheet_period ON timesheets(tenant_id, external_work_order_id, period_start, period_end)
CREATE INDEX IF NOT EXISTS idx_timesheets_tenant ON timesheets(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_timesheets_uid ON timesheets(uid)

-- Indexes for 工时明细
CREATE INDEX IF NOT EXISTS idx_timesheet_line_sheet ON timesheet_lines(timesheet_id)
CREATE INDEX IF NOT EXISTS idx_timesheet_line_work_date ON timesheet_lines(work_date)
CREATE INDEX IF NOT EXISTS idx_timesheet_line_sheet_date ON timesheet_lines(timesheet_id, work_date)
CREATE INDEX IF NOT EXISTS idx_timesheet_lines_tenant ON timesheet_lines(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_timesheet_lines_uid ON timesheet_lines(uid)

-- Indexes for 工时记录
CREATE INDEX IF NOT EXISTS idx_time_entries_resource_id ON time_entries(resource_id)
CREATE INDEX IF NOT EXISTS idx_time_entries_project_task_id ON time_entries(project_task_id)
CREATE INDEX IF NOT EXISTS idx_time_entry_task_date ON time_entries(project_task_id, work_date)
CREATE INDEX IF NOT EXISTS idx_time_entry_resource_date ON time_entries(resource_id, work_date)
CREATE INDEX IF NOT EXISTS idx_time_entry_wo ON time_entries(work_order_id)
CREATE INDEX IF NOT EXISTS idx_time_entry_operation ON time_entries(work_order_operation_id)
CREATE INDEX IF NOT EXISTS idx_time_entry_assignment ON time_entries(resource_assignment_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_time_entry_origin_key ON time_entries(tenant_id, origin_key)
CREATE INDEX IF NOT EXISTS idx_time_entry_resource_started ON time_entries(resource_id, started_at)
CREATE INDEX IF NOT EXISTS idx_time_entries_tenant ON time_entries(tenant_id)

-- Indexes for 时间录入码
CREATE UNIQUE INDEX IF NOT EXISTS uq_time_entry_codes_code ON time_entry_codes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_time_entry_codes_status ON time_entry_codes(status)
CREATE INDEX IF NOT EXISTS idx_time_entry_codes_name ON time_entry_codes(name)
CREATE INDEX IF NOT EXISTS idx_time_entry_codes_tenant ON time_entry_codes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_time_entry_codes_uid ON time_entry_codes(uid)

-- Indexes for 调拨单
CREATE UNIQUE INDEX IF NOT EXISTS uidx_transfer_order_no ON transfer_orders(tenant_id, transfer_order_no)
CREATE INDEX IF NOT EXISTS idx_transfer_order_type ON transfer_orders(document_type_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_date ON transfer_orders(transfer_date)
CREATE INDEX IF NOT EXISTS idx_transfer_order_from_org ON transfer_orders(from_org_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_to_org ON transfer_orders(to_org_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_project ON transfer_orders(project_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_status ON transfer_orders(status)
CREATE INDEX IF NOT EXISTS idx_transfer_order_reversal ON transfer_orders(reversal_of_transfer_id)
CREATE INDEX IF NOT EXISTS idx_transfer_orders_tenant ON transfer_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transfer_orders_uid ON transfer_orders(uid)

-- Indexes for 调拨单行
CREATE INDEX IF NOT EXISTS idx_transfer_order_lines_uom_id ON transfer_order_lines(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_transfer_order_line_no ON transfer_order_lines(tenant_id, transfer_order_id, line_no)
CREATE INDEX IF NOT EXISTS idx_transfer_order_line_order ON transfer_order_lines(transfer_order_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_line_item ON transfer_order_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_line_type ON transfer_order_lines(line_type_id)
CREATE INDEX IF NOT EXISTS idx_transfer_order_lines_tenant ON transfer_order_lines(tenant_id)

-- Indexes for 月台预约
CREATE INDEX IF NOT EXISTS idx_transport_appointments_org_id ON transport_appointments(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_appointments_no ON transport_appointments(tenant_id, appointment_no)
CREATE INDEX IF NOT EXISTS idx_appointments_doc ON transport_appointments(doc_ref_type, doc_ref_id)
CREATE INDEX IF NOT EXISTS idx_appointments_dock_time ON transport_appointments(dock_resource_id, scheduled_start_at)
CREATE INDEX IF NOT EXISTS idx_appointments_status_time ON transport_appointments(status, scheduled_start_at)
CREATE INDEX IF NOT EXISTS idx_transport_appointments_tenant ON transport_appointments(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_appointments_uid ON transport_appointments(uid)

-- Indexes for 运输设备组
CREATE INDEX IF NOT EXISTS idx_transport_equipment_groups_transport_mode_id ON transport_equipment_groups(transport_mode_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_te_group_code ON transport_equipment_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_te_group_mode ON transport_equipment_groups(transport_mode_id, status)
CREATE INDEX IF NOT EXISTS idx_transport_equipment_groups_tenant ON transport_equipment_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_equipment_groups_uid ON transport_equipment_groups(uid)

-- Indexes for 月台交接
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_handovers_doc ON transport_handovers(tenant_id, doc_ref_type, doc_ref_id, handover_type, seq)
CREATE INDEX IF NOT EXISTS idx_handovers_doc ON transport_handovers(doc_ref_type, doc_ref_id)
CREATE INDEX IF NOT EXISTS idx_handovers_vehicle ON transport_handovers(actual_vehicle_resource_id)
CREATE INDEX IF NOT EXISTS idx_handovers_dock ON transport_handovers(actual_dock_resource_id)
CREATE INDEX IF NOT EXISTS idx_handovers_start ON transport_handovers(actual_start_at)
CREATE INDEX IF NOT EXISTS idx_transport_handovers_tenant ON transport_handovers(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_handovers_uid ON transport_handovers(uid)

-- Indexes for 运输线路
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_lane_code ON transport_lanes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_lane_from ON transport_lanes(from_level, from_code)
CREATE INDEX IF NOT EXISTS idx_lane_to ON transport_lanes(to_level, to_code)
CREATE INDEX IF NOT EXISTS idx_lane_mode ON transport_lanes(transport_mode_id)
CREATE INDEX IF NOT EXISTS idx_lane_validity ON transport_lanes(transport_mode_id, valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_transport_lanes_tenant ON transport_lanes(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_lanes_uid ON transport_lanes(uid)

-- Indexes for 运输方式
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_mode_code ON transport_modes(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_transport_modes_group ON transport_modes(mode_group, status)
CREATE INDEX IF NOT EXISTS idx_transport_modes_sort_order ON transport_modes(sort_order)
CREATE INDEX IF NOT EXISTS idx_transport_modes_tenant ON transport_modes(tenant_id)

-- Indexes for 时效服务
CREATE INDEX IF NOT EXISTS idx_transport_services_calendar_id ON transport_services(calendar_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_service_code ON transport_services(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_ts_mode ON transport_services(transport_mode_id)
CREATE INDEX IF NOT EXISTS idx_ts_carrier ON transport_services(carrier_id)
CREATE INDEX IF NOT EXISTS idx_transport_services_tenant ON transport_services(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_services_uid ON transport_services(uid)

-- Indexes for 运输区域
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_zone_code ON transport_zones(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_transport_zone_status ON transport_zones(status)
CREATE INDEX IF NOT EXISTS idx_transport_zones_tenant ON transport_zones(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_zones_uid ON transport_zones(uid)

-- Indexes for 运输区域成员
CREATE UNIQUE INDEX IF NOT EXISTS uq_transport_zone_member ON transport_zone_members(tenant_id, zone_id, member_level, member_code)
CREATE INDEX IF NOT EXISTS idx_transport_zone_member_lookup ON transport_zone_members(member_level, member_code)
CREATE INDEX IF NOT EXISTS idx_transport_zone_member_zone ON transport_zone_members(zone_id)
CREATE INDEX IF NOT EXISTS idx_transport_zone_members_id ON transport_zone_members(id)
CREATE INDEX IF NOT EXISTS idx_transport_zone_members_tenant ON transport_zone_members(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_transport_zone_members_uid ON transport_zone_members(uid)

-- Indexes for 类型字典
CREATE INDEX IF NOT EXISTS idx_type_definitions_number_sequence_id ON type_definitions(number_sequence_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_type_definition_scope_code ON type_definitions(tenant_id, scope_bo, level, code)
CREATE INDEX IF NOT EXISTS idx_type_definition_scope_status ON type_definitions(scope_bo, level, status)
CREATE UNIQUE INDEX IF NOT EXISTS uq_type_default_role ON type_definitions(tenant_id, scope_bo, level, document_role) WHERE is_default = 1
CREATE INDEX IF NOT EXISTS idx_type_definitions_name ON type_definitions(name)
CREATE INDEX IF NOT EXISTS idx_type_definitions_tenant ON type_definitions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_type_definitions_uid ON type_definitions(uid)

-- Indexes for 计量单位
CREATE UNIQUE INDEX IF NOT EXISTS idx_uom_code ON uoms(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_uom_group ON uoms(uom_group_id)
CREATE INDEX IF NOT EXISTS idx_uom_status ON uoms(status)
CREATE INDEX IF NOT EXISTS idx_uoms_name ON uoms(name)
CREATE INDEX IF NOT EXISTS idx_uoms_tenant ON uoms(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_uoms_uid ON uoms(uid)

-- Indexes for 计量单位组换算
CREATE UNIQUE INDEX IF NOT EXISTS idx_uom_conv_group_uom_unique ON uom_conversions(tenant_id, uom_group_id, uom_id)
CREATE INDEX IF NOT EXISTS idx_uom_conv_group ON uom_conversions(uom_group_id)
CREATE INDEX IF NOT EXISTS idx_uom_conv_uom ON uom_conversions(uom_id)
CREATE INDEX IF NOT EXISTS idx_uom_conversions_id ON uom_conversions(id)
CREATE INDEX IF NOT EXISTS idx_uom_conversions_tenant ON uom_conversions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_uom_conversions_uid ON uom_conversions(uid)

-- Indexes for 计量单位组
CREATE UNIQUE INDEX IF NOT EXISTS idx_uom_group_code ON uom_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_uom_group_status ON uom_groups(status)
CREATE INDEX IF NOT EXISTS idx_uom_groups_name ON uom_groups(name)
CREATE INDEX IF NOT EXISTS idx_uom_groups_tenant ON uom_groups(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_uom_groups_uid ON uom_groups(uid)

-- Indexes for 条件更新组
CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_group_code ON usage_groups(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_usage_groups_name ON usage_groups(name)
CREATE INDEX IF NOT EXISTS idx_usage_groups_tenant ON usage_groups(tenant_id)

-- Indexes for 用户
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_username ON users(tenant_id, username)
CREATE UNIQUE INDEX IF NOT EXISTS idx_user_sso ON users(tenant_id, sso_provider, sso_user_id)
CREATE INDEX IF NOT EXISTS idx_user_party ON users(party_id)
CREATE INDEX IF NOT EXISTS idx_users_primary_org ON users(primary_org_id)
CREATE INDEX IF NOT EXISTS idx_users_display_name ON users(display_name)
CREATE INDEX IF NOT EXISTS idx_users_tenant ON users(tenant_id)

-- Indexes for 供应商档案
CREATE INDEX IF NOT EXISTS idx_vendor_accounts_tax_classification_id ON vendor_accounts(tax_classification_id)
CREATE UNIQUE INDEX IF NOT EXISTS idx_vendor_account_relation_unique ON vendor_accounts(tenant_id, relation_id)
CREATE INDEX IF NOT EXISTS idx_vendor_accounts_name ON vendor_accounts(name)
CREATE INDEX IF NOT EXISTS idx_vendor_accounts_tenant ON vendor_accounts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_vendor_accounts_uid ON vendor_accounts(uid)

-- Indexes for 供应商品类授权
CREATE INDEX IF NOT EXISTS idx_vendor_categories_supplier_category_id ON vendor_categories(supplier_category_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_category_relation_category ON vendor_categories(tenant_id, vendor_relation_id, supplier_category_id)
CREATE INDEX IF NOT EXISTS idx_vendor_category_category_status ON vendor_categories(supplier_category_id, status)
CREATE INDEX IF NOT EXISTS idx_vendor_category_relation_status ON vendor_categories(vendor_relation_id, status)
CREATE INDEX IF NOT EXISTS idx_vendor_category_status_valid_to ON vendor_categories(status, valid_to)
CREATE INDEX IF NOT EXISTS idx_vendor_category_status_preferred ON vendor_categories(status, is_preferred)
CREATE INDEX IF NOT EXISTS idx_vendor_categories_tenant ON vendor_categories(tenant_id)

-- Indexes for 供应商品类授权事件
CREATE INDEX IF NOT EXISTS idx_vc_auth_event_vendor_category_asof ON vendor_category_authorization_events(vendor_relation_id, supplier_category_id, as_of)
CREATE INDEX IF NOT EXISTS idx_vc_auth_event_document ON vendor_category_authorization_events(document_type, document_no)
CREATE INDEX IF NOT EXISTS idx_vc_auth_event_created_at ON vendor_category_authorization_events(created_at)
CREATE INDEX IF NOT EXISTS idx_vendor_category_authorization_events_tenant ON vendor_category_authorization_events(tenant_id)

-- Indexes for 采购发票
CREATE INDEX IF NOT EXISTS idx_vendor_invoices_currency_id ON vendor_invoices(currency_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoices_org_id ON vendor_invoices(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_invoice_no ON vendor_invoices(tenant_id, invoice_no)
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_invoice_reversal ON vendor_invoices(tenant_id, reversal_of_invoice_id) WHERE reversal_of_invoice_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_adjustment_of ON vendor_invoices(adjustment_of_invoice_id) WHERE adjustment_of_invoice_id IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_status_date ON vendor_invoices(status, invoice_date)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_supplier_status ON vendor_invoices(supplier_account_id, status)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_supplier_no ON vendor_invoices(supplier_account_id, supplier_invoice_no)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_document_type ON vendor_invoices(document_type_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_purchase_org ON vendor_invoices(purchase_org_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_org_status ON vendor_invoices(org_id, status)
CREATE INDEX IF NOT EXISTS idx_vendor_invoices_tenant ON vendor_invoices(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_vendor_invoices_uid ON vendor_invoices(uid)

-- Indexes for 采购发票行
CREATE UNIQUE INDEX IF NOT EXISTS uq_line_no ON vendor_invoice_lines(tenant_id, invoice_id, line_no)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_schedule ON vendor_invoice_lines(schedule_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_order ON vendor_invoice_lines(order_line_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_receipt ON vendor_invoice_lines(receipt_line_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_shipment ON vendor_invoice_lines(shipment_line_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_invoice_line ON vendor_invoice_lines(invoice_line_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_return ON vendor_invoice_lines(return_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uidx_vendor_invoice_line_consignment_settlement ON vendor_invoice_lines(tenant_id, consignment_settlement_line_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_line_item ON vendor_invoice_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_lines_tenant ON vendor_invoice_lines(tenant_id)

-- Indexes for 应付期次
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_schedules_payment_term_line_id ON vendor_invoice_schedules(payment_term_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_vendor_invoice_schedule_no ON vendor_invoice_schedules(tenant_id, invoice_id, schedule_no)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_schedule_invoice ON vendor_invoice_schedules(invoice_id)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_schedule_status_due ON vendor_invoice_schedules(status, due_date)
CREATE INDEX IF NOT EXISTS idx_vendor_invoice_schedules_tenant ON vendor_invoice_schedules(tenant_id)

-- Indexes for 供应商地点
CREATE UNIQUE INDEX IF NOT EXISTS idx_vendor_site_relation_location ON vendor_sites(tenant_id, party_relation_id, location_id)
CREATE INDEX IF NOT EXISTS idx_vendor_site_relation ON vendor_sites(party_relation_id)
CREATE INDEX IF NOT EXISTS idx_vendor_site_location ON vendor_sites(location_id)
CREATE INDEX IF NOT EXISTS idx_vendor_site_status_validity ON vendor_sites(status, valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_vendor_sites_tenant ON vendor_sites(tenant_id)

-- Indexes for 仓储任务物理事实
CREATE UNIQUE INDEX IF NOT EXISTS uq_warehouse_tasks_task ON warehouse_tasks(tenant_id, task_id)
CREATE INDEX IF NOT EXISTS idx_wt_wave ON warehouse_tasks(wave_id)
CREATE INDEX IF NOT EXISTS idx_wt_wave_line ON warehouse_tasks(wave_line_id)
CREATE INDEX IF NOT EXISTS idx_wt_reservation ON warehouse_tasks(reservation_id)
CREATE INDEX IF NOT EXISTS idx_wt_from_location ON warehouse_tasks(from_location_id)
CREATE INDEX IF NOT EXISTS idx_wt_to_location ON warehouse_tasks(to_location_id)
CREATE INDEX IF NOT EXISTS idx_wt_hu ON warehouse_tasks(hu_id)
CREATE INDEX IF NOT EXISTS idx_wt_work_area ON warehouse_tasks(work_area_id)
CREATE INDEX IF NOT EXISTS idx_warehouse_tasks_tenant ON warehouse_tasks(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_warehouse_tasks_uid ON warehouse_tasks(uid)

-- Indexes for 波次
CREATE UNIQUE INDEX IF NOT EXISTS uq_waves_no ON waves(tenant_id, wave_no)
CREATE INDEX IF NOT EXISTS idx_waves_status ON waves(status)
CREATE INDEX IF NOT EXISTS idx_waves_tenant ON waves(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_waves_uid ON waves(uid)

-- Indexes for 波次需求行
CREATE UNIQUE INDEX IF NOT EXISTS uq_wave_lines_no ON wave_lines(tenant_id, wave_id, line_no)
CREATE INDEX IF NOT EXISTS idx_wave_lines_demand ON wave_lines(demand_object_type, demand_object_id)
CREATE INDEX IF NOT EXISTS idx_wave_lines_item ON wave_lines(item_id)
CREATE INDEX IF NOT EXISTS idx_wave_lines_tenant ON wave_lines(tenant_id)

-- Indexes for 波次模板
CREATE UNIQUE INDEX IF NOT EXISTS uq_wave_templates_code ON wave_templates(tenant_id, code)
CREATE INDEX IF NOT EXISTS idx_wave_templates_org_status ON wave_templates(org_id, status)
CREATE INDEX IF NOT EXISTS idx_wave_templates_name ON wave_templates(name)
CREATE INDEX IF NOT EXISTS idx_wave_templates_tenant ON wave_templates(tenant_id)

-- Indexes for 工作流定义
CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_key_version ON workflows(tenant_id, workflow_key, version)
CREATE INDEX IF NOT EXISTS idx_workflow_key ON workflows(workflow_key)
CREATE INDEX IF NOT EXISTS idx_workflows_tenant ON workflows(tenant_id)

-- Indexes for 工作流运行实例
CREATE UNIQUE INDEX IF NOT EXISTS uq_run_idempotency ON workflow_runs(tenant_id, idempotency_key)
CREATE INDEX IF NOT EXISTS idx_run_workflow ON workflow_runs(workflow_id)
CREATE INDEX IF NOT EXISTS idx_run_key ON workflow_runs(workflow_key)
CREATE INDEX IF NOT EXISTS idx_workflow_runs_tenant ON workflow_runs(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_workflow_runs_uid ON workflow_runs(uid)

-- Indexes for 作业区
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_area_code ON work_areas(tenant_id, warehouse_id, code)
CREATE INDEX IF NOT EXISTS idx_work_area_type ON work_areas(warehouse_id, area_type, status)
CREATE INDEX IF NOT EXISTS idx_work_area_status ON work_areas(status)
CREATE INDEX IF NOT EXISTS idx_work_areas_name ON work_areas(name)
CREATE INDEX IF NOT EXISTS idx_work_areas_tenant ON work_areas(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_work_areas_uid ON work_areas(uid)

-- Indexes for 作业区成员库位
CREATE INDEX IF NOT EXISTS idx_work_area_locations_work_area_id ON work_area_locations(work_area_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_area_location ON work_area_locations(tenant_id, work_area_id, location_id)
CREATE INDEX IF NOT EXISTS idx_work_area_location_location ON work_area_locations(location_id)
CREATE INDEX IF NOT EXISTS idx_work_area_locations_tenant ON work_area_locations(tenant_id)

-- Indexes for 作业区工作中心
CREATE INDEX IF NOT EXISTS idx_work_area_resource_groups_work_area_id ON work_area_resource_groups(work_area_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_area_resource_group ON work_area_resource_groups(tenant_id, work_area_id, resource_group_id)
CREATE INDEX IF NOT EXISTS idx_war_group_resource_group ON work_area_resource_groups(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_work_area_resource_groups_tenant ON work_area_resource_groups(tenant_id)

-- Indexes for 作业定义
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_definition_code_revision ON work_definitions(tenant_id, code, revision)
CREATE INDEX IF NOT EXISTS idx_work_definition_item ON work_definitions(item_id)
CREATE INDEX IF NOT EXISTS idx_work_definition_org ON work_definitions(org_id)
CREATE INDEX IF NOT EXISTS idx_work_definitions_validity ON work_definitions(valid_from, valid_to)
CREATE INDEX IF NOT EXISTS idx_work_definition_status ON work_definitions(status)
CREATE INDEX IF NOT EXISTS idx_work_definition_base_uom ON work_definitions(base_uom_id)
CREATE INDEX IF NOT EXISTS idx_work_definitions_name ON work_definitions(name)
CREATE INDEX IF NOT EXISTS idx_work_definitions_tenant ON work_definitions(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_work_definitions_uid ON work_definitions(uid)

-- Indexes for 任务清单备件需求
CREATE INDEX IF NOT EXISTS idx_work_definition_item_requirements_uom_id ON work_definition_item_requirements(uom_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_wdir ON work_definition_item_requirements(tenant_id, definition_id, operation_seq, item_id)
CREATE INDEX IF NOT EXISTS ix_wdir_item ON work_definition_item_requirements(item_id)
CREATE INDEX IF NOT EXISTS idx_wd_item_req_subst ON work_definition_item_requirements(substitute_group)
CREATE INDEX IF NOT EXISTS idx_work_definition_item_requirements_tenant ON work_definition_item_requirements(tenant_id)

-- Indexes for 作业定义工序
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_definition_operation_seq ON work_definition_operations(tenant_id, definition_id, seq)
CREATE INDEX IF NOT EXISTS idx_work_definition_operation_group ON work_definition_operations(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_work_definition_operation_status ON work_definition_operations(status)
CREATE INDEX IF NOT EXISTS idx_work_definition_operation_sequence ON work_definition_operations(sequence_id)
CREATE INDEX IF NOT EXISTS idx_wd_operation_source_std ON work_definition_operations(source_standard_operation_id)
CREATE INDEX IF NOT EXISTS idx_wd_operation_outside ON work_definition_operations(is_outside_processing)
CREATE INDEX IF NOT EXISTS idx_wd_operation_subcontractor ON work_definition_operations(default_subcontractor_party_id)
CREATE INDEX IF NOT EXISTS idx_work_definition_operations_operation_name ON work_definition_operations(operation_name)
CREATE INDEX IF NOT EXISTS idx_work_definition_operations_tenant ON work_definition_operations(tenant_id)

-- Indexes for 工序产出
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_definition_output_operation_item ON work_definition_operation_outputs(tenant_id, operation_id, item_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_definition_output_primary ON work_definition_operation_outputs(tenant_id, operation_id) WHERE is_primary = 1
CREATE INDEX IF NOT EXISTS idx_work_definition_output_item ON work_definition_operation_outputs(item_id)
CREATE INDEX IF NOT EXISTS idx_work_definition_operation_outputs_description ON work_definition_operation_outputs(description)
CREATE INDEX IF NOT EXISTS idx_work_definition_operation_outputs_output_type ON work_definition_operation_outputs(output_type)
CREATE INDEX IF NOT EXISTS idx_work_definition_operation_outputs_tenant ON work_definition_operation_outputs(tenant_id)

-- Indexes for 作业定义序列
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_definition_sequence_no ON work_definition_sequences(tenant_id, definition_id, seq_no)
CREATE INDEX IF NOT EXISTS idx_work_definition_sequence_type ON work_definition_sequences(seq_type)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_definition_sequence_branch_priority ON work_definition_sequences(tenant_id, definition_id, branch_operation_seq, priority) WHERE seq_type = 'alternative' AND branch_operation_seq IS NOT NULL
CREATE INDEX IF NOT EXISTS idx_work_definition_sequence_branch ON work_definition_sequences(definition_id, branch_operation_seq)
CREATE INDEX IF NOT EXISTS idx_work_definition_sequences_description ON work_definition_sequences(description)
CREATE INDEX IF NOT EXISTS idx_work_definition_sequences_tenant ON work_definition_sequences(tenant_id)

-- Indexes for 服务工单
CREATE INDEX IF NOT EXISTS idx_work_orders_customer_account_id ON work_orders(customer_account_id)
CREATE INDEX IF NOT EXISTS idx_work_orders_work_plan_line_id ON work_orders(work_plan_line_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_no ON work_orders(tenant_id, work_order_no)
CREATE INDEX IF NOT EXISTS idx_work_order_schedule ON work_orders(schedule_id)
CREATE INDEX IF NOT EXISTS idx_work_order_status ON work_orders(status)
CREATE INDEX IF NOT EXISTS idx_work_order_source_demand ON work_orders(source_demand_type, source_demand_id)
CREATE INDEX IF NOT EXISTS idx_work_order_document_type ON work_orders(document_type_id)
CREATE INDEX IF NOT EXISTS idx_work_order_project ON work_orders(project_id)
CREATE INDEX IF NOT EXISTS idx_work_order_equipment ON work_orders(equipment_id)
CREATE INDEX IF NOT EXISTS idx_work_order_source_case ON work_orders(source_case_id)
CREATE INDEX IF NOT EXISTS idx_work_order_work_plan ON work_orders(work_plan_id)
CREATE INDEX IF NOT EXISTS idx_work_orders_tenant ON work_orders(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_work_orders_uid ON work_orders(uid)

-- Indexes for 工单组件
CREATE INDEX IF NOT EXISTS idx_work_order_component_work_order ON work_order_components(work_order_id)
CREATE INDEX IF NOT EXISTS idx_work_order_component_item ON work_order_components(component_item_id)
CREATE INDEX IF NOT EXISTS idx_work_order_components_line_no ON work_order_components(line_no)
CREATE INDEX IF NOT EXISTS idx_work_order_components_tenant ON work_order_components(tenant_id)

-- Indexes for 工单成本终算快照
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_cost_snapshot_wo_time ON work_order_cost_snapshot(tenant_id, work_order_id, finalized_at)
CREATE INDEX IF NOT EXISTS idx_work_order_cost_snapshot_tenant ON work_order_cost_snapshot(tenant_id, finalized_at)
CREATE INDEX IF NOT EXISTS idx_work_order_cost_snapshot_tenant ON work_order_cost_snapshot(tenant_id)

-- Indexes for 工单设备
CREATE INDEX IF NOT EXISTS idx_work_order_equipments_work_order_id ON work_order_equipments(work_order_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_equipment ON work_order_equipments(tenant_id, work_order_id, equipment_id)
CREATE INDEX IF NOT EXISTS idx_work_order_equipment_equipment ON work_order_equipments(equipment_id)
CREATE INDEX IF NOT EXISTS idx_work_order_equipments_sequence ON work_order_equipments(sequence)
CREATE INDEX IF NOT EXISTS idx_work_order_equipments_tenant ON work_order_equipments(tenant_id)

-- Indexes for 作业步骤
CREATE INDEX IF NOT EXISTS idx_work_order_operation_work_order ON work_order_operations(work_order_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_work_order_operation_seq ON work_order_operations(tenant_id, work_order_id, seq)
CREATE INDEX IF NOT EXISTS idx_work_order_operation_resource_group ON work_order_operations(resource_group_id)
CREATE INDEX IF NOT EXISTS idx_work_order_operation_required_skill ON work_order_operations(required_skill_id)
CREATE INDEX IF NOT EXISTS idx_work_order_operation_definition ON work_order_operations(work_definition_id)
CREATE INDEX IF NOT EXISTS idx_work_order_operation_definition_op ON work_order_operations(work_definition_operation_id)
CREATE INDEX IF NOT EXISTS idx_work_order_operation_subcontractor ON work_order_operations(planned_subcontractor_party_id)
CREATE INDEX IF NOT EXISTS idx_work_order_operations_tenant ON work_order_operations(tenant_id)

-- Indexes for 工作许可
CREATE INDEX IF NOT EXISTS idx_work_order_permit_work_order ON work_order_permits(work_order_id)
CREATE INDEX IF NOT EXISTS idx_work_order_permit_status ON work_order_permits(status)
CREATE INDEX IF NOT EXISTS idx_work_order_permits_permit_no ON work_order_permits(permit_no)
CREATE INDEX IF NOT EXISTS idx_work_order_permits_tenant ON work_order_permits(tenant_id)

-- Indexes for 作业计划
CREATE UNIQUE INDEX IF NOT EXISTS uk_work_plan_no ON work_plans(tenant_id, plan_no)
CREATE INDEX IF NOT EXISTS ix_work_plan_org_status ON work_plans(org_id, status)
CREATE INDEX IF NOT EXISTS ix_work_plan_type_status ON work_plans(plan_type, status)
CREATE INDEX IF NOT EXISTS ix_work_plan_window ON work_plans(start_date, end_date)
CREATE INDEX IF NOT EXISTS idx_work_plans_name ON work_plans(name)
CREATE INDEX IF NOT EXISTS idx_work_plans_tenant ON work_plans(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_work_plans_uid ON work_plans(uid)

-- Indexes for 到期预测
CREATE INDEX IF NOT EXISTS idx_work_plan_forecasts_work_plan_line_id ON work_plan_forecasts(work_plan_line_id)
CREATE INDEX IF NOT EXISTS idx_work_plan_forecasts_org_id ON work_plan_forecasts(org_id)
CREATE UNIQUE INDEX IF NOT EXISTS uk_wpf_line_due ON work_plan_forecasts(tenant_id, work_plan_line_id, due_at)
CREATE UNIQUE INDEX IF NOT EXISTS uk_wpf_wo ON work_plan_forecasts(tenant_id, work_order_id)
CREATE INDEX IF NOT EXISTS ix_wpf_status_due ON work_plan_forecasts(status, due_at)
CREATE INDEX IF NOT EXISTS idx_work_plan_forecasts_tenant ON work_plan_forecasts(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_work_plan_forecasts_uid ON work_plan_forecasts(uid)

-- Indexes for 作业计划行
CREATE UNIQUE INDEX IF NOT EXISTS uk_wpl_plan_seq ON work_plan_lines(tenant_id, plan_id, seq)
CREATE INDEX IF NOT EXISTS ix_wpl_work_definition ON work_plan_lines(work_definition_id)
CREATE INDEX IF NOT EXISTS ix_wpl_inspection_plan ON work_plan_lines(inspection_plan_id)
CREATE INDEX IF NOT EXISTS ix_wpl_meter_point ON work_plan_lines(meter_point_id)
CREATE INDEX IF NOT EXISTS idx_work_plan_lines_tenant ON work_plan_lines(tenant_id)

-- Indexes for 作业计划覆盖对象
CREATE UNIQUE INDEX IF NOT EXISTS uk_wpt_plan_target ON work_plan_targets(tenant_id, plan_id, target_type, target_id)
CREATE INDEX IF NOT EXISTS ix_wpt_target ON work_plan_targets(target_type, target_id)
CREATE INDEX IF NOT EXISTS idx_work_plan_targets_tenant ON work_plan_targets(tenant_id)

-- Indexes for 产品线
CREATE INDEX IF NOT EXISTS idx_products_name ON products(name)
CREATE INDEX IF NOT EXISTS idx_products_is_active ON products(is_active)
CREATE INDEX IF NOT EXISTS idx_products_visibility ON products(visibility)
CREATE INDEX IF NOT EXISTS idx_products_tenant ON products(tenant_id)
CREATE UNIQUE INDEX IF NOT EXISTS ux_products_uid ON products(uid)

-- Indexes for 产品版本
CREATE UNIQUE INDEX IF NOT EXISTS uidx_versions_product_name ON versions(product_id, name)
CREATE INDEX IF NOT EXISTS idx_versions_product_id ON versions(product_id)
CREATE INDEX IF NOT EXISTS idx_versions_is_current ON versions(is_current)

-- Indexes for 领域
CREATE UNIQUE INDEX IF NOT EXISTS uidx_domains_version_code ON domains(version_id, code)
CREATE INDEX IF NOT EXISTS idx_domains_version_id ON domains(version_id)
CREATE INDEX IF NOT EXISTS idx_domains_name ON domains(name)

-- Indexes for 子领域
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sub_domains_version_code ON sub_domains(version_id, code)
CREATE INDEX IF NOT EXISTS idx_sub_domains_version_id ON sub_domains(version_id)
CREATE INDEX IF NOT EXISTS idx_sub_domains_domain_id ON sub_domains(domain_id)
CREATE INDEX IF NOT EXISTS idx_sub_domains_version_domain_id ON sub_domains(version_id, domain_id)
CREATE INDEX IF NOT EXISTS idx_sub_domains_name ON sub_domains(name)

-- Indexes for 服务模块
CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_modules_version_code ON service_modules(version_id, code)
CREATE INDEX IF NOT EXISTS idx_service_modules_version_id ON service_modules(version_id)
CREATE INDEX IF NOT EXISTS idx_service_modules_sub_domain_id ON service_modules(sub_domain_id)
CREATE INDEX IF NOT EXISTS idx_service_modules_version_sub_domain_id ON service_modules(version_id, sub_domain_id)
CREATE INDEX IF NOT EXISTS idx_service_modules_name ON service_modules(name)

-- Indexes for 业务对象
CREATE UNIQUE INDEX IF NOT EXISTS uidx_business_objects_version_code ON business_objects(version_id, code)
CREATE INDEX IF NOT EXISTS idx_business_objects_version_service_module ON business_objects(version_id, service_module_id)
CREATE INDEX IF NOT EXISTS idx_business_objects_version_id ON business_objects(version_id)
CREATE INDEX IF NOT EXISTS idx_business_objects_service_module_id ON business_objects(service_module_id)
CREATE INDEX IF NOT EXISTS idx_business_objects_version_name ON business_objects(version_id, name)
CREATE INDEX IF NOT EXISTS idx_business_objects_name ON business_objects(name)
CREATE INDEX IF NOT EXISTS idx_business_objects_domain_id ON business_objects(domain_id)

-- Indexes for 业务关系
CREATE UNIQUE INDEX IF NOT EXISTS uidx_relationships_version_code ON relationships(version_id, code)
CREATE INDEX IF NOT EXISTS idx_relationships_version_source ON relationships(version_id, source_bo_id)
CREATE INDEX IF NOT EXISTS idx_relationships_version_target ON relationships(version_id, target_bo_id)
CREATE INDEX IF NOT EXISTS idx_relationships_version_id ON relationships(version_id)
CREATE INDEX IF NOT EXISTS idx_relationships_source_bo_id ON relationships(source_bo_id)
CREATE INDEX IF NOT EXISTS idx_relationships_target_bo_id ON relationships(target_bo_id)
CREATE INDEX IF NOT EXISTS idx_relationships_version_source_target_type_dir ON relationships(version_id, source_bo_id, target_bo_id, relation_type, relation_direction)
CREATE INDEX IF NOT EXISTS idx_relationships_version_type ON relationships(version_id, relation_code)
CREATE INDEX IF NOT EXISTS idx_relationships_relation_desc ON relationships(relation_desc)
