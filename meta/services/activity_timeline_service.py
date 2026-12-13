# -*- coding: utf-8 -*-
"""[K10e 2026-11-20] 通用活动时间线读模型（activity_timeline）。

对象 YAML 在 ``detail.tabs`` 或 ``detail.facets`` 声明::

    - id: history
      type: activity_timeline
      props:
        sources: [audit_logs, task_events]

不做二次存储：审计读 ``audit_logs``，任务事件读本对象任务的 ``task_events``。
对象 YAML 显式声明 ``activity_log`` 时，额外合并人工留言/活动（CAP-27）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.sql_predicates import in_clause

DEFAULT_SOURCES = ('audit_logs', 'task_events')


def find_timeline_config(meta_obj) -> Optional[Dict[str, Any]]:
    """在 tabs（优先）与 facets 中查找 activity_timeline 声明。"""
    detail = getattr(getattr(meta_obj, 'ui_view_config', None), 'detail', None)
    blocks = list(getattr(detail, 'tabs', None) or [])
    blocks.extend(getattr(detail, 'facets', None) or [])
    for item in blocks:
        if str(getattr(item, 'type', '') or '') == 'activity_timeline':
            cfg = dict(getattr(item, 'props', None) or {})
            cfg.setdefault('sources', list(DEFAULT_SOURCES))
            return cfg
    return None


def _audit_items(data_source, object_type: str, object_id: Any,
                 limit: int) -> List[Dict[str, Any]]:
    try:
        rows = data_source.query(
            'SELECT created_at AS at, user_name AS actor, action, field_name, '
            'old_value, new_value FROM audit_logs '
            'WHERE object_type = ? AND object_id = ? '
            'ORDER BY created_at DESC, id DESC LIMIT ?',
            [object_type, object_id, limit])
    except Exception:  # noqa: BLE001 - 旧库缺审计表不给历史
        return []
    items: List[Dict[str, Any]] = []
    for row in rows:
        field = str(row.get('field_name') or '')
        action = str(row.get('action') or '')
        title = '{0}{1}'.format(action, ' ' + field if field else '')
        detail = ''
        if row.get('old_value') or row.get('new_value'):
            detail = '{0} → {1}'.format(row.get('old_value') or '',
                                        row.get('new_value') or '')
        items.append({
            'at': row.get('at') or '',
            'actor': row.get('actor') or 'system',
            'source': 'audit',
            'title': title.strip(),
            'detail': detail,
            'status': '',
        })
    return items


def _task_items(data_source, object_type: str, object_id: Any,
                limit: int) -> List[Dict[str, Any]]:
    try:
        tasks = data_source.query(
            'SELECT id, title FROM tasks WHERE doc_ref_type = ? AND doc_ref_id = ?',
            [object_type, str(object_id)])
    except Exception:  # noqa: BLE001 - 无任务表时不给任务事件
        return []
    if not tasks:
        return []
    titles = {str(t.get('id')): str(t.get('title') or '') for t in tasks}
    ids = list(titles.keys())
    in_tasks = in_clause('task_id', ids)
    try:
        rows = data_source.query(
            'SELECT task_id, event_type, from_status, to_status, actor, reason, '
            'occurred_at FROM task_events WHERE {0} '
            'ORDER BY occurred_at DESC LIMIT ?'.format(in_tasks),
            ids + [limit])
    except Exception:  # noqa: BLE001
        return []
    items: List[Dict[str, Any]] = []
    for row in rows:
        from_status = str(row.get('from_status') or '')
        to_status = str(row.get('to_status') or '')
        detail = ' → '.join(x for x in (from_status, to_status) if x)
        items.append({
            'at': row.get('occurred_at') or '',
            'actor': row.get('actor') or 'system',
            'source': 'task',
            'title': '{0} {1}'.format(
                titles.get(str(row.get('task_id'))) or '任务',
                row.get('event_type') or '').strip(),
            'detail': detail or str(row.get('reason') or ''),
            'status': to_status,
        })
    return items


def _log_items(data_source, object_type: str, object_id: Any,
               limit: int) -> List[Dict[str, Any]]:
    """读 activity_log（note / activity），活动完成项由同一行派生。"""
    try:
        normalized_id = int(object_id)
    except (TypeError, ValueError):
        return []
    try:
        rows = data_source.query(
            'SELECT id, kind, subject, body, author_id, assignee_id, '
            'status, due_at, done_at, created_at FROM activity_log '
            'WHERE object_type = ? AND object_id = ? AND tenant_id = ? '
            'AND deleted_at IS NULL ORDER BY id DESC LIMIT ?',
            [object_type, normalized_id, int(current_tenant_id()), limit])
    except Exception:  # noqa: BLE001 - 旧库缺 activity_log 时不给留言时间线
        return []
    items: List[Dict[str, Any]] = []
    for row in rows:
        entry_id = row.get('id')
        kind = str(row.get('kind') or '')
        actor = row.get('author_id') or 'system'
        if kind == 'note':
            items.append({
                'at': row.get('created_at') or '',
                'actor': actor,
                'source': 'log',
                'title': '留言',
                'detail': str(row.get('body') or ''),
                'status': '',
                'key': 'activity_log:{0}:note'.format(entry_id),
                'entry_id': entry_id,
                'kind': kind,
            })
            continue
        subject = str(row.get('subject') or '活动')
        items.append({
            'at': row.get('created_at') or '',
            'actor': actor,
            'source': 'log',
            'title': subject,
            'detail': str(row.get('body') or ''),
            'status': 'open',
            'key': 'activity_log:{0}:create'.format(entry_id),
            'entry_id': entry_id,
            'kind': kind,
        })
        if row.get('done_at'):
            items.append({
                'at': row.get('done_at') or '',
                'actor': actor,
                'source': 'log',
                'title': subject,
                'detail': '已完成',
                'status': 'done',
                'key': 'activity_log:{0}:done'.format(entry_id),
                'entry_id': entry_id,
                'kind': kind,
            })
    return items


def list_activities(data_source, meta_obj, record: Dict[str, Any],
                    limit: int = 50) -> Dict[str, Any]:
    """合并审计与任务事件，按时间倒序返回 ``{items, total}``。"""
    cfg = find_timeline_config(meta_obj) or {}
    object_type = str(getattr(meta_obj, 'id', '') or '')
    object_id = record.get('id') if isinstance(record, dict) else None
    if not object_type or object_id in (None, ''):
        return {'items': [], 'total': 0}
    try:
        limit = max(1, min(int(limit or 50), 200))
    except (TypeError, ValueError):
        limit = 50
    sources = cfg.get('sources') or list(DEFAULT_SOURCES)
    items: List[Dict[str, Any]] = []
    if 'audit_logs' in sources:
        items.extend(_audit_items(data_source, object_type, object_id, limit))
    if 'task_events' in sources:
        items.extend(_task_items(data_source, object_type, object_id, limit))
    if 'activity_log' in sources:
        items.extend(_log_items(data_source, object_type, object_id, limit))
    items.sort(key=lambda item: str(item.get('at') or ''), reverse=True)
    items = items[:limit]
    return {'items': items, 'total': len(items)}
