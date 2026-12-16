# -*- coding: utf-8 -*-
"""L4 PII 揭示一次性授权（子规格 D-PII-06 / §6.2 / §13）。

口径:
  · 授权令牌只存 SHA-256 哈希，明文令牌仅在签发响应出现一次；
  · [P2-②] TTL 由控制参数 ``pii_reveal_grant_ttl_seconds`` 决定，
    本模块不保留默认值常量，调用方必须先解析出合法秒数再签发；
  · 消费用条件 UPDATE（``used_at IS NULL``）保证并发只成功一次；
  · 授权绑定 租户 / 用户 / 对象 / 记录 / 字段，任一不匹配即拒绝；
  · 本模块只做校验与置位，不写审计；拒绝码由调用方落 ``access_audit_logs``。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from meta.core.pii_access_audit import (
    GRANT_TABLE,
    read_bounded_int_param,
    token_hash,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

#: [P2-②] L4 授权有效期控制参数（全局零维，秒）
GRANT_TTL_PARAM = 'pii_reveal_grant_ttl_seconds'
#: 合法范围（默认值由参数定义 ``default_value`` 播种，代码不留第二份）
GRANT_TTL_BOUNDS = (60, 3600)

CODE_OK = ''
CODE_REQUIRED = 'PII_GRANT_REQUIRED'
CODE_FORBIDDEN = 'PII_GRANT_FORBIDDEN'
CODE_EXPIRED = 'PII_GRANT_EXPIRED'
CODE_USED = 'PII_GRANT_USED'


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


def grant_ttl_seconds(ds) -> Optional[int]:
    """授权有效期（秒）；None = 参数不可用（调用方 fail-closed）。"""
    return read_bounded_int_param(ds, GRANT_TTL_PARAM, *GRANT_TTL_BOUNDS)


def issue_grant(ds, *, tenant_id: int, user_id: Any, object_type: str,
                object_id: Any, field_name: str, purpose_code: str,
                ttl_seconds: int,
                approval_instance_id: Optional[int] = None) -> Dict[str, Any]:
    """签发一次性授权，返回明文 ``token``（只此一次）。"""
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    expires_at = now + timedelta(seconds=int(ttl_seconds))
    grant_id = ds.insert(GRANT_TABLE, {
        'tenant_id': int(tenant_id),
        'user_id': _user_value(user_id),
        'object_type': str(object_type),
        'object_id': object_id,
        'field_name': str(field_name),
        'purpose_code': str(purpose_code or ''),
        'approval_instance_id': approval_instance_id,
        'token_hash': token_hash(token),
        'expires_at': expires_at.isoformat(),
        'used_at': None,
        'created_at': now.isoformat(),
    })
    return {
        'grant_id': grant_id,
        'token': token,
        'expires_in': int(ttl_seconds),
        'expires_at': expires_at.isoformat(),
    }


def consume_grant(ds, token: Any, *, tenant_id: int, user_id: Any,
                  object_type: str, object_id: Any, field_name: str,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """校验并消费授权。

    返回 ``{'ok': bool, 'code': str, 'grant': row|None}``；``code`` 为空表示成功。
    """
    if not token:
        return {'ok': False, 'code': CODE_REQUIRED, 'grant': None}

    sql, params = apply_tenant_scope(
        'SELECT * FROM %s WHERE token_hash = ?' % GRANT_TABLE,
        (token_hash(token),), GRANT_TABLE, tenant_id=tenant_id,
        data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        return {'ok': False, 'code': CODE_REQUIRED, 'grant': None}
    grant = rows[0]

    if (int(grant.get('tenant_id') or 0) != int(tenant_id)
            or not _same_user(grant.get('user_id'), user_id)):
        return {'ok': False, 'code': CODE_FORBIDDEN, 'grant': grant}
    if (str(grant.get('object_type') or '') != str(object_type)
            or str(grant.get('object_id')) != str(object_id)
            or str(grant.get('field_name') or '') != str(field_name)):
        return {'ok': False, 'code': CODE_FORBIDDEN, 'grant': grant}
    if grant.get('used_at'):
        return {'ok': False, 'code': CODE_USED, 'grant': grant}

    current = now or datetime.now()
    expires_at = _parse_dt(grant.get('expires_at'))
    if expires_at is None or expires_at <= current:
        return {'ok': False, 'code': CODE_EXPIRED, 'grant': grant}

    sql, params = apply_tenant_scope(
        'UPDATE %s SET used_at = ? WHERE id = ? AND used_at IS NULL' % GRANT_TABLE,
        [current.isoformat(), grant.get('id')], GRANT_TABLE,
        tenant_id=tenant_id, data_source=ds)
    cursor = ds.execute(sql, tuple(params))
    if not getattr(ds, 'in_transaction', False):
        ds.commit()
    if getattr(cursor, 'rowcount', 0) != 1:
        return {'ok': False, 'code': CODE_USED, 'grant': grant}

    grant['used_at'] = current.isoformat()
    return {'ok': True, 'code': CODE_OK, 'grant': grant}