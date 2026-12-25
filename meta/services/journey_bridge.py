# -*- coding: utf-8 -*-
"""流程实例终态 → 旅程状态同步桥（PTOM J4，2026-12-25）。

依据: docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md
      §14.1.3 J4（进程状态→旅程状态映射 / 离场阻断 gate）、§15.4.5、§16.3.3。

口径:
  · **唯一入口**：``on_process_state(ds, event)``（``preflight_process_state`` 在
    流程终态落库前做阻断校验）；lifecycle / 其它服务不再各自 if-else 写旅程状态。
    由 ``process_instance_service.transition_state`` 在状态推进前后统一调用，
    不新增 outbox 引擎消费者（outbox 仍只负责发事件）。
  · **声明式映射**：终态→动作与闸门模式来自 ``meta/config/journey_bridge.yaml``：
        completed → complete（journey.completed）
        rejected/withdrawn/cancelled/corrected/reversed → cancel（不触发 completed）
  · **阻断闸门**（journey_blocking_gate ∈ {enforce, warn}，默认 enforce，支持租户灰度）:
        enforce → 存在未完成阻断清单项抛 ``JourneyError('blocking_tasks_open')``；
        warn    → 记 warning 日志，经 ``system:journey_bridge`` 强制完成
                  （写 audit_logs + outbox ``forced=true``）。
  · **幂等**：重复事件（旅程已完成/已取消）返回 ``changed=False``，不重复发事件。
"""
import json
import logging
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import yaml

from meta.core.event_names import PROCESS_INSTANCE_STATE_CHANGED
from meta.services import journey_service
from meta.services.journey_service import JourneyError

logger = logging.getLogger(__name__)

CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / 'meta' / 'config' / 'journey_bridge.yaml')

ALLOWED_GATE_MODES = frozenset({'enforce', 'warn'})
SUPPORTED_ACTIONS = frozenset({'complete', 'cancel'})

SYSTEM_ACTOR = 'system:journey_bridge'


def load_config() -> Dict[str, Any]:
    """读取声明式映射/闸门配置（每次读取，便于灰度切换与测试）。"""
    data = yaml.safe_load(CONFIG_PATH.read_text(encoding='utf-8')) or {}
    return data if isinstance(data, dict) else {}


def action_for_process_state(
        process_state: Any, config: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """流程状态 → 旅程动作（``complete`` / ``cancel`` / ``None``）。"""
    mapping = (config or load_config()).get('process_state_actions') or {}
    action = mapping.get(process_state)
    if not action:
        return None
    action = str(action)
    if action not in SUPPORTED_ACTIONS:
        raise JourneyError(
            'invalid_bridge_action', '流程状态映射动作非法: %s → %s' % (
                process_state, action))
    return action


def resolve_gate_mode(
        tenant_id: Any = None,
        config: Optional[Dict[str, Any]] = None,
        override: Optional[str] = None) -> str:
    """解析阻断闸门模式（参数覆盖 > 租户灰度 > 默认值）。"""
    if override is not None:
        mode = str(override)
    else:
        gate = (config or load_config()).get('blocking_gate') or {}
        mode = str(gate.get('default') or 'enforce')
        tenants = gate.get('tenants') or {}
        if tenant_id is not None:
            if str(tenant_id) in tenants:
                mode = str(tenants[str(tenant_id)])
            elif tenant_id in tenants:
                mode = str(tenants[tenant_id])
    if mode not in ALLOWED_GATE_MODES:
        raise JourneyError(
            'invalid_blocking_gate', 'journey_blocking_gate 配置非法: %s' % mode)
    return mode


def _event_payload(event: Any) -> Dict[str, Any]:
    """兼容三种入参：事件 payload dict / outbox 行（entity_id+payload）/ JSON 串。"""
    if event is None:
        return {}
    if isinstance(event, str):
        try:
            data = json.loads(event)
        except ValueError:
            raise JourneyError('invalid_bridge_event', '无法解析流程事件: %s' % event)
        return data if isinstance(data, dict) else {}
    if not isinstance(event, dict):
        raise JourneyError('invalid_bridge_event', '流程事件类型非法: %s' % type(event))
    if 'payload' in event and 'to_state' not in event:
        raw = event.get('payload')
        if isinstance(raw, str):
            raw = json.loads(raw or '{}')
        payload = dict(raw or {}) if isinstance(raw, dict) else {}
        if event.get('entity_id') is not None:
            payload.setdefault('process_instance_id', event.get('entity_id'))
        return payload
    return dict(event)


def _open_journeys(data_source, process_instance_id: int):
    return [
        j for j in journey_service.journeys_for_process(
            data_source, process_instance_id)
        if j.get('status') not in ('completed', 'cancelled')
    ]


def preflight_process_state(
        data_source, process_instance_id: int, target_state: str, *,
        gate_mode: Optional[str] = None) -> None:
    """流程进入终态前校验：enforce 模式下存在未完成阻断清单项则拒绝。

    须在 ``process_instance`` 状态 UPDATE 之前调用，保证拒绝时流程状态不变。
    """
    action = action_for_process_state(target_state)
    if action != 'complete':
        return
    journeys = _open_journeys(data_source, process_instance_id)
    if not journeys:
        return
    tenant_id = journeys[0].get('tenant_id')
    mode = resolve_gate_mode(tenant_id, override=gate_mode)
    if mode != 'enforce':
        return
    blocked = []
    for journey in journeys:
        blockers = journey_service.open_blocking_tasks(
            data_source, int(journey['id']))
        if blockers:
            blocked.append((journey['id'], blockers))
    if blocked:
        detail = '; '.join(
            'journey=%s 未完成阻断任务=%s' % (
                jid, ','.join(str(b.get('task_code')) for b in blockers))
            for jid, blockers in blocked)
        raise JourneyError('blocking_tasks_open', '流程结束被阻断：%s' % detail)


def on_process_state(
        data_source, event: Any, *,
        actor: str = SYSTEM_ACTOR,
        actor_permissions: Optional[Iterable[str]] = None,
        force: bool = False,
        remark: Optional[str] = None,
        gate_mode: Optional[str] = None) -> Dict[str, Any]:
    """流程状态事件入口：按声明式映射同步挂载旅程状态（幂等）。

    Args:
        event: 流程事件 payload（需含 ``process_instance_id`` 与 ``to_state``），
            也接受 outbox 行（``entity_id`` + ``payload``）。
        force: 显式越权完成（需权限码；内部 ``system:<service>`` 调用除外）。
        gate_mode: 测试/调用方覆盖闸门模式；缺省读配置。
    """
    payload = _event_payload(event)
    process_instance_id = payload.get('process_instance_id')
    to_state = payload.get('to_state') or payload.get('state')
    result: Dict[str, Any] = {
        'process_instance_id': process_instance_id,
        'to_state': to_state,
        'action': None,
        'results': [],
    }
    if process_instance_id is None or not to_state:
        return result
    action = action_for_process_state(to_state)
    if action is None:
        return result
    result['action'] = action

    for journey in journey_service.journeys_for_process(
            data_source, int(process_instance_id)):
        journey_id = int(journey['id'])
        if action == 'cancel':
            result['results'].append(journey_service.cancel_journey(
                data_source, journey_id, remark=remark, actor=actor))
            continue

        # action == 'complete'
        mode = resolve_gate_mode(journey.get('tenant_id'), override=gate_mode)
        already_closed = journey.get('status') in ('completed', 'cancelled')
        if not force and mode == 'warn' and not already_closed:
            blockers = journey_service.open_blocking_tasks(
                data_source, journey_id)
            if blockers:
                codes = [str(b.get('task_code')) for b in blockers]
                logger.warning(
                    '[journey_bridge] journey_blocking_gate=warn: '
                    'journey=%s 放行未完成阻断项 %s', journey_id, codes)
                result['results'].append(journey_service.complete_journey(
                    data_source, journey_id, force=True,
                    remark=remark or (
                        'journey_blocking_gate=warn: 放行未完成阻断项 %s'
                        % ','.join(codes)),
                    actor=SYSTEM_ACTOR))
                continue
        result['results'].append(journey_service.complete_journey(
            data_source, journey_id, force=force, remark=remark, actor=actor,
            actor_permissions=actor_permissions))
    return result


def handle_outbox_event(
        data_source, event_name: str, event: Any, **kwargs) -> Optional[Dict[str, Any]]:
    """outbox 事件手动/消费者分发入口（仅响应流程状态变更事件）。"""
    if event_name != PROCESS_INSTANCE_STATE_CHANGED:
        return None
    return on_process_state(data_source, event, **kwargs)
