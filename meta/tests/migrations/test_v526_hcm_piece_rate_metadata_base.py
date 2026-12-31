# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 enum_types / control_parameter_defs 最小 DDL。
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（由兼容层翻译为 PG 序列）。
"""v526：计件元数据底座（枚举字典 + 控制参数 + domain CHECK 放宽 hcm）。"""

from meta.migrations import v526__hcm_piece_rate_metadata_base as v526
from meta.tests.test_db_support import new_compat_conn

DDL = [
    'CREATE TABLE enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    'category VARCHAR(200) NOT NULL, mutability VARCHAR(200) NOT NULL, '
    'dimension_schema TEXT, description TEXT, created_at DATETIME)',
    'CREATE TABLE enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(64) NOT NULL, name VARCHAR(200) NOT NULL, name_en VARCHAR(200), '
    'sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0, '
    'created_at DATETIME)',
    # 存量库口径：domain CHECK 不含 hcm
    'CREATE TABLE control_parameter_defs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(60) NOT NULL, '
    'name VARCHAR(100) NOT NULL, '
    "domain VARCHAR(200) NOT NULL DEFAULT 'sales' CHECK (domain IN "
    "('sales', 'procurement', 'inventory', 'tolerance', 'platform', 'demand', "
    "'billing', 'document')), "
    "value_type VARCHAR(200) NOT NULL DEFAULT 'string', enum_type_id INTEGER, "
    'target_bo VARCHAR(60), tolerance_direction VARCHAR(20), '
    'tolerance_basis VARCHAR(20), default_value TEXT, description TEXT, '
    "status VARCHAR(200) NOT NULL DEFAULT 'active', created_at DATETIME, "
    'updated_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE control_parameter_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER NOT NULL, '
    'dimension_json TEXT, value TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
]


def _make_db(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO enum_types (id, name, category, mutability) '
        "VALUES ('piece_rate_source', '计件产量来源', 'business', 'extensible')")
    conn.execute(
        'INSERT INTO enum_types (id, name, category, mutability) '
        "VALUES ('payroll_item_code', '薪资项编码', 'business', 'extensible')")
    conn.execute(
        "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
        "default_value) VALUES ('allow_partial_delivery', '允许分批发货', "
        "'sales', 'bool', '0')")
    conn.commit()
    return conn


def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _codes(conn, enum_type_id):
    return [row[0] for row in _rows(
        conn, 'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        (enum_type_id,))]


def _check_values(conn, table):
    return v526._check_values(conn, table)


def test_播种枚举与参数(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v526.migrate_conn(conn) is True
        conn.commit()
        assert v526.verify_conn(conn) is True

        assert _codes(conn, 'piece_rate_price_origin') == ['RULE', 'INPUT']
        assert len(_codes(conn, 'piece_rate_warning_code')) == 7
        assert _codes(conn, 'piece_rate_source') == ['RETRO']
        assert _codes(conn, 'payroll_item_code') == [
            'ATT_PIECE_OT_PREMIUM', 'ATT_PIECE_RATE_RETRO']
        rows = _rows(conn, 'SELECT code, domain, value_type, default_value '
                           'FROM control_parameter_defs WHERE domain=? ORDER BY code',
                     ('hcm',))
        assert [row[0] for row in rows] == [
            'attendance_piece_min_hourly_wage', 'attendance_piece_ot_mode',
            'attendance_piece_spike_factor', 'attendance_piece_spike_min_qty',
            'attendance_piece_spike_window_days']
        assert rows[1][3] == 'UNIT_PRICE_ADJUST'
    finally:
        conn.close()


def test_domain_CHECK_放宽且保留存量行(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v526.migrate_conn(conn) is True
        conn.commit()

        values = _check_values(conn, 'control_parameter_defs')
        assert 'hcm' in values and 'document' in values
        kept = _rows(conn, 'SELECT code FROM control_parameter_defs WHERE domain=?',
                     ('sales',))
        assert kept == [('allow_partial_delivery',)], '重建表不得丢存量参数'
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v526.migrate_conn(conn) is True
        conn.commit()
        assert v526.migrate_conn(conn) is True
        conn.commit()
        assert v526.verify_conn(conn) is True
        assert len(_codes(conn, 'piece_rate_warning_code')) == 7
        assert len(_rows(conn, 'SELECT id FROM control_parameter_defs WHERE domain=?',
                         ('hcm',))) == 5
    finally:
        conn.close()


def test_回滚再迁移(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v526.migrate_conn(conn) is True
        conn.commit()
        assert v526.rollback_conn(conn) is True
        conn.commit()

        assert _codes(conn, 'piece_rate_price_origin') == []
        assert _rows(conn, 'SELECT id FROM control_parameter_defs WHERE domain=?',
                     ('hcm',)) == []
        assert 'hcm' not in _check_values(conn, 'control_parameter_defs')

        assert v526.migrate_conn(conn) is True
        conn.commit()
        assert v526.verify_conn(conn) is True
    finally:
        conn.close()
