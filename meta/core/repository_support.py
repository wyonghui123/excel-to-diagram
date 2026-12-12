# -*- coding: utf-8 -*-
"""行读写骨架 —— 按 id 取行 / 按外键取子行 / 列与表存在性。

口径（Spec FR-003）:
- core 不定义业务异常与错误码：异常类型、字段名、规则码由调用方注入。
- 只做查询骨架，不做字段校验、不提交事务、不拼接业务 SQL 片段。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Union

from meta.core.coercion import is_blank

#: 错误文案：固定字符串，或延迟求值（需要拼接 row_id 时用）
Message = Union[str, Callable[[], str]]


def _render(message: Message) -> str:
    return message() if callable(message) else message


def require_row(data_source, table: str, row_id: Any, *, error: type, field: str,
                not_found: Message, blank: Optional[Message] = None,
                **error_kwargs: Any) -> Dict[str, Any]:
    """按 id 取一行；查无时抛 `error(<not_found>, field_name=field, **error_kwargs)`。

    Args:
        blank: 给定时先判空（空则抛 `error(<blank>, ...)`）；None 表示不判空，
            保持只「查无才抛」的既有语义。
    """
    if blank is not None and is_blank(row_id):
        raise error(_render(blank), field_name=field, **error_kwargs)
    rows = data_source.query('SELECT * FROM %s WHERE id = ?' % table, [row_id])
    if not rows:
        raise error(_render(not_found), field_name=field, **error_kwargs)
    return rows[0]


def load_children(data_source, table: str, fk_column: str, fk_value: Any,
                  *, order_by: str = 'id') -> List[Dict[str, Any]]:
    """按外键取子行列表；`order_by=''` 表示不排序。"""
    sql = 'SELECT * FROM %s WHERE %s = ?' % (table, fk_column)
    if order_by:
        sql += ' ORDER BY %s' % order_by
    return data_source.query(sql, [fk_value]) or []


def column_exists(data_source, table: str, column: str) -> bool:
    """表是否存在该列；表缺失或库不可读时返回 False。"""
    try:
        rows = data_source.query('PRAGMA table_info(%s)' % table)
    except Exception:  # noqa: BLE001 - 表不存在 / 精简夹具视为无该列
        return False
    for row in rows:
        name = row.get('name') if isinstance(row, dict) else row[1]
        if name == column:
            return True
    return False


def table_exists(data_source, table: str) -> bool:
    """表或视图是否存在；表缺失 / 库不可读 / 精简夹具无 `sqlite_master` 时 False。

    查 `sqlite_master`（表名参数化，不做字符串拼接）；兼容两类入参：
    带 `.query` 的数据源适配器，与原生 sqlite 连接 / 游标（`.execute`）。
    """
    sql = ("SELECT name FROM sqlite_master "
           "WHERE type IN ('table', 'view') AND name = ?")
    try:
        if hasattr(data_source, 'query'):
            return bool(data_source.query(sql, [table]))
        return bool(data_source.execute(sql, [table]).fetchall())
    except Exception:  # noqa: BLE001 - 表不存在 / 精简夹具视为无该表
        return False


__all__ = ['require_row', 'load_children', 'column_exists', 'table_exists']
