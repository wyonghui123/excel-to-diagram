# -*- coding: utf-8 -*-
"""[C2 / TP-27 2026-11-21] seeds.approval：生成器幂等、闸门校验、缺表降级。"""
import importlib.util
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import SeedDeclaration, check_declaration
from meta.core.seed_generator import render_migration

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT);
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
    approver_ref TEXT, approve_mode TEXT,
    stage_no INTEGER DEFAULT 1, action_type TEXT DEFAULT 'approve',
    routing_json TEXT, sla_hours INTEGER, created_at TEXT);
"""


def _approval(steps):
    return {
        'code': 'DEMO_APPROVE',
        'name': '演示审批',
        'trigger_action': 'submit',
        'priority': 100,
        'conditions': (
            {'group_no': 1, 'logic': 'and', 'field_id': 'amount',
             'operator': '>=', 'value_number': 0.0},
        ),
        'steps': steps,
    }


def _decl(steps=None):
    steps = steps or (
        {'step_no': 1, 'approver_type': 'role',
         'approver_ref': 'manager', 'approve_mode': 'any'},
    )
    return SeedDeclaration(
        bo='demo_approval', source='demo.yaml', approval=(_approval(steps),))


def _load_module(tmp_path, decl, name='seed_demo'):
    path = tmp_path / (name + '.py')
    path.write_text(render_migration(decl), encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _count(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
    finally:
        conn.close()


def _make_db(tmp_path, with_approval=True):
    db_path = tmp_path / 'demo.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL if with_approval else
                           DDL.split('CREATE TABLE approval_policies')[0])
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_approval_seed_is_idempotent(tmp_path):
    decl = _decl()
    db_path = _make_db(tmp_path)
    module = _load_module(tmp_path, decl)

    assert module.migrate(db_path) is True
    assert _count(db_path, 'approval_policies') == 1
    assert _count(db_path, 'approval_policy_conditions') == 1
    assert _count(db_path, 'approval_policy_steps') == 1

    assert module.migrate(db_path) is True
    assert _count(db_path, 'approval_policies') == 1
    assert _count(db_path, 'approval_policy_conditions') == 1
    assert _count(db_path, 'approval_policy_steps') == 1

    conn = sqlite3.connect(str(db_path))
    try:
        errors = [item for item in check_declaration(decl, conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
    assert errors == []


def test_declared_but_missing_step_is_reported(tmp_path):
    """库中只有 1 个步骤，声明里多出的第 2 步应报 ERROR（不写库制造缺失）。"""
    db_path = _make_db(tmp_path)
    _load_module(tmp_path, _decl(), name='seed_one_step').migrate(db_path)

    two_steps = (
        {'step_no': 1, 'approver_type': 'role',
         'approver_ref': 'manager', 'approve_mode': 'any'},
        {'step_no': 2, 'approver_type': 'role',
         'approver_ref': 'director', 'approve_mode': 'all'},
    )
    conn = sqlite3.connect(str(db_path))
    try:
        errors = [item for item in check_declaration(_decl(two_steps), conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
    assert len(errors) == 1
    assert 'approval' in errors[0].item


def test_missing_tables_warns_without_failure(tmp_path):
    decl = _decl()
    db_path = _make_db(tmp_path, with_approval=False)
    module = _load_module(tmp_path, decl)

    assert module.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        issues = check_declaration(decl, conn)
    finally:
        conn.close()
    approval_issues = [item for item in issues
                       if item.item.startswith('seeds.approval')]
    assert approval_issues
    assert all(item.level == 'WARN' for item in approval_issues)
