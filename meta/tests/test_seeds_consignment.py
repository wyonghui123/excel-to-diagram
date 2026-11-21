# -*- coding: utf-8 -*-
"""[C8 2026-11-21] 寄售消耗 seeds 声明与生成迁移的一致性 / 幂等。"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import load_declarations

MIGRATION = Path(__file__).resolve().parents[1] / 'migrations' / \
    'v330__customer_consignment_seed.py'


def _load_migration():
    spec = importlib.util.spec_from_file_location('v330_seed', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _temp_db(tmp_path):
    conn = sqlite3.connect(str(tmp_path / 'seed.db'))
    conn.executescript("""
        CREATE TABLE type_definitions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT,
            document_category TEXT, line_category TEXT, is_default INTEGER,
            default_type_id INTEGER, number_sequence_id INTEGER);
        CREATE TABLE number_sequences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT, pattern TEXT, date_field TEXT,
            start_value INTEGER, on_exhaust TEXT, status TEXT);
        CREATE TABLE permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT);
        CREATE TABLE control_parameter_defs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT, name TEXT, domain TEXT, target_bo TEXT);
    """)
    conn.commit()
    return conn


def test_declaration_loaded():
    declaration = load_declarations().get('customer_consignment_consumption')
    assert declaration is not None
    assert declaration.numbering['code'] == 'CCC'
    assert [item['code'] for item in declaration.types] == ['CCC_STD']
    assert 'customer_consignment_consumption:confirm' in declaration.permissions


def test_generated_migration_matches_declaration():
    module = _load_migration()
    declaration = load_declarations()['customer_consignment_consumption']
    assert [item['code'] for item in module.TYPES_HEADER] == \
        [item['code'] for item in declaration.types]
    assert module.NUMBERING['code'] == declaration.numbering['code']
    assert set(module.PERMISSIONS) == set(declaration.permissions)
    assert [item['code'] for item in module.CONTROL_PARAMETERS] == \
        [item['code'] for item in declaration.control_parameters]


def test_migration_is_idempotent(tmp_path):
    module = _load_migration()
    db_path = tmp_path / 'seed.db'
    conn = _temp_db(tmp_path)
    conn.close()

    assert module.migrate(db_path) is True
    assert module.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        counts = {
            table: conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            for table in ('type_definitions', 'number_sequences',
                          'permissions', 'control_parameter_defs')
        }
    finally:
        conn.close()
    assert counts == {
        'type_definitions': 1,
        'number_sequences': 1,
        'permissions': 2,
        'control_parameter_defs': 1,
    }
