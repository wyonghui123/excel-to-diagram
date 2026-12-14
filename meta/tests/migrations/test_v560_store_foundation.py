# ALLOW_RAW_SQL: 迁移用例在临时库自建 enum_types / enum_values 最小表
# -*- coding: utf-8 -*-
"""零售 R1 迁移 v560 / v561：门店六表 + 枚举种子（DDL 与快照逐字一致）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.1（R1）/ §12.7.4
"""

import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v560__retail_store_tables as v560  # noqa: E402
from meta.migrations import v561__retail_enum_seed as v561  # noqa: E402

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
)


def _db(tmp_path):
    path = tmp_path / 'retail_r1.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in ENUM_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return str(path)


def _tables(path):
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        conn.close()


def test_ddl_is_verbatim_with_generated_snapshot():
    """v560 六张表的 DDL 与 generated_schema.sql 逐字一致。"""
    snapshot = SNAPSHOT.read_text(encoding='utf-8').replace('\r\n', '\n')
    for table, sql in v560.TABLE_SQLS.items():
        assert sql.strip().replace('\r\n', '\n') in snapshot, \
            '%s DDL 与快照漂移' % table


def test_migrate_creates_store_tables_and_enum_seed(tmp_path):
    path = _db(tmp_path)
    assert v560.migrate(path) is True
    assert v561.migrate(path) is True
    assert v560.verify(path) is True
    assert v561.verify(path) is True
    assert set(v560.TABLE_SQLS) <= _tables(path)

    conn = sqlite3.connect(path)
    try:
        for enum_type_id, _name, _mutability, values in v561.NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            assert codes == {code for code, _n, _en in values}, \
                '枚举 %s 播种不完整' % enum_type_id
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v560.migrate(path) is True
    assert v560.migrate(path) is True
    assert v561.migrate(path) is True
    assert v561.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        total = conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        expected = sum(len(values) for _t, _n, _m, values in v561.NEW_ENUMS)
    finally:
        conn.close()
    assert total == expected


def test_rollback_removes_tables_and_enums(tmp_path):
    path = _db(tmp_path)
    v560.migrate(path)
    v561.migrate(path)
    assert v561.rollback(path) is True
    assert v560.rollback(path) is True
    remaining = _tables(path)
    assert not (set(v560.TABLE_SQLS) & remaining)
    conn = sqlite3.connect(path)
    try:
        assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
    finally:
        conn.close()
