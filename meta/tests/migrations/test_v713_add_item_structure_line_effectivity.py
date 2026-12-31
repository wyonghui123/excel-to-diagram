# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写 DDL 与种子，验证建表/幂等/rollback。
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库用 PRAGMA 查列/索引。
"""v713 迁移测试：effectivity 子表 + 枚举/权限种子（幂等 / verify / rollback）。"""
from __future__ import annotations

import pytest

from meta.migrations import v713__add_item_structure_line_effectivity as v713
from meta.migrations._migration_schema import has_table
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path):
    conn = new_compat_conn('v713.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE item_structure_lines (id INTEGER PRIMARY KEY, '
        'structure_id INTEGER, line_no INTEGER, component_item_id INTEGER)')
    pk = ('BIGSERIAL PRIMARY KEY' if getattr(conn, 'is_pg_shim', False)
          else 'INTEGER PRIMARY KEY AUTOINCREMENT')
    conn.execute(
        'CREATE TABLE enum_types (id VARCHAR(200) PRIMARY KEY, '
        'name TEXT NOT NULL, category TEXT NOT NULL, mutability TEXT NOT NULL, '
        'dimension_schema TEXT, description TEXT, created_at DATETIME)')
    conn.execute(
        'CREATE TABLE enum_values (id %s, enum_type_id TEXT NOT NULL, '
        'code TEXT NOT NULL, name TEXT NOT NULL, name_en TEXT, '
        'sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
        'created_at DATETIME)' % pk)
    conn.execute(
        'CREATE TABLE permissions (id %s, code TEXT UNIQUE NOT NULL, '
        'name TEXT NOT NULL, resource_type TEXT, action TEXT, '
        'description TEXT, resource_id INTEGER, scope TEXT)' % pk)
    conn.execute(
        'INSERT INTO item_structure_lines (id, structure_id, line_no, '
        'component_item_id) VALUES (1, 10, 1, 100)')
    conn.commit()
    return conn


def _fetch(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def test_migrate_creates_table_indexes_and_seeds(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v713.verify_conn(conn) is False  # 迁移前
        assert v713.migrate_conn(conn)['table'] == v713.TABLE
        assert v713.verify_conn(conn) is True

        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(item_structure_line_effectivities)')}
        assert set(v713.EXPECTED_COLUMNS) <= columns

        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(item_structure_line_effectivities)')}
        assert set(v713.EXPECTED_INDEXES) <= indexes

        # 外键行可写入（CHECK 约束合法值）
        conn.execute(
            'INSERT INTO item_structure_line_effectivities '
            '(line_id, effectivity_type, range_from, range_to, seq) '
            "VALUES (1, 'serial', '1', '100', 1)")
        conn.commit()
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM item_structure_line_effectivities'
        )[0][0] == 1

        assert _fetch(
            conn,
            "SELECT code FROM enum_values WHERE enum_type_id='effectivity_type' "
            'ORDER BY sort_order') == [
            ('serial',), ('msn',), ('block',), ('lot',), ('variant',)]
        assert sorted(row[0] for row in _fetch(
            conn, 'SELECT code FROM permissions')) == sorted(
            code for code, _name in v713.PERMISSIONS)
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v713.migrate_conn(conn)['table'] == v713.TABLE
        assert v713.migrate_conn(conn)['table'] == v713.TABLE
        assert v713.verify_conn(conn) is True

        assert _fetch(
            conn, "SELECT COUNT(*) FROM enum_values "
                  "WHERE enum_type_id='effectivity_type'")[0][0] == 5
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM enum_types '
                  "WHERE id='effectivity_type'")[0][0] == 1
        assert _fetch(conn, 'SELECT COUNT(*) FROM permissions')[0][0] == \
            len(v713.PERMISSIONS)
    finally:
        conn.close()


def test_rollback_removes_table_and_seeds(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v713.migrate_conn(conn)['table'] == v713.TABLE
        assert v713.rollback_conn(conn) is True

        assert not has_table(conn, v713.TABLE)
        assert _fetch(
            conn, "SELECT COUNT(*) FROM enum_values "
                  "WHERE enum_type_id='effectivity_type'")[0][0] == 0
        assert _fetch(conn, 'SELECT COUNT(*) FROM permissions')[0][0] == 0
        # 主表不受影响
        assert _fetch(
            conn, 'SELECT COUNT(*) FROM item_structure_lines')[0][0] == 1
        assert v713.rollback_conn(conn) is True  # 幂等回滚
    finally:
        conn.close()


def test_missing_db_returns_false(tmp_path):
    missing = tmp_path / 'not-exists.db'
    assert v713.migrate(missing) is False
    assert v713.rollback(missing) is False
    assert v713.verify(missing) is False


def test_migrate_conn_seeds_metadata(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v713.verify_conn(conn) is False
        result = v713.migrate_conn(conn)
        assert result['enum_types'] == 1
        assert result['permissions'] == 4
        assert v713.verify_conn(conn) is True
    finally:
        conn.close()
