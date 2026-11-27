# -*- coding: utf-8 -*-
"""库存可用量统一服务 —— 段 / 状态 / 可用量候选集的唯一口径（P3-1）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §8.1 P3-1 / §8.5

口径:
  · 聚合可用量 = 段内 on_hand（余额表）− 活跃预留未核销量（预留表），
    与 `inventory_reservation_service.available_on_hand` 原口径逐值一致；
    预留服务改为委托本服务，不再保留第二套 SQL。
  · 每批 / 每库位可用量 = 余额投影 `SUM(qty_on_hand - qty_reserved)`；
    余额的 `qty_reserved` 由 `rebuild_reserved_qty` 从同一预留表物化，
    与波次拣货同一口径（未钉批预留无法归属具体批次，只能走聚合口径）。
  · 质量状态集合只从 `meta.core.stock_status_policy` 取；本模块不写
    `'unrestricted'` 字面量。
  · 表缺失 / 查询异常按 0 处理（与既有 `_sum_on_hand` 容错一致）。

本模块同时是表名与预留活跃状态的唯一常量源，`inventory_reservation_service`
反向导入，避免循环依赖。
"""

import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core import stock_status_policy
from meta.services.stock_segment_service import DEFAULT_SEGMENT, SEGMENT_COLUMNS

logger = logging.getLogger(__name__)

BAL_TABLE = 'inventory_balances'
RESERVATION_TABLE = 'inventory_reservations'
BATCH_TABLE = 'batches'

STATUS_OPEN = 'open'
STATUS_PARTIALLY_FULFILLED = 'partially_fulfilled'
ACTIVE_STATUSES = (STATUS_OPEN, STATUS_PARTIALLY_FULFILLED)


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _num(value: Any) -> float:
    if value is None or value == '':
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _as_statuses(stock_status: Any) -> Tuple[str, ...]:
    """None / 空 → 默认可预留集合；str 或可迭代 → 去空元组。"""
    if stock_status is None:
        return tuple(stock_status_policy.RESERVABLE)
    if isinstance(stock_status, str):
        value = stock_status.strip()
        return (value,) if value else tuple(stock_status_policy.RESERVABLE)
    return tuple(str(item).strip() for item in stock_status
                 if str(item).strip())


def pickable_balance_predicate(item_id: Any, org_id: Any,
                               segment: Optional[Dict[str, Any]] = None,
                               prefix: str = 'b.',
                               allow_blocked: bool = False,
                               batch_alias: str = 'bt'
                               ) -> Tuple[str, List[Any]]:
    """可用库存谓词 WHERE 片段（不含余额归属与可用量 > 0，由调用方追加）。

    返回 (sql, params)，拼接顺序固定：
      (a) 质量状态   {prefix}stock_status IN (<pickable>)  —— stock_status_policy
      (b) 段过滤     {prefix}stock_segment_type = ? AND 4 伙伴列 = ?
      (c) 批次生命周期  {batch_alias}.status != 'closed'
      (d) 批次归属  {batch_alias}.item_id = ? AND {batch_alias}.org_id = ?

    调用方自行追加：{prefix}org_id / {prefix}item_id（余额归属）、
    可用量 > 0（按粒度放 WHERE 或 HAVING）。
    """
    statuses = stock_status_policy.pickable_statuses(allow_blocked)
    placeholders, status_params = stock_status_policy.in_clause(statuses)
    seg = dict(segment or DEFAULT_SEGMENT)
    seg_clauses = ['%s%s = ?' % (prefix, col) for col in SEGMENT_COLUMNS]
    seg_params: List[Any] = [seg['stock_segment_type']]
    seg_params.extend(_to_int(seg[col]) for col in SEGMENT_COLUMNS[1:])
    clauses = [
        '%sstock_status IN (%s)' % (prefix, placeholders),
    ] + seg_clauses + [
        '(%s.id IS NULL OR %s.status != ?)' % (batch_alias, batch_alias),
        '(%s.id IS NULL OR (%s.item_id = ? AND %s.org_id = ?))'
        % (batch_alias, batch_alias, batch_alias),
    ]
    params: List[Any] = list(status_params) + seg_params + [
        stock_status_policy.CLOSED_LIFECYCLE, _to_int(item_id), _to_int(org_id)]
    return ' AND '.join(clauses), params


class StockAvailabilityService:
    """按段 / 状态 / 库位 / 批次派生可用量。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 聚合可用量
    # ------------------------------------------------------------------
    def available_qty(self, org_id: Any, item_id: Any,
                      stock_status: Any = None,
                      segment: Optional[Dict[str, Any]] = None,
                      location_id: Any = 0,
                      batch_id: Any = 0) -> Dict[str, float]:
        """段内可用量：on_hand − 活跃预留未核销。"""
        org = _to_int(org_id)
        item = _to_int(item_id)
        seg = dict(segment or DEFAULT_SEGMENT)
        statuses = _as_statuses(stock_status)
        on_hand = self._sum_on_hand(org, item, statuses, seg,
                                    _to_int(location_id),
                                    _to_int(batch_id))
        reserved = self._sum_active_reservations(
            org, item, seg, _to_int(location_id), _to_int(batch_id))
        return {
            'on_hand': on_hand,
            'reserved': reserved,
            'available': on_hand - reserved,
        }

    def _sum_on_hand(self, org_id: int, item_id: int,
                     statuses: Iterable[str], segment: Dict[str, Any],
                     location_id: int, batch_id: int) -> float:
        placeholders, status_params = stock_status_policy.in_clause(statuses)
        clause, params = self._segment_clause(segment, prefix='')
        scope_sql, scope_params = self._scope_clause(location_id, batch_id)
        try:
            rows = self.ds.query(
                'SELECT COALESCE(SUM(qty_on_hand), 0) AS total FROM %s '
                'WHERE org_id = ? AND item_id = ? '
                'AND stock_status IN (%s) ' % (BAL_TABLE, placeholders)
                + clause + scope_sql,
                [org_id, item_id] + status_params + params + scope_params)
        except Exception as exc:  # noqa: BLE001 - 余额表未建时按 0
            logger.debug('[stock_availability] 余额汇总失败: %s', exc)
            return 0.0
        return _num(rows[0].get('total')) if rows else 0.0

    def _sum_active_reservations(self, org_id: int, item_id: int,
                                 segment: Dict[str, Any],
                                 location_id: int, batch_id: int) -> float:
        if not self._table_ready(RESERVATION_TABLE):
            return 0.0
        clause, params = self._segment_clause(segment, prefix='')
        scope_sql, scope_params = self._scope_clause(location_id, batch_id)
        rows = self.ds.query(
            'SELECT COALESCE(SUM(qty_reserved - qty_fulfilled), 0) AS total '
            'FROM %s WHERE org_id = ? AND item_id = ? AND status IN (?, ?) '
            'AND (valid_to IS NULL OR valid_to > ?) '
            % RESERVATION_TABLE + clause + scope_sql,
            [org_id, item_id, STATUS_OPEN, STATUS_PARTIALLY_FULFILLED,
             _now()] + params + scope_params)
        return _num(rows[0].get('total')) if rows else 0.0

    # ------------------------------------------------------------------
    # 候选集（每批 / 每库位）
    # ------------------------------------------------------------------
    def eligible_batches(self, org_id: Any, item_id: Any,
                         stock_status: Any = None,
                         segment: Optional[Dict[str, Any]] = None,
                         location_id: Any = 0) -> List[Dict[str, Any]]:
        """按批聚合的可用量；0 可用 / 关批 / 状态不匹配一律排除。"""
        statuses = _as_statuses(stock_status)
        placeholders, status_params = stock_status_policy.in_clause(statuses)
        seg = dict(segment or DEFAULT_SEGMENT)
        clause, seg_params = self._segment_clause(seg, prefix='b.')
        sql = (
            'SELECT bt.id AS batch_id, '
            'COALESCE(SUM(b.qty_on_hand), 0) AS on_hand, '
            'COALESCE(SUM(b.qty_reserved), 0) AS reserved, '
            'COALESCE(SUM(b.qty_on_hand - b.qty_reserved), 0) AS available, '
            'bt.expiry_date AS expiry_date '
            'FROM %s bt JOIN %s b ON b.batch_id = bt.id '
            'WHERE b.org_id = ? AND b.item_id = ? '
            'AND b.stock_status IN (%s)' % (BATCH_TABLE, BAL_TABLE,
                                            placeholders)
            + clause
            + ' AND bt.item_id = ? AND bt.org_id = ? AND bt.status != ?'
        )
        params: List[Any] = ([_to_int(org_id), _to_int(item_id)]
                             + status_params + seg_params
                             + [_to_int(item_id), _to_int(org_id),
                                stock_status_policy.CLOSED_LIFECYCLE])
        if _to_int(location_id):
            sql += ' AND b.location_id = ?'
            params.append(_to_int(location_id))
        sql += (' GROUP BY bt.id '
                'HAVING COALESCE(SUM(b.qty_on_hand - b.qty_reserved), 0) > 0')
        try:
            rows = self.ds.query(sql, params) or []
        except Exception as exc:  # noqa: BLE001 - 表未建时无候选
            logger.debug('[stock_availability] 批次候选集失败: %s', exc)
            return []
        result = []
        for row in rows:
            result.append({
                'batch_id': row.get('batch_id'),
                'on_hand': _num(row.get('on_hand')),
                'reserved': _num(row.get('reserved')),
                'available': _num(row.get('available')),
                'expiry_date': row.get('expiry_date'),
            })
        return result

    def eligible_locations(self, org_id: Any, item_id: Any,
                           stock_status: Any = None,
                           segment: Optional[Dict[str, Any]] = None
                           ) -> List[Dict[str, Any]]:
        """按库位聚合的可用量（供 P3.5 库位决定；本册不接线）。"""
        statuses = _as_statuses(stock_status)
        placeholders, status_params = stock_status_policy.in_clause(statuses)
        seg = dict(segment or DEFAULT_SEGMENT)
        clause, seg_params = self._segment_clause(seg, prefix='')
        sql = (
            'SELECT location_id, '
            'COALESCE(SUM(qty_on_hand), 0) AS on_hand, '
            'COALESCE(SUM(qty_reserved), 0) AS reserved, '
            'COALESCE(SUM(qty_on_hand - qty_reserved), 0) AS available '
            'FROM %s WHERE org_id = ? AND item_id = ? '
            'AND stock_status IN (%s)' % (BAL_TABLE, placeholders)
            + clause
            + ' GROUP BY location_id '
              'HAVING COALESCE(SUM(qty_on_hand - qty_reserved), 0) > 0'
        )
        try:
            rows = self.ds.query(
                sql, [_to_int(org_id), _to_int(item_id)]
                + status_params + seg_params) or []
        except Exception as exc:  # noqa: BLE001
            logger.debug('[stock_availability] 库位候选集失败: %s', exc)
            return []
        return [{
            'location_id': row.get('location_id'),
            'on_hand': _num(row.get('on_hand')),
            'reserved': _num(row.get('reserved')),
            'available': _num(row.get('available')),
        } for row in rows]

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _segment_clause(self, segment: Dict[str, Any], prefix: str):
        sql = ' AND ' + ' AND '.join(
            '%s%s = ?' % (prefix, col) for col in SEGMENT_COLUMNS)
        params: List[Any] = [segment['stock_segment_type']]
        params.extend(_to_int(segment[col]) for col in SEGMENT_COLUMNS[1:])
        return sql, params

    @staticmethod
    def _scope_clause(location_id: int, batch_id: int):
        """location/batch 过滤：0 = 不限；预留的 NULL 视为不限定。"""
        sql = ''
        params: List[Any] = []
        if location_id:
            sql += ' AND (location_id IS NULL OR location_id = ?)'
            params.append(location_id)
        if batch_id:
            sql += ' AND (batch_id IS NULL OR batch_id = ?)'
            params.append(batch_id)
        return sql, params

    def _table_ready(self, table: str) -> bool:
        try:
            return bool(self.ds.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                [table]))
        except Exception:  # noqa: BLE001
            return False
