# -*- coding: utf-8 -*-
"""HCM 考勤异常申诉服务（P4）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.4 / §4.4 / §12.8 S19

口径:
  · 日结果 attendance_daily_results 仍由计算器唯一产出；本模块只推进申诉状态并触发重算，
    不直接改写日结果。
  · 申诉免罚 = 审批通过后该员工当日该类异常整类免罚（LATE → late_minutes=0，
    EARLY → early_leave_minutes=0）；计算器读取 APPROVED 申诉豁免，无 waive_minutes（D3）。
  · V1 只允许对 OPEN 周期申诉（D4）：周期汇总 CLOSED / EXPORTED 时提交与审批均拒绝。
  · 状态机: DRAFT → SUBMITTED → APPROVED / REJECTED；APPROVED 后不可取消（V1）。
  · 状态推进用 CAS（WHERE status=...），重复调用返回 already_applied=True。
  · 纯函数风格：接收 sqlite3.Connection，不建连接、不 commit，事务由调用方控制。
"""
from __future__ import annotations

import logging
import sqlite3
from typing import Any, Dict, Optional

from meta.services.attendance_daily_result_calculator import recalculate_range

logger = logging.getLogger(__name__)

TABLE = 'attendance_exception_appeals'

STATUS_DRAFT = 'DRAFT'
STATUS_SUBMITTED = 'SUBMITTED'
STATUS_APPROVED = 'APPROVED'
STATUS_REJECTED = 'REJECTED'
STATUS_CANCELLED = 'CANCELLED'

#: 允许申诉的异常类型（与 YAML enum_values = attendance_appeal_type 一致）
EXCEPTION_LATE = 'LATE'
EXCEPTION_EARLY = 'EARLY'
_ALLOWED_EXCEPTION_TYPES = frozenset({EXCEPTION_LATE, EXCEPTION_EARLY})

_FIELD_SQL = (
    'id, employee_id, group_id, work_date, exception_type, '
    'evidence_document_id, status, approver_id'
)


def _load_appeal(conn: sqlite3.Connection, tenant_id: int,
                 appeal_id: int) -> Dict[str, Any]:
    row = conn.execute(
        'SELECT {0} FROM {1} WHERE tenant_id=? AND id=?'.format(_FIELD_SQL, TABLE),
        (tenant_id, appeal_id),
    ).fetchone()
    if not row:
        raise ValueError('APPEAL_NOT_FOUND')
    return {
        'id': int(row[0]),
        'employee_id': int(row[1]),
        'group_id': int(row[2]) if row[2] is not None else None,
        'work_date': str(row[3]),
        'exception_type': str(row[4]),
        'evidence_document_id': row[5],
        'status': str(row[6]),
        'approver_id': row[7],
    }


def _load_status(conn: sqlite3.Connection, tenant_id: int,
                 appeal_id: int) -> Optional[str]:
    row = conn.execute(
        'SELECT status FROM {0} WHERE tenant_id=? AND id=?'.format(TABLE),
        (tenant_id, appeal_id),
    ).fetchone()
    return str(row[0]) if row else None


def _invalid_state(status: Optional[str]) -> ValueError:
    return ValueError('APPEAL_STATE_INVALID: {0}'.format(status or '空'))


def _resolve_group_id(conn: sqlite3.Connection, tenant_id: int,
                      employee_id: int, work_date: str) -> int:
    row = conn.execute(
        'SELECT gm.group_id FROM attendance_group_members gm '
        'WHERE gm.tenant_id=? AND gm.employee_id=? '
        '  AND (gm.effective_from IS NULL OR date(gm.effective_from)<=?) '
        '  AND (gm.effective_to IS NULL OR date(gm.effective_to)>=?) '
        'ORDER BY gm.effective_from DESC, gm.id DESC LIMIT 1',
        (tenant_id, employee_id, work_date, work_date),
    ).fetchone()
    if not row or row[0] is None:
        raise ValueError('ATTENDANCE_GROUP_MISSING: employee has no group on work date')
    return int(row[0])


def _assert_period_open(conn: sqlite3.Connection, tenant_id: int,
                        employee_id: int, work_date: str) -> None:
    """关账写保护：周期汇总已 CLOSED / EXPORTED 时拒绝申诉（V1 不做封存后补差）。"""
    row = conn.execute(
        'SELECT 1 FROM attendance_period_summaries '
        'WHERE tenant_id=? AND employee_id=? '
        '  AND period_start<=? AND period_end>=? '
        "  AND status IN ('CLOSED', 'EXPORTED') LIMIT 1",
        (tenant_id, employee_id, work_date, work_date),
    ).fetchone()
    if row:
        raise ValueError('APPEAL_PERIOD_CLOSED: period already closed for work date')


def _assert_no_duplicate_appeal(conn: sqlite3.Connection, tenant_id: int,
                                appeal: Dict[str, Any]) -> None:
    """同一员工同一天同一异常类型只允许一张在途/已通过申诉。"""
    row = conn.execute(
        "SELECT id FROM {0} WHERE tenant_id=? AND employee_id=? AND work_date=? "
        "  AND exception_type=? AND status IN ('SUBMITTED', 'APPROVED') AND id<>? "
        "LIMIT 1".format(TABLE),
        (tenant_id, appeal['employee_id'], appeal['work_date'],
         appeal['exception_type'], appeal['id']),
    ).fetchone()
    if row:
        raise ValueError('APPEAL_DUPLICATE_EXCEPTION: 已存在生效申诉 #{0}'.format(row[0]))


# ---------------------------------------------------------------------------
# 状态推进（CAS）
# ---------------------------------------------------------------------------

def submit_appeal(
    conn: sqlite3.Connection,
    tenant_id: int,
    appeal_id: int,
) -> Dict[str, Any]:
    """提交申诉：DRAFT → SUBMITTED；关账 + 重复校验 fail-fast。"""
    appeal = _load_appeal(conn, tenant_id, appeal_id)
    status = appeal['status']
    if status == STATUS_SUBMITTED:
        return {
            'appeal_id': appeal_id,
            'new_status': STATUS_SUBMITTED,
            'already_applied': True,
        }
    if status != STATUS_DRAFT:
        raise _invalid_state(status)

    if appeal['exception_type'] not in _ALLOWED_EXCEPTION_TYPES:
        raise ValueError('APPEAL_TYPE_INVALID: {0}'.format(appeal['exception_type']))

    _assert_period_open(conn, tenant_id, appeal['employee_id'], appeal['work_date'])
    _assert_no_duplicate_appeal(conn, tenant_id, appeal)

    group_id = appeal['group_id'] or _resolve_group_id(
        conn, tenant_id, appeal['employee_id'], appeal['work_date'])

    cur = conn.execute(
        "UPDATE {0} SET status='SUBMITTED', group_id=?, "
        "updated_at=datetime('now') WHERE tenant_id=? AND id=? AND status='DRAFT'".format(TABLE),
        (group_id, tenant_id, appeal_id),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, tenant_id, appeal_id)
        if latest == STATUS_SUBMITTED:
            return {
                'appeal_id': appeal_id,
                'new_status': STATUS_SUBMITTED,
                'already_applied': True,
            }
        raise _invalid_state(latest)
    return {
        'appeal_id': appeal_id,
        'new_status': STATUS_SUBMITTED,
        'already_applied': False,
        'group_id': group_id,
        'exception_type': appeal['exception_type'],
    }


def _enqueue_recalc_failure(conn, tenant_id: int, appeal: Dict[str, Any],
                            errors: list) -> None:
    """P1-1 重算失败可见：按申诉单入队（单日失败不中断审批推进）。"""
    from meta.services.hu_exception_service import HuExceptionService

    dates = sorted({str(item.get('work_date')) for item in errors
                    if item.get('work_date')})
    detail = '; '.join('{0}: {1}'.format(item.get('work_date'), item.get('error'))
                       for item in errors[:5])
    logger.warning('[attendance] 申诉 %s 重算失败 %d 天: %s',
                   appeal.get('id'), len(errors), detail)
    HuExceptionService.from_any(conn).enqueue(
        stage='attendance_recalc', error_code='ATTENDANCE_RECALC_FAILED',
        error_message=detail or '考勤日结果重算失败',
        org_id=tenant_id,
        doc_type='attendance_exception_appeal', doc_id=appeal.get('id'),
        payload={'employee_id': appeal.get('employee_id'), 'dates': dates,
                 'errors': errors[:20]},
        severity='medium')


def approve_appeal(
    conn: sqlite3.Connection,
    tenant_id: int,
    appeal_id: int,
    approver_id: Optional[int] = None,
    comment: Optional[str] = None,
) -> Dict[str, Any]:
    """审批通过：CAS 到 APPROVED → 同事务重算当日日结果（计算器豁免该类异常）。"""
    appeal = _load_appeal(conn, tenant_id, appeal_id)
    if appeal['status'] == STATUS_APPROVED:
        return {
            'appeal_id': appeal_id,
            'new_status': STATUS_APPROVED,
            'already_applied': True,
            'recalculated': False,
        }
    if appeal['status'] != STATUS_SUBMITTED:
        raise _invalid_state(appeal['status'])

    _assert_period_open(conn, tenant_id, appeal['employee_id'], appeal['work_date'])

    cur = conn.execute(
        "UPDATE {0} SET status='APPROVED', "
        "approver_id=COALESCE(?, approver_id), "
        "decided_at=datetime('now'), "
        "decision_note=COALESCE(?, decision_note), "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'".format(TABLE),
        (approver_id, comment, tenant_id, appeal_id),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, tenant_id, appeal_id)
        if latest == STATUS_APPROVED:
            return {
                'appeal_id': appeal_id,
                'new_status': STATUS_APPROVED,
                'already_applied': True,
                'recalculated': False,
            }
        raise _invalid_state(latest)

    recalc = recalculate_range(
        conn, tenant_id, [appeal['employee_id']],
        appeal['work_date'], appeal['work_date'])
    errors = recalc.get('errors') or []
    if errors:
        _enqueue_recalc_failure(conn, tenant_id, appeal, errors)

    # P1-2 审批留痕：状态推进成功后写审计（对象类型用物理表名）
    from meta.core.action_executor import AuditLogger
    from meta.services.hu_exception_service import HuExceptionService, ensure_data_source

    audit_logger = AuditLogger(ensure_data_source(conn))
    audit_logger.set_user(user_id=approver_id, user_name='attendance_approval')
    audit_ok = audit_logger.log(
        TABLE, appeal_id, 'approve',
        old_value={'status': appeal['status']},
        new_value={'status': STATUS_APPROVED},
        extra_data={'employee_id': appeal['employee_id'],
                    'work_date': appeal['work_date'],
                    'exception_type': appeal['exception_type'],
                    'recalc_failed': len(errors)})
    if not audit_ok:
        HuExceptionService.from_any(conn).enqueue(
            stage='audit', error_code='AUDIT_WRITE_FAILED',
            error_message='审批审计写入失败',
            org_id=tenant_id,
            doc_type='attendance_exception_appeal', doc_id=appeal_id,
            payload={'action': 'approve', 'recalc_failed': len(errors)},
            severity='medium')

    return {
        'appeal_id': appeal_id,
        'new_status': STATUS_APPROVED,
        'already_applied': False,
        'recalculated': True,
        'exception_type': appeal['exception_type'],
        'recalc': {
            'processed': recalc.get('processed'),
            'failed': recalc.get('failed'),
        },
    }


def reject_appeal(
    conn: sqlite3.Connection,
    tenant_id: int,
    appeal_id: int,
    approver_id: Optional[int] = None,
    comment: Optional[str] = None,
) -> Dict[str, Any]:
    """审批驳回：SUBMITTED → REJECTED（不重算，日结果保持原判）。"""
    cur = conn.execute(
        "UPDATE {0} SET status='REJECTED', "
        "approver_id=COALESCE(?, approver_id), "
        "decided_at=datetime('now'), "
        "decision_note=COALESCE(?, decision_note), "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'".format(TABLE),
        (approver_id, comment, tenant_id, appeal_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, tenant_id, appeal_id)
        if status is None:
            raise ValueError('APPEAL_NOT_FOUND')
        if status != STATUS_REJECTED:
            raise _invalid_state(status)
        return {'appeal_id': appeal_id, 'new_status': STATUS_REJECTED,
                'already_applied': True}
    return {'appeal_id': appeal_id, 'new_status': STATUS_REJECTED,
            'already_applied': False}


def cancel_appeal(
    conn: sqlite3.Connection,
    tenant_id: int,
    appeal_id: int,
    comment: Optional[str] = None,
) -> Dict[str, Any]:
    """取消申诉：仅 SUBMITTED → CANCELLED；已通过不可取消（V1）。"""
    appeal = _load_appeal(conn, tenant_id, appeal_id)
    if appeal['status'] == STATUS_APPROVED:
        raise ValueError('APPEAL_CANCEL_FORBIDDEN: 已通过的申诉不可取消')
    if appeal['status'] == STATUS_CANCELLED:
        return {'appeal_id': appeal_id, 'new_status': STATUS_CANCELLED,
                'already_applied': True}
    if appeal['status'] != STATUS_SUBMITTED:
        raise _invalid_state(appeal['status'])

    cur = conn.execute(
        "UPDATE {0} SET status='CANCELLED', "
        "decision_note=COALESCE(?, decision_note), "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'".format(TABLE),
        (comment, tenant_id, appeal_id),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, tenant_id, appeal_id)
        if latest == STATUS_CANCELLED:
            return {'appeal_id': appeal_id, 'new_status': STATUS_CANCELLED,
                    'already_applied': True}
        raise _invalid_state(latest)
    return {'appeal_id': appeal_id, 'new_status': STATUS_CANCELLED,
            'already_applied': False}