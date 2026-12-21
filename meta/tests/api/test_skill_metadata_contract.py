# -*- coding: utf-8 -*-
"""技能与能力元数据契约测试（v599 + 方案 A）。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §10 / §11 AC12 / AC16
断言:
  1. 5 张新表 YAML ↔ v599 DDL ↔ generated_schema 字段集合一致；
  2. 3 张既有表扩展列 YAML ↔ generated ↔ v599.EXTEND_COLUMNS 一致；
  3. 7 组枚举被 YAML 引用且值集合一致；
  4. 权限 seeds.permissions ↔ v599.PERMISSION_SEED 一致；
  5. display_name_field / ui_view_config 三态齐备；
  6. resource_capability 语义更新（指向 person_skills）。
"""
import re
import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.migrations import v599__hcm_skills_metadata as v599

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'
GENERATED_SQL = SCHEMA_DIR / 'generated_schema.sql'

NEW_OBJECTS = {
    'skill_alias': 'skill_alias.yaml',
    'skill_relation': 'skill_relation.yaml',
    'skill_proficiency_level': 'skill_proficiency_level.yaml',
    'person_skill_evidence': 'person_skill_evidence.yaml',
    'skill_external_mapping': 'skill_external_mapping.yaml',
}

EXTENDED_OBJECTS = {
    'skill': 'skill.yaml',
    'person_skill': 'person_skill.yaml',
    'skill_requirement': 'skill_requirement.yaml',
}

AUTO_COLUMNS = {'created_by', 'updated_by', 'tenant_id', 'uid'}


@pytest.fixture(scope='module')
def documents():
    docs = {}
    for obj_id, filename in {**NEW_OBJECTS, **EXTENDED_OBJECTS}.items():
        with open(SCHEMA_DIR / filename, 'r', encoding='utf-8') as handle:
            docs[obj_id] = yaml.safe_load(handle)
    return docs


def _yaml_columns(doc):
    return {f.get('db_column') or f['id'] for f in doc.get('fields') or []}


def _generated_tables():
    sql = GENERATED_SQL.read_text(encoding='utf-8')
    tables = {}
    for match in re.finditer(
            r'CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\)', sql, re.S):
        cols = set()
        for line in match.group(2).splitlines():
            line = line.strip().rstrip(',')
            if not line or line.upper().startswith(('FOREIGN KEY', 'UNIQUE',
                                                    'PRIMARY KEY', 'CHECK')):
                continue
            cols.add(line.split()[0])
        tables[match.group(1)] = cols
    return tables


def _migration_tables():
    conn = sqlite3.connect(':memory:')
    try:
        for table in v599.TABLE_NAMES:
            conn.execute(v599.TABLE_DDL[table])
        return {table: {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % table)} for table in v599.TABLE_NAMES}
    finally:
        conn.close()


def test_new_tables_aligned_across_yaml_migration_and_generated(documents):
    generated = _generated_tables()
    migrated = _migration_tables()
    for obj_id, filename in NEW_OBJECTS.items():
        doc = documents[obj_id]
        table = doc['table_name']
        yaml_cols = _yaml_columns(doc)
        assert table in generated, 'generated_schema 缺表 %s' % table
        assert table in migrated, 'v599 缺表 %s' % table
        assert yaml_cols == (migrated[table] - AUTO_COLUMNS), (
            '%s YAML↔迁移字段不一致: %s'
            % (obj_id, yaml_cols ^ (migrated[table] - AUTO_COLUMNS)))
        assert (generated[table] - AUTO_COLUMNS) == yaml_cols, (
            '%s YAML↔generated 字段不一致: %s'
            % (obj_id, yaml_cols ^ (generated[table] - AUTO_COLUMNS)))


def test_extended_columns_present_in_yaml_generated_and_migration(documents):
    generated = _generated_tables()
    for obj_id, filename in EXTENDED_OBJECTS.items():
        doc = documents[obj_id]
        table = doc['table_name']
        yaml_cols = _yaml_columns(doc)
        generated_cols = generated[table] - AUTO_COLUMNS
        assert yaml_cols == generated_cols, (
            '%s YAML↔generated 字段不一致: %s'
            % (obj_id, yaml_cols ^ generated_cols))
        for name, _ddl in v599.EXTEND_COLUMNS[table]:
            assert name in yaml_cols, '%s 迁移扩展列不在 YAML: %s' % (table, name)


def test_enums_registered_and_referenced(documents):
    new_enum_ids = {entry[0] for entry in v599.NEW_ENUMS}
    assert len(new_enum_ids) == 7
    expected_values = {
        entry[0]: {code for code, _n, _e in entry[2]}
        for entry in v599.NEW_ENUMS}
    referenced = {}
    for obj_id, doc in documents.items():
        for field in doc.get('fields') or []:
            enum_type = (((field.get('value_help') or {}).get('source') or {})
                         .get('enum_type_id'))
            if not enum_type:
                continue
            if enum_type in ('person_skill_level_source', 'skill_type',
                             'skill_relation_type', 'skill_alias_source',
                             'skill_evidence_type', 'skill_evidence_status',
                             'skill_external_taxonomy'):
                assert enum_type in new_enum_ids
                referenced.setdefault(enum_type, set()).update(
                    v['value'] for v in (field.get('enum_values') or []))
    assert set(referenced) == new_enum_ids
    for enum_id, values in referenced.items():
        assert values == expected_values[enum_id], (
            '枚举值不一致: %s %s' % (enum_id, values ^ expected_values[enum_id]))


def test_permissions_mirror_yaml(documents):
    declared = set()
    for doc in documents.values():
        seeds = doc.get('seeds') or {}
        declared.update(seeds.get('permissions') or [])
    mirror = {code for code, _name, _source in v599.PERMISSION_SEED}
    assert declared == mirror == {'skill:manage', 'skill:verify', 'skill:read'}


def test_display_name_and_ui_three_states(documents):
    for obj_id in NEW_OBJECTS:
        doc = documents[obj_id]
        field_ids = {f['id'] for f in doc.get('fields') or []}
        display = doc.get('display_name_field')
        assert display and display in field_ids, (
            '%s display_name_field 未在 fields 中: %s' % (obj_id, display))
        ui = doc.get('ui_view_config') or {}
        columns = (ui.get('list') or {}).get('columns') or []
        assert columns, '%s ui.list.columns 为空' % obj_id
        assert any(c.get('field') != 'id' for c in columns)
        assert (ui.get('form') or {}).get('sections'), '%s form.sections 为空' % obj_id
        assert (ui.get('detail') or {}).get('facets'), '%s detail.facets 为空' % obj_id


def test_resource_capability_semantics_point_to_person_skills():
    doc = yaml.safe_load(
        (SCHEMA_DIR / 'resource_capability.yaml').read_text(encoding='utf-8'))
    assert 'person_skills' in doc['description']
    assert '非人员资源能力' in (doc.get('semantics') or {}).get('aliases', [])
    assert '技能持有' not in (doc.get('semantics') or {}).get('aliases', [])
    assert 'person_skills' in doc.get('description', '')
    text = (SCHEMA_DIR / 'resource_capability.yaml').read_text(encoding='utf-8')
    assert 'resource_capability_guard' in text


def test_v599_verify_on_temporary_db(tmp_path):
    """v599 verify + 幂等重放（不依赖全量种子库，避免冷启动 10 分钟）。"""
    import sqlite3 as _sqlite
    path = tmp_path / 'skill_contract.db'
    conn = _sqlite.connect(str(path))
    try:
        conn.executescript("""
            CREATE TABLE skills (
                id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
                status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1);
            CREATE TABLE person_skills (
                id INTEGER PRIMARY KEY AUTOINCREMENT, holder_party_id INTEGER,
                skill_id INTEGER, acquired_date TEXT,
                tenant_id INTEGER DEFAULT 1);
            CREATE TABLE skill_requirements (
                id INTEGER PRIMARY KEY AUTOINCREMENT, skill_id INTEGER,
                scope_type TEXT, scope_id INTEGER, effective_start_date TEXT,
                tenant_id INTEGER DEFAULT 1);
        """)
        conn.commit()
    finally:
        conn.close()
    assert v599.migrate(str(path)) is True
    assert v599.verify(str(path)) is True
    assert v599.migrate(str(path)) is True
    assert v599.verify(str(path)) is True


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
