# -*- coding: utf-8 -*-
"""SSC 目录 / 队列配置服务（通用共享服务中心 Phase 0）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.4
职责:
  · service_catalog_item 的 CRUD 与启停（含 request_mode/request_kind/sla_policy 等扩展字段）；
  · assignment_group 派工队列的 CRUD 与启停；
  · 写审计；配置校验（枚举、business_document 必填绑定）。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str
from meta.core.domain_repo import (
    audit,
    dumps_json,
    fetch_all,
    fetch_one,
    insert_row,
    parse_json,
    table_exists,
    update_row,
)
from meta.core.transition_service import TransitionConflict, TransitionService

from meta.services.shared_service_common import (
    CATALOG_TABLE,
    QUEUE_TABLE,
    VALID_ASSIGN_POLICIES,
    VALID_REQUEST_KINDS,
    VALID_REQUEST_MODES,
    fail,
    parse_skills,
)

logger = logging.getLogger(__name__)

CATALOG_FIELDS = (
    'code', 'name', 'status', 'default_priority', 'default_provider_org_id',
    'requires_approval', 'approval_policy', 'payload_schema', 'description',
    'request_mode', 'request_kind', 'source_object_type', 'default_queue_id',
    'sla_policy', 'workflow_code', 'related_snapshot_fields',
)
QUEUE_FIELDS = (
    'code', 'name', 'provider_org_id', 'assign_policy', 'required_skills',
    'capacity', 'max_open_per_assignee', 'work_calendar_code',
    'claim_timeout_seconds', 'active', 'description',
)


# ── 通用校验 ────────────────────────────────────────────────────────────────
def _ensure_tables(ds) -> None:
    if not table_exists(ds, CATALOG_TABLE):
        fail('ssc_schema_missing', '缺少 service_catalog_items 表（请先执行迁移）', 500)


def _int_or_none(value: Any) -> Optional[int]:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        fail('ssc_validation_error', '整数字段非法: %r' % value)


def _bool_int(value: Any, default: bool = False) -> int:
    if value in (None, ''):
        return 1 if default else 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if int(value) != 0 else 0
    text = str(value).strip().lower()
    if text in ('1', 'true', 'yes', 'on', 'y'):
        return 1
    if text in ('0', 'false', 'no', 'off', 'n'):
        return 0
    return 1 if default else 0


def _json_field(value: Any) -> Optional[str]:
    if value in (None, ''):
        return None
    if isinstance(value, str):
        try:
            json.loads(value)
        except ValueError:
            fail('ssc_validation_error', 'JSON 字段格式非法')
        return value
    return dumps_json(value)


def _validate_catalog_required(data: Dict[str, Any], *, creating: bool) -> None:
    if creating:
        if not str(data.get('code') or '').strip():
            fail('ssc_validation_error', '目录项 code 必填')
        if not str(data.get('name') or '').strip():
            fail('ssc_validation_error', '目录项 name 必填')
    mode = data.get('request_mode')
    if mode is not None and mode not in VALID_REQUEST_MODES:
        fail('ssc_validation_error', 'request_mode 非法: %s' % mode)
    kind = data.get('request_kind')
    if kind is not None and kind not in VALID_REQUEST_KINDS:
        fail('ssc_validation_error', 'request_kind 非法: %s' % kind)
    if data.get('request_mode') == 'business_document':
        missing = [key for key in ('source_object_type', 'default_queue_id',
                                   'sla_policy')
                   if data.get(key) in (None, '')]
        if missing:
            fail('ssc_validation_error',
                 'business_document 模式必须绑定: %s' % ', '.join(missing))


def _validate_queue(data: Dict[str, Any], *, creating: bool) -> None:
    if creating:
        for key in ('code', 'name', 'provider_org_id'):
            if data.get(key) in (None, ''):
                fail('ssc_validation_error', '队列 %s 必填' % key)
    policy = data.get('assign_policy')
    if policy is not None and policy not in VALID_ASSIGN_POLICIES:
        fail('ssc_validation_error', 'assign_policy 非法: %s' % policy)
    for key in ('capacity', 'max_open_per_assignee'):
        if data.get(key) not in (None, ''):
            value = data.get(key)
            try:
                if int(value) < 0:
                    fail('ssc_validation_error', '%s 不可为负数' % key)
            except (TypeError, ValueError):
                fail('ssc_validation_error', '%s 必须为整数' % key)
    timeout = data.get('claim_timeout_seconds')
    if timeout not in (None, ''):
        try:
            if int(timeout) < 0:
                fail('ssc_validation_error', 'claim_timeout_seconds 不可为负数')
        except (TypeError, ValueError):
            fail('ssc_validation_error', 'claim_timeout_seconds 必须为整数')


# ── 服务目录项 ──────────────────────────────────────────────────────────────
def _normalize_catalog_payload(data: Dict[str, Any], *, creating: bool) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if creating:
        payload['request_mode'] = data.get('request_mode') or 'service_request'
        payload['request_kind'] = data.get('request_kind') or 'service'
        payload['status'] = data.get('status') or 'draft'
        payload['default_priority'] = data.get('default_priority') or 'medium'
    for key in CATALOG_FIELDS:
        if key not in data:
            continue
        value = data.get(key)
        if key == 'code' or key == 'name':
            payload[key] = str(value).strip() if value is not None else None
        elif key in ('default_provider_org_id', 'default_queue_id'):
            payload[key] = _int_or_none(value)
        elif key == 'requires_approval':
            payload[key] = _bool_int(value)
        elif key in ('approval_policy', 'payload_schema', 'sla_policy',
                     'related_snapshot_fields'):
            payload[key] = _json_field(value)
        else:
            payload[key] = value
    return payload


def _apply_catalog_defaults(payload: Dict[str, Any]) -> Dict[str, Any]:
    """[DTBO-17 T5 batch2 2026-12-26] 服务入口补挂 apply_defaults（DEFAULT 规则）。

    request_mode / request_kind 默认值由 `service_catalog_item.yaml` 的
    `default_catalog_item_request_mode` / `default_catalog_item_request_kind`
    规则声明，替代原 2 处 `merged.setdefault(...)`；解析失败不阻断
    （`_normalize_catalog_payload` 仍保留 `or` 兜底，行为等价）。
    """
    try:
        from meta.core.models import registry
        from meta.core.rule_executor import RuleEngine
        meta_obj = registry.get('service_catalog_item')
        if meta_obj is None:
            return payload
        data, _logs = RuleEngine().apply_defaults(meta_obj, payload)
        return data
    except Exception as exc:  # noqa: BLE001 - 默认值解析失败不阻断建单
        logger.warning('[ssc_catalog] apply_defaults 失败（不阻断）: %s', exc)
        return payload


def create_catalog_item(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    _ensure_tables(ds)
    merged = _apply_catalog_defaults(dict(data or {}))
    _validate_catalog_required(merged, creating=True)
    if fetch_one(ds, 'SELECT id FROM %s WHERE code = ?' % CATALOG_TABLE,
                 (merged['code'],), CATALOG_TABLE):
        fail('ssc_duplicate_code', '目录项编码已存在: %s' % merged['code'], 409)
    payload = _normalize_catalog_payload(merged, creating=True)
    item_id = insert_row(ds, CATALOG_TABLE, payload)
    row = get_catalog_item(ds, item_id)
    audit(ds, 'service_catalog_item', item_id, 'create', after=row, actor=actor)
    return row


def update_catalog_item(ds, item_id: Any, data: Dict[str, Any],
                        actor: Any = None) -> Dict[str, Any]:
    _ensure_tables(ds)
    before = get_catalog_item(ds, item_id)
    candidate = {key: before.get(key) for key in CATALOG_FIELDS}
    candidate.update({key: value for key, value in (data or {}).items()
                      if key in CATALOG_FIELDS})
    _validate_catalog_required(candidate, creating=False)
    payload = _normalize_catalog_payload(data or {}, creating=False)
    if payload:
        update_row(ds, CATALOG_TABLE, int(before['id']), payload)
    after = get_catalog_item(ds, item_id)
    audit(ds, 'service_catalog_item', int(before['id']), 'update',
          before=before, after=after, actor=actor)
    return after


def _transition_catalog_status(ds, item_id: Any, action: str,
                               actor: Any = None) -> Dict[str, Any]:
    _ensure_tables(ds)
    before = get_catalog_item(ds, item_id)
    service = TransitionService(ds, 'service_catalog_item', CATALOG_TABLE)
    try:
        service.apply(action, int(before['id']), from_state=before['status'],
                      extra_sets={'updated_at': now_str()})
    except TransitionConflict as exc:
        fail('ssc_invalid_status_transition', str(exc), 422)
    after = get_catalog_item(ds, item_id)
    audit(ds, 'service_catalog_item', int(before['id']), action,
          before=before, after=after, actor=actor)
    return after


def activate_catalog_item(ds, item_id: Any, actor: Any = None) -> Dict[str, Any]:
    return _transition_catalog_status(ds, item_id, 'activate', actor=actor)


def deactivate_catalog_item(ds, item_id: Any, actor: Any = None) -> Dict[str, Any]:
    return _transition_catalog_status(ds, item_id, 'deactivate', actor=actor)


def get_catalog_item(ds, item_id: Any) -> Dict[str, Any]:
    _ensure_tables(ds)
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % CATALOG_TABLE,
                    (int(item_id),), CATALOG_TABLE)
    if not row:
        fail('ssc_catalog_item_not_found', '目录项不存在: %s' % item_id, 404)
    return row


def get_catalog_item_by_code(ds, code: str) -> Optional[Dict[str, Any]]:
    if not table_exists(ds, CATALOG_TABLE):
        return None
    return fetch_one(ds, 'SELECT * FROM %s WHERE code = ?' % CATALOG_TABLE,
                     (str(code),), CATALOG_TABLE)


def list_catalog_items(ds, *, request_mode: Optional[str] = None,
                       request_kind: Optional[str] = None,
                       status: Optional[str] = None) -> List[Dict[str, Any]]:
    if not table_exists(ds, CATALOG_TABLE):
        return []
    clauses: List[str] = []
    params: List[Any] = []
    if request_mode:
        clauses.append('request_mode = ?')
        params.append(request_mode)
    if request_kind:
        clauses.append('request_kind = ?')
        params.append(request_kind)
    if status:
        clauses.append('status = ?')
        params.append(status)
    sql = 'SELECT * FROM %s' % CATALOG_TABLE
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY id ASC'
    return fetch_all(ds, sql, tuple(params), CATALOG_TABLE)


# ── 派工队列 ────────────────────────────────────────────────────────────────
def _ensure_queue_table(ds) -> None:
    if not table_exists(ds, QUEUE_TABLE):
        fail('ssc_schema_missing', '缺少 assignment_groups 表（请先执行迁移）', 500)


def _normalize_queue_payload(data: Dict[str, Any], *, creating: bool) -> Dict[str, Any]:
    payload: Dict[str, Any] = {}
    if creating:
        payload['assign_policy'] = data.get('assign_policy') or 'claim'
        payload['active'] = _bool_int(data.get('active'), default=True)
        payload['claim_timeout_seconds'] = (
            int(data.get('claim_timeout_seconds'))
            if data.get('claim_timeout_seconds') not in (None, '') else 300)
    for key in QUEUE_FIELDS:
        if key not in data:
            continue
        value = data.get(key)
        if key in ('code', 'name'):
            payload[key] = str(value).strip() if value is not None else None
        elif key == 'provider_org_id':
            payload[key] = _int_or_none(value)
        elif key in ('capacity', 'max_open_per_assignee'):
            payload[key] = _int_or_none(value)
        elif key == 'claim_timeout_seconds':
            payload[key] = _int_or_none(value)
        elif key == 'related_skills' or key == 'required_skills':
            payload['required_skills'] = _json_field(
                parse_skills(value) if not isinstance(value, str) else value)
        elif key == 'active':
            payload[key] = _bool_int(value, default=True)
        else:
            payload[key] = value
    return payload


def create_queue(ds, data: Dict[str, Any], actor: Any = None) -> Dict[str, Any]:
    _ensure_queue_table(ds)
    _validate_queue(data or {}, creating=True)
    if fetch_one(ds, 'SELECT id FROM %s WHERE code = ?' % QUEUE_TABLE,
                 (str(data['code']),), QUEUE_TABLE):
        fail('ssc_duplicate_code', '队列编码已存在: %s' % data['code'], 409)
    payload = _normalize_queue_payload(data, creating=True)
    queue_id = insert_row(ds, QUEUE_TABLE, payload)
    row = get_queue(ds, queue_id)
    audit(ds, 'assignment_group', queue_id, 'create', after=row, actor=actor)
    return row


def update_queue(ds, queue_id: Any, data: Dict[str, Any],
                 actor: Any = None) -> Dict[str, Any]:
    _ensure_queue_table(ds)
    before = get_queue(ds, queue_id)
    _validate_queue(data or {}, creating=False)
    payload = _normalize_queue_payload(data or {}, creating=False)
    if payload:
        update_row(ds, QUEUE_TABLE, int(before['id']), payload)
    after = get_queue(ds, queue_id)
    audit(ds, 'assignment_group', int(before['id']), 'update',
          before=before, after=after, actor=actor)
    return after


def get_queue(ds, queue_id: Any, *, allow_inactive: bool = True) -> Dict[str, Any]:
    _ensure_queue_table(ds)
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % QUEUE_TABLE,
                    (int(queue_id),), QUEUE_TABLE)
    if not row:
        fail('ssc_queue_not_found', '派工队列不存在: %s' % queue_id, 404)
    if not allow_inactive and not int(row.get('active') or 0):
        fail('ssc_queue_inactive', '派工队列已停用: %s' % row.get('code'), 409)
    return row


def get_queue_by_code(ds, code: str) -> Optional[Dict[str, Any]]:
    if not table_exists(ds, QUEUE_TABLE):
        return None
    return fetch_one(ds, 'SELECT * FROM %s WHERE code = ?' % QUEUE_TABLE,
                     (str(code),), QUEUE_TABLE)


def list_queues(ds, *, provider_org_id: Optional[int] = None,
                active_only: bool = True) -> List[Dict[str, Any]]:
    if not table_exists(ds, QUEUE_TABLE):
        return []
    clauses: List[str] = []
    params: List[Any] = []
    if provider_org_id is not None:
        clauses.append('provider_org_id = ?')
        params.append(int(provider_org_id))
    if active_only:
        clauses.append('active = 1')
    sql = 'SELECT * FROM %s' % QUEUE_TABLE
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY id ASC'
    return fetch_all(ds, sql, tuple(params), QUEUE_TABLE)


__all__ = [
    'activate_catalog_item', 'create_catalog_item', 'create_queue',
    'deactivate_catalog_item', 'get_catalog_item', 'get_catalog_item_by_code',
    'get_queue', 'get_queue_by_code', 'list_catalog_items', 'list_queues',
    'update_catalog_item', 'update_queue',
]
