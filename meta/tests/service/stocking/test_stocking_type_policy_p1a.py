# -*- coding: utf-8 -*-
"""P1-a 验收：库位用途（stocking_type）五项同批。

覆盖:
  ① 枚举/列探测      supports_stocking_type（无列 fail-open）
  ② 段×用途矩阵      assert_stocking_allowed 拒绝 / 放行
  ③ 过账前置校验     与 ② 同一入口（InventoryPostingService.post 调用）
  ④ 盘点范围过滤      count_scope_clause 默认排除 transit
  ⑤ 可用量/ATP 过滤   StockAvailabilityService.available_qty 只统计可拣用途
  迁移 v519          幂等 / 在途回填 / verify

建库与写数据统一走 meta.tests.inventory_test_doubles（测试文件禁 raw SQL）。
"""
import io
from contextlib import redirect_stdout

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.core import stocking_type_policy as stp
from meta.migrations import v519__stocking_type_policy as v519
from meta.services.inventory_guard_service import InventoryError
from meta.services.stock_availability_service import StockAvailabilityService
from meta.services.stock_segment_service import (
    INV_STOCKING_TYPE_DENIED, StockSegmentService,
)
from meta.tests.inventory_test_doubles import (
    ITEM_ID, LOCATION_ID, install_stocking_types, seed,
    set_location_stocking_type, stocking_availability_db,
    stocking_migration_conn,
)
from meta.tests.shared.mocks import MemDataSource as MemDS


# ----------------------------------------------------------------------
# ①②③ 枚举探测 + 矩阵校验
# ----------------------------------------------------------------------
def test_supports_stocking_type_fail_open_on_old_db():
    conn = seed()
    ds = MemDS(conn)
    assert stp.supports_stocking_type(ds) is False
    install_stocking_types(conn)
    assert stp.supports_stocking_type(ds) is True


def test_matrix_denies_custody_in_transit():
    conn = seed()
    install_stocking_types(conn)
    svc = StockSegmentService(MemDS(conn))
    with pytest.raises(InventoryError) as exc:
        svc.assert_stocking_allowed({
            'stock_segment_type': 'supplier_custody',
            'stocking_type': 'transit',
        })
    assert exc.value.code == INV_STOCKING_TYPE_DENIED


def test_matrix_allows_owned_in_transit_via_location():
    conn = seed()
    install_stocking_types(conn)
    set_location_stocking_type(conn, LOCATION_ID, 'transit')
    svc = StockSegmentService(MemDS(conn))
    # transit 允许 owned（在途库存仍属自有），不应抛错
    svc.assert_stocking_allowed({
        'stock_segment_type': 'owned',
        'location_id': LOCATION_ID,
    })


def test_matrix_fail_open_without_policy_table():
    conn = seed()
    # 不加列 / 不建矩阵：旧库升级窗口必须放行，否则整站过账停摆
    StockSegmentService(MemDS(conn)).assert_stocking_allowed({
        'stock_segment_type': 'supplier_custody',
        'stocking_type': 'transit',
    })


# ----------------------------------------------------------------------
# ④ 盘点范围过滤
# ----------------------------------------------------------------------
def test_count_scope_clause_defaults_exclude_transit():
    conn = seed()
    ds = MemDS(conn)
    assert stp.count_scope_clause(ds) == ''
    install_stocking_types(conn)
    default_sql = stp.count_scope_clause(ds, column='l.')
    assert 'l.stocking_type NOT IN' in default_sql
    assert "'transit'" in default_sql
    explicit_sql = stp.count_scope_clause(ds, 'qc_hold', column='l.')
    assert "l.stocking_type = 'qc_hold'" in explicit_sql


# ----------------------------------------------------------------------
# ⑤ 可用量 / ATP 用途过滤
# ----------------------------------------------------------------------
def test_available_qty_only_counts_pickable_stocking_types():
    conn = stocking_availability_db(with_stocking=True)
    svc = StockAvailabilityService(MemDS(conn))
    result = svc.available_qty(1, ITEM_ID)
    # standard 10 + line_side 1；transit 5 与 service_van 2 不计入 ATP
    assert result['on_hand'] == pytest.approx(11.0)
    assert result['available'] == pytest.approx(11.0)


def test_available_qty_unchanged_without_stocking_column():
    conn = stocking_availability_db(with_stocking=False)
    svc = StockAvailabilityService(MemDS(conn))
    # 无用途列时保持旧口径：全部余额都算可用
    assert svc.available_qty(1, ITEM_ID)['on_hand'] == pytest.approx(18.0)


# ----------------------------------------------------------------------
# 迁移 v519
# ----------------------------------------------------------------------
def test_migration_v519_idempotent_and_backfills_transit(tmp_path):
    conn = stocking_migration_conn(tmp_path)

    with redirect_stdout(io.StringIO()):
        assert v519.migrate_conn(conn) is True
        assert v519.migrate_conn(conn) is True     # 幂等：第二次全部 [SKIP]
        assert v519.verify_conn(conn) is True

    try:
        stocking = dict(conn.execute(
            'SELECT id, stocking_type FROM locations'))
        assert stocking[1] == 'transit'
        assert stocking[2] == 'standard'
        total = conn.execute(
            'SELECT COUNT(*) FROM stock_segment_stocking_policies'
        ).fetchone()[0]
        assert total == len(v519.STOCKING_TYPES) * len(v519.SEGMENT_TYPES)
        denied = conn.execute(
            'SELECT COUNT(*) FROM stock_segment_stocking_policies '
            "WHERE stocking_type='transit' AND allowed=0").fetchone()[0]
        assert denied == 2      # supplier_custody / customer_owned
    finally:
        conn.close()