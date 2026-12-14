# -*- coding: utf-8 -*-
"""零售 D11 · R2 门店可售量（唯一口径，SSOT #10）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.11 / §7 R2 / §12.3

口径:
  · 可售量 = 余额 − 预占 − 锁定；SQL 只有一处：委托
    ``StockAvailabilityService.available_qty``（余额表 + 活跃预留表），
    本模块不写 SUM，POS 行校验 / 要货建议 / 读端点共用本入口。
  · 「锁定」即不计入可用的余额桶：质量状态非 ``unrestricted``（冻结 / 检验中）
    与库存段非 ``owned`` 的行都在 SQL 谓词里排除（D-R3 / D-R21）。
    质量状态集合只从 ``meta.core.stock_status_policy`` 取，段只从
    ``stock_segment_service.DEFAULT_SEGMENT`` 取，本模块不写状态 / 段字面量。
  · 只读投影：本模块不写 ``inventory_balances``；库存变更只走既有库存作业单据
    （收货 / 调拨 / 盘点 / 调整）。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from meta.core.coercion import as_int
from meta.services.retail_common import RetailError, scoped_rows
from meta.services.stock_availability_service import StockAvailabilityService
from meta.services.stock_segment_service import DEFAULT_SEGMENT
from meta.services.store_profile_service import StoreProfileService

LOCATION_TABLE = 'locations'


def _item_ids(raw: Any) -> List[int]:
    """``item_ids`` 可以是逗号串 / 列表；去空、去重、保序。"""
    if raw in (None, ''):
        return []
    if isinstance(raw, str):
        parts: Iterable[Any] = raw.split(',')
    else:
        parts = raw
    result: List[int] = []
    for item in parts:
        item_id = as_int(item)
        if item_id and item_id not in result:
            result.append(item_id)
    return result


class RetailAvailabilityService:
    """门店可售量：余额 − 预占 − 锁定（平台常量口径）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def available(self, store_id: Any,
                  item_ids: Any) -> List[Dict[str, Any]]:
        """批量返回门店可售量；空商品列表返回空列表（调用方负责必填校验）。"""
        store = self.require_store(store_id)
        org_id = as_int(store.get('org_id'), default=0)
        availability = StockAvailabilityService(self.ds)
        rows: List[Dict[str, Any]] = []
        for item_id in _item_ids(item_ids):
            qty = availability.available_qty(
                org_id, item_id, segment=dict(DEFAULT_SEGMENT),
                location_id=as_int(store_id))
            rows.append({
                'store_id': as_int(store_id),
                'item_id': item_id,
                'on_hand': qty.get('on_hand', 0.0),
                'reserved': qty.get('reserved', 0.0),
                'available': qty.get('available', 0.0),
                'snapshot_stale': bool(qty.get('snapshot_stale')),
            })
        return rows

    def available_qty(self, store_id: Any,
                      item_id: Any) -> Dict[str, Any]:
        """单商品可售量（与批量同口径，供 POS 行校验调用）。"""
        rows = self.available(store_id, [item_id])
        if not rows:
            raise RetailError('ITEM_ID_REQUIRED', '必须指定商品',
                              {'field_name': 'item_id'})
        return rows[0]

    def require_store(self, store_id: Any) -> Dict[str, Any]:
        """门店必须存在、``warehouse_role='store'``、启用；返回含 ``org_id`` 的行。"""
        StoreProfileService(self.ds).assert_store_location(store_id)
        rows = scoped_rows(
            self.ds,
            'SELECT id, code, name, org_id FROM locations WHERE id = ?',
            [store_id], LOCATION_TABLE)
        return rows[0] if rows else {}
