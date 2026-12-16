# -*- coding: utf-8 -*-
"""逆向单据：源行已消费量（通用查询）。

销售退货与采购退货共用同一口径：**同一来源行**在逆向单据中已登记的数量，
用于「累计不得超过可退量」校验（销售 R-RV-5 / 采购 R-RV-19）。

绑定统一交付对象（`deliveries` / `delivery_lines`）；`receipts` 视图只是兼容层，
不再作为写入或统计真源。

口径由契约 `limit.basis` 决定：
  · posted       —— 只算已过账（草稿不占额度，默认）
  · posted+draft —— 草稿也占额度
"""

from __future__ import annotations

from typing import Any, Optional

from meta.core.tenant_sql_guard import tenant_condition

HEADER_TABLE = 'deliveries'
LINE_TABLE = 'delivery_lines'

#: limit.basis → 计入的状态集合
BASIS_STATUSES = {
    'posted': ('posted',),
    'posted+draft': ('draft', 'posted'),
}


def statuses_for_basis(basis: Optional[str]) -> tuple:
    """把契约 `limit.basis` 映射为状态集合（缺省只算已过账）。"""
    return BASIS_STATUSES.get(basis or 'posted', BASIS_STATUSES['posted'])


def consumed_qty_for_source_line(ds, source_line_id: Any,
                                 source_doc_type: Any = None,
                                 exclude_line_id: Any = None,
                                 basis: Optional[str] = None,
                                 item_id: Any = None) -> float:
    """同一来源行在逆向单据中已登记的数量合计。

    参数:
        ds: 数据源（需提供 `query(sql, params)`）
        source_line_id: 来源单据行 id
        source_doc_type: 来源单据类型；为空时不按类型过滤
        exclude_line_id: 需排除的行 id（校验更新中的本行）
        basis: 契约 `limit.basis`；`posted` 只算已过账，`posted+draft` 含草稿
        item_id: 契约 `limit.group_by` 含 item_id 时的附加聚合键
    """
    if source_line_id is None or source_line_id == '':
        return 0.0
    statuses = statuses_for_basis(basis)
    placeholders = ', '.join('?' for _ in statuses)
    sql = ('SELECT COALESCE(SUM(l.arrived_qty), 0) AS qty '
           'FROM %s l JOIN %s r ON r.id = l.delivery_id '
           'WHERE l.source_line_id = ? '
           'AND r.status IN (%s)' % (LINE_TABLE, HEADER_TABLE, placeholders))
    params = [source_line_id, *statuses]
    for alias, table in (('l', LINE_TABLE), ('r', HEADER_TABLE)):
        t_sql, t_params = tenant_condition(table, ds, column_prefix=alias + '.')
        if t_sql:
            sql += ' AND ' + t_sql
            params.extend(t_params)
    if source_doc_type:
        sql += ' AND r.source_doc_type = ?'
        params.append(source_doc_type)
    if exclude_line_id is not None and exclude_line_id != '':
        sql += ' AND l.id <> ?'
        params.append(exclude_line_id)
    if item_id is not None and item_id != '':
        sql += ' AND l.item_id = ?'
        params.append(item_id)
    rows = ds.query(sql, params)
    return float(rows[0].get('qty') or 0) if rows else 0.0
