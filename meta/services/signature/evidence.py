# -*- coding: utf-8 -*-
"""签署证据包（D-ES-11）。

口径（spec §2.8 / §7）：
- 证据包是**派生快照**：生成时从 attachments 复核签署件 sha256，与
  ``signature_documents.sha256_after`` 不一致要显式报错，不得静默放过。
- 包内固定结构：``manifest.json``（文件清单 + 每项 sha256 + 事件范围）、
  ``events.json``（事件流全量，含链哈希）、``documents/``（签署后文件）、
  ``provider/``（厂商存证 / 证书链 / 时间戳凭据，缺失时在 manifest 标注）。
- 证据包 zip 本身也是一条 ``attachments`` 行，以 ``link_role='evidence'``
  回挂 BO（复用 BO 读权限；不新增权限码）。
- 生成状态记 ``evidence.ready`` / ``evidence.failed`` 事件；每份 Bundle 一行，
  重生成 = 新行（旧包只读、可重复下载）。
- :func:`verify_bundle` 提供离线校验（不依赖数据库），供 A-ES-04 使用。
"""

import hashlib
import json
import logging
import os
import zipfile
from io import BytesIO
from typing import Any, Dict, List, Optional, Tuple

from meta.core.metadata_resolver import MetadataResolver
from meta.services import attachment_service
from meta.services.attachment_storage import get_storage
from meta.services.signature import constants as C
from meta.services.signature import providers as provider_registry
from meta.services.signature import service
from meta.services.signature.providers.base import NotSupported
from meta.services.signature.writeback import SYSTEM_USER

log = logging.getLogger(__name__)

TABLE_BUNDLE = MetadataResolver.table_name('signature_evidence_bundle',
                                           'signature_evidence_bundles')
ATTACHMENT_TABLE = 'attachments'

BUNDLE_VERSION = 1
#: 证据包链接角色（平台通用词表
LINK_ROLE = 'evidence'
#: 证据包附件分类（enum attachment_category）
CATEGORY = 'other'
#: 参与方/任务导出字段（认证与留痕）
_PARTICIPANT_FIELDS = ('id', 'role', 'party_type', 'display_name', 'auth_level',
                       'order_no', 'status')
_TASK_FIELDS = ('id', 'participant_id', 'document_id', 'action', 'status',
                'sent_at', 'viewed_at', 'signed_at', 'declined_at',
                'sign_ip', 'sign_user_agent')
_EVENT_FIELDS = ('id', 'event_type', 'source', 'task_id', 'occurred_at',
                 'payload_hash', 'prev_hash', 'event_hash')


def _now() -> str:
    from meta.core.meta_repository import MetaRepository
    return MetaRepository.now()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _payload_digest(payload) -> str:
    text = json.dumps(payload or {}, sort_keys=True, ensure_ascii=False,
                      default=str)
    return _sha256(text.encode('utf-8'))


def _safe_name(name: str) -> str:
    base = os.path.basename(name or '')
    return ''.join(c if c.isalnum() or c in '._-' else '_' for c in base) or 'file'


def _attachment_bytes(ds, attachment_id: int) -> Tuple[
        Optional[bytes], Optional[Dict[str, Any]]]:
    attachment = ds.find_by_id(ATTACHMENT_TABLE, attachment_id)
    if not attachment or attachment.get('status') == 'deleted':
        return None, attachment
    if attachment.get('storage_backend') != 'fs':
        return None, attachment
    try:
        chunks = list(get_storage().iter_chunks(attachment['storage_key']))
    except Exception:  # noqa: BLE001 - 缺失文件在清单里标注
        return None, attachment
    return b''.join(chunks), attachment


def _request_detail(ds, request_id, tenant_id):
    return service.get_request_detail(ds, request_id, tenant_id=tenant_id)


def _load_events(ds, request_id, tenant_id) -> List[Dict[str, Any]]:
    rows = ds.find(service.TABLE_EVENT,
                   {'request_id': request_id, 'tenant_id': tenant_id},
                   order_by='id ASC')
    events = []
    for row in rows:
        item = {key: row.get(key) for key in _EVENT_FIELDS}
        try:
            item['payload'] = json.loads(row.get('payload_json') or '{}')
        except (TypeError, ValueError):
            item['payload'] = {}
        events.append(item)
    return events


def _document_entries(ds, documents) -> Tuple[List[Dict[str, Any]],
                                              List[Tuple[str, bytes]],
                                              List[str],
                                              List[str]]:
    """返回 (清单条目, 待写入文件, 缺失项, 错误)。"""
    entries: List[Dict[str, Any]] = []
    files: List[Tuple[str, bytes]] = []
    missing: List[str] = []
    errors: List[str] = []

    for doc in documents:
        entry = {
            'id': doc['id'],
            'file_name': doc.get('file_name'),
            'mime_type': doc.get('mime_type'),
            'version_no': doc.get('version_no'),
            'sha256_before': doc.get('sha256_before'),
            'sha256_after': doc.get('sha256_after'),
            'signed_attachment_id': doc.get('signed_attachment_id'),
            'signed_file': None,
        }
        attachment_id = doc.get('signed_attachment_id')
        if not attachment_id:
            missing.append('signed_document:%s' % doc['id'])
            entries.append(entry)
            continue

        data, attachment = _attachment_bytes(ds, int(attachment_id))
        if data is None:
            missing.append('signed_document:%s' % doc['id'])
            errors.append('签署件附件不可读: document=%s attachment=%s'
                          % (doc['id'], attachment_id))
            entries.append(entry)
            continue

        digest = _sha256(data)
        path = 'documents/doc-%s-%s' % (doc['id'], _safe_name(doc.get('file_name')))
        entry['signed_file'] = {'path': path, 'sha256': digest,
                                'size': len(data)}
        expected = doc.get('sha256_after')
        if not expected:
            entry['hash_mismatch'] = True
            errors.append('签署件缺少 sha256_after: document=%s' % doc['id'])
        elif digest != expected:
            entry['hash_mismatch'] = True
            errors.append('签署件哈希不匹配: document=%s' % doc['id'])

        files.append((path, data))
        entries.append(entry)

    return entries, files, missing, errors


def _provider_evidence(ds, request, tenant_id) -> Tuple[
        Optional[Tuple[str, bytes]], List[str], Optional[Dict[str, Any]]]:
    """厂商存证（含证书链 / 时间戳凭据）；不可用则标注缺失。"""
    provider_id = request.get('provider_id')
    if not provider_id:
        return None, ['provider_evidence'], None
    row = ds.find_by_id(service.TABLE_PROVIDER, provider_id)
    if not row or row.get('tenant_id') != tenant_id:
        return None, ['provider_evidence'], None

    provider = {'id': row['id'], 'code': row.get('code'),
                'adapter': row.get('adapter')}
    adapter = provider_registry.get_provider(row['adapter'])
    if 'evidence' not in adapter.capabilities():
        return None, ['provider_evidence'], provider
    try:
        payload = adapter.download_evidence(ds, request, tenant_id=tenant_id)
    except (NotSupported, NotImplementedError):
        return None, ['provider_evidence'], provider
    except Exception:  # noqa: BLE001 - 厂商侧失败降级为缺失项
        log.exception('厂商存证下载失败: request=%s', request.get('id'))
        return None, ['provider_evidence'], provider
    if not payload:
        return None, ['provider_evidence'], provider
    return ('provider/evidence.bin', payload), [], provider


def _build_bundle(ds, request, tenant_id) -> Tuple[bytes, Dict[str, Any]]:
    """构建 zip 字节与 manifest（不落库）。"""
    detail = _request_detail(ds, request['id'], tenant_id)
    documents, doc_files, missing, errors = _document_entries(
        ds, detail['documents'])
    provider_file, provider_missing, provider = _provider_evidence(
        ds, request, tenant_id)
    missing.extend(provider_missing)

    events = _load_events(ds, request['id'], tenant_id)
    events_bytes = json.dumps(events, ensure_ascii=False, indent=2,
                              default=str).encode('utf-8')

    files = [('events.json', events_bytes)] + doc_files
    if provider_file:
        files.append(provider_file)

    manifest = {
        'bundle_version': BUNDLE_VERSION,
        'generated_at': _now(),
        'request': {key: request.get(key) for key in (
            'id', 'request_no', 'scene', 'origin', 'subject', 'status',
            'business_object_type', 'business_object_id', 'provider_id',
            'auth_level_required', 'expires_at', 'requested_by')},
        'provider': provider,
        'participants': [{k: row.get(k) for k in _PARTICIPANT_FIELDS}
                         for row in detail['participants']],
        'tasks': [{k: row.get(k) for k in _TASK_FIELDS}
                  for row in detail['tasks']],
        'documents': documents,
        'events': {
            'file': 'events.json',
            'count': len(events),
            'first_id': events[0]['id'] if events else None,
            'last_id': events[-1]['id'] if events else None,
            'last_hash': events[-1]['event_hash'] if events else None,
            'sha256': _sha256(events_bytes),
        },
        'files': [{'path': path, 'sha256': _sha256(data), 'size': len(data)}
                  for path, data in files],
        'missing': missing,
        'errors': errors,
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2,
                                default=str).encode('utf-8')

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('manifest.json', manifest_bytes)
        for path, data in files:
            zf.writestr(path, data)
    return buffer.getvalue(), manifest


def _store_bundle(ds, request, bundle_bytes, tenant_id) -> Dict[str, Any]:
    from werkzeug.datastructures import FileStorage

    request_no = request.get('request_no') or request['id']
    file_storage = FileStorage(stream=BytesIO(bundle_bytes),
                               filename='evidence-%s.zip' % request_no,
                               content_type='application/zip')
    result = attachment_service.upload_and_link(
        file_storage,
        request['business_object_type'],
        int(request['business_object_id']),
        link_role=LINK_ROLE,
        category=CATEGORY,
        display_name='evidence-%s' % request_no,
        user=SYSTEM_USER,
        tenant_id=tenant_id,
    )
    return result.get('attachment') or {}


def get_bundle(ds, bundle_id: int, *, tenant_id: int) -> Dict[str, Any]:
    row = ds.find_by_id(TABLE_BUNDLE, bundle_id)
    if not row or row.get('tenant_id') != tenant_id:
        raise service.NotFound('证据包不存在: %s' % bundle_id)
    row = dict(row)
    try:
        row['manifest'] = json.loads(row.get('manifest_json') or '{}')
    except (TypeError, ValueError):
        row['manifest'] = {}
    return row


def create_bundle(ds, request_id: int, *, tenant_id: int,
                  requested_by: str = 'system') -> Dict[str, Any]:
    """同步生成一份证据包（异步任务基础设施接入前由调用方直接执行）。

    仅终态请求可生成；生成失败也落一行 ``failed`` 并记录 ``evidence.failed``，
    便于重试与审计。
    """
    request = service._request_or_404(ds, request_id, tenant_id)
    if request['status'] not in C.REQUEST_TERMINAL:
        raise service.Conflict('仅终态请求可生成证据包: %s' % request['status'])

    now = _now()
    bundle_id = ds.insert(TABLE_BUNDLE, {
        'request_id': request_id,
        'status': 'generating',
        'tenant_id': tenant_id,
        'created_at': now,
        'created_by': requested_by,
    })

    try:
        bundle_bytes, manifest = _build_bundle(ds, request, tenant_id)
        attachment = _store_bundle(ds, request, bundle_bytes, tenant_id)
        if not attachment.get('id'):
            raise RuntimeError('证据包附件落库失败')
        ds.update(TABLE_BUNDLE, bundle_id, {
            'status': 'ready',
            'attachment_id': attachment['id'],
            'manifest_json': json.dumps(manifest, ensure_ascii=False,
                                        default=str),
            'sha256': _sha256(bundle_bytes),
            'generated_at': _now(),
        })
        service.record_event(
            ds, request_id, 'evidence.ready', source='platform',
            provider_id=request.get('provider_id'),
            provider_event_id='platform:evidence.ready:%s:%s'
                              % (request_id, bundle_id),
            payload={'bundle_id': bundle_id,
                     'sha256': _sha256(bundle_bytes)},
            tenant_id=tenant_id)
    except Exception as exc:  # noqa: BLE001 - 失败必须留痕且可重试
        log.exception('证据包生成失败: request=%s bundle=%s', request_id, bundle_id)
        ds.update(TABLE_BUNDLE, bundle_id, {
            'status': 'failed',
            'generated_at': _now(),
        })
        try:
            service.record_event(
                ds, request_id, 'evidence.failed', source='platform',
                provider_id=request.get('provider_id'),
                provider_event_id='platform:evidence.failed:%s:%s'
                                  % (request_id, bundle_id),
                payload={'bundle_id': bundle_id, 'error': str(exc)[:500]},
                tenant_id=tenant_id)
        except Exception:  # noqa: BLE001 - 失焦事件不得覆盖原始失败
            log.exception('evidence.failed 事件落库失败: bundle=%s', bundle_id)

    return get_bundle(ds, bundle_id, tenant_id=tenant_id)


# ------------------------------------------------------------ 离线校验

def _verify_event_chain(events: List[Dict[str, Any]]) -> List[str]:
    errors: List[str] = []
    prev: Optional[str] = None
    for event in events:
        event_id = event.get('id')
        digest = _payload_digest(event.get('payload'))
        if event.get('payload_hash') != digest:
            errors.append('payload_hash 不匹配: event=%s' % event_id)
        if (event.get('prev_hash') or '') != (prev or ''):
            errors.append('事件链断裂: event=%s' % event_id)
        expected = _sha256(('%s|%s|%s' % (
            event.get('prev_hash') or '', digest,
            event.get('occurred_at'))).encode('utf-8'))
        if event.get('event_hash') != expected:
            errors.append('event_hash 不匹配: event=%s' % event_id)
        prev = event.get('event_hash')
    return errors


def _read_source(source) -> bytes:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    if hasattr(source, 'read'):
        return source.read()
    with open(source, 'rb') as handle:
        return handle.read()


def verify_bundle(source, *, expected_sha256: Optional[str] = None) -> Dict[str, Any]:
    """离线校验证据包（不查数据库）。

    ``source`` 可为 zip 文件路径、bytes 或文件对象；``expected_sha256``
    用于核对 DB 里登记的整体哈希。
    """
    errors: List[str] = []
    warnings: List[str] = []
    data = _read_source(source)
    digest = _sha256(data)
    if expected_sha256 and digest != expected_sha256:
        errors.append('证据包整体哈希不匹配')

    try:
        with zipfile.ZipFile(BytesIO(data)) as zf:
            names = set(zf.namelist())
            if 'manifest.json' not in names:
                return {'ok': False, 'sha256': digest,
                        'errors': ['缺少 manifest.json'], 'warnings': warnings}
            manifest = json.loads(zf.read('manifest.json').decode('utf-8'))

            listed = {'manifest.json'}
            for item in manifest.get('files') or []:
                path = item.get('path')
                listed.add(path)
                if path not in names:
                    errors.append('缺少文件: %s' % path)
                    continue
                blob = zf.read(path)
                if _sha256(blob) != item.get('sha256'):
                    errors.append('文件哈希不匹配: %s' % path)
                if item.get('size') is not None and len(blob) != item.get('size'):
                    errors.append('文件大小不匹配: %s' % path)

            extra = names - listed
            if extra:
                warnings.append('包内存在清单外文件: %s' % sorted(extra))

            events_meta = manifest.get('events') or {}
            if events_meta.get('file') and events_meta['file'] in names:
                events = json.loads(zf.read(events_meta['file']).decode('utf-8'))
                errors.extend(_verify_event_chain(events))
                if events_meta.get('count') is not None \
                        and len(events) != events_meta['count']:
                    errors.append('事件数量与清单不一致')
                if events and events_meta.get('last_hash') \
                        and events[-1].get('event_hash') != events_meta['last_hash']:
                    errors.append('事件末位哈希与清单不一致')

            if manifest.get('missing'):
                warnings.append('清单标注缺失项: %s' % sorted(manifest['missing']))
            if manifest.get('errors'):
                warnings.append('生成时记录的异常: %s' % manifest['errors'])
    except zipfile.BadZipFile:
        return {'ok': False, 'sha256': digest, 'errors': ['不是有效的 zip 包'],
                'warnings': warnings}
    except (UnicodeDecodeError, ValueError) as exc:
        return {'ok': False, 'sha256': digest,
                'errors': ['manifest 解析失败: %s' % exc], 'warnings': warnings}

    return {'ok': not errors, 'sha256': digest, 'errors': errors,
            'warnings': warnings, 'manifest': manifest}