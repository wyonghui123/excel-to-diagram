# ALLOW_RAW_SQL: 迁移用例在临时库自建 permissions / enum 最小表
# -*- coding: utf-8 -*-
"""零售 R4 迁移 v568：4 张表 + 8 枚举 + 3 权限码。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.8 B / §12.7.10
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v568__retail_transactions as v568  # noqa: E402

PARENT_DDL = (
    'CREATE TABLE IF NOT EXISTS permissions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
    'resource_type TEXT, action TEXT)',
    'CREATE TABLE IF NOT EXISTS enum_types ('
    'id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT, '
    'dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE IF NOT EXISTS enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT, '
    'name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER, '
    'is_system INTEGER, created_at TEXT)',
)


def _db(tmp_path):
    path = tmp_path / 'retail_r4.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return str(path)


def _columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()}
    finally:
        conn.close()


def _indexes(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % table).fetchall()}
    finally:
        conn.close()


def test_migrate_creates_four_tables_with_indexes(tmp_path):
    path = _db(tmp_path)
    assert v568.migrate(path) is True
    assert v568.verify(path) is True
    for table, columns in v568.REQUIRED_COLUMNS.items():
        assert set(columns) <= _columns(path, table), table
    assert {'uq_retail_transaction_offline_key',
            'uq_retail_transaction_receipt',
            'uq_retail_transaction_reversal'} <= _indexes(
                path, 'retail_transactions')
    assert 'uq_retail_transaction_discount_key' in _indexes(
        path, 'retail_transaction_discounts')
    assert 'uq_retail_payment_external_ref' in _indexes(path, 'retail_payments')


def test_migrate_seeds_eight_locked_enums(tmp_path):
    path = _db(tmp_path)
    v568.migrate(path)
    conn = sqlite3.connect(path)
    try:
        for enum_type_id, _, _, values in v568.NEW_ENUMS:
            codes = {row[0] for row in conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchall()}
            assert codes == {value[0] for value in values}, enum_type_id
            mutability = conn.execute(
                'SELECT mutability FROM enum_types WHERE id=?',
                (enum_type_id,)).fetchone()[0]
            assert mutability == 'locked'
    finally:
        conn.close()
    assert len(v568.NEW_ENUMS) == 8


def test_migrate_seeds_three_permissions(tmp_path):
    path = _db(tmp_path)
    v568.migrate(path)
    conn = sqlite3.connect(path)
    try:
        codes = {row[0] for row in conn.execute(
            'SELECT code FROM permissions').fetchall()}
    finally:
        conn.close()
    assert codes == {'retail:submit_transaction', 'retail:post_transaction',
                     'retail:void_transaction'}


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v568.migrate(path) is True
    before = _counts(path)
    assert v568.migrate(path) is True
    assert _counts(path) == before
    assert before['permissions'] == len(v568.PERMISSION_SEED)


def _counts(path):
    conn = sqlite3.connect(path)
    try:
        return {
            'permissions': conn.execute(
                'SELECT COUNT(*) FROM permissions').fetchone()[0],
            'enum_values': conn.execute(
                'SELECT COUNT(*) FROM enum_values').fetchone()[0],
            'transactions': conn.execute(
                'SELECT COUNT(*) FROM sqlite_master WHERE type="table" '
                "AND name='retail_transactions'").fetchone()[0],
        }
    finally:
        conn.close()


def test_rollback_removes_tables_and_seeds(tmp_path):
    path = _db(tmp_path)
    v568.migrate(path)
    assert v568.rollback(path) is True
    conn = sqlite3.connect(path)
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert not ({'retail_transactions', 'retail_transaction_lines',
                     'retail_payments', 'retail_transaction_discounts'}
                    & tables)
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM enum_types').fetchone()[0] == 0
    finally:
        conn.close()
