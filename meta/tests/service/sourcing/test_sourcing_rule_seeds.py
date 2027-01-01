# -*- coding: utf-8 -*-
"""[TP-30 2026-11-21] sourcing_rule / sourcing_mode_policy 权限种子声明。"""
import importlib.util
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import check_declaration, load_declarations
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / 'migrations'
CASES = (
    ('sourcing_rule', MIGRATIONS_DIR / 'v340__sourcing_rule_seed.py'),
    ('sourcing_mode_policy', MIGRATIONS_DIR / 'v341__sourcing_mode_policy_seed.py'),
)

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT);
"""


def _load_migration(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_conn(tmp_path):
    conn = _tds.new_compat_conn('seed.db', tmp_path=tmp_path)
    conn.executescript(DDL)
    conn.commit()
    return conn


@pytest.mark.parametrize('bo,path', CASES)
def test_declaration_uses_single_segment_codes(bo, path):
    decl = load_declarations()[bo]
    assert list(decl.permissions) == [
        bo + ':create', bo + ':read', bo + ':update', bo + ':delete']
    module = _load_migration(path, 'seed_' + bo)
    assert list(module.PERMISSIONS) == list(decl.permissions)


@pytest.mark.parametrize('bo,path', CASES)
def test_seed_is_create_only_and_touches_no_tenant_config_tables(bo, path):
    """D3 升级不覆盖：寻源种子仅补平台权限（create-only），不写租户配置表。"""
    source = path.read_text(encoding='utf-8')
    assert 'UPDATE ' not in source
    assert 'DELETE ' not in source
    for table in ('sourcing_rules', 'sourcing_rule_lines',
                  'sourcing_rule_assignments', 'sourcing_mode_policies'):
        assert table not in source


@pytest.mark.parametrize('bo,path', CASES)
def test_migration_idempotent_and_gate_clean(bo, path, tmp_path):
    module = _load_migration(path, 'seed_' + bo)
    conn = _make_conn(tmp_path)
    try:
        assert module.migrate_conn(conn) is True
        assert module.migrate_conn(conn) is True

        total = conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0]
        errors = [item for item in check_declaration(load_declarations()[bo], conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
    assert total == 4
    assert errors == []
