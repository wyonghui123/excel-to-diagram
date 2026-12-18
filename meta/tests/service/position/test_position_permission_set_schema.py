# -*- coding: utf-8 -*-
"""M3-2a 席位绑定表 position_permission_sets 的 DDL 契约测试。

对应计划 docs/specs/tasks-hcm-permission-projection-2026-12-08.md §M3-2a：
- 空库建表后表与索引存在；
- 重复执行幂等；
- (position, permission_set) 在租户内唯一；
- 岗位 schema 以 many_to_many 关联权限集，不在 position 表内联权限集字段。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.tests.factories._position_permission_set_helpers import insert_pair, new_db
from meta.tests.shared.schema_subset import create_tables, table_ddl

TABLE = 'position_permission_sets'
REQUIRED_COLUMNS = {
    'id', 'tenant_id', 'position_id', 'permission_set_id', 'created_at', 'created_by',
}
SCHEMA_DIR = Path(__file__).resolve().parents[3] / 'schemas'


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info({0})'.format(table))}


def _unique_indexes(conn: sqlite3.Connection, table: str) -> dict:
    result = {}
    for row in conn.execute('PRAGMA index_list({0})'.format(table)):
        name, unique = row[1], row[2]
        if unique:
            result[name] = tuple(
                r[2] for r in conn.execute('PRAGMA index_info({0})'.format(name)))
    return result


def test_snapshot_ddl_has_required_columns():
    ddl = table_ddl(TABLE)
    for column in REQUIRED_COLUMNS:
        assert column + ' ' in ddl, '生成的 DDL 缺少列: ' + column
    assert ('tenant_id INTEGER NOT NULL DEFAULT 1' in ddl
            or "tenant_id INTEGER NOT NULL DEFAULT (current_setting('app.tenant_id')::int)" in ddl)


def test_empty_db_sync_creates_table_and_unique_index():
    conn = new_db()
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert TABLE in tables
        assert REQUIRED_COLUMNS.issubset(_columns(conn, TABLE))

        unique = _unique_indexes(conn, TABLE)
        assert 'idx_position_permission_set_unique' in unique
        assert unique['idx_position_permission_set_unique'] == (
            'tenant_id', 'position_id', 'permission_set_id')
    finally:
        conn.close()


def test_sync_is_idempotent():
    conn = new_db()
    try:
        # 重复执行同一份生成 DDL 不应报错，也不应产生重复对象
        create_tables(conn, [TABLE], with_indexes=True)
        count = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?",
            (TABLE,)).fetchone()[0]
        assert count == 1
    finally:
        conn.close()


def test_position_permission_set_is_unique_within_tenant():
    conn = new_db()
    try:
        insert_pair(conn, 1, 10)
        with pytest.raises(sqlite3.IntegrityError):
            insert_pair(conn, 1, 10)
    finally:
        conn.close()


def test_same_pair_allowed_in_other_tenant():
    conn = new_db()
    try:
        insert_pair(conn, 1, 10, tenant_id=1)
        insert_pair(conn, 1, 10, tenant_id=2)
        total = conn.execute(
            'SELECT COUNT(*) FROM position_permission_sets').fetchone()[0]
        assert total == 2
    finally:
        conn.close()


def test_position_schema_declares_many_to_many_association():
    with open(SCHEMA_DIR / 'position.yaml', encoding='utf-8') as f:
        schema = yaml.safe_load(f)

    field_ids = {field['id'] for field in schema.get('fields', [])}
    assert 'permission_set_ids' not in field_ids, '禁止在 position 表内联权限集字段'

    association = schema.get('associations', {}).get('permission_sets')
    assert association is not None
    assert association['type'] == 'many_to_many'
    assert association['through'] == TABLE
    assert association['source_key'] == 'position_id'
    assert association['target_entity'] == 'permission_set'
    assert association['target_key'] == 'permission_set_id'