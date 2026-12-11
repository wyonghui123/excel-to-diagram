# -*- coding: utf-8 -*-
"""MTO 完工-发运影子比对（P0.5，D1 转正前置）。

依据: docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §7 D1 / §9

职责（只读）：
  1. 在生产工单（source_demand_type='sales_order_schedule'）窗口内，
     比对「完工入库量」与「已发运量」；
  2. 输出逐单判定与汇总，为 B2（完工入库转正）评估影响面；
  3. **不写任何业务表**：不建任务、不发事件、不调账、不落快照。

口径：
  · 完工量 = 以该工单为来源的收货单（deliveries.source_doc_type='work_order'）
    已过账行的净收数量之和（posted_qty，已扣拒收）；
  · 发运量 = 工单计划行（work_orders.source_demand_id）上的出站交付行已发运数量
    （delivery_lines.shipped_qty）之和；退货走反向入库，不计入；
  · 窗口 = work_orders.created_at >= as_of - window_days（默认 30 天）；
  · 容差 = 发运量超出完工量不超过 tolerance（默认 0）视为可解释。
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

ACTION_SHADOW_COMPARE = 'fulfillment.completion_shadow_compare'

STATUS_OK = 'ok'
STATUS_OVER_SHIPPED = 'over_shipped'
STATUS_SHIPPED_WITHOUT_COMPLETION = 'shipped_without_completion'
STATUS_COMPLETED_NOT_SHIPPED = 'completed_not_shipped'
STATUS_NO_ACTIVITY = 'no_activity'

EPS = 1e-6

DEFAULT_WINDOW_DAYS = 30
DEFAULT_LIMIT = 500


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _placeholders(count: int) -> str:
    return ','.join('?' for _ in range(count))


def _window_start(as_of: str, window_days: int) -> str:
    start = datetime.strptime(as_of, '%Y-%m-%d').date() - timedelta(
        days=int(window_days))
    return '%s 00:00:00' % start.isoformat()


def _classify(completed: float, shipped: float, tolerance: float) -> str:
    if completed <= EPS and shipped <= EPS:
        return STATUS_NO_ACTIVITY
    if shipped > EPS and completed <= EPS:
        return STATUS_SHIPPED_WITHOUT_COMPLETION
    if shipped > completed + tolerance + EPS:
        return STATUS_OVER_SHIPPED
    if shipped <= EPS:
        return STATUS_COMPLETED_NOT_SHIPPED
    return STATUS_OK


def _load_work_orders(ds: Any, since: str, limit: int,
                      include_cancelled: bool) -> List[Dict[str, Any]]:
    cond, params = tenant_condition('work_orders', ds)
    params = [since] + params
    where = [
        "source_demand_type = 'sales_order_schedule'",
        'created_at >= ?',
    ]
    if not include_cancelled:
        where.append("(status IS NULL OR status <> 'Cancelled')")
    if cond:
        where.append(cond)
    sql = (
        'SELECT id, work_order_no, status, planned_qty, item_id, '
        'source_demand_type, source_demand_id, created_at '
        'FROM work_orders WHERE %s '
        'ORDER BY created_at DESC, id DESC LIMIT ?' % ' AND '.join(where))
    params.append(limit)
    return ds.query(sql, params)


def _completed_by_work_order(
        ds: Any, work_order_ids: List[int]) -> Dict[int, float]:
    if not work_order_ids:
        return {}
    cond_d, params_d = tenant_condition('deliveries', ds, column_prefix='d.')
    cond_l, params_l = tenant_condition(
        'delivery_lines', ds, column_prefix='l.')
    where = [
        "d.source_doc_type = 'work_order'",
        "d.status = 'posted'",
        "(d.cancelled_at IS NULL OR d.cancelled_at = '')",
        "(d.reversed_at IS NULL OR d.reversed_at = '')",
        "(l.status IS NULL OR l.status <> 'cancelled')",
        'd.source_doc_id IN (%s)' % _placeholders(len(work_order_ids)),
    ]
    if cond_d:
        where.append(cond_d)
    if cond_l:
        where.append(cond_l)
    sql = (
        'SELECT d.source_doc_id AS work_order_id, '
        'COALESCE(SUM(COALESCE(l.posted_qty, 0)), 0) AS qty '
        'FROM deliveries d JOIN delivery_lines l ON l.delivery_id = d.id '
        'WHERE %s GROUP BY d.source_doc_id' % ' AND '.join(where))
    rows = ds.query(
        sql, list(work_order_ids) + params_d + params_l)
    return {int(r['work_order_id']): float(r['qty'] or 0) for r in rows}


def _shipped_by_schedule(
        ds: Any, schedule_ids: List[int]) -> Dict[int, float]:
    if not schedule_ids:
        return {}
    cond_d, params_d = tenant_condition('deliveries', ds, column_prefix='d.')
    cond_l, params_l = tenant_condition(
        'delivery_lines', ds, column_prefix='l.')
    where = [
        "d.direction = 'outbound'",
        "d.doc_type <> 'sales_return'",
        "(d.status IS NULL OR d.status NOT IN ('cancelled', 'reversed'))",
        "(d.cancelled_at IS NULL OR d.cancelled_at = '')",
        "(d.reversed_at IS NULL OR d.reversed_at = '')",
        "(l.status IS NULL OR l.status <> 'cancelled')",
        'l.schedule_id IN (%s)' % _placeholders(len(schedule_ids)),
    ]
    if cond_d:
        where.append(cond_d)
    if cond_l:
        where.append(cond_l)
    sql = (
        'SELECT l.schedule_id AS schedule_id, '
        'COALESCE(SUM(COALESCE(l.shipped_qty, 0)), 0) AS qty '
        'FROM deliveries d JOIN delivery_lines l ON l.delivery_id = d.id '
        'WHERE %s GROUP BY l.schedule_id' % ' AND '.join(where))
    rows = ds.query(sql, list(schedule_ids) + params_d + params_l)
    return {int(r['schedule_id']): float(r['qty'] or 0) for r in rows}


def _row(wo: Dict[str, Any], completed_qty: float, shipped_qty: float,
         tolerance: float) -> Dict[str, Any]:
    verdict = _classify(completed_qty, shipped_qty, tolerance)
    return {
        'work_order_id': wo['id'],
        'work_order_no': wo.get('work_order_no'),
        'work_order_status': wo.get('status'),
        'item_id': wo.get('item_id'),
        'planned_qty': float(wo.get('planned_qty') or 0),
        'schedule_id': wo.get('source_demand_id'),
        'completed_qty': completed_qty,
        'shipped_qty': shipped_qty,
        'over_shipped_qty': round(max(shipped_qty - completed_qty, 0), 6),
        'verdict': verdict,
    }


def compare_work_order(ds: Any, work_order_id: int,
                       tolerance: float = 0.0) -> Optional[Dict[str, Any]]:
    """单工单影子比对（只读）。工单不存在或非计划行来源时返回 None。"""
    cond, params = tenant_condition('work_orders', ds)
    where = ['id = ?']
    if cond:
        where.append(cond)
    rows = ds.query(
        'SELECT id, work_order_no, status, planned_qty, item_id, '
        'source_demand_type, source_demand_id, created_at '
        'FROM work_orders WHERE %s' % ' AND '.join(where),
        [work_order_id] + params)
    if not rows:
        return None
    wo = rows[0]
    if wo.get('source_demand_type') != 'sales_order_schedule':
        return None
    completed = _completed_by_work_order(ds, [work_order_id]).get(
        int(work_order_id), 0.0)
    shipped = 0.0
    if wo.get('source_demand_id') is not None:
        shipped = _shipped_by_schedule(
            ds, [int(wo['source_demand_id'])]).get(
                int(wo['source_demand_id']), 0.0)
    return _row(wo, completed, shipped, tolerance)


def run_shadow(ds: Any = None, *, as_of: str = None, window_days: int = None,
               tolerance: float = 0.0, limit: int = None,
               include_cancelled: bool = False) -> Dict[str, Any]:
    """窗口内全量只读比对，返回逐单判定 + 汇总。"""
    if ds is None:
        ds = _get_ds()
    as_of = as_of or date.today().isoformat()
    window_days = DEFAULT_WINDOW_DAYS if window_days is None else window_days
    limit = DEFAULT_LIMIT if limit is None else int(limit)
    since = _window_start(as_of, window_days)

    work_orders = _load_work_orders(ds, since, limit, include_cancelled)
    work_order_ids = [int(wo['id']) for wo in work_orders]
    schedule_ids = sorted({
        int(wo['source_demand_id']) for wo in work_orders
        if wo.get('source_demand_id') is not None})

    completed_map = _completed_by_work_order(ds, work_order_ids)
    shipped_map = _shipped_by_schedule(ds, schedule_ids)

    items = []
    for wo in work_orders:
        wo_id = int(wo['id'])
        schedule_id = wo.get('source_demand_id')
        shipped = shipped_map.get(int(schedule_id), 0.0) \
            if schedule_id is not None else 0.0
        items.append(_row(wo, completed_map.get(wo_id, 0.0), shipped,
                          tolerance))

    by_verdict: Dict[str, int] = {}
    for item in items:
        by_verdict[item['verdict']] = by_verdict.get(item['verdict'], 0) + 1

    total_completed = round(sum(i['completed_qty'] for i in items), 6)
    total_shipped = round(sum(i['shipped_qty'] for i in items), 6)
    return {
        'success': True,
        'message': '',
        'data': {
            'action': ACTION_SHADOW_COMPARE,
            'as_of': as_of,
            'window_days': int(window_days),
            'window_start': since,
            'tolerance': tolerance,
            'work_orders': len(items),
            'total_completed_qty': total_completed,
            'total_shipped_qty': total_shipped,
            'over_shipped_qty': round(
                sum(i['over_shipped_qty'] for i in items), 6),
            'by_verdict': by_verdict,
            'items': items,
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description='MTO 完工-发运影子比对（只读，不写业务表）')
    parser.add_argument('--as-of', default=None, help='截止日期 YYYY-MM-DD')
    parser.add_argument('--window-days', type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument('--tolerance', type=float, default=0.0)
    parser.add_argument('--limit', type=int, default=DEFAULT_LIMIT)
    parser.add_argument('--include-cancelled', action='store_true')
    args = parser.parse_args(argv)
    result = run_shadow(
        as_of=args.as_of, window_days=args.window_days,
        tolerance=args.tolerance, limit=args.limit,
        include_cancelled=args.include_cancelled)
    print(json.dumps(result['data'], ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())