# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走独立临时库
# ALLOW_RAW_SQL: 自建最小 type_definitions 表验证种子透传字段落库
"""[C3b / TP-28 2026-11-21] seeds.types 透传 document_role / direction。"""
import importlib.util

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import SeedDeclaration
from meta.core.seed_generator import render_migration
from meta.tests import test_db_support as _tds

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT,
    document_category TEXT, line_category TEXT, is_default INTEGER,
    default_type_id INTEGER, number_sequence_id INTEGER,
    document_role TEXT, direction INTEGER, delivery_relevant INTEGER,
    description TEXT);
"""

LINE = {'level': 'line', 'code': 'DEMO_LINE', 'name': '演示行',
        'line_category': 'material', 'delivery_relevant': True}
HEADER = {
    'level': 'header', 'code': 'DEMO_RFQ', 'name': '演示询价',
    'document_category': 'rfq', 'document_role': 'negotiation',
    'direction': 1, 'is_default': True, 'default_type': 'DEMO_LINE',
    'description': '演示头类型',
}


@pytest.fixture(autouse=True)
def _tenant_guard_relaxed(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')


def _decl(headers):
    return SeedDeclaration(bo='demo_obj', source='demo.yaml',
                           types=tuple(list(headers) + [LINE]))


def _load_module(tmp_path, decl, name='seed_demo_type'):
    path = tmp_path / (name + '.py')
    path.write_text(render_migration(decl), encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_conn(tmp_path):
    conn = _tds.new_compat_conn('demo.db', tmp_path=tmp_path)
    conn.executescript(DDL)
    conn.commit()
    return conn


def _header_row(conn):
    return conn.execute(
        "SELECT document_role, direction, description, default_type_id "
        "FROM type_definitions WHERE level='header'").fetchone()


class _TracingConn:
    """记录经 conn.execute 提交的 SQL，双后端均可观察（兼容 conn 无 set_trace_callback）。"""

    def __init__(self, inner):
        self._inner = inner
        self.statements = []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        return self._inner.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_document_role_and_direction_written(tmp_path):
    conn = _make_conn(tmp_path)
    module = _load_module(tmp_path, _decl((HEADER,)))
    try:
        assert module.migrate_conn(conn) is True
        row = _header_row(conn)
    finally:
        conn.close()
    assert row[0] == 'negotiation'
    assert row[1] == 1
    assert row[2] == '演示头类型'
    assert row[3] is not None


def test_undeclared_optional_columns_not_in_insert(tmp_path):
    """未声明 document_role/direction 时，INSERT 列集合不包含这两列。"""
    header = {key: value for key, value in HEADER.items()
              if key not in ('document_role', 'direction')}
    conn = _make_conn(tmp_path)
    tracer = _TracingConn(conn)
    module = _load_module(tmp_path, _decl((header,)), name='seed_demo_plain')
    try:
        assert module.migrate_conn(tracer) is True
    finally:
        conn.close()

    inserts = [sql for sql in tracer.statements
               if ' INTO type_definitions ' in sql
               and sql.lstrip().startswith('INSERT')]
    assert len(inserts) == 2
    assert all('document_role' not in sql for sql in inserts)
    assert all('direction' not in sql for sql in inserts)
