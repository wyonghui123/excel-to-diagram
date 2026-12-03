# -*- coding: utf-8 -*-
"""电子签署服务层：事件溯源 + 幂等 + 状态重建。

核心口径（spec §4 / D-ES-02 / D-ES-04）：
- 写入顺序：**先落 ``signature_events``，再物化请求/任务状态**。
- ``status`` 是物化快照，不是真源；``rebuild_status`` 可按事件重放恢复。
- 回调幂等键 = ``(tenant_id, provider_id, provider_event_id)``；重复投递直接返回。
- 非法状态转移抛 ``SignatureError``；回调乱序由转移表容忍（见 constants）。
"""

import hashlib
import json
import logging
import uuid
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.core.meta_repository import MetaRepository
from meta.services.signature import constants as C
from meta.services.signature import profile as profile_registry
from meta.services.signature import providers as provider_registry
from meta.services.signature import targets

log = logging.getLogger(__name__)


TABLE_PROVIDER = MetadataResolver.table_name('signature_provider', 'signature_providers')
TABLE_REQUEST = MetadataResolver.table_name('signature_request', 'signature_requests')
TABLE_PARTICIPANT = MetadataResolver.table_name('signature_participant', 'signature_participants')
TABLE_TASK = MetadataResolver.table_name('signature_task', 'signature_tasks')
TABLE_DOCUMENT = MetadataResolver.table_name('signature_document', 'signature_documents')
TABLE_EVENT = MetadataResolver.table_name('signature_event', 'signature_events')
TABLE_EVIDENCE = MetadataResolver.table_name('signature_evidence_bundle', 'signature_evidence_bundles')

_ROLE_ACTION = {
    'signer': 'sign',
    'approver': 'approve',
    'witness': 'sign',
    'cc': 'view',
}
_TASK_TIME_FIELD = {
    'sent': 'sent_at',
    'viewed': 'viewed_at',
    'signed': 'signed_at',
    'declined': 'declined_at',
}


class SignatureError(Exception):
    """签署业务错误（code 直接进统一错误体）。"""

    def __init__(self, code: str, message: str, status: int = 400):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


class NotFound(SignatureError):
    def __init__(self, message: str):
        super().__init__('SIGNATURE_NOT_FOUND', message, 404)


class Conflict(SignatureError):
    def __init__(self, message: str):
        super().__init__('SIGNATURE_CONFLICT', message, 409)


# ------------------------------------------------------------------ helpers

def _now() -> str:
    return MetaRepository.now()


def _ts(value) -> str:
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)


def _payload_hash(payload) -> str:
    text = json.dumps(payload or {}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


@contextmanager
def _unit(ds):
    """优先复用 DataSource 事务；无事务能力时降级为无事务。"""
    factory = getattr(ds, 'transaction', None)
    if callable(factory):
        with factory():
            yield
        return
    with nullcontext():
        yield


def _bo_registered(name: str) -> bool:
    from meta.core.models import registry
    try:
        return registry.get(name) is not None
    except Exception:  # 元数据未加载时降级为通过，避免拖垮运行期
        return True


def _request_or_404(ds, request_id, tenant_id) -> Dict[str, Any]:
    row = ds.find_by_id(TABLE_REQUEST, request_id)
    if not row or row.get('tenant_id') != tenant_id:
        raise NotFound('签署请求不存在: %s' % request_id)
    return row


def _get_provider_row(ds, provider_id, tenant_id) -> Dict[str, Any]:
    row = ds.find_by_id(TABLE_PROVIDER, provider_id)
    if not row or row.get('tenant_id') != tenant_id:
        raise NotFound('签署服务商不存在: %s' % provider_id)
    if not row.get('is_active'):
        raise SignatureError('SIGNATURE_PROVIDER_INACTIVE', '签署服务商已停用')
    return row


def _validate_auth_level(value, field: str) -> str:
    if value not in C.AUTH_LEVEL_RANK:
        raise SignatureError('SIGNATURE_INVALID_AUTH_LEVEL', '%s 非法: %r' % (field, value))
    return value


def _provider_request_no(existing: Optional[str] = None) -> str:
    if existing:
        return existing
    return 'ES%s%s' % (datetime.now().strftime('%Y%m%d'), uuid.uuid4().hex[:6].upper())


def _scene_profile(scene):
    """场景档案是唯一真源：未注册场景直接拒绝。"""
    try:
        return profile_registry.get_profile(scene)
    except profile_registry.ProfileError as exc:
        raise SignatureError('SIGNATURE_UNKNOWN_SCENE',
                             '未注册的签署场景: %r（%s）' % (scene, exc)) from exc


def _default_expires(days: int):
    if not days:
        return None
    return (datetime.now() + timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')


def _assert_bo_can_start(ds, request, tenant_id) -> None:
    """发起前由 target 预检 BO 是否允许签署（spec §4.6）。"""
    target = targets.find_target(request['business_object_type'])
    if target is None:
        return
    if not target.can_start(ds, request['business_object_id'], tenant_id=tenant_id):
        raise SignatureError(
            'SIGNATURE_BO_NOT_SIGNABLE',
            '业务单据当前状态不允许签署: %s#%s'
            % (request['business_object_type'], request['business_object_id']))


def _notify_target(ds, request, hook: str, tenant_id) -> None:
    """终态回写；事件已落库，回写失败只记日志（后续补偿重试，契约幂等）。"""
    target = targets.find_target(request['business_object_type'])
    if target is None:
        return
    try:
        getattr(target, hook)(ds, request['business_object_id'], request,
                              tenant_id=tenant_id)
    except Exception:  # noqa: BLE001 - 回写失败不得回滚已落库的事件
        log.exception('签署 target 回写失败: %s.%s request=%s',
                      request['business_object_type'], hook, request.get('id'))


# ------------------------------------------------------------------ 创建草稿

def create_draft(ds, payload: Dict[str, Any],
                 participants: Iterable[Dict[str, Any]],
                 documents: Iterable[Dict[str, Any]],
                 *, tenant_id: int) -> Dict[str, Any]:
    """创建签署草稿（request + participants + tasks + documents + created 事件）。

    ``payload`` 必填：scene / business_object_type / business_object_id / subject。
    幂等：payload 带 ``idempotency_key`` 时，同租户同键直接返回既有请求。
    """
    for key in ('scene', 'business_object_type', 'business_object_id', 'subject'):
        if not payload.get(key):
            raise SignatureError('SIGNATURE_INVALID', '缺少必填字段: %s' % key)

    origin = payload.get('origin') or 'platform'
    if origin not in C.ORIGINS:
        raise SignatureError('SIGNATURE_INVALID_ORIGIN', 'origin 非法: %r' % origin)
    if not _bo_registered(payload['business_object_type']):
        raise SignatureError('SIGNATURE_UNKNOWN_BO',
                             '未登记的业务对象: %s' % payload['business_object_type'])

    prof = _scene_profile(payload['scene'])
    if prof.business_object != payload['business_object_type']:
        raise SignatureError(
            'SIGNATURE_SCENE_MISMATCH',
            '场景 %s 绑定的业务对象是 %s，与传入的 %s 不一致'
            % (prof.scene, prof.business_object, payload['business_object_type']))

    auth_required = _validate_auth_level(
        payload.get('auth_level_required') or prof.auth_level,
        'auth_level_required')
    if not C.auth_level_at_least(auth_required, prof.auth_level):
        raise SignatureError(
            'SIGNATURE_AUTH_TOO_LOW',
            '场景 %s 要求认证等级不低于 %s，实际 %s'
            % (prof.scene, prof.auth_level, auth_required))

    idem = payload.get('idempotency_key')
    if idem:
        existing = ds.find(TABLE_REQUEST, {'tenant_id': tenant_id,
                                           'idempotency_key': idem}, limit=1)
        if existing:
            detail = get_request_detail(ds, existing[0]['id'], tenant_id=tenant_id)
            detail['created'] = False
            return detail

    parts = [_normalize_participant(p, auth_required) for p in participants]
    if not parts:
        raise SignatureError('SIGNATURE_NO_PARTICIPANT', '至少需要一个参与方')

    docs = [_normalize_document(d) for d in documents]
    if not docs:
        raise SignatureError('SIGNATURE_NO_DOCUMENT', '至少需要一个签署文件')

    provider_id = payload.get('provider_id')
    if provider_id is not None:
        provider_row = _get_provider_row(ds, provider_id, tenant_id)
        _validate_provider_capabilities(provider_row)

    now = _now()
    created_by = payload.get('requested_by') or 'system'
    request_no = _provider_request_no(payload.get('request_no'))

    with _unit(ds):
        request_id = ds.insert(TABLE_REQUEST, {
            'created_at': now,
            'created_by': created_by,
            'request_no': request_no,
            'scene': payload['scene'],
            'origin': origin,
            'business_object_type': payload['business_object_type'],
            'business_object_id': payload['business_object_id'],
            'provider_id': provider_id,
            'subject': payload['subject'],
            'status': 'draft',
            'auth_level_required': auth_required,
            'expires_at': payload.get('expires_at') or _default_expires(prof.expiry_days),
            'idempotency_key': idem,
            'requested_by': payload.get('requested_by'),
            'remark': payload.get('remark'),
            'tenant_id': tenant_id,
        })

        participant_ids = []
        for part in parts:
            participant_ids.append(ds.insert(TABLE_PARTICIPANT, dict(
                part, request_id=request_id, created_at=now,
                created_by=created_by, tenant_id=tenant_id)))

        document_ids = []
        for doc in docs:
            document_ids.append(ds.insert(TABLE_DOCUMENT, dict(
                doc, request_id=request_id, created_at=now,
                created_by=created_by, tenant_id=tenant_id)))

        for part, participant_id in zip(parts, participant_ids):
            action = _ROLE_ACTION[part['role']]
            for document_id in document_ids:
                ds.insert(TABLE_TASK, {
                    'created_at': now,
                    'created_by': created_by,
                    'request_id': request_id,
                    'participant_id': participant_id,
                    'document_id': document_id,
                    'action': action,
                    'seq': part['order_no'],
                    'status': 'pending',
                    'tenant_id': tenant_id,
                })

        record_event(ds, request_id, 'request.created', source='platform',
                     payload={'scene': payload['scene']}, tenant_id=tenant_id)

    return get_request_detail(ds, request_id, tenant_id=tenant_id)


def _normalize_participant(raw: Dict[str, Any], auth_required: str) -> Dict[str, Any]:
    role = raw.get('role')
    party_type = raw.get('party_type')
    if role not in C.PARTICIPANT_ROLES:
        raise SignatureError('SIGNATURE_INVALID_ROLE', 'role 非法: %r' % role)
    if party_type not in C.PARTY_TYPES:
        raise SignatureError('SIGNATURE_INVALID_PARTY_TYPE', 'party_type 非法: %r' % party_type)
    auth = _validate_auth_level(raw.get('auth_level') or auth_required, 'auth_level')
    if not C.auth_level_at_least(auth, auth_required):
        raise SignatureError(
            'SIGNATURE_AUTH_TOO_LOW',
            '参与方认证等级 %s 低于场景要求 %s' % (auth, auth_required))
    if not raw.get('display_name'):
        raise SignatureError('SIGNATURE_INVALID', '参与方缺少 display_name')
    order_no = raw.get('order_no') or 1
    if not isinstance(order_no, int) or order_no < 1:
        raise SignatureError('SIGNATURE_INVALID_ORDER', 'order_no 必须是正整数')
    return {
        'role': role,
        'party_type': party_type,
        'party_ref_id': raw.get('party_ref_id'),
        'display_name': raw['display_name'],
        'email': raw.get('email'),
        'mobile': raw.get('mobile'),
        'auth_level': auth,
        'order_no': order_no,
    }


def _normalize_document(raw: Dict[str, Any]) -> Dict[str, Any]:
    attachment_id = raw.get('source_attachment_id')
    if not attachment_id:
        raise SignatureError('SIGNATURE_INVALID', '签署文件缺少 source_attachment_id')
    if not raw.get('file_name'):
        raise SignatureError('SIGNATURE_INVALID', '签署文件缺少 file_name')
    return {
        'version_no': raw.get('version_no') or 1,
        'source_attachment_id': attachment_id,
        'file_name': raw['file_name'],
        'mime_type': raw.get('mime_type'),
        'sha256_before': raw.get('sha256_before'),
        'status': 'pending',
        'page_count': raw.get('page_count'),
    }


# ------------------------------------------------------------------ 提交

def submit_request(ds, request_id: int, *, tenant_id: int,
                   provider_id: Optional[int] = None) -> Dict[str, Any]:
    """提交签署：draft → pending，冻结文件哈希，调用适配器发起。"""
    request = _request_or_404(ds, request_id, tenant_id)
    if request['origin'] == 'external':
        raise provider_registry.NotSupported('外部托管请求只同步结果，平台不得发起')
    if request['status'] != 'draft':
        raise SignatureError('SIGNATURE_INVALID_STATE',
                             '仅草稿可提交，当前: %s' % request['status'])

    target_provider = provider_id or request.get('provider_id')
    if not target_provider:
        raise SignatureError('SIGNATURE_NO_PROVIDER', '提交前必须指定服务商')
    provider_row = _get_provider_row(ds, target_provider, tenant_id)
    _validate_provider_capabilities(provider_row)
    adapter = provider_registry.get_provider(provider_row['adapter'])

    participants = ds.find(TABLE_PARTICIPANT, {'request_id': request_id,
                                               'tenant_id': tenant_id})
    documents = ds.find(TABLE_DOCUMENT, {'request_id': request_id,
                                         'tenant_id': tenant_id})

    _assert_bo_can_start(ds, request, tenant_id)
    _assert_no_parallel(ds, request, documents, tenant_id)

    with _unit(ds):
        provider_request_id = adapter.create_request(
            ds, request, participants, documents, tenant_id=tenant_id)
        submitted_at = _now()

        ds.update(TABLE_REQUEST, request_id, {
            'status': 'pending',
            'provider_id': target_provider,
            'provider_request_id': provider_request_id,
            'submitted_at': submitted_at,
        })
        record_event(ds, request_id, 'request.submitted', source='platform',
                     provider_id=target_provider, tenant_id=tenant_id,
                     payload={'provider_request_id': provider_request_id})

    return get_request_detail(ds, request_id, tenant_id=tenant_id)


def _validate_provider_capabilities(provider_row) -> None:
    raw = provider_row.get('capabilities_json') or '[]'
    try:
        enabled = json.loads(raw) if isinstance(raw, str) else list(raw)
    except ValueError as exc:
        raise SignatureError('SIGNATURE_INVALID_CAPABILITIES',
                             'capabilities_json 非法 JSON: %s' % exc)
    provider_registry.validate_capabilities(provider_row['adapter'], enabled)


def _assert_no_parallel(ds, request, documents, tenant_id) -> None:
    """D-ES-10：同一文档不允许并行存在两个未终结签署请求。"""
    active = ds.find(TABLE_REQUEST, {
        'tenant_id': tenant_id,
        'business_object_type': request['business_object_type'],
        'business_object_id': request['business_object_id'],
    })
    others = [r for r in active
              if r['id'] != request['id'] and r['status'] in C.ACTIVE_REQUEST_STATUSES]
    if not others:
        return
    source_ids = {d['source_attachment_id'] for d in documents}
    for other in others:
        rows = ds.find(TABLE_DOCUMENT, {'request_id': other['id'],
                                        'tenant_id': tenant_id})
        if source_ids & {r['source_attachment_id'] for r in rows}:
            raise Conflict('同一文档已存在未终结签署请求: %s' % other['request_no'])


# ------------------------------------------------------------------ 撤回

def cancel_request(ds, request_id: int, *, tenant_id: int,
                   reason: Optional[str] = None) -> Dict[str, Any]:
    request = _request_or_404(ds, request_id, tenant_id)
    if request['status'] in C.REQUEST_TERMINAL:
        raise SignatureError('SIGNATURE_INVALID_STATE',
                             '终态请求不可撤回: %s' % request['status'])
    if request['origin'] == 'external':
        raise provider_registry.NotSupported('外部托管请求不得由平台撤回')

    if request.get('provider_id') and request.get('provider_request_id'):
        provider_row = _get_provider_row(ds, request['provider_id'], tenant_id)
        provider_registry.get_provider(provider_row['adapter']).cancel_request(
            ds, request, tenant_id=tenant_id)

    with _unit(ds):
        record_event(ds, request_id, 'request.cancelled', source='platform',
                     provider_id=request.get('provider_id'), tenant_id=tenant_id,
                     payload={'reason': reason})
    _notify_target(ds, _request_or_404(ds, request_id, tenant_id),
                   'on_cancelled', tenant_id)
    return get_request_detail(ds, request_id, tenant_id=tenant_id)


# ------------------------------------------------------------------ 事件

def record_event(ds, request_id: int, event_type: str, *, task_id: Optional[int] = None,
                 provider_id: Optional[int] = None,
                 provider_event_id: Optional[str] = None,
                 source: str = 'platform',
                 payload: Optional[Dict[str, Any]] = None,
                 occurred_at=None,
                 task_updates: Optional[Dict[str, Any]] = None,
                 tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """追加事件（幂等）并物化状态；返回 ``{id, duplicate, event_type}``。"""
    if event_type not in C.EVENT_TYPES:
        raise SignatureError('SIGNATURE_INVALID_EVENT', '未知事件类型: %r' % event_type)
    if source not in C.EVENT_SOURCES:
        raise SignatureError('SIGNATURE_INVALID_EVENT', '未知事件来源: %r' % source)

    request = _request_or_404(ds, request_id, tenant_id)
    if provider_id is None:
        provider_id = request.get('provider_id')

    occurred = _ts(occurred_at or _now())
    if not provider_event_id:
        provider_event_id = 'platform:%s:%s:%s:%s' % (
            event_type, request_id, task_id or '-', occurred)

    duplicate = _find_event(ds, request_id, provider_id, provider_event_id,
                            event_type, tenant_id)
    if duplicate:
        return {'id': duplicate['id'], 'duplicate': True, 'event_type': event_type}

    payload = payload or {}
    last = ds.find(TABLE_EVENT, {'request_id': request_id, 'tenant_id': tenant_id},
                   order_by='id DESC', limit=1)
    prev_hash = last[0].get('event_hash') if last else None
    payload_digest = _payload_hash(payload)
    event_hash = _sha256('%s|%s|%s' % (prev_hash or '', payload_digest, occurred))

    event_id = ds.insert(TABLE_EVENT, {
        'request_id': request_id,
        'task_id': task_id,
        'provider_id': provider_id,
        'event_type': event_type,
        'provider_event_id': provider_event_id,
        'source': source,
        'occurred_at': occurred,
        'payload_json': json.dumps(payload, ensure_ascii=False, default=str),
        'payload_hash': payload_digest,
        'prev_hash': prev_hash,
        'event_hash': event_hash,
        'tenant_id': tenant_id,
    })

    _apply_event(ds, request, event_type, task_id=task_id,
                 occurred_at=occurred, task_updates=task_updates,
                 tenant_id=tenant_id)

    return {'id': event_id, 'duplicate': False, 'event_type': event_type}


def _find_event(ds, request_id, provider_id, provider_event_id, event_type, tenant_id):
    if provider_id is not None:
        filters = {
            'tenant_id': tenant_id,
            'provider_id': provider_id,
            'provider_event_id': provider_event_id,
        }
    else:
        filters = {
            'tenant_id': tenant_id,
            'request_id': request_id,
            'event_type': event_type,
            'provider_event_id': provider_event_id,
        }
    rows = ds.find(TABLE_EVENT, filters, limit=1)
    return rows[0] if rows else None


def _apply_event(ds, request, event_type, *, task_id, occurred_at,
                 task_updates, tenant_id) -> None:
    if event_type in C.EVENT_TASK_STATUS and task_id:
        _apply_task_status(ds, task_id, C.EVENT_TASK_STATUS[event_type],
                           occurred_at, task_updates, tenant_id)

    current = ds.find_by_id(TABLE_REQUEST, request['id'])
    target = C.EVENT_REQUEST_STATUS.get(event_type)
    if target and target != current['status']:
        if C.is_request_transition_allowed(current['status'], target):
            updates = {'status': target}
            if target == 'completed':
                updates['completed_at'] = occurred_at
            ds.update(TABLE_REQUEST, current['id'], updates)
            current['status'] = target
        elif target in C.REQUEST_TERMINAL:
            # 乱序回调撞上终态：事件保留，状态不回退
            return

    if event_type == 'task.signed':
        _maybe_complete(ds, current, tenant_id)


def _apply_task_status(ds, task_id, target, occurred_at, task_updates, tenant_id) -> None:
    task = ds.find_by_id(TABLE_TASK, task_id)
    if not task or task.get('tenant_id') != tenant_id:
        return
    if task['status'] == target:
        return
    if task['status'] in C.TASK_TERMINAL and target not in C.TASK_TERMINAL:
        return
    updates = {'status': target}
    time_field = _TASK_TIME_FIELD.get(target)
    if time_field:
        updates[time_field] = occurred_at
    if task_updates:
        updates.update(task_updates)
    ds.update(TABLE_TASK, task_id, updates)


def _maybe_complete(ds, request, tenant_id) -> None:
    if request['status'] == 'completed':
        return
    tasks = ds.find(TABLE_TASK, {'request_id': request['id'], 'tenant_id': tenant_id})
    gating = [t for t in tasks if t['action'] in ('sign', 'approve')]
    if not gating:
        return
    if all(t['status'] in ('signed', 'skipped') for t in gating):
        record_event(ds, request['id'], 'request.completed', source='platform',
                     provider_id=request.get('provider_id'), tenant_id=tenant_id,
                     payload={'gating_tasks': len(gating)})
        _notify_target(ds, _request_or_404(ds, request['id'], tenant_id),
                       'on_completed', tenant_id)


# ------------------------------------------------------------------ 回调

def handle_callback(ds, provider_code: str, headers, body, *, tenant_id: int) -> Dict[str, Any]:
    """验签 → 解析 → 幂等落事件 → 物化状态。验签失败不落库。"""
    rows = ds.find(TABLE_PROVIDER, {'tenant_id': tenant_id,
                                    'code': provider_code,
                                    'is_active': 1}, limit=1)
    if not rows:
        raise NotFound('签署服务商未启用: %s' % provider_code)
    provider_row = rows[0]
    _validate_provider_capabilities(provider_row)
    adapter = provider_registry.get_provider(provider_row['adapter'])

    try:
        event = adapter.verify_callback(headers, body)
    except provider_registry.CallbackVerificationError:
        raise
    if not event.provider_request_id:
        raise SignatureError('SIGNATURE_INVALID_CALLBACK', '回调缺少厂商请求 ID')

    requests = ds.find(TABLE_REQUEST, {
        'tenant_id': tenant_id,
        'provider_id': provider_row['id'],
        'provider_request_id': event.provider_request_id,
    }, limit=1)
    if not requests:
        raise NotFound('未找到对应的签署请求: %s' % event.provider_request_id)
    request = requests[0]

    task_id = None
    if event.provider_task_id:
        tasks = ds.find(TABLE_TASK, {'request_id': request['id'],
                                     'tenant_id': tenant_id})
        for task in tasks:
            if task.get('provider_task_id') == event.provider_task_id:
                task_id = task['id']
                break

    updates = {}
    if event.sign_ip:
        updates['sign_ip'] = event.sign_ip
    if event.sign_user_agent:
        updates['sign_user_agent'] = event.sign_user_agent
    if event.decline_reason:
        updates['decline_reason'] = event.decline_reason

    result = record_event(
        ds, request['id'], event.event_type,
        task_id=task_id,
        provider_id=provider_row['id'],
        provider_event_id=event.provider_event_id,
        source='callback',
        payload=event.payload,
        occurred_at=event.occurred_at,
        task_updates=updates or None,
        tenant_id=tenant_id,
    )
    result['request_id'] = request['id']
    return result


# ------------------------------------------------------------------ 重建

def rebuild_status(ds, request_id: int, *, tenant_id: int) -> Dict[str, Any]:
    """按事件重放覆盖 status（只读事件，不产生新事件）。"""
    request = _request_or_404(ds, request_id, tenant_id)
    events = ds.find(TABLE_EVENT, {'request_id': request_id, 'tenant_id': tenant_id})
    events.sort(key=lambda e: (e.get('occurred_at') or '', e.get('id') or 0))

    request_status = 'draft'
    completed_at = None
    task_status: Dict[int, str] = {}
    saw_terminal = None

    for event in events:
        et = event['event_type']
        if et in C.EVENT_TASK_STATUS and event.get('task_id'):
            task_status[event['task_id']] = C.EVENT_TASK_STATUS[et]
        if et == 'request.created':
            request_status = 'draft'
        elif et == 'request.submitted':
            request_status = 'pending'
        elif et in ('task.sent', 'task.viewed', 'task.signed'):
            if request_status not in ('completed', 'declined', 'cancelled',
                                      'expired', 'failed'):
                request_status = 'in_progress'
        elif et == 'task.declined':
            request_status = saw_terminal = 'declined'
        elif et == 'request.completed':
            request_status = saw_terminal = 'completed'
            completed_at = event.get('occurred_at')
        elif et == 'request.cancelled':
            request_status = saw_terminal = 'cancelled'

    tasks = ds.find(TABLE_TASK, {'request_id': request_id, 'tenant_id': tenant_id})
    for task in tasks:
        target = task_status.get(task['id'])
        if target and task['status'] != target:
            ds.update(TABLE_TASK, task['id'], {'status': target})

    gating = [t for t in tasks if t['action'] in ('sign', 'approve')]
    if (saw_terminal is None and request_status == 'in_progress' and gating
            and all(task_status.get(t['id'], t['status']) in ('signed', 'skipped')
                    for t in gating)):
        request_status = 'completed'
        completed_at = completed_at or _now()

    updates = {'status': request_status}
    if completed_at:
        updates['completed_at'] = completed_at
    ds.update(TABLE_REQUEST, request_id, updates)
    return {'request_id': request_id, 'status': request_status,
            'completed_at': completed_at}


# ------------------------------------------------------------------ 查询

def get_request_detail(ds, request_id: int, *, tenant_id: int) -> Dict[str, Any]:
    request = _request_or_404(ds, request_id, tenant_id)
    return {
        'request': request,
        'participants': ds.find(TABLE_PARTICIPANT, {'request_id': request_id,
                                                    'tenant_id': tenant_id},
                                order_by='order_no ASC'),
        'documents': ds.find(TABLE_DOCUMENT, {'request_id': request_id,
                                              'tenant_id': tenant_id},
                             order_by='version_no ASC'),
        'tasks': ds.find(TABLE_TASK, {'request_id': request_id,
                                      'tenant_id': tenant_id},
                         order_by='seq ASC, id ASC'),
        'created': True,
    }


def list_requests(ds, *, tenant_id: int, status: Optional[str] = None,
                  business_object_type: Optional[str] = None,
                  limit: int = 50) -> List[Dict[str, Any]]:
    filters: Dict[str, Any] = {'tenant_id': tenant_id}
    if status:
        filters['status'] = status
    if business_object_type:
        filters['business_object_type'] = business_object_type
    return ds.find(TABLE_REQUEST, filters, order_by='id DESC', limit=limit)