"""[v323 2026-11-20] 供应商寄售核心对象与元数据

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §3 / §4 / §13 M1
      （原计划号 v322 已被 case_service_grc_types 占用，顺延为 v323）

范围（全部幂等）:
  1. 新建 4 张表（DDL 与 meta/schemas/generated_schema.sql 完全一致）:
       consignment_consumptions / consignment_consumption_lines
       consignment_settlements / consignment_settlement_lines
  2. vendor_invoice_lines 增加 consignment_settlement_line_id + 唯一索引
     （寄售发票唯一锚点；与收货行/计划行/发运行互斥由守卫保证）
  3. 元数据种子:
       · type_definitions: PO_CONSIGN / CNS_STD / CSL_STD
       · number_sequences: PO_CNS / CNS / CSL 并绑定头类型
       · inventory_transaction_types: CONSIGN_CONSUME（out / issue）
       · control_parameter_defs: 5 条 inventory.consignment_* 参数
       · 取价链: key_schema / rate_type / rate_table 各 1 条（CP_CONSIGN_*）
       · doc_flow_rule: consignment_settlement_line → vendor_invoice_line（ap_match）
       · permissions: 5 个动作权限码
  4. 不改任何既有表结构（除第 2 项新增列），不改既有种子。

回滚: 删种子 + 删新增列 / 表（谨慎：仅开发库使用）。
"""

import sqlite3
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v323__consignment_core'

TYPES_TABLE = 'type_definitions'
SEQ_TABLE = 'number_sequences'
TXN_TYPE_TABLE = 'inventory_transaction_types'
PARAM_TABLE = 'control_parameter_defs'
RULE_TABLE = 'doc_flow_rule'
PERM_TABLE = 'permissions'
VIL_TABLE = 'vendor_invoice_lines'

TENANT_DEFAULT = 1

# ── 1. 物理表（与 generated_schema.sql 逐字一致） ─────────────────────
TABLE_DDL = (
    ('consignment_consumptions', """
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
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id)
)
"""),
    ('consignment_consumption_lines', """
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
"""),
    ('consignment_settlements', """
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
    FOREIGN KEY (org_id) REFERENCES orgs(id),
    FOREIGN KEY (supplier_party_id) REFERENCES parties(id)
)
"""),
    ('consignment_settlement_lines', """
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
"""),
)

INDEX_DDL = (
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumptions_org_id '
    'ON consignment_consumptions(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_consumption_no '
    'ON consignment_consumptions(tenant_id, consumption_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_consumption_idem '
    'ON consignment_consumptions(tenant_id, idempotency_key)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_supplier_date '
    'ON consignment_consumptions(supplier_party_id, consumption_date)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_source '
    'ON consignment_consumptions(source_doc_type, source_doc_id)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_org_status '
    'ON consignment_consumptions(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumptions_tenant '
    'ON consignment_consumptions(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_lines_uom_id '
    'ON consignment_consumption_lines(uom_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_consumption_line_no '
    'ON consignment_consumption_lines(tenant_id, consignment_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_line_item '
    'ON consignment_consumption_lines(item_id)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_line_location '
    'ON consignment_consumption_lines(location_id)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_consumption_lines_tenant '
    'ON consignment_consumption_lines(tenant_id)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_settlements_org_id '
    'ON consignment_settlements(org_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_no '
    'ON consignment_settlements(tenant_id, settlement_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_period '
    'ON consignment_settlements(tenant_id, supplier_party_id, period_start, period_end)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_settlement_org_status '
    'ON consignment_settlements(org_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_settlements_tenant '
    'ON consignment_settlements(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_line_no '
    'ON consignment_settlement_lines(tenant_id, settlement_id, line_no)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_consignment_settlement_line_consumption '
    'ON consignment_settlement_lines(tenant_id, consumption_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_consignment_settlement_lines_tenant '
    'ON consignment_settlement_lines(tenant_id)',
)

VIL_INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS '
    'uidx_vendor_invoice_line_consignment_settlement '
    'ON vendor_invoice_lines(tenant_id, consignment_settlement_line_id)',
)

# ── 2. 元数据种子 ────────────────────────────────────────────────────
#: (scope_bo, code, name, document_category, default_line_code, description)
HEADER_TYPES = (
    ('purchase_order', 'PO_CONSIGN', '寄售采购订单', 'consignment', 'PO_GOODS',
     '供应商寄售：寄售身份唯一来源（头类型 document_category=consignment）'),
    ('consignment_consumption', 'CNS_STD', '寄售消耗单', 'standard', None,
     '供应商寄售消耗确认（事件级；确认时转移所有权）'),
    ('consignment_settlement', 'CSL_STD', '寄售结算单', 'standard', None,
     '供应商寄售结算（期间级；兼作消耗建议与发票锚点）'),
)

#: (code, name, pattern, date_field, start_value, on_exhaust, description)
SEQUENCES = (
    ('PO_CNS', '寄售采购订单编号', 'PO_CNS-{DATE:yyyymm}-{SEQ:6}', 'order_date',
     1, 'error', '寄售采购订单取号：PO_CNS-年月-6 位流水，按月复位'),
    ('CNS', '寄售消耗单编号', 'CNS-{DATE:yyyymm}-{SEQ:6}', 'consumption_date',
     1, 'error', '寄售消耗单取号：CNS-年月-6 位流水，按月复位'),
    ('CSL', '寄售结算单编号', 'CSL-{DATE:yyyymm}-{SEQ:6}', 'period_end',
     1, 'error', '寄售结算单取号：CSL-年月-6 位流水，按月复位'),
)

#: (type_scope_bo, type_code, sequence_code)
TYPE_SEQUENCE_BINDINGS = (
    ('purchase_order', 'PO_CONSIGN', 'PO_CNS'),
    ('consignment_consumption', 'CNS_STD', 'CNS'),
    ('consignment_settlement', 'CSL_STD', 'CSL'),
)

#: (code, name, category, direction, affects_on_hand, sort_order, description)
TXN_TYPES = (
    ('CONSIGN_CONSUME', '寄售直接消耗', 'issue', 'out', 1, 912,
     '寄售库存直接消耗（target=scrap 单边出库；target=owned 走 SEG_TRANSFER_OUT/IN）'),
)

#: (code, name, domain, value_type, target_bo, default_value, description)
PARAMS = (
    ('inventory.consignment_identity_mode', '寄售身份判定模式', 'inventory',
     'enum', 'delivery', 'legacy',
     'legacy = 物料 consignment_enabled 旧判定；document_type = 按采购订单头类型'),
    ('inventory.consignment_settlement_frequency', '寄售结算频率', 'inventory',
     'enum', None, 'monthly', 'daily / weekly / monthly'),
    ('inventory.consignment_price_source', '寄售取价来源顺序', 'inventory',
     'string', None, 'rate_record,po', '消耗时点取价顺序，逗号分隔'),
    ('inventory.consignment_repricing_enabled', '寄售追溯调价开关', 'inventory',
     'bool', None, '0', '1 = 允许对未结算消耗行追溯调价（默认关闭）'),
    ('inventory.consignment_negative_allowed', '寄售段允许负库存', 'inventory',
     'bool', None, '0', '1 = 允许寄售段负库存（默认沿用库存守卫）'),
)

#: 取价链（供应商 + 物料 + 组织）
KEY_SCHEMA_CODE = 'CP_CONSIGN_KEY'
KEY_SCHEMA_NAME = '供应商寄售价键'
KEY_SCHEMA_FIELDS = ['supplier_party_id', 'item_id', 'org_id']
RATE_TYPE_CODE = 'CP_CONSIGN_PRICE'
RATE_TYPE_NAME = '供应商寄售价'
RATE_TABLE_CODE = 'CP_CONSIGN_2026'
RATE_TABLE_NAME = '供应商寄售价目表'
RATE_TABLE_CURRENCY = 'CNY'

RULE = (
    'consignment_settlement_line_to_vendor_invoice_line',
    'consignment_settlement_line',
    'vendor_invoice_line',
    'qty',
    'qty',
    'ap_match',
)

#: (code, name, action)
PERMISSIONS = (
    ('consignment_consumption:confirm', '寄售消耗确认', 'confirm'),
    ('consignment_consumption:reverse', '寄售消耗红冲', 'reverse'),
    ('consignment_settlement:issue', '寄售结算发布', 'issue'),
    ('consignment_settlement:close', '寄售结算关闭', 'close'),
    ('consignment_settlement:reverse', '寄售结算红冲', 'reverse'),
)


# ── helpers ─────────────────────────────────────────────────────────
def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    from meta.migrations import _migration_schema as _ms
    return _ms.has_table(conn, name)


def _columns(conn: sqlite3.Connection, table: str) -> set:
    from meta.migrations import _migration_schema as _ms
    if not _ms.has_table(conn, table):
        return set()
    return set(_ms.table_columns(conn, table))


def _type_id(conn, scope_bo, code):
    row = conn.execute(
        "SELECT id FROM %s WHERE scope_bo=? AND level='header' AND code=?"
        % TYPES_TABLE, (scope_bo, code)).fetchone()
    return row[0] if row else None


def _line_type_id(conn, scope_bo, code):
    row = conn.execute(
        "SELECT id FROM %s WHERE scope_bo=? AND level='line' AND code=?"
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


def _do_vendor_invoice_line(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, VIL_TABLE):
        print('  - [SKIP] 表 %s 不存在' % VIL_TABLE)
        return
    if 'consignment_settlement_line_id' not in _columns(conn, VIL_TABLE):
        conn.execute(
            'ALTER TABLE %s ADD COLUMN consignment_settlement_line_id INTEGER'
            % VIL_TABLE)
        print('  + [COLUMN] vendor_invoice_lines.consignment_settlement_line_id')
    for ddl in VIL_INDEX_DDL:
        conn.execute(ddl)


def _do_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TYPES_TABLE):
        print('  - [SKIP] 表 %s 不存在' % TYPES_TABLE)
        return
    for scope_bo, code, name, category, line_code, desc in HEADER_TYPES:
        type_id = _type_id(conn, scope_bo, code)
        if type_id:
            conn.execute(
                'UPDATE %s SET name=?, document_category=?, status=?, '
                'description=? WHERE id=?' % TYPES_TABLE,
                (name, category, 'active', desc, type_id))
            print('  - [SKIP] 类型 %s/%s 已存在（id=%s）'
                  % (scope_bo, code, type_id))
        else:
            conn.execute(
                'INSERT INTO %s (code, name, scope_bo, level, document_category, '
                ' status, description, created_at) '
                "VALUES (?, ?, ?, 'header', ?, 'active', ?, datetime('now'))"
                % TYPES_TABLE,
                (code, name, scope_bo, category, desc))
            type_id = _type_id(conn, scope_bo, code)
            print('  + [NEW] 类型 %s/%s（id=%s）' % (scope_bo, code, type_id))
        if line_code:
            line_type_id = _line_type_id(conn, scope_bo, line_code)
            if line_type_id and type_id:
                conn.execute(
                    'UPDATE %s SET default_type_id=? WHERE id=?' % TYPES_TABLE,
                    (line_type_id, type_id))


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


def _do_txn_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TXN_TYPE_TABLE):
        print('  - [SKIP] 表 %s 不存在' % TXN_TYPE_TABLE)
        return
    for code, name, category, direction, affects, order, desc in TXN_TYPES:
        if conn.execute('SELECT 1 FROM %s WHERE code=?' % TXN_TYPE_TABLE,
                        (code,)).fetchone():
            print('  - [SKIP] 移动类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, category, direction, affects_on_hand, '
            ' status, sort_order, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % TXN_TYPE_TABLE,
            (code, name, category, direction, affects, order, desc))
        print('  + [NEW] 移动类型 %s' % code)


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


def _do_pricing(conn: sqlite3.Connection) -> None:
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    if _table_exists(conn, 'key_schemas'):
        import json
        row = conn.execute('SELECT id, key_fields FROM key_schemas WHERE code=?',
                           (KEY_SCHEMA_CODE,)).fetchone()
        if row:
            conn.execute(
                'UPDATE key_schemas SET name=?, key_fields=?, description=?, '
                'updated_at=? WHERE id=?',
                (KEY_SCHEMA_NAME, json.dumps(KEY_SCHEMA_FIELDS),
                 '按供应商 + 物料 + 组织匹配寄售协议价', now, row[0]))
            print('  - [SKIP] key_schema %s 已存在（刷新）' % KEY_SCHEMA_CODE)
        else:
            conn.execute(
                'INSERT INTO key_schemas (code, name, key_fields, description, '
                ' created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
                (KEY_SCHEMA_CODE, KEY_SCHEMA_NAME,
                 json.dumps(KEY_SCHEMA_FIELDS), '按供应商 + 物料 + 组织匹配寄售协议价',
                 now, now))
            print('  + [NEW] key_schema %s' % KEY_SCHEMA_CODE)

    if _table_exists(conn, 'rate_types'):
        row = conn.execute('SELECT id FROM rate_types WHERE code=?',
                           (RATE_TYPE_CODE,)).fetchone()
        if row:
            print('  - [SKIP] rate_type %s 已存在' % RATE_TYPE_CODE)
        else:
            key_schema_id = None
            if _table_exists(conn, 'key_schemas'):
                r = conn.execute('SELECT id FROM key_schemas WHERE code=?',
                                 (KEY_SCHEMA_CODE,)).fetchone()
                key_schema_id = r[0] if r else None
            conn.execute(
                'INSERT INTO rate_types '
                '(code, name, rate_class, calc_type, rate_source, sign, rounding, '
                ' numeric_field, display_scale, exclusion_group_id, manual_allowed, '
                ' mandatory, statistical, lookup_sequence_id, description, '
                ' created_at, updated_at) '
                "VALUES (?, ?, 'price', 'fixed', 'rate_record', '+', 'round', "
                " 'unit_price', '2', NULL, 1, 0, 0, ?, ?, ?, ?)",
                (RATE_TYPE_CODE, RATE_TYPE_NAME, key_schema_id,
                 '供应商寄售协议价：取价目行单价，消耗时点快照，结算不重算',
                 now, now))
            print('  + [NEW] rate_type %s' % RATE_TYPE_CODE)

    if _table_exists(conn, 'rate_tables'):
        row = conn.execute('SELECT id FROM rate_tables WHERE code=?',
                           (RATE_TABLE_CODE,)).fetchone()
        if row:
            print('  - [SKIP] rate_table %s 已存在' % RATE_TABLE_CODE)
        else:
            conn.execute(
                'INSERT INTO rate_tables '
                '(code, name, type, currency, owner_org_id, status, description, '
                ' created_at, updated_at) '
                "VALUES (?, ?, 'standard', ?, NULL, 'approved', ?, ?, ?)",
                (RATE_TABLE_CODE, RATE_TABLE_NAME, RATE_TABLE_CURRENCY,
                 '供应商寄售协议价目表（全局共享；价目行按 key_schema 匹配）',
                 now, now))
            print('  + [NEW] rate_table %s' % RATE_TABLE_CODE)


def _do_rule(conn: sqlite3.Connection) -> None:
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
    print('  - [UPSERT] doc_flow_rule %s（pool=%s）' % (rule_id, pool))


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


def migrate_conn(conn) -> bool:
    print('[v323] 开始: 供应商寄售核心对象与元数据')
    try:
        _do_tables(conn)
        _do_vendor_invoice_line(conn)
        _do_types(conn)
        _do_sequences(conn)
        _do_bindings(conn)
        _do_txn_types(conn)
        _do_params(conn)
        _do_pricing(conn)
        _do_rule(conn)
        _do_permissions(conn)
        conn.commit()
        print('[v323] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v323] 失败: %s' % exc)
        raise


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v323] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        try:
            return migrate_conn(conn)
        except Exception:
            return False
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    for name, _ in TABLE_DDL:
        if not _table_exists(conn, name):
            print('[v323 verify] FAIL: 缺表 %s' % name)
            return False
    if _table_exists(conn, VIL_TABLE) and \
            'consignment_settlement_line_id' not in _columns(conn, VIL_TABLE):
        print('[v323 verify] FAIL: vendor_invoice_lines 缺寄售锚点列')
        return False
    if _table_exists(conn, TYPES_TABLE):
        if not _type_id(conn, 'purchase_order', 'PO_CONSIGN'):
            print('[v323 verify] FAIL: 缺 PO_CONSIGN 类型')
            return False
    if _table_exists(conn, SEQ_TABLE):
        for code in ('PO_CNS', 'CNS', 'CSL'):
            if not _sequence_id(conn, code):
                print('[v323 verify] FAIL: 缺序列 %s' % code)
                return False
    print('[v323 verify] PASS')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v323 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        if _table_exists(conn, VIL_TABLE):
            conn.execute('DROP INDEX IF EXISTS '
                         'uidx_vendor_invoice_line_consignment_settlement')
        for name, _ in reversed(TABLE_DDL):
            conn.execute('DROP TABLE IF EXISTS %s' % name)
        if _table_exists(conn, TYPES_TABLE):
            conn.execute(
                "DELETE FROM %s WHERE code IN ('PO_CONSIGN','CNS_STD','CSL_STD')"
                % TYPES_TABLE)
        if _table_exists(conn, SEQ_TABLE):
            conn.execute(
                "DELETE FROM %s WHERE code IN ('PO_CNS','CNS','CSL')" % SEQ_TABLE)
        if _table_exists(conn, PARAM_TABLE):
            conn.execute(
                "DELETE FROM %s WHERE code LIKE 'inventory.consignment_%%'"
                % PARAM_TABLE)
        if _table_exists(conn, RULE_TABLE):
            conn.execute('DELETE FROM %s WHERE rule_id = ?' % RULE_TABLE,
                         (RULE[0],))
        if _table_exists(conn, PERM_TABLE):
            for code, _, _ in PERMISSIONS:
                conn.execute('DELETE FROM %s WHERE code=?' % PERM_TABLE, (code,))
        conn.commit()
        print('[v323 rollback] 已删除寄售对象与种子')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v323 rollback] 失败: %s' % exc)
        return False


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()
