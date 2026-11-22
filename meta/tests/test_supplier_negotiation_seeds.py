# -*- coding: utf-8 -*-
"""[TP-29 2026-11-21] supplier_negotiation 全量 seeds 声明与 v325 对齐。"""
import importlib
import importlib.util
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import check_declaration, load_declarations

MIGRATION = Path(__file__).resolve().parents[1] / 'migrations' / \
    'v339__supplier_negotiation_seed.py'

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT,
    document_category TEXT, line_category TEXT, is_default INTEGER,
    default_type_id INTEGER, number_sequence_id INTEGER,
    document_role TEXT, direction INTEGER, delivery_relevant INTEGER,
    description TEXT);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, pattern TEXT, scope_fields TEXT, date_field TEXT,
    start_value INTEGER, on_exhaust TEXT, preview TEXT, status TEXT,
    description TEXT, created_at TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, domain TEXT, target_bo TEXT,
    status TEXT DEFAULT 'active');
CREATE TABLE menus (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    page_type TEXT, object_types TEXT, primary_object_type TEXT,
    bo_bindings TEXT, required_permissions TEXT,
    required_any_permission INTEGER, data_permission_hint TEXT,
    page_config TEXT, parent_menu TEXT, icon TEXT, color TEXT,
    description TEXT, sort_order INTEGER, is_active INTEGER,
    show_in_sidebar INTEGER, auto_generated INTEGER);
CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE, name TEXT, scope_bo TEXT, trigger_action TEXT,
    priority INTEGER, status TEXT, description TEXT, created_at TEXT);
CREATE TABLE approval_policy_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER, group_no INTEGER, logic TEXT, field_id TEXT,
    operator TEXT, value_text TEXT, value_number REAL, value_json TEXT,
    created_at TEXT);
CREATE TABLE approval_policy_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER, step_no INTEGER, approver_type TEXT,
    approver_ref TEXT, approve_mode TEXT, created_at TEXT);
"""


def _load_migration():
    spec = importlib.util.spec_from_file_location('v339_seed', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_db(tmp_path):
    db_path = tmp_path / 'seed.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _count(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
    finally:
        conn.close()


def test_declaration_counts_and_bo():
    decl = load_declarations()['supplier_negotiation']
    assert [item['code'] for item in decl.types] == [
        'SN_RFQ', 'SN_RFI', 'SNL_GOODS', 'SNL_SERVICE']
    assert len(decl.permissions) == 11
    assert len(decl.control_parameters) == 3
    assert len(decl.menus) == 1
    assert len(decl.approval) == 1
    assert decl.approval[0]['code'] == 'SN_AWARD'
    # [TP-32 2026-11-21] RFQ / RFI 双序列已声明，首条保持兼容字段
    assert [item['code'] for item in decl.numberings] == ['RFQ', 'RFI']
    assert decl.numbering['code'] == 'RFQ'


def test_migration_matches_v325_constants():
    v325 = importlib.import_module('meta.migrations.v325__supplier_sourcing')
    module = _load_migration()

    assert {item['code'] for item in module.TYPES_HEADER} == \
        {item[0] for item in v325.HEADER_TYPES}
    assert {item['code'] for item in module.TYPES_LINE} == \
        {item[0] for item in v325.LINE_TYPES}
    assert set(module.PERMISSIONS) == {item[0] for item in v325.PERMISSIONS}
    assert [item['code'] for item in module.CONTROL_PARAMETERS] == \
        [item[0] for item in v325.PARAMS]

    menu = module.MENUS[0]
    for key in ('menu_code', 'menu_name', 'menu_path', 'parent_menu',
                'icon', 'color', 'sort_order', 'description'):
        assert menu[key] == v325.MENU[key], key
    assert module.APPROVALS[0]['code'] == v325.POLICY_CODE


def test_migration_idempotent_and_gate_clean(tmp_path):
    v325 = importlib.import_module('meta.migrations.v325__supplier_sourcing')
    module = _load_migration()
    db_path = _make_db(tmp_path)

    # [TP-32 2026-11-21] 模拟 v325 已落地 RFQ + RFI 两条序列；
    # v339 只声明 RFQ，RFI 由 v325 负责，声明侧校验需要两条都在。
    conn = sqlite3.connect(str(db_path))
    try:
        v325._do_sequences(conn)
        conn.commit()
    finally:
        conn.close()

    assert module.migrate(db_path) is True
    assert module.migrate(db_path) is True

    counts = {table: _count(db_path, table) for table in (
        'type_definitions', 'number_sequences', 'permissions',
        'control_parameter_defs', 'menus', 'approval_policies',
        'approval_policy_conditions', 'approval_policy_steps')}
    assert counts == {
        'type_definitions': 4, 'number_sequences': 2, 'permissions': 11,
        'control_parameter_defs': 3, 'menus': 1, 'approval_policies': 1,
        'approval_policy_conditions': 1, 'approval_policy_steps': 1,
    }

    decl = load_declarations()['supplier_negotiation']
    conn = sqlite3.connect(str(db_path))
    try:
        errors = [item for item in check_declaration(decl, conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
    assert errors == []
