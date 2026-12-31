# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 enum_types / piece_rate_records 最小 DDL。
# ALLOW_SQLITE_SYNTAX: 基线 DDL 用 AUTOINCREMENT（由兼容层翻译为 PG 序列）。
"""v528：计件单价规则表 + 记录单价快照列 + 两个枚举类型。"""

from meta.migrations import v528__hcm_piece_rate_rule as v528
from meta.migrations._migration_schema import table_columns, table_sql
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
    # 存量库口径：无 rule_id / rule_version / price_origin / rule_snapshot_json
    'CREATE TABLE piece_rate_records ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, '
    'employee_id INTEGER NOT NULL, work_date DATE NOT NULL, '
    'org_id INTEGER, item_id INTEGER, process_code VARCHAR(64), '
    'work_order_id INTEGER, work_order_operation_id INTEGER, time_entry_id INTEGER, '
    "source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL', "
    'origin_key VARCHAR(120) NOT NULL, good_qty REAL NOT NULL, '
    'defect_qty REAL NOT NULL DEFAULT 0, unit_price REAL NOT NULL, '
    'amount REAL NOT NULL, minutes INTEGER, '
    "status VARCHAR(16) NOT NULL DEFAULT 'DRAFT', reversal_of_id INTEGER, "
    'created_at DATETIME, updated_at DATETIME, UNIQUE (tenant_id, origin_key))',
]


def _make_db(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO enum_types (id, name, category, mutability) '
        "VALUES ('piece_rate_price_origin', '计件单价来源', 'business', 'extensible')")
    conn.execute(
        'INSERT INTO piece_rate_records '
        '(tenant_id, employee_id, work_date, origin_key, good_qty, unit_price, amount) '
        "VALUES (1, 1001, '2026-12-01', 'mes:legacy:1', 10, 2, 20)")
    conn.commit()
    return conn


def _rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _columns(conn, table):
    return table_columns(conn, table)


def _codes(conn, enum_type_id):
    return [row[0] for row in _rows(
        conn, 'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        (enum_type_id,))]


def _tables(conn):
    return {row[0] for row in _rows(
        conn, "SELECT name FROM sqlite_master WHERE type='table'")}


def test_建表加列播种枚举(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v528.migrate_conn(conn) is True
        conn.commit()
        assert v528.verify_conn(conn) is True

        assert {'piece_rate_rules', 'piece_rate_rule_tiers'} <= _tables(conn)

        columns = _columns(conn, 'piece_rate_records')
        for column, _ddl in v528.RECORD_COLUMNS:
            assert column in columns

        assert _codes(conn, 'piece_rate_rule_status') == ['DRAFT', 'ACTIVE', 'ARCHIVED']
        assert _codes(conn, 'piece_rate_tier_mode') == ['NONE', 'MARGINAL']
        # 不重复播种 v526 已存在的枚举类型
        assert _codes(conn, 'piece_rate_price_origin') == []
    finally:
        conn.close()


def test_存量行按INPUT回填(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v528.migrate_conn(conn) is True
        conn.commit()

        row = _rows(conn, 'SELECT rule_id, rule_version, price_origin, '
                          'rule_snapshot_json, amount FROM piece_rate_records '
                          "WHERE origin_key = 'mes:legacy:1'")[0]
        assert row[0] is None and row[1] is None
        assert row[2] == 'INPUT'
        assert row[3] is None
        assert float(row[4]) == 20, '加列不得动存量金额'
    finally:
        conn.close()


def test_price_origin_CHECK列级约束(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v528.migrate_conn(conn) is True
        conn.commit()
        sql = table_sql(conn, 'piece_rate_records')
        assert 'price_origin' in sql
        assert "'RULE'" in sql and "'INPUT'" in sql
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v528.migrate_conn(conn) is True
        conn.commit()
        assert v528.migrate_conn(conn) is True
        conn.commit()
        assert v528.verify_conn(conn) is True
        assert len(_codes(conn, 'piece_rate_rule_status')) == 3
        assert len(_codes(conn, 'piece_rate_tier_mode')) == 2
    finally:
        conn.close()


def test_回滚删除新增对象并保留存量数据(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v528.migrate_conn(conn) is True
        conn.commit()
        assert v528.rollback_conn(conn) is True
        conn.commit()

        tables = _tables(conn)
        assert 'piece_rate_rules' not in tables
        assert 'piece_rate_rule_tiers' not in tables

        columns = _columns(conn, 'piece_rate_records')
        for column, _ddl in v528.RECORD_COLUMNS:
            assert column not in columns
        assert _rows(conn, 'SELECT COUNT(*) FROM piece_rate_records')[0][0] == 1
        assert _codes(conn, 'piece_rate_rule_status') == []
        assert _codes(conn, 'piece_rate_tier_mode') == []
        # 回滚可重放
        assert v528.rollback_conn(conn) is True
        conn.commit()
    finally:
        conn.close()


def test_未迁移时verify失败(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v528.verify_conn(conn) is False
    finally:
        conn.close()
