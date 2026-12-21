# ALLOW_RAW_SQL: T-Q9 #6 在临时库运行 v344 种子后只读查询 case_types(QUALITY) 行。
# -*- coding: utf-8 -*-
"""T-Q9：质量主数据元数据契约基线（metadata-only，P0 零 DDL / 零 YAML 变更）。

依据: docs/specs/spec-quality-master-data-2026-12-20.md §4.6（断言 #1~#13）
口径: 固化现状与允许清单（只减不增）；P1 T-Q5a~T-Q5g / T-Q6 修复后收缩清单。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core import yaml_compat as yaml
from meta.migrations import v344__quality_inspection_seed as v344
from meta.migrations import v632__quality_master_data_alignment as v632
from meta.tests.shared.schema_subset import create_tables

pytestmark = pytest.mark.unit

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
SCHEMA_DIR = os.path.join(REPO_ROOT, 'meta', 'schemas')

SCHEMA_NAMES = (
    'inspection_characteristic', 'inspection_plan', 'inspection_plan_line',
    'inspection', 'inspection_line',
)
TABLE_NAMES = {
    'inspection_characteristic': 'inspection_characteristics',
    'inspection_plan': 'inspection_plans',
    'inspection_plan_line': 'inspection_plan_lines',
    'inspection': 'inspections',
    'inspection_line': 'inspection_lines',
}

QUALITY_PERMISSIONS = {
    'quality_characteristic:read', 'quality_characteristic:manage',
    'quality_plan:read', 'quality_plan:manage', 'quality_plan:approve',
    'quality_inspection:read', 'quality_inspection:create',
    'quality_inspection:record', 'quality_inspection:complete',
    'quality_inspection:cancel', 'quality_inspection:override_release',
}
#: T-Q5b / P2-1：绑定全局枚举的字段 → enum_type_id
ENUM_BINDINGS = {
    ('inspection_plan', 'inspection_type'): 'quality_inspection_type',
    ('inspection', 'inspection_type'): 'quality_inspection_type',
    ('inspection_characteristic', 'severity'): 'quality_severity',
    ('inspection_line', 'severity'): 'quality_severity',
    ('inspection_plan', 'sampling_method'): 'quality_sampling_method',
    ('inspection_plan_line', 'sampling_method'): 'quality_sampling_method',
    ('inspection', 'sampling_method'): 'quality_sampling_method',
    # P2-5（v647）：AQL 检验水平
    ('inspection_plan', 'inspection_level'): 'quality_aql_inspection_level',
    ('inspection_plan_line', 'inspection_level'): 'quality_aql_inspection_level',
    ('inspection', 'inspection_level'): 'quality_aql_inspection_level',
}
CRUD_SUFFIXES = ('create', 'read', 'update', 'delete')
#: 审计派生虚拟字段（meta/core/audit_derived_fields.py 全对象统一注入，非 DDL 列）
VIRTUAL_FIELDS = {'updated_at'}

# --- 允许清单（只减不增；P1 修复后从清单移除） ---
ALLOWED_VALUE_HELP_RELATION_GAPS = {
    ('inspection', 'source_doc_id'),
    ('inspection', 'source_line_id'),
    ('inspection', 'batch_id'),
    ('inspection', 'serial_id'),
}
ALLOWED_DUPLICATE_LOCAL_ENUMS = set()
ALLOWED_ENUM_FIELDS = {
    'inspection_characteristic': {'data_type', 'severity', 'status'},
    'inspection_plan': {'inspection_type', 'status', 'sampling_method',
                        'inspection_level'},
    'inspection_plan_line': {'sampling_method', 'inspection_level'},
    'inspection': {
        'inspection_type', 'source_doc_type', 'quality_status_before',
        'scope_type', 'sampling_method', 'serial_disposition_mode',
        'matched_reason', 'policy_value', 'status', 'result', 'disposition',
        'inspection_level',
    },
    'inspection_line': {'data_type', 'severity', 'result_state'},
}
ALLOWED_PLAN_LIST_COLUMN_GAPS = set()
ALLOWED_PLAN_RELATION_GAPS = set()

TABLES_V344 = (
    'permissions', 'menus', 'case_types', 'number_sequences',
    'enum_types', 'enum_values', 'type_definitions',
    'control_parameter_defs', 'control_parameter_values',
    'permission_sets', 'permission_set_permissions',
)


def _load(name):
    path = os.path.join(SCHEMA_DIR, '%s.yaml' % name)
    with open(path, encoding='utf-8') as handle:
        return yaml.safe_load(handle.read())


def _all_schemas():
    return {name: _load(name) for name in SCHEMA_NAMES}


def _enum_values(field):
    return [item.get('value') for item in (field.get('enum_values') or [])]


def _snapshot_columns():
    sql = open(os.path.join(SCHEMA_DIR, 'generated_schema.sql'),
               encoding='utf-8').read()
    result = {}
    for schema_name, table in TABLE_NAMES.items():
        match = re.search(
            r'CREATE TABLE IF NOT EXISTS %s\s*\((.*?)\n\);?' % table, sql, re.S)
        assert match, '快照缺少表 %s' % table
        columns = re.findall(
            r'^\s{4}([a-z_][a-z0-9_]*)\s+(?:INTEGER|TEXT|REAL|NUMERIC|BLOB|'
            r'VARCHAR|TIMESTAMP|DATETIME|DATE|BOOLEAN)',
            match.group(1), re.M)
        result[schema_name] = set(columns)
    return result


def _walk_uvc_fields(node, found):
    if isinstance(node, dict):
        for key, value in node.items():
            if key == 'field' and isinstance(value, str):
                found.add(value)
            elif key == 'fields' and isinstance(value, list):
                found.update(item for item in value if isinstance(item, str))
            else:
                _walk_uvc_fields(value, found)
    elif isinstance(node, list):
        for item in node:
            _walk_uvc_fields(item, found)
    return found


def _collect_permission_literals(data):
    codes = set()
    auth = ((data.get('authorization') or {}).get('permissions') or {})
    codes.update(v for v in auth.values() if isinstance(v, str))
    uvc = data.get('ui_view_config') or {}

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == 'permission' and isinstance(value, str) and value:
                    codes.add(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(uvc)
    for key, value in (data.get('category_config') or {}).items():
        if key.endswith('_permission') and isinstance(value, str):
            codes.add(value)
    for rule in (data.get('rules') or []):
        ref = str(rule.get('action_ref') or '')
        if ':' in ref:
            codes.add(ref)
    for transition in (data.get('transitions') or []):
        perm = transition.get('permission')
        if isinstance(perm, str) and perm:
            codes.add(perm)
    for action in (data.get('ui_actions') or {}).values():
        perm = (action or {}).get('permission')
        if isinstance(perm, str) and perm:
            codes.add(perm)
    return codes


def _make_v344_db(tmp_path):
    path = tmp_path / 'quality_v344_metadata.db'
    conn = sqlite3.connect(str(path))
    create_tables(conn, list(TABLES_V344))
    conn.execute(
        'INSERT INTO permission_sets (id, code, name, is_active, is_system) '
        "VALUES (1, 'admin', '系统管理员', 1, 1), "
        "(2, 'editor', '编辑者', 1, 1), (3, 'viewer', '查看者', 1, 1)")
    conn.execute(
        "INSERT INTO number_sequences (id, code, name, pattern, date_field, "
        "start_value, on_exhaust, status) VALUES (25, 'CASE_NO', '议题编号', "
        "'CASE-{DATE:yyyymm}-{SEQ:4}', 'created_at', 1, 'error', 'active')")
    conn.execute(
        "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
        "parent_menu, sort_order, is_active, show_in_sidebar, auto_generated) "
        "VALUES ('quality-management', '质量管理', '', 'custom_page', '', "
        "100, 1, 1, 0)")
    conn.commit()
    conn.close()
    assert v344.migrate(str(path)) is True
    return path


def test_tq9_1_ui_view_config_present():
    for name, data in _all_schemas().items():
        uvc = data.get('ui_view_config')
        assert isinstance(uvc, dict) and uvc, name
        assert (uvc.get('list') or {}).get('columns'), name
        assert (uvc.get('form') or {}).get('sections'), name


def test_tq9_2_permissions_match_v344_and_auto_crud():
    v344_codes = {code for code, _label in v344.PERMISSIONS}
    # T-Q5d：v344 的 9 条不动，新增 2 条 read 码由 v635 迁移补齐
    assert v344_codes <= QUALITY_PERMISSIONS
    assert QUALITY_PERMISSIONS - v344_codes == {
        'quality_characteristic:read', 'quality_plan:read',
    }
    declared = set()
    for name, data in _all_schemas().items():
        auth = ((data.get('authorization') or {}).get('permissions') or {})
        codes = {v for v in auth.values() if isinstance(v, str)}
        assert codes and codes <= QUALITY_PERMISSIONS, (name, sorted(codes))
        declared |= codes
    assert declared == QUALITY_PERMISSIONS

    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta import get_meta_object
    from meta.services.permission_sync_service import derive_object_permissions

    register_from_directory(get_yaml_schema_dir())
    derived_crud = set()
    for name in SCHEMA_NAMES:
        obj = get_meta_object(name)
        assert obj is not None, name
        perms = set(derive_object_permissions(obj))
        crud = {'%s:%s' % (name, suffix) for suffix in CRUD_SUFFIXES}
        assert crud <= perms, (name, sorted(crud - perms))
        derived_crud |= crud
    assert len(derived_crud) == 20
    # 平台自动派生 20 条仅作对象机制约定，不进入授权声明/菜单字面量
    for name, data in _all_schemas().items():
        literals = _collect_permission_literals(data)
        assert not (literals & derived_crud), (name, sorted(literals & derived_crud))


def test_tq9_3_value_help_relation_gaps_allowlist():
    gaps = set()
    duplicate_local_enums = set()
    for name, data in _all_schemas().items():
        relations = {(r or {}).get('source_field') for r in (data.get('relations') or [])}
        for field in (data.get('fields') or []):
            fid = field.get('id')
            if (str(fid).endswith('_id') and fid != 'id'
                    and fid not in relations and not field.get('value_help')):
                gaps.add((name, fid))
            if _enum_values(field) and not field.get('value_help'):
                duplicate_local_enums.add((name, fid))
    assert gaps <= ALLOWED_VALUE_HELP_RELATION_GAPS, sorted(
        gaps - ALLOWED_VALUE_HELP_RELATION_GAPS)
    plan_type = [f for f in _all_schemas()['inspection_plan']['fields']
                 if f.get('id') == 'inspection_type'][0]
    insp_type = [f for f in _all_schemas()['inspection']['fields']
                 if f.get('id') == 'inspection_type'][0]
    assert _enum_values(plan_type) == _enum_values(insp_type)
    # T-Q5b：inspection_type 已绑定 quality_inspection_type 枚举，不再属本地重复枚举
    assert ('inspection_plan', 'inspection_type') not in duplicate_local_enums
    assert ('inspection', 'inspection_type') not in duplicate_local_enums
    assert duplicate_local_enums <= (
        ALLOWED_DUPLICATE_LOCAL_ENUMS | {
            (name, fid) for name, fields in ALLOWED_ENUM_FIELDS.items()
            for fid in fields
        })


def test_tq9_4_enum_fields_inventory():
    bound_seen = set()
    for name, data in _all_schemas().items():
        enum_fields = {
            f.get('id') for f in (data.get('fields') or [])
            if _enum_values(f)
        }
        assert enum_fields == ALLOWED_ENUM_FIELDS[name], (name, sorted(enum_fields))
        for field in (data.get('fields') or []):
            if not _enum_values(field):
                continue
            assert len(_enum_values(field)) == len(set(_enum_values(field)))
            key = (name, field.get('id'))
            expected_enum = ENUM_BINDINGS.get(key)
            if expected_enum is None:
                assert not field.get('value_help'), key
                continue
            value_help = field.get('value_help') or {}
            source = value_help.get('source') or {}
            behavior = value_help.get('behavior') or {}
            assert source.get('type') == 'enum', key
            assert source.get('enum_type_id') == expected_enum, key
            assert source.get('sort_by') == 'sort_order', key
            assert behavior.get('multiple') is False, key
            assert behavior.get('validation') is True, key
            assert behavior.get('binding_strength') == 'strict', key
            bound_seen.add(key)
    assert bound_seen == set(ENUM_BINDINGS)


def test_tq5b_enum_seed_and_reserved_value_annotations():
    """T-Q5b / P2-1：绑定枚举由迁移种子落库；预留值 label 显式标注「预留」。"""
    from meta.migrations import v635__quality_metadata_alignment as v635
    from meta.migrations import v638__quality_sampling_policy_seed as v638
    from meta.migrations import v647__quality_aql_sampling_plans as v647

    seed = {item['id']: {v[0] for v in item['values']} for item in v635.ENUM_TYPES}
    seed.update({item['id']: {v[0] for v in item['values']}
                 for item in v638.ENUM_TYPES})
    seed.update({item['id']: {v[0] for v in item['values']}
                 for item in v647.ENUM_TYPES})
    schemas = _all_schemas()
    for (name, fid), enum_type_id in ENUM_BINDINGS.items():
        field = [f for f in schemas[name]['fields'] if f.get('id') == fid][0]
        assert set(_enum_values(field)) == seed[enum_type_id], (name, fid)

    reserved = {
        ('inspection_plan', 'inspection_type'): {'production'},
        ('inspection', 'inspection_type'): {'production'},
        ('inspection', 'source_doc_type'): {'delivery', 'inventory', 'production'},
        # P2-A：fixed / percentage 转正；P2-5（v648）：aql 转正，无采样方式预留值
    }
    for (name, fid), codes in reserved.items():
        field = [f for f in schemas[name]['fields'] if f.get('id') == fid][0]
        labels = {item.get('value'): item.get('label') or ''
                  for item in (field.get('enum_values') or [])}
        for code in codes:
            assert '预留' in labels[code], (name, fid, code, labels[code])


def test_tq9_5_no_json_fields():
    for name, data in _all_schemas().items():
        for field in (data.get('fields') or []):
            assert field.get('type') != 'json', (name, field.get('id'))
            assert 'json_contract' not in field, (name, field.get('id'))
        assert 'json_contract' not in data, name


def test_tq9_6_case_type_quality_row(tmp_path):
    path = _make_v344_db(tmp_path)
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(
            'SELECT status, allowed_action_codes, default_severity, '
            'reason_enum_type_id, defect_enum_type_id, number_sequence_id '
            "FROM case_types WHERE code='QUALITY'").fetchone()
    finally:
        conn.close()
    assert row is not None
    status, allowed, severity, reason_enum, defect_enum, seq_id = row
    assert status == 'active'
    actions = json.loads(allowed) if isinstance(allowed, str) else list(allowed or [])
    assert {'use_as_is', 'rework', 'scrap', 'return', 'pending_mrb'} <= set(actions)
    assert severity == 'major'
    # T-Q6：UD 原因/缺陷代码目录由 v636 绑定（v344-only 基线为 NULL）
    assert reason_enum is None and defect_enum is None
    from meta.migrations import v636__quality_case_enum_binding as v636
    assert v636.migrate(str(path)) is True
    assert v636.verify(str(path)) is True
    conn = sqlite3.connect(str(path))
    try:
        bound = conn.execute(
            'SELECT reason_enum_type_id, defect_enum_type_id, number_sequence_id '
            "FROM case_types WHERE code='QUALITY'").fetchone()
    finally:
        conn.close()
    assert bound[0] == 'quality_nonconformance_reason'
    assert bound[1] == 'quality_defect_code'
    # v344-only 临时库：议题编号未绑定，由 v632 回填（见 T-Q1 测试）
    assert bound[2] is None
    # v632 常量保证 QUALITY 编号绑定 CASE_NO 的修复存在
    assert any(menu['menu_code'] == 'quality-inspections'
               for menu in v632.QUALITY_MENUS)


def test_tq9_7_runtime_semantics_allowlist(tmp_path):
    assert v344.CASE_TYPE['default_severity'] == 'major'
    service = open(os.path.join(REPO_ROOT, 'meta', 'services',
                                'quality_inspection_service.py'),
                   encoding='utf-8').read()
    match = re.search(r'def _open_quality_case\(.*?(?=\n    def |\n\ndef |\Z)',
                      service, re.S)
    assert match, '未找到 _open_quality_case'
    body = match.group(0)
    # T-Q6 / SS-Q10 收敛：不再硬编码 major，改取检验行最高严重度并回落默认
    assert "'severity': 'major'" not in body
    assert "'severity': self._case_severity(inspection_id)" in body
    assert 'def _case_severity' in service
    assert 'inspection_characteristics' not in body

    inspections = _load('inspection')
    source_field = [f for f in inspections['fields']
                    if f.get('id') == 'source_doc_type'][0]
    sampling_field = [f for f in inspections['fields']
                      if f.get('id') == 'sampling_method'][0]
    reserved_source = {'delivery', 'inventory', 'production'}
    assert reserved_source <= set(_enum_values(source_field))
    # P2-A：fixed / percentage 已启用；aql 仍为预留（统一由 sampling_policy_service 拒绝）
    sampling_codes = set(_enum_values(sampling_field))
    reserved_sampling = {'aql'}
    assert reserved_sampling <= sampling_codes
    assert {'full', 'fixed', 'percentage'} <= sampling_codes

    assigned_source = set(re.findall(
        r"source_doc_type['\"]?\s*[=:]\s*['\"]([a-z_]+)['\"]", service))
    assigned_sampling = set(re.findall(
        r"sampling_method['\"]?\s*[=:]\s*['\"]([a-z_]+)['\"]", service))
    assert assigned_source <= {'manual', 'receipt'}, sorted(assigned_source)
    assert not (assigned_source & reserved_source)
    # P2-A 起抽样由 resolve_sampling 单点解析，服务不再硬编码字面量
    assert not assigned_sampling, sorted(assigned_sampling)
    assert 'resolve_sampling' in service


def test_tq9_8_yaml_permission_literals_single_source():
    for name, data in _all_schemas().items():
        literals = _collect_permission_literals(data)
        assert literals, name
        assert literals <= QUALITY_PERMISSIONS, (name, sorted(
            literals - QUALITY_PERMISSIONS))
        assert not any(code.startswith('inspection') for code in literals), (
            name, sorted(c for c in literals if c.startswith('inspection')))


def test_tq9_9_state_consistency():
    schemas = _all_schemas()
    for name in ('inspection_plan', 'inspection'):
        data = schemas[name]
        states = [s.get('code') for s in (data.get('states') or [])]
        status_field = [f for f in data['fields'] if f.get('id') == 'status'][0]
        assert states and states == _enum_values(status_field), name
        universe = set(states)
        for transition in (data.get('transitions') or []):
            assert set(transition.get('from') or []) <= universe, (name, transition)
            assert transition.get('to') in universe, (name, transition)
        for rule in (data.get('rules') or []):
            if rule.get('type') != 'state_transition':
                continue
            assert set(rule.get('from_states') or []) <= universe, (name, rule)
            assert rule.get('to_state') in universe, (name, rule)

    characteristic = schemas['inspection_characteristic']
    status_field = [f for f in characteristic['fields']
                    if f.get('id') == 'status'][0]
    char_universe = set(_enum_values(status_field))
    assert char_universe == {'active', 'inactive'}
    for transition in (characteristic.get('transitions') or []):
        assert set(transition.get('from') or []) <= char_universe
        assert transition.get('to') in char_universe
    for rule in (characteristic.get('rules') or []):
        if rule.get('type') == 'state_transition':
            assert set(rule.get('from_states') or []) <= char_universe
            assert rule.get('to_state') in char_universe

    for name in ('inspection_plan', 'inspection', 'inspection_characteristic'):
        data = schemas[name]
        states = {s.get('code') for s in (data.get('states') or [])}
        if not states:
            status_field = [f for f in data['fields'] if f.get('id') == 'status'][0]
            states = set(_enum_values(status_field))
        for action_id, action in (data.get('ui_actions') or {}).items():
            visible = str((action or {}).get('visible_when') or '')
            literals = re.findall(r"status\s*==\s*'([^']+)'", visible)
            assert set(literals) <= states, (name, action_id, literals)

    for name in ('inspection_plan_line', 'inspection_line'):
        data = schemas[name]
        assert not (data.get('states') or [])
        assert not (data.get('transitions') or [])
        assert not (data.get('rules') or [])


def test_tq9_10_readonly_matrix_and_ui_refs():
    snapshot_columns = _snapshot_columns()
    for name, data in _all_schemas().items():
        field_ids = {f.get('id') for f in (data.get('fields') or [])}
        allowed = field_ids | snapshot_columns[name] | VIRTUAL_FIELDS
        for policy in (data.get('field_policies') or []):
            missing = set(policy.get('fields') or []) - allowed
            assert not missing, (name, policy.get('id'), sorted(missing))
        refs = _walk_uvc_fields(data.get('ui_view_config') or {}, set())
        assert refs <= allowed, (name, sorted(refs - allowed))

    plan = _all_schemas()['inspection_plan']
    policies = {p.get('id'): set(p.get('fields') or [])
                for p in (plan.get('field_policies') or [])}
    # T-Q5c：approved / on_hold / obsolete 三条只读集均纳入 equipment_id
    for pid in ('inspection_plan_approved_readonly',
                'inspection_plan_on_hold_readonly',
                'inspection_plan_obsolete_readonly'):
        assert 'equipment_id' in policies.get(pid, set()), pid

    for name in ('inspection_plan_line', 'inspection_line'):
        assert not (_all_schemas()[name].get('field_policies') or []), name

    # T-Q5c：子表只读经 BO 守卫声明（不重复造 field_policies）
    guard_expect = {
        'inspection_plan_line': 'inspection_plan_line_parent_draft',
        'inspection_line': 'inspection_line_parent_editable',
        'inspection_characteristic': 'inspection_characteristic_spec_valid',
        'inspection_plan': 'inspection_plan_scope_valid',
    }
    for name, guard_name in guard_expect.items():
        names = {g.get('name') for g in (_all_schemas()[name].get('guards') or [])}
        assert guard_name in names, (name, guard_name)

    service_path = os.path.join(REPO_ROOT, 'meta', 'services',
                                'quality_inspection_service.py')
    service = open(service_path, encoding='utf-8').read()
    assert service.count('assert_plan_editable') == 1
    guard_path = os.path.join(REPO_ROOT, 'meta', 'core', 'guard_registry.py')
    callers = set()
    meta_root = os.path.join(REPO_ROOT, 'meta')
    for dirpath, dirnames, filenames in os.walk(meta_root):
        dirnames[:] = [d for d in dirnames
                       if d not in ('tests', '__pycache__')]
        for filename in filenames:
            if not filename.endswith('.py'):
                continue
            full = os.path.join(dirpath, filename)
            if os.path.normcase(full) == os.path.normcase(service_path):
                continue
            text = open(full, encoding='utf-8').read()
            if 'assert_plan_editable' in text:
                callers.add(os.path.normcase(full))
    assert callers == {os.path.normcase(guard_path)}, callers


def test_tq9_11_ui_columns_and_relations_gaps():
    plan = _all_schemas()['inspection_plan']
    columns = {c.get('field') for c in (
        (plan.get('ui_view_config') or {}).get('list', {}).get('columns') or [])}
    column_gaps = ALLOWED_PLAN_LIST_COLUMN_GAPS - columns
    assert column_gaps <= ALLOWED_PLAN_LIST_COLUMN_GAPS
    relation_sources = {(r or {}).get('source_field')
                        for r in (plan.get('relations') or [])}
    ref_fields = {f.get('id') for f in plan['fields']
                  if str(f.get('id')).endswith('_id') and f.get('id') != 'id'}
    relation_gaps = ref_fields - relation_sources
    assert relation_gaps <= ALLOWED_PLAN_RELATION_GAPS, sorted(relation_gaps)


def test_tq9_12_validation_and_action_gaps():
    schemas = _all_schemas()
    characteristic = schemas['inspection_characteristic']
    rule_types = {r.get('type') for r in (characteristic.get('rules') or [])}
    assert rule_types == {'state_transition'}
    # T-Q5c：跨字段校验以 BO 守卫 + 轻量服务实现（rules 仍仅状态迁移）
    char_guards = {g.get('name') for g in (characteristic.get('guards') or [])}
    assert 'inspection_characteristic_spec_valid' in char_guards

    plan_line = schemas['inspection_plan_line']
    search_fields = ((plan_line.get('ui_view_config') or {}).get('list') or {}
                     ).get('searchFields')
    # T-Q5g：searchFields 调整为可检索实际列（覆盖值 + 行备注）
    assert search_fields == ['target_value', 'note']
    plan_line_fields = {f.get('id') for f in plan_line.get('fields') or []}
    assert set(search_fields) <= plan_line_fields

    inspection = schemas['inspection']
    ui_actions = inspection.get('ui_actions') or {}
    assert 'save_results' not in ui_actions
    assert set(ui_actions.keys()) == {'start', 'complete', 'cancel'}
    # T-Q5g 结论：结果录入由子表 inspection_line CRUD 承担（单入口，不声明 save_results 动作）
    child_objects = {
        (c.get('child_object'), c.get('enableAutoCrud'))
        for c in ((inspection.get('ui_view_config') or {}).get('child_sections') or [])
    }
    assert ('inspection_line', True) in child_objects


def test_tq9_13_no_field_group_metadata():
    """T-Q5g 结论：框架不消费 ui.fieldGroup（布局由 ui_view_config.form.sections 驱动），保持不声明。"""
    for name, data in _all_schemas().items():
        for field in (data.get('fields') or []):
            ui = field.get('ui') or {}
            assert 'fieldGroup' not in ui, (name, field.get('id'))
            assert 'fieldGroupPosition' not in ui, (name, field.get('id'))


def test_tq5a_tq5g_plan_scope_metadata():
    """T-Q5a：计划 3 个逻辑引用补 value_help/relations/列表列，且守卫声明生效。"""
    plan = _load('inspection_plan')
    fields = {f.get('id'): f for f in plan.get('fields') or []}
    expected = {
        'item_category_id': ('item_group', 'name'),
        'equipment_id': ('equipment', 'equipment_no'),
        'supplier_site_id': ('location', 'name'),
    }
    for fid, (target_bo, display_field) in expected.items():
        field = fields[fid]
        vh = field.get('value_help') or {}
        source = vh.get('source') or {}
        behavior = vh.get('behavior') or {}
        assert source.get('type') == 'bo', fid
        assert source.get('target_bo') == target_bo, fid
        assert source.get('value_field') == 'id', fid
        assert source.get('display_field') == display_field, fid
        assert behavior.get('multiple') is False, fid
        assert behavior.get('validation') is True, fid
        assert behavior.get('binding_strength') == 'strict', fid
        assert (field.get('semantics') or {}).get('display', {}).get('target_type') == target_bo
        assert (field.get('ui') or {}).get('widget') == 'select', fid
        assert (field.get('ui') or {}).get('relation') == target_bo, fid
    relations = {r.get('source_field'): r for r in plan.get('relations') or []}
    for fid, (target_bo, _display) in expected.items():
        relation = relations[fid]
        assert relation.get('type') == 'reference'
        assert relation.get('target') == target_bo
        assert relation.get('target_field') == 'id'
        assert relation.get('cardinality') == 'N:1'
    columns = {c.get('field'): c for c in (
        (plan.get('ui_view_config') or {}).get('list', {}).get('columns') or [])}
    for fid, (target_bo, display_field) in expected.items():
        column = columns[fid]
        assert column.get('render_as') == 'association'
        assert column.get('target_type') == target_bo
        assert column.get('display_field') == display_field
    guard_names = {g.get('name') for g in plan.get('guards') or []}
    assert 'inspection_plan_scope_valid' in guard_names


def test_tq5e_derived_readonly_metadata():
    """T-Q5e：派生/快照列显式 semantics.readonly_always=true。"""
    expected = {
        'inspection_plan': {'version', 'approved_scope_key', 'approved_at', 'approved_by'},
        'inspection': {'quality_status_before', 'active_scope_key',
                       'sampling_quantity', 'accepted_qty', 'rejected_qty'},
        'inspection_line': {
            'characteristic_code', 'characteristic_name', 'data_type', 'severity',
            'is_required', 'target_value', 'lower_limit', 'upper_limit', 'uom_id',
        },
    }
    for name, field_ids in expected.items():
        fields = {f.get('id'): f for f in _load(name).get('fields') or []}
        for fid in field_ids:
            assert (fields[fid].get('semantics') or {}).get('readonly_always') is True, (
                name, fid)


SAMPLING_COLUMNS = ('sampling_method', 'sample_size', 'sample_qty_per_unit',
                    'sampling_percentage')


def test_tq8_p2a_sampling_metadata_contract():
    """P2-1（T-Q8 P2-A）：计划头/行抽样字段元数据、只读集、守卫注册与服务列清单同步。"""
    schemas = _all_schemas()
    snapshot_columns = _snapshot_columns()
    plan = schemas['inspection_plan']
    plan_line = schemas['inspection_plan_line']

    for name, data in (('inspection_plan', plan), ('inspection_plan_line', plan_line)):
        fields = {f.get('id'): f for f in data.get('fields') or []}
        for fid in SAMPLING_COLUMNS:
            field = fields.get(fid)
            assert field is not None, (name, fid)
            assert field.get('nullable') is True, (name, fid)
            assert field.get('description'), (name, fid)
        method = fields['sampling_method']
        assert method.get('type') == 'string', name
        assert (method.get('value_help') or {}).get('source', {}).get(
            'enum_type_id') == 'quality_sampling_method', name
        assert fields['sample_size'].get('type') == 'integer', name
        pct_constraint = fields['sampling_percentage']['constraints'][0]
        assert pct_constraint.get('gt') == 0 and pct_constraint.get('lte') == 100, name
        qpu_constraint = fields['sample_qty_per_unit']['constraints'][0]
        assert qpu_constraint.get('gt') == 0, name
        assert set(SAMPLING_COLUMNS) <= snapshot_columns[name], name

    policies = {p.get('id'): set(p.get('fields') or [])
                for p in (plan.get('field_policies') or [])}
    for pid in ('inspection_plan_approved_readonly',
                'inspection_plan_on_hold_readonly',
                'inspection_plan_obsolete_readonly'):
        assert set(SAMPLING_COLUMNS) <= policies.get(pid, set()), pid

    plan_guards = {g.get('name') for g in (plan.get('guards') or [])}
    line_guards = {g.get('name') for g in (plan_line.get('guards') or [])}
    assert 'inspection_plan_sampling_valid' in plan_guards
    assert 'inspection_plan_line_sampling_valid' in line_guards
    from meta.core import guard_registry
    assert {'inspection_plan_sampling_valid',
            'inspection_plan_line_sampling_valid'} <= set(guard_registry.GUARDS)

    inspection = schemas['inspection']
    insp_fields = {f.get('id'): f for f in inspection.get('fields') or []}
    insp_method = insp_fields['sampling_method']
    assert (insp_method.get('value_help') or {}).get('source', {}).get(
        'enum_type_id') == 'quality_sampling_method'
    for fid in ('sampling_method', 'sample_size', 'sample_qty_per_unit', 'sample_uom'):
        assert (insp_fields[fid].get('semantics') or {}).get(
            'readonly_always') is True, fid
    virtual = insp_fields['sampling_quantity']
    assert virtual.get('db_column') is None
    formula = str((virtual.get('computation') or {}).get('formula') or '')
    assert formula.replace(' ', '') == 'sample_size*sample_qty_per_unit'

    service = open(os.path.join(REPO_ROOT, 'meta', 'services',
                                'quality_inspection_service.py'),
                   encoding='utf-8').read()
    plan_cols_match = re.search(r'PLAN_COLUMNS\s*=\s*\((.*?)\)', service, re.S)
    assert plan_cols_match
    for fid in SAMPLING_COLUMNS:
        assert "'%s'" % fid in plan_cols_match.group(1), fid
        assert 'l.%s' % fid in service, fid
