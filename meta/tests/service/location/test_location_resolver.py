# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: v425 迁移测试用兼容连接直建 task_kind_profiles 最小夹具并造数，Factory 未覆盖该内部表
"""位置解析 + 作业内核来源校验契约测试。

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md
  · FR-008：建任务时校验 doc_ref_type ∈ task_kind_profile.allowed_doc_ref_types
  · FR-009：只读 resolve_location 统一结构 + location_type 枚举冻结

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_location_resolver.py
"""
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
import yaml

from meta.core.feature_flags import set_flag
from meta.services.inventory_guard_service import InventoryError
from meta.services.location_resolver import RESOLVED_KEYS, resolve_location
from meta.services.work_execution_service import WorkExecutionService
from meta.tests.factories._location_resolver_helpers import (
    add_profile,
    build_location_db,
    build_profile_db,
    build_profile_db_file,
)
from meta.tests.shared.mocks import MemDataSource as MemDS

_LOCATION_SCHEMA = Path(__file__).resolve().parents[3] / 'schemas' / 'location.yaml'

#: location_type 冻结基线（含既有 supplier_site / transit；只减不增）
FROZEN_LOCATION_TYPES = {'site', 'warehouse', 'zone', 'bin',
                         'supplier_site', 'transit'}


# ----------------------------------------------------------------------
# FR-009：resolve_location 三类交叉场景返回同一结构
# ----------------------------------------------------------------------
def test_resolve_location_factory_warehouse_scenario():
    """工厂内仓储：site→warehouse→zone→bin 全层 + 作业区 + 工作中心。"""
    ds = MemDS(build_location_db())
    result = resolve_location(ds, 4)
    assert set(result) == set(RESOLVED_KEYS)
    assert result == {
        'site_id': 1, 'warehouse_id': 2, 'zone_id': 3, 'bin_id': 4,
        'work_area_id': 10, 'resource_group_id': 20}


def test_resolve_location_warehouse_processing_scenario():
    """仓库内加工：同树另一库位，映射到不同作业区/工作中心。"""
    ds = MemDS(build_location_db())
    result = resolve_location(ds, 'BIN_B', kind='code')
    assert set(result) == set(RESOLVED_KEYS)
    assert result == {
        'site_id': 1, 'warehouse_id': 2, 'zone_id': 3, 'bin_id': 5,
        'work_area_id': 11, 'resource_group_id': 21}


def test_resolve_location_delivery_scenario_structure_consistent():
    """配送交付：解析到 zone（无 bin），与上面两类返回同一结构。"""
    ds = MemDS(build_location_db())
    result = resolve_location(ds, 8)
    assert set(result) == set(RESOLVED_KEYS)
    assert result == {
        'site_id': 6, 'warehouse_id': 7, 'zone_id': 8, 'bin_id': None,
        'work_area_id': 12, 'resource_group_id': None}


def test_resolve_location_unknown_returns_empty_structure():
    """未命中位置：仍返回六键结构（值全 None），不抛异常。"""
    ds = MemDS(build_location_db())
    result = resolve_location(ds, 99999)
    assert set(result) == set(RESOLVED_KEYS)
    assert all(result[key] is None for key in RESOLVED_KEYS)


# ----------------------------------------------------------------------
# FR-009：location_type 枚举冻结守卫（只减不增）
# ----------------------------------------------------------------------
def test_location_type_enum_frozen():
    """禁止新增 location_type 值：当前集合必须等于冻结基线。"""
    schema = yaml.safe_load(_LOCATION_SCHEMA.read_text(encoding='utf-8'))
    field = next(f for f in schema['fields'] if f['id'] == 'location_type')
    values = {item['value'] for item in field['enum_values']}
    assert values == FROZEN_LOCATION_TYPES, (
        'location_type 枚举已变更（新增需走 Spec 评审）：%s' % sorted(values))


# ----------------------------------------------------------------------
# FR-008：doc_ref_type ∈ allowed_doc_ref_types
# ----------------------------------------------------------------------
def test_doc_ref_allowed_passes_for_configured_type():
    ds = MemDS(build_profile_db())
    assert WorkExecutionService(ds).assert_doc_ref_allowed(
        'wms_putaway', 'receipt_line') is True
    assert WorkExecutionService(ds).assert_doc_ref_allowed(
        'wms_putaway', 'delivery') is True


def test_doc_ref_rejected_when_not_allowed():
    ds = MemDS(build_profile_db())
    with pytest.raises(InventoryError) as exc:
        WorkExecutionService(ds).assert_doc_ref_allowed(
            'wms_putaway', 'sales_order')
    assert exc.value.code == 'DOC_REF_TYPE_NOT_ALLOWED'
    assert exc.value.details['allowed'] == ['delivery', 'receipt_line']


def test_doc_ref_blank_is_allowed_for_manual_task():
    ds = MemDS(build_profile_db())
    assert WorkExecutionService(ds).assert_doc_ref_allowed(
        'wms_putaway', None) is True
    assert WorkExecutionService(ds).assert_doc_ref_allowed(
        'wms_putaway', '') is True


def test_new_kind_requires_zero_python_change():
    """新增 kind_code 只加配置行即可生效（零 Python 改动）。"""
    conn = build_profile_db()
    add_profile(conn, 'wms_new_pack', 'pack_order_line')
    service = WorkExecutionService(MemDS(conn))
    assert service.assert_doc_ref_allowed(
        'wms_new_pack', 'pack_order_line') is True
    with pytest.raises(InventoryError) as exc:
        service.assert_doc_ref_allowed('wms_new_pack', 'receipt_line')
    assert exc.value.code == 'DOC_REF_TYPE_NOT_ALLOWED'


def test_unknown_kind_rejected_when_table_present():
    ds = MemDS(build_profile_db())
    with pytest.raises(InventoryError) as exc:
        WorkExecutionService(ds).assert_doc_ref_allowed('no_such_kind', 'x')
    assert exc.value.code == 'TASK_KIND_UNKNOWN'


def test_rollback_switch_bypasses_validation():
    """EXECUTION_KERNEL_V2=false 恢复到不校验的旧行为。"""
    ds = MemDS(build_profile_db())
    set_flag('EXECUTION_KERNEL_V2', False)
    try:
        assert WorkExecutionService(ds).assert_doc_ref_allowed(
            'wms_putaway', 'sales_order') is True
    finally:
        set_flag('EXECUTION_KERNEL_V2', True)


# ----------------------------------------------------------------------
# FR-010 / M2.1：五场景 kind_code 均有配置（v371 + v425 种子，纯配置）
# ----------------------------------------------------------------------
def test_scene_kind_seeds_cover_five(tmp_path):
    """五场景 kind_code 全部有 profile 配置；v425 可迁移/校验/回滚。"""
    import importlib

    v371 = importlib.import_module(
        'meta.migrations.v371__work_execution_seeds')
    v425 = importlib.import_module(
        'meta.migrations.v425__execution_scene_kind_seeds')

    seeded = ({row[0] for row in v371.PROFILES}
              | {row[0] for row in v425.NEW_PROFILES})
    assert set(v425.CANONICAL_KINDS) <= seeded, sorted(
        set(v425.CANONICAL_KINDS) - seeded)

    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('profile.db', tmp_path=tmp_path)
    try:
        conn.executescript('''
            CREATE TABLE task_kind_profiles (
                id INTEGER PRIMARY KEY,
                tenant_id INTEGER DEFAULT 1,
                kind TEXT,
                label TEXT,
                category TEXT,
                is_warehouse_task_required INTEGER DEFAULT 0,
                transaction_profile TEXT DEFAULT 'none',
                stock_mode TEXT DEFAULT 'any',
                allowed_doc_ref_types TEXT,
                allowed_group_types TEXT,
                result_profile TEXT DEFAULT 'none',
                phase TEXT DEFAULT 'P1',
                is_enabled INTEGER DEFAULT 1,
                created_at TEXT
            );
        ''')
        for kind in ('wms_pick', 'wms_putaway'):
            conn.execute(
                'INSERT INTO task_kind_profiles '
                '(tenant_id, kind, label, category, allowed_doc_ref_types, '
                "created_at) VALUES (1, ?, ?, 'move', 'receipt_line', "
                "'2026-01-01 00:00:00')",
                (kind, kind))
        conn.commit()
        assert v425.migrate_conn(conn) is True
        conn.commit()
        assert v425.verify_conn(conn) is True
        assert v425.rollback_conn(conn) is True
        conn.commit()
    finally:
        conn.close()