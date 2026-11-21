"""[v328 2026-11-21] 客户寄售核心对象与元数据

依据: docs/specs/spec-customer-consignment-2026-11-21.md §11 / §12 / §19
      （v324-v327 已被占用，故本迁移号为 v328）

范围（全部幂等）:
  1. 新建 3 张表（DDL 与 meta/schemas/generated_schema.sql 完全一致）:
       customer_consignment_sites / customer_consignment_consumptions
       customer_consignment_consumption_lines
  2. 元数据种子:
       · type_definitions: TO_CONSIGN_FILL / TO_CONSIGN_PICKUP / TRS_CONSIGN
                           CCC_STD / RS_CONSIGN（document_role 有列才写）
       · number_sequences: CCC 并绑定头类型 CCC_STD
       · control_parameter_defs: inventory.customer_consignment_price_source
       · permissions: customer_consignment_consumption:confirm / :reverse
  3. 不新增库存移动类型（复用 CONSIGN_CONSUME 与既有调拨/退货类型）。
  4. 不改任何既有表结构；type_definitions 无 document_role 列时跳过该列写入。
  5. doc_flow_rule: customer_consignment_consumption_line → customer_invoice_line
     （pool=billing；表不存在时 [SKIP] 不阻断）。

回滚: 删种子 + 删表（谨慎：仅开发库使用）。
"""

import sqlite3
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v328__customer_consignment_core'

TYPES_TABLE = 'type_definitions'
SEQ_TABLE = 'number_sequences'
PARAM_TABLE = 'control_parameter_defs'
PERM_TABLE = 'permissions'

# ── 1. 物理表（与 generated_schema.sql 逐字一致） ─────────────────────
TABLE_DDL = (
    ('customer_consignment_sites', """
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
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (location_id) REFERENCES locations(id)
)
"""),
    ('customer_consignment_consumptions', """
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
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (customer_account_id) REFERENCES customer_accounts(id),
    FOREIGN KEY (site_id) REFERENCES customer_consignment_sites(id)
)
"""),
    ('customer_consignment_consumption_lines', """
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
"""),
)

INDEX_DDL = (
    # ---- customer_consignment_sites ----
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_site_scope '
    'ON customer_consignment_sites(tenant_id, org_id, customer_account_id, location_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_site_location '
    'ON customer_consignment_sites(tenant_id, location_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_site_org '
    'ON customer_consignment_sites(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_site_customer '
    'ON customer_consignment_sites(customer_account_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_sites_code '
    'ON customer_consignment_sites(code)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_sites_tenant '
    'ON customer_consignment_sites(tenant_id)',
    # ---- customer_consignment_consumptions ----
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_consumption_no '
    'ON customer_consignment_consumptions(tenant_id, consumption_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_consumption_idem '
    'ON customer_consignment_consumptions(tenant_id, idempotency_key)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_org_status '
    'ON customer_consignment_consumptions(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_customer '
    'ON customer_consignment_consumptions(customer_account_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_site '
    'ON customer_consignment_consumptions(site_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_date '
    'ON customer_consignment_consumptions(consumption_date)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumptions_org_id '
    'ON customer_consignment_consumptions(org_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumptions_tenant '
    'ON customer_consignment_consumptions(tenant_id)',
    # ---- customer_consignment_consumption_lines ----
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_customer_consignment_consumption_line_no '
    'ON customer_consignment_consumption_lines(tenant_id, consumption_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_line_item '
    'ON customer_consignment_consumption_lines(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_line_uom '
    'ON customer_consignment_consumption_lines(uom_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_line_header '
    'ON customer_consignment_consumption_lines(consumption_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_consignment_consumption_lines_tenant '
    'ON customer_consignment_consumption_lines(tenant_id)',
)

# ── 2. 元数据种子 ────────────────────────────────────────────────────
#: (scope_bo, code, name, document_category, document_role, description)
HEADER_TYPES = (
    ('transfer_order', 'TO_CONSIGN_FILL', '客户寄售补货调拨', 'consignment',
     'consignment_fill', '客户寄售：补货调拨（位置转移到客户现场仓）'),
    ('transfer_order', 'TO_CONSIGN_PICKUP', '客户寄售回收调拨', 'consignment',
     'consignment_pickup', '客户寄售：回收调拨（客户现场仓回收，无财务）'),
    ('transfer_shipment', 'TRS_CONSIGN', '寄售调拨发运', 'consignment',
     'consignment_transfer', '客户寄售：寄售调拨发运（发运事实）'),
    ('customer_consignment_consumption', 'CCC_STD', '客户寄售消耗确认', 'standard',
     'consumption', '客户寄售消耗确认（事件级；确认时点价格快照）'),
    ('return_shipment', 'RS_CONSIGN', '客户寄售退货', 'return',
     'consignment_return', '客户寄售：退货入库 + 贷项（需关联原票）'),
)

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
SEQUENCES = (
    ('CCC', '客户寄售消耗单编号', 'CCC-{DATE:yyyymm}-{SEQ:6}', 'consumption_date',
     1, 'error', '客户寄售消耗单取号：CCC-年月-6 位流水，按月复位'),
)

#: (type_scope_bo, type_code, sequence_code)
TYPE_SEQUENCE_BINDINGS = (
    ('customer_consignment_consumption', 'CCC_STD', 'CCC'),
)

#: (code, name, domain, value_type, target_bo, default_value, description)
PARAMS = (
    ('inventory.customer_consignment_price_source', '客户寄售取价来源顺序', 'inventory',
     'string', None, 'rate_record,price_list', '消耗时点取价顺序，逗号分隔'),
)

#: (code, name, action)
PERMISSIONS = (
    ('customer_consignment_consumption:confirm', '客户寄售消耗确认', 'confirm'),
    ('customer_consignment_consumption:reverse', '客户寄售消耗冲销', 'reverse'),
)

#: doc_flow 规则：客户寄售消耗行 → 销售发票行（批次 B）
RULE_TABLE = 'doc_flow_rule'
RULE = (
    'consignment_consumption_line_to_customer_invoice_line',
    'customer_consignment_consumption_line',
    'customer_invoice_line',
    'qty',
    'qty',
    'billing',
)


# ── helpers ─────────────────────────────────────────────────────────
def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _type_id(conn, scope_bo, code):
    row = conn.execute(
        "SELECT id FROM %s WHERE scope_bo=? AND level='header' AND code=?"
        % TYPES_TABLE, (scope_bo, code)).fetchone()
    return row[0] if row else None


def _sequence_id(conn, code):
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % SEQ_TABLE, (code,)).fetchone()
    return row[0] if row else None


# ── 执行块 ──────────────────────────────────────────────────────────
def _do_tables(conn: sqlite3.Connection) -> None:
    for name, ddl in TABLE_DDL:
        conn.execute(ddl)
        print('  + [TABLE] %s' % name)
    for ddl in INDEX_DDL:
        conn.execute(ddl)


def _do_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TYPES_TABLE):
        print('  - [SKIP] 表 %s 不存在' % TYPES_TABLE)
        return
    has_role = 'document_role' in _columns(conn, TYPES_TABLE)
    for scope_bo, code, name, category, role, desc in HEADER_TYPES:
        type_id = _type_id(conn, scope_bo, code)
        if type_id:
            if has_role:
                conn.execute(
                    'UPDATE %s SET name=?, document_category=?, document_role=?, '
                    'status=?, description=? WHERE id=?' % TYPES_TABLE,
                    (name, category, role, 'active', desc, type_id))
            else:
                conn.execute(
                    'UPDATE %s SET name=?, document_category=?, status=?, '
                    'description=? WHERE id=?' % TYPES_TABLE,
                    (name, category, 'active', desc, type_id))
            print('  - [SKIP] 类型 %s/%s 已存在（id=%s）'
                  % (scope_bo, code, type_id))
            continue
        if has_role:
            conn.execute(
                'INSERT INTO %s (code, name, scope_bo, level, document_category, '
                ' document_role, status, description, created_at) '
                "VALUES (?, ?, ?, 'header', ?, ?, 'active', ?, datetime('now'))"
                % TYPES_TABLE,
                (code, name, scope_bo, category, role, desc))
        else:
            conn.execute(
                'INSERT INTO %s (code, name, scope_bo, level, document_category, '
                ' status, description, created_at) '
                "VALUES (?, ?, ?, 'header', ?, 'active', ?, datetime('now'))"
                % TYPES_TABLE,
                (code, name, scope_bo, category, desc))
        print('  + [NEW] 类型 %s/%s（id=%s）'
              % (scope_bo, code, _type_id(conn, scope_bo, code)))


def _do_sequences(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, SEQ_TABLE):
        print('  - [SKIP] 表 %s 不存在' % SEQ_TABLE)
        return
    for code, name, pattern, date_field, start_value, on_exhaust, desc in SEQUENCES:
        if _sequence_id(conn, code):
            conn.execute(
                'UPDATE %s SET name=?, pattern=?, date_field=?, start_value=?, '
                'on_exhaust=?, status=?, description=? WHERE code=?'
                % SEQ_TABLE,
                (name, pattern, date_field, start_value, on_exhaust, 'active',
                 desc, code))
            print('  - [SKIP] 序列 %s 已存在（刷新元数据）' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, pattern, scope_fields, date_field, '
            ' start_value, on_exhaust, preview, status, description, created_at) '
            "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))"
            % SEQ_TABLE,
            (code, name, pattern, date_field, start_value, on_exhaust, desc))
        print('  + [NEW] 序列 %s' % code)


def _do_bindings(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, TYPES_TABLE) and _table_exists(conn, SEQ_TABLE)):
        return
    for scope_bo, type_code, seq_code in TYPE_SEQUENCE_BINDINGS:
        type_id = _type_id(conn, scope_bo, type_code)
        seq_id = _sequence_id(conn, seq_code)
        if not (type_id and seq_id):
            print('  - [SKIP] 绑定 %s → %s（缺类型或序列）'
                  % (type_code, seq_code))
            continue
        conn.execute(
            'UPDATE %s SET number_sequence_id=? WHERE id=?' % TYPES_TABLE,
            (seq_id, type_id))
        print('  - [BIND] %s → %s' % (type_code, seq_code))


def _do_params(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PARAM_TABLE):
        print('  - [SKIP] 表 %s 不存在' % PARAM_TABLE)
        return
    for code, name, domain, value_type, target_bo, default_value, desc in PARAMS:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PARAM_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 参数 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, domain, value_type, target_bo, '
            ' default_value, description, status, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', datetime('now'))"
            % PARAM_TABLE,
            (code, name, domain, value_type, target_bo, default_value, desc))
        print('  + [NEW] 参数 %s' % code)


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PERM_TABLE):
        print('  - [SKIP] 表 %s 不存在' % PERM_TABLE)
        return
    for code, name, action in PERMISSIONS:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % PERM_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 权限码 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)' % PERM_TABLE,
            (code, name, code.split(':')[0], action))
        print('  + [NEW] 权限码 %s' % code)


def _do_rule(conn: sqlite3.Connection) -> None:
    """UPSERT 客户寄售消耗行 → 发票行的 doc_flow 规则（幂等）。"""
    if not _table_exists(conn, RULE_TABLE):
        print('  - [SKIP] 表 %s 不存在' % RULE_TABLE)
        return
    rule_id, source_bo, target_bo, src_qty, tgt_qty, pool = RULE
    now = datetime.now().isoformat(timespec='seconds')
    conn.execute(
        'INSERT INTO %s (rule_id, source_bo, target_bo, source_qty_field, '
        ' target_qty_field, pool, status, field_map, split_key, target_line_bo, '
        ' head_fk_field, created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', '{}', '[]', '', '', ?, ?) "
        'ON CONFLICT(rule_id) DO UPDATE SET '
        'source_bo=excluded.source_bo, target_bo=excluded.target_bo, '
        'source_qty_field=excluded.source_qty_field, '
        'target_qty_field=excluded.target_qty_field, pool=excluded.pool, '
        "status='active', updated_at=excluded.updated_at" % RULE_TABLE,
        (rule_id, source_bo, target_bo, src_qty, tgt_qty, pool, now, now))
    print('  - [UPSERT] 规则 %s（pool=%s）' % (rule_id, pool))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v328] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        print('[v328] 开始: 客户寄售核心对象与元数据')
        conn.execute('BEGIN IMMEDIATE')
        _do_tables(conn)
        _do_types(conn)
        _do_sequences(conn)
        _do_bindings(conn)
        _do_params(conn)
        _do_permissions(conn)
        _do_rule(conn)
        conn.commit()
        print('[v328] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v328] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v328 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for name, _ in TABLE_DDL:
            if not _table_exists(conn, name):
                print('[v328 verify] FAIL: 缺表 %s' % name)
                return False
        if _table_exists(conn, TYPES_TABLE):
            has_role = 'document_role' in _columns(conn, TYPES_TABLE)
            for scope_bo, code, _name, category, role, _desc in HEADER_TYPES:
                type_id = _type_id(conn, scope_bo, code)
                if not type_id:
                    print('[v328 verify] FAIL: 缺类型 %s/%s' % (scope_bo, code))
                    return False
                if has_role:
                    row = conn.execute(
                        'SELECT document_category, document_role FROM %s '
                        'WHERE id=?' % TYPES_TABLE, (type_id,)).fetchone()
                else:
                    row = conn.execute(
                        'SELECT document_category FROM %s WHERE id=?'
                        % TYPES_TABLE, (type_id,)).fetchone()
                if row[0] != category:
                    print('[v328 verify] FAIL: 类型 %s/%s 类别错误（%s）'
                          % (scope_bo, code, row[0]))
                    return False
                if has_role and row[1] != role:
                    print('[v328 verify] FAIL: 类型 %s/%s 角色错误（%s）'
                          % (scope_bo, code, row[1]))
                    return False
        if _table_exists(conn, SEQ_TABLE):
            for code, _name, _pattern, _date_field, _start, _on_exhaust, _desc \
                    in SEQUENCES:
                if not _sequence_id(conn, code):
                    print('[v328 verify] FAIL: 缺序列 %s' % code)
                    return False
        if _table_exists(conn, PARAM_TABLE):
            for code, *_rest in PARAMS:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PARAM_TABLE, (code,)).fetchone():
                    print('[v328 verify] FAIL: 缺参数 %s' % code)
                    return False
        if _table_exists(conn, PERM_TABLE):
            for code, _name, _action in PERMISSIONS:
                if not conn.execute('SELECT 1 FROM %s WHERE code=?'
                                    % PERM_TABLE, (code,)).fetchone():
                    print('[v328 verify] FAIL: 缺权限码 %s' % code)
                    return False
        if _table_exists(conn, RULE_TABLE):
            row = conn.execute(
                'SELECT pool FROM %s WHERE rule_id=?' % RULE_TABLE,
                (RULE[0],)).fetchone()
            if not row:
                print('[v328 verify] FAIL: 缺 doc_flow 规则 %s' % RULE[0])
                return False
            if row[0] != RULE[5]:
                print('[v328 verify] FAIL: 规则 %s 池错误（%s）'
                      % (RULE[0], row[0]))
                return False
        print('[v328 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        for name, _ in reversed(TABLE_DDL):
            conn.execute('DROP TABLE IF EXISTS %s' % name)
        if _table_exists(conn, TYPES_TABLE):
            conn.execute(
                "DELETE FROM %s WHERE code IN "
                "('TO_CONSIGN_FILL','TO_CONSIGN_PICKUP','TRS_CONSIGN',"
                "'CCC_STD','RS_CONSIGN')" % TYPES_TABLE)
        if _table_exists(conn, SEQ_TABLE):
            conn.execute("DELETE FROM %s WHERE code IN ('CCC')" % SEQ_TABLE)
        if _table_exists(conn, PARAM_TABLE):
            conn.execute(
                "DELETE FROM %s WHERE code = "
                "'inventory.customer_consignment_price_source'" % PARAM_TABLE)
        if _table_exists(conn, PERM_TABLE):
            for code, _name, _action in PERMISSIONS:
                conn.execute('DELETE FROM %s WHERE code=?' % PERM_TABLE, (code,))
        if _table_exists(conn, RULE_TABLE):
            conn.execute('DELETE FROM %s WHERE rule_id=?' % RULE_TABLE,
                         (RULE[0],))
        conn.commit()
        print('[v328 rollback] 已删除客户寄售对象与种子')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v328 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()
