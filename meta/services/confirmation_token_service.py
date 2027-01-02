# -*- coding: utf-8 -*-
"""[P3-1b 2026-11-23] 动作二次确认令牌（服务端记录制，spec §15 A′）。

单一事实源：
- 动作是否需要确认 → BO YAML ``action_runtime.confirmation``（本模块不判断）；
- 确认是否已发生且未使用 → ``action_confirmations`` 行（本模块是唯一读写方）；
- 绑定的目标与参数 → ``params_digest``（canonical JSON + sha256，重新计算比对）。

令牌是不透明 uuid，不内嵌任何声明；消费用单条 CAS，天然一次性且多实例安全。
"""
import hashlib
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from meta.core.db_path import get_meta_db_path
from meta.core.tenant_sql_guard import (
    apply_tenant_scope, tenant_insert_parts)

logger = logging.getLogger(__name__)

#: 默认有效期（秒）：够用户看清确认弹窗，又不至于长期悬空
DEFAULT_TTL_SECONDS = 300

#: 同一用户同一动作未使用令牌上限（防刷）
MAX_UNUSED_PER_USER = 3

# --- 对外错误码（唯一清单：端点 / Kernel / 前端只认这里的字符串）---
CODE_REQUIRED = 'confirmation_required'
CODE_INVALID = 'confirmation_invalid'
CODE_EXPIRED = 'confirmation_expired'
CODE_CONSUMED = 'confirmation_consumed'
CODE_MISMATCH = 'confirmation_mismatch'
CODE_RATE_LIMITED = 'confirmation_rate_limited'
CODE_NOT_REQUIRED = 'confirmation_not_required'
CODE_UNAVAILABLE = 'confirmation_unavailable'

#: 全部确认相关错误码（供契约测试 / 文档生成遍历）
ERROR_CODES = (
    CODE_REQUIRED, CODE_INVALID, CODE_EXPIRED, CODE_CONSUMED,
    CODE_MISMATCH, CODE_RATE_LIMITED, CODE_NOT_REQUIRED, CODE_UNAVAILABLE,
)


class ConfirmationError(ValueError):
    """确认令牌相关失败；``code`` 为对外错误码（spec §15.4.4）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    """统一存本地无时区字符串（与既有表 DATETIME 列一致）。"""
    return moment.strftime('%Y-%m-%d %H:%M:%S')


def canonical_digest(target_type: Optional[str], target_id: Any,
                     params: Optional[Dict[str, Any]] = None) -> str:
    """目标与关键参数的唯一摘要；签发与校验必须调用本函数（SSOT）。"""
    payload = {
        'target_type': target_type or '',
        'target_id': '' if target_id is None else str(target_id),
        'params': params or {},
    }
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), default=str)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _connect(db_path=None) -> sqlite3.Connection:
    path = Path(db_path or get_meta_db_path())
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _acquire(db_path=None, conn=None):
    """返回 (connection, owned)；conn 由调用方传入时不负责关闭。"""
    if conn is not None:
        return conn, False
    return _connect(db_path), True


def issue(action_ref: str, target_id: Any, user_id: str,
          target_type: Optional[str] = None,
          params: Optional[Dict[str, Any]] = None,
          ttl_seconds: int = DEFAULT_TTL_SECONDS,
          db_path=None, conn=None) -> Dict[str, Any]:
    """签发一次性确认令牌；调用方必须先校验"该动作确实需要确认"。"""
    if not action_ref or target_id in (None, '') or not user_id:
        raise ConfirmationError(
            CODE_INVALID, '签发确认令牌需要 action_ref / target_id / user_id')

    now = _now()
    expires = now + timedelta(seconds=ttl_seconds)
    token = uuid.uuid4().hex
    conn, _owned = _acquire(db_path, conn)
    try:
        count_sql, count_params = apply_tenant_scope(
            'SELECT COUNT(*) FROM action_confirmations '
            'WHERE issued_by=? AND action_ref=? AND consumed_at IS NULL AND expires_at>?',
            (user_id, action_ref, _iso(now)),
            'action_confirmations', data_source=conn)
        unused = conn.execute(count_sql, count_params).fetchone()[0]
        if unused >= MAX_UNUSED_PER_USER:
            raise ConfirmationError(
                CODE_RATE_LIMITED, '未使用的确认令牌过多，请先完成或等待过期')
        col_suffix, tid = tenant_insert_parts(conn, 'action_confirmations')
        insert_values = (token, action_ref, target_type, str(target_id),
                         canonical_digest(target_type, target_id, params),
                         user_id, _iso(now), _iso(expires))
        if col_suffix:
            insert_values = insert_values + tuple(tid)
        conn.execute(
            'INSERT INTO action_confirmations '
            '(id, action_ref, target_type, target_id, params_digest, issued_by, issued_at, expires_at'
            + col_suffix + ') VALUES (' + ','.join('?' for _ in insert_values) + ')',
            insert_values)
        conn.commit()
    finally:
        if _owned:
            conn.close()

    return {
        'token': token,
        'expires_at': _iso(expires),
        'action_ref': action_ref,
        'target_id': str(target_id),
    }


def consume(token: str, action_ref: str, user_id: str,
            target_type: Optional[str] = None,
            target_id: Any = None,
            params: Optional[Dict[str, Any]] = None,
            db_path=None, conn=None) -> Dict[str, Any]:
    """校验并消费令牌（CAS 一次性）；失败抛 ConfirmationError。"""
    if not token:
        raise ConfirmationError(
            CODE_REQUIRED, '该动作需要二次确认，请先获取确认令牌')

    now = _iso(_now())
    conn, _owned = _acquire(db_path, conn)
    try:
        select_sql, select_params = apply_tenant_scope(
            'SELECT * FROM action_confirmations WHERE id=?', (token,),
            'action_confirmations', data_source=conn)
        row = conn.execute(select_sql, select_params).fetchone()
        if not row:
            raise ConfirmationError(CODE_INVALID, '确认令牌不存在')
        if row['issued_by'] != user_id:
            raise ConfirmationError(CODE_INVALID, '确认令牌不属于当前用户')
        if row['action_ref'] != action_ref:
            raise ConfirmationError(CODE_MISMATCH, '确认令牌与动作不匹配')
        if str(row['target_id']) != str(target_id):
            raise ConfirmationError(CODE_MISMATCH, '确认令牌与目标对象不匹配')
        expected = canonical_digest(target_type or row['target_type'], target_id, params)
        if row['params_digest'] != expected:
            raise ConfirmationError(CODE_MISMATCH, '确认令牌与参数不匹配')
        if row['consumed_at']:
            raise ConfirmationError(CODE_CONSUMED, '确认令牌已被使用')
        if row['expires_at'] <= now:
            raise ConfirmationError(CODE_EXPIRED, '确认令牌已过期')

        consume_sql, consume_params = apply_tenant_scope(
            'UPDATE action_confirmations SET consumed_at=?, consumed_by=? '
            'WHERE id=? AND consumed_at IS NULL AND expires_at>?',
            (now, user_id, token, now),
            'action_confirmations', data_source=conn)
        cursor = conn.execute(consume_sql, consume_params)
        conn.commit()
        if cursor.rowcount != 1:
            raise ConfirmationError(CODE_CONSUMED, '确认令牌已被使用或已过期')
        return dict(row)
    finally:
        if _owned:
            conn.close()


def release(token: str, user_id: str, db_path=None, conn=None) -> bool:
    """补偿释放：业务失败时把已消费令牌还原为可用（仅限消费人本人）。

    与 consume 的 CAS 互补；释放失败不影响动作结果，令牌随 TTL 自然过期。
    """
    if not token or not user_id:
        return False
    conn, _owned = _acquire(db_path, conn)
    try:
        release_sql, release_params = apply_tenant_scope(
            'UPDATE action_confirmations SET consumed_at=NULL, consumed_by=NULL '
            'WHERE id=? AND consumed_by=? AND consumed_at IS NOT NULL',
            (token, user_id), 'action_confirmations', data_source=conn)
        cursor = conn.execute(release_sql, release_params)
        conn.commit()
        return cursor.rowcount == 1
    finally:
        if _owned:
            conn.close()


def purge_expired(keep_days: int = 7, db_path=None, conn=None) -> int:
    """清理过期且已消费/已过期的历史行；返回删除行数。"""
    threshold = _iso(_now() - timedelta(days=keep_days))
    conn, _owned = _acquire(db_path, conn)
    try:
        cursor = conn.execute(
            'DELETE FROM action_confirmations WHERE expires_at < ?', (threshold,))
        conn.commit()
        return cursor.rowcount
    finally:
        if _owned:
            conn.close()
