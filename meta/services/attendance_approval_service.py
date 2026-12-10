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
  · 暂不依赖 YAML `approval` / `states` 配置（共享 `.schema_version.json` 未落定），
    由审批平台 executor 直接调用本模块函数。
"""

import sqlite3
from typing import Any, Dict, Optional

from meta.services.absence_calc_service import on_request_approved
from meta.services.attendance_overtime_service import confirm_overtime

ABSENCE_TABLE = 'absence_requests'
OVERTIME_TABLE = 'overtime_requests'

STATUS_DRAFT = 'DRAFT'
STATUS_SUBMITTED = 'SUBMITTED'
STATUS_APPROVED = 'APPROVED'
STATUS_REJECTED = 'REJECTED'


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


# ---------------------------------------------------------------------------
# 加班申请
# ---------------------------------------------------------------------------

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