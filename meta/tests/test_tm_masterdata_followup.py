# -*- coding: utf-8 -*-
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
import sqlite3
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.tm_masterdata_seed import (  # noqa: E402
    get_records,
    load_tm_masterdata_seed,
    validate_seed_against_schemas,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
_SPEC_DIR = Path(__file__).resolve().parents[2] / 'docs' / 'specs'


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
    from meta.migrations import v614__tm_masterdata_seeds as migration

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
    from meta.migrations import v614__tm_masterdata_seeds as migration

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
    from meta.migrations import v614__tm_masterdata_seeds as migration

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
