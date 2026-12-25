# -*- coding: utf-8 -*-
"""业务流程实例状态机（HCM P1-2）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.5 process_instance、§5.6 状态机、§14 SS16（state 唯一真源）、C8。

口径:
  · **唯一真源**：流程状态只写 ``process_instances.state``，不建第二份状态表（SS16）。
  · **四态扩展**：在既有状态之外新增 ``approved_waiting / processing / failed /
    reactivated``；流转关系严格按 §5.6 图示：
        draft → in_progress → pending_approval → approved → approved_waiting
              → processing → completed
        pending_approval → rejected；approved → withdrawn；
        approved_waiting → failed；processing → corrected / reversed；
        failed → reactivated → processing
  · **前置校验**：进入 ``approved_waiting`` 必须有 ``effective_date``；
    进入 ``failed`` 必须记录 ``failed_step``（可重试标记 ``is_retryable`` 一并落库）。
  · **幂等**：目标态等于当前态时直接返回 ``changed=False``（重复命令不重复发事件）。
  · **并发**：UPDATE 条件带 ``state`` 做比较并交换（表无 version 列），
    命中 0 行说明状态已被其他写方推进，抛 ``ProcessStateError('state_conflict')``。
  · **状态变更只写事件**（C8）：``process_instance.state_changed`` 由 outbox 发出，
    不跨域双写；调用方负责提交事务。
"""
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.event_names import (
    PROCESS_INSTANCE_CREATED,
    PROCESS_INSTANCE_STATE_CHANGED,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.state_machine_loader import get_state_machine
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)
from meta.core.coercion import now_iso

TABLE = 'process_instances'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'process_instance'

#: §5.6 状态全集
from meta.generated.state_codes import states_of as _states_of
STATES = frozenset(_states_of('process_instance'))

#: 终态：不再向外流转
TERMINAL_STATES = frozenset({'completed', 'rejected', 'withdrawn', 'corrected', 'reversed'})

#: §5.6 允许的流转唯一真源 = meta/schemas/process_instance.yaml（rules: state_transition）
def _allowed_transitions() -> Dict[str, frozenset]:
    machine = get_state_machine('process_instance', 'state')
    if machine is None:
        return {}
    mapping: Dict[str, set] = {}
    for rule in machine.rules:
        target = str(getattr(rule, 'to_state', '') or '')
        for source in getattr(rule, 'from_states', ()) or ():
            mapping.setdefault(str(source), set()).add(target)
    return {source: frozenset(targets) for source, targets in mapping.items()}

#: 合法流程类型（与 process_instance.process_type 码表一致）
PROCESS_TYPES = frozenset({
    'onboarding', 'offboarding', 'transfer', 'mobility',
    'external_onboarding', 'external_offboarding', 'other',
})


class ProcessStateError(ValueError):
    """流程状态机校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _load(ds, process_instance_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM process_instances WHERE id = ?',
        [process_instance_id], TABLE)
    return rows[0] if rows else None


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
        transaction_id='%s:%s:%s' % (event_name, entity_id, fingerprint),
        dedupe_key=build_dedupe_key(
            event_name, EVENT_ENTITY, entity_id, fingerprint),
    )


def create_process_instance(
        data_source, *, process_type: str, title: str,
        process_no: Optional[str] = None,
        subject_party_id: Optional[int] = None,
        state: str = 'draft',
        effective_date: Optional[str] = None,
        remark: Optional[str] = None,
        tenant_id: Optional[int] = None,
        created_by: str = 'system') -> Dict[str, Any]:
    """创建业务流程实例（默认 draft）。

    ``process_no`` 未提供时按 ``PI-<类型>-<时间戳>`` 生成，调用方可传入业务编号覆盖。
    返回 ``{'id', 'process_no', 'state'}``。
    """
    if process_type not in PROCESS_TYPES:
        raise ProcessStateError('invalid_process_type',
                                '未知的流程类型: %s' % process_type)
    if state not in STATES:
        raise ProcessStateError('invalid_state', '未知的流程状态: %s' % state)
    if state == 'approved_waiting' and not effective_date:
        raise ProcessStateError('effective_date_required',
                                '进入 approved_waiting 必须提供生效日期')
    tenant = tenant_id or current_tenant_id()
    no = process_no or 'PI-%s-%s' % (
        process_type, datetime.now().strftime('%Y%m%d%H%M%S%f')[:20])
    now = now_iso()

    cursor = _tenant_scoped_execute(
        data_source,
        'INSERT INTO process_instances (tenant_id, process_no, process_type, '
        'title, subject_party_id, state, effective_date, state_changed_at, '
        'remark, created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant, no, process_type, title, subject_party_id, state,
         effective_date, now, remark, created_by, now, now],
        TABLE)
    new_id = cursor.lastrowid

    _emit(data_source, PROCESS_INSTANCE_CREATED, new_id, {
        'process_instance_id': new_id,
        'process_no': no,
        'process_type': process_type,
        'state': state,
        'subject_party_id': subject_party_id,
        'effective_date': effective_date,
    }, '%s:%s' % (state, no))
    return {'id': new_id, 'process_no': no, 'state': state}


def transition_state(
        data_source, process_instance_id: int, target_state: str, *,
        failed_step: Optional[str] = None,
        is_retryable: Optional[bool] = None,
        effective_date: Optional[str] = None,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """按 §5.6 白名单推进流程状态（幂等 + 比较交换）。

    Returns:
        ``{'process_instance_id', 'from_state', 'to_state', 'changed'}``；
        重复提交同一目标态时 ``changed=False``。
    """
    if target_state not in STATES:
        raise ProcessStateError('invalid_state', '未知的流程状态: %s' % target_state)

    instance = _load(data_source, process_instance_id)
    if instance is None:
        raise ProcessStateError('not_found', '流程实例不存在: %s' % process_instance_id)

    current = instance.get('state')
    if current == target_state:
        return {
            'process_instance_id': process_instance_id,
            'from_state': current,
            'to_state': target_state,
            'changed': False,
        }

    allowed = _allowed_transitions().get(current)
    if not allowed or target_state not in allowed:
        raise ProcessStateError(
            'invalid_transition', '不允许的状态流转: %s → %s' % (current, target_state))

    if target_state == 'approved_waiting' and not (
            effective_date or instance.get('effective_date')):
        raise ProcessStateError('effective_date_required',
                                '进入 approved_waiting 必须提供生效日期')
    if target_state == 'failed' and not failed_step:
        raise ProcessStateError('failed_step_required',
                                '进入 failed 必须记录失败步骤')

    # [PTOM J4] 流程终态落库前先过旅程阻断闸门（enforce 下存在未完成阻断清单项则拒绝）
    from meta.services.journey_bridge import (
        on_process_state, preflight_process_state)
    preflight_process_state(data_source, process_instance_id, target_state)

    now = now_iso()
    completed_at = now if target_state == 'completed' else None
    values = [target_state, now, remark, actor, now]
    sql = ('UPDATE process_instances SET state = ?, state_changed_at = ?, '
           'remark = COALESCE(?, remark), updated_by = ?, updated_at = ?')
    if effective_date:
        sql += ', effective_date = ?'
        values.append(effective_date)
    if target_state == 'failed':
        sql += ', failed_step = ?, is_retryable = ?'
        values.extend([failed_step, bool(is_retryable)])
    if completed_at:
        sql += ', completed_at = ?'
        values.append(completed_at)
    sql += ' WHERE id = ? AND state = ? AND tenant_id = ?'
    values.extend([process_instance_id, current, instance.get('tenant_id') or 1])

    cursor = _tenant_scoped_execute(data_source, sql, values, TABLE)
    if getattr(cursor, 'rowcount', 1) == 0:
        raise ProcessStateError('state_conflict',
                                '流程状态已被其他操作推进: %s → %s' % (current, target_state))

    _emit(data_source, PROCESS_INSTANCE_STATE_CHANGED, process_instance_id, {
        'process_instance_id': process_instance_id,
        'process_no': instance.get('process_no'),
        'process_type': instance.get('process_type'),
        'from_state': current,
        'to_state': target_state,
        'failed_step': failed_step,
        'is_retryable': bool(is_retryable),
        'effective_date': effective_date or instance.get('effective_date'),
    }, '%s:%s:%s' % (current, target_state, instance.get('process_no') or ''))

    # [PTOM J4] 流程终态 → 旅程状态统一经 journey_bridge 同步（幂等，映射见 journey_bridge.yaml）
    on_process_state(data_source, {
        'process_instance_id': process_instance_id,
        'process_no': instance.get('process_no'),
        'from_state': current,
        'to_state': target_state,
    }, actor='system:process_instance_service')

    return {
        'process_instance_id': process_instance_id,
        'from_state': current,
        'to_state': target_state,
        'changed': True,
    }