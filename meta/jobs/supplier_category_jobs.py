# -*- coding: utf-8 -*-
"""[2026-12-05] 供应商品类授权定时作业：ASL 到期收敛 + 临期清单。

Spec: docs/superpowers/specs/2026-12-05-supplier-category-spec.md §4.5
Plan: docs/superpowers/plans/2026-12-05-supplier-category-execution-plan.md T3-4

约定：
- 状态收敛全部走 ``VendorCategoryService.expire()``（apply_state + 审计），
  不直接 UPDATE，重复调用幂等；
- 到期：``approved`` / ``suspended`` 且 ``valid_to < run_date`` → ``expired``；
- 临期：``valid_to - run_date <= supplier.category.expiry_warn_days``（默认 30）；
- 单行失败只记 ``failed``，不阻断其余行（JOB-R04）。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.services.vendor_category_service import TABLE, VendorCategoryService

logger = logging.getLogger(__name__)

EXPIRY_WARN_DAYS_PARAM = 'supplier.category.expiry_warn_days'
DEFAULT_EXPIRY_WARN_DAYS = 30


def _as_date(now: Any) -> date:
    if now is None:
        return date.today()
    if isinstance(now, datetime):
        return now.date()
    if isinstance(now, date):
        return now
    return date.fromisoformat(str(now)[:10])


def _get_ds(data_source=None):
    if data_source is not None:
        return data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _warn_days(ds) -> int:
    from meta.core.parameter_reader import read_parameter
    try:
        value = read_parameter(ds, EXPIRY_WARN_DAYS_PARAM,
                               DEFAULT_EXPIRY_WARN_DAYS)
        return int(value)
    except Exception as error:  # noqa: BLE001 - 参数缺失/非法回默认窗口
        logger.debug('[SupplierCategoryJob] 临期预警天数读取失败: %s', error)
        return DEFAULT_EXPIRY_WARN_DAYS


def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def run_vendor_category_expiry(now: Any = None,
                               data_source=None) -> Dict[str, Any]:
    """ASL 到期收敛 + 临期清单。

    返回 ``{'run_date', 'expired', 'expiring', 'failed'}``：
    ``expired`` = 本次置 expired 的 ASL id 列表；``expiring`` = 临期明细；
    ``failed`` = 单行失败明细（``{'asl_id', 'error'}``）。
    """
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    result: Dict[str, Any] = {
        'run_date': run_date.isoformat(),
        'expired': [],
        'expiring': [],
        'failed': [],
    }

    try:
        rows = ds.query(
            'SELECT id, vendor_relation_id, supplier_category_id, status, '
            '       valid_to FROM %s '
            " WHERE status IN ('approved', 'suspended') "
            '   AND valid_to IS NOT NULL' % TABLE)
    except Exception as error:  # noqa: BLE001 - 未迁移环境不阻断其它 cron
        if 'no such table' in str(error).lower():
            logger.info('[SupplierCategoryJob] vendor_categories 不存在，跳过')
            return result
        raise

    service = VendorCategoryService(ds)
    warn_days = _warn_days(ds)
    for row in rows or []:
        asl_id = row.get('id')
        valid_to = _parse_date(row.get('valid_to'))
        if valid_to is None:
            continue
        days_left = (valid_to - run_date).days
        if valid_to < run_date:
            try:
                service.expire(asl_id, reason='供应商品类授权已到期')
            except Exception as error:  # noqa: BLE001 - 逐行失败不阻断
                result['failed'].append({'asl_id': asl_id,
                                         'error': str(error)})
            else:
                result['expired'].append(asl_id)
        elif days_left <= warn_days:
            result['expiring'].append({
                'asl_id': asl_id,
                'vendor_relation_id': row.get('vendor_relation_id'),
                'supplier_category_id': row.get('supplier_category_id'),
                'status': row.get('status'),
                'valid_to': valid_to.isoformat(),
                'days_left': days_left,
            })

    logger.info('[SupplierCategoryJob] expiry date=%s expired=%s expiring=%s '
                'failed=%s', run_date, len(result['expired']),
                len(result['expiring']), len(result['failed']))
    return result