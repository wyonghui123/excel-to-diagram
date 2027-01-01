# -*- coding: utf-8 -*-
"""抽取 API 业务门面（M2）。

职责：权限断言（复用附件链接目标）→ 调 queue / 写字段 / 查验登记。
本模块不拼 HTTP 响应，由 ``meta/api/extraction_api.py`` 统一出口。
"""

import json
from typing import Any, Dict, List, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.tenant_context import current_tenant_id
from meta.services import attachment_service
from meta.services.document_extraction import compliance
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import (
    draft_service,
    profile as profile_mod,
    queue,
)
from meta.services.document_extraction.targets import get_adapter

TABLE = queue.TABLE
FIELD_TABLE = queue.FIELD_TABLE


class ExtractionApiError(Exception):
    """API 业务错误（code/message 直接进统一错误体）。"""

    def __init__(self, code: str, message: str, status: int = 400):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


def _ds():
    return attachment_service._ds()


def _tid(tenant_id: Optional[int]) -> int:
    return int(tenant_id) if tenant_id is not None else current_tenant_id()


def _now() -> str:
    return MetaRepository.now()


def _rows(cursor) -> List[Dict[str, Any]]:
    if cursor is None:
        return []
    rows = cursor.fetchall()
    cols = [d[0] for d in (cursor.description or [])]
    return [dict(zip(cols, row)) for row in rows]


def _one(cursor) -> Optional[Dict[str, Any]]:
    rows = _rows(cursor)
    return rows[0] if rows else None


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    """头行对外结构：去掉 raw_json，JSON 文本列解析为对象。"""
    data = {k: v for k, v in row.items() if k != 'raw_json'}
    for key in ('warnings_json', 'verify_result_json'):
        raw = data.get(key)
        if isinstance(raw, str) and raw:
            try:
                data[key] = json.loads(raw)
            except ValueError:
                pass
    return data


def _load(ds, extraction_id: int, tenant_id: int) -> Dict[str, Any]:
    row = queue.get(ds, extraction_id, tenant_id)
    if row is None:
        raise ExtractionApiError('extraction_not_found', '抽取记录不存在', 404)
    return row


# ------------------------------------------------------------------ 入队/查询

def enqueue_for_attachment(attachment_id: int, *, user: Optional[Dict[str, Any]] = None,
                           tenant_id: Optional[int] = None,
                           force: bool = False) -> Dict[str, Any]:
    tenant = _tid(tenant_id)
    attachment = attachment_service.assert_attachment_access(
        attachment_id, 'update', user=user, tenant_id=tenant)
    ds = _ds()
    result = queue.enqueue_for_attachment(
        ds, attachment,
        requested_by=(user or {}).get('user_name'),
        tenant_id=tenant,
        force=force)
    if result.get('skipped'):
        raise ExtractionApiError('extraction_not_eligible',
                                 '该附件分类不支持抽取', 400)
    result['extraction_id'] = result.get('id')
    return result


def list_for_attachment(attachment_id: int, *,
                        user: Optional[Dict[str, Any]] = None,
                        tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    tenant = _tid(tenant_id)
    attachment_service.assert_attachment_access(
        attachment_id, 'read', user=user, tenant_id=tenant)
    rows = queue.list_for_attachment(_ds(), attachment_id, tenant)
    return [_public(row) for row in rows]


def detail(extraction_id: int, *, user: Optional[Dict[str, Any]] = None,
           tenant_id: Optional[int] = None) -> Dict[str, Any]:
    tenant = _tid(tenant_id)
    row = _load(_ds(), extraction_id, tenant)
    attachment_service.assert_attachment_access(
        row['attachment_id'], 'read', user=user, tenant_id=tenant)
    precheck = None
    if row.get('status') == C.STATUS_SUCCEEDED:
        adapter = _draft_adapter(row)
        precheck = adapter.precheck(
            _ds(), extraction_id, tenant_id=tenant).to_dict()
    return {'extraction': _public(row), 'precheck': precheck}


def list_fields(extraction_id: int, *, user: Optional[Dict[str, Any]] = None,
                tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    tenant = _tid(tenant_id)
    row = _load(_ds(), extraction_id, tenant)
    attachment_service.assert_attachment_access(
        row['attachment_id'], 'read', user=user, tenant_id=tenant)
    return _rows(_ds().execute(
        'SELECT * FROM %s WHERE extraction_id = ? '
        'AND COALESCE(tenant_id, -1) = COALESCE(?, -1) '
        'ORDER BY line_no, id' % FIELD_TABLE, (extraction_id, tenant)))


def patch_field(extraction_id: int, field_id: int, payload: Dict[str, Any], *,
                user: Optional[Dict[str, Any]] = None,
                tenant_id: Optional[int] = None) -> Dict[str, Any]:
    tenant = _tid(tenant_id)
    row = _load(_ds(), extraction_id, tenant)
    attachment_service.assert_attachment_access(
        row['attachment_id'], 'update', user=user, tenant_id=tenant)

    if 'field_value' not in (payload or {}):
        raise ExtractionApiError('data_invalid', '缺少 field_value', 400)

    ds = _ds()
    field = ds.find_by_id(FIELD_TABLE, int(field_id))
    if (not field or int(field.get('extraction_id') or 0) != extraction_id
            or (field.get('tenant_id') is not None
                and int(field['tenant_id']) != tenant)):
        raise ExtractionApiError('extraction_field_not_found',
                                 '字段不存在', 404)

    value = payload.get('field_value')
    updated = {
        'field_value': None if value is None else str(value),
        'corrected_by': (user or {}).get('user_name'),
        'corrected_at': _now(),
        'is_ambiguous': 0,
    }
    ds.update(FIELD_TABLE, int(field_id), updated)
    result = ds.find_by_id(FIELD_TABLE, int(field_id)) or field
    result.update(updated)
    return result


def cancel(extraction_id: int, *, user: Optional[Dict[str, Any]] = None,
           tenant_id: Optional[int] = None) -> Dict[str, Any]:
    tenant = _tid(tenant_id)
    row = _load(_ds(), extraction_id, tenant)
    attachment_service.assert_attachment_access(
        row['attachment_id'], 'update', user=user, tenant_id=tenant)
    return _public(queue.cancel(_ds(), extraction_id))


# ------------------------------------------------------------------ 查验

def record_verification(extraction_id: int, payload: Dict[str, Any], *,
                        user: Optional[Dict[str, Any]] = None,
                        tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """人工登记单条查验结果（M3 换 compliance fan-out）。"""
    tenant = _tid(tenant_id)
    row = _load(_ds(), extraction_id, tenant)
    attachment_service.assert_attachment_access(
        row['attachment_id'], 'update', user=user, tenant_id=tenant)
    _apply_compliance(_ds(), row, payload, C.VERIFY_CHANNEL_MANUAL, tenant)
    return _public(queue.get(_ds(), extraction_id, tenant) or row)


def _apply_compliance(ds, row: Dict[str, Any], payload: Dict[str, Any],
                      channel: str, tenant: Optional[int]) -> List[int]:
    """转调 compliance 唯一写入口，并把业务错误映射为 API 错误。"""
    try:
        return compliance.apply_verification(
            ds, row, payload, channel, tenant_id=tenant)
    except compliance.ComplianceError as exc:
        raise ExtractionApiError(exc.code, exc.message, exc.status)


def import_verification(payload: Any, *, user: Optional[Dict[str, Any]] = None,
                        tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """批量导入查验结果，逐行返回成功/失败原因（M2 最小实现）。"""
    tenant = _tid(tenant_id)
    rows = payload.get('rows') if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ExtractionApiError('data_invalid', 'rows 必须为数组', 400)
    if len(rows) > 1000:
        raise ExtractionApiError('data_invalid', '单次最多 1000 行', 400)

    ds = _ds()
    items = []
    succeeded = 0
    for index, raw in enumerate(rows):
        try:
            touched = _import_one(ds, raw or {}, tenant, user)
            items.append({'index': index, 'ok': True,
                          'extraction_ids': touched})
            succeeded += 1
        except ExtractionApiError as exc:
            items.append({'index': index, 'ok': False,
                          'code': exc.code, 'message': exc.message})
    return {'items': items, 'total': len(rows), 'succeeded': succeeded,
            'failed': len(rows) - succeeded}


def _import_one(ds, raw: Dict[str, Any], tenant: int,
                user: Optional[Dict[str, Any]]) -> List[int]:
    status = raw.get('verify_status') or C.VERIFY_VERIFIED
    apply_payload = {'verify_status': status,
                     'verify_result': raw.get('verify_result')}

    extraction_id = raw.get('extraction_id')
    if extraction_id:
        row = _load(ds, int(extraction_id), tenant)
        attachment_service.assert_attachment_access(
            row['attachment_id'], 'update', user=user, tenant_id=tenant)
        return _apply_compliance(
            ds, row, apply_payload, C.VERIFY_CHANNEL_IMPORT, tenant)

    identity = raw.get('invoice_identity')
    if not identity:
        raise ExtractionApiError('data_invalid',
                                 '缺少 extraction_id 或 invoice_identity', 400)
    rows = compliance.find_rows_by_identity(ds, identity, tenant_id=tenant)
    if not rows:
        raise ExtractionApiError('extraction_not_found', '未找到对应发票', 404)
    touched = set()
    for row in rows:
        touched.update(_apply_compliance(
            ds, row, apply_payload, C.VERIFY_CHANNEL_IMPORT, tenant))
    return sorted(touched)


# ------------------------------------------------------------------ 草稿（M4）

def _draft_adapter(row: Dict[str, Any]):
    """按 profile.draft_target.adapter 查注册表，不在代码里写死目标 BO。"""
    doc_type = row.get('doc_type') or C.DOC_TYPE_VENDOR_INVOICE
    return get_adapter(profile_mod.get_profile(doc_type).draft_target.adapter)


def create_draft(extraction_id: int, *, user: Optional[Dict[str, Any]] = None,
                 tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """预检通过后建目标单据草稿（幂等：已有 draft_target 直接返回）。"""
    tenant = _tid(tenant_id)
    row = _load(_ds(), extraction_id, tenant)
    attachment_service.assert_attachment_access(
        row['attachment_id'], 'update', user=user, tenant_id=tenant)
    try:
        adapter = _draft_adapter(row)
        return adapter.create(
            _ds(), extraction_id, user_name=(user or {}).get('user_name'),
            tenant_id=tenant)
    except draft_service.DraftError as exc:
        raise ExtractionApiError(exc.code, exc.message, exc.status)