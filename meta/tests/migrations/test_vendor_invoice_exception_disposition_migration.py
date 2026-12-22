# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库自建最小表，用文件声明豁免 raw-SQL 守卫。
"""v408：发票例外处置列 + 供应商级容差覆盖列 + 处置枚举。"""

import sqlite3

import pytest

from meta.migrations import v408__vendor_invoice_exception_disposition as v408


def _make_db(tmp_path, *, with_enum=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, name TEXT)')
    conn.execute(
        'CREATE TABLE vendor_invoices (id INTEGER PRIMARY KEY, status TEXT)')
    if with_enum:
        conn.execute(
            'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
            'category TEXT, mutability TEXT, dimension_schema TEXT, '
            'description TEXT, created_at TEXT)')
        conn.execute(
            'CREATE TABLE enum_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT, '
            'sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
            'created_at TEXT)')
    conn.commit()
    conn.close()
    return db_path


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % table)}
    finally:
        conn.close()


def _fetch(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def test_migrate_adds_columns_and_enum(tmp_path):
    db_path = _make_db(tmp_path)

    assert v408.migrate(db_path) is True
    assert v408.verify(db_path) is True

    assert 'invoice_price_tolerance_override' in _columns(
        db_path, 'vendor_accounts')
    assert 'invoice_qty_tolerance_override' in _columns(
        db_path, 'vendor_accounts')
    assert 'exception_owner_id' in _columns(db_path, 'vendor_invoices')
    assert 'exception_disposition' in _columns(db_path, 'vendor_invoices')

    codes = [r[0] for r in _fetch(
        db_path, 'SELECT code FROM enum_values WHERE enum_type_id = ? '
        'ORDER BY sort_order', (v408.ENUM_TYPE_ID,))]
    assert codes == [c[0] for c in v408.ENUM_VALUES]

    # 幂等
    assert v408.migrate(db_path) is True
    assert _fetch(
        db_path, 'SELECT COUNT(*) FROM enum_values WHERE enum_type_id = ?',
        (v408.ENUM_TYPE_ID,))[0][0] == len(v408.ENUM_VALUES)


def test_disposition_check_rejects_unknown_value(tmp_path):
    db_path = _make_db(tmp_path)
    assert v408.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO vendor_invoices (id, exception_disposition) "
                "VALUES (1, 'not_a_disposition')")
        conn.execute(
            "INSERT INTO vendor_invoices (id, exception_disposition) "
            "VALUES (2, 'price_adjust')")
        conn.execute(
            'INSERT INTO vendor_invoices (id, exception_owner_id) '
            'VALUES (3, 9)')
    finally:
        conn.close()


def test_migrate_without_enum_tables_still_adds_columns(tmp_path):
    db_path = _make_db(tmp_path, with_enum=False)

    assert v408.migrate(db_path) is True
    assert v408.verify(db_path) is True
    assert 'exception_disposition' in _columns(db_path, 'vendor_invoices')


def test_rollback_removes_columns_and_enum(tmp_path):
    db_path = _make_db(tmp_path)
    assert v408.migrate(db_path) is True

    assert v408.rollback(db_path) is True

    assert 'exception_owner_id' not in _columns(db_path, 'vendor_invoices')
    assert 'invoice_price_tolerance_override' not in _columns(
        db_path, 'vendor_accounts')
    assert _fetch(
        db_path, 'SELECT COUNT(*) FROM enum_types WHERE id = ?',
        (v408.ENUM_TYPE_ID,))[0][0] == 0
    assert v408.verify(db_path) is False


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
