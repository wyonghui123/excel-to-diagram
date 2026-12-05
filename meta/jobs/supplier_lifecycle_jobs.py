# -*- coding: utf-8 -*-
"""[2026-12-05] 供应商生命周期定时作业：资质到期 / 黑名单到期。

依据: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md
      FR-P1-03（到期提醒与待复评）/ FR-P1-07（黑名单到期自动失效）

约定:
  · 两个入口互相独立，可被调度器分别调用；状态收敛，重复调用幂等；
  · ``run_qualification_expiry`` 复用 ``refresh_qualification_statuses``：
    过期 → expired，进入提醒窗口 → expiring，并产出 ``reminders`` 清单
    （含 ``days_left``），待办/消息触达由通知订阅方消费，本期不内置渠道
    —— 与战略合同 ``run_reminders`` 的平台约定一致；
  · ``run_blacklist_expiry`` 复用 ``expire_blacklists``：到期 → expired
    并级联关系 blacklisted → exited；**不自动恢复 qualified**（FR-P1-07）。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.services.supplier_blacklist_service import expire_blacklists
from meta.services.supplier_qualification_service import (
    QUALIFICATION_TABLE,
    TYPE_TABLE,
    refresh_qualification_statuses,
)

logger = logging.getLogger(__name__)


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


def _expiring_reminders(data_source, ids: List[Any],
                        run_date: date) -> List[Dict[str, Any]]:
    """按资质 id 补充提醒明细；查询失败降级为仅含 id。"""
    if not ids:
        return []
    marks = ','.join('?' for _ in ids)
    try:
        rows = data_source.query(
            'SELECT q.id AS qualification_id, q.party_relation_id, '
            '       q.qualification_type_id, t.code AS type_code, '
            '       t.name AS type_name, q.valid_to '
            'FROM %s q LEFT JOIN %s t ON t.id = q.qualification_type_id '
            'WHERE q.id IN (%s)' % (QUALIFICATION_TABLE, TYPE_TABLE, marks),
            list(ids))
    except Exception as error:  # noqa: BLE001 - 缺表/查询失败不阻断任务
        logger.debug('[supplier_jobs] 提醒明细查询失败: %s', error)
        return [{'qualification_id': item} for item in ids]
    reminders: List[Dict[str, Any]] = []
    for row in rows or []:
        item = dict(row)
        valid_to = item.get('valid_to')
        if valid_to not in (None, ''):
            try:
                item['days_left'] = (date.fromisoformat(
                    str(valid_to)[:10]) - run_date).days
            except ValueError:
                item['days_left'] = None
        else:
            item['days_left'] = None
        reminders.append(item)
    return reminders


# ------------------------------------------------------------------ 资质到期
def run_qualification_expiry(now: Any = None,
                             data_source=None) -> Dict[str, Any]:
    """资质过期收敛 + 到期提醒清单。"""
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    result = refresh_qualification_statuses(ds, today=run_date) or {}
    expired_ids = list(result.get('expired_ids') or [])
    expiring_ids = list(result.get('expiring_ids') or [])
    reminders = _expiring_reminders(ds, expiring_ids, run_date)
    logger.info('[SupplierJob] qualification expiry date=%s expired=%s '
                'expiring=%s', run_date, len(expired_ids), len(expiring_ids))
    return {
        'run_date': run_date.isoformat(),
        'expired_ids': expired_ids,
        'expiring_ids': expiring_ids,
        'reminders': reminders,
        'expired': len(expired_ids),
        'expiring': len(expiring_ids),
        'failed': [],
    }


# ---------------------------------------------------------------- 黑名单到期
def run_blacklist_expiry(now: Any = None,
                         data_source=None) -> Dict[str, Any]:
    """黑名单到期失效，并级联关系退出。"""
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    result = expire_blacklists(ds, today=run_date) or {}
    expired_ids = list(result.get('expired_ids') or [])
    exited_ids = list(result.get('exited_relation_ids') or [])
    logger.info('[SupplierJob] blacklist expiry date=%s expired=%s exited=%s',
                run_date, len(expired_ids), len(exited_ids))
    return {
        'run_date': run_date.isoformat(),
        'expired_ids': expired_ids,
        'exited_relation_ids': exited_ids,
        'expired': len(expired_ids),
        'exited': len(exited_ids),
        'failed': [],
    }


# ---------------------------------------------------------------- 临时有效期到期
TEMPORARY_WARN_DAYS_PARAM = 'supplier.temporary.expiry_warn_days'
DEFAULT_TEMPORARY_WARN_DAYS = 7


def _temporary_warn_days(ds) -> int:
    try:
        from meta.core.control_parameter_service import ControlParameterResolver

        value = ControlParameterResolver(ds).resolve(
            TEMPORARY_WARN_DAYS_PARAM, {})
        return int(value)
    except Exception as error:  # noqa: BLE001 - 参数缺失/非法回默认窗口
        logger.debug('[SupplierJob] 临时到期预警天数读取失败: %s', error)
        return DEFAULT_TEMPORARY_WARN_DAYS


def run_temporary_expiry(now: Any = None,
                         data_source=None) -> Dict[str, Any]:
    """临时供应商到期回退 + 临期预警清单（FR-P2-03）。

    到期只回 prospective（不自动转 qualified）；预警窗口由控制参数
    ``supplier.temporary.expiry_warn_days`` 控制，默认 7 天。
    """
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    from meta.services.supplier_lifecycle_service import (
        SupplierLifecycleService)

    service = SupplierLifecycleService(ds)
    expiring = service.expiring_temporary_relations(
        today=run_date, warn_days=_temporary_warn_days(ds))
    expired = service.expire_temporary_relations(today=run_date)
    logger.info('[SupplierJob] temporary expiry date=%s expired=%s '
                'expiring=%s', run_date, expired, len(expiring))
    return {
        'run_date': run_date.isoformat(),
        'expired': expired,
        'expiring': len(expiring),
        'reminders': expiring,
        'failed': [],
    }