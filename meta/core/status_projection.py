# -*- coding: utf-8 -*-
"""[状态投影 2026-11-27] 写路径状态投影：子实体状态集合 → 父实体派生状态列。

与 ``computed_fields`` 的区别：
  - ``computed_fields`` 做「数值聚合」(sum/count/min/max/avg)，读路径、不落库；
  - 本模块做「状态优先级归约」(任一 blocked→blocked 等)，写路径、落库写回父列。

范式对齐 ``defaults_resolver``：领域只注册 reducer（归约算法）+ projection（表/字段映射），
调用方在事务内调 ``apply_projection``；投影失败不阻断落账（派生列可重算）。

用法::

    from meta.core.status_projection import register_reducer, register_projection, apply_projection

    @register_reducer('operation_status')
    def _reduce_operation_status(statuses): ...

    register_projection('work_order_operation_status', {
        'parent_table': 'work_order_operations', 'parent_id_col': 'id',
        'parent_status_col': 'status',
        'child_table': 'tasks', 'child_status_col': 'status',
        'child_link_col': 'line_refs', 'link_mode': 'json',
        'reducer': 'operation_status', 'updated_at_col': 'updated_at',
    })

    apply_projection(conn, 'work_order_operation_status', ids)
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_condition

_REDUCERS: Dict[str, Callable[[Sequence[str]], str]] = {}
_PROJECTIONS: Dict[str, Dict[str, Any]] = {}


def register_reducer(name: str) -> Callable[[Callable], Callable]:
    """注册状态归约函数（装饰器工厂）：``@register_reducer('name')``。

    func 签名：``func(statuses: Sequence[str]) -> str``。
    """
    def decorator(func: Callable) -> Callable:
        _REDUCERS[name] = func
        return func
    return decorator


def register_projection(name: str, defn: Dict[str, Any]) -> None:
    """注册投影定义（表/字段映射 + reducer 名）。"""
    _PROJECTIONS[name] = defn


def _as_ids(values: Optional[Iterable[Any]]) -> List[Any]:
    ids: List[Any] = []
    for value in values or ():
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        key: Any = int(text) if text.isdigit() else text
        if key not in ids:
            ids.append(key)
    return ids


def _query(conn: Any, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """统一取行：优先适配器 ``query``，回落 DB-API ``execute``（如测试裸连接）。

    投影框架既可能拿到带 ``query`` 的适配器连接，也可能拿到裸 sqlite3 连接；
    这里收敛为 ``List[dict]``，避免每个调用点各自分支。
    """
    query = getattr(conn, 'query', None)
    if callable(query):
        return list(query(sql, list(params)))
    cursor = conn.execute(sql, tuple(params))
    if not hasattr(cursor, 'fetchall'):
        return []
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _table_exists(conn: Any, name: str) -> bool:
    """探表：直接空查询，不依赖 sqlite_master（SQLite/PG 通用）。

    表名来自投影定义（受控），不入 SQL 参数；缺失/不可读一律视为不存在，
    由调用方退回「无投影」而非报错。
    """
    probe = 'SELECT 1 FROM ' + str(name) + ' WHERE 1 = 0'
    try:
        _query(conn, probe)
    except Exception:  # noqa: BLE001 - 缺表/无权限不阻断投影
        return False
    try:
        clause, extra = tenant_condition(name, conn)
        sql = probe
        if clause:
            sql += ' AND ' + clause
        _query(conn, sql, extra)
    except Exception:  # noqa: BLE001 - 缺表/无权限不阻断投影
        return False
    return True


def _load_json_list(value: Any) -> List[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


def reduce_statuses(statuses: Sequence, reducer: str) -> str:
    """按注册名归约；未注册返回空串（调用方跳过写回）。"""
    func = _REDUCERS.get(reducer)
    if func is None:
        return ''
    return str(func([str(item or '') for item in statuses]))


def _extract_parent_ids(link_val: Any, link_mode: str) -> List[Any]:
    if link_mode == 'json':
        return _as_ids(_load_json_list(link_val))
    # 'fk'：子行外键列直接是父 id
    return _as_ids([link_val])


def recompute(conn: Any, *, parent_table: str, parent_id_col: str,
              parent_status_col: str, child_table: str, child_status_col: str,
              child_link_col: str, link_mode: str = 'fk',
              parent_ids: Optional[Iterable[Any]] = None,
              reducer: str = '', updated_at_col: Optional[str] = None,
              guard: Optional[Callable[[Any, Any], bool]] = None,
              child_doc_ref_col: Optional[str] = None,
              child_doc_ref_type_col: Optional[str] = None,
              child_doc_ref_type: Optional[str] = None) -> Dict[Any, str]:
    """读子实体状态 → 归约 → 写回父实体派生列；返回 {父 id: 新状态}。

    ``guard(conn, parent_id)`` 为真时只归约、不写回（仍返回状态）：用于父状态
    由另一作用域掌管的场景（如批次自身有未完结批次级检验）。调用方负责事务
    边界；投影失败应被调用方吞掉（不阻断落账）。
    """
    ids = _as_ids(parent_ids)
    if not ids or not _table_exists(conn, parent_table) \
            or not _table_exists(conn, child_table):
        return {}
    wanted = set(ids)

    grouped: Dict[Any, List[str]] = {}
    child_clause, child_extra = tenant_condition(child_table, conn)
    child_sql = ('SELECT %s, %s FROM %s WHERE %s IS NOT NULL'
                 % (child_status_col, child_link_col, child_table, child_link_col))
    if child_clause:
        child_sql += ' AND ' + child_clause
    rows = _query(conn, child_sql, child_extra)
    for row in rows:
        status = row.get(child_status_col)
        link_val = row.get(child_link_col)
        for pid in _extract_parent_ids(link_val, link_mode):
            if pid in wanted:
                grouped.setdefault(pid, []).append(str(status or ''))

    # 第二关联列（按类型过滤）：如服务任务只带 doc_ref，无 line_refs。
    if child_doc_ref_col and child_doc_ref_type_col and child_doc_ref_type:
        ref_sql = ('SELECT %s, %s FROM %s WHERE %s = ? AND %s IS NOT NULL'
                   % (child_status_col, child_doc_ref_col, child_table,
                      child_doc_ref_type_col, child_doc_ref_col))
        ref_params = [child_doc_ref_type]
        if child_clause:
            ref_sql += ' AND ' + child_clause
            ref_params.extend(child_extra)
        ref_rows = _query(conn, ref_sql, ref_params)
        for row in ref_rows:
            for pid in _as_ids([row.get(child_doc_ref_col)]):
                if pid in wanted:
                    grouped.setdefault(pid, []).append(
                        str(row.get(child_status_col) or ''))

    stamp = now_str()
    result: Dict[Any, str] = {}
    parent_clause, parent_extra = tenant_condition(parent_table, conn)
    for pid in ids:
        status = reduce_statuses(grouped.get(pid, []), reducer)
        if status == '':
            continue
        result[pid] = status
        if guard is not None and guard(conn, pid):
            continue
        if updated_at_col:
            sql = ('UPDATE %s SET %s = ?, %s = ? WHERE %s = ?'
                   % (parent_table, parent_status_col, updated_at_col, parent_id_col))
            params = [status, stamp, pid]
        else:
            sql = ('UPDATE %s SET %s = ? WHERE %s = ?'
                   % (parent_table, parent_status_col, parent_id_col))
            params = [status, pid]
        if parent_clause:
            sql += ' AND ' + parent_clause
            params.extend(parent_extra)
        conn.execute(sql, params)
    return result


def apply_projection(conn: Any, name: str,
                     parent_ids: Optional[Iterable[Any]] = None) -> Dict[Any, str]:
    """按注册名执行投影；未注册返回空字典。"""
    defn = _PROJECTIONS.get(name)
    if not defn:
        return {}
    return recompute(conn, parent_ids=parent_ids, **defn)
