# -*- coding: utf-8 -*-
"""消息记录器：`message_occurrences` 的唯一写入口（spec §5.1 / FR-15）。

- 只负责把「本次事务产生的消息」落成历史快照，不做投递；
- `E` 默认用独立连接写入，业务事务回滚后仍可追溯（fail-open）；
- 同事务、同字段、同消息号按 `dedupe_key` 只留一条。

用法：
    recorder = MessageRecorder(ds)
    recorder.record(
        [{'message_code': 'VAL-0001', 'params': {'field_name': '名称'}}],
        transaction_id='tx-123', source='validation',
        object_type='product', object_id=1, user_id=1,
    )
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from meta.core.message_catalog import get_catalog
from meta.core.tenant_sql_guard import (
    apply_tenant_scope, tenant_insert_parts, tenant_values_parts)

logger = logging.getLogger(__name__)

TABLE = 'message_occurrences'
DEFAULT_RETENTION_DAYS = 180


def _now() -> str:
    return datetime.now().isoformat()


def _dedupe_key(
    source: str, message_code: str, object_type: str,
    object_id: Any, field_id: Optional[str], transaction_id: str,
) -> str:
    raw = '|'.join([
        source or '', message_code or '', '%s:%s' % (object_type or '', object_id or ''),
        field_id or '', transaction_id or '',
    ])
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()


class MessageRecorder:
    """把统一 Message DTO 落成 `message_occurrences`。"""

    def __init__(self, data_source, catalog=None):
        self.ds = data_source
        self.catalog = catalog or get_catalog()

    # ------------------------------------------------------------------ 写入
    def record(
        self,
        messages: Iterable[Dict[str, Any]],
        *,
        transaction_id: Optional[str] = None,
        source: Optional[str] = None,
        user_id: Any = None,
        object_type: Optional[str] = None,
        object_id: Any = None,
        field_id: Optional[str] = None,
        event_id: Optional[int] = None,
        audit_log_id: Optional[int] = None,
        independent: Optional[bool] = None,
    ) -> List[int]:
        """记录一批消息，返回落库的 occurrence id 列表。

        `independent` 为 None 时按消息类型决定：E 独立连接，其余走当前连接。
        """
        if self.ds is None:
            return []
        transaction_id = str(transaction_id or uuid.uuid4())

        ids: List[int] = []
        for raw in messages or []:
            try:
                row = self._build_row(
                    raw,
                    transaction_id=transaction_id,
                    source=source,
                    user_id=user_id,
                    object_type=object_type,
                    object_id=object_id,
                    field_id=field_id,
                    event_id=event_id,
                    audit_log_id=audit_log_id,
                )
                if row is None:
                    continue
                use_independent = (row['message_type'] == 'E'
                                   if independent is None else bool(independent))
                occurrence_id = (
                    self._insert_independent(row) if use_independent
                    else self._insert_same_connection(row)
                )
                if occurrence_id:
                    ids.append(int(occurrence_id))
            except Exception as exc:  # noqa: BLE001 - 记录失败不得阻断业务
                logger.warning('[message] 记录失败 code=%s: %s',
                               raw.get('message_code') if isinstance(raw, dict) else '?', exc)
        return ids

    def _build_row(
        self,
        raw: Dict[str, Any],
        *,
        transaction_id: str,
        source: Optional[str],
        user_id: Any,
        object_type: Optional[str],
        object_id: Any,
        field_id: Optional[str],
        event_id: Optional[int],
        audit_log_id: Optional[int],
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict):
            return None

        definition = self.catalog.get(raw.get('message_code') or '')
        code = (definition.code if definition else raw.get('message_code')) or ''
        if not code:
            logger.warning('[message] 缺少 message_code，跳过: %r', raw)
            return None

        message_type = (raw.get('message_type')
                        or (definition.type if definition else 'I'))
        message_kind = (raw.get('message_kind') or raw.get('kind')
                        or (definition.kind if definition else 'feedback'))
        disposition = (raw.get('disposition')
                       or (definition.disposition if definition else 'info'))
        source = raw.get('source') or source or (definition.source if definition else 'system')
        persist = raw.get('persist') or (definition.persist if definition else None)

        if persist is None:
            persist = 'never' if message_type == 'I' else 'always'
        if persist == 'never':
            return None

        params = dict(raw.get('params') or {})
        text = raw.get('text')
        if not text:
            if definition is not None:
                text = self.catalog.render(code, **params)
            else:
                text = code
        text = str(text)

        expires_in_days = raw.get('expires_in_days') or (
            definition.expires_in_days if definition else None
        ) or DEFAULT_RETENTION_DAYS
        expires_at = (datetime.now() + timedelta(days=int(expires_in_days))).isoformat()

        object_type = raw.get('object_type') or object_type
        object_id = raw.get('object_id', object_id)
        field_id = raw.get('field_id') or field_id
        user_id = raw.get('user_id', user_id)

        return {
            'transaction_id': transaction_id,
            'message_code': code,
            'message_type': message_type,
            'message_kind': message_kind,
            'disposition': disposition,
            'error_code': raw.get('error_code') or (definition.error_code if definition else None),
            'text': text[:2000],
            'params_json': json.dumps(params, ensure_ascii=False) if params else None,
            'object_type': object_type,
            'object_id': int(object_id) if str(object_id).isdigit() else object_id,
            'field_id': field_id,
            'user_id': int(user_id) if str(user_id).isdigit() else user_id,
            'source': source,
            'event_id': event_id,
            'audit_log_id': audit_log_id,
            'acknowledged_at': None,
            'resolved_at': None,
            'expires_at': expires_at,
            'dedupe_key': _dedupe_key(
                source, code, object_type or '', object_id, field_id, transaction_id),
            'created_at': _now(),
        }

    def _insert_same_connection(self, row: Dict[str, Any]) -> Optional[Any]:
        existing = self._find_by_dedupe_key(row['dedupe_key'])
        if existing:
            return existing
        return self.ds.insert(TABLE, row)

    def _insert_independent(self, row: Dict[str, Any]) -> Optional[Any]:
        """独立连接写入（E 专用）；无 DB 路径或不支持时回落当前连接。"""
        db_path = getattr(self.ds, '_db_path', None)
        if not db_path:
            return self._insert_same_connection(row)
        conn = None
        try:
            conn = sqlite3.connect(str(db_path), timeout=5)
            lookup_sql, lookup_params = apply_tenant_scope(
                'SELECT id FROM %s WHERE dedupe_key = ?' % TABLE,
                [row['dedupe_key']], TABLE, data_source=conn)
            existing = conn.execute(lookup_sql, lookup_params).fetchone()
            if existing:
                return existing[0]
            col_suffix, tid = tenant_insert_parts(conn, TABLE)
            val_suffix, _ = tenant_values_parts(conn, TABLE)
            columns = [key for key in row if row[key] is not None]
            placeholders = ', '.join('?' for _ in columns)
            insert_values = [row[key] for key in columns]
            if col_suffix:
                insert_values.extend(tid)
            sql = 'INSERT INTO %s (%s%s) VALUES (%s%s)' % (
                TABLE, ', '.join(columns), col_suffix, placeholders, val_suffix)
            cursor = conn.execute(sql, tuple(insert_values))
            conn.commit()
            return cursor.lastrowid
        except Exception as exc:  # noqa: BLE001 - 锁冲突时退回当前连接
            logger.warning('[message] 独立连接写入失败，回落当前连接: %s', exc)
            return self._insert_same_connection(row)
        finally:
            if conn is not None:
                conn.close()

    def _find_by_dedupe_key(self, dedupe_key: str) -> Optional[Any]:
        try:
            rows = self.ds.find(TABLE, filters={'dedupe_key': dedupe_key}, limit=1)
        except Exception:
            return None
        return rows[0].get('id') if rows else None

    # ------------------------------------------------------------------ 状态
    def acknowledge(self, occurrence_id: Any, user_id: Any = None) -> bool:
        """W/S 的业务确认；`read_at` 仍由收件箱独立维护。"""
        if self.ds is None or occurrence_id is None:
            return False
        row = self.ds.find_by_id(TABLE, int(occurrence_id))
        if not row:
            return False
        if user_id is not None and str(row.get('user_id')) != str(user_id):
            return False
        if row.get('acknowledged_at'):
            return True
        self.ds.update(TABLE, int(occurrence_id), {'acknowledged_at': _now()})
        return True

    def resolve(self, occurrence_id: Any) -> bool:
        if self.ds is None or occurrence_id is None:
            return False
        self.ds.update(TABLE, int(occurrence_id), {'resolved_at': _now()})
        return True
