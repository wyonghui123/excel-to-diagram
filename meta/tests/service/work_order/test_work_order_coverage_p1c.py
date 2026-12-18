# -*- coding: utf-8 -*-
"""P1-c 验收：工单终算按 SLA 覆盖组标注责任方（labor / parts）。

验收锚点（spec §4.5 融合要点③）：
  · 覆盖率服务在「成本结算」有一处真实生产调用点，不再是死代码；
  · 总成本口径不变，覆盖只标责任方，可计费 = 合计 − 覆盖；
  · 覆盖上限 coverage_limit_amount 不在单工单终算截断（跨工单额度属 P2）；
  · 旧库 / 缺覆盖列 / 覆盖组失效不阻断关单。
"""
import sqlite3

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.migrations import v522__work_order_coverage as v522
from meta.services.work_order_closure_service import WorkOrderClosureService
from meta.tests import coverage_doubles as doubles

FINALIZED_AT = '2026-12-11 10:00:00'


@pytest.fixture()
def ds():
    return doubles.coverage_db()


def _finalize(ds, work_order, finalized_at=FINALIZED_AT):
    service = WorkOrderClosureService(ds)
    snapshot_id = service._write_cost_snapshot(work_order, finalized_at, 'tester')
    return snapshot_id, doubles.snapshot_row(ds, work_order.get('id'))


def test_coverage_split_marks_labor_and_parts_only(ds):
    """人工 100% + 物料 50%：外协不参与覆盖，合计与可计费可对账。"""
    _, row = _finalize(ds, doubles.work_order(1, coverage_id=7))
    assert row['material_actual_amount'] == 1000
    assert row['labor_actual_amount'] == 400
    assert row['outsourced_actual_amount'] == 250
    assert row['total_actual_amount'] == 1650
    assert row['coverage_id'] == 7
    assert row['covered_labor_amount'] == 400
    assert row['covered_parts_amount'] == 500
    assert row['covered_actual_amount'] == 900
    assert row['billable_actual_amount'] == 750


def test_no_coverage_keeps_full_billable(ds):
    """无覆盖组：责任方为空，可计费 = 总成本。"""
    _, row = _finalize(ds, doubles.work_order(2))
    assert row['coverage_id'] is None
    assert row['covered_actual_amount'] == 0
    assert row['billable_actual_amount'] == 400


def test_old_db_without_coverage_column_falls_back_to_full_billable(ds):
    """旧库 `SELECT *` 无 coverage_id 列：按无覆盖终算，不报错。"""
    _, row = _finalize(ds, {'id': 2, 'tenant_id': 1})
    assert row['covered_actual_amount'] == 0
    assert row['billable_actual_amount'] == 400


def test_dangling_coverage_follows_service_default(ds):
    """覆盖组 ID 失效：ServiceCoverageService 字段缺省按 100% 覆盖（既有口径）。"""
    _, row = _finalize(ds, doubles.work_order(1, coverage_id=999))
    assert row['coverage_id'] == 999
    assert row['covered_actual_amount'] == 1400
    assert row['billable_actual_amount'] == 250


def test_finalize_is_idempotent(ds):
    """同工单同 finalized_at 复用既有快照，不重复插入。"""
    first, _ = _finalize(ds, doubles.work_order(1, coverage_id=7))
    second, _ = _finalize(ds, doubles.work_order(1, coverage_id=7))
    assert first == second
    rows = ds.query(
        'SELECT COUNT(*) AS c FROM work_order_cost_snapshot WHERE work_order_id = 1')
    assert rows[0]['c'] == 1


def test_migration_v522_adds_columns_backfills_and_verifies(tmp_path):
    """存量快照回填：覆盖 0、可计费 = 合计；迁移幂等 + verify OK。"""
    db_path = doubles.legacy_migration_db(str(tmp_path / 'legacy.db'))
    assert v522.migrate(db_path)
    assert v522.migrate(db_path)  # 幂等：第二次全 SKIP
    assert v522.verify(db_path)

    conn = sqlite3.connect(db_path)
    try:
        view_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' "
            "AND name='work_order_cost'").fetchone()[0]
        assert 'finalized_covered_amount' in view_sql
        assert 'finalized_billable_amount' in view_sql
        row = conn.execute(
            'SELECT covered_labor_amount, covered_parts_amount, '
            'covered_actual_amount, billable_actual_amount, coverage_id '
            'FROM work_order_cost_snapshot WHERE work_order_id = 88').fetchone()
        assert row[:4] == (0, 0, 0, 1200)
        assert row[4] is None
    finally:
        conn.close()