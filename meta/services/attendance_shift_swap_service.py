# -*- coding: utf-8 -*-
"""换班 / 开放班次服务（HCM 排班域 Phase A+）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.3 L216 / §4.2 L456 / §5 L719

口径:
  · SWAP（换班）: 发起 → 对方确认 → 主管审批 → 两条同日 PUBLISHED 排班互换
    employee_id，source 均改写为 SWAP；
  · OPEN（开放班次）: 发起（无对手方，直送审批）→ 主管审批 → 源排班 employee_id
    改写为认领人，source=SWAP；
  · 审批通过时复用 attendance_schedule_generator.validate_assignment 做
    最小班间休息 / 周计划工时上限校验（与发布同一套规则）；
  · 本模块不建连接、不 commit，事务边界由 action handler 提供。

错误码（英文大写常量式）:
  SHIFT_SWAP_NOT_FOUND / SHIFT_SWAP_STATUS_INVALID / SOURCE_SCHEDULE_INVALID /
  TARGET_SCHEDULE_INVALID / PEER_MISMATCH / TARGET_EMPLOYEE_REQUIRED /
  CLAIMER_REQUIRED / CLAIMER_SAME_AS_REQUESTER / SCHEDULE_NOT_PUBLISHED
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict, Optional

from meta.services.attendance_schedule_generator import validate_assignment

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

REQUEST_TYPE_SWAP = 'SWAP'
REQUEST_TYPE_OPEN = 'OPEN'

STATUS_DRAFT = 'DRAFT'
STATUS_PENDING_PEER = 'PENDING_PEER'
STATUS_PENDING_APPROVAL = 'PENDING_APPROVAL'
STATUS_APPLIED = 'APPLIED'
STATUS_REJECTED = 'REJECTED'
STATUS_CANCELLED = 'CANCELLED'

SOURCE_SWAP = 'SWAP'

_REQUEST_COLUMNS = (
    'id, request_type, requester_employee_id, target_employee_id, work_date, '
    'shift_id, seq, source_schedule_id, target_schedule_id, reason, status, org_id'
)


def _now() -> str:
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def _load_request(conn: sqlite3.Connection, tenant_id: int, request_id: int) -> Dict[str, Any]:
    row = conn.execute(
        f'SELECT {_REQUEST_COLUMNS} FROM attendance_shift_swaps '
        f'WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, request_id),
    ).fetchone()
    if row is None:
        raise ValueError('SHIFT_SWAP_NOT_FOUND: %s' % request_id)
    keys = [c.strip() for c in _REQUEST_COLUMNS.split(',')]
    return dict(zip(keys, row))


def _load_schedule(conn: sqlite3.Connection, tenant_id: int, schedule_id: int,
                   role: str) -> Dict[str, Any]:
    row = conn.execute(
        'SELECT id, employee_id, work_date, group_id, shift_id, seq, planned_start, '
        'planned_end, break_minutes, source, status FROM attendance_schedules '
        'WHERE tenant_id=? AND id=? LIMIT 1',
        (tenant_id, schedule_id),
    ).fetchone()
    if row is None:
        raise ValueError('%s: schedule %s not found' % (role, schedule_id))
    keys = ('id', 'employee_id', 'work_date', 'group_id', 'shift_id', 'seq',
            'planned_start', 'planned_end', 'break_minutes', 'source', 'status')
    schedule = dict(zip(keys, row))
    if str(schedule['status'] or '') != 'PUBLISHED':
        raise ValueError(
            '%s: schedule %s is not PUBLISHED (status=%s)'
            % (role, schedule_id, schedule['status']))
    return schedule


def _cas_status(conn: sqlite3.Connection, tenant_id: int, request_id: int,
                from_status: str, to_status: str, extra_sql: str = '',
                extra_params: tuple = ()) -> bool:
    """状态 CAS 推进；返回是否命中（未命中即并发/幂等场景）。"""
    cur = conn.execute(
        f'UPDATE attendance_shift_swaps SET status=?, updated_at=? {extra_sql} '
        f'WHERE tenant_id=? AND id=? AND status=?',
        (to_status, _now(), *extra_params, tenant_id, request_id, from_status),
    )
    return cur.rowcount > 0


def _result(request_id: int, new_status: str, already_applied: bool = False,
            applied_schedule_ids: Optional[list] = None) -> Dict[str, Any]:
    payload = {
        'request_id': request_id,
        'new_status': new_status,
        'already_applied': already_applied,
    }
    if applied_schedule_ids is not None:
        payload['applied_schedule_ids'] = applied_schedule_ids
    return payload


# ---------------------------------------------------------------------------
# 1) 提交
# ---------------------------------------------------------------------------

def submit_request(conn: sqlite3.Connection, tenant_id: int, request_id: int,
                   target_employee_id: Optional[int] = None) -> Dict[str, Any]:
    """提交换班 / 开放班次。

    SWAP: DRAFT → PENDING_PEER（须有对手方与对方排班，双方排班同日均 PUBLISHED）
    OPEN: DRAFT → PENDING_APPROVAL（无对手方，可带候选认领人）
    """
    request = _load_request(conn, tenant_id, request_id)
    if request['status'] != STATUS_DRAFT:
        if request['status'] in (STATUS_PENDING_PEER, STATUS_PENDING_APPROVAL, STATUS_APPLIED):
            return _result(request_id, request['status'], already_applied=True)
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: %s' % request['status'])

    request_type = str(request['request_type'] or REQUEST_TYPE_SWAP)
    source = _load_schedule(conn, tenant_id, int(request['source_schedule_id']),
                            'SOURCE_SCHEDULE_INVALID')
    if int(source['employee_id']) != int(request['requester_employee_id']):
        raise ValueError('SOURCE_SCHEDULE_INVALID: not owned by requester')

    target_emp = target_employee_id if target_employee_id is not None \
        else request['target_employee_id']
    work_date = str(request['work_date'] or source['work_date'])[:10]

    if request_type == REQUEST_TYPE_SWAP:
        if not target_emp:
            raise ValueError('TARGET_EMPLOYEE_REQUIRED: SWAP needs target employee')
        if int(target_emp) == int(request['requester_employee_id']):
            raise ValueError('TARGET_EMPLOYEE_REQUIRED: target equals requester')
        if not request['target_schedule_id']:
            raise ValueError('TARGET_SCHEDULE_INVALID: SWAP needs target schedule')
        target = _load_schedule(conn, tenant_id, int(request['target_schedule_id']),
                                'TARGET_SCHEDULE_INVALID')
        if int(target['employee_id']) != int(target_emp):
            raise ValueError('TARGET_SCHEDULE_INVALID: not owned by target employee')
        if str(target['work_date'])[:10] != work_date:
            raise ValueError('TARGET_SCHEDULE_INVALID: work_date mismatch')
        to_status = STATUS_PENDING_PEER
    else:
        to_status = STATUS_PENDING_APPROVAL

    # 用源排班快照回填 shift / seq / work_date / org（避免调用方漏填）
    conn.execute(
        'UPDATE attendance_shift_swaps SET shift_id=?, seq=?, work_date=?, '
        'target_employee_id=?, status=?, updated_at=? '
        'WHERE tenant_id=? AND id=? AND status=?',
        (int(source['shift_id']), int(source['seq'] or 1), work_date,
         int(target_emp) if target_emp else None, to_status, _now(),
         tenant_id, request_id, STATUS_DRAFT),
    )
    return _result(request_id, to_status)


# ---------------------------------------------------------------------------
# 2) 对方确认
# ---------------------------------------------------------------------------

def confirm_peer(conn: sqlite3.Connection, tenant_id: int, request_id: int,
                 confirmed_by_employee_id: Optional[int] = None) -> Dict[str, Any]:
    """对方确认换班（PENDING_PEER → PENDING_APPROVAL）。"""
    request = _load_request(conn, tenant_id, request_id)
    if request['status'] == STATUS_PENDING_APPROVAL:
        return _result(request_id, STATUS_PENDING_APPROVAL, already_applied=True)
    if request['status'] != STATUS_PENDING_PEER:
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: %s' % request['status'])

    target_emp = request['target_employee_id']
    if not target_emp:
        raise ValueError('TARGET_EMPLOYEE_REQUIRED: no peer to confirm')
    if confirmed_by_employee_id is not None and \
            int(confirmed_by_employee_id) != int(target_emp):
        raise ValueError('PEER_MISMATCH: confirmed by %s, expected %s'
                         % (confirmed_by_employee_id, target_emp))

    ok = _cas_status(conn, tenant_id, request_id, STATUS_PENDING_PEER,
                     STATUS_PENDING_APPROVAL,
                     extra_sql=', peer_confirmed_at=?', extra_params=(_now(),))
    if not ok:
        current = _load_request(conn, tenant_id, request_id)['status']
        if current == STATUS_PENDING_APPROVAL:
            return _result(request_id, current, already_applied=True)
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: %s' % current)
    return _result(request_id, STATUS_PENDING_APPROVAL)


# ---------------------------------------------------------------------------
# 3) 审批通过并生效
# ---------------------------------------------------------------------------

def approve_request(conn: sqlite3.Connection, tenant_id: int, request_id: int,
                    approver_id: Optional[int] = None,
                    claimer_employee_id: Optional[int] = None,
                    comment: Optional[str] = None) -> Dict[str, Any]:
    """审批通过并同事务改写排班（PENDING_APPROVAL → APPLIED）。

    换班: 两条排班互换 employee_id；开放: 源排班改派给认领人。
    改写前对受影响员工执行最小休息 / 周工时校验，不合规抛
    MIN_REST_VIOLATION / WEEKLY_HOURS_EXCEEDED，整笔审批回滚。
    """
    request = _load_request(conn, tenant_id, request_id)
    if request['status'] == STATUS_APPLIED:
        return _result(request_id, STATUS_APPLIED, already_applied=True)
    if request['status'] != STATUS_PENDING_APPROVAL:
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: %s' % request['status'])

    request_type = str(request['request_type'] or REQUEST_TYPE_SWAP)
    source = _load_schedule(conn, tenant_id, int(request['source_schedule_id']),
                            'SOURCE_SCHEDULE_INVALID')
    requester = int(request['requester_employee_id'])
    affected = [int(source['id'])]

    if request_type == REQUEST_TYPE_SWAP:
        target = _load_schedule(conn, tenant_id, int(request['target_schedule_id']),
                                'TARGET_SCHEDULE_INVALID')
        peer = int(request['target_employee_id'] or target['employee_id'])
        affected.append(int(target['id']))
        # 互换后：源排班归对方、对方排班归发起人；校验双方新班次
        validate_assignment(
            conn, tenant_id, peer, str(source['work_date'])[:10],
            source['planned_start'], source['planned_end'],
            break_minutes=source['break_minutes'] or 0,
            group_id=source['group_id'], exclude_schedule_ids=affected,
        )
        validate_assignment(
            conn, tenant_id, requester, str(target['work_date'])[:10],
            target['planned_start'], target['planned_end'],
            break_minutes=target['break_minutes'] or 0,
            group_id=target['group_id'], exclude_schedule_ids=affected,
        )
        conn.execute(
            'UPDATE attendance_schedules SET employee_id=?, source=?, updated_at=? '
            'WHERE tenant_id=? AND id=?',
            (peer, SOURCE_SWAP, _now(), tenant_id, int(source['id'])),
        )
        conn.execute(
            'UPDATE attendance_schedules SET employee_id=?, source=?, updated_at=? '
            'WHERE tenant_id=? AND id=?',
            (requester, SOURCE_SWAP, _now(), tenant_id, int(target['id'])),
        )
    else:
        claimer = claimer_employee_id if claimer_employee_id is not None \
            else request['target_employee_id']
        if not claimer:
            raise ValueError('CLAIMER_REQUIRED: open shift needs claimer')
        if int(claimer) == requester:
            raise ValueError('CLAIMER_SAME_AS_REQUESTER: claimer is the requester')
        validate_assignment(
            conn, tenant_id, int(claimer), str(source['work_date'])[:10],
            source['planned_start'], source['planned_end'],
            break_minutes=source['break_minutes'] or 0,
            group_id=source['group_id'], exclude_schedule_ids=affected,
        )
        conn.execute(
            'UPDATE attendance_schedules SET employee_id=?, source=?, updated_at=? '
            'WHERE tenant_id=? AND id=?',
            (int(claimer), SOURCE_SWAP, _now(), tenant_id, int(source['id'])),
        )
        conn.execute(
            'UPDATE attendance_shift_swaps SET target_employee_id=? '
            'WHERE tenant_id=? AND id=?',
            (int(claimer), tenant_id, request_id),
        )

    now = _now()
    ok = _cas_status(
        conn, tenant_id, request_id, STATUS_PENDING_APPROVAL, STATUS_APPLIED,
        extra_sql=', approver_id=?, approved_at=?, applied_at=?, reason=COALESCE(?, reason)',
        extra_params=(approver_id, now, now, comment),
    )
    if not ok:
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: concurrent update')
    return _result(request_id, STATUS_APPLIED, applied_schedule_ids=affected)


# ---------------------------------------------------------------------------
# 4) 驳回 / 取消
# ---------------------------------------------------------------------------

def reject_request(conn: sqlite3.Connection, tenant_id: int, request_id: int,
                   approver_id: Optional[int] = None,
                   comment: Optional[str] = None) -> Dict[str, Any]:
    """驳回（PENDING_PEER / PENDING_APPROVAL → REJECTED）。"""
    request = _load_request(conn, tenant_id, request_id)
    if request['status'] == STATUS_REJECTED:
        return _result(request_id, STATUS_REJECTED, already_applied=True)
    if request['status'] not in (STATUS_PENDING_PEER, STATUS_PENDING_APPROVAL):
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: %s' % request['status'])
    now = _now()
    conn.execute(
        'UPDATE attendance_shift_swaps SET status=?, approver_id=?, approved_at=?, '
        'reason=COALESCE(?, reason), updated_at=? '
        'WHERE tenant_id=? AND id=? AND status IN (?, ?)',
        (STATUS_REJECTED, approver_id, now, comment, now,
         tenant_id, request_id, STATUS_PENDING_PEER, STATUS_PENDING_APPROVAL),
    )
    return _result(request_id, STATUS_REJECTED)


def cancel_request(conn: sqlite3.Connection, tenant_id: int, request_id: int,
                   operator_employee_id: Optional[int] = None,
                   comment: Optional[str] = None) -> Dict[str, Any]:
    """取消（DRAFT / PENDING_* → CANCELLED）；已生效不可取消。"""
    request = _load_request(conn, tenant_id, request_id)
    if request['status'] == STATUS_CANCELLED:
        return _result(request_id, STATUS_CANCELLED, already_applied=True)
    if request['status'] not in (STATUS_DRAFT, STATUS_PENDING_PEER, STATUS_PENDING_APPROVAL):
        raise ValueError('SHIFT_SWAP_STATUS_INVALID: %s' % request['status'])
    if operator_employee_id is not None and \
            int(operator_employee_id) != int(request['requester_employee_id']):
        raise ValueError('PEER_MISMATCH: only requester can cancel')
    conn.execute(
        'UPDATE attendance_shift_swaps SET status=?, reason=COALESCE(?, reason), '
        'updated_at=? WHERE tenant_id=? AND id=? AND status IN (?, ?, ?)',
        (STATUS_CANCELLED, comment, _now(), tenant_id, request_id,
         STATUS_DRAFT, STATUS_PENDING_PEER, STATUS_PENDING_APPROVAL),
    )
    return _result(request_id, STATUS_CANCELLED)


# ---------------------------------------------------------------------------
# action_runtime 适配层（信封 → 参数归一 → 事务边界）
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


def _optional_int(params, key: str) -> Optional[int]:
    raw = (params or {}).get(key)
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def shift_swap_submit_handler(params, context=None):
    """提交换班 / 开放班次。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'shift_swap_id')
        target = _optional_int(params, 'target_employee_id')
        result = _run_in_transaction(
            lambda ds: submit_request(ds, tenant_id, request_id, target))
        return success(result, '换班申请已提交')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'SHIFT_SWAP_SUBMIT_FAILED')


def shift_swap_confirm_peer_handler(params, context=None):
    """对方确认换班。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'shift_swap_id')
        confirmed_by = _optional_int(params, 'confirmed_by_employee_id')
        result = _run_in_transaction(
            lambda ds: confirm_peer(ds, tenant_id, request_id, confirmed_by))
        return success(result, '换班已由对方确认，待主管审批')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'SHIFT_SWAP_CONFIRM_FAILED')


def shift_swap_approve_handler(params, context=None):
    """审批通过并生效。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'shift_swap_id')
        claimer = _optional_int(params, 'claimer_employee_id')
        comment = (params or {}).get('comment')
        approver = _current_user_id()
        result = _run_in_transaction(
            lambda ds: approve_request(ds, tenant_id, request_id, approver, claimer, comment))
        return success(result, '换班已生效，排班已改写')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'SHIFT_SWAP_APPROVE_FAILED')


def shift_swap_reject_handler(params, context=None):
    """驳回换班。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'shift_swap_id')
        comment = (params or {}).get('comment')
        approver = _current_user_id()
        result = _run_in_transaction(
            lambda ds: reject_request(ds, tenant_id, request_id, approver, comment))
        return success(result, '换班已驳回')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'SHIFT_SWAP_REJECT_FAILED')


def shift_swap_cancel_handler(params, context=None):
    """取消换班。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        request_id = _record_id(params, 'shift_swap_id')
        comment = (params or {}).get('comment')
        operator = _current_user_id()
        result = _run_in_transaction(
            lambda ds: cancel_request(ds, tenant_id, request_id, operator or None, comment))
        return success(result, '换班申请已取消')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'SHIFT_SWAP_CANCEL_FAILED')