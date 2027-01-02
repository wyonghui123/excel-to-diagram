# ALLOW_RAW_SQL: 本文件用裸 SQL 构造迁移前的最小存量库并断言种子结果
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：v296~v344 迁移合并测试直连 SQLite 临时库，PG 下模块级 skip
"""迁移 v296~v299 / v328 / v329 / v344 合并测试。

覆盖:
  · v296 销售报价：建表 / 索引 / verify / 回滚
  · v298 销售报价种子：编号序列 / 头行类型 / 绑定 / 权限 / 菜单 / 定价兜底 / 幂等
  · v297 报价转订单：转化表 / 回链列 / 唯一约束 / 回滚
  · v299 销售报价控制参数：5 个参数 / verify / 幂等 / 回滚
  · v328 客户寄售：3 表 / 5 类型 / 序列绑定 / 参数 / 权限 / doc_flow
  · v329 销售发票行来源放行寄售消耗：CHECK 扩列 / 数据与索引保留 / 幂等
  · v344a/v344 质量检验：items 列 / 枚举 / 编号 / 头类型 / 参数 / 权限 / 菜单
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: v296~v344 迁移合并测试直连 SQLite 临时库，PG 下模块级 skip'),
]

from meta.migrations import v296__sales_quotation as v296
from meta.migrations import v297__sales_quotation_conversion as v297
from meta.migrations import v298__sales_quotation_seed as v298
from meta.migrations import v299__sales_quotation_control_params as v299
from meta.migrations import v328__customer_consignment_core as migration
from meta.migrations import v329__customer_invoice_line_source_consignment as v329
from meta.migrations import v344__quality_inspection_seed as v344
from meta.migrations import v344a__items_inspection_required as v344a
from meta.tests.factories._customer_invoice_helpers import build_file
from meta.tests.shared.schema_subset import create_tables


# ── v296 / v298 / v297 / v299 销售报价单 ──────────────────────────────────

_MENU_COLUMNS = (
    ('page_type', 'VARCHAR(32)'),
    ('object_types', 'TEXT'),
    ('primary_object_type', 'VARCHAR(64)'),
    ('bo_bindings', 'TEXT'),
    ('required_permissions', 'TEXT'),
    ('icon', 'VARCHAR(64)'),
    ('color', 'VARCHAR(32)'),
    ('description', 'TEXT'),
    ('is_active', 'INTEGER DEFAULT 1'),
    ('show_in_sidebar', 'INTEGER DEFAULT 1'),
    ('auto_generated', 'INTEGER DEFAULT 0'),
)

_EXTRA_DDL = """
CREATE TABLE IF NOT EXISTS pricing_determinations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) UNIQUE,
    name VARCHAR(200),
    sales_org_id INTEGER,
    order_type_id INTEGER,
    rate_table_id INTEGER,
    calc_procedure_id INTEGER,
    lookup_sequence_id INTEGER,
    currency VARCHAR(8),
    seq INTEGER DEFAULT 999,
    valid_from VARCHAR(32),
    valid_to VARCHAR(32),
    status VARCHAR(16) DEFAULT 'active',
    description TEXT,
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(128) UNIQUE,
    name VARCHAR(200),
    domain VARCHAR(32),
    value_type VARCHAR(16),
    target_bo VARCHAR(64),
    default_value TEXT,
    status VARCHAR(16) DEFAULT 'active',
    description TEXT,
    created_at DATETIME
);
"""


def _db(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_file(path)
    for name, ddl in _MENU_COLUMNS:
        conn.execute('ALTER TABLE menus ADD COLUMN %s %s' % (name, ddl))
    conn.executescript(_EXTRA_DDL)
    conn.execute(
        "INSERT INTO permissions (code, name, resource_type, action) "
        "VALUES ('sales_order:create', '新建订单', 'sales_order', 'create')")
    conn.execute(
        'INSERT INTO pricing_determinations (code, name, calc_procedure_id, '
        "lookup_sequence_id, seq, valid_from, status) "
        "VALUES ('PD_STD', '标准定价', 11, 22, 10, '2000-01-01', 'active')")
    conn.commit()
    conn.close()
    return path


def _rows(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, list(params)).fetchall()
    finally:
        conn.close()


def _type(path, code, level):
    rows = _rows(
        path,
        'SELECT id, document_category, document_role, line_category, '
        'delivery_relevant, is_default, number_sequence_id, default_type_id '
        'FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
        [v298.SCOPE_BO, level, code])
    return rows[0] if rows else None


def test_v296_creates_tables_and_rollback(tmp_path):
    path = _db(tmp_path)

    assert v296.migrate(path) is True
    assert v296.verify(path) is True

    tables = {r[0] for r in _rows(
        path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {'sales_quotations', 'sales_quotation_lines'} <= tables
    indexes = {r[0] for r in _rows(
        path, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert 'uidx_sales_quotation_no' in indexes
    assert 'uidx_sales_quotation_revised_from' in indexes
    assert 'uidx_sales_quotation_line_no' in indexes

    assert v296.rollback(path) is True
    tables = {r[0] for r in _rows(
        path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'sales_quotations' not in tables
    assert 'sales_quotation_lines' not in tables


def test_v298_seeds_and_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v296.migrate(path) is True

    assert v298.migrate(path) is True
    assert v298.verify(path) is True
    # 二次执行不报错、不新增
    assert v298.migrate(path) is True
    assert v298.verify(path) is True

    assert _rows(path, 'SELECT COUNT(*) FROM type_definitions '
                       'WHERE scope_bo=?', [v298.SCOPE_BO])[0][0] == 6
    std = _type(path, 'SQ_STD', 'header')
    svc = _type(path, 'SQ_SVC', 'header')
    assert std[1] == 'standard' and std[2] == 'quotation'
    assert std[5] == 1  # is_default
    assert svc[5] == 0
    assert std[6] and svc[6]  # 编号序列已绑定
    assert std[7] == _type(path, 'SQL_STD', 'line')[0]
    assert svc[7] == _type(path, 'SQL_SVC', 'line')[0]
    assert _type(path, 'SQL_TXT', 'line')[3] == 'text'

    seq = _rows(path, 'SELECT code, pattern, date_field FROM number_sequences '
                      'WHERE code=?', [v298.NUMBER_SEQUENCE[0]])
    assert seq == [('SQ', 'SQ-{DATE:yyyymm}-{SEQ:5}', 'quote_date')]

    perms = {r[0] for r in _rows(
        path, 'SELECT code FROM permissions WHERE resource_type=?',
        [v298.SCOPE_BO])}
    assert perms == {'sales_quotation:%s' % a for a in
                     ('create', 'read', 'update', 'delete')}

    menu = _rows(path, 'SELECT menu_path, sort_order, is_active FROM menus '
                       'WHERE menu_code=?', [v298.MENU['menu_code']])
    assert menu == [('/sales-quotations', 3, 1)]

    pd = _rows(
        path, 'SELECT code, order_type_id, calc_procedure_id, '
        'lookup_sequence_id, seq FROM pricing_determinations '
        "WHERE code IN ('PD_SQ_STD', 'PD_SQ_SVC') ORDER BY code")
    assert [r[0] for r in pd] == ['PD_SQ_STD', 'PD_SQ_SVC']
    assert (pd[0][2], pd[0][3], pd[0][4]) == (11, 22, v298.DETERMINATION_SEQ)
    assert pd[0][1] == std[0] and pd[1][1] == svc[0]


def test_v297_conversion_table_and_backlinks(tmp_path):
    path = _db(tmp_path)
    assert v296.migrate(path) is True
    assert v298.migrate(path) is True

    assert v297.migrate(path) is True
    assert v297.verify(path) is True
    # 幂等
    assert v297.migrate(path) is True
    assert v297.verify(path) is True

    columns = {r[1] for r in _rows(
        path, 'PRAGMA table_info(sales_orders)')}
    assert 'quote_id' in columns
    columns = {r[1] for r in _rows(
        path, 'PRAGMA table_info(sales_order_lines)')}
    assert 'quote_line_id' in columns

    indexes = {r[0] for r in _rows(
        path, "SELECT name FROM sqlite_master WHERE type='index'")}
    assert {'uidx_sales_quotation_conversion_order',
            'idx_sales_quotation_conversion_quote',
            'idx_sales_order_quote',
            'idx_sales_order_line_quote'} <= indexes

    # order_id 唯一：同一订单不能有两条转化记录
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'INSERT INTO sales_quotation_conversions (quote_id, order_id, '
            "price_mode, converted_at) VALUES (1, 1, 'carry', "
            "'2026-11-17 10:00:00')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO sales_quotation_conversions (quote_id, order_id, '
                "price_mode, converted_at) VALUES (2, 1, 'carry', "
                "'2026-11-17 10:05:00')")
    finally:
        conn.close()

    assert v297.rollback(path) is True
    tables = {r[0] for r in _rows(
        path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'sales_quotation_conversions' not in tables
    # 回链列保留 stub（禁止 DROP COLUMN）
    columns = {r[1] for r in _rows(
        path, 'PRAGMA table_info(sales_orders)')}
    assert 'quote_id' in columns


def test_v299_seeds_params_idempotent_and_rollback(tmp_path):
    path = _db(tmp_path)

    assert v299.migrate(path) is True
    assert v299.verify(path) is True
    assert v299.migrate(path) is True
    assert v299.verify(path) is True

    rows = _rows(
        path, 'SELECT code, value_type, default_value FROM '
        "control_parameter_defs WHERE target_bo=? ORDER BY code",
        [v299.SCOPE_BO])
    assert [r[0] for r in rows] == sorted(v299.PARAM_CODES)
    assert dict((r[0], r[2]) for r in rows)[
        'quote_default_validity_days'] == '30'
    assert dict((r[0], r[2]) for r in rows)[
        'quote_conversion_qty_tolerance'] == '100'

    assert v299.rollback(path) is True
    assert _rows(path, 'SELECT COUNT(*) FROM control_parameter_defs '
                       'WHERE target_bo=?', [v299.SCOPE_BO])[0][0] == 0


# ── v328 客户寄售核心 ────────────────────────────────────────────────────

TYPE_SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    document_role TEXT,
    default_type_id INTEGER,
    number_sequence_id INTEGER,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
"""

OTHER_SCHEMA = """
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT 'sales',
    value_type TEXT NOT NULL DEFAULT 'string',
    target_bo TEXT,
    default_value TEXT,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
"""


def _v328_make_db(tmp_path, type_schema=None):
    db = tmp_path / 'customer_consignment.db'
    conn = sqlite3.connect(str(db))
    conn.executescript((type_schema or TYPE_SCHEMA) + OTHER_SCHEMA)
    conn.commit()
    conn.close()
    return db


def _v328_snapshot(db):
    conn = sqlite3.connect(str(db))
    try:
        def count(sql):
            return conn.execute(sql).fetchone()[0]
        return {
            'tables': count(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name LIKE 'customer_consignment%'"),
            'types': count('SELECT COUNT(*) FROM type_definitions'),
            'seqs': count('SELECT COUNT(*) FROM number_sequences'),
            'bindings': count(
                'SELECT COUNT(*) FROM type_definitions '
                'WHERE number_sequence_id IS NOT NULL'),
            'params': count(
                'SELECT COUNT(*) FROM control_parameter_defs '
                "WHERE code = 'inventory.customer_consignment_price_source'"),
            'perms': count('SELECT COUNT(*) FROM permissions'),
        }
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    db = _v328_make_db(tmp_path)
    assert migration.migrate(db) is True
    first = _v328_snapshot(db)
    assert migration.migrate(db) is True
    second = _v328_snapshot(db)

    assert first == second
    assert first['tables'] == 3
    assert first['types'] == 5
    assert first['seqs'] == 1
    assert first['bindings'] == 1
    assert first['params'] == 1
    assert first['perms'] == 2
    assert migration.verify(db) is True


def test_tables_have_tenant_id(tmp_path):
    db = _v328_make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        for table in ('customer_consignment_sites',
                      'customer_consignment_consumptions',
                      'customer_consignment_consumption_lines'):
            cols = {row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table)}
            assert 'tenant_id' in cols, '%s 缺 tenant_id' % table
    finally:
        conn.close()


def test_type_seeds_and_document_role(tmp_path):
    db = _v328_make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        rows = {
            row[0]: row[1:]
            for row in conn.execute(
                'SELECT code, scope_bo, document_category, document_role '
                'FROM type_definitions')
        }
    finally:
        conn.close()
    assert rows['TO_CONSIGN_FILL'] == (
        'transfer_order', 'consignment', 'consignment_fill')
    assert rows['TO_CONSIGN_PICKUP'] == (
        'transfer_order', 'consignment', 'consignment_pickup')
    assert rows['TRS_CONSIGN'] == (
        'transfer_shipment', 'consignment', 'consignment_transfer')
    assert rows['CCC_STD'] == (
        'customer_consignment_consumption', 'standard', 'consumption')
    assert rows['RS_CONSIGN'] == (
        'return_shipment', 'return', 'consignment_return')


def test_sequence_param_permission_and_binding(tmp_path):
    db = _v328_make_db(tmp_path)
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        seq = conn.execute(
            "SELECT pattern, date_field FROM number_sequences "
            "WHERE code = 'CCC'").fetchone()
        binding = conn.execute(
            "SELECT s.code FROM type_definitions t "
            "JOIN number_sequences s ON s.id = t.number_sequence_id "
            "WHERE t.code = 'CCC_STD'").fetchone()
        param = conn.execute(
            "SELECT default_value FROM control_parameter_defs "
            "WHERE code = 'inventory.customer_consignment_price_source'"
        ).fetchone()
        perms = {row[0] for row in conn.execute(
            "SELECT code FROM permissions "
            "WHERE code LIKE 'customer_consignment_consumption:%'")}
    finally:
        conn.close()
    assert seq == ('CCC-{DATE:yyyymm}-{SEQ:6}', 'consumption_date')
    assert binding == ('CCC',)
    assert param == ('rate_record,price_list',)
    assert perms == {
        'customer_consignment_consumption:confirm',
        'customer_consignment_consumption:reverse',
    }


def test_doc_flow_rule_upsert(tmp_path):
    """存在 doc_flow_rule 表时播种消耗行 → 发票行规则；重复执行保持幂等。"""
    from meta.migrations.v214__doc_flow_shipment_issue_rule import RULE_TABLE_DDL
    db = _v328_make_db(tmp_path)
    conn = sqlite3.connect(str(db))
    conn.executescript(RULE_TABLE_DDL)
    conn.commit()
    conn.close()

    assert migration.migrate(db) is True
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        rows = conn.execute(
            'SELECT source_bo, target_bo, source_qty_field, target_qty_field, '
            'pool, status FROM doc_flow_rule WHERE rule_id = ?',
            (migration.RULE[0],)).fetchall()
        count = conn.execute(
            'SELECT COUNT(*) FROM doc_flow_rule WHERE rule_id = ?',
            (migration.RULE[0],)).fetchone()[0]
    finally:
        conn.close()
    assert count == 1
    assert rows[0] == (
        'customer_consignment_consumption_line', 'customer_invoice_line',
        'qty', 'qty', 'billing', 'active')
    assert migration.verify(db) is True


def test_migrate_without_document_role_column(tmp_path):
    """type_definitions 无 document_role 列时只写其余列，不 ALTER 核心表。"""
    legacy_type_schema = """
    CREATE TABLE type_definitions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL,
        name TEXT,
        scope_bo TEXT,
        level TEXT,
        document_category TEXT,
        default_type_id INTEGER,
        number_sequence_id INTEGER,
        status TEXT DEFAULT 'active',
        description TEXT,
        created_at TEXT,
        tenant_id INTEGER DEFAULT 1
    );
    """
    db = _v328_make_db(tmp_path, type_schema=legacy_type_schema)
    assert migration.migrate(db) is True
    assert migration.migrate(db) is True
    conn = sqlite3.connect(str(db))
    try:
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(type_definitions)')}
        count = conn.execute('SELECT COUNT(*) FROM type_definitions').fetchone()[0]
    finally:
        conn.close()
    assert 'document_role' not in cols
    assert count == 5
    assert migration.verify(db) is True


# ── v329 销售发票行来源放行寄售消耗 ──────────────────────────────────────

LEGACY_DDL = """
CREATE TABLE IF NOT EXISTS customer_invoice_lines (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    line_type_id INTEGER NOT NULL,
    source_doc_type VARCHAR(32) NOT NULL CHECK (source_doc_type IN (
        'shipment', 'sales_order', 'manual', 'billing_schedule',
        'service_confirmation', 'return_shipment')),
    source_doc_id INTEGER,
    source_line_id INTEGER,
    shipment_line_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    description VARCHAR(512) NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    billing_basis VARCHAR(16) NOT NULL DEFAULT 'quantity'
        CHECK (billing_basis IN ('quantity', 'percent', 'amount')),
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
    price_source VARCHAR(16) NOT NULL DEFAULT 'order'
        CHECK (price_source IN ('order', 'pricing', 'manual')),
    order_unit_price REAL,
    price_change_reason VARCHAR(256),
    price_change_approved_by VARCHAR(64),
    price_diff_amount REAL DEFAULT 0,
    header_discount_amount REAL NOT NULL DEFAULT 0,
    header_surcharge_amount REAL NOT NULL DEFAULT 0,
    calc_result_id INTEGER,
    source_rate_record_id INTEGER,
    price_trace TEXT,
    price_override_reason_code VARCHAR(64)
        CHECK (price_override_reason_code IN (
            'promotion', 'contract', 'compensation', 'freight_adjust', 'other')),
    original_invoice_line_id INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    CHECK (
        (shipment_line_id IS NULL OR schedule_id IS NULL)
        AND (source_doc_type <> 'shipment' OR shipment_line_id IS NOT NULL)
        AND (source_doc_type <> 'billing_schedule' OR schedule_id IS NOT NULL)
        AND (source_doc_type IN ('shipment', 'billing_schedule')
             OR (shipment_line_id IS NULL AND schedule_id IS NULL))
    ),
    FOREIGN KEY (invoice_id) REFERENCES customer_invoices(id),
    FOREIGN KEY (shipment_line_id) REFERENCES shipment_lines(id),
    FOREIGN KEY (schedule_id) REFERENCES sales_order_schedules(id),
    FOREIGN KEY (order_line_id) REFERENCES sales_order_lines(id)
)
"""

INDEX_DDL = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_line_no '
    'ON customer_invoice_lines(tenant_id, invoice_id, line_no)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_shipment '
    'ON customer_invoice_lines(shipment_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_schedule '
    'ON customer_invoice_lines(schedule_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_line_order '
    'ON customer_invoice_lines(order_line_id)',
    'CREATE INDEX IF NOT EXISTS idx_customer_invoice_lines_tenant '
    'ON customer_invoice_lines(tenant_id)',
)

_LEGACY_ROWS = (
    (1, 1, 1, 1, 'shipment', 100, 1, 1, None, None, 900, '发货行',
     3, 2.0, 10.0, 2.0, 1, 0.13, 0.26, 2.26),
    (1, 2, 1, 1, 'return_shipment', 200, 2, None, None, None, 900, '退货行',
     3, 1.0, 10.0, 1.0, 1, 0.13, 0.13, 1.13),
)


def _legacy_db(path):
    conn = sqlite3.connect(str(path))
    conn.execute(LEGACY_DDL)
    for ddl in INDEX_DDL:
        conn.execute(ddl)
    for row in _LEGACY_ROWS:
        conn.execute(
            'INSERT INTO customer_invoice_lines '
            '(tenant_id, invoice_id, line_no, line_type_id, source_doc_type, '
            ' source_doc_id, source_line_id, shipment_line_id, schedule_id, '
            ' order_line_id, item_id, description, uom_id, qty, unit_price, '
            ' net_amount, tax_code_id, tax_rate_percent, tax_amount, '
            ' gross_amount) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            row)
    conn.commit()
    conn.close()


def _values(path):
    conn = sqlite3.connect(str(path))
    try:
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='customer_invoice_lines'").fetchone()[0]
        return v329._column_check(sql)
    finally:
        conn.close()


def test_migration_expands_check_and_keeps_data(tmp_path):
    path = tmp_path / 'legacy.db'
    _legacy_db(path)

    assert v329.migrate(path) is True

    values = _values(path)
    for expected in v329.SOURCE_VALUES:
        assert expected in values
    assert 'consignment_consumption' in values

    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(
            'SELECT tenant_id, invoice_id, line_no, source_doc_type, '
            'shipment_line_id, description FROM customer_invoice_lines '
            'ORDER BY line_no').fetchall()
        assert rows == [
            (1, 1, 1, 'shipment', 1, '发货行'),
            (1, 2, 1, 'return_shipment', None, '退货行'),
        ]
        conn.execute(
            'INSERT INTO customer_invoice_lines '
            '(tenant_id, invoice_id, line_no, line_type_id, source_doc_type, '
            ' item_id, description, uom_id, qty, unit_price, tax_code_id, '
            ' tax_rate_percent) VALUES '
            "(1, 3, 1, 1, 'consignment_consumption', 900, '寄售消耗', 3, 1, 10, "
            '1, 0.13)')
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM customer_invoice_lines').fetchone()[0] == 3
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='customer_invoice_lines'")}
        assert {name for name in v329.EXPECTED_INDEXES} <= indexes
        fks = conn.execute(
            'PRAGMA foreign_key_list(customer_invoice_lines)').fetchall()
        assert len(fks) == 4
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(customer_invoice_lines)')}
        assert 'header_discount_amount' in columns
        assert 'original_invoice_line_id' in columns
    finally:
        conn.close()

    assert v329.verify(path) is True


def test_migration_is_idempotent(tmp_path):
    path = tmp_path / 'legacy.db'
    _legacy_db(path)

    assert v329.migrate(path) is True
    after_first = _values(path)
    assert v329.migrate(path) is True
    assert _values(path) == after_first
    assert v329.verify(path) is True


def test_verify_rejects_missing_table(tmp_path):
    path = tmp_path / 'empty.db'
    sqlite3.connect(str(path)).close()
    assert v329.verify(path) is False


def test_expanded_ddl_is_stable():
    """重复展开不产生重复枚举值。"""
    once = v329._expanded_ddl(LEGACY_DDL)
    twice = v329._expanded_ddl(once)
    assert once == twice
    assert once.count("'consignment_consumption'") == 1


# ── v344a / v344 质量检验 ────────────────────────────────────────────────

TABLES = (
    'items',
    'enum_types',
    'enum_values',
    'number_sequences',
    'type_definitions',
    'permissions',
    'control_parameter_defs',
    'control_parameter_values',
    'case_types',
    'menus',
)


def _v344_make_db(path):
    conn = sqlite3.connect(str(path))
    try:
        create_tables(conn, TABLES)
        conn.commit()
    finally:
        conn.close()


def _v344_count(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
    finally:
        conn.close()


def _v344_columns(path, table):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % table).fetchall()}
    finally:
        conn.close()


def test_items_column_is_additive_and_idempotent(tmp_path):
    path = tmp_path / 'quality.db'
    _v344_make_db(path)

    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "INSERT INTO items (id, code, name, item_type, item_group_id, base_uom) "
            "VALUES (1, 'IT-1', '既有物料', 'goods', 1, 1)")
        conn.commit()
    finally:
        conn.close()

    assert v344a.migrate(path) is True
    assert 'inspection_required' in _v344_columns(path, 'items')
    assert v344a.migrate(path) is True
    assert v344a.verify(path) is True

    conn = sqlite3.connect(str(path))
    try:
        value = conn.execute(
            'SELECT inspection_required FROM items WHERE id=1').fetchone()[0]
        assert value == 0
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='items'")}
        assert 'idx_items_inspection_required' in indexes
    finally:
        conn.close()


def test_seed_is_idempotent_and_complete(tmp_path):
    path = tmp_path / 'quality.db'
    _v344_make_db(path)
    assert v344a.migrate(path) is True

    assert v344.migrate(path) is True
    first = {table: _v344_count(path, table) for table in (
        'enum_types', 'enum_values', 'number_sequences', 'type_definitions',
        'permissions', 'control_parameter_defs', 'control_parameter_values',
        'case_types', 'menus')}

    assert v344.migrate(path) is True
    second = {table: _v344_count(path, table) for table in first}
    assert second == first

    assert first['enum_types'] == 2
    assert first['enum_values'] == 6
    assert first['number_sequences'] == 2
    assert first['type_definitions'] == 2
    assert first['permissions'] == 9
    assert first['control_parameter_defs'] == 2
    assert first['control_parameter_values'] == 2
    assert first['case_types'] == 1
    assert first['menus'] == 3
    assert v344.verify(path) is True


def test_seed_rows_match_spec(tmp_path):
    path = tmp_path / 'quality.db'
    _v344_make_db(path)
    assert v344a.migrate(path) is True
    assert v344.migrate(path) is True

    conn = sqlite3.connect(str(path))
    try:
        params = dict(conn.execute(
            'SELECT code, enum_type_id FROM control_parameter_defs').fetchall())
        assert params == {
            'quality.inspection.mode': 'quality_inspection_mode',
            'quality.inspection.no_plan_policy': 'quality_no_plan_policy',
        }
        defaults = dict(conn.execute(
            'SELECT d.code, v.value FROM control_parameter_values v '
            'JOIN control_parameter_defs d ON d.id = v.control_parameter_id'
        ).fetchall())
        assert defaults == {
            'quality.inspection.mode': 'inherit',
            'quality.inspection.no_plan_policy': 'block',
        }
        header_types = dict(conn.execute(
            'SELECT code, number_sequence_id FROM type_definitions '
            "WHERE scope_bo='quality_inspection'").fetchall())
        assert set(header_types) == {'QPL_STD', 'QIN_STD'}
        assert all(v is not None for v in header_types.values())
        paths = {row[0] for row in conn.execute('SELECT menu_path FROM menus')}
        assert paths == {'/quality/characteristics', '/quality/inspection-plans',
                         '/quality/inspections'}
        assert conn.execute(
            "SELECT COUNT(*) FROM permissions WHERE code LIKE 'quality_%'"
        ).fetchone()[0] == 9
        assert conn.execute(
            "SELECT source_object_types FROM case_types WHERE code='QUALITY'"
        ).fetchone()[0].find('inspection') > 0
    finally:
        conn.close()


def test_verify_rejects_missing_schema(tmp_path):
    path = tmp_path / 'empty.db'
    sqlite3.connect(str(path)).close()
    assert v344.verify(path) is False