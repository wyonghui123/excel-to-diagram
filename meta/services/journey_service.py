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
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from meta.core.event_names import (
    JOURNEY_COMPLETED,
    JOURNEY_CREATED,
    JOURNEY_TASK_COMPLETED,
)
from meta.core.journey_template import (
    JOURNEY_EMPTY_TYPES,
    journey_types,
    load_template,
    task_code_label,
    task_code_labels,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import _tenant_scoped_query
from meta.core.coercion import now_iso

# [PTOM J0 2026-12-25] 状态迁移走声明真源：find_transition 校验边 + guard 执行声明守卫 +
# apply_state 统一 CAS（不再手写 UPDATE ... status）。
from meta.core.guard_registry import GuardContext, resolve as resolve_guards
from meta.core.state_action import apply_state
from meta.core.transition_engine import find_transition
from meta.core.transition_service import TransitionConflict

JOURNEY_TABLE = 'journeys'
TASK_TABLE = 'journey_tasks'
PROCESS_TABLE = 'process_instances'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'journey'

#: 旅程类型/清单项码表唯一真源 = meta/schemas/journey.yaml / journey_task.yaml
#: （经 meta.core.journey_template 读取；不再在服务层维护常量）


#: 未完成任务状态：命中即视为「任务尚未闭环」
OPEN_TASK_STATUSES = frozenset({'pending', 'in_progress', 'blocked'})

#: 越权强制完成旅程（force=True）所需权限码；内部系统调用须用 ``actor='system:<service>'``
FORCE_PERMISSION = 'journey:force_complete'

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


def journeys_for_process(
        data_source, process_instance_id: int) -> List[Dict[str, Any]]:
    """流程实例挂载的全部旅程（按 id 升序）。"""
    return _tenant_scoped_query(
        data_source,
        'SELECT * FROM journeys WHERE process_instance_id = ? ORDER BY id ASC',
        [process_instance_id], JOURNEY_TABLE)


def _assert_force_permission(
        actor: str, actor_permissions: Optional[Iterable[str]]) -> None:
    """force=True 权限校验：内部系统调用（system:<service>）豁免，其余须显式权限码。"""
    if actor and str(actor).startswith('system:'):
        return
    perms = set(actor_permissions or ())
    if FORCE_PERMISSION in perms or '*' in perms:
        return
    raise JourneyError(
        'permission_denied', '越权强制完成旅程需要权限: %s' % FORCE_PERMISSION)


def _write_force_audit(data_source, journey: Dict[str, Any], *,
                       actor: str, remark: Optional[str],
                       blockers: List[Dict[str, Any]]) -> None:
    """force 强制完成必须落 audit_logs（写入失败即拒绝，不允许静默放行）。"""
    from meta.core.audit_service import write_business_audit

    ok = write_business_audit(
        data_source, 'journey', journey.get('id'), 'force_complete',
        user_id=actor,
        extra={
            'audit_object_key': journey.get('journey_no'),
            'remark': remark,
            'forced': True,
            'open_blocking_tasks': [b.get('id') for b in blockers],
            'open_blocking_task_codes': [b.get('task_code') for b in blockers],
        })
    if not ok:
        raise JourneyError('audit_failed', '强制完成旅程审计写入失败')


def _transition(object_type: str, from_state: Any, action: str, target: str):
    """校验声明中 (from, action) → target 的迁移边存在（单一真源 = YAML transitions）。"""
    transition = find_transition(object_type, from_state, action)
    if transition is None or transition.to_state != target:
        raise JourneyError(
            'invalid_transition',
            '非法状态转换: %s.%s --%s--> %s' % (
                object_type, from_state, action, target))
    return transition


def _run_guards(data_source, object_type: str, transition, action: str,
                row_id: Any, record: Optional[Dict[str, Any]] = None) -> None:
    """执行 transitions 声明的守卫（守卫实现在 meta.core.journey_guards 等处注册）。"""
    names = list(getattr(transition, 'guards', None) or ())
    if not names:
        return
    ctx = GuardContext(object_id=object_type, action=action, params={},
                       old_data=dict(record or {}), data_source=data_source,
                       row_id=row_id)
    for guard in resolve_guards(names):
        result = guard(ctx)
        if not result.ok:
            raise JourneyError(result.rule or 'guard_failed', result.message)


def _transition_error(exc: TransitionConflict) -> JourneyError:
    return JourneyError(getattr(exc, 'code', '') or 'invalid_transition', str(exc))


def _insert_task(ds, tenant_id: int, journey_id: int,
                 task: Dict[str, Any], created_by: str) -> int:
    now = now_iso()
    # INSERT 列已显式含 tenant_id：不再经 apply_tenant_scope（该工具只追加 WHERE 谓词）
    cursor = ds.execute(
        'INSERT INTO journey_tasks (tenant_id, journey_id, task_code, '
        'task_name, assignee_role, due_date, status, is_blocking, remark, '
        'created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant_id, journey_id, task['task_code'], task['task_name'],
         task['assignee_role'], task['due_date'],
         task.get('status') or 'pending',
         1 if task.get('is_blocking') else 0, task.get('remark'),
         created_by, now, now])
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
        tasks: 显式任务列表（每项需含 ``task_code / assignee_role / due_date``，
            ``task_name`` 缺省取 journey_task_code 码表 label，可选 ``is_blocking``）；
            ``None`` 时按 ``journey_type`` 经 ``load_template`` 生成清单
            （无模板且不在 ``JOURNEY_EMPTY_TYPES`` 抛 ``template_missing``）。
        status: ``draft``（默认）或 ``in_progress``。

    Returns:
        ``{'journey_id', 'journey_no', 'status', 'task_ids'}``。
    """
    if journey_type not in journey_types():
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
    now = now_iso()

    task_specs: List[Dict[str, Any]] = []
    if tasks is None:
        templates = load_template(data_source, journey_type)
        if not templates and journey_type not in JOURNEY_EMPTY_TYPES:
            raise JourneyError('template_missing',
                               '旅程类型缺少清单模板: %s' % journey_type)
        base_day = date.fromisoformat(now[:10])
        for item in templates:
            task_specs.append({
                'task_code': item['task_code'],
                'task_name': item.get('task_name') or task_code_label(
                    item['task_code']),
                'assignee_role': item.get('assignee_role') or '',
                'due_date': (base_day + timedelta(
                    days=int(item.get('due_days') or 0))).isoformat(),
                'is_blocking': bool(item.get('is_blocking')),
            })
    else:
        task_specs = [dict(task) for task in tasks]

    allowed_codes = task_code_labels()
    for task in task_specs:
        code = task.get('task_code')
        if not code or str(code) not in allowed_codes:
            raise JourneyError(
                'invalid_task_code', '旅程任务编码不在 journey_task_code 码表: %s' % code)
        if not task.get('task_name'):
            task['task_name'] = task_code_label(code)
        for required in ('task_code', 'task_name', 'assignee_role', 'due_date'):
            if not task.get(required):
                raise JourneyError('invalid_task', '旅程任务缺少字段: %s' % required)

    # INSERT 列已显式含 tenant_id：不再经 apply_tenant_scope（该工具只追加 WHERE 谓词）
    cursor = data_source.execute(
        'INSERT INTO journeys (tenant_id, journey_no, process_instance_id, '
        'journey_type, subject_party_id, owner_party_id, status, due_date, '
        'remark, created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant, no, process_instance_id, journey_type, subject_party_id,
         owner_party_id, status, due_date, remark, created_by, now, now])
    journey_id = cursor.lastrowid

    task_ids: List[int] = []
    for task in task_specs:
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

    # [PTOM J0] 边校验 + 声明守卫（journey_active）→ apply_state 统一 CAS 落库
    transition = _transition('journey_task', task.get('status'), 'complete',
                             'completed')
    _run_guards(data_source, 'journey_task', transition, 'complete',
                journey_task_id, task)
    now = now_iso()
    extra: Dict[str, Any] = {'completed_at': now, 'updated_by': actor}
    if remark is not None:
        extra['remark'] = remark
    apply_state(data_source, 'journey_task', TASK_TABLE, 'complete',
                journey_task_id, extra_fields=extra, record=task,
                error_factory=_transition_error)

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
        actor: str = 'system',
        actor_permissions: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """完成旅程；存在未完成阻断任务时拒绝（除非 ``force=True``）。

    ``force=True`` 必须校验权限码（``FORCE_PERMISSION``，内部 ``system:<service>``
    调用除外）并写 audit_logs；outbox 事件 payload 记录 ``forced`` 与
    ``open_blocking_tasks``（PTOM J4）。
    """
    journey = _load_journey(data_source, journey_id)
    if journey is None:
        raise JourneyError('journey_not_found', '旅程不存在: %s' % journey_id)
    if journey.get('status') == 'completed':
        return {'journey_id': journey_id, 'status': 'completed', 'changed': False}
    if journey.get('status') == 'cancelled':
        raise JourneyError('journey_cancelled', '已取消的旅程不能完成')
    if force:
        _assert_force_permission(actor, actor_permissions)

    # [PTOM J0] 边校验 + 声明守卫（blocking_tasks_clear）→ apply_state 统一 CAS 落库
    action = 'force_complete' if force else 'complete'
    transition = _transition('journey', journey.get('status'), action,
                             'completed')
    blockers = open_blocking_tasks(data_source, journey_id)
    _run_guards(data_source, 'journey', transition, action, journey_id, journey)
    if force:
        _write_force_audit(data_source, journey, actor=actor, remark=remark,
                           blockers=blockers)
    now = now_iso()
    extra: Dict[str, Any] = {'completed_at': now, 'updated_by': actor}
    if remark is not None:
        extra['remark'] = remark
    apply_state(data_source, 'journey', JOURNEY_TABLE, action, journey_id,
                extra_fields=extra, record=journey,
                error_factory=_transition_error)

    _emit(data_source, JOURNEY_COMPLETED, journey_id, {
        'journey_id': journey_id,
        'journey_no': journey.get('journey_no'),
        'journey_type': journey.get('journey_type'),
        'process_instance_id': journey.get('process_instance_id'),
        'subject_party_id': journey.get('subject_party_id'),
        'forced': bool(force and blockers),
        'forced_by': actor if force else None,
        'remark': remark,
        'open_blocking_tasks': [b.get('id') for b in blockers] if force else [],
    }, '%s:%s' % (journey_id, 'forced' if force else 'normal'))

    return {'journey_id': journey_id, 'status': 'completed', 'changed': True}


def cancel_journey(
        data_source, journey_id: int, *,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """取消旅程并一并取消未完成清单项（幂等；不触发 ``journey.completed``）。"""
    journey = _load_journey(data_source, journey_id)
    if journey is None:
        raise JourneyError('journey_not_found', '旅程不存在: %s' % journey_id)
    if journey.get('status') == 'cancelled':
        return {'journey_id': journey_id, 'status': 'cancelled',
                'changed': False, 'cancelled_task_ids': []}
    if journey.get('status') == 'completed':
        raise JourneyError('journey_completed', '已完成的旅程不能取消')

    transition = _transition('journey', journey.get('status'), 'cancel',
                             'cancelled')
    _run_guards(data_source, 'journey', transition, 'cancel', journey_id, journey)
    extra: Dict[str, Any] = {'updated_by': actor}
    if remark is not None:
        extra['remark'] = remark
    apply_state(data_source, 'journey', JOURNEY_TABLE, 'cancel', journey_id,
                extra_fields=extra, record=journey,
                error_factory=_transition_error)

    cancelled_task_ids: List[int] = []
    tasks = _tenant_scoped_query(
        data_source,
        'SELECT * FROM journey_tasks WHERE journey_id = ? ORDER BY id ASC',
        [journey_id], TASK_TABLE)
    for task in tasks:
        task_id = int(task['id'])
        if task.get('status') not in OPEN_TASK_STATUSES:
            continue
        _transition('journey_task', task.get('status'), 'cancel', 'cancelled')
        apply_state(data_source, 'journey_task', TASK_TABLE, 'cancel', task_id,
                    extra_fields={'updated_by': actor}, record=task,
                    error_factory=_transition_error)
        cancelled_task_ids.append(task_id)

    return {'journey_id': journey_id, 'status': 'cancelled', 'changed': True,
            'cancelled_task_ids': cancelled_task_ids}