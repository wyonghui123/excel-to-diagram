# -*- coding: utf-8 -*-
"""人员证件到期扫描作业（HCM P0-1，运维作业 code=`person_credential_expiry`）。

作业只做「枚举租户 + 汇总」，到期规则唯一实现在
``meta.services.person_credential_service.expire_due_identifications``。
"""
from datetime import date
from typing import Any, Dict, Optional

from meta.services.person_credential_service import (
    expire_due_identifications,
)


def _default_data_source():
    from meta.services.query_service import _get_data_source
    try:
        return _get_data_source()
    except Exception:
        return None


def _active_tenant_ids(data_source) -> list:
    """枚举有待扫描证件的租户；读取不跨租户写，仅用于调度分发。"""
    cursor = data_source.execute(
        "SELECT DISTINCT tenant_id FROM person_identifications "
        "WHERE status = 'active' AND expiry_date IS NOT NULL "
        "AND tenant_id IS NOT NULL ORDER BY tenant_id"
    )
    rows = cursor.fetchall()
    return [int(row[0]) for row in rows if row[0] is not None]


def run_expire(data_source=None, as_of: Optional[str] = None) -> Dict[str, Any]:
    """扫描全部租户的证件到期情况并发布事件。

    Args:
        data_source: 可注入数据源（测试用）。
        as_of: 业务日 YYYY-MM-DD，缺省取系统当天。

    Returns:
        汇总 ``{'as_of', 'tenants', 'scanned', 'expired', 'expiring',
        'failed_tenants'}``；单租户异常不影响其他租户。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        return {
            'as_of': as_of or date.today().isoformat(),
            'tenants': 0, 'scanned': 0, 'expired': 0, 'expiring': 0,
            'failed_tenants': ['<data_source_unavailable>'],
        }

    tenant_ids = _active_tenant_ids(ds)
    summary = {
        'as_of': as_of or date.today().isoformat(),
        'tenants': 0,
        'scanned': 0,
        'expired': 0,
        'expiring': 0,
        'failed_tenants': [],
    }
    for tenant_id in tenant_ids:
        try:
            result = expire_due_identifications(
                ds, tenant_id=tenant_id, as_of=as_of)
        except Exception as exc:  # 单租户失败不阻断其余租户
            summary['failed_tenants'].append(
                '%s:%s' % (tenant_id, exc.__class__.__name__))
            continue
        summary['tenants'] += 1
        summary['scanned'] += result['scanned']
        summary['expired'] += result['expired']
        summary['expiring'] += result['expiring']
    return summary