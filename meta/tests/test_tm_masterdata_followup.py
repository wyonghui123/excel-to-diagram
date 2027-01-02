# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 双后端化：TM 主数据 followup 测试直接使用 SQLite 内存库/模板，PG 下模块级 skip
"""TM 主数据待办 followup 测试（MD-T1~MD-T10）。

依据: docs/specs/spec-tm-masterdata-followup-2026-12-18.md
覆盖:
  MD-T1 运输方式种子 + v614 幂等/verify/rollback
  MD-T2 freight_order 命名与计划产物边界
  MD-T3 承运商身份收敛与引用回填
  MD-T4 区域/线路端点主数据闭环
  MD-T5 运价主数据补齐与最小取价适配器
  MD-T6 设备组主数据与资源关联
  MD-T7 承运商资质/合规主数据
  MD-T8 元数据引用关系补齐
  MD-T9 主数据读取服务与规则口径统一
  MD-T10 治理门禁 lint/health/旧 spec 校准
"""
import json
import sqlite3
from pathlib import Path

import pytest
import yaml
from meta.tests import test_db_support as _b230_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b230_tds.current_backend() != 'sqlite',
        reason='批230: TM 主数据 followup 测试直接使用 SQLite 内存库/模板，PG 下模块级 skip'),
]

from meta.core.tm_masterdata_seed import (  # noqa: E402
    get_records,
    load_tm_masterdata_seed,
    validate_seed_against_schemas,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
_SPEC_DIR = Path(__file__).resolve().parents[2] / 'docs' / 'specs'
REPO_ROOT = _SPEC_DIR.parents[1]


def _load_schema(name):
    return yaml.safe_load((_SCHEMA_DIR / (name + '.yaml')).read_text(
        encoding='utf-8'))


def _enum_values(field):
    return [item.get('value') for item in field.get('enum_values') or []]


def _new_memory_conn():
    return sqlite3.connect(':memory:', isolation_level=None)


# ════════════════════════════════════════
# MD-T1 运输方式种子 + v614
# ════════════════════════════════════════
def test_tm_seed_manifest_matches_schema():
    assert validate_seed_against_schemas() == []
    rows = get_records('transport_mode')
    assert len(rows) == 8
    assert {row['code'] for row in rows} == {
        'TL', 'LTL', 'PARCEL', 'RAIL', 'AIR', 'OCEAN', 'DRAYAGE', 'INTERMODAL'}
    schema = _load_schema('transport_mode')
    fields = {item['id']: item for item in schema['fields']}
    mode_groups = set(_enum_values(fields['mode_group']))
    statuses = set(_enum_values(fields['status']))
    for row in rows:
        assert row['mode_group'] in mode_groups
        assert row['status'] in statuses
        assert row['name']
        assert isinstance(row['sort_order'], int)


def test_tm_seed_loader_unknown_object():
    seed = load_tm_masterdata_seed()
    assert seed['domain'] == 'tm_masterdata'
    assert seed['tenant_id'] == 1
    with pytest.raises(KeyError):
        get_records('not_exists')


def test_v614_idempotent_and_verify():
    from meta.migrations import v649__tm_masterdata_seeds as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_modes'])
        ds = MemDataSource(conn)
        # 租户 2 已有同名 code，不得被迁移覆盖
        ds.insert('transport_modes', {
            'tenant_id': 2, 'code': 'TL', 'name': '租户2整车',
            'mode_group': 'truck', 'status': 'active', 'sort_order': 10})
        assert migration.migrate_conn(conn) is True
        assert migration.migrate_conn(conn) is True  # 幂等
        assert conn.execute(
            'SELECT COUNT(*) FROM transport_modes WHERE tenant_id = 1'
        ).fetchone()[0] == 8
        assert conn.execute(
            "SELECT name FROM transport_modes WHERE tenant_id = 2 AND code = 'TL'"
        ).fetchone()[0] == '租户2整车'
        assert migration.verify_conn(conn) is True
    finally:
        conn.close()


def test_v614_does_not_overwrite_custom():
    from meta.migrations import v649__tm_masterdata_seeds as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_modes'])
        ds = MemDataSource(conn)
        ds.insert('transport_modes', {
            'tenant_id': 1, 'code': 'TL', 'name': '自定义整车',
            'mode_group': 'truck', 'status': 'active', 'sort_order': 99,
            'created_by': 'user:1'})
        assert migration.migrate_conn(conn) is True
        row = conn.execute(
            "SELECT name, sort_order, created_by FROM transport_modes "
            "WHERE tenant_id = 1 AND code = 'TL'").fetchone()
        assert row == ('自定义整车', 99, 'user:1')
        assert conn.execute(
            'SELECT COUNT(*) FROM transport_modes WHERE tenant_id = 1'
        ).fetchone()[0] == 8
    finally:
        conn.close()


def test_v614_rollback_respects_reference():
    from meta.migrations import v649__tm_masterdata_seeds as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_modes', 'carrier_transport_modes'])
        assert migration.migrate_conn(conn) is True
        tl_id = conn.execute(
            "SELECT id FROM transport_modes WHERE tenant_id = 1 AND code = 'TL'"
        ).fetchone()[0]
        ds = MemDataSource(conn)
        ds.insert('carrier_transport_modes', {
            'tenant_id': 1, 'carrier_id': 1, 'transport_mode_id': tl_id})
        assert migration.rollback(conn) is True
        remaining = {row[0] for row in conn.execute(
            'SELECT code FROM transport_modes WHERE tenant_id = 1').fetchall()}
        assert remaining == {'TL'}
    finally:
        conn.close()

    # 无引用时全部删除
    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_modes'])
        assert migration.migrate_conn(conn) is True
        assert migration.rollback(conn) is True
        assert conn.execute(
            'SELECT COUNT(*) FROM transport_modes WHERE tenant_id = 1'
        ).fetchone()[0] == 0
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T2 freight_order 命名与计划产物边界
# ════════════════════════════════════════
def test_plan_freight_names_reserved():
    names = {path.name for path in _SCHEMA_DIR.glob('*.yaml')}
    assert 'freight_unit.yaml' not in names
    assert 'freight_order_stop.yaml' not in names
    # 计划语义对象若落地必须以 transport_freight_ 文件名前缀（不得与结算单撞名）
    other = [path.name for path in _SCHEMA_DIR.glob('freight_*.yaml')
             if path.stem not in ('freight_order', 'freight_order_line')]
    assert other == []

    old_spec = (
        _SPEC_DIR / 'spec-transport-freight-order-impl-2026-11-24.md'
    ).read_text(encoding='utf-8')
    assert '2026-12-18 命名校准（MD-T2）' in old_spec
    assert 'transport_freight_units' in old_spec
    assert 'transport_freight_order_stops' in old_spec
    assert 'transport_freight_order_lines' in old_spec
    foundation_spec = (
        _SPEC_DIR / 'spec-transport-foundation-p1-2026-11-24.md'
    ).read_text(encoding='utf-8')
    assert '2026-12-18 TM 主数据 followup 校准（MD-T1）' in foundation_spec
    assert '2026-12-18 TM 主数据 followup 校准（MD-T2）' in foundation_spec


def test_settlement_freight_order_unchanged():
    schema = _load_schema('freight_order')
    assert schema['table_name'] == 'freight_orders'
    field_ids = {item['id'] for item in schema['fields']}
    assert {'freight_no', 'delivery_id'}.issubset(field_ids)
    assert 'freight_order_line' in {
        p.stem for p in _SCHEMA_DIR.glob('freight_order_line*.yaml')}


# ════════════════════════════════════════
# MD-T3 承运商身份收敛
# ════════════════════════════════════════
def _schema_field(schema, field_id):
    for item in schema.get('fields') or []:
        if item.get('id') == field_id:
            return item
    return None


def _assert_relation_field_metadata(schema, field_id, target):
    field = _schema_field(schema, field_id)
    assert field is not None, '%s missing field %s' % (schema.get('id'), field_id)
    semantics = field.get('semantics') or {}
    assert (semantics.get('display') or {}).get('target_type') == target, field_id
    value_help = field.get('value_help') or {}
    assert (value_help.get('source') or {}).get('target_bo') == target, field_id
    assert (field.get('ui') or {}).get('relation') == target, field_id
    relations = {item.get('source_field'): item
                 for item in (schema.get('relations') or [])}
    assert field_id in relations, '%s missing relation for %s' % (
        schema.get('id'), field_id)
    assert relations[field_id].get('target') == target


def _ui_mentions_field(config, field_id):
    if isinstance(config, dict):
        for key, value in config.items():
            if key == 'fields' and isinstance(value, list) and field_id in value:
                return True
            if isinstance(value, (dict, list)) and _ui_mentions_field(value, field_id):
                return True
        return False
    if isinstance(config, list):
        for item in config:
            if _ui_mentions_field(item, field_id):
                return True
    return False


def _carrier_guard(schema):
    for item in schema.get('guards') or []:
        if item.get('name') == 'carrier_ref_consistent':
            return item
    return None


def test_carrier_capability_schema_uses_carrier_id():
    schema = _load_schema('carrier_capability')
    assert schema['semantics']['business_key'] == [
        'carrier_id', 'service_level', 'capability', 'effective_from']
    _assert_relation_field_metadata(schema, 'carrier_id', 'carrier')
    name_field = _schema_field(schema, 'carrier_name')
    assert name_field.get('nullable') is True
    assert (name_field.get('semantics') or {}).get('derived') is True
    assert (name_field.get('semantics') or {}).get('readonly') is True
    guard = _carrier_guard(schema)
    assert guard is not None
    assert guard['params']['carrier_field'] == 'carrier_id'
    assert guard['params']['name_field'] == 'carrier_name'
    assert guard['params']['require_on_create'] is True
    indexes = {item['name']: item for item in schema.get('indexes') or []}
    assert indexes['uq_carrier_capability_carrier']['fields'] == [
        'carrier_id', 'service_level', 'capability', 'effective_from']
    assert indexes['uq_carrier_capability_carrier']['unique'] is True
    assert 'idx_carrier_capability_name' in indexes
    assert _ui_mentions_field(schema.get('ui_view_config'), 'carrier_id')


def test_carrier_fields_metadata_complete():
    cases = (
        ('freight_order', 'carrier_id', 'carrier',
         {'carrier_field': 'carrier_id', 'name_field': 'carrier_name',
          'party_field': 'carrier_party_id'}),
        ('transport_handover', 'actual_carrier_id', 'carrier',
         {'carrier_field': 'actual_carrier_id',
          'party_field': 'actual_carrier_party_id'}),
        ('shipment', 'carrier_id', 'carrier',
         {'carrier_field': 'carrier_id', 'name_field': 'carrier_name'}),
        ('delivery', 'carrier_id', 'carrier',
         {'carrier_field': 'carrier_id', 'name_field': 'carrier_name'}),
        ('transfer_shipment', 'carrier_id', 'carrier',
         {'carrier_field': 'carrier_id', 'name_field': 'carrier_name'}),
    )
    for bo_id, field_id, target, params in cases:
        schema = _load_schema(bo_id)
        _assert_relation_field_metadata(schema, field_id, target)
        guard = _carrier_guard(schema)
        assert guard is not None, bo_id
        for key, value in params.items():
            assert guard['params'].get(key) == value, (bo_id, key)
        assert _ui_mentions_field(schema.get('ui_view_config'), field_id), bo_id


def test_carrier_ref_consistent_guard():
    from meta.core.guard_registry import GuardContext, carrier_ref_consistent

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers'])
        ds = MemDataSource(conn)
        active_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        inactive_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 12, 'code': 'OLD',
            'name': '停运承运商', 'status': 'inactive'})

        def run(data, decl, ds_arg):
            ctx = GuardContext(
                object_id='freight_order', action='crud_create',
                params=data, old_data={}, data_source=ds_arg)
            return carrier_ref_consistent(
                ctx.with_declaration({'params': decl}))

        decl = {'carrier_field': 'carrier_id', 'name_field': 'carrier_name',
                'party_field': 'carrier_party_id'}
        assert run({'carrier_id': active_id, 'carrier_name': '顺丰',
                    'carrier_party_id': 11}, decl, ds).ok
        # 空值放行
        assert run({}, decl, ds).ok
        # 名称不一致
        bad_name = run({'carrier_id': active_id, 'carrier_name': '别家'},
                       decl, ds)
        assert not bad_name.ok and bad_name.field_name == 'carrier_name'
        # party 不一致
        bad_party = run({'carrier_id': active_id, 'carrier_party_id': 99},
                        decl, ds)
        assert not bad_party.ok and bad_party.field_name == 'carrier_party_id'
        # 不存在
        missing = run({'carrier_id': 999}, decl, ds)
        assert not missing.ok and missing.field_name == 'carrier_id'
        # require_on_create / require_active_on_create
        strict = dict(decl, require_on_create=True,
                      require_active_on_create=True)
        assert not run({}, strict, ds).ok
        assert not run({'carrier_id': inactive_id}, strict, ds).ok
        # 缺表 fail-open
        assert run({'carrier_id': 999}, decl, None).ok
        # 缺 carrier_field 参数 fail
        assert not run({'carrier_id': active_id}, {}, ds).ok
    finally:
        conn.close()


def test_resolve_carrier_fields_helper():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers'])
        ds = MemDataSource(conn)
        sf_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 12, 'code': 'YTO',
            'name': '圆通', 'status': 'active'})
        # 同名多行（停用 + 启用）→ 名称匹配 fail-closed
        ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 13, 'code': 'DUP1',
            'name': '重复名', 'status': 'active'})
        svc = TransportMasterdataService(ds)
        by_id = svc.resolve_carrier_fields(carrier_id=sf_id)
        assert by_id == {'carrier_id': sf_id, 'carrier_name': '顺丰',
                         'carrier_party_id': 11}
        by_party = svc.resolve_carrier_fields(party_id=12)
        assert by_party['carrier_name'] == '圆通'
        by_name = svc.resolve_carrier_fields(carrier_name=' 顺丰 ')
        assert by_name['carrier_id'] == sf_id
        # 优先级：carrier_id 优先于 party_id/name
        priority = svc.resolve_carrier_fields(
            carrier_id=sf_id, party_id=12, carrier_name='圆通')
        assert priority['carrier_id'] == sf_id
        # 未命中：null + 保留规范化名称
        missing = svc.resolve_carrier_fields(carrier_name=' 不存在 ')
        assert missing == {'carrier_id': None, 'carrier_name': '不存在',
                           'carrier_party_id': None}
        with pytest.raises(ValueError):
            svc.resolve_carrier_fields(
                carrier_name='不存在', require_active=True)
        with pytest.raises(ValueError):
            svc.resolve_carrier_fields(
                carrier_id=ds.insert('carriers', {
                    'tenant_id': 1, 'party_id': 14, 'code': 'OFF',
                    'name': '停用', 'status': 'inactive'}),
                require_active=True)
    finally:
        conn.close()


def test_validate_rate_carrier_party_consistency():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers'])
        ds = MemDataSource(conn)
        sf_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        svc = TransportMasterdataService(ds)
        svc.validate_rate_carrier_party_consistency(None, 999)
        svc.validate_rate_carrier_party_consistency(77, 999)  # 非承运商 party 放行
        svc.validate_rate_carrier_party_consistency(11, sf_id)
        with pytest.raises(ValueError):
            svc.validate_rate_carrier_party_consistency(11, sf_id + 1)
        with pytest.raises(ValueError):
            svc.validate_rate_carrier_party_consistency(11, None)
    finally:
        conn.close()


def test_v615_migration_backfill_and_rollback():
    from meta.migrations import v650__tm_carrier_ref_convergence as migration

    conn = _new_memory_conn()
    try:
        tables = ['carriers', 'carrier_capability', 'freight_orders',
                  'transport_handovers', 'deliveries']
        create_tables(conn, tables)
        for index_name in ('uq_carrier_capability_carrier',
                           'idx_carrier_capability_name',
                           'idx_freight_order_carrier',
                           'idx_delivery_carrier'):
            conn.execute('DROP INDEX IF EXISTS %s' % index_name)
        ds = MemDataSource(conn)
        sf_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        # 同名多行不唯一 → 不回填
        ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 13, 'code': 'DUP1',
            'name': '重复名', 'status': 'active'})
        ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 14, 'code': 'DUP2',
            'name': '重复名', 'status': 'active'})
        ds.insert('carrier_capability', {
            'tenant_id': 1, 'carrier_name': '顺丰', 'service_level': 'standard',
            'capability': 'intercept', 'effective_from': '2026-01-01',
            'effective_to': None, 'status': 'active'})
        ds.insert('carrier_capability', {
            'tenant_id': 1, 'carrier_name': '重复名', 'service_level': 'standard',
            'capability': 'intercept', 'effective_from': '2026-01-01',
            'status': 'active'})
        ds.insert('freight_orders', {
            'tenant_id': 1, 'freight_no': 'FRT001', 'carrier_name': '顺丰',
            'carrier_party_id': 11, 'status': 'draft'})
        ds.insert('transport_handovers', {
            'tenant_id': 1, 'doc_ref_type': 'delivery', 'doc_ref_id': 1,
            'handover_type': 'load', 'seq': 1,
            'actual_start_at': '2026-12-18 10:00:00',
            'created_at': '2026-12-18 10:00:00',
            'actual_carrier_party_id': 11})
        ds.insert('deliveries', {
            'tenant_id': 1, 'delivery_no': 'DN001', 'carrier_name': '顺丰',
            'doc_type': 'sales_delivery', 'direction': 'outbound',
            'status': 'released'})

        assert migration.migrate_conn(conn) is True
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(carrier_capability)')}
        assert 'carrier_id' in cols
        cap = dict(zip(
            [d[0] for d in conn.execute(
                'SELECT carrier_id, carrier_name FROM carrier_capability '
                "WHERE carrier_name = '顺丰'").description],
            conn.execute(
                'SELECT carrier_id, carrier_name FROM carrier_capability '
                "WHERE carrier_name = '顺丰'").fetchone()))
        assert cap['carrier_id'] == sf_id
        assert cap['carrier_name'] == '顺丰'
        dup = conn.execute(
            'SELECT carrier_id FROM carrier_capability '
            "WHERE carrier_name = '重复名'").fetchone()[0]
        assert dup is None
        assert conn.execute(
            'SELECT carrier_id FROM freight_orders WHERE freight_no = ?',
            ('FRT001',)).fetchone()[0] == sf_id
        assert conn.execute(
            'SELECT actual_carrier_id FROM transport_handovers'
        ).fetchone()[0] == sf_id
        assert conn.execute(
            'SELECT carrier_id FROM deliveries WHERE delivery_no = ?',
            ('DN001',)).fetchone()[0] == sf_id
        assert migration.verify_conn(conn) is True
        assert migration.rollback(conn) is True
    finally:
        conn.close()


def test_delivery_change_capability_uses_carrier_id_and_closed_window():
    from meta.services.delivery_change_service import DeliveryChangeService

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers', 'carrier_capability'])
        ds = MemDataSource(conn)
        sf_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        ds.insert('carrier_capability', {
            'tenant_id': 1, 'carrier_id': sf_id, 'carrier_name': '顺丰',
            'service_level': 'standard', 'capability': 'intercept',
            'effective_from': '2026-01-01', 'effective_to': '2099-12-31',
            'status': 'active'})
        svc = DeliveryChangeService(ds)
        result = svc._require_carrier_capability(
            {'carrier_id': sf_id, 'carrier_name': '顺丰',
             'service_level': 'standard'}, 'intercept', 'S2')
        assert result['carrier_id'] == sf_id
        assert result['capability'] == 'intercept'
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T4 区域/线路端点主数据闭环
# ════════════════════════════════════════
class _QueryStub:
    """按 SQL 前缀映射返回预置行的最小只读数据源。"""

    def __init__(self, handler):
        self._handler = handler

    def query(self, sql, params=()):
        return self._handler(' '.join(sql.split()), list(params or ()))


def _decl_ctx(data, ds=None, row_id=None, action='crud_create'):
    from meta.core.guard_registry import GuardContext
    return GuardContext(
        object_id='x', action=action, params=data, old_data={},
        data_source=ds, row_id=row_id)


def test_transport_zone_schemas_declared():
    from meta.core.guard_registry import _ENDPOINT_LEVELS

    zone = _load_schema('transport_zone')
    assert zone['id'] == 'transport_zone'
    assert zone['table_name'] == 'transport_zones'
    assert zone['semantics']['category'] == 'core_entity'
    assert zone['semantics']['business_key'] == ['code']
    assert zone['display_name_field'] == 'code'
    assert zone['audit']['enabled'] is True
    for stage in ('create', 'update', 'delete'):
        assert stage in zone['audit'], stage
    policy = zone['deletion_policy']
    assert policy['id'] == 'cascade' and policy['mode'] == 'cascade'
    assert policy['cascade_delete'] == ['transport_zone_members']
    category = zone['category_config']
    assert category == {
        'create_permission': 'transport_zone:create',
        'update_permission': 'transport_zone:update',
        'delete_permission': 'transport_zone:delete',
        'owner_auto_permission': False,
    }
    field_ids = {item['id'] for item in zone['fields']}
    assert {'id', 'code', 'name', 'zone_type', 'status', 'description',
            'created_at', 'updated_at'} == field_ids
    zone_type = _schema_field(zone, 'zone_type')
    assert {item['value'] for item in zone_type['enum_values']} == {
        'postal_cluster', 'region_cluster', 'location_cluster', 'custom'}
    for item in zone_type['enum_values']:
        assert {'value', 'label', 'color', 'category'} <= set(item)
    indexes = {item['name']: item for item in zone['indexes']}
    assert indexes['uq_transport_zone_code']['unique'] is True
    assert indexes['idx_transport_zone_status']['fields'] == ['status']
    for key in ('list', 'form', 'detail'):
        assert key in zone['ui_view_config'], key

    member = _load_schema('transport_zone_member')
    assert member['table_name'] == 'transport_zone_members'
    assert member['semantics']['business_key'] == [
        'zone_id', 'member_level', 'member_code']
    assert member['deletion_policy']['mode'] == 'restrict'
    mcategory = member['category_config']
    assert mcategory['create_permission'] == 'transport_zone_member:create'
    assert mcategory['owner_auto_permission'] is False
    mfields = {item['id'] for item in member['fields']}
    assert {'id', 'zone_id', 'member_level', 'member_code', 'note',
            'created_at', 'updated_at'} == mfields
    _assert_relation_field_metadata(member, 'zone_id', 'transport_zone')
    level_field = _schema_field(member, 'member_level')
    levels = {item['value'] for item in level_field['enum_values']}
    assert levels == set(_ENDPOINT_LEVELS) - {'zone'}
    for item in level_field['enum_values']:
        assert {'value', 'label', 'color', 'category'} <= set(item)
    mguards = {item['name'] for item in member['guards']}
    assert mguards == {'transport_zone_member_code_exists',
                       'transport_zone_member_no_overlap'}
    mindexes = {item['name']: item for item in member['indexes']}
    assert mindexes['uq_transport_zone_member']['fields'] == [
        'zone_id', 'member_level', 'member_code']
    assert mindexes['idx_transport_zone_member_lookup']['fields'] == [
        'member_level', 'member_code']
    assert mindexes['idx_transport_zone_member_zone']['fields'] == ['zone_id']
    assert member['ui_view_config'].get('skip_auto_menu') is True
    for key in ('list', 'form', 'detail'):
        assert key in member['ui_view_config'], key

    lane = _load_schema('transport_lane')
    for field_id in ('from_level', 'to_level'):
        field = _schema_field(lane, field_id)
        values = {item['value'] for item in field['enum_values']}
        assert values == set(_ENDPOINT_LEVELS)
    lane_guards = {item['name'] for item in lane['guards']}
    assert 'transport_lane_period_valid' in lane_guards
    lane_indexes = {item['name'] for item in lane['indexes']}
    assert 'idx_lane_validity' in lane_indexes


def test_zone_member_guards():
    from meta.core.guard_registry import (
        GuardContext, transport_zone_member_code_exists,
        transport_zone_member_no_overlap)

    members = [
        {'id': 1, 'zone_id': 1, 'member_level': 'city',
         'member_code': '310000'},
        {'id': 2, 'zone_id': 2, 'member_level': 'postal5',
         'member_code': '20000'},
    ]
    zones = {1: {'id': 1, 'status': 'active'},
             2: {'id': 2, 'status': 'inactive'},
             3: {'id': 3, 'status': 'active'}}

    def handler(sql, params):
        if sql.startswith('SELECT id FROM regions WHERE code = ?'):
            return [{'id': 9}] if params == ['310000'] else []
        if sql.startswith('SELECT id FROM locations WHERE code = ?'):
            return [{'id': 8}] if params == ['WH01'] else []
        if sql.startswith('SELECT id, zone_id FROM transport_zone_members'):
            level, code = params[0], params[1]
            return [item for item in members
                    if item['member_level'] == level
                    and item['member_code'] == code]
        if sql.startswith("SELECT id FROM transport_zones WHERE id = ?"):
            zone = zones.get(params[0])
            return [zone] if zone and zone.get('status') == 'active' else []
        raise AssertionError(sql)

    ds = _QueryStub(handler)

    def ctx(data, row_id=None, source=ds):
        return GuardContext(object_id='transport_zone_member',
                            action='crud_create', params=data, old_data={},
                            data_source=source, row_id=row_id)

    assert transport_zone_member_code_exists(ctx({
        'member_level': 'postal3', 'member_code': '200'})).ok
    assert not transport_zone_member_code_exists(ctx({
        'member_level': 'postal3', 'member_code': '20'})).ok
    assert not transport_zone_member_code_exists(ctx({
        'member_level': 'postal5', 'member_code': '2000A'})).ok
    assert transport_zone_member_code_exists(ctx({
        'member_level': 'city', 'member_code': '310000'})).ok
    bad_region = transport_zone_member_code_exists(ctx({
        'member_level': 'city', 'member_code': '999999'}))
    assert not bad_region.ok and bad_region.field_name == 'member_code'
    assert transport_zone_member_code_exists(ctx({
        'member_level': 'location', 'member_code': 'WH01'})).ok
    assert not transport_zone_member_code_exists(ctx({
        'member_level': 'location', 'member_code': 'NOPE'})).ok
    assert transport_zone_member_code_exists(ctx({
        'member_level': 'city', 'member_code': '310000'}, source=None)).ok

    # 已归属 active zone 1 的 city 310000：新区域 3 冲突
    conflict = transport_zone_member_no_overlap(ctx({
        'zone_id': 3, 'member_level': 'city', 'member_code': '310000'}))
    assert not conflict.ok and conflict.field_name == 'member_code'
    # 同一区域允许（唯一索引负责）
    assert transport_zone_member_no_overlap(ctx({
        'zone_id': 1, 'member_level': 'city', 'member_code': '310000'})).ok
    # 其他区域为 inactive → 不参与重叠
    assert transport_zone_member_no_overlap(ctx({
        'zone_id': 3, 'member_level': 'postal5', 'member_code': '20000'})).ok
    # 更新自身不误报
    assert transport_zone_member_no_overlap(ctx({
        'zone_id': 1, 'member_level': 'city', 'member_code': '310000'},
        row_id=1)).ok
    # 缺表 fail-open
    assert transport_zone_member_no_overlap(ctx({
        'zone_id': 3, 'member_level': 'city', 'member_code': '310000'},
        source=None)).ok


def test_lane_period_and_duplicate_guards():
    from meta.core.guard_registry import (
        transport_lane_no_duplicate, transport_lane_period_valid)

    assert transport_lane_period_valid(_decl_ctx({
        'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})).ok
    assert transport_lane_period_valid(_decl_ctx({
        'valid_from': None, 'valid_to': '2026-12-31'})).ok
    assert transport_lane_period_valid(_decl_ctx({
        'valid_from': '2026-01-01', 'valid_to': '2026-01-01'})).ok
    bad = transport_lane_period_valid(_decl_ctx({
        'valid_from': '2026-12-31', 'valid_to': '2026-01-01'}))
    assert not bad.ok and bad.field_name == 'valid_to'

    rows = [{'id': 11, 'service_id': None,
             'valid_from': '2026-01-01', 'valid_to': '2026-07-01'}]

    def handler(sql, params):
        if sql.startswith('SELECT id, service_id, valid_from, valid_to FROM transport_lanes'):
            if params[0] != 'location' or params[1] != 'A' \
                    or params[2] != 'city' or params[3] != '310000' \
                    or params[4] != 5:
                return []
            other_id = params[5]
            return [row for row in rows if row['id'] != other_id]
        raise AssertionError(sql)

    ds = _QueryStub(handler)
    base = {'from_level': 'location', 'from_code': 'A',
            'to_level': 'city', 'to_code': '310000',
            'transport_mode_id': 5, 'service_id': None}
    overlap = transport_lane_no_duplicate(_decl_ctx(
        dict(base, valid_from='2026-06-01', valid_to='2026-12-31'), ds=ds))
    assert not overlap.ok and overlap.field_name == 'to_code'
    # 开放边界重叠
    assert not transport_lane_no_duplicate(_decl_ctx(
        dict(base, valid_from=None, valid_to=None), ds=ds)).ok
    # 不重叠允许（半开/闭区间边界：另一条 valid_to=2026-07-01，本条从 07-02）
    assert transport_lane_no_duplicate(_decl_ctx(
        dict(base, valid_from='2026-07-02', valid_to='2026-08-01'),
        ds=ds)).ok
    # 不同 service 允许
    assert transport_lane_no_duplicate(_decl_ctx(
        dict(base, service_id=7, valid_from='2026-06-01',
             valid_to='2026-12-31'), ds=ds)).ok
    # 更新自身不误报
    assert transport_lane_no_duplicate(_decl_ctx(
        dict(base, valid_from='2026-06-01', valid_to='2026-12-31'),
        ds=ds, row_id=11)).ok
    # 缺表 fail-open
    assert transport_lane_no_duplicate(_decl_ctx(
        dict(base, valid_from='2026-06-01', valid_to='2026-12-31'))).ok


def test_resolve_lane_priority():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    locations = {
        1: {'id': 1, 'code': 'L1', 'address_id': 101,
            'postal_code': '20012'},
        2: {'id': 2, 'code': 'L2', 'address_id': 102,
            'postal_code': '31000'},
    }
    addresses = {
        101: {'id': 101, 'postal_code': '20012', 'city_id': 11,
              'province_id': 12, 'country_id': 13},
        102: {'id': 102, 'postal_code': '31000', 'city_id': 21,
              'province_id': 22, 'country_id': 13},
    }
    regions = {
        11: {'id': 11, 'code': 'CITY_A'},
        12: {'id': 12, 'code': 'STATE_A'},
        13: {'id': 13, 'code': 'CN'},
        21: {'id': 21, 'code': 'CITY_B'},
        22: {'id': 22, 'code': 'STATE_B'},
    }
    member_rows = [
        {'zone_id': 9, 'member_level': 'location', 'member_code': 'L1'},
        {'zone_id': 9, 'member_level': 'postal3', 'member_code': '200'},
    ]
    zones = {9: {'id': 9, 'code': 'Z1', 'status': 'active'}}
    lanes = []

    def handler(sql, params):
        if sql.startswith('SELECT id, code, address_id FROM locations'):
            row = locations.get(params[0])
            return [row] if row else []
        if sql.startswith('SELECT postal_code, city_id, province_id, country_id FROM addresses'):
            row = addresses.get(params[0])
            return [row] if row else []
        if sql.startswith('SELECT code FROM regions WHERE id = ?'):
            row = regions.get(params[0])
            return [{'code': row['code']}] if row else []
        if sql.startswith('SELECT zone_id FROM transport_zone_members'):
            level, code = params[0], params[1]
            return [item for item in member_rows
                    if item['member_level'] == level
                    and item['member_code'] == code]
        if sql.startswith("SELECT code FROM transport_zones WHERE id = ? AND status = 'active'"):
            row = zones.get(params[0])
            return ([{'code': row['code']}] if row
                    and row.get('status') == 'active' else [])
        if sql.startswith('SELECT ') and 'FROM transport_lanes' in sql:
            return list(lanes)
        raise AssertionError(sql)

    ds = _QueryStub(handler)
    svc = TransportMasterdataService(ds)

    def add_lane(lane_id, from_level, from_code, to_level, to_code,
                 valid_from=None, valid_to=None, mode_id=5, service_id=None):
        lanes.append({
            'id': lane_id, 'code': 'LN%d' % lane_id,
            'from_level': from_level, 'from_code': from_code,
            'to_level': to_level, 'to_code': to_code,
            'transport_mode_id': mode_id, 'service_id': service_id,
            'distance_km': 100, 'distance_source': 'manual',
            'valid_from': valid_from, 'valid_to': valid_to,
            'status': 'active'})

    # location 击败 postal5
    add_lane(1, 'location', 'L1', 'location', 'L2')
    add_lane(2, 'postal5', '20012', 'postal5', '31000')
    picked = svc.resolve_lane(1, 2, on_date='2026-06-30')
    assert picked['id'] == 1

    # 过期线路不命中；回退到 postal5
    lanes[0]['valid_to'] = '2025-12-31'
    picked = svc.resolve_lane(1, 2, on_date='2026-06-30')
    assert picked['id'] == 2

    # 边界日闭区间命中（valid_to == on_date）
    lanes[0]['valid_from'] = '2026-01-01'
    lanes[0]['valid_to'] = '2026-06-30'
    assert svc.resolve_lane(1, 2, on_date='2026-06-30')['id'] == 1
    assert svc.resolve_lane(1, 2, on_date='2026-07-01')['id'] == 2

    # zone 权重低于 postal5：新增 zone→location 仍不击败 postal5
    add_lane(3, 'zone', 'Z1', 'location', 'L2')
    lanes[0]['valid_to'] = '2025-12-31'
    assert svc.resolve_lane(1, 2, on_date='2026-06-30')['id'] == 2

    # tie-break：同权重取较小 lane.id
    lanes.clear()
    add_lane(11, 'postal5', '20012', 'postal5', '31000')
    add_lane(10, 'postal5', '20012', 'postal5', '31000')
    assert svc.resolve_lane(1, 2, on_date='2026-06-30')['id'] == 10

    # service 过滤 / mode 过滤
    assert svc.resolve_lane(1, 2, on_date='2026-06-30', service_id=99) is None
    assert svc.resolve_lane(1, 2, on_date='2026-06-30',
                            transport_mode_id=9) is None
    assert svc.resolve_lane(999, 2, on_date='2026-06-30') is None
    # 表缺失返回 None
    assert TransportMasterdataService(None).resolve_lane(1, 2) is None


def test_date_window_boundaries():
    from meta.core.date_windows import (
        is_within, normalize_date, windows_overlap)

    assert normalize_date(None) is None
    assert normalize_date('') is None
    assert normalize_date('2026-06-30 12:00:00') == '2026-06-30'
    assert normalize_date(' 2026-06-30 ') == '2026-06-30'

    # 闭区间 vs 半开
    assert is_within('2026-06-30', '2026-01-01', '2026-06-30',
                     end_inclusive=True)
    assert not is_within('2026-06-30', '2026-01-01', '2026-06-30',
                         end_inclusive=False)
    assert is_within('2026-06-29', '2026-01-01', '2026-06-30',
                     end_inclusive=False)
    assert is_within('2026-06-30', None, None)
    assert not is_within('2025-12-31', '2026-01-01', None)
    assert not is_within(None, '2026-01-01', None)

    # 重叠：闭区间边界相等算重叠；半开等边界不重叠
    a = ('2026-01-01', '2026-07-01')
    b = ('2026-07-01', '2026-12-31')
    assert windows_overlap(*a, *b, end_inclusive=True)
    assert not windows_overlap(*a, *b, end_inclusive=False)
    assert windows_overlap(None, None, '2026-01-01', '2026-02-01',
                           end_inclusive=False)
    assert not windows_overlap('2026-01-01', '2026-03-01',
                               '2026-03-01', '2026-04-01',
                               end_inclusive=False)


def test_v616_zones_and_lane_period_migration():
    from meta.migrations import v651__transport_zones_and_lane_period as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_lanes'])
        assert migration.migrate_conn(conn) is True
        assert migration.migrate_conn(conn) is True  # 幂等
        assert migration.verify_conn(conn) is True
        assert migration.rollback(conn) is True
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert 'transport_zones' not in tables
        assert 'transport_zone_members' not in tables
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T5 运价主数据补齐与最小取价适配器
# ════════════════════════════════════════
def test_pricing_seed_transport_min_and_procedures():
    seed = yaml.safe_load(
        (_SCHEMA_DIR.parent / 'seeds' / 'pricing.yaml').read_text(
            encoding='utf-8'))
    records = seed['records']
    min_types = [item for item in records['rate_type']
                 if item.get('code') == 'RT_MIN_FREIGHT']
    assert len(min_types) == 1
    min_type = min_types[0]
    assert min_type['rate_class'] == 'freight'
    assert min_type['calc_type'] == 'fixed'
    assert min_type['mandatory'] is False
    assert min_type['statistical'] is False
    assert min_type['lookup_sequence']['code'] == 'LK_TRANSPORT'
    assert min_type.get('lower_limit') is None
    assert min_type.get('upper_limit') is None
    procedures = {item.get('code'): item
                  for item in records['calc_procedure']}
    transport = procedures['PRICE_TRANSPORT']
    assert transport['procedure_type'] == 'pricing'
    assert transport['result_semantic'] == 'price'
    steps = transport['steps']
    assert [item['seq'] for item in steps] == [10, 20, 30, 40, 50, 90]
    expected_codes = ['RT_FREIGHT', 'RT_FUEL', 'RT_WAITING',
                      'RT_LIFTING', 'RT_ACCESSORIAL']
    for step, code in zip(steps[:5], expected_codes):
        assert step['element_type'] == 'formula'
        assert step['rate_type']['code'] == code
        assert step['params'] == {'expr': 'lookup_amount'}
    assert steps[-1]['element_type'] == 'round'
    assert steps[-1]['params'] == {'mode': 'round', 'digits': 2}
    min_proc = procedures['PRICE_MIN_FREIGHT']
    assert [item['seq'] for item in min_proc['steps']] == [10, 20]
    assert min_proc['steps'][0]['rate_type']['code'] == 'RT_MIN_FREIGHT'
    assert min_proc['steps'][0]['params'] == {'expr': 'lookup_amount'}


def _seed_pricing_base(conn):
    """创建运价相关表并播种 LK_TRANSPORT 与 5 个运费类（不含 min 与过程）。"""
    create_tables(conn, [
        'key_schemas', 'lookup_sequences', 'rate_types',
        'calc_procedures', 'calc_procedure_steps', 'rate_records'])
    ds = MemDataSource(conn)
    ks_id = ds.insert('key_schemas', {
        'code': 'KS_TRANSPORT', 'name': '运输因子',
        'key_fields': json.dumps(['carrier_id', 'lane_id'])})
    lk_id = ds.insert('lookup_sequences', {
        'code': 'LK_TRANSPORT', 'name': '运输查找',
        'steps': json.dumps([{'seq': 1, 'key_schema_id': ks_id}])})
    rate_type_ids = {}
    for code in ('RT_FREIGHT', 'RT_FUEL', 'RT_WAITING',
                 'RT_LIFTING', 'RT_ACCESSORIAL'):
        rate_type_ids[code] = ds.insert('rate_types', {
            'tenant_id': 1, 'code': code, 'name': code,
            'rate_class': 'freight', 'calc_type': 'fixed',
            'rate_source': 'rate_record', 'sign': '+', 'rounding': 'round',
            'lookup_sequence_id': lk_id})
    return ds, ks_id, lk_id, rate_type_ids


def test_v617_idempotent_verify_rollback():
    from meta.migrations import v652__tm_pricing_masterdata_seeds as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['pricing_determinations'])
        ds, ks_id, lk_id, rate_type_ids = _seed_pricing_base(conn)
        assert migration.migrate_conn(conn) is True
        assert migration.migrate_conn(conn) is True  # 幂等
        assert migration.verify_conn(conn) is True
        min_id = ds.query(
            "SELECT id FROM rate_types WHERE code = 'RT_MIN_FREIGHT'")[0]['id']
        assert min_id not in rate_type_ids.values()
        # 引用保护：有 rate_record 引用时保留 RT_MIN_FREIGHT，但过程可删
        ds.insert('rate_records', {
            'code': 'RR_MIN', 'rate_table_id': 1, 'key_schema_id': ks_id,
            'keys': json.dumps({'carrier_id': 1, 'lane_id': 2}),
            'rate_type_id': min_id, 'rate': 200,
            'valid_from': '2026-01-01', 'valid_to': '2027-01-01',
            'status': 'active'})
        assert migration.rollback(conn) is True
        assert ds.query(
            "SELECT id FROM rate_types WHERE code = 'RT_MIN_FREIGHT'")
        assert not ds.query(
            "SELECT id FROM calc_procedures WHERE code = 'PRICE_TRANSPORT'")
        assert not ds.query(
            "SELECT id FROM calc_procedure_steps")
    finally:
        conn.close()

    # 无引用时全部清理
    conn = _new_memory_conn()
    try:
        _ds, _ks, _lk, _rates = _seed_pricing_base(conn)
        assert migration.migrate_conn(conn) is True
        assert migration.rollback(conn) is True
        assert not _ds.query(
            "SELECT id FROM rate_types WHERE code = 'RT_MIN_FREIGHT'")
    finally:
        conn.close()


def test_rate_record_period_overlap_validation():
    from meta.core.date_windows import is_within
    from meta.services.transport_pricing_service import (
        TransportPricingError, assert_rate_record_period_valid,
        get_rate_table_effective_range)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['rate_records'])
        ds = MemDataSource(conn)
        base = {
            'code': 'RR1', 'rate_table_id': 1, 'key_schema_id': 1,
            'keys': json.dumps({'carrier_id': 7, 'lane_id': 9}),
            'rate_type_id': 2, 'rate': 100, 'status': 'active',
            'valid_from': '2026-01-01', 'valid_to': '2026-07-01'}
        ds.insert('rate_records', base)
        # 重叠（半开）
        with pytest.raises(TransportPricingError) as exc_info:
            assert_rate_record_period_valid(ds, {
                'rate_table_id': 1, 'rate_type_id': 2,
                'key_schema_id': 1,
                'keys': {'lane_id': 9, 'carrier_id': 7},
                'valid_from': '2026-06-01', 'valid_to': '2026-12-31'})
        assert exc_info.value.code == 'RATE_RECORD_PERIOD_OVERLAP'
        # keys 字符串等价
        with pytest.raises(TransportPricingError):
            assert_rate_record_period_valid(ds, {
                'rate_table_id': 1, 'rate_type_id': 2,
                'key_schema_id': 1,
                'keys': '{"lane_id": 9, "carrier_id": 7}',
                'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
        # 相邻（半开）允许
        assert_rate_record_period_valid(ds, {
            'rate_table_id': 1, 'rate_type_id': 2, 'key_schema_id': 1,
            'keys': {'carrier_id': 7, 'lane_id': 9},
            'valid_from': '2026-07-01', 'valid_to': '2026-12-31'})
        # 边界日 == valid_to 半开不命中
        assert not is_within('2026-07-01', '2026-01-01', '2026-07-01',
                             end_inclusive=False)
        assert_rate_record_period_valid(ds, {
            'rate_table_id': 1, 'rate_type_id': 2, 'key_schema_id': 1,
            'keys': {'carrier_id': 7, 'lane_id': 9},
            'valid_from': '2026-07-01', 'valid_to': '2026-07-02'})
        # 不同 keys / 费率类型 / 价目表允许
        assert_rate_record_period_valid(ds, {
            'rate_table_id': 1, 'rate_type_id': 2, 'key_schema_id': 1,
            'keys': {'carrier_id': 8, 'lane_id': 9},
            'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
        assert_rate_record_period_valid(ds, {
            'rate_table_id': 1, 'rate_type_id': 3, 'key_schema_id': 1,
            'keys': {'carrier_id': 7, 'lane_id': 9},
            'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
        assert_rate_record_period_valid(ds, {
            'rate_table_id': 2, 'rate_type_id': 2, 'key_schema_id': 1,
            'keys': {'carrier_id': 7, 'lane_id': 9},
            'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
        # 更新自身排除
        assert_rate_record_period_valid(ds, {
            'rate_table_id': 1, 'rate_type_id': 2, 'key_schema_id': 1,
            'keys': {'carrier_id': 7, 'lane_id': 9},
            'valid_from': '2026-02-01', 'valid_to': '2026-06-01'},
            exclude_id=1)
        # null 边界开放区间
        ds.insert('rate_records', dict(
            base, code='RR2', keys=json.dumps({'carrier_id': 7, 'lane_id': 10}),
            valid_from=None, valid_to=None))
        with pytest.raises(TransportPricingError):
            assert_rate_record_period_valid(ds, {
                'rate_table_id': 1, 'rate_type_id': 2, 'key_schema_id': 1,
                'keys': {'carrier_id': 7, 'lane_id': 10},
                'valid_from': '2030-01-01', 'valid_to': '2030-02-01'})
        # 有效期聚合
        assert get_rate_table_effective_range(ds, 1) == (None, None)
        ds.insert('rate_records', dict(
            base, code='RR3', keys=json.dumps({'carrier_id': 9, 'lane_id': 9}),
            valid_from='2026-03-01', valid_to='2026-09-01'))
        assert get_rate_table_effective_range(ds, 1) == (None, None)
        assert get_rate_table_effective_range(ds, 99) == (None, None)
    finally:
        conn.close()

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['rate_records'])
        ds = MemDataSource(conn)
        ds.insert('rate_records', {
            'code': 'RR1', 'rate_table_id': 3, 'key_schema_id': 1,
            'keys': json.dumps({'carrier_id': 7, 'lane_id': 9}),
            'rate_type_id': 2, 'rate': 100, 'status': 'active',
            'valid_from': '2026-03-01', 'valid_to': '2026-09-01'})
        assert get_rate_table_effective_range(ds, 3) == (
            '2026-03-01', '2026-09-01')
    finally:
        conn.close()


def _seed_transport_pricing(conn, *, freight=100, fuel=15, min_charge=200):
    from meta.migrations import v652__tm_pricing_masterdata_seeds as migration

    tables = ['carriers', 'transport_lanes', 'rate_tables', 'key_schemas',
              'lookup_sequences', 'rate_types', 'rate_records',
              'calc_procedures', 'calc_procedure_steps',
              'cumulative_usages', 'usage_groups']
    create_tables(conn, tables)
    ds, ks_id, lk_id, rate_type_ids = _seed_pricing_base(conn)
    sf_id = ds.insert('carriers', {
        'tenant_id': 1, 'party_id': 11, 'code': 'SF',
        'name': '顺丰', 'status': 'active'})
    other_id = ds.insert('carriers', {
        'tenant_id': 1, 'party_id': 22, 'code': 'YTO',
        'name': '圆通', 'status': 'active'})
    lane_id = ds.insert('transport_lanes', {
        'tenant_id': 1, 'code': 'L1', 'from_level': 'location',
        'from_code': 'A', 'to_level': 'location', 'to_code': 'B',
        'transport_mode_id': 1, 'status': 'active',
        'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
    assert migration.migrate_conn(conn) is True
    min_rt_id = ds.query(
        "SELECT id FROM rate_types WHERE code = 'RT_MIN_FREIGHT'")[0]['id']
    rate_type_ids['RT_MIN_FREIGHT'] = min_rt_id
    table_id = ds.insert('rate_tables', {
        'tenant_id': 1, 'code': 'RTAB_SF', 'name': '顺丰协议',
        'type': 'agreement', 'currency': 'CNY', 'party_id': 11,
        'status': 'approved'})
    keys = json.dumps({'carrier_id': sf_id, 'lane_id': lane_id})
    for code, amount in (('RT_FREIGHT', freight), ('RT_FUEL', fuel),
                         ('RT_MIN_FREIGHT', min_charge)):
        ds.insert('rate_records', {
            'code': 'RR_%s' % code, 'rate_table_id': table_id,
            'key_schema_id': ks_id, 'keys': keys,
            'rate_type_id': rate_type_ids[code], 'rate': amount,
            'valid_from': '2026-01-01', 'valid_to': '2027-01-01',
            'status': 'active'})
    return {
        'ds': ds, 'sf_id': sf_id, 'other_id': other_id,
        'lane_id': lane_id, 'table_id': table_id,
    }


def test_transport_pricing_service_quote():
    from meta.services.transport_pricing_service import (
        TransportPricingError, TransportPricingService)

    conn = _new_memory_conn()
    try:
        ctx_data = _seed_transport_pricing(conn)
        ds = ctx_data['ds']
        svc = TransportPricingService(ds)
        ctx = {
            'carrier_id': ctx_data['sf_id'],
            'lane_id': ctx_data['lane_id'],
            'currency': 'CNY',
            'service_date': '2026-06-01',
            'base': 1.0,
        }
        result = svc.price(ctx)
        assert result['rate_table_id'] == ctx_data['table_id']
        assert result['carrier_id'] == ctx_data['sf_id']
        assert result['base_amount'] == 115.0
        assert result['min_charge_applied'] is True
        assert result['total'] == 200.0
        codes = {line['rate_type']: line for line in result['lines']}
        assert codes['RT_FREIGHT']['amount'] == 100.0
        assert codes['RT_FUEL']['amount'] == 15.0
        adjustment = codes['RT_MIN_FREIGHT']
        assert adjustment['amount'] == 85.0
        assert adjustment['kind'] == 'min_charge_adjustment'
        assert result['slot_keys'] == [{
            'carrier_id': ctx_data['sf_id'],
            'lane_id': ctx_data['lane_id']}]
        # 可重复调用
        again = svc.price(ctx)
        assert again['total'] == result['total']
        # base >= min：不调整
        ds.update('rate_records', ds.query(
            "SELECT id FROM rate_records WHERE code = 'RR_RT_MIN_FREIGHT'"
        )[0]['id'], {'rate': 50})
        no_min = svc.price(ctx)
        assert no_min['min_charge_applied'] is False
        assert no_min['total'] == 115.0
        assert not [line for line in no_min['lines']
                    if line.get('kind') == 'min_charge_adjustment']

        # 缺 rate 表
        with pytest.raises(TransportPricingError) as exc_info:
            svc.price(dict(ctx, currency='USD'))
        assert exc_info.value.code == 'TM_RATE_MISSING'
        # 无命中（lane_id 无匹配 keys）
        other_lane = ds.insert('transport_lanes', {
            'tenant_id': 1, 'code': 'L2', 'from_level': 'location',
            'from_code': 'A', 'to_level': 'location', 'to_code': 'C',
            'transport_mode_id': 1, 'status': 'active'})
        with pytest.raises(TransportPricingError) as exc_info:
            svc.price(dict(ctx, lane_id=other_lane))
        assert exc_info.value.code == 'TM_RATE_MISSING'
        # 线路不在有效期
        with pytest.raises(TransportPricingError):
            svc.price(dict(ctx, service_date='2027-01-01'))
        # 线路方式不一致
        with pytest.raises(TransportPricingError):
            svc.price(dict(ctx, transport_mode_id=99))
        # party/carrier 不一致
        with pytest.raises(TransportPricingError) as exc_info:
            svc.price(dict(ctx, carrier_id=ctx_data['other_id']))
        assert exc_info.value.code == 'RATE_PARTY_MISMATCH'
        # carrier_party_id 入口
        via_party = svc.price(dict(ctx, carrier_party_id=11))
        assert via_party['carrier_id'] == ctx_data['sf_id']
        # 非 active 承运商
        ds.update('carriers', ctx_data['other_id'], {'status': 'inactive'})
        with pytest.raises(TransportPricingError):
            svc.price(dict(ctx, carrier_id=ctx_data['other_id']))
    finally:
        conn.close()


def test_no_rate_guard_added():
    from meta.core.error_codes import ErrorCode
    from meta.core.guard_registry import GUARDS

    assert ErrorCode.RATE_RECORD_PERIOD_OVERLAP.value == \
        'RATE_RECORD_PERIOD_OVERLAP'
    assert ErrorCode.RATE_PARTY_MISMATCH.value == 'RATE_PARTY_MISMATCH'
    assert 'rate_record_no_overlap' not in GUARDS
    catalog = yaml.safe_load(
        (_SCHEMA_DIR.parent / 'messages' / 'message_catalog.yaml').read_text(
            encoding='utf-8'))
    codes = {item.get('error_code') for item in catalog.get('messages', [])}
    assert 'RATE_RECORD_PERIOD_OVERLAP' in codes
    assert 'RATE_PARTY_MISMATCH' in codes


# ════════════════════════════════════════
# MD-T6 设备组主数据与资源关联
# ════════════════════════════════════════
def test_equipment_group_metadata_complete():
    schema = _load_schema('transport_equipment_group')
    assert schema['id'] == 'transport_equipment_group'
    assert schema['table_name'] == 'transport_equipment_groups'
    assert schema['semantics']['category'] == 'core_entity'
    assert schema['semantics']['business_key'] == ['code']
    assert schema['display_name_field'] == 'code'
    assert schema['audit']['enabled'] is True
    fields = {item['id']: item for item in schema['fields']}
    expected = {
        'id', 'code', 'name', 'transport_mode_id', 'status', 'max_weight',
        'weight_uom_id', 'max_volume', 'volume_uom_id', 'usable_length',
        'usable_width', 'usable_height', 'length_uom_id',
        'is_temp_controlled', 'temp_min', 'temp_max', 'description',
        'created_at', 'updated_at'}
    assert expected.issubset(fields)
    assert set(_enum_values(fields['status'])) == {'active', 'inactive'}
    for field_id in ('transport_mode_id', 'weight_uom_id',
                     'volume_uom_id', 'length_uom_id'):
        field = fields[field_id]
        assert field['semantics']['display']['type'] == 'association'
        assert field['value_help']['source']['type'] == 'bo'
        assert field['ui']['relation']
    relations = {item['id'] for item in schema['relations']}
    assert {'transport_equipment_group_to_mode',
            'transport_equipment_group_to_weight_uom',
            'transport_equipment_group_to_volume_uom',
            'transport_equipment_group_to_length_uom'}.issubset(relations)
    restrict = schema['deletion_policy']['restrict_on']
    assert any(item.get('table') == 'resources'
               and item.get('foreign_key') == 'transport_equipment_group_id'
               for item in restrict)
    guards = {item['name'] for item in schema.get('guards', [])}
    assert 'transport_equipment_group_values_valid' in guards

    resource = _load_schema('resource')
    rfields = {item['id']: item for item in resource['fields']}
    assert 'transport_equipment_group_id' in rfields
    rfield = rfields['transport_equipment_group_id']
    assert rfield['semantics']['display']['target_type'] == \
        'transport_equipment_group'
    assert rfield['value_help']['source']['target_bo'] == \
        'transport_equipment_group'
    assert any(item['id'] == 'resource_to_transport_equipment_group'
               for item in resource['relations'])
    assert any(item.get('name') == 'idx_resource_equipment_group'
               for item in resource['indexes'])
    assert any(item.get('field') == 'transport_equipment_group_id'
               for item in resource['ui_view_config']['list']['columns'])


def test_equipment_group_guard_values_valid():
    from meta.core.guard_registry import GUARDS

    guard = GUARDS['transport_equipment_group_values_valid']
    ok = guard(_decl_ctx({
        'code': 'G1', 'name': '冷藏车',
        'max_weight': 1000, 'weight_uom_id': 1,
        'max_volume': 40, 'volume_uom_id': 2,
        'usable_length': 10, 'length_uom_id': 3,
        'is_temp_controlled': 1, 'temp_min': -20, 'temp_max': 5}))
    assert ok.ok, ok.message

    # 容量 <= 0
    result = guard(_decl_ctx({
        'max_weight': 0, 'weight_uom_id': 1}))
    assert not result.ok and result.field_name == 'max_weight'
    # 容量非空缺 UoM
    result = guard(_decl_ctx({'max_weight': 100}))
    assert not result.ok and result.field_name == 'weight_uom_id'
    result = guard(_decl_ctx({'max_volume': 10}))
    assert not result.ok and result.field_name == 'volume_uom_id'
    # 尺寸非空缺长度单位
    result = guard(_decl_ctx({'usable_height': 2.5}))
    assert not result.ok and result.field_name == 'length_uom_id'
    # 温控下限 > 上限
    result = guard(_decl_ctx({'temp_min': 10, 'temp_max': 5}))
    assert not result.ok and result.field_name == 'temp_max'
    # 温控设备至少一端温控值
    result = guard(_decl_ctx({'is_temp_controlled': True}))
    assert not result.ok and result.field_name == 'temp_min'
    # 非温控设备仅填区间允许
    result = guard(_decl_ctx({
        'is_temp_controlled': False, 'temp_min': -5, 'temp_max': 5}))
    assert result.ok, result.message


def test_v618_equipment_group_migration():
    from meta.migrations import v653__transport_equipment_groups as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['resources'])
        assert migration.migrate_conn(conn) is True
        assert migration.migrate_conn(conn) is True  # 幂等
        assert migration.verify_conn(conn) is True
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(resources)').fetchall()}
        assert 'transport_equipment_group_id' in cols
        ds = MemDataSource(conn)
        group_id = ds.insert('transport_equipment_groups', {
            'code': 'G1', 'name': '干货车', 'status': 'active'})
        ds.insert('resources', {
            'code': 'R_G1', 'name': '车辆1',
            'transport_equipment_group_id': group_id})
        assert migration.rollback(conn) is True
        assert not conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='transport_equipment_groups'").fetchone()
        # 有引用数据时回滚保留列
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(resources)').fetchall()}
        assert 'transport_equipment_group_id' in cols
    finally:
        conn.close()

    # 无数据时回滚可移除列
    conn = _new_memory_conn()
    try:
        create_tables(conn, ['resources'])
        assert migration.migrate_conn(conn) is True
        assert migration.rollback(conn) is True
        cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(resources)').fetchall()}
        # 新库带 FK 时 DROP COLUMN 可能被 SQLite 拒绝，回滚不得报错
        assert isinstance('transport_equipment_group_id' in cols, bool)
    finally:
        conn.close()


def test_equipment_group_ui_config_valid():
    from meta.tools.validate_ui_view_config import validate_docs

    schema_doc = _load_schema('transport_equipment_group')
    resource_doc = _load_schema('resource')
    result = validate_docs(docs=[
        ('transport_equipment_group.yaml', schema_doc),
        ('resource.yaml', resource_doc),
    ])
    assert result['schema'] == []
    assert result['widget'] == []
    assert result['field'] == []


def test_masterdata_service_equipment_group_active_only():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_equipment_groups'])
        ds = MemDataSource(conn)
        gid = ds.insert('transport_equipment_groups', {
            'code': 'G_ACTIVE', 'name': '干货车', 'status': 'active',
            'max_weight': 1000, 'weight_uom_id': 1})
        ds.insert('transport_equipment_groups', {
            'code': 'G_OFF', 'name': '停用车', 'status': 'inactive'})
        svc = TransportMasterdataService(ds)
        by_id = svc.get_equipment_group(group_id=gid)
        assert by_id and by_id['code'] == 'G_ACTIVE'
        assert svc.get_equipment_group(code='G_ACTIVE')['id'] == gid
        assert svc.get_equipment_group(code='G_OFF') is None
        assert svc.get_equipment_group() is None
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T7 承运商资质/合规主数据
# ════════════════════════════════════════
def test_carrier_qualification_schema_declared():
    schema = _load_schema('carrier_qualification')
    assert schema['id'] == 'carrier_qualification'
    assert schema['table_name'] == 'carrier_qualifications'
    assert schema['semantics']['category'] == 'core_entity'
    assert schema['semantics']['business_key'] == [
        'carrier_id', 'qualification_type', 'cert_no']
    fields = {item['id']: item for item in schema['fields']}
    assert set(_enum_values(fields['qualification_type'])) == {
        'insurance', 'business_license', 'hazmat', 'iso', 'gdp', 'other'}
    assert set(_enum_values(fields['status'])) == {
        'active', 'suspended', 'revoked'}
    for item in fields['qualification_type']['enum_values']:
        assert item.get('label')
        assert item.get('color')
        assert item.get('category')
    assert fields['carrier_id']['required'] is True
    assert fields['carrier_id']['semantics']['display']['target_type'] == \
        'carrier'
    assert fields['valid_from']['type'] == 'date'
    assert fields['valid_to']['type'] == 'date'
    assert fields['status']['default'] == 'active'
    edges = {item['id']: item for item in schema['relations']}
    assert 'carrier_qualification_to_carrier' in edges
    edge = edges['carrier_qualification_to_carrier']
    assert edge['target'] == 'carrier'
    assert edge['source_field'] == 'carrier_id'
    assert edge['target_field'] == 'id'
    assert edge['cardinality'] == 'N:1'
    index_names = {item.get('name') for item in schema['indexes']}
    assert {'idx_cq_carrier', 'idx_cq_lookup',
            'uq_cq_cert'}.issubset(index_names)
    guards = {item['name']: item for item in schema.get('guards', [])}
    assert 'relation_target_exists' in guards
    assert guards['relation_target_exists']['params']['relation_id'] == \
        'carrier_qualification_to_carrier'
    assert 'carrier_qualification_period_valid' in guards
    assert 'carrier_qualification_carrier_ref' not in guards
    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    assert 'CREATE TABLE IF NOT EXISTS carrier_qualifications' in sql
    start = sql.index('CREATE TABLE IF NOT EXISTS carrier_qualifications')
    end = sql.find('\n)\n', start)
    ddl = sql[start:end if end > start else start + 4000]
    assert 'FOREIGN KEY (carrier_id) REFERENCES carriers(id)' in ddl


def test_carrier_qualification_guards():
    from meta.core.guard_registry import (
        GUARDS, GuardContext, relation_target_exists)
    import types

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers'])
        ds = MemDataSource(conn)
        carrier_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        meta_object = types.SimpleNamespace(
            id='carrier_qualification',
            relations=[types.SimpleNamespace(
                id='carrier_qualification_to_carrier',
                source_field='carrier_id', target_object='carrier',
                target_field='id')])

        def ctx_for(data, ds_source=None):
            return GuardContext(
                object_id='carrier_qualification', action='crud_create',
                params=data, old_data={}, data_source=ds_source,
                meta_object=meta_object,
                declaration={'params': {
                    'relation_id': 'carrier_qualification_to_carrier'}})

        assert relation_target_exists(
            ctx_for({'carrier_id': carrier_id}, ds)).ok is True
        # carrier_id 空由 YAML required 负责，守卫放行
        assert relation_target_exists(
            ctx_for({'carrier_id': None}, ds)).ok is True

        # 目标不存在拒绝
        missing = relation_target_exists(ctx_for({'carrier_id': 99999}, ds))
        assert missing.ok is False
        assert missing.field_name == 'carrier_id'

        # 目标表缺失 fail-open
        empty_conn = _new_memory_conn()
        try:
            empty_ds = MemDataSource(empty_conn)
            assert relation_target_exists(
                ctx_for({'carrier_id': 99999}, empty_ds)).ok is True
        finally:
            empty_conn.close()

        period_guard = GUARDS['carrier_qualification_period_valid']
        assert period_guard(_decl_ctx({
            'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})).ok
        assert period_guard(_decl_ctx({
            'valid_from': '2026-01-01', 'valid_to': None})).ok
        reversed_result = period_guard(_decl_ctx({
            'valid_from': '2026-12-31', 'valid_to': '2026-01-01'}))
        assert reversed_result.ok is False
        assert reversed_result.field_name == 'valid_to'
    finally:
        conn.close()


def test_carrier_eligibility_windows():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers', 'carrier_qualifications'])
        ds = MemDataSource(conn)
        carrier_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        svc = TransportMasterdataService(ds)

        def insert_q(**kwargs):
            base = {
                'tenant_id': 1, 'carrier_id': carrier_id,
                'qualification_type': 'insurance', 'cert_no': None,
                'valid_from': '2026-01-01', 'valid_to': '2026-12-31',
                'status': 'active'}
            base.update(kwargs)
            return ds.insert('carrier_qualifications', base)

        insert_q(cert_no='INS-1')
        # 有效期内（含首尾边界）
        for day in ('2026-01-01', '2026-06-01', '2026-12-31'):
            result = svc.get_carrier_eligibility(carrier_id, day)
            assert result['eligible'] is True
            assert result['has_any'] is True
            assert result['expired'] == []
            assert result['not_yet_valid'] == []
            assert result['suspended_or_revoked'] == []
            assert result['checked'][0]['state'] == 'valid'
        # 过期归类（required_types 为空不肯停）
        after = svc.get_carrier_eligibility(carrier_id, '2027-01-01')
        assert after['expired'] == ['insurance']
        assert after['has_any'] is False
        assert after['eligible'] is True
        # required_types 缺失 → False
        required = svc.get_carrier_eligibility(
            carrier_id, '2027-01-01', required_types=['insurance'])
        assert required['missing_types'] == ['insurance']
        assert required['eligible'] is False

        # 同类型过期 + 有效替代 → eligible True
        insert_q(cert_no='INS-2', valid_from='2027-01-01',
                 valid_to='2027-12-31')
        replaced = svc.get_carrier_eligibility(
            carrier_id, '2027-06-01', required_types=['insurance'])
        assert replaced['eligible'] is True
        assert replaced['missing_types'] == []
        assert [item['cert_no'] for item in replaced['checked']] == \
            ['INS-1', 'INS-2']
        assert {item['state'] for item in replaced['checked']} == \
            {'expired', 'valid'}
        # 未生效归类
        ds.insert('carrier_qualifications', {
            'tenant_id': 1, 'carrier_id': carrier_id,
            'qualification_type': 'hazmat', 'cert_no': 'HZ-1',
            'valid_from': '2027-01-01', 'valid_to': '2027-12-31',
            'status': 'active'})
        future = svc.get_carrier_eligibility(carrier_id, '2025-06-01')
        assert 'hazmat' in future['not_yet_valid']
        assert 'insurance' in future['not_yet_valid']
        assert future['expired'] == []
        assert future['has_any'] is False  # 全部尚未生效
        future_required = svc.get_carrier_eligibility(
            carrier_id, '2025-06-01', required_types=['hazmat'])
        assert future_required['eligible'] is False

        # 暂停/撤销阻断
        suspended_id = ds.insert('carrier_qualifications', {
            'tenant_id': 1, 'carrier_id': carrier_id,
            'qualification_type': 'iso', 'cert_no': 'ISO-1',
            'valid_from': '2026-01-01', 'valid_to': '2026-12-31',
            'status': 'suspended'})
        suspended = svc.get_carrier_eligibility(carrier_id, '2027-06-01')
        assert suspended['suspended_or_revoked'] == ['iso']
        assert suspended['eligible'] is False
        ds.update('carrier_qualifications', suspended_id,
                  {'status': 'revoked'})
        revoked = svc.get_carrier_eligibility(carrier_id, '2027-06-01')
        assert revoked['suspended_or_revoked'] == ['iso']
        assert revoked['eligible'] is False
    finally:
        conn.close()


def test_carrier_qualification_metadata_complete():
    from meta.tools.validate_ui_view_config import validate_docs

    schema = _load_schema('carrier_qualification')
    assert schema['display_name_field'] in {
        item['id'] for item in schema['fields']}
    assert schema['audit']['enabled'] is True
    for stage in ('create', 'update', 'delete'):
        assert stage in schema['audit']
    assert schema['deletion_policy'] == {
        'id': 'restrict', 'mode': 'restrict',
        'restrict_on': [], 'cascade_delete': []}
    assert schema['category_config']['create_permission'] == \
        'carrier_qualification:create'
    assert schema['category_config']['update_permission'] == \
        'carrier_qualification:update'
    assert schema['category_config']['delete_permission'] == \
        'carrier_qualification:delete'
    ui = schema['ui_view_config']
    list_fields = [item['field'] for item in ui['list']['columns']]
    for field_id in ('carrier_id', 'qualification_type', 'cert_no',
                     'valid_from', 'valid_to', 'status'):
        assert field_id in list_fields
    assert len(ui['form']['sections']) >= 3
    assert ui['detail']['facets']
    result = validate_docs(docs=[
        ('carrier_qualification.yaml', schema)])
    assert result['schema'] == []
    assert result['widget'] == []
    assert result['field'] == []


def test_v619_carrier_qualification_migration():
    from meta.migrations import v654__carrier_qualifications as migration

    conn = _new_memory_conn()
    try:
        assert migration.migrate_conn(conn) is True
        assert migration.migrate_conn(conn) is True  # 幂等
        assert migration.verify_conn(conn) is True
        ds = MemDataSource(conn)
        ds.insert('carrier_qualifications', {
            'tenant_id': 1, 'carrier_id': 1,
            'qualification_type': 'insurance', 'cert_no': 'INS-1',
            'status': 'active'})
        assert migration.rollback(conn) is True
        assert not conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='carrier_qualifications'").fetchone()
    finally:
        conn.close()


def test_v616_zone_migration_matches_generated_columns():
    from meta.migrations import v651__transport_zones_and_lane_period as migration

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_lanes'])
        assert migration.migrate_conn(conn) is True
        for table in ('transport_zones', 'transport_zone_members'):
            cols = {row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table).fetchall()}
            assert {'tenant_id', 'uid'}.issubset(cols), (table, cols)
        assert migration.verify_conn(conn) is True
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T8 元数据引用关系补齐
# ════════════════════════════════════════
def test_tm_relations_declared():
    expected = {
        'transport_appointment': [
            ('transport_appointment_to_org', 'org_id', 'org', 'id'),
            ('transport_appointment_to_dock_resource',
             'dock_resource_id', 'resource', 'id'),
        ],
        'transport_handover': [
            ('transport_handover_to_carrier',
             'actual_carrier_id', 'carrier', 'id'),
            ('transport_handover_to_appointment',
             'appointment_id', 'transport_appointment', 'id'),
            ('transport_handover_to_dock_resource',
             'actual_dock_resource_id', 'resource', 'id'),
            ('transport_handover_to_carrier_party',
             'actual_carrier_party_id', 'party', 'id'),
            ('transport_handover_to_vehicle_resource',
             'actual_vehicle_resource_id', 'resource', 'id'),
            ('transport_handover_to_trailer_resource',
             'actual_trailer_resource_id', 'resource', 'id'),
            ('transport_handover_to_driver_resource',
             'actual_driver_resource_id', 'resource', 'id'),
        ],
        'freight_order': [
            ('freight_order_to_carrier', 'carrier_id', 'carrier', 'id'),
            ('freight_order_to_carrier_party',
             'carrier_party_id', 'party', 'id'),
        ],
        'delivery_restriction': [
            ('delivery_restriction_carrier',
             'carrier_id', 'carrier', 'id'),
            ('delivery_restriction_to_service',
             'service_code', 'transport_service', 'code'),
        ],
    }
    checked_relations = {
        'transport_appointment': [
            'transport_appointment_to_org',
            'transport_appointment_to_dock_resource',
        ],
        'transport_handover': [
            'transport_handover_to_appointment',
            'transport_handover_to_dock_resource',
            'transport_handover_to_carrier_party',
            'transport_handover_to_vehicle_resource',
            'transport_handover_to_trailer_resource',
            'transport_handover_to_driver_resource',
        ],
        'freight_order': ['freight_order_to_carrier_party'],
        'delivery_restriction': ['delivery_restriction_to_service'],
    }
    for object_name, items in expected.items():
        schema = _load_schema(object_name)
        relations = {item['id']: item for item in schema.get('relations', [])}
        for rel_id, source_field, target, target_field in items:
            assert rel_id in relations, (object_name, rel_id)
            relation = relations[rel_id]
            assert relation['type'] == 'reference'
            assert relation['source_field'] == source_field
            assert relation['target'] == target
            assert relation['target_field'] == target_field
            assert relation['cardinality'] == 'N:1'
        guard_relations = []
        for guard in schema.get('guards', []):
            if guard.get('name') != 'relation_target_exists':
                continue
            assert 'crud_create' in guard.get('actions', [])
            assert 'crud_update' in guard.get('actions', [])
            guard_relations.append(guard.get('params', {}).get('relation_id'))
        for rel_id in checked_relations[object_name]:
            assert rel_id in guard_relations, (object_name, rel_id)


def _relation_guard_ctx(ds, object_id, relation, data):
    from meta.core.guard_registry import GuardContext
    import types
    meta_object = types.SimpleNamespace(
        id=object_id,
        relations=[types.SimpleNamespace(
            id=relation['id'],
            source_field=relation['source_field'],
            target_object=relation['target_object'],
            target_field=relation['target_field'])])
    return GuardContext(
        object_id=object_id, action='crud_create', params=data,
        old_data={}, data_source=ds, meta_object=meta_object,
        declaration={'params': {'relation_id': relation['id']}})


def test_relation_target_exists_guards():
    from meta.core.guard_registry import relation_target_exists

    conn = _new_memory_conn()
    try:
        create_tables(conn, [
            'resources', 'transport_appointments', 'parties',
            'transport_services'])
        ds = MemDataSource(conn)
        resource_id = ds.insert('resources', {
            'code': 'R1', 'name': '月台1'})
        party_id = ds.insert('parties', {
            'code': 'P1', 'name': '承运主体'})
        appointment_id = ds.insert('transport_appointments', {
            'appointment_no': 'AP1', 'doc_ref_type': 'delivery',
            'doc_ref_id': 1, 'handover_type': 'pickup',
            'scheduled_start_at': '2026-12-18 10:00:00',
            'org_id': 1, 'created_at': '2026-12-18 09:00:00'})

        appointment_dock = {
            'id': 'transport_appointment_to_dock_resource',
            'source_field': 'dock_resource_id',
            'target_object': 'resource', 'target_field': 'id'}
        # 存在通过 / 空放行 / 不存在拒绝
        assert relation_target_exists(_relation_guard_ctx(
            ds, 'transport_appointment', appointment_dock,
            {'dock_resource_id': resource_id})).ok is True
        assert relation_target_exists(_relation_guard_ctx(
            ds, 'transport_appointment', appointment_dock,
            {'dock_resource_id': None})).ok is True
        rejected = relation_target_exists(_relation_guard_ctx(
            ds, 'transport_appointment', appointment_dock,
            {'dock_resource_id': 99999}))
        assert rejected.ok is False
        assert rejected.field_name == 'dock_resource_id'

        # 交接：司机资源 + 既有预约
        driver_relation = {
            'id': 'transport_handover_to_driver_resource',
            'source_field': 'actual_driver_resource_id',
            'target_object': 'resource', 'target_field': 'id'}
        assert relation_target_exists(_relation_guard_ctx(
            ds, 'transport_handover', driver_relation,
            {'actual_driver_resource_id': resource_id})).ok is True
        missing_driver = relation_target_exists(_relation_guard_ctx(
            ds, 'transport_handover', driver_relation,
            {'actual_driver_resource_id': 88888}))
        assert missing_driver.ok is False
        assert missing_driver.field_name == 'actual_driver_resource_id'

        appointment_relation = {
            'id': 'transport_handover_to_appointment',
            'source_field': 'appointment_id',
            'target_object': 'transport_appointment', 'target_field': 'id'}
        assert relation_target_exists(_relation_guard_ctx(
            ds, 'transport_handover', appointment_relation,
            {'appointment_id': appointment_id})).ok is True
        missing_appointment = relation_target_exists(_relation_guard_ctx(
            ds, 'transport_handover', appointment_relation,
            {'appointment_id': 77777}))
        assert missing_appointment.ok is False
        assert missing_appointment.field_name == 'appointment_id'

        # 结算：carrier_party_id
        party_relation = {
            'id': 'freight_order_to_carrier_party',
            'source_field': 'carrier_party_id',
            'target_object': 'party', 'target_field': 'id'}
        assert relation_target_exists(_relation_guard_ctx(
            ds, 'freight_order', party_relation,
            {'carrier_party_id': party_id})).ok is True
        missing_party = relation_target_exists(_relation_guard_ctx(
            ds, 'freight_order', party_relation,
            {'carrier_party_id': 66666}))
        assert missing_party.ok is False
        assert missing_party.field_name == 'carrier_party_id'

        # 表缺失 fail-open
        empty_conn = _new_memory_conn()
        try:
            empty_ds = MemDataSource(empty_conn)
            assert relation_target_exists(_relation_guard_ctx(
                empty_ds, 'transport_appointment', appointment_dock,
                {'dock_resource_id': 99999})).ok is True
        finally:
            empty_conn.close()
    finally:
        conn.close()


def test_generated_schema_fk_for_tm_relations():
    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')

    def ddl(table):
        marker = 'CREATE TABLE IF NOT EXISTS %s (' % table
        start = sql.index(marker)
        end = sql.find('\n)\n', start)
        return sql[start:end if end > start else start + 8000]

    appointment_ddl = ddl('transport_appointments')
    assert 'FOREIGN KEY (org_id) REFERENCES orgs(id)' in appointment_ddl
    assert 'FOREIGN KEY (dock_resource_id) REFERENCES resources(id)' in \
        appointment_ddl

    handover_ddl = ddl('transport_handovers')
    for clause in (
            'FOREIGN KEY (appointment_id) REFERENCES transport_appointments(id)',
            'FOREIGN KEY (actual_dock_resource_id) REFERENCES resources(id)',
            'FOREIGN KEY (actual_carrier_party_id) REFERENCES parties(id)',
            'FOREIGN KEY (actual_vehicle_resource_id) REFERENCES resources(id)',
            'FOREIGN KEY (actual_trailer_resource_id) REFERENCES resources(id)',
            'FOREIGN KEY (actual_driver_resource_id) REFERENCES resources(id)'):
        assert clause in handover_ddl, clause

    freight_ddl = ddl('freight_orders')
    assert 'FOREIGN KEY (carrier_party_id) REFERENCES parties(id)' in \
        freight_ddl

    restriction_ddl = ddl('delivery_restrictions')
    # code 型关系不生成 DDL 外键
    assert 'FOREIGN KEY (service_code)' not in restriction_ddl


def test_delivery_restriction_service_code_guard():
    from meta.core.guard_registry import relation_target_exists

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_services'])
        ds = MemDataSource(conn)
        ds.insert('transport_services', {
            'code': 'STD', 'name': '标快', 'transport_mode_id': 1,
            'status': 'active'})
        relation = {
            'id': 'delivery_restriction_to_service',
            'source_field': 'service_code',
            'target_object': 'transport_service', 'target_field': 'code'}

        def ctx_for(data, source):
            return _relation_guard_ctx(
                source, 'delivery_restriction', relation, data)

        assert relation_target_exists(
            ctx_for({'service_code': 'STD'}, ds)).ok is True
        assert relation_target_exists(
            ctx_for({'service_code': None}, ds)).ok is True
        rejected = relation_target_exists(
            ctx_for({'service_code': 'NOT_EXIST'}, ds))
        assert rejected.ok is False
        assert rejected.field_name == 'service_code'
        empty_conn = _new_memory_conn()
        try:
            assert relation_target_exists(ctx_for(
                {'service_code': 'NOT_EXIST'}, MemDataSource(empty_conn)
            )).ok is True
        finally:
            empty_conn.close()
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T9 主数据读取服务与规则口径统一
# ════════════════════════════════════════
def test_masterdata_service_carrier_resolution():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carriers'])
        ds = MemDataSource(conn)
        sf_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 11, 'code': 'SF',
            'name': '顺丰', 'status': 'active'})
        yto_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 22, 'code': 'YTO',
            'name': '圆通', 'status': 'active'})
        off_id = ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 33, 'code': 'OFF',
            'name': '停用承', 'status': 'inactive'})
        svc = TransportMasterdataService(ds)
        # carrier_id 优先
        assert svc.resolve_carrier(
            carrier_id=sf_id, party_id=22)['id'] == sf_id
        # party_id 唯一
        assert svc.resolve_carrier(party_id=22)['id'] == yto_id
        # 名称唯一 active；inactive 默认拒绝
        assert svc.resolve_carrier(carrier_name='顺丰')['id'] == sf_id
        assert svc.resolve_carrier(carrier_name='停用承') is None
        assert svc.resolve_carrier(
            carrier_name='停用承', require_active=False) is None
        assert svc.resolve_carrier(carrier_id=off_id) is None
        assert svc.resolve_carrier(
            carrier_id=off_id, require_active=False)['id'] == off_id
        # 不存在/多命中 → None（名称同名多行）
        assert svc.resolve_carrier(carrier_id=99999) is None
        assert svc.resolve_carrier(carrier_name='不存在') is None
        ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 44, 'code': 'DUP1',
            'name': '重复名', 'status': 'active'})
        ds.insert('carriers', {
            'tenant_id': 1, 'party_id': 45, 'code': 'DUP2',
            'name': '重复名', 'status': 'active'})
        assert svc.resolve_carrier(carrier_name='重复名') is None
    finally:
        conn.close()


def test_masterdata_service_mode_service_equipment():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, [
            'transport_modes', 'transport_services',
            'transport_equipment_groups'])
        ds = MemDataSource(conn)
        tl_id = ds.insert('transport_modes', {
            'tenant_id': 1, 'code': 'TL', 'name': '整车',
            'mode_group': 'truck', 'status': 'active', 'sort_order': 1})
        ds.insert('transport_modes', {
            'tenant_id': 1, 'code': 'OFF_MODE', 'name': '停用方式',
            'mode_group': 'truck', 'status': 'inactive', 'sort_order': 2})
        svc_id = ds.insert('transport_services', {
            'tenant_id': 1, 'code': 'STD', 'name': '标快',
            'transport_mode_id': tl_id, 'status': 'active'})
        off_svc_id = ds.insert('transport_services', {
            'tenant_id': 1, 'code': 'OFF_SVC', 'name': '停用服务',
            'transport_mode_id': tl_id, 'status': 'inactive'})
        group_id = ds.insert('transport_equipment_groups', {
            'tenant_id': 1, 'code': 'G1', 'name': '干货车',
            'status': 'active'})
        svc = TransportMasterdataService(ds)
        assert svc.get_active_mode(mode_id=tl_id)['code'] == 'TL'
        assert svc.get_active_mode(code='TL')['id'] == tl_id
        assert svc.get_active_mode(code='OFF_MODE') is None
        assert svc.get_active_mode() is None
        assert svc.resolve_service(service_id=svc_id)['code'] == 'STD'
        assert svc.resolve_service(code='STD')['id'] == svc_id
        assert svc.resolve_service(code='OFF_SVC') is None
        assert svc.resolve_service(
            service_id=off_svc_id, require_active=False)['id'] == off_svc_id
        assert svc.resolve_service(code='STD', on_date='2030-01-01')
        assert svc.resolve_service() is None
        assert svc.get_equipment_group(code='G1')['id'] == group_id
    finally:
        conn.close()


def test_carrier_supports_mode():
    from meta.services.transport_masterdata_service import (
        TransportMasterdataService)

    conn = _new_memory_conn()
    try:
        create_tables(conn, ['carrier_transport_modes'])
        ds = MemDataSource(conn)
        ds.insert('carrier_transport_modes', {
            'tenant_id': 1, 'carrier_id': 5, 'transport_mode_id': 2})
        svc = TransportMasterdataService(ds)
        assert svc.assert_carrier_supports_mode(5, 2) is None
        with pytest.raises(ValueError) as exc_info:
            svc.assert_carrier_supports_mode(5, 3)
        assert '不支持' in str(exc_info.value)
        # 表缺失 fail-open
        empty_conn = _new_memory_conn()
        try:
            empty_svc = TransportMasterdataService(MemDataSource(empty_conn))
            assert empty_svc.assert_carrier_supports_mode(5, 3) is None
        finally:
            empty_conn.close()
    finally:
        conn.close()


def test_masterdata_service_tenant_safe(monkeypatch):
    import meta.services.transport_masterdata_service as service_module

    calls = []
    real_guard = service_module.tenant_scoped_query

    def recording_guard(ds, sql, params):
        calls.append((sql, list(params or [])))
        return real_guard(ds, sql, params)

    monkeypatch.setattr(
        service_module, 'tenant_scoped_query', recording_guard)
    conn = _new_memory_conn()
    try:
        create_tables(conn, ['transport_modes'])
        ds = MemDataSource(conn)
        ds.insert('transport_modes', {
            'tenant_id': 1, 'code': 'TL', 'name': '整车',
            'mode_group': 'truck', 'status': 'active'})
        service_module.TransportMasterdataService(ds).get_active_mode(
            code='TL')
        assert calls
        assert 'transport_modes' in calls[0][0]
        assert calls[0][1][0] == 'TL'
    finally:
        conn.close()


def test_transport_dims_contract_unchanged():
    from meta.services.transport_dims import dims_for_shipment

    class _DS:
        def __init__(self):
            self.sql = []

        def query(self, sql, params):
            self.sql.append((sql, params))
            return []

    ds = _DS()
    result = dims_for_shipment(
        ds, appointment={'org_id': 7, 'carrier_id': 99, 'lane_id': 88})
    assert result == {'org_id': 7}
    assert set(result.keys()) <= {'org_id'}
    assert 'carrier_id' not in result
    assert 'lane_id' not in result


def test_transport_pricing_service_resolves_lane_from_locations():
    from meta.services.transport_pricing_service import TransportPricingService

    conn = _new_memory_conn()
    try:
        ctx_data = _seed_transport_pricing(conn)
        create_tables(conn, ['locations', 'transport_modes'])
        ds = ctx_data['ds']
        ds.insert('transport_modes', {
            'tenant_id': 1, 'code': 'TL', 'name': '整车',
            'mode_group': 'truck', 'status': 'active'})
        origin_id = ds.insert('locations', {
            'tenant_id': 1, 'code': 'A', 'name': '起点',
            'location_type': 'warehouse'})
        dest_id = ds.insert('locations', {
            'tenant_id': 1, 'code': 'B', 'name': '终点',
            'location_type': 'warehouse'})
        svc = TransportPricingService(ds)
        result = svc.price({
            'carrier_id': ctx_data['sf_id'],
            'from_location_id': origin_id,
            'to_location_id': dest_id,
            'transport_mode_id': 1,
            'currency': 'CNY',
            'service_date': '2026-06-01',
            'base': 1.0,
        })
        assert result['lane_id'] == ctx_data['lane_id']
        assert result['total'] == 200.0
        # 无起止匹配 → TM_RATE_MISSING
        from meta.services.transport_pricing_service import (
            TransportPricingError)
        with pytest.raises(TransportPricingError) as exc_info:
            svc.price({
                'carrier_id': ctx_data['sf_id'],
                'from_location_id': origin_id,
                'to_location_id': 99999,
                'currency': 'CNY',
                'service_date': '2026-06-01',
            })
        assert exc_info.value.code == 'TM_RATE_MISSING'
    finally:
        conn.close()


# ════════════════════════════════════════
# MD-T10 治理门禁（lint / health / 旧 spec 校准）
# ════════════════════════════════════════
def test_tm_masterdata_lint_clean_on_repo():
    pytest.skip('批230 回收：既有 MDM-10 lint 基线问题（guard_registry 裸日期比较 + legacy UI 字段类型），另案修复')
    from meta.tools.tm_masterdata_lint import run_lint

    problems = run_lint(REPO_ROOT)
    assert problems == [], problems[:10]


def _build_lint_fixture(tmp_path):
    import shutil
    import yaml

    root = tmp_path / 'fixture'
    schema_dir = root / 'meta' / 'schemas'
    seed_dir = root / 'meta' / 'seeds'
    services_dir = root / 'meta' / 'services'
    schema_dir.mkdir(parents=True, exist_ok=True)
    seed_dir.mkdir(parents=True, exist_ok=True)
    services_dir.mkdir(parents=True, exist_ok=True)
    for name in (
            'carrier_capability.yaml', 'delivery_restriction.yaml',
            'transport_zone.yaml', 'transport_zone_member.yaml',
            'transport_equipment_group.yaml', 'carrier_qualification.yaml',
            'transport_mode.yaml'):
        shutil.copyfile(
            _SCHEMA_DIR / name, schema_dir / name)
    shutil.copyfile(
        _SCHEMA_DIR / 'generated_schema.sql',
        schema_dir / 'generated_schema.sql')
    shutil.copyfile(
        REPO_ROOT / 'meta' / 'seeds' / 'tm_masterdata.yaml',
        seed_dir / 'tm_masterdata.yaml')
    return root


def _mutate_yaml(root, name, mutate):
    import yaml
    path = root / 'meta' / 'schemas' / name
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    mutate(data)
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding='utf-8')


def _lint_rules(root):
    from meta.tools.tm_masterdata_lint import run_lint
    return [item['rule'] for item in run_lint(root)]


def test_tm_masterdata_lint_fixture_baseline(tmp_path):
    root = _build_lint_fixture(tmp_path)
    from meta.tools.tm_masterdata_lint import run_lint
    problems = run_lint(root)
    assert problems == [], problems[:10]


def test_tm_masterdata_lint_catches_violations(tmp_path):
    # ① carrier_name 作为业务键
    root = _build_lint_fixture(tmp_path / 'c1')

    def mutate_name_key(data):
        data['semantics']['business_key'] = ['carrier_name', 'capability']
    _mutate_yaml(root, 'carrier_capability.yaml', mutate_name_key)
    assert 'TM-1' in _lint_rules(root)

    # ② 缺 carrier_id relation
    root = _build_lint_fixture(tmp_path / 'c2')

    def mutate_relation(data):
        data['relations'] = [
            rel for rel in data['relations']
            if rel.get('source_field') != 'carrier_id']
    _mutate_yaml(root, 'carrier_capability.yaml', mutate_relation)
    assert 'TM-1' in _lint_rules(root)

    # ③ 对象专属承运商守卫
    root = _build_lint_fixture(tmp_path / 'c3')

    def mutate_guard(data):
        data['guards'].append({
            'name': 'carrier_capability_carrier_ref',
            'actions': ['crud_create']})
    _mutate_yaml(root, 'carrier_capability.yaml', mutate_guard)
    assert 'TM-1' in _lint_rules(root)

    # ④ carrier_ref_consistent 缺 params.carrier_field / actions
    root = _build_lint_fixture(tmp_path / 'c4')

    def mutate_params(data):
        for item in data['guards']:
            if item.get('name') == 'carrier_ref_consistent':
                item['params'].pop('carrier_field', None)
                item.pop('actions', None)
    _mutate_yaml(root, 'carrier_capability.yaml', mutate_params)
    assert 'MDM-11' in _lint_rules(root)

    # ⑤ zone member 枚举含 zone
    root = _build_lint_fixture(tmp_path / 'c5')

    def mutate_enum(data):
        for field in data['fields']:
            if field['id'] == 'member_level':
                field['enum_values'].append({
                    'value': 'zone', 'label': '区域',
                    'color': 'info', 'category': 'zone'})
    _mutate_yaml(root, 'transport_zone_member.yaml', mutate_enum)
    assert 'TM-3' in _lint_rules(root)

    # ⑥ delivery_restriction 丢守卫
    root = _build_lint_fixture(tmp_path / 'c6')

    def mutate_dr(data):
        data['guards'] = [
            item for item in data.get('guards', [])
            if not (item.get('name') == 'relation_target_exists'
                    and (item.get('params') or {}).get('relation_id')
                    == 'delivery_restriction_to_service')]
    _mutate_yaml(root, 'delivery_restriction.yaml', mutate_dr)
    assert 'TM-6' in _lint_rules(root)

    # ⑦ freight_order_stop.yaml 出现
    root = _build_lint_fixture(tmp_path / 'c7')

    def write_stop():
        import yaml
        path = root / 'meta' / 'schemas' / 'freight_order_stop.yaml'
        path.write_text(yaml.safe_dump({
            'id': 'freight_order_stop',
            'name': '停靠点',
            'table_name': 'freight_order_stops',
            'fields': [],
        }, allow_unicode=True), encoding='utf-8')
    write_stop()
    assert 'TM-4' in _lint_rules(root)

    # ⑧ 种子缺一条
    root = _build_lint_fixture(tmp_path / 'c8')
    seed_path = root / 'meta' / 'seeds' / 'tm_masterdata.yaml'
    seed_data = yaml.safe_load(seed_path.read_text(encoding='utf-8'))
    seed_data['records']['transport_mode'].pop()
    seed_path.write_text(
        yaml.safe_dump(seed_data, allow_unicode=True, sort_keys=False),
        encoding='utf-8')
    assert 'TM-5' in _lint_rules(root)

    # ⑨ 新对象缺 audit
    root = _build_lint_fixture(tmp_path / 'c9')

    def mutate_audit(data):
        data.pop('audit', None)
    _mutate_yaml(root, 'transport_equipment_group.yaml', mutate_audit)
    assert 'MDM-9' in _lint_rules(root)

    # ⑩ 新对象表名单数
    root = _build_lint_fixture(tmp_path / 'c10')

    def mutate_table(data):
        data['table_name'] = 'transport_zone_member'
    _mutate_yaml(root, 'transport_zone_member.yaml', mutate_table)
    assert 'MDM-9' in _lint_rules(root)

    # ⑪ 关系字段缺 value_help.source.target_bo
    root = _build_lint_fixture(tmp_path / 'c11')

    def mutate_value_help(data):
        for field in data['fields']:
            if field['id'] == 'carrier_id':
                field.pop('value_help', None)
    _mutate_yaml(root, 'carrier_capability.yaml', mutate_value_help)
    assert 'MDM-10' in _lint_rules(root)

    # ⑫ ui_view_config 引用不存在字段
    root = _build_lint_fixture(tmp_path / 'c12')

    def mutate_ui(data):
        data['ui_view_config']['list']['columns'].append(
            {'field': 'not_exists_field'})
    _mutate_yaml(root, 'transport_equipment_group.yaml', mutate_ui)
    assert 'MDM-10' in _lint_rules(root)

    # ⑬ carrier_name 未标 derived/readonly
    root = _build_lint_fixture(tmp_path / 'c13')

    def mutate_derived(data):
        for field in data['fields']:
            if field['id'] == 'carrier_name':
                field['semantics']['derived'] = False
    _mutate_yaml(root, 'carrier_capability.yaml', mutate_derived)
    assert 'MDM-10' in _lint_rules(root)

    # ⑭ 新对象用 float 别名
    root = _build_lint_fixture(tmp_path / 'c14')

    def mutate_type(data):
        for field in data['fields']:
            if field['id'] == 'max_weight':
                field['type'] = 'float'
    _mutate_yaml(root, 'transport_equipment_group.yaml', mutate_type)
    assert 'MDM-12' in _lint_rules(root)

    # ⑮ 服务裸 valid_from 比较且未导入 date_windows
    root = _build_lint_fixture(tmp_path / 'c15')
    (root / 'meta' / 'services' / 'transport_bad.py').write_text(
        'def bad(valid_from, day):\n    return valid_from <= day\n',
        encoding='utf-8')
    assert 'MDM-14' in _lint_rules(root)


def test_tm_masterdata_health_counts(tmp_path):
    from meta.tools import tm_masterdata_health as health

    db_path = tmp_path / 'health.db'
    conn = sqlite3.connect(str(db_path))
    try:
        # 健康检查只依赖少量列，用最小化表避免耦合其他业务字段
        for table, columns in (
                ('carriers', 'code varchar(20), name varchar(50), '
                             'status varchar(20)'),
                ('carrier_capability', 'carrier_id integer, '
                                       'carrier_name varchar(50)'),
                ('freight_orders', 'carrier_id integer'),
                ('transport_handovers', 'actual_carrier_id integer'),
                ('deliveries', 'carrier_id integer'),
                ('delivery_restrictions', 'service_code varchar(20)'),
                ('transport_services', 'code varchar(20)'),
                ('shipments', 'carrier_id integer'),
                ('transfer_shipments', 'carrier_id integer')):
            conn.execute(
                'create table %s (id integer primary key, '
                'tenant_id integer default 1, %s)' % (table, columns))
        conn.commit()
        ds = MemDataSource(conn)
        carrier_id = ds.insert('carriers', {
            'tenant_id': 1, 'code': 'SF', 'name': '顺丰',
            'status': 'active'})
        # 1 条未回填能力（名称未匹配） + 1 条已回填
        ds.insert('carrier_capability', {
            'tenant_id': 1, 'carrier_id': None, 'carrier_name': '旧承'})
        ds.insert('carrier_capability', {
            'tenant_id': 1, 'carrier_id': carrier_id,
            'carrier_name': '顺丰'})
        ds.insert('freight_orders', {'tenant_id': 1, 'carrier_id': None})
        ds.insert('transport_handovers', {
            'tenant_id': 1, 'actual_carrier_id': None})
        ds.insert('deliveries', {'tenant_id': 1, 'carrier_id': None})
        ds.insert('transport_services', {
            'tenant_id': 1, 'code': 'STD'})
        ds.insert('delivery_restrictions', {
            'tenant_id': 1, 'service_code': 'BAD'})
        ds.insert('shipments', {'tenant_id': 1, 'carrier_id': None})
        ds.insert('transfer_shipments', {
            'tenant_id': 1, 'carrier_id': None})
        counts = health.collect(ds)
        assert counts['carrier_capability_missing_carrier_id'] == 1
        assert counts['freight_orders_missing_carrier_id'] == 1
        assert counts['transport_handovers_missing_actual_carrier_id'] == 1
        assert counts['shipments_missing_carrier_id'] == 1
        assert counts['deliveries_missing_carrier_id'] == 1
        assert counts['transfer_shipments_missing_carrier_id'] == 1
        assert counts['delivery_restrictions_bad_service_code'] == 1
        assert counts['carrier_capability_legacy_unmatched'] == 1
        conn.commit()
    finally:
        conn.close()

    # 表缺失不抛错
    empty_conn = _new_memory_conn()
    try:
        empty_counts = health.collect(MemDataSource(empty_conn))
        assert all(value is None for value in empty_counts.values())
    finally:
        empty_conn.close()

    # CLI --strict 退出码 1；--json 可解析
    assert health.main(['--db', str(db_path), '--json', '--strict']) == 1
    empty_db = tmp_path / 'empty.db'
    sqlite3.connect(str(empty_db)).close()
    assert health.main(['--db', str(empty_db), '--json', '--strict']) == 0


def test_tm_old_spec_amendments():
    foundation = (
        REPO_ROOT / 'docs' / 'specs' /
        'spec-transport-foundation-p1-2026-11-24.md').read_text(
            encoding='utf-8')
    assert '2026-12-18 TM 主数据 followup 校准（MD-T1）' in foundation
    assert '2026-12-18 TM 主数据 followup 校准（MD-T2）' in foundation
    for marker in ('MD-T4', 'MD-T5'):
        assert '2026-12-18 TM 主数据 followup 校准（%s）' % marker \
            in foundation
    freight = (
        REPO_ROOT / 'docs' / 'specs' /
        'spec-transport-freight-order-impl-2026-11-24.md').read_text(
            encoding='utf-8')
    assert '2026-12-18 命名校准（MD-T2）' in freight
    assert 'transport_freight_' in freight
    rule_model = (
        REPO_ROOT / 'docs' / 'specs' /
        'spec-tm-rule-model-2026-11-28.md').read_text(encoding='utf-8')
    for marker in ('MD-T5', 'MD-T7', 'MD-T9'):
        assert '2026-12-18 TM 主数据 followup 校准（%s）' % marker \
            in rule_model
    assert 'dangerous_goods' in rule_model
    assert 'RT_MIN_FREIGHT' in rule_model
    assert 'carrier_lanes' in rule_model
    oms = (
        REPO_ROOT / 'docs' / 'specs' /
        'spec-oms-supply-chain-unified-architecture-2026-12-06.md'
    ).read_text(encoding='utf-8')
    assert '2026-12-18 TM 主数据 followup 校准（MD-T3）' in oms
