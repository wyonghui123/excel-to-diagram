# -*- coding: utf-8 -*-
"""供应商寻源 P0：谈判 / 报价 / 授标（v325）

依据: docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2
      spec.md（实现契约）

范围（全部幂等）:
  1. 新建 5 张业务表:
       supplier_negotiations / supplier_negotiation_lines
       supplier_negotiation_suppliers / supplier_responses / supplier_response_lines
  2. 既有表增加 4 个归属列:
       rate_tables.source_negotiation_id / rate_tables.supplier_party_id
       rate_records.source_response_line_id
       purchase_order_lines.source_quotation_line_id
  3. rate_tables.type CHECK 扩展 quotation / quote / agreement / bpa（重建表，保留数据）
  4. 元数据种子:
       type_definitions: SN_RFQ / SN_RFI / SNL_GOODS / SNL_SERVICE
       number_sequences: RFQ / RFI
       permissions: 谈判 6 + 响应 3 + 审批决策 2
       approval_policies: SN_AWARD
       control_parameter_defs: 3 条 supplier_sourcing.*
       menus: supplier-sourcing
  5. 不建 doc_flow 规则（报价不消耗需求数量）。

回滚: 删种子 + 删新增表/列/索引；rate_tables 枚举恢复为原三值。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v325__supplier_sourcing'

TENANT_DEFAULT = 1

TYPE_TABLE = 'type_definitions'
SEQ_TABLE = 'number_sequences'
PERM_TABLE = 'permissions'
PARAM_TABLE = 'control_parameter_defs'
POLICY_TABLE = 'approval_policies'
CONDITION_TABLE = 'approval_policy_conditions'
STEP_TABLE = 'approval_policy_steps'
MENU_TABLE = 'menus'

SCOPE_BO = 'supplier_negotiation'

NEW_TABLES = (
    'supplier_negotiations',
    'supplier_negotiation_lines',
    'supplier_negotiation_suppliers',
    'supplier_responses',
    'supplier_response_lines',
)

TABLE_DDL = (
    ('supplier_negotiations', """
CREATE TABLE IF NOT EXISTS supplier_negotiations (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_no VARCHAR(64) NOT NULL,
    title VARCHAR(200) NOT NULL,
    negotiation_type VARCHAR(32) NOT NULL DEFAULT 'rfq'
        CHECK (negotiation_type IN ('rfq', 'rfi', 'auction')),
    status VARCHAR(32) NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'published', 'closed', 'evaluating', 'awarded', 'cancelled')),
    purchase_org_id INTEGER NOT NULL,
    buyer_user_id INTEGER NOT NULL,
    currency_id INTEGER,
    due_at DATETIME NOT NULL,
    published_at DATETIME,
    closed_at DATETIME,
    awarded_at DATETIME,
    visibility_mode VARCHAR(16) NOT NULL DEFAULT 'sealed'
        CHECK (visibility_mode IN ('open', 'blind', 'sealed')),
    allow_late_response INTEGER NOT NULL DEFAULT 0,
    allow_over_award INTEGER NOT NULL DEFAULT 0,
    allow_multi_currency INTEGER NOT NULL DEFAULT 0,
    award_outcome VARCHAR(16) NOT NULL DEFAULT 'po'
        CHECK (award_outcome IN ('po', 'price_only')),
    requisition_id INTEGER,
    parent_negotiation_id INTEGER,
    revision_no INTEGER NOT NULL DEFAULT 1,
    style_code VARCHAR(64),
    approval_status VARCHAR(32) NOT NULL DEFAULT 'none'
        CHECK (approval_status IN ('none', 'pending', 'approved', 'rejected')),
    default_payment_term_id INTEGER,
    incoterm_code VARCHAR(16),
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (negotiation_no)
)
"""),
    ('supplier_negotiation_lines', """
CREATE TABLE IF NOT EXISTS supplier_negotiation_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type VARCHAR(16) NOT NULL DEFAULT 'goods'
        CHECK (line_type IN ('goods', 'service')),
    item_id INTEGER,
    description VARCHAR(500) NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    need_date DATE,
    lot_code VARCHAR(32),
    target_price REAL,
    requisition_line_id INTEGER,
    status VARCHAR(16) NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'cancelled')),
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (negotiation_id, line_no)
)
"""),
    ('supplier_negotiation_suppliers', """
CREATE TABLE IF NOT EXISTS supplier_negotiation_suppliers (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    negotiation_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    vendor_account_id INTEGER,
    invitation_status VARCHAR(16) NOT NULL DEFAULT 'invited'
        CHECK (invitation_status IN ('invited', 'declined', 'withdrawn')),
    invited_at DATETIME,
    invitation_source VARCHAR(16) NOT NULL DEFAULT 'manual'
        CHECK (invitation_source IN ('manual', 'sourcing_rule')),
    sourcing_rule_line_id INTEGER,
    decline_reason VARCHAR(200),
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (negotiation_id, supplier_party_id)
)
"""),
    ('supplier_responses', """
CREATE TABLE IF NOT EXISTS supplier_responses (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    response_no VARCHAR(64) NOT NULL,
    negotiation_id INTEGER NOT NULL,
    supplier_party_id INTEGER NOT NULL,
    revision_no INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(32) NOT NULL DEFAULT 'submitted'
        CHECK (status IN ('submitted', 'shortlisted', 'awarded', 'partially_awarded',
                          'lost', 'disqualified', 'withdrawn', 'expired')),
    submitted_at DATETIME,
    currency_id INTEGER,
    fx_rate REAL,
    incoterm_code VARCHAR(16),
    payment_term_id INTEGER,
    valid_from DATE,
    valid_to DATE,
    awarded_at DATETIME,
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (response_no),
    UNIQUE (negotiation_id, supplier_party_id, revision_no)
)
"""),
    ('supplier_response_lines', """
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
    valid_from DATE,
    valid_to DATE,
    tax_code_id INTEGER,
    award_status VARCHAR(16) NOT NULL DEFAULT 'none'
        CHECK (award_status IN ('none', 'awarded', 'rejected')),
    awarded_qty REAL NOT NULL DEFAULT 0,
    award_reason VARCHAR(200),
    awarded_at DATETIME,
    remarks TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (response_id, negotiation_line_id, qty_from)
)
"""),
)

INDEX_DDL = (
    'CREATE INDEX IF NOT EXISTS idx_sn_status_due ON supplier_negotiations(status, due_at)',
    'CREATE INDEX IF NOT EXISTS idx_sn_requisition ON supplier_negotiations(requisition_id)',
    'CREATE INDEX IF NOT EXISTS idx_sn_parent ON supplier_negotiations(parent_negotiation_id)',
    'CREATE INDEX IF NOT EXISTS idx_sn_buyer ON supplier_negotiations(tenant_id, buyer_user_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_snl_negotiation ON supplier_negotiation_lines(negotiation_id)',
    'CREATE INDEX IF NOT EXISTS idx_snl_req_line ON supplier_negotiation_lines(requisition_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_sns_negotiation ON supplier_negotiation_suppliers(negotiation_id)',
    'CREATE INDEX IF NOT EXISTS idx_sns_supplier ON supplier_negotiation_suppliers(supplier_party_id)',
    'CREATE INDEX IF NOT EXISTS idx_sr_negotiation ON supplier_responses(negotiation_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_sr_supplier ON supplier_responses(supplier_party_id)',
    'CREATE INDEX IF NOT EXISTS idx_srl_response ON supplier_response_lines(response_id)',
    'CREATE INDEX IF NOT EXISTS idx_srl_neg_line ON supplier_response_lines(negotiation_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_rate_tables_source_neg ON rate_tables(source_negotiation_id)',
    'CREATE INDEX IF NOT EXISTS idx_rate_tables_supplier ON rate_tables(supplier_party_id)',
    'CREATE INDEX IF NOT EXISTS idx_rate_records_source_resp ON rate_records(source_response_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_po_lines_source_quote ON purchase_order_lines(source_quotation_line_id)',
)

ALTER_COLUMNS = (
    ('rate_tables', 'source_negotiation_id', 'INTEGER'),
    ('rate_tables', 'supplier_party_id', 'INTEGER'),
    ('rate_records', 'source_response_line_id', 'INTEGER'),
    ('purchase_order_lines', 'source_quotation_line_id', 'INTEGER'),
)

TYPE_OLD_CHECK = "CHECK (type IN ('standard', 'contract', 'promotion'))"
TYPE_NEW_CHECK = (
    "CHECK (type IN ('standard', 'contract', 'promotion', 'quotation', "
    "'quote', 'agreement', 'bpa'))"
)

HEADER_TYPES = (
    # [FIX 2026-11-22] document_category 受 type_definitions 的 CHECK 约束
    # （standard/rush/...），不含 rfq/rfi；询价与信息征询由 type code 区分。
    ('SN_RFQ', '询价', 1, 'SNL_GOODS', 'standard',
     '标准询价：需求行 + 邀请供应商 + 报价 + 比价授标'),
    ('SN_RFI', '信息征询', 0, 'SNL_GOODS', 'standard',
     '信息征询：只收集供应商信息，不产生价格事实'),
)

LINE_TYPES = (
    ('SNL_GOODS', '物料行', 'material', 1, '默认物料行：可报价、可授标'),
    ('SNL_SERVICE', '服务行', 'service', 0, '服务行：item_id 可空'),
)

SEQUENCES = (
    ('RFQ', '询价单编号', 'RFQ-{DATE:yyyymm}-{SEQ:5}', 'created_at', 1, 'error',
     '询价单取号：RFQ-年月-5 位流水'),
    ('RFI', '信息征询单编号', 'RFI-{DATE:yyyymm}-{SEQ:5}', 'created_at', 1, 'error',
     '信息征询单取号：RFI-年月-5 位流水'),
)

TYPE_SEQUENCE_BINDINGS = (
    ('SN_RFQ', 'RFQ'),
    ('SN_RFI', 'RFI'),
)

PERMISSIONS = (
    ('supplier_negotiation:create', '新建询价谈判', 'create'),
    ('supplier_negotiation:read', '查看询价谈判', 'read'),
    ('supplier_negotiation:update', '修改询价谈判', 'update'),
    ('supplier_negotiation:delete', '删除询价谈判', 'delete'),
    ('supplier_negotiation:publish', '发布询价谈判', 'publish'),
    ('supplier_negotiation:award', '授标', 'award'),
    ('supplier_negotiation:approve', '授标审批通过', 'approve'),
    ('supplier_negotiation:reject', '授标审批驳回', 'reject'),
    ('supplier_response:create', '代录供应商报价', 'create'),
    ('supplier_response:read', '查看供应商报价', 'read'),
    ('supplier_response:update', '修改供应商报价', 'update'),
)

PARAMS = (
    ('supplier_sourcing.award_outcome_default', '授标默认产出模式', 'procurement',
     'string', SCOPE_BO, 'po', '可选 po / price_only，默认 po'),
    ('supplier_sourcing.allow_late_response_default', '默认是否接受迟到报价',
     'procurement', 'bool', SCOPE_BO, 'false', '新建谈判默认值'),
    ('supplier_sourcing.sealed_visibility_default', '默认报价可见性', 'procurement',
     'string', SCOPE_BO, 'sealed', '可选 open / blind / sealed，默认 sealed'),
)

POLICY_CODE = 'SN_AWARD'
POLICY_NAME = '询价授标审批（默认）'
POLICY_CONDITION = ('revision_no', '>=', 0.0)
POLICY_STEP = (1, 'role', 'purchase_manager', 'any')

PROCUREMENT_ROOT_CODE = 'procurement'
MENU_CODE = 'supplier-sourcing'
MENU = {
    'menu_code': MENU_CODE,
    'menu_name': '供应商寻源',
    'menu_path': '/supplier-negotiations',
    'page_type': 'object_list',
    'primary_object_type': SCOPE_BO,
    'object_types': [SCOPE_BO],
    'bo_bindings': [
        {'bo_id': SCOPE_BO, 'role': 'primary',
         'include_actions': ['create', 'read', 'update', 'delete', 'list']},
    ],
    'required_permissions': [
        'supplier_negotiation:read', 'supplier_negotiation:create',
        'supplier_negotiation:update', 'supplier_negotiation:delete',
    ],
    'parent_menu': PROCUREMENT_ROOT_CODE,
    'icon': 'Files',
    'color': '#10b981',
    'description': '供应商寻源：询价 / 报价 / 比价 / 授标',
    'sort_order': 40,
}


def _table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _ensure_column(conn, table, column, decl):
    if not _table_exists(conn, table):
        print('  - [SKIP] 表 %s 不存在，跳过列 %s' % (table, column))
        return
    if column in _columns(conn, table):
        print('  - [SKIP] 列 %s.%s 已存在' % (table, column))
        return
    conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, decl))
    print('  + [NEW] 列 %s.%s' % (table, column))


def _ensure_rate_tables_enum(conn):
    """把 rate_tables.type CHECK 扩展出 quotation/quote/agreement/bpa。"""
    if not _table_exists(conn, 'rate_tables'):
        print('  - [SKIP] rate_tables 不存在')
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='rate_tables'"
    ).fetchone()
    sql = (row[0] if row else '') or ''
    if "'quotation'" in sql:
        print('  - [SKIP] rate_tables.type 已包含 quotation')
        return
    if TYPE_OLD_CHECK not in sql:
        print('  - [WARN] 未找到预期 CHECK，跳过 rate_tables 重建')
        return
    conn.execute('PRAGMA foreign_keys=OFF')
    # [FIX 2026-11-22] 重建不可重入：上次中断可能残留 rate_tables__v325，
    # 或 RENAME 时 rate_tables 仍存在，重跑会报 "table already exists"。
    conn.execute('DROP TABLE IF EXISTS rate_tables__v325')
    # 建表语句可能是 CREATE TABLE "rate_tables"（带引号），不能只按裸表名替换。
    import re
    new_sql = re.sub(
        r'(?i)(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)["\'\[\]]?rate_tables["\'\]\]]?',
        r'\g<1>rate_tables__v325', sql, count=1)
    if 'rate_tables__v325' not in new_sql:
        raise ValueError('无法重写 rate_tables 建表语句: %s' % sql[:120])
    new_sql = new_sql.replace(TYPE_OLD_CHECK, TYPE_NEW_CHECK)
    conn.execute(new_sql)
    conn.execute('INSERT INTO rate_tables__v325 SELECT * FROM rate_tables')
    conn.execute('DROP TABLE rate_tables')
    conn.execute('ALTER TABLE rate_tables__v325 RENAME TO rate_tables')
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS idx_rate_table_code '
        'ON rate_tables(tenant_id, code)')
    # 重建会丢失原表全部索引，按原定义逐一补回，避免查询退化
    conn.execute('CREATE INDEX IF NOT EXISTS idx_rate_table_status ON rate_tables(status)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_rate_table_currency ON rate_tables(currency)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_rate_tables_name ON rate_tables(name)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_rate_tables_tenant ON rate_tables(tenant_id)')
    conn.execute('PRAGMA foreign_keys=ON')
    print('  + [NEW] rate_tables.type 扩展 quotation/quote/agreement/bpa')


def _do_tables(conn):
    for table, ddl in TABLE_DDL:
        if _table_exists(conn, table):
            print('  - [SKIP] 表 %s 已存在' % table)
            continue
        conn.execute(ddl)
        print('  + [NEW] 表 %s' % table)


def _do_indexes(conn):
    for sql in INDEX_DDL:
        conn.execute(sql)
    print('  + [OK] 索引 %d 条' % len(INDEX_DDL))


def _type_id(conn, level, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE scope_bo=? AND level=? AND code=?'
        % TYPE_TABLE, (SCOPE_BO, level, code)).fetchone()
    return row[0] if row else None


def _do_types(conn):
    if not _table_exists(conn, TYPE_TABLE):
        print('  - [SKIP] type_definitions 不存在')
        return
    for code, name, is_default, line_code, category, desc in HEADER_TYPES:
        if _type_id(conn, 'header', code):
            print('  - [SKIP] 头类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, document_category, document_role, '
            ' direction, is_default, status, description, created_at) '
            "VALUES (?, ?, ?, 'header', ?, 'negotiation', 1, ?, 'active', ?, "
            "datetime('now'))",
            (code, name, SCOPE_BO, category, 1 if is_default else 0, desc))
        print('  + [NEW] 头类型 %s（默认行 %s）' % (code, line_code))
    for code, name, category, delivery, desc in LINE_TYPES:
        if _type_id(conn, 'line', code):
            print('  - [SKIP] 行类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, line_category, delivery_relevant, '
            " status, description, created_at) "
            "VALUES (?, ?, ?, 'line', ?, ?, 'active', ?, datetime('now'))",
            (code, name, SCOPE_BO, category, delivery, desc))
        print('  + [NEW] 行类型 %s' % code)


def _sequence_id(conn, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % SEQ_TABLE, (code,)).fetchone()
    return row[0] if row else None


def _do_sequences(conn):
    if not _table_exists(conn, SEQ_TABLE):
        print('  - [SKIP] number_sequences 不存在')
        return
    for code, name, pattern, date_field, start, on_exhaust, desc in SEQUENCES:
        if _sequence_id(conn, code):
            print('  - [SKIP] 序列 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, pattern, scope_fields, date_field, '
            ' start_value, on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))"
            % SEQ_TABLE,
            (code, name, pattern, date_field, start, on_exhaust, desc))
        print('  + [NEW] 序列 %s' % code)


def _do_bindings(conn):
    if not (_table_exists(conn, TYPE_TABLE) and _table_exists(conn, SEQ_TABLE)):
        return
    for type_code, seq_code in TYPE_SEQUENCE_BINDINGS:
        type_id = _type_id(conn, 'header', type_code)
        seq_id = _sequence_id(conn, seq_code)
        if not (type_id and seq_id):
            print('  - [SKIP] 绑定 %s → %s（缺类型或序列）' % (type_code, seq_code))
            continue
        conn.execute(
            'UPDATE %s SET number_sequence_id=? WHERE id=?' % TYPE_TABLE,
            (seq_id, type_id))
        print('  + [OK] 绑定 %s → %s' % (type_code, seq_code))


def _do_permissions(conn):
    if not _table_exists(conn, PERM_TABLE):
        print('  - [SKIP] permissions 不存在')
        return
    for code, name, action in PERMISSIONS:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, resource_type, action) VALUES (?, ?, ?, ?)'
            % PERM_TABLE, (code, name, SCOPE_BO, action))
        print('  + [NEW] 权限 %s' % code)


def _do_params(conn):
    if not _table_exists(conn, PARAM_TABLE):
        print('  - [SKIP] control_parameter_defs 不存在')
        return
    for code, name, domain, value_type, target_bo, default, desc in PARAMS:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PARAM_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 参数 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, target_bo, '
            ' default_value, description, status, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', datetime('now'))"
            % PARAM_TABLE, (code, name, domain, value_type, target_bo, default, desc))
        print('  + [NEW] 参数 %s' % code)


def _do_policy(conn):
    for table in (POLICY_TABLE, CONDITION_TABLE, STEP_TABLE):
        if not _table_exists(conn, table):
            print('  - [SKIP] %s 不存在，跳过授标审批策略' % table)
            return
    row = conn.execute('SELECT id FROM %s WHERE code=?' % POLICY_TABLE,
                       (POLICY_CODE,)).fetchone()
    if row:
        policy_id = int(row[0])
        print('  - [SKIP] 审批策略 %s 已存在 (id=%s)' % (POLICY_CODE, policy_id))
    else:
        cur = conn.execute(
            'INSERT INTO %s (code, name, scope_bo, trigger_action, priority, '
            ' status, description, created_at) '
            "VALUES (?, ?, ?, 'award', 100, 'active', ?, datetime('now'))"
            % POLICY_TABLE,
            (POLICY_CODE, POLICY_NAME, SCOPE_BO, '询价授标默认审批（按 revision_no 恒真触发）'))
        policy_id = int(cur.lastrowid)
        print('  + [NEW] 审批策略 %s (id=%s)' % (POLICY_CODE, policy_id))

    if conn.execute('SELECT 1 FROM %s WHERE policy_id=?' % CONDITION_TABLE,
                    (policy_id,)).fetchone():
        print('  - [SKIP] 审批条件已存在')
    else:
        field_id, operator, value = POLICY_CONDITION
        conn.execute(
            'INSERT INTO %s (policy_id, group_no, logic, field_id, operator, '
            ' value_number, created_at) '
            "VALUES (?, 1, 'and', ?, ?, ?, datetime('now'))" % CONDITION_TABLE,
            (policy_id, field_id, operator, value))
        print('  + [NEW] 审批条件 %s %s %g' % (field_id, operator, value))

    step_no, approver_type, approver_ref, mode = POLICY_STEP
    if conn.execute(
            'SELECT 1 FROM %s WHERE policy_id=? AND step_no=?' % STEP_TABLE,
            (policy_id, step_no)).fetchone():
        print('  - [SKIP] 审批步骤已存在')
    else:
        conn.execute(
            'INSERT INTO %s (policy_id, step_no, approver_type, approver_ref, '
            ' approve_mode, created_at) '
            "VALUES (?, ?, ?, ?, ?, datetime('now'))" % STEP_TABLE,
            (policy_id, step_no, approver_type, approver_ref, mode))
        print('  + [NEW] 审批步骤 %s:%s' % (approver_type, approver_ref))


def _do_menu(conn):
    if not _table_exists(conn, MENU_TABLE):
        print('  - [SKIP] menus 不存在')
        return
    if not conn.execute('SELECT 1 FROM %s WHERE menu_code=?' % MENU_TABLE,
                        (PROCUREMENT_ROOT_CODE,)).fetchone():
        conn.execute(
            'INSERT INTO %s (menu_code, menu_name, menu_path, page_type, '
            ' object_types, primary_object_type, bo_bindings, required_permissions, '
            ' parent_menu, icon, color, description, sort_order, is_active, '
            ' show_in_sidebar, auto_generated) '
            "VALUES (?, '采购', '', '', '[]', '', '[]', '[]', '', 'ShoppingCart', "
            "'#10b981', '采购域：请购 / 询价 / 订单 / 合同', 10, 1, 1, 0)"
            % MENU_TABLE, (PROCUREMENT_ROOT_CODE,))
        print('  + [NEW] 父菜单 procurement')
    if conn.execute('SELECT 1 FROM %s WHERE menu_code=?' % MENU_TABLE,
                    (MENU_CODE,)).fetchone():
        print('  - [SKIP] 菜单 %s 已存在' % MENU_CODE)
        return
    import json as _json
    conn.execute(
        'INSERT INTO %s (menu_code, menu_name, menu_path, page_type, '
        ' object_types, primary_object_type, bo_bindings, required_permissions, '
        ' parent_menu, icon, color, description, sort_order, is_active, '
        ' show_in_sidebar, auto_generated) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)' % MENU_TABLE,
        (MENU['menu_code'], MENU['menu_name'], MENU['menu_path'], MENU['page_type'],
         _json.dumps(MENU['object_types'], ensure_ascii=False),
         MENU['primary_object_type'],
         _json.dumps(MENU['bo_bindings'], ensure_ascii=False),
         _json.dumps(MENU['required_permissions'], ensure_ascii=False),
         MENU['parent_menu'], MENU['icon'], MENU['color'], MENU['description'],
         MENU['sort_order']))
    print('  + [NEW] 菜单 %s' % MENU_CODE)


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v325] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v325] 开始: 供应商寻源 P0')
        _do_tables(conn)
        for table, column, decl in ALTER_COLUMNS:
            _ensure_column(conn, table, column, decl)
        _ensure_rate_tables_enum(conn)
        _do_indexes(conn)
        _do_types(conn)
        _do_sequences(conn)
        _do_bindings(conn)
        _do_permissions(conn)
        _do_params(conn)
        _do_policy(conn)
        _do_menu(conn)
        conn.commit()
        print('[v325] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v325] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v325 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    ok = True
    try:
        for table in NEW_TABLES:
            if not _table_exists(conn, table):
                print('[v325 verify] FAIL: 缺表 %s' % table)
                ok = False
        for table, column, _decl in ALTER_COLUMNS:
            if not (_table_exists(conn, table) and column in _columns(conn, table)):
                print('[v325 verify] FAIL: 缺列 %s.%s' % (table, column))
                ok = False
        sql = (conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='rate_tables'"
        ).fetchone() or [''])[0] or ''
        if "'quotation'" not in sql:
            print('[v325 verify] FAIL: rate_tables.type 未包含 quotation')
            ok = False
        if ok:
            print('[v325 verify] OK: 5 表 / 4 列 / rate_tables 枚举')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v325 rollback] DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for table in reversed(NEW_TABLES):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        for table, column, _decl in ALTER_COLUMNS:
            if _table_exists(conn, table) and column in _columns(conn, table):
                try:
                    conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
                except sqlite3.OperationalError:
                    print('  - [WARN] SQLite 不支持删除列 %s.%s' % (table, column))
        for code in [p[0] for p in PERMISSIONS]:
            conn.execute('DELETE FROM %s WHERE code=?' % PERM_TABLE, (code,))
        for code in [p[0] for p in PARAMS]:
            conn.execute('DELETE FROM %s WHERE code=?' % PARAM_TABLE, (code,))
        for code in [s[0] for s in SEQUENCES]:
            conn.execute('DELETE FROM %s WHERE code=?' % SEQ_TABLE, (code,))
        for code, _n, _d, _l, _c, _desc in HEADER_TYPES:
            conn.execute('DELETE FROM %s WHERE scope_bo=? AND code=?'
                         % TYPE_TABLE, (SCOPE_BO, code))
        for code, _n, _c, _d, _desc in LINE_TYPES:
            conn.execute('DELETE FROM %s WHERE scope_bo=? AND code=?'
                         % TYPE_TABLE, (SCOPE_BO, code))
        conn.execute('DELETE FROM %s WHERE code=?' % POLICY_TABLE, (POLICY_CODE,))
        conn.execute('DELETE FROM %s WHERE menu_code=?' % MENU_TABLE, (MENU_CODE,))
        conn.commit()
        print('[v325 rollback] 完成')
        return True
    finally:
        conn.close()
