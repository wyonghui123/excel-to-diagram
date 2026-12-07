# -*- coding: utf-8 -*-
"""PII 访问审计保留清理（子规格 D-PII-07 §7.3）。

  · 保留期默认 3 年（1095 天），可按法域用 ``PII_AUDIT_RETENTION_DAYS`` 覆盖；
  · 单次最多删除 1000 行（``batch_size`` 只允许调小），避免长事务锁库；
  · 删除前在显式事务内写 `audit_purge_ctx` 占位行，触发器放行本次删除，
    事务提交前删除占位行；异常回滚时占位行一并回滚，审计不可篡改；
  · 删除完成后追加 ``action=query, purpose_code=retention_purge`` 清理审计，
    写审计失败则整体回滚（fail-closed）。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.pii_access_audit import QUERY_ACTION, write_audit
from meta.services.access_audit_query_service import QUERY_OBJECT_TYPE

AUDIT_TABLE = 'access_audit_logs'
PURGE_CTX_TABLE = 'audit_purge_ctx'
PURGE_PURPOSE_CODE = 'retention_purge'
DEFAULT_RETENTION_DAYS = 365 * 3
MAX_BATCH_SIZE = 1000
RETENTION_ENV = 'PII_AUDIT_RETENTION_DAYS'


def _retention_days(value: Optional[int]) -> int:
    if value is not None:
        return max(1, int(value))
    try:
        return max(1, int(os.environ.get(RETENTION_ENV, DEFAULT_RETENTION_DAYS)))
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS


def _distinct_tenants(ds, cutoff: str) -> List[int]:
    rows = ds.query(
        'SELECT DISTINCT tenant_id FROM %s WHERE created_at < ?' % AUDIT_TABLE,
        [cutoff])
    return [int(row['tenant_id']) for row in rows]


def _open_ctx(ds, now: str) -> None:
    ds.execute(
        'INSERT OR REPLACE INTO %s (id, opened_at) VALUES (1, ?)'
        % PURGE_CTX_TABLE, [now])


def _close_ctx(ds) -> None:
    ds.execute('DELETE FROM %s WHERE id = 1' % PURGE_CTX_TABLE)


def _delete_batch(ds, tenant_id: int, cutoff: str, limit: int) -> int:
    cursor = ds.execute(
        'DELETE FROM %s WHERE id IN ('
        'SELECT id FROM %s WHERE tenant_id = ? AND created_at < ? '
        'ORDER BY created_at ASC, id ASC LIMIT ?)'
        % (AUDIT_TABLE, AUDIT_TABLE),
        [tenant_id, cutoff, limit])
    return int(getattr(cursor, 'rowcount', 0) or 0)


def purge_expired(ds, *, tenant_id: Optional[int] = None,
                  retention_days: Optional[int] = None,
                  batch_size: Optional[int] = None,
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """删除超过保留期的审计，返回清理摘要。

    ``tenant_id`` 为空时按库内出现过的租户逐个清理；``batch_size`` 总删除
    上限不超过 1000。调用方若已开启事务（``ds.in_transaction``）则不提交。
    """
    moment = now or datetime.now()
    days = _retention_days(retention_days)
    limit = min(max(1, int(batch_size or MAX_BATCH_SIZE)), MAX_BATCH_SIZE)
    cutoff = (moment - timedelta(days=days)).isoformat()

    tenants = ([int(tenant_id)] if tenant_id is not None
               else _distinct_tenants(ds, cutoff))
    own_tx = not getattr(ds, 'in_transaction', False)
    if own_tx:
        ds.begin_transaction()

    summary: List[Dict[str, int]] = []
    deleted_total = 0
    try:
        _open_ctx(ds, moment.isoformat())
        for tid in tenants:
            remaining = limit - deleted_total
            if remaining <= 0:
                break
            deleted = _delete_batch(ds, tid, cutoff, remaining)
            deleted_total += deleted
            if not deleted:
                continue
            write_audit(
                ds, tenant_id=tid, user_id=None, user_name='system',
                action=QUERY_ACTION, object_type=QUERY_OBJECT_TYPE,
                object_id=None, field_name='',
                purpose_code=PURGE_PURPOSE_CODE,
                reason='deleted=%d;cutoff=%s;retention_days=%d'
                       % (deleted, cutoff, days),
                result='success')
            summary.append({'tenant_id': tid, 'deleted': deleted})
        _close_ctx(ds)
        if own_tx:
            ds.commit()
    except Exception:
        if own_tx:
            ds.rollback()
        raise

    return {
        'deleted': deleted_total,
        'cutoff': cutoff,
        'retention_days': days,
        'tenants': summary,
    }