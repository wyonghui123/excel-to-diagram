# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走独立临时库
# ALLOW_RAW_SQL: 自建最小种子相关表验证能力矩阵体检只读行为
"""[C5 / TP-31 2026-11-21] 对象落地体检 --audit（只读能力矩阵）。"""
import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import load_declarations
from meta.core.seed_generator import (
    AUDIT_CAPABILITIES, _cli_main, audit_capabilities, render_audit)
from meta.tests import test_db_support as _tds

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / 'migrations'

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT,
    document_category TEXT, line_category TEXT, is_default INTEGER,
    default_type_id INTEGER, number_sequence_id INTEGER,
    document_role TEXT, direction INTEGER, delivery_relevant INTEGER,
    description TEXT);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, pattern TEXT, date_field TEXT,
    start_value INTEGER, on_exhaust TEXT, status TEXT);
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

SEED_CAPABILITIES = (
    'types', 'numbering', 'permissions', 'control_parameters',
    'menus', 'approval', 'doc_flow')


@pytest.fixture(autouse=True)
def _tenant_guard_relaxed(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_conn(tmp_path):
    conn = _tds.new_compat_conn('audit.db', tmp_path=tmp_path)
    conn.executescript(DDL)
    conn.commit()
    return conn


def _rows(rows):
    return {row['capability']: row for row in rows}


def test_audit_covers_nine_capabilities():
    rows = audit_capabilities('supplier_negotiation')
    assert [row['capability'] for row in rows] == list(AUDIT_CAPABILITIES)
    assert len(rows) == 9


def test_audit_reports_missing_before_migration(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        rows = _rows(audit_capabilities('supplier_negotiation', conn=conn))
    finally:
        conn.close()
    for capability in SEED_CAPABILITIES:
        if capability == 'doc_flow':
            # 未声明也无从按 BO 判定 ⇒ n/a
            assert rows[capability]['declared'] == 'no'
            assert rows[capability]['present'] == 'n/a'
            continue
        assert rows[capability]['declared'] == 'yes', capability
        assert rows[capability]['present'] == 'no', capability


def test_audit_reports_present_after_migration(tmp_path):
    conn = _make_conn(tmp_path)
    seed = _load(MIGRATIONS_DIR / 'v339__supplier_negotiation_seed.py', 'v339_audit')
    try:
        assert seed.migrate_conn(conn) is True
        rows = _rows(audit_capabilities('supplier_negotiation', conn=conn))
    finally:
        conn.close()
    for capability in SEED_CAPABILITIES:
        if capability == 'doc_flow':
            continue
        assert rows[capability]['present'] == 'yes', capability


def test_render_audit_is_read_only_text(tmp_path):
    conn = _make_conn(tmp_path)
    before = sorted(p.name for p in Path(tmp_path).iterdir())
    try:
        text = render_audit('supplier_negotiation', conn=conn)
        after = sorted(p.name for p in Path(tmp_path).iterdir())
    finally:
        conn.close()

    assert 'capability' in text and 'declared' in text and 'present' in text
    assert 'supplier_negotiation' in text
    assert before == after  # 不生成文件


def test_cli_audit_exit_code_zero(capsys):
    assert _cli_main(['--bo', 'supplier_negotiation', '--audit']) == 0
    out = capsys.readouterr().out
    assert 'types' in out and 'status' in out


def test_cli_audit_unknown_bo_returns_two(capsys):
    assert _cli_main(['--bo', 'not_declared_bo', '--audit']) == 2
    assert '未找到 seeds 声明' in capsys.readouterr().out


def test_declaration_still_loads_for_known_bo():
    assert 'supplier_negotiation' in load_declarations()
