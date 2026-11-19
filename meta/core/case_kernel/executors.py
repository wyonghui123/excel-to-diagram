# -*- coding: utf-8 -*-
"""[K3 2026-11-20] 平台级 Case 内核 — 执行器注册表与内置执行器。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §6.1 / §6.2
分层纪律:
- 注册表只保存「动作元数据 + 执行器」；`case_types.allowed_action_codes`
  只引用 `code`，动作定义不落库。
- 执行器**不得**改 cases / case_lines / case_actions 状态，状态由服务独占。
- fail-closed：未注册动作 → 查找返回 None，由服务抛 `CASE_ACTION_NOT_SUPPORTED`。
- 执行器按 `action.id` 幂等（外部重复返回既有单据，不新建）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Protocol, Tuple

# ─────────────────────────────────────────────────────────────────────────────
# 错误码
# ─────────────────────────────────────────────────────────────────────────────

CASE_EXECUTOR_DUPLICATE = 'CASE_EXECUTOR_DUPLICATE'
CASE_EXECUTOR_INVALID = 'CASE_EXECUTOR_INVALID'
CASE_EXECUTOR_FAILED = 'CASE_EXECUTOR_FAILED'
CASE_ACTION_NOT_SUPPORTED = 'CASE_ACTION_NOT_SUPPORTED'

#: 内置 credit_only 校验失败（要求 external_ref）
CASE_EXTERNAL_REF_REQUIRED = 'CASE_EXTERNAL_REF_REQUIRED'

WILDCARD_CASE_TYPE = '*'

EXECUTION_STATUS_EXECUTED = 'executed'
EXECUTION_STATUS_PENDING = 'pending'


class CaseExecutionError(Exception):
    """执行器校验 / 执行失败（携带业务错误码，服务据此置 failed）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


# ─────────────────────────────────────────────────────────────────────────────
# 契约数据类
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class CaseActionContext:
    """执行上下文：`data_source` 与业务写同一事务，执行器不得 commit。"""

    data_source: Any
    case: Mapping[str, Any]
    action: Mapping[str, Any]
    line: Optional[Mapping[str, Any]] = None
    case_type: Any = None
    actor: str = ''


@dataclass(frozen=True)
class CaseExecutionResult:
    """执行结果：`pending` 表示异步执行中，由服务置 executing 等回调。"""

    status: str = EXECUTION_STATUS_EXECUTED
    external_ref: str = ''
    result: Dict[str, Any] = field(default_factory=dict)
    side_effects: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CaseActionDef:
    """动作元数据（唯一事实；`case_actions` 只存提出时快照）。"""

    code: str
    name: str
    action_group: str
    qty_mode: str
    executor_key: str


class CaseActionExecutor(Protocol):
    """领域执行器协议（鸭子类型；不强制继承）。"""

    action_code: str

    def validate(self, ctx: CaseActionContext) -> None: ...

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult: ...


# ─────────────────────────────────────────────────────────────────────────────
# 注册表
# ─────────────────────────────────────────────────────────────────────────────

#: {case_type_code: {action_code: (CaseActionDef, executor)}}；'*' 为通配
_REGISTRY: Dict[str, Dict[str, Tuple[CaseActionDef, CaseActionExecutor]]] = {}


def register_case_executor(executor: CaseActionExecutor,
                           definition: CaseActionDef,
                           case_type_code: str = WILDCARD_CASE_TYPE) -> None:
    """注册动作执行器。

    - `definition.code` 必须等于 `executor.action_code`，否则 `CASE_EXECUTOR_INVALID`；
    - 同一 `(case_type_code, action_code)` 重复注册抛 `CASE_EXECUTOR_DUPLICATE`。
    """
    if executor is None or definition is None:
        raise CaseExecutionError(
            CASE_EXECUTOR_INVALID, 'executor / definition 不能为空')
    executor_code = str(getattr(executor, 'action_code', '') or '')
    if not executor_code or executor_code != definition.code:
        raise CaseExecutionError(
            CASE_EXECUTOR_INVALID,
            'definition.code={0!r} 与 executor.action_code={1!r} 不一致'.format(
                definition.code, executor_code))
    if not definition.code or not definition.executor_key \
            or not definition.action_group or not definition.qty_mode:
        raise CaseExecutionError(
            CASE_EXECUTOR_INVALID,
            '动作定义字段不完整: {0!r}'.format(definition))

    bucket = _REGISTRY.setdefault(str(case_type_code), {})
    if definition.code in bucket:
        raise CaseExecutionError(
            CASE_EXECUTOR_DUPLICATE,
            '动作 {0!r} 已在类型 {1!r} 注册'.format(
                definition.code, case_type_code))
    bucket[definition.code] = (definition, executor)


def _lookup(case_type_code: str, action_code: str):
    exact = _REGISTRY.get(str(case_type_code or ''), {})
    if action_code in exact:
        return exact[action_code]
    return _REGISTRY.get(WILDCARD_CASE_TYPE, {}).get(action_code)


def get_case_action_def(case_type_code: str,
                        action_code: str) -> Optional[CaseActionDef]:
    """按类型取动作定义（精确类型优先于 `*`）；未注册返回 None。"""
    hit = _lookup(case_type_code, action_code)
    return hit[0] if hit else None


def get_case_executor(case_type_code: str,
                      action_code: str) -> Optional[CaseActionExecutor]:
    """按类型取执行器（精确类型优先于 `*`）；未注册返回 None。"""
    hit = _lookup(case_type_code, action_code)
    return hit[1] if hit else None


def is_action_registered(action_code: str) -> bool:
    """任意类型下是否已注册该动作码（供类型配置 lint L12）。"""
    if not action_code:
        return False
    for bucket in _REGISTRY.values():
        if action_code in bucket:
            return True
    return False


def registered_action_codes(case_type_code: Optional[str] = None) -> Tuple[str, ...]:
    """已注册动作码（给定类型时合并 `*`），供测试 / 诊断。"""
    if case_type_code is None:
        return tuple(sorted({code for bucket in _REGISTRY.values()
                             for code in bucket}))
    merged = dict(_REGISTRY.get(WILDCARD_CASE_TYPE, {}))
    merged.update(_REGISTRY.get(str(case_type_code), {}))
    return tuple(sorted(merged))


def clear_registry() -> None:
    """清空注册表并复位内置注册标记（仅测试用；生产代码不得调用）。"""
    global _builtins_registered
    _REGISTRY.clear()
    _builtins_registered = False


# ─────────────────────────────────────────────────────────────────────────────
# 内置执行器（spec §6.2）
# ─────────────────────────────────────────────────────────────────────────────

class _AcceptExecutor:
    action_code = 'accept'

    def validate(self, ctx: CaseActionContext) -> None:
        return None

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            result={'accepted': True},
            side_effects=(),
        )


class _CreditOnlyExecutor:
    """仅贷项：只写 `case_links(relation='finance_document')`，不动库存。"""

    action_code = 'credit_only'

    def validate(self, ctx: CaseActionContext) -> None:
        if not str(ctx.action.get('external_ref') or '').strip():
            raise CaseExecutionError(
                CASE_EXTERNAL_REF_REQUIRED, 'credit_only 需要 external_ref')
        if ctx.data_source is None:
            raise CaseExecutionError(
                CASE_EXECUTOR_FAILED, 'credit_only 缺少 data_source（需同事务写链接）')

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        external_ref = str(ctx.action.get('external_ref') or '').strip()
        case_id = ctx.action.get('case_id') or ctx.case.get('id')
        ctx.data_source.execute(
            "INSERT OR IGNORE INTO case_links "
            "(case_id, relation, object_type, object_id, remark) "
            "VALUES (?, 'finance_document', 'finance_document', ?, ?)",
            [case_id, external_ref,
             'case_action:{0}'.format(ctx.action.get('id'))])
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            external_ref=external_ref,
            result={'external_ref': external_ref, 'finance_link': True},
            side_effects=(),
        )


class _NoopExecutor:
    action_code = 'noop'

    def validate(self, ctx: CaseActionContext) -> None:
        return None

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            result={'noop': True, 'actor': ctx.actor},
            side_effects=(),
        )


class _EffectivenessVerifyExecutor:
    action_code = 'effectiveness_verify'

    def validate(self, ctx: CaseActionContext) -> None:
        return None

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        return CaseExecutionResult(
            status=EXECUTION_STATUS_EXECUTED,
            result={'verified': True, 'verified_by': ctx.actor},
            side_effects=(),
        )


BUILTIN_DEFINITIONS: Tuple[Tuple[CaseActionDef, CaseActionExecutor], ...] = (
    (CaseActionDef('accept', '接受', 'disposition', 'optional', '*:accept'),
     _AcceptExecutor()),
    (CaseActionDef('credit_only', '仅贷项', 'disposition', 'optional',
                   '*:credit_only'),
     _CreditOnlyExecutor()),
    (CaseActionDef('noop', '空动作', 'other', 'none', '*:noop'),
     _NoopExecutor()),
    (CaseActionDef('effectiveness_verify', '效果验证', 'verification', 'none',
                   '*:effectiveness_verify'),
     _EffectivenessVerifyExecutor()),
)

_builtins_registered = False


def register_builtin_executors() -> None:
    """注册 4 个内置通配执行器（幂等；模块导入时自动执行一次）。"""
    global _builtins_registered
    if _builtins_registered:
        return
    for definition, executor in BUILTIN_DEFINITIONS:
        register_case_executor(executor, definition)
    _builtins_registered = True


register_builtin_executors()
