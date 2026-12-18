# -*- coding: utf-8 -*-
"""P1-b：工时费率 → 人工成本计价 / 工单成本视图人工口径 / v521 迁移。

覆盖 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §4.5 H-T4-2：
`labor_actual_amount` 不再恒 0，且无费率时保持 NULL（不伪造 0 成本）。
"""
import sqlite3
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.migrations import v521__labor_costing_rate as v521
from meta.services.labor_costing_service import LaborCostingService
from meta.tests.labor_costing_doubles import (
    DictDS, costing_migration_db, expire_card, rate_db,
)


def _entry(**overrides):
    entry = {
        'work_date': '2026-06-10',
        'resource_id': 11,
        'minutes': 480,
        'ot_minutes': 0,
        'work_order_id': 7,
    }
    entry.update(overrides)
    return entry


def test_price_by_resource_role_uses_active_card():
    service = LaborCostingService(DictDS(rate_db()))
    priced = service.price(_entry())
    assert priced['rate_id'] == 101
    assert priced['rate_amount'] == pytest.approx(120)
    # 480 分钟 = 8 小时 × 120
    assert priced['cost_amount'] == pytest.approx(960)


def test_price_applies_ot_multiplier_snapshot():
    service = LaborCostingService(DictDS(rate_db()))
    priced = service.price(_entry(minutes=600, ot_minutes=120))
    # 8h × 120 + 2h × 120 × 1.5
    assert priced['cost_amount'] == pytest.approx(960 + 360)
    assert priced['ot_multiplier'] == pytest.approx(1.5)


def test_price_honours_explicit_rate_id():
    service = LaborCostingService(DictDS(rate_db()))
    priced = service.price(_entry(rate_id=101))
    assert priced['rate_id'] == 101
    assert priced['cost_amount'] == pytest.approx(960)


def test_price_is_none_without_any_rate():
    service = LaborCostingService(DictDS(rate_db()))
    # 资源无角色 → 不猜测费率
    assert service.price(_entry(resource_id=12)) is None
    # 无角色、无显式费率行
    assert service.price(_entry(resource_id=None)) is None


def test_price_ignores_expired_card_and_skill_specific_line():
    conn = rate_db()
    expire_card(conn, 1)
    service = LaborCostingService(DictDS(conn))
    # 只剩失效卡（line 201）与技能专属行（line 102）：均不可用
    assert service.price(_entry()) is None


def test_price_fail_open_when_rate_tables_missing():
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn()
    service = LaborCostingService(DictDS(conn))
    assert service.price(_entry(rate_id=101)) is None


def test_work_order_cost_view_wires_labor_cost():
    from meta.core.schema_generator import SchemaGenerator
    from meta.tools.sync_schema import get_all_meta_objects

    sql = ''
    for obj in get_all_meta_objects():
        if getattr(obj, 'id', None) == 'work_order_cost':
            sql = SchemaGenerator('sqlite').generate_create_table(obj)
            break
    assert sql, 'work_order_cost 声明缺失'
    compact = ' '.join(sql.split())
    assert 'SUM(COALESCE(cost_amount, 0)) AS labor_cost_amount' in compact
    assert 'AS labor_actual_amount' in compact
    assert 'labor_cost_amount' in compact


def test_migration_v521_adds_columns_and_rebuilds_view():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'app.db'
        costing_migration_db(path)
        assert v521.migrate(path) is True
        assert v521.migrate(path) is True  # 幂等
        assert v521.verify(path) is True
        conn = sqlite3.connect(str(path))
        try:
            columns = [row[1] for row in
                       conn.execute('PRAGMA table_info(time_entries)')]
            for column in ('rate_id', 'rate_amount', 'ot_multiplier',
                           'cost_amount'):
                assert column in columns
            view = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='view' "
                "AND name='work_order_cost'").fetchone()
            assert view and 'cost_amount' in view[0]
            assert conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' "
                "AND name='idx_time_entry_rate'").fetchone()
        finally:
            conn.close()