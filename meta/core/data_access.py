# -*- coding: utf-8 -*-
"""[P8-B4] 数据访问原语：租户作用域只读查询 / 服务层事务包裹。

口径：
- 作用域判定唯一真源仍是 `tenant_sql_guard.apply_tenant_scope`
  （内部走 `is_tenant_scoped`），本模块只做「加谓词 → 执行」；
- 不拼接业务 SQL 片段、不吞异常（异常语义由调用方保留）；
- `atomic` 对未实现 `transaction()` 的数据源透传，嵌套调用由数据源自行透传。
"""
from contextlib import contextmanager
from typing import Any, Dict, Iterable, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

__all__ = ['scoped_query', 'atomic']


def scoped_query(data_source, table: str, sql: str,
                 params: Optional[Iterable[Any]] = None
                 ) -> List[Dict[str, Any]]:
    """单表只读查询追加租户谓词（列探针 fail-open：旧库 / 替身保持原行为）。"""
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, list(params or []), table, data_source=data_source)
    return data_source.query(scoped_sql, list(scoped_params))


@contextmanager
def atomic(data_source):
    """数据源实现 `transaction()` 时进入事务，否则透传。"""
    txn = getattr(data_source, 'transaction', None)
    if txn is None:
        yield
        return
    with txn():
        yield