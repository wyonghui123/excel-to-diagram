# -*- coding: utf-8 -*-
"""MES 主数据 P1 · T10–T15（2026-11-25）

依据:
  docs/specs/spec-mes-masterdata-2026-11-24.md v1.4 §15 / §22 / §24 / §25
  docs/specs/tasks-mes-masterdata-2026-11-24.md 阶段二（T10–T15）

覆盖:
  · T10 守卫 MD-G1–G6 / G9–G11 / G13–G14（每条正反例 + fail-open）
  · T11 Schema Lint LINT-1–LINT-7 全绿
  · T15 reason_code 三态 UI
  · AC-2 / AC-4～AC-10 / AC-12 / AC-14～AC-16 的声明层与静态扫描部分
"""
import importlib.util
import json
import os
import sys

import pytest

from meta.core import yaml_compat as yaml  # 454 个 schema 全量扫描走 libyaml


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, _PROJECT_ROOT)

_SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'schemas')
_GENERATED_SQL = os.path.join(_SCHEMA_DIR, 'generated_schema.sql')

pytestmark = pytest.mark.unit


def _load(bo_id):
    with open(os.path.join(_SCHEMA_DIR, bo_id + '.yaml'), 'r',
              encoding='utf-8') as handle:
        return yaml.safe_load(handle)


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _load_migration(name):
    """按文件路径加载迁移模块（meta/migrations 不是包）。"""
    path = os.path.join(os.path.dirname(_SCHEMA_DIR), 'migrations',
                        name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _index_names(schema):
    return {item.get('name') for item in schema.get('indexes') or []}


def _guard_names(schema):
    return {item.get('name') for item in schema.get('guards') or []}


# ────────────────────────────────────────
# 声明层（T2 / T3 / T4 / T5 / T6）
# ────────────────────────────────────────
class TestDeclarations:
    def test_work_definition_operation_fields(self):
        schema = _load('work_definition_operation')
        expected = {
            'source_standard_operation_id': 'integer',
            'is_referenced': 'boolean',
            'is_count_point': 'boolean',
            'is_auto_transact': 'boolean',
            'is_outside_processing': 'boolean',
            'min_queue_minutes': 'number',
            'max_queue_minutes': 'number',
        }
        for field_id, field_type in expected.items():
            field = _field(schema, field_id)
            assert field is not None, field_id
            assert field['type'] == field_type, field_id
        assert _field(schema, 'is_count_point')['default'] is True
        assert _field(schema, 'is_auto_transact')['default'] is False
        assert _field(schema, 'is_referenced')['default'] is False
        assert _field(schema, 'source_standard_operation_id')['nullable'] is True
        assert {'idx_wd_operation_source_std',
                'idx_wd_operation_outside'} <= _index_names(schema)

    def test_work_definition_operation_guards(self):
        guards = _guard_names(_load('work_definition_operation'))
        assert {'work_definition_operation_referenced_source_valid',
                'work_definition_operation_count_point_exclusive'} <= guards

    def test_item_requirement_fields(self):
        schema = _load('work_definition_item_requirement')
        assert _field(schema, 'is_adhoc')['default'] is False
        assert _field(schema, 'substitute_group')['max_length'] == 30
        supply = _field(schema, 'supply_type')
        assert supply['default'] == 'push'
        assert {v['value'] for v in supply['enum_values']} == {'push', 'pull'}
        assert supply['value_help']['source']['enum_type_id'] == 'supply_type'
        assert 'idx_wd_item_req_subst' in _index_names(schema)
        assert {'work_definition_item_requirement_operation_scope',
                'work_definition_item_requirement_adhoc_requires_operation'
                } <= _guard_names(schema)

    def test_operation_resource_requirement(self):
        schema = _load('operation_resource_requirement')
        assert _field(schema, 'usage_per_unit')['decimal_places'] == 6
        usage_uom = _field(schema, 'usage_uom_id')
        assert usage_uom is not None
        assert usage_uom['value_help']['behavior']['binding_strength'] == 'strict'
        relations = {r['id']: r for r in schema.get('relations') or []}
        relation = relations['requirement_to_usage_uom']
        assert relation['target'] == 'uom'
        assert relation['source_field'] == 'usage_uom_id'

    def test_resource_capacity_fields(self):
        schema = _load('resource_capacity')
        assert _field(schema, 'is_available_24h')['default'] is False
        assert _field(schema, 'efficiency_pct')['default'] == 100
        assert _field(schema, 'hours_per_day')['nullable'] is True
        assert {'resource_capacity_availability_consistency',
                'resource_capacity_no_overlap'} <= _guard_names(schema)

    def test_resource_group_kinds(self):
        schema = _load('resource_group')
        values = {v['value'] for v in _field(schema, 'group_kind')['enum_values']}
        assert {'station', 'work_unit'} <= values
        assert 'resource_group_station_hierarchy' in _guard_names(schema)

    def test_work_definition_index_and_guard(self):
        schema = _load('work_definition')
        assert 'idx_work_definitions_validity' in _index_names(schema)
        assert _field(schema, 'effective_from') is None  # D-1 复用 valid_*
        assert 'work_definition_kind_item_consistency' in _guard_names(schema)

    def test_reason_code_declaration(self):
        schema = _load('reason_code')
        assert schema['table_name'] == 'reason_codes'
        assert not schema.get('org_scope')
        assert _field(schema, 'org_id') is None
        assert schema['deletion_policy']['mode'] == 'restrict'
        unique = [i for i in schema['indexes'] if i.get('unique')]
        assert any(i['name'] == 'uidx_reason_codes_scope_code'
                   and i['fields'] == ['scope', 'code'] for i in unique)
        assert 'reason_code_scope_code_unique' in _guard_names(schema)
        assert _field(schema, 'scope')['value_help']['source']['enum_type_id'] \
            == 'reason_code_scope'
        assert _field(schema, 'category')['value_help']['source']['enum_type_id'] \
            == 'reason_category'

    def test_equipment_and_work_order_guards(self):
        assert 'equipment_resource_compatibility' in _guard_names(_load('equipment'))
        assert 'work_order_operation_not_standard_operation' in _guard_names(
            _load('work_order_operation'))


# ────────────────────────────────────────
# 静态扫描（AC-8 / AC-9 / AC-12 / AC-14 / AC-16）
# ────────────────────────────────────────
class TestStaticScan:
    def test_no_work_center_id(self):
        for name in sorted(os.listdir(_SCHEMA_DIR)):
            if not name.endswith('.yaml'):
                continue
            schema = _load(name[:-5])
            if not isinstance(schema, dict):
                continue
            for field in schema.get('fields') or ():
                assert field.get('id') != 'work_center_id', name
                assert field.get('db_column') != 'work_center_id', name
        with open(_GENERATED_SQL, 'r', encoding='utf-8') as handle:
            assert 'work_center_id' not in handle.read()

    def test_no_forbidden_tables(self):
        for bo_id in ('standard_operation', 'production_line', 'tool',
                      'operation_item', 'changeover_matrix',
                      'operation_dependency'):
            assert not os.path.exists(
                os.path.join(_SCHEMA_DIR, bo_id + '.yaml')), bo_id

    def test_no_lot_control_columns(self):
        schema = _load('items')
        for field_id in ('lot_control', 'serial_control'):
            assert _field(schema, field_id) is None
        # D-4：复用既有布尔开关
        assert _field(schema, 'batch_tracked') is not None
        assert _field(schema, 'serial_tracked') is not None

    def test_reason_codes_not_tenant(self):
        # [WP3 2026-12-23] 平台归属单一真源：schema 显式 tenancy: platform
        from meta.core.tenant_tables_generated import (
            SCHEMA_EXEMPT_TABLES, SCHEMA_PLATFORM_TABLES, SCHEMA_TENANT_TABLES)

        assert 'reason_codes' not in SCHEMA_TENANT_TABLES
        assert 'reason_codes' not in SCHEMA_EXEMPT_TABLES
        assert 'reason_codes' in SCHEMA_PLATFORM_TABLES

    def test_generated_schema_contains_reason_codes(self):
        with open(_GENERATED_SQL, 'r', encoding='utf-8') as handle:
            ddl = handle.read()
        assert 'CREATE TABLE IF NOT EXISTS reason_codes' in ddl
        assert 'uidx_reason_codes_scope_code' in ddl
        assert 'is_outside_processing' in ddl
        assert 'usage_per_unit' in ddl
        assert 'hours_per_day' in ddl


# ────────────────────────────────────────
# 守卫层（T10 · 桩数据源）
# ────────────────────────────────────────
class _StubSource:
    """按 SQL 前缀返回预置行；未命中即断言，防止守卫静默查错表。"""

    def __init__(self, work_definitions=None, operations=None, groups=None,
                 children=None, equipment=None, resources=None,
                 reason_codes=None, capacities=None, project_tasks=None):
        self.work_definitions = work_definitions or {}
        self.operations = operations or set()
        self.groups = groups or {}
        self.children = children or {}
        self.equipment = equipment or {}
        self.resources = resources or {}
        self.reason_codes = reason_codes or {}
        self.capacities = capacities or {}
        self.project_tasks = project_tasks or {}

    def query(self, sql, params=()):
        text = ' '.join(sql.split()).lower()
        params = list(params)
        if text.startswith('select id, project_id from project_tasks'):
            row = self.project_tasks.get(params[0])
            return [row] if row else []
        if text.startswith('select id, definition_kind from work_definitions'):
            row = self.work_definitions.get(params[0])
            return [row] if row else []
        if text.startswith('select id from work_definition_operations'):
            key = (params[0], params[1])
            return [{'id': 1}] if key in self.operations else []
        if text.startswith('select id, group_kind from resource_groups'):
            row = self.groups.get(params[0])
            return [row] if row else []
        if text.startswith('select id from resource_groups'):
            return [{'id': i} for i in self.children.get(params[0], [])]
        if text.startswith('select id from equipment'):
            ids = list(self.equipment.get(params[0], []))
            if 'id <> ?' in text and len(params) > 1:
                ids = [i for i in ids if i != params[1]]
            return [{'id': i} for i in ids]
        if text.startswith('select id, resource_kind from resources'):
            row = self.resources.get(params[0])
            return [row] if row else []
        if text.startswith('select id from reason_codes'):
            ids = list(self.reason_codes.get((params[0], params[1]), []))
            if 'id <> ?' in text and len(params) > 2:
                ids = [i for i in ids if i != params[2]]
            return [{'id': i} for i in ids]
        if text.startswith(
                'select id, valid_from, valid_to from resource_capacities'):
            return list(self.capacities.get((params[0], params[1]), []))
        raise AssertionError('unexpected sql: {0}'.format(sql))


class _StubField:
    """最小字段桩：守卫只需 ``default``。"""

    def __init__(self, default):
        self.default = default


class _StubMeta:
    def __init__(self, defaults):
        self._defaults = defaults

    def get_field(self, field_id):
        if field_id in self._defaults:
            return _StubField(self._defaults[field_id])
        return None


def _meta(bo_id, **overrides):
    """从 YAML 声明生成 MetaObject 桩；overrides 模拟「改 YAML 默认值」。"""
    schema = _load(bo_id)
    defaults = {
        item.get('id'): item.get('default')
        for item in schema.get('fields') or []
    }
    defaults.update(overrides)
    return _StubMeta(defaults)


def _ctx(params=None, row_id=None, source=None, meta=None):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action='crud_create',
        params=params or {}, old_data={}, data_source=source, row_id=row_id,
        meta_object=meta)


class TestGuards:
    def test_g1_kind_item_consistency(self):
        from meta.core.guard_registry import work_definition_kind_item_consistency as guard

        assert not guard(_ctx({'definition_kind': 'standard_operation',
                               'item_id': 5})).ok
        assert guard(_ctx({'definition_kind': 'standard_operation'})).ok
        assert not guard(_ctx({'definition_kind': 'routing'})).ok
        assert guard(_ctx({'definition_kind': 'routing', 'item_id': 5})).ok
        assert guard(_ctx({'definition_kind': 'recipe'})).ok

    def test_g2_work_order_not_standard_operation(self):
        from meta.core.guard_registry import (
            work_order_operation_not_standard_operation as guard)

        source = _StubSource(work_definitions={
            7: {'id': 7, 'definition_kind': 'standard_operation'},
            8: {'id': 8, 'definition_kind': 'routing'},
        })
        assert not guard(_ctx({'work_definition_id': 7}, source=source)).ok
        assert guard(_ctx({'work_definition_id': 8}, source=source)).ok
        missing = guard(_ctx({'work_definition_id': 999}, source=source))
        assert not missing.ok and missing.rule == 'MD_G2'
        assert guard(_ctx({'work_definition_id': None}, source=source)).ok

    def test_g3_referenced_source_valid(self):
        from meta.core.guard_registry import (
            work_definition_operation_referenced_source_valid as guard)

        source = _StubSource(work_definitions={
            7: {'id': 7, 'definition_kind': 'standard_operation'},
            8: {'id': 8, 'definition_kind': 'routing'},
        })
        assert guard(_ctx({'is_referenced': True,
                           'source_standard_operation_id': 7},
                          source=source)).ok
        assert not guard(_ctx({'is_referenced': True,
                               'source_standard_operation_id': 8},
                              source=source)).ok
        assert not guard(_ctx({'is_referenced': True}, source=source)).ok
        assert guard(_ctx({'is_referenced': False}, source=source)).ok
        # 缺数据源 → fail-open（夹具库 / 缺表）
        assert guard(_ctx({'is_referenced': True,
                           'source_standard_operation_id': 7})).ok

    def test_g4_count_point_exclusive(self):
        from meta.core.guard_registry import (
            work_definition_operation_count_point_exclusive as guard)

        meta = _meta('work_definition_operation')
        assert not guard(_ctx({'is_auto_transact': True}, meta=meta)).ok
        assert guard(_ctx({'is_auto_transact': True,
                           'is_count_point': False}, meta=meta)).ok
        assert guard(_ctx({}, meta=meta)).ok
        assert guard(_ctx({'is_count_point': True,
                           'is_auto_transact': False}, meta=meta)).ok

    def test_g4_default_follows_declaration(self):
        """D-8：默认值唯一来源是 YAML 声明，改声明守卫即跟随。"""
        from meta.core.guard_registry import (
            work_definition_operation_count_point_exclusive as guard)

        flipped = _meta('work_definition_operation', is_count_point=False)
        assert guard(_ctx({'is_auto_transact': True}, meta=flipped)).ok
        # 声明缺失 = false，不再回退代码内字面量 True
        assert guard(_ctx({'is_auto_transact': True})).ok

    def test_g22_project_task_same_project(self):
        from meta.core.guard_registry import (
            work_order_project_task_same_project as guard)

        source = _StubSource(project_tasks={
            11: {'id': 11, 'project_id': 7},
        })
        ok = _ctx({'source_demand_type': 'project_task',
                   'source_demand_id': 11, 'project_id': 7}, source=source)
        assert guard(ok).ok
        mismatch = guard(_ctx({'source_demand_type': 'project_task',
                               'source_demand_id': 11, 'project_id': 8},
                              source=source))
        assert not mismatch.ok and mismatch.rule == 'ST_PROJECT_MISMATCH'
        missing = guard(_ctx({'source_demand_type': 'project_task',
                              'source_demand_id': 11}, source=source))
        assert not missing.ok and missing.field_name == 'project_id'
        # 非 project_task 来源 / 缺数据源 → 放行
        assert guard(_ctx({'source_demand_type': 'manual'},
                          source=source)).ok
        assert guard(_ctx({'source_demand_type': 'project_task',
                           'source_demand_id': 11,
                           'project_id': 7})).ok

    def test_g5_operation_scope(self):
        from meta.core.guard_registry import (
            work_definition_item_requirement_operation_scope as guard)

        source = _StubSource(operations={(3, 10)})
        assert guard(_ctx({'definition_id': 3, 'operation_seq': 10},
                          source=source)).ok
        assert not guard(_ctx({'definition_id': 3, 'operation_seq': 99},
                              source=source)).ok
        assert guard(_ctx({'definition_id': 3}, source=source)).ok
        assert guard(_ctx({'definition_id': 3, 'operation_seq': 10})).ok  # fail-open

    def test_g6_adhoc_requires_operation(self):
        from meta.core.guard_registry import (
            work_definition_item_requirement_adhoc_requires_operation as guard)

        assert not guard(_ctx({'is_adhoc': True})).ok
        assert guard(_ctx({'is_adhoc': True, 'operation_seq': 10})).ok
        assert guard(_ctx({'is_adhoc': False})).ok

    def test_g9_capacity_availability(self):
        from meta.core.guard_registry import (
            resource_capacity_availability_consistency as guard)

        assert not guard(_ctx({'efficiency_pct': 120})).ok
        assert not guard(_ctx({'efficiency_pct': 0})).ok
        assert not guard(_ctx({'efficiency_pct': 'abc'})).ok
        assert guard(_ctx({'efficiency_pct': 100})).ok
        assert guard(_ctx({'efficiency_pct': 1})).ok
        assert not guard(_ctx({'is_available_24h': True,
                               'hours_per_day': 8})).ok
        assert guard(_ctx({'is_available_24h': True})).ok
        assert guard(_ctx({'is_available_24h': False,
                           'hours_per_day': 8})).ok

    def test_g10_reason_code_unique(self):
        from meta.core.guard_registry import reason_code_scope_code_unique as guard

        source = _StubSource(reason_codes={('quality', 'REJECT_FINAL'): [5]})
        duplicate = guard(_ctx({'scope': 'quality', 'code': 'REJECT_FINAL'},
                               source=source))
        assert not duplicate.ok
        assert duplicate.rule == 'MD_G10'
        assert guard(_ctx({'scope': 'quality', 'code': 'REJECT_FINAL'},
                          row_id=5, source=source)).ok
        assert guard(_ctx({'scope': 'wms', 'code': 'REJECT_FINAL'},
                          source=source)).ok
        assert guard(_ctx({'scope': 'quality'}, source=source)).ok

    def test_g11_capacity_no_overlap(self):
        from meta.core.guard_registry import resource_capacity_no_overlap as guard

        source = _StubSource(capacities={
            (9, 'daily'): [
                {'id': 1, 'valid_from': '2026-01-01', 'valid_to': '2026-06-01'},
            ]})
        overlap = guard(_ctx({'resource_id': 9, 'capacity_category': 'daily',
                              'valid_from': '2026-05-01',
                              'valid_to': '2026-12-31'}, source=source))
        assert not overlap.ok
        assert overlap.rule == 'MD_G11'
        # 开区间（valid_to 空）与既有行重叠
        assert not guard(_ctx({'resource_id': 9, 'capacity_category': 'daily',
                               'valid_from': '2026-05-01'},
                              source=source)).ok
        # 首尾相接不算重叠（[start, end)）
        assert guard(_ctx({'resource_id': 9, 'capacity_category': 'daily',
                           'valid_from': '2026-06-01',
                           'valid_to': '2027-01-01'}, source=source)).ok
        # 不同资源 / 不同类别
        assert guard(_ctx({'resource_id': 10, 'capacity_category': 'daily',
                           'valid_from': '2026-05-01'}, source=source)).ok
        assert guard(_ctx({'resource_id': 9, 'capacity_category': 'weekly',
                           'valid_from': '2026-05-01'}, source=source)).ok

    def test_g13_station_hierarchy(self):
        from meta.core.guard_registry import resource_group_station_hierarchy as guard

        source = _StubSource(
            groups={1: {'id': 1, 'group_kind': 'work_center'},
                    2: {'id': 2, 'group_kind': 'crew'},
                    3: {'id': 3, 'group_kind': 'station'}},
            children={10: [11]})

        assert not guard(_ctx({'group_kind': 'station'}, source=source)).ok
        assert guard(_ctx({'group_kind': 'station', 'parent_group_id': 1},
                          source=source)).ok
        assert not guard(_ctx({'group_kind': 'station', 'parent_group_id': 2},
                              source=source)).ok
        assert not guard(_ctx({'group_kind': 'station', 'parent_group_id': 3},
                              source=source)).ok
        # 已有子组的组不能改为工位
        assert not guard(_ctx({'group_kind': 'station', 'parent_group_id': 1},
                              row_id=10, source=source)).ok
        # 父组不能是工位
        assert not guard(_ctx({'group_kind': 'work_center',
                               'parent_group_id': 3}, source=source)).ok
        assert guard(_ctx({'group_kind': 'work_center',
                           'parent_group_id': 1}, source=source)).ok

    def test_g14_equipment_resource(self):
        from meta.core.guard_registry import equipment_resource_compatibility as guard

        source = _StubSource(
            equipment={9: [21]},
            resources={9: {'id': 9, 'resource_kind': 'tool'},
                       10: {'id': 10, 'resource_kind': 'tool'},
                       11: {'id': 11, 'resource_kind': 'machine'}})

        duplicate = guard(_ctx({'resource_id': 9, 'asset_class': 'TOOL'},
                               source=source))
        assert not duplicate.ok
        assert duplicate.rule == 'MD_G14'
        assert guard(_ctx({'resource_id': 9, 'asset_class': 'TOOL'},
                          row_id=21, source=source)).ok
        assert guard(_ctx({'resource_id': 10, 'asset_class': 'TOOL'},
                          source=source)).ok
        assert not guard(_ctx({'resource_id': 10, 'asset_class': 'PRODUCTION'},
                              source=source)).ok
        assert guard(_ctx({'resource_id': 11, 'asset_class': 'PRODUCTION'},
                          source=source)).ok
        # METER 不在映射表 → 只做唯一性
        assert guard(_ctx({'resource_id': 11, 'asset_class': 'METER'},
                          source=source)).ok
        assert guard(_ctx({'resource_id': None}, source=source)).ok


# ────────────────────────────────────────
# Lint（T11 / AC-15）
# ────────────────────────────────────────
def test_schema_lint_green():
    from meta.tools.schema_lint import run_all

    issues = run_all()
    assert issues == [], issues[:10]


def test_schema_lint_no_dead_baseline_entries():
    """LINT-8：baseline 只减不增，当前 0 命中的豁免视为死豁免。"""
    from meta.tools.schema_lint import stale_baseline

    stale = stale_baseline()
    assert stale == [], stale[:10]


def test_schema_lint_flags_dead_baseline_entry(tmp_path):
    from meta.tools.schema_lint import stale_baseline

    baseline = tmp_path / 'schema_lint_baseline.json'
    baseline.write_text(json.dumps({
        'lint1': ['ghost_object.ghost_field'], 'lint2': [], 'lint6': [],
    }), encoding='utf-8')
    stale = stale_baseline(baseline_path=baseline)
    assert len(stale) == 1
    assert stale[0]['rule'] == 'LINT-8'
    assert stale[0]['object'] == 'ghost_object'
    assert stale[0]['field'] == 'ghost_field'


def test_schema_lint_cli_exit_code_on_stale(monkeypatch, capsys):
    """LINT-8 CLI：死豁免默认仅告警 (exit 0)，--fail-on-stale 计违规 (exit 1)。"""
    import meta.tools.schema_lint as lint

    dead = [{'rule': 'LINT-8', 'object': 'ghost_object',
             'field': 'ghost_field', 'message': '死豁免'}]
    monkeypatch.setattr(lint, 'run_all', lambda **kwargs: [])
    monkeypatch.setattr(lint, 'stale_baseline', lambda **kwargs: dead)

    assert lint.main([]) == 0
    capsys.readouterr()
    assert lint.main(['--fail-on-stale']) == 1
    assert 'FAIL' in capsys.readouterr().out


def test_v365_seed_values_are_declared_enums():
    """D-9：种子 (scope, category) 必须落在 v364 声明的枚举值内。"""
    v364 = _load_migration('v364__mes_masterdata_enums')
    v365 = _load_migration('v365__reason_code_seed')
    declared = {name: {value[0] for value in values}
                for name, _label, _desc, values in v364.ENUM_TYPES}
    for scope, code, _name, category in v365.SEEDS:
        assert scope in declared['reason_code_scope'], (scope, code)
        assert category in declared['reason_category'], (scope, code)


# ────────────────────────────────────────
# 工序状态投影（T16 / D-6）
# ────────────────────────────────────────
class TestOperationStatusProjection:
    def test_aggregate_matrix(self):
        from meta.services.operation_status_projection import aggregate

        assert aggregate([]) == 'pending'
        assert aggregate(['pending']) == 'pending'
        assert aggregate(['ready']) == 'pending'
        assert aggregate(['claimed']) == 'running'
        assert aggregate(['done', 'claimed']) == 'running'
        assert aggregate(['done']) == 'completed'
        assert aggregate(['done', 'skipped']) == 'completed'
        assert aggregate(['skipped']) == 'pending'   # 至少一条 done
        assert aggregate(['cancelled', 'dead']) == 'cancelled'
        assert aggregate(['done', 'cancelled']) == 'pending'  # 混合不新增状态

    def test_recompute_writes_projection(self, tmp_path):
        from meta.services.operation_status_projection import recompute
        from meta.tests.shared.projection_fixture import (
            build_projection_db, operation_status, seed_operation, seed_task)

        source = build_projection_db(tmp_path)
        for op_id in (1, 2, 3, 4):
            seed_operation(source, op_id)
        seed_task(source, 'T-1', 'claimed', 2)
        seed_task(source, 'T-2', 'done', 3)
        seed_task(source, 'T-3', 'cancelled', 4)

        result = recompute(source, [1, 2, 3, 4])

        assert result == {1: 'pending', 2: 'running', 3: 'completed', 4: 'cancelled'}
        assert [operation_status(source, i) for i in (1, 2, 3, 4)] == [
            'pending', 'running', 'completed', 'cancelled']

    def test_recompute_idempotent_and_no_table_safe(self, tmp_path):
        from meta.services.operation_status_projection import recompute
        from meta.tests.shared.projection_fixture import (
            build_projection_db, drop_operation_table, operation_status,
            seed_operation, seed_task)

        source = build_projection_db(tmp_path)
        seed_operation(source, 9)
        seed_task(source, 'T-9', 'done', 9)

        assert recompute(source, [9]) == {9: 'completed'}
        assert recompute(source, [9]) == {9: 'completed'}
        assert operation_status(source, 9) == 'completed'

        # 无 work_order_operations 表的精简库 → 静默返回，不抛错
        bare = build_projection_db(tmp_path, 'bare.db')
        drop_operation_table(bare)
        assert recompute(bare, [9]) == {}


# ────────────────────────────────────────
# UI 三态（T15）
# ────────────────────────────────────────
def test_reason_code_ui_three_layers():
    view = _load('reason_code')['ui_view_config']
    assert view.get('skip_auto_menu') is not True
    assert {'list', 'form', 'detail'} <= set(view)
    assert view['list']['detail_mode'] == 'drawer'
    filters = {c['field']: c.get('filter_type') for c in view['list']['columns']
               if c.get('filterable')}
    assert filters.get('scope') == 'select'
    assert filters.get('category') == 'select'
    assert filters.get('is_active') == 'boolean'
    assert view['detail']['tabs'][0]['fields']
