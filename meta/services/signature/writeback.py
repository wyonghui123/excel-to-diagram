# -*- coding: utf-8 -*-
"""签署件回写（D-ES-08）。

口径：
- 请求进入 ``completed`` 后，按 ``signature_documents`` 逐份向适配器
  ``download_signed`` 取签署件字节，走附件平台新建 ``attachments`` 行，
  并以 ``link_role='signed'`` 回挂 BO（``attachment_links``）。
- **不写 BO 主表业务字段**：签署是旁挂事实，BO 只接收附件引用。
- 回填 ``signature_documents.sha256_after`` / ``signed_attachment_id``，
  该字段同时充当幂等标记：已回写的文档直接跳过。
- 适配器不支持（``NotSupported``，如 P0 桩）或附件写失败只记日志跳过，
  绝不伪造附件；事件已落库，可由后续补偿重试。
"""

import hashlib
import logging
import os
from io import BytesIO
from typing import Any, Dict, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.services import attachment_service
from meta.services.signature import providers as provider_registry
from meta.services.signature.providers.base import NotSupported

log = logging.getLogger(__name__)

TABLE_DOCUMENT = MetadataResolver.table_name('signature_document', 'signature_documents')
TABLE_PROVIDER = MetadataResolver.table_name('signature_provider', 'signature_providers')

#: 回写属系统动作：附件平台按目标资源鉴权，这里用系统身份跳过用户权限校验
SYSTEM_USER = {'user_id': 'system', 'user_name': 'e-signature', 'is_admin': True}

#: 签署件角色（meta/core/link_roles.py 业务词表）
LINK_ROLE = 'signed'
#: 附件分类（enum attachment_category）
CATEGORY = 'contract'


def _adapter_for(ds, request, tenant_id) -> Optional[Any]:
    provider_id = request.get('provider_id')
    if not provider_id:
        return None
    row = ds.find_by_id(TABLE_PROVIDER, provider_id)
    if not row or row.get('tenant_id') != tenant_id:
        log.warning('签署件回写跳过：服务商不存在 provider=%s', provider_id)
        return None
    return provider_registry.get_provider(row['adapter'])


def _file_name(document: Dict[str, Any]) -> str:
    return document.get('file_name') or 'signed.pdf'


def _display_name(file_name: str) -> str:
    return '%s-signed' % os.path.splitext(file_name)[0]


def _store(ds, request, document, payload: bytes, tenant_id: int) -> Dict[str, Any]:
    """走附件平台公共接口落库并回挂 BO（不碰私有 _insert_*）。"""
    from werkzeug.datastructures import FileStorage

    file_name = _file_name(document)
    file_storage = FileStorage(stream=BytesIO(payload), filename=file_name,
                               content_type='application/pdf')
    result = attachment_service.upload_and_link(
        file_storage,
        request['business_object_type'],
        int(request['business_object_id']),
        link_role=LINK_ROLE,
        category=CATEGORY,
        display_name=_display_name(file_name),
        user=SYSTEM_USER,
        tenant_id=tenant_id,
    )
    return result.get('attachment') or {}


def write_signed_documents(ds, request: Dict[str, Any], *, tenant_id: int) -> None:
    """回写签署件（幂等）。异常只记日志，不影响已落库的事件与请求状态。"""
    adapter = _adapter_for(ds, request, tenant_id)
    if adapter is None:
        return

    documents = ds.find(TABLE_DOCUMENT,
                        {'request_id': request['id'], 'tenant_id': tenant_id},
                        order_by='id ASC')
    for document in documents:
        if document.get('signed_attachment_id'):
            continue
        try:
            payload = adapter.download_signed(ds, request, document,
                                              tenant_id=tenant_id)
        except NotSupported:
            log.info('适配器未接入签署件下载，跳过回写: document=%s',
                     document.get('id'))
            continue
        except Exception:  # noqa: BLE001 - 单份失败不影响其余文档
            log.exception('签署件下载失败: document=%s', document.get('id'))
            continue
        if not payload:
            log.warning('签署件下载为空，跳过回写: document=%s', document.get('id'))
            continue

        try:
            attachment = _store(ds, request, document, payload, tenant_id)
        except Exception:  # noqa: BLE001 - 回写失败留待补偿重试
            log.exception('签署件附件回写失败: document=%s', document.get('id'))
            continue

        ds.update(TABLE_DOCUMENT, document['id'], {
            'signed_attachment_id': attachment.get('id'),
            'sha256_after': hashlib.sha256(payload).hexdigest(),
        })