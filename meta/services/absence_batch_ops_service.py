# -*- coding: utf-8 -*-
"""HCM 假勤全量运维作业入口（作业 → action_runtime → 服务）。

与 absence_ops_service 的区别：这里的动作不携带单据 ID，作用于租户下全部
启用规则 / 全部假期方案，专供后台作业（v512 播种的 job_definitions）调用。

  · absence_accrual_rule.run_all → run_accrual（不传 rule_ids 即全量）
  · absence_plan.expire_all      → expire_ledger（不传 plan_ids 即全量）
  · absence_plan.carryover_all   → apply_carryover（不传 plan_ids 即全量）

执行路径：job_dispatcher(handler='bo_action') → bo_action_registry.call
          → action_runtime → 本模块 handler。两处 action 的 visibility 为
          backend，不进入 detail.actions（按钮不展示，仅作业可调）。
"""

from typing import Optional

from meta.core.action_kernel import failure, success
from meta.services.absence_accrual_service import (
    apply_carryover,
    expire_ledger,
    run_accrual,
)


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


def _optional_str(params, key: str) -> Optional[str]:
    raw = (params or {}).get(key)
    if raw in (None, ''):
        return None
    return str(raw)


def accrual_run_all_handler(params, context=None):
    """全量应计：对租户下全部启用规则发放本期额度（幂等：同周期跳过）。"""
    try:
        tenant_id = _tenant_id()
        as_of = _optional_str(params, 'as_of_date')

        result = _run_in_transaction(lambda ds: run_accrual(
            ds, tenant_id, as_of_date=as_of))

        message = '应计完成：发放 {0} 条，跳过 {1} 条'.format(
            result['granted_count'], result['skipped_count'])
        unsupported = result.get('unsupported') or []
        if unsupported:
            # spec L255 只列了枚举，未定义算法：显式提示，不静默放过
            message += '；{0} 条规则 basis 未在 spec 定义口径（{1}）'.format(
                len(unsupported),
                ', '.join(sorted({item['basis'] for item in unsupported})))
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure(str(exc), code='ABSENCE_OPS_FAILED')


def accrual_expire_all_handler(params, context=None):
    """全量到期：对租户下全部假期方案的过期授予量追加 EXPIRE（可重复执行）。"""
    try:
        tenant_id = _tenant_id()
        as_of = _optional_str(params, 'as_of_date')

        result = _run_in_transaction(lambda ds: expire_ledger(
            ds, tenant_id, as_of_date=as_of))

        message = '到期处理完成：过期 {0} 条'.format(result['expired_count'])
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure(str(exc), code='ABSENCE_OPS_FAILED')


def accrual_carryover_all_handler(params, context=None):
    """全量年度结转：全部假期方案上年余额到期 + 限额重新授予（幂等）。"""
    try:
        tenant_id = _tenant_id()
        raw_year = (params or {}).get('year')
        year = int(raw_year) if raw_year not in (None, '') else None

        result = _run_in_transaction(lambda ds: apply_carryover(
            ds, tenant_id, year=year))

        message = '结转完成：结转 {0} 条，跳过 {1} 条'.format(
            len(result.get('carried') or []), len(result.get('skipped') or []))
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001
        return failure(str(exc), code='ABSENCE_OPS_FAILED')