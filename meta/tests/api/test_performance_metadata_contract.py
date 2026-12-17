# -*- coding: utf-8 -*-
"""[B3-T9] 绩效与目标元数据契约测试（§17.5）。

断言:
  1. YAML ↔ 迁移 DDL ↔ generated_schema.sql 逐表字段集合一致；
  2. 枚举: YAML 引用 ⊆ perf_* ∪ {active_status}；迁移 NEW_ENUMS 一致；
  3. 权限: YAML seeds.permissions ∪ {performance_result:read} = 迁移镜像；
  4. 状态机: transitions 端点 ⊆ 枚举值；动作 ⊆ 服务动作表；
  5. display_name_field 存在；
  6. ui_view_config 三态齐备；
  7. 不变量: effective_level_id 不落列；审批元数据可查到；v596 verify 通过。
"""
import re
import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.migrations import v596__hcm_performance_metadata as v596
from meta.services.performance_service import REVIEW_ACTION_TARGETS

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'
GENERATED_SQL = SCHEMA_DIR / 'generated_schema.sql'

#: BO id → YAML 文件名
OBJECTS = {
    'rating_scale': 'rating_scale.yaml',
    'rating_scale_level': 'rating_scale_level.yaml',
    'goal': 'goal.yaml',
    'performance_cycle': 'performance_cycle.yaml',
    'performance_template': 'performance_template.yaml',
    'performance_template_section': 'performance_template_section.yaml',
    'performance_review': 'performance_review.yaml',
    'performance_review_participant': 'performance_review_participant.yaml',
    'performance_review_item': 'performance_review_item.yaml',
    'performance_review_rating': 'performance_review_rating.yaml',
    'performance_feedback': 'performance_feedback.yaml',
    'calibration_session': 'calibration_session.yaml',
    'calibration_placement': 'calibration_placement.yaml',
}

#: 8 个状态对象 + 服务已注册动作表
STATUS_OBJECTS = {
    'goal': {'publish', 'flag_at_risk', 'clear_at_risk', 'achieve', 'reopen',
             'cancel'},
    'performance_template': {'activate', 'archive'},
    'performance_cycle': {'start', 'close', 'cancel'},
    'performance_review': set(REVIEW_ACTION_TARGETS.keys()),
    'performance_review_participant': {'start', 'submit', 'decline', 'cancel'},
    'performance_feedback': {'submit', 'decline'},
    'calibration_session': {'open', 'submit', 'cancel'},
    'rating_scale': {'activate', 'deactivate'},
}

ROUTE_PERMISSIONS = {'performance_result:read'}


@pytest.fixture(scope='module')
def documents():
    docs = {}
    for obj_id, filename in OBJECTS.items():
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
        name = match.group(1)
        cols = set()
        for line in match.group(2).splitlines():
            line = line.strip().rstrip(',')
            if not line or line.upper().startswith(('FOREIGN KEY', 'UNIQUE',
                                                    'PRIMARY KEY', 'CHECK')):
                continue
            cols.add(line.split()[0])
        tables[name] = cols
    return tables


def _migration_tables():
    conn = sqlite3.connect(':memory:')
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        for table in v596.TABLE_NAMES:
            conn.execute(v596.TABLE_DDL[table])
        result = {}
        for table in v596.TABLE_NAMES:
            result[table] = {row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table)}
        return result
    finally:
        conn.close()


AUTO_COLUMNS = {'created_by', 'updated_by', 'tenant_id', 'uid'}


def test_yaml_migration_generated_schema_aligned(documents):
    generated = _generated_tables()
    migrated = _migration_tables()
    for obj_id, doc in documents.items():
        table = doc['table_name']
        yaml_cols = _yaml_columns(doc)
        assert table in generated, 'generated_schema 缺表 %s' % table
        assert table in migrated, '迁移缺表 %s' % table
        assert yaml_cols == (migrated[table] - AUTO_COLUMNS), (
            '%s YAML↔迁移字段不一致: %s' % (obj_id,
                                       yaml_cols ^ (migrated[table] - AUTO_COLUMNS)))
        assert (generated[table] - AUTO_COLUMNS) == yaml_cols, (
            '%s YAML↔generated 字段不一致: %s' % (
                obj_id, yaml_cols ^ (generated[table] - AUTO_COLUMNS)))


def test_enum_references_registered(documents):
    new_enum_ids = {entry[0] for entry in v596.NEW_ENUMS}
    assert len(new_enum_ids) == 23
    assert all(eid.startswith('perf_') for eid in new_enum_ids)
    referenced = {}
    for obj_id, doc in documents.items():
        for field in doc.get('fields') or []:
            enum_type = (((field.get('value_help') or {}).get('source') or {})
                         .get('enum_type_id'))
            if not enum_type:
                continue
            assert enum_type.startswith('perf_') or enum_type == 'active_status', (
                '%s.%s 引用非 perf_* 枚举: %s' % (obj_id, field['id'], enum_type))
            if enum_type.startswith('perf_'):
                referenced.setdefault(enum_type, set()).update(
                    v['value'] for v in (field.get('enum_values') or []))
    assert set(referenced) <= new_enum_ids
    # 契约：除派生展示用的 overall_rating_source 外，迁移枚举组都被 YAML 引用
    assert set(referenced) == new_enum_ids - {'perf_overall_rating_source'}
    for enum_id, values in referenced.items():
        expected = {code for code, _n, _e in dict(
            (entry[0], entry[2]) for entry in v596.NEW_ENUMS)[enum_id]}
        assert values == expected, '枚举值不一致: %s %s' % (enum_id, values ^ expected)


def test_permissions_mirror_yaml(documents, db):
    declared = set()
    for doc in documents.values():
        seeds = doc.get('seeds') or {}
        declared.update(seeds.get('permissions') or [])
    mirror = {code for code, _name, _source in v596.PERMISSION_SEED}
    assert declared | ROUTE_PERMISSIONS == mirror
    pattern = re.compile(r'^[a-z][a-z0-9_]*:[a-z][a-z0-9_]*$')
    for code in mirror:
        assert pattern.match(code), '权限码必须单段 {bo}:{action}: %s' % code
    rows = {row[0] for row in db.conn.execute('SELECT code FROM permissions')}
    missing = mirror - rows
    assert not missing, 'permissions 表缺少: %s' % sorted(missing)


def test_transitions_endpoints_and_service_actions(documents):
    status_field_by_obj = {
        'goal': 'status', 'performance_template': 'status',
        'performance_cycle': 'status', 'performance_review': 'status',
        'performance_review_participant': 'status',
        'performance_feedback': 'status', 'calibration_session': 'status',
        'rating_scale': 'status',
    }
    for obj_id, allowed_actions in STATUS_OBJECTS.items():
        doc = documents[obj_id]
        transitions = doc.get('transitions') or []
        assert transitions, '%s 缺少 transitions 声明' % obj_id
        status_field = next(f for f in doc['fields']
                            if f['id'] == status_field_by_obj[obj_id])
        enums = {v['value'] for v in status_field.get('enum_values') or []}
        actions = set()
        for tr in transitions:
            actions.add(tr['action'])
            assert tr['to'] in enums, '%s transition to %s 不在枚举' % (
                obj_id, tr['to'])
            for state in tr.get('from') or []:
                assert state in enums, '%s transition from %s 不在枚举' % (
                    obj_id, state)
        assert actions <= allowed_actions, (
            '%s 存在服务未实现的幽灵动作: %s' % (obj_id, actions - allowed_actions))


def test_display_name_and_ui_three_states(documents):
    for obj_id, doc in documents.items():
        field_ids = {f['id'] for f in doc.get('fields') or []}
        display = doc.get('display_name_field')
        assert display and display in field_ids, (
            '%s display_name_field 未在 fields 中: %s' % (obj_id, display))
        ui = doc.get('ui_view_config') or {}
        list_cfg = ui.get('list') or {}
        columns = list_cfg.get('columns') or []
        assert columns, '%s ui.list.columns 为空' % obj_id
        assert any(c.get('field') != 'id' for c in columns), (
            '%s ui.list.columns 不能只有裸 ID' % obj_id)
        form = ui.get('form') or {}
        assert form.get('sections'), '%s ui.form.sections 为空' % obj_id
        detail = ui.get('detail') or {}
        assert detail.get('facets'), '%s ui.detail.facets 为空' % obj_id


def test_approval_metadata_and_no_effective_level_column(documents, db):
    from meta.core.approval_meta_loader import get_approval_meta
    meta = get_approval_meta('performance_review')
    assert meta.get('table') == 'performance_reviews'
    assert meta.get('decision_actions'), '审批决策动作未声明'
    columns = {row[1] for row in db.conn.execute(
        'PRAGMA table_info(performance_reviews)')}
    assert 'effective_level_id' not in columns, 'effective_level_id 不应落列'


def test_v596_verify_passes(db):
    assert v596.verify(db.path) is True
    # 幂等重放
    assert v596.migrate_conn(db.conn) is True
    assert v596.verify(db.path) is True
