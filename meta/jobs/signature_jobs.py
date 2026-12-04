# -*- coding: utf-8 -*-
"""[电子签署 P1 2026-12-04] 签署请求到期收敛作业（全租户）。

口径（spec-platform-e-signature-p1-closure §3.2）:
  · 到期规则唯一实现是 ``service.expire_due_requests``（含 ``_is_due``），
    作业只负责枚举租户并显式传 ``tenant_id`` 调用，不重写判断。
  · 权威路径为定时作业全租户扫描；读路径懒收敛仅作即时性兜底。
  · 单租户异常隔离：失败租户记入 ``failed_tenants``，不中断其他租户。
  · 幂等：已是 ``expired`` 的请求不会重复记录事件（由服务层保证）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

from meta.services.signature import constants as C
from meta.services.signature import service

logger = logging.getLogger(__name__)


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def run_expire(ds=None) -> Dict[str, Any]:
    """枚举活动请求所在租户，逐租户收敛到期请求（``expired``）。

    返回 ``{tenants, scanned, expired, failed_tenants}``：
    ``tenants`` 为扫描租户数，``scanned`` 为到期候选数，
    ``expired`` 为本轮实际收敛数，``failed_tenants`` 为异常租户 ID 列表。
    """
    ds = ds or _get_ds()
    statuses = sorted(C.ACTIVE_REQUEST_STATUSES)
    placeholders = ','.join(['?'] * len(statuses))
    cursor = ds.execute(
        'SELECT DISTINCT tenant_id FROM %s '
        'WHERE status IN (%s) AND tenant_id IS NOT NULL'
        % (service.TABLE_REQUEST, placeholders),
        tuple(statuses))
    tenant_ids: List[int] = sorted(
        {int(row[0]) for row in (cursor.fetchall() or [])})

    scanned = 0
    expired = 0
    failed_tenants: List[int] = []
    for tenant_id in tenant_ids:
        try:
            stats = service.expire_due_requests(ds, tenant_id=tenant_id)
        except Exception as exc:  # noqa: BLE001 - 单租户失败不影响其他租户
            logger.exception('[SignatureJob] 到期收敛失败 tenant=%s', tenant_id)
            failed_tenants.append(tenant_id)
            continue
        scanned += int(stats.get('scanned') or 0)
        expired += len(stats.get('expired') or [])

    result = {
        'tenants': len(tenant_ids),
        'scanned': scanned,
        'expired': expired,
        'failed_tenants': failed_tenants,
    }
    logger.info('[SignatureJob] expiry run tenants=%s scanned=%s expired=%s failed=%s',
                result['tenants'], scanned, expired, len(failed_tenants))
    return result


__all__ = ['run_expire']