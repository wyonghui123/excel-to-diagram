# ALLOW_RAW_SQL: 内存 SQLite 夹具/服务测试，不触碰真实库
# -*- coding: utf-8 -*-
"""EM-P1-4 检验计划行绑定测试。

覆盖：
  · resolver 按工序唯一选择 approved 计划行（operation_lines / definition_lines）；
  · resolve_plan_lines_for_plan 按工序绑定过滤（其他计划 / 草稿计划排除）；
  · QualityInspectionService._plan_lines 只委托 resolver（无重复投影 SQL）；
  · resolve_plan / insert_inspection 支持 work_definition_operation_id。
"""
import inspect

import pytest

from meta.services import quality_inspection_service as quality_module
from meta.services.quality_inspection_service import QualityInspectionService
from meta.services.work_definition_inspection_resolver import (
    resolve_plan_lines_for_operation,
    resolve_plan_lines_for_plan,
)
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    seed_quality_fixture,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


_BINDING_TABLES = list(QUALITY_TABLES) + ['work_definition_operations']

_BINDING_SEED_SQL = """
INSERT INTO work_definition_operations (id, definition_id, seq,
                                        operation_name, status)
  VALUES (11, 5, 1, '绑定工序', 'active');

INSERT INTO inspection_plans
  (id, plan_no, name, inspection_type, org_id, item_id, priority, version,
   status, approved_scope_key)
  VALUES (3, 'QPL-202611-000003', '绑定计划', 'inventory', 1, 1, 100, 1,
          'approved', '1|1|*|*|*|inventory-op11');
INSERT INTO inspection_plans
  (id, plan_no, name, inspection_type, org_id, item_id, priority, version,
   status, approved_scope_key)
  VALUES (4, 'QPL-202611-000004', '草稿计划', 'inventory', 1, 1, 100, 1,
          'draft', NULL);

INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, work_definition_id, operation_id, characteristic_id)
  VALUES (101, 3, 10, 5, 11, 1);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, work_definition_id, operation_id, characteristic_id)
  VALUES (102, 3, 20, 5, NULL, 2);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, work_definition_id, operation_id, characteristic_id)
  VALUES (103, 3, 30, 5, 22, 1);
INSERT INTO inspection_plan_lines
  (id, plan_id, line_no, work_definition_id, operation_id, characteristic_id)
  VALUES (104, 4, 10, 5, 11, 1);
"""


def _conn():
    conn = new_compat_conn('inspection_plan_binding.db')
    create_tables(conn, _BINDING_TABLES)
    seed_quality_fixture(conn)
    conn.executescript(_BINDING_SEED_SQL)
    conn.commit()
    return conn


def test_resolver_selects_operation_and_definition_lines_only():
    conn = _conn()
    try:
        result = resolve_plan_lines_for_operation(conn, 11)
        assert result['work_definition_id'] == 5
        assert result['operation_id'] == 11
        assert [row['id'] for row in result['operation_lines']] == [101]
        assert [row['id'] for row in result['definition_lines']] == [102]
        assert result['plan_ids'] == [3]

        missing = resolve_plan_lines_for_operation(conn, 999)
        assert missing['work_definition_id'] is None
        assert missing['operation_lines'] == []
        assert missing['definition_lines'] == []
        assert missing['plan_ids'] == []
    finally:
        conn.close()


def test_resolve_plan_lines_for_plan_filters_by_operation_binding():
    conn = _conn()
    try:
        all_rows = resolve_plan_lines_for_plan(conn, 3)
        assert [row['line_no'] for row in all_rows] == [10, 20, 30]

        bound = resolve_plan_lines_for_plan(conn, 3, 11)
        assert [(row['line_no'], row['characteristic_code'])
                for row in bound] == [(10, 'CH-DIM'), (20, 'CH-COA')]

        # 未绑定工序的计划 / 草稿计划 -> 空
        assert resolve_plan_lines_for_plan(conn, 2, 11) == []
        assert resolve_plan_lines_for_plan(conn, 4, 11) == []
    finally:
        conn.close()


def test_service_plan_lines_delegates_and_has_no_projection_sql():
    conn = _conn()
    calls = []
    contracts = quality_module.quality_contracts
    original = contracts.resolve_plan_lines_for_plan

    def fake(data_source, plan_id, work_definition_operation_id=None):
        calls.append((data_source, plan_id, work_definition_operation_id))
        return [{'line_no': 99}]

    contracts.resolve_plan_lines_for_plan = fake
    try:
        service = QualityInspectionService(conn)
        assert service._plan_lines(3, 11) == [{'line_no': 99}]
        assert calls == [(conn, 3, 11)]
    finally:
        contracts.resolve_plan_lines_for_plan = original
        conn.close()

    source = inspect.getsource(QualityInspectionService._plan_lines)
    assert 'JOIN inspection_characteristics' not in source
    assert 'FROM inspection_plan_lines l' not in source
    assert 'AS override_target' not in source


def test_resolve_plan_uses_operation_binding_with_fallback():
    conn = _conn()
    try:
        service = QualityInspectionService(conn)
        bound = service.resolve_plan(
            org_id=1, item_id=1, inspection_type='inventory',
            work_definition_operation_id=11, on_date='2026-11-22')
        assert bound['plan_id'] == 3

        fallback = service.resolve_plan(
            org_id=1, item_id=1, inspection_type='inventory',
            work_definition_operation_id=999, on_date='2026-11-22')
        assert fallback['plan_id'] == 2
    finally:
        conn.close()


def test_missing_binding_tables_fail_open_and_fallback():
    conn = _conn()
    try:
        conn.execute('DROP TABLE inspection_plan_lines')
        conn.commit()
        assert resolve_plan_lines_for_plan(conn, 3, 11) == []
        assert resolve_plan_lines_for_plan(conn, 3) == []
        service = QualityInspectionService(conn)
        fallback = service.resolve_plan(
            org_id=1, item_id=1, inspection_type='inventory',
            work_definition_operation_id=11, on_date='2026-11-22')
        assert fallback['plan_id'] == 2
    finally:
        conn.close()


def test_insert_inspection_snapshots_operation_bound_lines():
    conn = _conn()
    try:
        service = QualityInspectionService(conn)
        result = service.insert_inspection(
            source_doc_type='manual', inspection_type='inventory',
            org_id=1, item_id=1, batch_id=1, uom_id=1, lot_qty=10,
            scope_type='batch', snapshot={'plan_id': 3},
            inspection_date='2026-11-22',
            work_definition_operation_id=11)
        inspection = service._require_inspection(result['inspection_id'])
        assert inspection['plan_id'] == 3
        lines = service._lines(result['inspection_id'])
        assert [line['line_no'] for line in lines] == [10, 20]
        assert [line['characteristic_code'] for line in lines] == [
            'CH-DIM', 'CH-COA']
    finally:
        conn.close()
