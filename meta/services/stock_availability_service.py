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

from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.batch_eligibility import build_predicate, resolve_sort, \
    remaining_shelf_life_days
from meta.core import stock_status_policy
from meta.core import stocking_type_policy
from meta.core.inventory_constants import (
    STATUS_OPEN, STATUS_PARTIALLY_FULFILLED)
from meta.services.stock_segment_service import DEFAULT_SEGMENT, SEGMENT_COLUMNS
from meta.core.coercion import as_int, as_float
from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

BAL_TABLE = MetadataResolver.table_name('inventory_balance', 'inventory_balances')
RESERVATION_TABLE = MetadataResolver.table_name('inventory_reservation', 'inventory_reservations')
BATCH_TABLE = MetadataResolver.table_name('batch', 'batches')

ACTIVE_STATUSES = (STATUS_OPEN, STATUS_PARTIALLY_FULFILLED)


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _parse_dt(value: Any) -> Optional[datetime]:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00')).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _num(value: Any) -> float:
    return as_float(value, default=0.0)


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
        self._columns: Optional[set] = None
        self._pickable_ready: Optional[bool] = None

    # ------------------------------------------------------------------
    # 聚合可用量
    # ------------------------------------------------------------------
    def available_qty(self, org_id: Any, item_id: Any,
                      stock_status: Any = None,
                      segment: Optional[Dict[str, Any]] = None,
                      location_id: Any = 0,
                      batch_id: Any = 0,
                      max_staleness_minutes: Any = None) -> Dict[str, float]:
        """段内可用量：on_hand − 活跃预留未核销。

        T25 门店冻结口径：`stock_display` / `stock_safety` / `quality_hold`
        等冻结预留同样落在 `inventory_reservations`，本函数统一扣减，
        门店与电商共用同一 ATS，不允许渠道各自拼 SQL。
        `max_staleness_minutes` 是门店库存快照最大容忍时延；
        快照（余额 updated_at）超时或缺失则可售量直接归零。
        """
        org = _to_int(org_id)
        item = _to_int(item_id)
        seg = dict(segment or DEFAULT_SEGMENT)
        statuses = _as_statuses(stock_status)
        loc = _to_int(location_id)
        batch = _to_int(batch_id)
        on_hand = self._sum_on_hand(org, item, statuses, seg, loc, batch)
        reserved = self._sum_active_reservations(org, item, seg, loc, batch)
        snapshot_stale = self._is_snapshot_stale(
            org, item, statuses, seg, loc, batch, max_staleness_minutes)
        available = on_hand - reserved
        if snapshot_stale:
            available = 0.0
        return {
            'on_hand': on_hand,
            'reserved': reserved,
            'available': available,
            'snapshot_stale': snapshot_stale,
        }

    def _is_snapshot_stale(self, org_id: int, item_id: int,
                           statuses: Iterable[str], segment: Dict[str, Any],
                           location_id: int, batch_id: int,
                           max_staleness_minutes: Any) -> bool:
        """余额快照新鲜度检查；未配置容忍时延时不判定。"""
        minutes = _num(max_staleness_minutes)
        if minutes <= 0:
            return False
        placeholders, status_params = stock_status_policy.in_clause(statuses)
        clause, params = self._segment_clause(segment, prefix='')
        scope_sql, scope_params = self._scope_clause(location_id, batch_id)
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT MAX(updated_at) AS last_at FROM %s '
                'WHERE org_id = ? AND item_id = ? '
                'AND stock_status IN (%s) ' % (BAL_TABLE, placeholders)
                + clause + scope_sql
                + self._pickable_clause('location_id'),
                [org_id, item_id] + status_params + params + scope_params)
        except Exception as exc:  # noqa: BLE001 - 无法判定时按过期处理
            logger.debug('[stock_availability] 快照新鲜度查询失败: %s', exc)
            return True
        last_at = _parse_dt(rows[0].get('last_at')) if rows else None
        if last_at is None:
            return True
        age_seconds = (datetime.now() - last_at).total_seconds()
        return age_seconds > minutes * 60

    def _sum_on_hand(self, org_id: int, item_id: int,
                     statuses: Iterable[str], segment: Dict[str, Any],
                     location_id: int, batch_id: int) -> float:
        placeholders, status_params = stock_status_policy.in_clause(statuses)
        clause, params = self._segment_clause(segment, prefix='')
        scope_sql, scope_params = self._scope_clause(location_id, batch_id)
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT COALESCE(SUM(qty_on_hand), 0) AS total FROM %s '
                'WHERE org_id = ? AND item_id = ? '
                'AND stock_status IN (%s) ' % (BAL_TABLE, placeholders)
                + clause + scope_sql
                + self._pickable_clause('location_id'),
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
        rows = tenant_scoped_query(
            self.ds,
            'SELECT COALESCE(SUM(qty_reserved - qty_fulfilled), 0) AS total '
            'FROM %s WHERE org_id = ? AND item_id = ? AND status IN (?, ?) '
            'AND (valid_to IS NULL OR valid_to > ?) '
            % RESERVATION_TABLE + clause + scope_sql
            + self._pickable_clause('location_id'),
            [org_id, item_id, STATUS_OPEN, STATUS_PARTIALLY_FULFILLED,
             MetaRepository.now()] + params + scope_params)
        return _num(rows[0].get('total')) if rows else 0.0

    # ------------------------------------------------------------------
    # 候选集（每批 / 每库位）
    # ------------------------------------------------------------------
    def eligible_batches(self, org_id: Any, item_id: Any,
                         stock_status: Any = None,
                         segment: Optional[Dict[str, Any]] = None,
                         location_id: Any = 0, *,
                         as_of: Any = None,
                         filters: Any = None,
                         sort_spec: Any = None,
                         min_remaining_shelf_life_days: Any = None,
                         allow_blocked: bool = False,
                         include_expired: bool = False,
                         include_zero_qty: bool = False,
                         limit: Optional[int] = None
                         ) -> List[Dict[str, Any]]:
        """候选批次的唯一公开读 API（SSOT: S1）。

        默认谓词：可用余额桶 + 未关批 + 质量 + 未过期 + 有可用量；
        排序默认 FEFO。返回项固定含 `batch_id / batch_no / grade_code /
        quality_status / expiry_date / qty_available / remaining_shelf_life_days`。
        """
        statuses = _as_statuses(stock_status)
        placeholders, status_params = stock_status_policy.in_clause(statuses)
        seg = dict(segment or DEFAULT_SEGMENT)
        seg_clause, seg_params = self._segment_clause(seg, prefix='b.')
        pred_sql, pred_params = build_predicate(
            as_of=as_of, allow_blocked=allow_blocked,
            include_expired=include_expired, include_zero_qty=True,
            min_remaining_shelf_life_days=min_remaining_shelf_life_days,
            filters=filters, batch_prefix='bt.', balance_prefix='b.')
        columns = self._batch_columns()
        extra_columns = ''
        if 'batch_no' in columns:
            extra_columns += 'bt.batch_no AS batch_no, '
        if 'grade_code' in columns:
            extra_columns += 'bt.grade_code AS grade_code, '
        if 'quality_status' in columns:
            extra_columns += 'bt.quality_status AS quality_status, '
        sql = (
            'SELECT bt.id AS batch_id, ' + extra_columns +
            'COALESCE(SUM(b.qty_on_hand), 0) AS on_hand, '
            'COALESCE(SUM(b.qty_reserved), 0) AS reserved, '
            'COALESCE(SUM(b.qty_on_hand - b.qty_reserved), 0) AS available, '
            'bt.expiry_date AS expiry_date '
            'FROM %s bt JOIN %s b ON b.batch_id = bt.id '
            'WHERE b.org_id = ? AND b.item_id = ? '
            'AND b.stock_status IN (%s)' % (BATCH_TABLE, BAL_TABLE,
                                            placeholders)
            + seg_clause
            + ' AND ' + pred_sql
            + self._pickable_clause('b.location_id')
            + ' AND bt.item_id = ? AND bt.org_id = ?'
        )
        params: List[Any] = ([_to_int(org_id), _to_int(item_id)]
                             + status_params + seg_params + pred_params
                             + [_to_int(item_id), _to_int(org_id)])
        if _to_int(location_id):
            sql += ' AND b.location_id = ?'
            params.append(_to_int(location_id))
        sql += ' GROUP BY bt.id'
        if not include_zero_qty:
            sql += (' HAVING COALESCE(SUM(b.qty_on_hand - b.qty_reserved), 0)'
                    ' > 0')
        sql += ' ORDER BY ' + resolve_sort(sort_spec, 'bt.')
        if limit is not None and _to_int(limit) > 0:
            sql += ' LIMIT ?'
            params.append(_to_int(limit))
        try:
            rows = tenant_scoped_query(self.ds, sql, params) or []
        except Exception as exc:  # noqa: BLE001 - 表未建时无候选
            logger.debug('[stock_availability] 批次候选集失败: %s', exc)
            return []
        result = []
        for row in rows:
            available = _num(row.get('available'))
            result.append({
                'batch_id': row.get('batch_id'),
                'batch_no': row.get('batch_no'),
                'grade_code': row.get('grade_code'),
                'quality_status': row.get('quality_status'),
                'expiry_date': row.get('expiry_date'),
                'on_hand': _num(row.get('on_hand')),
                'reserved': _num(row.get('reserved')),
                'available': available,
                'qty_available': available,
                'remaining_shelf_life_days': remaining_shelf_life_days(
                    row.get('expiry_date'), as_of),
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
            + self._pickable_clause('location_id')
            + ' GROUP BY location_id '
              'HAVING COALESCE(SUM(qty_on_hand - qty_reserved), 0) > 0'
        )
        try:
            rows = tenant_scoped_query(
                self.ds,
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
    def _pickable_clause(self, column: str) -> str:
        """P1-a ⑤：可用量/ATP 按库位用途过滤（仅 standard / line_side）。

        无 ``locations.stocking_type`` 列（旧库 / 最小测试库）时返回空串，
        保持既有行为，不打断存量测试与升级窗口。
        """
        if self._pickable_ready is None:
            self._pickable_ready = stocking_type_policy.supports_stocking_type(
                self.ds)
        if not self._pickable_ready:
            return ''
        return ' AND ' + stocking_type_policy.pickable_sql(column, self.ds)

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

    def _batch_columns(self) -> set:
        """批次表实际列集合（精简夹具可能缺 grade_code 等可选列）。"""
        if self._columns is None:
            try:
                rows = self.ds.query("PRAGMA table_info('%s')" % BATCH_TABLE)
                self._columns = {row.get('name') for row in rows or []}
            except Exception:  # noqa: BLE001 - PRAGMA 不可用时保守处理
                self._columns = set()
        return self._columns
