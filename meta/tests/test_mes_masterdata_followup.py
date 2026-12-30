# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件仅使用内存 SQLite 夹具验证守卫/迁移，不触碰真实库
# ALLOW_SQLITE_SYNTAX: 夹具通过 new_compat_conn 翻译 SQLite DDL/PRAGMA 到 PG，双后端已验证
"""生产执行（MES）主数据 followup 测试（PE-M1~PE-M8 声明/守卫/迁移）。

依据: docs/specs/spec-mes-masterdata-followup-2026-12-18.md
覆盖:
  PE-M1 原因码 value_filter scope
  PE-M2 equipment 校准/寿命声明、守卫、v620
  PE-M3 work_order_operation 快照声明、队列守卫、v621
  PE-M4 inspection_plan_line 绑定声明、守卫、v622
  PE-M5 process_instruction 参数守卫声明
  PE-M8 生成 DDL 一致性
"""
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.guard_registry import GuardContext  # noqa: E402
from meta.core.reason_code_ref import PRODUCTION_SCRAP_SCOPES  # noqa: E402
from meta.migrations import v655__equipment_calibration_life as v620  # noqa: E402
from meta.migrations import v656__work_order_operation_snapshot as v621  # noqa: E402
from meta.migrations import v657__inspection_plan_line_operation_binding as v622  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.test_db_support import new_compat_conn  # noqa: E402

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'


def _load(name):
    return yaml.safe_load((_SCHEMA_DIR / (name + '.yaml')).read_text(
        encoding='utf-8'))


def _field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _guard_names(schema):
    return {item.get('name') for item in schema.get('guards') or []}


def _guard_entry(schema, name):
    for item in schema.get('guards') or []:
        if item.get('name') == name:
            return item
    return None


def _index_names(schema):
    return {item.get('name') for item in schema.get('indexes') or []}


def _ctx(params, source=None, old_data=None, object_id='x'):
    return GuardContext(
        object_id=object_id, action='crud_create', params=params or {},
        old_data=old_data or {}, data_source=source)


def _conn_with(sql_script, tables=()):
    conn = new_compat_conn('mes_masterdata_followup.db')
    for statement in sql_script:
        conn.execute(statement)
    return conn, MemDataSource(conn)


# ════════════════════════════════════════
# 声明层
# ════════════════════════════════════════
def test_m1_scrap_reason_value_filter_matches_scope_constant():
    expected = list(PRODUCTION_SCRAP_SCOPES)
    for name in ('production_task', 'production_task_output'):
        field = _field(_load(name), 'scrap_reason_code')
        source = field['value_help']['source']
        assert source['value_filter']['scope__in'] == expected
        assert source['value_filter']['is_active'] is True


def test_m2_equipment_fields_and_guards_declared():
    schema = _load('equipment')
    expected_types = {
        'calibration_due_at': 'datetime',
        'calibration_status': 'string',
        'life_limit': 'integer',
        'life_uom_id': 'integer',
        'life_warn_pct': 'number',
        'life_used': 'integer',
    }
    for field_id, field_type in expected_types.items():
        field = _field(schema, field_id)
        assert field is not None, field_id
        assert field['type'] == field_type
        assert field.get('nullable') is True
        assert field.get('description')
    status = _field(schema, 'calibration_status')
    assert [item['value'] for item in status['enum_values']] == [
        'not_required', 'valid', 'due_soon', 'overdue']
    assert all(item.get('label') and item.get('color')
               for item in status['enum_values'])
    assert status['semantics']['readonly_always'] is True
    assert status['value_help']['source']['type'] == 'enum'
    assert status['value_help']['source']['enum_type_id'] == \
        'equipment_calibration_status'
    assert _field(schema, 'life_used')['semantics']['readonly_always'] is True
    assert _field(schema, 'life_warn_pct')['default'] == 80
    assert _field(schema, 'life_used')['default'] == 0
    uom = _field(schema, 'life_uom_id')
    assert uom['semantics']['display']['target_type'] == 'uom'
    assert uom['value_help']['source']['target_bo'] == 'uom'
    assert {'equipment_calibration_consistency',
            'equipment_life_consistency'} <= _guard_names(schema)
    assert 'idx_equipment_calibration_due' in _index_names(schema)
    ui = schema.get('ui_view_config') or {}
    form_text = str(ui.get('form') or '')
    detail_text = str(ui.get('detail') or '')
    for field_id in expected_types:
        assert field_id in form_text, field_id
        assert field_id in detail_text, field_id


def test_m3_work_order_operation_snapshot_declared():
    schema = _load('work_order_operation')
    for field_id in ('work_definition_revision', 'min_queue_minutes',
                     'max_queue_minutes'):
        field = _field(schema, field_id)
        assert field is not None, field_id
        assert field['nullable'] is True
        assert field['semantics']['readonly_always'] is True
        assert field['ui']['editable'] is False
    detail_text = str((schema.get('ui_view_config') or {}).get('detail') or '')
    assert 'work_definition_revision' in detail_text
    definition_op = _load('work_definition_operation')
    entry = _guard_entry(definition_op,
                         'work_definition_operation_queue_window')
    assert entry is not None
    assert set(entry['actions']) == {'crud_create', 'crud_update'}


def test_m4_inspection_plan_line_binding_declared():
    schema = _load('inspection_plan_line')
    definition = _field(schema, 'work_definition_id')
    operation = _field(schema, 'operation_id')
    assert definition['type'] == 'integer' and definition['nullable'] is True
    assert operation['type'] == 'integer' and operation['nullable'] is True
    assert definition['value_help']['source']['target_bo'] == 'work_definition'
    assert operation['value_help']['source']['target_bo'] == \
        'work_definition_operation'
    assert operation['semantics']['display']['target_type'] == \
        'work_definition_operation'
    assert 'idx_inspection_plan_line_definition_op' in _index_names(schema)
    entry = _guard_entry(schema,
                         'inspection_plan_line_operation_same_definition')
    assert entry is not None
    assert set(entry['actions']) == {'crud_create', 'crud_update'}


def test_m5_process_instruction_guard_declared():
    schema = _load('process_instruction')
    entry = _guard_entry(schema, 'process_instruction_parameter_consistency')
    assert entry is not None
    assert set(entry['actions']) == {'crud_create', 'crud_update'}


def test_generated_schema_contains_new_columns_and_indexes():
    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    for token in (
            'calibration_due_at', 'calibration_status', 'life_limit',
            'life_uom_id', 'life_warn_pct', 'life_used',
            'work_definition_revision', 'min_queue_minutes',
            'max_queue_minutes', 'idx_equipment_calibration_due',
            'idx_inspection_plan_line_definition_op'):
        assert token in sql, token


# ════════════════════════════════════════
# 守卫
# ════════════════════════════════════════
def test_guard_equipment_calibration_consistency():
    from meta.core.guard_registry import (
        equipment_calibration_consistency as guard)

    assert not guard(_ctx({'asset_class': 'PRODUCTION',
                           'calibration_due_at': '2026-12-31'})).ok
    assert not guard(_ctx({'asset_class': 'PRODUCTION',
                           'calibration_status': 'valid'})).ok
    assert guard(_ctx({'asset_class': 'PRODUCTION'})).ok
    assert guard(_ctx({'asset_class': 'TOOL',
                       'calibration_due_at': '2026-12-31'})).ok
    assert guard(_ctx({'asset_class': 'METER',
                       'calibration_due_at': '2026-12-31',
                       'calibration_status': 'due_soon'})).ok
    assert not guard(_ctx({'asset_class': 'TOOL',
                           'calibration_status': 'valid'})).ok
    assert not guard(_ctx({'asset_class': 'TOOL',
                           'calibration_due_at': '2026-12-31',
                           'calibration_status': 'not_required'})).ok
    assert not guard(_ctx({'asset_class': 'TOOL',
                           'calibration_due_at': '2026-12-31',
                           'calibration_status': 'bogus'})).ok


def test_guard_equipment_life_consistency():
    from meta.core.guard_registry import equipment_life_consistency as guard

    assert not guard(_ctx({'life_limit': 0})).ok
    assert not guard(_ctx({'life_limit': -1})).ok
    assert not guard(_ctx({'life_limit': 'abc'})).ok
    assert not guard(_ctx({'life_limit': 100})).ok  # 缺 uom
    assert guard(_ctx({'life_limit': 100, 'life_uom_id': 1})).ok  # 无 source/缺表 fail-open
    assert not guard(_ctx({'life_uom_id': 1})).ok  # 无上限却挂单位
    assert not guard(_ctx({'life_limit': 100, 'life_uom_id': 1,
                           'life_warn_pct': 0})).ok
    assert not guard(_ctx({'life_limit': 100, 'life_uom_id': 1,
                           'life_warn_pct': 101})).ok
    assert not guard(_ctx({'life_limit': 100, 'life_uom_id': 1,
                           'life_used': -1})).ok
    assert guard(_ctx({'life_limit': 100, 'life_uom_id': 1,
                       'life_warn_pct': 80, 'life_used': 0})).ok

    conn, source = _conn_with([
        'CREATE TABLE uom_groups (id INTEGER PRIMARY KEY, code TEXT)',
        'CREATE TABLE uoms (id INTEGER PRIMARY KEY, uom_group_id INTEGER)',
        "INSERT INTO uom_groups (id, code) VALUES (1, 'COUNT')",
        "INSERT INTO uom_groups (id, code) VALUES (2, 'LENGTH')",
        'INSERT INTO uoms (id, uom_group_id) VALUES (11, 1)',
        'INSERT INTO uoms (id, uom_group_id) VALUES (12, 2)',
    ])
    try:
        assert guard(_ctx({'life_limit': 100, 'life_uom_id': 11},
                          source=source)).ok
        assert not guard(_ctx({'life_limit': 100, 'life_uom_id': 12},
                              source=source)).ok
        assert not guard(_ctx({'life_limit': 100, 'life_uom_id': 99},
                              source=source)).ok
    finally:
        conn.close()


def test_guard_queue_window():
    from meta.core.guard_registry import (
        work_definition_operation_queue_window as guard)

    assert guard(_ctx({})).ok
    assert guard(_ctx({'queue_minutes': 10, 'min_queue_minutes': 5,
                       'max_queue_minutes': 30})).ok
    assert not guard(_ctx({'min_queue_minutes': -1})).ok
    assert not guard(_ctx({'max_queue_minutes': 'abc'})).ok
    assert not guard(_ctx({'min_queue_minutes': 20,
                           'max_queue_minutes': 10})).ok
    assert not guard(_ctx({'queue_minutes': 4,
                           'min_queue_minutes': 5})).ok
    assert not guard(_ctx({'queue_minutes': 31,
                           'max_queue_minutes': 30})).ok
    assert guard(_ctx({'min_queue_minutes': 5})).ok


def test_guard_inspection_plan_line_same_definition():
    from meta.core.guard_registry import (
        inspection_plan_line_operation_same_definition as guard)

    assert guard(_ctx({})).ok
    assert guard(_ctx({'work_definition_id': 3})).ok
    assert not guard(_ctx({'operation_id': 11})).ok
    conn, source = _conn_with([
        'CREATE TABLE work_definition_operations '
        '(id INTEGER PRIMARY KEY, work_definition_id INTEGER)',
        'INSERT INTO work_definition_operations VALUES (11, 3)',
    ])
    try:
        assert guard(_ctx({'work_definition_id': 3, 'operation_id': 11},
                          source=source)).ok
        assert not guard(_ctx({'work_definition_id': 4,
                               'operation_id': 11}, source=source)).ok
        assert not guard(_ctx({'work_definition_id': 3,
                               'operation_id': 99}, source=source)).ok
        # 缺表 fail-open
        assert guard(_ctx({'work_definition_id': 9, 'operation_id': 88})).ok
    finally:
        conn.close()


def test_guard_process_instruction_parameters():
    from meta.core.guard_registry import (
        process_instruction_parameter_consistency as guard)

    assert guard(_ctx({'operation_id': 1, 'instruction_kind': 'text',
                       'title': 'T', 'content': 'C'})).ok
    assert not guard(_ctx({'operation_id': 1, 'instruction_kind': 'text',
                           'title': 'T', 'content': 'C',
                           'parameter_code': 'X'})).ok
    base = {'operation_id': 2, 'instruction_kind': 'parameter',
            'parameter_code': 'TEMP', 'parameter_name': '温度',
            'data_type': 'numeric', 'direction': 'set',
            'target_value': '20', 'min_value': '10', 'max_value': '30'}
    assert guard(_ctx(base)).ok
    assert not guard(_ctx({**base, 'parameter_name': ''})).ok
    assert not guard(_ctx({**base, 'min_value': '40'})).ok
    assert not guard(_ctx({**base, 'target_value': 'abc'})).ok
    assert not guard(_ctx({**base, 'target_value': ''})).ok
    collect = {**base, 'direction': 'collect', 'target_value': ''}
    assert guard(_ctx(collect)).ok
    assert not guard(_ctx({**base, 'data_type': 'boolean',
                           'uom_id': 5})).ok


# ════════════════════════════════════════
# 迁移
# ════════════════════════════════════════
def test_v620_equipment_migration_idempotent_and_rollback():
    conn = new_compat_conn('mes_masterdata_followup.db')
    try:
        conn.execute('CREATE TABLE equipment (id INTEGER PRIMARY KEY, '
                     'asset_class TEXT)')
        assert v620.migrate_conn(conn) is True
        assert v620.migrate_conn(conn) is True
        assert v620.verify_conn(conn) is True
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(equipment)').fetchall()}
        assert {'calibration_due_at', 'calibration_status', 'life_limit',
                'life_uom_id', 'life_warn_pct', 'life_used'} <= cols
        assert v620.rollback(conn) is True
        cols_after = {row[1] for row in conn.execute(
            'PRAGMA table_info(equipment)').fetchall()}
        assert 'calibration_due_at' in cols_after  # 回滚保留业务列
        assert callable(v620.migrate_pg)
    finally:
        conn.close()


def test_v621_work_order_operation_migration_idempotent():
    conn = new_compat_conn('mes_masterdata_followup.db')
    try:
        conn.execute('CREATE TABLE work_order_operations (id INTEGER PRIMARY KEY)')
        assert v621.migrate_conn(conn) is True
        assert v621.migrate_conn(conn) is True
        assert v621.verify_conn(conn) is True
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(work_order_operations)').fetchall()}
        assert {'work_definition_revision', 'min_queue_minutes',
                'max_queue_minutes'} <= cols
        assert v621.rollback(conn) is True
        assert callable(v621.migrate_pg)
    finally:
        conn.close()


def test_v622_inspection_plan_line_migration_idempotent():
    conn = new_compat_conn('mes_masterdata_followup.db')
    try:
        conn.execute('CREATE TABLE inspection_plan_lines (id INTEGER PRIMARY KEY)')
        assert v622.migrate_conn(conn) is True
        assert v622.migrate_conn(conn) is True
        assert v622.verify_conn(conn) is True
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(inspection_plan_lines)').fetchall()}
        assert {'work_definition_id', 'operation_id'} <= cols
        assert v622.rollback(conn) is True
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(inspection_plan_lines)').fetchall()}
        assert 'idx_inspection_plan_line_definition_op' not in indexes
        assert callable(v622.migrate_pg)
    finally:
        conn.close()

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
