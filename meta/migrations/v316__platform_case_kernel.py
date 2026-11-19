# -*- coding: utf-8 -*-
"""[v316 2026-11-20] 平台级 Case 内核 schema + 种子

依据:
  docs/specs/spec-platform-case-2026-11-19/spec.md §4 / §9 / §11.1 / §12
  docs/specs/spec-platform-case-2026-11-19/tasks.md K1

范围:
  1. 建 5 张表: case_types / cases / case_lines / case_actions / case_links
     与 19 条索引（唯一索引均含 tenant_id 前缀）。
  2. 种子:
       - number_sequences: CASE_NO（CASE-{DATE:yyyymmdd}-{SEQ:4}, date_field=detected_date）
       - enum_types + enum_values: CASE_DELIVERY_REASON（8 个原因码）
       - case_types: DELIVERY_DISCREPANCY（引用上面的序列与原因枚举）
       - permissions: spec §9.1 的 13 枚权限码
       - menus: 顶级「案例中心」+ 子菜单「案例类型」+ menu_permissions
       - permission_sets: admin / default 授权（幂等）
  3. 审批策略**不播种**：审批人/步骤属组织配置，未配置时运行期 fail-closed
     （CASE_APPROVAL_POLICY_MISSING）；本迁移只落「是否审」的
     approval_action_codes / approval_rules。

幂等:
  建表/索引 IF NOT EXISTS；种子逐行先查后用，重复执行打印 [SKIP]。

回滚:
  cases 表非空 → 返回 False（有业务数据不自动删表）；
  空则删种子（权限行保留，可能已被角色授予）+ 删索引 + 删表（子表先删）。

DDL 单一事实源:
  下列 DDL 由 meta/schemas/{case_type,case,case_line,case_action,case_link}.yaml
  经 `python -m meta.tools.sync_schema --generate` 生成后**冻结**于此，
  与 meta/schemas/generated_schema.sql 逐字一致（--check 零差异）。
"""

import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v316__platform_case_kernel'

# ────────────────────────────────────────────
# 表 DDL（冻结自 generated_schema.sql）
# ────────────────────────────────────────────

TABLES_DDL = (
    """CREATE TABLE IF NOT EXISTS cases (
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
    title VARCHAR(200) NOT NULL,
    description TEXT,
    reason_code VARCHAR(40),
    reason_text TEXT,
    severity VARCHAR(20) NOT NULL DEFAULT 'minor' CHECK (severity IN ('minor', 'major', 'critical')),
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
    resolved_at DATETIME,
    resolved_by VARCHAR(64),
    closed_at DATETIME,
    closed_by VARCHAR(64),
    close_code VARCHAR(40) CHECK (close_code IN ('resolved_no_action', 'accepted', 'repaired', 'scrapped', 'returned', 'other')),
    resolution_note TEXT,
    root_cause TEXT,
    containment_summary TEXT,
    reopen_count INTEGER NOT NULL DEFAULT 0,
    parent_case_id INTEGER,
    external_ref VARCHAR(100),
    doc_version INTEGER NOT NULL DEFAULT 1,
    remark VARCHAR(200),
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
)""",
    """CREATE TABLE IF NOT EXISTS case_actions (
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
)""",
    """CREATE TABLE IF NOT EXISTS case_lines (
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
)""",
    """CREATE TABLE IF NOT EXISTS case_links (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id INTEGER NOT NULL,
    relation VARCHAR(30) NOT NULL CHECK (relation IN ('counterparty_document', 'finance_document', 'claim', 'inventory_txn', 'service_request', 'other')),
    object_type VARCHAR(60) NOT NULL,
    object_id VARCHAR(64) NOT NULL,
    direction VARCHAR(10) CHECK (direction IN ('in', 'out')),
    remark VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1
)""",
    """CREATE TABLE IF NOT EXISTS case_types (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(32) NOT NULL,
    name VARCHAR(100) NOT NULL,
    domain VARCHAR(30) NOT NULL DEFAULT 'generic' CHECK (domain IN ('quality', 'delivery', 'service', 'audit', 'compliance', 'generic')),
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
    close_evidence_required INTEGER NOT NULL DEFAULT 0,
    workflow_key VARCHAR(80),
    workflow_version INTEGER,
    number_sequence_id INTEGER,
    config TEXT,
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    sort_order INTEGER NOT NULL DEFAULT 100,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
)""",
)

INDEXES_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_cases_no ON cases(tenant_id, case_no)',
    'CREATE INDEX IF NOT EXISTS idx_cases_status ON cases(status, case_type_code)',
    'CREATE INDEX IF NOT EXISTS idx_cases_source ON cases(source_object_type, source_object_id)',
    'CREATE INDEX IF NOT EXISTS idx_cases_due ON cases(due_at, status)',
    'CREATE INDEX IF NOT EXISTS idx_cases_parent ON cases(parent_case_id)',
    'CREATE INDEX IF NOT EXISTS idx_cases_tenant ON cases(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_case_actions_dedupe ON case_actions(dedupe_key)',
    'CREATE INDEX IF NOT EXISTS idx_case_actions_case ON case_actions(case_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_case_actions_task ON case_actions(approval_task_id)',
    'CREATE INDEX IF NOT EXISTS idx_case_actions_tenant ON case_actions(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_case_lines_no ON case_lines(tenant_id, case_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_case_lines_source ON case_lines(source_line_type, source_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_case_lines_tenant ON case_lines(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_case_links ON case_links(tenant_id, case_id, relation, object_type, object_id)',
    'CREATE INDEX IF NOT EXISTS idx_case_links_target ON case_links(object_type, object_id)',
    'CREATE INDEX IF NOT EXISTS idx_case_links_tenant ON case_links(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_case_types_code ON case_types(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_case_types_name ON case_types(name)',
    'CREATE INDEX IF NOT EXISTS idx_case_types_tenant ON case_types(tenant_id)',
)

CASE_TABLES = ('cases', 'case_actions', 'case_lines', 'case_links', 'case_types')

# ────────────────────────────────────────────
# 种子
# ────────────────────────────────────────────

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
NUMBER_SEQUENCE = (
    'CASE_NO', '案例编号', 'CASE-{DATE:yyyymmdd}-{SEQ:4}', 'detected_date', 1,
    'error', '案例编号：CASE-年月日-4 位流水，按发现日期复位',
)

REASON_ENUM_TYPE_ID = 'CASE_DELIVERY_REASON'
REASON_ENUM_NAME = '交付差异原因'
#: (code, name, name_en)
REASON_VALUES = (
    ('SHORT', '短收', 'Short'),
    ('OVER', '超收', 'Over'),
    ('DAMAGE', '破损', 'Damage'),
    ('QUALITY', '质量不合格', 'Quality'),
    ('WRONG_ITEM', '错发', 'Wrong Item'),
    ('LATE', '迟交', 'Late'),
    ('DOC_MISMATCH', '单证不符', 'Doc Mismatch'),
    ('OTHER', '其他', 'Other'),
)

CASE_TYPE = {
    'code': 'DELIVERY_DISCREPANCY',
    'name': '交付签收差异',
    'domain': 'delivery',
    'source_object_types': ['delivery', 'delivery_line'],
    'default_severity': 'minor',
    'stages': ['triage', 'disposition', 'execution', 'verification'],
    'defect_enum_type_id': None,
    'allowed_action_codes': [
        'accept', 'credit_only', 'return_credit', 'replace', 'repair', 'scrap',
        'return_to_party', 'backorder_create', 'backorder_close',
    ],
    'default_action_by_reason': None,
    'liability_mode': 'required',
    'liability_party_types': ['supplier', 'customer', 'carrier', 'internal', 'insurer'],
    'approval_action_codes': ['scrap'],
    'approval_rules': [{'action_code': 'credit_only', 'min_amount': 500}],
    'due_days': 30,
    'action_due_days': 7,
    'verification_days': None,
    'close_requires_verification': 0,
    'close_evidence_required': 0,
    'workflow_key': None,
    'workflow_version': None,
    'config': {},
    'status': 'active',
    'sort_order': 10,
    'description': '交付签收差异（短收 / 超收 / 破损 / 质量 / 错发 / 迟交 / 单证不符），'
                   '来源 delivery / delivery_line；责任方必填；scrap 恒需审批，'
                   'credit_only 金额 ≥500 需审批。',
}

#: (code, name, action) —— spec §9.1
PERMISSIONS = (
    ('case:read', '查看案例', 'read'),
    ('case:create', '开案（含手工建案）', 'create'),
    ('case:update', '修改案例草稿 / 头字段', 'update'),
    ('case:delete', '删除案例草稿', 'delete'),
    ('case:propose_action', '提出处置 / 措施', 'propose_action'),
    ('case:approve_action', '审批处置动作', 'approve_action'),
    ('case:execute_action', '执行处置动作', 'execute_action'),
    ('case:cancel_action', '取消处置动作', 'cancel_action'),
    ('case:resolve', '标记案例解决', 'resolve'),
    ('case:close', '关闭案例', 'close'),
    ('case:reopen', '重开案例', 'reopen'),
    ('case:cancel', '取消案例', 'cancel'),
    ('case_type:read', '查看案例类型配置', 'read'),
    ('case_type:manage', '管理案例类型配置', 'manage'),
)

MENUS = (
    {
        'menu_code': 'case-center',
        'menu_name': '案例中心',
        'menu_path': '/cases',
        'page_type': 'object_list',
        'primary_object_type': 'case',
        'object_types': ['case'],
        'bo_bindings': [
            {'bo_id': 'case', 'role': 'primary',
             'include_actions': ['read', 'list', 'create', 'update', 'delete']},
        ],
        'required_permissions': ['case:read'],
        'parent_menu': '',
        'icon': 'ClipboardList',
        'color': '#7c3aed',
        'description': '案例中心：问题 / 风险 / 事件 → 责任方 → 处置 → 闭环',
        'sort_order': 55,
        'show_in_sidebar': 1,
        'data_permission_hint': {
            'resource_types': ['case'],
            'message': '无 org_id 的案例仅按租户隔离；有 org_id 时走数据权限',
        },
    },
    {
        'menu_code': 'case-types',
        'menu_name': '案例类型',
        'menu_path': '/case-types',
        'page_type': 'object_list',
        'primary_object_type': 'case_type',
        'object_types': ['case_type'],
        'bo_bindings': [
            {'bo_id': 'case_type', 'role': 'primary',
             'include_actions': ['read', 'list', 'create', 'update', 'delete']},
        ],
        'required_permissions': ['case_type:read'],
        'parent_menu': 'case-center',
        'icon': 'Settings2',
        'color': '#7c3aed',
        'description': '案例类型配置：来源对象、允许动作、责任方、审批判定与时限',
        'sort_order': 1,
        'show_in_sidebar': 0,
        'data_permission_hint': {},
    },
)

GRANT_TO_SETS = ('admin', 'default')


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


# ────────────────────────────────────────────
# 建表 / 索引
# ────────────────────────────────────────────

def _do_schema(conn: sqlite3.Connection) -> None:
    for ddl in TABLES_DDL:
        conn.execute(ddl)
        print('  - [OK] 表 %s' % ddl.split('EXISTS ')[1].split(' ')[0])
    for ddl in INDEXES_DDL:
        conn.execute(ddl)
    print('  - [OK] 索引 %d 条' % len(INDEXES_DDL))


# ────────────────────────────────────────────
# 种子：编号序列 / 枚举 / 案例类型
# ────────────────────────────────────────────

def _do_number_sequence(conn: sqlite3.Connection):
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code = ?',
        (NUMBER_SEQUENCE[0],)).fetchone()
    if row:
        print('  - [SKIP] 编号序列 %s 已存在 (id=%s)'
              % (NUMBER_SEQUENCE[0], row[0]))
        return int(row[0])
    cur = conn.execute(
        'INSERT INTO number_sequences '
        '(code, name, pattern, scope_fields, date_field, start_value, '
        ' on_exhaust, preview, status, description, created_at) '
        "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
        (NUMBER_SEQUENCE[0], NUMBER_SEQUENCE[1], NUMBER_SEQUENCE[2],
         NUMBER_SEQUENCE[3], NUMBER_SEQUENCE[4], NUMBER_SEQUENCE[5],
         NUMBER_SEQUENCE[6]))
    print('  - [NEW] 编号序列 %s (id=%s)'
          % (NUMBER_SEQUENCE[0], cur.lastrowid))
    return int(cur.lastrowid)


def _do_enum(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        'SELECT 1 FROM enum_types WHERE id = ?', (REASON_ENUM_TYPE_ID,)).fetchone()
    if row:
        print('  - [SKIP] 枚举类型 %s 已存在' % REASON_ENUM_TYPE_ID)
    else:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, "
            "dimension_schema, description, created_at) "
            "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
            (REASON_ENUM_TYPE_ID, REASON_ENUM_NAME,
             '交付签收差异原因码（cases.reason_code / case_actions.reason_code 取值）'),
        )
        print('  - [NEW] 枚举类型 %s (%s)' % (REASON_ENUM_TYPE_ID, REASON_ENUM_NAME))

    created = 0
    for sort_order, (code, value_name, name_en) in enumerate(REASON_VALUES, start=1):
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                (REASON_ENUM_TYPE_ID, code)).fetchone():
            continue
        conn.execute(
            "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
            "sort_order, is_active, is_system, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
            (REASON_ENUM_TYPE_ID, code, value_name, name_en, sort_order),
        )
        created += 1
    print('  - [SUMMARY] 枚举值 %s: +%d 新增' % (REASON_ENUM_TYPE_ID, created))


def _do_case_type(conn: sqlite3.Connection, sequence_id: int) -> None:
    row = conn.execute(
        'SELECT id FROM case_types WHERE tenant_id = 1 AND code = ?',
        (CASE_TYPE['code'],)).fetchone()
    if row:
        print('  - [SKIP] 案例类型 %s 已存在 (id=%s)'
              % (CASE_TYPE['code'], row[0]))
        return
    conn.execute(
        'INSERT INTO case_types (code, name, domain, source_object_types, '
        ' default_severity, stages, reason_enum_type_id, defect_enum_type_id, '
        ' allowed_action_codes, default_action_by_reason, liability_mode, '
        ' liability_party_types, approval_action_codes, approval_rules, '
        ' due_days, action_due_days, verification_days, '
        ' close_requires_verification, close_evidence_required, '
        ' workflow_key, workflow_version, number_sequence_id, config, '
        ' status, sort_order, description, tenant_id, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
        ' ?, ?, ?, ?, ?, ?, 1, datetime(\'now\'))',
        (
            CASE_TYPE['code'], CASE_TYPE['name'], CASE_TYPE['domain'],
            json.dumps(CASE_TYPE['source_object_types'], ensure_ascii=False),
            CASE_TYPE['default_severity'],
            json.dumps(CASE_TYPE['stages'], ensure_ascii=False),
            REASON_ENUM_TYPE_ID, CASE_TYPE['defect_enum_type_id'],
            json.dumps(CASE_TYPE['allowed_action_codes'], ensure_ascii=False),
            (json.dumps(CASE_TYPE['default_action_by_reason'], ensure_ascii=False)
             if CASE_TYPE['default_action_by_reason'] else None),
            CASE_TYPE['liability_mode'],
            json.dumps(CASE_TYPE['liability_party_types'], ensure_ascii=False),
            json.dumps(CASE_TYPE['approval_action_codes'], ensure_ascii=False),
            json.dumps(CASE_TYPE['approval_rules'], ensure_ascii=False),
            CASE_TYPE['due_days'], CASE_TYPE['action_due_days'],
            CASE_TYPE['verification_days'],
            CASE_TYPE['close_requires_verification'],
            CASE_TYPE['close_evidence_required'],
            CASE_TYPE['workflow_key'], CASE_TYPE['workflow_version'],
            sequence_id,
            json.dumps(CASE_TYPE['config'], ensure_ascii=False),
            CASE_TYPE['status'], CASE_TYPE['sort_order'],
            CASE_TYPE['description'],
        ),
    )
    print('  - [NEW] 案例类型 %s' % CASE_TYPE['code'])


# ────────────────────────────────────────────
# 种子：权限 / 菜单 / 授权
# ────────────────────────────────────────────

def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - [WARN] permissions 表不存在, 跳过权限写入')
        return
    created = 0
    for code, name, action in PERMISSIONS:
        resource_type = code.split(':', 1)[0]
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)',
            (code, name, resource_type, action))
        if cur.rowcount:
            created += 1
            print('  - [NEW] 权限 %s (%s)' % (code, name))
    if created:
        print('  - [SUMMARY] permissions: +%d 新增' % created)
    else:
        print('  - [SKIP] %d 条案例权限码均已存在' % len(PERMISSIONS))


def _do_menus(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'menus'):
        print('  - [WARN] menus 表不存在, 跳过菜单写入')
        return
    for menu in MENUS:
        if conn.execute(
                'SELECT 1 FROM menus WHERE menu_code=?', (menu['menu_code'],)).fetchone():
            print('  - [SKIP] 菜单 %s 已存在' % menu['menu_code'])
        else:
            conn.execute(
                'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
                'object_types, primary_object_type, bo_bindings, '
                'required_permissions, parent_menu, icon, color, description, '
                'sort_order, is_active, show_in_sidebar, auto_generated) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, 0)',
                (
                    menu['menu_code'], menu['menu_name'], menu['menu_path'],
                    menu['page_type'],
                    json.dumps(menu['object_types'], ensure_ascii=False),
                    menu['primary_object_type'],
                    json.dumps(menu['bo_bindings'], ensure_ascii=False),
                    json.dumps(menu['required_permissions'], ensure_ascii=False),
                    menu['parent_menu'], menu['icon'], menu['color'],
                    menu['description'], menu['sort_order'],
                    menu['show_in_sidebar'],
                ))
            print('  - [NEW] 菜单 %s (%s)' % (menu['menu_code'], menu['menu_name']))

        if _table_exists(conn, 'menu_permissions'):
            cur = conn.execute(
                'INSERT OR IGNORE INTO menu_permissions (menu_code, menu_name, '
                'menu_path, required_permissions, required_any_permission, '
                'parent_menu, icon, sort_order, is_active, data_permission_hint) '
                'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
                (
                    menu['menu_code'], menu['menu_name'], menu['menu_path'],
                    json.dumps(menu['required_permissions'], ensure_ascii=False),
                    menu['parent_menu'], menu['icon'], menu['sort_order'],
                    json.dumps(menu['data_permission_hint'], ensure_ascii=False),
                ))
            if cur.rowcount:
                print('  - [NEW] menu_permissions: %s' % menu['menu_code'])
            else:
                print('  - [SKIP] menu_permissions: %s 已存在' % menu['menu_code'])


def _do_grants(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'permission_sets')
            and _table_exists(conn, 'permission_set_permissions')
            and _table_exists(conn, 'permissions')):
        print('  - [WARN] 权限集相关表缺失, 跳过授权')
        return
    granted = 0
    for set_code in GRANT_TO_SETS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code=? AND is_active=1',
            (set_code,)).fetchone()
        if not row:
            print('  - [SKIP] 权限集 %s 不存在' % set_code)
            continue
        permission_set_id = row[0]
        for code, _name, _action in PERMISSIONS:
            prow = conn.execute(
                'SELECT id FROM permissions WHERE code=?', (code,)).fetchone()
            if not prow:
                continue
            if conn.execute(
                    'SELECT 1 FROM permission_set_permissions '
                    'WHERE permission_set_id=? AND permission_id=?',
                    (permission_set_id, prow[0])).fetchone():
                continue
            conn.execute(
                'INSERT INTO permission_set_permissions '
                '(permission_set_id, permission_id, granted, created_at) '
                "VALUES (?, ?, 1, datetime('now'))",
                (permission_set_id, prow[0]))
            granted += 1
    print('  - [SUMMARY] permission_set_permissions: +%d 授权' % granted)


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v316] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v316] 开始: 平台级 Case 内核 schema + 种子')
        conn.execute('BEGIN IMMEDIATE')
        for table in ('number_sequences', 'enum_types', 'enum_values'):
            if not _table_exists(conn, table):
                raise RuntimeError('缺表 %s' % table)
        _do_schema(conn)
        sequence_id = _do_number_sequence(conn)
        _do_enum(conn)
        _do_case_type(conn, sequence_id)
        _do_permissions(conn)
        _do_menus(conn)
        _do_grants(conn)
        conn.commit()
        print('[v316] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v316] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v316 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    ok = True
    try:
        for table in CASE_TABLES:
            if not _table_exists(conn, table):
                print('[v316 verify] FAIL: 缺表 %s' % table)
                ok = False
        if not ok:
            return False

        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE "
            "'%case%'").fetchall()}
        missing = [ddl.split('EXISTS ')[1].split(' ')[0]
                   for ddl in INDEXES_DDL
                   if ddl.split('EXISTS ')[1].split(' ')[0] not in names]
        if missing:
            print('[v316 verify] FAIL: 缺索引 %s' % missing)
            ok = False

        row = conn.execute(
            'SELECT id FROM number_sequences WHERE code=?', (NUMBER_SEQUENCE[0],)
        ).fetchone()
        if not row:
            print('[v316 verify] FAIL: 缺编号序列 %s' % NUMBER_SEQUENCE[0])
            ok = False
            sequence_id = None
        else:
            sequence_id = row[0]

        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (REASON_ENUM_TYPE_ID,)).fetchone():
            print('[v316 verify] FAIL: 缺枚举类型 %s' % REASON_ENUM_TYPE_ID)
            ok = False
        codes = {r[0] for r in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=? AND is_active=1',
            (REASON_ENUM_TYPE_ID,)).fetchall()}
        expected = {v[0] for v in REASON_VALUES}
        if expected - codes:
            print('[v316 verify] FAIL: 缺枚举值 %s' % sorted(expected - codes))
            ok = False

        row = conn.execute(
            'SELECT id, reason_enum_type_id, number_sequence_id, status '
            'FROM case_types WHERE tenant_id=1 AND code=?',
            (CASE_TYPE['code'],)).fetchone()
        if not row:
            print('[v316 verify] FAIL: 缺案例类型 %s' % CASE_TYPE['code'])
            ok = False
        else:
            if row[1] != REASON_ENUM_TYPE_ID:
                print('[v316 verify] FAIL: 案例类型 reason_enum_type_id=%s' % row[1])
                ok = False
            if sequence_id is not None and row[2] != sequence_id:
                print('[v316 verify] FAIL: 案例类型 number_sequence_id=%s' % row[2])
                ok = False
            if row[3] != 'active':
                print('[v316 verify] FAIL: 案例类型 status=%s' % row[3])
                ok = False

        if _table_exists(conn, 'permissions'):
            missing = [code for code, _n, _a in PERMISSIONS
                       if not conn.execute(
                           'SELECT 1 FROM permissions WHERE code=?', (code,)
                       ).fetchone()]
            if missing:
                print('[v316 verify] FAIL: 缺权限码 %s' % missing)
                ok = False

        if _table_exists(conn, 'menus'):
            for menu in MENUS:
                if not conn.execute(
                        'SELECT 1 FROM menus WHERE menu_code=?',
                        (menu['menu_code'],)).fetchone():
                    print('[v316 verify] FAIL: 缺菜单 %s' % menu['menu_code'])
                    ok = False
                elif _table_exists(conn, 'menu_permissions') and not conn.execute(
                        'SELECT 1 FROM menu_permissions WHERE menu_code=?',
                        (menu['menu_code'],)).fetchone():
                    print('[v316 verify] FAIL: 缺 menu_permissions %s'
                          % menu['menu_code'])
                    ok = False

        print('[v316 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v316 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, 'cases'):
            count = conn.execute('SELECT COUNT(*) FROM cases').fetchone()[0]
            if count:
                print('[v316 rollback] REFUSED: cases 有 %d 行业务数据，不自动删表'
                      % count)
                return False
        conn.execute('BEGIN IMMEDIATE')
        if _table_exists(conn, 'case_types'):
            conn.execute('DELETE FROM case_types WHERE code=?', (CASE_TYPE['code'],))
        if _table_exists(conn, 'enum_values'):
            conn.execute('DELETE FROM enum_values WHERE enum_type_id=?',
                         (REASON_ENUM_TYPE_ID,))
        if _table_exists(conn, 'enum_types'):
            conn.execute('DELETE FROM enum_types WHERE id=?', (REASON_ENUM_TYPE_ID,))
        if _table_exists(conn, 'number_sequences'):
            used = conn.execute(
                'SELECT COUNT(*) FROM case_types WHERE number_sequence_id IN '
                '(SELECT id FROM number_sequences WHERE code=?)',
                (NUMBER_SEQUENCE[0],)).fetchone()[0]
            if not used:
                conn.execute('DELETE FROM number_sequences WHERE code=?',
                             (NUMBER_SEQUENCE[0],))
        if _table_exists(conn, 'menus'):
            for menu in MENUS:
                conn.execute('DELETE FROM menus WHERE menu_code=? AND auto_generated=0',
                             (menu['menu_code'],))
        if _table_exists(conn, 'menu_permissions'):
            for menu in MENUS:
                conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                             (menu['menu_code'],))
        for ddl in reversed(INDEXES_DDL):
            conn.execute(ddl.replace('CREATE UNIQUE INDEX IF NOT EXISTS',
                                     'DROP INDEX IF EXISTS')
                         .replace('CREATE INDEX IF NOT EXISTS', 'DROP INDEX IF EXISTS')
                         .split(' ON ')[0])
        for table in ('case_links', 'case_actions', 'case_lines', 'cases', 'case_types'):
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        conn.commit()
        print('[v316 rollback] 已删除 Case 内核表与种子（permissions 行保留）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v316 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
