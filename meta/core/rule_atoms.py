# -*- coding: utf-8 -*-
"""规则谓词白名单原子（spec-rule-model-business-consolidation §4.2 / R4）。

在规则表达式（validation / constraint 的 condition / action）中新增两个只读原子：

    exists('<object_id>', {'<field>': <value>, ...})            -> bool
    edge_consumed('<source_bo>', '<key_field>', <key_value>, '<pool>') -> number

安全边界（不改引擎，只挂「函数白名单」这一唯一扩展点）：
  · 原子名由本模块注册进 ``FormulaFunctionRegistry``；未知函数维持既有
    ``Forbidden function`` 行为，不放开任意 Python 调用。
  · ``object_id`` / ``source_bo`` / ``pool`` / 字段名全部经元数据白名单校验，
    拒绝未注册对象与系统表；SQL 中只出现白名单标识符。
  · 值一律参数绑定；查询统一走 ``apply_tenant_scope``。
  · 无数据源时抛 :class:`RuleAtomError`（表达式求值入口会捕获并返回 None）。
  · ``edge_consumed`` 直接复用 ``VendorInvoiceMatchService._consumed_qty``
    （v_doc_flow_consumed_qty 口径），不重写聚合 SQL。
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from meta.core.formula_functions import FormulaFunctionRegistry
from meta.core.models import registry
from meta.core.table_name_validator import (
    _SYSTEM_TABLES,
    is_valid_table_name,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

_IDENTIFIER = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class RuleAtomError(ValueError):
    """原子参数不合法（未注册对象 / 非法池 / 缺数据源）。"""


@dataclass
class AtomContext:
    """一次规则表达式求值内的原子上下文（数据源 + 可解释明细）。"""

    data_source: Any
    explain: List[Dict[str, Any]] = field(default_factory=list)
    cache: Dict[Any, Any] = field(default_factory=dict)


_ATOM_CONTEXT: ContextVar[Optional[AtomContext]] = ContextVar(
    'rule_atom_context', default=None)


@contextmanager
def expression_context(context: Any):
    """绑定 ``RuleContext`` 到原子求值上下文（惰性、可嵌套）。

    ``RuleExecutor.execute`` 与 ``ExpressionEvaluator.evaluate`` 共用本入口；
    已存在绑定时直接复用，保证同一次求值只产生一份 explain。
    """
    current = _ATOM_CONTEXT.get()
    data_source = getattr(context, 'data_source', None)
    if current is not None and (
            data_source is None or current.data_source is data_source):
        yield current
        return

    if data_source is None:
        yield None
        return

    atom_context = AtomContext(data_source=data_source)
    token = _ATOM_CONTEXT.set(atom_context)
    try:
        yield atom_context
    finally:
        _ATOM_CONTEXT.reset(token)


def _require_data_source() -> Any:
    current = _ATOM_CONTEXT.get()
    if current is None or current.data_source is None:
        raise RuleAtomError('规则原子需要在带 data_source 的 RuleContext 中求值')
    return current.data_source


def _record(atom: str, object_id: str, args: Dict[str, Any], result: Any) -> None:
    current = _ATOM_CONTEXT.get()
    if current is not None:
        current.explain.append({
            'atom': atom,
            'object_id': object_id,
            'args': args,
            'result': result,
        })


def _resolve_object(object_id: Any, atom: str = 'exists'):
    """对象白名单：registry 中已注册的业务对象（支持按表名反查）。"""
    if not isinstance(object_id, str) or not object_id:
        raise RuleAtomError("{0}(): object_id 必须是非空字符串".format(atom))

    meta_object = registry.get(object_id)
    if meta_object is None:
        meta_object = next(
            (obj for obj in registry.all()
             if getattr(obj, 'table_name', None) == object_id),
            None)
    if meta_object is None:
        raise RuleAtomError(
            "{0}(): 对象 {1!r} 未在元模型注册（拒绝未注册对象）".format(
                atom, object_id))

    table = getattr(meta_object, 'table_name', '')
    if not table or not is_valid_table_name(table):
        raise RuleAtomError(
            "{0}(): 对象 {1!r} 的表名无效".format(atom, object_id))
    if table in _SYSTEM_TABLES:
        raise RuleAtomError(
            "{0}(): 禁止访问系统表 {1!r}".format(atom, table))
    if not _IDENTIFIER.match(table):
        raise RuleAtomError("{0}(): 非法表名 {1!r}".format(atom, table))
    return meta_object, table


def _where_clause(meta_object: Any, where: Any, params: List[Any]) -> str:
    if where is None:
        return ''
    if not isinstance(where, dict):
        raise RuleAtomError(
            "exists(): where 必须是 {{field: value}} 映射，收到 {0}".format(
                type(where).__name__))

    parts: List[str] = []
    for field_id, value in where.items():
        meta_field = meta_object.get_field(str(field_id))
        if meta_field is None:
            raise RuleAtomError(
                "exists(): 字段 {0!r} 未在对象 {1!r} 中声明".format(
                    field_id, meta_object.id))
        column = getattr(meta_field, 'db_column', '') or meta_field.id
        if not _IDENTIFIER.match(column):
            raise RuleAtomError("exists(): 非法列名 {0!r}".format(column))
        parts.append('"{0}" = ?'.format(column))
        params.append(value)
    return ' AND '.join(parts)


def _fetch_rows(data_source: Any, sql: str, params: Iterable[Any]) -> List[Any]:
    query = getattr(data_source, 'query', None)
    if callable(query):
        return query(sql, list(params)) or []
    cursor = data_source.execute(sql, list(params))
    return list(cursor.fetchall())


def exists(object_id: Any, where: Any = None, **kwargs: Any) -> bool:
    """``exists(object_id, {field: value})``：该对象是否存在满足等值条件的行。

    - ``where`` 只接受简单等值映射（也支持关键字参数写法）；
    - 字段必须是对象已声明字段，值参数绑定；
    - 查询自动追加租户谓词；无记录返回 ``False``；
    - 字段值为 None 时按 SQL 语义（``= NULL`` 不匹配）。
    """
    if kwargs:
        if where is not None:
            raise RuleAtomError('exists(): where 与关键字参数不能同时使用')
        where = kwargs

    meta_object, table = _resolve_object(object_id)
    data_source = _require_data_source()

    params: List[Any] = []
    condition = _where_clause(meta_object, where, params)
    sql = 'SELECT 1 FROM "{0}"'.format(table)
    if condition:
        sql += ' WHERE ' + condition
    sql += ' LIMIT 1'
    sql, params = apply_tenant_scope(sql, params, table, data_source=data_source)

    result = bool(_fetch_rows(data_source, sql, params))
    _record('exists', meta_object.id,
            {'where': dict(where or {})}, result)
    return result


def edge_consumed(source_bo: Any, key_field: Any = 'id',
                  key_value: Any = None, pool: Any = None) -> float:
    """``edge_consumed(source_bo, key_field, key_value, pool)``：源行已消耗量。

    ``source_bo`` 必须登记在 ``POOLS_BY_SOURCE_BO``，``pool`` 必须是其登记池；
    数据口径复用 ``v_doc_flow_consumed_qty``（含红字冲减）；无记录返回 0。
    """
    from meta.core.doc_flow_registry import all_pools, get_pools
    pools = get_pools(source_bo)
    if not pools:
        raise RuleAtomError(
            "edge_consumed(): source_bo {0!r} 未登记 POOLS_BY_SOURCE_BO".format(
                source_bo))
    if pool not in all_pools():
        raise RuleAtomError(
            "edge_consumed(): 未注册的池 {0!r}".format(pool))
    if pool not in pools:
        raise RuleAtomError(
            "edge_consumed(): 池 {0!r} 未登记到 source_bo {1!r}（已登记: {2}）".format(
                pool, source_bo, list(pools)))

    meta_object, table = _resolve_object(source_bo, 'edge_consumed')
    if key_field:
        meta_field = meta_object.get_field(str(key_field))
        if meta_field is None:
            raise RuleAtomError(
                "edge_consumed(): 字段 {0!r} 未在对象 {1!r} 中声明".format(
                    key_field, source_bo))
        if str(key_field) != 'id':
            column = getattr(meta_field, 'db_column', '') or meta_field.id
            if not _IDENTIFIER.match(column):
                raise RuleAtomError(
                    "edge_consumed(): 非法列名 {0!r}".format(column))
            sql = 'SELECT "id" FROM "{0}" WHERE "{1}" = ? LIMIT 1'.format(
                table, column)
            scoped_sql, scoped_params = apply_tenant_scope(
                sql, [key_value], table, data_source=data_source)
            rows = _fetch_rows(data_source, scoped_sql, scoped_params)
            if not rows:
                _record('edge_consumed', str(source_bo),
                        {'key_field': key_field, 'key_value': key_value,
                         'pool': pool}, 0)
                return 0
            first = rows[0]
            key_value = first.get('id') if isinstance(first, dict) else first[0]

    if key_value is None:
        _record('edge_consumed', str(source_bo),
                {'key_field': key_field, 'key_value': None, 'pool': pool}, 0)
        return 0

    data_source = _require_data_source()
    # 单次求值内按 (source_bo, key, pool) 缓存，避免同一规则重复读边。
    current = _ATOM_CONTEXT.get()
    cache_key = (source_bo, str(key_field), str(key_value), pool)
    if current is not None and cache_key in current.cache:
        quantity = current.cache[cache_key]
    else:
        # 复用既有聚合查询（v_doc_flow_consumed_qty 口径），不重写聚合 SQL。
        from meta.core.hook_registry import get_hook

        quantity = get_hook('vendor_invoice.consumed_qty')(
            data_source=data_source)._consumed_qty(
                source_bo, key_value, pool)
        quantity = float(quantity or 0)
        if current is not None:
            current.cache[cache_key] = quantity
    _record('edge_consumed', str(source_bo),
            {'key_field': key_field, 'key_value': key_value, 'pool': pool},
            quantity)
    return quantity


def install() -> None:
    """把原子注册进公式函数白名单（幂等）。"""
    FormulaFunctionRegistry.register('exists', exists)
    FormulaFunctionRegistry.register('edge_consumed', edge_consumed)


install()


#: 安全原子能力声明（事实目录/前端/审计的唯一 owner 元数据；与 install 注册集保持一致）
ATOM_SPECS = (
    {
        'name': 'exists',
        'signature': "exists('<object_id>', {'<field>': <value>, ...})",
        'description': '只读判断对象是否存在满足等值条件的行',
        'returns': 'bool',
    },
    {
        'name': 'edge_consumed',
        'signature': (
            "edge_consumed('<source_bo>', '<key_field>', <key_value>, '<pool>')"
        ),
        'description': '只读查询源行在指定消耗池的已消耗量',
        'returns': 'number',
    },
)


__all__ = [
    'ATOM_SPECS',
    'AtomContext',
    'RuleAtomError',
    'edge_consumed',
    'exists',
    'expression_context',
    'install',
]
