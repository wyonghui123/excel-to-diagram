# -*- coding: utf-8 -*-
"""HCM 假勤运维动作（action_runtime 适配层）。

依据 docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.4 / §2.5 / §12.4.2：
  · 应计发放只能写 absence_ledger.GRANT（幂等由周期 marker 保证）；
  · 年度结转 = 上年余额到期 + 按 carryover_limit 重新授予；
  · 到期 = 对 expire_date 已过的授予量追加 EXPIRE（可重复执行收敛）。

定位：本模块只做「动作信封 → 参数归一 → 事务边界」，业务规则全部复用
absence_accrual_service，不重复实现计算逻辑：
  · 本期应计  → run_accrual
  · 年度结转  → apply_carryover
  · 到期处理  → expire_ledger
"""

from typing import Optional

from meta.core.action_kernel import failure_from_exception, success
from meta.services.absence_accrual_service import (
    apply_carryover,
    expire_ledger,
    run_accrual,
)


# ---------------------------------------------------------------------------
# 动作信封辅助（与 attendance_ops_service 保持同一协议）
# ---------------------------------------------------------------------------

def _data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _run_in_transaction(work):
    ds = _data_source()
    ds.begin_transaction()
    try:
        result = work(ds)
        ds.commit()
        return result
    except Exception:
        ds.rollback()
        raise


def _tenant_id() -> int:
    from meta.core.tenant_context import current_tenant_id
    return int(current_tenant_id())


def _record_id(params, id_key: str) -> int:
    raw = (params or {}).get('id')
    if raw in (None, ''):
        raw = (params or {}).get(id_key)
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ValueError('REQUEST_ID_REQUIRED')


def _optional_str(params, key: str) -> Optional[str]:
    raw = (params or {}).get(key)
    if raw in (None, ''):
        return None
    return str(raw)


def _optional_int(params, key: str) -> Optional[int]:
    raw = (params or {}).get(key)
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 1) 本期应计
# ---------------------------------------------------------------------------

def accrual_run_handler(params, context=None):
    """按应计规则发放本期额度（幂等：同周期重复执行返回 ALREADY_GRANTED 跳过）。"""
    try:
        tenant_id = _tenant_id()
        rule_id = _record_id(params, 'absence_accrual_rule_id')
        as_of = _optional_str(params, 'as_of_date')

        result = _run_in_transaction(lambda ds: run_accrual(
            ds, tenant_id, as_of_date=as_of, rule_ids=[rule_id]))

        message = '应计完成：发放 {0} 条，跳过 {1} 条'.format(
            result['granted_count'], result['skipped_count'])
        unsupported = result.get('unsupported') or []
        if unsupported:
            # spec L255 只枚举了 SERVICE_DAYS / ATTENDANCE，未定义算法
            message += '；basis 未在 spec 定义口径（{0}）'.format(
                ', '.join(sorted({item['basis'] for item in unsupported})))
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'ABSENCE_OPS_FAILED')


# ---------------------------------------------------------------------------
# 2) 年度结转
# ---------------------------------------------------------------------------

def accrual_carryover_handler(params, context=None):
    """按假期计划执行年度结转（幂等：同员工同年度只结转一次）。"""
    try:
        tenant_id = _tenant_id()
        plan_id = _record_id(params, 'absence_plan_id')
        year = _optional_int(params, 'year')

        result = _run_in_transaction(lambda ds: apply_carryover(
            ds, tenant_id, year=year, plan_ids=[plan_id]))

        message = '结转完成：结转 {0} 人，跳过 {1} 人'.format(
            result['carried_count'], result['skipped_count'])
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'ABSENCE_OPS_FAILED')


# ---------------------------------------------------------------------------
# 3) 到期处理
# ---------------------------------------------------------------------------

def accrual_expire_handler(params, context=None):
    """对已过 expire_date 的授予量追加 EXPIRE（可重复执行，聚合差值收敛）。"""
    try:
        tenant_id = _tenant_id()
        plan_id = _record_id(params, 'absence_plan_id')
        as_of = _optional_str(params, 'as_of_date')

        result = _run_in_transaction(lambda ds: expire_ledger(
            ds, tenant_id, as_of_date=as_of, plan_ids=[plan_id]))

        message = '到期处理完成：过期 {0} 条'.format(result['expired_count'])
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'ABSENCE_OPS_FAILED')