# -*- coding: utf-8 -*-
"""单据留言与活动（CAP-27 领域核心）

依据: docs/specs/spec-batch-f-platform-foundation-2026-11-29.md §4.4

设计约束:
  - 唯一存储表 activity_log；kind 只有 note / activity，系统事件不写入本表。
  - visibility 只接受 internal / customer；customer 首期由 API 层拒绝（core 保留列与校验）。
  - status 是活动完成的唯一判据；done_at 只记录完成时间。
  - due_reminded_at 是提醒投递水位，由 task_tick 到期扫描维护。
  - 软删 deleted_at / deleted_by，无硬删。
  - 单表增改优先 ds.insert / ds.update；只有条件查询才写 SQL。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

TABLE = 'activity_log'
KINDS = ('note', 'activity')
STATUSES = ('open', 'done')
VISIBILITIES = ('internal', 'customer')

BODY_MAX_LEN = 10000
SUBJECT_MAX_LEN = 200
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


class ActivityError(ValueError):
    """留言/活动业务校验错误（API 层映射为 400）。

    ``code`` 供上层稳定映射错误码，默认 ``ACTIVITY_INVALID``。
    """

    def __init__(self, message: str, code: str = 'ACTIVITY_INVALID'):
        super().__init__(message)
        self.code = code


def _tenant() -> int:
    return int(current_tenant_id())


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _dt_text(value: Any, field: str) -> Optional[str]:
    """把 datetime/date/字符串统一成 SQLite 可比较的时间文本。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d 00:00:00')
    text = str(value).strip()
    if not text:
        return None
    return text


def _require_text(value: Any, field: str, max_len: Optional[int] = None) -> str:
    if not isinstance(value, str):
        raise ActivityError('%s 必填' % field)
    text = value.strip()
    if not text:
        raise ActivityError('%s 必填' % field)
    if max_len is not None and len(text) > max_len:
        raise ActivityError('%s 超长（上限 %d 字符）' % (field, max_len))
    return text


def _normalize_visibility(visibility: Optional[str]) -> str:
    value = (visibility or 'internal').strip() if isinstance(visibility, str) else 'internal'
    if value not in VISIBILITIES:
        raise ActivityError('visibility 仅支持 internal / customer')
    return value


def _normalize_object_id(object_id: Any) -> int:
    try:
        value = int(object_id)
    except (TypeError, ValueError):
        raise ActivityError('object_id 必须为整数')
    if value <= 0:
        raise ActivityError('object_id 必须为正整数')
    return value


def _normalize_kind(kind: Any) -> str:
    value = str(kind or '').strip()
    if value not in KINDS:
        raise ActivityError('kind 仅支持 note / activity')
    return value


def _mentions_json(data_source: Any, mentions: Any) -> Optional[str]:
    """把 @ 用户名数组归一为 JSON；校验失败只告警，不阻断留言。"""
    if mentions in (None, ''):
        return None
    if not isinstance(mentions, (list, tuple)):
        raise ActivityError('mentions 必须为数组')
    names: List[str] = []
    for item in mentions:
        name = str(item).strip() if item is not None else ''
        if name and name not in names:
            names.append(name)
    if not names:
        return None
    try:
        placeholders = ', '.join(['?'] * len(names))
        rows = data_source.query(
            'SELECT username FROM users WHERE username IN (%s)' % placeholders,
            tuple(names),
        )
        existing = {row.get('username') for row in rows if row.get('username')}
        names = [name for name in names if name in existing]
    except Exception as exc:  # noqa: BLE001 - 老库/测试库无 users 表时不阻断
        logger.warning('[ActivityLog] mentions 用户校验失败，保留原始输入: %s', exc)
    if not names:
        return None
    return json.dumps(names, ensure_ascii=False)


def _row_dict(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    result = dict(row)
    raw = result.get('mentions_json')
    if raw:
        try:
            result['mentions'] = json.loads(raw)
        except (TypeError, ValueError):
            result['mentions'] = []
    else:
        result['mentions'] = []
    return result


def _fetch_entry(data_source: Any, entry_id: Any, include_deleted: bool = False) -> Dict[str, Any]:
    """按 id 读取当前租户下的留言/活动；不存在抛 ActivityError。"""
    try:
        normalized_id = int(entry_id)
    except (TypeError, ValueError):
        raise ActivityError('id 必须为整数')
    sql = (
        'SELECT * FROM %s WHERE id = ? AND tenant_id = ?' % TABLE
    )
    params: List[Any] = [normalized_id, _tenant()]
    if not include_deleted:
        sql += ' AND deleted_at IS NULL'
    sql, params = apply_tenant_scope(
        sql, params, TABLE, data_source=data_source)
    rows = data_source.query(sql, tuple(params))
    if not rows:
        raise ActivityError('留言/活动不存在')
    return _row_dict(rows[0])


def get_entry(data_source: Any, entry_id: Any) -> Dict[str, Any]:
    """公开的只读入口（API 删除/完成前的可见性校验复用）。"""
    return _fetch_entry(data_source, entry_id)


def add_note(ds: Any, *, object_type: str, object_id: Any,
             body: str, author_id: str,
             mentions: Optional[Iterable[str]] = None,
             visibility: str = 'internal',
             org_id: int = 0) -> Dict[str, Any]:
    """新增内部留言（note）。body 必填且 ≤10000；不写 assignee/due/done。"""
    object_type = _require_text(object_type, 'object_type', 64)
    object_id = _normalize_object_id(object_id)
    author_id = _require_text(author_id, 'author_id', 64)
    body = _require_text(body, 'body', BODY_MAX_LEN)
    visibility = _normalize_visibility(visibility)
    now = _now()
    new_id = ds.insert(TABLE, {
        'object_type': object_type,
        'object_id': object_id,
        'kind': 'note',
        'visibility': visibility,
        'subject': None,
        'body': body,
        'author_id': author_id,
        'assignee_id': None,
        'mentions_json': _mentions_json(ds, mentions),
        'due_at': None,
        'status': 'open',
        'done_at': None,
        'due_reminded_at': None,
        'deleted_at': None,
        'deleted_by': None,
        'org_id': int(org_id or 0),
        'created_at': now,
        'updated_at': now,
    })
    return _fetch_entry(ds, new_id)


def add_activity(ds: Any, *, object_type: str, object_id: Any,
                 subject: str, assignee_id: str, author_id: str,
                 due_at: Optional[Any] = None, body: Optional[str] = None,
                 visibility: str = 'internal',
                 mentions: Optional[Iterable[str]] = None,
                 org_id: int = 0) -> Dict[str, Any]:
    """新增内部待办（activity）。subject / assignee_id 必填，status 初始 open。"""
    object_type = _require_text(object_type, 'object_type', 64)
    object_id = _normalize_object_id(object_id)
    subject = _require_text(subject, 'subject', SUBJECT_MAX_LEN)
    assignee_id = _require_text(assignee_id, 'assignee_id', 64)
    author_id = _require_text(author_id, 'author_id', 64)
    visibility = _normalize_visibility(visibility)
    if body is not None and not isinstance(body, str):
        raise ActivityError('body 必须为字符串')
    now = _now()
    new_id = ds.insert(TABLE, {
        'object_type': object_type,
        'object_id': object_id,
        'kind': 'activity',
        'visibility': visibility,
        'subject': subject,
        'body': (body.strip() if isinstance(body, str) else None) or None,
        'author_id': author_id,
        'assignee_id': assignee_id,
        'mentions_json': _mentions_json(ds, mentions),
        'due_at': _dt_text(due_at, 'due_at'),
        'status': 'open',
        'done_at': None,
        'due_reminded_at': None,
        'deleted_at': None,
        'deleted_by': None,
        'org_id': int(org_id or 0),
        'created_at': now,
        'updated_at': now,
    })
    return _fetch_entry(ds, new_id)


def complete_activity(ds: Any, activity_id: Any, *, actor: str) -> Dict[str, Any]:
    """完成活动；幂等，已完成时原样返回（不刷新 done_at）。"""
    entry = _fetch_entry(ds, activity_id)
    if entry.get('kind') != 'activity':
        raise ActivityError('仅 activity 可标记完成')
    if entry.get('status') == 'done':
        return entry
    now = _now()
    ds.update(TABLE, entry['id'], {
        'status': 'done',
        'done_at': now,
        'updated_at': now,
    })
    return _fetch_entry(ds, entry['id'])


def delete_entry(ds: Any, entry_id: Any, *, actor: str) -> Dict[str, Any]:
    """软删留言/活动；无硬删。权限（作者或 admin）由 API 层校验。"""
    actor = _require_text(actor, 'actor', 64)
    entry = _fetch_entry(ds, entry_id)
    now = _now()
    ds.update(TABLE, entry['id'], {
        'deleted_at': now,
        'deleted_by': actor,
        'updated_at': now,
    })
    entry.update({'deleted_at': now, 'deleted_by': actor, 'updated_at': now})
    return entry


def _normalize_kinds(kinds: Optional[Iterable[str]]) -> Optional[List[str]]:
    if kinds is None:
        return None
    if isinstance(kinds, str):
        kinds = [part.strip() for part in kinds.split(',') if part.strip()]
    result = []
    for kind in kinds:
        value = _normalize_kind(kind)
        if value not in result:
            result.append(value)
    return result or None


def list_by_object(ds: Any, *, object_type: str, object_id: Any,
                   kinds: Optional[Iterable[str]] = None,
                   visibility: Optional[str] = None,
                   limit: int = DEFAULT_LIMIT,
                   before_id: Optional[int] = None) -> Dict[str, Any]:
    """按对象列留言/活动（id 倒序游标分页）。

    返回 ``{'items': [...], 'next_before_id': int|None}``。
    """
    object_type = _require_text(object_type, 'object_type', 64)
    object_id = _normalize_object_id(object_id)
    if visibility is not None:
        visibility = _normalize_visibility(visibility)
    normalized_kinds = _normalize_kinds(kinds)
    try:
        page_limit = int(limit)
    except (TypeError, ValueError):
        raise ActivityError('limit 必须为整数')
    page_limit = max(1, min(page_limit, MAX_LIMIT))

    conditions = [
        'object_type = ?',
        'object_id = ?',
        'deleted_at IS NULL',
        'tenant_id = ?',
    ]
    params: List[Any] = [object_type, object_id, _tenant()]
    if normalized_kinds:
        conditions.append('kind IN (%s)' % ', '.join(['?'] * len(normalized_kinds)))
        params.extend(normalized_kinds)
    if visibility:
        conditions.append('visibility = ?')
        params.append(visibility)
    if before_id is not None:
        try:
            params.append(int(before_id))
        except (TypeError, ValueError):
            raise ActivityError('before_id 必须为整数')
        conditions.append('id < ?')

    sql = 'SELECT * FROM %s WHERE %s ORDER BY id DESC LIMIT ?' % (
        TABLE, ' AND '.join(conditions))
    params.append(page_limit)
    sql, params = apply_tenant_scope(
        sql, params, TABLE, data_source=ds)
    rows = ds.query(sql, tuple(params))
    items = [_row_dict(row) for row in rows]
    next_before_id = items[-1]['id'] if len(items) == page_limit else None
    return {'items': items, 'next_before_id': next_before_id}