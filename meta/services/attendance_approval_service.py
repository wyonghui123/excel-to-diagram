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

from meta.services.absence_calc_service import (
    on_request_approved,
    on_request_cancelled,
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

STATUS_DRAFT = 'DRAFT'
STATUS_SUBMITTED = 'SUBMITTED'
STATUS_APPROVED = 'APPROVED'
STATUS_REJECTED = 'REJECTED'
STATUS_CANCELLED = 'CANCELLED'


def _load_status(
    conn: sqlite3.Connection,
    table: str,
    tenant_id: int,
    request_id: int,
) -> Optional[str]:
    row = conn.execute(
        'SELECT status FROM {0} WHERE tenant_id=? AND id=?'.format(table),
        (tenant_id, request_id),
    ).fetchone()
    return str(row[0]) if row else None


def _invalid_state(code: str, status: Optional[str]) -> ValueError:
    return ValueError('{0}: {1}'.format(code, status or '空'))


# ---------------------------------------------------------------------------
# 请假申请
# ---------------------------------------------------------------------------

def submit_absence_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """提交请假申请：DRAFT → SUBMITTED（CAS；已提交幂等）。

    Returns:
        {'request_id', 'new_status', 'already_applied'}
    """
    cur = conn.execute(
        "UPDATE absence_requests SET status='SUBMITTED', "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='DRAFT'",
        (tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, ABSENCE_TABLE, tenant_id, request_id)
        if status is None:
            raise ValueError('ABSENCE_REQUEST_NOT_FOUND')
        if status != STATUS_SUBMITTED:
            raise _invalid_state('ABSENCE_REQUEST_STATE_INVALID', status)
        return {
            'request_id': request_id,
            'new_status': STATUS_SUBMITTED,
            'already_applied': True,
        }
    return {
        'request_id': request_id,
        'new_status': STATUS_SUBMITTED,
        'already_applied': False,
    }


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
    cur = conn.execute(
        "UPDATE absence_requests SET status='APPROVED', "
        "approver_id=COALESCE(?, approver_id), "
        "approved_at=datetime('now'), updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'",
        (approver_id, tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, ABSENCE_TABLE, tenant_id, request_id)
        if status is None:
            raise ValueError('ABSENCE_REQUEST_NOT_FOUND')
        if status != STATUS_APPROVED:
            raise _invalid_state('ABSENCE_REQUEST_STATE_INVALID', status)
        return {
            'request_id': request_id,
            'new_status': STATUS_APPROVED,
            'already_applied': True,
        }

    result = on_request_approved(conn, tenant_id, request_id)
    return {
        'request_id': request_id,
        'new_status': STATUS_APPROVED,
        'already_applied': False,
        'ledger_id': result.get('ledger_id'),
        'balance_after': result.get('balance_after'),
        'total_quantity': result.get('total_quantity'),
    }


def reject_absence_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approver_id: Optional[int] = None,
) -> Dict[str, Any]:
    """审批驳回请假申请：SUBMITTED → REJECTED（不写余额）。"""
    cur = conn.execute(
        "UPDATE absence_requests SET status='REJECTED', "
        "approver_id=COALESCE(?, approver_id), "
        "approved_at=datetime('now'), updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'",
        (approver_id, tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, ABSENCE_TABLE, tenant_id, request_id)
        if status is None:
            raise ValueError('ABSENCE_REQUEST_NOT_FOUND')
        if status != STATUS_REJECTED:
            raise _invalid_state('ABSENCE_REQUEST_STATE_INVALID', status)
        return {
            'request_id': request_id,
            'new_status': STATUS_REJECTED,
            'already_applied': True,
        }
    return {
        'request_id': request_id,
        'new_status': STATUS_REJECTED,
        'already_applied': False,
    }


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
    status = _load_status(conn, ABSENCE_TABLE, tenant_id, request_id)
    if status is None:
        raise ValueError('ABSENCE_REQUEST_NOT_FOUND')
    if status == STATUS_CANCELLED:
        return {
            'request_id': request_id,
            'new_status': STATUS_CANCELLED,
            'already_applied': True,
        }
    if status not in (STATUS_SUBMITTED, STATUS_APPROVED):
        raise _invalid_state('ABSENCE_REQUEST_STATE_INVALID', status)

    cur = conn.execute(
        "UPDATE absence_requests SET status='CANCELLED', "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status=?",
        (tenant_id, request_id, status),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, ABSENCE_TABLE, tenant_id, request_id)
        if latest == STATUS_CANCELLED:
            return {
                'request_id': request_id,
                'new_status': STATUS_CANCELLED,
                'already_applied': True,
            }
        raise _invalid_state('ABSENCE_REQUEST_STATE_INVALID', latest)

    result = {
        'request_id': request_id,
        'new_status': STATUS_CANCELLED,
        'already_applied': False,
    }
    if status == STATUS_APPROVED:
        result.update(on_request_cancelled(conn, tenant_id, request_id))
    return result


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
    cur = conn.execute(
        "UPDATE overtime_requests SET status='SUBMITTED', "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='DRAFT'",
        (tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, OVERTIME_TABLE, tenant_id, request_id)
        if status is None:
            raise ValueError('OVERTIME_REQUEST_NOT_FOUND')
        if status != STATUS_SUBMITTED:
            raise _invalid_state('OVERTIME_REQUEST_STATE_INVALID', status)
        return {
            'request_id': request_id,
            'new_status': STATUS_SUBMITTED,
            'already_applied': True,
        }
    return {
        'request_id': request_id,
        'new_status': STATUS_SUBMITTED,
        'already_applied': False,
    }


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
    cur = conn.execute(
        "UPDATE overtime_requests SET status='APPROVED', "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'",
        (tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, OVERTIME_TABLE, tenant_id, request_id)
        if status is None:
            raise ValueError('OVERTIME_REQUEST_NOT_FOUND')
        if status != STATUS_APPROVED:
            raise _invalid_state('OVERTIME_REQUEST_STATE_INVALID', status)
        return {
            'request_id': request_id,
            'new_status': STATUS_APPROVED,
            'already_applied': True,
        }

    result = confirm_overtime(
        conn, tenant_id, request_id, approved_minutes, source)
    return {
        'request_id': request_id,
        'new_status': STATUS_APPROVED,
        'already_applied': False,
        'record_id': result.get('record_id'),
        'rate': result.get('rate'),
        'comp_time_ledger_id': result.get('comp_time_ledger_id'),
    }


def reject_overtime_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
) -> Dict[str, Any]:
    """审批驳回加班申请：SUBMITTED → REJECTED（不认定加班）。

    注：`overtime_requests` 暂无 approver_id / approved_at 字段，故仅推进状态。
    """
    cur = conn.execute(
        "UPDATE overtime_requests SET status='REJECTED', "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'",
        (tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, OVERTIME_TABLE, tenant_id, request_id)
        if status is None:
            raise ValueError('OVERTIME_REQUEST_NOT_FOUND')
        if status != STATUS_REJECTED:
            raise _invalid_state('OVERTIME_REQUEST_STATE_INVALID', status)
        return {
            'request_id': request_id,
            'new_status': STATUS_REJECTED,
            'already_applied': True,
        }
    return {
        'request_id': request_id,
        'new_status': STATUS_REJECTED,
        'already_applied': False,
    }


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
    status = _load_status(conn, OVERTIME_TABLE, tenant_id, request_id)
    if status is None:
        raise ValueError('OVERTIME_REQUEST_NOT_FOUND')
    if status == STATUS_CANCELLED:
        return {
            'request_id': request_id,
            'new_status': STATUS_CANCELLED,
            'already_applied': True,
        }
    if status not in (STATUS_SUBMITTED, STATUS_APPROVED):
        raise _invalid_state('OVERTIME_REQUEST_STATE_INVALID', status)

    cur = conn.execute(
        "UPDATE overtime_requests SET status='CANCELLED', "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status=?",
        (tenant_id, request_id, status),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, OVERTIME_TABLE, tenant_id, request_id)
        if latest == STATUS_CANCELLED:
            return {
                'request_id': request_id,
                'new_status': STATUS_CANCELLED,
                'already_applied': True,
            }
        raise _invalid_state('OVERTIME_REQUEST_STATE_INVALID', latest)

    result = {
        'request_id': request_id,
        'new_status': STATUS_CANCELLED,
        'already_applied': False,
    }
    if status == STATUS_APPROVED:
        record = conn.execute(
            'SELECT id FROM overtime_records '
            'WHERE tenant_id=? AND request_id=? AND status=? '
            'ORDER BY id DESC LIMIT 1',
            (tenant_id, request_id, RECORD_CONFIRMED),
        ).fetchone()
        if record:
            reversal = reverse_overtime(
                conn, tenant_id, int(record[0]),
                remark=f'overtime_request#{request_id} CANCELLED')
            result['reversed'] = True
            result['record_id'] = reversal['record_id']
            result['comp_time_ledger_id'] = reversal['comp_time_ledger_id']
        else:
            result['reversed'] = False
            result['record_id'] = None
            result['comp_time_ledger_id'] = None
    return result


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
    return {'success': True, 'data': dict(result), 'message': message}


def _fail(exc: Exception) -> Dict[str, Any]:
    text = str(exc) or exc.__class__.__name__
    head = text.split(':', 1)[0].strip()
    code = head if head.isupper() and ' ' not in head else 'APPROVAL_FAILED'
    return {'success': False, 'message': text, 'code': code}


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