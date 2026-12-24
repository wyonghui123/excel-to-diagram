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
import secrets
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
TABLE_ATTACHMENT = MetadataResolver.table_name('attachment', 'attachments')
TABLE_ATTACHMENT_LINK = MetadataResolver.table_name('attachment_link', 'attachment_links')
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


def _hash_token(token: str) -> str:
    """签署链接 token 只落哈希（D-ES-07 / N-ES-03）。"""
    return _sha256(token)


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


def provider_capabilities(ds, provider_id, tenant_id=None) -> set:
    """租户启用的能力子集（配置缺失/非法按「无能力」处理）。

    能力真源仍是 ``adapter.capabilities()``；这里只读 DB 的启用子集。
    """
    if not provider_id:
        return set()
    row = ds.find_by_id(TABLE_PROVIDER, provider_id)
    if not row or (tenant_id is not None and row.get('tenant_id') != tenant_id):
        return set()
    raw = row.get('capabilities_json') or '[]'
    try:
        caps = json.loads(raw) if isinstance(raw, str) else list(raw)
    except (TypeError, ValueError):
        return set()
    return set(caps or [])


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
    _assert_documents_linked(ds, docs, payload['business_object_type'],
                             payload['business_object_id'], tenant_id)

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


# ------------------------------------------------------------------ 编辑草稿

_IMMUTABLE_FIELDS = ('scene', 'business_object_type', 'business_object_id')


def update_draft(ds, request_id: int, payload: Dict[str, Any],
                 participants: Optional[Iterable[Dict[str, Any]]] = None,
                 documents: Optional[Iterable[Dict[str, Any]]] = None,
                 *, tenant_id: int) -> Dict[str, Any]:
    """编辑草稿：请求字段可改，参与方/文件传了就整体替换（任务重建）。

    不可变：``scene`` / ``business_object_type`` / ``business_object_id``
    （改绑会导致签名链接、回写目标失真）。外部托管请求只读。
    """
    request = _request_or_404(ds, request_id, tenant_id)
    if request['origin'] == 'external':
        raise SignatureError('SIGNATURE_EXTERNAL_READONLY',
                             '外部托管请求只同步结果，不可编辑')
    if request['status'] != 'draft':
        raise Conflict('仅草稿可编辑，当前: %s' % request['status'])
    for key in _IMMUTABLE_FIELDS:
        if payload.get(key) and payload[key] != request.get(key):
            raise SignatureError('SIGNATURE_INVALID', '%s 创建后不可修改' % key)

    prof = _scene_profile(request['scene'])
    updates: Dict[str, Any] = {}
    if 'subject' in payload:
        if not payload['subject']:
            raise SignatureError('SIGNATURE_INVALID', 'subject 不可为空')
        updates['subject'] = payload['subject']
    if 'remark' in payload:
        updates['remark'] = payload['remark']
    if 'expires_at' in payload:
        updates['expires_at'] = payload['expires_at']

    auth_required = request.get('auth_level_required') or prof.auth_level
    if 'auth_level_required' in payload:
        auth_required = _validate_auth_level(
            payload['auth_level_required'], 'auth_level_required')
        if not C.auth_level_at_least(auth_required, prof.auth_level):
            raise SignatureError(
                'SIGNATURE_AUTH_TOO_LOW',
                '场景 %s 要求认证等级不低于 %s，实际 %s'
                % (prof.scene, prof.auth_level, auth_required))
        updates['auth_level_required'] = auth_required

    if 'provider_id' in payload:
        provider_id = payload['provider_id']
        if provider_id is not None:
            _validate_provider_capabilities(
                _get_provider_row(ds, provider_id, tenant_id))
        updates['provider_id'] = provider_id

    parts = None
    if participants is not None:
        parts = [_normalize_participant(p, auth_required) for p in participants]
        if not parts:
            raise SignatureError('SIGNATURE_NO_PARTICIPANT', '至少需要一个参与方')
    elif 'auth_level_required' in payload:
        for row in ds.find(TABLE_PARTICIPANT,
                           {'request_id': request_id, 'tenant_id': tenant_id}):
            if not C.auth_level_at_least(row.get('auth_level'), auth_required):
                raise SignatureError(
                    'SIGNATURE_AUTH_TOO_LOW',
                    '参与方 %s 认证等级低于新要求 %s'
                    % (row.get('display_name'), auth_required))

    docs = None
    if documents is not None:
        docs = [_normalize_document(d) for d in documents]
        if not docs:
            raise SignatureError('SIGNATURE_NO_DOCUMENT', '至少需要一个签署文件')
        _assert_documents_linked(
            ds, docs, request['business_object_type'],
            request['business_object_id'], tenant_id)

    now = _now()
    created_by = request.get('requested_by') or 'system'
    with _unit(ds):
        if updates:
            ds.update(TABLE_REQUEST, request_id, updates)
        if parts is not None or docs is not None:
            # 先删任务再删参与方/文件，避免外键引用
            for row in ds.find(TABLE_TASK,
                               {'request_id': request_id, 'tenant_id': tenant_id}):
                ds.delete(TABLE_TASK, row['id'])
        if parts is not None:
            for row in ds.find(TABLE_PARTICIPANT,
                               {'request_id': request_id, 'tenant_id': tenant_id}):
                ds.delete(TABLE_PARTICIPANT, row['id'])
            for part in parts:
                ds.insert(TABLE_PARTICIPANT, dict(
                    part, request_id=request_id, created_at=now,
                    created_by=created_by, tenant_id=tenant_id))
        if docs is not None:
            for row in ds.find(TABLE_DOCUMENT,
                               {'request_id': request_id, 'tenant_id': tenant_id}):
                ds.delete(TABLE_DOCUMENT, row['id'])
            for doc in docs:
                ds.insert(TABLE_DOCUMENT, dict(
                    doc, request_id=request_id, created_at=now,
                    created_by=created_by, tenant_id=tenant_id))
        if parts is not None or docs is not None:
            part_rows = ds.find(TABLE_PARTICIPANT,
                                {'request_id': request_id,
                                 'tenant_id': tenant_id},
                                order_by='order_no ASC, id ASC')
            doc_rows = ds.find(TABLE_DOCUMENT,
                               {'request_id': request_id, 'tenant_id': tenant_id},
                               order_by='id ASC')
            for part in part_rows:
                action = _ROLE_ACTION[part['role']]
                for doc in doc_rows:
                    ds.insert(TABLE_TASK, {
                        'created_at': now,
                        'created_by': created_by,
                        'request_id': request_id,
                        'participant_id': part['id'],
                        'document_id': doc['id'],
                        'action': action,
                        'seq': part['order_no'],
                        'status': 'pending',
                        'tenant_id': tenant_id,
                    })

    return get_request_detail(ds, request_id, tenant_id=tenant_id)


# ------------------------------------------------------------------ 外部托管导入

#: 导入仅接受这两个阶段（更细的签署进度由后续 ERP 事件追加）
IMPORT_STATUSES = ('pending', 'completed')


def _normalize_external_document(raw: Dict[str, Any]) -> Dict[str, Any]:
    doc = _normalize_document(raw)
    signed_id = raw.get('signed_attachment_id')
    if signed_id:
        doc['signed_attachment_id'] = signed_id
        doc['sha256_after'] = raw.get('sha256_after')
        doc['status'] = 'signed'
    return doc


def import_external(ds, payload: Dict[str, Any],
                    participants: Iterable[Dict[str, Any]],
                    documents: Iterable[Dict[str, Any]],
                    *, tenant_id: int) -> Dict[str, Any]:
    """导入外部托管签署（D-ES-14）：平台只同步不发起。

    落 ``origin='external'``，事件 ``source='external'``；完成后按
    D-ES-08 把已推送的签署件回挂 BO（``signed_attachment_id`` 为幂等标记）。
    """
    for key in ('scene', 'business_object_type', 'business_object_id', 'subject'):
        if not payload.get(key):
            raise SignatureError('SIGNATURE_INVALID', '缺少必填字段: %s' % key)
    if payload.get('origin') not in (None, 'external'):
        raise SignatureError('SIGNATURE_INVALID_ORIGIN',
                             '导入接口只接受 origin=external')
    if not _bo_registered(payload['business_object_type']):
        raise SignatureError('SIGNATURE_UNKNOWN_BO',
                             '未登记的业务对象: %s' % payload['business_object_type'])

    prof = _scene_profile(payload['scene'])
    if prof.business_object != payload['business_object_type']:
        raise SignatureError(
            'SIGNATURE_SCENE_MISMATCH',
            '场景 %s 绑定的业务对象是 %s，与传入的 %s 不一致'
            % (prof.scene, prof.business_object, payload['business_object_type']))

    status = payload.get('status') or 'pending'
    if status not in IMPORT_STATUSES:
        raise SignatureError('SIGNATURE_INVALID_STATE',
                             '外部导入仅支持 %s，实际: %r'
                             % ('/'.join(IMPORT_STATUSES), status))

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
    docs = [_normalize_external_document(d) for d in documents]
    if not docs:
        raise SignatureError('SIGNATURE_NO_DOCUMENT', '至少需要一个签署文件')

    provider_id = payload.get('provider_id')
    if provider_id is not None:
        _validate_provider_capabilities(_get_provider_row(ds, provider_id, tenant_id))

    now = _now()
    created_by = payload.get('requested_by') or 'system'
    request_no = payload.get('request_no') or _provider_request_no()

    with _unit(ds):
        request_id = ds.insert(TABLE_REQUEST, {
            'created_at': now,
            'created_by': created_by,
            'request_no': request_no,
            'scene': payload['scene'],
            'origin': 'external',
            'business_object_type': payload['business_object_type'],
            'business_object_id': payload['business_object_id'],
            'provider_id': provider_id,
            'provider_request_id': payload.get('provider_request_id'),
            'subject': payload['subject'],
            'status': 'draft',
            'auth_level_required': auth_required,
            'expires_at': payload.get('expires_at'),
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

        task_status = 'signed' if status == 'completed' else 'pending'
        for part, participant_id in zip(parts, participant_ids):
            action = _ROLE_ACTION[part['role']]
            for document_id in document_ids:
                task = {
                    'created_at': now,
                    'created_by': created_by,
                    'request_id': request_id,
                    'participant_id': participant_id,
                    'document_id': document_id,
                    'action': action,
                    'seq': part['order_no'],
                    'status': task_status,
                    'tenant_id': tenant_id,
                }
                if task_status == 'signed':
                    task['signed_at'] = now
                ds.insert(TABLE_TASK, task)

        record_event(ds, request_id, 'request.created', source='external',
                     provider_id=provider_id, tenant_id=tenant_id,
                     provider_event_id='external:request.created:%s' % request_id,
                     payload={'scene': payload['scene'], 'origin': 'external'})
        record_event(ds, request_id, 'request.submitted', source='external',
                     provider_id=provider_id, tenant_id=tenant_id,
                     provider_event_id='external:request.submitted:%s' % request_id,
                     payload={'provider_request_id': payload.get('provider_request_id')})
        if status == 'completed':
            record_event(ds, request_id, 'request.completed', source='external',
                         provider_id=provider_id, tenant_id=tenant_id,
                         provider_event_id='external:request.completed:%s' % request_id,
                         payload={'imported': True})

    detail = get_request_detail(ds, request_id, tenant_id=tenant_id)
    if status == 'completed':
        completed = _request_or_404(ds, request_id, tenant_id)
        try:
            from meta.services.signature import writeback
            writeback.write_signed_documents(ds, completed, tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - 事件已落库，失败留待补偿
            log.exception('外部导入签署件回写失败: request=%s', request_id)
        _notify_target(ds, completed, 'on_completed', tenant_id)
        detail = get_request_detail(ds, request_id, tenant_id=tenant_id)
    detail['created'] = True
    return detail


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


def _assert_documents_linked(ds, documents, business_object_type: str,
                             business_object_id: int, tenant_id: int) -> None:
    """FR-A6：签署文件必须来自该业务对象已挂接的附件。

    附件存在性 / 租户归属 / ``attachment_links.status='active'`` 挂接关系
    三处校验；create / update / submit 共用同一实现，前端不承担该约束。
    附件模块未启用（表不存在）时跳过，保持单测/离线环境可用。
    """
    if not ds.table_exists(TABLE_ATTACHMENT_LINK):
        return
    from meta.core.tenant_sql_guard import has_tenant_column

    scoped_attachment = has_tenant_column(ds, TABLE_ATTACHMENT)
    scoped_link = has_tenant_column(ds, TABLE_ATTACHMENT_LINK)
    for doc in documents:
        attachment_id = doc.get('source_attachment_id')
        file_name = doc.get('file_name') or attachment_id
        attachment = ds.find_by_id(TABLE_ATTACHMENT, attachment_id)
        if not attachment or attachment.get('status') == 'deleted':
            raise SignatureError('SIGNATURE_INVALID',
                                 '签署文件附件不存在: %s' % file_name)
        if scoped_attachment and attachment.get('tenant_id') != tenant_id:
            raise SignatureError('SIGNATURE_INVALID',
                                 '签署文件附件不属于当前租户: %s' % file_name)
        link_filter = {
            'attachment_id': attachment_id,
            'target_type': business_object_type,
            'target_id': str(business_object_id),
            'status': 'active',
        }
        if scoped_link:
            link_filter['tenant_id'] = tenant_id
        if not ds.find(TABLE_ATTACHMENT_LINK, link_filter, limit=1):
            raise SignatureError(
                'SIGNATURE_INVALID',
                '签署文件未挂接到业务对象 %s#%s: %s'
                % (business_object_type, business_object_id, file_name))


def _freeze_document_hashes(ds, documents, tenant_id) -> None:
    """D-ES-03：提交时以 ``attachments.sha256`` 为唯一真源冻结文件指纹。

    ``sha256_before`` 不接受调用方自证：附件缺失/跨租户/与声明值不一致
    一律拒绝，一致时以附件指纹回写。
    """
    if not ds.table_exists(TABLE_ATTACHMENT):
        return
    from meta.core.tenant_sql_guard import has_tenant_column

    scoped = has_tenant_column(ds, TABLE_ATTACHMENT)
    for doc in documents:
        attachment = ds.find_by_id(TABLE_ATTACHMENT,
                                   doc['source_attachment_id'])
        if not attachment:
            raise Conflict('签署文件附件不存在: %s'
                           % doc['source_attachment_id'])
        if scoped and attachment.get('tenant_id') != tenant_id:
            raise Conflict('签署文件附件不属于当前租户: %s'
                           % doc['source_attachment_id'])
        actual = attachment.get('sha256')
        if not actual:
            raise Conflict('附件缺少内容指纹，无法冻结签署文件: %s'
                           % doc['source_attachment_id'])
        declared = doc.get('sha256_before')
        if declared and declared != actual:
            raise Conflict('签署文件哈希与附件内容不一致: %s'
                           % doc.get('file_name'))
        if declared != actual:
            ds.update(TABLE_DOCUMENT, doc['id'], {'sha256_before': actual})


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
    _assert_documents_linked(ds, documents, request['business_object_type'],
                             request['business_object_id'], tenant_id)

    with _unit(ds):
        _freeze_document_hashes(ds, documents, tenant_id)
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
        sign_links = _issue_sign_links(ds, request_id, tenant_id)

    detail = get_request_detail(ds, request_id, tenant_id=tenant_id)
    detail['sign_links'] = sign_links
    return detail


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


# ------------------------------------------------------------------ 签署链接（外部签署页）

def _issue_sign_links(ds, request_id: int, tenant_id: int) -> List[Dict[str, Any]]:
    """为待签任务签发一次性访问 token；明文只返回本次调用，库内仅存哈希。"""
    request = _request_or_404(ds, request_id, tenant_id)
    expires_at = request.get('expires_at') or _default_expires(15)
    tasks = ds.find(TABLE_TASK, {'request_id': request_id, 'tenant_id': tenant_id})
    links = []
    for task in tasks:
        if task.get('action') not in ('sign', 'approve'):
            continue
        if task.get('status') in C.TASK_TERMINAL:
            continue
        token = secrets.token_urlsafe(32)
        ds.update(TABLE_TASK, task['id'], {
            'access_token_hash': _hash_token(token),
            'token_expires_at': expires_at,
        })
        links.append({
            'task_id': task['id'],
            'document_id': task.get('document_id'),
            'action': task.get('action'),
            'token': token,
            'expires_at': expires_at,
        })
    return links


def _task_by_token(ds, token: str) -> Dict[str, Any]:
    """token → 任务；非法 / 已终结 / 过期分别给出明确错误码。"""
    if not token:
        raise SignatureError('SIGNATURE_TOKEN_INVALID', '签署链接无效', 404)
    rows = ds.find(TABLE_TASK, {'access_token_hash': _hash_token(token)}, limit=1)
    if not rows:
        raise SignatureError('SIGNATURE_TOKEN_INVALID', '签署链接无效或已失效', 404)
    task = rows[0]
    if task.get('status') in C.TASK_TERMINAL:
        raise SignatureError('SIGNATURE_TOKEN_USED', '该签署任务已终结', 410)
    expires_at = task.get('token_expires_at')
    if expires_at and str(expires_at) < _now():
        raise SignatureError('SIGNATURE_TOKEN_EXPIRED', '签署链接已过期', 410)
    return task


def _previous_pending_tasks(ds, task, tenant_id) -> List[Dict[str, Any]]:
    """顺序签署：返回 ``seq`` 更小、仍未完成的 gating 任务。

    并行组（同 ``seq``）互不阻塞；``view`` 任务不参与顺序。
    """
    if task.get('action') not in ('sign', 'approve') or task.get('seq') is None:
        return []
    seq = task['seq']
    siblings = ds.find(TABLE_TASK, {'request_id': task['request_id'],
                                    'tenant_id': tenant_id})
    return [row for row in siblings
            if row['id'] != task['id']
            and row.get('action') in ('sign', 'approve')
            and row.get('seq') is not None and row['seq'] < seq
            and row.get('status') not in ('signed', 'skipped')]


def get_sign_task(ds, token: str) -> Dict[str, Any]:
    """外部签署页数据：只暴露签署所需字段，不含联系方式。"""
    task = _task_by_token(ds, token)
    request_row = ds.find_by_id(TABLE_REQUEST, task['request_id'])
    if not request_row or request_row.get('tenant_id') != task.get('tenant_id'):
        raise NotFound('签署请求不存在')
    # 到期请求在读取时收敛，避免签署页继续展示可操作状态。
    if _expire_request(ds, request_row, task.get('tenant_id')):
        request_row = ds.find_by_id(TABLE_REQUEST, task['request_id'])
    document = (ds.find_by_id(TABLE_DOCUMENT, task['document_id'])
                if task.get('document_id') else None)
    participant = (ds.find_by_id(TABLE_PARTICIPANT, task['participant_id'])
                   if task.get('participant_id') else None)

    # 双形态：厂商具备 hosted_sign 且适配器能返回托管页地址 → hosted，否则平台内嵌。
    caps = provider_capabilities(ds, request_row.get('provider_id'),
                                 request_row.get('tenant_id'))
    mode, sign_url = 'embedded', None
    if 'hosted_sign' in caps and request_row.get('provider_id'):
        provider_row = ds.find_by_id(TABLE_PROVIDER, request_row['provider_id'])
        if provider_row:
            # 适配器缺失/未注册时回退内嵌形态，不阻断签署页加载。
            try:
                adapter = provider_registry.get_provider(provider_row['adapter'])
            except Exception:  # noqa: BLE001
                adapter = None
            resolver = getattr(adapter, 'sign_url', None)
            if callable(resolver):
                sign_url = resolver(request_row, task) or None
                if sign_url:
                    mode = 'hosted'

    from meta.core.instance_info import get_instance_display_name
    brand_name, _ = get_instance_display_name()
    # 水印 = 固定前缀（品牌展示名）+ 签署人 + 日期，前端只做透传渲染。
    watermark_text = ' '.join(
        part for part in (brand_name or '电子签署',
                          (participant or {}).get('display_name'),
                          datetime.now().strftime('%Y-%m-%d')) if part)

    # 延迟导入：ui 模块依赖本模块，模块级导入会形成循环。
    from meta.services.signature.ui import sign_actions

    # P0-1 顺序签署：前序 gating 任务未完成时只读等待，不下发动作。
    waiting = bool(_previous_pending_tasks(ds, task, task.get('tenant_id')))
    if waiting and request_row.get('status') not in C.ACTIVE_REQUEST_STATUSES:
        waiting = False

    return {
        'request': {k: request_row.get(k) for k in (
            'id', 'request_no', 'subject', 'scene', 'status',
            'expires_at', 'business_object_type')},
        'task': {k: task.get(k) for k in (
            'id', 'action', 'status', 'token_expires_at')},
        'actions': [] if waiting else sign_actions(task, request_row['status']),
        'waiting_for_previous': waiting,
        'document': {k: document.get(k) for k in (
            'id', 'file_name', 'mime_type', 'version_no', 'sha256_before')}
        if document else None,
        'participant': {k: participant.get(k) for k in (
            'display_name', 'role', 'party_type')} if participant else None,
        'mode': mode,
        'sign_url': sign_url,
        'brand': {'name': brand_name, 'logo_url': None},
        'watermark_text': watermark_text,
        # token 已由调用方持有；预览地址仅做同源拼接，不再回显 token 哈希。
        'document_preview_url': (
            '/api/v1/signature/sign/%s/documents/%s' % (token, document['id']))
        if document else None,
    }


def submit_sign_action(ds, token: str, action: Optional[str], *,
                       reason: Optional[str] = None,
                       ip: Optional[str] = None,
                       user_agent: Optional[str] = None) -> Dict[str, Any]:
    """外部签署动作：sign / approve / decline；IP 与 UA 随事件留痕。"""
    if action not in ('sign', 'approve', 'decline'):
        raise SignatureError('SIGNATURE_INVALID_ACTION', '签署动作非法: %r' % action)
    task = _task_by_token(ds, token)

    request_row = ds.find_by_id(TABLE_REQUEST, task['request_id'])
    if not request_row or request_row.get('tenant_id') != task.get('tenant_id'):
        raise NotFound('签署请求不存在')
    if request_row['status'] not in C.ACTIVE_REQUEST_STATUSES:
        raise Conflict('签署请求当前状态不可签署: %s' % request_row['status'])
    if action != 'decline' and action != task.get('action'):
        raise SignatureError('SIGNATURE_INVALID_ACTION',
                             '该签署任务仅允许动作 %s' % task.get('action'))
    # P0-1 顺序签署：前序未签完不得提前操作（含拒签）。
    if _previous_pending_tasks(ds, task, task.get('tenant_id')):
        raise SignatureError('SIGNATURE_TASK_NOT_READY',
                             '前序签署尚未完成，请等待后再操作', 409)

    updates: Dict[str, Any] = {}
    if ip:
        updates['sign_ip'] = ip
    if user_agent:
        updates['sign_user_agent'] = user_agent
    payload: Dict[str, Any] = {'action': action}

    if action == 'decline':
        event_type = 'task.declined'
        if reason:
            updates['decline_reason'] = reason
            payload['reason'] = reason
    else:
        event_type = 'task.signed'

    record_event(ds, task['request_id'], event_type, task_id=task['id'],
                 source='platform', payload=payload,
                 task_updates=updates or None,
                 tenant_id=task['tenant_id'])

    updated_task = ds.find_by_id(TABLE_TASK, task['id'])
    updated_request = ds.find_by_id(TABLE_REQUEST, task['request_id'])
    return {
        'task_id': task['id'],
        'action': action,
        'task_status': updated_task['status'],
        'request_status': updated_request['status'],
    }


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


def fail_request(ds, request_id: int, *, tenant_id: int,
                 reason: Optional[str] = None) -> Dict[str, Any]:
    """将进行中的请求收敛为 ``failed``（provider 不可恢复错误/人工判定）。

    事件 ``request.failed`` 是唯一落点：请求状态由事件物化，任务级联跳过，
    并通知 target 的 ``on_failed`` 钩子（默认空实现）。
    """
    request = _request_or_404(ds, request_id, tenant_id)
    if request['origin'] == 'external':
        raise Conflict('外部托管请求不得人工置失败')
    if request['status'] not in C.ACTIVE_REQUEST_STATUSES:
        raise Conflict('仅进行中的请求可置失败，当前: %s' % request['status'])
    reason = (reason or '').strip()
    if not reason:
        raise SignatureError('SIGNATURE_INVALID', '必须填写失败原因', 400)

    with _unit(ds):
        record_event(ds, request_id, 'request.failed', source='manual',
                     provider_id=request.get('provider_id'),
                     payload={'reason': reason},
                     tenant_id=tenant_id)
    return get_request_detail(ds, request_id, tenant_id=tenant_id)


# ------------------------------------------------------------------ 催办

def remind_request(ds, request_id: int, *, tenant_id: int) -> Dict[str, Any]:
    """催办进行中的请求；能力缺失抛 NotSupported（厂商侧重试由适配器负责）。"""
    request = _request_or_404(ds, request_id, tenant_id)
    if request['origin'] == 'external':
        raise provider_registry.NotSupported('外部托管请求只同步结果，平台不得催办')
    if request['status'] not in C.ACTIVE_REQUEST_STATUSES:
        raise Conflict('仅进行中的请求可催办，当前: %s' % request['status'])
    if not request.get('provider_id'):
        raise SignatureError('SIGNATURE_NO_PROVIDER', '请求未绑定服务商', 409)

    provider_row = _get_provider_row(ds, request['provider_id'], tenant_id)
    adapter = provider_registry.get_provider(provider_row['adapter'])
    if 'remind' not in adapter.capabilities():
        raise provider_registry.NotSupported(
            '%s 不支持催办' % provider_row['adapter'])
    adapter.remind(ds, request, tenant_id=tenant_id)
    return {'request_id': request_id, 'reminded': True,
            'status': request['status']}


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

    # P0-2 拒签/撤回级联：剩余未终结任务置 skipped，避免签署页残留可操作入口。
    if event_type == 'task.declined':
        _skip_remaining_tasks(ds, current['id'], tenant_id,
                              exclude_task_id=task_id)
    elif event_type == 'request.cancelled':
        _skip_remaining_tasks(ds, current['id'], tenant_id)
    elif event_type == 'request.failed':
        _skip_remaining_tasks(ds, current['id'], tenant_id)

    # 逆向终态钩子：域侧副作用（清缓存/关待办/通知），BO 主表状态仍不写。
    if event_type == 'task.declined':
        _notify_target(ds, current, 'on_declined', tenant_id)
    elif event_type == 'request.failed':
        _notify_target(ds, current, 'on_failed', tenant_id)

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


def _skip_remaining_tasks(ds, request_id, tenant_id, *,
                          exclude_task_id=None) -> int:
    """拒签/撤回级联：剩余未终结任务直接置 ``skipped``（幂等）。

    不新增事件类型（``EVENT_TYPES`` 保持平台中立），任务状态以物化结果为准。
    """
    count = 0
    for task in ds.find(TABLE_TASK, {'request_id': request_id,
                                     'tenant_id': tenant_id}):
        if exclude_task_id is not None and task['id'] == exclude_task_id:
            continue
        if task.get('status') in C.TASK_TERMINAL:
            continue
        ds.update(TABLE_TASK, task['id'], {'status': 'skipped'})
        count += 1
    return count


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
        completed = _request_or_404(ds, request['id'], tenant_id)
        # D-ES-08：先回写签署件附件（attachments + attachment_links），
        # 再交给 target 做业务侧回写；回写失败只记日志（事件已落库）
        try:
            from meta.services.signature import writeback
            writeback.write_signed_documents(ds, completed, tenant_id=tenant_id)
        except Exception:  # noqa: BLE001
            log.exception('签署件回写失败: request=%s', request['id'])
        _notify_target(ds, completed, 'on_completed', tenant_id)


# ------------------------------------------------------------------ 到期收敛

#: 单批到期扫描上限（签署域数据量小，定时作业与读取懒触发共用）
EXPIRE_LIMIT = 200


def _is_due(request_row) -> bool:
    expires_at = request_row.get('expires_at')
    return bool(expires_at) and str(expires_at) <= _now()


def _expire_request(ds, request_row, tenant_id) -> bool:
    """到期请求收敛：逐任务落 ``task.expired``，再把请求置 ``expired``。

    ``EVENT_TYPES`` 无 ``request.expired``，请求状态直接物化；逐任务事件
    保证证据链可追溯。幂等：已终结请求直接返回 ``False``。
    """
    if request_row.get('status') not in C.ACTIVE_REQUEST_STATUSES:
        return False
    if not _is_due(request_row):
        return False

    with _unit(ds):
        for task in ds.find(TABLE_TASK, {'request_id': request_row['id'],
                                         'tenant_id': tenant_id}):
            if task.get('status') in C.TASK_TERMINAL:
                continue
            record_event(ds, request_row['id'], 'task.expired',
                         task_id=task['id'], source='platform',
                         provider_id=request_row.get('provider_id'),
                         payload={'reason': 'expires_at'},
                         tenant_id=tenant_id)
        latest = ds.find_by_id(TABLE_REQUEST, request_row['id'])
        if latest and latest.get('status') in C.ACTIVE_REQUEST_STATUSES:
            ds.update(TABLE_REQUEST, request_row['id'], {'status': 'expired'})
    latest = ds.find_by_id(TABLE_REQUEST, request_row['id'])
    if latest and latest.get('status') == 'expired':
        _notify_target(ds, latest, 'on_expired', tenant_id)
    return True


def expire_due_requests(ds, *, tenant_id: int,
                        limit: int = EXPIRE_LIMIT) -> Dict[str, Any]:
    """扫描到期未终结请求并收敛为 ``expired``；定时作业与列表懒触发共用。"""
    rows = ds.find(TABLE_REQUEST, {'tenant_id': tenant_id}, order_by='id ASC')
    due = [row for row in rows
           if row.get('status') in C.ACTIVE_REQUEST_STATUSES and _is_due(row)]
    expired: List[int] = []
    for row in due[:limit]:
        if _expire_request(ds, row, tenant_id):
            expired.append(row['id'])
    return {'scanned': len(due), 'expired': expired}


# ------------------------------------------------------------------ 回调

def _task_id_for_provider(ds, request_id: int, provider_task_id,
                          tenant_id: int) -> Optional[int]:
    """厂商任务 ID → 本地任务 ID（回调 / 轮询共用）。"""
    if not provider_task_id:
        return None
    for task in ds.find(TABLE_TASK, {'request_id': request_id,
                                     'tenant_id': tenant_id}):
        if task.get('provider_task_id') == provider_task_id:
            return task['id']
    return None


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

    task_id = _task_id_for_provider(ds, request['id'], event.provider_task_id,
                                    tenant_id)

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
        elif et == 'request.failed':
            request_status = saw_terminal = 'failed'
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

    # 到期请求：无 request.expired 事件，按 expires_at 与事件重放结果补偿，
    # 避免 rebuild_status 把已收敛的 expired 覆写回 in_progress。
    if (saw_terminal is None and request_status in C.ACTIVE_REQUEST_STATUSES
            and _is_due(request)):
        request_status = 'expired'
        completed_at = None

    updates = {'status': request_status}
    if completed_at:
        updates['completed_at'] = completed_at
    ds.update(TABLE_REQUEST, request_id, updates)
    return {'request_id': request_id, 'status': request_status,
            'completed_at': completed_at}


# ------------------------------------------------------------------ 兜底轮询

#: 超过 N 分钟无事件才轮询（spec §4.5）
POLL_STALE_MINUTES = 10
POLL_LIMIT = 50


def _is_stale(ds, request_id: int, tenant_id: int, minutes: int) -> bool:
    last = ds.find(TABLE_EVENT, {'request_id': request_id,
                                 'tenant_id': tenant_id},
                   order_by='id DESC', limit=1)
    if not last:
        return True
    try:
        happened = datetime.strptime(str(last[0].get('occurred_at')),
                                     '%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        return True
    return (datetime.now() - happened).total_seconds() >= minutes * 60


def poll_request(ds, request_id: int, *, tenant_id: int,
                 stale_minutes: int = POLL_STALE_MINUTES,
                 force: bool = False) -> Dict[str, Any]:
    """兜底轮询单条请求：差异以 ``source='poll'`` 落事件（幂等）。"""
    request = _request_or_404(ds, request_id, tenant_id)
    if request['origin'] == 'external':
        raise provider_registry.NotSupported('外部托管请求只同步结果，平台不得轮询')
    if request['status'] not in C.ACTIVE_REQUEST_STATUSES:
        raise Conflict('仅进行中的请求可轮询，当前: %s' % request['status'])
    if not request.get('provider_id'):
        raise SignatureError('SIGNATURE_NO_PROVIDER', '请求未绑定服务商', 409)
    if not force and not _is_stale(ds, request_id, tenant_id, stale_minutes):
        return {'request_id': request_id, 'skipped': True, 'reason': 'fresh'}

    provider_row = _get_provider_row(ds, request['provider_id'], tenant_id)
    adapter = provider_registry.get_provider(provider_row['adapter'])
    try:
        events = adapter.query_status(ds, request, tenant_id=tenant_id) or []
    except (provider_registry.NotSupported, NotImplementedError):
        return {'request_id': request_id, 'skipped': True,
                'reason': 'unsupported'}

    applied: List[str] = []
    duplicates = 0
    for event in events:
        task_id = _task_id_for_provider(ds, request_id, event.provider_task_id,
                                        tenant_id)
        result = record_event(
            ds, request_id, event.event_type, task_id=task_id,
            provider_id=provider_row['id'],
            provider_event_id=event.provider_event_id,
            source='poll', payload=event.payload,
            occurred_at=event.occurred_at, tenant_id=tenant_id)
        if result['duplicate']:
            duplicates += 1
        else:
            applied.append(result['event_type'])
    return {'request_id': request_id, 'skipped': False,
            'applied': applied, 'duplicates': duplicates}


def poll_pending(ds, *, tenant_id: int, limit: int = POLL_LIMIT,
                 stale_minutes: int = POLL_STALE_MINUTES) -> Dict[str, Any]:
    """扫描长时间无事件的进行中请求并逐条轮询；单条失败不影响整批。"""
    rows = ds.find(TABLE_REQUEST, {'tenant_id': tenant_id}, order_by='id ASC')
    targets = [r for r in rows
               if r.get('origin') != 'external'
               and r.get('provider_id')
               and r.get('status') in C.ACTIVE_REQUEST_STATUSES]
    batch = targets[:limit]
    results: List[Dict[str, Any]] = []
    for request in batch:
        try:
            results.append(poll_request(ds, request['id'], tenant_id=tenant_id,
                                        stale_minutes=stale_minutes))
        except Exception as exc:  # noqa: BLE001 - 单条失败留待下轮
            log.exception('兜底轮询失败: request=%s', request['id'])
            results.append({'request_id': request['id'], 'error': str(exc)})
    return {
        'scanned': len(batch),
        'applied': sum(len(r.get('applied') or []) for r in results),
        'failed': sum(1 for r in results if r.get('error')),
        'results': results,
    }


# ------------------------------------------------------------------ 查询

def get_request_detail(ds, request_id: int, *, tenant_id: int) -> Dict[str, Any]:
    request = _request_or_404(ds, request_id, tenant_id)
    if _expire_request(ds, request, tenant_id):
        request = _request_or_404(ds, request_id, tenant_id)
    documents = ds.find(TABLE_DOCUMENT, {'request_id': request_id,
                                         'tenant_id': tenant_id},
                        order_by='version_no ASC')
    # D9：已签文件是否可用只以 signed_attachment_id 是否回流为唯一事实，
    # 前端据此决定是否展示「下载已签文件」（无文件则隐藏，不置灰）。
    for doc in documents:
        signed_id = doc.get('signed_attachment_id')
        doc['signed_available'] = bool(signed_id)
        doc['signed_file_name'] = None
        if signed_id and ds.table_exists(TABLE_ATTACHMENT):
            attachment = ds.find_by_id(TABLE_ATTACHMENT, signed_id)
            doc['signed_file_name'] = (
                (attachment or {}).get('display_name')
                or (attachment or {}).get('original_file_name')
                or doc.get('file_name'))
    return {
        'request': request,
        'participants': ds.find(TABLE_PARTICIPANT, {'request_id': request_id,
                                                    'tenant_id': tenant_id},
                                order_by='order_no ASC'),
        'documents': documents,
        'tasks': ds.find(TABLE_TASK, {'request_id': request_id,
                                      'tenant_id': tenant_id},
                         order_by='seq ASC, id ASC'),
        'created': True,
    }


def get_document(ds, document_id: int, *, tenant_id: Optional[int] = None):
    """签署文件 + 所属请求行。

    登录态传 ``tenant_id`` 做租户校验；签署页 token 流程已由 token 完成归属
    校验，传 ``None`` 只取文件与请求行本身。
    """
    row = ds.find_by_id(TABLE_DOCUMENT, document_id)
    if not row or (tenant_id is not None and row.get('tenant_id') != tenant_id):
        raise SignatureError('SIGNATURE_NOT_FOUND', '签署文件不存在', 404)
    request_row = ds.find_by_id(TABLE_REQUEST, row['request_id'])
    if not request_row:
        raise SignatureError('SIGNATURE_NOT_FOUND', '签署请求不存在', 404)
    return row, request_row


def list_events(ds, request_id: int, *, tenant_id: int) -> List[Dict[str, Any]]:
    """请求事件流（时间线）：事件溯源真源，按写入顺序升序。

    ``payload_json`` 额外解析为 ``payload`` 供前端展示摘要；哈希链字段原样返回。
    """
    _request_or_404(ds, request_id, tenant_id)
    rows = ds.find(TABLE_EVENT, {'request_id': request_id,
                                 'tenant_id': tenant_id},
                   order_by='id ASC')
    for row in rows:
        raw = row.get('payload_json')
        payload = None
        if raw:
            try:
                payload = json.loads(raw) if isinstance(raw, str) else raw
            except (TypeError, ValueError):
                payload = None
        row['payload'] = payload
        # 操作者不落独立列，统一从事件 payload 派生（回调/平台/签署动作同口径）
        row['operator'] = ((payload or {}).get('operator')
                           or (payload or {}).get('signed_by')
                           or (payload or {}).get('requested_by'))
    return rows


def list_requests(ds, *, tenant_id: int, status: Optional[str] = None,
                  statuses: Optional[List[str]] = None,
                  scene: Optional[str] = None,
                  origin: Optional[str] = None,
                  q: Optional[str] = None,
                  business_object_type: Optional[str] = None,
                  business_object_id: Optional[int] = None,
                  limit: int = 50, offset: int = 0):
    """分页列表（返回 ``(rows, total)``）。

    过滤真源：多选状态走 ``status__in``，关键字只在 request_no / subject 上做
    包含匹配（DSL 仅支持 AND，跨列 OR 用 Python 过滤；签署域数据量小）。
    """
    # 读取前先收敛到期请求，避免列表长期显示「签署中」。
    expire_due_requests(ds, tenant_id=tenant_id)

    filters: Dict[str, Any] = {'tenant_id': tenant_id}
    selected = [s for s in (statuses or []) if s] or ([status] if status else [])
    if len(selected) == 1:
        filters['status'] = selected[0]
    elif selected:
        filters['status__in'] = selected
    if scene:
        filters['scene'] = scene
    if origin:
        filters['origin'] = origin
    if business_object_type:
        filters['business_object_type'] = business_object_type
    if business_object_id:
        filters['business_object_id'] = business_object_id

    if q:
        needle = q.lower()
        rows = ds.find(TABLE_REQUEST, filters, order_by='id DESC')
        rows = [row for row in rows
                if needle in str(row.get('request_no') or '').lower()
                or needle in str(row.get('subject') or '').lower()]
        return rows[offset:offset + limit], len(rows)

    total = ds.count(TABLE_REQUEST, filters)
    rows = ds.find(TABLE_REQUEST, filters, order_by='id DESC',
                   limit=limit, offset=offset)
    return rows, total