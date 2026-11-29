# -*- coding: utf-8 -*-
"""v406：vendor_accounts.invoice_match_mode 列 + 枚举字典注册。"""

import sqlite3

from meta.migrations import v406__vendor_account_invoice_match_mode as v406


def _make_db(tmp_path, *, with_enums=True):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute('CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, name TEXT)')
    if with_enums:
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


def _columns(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute('PRAGMA table_info(vendor_accounts)')}
    finally:
        conn.close()


def _enum_codes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id = ? ORDER BY sort_order',
            (v406.ENUM_TYPE_ID,))]
    finally:
        conn.close()


def test_migrate_adds_column_and_seeds_enum(tmp_path):
    db_path = _make_db(tmp_path)

    assert v406.migrate(db_path) is True
    assert v406.verify(db_path) is True
    assert 'invoice_match_mode' in _columns(db_path)
    assert _enum_codes(db_path) == [
        'po_based', 'gr_based', 'shipment_based', 'consignment_based']

    # 幂等：列与枚举值都不重复
    assert v406.migrate(db_path) is True
    assert _enum_codes(db_path) == [
        'po_based', 'gr_based', 'shipment_based', 'consignment_based']


def test_migrate_without_enum_tables_still_adds_column(tmp_path):
    db_path = _make_db(tmp_path, with_enums=False)

    assert v406.migrate(db_path) is True
    assert v406.verify(db_path) is True
    assert 'invoice_match_mode' in _columns(db_path)


def test_rollback_removes_column_and_enum(tmp_path):
    db_path = _make_db(tmp_path)
    assert v406.migrate(db_path) is True

    assert v406.rollback(db_path) is True

    assert 'invoice_match_mode' not in _columns(db_path)
    assert _enum_codes(db_path) == []