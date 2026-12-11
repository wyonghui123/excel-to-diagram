# -*- coding: utf-8 -*-
"""HCM 考勤补签（attendance_makeup_request）领域服务。

依据 docs/specs/spec-hcm-attendance-leave-2026-12-10.md §4.4 / §4.9 / §12.8 S19。

口径（单一事实）:
  · 缺卡的补救载体 = 本单据 + 一条人工打卡（attendance_punch_records）。
    日结果 attendance_daily_results 仍由计算器唯一产出，本模块只负责触发重算。
  · 补签单与打卡的幂等锚点 = attendance_punch_records 的
    U(tenant_id, origin_type, origin_id)，origin_type 固定 MAKEUP_REQUEST。
  · 月度限额 = attendance_punch_rules 上的 makeup_max_times_per_month /
    makeup_max_minutes / makeup_max_days_after / makeup_escalate_after；
    统计口径：按 work_date 自然月、status ∈ (SUBMITTED, APPROVED) 计入在途、
    仅补签单计入（HR 直录打卡不占额）。
  · duration_minutes 单点计算：补签时刻与计划班次时刻的偏差分钟数
    （IN → requested - planned_start，OUT → planned_end - requested，下限 0）；
    当日无排班（或班次无计划时刻）记 0，仅不计入分钟限额，仍受次数限额约束。
  · 状态推进全部 CAS：DRAFT → SUBMITTED → APPROVED / REJECTED → CANCELLED。
    APPROVED 后不可取消（打卡流水 append-only，撤回会破坏审计链，V1 明确禁止）。
"""

import calendar
import logging
import sqlite3
from datetime import date, datetime
from typing import Any, Dict, Optional, Tuple

from meta.services.attendance_punch_service import record_punch
from meta.services.attendance_daily_result_calculator import recalculate_range

logger = logging.getLogger(__name__)

TABLE = 'attendance_makeup_requests'
ORIGIN_TYPE = 'MAKEUP_REQUEST'

STATUS_DRAFT = 'DRAFT'
STATUS_SUBMITTED = 'SUBMITTED'
STATUS_APPROVED = 'APPROVED'
STATUS_REJECTED = 'REJECTED'
STATUS_CANCELLED = 'CANCELLED'

PUNCH_IN = 'IN'
PUNCH_OUT = 'OUT'
_PUNCH_TYPES = (PUNCH_IN, PUNCH_OUT)

_SCHEDULE_STATUSES = ('DRAFT', 'PUBLISHED', 'COMPLETED')

_FIELD_SQL = (
    'id, employee_id, group_id, work_date, punch_type, requested_punch_time, '
    'duration_minutes, evidence_document_id, status, approver_id, punch_record_id'
)


# ---------------------------------------------------------------------------
# 读模型
# ---------------------------------------------------------------------------

def _load_request(conn: sqlite3.Connection, tenant_id: int,
                  request_id: int) -> Dict[str, Any]:
    row = conn.execute(
        'SELECT {0} FROM {1} WHERE tenant_id=? AND id=?'.format(_FIELD_SQL, TABLE),
        (tenant_id, request_id),
    ).fetchone()
    if not row:
        raise ValueError('MAKEUP_REQUEST_NOT_FOUND')
    return {
        'id': int(row[0]),
        'employee_id': int(row[1]),
        'group_id': int(row[2]) if row[2] is not None else None,
        'work_date': str(row[3]),
        'punch_type': str(row[4]),
        'requested_punch_time': str(row[5]),
        'duration_minutes': int(row[6] or 0),
        'evidence_document_id': row[7],
        'status': str(row[8]),
        'approver_id': row[9],
        'punch_record_id': row[10],
    }


def _load_status(conn: sqlite3.Connection, tenant_id: int,
                 request_id: int) -> Optional[str]:
    row = conn.execute(
        'SELECT status FROM {0} WHERE tenant_id=? AND id=?'.format(TABLE),
        (tenant_id, request_id),
    ).fetchone()
    return str(row[0]) if row else None


def _invalid_state(status: Optional[str]) -> ValueError:
    return ValueError('MAKEUP_REQUEST_STATE_INVALID: {0}'.format(status or '空'))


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


def _load_makeup_rule(conn: sqlite3.Connection, tenant_id: int,
                      group_id: int) -> Dict[str, int]:
    """考勤组绑定 ACTIVE 打卡规则上的补签限额（fail-closed）。"""
    row = conn.execute(
        'SELECT p.status, p.makeup_max_days_after, p.makeup_max_times_per_month, '
        '       p.makeup_max_minutes, p.makeup_escalate_after '
        'FROM attendance_punch_rules p '
        'JOIN attendance_groups g ON g.punch_rule_id=p.id '
        'WHERE g.tenant_id=? AND g.id=? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if not row or str(row[0] or '').lower() != 'active':
        raise ValueError('MAKEUP_RULE_MISSING: attendance group has no active punch rule')
    return {
        'makeup_max_days_after': int(row[1] or 0),
        'makeup_max_times_per_month': int(row[2] or 0),
        'makeup_max_minutes': int(row[3] or 0),
        'makeup_escalate_after': int(row[4] or 0),
    }


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _load_planned_times(conn: sqlite3.Connection, tenant_id: int,
                        employee_id: int, work_date: str) -> Tuple[Optional[datetime],
                                                                   Optional[datetime]]:
    marks = ', '.join('?' for _ in _SCHEDULE_STATUSES)
    row = conn.execute(
        'SELECT planned_start, planned_end FROM attendance_schedules '
        'WHERE tenant_id=? AND employee_id=? AND work_date=? '
        '  AND status IN ({0}) ORDER BY id DESC LIMIT 1'.format(marks),
        (tenant_id, employee_id, work_date) + _SCHEDULE_STATUSES,
    ).fetchone()
    if not row:
        return None, None
    return _parse_dt(row[0]), _parse_dt(row[1])


def compute_duration_minutes(conn: sqlite3.Connection, tenant_id: int,
                             employee_id: int, work_date: str, punch_type: str,
                             requested_punch_time: Any) -> int:
    """补签时长（分钟）单点计算：补签时刻与计划班次时刻的偏差，下限 0。"""
    if punch_type not in _PUNCH_TYPES:
        raise ValueError('MAKEUP_PUNCH_TYPE_INVALID: {0}'.format(punch_type))
    requested = _parse_dt(requested_punch_time)
    if requested is None:
        raise ValueError('MAKEUP_PUNCH_TIME_INVALID: {0}'.format(requested_punch_time))
    planned_start, planned_end = _load_planned_times(
        conn, tenant_id, employee_id, work_date)
    planned = planned_start if punch_type == PUNCH_IN else planned_end
    if planned is None:
        return 0
    delta = requested - planned if punch_type == PUNCH_IN else planned - requested
    minutes = int(delta.total_seconds() // 60)
    return minutes if minutes > 0 else 0


# ---------------------------------------------------------------------------
# 窗口 / 限额
# ---------------------------------------------------------------------------

def check_makeup_window(work_date: str, max_days_after: int,
                        today: Optional[date] = None) -> None:
    """可追溯窗口：work_date 距今天不得超过 makeup_max_days_after 天。"""
    if max_days_after <= 0:
        return
    try:
        target = datetime.strptime(str(work_date)[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        raise ValueError('MAKEUP_WORK_DATE_INVALID: {0}'.format(work_date))
    current = today or date.today()
    if (current - target).days > max_days_after:
        raise ValueError(
            'MAKEUP_WINDOW_EXCEEDED: {0} 超过可追溯 {1} 天'.format(work_date, max_days_after))


def _month_range(work_date: str) -> Tuple[str, str]:
    parsed = datetime.strptime(str(work_date)[:10], '%Y-%m-%d').date()
    last_day = calendar.monthrange(parsed.year, parsed.month)[1]
    return (
        parsed.replace(day=1).isoformat(),
        parsed.replace(day=last_day).isoformat(),
    )


def evaluate_makeup_quota(
    conn: sqlite3.Connection,
    tenant_id: int,
    employee_id: int,
    work_date: str,
    duration_minutes: int,
    group_id: Optional[int] = None,
    exclude_request_id: Optional[int] = None,
) -> Dict[str, Any]:
    """月度补签限额判定（唯一实现；提交 fail-fast + 审批同事务复查复用）。

    Returns:
        {'allowed', 'escalated', 'reasons', 'usage', 'rule', 'group_id'}
        · allowed=False 时由调用方抛 MAKEUP_LIMIT_EXCEEDED
        · 超限但 escalate_after>0 ⇒ allowed=True ∧ escalated=True（升级审批）
    """
    resolved_group = group_id or _resolve_group_id(
        conn, tenant_id, employee_id, work_date)
    rule = _load_makeup_rule(conn, tenant_id, resolved_group)
    month_start, month_end = _month_range(work_date)

    sql = (
        "SELECT COUNT(*), COALESCE(SUM(duration_minutes), 0) FROM {0} "
        "WHERE tenant_id=? AND employee_id=? "
        "  AND status IN ('SUBMITTED', 'APPROVED') "
        "  AND work_date BETWEEN ? AND ?".format(TABLE)
    )
    args = [tenant_id, employee_id, month_start, month_end]
    if exclude_request_id is not None:
        sql += ' AND id<>?'
        args.append(exclude_request_id)
    count, minutes = conn.execute(sql, tuple(args)).fetchone()
    used_count = int(count or 0)
    used_minutes = int(minutes or 0)

    reasons = []
    max_times = rule['makeup_max_times_per_month']
    if max_times > 0 and used_count + 1 > max_times:
        reasons.append('MAKEUP_LIMIT_EXCEEDED_TIMES: {0}+1>{1}'.format(used_count, max_times))
    max_minutes = rule['makeup_max_minutes']
    if max_minutes > 0 and used_minutes + int(duration_minutes or 0) > max_minutes:
        reasons.append('MAKEUP_LIMIT_EXCEEDED_MINUTES: {0}+{1}>{2}'.format(
            used_minutes, int(duration_minutes or 0), max_minutes))

    escalated = bool(reasons) and rule['makeup_escalate_after'] > 0
    return {
        'allowed': (not reasons) or escalated,
        'escalated': escalated,
        'reasons': reasons,
        'usage': {
            'month_start': month_start,
            'month_end': month_end,
            'count': used_count,
            'minutes': used_minutes,
            'pending_count': used_count + 1,
            'pending_minutes': used_minutes + int(duration_minutes or 0),
        },
        'rule': dict(rule),
        'group_id': resolved_group,
    }


def _assert_no_duplicate_request(conn: sqlite3.Connection, tenant_id: int,
                                 request: Dict[str, Any]) -> None:
    """同一员工同一天同一打卡类型只允许一张在途/已通过补签。"""
    row = conn.execute(
        "SELECT id FROM {0} WHERE tenant_id=? AND employee_id=? AND work_date=? "
        "  AND punch_type=? AND status IN ('SUBMITTED', 'APPROVED') AND id<>? "
        "LIMIT 1".format(TABLE),
        (tenant_id, request['employee_id'], request['work_date'],
         request['punch_type'], request['id']),
    ).fetchone()
    if row:
        raise ValueError('MAKEUP_DUPLICATE_REQUEST: 已存在生效补签 #{0}'.format(row[0]))


# ---------------------------------------------------------------------------
# 状态推进（CAS）
# ---------------------------------------------------------------------------

def submit_makeup_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """提交补签：DRAFT → SUBMITTED；窗口 + 限额 fail-fast（在途计入）。"""
    request = _load_request(conn, tenant_id, request_id)
    status = request['status']
    if status == STATUS_SUBMITTED:
        return {
            'request_id': request_id,
            'new_status': STATUS_SUBMITTED,
            'already_applied': True,
            'duration_minutes': request['duration_minutes'],
            'escalated': False,
        }
    if status != STATUS_DRAFT:
        raise _invalid_state(status)

    _assert_no_duplicate_request(conn, tenant_id, request)

    group_id = request['group_id'] or _resolve_group_id(
        conn, tenant_id, request['employee_id'], request['work_date'])
    rule = _load_makeup_rule(conn, tenant_id, group_id)
    check_makeup_window(request['work_date'], rule['makeup_max_days_after'], today=today)
    duration = compute_duration_minutes(
        conn, tenant_id, request['employee_id'], request['work_date'],
        request['punch_type'], request['requested_punch_time'])
    quota = evaluate_makeup_quota(
        conn, tenant_id, request['employee_id'], request['work_date'],
        duration, group_id=group_id, exclude_request_id=request_id)
    if not quota['allowed']:
        raise ValueError('MAKEUP_LIMIT_EXCEEDED: {0}'.format('; '.join(quota['reasons'])))

    cur = conn.execute(
        "UPDATE {0} SET status='SUBMITTED', group_id=?, duration_minutes=?, "
        "updated_at=datetime('now') WHERE tenant_id=? AND id=? AND status='DRAFT'".format(TABLE),
        (group_id, duration, tenant_id, request_id),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, tenant_id, request_id)
        if latest == STATUS_SUBMITTED:
            return {
                'request_id': request_id,
                'new_status': STATUS_SUBMITTED,
                'already_applied': True,
                'duration_minutes': duration,
                'escalated': quota['escalated'],
            }
        raise _invalid_state(latest)
    return {
        'request_id': request_id,
        'new_status': STATUS_SUBMITTED,
        'already_applied': False,
        'duration_minutes': duration,
        'escalated': quota['escalated'],
        'quota_usage': quota['usage'],
    }


def _enqueue_recalc_failure(conn: sqlite3.Connection, tenant_id: int,
                            request: Dict[str, Any], errors: list) -> None:
    """P1-1 重算失败可见：按补签单入队（单日失败不中断审批推进）。"""
    from meta.services.hu_exception_service import HuExceptionService

    dates = sorted({str(item.get('work_date')) for item in errors
                    if item.get('work_date')})
    detail = '; '.join('{0}: {1}'.format(item.get('work_date'), item.get('error'))
                       for item in errors[:5])
    logger.warning('[attendance] 补签单 %s 重算失败 %d 天: %s',
                   request.get('id'), len(errors), detail)
    HuExceptionService.from_any(conn).enqueue(
        stage='attendance_recalc', error_code='ATTENDANCE_RECALC_FAILED',
        error_message=detail or '考勤日结果重算失败',
        org_id=tenant_id,
        doc_type='attendance_makeup_request', doc_id=request.get('id'),
        payload={'employee_id': request.get('employee_id'), 'dates': dates,
                 'errors': errors[:20]},
        severity='medium')


def approve_makeup_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approver_id: Optional[int] = None,
    comment: Optional[str] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """审批通过：CAS 到 APPROVED → 同事务复查限额 → 落人工打卡 → 重算当日。"""
    request = _load_request(conn, tenant_id, request_id)
    if request['status'] == STATUS_APPROVED:
        return {
            'request_id': request_id,
            'new_status': STATUS_APPROVED,
            'already_applied': True,
            'punch_record_id': request['punch_record_id'],
            'recalculated': False,
        }
    if request['status'] != STATUS_SUBMITTED:
        raise _invalid_state(request['status'])

    cur = conn.execute(
        "UPDATE {0} SET status='APPROVED', "
        "approver_id=COALESCE(?, approver_id), "
        "decided_at=datetime('now'), "
        "decision_note=COALESCE(?, decision_note), "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'".format(TABLE),
        (approver_id, comment, tenant_id, request_id),
    )
    if cur.rowcount == 0:
        latest = _load_status(conn, tenant_id, request_id)
        if latest == STATUS_APPROVED:
            reloaded = _load_request(conn, tenant_id, request_id)
            return {
                'request_id': request_id,
                'new_status': STATUS_APPROVED,
                'already_applied': True,
                'punch_record_id': reloaded['punch_record_id'],
                'recalculated': False,
            }
        raise _invalid_state(latest)

    # 审批时同事务复查（调用方回滚即可让重试从 SUBMITTED 重新进入）
    quota = evaluate_makeup_quota(
        conn, tenant_id, request['employee_id'], request['work_date'],
        request['duration_minutes'], group_id=request['group_id'],
        exclude_request_id=request_id)
    if not quota['allowed']:
        raise ValueError('MAKEUP_LIMIT_EXCEEDED: {0}'.format('; '.join(quota['reasons'])))
    if today is not None:
        rule = quota['rule']
        check_makeup_window(request['work_date'], rule['makeup_max_days_after'], today=today)

    punch = record_punch(conn, tenant_id, {
        'employee_id': request['employee_id'],
        'punch_time': request['requested_punch_time'],
        'punch_type': request['punch_type'],
        'method': 'MANUAL',
        'source': 'MANUAL',
        'group_id': request['group_id'],
        'is_offline': False,
        'is_mock_location': False,
        'origin_type': ORIGIN_TYPE,
        'origin_id': request_id,
    })
    if punch.get('status') != 'VALID' or not punch.get('record_id'):
        reason = punch.get('duplicate_channel') or punch.get('status')
        raise ValueError('MAKEUP_PUNCH_REJECTED: {0}'.format(reason))

    punch_record_id = int(punch['record_id'])
    conn.execute(
        'UPDATE {0} SET punch_record_id=?, updated_at=datetime(\'now\') '
        'WHERE tenant_id=? AND id=?'.format(TABLE),
        (punch_record_id, tenant_id, request_id),
    )

    recalc = recalculate_range(
        conn, tenant_id, [request['employee_id']],
        request['work_date'], request['work_date'])
    errors = recalc.get('errors') or []
    if errors:
        _enqueue_recalc_failure(conn, tenant_id, request, errors)

    # P1-2 审批留痕：状态推进成功后写审计（对象类型用规格口径）
    from meta.core.action_executor import AuditLogger
    from meta.services.hu_exception_service import HuExceptionService, ensure_data_source

    audit_logger = AuditLogger(ensure_data_source(conn))
    audit_logger.set_user(user_id=approver_id, user_name='attendance_approval')
    audit_ok = audit_logger.log(
        'attendance_makeup_request', request_id, 'approve',
        old_value={'status': request['status']},
        new_value={'status': STATUS_APPROVED},
        extra_data={'employee_id': request['employee_id'],
                    'work_date': request['work_date'],
                    'punch_record_id': punch_record_id,
                    'recalc_failed': len(errors)})
    if not audit_ok:
        HuExceptionService.from_any(conn).enqueue(
            stage='audit', error_code='AUDIT_WRITE_FAILED',
            error_message='审批审计写入失败',
            org_id=tenant_id,
            doc_type='attendance_makeup_request', doc_id=request_id,
            payload={'action': 'approve', 'recalc_failed': len(errors)},
            severity='medium')

    return {
        'request_id': request_id,
        'new_status': STATUS_APPROVED,
        'already_applied': False,
        'punch_record_id': punch_record_id,
        'recalculated': True,
        'recalc': {
            'processed': recalc.get('processed'),
            'failed': recalc.get('failed'),
        },
    }


def reject_makeup_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    approver_id: Optional[int] = None,
    comment: Optional[str] = None,
) -> Dict[str, Any]:
    """审批驳回：SUBMITTED → REJECTED（不落打卡、不重算）。"""
    cur = conn.execute(
        "UPDATE {0} SET status='REJECTED', "
        "approver_id=COALESCE(?, approver_id), "
        "decided_at=datetime('now'), "
        "decision_note=COALESCE(?, decision_note), "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'".format(TABLE),
        (approver_id, comment, tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, tenant_id, request_id)
        if status is None:
            raise ValueError('MAKEUP_REQUEST_NOT_FOUND')
        if status != STATUS_REJECTED:
            raise _invalid_state(status)
        return {'request_id': request_id, 'new_status': STATUS_REJECTED,
                'already_applied': True}
    return {'request_id': request_id, 'new_status': STATUS_REJECTED,
            'already_applied': False}


def cancel_makeup_request(
    conn: sqlite3.Connection,
    tenant_id: int,
    request_id: int,
    comment: Optional[str] = None,
) -> Dict[str, Any]:
    """取消补签：仅 SUBMITTED → CANCELLED（已通过不可取消）。"""
    cur = conn.execute(
        "UPDATE {0} SET status='CANCELLED', "
        "decision_note=COALESCE(?, decision_note), "
        "updated_at=datetime('now') "
        "WHERE tenant_id=? AND id=? AND status='SUBMITTED'".format(TABLE),
        (comment, tenant_id, request_id),
    )
    if cur.rowcount == 0:
        status = _load_status(conn, tenant_id, request_id)
        if status is None:
            raise ValueError('MAKEUP_REQUEST_NOT_FOUND')
        if status == STATUS_CANCELLED:
            return {'request_id': request_id, 'new_status': STATUS_CANCELLED,
                    'already_applied': True}
        if status == STATUS_APPROVED:
            raise ValueError('MAKEUP_CANCEL_FORBIDDEN: 已通过的补签不可取消')
        raise _invalid_state(status)
    return {'request_id': request_id, 'new_status': STATUS_CANCELLED,
            'already_applied': False}