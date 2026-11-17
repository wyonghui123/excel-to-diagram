# ALLOW_RAW_SQL: 本文件用裸 SQL 构造迁移前的最小存量库并断言种子结果
# -*- coding: utf-8 -*-
"""v296 / v298 / v299 销售报价单迁移验收

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §7

覆盖:
  · v296 建表 / 索引 / verify / 回滚
  · v298 编号序列 / 头行类型 / 绑定 / 权限 / 菜单 / 定价兜底 / 幂等
  · v299 5 个控制参数 / verify / 幂等 / 回滚

夹具复用 customer invoice 迁移测试的 build_file（与 v245 同口径）。
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v296__sales_quotation as v296
from meta.migrations import v297__sales_quotation_conversion as v297
from meta.migrations import v298__sales_quotation_seed as v298
from meta.migrations import v299__sales_quotation_control_params as v299
from meta.tests.factories._customer_invoice_helpers import build_file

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
                       'WHERE scope_bo=?', [v298.SCOPE_BO])[0][0] == 5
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
