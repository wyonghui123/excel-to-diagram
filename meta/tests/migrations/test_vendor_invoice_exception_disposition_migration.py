# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库自建最小表并查询列与枚举值。
# ALLOW_SQLITE_SYNTAX: enum_values 自增主键 DDL 按后端选 BIGSERIAL / AUTOINCREMENT，PRAGMA 查询列由 compat 层支持。
# ALLOW_BROAD_RAISES: CHECK 约束违约异常双后端类型不同（sqlite3.IntegrityError vs psycopg2 CheckViolation），断言消息含 check 关键字。
"""v408：发票例外处置列 + 供应商级容差覆盖列 + 处置枚举。"""

import pytest

from meta.migrations import v408__vendor_invoice_exception_disposition as v408
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path, *, with_enum=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, name TEXT)')
    conn.execute(
        'CREATE TABLE vendor_invoices (id INTEGER PRIMARY KEY, status TEXT)')
    if with_enum:
        conn.execute(
            'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
            'category TEXT, mutability TEXT, dimension_schema TEXT, '
            'description TEXT, created_at TEXT)')
        pk = ('BIGSERIAL PRIMARY KEY' if getattr(conn, 'is_pg_shim', False)
              else 'INTEGER PRIMARY KEY AUTOINCREMENT')
        conn.execute(
            'CREATE TABLE enum_values (id %s, '
            'enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT, '
            'sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
            'created_at TEXT)' % pk)
    conn.commit()
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def test_migrate_adds_columns_and_enum(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v408.migrate_conn(conn) is True
        conn.commit()
        assert v408.verify_conn(conn) is True

        assert 'invoice_price_tolerance_override' in _columns(
            conn, 'vendor_accounts')
        assert 'invoice_qty_tolerance_override' in _columns(
            conn, 'vendor_accounts')
        assert 'exception_owner_id' in _columns(conn, 'vendor_invoices')
        assert 'exception_disposition' in _columns(conn, 'vendor_invoices')

        codes = [r[0] for r in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id = ? '
            'ORDER BY sort_order', (v408.ENUM_TYPE_ID,)).fetchall()]
        assert codes == [c[0] for c in v408.ENUM_VALUES]

        # 幂等
        assert v408.migrate_conn(conn) is True
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM enum_values WHERE enum_type_id = ?',
            (v408.ENUM_TYPE_ID,)).fetchone()[0] == len(v408.ENUM_VALUES)
    finally:
        conn.close()


def test_disposition_check_rejects_unknown_value(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v408.migrate_conn(conn) is True
        conn.commit()
        with pytest.raises(Exception) as excinfo:
            conn.execute(
                "INSERT INTO vendor_invoices (id, exception_disposition) "
                "VALUES (1, 'not_a_disposition')")
        assert 'check' in str(excinfo.value).lower()
        conn.rollback()
        conn.execute(
            "INSERT INTO vendor_invoices (id, exception_disposition) "
            "VALUES (2, 'price_adjust')")
        conn.execute(
            'INSERT INTO vendor_invoices (id, exception_owner_id) '
            'VALUES (3, 9)')
        conn.commit()
    finally:
        conn.close()


def test_migrate_without_enum_tables_still_adds_columns(tmp_path):
    conn = _make_conn(tmp_path, with_enum=False)
    try:
        assert v408.migrate_conn(conn) is True
        conn.commit()
        assert v408.verify_conn(conn) is True
        assert 'exception_disposition' in _columns(conn, 'vendor_invoices')
    finally:
        conn.close()


def test_rollback_removes_columns_and_enum(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v408.migrate_conn(conn) is True
        conn.commit()
        assert v408.rollback_conn(conn) is True
        conn.commit()
        assert 'exception_owner_id' not in _columns(conn, 'vendor_invoices')
        assert 'invoice_price_tolerance_override' not in _columns(
            conn, 'vendor_accounts')
        assert conn.execute(
            'SELECT COUNT(*) FROM enum_types WHERE id = ?',
            (v408.ENUM_TYPE_ID,)).fetchone()[0] == 0
        assert v408.verify_conn(conn) is False
    finally:
        conn.close()
