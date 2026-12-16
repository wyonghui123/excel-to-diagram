# -*- coding: utf-8 -*-
"""L3 PII 导出一次性下载令牌（子规格 D-PII-09 / §8）。

口径:
  · 令牌只存 SHA-256 哈希，明文令牌仅在审批通过响应出现一次；
  · TTL 默认 24 小时；消费用条件 UPDATE（``used_at IS NULL``）保证并发只成功一次；
  · 令牌绑定 租户 / 用户 / 对象与导出载荷（列、过滤、格式、用途、原因）；
  · 本模块只做校验与置位，不写审计；审计由导出 API 落 ``access_audit_logs``。
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from meta.core.pii_access_audit import token_hash
from meta.core.tenant_sql_guard import apply_tenant_scope

#: 下载令牌有效期（秒）：24 小时（§8）
EXPORT_TOKEN_TTL_SECONDS = 86400

EXPORT_TOKEN_TABLE = 'pii_export_tokens'

CODE_OK = ''
CODE_REQUIRED = 'PII_EXPORT_TOKEN_REQUIRED'
CODE_FORBIDDEN = 'PII_EXPORT_TOKEN_FORBIDDEN'
CODE_EXPIRED = 'PII_EXPORT_TOKEN_EXPIRED'
CODE_USED = 'PII_EXPORT_TOKEN_USED'


def _user_value(user_id: Any) -> Any:
    """用户主键按数值落库；非数字保持原值（SQLite 动态类型）。"""
    text = str(user_id if user_id is not None else '').strip()
    if text.isdigit():
        return int(text)
    return user_id


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _same_user(left: Any, right: Any) -> bool:
    return str(left if left is not None else '') == str(
        right if right is not None else '')


def issue_export_token(ds, *, tenant_id: int, user_id: Any, user_name: str,
                       object_type: str, payload: Dict[str, Any],
                       purpose_code: str,
                       approval_instance_id: Optional[int] = None,
                       ttl_seconds: int = EXPORT_TOKEN_TTL_SECONDS) -> Dict[str, Any]:
    """签发一次性下载令牌，返回明文 ``token``（只此一次）。"""
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    expires_at = now + timedelta(seconds=int(ttl_seconds))
    token_id = ds.insert(EXPORT_TOKEN_TABLE, {
        'tenant_id': int(tenant_id),
        'user_id': _user_value(user_id),
        'user_name': (user_name or '')[:128],
        'object_type': str(object_type),
        'format': str(payload.get('format') or 'csv'),
        'payload': json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
        'purpose_code': str(purpose_code or ''),
        'approval_instance_id': approval_instance_id,
        'token_hash': token_hash(token),
        'expires_at': expires_at.isoformat(),
        'used_at': None,
        'created_at': now.isoformat(),
    })
    return {
        'token_id': token_id,
        'token': token,
        'expires_in': int(ttl_seconds),
        'expires_at': expires_at.isoformat(),
    }


def load_export_token(ds, token: Any) -> Optional[Dict[str, Any]]:
    """按明文令牌读取令牌行（不解密、不消费）。"""
    if not token:
        return None
    sql, params = apply_tenant_scope(
        'SELECT * FROM %s WHERE token_hash = ?' % EXPORT_TOKEN_TABLE,
        (token_hash(token),), EXPORT_TOKEN_TABLE, data_source=ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def check_export_token(ds, token: Any, *, tenant_id: int, user_id: Any,
                       now: Optional[datetime] = None) -> Dict[str, Any]:
    """校验令牌归属/时效/未使用，返回 ``{'ok', 'code', 'row'}``。"""
    if not token:
        return {'ok': False, 'code': CODE_REQUIRED, 'row': None}
    row = load_export_token(ds, token)
    if not row:
        return {'ok': False, 'code': CODE_REQUIRED, 'row': None}
    if (int(row.get('tenant_id') or 0) != int(tenant_id)
            or not _same_user(row.get('user_id'), user_id)):
        return {'ok': False, 'code': CODE_FORBIDDEN, 'row': row}
    if row.get('used_at'):
        return {'ok': False, 'code': CODE_USED, 'row': row}
    current = now or datetime.now()
    expires_at = _parse_dt(row.get('expires_at'))
    if expires_at is None or expires_at <= current:
        return {'ok': False, 'code': CODE_EXPIRED, 'row': row}
    return {'ok': True, 'code': CODE_OK, 'row': row}


def consume_export_token(ds, token: Any, *, tenant_id: int, user_id: Any,
                         now: Optional[datetime] = None) -> Dict[str, Any]:
    """校验并原子消费令牌（一次性）；``code`` 为空表示成功。"""
    checked = check_export_token(
        ds, token, tenant_id=tenant_id, user_id=user_id, now=now)
    if not checked['ok']:
        return checked

    current = now or datetime.now()
    row = checked['row']
    sql, params = apply_tenant_scope(
        'UPDATE %s SET used_at = ? WHERE id = ? AND used_at IS NULL'
        % EXPORT_TOKEN_TABLE,
        [current.isoformat(), row.get('id')], EXPORT_TOKEN_TABLE,
        tenant_id=tenant_id, data_source=ds)
    cursor = ds.execute(sql, tuple(params))
    if not getattr(ds, 'in_transaction', False):
        ds.commit()
    if getattr(cursor, 'rowcount', 0) != 1:
        return {'ok': False, 'code': CODE_USED, 'row': row}

    row['used_at'] = current.isoformat()
    return {'ok': True, 'code': CODE_OK, 'row': row}