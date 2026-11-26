# -*- coding: utf-8 -*-
"""[状态投影迁移 2026-11-27] 工序状态投影已下沉到 meta.core.status_projection。

本模块保留 compat 别名（``aggregate`` / ``recompute`` / ``operation_ids_for_row``），
供旧调用方与测试过渡；新代码请直接使用 ``status_projection.apply_projection``。
"""
from __future__ import annotations

import json
from typing import Any, List, Optional, Sequence

# ── 领域常量（供旧引用） ────────────────────────────────────────────────
OPERATION_TABLE = 'work_order_operations'
TASK_TABLE = 'tasks'

STATUS_PENDING = 'pending'
STATUS_RUNNING = 'running'
STATUS_COMPLETED = 'completed'
STATUS_CANCELLED = 'cancelled'

ACTIVE_STATUSES = frozenset({'claimed', 'in_progress', 'blocked', 'waiting_approval'})
DONE_STATUSES = frozenset({'done', 'skipped'})
CANCELLED_STATUSES = frozenset({'cancelled', 'dead'})


def _as_ids(values: Optional[Sequence[Any]]) -> List[Any]:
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


def _load_json(value: Any) -> List[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value]


def operation_ids_for_row(row: Any) -> List[Any]:
    """从一行 task 解析 line_refs 里的工序 id（领域辅助，供调用方先判空）。"""
    return _as_ids(_load_json((row or {}).get('line_refs')))


def aggregate(statuses: Sequence[str]) -> str:
    """状态归约（compat），转发到注册的 operation_status reducer。"""
    import meta.services.status_reducers  # noqa: F401 - 触发 reducer 注册
    from meta.core.status_projection import reduce_statuses
    return reduce_statuses(statuses, 'operation_status')


def recompute(conn: Any, operation_ids: Optional[Sequence[Any]]):
    """工序状态投影（compat），转发到通用投影框架。

    签名保持旧版 ``recompute(conn, operation_ids)`` 以兼容现有测试与调用方。
    """
    import meta.services.status_reducers  # noqa: F401 - 触发投影注册
    from meta.core.status_projection import apply_projection
    return apply_projection(conn, 'work_order_operation_status', operation_ids)
