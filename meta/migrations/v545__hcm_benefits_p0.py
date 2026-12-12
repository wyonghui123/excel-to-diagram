# -*- coding: utf-8 -*-
"""v545 —— HCM 福利（P0）：14 张福利表 + 17 组枚举 + 工资项编码扩 4 值 + is_pre_tax。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md（C1 14 表 / C9 四类福利工资项 / C10 税前判定源）
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md（T1 = 结构 + 枚举 + B1 扩展）
  docs/specs/decision-hcm-benefits-model-2026-12-12.md（S1 / S5 / S10 / D10）

口径:
  1. 表 DDL 与 meta/schemas/generated_schema.sql 逐字一致（真源 = meta/schemas/benefit_*.yaml）。
  2. 17 组枚举一律 ``benefit_`` 前缀（D10 域前缀登记在 T2 同步 layering_baseline.json）；
     ``rounding_mode`` / ``active_status`` 复用平台既有枚举，不重建。
  3. ``attendance_payroll_input_lines.item_code`` 列级 CHECK 由 13 值扩到 17 值，
     复用 meta.core.schema_generator.rebuild_table_with_checks 整表重建（保留存量明细行）。
  4. ``payroll_items.is_pre_tax`` 是平台唯一税前判定源（S10）；BENEFIT_EE_PRE_TAX 只是
     工资项编码标签，二者由 T8 业务接线保持一致。
  5. ``payroll_item_code`` 枚举字典扩 4 个 BENEFIT_* 值；同时按 PAYROLL_ITEM_SEEDS
     播种 tenant 1 的 4 个工资项（仅 BENEFIT_EE_PRE_TAX 的 is_pre_tax=1）。

幂等: 建表 / 索引 IF NOT EXISTS；枚举与编码值逐条判重；is_pre_tax 仅缺列时 ALTER；
      item_code CHECK 值域已一致时 rebuild_table_with_checks 返回 False 不重建；
      工资项种子按 (tenant_id, code) 判重。
回滚: DROP 14 表 → 删 17 组枚举类型与值 + 4 个工资项编码值 + 福利工资项种子 → 清
      BENEFIT_* 明细行后把 item_code CHECK 复原 13 值 → 尽力 DROP payroll_items.is_pre_tax。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v545__hcm_benefits_p0'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PAYROLL_ITEM_TABLE = 'payroll_items'
INPUT_LINE_TABLE = 'attendance_payroll_input_lines'
PAYROLL_ITEM_CODE_ENUM = 'payroll_item_code'

#: 存量口径（v542 之后）item_code 的 13 个允许值
INPUT_LINE_ITEM_CODES_LEGACY = (
    'ATT_WORK_MINUTES',
    'ATT_OT_WEEKDAY',
    'ATT_OT_REST_DAY',
    'ATT_OT_HOLIDAY',
    'ATT_NIGHT_SHIFT_ALLOWANCE',
    'ATT_SHIFT_ALLOWANCE',
    'ATT_FULL_ATTENDANCE',
    'LEAVE_PAID_DAYS',
    'LEAVE_UNPAID_DAYS',
    'LATE_DEDUCTION',
    'ATT_PIECE_RATE_AMOUNT',
    'ATT_PIECE_OT_PREMIUM',
    'ATT_PIECE_RATE_RETRO',
)

#: 本迁移后 item_code 的 17 个允许值（与 attendance_payroll_input_line.yaml 一致）
INPUT_LINE_ITEM_CODES = (
    'ATT_WORK_MINUTES',
    'ATT_OT_WEEKDAY',
    'ATT_OT_REST_DAY',
    'ATT_OT_HOLIDAY',
    'ATT_NIGHT_SHIFT_ALLOWANCE',
    'ATT_SHIFT_ALLOWANCE',
    'ATT_FULL_ATTENDANCE',
    'LEAVE_PAID_DAYS',
    'LEAVE_UNPAID_DAYS',
    'LATE_DEDUCTION',
    'ATT_PIECE_RATE_AMOUNT',
    'ATT_PIECE_OT_PREMIUM',
    'ATT_PIECE_RATE_RETRO',
    'BENEFIT_EE_PRE_TAX',
    'BENEFIT_EE_POST_TAX',
    'BENEFIT_ER_COST',
    'BENEFIT_TAX_QUALIFIED',
)

#: 4 个福利工资项编码（枚举字典值；payroll_items 租户行见 PAYROLL_ITEM_SEEDS）
PAYROLL_ITEM_CODE_EXTRA = (
    ('BENEFIT_EE_PRE_TAX', '福利-员工税前扣款'),
    ('BENEFIT_EE_POST_TAX', '福利-员工税后扣款'),
    ('BENEFIT_ER_COST', '福利-雇主成本'),
    ('BENEFIT_TAX_QUALIFIED', '福利-可税前扣除额度'),
)

#: T8 工资项种子（tenant 1；幂等按 (tenant_id, code) 判重）。
#: 金额由福利缴费生成时算好，故 calc_type 一律 FIXED；
#: is_pre_tax 是平台唯一税前判定源（S10），仅 BENEFIT_EE_PRE_TAX = 1。
#: 元组: (code, name, category, unit, calc_type, is_taxable, is_si_base, is_pre_tax, sort_order)
PAYROLL_ITEM_SEEDS = (
    ('BENEFIT_EE_PRE_TAX', '福利-员工税前扣款', 'DEDUCTION', 'AMOUNT', 'FIXED', 0, 0, 1, 140),
    ('BENEFIT_EE_POST_TAX', '福利-员工税后扣款', 'DEDUCTION', 'AMOUNT', 'FIXED', 0, 0, 0, 150),
    ('BENEFIT_ER_COST', '福利-雇主成本', 'EMPLOYER_COST', 'AMOUNT', 'FIXED', 0, 0, 0, 160),
    ('BENEFIT_TAX_QUALIFIED', '福利-可税前扣除额度', 'STATISTIC', 'AMOUNT', 'FIXED', 0, 0, 0, 170),
)
TENANT_ID = 1

#: (表名, 建表 DDL, 索引 SQL 元组)；DDL 与 generated_schema.sql 逐字一致
TABLES = (
    ('benefit_contributions', """CREATE TABLE IF NOT EXISTS benefit_contributions (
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
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_contributions_currency_id ON benefit_contributions(currency_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_contribution_enrollment_period ON benefit_contributions(tenant_id, enrollment_id, payroll_period_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_contribution_period ON benefit_contributions(payroll_period_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_contributions_tenant ON benefit_contributions(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_contributions_uid ON benefit_contributions(uid)',
    )),
    ('benefit_coverage_rules', """CREATE TABLE IF NOT EXISTS benefit_coverage_rules (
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
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (plan_id) REFERENCES benefit_plans(id),
    FOREIGN KEY (option_id) REFERENCES benefit_options(id)
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_coverage_rule_plan ON benefit_coverage_rules(plan_id, option_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_coverage_rules_effective_from ON benefit_coverage_rules(effective_from)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_coverage_rules_tenant ON benefit_coverage_rules(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_coverage_rules_uid ON benefit_coverage_rules(uid)',
    )),
    ('benefit_eligibility_criteria', """CREATE TABLE IF NOT EXISTS benefit_eligibility_criteria (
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
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_criterion_profile ON benefit_eligibility_criteria(profile_id, sort_order)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_criteria_tenant ON benefit_eligibility_criteria(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_eligibility_criteria_uid ON benefit_eligibility_criteria(uid)',
    )),
    ('benefit_eligibility_profiles', """CREATE TABLE IF NOT EXISTS benefit_eligibility_profiles (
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
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (benefit_group_id) REFERENCES benefit_groups(id),
    FOREIGN KEY (benefit_plan_id) REFERENCES benefit_plans(id)
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_benefit_group_id ON benefit_eligibility_profiles(benefit_group_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_benefit_plan_id ON benefit_eligibility_profiles(benefit_plan_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_eligibility_profile_code ON benefit_eligibility_profiles(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profile_status ON benefit_eligibility_profiles(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_name ON benefit_eligibility_profiles(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_eligibility_profiles_tenant ON benefit_eligibility_profiles(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_eligibility_profiles_uid ON benefit_eligibility_profiles(uid)',
    )),
    ('benefit_enrollment_dependents', """CREATE TABLE IF NOT EXISTS benefit_enrollment_dependents (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enrollment_id INTEGER NOT NULL,
    dependent_id INTEGER NOT NULL,
    coverage_from DATETIME NOT NULL,
    coverage_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (enrollment_id) REFERENCES benefit_enrollments(id),
    FOREIGN KEY (dependent_id) REFERENCES dependents(id)
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependents_dependent_id ON benefit_enrollment_dependents(dependent_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_dependent_pair ON benefit_enrollment_dependents(tenant_id, enrollment_id, dependent_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependent_enrollment ON benefit_enrollment_dependents(enrollment_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependents_coverage_from ON benefit_enrollment_dependents(coverage_from)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_dependents_tenant ON benefit_enrollment_dependents(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_dependents_uid ON benefit_enrollment_dependents(uid)',
    )),
    ('benefit_enrollment_windows', """CREATE TABLE IF NOT EXISTS benefit_enrollment_windows (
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
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_benefit_group_id ON benefit_enrollment_windows(benefit_group_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_window_code ON benefit_enrollment_windows(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_window_status ON benefit_enrollment_windows(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_name ON benefit_enrollment_windows(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_starts_at ON benefit_enrollment_windows(starts_at)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_windows_tenant ON benefit_enrollment_windows(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_windows_uid ON benefit_enrollment_windows(uid)',
    )),
    ('benefit_enrollments', """CREATE TABLE IF NOT EXISTS benefit_enrollments (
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
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_employee_id ON benefit_enrollments(employee_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_employment_id ON benefit_enrollments(employment_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_benefit_group_id ON benefit_enrollments(benefit_group_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_currency_id ON benefit_enrollments(currency_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollment_version ON benefit_enrollments(tenant_id, employee_id, plan_id, option_id, effective_from)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_employee ON benefit_enrollments(employee_id, effective_from)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollment_status ON benefit_enrollments(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_enrollments_tenant ON benefit_enrollments(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_enrollments_uid ON benefit_enrollments(uid)',
    )),
    ('benefit_groups', """CREATE TABLE IF NOT EXISTS benefit_groups (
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
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_group_code ON benefit_groups(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_group_status ON benefit_groups(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_groups_name ON benefit_groups(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_groups_tenant ON benefit_groups(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_groups_uid ON benefit_groups(uid)',
    )),
    ('benefit_options', """CREATE TABLE IF NOT EXISTS benefit_options (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    coverage_target VARCHAR(32) NOT NULL DEFAULT 'EMPLOYEE' CHECK (coverage_target IN ('EMPLOYEE', 'EMPLOYEE_SPOUSE', 'EMPLOYEE_CHILD', 'FAMILY', 'CUSTOM')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_option_code ON benefit_options(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_option_status ON benefit_options(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_options_name ON benefit_options(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_options_sort_order ON benefit_options(sort_order)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_options_tenant ON benefit_options(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_options_uid ON benefit_options(uid)',
    )),
    ('benefit_plan_options', """CREATE TABLE IF NOT EXISTS benefit_plan_options (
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
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_option_pair ON benefit_plan_options(tenant_id, plan_id, option_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_option_plan ON benefit_plan_options(plan_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_options_sort_order ON benefit_plan_options(sort_order)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_options_tenant ON benefit_plan_options(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_options_uid ON benefit_plan_options(uid)',
    )),
    ('benefit_plan_years', """CREATE TABLE IF NOT EXISTS benefit_plan_years (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    legal_entity_id INTEGER,
    start_date DATETIME NOT NULL,
    end_date DATETIME NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_year_code ON benefit_plan_years(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_year_status ON benefit_plan_years(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_years_name ON benefit_plan_years(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_years_start_date ON benefit_plan_years(start_date)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_years_tenant ON benefit_plan_years(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_years_uid ON benefit_plan_years(uid)',
    )),
    ('benefit_plans', """CREATE TABLE IF NOT EXISTS benefit_plans (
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
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (program_id) REFERENCES benefit_programs(id)
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plan_code ON benefit_plans(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_program ON benefit_plans(program_id)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plan_status ON benefit_plans(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plans_name ON benefit_plans(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plans_sort_order ON benefit_plans(sort_order)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_plans_tenant ON benefit_plans(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_plans_uid ON benefit_plans(uid)',
    )),
    ('benefit_programs', """CREATE TABLE IF NOT EXISTS benefit_programs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) NOT NULL,
    name VARCHAR(200) NOT NULL,
    legal_entity_id INTEGER,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)""", (
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_program_code ON benefit_programs(tenant_id, code)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_program_status ON benefit_programs(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_programs_name ON benefit_programs(name)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_programs_tenant ON benefit_programs(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_programs_uid ON benefit_programs(uid)',
    )),
    ('benefit_rates', """CREATE TABLE IF NOT EXISTS benefit_rates (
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
    status VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (plan_id) REFERENCES benefit_plans(id),
    FOREIGN KEY (option_id) REFERENCES benefit_options(id)
)""", (
        'CREATE INDEX IF NOT EXISTS idx_benefit_rate_plan ON benefit_rates(plan_id, option_id, effective_from)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_rate_status ON benefit_rates(status)',
        'CREATE INDEX IF NOT EXISTS idx_benefit_rates_tenant ON benefit_rates(tenant_id)',
        'CREATE UNIQUE INDEX IF NOT EXISTS ux_benefit_rates_uid ON benefit_rates(uid)',
    )),
)

REQUIRED_COLUMNS = {
    'benefit_contributions': (
        'created_by',
        'updated_by',
        'id',
        'enrollment_id',
        'payroll_period_id',
        'employee_amount',
        'employer_amount',
        'currency_id',
        'status',
        'payroll_batch_id',
        'input_line_id',
        'generated_at',
        'void_reason',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_coverage_rules': (
        'created_by',
        'updated_by',
        'id',
        'plan_id',
        'option_id',
        'coverage_basis',
        'flat_amount',
        'salary_multiple',
        'min_amount',
        'max_amount',
        'rounding_mode',
        'rounding_unit',
        'effective_from',
        'effective_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_eligibility_criteria': (
        'created_by',
        'updated_by',
        'id',
        'profile_id',
        'field_code',
        'operator',
        'value_text',
        'value_number',
        'value_to',
        'is_negated',
        'sort_order',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_eligibility_profiles': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'benefit_group_id',
        'benefit_plan_id',
        'combine_logic',
        'effective_from',
        'effective_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_enrollment_dependents': (
        'created_by',
        'updated_by',
        'id',
        'enrollment_id',
        'dependent_id',
        'coverage_from',
        'coverage_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_enrollment_windows': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'window_type',
        'benefit_group_id',
        'starts_at',
        'ends_at',
        'allow_changes',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_enrollments': (
        'created_by',
        'updated_by',
        'id',
        'employee_id',
        'employment_id',
        'payroll_profile_id',
        'benefit_group_id',
        'plan_id',
        'option_id',
        'plan_year_id',
        'coverage_tier',
        'deduction_start_period_id',
        'deduction_end_period_id',
        'coverage_amount',
        'employee_contribution',
        'employer_contribution',
        'currency_id',
        'calc_snapshot_json',
        'status',
        'source',
        'window_id',
        'eoi_status',
        'billing_required',
        'effective_from',
        'effective_to',
        'change_reason',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_groups': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'legal_entity_id',
        'waiting_period_value',
        'waiting_period_unit',
        'waiting_start_rule',
        'pay_basis',
        'effective_from',
        'effective_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_options': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'coverage_target',
        'sort_order',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_plan_options': (
        'created_by',
        'updated_by',
        'id',
        'plan_id',
        'option_id',
        'is_default',
        'sort_order',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_plan_years': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'legal_entity_id',
        'start_date',
        'end_date',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_plans': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'program_id',
        'benefit_type',
        'contribution_item_code',
        'requires_employee_contribution',
        'allows_dependent',
        'is_mandatory',
        'sort_order',
        'effective_from',
        'effective_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_programs': (
        'created_by',
        'updated_by',
        'id',
        'code',
        'name',
        'legal_entity_id',
        'effective_from',
        'effective_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
    'benefit_rates': (
        'created_by',
        'updated_by',
        'id',
        'plan_id',
        'option_id',
        'calc_method',
        'flat_amount',
        'percent_rate',
        'employer_share_percent',
        'min_amount',
        'max_amount',
        'rounding_mode',
        'rounding_unit',
        'effective_from',
        'effective_to',
        'status',
        'created_at',
        'updated_at',
        'tenant_id',
        'uid',
    ),
}

REQUIRED_INDEXES = {
    'benefit_contributions': (
        'idx_benefit_contributions_currency_id',
        'ux_benefit_contribution_enrollment_period',
        'idx_benefit_contribution_period',
        'idx_benefit_contributions_tenant',
        'ux_benefit_contributions_uid',
    ),
    'benefit_coverage_rules': (
        'idx_benefit_coverage_rule_plan',
        'idx_benefit_coverage_rules_effective_from',
        'idx_benefit_coverage_rules_tenant',
        'ux_benefit_coverage_rules_uid',
    ),
    'benefit_eligibility_criteria': (
        'idx_benefit_criterion_profile',
        'idx_benefit_eligibility_criteria_tenant',
        'ux_benefit_eligibility_criteria_uid',
    ),
    'benefit_eligibility_profiles': (
        'idx_benefit_eligibility_profiles_benefit_group_id',
        'idx_benefit_eligibility_profiles_benefit_plan_id',
        'ux_benefit_eligibility_profile_code',
        'idx_benefit_eligibility_profile_status',
        'idx_benefit_eligibility_profiles_name',
        'idx_benefit_eligibility_profiles_tenant',
        'ux_benefit_eligibility_profiles_uid',
    ),
    'benefit_enrollment_dependents': (
        'idx_benefit_enrollment_dependents_dependent_id',
        'ux_benefit_enrollment_dependent_pair',
        'idx_benefit_enrollment_dependent_enrollment',
        'idx_benefit_enrollment_dependents_coverage_from',
        'idx_benefit_enrollment_dependents_tenant',
        'ux_benefit_enrollment_dependents_uid',
    ),
    'benefit_enrollment_windows': (
        'idx_benefit_enrollment_windows_benefit_group_id',
        'ux_benefit_enrollment_window_code',
        'idx_benefit_enrollment_window_status',
        'idx_benefit_enrollment_windows_name',
        'idx_benefit_enrollment_windows_starts_at',
        'idx_benefit_enrollment_windows_tenant',
        'ux_benefit_enrollment_windows_uid',
    ),
    'benefit_enrollments': (
        'idx_benefit_enrollments_employee_id',
        'idx_benefit_enrollments_employment_id',
        'idx_benefit_enrollments_benefit_group_id',
        'idx_benefit_enrollments_currency_id',
        'ux_benefit_enrollment_version',
        'idx_benefit_enrollment_employee',
        'idx_benefit_enrollment_status',
        'idx_benefit_enrollments_tenant',
        'ux_benefit_enrollments_uid',
    ),
    'benefit_groups': (
        'ux_benefit_group_code',
        'idx_benefit_group_status',
        'idx_benefit_groups_name',
        'idx_benefit_groups_tenant',
        'ux_benefit_groups_uid',
    ),
    'benefit_options': (
        'ux_benefit_option_code',
        'idx_benefit_option_status',
        'idx_benefit_options_name',
        'idx_benefit_options_sort_order',
        'idx_benefit_options_tenant',
        'ux_benefit_options_uid',
    ),
    'benefit_plan_options': (
        'ux_benefit_plan_option_pair',
        'idx_benefit_plan_option_plan',
        'idx_benefit_plan_options_sort_order',
        'idx_benefit_plan_options_tenant',
        'ux_benefit_plan_options_uid',
    ),
    'benefit_plan_years': (
        'ux_benefit_plan_year_code',
        'idx_benefit_plan_year_status',
        'idx_benefit_plan_years_name',
        'idx_benefit_plan_years_start_date',
        'idx_benefit_plan_years_tenant',
        'ux_benefit_plan_years_uid',
    ),
    'benefit_plans': (
        'ux_benefit_plan_code',
        'idx_benefit_plan_program',
        'idx_benefit_plan_status',
        'idx_benefit_plans_name',
        'idx_benefit_plans_sort_order',
        'idx_benefit_plans_tenant',
        'ux_benefit_plans_uid',
    ),
    'benefit_programs': (
        'ux_benefit_program_code',
        'idx_benefit_program_status',
        'idx_benefit_programs_name',
        'idx_benefit_programs_tenant',
        'ux_benefit_programs_uid',
    ),
    'benefit_rates': (
        'idx_benefit_rate_plan',
        'idx_benefit_rate_status',
        'idx_benefit_rates_tenant',
        'ux_benefit_rates_uid',
    ),
}

# 新增枚举类型: (enum_type_id, 中文名, ((code, name, name_en), ...))
NEW_ENUMS = (
    ('benefit_calc_method', '计算方式', (
        ('FLAT', '固定金额', 'FLAT'),
        ('PERCENT_OF_SALARY', '按薪资比例', 'PERCENT_OF_SALARY'),
        ('COMPOSITE', '组合', 'COMPOSITE'),
        ('MANUAL', '手工', 'MANUAL'),
    )),
    ('benefit_combine_logic', '组合逻辑', (
        ('ALL', '全部满足', 'ALL'),
        ('ANY', '任一满足', 'ANY'),
    )),
    ('benefit_contribution_status', '过账状态', (
        ('PENDING', '待过账', 'PENDING'),
        ('POSTED', '已过账', 'POSTED'),
        ('VOID', '已作废', 'VOID'),
    )),
    ('benefit_coverage_basis', '保额基准', (
        ('FLAT', '固定保额', 'FLAT'),
        ('MULTIPLE_OF_SALARY', '薪资倍数', 'MULTIPLE_OF_SALARY'),
        ('MANUAL', '手工', 'MANUAL'),
    )),
    ('benefit_coverage_target', '覆盖对象', (
        ('EMPLOYEE', '员工本人', 'EMPLOYEE'),
        ('EMPLOYEE_SPOUSE', '员工配偶', 'EMPLOYEE_SPOUSE'),
        ('EMPLOYEE_CHILD', '员工子女', 'EMPLOYEE_CHILD'),
        ('FAMILY', '家庭', 'FAMILY'),
        ('CUSTOM', '自定义', 'CUSTOM'),
    )),
    ('benefit_coverage_tier', '保障层级', (
        ('EE', '员工', 'EE'),
        ('EE_SP', '员工+配偶', 'EE_SP'),
        ('EE_CH', '员工+子女', 'EE_CH'),
        ('FAMILY', '家庭', 'FAMILY'),
    )),
    ('benefit_eligibility_field', '判据字段', (
        ('EMPLOYMENT_TYPE', '用工类型', 'EMPLOYMENT_TYPE'),
        ('JOB_GRADE', '职级', 'JOB_GRADE'),
        ('LEGAL_ENTITY', '法人主体', 'LEGAL_ENTITY'),
        ('SERVICE_YEARS', '司龄', 'SERVICE_YEARS'),
        ('AGE', '年龄', 'AGE'),
        ('BASE_AMOUNT', '薪资基数', 'BASE_AMOUNT'),
        ('SOCIAL_INSURANCE_CITY', '社保城市', 'SOCIAL_INSURANCE_CITY'),
        ('PAY_FREQUENCY', '薪资频率', 'PAY_FREQUENCY'),
    )),
    ('benefit_enrollment_source', '参保来源', (
        ('SELF_SERVICE', '员工自助', 'SELF_SERVICE'),
        ('ADMIN', '管理员', 'ADMIN'),
        ('AUTO_ENROLL', '自动参保', 'AUTO_ENROLL'),
    )),
    ('benefit_enrollment_status', '参保状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('APPROVED', '已批准', 'APPROVED'),
        ('ACTIVE', '生效', 'ACTIVE'),
        ('ENDED', '已终止', 'ENDED'),
        ('REJECTED', '已驳回', 'REJECTED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
        ('WAIVED', '已放弃', 'WAIVED'),
    )),
    ('benefit_eoi_status', '证明状态', (
        ('NOT_REQUIRED', '无需证明', 'NOT_REQUIRED'),
        ('PENDING', '待证明', 'PENDING'),
        ('APPROVED', '已通过', 'APPROVED'),
        ('REJECTED', '已驳回', 'REJECTED'),
    )),
    ('benefit_operator', '操作符', (
        ('EQ', '等于', 'EQ'),
        ('NE', '不等于', 'NE'),
        ('GT', '大于', 'GT'),
        ('GE', '大于等于', 'GE'),
        ('LT', '小于', 'LT'),
        ('LE', '小于等于', 'LE'),
        ('IN', '在列表中', 'IN'),
        ('BETWEEN', '区间', 'BETWEEN'),
    )),
    ('benefit_pay_basis', '薪资口径', (
        ('BASE_SALARY', '基本工资', 'BASE_SALARY'),
        ('FIXED_AMOUNT', '固定金额', 'FIXED_AMOUNT'),
        ('CUSTOM', '自定义', 'CUSTOM'),
    )),
    ('benefit_type', '福利类型', (
        ('INSURANCE', '保险', 'INSURANCE'),
        ('ALLOWANCE', '津贴', 'ALLOWANCE'),
        ('REIMBURSEMENT', '报销', 'REIMBURSEMENT'),
        ('PENSION', '年金', 'PENSION'),
        ('SAVINGS', '储蓄', 'SAVINGS'),
        ('OTHER', '其他', 'OTHER'),
    )),
    ('benefit_waiting_start', '等待期起算', (
        ('HIRE_DATE', '入职日', 'HIRE_DATE'),
        ('PERIOD_START', '周期开始', 'PERIOD_START'),
        ('FIRST_OF_MONTH', '当月1日', 'FIRST_OF_MONTH'),
    )),
    ('benefit_waiting_unit', '等待期单位', (
        ('DAY', '天', 'DAY'),
        ('WEEK', '周', 'WEEK'),
        ('MONTH', '月', 'MONTH'),
        ('YEAR', '年', 'YEAR'),
    )),
    ('benefit_window_status', '窗口状态', (
        ('PLANNED', '计划', 'PLANNED'),
        ('OPEN', '开放', 'OPEN'),
        ('CLOSED', '已关闭', 'CLOSED'),
    )),
    ('benefit_window_type', '窗口类型', (
        ('NEW_HIRE', '新入职', 'NEW_HIRE'),
        ('OPEN_ENROLLMENT', '年度开放期', 'OPEN_ENROLLMENT'),
        ('EVENT', '事件', 'EVENT'),
    )),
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


def _insert_enum_value(conn, enum_type_id, code, name, name_en):
    if conn.execute('SELECT 1 FROM %s WHERE enum_type_id=? AND code=?' % ENUM_VALUE_TABLE,
                    (enum_type_id, code)).fetchone():
        print('  - [SKIP] enum_value %s.%s' % (enum_type_id, code))
        return False
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
        (enum_type_id,)).fetchone()
    sort_order = int(row[0] or 0) + 1
    conn.execute(
        'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
        "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))"
        % ENUM_VALUE_TABLE,
        (enum_type_id, code, name, name_en, sort_order))
    print('  + INSERT enum_value %s.%s' % (enum_type_id, code))
    return True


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
        for code, name, name_en in values:
            _insert_enum_value(conn, enum_type_id, code, name, name_en)

    # 工资项编码字典扩 4 个福利项（v537 建的枚举类型；缺失则跳过）
    if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                        (PAYROLL_ITEM_CODE_ENUM,)).fetchone():
        print('  - [SKIP] 枚举类型 %s 不存在' % PAYROLL_ITEM_CODE_ENUM)
        return
    for code, name in PAYROLL_ITEM_CODE_EXTRA:
        _insert_enum_value(conn, PAYROLL_ITEM_CODE_ENUM, code, name, code)


def _do_tables(conn):
    created = 0
    for table, ddl, index_sqls in TABLES:
        if _has_table(conn, table):
            print('  - [SKIP] 表 %s 已存在' % table)
            continue
        conn.execute(ddl)
        for sql in index_sqls:
            conn.execute(sql)
        created += 1
        print('  + CREATE TABLE %s（含 %d 条索引）' % (table, len(index_sqls)))
    print('  + 新建福利表 %d / %d' % (created, len(TABLES)))


def _ensure_is_pre_tax(conn):
    if not _has_table(conn, PAYROLL_ITEM_TABLE):
        print('  - [SKIP] %s 不存在，is_pre_tax 交由 schema 建表' % PAYROLL_ITEM_TABLE)
        return
    if 'is_pre_tax' in _column_names(conn, PAYROLL_ITEM_TABLE):
        print('  - [SKIP] %s.is_pre_tax 已存在' % PAYROLL_ITEM_TABLE)
        return
    conn.execute('ALTER TABLE %s ADD COLUMN is_pre_tax INTEGER NOT NULL DEFAULT 0'
                 % PAYROLL_ITEM_TABLE)
    print('  + ALTER TABLE %s ADD COLUMN is_pre_tax' % PAYROLL_ITEM_TABLE)


def _do_seeds(conn):
    """播 4 个福利工资项（tenant 1）；is_pre_tax 列由 _ensure_is_pre_tax 先补齐。"""
    if not _has_table(conn, PAYROLL_ITEM_TABLE):
        print('  - [SKIP] %s 不存在，福利工资项种子交由 schema 建库' % PAYROLL_ITEM_TABLE)
        return
    if 'is_pre_tax' not in _column_names(conn, PAYROLL_ITEM_TABLE):
        print('  - [SKIP] %s.is_pre_tax 缺失，跳过种子' % PAYROLL_ITEM_TABLE)
        return
    inserted = 0
    for (code, name, category, unit, calc_type,
         is_taxable, is_si_base, is_pre_tax, sort_order) in PAYROLL_ITEM_SEEDS:
        if conn.execute('SELECT 1 FROM %s WHERE tenant_id=? AND code=?'
                        % PAYROLL_ITEM_TABLE, (TENANT_ID, code)).fetchone():
            print('  - [SKIP] 工资项 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, category, source_item_code, unit, calc_type, '
            'is_taxable, is_si_base, is_pre_tax, sort_order, status, tenant_id, '
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, "
            "datetime('now'), datetime('now'))" % PAYROLL_ITEM_TABLE,
            (code, name, category, code, unit, calc_type, is_taxable, is_si_base,
             is_pre_tax, sort_order, TENANT_ID))
        inserted += 1
    print('  + INSERT 福利工资项种子 %d 条' % inserted)


def migrate_conn(conn):
    """在已打开连接上建 14 表 + 枚举 + is_pre_tax + 福利工资项种子。

    注意: item_code 列级 CHECK 的整表重建需要独立事务，只在 migrate(db_path) 中执行。
    """
    _do_tables(conn)
    _do_enums(conn)
    _ensure_is_pre_tax(conn)
    _do_seeds(conn)
    return True


def _rebuild_input_line_check(db_path, values):
    """整表重建 attendance_payroll_input_lines，对齐 item_code 值域。

    rebuild_table_with_checks 自管 BEGIN / COMMIT（PRAGMA foreign_keys=OFF），
    不能与外层事务共用连接，故独立调用。
    """
    from meta.core.schema_generator import rebuild_table_with_checks

    rebuilt = rebuild_table_with_checks(
        str(db_path), INPUT_LINE_TABLE, {'item_code': list(values)})
    if rebuilt:
        print('  + 重建 %s 对齐 item_code CHECK（%d 值）' % (INPUT_LINE_TABLE, len(values)))
    else:
        print('  - [SKIP] %s.item_code CHECK 无需重建' % INPUT_LINE_TABLE)
    return rebuilt


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v545] DB 不存在: %s' % path)
        return False
    # ① 先独立完成 item_code 整表重建（保留存量明细行，完成后表结构即 17 值）
    _rebuild_input_line_check(path, INPUT_LINE_ITEM_CODES)
    # ② 再在单事务里建 14 表 + 枚举 + is_pre_tax
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v545] 开始: 福利 14 表 + 17 组枚举 + 工资项编码扩 4 值 + is_pre_tax')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v545] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if not _has_table(conn, TABLES[0][0]):
            print('[v545 verify] [SKIP] %s 不存在（快照库走 schema 建表）' % TABLES[0][0])
            return True
        problems = []
        for table, _ddl, _index_sqls in TABLES:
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

        if _has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE):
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
            if conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                            (PAYROLL_ITEM_CODE_ENUM,)).fetchone():
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (PAYROLL_ITEM_CODE_ENUM,)).fetchall()}
                miss = [c for c, _n in PAYROLL_ITEM_CODE_EXTRA if c not in codes]
                if miss:
                    problems.append('payroll_item_code 缺值: %s' % ', '.join(miss))

        if _has_table(conn, PAYROLL_ITEM_TABLE):
            columns = _column_names(conn, PAYROLL_ITEM_TABLE)
            if 'is_pre_tax' not in columns:
                problems.append('缺列: payroll_items.is_pre_tax')
            else:
                seeded = {row[0] for row in conn.execute(
                    "SELECT code FROM %s WHERE tenant_id=? AND code LIKE 'BENEFIT_%%'"
                    % PAYROLL_ITEM_TABLE, (TENANT_ID,)).fetchall()}
                miss = [s[0] for s in PAYROLL_ITEM_SEEDS if s[0] not in seeded]
                if miss:
                    problems.append('工资项种子缺失: %s' % ', '.join(miss))
                pre_tax = {row[0] for row in conn.execute(
                    "SELECT code FROM %s WHERE tenant_id=? AND is_pre_tax=1 "
                    "AND code LIKE 'BENEFIT_%%'" % PAYROLL_ITEM_TABLE,
                    (TENANT_ID,)).fetchall()}
                if pre_tax != {'BENEFIT_EE_PRE_TAX'}:
                    problems.append('福利项 is_pre_tax 口径漂移: %s'
                                    % ', '.join(sorted(pre_tax)) or '空')

        if _has_table(conn, INPUT_LINE_TABLE):
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (INPUT_LINE_TABLE,)).fetchone()
            ddl = (row[0] if row else '') or ''
            miss = [c for c in INPUT_LINE_ITEM_CODES if "'%s'" % c not in ddl]
            if miss:
                problems.append('item_code CHECK 缺值: %s' % ', '.join(miss))

        if problems:
            print('[v545 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v545 verify] OK: 14 表 / 索引 / 17 组枚举 / item_code 17 值 / is_pre_tax')
        return True
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v545 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v545 rollback] 撤销福利结构与工资项扩展')
        conn.execute('BEGIN IMMEDIATE')
        for table, _ddl, _index_sqls in reversed(TABLES):
            if _has_table(conn, table):
                conn.execute('DROP TABLE IF EXISTS %s' % table)
                print('  - DROP TABLE %s' % table)
        if _has_table(conn, ENUM_VALUE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                             (enum_type_id,))
            for code, _name in PAYROLL_ITEM_CODE_EXTRA:
                conn.execute('DELETE FROM %s WHERE enum_type_id=? AND code=?'
                             % ENUM_VALUE_TABLE, (PAYROLL_ITEM_CODE_ENUM, code))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        if _has_table(conn, INPUT_LINE_TABLE):
            conn.execute("DELETE FROM %s WHERE item_code LIKE 'BENEFIT_%%'" % INPUT_LINE_TABLE)
        if _has_table(conn, PAYROLL_ITEM_TABLE):
            conn.execute("DELETE FROM %s WHERE tenant_id=? AND code LIKE 'BENEFIT_%%'"
                         % PAYROLL_ITEM_TABLE, (TENANT_ID,))
        conn.commit()
        print('[v545 rollback] 已删 14 表 / 17 组枚举 / 4 个工资项编码值 / 福利工资项种子 / BENEFIT_* 明细行')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    # 表已删，再独立把 item_code CHECK 复原为 13 值（整表重建，自管事务）
    _rebuild_input_line_check(path, INPUT_LINE_ITEM_CODES_LEGACY)

    # 尽力删除 is_pre_tax（SQLite >= 3.35 支持 DROP COLUMN）
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if _has_table(conn, PAYROLL_ITEM_TABLE) and \
                'is_pre_tax' in _column_names(conn, PAYROLL_ITEM_TABLE):
            try:
                conn.execute('ALTER TABLE %s DROP COLUMN is_pre_tax' % PAYROLL_ITEM_TABLE)
                conn.commit()
                print('  - DROP COLUMN payroll_items.is_pre_tax')
            except sqlite3.Error as error:
                print('  - [WARN] 无法删除 payroll_items.is_pre_tax: %s' % error)
    finally:
        conn.close()
    return True
