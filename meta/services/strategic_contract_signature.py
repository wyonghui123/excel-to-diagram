# -*- coding: utf-8 -*-
"""[v446 2026-12-03] 战略合同发起签署服务（ContractSignatureService）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.6 §8.2 / S-02
      docs/specs/spec-platform-e-signature-2026-12-03.md §4 / §5.1

口径:
  1. 仅 ``pending``（已提交审批、未发布）的合同可发起签署；
  2. ``is_signature_required`` 为假时直接跳过，不创建空请求；
  3. 原始件取当前版本 ``main_attachment_id``（修订期则取待发布版本）；
     调用方可显式传 ``documents`` 覆盖附件推导；
  4. 参与方由调用方提供（内部签署人 + 相对方），服务内不编造联系人；
  5. 幂等由 ``signature_requests.idempotency_key`` 承载，默认不启用，
     需要防重复点击时由调用方显式传入。

创建成功只落 ``signature_request``（draft），不改变合同状态；S-02 发布
门禁仍以请求 ``status='completed'`` 为准。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from meta.core.metadata_resolver import MetadataResolver
from meta.core.action_kernel import inject_user_context
from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services.signature import service as signature_service
from meta.services.signature.service import SignatureError
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

CONTRACT_OBJECT = 'contract'
CONTRACT_TABLE = MetadataResolver.table_name('contract', 'contracts')
VERSION_TABLE = MetadataResolver.table_name('contract_version', 'contract_versions')
ATTACHMENT_TABLE = MetadataResolver.table_name('attachment', 'attachments')

SCENE = 'strategic_contract'
STATUS_PENDING = 'pending'
VERSION_PUBLISHED = 'published'

#: 可发起签署的合同状态（未发布、未终结）
SIGNABLE_STATUSES = frozenset({STATUS_PENDING})


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    try:
        return row.get(key, default)
    except AttributeError:
        return default


class ContractSignatureService:
    """按当前版本正文创建签名请求；依赖可注入，便于契约测试。"""

    def __init__(self, data_source=None, create_draft=None):
        self._ds = data_source
        self._create_draft = create_draft

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def create_draft(self):
        return self._create_draft or signature_service.create_draft

    # ------------------------------------------------------------------ 主流程
    def request(self, contract_id: Any,
                participants: Sequence[Dict[str, Any]],
                documents: Optional[Sequence[Dict[str, Any]]] = None,
                *, idempotency_key: Optional[str] = None,
                requested_by: Optional[str] = None) -> Dict[str, Any]:
        """创建签署请求；返回 ``{contract_id, version_id, skipped, ...}``。"""
        contract = self._load_contract(contract_id)

        if not _truthy(_row_get(contract, 'is_signature_required')):
            return {
                'contract_id': contract_id,
                'version_id': _row_get(contract, 'current_version_id'),
                'skipped': True,
                'reason': 'signature_not_required',
            }

        status = str(_row_get(contract, 'status') or '')
        if status not in SIGNABLE_STATUSES:
            raise ContractError(
                ContractErrorCode.SIGNATURE_STATE_INVALID,
                '仅待审批合同可发起签署（当前 {0}）'.format(status or '空'),
                {'contract_id': contract_id, 'status': status or 'missing'})

        if not participants:
            raise ContractError(
                ContractErrorCode.INVALID_ARGUMENT,
                '缺少签署参与方（participants）',
                {'contract_id': contract_id})

        version = self._resolve_version(contract)
        docs = list(documents) if documents else self._documents_from_version(version)

        tenant_id = _row_get(contract, 'tenant_id')
        payload = {
            'scene': SCENE,
            'origin': 'platform',
            'business_object_type': CONTRACT_OBJECT,
            'business_object_id': contract_id,
            'subject': self._subject(contract),
            'idempotency_key': idempotency_key,
            'requested_by': requested_by,
        }
        detail = self.create_draft(
            self.ds, payload, list(participants), docs, tenant_id=tenant_id)
        request = detail.get('request') or {}

        return {
            'contract_id': contract_id,
            'version_id': _row_get(version, 'id'),
            'signature_request_id': request.get('id'),
            'request_no': request.get('request_no'),
            'status': request.get('status'),
            'created': detail.get('created', True),
            'skipped': False,
        }

    # ------------------------------------------------------------------ 读取
    def _load_contract(self, contract_id: Any) -> Dict[str, Any]:
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE id = ?'.format(CONTRACT_TABLE),
            [contract_id], CONTRACT_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise ContractError(
                ContractErrorCode.CONTRACT_NOT_FOUND,
                '合同不存在: {0}'.format(contract_id),
                {'contract_id': contract_id})
        return rows[0]

    def _resolve_version(self, contract: Dict[str, Any]) -> Dict[str, Any]:
        """取待签署版本：current 已发布（修订期）时改取最新 pending。"""
        version = None
        current_id = _row_get(contract, 'current_version_id')
        if current_id not in (None, ''):
            sql, params = apply_tenant_scope(
                'SELECT * FROM {0} WHERE id = ?'.format(VERSION_TABLE),
                [current_id], VERSION_TABLE, data_source=self.ds)
            rows = self.ds.query(sql, params)
            candidate = rows[0] if rows else None
            if candidate and str(_row_get(candidate, 'status') or '') != VERSION_PUBLISHED:
                version = candidate

        if version is None:
            sql, params = apply_tenant_scope(
                'SELECT * FROM {0} WHERE contract_id = ? AND status = ? '
                'ORDER BY version_no DESC LIMIT 1'.format(VERSION_TABLE),
                [_row_get(contract, 'id'), STATUS_PENDING], VERSION_TABLE,
                data_source=self.ds)
            rows = self.ds.query(sql, params)
            version = rows[0] if rows else None

        if version is None:
            raise ContractError(
                ContractErrorCode.VERSION_NOT_FOUND,
                '合同没有待签署版本',
                {'contract_id': _row_get(contract, 'id')})
        if not _row_get(version, 'main_attachment_id'):
            raise ContractError(
                ContractErrorCode.INVALID_ARGUMENT,
                '当前版本缺少正文附件（main_attachment_id）',
                {'contract_id': _row_get(contract, 'id'),
                 'version_id': _row_get(version, 'id')})
        return version

    def _documents_from_version(self, version: Dict[str, Any]) -> List[Dict[str, Any]]:
        attachment_id = _row_get(version, 'main_attachment_id')
        sql, params = apply_tenant_scope(
            'SELECT * FROM {0} WHERE id = ?'.format(ATTACHMENT_TABLE),
            [attachment_id], ATTACHMENT_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        attachment = rows[0] if rows else None
        if not attachment:
            raise ContractError(
                ContractErrorCode.INVALID_ARGUMENT,
                '正文附件不存在: {0}'.format(attachment_id),
                {'version_id': _row_get(version, 'id'),
                 'attachment_id': attachment_id})
        return [{
            'source_attachment_id': attachment_id,
            'file_name': (_row_get(attachment, 'original_file_name')
                          or 'contract-version-{0}'.format(
                              _row_get(version, 'version_no'))),
            'mime_type': _row_get(attachment, 'mime_type'),
            'sha256_before': _row_get(attachment, 'sha256'),
        }]

    @staticmethod
    def _subject(contract: Dict[str, Any]) -> str:
        return str(_row_get(contract, 'title')
                   or _row_get(contract, 'contract_no')
                   or '合同 {0}'.format(_row_get(contract, 'id')))


def request_signature_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`contract.request_signature`（创建签署请求，发布前置）。"""
    inject_user_context()
    params = params or {}
    contract_id = (params.get('contract_id') or params.get('contract')
                   or params.get('id'))
    if contract_id in (None, ''):
        return ContractError(
            ContractErrorCode.ACTION_ERROR, '缺少 contract_id'
        ).to_receipt()
    try:
        data = ContractSignatureService().request(
            contract_id,
            participants=params.get('participants') or [],
            documents=params.get('documents'),
            idempotency_key=params.get('idempotency_key'),
            requested_by=params.get('requested_by'))
        message = '无需签署，已跳过' if data.get('skipped') else '已创建签署请求'
        return {'success': True, 'data': data, 'message': message,
                'code': 'OK'}
    except ContractError as error:
        logger.info('[ContractSignature] 发起被拒绝 id=%s code=%s: %s',
                    contract_id, error.code, error.message)
        return error.to_receipt()
    except SignatureError as error:
        logger.info('[ContractSignature] 签署服务拒绝 id=%s code=%s: %s',
                    contract_id, error.code, error.message)
        return {'success': False, 'data': None, 'message': error.message,
                'code': error.code}
    except Exception as error:  # noqa: BLE001 - 框架异常统一转动作失败回执
        logger.exception('[ContractSignature] 发起失败 id=%s', contract_id)
        return {'success': False, 'data': None, 'message': str(error),
                'code': ContractErrorCode.ACTION_ERROR}


__all__ = [
    'ContractSignatureService',
    'request_signature_handler',
]