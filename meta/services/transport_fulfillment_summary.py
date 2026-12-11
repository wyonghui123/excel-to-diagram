# -*- coding: utf-8 -*-
"""履约维度只读聚合（阶段 A3）。

口径与 `shipment_service._refresh_schedule_delivery` **完全一致**：
`SUM(COALESCE(shipped_qty, planned_qty))`，行状态 `shipped / delivered / closed`（物理值，
不认视图别名 `delivered ⇄ arrived`，见 spec §0.5.3）。

本模块只读：不提供任何 INSERT / UPDATE / DELETE 入口。
"""

from typing import Any, Dict, Iterable, List

from meta.core.tenant_sql_guard import tenant_condition

#: 计入交付量的行状态（物理值）
DELIVERED_STATUSES = ('shipped', 'delivered', 'closed')


def summarize_by_delivery(ds: Any, tenant_id: Any = None,
                          delivery_ids: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    """按履约行聚合指定交货单的实发量。

    :param ds: 数据源（`query` 接口）
    :param tenant_id: 租户（走 `tenant_condition`，不拼裸 SQL）
    :param delivery_ids: 限域的交货单 id；空集合直接返回空列表（不做全表扫描）
    :return: `[{fulfillment_line_id, fulfillment_no, item_id, shipped_qty, line_count}]`
    """
    ids = [int(i) for i in delivery_ids if i is not None]
    if not ids:
        return []
    scope, params = tenant_condition('delivery_lines', ds, tenant_id, column_prefix='dl.')
    where = ['dl.delivery_id IN (%s)' % ', '.join('?' * len(ids)),
             "dl.status IN (%s)" % ', '.join('?' * len(DELIVERED_STATUSES))]
    if scope:
        where.append(scope)
    sql = (
        'SELECT dl.fulfillment_line_id AS fulfillment_line_id, '
        '       fl.fulfillment_line_no AS fulfillment_no, '
        '       dl.item_id AS item_id, '
        '       SUM(COALESCE(dl.shipped_qty, dl.planned_qty)) AS shipped_qty, '
        '       COUNT(1) AS line_count '
        '  FROM delivery_lines dl '
        '  JOIN fulfillment_order_lines fl ON fl.id = dl.fulfillment_line_id '
        '  JOIN fulfillment_orders fo ON fo.id = fl.fulfillment_order_id '
        ' WHERE %s '
        ' GROUP BY dl.fulfillment_line_id, fl.fulfillment_line_no, dl.item_id '
        ' ORDER BY dl.fulfillment_line_id' % ' AND '.join(where))
    rows = ds.query(sql, ids + list(DELIVERED_STATUSES) + list(params))
    return [{'fulfillment_line_id': int(row['fulfillment_line_id']),
             'fulfillment_no': row['fulfillment_no'],
             'item_id': row['item_id'],
             'shipped_qty': float(row['shipped_qty'] or 0),
             'line_count': int(row['line_count'] or 0)}
            for row in rows]