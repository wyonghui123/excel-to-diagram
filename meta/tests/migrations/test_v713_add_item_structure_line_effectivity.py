# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 DDL 与种子，验证建表/幂等/rollback。
# ALLOW_SQLITE_SYNTAX: 迁移测试直连 sqlite3 临时库验证 v713 effectivity 建表/幂等/rollback（已登记 db_backends SQLITE_ONLY_TESTS）
"""v713 迁移测试：effectivity 子表 + 枚举/权限种子（幂等 / verify / rollback）。"""

import sqlite3

from meta.migrations import v713__add_item_structure_line_effectivity as v713

_MIN_SCHEMA = """
CREATE TABLE item_structure_lines (
    id INTEGER PRIMARY KEY,
    structure_id INTEGER,
    line_no INTEGER,
    component_item_id INTEGER
);
CREATE TABLE enum_types (
    id VARCHAR(200) PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    mutability TEXT NOT NULL,
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    name_en TEXT,
    sort_order INTEGER,
    is_active INTEGER,
    is_system INTEGER,
    created_at DATETIME
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    resource_type TEXT,
    action TEXT,
    description TEXT,
    resource_id INTEGER,
    scope TEXT
);
"""


def _make_db(tmp_path):
    path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_MIN_SCHEMA)
    conn.execute(
        'INSERT INTO item_structure_lines (id, structure_id, line_no, '
        'component_item_id) VALUES (1, 10, 1, 100)')
    conn.commit()
    conn.close()
    return path


def _query(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_migrate_creates_table_indexes_and_seeds(tmp_path):
    db_path = _make_db(tmp_path)

    assert v713.verify(db_path) is False  # 迁移前
    assert v713.migrate(db_path) is True
    assert v713.verify(db_path) is True

    columns = {row[1] for row in _query(
        db_path, 'PRAGMA table_info(item_structure_line_effectivities)')}
    assert set(v713.EXPECTED_COLUMNS) <= columns

    indexes = {row[1] for row in _query(
        db_path, 'PRAGMA index_list(item_structure_line_effectivities)')}
    assert set(v713.EXPECTED_INDEXES) <= indexes

    # 外键行可写入（CHECK 约束合法值）
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO item_structure_line_effectivities '
            '(line_id, effectivity_type, range_from, range_to, seq) '
            "VALUES (1, 'serial', '1', '100', 1)")
        conn.commit()
    finally:
        conn.close()
    assert _query(
        db_path, 'SELECT COUNT(*) FROM item_structure_line_effectivities'
    )[0][0] == 1

    assert _query(
        db_path,
        "SELECT code FROM enum_values WHERE enum_type_id='effectivity_type' "
        'ORDER BY sort_order') == [
        ('serial',), ('msn',), ('block',), ('lot',), ('variant',)]
    assert sorted(row[0] for row in _query(
        db_path, 'SELECT code FROM permissions')) == sorted(
        code for code, _name in v713.PERMISSIONS)


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)
    assert v713.migrate(db_path) is True
    assert v713.migrate(db_path) is True
    assert v713.verify(db_path) is True

    assert _query(
        db_path, "SELECT COUNT(*) FROM enum_values "
                 "WHERE enum_type_id='effectivity_type'")[0][0] == 5
    assert _query(db_path, 'SELECT COUNT(*) FROM enum_types '
                           "WHERE id='effectivity_type'")[0][0] == 1
    assert _query(db_path, 'SELECT COUNT(*) FROM permissions')[0][0] == \
        len(v713.PERMISSIONS)


def test_rollback_removes_table_and_seeds(tmp_path):
    db_path = _make_db(tmp_path)
    assert v713.migrate(db_path) is True
    assert v713.rollback(db_path) is True

    assert not _query(
        db_path, "SELECT name FROM sqlite_master WHERE type='table' "
                 "AND name='item_structure_line_effectivities'")
    assert not _query(
        db_path, "SELECT name FROM sqlite_master WHERE type='index' "
                 "AND name IN (%s)" % ','.join('?' * len(v713.EXPECTED_INDEXES)),
        v713.EXPECTED_INDEXES)
    assert _query(
        db_path, "SELECT COUNT(*) FROM enum_values "
                 "WHERE enum_type_id='effectivity_type'")[0][0] == 0
    assert _query(db_path, 'SELECT COUNT(*) FROM permissions')[0][0] == 0
    # 主表不受影响
    assert _query(db_path, 'SELECT COUNT(*) FROM item_structure_lines')[0][0] == 1
    assert v713.downgrade(db_path) is True  # 幂等回滚


def test_missing_db_returns_false(tmp_path):
    missing = tmp_path / 'not-exists.db'
    assert v713.migrate(missing) is False
    assert v713.rollback(missing) is False
    assert v713.verify(missing) is False


def test_migrate_conn_in_memory():
    conn = sqlite3.connect(':memory:')
    try:
        conn.executescript(_MIN_SCHEMA)
        assert v713.verify_conn(conn) is False
        result = v713.migrate_conn(conn)
        assert result['table'] == v713.TABLE
        assert result['enum_types'] == 1
        assert result['permissions'] == 4
        assert v713.verify_conn(conn) is True
    finally:
        conn.close()
