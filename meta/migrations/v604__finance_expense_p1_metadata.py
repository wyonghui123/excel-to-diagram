# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构与元数据迁移按平台既有口径直写 DDL + enum_types/enum_values +
# permissions + menus/menu_permissions + control_parameter_defs。
"""[Finance Expense Control P1] 财务费控闭环增强元数据迁移（v604）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.4-4.6 / §4.11-4.12 / §4.14-4.15 / §10
覆盖:
  1. 7 张 P1 表 DDL（与 meta/schemas/generated_schema.sql 逐字一致）+ 标准索引；
  2. P1 枚举（3 组新增 + 复用既有注册幂等）；
  3. canonical 权限码（7 个对象 35 条，与 YAML 完全一致）；
  4. menu expense-budgets + menu_permissions；
  5. 控制参数 3 条；
  6. expense_claims 增加 request_id 列（旧库 ALTER，幂等）。

幂等: 建表/索引 IF NOT EXISTS；枚举/权限/菜单/参数按业务键判重。
回滚: 仅当 7 张 P1 表均为空时允许；按索引→表→菜单/权限/参数/枚举顺序清理。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Tuple

from meta.migrations._migration_schema import (
    all_index_names as _ms_all_index_names,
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

TABLE_NAMES: Tuple[str, ...] = (
    'expense_requests',
    'expense_advances',
    'expense_advance_applications',
    'expense_corporate_cards',
    'expense_card_transactions',
    'expense_budgets',
    'expense_document_verifications',
)

TABLE_DDL: Dict[str, str] = {
    'expense_requests': """
CREATE TABLE IF NOT EXISTS expense_requests (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_advances': """
CREATE TABLE IF NOT EXISTS expense_advances (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_advance_applications': """
CREATE TABLE IF NOT EXISTS expense_advance_applications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_corporate_cards': """
CREATE TABLE IF NOT EXISTS expense_corporate_cards (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_card_transactions': """
CREATE TABLE IF NOT EXISTS expense_card_transactions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_budgets': """
CREATE TABLE IF NOT EXISTS expense_budgets (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
    'expense_document_verifications': """
CREATE TABLE IF NOT EXISTS expense_document_verifications (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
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
)""",
}

TABLE_DDL = _ms_ddl(TABLE_DDL)

#: P1 对既有表的列扩展（旧库 ALTER，幂等）
EXTEND_COLUMNS: Tuple[Tuple[str, str, str], ...] = (
    ('expense_claims', 'request_id', 'INTEGER'),
)

INDEX_SQLS: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_request ON expense_claims(tenant_id, request_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_request_no ON expense_requests(tenant_id, request_no)',
    'CREATE INDEX IF NOT EXISTS idx_expense_request_requester_status ON expense_requests(tenant_id, requester_employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_request_status_submitted ON expense_requests(tenant_id, status, submitted_at)',
    'CREATE INDEX IF NOT EXISTS idx_expense_request_org ON expense_requests(tenant_id, org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_advance_no ON expense_advances(tenant_id, advance_no)',
    'CREATE INDEX IF NOT EXISTS idx_expense_advance_employee_status ON expense_advances(tenant_id, employee_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_advance_status ON expense_advances(tenant_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_advance_org ON expense_advances(tenant_id, org_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_advance_request ON expense_advances(tenant_id, request_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_advance_application ON expense_advance_applications(tenant_id, advance_id, claim_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_advance_application_claim ON expense_advance_applications(tenant_id, claim_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_advance_application_advance ON expense_advance_applications(tenant_id, advance_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_corporate_card_ref ON expense_corporate_cards(tenant_id, card_ref)',
    'CREATE INDEX IF NOT EXISTS idx_expense_card_holder ON expense_corporate_cards(tenant_id, cardholder_employee_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_card_status ON expense_corporate_cards(tenant_id, status)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_card_txn_ref ON expense_card_transactions(tenant_id, provider, transaction_ref)',
    'CREATE INDEX IF NOT EXISTS idx_expense_card_txn_card_status ON expense_card_transactions(tenant_id, card_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_expense_card_txn_claim ON expense_card_transactions(tenant_id, matched_claim_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_budget_code ON expense_budgets(tenant_id, budget_code)',
    'CREATE INDEX IF NOT EXISTS idx_expense_budget_status_period ON expense_budgets(tenant_id, status, period_start, period_end)',
    'CREATE INDEX IF NOT EXISTS idx_expense_budget_scope ON expense_budgets(tenant_id, budget_type, legal_entity_id, org_id, project_id, category_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_expense_doc_verification_idem ON expense_document_verifications(tenant_id, attachment_id, verification_type, provider)',
    'CREATE INDEX IF NOT EXISTS idx_expense_doc_verification_fingerprint ON expense_document_verifications(tenant_id, document_fingerprint, result)',
)

NEW_ENUMS: List[Tuple[str, str, List[Tuple[str, str, str]]]] = [
    ('expense_request_status', '事前申请状态', [
        ('draft', '草稿', 'Draft'), ('submitted', '已提交', 'Submitted'),
        ('pending_approval', '待审批', 'Pending Approval'),
        ('approved', '已批准', 'Approved'), ('rejected', '已拒绝', 'Rejected'),
        ('withdrawn', '已撤回', 'Withdrawn'), ('closed', '已关闭', 'Closed'),
        ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_advance_status', '预支状态', [
        ('draft', '草稿', 'Draft'), ('submitted', '已提交', 'Submitted'),
        ('pending_approval', '待审批', 'Pending Approval'),
        ('approved', '已批准', 'Approved'), ('rejected', '已拒绝', 'Rejected'),
        ('paid', '已支付', 'Paid'), ('partially_settled', '部分核销', 'Partially Settled'),
        ('settled', '已结清', 'Settled'), ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_advance_application_status', '预支核销状态', [
        ('applied', '已核销', 'Applied'), ('reversed', '已冲销', 'Reversed'),
        ('cancelled', '已取消', 'Cancelled'),
    ]),
    ('expense_corporate_card_provider', '公司卡组织', [
        ('amex', 'Amex', 'Amex'), ('visa', 'Visa', 'Visa'),
        ('mastercard', 'Mastercard', 'Mastercard'), ('other', '其他', 'Other'),
    ]),
    ('expense_corporate_card_status', '公司卡状态', [
        ('active', '启用', 'Active'), ('suspended', '暂停', 'Suspended'),
        ('closed', '已关闭', 'Closed'),
    ]),
    ('expense_card_txn_status', '公司卡流水状态', [
        ('imported', '已导入', 'Imported'), ('matched', '已匹配', 'Matched'),
        ('claimed', '已认领', 'Claimed'), ('ignored', '已忽略', 'Ignored'),
        ('disputed', '争议中', 'Disputed'), ('reversed', '已冲正', 'Reversed'),
    ]),
    ('expense_budget_type', '费用预算类型', [
        ('global', '全局', 'Global'), ('legal_entity', '法人主体', 'Legal Entity'),
        ('org', '组织', 'Org'), ('project', '项目', 'Project'),
        ('category', '费用类别', 'Category'),
    ]),
    ('expense_budget_status', '费用预算状态', [
        ('draft', '草稿', 'Draft'), ('active', '生效中', 'Active'),
        ('closed', '已关闭', 'Closed'),
    ]),
    ('expense_document_type', '票据类型', [
        ('vat_invoice', '增值税发票', 'VAT Invoice'), ('e_invoice', '电子发票', 'E-Invoice'),
        ('itinerary', '行程单', 'Itinerary'), ('train_ticket', '火车票', 'Train Ticket'),
        ('receipt', '收据', 'Receipt'), ('other', '其他', 'Other'),
    ]),
    ('expense_document_verification_type', '票据查验类型', [
        ('authenticity', '验真', 'Authenticity'), ('duplicate', '查重', 'Duplicate'),
        ('archive', '归档', 'Archive'),
    ]),
    ('expense_document_verification_result', '票据查验结果', [
        ('passed', '通过', 'Passed'), ('failed', '失败', 'Failed'),
        ('unknown', '未知', 'Unknown'),
    ]),
]

#: 权限码显式字面量声明（MG-04 静态扫描要求；与各 YAML authorization.permissions 一致）
PERMISSION_SEED: List[Tuple[str, str]] = [
    ('expense_request:create', '事前申请-新建'),
    ('expense_request:read', '事前申请-查看'),
    ('expense_request:update', '事前申请-修改'),
    ('expense_request:delete', '事前申请-删除'),
    ('expense_request:submit', '事前申请-提交'),
    ('expense_request:withdraw', '事前申请-撤回'),
    ('expense_request:approve', '事前申请-批准'),
    ('expense_request:reject', '事前申请-拒绝'),
    ('expense_advance:create', '现金预支-新建'),
    ('expense_advance:read', '现金预支-查看'),
    ('expense_advance:update', '现金预支-修改'),
    ('expense_advance:delete', '现金预支-删除'),
    ('expense_advance:submit', '现金预支-提交'),
    ('expense_advance:approve', '现金预支-批准'),
    ('expense_advance:reject', '现金预支-拒绝'),
    ('expense_advance:pay', '现金预支-支付'),
    ('expense_advance_application:create', '预支核销-新建'),
    ('expense_advance_application:read', '预支核销-查看'),
    ('expense_advance_application:delete', '预支核销-删除'),
    ('expense_corporate_card:create', '公司卡-新建'),
    ('expense_corporate_card:read', '公司卡-查看'),
    ('expense_corporate_card:update', '公司卡-修改'),
    ('expense_corporate_card:delete', '公司卡-删除'),
    ('expense_card_transaction:create', '公司卡流水-新建'),
    ('expense_card_transaction:read', '公司卡流水-查看'),
    ('expense_card_transaction:update', '公司卡流水-修改'),
    ('expense_card_transaction:delete', '公司卡流水-删除'),
    ('expense_budget:create', '费用预算-新建'),
    ('expense_budget:read', '费用预算-查看'),
    ('expense_budget:update', '费用预算-修改'),
    ('expense_budget:delete', '费用预算-删除'),
    ('expense_document_verification:create', '票据查验记录-新建'),
    ('expense_document_verification:read', '票据查验记录-查看'),
    ('expense_document_verification:update', '票据查验记录-修改'),
    ('expense_document_verification:delete', '票据查验记录-删除'),
]
PERMISSION_CODES: Tuple[str, ...] = tuple(code for code, _name in PERMISSION_SEED)

CONTROL_PARAMETERS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ('expense_budget_default_severity', '预算超限默认严重度', 'string', 'audit',
     '未配置 budget_check 规则时预算超限的默认严重度（audit / block）'),
    ('expense_ai_confidence_threshold', 'AI 建议置信度阈值', 'number', '0.6',
     'AI 建议 confidence 低于该阈值时仅提示、不驱动自动通过'),
    ('expense_merchant_risk_check', '商户风险黑名单', 'string', '',
     '逗号分隔的高风险商户名称列表（命中生成 merchant_risk finding）'),
)

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'expense-budgets',
        'menu_name': '费用预算',
        'menu_path': '/finance/expense-budgets',
        'page_type': 'custom_page',
        'object_types': '[]',
        'primary_object_type': None,
        'required_permissions': '["expense_budget:read"]',
        'icon': 'chart',
        'description': '费用预算定义与实时用量（动态派生）',
        'sort_order': 910,
    },
)


# ── helpers ────────────────────────────────────────────────────────────────
def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return set(_ms_table_columns(conn, table))


def _extend_columns(conn: sqlite3.Connection) -> None:
    for table, column, col_type in EXTEND_COLUMNS:
        if not _has_table(conn, table):
            continue
        if column not in _columns(conn, table):
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, col_type))


def _ddl_for(conn: sqlite3.Connection, ddl: str) -> str:
    if getattr(conn, 'is_pg_shim', False):
        return ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    return ddl


def _create_tables(conn: sqlite3.Connection) -> None:
    for table in TABLE_NAMES:
        conn.execute(_ddl_for(conn, TABLE_DDL[table]))
    for statement in INDEX_SQLS:
        if table_exists_in_conn(conn, statement):
            conn.execute(statement)
    print('  + CREATE TABLE %d 张 / INDEX %d 条' % (len(TABLE_NAMES), len(INDEX_SQLS)))


def table_exists_in_conn(conn: sqlite3.Connection, statement: str) -> bool:
    try:
        table = statement.split(' ON ', 1)[1].split('(', 1)[0].strip()
        return _has_table(conn, table)
    except Exception:  # noqa: BLE001
        return True


def _do_enums(conn: sqlite3.Connection) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_enum_types(conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)


def _do_permissions(conn: sqlite3.Connection) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_permissions(conn, PERMISSION_SEED, table=PERMISSION_TABLE)


def _do_parameters(conn: sqlite3.Connection) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_control_params(conn, CONTROL_PARAMETERS, tenant_id=TENANT_ID,
                               table=PARAM_TABLE)


def _do_menus(conn: sqlite3.Connection) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_menu(conn, MENUS, group_code=GROUP_CODE, menu_table=MENU_TABLE,
                     menu_permission_table=MENU_PERMISSION_TABLE)


def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上建表/扩列/枚举/权限/参数/菜单（事务由调用方控制）。"""
    _extend_columns(conn)
    _create_tables(conn)
    _do_enums(conn)
    _do_permissions(conn)
    _do_parameters(conn)
    _do_menus(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v604] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v604] 开始: 财务费控 P1 7 表 + 枚举/权限/参数/菜单')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v604] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify_conn(conn) -> bool:
    problems: List[str] = []
    for table in TABLE_NAMES:
        if not _has_table(conn, table):
            problems.append('缺表: %s' % table)
    if _has_table(conn, 'expense_claims') and 'request_id' not in _columns(conn, 'expense_claims'):
        problems.append('expense_claims 缺列: request_id')
    expected_indexes = (
        'uq_expense_request_no', 'uq_expense_advance_no',
        'uq_expense_advance_application', 'uq_expense_corporate_card_ref',
        'uq_expense_card_txn_ref', 'uq_expense_budget_code',
        'uq_expense_doc_verification_idem',
    )
    if not problems:
        existing_idx = set(_ms_all_index_names(conn))
        for name in expected_indexes:
            if name not in existing_idx:
                problems.append('缺唯一索引: %s' % name)
    from meta.migrations import _seed_helper as seed
    problems.extend(seed.verify_enum_types(
        conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
        enum_value_table=ENUM_VALUE_TABLE))
    problems.extend(seed.verify_permissions(
        conn, PERMISSION_CODES, table=PERMISSION_TABLE))
    problems.extend(seed.verify_menu(
        conn, MENUS, group_code=GROUP_CODE, menu_table=MENU_TABLE,
        menu_permission_table=MENU_PERMISSION_TABLE))
    problems.extend(seed.verify_control_params(
        conn, CONTROL_PARAMETERS, tenant_id=TENANT_ID, table=PARAM_TABLE))
    if problems:
        print('[v604 verify] 失败:')
        for item in problems:
            print('  ! %s' % item)
        return False
    print('[v604 verify] 通过')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    existing = [t for t in TABLE_NAMES if _has_table(conn, t)]
    non_empty = []
    for table in existing:
        count = conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
        if int(count) > 0:
            non_empty.append('%s(%d)' % (table, int(count)))
    if non_empty:
        print('[v604 rollback] 拒绝: 表非空: %s' % ', '.join(non_empty))
        return False
    for statement in reversed(INDEX_SQLS):
        try:
            table = statement.split(' ON ', 1)[1].split('(', 1)[0].strip()
            if not _has_table(conn, table):
                continue
            name = statement.replace('CREATE UNIQUE INDEX IF NOT EXISTS', '')
            name = name.replace('CREATE INDEX IF NOT EXISTS', '').split(' ON ', 1)[0].strip()
            conn.execute('DROP INDEX IF EXISTS %s' % name)
        except Exception:  # noqa: BLE001
            pass
    for table in reversed(existing):
        conn.execute('DROP TABLE IF EXISTS %s' % table)
    from meta.migrations import _seed_helper as seed
    seed.delete_menu(conn, MENUS, menu_table=MENU_TABLE,
                     menu_permission_table=MENU_PERMISSION_TABLE)
    seed.delete_permissions(conn, PERMISSION_CODES, table=PERMISSION_TABLE)
    seed.delete_control_params(conn, CONTROL_PARAMETERS, tenant_id=TENANT_ID,
                               table=PARAM_TABLE)
    seed.delete_enum_types(conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v604 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if rollback_conn(conn):
            conn.commit()
            print('[v604 rollback] 完成')
            return True
        conn.rollback()
        return False
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback

if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    if migrate(target):
        verify(target)
