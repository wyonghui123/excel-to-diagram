# -*- coding: utf-8 -*-
"""人员旅程与旅程任务（HCM P1-2）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.5 journey / journey_task、§6.3 ⑥⑦、§14 SS17、C8。

口径:
  · **旅程挂流程**：``process_instance_id`` 必填，旅程不单独漂移；流程状态仍是
    唯一真源（SS16），旅程 ``status`` 只表达旅程自身生命周期。
  · **离场阻断唯一真源 = journey_task.is_blocking**（SS17）：不另建 gate 表；
    离职旅程完成时若存在未完成的阻断任务则拒绝（``force=True`` 才允许越权）。
  · **状态变更只写事件**（C8）：journey.created / journey.completed /
    journey.task_completed 通过 outbox 发出，调用方负责提交。
  · 幂等：任务/旅程重复完成直接返回 ``changed=False``，不重复发事件。
"""
import uuid
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.event_names import (
    JOURNEY_COMPLETED,
    JOURNEY_CREATED,
    JOURNEY_TASK_COMPLETED,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)

JOURNEY_TABLE = 'journeys'
TASK_TABLE = 'journey_tasks'
PROCESS_TABLE = 'process_instances'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'journey'

#: §3.5 旅程类型
JOURNEY_TYPES = frozenset({'onboarding', 'offboarding', 'transfer', 'mobility'})

#: 旅程状态（平台补充，见 journey.yaml 偏差登记③）
JOURNEY_STATUSES = frozenset({'draft', 'in_progress', 'on_hold', 'completed', 'cancelled'})

#: 未完成任务状态：命中即视为「任务尚未闭环」
OPEN_TASK_STATUSES = frozenset({'pending', 'in_progress', 'blocked'})

#: 允许挂载旅程的流程状态（终态流程不再新建旅程）
LIVE_PROCESS_STATES = frozenset({
    'draft', 'in_progress', 'pending_approval', 'approved',
    'approved_waiting', 'processing', 'failed', 'reactivated',
})


class JourneyError(ValueError):
    """旅程校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _emit(ds, event_name: str, entity_id: int, payload: Dict[str, Any],
          fingerprint: Any) -> None:
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=event_name,
            entity=EVENT_ENTITY,
            trigger='event',
        ),
        entity_id=entity_id,
        payload=payload,
        transaction_id='%s:%s' % (event_name, entity_id),
        dedupe_key=build_dedupe_key(
            event_name, EVENT_ENTITY, entity_id, fingerprint),
    )


def _load_journey(ds, journey_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM journeys WHERE id = ?', [journey_id], JOURNEY_TABLE)
    return rows[0] if rows else None


def _load_task(ds, journey_task_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM journey_tasks WHERE id = ?',
        [journey_task_id], TASK_TABLE)
    return rows[0] if rows else None


def _load_process(ds, process_instance_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM process_instances WHERE id = ?',
        [process_instance_id], PROCESS_TABLE)
    return rows[0] if rows else None


def _insert_task(ds, tenant_id: int, journey_id: int,
                 task: Dict[str, Any], created_by: str) -> int:
    now = _now()
    cursor = _tenant_scoped_execute(
        ds,
        'INSERT INTO journey_tasks (tenant_id, journey_id, task_code, '
        'task_name, assignee_role, due_date, status, is_blocking, remark, '
        'created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant_id, journey_id, task['task_code'], task['task_name'],
         task['assignee_role'], task['due_date'],
         task.get('status') or 'pending',
         1 if task.get('is_blocking') else 0, task.get('remark'),
         created_by, now, now],
        TASK_TABLE)
    return cursor.lastrowid


def create_journey(
        data_source, *, process_instance_id: int, journey_type: str,
        subject_party_id: int, owner_party_id: int, due_date: str,
        journey_no: Optional[str] = None,
        tasks: Optional[Iterable[Dict[str, Any]]] = None,
        status: str = 'draft',
        remark: Optional[str] = None,
        tenant_id: Optional[int] = None,
        created_by: str = 'system') -> Dict[str, Any]:
    """创建人员旅程（可同时生成旅程任务）。

    Args:
        tasks: 每个元素需含 ``task_code / task_name / assignee_role / due_date``，
            可选 ``is_blocking``（SS17 离场阻断唯一真源）。
        status: ``draft``（默认）或 ``in_progress``。

    Returns:
        ``{'journey_id', 'journey_no', 'status', 'task_ids'}``。
    """
    if journey_type not in JOURNEY_TYPES:
        raise JourneyError('invalid_journey_type', '未知的旅程类型: %s' % journey_type)
    if status not in ('draft', 'in_progress'):
        raise JourneyError('invalid_journey_status', '旅程初始状态非法: %s' % status)
    if not due_date:
        raise JourneyError('due_date_required', '旅程必须提供截止日期')

    process = _load_process(data_source, process_instance_id)
    if process is None:
        raise JourneyError('process_instance_not_found',
                           '流程实例不存在: %s' % process_instance_id)
    if process.get('state') not in LIVE_PROCESS_STATES:
        raise JourneyError('process_instance_closed',
                           '流程实例已结束，不能新建旅程: %s' % process.get('state'))

    tenant = tenant_id or process.get('tenant_id') or current_tenant_id()
    no = journey_no or 'JNY-%s-%s' % (journey_type, uuid.uuid4().hex[:10])
    now = _now()

    cursor = _tenant_scoped_execute(
        data_source,
        'INSERT INTO journeys (tenant_id, journey_no, process_instance_id, '
        'journey_type, subject_party_id, owner_party_id, status, due_date, '
        'remark, created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant, no, process_instance_id, journey_type, subject_party_id,
         owner_party_id, status, due_date, remark, created_by, now, now],
        JOURNEY_TABLE)
    journey_id = cursor.lastrowid

    task_ids: List[int] = []
    for task in tasks or []:
        for required in ('task_code', 'task_name', 'assignee_role', 'due_date'):
            if not task.get(required):
                raise JourneyError('invalid_task', '旅程任务缺少字段: %s' % required)
        task_ids.append(_insert_task(
            data_source, tenant, journey_id, task, created_by))

    _emit(data_source, JOURNEY_CREATED, journey_id, {
        'journey_id': journey_id,
        'journey_no': no,
        'journey_type': journey_type,
        'process_instance_id': process_instance_id,
        'subject_party_id': subject_party_id,
        'owner_party_id': owner_party_id,
        'status': status,
        'due_date': due_date,
        'task_ids': task_ids,
    }, '%s:%s' % (no, len(task_ids)))

    return {
        'journey_id': journey_id,
        'journey_no': no,
        'status': status,
        'task_ids': task_ids,
    }


def complete_task(
        data_source, journey_task_id: int, *,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """完成单个旅程任务（幂等；已取消任务拒绝完成）。"""
    task = _load_task(data_source, journey_task_id)
    if task is None:
        raise JourneyError('task_not_found', '旅程任务不存在: %s' % journey_task_id)

    if task.get('status') == 'completed':
        return {'journey_task_id': journey_task_id, 'status': 'completed',
                'changed': False, 'journey_id': task.get('journey_id')}
    if task.get('status') == 'cancelled':
        raise JourneyError('task_cancelled', '已取消的任务不能完成')

    now = _now()
    _tenant_scoped_execute(
        data_source,
        'UPDATE journey_tasks SET status = ?, completed_at = ?, '
        'remark = COALESCE(?, remark), updated_by = ?, updated_at = ? '
        'WHERE id = ? AND tenant_id = ?',
        ['completed', now, remark, actor, now,
         journey_task_id, task.get('tenant_id') or 1],
        TASK_TABLE)

    _emit(data_source, JOURNEY_TASK_COMPLETED, journey_task_id, {
        'journey_task_id': journey_task_id,
        'journey_id': task.get('journey_id'),
        'task_code': task.get('task_code'),
        'is_blocking': bool(task.get('is_blocking')),
    }, '%s:%s' % (journey_task_id, task.get('task_code')))

    return {'journey_task_id': journey_task_id, 'status': 'completed',
            'changed': True, 'journey_id': task.get('journey_id')}


def open_blocking_tasks(data_source, journey_id: int) -> List[Dict[str, Any]]:
    """返回旅程下未完成的阻断任务（SS17 唯一真源）。"""
    placeholders = ','.join('?' for _ in OPEN_TASK_STATUSES)
    rows = _tenant_scoped_query(
        data_source,
        'SELECT * FROM journey_tasks WHERE journey_id = ? AND is_blocking = 1 '
        'AND status IN (%s) ORDER BY due_date ASC, id ASC' % placeholders,
        [journey_id] + sorted(OPEN_TASK_STATUSES),
        TASK_TABLE)
    return rows


def complete_journey(
        data_source, journey_id: int, *,
        force: bool = False,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """完成旅程；离职旅程存在未完成阻断任务时拒绝（除非 ``force=True``）。"""
    journey = _load_journey(data_source, journey_id)
    if journey is None:
        raise JourneyError('journey_not_found', '旅程不存在: %s' % journey_id)
    if journey.get('status') == 'completed':
        return {'journey_id': journey_id, 'status': 'completed', 'changed': False}
    if journey.get('status') == 'cancelled':
        raise JourneyError('journey_cancelled', '已取消的旅程不能完成')

    blockers = open_blocking_tasks(data_source, journey_id)
    if blockers and not force:
        raise JourneyError(
            'blocking_tasks_open',
            '存在未完成的阻断任务: %s' % ','.join(
                str(b.get('task_code')) for b in blockers))

    now = _now()
    _tenant_scoped_execute(
        data_source,
        'UPDATE journeys SET status = ?, completed_at = ?, '
        'remark = COALESCE(?, remark), updated_by = ?, updated_at = ? '
        'WHERE id = ? AND tenant_id = ?',
        ['completed', now, remark, actor, now,
         journey_id, journey.get('tenant_id') or 1],
        JOURNEY_TABLE)

    _emit(data_source, JOURNEY_COMPLETED, journey_id, {
        'journey_id': journey_id,
        'journey_no': journey.get('journey_no'),
        'journey_type': journey.get('journey_type'),
        'process_instance_id': journey.get('process_instance_id'),
        'subject_party_id': journey.get('subject_party_id'),
        'forced': bool(force and blockers),
        'open_blocking_tasks': [b.get('id') for b in blockers] if force else [],
    }, '%s:%s' % (journey_id, 'forced' if force else 'normal'))

    return {'journey_id': journey_id, 'status': 'completed', 'changed': True}