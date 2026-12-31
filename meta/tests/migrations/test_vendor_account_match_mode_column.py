# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建 vendor_accounts / 枚举表并查列与枚举值。
# ALLOW_SQLITE_SYNTAX: 迁移探针用例用 PRAGMA 查询列。
"""v406：vendor_accounts.invoice_match_mode 列 + 枚举字典注册。"""
import pytest

from meta.migrations import v406__vendor_account_invoice_match_mode as v406
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path, *, with_enums=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.execute('CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, name TEXT)')
    if with_enums:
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


def _columns(conn):
    return {row[1] for row in conn.execute('PRAGMA table_info(vendor_accounts)')}


def _enum_codes(conn):
    return [row[0] for row in conn.execute(
        'SELECT code FROM enum_values WHERE enum_type_id = ? ORDER BY sort_order',
        (v406.ENUM_TYPE_ID,))]


def test_migrate_adds_column_and_seeds_enum(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v406.migrate_conn(conn) is True
        conn.commit()
        assert v406.verify_conn(conn) is True
        assert 'invoice_match_mode' in _columns(conn)
        assert _enum_codes(conn) == [
            'po_based', 'gr_based', 'shipment_based', 'consignment_based']

        # 幂等：列与枚举值都不重复
        assert v406.migrate_conn(conn) is True
        conn.commit()
        assert _enum_codes(conn) == [
            'po_based', 'gr_based', 'shipment_based', 'consignment_based']
    finally:
        conn.close()


def test_migrate_without_enum_tables_still_adds_column(tmp_path):
    conn = _make_conn(tmp_path, with_enums=False)
    try:
        assert v406.migrate_conn(conn) is True
        conn.commit()
        assert v406.verify_conn(conn) is True
        assert 'invoice_match_mode' in _columns(conn)
    finally:
        conn.close()


def test_rollback_removes_column_and_enum(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v406.migrate_conn(conn) is True
        conn.commit()
        assert v406.rollback_conn(conn) is True
        conn.commit()
        assert 'invoice_match_mode' not in _columns(conn)
        assert _enum_codes(conn) == []
    finally:
        conn.close()
