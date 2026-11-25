# -*- coding: utf-8 -*-
"""[TP-32 2026-11-21] seeds.numbering 多序列：加载 / 校验 / 生成绑定。"""
import importlib
import sqlite3
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.seed_declaration import SeedDeclaration, check_declaration, load_declarations
from meta.core.seed_generator import render_migration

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
    code TEXT, name TEXT, pattern TEXT, date_field TEXT,
    start_value INTEGER, on_exhaust TEXT, status TEXT);
"""


def _make_db(tmp_path):
    db_path = tmp_path / 'multi.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _load_generated(source, name='generated_seed'):
    namespace = {'__name__': name}
    exec(compile(source, '<generated>', 'exec'), namespace)  # noqa: S102 - 生成物
    return SimpleNamespace(**namespace)


def _binding(db_path, code):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            'SELECT ns.code FROM type_definitions td '
            'LEFT JOIN number_sequences ns ON ns.id = td.number_sequence_id '
            'WHERE td.scope_bo=? AND td.code=?', ('demo', code)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


def test_supplier_negotiation_declares_two_numberings():
    decl = load_declarations()['supplier_negotiation']
    assert [item['code'] for item in decl.numberings] == ['RFQ', 'RFI']
    assert decl.numbering['code'] == 'RFQ'  # 首条兼容字段
    bindings = {item['code']: item.get('numbering') for item in decl.types
                if item.get('level') == 'header'}
    assert bindings == {'SN_RFQ': 'RFQ', 'SN_RFI': 'RFI'}


def test_numbering_matches_v325_constants():
    v325 = importlib.import_module('meta.migrations.v325__supplier_sourcing')
    decl = load_declarations()['supplier_negotiation']
    declared = {item['code']: item for item in decl.numberings}
    for code, name, pattern, date_field, start, on_exhaust, _desc in v325.SEQUENCES:
        item = declared[code]
        assert item['name'] == name
        assert item['pattern'] == pattern
        assert item['date_field'] == date_field
        assert item['start_value'] == start
        assert item['on_exhaust'] == on_exhaust
    assert set(declared) == {item[0] for item in v325.SEQUENCES}


def test_single_dict_numbering_backward_compatible(tmp_path):
    schema = tmp_path / 'demo.yaml'
    schema.write_text(
        'id: demo\nseeds:\n  bo: demo\n  numbering:\n    code: DEMO\n',
        encoding='utf-8')
    decl = load_declarations(tmp_path)['demo']
    assert decl.numbering == {'code': 'DEMO'}
    assert decl.numberings == ({'code': 'DEMO'},)


def test_render_and_migrate_binds_each_header(tmp_path):
    decl = SeedDeclaration(
        bo='demo', source='demo.yaml',
        numberings=({'code': 'SEQ_A'}, {'code': 'SEQ_B'}),
        types=(
            {'level': 'line', 'code': 'DL'},
            {'level': 'header', 'code': 'DA', 'numbering': 'SEQ_A'},
            {'level': 'header', 'code': 'DB', 'numbering': 'SEQ_B'},
        ),
    )
    module = _load_generated(render_migration(decl))
    db_path = _make_db(tmp_path)

    assert module.NUMBERING['code'] == 'SEQ_A'
    assert [item['code'] for item in module.NUMBERINGS] == ['SEQ_A', 'SEQ_B']
    assert module.migrate(db_path) is True
    assert module.migrate(db_path) is True  # 双跑幂等

    assert _binding(db_path, 'DA') == 'SEQ_A'
    assert _binding(db_path, 'DB') == 'SEQ_B'


def test_type_numbering_missing_from_declaration_is_error(tmp_path):
    decl = SeedDeclaration(
        bo='demo', source='demo.yaml',
        numberings=({'code': 'SEQ_A'},),
        types=({'level': 'header', 'code': 'DA', 'numbering': 'SEQ_B'},),
    )
    conn = sqlite3.connect(str(_make_db(tmp_path)))
    try:
        issues = check_declaration(decl, conn)
    finally:
        conn.close()
    errors = [item for item in issues if item.level == 'ERROR']
    assert any('未在 seeds.numbering 中' in item.message for item in errors)
