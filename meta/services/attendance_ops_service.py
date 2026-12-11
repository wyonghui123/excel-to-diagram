# -*- coding: utf-8 -*-
"""HCM 考勤运维动作（action_runtime 适配层）。

依据 docs/specs/spec-hcm-attendance-leave-2026-12-10.md §12.4.2 / §12.8：
  · `attendance_period_summary.status=CLOSED` 只由关账服务写入；
  · `attendance_payroll_input.status=EXPORTED` 与 `exported_at/exported_by` 原子绑定；
  · 日结果是派生快照，重算幂等（递增 calc_version），期间已关账时拒绝。

定位：本模块只做「动作信封 → 参数归一 → 事务边界」，业务规则全部复用既有服务，
不重复实现聚合 / 导出 / 日结果计算逻辑：
  · 关账      → attendance_period_summary_service.close_period
  · 生成明细  → attendance_payroll_export_service.build_payroll_lines
  · 导出      → attendance_payroll_export_service.export_payroll_batch
  · 单日重算  → attendance_daily_result_calculator.calculate_daily_result
"""

from meta.core.action_kernel import failure_from_exception, success
from meta.services.attendance_daily_result_calculator import calculate_daily_result
from meta.services.attendance_payroll_export_service import (
    build_payroll_export_payload,
    build_payroll_lines,
    export_payroll_batch,
)
from meta.services.attendance_period_summary_service import (
    PERIOD_TYPE_MONTHLY,
    close_all_periods,
    close_period,
)


# ---------------------------------------------------------------------------
# 动作信封辅助（与 attendance_approval_service 保持同一协议）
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


def _current_user_id() -> int:
    try:
        from meta.core.auth_helpers import get_current_user_id
        return int(get_current_user_id() or 0)
    except Exception:  # noqa: BLE001 - 无请求上下文（后台/测试）按匿名处理
        return 0


# ---------------------------------------------------------------------------
# 1) 周期汇总关账
# ---------------------------------------------------------------------------

def period_summary_close_handler(params, context=None):
    """按汇总行快照参数关账（幂等：已关账返回 PERIOD_ALREADY_CLOSED）。"""
    try:
        tenant_id = _tenant_id()
        summary_id = _record_id(params, 'attendance_period_summary_id')

        def _work(ds):
            row = ds.execute(
                'SELECT employee_id, period_start, period_end, period_type, org_id '
                'FROM attendance_period_summaries WHERE tenant_id=? AND id=?',
                (tenant_id, summary_id),
            ).fetchone()
            if row is None:
                raise ValueError('PERIOD_SUMMARY_NOT_FOUND')
            return close_period(
                ds,
                tenant_id,
                int(row[0]),
                str(row[1]),
                str(row[2]),
                period_type=str(row[3] or PERIOD_TYPE_MONTHLY),
                org_id=int(row[4]) if row[4] is not None else None,
            )

        return success(dict(_run_in_transaction(_work)), '考勤周期已关账')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'ATTENDANCE_OPS_FAILED')


# ---------------------------------------------------------------------------
# 2) 薪资输入批次：生成明细
# ---------------------------------------------------------------------------

def payroll_batch_build_handler(params, context=None):
    """按批次周期生成薪资输入明细（幂等：先删后建，不改变批次状态）。"""
    try:
        tenant_id = _tenant_id()
        batch_id = _record_id(params, 'attendance_payroll_input_id')
        result = _run_in_transaction(
            lambda ds: build_payroll_lines(ds, tenant_id, batch_id))
        return success(dict(result), '薪资输入明细已生成')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'ATTENDANCE_OPS_FAILED')


# ---------------------------------------------------------------------------
# 3) 薪资输入批次：导出
# ---------------------------------------------------------------------------

def payroll_batch_export_handler(params, context=None):
    """导出批次：原子置 EXPORTED，并返回报文 DTO（header/lines）作为对接契约。"""
    try:
        tenant_id = _tenant_id()
        batch_id = _record_id(params, 'attendance_payroll_input_id')

        def _export(ds):
            result = export_payroll_batch(
                ds, tenant_id, batch_id,
                exported_by=_current_user_id() or None)
            result['payload'] = build_payroll_export_payload(ds, tenant_id, batch_id)
            return result

        result = _run_in_transaction(_export)
        return success(dict(result), '薪资输入批次已导出')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'ATTENDANCE_OPS_FAILED')


# ---------------------------------------------------------------------------
# 4) 日考勤结果：单日重算
# ---------------------------------------------------------------------------

def daily_result_recalculate_handler(params, context=None):
    """按日结果行重算该员工当日结果（幂等：递增 calc_version）。"""
    try:
        tenant_id = _tenant_id()
        result_id = _record_id(params, 'attendance_daily_result_id')

        def _work(ds):
            row = ds.execute(
                'SELECT employee_id, work_date FROM attendance_daily_results '
                'WHERE tenant_id=? AND id=?',
                (tenant_id, result_id),
            ).fetchone()
            if row is None:
                raise ValueError('DAILY_RESULT_NOT_FOUND')
            return calculate_daily_result(ds, tenant_id, int(row[0]), str(row[1]))

        return success(dict(_run_in_transaction(_work)), '日考勤结果已重算')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'ATTENDANCE_OPS_FAILED')


# ---------------------------------------------------------------------------
# 5) 周期汇总：批量关账（作业入口）
# ---------------------------------------------------------------------------

def period_summary_close_all_handler(params, context=None):
    """对区间内全部未关账汇总行逐条关账（作业入口，单行失败不阻断其余）。"""
    try:
        tenant_id = _tenant_id()
        period_start = (params or {}).get('period_start') or None
        period_end = (params or {}).get('period_end') or None
        result = _run_in_transaction(lambda ds: close_all_periods(
            ds, tenant_id, period_start, period_end))
        message = '批量关账完成：关账 {0} 条，失败 {1} 条'.format(
            result['closed'], len(result['failed']))
        return success(dict(result), message)
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'ATTENDANCE_OPS_FAILED')