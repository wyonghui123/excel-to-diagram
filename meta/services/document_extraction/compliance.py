# -*- coding: utf-8 -*-
"""发票查验登记 / 批量导入（M3 T3-4）。

唯一写入口：``apply_verification()``（plan S-05）。同一 ``invoice_identity`` 的
全部抽取行在**一个事务**内 fan-out 更新，避免同票多行出现不同查验结论。
没有 identity 的记录只更新自身行。
"""

import json
import logging
from typing import Any, Dict, List, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.document_extraction import constants as C

TABLE = 'attachment_extractions'

logger = logging.getLogger(__name__)


class ComplianceError(Exception):
    """查验业务错误（code 直接进统一错误体）。"""

    def __init__(self, code: str, message: str, status: int = 400):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


def _fetch(ds: Any, sql: str, params: tuple) -> List[Dict[str, Any]]:
    cursor = ds.execute(sql, params)
    try:
        rows = cursor.fetchall()
        columns = [item[0] for item in (cursor.description or [])]
    finally:
        close = getattr(cursor, 'close', None)
        if callable(close):
            close()
    return [dict(zip(columns, row)) for row in rows]


def find_rows_by_identity(
    ds: Any,
    invoice_identity: str,
    *,
    tenant_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """按 identity 取同票全部抽取行（含各自 id / 状态）。"""
    if not invoice_identity:
        return []
    clause, extra = tenant_condition(TABLE, ds, tenant_id)
    sql = ('SELECT id, status, invoice_identity FROM %s '
           'WHERE invoice_identity = ?' % TABLE)
    params: List[Any] = [invoice_identity]
    if clause:
        sql += ' AND ' + clause
        params += extra
    return _fetch(ds, sql, tuple(params))


def _target_ids(ds: Any, row: Dict[str, Any],
                tenant_id: Optional[int]) -> List[int]:
    identity = row.get('invoice_identity')
    if identity:
        rows = find_rows_by_identity(ds, identity, tenant_id=tenant_id)
        ids = [int(item['id']) for item in rows
               if item.get('id') is not None]
        if ids:
            return ids
    return [int(row['id'])]


def _build_updates(payload: Dict[str, Any], channel: str) -> Dict[str, Any]:
    status = (payload or {}).get('verify_status')
    if status not in C.VERIFY_STATUSES:
        raise ComplianceError(
            'data_invalid', 'verify_status 非法：%s' % status, 400)

    result_json = payload.get('verify_result_json')
    if result_json is None:
        result_json = payload.get('verify_result')
    if result_json is not None and not isinstance(result_json, str):
        result_json = json.dumps(result_json, ensure_ascii=False)

    verified_at = (None if status == C.VERIFY_UNVERIFIED
                   else MetaRepository.now())
    return {
        'verify_status': status,
        'verify_result_json': result_json,
        'verified_at': verified_at,
        'verify_channel': channel,
    }


def apply_verification(
    ds: Any,
    row: Dict[str, Any],
    payload: Dict[str, Any],
    channel: str,
    *,
    tenant_id: Optional[int] = None,
) -> List[int]:
    """登记查验结论；按 identity 单事务 fan-out，返回受影响行 id。"""
    if channel not in C.VERIFY_CHANNELS:
        raise ComplianceError(
            'data_invalid', 'verify_channel 非法：%s' % channel, 400)
    if row is None or row.get('id') is None:
        raise ComplianceError('extraction_not_found', '抽取记录不存在', 404)

    tid = tenant_id if tenant_id is not None else row.get('tenant_id')
    updates = _build_updates(payload, channel)
    target_ids = _target_ids(ds, row, tid)

    ds.begin_transaction()
    try:
        for extraction_id in target_ids:
            ds.update(TABLE, extraction_id, updates)
        ds.commit()
    except Exception:
        ds.rollback()
        raise
    return target_ids