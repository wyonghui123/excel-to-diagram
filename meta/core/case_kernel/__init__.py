# -*- coding: utf-8 -*-
"""[K2 2026-11-20] 平台级 Case 内核（纯逻辑层）。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md
分层:
- `config`    : case_types 行 → CaseTypeConfig + lint L1–L12
- `lifecycle` : 状态 / 动作状态机、阶段推进、审批判定
- `events`    : case.* 事件 payload 与 outbox 幂等键
服务层（K4）负责 DB 读写、事务、事件投递；本包不依赖 DB。
"""

from meta.core.case_kernel.config import (  # noqa: F401
    CASE_TYPE_INVALID,
    CaseConfigError,
    CaseTypeConfig,
    DOMAIN_WHITELIST,
    RESERVED_VERIFICATION_ACTION,
    lint_config,
)
from meta.core.case_kernel.lifecycle import (  # noqa: F401
    ACTION_STATUSES,
    ACTION_TRANSITIONS,
    CASE_ACTION_STATE_INVALID,
    CASE_STAGE_INVALID,
    CASE_STAGE_REGRESS,
    CASE_STATUSES,
    CASE_TRANSITIONS,
    CASE_TRANSITION_INVALID,
    CaseLifecycleError,
    assert_action_transition,
    assert_stage,
    assert_transition,
    can_transition,
    can_transition_action,
    is_action_terminal,
    is_case_terminal,
    next_stage,
    requires_approval,
)
from meta.core.case_kernel.events import (  # noqa: F401
    CASE_EVENT_INVALID,
    CASE_EVENT_NAMES,
    CaseEventError,
    build_case_event_payload,
    case_event_dedupe_key,
)
from meta.core.case_kernel.executors import (  # noqa: F401
    CASE_ACTION_NOT_SUPPORTED,
    CASE_EXECUTOR_DUPLICATE,
    CASE_EXECUTOR_FAILED,
    CASE_EXECUTOR_INVALID,
    CaseActionContext,
    CaseActionDef,
    CaseActionExecutor,
    CaseExecutionError,
    CaseExecutionResult,
    clear_registry,
    get_case_action_def,
    get_case_executor,
    is_action_registered,
    register_builtin_executors,
    register_case_executor,
    registered_action_codes,
)

__all__ = [
    'CASE_TYPE_INVALID', 'CaseConfigError', 'CaseTypeConfig', 'DOMAIN_WHITELIST',
    'RESERVED_VERIFICATION_ACTION', 'lint_config',
    'ACTION_STATUSES', 'ACTION_TRANSITIONS', 'CASE_ACTION_STATE_INVALID',
    'CASE_STAGE_INVALID', 'CASE_STAGE_REGRESS', 'CASE_STATUSES',
    'CASE_TRANSITIONS', 'CASE_TRANSITION_INVALID', 'CaseLifecycleError',
    'assert_action_transition', 'assert_stage', 'assert_transition',
    'can_transition', 'can_transition_action', 'is_action_terminal',
    'is_case_terminal', 'next_stage', 'requires_approval',
    'CASE_EVENT_INVALID', 'CASE_EVENT_NAMES', 'CaseEventError',
    'build_case_event_payload', 'case_event_dedupe_key',
    'CASE_ACTION_NOT_SUPPORTED', 'CASE_EXECUTOR_DUPLICATE', 'CASE_EXECUTOR_FAILED',
    'CASE_EXECUTOR_INVALID', 'CaseActionContext', 'CaseActionDef',
    'CaseActionExecutor', 'CaseExecutionError', 'CaseExecutionResult',
    'clear_registry', 'get_case_action_def', 'get_case_executor',
    'is_action_registered', 'register_builtin_executors',
    'register_case_executor', 'registered_action_codes',
]
