# -*- coding: utf-8 -*-
"""统一规则解释 / dry-run 门面（FR-011）。

覆盖六类场景：
    - default          默认值（复用既有 ActionExecutor.dry_run_defaults）
    - permission       权限拒绝 / 放行（复用 PermissionExplainer）
    - state_transition 状态流转允许 / 拒绝（复用 state_machine_loader 声明）
    - approval         审批命中 / 未命中（复用 DocumentApprovalResolver）
    - decision_table   决策表求值解释（复用 DecisionTableService）
    - decision_definition 命名决策求值解释（复用 DecisionRuntime）

约束：
    - 解释过程只读，不落库、不改变数据；
    - 统一返回信封固定 8 个字段，调用方无需感知底层载体差异。
"""

import time
from typing import Any, Dict, Optional

from meta.core.models import registry
from meta.core.rule_decisions import DECISION_TYPES, ValidationFinding
from meta.core.state_machine_loader import get_state_machine

SCENARIOS = (
    'default', 'permission', 'state_transition', 'approval',
    'decision_table', 'decision_definition',
)


def _envelope(scenario: str, decision: str, *, rule_id: Optional[str] = None,
              source: str = 'code', reason: str = '',
              factors: Optional[Dict[str, Any]] = None,
              detail: Optional[Dict[str, Any]] = None,
              elapsed_ms: float = 0.0, ok: bool = True,
              customization: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    envelope = {
        'ok': ok,
        'scenario': scenario,
        'decision': decision,
        'rule_id': rule_id,
        'source': source,
        'reason': reason,
        'factors': factors or {},
        'elapsed_ms': round(elapsed_ms, 3),
    }
    if detail is not None:
        envelope['detail'] = detail
    if customization is not None:
        envelope['customization'] = customization
    return envelope


def _coerce_decision(decision_type: str, decision: Any) -> Any:
    cls = DECISION_TYPES.get(decision_type)
    if cls is None:
        raise ValueError(
            f'decision_type 非法: {decision_type!r}；可选 {sorted(DECISION_TYPES)}')
    if isinstance(decision, cls):
        return decision
    if isinstance(decision, dict):
        if decision_type == 'validation':
            findings = [
                ValidationFinding(**item) if isinstance(item, dict) else item
                for item in (decision.get('findings') or [])
            ]
            return cls(tuple(findings))
        if decision_type == 'approval':
            return cls.from_resolve(decision)
        try:
            return cls(**decision)
        except TypeError as exc:
            raise ValueError(
                f'{decision_type} 决策入参非法: {exc}') from exc
    raise ValueError(
        f'decision 必须是 {cls.__name__} 或映射，实际 {type(decision).__name__}')


def _describe_decision(decision_type: str, decision: Any):
    if decision_type == 'validation':
        word = 'passed' if decision.ok else 'blocked'
        reason = next(
            (item.message for item in decision.findings if item.severity == 'error'),
            '')
        return word, reason, None
    if decision_type == 'approval':
        word = 'matched' if decision.required else 'not_matched'
        rule_id = decision.policy_code or (
            str(decision.policy_id) if decision.policy_id is not None else None)
        reason = decision.reason or (
            'approval_required' if decision.required else 'no_approval')
        return word, reason, rule_id
    if decision_type == 'assignment':
        word = 'assigned' if (decision.assignee or decision.pool) else 'unassigned'
        return word, decision.reason, None
    if decision_type == 'default':
        return 'applied', 'default_applied', decision.source_rule or None
    if decision_type == 'state_guard':
        word = 'allowed' if decision.allowed else 'rejected'
        reason = ('blocked_by:' + ','.join(decision.blocking_rules)
                  if decision.blocking_rules else word)
        return word, reason, None
    # integration_route
    return decision.decision, '', decision.rule_key or None


def explain_decision(decision_type: str, decision: Any, *,
                     rule_id: Optional[str] = None, source: str = 'code',
                     reason: str = '') -> Dict[str, Any]:
    """以统一 8 字段信封解释任一 typed ``RuleDecision``（只读）。

    覆盖 ``rule_decisions.DECISION_TYPES`` 全部类型；输入必须为该类型的
    dataclass 或可构造映射，不允许用裸 dict 冒充（会抛 ``ValueError``）。
    """
    typed = _coerce_decision(decision_type, decision)
    word, why, derived_rule_id = _describe_decision(decision_type, typed)
    payload = typed.as_dict()
    return _envelope(
        decision_type, word,
        rule_id=rule_id if rule_id is not None else derived_rule_id,
        source=source,
        reason=reason or why,
        factors=payload,
    )


def _default_data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=str(get_meta_db_path()))


def _explain_default(meta_obj, data, data_source) -> Dict[str, Any]:
    from meta.core.rule_executor import RuleEngine
    from meta.core.action_executor import ActionExecutor

    ds = data_source or _default_data_source()
    executor = ActionExecutor(ds, RuleEngine(ds))
    result = executor.dry_run_defaults(meta_obj, dict(data or {}))
    logs = result.get('logs') or []

    def _status(entry: Dict[str, Any]) -> str:
        if (entry.get('hit') and entry.get('value') is not None
                and not entry.get('skip_reason')):
            return 'applied'
        if entry.get('skip_reason'):
            return 'skipped'
        return 'not_matched'

    # [v1.8 2026-11-07] 全部参与评估的规则都要露出（原实现只给 winner，
    # 其余只躺在 factors.logs 里，等于看不到"为什么别的规则没生效"）。
    rules = [
        {
            'rule_id': entry.get('rule_id'),
            'target_field': entry.get('target_field'),
            'value': entry.get('value'),
            'status': _status(entry),
            'skip_reason': entry.get('skip_reason'),
        }
        for entry in logs
    ]
    applied = [entry for entry in logs if _status(entry) == 'applied']

    if not result.get('success', True):
        return _envelope(
            'default', 'skipped', source='yaml',
            reason=result.get('error') or 'dry_run_failed',
            factors={'target_fields': []}, detail={'rules': rules}, ok=False,
        )
    if applied:
        winner = applied[0]
        return _envelope(
            'default', 'applied', rule_id=winner.get('rule_id'), source='yaml',
            reason='first_match',
            factors={
                'target_field': winner.get('target_field'),
                'value': winner.get('value'),
                'auto_filled_fields': result.get('auto_filled_fields') or [],
                'logs': logs,
            },
            detail={'rules': rules},
        )
    skip_reason = next(
        (entry.get('skip_reason') for entry in logs if entry.get('skip_reason')),
        'no_default_matched',
    )
    return _envelope(
        'default', 'skipped', source='yaml', reason=skip_reason,
        factors={'auto_filled_fields': [], 'logs': logs},
        detail={'rules': rules},
    )


def _explain_permission(object_type: str, user_id: Optional[int],
                        action_id: str) -> Dict[str, Any]:
    from meta.core.permission_explainer import get_permission_explainer

    if user_id is None:
        raise ValueError('permission 场景必须提供 user_id')

    result = get_permission_explainer().explain(user_id, object_type, action_id)
    steps = result.get('steps') or []
    failed = next((step for step in steps if not step.get('passed')), None)
    granted = bool(result.get('granted'))
    return _envelope(
        'permission', 'granted' if granted else 'denied',
        source='db',
        reason='all_steps_passed' if granted else (
            f"step_{failed.get('step')}:{failed.get('name')}" if failed else 'denied'),
        factors={
            'user_id': user_id,
            'action_id': action_id,
            'steps': steps,
            'sql_preview': result.get('sql_preview'),
            'final_condition': result.get('final_condition'),
        },
    )


def _explain_state_transition(object_type: str, state_field: str,
                              from_state: Any, to_state: Any) -> Dict[str, Any]:
    if not from_state or not to_state:
        raise ValueError('state_transition 场景必须提供 from_state 与 to_state')

    machine = get_state_machine(object_type, state_field)
    factors = {
        'state_field': state_field,
        'from_state': from_state,
        'to_state': to_state,
    }
    if machine is None:
        factors['states'] = []
        return _envelope(
            'state_transition', 'rejected', source='yaml',
            reason='state_machine_undeclared', factors=factors,
        )

    factors['states'] = list(machine.states)
    factors['terminal'] = list(machine.terminal)
    allowed = list(machine.transitions.get(str(from_state), ()))
    factors['allowed_to_states'] = allowed

    matched_rule = next(
        (rule for rule in machine.rules
         if getattr(rule, 'to_state', None) == str(to_state)
         and str(from_state) in (getattr(rule, 'from_states', None) or [])),
        None,
    )
    rule_id = (
        getattr(matched_rule, 'id', None)
        or getattr(matched_rule, 'rule_id', None)
    ) if matched_rule else None

    if str(to_state) in allowed:
        return _envelope(
            'state_transition', 'allowed', rule_id=rule_id, source='yaml',
            reason='transition_declared', factors=factors,
        )
    reason = 'terminal_state' if str(from_state) in machine.terminal else 'transition_undeclared'
    return _envelope(
        'state_transition', 'rejected', rule_id=rule_id, source='yaml',
        reason=reason, factors=factors,
    )


def _explain_approval(object_type: str, record_id: Any,
                      data_source) -> Dict[str, Any]:
    from meta.core.hook_registry import get_hook
    DocumentApprovalResolver = get_hook('document_approval.service')

    if record_id is None:
        raise ValueError('approval 场景必须提供 record_id')

    resolver = DocumentApprovalResolver(data_source or _default_data_source())
    result = resolver.resolve(object_type, record_id)
    required = bool(result.get('required'))
    return _envelope(
        'approval', 'matched' if required else 'not_matched',
        rule_id=result.get('policy_code') or (
            str(result['policy_id']) if result.get('policy_id') is not None else None),
        source='db',
        reason='approval_required' if required else (result.get('reason') or 'no_policy'),
        factors={
            'record_id': record_id,
            'amount': result.get('amount'),
            'policy_id': result.get('policy_id'),
            'steps': result.get('steps') or [],
            'snapshot': result.get('snapshot'),
        },
    )


def _explain_decision_table(object_type: str, table_code: Optional[str],
                            data: Optional[Dict[str, Any]],
                            data_source: Any,
                            customization_context: Any = None) -> Dict[str, Any]:
    from meta.core.rule_keys import decision_table_key
    from meta.services.decision_table_service import (
        DecisionTableError,
        DecisionTableService,
    )

    service = DecisionTableService(data_source=data_source)
    record = dict(data or {})
    codes = [str(table_code)] if table_code else []
    if not codes:
        rows = service.list_active_for_object(object_type)
        codes = [str(row.get('code')) for row in rows
                 if row.get('code')]

    if not codes:
        return _envelope(
            'decision_table', 'not_declared', source='db',
            reason='no_active_decision_table',
            factors={'object_type': object_type})

    evaluated_items = []
    matched_item = None
    for code in codes:
        try:
            item = service.evaluate(
                code, record, customization_context=customization_context)
        except DecisionTableError as exc:
            return _envelope(
                'decision_table', 'error', source='db', ok=False,
                rule_id=decision_table_key(code),
                reason='[%s] %s' % (
                    exc.code, getattr(exc, 'message', str(exc))),
                factors={'table_code': code, 'record': record})
        evaluated_items.append(item)
        if matched_item is None and item.get('decision') != 'not_matched':
            if (item.get('final') or {}).get('matched'):
                matched_item = item
    chosen = matched_item or evaluated_items[0]
    code = str(chosen.get('table_code') or codes[0])
    return _envelope(
        'decision_table', str(chosen.get('decision') or 'not_matched'),
        rule_id=decision_table_key(code),
        source='db',
        reason=str(chosen.get('unmatched_reason') or ''),
        factors={
            'object_type': object_type,
            'table_code': code,
            'candidates': chosen.get('candidates') or [],
            'selected': chosen.get('selected') or [],
            'decisions': chosen.get('decisions') or [],
            'final': chosen.get('final'),
            'unmatched_reason': chosen.get('unmatched_reason') or '',
            'tables': [item.get('table_code') for item in evaluated_items],
        },
        customization=chosen.get('customization'),
    )


def _explain_decision_definition(object_type: str, decision_key: Optional[str],
                                 data: Optional[Dict[str, Any]],
                                 data_source: Any,
                                 customization_context: Any = None) -> Dict[str, Any]:
    from meta.core.decision_runtime import (
        DecisionRuntime,
        DecisionRuntimeError,
        default_meta_data_source,
    )
    from meta.core.rule_keys import decision_definition_key

    key = str(decision_key or '').strip()
    if not key:
        return _envelope(
            'decision_definition', 'not_declared', source='db',
            reason='decision_key_required',
            factors={'object_type': object_type})
    runtime = DecisionRuntime(
        ds=data_source or default_meta_data_source())
    try:
        evaluated = runtime.evaluate(
            key, dict(data or {}),
            customization_context=customization_context)
    except DecisionRuntimeError as exc:
        return _envelope(
            'decision_definition', 'error', source='db', ok=False,
            rule_id=decision_definition_key(key),
            reason='[%s] %s' % (
                exc.code, getattr(exc, 'message', str(exc))),
            factors={'decision_key': key, 'object_type': object_type})
    matched = bool(evaluated.get('matched'))
    resolved_key = str(evaluated.get('decision_key') or key)
    return _envelope(
        'decision_definition', 'applied' if matched else 'not_matched',
        rule_id=decision_definition_key(resolved_key),
        source='db',
        reason=str(evaluated.get('unmatched_reason') or ''),
        factors={
            'object_type': object_type,
            'decision_key': key,
            'resolved_key': resolved_key,
            'matched': matched,
            'decision': evaluated.get('decision'),
            'outputs': evaluated.get('outputs') or {},
            'results': evaluated.get('results') or {},
            'warnings': evaluated.get('warnings') or [],
            'unmatched_reason': evaluated.get('unmatched_reason') or '',
        },
        customization=evaluated.get('customization'),
    )


def explain(object_type: str, scenario: str, *,
            data: Optional[Dict[str, Any]] = None,
            user_id: Optional[int] = None,
            action_id: str = 'read',
            record_id: Any = None,
            state_field: str = 'status',
            from_state: Any = None,
            to_state: Any = None,
            table_code: Optional[str] = None,
            decision_key: Optional[str] = None,
            data_source: Any = None,
            customization_context: Any = None) -> Dict[str, Any]:
    """解释一次规则决策；非法入参抛 ``ValueError``（API 层转 400）。"""
    if scenario not in SCENARIOS:
        raise ValueError(f'scenario 非法: {scenario!r}')
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        raise ValueError(f'object_type 未注册: {object_type!r}')

    started = time.perf_counter()
    if scenario == 'default':
        result = _explain_default(meta_obj, data, data_source)
    elif scenario == 'permission':
        result = _explain_permission(object_type, user_id, action_id)
    elif scenario == 'state_transition':
        result = _explain_state_transition(
            object_type, state_field, from_state, to_state)
    elif scenario == 'decision_table':
        result = _explain_decision_table(
            object_type, table_code, data, data_source,
            customization_context=customization_context)
    elif scenario == 'decision_definition':
        result = _explain_decision_definition(
            object_type, decision_key, data, data_source,
            customization_context=customization_context)
    else:
        result = _explain_approval(object_type, record_id, data_source)

    result['elapsed_ms'] = round((time.perf_counter() - started) * 1000, 3)
    return result
