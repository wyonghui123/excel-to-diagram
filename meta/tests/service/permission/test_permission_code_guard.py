# -*- coding: utf-8 -*-
"""[C4 / TP-30 2026-11-21] 双段旧权限码守卫（WARN + 单段建议）。"""
import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

from meta.core.seed_declaration import SeedDeclaration, check_declaration

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT);
"""


def _issues(*codes):
    decl = SeedDeclaration(bo='sourcing_rule', source='inline',
                           permissions=tuple(codes))
    conn = _p2_mem_conn()
    conn.executescript(DDL)
    try:
        return list(check_declaration(decl, conn))
    finally:
        conn.close()


def test_double_segment_code_warns_with_suggestion():
    warnings = [item for item in _issues('sourcing_rule:sourcing_rule_create')
                if item.level == 'WARN']
    assert len(warnings) == 1
    assert warnings[0].item == 'seeds.permissions.sourcing_rule:sourcing_rule_create'
    assert 'sourcing_rule:create' in warnings[0].message
    assert warnings[0].fix_hint == '改用 sourcing_rule:create'


def test_single_segment_code_not_warned():
    warnings = [item for item in _issues('sourcing_rule:create')
                if item.level == 'WARN']
    assert warnings == []


def test_other_namespace_suffix_not_warned():
    """前缀重复但非 bo_ 形式（如 supplier_negotiation:read）不误报。"""
    warnings = [item for item in _issues('supplier_negotiation:read')
                if item.level == 'WARN']
    assert warnings == []

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
