# -*- coding: utf-8 -*-
"""[K2 2026-11-20] 平台级 Case 内核 — 事件 payload / 幂等键构造。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §7
单一事实:
- 事件名常量只在 `meta/core/event_names.py` 定义并登记 `ALL_EVENTS`；
  本模块只做 payload 组装与幂等键拼装，不重复定义字符串。
- 事件通过 `event_outbox.enqueue_event` 与业务写同事务落库（服务层负责）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from meta.core.event_names import (
    CASE_ACTION_APPROVED,
    CASE_ACTION_EXECUTED,
    CASE_ACTION_PROPOSED,
    CASE_CANCELLED,
    CASE_CLOSED,
    CASE_CSAT_INVITED,
    CASE_OPENED,
    CASE_OVERDUE,
    CASE_REOPENED,
    CASE_RESOLVED,
    CASE_STAGE_CHANGED,
)

CASE_EVENT_INVALID = 'CASE_EVENT_INVALID'

#: 内核可发布的 11 个 case.* 事件（与 event_names.ALL_EVENTS 同源）
CASE_EVENT_NAMES = frozenset({
    CASE_OPENED,
    CASE_STAGE_CHANGED,
    CASE_ACTION_PROPOSED,
    CASE_ACTION_APPROVED,
    CASE_ACTION_EXECUTED,
    CASE_RESOLVED,
    CASE_CLOSED,
    CASE_CANCELLED,
    CASE_REOPENED,
    CASE_OVERDUE,
    CASE_CSAT_INVITED,
})


class CaseEventError(Exception):
    """事件名 / 幂等键构造非法。"""

    def __init__(self, message: str):
        self.code = CASE_EVENT_INVALID
        super().__init__('{0}: {1}'.format(CASE_EVENT_INVALID, message))


def build_case_event_payload(event_name: str, **payload: Any) -> Dict[str, Any]:
    """校验事件名并返回 payload 副本（None 值保留，由消费者判定）。"""
    if event_name not in CASE_EVENT_NAMES:
        raise CaseEventError('未登记的 case 事件: {0!r}'.format(event_name))
    return dict(payload)


def case_event_dedupe_key(
    event_name: str,
    *,
    case_id: Any = None,
    action_id: Any = None,
    due_at: Any = None,
    action_due_at: Any = None,
) -> Optional[str]:
    """按 spec §7 生成 outbox 幂等键；未规定幂等键的事件返回 None。

    ```
    case.opened:          case.opened:{case_id}
    case.action_executed: case.action:{action_id}:executed
    case.overdue:         case.overdue:{case_id}:{due_at}[:action:{action_id}:{action_due_at}]
    ```
    """
    if event_name == CASE_OPENED:
        if case_id is None:
            raise CaseEventError('case.opened 缺少 case_id')
        return 'case.opened:{0}'.format(case_id)

    if event_name == CASE_ACTION_EXECUTED:
        if action_id is None:
            raise CaseEventError('case.action_executed 缺少 action_id')
        return 'case.action:{0}:executed'.format(action_id)

    if event_name == CASE_OVERDUE:
        if case_id is None or due_at is None:
            raise CaseEventError('case.overdue 缺少 case_id / due_at')
        key = 'case.overdue:{0}:{1}'.format(case_id, due_at)
        if action_id is not None:
            key += ':action:{0}:{1}'.format(
                action_id, action_due_at if action_due_at is not None else due_at)
        return key

    return None
