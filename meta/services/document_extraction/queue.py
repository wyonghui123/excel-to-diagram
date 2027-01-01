# -*- coding: utf-8 -*-
"""抽取队列（M2）：入队去重 / 认领 / 孤儿回收 / 重试 / 取消。

约束（plan §5.3 / §10.3）：
- 状态写入一律 ``ds.insert`` / ``ds.update``；读取使用只读 SELECT。
- 认领在 ``BEGIN IMMEDIATE`` 内完成 SELECT + UPDATE，多 worker 不会重复处理。
- 去重键 = sha256 + doc_type + engine + engine_version，命中 ACTIVE_STATUSES 复用。
"""

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.tenant_context import is_system_scope
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.document_extraction import constants as C
from meta.services.document_extraction import engine as extraction_engine
from meta.services.document_extraction import profile as profile_mod

TABLE = 'attachment_extractions'
FIELD_TABLE = 'attachment_extraction_fields'
ATTACHMENT_TABLE = 'attachments'

STALE_MINUTES = 10
ERROR_MESSAGE_MAX = 500

logger = logging.getLogger(__name__)


class QueueError(Exception):
    """队列业务错误（code 直接进统一错误体）。"""

    def __init__(self, code: str, message: str, status: int = 400):
        self.code = code
        self.message = message
        self.status = status
        super().__init__(message)


# ------------------------------------------------------------------ helpers

def _now() -> str:
    return MetaRepository.now()


def _rows(cursor) -> list:
    if cursor is None:
        return []
    rows = cursor.fetchall()
    cols = [d[0] for d in (cursor.description or [])]
    return [dict(zip(cols, row)) for row in rows]


def _one(cursor) -> Optional[Dict[str, Any]]:
    rows = _rows(cursor)
    return rows[0] if rows else None


def _probe(path: Optional[str], file_name: str,
           ocr_enabled: Optional[bool]):
    """探测通道与引擎；探测失败时退回 XML 引擎（worker 跑起来再报真实错误）。"""
    try:
        decision, spec = extraction_engine.probe(
            path, file_name=file_name, ocr_enabled=ocr_enabled)
        return decision.channel, spec.name, spec.version
    except Exception:
        logger.warning('extraction probe failed: %s', file_name, exc_info=True)
        spec = extraction_engine.get_engine(C.CHANNEL_XML)
        return C.CHANNEL_XML, spec.name, spec.version


def _storage_path(storage_key: Optional[str]) -> Optional[str]:
    if not storage_key:
        return None
    try:
        from meta.services.attachment_storage import get_storage
        return get_storage().local_path(storage_key)
    except Exception:
        logger.warning('resolve storage path failed: %s', storage_key,
                       exc_info=True)
        return None


# ------------------------------------------------------------------ 查询

def find_reusable(ds, *, attachment_sha256: str, doc_type: str, engine: str,
                  engine_version: str,
                  tenant_id: Optional[int]) -> Optional[Dict[str, Any]]:
    placeholders = ','.join('?' * len(C.ACTIVE_STATUSES))
    sql = ('SELECT * FROM %s WHERE COALESCE(tenant_id, -1) = COALESCE(?, -1) '
           'AND attachment_sha256 = ? '
           'AND doc_type = ? AND engine = ? AND engine_version = ? '
           'AND status IN (%s) ORDER BY id DESC LIMIT 1'
           % (TABLE, placeholders))
    params = (tenant_id, attachment_sha256, doc_type, engine, engine_version,
              *C.ACTIVE_STATUSES)
    return _one(ds.execute(sql, params))


def get(ds, extraction_id: int,
        tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE id = ?' % TABLE
    params: list = [extraction_id]
    if tenant_id is not None:
        scope_sql, scope_params = tenant_condition(
            TABLE, ds, tenant_id=tenant_id)
        if scope_sql:
            sql += ' AND ' + scope_sql
            params.extend(scope_params)
        else:
            sql += ' AND tenant_id = ?'
            params.append(tenant_id)
    return _one(ds.execute(sql, tuple(params)))


def list_for_attachment(ds, attachment_id: int,
                        tenant_id: Optional[int] = None) -> list:
    sql = ('SELECT * FROM %s WHERE attachment_id = ? '
           'AND COALESCE(tenant_id, -1) = COALESCE(?, -1) '
           'ORDER BY created_at DESC, id DESC' % TABLE)
    return _rows(ds.execute(sql, (attachment_id, tenant_id)))


# ------------------------------------------------------------------ 入队

def enqueue(ds, *, attachment_id: int, attachment_sha256: str, file_name: str,
            storage_key: Optional[str] = None,
            requested_by: Optional[str] = None,
            doc_type: str = C.DOC_TYPE_VENDOR_INVOICE,
            tenant_id: Optional[int] = None,
            ocr_enabled: Optional[bool] = None,
            force: bool = False) -> Dict[str, Any]:
    """幂等入队；同键活跃行直接复用（返回 created=False）。"""
    path = _storage_path(storage_key)
    channel, engine_name, engine_version = _probe(path, file_name, ocr_enabled)

    existing = find_reusable(ds, attachment_sha256=attachment_sha256,
                             doc_type=doc_type, engine=engine_name,
                             engine_version=engine_version,
                             tenant_id=tenant_id)
    if existing:
        if not force or existing.get('status') == C.STATUS_RUNNING:
            return {'id': existing['id'], 'status': existing['status'],
                    'created': False, 'channel': existing.get('channel'),
                    'engine': existing.get('engine'),
                    'engine_version': existing.get('engine_version')}
        # 重新识别（force + 同 engine_version）：重置原行，清空旧字段结果
        ds.execute(
            'DELETE FROM %s WHERE extraction_id = ? '
            'AND COALESCE(tenant_id, -1) = COALESCE(?, -1)'
            % FIELD_TABLE, (existing['id'], tenant_id))
        ds.update(TABLE, existing['id'], {
            'status': C.STATUS_QUEUED,
            'attempts': 0,
            'error_code': None,
            'error_msg': None,
            'started_at': None,
            'finished_at': None,
            'duration_ms': None,
            'requested_by': requested_by,
        })
        return {'id': existing['id'], 'status': C.STATUS_QUEUED,
                'created': False, 'channel': existing.get('channel'),
                'engine': existing.get('engine'),
                'engine_version': existing.get('engine_version')}

    now = _now()
    payload = {
        'created_at': now,
        'created_by': requested_by or 'system',
        'attachment_id': attachment_id,
        'attachment_sha256': attachment_sha256,
        'doc_type': doc_type,
        'engine': engine_name,
        'engine_version': engine_version,
        'channel': channel,
        'jurisdiction': C.JURISDICTION_CN,
        'status': C.STATUS_QUEUED,
        'disposition': C.DISPOSITION_PENDING,
        'verify_status': C.VERIFY_UNVERIFIED,
        'deduction_status': C.DEDUCTION_NONE,
        'attempts': 0,
        'requested_by': requested_by,
        'tenant_id': tenant_id,
    }
    try:
        new_id = ds.insert(TABLE, payload)
    except Exception as exc:
        text = str(exc).lower()
        if 'unique' in text or 'uq_extraction_dedup' in text:
            existing = find_reusable(
                ds, attachment_sha256=attachment_sha256, doc_type=doc_type,
                engine=engine_name, engine_version=engine_version,
                tenant_id=tenant_id)
            if existing:
                return {'id': existing['id'], 'status': existing['status'],
                        'created': False, 'channel': existing.get('channel'),
                        'engine': existing.get('engine'),
                        'engine_version': existing.get('engine_version')}
        raise QueueError('extraction_enqueue_failed', '入队失败', 500)

    return {'id': new_id, 'status': C.STATUS_QUEUED, 'created': True,
            'channel': channel, 'engine': engine_name,
            'engine_version': engine_version}


def enqueue_for_attachment(ds, attachment: Dict[str, Any], *,
                           requested_by: Optional[str] = None,
                           tenant_id: Optional[int] = None,
                           ocr_enabled: Optional[bool] = None,
                           force: bool = False) -> Dict[str, Any]:
    """上传钩子入口：仅 profile.attachment_categories 命中的附件分类入队。"""
    prof = profile_mod.default_profile()
    if (attachment.get('category') or '') not in prof.attachment_categories:
        return {'created': False, 'skipped': 'category'}
    file_name = (attachment.get('original_file_name')
                 or attachment.get('display_name') or '')
    return enqueue(
        ds,
        attachment_id=attachment['id'],
        attachment_sha256=attachment.get('sha256') or '',
        file_name=file_name,
        storage_key=attachment.get('storage_key'),
        requested_by=requested_by,
        tenant_id=tenant_id if tenant_id is not None
        else attachment.get('tenant_id'),
        ocr_enabled=ocr_enabled,
        force=force,
    )


# ------------------------------------------------------------------ 认领

def claim_next(ds) -> Optional[Dict[str, Any]]:
    """取一条 queued 并置 running（attempts +1）。无任务返回 None。"""
    ds.begin_transaction()
    try:
        # 跨租户 worker 在 system_scope 下领取；否则按当前租户隔离
        if is_system_scope():
            scope_sql, scope_params = '', []
        else:
            scope_sql, scope_params = tenant_condition(TABLE, ds)
        sql = 'SELECT * FROM %s WHERE status = ?' % TABLE
        params = [C.STATUS_QUEUED]
        if scope_sql:
            sql += ' AND ' + scope_sql
            params.extend(scope_params)
        sql += ' ORDER BY created_at, id LIMIT 1'
        row = _one(ds.execute(sql, tuple(params)))
        if row is None:
            ds.commit()
            return None
        attempts = int(row.get('attempts') or 0) + 1
        started_at = _now()
        ds.update(TABLE, row['id'], {
            'status': C.STATUS_RUNNING,
            'attempts': attempts,
            'started_at': started_at,
        })
        ds.commit()
    except Exception:
        ds.rollback()
        raise
    row['status'] = C.STATUS_RUNNING
    row['attempts'] = attempts
    row['started_at'] = started_at
    return row


def requeue_stale(ds, *, minutes: int = STALE_MINUTES) -> int:
    """回收 started_at 超时的 running 行（进程崩溃 / 被 kill）。"""
    cutoff = (datetime.now() - timedelta(minutes=minutes)).strftime(
        '%Y-%m-%d %H:%M:%S')
    # 跨租户 worker 在 system_scope 下回收；否则按当前租户隔离
    if is_system_scope():
        scope_sql, scope_params = '', []
    else:
        scope_sql, scope_params = tenant_condition(TABLE, ds)
    sql = ("SELECT * FROM %s WHERE status = ? AND started_at IS NOT NULL "
           "AND started_at < ?" % TABLE)
    params = [C.STATUS_RUNNING, cutoff]
    if scope_sql:
        sql += ' AND ' + scope_sql
        params.extend(scope_params)
    rows = _rows(ds.execute(sql, tuple(params)))
    for row in rows:
        attempts = int(row.get('attempts') or 0)
        if attempts >= C.MAX_ATTEMPTS:
            ds.update(TABLE, row['id'], {
                'status': C.STATUS_FAILED,
                'error_code': C.ERROR_TIMEOUT,
                'error_msg': 'worker 超时未回写（第 %d 次）' % attempts,
                'finished_at': _now(),
            })
        else:
            ds.update(TABLE, row['id'], {
                'status': C.STATUS_QUEUED,
                'error_code': None,
                'error_msg': None,
                'started_at': None,
            })
    if rows:
        logger.warning('requeued %d stale extraction rows', len(rows))
    return len(rows)


# ------------------------------------------------------------------ 收尾

def finish_success(ds, row: Dict[str, Any], result: Dict[str, Any],
                   *, duration_ms: Optional[int] = None) -> None:
    """成功：字段行 + 头信息在同一事务内落库。"""
    now = _now()
    fields = result.get('fields') or []
    payload = {
        'status': C.STATUS_SUCCEEDED,
        'channel': result.get('channel') or row.get('channel'),
        'engine': result.get('engine') or row.get('engine'),
        'engine_version': (result.get('engine_version')
                           or row.get('engine_version')),
        'doc_type': result.get('doc_type') or row.get('doc_type'),
        'doc_subtype': result.get('doc_subtype'),
        'jurisdiction': (result.get('jurisdiction')
                         or row.get('jurisdiction') or C.JURISDICTION_CN),
        'document_standard': result.get('document_standard'),
        'page_count': result.get('page_count'),
        'warnings_json': _json(result.get('warnings') or []),
        'raw_json': _json(result.get('raw') or {}),
        'error_code': None,
        'error_msg': None,
        'duration_ms': duration_ms,
        'finished_at': now,
    }
    tenant_id = row.get('tenant_id')
    created_by = 'extraction_worker'
    field_rows = [_field_row(row['id'], tenant_id, created_by, now, field)
                  for field in fields]

    ds.begin_transaction()
    try:
        if field_rows:
            ds.batch_insert(FIELD_TABLE, field_rows)
        ds.update(TABLE, row['id'], payload)
        ds.commit()
    except Exception:
        ds.rollback()
        raise


def finish_failure(ds, row: Dict[str, Any], error_code: str, message: str,
                   *, duration_ms: Optional[int] = None) -> None:
    """失败：可重试且未达上限 → 回 queued，否则 failed。"""
    attempts = int(row.get('attempts') or 0)
    retryable = error_code in C.RETRYABLE_ERROR_CODES
    retry = retryable and attempts < C.MAX_ATTEMPTS
    payload = {
        'attempts': attempts,
        'error_code': error_code,
        'error_msg': (message or '')[:ERROR_MESSAGE_MAX],
        'duration_ms': duration_ms,
        'status': C.STATUS_QUEUED if retry else C.STATUS_FAILED,
        'finished_at': None if retry else _now(),
    }
    if retry:
        payload['started_at'] = None
    ds.update(TABLE, row['id'], payload)


def cancel(ds, extraction_id: int) -> Dict[str, Any]:
    """取消：仅 queued 可取消；终态幂等返回，running 与其他状态 409。"""
    row = get(ds, extraction_id)
    if row is None:
        raise QueueError('extraction_not_found', '抽取记录不存在', 404)
    if row['status'] == C.STATUS_QUEUED:
        ds.update(TABLE, extraction_id, {
            'status': C.STATUS_CANCELLED,
            'finished_at': _now(),
        })
        row['status'] = C.STATUS_CANCELLED
        return row
    if row['status'] in (C.STATUS_CANCELLED, C.STATUS_FAILED,
                         C.STATUS_SUCCEEDED, C.STATUS_SKIPPED):
        return row
    raise QueueError('extraction_cancel_rejected',
                     '仅排队中的任务可取消（当前 %s）' % row['status'], 409)


# ------------------------------------------------------------------ 内部

def _json(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, default=str)


def _field_row(extraction_id: int, tenant_id, created_by: str, now: str,
               field: Dict[str, Any]) -> Dict[str, Any]:
    bbox = field.get('bbox') or (None, None, None, None)
    value = field.get('value')
    return {
        'created_at': now,
        'created_by': created_by,
        'extraction_id': extraction_id,
        'field_key': field.get('key'),
        'line_no': int(field.get('line_no') or 0),
        'field_value': None if value is None else str(value),
        'value_type': field.get('value_type'),
        'confidence': field.get('confidence'),
        'is_inferred': 1 if field.get('is_inferred') else 0,
        'is_ambiguous': 1 if field.get('is_ambiguous') else 0,
        'page_no': field.get('page_no'),
        'bbox_x': bbox[0],
        'bbox_y': bbox[1],
        'bbox_w': bbox[2],
        'bbox_h': bbox[3],
        'tenant_id': tenant_id,
    }