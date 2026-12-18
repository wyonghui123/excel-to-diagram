# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构与元数据迁移按平台既有口径直写 DDL + enum_types/enum_values +
# permissions + menus/menu_permissions + type_definitions/number_sequences。
"""[Finance Expense Control P0] 财务费控与差旅费用管理元数据迁移（v603）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §10.1
编号: spec 写作 v602，实施时 meta/migrations 最新为 v602，故顺延为 v603。

覆盖:
  1. 8 张 P0 表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 标准索引；
  2. 31 组枚举（§4.16 21 组 + P0 辅助枚举 10 组）；
  3. canonical 权限码全集（与 YAML authorization/seeds.permissions 完全一致）；
  4. 4 个 P0 菜单（parent_menu=finance-resource-master）+ menu_permissions；
  5. 编号序列 EXP_STD/PAY_STD + type_definitions 头类型（报销 5 + 请求 3 + 预支 1）；
  6. 默认费用类别 6 条 + 费控控制参数 7 条。

幂等: 建表/索引 IF NOT EXISTS；枚举/权限/菜单/种子按业务键判重。
回滚: 仅当 8 张业务表均为空时允许，按索引→表→种子顺序清理。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
)

TENANT_ID = 1
GROUP_CODE = 'finance-resource-master'
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'
MENU_TABLE = 'menus'
MENU_PERMISSION_TABLE = 'menu_permissions'
PARAM_TABLE = 'control_parameter_defs'
SEQUENCE_TABLE = 'number_sequences'
TYPE_TABLE = 'type_definitions'

TABLE_NAMES: Tuple[str, ...] = (
    'expense_categories',
    'expense_policies',
    'expense_policy_rules',
    'expense_claims',
    'expense_claim_lines',
    'expense_claim_allocations',
    'expense_compliance_findings',
    'expense_payments',
)

TABLE_DDL: Dict[str, str] = {
    'expense_categories': """
CREATE TABLE IF NOT EXISTS expense_categories (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_policies': """
CREATE TABLE IF NOT EXISTS expense_policies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_policy_rules': """
CREATE TABLE IF NOT EXISTS expense_policy_rules (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_claims': """
CREATE TABLE IF NOT EXISTS expense_claims (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    document_type_id INTEGER,
    id INTEGER PRIMARY KEY,
    claim_no VARCHAR(40) NOT NULL,
    title VARCHAR(160),
    requester_employee_id INTEGER NOT NULL,
    org_id INTEGER NOT NULL,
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
    FOREIGN KEY (currency_id) REFERENCES currencies(id),
    FOREIGN KEY (policy_id) REFERENCES expense_policies(id)
)""",
    'expense_claim_lines': """
CREATE TABLE IF NOT EXISTS expense_claim_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_claim_allocations': """
CREATE TABLE IF NOT EXISTS expense_claim_allocations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_compliance_findings': """
CREATE TABLE IF NOT EXISTS expense_compliance_findings (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_payments': """
CREATE TABLE IF NOT EXISTS expense_payments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    payment_no VARCHAR(40) NOT NULL,
    claim_id INTEGER,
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
)""",
}

# 运行期还原 SQLite 自增主键词元（与 generated_schema.sql 对齐）
TABLE_DDL = _ms_ddl(TABLE_DDL)

INDEX_SQLS: Tuple[str, ...] = (
    # expense_categories
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_category_code ON expense_categories(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_expense_category_parent ON expense_categories(parent_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_category_group ON expense_categories(category_group)',
    'CREATE INDEX IF NOT EXISTS idx_expense_category_status ON expense_categories(status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_categories_name ON expense_categories(name)',
    'CREATE INDEX IF NOT EXISTS idx_expense_categories_sort_order ON expense_categories(sort_order)',
    'CREATE INDEX IF NOT EXISTS idx_expense_categories_tenant ON expense_categories(tenant_id)',
    # expense_policies
    'CREATE INDEX IF NOT EXISTS idx_expense_policies_org_id ON expense_policies(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policies_position_id ON expense_policies(position_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policies_currency_id ON expense_policies(currency_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_policy_code ON expense_policies(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_status_effective ON expense_policies(status, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_scope ON expense_policies(scope_type, scope_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policies_name ON expense_policies(name)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policies_tenant ON expense_policies(tenant_id)',
    # expense_policy_rules
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_rules_currency_id ON expense_policy_rules(currency_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_policy_rule_code ON expense_policy_rules(tenant_id, policy_id, rule_code)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_rule_policy_status ON expense_policy_rules(policy_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_rule_category ON expense_policy_rules(expense_category_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_rules_priority ON expense_policy_rules(priority)',
    'CREATE INDEX IF NOT EXISTS idx_expense_policy_rules_tenant ON expense_policy_rules(tenant_id)',
    # expense_claims
    'CREATE INDEX IF NOT EXISTS idx_expense_claims_currency_id ON expense_claims(currency_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_claim_no ON expense_claims(tenant_id, claim_no)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_requester_status ON expense_claims(requester_employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_status_submitted ON expense_claims(status, submitted_at)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_org ON expense_claims(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claims_id ON expense_claims(id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claims_tenant ON expense_claims(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_claims_uid ON expense_claims(uid)',
    # expense_claim_lines
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_project_id ON expense_claim_lines(project_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_project_task_id ON expense_claim_lines(project_task_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_claim_line_no ON expense_claim_lines(tenant_id, claim_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_line_claim ON expense_claim_lines(claim_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_line_card_txn ON expense_claim_lines(corporate_card_transaction_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_line_category ON expense_claim_lines(expense_category_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_description ON expense_claim_lines(description)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_lines_tenant ON expense_claim_lines(tenant_id)',
    # expense_claim_allocations
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_org_id ON expense_claim_allocations(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_project_id ON expense_claim_allocations(project_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_project_task_id ON expense_claim_allocations(project_task_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_claim_allocation_seq ON expense_claim_allocations(tenant_id, line_id, seq)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_allocation_claim ON expense_claim_allocations(claim_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_allocation_line ON expense_claim_allocations(line_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_allocations_tenant ON expense_claim_allocations(tenant_id)',
    # expense_compliance_findings
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_finding_idem ON expense_compliance_findings(tenant_id, claim_id, line_id, policy_rule_id, finding_code)',
    'CREATE INDEX IF NOT EXISTS idx_expense_finding_claim_status ON expense_compliance_findings(claim_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_finding_severity_status ON expense_compliance_findings(severity, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_compliance_findings_message ON expense_compliance_findings(message)',
    'CREATE INDEX IF NOT EXISTS idx_expense_compliance_findings_id ON expense_compliance_findings(id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_compliance_findings_tenant ON expense_compliance_findings(tenant_id)',
    # expense_payments
    'CREATE INDEX IF NOT EXISTS idx_expense_payments_currency_id ON expense_payments(currency_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_payment_no ON expense_payments(tenant_id, payment_no)',
    'CREATE INDEX IF NOT EXISTS idx_expense_payment_claim_payee ON expense_payments(claim_id, payee_type, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_payment_status ON expense_payments(status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_payment_batch ON expense_payments(export_batch_no)',
    'CREATE INDEX IF NOT EXISTS idx_expense_payments_id ON expense_payments(id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_payments_tenant ON expense_payments(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_expense_payments_uid ON expense_payments(uid)',
)

#: §4.16 21 组 + P0 辅助枚举 10 组
NEW_ENUMS: List[Tuple[str, str, List[Tuple[str, str, str]]]] = [
    ('expense_category_group', '费用类别分组', [
        ('travel', '差旅', 'Travel'), ('lodging', '住宿', 'Lodging'), ('meal', '餐饮', 'Meal'),
        ('transport', '交通', 'Transport'), ('office', '办公', 'Office'),
        ('entertainment', '招待', 'Entertainment'), ('other', '其他', 'Other'),
    ]),
    ('expense_claim_status', '报销单业务状态', [
        ('draft', '草稿', 'Draft'), ('submitted', '已提交', 'Submitted'),
        ('pending_approval', '待审批', 'Pending Approval'), ('audit_pending', '待审计', 'Audit Pending'),
        ('approved', '已批准', 'Approved'), ('ready_for_payment', '待付款', 'Ready For Payment'),
        ('paid', '已付款', 'Paid'), ('closed', '已关闭', 'Closed'),
        ('returned', '已退回', 'Returned'), ('rejected', '已拒绝', 'Rejected'),
        ('withdrawn', '已撤回', 'Withdrawn'), ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_claim_line_status', '报销明细行状态', [
        ('active', '有效', 'Active'), ('adjusted', '已调整', 'Adjusted'),
        ('returned', '已退回', 'Returned'), ('short_paid', '少付', 'Short Paid'),
        ('rejected', '已拒绝', 'Rejected'),
    ]),
    ('expense_funding_source', '费用资金性质', [
        ('employee_personal', '员工垫付', 'Employee Personal'),
        ('corporate_card', '公司卡', 'Corporate Card'),
        ('corporate_paid', '企业直付', 'Corporate Paid'),
    ]),
    ('expense_line_source_type', '费用明细数据来源', [
        ('manual', '手工录入', 'Manual'), ('card', '公司卡流水', 'Card'),
        ('travel_order', '差旅订单', 'Travel Order'), ('corporate_payment', '企业支付', 'Corporate Payment'),
        ('agent', '智能助手', 'Agent'), ('import', '导入', 'Import'),
    ]),
    ('expense_request_status', '事前申请状态', [
        ('draft', '草稿', 'Draft'), ('submitted', '已提交', 'Submitted'),
        ('pending_approval', '待审批', 'Pending Approval'), ('approved', '已批准', 'Approved'),
        ('rejected', '已拒绝', 'Rejected'), ('withdrawn', '已撤回', 'Withdrawn'),
        ('closed', '已关闭', 'Closed'), ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_advance_status', '预支状态', [
        ('draft', '草稿', 'Draft'), ('submitted', '已提交', 'Submitted'),
        ('pending_approval', '待审批', 'Pending Approval'), ('approved', '已批准', 'Approved'),
        ('rejected', '已拒绝', 'Rejected'), ('paid', '已支付', 'Paid'),
        ('partially_settled', '部分核销', 'Partially Settled'), ('settled', '已结清', 'Settled'),
        ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_budget_type', '费用预算类型', [
        ('global', '全局', 'Global'), ('legal_entity', '法人主体', 'Legal Entity'),
        ('org', '组织', 'Org'), ('project', '项目', 'Project'), ('category', '费用类别', 'Category'),
    ]),
    ('expense_budget_status', '费用预算状态', [
        ('draft', '草稿', 'Draft'), ('active', '生效中', 'Active'), ('closed', '已关闭', 'Closed'),
    ]),
    ('expense_policy_scope', '费用政策适用范围类型', [
        ('global', '全局', 'Global'), ('legal_entity', '法人主体', 'Legal Entity'),
        ('org', '组织', 'Org'), ('position', '岗位', 'Position'),
    ]),
    ('expense_policy_rule_type', '费用政策规则类型', [
        ('limit_per_item', '单笔限额', 'Limit Per Item'), ('limit_per_day', '每日限额', 'Limit Per Day'),
        ('limit_per_trip', '每次行程限额', 'Limit Per Trip'), ('limit_per_month', '每月限额', 'Limit Per Month'),
        ('receipt_required', '票据要求', 'Receipt Required'), ('duplicate_check', '重复检查', 'Duplicate Check'),
        ('allow_personal_expense', '允许个人消费', 'Allow Personal Expense'),
        ('require_request', '要求事前申请', 'Require Request'),
        ('min_advance_age', '预支最小账龄', 'Min Advance Age'),
        ('max_amount_total', '单笔总限额', 'Max Amount Total'),
        ('budget_check', '预算检查', 'Budget Check'),
        ('invoice_verification', '发票查验', 'Invoice Verification'),
        ('cross_scene_check', '跨场景校验', 'Cross Scene Check'),
        ('auto_approve', '自动审批', 'Auto Approve'),
        ('audit_sampling_rate', '审计抽检比例', 'Audit Sampling Rate'),
    ]),
    ('expense_policy_severity', '费用规则严重度', [
        ('warn', '警告', 'Warn'), ('block', '阻断', 'Block'),
        ('short_pay', '少付', 'Short Pay'), ('audit', '转审计', 'Audit'),
    ]),
    ('expense_finding_status', '合规发现处理状态', [
        ('open', '待处理', 'Open'), ('waived', '已豁免', 'Waived'),
        ('resolved', '已解决', 'Resolved'), ('rejected', '已驳回', 'Rejected'),
    ]),
    ('expense_finding_type', '合规发现类型', [
        ('receipt_missing', '缺少票据', 'Receipt Missing'),
        ('receipt_invalid', '票据无效', 'Receipt Invalid'),
        ('policy_limit', '超限额', 'Policy Limit'),
        ('category_not_allowed', '类别不允许', 'Category Not Allowed'),
        ('duplicate_suspected', '疑似重复', 'Duplicate Suspected'),
        ('fx_missing', '缺少汇率', 'FX Missing'),
        ('request_missing', '缺少事前申请', 'Request Missing'),
        ('allocation_invalid', '分摊无效', 'Allocation Invalid'),
        ('card_mismatch', '卡流水不匹配', 'Card Mismatch'),
        ('budget_exceeded', '超预算', 'Budget Exceeded'),
        ('invoice_duplicate', '发票重复', 'Invoice Duplicate'),
        ('invoice_verification_failed', '发票查验失败', 'Invoice Verification Failed'),
        ('location_mismatch', '地点不匹配', 'Location Mismatch'),
        ('itinerary_mismatch', '行程不匹配', 'Itinerary Mismatch'),
        ('time_conflict', '时间冲突', 'Time Conflict'),
        ('merchant_risk', '商户风险', 'Merchant Risk'),
        ('other', '其他', 'Other'),
    ]),
    ('expense_finding_source', '合规发现来源', [
        ('rule', '规则', 'Rule'), ('ai', 'AI', 'AI'),
        ('human', '人工', 'Human'), ('third_party', '第三方', 'Third Party'),
    ]),
    ('expense_document_verification_type', '票据查验类型', [
        ('authenticity', '验真', 'Authenticity'), ('duplicate', '查重', 'Duplicate'),
        ('archive', '归档', 'Archive'),
    ]),
    ('expense_document_verification_result', '票据查验结果', [
        ('passed', '通过', 'Passed'), ('failed', '失败', 'Failed'), ('unknown', '未知', 'Unknown'),
    ]),
    ('expense_document_type', '票据类型', [
        ('vat_invoice', '增值税发票', 'VAT Invoice'), ('e_invoice', '电子发票', 'E-Invoice'),
        ('itinerary', '行程单', 'Itinerary'), ('train_ticket', '火车票', 'Train Ticket'),
        ('receipt', '收据', 'Receipt'), ('other', '其他', 'Other'),
    ]),
    ('expense_card_txn_status', '公司卡流水状态', [
        ('imported', '已导入', 'Imported'), ('matched', '已匹配', 'Matched'),
        ('claimed', '已认领', 'Claimed'), ('ignored', '已忽略', 'Ignored'),
        ('disputed', '争议中', 'Disputed'), ('reversed', '已冲正', 'Reversed'),
    ]),
    ('expense_payment_status', '报销付款状态', [
        ('pending', '待付款', 'Pending'), ('exported', '已导出', 'Exported'),
        ('paid', '已付款', 'Paid'), ('failed', '付款失败', 'Failed'),
        ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_payment_payee_type', '报销付款收款方类型', [
        ('employee', '员工', 'Employee'), ('card_issuer', '发卡行', 'Card Issuer'),
    ]),
    # ---- P0 辅助枚举 ----
    ('expense_active_status', '费控启用状态', [
        ('active', '启用', 'Active'), ('inactive', '停用', 'Inactive'),
    ]),
    ('expense_policy_status', '费用政策状态', [
        ('draft', '草稿', 'Draft'), ('active', '生效中', 'Active'), ('retired', '已停用', 'Retired'),
    ]),
    ('expense_claim_source', '报销单来源', [
        ('self', '本人创建', 'Self'), ('proxy', '代报', 'Proxy'),
        ('agent', '智能助手', 'Agent'), ('import', '导入', 'Import'),
    ]),
    ('expense_policy_rule_limit_unit', '费用政策限额单位', [
        ('item', '单笔', 'Item'), ('day', '每日', 'Day'), ('trip', '每次行程', 'Trip'),
        ('month', '每月', 'Month'), ('total', '合计', 'Total'),
    ]),
    ('expense_claim_allocation_type', '费用分摊类型', [
        ('org', '组织', 'Org'), ('project', '项目', 'Project'),
        ('internal', '内部结算', 'Internal'), ('other', '其他', 'Other'),
    ]),
    ('expense_finding_suggested_action', '合规发现建议处理', [
        ('none', '无', 'None'), ('warn', '警告', 'Warn'),
        ('waive_receipt', '豁免票据', 'Waive Receipt'), ('adjust_amount', '调整金额', 'Adjust Amount'),
        ('short_pay', '少付', 'Short Pay'), ('return', '退回', 'Return'), ('reject', '拒绝', 'Reject'),
    ]),
    ('expense_claim_receipt_status', '报销明细票据状态', [
        ('missing', '缺失', 'Missing'), ('attached', '已附票据', 'Attached'),
        ('verified', '已查验', 'Verified'), ('waived', '已豁免', 'Waived'),
    ]),
    ('expense_claim_policy_status', '报销明细政策状态', [
        ('unchecked', '未检查', 'Unchecked'), ('compliant', '合规', 'Compliant'),
        ('warning', '警告', 'Warning'), ('violation', '违规', 'Violation'),
        ('waived', '已豁免', 'Waived'),
    ]),
    ('expense_claim_approval_status', '报销单审批状态', [
        ('not_required', '无需审批', 'Not Required'), ('pending', '审批中', 'Pending'),
        ('approved', '已通过', 'Approved'), ('rejected', '已拒绝', 'Rejected'),
        ('withdrawn', '已撤回', 'Withdrawn'),
    ]),
    ('expense_claim_audit_status', '报销单审计状态', [
        ('pending', '待审计', 'Pending'), ('in_review', '审计中', 'In Review'),
        ('completed', '审计完成', 'Completed'), ('waived', '审计豁免', 'Waived'),
    ]),
]

#: 唯一声明位置：8 个 YAML 的 authorization.permissions + 标准 CRUD 派生并集
_PERMISSION_SOURCES: Tuple[Tuple[str, str, Tuple[Tuple[str, str], ...]], ...] = (
    ('expense_category', '费用类别', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'))),
    ('expense_policy', '费用政策', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'),
        ('activate', '启用'), ('retire', '停用'))),
    ('expense_policy_rule', '费用政策规则', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'))),
    ('expense_claim', '费用报销单', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'),
        ('submit', '提交'), ('withdraw', '撤回'), ('approve', '审批通过'),
        ('return', '退回'), ('reject', '拒绝'), ('audit', '审计处理'),
        ('recheck', '重跑校验'), ('ai_review', 'AI 审核建议'))),
    ('expense_claim_line', '费用报销明细', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'))),
    ('expense_claim_allocation', '费用分摊', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'))),
    ('expense_compliance_finding', '合规发现', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'),
        ('resolve', '处理'))),
    ('expense_payment', '报销付款', (
        ('create', '新建'), ('read', '查看'), ('update', '修改'), ('delete', '删除'),
        ('export', '导出'), ('receipt', '登记回执'))),
)

PERMISSION_SEED: List[Tuple[str, str]] = [
    ('%s:%s' % (bo, action), '%s-%s' % (bo_name, action_name))
    for bo, bo_name, actions in _PERMISSION_SOURCES
    for action, action_name in actions
]
PERMISSION_CODES: Tuple[str, ...] = tuple(code for code, _name in PERMISSION_SEED)

#: 编号序列（与 YAML seeds.numbering 一致）
SEQUENCES: Tuple[Tuple[str, str, str, str, int, str, str], ...] = (
    ('EXP_STD', '费用报销单编号', 'EXP-{DATE:yyyymm}-{SEQ:5}', 'created_at', 1, 'error',
     '费用报销单号（EXP-yyyymm-#####）'),
    ('PAY_STD', '费用付款指令单号', 'PAY-{DATE:yyyymm}-{SEQ:5}', 'created_at', 1, 'error',
     '报销付款指令号（PAY-yyyymm-#####）'),
    ('REQ_STD', '费用事前申请单号', 'REQ-{DATE:yyyymm}-{SEQ:5}', 'created_at', 1, 'error',
     '事前申请单号（REQ-yyyymm-#####；P1）'),
    ('ADV_STD', '费用预支单号', 'ADV-{DATE:yyyymm}-{SEQ:5}', 'created_at', 1, 'error',
     '预支单号（ADV-yyyymm-#####；P1）'),
)

#: 文档类型种子 (code, name, scope_bo, seq_code, is_default)
TYPE_SEEDS: Tuple[Tuple[str, str, str, str, int], ...] = (
    ('EXP_STD', '标准报销单', 'expense_claim', 'EXP_STD', 1),
    ('EXP_TRAVEL', '差旅报销单', 'expense_claim', 'EXP_STD', 0),
    ('EXP_PER_DIEM', '差旅补贴单', 'expense_claim', 'EXP_STD', 0),
    ('EXP_PREPAID', '预付费报销单', 'expense_claim', 'EXP_STD', 0),
    ('EXP_ADVANCE_CLEARING', '预支核销单', 'expense_claim', 'EXP_STD', 0),
    ('EXP_REQ_TRAVEL_AUTH', '差旅授权申请', 'expense_request', 'REQ_STD', 1),
    ('EXP_REQ_GENERAL', '一般事前申请', 'expense_request', 'REQ_STD', 0),
    ('EXP_REQ_ADVANCE', '预支申请', 'expense_request', 'REQ_STD', 0),
    ('EXP_ADV_STD', '标准预支单', 'expense_advance', 'ADV_STD', 1),
)

#: 默认费用类别 (code, name, group, receipt_required, sort_order)
DEFAULT_CATEGORIES: Tuple[Tuple[str, str, str, int, int], ...] = (
    ('TRAVEL_TRANSPORT', '交通费', 'transport', 1, 10),
    ('TRAVEL_LODGING', '住宿费', 'lodging', 1, 20),
    ('MEAL', '餐饮费', 'meal', 1, 30),
    ('OFFICE', '办公费', 'office', 1, 40),
    ('PER_DIEM', '差旅补贴', 'travel', 0, 50),
    ('MILEAGE', '里程费', 'transport', 1, 60),
)

#: 控制参数 (code, name, value_type, default_value, description)
CONTROL_PARAMETERS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ('expense_fx_missing_policy', '缺汇率处理策略', 'string', 'block',
     '报销行缺失有效汇率时的处理：block / warn'),
    ('expense_duplicate_window_days', '重复报销检测窗口天数', 'int', '90',
     '重复报销匹配的日期窗口（±天数）'),
    ('expense_base_currency_code', '报销单默认本位币代码', 'string', 'CNY',
     '创建报销单未指定币种时默认取用的币种代码'),
    ('expense_sod_enforce', '费控职责分离强制开关', 'bool', 'true',
     '报销人/审批人/审计员不可为同一人（SoD）'),
    ('expense_automation_mode', '费控自动化审批模式', 'string', 'suggest',
     'suggest / half_auto / full_auto'),
    ('expense_cross_scene_date_tolerance_days', '跨场景日期容差天数', 'int', '0',
     '费用日期与行程日期允许偏差天数'),
    ('expense_card_match_tolerance', '卡流水金额匹配容差', 'number', '0.01',
     '卡流水与报销明细金额匹配容差'),
)

#: P0 菜单（parent_menu=finance-resource-master）
MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'expense-my-claims',
        'menu_name': '我的报销',
        'menu_path': '/self-service/expenses',
        'page_type': 'custom_page',
        'object_types': '[]',
        'primary_object_type': None,
        'required_permissions': '["expense_claim:read"]',
        'icon': 'receipt',
        'description': '员工我的报销（自助建单/提交/查看状态与发现）',
        'sort_order': 870,
    },
    {
        'menu_code': 'expense-claims',
        'menu_name': '费用报销管理',
        'menu_path': '/finance/expenses',
        'page_type': 'custom_page',
        'object_types': '[]',
        'primary_object_type': None,
        'required_permissions': '["expense_claim:read"]',
        'icon': 'expense',
        'description': '主管/财务/审计报销队列与审计动作',
        'sort_order': 880,
    },
    {
        'menu_code': 'expense-policies',
        'menu_name': '费用政策',
        'menu_path': '/finance/expense-policies',
        'page_type': 'custom_page',
        'object_types': '[]',
        'primary_object_type': None,
        'required_permissions': '["expense_policy:read"]',
        'icon': 'shield',
        'description': '费用类别/政策/规则维护',
        'sort_order': 890,
    },
    {
        'menu_code': 'expense-payments',
        'menu_name': '报销付款',
        'menu_path': '/finance/expense-payments',
        'page_type': 'custom_page',
        'object_types': '[]',
        'primary_object_type': None,
        'required_permissions': '["expense_payment:read"]',
        'icon': 'bank',
        'description': '报销付款指令导出与回执',
        'sort_order': 900,
    },
)


# ── helpers ────────────────────────────────────────────────────────────────
def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return set(_ms_table_columns(conn, table))


def _type_id(conn: sqlite3.Connection, scope_bo: str, code: str):
    if 'tenant_id' in _columns(conn, TYPE_TABLE):
        row = conn.execute(
            'SELECT id FROM %s WHERE tenant_id=? AND scope_bo=? AND level=? AND code=?'
            % TYPE_TABLE, (TENANT_ID, scope_bo, 'header', code)).fetchone()
    else:
        row = conn.execute(
            'SELECT id FROM %s WHERE scope_bo=? AND level=? AND code=?'
            % TYPE_TABLE, (scope_bo, 'header', code)).fetchone()
    return row[0] if row else None


def _sequence_id(conn: sqlite3.Connection, code: str):
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % SEQUENCE_TABLE, (code,)).fetchone()
    return row[0] if row else None


def _create_tables(conn: sqlite3.Connection) -> None:
    for table in TABLE_NAMES:
        conn.execute(TABLE_DDL[table])
    for statement in INDEX_SQLS:
        conn.execute(statement)
    print('  + CREATE TABLE %d 张 / INDEX %d 条' % (len(TABLE_NAMES), len(INDEX_SQLS)))


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_has_table(conn, ENUM_TYPE_TABLE) and _has_table(conn, ENUM_VALUE_TABLE)):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in NEW_ENUMS:
        if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                            (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO %s (id, name, category, mutability, dimension_schema, '
                "description, created_at) VALUES (?, ?, 'business', 'extensible', NULL, ?, "
                "CURRENT_TIMESTAMP)" % ENUM_TYPE_TABLE,
                (enum_type_id, enum_type_name, enum_type_name))
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                continue
            sort_order += 1
            conn.execute(
                'INSERT INTO %s (enum_type_id, code, name, name_en, sort_order, '
                "is_active, is_system, created_at) VALUES (?, ?, ?, ?, ?, 1, 0, "
                "CURRENT_TIMESTAMP)" % ENUM_VALUE_TABLE,
                (enum_type_id, code, name, name_en, sort_order))
    print('  + ENUM %d 组' % len(NEW_ENUMS))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _has_table(conn, PERMISSION_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    for code, name in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERMISSION_TABLE,
                        (code,)).fetchone():
            continue
        conn.execute('INSERT INTO %s (code, name) VALUES (?, ?)' % PERMISSION_TABLE,
                     (code, name))
    print('  + PERMISSION %d 条' % len(PERMISSION_SEED))


def _do_parameters(conn: sqlite3.Connection) -> None:
    if not _has_table(conn, PARAM_TABLE):
        print('  - [SKIP] control_parameter_defs 不存在')
        return
    cols = _columns(conn, PARAM_TABLE)
    for code, name, value_type, default_value, description in CONTROL_PARAMETERS:
        if conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                (TENANT_ID, code)).fetchone():
            continue
        row = {
            'code': code,
            'name': name,
            'domain': 'platform',
            'value_type': value_type,
            'default_value': default_value,
            'description': description,
            'status': 'active',
            'tenant_id': TENANT_ID,
        }
        if 'created_at' in cols:
            row['created_at'] = 'CURRENT_TIMESTAMP'
        keys = [k for k in row if k in cols]
        placeholders = ', '.join('?' if k != 'created_at' else 'CURRENT_TIMESTAMP'
                                 for k in keys)
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)' % (PARAM_TABLE, ', '.join(keys), placeholders),
            [row[k] for k in keys if k != 'created_at'])
    print('  + CONTROL_PARAMETERS %d 条' % len(CONTROL_PARAMETERS))


def _do_sequences(conn: sqlite3.Connection) -> None:
    if not _has_table(conn, SEQUENCE_TABLE):
        print('  - [SKIP] number_sequences 不存在')
        return
    for code, name, pattern, date_field, start_value, on_exhaust, description in SEQUENCES:
        row = conn.execute('SELECT id FROM %s WHERE code=?' % SEQUENCE_TABLE,
                           (code,)).fetchone()
        if row:
            conn.execute(
                'UPDATE %s SET name=?, pattern=?, date_field=?, start_value=?, '
                "on_exhaust=?, status='active', description=? WHERE id=?"
                % SEQUENCE_TABLE,
                (name, pattern, date_field, start_value, on_exhaust, description, row[0]))
            continue
        seq_cols = _columns(conn, SEQUENCE_TABLE)
        insert_cols = ['code', 'name', 'pattern', 'scope_fields', 'date_field',
                       'start_value', 'on_exhaust', 'preview', 'status',
                       'description', 'created_at']
        insert_vals = [code, name, pattern, None, date_field, start_value,
                       on_exhaust, None, 'active', description]
        values_sql = ['?'] * len(insert_cols)
        values_sql[-1] = "datetime('now')"
        if 'tenant_id' in seq_cols:
            insert_cols.append('tenant_id')
            insert_vals.append(TENANT_ID)
            values_sql.append('?')
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (SEQUENCE_TABLE, ', '.join(insert_cols), ', '.join(values_sql)),
            insert_vals)
    print('  + NUMBER_SEQUENCES %d 条' % len(SEQUENCES))


def _do_types(conn: sqlite3.Connection) -> None:
    if not _has_table(conn, TYPE_TABLE):
        print('  - [SKIP] type_definitions 不存在')
        return
    has_tenant = 'tenant_id' in _columns(conn, TYPE_TABLE)
    for code, name, scope_bo, seq_code, is_default in TYPE_SEEDS:
        seq_id = _sequence_id(conn, seq_code)
        if seq_id is None:
            raise RuntimeError('编号序列缺失：%s（v603 应先播种 sequence）' % seq_code)
        type_id = _type_id(conn, scope_bo, code)
        if type_id is None:
            if has_tenant:
                conn.execute(
                    'INSERT INTO %s (code, name, scope_bo, level, is_default, '
                    'number_sequence_id, document_category, tenant_id) '
                    "VALUES (?, ?, ?, 'header', ?, ?, 'standard', ?)" % TYPE_TABLE,
                    (code, name, scope_bo, is_default, seq_id, TENANT_ID))
            else:
                conn.execute(
                    'INSERT INTO %s (code, name, scope_bo, level, is_default, '
                    'number_sequence_id, document_category) '
                    "VALUES (?, ?, ?, 'header', ?, ?, 'standard')" % TYPE_TABLE,
                    (code, name, scope_bo, is_default, seq_id))
        else:
            if has_tenant:
                conn.execute(
                    'UPDATE %s SET name=?, number_sequence_id=?, tenant_id=? WHERE id=?'
                    % TYPE_TABLE, (name, seq_id, TENANT_ID, type_id))
            else:
                conn.execute(
                    'UPDATE %s SET name=?, number_sequence_id=? WHERE id=?'
                    % TYPE_TABLE, (name, seq_id, type_id))
    print('  + TYPE_DEFINITIONS %d 条' % len(TYPE_SEEDS))


def _do_default_categories(conn: sqlite3.Connection) -> None:
    for code, name, group, receipt_required, sort_order in DEFAULT_CATEGORIES:
        exists = conn.execute(
            'SELECT 1 FROM expense_categories WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if exists:
            continue
        conn.execute(
            'INSERT INTO expense_categories (code, name, category_group, '
            'receipt_required, status, sort_order, created_at, updated_at, tenant_id) '
            "VALUES (?, ?, ?, ?, 'active', ?, datetime('now'), datetime('now'), ?)",
            (code, name, group, 1 if receipt_required else 0, sort_order, TENANT_ID))
    print('  + DEFAULT_CATEGORIES %d 条' % len(DEFAULT_CATEGORIES))


def _upsert_menu(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute('SELECT 1 FROM %s WHERE menu_code=?' % MENU_TABLE,
                          (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, object_types=?, '
            'primary_object_type=?, required_permissions=?, icon=?, description=?, '
            'sort_order=?, is_active=?, parent_menu=? WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['page_type'], row['object_types'],
             row['primary_object_type'], row['required_permissions'], row['icon'],
             row['description'], row['sort_order'], True, GROUP_CODE, row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, object_types, '
        'primary_object_type, required_permissions, parent_menu, icon, description, '
        'sort_order, is_active, show_in_sidebar, auto_generated) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (row['menu_code'], row['menu_name'], row['menu_path'], row['page_type'],
         row['object_types'], row['primary_object_type'], row['required_permissions'],
         GROUP_CODE, row['icon'], row['description'], row['sort_order'],
         True, True, False))


def _upsert_menu_permission(conn: sqlite3.Connection, row: Dict[str, Any]) -> None:
    exists = conn.execute(
        'SELECT 1 FROM %s WHERE menu_code=?' % MENU_PERMISSION_TABLE,
        (row['menu_code'],)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, is_active=? '
            'WHERE menu_code=?',
            (row['menu_name'], row['menu_path'], row['required_permissions'],
             GROUP_CODE, row['icon'], row['sort_order'], True, row['menu_code']))
        return
    conn.execute(
        'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
        'required_permissions, parent_menu, icon, sort_order, is_active) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (row['menu_code'], row['menu_name'], row['menu_path'],
         row['required_permissions'], GROUP_CODE, row['icon'], row['sort_order'], True))


def _do_menus(conn: sqlite3.Connection) -> None:
    for table in (MENU_TABLE, MENU_PERMISSION_TABLE):
        if not _has_table(conn, table):
            print('  - [SKIP] %s 不存在' % table)
            return
    for row in MENUS:
        _upsert_menu(conn, row)
        _upsert_menu_permission(conn, row)
    print('  + MENUS %d 条' % len(MENUS))


def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上建表/枚举/权限/参数/编号/类型/菜单（事务由调用方控制）。"""
    _create_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_parameters(conn)
    _do_sequences(conn)
    _do_types(conn)
    _do_default_categories(conn)
    _do_menus(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v603] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v603] 开始: 财务费控 P0 8 表 + 枚举/权限/参数/编号/类型/菜单')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v603] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        for table in TABLE_NAMES:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
        # 标准唯一索引存在性
        expected_indexes = (
            'uq_expense_category_code', 'uq_expense_policy_code',
            'uq_expense_policy_rule_code', 'uq_expense_claim_no',
            'uq_expense_claim_line_no', 'uq_expense_claim_allocation_seq',
            'uq_expense_finding_idem', 'uq_expense_payment_no',
        )
        if not problems:
            existing_idx = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'")}
            for name in expected_indexes:
                if name not in existing_idx:
                    problems.append('缺唯一索引: %s' % name)
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, values in NEW_ENUMS:
                if not conn.execute('SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                                    (enum_type_id,)).fetchone():
                    problems.append('缺枚举组: %s' % enum_type_id)
                    continue
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                    (enum_type_id,))}
                expected = {code for code, _n, _e in values}
                if not expected <= codes:
                    problems.append('枚举值缺失: %s %s'
                                    % (enum_type_id, sorted(expected - codes)))
        if _has_table(conn, PERMISSION_TABLE):
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM %s' % PERMISSION_TABLE)}
            missing = [code for code in PERMISSION_CODES if code not in codes]
            if missing:
                problems.append('缺权限码: %s' % ', '.join(missing))
        if _has_table(conn, SEQUENCE_TABLE):
            for code, *_rest in SEQUENCES:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?' % SEQUENCE_TABLE,
                                    (code,)).fetchone():
                    problems.append('缺编号序列: %s' % code)
        if _has_table(conn, TYPE_TABLE):
            for code, _name, scope_bo, seq_code, _default in TYPE_SEEDS:
                row = conn.execute(
                    'SELECT t.number_sequence_id, s.code FROM %s t '
                    'LEFT JOIN %s s ON s.id = t.number_sequence_id '
                    "WHERE t.scope_bo=? AND t.level='header' AND t.code=?"
                    % (TYPE_TABLE, SEQUENCE_TABLE), (scope_bo, code)).fetchone()
                if not row:
                    problems.append('缺文档类型: %s/%s' % (scope_bo, code))
                elif row[1] != seq_code:
                    problems.append('文档类型 %s 编号序列应为 %s，实为 %r'
                                    % (code, seq_code, row[1]))
        if _has_table(conn, MENU_TABLE):
            for row in MENUS:
                menu = conn.execute(
                    'SELECT parent_menu, is_active FROM menus WHERE menu_code=?',
                    (row['menu_code'],)).fetchone()
                if not menu:
                    problems.append('缺菜单: %s' % row['menu_code'])
                elif menu[0] != GROUP_CODE:
                    problems.append('%s 父菜单应为 %s，实为 %s'
                                    % (row['menu_code'], GROUP_CODE, menu[0]))
            if _has_table(conn, MENU_PERMISSION_TABLE):
                for row in MENUS:
                    if not conn.execute(
                            'SELECT 1 FROM %s WHERE menu_code=?' % MENU_PERMISSION_TABLE,
                            (row['menu_code'],)).fetchone():
                        problems.append('缺菜单权限绑定: %s' % row['menu_code'])
        if _has_table(conn, PARAM_TABLE):
            for code, *_rest in CONTROL_PARAMETERS:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                        (TENANT_ID, code)).fetchone():
                    problems.append('缺控制参数: %s' % code)
        if _has_table(conn, 'expense_categories'):
            for code, *_rest in DEFAULT_CATEGORIES:
                if not conn.execute(
                        'SELECT 1 FROM expense_categories WHERE tenant_id=? AND code=?',
                        (TENANT_ID, code)).fetchone():
                    problems.append('缺默认费用类别: %s' % code)
        if problems:
            print('[v603 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v603 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v603 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        existing = [t for t in TABLE_NAMES if _has_table(conn, t)]
        non_empty = []
        for table in existing:
            count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            if int(count) > 0:
                non_empty.append('%s(%d)' % (table, int(count)))
        if non_empty:
            print('[v603 rollback] 拒绝: 表非空: %s' % ', '.join(non_empty))
            return False
        conn.execute('BEGIN IMMEDIATE')
        for statement in reversed(INDEX_SQLS):
            conn.execute(statement.replace('CREATE UNIQUE INDEX IF NOT EXISTS',
                                           'DROP INDEX IF EXISTS')
                         .replace('CREATE INDEX IF NOT EXISTS', 'DROP INDEX IF EXISTS')
                         .split(' ON ', 1)[0])
        for table in reversed(existing):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        if _has_table(conn, MENU_PERMISSION_TABLE):
            conn.executemany(
                'DELETE FROM %s WHERE menu_code=?' % MENU_PERMISSION_TABLE,
                [(row['menu_code'],) for row in MENUS])
        if _has_table(conn, MENU_TABLE):
            conn.executemany(
                'DELETE FROM menus WHERE menu_code=?',
                [(row['menu_code'],) for row in MENUS])
        if _has_table(conn, PERMISSION_TABLE):
            conn.executemany(
                'DELETE FROM permissions WHERE code=?',
                [(code,) for code in PERMISSION_CODES])
        if _has_table(conn, PARAM_TABLE):
            conn.executemany(
                'DELETE FROM %s WHERE tenant_id=? AND code=?' % PARAM_TABLE,
                [(TENANT_ID, code) for code, *_rest in CONTROL_PARAMETERS])
        if _has_table(conn, TYPE_TABLE):
            for code, _name, scope_bo, _seq, _default in TYPE_SEEDS:
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id=? AND scope_bo=? AND code=?'
                    % TYPE_TABLE, (TENANT_ID, scope_bo, code))
        if _has_table(conn, SEQUENCE_TABLE):
            for code, *_rest in SEQUENCES:
                conn.execute('DELETE FROM %s WHERE code=?' % SEQUENCE_TABLE, (code,))
        if _has_table(conn, ENUM_TYPE_TABLE):
            for enum_type_id, _name, _values in NEW_ENUMS:
                if _has_table(conn, ENUM_VALUE_TABLE):
                    conn.execute(
                        'DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                        (enum_type_id,))
                conn.execute('DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                             (enum_type_id,))
        conn.commit()
        print('[v603 rollback] 完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


downgrade = rollback

if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    if migrate(target):
        verify(target)
