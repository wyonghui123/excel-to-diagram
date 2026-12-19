# -*- coding: utf-8 -*-
"""HCM 考勤/假勤审批回调（服务层公开入口）。

依据 docs/specs/spec-hcm-attendance-leave-2026-12-10.md:
  · §12.8 S19：`status` / `approver_id` / `approved_at` 是审批实例的本地投影，
    唯一写者是审批回调处理器；提交动作只写 DRAFT→SUBMITTED；通用 CRUD 更新一律拒绝。
  · R-LEV-6：审批通过才写 absence_ledger.USE（委托 absence_calc_service）。
  · R-LEV-7：`(source_type, source_id, event_type)` 唯一，重复审批幂等。

实现口径:
  · 状态推进用条件更新（CAS：仅 SUBMITTED → APPROVED / REJECTED），
    重复调用返回 `already_applied=True`，不重复扣减余额 / 认定加班；
  · 状态与业务写入在同一调用方事务内（本模块不 commit）；CAS 成功而业务回调失败时，
    调用方回滚即可让重试重新从 SUBMITTED 进入；
  · 生产入口 = YAML `action_runtime` 声明的 `{bo}.submit/approve/reject`，
    由本模块末尾的 `*_handler` 适配审批平台信封（`data.new_status`）。
"""

import sqlite3
from typing import Any, Dict, Optional

from meta.core.action_kernel import failure_from_exception, success
from meta.core.approval_request_flow import apply as apply_request_transition
from meta.services.absence_calc_service import (
    on_request_approved,
    on_request_cancelled,
)
from meta.services.absence_reason_service import validate_reason_reference
from meta.services.absence_eligibility_service import (
    CODE_ELIGIBILITY_REJECTED,
    evaluate_plan_eligibility,
)
from meta.services.attendance_overtime_service import (
    RECORD_CONFIRMED,
    confirm_overtime,
    reverse_overtime,
)
from meta.services.attendance_makeup_service import (
    approve_makeup_request,
    cancel_makeup_request,
    reject_makeup_request,
    submit_makeup_request,
)
from meta.services.attendance_exception_appeal_service import (
    approve_appeal,
    cancel_appeal,
    reject_appeal,
    submit_appeal,
)

ABSENCE_TABLE = 'absence_requests'
OVERTIME_TABLE = 'overtime_requests'

STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_APPROVED = 'approved'
STATUS_REJECTED = 'rejected'
STATUS_CANCELLED = 'cancelled'


# ---------------------------------------------------------------------------
# 请假申请
# ---------------------------------------------------------------------------

def _validate_reason(conn: sqlite3.Connection, tenant_id: int,
                     request_id: int) -> None:
    """提交前校验 reason_id 引用与假期计划资格（提交 pre_check）。

    依据 spec-hcm-attendance-residuals-2026-12-11.md §1.7 SSOT-3：校验只发生在
    提交动作，不落 reason_valid 字段。
    P1 T07：plan_id 非空时按资格条件/旧范围评估，并做计划-假别类型与单位硬校验。
    """
    row = conn.execute(
        'SELECT reason_id, absence_type_id, start_at, plan_id, employee_id, unit '
        'FROM {0} WHERE tenant_id=? AND id=?'.format(ABSENCE_TABLE),
        (tenant_id, request_id),
    ).fetchone()
    if not row:
        return
    reason_id, absence_type_id, start_at, plan_id, employee_id, request_unit = row
    validate_reason_reference(
        conn, tenant_id, reason_id, absence_type_id, work_date=start_at)
    if plan_id:
        result = evaluate_plan_eligibility(
            conn, tenant_id, int(plan_id), int(employee_id),
            work_date=start_at, absence_type_id=absence_type_id,
            unit=request_unit)
        if not result.get('eligible'):
            raise ValueError(
                '%s: plan_id=%s employee_id=%s reasons=%s'
                % (CODE_ELIGIBILITY_REJECTED, plan_id, employee_id,
                   ','.join(result.get('reasons') or [])))


def submit_absence_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """提交请假申请：DRAFT → SUBMITTED（CAS；已提交幂等）。

    Returns:
        {'request_id', 'new_status', 'already_applied'}
    """
    return apply_request_transition(
        conn, ABSENCE_TABLE, tenant_id, request_id,
        (STATUS_DRAFT,), STATUS_SUBMITTED,
        pre_check=lambda c: _validate_reason(c, tenant_id, request_id),
        not_found_code='ABSENCE_REQUEST_NOT_FOUND',
        invalid_state_code='ABSENCE_REQUEST_STATE_INVALID',
    )


def approve_absence_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approver_id: Optional[int] = None,
) -> Dict[str, Any]:
    """审批通过请假申请：SUBMITTED → APPROVED，并按明细写 ledger.USE。

    Returns:
        {'request_id', 'new_status', 'already_applied',
         'ledger_id', 'balance_after', 'total_quantity'}
    """
    def _write_ledger(conn_, _previous_status):
        result = on_request_approved(conn_, tenant_id, request_id)
        return {
            'ledger_id': result.get('ledger_id'),
            'balance_after': result.get('balance_after'),
            'total_quantity': result.get('total_quantity'),
        }

    return apply_request_transition(
        conn, ABSENCE_TABLE, tenant_id, request_id,
        (STATUS_SUBMITTED,), STATUS_APPROVED,
        extra_set=(
            'approver_id=COALESCE(?, approver_id)',
            "approved_at=datetime('now')",
        ),
        extra_params=(approver_id,),
        on_success=_write_ledger,
        not_found_code='ABSENCE_REQUEST_NOT_FOUND',
        invalid_state_code='ABSENCE_REQUEST_STATE_INVALID',
    )


def reject_absence_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approver_id: Optional[int] = None,
) -> Dict[str, Any]:
    """审批驳回请假申请：SUBMITTED → REJECTED（不写余额）。"""
    return apply_request_transition(
        conn, ABSENCE_TABLE, tenant_id, request_id,
        (STATUS_SUBMITTED,), STATUS_REJECTED,
        extra_set=(
            'approver_id=COALESCE(?, approver_id)',
            "approved_at=datetime('now')",
        ),
        extra_params=(approver_id,),
        not_found_code='ABSENCE_REQUEST_NOT_FOUND',
        invalid_state_code='ABSENCE_REQUEST_STATE_INVALID',
    )


def cancel_absence_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """取消请假申请：SUBMITTED / APPROVED → CANCELLED（CAS；已取消幂等）。

    依据 §4.5-5：未扣减的直接关闭；已通过的写 ledger.REVERSE 回补余额。

    Returns:
        {'request_id', 'new_status', 'already_applied',
         'ledger_id', 'balance_after', 'reversed'}（仅 APPROVED 来源含后三项）
    """
    def _reverse_ledger(conn_, previous_status):
        if previous_status != STATUS_APPROVED:
            return {}
        return on_request_cancelled(conn_, tenant_id, request_id)

    return apply_request_transition(
        conn, ABSENCE_TABLE, tenant_id, request_id,
        (STATUS_SUBMITTED, STATUS_APPROVED), STATUS_CANCELLED,
        on_success=_reverse_ledger,
        not_found_code='ABSENCE_REQUEST_NOT_FOUND',
        invalid_state_code='ABSENCE_REQUEST_STATE_INVALID',
    )


# ---------------------------------------------------------------------------
# 加班申请
# ---------------------------------------------------------------------------

def submit_overtime_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """提交加班申请：DRAFT → SUBMITTED（CAS；已提交幂等）。

    Returns:
        {'request_id', 'new_status', 'already_applied'}
    """
    return apply_request_transition(
        conn, OVERTIME_TABLE, tenant_id, request_id,
        (STATUS_DRAFT,), STATUS_SUBMITTED,
        not_found_code='OVERTIME_REQUEST_NOT_FOUND',
        invalid_state_code='OVERTIME_REQUEST_STATE_INVALID',
    )


def approve_overtime_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approved_minutes: Optional[int] = None,
    source: str = 'REQUEST',
) -> Dict[str, Any]:
    """审批通过加班申请：SUBMITTED → APPROVED，并认定加班。

    Returns:
        {'request_id', 'new_status', 'already_applied',
         'record_id', 'rate', 'comp_time_ledger_id'}
    """
    def _confirm(conn_, _previous_status):
        result = confirm_overtime(
            conn_, tenant_id, request_id, approved_minutes, source)
        return {
            'record_id': result.get('record_id'),
            'rate': result.get('rate'),
            'comp_time_ledger_id': result.get('comp_time_ledger_id'),
        }

    return apply_request_transition(
        conn, OVERTIME_TABLE, tenant_id, request_id,
        (STATUS_SUBMITTED,), STATUS_APPROVED,
        on_success=_confirm,
        not_found_code='OVERTIME_REQUEST_NOT_FOUND',
        invalid_state_code='OVERTIME_REQUEST_STATE_INVALID',
    )


def reject_overtime_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """审批驳回加班申请：SUBMITTED → REJECTED（不认定加班）。

    注：`overtime_requests` 暂无 approver_id / approved_at 字段，故仅推进状态。
    """
    return apply_request_transition(
        conn, OVERTIME_TABLE, tenant_id, request_id,
        (STATUS_SUBMITTED,), STATUS_REJECTED,
        not_found_code='OVERTIME_REQUEST_NOT_FOUND',
        invalid_state_code='OVERTIME_REQUEST_STATE_INVALID',
    )


def cancel_overtime_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """取消加班申请：SUBMITTED / APPROVED → CANCELLED（CAS；已取消幂等）。

    依据 §4.5-5：未认定的直接关闭；已认定的冲销加班记录（reverse_overtime，
    调休额度同步 REVERSE）。

    Returns:
        {'request_id', 'new_status', 'already_applied',
         'reversed', 'record_id', 'comp_time_ledger_id'}（仅 APPROVED 来源含后三项）
    """
    def _reverse_if_confirmed(conn_, previous_status):
        if previous_status != STATUS_APPROVED:
            return {}
        record = conn_.execute(
            'SELECT id FROM overtime_records '
            'WHERE tenant_id=? AND request_id=? AND status=? '
            'ORDER BY id DESC LIMIT 1',
            (tenant_id, request_id, RECORD_CONFIRMED),
        ).fetchone()
        if not record:
            return {
                'reversed': False,
                'record_id': None,
                'comp_time_ledger_id': None,
            }
        reversal = reverse_overtime(
            conn_, tenant_id, int(record[0]),
            remark='overtime_request#{0} cancelled'.format(request_id))
        return {
            'reversed': True,
            'record_id': reversal['record_id'],
            'comp_time_ledger_id': reversal['comp_time_ledger_id'],
        }

    return apply_request_transition(
        conn, OVERTIME_TABLE, tenant_id, request_id,
        (STATUS_SUBMITTED, STATUS_APPROVED), STATUS_CANCELLED,
        on_success=_reverse_if_confirmed,
        not_found_code='OVERTIME_REQUEST_NOT_FOUND',
        invalid_state_code='OVERTIME_REQUEST_STATE_INVALID',
    )


# ---------------------------------------------------------------------------
# 审批平台 handler 适配（action_runtime 声明 {bo}.submit / .approve / .reject）
#
# 协议：handler(params, context) → {'success', 'data'（含 new_status）, 'message'}；
# 失败返回 {'success': False, 'message', 'code'}。事务由本层开启/提交，
# 状态 CAS 与业务回写（ledger.USE / 加班认定）同事务，失败整体回滚后由平台重试。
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


def _approver_employee_id(conn, tenant_id: int):
    """把当前登录用户映射为员工主键；无映射时返回 None（保留原审批人）。"""
    user_id = _current_user_id()
    if not user_id:
        return None
    row = conn.execute(
        'SELECT id FROM employees WHERE tenant_id=? AND user_id=? LIMIT 1',
        (tenant_id, user_id),
    ).fetchone()
    return int(row[0]) if row else None


def _ok(result: Dict[str, Any], message: str) -> Dict[str, Any]:
    # 薄包装：保留 dict(result) 复制语义（action_kernel.success 不复制入参）。
    return success(dict(result), message)


def _fail(exc: Exception) -> Dict[str, Any]:
    return failure_from_exception(exc, 'APPROVAL_FAILED')


def absence_request_submit_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'absence_request_id')
        result = _run_in_transaction(
            lambda ds: submit_absence_request(ds, tenant_id, request_id))
        return _ok(result, '请假申请已提交')
    except Exception as exc:  # noqa: BLE001 - 审批回调统一转失败信封
        return _fail(exc)


def absence_request_approve_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'absence_request_id')

        def _work(ds):
            approver_id = _approver_employee_id(ds, tenant_id)
            return approve_absence_request(ds, tenant_id, request_id, approver_id)

        return _ok(_run_in_transaction(_work), '请假申请已通过')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def absence_request_reject_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'absence_request_id')

        def _work(ds):
            approver_id = _approver_employee_id(ds, tenant_id)
            return reject_absence_request(ds, tenant_id, request_id, approver_id)

        return _ok(_run_in_transaction(_work), '请假申请已驳回')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def overtime_request_submit_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'overtime_request_id')
        result = _run_in_transaction(
            lambda ds: submit_overtime_request(ds, tenant_id, request_id))
        return _ok(result, '加班申请已提交')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def overtime_request_approve_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'overtime_request_id')
        return _ok(
            _run_in_transaction(
                lambda ds: approve_overtime_request(ds, tenant_id, request_id)),
            '加班申请已通过',
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def overtime_request_reject_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'overtime_request_id')
        return _ok(
            _run_in_transaction(
                lambda ds: reject_overtime_request(ds, tenant_id, request_id)),
            '加班申请已驳回',
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def absence_request_cancel_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'absence_request_id')
        result = _run_in_transaction(
            lambda ds: cancel_absence_request(ds, tenant_id, request_id))
        return _ok(result, '请假申请已取消')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def overtime_request_cancel_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'overtime_request_id')
        result = _run_in_transaction(
            lambda ds: cancel_overtime_request(ds, tenant_id, request_id))
        return _ok(result, '加班申请已取消')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


# ---------------------------------------------------------------------------
# 补签申请（审批通过时同事务落人工打卡并重算日结果）
# ---------------------------------------------------------------------------

def makeup_request_submit_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'makeup_request_id')
        result = _run_in_transaction(
            lambda ds: submit_makeup_request(ds, tenant_id, request_id))
        return _ok(result, '补签申请已提交')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def makeup_request_approve_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'makeup_request_id')
        comment = (params or {}).get('comment')

        def _work(ds):
            approver_id = _approver_employee_id(ds, tenant_id)
            return approve_makeup_request(
                ds, tenant_id, request_id, approver_id, comment)

        return _ok(_run_in_transaction(_work), '补签申请已通过')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def makeup_request_reject_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'makeup_request_id')
        comment = (params or {}).get('comment')

        def _work(ds):
            approver_id = _approver_employee_id(ds, tenant_id)
            return reject_makeup_request(
                ds, tenant_id, request_id, approver_id, comment)

        return _ok(_run_in_transaction(_work), '补签申请已驳回')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def makeup_request_cancel_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'makeup_request_id')
        result = _run_in_transaction(
            lambda ds: cancel_makeup_request(
                ds, tenant_id, request_id, (params or {}).get('comment')))
        return _ok(result, '补签申请已取消')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


# ---------------------------------------------------------------------------
# 考勤异常申诉（审批通过时同事务重算日结果，计算器豁免该类异常）
# ---------------------------------------------------------------------------

def appeal_submit_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        appeal_id = _record_id(params, 'appeal_id')
        result = _run_in_transaction(
            lambda ds: submit_appeal(ds, tenant_id, appeal_id))
        return _ok(result, '考勤异常申诉已提交')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def appeal_approve_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        appeal_id = _record_id(params, 'appeal_id')
        comment = (params or {}).get('comment')

        def _work(ds):
            approver_id = _approver_employee_id(ds, tenant_id)
            return approve_appeal(ds, tenant_id, appeal_id, approver_id, comment)

        return _ok(_run_in_transaction(_work), '考勤异常申诉已通过')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def appeal_reject_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        appeal_id = _record_id(params, 'appeal_id')
        comment = (params or {}).get('comment')

        def _work(ds):
            approver_id = _approver_employee_id(ds, tenant_id)
            return reject_appeal(ds, tenant_id, appeal_id, approver_id, comment)

        return _ok(_run_in_transaction(_work), '考勤异常申诉已驳回')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)


def appeal_cancel_handler(params, context=None):
    try:
        tenant_id = _tenant_id()
        appeal_id = _record_id(params, 'appeal_id')
        result = _run_in_transaction(
            lambda ds: cancel_appeal(
                ds, tenant_id, appeal_id, (params or {}).get('comment')))
        return _ok(result, '考勤异常申诉已取消')
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)