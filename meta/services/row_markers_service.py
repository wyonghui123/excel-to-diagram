# -*- coding: utf-8 -*-
"""[K10e 2026-11-20] 列表行标记（超期 / 挂起）读模型。

对象 YAML 声明::

    ui_view_config:
      list:
        markers:
          overdue:
            field: due_at
            status_field: status
            terminal: [resolved, closed, cancelled]
          held:
            object_types: [case, case_action]

未声明 ``list.markers`` 的对象零影响。
（文件名不用 ``list_*`` 前缀：仓库 .gitignore 忽略该前缀，避免新增服务被漏提交。）
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Set


def _now() -> str:
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def _markers_config(meta_obj) -> Dict[str, Any]:
    list_cfg = getattr(getattr(meta_obj, 'ui_view_config', None), 'list', None)
    return dict(getattr(list_cfg, 'markers', None) or {})


def _held_ids(data_source, object_type: str,
              ids: Iterable[Any]) -> Set[Any]:
    ids = [value for value in ids if value is not None]
    if not ids:
        return set()
    placeholders = ', '.join('?' * len(ids))
    try:
        rows = data_source.query(
            'SELECT DISTINCT record_id FROM holds '
            'WHERE object_type = ? AND released_at IS NULL '
            'AND record_id IN ({0})'.format(placeholders),
            [object_type, *ids])
    except Exception:  # noqa: BLE001 - 旧库无 holds 表时不给挂起标记
        return set()
    return {row.get('record_id') for row in rows}


def attach_markers(data_source, object_type: str,
                   rows: List[Dict[str, Any]], meta_obj) -> None:
    """就地注入 ``_markers = {overdue, held}``（不阻断列表）。"""
    if not rows:
        return
    markers = _markers_config(meta_obj)
    if not markers:
        return

    overdue_cfg = markers.get('overdue') or {}
    if overdue_cfg:
        field = str(overdue_cfg.get('field') or 'due_at')
        status_field = str(overdue_cfg.get('status_field') or 'status')
        terminal = tuple(overdue_cfg.get('terminal')
                         or ('resolved', 'closed', 'cancelled'))
        now = _now()
        for row in rows:
            due_at = str(row.get(field) or '')
            status = str(row.get(status_field) or '')
            row['_markers'] = dict(row.get('_markers') or {},
                                   overdue=bool(due_at) and due_at < now
                                   and status not in terminal)

    held_cfg = markers.get('held') or {}
    if held_cfg:
        object_types = held_cfg.get('object_types') or [object_type]
        if object_type in object_types:
            held = _held_ids(data_source, object_type,
                             [row.get('id') for row in rows])
            for row in rows:
                row['_markers'] = dict(row.get('_markers') or {},
                                       held=row.get('id') in held)
