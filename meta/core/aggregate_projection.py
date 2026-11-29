# -*- coding: utf-8 -*-
"""[数量投影 2026-11-29] 事实流聚合 → 数量列覆盖写（spec §21 / GAP-04）。

与 `status_projection` 同构，但只处理数量列：

  ① 覆盖写：每次对全部父 id 重算并整列覆盖，不做增量累加（幂等，可全量重建）。
  ② `stream` 用点号路径注册，注册时解析；解析失败即 fail-closed（加载期报错）。
  ③ 内核只做聚合与覆盖写；事务边界由调用方持有。
  ④ 投影失败是否阻断主流程由调用方决定（数量列可由事实重算，通常仅告警）。

`stream(ds, parent_ids)` 返回 `{parent_id: {column: value}}`；缺省列按 0 覆盖。
"""

from datetime import datetime
from importlib import import_module
from typing import Any, Callable, Dict, Iterable, List, Optional


class AggregateProjectionError(RuntimeError):
    """注册 / 解析失败（fail-closed）。"""


_PROJECTIONS: Dict[str, Dict[str, Any]] = {}


def _resolve_stream(path: str) -> Callable[..., Dict[Any, Dict[str, Any]]]:
    if not path or not isinstance(path, str):
        raise AggregateProjectionError('事实流路径为空')
    module_name, _, func_name = path.partition(':')
    if not func_name:
        module_name, _, func_name = path.rpartition('.')
    if not module_name or not func_name:
        raise AggregateProjectionError('事实流路径非法: %s' % path)
    try:
        target = getattr(import_module(module_name), func_name)
    except (ImportError, AttributeError) as error:
        raise AggregateProjectionError(
            '事实流不可解析: %s (%s)' % (path, error))
    if not callable(target):
        raise AggregateProjectionError('事实流不可调用: %s' % path)
    return target


def register(name: str, definition: Dict[str, Any]) -> Dict[str, Any]:
    """注册数量投影；`stream` 在此刻解析，失败即抛错。"""
    missing = [key for key in ('table', 'pk', 'columns', 'stream')
               if not definition.get(key)]
    if missing:
        raise AggregateProjectionError(
            '投影 %s 缺少声明: %s' % (name, ', '.join(missing)))
    definition = dict(definition)
    definition['_stream'] = _resolve_stream(definition['stream'])
    _PROJECTIONS[name] = definition
    return definition


def get(name: str) -> Optional[Dict[str, Any]]:
    return _PROJECTIONS.get(name)


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _table_exists(ds, table: str) -> bool:
    rows = ds.query('PRAGMA table_info("%s")' % table)
    return bool(rows)


def apply(ds, name: str, parent_ids: Iterable[Any]) -> Dict[Any, Dict[str, float]]:
    """按事实流重算并覆盖写；未注册 / 表不存在时跳过（测试子集）。"""
    definition = _PROJECTIONS.get(name)
    if not definition:
        return {}
    ids: List[Any] = []
    for value in parent_ids or ():
        if value is None or value in ids:
            continue
        ids.append(value)
    if not ids or not _table_exists(ds, definition['table']):
        return {}

    computed = definition['_stream'](ds, ids) or {}
    columns = list(definition['columns'])
    updated_at = definition.get('updated_at')
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    result: Dict[Any, Dict[str, float]] = {}
    for parent_id in ids:
        values = computed.get(parent_id) or computed.get(str(parent_id)) or {}
        record = {column: round(_num(values.get(column)), 6)
                  for column in columns}
        payload = dict(record)
        if updated_at:
            payload[updated_at] = stamp
        ds.update(definition['table'], parent_id, payload)
        result[parent_id] = record
    return result