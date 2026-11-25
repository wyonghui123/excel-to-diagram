# ALLOW_RAW_SQL: 本文件在 tmp_path 临时库上执行 DDL 并直接读种子表，守卫豁免。
# -*- coding: utf-8 -*-
"""[Spec §16/§17.7] pricing 域种子：声明校验 / check / 生成器测试。"""
import copy
import importlib.util
import sqlite3

import pytest
import yaml

from meta.core.pricing_seed import (
    CONFIG_OBJECTS,
    DECLARATION_PATH,
    check_pricing,
    inventory,
    load_declaration,
    render_migration,
    validate,
)

DDL = (
    "CREATE TABLE factor_catalogs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "object_type TEXT NOT NULL, field_id TEXT NOT NULL, "
    "source_type TEXT NOT NULL DEFAULT 'master', "
    "is_price_relevant INTEGER NOT NULL DEFAULT 1, description TEXT, "
    "created_at TEXT, updated_at TEXT)",
    "CREATE TABLE key_schemas (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, key_fields TEXT NOT NULL, "
    "description TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE lookup_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, steps TEXT NOT NULL, "
    "description TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE rate_types (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, rate_class TEXT NOT NULL, "
    "calc_type TEXT NOT NULL DEFAULT 'percent', "
    "rate_source TEXT NOT NULL DEFAULT 'rate_record', "
    "sign TEXT NOT NULL DEFAULT '+', rounding TEXT, numeric_field TEXT, "
    "display_scale TEXT, exclusion_group_id INTEGER, "
    "manual_allowed INTEGER NOT NULL DEFAULT 0, "
    "mandatory INTEGER NOT NULL DEFAULT 0, "
    "statistical INTEGER NOT NULL DEFAULT 0, lookup_sequence_id INTEGER, "
    "description TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE exclusion_groups (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, members TEXT NOT NULL, "
    "resolution TEXT NOT NULL, description TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE rate_tables (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, type TEXT, "
    "currency TEXT NOT NULL, owner_org_id INTEGER, "
    "status TEXT NOT NULL DEFAULT 'draft', description TEXT, "
    "created_at TEXT, updated_at TEXT)",
    "CREATE TABLE calc_procedures (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, "
    "procedure_type TEXT NOT NULL DEFAULT 'pricing', "
    "result_semantic TEXT NOT NULL DEFAULT 'price', currency TEXT, "
    "subtotal_keys TEXT, description TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE calc_procedure_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "calc_procedure_id INTEGER NOT NULL, seq INTEGER NOT NULL, "
    "element_type TEXT NOT NULL, rate_type_id INTEGER, condition INTEGER, "
    "params TEXT, rolling INTEGER NOT NULL DEFAULT 0, base_step INTEGER, "
    "subtotal_key TEXT, description TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE pricing_determinations (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, sales_org_id INTEGER, "
    "order_type_id INTEGER, rate_table_id INTEGER, "
    "calc_procedure_id INTEGER NOT NULL, lookup_sequence_id INTEGER, "
    "currency TEXT, seq INTEGER NOT NULL DEFAULT 100, valid_from TEXT, "
    "valid_to TEXT, status TEXT NOT NULL DEFAULT 'draft', description TEXT, "
    "created_at TEXT, updated_at TEXT)",
    "CREATE TABLE rate_records (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "code TEXT UNIQUE NOT NULL, rate_table_id INTEGER, rate_type_id INTEGER, "
    "keys TEXT, rate REAL, status TEXT NOT NULL DEFAULT 'active')",
    "CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT, name TEXT)",
    "CREATE TABLE calc_results (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE calc_details (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE adjustments (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE allocation_results (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE cumulative_usages (id INTEGER PRIMARY KEY AUTOINCREMENT)",
)


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / 'pricing.db'
    conn = sqlite3.connect(str(path))
    for sql in DDL:
        conn.execute(sql)
    conn.commit()
    conn.close()
    return path


@pytest.fixture(scope='module')
def decl():
    return load_declaration()


@pytest.fixture()
def raw():
    return copy.deepcopy(
        yaml.safe_load(DECLARATION_PATH.read_text(encoding='utf-8')))


def _load_module(source, tmp_path, name):
    path = tmp_path / (name + '.py')
    path.write_text(source, encoding='utf-8')
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _migrate(decl, db, tmp_path, name='pricing_seed'):
    module = _load_module(render_migration(decl), tmp_path, name)
    assert module.migrate(db, skip_backup=True) is True
    return module


def _counts(db):
    conn = sqlite3.connect(str(db))
    try:
        return {
            table: conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
            for table in ('factor_catalogs', 'key_schemas', 'lookup_sequences',
                          'rate_types', 'rate_tables', 'calc_procedures',
                          'calc_procedure_steps', 'pricing_determinations',
                          'rate_records')
        }
    finally:
        conn.close()


# ── P1 声明 ─────────────────────────────────────────────────────────────────

def test_declaration_covers_13_config_objects(decl):
    # calc_procedure_step 内嵌在 calc_procedure.steps，不单独成节
    assert set(decl.records) == set(CONFIG_OBJECTS) - {'calc_procedure_step'}
    assert len(decl.steps) == 2
    for bo in ('exclusion_group', 'allocation_rule', 'usage_group',
               'pricing_period', 'external_rate_source'):
        assert decl.records[bo] == (), bo


def test_declaration_has_no_runtime_or_rate_record(decl):
    assert 'rate_record' not in decl.records
    for bo in ('calc_result', 'calc_detail', 'adjustment',
               'allocation_result', 'cumulative_usage'):
        assert bo not in decl.records


# ── P2 生成 ─────────────────────────────────────────────────────────────────

def test_generated_sql_is_create_only(decl):
    source = render_migration(decl)
    assert 'UPDATE ' not in source
    assert 'DELETE ' not in source
    assert 'date.today' not in source
    for forbidden in ('rate_records', 'calc_results', 'calc_details',
                      'adjustments', 'allocation_results', 'cumulative_usages'):
        assert forbidden not in source


def test_generated_source_is_deterministic(decl):
    assert render_migration(decl) == render_migration(decl)
    assert "DECLARED_AT = '2026-11-18'" in render_migration(decl)


def test_generate_then_check_has_no_error(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        issues = check_pricing(conn, decl)
    finally:
        conn.close()
    assert [i.message for i in issues if i.level == 'ERROR'] == []


def test_second_run_is_idempotent(db, decl, tmp_path):
    module = _migrate(decl, db, tmp_path)
    before = _counts(db)
    assert module.migrate(db, skip_backup=True) is True
    assert _counts(db) == before
    assert before == {
        'factor_catalogs': 5,
        'key_schemas': 2,
        'lookup_sequences': 2,
        'rate_types': 6,
        'rate_tables': 1,
        'calc_procedures': 1,
        'calc_procedure_steps': 2,
        'pricing_determinations': 1,
        'rate_records': 0,
    }


def test_references_are_resolved_to_ids(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        key_schema_id = conn.execute(
            "SELECT id FROM key_schemas WHERE code='KS_ITEM'").fetchone()[0]
        sequence_id = conn.execute(
            "SELECT id FROM lookup_sequences WHERE code='LK_ITEM_STD'").fetchone()[0]
        rate_type_id = conn.execute(
            "SELECT id FROM rate_types WHERE code='RT_LIST_PRICE'").fetchone()[0]

        slots = conn.execute(
            'SELECT steps FROM lookup_sequences WHERE id=?', (sequence_id,)).fetchone()[0]
        import json
        assert json.loads(slots)[0]['key_schema_id'] == key_schema_id

        bound = conn.execute(
            'SELECT lookup_sequence_id FROM rate_types WHERE id=?',
            (rate_type_id,)).fetchone()[0]
        assert bound == sequence_id

        steps = conn.execute(
            'SELECT seq, rate_type_id FROM calc_procedure_steps ORDER BY seq').fetchall()
        assert steps == [(10, rate_type_id), (20, None)]
    finally:
        conn.close()


def test_publish_state_and_pinned_date(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        status = conn.execute(
            "SELECT status FROM rate_tables WHERE code='PL_STD'").fetchone()[0]
        assert status == 'approved'
        row = conn.execute(
            "SELECT status, valid_from FROM pricing_determinations WHERE code='PD_STD'"
        ).fetchone()
        assert row == ('active', '2026-01-01')
    finally:
        conn.close()


def test_check_on_empty_db_reports_declared_rows(db, decl):
    conn = sqlite3.connect(str(db))
    try:
        issues = check_pricing(conn, decl)
    finally:
        conn.close()
    errors = [i for i in issues if i.level == 'ERROR']
    # 5 因子 + 2 类别 + 2 序列 + 6 费率类型 + 价目表 + 过程 + 确定规则
    assert len(errors) == 18, [i.item for i in errors]


def test_rate_record_reference_integrity(db, decl):
    conn = sqlite3.connect(str(db))
    try:
        conn.execute(
            "INSERT INTO rate_records (code, keys, status) VALUES "
            "('PT_ITEM_999', '{\"item_id\": 999}', 'active')")
        conn.commit()
        issues = check_pricing(conn, decl)
    finally:
        conn.close()
    assert any(i.bo == 'rate_record' and i.level == 'ERROR' for i in issues)


def test_inventory_layers(db, decl, tmp_path):
    _migrate(decl, db, tmp_path)
    conn = sqlite3.connect(str(db))
    try:
        rows = inventory(handle=conn, decl=decl)
    finally:
        conn.close()
    assert len(rows) == 19
    assert sum(1 for r in rows if r['layer'] == 'config') == 13
    assert sum(1 for r in rows if r['layer'] == 'business') == 1
    assert sum(1 for r in rows if r['layer'] == 'result') == 5
    by_bo = {r['bo']: r for r in rows}
    assert by_bo['calc_procedure_step']['declared'] == 2
    assert by_bo['calc_procedure_step']['db_rows'] == 2
    assert by_bo['allocation_rule']['declared'] == 0
    assert by_bo['calc_result']['declared'] is None


# ── 声明校验拒绝 ─────────────────────────────────────────────────────────────

def test_validation_rejects_runtime_object(raw):
    raw['records']['calc_result'] = []
    with pytest.raises(ValueError, match='D 类'):
        validate(raw)


def test_validation_rejects_rate_record(raw):
    raw['records']['rate_record'] = []
    with pytest.raises(ValueError, match='rate_record'):
        validate(raw)


def test_validation_rejects_numeric_reference(raw):
    raw['records']['rate_type'][0]['lookup_sequence'] = 1
    with pytest.raises(ValueError, match=r'\{bo, code\}'):
        validate(raw)


def test_validation_requires_valid_from(raw):
    raw['records']['pricing_determination'][0].pop('valid_from')
    with pytest.raises(ValueError, match='valid_from'):
        validate(raw)


def test_validation_rejects_draft_rate_table(raw):
    raw['records']['rate_table'][0]['status'] = 'draft'
    with pytest.raises(ValueError, match='approved'):
        validate(raw)


def test_validation_rejects_unknown_operator(raw):
    raw['records']['calc_procedure'][0]['steps'][0]['element_type'] = 'bogus'
    with pytest.raises(ValueError, match='算子'):
        validate(raw)


def test_validation_rejects_non_empty_empty_only(raw):
    raw['records']['allocation_rule'] = [{'code': 'AR_X'}]
    with pytest.raises(ValueError, match='显式空'):
        validate(raw)


def test_validation_rejects_duplicate_natural_key(raw):
    raw['records']['rate_table'].append(dict(raw['records']['rate_table'][0]))
    with pytest.raises(ValueError, match='自然键重复'):
        validate(raw)


def test_validation_requires_declared_at(raw):
    raw.pop('declared_at')
    with pytest.raises(ValueError, match='declared_at'):
        validate(raw)
