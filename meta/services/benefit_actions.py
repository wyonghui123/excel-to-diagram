# -*- coding: utf-8 -*-
"""HCM 福利动作适配层（action_runtime 处理器）。

依据:
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md T10

定位：只做「动作信封 → 参数归一 → 事务边界」，业务规则全部复用既有服务：
  · 参保激活 → benefit_enrollment_service.activate（算一次并冻结金额快照）
  · 生成缴费 → benefit_contribution_service.generate_for_period（期间门禁 + 镜像行）

其余状态迁移（submit / approve / reject / cancel / waive）无额外副作用，
由 action_runtime 的通用迁移处理器按 YAML transitions 执行，不在本模块重复实现。
"""

from meta.core.action_kernel import failure_from_exception, success
from meta.services import benefit_contribution_service as contribution_service
from meta.services import benefit_enrollment_service as enrollment_service

CODE_BATCH_NOT_FOUND = 'PAYROLL_BATCH_NOT_FOUND'
CODE_PERIOD_AMBIGUOUS = 'PAYROLL_PERIOD_AMBIGUOUS'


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


def activate_enrollment_handler(params, context=None):
    """参保激活：APPROVED → ACTIVE，并按费率 / 保额冻结计算快照。"""
    try:
        tenant_id = _tenant_id()
        enrollment_id = _record_id(params, 'benefit_enrollment_id')
        result = _run_in_transaction(
            lambda ds: enrollment_service.activate(ds, tenant_id, enrollment_id))
        return success(dict(result), '参保已生效并冻结金额快照')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'BENEFIT_ACTION_FAILED')


def generate_contributions_handler(params, context=None):
    """按薪资输入批次生成福利缴费（同事务镜像工资输入行）。"""
    try:
        tenant_id = _tenant_id()
        batch_id = _record_id(params, 'attendance_payroll_input_id')

        def _work(ds):
            batch = ds.execute(
                'SELECT period_start, period_end FROM attendance_payroll_inputs '
                'WHERE tenant_id = ? AND id = ?',
                (tenant_id, batch_id)).fetchone()
            if batch is None:
                raise ValueError('%s: 薪资输入批次 %s 不存在'
                                 % (CODE_BATCH_NOT_FOUND, batch_id))
            periods = ds.execute(
                'SELECT id FROM payroll_periods WHERE tenant_id = ? '
                'AND period_start <= ? AND period_end >= ? '
                'ORDER BY period_start, id',
                (tenant_id, batch[0], batch[1])).fetchall()
            if not periods:
                raise ValueError('%s: 批次 %s 的周期 %s~%s 未建档'
                                 % (contribution_service.CODE_PERIOD_NOT_OPEN,
                                    batch_id, batch[0], batch[1]))
            if len(periods) > 1:
                raise ValueError('%s: 批次 %s 命中 %d 个薪资周期'
                                 % (CODE_PERIOD_AMBIGUOUS, batch_id,
                                    len(periods)))
            return contribution_service.generate_for_period(
                ds, tenant_id, periods[0][0], batch_id=batch_id)

        result = _run_in_transaction(_work)
        return success(
            dict(result),
            '福利缴费已生成：新建 %s 行，跳过 %s 行'
            % (result.get('created'), result.get('skipped')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'BENEFIT_ACTION_FAILED')


__all__ = ['activate_enrollment_handler', 'generate_contributions_handler']