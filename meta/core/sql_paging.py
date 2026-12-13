# -*- coding: utf-8 -*-
"""SQL 分页内核：把「COUNT 总数 + LIMIT/OFFSET 取页」两段式收口。

为什么需要：
    领域层十余个文件各自复制同样的两段式分页，且 COUNT 行的取值方式分裂成
    三种（元组 ``[0]`` / 字典 ``['n']`` / ``[0][0]``）。本模块只统一
    「COUNT 取值 + 参数拼接顺序」，**SQL 文本与 ORDER BY 仍由调用方持有**：
    各域列集合、排序口径、WHERE 拼装各不相同，强行模板化会变成拼接业务 SQL。

不接管的事：
    不做 page/page_size 的合法性校验（属 API 层 ``query_spec``）；
    不自动追加 LIMIT/OFFSET 以外的任何子句。
"""
from typing import Any, Iterable, List, Optional, Sequence, Tuple


def first_value(row: Any) -> Any:
    """取单行首列值，兼容 dict / sqlite3.Row / 元组三类行工厂。"""
    if row is None:
        return None
    if isinstance(row, dict):
        return next(iter(row.values()), None)
    if callable(getattr(row, 'keys', None)):
        try:
            return next(iter(dict(row).values()), None)
        except (TypeError, ValueError):
            return None
    try:
        return row[0]
    except (IndexError, KeyError, TypeError):
        return None


def count_value(data_source, sql: str,
                params: Optional[Iterable[Any]] = None) -> int:
    """执行单列 COUNT 查询并归一为 int；无行或 NULL 记为 0。"""
    rows = data_source.query(sql, list(params or []))
    return int(first_value(rows[0] if rows else None) or 0)


def page_query(data_source, count_sql: str, rows_sql: str,
               params: Optional[Sequence[Any]] = None, *,
               limit: int, offset: int) -> Tuple[int, List[Any]]:
    """两段式分页查询，返回 ``(total, rows)``。

    Args:
        count_sql: 形如 ``SELECT COUNT(*) ...`` 的单列查询
        rows_sql: 已带 ``ORDER BY ... LIMIT ? OFFSET ?`` 的取页查询
        params: 两段共用的绑定参数（不含 limit / offset）
        limit / offset: 取页参数，按占位符顺序追加在 ``params`` 之后

    Returns:
        ``(总数, 当前页行)``；``rows`` 原样返回数据源行对象（不转 dict），
        由调用方决定是否做列投影，保持与各站点原行为一致。
    """
    params = list(params or [])
    total = count_value(data_source, count_sql, params)
    rows = data_source.query(rows_sql, params + [limit, offset])
    return total, list(rows)