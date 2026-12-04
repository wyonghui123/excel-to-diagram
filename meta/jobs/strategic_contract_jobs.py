# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同定时作业：到期 / 提醒 / 自动续约。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §8.9（AC-12）

约定:
  · 三个入口互相独立，可被调度器分别调用；单合同失败记入 `failed`，
    不中断同批次其它合同（job 必须可重复调用，下轮自愈）；
  · `run_expiry` 扫 `published` / `on_hold` 且 `effective_to < today` 的合同，
    逐条 CAS 调 `expire`（暂停合同到期后不再阻塞在 on_hold）；
    状态已被其它会话改变的记 `SC_EXPIRY_STATE_INVALID`；
  · `run_obligation_overdue` 扫 `due_date < today` 的 `pending` 义务置 `overdue`，
    直接复用 `ContractObligationService.run_overdue`；
  · `run_reminders` 只产出待提醒清单（含 `days_left`）并写日志，
    消息触达由通知订阅方消费，本期不内置渠道；
  · `run_auto_renew` 只对 `contract_type.is_auto_renew=true` 的到期合同生成
    `draft` 续约合同（`previous_contract_id`），**不自动发布**；
    续约成功即把旧合同置 `renewed`，因此重复调用天然幂等。
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.contract_errors import ContractError
from meta.core.state_action import apply_state
from meta.services.strategic_contract_actions import StrategicContractActions

logger = logging.getLogger(__name__)

CONTRACT_TABLE = 'contracts'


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


def _days_between(later: Any, earlier: date) -> Optional[int]:
    if later in (None, ''):
        return None
    try:
        value = _as_date(later)
    except ValueError:
        return None
    return (value - earlier).days


# ---------------------------------------------------------------------- 到期
def run_expiry(now: Any = None, data_source=None) -> Dict[str, Any]:
    """把已过 `effective_to` 的 `published` / `on_hold` 合同置 `expired`。"""
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    rows = ds.query(
        "SELECT * FROM contracts WHERE status IN ('published', 'on_hold') "
        "AND effective_to IS NOT NULL AND date(effective_to) < date(?) "
        'ORDER BY effective_to',
        [run_date.isoformat()])

    expired: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for row in rows or []:
        contract_id = row.get('id')
        try:
            apply_state(ds, 'contract', CONTRACT_TABLE, 'expire', contract_id,
                        record=row, updated_at_column=None)
        except Exception as error:  # noqa: BLE001 - 单合同失败不影响整批
            logger.warning('[ContractJob] expire 失败 contract=%s: %s',
                           contract_id, error)
            failed.append({
                'contract_id': contract_id,
                'code': getattr(error, 'code', 'SC_EXPIRY_STATE_INVALID'),
                'error': str(error),
            })
        else:
            expired.append({'contract_id': contract_id,
                            'contract_no': row.get('contract_no')})

    logger.info('[ContractJob] expiry run=%s expired=%s failed=%s',
                run_date, len(expired), len(failed))
    return {'run_date': run_date.isoformat(), 'scanned': len(rows or []),
            'changed': len(expired), 'expired': expired,
            'failed': failed}


# ---------------------------------------------------------------------- 提醒
def run_reminders(now: Any = None, data_source=None) -> Dict[str, Any]:
    """到期前提醒清单（不直接发送消息）。"""
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    rows = ds.query(
        'SELECT c.id, c.contract_no, c.effective_to, c.owner_id, '
        'c.contract_type_id, t.renewal_remind_days '
        'FROM contracts c JOIN contract_types t ON t.id = c.contract_type_id '
        "WHERE c.status = 'published' AND c.effective_to IS NOT NULL "
        'AND date(c.effective_to) >= date(?) '
        'ORDER BY c.effective_to',
        [run_date.isoformat()])

    reminders: List[Dict[str, Any]] = []
    for row in rows or []:
        remind_days = int(row.get('renewal_remind_days') or 0)
        days_left = _days_between(row.get('effective_to'), run_date)
        if days_left is None or days_left > remind_days:
            continue
        reminder = {
            'contract_id': row.get('id'),
            'contract_no': row.get('contract_no'),
            'effective_to': str(row.get('effective_to'))[:10],
            'days_left': days_left,
            'remind_days': remind_days,
            'owner_id': row.get('owner_id'),
        }
        reminders.append(reminder)
        logger.info('[ContractJob] 续约提醒 contract=%s days_left=%s',
                    reminder['contract_no'], days_left)

    logger.info('[ContractJob] reminders run=%s count=%s',
                run_date, len(reminders))
    return {'run_date': run_date.isoformat(), 'scanned': len(rows or []),
            'changed': len(reminders), 'reminders': reminders,
            'failed': []}


# ------------------------------------------------------------------ 自动续约
def run_auto_renew(now: Any = None, data_source=None) -> Dict[str, Any]:
    """对 `is_auto_renew=true` 且已到期的合同生成续约草稿（不发布）。"""
    ds = _get_ds(data_source)
    run_date = _as_date(now)
    rows = ds.query(
        'SELECT c.* FROM contracts c '
        'JOIN contract_types t ON t.id = c.contract_type_id '
        "WHERE t.is_auto_renew = 1 AND c.status IN ('published', 'expired') "
        'AND c.effective_to IS NOT NULL AND date(c.effective_to) <= date(?) '
        'ORDER BY c.effective_to',
        [run_date.isoformat()])

    renewed: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for row in rows or []:
        contract_id = row.get('id')
        try:
            result = StrategicContractActions(ds).renew(contract_id)
        except ContractError as error:
            logger.warning('[ContractJob] auto_renew 失败 contract=%s: %s',
                           contract_id, error)
            failed.append({'contract_id': contract_id, 'code': error.code,
                           'error': str(error)})
        except Exception as error:  # noqa: BLE001 - 单合同失败不影响整批
            logger.exception('[ContractJob] auto_renew 异常 contract=%s',
                             contract_id)
            failed.append({'contract_id': contract_id,
                           'code': 'SC_RENEWAL_FAILED', 'error': str(error)})
        else:
            renewed.append(dict(result))

    logger.info('[ContractJob] auto_renew run=%s renewed=%s failed=%s',
                run_date, len(renewed), len(failed))
    return {'run_date': run_date.isoformat(), 'scanned': len(rows or []),
            'changed': len(renewed), 'renewed': renewed,
            'failed': failed}


__all__ = ['run_expiry', 'run_reminders', 'run_auto_renew',
           'run_obligation_overdue']


# ---------------------------------------------------------------- 义务逾期
def run_obligation_overdue(now: Any = None,
                           data_source=None) -> Dict[str, Any]:
    """把 `due_date < today` 的 `pending` 义务置 `overdue`。"""
    from meta.services.strategic_contract_obligation import (
        ContractObligationService)

    ds = _get_ds(data_source)
    run_date = _as_date(now)
    result = ContractObligationService(data_source=ds).run_overdue(run_date)
    logger.info('[ContractJob] obligation_overdue run=%s changed=%s failed=%s',
                run_date, result.get('changed'), len(result.get('failed') or []))
    return result