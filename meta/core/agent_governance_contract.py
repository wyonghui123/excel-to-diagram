# -*- coding: utf-8 -*-
"""AI Agent 治理平面（Agent Governance）纯契约 owner。

边界（spec-saas-transport-agent-governance §4.3.7/§4.4.4/§5.4/§9.2/§9.3/§17.2）：
  · 只持有 Agent 自治级别/主体类型/状态/run 状态/工具调用状态词表与纯校验；
  · 核心约束：Agent 默认 read_only、永不可作为审批人/审批票、scope 最小权限；
  · 不读写 DB、不存 prompt/密钥/工具参数原文。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

AGENT_GOVERNANCE_OWNER = 'meta/core/agent_governance_contract.py'
POLICY_EFFECTS_OWNER = 'meta/core/policy_decision_contract.py'

#: 封闭词表：自治级别（唯一真源，§4.3.7/§9.2）
AUTONOMY_LEVELS: Tuple[str, ...] = (
    'read_only', 'suggest', 'execute_with_approval', 'execute_bounded')
DEFAULT_AUTONOMY_LEVEL = 'read_only'
AUTONOMY_LEVEL_RANK: Dict[str, int] = {
    'read_only': 0,
    'suggest': 1,
    'execute_with_approval': 2,
    'execute_bounded': 3,
}

#: 封闭词表：主体类型（service 复用模型但不假称 Agent）
PRINCIPAL_TYPES: Tuple[str, ...] = ('agent', 'service')
#: 封闭词表：主体状态
PRINCIPAL_STATUSES: Tuple[str, ...] = ('active', 'suspended', 'revoked')
#: 封闭词表：AgentRun 状态（唯一真源，§4.4.4）
RUN_STATUSES: Tuple[str, ...] = (
    'planned', 'running', 'awaiting_approval', 'succeeded', 'failed',
    'cancelled', 'rejected')
#: 封闭词表：工具调用状态（§4.3.7）
TOOL_STATUSES: Tuple[str, ...] = (
    'allowed', 'denied', 'succeeded', 'failed', 'timeout')
#: 封闭词表：凭证模式（不存 token 明文）
CREDENTIAL_MODES: Tuple[str, ...] = ('short_lived',)

#: 合法 run 状态迁移（§4.4.4）
RUN_ALLOWED_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    'planned': ('running', 'cancelled', 'rejected'),
    'running': (
        'succeeded', 'failed', 'cancelled', 'awaiting_approval'),
    'awaiting_approval': ('running', 'rejected', 'cancelled'),
    'succeeded': (),
    'failed': (),
    'cancelled': (),
    'rejected': (),
}
TERMINAL_RUN_STATUSES: Tuple[str, ...] = (
    'succeeded', 'failed', 'cancelled', 'rejected')

#: 动作 → 最低自治级别（未知动作 fail-closed 拒绝）
AUTONOMY_ACTION_MIN_LEVEL: Dict[str, str] = {
    'read': 'read_only',
    'query': 'read_only',
    'plan': 'read_only',
    'dry_run': 'read_only',
    'report': 'read_only',
    'list': 'read_only',
    'get': 'read_only',
    'draft': 'suggest',
    'suggest': 'suggest',
    'patch': 'suggest',
    'submit': 'execute_with_approval',
    'execute': 'execute_with_approval',
    'apply': 'execute_with_approval',
    'install': 'execute_with_approval',
    'upgrade': 'execute_with_approval',
    'seed': 'execute_with_approval',
    'seed.apply': 'execute_with_approval',
    'flag.set': 'execute_with_approval',
    'publish': 'execute_with_approval',
    'rollback': 'execute_with_approval',
    'bounded': 'execute_bounded',
}

#: Agent 永远禁止的动作（含审批/合并/授权）
FORBIDDEN_AGENT_ACTIONS: Tuple[str, ...] = (
    'approve', 'reject', 'approval.decide', 'self_approve', 'merge',
    'grant', 'permission.grant', 'principal.grant',
)

#: scope_json 白名单键（§4.3.7）
SCOPE_FIELDS: Tuple[str, ...] = (
    'tenants', 'envs', 'tools', 'repos', 'max_budget_usd')
TOOL_EVIDENCE_FIELDS: Tuple[str, ...] = (
    'tool_name', 'args_hash', 'redacted_args_digest', 'decision_effect',
    'policy_decision_id', 'status', 'duration_ms', 'cost_usd', 'created_at')
FORBIDDEN_EVIDENCE_KEYS: Tuple[str, ...] = (
    'args', 'arguments', 'raw_args', 'payload', 'content', 'prompt',
    'token', 'secret', 'password', 'passwd', 'credential', 'authorization',
    'private_key', 'api_key', 'command', 'env',
)

#: 身份/委托契约（目标扩展：短期凭证 + 委托链；不存凭证明文）
DELEGATION_MAX_DEPTH = 3
AGENT_CREDENTIAL_MAX_TTL_SECONDS = 3600
DELEGATION_GRANTER_TYPES: Tuple[str, ...] = ('user', 'service')
CREDENTIAL_CLAIM_FIELDS: Tuple[str, ...] = (
    'principal_id',
    'principal_type',
    'credential_id',
    'run_id',
    'tenant_id',
    'env',
    'scope',
    'autonomy_level',
    'issued_at',
    'expires_at',
    'issuer',
    'delegation_chain',
)
DELEGATION_LINK_FIELDS: Tuple[str, ...] = (
    'parent_principal_id',
    'child_principal_id',
    'granted_by',
    'granted_by_type',
    'scope',
    'autonomy_level',
    'expires_at',
    'delegated_at',
)

#: 错误码（§5.4 owner；AGENT_*）
AGENT_SCOPE_DENIED = 'AGENT_SCOPE_DENIED'
AGENT_AUTONOMY_EXCEEDED = 'AGENT_AUTONOMY_EXCEEDED'
AGENT_BUDGET_EXCEEDED = 'AGENT_BUDGET_EXCEEDED'
AGENT_INVALID = 'AGENT_INVALID'
AGENT_CREDENTIAL_INVALID = 'AGENT_CREDENTIAL_INVALID'
AGENT_CREDENTIAL_EXPIRED = 'AGENT_CREDENTIAL_EXPIRED'
AGENT_DELEGATION_DENIED = 'AGENT_DELEGATION_DENIED'
AGENT_ERROR_CODES: Tuple[str, ...] = (
    AGENT_SCOPE_DENIED,
    AGENT_AUTONOMY_EXCEEDED,
    AGENT_BUDGET_EXCEEDED,
    AGENT_INVALID,
    AGENT_CREDENTIAL_INVALID,
    AGENT_CREDENTIAL_EXPIRED,
    AGENT_DELEGATION_DENIED,
)

_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_ENV_RE = re.compile(r'^[a-z][a-z0-9_]{0,15}$')
_TOKEN_RE = re.compile(r'^[A-Za-z0-9_.:@/-]{1,128}$')
_SECRET_EXACT_KEYS = frozenset({
    'token', 'access_token', 'refresh_token', 'secret', 'password',
    'passwd', 'private_key', 'authorization', 'api_key', 'access_key',
})
_SECRET_SUBSTRINGS = (
    'secret', 'password', 'passwd', 'private_key', 'authorization',
)


class AgentGovernanceError(ValueError):
    """Agent 治理契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> AgentGovernanceError:
    return AgentGovernanceError(code, message)


def _text(value: Any) -> str:
    return str(value or '').strip()


def validate_transition(current: Any, next_status: Any) -> bool:
    """校验 AgentRun 状态迁移（非法抛 AGENT_INVALID）。"""
    cur = _text(current)
    nxt = _text(next_status)
    if cur not in RUN_STATUSES or nxt not in RUN_STATUSES:
        raise _fail(
            AGENT_INVALID, 'run 状态非法: %r -> %r' % (current, next_status))
    if nxt not in RUN_ALLOWED_TRANSITIONS.get(cur, ()):
        raise _fail(
            AGENT_INVALID, '非法 run 状态迁移: %s -> %s' % (cur, nxt))
    return True


def effective_autonomy(principal_level: Any, requested_level: Any) -> str:
    """自治级别上限与单次 run 请求级别取较小值（§9.2）。"""
    principal = _text(principal_level or DEFAULT_AUTONOMY_LEVEL).lower()
    requested = _text(requested_level or principal).lower()
    if principal not in AUTONOMY_LEVELS:
        raise _fail(AGENT_INVALID, 'principal 自治级别非法: %r' % (principal_level,))
    if requested not in AUTONOMY_LEVELS:
        raise _fail(AGENT_INVALID, '请求自治级别非法: %r' % (requested_level,))
    if AUTONOMY_LEVEL_RANK[requested] > AUTONOMY_LEVEL_RANK[principal]:
        return principal
    return requested


def autonomy_allows(level: Any, action: Any) -> bool:
    """判断自治级别是否允许某动作（Agent 永不审批；未知动作 fail-closed）。"""
    lvl = _text(level or DEFAULT_AUTONOMY_LEVEL).lower()
    act = _text(action).lower()
    if lvl not in AUTONOMY_LEVELS or not act:
        return False
    if act in FORBIDDEN_AGENT_ACTIONS:
        return False
    if any(token in act for token in ('approve', 'reject', 'merge', 'grant')):
        return False
    min_level = AUTONOMY_ACTION_MIN_LEVEL.get(act)
    if min_level is None:
        tokens = re.split(r'[.:/_-]+', act)
        matched = [
            AUTONOMY_ACTION_MIN_LEVEL[token] for token in tokens
            if token in AUTONOMY_ACTION_MIN_LEVEL]
        if not matched:
            return False
        min_level = max(matched, key=lambda name: AUTONOMY_LEVEL_RANK[name])
    return AUTONOMY_LEVEL_RANK[lvl] >= AUTONOMY_LEVEL_RANK[min_level]


def validate_scope(scope: Any) -> Dict[str, Any]:
    """校验 Agent scope_json（白名单键；最小权限默认空）。"""
    if scope is None:
        scope = {}
    if not isinstance(scope, Mapping):
        raise _fail(AGENT_INVALID, 'scope 必须为对象')
    unknown = set(scope) - set(SCOPE_FIELDS)
    if unknown:
        raise _fail(
            AGENT_INVALID, 'scope 含非白名单键: %s' % sorted(unknown))
    tenants_raw = scope.get('tenants') or ()
    if not isinstance(tenants_raw, (list, tuple)):
        raise _fail(AGENT_INVALID, 'scope.tenants 必须为列表')
    tenants = []
    for item in tenants_raw:
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise _fail(AGENT_INVALID, 'scope.tenants 必须为非负整数')
        tenants.append(item)
    envs_raw = scope.get('envs') or ()
    if not isinstance(envs_raw, (list, tuple)):
        raise _fail(AGENT_INVALID, 'scope.envs 必须为列表')
    envs = tuple(
        _text(item).lower() for item in envs_raw if _text(item))
    tools_raw = scope.get('tools') or ()
    if not isinstance(tools_raw, (list, tuple)):
        raise _fail(AGENT_INVALID, 'scope.tools 必须为列表')
    tools = tuple(_text(item) for item in tools_raw if _text(item))
    repos_raw = scope.get('repos') or ()
    if not isinstance(repos_raw, (list, tuple)):
        raise _fail(AGENT_INVALID, 'scope.repos 必须为列表')
    repos = tuple(_text(item) for item in repos_raw if _text(item))
    budget = scope.get('max_budget_usd')
    if budget is not None:
        if isinstance(budget, bool) or not isinstance(
                budget, (int, float)) or budget < 0:
            raise _fail(AGENT_INVALID, 'scope.max_budget_usd 必须为非负数')
        budget = float(budget)
    return {
        'tenants': tuple(sorted(set(tenants))),
        'envs': envs,
        'tools': tools,
        'repos': repos,
        'max_budget_usd': budget,
    }


def scope_allows(
    scope: Any,
    *,
    tenant_id: Any = None,
    env: Any = None,
    tool: Any = None,
    repo: Any = None,
) -> bool:
    """判断请求是否落在 scope 内（空 scope 默认拒绝）。"""
    normalized = validate_scope(scope)
    if tenant_id is not None and tenant_id not in normalized['tenants']:
        return False
    if env is not None:
        env_text = _text(env).lower()
        if env_text not in normalized['envs']:
            return False
    if tool is not None and _text(tool) not in normalized['tools']:
        return False
    if repo is not None and _text(repo) not in normalized['repos']:
        return False
    return True


def budget_exceeded(scope: Any, cost_usd: Any) -> bool:
    """判断成本是否超过 scope.max_budget_usd。"""
    normalized = validate_scope(scope)
    budget = normalized.get('max_budget_usd')
    if budget is None:
        return False
    if isinstance(cost_usd, bool) or not isinstance(cost_usd, (int, float)):
        raise _fail(AGENT_INVALID, 'cost_usd 必须为数值')
    return float(cost_usd) > budget


def scope_is_subset(child: Any, parent: Any) -> bool:
    """判断子 scope 是否完全落在父 scope 内（委托不得扩权）。"""
    child_n = validate_scope(child)
    parent_n = validate_scope(parent)
    if not set(child_n['tenants']).issubset(parent_n['tenants']):
        return False
    if not set(child_n['envs']).issubset(parent_n['envs']):
        return False
    if not set(child_n['tools']).issubset(parent_n['tools']):
        return False
    if not set(child_n['repos']).issubset(parent_n['repos']):
        return False
    child_budget = child_n.get('max_budget_usd')
    parent_budget = parent_n.get('max_budget_usd')
    if parent_budget is not None:
        if child_budget is None or child_budget > parent_budget:
            return False
    return True


def _parse_iso(value: Any, field: str, *, code: str = AGENT_INVALID
               ) -> datetime:
    text = _text(value)
    if not text:
        raise _fail(code, '%s 不能为空' % field)
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError as exc:
        raise _fail(code, '%s 时间格式非法: %r' % (field, value)) from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _parse_now(now: Any) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, datetime):
        return now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    if isinstance(now, str):
        return _parse_iso(now, 'now')
    raise _fail(AGENT_INVALID, 'now 类型非法: %r' % (now,))


def _assert_no_credential_secrets(value: Any, path: str = 'claims') -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if lowered in _SECRET_EXACT_KEYS or any(
                    token in lowered for token in _SECRET_SUBSTRINGS):
                raise _fail(
                    AGENT_CREDENTIAL_INVALID,
                    '%s 禁止包含凭证/密钥键: %s' % (path, key_text))
            _assert_no_credential_secrets(item, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_credential_secrets(item, '%s[%d]' % (path, index))


def _identity_text(value: Any, field: str, *, max_length: int = 128) -> str:
    text = _text(value)
    if not text or len(text) > max_length or not _TOKEN_RE.match(text):
        raise _fail(
            AGENT_INVALID,
            '%s 必须为 1-%d 位安全标识' % (field, max_length))
    return text


def validate_delegation_link(
    link: Any,
    *,
    parent_scope: Any = None,
    parent_autonomy: Any = None,
    parent_principal_id: Any = None,
    now: Any = None,
) -> Dict[str, Any]:
    """校验单条委托链（授权方必须 user/service；不得扩 scope/自治）。"""
    if not isinstance(link, Mapping):
        raise _fail(AGENT_DELEGATION_DENIED, 'delegation link 必须为对象')
    _assert_no_credential_secrets(link, 'delegation_link')
    unknown = set(link) - set(DELEGATION_LINK_FIELDS)
    if unknown:
        raise _fail(
            AGENT_INVALID,
            'delegation link 含非白名单键: %s' % sorted(unknown))
    parent_id = _identity_text(
        link.get('parent_principal_id'), 'parent_principal_id')
    child_id = _identity_text(
        link.get('child_principal_id'), 'child_principal_id')
    if parent_id == child_id:
        raise _fail(
            AGENT_DELEGATION_DENIED, '委托链不允许自委托: %s' % parent_id)
    if parent_principal_id is not None \
            and parent_id != _text(parent_principal_id):
        raise _fail(
            AGENT_DELEGATION_DENIED,
            '委托链不连续: 期望 parent=%s，得到 %s'
            % (parent_principal_id, parent_id))
    granted_by = _identity_text(link.get('granted_by'), 'granted_by')
    granter_type = _text(link.get('granted_by_type') or 'user').lower()
    if granter_type == 'agent':
        raise _fail(
            AGENT_DELEGATION_DENIED,
            'Agent 不得将权限委派给另一个 Agent: %s' % granted_by)
    if granter_type not in DELEGATION_GRANTER_TYPES:
        raise _fail(
            AGENT_DELEGATION_DENIED,
            '授权方类型非法: %r（允许: %s）'
            % (link.get('granted_by_type'), '/'.join(DELEGATION_GRANTER_TYPES)))
    scope = validate_scope(link.get('scope'))
    level = _text(
        link.get('autonomy_level') or DEFAULT_AUTONOMY_LEVEL).lower()
    if level not in AUTONOMY_LEVELS:
        raise _fail(AGENT_INVALID, '委托自治级别非法: %r' % level)
    if parent_scope is not None and not scope_is_subset(scope, parent_scope):
        raise _fail(
            AGENT_SCOPE_DENIED, '委托子 scope 超出父 scope（禁止扩权）')
    if parent_autonomy is not None:
        p_level = _text(parent_autonomy).lower()
        if p_level not in AUTONOMY_LEVELS or \
                AUTONOMY_LEVEL_RANK[level] > AUTONOMY_LEVEL_RANK[p_level]:
            raise _fail(
                AGENT_DELEGATION_DENIED,
                '委托自治级别 %s 不得高于父级 %s' % (level, parent_autonomy))
    expires = _parse_iso(
        link.get('expires_at'), 'expires_at', code=AGENT_CREDENTIAL_INVALID)
    if now is not None and _parse_now(now) >= expires:
        raise _fail(
            AGENT_CREDENTIAL_EXPIRED,
            '委托链已过期: %s' % link.get('expires_at'))
    delegated_at = link.get('delegated_at')
    if delegated_at is not None and _text(delegated_at):
        _parse_iso(delegated_at, 'delegated_at', code=AGENT_CREDENTIAL_INVALID)
    return {
        'parent_principal_id': parent_id,
        'child_principal_id': child_id,
        'granted_by': granted_by,
        'granted_by_type': granter_type,
        'scope': scope,
        'autonomy_level': level,
        'expires_at': _text(link.get('expires_at')),
        'delegated_at': _text(delegated_at) or None,
    }


def validate_delegation_chain(
    chain: Any,
    *,
    parent_scope: Any = None,
    parent_autonomy: Any = None,
    now: Any = None,
) -> Tuple[Dict[str, Any], ...]:
    """校验委托链：深度上限、连续性、scope/自治不扩权、未过期。"""
    if chain is None:
        return ()
    if not isinstance(chain, (list, tuple)):
        raise _fail(AGENT_INVALID, 'delegation_chain 必须为列表')
    if len(chain) > DELEGATION_MAX_DEPTH:
        raise _fail(
            AGENT_DELEGATION_DENIED,
            '委托链深度 %d 超过上限 %d'
            % (len(chain), DELEGATION_MAX_DEPTH))
    normalized = []
    cur_scope = parent_scope
    cur_autonomy = parent_autonomy
    cur_parent = None
    for item in chain:
        link = validate_delegation_link(
            item, parent_scope=cur_scope, parent_autonomy=cur_autonomy,
            parent_principal_id=cur_parent, now=now)
        normalized.append(link)
        cur_scope = link['scope']
        cur_autonomy = link['autonomy_level']
        cur_parent = link['child_principal_id']
    return tuple(normalized)


def validate_credential_claims(
    claims: Any,
    *,
    now: Any = None,
    parent_scope: Any = None,
    parent_autonomy: Any = None,
) -> Dict[str, Any]:
    """校验服务端签发的短期凭证声明（不含 token 明文/自报身份）。"""
    if not isinstance(claims, Mapping):
        raise _fail(AGENT_CREDENTIAL_INVALID, '凭证声明必须为对象')
    _assert_no_credential_secrets(claims)
    unknown = set(claims) - set(CREDENTIAL_CLAIM_FIELDS)
    if unknown:
        raise _fail(
            AGENT_CREDENTIAL_INVALID,
            '凭证声明含非白名单键: %s' % sorted(unknown))
    principal_type = _text(
        claims.get('principal_type') or 'agent').lower()
    if principal_type not in PRINCIPAL_TYPES:
        raise _fail(
            AGENT_CREDENTIAL_INVALID,
            'principal_type 非法: %r' % claims.get('principal_type'))
    principal_id = _identity_text(claims.get('principal_id'), 'principal_id')
    credential_id = _identity_text(
        claims.get('credential_id'), 'credential_id')
    run_id = _identity_text(claims.get('run_id'), 'run_id')
    issuer = _identity_text(claims.get('issuer'), 'issuer')
    tenant_id = claims.get('tenant_id')
    if isinstance(tenant_id, bool) or not isinstance(tenant_id, int) \
            or tenant_id < 0:
        raise _fail(AGENT_CREDENTIAL_INVALID, 'tenant_id 必须为非负整数')
    env_text = _text(claims.get('env')).lower()
    if not _ENV_RE.match(env_text):
        raise _fail(AGENT_CREDENTIAL_INVALID, 'env 非法: %r' % claims.get('env'))
    scope = validate_scope(claims.get('scope'))
    if not scope_allows(scope, tenant_id=tenant_id, env=env_text):
        raise _fail(
            AGENT_SCOPE_DENIED,
            '凭证 scope 未允许 tenant=%s env=%s' % (tenant_id, env_text))
    level = _text(
        claims.get('autonomy_level') or DEFAULT_AUTONOMY_LEVEL).lower()
    if level not in AUTONOMY_LEVELS:
        raise _fail(
            AGENT_CREDENTIAL_INVALID, 'autonomy_level 非法: %r' % level)
    issued = _parse_iso(
        claims.get('issued_at'), 'issued_at',
        code=AGENT_CREDENTIAL_INVALID)
    expires = _parse_iso(
        claims.get('expires_at'), 'expires_at',
        code=AGENT_CREDENTIAL_INVALID)
    if expires <= issued:
        raise _fail(
            AGENT_CREDENTIAL_INVALID, 'expires_at 必须晚于 issued_at')
    ttl = (expires - issued).total_seconds()
    if ttl > AGENT_CREDENTIAL_MAX_TTL_SECONDS:
        raise _fail(
            AGENT_CREDENTIAL_INVALID,
            '凭证有效期 %.0fs 超过上限 %ds'
            % (ttl, AGENT_CREDENTIAL_MAX_TTL_SECONDS))
    moment = _parse_now(now)
    if moment >= expires:
        raise _fail(
            AGENT_CREDENTIAL_EXPIRED,
            '凭证已过期: %s' % claims.get('expires_at'))
    if moment < issued:
        raise _fail(
            AGENT_CREDENTIAL_INVALID,
            '凭证尚未生效: %s' % claims.get('issued_at'))
    if parent_scope is not None and not scope_is_subset(scope, parent_scope):
        raise _fail(
            AGENT_SCOPE_DENIED, '凭证 scope 超出父级 scope（禁止扩权）')
    if parent_autonomy is not None:
        p_level = _text(parent_autonomy).lower()
        if p_level not in AUTONOMY_LEVELS or \
                AUTONOMY_LEVEL_RANK[level] > AUTONOMY_LEVEL_RANK[p_level]:
            raise _fail(
                AGENT_DELEGATION_DENIED,
                '凭证自治级别 %s 不得高于父级 %s'
                % (level, parent_autonomy))
    chain = validate_delegation_chain(
        claims.get('delegation_chain'), parent_scope=parent_scope,
        parent_autonomy=parent_autonomy, now=moment)
    if chain:
        tail = chain[-1]
        if tail['child_principal_id'] != principal_id:
            raise _fail(
                AGENT_DELEGATION_DENIED,
                '委托链末端主体 %s 与凭证主体 %s 不一致'
                % (tail['child_principal_id'], principal_id))
        if not scope_is_subset(scope, tail['scope']):
            raise _fail(
                AGENT_SCOPE_DENIED, '凭证 scope 超出委托链授予 scope')
        if AUTONOMY_LEVEL_RANK[level] > \
                AUTONOMY_LEVEL_RANK[tail['autonomy_level']]:
            raise _fail(
                AGENT_DELEGATION_DENIED, '凭证自治级别超出委托链授予级别')
    return {
        'principal_id': principal_id,
        'principal_type': principal_type,
        'credential_id': credential_id,
        'run_id': run_id,
        'tenant_id': tenant_id,
        'env': env_text,
        'scope': scope,
        'autonomy_level': level,
        'issued_at': _text(claims.get('issued_at')),
        'expires_at': _text(claims.get('expires_at')),
        'issuer': issuer,
        'delegation_chain': chain,
    }


def _assert_no_forbidden_evidence_keys(value: Any, path: str = 'evidence') -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_text = str(key)
            lowered = key_text.lower()
            if lowered in FORBIDDEN_EVIDENCE_KEYS or any(
                    token in lowered for token in (
                        'secret', 'password', 'passwd', 'token',
                        'credential', 'private_key', 'authorization')):
                raise _fail(
                    AGENT_INVALID,
                    '%s 禁止包含原始参数/敏感键: %s' % (path, key_text))
            _assert_no_forbidden_evidence_keys(item, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_no_forbidden_evidence_keys(item, '%s[%d]' % (path, index))


def validate_tool_call_evidence(record: Any) -> Dict[str, Any]:
    """校验工具调用证据（仅哈希/状态/度量，不存参数原文与密钥）。"""
    from meta.core import policy_decision_contract as policy
    if not isinstance(record, Mapping):
        raise _fail(AGENT_INVALID, '工具调用证据必须为对象')
    _assert_no_forbidden_evidence_keys(record)
    unknown = set(record) - set(TOOL_EVIDENCE_FIELDS)
    if unknown:
        raise _fail(
            AGENT_INVALID, '工具调用证据含非白名单键: %s' % sorted(unknown))
    tool_name = _text(record.get('tool_name'))
    if not tool_name or len(tool_name) > 120:
        raise _fail(AGENT_INVALID, 'tool_name 必须为非空且不超过 120 字符')
    args_hash = _text(record.get('args_hash')).lower()
    if not _SHA256_RE.match(args_hash):
        raise _fail(AGENT_INVALID, 'args_hash 必须为 64 位十六进制')
    effect = _text(record.get('decision_effect'))
    if effect not in policy.EFFECTS:
        raise _fail(
            AGENT_INVALID,
            'decision_effect 非法: %r（合法: %s）'
            % (record.get('decision_effect'), '/'.join(policy.EFFECTS)))
    status = _text(record.get('status'))
    if status not in TOOL_STATUSES:
        raise _fail(
            AGENT_INVALID,
            '工具调用 status 非法: %r（合法: %s）'
            % (record.get('status'), '/'.join(TOOL_STATUSES)))
    duration_ms = record.get('duration_ms', 0)
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) \
            or duration_ms < 0:
        raise _fail(AGENT_INVALID, 'duration_ms 必须为非负整数')
    cost = record.get('cost_usd')
    if cost is not None:
        if isinstance(cost, bool) or not isinstance(cost, (int, float)) \
                or cost < 0:
            raise _fail(AGENT_INVALID, 'cost_usd 必须为非负数')
        cost = float(cost)
    policy_decision_id = record.get('policy_decision_id')
    if policy_decision_id is not None and (
            isinstance(policy_decision_id, bool)
            or not isinstance(policy_decision_id, int)
            or policy_decision_id < 0):
        raise _fail(AGENT_INVALID, 'policy_decision_id 必须为非负整数')
    normalized = {
        'tool_name': tool_name,
        'args_hash': args_hash,
        'decision_effect': effect,
        'status': status,
        'duration_ms': duration_ms,
        'cost_usd': cost,
        'policy_decision_id': policy_decision_id,
    }
    for optional in ('redacted_args_digest', 'created_at'):
        value = _text(record.get(optional))
        if value:
            normalized[optional] = value
    return normalized


__all__ = [
    'AGENT_GOVERNANCE_OWNER',
    'AUTONOMY_LEVELS',
    'DEFAULT_AUTONOMY_LEVEL',
    'AUTONOMY_LEVEL_RANK',
    'PRINCIPAL_TYPES',
    'PRINCIPAL_STATUSES',
    'RUN_STATUSES',
    'TOOL_STATUSES',
    'CREDENTIAL_MODES',
    'RUN_ALLOWED_TRANSITIONS',
    'TERMINAL_RUN_STATUSES',
    'AUTONOMY_ACTION_MIN_LEVEL',
    'FORBIDDEN_AGENT_ACTIONS',
    'SCOPE_FIELDS',
    'TOOL_EVIDENCE_FIELDS',
    'DELEGATION_MAX_DEPTH',
    'AGENT_CREDENTIAL_MAX_TTL_SECONDS',
    'DELEGATION_GRANTER_TYPES',
    'CREDENTIAL_CLAIM_FIELDS',
    'DELEGATION_LINK_FIELDS',
    'AGENT_ERROR_CODES',
    'AgentGovernanceError',
    'validate_transition',
    'effective_autonomy',
    'autonomy_allows',
    'validate_scope',
    'scope_allows',
    'budget_exceeded',
    'scope_is_subset',
    'validate_delegation_link',
    'validate_delegation_chain',
    'validate_credential_claims',
    'validate_tool_call_evidence',
]
