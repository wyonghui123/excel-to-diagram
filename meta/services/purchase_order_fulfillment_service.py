# -*- coding: utf-8 -*-
"""采购订单履约状态 —— 到货计划行 / 收货量 → 订单行 → 订单抬头的派生回写。

依据:
  docs/specs/spec-purchase-order-object-model-2026-11-01.md §3（头字段 36/37）
      / §4（行字段 27/28）/ §10.4（计划行状态机）
  docs/specs/spec-receipt-object-model-2026-11-01.md §6 步 4 / §8.1

口径:
  · 行：只看未作废的计划行（`delivery` 与 `service` 都算；`service` 收货即验收，
    对应 R-RC-14）。已收量取计划行 `received_qty` 缓存之和；
    `received_total >= 行 qty`，或计划行全部 `completed` 且无 `planned/confirmed`
    （短收结案），行即 `received`。
    无有效计划行时：非交付相关行（`delivery_relevant=0`，如服务 / 费用 / 文本）
    视为 `closed`，不参与履约，避免整单被卡在 `open`；交付相关行仍为 `open`。
    `status='cancelled'` 的行一律 `closed`，不参与抬头聚合。
  · 抬头：只看 active 行（`status <> 'cancelled'`）。
    无行 → `open`；无 active 行 → `closed`；
    active 行全 `received / closed` → `received`（抬头自身 `status='closed'` 时为 `closed`）；
    有任一 `received` 或 `partially_received` → `partially_received`；否则 `open`。

约束:
  · INV-1 唯一写入口：本服务是采购订单 `fulfillment_status` 的唯一写入方，
    收货服务、拦截器、前端一律不得直接写该字段。
  · INV-2 派生顺序：行先写、抬头后写（`recompute_order` 内部即此顺序）。
  · 事务边界由调用方控制（与 `SalesOrderFulfillmentService` 同构，本服务不自行开事务）。
  · 幂等：同输入必同输出；状态值变化才写状态，无变化只刷新 `fulfillment_derived_at`
    （作为巡检「陈旧数据」的水位），不动 `updated_at`。

派生编排（行状态 / 抬头状态 / 写入语义）已收敛到 CAP-29 内核
`meta.core.derived_rollup`，本服务只声明口径与取数 SQL。
覆写 `_load_order` / `_fetch_line_stats` 即可注入测试数据。
"""

import logging
from typing import Any, Dict, List, Optional

from meta.core.derived_rollup import (
    RollupSpec,
    apply_line,
    recompute as rollup_recompute,
    recompute_all as rollup_recompute_all,
)
from meta.core.guard_support import is_empty as _blank
from meta.core.coercion import as_float
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)


def _table_name(entity: str, fallback: str) -> str:
    """表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_table_name(entity) or fallback


def _order_table() -> str:
    return _table_name('purchase_order', 'purchase_orders')


def _line_table() -> str:
    return _table_name('purchase_order_line', 'purchase_order_lines')


def _schedule_table() -> str:
    return _table_name('purchase_order_schedule', 'purchase_order_schedules')


def _type_table() -> str:
    return _table_name('type_definition', 'type_definitions')


LINE_STATUS_CANCELLED = 'cancelled'
ORDER_STATUS_CLOSED = 'closed'
SCHEDULE_STATUS_CANCELLED = 'cancelled'
SCHEDULE_STATUS_COMPLETED = 'completed'
SCHEDULE_STATUS_PENDING = ('planned', 'confirmed')

FULFILL_OPEN = 'open'
FULFILL_PARTIAL = 'partially_received'
FULFILL_DONE = 'received'
FULFILL_CLOSED = 'closed'

FULFILLMENT_FIELD = 'fulfillment_status'


def _num(value: Any) -> float:
    return as_float(value, default=0.0)


class PurchaseOrderFulfillmentService:
    """采购订单履约状态派生与回写（行 / 抬头 / 全量）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def _spec(self) -> RollupSpec:
        """本单据的派生规格（钩子绑定实例方法，保留单测覆写能力）。"""
        return RollupSpec(
            header_table=_order_table(),
            line_table=_line_table(),
            parent_field='order_id',
            header_fields=(),
            status_field=FULFILLMENT_FIELD,
            line_status_field=FULFILLMENT_FIELD,
            derive_line=self._line_status,
            derive_header=self._derive_order_updates,
            load_header=lambda ds, spec, header_id: self._load_order(header_id),
            fetch_lines=lambda ds, spec, header_id: self._fetch_line_stats(
                'l.order_id = ?', [header_id]),
        )

    # ---------------- 行 ----------------

    def recompute_line(self, line_id: Any) -> Optional[str]:
        """重算单行并落库，返回新状态；行不存在返回 None。"""
        if _blank(line_id):
            return None
        rows = self._fetch_line_stats('l.id = ?', [line_id])
        if not rows:
            return None
        return apply_line(self.ds, self._spec(), rows[0])

    # ---------------- 抬头（含所有行） ----------------

    def recompute_order(self, order_id: Any) -> Optional[str]:
        """重算该订单所有行 + 抬头，返回抬头新状态；订单不存在返回 None。"""
        if _blank(order_id):
            return None
        updates = rollup_recompute(self.ds, self._spec(), order_id)
        if updates is None:
            return None
        return updates.get(FULFILLMENT_FIELD)

    # ---------------- 全量重算 ----------------

    def recompute_all(self, batch_size: int = 500) -> Dict[str, int]:
        """幂等全量重算（巡检 / 修复入口）。"""
        stats = rollup_recompute_all(
            self.ds, self._spec(), batch_size=batch_size)
        return {'orders': stats['headers'],
                'lines_written': stats['lines_written'],
                'orders_written': stats['headers_written']}

    # ---------------- 派生规则 ----------------

    @staticmethod
    def _line_status(row: Dict[str, Any]) -> str:
        """单行履约状态（见模块 docstring 口径）。"""
        if row.get('status') == LINE_STATUS_CANCELLED:
            return FULFILL_CLOSED
        if not row.get('active_cnt'):
            return FULFILL_OPEN if row.get('delivery_relevant', 1) else FULFILL_CLOSED

        line_qty = _num(row.get('qty'))
        received_total = _num(row.get('received_total'))
        if line_qty > 0 and received_total >= line_qty:
            return FULFILL_DONE
        if row.get('done_cnt') and not row.get('pending_cnt'):
            return FULFILL_DONE
        if row.get('received_any') or row.get('done_cnt'):
            return FULFILL_PARTIAL
        return FULFILL_OPEN

    @staticmethod
    def _order_status(lines: List[Dict[str, Any]], order_closed: bool = False) -> str:
        """抬头履约状态（见模块 docstring 口径）。"""
        if not lines:
            return FULFILL_OPEN
        active = [x for x in lines if x.get('status') != LINE_STATUS_CANCELLED]
        if not active:
            return FULFILL_CLOSED
        done = sum(1 for x in active
                   if x.get('fulfillment_status') in (FULFILL_DONE, FULFILL_CLOSED))
        if done == len(active):
            return FULFILL_CLOSED if order_closed else FULFILL_DONE
        if done:
            return FULFILL_PARTIAL
        partial = sum(1 for x in active
                      if x.get('fulfillment_status') == FULFILL_PARTIAL)
        return FULFILL_PARTIAL if partial else FULFILL_OPEN

    def _derive_order_updates(self, order: Dict[str, Any],
                              lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        """抬头派生值（CAP-29 `derive_header` 钩子）。"""
        return {FULFILLMENT_FIELD: self._order_status(
            lines, order.get('status') == ORDER_STATUS_CLOSED)}

    # ---------------- 查询（可覆写，便于单测注入） ----------------

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        table = _order_table()
        clause, extra = tenant_condition(table, self.ds)
        sql = ('SELECT id, status, fulfillment_status FROM %s WHERE id = ?'
               % table)
        params = [order_id]
        if clause:
            sql += ' AND ' + clause
            params += extra
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _fetch_line_stats(self, where: str, params: list) -> List[Dict[str, Any]]:
        """单条 SQL 聚合每行的计划行统计（禁止逐行查询）。"""
        line_table = _line_table()
        type_table = _type_table()
        schedule_table = _schedule_table()
        line_clause, line_extra = tenant_condition(
            line_table, self.ds, column_prefix='l.')
        type_clause, type_extra = tenant_condition(
            type_table, self.ds, column_prefix='t.')
        schedule_clause, schedule_extra = tenant_condition(
            schedule_table, self.ds, column_prefix='s.')
        type_on = ' AND ' + type_clause if type_clause else ''
        schedule_on = ' AND ' + schedule_clause if schedule_clause else ''
        where_sql = where
        if line_clause:
            where_sql += ' AND ' + line_clause
        sql = (
            'SELECT l.id, l.order_id, l.status, l.fulfillment_status, l.qty, '
            '       t.delivery_relevant AS delivery_relevant, '
            '       COALESCE(SUM(CASE WHEN s.status = ? THEN 1 ELSE 0 END), 0) '
            '           AS done_cnt, '
            '       COALESCE(SUM(CASE WHEN s.status IN (?, ?) THEN 1 ELSE 0 END), 0) '
            '           AS pending_cnt, '
            '       COALESCE(SUM(CASE WHEN s.status <> ? THEN 1 ELSE 0 END), 0) '
            '           AS active_cnt, '
            '       COALESCE(SUM(CASE WHEN s.status <> ? '
            '                    THEN COALESCE(s.received_qty, 0) ELSE 0 END), 0) '
            '           AS received_total, '
            '       COALESCE(MAX(CASE WHEN s.status <> ? '
            '                    AND COALESCE(s.received_qty, 0) > 0 '
            '                    THEN 1 ELSE 0 END), 0) AS received_any '
            'FROM %s l '
            'LEFT JOIN %s t ON t.id = l.line_type_id'
            % (line_table, type_table)
        )
        sql += type_on
        sql += ' LEFT JOIN %s s ON s.line_id = l.id' % schedule_table
        sql += schedule_on
        sql += (
            ' WHERE %s '
            'GROUP BY l.id, l.order_id, l.status, l.fulfillment_status, l.qty, '
            '         t.delivery_relevant'
            % where_sql
        )
        args = [SCHEDULE_STATUS_COMPLETED, SCHEDULE_STATUS_PENDING[0],
                SCHEDULE_STATUS_PENDING[1], SCHEDULE_STATUS_CANCELLED,
                SCHEDULE_STATUS_CANCELLED, SCHEDULE_STATUS_CANCELLED]
        rows = self.ds.query(
            sql, args + list(type_extra) + list(schedule_extra)
            + list(params) + list(line_extra))
        for row in rows:
            if row.get('delivery_relevant') is None:
                row['delivery_relevant'] = True
        return rows
