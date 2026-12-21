# -*- coding: utf-8 -*-
"""策略决策（Policy Decision）纯契约 owner。

边界（spec-saas-transport-agent-governance §4.3.4/§5.4/§6.1/§6.2/§17.2）：
  · 只持有 effect/engine/reason_code 词表与确定性内置策略
    ``evaluate_builtin``；无 DB、无脚本/表达式求值、无外部引擎调用；
  · 与 Agent 自治契约 ``agent_governance_contract.AUTONOMY_LEVELS`` 联动；
  · 任何异常/未知情形 fail-closed 返回 deny。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Tuple

POLICY_DECISION_OWNER = 'meta/core/policy_decision_contract.py'
BUILTIN_POLICY_SET_VERSION = 'builtin-2026.12.0'

#: 封闭词表：决策效果（唯一真源，§4.3.4）
EFFECTS: Tuple[str, ...] = (
    'allow', 'deny', 'require_approval', 'allow_with_conditions')
#: 封闭词表：策略引擎（§4.3.4，首期 builtin）
ENGINES: Tuple[str, ...] = ('builtin', 'opa', 'cedar')
#: 风险等级（引用 change_control_contract.RISK_LEVELS）
RISK_LEVELS: Tuple[str, ...] = ('low', 'medium', 'high', 'critical')
#: 跨租户批量阈值（§6.2 阈值配置在 owner）
CROSS_TENANT_BATCH_THRESHOLD = 10

#: 稳定原因码（§6.2/§5.4）
POLICY_ALLOWED = 'POLICY_ALLOWED'
POLICY_DENIED = 'POLICY_DENIED'
POLICY_ENGINE_UNAVAILABLE = 'POLICY_ENGINE_UNAVAILABLE'
POLICY_INPUT_INVALID = 'POLICY_INPUT_INVALID'
POLICY_SUBJECT_REVOKED = 'POLICY_SUBJECT_REVOKED'
POLICY_SUBJECT_SUSPENDED = 'POLICY_SUBJECT_SUSPENDED'
POLICY_SUBJECT_NOT_VERIFIED = 'POLICY_SUBJECT_NOT_VERIFIED'
POLICY_ARTIFACT_NOT_VERIFIED = 'POLICY_ARTIFACT_NOT_VERIFIED'
POLICY_ARTIFACT_REVOKED = 'POLICY_ARTIFACT_REVOKED'
POLICY_AGENT_APPROVAL_FORBIDDEN = 'POLICY_AGENT_APPROVAL_FORBIDDEN'
POLICY_AGENT_AUTONOMY_EXCEEDED = 'POLICY_AGENT_AUTONOMY_EXCEEDED'
POLICY_AGENT_APPROVAL_REQUIRED = 'POLICY_AGENT_APPROVAL_REQUIRED'
POLICY_AGENT_BOUNDED_ALLOW = 'POLICY_AGENT_BOUNDED_ALLOW'
POLICY_HIGH_RISK_APPROVAL_REQUIRED = 'POLICY_HIGH_RISK_APPROVAL_REQUIRED'
POLICY_PRODUCTION_APPROVAL_REQUIRED = 'POLICY_PRODUCTION_APPROVAL_REQUIRED'
POLICY_PUSH_NOT_ALLOWED = 'POLICY_PUSH_NOT_ALLOWED'
POLICY_PUSH_APPROVAL_REQUIRED = 'POLICY_PUSH_APPROVAL_REQUIRED'
POLICY_CROSS_TENANT_BATCH = 'POLICY_CROSS_TENANT_BATCH'
POLICY_STAGING_ALLOWED = 'POLICY_STAGING_ALLOWED'
POLICY_LOCAL_ALLOWED = 'POLICY_LOCAL_ALLOWED'

REASON_CODES: Tuple[str, ...] = (
    POLICY_ALLOWED,
    POLICY_DENIED,
    POLICY_ENGINE_UNAVAILABLE,
    POLICY_INPUT_INVALID,
    POLICY_SUBJECT_REVOKED,
    POLICY_SUBJECT_SUSPENDED,
    POLICY_SUBJECT_NOT_VERIFIED,
    POLICY_ARTIFACT_NOT_VERIFIED,
    POLICY_ARTIFACT_REVOKED,
    POLICY_AGENT_APPROVAL_FORBIDDEN,
    POLICY_AGENT_AUTONOMY_EXCEEDED,
    POLICY_AGENT_APPROVAL_REQUIRED,
    POLICY_AGENT_BOUNDED_ALLOW,
    POLICY_HIGH_RISK_APPROVAL_REQUIRED,
    POLICY_PRODUCTION_APPROVAL_REQUIRED,
    POLICY_PUSH_NOT_ALLOWED,
    POLICY_PUSH_APPROVAL_REQUIRED,
    POLICY_CROSS_TENANT_BATCH,
    POLICY_STAGING_ALLOWED,
    POLICY_LOCAL_ALLOWED,
)

#: 错误码（§5.4 owner；POLICY_*）
POLICY_INVALID_SUMMARY = 'POLICY_INVALID_SUMMARY'
POLICY_ERROR_CODES: Tuple[str, ...] = (
    POLICY_DENIED,
    POLICY_ENGINE_UNAVAILABLE,
    POLICY_INVALID_SUMMARY,
)

#: 机器可读 next_actions 词表（统一评估结果，供 Agent 自动恢复）
NEXT_ACTIONS: Tuple[str, ...] = (
    'obtain_approval',
    'comply_with_obligations',
    'fix_reason',
    'contact_admin',
    'retry_after_reconcile',
)
DEFAULT_CONFIG_VERSION = 'unset'

_READ_ONLY_TOKENS = (
    'read', 'query', 'plan', 'dry_run', 'list', 'get', 'report', 'inspect',
)
_HIGH_RISK_TOKENS = (
    'delete', 'remove', 'drop', 'revert', 'replace', 'contract', 'rollback',
    'destroy',
)
_PROTECTED_TOKENS = (
    'apply', 'install', 'upgrade', 'seed', 'flag', 'migrate', 'rollback',
    'revert', 'deploy', 'publish', 'delete', 'execute', 'push', 'contract',
)
_FORBIDDEN_AGENT_ACTIONS = (
    'approve', 'reject', 'merge', 'grant', 'approval.decide', 'self_approve',
)
_SECRET_TOKENS = (
    'payload', 'secret', 'password', 'passwd', 'token', 'credential',
    'private_key', 'authorization',
)
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')


class PolicyDecisionError(ValueError):
    """策略决策契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> PolicyDecisionError:
    return PolicyDecisionError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _default_next_actions(effect: str, reason_codes: Iterable[str]
                          ) -> Tuple[str, ...]:
    if effect == 'allow':
        return ()
    if effect == 'require_approval':
        return ('obtain_approval',)
    if effect == 'allow_with_conditions':
        return ('comply_with_obligations',)
    if any(code == POLICY_ENGINE_UNAVAILABLE for code in reason_codes):
        return ('contact_admin',)
    return ('fix_reason',)


def _decision(
    effect: str,
    reason_codes: Iterable[str],
    *,
    risk_level: str,
    obligations: Any = None,
    input_summary: Any = None,
    config_version: Any = None,
    next_actions: Iterable[str] = None,
) -> Dict[str, Any]:
    if effect not in EFFECTS:
        effect = 'deny'
        reason_codes = (POLICY_ENGINE_UNAVAILABLE,)
    codes = tuple(reason_codes)
    actions = tuple(next_actions) if next_actions is not None \
        else _default_next_actions(effect, codes)
    return {
        'effect': effect,
        'reason_codes': codes,
        'engine': 'builtin',
        'policy_set_version': BUILTIN_POLICY_SET_VERSION,
        'policy_version': BUILTIN_POLICY_SET_VERSION,
        'config_version': _text(config_version) or DEFAULT_CONFIG_VERSION,
        'risk_level': risk_level,
        'obligations': dict(obligations or {}),
        'input_summary': dict(input_summary or {}),
        'next_actions': actions,
    }


def _action_tokens(name: str) -> str:
    return name.lower()


def _matches(name: str, tokens: Iterable[str]) -> bool:
    lowered = _action_tokens(name)
    return any(token in lowered for token in tokens)


def _is_read_only(name: str) -> bool:
    return _matches(name, _READ_ONLY_TOKENS) and not _matches(
        name, _PROTECTED_TOKENS)


def _normalize_action(action: Any) -> Dict[str, Any]:
    if isinstance(action, Mapping):
        name = _text(action.get('name') or action.get('action'))
        flags = {key: action.get(key) for key in (
            'push_allowed', 'destructive', 'revert', 'replace', 'contract',
            'rollback', 'two_person')}
    else:
        name = _text(action)
        flags = {}
    return {
        'name': name,
        'push_allowed': bool(flags.get('push_allowed')),
        'destructive': bool(flags.get('destructive')),
        'revert': bool(flags.get('revert')),
        'replace': bool(flags.get('replace')),
        'contract': bool(flags.get('contract')),
        'rollback': bool(flags.get('rollback')),
    }


def _is_high_risk(action: Dict[str, Any], risk_level: str) -> bool:
    if risk_level in ('high', 'critical'):
        return True
    if any(action.get(flag) for flag in (
            'destructive', 'revert', 'replace', 'contract', 'rollback')):
        return True
    return _matches(action['name'], _HIGH_RISK_TOKENS)


def _is_protected(action_name: str) -> bool:
    return _matches(action_name, _PROTECTED_TOKENS)


def _evaluate_agent(
    subject: Mapping[str, Any],
    action: Dict[str, Any],
    *,
    env: str,
    risk_level: str,
    target_count: int,
    high_risk: bool,
) -> Dict[str, Any]:
    from meta.core import agent_governance_contract as agent
    action_name = action['name']
    lowered = action_name.lower()
    if any(token in lowered for token in _FORBIDDEN_AGENT_ACTIONS):
        return _decision(
            'deny', (POLICY_AGENT_APPROVAL_FORBIDDEN,),
            risk_level=risk_level)
    level = _text(subject.get('autonomy_level') or 'read_only').lower()
    if level not in agent.AUTONOMY_LEVELS:
        return _decision(
            'deny', (POLICY_AGENT_AUTONOMY_EXCEEDED,),
            risk_level=risk_level)
    if _is_read_only(action_name):
        return _decision(
            'allow', (POLICY_ALLOWED,), risk_level=risk_level,
            input_summary={'subject_type': 'agent', 'autonomy_level': level})
    if not agent.autonomy_allows(level, action_name):
        if level == 'read_only':
            return _decision(
                'deny', (POLICY_AGENT_AUTONOMY_EXCEEDED,),
                risk_level=risk_level)
        return _decision(
            'require_approval', (POLICY_AGENT_APPROVAL_REQUIRED,),
            risk_level=risk_level,
            obligations={'required_approvals': 2 if high_risk else 1})
    if level in ('suggest', 'execute_with_approval'):
        return _decision(
            'require_approval', (POLICY_AGENT_APPROVAL_REQUIRED,),
            risk_level=risk_level,
            obligations={'required_approvals': 2 if high_risk else 1})
    # execute_bounded: 仅 scope 内低风险且不涉及生产删除/回滚/权限
    if env == 'production' or high_risk \
            or target_count > CROSS_TENANT_BATCH_THRESHOLD:
        return _decision(
            'require_approval', (POLICY_AGENT_APPROVAL_REQUIRED,),
            risk_level=risk_level,
            obligations={'required_approvals': 2 if high_risk else 1})
    return _decision(
        'allow_with_conditions', (POLICY_AGENT_BOUNDED_ALLOW,),
        risk_level=risk_level,
        obligations={'scope_bounded': True})


def evaluate_builtin(
    subject: Any,
    action: Any,
    resource: Any,
    *,
    env: Any,
    risk_level: Any = 'low',
    target_count: Any = 1,
    config_version: Any = None,
) -> Dict[str, Any]:
    """确定性内置策略（§6.2 最小集；任何异常 fail-closed 返回 deny）。"""
    try:
        result = _evaluate_builtin_impl(
            subject, action, resource, env=env, risk_level=risk_level,
            target_count=target_count)
        result['config_version'] = _text(config_version) \
            or DEFAULT_CONFIG_VERSION
        return result
    except Exception:  # noqa: BLE001 - fail-closed
        return _decision(
            'deny', (POLICY_ENGINE_UNAVAILABLE,), risk_level='unknown',
            config_version=config_version)


def _evaluate_builtin_impl(
    subject: Any,
    action: Any,
    resource: Any,
    *,
    env: Any,
    risk_level: Any,
    target_count: Any,
) -> Dict[str, Any]:
    if not isinstance(subject, Mapping) or not isinstance(resource, Mapping):
        return _decision(
            'deny', (POLICY_INPUT_INVALID,), risk_level='low')
    risk = _text(risk_level or 'low').lower()
    if risk not in RISK_LEVELS:
        return _decision(
            'deny', (POLICY_INPUT_INVALID,), risk_level='low')
    env_text = _text(env).lower()
    if not env_text:
        return _decision(
            'deny', (POLICY_INPUT_INVALID,), risk_level=risk)
    normalized_action = _normalize_action(action)
    if not normalized_action['name']:
        return _decision(
            'deny', (POLICY_INPUT_INVALID,), risk_level=risk)
    if isinstance(target_count, bool) or not isinstance(target_count, int) \
            or target_count < 1:
        return _decision(
            'deny', (POLICY_INPUT_INVALID,), risk_level=risk)

    subject_type = _text(subject.get('type') or 'user').lower()
    subject_status = _text(subject.get('status') or 'active').lower()
    if subject_status == 'revoked':
        return _decision(
            'deny', (POLICY_SUBJECT_REVOKED,), risk_level=risk)
    if subject_status == 'suspended':
        return _decision(
            'deny', (POLICY_SUBJECT_SUSPENDED,), risk_level=risk)
    if subject.get('verified') is False:
        return _decision(
            'deny', (POLICY_SUBJECT_NOT_VERIFIED,), risk_level=risk)

    artifact_status = _text(
        resource.get('artifact_status')
        or (resource.get('status') if resource.get('type') == 'artifact'
            else '')).lower()
    if resource.get('revoked') is True or artifact_status == 'revoked':
        return _decision(
            'deny', (POLICY_ARTIFACT_REVOKED,), risk_level=risk)
    if artifact_status and artifact_status != 'verified':
        return _decision(
            'deny', (POLICY_ARTIFACT_NOT_VERIFIED,), risk_level=risk)

    high_risk = _is_high_risk(normalized_action, risk)
    if subject_type == 'agent':
        return _evaluate_agent(
            subject, normalized_action, env=env_text, risk_level=risk,
            target_count=target_count, high_risk=high_risk)

    action_name = normalized_action['name']
    lowered = action_name.lower()
    if 'push' in lowered:
        if not normalized_action['push_allowed']:
            return _decision(
                'deny', (POLICY_PUSH_NOT_ALLOWED,), risk_level='high')
        return _decision(
            'require_approval', (POLICY_PUSH_APPROVAL_REQUIRED,),
            risk_level='high',
            obligations={'required_approvals': 2})

    if target_count > CROSS_TENANT_BATCH_THRESHOLD:
        return _decision(
            'require_approval', (POLICY_CROSS_TENANT_BATCH,),
            risk_level='high',
            obligations={'required_approvals': 2})

    if high_risk:
        return _decision(
            'require_approval', (POLICY_HIGH_RISK_APPROVAL_REQUIRED,),
            risk_level=risk,
            obligations={'required_approvals': 2})

    if env_text in ('dev', 'integration'):
        return _decision(
            'allow', (POLICY_LOCAL_ALLOWED,), risk_level=risk)

    if env_text == 'production':
        if _is_protected(action_name) or not _is_read_only(action_name):
            return _decision(
                'require_approval', (POLICY_PRODUCTION_APPROVAL_REQUIRED,),
                risk_level=risk,
                obligations={'required_approvals': 1})
        return _decision(
            'allow', (POLICY_ALLOWED,), risk_level=risk)

    # staging 及未知非生产环境：低/中风险默认允许并留痕
    return _decision(
        'allow', (POLICY_STAGING_ALLOWED,), risk_level=risk)


def engine_unavailable_decision() -> Dict[str, Any]:
    """策略引擎异常/超时时的 fail-closed 决策。"""
    return _decision(
        'deny', (POLICY_ENGINE_UNAVAILABLE,), risk_level='unknown')


def _assert_no_secret_keys(value: Any, path: str) -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            lowered = str(key).lower()
            if any(token in lowered for token in _SECRET_TOKENS):
                raise _fail(
                    POLICY_INVALID_SUMMARY,
                    '%s 禁止包含敏感键: %s' % (path, key))
            _assert_no_secret_keys(item, '%s.%s' % (path, key))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_secret_keys(item, '%s[%d]' % (path, index))


def validate_summary_json(summary: Any) -> Dict[str, Any]:
    """校验策略摘要 JSON（原因码白名单/白名单键，拒敏感信息）。"""
    if isinstance(summary, str):
        try:
            parsed = json.loads(summary)
        except (ValueError, TypeError) as exc:
            raise _fail(
                POLICY_INVALID_SUMMARY, '策略摘要 JSON 解析失败') from exc
        summary = parsed
    if isinstance(summary, (list, tuple)):
        mapping: Dict[str, Any] = {'reason_codes': list(summary)}
    elif isinstance(summary, Mapping):
        mapping = dict(summary)
    else:
        raise _fail(POLICY_INVALID_SUMMARY, '策略摘要必须为对象/数组')
    _assert_no_secret_keys(mapping, 'summary')
    unknown = set(mapping) - {
        'reason_codes', 'obligations', 'input_summary',
        'policy_version', 'config_version', 'next_actions',
    }
    if unknown:
        raise _fail(
            POLICY_INVALID_SUMMARY,
            '策略摘要含非白名单键: %s' % sorted(unknown))
    codes_raw = mapping.get('reason_codes')
    if not isinstance(codes_raw, (list, tuple)) or not codes_raw:
        raise _fail(POLICY_INVALID_SUMMARY, 'reason_codes 必须为非空列表')
    codes: List[str] = []
    for item in codes_raw:
        code = _text(item)
        if code not in REASON_CODES:
            raise _fail(
                POLICY_INVALID_SUMMARY, '未知 reason_code: %r' % (item,))
        codes.append(code)
    actions_raw = mapping.get('next_actions')
    if actions_raw is None:
        actions: List[str] = []
    else:
        if not isinstance(actions_raw, (list, tuple)):
            raise _fail(POLICY_INVALID_SUMMARY, 'next_actions 必须为列表')
        actions = []
        for item in actions_raw:
            action = _text(item)
            if action not in NEXT_ACTIONS:
                raise _fail(
                    POLICY_INVALID_SUMMARY,
                    '未知 next_action: %r' % (item,))
            actions.append(action)
    policy_version = _text(mapping.get('policy_version')) \
        or BUILTIN_POLICY_SET_VERSION
    config_version = _text(mapping.get('config_version')) \
        or DEFAULT_CONFIG_VERSION
    if len(policy_version) > 64 or len(config_version) > 64:
        raise _fail(
            POLICY_INVALID_SUMMARY, 'policy_version/config_version 超过 64 字符')
    return {
        'reason_codes': tuple(codes),
        'obligations': dict(mapping.get('obligations') or {}),
        'input_summary': dict(mapping.get('input_summary') or {}),
        'policy_version': policy_version,
        'config_version': config_version,
        'next_actions': tuple(actions),
    }


def validate_input_hash(value: Any) -> str:
    """校验策略输入归一化哈希（64 位十六进制 sha256）。"""
    text = _text(value).lower()
    if not _SHA256_RE.match(text):
        raise _fail(
            POLICY_INVALID_SUMMARY, 'input_hash 必须为 64 位十六进制')
    return text


__all__ = [
    'POLICY_DECISION_OWNER',
    'BUILTIN_POLICY_SET_VERSION',
    'EFFECTS',
    'ENGINES',
    'RISK_LEVELS',
    'CROSS_TENANT_BATCH_THRESHOLD',
    'REASON_CODES',
    'NEXT_ACTIONS',
    'DEFAULT_CONFIG_VERSION',
    'POLICY_ERROR_CODES',
    'PolicyDecisionError',
    'evaluate_builtin',
    'engine_unavailable_decision',
    'validate_summary_json',
    'validate_input_hash',
]
