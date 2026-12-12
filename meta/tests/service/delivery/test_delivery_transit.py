"""[T13a 2026-11-19] 交付在途配置 / 快照 / 超期扫描单测。

覆盖 spec `docs/specs/spec-unified-delivery-2026-11-18.md` §34.3 T13a：
  · 配置字段装载（transit_mode / location / org / overdue_days）；
  · lint L8（inventory 必填库位）/ L9（internal 必填组织）；
  · 建单快照 `apply_transit_defaults`（显式优先 / 缺列降级）；
  · 超期扫描（none 跳过 / 阈值 / 分级）与事件名格式。
"""
import os
import sys
from datetime import datetime

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

import pytest

pytestmark = pytest.mark.unit

from meta.core.delivery.lifecycle import (  # noqa: E402
    DLV_CONFIG_INVALID,
    DLV_TRANSIT_CONFIG_INVALID,
    DeliveryStateError,
    DeliveryTypeConfig,
    apply_transit_defaults,
    lint_config,
)
from meta.core.delivery.transit import (  # noqa: E402
    DLV_TRANSIT_RESIDUAL,
    TRANSIT_MISMATCH_EVENT,
    TRANSIT_OVERDUE_EVENT,
    assert_cleared,
    reconcile,
    scan_overdue,
    transit_balance,
)
from meta.core.event_names import validate_event_name  # noqa: E402


class _DS:
    """最小数据源：type_definitions / deliveries / 余额 / 对账 + UPDATE 记录。"""

    def __init__(self, cfg_rows=None, delivery_rows=None, columns=None,
                 balance_rows=None, reconcile_rows=None):
        self.cfg_rows = cfg_rows or []
        self.delivery_rows = delivery_rows or []
        self.columns = columns if columns is not None else [
            'id', 'transit_mode', 'transit_location_id', 'transit_org_id']
        self.balance_rows = balance_rows or []
        self.reconcile_rows = reconcile_rows or []
        self.updates = []

    def query(self, sql, params=None):
        if 'FROM type_definitions' in sql:
            return list(self.cfg_rows)
        if sql.startswith('PRAGMA table_info'):
            return [{'name': name} for name in self.columns]
        if 'FROM deliveries d JOIN delivery_lines' in sql:
            return list(self.reconcile_rows)
        if 'FROM inventory_balances' in sql:
            rows = list(self.balance_rows)
            args = list(params or [])
            if len(args) >= 2:
                rows = [row for row in rows
                        if row.get('org_id') == args[0]
                        and row.get('location_id') == args[1]]
            if len(args) >= 3:
                rows = [row for row in rows if row.get('item_id') == args[2]]
            return rows
        if 'FROM deliveries' in sql:
            rows = list(self.delivery_rows)
            if 'arrived_at IS NULL' in sql:
                rows = [row for row in rows if not row.get('arrived_at')]
            if 'shipped_at IS NOT NULL' in sql:
                rows = [row for row in rows if row.get('shipped_at')]
            if 'reversed_at IS NULL' in sql:
                rows = [row for row in rows if not row.get('reversed_at')]
            if 'cancelled_at IS NULL' in sql:
                rows = [row for row in rows if not row.get('cancelled_at')]
            return rows
        return []

    def execute(self, sql, params=None):
        self.updates.append((sql, list(params or [])))
        return None


def _cfg_row(**overrides):
    row = {
        'milestone_flow': '', 'advance_rule': 'all_lines',
        'transit_mode': 'memo', 'transit_location_id': None,
        'transit_org_id': None, 'transit_overdue_days': 10,
    }
    row.update(overrides)
    return row


# ─────────────────────────────────────────────────────────────────────────────
# 配置装载
# ─────────────────────────────────────────────────────────────────────────────

def test_config_reads_transit_fields():
    cfg = DeliveryTypeConfig.from_row(_cfg_row(
        transit_mode='inventory', transit_location_id=88,
        transit_org_id=7, transit_overdue_days=3))
    assert cfg.transit_mode == 'inventory'
    assert cfg.transit_location_id == 88
    assert cfg.transit_org_id == 7
    assert cfg.transit_overdue_days == 3


def test_empty_transit_mode_defaults_to_none():
    assert DeliveryTypeConfig.from_row(_cfg_row(transit_mode=None)).transit_mode == 'none'


def test_invalid_transit_mode_rejected():
    with pytest.raises(DeliveryStateError) as error:
        DeliveryTypeConfig.from_row(_cfg_row(transit_mode='bogus'))
    assert error.value.code == DLV_CONFIG_INVALID


# ─────────────────────────────────────────────────────────────────────────────
# lint L8 / L9
# ─────────────────────────────────────────────────────────────────────────────

def test_l8_inventory_requires_location():
    # 装载即校验（from_row → lint_config），L8 在构造时即拒绝
    with pytest.raises(DeliveryStateError) as error:
        DeliveryTypeConfig.from_row(_cfg_row(transit_mode='inventory'))
    assert error.value.code == DLV_TRANSIT_CONFIG_INVALID


def test_l9_internal_inventory_requires_org():
    cfg = DeliveryTypeConfig.from_row(_cfg_row(
        transit_mode='inventory', transit_location_id=88))
    with pytest.raises(DeliveryStateError) as error:
        lint_config(cfg, direction='internal')
    assert error.value.code == DLV_TRANSIT_CONFIG_INVALID


def test_l9_internal_with_org_passes():
    cfg = DeliveryTypeConfig.from_row(_cfg_row(
        transit_mode='inventory', transit_location_id=88, transit_org_id=7))
    assert lint_config(cfg, direction='internal') == []


def test_memo_mode_needs_no_location():
    cfg = DeliveryTypeConfig.from_row(_cfg_row(transit_mode='memo'))
    assert lint_config(cfg, direction='outbound') == []


# ─────────────────────────────────────────────────────────────────────────────
# 建单快照
# ─────────────────────────────────────────────────────────────────────────────

def test_apply_defaults_writes_snapshot():
    ds = _DS(cfg_rows=[_cfg_row(transit_mode='inventory', transit_location_id=88)])
    values = apply_transit_defaults(ds, 5, document_type_id=9,
                                    direction='inbound')
    assert values['transit_mode'] == 'inventory'
    assert values['transit_location_id'] == 88
    assert len(ds.updates) == 1
    sql, params = ds.updates[0]
    assert 'UPDATE deliveries' in sql
    assert params[-1] == 5


def test_apply_defaults_skips_explicit_mode():
    ds = _DS(cfg_rows=[_cfg_row(transit_mode='memo')])
    values = apply_transit_defaults(
        ds, 5, document_type_id=9, explicit={'transit_mode': 'inventory'})
    assert values == {}
    assert ds.updates == []


def test_apply_defaults_skips_when_column_missing():
    ds = _DS(cfg_rows=[_cfg_row()], columns=['id'])
    assert apply_transit_defaults(ds, 5, document_type_id=9) == {}
    assert ds.updates == []


# ─────────────────────────────────────────────────────────────────────────────
# 超期扫描
# ─────────────────────────────────────────────────────────────────────────────

def _delivery(**overrides):
    row = {
        'id': 1, 'delivery_no': 'DLV-202611-000001', 'document_type_id': 9,
        'doc_type': 'purchase_delivery', 'direction': 'inbound',
        'transit_mode': 'memo', 'shipped_at': '2026-11-01 10:00:00',
        'arrived_at': None, 'reversed_at': None, 'cancelled_at': None,
    }
    row.update(overrides)
    return row


def test_scan_skips_none_mode():
    ds = _DS(cfg_rows=[_cfg_row()],
             delivery_rows=[_delivery(transit_mode='none')])
    assert scan_overdue(ds, now=datetime(2026, 11, 19)) == []


def test_scan_skips_missing_threshold():
    ds = _DS(cfg_rows=[_cfg_row(transit_overdue_days=None)],
             delivery_rows=[_delivery()])
    assert scan_overdue(ds, now=datetime(2026, 11, 19)) == []


def test_scan_reports_warning_level():
    ds = _DS(cfg_rows=[_cfg_row(transit_overdue_days=10)],
             delivery_rows=[_delivery()])
    items = scan_overdue(ds, now=datetime(2026, 11, 19))
    assert len(items) == 1
    assert items[0]['overdue_days'] == 7
    assert items[0]['level'] == 'warning'


def test_scan_reports_critical_level():
    ds = _DS(cfg_rows=[_cfg_row(transit_overdue_days=5)],
             delivery_rows=[_delivery()])
    items = scan_overdue(ds, now=datetime(2026, 11, 19))
    assert items[0]['overdue_days'] == 12
    assert items[0]['level'] == 'critical'


def test_scan_ignores_arrived_delivery():
    ds = _DS(cfg_rows=[_cfg_row()],
             delivery_rows=[_delivery(arrived_at='2026-11-02 10:00:00')])
    assert scan_overdue(ds, now=datetime(2026, 11, 19)) == []


# ─────────────────────────────────────────────────────────────────────────────
# 事件名
# ─────────────────────────────────────────────────────────────────────────────

def test_overdue_event_name_is_valid():
    assert validate_event_name(TRANSIT_OVERDUE_EVENT) == TRANSIT_OVERDUE_EVENT


def test_mismatch_event_name_is_valid():
    assert validate_event_name(TRANSIT_MISMATCH_EVENT) == TRANSIT_MISMATCH_EVENT


# ─────────────────────────────────────────────────────────────────────────────
# [T13b] 在途余额 / 残留断言 / 日结对账
# ─────────────────────────────────────────────────────────────────────────────

def _balance(item_id=1, qty=0, org_id=7, location_id=88):
    # SQL 侧 `SUM(qty_on_hand) AS qty`，夹具按结果列 `qty` 提供
    return {'org_id': org_id, 'location_id': location_id,
            'item_id': item_id, 'qty': qty}


def test_transit_balance_aggregates_by_item():
    ds = _DS(balance_rows=[_balance(1, 3), _balance(2, '4.5')])
    assert transit_balance(ds, 7, 88) == {1: 3.0, 2: 4.5}


def test_transit_balance_requires_org_and_location():
    assert transit_balance(_DS(balance_rows=[_balance(1, 3)]), None, 88) == {}


def test_transit_balance_missing_table_returns_empty():
    class _Boom(_DS):
        def query(self, sql, params=None):
            if 'inventory_balances' in sql:
                raise RuntimeError('no such table')
            return super().query(sql, params)

    assert transit_balance(_Boom(), 7, 88) == {}


def test_assert_cleared_passes_when_zero():
    assert_cleared(_DS(balance_rows=[_balance(1, 0)]),
                   org_id=7, location_id=88, item_ids=[1])


def test_assert_cleared_raises_on_residual():
    with pytest.raises(DeliveryStateError) as error:
        assert_cleared(_DS(balance_rows=[_balance(1, 2)]),
                       org_id=7, location_id=88, item_ids=[1])
    assert error.value.code == DLV_TRANSIT_RESIDUAL


def test_assert_cleared_ignores_unrelated_items():
    # 只校验本单物料：他单物料的在途余额不阻断
    assert_cleared(_DS(balance_rows=[_balance(2, 2)]),
                   org_id=7, location_id=88, item_ids=[1])


def _reconcile(derived=5, item_id=1, deliveries=2):
    return {'org_id': 7, 'transit_location_id': 88, 'item_id': item_id,
            'delivery_count': deliveries, 'derived_qty': derived}


def test_reconcile_reports_delta():
    ds = _DS(reconcile_rows=[_reconcile(derived=5)],
             balance_rows=[_balance(1, 2)])
    items = reconcile(ds, reconcile_date='2026-11-19')
    assert len(items) == 1
    assert items[0]['delta'] == 3.0
    assert items[0]['derived_qty'] == 5.0
    assert items[0]['actual_qty'] == 2.0
    assert items[0]['delivery_count'] == 2
    assert items[0]['reconcile_date'] == '2026-11-19'


def test_reconcile_ignores_balanced_group():
    ds = _DS(reconcile_rows=[_reconcile(derived=5)],
             balance_rows=[_balance(1, 5)])
    assert reconcile(ds) == []


def test_reconcile_skips_missing_dimension():
    ds = _DS(reconcile_rows=[{'org_id': None, 'transit_location_id': 88,
                              'item_id': 1, 'derived_qty': 5}])
    assert reconcile(ds) == []
