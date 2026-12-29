# -*- coding: utf-8 -*-
"""[C3b / TP-28 2026-11-21] seeds.types 透传 document_role / direction。"""
import importlib.util
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import SeedDeclaration
from meta.core.seed_generator import render_migration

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


def _make_db(tmp_path):
    db_path = tmp_path / 'demo.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _header_row(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM type_definitions WHERE level='header'").fetchone()
    finally:
        conn.close()


def test_document_role_and_direction_written(tmp_path):
    db_path = _make_db(tmp_path)
    module = _load_module(tmp_path, _decl((HEADER,)))
    assert module.migrate(db_path) is True

    row = _header_row(db_path)
    assert row['document_role'] == 'negotiation'
    assert row['direction'] == 1
    assert row['description'] == '演示头类型'
    assert row['default_type_id'] is not None


def test_undeclared_optional_columns_not_in_insert(tmp_path, monkeypatch):
    """未声明 document_role/direction 时，INSERT 列集合不包含这两列。"""
    statements = []
    real_connect = sqlite3.connect

    def fake_connect(*args, **kwargs):
        conn = real_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, 'connect', fake_connect)

    header = {key: value for key, value in HEADER.items()
              if key not in ('document_role', 'direction')}
    db_path = _make_db(tmp_path)
    module = _load_module(tmp_path, _decl((header,)), name='seed_demo_plain')
    assert module.migrate(db_path) is True

    inserts = [sql for sql in statements
               if ' INTO type_definitions ' in sql
               and sql.lstrip().startswith('INSERT')]
    assert len(inserts) == 2
    assert all('document_role' not in sql for sql in inserts)
    assert all('direction' not in sql for sql in inserts)
