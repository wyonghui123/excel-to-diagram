# ALLOW_RAW_SQL: 迁移用例在用例级隔离库自建 enum_types / enum_values 与 FK 依赖桩表
# ALLOW_SQLITE_SYNTAX: 旧基线 DDL 用 AUTOINCREMENT（按 is_pg_shim 换 BIGSERIAL）
# -*- coding: utf-8 -*-
"""零售 R1 迁移 v560 / v561：门店六表 + 枚举种子（DDL 与快照逐字一致）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R1）/ §12.7.4
"""
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v560__retail_store_tables as v560  # noqa: E402
from meta.migrations import v561__retail_enum_seed as v561  # noqa: E402
from meta.migrations._migration_schema import has_table
from meta.tests.test_db_support import new_compat_conn

SNAPSHOT = (Path(__file__).resolve().parents[2] / 'schemas'
            / 'generated_schema.sql')

ENUM_DDL = (
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT, '
    'dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT, '
    'name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER, '
    'is_system INTEGER, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS locations (id INTEGER PRIMARY KEY)',
    'CREATE TABLE IF NOT EXISTS employees (id INTEGER PRIMARY KEY)',
    'CREATE TABLE IF NOT EXISTS rate_tables (id INTEGER PRIMARY KEY)',
    'CREATE TABLE IF NOT EXISTS tax_classifications (id INTEGER PRIMARY KEY)',
)


def _make_conn(tmp_path):
    conn = new_compat_conn('retail_r1.db', tmp_path=tmp_path)
    ddl = ';\n'.join(ENUM_DDL)
    if getattr(conn, 'is_pg_shim', False):
        ddl = ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    for stmt in ddl.split(';'):
        if stmt.strip():
            conn.execute(stmt)
    conn.commit()
    return conn


def test_ddl_is_verbatim_with_generated_snapshot():
    """v560 六张表的 DDL 与 generated_schema.sql 逐字一致。"""
    snapshot = SNAPSHOT.read_text(encoding='utf-8').replace('\r\n', '\n')
    for table, sql in v560.TABLE_SQLS.items():
        assert sql.strip().replace('\r\n', '\n') in snapshot, \
            '%s DDL 与快照漂移' % table


def test_migrate_creates_store_tables_and_enum_seed(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v560.migrate_conn(conn) is True
        assert v561.migrate_conn(conn) is True
        conn.commit()
        assert v560.verify_conn(conn) is True
        assert v561.verify_conn(conn) is True
        for table in v560.TABLE_SQLS:
            assert has_table(conn, table)
        for enum_type_id, _name, _mutability, values in v561.NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            assert codes == {code for code, _n, _en in values}, \
                '枚举 %s 播种不完整' % enum_type_id
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v560.migrate_conn(conn) is True
        assert v560.migrate_conn(conn) is True
        assert v561.migrate_conn(conn) is True
        assert v561.migrate_conn(conn) is True
        conn.commit()
        total = conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        expected = sum(len(values) for _t, _n, _m, values in v561.NEW_ENUMS)
        assert total == expected
    finally:
        conn.close()


def test_rollback_removes_tables_and_enums(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v560.migrate_conn(conn) is True
        assert v561.migrate_conn(conn) is True
        conn.commit()
        assert v561.rollback_conn(conn) is True
        assert v560.rollback_conn(conn) is True
        conn.commit()
        for table in v560.TABLE_SQLS:
            assert not has_table(conn, table)
        assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
    finally:
        conn.close()
