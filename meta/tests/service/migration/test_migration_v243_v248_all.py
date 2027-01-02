# ALLOW_RAW_SQL: 本文件含裸 SQL 构造迁移前后的类型 / 发票 / 发票行数据，守卫豁免
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：v243~v248 迁移合并测试直连 SQLite 临时库，PG 下模块级 skip
"""迁移 v243~v248 合并测试。

覆盖:
  · v243 单据身份元数据：列 / 回填 / SRV / 索引 / 权限 / 回滚
  · v244 价格与金额溯源：列 / 种子 / 回填 / 权限 / 菜单 / 回滚
  · v245 费用行类型：种子 / 权限 / 菜单 / 幂等 / 回滚
  · v248 服务确认开票：规则 / 索引 / 来源 CHECK 重建 / 回滚
"""
import sqlite3

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批228: v243~v248 迁移合并测试直连 SQLite 临时库，PG 下模块级 skip'),
]

from meta.migrations import v243__customer_invoice_document_role as v243
from meta.migrations import v244__customer_invoice_pricing_trace as v244
from meta.migrations import v245__customer_invoice_fee_line_types as v245
from meta.migrations import v248__service_confirmation_invoice as v248
from meta.tests.factories._customer_invoice_helpers import (
    build_file,
    doc_flow_rule,
    doc_flow_rule_count,
    index_names,
    permission_exists,
    permission_grant_set_codes,
    seed_permission_sets,
    table_columns,
    type_id,
)

V243_NEW_TYPE_COLUMNS = {name for name, _ddl in v243.NEW_TYPE_COLUMNS}
V243_NEW_HEADER_COLUMNS = {name for name, _ddl in v243.NEW_HEADER_COLUMNS}


def _v243_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_file(path)
    seed_permission_sets(conn)
    conn.close()
    return path


def _v243_insert_invoice(path, invoice_no, type_code, category):
    conn = sqlite3.connect(str(path))
    conn.execute(
        'INSERT INTO customer_invoices '
        '(invoice_no, document_type_id, document_category, invoice_date, '
        ' customer_account_id, currency_id, org_id) '
        'VALUES (?, ?, ?, ?, 900, 1, 10)',
        [invoice_no, type_id(conn, type_code), category, '2026-11-09'])
    conn.commit()
    conn.close()


def _insert_type(path, code, scope_bo, category):
    conn = sqlite3.connect(str(path))
    conn.execute(
        'INSERT INTO type_definitions '
        '(code, name, scope_bo, level, document_category, status) '
        "VALUES (?, ?, ?, 'header', ?, 'active')",
        [code, code, scope_bo, category])
    conn.commit()
    conn.close()


def _v243_type_row(path, code, scope_bo='customer_invoice'):
    conn = sqlite3.connect(str(path))
    row = conn.execute(
        'SELECT id, name, document_role, direction, reversal_type_id, '
        'is_default, number_sequence_id FROM type_definitions '
        'WHERE scope_bo = ? AND level = ? AND code = ?',
        [scope_bo, 'header', code]).fetchone()
    conn.close()
    return row


def _type_exists(path, code, scope_bo='customer_invoice'):
    conn = sqlite3.connect(str(path))
    row = conn.execute(
        'SELECT id FROM type_definitions WHERE scope_bo = ? AND level = ? '
        'AND code = ?', [scope_bo, 'header', code]).fetchone()
    conn.close()
    return row is not None


def _header_direction(path, invoice_no):
    conn = sqlite3.connect(str(path))
    row = conn.execute(
        'SELECT direction FROM customer_invoices WHERE invoice_no = ?',
        [invoice_no]).fetchone()
    conn.close()
    return row[0]


def test_upgrade_adds_columns_and_invoice_type_roles(tmp_path):
    path = _v243_db_file(tmp_path)

    assert v243.migrate(path, skip_backup=True) is True
    assert v243.verify(path) is True

    assert V243_NEW_TYPE_COLUMNS <= table_columns(path, 'type_definitions')
    assert V243_NEW_HEADER_COLUMNS <= table_columns(path, 'customer_invoices')

    srv = _v243_type_row(path, 'SRV')
    assert srv is not None
    assert srv[0] == type_id(sqlite3.connect(str(path)), 'SRV')
    assert srv[2] == 'invoice'
    assert srv[3] == -1
    assert srv[5] == 0
    assert srv[6] is not None  # 已绑定 SRV 号段

    sinv = _v243_type_row(path, 'SINV')
    assert (sinv[2], sinv[3], sinv[5]) == ('invoice', 1, 1)
    assert sinv[4] == srv[0]

    scr = _v243_type_row(path, 'SCR')
    assert (scr[2], scr[3], scr[5]) == ('credit_memo', -1, 0)
    assert scr[1] == '销售贷项凭证'

    sdn = _v243_type_row(path, 'SDN')
    assert (sdn[2], sdn[3], sdn[5]) == ('debit_memo', 1, 1)

    assert 'uq_type_default_role' in index_names(path)

    assert permission_exists(path, v243.DEBIT_PERMISSION) is True
    assert permission_grant_set_codes(
        path, v243.DEBIT_PERMISSION) == {'admin', 'default'}


def test_upgrade_backfills_platform_header_types(tmp_path):
    path = _v243_db_file(tmp_path)
    _insert_type(path, 'RCV_RETURN', 'receipt', 'return')
    _insert_type(path, 'RCV_STD', 'receipt', 'standard')

    assert v243.migrate(path, skip_backup=True) is True
    assert v243.verify(path) is True

    assert _v243_type_row(path, 'RCV_RETURN', 'receipt')[2:4] == ('return', -1)
    assert _v243_type_row(path, 'RCV_STD', 'receipt')[2:4] == ('invoice', 1)


def test_upgrade_backfills_existing_invoice_direction(tmp_path):
    path = _v243_db_file(tmp_path)
    _v243_insert_invoice(path, 'SINV-0001', 'SINV', 'invoice')
    _v243_insert_invoice(path, 'SCR-0001', 'SCR', 'credit_memo')

    assert v243.migrate(path, skip_backup=True) is True
    assert v243.verify(path) is True

    assert _header_direction(path, 'SINV-0001') == 1
    assert _header_direction(path, 'SCR-0001') == -1


def test_v243_migrate_is_idempotent(tmp_path):
    path = _v243_db_file(tmp_path)

    assert v243.migrate(path, skip_backup=True) is True
    assert v243.migrate(path, skip_backup=True) is True

    assert v243.verify(path) is True
    conn = sqlite3.connect(str(path))
    count = conn.execute(
        "SELECT COUNT(*) FROM type_definitions "
        "WHERE scope_bo = 'customer_invoice' AND code = 'SRV'").fetchone()[0]
    seq = conn.execute(
        "SELECT COUNT(*) FROM number_sequences WHERE code = 'SRV'").fetchone()[0]
    conn.close()
    assert count == 1
    assert seq == 1


def test_verify_rejects_invalid_identity(tmp_path):
    path = _v243_db_file(tmp_path)
    assert v243.migrate(path, skip_backup=True) is True

    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE type_definitions SET direction = 1 "
        "WHERE scope_bo = 'customer_invoice' AND code = 'SCR'")
    conn.commit()
    conn.close()
    assert v243.verify(path) is False

    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE type_definitions SET direction = -1 "
        "WHERE scope_bo = 'customer_invoice' AND code = 'SCR'")
    conn.execute('PRAGMA foreign_keys = OFF')
    conn.execute(
        'INSERT INTO customer_invoices '
        '(invoice_no, document_type_id, document_category, invoice_date, '
        ' customer_account_id, currency_id, org_id, direction) '
        "VALUES ('BAD-1', 1, 'invoice', '2026-11-09', 900, 1, 10, 0)")
    conn.commit()
    conn.close()
    assert v243.verify(path) is False


def test_v243_rollback_removes_all(tmp_path):
    path = _v243_db_file(tmp_path)
    assert v243.migrate(path, skip_backup=True) is True

    assert v243.rollback(path) is True

    assert not (V243_NEW_TYPE_COLUMNS & table_columns(path, 'type_definitions'))
    assert not (V243_NEW_HEADER_COLUMNS & table_columns(path, 'customer_invoices'))
    assert 'uq_type_default_role' not in index_names(path)
    assert permission_exists(path, v243.DEBIT_PERMISSION) is False
    assert _type_exists(path, 'SRV') is False
    conn = sqlite3.connect(str(path))
    seq = conn.execute(
        "SELECT COUNT(*) FROM number_sequences WHERE code = 'SRV'").fetchone()[0]
    conn.close()
    assert seq == 0
    assert v243.verify(path) is False

    # 回滚幂等
    assert v243.rollback(path) is True


# ── v244 价格与金额溯源 ────────────────────────────────────────────────────

V244_NEW_LINE_COLUMNS = {name for name, _ddl in v244.NEW_LINE_COLUMNS}
V244_NEW_HEADER_COLUMNS = {name for name, _ddl in v244.NEW_HEADER_COLUMNS}
V244_NEW_RATE_RECORD_COLUMNS = {name for name, _ddl in v244.NEW_RATE_RECORD_COLUMNS}

V244_ENUM_VALUE_COUNT = sum(len(values) for _t, _n, _d, values in v244.ENUM_SEEDS)

#: 迁移依赖、但业务夹具不建的最小元数据表（真实库由早前迁移创建）
_V244_META_DDL = """
CREATE TABLE IF NOT EXISTS enum_types (
    id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(128),
    category VARCHAR(32),
    mutability VARCHAR(16),
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
);

CREATE TABLE IF NOT EXISTS enum_values (
    enum_type_id VARCHAR(64),
    code VARCHAR(64),
    name VARCHAR(128),
    name_en VARCHAR(128),
    sort_order INTEGER,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    created_at DATETIME
);

CREATE TABLE IF NOT EXISTS control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(64) UNIQUE,
    name VARCHAR(128),
    domain VARCHAR(32),
    value_type VARCHAR(16),
    enum_type_id VARCHAR(64),
    target_bo VARCHAR(64),
    default_value VARCHAR(128),
    status VARCHAR(16) DEFAULT 'active',
    description TEXT,
    created_at DATETIME
);

CREATE TABLE IF NOT EXISTS control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER,
    org_id INTEGER,
    document_type_id INTEGER,
    line_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER DEFAULT 0,
    value VARCHAR(128),
    status VARCHAR(16) DEFAULT 'active',
    created_at DATETIME
);

CREATE TABLE IF NOT EXISTS rate_records (
    id INTEGER PRIMARY KEY,
    code VARCHAR(64)
);
"""


def _strip_v244_columns(path):
    """移除夹具预置的 v244 列，让 migrate() 真正走 ALTER TABLE 分支。"""
    conn = sqlite3.connect(str(path))
    for table, columns in (('customer_invoice_lines', v244.NEW_LINE_COLUMNS),
                           ('customer_invoices', v244.NEW_HEADER_COLUMNS),
                           ('rate_records', v244.NEW_RATE_RECORD_COLUMNS)):
        existing = {row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table)}
        for name, _ddl in columns:
            if name in existing:
                conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
    conn.commit()
    conn.close()


def _v244_db_file(tmp_path, *, strip=True):
    path = tmp_path / 'app.db'
    conn = build_file(path)
    seed_permission_sets(conn)
    conn.executescript(_V244_META_DDL)
    conn.execute(
        'ALTER TABLE menus ADD COLUMN required_permissions TEXT')
    conn.execute('ALTER TABLE menus ADD COLUMN bo_bindings TEXT')
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, parent_menu, '
        'sort_order, required_permissions, bo_bindings) '
        "VALUES (?, ?, ?, NULL, 10, '[]', ?)",
        [v244.MENU_CODE, '销售发票', '/customer-invoice',
         '[{"bo": "customer_invoice", "include_actions": ["create"]}]'])
    conn.commit()
    conn.close()
    if strip:
        _strip_v244_columns(path)
    return path


def _v244_insert_invoice(path, invoice_no, invoice_date='2026-11-09'):
    conn = sqlite3.connect(str(path))
    conn.execute(
        'INSERT INTO customer_invoices '
        '(invoice_no, document_type_id, document_category, invoice_date, '
        ' customer_account_id, currency_id, org_id) '
        'VALUES (?, (SELECT id FROM type_definitions '
        "          WHERE scope_bo = 'customer_invoice' AND level = 'header' "
        "          AND code = 'SINV'), 'invoice', ?, 900, 1, 10)",
        [invoice_no, invoice_date])
    conn.commit()
    conn.close()


def _v244_count(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, list(params)).fetchone()[0]
    finally:
        conn.close()


def _header_row(path, invoice_no):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(
            'SELECT billing_pricing_mode, pricing_date, rounding_diff '
            'FROM customer_invoices WHERE invoice_no = ?',
            [invoice_no]).fetchone()
    finally:
        conn.close()


def test_upgrade_adds_columns_seeds_and_permissions(tmp_path):
    path = _v244_db_file(tmp_path)

    assert v244.migrate(path, skip_backup=True) is True
    assert v244.verify(path) is True

    assert V244_NEW_LINE_COLUMNS <= table_columns(path, 'customer_invoice_lines')
    assert V244_NEW_HEADER_COLUMNS <= table_columns(path, 'customer_invoices')
    assert V244_NEW_RATE_RECORD_COLUMNS <= table_columns(path, 'rate_records')

    assert _v244_count(path, 'SELECT COUNT(*) FROM enum_types '
                        'WHERE id IN (?, ?)',
                  [seed[0] for seed in v244.ENUM_SEEDS]) == len(v244.ENUM_SEEDS)
    assert _v244_count(path, 'SELECT COUNT(*) FROM enum_values') == V244_ENUM_VALUE_COUNT

    assert _v244_count(path, 'SELECT COUNT(*) FROM control_parameter_defs') == \
        len(v244.PARAM_DEFS)

    # 类型级取值：SINV / SCR / SDN / SRV 各一条，specificity_rank=1
    assert _v244_count(
        path,
        'SELECT COUNT(*) FROM control_parameter_values v '
        'JOIN control_parameter_defs d ON d.id = v.control_parameter_id '
        "WHERE d.code = 'billing_pricing_mode' AND v.specificity_rank = 1 "
        "AND v.value = 'copy_frozen_redetermine_tax'") == \
        len(v244.PRICING_MODE_TYPE_CODES)

    assert permission_exists(path, v244.OVERRIDE_PERMISSION) is True
    assert permission_grant_set_codes(
        path, v244.OVERRIDE_PERMISSION) == {'admin', 'default'}

    # 菜单：required_permissions 追加权限码、bo_bindings 追加动作
    conn = sqlite3.connect(str(path))
    try:
        required, bindings = conn.execute(
            'SELECT required_permissions, bo_bindings FROM menus '
            'WHERE menu_code = ?', [v244.MENU_CODE]).fetchone()
    finally:
        conn.close()
    assert v244.OVERRIDE_PERMISSION in required
    assert v244.OVERRIDE_ACTION in bindings


def test_upgrade_backfills_blank_existing_invoice(tmp_path):
    path = _v244_db_file(tmp_path, strip=False)
    _v244_insert_invoice(path, 'SINV-0001', invoice_date='2026-10-01')

    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE customer_invoices SET billing_pricing_mode = '', "
        "pricing_date = '' WHERE invoice_no = 'SINV-0001'")
    conn.commit()
    conn.close()

    assert v244.migrate(path, skip_backup=True) is True
    assert v244.verify(path) is True

    mode, pricing_date, rounding_diff = _header_row(path, 'SINV-0001')
    assert mode == 'legacy'
    assert pricing_date == '2026-10-01'
    assert rounding_diff == 0


def test_v244_migrate_is_idempotent(tmp_path):
    path = _v244_db_file(tmp_path)

    assert v244.migrate(path, skip_backup=True) is True
    assert v244.migrate(path, skip_backup=True) is True

    assert v244.verify(path) is True
    assert _v244_count(path, 'SELECT COUNT(*) FROM enum_types') == \
        len(v244.ENUM_SEEDS)
    assert _v244_count(path, 'SELECT COUNT(*) FROM enum_values') == V244_ENUM_VALUE_COUNT
    assert _v244_count(path, 'SELECT COUNT(*) FROM control_parameter_defs') == \
        len(v244.PARAM_DEFS)
    assert _v244_count(path, 'SELECT COUNT(*) FROM control_parameter_values') == \
        len(v244.PRICING_MODE_TYPE_CODES)
    assert _v244_count(path, 'SELECT COUNT(*) FROM permissions WHERE code = ?',
                  [v244.OVERRIDE_PERMISSION]) == 1
    assert _v244_count(path, 'SELECT COUNT(*) FROM permission_set_permissions '
                        'WHERE permission_code = ?',
                  [v244.OVERRIDE_PERMISSION]) == 2


def test_verify_rejects_missing_backfill(tmp_path):
    path = _v244_db_file(tmp_path)
    _v244_insert_invoice(path, 'SINV-0002')

    assert v244.migrate(path, skip_backup=True) is True
    assert v244.verify(path) is True

    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE customer_invoices SET billing_pricing_mode = '' "
        "WHERE invoice_no = 'SINV-0002'")
    conn.commit()
    conn.close()
    assert v244.verify(path) is False


def test_v244_rollback_removes_all(tmp_path):
    path = _v244_db_file(tmp_path)
    assert v244.migrate(path, skip_backup=True) is True

    assert v244.rollback(path) is True

    assert not (V244_NEW_LINE_COLUMNS & table_columns(path, 'customer_invoice_lines'))
    assert not (V244_NEW_HEADER_COLUMNS & table_columns(path, 'customer_invoices'))
    assert not (V244_NEW_RATE_RECORD_COLUMNS & table_columns(path, 'rate_records'))
    assert permission_exists(path, v244.OVERRIDE_PERMISSION) is False
    assert _v244_count(path, 'SELECT COUNT(*) FROM permission_set_permissions '
                        'WHERE permission_code = ?',
                  [v244.OVERRIDE_PERMISSION]) == 0
    assert _v244_count(path, 'SELECT COUNT(*) FROM enum_types') == 0
    assert _v244_count(path, 'SELECT COUNT(*) FROM enum_values') == 0
    assert _v244_count(path, 'SELECT COUNT(*) FROM control_parameter_defs') == 0
    assert _v244_count(path, 'SELECT COUNT(*) FROM control_parameter_values') == 0

    conn = sqlite3.connect(str(path))
    try:
        required, bindings = conn.execute(
            'SELECT required_permissions, bo_bindings FROM menus '
            'WHERE menu_code = ?', [v244.MENU_CODE]).fetchone()
    finally:
        conn.close()
    assert v244.OVERRIDE_PERMISSION not in (required or '')
    assert v244.OVERRIDE_ACTION not in (bindings or '')

    assert v244.verify(path) is False

    # 回滚幂等
    assert v244.rollback(path) is True


# ── v245 费用行类型 ────────────────────────────────────────────────────────

def _v245_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_file(path)
    seed_permission_sets(conn)
    conn.execute('ALTER TABLE menus ADD COLUMN required_permissions TEXT')
    conn.execute('ALTER TABLE menus ADD COLUMN bo_bindings TEXT')
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, parent_menu, '
        'sort_order, required_permissions, bo_bindings) '
        "VALUES (?, '销售发票', '/customer-invoice', NULL, 10, '[]', ?)",
        [v245.MENU_CODE,
         '[{"bo": "customer_invoice", "include_actions": ["create"]}]'])
    conn.commit()
    conn.close()
    return path


def _v245_type_row(path, code):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(
            'SELECT id, line_category, delivery_relevant, status '
            'FROM type_definitions WHERE scope_bo = ? AND level = ? AND code = ?',
            [v245.SCOPE_BO, v245.LEVEL, code]).fetchone()
    finally:
        conn.close()


def _v245_count(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, list(params)).fetchone()[0]
    finally:
        conn.close()


def _menu_values(path):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(
            'SELECT required_permissions, bo_bindings FROM menus '
            'WHERE menu_code = ?', [v245.MENU_CODE]).fetchone()
    finally:
        conn.close()


def test_upgrade_seeds_types_permission_and_menu(tmp_path):
    path = _v245_db_file(tmp_path)

    assert v245.migrate(path, skip_backup=True) is True
    assert v245.verify(path) is True

    frt = _v245_type_row(path, 'FRT')
    assert frt is not None
    assert (frt[1], frt[2], frt[3]) == ('freight', 0, 'active')
    msc = _v245_type_row(path, 'MSC')
    assert (msc[1], msc[2], msc[3]) == ('misc', 0, 'active')

    assert permission_exists(path, v245.FEE_PERMISSION) is True
    assert permission_grant_set_codes(
        path, v245.FEE_PERMISSION) == {'admin', 'default'}

    required, bindings = _menu_values(path)
    assert v245.FEE_PERMISSION in required
    assert v245.FEE_ACTION in bindings


def test_v245_migrate_is_idempotent(tmp_path):
    path = _v245_db_file(tmp_path)

    assert v245.migrate(path, skip_backup=True) is True
    assert v245.migrate(path, skip_backup=True) is True

    assert v245.verify(path) is True
    assert _v245_count(
        path, 'SELECT COUNT(*) FROM type_definitions '
              'WHERE scope_bo = ? AND level = ? AND code IN (?, ?)',
        [v245.SCOPE_BO, v245.LEVEL, 'FRT', 'MSC']) == 2
    assert _v245_count(path, 'SELECT COUNT(*) FROM permissions WHERE code = ?',
                  [v245.FEE_PERMISSION]) == 1
    assert _v245_count(path, 'SELECT COUNT(*) FROM permission_set_permissions '
                        'WHERE permission_code = ?',
                  [v245.FEE_PERMISSION]) == 2


def test_verify_rejects_drifted_line_category(tmp_path):
    path = _v245_db_file(tmp_path)
    assert v245.migrate(path, skip_backup=True) is True

    conn = sqlite3.connect(str(path))
    conn.execute(
        "UPDATE type_definitions SET line_category = 'material' "
        "WHERE scope_bo = ? AND level = ? AND code = 'FRT'",
        [v245.SCOPE_BO, v245.LEVEL])
    conn.commit()
    conn.close()

    assert v245.verify(path) is False


def test_rollback_removes_unused_types(tmp_path):
    path = _v245_db_file(tmp_path)
    assert v245.migrate(path, skip_backup=True) is True

    assert v245.rollback(path) is True

    assert _v245_type_row(path, 'FRT') is None
    assert _v245_type_row(path, 'MSC') is None
    assert permission_exists(path, v245.FEE_PERMISSION) is False
    assert _v245_count(path, 'SELECT COUNT(*) FROM permission_set_permissions '
                        'WHERE permission_code = ?',
                  [v245.FEE_PERMISSION]) == 0

    required, bindings = _menu_values(path)
    assert v245.FEE_PERMISSION not in (required or '')
    assert v245.FEE_ACTION not in (bindings or '')

    assert v245.verify(path) is False

    # 回滚幂等
    assert v245.rollback(path) is True


def test_rollback_demotes_referenced_type(tmp_path):
    path = _v245_db_file(tmp_path)
    assert v245.migrate(path, skip_backup=True) is True
    frt_id = _v245_type_row(path, 'FRT')[0]

    conn = sqlite3.connect(str(path))
    conn.execute(
        'INSERT INTO customer_invoice_lines '
        '(invoice_id, line_no, line_type_id, source_doc_type, item_id, '
        ' description, uom_id, qty, unit_price, net_amount, tax_code_id, '
        ' tax_rate_percent, source_doc_id) '
        "VALUES (1, 1, ?, 'manual', NULL, '运费', 1, 1, 0, 0, 1, 0, NULL)",
        [frt_id])
    conn.commit()
    conn.close()

    assert v245.rollback(path) is True

    kept = _v245_type_row(path, 'FRT')
    assert kept is not None
    assert kept[3] == 'inactive'
    assert _v245_type_row(path, 'MSC') is None


# ── v248 服务确认开票 ──────────────────────────────────────────────────────

def _v248_db_file(tmp_path):
    path = tmp_path / 'app.db'
    conn = build_file(path, with_return_source=False)
    conn.close()
    return path


def _insert_shipment_line(conn, line_no=1):
    conn.execute(
        'INSERT INTO customer_invoice_lines (invoice_id, line_no, line_type_id, '
        'source_doc_type, shipment_line_id, description, uom_id, qty, '
        'unit_price, tax_code_id, tax_rate_percent) '
        "VALUES (1, ?, 4, 'shipment', 81, '发货', 21, 10, 10, 31, 13)",
        [line_no])


def _insert_service_line(conn, line_no=1, schedule_id=81):
    conn.execute(
        'INSERT INTO customer_invoice_lines (invoice_id, line_no, line_type_id, '
        'source_doc_type, schedule_id, description, uom_id, qty, '
        'unit_price, tax_code_id, tax_rate_percent) '
        "VALUES (1, ?, 4, 'service_confirmation', ?, '服务', 21, 5, 20, 31, 13)",
        [line_no, schedule_id])


def test_upgrade_writes_rule_index_and_rebuilds_source_check(tmp_path):
    path = _v248_db_file(tmp_path)

    conn = sqlite3.connect(str(path))
    _insert_shipment_line(conn)
    conn.commit()
    # v236/v242 的互斥 CHECK 不允许 service_confirmation 携带 schedule_id
    with pytest.raises(sqlite3.IntegrityError):
        _insert_service_line(conn)
    conn.rollback()
    conn.close()

    assert v248.migrate(path, skip_backup=True) is True
    assert v248.verify(path) is True

    assert doc_flow_rule(path, v248.RULE_ID) == {
        'source_bo': 'sales_order_schedule',
        'target_bo': 'customer_invoice_line',
        'source_qty_field': 'promised_qty',
        'pool': 'billing',
        'status': 'active',
    }
    assert v248.INDEX_NAME in index_names(path)

    conn = sqlite3.connect(str(path))
    _insert_service_line(conn, line_no=2)
    conn.commit()
    rows = conn.execute(
        'SELECT source_doc_type FROM customer_invoice_lines ORDER BY id'
    ).fetchall()
    conn.close()
    assert [row[0] for row in rows] == ['shipment', 'service_confirmation']


def test_v248_migrate_is_idempotent(tmp_path):
    path = _v248_db_file(tmp_path)

    assert v248.migrate(path, skip_backup=True) is True
    assert v248.migrate(path, skip_backup=True) is True

    assert doc_flow_rule_count(path, v248.RULE_ID) == 1
    assert v248.verify(path) is True


def test_verify_rejects_wrong_pool(tmp_path):
    path = _v248_db_file(tmp_path)
    assert v248.migrate(path, skip_backup=True) is True

    conn = sqlite3.connect(str(path))
    conn.execute('UPDATE doc_flow_rule SET pool = ? WHERE rule_id = ?',
                 ['delivery', v248.RULE_ID])
    conn.commit()
    conn.close()

    assert v248.verify(path) is False


def test_rollback_removes_rule_and_index_but_keeps_source_check(tmp_path):
    path = _v248_db_file(tmp_path)
    assert v248.migrate(path, skip_backup=True) is True

    assert v248.rollback(path) is True

    assert doc_flow_rule_count(path, v248.RULE_ID) == 0
    assert v248.INDEX_NAME not in index_names(path)
    assert v248.verify(path) is False

    # 重建后的 CHECK 为超集（不回退），避免已有服务行失去约束兼容
    conn = sqlite3.connect(str(path))
    _insert_service_line(conn)
    conn.commit()
    conn.close()

    # 回滚幂等
    assert v248.rollback(path) is True